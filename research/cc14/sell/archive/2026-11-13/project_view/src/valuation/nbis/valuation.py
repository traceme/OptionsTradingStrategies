"""NBIS 估值定稿：三情景 DCF、敏感性、反向 DCF、可比公司法（含增长调整）、目标价折现、三法综合与打分。

所有假设集中在本文件的 SCENARIOS、WACC 与 RELATIVE 区；依据写在报告第 5、6 节。输出：
  outputs/dcf_projection_{bear,base,bull}.csv、outputs/dcf_sensitivity_*.csv、outputs/relative_valuation.csv、
  outputs/score_robustness.csv、outputs/valuation_summary.json
用法（项目根目录）：python3 -W ignore src/valuation/nbis/valuation.py
"""
from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pandas as pd

import capital as cap
import dcf
from dcf import PRICE, Scenario, value, sensitivity, reverse

ROOT = Path(__file__).resolve().parents[3]
BASE_DIR = ROOT / "research/valuation/nbis_2026-09-28"
OUT, INP = BASE_DIR / "outputs", BASE_DIR / "inputs"
FACTS = {f["key"]: f for f in json.loads((INP / "web_facts.json").read_text())["facts"]}
YF = json.loads((INP / "yf/NBIS.json").read_text())


def yf_frame(k: str) -> pd.DataFrame:
    o = YF[k]
    return pd.DataFrame(o["data"], index=o["index"], columns=o["columns"])


RE, EE = yf_frame("revenue_estimate"), yf_frame("earnings_estimate")
CONS_R26, CONS_R27 = RE.loc["0y", "avg"] / 1e9, RE.loc["+1y", "avg"] / 1e9
CONS_R27_LOW, CONS_R27_HIGH = RE.loc["+1y", "low"] / 1e9, RE.loc["+1y", "high"] / 1e9

# ---------- 折现率 ----------
RF = dcf.ust_rf()
ERP = 0.0414            # Damodaran 2026-09-01 隐含 ERP（NVDA 报告 web_facts 同源：erp_implied_20260901）


def regression_beta() -> dict:
    """NBIS 对 SPY 的周度回归 β（2024-10-21 恢复交易以来，复权收盘价）。"""
    load = lambda t: pd.read_csv(INP / f"yf/hist_{t}.csv", parse_dates=["date"]).set_index("date")["Adj Close"]
    df = pd.concat([load("NBIS"), load("SPY")], axis=1, keys=["n", "s"]).dropna()
    df = df[df.index >= "2024-10-21"]
    r = df.resample("W-FRI").last().pct_change().dropna()
    c = np.cov(r["n"], r["s"])
    b = c[0, 1] / c[1, 1]
    return {"beta": b, "blume": 0.67 * b + 0.33, "r2": r["n"].corr(r["s"]) ** 2, "n": len(r)}


REG = regression_beta()
BU_UNLEV = (FACTS["dam_beta_compsvc"]["value"] + FACTS["dam_beta_software"]["value"]) / 2
_D_NONCONV = (3_450 + 2_300 + cap.SECURED_DEBT_M) / 1e3                 # 十亿美元：价外可转债 + 有担保借款
_E_FD = PRICE * cap.diluted(PRICE)["shares"] / 1e9
BU_LEV = BU_UNLEV * (1 + (1 - dcf.TAX) * _D_NONCONV / _E_FD)
BETA = round((BU_LEV + REG["blume"]) / 2, 2)   # 规则：自下而上（重新加杠杆）与回归（Blume 调整）的平均
KD_PRE = RF + FACTS["dam_spread_b2"]["value"]  # 规则：无风险利率 + Damodaran B2/B 利差（无担保直债）
KE = RF + BETA * ERP


def wacc_calc(equity_value_bn: float) -> float:
    debt = (3_450 + 2_300 + cap.SECURED_DEBT_M) / 1e3          # 价外可转债 + 有担保借款（十亿美元）
    wd = debt / (debt + equity_value_bn)
    return (1 - wd) * KE + wd * KD_PRE * (1 - dcf.TAX)


