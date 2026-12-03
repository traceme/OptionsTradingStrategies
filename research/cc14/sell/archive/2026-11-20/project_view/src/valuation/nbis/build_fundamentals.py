"""NBIS 季度基本面（2024Q3–2026Q2），取自各季业绩新闻稿（6-K 附件 99.1）的三张报表与非 GAAP 对账。

口径：持续经营（2025 年 5 月 Toloka 出表后，前期数据已重述为不含 Toloka）。
  2024Q3–2025Q2：取次年同季新闻稿的"上年同期"列（重述值）；2025Q3–2026Q2：取当季新闻稿的"本期"列。
  资产负债表取各季新闻稿的期末列（2024Q3–2025Q1 的期末数含 Toloka，只作参考）。
  季度现金流：新闻稿给出单季列时直接取；否则由年初至今累计值相减（写在 derive 里）。
年度核对：FY2025 四季相加与 20-F 的 XBRL 年度值比对（verify 脚本检查）。

输入：inputs/sec/6k_*_ex99-1.txt、inputs/sec/companyfacts_CIK0001513845.json
输出：outputs/fin_quarterly.csv（百万美元）、outputs/fin_parse_log.csv（每个数字的来源文件与行号）
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nbis_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"

REL = {  # 季度业绩新闻稿
    "2024Q3": "6k_2024-10-31_112875_ex99-1", "2024Q4": "6k_2025-02-20_015480_ex99-1",
    "2025Q1": "6k_2025-05-20_050975_ex99-1", "2025Q2": "6k_2025-08-07_075028_ex99-1",
    "2025Q3": "6k_2025-11-12_109806_ex99-1", "2025Q4": "6k_2026-02-12_013946_ex99-1",
    "2026Q1": "6k_2026-05-13_059872_ex99-1", "2026Q2": "6k_2026-08-12_094568_ex99-1",
}
QUARTERS = list(REL)
# 季度 → (取数的新闻稿, 列序号)：列 0 = 上年同期，列 1 = 本期
SRC = {q: (REL[QUARTERS[i + 4]], 0) if i + 4 < len(QUARTERS) else (REL[q], 1) for i, q in enumerate(QUARTERS)}
PERIOD_END = {"2024Q3": "2024-09-30", "2024Q4": "2024-12-31", "2025Q1": "2025-03-31", "2025Q2": "2025-06-30",
              "2025Q3": "2025-09-30", "2025Q4": "2025-12-31", "2026Q1": "2026-03-31", "2026Q2": "2026-06-30"}
FILED = {"2024Q3": "2024-10-31", "2024Q4": "2025-02-20", "2025Q1": "2025-05-20", "2025Q2": "2025-08-07",
         "2025Q3": "2025-11-12", "2025Q4": "2026-02-12", "2026Q1": "2026-05-13", "2026Q2": "2026-08-12"}

# 利润表/现金流：在报表区段内按行首匹配（区段 = 标题之后）
FLOW = {
    "revenue": (r"^Revenues \|", "Statements of Operations"),
    "cost_of_revenue": (r"^Cost of revenues", "Statements of Operations"),
    "product_dev": (r"^Product development", "Statements of Operations"),
    "sga": (r"^Sales, general and administrative", "Statements of Operations"),
    "da": (r"^Depreciation and amortization \|", "Statements of Operations"),
    "sbc_cf": (r"^Share-based compensation expense \|", "Statements of Cash Flows"),
    "op_income": (r"^(Loss|Income / \(loss\)|Income/\(loss\)) from operations \|", "Statements of Operations"),
    "interest_expense": (r"^Interest expense \|", "Statements of Operations"),
    "ni_cont": (r"^Net (income / \(loss\)|loss|\(loss\)/income|income/\(loss\)) from continuing operations \|",
                "Statements of Operations"),
    "ocf_cont": (r"^Net cash (provided by / \(used in\)|used in|provided by|\(used in\) / provided by) operating "
                 r"activities\s*[–-]\s*continuing operations", "Statements of Cash Flows"),
    "capex": (r"^Purchases of property and equipment and intangible assets", "Statements of Cash Flows"),
    "d_deferred_rev": (r"^Deferred revenue \|", "Statements of Cash Flows"),
}
HIGHLIGHT = {  # 首页摘要表（非 GAAP）
    "adj_ebitda": r"^Adjusted EBITDA\s*/?\s*\(loss\) \|",
    "sbc": r"^Total share-based compensation expense \|",
}
STOCK = {  # 资产负债表（列 1 = 本期末）
    "cash": r"^Cash and cash equivalents \|",
    "ppe": r"^Property and equipment(, net)? \|",
    "equity_inv": r"^Investments in non-marketable equity securities \|",
    "debt_current": r"^Debt, current \|",
    "debt_noncurrent": r"^Debt, non-current \|",
    "deferred_rev_current": r"^Deferred revenue(, current)? \|",
    "deferred_rev_noncurrent": r"^Deferred revenue, non-current \|",
    "op_lease_liab": r"^Operating lease liabilities \|",
    "equity": r"^Total shareholders.? ?equity \|",
    "total_assets": r"^TOTAL ASSETS \|",
}

log: list[dict] = []


def nums(line: str) -> list[float]:
    """表格行 → 数值列表。"(21.0 | )" 这种括号跨单元格的负数先合并；跳过百分比与 n/m。"""
    s = re.sub(r"\|\s*\)", ")", line)
    out = []
    for cell in s.split("|")[1:]:
        c = cell.strip().replace(",", "").replace("$", "").replace("​", "").strip()
        if not c or c in ("%", "n/m", "—", "-"):
            if c == "—":
                out.append(0.0)
            continue
        m = re.fullmatch(r"\(?\s*(-?\d+(?:\.\d+)?)\s*\)?", c)
        if m:
            v = float(m.group(1))
            out.append(-v if c.startswith("(") else v)
    return out


def statements_start(lines: list[str]) -> int:
    """三张报表从资产负债表标题开始（新闻稿里资产负债表在前，随后是利润表、现金流量表）。
    报表标题有时断在两行、续页页眉也会重复标题，所以不按标题切区段，只取"报表区起点之后的第一次匹配"。"""
    for i, ln in enumerate(lines):
        if re.search(r"Balance Sheets\s*$", ln.strip(), re.I):
            return i
    return 0


def grab(fname: str, pat: str, section: str | None, col: int, key: str, q: str) -> float | None:
    lines = (INP / f"sec/{fname}.txt").read_text().splitlines()
    lo, hi = (statements_start(lines), len(lines)) if section else (0, len(lines))
    for i in range(lo, hi):
        s = lines[i].strip()
        if re.match(pat, s, re.I):
            v = nums(s)
            if len(v) > col:
                log.append({"quarter": q, "field": key, "value": v[col], "file": fname, "line": i + 1, "col": col})
                return v[col]
    log.append({"quarter": q, "field": key, "value": None, "file": fname, "line": None, "col": col})
    return None


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for q in QUARTERS:
        f, col = SRC[q]
        r = {"quarter": q, "period_end": PERIOD_END[q], "filed": FILED[q], "flow_source": f, "flow_col": col}
        for k, (pat, sec) in FLOW.items():
            r[k] = grab(f, pat, sec, col, k, q)
        for k, pat in HIGHLIGHT.items():
            r[k] = grab(f, pat, None, col, k, q)
        own = REL[q]
        for k, pat in STOCK.items():
            r[k] = grab(own, pat, "Balance Sheets", 1, k, q)
        rows.append(r)
    df = pd.DataFrame(rows)
    df["deferred_rev_total"] = df["deferred_rev_current"].fillna(0) + df["deferred_rev_noncurrent"].fillna(0)
    df["debt_total"] = df["debt_current"].fillna(0) + df["debt_noncurrent"].fillna(0)
    df["gross_profit_ex_da"] = df["revenue"] - df["cost_of_revenue"]
    df["fcf"] = df["ocf_cont"] + df["capex"]
    df.to_csv(OUT / "fin_quarterly.csv", index=False)
    pd.DataFrame(log).to_csv(OUT / "fin_parse_log.csv", index=False)
    # 年度核对：FY2025 四季之和 vs 20-F XBRL
    cf = json.loads((INP / "sec/companyfacts_CIK0001513845.json").read_text())["facts"]["us-gaap"]

    def xbrl_fy(tag: str, year: int) -> float | None:
        arr = [x for x in cf.get(tag, {}).get("units", {}).get("USD", [])
               if x.get("form", "").startswith("20-F") and x.get("start") == f"{year}-01-01" and x["end"] == f"{year}-12-31"]
        arr.sort(key=lambda x: x["filed"])
        return arr[-1]["val"] / 1e6 if arr else None

    fy25 = df[df["quarter"].str.startswith("2025")]
    print("FY2025 核对（四季之和 vs XBRL 20-F）：")
    for k, tag in [("revenue", "Revenues"), ("op_income", "OperatingIncomeLoss"),
                   ("capex", "PaymentsToAcquirePropertyPlantAndEquipment")]:
        s = fy25[k].sum()
        x = xbrl_fy(tag, 2025)
        print(f"  {k:10s} 四季={s:10.1f}  XBRL={x}")
    pd.set_option("display.width", 250)
    print(df[["quarter", "revenue", "cost_of_revenue", "da", "op_income", "adj_ebitda", "ni_cont", "ocf_cont", "capex",
              "sbc", "cash", "debt_total", "deferred_rev_total", "equity"]].to_string())
    miss = [l for l in log if l["value"] is None]
    print("缺失项：", [(m["quarter"], m["field"]) for m in miss])


if __name__ == "__main__":
    main()
