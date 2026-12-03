"""NBIS 报告第 1、2 节的表：分部、季度财务（2024Q3–2026Q2）、年度（FY2024、FY2025 取 20-F 审计值；TTM、2026H1）。

口径：
  毛利率（不含折旧）= 1 − 营业成本/收入（Nebius 的营业成本不含折旧摊销，单列）
  毛利率（含折旧）  = (收入 − 营业成本 − 折旧摊销)/收入（把全部折旧视作销售成本，近似可比 GAAP 毛利率的下限）
  ROE（TTM）        = TTM 持续经营净利润 / 期初期末平均股东权益（含 ClickHouse 重估收益，失真，另给剔除后值）
  ROIC（TTM）       = TTM 营业利润 ×(1−25.8%) / 期初期末平均（权益 + 债务 − 现金）；营业利润为负时直接为负
输入：outputs/fin_quarterly.csv、inputs/sec/20f_fy2025.txt、inputs/sec/6k_2026-08-12_094844_ex99-1.txt
输出：outputs/table_quarterly.csv、outputs/table_annual.csv、outputs/segments.csv
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from build_fundamentals import nums

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nbis_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
TAX = 0.258
GAIN = {"2025Q2": 597.4, "2026Q1": 780.6}   # ClickHouse 重估收益（新闻稿利润表 "Gain from revaluation"）


def grab_lines(fname: str, labels: list[str], start_pat: str | None = None) -> dict[str, tuple[list[float], int]]:
    lines = (INP / f"sec/{fname}").read_text().splitlines()
    lo = 0
    if start_pat:
        lo = next(i for i, ln in enumerate(lines) if re.search(start_pat, ln))
    out = {}
    for lab in labels:
        for i in range(lo, len(lines)):
            if lines[i].strip().startswith(lab + " |"):
                out[lab] = (nums(lines[i]), i + 1)
                break
    return out


def main() -> None:
    q = pd.read_csv(OUT / "fin_quarterly.csv")
    q["rev_yoy"] = q["revenue"] / q["revenue"].shift(4) - 1
    q["rev_qoq"] = q["revenue"] / q["revenue"].shift(1) - 1
    q["gm_ex_da"] = 1 - q["cost_of_revenue"] / q["revenue"]
    q["gm_incl_da"] = (q["revenue"] - q["cost_of_revenue"] - q["da"]) / q["revenue"]
    q["adj_ebitda_margin"] = q["adj_ebitda"] / q["revenue"]
    q["op_margin"] = q["op_income"] / q["revenue"]
    q["capex_pos"] = -q["capex"]
    q["fcf"] = q["ocf_cont"] + q["capex"]
    q["gain"] = q["quarter"].map(GAIN).fillna(0.0)
    q["ni_ex_gain"] = q["ni_cont"] - q["gain"]
    q["invested"] = q["equity"] + q["debt_total"].fillna(0) - q["cash"]
    q.to_csv(OUT / "table_quarterly.csv", index=False)

    # 年度：20-F 审计值（FY2024、FY2025），外加 TTM 与 2026H1（新闻稿，未审计）
    ann = grab_lines("20f_fy2025.txt", ["Revenues", "Cost of revenues", "Product development",
                                        "Sales, general and administrative", "Depreciation and amortization",
                                        "Loss from operations"], start_pat=r"^Revenues \| 9\.8")
    rows = []
    for col, fy in [(1, "FY2024"), (2, "FY2025")]:
        r = {"period": fy, "source": "20-F FY2025（审计）"}
        for lab, key in [("Revenues", "revenue"), ("Cost of revenues", "cost_of_revenue"),
                         ("Depreciation and amortization", "da"), ("Loss from operations", "op_income")]:
            v, line = ann[lab]
            r[key] = v[col]
            r[f"{key}_line"] = line
        rows.append(r)
    t = q.tail(4)
    rows.append({"period": "TTM（2025Q3–2026Q2）", "source": "季度新闻稿（未审计）", "revenue": t["revenue"].sum(),
                 "cost_of_revenue": t["cost_of_revenue"].sum(), "da": t["da"].sum(), "op_income": t["op_income"].sum(),
                 "adj_ebitda": t["adj_ebitda"].sum(), "ni_cont": t["ni_cont"].sum(), "ni_ex_gain": t["ni_ex_gain"].sum(),
                 "ocf": t["ocf_cont"].sum(), "capex": -t["capex"].sum(), "sbc": t["sbc"].sum()})
    h = q.tail(2)
    rows.append({"period": "2026H1", "source": "季度新闻稿（未审计）", "revenue": h["revenue"].sum(),
                 "cost_of_revenue": h["cost_of_revenue"].sum(), "da": h["da"].sum(), "op_income": h["op_income"].sum(),
                 "adj_ebitda": h["adj_ebitda"].sum(), "ni_cont": h["ni_cont"].sum(), "ni_ex_gain": h["ni_ex_gain"].sum(),
                 "ocf": h["ocf_cont"].sum(), "capex": -h["capex"].sum(), "sbc": h["sbc"].sum()})
    fy25 = q[q["quarter"].str.startswith("2025")]
    rows[1].update({"adj_ebitda": fy25["adj_ebitda"].sum(), "ni_cont": fy25["ni_cont"].sum(),
                    "ni_ex_gain": fy25["ni_ex_gain"].sum(), "ocf": fy25["ocf_cont"].sum(), "capex": -fy25["capex"].sum(),
                    "sbc": fy25["sbc"].sum()})
    ta = pd.DataFrame(rows)
    ta["gm_ex_da"] = 1 - ta["cost_of_revenue"] / ta["revenue"]
    ta["gm_incl_da"] = (ta["revenue"] - ta["cost_of_revenue"] - ta["da"]) / ta["revenue"]
    ta["op_margin"] = ta["op_income"] / ta["revenue"]
    ta["adj_ebitda_margin"] = ta["adj_ebitda"] / ta["revenue"]
    ta["fcf"] = ta["ocf"] - ta["capex"]
    # TTM 回报率
    eq0, eq1 = q.iloc[-5]["equity"], q.iloc[-1]["equity"]
    inv0, inv1 = q.iloc[-5]["invested"], q.iloc[-1]["invested"]
    ttm = ta.index[ta["period"].str.startswith("TTM")][0]
    ta.loc[ttm, "roe"] = ta.loc[ttm, "ni_cont"] / ((eq0 + eq1) / 2)
    ta.loc[ttm, "roe_ex_gain"] = ta.loc[ttm, "ni_ex_gain"] / ((eq0 + eq1) / 2)
    ta.loc[ttm, "roic"] = ta.loc[ttm, "op_income"] * (1 - TAX) / ((inv0 + inv1) / 2)
    ta.to_csv(OUT / "table_annual.csv", index=False)

    # 分部（Q2 2026）：收入与调整后 EBITDA（经营与财务回顾）
    f = "6k_2026-08-12_094844_ex99-1.txt"
    lines = (INP / f"sec/{f}").read_text().splitlines()
    seg = []
    for lab in ["Nebius AI cloud", "Avride", "TripleTen", "Total segment revenues", "Eliminations", "Total revenues"]:
        hits = [(i, ln) for i, ln in enumerate(lines, 1) if ln.strip().startswith(lab + " |")]
        if hits:
            i, ln = hits[0]
            v = nums(ln)
            seg.append({"item": lab, "metric": "revenue", "q2_2025": v[0], "q2_2026": v[1], "h1_2026": v[4] if len(v) > 4 else None,
                        "source": f"{f}:{i}"})
    for lab in ["Nebius AI cloud", "Avride", "TripleTen", "Total adjusted EBITDA / (loss)"]:
        hits = [(i, ln) for i, ln in enumerate(lines, 1) if ln.strip().startswith(lab + " |")]
        if lab != "Total adjusted EBITDA / (loss)":
            hits = hits[1:2]  # 第二次出现是 EBITDA 表
        if hits:
            i, ln = hits[0]
            v = nums(ln)
            seg.append({"item": lab, "metric": "adj_ebitda", "q2_2025": v[0], "q2_2026": v[1], "h1_2026": v[3] if len(v) > 3 else None,
                        "source": f"{f}:{i}"})
    pd.DataFrame(seg).to_csv(OUT / "segments.csv", index=False)
    pd.set_option("display.width", 250)
    print(q[["quarter", "revenue", "rev_yoy", "gm_ex_da", "gm_incl_da", "adj_ebitda_margin", "op_margin", "ni_cont",
             "ni_ex_gain", "fcf", "capex_pos"]].round(3).to_string())
    print(ta.round(3).to_string())
    print(pd.DataFrame(seg).to_string())


if __name__ == "__main__":
    main()
