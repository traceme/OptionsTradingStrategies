"""NVDA 过去 10 年（2016-09-26 至 2026-09-25）日频估值倍数与分位数。

口径（point-in-time，不用事后数据）：
  市值     = 当日收盘价（yfinance Close，只做拆股调整）× 当日已公开的最新 10-Q/10-K 封面流通股数（拆股调整到今天口径）
  EV       = 市值 + 总债务（含一年内到期，账面值）− 现金及等价物 − 有价债券（不扣股权投资、不加租赁）
  TTM 流量 = 当日已公开的最近 4 个财季之和；资产负债表取最近一季末；数据自该季 10-Q/10-K 申报日起生效
  P/E      = 市值 / TTM GAAP 净利润（≤0 记缺失）
  EV/EBITDA= EV / TTM（GAAP 营业利润 + 折旧摊销）
  EV/Sales = EV / TTM 收入
  P/FCF    = 市值 / TTM（经营现金流 − 购置物业设备与无形资产）（≤0 记缺失）
  P/B      = 市值 / 最近季末股东权益
远期 P/E、PEG 的历史序列需要点时点一致预期（Bloomberg BEst / FactSet / I/B/E/S 历史快照），免费源没有，本脚本不算。

输入：outputs/fin_quarterly.csv、outputs/cover_shares.csv（build_fundamentals.py 产出）、inputs/yf/hist_NVDA.csv
输出：outputs/multiples_daily.csv、outputs/multiples_percentiles.csv
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
START, END = pd.Timestamp("2016-09-26"), pd.Timestamp("2026-09-25")
MULTS = ["pe_ttm", "ev_ebitda_ttm", "ev_sales_ttm", "p_fcf_ttm", "p_b", "p_s_ttm"]


def ttm_table() -> pd.DataFrame:
    q = pd.read_csv(OUT / "fin_quarterly.csv", parse_dates=["period_end", "filed"]).sort_values("period_end")
    for c in ["revenue", "net_income", "op_income", "da", "ocf", "capex"]:
        q[f"{c}_ttm"] = q[c].rolling(4).sum()
    q["ebitda_ttm"] = q["op_income_ttm"] + q["da_ttm"]
    q["fcf_ttm"] = q["ocf_ttm"] - q["capex_ttm"]
    q["net_cash_items"] = q["cash"] + q["mkt_debt_sec"].fillna(0) - q["total_debt"]
    keep = ["label", "period_end", "filed", "revenue_ttm", "net_income_ttm", "ebitda_ttm", "fcf_ttm",
            "equity", "net_cash_items", "cash", "mkt_debt_sec", "total_debt"]
    return q[keep].dropna(subset=["revenue_ttm"])


def daily() -> pd.DataFrame:
    px = pd.read_csv(INP / "yf/hist_NVDA.csv", parse_dates=["date"])[["date", "Close"]]
    px = px[(px["date"] >= START - pd.Timedelta(days=400)) & (px["date"] <= END)].sort_values("date")
    t = ttm_table().sort_values("filed")
    cs = pd.read_csv(OUT / "cover_shares.csv", parse_dates=["end", "filed"]).sort_values("filed")
    d = pd.merge_asof(px, t, left_on="date", right_on="filed", direction="backward")
    d = pd.merge_asof(d, cs[["filed", "end", "shares_adj"]].rename(columns={"filed": "shares_filed",
                                                                           "end": "shares_asof"}),
                      left_on="date", right_on="shares_filed", direction="backward")
    d["mcap"] = d["Close"] * d["shares_adj"]
    d["ev"] = d["mcap"] - d["net_cash_items"]
    pos = lambda s: s.where(s > 0)
    d["pe_ttm"] = d["mcap"] / pos(d["net_income_ttm"])
    d["ev_ebitda_ttm"] = d["ev"] / pos(d["ebitda_ttm"])
    d["ev_sales_ttm"] = d["ev"] / d["revenue_ttm"]
    d["p_fcf_ttm"] = d["mcap"] / pos(d["fcf_ttm"])
    d["p_b"] = d["mcap"] / d["equity"]
    d["p_s_ttm"] = d["mcap"] / d["revenue_ttm"]
    return d[(d["date"] >= START) & (d["date"] <= END)].reset_index(drop=True)


def pct_table(d: pd.DataFrame) -> pd.DataFrame:
    cur = d.iloc[-1]
    rows = []
    for win, start in [("10y", START), ("5y", END - pd.DateOffset(years=5)), ("3y", END - pd.DateOffset(years=3))]:
        w = d[d["date"] >= start]
        for m in MULTS:
            s = w[m].dropna()
            rows.append({
                "window": win, "metric": m, "n_days": len(s), "start": s.index.min() if False else w["date"].min().date(),
                "p25": s.quantile(0.25), "p50": s.quantile(0.50), "p75": s.quantile(0.75),
                "min": s.min(), "max": s.max(), "mean": s.mean(),
                "current": cur[m], "current_pct_rank": (s <= cur[m]).mean() if pd.notna(cur[m]) else np.nan,
            })
    return pd.DataFrame(rows)


def main() -> None:
    d = daily()
    d.to_csv(OUT / "multiples_daily.csv", index=False, date_format="%Y-%m-%d")
    p = pct_table(d)
    p.to_csv(OUT / "multiples_percentiles.csv", index=False)
    cur = d.iloc[-1]
    print("as of", cur["date"].date(), "close", cur["Close"], "shares", cur["shares_adj"], "(asof", cur["shares_asof"].date(),
          ") fundamentals", cur["label"], "filed", cur["filed"].date())
    print("mcap %.1fB ev %.1fB" % (cur["mcap"] / 1e9, cur["ev"] / 1e9))
    print(p.round(3).to_string())
    # 年末快照，便于核对
    ye = d.groupby(d["date"].dt.year).tail(1)[["date", "Close", "label"] + MULTS]
    print(ye.round(2).to_string())


if __name__ == "__main__":
    main()
