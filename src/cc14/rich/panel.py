"""cc14-rich §1–§3：候选合约面板、链文件日信号表与名字内分位。

规格：research/cc14/rich/SPEC.md v0.2（下文 §号均指该文件）。度量与信号的定义在 signals.py，本脚本只做编排、
质检计数、分位与输出。只读复用 cc14 backtest/panel.py 的戳映射（stamp_index、candidate_stamps）、链读取、
平价质检（parity_spot）与拆股识别（split_events）。

流程（每个名字）
  1. 全部可用链文件日：非空、同一交易日去重、不早于价格首个有效日（backtest.panel.candidate_stamps）。
  2. 每个文件日：S_t = close_raw；平价现价偏离 > 2% → qc = parity_fail（整日剔除）；缺价 → no_price。
     通过者（ok / parity_na）为"合格链文件日"：计算 §2 候选、日层信号、合约层信号与 §1 度量。
  3. 决策日（周首）：每个 ISO 周按交易日顺序第一个合格文件日（与 cc14 回测 stamps.parquet 同一规则）。
  4. 合约：(t, e] 含拆股 / 分拆日（backtest.panel.split_events，含 WDC 2025-02-24）→ 剔除并计数；
     e 晚于 2026-09-25 → 保留、realised = False；路径缺价 → 保留、realised = False 并计数。
  5. 名字内分位（signals.pit_percentile）：参照 = 合格链文件日，(t − 730 天, t)，≥ 120 日、跨度 ≥ 365 天。
  6. "有本股期权历史"（signals.own_history_flag）逐（名字, 打分年 2019–2026）。

输出
  data/cc14/rich/chainday.parquet   一行一个处理过的链文件日（含未通过质检者）：质检、漏斗、日层信号原值与分位
  data/cc14/rich/alldays.parquet    全部合格链文件日的候选（A4 用），含度量、信号与分位
  data/cc14/rich/panel.parquet      alldays 中 decision = True 的行（主分析）
  data/cc14/rich/own_history.csv    （名字, 打分年）的"有本股期权历史"判定
  data/cc14/rich/columns.csv        三个 parquet 的列说明
  data/cc14/rich/input_files.csv    读过的链文件与 sha256
  research/cc14/rich/panel/PANEL.md、qc_by_name.csv、counts_by_name_period.csv、t1_sanity.csv、qc_vs_T_trim.csv、
  run_manifest_panel.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps, vol  # noqa: E402
from cc14.backtest import panel as bp  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402

ASOF = common.ASOF
OUT_DATA = common.DATA / "cc14" / "rich"
OUT = ROOT / "research" / "cc14" / "rich" / "panel"
PANEL = OUT_DATA / "panel.parquet"
ALLDAYS = OUT_DATA / "alldays.parquet"
CHAINDAY = OUT_DATA / "chainday.parquet"
OWN = OUT_DATA / "own_history.csv"
COLS = OUT_DATA / "columns.csv"
FILES = OUT_DATA / "input_files.csv"
BACKTEST_STAMPS = common.DATA / "cc14" / "backtest" / "stamps.parquet"

HOLD = ["MU", "INTC", "LITE", "FORM", "WDC", "ENTG"]
LIST_ONLY = ["MRVL"]
CTRL = ["MXL", "ADI", "AMAT", "AMD", "AVGO", "KLAC", "LRCX", "MCHP", "NXPI", "ON", "QCOM", "TXN", "NVDA", "GOOGL", "TSM"]
NAMES = HOLD + LIST_ONLY + CTRL
GROUP = {**{t: "持仓组" for t in HOLD + LIST_ONLY}, **{t: "对照组" for t in CTRL}}
ROLE = {**{t: "持仓" for t in HOLD}, "MRVL": "只列出", **{t: "对照" for t in CTRL}}
NO_OPTION_DATA = ["BE", "TEM", "AXTI", "HBM", "NBIS", "CBRS"]
PERIODS = [("P1", pd.Timestamp("1900-01-01"), pd.Timestamp("2022-12-31")),
           ("P2", pd.Timestamp("2023-01-01"), pd.Timestamp("2024-12-31")),
           ("P3", pd.Timestamp("2025-01-01"), pd.Timestamp("2026-12-31"))]
PERIOD_LABEL = {"P1": "起点–2022", "P2": "2023–24", "P3": "2025–26", "all": "全期"}
OWN_YEARS = list(range(2019, 2027))
QC_OK = ("ok", "parity_na")
MIN_NAME_EXPIRY = 60                             # §2（R7）

CODE_FILES = [Path(__file__).resolve(), Path(sg.__file__).resolve(), Path(bp.__file__).resolve(),
              Path(common.__file__).resolve(), Path(vol.__file__).resolve(), Path(jumps.__file__).resolve(),
              Path(core.__file__).resolve()]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p) -> str:
    p = Path(p).resolve()
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def period_of(d) -> str:
    d = pd.Timestamp(d)
    for k, a, b in PERIODS:
        if a <= d <= b:
            return k
    return "out"


DAY_KEYS = ["G1", "G1_ex", "sigma_E", "iv_case", "iv_note", "n_term", "sigma_P21", "G3", "G3_inc", "G5",
            "G5_dte_near", "G5_dte_far", "jump_s", "G7_evratio", "earn_next_d", "earn_next_estimated",
            "earn_days_to", "earn_prev_d", "earn_days_since", "earn_next_d_asof", "earn_next_est_asof",
            "earn_days_to_asof", "listing_rows", "G8_ret5", "G8_ret21", "G8_dd252",
            "G9", "G10"]
FUNNEL = ["n_calls", "n_dte", "n_otm", "n_bid", "n_ask", "n_spread", "n_dedup", "n_no_iv", "n_vega_drop", "n_cand"]
CAND_KEEP = ["expiry", "strike", "bid", "ask", "mid", "spread", "dte", "T", "div_pv", "iv_chain", "iv_mid", "sigma_K",
             "sigma_src", "vega_S", "delta_bs", "moneyness", "prem_S_mid", "prem_S_bid", "T4", "monthly", "otm_bin",
             "dte_bin"]
if "implied_volatility" in CAND_KEEP:  # pragma: no cover
    raise AssertionError


# ================================================================== 单个链文件日
def process_stamp(tk: str, s, splits: pd.DatetimeIndex) -> tuple[dict, pd.DataFrame | None]:
    t = pd.Timestamp(s.tdate)
    rec = {"ticker": tk, "stamp": pd.Timestamp(s.stamp), "t": t, "week": int(s.week), "week_rank": int(s.week_rank),
           "path": rel(s.path)}
    pt = sg.price_table(tk)
    S = float(pt.close_raw.get(t, np.nan))
    rec["S"] = S
    if not np.isfinite(S):
        rec["qc"] = "no_price"
        return rec, None
    chain = bp.read_chain(s.path)
    r = common.rate(t)
    rec["r"] = r
    Sp, npar = bp.parity_spot(chain, tk, t, S, r)
    rec.update({"S_parity": Sp, "n_parity_exp": npar, "parity_dev": Sp / S - 1 if np.isfinite(Sp) else np.nan})
    if np.isfinite(Sp) and abs(Sp / S - 1) > bp.PARITY_MAX_DEV:
        rec["qc"] = "parity_fail"
        return rec, None
    rec["qc"] = "ok" if np.isfinite(Sp) else "parity_na"
    cand, fun = sg.candidates(chain, t, S, r, ticker=tk)
    rec.update(fun)
    day, term, skew = sg.day_signals(tk, t, chain, S, r)
    rec.update({k: day[k] for k in DAY_KEYS})
    rec.update({"n_span_split": 0, "n_unexpired": 0, "n_path_missing": 0, "n_rows": 0})
    if cand.empty:
        return rec, None
    cs = sg.contract_signals(tk, t, cand, S, r, skew)
    df = pd.concat([cand[CAND_KEEP], cs], axis=1)
    parts = []
    for e, g in df.groupby("expiry", sort=True):
        e = pd.Timestamp(e)
        es = bp.last_session_le(e)
        span = bool(((splits > t) & (splits <= es)).any())
        if span:
            rec["n_span_split"] += len(g)
            continue
        g = g.copy()
        g["e_session"] = es
        if es > ASOF:
            rec["n_unexpired"] += len(g)
            g["realised"] = False
            parts.append(g)
            continue
        res = sg.realise_expiry(tk, t, S, r, e, g)
        if res is None:
            rec["n_path_missing"] += len(g)
            g["realised"] = False
            parts.append(g)
            continue
        g = pd.concat([g, res.drop(columns=["e_session"])], axis=1)
        g["realised"] = True
        parts.append(g)
    if not parts:
        return rec, None
    out = pd.concat(parts, ignore_index=True)
    out.insert(0, "t", t)
    out.insert(0, "stamp", rec["stamp"])
    out.insert(0, "ticker", tk)
    out["S"] = S
    out["r"] = r
    rec["n_rows"] = len(out)
    return rec, out


def process_name(tk: str, limit: int | None = None) -> dict:
    cs = bp.candidate_stamps(tk)
    if limit:
        cs = cs.head(limit)
    splits = pd.DatetimeIndex(bp.split_events(tk).date)
    recs, parts, files = [], [], []
    t0 = time.time()
    for s in cs.itertuples():
        files.append({"ticker": tk, "path": rel(s.path), "sha256": sha256(s.path)})
        try:
            rec, df = process_stamp(tk, s, splits)
        except Exception as ex:  # noqa: BLE001  单个文件出错不终止整批；记为 qc = error 并在 PANEL.md 计数
            rec = {"ticker": tk, "stamp": pd.Timestamp(s.stamp), "t": pd.Timestamp(s.tdate), "week": int(s.week),
                   "week_rank": int(s.week_rank), "path": rel(s.path), "qc": "error",
                   "error": f"{type(ex).__name__}: {ex}"[:300]}
            df = None
        recs.append(rec)
        if df is not None:
            parts.append(df)
    cd = pd.DataFrame(recs)
    cd["qualifying"] = cd.qc.isin(QC_OK)
    # 周首决策日：每个 ISO 周按交易日顺序第一个合格文件日
    q = cd[cd.qualifying].sort_values("t")
    first = q.groupby("week").stamp.first()
    cd["decision"] = cd.stamp.isin(set(first.values)) & cd.qualifying
    cand = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if len(cand):
        cand["decision"] = cand.stamp.isin(set(first.values))
    return {"ticker": tk, "chainday": cd, "cand": cand, "files": pd.DataFrame(files), "secs": time.time() - t0}


def _worker(args):
    tk, limit = args
    return process_name(tk, limit)


# ================================================================== 分位
def add_percentiles(cd: pd.DataFrame, cand: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """名字内时点一致分位：日层信号以合格链文件日为参照；G4 以参照日全部候选为参照；G6 以参照日各到期为参照。"""
    cd = cd.copy()
    cand = cand.copy()
    for k, lvl in sg.PCT_SIGNALS.items():
        cd[f"{k}_pct"] = np.nan
        cd[f"{k}_nobs"] = 0
        if lvl != "day":
            cand[f"{k}_pct"] = np.nan
            cand[f"{k}_nobs"] = 0
    for tk in cd.ticker.unique():
        mq = (cd.ticker == tk).values
        cq = cd[mq]
        ref = cq[cq.qualifying]
        for k, lvl in sg.PCT_SIGNALS.items():
            if lvl != "day":
                continue
            p, n, _ = sg.pit_percentile(ref.t.values, ref[k].values.astype(float), cq.t.values, cq[k].values.astype(float))
            cd.loc[mq, f"{k}_pct"] = p
            cd.loc[mq, f"{k}_nobs"] = n
        if cand.empty:
            continue
        mc = (cand.ticker == tk).values
        cc = cand[mc]
        # G4：参照值 = 参照日全部候选的 G4
        p, n, _ = sg.pit_percentile(cc.t.values, cc.G4.values, cc.t.values, cc.G4.values)
        cand.loc[mc, "G4_pct"] = p
        cand.loc[mc, "G4_nobs"] = n
        # G6：参照值 = 参照日各到期一个值（含全部到期，不只候选所在到期）
        ex = cc.drop_duplicates(["t", "expiry"])
        p, n, _ = sg.pit_percentile(ex.t.values, ex.G6.values, cc.t.values, cc.G6.values)
        cand.loc[mc, "G6_pct"] = p
        cand.loc[mc, "G6_nobs"] = n
    return cd, cand


# ================================================================== 汇总
def t1_vol_by_name(d: pd.DataFrame, col: str) -> pd.DataFrame:
    """每名 T1_vol_n = Σ(T1/S_t) ÷ Σvega_S（波动率点）。§1：先在（名字, 戳, 格）内求和再合并；
    名字内是比值之和，与该名全部行直接求和相同。格 = 虚值档 × 期限档 × 月度/周度。返回 index = ticker，列 num、den、n、T1_vol。"""
    x = d[d.realised & d[col].notna()].copy()
    x["num"] = x[col] / x.S
    g = x.groupby(["ticker", "stamp", "otm_bin", "dte_bin", "monthly"]).agg(num=("num", "sum"), den=("vega_S", "sum"),
                                                                            n=("num", "size"))
    per = g.groupby("ticker").agg(num=("num", "sum"), den=("den", "sum"), n=("n", "sum"))
    per["T1_vol"] = per.num / per.den
    return per


def t1_vol_pooled(d: pd.DataFrame, col: str) -> dict:
    """T1_vol（波动率点）。名字等权（主）= 各名 T1_vol_n 的算术平均；合约加权（敏感性）= 全部行 Σ(T1/S_t)/Σvega_S。"""
    x = d[d.realised & d[col].notna()]
    if x.empty:
        return {"T1_vol_ew": np.nan, "T1_vol_cw": np.nan, "n_rows": 0, "n_names": 0, "n_name_expiry": 0}
    per = t1_vol_by_name(x, col)
    return {"T1_vol_ew": float(per.T1_vol.mean()), "T1_vol_cw": float((x[col] / x.S).sum() / x.vega_S.sum()),
            "n_rows": int(len(x)), "n_names": int(len(per)),
            "n_name_expiry": int(x.drop_duplicates(["ticker", "expiry"]).shape[0])}


def with_halfspread(d: pd.DataFrame) -> pd.DataFrame:
    """加列 HS_fv = (m − b)·e^{r·T_e}：T1_mid − T1_bid 恒等于它（费用 f 两边都扣）。"""
    return d.assign(HS_fv=(d["mid"] - d["bid"]) * np.exp(d["r"] * d["T_e"]))


# ================================================================== 与 T 研究（T_trim）对照
TRIM_DETAIL = ROOT / "research" / "strategy" / "T_trim_detail.csv"
TRIM_PRICES = common.DATA / "prices_ohlcv.parquet"
DTB3 = common.DATA / "aux" / "dtb3_daily.csv"
QC_TRIM = OUT / "qc_vs_T_trim.csv"
QC_TRIM_TOL = 0.01                               # |ΔT3| 计数门槛（1 个百分点）
TIE_REL = 1e-6                                   # 未复权 high 或到期收盘与 K 相等（相对差 < 1e-6）


def trim_price_inputs():
    """T 研究的输入：复权 OHLC（data/prices_ohlcv.parquet）与 ^IRX act/360 逐日复利因子（与 trim_execution.py 同法）。"""
    o = pd.read_parquet(TRIM_PRICES)
    px = {f: o.pivot(index="date", columns="ticker", values=f).sort_index() for f in ("open", "high", "close")}
    cal = px["close"].index
    rt = pd.read_csv(DTB3, parse_dates=["date"]).set_index("date")["rate_pct"]
    r = (rt.reindex(cal.union(rt.index)).ffill().reindex(cal) / 100.0).bfill().values
    days = np.r_[0, np.diff(cal.values).astype("timedelta64[D]").astype(int)]
    G = np.ones(len(cal))
    for k in range(1, len(cal)):
        G[k] = G[k - 1] * (1.0 + r[k - 1] * days[k] / 360.0)
    return px, cal, G


def qc_vs_trim(alld: pd.DataFrame) -> pd.DataFrame:
    """本面板 T3 与 T_trim_detail.csv 的 D_CC-LMT_e 逐合约对照（两边都有、已实现、按（名字, 日, 到期, 行权价）去重）。
    T3_tt_re：用 T 研究自己的输入与换算因子 adj_factor 经 signals.t3_trim 重算（核对定义相同）；
    T3_tt_fix：同一复权路径，换算因子改为 f_px = t 日复权收盘 ÷ close_raw（与其复权价一致的因子）；
    tie_raw：未复权路径上 (t, e] 的某日 high 或到期收盘与 K 相等（浮点换算决定是否成交/行权）。"""
    d = pd.read_csv(TRIM_DETAIL, parse_dates=["date", "expiry"])
    keys = ["ticker", "date", "expiry", "strike"]
    d = d.drop_duplicates(keys)
    a = alld[alld.realised][["ticker", "t", "expiry", "strike", "bid", "S", "T3", "trim_state", "div_sum_te", "decision"]]
    m = d[keys + ["bid", "adj_factor", "close_adj", "state", "D_CC-LMT_e"]].merge(
        a, left_on=keys, right_on=["ticker", "t", "expiry", "strike"], suffixes=("_tt", ""))
    m = m.rename(columns={"D_CC-LMT_e": "T3_tt", "state": "state_tt", "trim_state": "state_rich", "T3": "T3_rich"})
    m["f_px"] = m.close_adj / m.S
    m["adj_err"] = m.adj_factor / m.f_px - 1.0
    px, cal, G = trim_price_inputs()
    m["T3_tt_re"] = np.nan
    m["T3_tt_fix"] = np.nan
    m["state_tt_re"] = ""
    m["state_tt_fix"] = ""
    m["tie_raw"] = False
    for (tk, t, e), g in m.groupby(["ticker", "date", "expiry"]):
        i = cal.get_loc(t)
        j = int(np.searchsorted(cal.values, np.datetime64(e), side="right") - 1)
        sl = slice(i, j + 1)
        o, h, c = (px[f][tk].values[sl] for f in ("open", "high", "close"))
        gr = G[sl] / G[i]
        zero = np.zeros(len(c))
        for fac, tag in ((g.adj_factor.values, "re"), (g.f_px.values, "fix")):
            res = sg.t3_trim(c[0], g.strike.values * fac, g.bid_tt.values * fac, o, h, c, zero, 0.0, growth=gr)
            m.loc[g.index, f"T3_tt_{tag}"] = res["T3"]
            m.loc[g.index, f"state_tt_{tag}"] = res["state"]
        P = sg.path_for(tk, t, bp.last_session_le(e))          # 本面板的未复权路径（t … e_session）
        K = g.strike.values[:, None]
        m.loc[g.index, "tie_raw"] = ((np.abs(P["high"][None, 1:] / K - 1.0) < TIE_REL).any(axis=1)
                                     | (np.abs(P["close"][-1] / g.strike.values - 1.0) < TIE_REL))
    m["dT3"] = m.T3_rich - m.T3_tt
    m["dT3_fix"] = m.T3_rich - m.T3_tt_fix
    m["has_div"] = m.div_sum_te > 0
    cols = ["ticker", "date", "expiry", "strike", "decision", "bid", "bid_tt", "S", "close_adj", "adj_factor", "f_px",
            "adj_err", "has_div", "tie_raw", "state_tt", "state_tt_re", "state_tt_fix", "state_rich", "T3_tt", "T3_tt_re",
            "T3_tt_fix", "T3_rich", "dT3", "dT3_fix"]
    return m[cols].sort_values(keys).reset_index(drop=True)


def qc_trim_summary(q: pd.DataFrame, tol: float = QC_TRIM_TOL) -> dict:
    """qc_vs_T_trim.csv 的汇总（PANEL.md 与运行清单用）。"""
    big = q.dT3.abs() > tol
    big_fix = q.dT3_fix.abs() > tol
    qs = [0.5, 0.9, 0.99, 1.0]
    return {
        "n": int(len(q)), "n_decision": int(q.decision.sum()),
        "bid_equal_share": float(np.isclose(q.bid, q.bid_tt).mean()),
        "re_max_abs": float((q.T3_tt_re - q.T3_tt).abs().max()),
        "re_state_same": int((q.state_tt_re == q.state_tt).sum()),
        "state_diff": int((q.state_tt != q.state_rich).sum()),
        "state_diff_fix": int((q.state_tt_fix != q.state_rich).sum()),
        "xtab": pd.crosstab(q.state_tt, q.state_rich),
        "abs_q": {p: float(q.dT3.abs().quantile(p)) for p in qs},
        "abs_q_fix": {p: float(q.dT3_fix.abs().quantile(p)) for p in qs},
        "n_big": int(big.sum()), "n_big_fix": int(big_fix.sum()),
        "dmin": float(q.dT3.min()), "dmax": float(q.dT3.max()),
        "arg_min": q.loc[q.dT3.idxmin()], "arg_max": q.loc[q.dT3.idxmax()],
        "adj_err_q": {p: float(q.adj_err.abs().quantile(p)) for p in qs},
        "big_state_diff": int((big & (q.state_tt != q.state_rich)).sum()),
        "mean_d_div": float(q.loc[q.has_div, "dT3"].mean()), "mean_d_nodiv": float(q.loc[~q.has_div, "dT3"].mean()),
        "n_div": int(q.has_div.sum()),
        "mean_dfix_div": float(q.loc[q.has_div, "dT3_fix"].mean()),
        "mean_dfix_nodiv": float(q.loc[~q.has_div, "dT3_fix"].mean()),
        "resid": pd.crosstab(q.loc[big_fix, "tie_raw"], q.loc[big_fix, "has_div"]).reindex(
            index=[False, True], columns=[False, True], fill_value=0),
        "resid_state": pd.crosstab(q.loc[q.state_tt_fix != q.state_rich, "tie_raw"],
                                   q.loc[q.state_tt_fix != q.state_rich, "has_div"]).reindex(
            index=[False, True], columns=[False, True], fill_value=0),
        "tol": tol,
    }


def fmt(x, d=2) -> str:
    return "—" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:+.{d}f}"


def signed_word(x) -> str:
    """只描述符号，不作评价。"""
    if not np.isfinite(x):
        return "无值"
    return "大于 0" if x > 0 else ("小于 0" if x < 0 else "等于 0")


# ================================================================== G7 时点一致版的规模
STATES = [sg.EARN_CROSS, sg.EARN_NONE, sg.EARN_UNCERTAIN]
LEAD_ALT = 28                                    # 评审建议的默认提前量，作敏感性


def near_expiry_count(pr: pd.DataFrame, lead: int, W: int) -> dict:
    """已实现行中：存在某次财报，其实际 d1 与 e_session 相差 ≤ W 个日历日、且公布日距 t 超过 lead 个日历日
    （t 时尚未确认）的行数；并按实际日版 G7_state 拆分。"""
    hit = np.zeros(len(pr), bool)
    for tk, g in pr.groupby("ticker"):
        w = sg.earnings_table(tk)
        if w.empty:
            continue
        d1 = w.d1.values.astype("datetime64[D]")[None, :]
        an = w.announce.values.astype("datetime64[D]")[None, :]
        e = g.e_session.values.astype("datetime64[D]")[:, None]
        t = g.t.values.astype("datetime64[D]")[:, None]
        m = (np.abs((d1 - e).astype(int)) <= W) & ((an - t).astype(int) > lead)
        hit[pr.index.get_indexer(g.index)] = m.any(axis=1)
    sub = pr[hit]
    return {"n": int(hit.sum()), "share": float(hit.mean()) if len(pr) else np.nan,
            "by_state": {k: int((sub.G7_state == k).sum()) for k in STATES}}


def states_at_lead(pr: pd.DataFrame, lead: int) -> pd.Series:
    """对已实现行的不同（名字, t, 到期）按给定提前量重算时点一致三态，回填到行。"""
    u = pr[["ticker", "t", "expiry"]].drop_duplicates()
    st = {}
    for tk, g in u.groupby("ticker"):
        w = sg.earnings_table(tk)
        for r in g.itertuples():
            st[(tk, r.t, r.expiry)] = sg.earnings_state_asof(tk, r.t, r.expiry, w, lead=lead)["state"]
    return pd.Series([st[k] for k in zip(pr.ticker, pr.t, pr.expiry)], index=pr.index)


def earn_asof_summary(panel: pd.DataFrame, cd: pd.DataFrame) -> dict:
    info = sg.earn_lead_info()
    L, W = info["L"], sg.est_pad_days()
    names = sorted(panel.ticker.unique())
    tabs = pd.concat([sg.earnings_table(tk).assign(ticker=tk) for tk in names], ignore_index=True)
    rep_ = tabs[~tabs.estimated]
    sq = rep_[rep_.c_src == "去年同季+364"]
    err = (sq.c_announce - sq.announce).dt.days.abs()
    pr = panel[panel.realised].copy()
    xt = pd.crosstab(pr.G7_state, pr.G7_state_asof).reindex(index=STATES, columns=STATES, fill_value=0)
    xrc = pd.crosstab(pr.G7_state, pr.G7_state_asof_rc).reindex(index=STATES, columns=STATES, fill_value=0)
    sens = {}
    for lead in sorted({info["max_confirmed_lead"] or L, L, LEAD_ALT}):
        st = pr.G7_state_asof if lead == L else states_at_lead(pr, lead)
        sens[int(lead)] = {k: int((st == k).sum()) for k in STATES}
    t1 = {}
    for col in ("G7_state", "G7_state_asof"):
        for k in STATES:
            d = pr[pr[col] == k]
            m, b = t1_vol_pooled(d, "T1_mid"), t1_vol_pooled(d, "T1_bid")
            t1[f"{col}|{k}"] = {"n": m["n_rows"], "n_names": m["n_names"], "mid_ew": m["T1_vol_ew"], "bid_ew": b["T1_vol_ew"]}
    q = cd[cd.qualifying & cd.ticker.isin(names)]
    a4 = {}
    for lab, lo, hi in (("1–5", 1, 5), ("6–15", 6, 15), ("16–25", 16, 25), ("26+", 26, 10 ** 6)):
        g = q[(q.earn_days_to >= lo) & (q.earn_days_to <= hi)]
        a4[lab] = {"n": int(len(g)), "est_asof": int(g.earn_next_est_asof.astype("boolean").fillna(False).sum())}
    return {
        "lead": info, "W": W, "n_rows": int(len(pr)),
        "estimator": {"n_events": int(len(rep_)), "by_src": rep_.c_src.value_counts().to_dict(),
                      "n_same_q": int(len(sq)), "within_W": int((err <= W).sum()), "max_abs_err": int(err.max()) if len(err) else None,
                      "gt_L": int((err > L).sum())},
        "near_e_L": near_expiry_count(pr, L, W), "near_e_alt": near_expiry_count(pr, LEAD_ALT, W),
        "crosstab": {a: {b: int(xt.loc[a, b]) for b in STATES} for a in STATES},
        "crosstab_rc": {a: {b: int(xrc.loc[a, b]) for b in STATES} for a in STATES},
        "n_late": int(pr.G7_late_asof.sum()),
        "crossJ_vs_asof": {"asof_uncertain": int((pr.G7_state_asof == sg.EARN_UNCERTAIN).sum()),
                           "asof_cross_not_J": int(((pr.G7_state_asof == sg.EARN_CROSS) & ~pr.cross_J.astype(bool)).sum()),
                           "asof_none_but_J": int(((pr.G7_state_asof == sg.EARN_NONE) & pr.cross_J.astype(bool)).sum()),
                           "state_ne_J": int((pr.G7_state.eq(sg.EARN_CROSS) != pr.cross_J.astype(bool)).sum())},
        "sens_lead": sens, "t1_by_state": t1, "chainday_days_to": a4,
    }


def earn_asof_section(es: dict) -> list[str]:
    L, W, n = es["lead"]["L"], es["W"], es["n_rows"]
    li, ex, xt = es["lead"], es["estimator"], es["crosstab"]
    pct = lambda k: k / n if n else float("nan")  # noqa: E731
    out = ["## 9. 财报三态：实际公布日版与时点一致版", ""]
    out.append(f"G7_state 用 earnings_dates.csv 的实际公布日判断 (t, e] 是否含财报；实际公布日在 t 时未必已知，"
               f"这是对历史的前视。G7_state_asof 是时点一致版：公布日距 t 超过 L = {L} 个日历日的事件在 t 时按估计日处理，"
               f"点估计 = 去年同季公布日 + 364 天（没有去年同季时 = 最近一次 + 91 天），区间 = 点估计 ± W（W = {W}），"
               "再套用同一三态规则。当期快照（事件都未公布）两版相同。")
    out.append("")
    out.append(f"- L 的来历：历史数据没有逐事件的确认日期。快照日 {li['snapshot']}（{li['snapshot_src']}）未公布的事件中，"
               f"已确认 {li['n_confirmed']} 个、最大提前量 {li['max_confirmed_lead']} 天；未确认 {li['n_unconfirmed']} 个、"
               f"最小提前量 {li['min_unconfirmed_lead']} 天；取 L = {L}（{li['rule']}）。评审建议值 {LEAD_ALT} 天作敏感性。")
    out.append(f"- 点估计的准确度（panel 名字的已公布事件 {ex['n_events']:,} 次；去年同季法 {ex['n_same_q']:,} 次）："
               f"|点估计 − 实际| ≤ W 的 {ex['within_W']:,} 次（{ex['within_W'] / max(ex['n_same_q'], 1):.1%}），"
               f"最大 {ex['max_abs_err']} 天，超过 L 的 {ex['gt_L']} 次。其余来源："
               + "、".join(f"{k} {v}" for k, v in ex["by_src"].items() if k != "去年同季+364") + "。")
    ne, na = es["near_e_L"], es["near_e_alt"]
    out.append(f"- panel 已实现 {n:,} 张中，实际 d1 与到期相差 ≤ W 日、且公布日距 t 超过 L 的：{ne['n']:,} 张（{ne['share']:.1%}），"
               f"实际日版分为 跨 {ne['by_state'][sg.EARN_CROSS]:,} / 不跨 {ne['by_state'][sg.EARN_NONE]:,} / "
               f"不确定 {ne['by_state'][sg.EARN_UNCERTAIN]:,}；按 L = {LEAD_ALT} 为 {na['n']:,} 张（{na['share']:.1%}）。")
    out.append("")
    out.append(f"panel 已实现候选的两版对照（行 = 实际日版，列 = 时点一致版，L = {L}）：")
    out.append("")
    out.append("| 实际日版 \ 时点一致版 | " + " | ".join(STATES) + " | 合计 |")
    out.append("|---|" + "---|" * (len(STATES) + 1))
    for a in STATES:
        tot = sum(xt[a].values())
        out.append(f"| {a} | " + " | ".join(f"{xt[a][b]:,}" for b in STATES) + f" | {tot:,} |")
    diag = sum(xt[a][a] for a in STATES)
    out.append("")
    out.append(f"两版一致 {diag:,} 张（{pct(diag):.1%}），不一致 {n - diag:,} 张（{pct(n - diag):.1%}）；"
               f"其中时点一致版为“不确定”的 {sum(xt[a][sg.EARN_UNCERTAIN] for a in STATES):,} 张，"
               f"“确定跨/不跨”但与实际相反的 {xt[sg.EARN_CROSS][sg.EARN_NONE] + xt[sg.EARN_NONE][sg.EARN_CROSS]:,} 张。"
               f"估计区间已过而事件未发生（点估计挪到 t + L + 1 天）的 {es['n_late']:,} 张。")
    xr = es["crosstab_rc"]
    diag_rc = sum(xr[a][a] for a in STATES)
    out.append(f"敏感性：区间改以实际公布日 ± W 为中心（G7_state_asof_rc），与实际日版一致 {diag_rc:,} 张（{pct(diag_rc):.1%}），"
               f"不确定 {sum(xr[a][sg.EARN_UNCERTAIN] for a in STATES):,} 张。")
    sl = es["sens_lead"]
    out.append("提前量敏感性（时点一致版的三态张数）：" + "；".join(
        f"L = {k}：跨 {v[sg.EARN_CROSS]:,} / 不跨 {v[sg.EARN_NONE]:,} / 不确定 {v[sg.EARN_UNCERTAIN]:,}" for k, v in sl.items()) + "。")
    out.append("")
    out.append("按三态分组的无条件 T1_vol（波动率点，名字等权，只作规模参考，不作结论）：")
    out.append("")
    out.append("| 版本 | 三态 | 张数 | 名字数 | T1_vol mid | T1_vol bid |")
    out.append("|---|---|---|---|---|---|")
    for col, lab in (("G7_state", "实际日版"), ("G7_state_asof", "时点一致版")):
        for k in STATES:
            r = es["t1_by_state"][f"{col}|{k}"]
            out.append(f"| {lab} | {k} | {r['n']:,} | {r['n_names']} | {fmt(r['mid_ew'])} | {fmt(r['bid_ew'])} |")
    out.append("")
    cj = es["crossJ_vs_asof"]
    out.append(f"仍用实际公布日的其他信号：G1_ex 与 G7_evratio（vol.iv30_ex_event 用 common.event_windows 的实际日判断"
               f"哪些到期含事件），G4 的 cross_J、n_ex（jumps.cross_info，经 backtest.panel.expiry_inputs）。"
               f"panel 已实现行中，时点一致版为“不确定”的 {cj['asof_uncertain']:,} 张、时点一致版“跨”而 cross_J 为否的 "
               f"{cj['asof_cross_not_J']:,} 张、时点一致版“不跨”而 cross_J 为是的 {cj['asof_none_but_J']:,} 张，"
               f"这些行的 G4 按实际日计入或不计入事件方差。实际日版 G7_state 与 cross_J 不一致 {cj['state_ne_J']:,} 张。")
    a4 = es["chainday_days_to"]
    out.append("合格链文件日按实际距下一次财报交易日数分档，下一次财报在 t 时属估计日的天数："
               + "；".join(f"{k} 日 {v['est_asof']:,}/{v['n']:,}" for k, v in a4.items()) + "。")
    out.append("")
    out.append("下游用法：H4、A4 与 A6 的跨财报分层以 G7_state_asof / G7_cross_eff_asof 为主，实际日版作对照；"
               "A4 的开仓距财报天数用 earn_days_to_asof 或注明所用版本。")
    return out


def earn_asof_deviation(es: dict) -> str:
    ne, xt, n = es["near_e_L"], es["crosstab"], es["n_rows"]
    diag = sum(xt[a][a] for a in STATES)
    return (f"G7_state、G1_ex、G7_evratio 与 G4 的 cross_J/n_ex 用实际公布日（历史前视）；另存时点一致版 G7_state_asof"
            f"（L = {es['lead']['L']}，W = {es['W']}）。panel 已实现 {n:,} 张中，实际 d1 距到期 ≤ W 日且公布日距 t 超过 L 的 "
            f"{ne['n']:,} 张（{ne['share']:.1%}）；两版三态不一致 {n - diag:,} 张（{(n - diag) / max(n, 1):.1%}）。见 PANEL.md §9。")


COLUMNS = [
    # (文件, 列, 含义, 单位)
    ("chainday", "ticker", "代码", ""), ("chainday", "stamp", "DoltHub 文件名日期", ""),
    ("chainday", "t", "决策日 = ≤ 文件日的最后一个交易日", ""), ("chainday", "week", "ISO 年×100 + 周（按 t）", ""),
    ("chainday", "week_rank", "同周可用文件日序号（0 = 周首）", ""), ("chainday", "path", "链文件相对路径", ""),
    ("chainday", "S", "t 日 close_raw", "美元"), ("chainday", "r", "common.rate(t)，连续复利", "年化"),
    ("chainday", "S_parity", "平价现价（backtest.panel.parity_spot）", "美元"),
    ("chainday", "n_parity_exp", "平价所用到期数", ""), ("chainday", "parity_dev", "S_parity/S − 1", ""),
    ("chainday", "qc", "ok / parity_na / parity_fail / no_price", ""),
    ("chainday", "qualifying", "合格链文件日（qc ∈ ok, parity_na）", ""),
    ("chainday", "decision", "周首决策日（每 ISO 周第一个合格文件日）", ""),
    ("chainday", "n_calls…n_cand", "§2 漏斗：call → DTE 7–52 → K/S−1 ∈ [0,40%] → bid ≥ 0.05 → ask > bid → 价差 ≤ 50% → 去重 → σ_K 有效 → vega_S ≥ 0.0001；n_no_iv、n_vega_drop 为该步剔除数", "张"),
    ("chainday", "n_span_split", "(t, e] 含拆股/分拆而剔除的候选数", "张"),
    ("chainday", "n_unexpired", "e 晚于 2026-09-25 的候选数（保留，realised = False）", "张"),
    ("chainday", "n_path_missing", "路径缺价的候选数（保留，realised = False）", "张"),
    ("chainday", "n_rows", "写入 alldays 的候选数", "张"),
    ("chainday", "G1", "平值 IV30（含事件）", "年化"), ("chainday", "G1_ex", "剔除下一次财报事件方差的平值 IV30", "年化"),
    ("chainday", "sigma_E", "期限结构分离的财报事件波动（总量，非年化）", ""),
    ("chainday", "iv_case", "vol.iv30_ex_event 的情形", ""), ("chainday", "iv_note", "同上的说明", ""),
    ("chainday", "n_term", "期限结构到期数（3–150 天）", ""), ("chainday", "sigma_P21", "σ_P（F5，h 21，date ≤ t）", "年化"),
    ("chainday", "G3", "G1_ex ÷ σ_P", "比值"), ("chainday", "G3_inc", "G1 ÷ σ_P（含事件版本）", "比值"),
    ("chainday", "G5", "最近到期（DTE ≥ 7）平值 IV − 最远到期平值 IV", "年化波动差"),
    ("chainday", "G5_dte_near/G5_dte_far", "G5 所用两端到期的 DTE", "日"),
    ("chainday", "jump_s", "跳空尺度 s（jumps.jump_params，截至 t）", ""),
    ("chainday", "G7_evratio", "σ_E ÷ s（期限结构能分离事件方差时）", "比值"),
    ("chainday", "earn_next_d", "下一次财报反应首日 d（d1 > t）", ""),
    ("chainday", "earn_next_estimated", "下一次财报是估计日（status ≠ reported 且未确认）", ""),
    ("chainday", "earn_days_to", "(t, d] 内交易日数（t = d 时 0）", "交易日"),
    ("chainday", "earn_prev_d", "上一次财报 d（d1 ≤ t）", ""), ("chainday", "earn_days_since", "(d, t] 内交易日数", "交易日"),
    ("chainday", "earn_next_d_asof", "时点一致版的下一次财报 d：t 时仍属估计日的取去年同季 + 364 天的点估计", ""),
    ("chainday", "earn_next_est_asof", "下一次财报在 t 时属估计日（公布日距 t 超过 L 日历日，或文件中为估计）", ""),
    ("chainday", "earn_days_to_asof", "(t, earn_next_d_asof] 内交易日数", "交易日"),
    ("chainday", "listing_rows", "first_valid 起至 t 的价格行数", ""),
    ("chainday", "G8_ret5/G8_ret21", "过去 5、21 个交易日 adj_close 收益", ""),
    ("chainday", "G8_dd252", "adj_close ÷ 最近 252 日最高 − 1", ""),
    ("chainday", "G9", "RV5 ÷ RV63（剔除财报窗的扩散收益）", "比值"), ("chainday", "G10", "SPY 30 天 IV（VIX）", "年化"),
    ("chainday", "<G>_pct", "名字内时点一致分位（参照 (t−730, t) 合格链文件日，≥ 120 日、跨度 ≥ 365 天，否则空）", "[0,1]"),
    ("chainday", "<G>_nobs", "分位参照的不同日子数", ""), ("chainday", "period", "P1 起点–2022 / P2 2023–24 / P3 2025–26（按 t）", ""),
    ("chainday", "group/role", "持仓组 / 对照组；持仓 / 只列出 / 对照", ""),
    ("alldays", "ticker/stamp/t/week/S/r/period/group/role", "同 chainday", ""), ("alldays", "year", "t 所在年", ""),
    ("alldays", "expiry,strike,bid,ask,mid", "合约与报价", "美元"), ("alldays", "spread", "(a − b)/m", ""),
    ("alldays", "dte", "(e − t) 日历日", "日"), ("alldays", "T", "dte/365", "年"),
    ("alldays", "div_pv", "(t, e] 实际股息按 r 的现值", "美元"),
    ("alldays", "iv_chain", "链上 IV", "年化"), ("alldays", "iv_mid", "由 mid 反解的 BS IV（扣股息现值）", "年化"),
    ("alldays", "sigma_K", "iv_chain（0.01–5 内）否则 iv_mid", "年化"), ("alldays", "sigma_src", "chain / mid", ""),
    ("alldays", "vega_S", "BS vega × 0.01 / S_t（每 1 波动率点、每 1 元股价）", "比值"),
    ("alldays", "delta_bs", "BS delta（σ_K，扣股息现值）", ""), ("alldays", "moneyness", "K/S_t − 1", ""),
    ("alldays", "prem_S_mid/prem_S_bid", "(p − f)/S_t", ""), ("alldays", "T4", "b/S_t × 365/DTE", "年化"),
    ("alldays", "monthly", "标准月度（第三个周五；周五休市时周四）", ""),
    ("alldays", "otm_bin/dte_bin", "虚值档 [0,5%) [5,10%) [10,15%) [15,25%) [25,40%]；期限档 7–20、21–35、36–52", ""),
    ("alldays", "G4", "(m·e^{rT} − C(r))/(vega_S·S_t)，模型 A 无风险漂移", "波动率点"),
    ("alldays", "C_modelA_r", "模型 A 的 E[(S_T − K)^+]（μ = r）", "美元"), ("alldays", "sigma_P_G4", "G4 所用 σ_P（h 21/42）", "年化"),
    ("alldays", "cross_J", "t < d1 ≤ e（jumps.cross_info）", ""), ("alldays", "n_ex", "(t, e] 内财报窗日数", ""),
    ("alldays", "N_sess", "(t, e] 交易日数", ""), ("alldays", "G7_state", "跨 / 不跨 / 不确定", ""),
    ("alldays", "G7_cross_eff", "按跨处理（跨或不确定）", ""), ("alldays", "G7_estimated", "涉及估计日", ""),
    ("alldays", "G7_state_asof", "时点一致三态：公布日距 t 超过 L 的事件按估计日处理（去年同季 + 364 天 ± W），规则同 G7_state", ""),
    ("alldays", "G7_cross_eff_asof", "G7_state_asof 按跨处理（跨或不确定）", ""),
    ("alldays", "G7_estimated_asof", "时点一致版涉及估计日", ""),
    ("alldays", "G7_late_asof", "估计区间已过而事件尚未发生、点估计挪到 t + L + 1 天的情形", ""),
    ("alldays", "G7_state_asof_rc", "敏感性：估计日区间改以实际公布日 ± W 为中心", ""),
    ("alldays", "G6", "K/S = 1.10 的 call IV ÷ 平值 IV（同一到期）", "比值"),
    ("alldays", "iv110/atm_iv_e", "G6 的分子、分母", "年化"),
    ("alldays", "e_session", "≤ 到期日的最后一个交易日", ""), ("alldays", "realised", "度量已实现（e ≤ 2026-09-25 且路径完整）", ""),
    ("alldays", "S_e", "e_session 的 close_raw", "美元"), ("alldays", "T_e", "(e_session − t)/365", "年"),
    ("alldays", "hedge_H", "对冲腿终值（计到 e）", "美元"), ("alldays", "payoff", "(S_e − K)^+", "美元"),
    ("alldays", "T1_mid/T1_bid", "§1 T1(m)、T1(b)", "美元/股"),
    ("alldays", "T1_mid_S/T1_bid_S", "T1/S_t", ""), ("alldays", "T1_mid_vol/T1_bid_vol", "逐张 T1/(vega_S·S_t)（仅作 A3 目标，汇总用比值之和）", "波动率点"),
    ("alldays", "vega_usd", "vega_S·S_t", "美元/波动率点"),
    ("alldays", "rv_te", "(t, e] 实现波动（含财报日）", "年化"), ("alldays", "T2", "σ_K ÷ rv_te", "比值"),
    ("alldays", "T3", "(CC − LMT)/S_t，到期时点", ""), ("alldays", "W_CC/W_LMT", "两种执行到 e 的财富/S_t", ""),
    ("alldays", "cc_assigned", "S_e ≥ K", ""), ("alldays", "lmt_filled", "t+1…e 有 high ≥ K", ""),
    ("alldays", "lmt_fill_date/lmt_fill_px", "LMT 成交日与价格 max(K, 开盘)", ""),
    ("alldays", "trim_state", "a 一路上涨 / b 触及后回落 / c 都未成交", ""),
    ("alldays", "ret_te", "(t, e] adj_close 收益", ""), ("alldays", "div_sum_te", "(t, e] 实际股息合计", "美元"),
    ("alldays", "decision", "t 为周首决策日", ""), ("alldays", "own_history", "（名字, t 所在年）有本股期权历史", ""),
    ("alldays", "G4_pct/G6_pct", "合约层、到期层名字内分位（参照日内全部合约/到期）", "[0,1]"),
    ("alldays", "日层信号与分位", "由 chainday 按 (ticker, stamp) 并入，列名同 chainday", ""),
    ("panel", "（全部列）", "alldays 中 decision = True 的行", ""),
]


# ================================================================== 报告
def pp(x, d=2) -> str:
    """比例 → 带符号百分点。"""
    return "—" if not np.isfinite(x) else f"{100 * x:+.{d}f} 个百分点"


def trim_section(qt: pd.DataFrame) -> list[str]:
    """PANEL.md §6：本面板 T3 与 T_trim_detail.csv 逐合约对照（全部数字由 qc_vs_T_trim.csv 现场计算）。"""
    s = qc_trim_summary(qt)
    L = ["## 6. T3 与 T 研究逐合约对照（qc_vs_T_trim.csv）", ""]
    L.append(f"范围：`research/strategy/T_trim_detail.csv` 与 alldays 两边都有、已实现的合约，按（名字, 日, 到期, 行权价）去重，"
             f"共 {s['n']:,} 张（其中周首决策日 {s['n_decision']:,} 张）；两边 bid 相同的占 {s['bid_equal_share']:.1%}。"
             f"ΔT3 = 本面板 T3 − T 研究 D_CC-LMT_e。")
    L.append("")
    L.append(f"- 定义核对：用 T 研究自己的输入（复权 OHLC、strike×adj_factor、bid×adj_factor、^IRX act/360）经 "
             f"`signals.t3_trim` 重算，与 D_CC-LMT_e 最大绝对差 {s['re_max_abs']:.1e}（CSV 存 6 位有效数字），"
             f"状态相同 {s['re_state_same']:,} / {s['n']:,} 张。")
    L.append(f"- 状态不同 {s['state_diff']:,} 张（{s['state_diff'] / max(s['n'], 1):.1%}）。交叉表（行 = T 研究，列 = 本面板）：")
    L.append("")
    xt = s["xtab"]
    L.append("| T 研究（行）/ 本面板（列） | " + " | ".join(str(c) for c in xt.columns) + " |")
    L.append("|---|" + "---|" * len(xt.columns))
    for i, r in xt.iterrows():
        L.append(f"| {i} | " + " | ".join(f"{int(v):,}" for v in r.values) + " |")
    L.append("")
    qn = {0.5: "中位数", 0.9: "90% 分位", 0.99: "99% 分位", 1.0: "最大"}
    L.append("- |ΔT3|：" + "，".join(f"{qn[k]} {100 * v:.3f} 个百分点" for k, v in s["abs_q"].items())
             + f"；超过 {100 * s['tol']:.0f} 个百分点的 {s['n_big']:,} 张（其中状态不同 {s['big_state_diff']:,} 张）。")
    for tag, r in (("最小", s["arg_min"]), ("最大", s["arg_max"])):
        L.append(f"- ΔT3 {tag} {pp(r.dT3)}：{r.ticker} {r.date.date()} 到期 {r.expiry.date()} K = {r.strike:g}，"
                 f"状态 T 研究 {r.state_tt}、本面板 {r.state_rich}，adj_factor ÷ f_px − 1 = {r.adj_err:+.3%}。")
    L.append(f"- (t, e] 有除息的 {s['n_div']:,} 张 ΔT3 均值 {pp(s['mean_d_div'], 3)}；无除息的 ΔT3 均值 {pp(s['mean_d_nodiv'], 3)}。")
    L.append("")
    L.append("差异来源（逐项由数据核对）：")
    L.append("")
    L.append("1. T 研究把行权价与权利金换到复权尺度用的 adj_factor，与它自己的复权价在 t 日的比值 f_px = 复权收盘 ÷ close_raw 不一致："
             "|adj_factor ÷ f_px − 1| " + "，".join(f"{qn[k]} {v:.3%}" for k, v in s["adj_err_q"].items())
             + "。K 靠近区间最高价时，这一差距决定限价单是否成交。")
    L.append(f"2. 其余照 T 研究、只把换算因子改为 f_px 后重算（T3_tt_fix）：状态不同由 {s['state_diff']:,} 张变为 "
             f"{s['state_diff_fix']:,} 张；|ΔT3| 超过 {100 * s['tol']:.0f} 个百分点的由 {s['n_big']:,} 张变为 {s['n_big_fix']:,} 张；"
             f"|ΔT3| 99% 分位由 {100 * s['abs_q'][0.99]:.3f} 变为 {100 * s['abs_q_fix'][0.99]:.3f} 个百分点。")
    rs = s["resid"]
    L.append(f"3. 换因子后仍超过 {100 * s['tol']:.0f} 个百分点的 {s['n_big_fix']:,} 张，按两个条件分："
             f"未复权 high 或到期收盘与 K 相等（相对差 < {TIE_REL:g}，是否成交或行权由复权的浮点换算决定）且无除息 {int(rs.loc[True, False])} 张，"
             f"相等且有除息 {int(rs.loc[True, True])} 张，不相等但 (t, e] 有除息 {int(rs.loc[False, True])} 张，"
             f"两者都不是 {int(rs.loc[False, False])} 张。有除息的差异来自口径：T 研究在 t 日尺度固定 K、用含息复权路径；"
             f"本面板用未复权价加显式股息。换因子后 ΔT3 均值：有除息 {pp(s['mean_dfix_div'], 3)}，无除息 {pp(s['mean_dfix_nodiv'], 3)}。")
    L.append("")
    L.append("A6 把 T3 决策矩阵与 T_trim_execution.md §4 对照时，两边的差异按上面三项读取；逐张见 `qc_vs_T_trim.csv`"
             "（dT3 = 本面板 − T 研究，dT3_fix = 本面板 − 换因子后的 T 研究）。")
    return L


def write_report(cd, alld, panel, own, qc_name, cnt, sanity, manifest, cmp_bt, qt, out_rep=OUT):
    L = []
    n_names = panel.ticker.nunique()
    L.append("# cc14-rich 面板：覆盖、剔除与质检（§1–§3）")
    L.append("")
    L.append(f"脚本 `src/cc14/rich/panel.py`，规格 `research/cc14/rich/SPEC.md` v0.2。运行 {manifest['run_utc']}，"
             f"数据截至 {ASOF.date()}。本页全部数字由脚本从输出数据现场计算。")
    L.append("")
    L.append("## 1. 规模")
    L.append("")
    L.append(f"- 名字：{len(NAMES)} 只有 DoltHub 历史链（持仓组 {len(HOLD)} 只 + MRVL 只列出；对照组 {len(CTRL)} 只）；"
             f"{'、'.join(NO_OPTION_DATA)} 没有历史链，不在面板中。")
    L.append(f"- 链文件日：处理 {len(cd):,} 个；合格 {int(cd.qualifying.sum()):,} 个（平价失败 {int((cd.qc == 'parity_fail').sum()):,}，"
             f"缺价 {int((cd.qc == 'no_price').sum()):,}，计算出错 {int((cd.qc == 'error').sum()):,}）；周首决策日 {int(cd.decision.sum()):,} 个。")
    L.append(f"- 候选：全部合格日 {len(alld):,} 张（alldays），其中周首决策日 {len(panel):,} 张（panel），"
             f"涉及 {n_names} 只、{panel.drop_duplicates(['ticker', 'expiry']).shape[0]:,} 个不同（名字, 到期）。")
    L.append(f"- 已实现（到期 ≤ {ASOF.date()} 且路径完整）：panel {int(panel.realised.sum()):,} 张，alldays {int(alld.realised.sum()):,} 张。")
    L.append(f"- 与 cc14 回测决策戳（stamps.parquet）对照：两边都有的（名字, 周）{cmp_bt['n_both']:,} 个，"
             f"决策日相同 {cmp_bt['n_same']:,} 个；只在本面板 {cmp_bt['only_rich']:,} 个，只在回测 {cmp_bt['only_bt']:,} 个。")
    L.append("")
    L.append("## 2. 剔除与漏斗（合计，全部合格链文件日）")
    L.append("")
    tot = cd[cd.qualifying][sg_FUNNEL_ALL].sum()
    L.append("| 步骤 | 剩余张数 |")
    L.append("|---|---|")
    lab = {"n_calls": "call", "n_dte": "DTE 7–52", "n_otm": "K/S−1 ∈ [0, 40%]", "n_bid": "bid ≥ 0.05", "n_ask": "ask > bid",
           "n_spread": "价差 ≤ 50%", "n_dedup": "（到期, 行权价）去重", "n_cand": "σ_K 有效且 vega_S ≥ 0.0001"}
    for k in ["n_calls", "n_dte", "n_otm", "n_bid", "n_ask", "n_spread", "n_dedup", "n_cand"]:
        L.append(f"| {lab[k]} | {int(tot[k]):,} |")
    L.append("")
    L.append(f"- σ_K 无法取得而剔除：{int(tot['n_no_iv']):,} 张；vega_S < 0.0001 剔除：{int(tot['n_vega_drop']):,} 张。")
    L.append(f"- (t, e] 跨拆股或分拆而剔除：{int(tot['n_span_split']):,} 张（按名字见 qc_by_name.csv）；"
             f"到期晚于 {ASOF.date()}（保留、未实现）：{int(tot['n_unexpired']):,} 张；路径缺价：{int(tot['n_path_missing']):,} 张。")
    src = alld.sigma_src.value_counts()
    L.append(f"- σ_K 来源：链上 IV {int(src.get('chain', 0)):,} 张，由 mid 反解 {int(src.get('mid', 0)):,} 张。")
    mshare = float(panel.monthly.mean()) if len(panel) else np.nan
    L.append(f"- panel 中标准月度合约占 {mshare:.1%}。")
    L.append("")
    L.append("## 3. 按名字")
    L.append("")
    L.append("| 名字 | 组 | 链文件日 | 合格 | 平价失败 | 周首 | panel 候选 | 已实现 | 跨拆股剔除 | vega 剔除 | 不同（名字, 到期） | 首个决策日 | 最后决策日 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in qc_name.itertuples():
        L.append(f"| {r.ticker} | {r.group} | {r.n_files:,} | {r.n_qualifying:,} | {r.n_parity_fail:,} | {r.n_decision:,} | "
                 f"{r.n_panel:,} | {r.n_panel_realised:,} | {r.n_span_split:,} | {r.n_vega_drop:,} | {r.n_name_expiry:,} | "
                 f"{r.first_decision} | {r.last_decision} |")
    L.append("")
    few = qc_name[qc_name.n_name_expiry < MIN_NAME_EXPIRY]
    L.append(f"- panel 中不同（名字, 到期）数 < {MIN_NAME_EXPIRY} 的名字（§2、R7：只列数字，不下结论）："
             + ("、".join(f"{r.ticker} {r.n_name_expiry}" for r in few.itertuples()) if len(few) else "无") + "。")
    hold_r = panel[panel.ticker.isin(HOLD) & panel.realised]
    big4 = ["MU", "INTC", "WDC", "LITE"]
    share = float(hold_r.ticker.isin(big4).mean()) if len(hold_r) else np.nan
    L.append(f"- 持仓组（不含 MRVL）panel 已实现候选中，{'、'.join(big4)} 占 {share:.1%}。")
    L.append(f"- 规格 §2 写“21 只”，所列代码为持仓组 {len(HOLD)} 只 + MRVL + 对照组 {len(CTRL)} 只，共 {len(NAMES)} 只；"
             f"本面板按所列代码全部处理，合并统计不含只列出的 MRVL（{len(NAMES) - len(LIST_ONLY)} 只）。")
    L.append("")
    L.append("## 4. 按名字 × 时期的 panel 已实现候选数（不同（名字, 到期）数）")
    L.append("")
    per = ["P1", "P2", "P3"]
    L.append("| 名字 | " + " | ".join(PERIOD_LABEL[p] for p in per) + " |")
    L.append("|---|" + "---|" * len(per))
    for tk in NAMES:
        cells = []
        for p in per:
            r = cnt[(cnt.ticker == tk) & (cnt.period == p)]
            cells.append(f"{int(r.n_rows.iloc[0]):,}（{int(r.n_name_expiry.iloc[0]):,}）" if len(r) else "0（0）")
        L.append(f"| {tk} | " + " | ".join(cells) + " |")
    L.append("")
    L.append("## 5. 无条件 T1_vol（核对用，不作结论）")
    L.append("")
    L.append("单位为波动率点。每名 T1_vol_n = Σ(T1/S_t) ÷ Σvega_S（先在（名字, 戳, 格）内求和，再在该名内求和；"
             "格 = 虚值档 × 期限档 × 月度/周度）；名字等权 = 各名 T1_vol_n 的算术平均；合约加权 = 全部行 Σ(T1/S_t) ÷ Σvega_S，"
             "只作敏感性。半价差项 = 同法对 (m − b)·e^{rT_e} 求值，等于 mid 与 bid 两列之差。panel（周首）已实现候选。")
    L.append("")
    L.append("| 范围 | 时期 | T1_vol mid（名字等权） | T1_vol bid（名字等权） | 半价差项（名字等权） | mid（合约加权） | bid（合约加权） | 张数 | 名字数 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in sanity[sanity.scope.isin(["合并", "持仓组", "对照组", "持仓组去掉 INTC", "仅 FORM ENTG"])].itertuples():
        L.append(f"| {r.scope} | {PERIOD_LABEL[r.period]} | {fmt(r.mid_ew)} | {fmt(r.bid_ew)} | {fmt(r.hs_ew)} | {fmt(r.mid_cw)} | "
                 f"{fmt(r.bid_cw)} | {int(r.n_rows):,} | {int(r.n_names)} |")
    L.append("")
    allr = sanity[(sanity.scope == "合并") & (sanity.period == "all")].iloc[0]
    L.append(f"全期合并（名字等权）：mid 口径 {fmt(allr.mid_ew)} 个波动率点（{signed_word(allr.mid_ew)}），"
             f"bid 口径 {fmt(allr.bid_ew)} 个波动率点（{signed_word(allr.bid_ew)}）；两者之差 {fmt(allr.mid_ew - allr.bid_ew)} 个波动率点，"
             f"半价差项 Σ((m − b)·e^{{rT_e}}/S_t) ÷ Σvega_S（名字等权）为 {fmt(allr.hs_ew)} 个波动率点；"
             f"费用 f 在 T1_mid 与 T1_bid 中都扣，不进入两者之差。名字层面见 `t1_sanity.csv`（scope = 名字）。")
    L.append("")
    L.extend(trim_section(qt))
    L.append("")
    L.append("## 7. 名字内分位的可得性（panel）")
    L.append("")
    L.append("| 信号 | 有分位的张数 | 占 panel |")
    L.append("|---|---|---|")
    for k in sg.PCT_SIGNALS:
        c = f"{k}_pct"
        n = int(panel[c].notna().sum())
        L.append(f"| {k} | {n:,} | {n / max(len(panel), 1):.1%} |")
    L.append("")
    L.append("## 8. 有本股期权历史（§3，PR3）")
    L.append("")
    yrs = sorted(own.year.unique())
    L.append("| 名字 | " + " | ".join(str(y) for y in yrs) + " |")
    L.append("|---|" + "---|" * len(yrs))
    for tk in list(NAMES) + NO_OPTION_DATA:
        o = own[own.ticker == tk].set_index("year")
        L.append(f"| {tk} | " + " | ".join("是" if bool(o.own_history.get(y, False)) else "否" for y in yrs) + " |")
    y_last = max(yrs)
    yes = own[(own.year == y_last) & own.own_history].ticker.tolist()
    fourteen = [t for t in common.TICKERS14]
    yes14 = [t for t in fourteen if t in yes]
    L.append("")
    L.append(f"{y_last} 年满足的十四只之内名字：{'、'.join(yes14) if yes14 else '无'}（共 {len(yes14)} 只）；"
             f"条件逐项见 `data/cc14/rich/own_history.csv`。")
    L.append("")
    L.extend(earn_asof_section(manifest["counts"]["earn_asof"]))
    L.append("")
    L.append("## 10. 口径说明（与规格的差异见运行清单 deviations）")
    L.append("")
    for d in manifest["deviations"]:
        L.append(f"- {d}")
    L.append("")
    (Path(out_rep) / "PANEL.md").write_text("\n".join(L) + "\n", encoding="utf-8")


sg_FUNNEL_ALL = FUNNEL + ["n_span_split", "n_unexpired", "n_path_missing"]

DEVIATIONS = [
    "σ_K 反解、Δ_k、vega_S 用扣除股息现值的 BS（S − PV(D)）；无股息时与规格的 BS 相同。σ_K 优先取链上 IV（0.01–5 之间视为有效）。",
    "T1 的计息终点与对冲终点取 e_session（≤ 到期日的最后一个交易日）；T = (e_session − t)/365；剩余年期按到期日计。",
    "T3 与 T 研究相同，不计期权费用 f；LMT 在成交日（含）之前的除息都计入（成交日为除息日时，前一日收盘持有人得息）。",
    "合并 T1_vol 用 Σ(T1/S_t)/Σvega_S（与 ΣT1/Σ(vega_S·S_t) 在同一（名字, 戳）内相同），避免跨戳按股价水平加权。",
    "G4、G6 的名字内分位以参照日内全部合约（到期）值为参照，观测数按不同日子计；日层信号以合格链文件日为参照。",
    "G6 的 IV 用 Black（远期取 vol.atm_term 的逐到期远期）由 mid 反解，与平值 IV 同法；K/S = 1.10 线性插值。",
    "G7 三态：估计日（status ≠ reported 且未确认）的区间 = 点估计与 source 中另一估计的包络，包络宽度为 0 时取点估计 ± W，"
    "W = 各估计行里非零估计差的绝对值中位数（现场计算，见运行清单）。G7_state 用实际公布日，历史上不会出现“不确定”；"
    "时点一致版 G7_state_asof 见 §9。",
    "G8、G9 在上市不足 252 个交易日时置空（CBRS 即落入此规则）。G7_evratio 只在期限结构能分离事件方差时给值。",
    "有本股期权历史（b）“在打分年之前至少 1 年进入 A3 训练”取为：Y−1 年初重估时已有已实现训练行（t < Y−1 年初，e ≤ Y−1 年前最后一个交易日）；"
    "（c）取 Y 年第一个交易日 G1 的分位条件。",
    "(t, e] 跨拆股/分拆的候选从 alldays 与 panel 删除（只计数）；到期晚于 2026-09-25 与路径缺价的候选保留，realised = False。",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None, help="每名只处理前 n 个链文件日（调试，不写正式输出）")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out-dir", default=None, help="调试输出目录（缺省写正式位置）")
    a = ap.parse_args()
    names = a.names or NAMES
    debug = a.limit is not None or a.names is not None or a.out_dir is not None
    out_data = Path(a.out_dir) if a.out_dir else OUT_DATA
    out_rep = Path(a.out_dir) if a.out_dir else OUT
    out_data.mkdir(parents=True, exist_ok=True)
    out_rep.mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    order = sorted(names, key=lambda t: -len(list((bp.TREE[t] / t).glob("*.csv"))))
    results = []
    jobs = [(tk, a.limit) for tk in order]
    if a.workers > 1:
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            for res in ex.map(_worker, jobs):
                print(f"{res['ticker']}: 文件日 {len(res['chainday'])}，候选 {len(res['cand'])}，{res['secs']:.0f} 秒", flush=True)
                results.append(res)
    else:
        for j in jobs:
            res = _worker(j)
            print(f"{res['ticker']}: 文件日 {len(res['chainday'])}，候选 {len(res['cand'])}，{res['secs']:.0f} 秒", flush=True)
            results.append(res)
    cd = pd.concat([r["chainday"] for r in results], ignore_index=True)
    cand = pd.concat([r["cand"] for r in results if len(r["cand"])], ignore_index=True)
    files = pd.concat([r["files"] for r in results], ignore_index=True)
    for c in sg_FUNNEL_ALL:
        cd[c] = cd[c].fillna(0).astype(int)
    cd["period"] = cd.t.map(period_of)
    cd["group"] = cd.ticker.map(GROUP)
    cd["role"] = cd.ticker.map(ROLE)
    cd, cand = add_percentiles(cd, cand)
    # 派生列
    cand["T1_mid_S"] = cand.T1_mid / cand.S
    cand["T1_bid_S"] = cand.T1_bid / cand.S
    cand["vega_usd"] = cand.vega_S * cand.S
    cand["T1_mid_vol"] = cand.T1_mid / cand.vega_usd
    cand["T1_bid_vol"] = cand.T1_bid / cand.vega_usd
    cand["period"] = cand.t.map(period_of)
    cand["year"] = cand.t.dt.year
    cand["group"] = cand.ticker.map(GROUP)
    cand["role"] = cand.ticker.map(ROLE)
    day_cols = ["ticker", "stamp", "week"] + DAY_KEYS + [f"{k}_{s}" for k, l in sg.PCT_SIGNALS.items() if l == "day"
                                                 for s in ("pct", "nobs")]
    cand = cand.merge(cd[day_cols], on=["ticker", "stamp"], how="left", validate="many_to_one")
    for c in ("realised", "cc_assigned", "lmt_filled", "monthly", "decision"):
        if c in cand:
            cand[c] = cand[c].astype("boolean").fillna(False).astype(bool)
    # 有本股期权历史
    panel0 = cand[cand.decision]
    own = pd.DataFrame([sg.own_history_flag(tk, y, panel0, cd) for tk in list(NAMES) + NO_OPTION_DATA for y in OWN_YEARS])
    own_map = {(r.ticker, r.year): r.own_history for r in own.itertuples()}
    cand["own_history"] = [own_map.get((tk, y), False) for tk, y in zip(cand.ticker, cand.year)]
    cand = cand.sort_values(["ticker", "t", "expiry", "strike"]).reset_index(drop=True)
    panel = cand[cand.decision].reset_index(drop=True)
    cd = cd.sort_values(["ticker", "t", "stamp"]).reset_index(drop=True)

    cd.to_parquet(out_data / CHAINDAY.name, index=False)
    cand.to_parquet(out_data / ALLDAYS.name, index=False)
    panel.to_parquet(out_data / PANEL.name, index=False)
    own.to_csv(out_data / OWN.name, index=False)
    files.to_csv(out_data / FILES.name, index=False)
    pd.DataFrame(COLUMNS, columns=["file", "column", "meaning", "unit"]).to_csv(out_data / COLS.name, index=False)

    # ---- 质检汇总
    rows = []
    for tk in names:
        c = cd[cd.ticker == tk]
        p = panel[panel.ticker == tk]
        q = c[c.qualifying]
        dec = c[c.decision]
        rows.append({"ticker": tk, "group": GROUP[tk], "role": ROLE[tk], "n_files": len(c), "n_qualifying": len(q),
                     "n_parity_fail": int((c.qc == "parity_fail").sum()), "n_parity_na": int((c.qc == "parity_na").sum()),
                     "n_no_price": int((c.qc == "no_price").sum()), "n_decision": len(dec),
                     "n_alldays": int((cand.ticker == tk).sum()), "n_panel": len(p), "n_panel_realised": int(p.realised.sum()),
                     **{k: int(q[k].sum()) for k in sg_FUNNEL_ALL},
                     "n_name_expiry": int(p.drop_duplicates("expiry").shape[0]),
                     "n_weeks_with_cand": int(p.week.nunique()),
                     "first_decision": str(dec.t.min().date()) if len(dec) else "", "last_decision": str(dec.t.max().date()) if len(dec) else ""})
    qc_name = pd.DataFrame(rows)
    qc_name.to_csv(out_rep / "qc_by_name.csv", index=False)
    pr = panel[panel.realised]
    cnt = pr.groupby(["ticker", "period"]).agg(n_rows=("T1_mid", "size"), n_stamps=("stamp", "nunique")).reset_index()
    cnt = cnt.merge(pr.drop_duplicates(["ticker", "period", "expiry"]).groupby(["ticker", "period"]).size()
                    .rename("n_name_expiry").reset_index(), on=["ticker", "period"])
    cnt.to_csv(out_rep / "counts_by_name_period.csv", index=False)
    srows = []
    scopes = [("合并", [t for t in NAMES if t not in LIST_ONLY]), ("持仓组", HOLD), ("对照组", CTRL),
              ("持仓组去掉 INTC", [t for t in HOLD if t != "INTC"]), ("仅 FORM ENTG", ["FORM", "ENTG"])] + [(t, [t]) for t in NAMES]
    for sc, members in scopes:
        for per in ["all", "P1", "P2", "P3"]:
            d = panel[panel.ticker.isin(members)]
            if per != "all":
                d = d[d.period == per]
            m = t1_vol_pooled(d, "T1_mid")
            b = t1_vol_pooled(d, "T1_bid")
            h = t1_vol_pooled(with_halfspread(d), "HS_fv")
            srows.append({"scope": sc, "period": per, "mid_ew": m["T1_vol_ew"], "bid_ew": b["T1_vol_ew"],
                          "hs_ew": h["T1_vol_ew"], "mid_cw": m["T1_vol_cw"], "bid_cw": b["T1_vol_cw"],
                          "hs_cw": h["T1_vol_cw"], "n_rows": m["n_rows"], "n_names": m["n_names"]})
    sanity = pd.DataFrame(srows)
    sanity.to_csv(out_rep / "t1_sanity.csv", index=False)
    qt = qc_vs_trim(cand)
    qt.to_csv(out_rep / QC_TRIM.name, index=False)
    qs = qc_trim_summary(qt)
    # 与 cc14 回测决策戳对照
    bt = pd.read_parquet(BACKTEST_STAMPS)
    bt = bt[bt.decision & bt.ticker.isin(names)][["ticker", "week", "t"]]
    mine = cd[cd.decision][["ticker", "week", "t"]]
    m = bt.merge(mine, on=["ticker", "week"], how="outer", suffixes=("_bt", "_rich"), indicator=True)
    cmp_bt = {"n_both": int((m._merge == "both").sum()),
              "n_same": int(((m._merge == "both") & (m.t_bt == m.t_rich)).sum()),
              "only_rich": int((m._merge == "right_only").sum()), "only_bt": int((m._merge == "left_only").sum())}

    inputs = {rel(p): sha256(p) for p in [
        common.CC / "prices_daily.csv", common.CC / "trading_calendar.csv", common.CC / "ticker_meta.csv",
        common.CC / "earnings_dates.csv", common.CC / "dividends.csv", common.DATA / "aux" / "dtb3_daily.csv",
        vol.FORECAST_CACHE, vol.SELECTION, sg.SPY_IV_FILE, BACKTEST_STAMPS, TRIM_DETAIL, TRIM_PRICES, sg.EVENTS_BUILD_RUN]}
    es = earn_asof_summary(panel, cd)
    listing = hashlib.sha256("\n".join(f"{r.path} {r.sha256}" for r in files.sort_values("path").itertuples())
                             .encode()).hexdigest()
    manifest = {
        "script": rel(Path(__file__)), "spec": "research/cc14/rich/SPEC.md v0.2 §1–§3",
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runtime_sec": round(time.time() - t_start, 1), "debug_run": debug,
        "inputs_sha256": inputs,
        "code_sha256": {rel(p): sha256(p) for p in CODE_FILES},
        "chain_files": {"n": int(len(files)), "listing": rel(out_data / FILES.name), "listing_digest_sha256": listing},
        "parameters": {"dte": [sg.DTE_MIN, sg.DTE_MAX], "otm": [sg.OTM_MIN, sg.OTM_MAX], "min_bid": sg.MIN_BID,
                       "max_spread": sg.MAX_SPREAD, "vega_S_min": sg.VEGA_S_MIN, "iv_valid": list(sg.IV_VALID),
                       "fee": sg.FEE, "parity_max_dev": bp.PARITY_MAX_DEV, "ref_window_days": sg.REF_WINDOW_DAYS,
                       "ref_min_obs": sg.REF_MIN_OBS, "ref_min_span_days": sg.REF_MIN_SPAN_DAYS,
                       "skew_x": sg.SKEW_X, "sigma_p_h": sg.SIGMA_P_H, "sigma_p_method": vol.selected_method(),
                       "listing_min_rows": sg.LISTING_MIN_ROWS, "qc_trim_tol": QC_TRIM_TOL, "tie_rel": TIE_REL, "est_pad_days_W": sg.est_pad_days(),
                       "otm_bins": [b[2] for b in sg.OTM_BINS], "dte_bins": [b[2] for b in sg.DTE_BINS],
                       "periods": {k: [str(x.date()), str(y.date())] for k, x, y in PERIODS},
                       "names": {"持仓组": HOLD, "只列出": LIST_ONLY, "对照组": CTRL, "无历史链": NO_OPTION_DATA},
                       "own_history_years": OWN_YEARS, "earn_lead": sg.earn_lead_info(), "earn_lead_alt": LEAD_ALT,
                       "earn_asof_center": {"same_q_days": sg.SAME_Q_DAYS, "same_q_tol": sg.SAME_Q_TOL,
                                            "recent_q_days": sg.RECENT_Q_DAYS}},
        "deviations": DEVIATIONS + [earn_asof_deviation(es)],
        "counts": {"chain_days": int(len(cd)), "qualifying": int(cd.qualifying.sum()),
                   "decision_days": int(cd.decision.sum()), "alldays_rows": int(len(cand)), "panel_rows": int(len(panel)),
                   "panel_realised": int(panel.realised.sum()), "compare_backtest_decisions": cmp_bt,
                   "qc_vs_T_trim": {k: qs[k] for k in ("n", "n_decision", "re_max_abs", "state_diff", "state_diff_fix",
                                                        "n_big", "n_big_fix", "big_state_diff")},
                   "earn_asof": es},
        "outputs": {},
    }
    write_report(cd, cand, panel, own, qc_name, cnt, sanity, manifest, cmp_bt, qt, out_rep)
    for p in [out_data / CHAINDAY.name, out_data / ALLDAYS.name, out_data / PANEL.name, out_data / OWN.name,
              out_data / FILES.name, out_data / COLS.name, out_rep / "qc_by_name.csv", out_rep / "counts_by_name_period.csv",
              out_rep / "t1_sanity.csv", out_rep / QC_TRIM.name, out_rep / "PANEL.md"]:
        manifest["outputs"][rel(p)] = sha256(p)
    (out_rep / "run_manifest_panel.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str),
                                                     encoding="utf-8")
    print(f"完成：chainday {len(cd)}，alldays {len(cand)}，panel {len(panel)}，{time.time() - t_start:.0f} 秒")


if __name__ == "__main__":
    main()
