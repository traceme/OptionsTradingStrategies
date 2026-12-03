"""NBIS 上市（2024-10-21 恢复交易）以来的日频估值倍数与分位数。

口径（point-in-time）：每个交易日只用当天已公布的季度数据（生效日 = 业绩新闻稿日期）。
  市值  = 收盘价 × 最近一期季末流通股（A+B，不含库存股）；2026-03-11 之后另加 NVIDIA 预融资认股权证 21,065,936 股
  EV    = 市值 + 债务账面值 − 现金及等价物（不扣股权投资，不加租赁与递延收入）
  EV/Sales TTM  = EV / 最近 4 季收入之和（2025-08-07 起才有 4 个季度的持续经营口径数据）
  EV/Run-rate   = EV / (最近一季收入 × 4)（高增长公司更能反映当期规模；2024-10-31 起）
  P/B           = 市值 / 最近季末股东权益
P/E、EV/EBITDA、P/FCF：历史上 GAAP 净利润与 FCF 多为负、调整后 EBITDA 直到 2025Q4 才转正，分位数无意义，不算。
远期倍数历史：没有点时点一致预期历史，数据不可得。
输入：outputs/fin_quarterly.csv、inputs/yf/hist_NBIS.csv；输出：outputs/multiples_daily.csv、outputs/multiples_percentiles.csv
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nbis_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
START, END = pd.Timestamp("2024-10-21"), pd.Timestamp("2026-09-25")
# 各季末流通股（新闻稿 "total number of shares issued and outstanding"）
SHARES = {"2024Q3": 199_340_118, "2024Q4": 235_753_600, "2025Q1": 238_108_831, "2025Q2": 238_705_092,
          "2025Q3": 251_807_222, "2025Q4": 253_016_971, "2026Q1": 253_898_194, "2026Q2": 271_855_218}
WARRANT_DATE, WARRANT_SHARES = pd.Timestamp("2026-03-11"), 21_065_936


def main() -> None:
    q = pd.read_csv(OUT / "fin_quarterly.csv", parse_dates=["period_end", "filed"]).sort_values("period_end")
    q["shares"] = q["quarter"].map(SHARES)
    q["rev_ttm"] = q["revenue"].rolling(4).sum()
    q["rev_runrate"] = q["revenue"] * 4
    px = pd.read_csv(INP / "yf/hist_NBIS.csv", parse_dates=["date"])[["date", "Close"]]
    px = px[(px["date"] >= START) & (px["date"] <= END)].sort_values("date")
    d = pd.merge_asof(px, q[["filed", "quarter", "shares", "rev_ttm", "rev_runrate", "equity", "cash", "debt_total"]]
                      .sort_values("filed"), left_on="date", right_on="filed", direction="backward")
    d = d.dropna(subset=["quarter"])
    d["shares_econ"] = d["shares"] + np.where(d["date"] >= WARRANT_DATE, WARRANT_SHARES, 0)
    d["mcap_m"] = d["Close"] * d["shares_econ"] / 1e6
    d["ev_m"] = d["mcap_m"] + d["debt_total"].fillna(0) - d["cash"]
    d["ev_sales_ttm"] = d["ev_m"] / d["rev_ttm"]
    d["ev_runrate"] = d["ev_m"] / d["rev_runrate"]
    d["p_s_ttm"] = d["mcap_m"] / d["rev_ttm"]
    d["p_b"] = d["mcap_m"] / d["equity"]
    d.to_csv(OUT / "multiples_daily.csv", index=False, date_format="%Y-%m-%d")
    cur = d.iloc[-1]
    rows = []
    for m in ["ev_sales_ttm", "ev_runrate", "p_s_ttm", "p_b"]:
        s = d[m].dropna()
        rows.append({"metric": m, "n_days": len(s), "start": d.loc[s.index[0], "date"].date(),
                     "p25": s.quantile(0.25), "p50": s.quantile(0.5), "p75": s.quantile(0.75),
                     "min": s.min(), "max": s.max(), "current": cur[m], "current_pct_rank": (s <= cur[m]).mean()})
    p = pd.DataFrame(rows)
    p.to_csv(OUT / "multiples_percentiles.csv", index=False)
    print("as of", cur["date"].date(), "close", round(cur["Close"], 2), "quarter", cur["quarter"],
          "shares", int(cur["shares_econ"]), "mcap", round(cur["mcap_m"]), "ev", round(cur["ev_m"]))
    print(p.round(2).to_string())
    m = d.set_index("date").resample("QE").last()[["Close", "quarter", "ev_sales_ttm", "ev_runrate", "p_b"]]
    print(m.round(1).to_string())


if __name__ == "__main__":
    main()
