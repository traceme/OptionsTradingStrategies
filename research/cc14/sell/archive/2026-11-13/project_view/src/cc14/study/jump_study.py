"""cc14 财报跳空研究（规格 research/cc14/MODEL_SPEC.md v0.3 §5）。

做什么
1. 历史事件表：池（十四只 + 同业 15 只）2018 年起每次财报的两日跳空 J = ln(C_{d1}/C_{d_prev})（adj_close）。
2. 逐名统计：n、均值、sd、|J| 分位，按全期与 §13.0 三段。
3. 形状样本 U（事件 ≥ 12 的名字）、收缩尺度 s（k = 8，CBRS/NBIS/TEM 特例 s_pool）、归一节点；
   n ≥ 12 另给纯本股经验分布；n < 12 标"跳空样本不足"。全部按 ASOF（09-25）时点，调用 src/cc14/model/jumps.py。
4. 尺度的时点一致检验：每次事件前一日按 jumps.jump_params 预测 s，与实际 J 比较（高斯负对数似然、方差比）。
5. 当前隐含：十四只 09-25 链经 vol.chain_iv30（与 research/cc14/vol/sigma_current.csv 同一函数）得到下一次财报的
   隐含 σ_E 与剔除财报 IV30，与模型 s 比较（> 1.5·s 标记）。
6. 历史隐含 vs 实现：有 DoltHub 链的名字，财报前最后一个戳的隐含 σ_E 与实际 |J|，按段汇总——
   衡量历史上财报溢价是否偏贵。

输入（只读）
  data/cc14/prices_daily.csv、earnings_dates.csv、trading_calendar.csv、ticker_meta.csv（经 common.py）
  十四只 09-25 链（common.CHAIN_PATHS）
  data/options/iv_history/raw/dolthub/option_chain/<T>/<stamp>.csv（冻结树，_COMPLETE.json 已封存）
  data/cc14/raw/dolthub/option_chain/<T>/（FORM WDC MXL ENTG；仅当 data/cc14/raw/dolthub/_COMPLETE.json 存在时使用）
输出（只写 research/cc14/jumps/）
  events_hist.csv、name_stats.csv、shape_sample.csv、jump_nodes_current.csv、next_event.csv、
  scale_pit_eval.csv、implied_vs_realized_current.csv、implied_vs_realized_hist.csv、
  implied_vs_realized_hist_summary.csv、run_manifest.json、JUMP_STUDY.md

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/study/jump_study.py
不下单；不改任何输入文件。
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, jumps, vol  # noqa: E402  （vol.atm_term / iv30_ex_event / chain_iv30：唯一的 ATM 期限结构与事件方差口径）

OUT = common.RESEARCH / "jumps"
SPEC_VERSION = "v0.3"
ASOF = common.ASOF
SEED = 20260928
N_BOOT = 2000
PERIODS = [("P1", pd.Timestamp("1900-01-01"), pd.Timestamp("2022-12-31")),
           ("P2", pd.Timestamp("2023-01-01"), pd.Timestamp("2024-12-31")),
           ("P3", pd.Timestamp("2025-01-01"), pd.Timestamp("2026-09-30"))]
PERIOD_LABEL = {"P1": "起点–2022-12", "P2": "2023-01–2024-12", "P3": "2025-01–2026-09", "all": "全期",
                "P23": "2023-01–2026-09"}
PIT_PERIODS = ["all", "P1", "P2", "P3", "P23"]   # P23 = P2 ∪ P3（单段季度块不足 8 个时仍可给 CI）
MIN_QBLOCKS = 8                              # 季度块自助的最少块数；不足不报 CI（第 5、8 节同一规则）
RECENT_SINCE = f"{PERIODS[1][1].year} 年以来"      # P23 的起点（P2 起）
PIT_START = pd.Timestamp("2020-01-01")       # 尺度时点检验的起点（此前各名字事件太少）
K_SENS = (0, 4, 8, 16)                       # k = 0 即纯本股 sd（n ≥ 2 时）
N_RECENT = 12                                # 敏感性：只用本股最近 12 次事件的 sd（仍按 k = 8 向 s_pool 收缩）


def recent_scale(tk: str, t, jp) -> float:
    """敏感性尺度：本股最近 N_RECENT 次事件（d1 ≤ t）的 sd，按 n = min(n, N_RECENT)、k = 8 向 s_pool 收缩。"""
    J = jumps.history(t, [tk]).J.values[-N_RECENT:]
    sd = float(np.std(J, ddof=1)) if len(J) >= 2 else float("nan")
    return jumps.shrunk_scale(len(J), sd, jp.s_pool, jumps.K_SHRINK)

# 隐含 σ_E 参数（ATM 与事件方差的口径参数在 vol.py：IV_PRE_MIN_DTE、PAR_BAND、PAR_MAX_DEV、IV_MAX_DTE）
ATM_MAX_DEV = 0.05         # 跨式直接检验：最接近现价的行权价偏离 ≤ 5%（与 select_calls.ATM_MAX_DEV 相同）
HIST_LOOKBACK_DAYS = 21    # 历史：d 之前 21 个日历日内的戳
HIST_MAX_STALE = 5         # 主口径：戳距 d_prev 最多 5 个交易日
PARITY_TOL = 0.02          # 戳级质检：各到期平价现价中位数与未复权收盘偏离 > 2% 的戳剔除（§13.1）
TWO_DAY = 2.0 / 252.0      # 两日窗内的扩散方差 = σ_d²·2/252（与模型 V 的交易日口径一致）

HIST_CANON = common.DATA / "options" / "iv_history" / "raw" / "dolthub"
HIST_CC14 = common.CC / "raw" / "dolthub"
HIST_HOLD = ["MU", "INTC", "LITE", "MRVL"]                 # 十四只中冻结树有链的
HIST_CC14_NAMES = ["FORM", "WDC", "MXL", "ENTG"]
HIST_PEERS = ["ADI", "AMAT", "AMD", "AVGO", "GOOGL", "KLAC", "LRCX", "MCHP", "NVDA", "NXPI", "ON", "QCOM", "TSM", "TXN"]

READ_FILES: dict[str, str] = {}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def period_of(d: pd.Timestamp) -> str:
    for k, a, b in PERIODS:
        if a <= d <= b:
            return k
    return "out"


def group_of(tk: str) -> str:
    return "十四只" if tk in common.TICKERS14 else "同业"


def fnum(x, nd=4):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), nd)


# ------------------------------------------------------------------ 1–2 历史事件与逐名统计
def build_events() -> pd.DataFrame:
    ev = jumps.all_events()
    ev = ev[ev.valid & (ev.d1 <= ASOF)].copy()
    ev["group"] = ev.ticker.map(group_of)
    ev["period"] = ev.d.map(period_of)
    ev["absJ"] = ev.J.abs()
    cols = ["ticker", "group", "announce", "timing", "confirmed", "status", "d_prev", "d", "d1", "period",
            "C_prev", "C_d1", "J", "absJ"]
    return ev[cols].reset_index(drop=True)


def describe(J: np.ndarray) -> dict:
    J = np.asarray(J, float)
    n = len(J)
    a = np.abs(J)
    q = (lambda p: float(np.quantile(a, p)) if n else float("nan"))
    return {"n": n, "mean": float(J.mean()) if n else np.nan, "sd": float(J.std(ddof=1)) if n >= 2 else np.nan,
            "rms": float(np.sqrt(np.mean(J ** 2))) if n else np.nan, "mean_abs": float(a.mean()) if n else np.nan,
            "q50_abs": q(0.5), "q75_abs": q(0.75), "q90_abs": q(0.9), "q95_abs": q(0.95),
            "max_abs": float(a.max()) if n else np.nan, "min_J": float(J.min()) if n else np.nan,
            "max_J": float(J.max()) if n else np.nan}


VT_CACHE: dict = {}


def build_name_stats(ev: pd.DataFrame) -> pd.DataFrame:
    VT_CACHE["vt"] = volnorm_table(ev)
    rows = []
    for tk in common.POOL:
        e = ev[ev.ticker == tk]
        for per in ["all", "P1", "P2", "P3"]:
            sub = e if per == "all" else e[e.period == per]
            r = {"ticker": tk, "group": group_of(tk), "period": per, "period_label": PERIOD_LABEL[per]}
            r.update(describe(sub.J.values))
            if per == "all":
                jp = jumps.jump_params(tk, ASOF)
                r.update({"s_own": jp.s_own, "s_pool": jp.s_pool, "s_pool_rule": jp.s_pool_rule, "k": jp.k, "s": jp.s,
                          "c_J": jp.c_J(), "in_shape_sample": jp.n >= jumps.MIN_SHAPE_EVENTS,
                          "s_recent12": recent_scale(tk, ASOF, jp),
                          "s_volnorm": volnorm_scale(VT_CACHE["vt"], tk, ASOF), "sig63_asof": rv63(tk, ASOF),
                          "flag": jp.flag,
                          "first_event": e.d.min(), "last_event": e.d.max()})
                for k in K_SENS:
                    if k == 8:
                        continue
                    r[f"s_k{k}"] = (jumps.shrunk_scale(jp.n, jp.s_own, jp.s_pool, k) if k > 0
                                    else (jp.s_own if jp.n >= 2 else np.nan))
            rows.append(r)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 3 形状、节点
def build_shape(ev: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    st = jumps.pool_state(ASOF)
    h = jumps.history(ASOF)
    elig = st.stats.index[st.stats.n >= jumps.MIN_SHAPE_EVENTS]
    hs = h[h.ticker.isin(elig)].copy()
    hs["mean_own"] = hs.ticker.map(st.stats["mean"])
    hs["sd_own"] = hs.ticker.map(st.stats["sd"])
    hs["u"] = (hs.J - hs.mean_own) / hs.sd_own
    hs["weight"] = 1.0 / len(hs)
    assert np.allclose(np.sort(hs.u.values), np.sort(st.U)), "形状样本与 jumps.pool_state 不一致"
    u = hs.u.values
    m2 = np.mean((u - u.mean()) ** 2)
    summ = {"n_events": int(len(u)), "n_names": int(len(elig)), "names": list(elig),
            "mean": float(u.mean()), "sd": float(u.std(ddof=0)),
            "skew": float(np.mean((u - u.mean()) ** 3) / m2 ** 1.5),
            "excess_kurtosis": float(np.mean((u - u.mean()) ** 4) / m2 ** 2 - 3),
            "q": {str(p): float(np.quantile(u, p)) for p in [0.005, 0.01, 0.05, 0.5, 0.95, 0.99, 0.995]},
            "min": float(u.min()), "max": float(u.max()),
            "share_abs_gt_2": float(np.mean(np.abs(u) > 2)), "share_abs_gt_3": float(np.mean(np.abs(u) > 3))}
    cols = ["ticker", "d_prev", "d", "d1", "J", "mean_own", "sd_own", "u", "weight"]
    return hs[cols].reset_index(drop=True), summ


def build_nodes() -> pd.DataFrame:
    frames = []
    for tk in common.TICKERS14:
        jp = jumps.jump_params(tk, ASOF)
        x, w = jp.nodes("shrunk")
        frames.append(pd.DataFrame({"ticker": tk, "variant": "shrunk", "node": np.arange(len(x)),
                                    "u_or_Jraw": jp.shape.nodes, "weight": w, "scale": jp.s, "c_J": jp.c_J(),
                                    "J_node": x, "n_own": jp.n, "flag": jp.flag}))
        if jp.own is not None:
            x, w = jp.nodes("own")
            frames.append(pd.DataFrame({"ticker": tk, "variant": "own_empirical", "node": np.arange(len(x)),
                                        "u_or_Jraw": jp.own.nodes, "weight": w, "scale": 1.0,
                                        "c_J": float(jp.own.c_J(1.0)), "J_node": x, "n_own": jp.n, "flag": ""}))
    return pd.concat(frames, ignore_index=True)


def build_next_events() -> pd.DataFrame:
    er = common.load_earnings()
    rows = []
    for tk in common.TICKERS14:
        ne = jumps.next_event(tk, ASOF)
        if ne is None:
            rows.append({"ticker": tk})
            continue
        src = er[(er.ticker == tk) & (er.date == ne["announce"])].source
        rows.append({"ticker": tk, "announce": ne["announce"].date(), "timing": ne["timing"], "d_prev": ne["d_prev"].date(),
                     "d": ne["d"].date(), "d1": ne["d1"].date(), "confirmed": ne["confirmed"], "status": ne["status"],
                     "cal_days_to_d1": (ne["d1"] - ASOF).days, "sessions_to_d1": common.sessions_between(ASOF, ne["d1"]),
                     "in_dte_window_25_70": 25 <= (ne["d1"] - ASOF).days <= 70,
                     "note": "" if ne["confirmed"] else "未确认日期，照样计入（§5）",
                     "source": src.iloc[0] if len(src) else ""})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 4 尺度的时点一致检验
VOLNORM_WIN = 63       # 敏感性"波动标准化跳空"：事件前 63 个非财报日的 RMS 年化波动


_RV: dict = {}


def rv63(tk: str, t) -> float:
    """t（含）以前最近 63 个扩散日收益（剔除财报两日窗）的 RMS 年化波动；不足 63 个为 NaN。"""
    if tk not in _RV:
        r = common.diffusion_returns(tk)
        _RV[tk] = np.sqrt(252 * (r ** 2).rolling(VOLNORM_WIN).mean())
    x = _RV[tk][_RV[tk].index <= pd.Timestamp(t)]
    return float(x.iloc[-1]) if len(x) else float("nan")


def volnorm_table(ev: pd.DataFrame) -> pd.DataFrame:
    """每个事件的 ρ = J / σ63(d_prev)。"""
    e = ev[["ticker", "d_prev", "d1", "J"]].copy()
    e["sig63"] = [rv63(t, d) for t, d in zip(e.ticker, e.d_prev)]
    e["rho"] = e.J / e.sig63
    return e


def volnorm_scale(vt: pd.DataFrame, tk: str, t) -> float:
    """敏感性尺度（规格外）：s = σ63(t) × sd_ρ，sd_ρ 为本股 ρ 的 sd 按 k = 8 向全池 ρ-sd 中位数收缩（事件 ≥ 4 的名字）。
    直觉：跳空与当时的扩散波动成比例，波动升高的年份跳空也更大。"""
    h = vt[(vt.d1 <= pd.Timestamp(t)) & np.isfinite(vt.rho)]
    g = h.groupby("ticker").rho
    st = pd.DataFrame({"n": g.size(), "sd": g.std(ddof=1)})
    pool = float(st[st.n >= jumps.MIN_SD_EVENTS].sd.median())
    n = int(st.n.get(tk, 0))
    sd = float(st.sd.get(tk, np.nan)) if n >= 2 else float("nan")
    return rv63(tk, t) * jumps.shrunk_scale(n, sd, pool, jumps.K_SHRINK)


def scale_pit_eval(ev: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    vt = volnorm_table(ev)
    rows = []
    for _, r in ev[ev.d >= PIT_START].iterrows():
        jp = jumps.jump_params(r.ticker, r.d_prev)     # 只用 d1 ≤ d_prev 的事件
        row = {"ticker": r.ticker, "group": r.group, "d": r.d, "period": r.period, "J": r.J, "n_prior": jp.n,
               "s_pool": jp.s_pool}
        for k in K_SENS:
            row[f"s_k{k}"] = (jumps.shrunk_scale(jp.n, jp.s_own, jp.s_pool, k) if k > 0
                              else (jp.s_own if jp.n >= 2 else np.nan))
        row["s_rec12"] = recent_scale(r.ticker, r.d_prev, jp)
        row["s_volnorm"] = volnorm_scale(vt, r.ticker, r.d_prev)
        rows.append(row)
    pe = pd.DataFrame(rows)
    cand = ["s_k8", "s_k0", "s_k4", "s_k16", "s_pool", "s_rec12", "s_volnorm"]
    for c in cand:
        pe[f"nll_{c}"] = 0.5 * (np.log(pe[c] ** 2) + pe.J ** 2 / pe[c] ** 2)
    pe["quarter"] = pe.d.dt.to_period("Q").astype(str)
    rng = np.random.default_rng(SEED)
    out = []
    per_mask = {"all": pe.period.notna(), "P1": pe.period == "P1", "P2": pe.period == "P2", "P3": pe.period == "P3",
                "P23": pe.period.isin(["P2", "P3"])}
    for per in PIT_PERIODS:
        for sub_name, mask in [("全部", pe.n_prior >= 0), ("n_prior<12", pe.n_prior < 12), ("n_prior>=12", pe.n_prior >= 12)]:
            s = pe[mask & per_mask[per]]
            s = s.dropna(subset=["s_k0", "s_volnorm"])      # 共同样本：所有候选都有值
            if len(s) < 5:
                continue
            base = s["nll_s_k8"].values
            q = s.quarter.values
            uq = np.unique(q)
            idx = {k: np.where(q == k)[0] for k in uq}
            do_ci = len(uq) >= MIN_QBLOCKS          # 与第 8 节同一规则：季度块 < 8 不报 CI
            picks = ([np.concatenate([idx[k] for k in rng.choice(uq, len(uq))]) for _ in range(N_BOOT)]
                     if do_ci else [])
            J2 = s.J.values ** 2
            r = {"period": per, "subset": sub_name, "n_events": len(s), "n_quarters": len(uq)}
            for tag, col in [("k8", "s_k8"), ("rec12", "s_rec12"), ("volnorm", "s_volnorm")]:
                s2 = s[col].values ** 2
                r[f"var_ratio_{tag}"] = float(J2.sum() / s2.sum())
                bs = [J2[p].sum() / s2[p].sum() for p in picks]
                r[f"var_ratio_{tag}_ci_lo"], r[f"var_ratio_{tag}_ci_hi"] = (
                    map(float, np.quantile(bs, [0.025, 0.975])) if do_ci else (np.nan, np.nan))
            for c in cand:
                d = s[f"nll_{c}"].values - base
                r[f"mean_nll_{c}"] = float(s[f"nll_{c}"].mean())
                if c != "s_k8":
                    bs = [d[p].mean() for p in picks]
                    r[f"dnll_{c}_vs_k8"] = float(d.mean())
                    r[f"dnll_{c}_ci_lo"], r[f"dnll_{c}_ci_hi"] = (
                        map(float, np.quantile(bs, [0.025, 0.975])) if do_ci else (np.nan, np.nan))
            out.append(r)
    return pe, pd.DataFrame(out)


# ------------------------------------------------------------------ 5–6 隐含 σ_E
# ATM 期限结构与事件方差一律调用 vol.atm_term / vol.iv30_ex_event（全项目唯一口径，与 research/cc14/vol/sigma_current.csv 相同）：
# mid 价反解 Black IV（put 按平价换算），逐到期平价远期，k = ln(K/F) = 0 处插值；参考现价 = 未复权收盘；股息按 PV 扣除。
# 事件方差：有财报前到期（DTE ≥ 7）与财报后到期 ⇒ pre_post（即规格公式 σ_E² = T_post·(IV_post² − IV_pre²)）；
# 只有财报后到期（≥ 2 个）⇒ post_regression（(T, w) 带截距 OLS，截距 = σ_E²）；σ_E² < 0 时置 0。
def two_day(sE: float, sd: float) -> float:
    """两日等价 σ_J = √(σ_E² + σ_d²·2/252)：模型 s 是两日窗 J 的 sd，含两天的正常扩散；σ_d 取剔除财报的 ATM IV30。"""
    if not (np.isfinite(sE) and np.isfinite(sd)):
        return float("nan")
    return float(math.sqrt(sE ** 2 + sd ** 2 * TWO_DAY))


def varE_clipped(res: dict) -> bool:
    """vol.iv30_ex_event 把负的事件方差置 0 并在 iv_note 注明；这类事件单独计数。"""
    return "事件方差为负" in str(res.get("iv_note", ""))


def build_implied_current(nx: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for tk in common.TICKERS14:
        p = common.CHAIN_PATHS[tk]
        READ_FILES[rel(p)] = sha256(p)
        v = vol.chain_iv30(tk, ASOF)
        ne = jumps.next_event(tk, ASOF)
        jp = jumps.jump_params(tk, ASOF)
        d, d1 = ne["d"], ne["d1"]
        ev_ok = pd.notna(v["event_d"]) and pd.Timestamp(v["event_d"]) == d
        sE, sd = v["sigma_E"], v["iv30_ex"]
        sJ = two_day(sE, sd)
        rows.append({
            "ticker": tk, "S_close_raw": v["S_close_raw"], "S_chain": v["S_chain"], "S_dev": v["S_dev"],
            "S_dev_warn": v["S_dev_warn"], "S_parity_dev": v["S_parity_dev"], "n_fwd_fallback": v["n_fwd_fallback"],
            "announce": ne["announce"].date(), "d": d.date(), "d1": d1.date(), "confirmed": ne["confirmed"],
            "event_matches_vol": bool(ev_ok), "n_atm_expiries": v["n_exp"], "iv_case": v["iv_case"],
            "iv_note": v["iv_note"], "varE_clipped": varE_clipped(v),
            "iv30_raw": v["iv30_raw"], "iv30_ex": sd, "sigma_E": sE, "sigma_J2d_implied": sJ,
            "n_own": jp.n, "s_own": jp.s_own, "s_model": jp.s, "flag_small_sample": jp.flag,
            "ratio_J2d_to_s": sJ / jp.s, "ratio_E_to_s": sE / jp.s,
            "flag_gt_1p5s": bool(sJ > jumps.FLAG_RATIO * jp.s) if np.isfinite(sJ) else None,
            "flag_gt_1p5s_literal": bool(sE > jumps.FLAG_RATIO * jp.s) if np.isfinite(sE) else None,
        })
    return pd.DataFrame(rows)


def stamp_index(tree: Path, tk: str) -> pd.DataFrame:
    """戳文件 → 交易日（≤ 戳日的最后一个交易日，dolthub_provider.to_trading_date 同法），同一交易日保留戳日 = 交易日的那个。"""
    d = tree / "option_chain" / tk
    if not d.exists():
        return pd.DataFrame(columns=["stamp", "trade_date", "path"])
    files = sorted(d.glob("*.csv"))
    s = common.sessions()
    rows = []
    for f in files:
        st = pd.Timestamp(f.stem)
        i = s.searchsorted(st, side="right") - 1
        if i < 0:
            continue
        rows.append({"stamp": st, "trade_date": s[i], "path": f, "exact": st == s[i]})
    df = pd.DataFrame(rows).sort_values(["trade_date", "exact", "stamp"])
    return df.drop_duplicates("trade_date", keep="last").reset_index(drop=True)


def load_stamp(path: Path) -> pd.DataFrame:
    READ_FILES[rel(path)] = sha256(path)
    c = pd.read_csv(path)
    c["expiry"] = pd.to_datetime(c["expiry"])
    return c


def straddle_quote(c: pd.DataFrame, S: float, e1: pd.Timestamp) -> dict:
    """e1 到期、最接近现价且 C/P 都有双边报价的行权价的跨式：mid = C_mid + P_mid，bid = C_bid + P_bid。"""
    g = c[(c.expiry == e1) & (c.ask > 0) & (c.bid >= 0)]
    piv_b = g.pivot_table(index="strike", columns="option_type", values="bid", aggfunc="first")
    piv_a = g.pivot_table(index="strike", columns="option_type", values="ask", aggfunc="first")
    if not {"C", "P"}.issubset(piv_b.columns):
        return {}
    ok = piv_b[["C", "P"]].notna().all(axis=1) & piv_a[["C", "P"]].notna().all(axis=1)
    ks = piv_b.index[ok]
    if len(ks) == 0:
        return {}
    K = float(ks[np.argmin(np.abs(ks - S))])
    if abs(K / S - 1) > ATM_MAX_DEV:
        return {}
    b = float(piv_b.loc[K, "C"] + piv_b.loc[K, "P"])
    m = float((piv_b.loc[K, "C"] + piv_a.loc[K, "C"] + piv_b.loc[K, "P"] + piv_a.loc[K, "P"]) / 2)
    return {"K": K, "mid": m, "bid": b}


def build_implied_hist(ev: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    names = HIST_HOLD + HIST_PEERS
    trees = {tk: HIST_CANON for tk in names}
    cc14_ok = (HIST_CC14 / "_COMPLETE.json").exists()
    if cc14_ok:
        names += HIST_CC14_NAMES
        trees.update({tk: HIST_CC14 for tk in HIST_CC14_NAMES})
    close_raw = common.load_prices("close_raw", names)
    close_adj = common.load_prices("close", names)          # 拆股调整；与 close_raw 之比变化 ⇒ 期间有拆股
    sess = common.sessions()
    divs = common.load_dividends()
    rows, qc = [], {"cc14_tree_complete": cc14_ok, "parity_drop": 0, "no_stamp": 0, "no_canon": 0,
                    "straddle_missing": 0, "straddle_split_drop": 0}
    for tk in names:
        si = stamp_index(trees[tk], tk)
        if si.empty:
            continue
        cache: dict = {}

        evw = common.event_windows(tk)
        dv = divs[divs.ticker == tk][["ex_date", "amount"]]

        def term_at(k):
            """戳 k 的 ATM 期限结构（vol.atm_term）；戳级质检：各到期平价现价的中位数与未复权收盘偏离 ≤ 2%。"""
            if k in cache:
                return cache[k]
            r = si.iloc[k]
            c = load_stamp(r.path)
            S = float(close_raw.loc[r.trade_date, tk]) if r.trade_date in close_raw.index else float("nan")
            term, dev = None, float("nan")
            if np.isfinite(S):
                term = vol.atm_term(c, r.trade_date, common.rate(r.trade_date), S, dv)
                if term.S_parity.notna().any():
                    dev = float(np.nanmedian(term.S_parity)) / S - 1
            ok = bool(np.isfinite(dev) and abs(dev) <= PARITY_TOL)
            cache[k] = (term if ok else None, S, dev, ok, c)
            return cache[k]

        def event_at(k, e):
            """戳 k 上对事件 e 的 vol.iv30_ex_event；下一次财报不是 e（戳与 d 之间另有事件）时返回空。"""
            term, S, dev, ok, c = term_at(k)
            if not ok:
                return None
            res = vol.iv30_ex_event(term, evw, si.trade_date[k])
            if pd.isna(res["event_d"]) or pd.Timestamp(res["event_d"]) != e.d:
                return None
            return res

        e_tk = ev[(ev.ticker == tk) & (ev.d >= si.trade_date.min())]
        for _, e in e_tk.iterrows():
            lo = e.d - pd.Timedelta(days=HIST_LOOKBACK_DAYS)
            ks = list(si.index[(si.trade_date >= lo) & (si.trade_date <= e.d_prev)])
            if not ks:
                qc["no_stamp"] += 1
                continue
            row = {"ticker": tk, "group": "十四只" if tk in common.TICKERS14 else "同业对照组", "tree": rel(trees[tk]),
                   "d_prev": e.d_prev, "d": e.d, "d1": e.d1, "period": e.period, "quarter": str(e.d.to_period("Q")),
                   "J": e.J, "absJ": e.absJ}
            # 主口径（canon）：最后一个可用戳（距 d_prev ≤ 5 个交易日）上的 vol.iv30_ex_event
            got = False
            for k in reversed(ks):
                td = si.trade_date[k]
                stale = common.sessions_between(td, e.d_prev)
                if stale > HIST_MAX_STALE:
                    break
                term, S, dev, ok, c = term_at(k)
                if not ok:
                    qc["parity_drop"] += 1
                    continue
                res = event_at(k, e)
                if res is None or not np.isfinite(res["sigma_E"]):
                    continue
                post = term[term.expiry >= e.d1]
                e1 = post.expiry.iloc[0]
                sE, sd = res["sigma_E"], res["iv30_ex"]
                row.update({"stamp": si.stamp[k], "stamp_trade_date": td, "stale_sessions": stale, "S_close_raw": S,
                            "parity_dev": dev, "iv_case": res["iv_case"], "e1": e1, "iv1": float(post.atm_iv.iloc[0]),
                            "sigma_d": sd, "sigma_E": sE, "varE_clipped": varE_clipped(res),
                            "sigma_J2d": two_day(sE, sd)})
                # 直接检验（不分解 IV）：同一戳 e1 到期 ATM 跨式的价格 vs 到期时的实际赔付 |S_e1 − K|
                sq = straddle_quote(c, S, e1)
                se = sess[sess.searchsorted(e1, side="right") - 1]
                if not sq:
                    qc["straddle_missing"] += 1
                elif not np.isclose(close_raw.loc[td, tk] / close_adj.loc[td, tk],
                                    close_raw.loc[se, tk] / close_adj.loc[se, tk], rtol=1e-4):
                    qc["straddle_split_drop"] += 1
                else:
                    S_e = float(close_raw.loc[se, tk])
                    pay = abs(S_e - sq["K"])
                    row.update({"st_K": sq["K"], "st_mid": sq["mid"], "st_bid": sq["bid"], "st_S_e1": S_e,
                                "st_payoff": pay, "st_days": int((e1 - td).days),
                                "st_payoff_pct": pay / S, "st_mid_pct": sq["mid"] / S, "st_bid_pct": sq["bid"] / S,
                                "st_seller_bid_pct": (sq["bid"] - pay) / S, "st_seller_mid_pct": (sq["mid"] - pay) / S})
                got = True
                break
            if not got:
                qc["no_canon"] += 1
            # 敏感性：规格公式（最后一个 iv_case = pre_post 的戳，即有"财报前到期（DTE ≥ 7）"）
            for k in reversed(ks):
                res = event_at(k, e)
                if res is None or res["iv_case"] != "pre_post":
                    continue
                sE, sd = res["sigma_E"], res["iv30_ex"]
                row.update({"pp_stamp": si.stamp[k], "pp_sigma_d": sd, "pp_sigma_E": sE,
                            "pp_varE_clipped": varE_clipped(res), "pp_sigma_J2d": two_day(sE, sd)})
                break
            rows.append(row)
    h = pd.DataFrame(rows)
    for pre in ["", "pp_"]:
        col = f"{pre}sigma_J2d"
        if col in h:
            h[f"{pre}z"] = h.J / h[col]
            h[f"{pre}abs_ratio"] = h.absJ / h[col]
    return h, qc


def summarize_hist(h: pd.DataFrame) -> pd.DataFrame:
    """按（组, 段）与（名字, 全期）汇总。var_ratio = ΣJ²/Σσ_impl²（< 1 ⇒ 隐含偏贵）；
    straddle_ratio = mean(|J|/σ)/√(2/π)（正态下 = 1；< 1 ⇒ 按跨式口径偏贵）。CI：季度块自助，所有名字同一批季度。"""
    rng = np.random.default_rng(SEED + 1)
    out = []

    def blocks(s):
        q = s.quarter.values
        uq = np.unique(q)
        return uq, {k: np.where(q == k)[0] for k in uq}

    def one_straddle(sub, **key):
        s = sub[np.isfinite(sub.get("st_mid_pct", pd.Series(dtype=float)))]
        if len(s) == 0:
            return
        pay, mid, sb, sm = (s[c].values for c in ["st_payoff_pct", "st_mid_pct", "st_seller_bid_pct", "st_seller_mid_pct"])
        uq, idx = blocks(s)
        bs_r, bs_b = [], []
        if len(uq) >= MIN_QBLOCKS:
            for _ in range(N_BOOT):
                pick = np.concatenate([idx[k] for k in rng.choice(uq, len(uq))])
                bs_r.append(pay[pick].sum() / mid[pick].sum())
                bs_b.append(sb[pick].mean())
        r = dict(key)
        r.update({"method": "straddle", "n_events_with_implied": len(s), "n_quarters": len(uq),
                  "mean_straddle_mid_pct": float(mid.mean()), "mean_payoff_pct": float(pay.mean()),
                  "payoff_to_mid": float(pay.sum() / mid.sum()),
                  "payoff_to_mid_ci_lo": float(np.quantile(bs_r, 0.025)) if bs_r else np.nan,
                  "payoff_to_mid_ci_hi": float(np.quantile(bs_r, 0.975)) if bs_r else np.nan,
                  "seller_bid_mean_pct": float(sb.mean()),
                  "seller_bid_ci_lo": float(np.quantile(bs_b, 0.025)) if bs_b else np.nan,
                  "seller_bid_ci_hi": float(np.quantile(bs_b, 0.975)) if bs_b else np.nan,
                  "seller_mid_mean_pct": float(sm.mean()), "share_payoff_gt_mid": float(np.mean(pay > mid)),
                  "mean_days_to_e1": float(s.st_days.mean()),
                  "ci_note": "" if bs_r else f"季度块 < {MIN_QBLOCKS}，不报 CI"})
        out.append(r)

    def one(sub, method, **key):
        if method == "straddle":
            return one_straddle(sub, **key)
        col = "sigma_J2d" if method == "canon" else "pp_sigma_J2d"
        colE = "varE_clipped" if method == "canon" else "pp_varE_clipped"
        s = sub[np.isfinite(sub.get(col, pd.Series(dtype=float)))]
        if len(s) == 0:
            return
        J2, sig2, ar = s.J.values ** 2, s[col].values ** 2, s.absJ.values / s[col].values
        q = s.quarter.values
        uq = np.unique(q)
        idx = {k: np.where(q == k)[0] for k in uq}
        bs_v, bs_s = [], []
        if len(uq) >= MIN_QBLOCKS:
            for _ in range(N_BOOT):
                pick = np.concatenate([idx[k] for k in rng.choice(uq, len(uq))])
                bs_v.append(J2[pick].sum() / sig2[pick].sum())
                bs_s.append(ar[pick].mean() / math.sqrt(2 / math.pi))
        r = dict(key)
        r.update({"method": method, "n_events_with_implied": len(s), "n_quarters": len(uq),
                  "n_varE_le0": int(s[colE].fillna(False).astype(bool).sum()),
                  "mean_sigma_impl": float(s[col].mean()), "rms_J": float(np.sqrt(J2.mean())),
                  "mean_absJ": float(s.absJ.mean()),
                  "var_ratio": float(J2.sum() / sig2.sum()),
                  "var_ratio_ci_lo": float(np.quantile(bs_v, 0.025)) if bs_v else np.nan,
                  "var_ratio_ci_hi": float(np.quantile(bs_v, 0.975)) if bs_v else np.nan,
                  "straddle_ratio": float(ar.mean() / math.sqrt(2 / math.pi)),
                  "straddle_ratio_ci_lo": float(np.quantile(bs_s, 0.025)) if bs_s else np.nan,
                  "straddle_ratio_ci_hi": float(np.quantile(bs_s, 0.975)) if bs_s else np.nan,
                  "median_abs_ratio": float(np.median(ar)), "share_abs_gt_sigma": float(np.mean(ar > 1)),
                  "ci_note": "" if bs_v else f"季度块 < {MIN_QBLOCKS}，不报 CI"})
        out.append(r)

    for method in ["canon", "prepost", "straddle"]:
        for grp in ["十四只", "同业对照组", "合并"]:
            g = h if grp == "合并" else h[h.group == grp]
            for per in ["all", "P1", "P2", "P3"]:
                one(g if per == "all" else g[g.period == per], method, level="组", group=grp, ticker="", period=per)
        for tk in h.ticker.unique():
            for per in ["all", "P1", "P2", "P3"]:
                g = h[h.ticker == tk]
                one(g if per == "all" else g[g.period == per], method, level="名字",
                    group=g.group.iloc[0], ticker=tk, period=per)
    return pd.DataFrame(out)


# ------------------------------------------------------------------ 报告
def read_direction(ratio: float, lo: float, hi: float) -> str:
    """实现/隐含比的方向判定（跨式赔付/mid 与方差比同向：< 1 ⇒ 隐含偏贵）。没有 CI 时不判方向。"""
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "无 CI"
    return "偏贵" if hi < 1 else ("偏便宜" if lo > 1 else "CI 含 1")


def recent_item(G: pd.DataFrame, hist: pd.DataFrame, grp: str, per: str) -> str:
    """近段三种读数并列（跨式直接检验、canon 方差比、prepost 方差比）。
    只有三者都有 CI 且方向一致时才下方向结论；否则明说无法判定，不挑其中一个读数讲故事。"""
    keys = [(m, grp, per) for m in ["straddle", "canon", "prepost"]]
    if not all(k in G.index for k in keys):
        return ""
    st, cn, pp = (G.loc[k] for k in keys)
    reads = [read_direction(st.payoff_to_mid, st.payoff_to_mid_ci_lo, st.payoff_to_mid_ci_hi),
             read_direction(cn.var_ratio, cn.var_ratio_ci_lo, cn.var_ratio_ci_hi),
             read_direction(pp.var_ratio, pp.var_ratio_ci_lo, pp.var_ratio_ci_hi)]

    txt = (f"近段（{PERIOD_LABEL[per]}，{grp}，季度块 {int(st.n_quarters)} 个）三种读数并列："
           f"跨式赔付/mid {st.payoff_to_mid:.2f}（{ci_txt(st.payoff_to_mid_ci_lo, st.payoff_to_mid_ci_hi)}，"
           f"{int(st.n_events_with_implied)} 次，按 bid 卖出平均 {100 * st.seller_bid_mean_pct:+.2f}% S）；"
           f"canon 方差比 {cn.var_ratio:.2f}（{ci_txt(cn.var_ratio_ci_lo, cn.var_ratio_ci_hi)}，{int(cn.n_events_with_implied)} 次）；"
           f"prepost 方差比 {pp.var_ratio:.2f}（{ci_txt(pp.var_ratio_ci_lo, pp.var_ratio_ci_hi)}，{int(pp.n_events_with_implied)} 次）。"
           "三者都是实现/隐含，> 1 表示期权偏便宜、< 1 表示偏贵。")
    if all(r == "偏贵" for r in reads) or all(r == "偏便宜" for r in reads):
        txt += f"三者 CI 一致指向{reads[0]}。"
    else:
        txt += ("三者方向不一致或没有 CI，**近段财报溢价是贵是便宜无法判定**。")
    # 跨式持有到 e1：赔付里含两日窗以外的非事件行情 = ln(S_e1/S_stamp) − J（两者都是未复权收盘，近段无拆股）
    sub = hist[(hist.period == per) & np.isfinite(hist.st_mid_pct)]
    if grp != "合并":
        sub = sub[sub.group == grp]
    txt += nonevent_sentence(sub, st.mean_days_to_e1)
    return txt


def nonevent_sentence(sub: pd.DataFrame, mean_days: float) -> str:
    """跨式从报价日持有到 e1：赔付里含两日窗以外的非事件行情 = ln(S_e1/S_stamp) − J（两者都是未复权收盘，近段无拆股）。
    比较 |非事件部分| 与 |J| 的平均，方向由数据决定。"""
    if len(sub) == 0:
        return ""
    ne = float((np.log(sub.st_S_e1 / sub.S_close_raw) - sub.J).abs().mean())
    aj = float(sub.J.abs().mean())
    head = (f"另外，跨式从报价日持有到 e1，平均 {mean_days:.1f} 天，赔付里含两日窗以外的非事件行情："
            f"这 {len(sub)} 次的 |ln(S_e1/S_报价) − J| 平均 {ne:.3f}，|J| 平均 {aj:.3f}，")
    if ne > aj:
        return head + ("非事件部分大于跳空本身，跨式检验的是整张跨财报合约（含非事件天数）的定价，"
                       "不能单独读作财报跳空溢价。")
    if ne < aj:
        return head + ("跳空大于非事件部分，但赔付仍含非事件行情，跨式读数是整张跨财报合约的定价，"
                       "只能近似读作财报跳空溢价。")
    return head + "两者相当，跨式读数是整张跨财报合约的定价，不能单独读作财报跳空溢价。"


def md_table(df: pd.DataFrame, cols, fmt=None) -> str:
    fmt = fmt or {}
    lines = ["| " + " | ".join(cols.values()) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            if c in fmt and v is not None and not (isinstance(v, float) and not np.isfinite(v)):
                cells.append(fmt[c](v))
            elif v is None or (isinstance(v, float) and not np.isfinite(v)):
                cells.append("—")
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


pct = lambda x: f"{100 * x:.1f}%"     # noqa: E731
f2 = lambda x: f"{x:.2f}"             # noqa: E731
f3 = lambda x: f"{x:.3f}"             # noqa: E731


def ci_txt(lo, hi, nd=2):
    return f"CI {lo:.{nd}f}–{hi:.{nd}f}" if np.isfinite(lo) and np.isfinite(hi) else f"季度块 < {MIN_QBLOCKS}，无 CI"


# ------------------------------------------------------------------ 报告：方向与比较一律由数据判定
RATIO_BAND = (0.8, 1.25)     # 当前隐含/s 的中位数落在此区间 ⇒ "大体一致"（报告措辞阈值，不进模型）
TOP_SHARE_Q = 0.05           # 第 7 条：|J| 最大 5% 事件对 ΣJ² 的贡献


def _fin(*x) -> bool:
    return all(v is not None and np.isfinite(v) for v in x)


def nll_read(lo: float, hi: float) -> str:
    """似然差（候选 − k=8）的 CI 判读：> 0 表示候选更差。"""
    if not _fin(lo, hi):
        return "无 CI"
    return "显著更差" if lo > 0 else ("显著更好" if hi < 0 else "差别不显著")


def scale_read(lo: float, hi: float) -> str:
    """实现 ΣJ²/Σs² 的 CI 判读：> 1 表示实现跳空大于模型 s。"""
    if not _fin(lo, hi):
        return "无 CI"
    return "s 偏低" if lo > 1 else ("s 偏高" if hi < 1 else "CI 含 1")


def sign_read(lo: float, hi: float) -> str:
    if not _fin(lo, hi):
        return "无 CI"
    return "显著为正" if lo > 0 else ("显著为负" if hi < 0 else "CI 含 0")


def item2_text(a14: pd.DataFrame, st) -> str:
    """n < 12 的名字：本股在 s² 中的权重 w_own = n·s_own²/(n·s_own² + k·s_pool²)，按 ≥ 50% 判"主要来自"。"""
    small = a14[a14.n < jumps.MIN_SHAPE_EVENTS]
    parts, from_pool, from_own = [], [], []
    for r in small.itertuples():
        w = (r.n * r.s_own ** 2 / (r.n * r.s_own ** 2 + r.k * r.s_pool ** 2)) if (r.n >= 2 and _fin(r.s_own)) else 0.0
        parts.append(f"{r.ticker}（n = {r.n}，本股占 s² 的 {pct(w)}）")
        (from_own if w >= 0.5 else from_pool).append(r.ticker)
    txt = f"2. 尺度：全池 s_pool = {st.s_pool_all:.4f}，CBRS/NBIS/TEM 特例 s_pool = {st.s_pool_special:.4f}。"
    if not parts:
        return txt + f"十四只都有 ≥ {jumps.MIN_SHAPE_EVENTS} 次事件。"
    txt += f"跳空样本不足（n < {jumps.MIN_SHAPE_EVENTS}）：{'、'.join(parts)}。"
    if from_pool:
        txt += f"其中 {'、'.join(from_pool)} 的 s 主要来自 s_pool"
    if from_own:
        txt += ("；" if from_pool else "其中 ") + f"{'、'.join(from_own)} 的 s 仍以本股为主"
    return txt + "。"


def item3_text(a) -> str:
    cands = [("纯本股 sd", "s_k0"), ("只用池", "s_pool"), ("k = 4", "s_k4"), ("k = 16", "s_k16")]
    reads = {c: nll_read(a[f"dnll_{c}_ci_lo"], a[f"dnll_{c}_ci_hi"]) for _, c in cands}
    body = "，".join(f"{lab} {a[f'dnll_{c}_vs_k8']:+.3f}（{ci_txt(a[f'dnll_{c}_ci_lo'], a[f'dnll_{c}_ci_hi'], 3)}，{reads[c]}）"
                     for lab, c in cands)
    txt = (f"3. 收缩 k = {jumps.K_SHRINK} 的时点一致检验（{PIT_START.year} 起 {int(a.n_events)} 次事件，负对数似然，"
           f"差值 > 0 表示比 k = {jumps.K_SHRINK} 差）：{body}。")
    better = [lab for lab, c in cands if reads[c] == "显著更好"]
    if better:
        return txt + f"{'、'.join(better)} 显著优于 k = {jumps.K_SHRINK}：规格的 k = {jumps.K_SHRINK} 在时点检验下不是最优。"
    ext = [lab for lab, c in cands[:2] if reads[c] == "显著更差"]
    not_sig = [lab for lab, c in cands[:2] if reads[c] != "显著更差"]
    txt += ("收缩显著优于纯本股与纯池化" if not not_sig else
            (f"收缩显著优于{'、'.join(ext)}，相对{'、'.join(not_sig)}的优势不显著" if ext else
             "收缩相对纯本股、纯池化的优势都不显著"))
    ks = [c for _, c in cands[2:]]
    mx = max(abs(a[f"dnll_{c}_vs_k8"]) for c in ks)
    if all(reads[c] == "差别不显著" for c in ks):
        txt += f"；k = 4、k = 16 与 k = {jumps.K_SHRINK} 差别不显著（|差值| 最大 {mx:.3f}），数据不排斥规格的 k = {jumps.K_SHRINK}。"
    else:
        txt += f"；k = 4 {reads['s_k4']}、k = 16 {reads['s_k16']}（相对 k = {jumps.K_SHRINK}）。"
    return txt


HEAVY_KURT = 1.0   # 超额峰度 ≥ 此值称"明显厚尾"（报告措辞门槛，规格未定）


def shape_verdict(excess_kurtosis: float) -> str:
    """形状判读随超额峰度翻转：≥ HEAVY_KURT 明显厚尾；(0, HEAVY_KURT) 轻度厚尾；≤ 0 不厚于正态。"""
    if excess_kurtosis >= HEAVY_KURT:
        return "明显厚尾。"
    if excess_kurtosis > 0:
        return "形状接近正态、只有轻度厚尾；名字之间的尾部差别主要由尺度 s 体现。"
    return "尾部不厚于正态；名字之间的尾部差别主要由尺度 s 体现。"


def item4_text(P: pd.DataFrame) -> tuple[str, str]:
    """尺度校准：P1、P2、P3 点估计，2023 年以来（P23）带 CI 下结论；敏感性尺度是否"稳定改善"
    （标准：P2、P3 的方差比都比 k=8 更接近 1，且全期似然显著更好）。返回 (P23 判读, 文本)。"""
    a = P.loc[("all", "全部")]
    p1, p2, p3, p23 = (P.loc[(x, "全部")] for x in ["P1", "P2", "P3", "P23"])
    d = scale_read(p23.var_ratio_k8_ci_lo, p23.var_ratio_k8_ci_hi)
    head = {"s 偏低": "**尺度偏低**", "s 偏高": "**尺度偏高**", "CI 含 1": "尺度偏差不显著"}.get(d, "尺度校准无法判定")
    txt = (f"4. {head}：实现 ΣJ²/Σs² 在 P1 为 {p1.var_ratio_k8:.2f}（{ci_txt(p1.var_ratio_k8_ci_lo, p1.var_ratio_k8_ci_hi)}），"
           f"P2 为 {p2.var_ratio_k8:.2f}，P3 为 {p3.var_ratio_k8:.2f}；{PERIOD_LABEL['P23']} 合并 {p23.var_ratio_k8:.2f}"
           f"（{ci_txt(p23.var_ratio_k8_ci_lo, p23.var_ratio_k8_ci_hi)}，季度块 {int(p23.n_quarters)} 个）"
           "（= 1 为校准；> 1 表示实现跳空大于模型 s）。")
    lo, hi = sorted([p2.var_ratio_k8, p3.var_ratio_k8])
    if d == "s 偏低":
        txt += f"{RECENT_SINCE}实现跳空方差是按 {jumps.JUMP_START.year} 年起全部历史估计的 s² 的 {lo:.2f}–{hi:.2f} 倍（P2、P3 分段）。"
    elif d == "s 偏高":
        txt += (f"{RECENT_SINCE}实现跳空方差{'只有' if hi < 1 else '是'} s² 的 {lo:.2f}–{hi:.2f} 倍（P2、P3 分段）。")
    else:
        txt += (f"点估计 {p23.var_ratio_k8:.2f} {'> 1（指向 s 偏低）' if p23.var_ratio_k8 > 1 else '≤ 1（指向 s 偏高或校准）'}，"
                "但不能排除校准。")
    parts, stable = [], []
    for lab, tag, c in [("只用最近 12 次", "rec12", "s_rec12"), ("按事件前波动标准化", "volnorm", "s_volnorm")]:
        closer = [abs(math.log(x[f"var_ratio_{tag}"])) < abs(math.log(x.var_ratio_k8)) for x in (p2, p3)]
        nr = nll_read(a[f"dnll_{c}_ci_lo"], a[f"dnll_{c}_ci_hi"])
        where = "P2、P3 都" if all(closer) else ("只有 P2 " if closer[0] else ("只有 P3 " if closer[1] else "P2、P3 都不"))
        parts.append(f"{lab}：P2 {p2[f'var_ratio_{tag}']:.2f}、P3 {p3[f'var_ratio_{tag}']:.2f}（{where}比 k = {jumps.K_SHRINK} 更接近 1），"
                     f"全期似然差 {a[f'dnll_{c}_vs_k8']:+.3f}（{ci_txt(a[f'dnll_{c}_ci_lo'], a[f'dnll_{c}_ci_hi'], 3)}，{nr}）")
        if all(closer) and nr == "显著更好":
            stable.append(lab)
    txt += "敏感性尺度——" + "；".join(parts) + "。"
    txt += (f"{'、'.join(stable)}在两段都更接近校准且似然显著更好，可作为替代尺度候选（须改规格）。" if stable else
            "两者都不能稳定改善（标准：P2、P3 的方差比都更接近 1，且全期似然显著更好）。")
    if d == "s 偏低":
        txt += "对卖方的含义：跨财报合约的模型 E[X] 可能偏乐观，应以第 5 条的当前隐含与 §12 压力测试共同约束。"
    elif d == "s 偏高":
        txt += "对卖方的含义：跨财报合约的模型 E[X] 可能偏保守。"
    return d, txt


def item5_text(cur: pd.DataFrame, scale_dir: str) -> str:
    flag = cur[cur.flag_gt_1p5s == True].ticker.tolist()          # noqa: E712
    flag_l = cur[cur.flag_gt_1p5s_literal == True].ticker.tolist()  # noqa: E712
    rat = cur.ratio_J2d_to_s.dropna()
    med = float(rat.median())
    txt = (f"5. 当前隐含（{ASOF.date()} 链，两日等价）与模型 s 之比：{len(rat)} 只，中位数 {med:.2f}，范围 {rat.min():.2f}–{rat.max():.2f}"
           f"（高于 1 的 {int((rat > 1).sum())} 只）；超过 {jumps.FLAG_RATIO} 倍的：{'、'.join(flag) if flag else '无'}"
           f"（规格字面 σ_E > {jumps.FLAG_RATIO}·s：{'、'.join(flag_l) if flag_l else '无'}）。")
    lo, hi = RATIO_BAND
    if lo <= med <= hi:
        txt += f"中位数在 {lo}–{hi} 内：市场对下一次财报的定价与模型 s 大体一致，没有系统性高出或低于。"
        if scale_dir == "s 偏低":
            txt += (f"第 4 条显示{RECENT_SINCE}实现跳空大于 s，而市场定价与 s 相近，市场并未按近段放大的跳空定价；"
                    "两者都只是对未来跳空的估计，孰对要靠事后实现检验。")
        elif scale_dir == "s 偏高":
            txt += f"第 4 条显示{RECENT_SINCE}实现跳空小于 s，而市场定价与 s 相近；两者都只是对未来跳空的估计。"
    elif med > hi:
        txt += (f"中位数 > {hi}：市场定价系统性高于模型 s，见第 7 节。"
                + ("方向与第 4 条（s 偏低）一致。" if scale_dir == "s 偏低" else ""))
    else:
        txt += (f"中位数 < {lo}：市场定价系统性低于模型 s，见第 7 节。"
                + ("方向与第 4 条（s 偏高）一致。" if scale_dir == "s 偏高" else ""))
    return txt


def top_share(J: np.ndarray, q: float = TOP_SHARE_Q) -> tuple[int, float]:
    """|J| 最大的 ceil(q·n) 个事件对 ΣJ² 的贡献份额。"""
    J2 = np.sort(np.asarray(J, float) ** 2)[::-1]
    m = max(1, int(math.ceil(q * len(J2))))
    return m, float(J2[:m].sum() / J2.sum()) if len(J2) else float("nan")


def item7_text(G: pd.DataFrame, hist: pd.DataFrame) -> str:
    rc = G.loc[("straddle", "合并", "all")]
    sd = read_direction(rc.payoff_to_mid, rc.payoff_to_mid_ci_lo, rc.payoff_to_mid_ci_hi)
    bd = sign_read(rc.seller_bid_ci_lo, rc.seller_bid_ci_hi)
    txt = (f"7. 判断：直接检验（合并、全期）赔付/mid {rc.payoff_to_mid:.2f}（{sd}），按 bid 卖出的平均损益 "
           f"{100 * rc.seller_bid_mean_pct:+.2f}% S（{bd}）。")
    if sd == "偏贵" and bd == "显著为正":
        txt += "历史上财报溢价偏贵，且按 bid 卖出仍有显著正收益。"
    elif sd == "偏便宜" or bd == "显著为负":
        txt += "**方向相反：历史上财报期权按此口径偏便宜或卖方按 bid 显著亏损**。"
    else:
        txt += "**没有证据表明财报溢价偏贵到卖方能按 bid 获利**。"

    def direction(r):
        if not _fin(r.var_ratio_ci_lo, r.var_ratio_ci_hi):
            return f"{r.var_ratio:.2f}（无 CI）"
        return f"{r.var_ratio:.2f}，{read_direction(r.var_ratio, r.var_ratio_ci_lo, r.var_ratio_ci_hi)}"
    dc, dp = direction(G.loc[("canon", "合并", "all")]), direction(G.loc[("prepost", "合并", "all")])
    Jc = hist.loc[np.isfinite(hist.get("sigma_J2d", pd.Series(dtype=float))), "J"].values
    m, sh = top_share(Jc)
    return (txt + f"IV 分解（合并、全期方差比）：统一口径 canon {dc}；规格公式 prepost {dp}。方差比对少数大跳空敏感"
            f"（canon 样本 {len(Jc)} 次中 |J| 最大的 {m} 次贡献 ΣJ² 的 {pct(sh)}），且依赖期限结构分解的假设，只作参考，以直接检验为准。")


def boundary_text(G: pd.DataFrame) -> str:
    """§9 首条：跨式结论不能外推到价外 call。方向取自与第 7 条相同的直接检验（合并、全期），随数据翻转。"""
    rc = G.loc[("straddle", "合并", "all")]
    sd = read_direction(rc.payoff_to_mid, rc.payoff_to_mid_ci_lo, rc.payoff_to_mid_ci_hi)
    head = (f"- 这里检验的是 ATM 跨式（双向），不是备兑 call（只卖价外 call、承担右尾）。"
            f"直接检验（合并、全期）赔付/mid {rc.payoff_to_mid:.2f}（{ci_txt(rc.payoff_to_mid_ci_lo, rc.payoff_to_mid_ci_hi)}）：")
    mid = {"偏贵": "跨式偏贵，但价外 call 只承担右尾，不能直接外推为价外 call 也偏贵；",
           "偏便宜": "跨式偏便宜，但价外 call 只承担右尾，不能直接外推为价外 call 也偏便宜；",
           "CI 含 1": "跨式未见偏贵或偏便宜（CI 含 1），但这不代表价外 call 公平；"}.get(
        sd, "跨式没有 CI、无法判定方向，更不能据此推断价外 call 的定价；")
    return (head + mid + "已有研究'跨财报时 call 相对股票限价单 6/6 为负'检验的是另一个问题，"
            "本研究没有检验价外 call，既不推翻它，也不构成反证。")


def evidence_sentence(hist: pd.DataFrame, hsum: pd.DataFrame) -> str:
    """十四只的历史期权证据：直接检验在名字层面有 CI（季度块 ≥ MIN_QBLOCKS）的、有事件但无 CI 的、没有任何历史事件的。"""
    n_ev = hist[np.isfinite(hist.get("st_mid_pct", pd.Series(dtype=float)))].groupby("group").size()
    nm = hsum[(hsum.level == "名字") & (hsum.method == "straddle") & (hsum.period == "all")].set_index("ticker")
    with_ci = [t for t in common.TICKERS14 if t in nm.index and np.isfinite(nm.loc[t, "payoff_to_mid_ci_lo"])]
    no_ci = [t for t in common.TICKERS14 if t in nm.index and t not in with_ci]
    none_ = [t for t in common.TICKERS14 if t not in nm.index]
    n14, npeer = int(n_ev.get("十四只", 0)), int(n_ev.get("同业对照组", 0))
    txt = (f"- 历史样本：直接检验 十四只 {n14} 次、同业对照组 {npeer} 次"
           + ("（以同业为主，同业是事后按行业选入、并非持仓）" if npeer > n14 else "") + "。"
           f"十四只中名字层面有 CI（季度块 ≥ {MIN_QBLOCKS}）的：{'、'.join(with_ci) or '无'}；"
           f"有事件但块数不足、无 CI 的：{'、'.join(no_ci) or '无'}；没有任何历史期权证据的：{'、'.join(none_) or '无'}。")
    return txt


def impl_choices_section() -> list[str]:
    """规格 §5 没有写定、由本实现选定的口径（参数一律取自代码常量）。"""
    J = jumps
    L = ["## 10. 规格未定的实现选择（偏离登记）",
         "以下各项规格 §5 没有写定，由实现选定；改动任何一项都应先改规格。",
         "",
         f"1. s_pool 的成员门槛：只有截至 t 事件 ≥ MIN_SD_EVENTS = {J.MIN_SD_EVENTS} 次的名字计入 sd 中位数"
         "（规格只说\"同业池各名字 sd 的中位数\"；事件太少的 sd 噪声过大）。同一门槛用于 CBRS/NBIS/TEM 特例的参照名字"
         f"（{'/'.join(J.SPECIAL_REF)} 中不足 {J.MIN_SD_EVENTS} 次的不计；三者全不足时只用全池中位数）。",
         "2. s_pool 的池：十四只 + 同业（`common.POOL`，与形状样本同池），含名字本身；按 t 截断（时点一致）。",
         "3. n < 2 的退化：规格只写 n = 0 时只用 s_pool。n = 1 时样本 sd（ddof=1）无定义，实现同样只用 s_pool（n 记为 0 参与收缩）。",
         f"4. 形状样本的早期退化：规格要求事件 ≥ {J.MIN_SHAPE_EVENTS} 次的名字；在池内还没有名字达到该次数的历史决策日，"
         f"退化为事件 ≥ {J.MIN_SD_EVENTS} 次的名字，再没有就用标准正态 Gauss–Hermite 节点；`shape_mode`、`flag` 标明。",
         "5. 形状样本的权重：观测等权（规格未写；§4 的 ξ 用名字等权，这里沿用规格 §5(a)\"合并为 U\"的字面）。u 用本股均值与 ddof=1 的 sd 标准化。",
         f"6. 事件起点与价格：公布日 ≥ {J.JUMP_START.date()}（与 §4 样本池起点相同）；C 取 {J.PRICE_FIELD}（含股息总回报）；"
         "上市或复牌前（`ticker_meta.first_valid_date`）的价格不用；同一名字同一 d 重复的只留第一行；"
         "窗口跨 `common.EXTRA_EXCLUDED` 的日子（WDC 分拆日）剔除。",
         f"7. 纯本股经验分布（n ≥ {J.MIN_SHAPE_EVENTS}）：节点为原始 J（不去均值），scale = 1，按 c_J 归一。",
         "8. 一个合约期内跨两次财报：两次独立跳空按节点卷积；n_ex 为各事件 |{d, d1} ∩ (t, e]| 之和。",
         f"9. 隐含对照的比较口径：模型 s 是两日窗 J 的 sd（含两天正常扩散），所以 > {J.FLAG_RATIO}·s 标记的主口径用两日等价 "
         "σ_J = √(σ_E² + IV30_ex²·2/252)，规格字面 σ_E > 1.5·s 另列。没有财报前到期时用 post_regression 求 σ_E²；σ_E² < 0 置 0。",
         f"10. \"财报前一日隐含 σ_E\"：取交易日 ≤ d_prev、距 d_prev ≤ {HIST_MAX_STALE} 个交易日的最后一个戳；"
         f"各到期平价现价中位数与收盘偏离 > {PARITY_TOL:.0%} 的戳剔除。另加规格外的 ATM 跨式直接检验。",
         f"11. 时点检验与敏感性（规格外，只作检验）：k ∈ {{{', '.join(str(k) for k in K_SENS)}}}、最近 {N_RECENT} 次、"
         f"事件前 {VOLNORM_WIN} 日波动标准化；CI 为季度块自助，块 < {MIN_QBLOCKS} 不报。",
         f"12. 报告措辞门槛（不进模型）：形状判读按 U 的超额峰度，≥ {HEAVY_KURT} 称明显厚尾、(0, {HEAVY_KURT}) 称轻度厚尾、≤ 0 称不厚于正态；"
         f"当前隐含/s 中位数落在 {RATIO_BAND[0]}–{RATIO_BAND[1]} 称与模型大体一致；方向句只在 CI 不含 1（或 0）时下结论。",
         ""]
    return L


def write_report(ev, ns, shape_sum, nx, pit_sum, cur, hist, hsum, qc, manifest):
    st = jumps.pool_state(ASOF)
    a14 = ns[(ns.period == "all") & ns.ticker.isin(common.TICKERS14)].copy()
    a14["order"] = a14.ticker.map({t: i for i, t in enumerate(common.TICKERS14)})
    a14 = a14.sort_values("order")
    G = hsum[hsum.level == "组"].set_index(["method", "group", "period"])
    P = pit_sum.set_index(["period", "subset"])
    L = []
    L.append("# cc14 财报跳空 J：模型参数与研究（§5）")
    L.append("")
    L.append(f"由 `src/cc14/study/jump_study.py` 生成（{manifest['run_at_utc']} UTC）。模型 API 在 `src/cc14/model/jumps.py`。"
             f"本文所有数字来自同目录 CSV；规格见 `research/cc14/MODEL_SPEC.md` {SPEC_VERSION} §5。ASOF = {ASOF.date()}。")
    L.append("")
    # ---------------------------------------------------------------- 1
    L.append("## 1. 结论要点")
    L.append(f"1. 样本：池内 {ev.ticker.nunique()} 只、{len(ev)} 次财报（公布日 ≥ {jumps.JUMP_START.date()}，d1 ≤ {ASOF.date()}）。形状样本 U 来自 {shape_sum['n_names']} 只、"
             f"{shape_sum['n_events']} 次。按名字标准化后 U 的超额峰度 {shape_sum['excess_kurtosis']:.2f}，|u| > 3 占 "
             f"{pct(shape_sum['share_abs_gt_3'])}（正态 0.3%）："
             + shape_verdict(shape_sum["excess_kurtosis"]))
    L.append(item2_text(a14, st))
    a = P.loc[("all", "全部")]
    L.append(item3_text(a))
    scale_dir, item4 = item4_text(P)
    L.append(item4)
    L.append(item5_text(cur, scale_dir))
    for grp in ["十四只", "同业对照组", "合并"]:
        k = ("straddle", grp, "all")
        if k not in G.index:
            continue
        r = G.loc[k]
        v2, vp = G.loc[("canon", grp, "all")], G.loc[("prepost", grp, "all")]
        L.append(f"6{'abc'[['十四只', '同业对照组', '合并'].index(grp)]}. 历史（{grp}，全期 {int(r.n_events_with_implied)} 次）："
                 f"跨财报 ATM 跨式的实际赔付/报价 mid = {r.payoff_to_mid:.2f}（{ci_txt(r.payoff_to_mid_ci_lo, r.payoff_to_mid_ci_hi)}），"
                 f"按 bid 卖出的平均损益 {100 * r.seller_bid_mean_pct:+.2f}% S（{ci_txt(100 * r.seller_bid_ci_lo, 100 * r.seller_bid_ci_hi)} 个百分点）。"
                 f"IV 分解口径的实现/隐含方差比：统一口径 canon {v2.var_ratio:.2f}（{ci_txt(v2.var_ratio_ci_lo, v2.var_ratio_ci_hi)}），"
                 f"规格公式 prepost {vp.var_ratio:.2f}（{ci_txt(vp.var_ratio_ci_lo, vp.var_ratio_ci_hi)}）。")
    L.append(item7_text(G, hist))
    item8 = recent_item(G, hist, "十四只", "P3")
    if item8:
        L.append("8. " + item8)
    L.append("")
    # ---------------------------------------------------------------- 2
    nth = ev.sort_values("d1").groupby("ticker").d1.apply(
        lambda x: x.iloc[jumps.MIN_SHAPE_EVENTS - 1] if len(x) >= jumps.MIN_SHAPE_EVENTS else pd.NaT).dropna()
    first12, first12_tk = nth.min(), nth.idxmin()
    L.append("## 2. 口径")
    L.append("- 两日窗：d = 公布日（非交易日取其后第一个交易日），J = ln(C_{d1}/C_{d_prev})，C = adj_close。不区分 BMO/AMC（时段标签常错）。")
    L.append("- 时点一致：`jumps.jump_params(ticker, t)` 只用 d1 ≤ t 的事件，池内均值、sd、U、s_pool 都按 t 截断。"
             f"池内第一次有名字达到 {jumps.MIN_SHAPE_EVENTS} 次事件是 {first12.date()}（{first12_tk}），此前形状退化为事件 ≥ "
             f"{jumps.MIN_SD_EVENTS} 的名字（`shape_mode`、`flag` 标明）。")
    L.append(f"- 形状：事件 ≥ {jumps.MIN_SHAPE_EVENTS} 次的名字，u = (J − 本股均值)/本股 sd（ddof=1），合并后观测等权。")
    L.append(f"- 尺度：s² = (n·s_own² + k·s_pool²)/(n + k)，k = {jumps.K_SHRINK}；n < 2 时只用 s_pool（n 记为 0）。"
             f"s_pool = 事件 ≥ {jumps.MIN_SD_EVENTS} 次的名字的 sd 中位数；CBRS、NBIS、TEM 取 max(NBIS/CRWV/TEM 中位数, 全池中位数)。")
    L.append("- 节点：J = s·U − c_J(s)，c_J = ln Σ w·e^{s·U}，保证 E[e^J] = 1（漂移全部由 μ 承担）。"
             f"n ≥ {jumps.MIN_SHAPE_EVENTS} 另给纯本股经验分布（原始 J，同样归一）。规格没有写定的实现选择见第 10 节。")
    L.append("- 未来合约：t < d1 ≤ e 计入 J，n_ex = |{d, d1} ∩ (t, e]|；d ≤ e < d1 不计 J，n_ex = 1（`jumps.cross_info`）。未确认日期照样计入并标注。")
    L.append("")
    # ---------------------------------------------------------------- 3
    L.append("## 3. 十四只的跳空参数（ASOF）")
    L.append("s（k=8）是模型基准；k=4、k=16、最近 12 次、波动标准化只作敏感性（见第 5 节）。")
    L.append("")
    L.append(md_table(a14, {"ticker": "名字", "n": "n", "mean": "均值", "sd": "s_own", "s_pool": "s_pool", "s": "s（k=8）",
                            "s_k4": "k=4", "s_k16": "k=16", "s_recent12": "最近 12 次", "s_volnorm": "波动标准化",
                            "q90_abs": "\\|J\\| q90", "max_abs": "\\|J\\| 最大", "c_J": "c_J", "flag": "标注"},
                      {"mean": f3, "sd": f3, "s_pool": f3, "s": f3, "s_k4": f3, "s_k16": f3, "s_recent12": f3,
                       "s_volnorm": f3, "q90_abs": f3, "max_abs": f3, "c_J": lambda x: f"{x:.4f}"}))
    L.append("")
    L.append("逐名分段 sd（括号内为事件数；P1 = 起点–2022-12，P2 = 2023–2024，P3 = 2025–2026-09）：")
    L.append("")
    piv = ns[ns.ticker.isin(common.TICKERS14)].pivot(index="ticker", columns="period", values="sd").reindex(common.TICKERS14)
    pivn = ns[ns.ticker.isin(common.TICKERS14)].pivot(index="ticker", columns="period", values="n").reindex(common.TICKERS14)
    tb = pd.DataFrame({"ticker": piv.index})
    for p in ["P1", "P2", "P3"]:
        tb[p] = [f"{piv.loc[t, p]:.3f}（{int(pivn.loc[t, p])}）" if np.isfinite(piv.loc[t, p]) else f"—（{int(pivn.loc[t, p])}）"
                 for t in piv.index]
    L.append(md_table(tb, {"ticker": "名字", "P1": "P1", "P2": "P2", "P3": "P3"}))
    L.append("")
    # ---------------------------------------------------------------- 4
    L.append("## 4. 形状样本 U")
    q = shape_sum["q"]
    L.append(f"- {shape_sum['n_names']} 只、{shape_sum['n_events']} 次；sd {shape_sum['sd']:.3f}，偏度 {shape_sum['skew']:.2f}，"
             f"超额峰度 {shape_sum['excess_kurtosis']:.2f}；分位 0.5% {q['0.005']:.2f}、1% {q['0.01']:.2f}、5% {q['0.05']:.2f}、"
             f"95% {q['0.95']:.2f}、99% {q['0.99']:.2f}、99.5% {q['0.995']:.2f}；最小 {shape_sum['min']:.2f}，最大 {shape_sum['max']:.2f}。")
    L.append(f"- |u| > 2 占 {pct(shape_sum['share_abs_gt_2'])}（正态 4.6%），|u| > 3 占 {pct(shape_sum['share_abs_gt_3'])}（正态 0.3%）。"
             "按本股 sd 标准化会压缩尾部（样本 sd 本身被大跳空抬高），所以 U 的厚尾程度是下限。")
    L.append("- 明细：`shape_sample.csv`；当前节点（每只 shrunk 与 own_empirical 两套）：`jump_nodes_current.csv`。")
    L.append("")
    # ---------------------------------------------------------------- 5
    L.append("## 5. 尺度的时点一致检验（scale_pit_eval.csv、scale_pit_events.csv）")
    L.append(f"{PIT_START.date()} 起每次事件，用事件前一日（d_prev）的信息预测 s，按高斯负对数似然 ½(ln s² + J²/s²) 比较。"
             f"差值 = 候选 − 基准（k=8），正数表示候选更差；方差比与差值的 CI 为季度块自助 {N_BOOT} 次，季度块 < {MIN_QBLOCKS} 不报 CI"
             f"（P23 = P2 ∪ P3 合并，用于在单段块数不足时判定近段方向）。共同样本要求所有候选都有值（n_prior ≥ 2）。"
             f"'最近 12 次' = 本股最近 12 次的 sd 再按 k=8 收缩；'波动标准化' = 事件前 {VOLNORM_WIN} 个扩散日 RMS 波动 × ρ = J/σ63 的收缩 sd（规格外，只作检验）。")
    L.append("")
    L.append(md_table(pit_sum, {"period": "段", "subset": "子集", "n_events": "事件", "var_ratio_k8": "ΣJ²/Σs²",
                                "var_ratio_rec12": "同（最近12）", "var_ratio_volnorm": "同（波动标准化）",
                                "dnll_s_k0_vs_k8": "纯本股", "dnll_s_k4_vs_k8": "k=4", "dnll_s_k16_vs_k8": "k=16",
                                "dnll_s_pool_vs_k8": "只用池", "dnll_s_rec12_vs_k8": "最近12", "dnll_s_volnorm_vs_k8": "波动标准化"},
                      {"var_ratio_k8": f2, "var_ratio_rec12": f2, "var_ratio_volnorm": f2, "dnll_s_k0_vs_k8": f3,
                       "dnll_s_k4_vs_k8": f3, "dnll_s_k16_vs_k8": f3, "dnll_s_pool_vs_k8": f3, "dnll_s_rec12_vs_k8": f3,
                       "dnll_s_volnorm_vs_k8": f3}))
    L.append("")
    L.append("方差比与各差值的 95% CI 见 CSV 的 `*_ci_lo`、`*_ci_hi` 列。")
    L.append("")
    # ---------------------------------------------------------------- 6
    L.append("## 6. 下一次财报（next_event.csv）")
    L.append(md_table(nx, {"ticker": "名字", "announce": "公布日", "timing": "时段", "d": "d", "d1": "d1", "confirmed": "已确认",
                           "status": "状态", "cal_days_to_d1": "距 d1 日历日"}))
    L.append("")
    conf = nx[nx.confirmed == True].ticker.tolist()  # noqa: E712
    allx = nx[nx.cal_days_to_d1 <= 25].ticker.tolist()
    part = nx[(nx.cal_days_to_d1 > 25) & (nx.cal_days_to_d1 <= 70)].ticker.tolist()
    none_ = nx[nx.cal_days_to_d1 > 70].ticker.tolist()
    L.append(f"已确认日期：{'、'.join(conf) if conf else '无'}；其余为估计日期。按 25–70 天的合约范围："
             f"d1 在 25 天内（全部合约都跨财报）{'、'.join(allx) if allx else '无'}；"
             f"d1 在 26–70 天（到期 ≥ d1 的合约跨财报）{'、'.join(part) if part else '无'}；"
             f"d1 在 70 天后（都不跨）{'、'.join(none_) if none_ else '无'}。")
    L.append("")
    # ---------------------------------------------------------------- 7
    L.append("## 7. 当前隐含跳空 vs 模型尺度（implied_vs_realized_current.csv）")
    L.append("- 口径（唯一，与 `research/cc14/vol/sigma_current.csv` 的 sigma_E_implied、iv30_ex 相同）：调用 `vol.chain_iv30`，即 "
             "`vol.atm_term`（mid 价反解 Black IV，put 按平价换算为 call；逐到期平价远期；在 k = ln(K/F) = 0 处按两侧行权价插值；"
             f"参考现价用 {ASOF.date()} 未复权收盘，股息按 PV 扣除）+ `vol.iv30_ex_event`（事件方差）。")
    L.append(f"- 事件方差：有财报前到期（DTE ≥ {vol.IV_PRE_MIN_DTE}）与财报后到期时为规格公式 pre_post，σ_E² = T_post·(IV_post² − IV_pre²)；"
             "只有财报后到期时为 post_regression（前 4 个财报后到期（vol.iv30_ex_event）的 (T, w) 带截距 OLS，截距 = σ_E²）。落在 [d, d1) 的到期不用；σ_E² < 0 时置 0。")
    L.append("- 比较口径：模型的 s 是两日窗 J 的 sd，含两天的正常扩散；σ_E 只是超额方差。主比较（§5 的 > 1.5·s 标记）用两日等价 "
             "σ_J = √(σ_E² + IV30_ex²·2/252)；规格字面的 σ_E > 1.5·s 另列一栏。")
    dmax = cur.S_dev.abs()
    L.append("- 修订 2026-09-28：此前本节（与第 8 节）用链文件的供应商 implied_volatility 列、取最接近链内 underlying_price 的行权价，"
             "与 vol 研究的 σ_E 不一致。现统一为 vol 口径，两份输出同一函数、同一数字；"
             "`test_jumps.TestImpliedHelpers.test_current_equals_vol` 核对。"
             f"规格 v0.3：8 只 Cboe 链已按收盘重建（`fetch_chains.py`），本次链内 underlying_price 与未复权收盘的最大偏离 "
             f"{100 * dmax.max():.2f}%（{cur.ticker[dmax.idxmax()]}），报警阈值 {100 * vol.S_DEV_WARN:.1f}%。")
    clip = cur[cur.varE_clipped].ticker.tolist()
    if clip:
        L.append(f"- 事件方差为负、置 0 的：{'、'.join(clip)}（期限结构看不出财报溢价，σ_J 只剩两日扩散）。")
    L.append("")
    L.append(md_table(cur, {"ticker": "名字", "d1": "d1", "confirmed": "已确认", "iv_case": "分解", "iv30_raw": "IV30",
                            "iv30_ex": "IV30_ex", "sigma_E": "σ_E", "sigma_J2d_implied": "两日 σ_J 隐含",
                            "s_model": "模型 s", "ratio_J2d_to_s": "隐含/s",
                            "flag_gt_1p5s": ">1.5s", "flag_gt_1p5s_literal": ">1.5s（字面）"},
                      {"iv30_raw": pct, "iv30_ex": pct, "sigma_E": f3, "sigma_J2d_implied": f3,
                       "s_model": f3, "ratio_J2d_to_s": f2}))
    warn = cur[cur.S_dev_warn.astype(bool)]
    L.append("")
    if not len(warn):
        L.append(f"§1 核对：{len(cur)} 只链文件 underlying_price 与 {ASOF.date()} 未复权收盘的偏离都 ≤ {100 * vol.S_DEV_WARN:.1f}%，无报警。")
    else:
        L.append(f"§1 报警——链文件 underlying_price 与 {ASOF.date()} 未复权收盘偏离 > {100 * vol.S_DEV_WARN:.1f}%（本口径用未复权收盘与平价远期，不用该字段；链的报价时点需由数据方核实）："
                 + "；".join(f"{r.ticker} {r.S_chain:.2f} vs {r.S_close_raw:.2f}（{100 * r.S_dev:+.1f}%）" for r in warn.itertuples()))
    L.append("")
    # ---------------------------------------------------------------- 8
    L.append("## 8. 历史：财报前隐含 vs 实现（implied_vs_realized_hist.csv、implied_vs_realized_hist_summary.csv）")
    L.append(f"- 名字：十四只中冻结树有链的 {'、'.join(HIST_HOLD)}；同业对照组（非持仓选入）{'、'.join(HIST_PEERS)}。"
             + ("FORM WDC MXL ENTG 已纳入（data/cc14/raw/dolthub/_COMPLETE.json 存在）。" if qc["cc14_tree_complete"] else
                "FORM WDC MXL ENTG 未纳入：`data/cc14/raw/dolthub/_COMPLETE.json` 不存在（后台下载未完成），按约定不用；下载完成后重跑本脚本即自动纳入。"))
    hnames = HIST_HOLD + HIST_PEERS + (HIST_CC14_NAMES if qc["cc14_tree_complete"] else [])
    miss = [t for t in hnames if t not in set(hist.loc[hist.sigma_J2d.notna(), "ticker"])]
    cases = hist.loc[hist.sigma_J2d.notna(), "iv_case"].value_counts()
    case_txt = "、".join(f"{k} {v} 次" for k, v in cases.items())
    L.append(f"- 戳：财报前最后一个戳（交易日 ≤ d_prev，距 d_prev ≤ {HIST_MAX_STALE} 个交易日）。ATM 期限结构与事件方差用与当前链相同的 "
             "`vol.atm_term` + `vol.iv30_ex_event`（现价 = 戳日未复权收盘，利率 = 戳日 ^IRX，股息按 PV 扣除；不用供应商 IV 列）。"
             f"戳级质检：各到期平价现价的中位数与收盘偏离 > {PARITY_TOL:.0%} 的戳剔除（{qc['parity_drop']} 次）。"
             f"主口径没有可用事件的名字：{'、'.join(miss) or '无'}。"
             + f"事件在链覆盖期内但 {HIST_LOOKBACK_DAYS} 天内无戳 {qc['no_stamp']} 次；有戳但主口径不可用 {qc['no_canon']} 次。")
    L.append("- 三种口径：")
    L.append("  - **直接检验（straddle）**：同一戳、第一个 ≥ d1 的到期 e1、最接近现价的 ATM 跨式；报价 mid 与 bid 对比到期实际赔付 |S_e1 − K|。"
             "不做任何 IV 分解，是'财报期权是否偏贵'最直接的度量。赔付期含 e1 前的非财报日（平均见表）。")
    only_post = set(cases.index) == {"post_regression"}
    L.append("  - canon（统一口径）：上述戳上的 `vol.iv30_ex_event`。d_prev 附近的戳"
             + ("都没有" if only_post else "多数没有" if cases.get("post_regression", 0) > cases.sum() / 2 else "部分没有")
             + f" DTE ≥ {vol.IV_PRE_MIN_DTE} 的财报前到期，分解方式计数：{case_txt}（iv_case 列）；σ_J = √(σ_E² + IV30_ex²·2/252)。")
    L.append(f"  - prepost（规格公式）：d 前 {HIST_LOOKBACK_DAYS} 天内最后一个 iv_case = pre_post（有 DTE ≥ {vol.IV_PRE_MIN_DTE} 的财报前到期）的戳。")
    L.append("- 指标：赔付/mid（< 1 ⇒ 报价偏贵）；卖方按 bid 的平均损益（% S，未计费用与利息）；方差比 = ΣJ²/Σσ_J²；"
             f"跨式比 = mean(|J|/σ_J)/√(2/π)。CI 为季度块自助 {N_BOOT} 次，所有名字同一批季度；块 < {MIN_QBLOCKS} 不报 CI。")
    L.append("")
    g = hsum[(hsum.level == "组") & (hsum.method == "straddle")].copy()
    g["段"] = g.period.map(PERIOD_LABEL)
    for c in ["seller_bid_mean_pct", "seller_bid_ci_lo", "seller_bid_ci_hi", "seller_mid_mean_pct", "mean_straddle_mid_pct",
              "mean_payoff_pct"]:
        g[c] = 100 * g[c]
    L.append("**直接检验：跨财报 ATM 跨式，按组与段**")
    L.append("")
    L.append(md_table(g, {"group": "组", "段": "段", "n_events_with_implied": "事件", "mean_days_to_e1": "平均天数",
                          "mean_straddle_mid_pct": "mid %S", "mean_payoff_pct": "赔付 %S", "payoff_to_mid": "赔付/mid",
                          "payoff_to_mid_ci_lo": "CI 下", "payoff_to_mid_ci_hi": "CI 上", "seller_bid_mean_pct": "卖方@bid %S",
                          "seller_bid_ci_lo": "CI 下", "seller_bid_ci_hi": "CI 上", "seller_mid_mean_pct": "卖方@mid %S"},
                      {"mean_days_to_e1": lambda x: f"{x:.1f}", "mean_straddle_mid_pct": f2, "mean_payoff_pct": f2,
                       "payoff_to_mid": f2, "payoff_to_mid_ci_lo": f2, "payoff_to_mid_ci_hi": f2, "seller_bid_mean_pct": f2,
                       "seller_bid_ci_lo": f2, "seller_bid_ci_hi": f2, "seller_mid_mean_pct": f2}))
    L.append("")
    for method, title in [("canon", "IV 分解 canon（统一口径）"), ("prepost", "IV 分解 prepost（规格公式）")]:
        g = hsum[(hsum.level == "组") & (hsum.method == method)].copy()
        g["段"] = g.period.map(PERIOD_LABEL)
        L.append(f"**{title}，按组与段**")
        L.append("")
        L.append(md_table(g, {"group": "组", "段": "段", "n_events_with_implied": "事件", "mean_sigma_impl": "平均隐含 σ_J",
                              "rms_J": "实现 RMS(J)", "var_ratio": "方差比", "var_ratio_ci_lo": "CI 下", "var_ratio_ci_hi": "CI 上",
                              "straddle_ratio": "跨式比", "straddle_ratio_ci_lo": "CI 下", "straddle_ratio_ci_hi": "CI 上",
                              "n_varE_le0": "σ_E²≤0"},
                          {"mean_sigma_impl": f3, "rms_J": f3, "var_ratio": f2, "var_ratio_ci_lo": f2, "var_ratio_ci_hi": f2,
                           "straddle_ratio": f2, "straddle_ratio_ci_lo": f2, "straddle_ratio_ci_hi": f2,
                           "n_varE_le0": lambda x: str(int(x))}))
        L.append("")
    g = hsum[(hsum.level == "名字") & (hsum.method == "straddle") & (hsum.period == "all")].copy()
    g["order"] = (g.group != "十四只").astype(int)
    g = g.sort_values(["order", "ticker"])
    for c in ["seller_bid_mean_pct", "seller_bid_ci_lo", "seller_bid_ci_hi"]:
        g[c] = 100 * g[c]
    v2 = hsum[(hsum.level == "名字") & (hsum.method == "canon") & (hsum.period == "all")].set_index("ticker")
    g["var_ratio_canon"] = g.ticker.map(v2.var_ratio)
    L.append("**逐名全期（直接检验，附 canon 方差比）**")
    L.append("")
    L.append(md_table(g, {"ticker": "名字", "group": "组", "n_events_with_implied": "事件", "payoff_to_mid": "赔付/mid",
                          "payoff_to_mid_ci_lo": "CI 下", "payoff_to_mid_ci_hi": "CI 上", "seller_bid_mean_pct": "卖方@bid %S",
                          "seller_bid_ci_lo": "CI 下", "seller_bid_ci_hi": "CI 上", "var_ratio_canon": "canon 方差比"},
                      {"payoff_to_mid": f2, "payoff_to_mid_ci_lo": f2, "payoff_to_mid_ci_hi": f2, "seller_bid_mean_pct": f2,
                       "seller_bid_ci_lo": f2, "seller_bid_ci_hi": f2, "var_ratio_canon": f2}))
    L.append("")
    # ---------------------------------------------------------------- 9
    L.append("## 9. 解读边界")
    L.append(boundary_text(G))
    Jc = hist.loc[np.isfinite(hist.sigma_J2d), "J"].values
    m, sh = top_share(Jc)
    L.append(f"- 方差比对少数大跳空敏感（canon 样本 |J| 最大的 {m} 次占 ΣJ² 的 {pct(sh)}）；赔付/mid 与跨式比按 |J| 而不是 J² 计，"
             "受单个大跳空的影响较小。")
    L.append(evidence_sentence(hist, hsum))
    L.append("- 未确认的财报日（估计值）若与实际相差数天，当前合约是否跨财报可能判错；估计法的历史误差见 `research/cc14/data/DATA_REPORT_events.md` §2.4。")
    L.append("- IV 分解依赖'财报只加一次性方差、扩散方差在各到期相同'的假设，受期限结构噪声影响大，只作参考；直接检验不依赖该假设。")
    L.append("")
    L.extend(impl_choices_section())
    L.append("## 11. 文件")
    for k, v in manifest["outputs"].items():
        L.append(f"- `{k}`：{v['rows']} 行")
    L.append("- `research/cc14/jumps/run_manifest.json`：输入 sha256、参数、质检计数")
    (OUT / "JUMP_STUDY.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for p in [common.CC / "prices_daily.csv", common.CC / "earnings_dates.csv", common.CC / "trading_calendar.csv",
              common.CC / "ticker_meta.csv", common.CC / "dividends.csv", common.DATA / "aux" / "dtb3_daily.csv",
              HIST_CANON / "_COMPLETE.json", ROOT / "src" / "cc14" / "model" / "vol.py",
              ROOT / "src" / "cc14" / "model" / "jumps.py", ROOT / "src" / "cc14" / "model" / "common.py",
              ROOT / "src" / "cc14" / "model" / "core.py", Path(__file__).resolve()]:
        READ_FILES[rel(p)] = sha256(p)
    if (HIST_CC14 / "_COMPLETE.json").exists():   # cc14 树只在完成后纳入，其完成标记一并记录
        READ_FILES[rel(HIST_CC14 / "_COMPLETE.json")] = sha256(HIST_CC14 / "_COMPLETE.json")

    ev = build_events()
    ns = build_name_stats(ev)
    shape, shape_sum = build_shape(ev)
    nodes = build_nodes()
    nx = build_next_events()
    pe, pit_sum = scale_pit_eval(ev)
    cur = build_implied_current(nx)
    hist, qc = build_implied_hist(ev)
    hsum = summarize_hist(hist)

    outs = {"events_hist.csv": ev, "name_stats.csv": ns, "shape_sample.csv": shape, "jump_nodes_current.csv": nodes,
            "next_event.csv": nx, "scale_pit_eval.csv": pit_sum, "scale_pit_events.csv": pe,
            "implied_vs_realized_current.csv": cur, "implied_vs_realized_hist.csv": hist,
            "implied_vs_realized_hist_summary.csv": hsum}
    for name, df in outs.items():
        df.to_csv(OUT / name, index=False, float_format="%.6g")

    dolt_files = sorted(k for k in READ_FILES if "/option_chain/" in k)
    digest = hashlib.sha256("\n".join(f"{k} {READ_FILES[k]}" for k in dolt_files).encode()).hexdigest()
    manifest = {
        "script": rel(Path(__file__)),
        "model_module": "src/cc14/model/jumps.py",
        "spec": f"research/cc14/MODEL_SPEC.md {SPEC_VERSION} §5",
        "run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "asof": str(ASOF.date()),
        "inputs": {k: v for k, v in READ_FILES.items() if "/option_chain/" not in k},
        "dolthub_chain_files": {"count": len(dolt_files), "combined_sha256": digest,
                                "by_ticker": pd.Series([k.split("/option_chain/")[1].split("/")[0] for k in dolt_files])
                                .value_counts().sort_index().to_dict() if dolt_files else {}},
        "parameters": {"K_SHRINK": jumps.K_SHRINK, "MIN_SHAPE_EVENTS": jumps.MIN_SHAPE_EVENTS,
                       "MIN_SD_EVENTS": jumps.MIN_SD_EVENTS, "SPECIAL_NAMES": jumps.SPECIAL_NAMES,
                       "SPECIAL_REF": jumps.SPECIAL_REF, "FLAG_RATIO": jumps.FLAG_RATIO, "PRICE_FIELD": jumps.PRICE_FIELD,
                       "JUMP_START": str(jumps.JUMP_START.date()), "PERIODS": {k: [str(a.date()), str(b.date())] for k, a, b in PERIODS},
                       "PIT_START": str(PIT_START.date()), "K_SENS": K_SENS,
                       "vol.IV_PRE_MIN_DTE": vol.IV_PRE_MIN_DTE, "vol.IV_MAX_DTE": vol.IV_MAX_DTE,
                       "vol.PAR_BAND": vol.PAR_BAND, "vol.PAR_MAX_DEV": vol.PAR_MAX_DEV,
                       "implied_routine": "vol.atm_term + vol.iv30_ex_event（当前链经 vol.chain_iv30）",
                       "ATM_MAX_DEV": ATM_MAX_DEV, "HIST_LOOKBACK_DAYS": HIST_LOOKBACK_DAYS,
                       "HIST_MAX_STALE": HIST_MAX_STALE, "PARITY_TOL": PARITY_TOL, "TWO_DAY": TWO_DAY,
                       "N_BOOT": N_BOOT, "SEED": SEED, "MIN_QBLOCKS": MIN_QBLOCKS, "PIT_PERIODS": PIT_PERIODS,
                       "RATIO_BAND": RATIO_BAND, "TOP_SHARE_Q": TOP_SHARE_Q, "N_RECENT": N_RECENT,
                       "VOLNORM_WIN": VOLNORM_WIN},
        "qc": qc,
        "shape_summary": shape_sum,
        "s_pool_all": jumps.pool_state(ASOF).s_pool_all,
        "s_pool_special": jumps.pool_state(ASOF).s_pool_special,
        "outputs": {f"research/cc14/jumps/{k}": {"rows": int(len(v))} for k, v in outs.items()},
    }
    write_report(ev, ns, shape_sum, nx, pit_sum, cur, hist, hsum, qc, manifest)
    for k in list(manifest["outputs"]) + ["research/cc14/jumps/JUMP_STUDY.md"]:
        manifest["outputs"].setdefault(k, {})
        manifest["outputs"][k]["sha256"] = sha256(ROOT / k)
    (OUT / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"写出 {len(outs) + 2} 个文件到 {rel(OUT)}；事件 {len(ev)}，历史隐含 {len(hist)}，qc {qc}")


if __name__ == "__main__":
    main()
