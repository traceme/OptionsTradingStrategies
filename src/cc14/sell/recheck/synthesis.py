"""cc14-sell 复核：ENTG、FORM 估值的综合结论（汇总四份已核对的复核报告）。

问题：research/cc14/sell/valuation/ 在 2026-10-02 数据上把 ENTG、FORM 判为“合理”；用户认为两只也偏贵。
四份复核（数据审计、倍数与同业、内在价值、方法检讨）各自回答一部分。本脚本只汇总，并补一项计算：
“市场同口径 DCF 合理价”（内在价值复核的模型，2028 年起的增长口径对齐 Damodaran 标普 500，按市场隐含回报折现），
作为合理价的第四个家族（DCF 家族的折现率取市场预期回报；CAPM 版作为稳健性网格的一格）。

稳健性网格（固定写在常量里，ENTG、FORM 用同一套，覆盖评审列出的全部改法，见 FAMSETS、PATH_OPTS、CF_OPTS）：
  家族组合 11 种：主口径；四个家族各去掉一种；加入 CAPM 绝对 DCF；DCF 家族换成 CAPM 绝对 DCF；只用前瞻家族；只用回溯家族；
                  按 18 只的判高估比例均匀排除（≤ 20% 或 ≥ 80% 的家族都去掉）；分析师家族改用 183 天内目标价。
  市场同口径 DCF 15 种：增长路径 5 种（intrinsic.market_paths 的三条各自、三条合并、上一版的两条合并）×
                  现金流 3 种（熊 25% 基准 50% 牛 25% 概率加权、只用基准、上一版的“基准、基准 + 牛市利润率、牛”中位数）。
  主口径 = 四个家族，市场 DCF 取“Damodaran 原式”路径与概率加权现金流（理由写在报告 §1）。
另做：V1、V2 的单项改法在 V4 四种读法（平均目标价、中位数、183 天内目标价、不计 V4）下各改变哪些名字。

输入（只读）
  research/cc14/sell/valuation/composite.csv                                  原判定（SPEC v0.2）
  research/cc14/sell/valuation/run_manifest.json                              user_band：改口径之前的用户口径（只用于一句历史说明）
  research/cc14/sell/recheck/data_audit/{comparison,lens_effects,sensitivity,price_targets}.csv
  research/cc14/sell/recheck/multiples/{history_stats,peer_compare,relative_stats,cycle,current_multiples,peer_history_position}.csv、run_manifest.json
  research/cc14/sell/recheck/intrinsic/{fair_value,wacc_grid,market_compare,sources,inputs,beta}.csv
  research/cc14/sell/recheck/method/{fair_values,user_band_mix,factorial,factorial_summary,variants_verdicts,
                                     variants_catalog,lens_base_rates,fair_value_families,v2_info,group_compare,v1_readings}.csv
  src/cc14/sell/recheck/intrinsic.py（只调用其模型函数，读其存档，不写任何文件）
产出（本脚本拥有）
  research/cc14/sell/recheck/recheck.csv          每只一行（列名沿用上一版，另加网格汇总列）
  research/cc14/sell/recheck/recheck_grid.csv     稳健性网格逐格
  research/cc14/sell/recheck/recheck_mktdcf.csv   市场同口径 DCF 逐路径逐情景
  research/cc14/sell/recheck/recheck_v4_flips.csv V1、V2 改法在 V4 四种读法下改变的名字
  research/cc14/sell/recheck/RECHECK.md           报告（文末含输入清单与 sha256）

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/synthesis.py
研究用途，不下单。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import data as SD  # noqa: E402
ASOF_D, ASOF_S = str(SD.ASOF.date()), SD.d()   # 本期收盘日（cc14.sell.data.WEEKS 的最后一个）：YYYY-MM-DD 与 MM-DD
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell.recheck import intrinsic as I  # noqa: E402
from cc14.sell import valuation as V  # noqa: E402

ASOF = ASOF_D
FOCUS = ["ENTG", "FORM"]
BAND = 0.10                                   # 用户口径：现价相对合理价中点 ±BAND（CLAUDE.md 登记表 2026-10-04，取代 09-28 的 V.USER_BAND）
BAND_DATE = "2026-10-04"                      # 用户改口径的日期（CLAUDE.md 登记表）
BT, LT = f"±{BAND:.0%}", f"+{BAND:.0%}"       # 报告中的口径写法，由 BAND 生成
EVEN_LO, EVEN_HI = 0.20, 0.80                 # 均匀排除：18 只中判高估比例 ≤ 20% 或 ≥ 80% 的家族视为“不能区分名字”
STABLE = 0.80                                 # 网格中与主口径同判定的格子 ≥ 80% 记“稳健”
RC = ROOT / "research" / "cc14" / "sell" / "recheck"
VALDIR = ROOT / "research" / "cc14" / "sell" / "valuation"
D_AUD, D_MUL, D_INT, D_MET = RC / "data_audit", RC / "multiples", RC / "intrinsic", RC / "method"
OUT_CSV, OUT_MD = RC / "recheck.csv", RC / "RECHECK.md"
OUT_GRID, OUT_MDCF, OUT_V4 = RC / "recheck_grid.csv", RC / "recheck_mktdcf.csv", RC / "recheck_v4_flips.csv"

# 家族与成员（方法检讨 §5 的估计；前瞻 = 用一致预期或 NTM 数据，回溯 = 只用 TTM 与本股历史）
FAMILIES = {
    "同业相对": ["F1_v2", "F6_grp_evs", "F7_grp_pe", "F8_ebitda_reg"],
    "分析师目标价": ["F4_pt_mean", "F5_pt_median"],
    "本股历史倍数": ["F9_hist_evs", "F10_hist_pe"],
    "CAPM 绝对 DCF": ["F2_v3_clip", "F3_v3_yf"],
}
PEER_FWD = ["F1_v2", "F6_grp_evs", "F7_grp_pe"]          # EV/NTM 营收、NTM P/E
PEER_TTM = ["F8_ebitda_reg"]                             # EV/TTM EBITDA
MAIN_FAMS = ["同业相对", "分析师目标价", "市场同口径 DCF", "本股历史倍数"]
BASE_RATE_KEY = {"同业相对": "同业相对", "分析师目标价": "分析师目标价", "CAPM 绝对 DCF": "绝对 DCF", "本股历史倍数": "本股历史倍数"}
FAM_CODE = {"P": "同业相对", "A": "分析师目标价", "M": "市场同口径 DCF", "H": "本股历史倍数", "C": "CAPM 绝对 DCF",
            "Pf": "同业相对（只留前瞻的 F1、F6、F7）", "Pt": "同业相对（只留回溯的 F8）", "A183": "分析师目标价（183 天内各机构最近目标价）"}
FCOL = {"同业相对": "fam_peer_over", "分析师目标价": "fam_analyst_over", "市场同口径 DCF": "fam_mktdcf_over", "本股历史倍数": "fam_hist_over"}
EVEN_POOL = ["P", "A", "H", "C"]             # 有 18 只判高估比例的家族；市场同口径 DCF 只对 ENTG、FORM 计算过，没有比例，保留

# 家族组合（固定；S9 的成员按 18 只的判高估比例在运行时确定）
FAMSETS = [
    ("S0", "主口径：四个家族", ["P", "A", "M", "H"]),
    ("S1", "去掉同业相对", ["A", "M", "H"]),
    ("S2", "去掉分析师目标价", ["P", "M", "H"]),
    ("S3", "去掉市场同口径 DCF", ["P", "A", "H"]),
    ("S4", "去掉本股历史倍数", ["P", "A", "M"]),
    ("S5", "五个家族（加入 CAPM 绝对 DCF）", ["P", "A", "M", "H", "C"]),
    ("S6", "DCF 家族换成 CAPM 绝对 DCF", ["P", "A", "C", "H"]),
    ("S7", "只用前瞻家族", ["Pf", "A", "M"]),
    ("S8", "只用回溯家族", ["Pt", "H"]),
    ("S9", "均匀排除不能区分名字的家族", None),
    ("S10", "主口径，分析师家族改用 183 天内目标价", ["P", "A183", "M", "H"]),
]
# 市场同口径 DCF 的口径（增长路径 × 现金流）；路径名与 intrinsic.market_paths 一致
P_ORIG, P_CONV, P_GONLY = "Damodaran 原式（高增长后直接转永续）", "增速与终值都对齐（五年收敛）", "仅 2028 至 2030 年增速对齐"
PATH_OPTS = [
    ("p_orig", P_ORIG, [P_ORIG]),
    ("p_conv", P_CONV, [P_CONV]),
    ("p_gonly", P_GONLY, [P_GONLY]),
    ("p_all3", "三条路径合并（中位数）", [P_ORIG, P_CONV, P_GONLY]),
    ("p_prev2", "两条对齐路径合并（上一版）", [P_CONV, P_ORIG]),
]
CF_OPTS = [
    ("cf_pw", "概率加权（熊 {熊:.0%}、基准 {基准:.0%}、牛 {牛:.0%}）", ["概率加权"]),
    ("cf_base", "只用基准情景", ["基准"]),
    ("cf_prev", "基准、基准 + 牛市利润率、牛三者的中位数（上一版，没有熊市）", ["基准", "基准 + 牛市利润率", "牛"]),
]
PREF_M = ("p_orig", "cf_pw")
CF_MC = {"基准": "基准情景", "基准 + 牛市利润率": "基准情景 + 牛市利润率", "牛": "牛市情景（2027 最高预测 + 牛市利润率）"}
# V4 的四种读法与要看的 V1、V2 改法（方法检讨 factorial.csv 的水平；V3 β 截断、V5 1.40 不变）
V4_LEVELS = [("mean", "Yahoo 平均目标价（原规则）"), ("median", "Yahoo 目标价中位数"),
             ("le183", "183 天内各机构最近目标价的均值（只有 ENTG、FORM 有评级事件流存档，其余 16 只沿用平均目标价）"), ("none", "V4 不计入")]
V12_VARIANTS = [("both", "base", "原规则（V1 两项都满足、V2 29 只回归）"), ("avg", "base", "V1 两项平均"),
                ("both", "group_median", "V2 同行业中位数"), ("both", "group_reg", "V2 同行业组内回归"),
                ("avg", "group_median", "V1 两项平均 + V2 同行业中位数"), ("avg", "group_reg", "V1 两项平均 + V2 同行业组内回归")]
MIX_COLS = [("all10", "10 种合并取中位数"), ("one_dcf", "DCF 只留一种（去掉 F3）"), ("no_dcf", "不含 DCF 家族（去掉 F2、F3）"),
            ("fam4", "4 个家族中位数的中位数（含 CAPM DCF）"), ("fam3", "3 个家族中位数的中位数（不含 DCF）"),
            ("loo_min", "10 种各去掉一种，中位数的最小值"), ("loo_max", "10 种各去掉一种，中位数的最大值")]


# ---------------------------------------------------------------- 格式
def pct(x, nd=0, sign=True) -> str:
    if x is None or not np.isfinite(x):
        return "无"
    return f"{x * 100:+.{nd}f}%" if sign else f"{x * 100:.{nd}f}%"


def num(x, nd=2) -> str:
    if x is None or not np.isfinite(x):
        return "无"
    return f"{x:,.{nd}f}"


def band(over: float, b: float = BAND) -> str:
    return "高估" if over >= b else ("低估" if over <= -b else "合理")


def verdict_of(over: float, b: float = BAND) -> str:
    return {"高估": "偏贵", "低估": "偏便宜", "合理": "合理"}[band(over, b)]


def md_table(head: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    h.update(p.read_bytes())
    return h.hexdigest()


def rel(p: Path) -> str:
    return str(p.resolve().relative_to(ROOT))


def pp_(x: float) -> str:
    """百分点（绝对值，一位小数）。"""
    return f"{abs(x) * 100:.1f}"


# ---------------------------------------------------------------- 市场同口径 DCF
def market_dcf() -> tuple[pd.DataFrame, dict, dict]:
    """内在价值复核的模型：2026、2027 年仍用一致预期，2028 年起增长口径按 intrinsic.market_paths 的三条路径对齐 Damodaran 标普 500；
    现金流取熊、基准、基准 + 牛市利润率、牛四种，另按内在价值复核的情景权重做概率加权（熊、基准、牛）；
    股东折现率 = 市场隐含回报，按现价市值权重换成 WACC。得出“与标普 500 同等预期回报时的每股价值”。
    同时复算现价下的股东隐含回报，与 market_compare.csv 逐行对账（该表没有熊市与概率加权两行）。"""
    S, _ = I.parse_sources()
    snap = pd.read_csv(I.VAL / "snapshot.csv").set_index("ticker")
    old = pd.read_csv(I.VOUT / "reverse_dcf.csv").set_index("ticker")
    _, gind = I.industry_anchors(I.latest_yf_dir())
    erp = I.damodaran_erp()
    paths = I.market_paths(erp["growth"], erp["tbond"])
    assert set(paths) == {P_ORIG, P_CONV, P_GONLY}, sorted(paths)
    mc = pd.read_csv(D_INT / "market_compare.csv")
    prob = I.P["prob"]
    rows, n_checked = [], 0
    for t in FOCUS:
        _, hm = I.history(t, S[f"{t}_fiscal_year_start"], S[f"{t}_fiscal_year_end"], S[f"{t}_release_end"])
        inp = I.build_inputs(t, snap.loc[t], hm, S, float(old.loc[t, "r_10y"]))
        dd, _ = I.down_year_median(t)
        sc = I.scenarios(inp, gind[t], dd)
        wd = inp["debt"] / (inp["debt"] + inp["mktcap"])
        wacc = (1 - wd) * erp["exp_ret"] + wd * inp["kd"] * (1 - inp["tax"])
        scen = {"熊": sc["熊"], "基准": sc["基准"], "基准 + 牛市利润率": dict(sc["基准"], m_ss=sc["牛"]["m_ss"]), "牛": sc["牛"]}
        for plab, (gp, gT, desc) in paths.items():
            got = {}
            for clab, s0 in scen.items():
                s_ = dict(s0, g_path=gp, g_T=gT)
                fair = I.per_share(inp, s_, wacc)
                ke = I.implied_ke(inp, I.implied_wacc(inp, s_, inp["price"]))
                if clab in CF_MC:
                    ref = mc[(mc.ticker == t) & (mc.growth_basis == plab) & (mc.cashflow_basis == CF_MC[clab])]
                    assert len(ref) == 1, (t, plab, clab)
                    ref_ke = float(ref.implied_ke_equity.iloc[0])
                    assert abs(ke - ref_ke) < 1e-6, f"{t} {plab} {clab}: 复算 {ke} 与 market_compare.csv {ref_ke} 不一致"
                    n_checked += 1
                got[clab] = (s_, fair)
                rows.append({"ticker": t, "growth_basis": plab, "path": desc, "scenario": clab, "prob": prob.get(clab, np.nan),
                             "market_exp_ret": erp["exp_ret"], "market_date": erp["date"], "debt_weight": wd, "wacc_at_market_ret": wacc,
                             "fair": fair, "price": inp["price"], "over": inp["price"] / fair - 1, "implied_ke_at_price": ke})
            fpw = sum(prob[k] * got[k][1] for k in I.SCEN)
            irr = I.bisect(lambda w: sum(prob[k] * I.per_share(inp, got[k][0], w) for k in I.SCEN) - inp["price"], gT + 0.002, 0.40)
            rows.append({"ticker": t, "growth_basis": plab, "path": desc, "scenario": "概率加权", "prob": 1.0,
                         "market_exp_ret": erp["exp_ret"], "market_date": erp["date"], "debt_weight": wd, "wacc_at_market_ret": wacc,
                         "fair": fpw, "price": inp["price"], "over": inp["price"] / fpw - 1, "implied_ke_at_price": I.implied_ke(inp, irr)})
    meta = {"erp": erp, "g_model_terminal": I.P["g_terminal"], "prob": prob, "n_checked": n_checked,
            "paths": {k: v[2] for k, v in paths.items()}}
    return pd.DataFrame(rows), meta, paths


def mval(MD: pd.DataFrame, t: str, pk: str, ck: str) -> float:
    paths = dict((k, p) for k, _, p in PATH_OPTS)[pk]
    cfs = dict((k, c) for k, _, c in CF_OPTS)[ck]
    v = MD[(MD.ticker == t) & MD.growth_basis.isin(paths) & MD.scenario.isin(cfs)].fair
    assert len(v) == len(paths) * len(cfs), (t, pk, ck, len(v))
    return float(np.median(v))


# ---------------------------------------------------------------- V4 读法下的规则改动
def v4_flips(fact: pd.DataFrame, sens: pd.DataFrame) -> pd.DataFrame:
    """V1、V2 改法在 V4 四种读法下的综合判定。V4 均值与中位数直接取 factorial.csv；183 天内目标价只对 ENTG、FORM 替换 V4（取数据审计的敏感性判定），
    不计 V4 时 V4 记“无”。综合按 SPEC 原规则（valuation.composite）重算，并核对均值、中位数两种读法与 factorial.csv 一致。"""
    v4_183 = {}
    for x in sens.itertuples():
        if x.lens == "V4" and "≤ 183 天" in x.case:
            v4_183[x.ticker] = x.verdict
    assert set(v4_183) == set(FOCUS), v4_183
    rows = []
    for lvl, _ in V4_LEVELS:
        src_lvl = "median" if lvl == "median" else "mean"
        for v1, v2, lab in V12_VARIANTS:
            sub = fact[(fact.V1 == v1) & (fact.V2 == v2) & (fact.V3 == "clip") & (fact.V4 == src_lvl) & (fact.V5 == "1.40")]
            assert len(sub) == 18, (lvl, v1, v2, len(sub))
            for r in sub.itertuples():
                parts = r.lenses.split("/")
                if lvl == "le183" and r.ticker in v4_183:
                    parts[3] = v4_183[r.ticker]
                if lvl == "none":
                    parts[3] = V.NA
                vd = V.composite(parts[:4], parts[4])[0]
                if lvl in ("mean", "median"):
                    assert vd == r.verdict, (lvl, v1, v2, r.ticker, vd, r.verdict)
                rows.append({"v4_level": lvl, "V1": v1, "V2": v2, "variant": lab, "ticker": r.ticker, "lenses": "/".join(parts), "verdict": vd})
    F = pd.DataFrame(rows)
    base = F[F.variant == V12_VARIANTS[0][2]].set_index(["v4_level", "ticker"]).verdict
    orig = F[(F.variant == V12_VARIANTS[0][2]) & (F.v4_level == "mean")].set_index("ticker").verdict
    F["base_same_v4"] = [base[(a, b)] for a, b in zip(F.v4_level, F.ticker)]
    F["orig_rule"] = F.ticker.map(orig)
    F["changed_vs_same_v4"] = F.verdict != F.base_same_v4
    return F


# ---------------------------------------------------------------- 主体
def build() -> int:
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    inputs = {
        "composite": VALDIR / "composite.csv",
        "aud_cmp": D_AUD / "comparison.csv", "aud_lens": D_AUD / "lens_effects.csv", "aud_sens": D_AUD / "sensitivity.csv",
        "aud_pt": D_AUD / "price_targets.csv",
        "mul_hist": D_MUL / "history_stats.csv", "mul_peer": D_MUL / "peer_compare.csv", "mul_rel": D_MUL / "relative_stats.csv",
        "mul_cycle": D_MUL / "cycle.csv",
        "int_fv": D_INT / "fair_value.csv", "int_grid": D_INT / "wacc_grid.csv", "int_mc": D_INT / "market_compare.csv",
        "met_fv": D_MET / "fair_values.csv", "met_mix": D_MET / "user_band_mix.csv", "met_fact": D_MET / "factorial.csv",
        "met_fsum": D_MET / "factorial_summary.csv", "met_var": D_MET / "variants_verdicts.csv", "met_cat": D_MET / "variants_catalog.csv",
        "met_base": D_MET / "lens_base_rates.csv", "met_fam": D_MET / "fair_value_families.csv",
        "met_v2": D_MET / "v2_info.csv", "met_grp": D_MET / "group_compare.csv", "met_v1": D_MET / "v1_readings.csv",
        "int_src": D_INT / "sources.csv", "int_inp": D_INT / "inputs.csv", "int_beta": D_INT / "beta.csv",
        "mul_php": D_MUL / "peer_history_position.csv", "mul_cur": D_MUL / "current_multiples.csv",
    }
    X = {k: pd.read_csv(p) for k, p in inputs.items()}
    mul_manifest = D_MUL / "run_manifest.json"
    MREAD = json.loads(mul_manifest.read_text(encoding="utf-8"))["readings"]
    val_manifest = VALDIR / "run_manifest.json"          # 改口径之前的用户口径（09-28，估值阶段记录的 user_band）：只用于一句历史说明
    PREV_BAND = float(json.loads(val_manifest.read_text(encoding="utf-8"))["user_band"])
    comp = X["composite"].set_index("ticker")
    MD, MMETA, _ = market_dcf()
    prob = MMETA["prob"]
    cf_lab = {k: lab.format(**prob) for k, lab, _ in CF_OPTS}
    path_lab = {k: lab for k, lab, _ in PATH_OPTS}

    # ---- 基准率（方法检讨 §5 的家族高估幅度中位数，按用户口径 BAND 计数；方法检讨自己的 *_band 列按 09-28 口径，不用）
    ff = X["met_fam"]
    base_rate = {}
    for fam, key in BASE_RATE_KEY.items():
        o = ff[f"{key}_over_median"].dropna()
        base_rate[fam] = (int((o >= BAND).sum()), int((o <= -BAND).sum()), len(o))
    share_over = {code: base_rate[FAM_CODE[code]][0] / base_rate[FAM_CODE[code]][2] for code in EVEN_POOL}
    even_drop = [c for c in EVEN_POOL if share_over[c] <= EVEN_LO or share_over[c] >= EVEN_HI]
    even_keep = [c for c in ["P", "A", "M", "H", "C"] if c not in even_drop]
    famsets = []
    for k, lab, mem in FAMSETS:
        if k == "S9":
            mem = even_keep
            lab = f"均匀排除：去掉 18 只中判高估比例 ≤ {EVEN_LO:.0%} 或 ≥ {EVEN_HI:.0%} 的家族（去掉{'、'.join(FAM_CODE[c] for c in even_drop)}）"
        famsets.append((k, lab, mem))
    fs_lab = {k: lab for k, lab, _ in famsets}
    fs_mem = {k: mem for k, _, mem in famsets}

    # ---- 家族合理价（家族内取合理价的中位数）
    fv = X["met_fv"]
    pt = X["aud_pt"]

    def est_median(t, ests):
        sub = fv[(fv.ticker == t) & (fv.estimator.isin(ests))].dropna(subset=["fair"])
        assert len(sub) == len(ests), (t, ests)
        return float(sub.fair.median()), sub

    FV = {}
    fam_rows = []
    for t in FOCUS:
        price = float(comp.loc[t, "price"])
        pts = pt[pt.ticker == t].set_index("set")
        d = {}
        for fam, ests in FAMILIES.items():
            f, sub = est_median(t, ests)
            d[fam] = f
            fam_rows.append({"ticker": t, "family": fam, "n": len(sub), "fair": f, "fair_min": float(sub.fair.min()),
                             "fair_max": float(sub.fair.max()), "over": price / f - 1,
                             "members": "；".join(f"{r.estimator} {num(r.fair)}" for r in sub.itertuples())})
        d["Pf"], _ = est_median(t, PEER_FWD)
        d["Pt"], _ = est_median(t, PEER_TTM)
        d["A183"] = float(np.median([pts.loc["≤ 183 天", "mean"], pts.loc["≤ 183 天", "median"]]))
        m = MD[(MD.ticker == t) & (MD.growth_basis == P_ORIG) & MD.scenario.isin(I.SCEN)]
        f = mval(MD, t, *PREF_M)
        fam_rows.append({"ticker": t, "family": "市场同口径 DCF", "n": len(m), "fair": f, "fair_min": float(m.fair.min()),
                         "fair_max": float(m.fair.max()), "over": price / f - 1,
                         "members": f"{P_ORIG}；熊、基准、牛按 {prob['熊']:.0%}、{prob['基准']:.0%}、{prob['牛']:.0%} 加权；范围为熊至牛"})
        ip = X["int_fv"]
        pw = float(ip[(ip.ticker == t) & (ip.scenario == "概率加权")].per_share.iloc[0])
        g = X["int_grid"][X["int_grid"].ticker == t]
        fam_rows.append({"ticker": t, "family": "CAPM 内在价值（复核模型）", "n": len(g), "fair": pw, "fair_min": float(g.fv_pw.min()),
                         "fair_max": float(g.fv_pw.max()), "over": price / pw - 1, "members": "主设定概率加权；范围为 β × ERP 网格"})
        d.update({"P": d["同业相对"], "A": d["分析师目标价"], "H": d["本股历史倍数"], "C": d["CAPM 绝对 DCF"]})
        FV[t] = d
    FAM = pd.DataFrame(fam_rows)

    def famv(t, fam, col="fair"):
        return float(FAM[(FAM.ticker == t) & (FAM.family == fam)][col].iloc[0])

    # ---- 稳健性网格
    grid = []
    for t in FOCUS:
        price = float(comp.loc[t, "price"])
        for sk, slab, mem in famsets:
            mopts = [(pk, ck) for pk, _, _ in PATH_OPTS for ck, _, _ in CF_OPTS] if "M" in mem else [(None, None)]
            for pk, ck in mopts:
                vals = [mval(MD, t, pk, ck) if c == "M" else FV[t][c] for c in mem]
                mid = float(np.median(vals))
                over = price / mid - 1
                grid.append({"ticker": t, "famset": sk, "famset_label": slab, "families": "、".join(FAM_CODE[c] for c in mem),
                             "mktdcf_path": path_lab[pk] if pk else "不用", "mktdcf_cf": cf_lab[ck] if ck else "不用",
                             "is_main": sk == "S0" and (pk, ck) == PREF_M, "pref_mktdcf": pk is None or (pk, ck) == PREF_M,
                             "has_capm_dcf": "C" in mem, "fair_mid": mid, "over": over, "band": band(over),
                             "fam_values": "；".join(f"{FAM_CODE[c]} {num(v)}" for c, v in zip(mem, vals)), "_pk": pk, "_ck": ck})
    G = pd.DataFrame(grid)

    def gcell(t, sk, pk=PREF_M[0], ck=PREF_M[1]):
        g = G[(G.ticker == t) & (G.famset == sk)]
        if "M" in fs_mem[sk]:
            g = g[(g._pk == pk) & (g._ck == ck)]
        assert len(g) == 1, (t, sk, pk, ck)
        return g.iloc[0]

    # ---- 每只的综合
    fsum = X["met_fsum"].set_index("ticker")
    mix = X["met_mix"].set_index("ticker")
    lens_eff, cmpx, sens = X["aud_lens"], X["aud_cmp"], X["aud_sens"]
    hist = X["mul_hist"].set_index(["ticker", "metric"])
    peer = X["mul_peer"].set_index(["target", "variant", "metric"])
    relst = X["mul_rel"].set_index(["target", "variant", "metric"])
    cyc = X["mul_cycle"].set_index(["ticker", "item"])
    cur = X["mul_cur"].set_index("ticker")
    mc = X["int_mc"]
    R, CTX = [], {}
    for t in FOCUS:
        c = comp.loc[t]
        price = float(c.price)
        fams = {"同业相对": FV[t]["P"], "分析师目标价": FV[t]["A"], "市场同口径 DCF": famv(t, "市场同口径 DCF"), "本股历史倍数": FV[t]["H"]}
        vals = sorted(fams.values())
        mid = float(np.median(vals))
        lo, hi = vals[0], vals[-1]
        over = price / mid - 1
        main = gcell(t, "S0")
        assert abs(main.fair_mid - mid) < 1e-9
        g = G[G.ticker == t]
        gA = g[g.pref_mktdcf]                                  # 采用的市场 DCF 口径下，11 种家族组合
        gB = g[g.famset == "S0"]                               # 主口径家族下，15 种市场 DCF 口径
        g_noc = g[~g.has_capm_dcf]
        agree = float((g.band == band(over)).mean())
        stab = "稳健" if agree >= STABLE else "不稳健"
        # 单项改动的读法（相对主口径只改一处）
        readings = [("主口径（本复核采用）", main)]
        for pk, plab, _ in PATH_OPTS:
            if pk != PREF_M[0]:
                readings.append((f"市场同口径 DCF 的增长路径改为“{plab}”", gcell(t, "S0", pk, PREF_M[1])))
        for ck, _, _ in CF_OPTS:
            if ck != PREF_M[1]:
                readings.append((f"市场同口径 DCF 的现金流改为“{cf_lab[ck]}”", gcell(t, "S0", PREF_M[0], ck)))
        for sk, slab, _ in famsets:
            if sk != "S0":
                readings.append((slab, gcell(t, sk)))
        alt = readings[1:]
        rd_over = [(lab, x) for lab, x in alt if x.band == "高估"]
        rd_fair = [(lab, x) for lab, x in alt if x.band == "合理"]
        rd_under = [(lab, x) for lab, x in alt if x.band == "低估"]
        # 数据审计、方法检讨
        n_changed = int((lens_eff[lens_eff.ticker == t].orig_verdict != lens_eff[lens_eff.ticker == t].audit_verdict).sum())
        cst = cmpx[cmpx.ticker == t].status.value_counts()
        share = float(fsum.loc[t, "share_exp"])
        n_exp_comb, n_comb = int(fsum.loc[t, "偏贵"]), int(fsum.loc[t, "n_combos"])
        cause = "数据错误" if n_changed > 0 else ("规则选择" if 0 < share < 1 else "按证据成立")
        # 倍数：本股历史
        h4 = ["ev_sales", "ev_ebitda", "pe_adj", "p_fcf"]
        n_hi = sum(float(hist.loc[(t, m_), "pct_5y"]) >= 80 and float(hist.loc[(t, m_), "pct_10y"]) >= 80 for m_ in h4)
        evs10 = float(hist.loc[(t, "ev_sales"), "pct_10y"])
        peadj10 = float(hist.loc[(t, "pe_adj"), "pct_10y"])
        norm_pe = float(cyc.loc[(t, "pe_adj_at_prior_peak_eps"), "vs_median_10y"])
        eps_vs_peak = float(cyc.loc[(t, "eps_adj_ttm"), "cur_vs_prior_max"])
        # 倍数：同业
        pp = {v: (float(peer.loc[(t, v, "peg"), "premium"]), float(peer.loc[(t, v, "ev_sales_ntm_per_g"), "premium"]),
                  float(peer.loc[(t, v, "pe_ntm"), "premium"]), float(peer.loc[(t, v, "ev_sales_ntm"), "premium"]))
              for v in ("全组", "去低谷")}
        relp = {m_: float(relst.loc[(t, "去低谷", m_), "pct_10y"]) for m_ in ("ev_sales", "ev_ebitda", "pe_adj")}
        mr = MREAD[t]
        # 最接近同业（倍数复核只对 ENTG 指定了 Q）
        q = {}
        if t == "ENTG":
            qq = "Q"
            q = {"peer": qq, "g_t": float(cur.loc[t, "rev_growth_ntm"]), "g_q": float(cur.loc[qq, "rev_growth_ntm"]),
                 "gm_t": float(cur.loc[t, "gross_margin"]), "gm_q": float(cur.loc[qq, "gross_margin"]),
                 "pe_prem": float(cur.loc[t, "pe_ntm"] / cur.loc[qq, "pe_ntm"] - 1), "peg_prem": float(cur.loc[t, "peg"] / cur.loc[qq, "peg"] - 1),
                 "evsg_prem": float(cur.loc[t, "ev_sales_ntm_per_g"] / cur.loc[qq, "ev_sales_ntm_per_g"] - 1),
                 "evs_prem": float(cur.loc[t, "ev_sales_ntm"] / cur.loc[qq, "ev_sales_ntm"] - 1)}
        # 内在价值
        pw = famv(t, "CAPM 内在价值（复核模型）")
        gmin, gmax = famv(t, "CAPM 内在价值（复核模型）", "fair_min"), famv(t, "CAPM 内在价值（复核模型）", "fair_max")
        mkt = float(MMETA["erp"]["exp_ret"])
        mke = MD[(MD.ticker == t) & (MD.growth_basis == P_ORIG) & MD.scenario.isin(I.SCEN)]
        ke_lo, ke_hi = float(mke.implied_ke_at_price.min()), float(mke.implied_ke_at_price.max())
        ke_pw = float(MD[(MD.ticker == t) & (MD.growth_basis == P_ORIG) & (MD.scenario == "概率加权")].implied_ke_at_price.iloc[0])
        mall = MD[(MD.ticker == t) & (MD.scenario != "概率加权")]
        mkt_rel = ("区间跨过市场" if ke_lo <= mkt <= ke_hi else ("全部低于市场" if ke_hi < mkt else "全部高于市场"))
        # 分析师
        pts = pt[pt.ticker == t].set_index("set")
        pt_mean = float(pts.loc["Yahoo 汇总（archive）", "mean"])
        pt_med = float(pts.loc["Yahoo 汇总（archive）", "median"])
        pt_183 = float(pts.loc["≤ 183 天", "mean"])
        pt_183n = int(pts.loc["≤ 183 天", "n"])
        rel_low = sum(v < 50 for v in relp.values())
        exd = pp["去低谷"][:2]
        lens_read = {
            "lens_data_audit": "无影响" if n_changed == 0 else f"{n_changed} 项判定改变",
            "lens_spec_orig": c.verdict,
            "lens_method_rules": "合理（稳健）" if share == 0 else ("偏贵（稳健）" if share == 1 else ("偏贵与合理各半" if 0.3 < share < 0.7 else ("多数偏贵" if share >= 0.7 else "多数合理"))),
            "lens_mult_own_history": "贵" if n_hi >= 2 and norm_pe > 0 else ("中性" if n_hi < 2 else "贵（但盈利处在低谷）"),
            "lens_mult_peers_ex_trough": "贵" if min(exd) > 0.25 else ("便宜" if max(exd) < -0.25 else "不一致或持平"),
            "lens_peer_premium_vs_own_history": "低于往常" if rel_low >= 2 else "与往常相当或更高",
            "lens_mult_overall": mr["verdict"],
            "lens_intrinsic_capm": band(price / pw - 1) + "（对 18 只普遍如此）",
            "lens_intrinsic_market": band(price / fams["市场同口径 DCF"] - 1),
            "lens_analyst": band(price / fams["分析师目标价"] - 1),
            "lens_peer_family": band(price / fams["同业相对"] - 1),
            "lens_own_history_family": band(price / fams["本股历史倍数"] - 1),
        }
        R.append({
            "ticker": t, "asof": ASOF, "price": price, "verdict": verdict_of(over), "fair_low": lo, "fair_mid": mid, "fair_high": hi,
            "over_pct": over, "band_verdict": band(over), "band_n_aggregations": len(g), "band_n_overvalued": int((g.band == "高估").sum()),
            "band_robust": g.band.nunique() == 1, "band_over_min": float(g.over.min()), "band_over_max": float(g.over.max()),
            "band_min_without_capm_dcf": float(g_noc.over.min()), "band_max_without_capm_dcf": float(g_noc.over.max()),
            "band_overvalued_all_include_capm_dcf": bool(g[g.band == "高估"].has_capm_dcf.all()) if (g.band == "高估").any() else False,
            "grid_n_fair": int((g.band == "合理").sum()), "grid_n_under": int((g.band == "低估").sum()),
            "grid_share_same_as_main": agree, "grid_stability": stab,
            "grid_famsets_n": len(gA), "grid_famsets_n_over": int((gA.band == "高估").sum()),
            "grid_famsets_over_min": float(gA.over.min()), "grid_famsets_over_max": float(gA.over.max()),
            "grid_mktdcf_n": len(gB), "grid_mktdcf_n_over": int((gB.band == "高估").sum()),
            "grid_mktdcf_over_min": float(gB.over.min()), "grid_mktdcf_over_max": float(gB.over.max()),
            "dist_to_band_pp": (BAND - over) * 100 if over < BAND else (over - BAND) * 100,
            "readings_overvalued": "；".join(f"{lab}（{pct(x.over, 1)}）" for lab, x in rd_over),
            "readings_fair": "；".join(f"{lab}（{pct(x.over, 1)}）" for lab, x in rd_fair),
            "readings_undervalued": "；".join(f"{lab}（{pct(x.over, 1)}）" for lab, x in rd_under),
            "fair_basis": "四个家族合理价（同业相对、分析师目标价、市场同口径 DCF、本股历史倍数）的中位数；区间为家族最低至最高",
            "mktdcf_path": P_ORIG, "mktdcf_cf_basis": cf_lab[PREF_M[1]],
            "spec_orig_verdict": c.verdict, "spec_orig_lenses": f"V1 {c.V1}、V2 {c.V2}、V3 {c.V3}、V4 {c.V4}、V5 {c.V5}",
            "spec_orig_fair_mid": float(c.fair_mid), "spec_orig_over_mid": float(c.over_mid), "spec_orig_band_mid": c.band_label_mid,
            "earlier_verdict_cause": cause,
            "fam_peer_fair": fams["同业相对"], "fam_peer_over": price / fams["同业相对"] - 1,
            "fam_analyst_fair": fams["分析师目标价"], "fam_analyst_over": price / fams["分析师目标价"] - 1,
            "fam_mktdcf_fair": fams["市场同口径 DCF"], "fam_mktdcf_over": price / fams["市场同口径 DCF"] - 1,
            "fam_mktdcf_min": famv(t, "市场同口径 DCF", "fair_min"), "fam_mktdcf_max": famv(t, "市场同口径 DCF", "fair_max"),
            "fam_mktdcf_all_min": float(mall.fair.min()), "fam_mktdcf_all_max": float(mall.fair.max()),
            "fam_hist_fair": fams["本股历史倍数"], "fam_hist_over": price / fams["本股历史倍数"] - 1,
            "fam_peer_fwd_fair": FV[t]["Pf"], "fam_peer_ttm_fair": FV[t]["Pt"], "fam_analyst_183_fair": FV[t]["A183"],
            "capm_dcf_method_fair": famv(t, "CAPM 绝对 DCF"), "capm_dcf_method_over": price / famv(t, "CAPM 绝对 DCF") - 1,
            "intrinsic_capm_fair_pw": pw, "intrinsic_capm_over": price / pw - 1, "intrinsic_capm_grid_min": gmin, "intrinsic_capm_grid_max": gmax,
            "intrinsic_mkt_ke_lo": ke_lo, "intrinsic_mkt_ke_hi": ke_hi, "intrinsic_mkt_ke_pw": ke_pw, "market_exp_ret": mkt,
            "audit_n_items": int(cst.sum()), "audit_n_diff": int(cst.get("差异", 0)), "audit_n_small": int(cst.get("小差异", 0)),
            "audit_lens_changed": n_changed,
            "method_factorial_share_exp": share, "method_factorial_n_exp": n_exp_comb, "method_factorial_n": n_comb,
            "mult_hist_n_ge80_of4": n_hi, "mult_evs_pct10y": evs10, "mult_peadj_pct10y": peadj10,
            "mult_pe_at_prior_peak_eps_vs_med10y": norm_pe, "mult_eps_ttm_vs_prior_peak": eps_vs_peak,
            "mult_verdict_full": mr["verdict_full"], "mult_verdict_ex_trough": mr["verdict_detrough"], "mult_peer_label": mr["peer"],
            "mult_rel_hist": mr["rel_hist"],
            "peer_peg_prem_all": pp["全组"][0], "peer_peg_prem_ex_trough": pp["去低谷"][0],
            "peer_evg_prem_all": pp["全组"][1], "peer_evg_prem_ex_trough": pp["去低谷"][1],
            "peer_pe_ntm_prem_ex_trough": pp["去低谷"][2], "peer_evs_ntm_prem_ex_trough": pp["去低谷"][3],
            "peer_rel_pct10y_evs_ex_trough": relp["ev_sales"], "peer_rel_pct10y_evebitda_ex_trough": relp["ev_ebitda"],
            "peer_rel_pct10y_peadj_ex_trough": relp["pe_adj"],
            "closest_peer": q.get("peer", ""), "closest_pe_ntm_prem": q.get("pe_prem", np.nan), "closest_peg_prem": q.get("peg_prem", np.nan),
            "closest_evsg_prem": q.get("evsg_prem", np.nan), "closest_evs_ntm_prem": q.get("evs_prem", np.nan),
            "pt_mean": pt_mean, "pt_median": pt_med, "pt_recent183_mean": pt_183, "pt_recent183_n": pt_183n,
            "mkt_rel": mkt_rel, **lens_read,
        })
        CTX[t] = {"pp": pp, "relp": relp, "pts": pts, "c": c, "q": q, "rd_over": rd_over, "rd_fair": rd_fair, "rd_under": rd_under,
                  "readings": readings, "g": g, "gA": gA, "gB": gB}
    OUT = pd.DataFrame(R)

    # ---- V4 读法下的规则改动
    fact = X["met_fact"].copy()
    fact["V5"] = fact["V5"].astype(str)
    V4F = v4_flips(fact, sens)

    # ---- 规则改动对 18 只的影响（单项，V4 平均目标价）
    var = X["met_var"].set_index("ticker")
    cat = X["met_cat"].set_index("key")
    rule_rows = []
    for key in cat.index:
        if key == "base" or key not in var.columns:
            continue
        ch = {tk: (var.loc[tk, "base"], var.loc[tk, key]) for tk in var.index if var.loc[tk, key] != var.loc[tk, "base"]}
        if not any(tk in ch for tk in FOCUS):
            continue
        rule_rows.append({"key": key, "label": cat.loc[key, "label"], "defensible": cat.loc[key, "defensible"], "changes": ch})
    # 用户口径（BAND）：原区间中点 与 不含 DCF 的 3 家族 对 18 只。判定按 BAND 从高估幅度重算（composite.csv 的 band_label_mid、
    # 方法检讨的 *_band 与 robust_band 按 09-28 口径，不用）；方法检讨 7 种汇总都判同一档时记该档，否则记“取决于估计组合”
    def robust7(tk):
        bs = {band(float(mix.loc[tk, k_])) for k_, _ in MIX_COLS}
        return bs.pop() if len(bs) == 1 else "取决于估计组合"
    B18 = pd.DataFrame([{"ticker": tk, "spec": comp.loc[tk, "verdict"], "orig_mid_band": band(float(comp.loc[tk, "over_mid"])),
                         "orig_over": float(comp.loc[tk, "over_mid"]), "fam3": float(mix.loc[tk, "fam3"]), "fam3_band": band(float(mix.loc[tk, "fam3"])),
                         "robust_band": robust7(tk), "user": comp.loc[tk, "user_0928"]} for tk in mix.index])
    # 各估计与视角在 18 只中的判高估个数（按 BAND；归属：原区间中点 F0、V3 DCF 价 F2、F3、SPEC 的 V3 视角）
    lens_base = X["met_base"].set_index("lens")
    cnt = {e: (int((fv[fv.estimator == e].over >= BAND).sum()), int(fv[fv.estimator == e].over.notna().sum()))
           for e in ("F0_orig_mid", "F2_v3_clip", "F3_v3_yf")}
    assert cnt["F0_orig_mid"][0] == int((B18.orig_mid_band == "高估").sum())
    v3_exp, v3_n = int(lens_base.loc["V3", "n_exp"]), int(lens_base.loc["V3", "n_avail"])
    # 报告正文引用的其他复核数字（全部从 CSV 读取）
    v2i = X["met_v2"].set_index("spec")
    grp = X["met_grp"].set_index("ticker")
    v1r = X["met_v1"].set_index("ticker")
    src = X["int_src"].set_index("key")
    inpx = X["int_inp"].set_index(["ticker", "key"])
    beta = X["int_beta"]
    php = X["mul_php"]
    php = php[(php.metric == "ev_sales") & php.pct_10y.notna() & ~php.ticker.isin(FOCUS)]
    sens_v = {(x.ticker, x.case): x.value for x in sens.itertuples()}
    pe_old_dep = next(v for (tk, cs), v in sens_v.items() if tk == "ENTG" and "折旧年限" in cs)
    pe_restr = next(v for (tk, cs), v in sens_v.items() if tk == "FORM" and "重组费用" in cs)
    ebitda_gap = float(cmpx[(cmpx.ticker == "ENTG") & cmpx.item.str.contains("EBITDA")].rel_diff.iloc[0])
    v2_margin = str(v2i.loc["base_gm", "primary_margin"])
    v2_margin_label = "毛利率" if v2_margin == "gross_margin_ttm" else "营业利润率"
    F_ = {
        "v2_adj_r2": float(v2i.loc["base_gm", "adj_r2"]), "v2_margin_coef": float(v2i.loc["base_gm", "coef_" + v2_margin]),
        "v2_margin_p": float(v2i.loc["base_gm", "p_" + v2_margin]),
        "grp_adj_r2": float(grp.loc["FORM", "grp_reg_adj_r2"]), "grp_n": int(grp.loc["FORM", "grp_reg_n"]),
        "form_evs_pct": float(v1r.loc["FORM", "evs_pct"]), "form_pe_pct": float(v1r.loc["FORM", "pe_pct"]),
        "form_gm_bp": float(src.loc["FORM_4q_gm_bp", "value"]), "form_m_guide": float(inpx.loc[("FORM", "m_guide"), "value"]),
        "beta_lo": float(beta.beta_raw.min()), "beta_hi": float(beta.beta_raw.max()), "beta_n": int(beta.groupby("ticker").size().max()),
        "capm_wacc_lo": float(X["int_fv"][X["int_fv"].ticker.isin(FOCUS)].wacc.min()), "capm_wacc_hi": float(X["int_fv"][X["int_fv"].ticker.isin(FOCUS)].wacc.max()),
        "grp_n_entg": int(re.search(r"其他成员 (\d+) 只", fv[(fv.ticker == "ENTG") & (fv.estimator == "F6_grp_evs")].note.iloc[0]).group(1)),
        "php_n": len(php), "php_hi": int((php.pct_10y >= 80).sum()),
        "entg_wd": float(MD[MD.ticker == "ENTG"].debt_weight.iloc[0]),
        "pe_entg": float(cur.loc["ENTG", "pe_gaap"]), "pe_form": float(cur.loc["FORM", "pe_gaap"]),
        "pe_old_dep": float(pe_old_dep), "pe_restr": float(pe_restr), "ebitda_gap": ebitda_gap,
        "form_eps2y": float(cur.loc["FORM", "eps_cagr_2y"]),
        "n_analysts_lo": int(min(cur.loc[t_, "eps_n_analysts"] for t_ in FOCUS)), "n_analysts_hi": int(max(cur.loc[t_, "eps_n_analysts"] for t_ in FOCUS)),
    }

    # ---- 写 CSV
    OUT.to_csv(OUT_CSV, index=False, encoding="utf-8")
    G.drop(columns=["_pk", "_ck"]).to_csv(OUT_GRID, index=False, encoding="utf-8")
    MD.to_csv(OUT_MDCF, index=False, encoding="utf-8")
    V4F.to_csv(OUT_V4, index=False, encoding="utf-8")

    # ---- V4 读法的摘要（报告 §0、§5 共用）
    def v4_changed(lvl, lab):
        s = V4F[(V4F.v4_level == lvl) & (V4F.variant == lab) & V4F.changed_vs_same_v4]
        return [(r.ticker, r.base_same_v4, r.verdict) for r in s.itertuples()]

    def names_txt(ch):
        return ("改变 " + "、".join(f"{tk}（{a_} → {b_}）" for tk, a_, b_ in ch)) if ch else "不改变任何名字"

    v4_short = {"mean": "平均目标价", "median": "目标价中位数", "le183": "183 天内目标价", "none": "不计 V4"}
    v4_phrase = {"mean": "V4 用平均目标价", "median": "V4 用目标价中位数", "le183": "V4 用 183 天内目标价", "none": "V4 不计入"}

    def v4_sentence(lab):
        parts = [f"{v4_phrase[lvl]}时{names_txt(v4_changed(lvl, lab))}" for lvl, _ in V4_LEVELS]
        return "；".join(parts)

    def form_v4(lvl, lab):
        return V4F[(V4F.v4_level == lvl) & (V4F.variant == lab) & (V4F.ticker == "FORM")].verdict.iloc[0]

    # ---- 报告
    L: list[str] = []
    a = L.append
    er, fr = OUT[OUT.ticker == "ENTG"].iloc[0], OUT[OUT.ticker == "FORM"].iloc[0]

    def fband(r) -> dict:
        """四个计入家族各自按用户口径 BAND 的判定。"""
        return {"同业相对": band(r.fam_peer_over), "分析师目标价": band(r.fam_analyst_over),
                "市场同口径 DCF": band(r.fam_mktdcf_over), "本股历史倍数": band(r.fam_hist_over)}

    def br(f):
        return f"18 只中判高估 {base_rate[f][0]}/{base_rate[f][2]}" if f in base_rate else "未对 18 只计算"
    a(f"# ENTG、FORM 估值复核：综合结论（{ASOF} 收盘）")
    a("")
    a("由 `src/cc14/sell/recheck/synthesis.py` 生成，数字全部来自四份复核的 CSV 与本脚本的计算（逐只见 `recheck.csv`，网格逐格见 `recheck_grid.csv`）。研究用途，不下单。"
      "四份复核：`data_audit/`（数据审计）、`multiples/`（倍数与聚焦同业）、`intrinsic/`（内在价值）、`method/`（规则检讨）。")
    a("")
    if ASOF == "2026-10-02":     # 10-02 那一期的修订说明；其后各期见 git 历史
      a("本版修订（2026-10-04，综合评审意见）：稳健性改用固定写在脚本常量里、对两只相同、覆盖评审列出的全部改法的网格（§3），不再只在 10 种挑定的汇总方式里看；"
      "“不能区分名字”不再作为排除家族的理由（§1）；市场同口径 DCF 报告全部三条增长路径并说明采用哪条，现金流改为与内在价值复核相同的熊、基准、牛概率加权（上一版只取基准与两种牛市情景，没有熊市）；"
      "V1、V2 改法的影响按 V4 的四种读法分别列出（§5）；倍数复核对 ENTG 的总标签写入 §2 并加以权衡；更正了“18 只中 13 只”的归属（§0）。")
      a("")
    a("## 0. 结论")
    a("")
    rows = []
    for r in R:
        rows.append([r["ticker"], num(r["price"]), f"**{r['verdict']}**（{r['grid_stability']}）", f"{num(r['fair_low'])} 至 {num(r['fair_high'])}", num(r["fair_mid"]),
                     pct(r["over_pct"], 1), f"{r['band_verdict']}（网格 {r['band_n_overvalued']}/{r['band_n_aggregations']} 格判高估，范围 {pct(r['band_over_min'])} 至 {pct(r['band_over_max'])}）",
                     f"{r['spec_orig_verdict']}（{r['spec_orig_lenses']}）", r["earlier_verdict_cause"]])
    L += md_table(["代码", "现价", "复核结论", "合理价区间", "中点", "高估幅度（现价 ÷ 中点 − 1）", f"用户 {BT} 口径", f"{ASOF_S} 原判定", "原判定的性质（SPEC 规则下）"], rows)
    a("")
    # FORM
    a(f"- **FORM：{fr.verdict}（{fr.grid_stability}）。** 合理价中点 {num(fr.fair_mid)} 美元，现价 {num(fr.price)} 美元，高出 {pct(fr.over_pct, 0, False)}。"
      f"网格 {fr.band_n_aggregations} 格中 {fr.band_n_overvalued} 格判高估（{pct(fr.band_over_min)} 至 {pct(fr.band_over_max)}）。"
      f"偏贵的幅度不确定：同业相对 {pct(fr.fam_peer_over)}，市场同口径 DCF {pct(fr.fam_mktdcf_over)}，本股历史倍数 {pct(fr.fam_hist_over)}，分析师目标价 {pct(fr.fam_analyst_over)}；"
      + "四个计入家族中不判高估的：" + ("、".join(f"{f}（{br(f)}）" for f, b in fband(fr).items() if b != "高估") or "无") + "。")
    if fr.spec_orig_verdict == "合理":
      a(f"  - 原判定“合理”是**规则选择**，不是数据错误：数据审计 {fr.audit_n_items} 项对账，代回后 V1 至 V5 没有一项改变；"
      f"在方法检讨的 {fr.method_factorial_n} 种可辩护规则组合中 {fr.method_factorial_n_exp} 种（{pct(fr.method_factorial_share_exp, 0, False)}）判偏贵。"
      f"原判定落在“合理”一侧，靠的是 SPEC 未写定的读法：V1 把 EV/Sales 与 P/E 按“两项都满足”合成（FORM 的 EV/Sales 分位 {num(F_['form_evs_pct'], 1)}、P/E 分位 {num(F_['form_pe_pct'], 1)}，P/E 离 80 分位差 {num(80 - F_['form_pe_pct'], 1)}），"
      f"V2 用 29 只回归（调整 R² {num(F_['v2_adj_r2'], 3)}，{v2_margin_label}系数 {num(F_['v2_margin_coef'], 2)}，p = {num(F_['v2_margin_p'], 2)}）而不是同行业比较；"
      + ("另外 V4 用平均目标价时是“贵”，用中位数或 183 天内目标价时是“中性”，这一项也在两侧之间（§5）。" if ASOF == "2026-10-02" else "V4 各读法见 §5。"))
    else:
        a(f"  - 规格五项的原判定为“{fr.spec_orig_verdict}”（{fr.spec_orig_lenses}）；数据审计 {fr.audit_n_items} 项对账，"
          f"方法检讨的 {fr.method_factorial_n} 种可辩护规则组合中 {fr.method_factorial_n_exp} 种（{pct(fr.method_factorial_share_exp, 0, False)}）判偏贵。")
    # ENTG
    ce = CTX["ENTG"]
    q = ce["q"]
    e_over = er.verdict == "偏贵"
    a(f"- **ENTG：{er.verdict}（{er.grid_stability}）。** 主口径合理价中点 {num(er.fair_mid)} 美元，现价 {num(er.price)} 美元，高出 {pct(er.over_pct, 1, False)}，"
      f"{'高于' if er.over_pct >= BAND else '低于'} {LT} 线 {num(er.dist_to_band_pp, 1)} 个百分点。网格 {er.band_n_aggregations} 格中 {er.band_n_overvalued} 格判高估（{pct(er.band_over_min)} 至 {pct(er.band_over_max)}），"
      f"与主口径同判定的占 {pct(er.grid_share_same_as_main, 0, False)}；采用的市场 DCF 口径下 {er.grid_famsets_n} 种家族组合中 {er.grid_famsets_n_over} 种判高估，"
      f"主口径的四个家族下 {er.grid_mktdcf_n} 种市场 DCF 口径中 {er.grid_mktdcf_n_over} 种判高估。")
    for r_ in (er, fr):
        v_prev = verdict_of(r_.over_pct, PREV_BAND)
        if v_prev != r_.verdict:
            a(f"  - 按此前的 ±{PREV_BAND:.0%} 口径，{r_.ticker} 为{v_prev}（{pct(r_.over_pct, 1)}，{'低于' if r_.over_pct < PREV_BAND else '高于'} {PREV_BAND:.0%}）；"
              f"用户 {BAND_DATE} 把口径改为 {BT}，{r_.ticker} 现为{r_.verdict}。")
    a("  - 相对主口径只改一处时，判偏贵的读法：" + (er.readings_overvalued or "无") + "。")
    a("  - 判合理的读法：" + (er.readings_fair or "无") + "。" + (f"判低估的读法：{er.readings_undervalued}。" if er.readings_undervalued else ""))
    if q:
        a(f"  - 网格之外，倍数复核对 ENTG 的总标签是“{er.lens_mult_overall}”（全组同业 {er.mult_verdict_full}，去低谷同业 {er.mult_verdict_ex_trough}），"
          f"最强的一条是业务最接近、NTM 营收增速相同（{pct(q['g_t'], 1, False)} 对 {pct(q['g_q'], 1, False)}）的 {q['peer']}：NTM P/E 溢价 {pct(q['pe_prem'])}，"
          f"EV/NTM 营收 ÷ 营收增速溢价 {pct(q['evsg_prem'])}（PEG 溢价 {pct(q['peg_prem'])}）。按 {q['peer']} 的 NTM P/E 定价，现价高出 {pct(q['pe_prem'], 0, False)}，属于偏贵的读法。"
          f"反方向：ENTG 对去低谷同业的溢价处在自身 10 年的 {num(er.peer_rel_pct10y_evs_ex_trough, 0)}（EV/Sales）、{num(er.peer_rel_pct10y_evebitda_ex_trough, 0)}（EV/EBITDA）、"
          f"{num(er.peer_rel_pct10y_peadj_ex_trough, 0)}（调整后 P/E）分位，即相对同业是 10 年里最便宜的时候；本股历史高位在板块里普遍（§6）。"
          f"本复核把 {q['peer']} 一条记为支持偏贵的独立证据，但不放进同业家族：同业家族的 F6、F7 用同行业组其他 {F_['grp_n_entg']} 只的中位数，{q['peer']} 上市不足一年、只有一家。")
    a(f"  - 本复核采用主口径，ENTG 记为**{er.verdict}**，同时标为不稳健。理由：(1) 不按“能否区分名字”排除任何家族，四个家族全部保留；"
      f"(2) DCF 家族的折现率取市场预期回报 {pct(MMETA['erp']['exp_ret'], 2, False)}，问的是“只要求与标普 500 相同的回报时值多少”，CAPM 版（β 大于 1 时要求更高回报）作为网格中的两格；"
      f"(3) 增长路径取“{P_ORIG}”，它与解出市场回报的假设最接近（2026、2027 年仍用公司一致预期，增速作用于营收），另两条一宽一严；(4) 现金流按内在价值复核自己的熊、基准、牛权重加权。"
      "这四项和稳健性网格是看过三条路径的试算数字之后才定的，没有预先登记；其中路径与现金流两项偏好都使 ENTG 更贵，网格同时列出其他选择的结果。")
    prev = gcell("ENTG", "S0", "p_prev2", "cf_prev").over
    only_path = gcell("ENTG", "S0", PREF_M[0], "cf_prev").over
    only_cf = gcell("ENTG", "S0", "p_prev2", PREF_M[1]).over
    mv = lambda x0, x1: "更贵" if x1 > x0 else ("更便宜" if x1 < x0 else "不变")  # noqa: E731
    a(f"  - 与上一版的差别：上一版主口径 {pct(prev, 1)}；只把路径换成“{P_ORIG}”为 {pct(only_path, 1)}（{mv(prev, only_path)}），"
      f"只把现金流换成概率加权为 {pct(only_cf, 1)}（{mv(prev, only_cf)}），两项都换为 {pct(er.over_pct, 1)}。"
      + ("两处修订都使 ENTG 更贵，不是朝有利于原结论“合理”的方向挑口径。" if only_path > prev and only_cf > prev else ""))
    q_over = bool(q) and band(q["pe_prem"]) == "高估"
    n_alt = len(ce["rd_over"]) + (1 if q_over else 0)
    if e_over:
        a(f"  - 结论的条件：主口径、上面 {len(ce['rd_over'])} 种判偏贵读法" + (f"与按 {q['peer']} 定价" if q_over else "") + "下 ENTG 偏贵；"
          f"按上面 {len(ce['rd_fair']) + len(ce['rd_under'])} 种判合理或低估的读法，以及 SPEC 原规则"
          f"（{er.method_factorial_n} 种可辩护组合判偏贵 {er.method_factorial_n_exp} 种），它是合理。本复核采用主口径，因此记偏贵；"
          f"它离 {LT} 线只有 {num(er.dist_to_band_pp, 1)} 个百分点，网格中与主口径同判定的只占 {pct(er.grid_share_same_as_main, 0, False)}，不宜当作“明确偏贵”使用。")
    else:
        a(f"  - 结论的条件：采用上面 {n_alt} 种判偏贵读法中的任一种（含按 {q.get('peer', '最接近同业')} 定价），ENTG 应记为偏贵；按主口径与其余读法，以及 SPEC 原规则"
          f"（{er.method_factorial_n} 种可辩护组合判偏贵 {er.method_factorial_n_exp} 种），它是合理。本复核采用主口径，因此记合理；"
          f"它离 {LT} 线只有 {num(er.dist_to_band_pp, 1)} 个百分点，不宜当作“明确不贵”使用。")
    eb = fband(er)
    hi_e = [f for f, b in eb.items() if b == "高估"]
    ok_e = [f for f, b in eb.items() if b == "合理"]

    e_txt = (f"ENTG 在主口径下成立（{pct(er.over_pct, 1)}），在上面列出的判合理读法下不成立，属于边缘" if e_over
             else f"ENTG 在主口径下不成立（{pct(er.over_pct, 1)}），在上面列出的判偏贵读法下成立，属于边缘")
    a(f"- 用户“ENTG、FORM 也偏贵”的判断：FORM {'成立' if fr.verdict == '偏贵' else '不成立'}，网格中{fr.grid_stability}；{e_txt}。"
      f"ENTG 四个计入家族中判高估的是{'、'.join(f'{f}（{pct(getattr(er, FCOL[f]))}，{br(f)}）' for f in hi_e) or '无'}，"
      f"判合理的是{'、'.join(f'{f}（{pct(getattr(er, FCOL[f]))}，{br(f)}）' for f in ok_e) or '无'}"
      + (f"；两组各两个，主口径中点落在两组之间，所以离 {LT} 线很近。" if len(hi_e) == 2 and len(ok_e) == 2 else "。")
      + "区分名字能力弱的家族两个方向都有，本版不据此排除任何一个（§1）。")
    ob_e, ob_f = band(er.spec_orig_over_mid), band(fr.spec_orig_over_mid)
    a(f"- 原判定表里其实已经出现过“高估”：按原合理价区间中点（composite.csv）套 {BT}，ENTG {pct(er.spec_orig_over_mid)}（{ob_e}）、FORM {pct(fr.spec_orig_over_mid)}（{ob_f}）。"
      f"那个中点（V2 回归隐含价与 V3 一致预期 DCF 价的中点）在 18 只中判高估 {cnt['F0_orig_mid'][0]}/{cnt['F0_orig_mid'][1]} 只；"
      f"其中 V3 一致预期 DCF 价单独套 {BT}，β 截到 2.0 时判高估 {cnt['F2_v3_clip'][0]}/{cnt['F2_v3_clip'][1]} 只，用 yfinance β 时 {cnt['F3_v3_yf'][0]}/{cnt['F3_v3_yf'][1]} 只；"
      f"SPEC 的 V3 视角判“贵” {v3_exp}/{v3_n} 只。这可能是“两只也偏贵”这一印象的来源之一。")
    a(f"- 数据错误：四份复核共发现的数据与口径问题都没有改变任何一只的结论（§4）。其中两处方向相反：ENTG 2026 年延长折旧年限抬高了 GAAP 利润（按旧年限 P/E 由 {num(F_['pe_entg'], 1)} 升到 {num(F_['pe_old_dep'], 1)}）；"
      f"FORM 的 GAAP 利润被重组费用压低（税前全额加回后 P/E 由 {num(F_['pe_form'], 1)} 降到 {num(F_['pe_restr'], 1)}）。")
    lab_v1, lab_v2m, lab_v2r = V12_VARIANTS[1][2], V12_VARIANTS[2][2], V12_VARIANTS[3][2]
    a(f"- 规则改动（§5，须用户决定后对 18 只一并生效）：建议 V1 改为“两项平均”、V2 改为同行业比较。它们改变哪些名字取决于 V4 怎么读："
      f"V1 两项平均单独采用，{v4_sentence(lab_v1)}。V2 同行业中位数单独采用，{v4_sentence(lab_v2m)}。"
      f"上一版“两项各自单独采用都只改变 FORM”只在 V4 用平均目标价时成立。")
    a("")

    # §1 合理价
    a("## 1. 合理价怎么定")
    a("")
    a("合理价取四个家族各自合理价的中位数，区间取家族之间的最低至最高。四个家族：同业相对（方法检讨 F1、F6、F7、F8）、分析师目标价（F4、F5）、"
      "本股历史倍数（F9、F10），以及本脚本计算的市场同口径 DCF。家族内取合理价的中位数。")
    a("")
    a(f"各家族在 18 只中判高估的个数（方法检讨 §5 的家族高估幅度中位数，按用户 {BT} 口径计数；市场同口径 DCF 只对 ENTG、FORM 计算过，没有这一比例）：")
    a("")
    rows = [[f, f"{base_rate[f][0]}", f"{base_rate[f][1]}", f"{base_rate[f][2]}", pct(base_rate[f][0] / base_rate[f][2], 0, False)]
            for f in ("同业相对", "分析师目标价", "本股历史倍数", "CAPM 绝对 DCF")]
    L += md_table(["家族（方法检讨 §5）", "判高估", "判低估", "可判定", "判高估比例"], rows)
    a("")
    a(f"“不能区分名字”怎么处理：上一版用它排除了 CAPM 绝对 DCF（判高估 {base_rate['CAPM 绝对 DCF'][0]}/{base_rate['CAPM 绝对 DCF'][2]}），却保留了同样区分力弱的分析师目标价"
      f"（{base_rate['分析师目标价'][0]}/{base_rate['分析师目标价'][2]}）与本股历史倍数（{base_rate['本股历史倍数'][0]}/{base_rate['本股历史倍数'][2]}），标准不一致。"
      f"本版**不再用它排除任何家族**；按同一标准均匀排除（判高估比例 ≤ {EVEN_LO:.0%} 或 ≥ {EVEN_HI:.0%} 的家族都去掉，即去掉{'、'.join(FAM_CODE[c] for c in even_drop)}）作为网格的一格（§3 的 S9）。")
    a("")
    a(f"DCF 家族只能取一个折现率。主口径取市场预期回报：Damodaran 标普 500 隐含回报 {pct(MMETA['erp']['exp_ret'], 2, False)}（{MMETA['erp']['date']}），"
      "问的是“若只要求与标普 500 相同的预期回报，值多少”。"
      f"CAPM 版在 β 大于 1 时要求更高的回报（内在价值复核主设定 WACC {pct(F_['capm_wacc_lo'], 1, False)} 至 {pct(F_['capm_wacc_hi'], 1, False)}），对 β 加溢价；"
      "两种都是可辩护的读法，CAPM 版放在网格里（S5 加入、S6 替换），不再说成“没有区分度所以不用”。")
    a("")
    e = MMETA["erp"]
    a(f"增长路径（`intrinsic.market_paths` 的三条，2026、2027 年都用一致预期）：Damodaran 的市场隐含回报是按标普 500 未来五年增速 {pct(e['growth'], 2, False)}、"
      f"之后按 10 年期美债 {pct(e['tbond'], 2, False)} 永续增长解出的。")
    a("")
    rows = [[P_ORIG, MMETA["paths"][P_ORIG], "**采用**：2026 至 2030 五年高增长，2031 年起按美债收益率永续，与解出市场回报的假设最接近"],
            [P_CONV, MMETA["paths"][P_CONV], f"2031 至 2035 年仍给高于 {pct(e['tbond'], 2, False)} 的增速，比市场假设宽，合理价偏高"],
            [P_GONLY, MMETA["paths"][P_GONLY], f"终值增长用本模型的 {pct(MMETA['g_model_terminal'], 0, False)}，而折现率是按 {pct(e['tbond'], 2, False)} 永续解出的，口径不一致，比市场假设严，合理价偏低"]]
    L += md_table(["路径", "设定", "评价"], rows)
    a("")
    a(f"现金流：内在价值复核的熊、基准、牛三种情景按 {prob['熊']:.0%}、{prob['基准']:.0%}、{prob['牛']:.0%} 加权（与其 CAPM 版的权重相同）。"
      "上一版取“基准、基准 + 牛市利润率、牛”三者的中位数，没有熊市，等于只取偏乐观的一侧；它与“只用基准”都放在网格里。")
    a("")
    for t in FOCUS:
        r = OUT[OUT.ticker == t].iloc[0]
        a(f"**{t}**（现价 {num(r.price)}）")
        a("")
        rows = []
        for fam in MAIN_FAMS + ["CAPM 绝对 DCF", "CAPM 内在价值（复核模型）"]:
            x = FAM[(FAM.ticker == t) & (FAM.family == fam)].iloc[0]
            tag = "计入" if fam in MAIN_FAMS else ("网格 S5、S6" if fam == "CAPM 绝对 DCF" else "不计入，作对照")
            rows.append([fam, tag, num(x.fair), f"{num(x.fair_min)} 至 {num(x.fair_max)}", pct(x.over), band(x.over), x.members])
        L += md_table(["家族", "用途", "合理价", "家族内范围", "现价 ÷ 合理价 − 1", BT, "构成"], rows)
        a("")
        a(f"中点 = 四个计入家族的中位数 {num(r.fair_mid)}；区间 {num(r.fair_low)} 至 {num(r.fair_high)}。")
        a("")
    a(f"市场同口径 DCF 明细（`recheck_mktdcf.csv`；股东折现率 = 市场隐含回报，按现价市值权重换成 WACC；现价下的股东隐含回报与 `intrinsic/market_compare.csv` 共有的 {MMETA['n_checked']} 行逐行核对一致）：")
    a("")
    rows = []
    for t in FOCUS:
        for pk, plab, _ in PATH_OPTS[:3]:
            sub = MD[(MD.ticker == t) & (MD.growth_basis == plab)].set_index("scenario")
            rows.append([t, plab, pct(float(sub.wacc_at_market_ret.iloc[0]), 2, False)]
                        + [f"{num(float(sub.loc[s_, 'fair']))}（{pct(float(sub.loc[s_, 'over']))}）" for s_ in ("熊", "基准", "基准 + 牛市利润率", "牛", "概率加权")]
                        + [pct(float(sub.loc["概率加权", "implied_ke_at_price"]), 2, False)])
    L += md_table(["代码", "增长路径", "折现率（WACC）", "熊", "基准", "基准 + 牛市利润率", "牛", "概率加权", "现价下的股东隐含回报（概率加权）"], rows)
    a("")

    # §2 各视角
    a("## 2. 各视角说了什么")
    a("")
    for t in FOCUS:
        r = OUT[OUT.ticker == t].iloc[0]
        cx = CTX[t]
        pp, relp, q = cx["pp"], cx["relp"], cx["q"]
        a(f"**{t}**")
        a("")
        rows = [
            ["数据审计", f"对账 {r.audit_n_items} 项：差异 {r.audit_n_diff}、小差异 {r.audit_n_small}；代回 V1 至 V5 后改变的判定 {r.audit_lens_changed} 项", r.lens_data_audit],
            ["SPEC 原规则", f"{r.spec_orig_lenses}；综合 {r.spec_orig_verdict}", r.lens_spec_orig],
            [f"规则检讨（{r.method_factorial_n} 种可辩护组合）", f"判偏贵 {r.method_factorial_n_exp}/{r.method_factorial_n}（{pct(r.method_factorial_share_exp, 0, False)}）", r.lens_method_rules],
            ["倍数复核的总标签（该复核自定的三条规则）", f"全组同业 {r.mult_verdict_full}，去低谷同业 {r.mult_verdict_ex_trough}；同业层面 {r.mult_peer_label}；对同业溢价相对本股 10 年常态 {r.mult_rel_hist}",
             r.lens_mult_overall],
            ["倍数：本股历史", f"EV/Sales、EV/EBITDA、调整后 P/E、P/FCF 中 {r.mult_hist_n_ge80_of4} 项同时 ≥ 5 年与 10 年 80 分位；EV/Sales 10 年 {num(r.mult_evs_pct10y, 0)} 分位；"
             f"按此前最高调整后 EPS 重算的 P/E 仍高于 10 年中位数 {pct(r['mult_pe_at_prior_peak_eps_vs_med10y'])}；TTM 调整后 EPS 相对此前最高 {pct(r.mult_eps_ttm_vs_prior_peak)}", r.lens_mult_own_history],
            ["倍数：聚焦同业", f"PEG 溢价 全组 {pct(pp['全组'][0])}、去低谷 {pct(pp['去低谷'][0])}；EV/NTM 营收 ÷ 营收增速 溢价 全组 {pct(pp['全组'][1])}、去低谷 {pct(pp['去低谷'][1])}；"
             f"去低谷 NTM P/E {pct(pp['去低谷'][2])}、EV/NTM 营收 {pct(pp['去低谷'][3])}",
             f"{r.lens_mult_peers_ex_trough}（同业家族合理价 {pct(r.fam_peer_over)}，{r.lens_peer_family}）"],
        ]
        if q:
            rows.append([f"倍数：业务最接近的同业 {q['peer']}", f"NTM 营收增速 {pct(q['g_t'], 1, False)} 对 {pct(q['g_q'], 1, False)}，毛利率 {pct(q['gm_t'], 1, False)} 对 {pct(q['gm_q'], 1, False)}；"
                         f"NTM P/E 溢价 {pct(q['pe_prem'])}，EV/NTM 营收溢价 {pct(q['evs_prem'])}，EV/NTM 营收 ÷ 营收增速溢价 {pct(q['evsg_prem'])}，PEG 溢价 {pct(q['peg_prem'])}；"
                         f"{q['peer']} 上市不足一年，只有当前比较", "贵（单一同业）"])
        rows += [
            ["对同业的溢价与自身 10 年常态比（去低谷同业）", f"EV/Sales {num(relp['ev_sales'], 0)} 分位、EV/EBITDA {num(relp['ev_ebitda'], 0)} 分位、调整后 P/E {num(relp['pe_adj'], 0)} 分位",
             r.lens_peer_premium_vs_own_history],
            ["内在价值：CAPM", f"概率加权 {num(r.intrinsic_capm_fair_pw)}（β × ERP 网格 {num(r.intrinsic_capm_grid_min)} 至 {num(r.intrinsic_capm_grid_max)}），现价高出 {pct(r.intrinsic_capm_over, 0, False)}", r.lens_intrinsic_capm],
            ["内在价值：与市场同口径", f"{P_ORIG}：股东隐含回报熊至牛 {pct(r.intrinsic_mkt_ke_lo, 1, False)} 至 {pct(r.intrinsic_mkt_ke_hi, 1, False)}，概率加权 {pct(r.intrinsic_mkt_ke_pw, 2, False)}，市场 {pct(r.market_exp_ret, 2, False)}，{r.mkt_rel}；"
             f"按市场回报折现的价值 {num(r.fam_mktdcf_min)} 至 {num(r.fam_mktdcf_max)}（概率加权 {num(r.fam_mktdcf_fair)}，{pct(r.fam_mktdcf_over)}）；三条路径全部情景 {num(r.fam_mktdcf_all_min)} 至 {num(r.fam_mktdcf_all_max)}",
             r.lens_intrinsic_market],
            ["分析师目标价", f"Yahoo 均值 {num(r.pt_mean)}、中位数 {num(r.pt_median)}；183 天内各机构最近目标价均值 {num(r.pt_recent183_mean)}（{r.pt_recent183_n} 家）；"
             f"现价 ÷ 均值 {num(r.price / r.pt_mean, 3)}", r.lens_analyst],
        ]
        L += md_table(["视角", "数字", "读数"], rows)
        a("")
    a("读法：")
    a("")
    for t in FOCUS:
        r = OUT[OUT.ticker == t].iloc[0]
        fb = {"同业相对": r.lens_peer_family, "分析师目标价": r.lens_analyst, "市场同口径 DCF": r.lens_intrinsic_market,
              "本股历史倍数": r.lens_own_history_family, "CAPM 绝对 DCF": band(r.capm_dcf_method_over)}
        hi_ = [k for k, v in fb.items() if v == "高估"]
        ok_ = [k for k, v in fb.items() if v == "合理"]
        lo_ = [k for k, v in fb.items() if v == "低估"]
        s = (f"- {t}：判高估的家族 {'、'.join(hi_) or '无'}；判合理的 {'、'.join(ok_) or '无'}" + (f"；判低估的 {'、'.join(lo_)}" if lo_ else "")
             + f"。倍数复核总标签“{r.lens_mult_overall}”，对同业的溢价相对本股 10 年常态{r.lens_peer_premium_vs_own_history}。")
        if r.mult_eps_ttm_vs_prior_peak > 0:
            s += f"今天的高倍数建立在高于此前最高的盈利上（TTM 调整后 EPS {pct(r.mult_eps_ttm_vs_prior_peak)}），不是低谷盈利抬高倍数。"
        else:
            s += f"TTM 调整后 EPS 仍低于此前最高（{pct(r.mult_eps_ttm_vs_prior_peak)}），按此前最高 EPS 重算的 P/E 仍高于 10 年中位数 {pct(r.mult_pe_at_prior_peak_eps_vs_med10y)}。"
        a(s)
    a("")
    a(f"倍数复核对 ENTG 的“{er.lens_mult_overall}”怎么权衡：它的三条规则里，(1) 本股历史高位在板块里普遍（有 10 年历史的 {F_['php_n']} 家同业中 {F_['php_hi']} 家 EV/Sales 在 80 分位以上），"
      f"已由本股历史倍数家族计入；(2) 增长调整溢价在去低谷同业下只剩“EV/NTM 营收 ÷ 营收增速”一项（{pct(er.peer_evg_prem_ex_trough)}），倍数复核自己指出其中一部分是分母的周期差；"
      f"对 {er.closest_peer} 的比较（NTM P/E {pct(er.closest_pe_ntm_prem)}）是同业证据中最干净的一条，但只有一家。同时 ENTG 对同业的溢价处在自身 10 年最低的几个分位。"
      "本复核把这一标签看作“支持偏贵、但同业证据弱于本股历史证据”，与倍数复核自己的措辞一致；它已体现在同业相对（组中位数）与本股历史倍数两个家族里，不另加权重。")
    a("")

    # §3 稳健性网格
    a(f"## 3. 用户 {BT} 口径：对两只相同的稳健性网格")
    a("")
    a(f"网格对 ENTG、FORM 相同：{len(famsets)} 种家族组合 × 市场同口径 DCF 的 {len(PATH_OPTS) * len(CF_OPTS)} 种口径（{len(PATH_OPTS)} 种增长路径 × {len(CF_OPTS)} 种现金流；不含市场 DCF 的组合只有一格），"
      f"每只 {len(CTX['ENTG']['g'])} 格。稳健的标准：与主口径同判定的格子 ≥ {STABLE:.0%}。逐格见 `recheck_grid.csv`。")
    a("")
    a("家族组合：")
    a("")
    rows = [[k, lab, "、".join(FAM_CODE[c] for c in mem)] for k, lab, mem in famsets]
    L += md_table(["编号", "组合", "成员"], rows)
    a("")
    a(f"(a) 采用的市场 DCF 口径（{P_ORIG}，{cf_lab[PREF_M[1]]}）下，各家族组合：")
    a("")
    rows = []
    for k, lab, _ in famsets:
        e_, f_ = gcell("ENTG", k), gcell("FORM", k)
        rows.append([k, lab, f"{num(e_.fair_mid)}：{pct(e_.over)}（{e_.band}）", f"{num(f_.fair_mid)}：{pct(f_.over)}（{f_.band}）"])
    L += md_table(["编号", "组合", "ENTG 中点：高估幅度", "FORM 中点：高估幅度"], rows)
    a("")
    for t in FOCUS:
        a(f"(b) {t}：主口径的四个家族下，市场 DCF 的 {len(PATH_OPTS) * len(CF_OPTS)} 种口径（行为现金流，列为增长路径）：")
        a("")
        rows = []
        for ck, _, _ in CF_OPTS:
            rows.append([cf_lab[ck]] + [f"{pct(gcell(t, 'S0', pk, ck).over)}（{gcell(t, 'S0', pk, ck).band}）" for pk, _, _ in PATH_OPTS])
        L += md_table(["现金流 \\ 路径"] + [lab for _, lab, _ in PATH_OPTS], rows)
        a("")
    a("(c) 全网格按家族组合汇总（每组合内对市场 DCF 的各口径计数）：")
    a("")
    rows = []
    for k, lab, _ in famsets:
        cells = []
        for t in FOCUS:
            g_ = CTX[t]["g"]
            g_ = g_[g_.famset == k]
            lo_, hi_ = float(g_.over.min()), float(g_.over.max())
            rng = pct(lo_) if round(lo_, 2) == round(hi_, 2) else f"{pct(lo_)} 至 {pct(hi_)}"
            cells.append(f"{int((g_.band == '高估').sum())}/{len(g_)}（{rng}）")
        rows.append([k, lab] + cells)
    L += md_table(["编号", "组合", "ENTG 判高估格数（范围）", "FORM 判高估格数（范围）"], rows)
    a("")
    for t in FOCUS:
        r = OUT[OUT.ticker == t].iloc[0]
        a(f"- {t}：全网格 {r.band_n_aggregations} 格中判高估 {r.band_n_overvalued}、合理 {r.grid_n_fair}、低估 {r.grid_n_under}；与主口径同判定 {pct(r.grid_share_same_as_main, 0, False)}，记为{r.grid_stability}。"
          f"不含 CAPM 绝对 DCF 的格子为 {pct(r.band_min_without_capm_dcf)} 至 {pct(r.band_max_without_capm_dcf)}。")
    a("")
    a(f"上一版的 10 种汇总里，7 种来自方法检讨（10 种估计，含 CAPM DCF 两种，不含市场同口径 DCF），高估幅度照录方法检讨的结果，判定按 {BT}：")
    a("")
    rows = [[lab, f"{pct(float(mix.loc['ENTG', k_]))}（{band(float(mix.loc['ENTG', k_]))}）", f"{pct(float(mix.loc['FORM', k_]))}（{band(float(mix.loc['FORM', k_]))}）"] for k_, lab in MIX_COLS]
    L += md_table(["方法检讨的汇总方式", "ENTG", "FORM"], rows)
    a("")

    # §4 数据问题
    a("## 4. 数据错误与口径问题：哪些改变了结论")
    a("")
    rows = []
    for x in cmpx[cmpx.status != "一致"].itertuples():
        if x.ticker not in FOCUS:
            continue
        rd = "无" if not np.isfinite(x.rel_diff) else pct(x.rel_diff, 2)
        rows.append([x.ticker, x.item, x.status, rd, x.lens, "否"])
    for x in sens.itertuples():
        if x.lens == "V1" and ("折旧年限" in x.case or "重组费用" in x.case or "托管" in x.case):
            o = lens_eff[(lens_eff.ticker == x.ticker) & (lens_eff.lens == "V1")].orig_verdict.iloc[-1]
            rows.append([x.ticker, x.case, "口径（审计敏感性）", num(x.value, 1) if x.value > 2 else pct(x.value, 1), "V1",
                         "否（V1 仍为 " + x.verdict + "）" if x.verdict == o else "V1 改变"])
        if x.lens == "V4" and "≤ 183 天" in x.case:
            o = lens_eff[(lens_eff.ticker == x.ticker) & (lens_eff.lens == "V4")].orig_verdict.iloc[0]
            rows.append([x.ticker, "目标价改用 183 天内各机构最近值（汇总里含陈旧目标价）", "口径（审计敏感性）", num(x.value, 3), "V4",
                         (f"否（V4 仍为 {o}）" if o == x.verdict else f"V4 {o} → {x.verdict}（对 SPEC 综合的影响见 §5；复核结论见 §3 S10）")])
    L += md_table(["代码", "项目", "类别", "相对差或数值", "用于", "改变复核结论"], rows)
    a("")
    a("- 没有一处数据错误改变 ENTG 或 FORM 的复核结论。驱动判定的核心输入（营收、利润、现金、债务、股数、收盘价、EV、一致预期、目标价、均线）与 SEC 原文和重抓数据逐项一致。")
    a(f"- ENTG snapshot 的折旧摊销漏了无形资产摊销（审计值比 snapshot 的 EBITDA 高 {pct(F_['ebitda_gap'], 0, False)}），V1 至 V5 都不用它；方法检讨与倍数复核的 EV/EBITDA 版本已改用修正值，修正后 ENTG 显得更便宜，不是更贵。")
    s10e, s10f = gcell("ENTG", "S10"), gcell("FORM", "S10")
    a(f"- Yahoo 平均目标价含陈旧目标价。改用 183 天内各机构最近目标价：FORM 的 V4 由“贵”转“中性”，SPEC 原规则下 FORM 更靠向“合理”（§5）；"
      f"复核口径下分析师家族改用这一目标价（§3 S10），ENTG {pct(s10e.over)}（{s10e.band}）、FORM {pct(s10f.over)}（{s10f.band}）。")
    a("")

    # §5 规则改动
    a("## 5. 规则改动：是否应对 18 只一并生效")
    a("")
    a("方法检讨中可辩护、且会改变 ENTG 或 FORM 结论的单项改法，以及同一改法对其余名字的影响（其余设定为原判定，V4 为平均目标价）：")
    a("")
    rows = []
    for x in rule_rows:
        if not str(x["defensible"]).startswith("是"):
            continue
        others = [f"{tk}（{a_} → {b_}）" for tk, (a_, b_) in x["changes"].items() if tk not in FOCUS]
        focus = [f"{tk}（{a_} → {b_}）" for tk, (a_, b_) in x["changes"].items() if tk in FOCUS]
        rows.append([x["label"], x["defensible"], "、".join(focus), "、".join(others) if others else "无"])
    L += md_table(["改法", "可辩护", "ENTG、FORM", "其余 16 只中改变的"], rows)
    a("")
    a("同一组 V1、V2 改法在 V4 四种读法下（V3 β 截断、V5 1.40 不变；“改变的名字”相对同一 V4 读法下的原规则；`recheck_v4_flips.csv`）：")
    a("")
    rows = []
    for lvl, lvl_lab in V4_LEVELS:
        for v1, v2, lab in V12_VARIANTS:
            s = V4F[(V4F.v4_level == lvl) & (V4F.variant == lab)].set_index("ticker")
            if lab == V12_VARIANTS[0][2]:
                ch0 = [(tk, s.loc[tk, "orig_rule"], s.loc[tk, "verdict"]) for tk in s.index if s.loc[tk, "verdict"] != s.loc[tk, "orig_rule"]]
                chg = "相对 V4 平均目标价：" + (names_txt(ch0) if ch0 else "无")
            else:
                chg = names_txt(v4_changed(lvl, lab))
            rows.append([v4_short[lvl], lab, s.loc["ENTG", "verdict"], s.loc["FORM", "verdict"], chg])
    L += md_table(["V4 读法", "V1、V2 改法", "ENTG", "FORM", "改变的名字"], rows)
    a("")
    a("V4 读法：" + "；".join(f"{v4_short[lvl]} = {lab}" for lvl, lab in V4_LEVELS) + "。")
    a("")
    a("V1 与 V2 同时改（V3 β 截断、V4 平均目标价、V5 1.40 不变）：")
    a("")
    combo_rows = []
    base_sel = fact[(fact.V1 == "both") & (fact.V2 == "base") & (fact.V3 == "clip") & (fact.V4 == "mean") & (fact.V5 == "1.40")].set_index("ticker").verdict
    for v1 in ("both", "avg", "either"):
        for v2 in ("base", "group_median", "group_reg", "ebitda_m15"):
            s = fact[(fact.V1 == v1) & (fact.V2 == v2) & (fact.V3 == "clip") & (fact.V4 == "mean") & (fact.V5 == "1.40")].set_index("ticker").verdict
            ch = [(tk, base_sel[tk], s[tk]) for tk in s.index if s[tk] != base_sel[tk]]
            combo_rows.append([v1, v2, "、".join(f"{tk}（{a_} → {b_}）" for tk, a_, b_ in ch) or "无"])
    L += md_table(["V1", "V2", "相对原判定改变的名字"], combo_rows)
    a("")
    a("建议（未采用，须用户决定，采用后对 18 只一并生效）：")
    a("")
    a("1. V1 改为“两项平均”（分位取平均、相对中位数取几何平均）。SPEC 原文“分位 ≥ 80% 且高于中位数 50%”的“且”连接的是同一指标的两个条件，没有规定 EV/Sales 与 P/E 如何合成；"
      f"“两项都满足”让盈利为正反而更难判贵，“任一项满足”方向相反，平均没有这种不对称。单独采用时：{v4_sentence(lab_v1)}。")
    a(f"2. V2 由 29 只回归改为同行业比较（组内其他成员 ≥ 5 时用中位数，≥ 10 时可用组内回归）。29 只回归的调整 R² 为 {num(F_['v2_adj_r2'], 3)}，{v2_margin_label}系数 {num(F_['v2_margin_coef'], 2)}（p = {num(F_['v2_margin_p'], 2)}），"
      f"V2 实际等于“相对 29 只平均水平”；同行业组内回归（{F_['grp_n']} 只）调整 R² {num(F_['grp_adj_r2'], 3)}。单独采用同行业中位数时：{v4_sentence(lab_v2m)}；"
      f"单独采用组内回归时：{v4_sentence(lab_v2r)}。")
    lab_c = V12_VARIANTS[4][2]
    a(f"3. 两项同时采用（{lab_c}）时，FORM 在四种 V4 读法下依次为 " + "、".join(f"{form_v4(lvl, lab_c)}（{v4_short[lvl]}）" for lvl, _ in V4_LEVELS)
      + f"；改变的名字：{v4_sentence(lab_c)}。"
      + ("在 SPEC 的计票规则下，FORM 要 V1、V2 两项都改才在四种 V4 读法下都判偏贵，只改一项时取决于 V4 怎么读；"
         if all(form_v4(lvl, lab_c) == "偏贵" for lvl, _ in V4_LEVELS) and not all(form_v4(lvl, lab_v1) == "偏贵" for lvl, _ in V4_LEVELS) else "")
      + "§3 复核口径下 FORM 的偏贵不经过 SPEC 计票，两者是不同的规则。")
    a("4. 不建议改 V5 阈值（FORM 1.374 对 1.40，事后调参）或把计票门槛降到 2 项（会让 TEM、ENTG、CBRS 也有组合判偏贵，属于改规则）。")
    a(f"5. 用户 {BT} 口径的合理价中点：建议不再用含 CAPM DCF 的原区间中点。原中点下 18 只中 "
      f"{cnt['F0_orig_mid'][0]} 只判高估；改用不含 DCF 的 3 家族中位数（方法检讨 fam3），判定改变的名字见下表。"
      "本复核的主口径另加了市场同口径 DCF，这一项目前只对 ENTG、FORM 计算过，推广到 18 只需另行计算。")
    a("")
    rows = []
    for x in B18.itertuples():
        if x.orig_mid_band != x.fam3_band:
            rows.append([x.ticker, x.spec, f"{x.orig_mid_band}（{pct(x.orig_over)}）", f"{x.fam3_band}（{pct(x.fam3)}）", x.robust_band, x.user])
    L += md_table(["代码", "SPEC 综合", f"原区间中点 {BT}", f"3 家族（不含 DCF）{BT}", f"方法检讨 7 种汇总（{BT}）", "用户 09-28"], rows)
    a("")
    a("其余名字两种中点下判定相同。")
    a("")

    # §6 不确定性
    a("## 6. 不确定性")
    a("")
    a(f"- FORM 偏贵的方向确定，幅度不确定：家族之间从 {pct(fr.fam_analyst_over)}（分析师）到 {pct(fr.fam_hist_over)}（本股历史），中点 {pct(fr.over_pct)}。"
      f"反方向的证据：盈利在快速上升（非 GAAP 毛利率四个季度提升 {num(F_['form_gm_bp'], 0)} 个基点，第三季指引隐含 EBITDA 利润率约 {pct(F_['form_m_guide'], 1, False)}），若利润率继续上台阶，倍数会很快消化；"
      f"两年 EPS 增速 {pct(F_['form_eps2y'])} 使 PEG 低于同业；2026-05 分析师日的新目标模型没有取得。")
    s5e, s6e = gcell("ENTG", "S5").over, gcell("ENTG", "S6").over
    beta_txt = ("若 β 溢价必须补偿，ENTG 应记为偏贵。" if not e_over else
                (f"若 β 溢价必须补偿，ENTG 更贵（§3 S5 {pct(s5e, 1)}、S6 {pct(s6e, 1)}）。" if min(s5e, s6e) > er.over_pct else
                 f"β 溢价补偿的两格为 §3 S5 {pct(s5e, 1)}、S6 {pct(s6e, 1)}。"))
    a(f"- ENTG 的结论取决于读法：主口径 {pct(er.over_pct, 1)}，网格范围 {pct(er.band_over_min)} 至 {pct(er.band_over_max)}，{er.band_n_overvalued}/{er.band_n_aggregations} 格判高估。"
      f"两只的 β 在 {F_['beta_n']} 种口径下为 {num(F_['beta_lo'], 2)} 至 {num(F_['beta_hi'], 2)}；" + beta_txt)
    a(f"- 整个板块都处在高位：倍数复核中有 10 年历史的 {F_['php_n']} 家同业，EV/Sales 处在各自 10 年 80 分位以上的 {F_['php_hi']} 家。相对同业或市场“合理”，不等于绝对便宜。")
    a(f"- 市场同口径 DCF 对 β 不加溢价；股东折现率按现价市值权重换算（ENTG 债务权重 {pct(F_['entg_wd'], 1, False)}，价格变化时权重随之变化，未迭代）。"
      "Damodaran 的五年高增长从 2026-09 起算，本模型的五年按财年（2026 至 2030）算，起点相差不到一年。")
    a(f"- 一致预期与目标价来自 yfinance（Yahoo 非官方接口，Chrome 浏览器指纹访问，与项目既有用法相同），EPS 一致预期的分析师 {F_['n_analysts_lo']} 至 {F_['n_analysts_hi']} 家；"
      "183 天内目标价只对 ENTG、FORM 有评级事件流存档。")
    a("")

    # §7 文件
    a("## 7. 复算与输入清单")
    a("")
    a("复算：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/synthesis.py`（离线，只读存档；"
      "市场同口径 DCF 调用 `intrinsic.py` 的模型函数，不写其文件；SPEC 综合规则调用 `valuation.composite`）。")
    a("")
    a(f"运行时间（UTC）：{started}。脚本 sha256：`{sha256(Path(__file__))}`。")
    a("")
    rows = [[rel(p), f"`{sha256(p)[:16]}…`"] for p in list(inputs.values()) + [mul_manifest, val_manifest]]
    L += md_table(["输入", "sha256（前 16 位）"], rows)
    a("")
    outs = [OUT_CSV, OUT_GRID, OUT_MDCF, OUT_V4]
    a("产出：" + "、".join(f"`{rel(p)}`（sha256 `{sha256(p)[:16]}…`）" for p in outs) + f"、`{rel(OUT_MD)}`。")
    a("")
    OUT_MD.write_text("\n".join(L), encoding="utf-8")
    print("written", ", ".join(rel(p) for p in outs + [OUT_MD]))
    for r in R:
        print(r["ticker"], r["verdict"], round(r["fair_low"], 2), round(r["fair_mid"], 2), round(r["fair_high"], 2), f"{r['over_pct']:+.4f}",
              r["band_verdict"], f"grid {r['band_n_overvalued']}/{r['band_n_aggregations']}", r["grid_stability"], r["earlier_verdict_cause"])
    return 0


if __name__ == "__main__":
    sys.exit(build())
