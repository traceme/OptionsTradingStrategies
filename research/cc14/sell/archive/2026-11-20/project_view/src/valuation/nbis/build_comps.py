"""NBIS 与可比公司当前倍数（2026-09-25 收盘），统一口径自算。

口径：
  市值     同业用 yfinance marketCap；NBIS 用经济基本股数（capital.basic_shares：6/30 流通 + NVIDIA 预融资认股权证
           + 8 月置换股 + 未归属 Eigen 股）× 收盘价
  EV       市值 + 总债务（剔除租赁；最近一季）− 现金及短期投资；NBIS 债务为 6/30 账面值扣除 8 月置换的可转债
           （新发 57.5 亿可转债与 7.75 亿有担保借款同时增加现金与债务，净额近似为零，未计入）
  EV（完全稀释，仅 NBIS）价内可转债按已转换：加股、减对应账面债务（capital.diluted）
  TTM      最近 4 个季度；EBITDA = 营业利润 + 折旧摊销（GAAP，含 SBC）
  远期     yfinance revenue_estimate 0y/+1y（S&P Global）；NTM = w·FY1 + (1−w)·FY2，w = FY1 剩余天数/365
  增长调整 EV/NTM 收入 ÷ NTM 收入增速（%）；NTM 增速 = NTM 收入 / TTM 收入 − 1
输出：outputs/comps.csv
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import capital as cap

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nbis_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
ASOF = pd.Timestamp("2026-09-25")
TICKERS = {  # 代码: (组别, FY1 截止日)
    "NBIS": ("标的", "2026-12-31"),
    "CRWV": ("Neocloud", "2026-12-31"), "IREN": ("Neocloud", "2027-06-30"), "APLD": ("Neocloud", "2027-05-31"),
    "WULF": ("Neocloud", "2026-12-31"), "CIFR": ("Neocloud", "2026-12-31"),
    "ORCL": ("云计算（参考）", "2027-05-31"), "DOCN": ("云计算（参考）", "2026-12-31"),
    "MSFT": ("云计算（参考）", "2027-06-30"), "AMZN": ("云计算（参考）", "2026-12-31"), "GOOGL": ("云计算（参考）", "2026-12-31"),
}


def frame(o: dict) -> pd.DataFrame:
    return pd.DataFrame(o["data"], index=o["index"], columns=o["columns"])


def ttm(df: pd.DataFrame, row: str) -> float:
    if row not in df.index:
        return np.nan
    s = df.loc[row].dropna()
    s.index = pd.to_datetime(s.index)
    s = s.sort_index(ascending=False).iloc[:4]
    if len(s) < 4 or ((s.index[:-1] - s.index[1:]).days > 100).any():
        return np.nan
    return float(s.sum())


def latest(df: pd.DataFrame, row: str) -> float:
    if row not in df.index:
        return np.nan
    s = df.loc[row].dropna()
    s.index = pd.to_datetime(s.index)
    return float(s.sort_index().iloc[-1]) if len(s) else np.nan


def one(tk: str, grp: str, fy1_end: str) -> dict:
    o = json.loads((INP / f"yf/{tk}.json").read_text())
    info = o["info"]
    inc, cf, bs = (frame(o[k]) for k in ("quarterly_income_stmt", "quarterly_cashflow", "quarterly_balance_sheet"))
    price = info["currentPrice"]
    rev, opi = ttm(inc, "Total Revenue"), ttm(inc, "Operating Income")
    da = ttm(cf, "Depreciation And Amortization")
    ocf, capex = ttm(cf, "Operating Cash Flow"), ttm(cf, "Capital Expenditure")
    eq = latest(bs, "Stockholders Equity")
    if tk == "NBIS":
        q = pd.read_csv(OUT / "fin_quarterly.csv")
        t = q.tail(4)
        rev, opi, da = t["revenue"].sum() * 1e6, t["op_income"].sum() * 1e6, t["da"].sum() * 1e6
        ocf, capex = t["ocf_cont"].sum() * 1e6, t["capex"].sum() * 1e6
        eq = q.iloc[-1]["equity"] * 1e6
        shares = cap.basic_shares()
        mcap = price * shares
        exch_carry = (504.1 + 498.4) * 400 / 500 * 1e6
        debt = cap.DEBT_CARRYING_0630 * 1e6 - exch_carry
        cash = cap.CASH_0630 * 1e6
    else:
        mcap = info["marketCap"]
        debt = latest(bs, "Total Debt") - np.nan_to_num(latest(bs, "Capital Lease Obligations"))
        cash = latest(bs, "Cash Cash Equivalents And Short Term Investments")
        shares = mcap / price
    ev = mcap + debt - cash
    re_, ee = frame(o["revenue_estimate"]), frame(o["earnings_estimate"])
    r1, r2 = re_.loc["0y", "avg"], re_.loc["+1y", "avg"]
    w = float(np.clip((pd.Timestamp(fy1_end) - ASOF).days / 365, 0, 1))
    r_ntm = w * r1 + (1 - w) * r2
    g_ntm = r_ntm / rev - 1
    pos = lambda x: x if x > 0 else np.nan
    out = {
        "ticker": tk, "group": grp, "price": price, "shares_m": shares / 1e6, "mcap_bn": mcap / 1e9, "ev_bn": ev / 1e9,
        "net_debt_bn": (debt - cash) / 1e9, "rev_ttm_bn": rev / 1e9, "rev_fy1_bn": r1 / 1e9, "rev_fy2_bn": r2 / 1e9,
        "w_fy1": w, "rev_ntm_bn": r_ntm / 1e9,
        "ev_sales_ttm": ev / rev, "ev_sales_fy1": ev / r1, "ev_sales_fy2": ev / r2, "ev_sales_ntm": ev / r_ntm,
        "rev_growth_fy1": re_.loc["0y", "growth"], "rev_growth_fy2": re_.loc["+1y", "growth"], "rev_growth_ntm": g_ntm,
        "growth_adj_ev_sales": (ev / r_ntm) / (g_ntm * 100) if g_ntm > 0 else np.nan,
        "ev_ebitda_ttm": ev / pos(opi + da), "ebitda_margin_ttm": (opi + da) / rev, "op_margin_ttm": opi / rev,
        "fcf_margin_ttm": (ocf + capex) / rev, "capex_to_rev_ttm": -capex / rev, "p_b": mcap / pos(eq),
        "pe_fy2": price / pos(ee.loc["+1y", "avg"]), "n_rev_fy2": re_.loc["+1y", "numberOfAnalysts"],
    }
    if tk == "NBIS":
        d = cap.diluted(price)
        mcap_fd = price * d["shares"]
        ev_fd = mcap_fd + (d["convertible_debt_m"] + d["other_debt_m"]) * 1e6 - (cap.CASH_0630 + cap.NEW_FIN_NET_M) * 1e6
        out.update({"shares_fd_m": d["shares"] / 1e6, "mcap_fd_bn": mcap_fd / 1e9, "ev_fd_bn": ev_fd / 1e9,
                    "ev_fd_sales_ntm": ev_fd / r_ntm, "ev_fd_sales_fy2": ev_fd / r2, "itm_notes": "; ".join(d["itm_notes"])})
    return out


def main() -> None:
    df = pd.DataFrame([one(tk, g, fy1) for tk, (g, fy1) in TICKERS.items()])
    neo = df[df["group"] == "Neocloud"].select_dtypes("number").median()
    df = pd.concat([df, pd.DataFrame([{"ticker": "Neocloud 中位数", "group": "汇总", **neo.to_dict()}])], ignore_index=True)
    df.to_csv(OUT / "comps.csv", index=False)
    pd.set_option("display.width", 260)
    cols = ["ticker", "mcap_bn", "ev_bn", "rev_ttm_bn", "rev_fy1_bn", "rev_fy2_bn", "ev_sales_ttm", "ev_sales_fy1",
            "ev_sales_fy2", "ev_sales_ntm", "rev_growth_ntm", "growth_adj_ev_sales", "ev_ebitda_ttm", "ebitda_margin_ttm",
            "fcf_margin_ttm", "capex_to_rev_ttm", "p_b", "pe_fy2"]
    print(df[cols].round(2).to_string())
    print(df.loc[df["ticker"] == "NBIS", ["shares_m", "shares_fd_m", "mcap_fd_bn", "ev_fd_bn", "ev_fd_sales_ntm",
                                          "ev_fd_sales_fy2", "itm_notes"]].to_string())


if __name__ == "__main__":
    main()
