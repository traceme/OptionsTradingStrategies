"""NVDA 与可比公司当前估值倍数（2026-09-25 收盘），统一口径自算，不直接用供应商倍数字段。

口径：
  市值      yfinance info.marketCap（美元；TSM 为 ADR 口径）
  EV        市值 + 总债务（剔除融资/经营租赁）− 现金及短期投资（最近一季资产负债表）
  TTM       最近 4 个季度之和：收入、营业利润、折旧摊销、净利润、经营现金流、资本开支
  EBITDA    营业利润 + 折旧摊销（与 NVDA 历史序列同口径）
  FCF       经营现金流 − 资本开支
  远期 EPS  yfinance earnings_estimate 的 0y（FY1）/ +1y（FY2）均值；与 stockanalysis.com 所标 S&P Global 一致
  NTM EPS   w·FY1 + (1−w)·FY2，w = FY1 剩余天数 / 365（FY1 已结束未公布则 w=0）
  PEG       NTM P/E ÷（FY2/FY1 − 1）×100；FY2/FY1 ≤ 0 记缺失
TSM 财报为新台币，用 2026-09-25 的 TWD=X 收盘换算；每股预期为美元/ADR（与 ADR 价格同口径）。

输入：inputs/yf/<TICKER>.json、inputs/yf/hist_TWD_X.csv
输出：outputs/comps.csv
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
ASOF = pd.Timestamp("2026-09-25")
TICKERS = {  # 代码: (组别, FY1 截止日；按公司财年，yfinance 0y 对应的财年)
    "NVDA": ("标的", "2027-01-31"),
    "AMD": ("AI 半导体", "2026-12-26"),
    "AVGO": ("AI 半导体", "2026-11-01"),
    "MRVL": ("AI 半导体", "2027-01-30"),
    "TSM": ("AI 半导体", "2026-12-31"),
    "MU": ("AI 半导体", "2026-09-03"),
    "ARM": ("AI 半导体", "2027-03-31"),
    "GOOGL": ("AI 平台（参考）", "2026-12-31"),
    "MSFT": ("AI 平台（参考）", "2027-06-30"),
}


def frame(obj: dict) -> pd.DataFrame:
    return pd.DataFrame(obj["data"], index=obj["index"], columns=obj["columns"])


def ttm(df: pd.DataFrame, row: str) -> float:
    if row not in df.index:
        return np.nan
    s = df.loc[row].dropna()
    s.index = pd.to_datetime(s.index)
    s = s.sort_index(ascending=False).iloc[:4]
    gaps = (s.index[:-1] - s.index[1:]).days
    if len(s) < 4 or (gaps > 100).any():  # 必须是连续 4 个季度
        return np.nan
    return float(s.sum())


def latest(df: pd.DataFrame, row: str) -> float:
    if row not in df.index:
        return np.nan
    s = df.loc[row].dropna()
    s.index = pd.to_datetime(s.index)
    return float(s.sort_index().iloc[-1]) if len(s) else np.nan


def one(tk: str, grp: str, fy1_end: str, twd: float) -> dict:
    o = json.loads((INP / f"yf/{tk}.json").read_text())
    info = o["info"]
    inc, cf, bs = (frame(o[k]) for k in ("quarterly_income_stmt", "quarterly_cashflow", "quarterly_balance_sheet"))
    fx = twd if info.get("financialCurrency") == "TWD" else 1.0
    price, mcap = info["currentPrice"], info["marketCap"]
    debt = latest(bs, "Total Debt") - np.nan_to_num(latest(bs, "Capital Lease Obligations"))
    cash = latest(bs, "Cash Cash Equivalents And Short Term Investments")
    rev, opi = ttm(inc, "Total Revenue"), ttm(inc, "Operating Income")
    da = ttm(cf, "Depreciation And Amortization")
    ni = ttm(inc, "Net Income Common Stockholders")
    ocf, capex = ttm(cf, "Operating Cash Flow"), ttm(cf, "Capital Expenditure")
    eq = latest(bs, "Stockholders Equity")
    rev, opi, da, ni, ocf, capex, eq, debt, cash = (x / fx for x in (rev, opi, da, ni, ocf, capex, eq, debt, cash))
    ev = mcap + debt - cash
    ee, re_ = frame(o["earnings_estimate"]), frame(o["revenue_estimate"])
    eps1, eps2, eps0 = ee.loc["0y", "avg"], ee.loc["+1y", "avg"], ee.loc["0y", "yearAgoEps"]
    w = float(np.clip((pd.Timestamp(fy1_end) - ASOF).days / 365, 0, 1))
    eps_ntm = w * eps1 + (1 - w) * eps2
    g_eps = eps2 / eps1 - 1 if eps1 > 0 else np.nan
    pe_ntm = price / eps_ntm if eps_ntm > 0 else np.nan
    rev1, rev2 = re_.loc["0y", "avg"] / fx, re_.loc["+1y", "avg"] / fx
    rev_ntm = w * rev1 + (1 - w) * rev2
    pos = lambda x: x if x > 0 else np.nan
    return {
        "ticker": tk, "group": grp, "price": price, "mcap_bn": mcap / 1e9, "ev_bn": ev / 1e9,
        "pe_ttm": mcap / pos(ni), "pe_fy1": price / pos(eps1), "pe_fy2": price / pos(eps2), "pe_ntm": pe_ntm,
        "w_fy1": w, "eps_fy1": eps1, "eps_fy2": eps2, "eps_growth_fy2": g_eps,
        "eps_cagr_fy0_fy2": (eps2 / eps0) ** 0.5 - 1 if eps0 > 0 and eps2 > 0 else np.nan,
        "peg_ntm": pe_ntm / (g_eps * 100) if g_eps and g_eps > 0 else np.nan,
        "ev_ebitda_ttm": ev / pos(opi + da), "ev_sales_ttm": ev / rev, "ev_sales_ntm": ev / rev_ntm,
        "p_fcf_ttm": mcap / pos(ocf + capex), "p_b": mcap / pos(eq),
        "rev_growth_fy1": re_.loc["0y", "growth"], "rev_growth_fy2": re_.loc["+1y", "growth"],
        "op_margin_ttm": opi / rev, "fcf_margin_ttm": (ocf + capex) / rev,
        "roe_ttm_approx": ni / eq, "n_analysts_eps_fy2": ee.loc["+1y", "numberOfAnalysts"],
        "fin_currency": info.get("financialCurrency"), "fx_used": fx,
    }


def main() -> None:
    fxdf = pd.read_csv(INP / "yf/hist_TWD_X.csv", parse_dates=["date"]).set_index("date")
    twd = float(fxdf.loc[:ASOF, "Close"].iloc[-1])
    rows = [one(tk, g, fy1, twd) for tk, (g, fy1) in TICKERS.items()]
    df = pd.DataFrame(rows)
    semis = df[df["group"] == "AI 半导体"]
    med = semis.select_dtypes("number").median()
    med_row = {"ticker": "AI 半导体中位数", "group": "汇总", **med.to_dict()}
    df = pd.concat([df, pd.DataFrame([med_row])], ignore_index=True)
    df.to_csv(OUT / "comps.csv", index=False)
    print("TWD per USD", twd)
    cols = ["ticker", "price", "mcap_bn", "pe_ttm", "pe_fy1", "pe_fy2", "pe_ntm", "eps_growth_fy2", "peg_ntm",
            "ev_ebitda_ttm", "ev_sales_ttm", "ev_sales_ntm", "p_fcf_ttm", "p_b", "rev_growth_fy1", "rev_growth_fy2",
            "op_margin_ttm", "roe_ttm_approx"]
    print(df[cols].round(2).to_string())


if __name__ == "__main__":
    main()
