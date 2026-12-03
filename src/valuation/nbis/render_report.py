"""把 outputs/ 与 inputs/ 的数字填进 NBIS 报告模板，生成 research/valuation/NBIS_估值分析_2026-09-28.md。

模板 src/valuation/nbis/report_template.md：{{名字}} 标量，{{T:名字}} 表格，{{F:键|格式}} 直接引用 web_facts.json 的转录值
（格式 yi = 十亿美元→亿美元，pct/pct2 = 比例→百分数，x = 一位小数，raw = 原样）。缺任何名字即报错退出。
用法（项目根目录）：python3 -W ignore src/valuation/nbis/render_report.py [--list]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capital as cap  # noqa: E402

ROOT = HERE.parents[2]
BASE = ROOT / "research/valuation/nbis_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
TEMPLATE = HERE / "report_template.md"
REPORT = ROOT / "research/valuation/NBIS_估值分析_2026-09-28.md"

S = json.loads((OUT / "valuation_summary.json").read_text())
F = {f["key"]: f for f in json.loads((INP / "web_facts.json").read_text())["facts"]}
YF = json.loads((INP / "yf/NBIS.json").read_text())
V: dict[str, str] = {}
T: dict[str, str] = {}
SENS: dict[str, pd.DataFrame] = {}


def pct(x, d=1, sign=False):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    return f"{x * 100:+.{d}f}%" if sign else f"{x * 100:.{d}f}%"


def num(x, d=1):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    return f"{x:,.{d}f}"


def usd(x, d=1):
    return f"${x:,.{d}f}"


def yi_m(x_m, d=0):
    """百万美元 → 亿美元"""
    return "—" if x_m is None or pd.isna(x_m) else f"{x_m / 100:,.{d}f}"


def yi_b(x_b, d=0):
    """十亿美元 → 亿美元"""
    return f"{x_b * 10:,.{d}f}"


def md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(str(c) for c in cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    out += ["| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(out)


def yf_frame(k: str) -> pd.DataFrame:
    o = YF[k]
    return pd.DataFrame(o["data"], index=o["index"], columns=o["columns"])


# ---------- 第 1 节 ----------
def sec1() -> None:
    sg = pd.read_csv(OUT / "segments.csv")
    r = sg[sg["metric"] == "revenue"].set_index("item")
    e = sg[sg["metric"] == "adj_ebitda"].set_index("item")
    tot = r.loc["Total revenues", "q2_2026"]
    rows = []
    for item, cn in [("Nebius AI cloud", "Nebius AI 云"), ("Avride", "Avride（自动驾驶/配送机器人）"),
                     ("TripleTen", "TripleTen（职业教育）")]:
        rows.append([cn, num(r.loc[item, "q2_2026"]), pct(r.loc[item, "q2_2026"] / tot),
                     pct(r.loc[item, "q2_2026"] / r.loc[item, "q2_2025"] - 1, 0, True),
                     num(e.loc[item, "q2_2026"]), pct(e.loc[item, "q2_2026"] / r.loc[item, "q2_2026"], 0)])
    rows.append(["分部间抵销", num(r.loc["Eliminations", "q2_2026"]), "", "", "", ""])
    rows.append(["合计", num(tot), "100%", pct(tot / r.loc["Total revenues", "q2_2025"] - 1, 0, True),
                 num(e.loc["Total adjusted EBITDA / (loss)", "q2_2026"]),
                 pct(e.loc["Total adjusted EBITDA / (loss)", "q2_2026"] / tot, 0)])
    T["seg"] = md_table(pd.DataFrame(rows, columns=["分部", "Q2 2026 收入（百万美元）", "占比", "同比", "调整后 EBITDA（百万美元）",
                                                    "调整后 EBITDA 率"]))
    V["ai_share"] = pct(r.loc["Nebius AI cloud", "q2_2026"] / tot)
    V["ai_yoy"] = pct(r.loc["Nebius AI cloud", "q2_2026"] / r.loc["Nebius AI cloud", "q2_2025"] - 1, 0)
    V["ai_ebitda_m"] = pct(e.loc["Nebius AI cloud", "q2_2026"] / r.loc["Nebius AI cloud", "q2_2026"], 0)
    V["avride_ebitda_h1"] = num(-e.loc["Avride", "h1_2026"])
    # ARR 与电力
    arr = [("2025-03", "arr_2025q1"), ("2025-06", "arr_2025q2"), ("2025-09", "arr_2025q3"), ("2025-12", "arr_2025q4"),
           ("2026-03", "arr_2026q1"), ("2026-06", "arr_2026q2")]
    rows = [[d, yi_b(F[k]["value"], 1)] for d, k in arr]
    ga = F["call_guidance"]["value"]["arr"]
    rows.append(["2026-12（公司目标）", f"{ga[0] * 10:.0f}–{ga[1] * 10:.0f}"])
    T["arr"] = md_table(pd.DataFrame(rows, columns=["期末", "ARR（亿美元）"]))
    V["arr_growth_h1"] = pct(F["arr_2026q2"]["value"] / F["arr_2025q4"]["value"] - 1, 0)
    V["rpo_yi"] = yi_m(F["rpo_0630"]["value"])
    V["rpo_24m_yi"] = yi_m(F["rpo_0630"]["value"] * 0.36)
    V["rpo_25_48_yi"] = yi_m(F["rpo_0630"]["value"] * 0.40)
    # Nebius 与 CoreWeave 对照（Q2 2026；数字均来自 web_facts 或季度表）
    q = pd.read_csv(OUT / "fin_quarterly.csv").set_index("quarter")
    nq2, cw = q.loc["2026Q2"], F["crwv_q2_rev"]["value"]
    cm = F["crwv_q2_margins"]["snippet"]
    cw_adj_m = re.search(r"Adjusted EBITDA margin \| (\d+) %", cm).group(1)
    cw_adj_op = re.search(r"Adjusted operating income margin \| (\d+) %", cm).group(1)
    cw_prev = re.search(r"Revenue \| \$([\d,]+) \| \$([\d,]+)", F["crwv_q2_rev"]["snippet"])
    cw_yoy = cw["rev"] / float(cw_prev.group(2).replace(",", "")) - 1
    ai_m = e.loc["Nebius AI cloud", "q2_2026"] / r.loc["Nebius AI cloud", "q2_2026"]
    cust = F["cust_a_b_2025"]["value"]
    notes_aug = sum(n.original_m for n in cap.NOTES if "2030-08" in n.name or "2034-08" in n.name)
    rows = [
        ["收入（百万美元）", num(nq2["revenue"]), f"{cw['rev']:,}"],
        ["收入同比", pct(nq2["revenue"] / q.loc["2025Q2", "revenue"] - 1, 0, True), pct(cw_yoy, 0, True)],
        ["调整后 EBITDA 率（不含 SBC）", f"{pct(nq2['adj_ebitda'] / nq2['revenue'], 0)}（AI 云分部 {pct(ai_m, 0)}）", f"{cw_adj_m}%"],
        ["GAAP 营业利润率", pct(nq2["op_income"] / nq2["revenue"], 0), f"{pct(cw['op_margin'], 0)}（调整后 {cw_adj_op}%）"],
        ["净利息费用 / 收入", pct(-nq2["interest_expense"] / nq2["revenue"], 0), pct(-cw["interest"] / cw["rev"], 0)],
        ["收入积压（亿美元，6/30）", f"RPO {yi_m(F['rpo_0630']['value'])}", f"约 {fact('crwv_backlog', 'yi')}（backlog）"],
        ["电力（GW）", f"2026 年末接入 {fact('call_connected', 'raw')}；合同电力年末目标 {fact('contracted_5gw', 'raw')}",
         f"在运 {fact('crwv_power', 'raw')}（6/30）；合同 {fact('crwv_contracted_42', 'raw')}（8 月 11 日）"],
        ["2026 年资本开支指引（十亿美元）", fact("call_capex_guide", "raw"), fact("crwv_capex_guide", "raw")],
        ["服务器/GPU 折旧年限", "5 年（2026 年起，原 4 年）", f"{fact('crwv_life_6y', 'raw')} 年"],
        ["客户集中度", f"FY2025：两家客户分别占收入 {pct(cust['A'], 0)}、{pct(F['cust_b_2025']['value'], 0)}",
         f"FY2025：Microsoft {fact('crwv_msft_67', 'pct')}；Q2 2026 前三大 {fact('crwv_top3_q2', 'pct')}"],
        ["债务（亿美元）", f"账面 {yi_m(nq2['debt_total'])}（6/30）；8 月新发可转债 {yi_m(notes_aug, 1)}、有担保借款 {yi_m(cap.SECURED_DEBT_M, 2)}",
         f"总债务 {fact('crwv_debt', 'yi')}（6/30）"],
        ["近期提价", "10 月 1 日起上调按需价格（如 B300 $7.85→$9.50）", f"7 月各 SKU 平均上调约 {fact('crwv_price_up', 'pct')}"],
    ]
    V["cust_a"], V["cust_b"] = pct(cust["A"], 0), pct(F["cust_b_2025"]["value"], 0)
    V["ar_conc"] = pct(F["ar_conc_2025"]["value"], 0)
    V["ar_amt"] = re.search(r"\$ ([\d.,]+)", F["ar_conc_2025"]["snippet"]).group(1)
    av = F["agm_votes"]["value"]
    V["classb_vote_share"] = pct(av["b_votes"] / (av["a_votes"] + av["b_votes"]), 0)
    V["n_conv_tranches"] = str(len(cap.NOTES))
    V["crwv_rev_x"] = num(cw["rev"] / nq2["revenue"], 1)
    V["crwv_bl_x"] = num(F["crwv_backlog"]["value"] * 1e3 / F["rpo_0630"]["value"], 1)
    V["crwv_adj_op"], V["crwv_adj_op_prev"] = f"{cw_adj_op}%", re.search(r"Adjusted operating income margin \| \d+ % \| (\d+) %", cm).group(1) + "%"
    V["crwv_adj_m"] = f"{cw_adj_m}%"
    V["crwv_adj_m_drop"] = str(int(re.search(r"Adjusted EBITDA margin \| \d+ % \| (\d+) %", cm).group(1)) - int(cw_adj_m))
    T["vs_crwv"] = md_table(pd.DataFrame(rows, columns=["项目（Q2 2026，除注明外）", "Nebius", "CoreWeave"]))


# ---------- 第 2 节 ----------
def sec2() -> None:
    q = pd.read_csv(OUT / "table_quarterly.csv")
    rows = {
        "收入（百万美元）": lambda r: num(r.revenue),
        "收入同比": lambda r: pct(r.rev_yoy, 0),
        "收入环比": lambda r: pct(r.rev_qoq, 0),
        "毛利率（营业成本不含折旧）": lambda r: pct(r.gm_ex_da),
        "毛利率（折旧计入成本）": lambda r: pct(r.gm_incl_da),
        "调整后 EBITDA（百万美元）": lambda r: num(r.adj_ebitda),
        "调整后 EBITDA 率": lambda r: pct(r.adj_ebitda_margin, 0),
        "营业利润（百万美元）": lambda r: num(r.op_income),
        "营业利润率": lambda r: pct(r.op_margin, 0),
        "折旧摊销（百万美元）": lambda r: num(r.da),
        "持续经营净利润（百万美元）": lambda r: num(r.ni_cont),
        "　剔除 ClickHouse 重估收益": lambda r: num(r.ni_ex_gain),
        "经营现金流（百万美元）": lambda r: num(r.ocf_cont),
        "资本开支（百万美元）": lambda r: num(r.capex_pos),
        "自由现金流（百万美元）": lambda r: num(r.fcf),
        "SBC（百万美元）": lambda r: num(r.sbc),
        "期末现金（百万美元）": lambda r: num(r.cash),
        "期末债务账面值（百万美元）": lambda r: num(r.debt_total),
        "期末递延收入（百万美元）": lambda r: num(r.deferred_rev_total),
        "期末股东权益（百万美元）": lambda r: num(r.equity),
    }
    data = {"指标": list(rows)}
    for r in q.itertuples():
        data[r.quarter] = [f(r) for f in rows.values()]
    T["fin_q"] = md_table(pd.DataFrame(data))
    ta = pd.read_csv(OUT / "table_annual.csv")
    rows = {
        "收入（百万美元）": lambda r: num(r.revenue),
        "毛利率（不含折旧）": lambda r: pct(r.gm_ex_da),
        "毛利率（折旧计入成本）": lambda r: pct(r.gm_incl_da),
        "营业利润（百万美元）": lambda r: num(r.op_income),
        "营业利润率": lambda r: pct(r.op_margin, 0),
        "调整后 EBITDA（百万美元）": lambda r: num(r.adj_ebitda),
        "持续经营净利润（百万美元）": lambda r: num(r.ni_cont),
        "　剔除 ClickHouse 重估收益": lambda r: num(r.ni_ex_gain),
        "经营现金流（百万美元）": lambda r: num(r.ocf),
        "资本开支（百万美元）": lambda r: num(r.capex),
        "自由现金流（百万美元）": lambda r: num(r.fcf),
    }
    data = {"指标": list(rows)}
    for r in ta.itertuples():
        data[r.period] = [f(r) for f in rows.values()]
    T["fin_a"] = md_table(pd.DataFrame(data))
    t = ta.set_index("period")
    ttm = [p for p in t.index if p.startswith("TTM")][0]
    V["roe_ttm"], V["roe_ttm_ex"], V["roic_ttm"] = pct(t.loc[ttm, "roe"]), pct(t.loc[ttm, "roe_ex_gain"]), pct(t.loc[ttm, "roic"])
    V["fy25_op_20f"] = num(t.loc["FY2025", "op_income"])
    fy25q = q[q["quarter"].str.startswith("2025")]
    V["fy25_op_q"] = num(fy25q["op_income"].sum())
    V["fy25_da_q"] = num(fy25q["da"].sum())
    V["fy25_da_20f"] = num(t.loc["FY2025", "da"])
    V["fy25_gap_m"] = num(fy25q["op_income"].sum() - t.loc["FY2025", "op_income"])
    V["rev_fy25"], V["rev_fy24"] = num(t.loc["FY2025", "revenue"]), num(t.loc["FY2024", "revenue"])
    V["rev_fy25_g"] = pct(t.loc["FY2025", "revenue"] / t.loc["FY2024", "revenue"] - 1, 0)
    last = q.iloc[-1]
    V["q2_gm_ex"], V["q2_gm_in"] = pct(last.gm_ex_da), pct(last.gm_incl_da)
    V["q2_opm"], V["q2_adj_m"] = pct(last.op_margin, 0), pct(last.adj_ebitda_margin, 0)
    V["q2_capex_m"] = num(last.capex_pos)
    V["q2_ocf_m"] = num(last.ocf_cont)
    V["q2_dr_m"] = num(last.deferred_rev_total)
    V["h1_capex_m"] = num(t.loc["2026H1", "capex"])
    V["da_pct_q2"] = pct(last.da / last.revenue, 0)
    V["cash_0630"], V["debt_0630"], V["eq_0630"] = num(last.cash), num(last.debt_total), num(last.equity)
    V["op_margin_q4_25"] = pct(q[q["quarter"] == "2025Q4"].iloc[0].op_margin, 0)
    V["gain_2026q1"] = num(780.6)


def sec3() -> None:
    ee, re_ = yf_frame("earnings_estimate"), yf_frame("revenue_estimate")
    tr, rv = yf_frame("eps_trend"), yf_frame("eps_revisions")
    zr, zl, ze = F["zacks_rev"]["value"], F["zacks_rev_range27"]["value"], F["zacks_eps"]["value"]
    rows = []
    for per, cn, zi in [("0y", "FY2026", 0), ("+1y", "FY2027", 1)]:
        rows.append([cn, yi_b(re_.loc[per, "avg"] / 1e9), f"{yi_b(re_.loc[per, 'low'] / 1e9)}–{yi_b(re_.loc[per, 'high'] / 1e9)}",
                     str(int(re_.loc[per, "numberOfAnalysts"])), pct(re_.loc[per, "growth"], 0), num(ee.loc[per, "avg"], 2),
                     f"{num(ee.loc[per, 'low'], 2)}–{num(ee.loc[per, 'high'], 2)}", str(int(ee.loc[per, "numberOfAnalysts"])),
                     yi_b(zr[zi], 1), num(ze[zi], 2)])
    ms_r, ms_e = F["ms_sales"]["value"], F["ms_eps"]["value"]
    nq = F["nq_eps28"]["value"]
    rows.append(["FY2028", f"{yi_m(ms_r[2], 0)}（MarketScreener）", "未披露", "未披露", pct(ms_r[2] / ms_r[1] - 1, 0),
                 f"{num(ms_e[2], 2)}（MarketScreener）；{num(nq['avg'], 2)}（Nasdaq）",
                 f"{num(nq['low'], 2)}–{num(nq['high'], 2)}（Nasdaq）", f"{nq['n']}（Nasdaq）", "—", "—"])
    T["cons_a"] = md_table(pd.DataFrame(rows, columns=["财年", "收入均值（亿美元）", "收入区间", "分析师数", "收入增速", "EPS 均值",
                                                       "EPS 区间", "分析师数", "Zacks 收入（亿美元）", "Zacks EPS"]))
    V["cons_r26"], V["cons_r27"] = yi_b(re_.loc["0y", "avg"] / 1e9), yi_b(re_.loc["+1y", "avg"] / 1e9)
    V["cons_r27_low"], V["cons_r27_high"] = yi_b(re_.loc["+1y", "low"] / 1e9), yi_b(re_.loc["+1y", "high"] / 1e9)
    V["cons_r27_g"] = pct(re_.loc["+1y", "growth"], 0)
    V["cons_eps27"], V["cons_eps26"] = num(ee.loc["+1y", "avg"], 2), num(ee.loc["0y", "avg"], 2)
    V["cons_n27"] = str(int(re_.loc["+1y", "numberOfAnalysts"]))
    V["cons_neps27"] = str(int(ee.loc["+1y", "numberOfAnalysts"]))
    V["cons_r28"], V["cons_r28_g"] = yi_m(ms_r[2]), pct(ms_r[2] / ms_r[1] - 1, 0)
    V["ms_eps28"], V["nq_eps28"], V["nq_n28"] = num(ms_e[2], 2), num(nq["avg"], 2), str(nq["n"])
    V["ms_ni28"] = num(F["ms_ni"]["value"][2], 1)
    # MarketScreener（S&P Global 数据）的利润、资本开支与现金流一致预期
    ebitda, capex, fcf, nd, ni = (F[k]["value"] for k in ("ms_ebitda", "ms_capex", "ms_fcf", "ms_netdebt", "ms_ni"))
    rows = []
    for i, y in enumerate(("FY2026", "FY2027", "FY2028")):
        rows.append([y, yi_m(ms_r[i], 1), yi_m(ebitda[i], 1), pct(ebitda[i] / ms_r[i], 1), yi_m(capex[i]),
                     pct(capex[i] / ms_r[i], 0), yi_m(fcf[i]), yi_m(nd[i]), yi_m(ni[i], 1), num(ms_e[i], 2)])
    T["cons_ms"] = md_table(pd.DataFrame(rows, columns=["财年", "收入（亿美元）", "调整后 EBITDA（亿美元）", "EBITDA 率",
                                                        "资本开支（亿美元）", "资本开支/收入", "自由现金流（亿美元）",
                                                        "年末净债务（亿美元）", "净利润（亿美元）", "EPS"]))
    V["ms_m26"], V["ms_m27"], V["ms_m28"] = (pct(ebitda[i] / ms_r[i], 1) for i in range(3))
    V["ms_capex26"], V["ms_capex27"], V["ms_capex28"] = (yi_m(capex[i]) for i in range(3))
    V["ms_capex_cum"] = yi_m(sum(capex))
    V["ms_nd28"] = yi_m(nd[2])
    V["ms_fcf_cum"] = yi_m(-sum(fcf))
    rows = [["Q3 2026", yi_b(re_.loc["0q", "avg"] / 1e9, 1), str(int(re_.loc["0q", "numberOfAnalysts"])), num(ee.loc["0q", "avg"], 2)],
            ["Q4 2026", yi_b(re_.loc["+1q", "avg"] / 1e9, 1), str(int(re_.loc["+1q", "numberOfAnalysts"])), num(ee.loc["+1q", "avg"], 2)]]
    T["cons_q"] = md_table(pd.DataFrame(rows, columns=["季度", "收入均值（亿美元）", "分析师数", "EPS 均值"]))
    V["h2_cons_yi"] = yi_b((re_.loc["0q", "avg"] + re_.loc["+1q", "avg"]) / 1e9, 1)
    rows = []
    for per, cn in [("0q", "Q3 2026"), ("+1q", "Q4 2026"), ("0y", "FY2026"), ("+1y", "FY2027")]:
        r = tr.loc[per]
        rows.append([cn, num(r["current"], 2), num(r["7daysAgo"], 2), num(r["30daysAgo"], 2), num(r["60daysAgo"], 2),
                     num(r["90daysAgo"], 2), f"{int(rv.loc[per, 'upLast30days'])} / {int(rv.loc[per, 'downLast30days'])}"])
    T["cons_trend"] = md_table(pd.DataFrame(rows, columns=["EPS 预期", "当前", "7 天前", "30 天前", "60 天前", "90 天前",
                                                            "近 30 天上调/下调"]))
    V["eps27_now"], V["eps27_90d"] = num(tr.loc["+1y", "current"], 2), num(tr.loc["+1y", "90daysAgo"], 2)
    pt = YF["analyst_price_targets"]
    sa = F["sa_pt"]["value"]
    n_y = int(YF["info"]["numberOfAnalystOpinions"])
    tr_, zk = F["tr_pt"]["value"], F["zacks_pt"]["value"]
    rows = [["S&P Global（经 Yahoo/yfinance，取回 2026-09-28）", str(n_y), usd(pt["mean"], 2), usd(pt["median"], 0),
             usd(pt["high"], 0), usd(pt["low"], 0)],
            ["S&P Global（经 stockanalysis.com，页面更新于 2026-09-25）", str(sa["n"]), usd(sa["avg"], 2), usd(sa["median"], 0),
             usd(sa["high"], 0), usd(sa["low"], 0)],
            ["TipRanks（近 3 个月）", str(tr_["n"]), usd(tr_["avg"], 2), "—", "—", "—"],
            ["Zacks", str(zk["n"]), usd(zk["avg"], 2), "—", "—", "—"]]
    # 两个 S&P 口径的差：目标价总和之差（均值差 × 个数）
    V["pt_sum_diff"] = num((pt["mean"] - sa["avg"]) * n_y, 0)
    V["n_pt_y"] = str(n_y)
    V["eps_q3_y"] = num(ee.loc["0q", "avg"], 2)
    V["eps_q3_z"] = re.search(r"Zacks Consensus Estimate \| (-?[\d.]+)", F["zacks_eps"]["snippet"]).group(1)
    T["cons_pt"] = md_table(pd.DataFrame(rows, columns=["来源", "目标价个数", "均值", "中位数", "最高", "最低"]))
    V["pt_mean"], V["pt_median"], V["pt_high"], V["pt_low"] = usd(pt["mean"], 1), usd(pt["median"], 0), usd(pt["high"], 0), usd(pt["low"], 0)
    V["pt_median_up"] = pct(pt["median"] / S["price"] - 1, 1, True)
    V["pt_mean_up"] = pct(pt["mean"] / S["price"] - 1, 1, True)
    V["pt_low_up"] = pct(pt["low"] / S["price"] - 1, 1, True)
    ud = yf_frame("upgrades_downgrades")
    ud.index = pd.to_datetime(ud.index)
    rec = ud[ud.index >= "2026-08-01"].copy()
    rows = [[d.date(), r.Firm, r.ToGrade, r.FromGrade if r.FromGrade else "—", r.priceTargetAction,
             usd(r.priorPriceTarget, 0) if r.priorPriceTarget else "—", usd(r.currentPriceTarget, 0)]
            for d, r in rec.iterrows()]
    T["pt_actions"] = md_table(pd.DataFrame(rows, columns=["日期", "机构", "评级", "原评级", "动作", "原目标价", "新目标价"]))
    V["pt_recent_firms"] = str(S["pt_recent_firms"])
    V["pt_q25"], V["pt_q75"] = usd(S["pt_raw"]["low"], 0), usd(S["pt_raw"]["high"], 0)
    rc = yf_frame("recommendations")
    r0 = rc.iloc[0]
    sar = F["sa_ratings"]["value"]
    tot_y = int(r0[["strongBuy", "buy", "hold", "sell", "strongSell"]].sum())
    rows = [["Yahoo（当月）", int(r0.strongBuy), int(r0.buy), int(r0.hold), int(r0.sell), int(r0.strongSell), tot_y],
            ["S&P Global（stockanalysis）", sar["strongBuy"], sar["buy"], sar["hold"], sar["sell"], sar["strongSell"], sar["n"]]]
    for i in range(1, len(rc)):
        r = rc.iloc[i]
        rows.append([f"Yahoo（{r.period}）", int(r.strongBuy), int(r.buy), int(r.hold), int(r.sell), int(r.strongSell),
                     int(r[["strongBuy", "buy", "hold", "sell", "strongSell"]].sum())])
    T["cons_rat"] = md_table(pd.DataFrame(rows, columns=["来源", "强烈买入", "买入", "持有", "卖出", "强烈卖出", "合计"]))
    V["buy_share_y"] = pct((r0.strongBuy + r0.buy) / tot_y, 0)
    V["n_rat_y"] = str(tot_y)


def sec4() -> None:
    comps = pd.read_csv(OUT / "comps.csv").set_index("ticker")
    nb = comps.loc["NBIS"]
    q = pd.read_csv(OUT / "table_quarterly.csv")
    ttm = q.tail(4)
    ev_bn = nb["ev_bn"]
    rows = [
        ["P/E（TTM，GAAP）", "不适用", f"TTM 持续经营净利润 {num(ttm['ni_cont'].sum())} 百万美元，含 ClickHouse 重估收益；剔除后为亏损"],
        ["P/E（远期）", "不适用", f"FY2026/FY2027 一致预期 EPS 为 {V['cons_eps26']} / {V['cons_eps27']}（亏损）"],
        ["PEG", "不适用", "盈利为负"],
        ["EV/EBITDA（TTM，调整后）", num(ev_bn * 1e3 / ttm["adj_ebitda"].sum()), f"TTM 调整后 EBITDA {num(ttm['adj_ebitda'].sum())} 百万美元（不含 SBC）"],
        ["EV/EBITDA（TTM，GAAP：营业利润 + 折旧）", num(nb["ev_ebitda_ttm"]), "含 SBC"],
        ["EV/Sales（TTM）", num(nb["ev_sales_ttm"]), f"TTM 收入 {num(nb['rev_ttm_bn'] * 1e3)} 百万美元"],
        ["EV/Sales（FY2026E）", num(nb["ev_sales_fy1"]), f"一致预期收入 {yi_b(nb['rev_fy1_bn'])} 亿美元"],
        ["EV/Sales（FY2027E）", num(nb["ev_sales_fy2"]), f"一致预期收入 {yi_b(nb['rev_fy2_bn'])} 亿美元"],
        ["EV/Sales（NTM）", num(nb["ev_sales_ntm"]), f"NTM = {num(nb['w_fy1'], 3)}×FY26E + {num(1 - nb['w_fy1'], 3)}×FY27E"],
        ["EV/Sales（NTM，完全稀释）", num(nb["ev_fd_sales_ntm"]), "价内可转债按已转换计股、减债；新增融资现金计入"],
        ["P/FCF（TTM）", "不适用", f"TTM 自由现金流 {num(ttm['fcf'].sum())} 百万美元"],
        ["P/B（最近季末）", num(nb["p_b"]), f"股东权益 {V['eq_0630']} 百万美元（2026-06-30）"],
    ]
    T["mult_now"] = md_table(pd.DataFrame(rows, columns=["倍数", "数值", "口径"]))
    V["mcap_bn"], V["ev_bn"] = num(nb["mcap_bn"]), num(ev_bn)
    V["mcap_fd_bn"], V["ev_fd_bn"] = num(nb["mcap_fd_bn"]), num(nb["ev_fd_bn"])
    V["shares_basic_m"], V["shares_fd_m"] = num(nb["shares_m"]), num(nb["shares_fd_m"])
    V["ev_s_fy2"], V["ev_s_ntm"], V["ev_s_ttm"], V["ev_s_fy1"] = (num(nb[k]) for k in ("ev_sales_fy2", "ev_sales_ntm",
                                                                                       "ev_sales_ttm", "ev_sales_fy1"))
    V["p_b"] = num(nb["p_b"])
    V["ntm_g"] = pct(nb["rev_growth_ntm"], 0)
    pc = pd.read_csv(OUT / "multiples_percentiles.csv").set_index("metric")
    names = {"ev_sales_ttm": "EV/Sales（TTM）", "ev_runrate": "EV/年化营收（最近一季 ×4）", "p_s_ttm": "P/S（TTM）", "p_b": "P/B"}
    rows = [[cn, str(pc.loc[m, "start"]), str(int(pc.loc[m, "n_days"])), num(pc.loc[m, "current"]), num(pc.loc[m, "p25"]),
             num(pc.loc[m, "p50"]), num(pc.loc[m, "p75"]), f"{num(pc.loc[m, 'min'])}–{num(pc.loc[m, 'max'])}",
             pct(pc.loc[m, "current_pct_rank"], 0)] for m, cn in names.items()]
    for cn in ["P/E（TTM/远期）、PEG", "EV/EBITDA", "P/FCF"]:
        rows.append([cn, "—", "—", "—", "—", "—", "—", "—", "—"])
    T["mult_hist"] = md_table(pd.DataFrame(rows, columns=["倍数", "起始日", "交易日数", "当前", "P25", "P50", "P75", "最小–最大",
                                                          "当前分位"]))
    for m in names:
        V[f"h_{m}_rank"] = pct(pc.loc[m, "current_pct_rank"], 0)
        V[f"h_{m}_p50"] = num(pc.loc[m, "p50"])
        V[f"h_{m}_cur"] = num(pc.loc[m, "current"])
    order = ["NBIS", "CRWV", "IREN", "APLD", "WULF", "CIFR", "Neocloud 中位数", "ORCL", "DOCN", "MSFT", "AMZN", "GOOGL"]
    rows = []
    for t in order:
        r = comps.loc[t]
        rows.append([t, num(r["mcap_bn"]), num(r["ev_bn"]), num(r["ev_sales_ttm"]), num(r["ev_sales_fy1"]),
                     num(r["ev_sales_fy2"]), num(r["ev_sales_ntm"]), pct(r["rev_growth_fy2"], 0),
                     num(r["ev_sales_fy2"] / (r["rev_growth_fy2"] * 100), 3) if r["rev_growth_fy2"] > 0 else "—",
                     num(r["ev_ebitda_ttm"]), pct(r["ebitda_margin_ttm"], 0), pct(r["capex_to_rev_ttm"], 0),
                     num(r["p_b"]), num(r["pe_fy2"])])
    T["peers"] = md_table(pd.DataFrame(rows, columns=["代码", "市值（十亿美元）", "EV（十亿美元）", "EV/Sales TTM", "EV/Sales FY1",
                                                      "EV/Sales FY2", "EV/Sales NTM", "FY2 收入增速", "EV/FY2 收入 ÷ FY2 增速(%)",
                                                      "EV/EBITDA TTM", "TTM EBITDA 率", "资本开支/收入 TTM", "P/B", "P/E FY2"]))
    for t in ["CRWV", "IREN"]:
        V[f"{t.lower()}_ev_s_fy2"] = num(comps.loc[t, "ev_sales_fy2"])
        V[f"{t.lower()}_g2"] = pct(comps.loc[t, "rev_growth_fy2"], 0)
    V["neo_ev_s_fy2"] = num(comps.loc["Neocloud 中位数", "ev_sales_fy2"])
    V["nbis_g2"] = pct(nb["rev_growth_fy2"], 0)
    V["crwv_ebitda_m"] = pct(comps.loc["CRWV", "ebitda_margin_ttm"], 0)
    V["crwv_net_debt"] = num(comps.loc["CRWV", "net_debt_bn"])
    V["nbis_net_debt"] = num(nb["net_debt_bn"])
    rows = [
        ["S&P 500（FactSet，2026-09-25）", "远期 12 个月 P/E", "19.2", "EPS 为负，不适用"],
        ["S&P 500（WSJ/Birinyi，2026-09-25）", "远期 12 个月 P/E", num(F["spx_fwd_pe_wsj"]["value"]), "不适用"],
        ["纳指 100（WSJ/Birinyi，2026-09-25）", "远期 12 个月 P/E", num(F["ndx_fwd_pe_wsj"]["value"]), "不适用"],
        ["QQQ（Invesco，2026-08-31）", "远期 P/E", num(F["qqq_fwd_pe"]["value"]), "不适用"],
        ["SMH（VanEck，2026-08-31）", "P/E（LTM）", num(F["smh_pe_ltm"]["value"]), "不适用"],
        ["BOTZ（Global X，2026-09-25）", "P/E（2026 日历年）", num(F["botz_pe"]["value"][1]), "不适用"],
    ]
    T["vs_index"] = md_table(pd.DataFrame(rows, columns=["基准", "口径", "基准倍数", "NBIS 同口径"]))


def sec5() -> None:
    sp = S["scenario_params"]["基础"]
    V["rf"], V["erp"], V["beta"], V["ke"] = pct(S["rf"], 2), pct(S["erp"], 2), num(S["beta"], 2), pct(S["ke"], 2)
    V["kd"], V["wacc"] = pct(S["kd_pre"], 2), pct(S["wacc"], 2)
    V["beta_bu_unlev"], V["beta_bu_lev"] = num(S["beta_bottom_up_unlev"], 3), num(S["beta_bottom_up_lev"], 2)
    rb = S["beta_regression"]
    V["beta_reg"], V["beta_blume"], V["beta_r2"], V["beta_n"] = num(rb["beta"], 2), num(rb["blume"], 2), num(rb["r2"], 2), str(rb["n"])
    V["k26"] = num(S["k26"], 2)
    V["kappa_path"] = "、".join(num(x, 2) for x in sp["kappa"])
    V["margin_path"] = "、".join(pct(x, 0) for x in sp["margin"])
    V["phi_path"] = "、".join(num(x, 2) for x in sp["phi"])
    g = [sp["rev"][i + 1] / sp["rev"][i] - 1 for i in range(2, 9)]
    V["growth_path"] = "、".join(f"{2029 + i}: {pct(x, 0)}" for i, x in enumerate(g))
    V["delta"], V["g_base"], V["nol"] = pct(sp["delta"], 1), pct(sp["g"], 1), num(sp["nol"], 1)
    V["delta_gpu4"], V["delta_gpu6"] = pct(S["delta_gpu4"], 1), pct(S["delta_gpu6"], 1)
    mix = F["ppe_mix_2025"]["value"]
    inuse = mix["server"] + mix["land_bldg"] + mix["infra"] + mix["other"]
    V["mix_server"] = pct(mix["server"] / inuse, 0)
    V["ppe_gross"], V["ppe_net"] = num(mix["gross"] / 1e3, 2), num((mix["gross"] - mix["acc_dep"]) / 1e3, 2)
    V["capex26_guide"], V["k_2026"] = num(S["capex26_guide"], 1), num(S["k_2026"], 1)
    mc = S["m_cons"]
    V["m26"], V["m27"], V["m28"] = pct(mc["2026"], 1), pct(mc["2027"], 1), pct(mc["2028"], 1)
    V["sbc26"], V["sbc_ann"] = num(S["sbc"]["2026"], 0), num(S["sbc"]["2027"], 0)
    V["cons_r28_b"] = yi_b(S["cons_r28"])
    ke_ = S["kappa_evidence"]
    V["kev_T"] = num(ke_["payback_years"], 2)
    V["kev_mlo"], V["kev_mhi"] = pct(ke_["m_low"], 0), pct(ke_["m_high"], 0)
    V["kev_acc_lo"], V["kev_acc_hi"], V["kev_cash_hi"] = num(ke_["accrual_low"], 2), num(ke_["accrual_high"], 2), num(ke_["cash_high"], 2)
    V["kev_prepay"] = pct(ke_["prepay_share"], 1)
    vc = S["vs_consensus"]
    rows = []
    for y in ("2026", "2027", "2028"):
        c = vc[y]
        rows.append([y, yi_b(c["rev_model"]), yi_b(c["rev_cons"]), yi_b(c["adj_ebitda_model"]), yi_b(c["adj_ebitda_cons"]),
                     yi_b(c["capex_model"]), yi_b(c["capex_cons"]), pct(c["capex_model"] / c["capex_cons"] - 1, 0, True)])
    T["vs_cons"] = md_table(pd.DataFrame(rows, columns=["年份", "收入：模型", "收入：一致预期", "调整后 EBITDA：模型",
                                                        "调整后 EBITDA：一致预期", "资本开支：模型", "资本开支：一致预期",
                                                        "资本开支差异"]))
    im = vc["implied"]
    V["impl_r28"], V["impl_r29"], V["base_r29"] = yi_b(im["rev2028_at_k27"]), yi_b(im["rev2029_at_k28"]), yi_b(im["rev2029_base"])
    V["capex_gap_2728"] = yi_b(vc["2027"]["capex_cons"] + vc["2028"]["capex_cons"] - vc["2027"]["capex_model"]
                               - vc["2028"]["capex_model"])
    base = S["scenarios"]["基础"]
    p = pd.read_csv(OUT / "dcf_projection_base.csv")
    rows = [[int(r.year), num(r.revenue, 2), pct(r.ebitda_margin, 0), num(r.ebitda, 2), num(r.da, 2), num(r.ebit, 2),
             num(r.tax, 2), num(r.capex, 2), num(r.d_dr, 2), num(r.fcff, 2), num(r.kappa, 2), num(r.t, 2), num(r.pv, 2)]
            for r in p.itertuples()]
    T["dcf_base"] = md_table(pd.DataFrame(rows, columns=["年份", "收入", "EBITDA 率", "EBITDA", "折旧摊销", "EBIT", "现金税",
                                                         "资本开支", "Δ递延收入", "FCFF", "κ", "折现年数", "现值"]))
    V["dcf_ev"], V["dcf_pv_exp"], V["dcf_pv_tv"] = num(base["ev"], 1), num(base["pv_explicit"], 1), num(base["pv_tv"], 1)
    V["dcf_ps"], V["dcf_up"] = usd(base["per_share"]), pct(base["upside"], 0, True)
    V["dcf_shares_m"] = num(base["shares"] / 1e6)
    V["dcf_nonop"] = num(base["non_operating_net"], 1)
    V["roic35"] = pct(base["roic_2035"], 0)
    V["rev2030"], V["rev2035"] = yi_b(base["rev_2030"]), yi_b(base["rev_2035"])
    V["cum_fcff"] = num(base["cum_fcff_2026_2029"], 1)
    V["capex26_model"] = num(p.iloc[0]["capex"], 1)


    def st(name, rl, cf, rf_):
        d = pd.read_csv(OUT / f"dcf_sensitivity_{name}.csv", index_col=0)
        d.columns = [cf(float(c)) for c in d.columns]
        d.index = [rf_(float(i)) for i in d.index]
        d = d.map(lambda x: f"{x:,.0f}")
        d.insert(0, rl, d.index)
        return md_table(d.reset_index(drop=True))

    T["s_wm"] = st("wacc_x_margin", "WACC \\ 长期 EBITDA 率", lambda c: pct(c, 0), lambda r: pct(r, 1))
    T["s_km"] = st("kappa_x_margin", "κ \\ 长期 EBITDA 率", lambda c: pct(c, 0), lambda r: num(r, 1))
    T["s_wg"] = st("wacc_x_g", "WACC \\ 永续增长", lambda c: pct(c, 1), lambda r: pct(r, 1))
    T["s_rw"] = st("revscale_x_wacc", "2029 年起收入缩放 \\ WACC", lambda c: pct(c, 1), lambda r: f"×{r:.1f}")
    for name in ("wacc_x_margin", "kappa_x_margin", "wacc_x_g", "revscale_x_wacc"):
        d = pd.read_csv(OUT / f"dcf_sensitivity_{name}.csv", index_col=0)
        d.columns = [round(float(c), 4) for c in d.columns]
        d.index = [round(float(i), 4) for i in d.index]
        SENS[name] = d
    w0 = round(S["wacc"], 4)
    km = SENS["kappa_x_margin"]
    V["s_k18"], V["s_m45"] = usd(km.loc[1.8, 0.55], 0), usd(km.loc[1.4, 0.45], 0)
    V["s_k10"], V["s_m65"] = usd(km.loc[1.0, 0.55], 0), usd(km.loc[1.4, 0.65], 0)
    V["s_k16_m60"], V["s_k12_m50"] = usd(km.loc[1.6, 0.60], 0), usd(km.loc[1.2, 0.50], 0)
    kb, k0 = S["scenario_params"]["悲观"]["kappa"][-1], sp["kappa"][-1]
    acv = F["deal_yield_q2"]["value"]
    V["bear_acv_drop"] = pct(1 - k0 / kb, 0)
    V["bear_acv_lo"], V["bear_acv_hi"] = num(acv[0] * k0 / kb * 100, 0), num(acv[1] * k0 / kb * 100, 0)
    # 长期 EBITDA 率（含 SBC）换算为不含 SBC：SBC 按 2027–2028 年的年化水平，2031 年收入
    V["lt_m_adj"] = pct(sp["margin"][5] + S["sbc"]["2028"] / 1e3 / sp["rev"][5], 0)
    rw = SENS["revscale_x_wacc"]
    V["s_rs14"], V["s_rs06"] = usd(rw.loc[1.4, w0], 0), usd(rw.loc[0.6, w0], 0)
    V["s_rs14_up"] = pct(rw.loc[1.4, w0] / rw.loc[1.0, w0] - 1, 0, True)
    V["s_rs06_up"] = pct(rw.loc[0.6, w0] / rw.loc[1.0, w0] - 1, 0, True)
    rv = S["reverse"]
    V["rev_g"], V["rev_r35"] = pct(rv["implied_growth_2029_35"], 0), yi_b(rv.get("implied_rev_2035", float("nan")))
    acv = F["deal_yield_q2"]["value"]
    # 十亿美元 ÷（百万美元/MW）= 千 MW = GW
    V["rev_gw_lo"], V["rev_gw_hi"] = num(rv["implied_rev_2035"] / acv[1], 1), num(rv["implied_rev_2035"] / acv[0], 1)
    V["base_gw_lo"], V["base_gw_hi"] = num(base["rev_2035"] / acv[1], 1), num(base["rev_2035"] / acv[0], 1)
    V["rev_gw_base12"] = num(rv["implied_rev_2035"] / F["acv_base_12m"]["value"], 1)
    V["rev_m"], V["rev_k"], V["rev_w"] = pct(rv["implied_lt_margin"], 0), num(rv["implied_lt_kappa"], 2), pct(rv["implied_wacc"], 1)
    rel = pd.DataFrame(S["relative"])
    rows = [[r.anchor, num(r.multiple, 2), num(r.implied_ev_bn, 1), usd(r.implied_price, 0),
             pct(r.implied_price / S["price"] - 1, 0, True)] for r in rel.itertuples()]
    T["rel"] = md_table(pd.DataFrame(rows, columns=["参照", "EV/FY2027 收入倍数", "隐含 EV（十亿美元）", "每股（完全稀释迭代）",
                                                    "相对现价"]))
    m = S["methods"]
    V["rel_lo"], V["rel_mid"], V["rel_hi"] = usd(m["相对估值"]["low"], 0), usd(m["相对估值"]["mid"], 0), usd(m["相对估值"]["high"], 0)
    direct = rel[rel["anchor"].isin(["CRWV EV/FY2 收入", "IREN EV/FY2 收入"])]["implied_price"]
    V["rel_direct_lo"], V["rel_direct_hi"] = usd(direct.min(), 0), usd(direct.max(), 0)
    # 管理层计划：2026 年末接入 0.8–1 GW，2027–2035 年每年部署 1 GW（计划写的是"1 GW 以上"，此处取下限）
    con = F["call_connected"]["value"]
    plan = [con[0] + 9 * 1.0, con[1] + 9 * 1.0]
    V["plan_gw35"] = f"{plan[0]:.1f}–{plan[1]:.1f}"
    lo_gw, hi_gw = rv["implied_rev_2035"] / acv[1], rv["implied_rev_2035"] / acv[0]
    V["rev_plan_lo"], V["rev_plan_hi"] = pct(lo_gw / plan[1], 0), pct(hi_gw / plan[0], 0)
    V["rev_plan_base12"] = pct(rv["implied_rev_2035"] / F["acv_base_12m"]["value"] / plan[0], 0)
    V["scale_cons_capex"] = num(S["scale_cons_capex"], 2)


def sec6_7_9() -> None:
    sc, sp = S["scenarios"], S["scenario_params"]
    rows = []
    for k in ["悲观", "基础", "乐观"]:
        r, p = sc[k], sp[k]
        g = [p["rev"][i + 1] / p["rev"][i] - 1 for i in range(1, 4)]
        rows.append([k, pct(r["prob"], 0), yi_b(p["rev"][1]), "、".join(pct(x, 0) for x in g), yi_b(r["rev_2030"]),
                     yi_b(r["rev_2035"]), pct(p["margin"][-1], 0), num(p["kappa"][-1], 1), pct(r["roic_2035"], 0),
                     f"{pct(p['g'], 1)}", usd(r["per_share"]), usd(r["per_share_floored"]),
                     pct(r["per_share_floored"] / S["price"] - 1, 0, True)])
    T["scen"] = md_table(pd.DataFrame(rows, columns=["情景", "概率", "2027 收入（亿美元）", "2028/29/30 增速", "2030 收入（亿美元）",
                                                     "2035 收入（亿美元）", "长期 EBITDA 率", "长期 κ", "2035 ROIC", "永续 g",
                                                     "每股（模型值）", "每股（有限责任下限 0）", "下限值相对现价"]))
    for k, e in [("悲观", "bear"), ("基础", "base"), ("乐观", "bull")]:
        V[f"ps_{e}"], V[f"ps_{e}_f"] = usd(sc[k]["per_share"]), usd(sc[k]["per_share_floored"])
        V[f"p_{e}"] = pct(sc[k]["prob"], 0)
        V[f"rev27_{e}"] = yi_b(sp[k]["rev"][1])
        V[f"m_{e}"], V[f"k_{e}"] = pct(sp[k]["margin"][-1], 0), num(sp[k]["kappa"][-1], 1)
        V[f"roic_{e}"] = pct(sc[k]["roic_2035"], 0)
        V[f"r30_{e}"], V[f"r35_{e}"] = yi_b(sc[k]["rev_2030"]), yi_b(sc[k]["rev_2035"])
        V[f"m27_{e}"], V[f"m28_{e}"] = pct(sp[k]["margin"][1], 0), pct(sp[k]["margin"][2], 0)
        V[f"ev_{e}"] = num(sc[k]["ev"], 1)
        # 按 Q2 新合同每 MW 年收入下限（2,000 万美元）折算的在运产能（GW）
        V[f"gw30_{e}"] = num(sc[k]["rev_2030"] / F["deal_yield_q2"]["value"][0], 1)
        V[f"gw35_{e}"] = num(sc[k]["rev_2035"] / F["deal_yield_q2"]["value"][0], 1)
    V["pw"], V["pw_up"] = usd(S["prob_weighted"]), pct(S["prob_weighted"] / S["price"] - 1, 0, True)
    m, w = S["methods"], S["weights"]
    desc = {"DCF": "中值 = 三情景概率加权（悲观按 0 计）；低/高 = 悲观/乐观情景",
            "相对估值": "NTM 口径以 EV/FY2027 收入为主：CRWV、IREN 原值与增长调整值、neocloud 中位数；中值取中位数",
            "分析师目标价": "12 个月目标价按股权成本折现；中值 = S&P Global（Yahoo）中位数，低/高 = 近 6 个月各机构最新目标价四分位"}
    rows = [[k, pct(w[k], 0), usd(m[k]["low"], 0), usd(m[k]["mid"], 0), usd(m[k]["high"], 0),
             pct(m[k]["mid"] / S["price"] - 1, 0, True), desc[k]] for k in w]
    T["methods"] = md_table(pd.DataFrame(rows, columns=["方法", "权重", "低", "中值", "高", "中值相对现价", "说明"]))
    bl = S["blend"]
    V["fair_lo"], V["fair_mid"], V["fair_hi"] = usd(bl["low"], 0), usd(bl["mid"], 0), usd(bl["high"], 0)
    V["fair_up"], V["fair_up_abs"] = pct(S["upside_mid"], 1, True), pct(abs(S["upside_mid"]), 1)
    V["pos"], V["score"] = pct(S["price_position_in_range"], 0), str(S["score"])
    V["dcf_mid"], V["pt_pv_mid"] = usd(m["DCF"]["mid"], 0), usd(S["pt_pv"]["mid"], 0)
    V["w_dcf"], V["w_rel"], V["w_pt"] = pct(w["DCF"], 0), pct(w["相对估值"], 0), pct(w["分析师目标价"], 0)
    rb = pd.read_csv(OUT / "score_robustness.csv", index_col=0)
    rows = [[i, usd(r.dcf_pw, 0), usd(r.blend_mid, 0), pct(r.upside, 1, True), str(int(r.score))] for i, r in rb.iterrows()]
    T["robust"] = md_table(pd.DataFrame(rows, columns=["变体（其余不变）", "DCF 概率加权", "综合中值", "相对现价", "分数"]))
    V["score_min"], V["score_max"] = str(int(rb["score"].min())), str(int(rb["score"].max()))
    g4 = rb.loc[[i for i in rb.index if i.startswith("GPU 经济寿命 4 年")][0]]
    V["score_gpu4"], V["mid_gpu4"] = str(int(g4.score)), usd(g4.blend_mid, 0)
    sv = rb.loc[[i for i in rb.index if i.startswith("基础情景规模对齐")][0]]
    V["score_scale"], V["mid_scale"], V["up_scale"] = str(int(sv.score)), usd(sv.blend_mid, 0), pct(sv.upside, 1, True)
    wl = rb.loc["WACC −2pp"]
    V["mid_wacc_lo"], V["up_wacc_lo"] = usd(wl.blend_mid, 0), pct(wl.upside, 1, True)
    ch = S["clickhouse_upside_per_share"]
    V["ch_lo"], V["ch_hi"] = usd(min(ch.values()), 0), usd(max(ch.values()), 0)


def market() -> None:
    h = pd.read_csv(INP / "yf/hist_NBIS.csv", parse_dates=["date"]).set_index("date")["Close"]
    V["price"] = usd(S["price"], 2)
    V["ytd"] = pct(h.loc["2026-09-25"] / h.loc[:"2025-12-31"].iloc[-1] - 1, 0, True)
    w = h.loc["2025-09-26":"2026-09-25"]
    V["hi52"], V["lo52"] = usd(w.max(), 2), usd(w.min(), 2)
    V["hi52_d"], V["lo52_d"] = str(w.idxmax().date()), str(w.idxmin().date())
    V["er_move"] = pct(h.loc["2026-08-12"] / h.loc["2026-08-11"] - 1, 0, True)
    V["relist_px"] = usd(h.iloc[0], 2)
    V["since_relist"] = pct(h.loc["2026-09-25"] / h.iloc[0] - 1, 0, True)
    r = h.pct_change().dropna()
    V["vol_1y"] = pct(r[r.index >= "2025-09-26"].std() * np.sqrt(252), 0)
    V["n_manifest"] = str(len(json.loads((INP / "MANIFEST.json").read_text())))
    V["n_facts"] = str(len(F))
    V["ust10"] = pct(S["rf"], 2)
    V["shares_0630_m"] = num(cap.SHARES_0630 / 1e6, 2)
    V["warrant_m"] = num(cap.NVDA_WARRANT / 1e6, 2)
    V["exch_m"] = num(cap.EXCHANGE_SHARES_AUG / 1e6, 1)
    d = cap.diluted(S["price"])
    V["itm_add_m"] = num(d["added_shares"] / 1e6, 1)
    V["conv_face_total"] = num(sum(n.original_m for n in cap.NOTES) / 1e3, 2)
    rows = [[n.name, num(n.original_m, 0), f"{n.accrete_to:.2f}", usd(n.conv_price, 2), num(n.shares / 1e6, 2),
             "价内" if S["price"] > n.conv_price else "价外"] for n in cap.NOTES]
    T["notes"] = md_table(pd.DataFrame(rows, columns=["可转债", "原始本金（百万美元）", "到期本金倍数", "转换价", "转换股数（百万）",
                                                      f"@{usd(S['price'], 2)}"]))


def fact(key: str, fmt: str) -> str:
    v = F[key]["value"]
    one = {"yi": lambda x: f"{x * 10:,.0f}", "yi_m": lambda x: f"{x / 100:,.0f}", "pct": lambda x: f"{x * 100:.1f}%".replace(".0%", "%"),
           "x": lambda x: f"{x:.1f}", "raw": lambda x: f"{x:g}" if isinstance(x, float) else str(x)}[fmt]
    if isinstance(v, list):
        parts = [one(x) for x in v]
        return "–".join(parts) if len(parts) == 2 and fmt in ("yi", "raw") else "、".join(parts)
    return one(v)


def render_text() -> tuple[str, list[str]]:
    """模板 → 报告正文（不写盘）；返回正文与缺失的名字。"""
    tpl = TEMPLATE.read_text()
    missing: list[str] = []

    def sub(mo):
        key = mo.group(1)
        if key.startswith("F:"):
            k, _, fmt = key[2:].partition("|")
            if k not in F:
                missing.append(key)
                return mo.group(0)
            return fact(k, fmt or "raw")
        if key.startswith("S:"):
            return F[key[2:]]["source"] if key[2:] in F else (missing.append(key) or mo.group(0))
        if key.startswith("T:"):
            return T[key[2:]] if key[2:] in T else (missing.append(key) or mo.group(0))
        return V[key] if key in V else (missing.append(key) or mo.group(0))

    return re.sub(r"\{\{([^{}]+)\}\}", sub, tpl), missing


def render() -> None:
    out, missing = render_text()
    if missing:
        sys.exit(f"模板引用了未定义的名字：{sorted(set(missing))}")
    REPORT.write_text(out)
    print(f"写出 {REPORT.relative_to(ROOT)}（{len(out):,} 字符；标量 {len(V)}，表格 {len(T)}）")


def build() -> None:
    market(); sec1(); sec2(); sec3(); sec4(); sec5(); sec6_7_9()


def main() -> None:
    build()
    if "--list" in sys.argv:
        for k in sorted(V):
            print(k, "=", V[k])
        print(sorted(T))
        return
    render()


if __name__ == "__main__":
    main()