WACC = round(wacc_calc(PRICE * cap.diluted(PRICE)["shares"] / 1e9), 4)


def rev_path(r27: float, growth: list[float], r26: float = CONS_R26) -> list[float]:
    rev = [r26, r27]
    for g in growth:
        rev.append(rev[-1] * (1 + g))
    return rev


# ---------- 折旧率 δ：20-F Note 7 的 2025-12-31 在用 PP&E 原值构成 × 各类 1/年限（直线法） ----------
MIX = FACTS["ppe_mix_2025"]["value"]
LIVES = {"server": 5.0,      # 2026-01-01 起由 4 年改为 5 年（20-F）
         "land_bldg": 20.0,  # 建筑 20 年；土地不折旧，但未单列，全部按 20 年计（略高估折旧）
         "infra": 6.5,       # 3–10 年取中点
         "other": 6.0}       # 2–10 年取中点


def delta_for(server_life: float) -> float:
    lives = LIVES | {"server": server_life}
    return sum(MIX[k] / lives[k] for k in lives) / sum(MIX[k] for k in lives)


DELTA = round(delta_for(5.0), 4)
DELTA_GPU4, DELTA_GPU6 = round(delta_for(4.0), 4), round(delta_for(6.0), 4)   # 稳健性：GPU 经济寿命 4 年 / 6 年（CoreWeave）

# ---------- 2026–2028 一致预期（S&P Global，经 MarketScreener）：收入与调整后 EBITDA（不含 SBC）→ 含 SBC 的 EBITDA 率 ----------
_q = pd.read_csv(OUT / "fin_quarterly.csv").set_index("quarter")
SBC_Q2 = _q.loc["2026Q2", "sbc"]
SBC = {2026: _q.loc["2026Q1", "sbc"] + 3 * SBC_Q2,   # 上半年实际 + 下半年按 Q2 水平
       2027: 4 * SBC_Q2, 2028: 4 * SBC_Q2}           # 按 Q2 年化水平持平（SBC 主要随人员而非 GPU 规模增长）
MS_R = dict(zip((2026, 2027, 2028), FACTS["ms_sales"]["value"]))
MS_E = dict(zip((2026, 2027, 2028), FACTS["ms_ebitda"]["value"]))
M_CONS = {y: round((MS_E[y] - SBC[y]) / MS_R[y], 4) for y in MS_R}   # 含 SBC 的 EBITDA 率
CONS_R28 = MS_R[2028] / 1e3
LT_M_BASE, LT_M_BULL, LT_M_BEAR = 0.55, 0.60, 0.45


def margin_path(m26: float, m27: float, m28: float, lt: float) -> list[float]:
    """2026–2028 给定；2029–2030 线性过渡；2031 起为长期值。"""
    return [round(x, 4) for x in [m26, m27, m28, m28 + (lt - m28) / 3, m28 + 2 * (lt - m28) / 3] + [lt] * 5]


# ---------- κ26：2026 年资本开支是已承诺的，三个情景相同，按指引中值反解 2026 年末资本存量 ----------
CAPEX26_GUIDE = sum(FACTS["call_capex_guide"]["value"]) / 2          # 十亿美元
K_2026 = dcf.PPE_2025 * (1 - DELTA) + CAPEX26_GUIDE


def kappa26(r27: float) -> float:
    return round(K_2026 / r27, 4)


# ---------- κ 的证据：Q2 新合同回本期（股东信）→ 资本开支 / 年合同收入 ----------
_pb = FACTS["payback"]["value"]
PAYBACK_Y = _pb["years"] + _pb["months"] / 12
_seg = pd.read_csv(OUT / "segments.csv")
M_SEG = float(_seg.query("item == 'Nebius AI cloud' and metric == 'adj_ebitda'")["q2_2026"].iloc[0]
              / _seg.query("item == 'Nebius AI cloud' and metric == 'revenue'")["q2_2026"].iloc[0])
