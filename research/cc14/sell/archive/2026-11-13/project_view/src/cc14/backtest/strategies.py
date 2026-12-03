"""cc14 §13.2–§13.3：在 panel.parquet 上回放各策略的非重叠序列，并计算指标与季度块自助 CI。

规格：research/cc14/MODEL_SPEC.md v0.3 §13.2–§13.3（下文 §号均指该文件）。面板由 panel.py 生成。

策略（都以 bid 成交、持有到期；不做 OI 与容量过滤，结果统一标"未检验容量"）
- U-δ（0.10 / 0.20 / 0.30）：|δ − 目标| ≤ 0.05（δ 为 DoltHub 给的 delta）；先取 DTE 最接近 35 天的到期
  （等距取较短），再取 |δ − 目标| 最小者（并列取行权价高者）。
- U-k（5% / 10% / 15%）：K/S − 1 在 x ± 2.5pp（x ≤ 10%）或 x ± 5pp（x ≥ 15%）内；到期与并列规则同 U-δ。
- M-μ1：用户规则（§9.2），μ = μ1_t，δ = 0：E[X | μ1]/S > 0 的合约中年化 bid 收益率最高者（0.01pp 判并列，
  并列取 P(被行权) 低者，再 DTE 短、K 高；core.rank_user_rule）。
- M-maxE：对照规则，E[X | μ1]/S > 0 的合约中年化 E[X | μ1] 最高者（core.rank_control_rule）。
- M-mom：用户规则，μ = μ4_t。
- M-μ2g15：只对 INTC、LITE，用户规则，μ = μ2（g = 15%，H = 1 年）。
- 模型策略各用选定 σ（sel）与 F1 各跑一遍。

序列（§13.1）
- 每个名字一条序列，一次只持有一张；决策戳 = 该名字每个 ISO 周的第一个可用戳（panel.py：非空且通过质检 ok / parity_na；
  周首戳未通过时取同周后一个通过者），且 t ≤ CUTOFF；
  CUTOFF = 2026-09-25 − 52 天，使任何候选都在 2026-09-25 前到期（到期之后的实现值才可得，也避免期末只剩短期合约）。
- 本戳无可选合约（含"模型判定不划算"）→ 本戳不交易，顺延到下一戳；空闲期 X = 0。
- 成交后，下一笔的决策日 = 到期日之后的第一个决策戳（= §13.1"到期日之后的第一个可用戳"：到期日为周五或周五休市时的
  周四，同周之后没有交易日）。
- 规则敏感性（rule_sensitivity.csv）：另用旧规则（只用周首戳，周首戳未通过质检则该周没有决策戳）回放全部策略，
  报合并组点估计的差别；trades.parquet 的 fallback 列标出落在"同周后一个戳"上的交易。
- 所选合约的 (t, e] 含拆股 / 分拆日 → 记为"剔除的交易"：不计 X，占用的日历时间从分母中扣除，下一笔仍在到期后。
- 相位偏移 0–9：第 k 条序列从第 k 个决策戳起。

指标（§13.3）
- 策略层年化超额 = Σ X_i/S_i ÷ 日历年数；日历年数 = [首个决策戳, T_end] 的长度减去剔除交易的占用时间，
  T_end = max(min(CUTOFF, 该名字最后一个决策戳), 最后一笔到期日)。相位合并：Σ 的相位平均 ÷ 年数的相位平均。
  分段按季度归属（决策日所在季度；年数按日历重叠）。
- 基金 bp/年 = 年化超额 × 20% × 该名字持仓 bp（positions.csv；同业无）。
- 每笔：均值、中位数、胜率（X > 0）、被行权率（S_e > K）、最差一笔；漂移分解 X̄ = X̄^dn + (X̄ − X̄^dn)。
- 覆盖率 = 有该策略可选合约（候选全集非空）的周数 ÷ [首周, CUTOFF] 内的日历周数；覆盖率 < 60% 或交易 < 30 笔
  （相位平均）标"样本不足"。
- CI：日历季度块自助 2000 次（95% 百分位）；合并组每次抽样对所有名字取同一批季度，同一 (组, 分段) 的所有策略
  共用同一批抽样。

方向判断的数值门槛
- 凡据点估计的正负下结论（§13.0.1 全期与剔除 2025–26 是否方向相反；§13.0.4 用语中的 X̄ < 0、X̄^dn < 0、对照组 X̄ < 0、
  漂移部分为负），|点估计| < SIGN_EPS = 0.05%（占 S，每笔）时记为"≈0（符号不稳定）"：
  不判方向相反，也不据此写出或否定用语；direction_checks.csv 的 verdict 列、wording_checks.csv 的 *_label 列给出三值结论。
- 年化超额 = Σ(X/S) ÷ 年数，每笔均值 X̄ = Σ(X/S) ÷ 笔数：同一批交易、同一分子、分母为正，两者同号。所以每格
  (层级, 策略, 对象, 分段) 的方向只判一次，依据每笔均值 X̄（占 S 的量），年化超额沿用同一结论
  （direction_checks.csv 两个 metric 行的 verdict 相同，sign_basis = mean_x_pct；rule_sensitivity.csv 同法）。

用语与证据（§13.0.1、§13.0.4、§16）
- wording_checks.csv：逐 (策略, 分段) 按 §13.0.4 字面判断两句用语；*_all / *_ex2526 / *_differs_ex2526 列比较全期与
  剔除 2025–26，hold_/ctrl_xbar_flip_ex2526 取自 direction_checks（合并组，mean_x_pct）。
- evidence.csv：A 层与校准样本的证据等级，附 ann_full、ann_ex2526、flip_ex2526（名字，ann_excess）。

输出
  data/cc14/backtest/trades.parquet
  research/cc14/backtest/metrics_by_name.csv、metrics_pooled.csv、coverage.csv、direction_checks.csv、
  wording_checks.csv、evidence.csv、rule_sensitivity.csv、run_manifest_strategies.json
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc14.model import common, core  # noqa: E402
import panel as pnl  # noqa: E402

ASOF = common.ASOF
CUTOFF = ASOF - pd.Timedelta(days=pnl.DTE_MAX)
N_OFFSETS = 10
N_BOOT = 2000
SEED = 20260928
COVERAGE_MIN = 0.60
TRADES_MIN = 30
BLOCKS_MIN = 8
COVER = 0.20
DTE_TARGET = 35
DELTA_TOL = pnl.U_DELTA_TOL
YEAR = 365.25
OUT = pnl.OUT
OUT_DATA = pnl.OUT_DATA
SIGN_EPS = 0.0005                 # 0.05% of S：点估计绝对值低于此值时方向记为"≈0（符号不稳定）"
UNSTABLE = "≈0（符号不稳定）"

GROUPS = {"A层": pnl.HOLD_A, "持仓组": pnl.HOLD_A + pnl.HOLD_CAL, "对照组": pnl.CTRL}
GROUP_LABEL = {"A层": "A 层（MU INTC LITE）", "持仓组": "十四只中有历史期权的七只（A 层 + 校准样本）",
               "对照组": "对照组（非持仓选入）"}
PERIOD_KEYS = ["P1", "P2", "P3", "all", "ex2526"]
PERIOD_RANGE = {"P1": (pd.Timestamp("1900-01-01"), pd.Timestamp("2022-12-31")),
                "P2": (pd.Timestamp("2023-01-01"), pd.Timestamp("2024-12-31")),
                "P3": (pd.Timestamp("2025-01-01"), pd.Timestamp("2026-12-31")),
                "all": (pd.Timestamp("1900-01-01"), pd.Timestamp("2100-01-01")),
                "ex2526": (pd.Timestamp("1900-01-01"), pd.Timestamp("2024-12-31"))}


# ================================================================== 策略定义
def _strategies():
    s = []
    for d in pnl.U_DELTA_TARGETS:
        s.append({"name": f"U-δ{d:.2f}", "kind": "udelta", "target": d, "sigma": None, "tickers": None})
    for x, tol in pnl.U_K_TARGETS:
        s.append({"name": f"U-k{int(round(x * 100))}", "kind": "uk", "target": x,
                  "tol": tol, "sigma": None, "tickers": None})
    for sg in pnl.SIGMAS:
        s.append({"name": f"M-μ1[{sg}]", "kind": "user", "mu": "mu1", "sigma": sg, "tickers": None})
        s.append({"name": f"M-maxE[{sg}]", "kind": "control", "mu": "mu1", "sigma": sg, "tickers": None})
        s.append({"name": f"M-mom[{sg}]", "kind": "user", "mu": "mu4", "sigma": sg, "tickers": None})
        s.append({"name": f"M-μ2g15[{sg}]", "kind": "user", "mu": "mu2", "sigma": sg, "tickers": pnl.MU2_TICKERS})
    return s


STRATEGIES = _strategies()
STRATEGY_NOTE = {
    "M-μ2g15": "用户的高估判定不是时点一致的信号，本序列只是机械回放；门控版本见 research/cc_overvalued/gate/GATE_TEST.md。",
}


# ================================================================== 选约（纯函数，输入一个戳的候选表）
def universe(df: pd.DataFrame, st: dict) -> np.ndarray:
    """该策略在本戳的候选全集（布尔）。覆盖率按"全集非空"计。"""
    k = st["kind"]
    if k == "udelta":
        d = df["delta"].to_numpy(float)
        return np.isfinite(d) & (np.abs(d - st["target"]) <= DELTA_TOL + 1e-12)
    if k == "uk":
        m = df["moneyness"].to_numpy(float)
        return np.isfinite(m) & (np.abs(m - st["target"]) <= st["tol"] + 1e-12)
    col = f"ex_{st['mu']}_{st['sigma']}"
    return np.isfinite(df[col].to_numpy(float))


def pick(df: pd.DataFrame, st: dict) -> int | None:
    """返回所选行在 df 中的位置；无可选合约返回 None。"""
    if len(df) == 0:
        return None
    uni = universe(df, st)
    if not uni.any():
        return None
    k = st["kind"]
    if k in ("udelta", "uk"):
        idx = np.flatnonzero(uni)
        dte = df["dte"].to_numpy(float)[idx]
        dist = np.abs(dte - DTE_TARGET)
        x = df["delta"].to_numpy(float)[idx] if k == "udelta" else df["moneyness"].to_numpy(float)[idx]
        dev = np.abs(x - st["target"])
        K = df["strike"].to_numpy(float)[idx]
        order = np.lexsort((-K, dev, dte, dist))
        return int(idx[order[0]])
    s, mu = st["sigma"], st["mu"]
    S = df["S"].to_numpy(float)
    ex = df[f"ex_{mu}_{s}"].to_numpy(float)
    ok = uni & (ex / S > 0.0)
    if not ok.any():
        return None
    dte = df["dte"].to_numpy(float)
    K = df["strike"].to_numpy(float)
    if k == "user":
        order = core.rank_user_rule(ok, df["ann_bid_yield"].to_numpy(float), df[f"p_assign_{mu}_{s}"].to_numpy(float),
                                    dte, K)
    else:
        order = core.rank_control_rule(ok, ex / S * 365.0 / dte, dte, K)
    return int(order[0])


# ================================================================== 序列
def run_sequence(dates: np.ndarray, choose, offset: int = 0) -> list[dict]:
    """非重叠序列。dates：升序决策日（datetime64）；choose(i) → dict（须含 'expiry'）或 None。
    本戳无选择 → 下一戳；成交 → 下一决策日 = 到期日之后的第一个决策戳。"""
    out = []
    i, n = int(offset), len(dates)
    while i < n:
        c = choose(i)
        if c is None:
            i += 1
            continue
        out.append({**c, "i": i})
        i = int(np.searchsorted(dates, np.datetime64(pd.Timestamp(c["expiry"])), side="right"))
    return out


def quarter_code(d) -> np.ndarray:
    d = pd.DatetimeIndex(np.atleast_1d(d))
    return (d.year * 4 + (d.month - 1) // 3).to_numpy()


def quarter_bounds(q: int) -> tuple[pd.Timestamp, pd.Timestamp]:
    y, k = divmod(int(q), 4)
    a = pd.Timestamp(year=y, month=3 * k + 1, day=1)
    return a, (a + pd.offsets.QuarterEnd(0))


def overlap_years(a0, a1, b0, b1) -> float:
    lo, hi = max(pd.Timestamp(a0), pd.Timestamp(b0)), min(pd.Timestamp(a1), pd.Timestamp(b1))
    return max((hi - lo).days, 0) / YEAR


# ================================================================== 单名回放
def decision_rows(stamps: pd.DataFrame) -> pd.DataFrame:
    """决策戳：通过质检（ok / parity_na）；有 decision 列时只取该周决策戳（panel.py 每周最多一个）。"""
    m = stamps.qc.isin(["ok", "parity_na"])
    if "decision" in stamps:
        m &= stamps.decision.astype(bool)
    return stamps[m]


class NameData:
    """rule = "first_available"（§13.1，主口径）或 "week_first"（旧规则，只用周首戳，只作敏感性）。"""

    def __init__(self, ticker: str, panel: pd.DataFrame, stamps: pd.DataFrame, rule: str = "first_available"):
        self.ticker = ticker
        st = decision_rows(stamps)
        st = st[(st.ticker == ticker) & (st.t <= CUTOFF)]
        if rule == "week_first" and "week_rank" in st:
            st = st[st.week_rank == 0]
        self.dates = np.array(sorted(st.t.unique()), dtype="datetime64[ns]")
        self.fallback = {np.datetime64(t, "ns") for t in st[st.week_rank > 0].t} if "week_rank" in st else set()
        p = panel[(panel.ticker == ticker) & (panel.t <= CUTOFF)]
        self.by_t = {np.datetime64(t, "ns"): g.reset_index(drop=True) for t, g in p.groupby("t")}
        allst = stamps[(stamps.ticker == ticker)]
        self.first_week_date = allst.t.min() if len(allst) else None
        self.last_date = min(CUTOFF, pd.Timestamp(self.dates[-1])) if len(self.dates) else None

    def cands(self, i: int) -> pd.DataFrame:
        return self.by_t.get(self.dates[i], pd.DataFrame())


def replay(nd: NameData, st: dict, offset: int) -> tuple[list[dict], dict]:
    """一条序列的交易与区间信息。"""
    def choose(i):
        df = nd.cands(i)
        j = pick(df, st)
        if j is None:
            return None
        r = df.iloc[j]
        return {"t": r.t, "expiry": r.expiry, "strike": r.strike, "bid": r.bid, "ask": r.ask, "S": r.S,
                "dte": r.dte, "delta": r.delta, "moneyness": r.moneyness, "S_e": r.S_e, "X": r.X,
                "X_open": r.X_open, "X_dn": r.X_dn, "x_pct": r.x_pct, "x_dn_pct": r.x_dn_pct,
                "assigned": r.assigned, "excluded": bool(r.span_split), "period": r.period,
                "fallback": np.datetime64(r.t, "ns") in nd.fallback,
                "ex_pct_pred": (r[f"ex_pct_{st['mu']}_{st['sigma']}"] if st.get("mu") else np.nan),
                "ex_pct_ghat_pred": (r[f"ex_pct_ghat_{st['sigma']}"] if st.get("sigma") else np.nan)}
    if offset >= len(nd.dates):
        return [], {}
    tr = run_sequence(nd.dates, choose, offset)
    t0 = pd.Timestamp(nd.dates[offset])
    last_e = max([pd.Timestamp(x["expiry"]) for x in tr], default=t0)
    t_end = max(nd.last_date, last_e)
    return tr, {"t_start": t0, "t_end": t_end}


def quarter_arrays(trades: list[dict], span: dict, quarters: np.ndarray) -> dict:
    """逐季度：Σ x_pct、Σ x_dn_pct、笔数、被行权数、胜数、覆盖年数（扣除剔除交易）。"""
    Q = len(quarters)
    qi = {q: k for k, q in enumerate(quarters)}
    a = {k: np.zeros(Q) for k in ("sx", "sxd", "cnt", "yrs", "n_excl")}
    if not span:
        return a
    for k, q in enumerate(quarters):
        qa, qb = quarter_bounds(q)
        a["yrs"][k] = overlap_years(span["t_start"], span["t_end"], qa, qb + pd.Timedelta(days=1))
    for x in trades:
        if x["excluded"]:
            for k, q in enumerate(quarters):
                qa, qb = quarter_bounds(q)
                a["yrs"][k] -= overlap_years(x["t"], x["expiry"], qa, qb + pd.Timedelta(days=1))
            a["n_excl"][qi[int(quarter_code(x["t"])[0])]] += 1
            continue
        k = qi[int(quarter_code(x["t"])[0])]
        a["sx"][k] += x["x_pct"]
        a["sxd"][k] += x["x_dn_pct"]
        a["cnt"][k] += 1
    a["yrs"] = np.maximum(a["yrs"], 0.0)
    return a


# ================================================================== 自助
def boot_weights(Q: int, B: int, rng: np.random.Generator) -> np.ndarray:
    idx = rng.integers(0, Q, size=(B, Q))
    W = np.zeros((B, Q))
    np.add.at(W, (np.repeat(np.arange(B), Q), idx.ravel()), 1.0)
    return W


def rng_for(*key) -> np.random.Generator:
    return np.random.default_rng([SEED, zlib.crc32("|".join(map(str, key)).encode())])


def ratio_stats(arr: dict, mask: np.ndarray, W: np.ndarray | None):
    """点估计与自助：ann = Σsx/Σyrs，mean = Σsx/Σcnt，mean_dn = Σsxd/Σcnt。"""
    sx, sxd, cnt, yrs = (arr[k][mask] for k in ("sx", "sxd", "cnt", "yrs"))
    with np.errstate(invalid="ignore", divide="ignore"):
        pt = {"ann": sx.sum() / yrs.sum() if yrs.sum() > 0 else np.nan,
              "mean": sx.sum() / cnt.sum() if cnt.sum() > 0 else np.nan,
              "mean_dn": sxd.sum() / cnt.sum() if cnt.sum() > 0 else np.nan}
        pt["drift"] = pt["mean"] - pt["mean_dn"]
        if W is None:
            return pt, None
        bs = {"ann": (W @ sx) / (W @ yrs), "mean": (W @ sx) / (W @ cnt), "mean_dn": (W @ sxd) / (W @ cnt)}
        bs["drift"] = bs["mean"] - bs["mean_dn"]
    return pt, bs


def ci(x: np.ndarray) -> tuple[float, float]:
    x = x[np.isfinite(x)]
    if x.size < 100:
        return np.nan, np.nan
    return float(np.percentile(x, 2.5)), float(np.percentile(x, 97.5))


def ci_flag_for(n_blocks: int) -> str:
    return "" if n_blocks >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"


def suppress_ci(row: dict, n_blocks: int) -> dict:
    """块数 < BLOCKS_MIN 不报 CI：把所有 *_lo / *_hi 列（含 fund_bp_lo/hi、fund_bp_sum_lo/hi）置 NaN，写 ci_flag。"""
    row["ci_flag"] = ci_flag_for(n_blocks)
    if row["ci_flag"]:
        for k in list(row):
            if k.endswith("_lo") or k.endswith("_hi"):
                row[k] = np.nan
    return row


def sample_flag_for(coverage: float, n_trades: float) -> str:
    flags = []
    if not (np.isfinite(coverage) and coverage >= COVERAGE_MIN):
        flags.append(f"覆盖率<{COVERAGE_MIN:.0%}")
    if not (np.isfinite(n_trades) and n_trades >= TRADES_MIN):
        flags.append(f"交易<{TRADES_MIN}")
    return "样本不足（" + "、".join(flags) + "）" if flags else ""


def period_mask(quarters: np.ndarray, per: str) -> np.ndarray:
    a, b = PERIOD_RANGE[per]
    qa = quarter_code(a)[0] if a.year > 1900 else -10 ** 9
    qb = quarter_code(b)[0]
    return (quarters >= qa) & (quarters <= qb)


def trade_in_period(t, per: str) -> bool:
    a, b = PERIOD_RANGE[per]
    return a <= pd.Timestamp(t) <= b


# ================================================================== 覆盖率
def coverage(nd: NameData, st: dict, stamps_all: pd.DataFrame) -> dict:
    """覆盖率 = 有可选合约全集的周 ÷ 日历周（[首周, CUTOFF] 内有交易时段的 ISO 周），逐分段。"""
    if nd.first_week_date is None:
        return {}
    ses = common.sessions()
    ses = ses[(ses >= nd.first_week_date) & (ses <= min(CUTOFF, nd.last_date or CUTOFF))]
    iso = ses.isocalendar()
    wk = pd.Series(iso.year.values * 100 + iso.week.values, index=ses)
    first_day = wk.groupby(wk.values).apply(lambda s: s.index.min())
    elig = set()
    for i, t in enumerate(nd.dates):
        df = nd.by_t.get(t)
        if df is not None and universe(df, st).any():
            tt = pd.Timestamp(t)
            ic = tt.isocalendar()
            elig.add(ic[0] * 100 + ic[1])
    out = {}
    for per in PERIOD_KEYS:
        w = [k for k, d in first_day.items() if trade_in_period(d, per)]
        out[per] = (sum(1 for k in w if k in elig) / len(w)) if w else np.nan
        out[f"{per}_weeks"] = len(w)
    return out


# ================================================================== §13.0.4 用语核对
EVIDENCE_STRATEGIES = ("M-μ1[sel]", "M-μ1[F1]", "M-maxE[sel]", "U-δ0.20")
WORDING_RULES = ("may_write_insufficient_compensation", "may_write_drift_sentence")


def sign3(v: float) -> float:
    """点估计的方向：+1 / −1；|v| < SIGN_EPS 记 0（符号不稳定）；非有限值记 NaN。"""
    if v is None or not np.isfinite(v):
        return np.nan
    return 0.0 if abs(v) < SIGN_EPS else float(np.sign(v))


def sign_label(v: float) -> str:
    s = sign3(v)
    return "" if not np.isfinite(s) else {1.0: "正", -1.0: "负", 0.0: UNSTABLE}[s]


def is_negative(v: float):
    """"v < 0" 的三值判断：True / False / None（|v| < SIGN_EPS，符号不稳定）。非有限值 → False。"""
    s = sign3(v)
    return False if not np.isfinite(s) else (None if s == 0 else bool(s < 0))


def and3(*xs):
    """三值与：有 False → False；全 True → True；否则 None（符号不稳定）。"""
    if any(x is False for x in xs):
        return False
    return True if all(x is True for x in xs) else None


def label3(x) -> str:
    return "是" if x is True else ("否" if x is False else UNSTABLE)


def wording_row(xbar: float, xdn: float, drift: float, cx: float) -> dict:
    """§13.0.4 字面规则（三值：|点估计| < SIGN_EPS 的符号判断记为"≈0（符号不稳定）"，规则既不成立也不否定）：
    - 持仓组 X̄^dn < 0 且对照组 X̄ < 0 → 可写"期权价格不足以补偿卖方"；
    - 持仓组原始 X̄ < 0 → 可写"在事后大涨的名字上跑输持有……"；"主要来自漂移部分"另要求漂移部分为负且 |漂移| > |X̄^dn|。
    布尔列只在规则确定成立时为 True；*_label 列为 是 / 否 / ≈0（符号不稳定）。"""
    rule1 = and3(is_negative(xdn), is_negative(cx))
    neg = is_negative(xbar)
    bigger = bool(np.isfinite(drift) and np.isfinite(xdn) and abs(drift) > abs(xdn))
    drift_main = and3(is_negative(drift), bigger)
    rule2 = and3(neg, drift_main)
    return {"may_write_insufficient_compensation": rule1 is True, "hold_xbar_negative": neg is True,
            "drift_is_main_part": drift_main is True, "may_write_drift_sentence": rule2 is True,
            "may_write_insufficient_compensation_label": label3(rule1), "hold_xbar_negative_label": label3(neg),
            "drift_is_main_part_label": label3(drift_main), "may_write_drift_sentence_label": label3(rule2),
            "hold_xbar_sign": sign_label(xbar), "hold_xbar_dn_sign": sign_label(xdn),
            "hold_drift_sign": sign_label(drift), "ctrl_xbar_sign": sign_label(cx)}


def wording_table(pooled: pd.DataFrame, direction: pd.DataFrame) -> pd.DataFrame:
    """逐 (策略, 分段) 的用语核对；每行另附该规则在全期与剔除 2025–26 的结果及是否不同（§13.0.1），
    以及持仓组、对照组 X̄ 的全期与剔除后方向是否相反（direction_checks.csv，metric = mean_x_pct）。"""
    pl = pooled.set_index(["strategy", "group", "period"])
    dx = direction[(direction.level == "合并组") & (direction.metric == "mean_x_pct")].set_index(["strategy", "who"])
    rows = []
    for st in STRATEGIES:
        sname = st["name"]
        for per in PERIOD_KEYS:
            if (sname, "持仓组", per) not in pl.index:
                continue
            h = pl.loc[(sname, "持仓组", per)]
            c = pl.loc[(sname, "对照组", per)] if (sname, "对照组", per) in pl.index else None
            xbar, xdn, drift = float(h.mean_x_pct), float(h.mean_x_dn_pct), float(h.drift_part)
            cx = float(c.mean_x_pct) if c is not None else np.nan
            cxd = float(c.mean_x_dn_pct) if c is not None else np.nan
            rows.append({"strategy": sname, "period": per, "period_label": pnl.PERIOD_LABEL[per],
                         "hold_xbar": xbar, "hold_xbar_dn": xdn, "hold_drift_part": drift,
                         "hold_xbar_dn_lo": float(h.mean_x_dn_pct_lo), "hold_xbar_dn_hi": float(h.mean_x_dn_pct_hi),
                         "hold_n_blocks": int(h.n_blocks), "ctrl_xbar": cx, "ctrl_xbar_dn": cxd,
                         **wording_row(xbar, xdn, drift, cx)})
    w = pd.DataFrame(rows)
    if w.empty:
        return w
    for rule in WORDING_RULES:
        piv = w.pivot(index="strategy", columns="period", values=f"{rule}_label")
        full = piv["all"] if "all" in piv else pd.Series(dtype=object)
        ex = piv["ex2526"] if "ex2526" in piv else pd.Series(dtype=object)
        w[f"{rule}_all"] = w.strategy.map(full)
        w[f"{rule}_ex2526"] = w.strategy.map(ex)
        # 两端都是确定结论（是 / 否）且不同，才算"判断与全期相反"；有一端符号不稳定另列
        w[f"{rule}_differs_ex2526"] = [bool(a in ("是", "否") and b in ("是", "否") and a != b)
                                       for a, b in zip(w[f"{rule}_all"], w[f"{rule}_ex2526"])]
        w[f"{rule}_unstable_all_or_ex2526"] = [bool(a == UNSTABLE or b == UNSTABLE)
                                               for a, b in zip(w[f"{rule}_all"], w[f"{rule}_ex2526"])]
    for who, col in (("持仓组", "hold_xbar"), ("对照组", "ctrl_xbar")):
        w[f"{col}_flip_ex2526"] = [bool(dx.loc[(s_, who), "opposite"]) if (s_, who) in dx.index else False
                                   for s_ in w.strategy]
        w[f"{col}_dir_ex2526"] = [str(dx.loc[(s_, who), "verdict"]) if (s_, who) in dx.index else ""
                                  for s_ in w.strategy]
    return w


def direction_verdict(a: float, b: float, ref_a: float | None = None, ref_b: float | None = None) -> dict:
    """§13.0.1 全期 a 与剔除 2025–26 b 的方向。符号按同一格的每笔均值 X̄（ref_a、ref_b；缺省时用 a、b 本身）判断：
    两端都确定（|X̄| ≥ SIGN_EPS）且符号不同 → 相反；任一端 |X̄| < SIGN_EPS → ≈0（符号不稳定），不判相反。
    年化超额与 X̄ 同号（同一分子 Σ X/S），所以两个指标得到同一结论。"""
    ra = a if ref_a is None else ref_a
    rb = b if ref_b is None else ref_b
    sa, sb = sign3(ra), sign3(rb)
    if not (np.isfinite(sa) and np.isfinite(sb)):
        verdict = ""
    elif sa == 0 or sb == 0:
        verdict = UNSTABLE
    else:
        verdict = "相反" if sa != sb else "相同"
    return {"full_sign": sign_label(ra), "ex2526_sign": sign_label(rb), "verdict": verdict,
            "opposite": verdict == "相反", "unstable": verdict == UNSTABLE,
            "ref_full": ra, "ref_ex2526": rb}


# ================================================================== 规则敏感性（旧规则：只用周首戳）
def sequence_arrays(nds: dict, all_q: np.ndarray, strategies=None, names=None, collect_trades=False):
    """全部 (策略, 名字) 的相位平均季度数组；collect_trades 时另返回交易列表。"""
    arrays, rows = {}, []
    for st in strategies or STRATEGIES:
        for tk in names or list(nds):
            if st.get("tickers") and tk not in st["tickers"]:
                continue
            nd = nds[tk]
            if len(nd.dates) == 0:
                continue
            per_off = []
            for k in range(N_OFFSETS):
                tr, span = replay(nd, st, k)
                if collect_trades:
                    rows.extend({"strategy": st["name"], "ticker": tk, "offset": k, **x} for x in tr)
                per_off.append(quarter_arrays(tr, span, all_q))
            arrays[(st["name"], tk)] = {key: np.mean([a[key] for a in per_off], axis=0) for key in per_off[0]}
    return (arrays, rows) if collect_trades else arrays


def pooled_point(arrays: dict, sname: str, members, m: np.ndarray) -> dict:
    """合并组点估计（交易 / 时间加权，与 metrics_pooled 主口径同法）。"""
    live = [tk for tk in members if (sname, tk) in arrays and arrays[(sname, tk)]["yrs"][m].sum() > 0]
    if not live:
        return {}
    tot = {k: np.sum([arrays[(sname, tk)][k][m] for tk in live], axis=0) for k in ("sx", "sxd", "cnt", "yrs")}
    pt, _ = ratio_stats(tot, np.ones(int(m.sum()), bool), None)
    return {"ann_excess": pt["ann"], "mean_x_pct": pt["mean"], "n_trades_per_offset": float(tot["cnt"].sum())}


def rule_sensitivity(arrays_new: dict, arrays_old: dict, all_q: np.ndarray) -> pd.DataFrame:
    """新旧决策规则下合并组点估计的差，覆盖报告显示的全部分段（PERIOD_KEYS）。
    方向按每笔均值 X̄ 判断（与 direction_verdict 同法；年化超额与 X̄ 同号）。"""
    rows = []
    for gname, members in GROUPS.items():
        for per in PERIOD_KEYS:
            m = period_mask(all_q, per)
            for st in STRATEGIES:
                a, b = pooled_point(arrays_new, st["name"], members, m), pooled_point(arrays_old, st["name"], members, m)
                if not a:
                    continue
                row = {"strategy": st["name"], "group": gname, "period": per}
                for k in ("ann_excess", "mean_x_pct", "n_trades_per_offset"):
                    row[f"{k}_new"], row[f"{k}_old"] = a.get(k, np.nan), b.get(k, np.nan)
                    row[f"{k}_diff"] = row[f"{k}_new"] - row[f"{k}_old"]
                row["dir_new"], row["dir_old"] = sign_label(row["mean_x_pct_new"]), sign_label(row["mean_x_pct_old"])
                row["sign_changed"] = bool(row["dir_new"] in ("正", "负") and row["dir_old"] in ("正", "负")
                                           and row["dir_new"] != row["dir_old"])
                rows.append(row)
    return pd.DataFrame(rows)


# ================================================================== 主流程
def main():
    t_start = time.time()
    panel = pd.read_parquet(pnl.PANEL)
    stamps = pd.read_parquet(pnl.STAMPS)
    pos = common.load_positions()
    names = pnl.NAMES
    nds = {tk: NameData(tk, panel, stamps) for tk in names}
    all_q = np.unique(np.concatenate([quarter_code(nd.dates) for nd in nds.values() if len(nd.dates)]))
    # 每个 (组, 分段) 一批自助权重（所有策略共用）；单名也按名字固定抽样
    name_rows = []
    arrays, trades_rows = sequence_arrays(nds, all_q, collect_trades=True)   # (strategy, ticker) -> 相位平均的季度数组
    cov_rows = [{"strategy": sn, "ticker": tk, **coverage(nds[tk], next(x for x in STRATEGIES if x["name"] == sn), stamps)}
                for (sn, tk) in arrays]
    # 规则敏感性：旧规则（只用周首戳）
    nds_old = {tk: NameData(tk, panel, stamps, rule="week_first") for tk in names}
    sens = rule_sensitivity(arrays, sequence_arrays(nds_old, all_q), all_q)
    trades = pd.DataFrame(trades_rows)
    trades["group"] = trades.ticker.map(pnl.GROUP)
    trades["role"] = trades.ticker.map(pnl.ROLE)
    cov = pd.DataFrame(cov_rows)

    # ---------------- 单名指标
    for (sname, tk), arr in arrays.items():
        tsub = trades[(trades.strategy == sname) & (trades.ticker == tk)]
        cvr = cov[(cov.strategy == sname) & (cov.ticker == tk)].iloc[0]
        bp = float(pos.loc[tk, "bp_13f_total"]) if tk in pos.index and pos.loc[tk, "shares_13f"] > 0 else np.nan
        for per in PERIOD_KEYS:
            m = period_mask(all_q, per) & (arr["yrs"] > 0)       # 单名只在本名有数据的季度上抽块
            tp = tsub[[trade_in_period(t, per) for t in tsub.t]] if len(tsub) else tsub
            valid = tp[~tp.excluded.astype(bool)] if len(tp) else tp
            nb = int(((arr["yrs"] > 0) & m).sum())
            W = boot_weights(int(m.sum()), N_BOOT, rng_for("name", tk, per)) if m.sum() else None
            sub = {k: v[m] for k, v in arr.items()}
            pt, bs = ratio_stats(sub, np.ones(int(m.sum()), bool), W)
            n_tr = len(valid) / N_OFFSETS
            cvg = cvr.get(per, np.nan)
            row = {"strategy": sname, "ticker": tk, "group": pnl.GROUP[tk], "role": pnl.ROLE[tk], "period": per,
                   "period_label": pnl.PERIOD_LABEL[per], "n_trades_per_offset": n_tr,
                   "n_excluded_per_offset": (len(tp) - len(valid)) / N_OFFSETS if len(tp) else 0.0,
                   "years_per_offset": float(sub["yrs"].sum()), "n_blocks": nb, "coverage": cvg,
                   "coverage_weeks": cvr.get(f"{per}_weeks", np.nan),
                   "ann_excess": pt["ann"], "mean_x_pct": pt["mean"], "mean_x_dn_pct": pt["mean_dn"],
                   "drift_part": pt["drift"],
                   "median_x_pct": float(valid.x_pct.median()) if len(valid) else np.nan,
                   "win_rate": float((valid.X > 0).mean()) if len(valid) else np.nan,
                   "assign_rate": float(valid.assigned.astype(float).mean()) if len(valid) else np.nan,
                   "worst_x_pct": float(valid.x_pct.min()) if len(valid) else np.nan,
                   "mean_x_open_pct": float((valid.X_open / valid.S).mean()) if len(valid) else np.nan,
                   "mean_pred_pct": float(valid.ex_pct_pred.mean()) if len(valid) else np.nan,
                   "position_bp": bp, "fund_bp_per_year": pt["ann"] * COVER * bp if np.isfinite(bp) else np.nan}
            for k in ("ann", "mean", "mean_dn", "drift"):
                lo, hi = ci(bs[k]) if bs is not None else (np.nan, np.nan)
                nm = {"ann": "ann_excess", "mean": "mean_x_pct", "mean_dn": "mean_x_dn_pct", "drift": "drift_part"}[k]
                row[f"{nm}_lo"], row[f"{nm}_hi"] = lo, hi
            if np.isfinite(bp):
                row["fund_bp_lo"], row["fund_bp_hi"] = row["ann_excess_lo"] * COVER * bp, row["ann_excess_hi"] * COVER * bp
            else:
                row["fund_bp_lo"] = row["fund_bp_hi"] = np.nan
            row["sample_flag"] = sample_flag_for(cvg, n_tr)
            suppress_ci(row, nb)
            name_rows.append(row)
    by_name = pd.DataFrame(name_rows)

    # ---------------- 合并组
    pooled_rows = []
    for gname, members in GROUPS.items():
        for per in PERIOD_KEYS:
            m = period_mask(all_q, per)
            Q = int(m.sum())
            W = boot_weights(Q, N_BOOT, rng_for("group", gname, per))
            for st in STRATEGIES:
                mem = [tk for tk in members if (st["name"], tk) in arrays]
                if not mem:
                    continue
                live = [tk for tk in mem if arrays[(st["name"], tk)]["yrs"][m].sum() > 0]
                if not live:
                    continue
                act = m & np.any([arrays[(st["name"], tk)]["yrs"] > 0 for tk in live], axis=0)
                Wa = W[:, act[m]]
                # 主口径：交易 / 时间加权（各名字的季度数组相加后取比值）
                tot = {k: np.sum([arrays[(st["name"], tk)][k][act] for tk in live], axis=0)
                       for k in ("sx", "sxd", "cnt", "yrs")}
                pt, bs = ratio_stats(tot, np.ones(int(act.sum()), bool), Wa)
                row = {"strategy": st["name"], "group": gname, "group_label": GROUP_LABEL[gname], "period": per,
                       "period_label": pnl.PERIOD_LABEL[per], "n_names": len(live), "names": " ".join(live),
                       "n_blocks": int(act.sum()), "n_trades_per_offset": float(tot["cnt"].sum()),
                       "name_years_per_offset": float(tot["yrs"].sum())}
                for k, nm in (("ann", "ann_excess"), ("mean", "mean_x_pct"), ("mean_dn", "mean_x_dn_pct"),
                              ("drift", "drift_part")):
                    row[nm] = pt[k]
                    row[f"{nm}_lo"], row[f"{nm}_hi"] = ci(bs[k])
                # 敏感性：名字等权（点估计）
                ne = [ratio_stats({k: arrays[(st["name"], tk)][k][m] for k in ("sx", "sxd", "cnt", "yrs")},
                                  np.ones(Q, bool), None)[0] for tk in live]
                for k, nm in (("ann", "ann_excess"), ("mean", "mean_x_pct"), ("mean_dn", "mean_x_dn_pct")):
                    v = np.array([x[k] for x in ne], float)
                    row[f"{nm}_name_equal"] = float(np.nanmean(v)) if np.isfinite(v).any() else np.nan
                # 基金 bp/年（有持仓的名字相加，20% 覆盖）
                bps = {tk: float(pos.loc[tk, "bp_13f_total"]) for tk in live
                       if tk in pos.index and pos.loc[tk, "shares_13f"] > 0}
                if bps:
                    fsum = 0.0
                    fb = np.zeros(N_BOOT)
                    for tk, bp in bps.items():
                        a = {k: arrays[(st["name"], tk)][k][act] for k in ("sx", "sxd", "cnt", "yrs")}
                        p0, b0 = ratio_stats(a, np.ones(int(act.sum()), bool), Wa)
                        fsum += (p0["ann"] if np.isfinite(p0["ann"]) else 0.0) * COVER * bp
                        fb += np.nan_to_num(b0["ann"]) * COVER * bp
                    row["fund_bp_per_year_sum"] = fsum
                    row["fund_bp_sum_lo"], row["fund_bp_sum_hi"] = ci(fb)
                    row["fund_bp_names"] = " ".join(bps)
                # 覆盖率：各名字覆盖周数相加 ÷ 日历周数相加；样本不足与单名同一规则
                cw = cov[(cov.strategy == st["name"]) & cov.ticker.isin(live)]
                wk = cw[f"{per}_weeks"].astype(float)
                row["coverage"] = float((cw[per].fillna(0) * wk).sum() / wk.sum()) if wk.sum() > 0 else np.nan
                row["sample_flag"] = sample_flag_for(row["coverage"], row["n_trades_per_offset"])
                suppress_ci(row, row["n_blocks"])
                pooled_rows.append(row)
    pooled = pd.DataFrame(pooled_rows)

    # ---------------- 方向核对（§13.0.1）：全期 vs 剔除 2025–26
    dir_rows = []
    for src, df, key in (("名字", by_name, "ticker"), ("合并组", pooled, "group")):
        for (sname, who), g in df.groupby(["strategy", key]):
            g = g.set_index("period")
            if "all" not in g.index or "ex2526" not in g.index:
                continue
            ra, rb = float(g.loc["all", "mean_x_pct"]), float(g.loc["ex2526", "mean_x_pct"])
            for metric in ("ann_excess", "mean_x_pct"):
                a, b = float(g.loc["all", metric]), float(g.loc["ex2526", metric])
                dir_rows.append({"level": src, "strategy": sname, "who": who, "metric": metric, "full": a,
                                 "ex2526": b, **direction_verdict(a, b, ra, rb), "sign_basis": "mean_x_pct",
                                 "ex2526_trades_per_offset": float(g.loc["ex2526"].get("n_trades_per_offset", np.nan))})
    direction = pd.DataFrame(dir_rows)

    # ---------------- §13.0.4 用语核对（持仓组 = "十四只"中有历史期权者；对照组），逐分段
    wording = wording_table(pooled, direction)

    # ---------------- 回测证据等级（§16 第 1 条）：A 层名字、全期；附 §13.0.1 方向核对
    nflip = direction[(direction.level == "名字") & (direction.metric == "ann_excess")].set_index(["strategy", "who"])
    ev_rows = []
    for tk in pnl.HOLD_A + pnl.HOLD_CAL + pnl.LIST_ONLY:
        for sname in EVIDENCE_STRATEGIES:
            r = by_name[(by_name.strategy == sname) & (by_name.ticker == tk) & (by_name.period == "all")]
            ann_full = ann_ex = np.nan
            if r.empty:
                grade = "无"
            else:
                r = r.iloc[0]
                ann_full = float(r.ann_excess)
                rx = by_name[(by_name.strategy == sname) & (by_name.ticker == tk) & (by_name.period == "ex2526")]
                ann_ex = float(rx.ann_excess.iloc[0]) if len(rx) else np.nan
                if r.sample_flag:
                    grade = "样本不足"
                elif isinstance(r.ci_flag, str) and r.ci_flag:
                    grade = f"有但不报 CI（{r.ci_flag}）"
                elif np.isfinite(r.ann_excess_lo) and (r.ann_excess_lo > 0 or r.ann_excess_hi < 0):
                    grade = "有且 CI 不含 0（" + ("为正" if r.ann_excess_lo > 0 else "为负") + "）"
                else:
                    grade = "有但 CI 跨 0"
            flip = bool(nflip.loc[(sname, tk), "opposite"]) if (sname, tk) in nflip.index else False
            dverd = str(nflip.loc[(sname, tk), "verdict"]) if (sname, tk) in nflip.index else ""
            ev_rows.append({"ticker": tk, "strategy": sname, "grade": grade,
                            "ann_full": ann_full, "ann_ex2526": ann_ex, "flip_ex2526": flip, "dir_ex2526": dverd,
                            "note": "仅作模型校准样本（§13.1，不单独出结论）" if tk in pnl.HOLD_CAL
                            else ("样本过短，只列出" if tk in pnl.LIST_ONLY else "")})
    for tk in pnl.NO_OPTION_DATA:
        ev_rows.append({"ticker": tk, "strategy": "", "grade": "无", "ann_full": np.nan, "ann_ex2526": np.nan,
                        "flip_ex2526": False, "dir_ex2526": "", "note": "无历史期权数据（§13.1）"})
    evidence = pd.DataFrame(ev_rows)

    # ---------------- 写出
    OUT.mkdir(parents=True, exist_ok=True)
    trades.to_parquet(OUT_DATA / "trades.parquet", index=False)
    by_name.to_csv(OUT / "metrics_by_name.csv", index=False)
    pooled.to_csv(OUT / "metrics_pooled.csv", index=False)
    cov.to_csv(OUT / "coverage.csv", index=False)
    direction.to_csv(OUT / "direction_checks.csv", index=False)
    wording.to_csv(OUT / "wording_checks.csv", index=False)
    evidence.to_csv(OUT / "evidence.csv", index=False)
    sens.to_csv(OUT / "rule_sensitivity.csv", index=False)
    outs = [OUT_DATA / "trades.parquet", OUT / "metrics_by_name.csv", OUT / "metrics_pooled.csv",
            OUT / "coverage.csv", OUT / "direction_checks.csv", OUT / "wording_checks.csv", OUT / "evidence.csv",
            OUT / "rule_sensitivity.csv"]
    manifest = {
        "script": pnl.rel(Path(__file__)), "spec": "research/cc14/MODEL_SPEC.md v0.3 §13.2–§13.3",
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runtime_sec": round(time.time() - t_start, 1),
        "inputs_sha256": {pnl.rel(p): pnl.sha256(p) for p in [pnl.PANEL, pnl.STAMPS, common.CC / "positions.csv"]},
        "parameters": {"cutoff": str(CUTOFF.date()), "n_offsets": N_OFFSETS, "n_boot": N_BOOT, "seed": SEED,
                       "coverage_min": COVERAGE_MIN, "trades_min": TRADES_MIN, "blocks_min_for_ci": BLOCKS_MIN,
                       "coverage_for_fund_bp": COVER, "dte_target": DTE_TARGET, "delta_tol": DELTA_TOL,
                       "sign_eps": SIGN_EPS, "sign_basis": "mean_x_pct（每格判断一次，年化超额沿用）", "decision_rule": "first_available（§13.1）；敏感性 week_first",
                       "strategies": [{k: v for k, v in s.items()} for s in STRATEGIES],
                       "groups": GROUPS, "periods": {k: [str(a.date()), str(b.date())] for k, (a, b) in PERIOD_RANGE.items()}},
        "outputs": {pnl.rel(p): pnl.sha256(p) for p in outs},
        "counts": {"trades": int(len(trades)), "name_rows": int(len(by_name)), "pooled_rows": int(len(pooled)),
                   "trades_on_fallback_stamps": int(trades.fallback.sum()),
                   "direction_unstable": int(direction.unstable.sum())},
    }
    (OUT / "run_manifest_strategies.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str),
                                                      encoding="utf-8")
    print(f"交易 {len(trades)} 笔（含相位），单名 {len(by_name)} 行，合并 {len(pooled)} 行，{time.time() - t_start:.0f} 秒")


if __name__ == "__main__":
    main()
