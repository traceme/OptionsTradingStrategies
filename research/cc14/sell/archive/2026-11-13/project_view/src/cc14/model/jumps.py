"""cc14 财报跳空 J（规格 research/cc14/MODEL_SPEC.md v0.3 §5）：时点一致的跳空节点与下一次财报。

口径
- 两日反应窗：d = 公布日（非交易日取其后第一个交易日），d_prev = d 的前一交易日，d1 = d 的下一交易日；
  J = ln(C_{d1} / C_{d_prev})，C 为 adj_close（含股息总回报），不论 BMO、AMC 或未知（common.event_windows）。
- 时点一致：决策日 t 只用 d1 ≤ t 的历史事件（所有名字的均值、sd、形状样本 U、s_pool 都按 t 截断）。
- 共同形状 × 名字尺度（§5）：
  (a) 形状 U：池（十四只 + 同业，common.POOL）中截至 t 事件数 ≥ 12 的名字，u = (J − 本股均值)/本股 sd（ddof=1），
      合并为 U，观测等权；事件从 2018 起，2021 年前没有名字达到 12 次，此时退化为事件 ≥ MIN_SD_EVENTS 的名字，
      再没有就用标准正态 Gauss–Hermite 节点（JumpParams.shape_mode 与 flag 标明）；
  (b) 尺度 s² = (n·s_own² + k·s_pool²)/(n + k)，k = 8；n < 2 时 s_own 无定义，只用 s_pool（n 记为 0 参与收缩）；
      s_pool = 池中截至 t 事件数 ≥ MIN_SD_EVENTS 的名字 sd 的中位数；
      CBRS、NBIS、TEM 的 s_pool = max(NBIS、CRWV、TEM 三者 sd 的中位数, 全池中位数)
      （三者中截至 t 事件数不足 MIN_SD_EVENTS 的不计；三者全不足时只用全池中位数）；
  (c) 节点 J = s·U − c_J(s)，c_J(s) = ln Σ w·e^{s·U}，使 E[e^J] = 1（core.JumpDist 的约定）；
  (d) n ≥ 12 另给"纯本股经验分布"（节点 = 本股原始 J，scale = 1，同样按 c_J 归一）；n < 12 标"跳空样本不足"。
- 未来合约（§5）：t < d1 ≤ e 计入 J，n_ex = |{d, d1} ∩ (t, e]|；d ≤ e < d1 不计 J，n_ex = 1。
  下一次财报取 data/cc14/earnings_dates.csv；confirmed=False 照样计入并在输出中标注。
- 回测：假设公布日在决策时已知（§5），所以 events_between 用全表的日期；J 的统计只用 d1 ≤ t。

主要 API（全部纯读取，不写文件）
  all_events()                    池内全部事件窗与 J（含未来事件，J 为 NaN）
  history(t, tickers=None)        d1 ≤ t 且 J 有效的历史事件
  name_stats_asof(t)              每只：n、mean、sd（截至 t）
  shape_sample(t)                 形状样本 U（截至 t）
  s_pool_for(ticker, t)           (s_pool, 规则说明)
  jump_params(ticker, t, k=8)     JumpParams：n、s_own、s_pool、s、shape（core.JumpDist of U）、own（n≥12 时）
  next_event(ticker, t)           t 之后第一次财报（d1 > t）：dict 或 None
  events_between(ticker, t, e)    与 (t, e] 相交的财报窗（d1 > t 且 d ≤ e）
  cross_info(ticker, t, e)        {cross, n_ex, n_events, events, any_unconfirmed}
  jump_dist_for(ticker, t, e, variant="shrunk")  (JumpDist 或 None, scale, cross, n_ex)，可直接交给 core.Pricer
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

import numpy as np
import pandas as pd

from . import common, core

K_SHRINK = 8                          # §5(b)
MIN_SHAPE_EVENTS = 12                 # §5(a)(d)
MIN_SD_EVENTS = 4                     # 计入 s_pool 中位数的最少事件数（与 select_calls.MIN_JUMPS 相同）；规格未定，见 JUMP_STUDY.md "规格未定的实现选择"
SPECIAL_NAMES = ("CBRS", "NBIS", "TEM")
SPECIAL_REF = ("NBIS", "CRWV", "TEM")
FLAG_RATIO = 1.5                      # §5 对照：隐含 σ_E > 1.5·s 标记
JUMP_START = pd.Timestamp("2018-01-01")
PRICE_FIELD = "adj_close"


def _ts(t) -> pd.Timestamp:
    return pd.Timestamp(t).normalize()


# ------------------------------------------------------------------ 事件表
@lru_cache(maxsize=None)
def all_events(field: str = PRICE_FIELD) -> pd.DataFrame:
    """池内（common.POOL）全部事件窗，公布日 ≥ JUMP_START。
    列：ticker, announce, d_prev, d, d1, timing, confirmed, status, C_prev, C_d1, J, valid, drop_reason。
    J 只在两端价格都有效（且 d_prev ≥ first_valid_date）时给出；同一名字 d 重复的只留第一行；
    窗口跨 common.EXTRA_EXCLUDED 的日子（WDC 分拆日）剔除。"""
    px = common.load_prices(field, common.POOL)
    frames = []
    for tk in common.POOL:
        w = common.event_windows(tk)
        if w.empty:
            continue
        w = w[w.announce >= JUMP_START].copy()
        w = w.drop_duplicates(subset=["d"], keep="first")
        col = px[tk] if tk in px.columns else pd.Series(dtype=float)
        w["C_prev"] = w.d_prev.map(col)
        w["C_d1"] = w.d1.map(col)
        w["J"] = np.log(w.C_d1 / w.C_prev)
        reason = pd.Series("", index=w.index)
        reason[~np.isfinite(w.J)] = "价格缺失（未来事件或上市前）"
        extra = common.EXTRA_EXCLUDED.get(tk, [])
        for x in extra:
            hit = (w.d_prev < x) & (w.d1 >= x)
            reason[hit] = f"窗口跨 {x.date()}（分拆等非财报事件）"
        w["drop_reason"] = reason
        w["valid"] = reason.eq("")
        w.loc[~w.valid, "J"] = np.nan
        frames.append(w)
    ev = pd.concat(frames, ignore_index=True)
    return ev.sort_values(["ticker", "d"]).reset_index(drop=True)


def history(t, tickers=None, field: str = PRICE_FIELD) -> pd.DataFrame:
    """d1 ≤ t 且 J 有效的历史事件。"""
    ev = all_events(field)
    ev = ev[ev.valid & (ev.d1 <= _ts(t))]
    if tickers is not None:
        ev = ev[ev.ticker.isin(list(tickers))]
    return ev


# ------------------------------------------------------------------ 截至 t 的池状态
@dataclass(frozen=True)
class PoolState:
    t: pd.Timestamp
    stats: pd.DataFrame            # index = ticker：n, mean, sd
    U: np.ndarray                  # 形状样本
    U_tickers: np.ndarray
    shape_mode: str                # "≥12" / "退化：≥4" / "正态（无样本）"
    shape_min_events: int
    s_pool_all: float
    s_pool_special: float
    special_rule: str


@lru_cache(maxsize=4096)
def _pool_state(t: pd.Timestamp, field: str = PRICE_FIELD) -> PoolState:
    h = history(t, field=field)
    g = h.groupby("ticker").J
    stats = pd.DataFrame({"n": g.size(), "mean": g.mean(), "sd": g.std(ddof=1)})
    stats = stats.reindex(common.POOL)
    stats["n"] = stats["n"].fillna(0).astype(int)
    # (a) 形状样本；早期（2021 年前）没有名字达到 12 次时退化为事件 ≥ MIN_SD_EVENTS 的名字，再不行用标准正态节点
    thr, mode = MIN_SHAPE_EVENTS, f"≥{MIN_SHAPE_EVENTS}"
    if not (stats.n >= MIN_SHAPE_EVENTS).any():
        thr, mode = MIN_SD_EVENTS, f"退化：≥{MIN_SD_EVENTS}"
    elig = stats.index[(stats.n >= thr) & (stats.n >= 2)]
    hs = h[h.ticker.isin(elig)]
    u = (hs.J.values - stats.loc[hs.ticker, "mean"].values) / stats.loc[hs.ticker, "sd"].values
    if u.size == 0:
        mode = "正态（无样本）"
    # (b) s_pool
    sd_ok = stats[(stats.n >= MIN_SD_EVENTS) & np.isfinite(stats.sd)]
    s_all = float(sd_ok.sd.median()) if len(sd_ok) else float("nan")
    ref = sd_ok.loc[[x for x in SPECIAL_REF if x in sd_ok.index]]
    if len(ref):
        s_ref = float(ref.sd.median())
        s_sp = max(s_ref, s_all) if np.isfinite(s_all) else s_ref
        rule = (f"max(NBIS/CRWV/TEM 中位数 {s_ref:.4f}（{len(ref)} 只：{'/'.join(ref.index)}），"
                f"全池中位数 {s_all:.4f}（{len(sd_ok)} 只））")
    else:
        s_sp = s_all
        rule = f"NBIS/CRWV/TEM 事件均不足 {MIN_SD_EVENTS} 次，用全池中位数 {s_all:.4f}（{len(sd_ok)} 只）"
    return PoolState(t, stats, u, hs.ticker.values, mode, thr, s_all, s_sp, rule)


def pool_state(t, field: str = PRICE_FIELD) -> PoolState:
    return _pool_state(_ts(t), field)


def name_stats_asof(t) -> pd.DataFrame:
    return pool_state(t).stats.copy()


def shape_sample(t) -> pd.DataFrame:
    st = pool_state(t)
    return pd.DataFrame({"ticker": st.U_tickers, "u": st.U})


def s_pool_for(ticker: str, t) -> tuple[float, str]:
    st = pool_state(t)
    if ticker in SPECIAL_NAMES:
        return st.s_pool_special, "特例（§5(b)）：" + st.special_rule
    n_ok = int(((st.stats.n >= MIN_SD_EVENTS) & np.isfinite(st.stats.sd)).sum())
    return st.s_pool_all, f"全池 sd 中位数（{n_ok} 只，事件 ≥ {MIN_SD_EVENTS}）"


def shrunk_scale(n: int, s_own: float, s_pool: float, k: float = K_SHRINK) -> float:
    """s² = (n·s_own² + k·s_pool²)/(n + k)；n < 2 或 s_own 无效时只用 s_pool。"""
    if n < 2 or not np.isfinite(s_own):
        return float(s_pool)
    return float(math.sqrt((n * s_own ** 2 + k * s_pool ** 2) / (n + k)))


# ------------------------------------------------------------------ 名字参数
@dataclass(frozen=True)
class JumpParams:
    ticker: str
    t: pd.Timestamp
    n: int
    mean_own: float
    s_own: float
    s_pool: float
    s_pool_rule: str
    k: float
    s: float
    shape: core.JumpDist              # 形状 U（未归一）；节点 J = s·U − c_J(s)
    own: Optional[core.JumpDist]      # n ≥ 12 时的纯本股经验分布（原始 J，scale = 1）
    n_shape: int
    n_shape_names: int
    shape_mode: str
    small_sample: bool = field(default=False)

    @property
    def flag(self) -> str:
        f = ["跳空样本不足（n<12）"] if self.small_sample else []
        if self.shape_mode != f"≥{MIN_SHAPE_EVENTS}":
            f.append(f"形状样本{self.shape_mode}")
        return "；".join(f)

    def c_J(self) -> float:
        return float(self.shape.c_J(self.s))

    def nodes(self, variant: str = "shrunk") -> tuple[np.ndarray, np.ndarray]:
        """归一后的节点与权重（E[e^J] = 1）。variant ∈ shrunk / own。"""
        if variant == "own":
            if self.own is None:
                raise ValueError(f"{self.ticker} 事件 {self.n} 次 < {MIN_SHAPE_EVENTS}，没有纯本股经验分布")
            return self.own.normalized(1.0), self.own.weights
        return self.shape.normalized(self.s), self.shape.weights

    def dist(self, variant: str = "shrunk") -> tuple[core.JumpDist, float]:
        """(JumpDist, scale)，可直接作为 core.Pricer 的 jumps 与 jump_scale。"""
        if variant == "own":
            if self.own is None:
                raise ValueError(f"{self.ticker} 没有纯本股经验分布")
            return self.own, 1.0
        return self.shape, self.s


@lru_cache(maxsize=65536)
def _jump_params(ticker: str, t: pd.Timestamp, k: float) -> JumpParams:
    st = _pool_state(t)
    if ticker in st.stats.index:
        n = int(st.stats.loc[ticker, "n"])
        m = float(st.stats.loc[ticker, "mean"]) if n else float("nan")
        s_own = float(st.stats.loc[ticker, "sd"]) if n >= 2 else float("nan")
    else:
        n, m, s_own = 0, float("nan"), float("nan")
    s_pool, rule = s_pool_for(ticker, t)
    s = shrunk_scale(n, s_own, s_pool, k)
    if st.U.size:
        shape = core.JumpDist.from_sample(st.U)
    else:                                   # 没有任何名字事件 ≥ MIN_SD_EVENTS（2019 年前）
        shape = core.JumpDist.normal(1.0)
    if not np.isfinite(s):
        raise ValueError(f"{ticker} 在 {t.date()} 无法得到跳空尺度（池内没有名字事件 ≥ {MIN_SD_EVENTS}）")
    own = None
    if n >= MIN_SHAPE_EVENTS:
        own = core.JumpDist.from_sample(history(t, [ticker]).J.values)
    return JumpParams(ticker, t, n, m, s_own, s_pool, rule, float(k), s, shape, own,
                      int(st.U.size), int(len(set(st.U_tickers))), st.shape_mode, n < MIN_SHAPE_EVENTS)


def jump_params(ticker: str, t, k: float = K_SHRINK) -> JumpParams:
    """决策日 t 的跳空参数（只用 d1 ≤ t 的事件）。"""
    return _jump_params(ticker, _ts(t), float(k))


# ------------------------------------------------------------------ 未来事件与合约
def _future_windows(ticker: str) -> pd.DataFrame:
    w = common.event_windows(ticker)
    return w.drop_duplicates(subset=["d"], keep="first").sort_values("d").reset_index(drop=True)


def next_event(ticker: str, t) -> Optional[dict]:
    """t 之后第一次财报（d1 > t）。返回 dict：announce, d_prev, d, d1, timing, confirmed, status；没有则 None。"""
    w = _future_windows(ticker)
    w = w[w.d1 > _ts(t)]
    if w.empty:
        return None
    r = w.iloc[0]
    return {k: (r[k] if k not in ("confirmed",) else bool(r[k]))
            for k in ["announce", "d_prev", "d", "d1", "timing", "confirmed", "status"]}


def events_between(ticker: str, t, e) -> pd.DataFrame:
    """与 (t, e] 相交的财报窗：d1 > t 且 d ≤ e。"""
    w = _future_windows(ticker)
    return w[(w.d1 > _ts(t)) & (w.d <= _ts(e))].reset_index(drop=True)


def cross_info(ticker: str, t, e) -> dict:
    """§5 未来合约规则。cross = 存在 t < d1 ≤ e 的事件；n_ex = Σ |{d, d1} ∩ (t, e]|（上限 2×事件数）。"""
    t, e = _ts(t), _ts(e)
    w = events_between(ticker, t, e)
    n_ex, n_cross = 0, 0
    for _, r in w.iterrows():
        n_ex += int(t < r.d <= e) + int(t < r.d1 <= e)
        n_cross += int(t < r.d1 <= e)
    return {"cross": n_cross > 0, "n_ex": n_ex, "n_events": n_cross, "events": w,
            "any_unconfirmed": bool((~w.confirmed).any()) if len(w) else False}


def jump_dist_for(ticker: str, t, e, variant: str = "shrunk", k: float = K_SHRINK):
    """(JumpDist 或 None, scale, cross, n_ex)。窗口内跨两次财报时把两次独立跳空卷积（节点数平方，罕见）。"""
    ci = cross_info(ticker, t, e)
    if not ci["cross"]:
        return None, 1.0, False, ci["n_ex"]
    jp = jump_params(ticker, t, k)
    d, s = jp.dist(variant)
    out = d
    for _ in range(ci["n_events"] - 1):
        out = out.convolve(d)
    return out, s, True, ci["n_ex"]
