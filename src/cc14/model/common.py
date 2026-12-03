"""cc14 共用加载器与口径（各代理共用，规格见 research/cc14/MODEL_SPEC.md）。

这里固定文件格式与几条基础口径，避免并行编写的脚本各自实现、互相不一致：
  - 价格、交易日历、代码元数据、财报日、股息、持仓的读取；
  - §5 的两日财报窗（d, d+1）与扩散样本剔除日；
  - 无风险利率（^IRX → 连续复利）、周 β、(t, e] 内交易日数、期权链路径。

文件格式（数据代理必须按此生成）
  data/cc14/prices_daily.csv     date,ticker,open,high,low,close,close_raw,adj_close,volume
                                  close = 拆股调整、未含股息；close_raw = 当日实际成交口径；adj_close = 含股息总回报调整；
                                  open/high/low 与 close 同口径。
  data/cc14/trading_calendar.csv date,is_session,early_close,note        （2016-01-01..2027-12-31，每个日历日一行）
  data/cc14/ticker_meta.csv      ticker,first_valid_date,exchange,currency,note
  data/cc14/earnings_dates.csv   ticker,date,timing,source,confirmed,status   （timing ∈ BMO/AMC/UNK；status ∈ reported/scheduled/estimated）
  data/cc14/dividends.csv        ticker,ex_date,pay_date,amount,currency,status,source   （status ∈ paid/declared/estimated）
  data/cc14/positions.csv        ticker,issuer_13f,shares_13f,value_13f_usd,S_asof,value_asof_usd,bp_13f_total,contracts_20pct,contracts_30pct,tier_prelim
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
CC = DATA / "cc14"
RESEARCH = ROOT / "research" / "cc14"

ASOF = pd.Timestamp("2026-09-25")
FUND_13F_TOTAL = 1_630_355_272.0          # 13F 申报总市值（2026-06-30），data/himension_13f_2026Q2_full.csv 的 value 合计
TICKERS14 = ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL", "MU", "HBM", "INTC", "NBIS", "LITE", "CBRS"]
PEERS = ["NVDA", "GOOGL", "TSM", "CRWV", "AMD", "QCOM", "TXN", "AVGO", "AMAT", "LRCX", "KLAC", "ADI", "MCHP", "ON", "NXPI"]
POOL = TICKERS14 + PEERS
USER_OVERVALUED = ["INTC", "NBIS", "LITE", "CBRS"]   # 用户估值结论（2026-09-28）
USER_FAIR = ["MU", "HBM"]
EXTRA_EXCLUDED = {"WDC": [pd.Timestamp("2025-02-24")]}   # SanDisk 分拆日，不作扩散样本
FEE = 0.01
ERP = 0.05
BETA_CLIP = (0.8, 2.0)
BETA_WEEKS, BETA_MIN_WEEKS = 104, 52

CHAIN_PATHS = {t: CC / "chains" / "2026-09-25" / f"{t}.parquet" for t in ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL"]}
CHAIN_PATHS.update({t: DATA / "options" / "chains" / f"{t}_2026-09-27.parquet" for t in ["MU", "INTC", "NBIS", "LITE", "CBRS"]})
CHAIN_PATHS["HBM"] = DATA / "forward" / "2026-09-25" / "cboe" / "chains" / "HBM.parquet"


# ------------------------------------------------------------------ 价格与日历
@lru_cache(maxsize=None)
def _prices_long() -> pd.DataFrame:
    df = pd.read_csv(CC / "prices_daily.csv", parse_dates=["date"])
    return df.sort_values(["ticker", "date"]).reset_index(drop=True)


@lru_cache(maxsize=None)
def load_meta() -> pd.DataFrame:
    m = pd.read_csv(CC / "ticker_meta.csv", parse_dates=["first_valid_date"])
    return m.set_index("ticker")


def first_valid(ticker: str) -> pd.Timestamp:
    m = load_meta()
    return m.loc[ticker, "first_valid_date"] if ticker in m.index else pd.Timestamp("1900-01-01")


def load_prices(field: str = "adj_close", tickers=None) -> pd.DataFrame:
    """宽表（index = date）。每只代码 first_valid_date 之前的值置为 NaN（例：NBIS 复牌前的 Yandex 历史）。"""
    df = _prices_long()
    if tickers is not None:
        df = df[df.ticker.isin(list(tickers))]
    w = df.pivot(index="date", columns="ticker", values=field).sort_index()
    for t in w.columns:
        w.loc[w.index < first_valid(t), t] = np.nan
    return w


@lru_cache(maxsize=None)
def sessions() -> pd.DatetimeIndex:
    c = pd.read_csv(CC / "trading_calendar.csv", parse_dates=["date"])
    return pd.DatetimeIndex(c.loc[c.is_session == 1, "date"]).sort_values()


@lru_cache(maxsize=None)
def early_closes() -> pd.DatetimeIndex:
    c = pd.read_csv(CC / "trading_calendar.csv", parse_dates=["date"])
    return pd.DatetimeIndex(c.loc[(c.is_session == 1) & (c.early_close == 1), "date"])


def next_session(d) -> pd.Timestamp:
    """d 当日若为交易日返回 d，否则返回其后第一个交易日。"""
    s = sessions()
    i = s.searchsorted(pd.Timestamp(d), side="left")
    return s[i]


def sessions_between(t, e) -> int:
    """(t, e] 内的交易时段数 N。"""
    s = sessions()
    return int(s.searchsorted(pd.Timestamp(e), side="right") - s.searchsorted(pd.Timestamp(t), side="right"))


# ------------------------------------------------------------------ 财报（§5 两日窗）
@lru_cache(maxsize=None)
def load_earnings() -> pd.DataFrame:
    e = pd.read_csv(CC / "earnings_dates.csv", parse_dates=["date"])
    e["confirmed"] = e["confirmed"].astype(str).str.lower().isin(["true", "1"])
    return e.sort_values(["ticker", "date"]).reset_index(drop=True)


def event_windows(ticker: str) -> pd.DataFrame:
    """每次财报的 (d, d1, d_prev)：d = 公布日（非交易日取其后第一个交易日），d1 = d 的下一交易日，
    d_prev = d 的前一交易日。J = ln(C_{d1} / C_{d_prev})（§5）。含未来日期（status ≠ reported）。"""
    s = sessions()
    ev = load_earnings()
    ev = ev[ev.ticker == ticker]
    rows = []
    for _, r in ev.iterrows():
        i = s.searchsorted(r.date, side="left")
        if i <= 0 or i + 1 >= len(s):
            continue
        rows.append({"ticker": ticker, "announce": r.date, "d_prev": s[i - 1], "d": s[i], "d1": s[i + 1],
                     "timing": r.timing, "confirmed": bool(r.confirmed), "status": r.status})
    return pd.DataFrame(rows, columns=["ticker", "announce", "d_prev", "d", "d1", "timing", "confirmed", "status"])


def excluded_days(ticker: str) -> pd.DatetimeIndex:
    """扩散样本剔除日：全部 d、d1（§5），另加 EXTRA_EXCLUDED（WDC 分拆日）。"""
    w = event_windows(ticker)
    days = list(w.d) + list(w.d1) + EXTRA_EXCLUDED.get(ticker, [])
    return pd.DatetimeIndex(sorted(set(days)))


def diffusion_returns(ticker: str, field: str = "adj_close") -> pd.Series:
    """日对数收益，剔除 excluded_days；first_valid_date 之前不计。"""
    p = load_prices(field, [ticker])[ticker].dropna()
    r = np.log(p).diff().dropna()
    return r[~r.index.isin(excluded_days(ticker))]


# ------------------------------------------------------------------ 利率、β、股息、持仓、链
def tbill_cont_rate(discount_pct: float, days: int = 91) -> float:
    """13 周国库券贴现率（%）→ 连续复利年化（act/365）。与 select_calls.tbill_cont_rate 相同。"""
    price = 1.0 - discount_pct / 100.0 * days / 360.0
    return -math.log(price) * 365.0 / days


@lru_cache(maxsize=None)
def _dtb3() -> pd.Series:
    d = pd.read_csv(DATA / "aux" / "dtb3_daily.csv", parse_dates=["date"]).set_index("date")["rate_pct"]
    return d.sort_index()


def rate(t) -> float:
    """t 日（含）之前最近一个 ^IRX 贴现率的连续复利。"""
    s = _dtb3()
    s = s[s.index <= pd.Timestamp(t)]
    return tbill_cont_rate(float(s.iloc[-1]))


def weekly_beta(ticker: str, t=ASOF, weeks: int = BETA_WEEKS) -> dict:
    """周五收盘（W-FRI）对数收益对 SPY 的 OLS 斜率，最近 weeks 周，只用 t 及以前数据（与 select_calls.weekly_beta 同法）。"""
    p = load_prices("adj_close", [ticker, "SPY"])
    df = p[p.index <= pd.Timestamp(t)].dropna()
    w = df.resample("W-FRI").last().dropna()
    r = np.log(w).diff().dropna().tail(weeks)
    if len(r) < 3:
        return {"beta_raw": float("nan"), "n_weeks": int(len(r))}
    b = float(np.cov(r[ticker], r["SPY"], ddof=1)[0, 1] / r["SPY"].var(ddof=1))
    return {"beta_raw": b, "n_weeks": int(len(r))}


@lru_cache(maxsize=None)
def load_dividends() -> pd.DataFrame:
    return pd.read_csv(CC / "dividends.csv", parse_dates=["ex_date", "pay_date"])


def dividends_between(ticker: str, t, e) -> pd.DataFrame:
    d = load_dividends()
    return d[(d.ticker == ticker) & (d.ex_date > pd.Timestamp(t)) & (d.ex_date <= pd.Timestamp(e))]


@lru_cache(maxsize=None)
def load_positions() -> pd.DataFrame:
    return pd.read_csv(CC / "positions.csv").set_index("ticker")


def load_chain(ticker: str) -> pd.DataFrame:
    c = pd.read_parquet(CHAIN_PATHS[ticker])
    c["expiry"] = pd.to_datetime(c["expiry"])
    return c
