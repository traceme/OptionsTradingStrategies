"""cc14 §13 真实 bid 历史回测：候选合约面板（panel.parquet）。

规格：research/cc14/MODEL_SPEC.md v0.3 §13.0–§13.1（下文 §号均指该文件）。数据口径用 common.py；
σ̂ 用 vol.py（选定方法与 F1 两套）；跳空用 jumps.py；定价用 core.py（模型 A）。

数据
- DoltHub 链 CSV（列 ticker,expiry,strike,option_type,bid,ask,implied_volatility,delta,gamma,vega,theta）：
    冻结树 data/options/iv_history/raw/dolthub/option_chain/<T>/<戳>.csv：MU INTC LITE MRVL 与对照组
      ADI AMAT AMD AVGO KLAC LRCX MCHP NXPI ON QCOM TXN NVDA GOOGL TSM；
    cc14 树 data/cc14/raw/dolthub/option_chain/<T>/<戳>.csv：FORM WDC MXL ENTG。
  两棵树的 CSV 格式相同（核心六只与同业十二只也相同）。冻结树根目录的 option_chain_<年>.parquet、
  option_chain_TSM.parquet 是同一数据的子集副本（2019 全年、2020-01..02、2026-08..09 的核心五只；TSM 全部），
  列名不同（act_symbol/expiration/call_put/vol），不另读，只用 CSV（本脚本的 --check-parquet 抽查二者一致）。
- 戳 → 交易日：≤ 戳日的最后一个交易日（common.sessions()，与 dolthub_provider.to_trading_date 同法；
  2019 年的周六戳 = 周五收盘，假日戳重复前一交易日）。同一交易日多个戳时取戳日 = 交易日者，否则取最早的戳。
  空文件（只有表头）不算戳。
- 决策戳（§13.1"统一用每 ISO 周的首个戳""下一笔的决策日 = 上一笔到期日之后的第一个可用戳"）：每个名字、每个 ISO 周
  （按交易日）取第一个可用戳。可用 = 非空、有 S_t、通过平价质检（ok 或 parity_na）。当周首个非空戳未通过质检时，按
  交易日顺序检查同周后面的戳，取第一个通过者；整周都不通过则该周没有决策戳。所有名字同一规则。
  stamps.parquet 记录检查过的每个戳（week_rank = 同周非空戳中的序号，0 = 周首戳；decision = 是否为该周决策戳）。
  到期日都是周五（或周五休市时的周四），到期日之后同周没有交易日，所以"到期日之后的第一个可用戳"就是之后各周决策戳中
  的第一个；序列逻辑见 strategies.run_sequence。

候选（每个决策戳）：call，25 ≤ DTE ≤ 52（日历日），K ≥ S_t，bid ≥ 0.05，ask ≥ bid，价差 (a − b)/m ≤ 15%。
- S_t = 该交易日 close_raw；平价远期只作质检：到期 3–60 天、近平值（|K/S − 1| < 10%）成对报价的
  K + e^{rT}(C − P) 中位数，折现并加回 (t, e] 股息现值得到 S_parity，各到期取中位数；
  |S_parity/S_t − 1| > 2% 的戳整戳剔除并记录（qc = parity_fail）；没有成对报价时保留并标 parity_na。
- S_e = 到期日（或之前最后一个交易日）close_raw；到期晚于 2026-09-25 的合约不入面板（计数）。
- 拆股、分拆：由 close_raw/close 的比值变化识别（与 DATA_REPORT_prices.md §4 的 8 次一致，含 WDC 2025-02-24
  分拆）；(t, e] 含该日的合约保留在面板中但 span_split = True、X 为空，策略层按"剔除的交易"计数。

时点一致的输入（只用 ≤ t 的数据）
- r = common.rate(t)；β = common.weekly_beta(ticker, t)，不足 52 周用同日其他回测名字 β 的中位数，截到 [0.8, 2.0]；
  μ1_t = r + β·5%；μ4_t = core.mu4_from_prices(adj_close ≤ t)。
- 财报：jumps.jump_dist_for(ticker, t, e)（§5 两日窗；历史事件只用 d+1 ≤ t；公布日按实际日期，§5 回测约定）。
- σ̂：N − n_ex → core.nearest_h → vol.xi_sigma_h（≤ 30 → 21 日预测，否则 42 日）；
  vol.pit_sigma_frame 取 date ≤ t 的最近一行，选定方法（vol.selected_method()）与 F1 各一列。
- 股息：common.dividends_between(ticker, t, e)；dividends.csv 是拆股调整金额（与 close 同口径），
  按 t 日 close_raw/close 还原为实际金额（与 S_t、K 同口径）。

事后量（不可实现，只作诊断）
- ĝ（§13.0.3）：该名字同一分段（按 t 归段）的 adj_close 日对数收益均值 ×252 + ½·年化方差（ddof = 1，含财报日）；
  分段区间 = [max(分段起点, 该名字首个决策戳), min(分段终点, 该名字最后一个决策戳 + 52 天, 2026-09-25)]
  （TSM 的链只到 2020-11，区间不延伸到没有交易的时段）。
- X^dn = p·e^{rT} − f − (S_e^dn − K)^+ − c_R1(S_e^dn)·1{S_e^dn > K}，S_e^dn = S_e·exp(−(ĝ − μ1_t)·T)。

输出
  data/cc14/backtest/panel.parquet      一行一个候选合约（列说明见 research/cc14/backtest/panel_columns.csv）
  data/cc14/backtest/stamps.parquet     一行一个 (名字, 决策戳)：质检、候选数、时点输入
  data/cc14/backtest/input_files.csv    读过的每个链文件与 sha256
  research/cc14/backtest/panel_qc.csv、parity_dropped.csv、split_events.csv、ghat.csv、panel_columns.csv
  research/cc14/backtest/run_manifest_panel.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps, vol  # noqa: E402

ASOF = common.ASOF
TREE_CANON = common.DATA / "options" / "iv_history" / "raw" / "dolthub" / "option_chain"
TREE_CC14 = common.DATA / "cc14" / "raw" / "dolthub" / "option_chain"
OUT_DATA = common.DATA / "cc14" / "backtest"
OUT = ROOT / "research" / "cc14" / "backtest"
PANEL = OUT_DATA / "panel.parquet"
STAMPS = OUT_DATA / "stamps.parquet"

HOLD_A = ["MU", "INTC", "LITE"]                  # §13.1 A 层（冻结树）
HOLD_CAL = ["FORM", "WDC", "MXL", "ENTG"]        # 校准样本（cc14 树），不单独出结论
LIST_ONLY = ["MRVL"]                             # 样本过短，只列出
CTRL = ["ADI", "AMAT", "AMD", "AVGO", "KLAC", "LRCX", "MCHP", "NXPI", "ON", "QCOM", "TXN", "NVDA", "GOOGL", "TSM"]
NAMES = HOLD_A + HOLD_CAL + LIST_ONLY + CTRL
ROLE = {**{t: "A层" for t in HOLD_A}, **{t: "校准样本" for t in HOLD_CAL}, **{t: "仅列出" for t in LIST_ONLY},
        **{t: "对照组" for t in CTRL}}
GROUP = {t: ("holding14" if t not in CTRL else "control") for t in NAMES}
TREE = {t: (TREE_CC14 if t in HOLD_CAL else TREE_CANON) for t in NAMES}
NO_OPTION_DATA = ["NBIS", "CBRS", "HBM", "BE", "TEM", "AXTI"]   # §13.1：无历史期权数据

DTE_MIN, DTE_MAX = 25, 52                        # §13.1
MIN_BID, MAX_SPREAD = core.MIN_BID, core.MAX_SPREAD
PARITY_MAX_DEV = 0.02
PARITY_DTE = (3, 60)
PARITY_BAND = 0.10
SPLIT_TOL = 0.01
MU2_TICKERS = ["INTC", "LITE"]                   # §13.2 M-μ2g15
G_MU2, H_MU2 = 0.15, 1.0
PERIODS = [("P1", pd.Timestamp("1900-01-01"), pd.Timestamp("2022-12-31")),
           ("P2", pd.Timestamp("2023-01-01"), pd.Timestamp("2024-12-31")),
           ("P3", pd.Timestamp("2025-01-01"), pd.Timestamp("2026-09-30"))]
PERIOD_LABEL = {"P1": "起点–2022-12", "P2": "2023-01–2024-12", "P3": "2025-01–2026-09", "all": "全期",
                "ex2526": "剔除 2025–26（决策日 ≤ 2024-12）"}
SIGMAS = ("sel", "F1")
# §13.2 无模型策略的匹配口径（strategies.py 用同一组常数；这里只用于漏斗计数）
U_DELTA_TARGETS, U_DELTA_TOL = (0.10, 0.20, 0.30), 0.05
U_K_TARGETS = ((0.05, 0.025), (0.10, 0.025), (0.15, 0.05))     # (x, 容差)：x ≤ 10% ±2.5pp，x ≥ 15% ±5pp
U_NAMES = [f"U-δ{d:.2f}" for d in U_DELTA_TARGETS] + [f"U-k{int(round(x * 100))}" for x, _ in U_K_TARGETS]
FUNNEL_STEPS = ("otm", "bid", "spread")                         # 漏斗：DTE+K≥S 之后 → bid ≥ 0.05 → 价差 ≤ 15%


# ================================================================== 小工具
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    p = Path(p).resolve()
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def period_of(d) -> str:
    d = pd.Timestamp(d)
    for k, a, b in PERIODS:
        if a <= d <= b:
            return k
    return "out"


def stamp_to_trading_date(stamp) -> pd.Timestamp | None:
    """≤ 戳日的最后一个交易日（dolthub_provider.to_trading_date 同法，用 cc14 日历）。"""
    s = common.sessions()
    i = s.searchsorted(pd.Timestamp(stamp), side="right") - 1
    return s[i] if i >= 0 else None


def last_session_le(d) -> pd.Timestamp:
    s = common.sessions()
    return s[s.searchsorted(pd.Timestamp(d), side="right") - 1]


def next_session_after(d) -> pd.Timestamp | None:
    s = common.sessions()
    i = s.searchsorted(pd.Timestamp(d), side="right")
    return s[i] if i < len(s) else None


@lru_cache(maxsize=None)
def price_frame(ticker: str) -> pd.DataFrame:
    """单名日表：close、close_raw、adj_close、open、open_raw（= open × close_raw/close）、ratio = close_raw/close。"""
    p = common._prices_long()
    g = p[p.ticker == ticker].set_index("date").sort_index()
    g = g[g.index >= common.first_valid(ticker)]
    out = g[["close", "close_raw", "adj_close", "open"]].copy()
    out["ratio"] = out.close_raw / out.close
    out["open_raw"] = out.open * out.ratio
    return out


def split_events(ticker: str) -> pd.DataFrame:
    """拆股 / 分拆日：close_raw/close 在 d 日相对前一日下降超过 1%（比例 = 前一日比值 / 当日比值）。"""
    pf = price_frame(ticker)
    q = pf.ratio.shift(1) / pf.ratio
    hit = q[(q - 1).abs() > SPLIT_TOL].dropna()
    return pd.DataFrame({"ticker": ticker, "date": hit.index, "factor": hit.values})


# ================================================================== 戳
def is_empty_csv(p: Path) -> bool:
    with open(p, "rb") as f:
        f.readline()
        return not f.readline().strip()


def stamp_index(ticker: str) -> pd.DataFrame:
    """该名字全部戳 → 交易日；列 stamp, path, tdate, exact, is_empty, week, usable（非空且同交易日去重后保留）,
    week_rank（usable 戳在同周的序号，0 = 周首个非空戳）, week_first（week_rank == 0）, first_in_week_empty, first_valid_ok。"""
    d = TREE[ticker] / ticker
    files = sorted(d.glob("*.csv"))
    rows = []
    for f in files:
        st = pd.Timestamp(f.stem)
        td = stamp_to_trading_date(st)
        if td is None or td > ASOF:
            continue
        rows.append({"stamp": st, "path": f, "tdate": td, "exact": st == td, "is_empty": is_empty_csv(f)})
    df = pd.DataFrame(rows)
    iso = df.tdate.dt.isocalendar()
    df["week"] = iso["year"].astype(int) * 100 + iso["week"].astype(int)
    first_any = df.sort_values(["tdate", "stamp"]).groupby("week").stamp.first()
    ne = df[~df.is_empty].copy()
    # 同一交易日：优先戳日 = 交易日，其次最早戳
    ne = ne.sort_values(["tdate", "exact", "stamp"], ascending=[True, False, True]).drop_duplicates("tdate")
    ne = ne.sort_values("tdate")
    ne["week_rank"] = ne.groupby("week").cumcount()
    rank = dict(zip(ne.path, ne.week_rank))
    df["usable"] = df.path.isin(set(ne.path))
    df["week_rank"] = df.path.map(rank).astype("Int64")
    df["week_first"] = df.week_rank.eq(0).fillna(False).astype(bool)
    df["first_in_week_empty"] = df.week.map(first_any).eq(df.stamp) & df.is_empty
    df["first_valid_ok"] = df.tdate >= common.first_valid(ticker)
    return df.sort_values(["tdate", "stamp"]).reset_index(drop=True)


def candidate_stamps(ticker: str) -> pd.DataFrame:
    """可作决策戳的戳（非空、同交易日去重、不早于价格首个有效日），按交易日排序；process_name 逐周按 week_rank 检查。"""
    si = stamp_index(ticker)
    return si[si.usable & si.first_valid_ok].sort_values(["tdate", "stamp"]).reset_index(drop=True)


def read_chain(path: Path) -> pd.DataFrame:
    c = pd.read_csv(path)
    c["expiry"] = pd.to_datetime(c["expiry"])
    c["option_type"] = c["option_type"].astype(str).str.upper().str[0]
    for k in ("strike", "bid", "ask", "delta", "implied_volatility"):
        c[k] = pd.to_numeric(c[k], errors="coerce")
    return c


# ================================================================== 质检、股息
def raw_dividends(ticker: str, t, e) -> pd.DataFrame:
    """(t, e] 内除息：金额按 t 日 close_raw/close 还原为实际金额。"""
    d = common.dividends_between(ticker, t, e)
    if d.empty:
        return d.assign(amount_raw=[])
    pf = price_frame(ticker)
    ratio = float(pf.ratio.loc[:pd.Timestamp(t)].iloc[-1])
    return d.assign(amount_raw=d.amount.values * ratio)


def parity_spot(chain: pd.DataFrame, ticker: str, t, S: float, r: float) -> tuple[float, int]:
    """近到期（3–60 天）逐到期平价远期 → 现价（折现 + 股息现值），取中位数。返回 (S_parity, 到期个数)。"""
    g0 = chain[(chain.bid > 0) & (chain.ask >= chain.bid)].copy()
    g0["mid"] = 0.5 * (g0.bid + g0.ask)
    g0["is_call"] = g0.option_type.eq("C")
    vals = []
    for e, g in g0.groupby("expiry"):
        dte = (pd.Timestamp(e) - pd.Timestamp(t)).days
        if dte < PARITY_DTE[0] or dte > PARITY_DTE[1]:
            continue
        T = dte / 365.0
        F, n = vol.parity_forward(g, T, r, S, PARITY_BAND)
        if n == 0 or not np.isfinite(F):
            continue
        dv = raw_dividends(ticker, t, e)
        pv = float(np.sum(dv.amount_raw.values * np.exp(-r * (dv.ex_date - pd.Timestamp(t)).dt.days.values / 365.0))) \
            if len(dv) else 0.0
        vals.append(F * math.exp(-r * T) + pv)
    if not vals:
        return float("nan"), 0
    return float(np.median(vals)), len(vals)


def u_match(c: pd.DataFrame, S: float) -> dict:
    """各无模型策略在表 c 中是否有匹配合约（|δ − 目标| ≤ 0.05；|K/S − 1 − x| ≤ 容差）。"""
    d = c["delta"].to_numpy(float) if "delta" in c else np.full(len(c), np.nan)
    m = c["strike"].to_numpy(float) / S - 1.0
    out = {}
    for tgt in U_DELTA_TARGETS:
        out[f"U-δ{tgt:.2f}"] = bool((np.isfinite(d) & (np.abs(d - tgt) <= U_DELTA_TOL + 1e-12)).any())
    for x, tol in U_K_TARGETS:
        out[f"U-k{int(round(x * 100))}"] = bool((np.isfinite(m) & (np.abs(m - x) <= tol + 1e-12)).any())
    return out


def candidates(chain: pd.DataFrame, t, S: float) -> tuple[pd.DataFrame, dict]:
    """§13.1 候选过滤与漏斗计数（行数 n_*；各无模型策略在每一步之后是否仍有匹配合约 fu_<策略>_<步>）。"""
    c = chain[chain.option_type.eq("C")].copy()
    fun = {"n_calls": len(c)}
    c["dte"] = (c.expiry - pd.Timestamp(t)).dt.days
    c = c[(c.dte >= DTE_MIN) & (c.dte <= DTE_MAX)]
    fun["n_dte"] = len(c)
    c = c[c.strike >= S - 1e-9]
    fun["n_otm"] = len(c)
    fun.update({f"fu_{k}_otm": v for k, v in u_match(c, S).items()})
    c = c[c.bid >= MIN_BID]
    fun["n_bid"] = len(c)
    fun.update({f"fu_{k}_bid": v for k, v in u_match(c, S).items()})
    c = c[(c.ask >= c.bid) & np.isfinite(c.ask)]
    c["mid"] = 0.5 * (c.bid + c.ask)
    c["spread"] = (c.ask - c.bid) / c.mid
    c = c[c.spread <= MAX_SPREAD + 1e-12]
    fun["n_spread"] = len(c)
    fun.update({f"fu_{k}_spread": v for k, v in u_match(c, S).items()})
    c = c.sort_values(["expiry", "strike"]).drop_duplicates(["expiry", "strike"], keep="first")
    fun["n_cand"] = len(c)
    return c.reset_index(drop=True), fun


# ================================================================== 时点输入
_BETA_CACHE: dict = {}


def beta_at(ticker: str, t) -> dict:
    """β_t：本股 104 周（≥ 52 周）；否则同日其他回测名字（≥ 52 周）β 的中位数。截到 [0.8, 2.0]。"""
    t = pd.Timestamp(t)
    key = (ticker, t)
    if key in _BETA_CACHE:
        return _BETA_CACHE[key]
    b = common.weekly_beta(ticker, t)
    if b["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(b["beta_raw"]):
        out = {"beta_raw": b["beta_raw"], "beta_weeks": b["n_weeks"], "beta_src": "own"}
    else:
        vals = [common.weekly_beta(p, t) for p in NAMES if p != ticker]
        vals = [v["beta_raw"] for v in vals if v["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(v["beta_raw"])]
        out = {"beta_raw": float(np.median(vals)) if vals else float("nan"), "beta_weeks": b["n_weeks"],
               "beta_src": "peer_median"}
    out["beta_used"] = float(np.clip(out["beta_raw"], *core.BETA_CLIP))
    _BETA_CACHE[key] = out
    return out


def stamp_inputs(ticker: str, t) -> dict:
    """决策日 t 的名字级时点输入：r、β、μ1、μ4。"""
    t = pd.Timestamp(t)
    r = common.rate(t)
    b = beta_at(ticker, t)
    adj = price_frame(ticker).adj_close
    mu4, info = core.mu4_from_prices(adj[adj.index <= t].values)
    return {"r": float(r), **b, "mu1": float(core.mu1(r, b["beta_raw"])), "mu4": float(mu4),
            "mu4_status": info["status"]}


@lru_cache(maxsize=None)
def sigma_frame(ticker: str, h: int) -> pd.DataFrame:
    return vol.pit_sigma_frame(ticker, h)


def sigma_at(ticker: str, t, h: int) -> tuple[float, float, str]:
    """(σ_sel, σ_F1, fit_date)：date ≤ t 的最近一行。"""
    f = sigma_frame(ticker, int(h))
    i = f.index.searchsorted(pd.Timestamp(t), side="right") - 1
    if i < 0:
        return float("nan"), float("nan"), ""
    row = f.iloc[i]
    return float(row.sigma_sel), float(row.sigma_F1), str(row.fit_date)


def expiry_inputs(ticker: str, t, e) -> dict:
    """到期 e 的时点输入：N、n_ex、cross、跳空分布、σ̂（两套）、股息（实际金额、距 t 的年）。"""
    t, e = pd.Timestamp(t), pd.Timestamp(e)
    N = common.sessions_between(t, e)
    jd, js, cross, n_ex = jumps.jump_dist_for(ticker, t, e)
    ci = jumps.cross_info(ticker, t, e)
    n_eff = N - n_ex
    h = int(core.nearest_h(n_eff))
    hs = vol.xi_sigma_h(h)
    s_sel, s_f1, fit = sigma_at(ticker, t, hs)
    dv = raw_dividends(ticker, t, e)
    return {"N": N, "n_ex": int(n_ex), "cross": bool(cross), "n_events": int(ci["n_events"]),
            "event_unconfirmed": bool(ci["any_unconfirmed"]), "jd": jd, "jump_scale": float(js),
            "h_xi": h, "h_sigma": hs, "sigma_sel": s_sel, "sigma_F1": s_f1, "sigma_fit_date": fit,
            "div_amt": dv.amount_raw.values.astype(float) if len(dv) else None,
            "div_tau": ((dv.ex_date - t).dt.days.values / 365.0) if len(dv) else None,
            "div_sum": float(dv.amount_raw.sum()) if len(dv) else 0.0}


# ================================================================== 预测（模型 A）
def predict(ticker: str, t, cand: pd.DataFrame, inp: dict, ghat: float | None = None) -> pd.DataFrame:
    """对一个决策戳的全部候选计算模型 A 预测。PIT 列只依赖 ≤ t 的数据；ghat 列（事后）单独给。
    返回与 cand 同序的 DataFrame。"""
    t = pd.Timestamp(t)
    S = float(inp["S"])
    r = float(inp["r"])
    n = len(cand)
    out = pd.DataFrame(index=cand.index)
    if n == 0:
        return out
    cols = {}
    per_e = {}
    for e in cand.expiry.unique():
        per_e[pd.Timestamp(e)] = expiry_inputs(ticker, t, e)
    E = [per_e[pd.Timestamp(e)] for e in cand.expiry]
    for k in ("N", "n_ex", "cross", "n_events", "event_unconfirmed", "jump_scale", "h_xi", "h_sigma",
              "sigma_sel", "sigma_F1", "sigma_fit_date", "div_sum"):
        cols[k] = [x[k] for x in E]
    out = pd.DataFrame(cols, index=cand.index)
    T = ((cand.expiry - t).dt.days / 365.0).values
    out["T"] = T
    K = cand.strike.values.astype(float)
    bid = cand.bid.values.astype(float)
    mu1 = inp["mu1"]
    mu4 = inp["mu4"]
    mu2 = core.mu2(mu1, T, G_MU2, H_MU2) if ticker in MU2_TICKERS else np.full(n, np.nan)
    out["mu2"] = mu2
    res = {f"{c}_{s}": np.full(n, np.nan) for s in SIGMAS
           for c in ("ex_mu1", "ex_mu4", "ex_mu2", "mu_star", "p_assign_mu1", "p_assign_mu4", "p_assign_mu2",
                     "ex_ghat", "p_assign_ghat")}
    # 按跳空分布分组（同一 t、同一事件数的到期共用 JumpDist）
    grp_key = np.array([f"{x['n_events']}" for x in E])
    for gk in np.unique(grp_key):
        ii = np.flatnonzero(grp_key == gk)
        e0 = E[ii[0]]
        jd = e0["jd"]
        vf = core.var_factor(N=np.array([E[i]["N"] for i in ii]), n_ex=np.array([E[i]["n_ex"] for i in ii]))
        # 股息：逐合约 (n, k)
        kmax = max([0] + [0 if E[i]["div_amt"] is None else len(E[i]["div_amt"]) for i in ii])
        if kmax:
            DA = np.full((ii.size, kmax), np.nan)
            DT = np.full((ii.size, kmax), np.nan)
            for j, i in enumerate(ii):
                if E[i]["div_amt"] is not None:
                    m = len(E[i]["div_amt"])
                    DA[j, :m] = E[i]["div_amt"]
                    DT[j, :m] = E[i]["div_tau"]
            dk = dict(div_amt=DA, div_tau=DT)
        else:
            dk = {}
        kw = dict(cross=np.array([E[i]["cross"] for i in ii]) if jd is not None else None, jumps=jd,
                  jump_scale=np.array([E[i]["jump_scale"] for i in ii]), **dk)
        for s in SIGMAS:
            sig = np.array([E[i][f"sigma_{'sel' if s == 'sel' else 'F1'}"] for i in ii], float)
            ok = np.isfinite(sig) & (sig > 0)
            if not ok.any():
                continue
            iok = ii[ok]
            kw2 = {k: (v[ok] if isinstance(v, np.ndarray) else v) for k, v in kw.items()}
            pr = core.Pricer(S, K[iok], T[iok], r, sig[ok], vf[ok], **kw2)
            ex1, p1 = pr.expected_excess(bid[iok], mu1)
            res[f"ex_mu1_{s}"][iok], res[f"p_assign_mu1_{s}"][iok] = ex1, p1
            if np.isfinite(mu4):
                ex4, p4 = pr.expected_excess(bid[iok], mu4)
                res[f"ex_mu4_{s}"][iok], res[f"p_assign_mu4_{s}"][iok] = ex4, p4
            if ticker in MU2_TICKERS:
                ex2, p2 = pr.expected_excess(bid[iok], mu2[iok])
                res[f"ex_mu2_{s}"][iok], res[f"p_assign_mu2_{s}"][iok] = ex2, p2
            res[f"mu_star_{s}"][iok] = pr.mu_star(bid[iok])
            if ghat is not None and np.isfinite(ghat):
                exg, pg = pr.expected_excess(bid[iok], ghat)
                res[f"ex_ghat_{s}"][iok], res[f"p_assign_ghat_{s}"][iok] = exg, pg
    for k, v in res.items():
        out[k] = v
    return out


def pit_u(ticker: str, t, cand: pd.DataFrame, inp: dict, S_e: np.ndarray, mu) -> dict:
    """PIT u = F_A(S_e | ·, μ) = 1 − P(S_T > S_e)（两套 σ）；供 §13.4(c)。"""
    t = pd.Timestamp(t)
    out = {f"u_ghat_{s}": np.full(len(cand), np.nan) for s in SIGMAS}
    if len(cand) == 0 or mu is None or not np.isfinite(mu):
        return out
    T = ((cand.expiry - t).dt.days / 365.0).values
    for e in cand.expiry.unique():
        ii = np.flatnonzero(cand.expiry.values == e)
        x = expiry_inputs(ticker, t, e)
        vf = core.var_factor(N=x["N"], n_ex=x["n_ex"])
        kw = dict(cross=x["cross"] if x["jd"] is not None else None, jumps=x["jd"], jump_scale=x["jump_scale"])
        if x["div_amt"] is not None:
            kw.update(div_amt=x["div_amt"], div_tau=x["div_tau"])
        for s in SIGMAS:
            sig = x["sigma_sel"] if s == "sel" else x["sigma_F1"]
            if not (np.isfinite(sig) and sig > 0):
                continue
            ok = np.isfinite(S_e[ii])
            if not ok.any():
                continue
            pr = core.Pricer(float(inp["S"]), S_e[ii][ok], T[ii][ok], float(inp["r"]), sig, vf, **kw)
            out[f"u_ghat_{s}"][ii[ok]] = 1.0 - pr.moments(mu)["P"]
    return out


# ================================================================== ĝ
def ghat_table(first_stamp: dict, last_stamp: dict | None = None) -> pd.DataFrame:
    """ĝ 逐名逐段；区间 = [max(段起点, 首个决策戳), min(段终点, 最后决策戳 + 52 天, ASOF)]。"""
    last_stamp = last_stamp or {}
    rows = []
    for tk in NAMES:
        adj = price_frame(tk).adj_close
        lr = np.log(adj).diff().dropna()
        for k, a, b in PERIODS:
            lo = max(a, first_stamp.get(tk, a))
            hi = min(b, ASOF, last_stamp.get(tk, ASOF) + pd.Timedelta(days=DTE_MAX))
            x = lr[(lr.index > lo) & (lr.index <= hi)]
            n = len(x)
            m = float(x.mean()) * 252 if n else np.nan
            v = float(x.var(ddof=1)) * 252 if n > 1 else np.nan
            rows.append({"ticker": tk, "period": k, "period_label": PERIOD_LABEL[k], "window_start": lo.date(),
                         "window_end": hi.date(), "n_days": n, "mean_log_ann": m,
                         "sigma_ann": math.sqrt(v) if np.isfinite(v) else np.nan,
                         "ghat": m + 0.5 * v if n > 1 else np.nan})
    return pd.DataFrame(rows)


# ================================================================== 单名
def realise(ticker: str, cand: pd.DataFrame, splits: pd.DatetimeIndex, t) -> pd.DataFrame:
    pf = price_frame(ticker)
    t = pd.Timestamp(t)
    es = [last_session_le(e) for e in cand.expiry]
    out = pd.DataFrame(index=cand.index)
    out["e_session"] = es
    out["S_e"] = [float(pf.close_raw.get(d, np.nan)) for d in es]
    nxt = [next_session_after(d) for d in es]
    out["S_open_next"] = [float(pf.open_raw.get(d, np.nan)) if d is not None and d <= ASOF else np.nan for d in nxt]
    out["span_split"] = [bool(((splits > t) & (splits <= d)).any()) for d in es]
    return out


def process_stamp(ticker: str, s, pf: pd.DataFrame, splits: pd.DatetimeIndex, ghat_map: dict) -> tuple[dict, pd.DataFrame | None]:
    """一个戳：质检 → 候选 → 时点输入 → 预测 → 实现值。返回 (stamps 行, 面板行或 None)。"""
    t = s.tdate
    rec = {"ticker": ticker, "stamp": s.stamp, "t": t, "week": int(s.week), "week_rank": int(s.week_rank),
           "path": rel(s.path)}
    S = float(pf.close_raw.get(t, np.nan))
    rec["S"] = S
    if not np.isfinite(S):
        rec["qc"] = "no_price"
        return rec, None
    chain = read_chain(s.path)
    r = common.rate(t)
    Sp, npar = parity_spot(chain, ticker, t, S, r)
    rec.update({"S_parity": Sp, "n_parity_exp": npar, "parity_dev": Sp / S - 1 if np.isfinite(Sp) else np.nan})
    if np.isfinite(Sp) and abs(Sp / S - 1) > PARITY_MAX_DEV:
        rec["qc"] = "parity_fail"
        return rec, None
    rec["qc"] = "ok" if np.isfinite(Sp) else "parity_na"
    cand, fun = candidates(chain, t, S)
    rec.update(fun)
    inp = stamp_inputs(ticker, t)
    inp["S"] = S
    rec.update({k: inp[k] for k in ("r", "beta_raw", "beta_used", "beta_weeks", "beta_src", "mu1", "mu4",
                                    "mu4_status")})
    # 到期晚于 ASOF 的合约不入面板
    real = realise(ticker, cand, splits, t) if len(cand) else pd.DataFrame()
    if len(cand):
        unexp = cand.expiry > ASOF
        rec["n_unexpired"] = int(unexp.sum())
        cand = cand[~unexp].reset_index(drop=True)
        real = real[~unexp.values].reset_index(drop=True)
    else:
        rec["n_unexpired"] = 0
    rec["n_panel"] = len(cand)
    if len(cand) == 0:
        return rec, None
    per = period_of(t)
    gh = ghat_map.get((ticker, per), np.nan)
    pred = predict(ticker, t, cand, inp, gh)
    df = pd.concat([cand[["expiry", "strike", "bid", "ask", "mid", "spread", "delta", "implied_volatility",
                          "dte"]].reset_index(drop=True), pred.reset_index(drop=True),
                    real.reset_index(drop=True)], axis=1)
    df.insert(0, "t", t)
    df.insert(0, "stamp", s.stamp)
    df.insert(0, "ticker", ticker)
    df["S"] = S
    for k in ("r", "beta_raw", "beta_used", "mu1", "mu4"):
        df[k] = inp[k]
    df["period"] = per
    df["ghat"] = gh
    U = pit_u(ticker, t, cand, inp, df.S_e.values.astype(float), gh)
    for k, v in U.items():
        df[k] = v
    return rec, df


def process_name(ticker: str, ghat_map: dict | None = None, limit: int | None = None) -> dict:
    """一个名字：逐 ISO 周按 week_rank 检查戳，取第一个通过质检者为该周决策戳（§13.1"第一个可用戳"）。
    返回 dict(panel, stamps, files)；stamps 含检查过的每个戳（未通过者 decision = False）。limit：只处理前 n 周（调试）。"""
    cs = candidate_stamps(ticker)
    pf = price_frame(ticker)
    splits = pd.DatetimeIndex(split_events(ticker).date)
    ghat_map = ghat_map or {}
    panels, stamps, files = [], [], []
    weeks = cs.week.drop_duplicates().tolist()
    if limit:
        weeks = weeks[:limit]
    for wk in weeks:
        for _, s in cs[cs.week == wk].sort_values("week_rank").iterrows():
            files.append({"ticker": ticker, "path": rel(s.path), "sha256": sha256(s.path)})
            rec, df = process_stamp(ticker, s, pf, splits, ghat_map)
            rec["decision"] = rec["qc"] in ("ok", "parity_na")
            stamps.append(rec)
            if df is not None:
                panels.append(df)
            if rec["decision"]:
                break
    panel = pd.concat(panels, ignore_index=True) if panels else pd.DataFrame()
    return {"ticker": ticker, "panel": panel, "stamps": pd.DataFrame(stamps), "files": pd.DataFrame(files)}


# ================================================================== 实现值与派生列
def add_realised(panel: pd.DataFrame) -> pd.DataFrame:
    p = panel
    T = p["T"].values
    r = p.r.values
    bid = p.bid.values
    K = p.strike.values
    Se = p.S_e.values
    ok = ~p.span_split.values & np.isfinite(Se)
    X = core.x_expiry(bid, Se, K, T, r, core.FEE)
    Xo = core.x_expiry_open(bid, Se, np.where(np.isfinite(p.S_open_next.values), p.S_open_next.values, Se), K, T, r,
                            core.FEE)
    Sdn = Se * np.exp(-(p.ghat.values - p.mu1.values) * T)
    Xdn = core.x_expiry(bid, Sdn, K, T, r, core.FEE)
    p["X"] = np.where(ok, X, np.nan)
    p["X_open"] = np.where(ok & np.isfinite(p.S_open_next.values), Xo, np.nan)
    p["S_e_dn"] = np.where(ok, Sdn, np.nan)
    p["X_dn"] = np.where(ok, Xdn, np.nan)
    p["assigned"] = np.where(ok, Se > K, np.nan)
    p["x_pct"] = p.X / p.S
    p["x_dn_pct"] = p.X_dn / p.S
    p["ann_bid_yield"] = p.bid / p.S * 365.0 / p.dte
    p["moneyness"] = p.strike / p.S - 1
    p["group"] = p.ticker.map(GROUP)
    p["role"] = p.ticker.map(ROLE)
    for s in SIGMAS:
        for m in ("mu1", "mu4", "mu2", "ghat"):
            p[f"ex_pct_{m}_{s}"] = p[f"ex_{m}_{s}"] / p.S
    return p


COLUMNS = [
    ("ticker", "代码"), ("stamp", "DoltHub 原始戳（文件名日期）"), ("t", "决策日 = 戳对应交易日（≤ 戳日的最后一个交易日）"),
    ("expiry", "到期日"), ("strike", "行权价 K"), ("bid", "bid（成交价 p）"), ("ask", "ask"), ("mid", "(b + a)/2"),
    ("spread", "(a − b)/m"), ("delta", "DoltHub 给的 delta（U-δ 用）"), ("implied_volatility", "DoltHub IV"),
    ("dte", "(e − t) 日历日"), ("N", "(t, e] 交易时段数"), ("n_ex", "(t, e] 内剔除的财报日数（§5）"),
    ("cross", "是否跨财报（t < d+1 ≤ e）"), ("n_events", "(t, e] 内跨过的财报次数"),
    ("event_unconfirmed", "窗内财报日未确认"), ("jump_scale", "跳空尺度 s（截至 t）"),
    ("h_xi", "nearest_h(N − n_ex)"), ("h_sigma", "σ̂ 预测期（21/42）"), ("sigma_sel", "σ̂ 选定方法（vol.selected_method）"),
    ("sigma_F1", "σ̂ F1 旧口径"), ("sigma_fit_date", "F5 所用重估日（≤ t）"), ("div_sum", "(t, e] 股息（实际金额，美元/股）"),
    ("T", "(e − t)/365"), ("mu2", "μ2 = μ1 − 期内平均回归（g 15%，H 1 年；仅 INTC、LITE）"),
    ("ex_mu1_<σ>", "模型 A E[X | μ1_t]（美元/股），σ ∈ {sel, F1}"), ("ex_mu4_<σ>", "E[X | μ4_t]"),
    ("ex_mu2_<σ>", "E[X | μ2]（INTC、LITE）"), ("ex_ghat_<σ>", "E[X | ĝ]（事后诊断，不可实现）"),
    ("mu_star_<σ>", "盈亏平衡漂移 μ*"), ("p_assign_mu1_<σ>", "P(S_T > K | μ1)"), ("p_assign_mu4_<σ>", "P(S_T > K | μ4)"),
    ("p_assign_mu2_<σ>", "P(S_T > K | μ2)"), ("p_assign_ghat_<σ>", "P(S_T > K | ĝ)（事后）"),
    ("u_ghat_<σ>", "PIT u = F_A(S_e | μ = ĝ)（事后，§13.4(c)）"),
    ("ex_pct_<μ>_<σ>", "E[X]/S"), ("e_session", "到期日或之前最后一个交易日"), ("S_e", "e_session 的 close_raw"),
    ("S_open_next", "e_session 下一交易日开盘（未复权）"), ("span_split", "(t, e] 含拆股 / 分拆日（剔除）"),
    ("S", "S_t = t 日 close_raw"), ("r", "r_t"), ("beta_raw", "β_t（104 周）"), ("beta_used", "截断后 β"),
    ("mu1", "μ1_t = r + β·5%"), ("mu4", "μ4_t"), ("period", "分段（按 t）"), ("ghat", "ĝ（同名同段，事后）"),
    ("X", "已实现 X（R1 到期收盘，§2），美元/股；剔除行为空"), ("X_open", "已实现 X（R1 次日开盘）"),
    ("S_e_dn", "S_e·exp(−(ĝ − μ1_t)T)"), ("X_dn", "漂移中性 X^dn（事后诊断，含 c_R1，见偏离）"),
    ("assigned", "S_e > K"), ("x_pct", "X/S"), ("x_dn_pct", "X^dn/S"), ("ann_bid_yield", "b/S·365/DTE"),
    ("moneyness", "K/S − 1"), ("group", "holding14 / control"), ("role", "A层 / 校准样本 / 仅列出 / 对照组"),
]


# ================================================================== 主程序
def _worker(args):
    tk, ghat_map, limit = args
    t0 = time.time()
    res = process_name(tk, ghat_map, limit)
    res["secs"] = time.time() - t0
    return res


def check_parquet_copies() -> dict:
    """冻结树根目录的年度 parquet 与 CSV 是否一致（抽查每个文件的全部行）。"""
    D = TREE_CANON.parent
    out = {}
    for f in sorted(D.glob("option_chain_*.parquet")):
        d = pd.read_parquet(f)
        d["date"] = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
        n_ok = n_rows = n_files = 0
        for (dt, tk), g in d.groupby(["date", "act_symbol"]):
            p = TREE_CANON / tk / f"{dt}.csv"
            if not p.exists():
                continue
            c = read_chain(p)
            n_files += 1
            g = g.assign(option_type=g.call_put.str[0].str.upper(), expiry=pd.to_datetime(g.expiration),
                         strike=pd.to_numeric(g.strike))
            m = g.merge(c, on=["expiry", "strike", "option_type"], suffixes=("_pq", "_csv"))
            n_rows += len(g)
            n_ok += int((np.isclose(m.bid_pq.astype(float), m.bid_csv) & np.isclose(m.ask_pq.astype(float), m.ask_csv)).sum())
        out[f.name] = {"rows": int(len(d)), "rows_checked": n_rows, "rows_equal_bid_ask": n_ok, "files": n_files}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None, help="每名只处理前 n 周（调试）")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", default=None, help="面板输出路径（缺省 data/cc14/backtest/panel.parquet）")
    a = ap.parse_args()
    names = a.names or NAMES
    t_start = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    OUT_DATA.mkdir(parents=True, exist_ok=True)
    first_stamp, last_stamp = {}, {}
    idx_stats = []
    for tk in NAMES:
        si = stamp_index(tk)
        ds = si[si.week_first & si.first_valid_ok]           # 各周首个非空戳（质检前）；ĝ 区间按它定，与质检无关
        first_stamp[tk] = ds.tdate.min() if len(ds) else ASOF
        last_stamp[tk] = ds.tdate.max() if len(ds) else ASOF
        idx_stats.append({"ticker": tk, "tree": rel(TREE[tk]), "n_files": len(si), "n_empty": int(si.is_empty.sum()),
                          "n_trading_dates": int(si[~si.is_empty].tdate.nunique()), "n_weeks_any": int(si.week.nunique()),
                          "n_weeks_with_stamp": len(ds),
                          "n_weeks_first_stamp_empty": int(
                              (ds.stamp.values != si.sort_values(["tdate", "stamp"]).groupby("week").stamp.first()
                               .reindex(ds.week).values).sum()),
                          "first_stamp": ds.tdate.min(), "last_stamp": ds.tdate.max()})
    gh = ghat_table(first_stamp, last_stamp)
    ghat_map = {(r.ticker, r.period): r.ghat for r in gh.itertuples()}
    jobs = [(tk, ghat_map, a.limit) for tk in names]
    results = []
    if a.workers > 1:
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            for res in ex.map(_worker, jobs):
                print(f"{res['ticker']}: {len(res['panel'])} 行，{res['secs']:.0f} 秒", flush=True)
                results.append(res)
    else:
        for j in jobs:
            res = _worker(j)
            print(f"{res['ticker']}: {len(res['panel'])} 行，{res['secs']:.0f} 秒", flush=True)
            results.append(res)
    panel = pd.concat([r["panel"] for r in results if len(r["panel"])], ignore_index=True)
    panel = add_realised(panel)
    stamps = pd.concat([r["stamps"] for r in results], ignore_index=True)
    files = pd.concat([r["files"] for r in results], ignore_index=True)
    stamps["period"] = stamps.t.map(period_of)
    stamps["decision"] = stamps.decision.astype(bool)
    stamps["group"] = stamps.ticker.map(GROUP)
    stamps["role"] = stamps.ticker.map(ROLE)
    panel_path = Path(a.out) if a.out else PANEL
    panel.to_parquet(panel_path, index=False)
    if a.out is None:
        stamps.to_parquet(STAMPS, index=False)
        files.to_csv(OUT_DATA / "input_files.csv", index=False)
        sp = pd.concat([split_events(tk) for tk in NAMES], ignore_index=True)
        es = pd.to_datetime(panel.e_session)
        sp["n_rows_span"] = [int(((panel.ticker == r.ticker) & (panel.t < r.date) & (es >= r.date)).sum())
                             for r in sp.itertuples()]
        sp["n_stamps_span"] = [int(panel[(panel.ticker == r.ticker) & (panel.t < r.date) & (es >= r.date)].t.nunique())
                               for r in sp.itertuples()]
        sp.to_csv(OUT / "split_events.csv", index=False)
        gh.to_csv(OUT / "ghat.csv", index=False)
        stamps[stamps.qc == "parity_fail"][["ticker", "stamp", "t", "week", "week_rank", "S", "S_parity", "parity_dev",
                                            "n_parity_exp", "path"]] \
            .to_csv(OUT / "parity_dropped.csv", index=False)
        dec = stamps[stamps.decision]
        wk_stats = pd.DataFrame({
            "n_decision_stamps": dec.groupby("ticker").size(),
            "n_weeks_fallback": dec[dec.week_rank > 0].groupby("ticker").size(),
            "n_weeks_no_valid_stamp": stamps.groupby(["ticker", "week"]).decision.any().eq(False).groupby("ticker").sum(),
            "n_week_first_parity_fail": stamps[(stamps.week_rank == 0) & (stamps.qc == "parity_fail")].groupby("ticker").size(),
            "first_decision": dec.groupby("ticker").t.min(), "last_decision": dec.groupby("ticker").t.max()})
        for c in ("n_decision_stamps", "n_weeks_fallback", "n_weeks_no_valid_stamp", "n_week_first_parity_fail"):
            wk_stats[c] = wk_stats[c].fillna(0).astype(int)
        qc = stamps.groupby("ticker").agg(
            n_stamps_processed=("stamp", "size"), n_ok=("qc", lambda x: int((x == "ok").sum())),
            n_parity_na=("qc", lambda x: int((x == "parity_na").sum())),
            n_parity_fail=("qc", lambda x: int((x == "parity_fail").sum())),
            n_no_price=("qc", lambda x: int((x == "no_price").sum())),
            n_stamps_with_cand=("n_panel", lambda x: int((x.fillna(0) > 0).sum())),
            n_calls=("n_calls", "sum"), n_dte=("n_dte", "sum"), n_otm=("n_otm", "sum"), n_bid=("n_bid", "sum"),
            n_spread=("n_spread", "sum"), n_unexpired=("n_unexpired", "sum"), n_panel=("n_panel", "sum"),
            parity_dev_median=("parity_dev", "median"),
            parity_dev_absmax_kept=("parity_dev", lambda x: float(x[x.abs() <= PARITY_MAX_DEV].abs().max())
                                    if (x.abs() <= PARITY_MAX_DEV).any() else np.nan))
        qc = pd.DataFrame(idx_stats).set_index("ticker").join(wk_stats).join(qc)
        qc["n_rows_span_split"] = panel.groupby("ticker").span_split.sum().reindex(qc.index).fillna(0).astype(int)
        qc["group"] = qc.index.map(GROUP)
        qc["role"] = qc.index.map(ROLE)
        qc.reset_index().to_csv(OUT / "panel_qc.csv", index=False)
        pd.DataFrame(COLUMNS, columns=["column", "meaning"]).to_csv(OUT / "panel_columns.csv", index=False)
        pq_check = check_parquet_copies()
        inputs = {rel(p): sha256(p) for p in [
            common.CC / "prices_daily.csv", common.CC / "trading_calendar.csv", common.CC / "ticker_meta.csv",
            common.CC / "earnings_dates.csv", common.CC / "dividends.csv", common.CC / "positions.csv",
            common.DATA / "aux" / "dtb3_daily.csv", vol.FORECAST_CACHE, vol.SELECTION,
            common.DATA / "cc14" / "model" / "xi_pool.parquet"]}
        listing = hashlib.sha256("\n".join(f"{r.path} {r.sha256}" for r in files.sort_values("path").itertuples())
                                 .encode()).hexdigest()
        manifest = {
            "script": rel(Path(__file__)), "spec": "research/cc14/MODEL_SPEC.md v0.3 §13.0–§13.1",
            "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "runtime_sec": round(time.time() - t_start, 1),
            "inputs_sha256": inputs,
            "chain_files": {"n": int(len(files)), "listing": "data/cc14/backtest/input_files.csv",
                            "listing_digest_sha256": listing,
                            "per_ticker": files.groupby("ticker").size().to_dict()},
            "parquet_copies_check": pq_check,
            "parameters": {"dte": [DTE_MIN, DTE_MAX], "min_bid": MIN_BID, "max_spread": MAX_SPREAD,
                           "parity_max_dev": PARITY_MAX_DEV, "parity_dte": list(PARITY_DTE),
                           "parity_band": PARITY_BAND, "split_tol": SPLIT_TOL, "sigma_selected": vol.selected_method(),
                           "sigma_alt": "F1", "mu2": {"tickers": MU2_TICKERS, "g": G_MU2, "H": H_MU2},
                           "periods": {k: [str(x.date()), str(y.date())] for k, x, y in PERIODS},
                           "names": {"A层": HOLD_A, "校准样本": HOLD_CAL, "仅列出": LIST_ONLY, "对照组": CTRL}},
            "outputs": {},
            "counts": {"panel_rows": int(len(panel)), "stamps": int(len(stamps)),
                       "rows_span_split": int(panel.span_split.sum()),
                       "rows_realised": int(panel.X.notna().sum()),
                       "decision_stamps": int(stamps.decision.sum()),
                       "decision_stamps_fallback": int((stamps.decision & (stamps.week_rank > 0)).sum())},
        }
        for p in [PANEL, STAMPS, OUT_DATA / "input_files.csv", OUT / "panel_qc.csv", OUT / "parity_dropped.csv",
                  OUT / "split_events.csv", OUT / "ghat.csv", OUT / "panel_columns.csv"]:
            manifest["outputs"][rel(p)] = sha256(p)
        (OUT / "run_manifest_panel.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str),
                                                     encoding="utf-8")
    print(f"面板 {len(panel)} 行，{time.time() - t_start:.0f} 秒 → {rel(panel_path)}")


if __name__ == "__main__":
    main()
