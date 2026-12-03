"""报告第 2 节用的季度（最近 8 季）与年度（FY2022–FY2026 + TTM）财务指标表。

输入：outputs/fin_quarterly.csv、outputs/fin_nongaap.csv（build_fundamentals.py），inputs/sec/q*_pr.txt（股权投资收益）
输出：outputs/table_quarterly.csv、outputs/table_annual.csv
口径：
  毛利率/营业利润率/净利润   GAAP
  非 GAAP EPS               新闻稿当季值；FY27 起含 SBC，之前不含。有新口径重述值的季度另列
  FCF                        公司口径 = 经营现金流 − 购置物业设备与无形资产 − 其本金支付（新闻稿）；年度 = 四季相加
  资本开支                   购置物业设备与无形资产（现金流量表）
  ROE（季度行）              TTM 净利润 / 5 个季末股东权益均值；年度行 = 当年净利润 / 年初年末均值
  ROE（剔除股权投资收益）    净利润 − 股权投资净收益×(1−16%)；16% 近似 FY27 非 GAAP 税率，只作量级参考
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
PR = {"Q3 FY25": "q3fy25", "Q4 FY25": "q4fy25", "Q1 FY26": "q1fy26", "Q2 FY26": "q2fy26",
      "Q3 FY26": "q3fy26", "Q4 FY26": "q4fy26", "Q1 FY27": "q1fy27", "Q2 FY27": "q2fy27"}
# Q4 FY25 的新闻稿现金流表没有单列季度股权收益行；取 Q1 FY26 新闻稿对账表第 2 列（Q4 FY25）
EQ_GAIN_OVERRIDE_COL = {"Q4 FY25": ("q1fy26", r"^\(Gains\) losses from non-marketable", 1)}


def first_nums(line: str) -> list[float]:
    vals = []
    for cell in line.split("|")[1:]:
        c = cell.strip().replace(",", "").replace("$", "").strip()
        m = re.fullmatch(r"\(?\s*(-?\d+(?:\.\d+)?)\s*\)?", c)
        if m:
            v = float(m.group(1))
            vals.append(-v if c.startswith("(") else v)
    return vals


def equity_gain(label: str) -> tuple[float, str]:
    """股权投资净收益（百万美元，收益为正）。取现金流量表调整行（收益在该行为负数）。"""
    if label in EQ_GAIN_OVERRIDE_COL:
        src, pat, col = EQ_GAIN_OVERRIDE_COL[label]
    else:
        src, pat, col = PR[label], r"^\(?Gains\)?.*(equity securities|publicly-held).*net \|", 0
    lines = (INP / f"sec/{src}_pr.txt").read_text().splitlines()
    for i, ln in enumerate(lines, 1):
        if re.match(pat, ln.strip()):
            return -first_nums(ln)[col], f"{src}_pr.txt:{i}"
    return np.nan, ""


def main() -> None:
    q = pd.read_csv(OUT / "fin_quarterly.csv", parse_dates=["period_end", "filed"]).set_index("label")
    ng = pd.read_csv(OUT / "fin_nongaap.csv")
    cur = ng[~ng["recast"]].set_index("label")
    rec = ng[ng["recast"]].set_index("label")
    q["equity_avg5"] = q["equity"].rolling(5).mean()
    q["ni_ttm"] = q["net_income"].rolling(4).sum()
    q["rev_yoy"] = q["revenue"] / q["revenue"].shift(4) - 1
    rows = []
    for lab in PR:
        r = q.loc[lab]
        g, gsrc = equity_gain(lab)
        n_cur = cur.loc[lab]
        rows.append({
            "label": lab, "period_end": r["period_end"].date(), "filed": r["filed"].date(),
            "revenue_m": r["revenue"] / 1e6, "rev_yoy": r["rev_yoy"],
            "rev_qoq": r["revenue"] / q["revenue"].shift(1).loc[lab] - 1,
            "gross_margin": r["gross_profit"] / r["revenue"], "op_margin": r["op_income"] / r["revenue"],
            "net_income_m": r["net_income"] / 1e6, "net_margin": r["net_income"] / r["revenue"],
            "eps_gaap_diluted": r["net_income"] / r["diluted_shares"] if pd.notna(r["diluted_shares"])
            else r["net_income"] / (n_cur["diluted_shares_m"] * 1e6),
            "nongaap_eps_as_reported": n_cur["nongaap_eps"], "nongaap_basis": n_cur["basis"],
            "nongaap_eps_new_basis": (n_cur["nongaap_eps"] if lab.endswith("FY27")
                                      else (rec.loc[lab, "nongaap_eps"] if lab in rec.index else np.nan)),
            "equity_gain_m": g, "equity_gain_src": gsrc, "sbc_m": r["sbc"] / 1e6,
            "ocf_m": r["ocf"] / 1e6, "capex_m": r["capex"] / 1e6, "fcf_company_m": n_cur["fcf_company"],
            "fcf_margin": n_cur["fcf_company"] * 1e6 / r["revenue"],
            "roe_ttm": r["ni_ttm"] / r["equity_avg5"],
            "equity_m": r["equity"] / 1e6, "cash_debtsec_m": (r["cash"] + r["mkt_debt_sec"]) / 1e6,
            "debt_m": r["total_debt"] / 1e6, "inventory_m": r["inventory"] / 1e6,
            "receivables_m": r["receivables"] / 1e6, "diluted_shares_m": n_cur["diluted_shares_m"],
        })
    tq = pd.DataFrame(rows)
    # TTM 剔除股权收益的 ROE（量级参考）
    tq["ni_ex_gain_m"] = tq["net_income_m"] - tq["equity_gain_m"] * (1 - 0.16)
    tq["roe_ttm_ex_gain"] = (tq["ni_ex_gain_m"].rolling(4).sum() * 1e6
                             / q.loc[list(PR), "equity_avg5"].values)
    tq.to_csv(OUT / "table_quarterly.csv", index=False)

    # 年度：FY2022–FY2026（财年按 NVDA 标签 FYxx），另加 TTM（Q3 FY26–Q2 FY27）
    q["fy_label"] = q.index.str[-4:]
    ann = []
    for fy in ["FY22", "FY23", "FY24", "FY25", "FY26"]:
        s = q[q["fy_label"] == fy]
        prev_end = q[q["fy_label"] == f"FY{int(fy[2:]) - 1:02d}"]["equity"].iloc[-1]
        ann.append({"period": f"FY20{fy[2:]}", "period_end": s["period_end"].iloc[-1].date(),
                    "revenue_m": s["revenue"].sum() / 1e6, "gross_margin": s["gross_profit"].sum() / s["revenue"].sum(),
                    "op_margin": s["op_income"].sum() / s["revenue"].sum(), "net_income_m": s["net_income"].sum() / 1e6,
                    "ocf_m": s["ocf"].sum() / 1e6, "capex_m": s["capex"].sum() / 1e6,
                    "fcf_simple_m": (s["ocf"] - s["capex"]).sum() / 1e6, "sbc_m": s["sbc"].sum() / 1e6,
                    "roe": s["net_income"].sum() / ((prev_end + s["equity"].iloc[-1]) / 2),
                    "equity_end_m": s["equity"].iloc[-1] / 1e6})
    t = q.loc[["Q3 FY26", "Q4 FY26", "Q1 FY27", "Q2 FY27"]]
    ann.append({"period": "TTM（Q3 FY26–Q2 FY27）", "period_end": t["period_end"].iloc[-1].date(),
                "revenue_m": t["revenue"].sum() / 1e6, "gross_margin": t["gross_profit"].sum() / t["revenue"].sum(),
                "op_margin": t["op_income"].sum() / t["revenue"].sum(), "net_income_m": t["net_income"].sum() / 1e6,
                "ocf_m": t["ocf"].sum() / 1e6, "capex_m": t["capex"].sum() / 1e6,
                "fcf_simple_m": (t["ocf"] - t["capex"]).sum() / 1e6, "sbc_m": t["sbc"].sum() / 1e6,
                "roe": t["net_income"].sum() / q.loc["Q2 FY27", "equity_avg5"],
                "equity_end_m": t["equity"].iloc[-1] / 1e6})
    ta = pd.DataFrame(ann)
    ta["rev_growth"] = ta["revenue_m"] / ta["revenue_m"].shift(1) - 1
    ta.loc[ta["period"].str.startswith("TTM"), "rev_growth"] = (
        ta["revenue_m"].iloc[-1] / (q.loc[["Q3 FY25", "Q4 FY25", "Q1 FY26", "Q2 FY26"], "revenue"].sum() / 1e6) - 1)
    ta.to_csv(OUT / "table_annual.csv", index=False)
    pd.set_option("display.width", 250)
    print(tq.drop(columns=["equity_gain_src", "nongaap_basis"]).round(3).to_string())
    print(ta.round(3).to_string())


if __name__ == "__main__":
    main()