_ta = pd.read_csv(OUT / "table_annual.csv").set_index("period")
M_GM = float(_ta.loc["2026H1", "gm_ex_da"])                       # 上半年毛利率（营业成本不含折旧）
_pp = FACTS["prepay_capex"]["value"]
PREPAY_SHARE = _pp["share"] * sum(_pp["cover"]) / 2               # 平均每 1 美元资本开支由预付款覆盖的比例
KAPPA_EVID = {"payback_years": PAYBACK_Y, "m_low": M_SEG, "m_high": M_GM, "prepay_share": PREPAY_SHARE,
              "accrual_low": PAYBACK_Y * M_SEG, "accrual_high": PAYBACK_Y * M_GM,
              "cash_high": PAYBACK_Y * M_GM / (1 - PREPAY_SHARE),
              "acv_q2_low": FACTS["deal_yield_q2"]["value"][0], "acv_base": FACTS["acv_base_12m"]["value"]}

BASE = Scenario(
    name="基础",
    rev=[CONS_R26, CONS_R27, CONS_R28] + [0.0] * 7,
    margin=margin_path(M_CONS[2026], M_CONS[2027], M_CONS[2028], LT_M_BASE),
    kappa=[kappa26(CONS_R27), 1.9, 1.6, 1.4, 1.4, 1.4, 1.4, 1.4, 1.4, 1.4],
    phi=[0.79, 0.50, 0.35, 0.25, 0.25, 0.25, 0.25, 0.25, 0.25, 0.25],
    delta=DELTA, g=0.03, wacc=WACC,
)
for _i, _g in enumerate([0.40, 0.25, 0.15, 0.10, 0.07, 0.05, 0.04], start=3):
    BASE.rev[_i] = BASE.rev[_i - 1] * (1 + _g)
BULL_R27 = 14.0
BULL = Scenario(
    name="乐观",
    rev=rev_path(BULL_R27, [1.00, 0.55, 0.30, 0.20, 0.12, 0.08, 0.06, 0.05]),
    margin=margin_path(M_CONS[2026], M_CONS[2027] + 0.02, M_CONS[2028] + 0.02, LT_M_BULL),
    kappa=[kappa26(BULL_R27), 1.6, 1.3, 1.1, 1.1, 1.1, 1.1, 1.1, 1.1, 1.1],
    phi=[0.70, 0.50, 0.40, 0.30, 0.30, 0.30, 0.30, 0.30, 0.30, 0.30],
    delta=DELTA, g=0.035, wacc=WACC,
)
BEAR_R27 = round(CONS_R27_LOW, 3)
BEAR = Scenario(
    name="悲观",
    rev=rev_path(BEAR_R27, [0.25, 0.10, 0.05, 0.03, 0.03, 0.03, 0.03, 0.03]),
    margin=margin_path(M_CONS[2026], 0.44, LT_M_BEAR, LT_M_BEAR),
    kappa=[kappa26(BEAR_R27), 2.2, 2.1, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0],
    phi=[0.90, 0.40, 0.20, 0.15, 0.15, 0.15, 0.15, 0.15, 0.15, 0.15],
    delta=DELTA, g=0.025, wacc=WACC,
)
PROB = {"悲观": 0.30, "基础": 0.45, "乐观": 0.25}

# 一致预期资本开支（2026–2028）累积的资本存量，按基础情景 2028 年 κ 换算的 2029 年收入，相对基础情景 2029 年收入的倍数
_k = dcf.PPE_2025
for _c in FACTS["ms_capex"]["value"]:
    _k = _k * (1 - DELTA) + _c / 1e3
SCALE_CONS_CAPEX = round(_k / BASE.kappa[2] / BASE.rev[3], 2)


