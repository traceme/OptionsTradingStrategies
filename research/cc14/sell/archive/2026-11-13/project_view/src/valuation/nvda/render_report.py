"""把 outputs/ 与 inputs/ 里的数字填进报告模板，生成 research/valuation/NVDA_估值分析_2026-09-28.md。

模板 src/valuation/nvda/report_template.md 用 {{名字}} 引用标量、{{T:名字}} 引用表格；缺任何一个名字即报错退出。
报告里的每个数字都来自本脚本读取的文件，模板本身不写数字（日期、口径说明与引文除外）。
用法（项目根目录）：python3 -W ignore src/valuation/nvda/render_report.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
TEMPLATE = Path(__file__).resolve().parent / "report_template.md"
REPORT = ROOT / "research/valuation/NVDA_估值分析_2026-09-28.md"

S = json.loads((OUT / "valuation_summary.json").read_text())
F = {f["key"]: f for f in json.loads((INP / "web_facts.json").read_text())["facts"]}
YF = json.loads((INP / "yf/NVDA.json").read_text())
V: dict[str, str] = {}
T: dict[str, str] = {}


# ---------- 格式 ----------
def yi(x_usd_m: float, d: int = 0) -> str:
    """百万美元 → 亿美元"""
    return f"{x_usd_m / 100:,.{d}f}"


def bn2yi(x_bn: float, d: int = 0) -> str:
    return f"{x_bn * 10:,.{d}f}"


def pct(x: float, d: int = 1, sign: bool = False) -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    return f"{x * 100:+.{d}f}%" if sign else f"{x * 100:.{d}f}%"


def num(x: float, d: int = 1) -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    return f"{x:,.{d}f}"


def usd(x: float, d: int = 1) -> str:
    return f"${x:,.{d}f}"


def md_table(df: pd.DataFrame, align: str | None = None) -> str:
    cols = list(df.columns)
    head = "| " + " | ".join(str(c) for c in cols) + " |"
    sep = "|" + "|".join(["---"] * len(cols)) + "|" if align is None else align
    body = ["| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([head, sep] + body)


def yf_frame(k: str) -> pd.DataFrame:
    o = YF[k]
    return pd.DataFrame(o["data"], index=o["index"], columns=o["columns"])


# ---------- 第 1 节：收入构成 ----------
def sec1() -> None:
    sg = pd.read_csv(OUT / "segments.csv")
    g = lambda item, per: sg[(sg["item"] == item) & (sg["period"] == per)].iloc[0]
    rows = []
    for item, cn in [("Data Center", "数据中心"), ("Hyperscale", "　其中：超大规模云"),
                     ("AI Clouds, Industrial, & Enterprise", "　其中：AI 云/工业/企业（ACIE）"),
                     ("Edge Computing", "边缘计算（游戏、专业视觉、汽车、机器人、PC 等）"), ("Total", "合计")]:
        a, b = g(item, "Q2 FY27"), g(item, "Q2 FY26（重述）")
        rows.append([cn, yi(a.revenue_m, 0), pct(a.share), yi(b.revenue_m, 0), pct(b.share),
                     pct(a.revenue_m / b.revenue_m - 1, 0, True)])
    T["seg_platform"] = md_table(pd.DataFrame(rows, columns=["市场平台", "Q2 FY27（亿美元）", "占比", "Q2 FY26（亿美元，重述）",
                                                              "占比", "同比"]))
    rows = []
    for item, cn in [("Compute & Networking", "计算与网络"), ("Graphics", "图形")]:
        a = g(item, "Q2 FY27")
        rows.append([cn, yi(a.revenue_m, 0), pct(a.share)])
    T["seg_report"] = md_table(pd.DataFrame(rows, columns=["报告分部", "Q2 FY27（亿美元）", "占比"]))
    fy = sg[sg["period"] == "FY2026"]
    V["fy26_dc_share"] = pct(fy[fy["item"] == "Data Center"]["share"].iloc[0])
    V["fy26_gaming_share"] = pct(fy[fy["item"] == "Gaming"]["share"].iloc[0])
    comp, net = g("Data Center compute", "Q1 FY27").revenue_m, g("Data Center networking", "Q1 FY27").revenue_m
    tot_q1 = g("Total", "Q1 FY27（重述）").revenue_m
    V["q1_compute_yi"], V["q1_network_yi"] = yi(comp), yi(net)
    V["q1_network_share_dc"] = pct(net / (comp + net))
    V["q2_dc_share"] = pct(g("Data Center", "Q2 FY27").share)
    V["q2_hyper_share_dc"] = pct(g("Hyperscale", "Q2 FY27").revenue_m / g("Data Center", "Q2 FY27").revenue_m)
    V["q2_hyper_share_tot"] = pct(g("Hyperscale", "Q2 FY27").share)
    V["q2_acie_share_tot"] = pct(g("AI Clouds, Industrial, & Enterprise", "Q2 FY27").share)
    V["q2_edge_share"] = pct(g("Edge Computing", "Q2 FY27").share)
    V["q2_acie_yoy"] = pct(g("AI Clouds, Industrial, & Enterprise", "Q2 FY27").revenue_m
                           / g("AI Clouds, Industrial, & Enterprise", "Q2 FY26（重述）").revenue_m - 1, 0)
    for item, key in [("geo:United States", "us"), ("geo:Taiwan", "tw"), ("geo:China (including Hong Kong)", "cn"),
                      ("geo:Other", "oth")]:
        r = g(item, "Q2 FY27")
        V[f"geo_{key}_yi"], V[f"geo_{key}_share"] = yi(r.revenue_m), pct(r.share)


# ---------- 第 2 节：财务表 ----------
def sec2() -> None:
    tq = pd.read_csv(OUT / "table_quarterly.csv")
    ta = pd.read_csv(OUT / "table_annual.csv")
    cols = [("label", "指标 \\ 财季")]
    rows = {
        "收入（亿美元）": lambda r: yi(r.revenue_m),
        "收入同比": lambda r: pct(r.rev_yoy, 0),
        "收入环比": lambda r: pct(r.rev_qoq, 0),
        "GAAP 毛利率": lambda r: pct(r.gross_margin),
        "GAAP 营业利润率": lambda r: pct(r.op_margin),
        "GAAP 净利润（亿美元）": lambda r: yi(r.net_income_m),
        "　其中股权投资净收益（税前，亿美元）": lambda r: yi(r.equity_gain_m, 1),
        "GAAP 稀释 EPS（美元）": lambda r: num(r.eps_gaap_diluted, 2),
        "非 GAAP EPS，当期披露口径（美元）": lambda r: num(r.nongaap_eps_as_reported, 2) + ("ᵃ" if "旧" in r.nongaap_basis else ""),
        "非 GAAP EPS，新口径含 SBC（美元）": lambda r: num(r.nongaap_eps_new_basis, 2),
        "经营现金流（亿美元）": lambda r: yi(r.ocf_m),
        "资本开支（亿美元）": lambda r: yi(r.capex_m, 1),
        "自由现金流，公司口径（亿美元）": lambda r: yi(r.fcf_company_m),
        "FCF / 收入": lambda r: pct(r.fcf_margin, 0),
        "ROE（TTM 净利润 / 5 季末均值权益）": lambda r: pct(r.roe_ttm, 0),
        "股东权益（亿美元）": lambda r: yi(r.equity_m),
    }
    data = {"指标": list(rows)}
    for r in tq.itertuples():
        data[r.label] = [f(r) for f in rows.values()]
    T["fin_quarterly"] = md_table(pd.DataFrame(data))
    rows = {
        "收入（亿美元）": lambda r: yi(r.revenue_m),
        "收入增速": lambda r: pct(r.rev_growth, 0),
        "GAAP 毛利率": lambda r: pct(r.gross_margin),
        "GAAP 营业利润率": lambda r: pct(r.op_margin),
        "GAAP 净利润（亿美元）": lambda r: yi(r.net_income_m),
        "经营现金流（亿美元）": lambda r: yi(r.ocf_m),
        "资本开支（亿美元）": lambda r: yi(r.capex_m, 1),
        "FCF = 经营现金流 − 资本开支（亿美元）": lambda r: yi(r.fcf_simple_m),
        "SBC（亿美元）": lambda r: yi(r.sbc_m, 1),
        "ROE（净利润 / 期初期末均值权益）": lambda r: pct(r.roe, 0),
    }
    data = {"指标": list(rows)}
    for r in ta.itertuples():
        data[r.period] = [f(r) for f in rows.values()]
    T["fin_annual"] = md_table(pd.DataFrame(data))
    last = tq.iloc[-1]
    V["q2_cash_debtsec_yi"] = yi(last.cash_debtsec_m)
    V["q2_debt_yi"] = yi(last.debt_m)
    V["q2_equity_yi"] = yi(last.equity_m)
    V["q2_ar_yi"], V["q2_inv_yi"] = yi(last.receivables_m), yi(last.inventory_m)
    V["ttm_eq_gain_yi"] = yi(tq["equity_gain_m"].iloc[-4:].sum())
    V["ttm_ni_yi"] = yi(tq["net_income_m"].iloc[-4:].sum())
    V["eq_gain_share_ttm"] = pct(tq["equity_gain_m"].iloc[-4:].sum() * 0.84 / tq["net_income_m"].iloc[-4:].sum())
    V["roe_ttm"] = pct(last.roe_ttm, 0)
    V["roe_ttm_ex"] = pct(last.roe_ttm_ex_gain, 0)
    V["fcf_ttm_company_yi"] = yi(tq["fcf_company_m"].iloc[-4:].sum())
    a = ta.set_index("period")
    V["rev_cagr_3y"] = pct((a.loc["FY2026", "revenue_m"] / a.loc["FY2023", "revenue_m"]) ** (1 / 3) - 1, 0)
    V["ni_cagr_3y"] = pct((a.loc["FY2026", "net_income_m"] / a.loc["FY2023", "net_income_m"]) ** (1 / 3) - 1, 0)
    V["rev_fy26_yi"] = yi(a.loc["FY2026", "revenue_m"])
    V["rev_ttm_yi"] = yi(ta.iloc[-1].revenue_m)
    V["gm_fy26"], V["gm_fy25"] = pct(a.loc["FY2026", "gross_margin"]), pct(a.loc["FY2025", "gross_margin"])
    for k in ["Q3 FY25", "Q2 FY27"]:
        r = tq[tq["label"] == k].iloc[0]
        V[f"opm_{k[:2].lower()}{k[-2:]}"] = pct(r.op_margin)


# ---------- 第 3 节：一致预期 ----------
def sec3() -> None:
    ee, re_ = yf_frame("earnings_estimate"), yf_frame("revenue_estimate")
    tr, rv = yf_frame("eps_trend"), yf_frame("eps_revisions")
    zn, z90 = F["zacks_eps_now"]["value"], F["zacks_eps_90d"]["value"]
    rows = [
        ["FY2027（截至 2027-01-31）", bn2yi(re_.loc["0y", "avg"] / 1e9), f"{int(re_.loc['0y', 'numberOfAnalysts'])}",
         pct(re_.loc["0y", "growth"], 1), num(ee.loc["0y", "avg"], 2),
         f"{num(ee.loc['0y', 'low'], 2)}–{num(ee.loc['0y', 'high'], 2)}", f"{int(ee.loc['0y', 'numberOfAnalysts'])}",
         pct(ee.loc["0y", "growth"], 1) + "ᵇ", bn2yi(F["zacks_fy27_rev"]["value"]), num(zn[2], 2)],
        ["FY2028（截至 2028-01-30）", bn2yi(re_.loc["+1y", "avg"] / 1e9), f"{int(re_.loc['+1y', 'numberOfAnalysts'])}",
         pct(re_.loc["+1y", "growth"], 1), num(ee.loc["+1y", "avg"], 2),
         f"{num(ee.loc['+1y', 'low'], 2)}–{num(ee.loc['+1y', 'high'], 2)}", f"{int(ee.loc['+1y', 'numberOfAnalysts'])}",
         pct(ee.loc["+1y", "growth"], 1), bn2yi(F["zacks_fy28_rev"]["value"]), num(zn[3], 2)],
    ]
    T["cons_annual"] = md_table(pd.DataFrame(rows, columns=[
        "财年", "收入均值（亿美元）", "分析师数", "收入增速", "EPS 均值（美元）", "EPS 区间", "分析师数", "EPS 增速",
        "Zacks 收入（亿美元）", "Zacks EPS"]))
    V["fy28_rev_low_yi"] = bn2yi(re_.loc["+1y", "low"] / 1e9)
    V["fy28_rev_high_yi"] = bn2yi(re_.loc["+1y", "high"] / 1e9)
    V["fy28_eps_cons"] = num(ee.loc["+1y", "avg"], 2)
    V["fy27_eps_cons"] = num(ee.loc["0y", "avg"], 2)
    V["fy27_rev_cons_yi"] = bn2yi(re_.loc["0y", "avg"] / 1e9)
    V["fy28_rev_cons_yi"] = bn2yi(re_.loc["+1y", "avg"] / 1e9)
    V["fy28_eps_growth"] = pct(ee.loc["+1y", "growth"], 1)
    V["fy28_rev_growth"] = pct(re_.loc["+1y", "growth"], 1)
    V["fy29_eps_nq"] = num(F["nq_fy29_eps"]["value"], 2)
    V["fy30_eps_nq"] = num(F["nq_fy30_eps"]["value"], 2)
    V["fy29_eps_growth_vs_sp"] = pct(F["nq_fy29_eps"]["value"] / ee.loc["+1y", "avg"] - 1, 0)
    V["fy29_eps_growth_vs_zk"] = pct(F["nq_fy29_eps"]["value"] / zn[3] - 1, 0)
    V["bofa_fy29"] = num(F["bofa_fy29_eps"]["value"], 2)
    # 季度
    rows = [["Q3 FY27（截至 2026-10-25）", bn2yi(re_.loc["0q", "avg"] / 1e9, 0), f"{int(re_.loc['0q', 'numberOfAnalysts'])}",
             num(ee.loc["0q", "avg"], 2), f"{int(ee.loc['0q', 'numberOfAnalysts'])}",
             f"收入 {F['sec_q3_guide']['value'] * 10:,.0f} 亿美元 ±2%，毛利率 74.0% ±0.5pt（新闻稿）"],
            ["Q4 FY27（截至 2027-01-31，14 周）", bn2yi(re_.loc["+1q", "avg"] / 1e9, 0), f"{int(re_.loc['+1q', 'numberOfAnalysts'])}",
             num(ee.loc["+1q", "avg"], 2), f"{int(ee.loc['+1q', 'numberOfAnalysts'])}", "未给季度指引；电话会称毛利率 Q4 见底于 71%–72%"]]
    T["cons_quarterly"] = md_table(pd.DataFrame(rows, columns=["财季", "收入均值（亿美元）", "分析师数", "EPS 均值", "分析师数",
                                                                "公司指引"]))
    # 修正趋势
    rows = []
    for per, cn, zi in [("0q", "Q3 FY27", 0), ("+1q", "Q4 FY27", 1), ("0y", "FY2027", 2), ("+1y", "FY2028", 3)]:
        r = tr.loc[per]
        rows.append([cn, num(r["current"], 2), num(r["7daysAgo"], 2), num(r["30daysAgo"], 2), num(r["60daysAgo"], 2),
                     num(r["90daysAgo"], 2), pct(r["current"] / r["90daysAgo"] - 1, 1, True),
                     f"{int(rv.loc[per, 'upLast30days'])} / {int(rv.loc[per, 'downLast30days'])}",
                     f"{num(zn[zi], 2)} / {num(z90[zi], 2)}（{pct(zn[zi] / z90[zi] - 1, 1, True)}）"])
    T["cons_trend"] = md_table(pd.DataFrame(rows, columns=["EPS 预期", "当前", "7 天前", "30 天前", "60 天前", "90 天前",
                                                            "90 天变化", "近 30 天上调/下调家数", "Zacks 当前 / 90 天前"]))
    V["fy28_eps_rev_90d"] = pct(tr.loc["+1y", "current"] / tr.loc["+1y", "90daysAgo"] - 1, 1, True)
    V["fy27_eps_rev_90d"] = pct(tr.loc["0y", "current"] / tr.loc["0y", "90daysAgo"] - 1, 1, True)
    V["fy28_up30"], V["fy28_dn30"] = str(int(rv.loc["+1y", "upLast30days"])), str(int(rv.loc["+1y", "downLast30days"]))
    # 目标价
    sa, mb, trp = F["sa_price_targets"]["value"], F["mb_price_target"]["value"], F["tr_price_target"]["value"]
    pt = YF["analyst_price_targets"]
    rows = [["S&P Global（经 stockanalysis.com；Yahoo 同值）", "2026-09-21", sa["n"], usd(sa["avg"]), usd(sa["median"], 0),
             usd(sa["high"], 0), usd(sa["low"], 0), "12 个月"],
            ["MarketBeat", "2026-09-28", mb["n"], usd(mb["avg"], 2), "—", usd(mb["high"], 0), usd(mb["low"], 0), "12 个月窗口"],
            ["TipRanks", "取回日 2026-09-28", trp["n"], usd(trp["avg"], 2), "—", usd(trp["high"], 0), usd(trp["low"], 0),
             "近 3 个月窗口"]]
    T["cons_pt"] = md_table(pd.DataFrame(rows, columns=["来源", "数据日期", "目标价个数", "均值", "中位数", "最高", "最低", "口径"]))
    V["pt_mean"], V["pt_median"] = usd(pt["mean"]), usd(pt["median"], 0)
    V["pt_high"], V["pt_low"] = usd(pt["high"], 0), usd(pt["low"], 0)
    V["pt_mean_up"] = pct(pt["mean"] / S["price"] - 1, 1, True)
    V["pt_median_up"] = pct(pt["median"] / S["price"] - 1, 1, True)
    V["pt_low_up"] = pct(pt["low"] / S["price"] - 1, 1, True)
    ud = yf_frame("upgrades_downgrades")
    ud.index = pd.to_datetime(ud.index)
    post = ud[(ud.index >= "2026-08-26") & (ud["currentPriceTarget"] > 0)].sort_index().groupby("Firm").tail(1)
    raised = ud[(ud.index >= "2026-08-26") & (ud["priceTargetAction"] == "Raises")]
    V["pt_post_n"] = str(len(post))
    V["pt_post_median"] = usd(post["currentPriceTarget"].median(), 0)
    V["pt_post_q25"] = usd(post["currentPriceTarget"].quantile(0.25), 1)
    V["pt_post_q75"] = usd(post["currentPriceTarget"].quantile(0.75), 0)
    V["pt_raised_n"] = str(len(raised))
    V["pt_raise_median"] = pct((raised["currentPriceTarget"] / raised["priorPriceTarget"] - 1).median(), 1, True)
    V["pt_recent_firms"] = str(S["pt_recent_firms"])
    V["pt_q25_recent"], V["pt_q75_recent"] = usd(S["pt_raw"]["low"], 0), usd(S["pt_raw"]["high"], 0)
    # 评级
    r = F["sa_ratings"]["value"]
    r0 = F["sa_ratings_oct25"]["value"]
    n = r["n"]
    buy = r["strongBuy"] + r["buy"]
    rows = [["S&P Global（stockanalysis，2026-09-21）", r["strongBuy"], r["buy"], r["hold"], r["sell"], r["strongSell"], n,
             f"买入类 {pct(buy / n)}，持有 {pct(r['hold'] / n)}，卖出类 {pct((r['sell'] + r['strongSell']) / n)}"],
            ["同上，2025-10-31", r0["strongBuy"], r0["buy"], r0["hold"], r0["sell"], r0["strongSell"], r0["n"], "近 12 个月结构基本不变"]]
    T["cons_ratings"] = md_table(pd.DataFrame(rows, columns=["来源", "强烈买入", "买入", "持有", "卖出", "强烈卖出", "合计", "占比"]))
    V["buy_share"] = pct(buy / n)
    V["zacks_abr"] = num(F["zacks_abr"]["value"], 2)


# ---------- 第 4 节：相对估值 ----------
def sec4() -> None:
    comps = pd.read_csv(OUT / "comps.csv").set_index("ticker")
    nv = comps.loc["NVDA"]
    tq = pd.read_csv(OUT / "table_quarterly.csv")
    eps_gaap_ttm = tq["eps_gaap_diluted"].iloc[-4:].sum()
    ng = pd.read_csv(OUT / "fin_nongaap.csv")
    # 非 GAAP TTM：Q4 FY26、Q1 FY27、Q2 FY27 新口径 + Q3 FY26 旧口径（新口径尚未披露）
    ng_new = ng[ng["basis"].str.contains("新")].set_index("label")["nongaap_eps"]
    ng_old = ng[~ng["basis"].str.contains("新")].set_index("label")["nongaap_eps"]
    ng_ttm = ng_new["Q4 FY26"] + ng_new["Q1 FY27"] + ng_new["Q2 FY27"] + ng_old["Q3 FY26"]
    ev_bn = nv["ev_bn"]
    price = S["price"]
    rows = [
        ["P/E（TTM，GAAP）", num(price / eps_gaap_ttm), f"价格 ÷ 近四季 GAAP 稀释 EPS 之和 {num(eps_gaap_ttm, 2)}；含股权投资收益"],
        ["P/E（TTM，非 GAAP）", num(price / ng_ttm), f"价格 ÷ {num(ng_ttm, 2)}（Q3 FY26 为旧口径不含 SBC，其余为新口径）"],
        ["P/E（FY2027E）", num(nv["pe_fy1"]), f"一致预期 EPS {num(nv['eps_fy1'], 2)}"],
        ["P/E（FY2028E）", num(nv["pe_fy2"]), f"一致预期 EPS {num(nv['eps_fy2'], 2)}"],
        ["P/E（NTM，混合）", num(nv["pe_ntm"]), f"NTM EPS = {num(nv['w_fy1'], 3)}×FY27E + {num(1 - nv['w_fy1'], 3)}×FY28E = {num(S['ntm_eps'], 2)}"],
        ["PEG（NTM P/E ÷ FY28E EPS 增速）", num(nv["peg_ntm"], 2), f"FY28E EPS 增速 {pct(nv['eps_growth_fy2'])}；只反映一年增速，见正文"],
        ["PEG（NTM P/E ÷ FY26→FY29E EPS 年化增速）", num(nv["pe_ntm"] / (100 * ((F['nq_fy29_eps']['value'] / YF_frame_eps0()) ** (1 / 3) - 1)), 2),
         f"FY26 非 GAAP EPS {num(YF_frame_eps0(), 2)}（旧口径）→ FY29E {num(F['nq_fy29_eps']['value'], 2)}（Zacks，7 位分析师）"],
        ["EV/EBITDA（TTM）", num(nv["ev_ebitda_ttm"]), "EBITDA = GAAP 营业利润 + 折旧摊销"],
        ["EV/Sales（TTM）", num(nv["ev_sales_ttm"]), ""],
        ["EV/Sales（NTM）", num(nv["ev_sales_ntm"]), "NTM 收入按同一权重混合 FY27E/FY28E"],
        ["P/FCF（TTM）", num(nv["p_fcf_ttm"]), "FCF = 经营现金流 − 资本开支；Q2 FY27 营运资本占用大"],
        ["P/B（最近季末）", num(nv["p_b"]), f"权益 {yi(tq['equity_m'].iloc[-1])} 亿美元（2026-07-26）"],
        ["股息率 / FCF 收益率（TTM）", f"{pct(YF['info']['dividendRate'] / price, 2)} / {pct(1 / nv['p_fcf_ttm'], 2)}",
         f"年化股息 {num(YF['info']['dividendRate'], 2)} 美元（季度 {num(YF['info']['dividendRate'] / 4, 2)}）"],
    ]
    T["mult_now"] = md_table(pd.DataFrame(rows, columns=["倍数", "数值", "口径"]))
    V["pe_ttm_gaap"], V["pe_ttm_ng"] = num(price / eps_gaap_ttm), num(price / ng_ttm)
    V["pe_fy1"], V["pe_fy2"], V["pe_ntm"] = num(nv["pe_fy1"]), num(nv["pe_fy2"]), num(nv["pe_ntm"])
    V["peg1"] = num(nv["peg_ntm"], 2)
    V["ev_ebitda"], V["ev_sales_ttm"], V["ev_sales_ntm"] = num(nv["ev_ebitda_ttm"]), num(nv["ev_sales_ttm"]), num(nv["ev_sales_ntm"])
    V["p_fcf"], V["p_b"] = num(nv["p_fcf_ttm"]), num(nv["p_b"])
    V["mcap_wanyi"] = f"{nv['mcap_bn'] / 1e3:.2f}"
    V["ev_wanyi"] = f"{ev_bn / 1e3:.2f}"
    V["ntm_eps"] = num(S["ntm_eps"], 2)
    # 历史分位
    pc = pd.read_csv(OUT / "multiples_percentiles.csv")
    names = {"pe_ttm": "P/E（TTM，GAAP）", "ev_ebitda_ttm": "EV/EBITDA（TTM）", "ev_sales_ttm": "EV/Sales（TTM）",
             "p_fcf_ttm": "P/FCF（TTM）", "p_b": "P/B", "p_s_ttm": "P/S（TTM）"}
    rows = []
    for m, cn in names.items():
        a = pc[(pc["metric"] == m) & (pc["window"] == "10y")].iloc[0]
        b = pc[(pc["metric"] == m) & (pc["window"] == "5y")].iloc[0]
        rows.append([cn, num(a["current"]), num(a["p25"]), num(a["p50"]), num(a["p75"]), f"{num(a['min'])}–{num(a['max'])}",
                     pct(a["current_pct_rank"], 0), f"{num(b['p25'])} / {num(b['p50'])} / {num(b['p75'])}",
                     pct(b["current_pct_rank"], 0)])
    rows.append(["P/E（远期 NTM）", num(nv["pe_ntm"]), "—", "—", "—", "—", "—", "—", "—"])
    rows.append(["PEG", num(nv["peg_ntm"], 2), "—", "—", "—", "—", "—", "—", "—"])
    T["mult_hist"] = md_table(pd.DataFrame(rows, columns=[
        "倍数", "当前（2026-09-25）", "10 年 P25", "10 年 P50", "10 年 P75", "10 年最小–最大", "当前在 10 年中的分位",
        "5 年 P25 / P50 / P75", "当前在 5 年中的分位"]))
    for m in names:
        a = pc[(pc["metric"] == m) & (pc["window"] == "10y")].iloc[0]
        V[f"h10_{m}_rank"] = pct(a["current_pct_rank"], 0)
        V[f"h10_{m}_p50"] = num(a["p50"])
        V[f"h5_{m}_rank"] = pct(pc[(pc["metric"] == m) & (pc["window"] == "5y")].iloc[0]["current_pct_rank"], 0)
    V["n_days_10y"] = str(int(pc[(pc["metric"] == "pe_ttm") & (pc["window"] == "10y")].iloc[0]["n_days"]))
    V["h10_pe_ttm_gaap_cur"] = num(pc[(pc["metric"] == "pe_ttm") & (pc["window"] == "10y")].iloc[0]["current"])
    fz = F["zacks_fwd_pe_now_and_5y_median"]["value"]
    V["zacks_fwd_now"], V["zacks_fwd_5y"] = num(fz[0]), num(fz[1])
    # 同业
    order = ["NVDA", "AVGO", "AMD", "TSM", "MU", "MRVL", "ARM", "AI 半导体中位数", "GOOGL", "MSFT"]
    rows = []
    for t in order:
        r = comps.loc[t]
        rows.append([t, f"{r['mcap_bn']:,.0f}", num(r["pe_ttm"]),
                     num(r["pe_ntm"]), num(r["pe_fy2"]), pct(r["eps_growth_fy2"], 0), num(r["peg_ntm"], 2),
                     num(r["ev_ebitda_ttm"]), num(r["ev_sales_ttm"]), num(r["ev_sales_ntm"]), num(r["p_fcf_ttm"]),
                     num(r["p_b"]), pct(r["op_margin_ttm"], 0), pct(r["rev_growth_fy2"], 0)])
    T["peers"] = md_table(pd.DataFrame(rows, columns=[
        "代码", "市值（十亿美元）", "P/E TTM", "P/E NTM", "P/E FY2", "FY2 EPS 增速", "PEG", "EV/EBITDA TTM",
        "EV/Sales TTM", "EV/Sales NTM", "P/FCF TTM", "P/B", "TTM 营业利润率", "FY2 收入增速"]))
    med = comps.loc["AI 半导体中位数"]
    V["peer_med_pe_ntm"], V["peer_med_peg"] = num(med["pe_ntm"]), num(med["peg_ntm"], 2)
    V["avgo_pe_ntm"], V["tsm_pe_ntm"] = num(comps.loc["AVGO", "pe_ntm"]), num(comps.loc["TSM", "pe_ntm"])
    V["nvda_vs_peer_pe_ntm"] = pct(nv["pe_ntm"] / med["pe_ntm"] - 1, 0, True)
    V["nvda_vs_avgo_pe_ntm"] = pct(nv["pe_ntm"] / comps.loc["AVGO", "pe_ntm"] - 1, 0, True)
    V["nvda_opm"], V["peer_med_opm"] = pct(nv["op_margin_ttm"], 0), pct(med["op_margin_ttm"], 0)
    # 指数与 ETF
    spx, itp = F["spx_fwd_pe"]["value"], F["it_fwd_pe"]["value"]
    semis = F["spx_semis_fwd_pe_yardeni"]["value"]
    rows = [
        ["S&P 500（FactSet）", "远期 12 个月 P/E", num(spx), num(nv["pe_ntm"]), pct(nv["pe_ntm"] / spx - 1, 0, True),
         f"5 年均值 {num(F['spx_fwd_pe_5y']['value'])}，10 年均值 {num(F['spx_fwd_pe_10y']['value'])}"],
        ["S&P 500（FactSet）", "TTM P/E", num(F["spx_ttm_pe"]["value"]), V["pe_ttm_gaap"],
         pct(price / eps_gaap_ttm / F["spx_ttm_pe"]["value"] - 1, 0, True), "FactSet 口径为运营 EPS；NVDA 为 GAAP"],
        ["S&P 500 信息技术（FactSet，图表转录）", "远期 12 个月 P/E", num(itp), num(nv["pe_ntm"]), pct(nv["pe_ntm"] / itp - 1, 0, True),
         f"5 年均值 {num(F['it_fwd_pe_hist']['value'][0])}，10 年均值 {num(F['it_fwd_pe_hist']['value'][1])}"],
        ["S&P 500 半导体（Yardeni/LSEG）", "远期 12 个月 P/E", num(semis), num(nv["pe_ntm"]), pct(nv["pe_ntm"] / semis - 1, 0, True),
         "NVDA 是该指数最大权重，比较有循环性"],
        ["SOXX（iShares，2026-09-25）", "P/E（持仓最近财年 EPS）", num(F["soxx_pe"]["value"]), V["pe_ttm_gaap"],
         pct(price / eps_gaap_ttm / F["soxx_pe"]["value"] - 1, 0, True), f"NVDA 权重 {pct(F['soxx_nvda_weight']['value'])}；P/B {num(F['soxx_pb']['value'])} vs NVDA {V['p_b']}"],
        ["SMH（VanEck，2026-08-31）", "P/E（LTM，加权调和）", num(F["smh_pe_ltm"]["value"]), V["pe_ttm_gaap"],
         pct(price / eps_gaap_ttm / F["smh_pe_ltm"]["value"] - 1, 0, True), f"NVDA 权重 {pct(F['smh_nvda_weight']['value'])}；P/B {num(F['smh_pb_ltm']['value'])}"],
    ]
    T["vs_index"] = md_table(pd.DataFrame(rows, columns=["基准", "口径", "基准倍数", "NVDA 同口径", "NVDA 溢价/折价", "备注"]))
    V["vs_spx_fwd"] = pct(nv["pe_ntm"] / spx - 1, 0, True)
    V["vs_it_fwd"] = pct(nv["pe_ntm"] / itp - 1, 0, True)
    V["spx_fwd"], V["it_fwd"], V["semis_fwd"] = num(spx), num(itp), num(semis)
    V["spx_eps_cy27"] = pct(F["spx_eps_growth_cy27"]["value"])
    V["spx_eps_cy26"] = pct(F["spx_eps_growth_cy26"]["value"])


def YF_frame_eps0() -> float:
    return yf_frame("earnings_estimate").loc["0y", "yearAgoEps"]


# ---------- 第 5、6、7、9 节：估值 ----------
def sec5() -> None:
    V["rf"], V["beta"], V["erp"], V["ke"] = pct(S["rf"], 2), num(S["beta"], 2), pct(S["erp"], 2), pct(S["ke"], 2)
    V["kd"], V["wacc"] = pct(S["kd"], 2), pct(S["wacc"], 2)
    V["debt_weight"] = pct(S["debt_fv"] / (S["debt_fv"] + S["price"] * 24.147), 2)
    V["semis_beta_lev"] = num(F["semis_beta_levered"]["value"], 2)
    V["semis_beta_unlev"] = num(F["semis_beta_unlevered_cashcorr"]["value"], 2)
    V["semis_coe"] = pct(F["semis_coe_jan26"]["value"], 2)
    V["erp_tbond"] = pct(F["erp_tbond_20260901"]["value"], 2)
    b = S["scenario_params"]["基础"]
    V["fy29_g"] = pct(S["fy29_growth_solved"], 1)
    V["fy29_eps_target"] = num(S["fy29_eps_target"], 2)
    V["g_base"], V["ronic_base"] = pct(b["g"], 1), pct(b["ronic"], 0)
    V["nwc_pct"], V["other_pct"] = pct(b["nwc_pct"], 1), pct(b["other_pct"], 1)
    V["capex_pct"] = pct(b["capex_pct"], 1)
    V["da_first"], V["da_last"] = pct(b["da_pct"][0], 1), pct(b["da_pct"][-1], 1)
    V["reinv_rate_term"] = pct(b["g"] / b["ronic"], 0)
    growth = [f"FY{29 + i}: {pct(x, 1)}" for i, x in enumerate(b["growth"])]
    V["growth_path"] = "，".join(growth)
    # 预测表（基础）
    p = pd.read_csv(OUT / "dcf_projection_base.csv")
    rows = []
    for r in p.itertuples():
        rows.append([r.period, bn2yi(r.revenue), pct(r.gm), pct(r.opex_pct), pct(r.ebit_margin), pct(r.tax, 0),
                     bn2yi(r.nopat), bn2yi(r.da), bn2yi(r.capex), bn2yi(r.d_nwc + r.d_other), bn2yi(r.fcff),
                     num(r.t, 2), num(r.df, 3), bn2yi(r.pv)])
    T["dcf_base"] = md_table(pd.DataFrame(rows, columns=[
        "期间", "收入", "毛利率", "经营费用率", "EBIT 率", "税率", "NOPAT", "折旧摊销", "资本开支", "Δ营运资本+Δ其他长期经营资产",
        "FCFF", "折现年数", "折现因子", "现值"]))
    base = S["scenarios"]["基础"]
    V["dcf_pv_explicit"], V["dcf_pv_tv"] = bn2yi(base["pv_explicit"]), bn2yi(base["pv_tv"])
    V["dcf_tv"], V["dcf_tv_share"] = bn2yi(base["tv"]), pct(base["tv_share"], 0)
    V["dcf_ev"], V["dcf_equity"] = bn2yi(base["ev"]), bn2yi(base["equity"])
    V["dcf_ps"] = usd(base["per_share"])
    V["dcf_up"] = pct(base["upside"], 1, True)
    V["dcf_tv_mult"] = num(base["tv_multiple_nopat"])
    V["dcf_fy36_rev"] = bn2yi(base["fy36_revenue"])
    V["dcf_cagr"] = pct(base["rev_cagr_fy28_fy36"], 1)
    V["non_op_yi"] = bn2yi(S["non_operating_net_bn"])
    V["dil_shares"] = num(S["shares_diluted_bn"] * 1000, 0)
    V["dcf_ps_over_fy28"] = num(S["dcf_value_over_fy28_eps"])
    V["dcf_ps_over_ntm"] = num(base["per_share"] / S["ntm_eps"])
    ep = pd.DataFrame(S["eps_path_base"]).set_index("period")
    V["base_eps_fy28"], V["base_eps_fy29"], V["base_eps_fy30"] = (num(ep.loc[k, "eps"], 2) for k in ("FY28", "FY29", "FY30"))
    # 敏感性
    def sens_table(name: str, row_lab: str, col_fmt, row_fmt) -> str:
        d = pd.read_csv(OUT / f"dcf_sensitivity_{name}.csv", index_col=0)
        d.columns = [col_fmt(float(c)) for c in d.columns]
        d.index = [row_fmt(float(i)) for i in d.index]
        d = d.map(lambda x: f"{x:,.0f}")
        d.insert(0, row_lab, d.index)
        return md_table(d.reset_index(drop=True))
    T["sens_wacc_g"] = sens_table("wacc_x_g", "WACC \\ 永续增长", lambda c: f"g={pct(c, 1)}", lambda r: pct(r, 0))
    T["sens_wacc_m"] = sens_table("wacc_x_margin", "WACC \\ FY36 EBIT 率", lambda c: pct(c, 0), lambda r: pct(r, 0))
    T["sens_rev_wacc"] = sens_table("fy28rev_x_wacc", "FY28 收入（十亿美元）\\ WACC", lambda c: pct(c, 0), lambda r: f"{r:,.0f}")
    T["sens_g_wacc"] = sens_table("growth_shift_x_wacc", "FY29–31 增速平移 \\ WACC", lambda c: pct(c, 0), lambda r: pct(r, 0, True))
    sg = pd.read_csv(OUT / "dcf_sensitivity_wacc_x_g.csv", index_col=0)
    V["sens_lo"], V["sens_hi"] = usd(sg.loc[0.12, "0.025"], 0), usd(sg.loc[0.10, "0.035"], 0)
    sm = pd.read_csv(OUT / "dcf_sensitivity_fy28rev_x_wacc.csv", index_col=0)
    V["sens_fy28_low_11"] = usd(sm.iloc[0]["0.11"], 0)
    # 反向 DCF
    rv = S["reverse"]
    V["rev_g"], V["rev_fy36"] = pct(rv["implied_uniform_growth_fy29_36"], 1), bn2yi(rv["uniform_growth_fy36_revenue"])
    V["rev_margin"], V["rev_wacc"] = pct(rv["implied_terminal_ebit_margin"], 1), pct(rv["implied_wacc"], 2)
    V["rev_perp"] = pct(rv["implied_perpetual_growth_after_fy27"], 1)
    V["rev_fy36_vs_base"] = pct(rv["uniform_growth_fy36_revenue"] / S["scenarios"]["基础"]["fy36_revenue"] - 1, 0)
    V["mkt_ev_op"] = bn2yi(rv["market_ev_operating"])
    # 相对估值
    rel = pd.read_csv(OUT / "relative_valuation.csv")
    rows = [[r.anchor, num(r.multiple), usd(r.implied_price, 0), pct(r.implied_price / S["price"] - 1, 0, True),
             "计入区间" if r.used else "仅参照"] for r in rel.itertuples()]
    T["rel_val"] = md_table(pd.DataFrame(rows, columns=["参照倍数", "倍数", f"× NTM EPS {num(S['ntm_eps'], 2)}", "相对现价", "用途"]))
    m = S["methods"]
    V["rel_low"], V["rel_mid"], V["rel_high"] = usd(m["相对估值"]["low"], 0), usd(m["相对估值"]["mid"], 0), usd(m["相对估值"]["high"], 0)


def sec6_7_9() -> None:
    sc, sp = S["scenarios"], S["scenario_params"]
    rows = []
    for k in ["悲观", "基础", "乐观"]:
        r, p = sc[k], sp[k]
        g = p["growth"]
        rows.append([k, pct(r["prob"], 0), bn2yi(p["rev_fy28"]), "、".join(pct(x, 0) for x in g[:3]),
                     bn2yi(r["fy36_revenue"]), pct(r["rev_cagr_fy28_fy36"], 1),
                     f"{pct(p['gm'][1], 1)} → {pct(p['gm'][-1], 1)}", pct(r["fy36_ebit_margin"], 1),
                     f"{pct(p['g'], 1)} / {pct(p['ronic'], 0)}",
                     bn2yi(p["extra_claims"]) if p["extra_claims"] else "0",
                     usd(r["per_share"]), pct(r["upside"], 0, True)])
    T["scen"] = md_table(pd.DataFrame(rows, columns=[
        "情景", "概率", "FY28 收入（亿美元）", "FY29/30/31 增速", "FY36 收入（亿美元）", "FY28–36 年化", "毛利率 FY28→FY36",
        "FY36 EBIT 率", "永续 g / RONIC", "额外扣减（亿美元）", "每股价值", "相对现价"]))
    for k, e in [("悲观", "bear"), ("基础", "base"), ("乐观", "bull")]:
        V[f"ps_{e}"] = usd(sc[k]["per_share"])
        V[f"up_{e}"] = pct(sc[k]["upside"], 0, True)
        ep = pd.DataFrame(S[f"eps_path_{e}"]).set_index("period")
        V[f"eps29_{e}"] = num(ep.loc["FY29", "eps"], 2)
        V[f"eps28_{e}"] = num(ep.loc["FY28", "eps"], 2)
    V["pw"] = usd(S["prob_weighted"])
    V["pw_up"] = pct(S["prob_weighted"] / S["price"] - 1, 1, True)
    # 综合
    m, w = S["methods"], S["weights"]
    desc = {"DCF": "中值 = 三情景概率加权；低/高 = 基础情景在（WACC 12%, g 2.5%）/（WACC 10%, g 3.5%）",
            "相对估值": "NTM EPS × {AVGO, S&P 500, 信息技术板块, TSM} 远期 P/E；中值取均值",
            "分析师目标价": "12 个月目标价按股权成本折回今天；中值 = S&P Global 中位数，低/高 = 近 6 个月各机构最新目标价的四分位"}
    rows = [[k, pct(w[k], 0), usd(m[k]["low"], 0), usd(m[k]["mid"], 0), usd(m[k]["high"], 0),
             pct(m[k]["mid"] / S["price"] - 1, 0, True), desc[k]] for k in w]
    T["methods"] = md_table(pd.DataFrame(rows, columns=["方法", "权重", "低", "中值", "高", "中值相对现价", "说明"]))
    bl = S["blend"]
    V["fair_low"], V["fair_mid"], V["fair_high"] = usd(bl["low"], 0), usd(bl["mid"], 0), usd(bl["high"], 0)
    V["fair_mid_up"] = pct(S["upside_mid"], 1, True)
    V["fair_mid_up_abs"] = pct(abs(S["upside_mid"]), 1)
    V["pos_in_range"] = pct(S["price_position_in_range"], 0)
    V["score"] = str(S["score"])
    V["pt_pv_mid"] = usd(S["pt_pv"]["mid"], 0)
    V["dcf_mid"] = usd(m["DCF"]["mid"], 0)
    rb = pd.read_csv(OUT / "score_robustness.csv", index_col=0)
    rows = [[i, usd(r.dcf_pw, 0), usd(r.blend_mid, 0), pct(r.upside, 1, True), str(int(r.score))] for i, r in rb.iterrows()]
    T["robust"] = md_table(pd.DataFrame(rows, columns=["变体（其余不变）", "DCF 概率加权", "综合中值", "相对现价", "分数"]))
    V["score_min"], V["score_max"] = str(int(rb["score"].min())), str(int(rb["score"].max()))


def market() -> None:
    h = pd.read_csv(INP / "yf/hist_NVDA.csv", parse_dates=["date"]).set_index("date")
    c = h["Close"]
    V["price"] = usd(S["price"], 2)
    V["ytd"] = pct(c.loc["2026-09-25"] / c.loc[:"2025-12-31"].iloc[-1] - 1, 1, True)
    w = h.loc["2025-09-26":"2026-09-25"]
    V["hi52"], V["lo52"] = usd(w["Close"].max(), 2), usd(w["Close"].min(), 2)
    V["hi52_d"], V["lo52_d"] = str(w["Close"].idxmax().date()), str(w["Close"].idxmin().date())
    V["post_er_move"] = pct(c.loc["2026-08-27"] / c.loc["2026-08-26"] - 1, 1, True)
    for tk in ["SPY", "SOXX"]:
        x = pd.read_csv(INP / f"yf/hist_{tk}.csv", parse_dates=["date"]).set_index("date")["Close"]
        V[f"ytd_{tk.lower()}"] = pct(x.loc["2026-09-25"] / x.loc[:"2025-12-31"].iloc[-1] - 1, 1, True)
    ust = pd.read_csv(INP / "macro/UST_daily_yield_curve_2026.csv")
    V["ust10"] = f"{float(ust.iloc[0]['10 Yr']):.2f}%"
    mf = json.loads((INP / "MANIFEST.json").read_text())
    V["n_manifest"] = str(len(mf))
    V["n_facts"] = str(len(F))


def fact(key: str, fmt: str) -> str:
    """{{F:键|格式}}：直接引用 web_facts.json 的转录值。格式 yi = 十亿美元→亿美元，pct = 比例→百分数，
    x = 倍数一位小数，raw = 原样。两元素列表显示为区间 a–b，其余列表用顿号连接。"""
    v = F[key]["value"]
    one = {"yi": lambda x: f"{x * 10:,.0f}", "pct": lambda x: f"{x * 100:.1f}%".replace(".0%", "%"),
           "pct2": lambda x: f"{x * 100:.2f}%",
           "x": lambda x: f"{x:.1f}", "raw": lambda x: f"{x:g}" if isinstance(x, float) else str(x)}[fmt]
    if isinstance(v, list):
        parts = [one(x) for x in v]
        return "–".join(parts) if len(parts) == 2 and fmt in ("yi", "raw") else "、".join(parts)
    return one(v)


def extra() -> None:
    """模板正文引用的其余数值：全部由已生成的输出或事实文件计算，避免在模板里写数字。"""
    tq = pd.read_csv(OUT / "table_quarterly.csv").set_index("label")
    q = pd.read_csv(OUT / "fin_quarterly.csv").set_index("label")
    ta = pd.read_csv(OUT / "table_annual.csv").set_index("period")
    V["gm_q227"] = pct(tq.loc["Q2 FY27", "gross_margin"])
    V["ar_incr_q2_yi"] = yi(tq.loc["Q2 FY27", "receivables_m"] - tq.loc["Q1 FY27", "receivables_m"])
    V["inv_incr_q2_yi"] = yi(tq.loc["Q2 FY27", "inventory_m"] - tq.loc["Q1 FY27", "inventory_m"])
    V["buyback_q2_yi"] = yi(q.loc["Q2 FY27", "buyback"] / 1e6)
    V["div_q2_yi"] = yi(q.loc["Q2 FY27", "dividends"] / 1e6)
    V["div_rate"] = num(YF["info"]["dividendRate"], 2)
    V["div_q"] = num(YF["info"]["dividendRate"] / 4, 2)
    V["shares_out_yi"] = num(S["shares_out_bn"] * 10, 2)
    V["rev_h1_yi"] = bn2yi(S["rev_h1_fy27"])
    V["q4_rev_cons_yi"] = bn2yi(S["q_rev_cons"][1])
    V["q3_rev_cons_yi"] = bn2yi(S["q_rev_cons"][0])
    V["fy28_guide_yi"] = bn2yi(S["cons"]["rev_fy27"] * (1 + F["call_fy28_70pct"]["value"]))
    sp = S["scenario_params"]
    b, be, bu = sp["基础"], sp["悲观"], sp["乐观"]
    path = lambda xs: "、".join(pct(x, 1) for x in xs)
    V["gm_path"], V["opex_path"] = path(b["gm"]), path(b["opex"])
    V["ebit_path"] = path([g - o for g, o in zip(b["gm"], b["opex"])])
    V["tax_path"] = path(b["tax"])
    V["gm_fy28"], V["gm_fy36"] = pct(b["gm"][1]), pct(b["gm"][-1])
    V["opex_fy28"], V["opex_fy36"] = pct(b["opex"][1]), pct(b["opex"][-1])
    V["ebit_fy28"], V["ebit_fy36"] = pct(b["gm"][1] - b["opex"][1]), pct(b["gm"][-1] - b["opex"][-1])
    V["tax_near"], V["tax_far"] = pct(b["tax"][0], 0), pct(b["tax"][-1], 0)
    V["fy27h2_gm"], V["fy27h2_opex"] = pct(S["fy27h2_gm"]), pct(S["fy27h2_opex"])
    qg = F["sa_q_gm"]["value"]
    V["q3_gm_cons"], V["q4_gm_cons"] = f"{qg[0]:.1f}%", f"{qg[1]:.1f}%"
    V["opex_q3_guide_yi"] = f"{F['sec_opex_guide']['value'][1] * 10:,.0f}"
    V["opex_q2_yi"] = f"{S['opex_q2'] * 10:,.1f}"
    V["opex_q4_yi"] = f"{S['opex_q4_assumed'] * 10:,.1f}"
    V["opex_q3_ratio"] = pct(F["sec_opex_guide"]["value"][1] / F["sec_q3_guide"]["value"])
    V["capex_rev_fy26"] = pct(ta.loc["FY2026", "capex_m"] / ta.loc["FY2026", "revenue_m"])
    h1 = q.loc[["Q1 FY27", "Q2 FY27"]]
    V["capex_rev_h1"] = pct(h1["capex"].sum() / h1["revenue"].sum())
    fy26 = q.loc[["Q1 FY26", "Q2 FY26", "Q3 FY26", "Q4 FY26"]]
    V["da_rev_fy26"] = pct(fy26["da"].sum() / fy26["revenue"].sum())
    t10 = pd.read_csv(INP / "macro/FRED_T10YIE.csv")
    V["t10yie"] = f"{float(t10.iloc[-1, 1]):.2f}%"
    V["bear_fy28_yi"], V["bull_fy28_yi"] = bn2yi(be["rev_fy28"]), bn2yi(bu["rev_fy28"])
    V["bear_fy28_g"] = pct(be["rev_fy28"] / S["cons"]["rev_fy27"] - 1, 0)
    V["bull_fy28_g"] = pct(bu["rev_fy28"] / S["cons"]["rev_fy27"] - 1, 0)
    V["bear_g29"], V["bear_g30"] = pct(be["growth"][0], 0, True), pct(be["growth"][1], 0, True)
    V["bull_g29"], V["bull_g30"] = pct(bu["growth"][0], 0), pct(bu["growth"][1], 0)
    V["bear_gm36"], V["bear_ebit36"] = pct(be["gm"][-1], 0), pct(be["gm"][-1] - be["opex"][-1], 0)
    V["bull_gm36"], V["bull_ebit36"] = pct(bu["gm"][-1], 0), pct(bu["gm"][-1] - bu["opex"][-1], 1)
    V["bear_claim_yi"] = bn2yi(be["extra_claims"])
    V["bear_claim_pct"] = pct(be["extra_claims"] / F["sec_guarantee_total"]["value"], 0)
    V["prob_shift"] = usd(S["prob_shift_10pt_delta"], 0)
    V["gm_1pt"] = usd(abs(S["gm_minus1pt_delta"]), 1)
    V["ps_base_fy29_20"] = usd(S["ps_base_fy29_20"], 0)
    rb = S["regression_betas"]
    for k, lab in [("5y_monthly", "b5m"), ("2y_weekly", "b2w"), ("10y_monthly", "b10m")]:
        V[lab], V[f"{lab}_blume"], V[f"{lab}_r2"] = num(rb[k]["beta"], 2), num(rb[k]["blume"], 2), num(rb[k]["r2"], 2)
    # 历史年度：FY2020、FY2023 收入增速；FY2017–FY2022 GAAP 营业利润率区间
    q["fy"] = q.index.str[-2:].astype(int)
    fyr = q.groupby("fy")[["revenue", "op_income"]].sum()
    V["g_fy20"] = pct(fyr.loc[20, "revenue"] / fyr.loc[19, "revenue"] - 1, 0, True)
    V["g_fy23"] = pct(fyr.loc[23, "revenue"] / fyr.loc[22, "revenue"] - 1, 1, True)
    opm = (fyr["op_income"] / fyr["revenue"]).loc[17:22]
    V["opm_hist_lo"], V["opm_hist_hi"] = pct(opm.min(), 0), pct(opm.max(), 0)
    comps = pd.read_csv(OUT / "comps.csv").set_index("ticker")
    V["mu_pe_ntm"] = num(comps.loc["MU", "pe_ntm"])
    V["nvda_vs_tsm_pe_ntm"] = pct(comps.loc["NVDA", "pe_ntm"] / comps.loc["TSM", "pe_ntm"] - 1, 0, True)
    V["rel_pt_min_up"] = pct(min(S["methods"]["相对估值"]["mid"], S["pt_pv"]["mid"]) / S["price"] - 1, 0)
    zr = F["zacks_most_recent"]["value"]
    V["zacks_recent_fy28"], V["zacks_mean_fy28"] = num(zr[3], 2), num(F["zacks_eps_now"]["value"][3], 2)
    d29 = F["nq_fy29_detail"]["value"]
    V["nq29_n"], V["nq29_lo"], V["nq29_hi"] = str(d29["n"]), num(d29["lo"], 2), num(d29["hi"], 2)
    V["nq30_n"] = str(F["nq_fy30_n"]["value"])
    sc = F["sec_supply_commit"]["value"]
    V["supply_prev_yi"], V["supply_now_yi"] = f"{sc[0] * 10:,.0f}", f"{sc[1] * 10:,.0f}"
    cw = F["ms_cowos_share"]["value"]
    V["cowos_26"], V["cowos_27"] = pct(cw[0]), pct(cw[1])
    tf = F["trendforce_2026_units"]["value"]
    V["tf_gpu"], V["tf_asic"] = pct(tf[0]), pct(tf[1])
    ds = F["sec_dso"]["value"]
    V["dso_now"], V["dso_prev"] = str(ds[0]), str(ds[1])
    cc = F["cowos_capacity"]["value"]
    V["cowos_cap_26"], V["cowos_cap_28"] = f"{cc[0] / 10:g}", f"{cc[1] / 10:g}"
    ist = F["intel_stake"]["value"]
    V["intel_stake_0814"], V["intel_stake_0726"] = f"{ist[0] * 10:,.0f}", f"{ist[1] * 10:,.0f}"
    V["debt_fv_yi"] = f"{F['sec_debt_fv']['value'] * 10:,.0f}"
    V["rf_gap"] = f"{(S['rf'] - F['erp_tbond_20260901']['value']) * 100:.2f}pt"
    V["ke_gap"] = f"{S['beta'] * (S['rf'] - F['erp_tbond_20260901']['value']) * 100:.2f}pt"
    V["de_ratio"] = pct(F["sec_debt_fv"]["value"] / (S["price"] * S["shares_out_bn"]), 2)
    re_ = yf_frame("revenue_estimate")
    V["fy28_rev_n"] = str(int(re_.loc["+1y", "numberOfAnalysts"]))
    V["fy27_rev_n"] = str(int(re_.loc["0y", "numberOfAnalysts"]))
    sg = pd.read_csv(OUT / "dcf_sensitivity_wacc_x_g.csv", index_col=0)
    V["wacc_dn1"] = pct(sg.loc[0.10, "0.03"] / sg.loc[0.11, "0.03"] - 1, 0, True)
    V["wacc_up1"] = pct(sg.loc[0.12, "0.03"] / sg.loc[0.11, "0.03"] - 1, 0, True)
    V["non_op_ps"] = usd(S["non_operating_net_bn"] / S["shares_diluted_bn"], 1)
    V["alt_g29"] = pct(S["alt_fy29_growth"], 0)
    pr = {k: v["prob"] for k, v in S["scenarios"].items()}
    V["p_bear"], V["p_base"], V["p_bull"] = pct(pr["悲观"], 0), pct(pr["基础"], 0), pct(pr["乐观"], 0)
    w = S["weights"]
    V["w_dcf"], V["w_rel"], V["w_pt"] = pct(w["DCF"], 0), pct(w["相对估值"], 0), pct(w["分析师目标价"], 0)
    V["w_multiple_based"] = pct(w["相对估值"] + w["分析师目标价"], 0)
    V["capex26_moodys"] = f"{F['capex_moodys']['value'][0] * 10:,.0f}"
    V["capex27_moodys"] = f"{F['capex_moodys']['value'][1] * 10:,.0f}"
    V["capex27_spg"] = f"{F['capex_spglobal_2027']['value'] * 10:,.0f}"
    V["q3_guide_yi"] = f"{F['sec_q3_guide']['value'] * 10:,.0f}"
    # FY26 非 GAAP EPS 新口径近似：Q1、Q2、Q4 用公司重述值；Q3 FY26 未重述，用旧口径减去 SBC×(1−16%)/稀释股数近似
    ng = pd.read_csv(OUT / "fin_nongaap.csv")
    new = ng[ng["basis"].str.contains("新")].set_index("label")
    old = ng[~ng["basis"].str.contains("新")].set_index("label")
    q3_new = old.loc["Q3 FY26", "nongaap_eps"] - q.loc["Q3 FY26", "sbc"] / 1e6 * (1 - 0.16) / old.loc["Q3 FY26", "diluted_shares_m"]
    fy26_new = new.loc["Q1 FY26", "nongaap_eps"] + new.loc["Q2 FY26", "nongaap_eps"] + q3_new + new.loc["Q4 FY26", "nongaap_eps"]
    ee = yf_frame("earnings_estimate")
    V["fy26_eps_old"] = num(ee.loc["0y", "yearAgoEps"], 2)
    V["fy26_eps_new_approx"] = num(fy26_new, 2)
    V["q3fy26_new_approx"] = num(q3_new, 2)
    g_old, g_new = ee.loc["0y", "growth"], ee.loc["0y", "avg"] / fy26_new - 1
    V["fy27_g_page"], V["fy27_g_consistent"] = pct(g_old, 1), pct(g_new, 1)
    V["fy27_g_gap"] = f"{(g_new - g_old) * 100:.1f}"
    rec = yf_frame("recommendations").iloc[0]
    V["yahoo_rec_total"] = str(int(rec[["strongBuy", "buy", "hold", "sell", "strongSell"]].sum()))
    V["kd_spread_bp"] = f"{(S['kd'] - S['rf']) * 1e4:.0f}bp"
    tg = F["sec_tax_guide"]["value"]
    V["tax_guide"] = f"{tg[0] * 100:.0f}%–{tg[1] * 100:.0f}%"


def render() -> None:
    tpl = TEMPLATE.read_text()
    missing = []

    def sub(mo: re.Match) -> str:
        key = mo.group(1)
        if key.startswith("F:"):
            k, _, fmt = key[2:].partition("|")
            if k not in F:
                missing.append(key)
                return mo.group(0)
            return fact(k, fmt or "raw")
        if key.startswith("S:"):
            k = key[2:]
            if k not in F:
                missing.append(key)
                return mo.group(0)
            return F[k]["source"]
        if key.startswith("T:"):
            k = key[2:]
            if k not in T:
                missing.append(key)
                return mo.group(0)
            return T[k]
        if key not in V:
            missing.append(key)
            return mo.group(0)
        return V[key]

    out = re.sub(r"\{\{([^{}]+)\}\}", sub, tpl)
    if missing:
        sys.exit(f"模板引用了未定义的名字：{sorted(set(missing))}")
    REPORT.write_text(out)
    print(f"写出 {REPORT.relative_to(ROOT)}（{len(out):,} 字符；标量 {len(V)}，表格 {len(T)}）")


def main() -> None:
    market()
    sec1()
    sec2()
    sec3()
    sec4()
    sec5()
    sec6_7_9()
    extra()
    if "--list" in sys.argv:
        for k in sorted(V):
            print(k, "=", V[k])
        for k in sorted(T):
            print(f"T:{k}")
        return
    render()


if __name__ == "__main__":
    main()
