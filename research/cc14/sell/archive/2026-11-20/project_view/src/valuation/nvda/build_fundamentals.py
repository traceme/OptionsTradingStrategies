"""NVDA 季度基本面表（XBRL + 财报新闻稿），供历史倍数、最新财务表与 DCF 使用。

输入：inputs/sec/companyfacts_CIK0001045810.json（SEC XBRL）、inputs/sec/q*_pr.txt（财报新闻稿，取非 GAAP 与公司口径 FCF）。
输出（outputs/）：
  fin_quarterly.csv  每个财季一行（FY2014 起）。流量为单季值；Q4 与现金流由年初至今累计值相减得到。
                     值取"首次披露"版本（point-in-time），filed = 该季数据首次公开的申报日，历史倍数按它生效。
  fin_nongaap.csv    8 个季度的非 GAAP 净利润/EPS 与公司口径 FCF（直接取新闻稿当季列），并注明口径。
每个数字都可以在 companyfacts 里按 tag + 期间找到；派生量（Q4、单季现金流）的算法写在函数里。

用法（项目根目录）：python3 -W ignore src/valuation/nvda/build_fundamentals.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
FORMS = ("10-Q", "10-K", "10-Q/A", "10-K/A")
# 拆股：交易日起按拆股后价格计。股数/每股值按"数据截止日"判断是否已反映拆股
SPLITS = [(pd.Timestamp("2021-07-20"), 4), (pd.Timestamp("2024-06-10"), 10)]

CF = json.loads((INP / "sec/companyfacts_CIK0001045810.json").read_text())

# 流量科目（按优先级；同一期间取第一个有值的 tag）
FLOW = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"],
    "gross_profit": ["GrossProfit"],
    "rd": ["ResearchAndDevelopmentExpense"],
    "opex": ["OperatingExpenses"],
    "op_income": ["OperatingIncomeLoss"],
    "nonop_income": ["NonoperatingIncomeExpense"],
    "tax": ["IncomeTaxExpenseBenefit"],
    "net_income": ["NetIncomeLoss"],
    "sbc": ["ShareBasedCompensation"],
    "da": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquireProductiveAssets", "PaymentsToAcquirePropertyPlantAndEquipment"],
    "buyback": ["PaymentsForRepurchaseOfCommonStock"],
    "dividends": ["PaymentsOfDividends"],
}
# 存量科目
STOCK = {
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "mkt_debt_sec": ["DebtSecuritiesCurrent", "MarketableSecuritiesCurrent"],
    "mkt_equity_sec": ["EquitySecuritiesFvNi"],
    "total_debt": ["LongTermDebt"],
    "equity": ["StockholdersEquity"],
    "inventory": ["InventoryNet"],
    "receivables": ["AccountsReceivableNetCurrent"],
}


def facts(tag: str, unit: str = "USD", ns: str = "us-gaap") -> pd.DataFrame:
    arr = CF["facts"].get(ns, {}).get(tag, {}).get("units", {}).get(unit, [])
    df = pd.DataFrame(arr)
    if df.empty:
        return df
    df = df[df["form"].isin(FORMS)].copy()
    for c in ("start", "end", "filed"):
        if c in df:
            df[c] = pd.to_datetime(df[c])
    return df


def fiscal_calendar() -> pd.DataFrame:
    """由收入的 3 个月与 12 个月事实推出每个财季的 (财年起点, 季末, 季序号, 标签)。
    FY2019 年报收入用的是 RevenueFromContractWithCustomerExcludingAssessedTax，两个 tag 合并。"""
    r = pd.concat([facts(t) for t in FLOW["revenue"]])
    r["days"] = (r["end"] - r["start"]).dt.days
    fy = r[r["days"].between(350, 380)][["start", "end"]].drop_duplicates()
    q3m = r[r["days"].between(80, 100)][["start", "end"]].drop_duplicates()
    rows = []
    for _, y in fy.sort_values("end").iterrows():
        ends = sorted(q3m[(q3m["end"] > y["start"]) & (q3m["end"] < y["end"])]["end"].unique())
        ends = [pd.Timestamp(e) for e in ends] + [y["end"]]
        if len(ends) != 4:
            continue
        for k, e in enumerate(ends, 1):
            rows.append({"fy_start": y["start"], "period_end": e, "q": k,
                         "fy": y["end"].year, "label": f"Q{k} FY{y['end'].year % 100:02d}"})
    # 最新财年尚未结束：用已有的 3 个月事实补齐
    last_fy_end = fy["end"].max()
    cur = q3m[q3m["start"] > last_fy_end].sort_values("end")
    for k, (_, row) in enumerate(cur.iterrows(), 1):
        fy_start = last_fy_end + pd.Timedelta(days=1)
        fy_year = fy_start.year + 1
        rows.append({"fy_start": fy_start, "period_end": row["end"], "q": k,
                     "fy": fy_year, "label": f"Q{k} FY{fy_year % 100:02d}"})
    return pd.DataFrame(rows).sort_values("period_end").reset_index(drop=True)


def pick(df: pd.DataFrame, keys: list[str], latest: bool) -> pd.DataFrame:
    """同一期间多次披露：point-in-time 取最早申报，restated 取最晚申报。"""
    df = df.sort_values("filed", ascending=not latest)
    return df.drop_duplicates(keys, keep="first")


def flow_quarterly(tags: list[str], cal: pd.DataFrame, latest: bool = False) -> pd.DataFrame:
    parts = []
    for pri, t in enumerate(tags):
        f = facts(t)
        if not f.empty and "start" in f:
            parts.append(f.assign(pri=pri))
    if not parts:
        return pd.DataFrame(index=cal.index, columns=["val", "filed"])
    f = pd.concat(parts)
    f = pick(f, ["start", "end", "pri"], latest)
    f = f.sort_values("pri").drop_duplicates(["start", "end"], keep="first")
    by = {(r.start, r.end): (r.val, r.filed) for r in f.itertuples()}
    out = []
    for r in cal.itertuples():
        prev_end = cal[(cal["fy_start"] == r.fy_start) & (cal["q"] == r.q - 1)]["period_end"]
        q_start = (prev_end.iloc[0] + pd.Timedelta(days=1)) if len(prev_end) else r.fy_start
        val, filed = None, None
        if (q_start, r.period_end) in by:  # 直接的单季事实
            val, filed = by[(q_start, r.period_end)]
        elif (r.fy_start, r.period_end) in by:  # 年初至今累计 − 上季累计
            c, filed = by[(r.fy_start, r.period_end)]
            if r.q == 1:
                val = c
            elif len(prev_end) and (r.fy_start, prev_end.iloc[0]) in by:
                val = c - by[(r.fy_start, prev_end.iloc[0])][0]
        out.append({"val": val, "filed": filed})
    return pd.DataFrame(out, index=cal.index)


def stock_quarterly(tags: list[str], cal: pd.DataFrame, latest: bool = False) -> pd.DataFrame:
    parts = []
    for pri, t in enumerate(tags):
        f = facts(t)
        if not f.empty:
            parts.append(f.assign(pri=pri))
    f = pick(pd.concat(parts), ["end", "pri"], latest).sort_values("pri").drop_duplicates("end", keep="first")
    by = {r.end: (r.val, r.filed) for r in f.itertuples()}
    return pd.DataFrame([{"val": by.get(e, (None, None))[0], "filed": by.get(e, (None, None))[1]}
                         for e in cal["period_end"]], index=cal.index)


def split_factor(asof: pd.Timestamp) -> int:
    """把截至 asof 的股数换算到今天的股本口径。"""
    f = 1
    for d, k in SPLITS:
        if asof < d:
            f *= k
    return f


def diluted_shares(cal: pd.DataFrame) -> pd.Series:
    f = facts("WeightedAverageNumberOfDilutedSharesOutstanding", unit="shares")
    f["days"] = (f["end"] - f["start"]).dt.days
    f = pick(f[f["days"].between(80, 100)], ["start", "end"], latest=False)
    m = {r.end: r.val * split_factor(r.filed) for r in f.itertuples()}
    return pd.Series([m.get(e) for e in cal["period_end"]], index=cal.index)


def cover_shares() -> pd.DataFrame:
    f = facts("EntityCommonStockSharesOutstanding", unit="shares", ns="dei")
    f = pick(f, ["end"], latest=False)
    f["shares_adj"] = [r.val * split_factor(r.end) for r in f.itertuples()]
    return f[["end", "filed", "val", "shares_adj"]].sort_values("end").reset_index(drop=True)


def capex_from_filings(cal: pd.DataFrame) -> pd.DataFrame:
    """从 inputs/sec/cf/ 的现金流量表片段取资本开支（年初至今，百万美元），换算成单季值。
    片段第一列是本期累计值；行名 2016–2020 为 "Purchases of ..."，之后为 "Purchases related to ..."。"""
    ytd = {}
    for p in sorted((INP / "sec/cf").glob("*.txt")):
        rep = pd.Timestamp(p.name.split("_")[0])
        for ln in p.read_text().splitlines():
            if re.match(r"^Purchases (related to|of) property and equipment", ln.strip()):
                ytd[rep] = abs(first_num(ln.strip())) * 1e6
                break
    rows = []
    for r in cal.itertuples():
        # 10-Q 报告日与季末日一致；10-K 为财年末
        cur = ytd.get(r.period_end)
        prev = cal[(cal["fy_start"] == r.fy_start) & (cal["q"] == r.q - 1)]["period_end"]
        if cur is None:
            rows.append(None)
        elif r.q == 1:
            rows.append(cur)
        else:
            pv = ytd.get(prev.iloc[0]) if len(prev) else None
            rows.append(cur - pv if pv is not None else None)
    return pd.Series(rows, index=cal.index, dtype=float)


def build_quarterly() -> pd.DataFrame:
    cal = fiscal_calendar()
    q = cal.copy()
    for name, tags in FLOW.items():
        q[name] = pd.to_numeric(flow_quarterly(tags, cal)["val"])
    for name, tags in STOCK.items():
        q[name] = pd.to_numeric(stock_quarterly(tags, cal)["val"])
    # 资本开支：XBRL 缺口用申报原文补；两者都有时记差异供核对
    cx = capex_from_filings(cal)
    q["capex_xbrl"] = q["capex"]
    q["capex_filing"] = cx
    q["capex_source"] = q["capex"].notna().map({True: "xbrl", False: "filing"})
    q["capex"] = q["capex"].fillna(cx)
    # 总债务：LongTermDebt（含一年内到期）缺失时用 非流动 + 流动 债务，再缺则沿用上季（标记）
    alt = (pd.to_numeric(stock_quarterly(["LongTermDebtNoncurrent"], cal)["val"])
           + pd.to_numeric(stock_quarterly(["DebtCurrent", "LongTermDebtCurrent"], cal)["val"]).fillna(0))
    q["total_debt_source"] = q["total_debt"].notna().map({True: "LongTermDebt", False: ""})
    q.loc[q["total_debt"].isna() & alt.notna(), "total_debt_source"] = "Noncurrent+Current"
    q["total_debt"] = q["total_debt"].fillna(alt)
    q.loc[q["total_debt"].isna(), "total_debt_source"] = "沿用上季"
    q["total_debt"] = q["total_debt"].ffill()
    q["diluted_shares"] = diluted_shares(cal)
    # 该季数据首次公开日 = 收入事实的首次申报日（同一份 10-Q/10-K）
    q["filed"] = flow_quarterly(FLOW["revenue"], cal)["filed"]
    q["fcf_simple"] = q["ocf"] - q["capex"]
    q["ebitda"] = q["op_income"] + q["da"]
    return q


def first_num(line: str) -> float | None:
    """取表格行里第一个数值（新闻稿各表第一列都是当季）。括号为负数。"""
    for cell in line.split("|")[1:]:
        c = cell.strip().replace(",", "").replace("$", "").strip()
        if not c:
            continue
        m = re.fullmatch(r"\(?\s*(-?\d+(?:\.\d+)?)\s*\)?", c)
        if m:
            v = float(m.group(1))
            return -v if c.startswith("(") else v
    return None


def all_nums(line: str) -> list[float]:
    vals = []
    for cell in line.split("|")[1:]:
        c = cell.strip().replace(",", "").replace("$", "").strip()
        m = re.fullmatch(r"\(?\s*(-?\d+(?:\.\d+)?)\s*\)?", c)
        if m:
            v = float(m.group(1))
            vals.append(-v if c.startswith("(") else v)
    return vals


# 新闻稿非 GAAP 对账表的列：第一列恒为当季。FY27 两份新闻稿按新口径（含 SBC）重述了可比季度，
# 列含义按表头核对过（q1fy27：Apr 26 2026 | Jan 25 2026 | Apr 27 2025；
# q2fy27：Jul 26 2026 | Apr 26 2026 | Jul 27 2025 | 6M 2026 | 6M 2025）。
RECAST_COLS = {"q1fy27": {1: "Q4 FY26", 2: "Q1 FY26"}, "q2fy27": {2: "Q2 FY26"}}
PR_LABEL = {"q3fy25": "Q3 FY25", "q4fy25": "Q4 FY25", "q1fy26": "Q1 FY26", "q2fy26": "Q2 FY26",
            "q3fy26": "Q3 FY26", "q4fy26": "Q4 FY26", "q1fy27": "Q1 FY27", "q2fy27": "Q2 FY27"}
PR_ROWS = {  # 字段: 行首匹配
    "nongaap_op_income": r"^Non-GAAP operating income",
    "nongaap_ni": r"^Non-GAAP net income(?!, as adjusted)",
    "nongaap_eps": r"^Non-GAAP\**\s*\|",
    "diluted_shares_m": r"^Weighted average shares used in diluted",
    "fcf_company": r"^Free cash flow",
    "ocf_company": r"^GAAP net cash provided by operating activities",
}


def parse_pr(src: str) -> list[dict]:
    """从新闻稿对账表取非 GAAP 营业利润/净利润/EPS、稀释股数、公司口径 FCF（百万美元），记录行号。
    返回当季一行；FY27 新闻稿另返回按新口径重述的可比季度。"""
    p = INP / f"sec/{src}_pr.txt"
    lines = p.read_text().splitlines()
    new_basis = src.endswith("fy27")  # FY27 Q1 起非 GAAP 不再剔除 SBC
    found: dict[str, tuple[list[float], int]] = {}
    for i, ln in enumerate(lines, 1):
        s = ln.strip()
        for k, pat in PR_ROWS.items():
            if k not in found and re.match(pat, s):
                found[k] = (all_nums(s), i)
    rows = []
    cols = {0: PR_LABEL[src]} | RECAST_COLS.get(src, {})
    for ci, lab in cols.items():
        r = {"label": lab, "source": str(p.relative_to(ROOT)), "column": ci,
             "basis": "含 SBC（FY27 起新口径）" if new_basis else "不含 SBC（旧口径）",
             "recast": ci != 0}
        for k, (vals, line) in found.items():
            r[k] = vals[ci] if len(vals) > ci else None
            r[f"{k}_line"] = line
        rows.append(r)
    return rows


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    q = build_quarterly()
    q.to_csv(OUT / "fin_quarterly.csv", index=False, date_format="%Y-%m-%d")
    cs = cover_shares()
    cs.to_csv(OUT / "cover_shares.csv", index=False, date_format="%Y-%m-%d")
    ng = pd.DataFrame([r for src in PR_LABEL for r in parse_pr(src)])
    ng.to_csv(OUT / "fin_nongaap.csv", index=False)
    # 核对：公司口径 OCF 与 XBRL 派生单季 OCF（百万美元）
    chk = ng[~ng["recast"]].merge(q[["label", "ocf"]], on="label")
    chk["ocf_diff_m"] = chk["ocf_company"] - chk["ocf"] / 1e6
    both = q[q["capex_xbrl"].notna() & q["capex_filing"].notna()]
    print("capex XBRL vs 原文 最大差（百万）:", ((both["capex_xbrl"] - both["capex_filing"]).abs().max() / 1e6))
    print("OCF 新闻稿 vs XBRL 差（百万）:", chk[["label", "ocf_diff_m"]].to_string(index=False))
    print(q[q["period_end"] >= "2016-01-01"][["label", "capex", "capex_source", "total_debt", "total_debt_source"]]
          .to_string())
    print(ng[["label", "basis", "recast", "nongaap_op_income", "nongaap_ni", "nongaap_eps", "diluted_shares_m",
              "fcf_company"]].to_string())


if __name__ == "__main__":
    main()