def main() -> None:
    scen = {"悲观": BEAR, "基础": BASE, "乐观": BULL}
    res = {k: value(s) for k, s in scen.items()}
    en = {"悲观": "bear", "基础": "base", "乐观": "bull"}
    for k, r in res.items():
        r["table"].to_csv(OUT / f"dcf_projection_{en[k]}.csv", index=False)
    floor = {k: max(r["per_share"], 0.0) for k, r in res.items()}   # 有限责任：股权价值不低于 0
    pw = sum(PROB[k] * floor[k] for k in res)
    sens = sensitivity(BASE)
    for name, df in sens.items():
        df.to_csv(OUT / f"dcf_sensitivity_{name}.csv")
    rev = reverse(BASE)

    # ---------- 可比公司法（EV/Sales 与增长调整） ----------
    comps = pd.read_csv(OUT / "comps.csv").set_index("ticker")
    nb = comps.loc["NBIS"]
    g2 = nb["rev_growth_fy2"]
    anchors = []
    for tk in ["CRWV", "IREN"]:
        m = comps.loc[tk, "ev_sales_fy2"]
        anchors.append((f"{tk} EV/FY2 收入", m))
        adj = comps.loc[tk, "ev_sales_fy2"] / (comps.loc[tk, "rev_growth_fy2"] * 100) * (g2 * 100)
        anchors.append((f"{tk} 增长调整（EV/FY2 收入 ÷ FY2 增速 × NBIS FY2 增速）", adj))
    anchors.append(("Neocloud 中位数 EV/FY2 收入", comps.loc["Neocloud 中位数", "ev_sales_fy2"]))
    rows = []
    for name, mult in anchors:
        ev = mult * nb["rev_fy2_bn"]
        ps = dcf.equity_bridge(ev, replace(BASE))["per_share"]
        rows.append({"anchor": name, "multiple": mult, "implied_ev_bn": ev, "implied_price": ps})
    rel = pd.DataFrame(rows)
    rel.to_csv(OUT / "relative_valuation.csv", index=False)

    # ---------- 目标价（12 个月后）按股权成本折回 ----------
    pt = YF["analyst_price_targets"]
    ud = yf_frame("upgrades_downgrades")
    ud.index = pd.to_datetime(ud.index)
    recent = ud[(ud.index >= "2026-03-28") & (ud["currentPriceTarget"] > 0)].sort_index().groupby("Firm").tail(1)
    q25, q75 = recent["currentPriceTarget"].quantile([0.25, 0.75])
    pt_raw = {"low": float(q25), "mid": float(pt["median"]), "high": float(q75)}
    pt_pv = {k: v / (1 + KE) for k, v in pt_raw.items()}

    # ---------- 三法综合 ----------
    w = {"DCF": 0.5, "相对估值": 0.3, "分析师目标价": 0.2}
    sg = sens["wacc_x_margin"]
    methods = {
        "DCF": {"low": max(res["悲观"]["per_share"], 0.0), "mid": pw, "high": res["乐观"]["per_share"]},
        "相对估值": {"low": rel["implied_price"].min(), "mid": rel["implied_price"].median(),
                  "high": rel["implied_price"].max()},
        "分析师目标价": pt_pv,
    }
    mids = {m: methods[m]["mid"] for m in methods}
    blend = {"low": min(mids.values()), "mid": sum(w[m] * mids[m] for m in w), "high": max(mids.values())}
    upside = blend["mid"] / PRICE - 1
    pos = (PRICE - blend["low"]) / (blend["high"] - blend["low"])
    score = int(np.clip(5 + np.floor(upside / 0.10 + 0.5), 0, 10))

    def blended(scen_map: dict, weights: dict, prob: dict = PROB, wacc_ov: float | None = None) -> tuple:
        vals = {k: max(value(replace(s, wacc=wacc_ov) if wacc_ov else s)["per_share"], 0.0) for k, s in scen_map.items()}
        # 注：scen_map 可以是改了 δ 或利润率路径的情景组
        pw_ = sum(prob[k] * vals[k] for k in vals)
        mids_ = {"DCF": pw_, "相对估值": mids["相对估值"], "分析师目标价": mids["分析师目标价"]}
        mid_ = sum(weights[m] * mids_[m] for m in weights)
        return pw_, mid_, int(np.clip(5 + np.floor((mid_ / PRICE - 1) / 0.10 + 0.5), 0, 10))

    robust = {}
    for label, sm, ww, pr, wo in [
        ("定稿假设", scen, w, PROB, None),
        ("WACC −2pp", scen, w, PROB, WACC - 0.02),
        ("WACC +2pp", scen, w, PROB, WACC + 0.02),
        ("情景概率 20/45/35", scen, w, {"悲观": 0.20, "基础": 0.45, "乐观": 0.35}, None),
        ("权重 30/40/30", scen, {"DCF": 0.3, "相对估值": 0.4, "分析师目标价": 0.3}, PROB, None),
        ("只用 DCF", scen, {"DCF": 1.0, "相对估值": 0.0, "分析师目标价": 0.0}, PROB, None),
        (f"GPU 经济寿命 4 年（δ {DELTA_GPU4:.1%}）", {k: replace(v, delta=DELTA_GPU4) for k, v in scen.items()}, w, PROB, None),
        (f"GPU 经济寿命 6 年（δ {DELTA_GPU6:.1%}，CoreWeave 口径）", {k: replace(v, delta=DELTA_GPU6) for k, v in scen.items()},
         w, PROB, None),
        ("利润率不回落（长期 = 2028 年水平）", {k: replace(v, margin=v.margin[:3] + [v.margin[2]] * 7) for k, v in scen.items()},
         w, PROB, None),
        (f"基础情景规模对齐一致预期资本开支（2029 年起收入 ×{SCALE_CONS_CAPEX:.2f}）",
         scen | {"基础": replace(BASE, rev=BASE.rev[:3] + [x * SCALE_CONS_CAPEX for x in BASE.rev[3:]])}, w, PROB, None),
    ]:
        pw_, mid_, sc_ = blended(sm, ww, pr, wo)
        robust[label] = {"dcf_pw": pw_, "blend_mid": mid_, "upside": mid_ / PRICE - 1, "score": sc_}
    pd.DataFrame(robust).T.to_csv(OUT / "score_robustness.csv")

    # 基础情景与一致预期（2026–2028）：收入、调整后 EBITDA（模型值 + SBC）、资本开支
    bt = res["基础"]["table"].set_index("year")
    vs_cons = {}
    for y in (2026, 2027, 2028):
        vs_cons[y] = {"rev_model": bt.loc[y, "revenue"], "rev_cons": MS_R[y] / 1e3,
                      "adj_ebitda_model": bt.loc[y, "ebitda"] + SBC[y] / 1e3, "adj_ebitda_cons": MS_E[y] / 1e3,
                      "capex_model": bt.loc[y, "capex"], "capex_cons": FACTS["ms_capex"]["value"][y - 2026] / 1e3}
    # 若按一致预期资本开支累积资本存量，并沿用基础情景 κ，推得的 2028、2029 年收入
    k26c = dcf.PPE_2025 * (1 - DELTA) + FACTS["ms_capex"]["value"][0] / 1e3
    k27c = k26c * (1 - DELTA) + FACTS["ms_capex"]["value"][1] / 1e3
    k28c = k27c * (1 - DELTA) + FACTS["ms_capex"]["value"][2] / 1e3
    vs_cons["implied"] = {"K2027": k27c, "K2028": k28c, "rev2028_at_k27": k27c / BASE.kappa[1],
                          "rev2029_at_k28": k28c / BASE.kappa[2], "rev2029_base": bt.loc[2029, "revenue"]}

    # ClickHouse 按 Series D 估值（约 150 亿美元）× 持股比例重估的上行（持股比例为二手来源 25%–28%，未经 20-F 核实）
    ch_val = 15.0
    ch_up = {}
    for pct_ in (0.25, 0.28):
        extra = pct_ * ch_val - cap.EQUITY_INV_0630 / 1e3  # 相对全部股权投资账面值的增量（保守：账面值还含 Toloka 等）
        ch_up[pct_] = dcf.equity_bridge(res["基础"]["ev"], replace(BASE, extra_claims=-extra))["per_share"] - res["基础"]["per_share"]

    summary = {
        "asof": "2026-09-25", "price": PRICE, "rf": RF, "erp": ERP, "beta": BETA, "ke": KE, "kd_pre": KD_PRE,
        "beta_bottom_up_unlev": BU_UNLEV, "beta_bottom_up_lev": BU_LEV, "beta_regression": REG,
        "wacc": WACC, "cons": {"r26": CONS_R26, "r27": CONS_R27, "r27_low": CONS_R27_LOW, "r27_high": CONS_R27_HIGH},
        "scenarios": {k: {kk: (float(vv) if isinstance(vv, (float, np.floating)) else vv) for kk, vv in r.items()
                          if kk != "table"} | {"prob": PROB[k], "per_share_floored": floor[k]} for k, r in res.items()},
        "scenario_params": {k: asdict(s) for k, s in scen.items()},
        "prob_weighted": pw, "reverse": {k: float(v) for k, v in rev.items()},
        "relative": rel.to_dict(orient="records"), "pt_raw": pt_raw, "pt_pv": pt_pv, "pt_recent_firms": int(len(recent)),
        "methods": methods, "weights": w, "blend": blend, "upside_mid": upside, "price_position_in_range": pos,
        "score": score, "score_robustness": robust, "k26": kappa26(CONS_R27), "k_2026": K_2026,
        "capex26_guide": CAPEX26_GUIDE, "delta": DELTA, "delta_gpu4": DELTA_GPU4, "delta_gpu6": DELTA_GPU6,
        "sbc": SBC, "m_cons": M_CONS, "scale_cons_capex": SCALE_CONS_CAPEX, "cons_r28": CONS_R28, "kappa_evidence": KAPPA_EVID, "vs_consensus": vs_cons,
        "clickhouse_upside_per_share": ch_up,
        "shares_basic": cap.basic_shares(), "shares_diluted_at_price": cap.diluted(PRICE)["shares"],
    }
    (OUT / "valuation_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=float))
    print(f"rf={RF:.4f} β={BETA}（自下而上 {BU_LEV:.2f}，回归 Blume {REG['blume']:.2f}） ERP={ERP} ke={KE:.4f} "
          f"kd={KD_PRE:.4f} WACC={WACC:.4f}")
    for k, r in res.items():
        print(f"{k}: ${r['per_share']:.1f}  EV={r['ev']:.1f}  PV(TV)={r['pv_tv']:.1f}  2030 收入={r['rev_2030']:.1f}  "
              f"2035 收入={r['rev_2035']:.1f}  ROIC2035={r['roic_2035']:.3f}  稀释股数={r['shares'] / 1e6:.1f}M")
    print(f"概率加权（下限 0）${pw:.1f}")
    print("反向 DCF：", {k: round(float(v), 4) for k, v in rev.items()})
    print(rel.round(2).to_string())
    print("目标价：", pt_raw, {k: round(v, 1) for k, v in pt_pv.items()}, "近 6 个月机构数", len(recent))
    print("三法：", {m: {k: round(float(v), 1) for k, v in d.items()} for m, d in methods.items()})
    print("综合：", {k: round(float(v), 1) for k, v in blend.items()}, f"中值相对现价 {upside:+.1%}  位置 {pos:.2f}  分数 {score}")
    for name, df in sens.items():
        print(name); print(df.round(0).to_string())
    print(pd.DataFrame(robust).T.round(3).to_string())


if __name__ == "__main__":
    main()
