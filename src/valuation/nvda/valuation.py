"""NVDA 估值定稿：三情景 DCF、敏感性、反向 DCF、相对估值、目标价折现、三法综合与打分。

所有假设在本文件 SCENARIOS 与 WACC_INPUTS 处定义，依据写在报告第 5、6 节；数字全部写入 outputs/：
  dcf_projection_{bear,base,bull}.csv  逐期预测
  dcf_sensitivity_*.csv                敏感性表
  valuation_summary.json               报告引用的全部标量
用法（项目根目录）：python3 -W ignore src/valuation/nvda/valuation.py
"""
from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq

import dcf
from dcf import PRICE, Scenario, value, sensitivity, reverse, wacc

ROOT = Path(__file__).resolve().parents[3]
BASE_DIR = ROOT / "research/valuation/nvda_2026-09-28"
OUT, INP = BASE_DIR / "outputs", BASE_DIR / "inputs"
FACTS = {f["key"]: f for f in json.loads((INP / "web_facts.json").read_text())["facts"]}

# ---------- 折现率 ----------
BETA = FACTS["semis_beta_unlevered_cashcorr"]["value"] * (1 + (1 - 0.17) * dcf.DEBT_FV / (PRICE * dcf.SHARES_OUT))
ERP = FACTS["erp_implied_20260901"]["value"]
KD = dcf.RF + 0.004   # 10 年美债 + 40bp（AA 级长债利差近似；NVDA 2026-06 发行的 2036 年票据实际利率 5.01%）

# ---------- EPS 校准用（只用于和一致预期对照，不进入 FCFF） ----------
OTHER_INC_AT = 1.5          # 十亿美元/年，税后非经营收益（FY27 上半年非 GAAP 其他收益 7.56 亿，年化约 15 亿）
BUYBACK_SHRINK = 0.01       # 稀释股数年降幅（Q2 FY26 24,532M → Q2 FY27 24,285M，约 −1.0%）
DIL0 = dcf.SHARES_OUT + dcf.DILUTIVE


def eps_path(s: Scenario) -> pd.DataFrame:
    p = dcf.project(s)
    fy = p.iloc[1:].copy()   # FY28…FY36（全年）
    n = np.arange(1, len(fy) + 1)
    fy["shares"] = DIL0 * (1 - BUYBACK_SHRINK) ** n
    fy["eps"] = (fy["nopat"] + OTHER_INC_AT) / fy["shares"]
    return fy[["period", "revenue", "ebit_margin", "nopat", "shares", "eps"]]


def solve_fy29_growth(s: Scenario, target_eps: float) -> float:
    """令 FY29 EPS 等于一致预期：反解 FY29 收入增速（FY29 利润率按情景路径）。"""
    f = lambda g: eps_path(replace(s, growth=[g] + s.growth[1:])).iloc[1]["eps"] - target_eps
    return brentq(f, -0.5, 1.5)


COMMON = dict(beta=BETA, erp=ERP, kd=KD)
# FY27 下半年：毛利率 = S&P Global 季度一致预期（Q3、Q4）按一致预期收入加权；
# 经营费用 = Q3 非 GAAP 指引 90 亿 + Q4 假设与 Q2→Q3 同样环比增长（8.232→9.0，+9.3%）
_q_gm = [x / 100 for x in FACTS["sa_q_gm"]["value"]]
_q_rev = [dcf.RE.loc["0q", "avg"] / 1e9, dcf.RE.loc["+1q", "avg"] / 1e9]
FY27H2_GM = round(sum(g * r for g, r in zip(_q_gm, _q_rev)) / sum(_q_rev), 4)
_opex_q3 = FACTS["sec_opex_guide"]["value"][1]
_opex_q2 = 8.232   # Q2 FY27 非 GAAP 经营费用（新闻稿对账表）
_opex_q4 = _opex_q3 * (_opex_q3 / _opex_q2)
FY27H2_OPEX = round((_opex_q3 + _opex_q4) / (dcf.CONS_REV_FY27 - dcf.REV_H1_FY27), 4)
DA_PATH = list(np.round(np.linspace(0.013, 0.025, 10), 4))

BASE = Scenario(
    name="基础", **COMMON,
    rev_fy27=dcf.CONS_REV_FY27, rev_fy28=dcf.CONS_REV_FY28,
    growth=[0.38, 0.12, 0.07, 0.05, 0.04, 0.04, 0.035, 0.03],   # FY29 在下方按一致预期 EPS 反解覆盖
    gm=[FY27H2_GM, 0.725, 0.720, 0.710, 0.700, 0.690, 0.680, 0.670, 0.660, 0.650],
    opex=[FY27H2_OPEX, 0.062, 0.065, 0.075, 0.083, 0.090, 0.095, 0.098, 0.100, 0.100],
    tax=[0.17] * 5 + [0.18] * 5, da_pct=DA_PATH, g=0.03, ronic=0.25,
)
BULL = Scenario(
    name="乐观", **COMMON,
    rev_fy27=dcf.CONS_REV_FY27, rev_fy28=750.0,
    growth=[0.40, 0.20, 0.12, 0.08, 0.06, 0.05, 0.04, 0.035],
    gm=[FY27H2_GM, 0.730, 0.730, 0.725, 0.725, 0.720, 0.720, 0.715, 0.710, 0.710],
    opex=[FY27H2_OPEX, 0.060, 0.062, 0.068, 0.073, 0.077, 0.080, 0.083, 0.085, 0.085],
    tax=[0.17] * 5 + [0.18] * 5, da_pct=DA_PATH, g=0.035, ronic=0.35,
)
BEAR = Scenario(
    name="悲观", **COMMON,
    rev_fy27=dcf.CONS_REV_FY27, rev_fy28=600.0,
    growth=[-0.15, -0.05, 0.05, 0.05, 0.04, 0.04, 0.03, 0.03],
    gm=[FY27H2_GM, 0.710, 0.680, 0.650, 0.630, 0.610, 0.600, 0.590, 0.585, 0.580],
    opex=[FY27H2_OPEX, 0.070, 0.095, 0.110, 0.120, 0.125, 0.130, 0.130, 0.130, 0.130],
    tax=[0.17] * 5 + [0.18] * 5, da_pct=DA_PATH, g=0.025, ronic=0.20,
    extra_claims=0.20 * 108.5,   # 担保最大敞口 1,085 亿美元的 20% 作为或有损失（情景假设）
)
PROB = {"悲观": 0.25, "基础": 0.50, "乐观": 0.25}


def regression_betas() -> dict:
    """NVDA 对 SPY 的回归 β（复权收盘价），只作对照；基础情景用行业自下而上 β。"""
    load = lambda t: pd.read_csv(INP / f"yf/hist_{t}.csv", parse_dates=["date"]).set_index("date")["Adj Close"]
    df = pd.concat([load("NVDA"), load("SPY")], axis=1, keys=["n", "s"]).dropna()
    out = {}
    for lab, freq, yrs in [("5y_monthly", "ME", 5), ("2y_weekly", "W-FRI", 2), ("10y_monthly", "ME", 10)]:
        r = df.resample(freq).last().pct_change().dropna()
        r = r[r.index >= df.index[-1] - pd.DateOffset(years=yrs)]
        c = np.cov(r["n"], r["s"])
        b = c[0, 1] / c[1, 1]
        out[lab] = {"beta": b, "blume": 0.67 * b + 0.33, "r2": r["n"].corr(r["s"]) ** 2, "n": len(r)}
    return out


def main() -> None:
    OUT.mkdir(exist_ok=True)
    fy29_eps = FACTS["nq_fy29_eps"]["value"]
    g29 = solve_fy29_growth(BASE, fy29_eps)
    base = replace(BASE, growth=[g29] + BASE.growth[1:])
    scen = {"悲观": BEAR, "基础": base, "乐观": BULL}
    res = {k: value(s) for k, s in scen.items()}
    en = {"悲观": "bear", "基础": "base", "乐观": "bull"}
    for k, r in res.items():
        t = r["table"].copy()
        t["wacc"] = r["wacc"]
        t.to_csv(OUT / f"dcf_projection_{en[k]}.csv", index=False, date_format="%Y-%m-%d")
    pw = sum(PROB[k] * res[k]["per_share"] for k in res)

    sens = sensitivity(base)
    for name, df in sens.items():
        df.to_csv(OUT / f"dcf_sensitivity_{name}.csv")
    rev = reverse(base)

    # ---------- 相对估值：NTM EPS × 参照倍数 ----------
    comps = pd.read_csv(OUT / "comps.csv").set_index("ticker")
    ntm_eps = PRICE / comps.loc["NVDA", "pe_ntm"]
    anchors = {
        "AVGO NTM P/E": comps.loc["AVGO", "pe_ntm"],
        "S&P 500 远期 P/E（FactSet）": FACTS["spx_fwd_pe"]["value"],
        "信息技术板块远期 P/E（FactSet）": FACTS["it_fwd_pe"]["value"],
        "TSM NTM P/E": comps.loc["TSM", "pe_ntm"],
    }
    rel = pd.DataFrame({"anchor": list(anchors), "multiple": list(anchors.values())})
    rel["implied_price"] = rel["multiple"] * ntm_eps
    ref = {  # 仅作参照，不进入区间
        "S&P 500 半导体远期 P/E（Yardeni；NVDA 权重大，循环）": FACTS["spx_semis_fwd_pe_yardeni"]["value"],
        "NVDA 自身 5 年远期 P/E 中位数（Zacks）": FACTS["zacks_fwd_pe_now_and_5y_median"]["value"][1],
    }
    rel_ref = pd.DataFrame({"anchor": list(ref), "multiple": list(ref.values())})
    rel_ref["implied_price"] = rel_ref["multiple"] * ntm_eps
    pd.concat([rel.assign(used=True), rel_ref.assign(used=False)]).to_csv(OUT / "relative_valuation.csv", index=False)

    # ---------- 目标价（12 个月后价格）按股权成本折回今天 ----------
    ke = dcf.RF + BETA * ERP
    sa = FACTS["sa_price_targets"]["value"]
    ud = json.loads((INP / "yf/NVDA.json").read_text())["upgrades_downgrades"]
    ud = pd.DataFrame(ud["data"], index=pd.to_datetime(ud["index"]), columns=ud["columns"])
    recent = ud[(ud.index >= "2026-03-28") & (ud["currentPriceTarget"] > 0)].sort_index().groupby("Firm").tail(1)
    q25, q75 = recent["currentPriceTarget"].quantile([0.25, 0.75])
    pt = {"low": q25, "mid": sa["median"], "high": q75}
    pt_pv = {k: v / (1 + ke) for k, v in pt.items()}

    # ---------- 三法综合 ----------
    w = {"DCF": 0.5, "相对估值": 0.3, "分析师目标价": 0.2}
    dcf_low = sens["wacc_x_g"].loc[0.12, 0.025]
    dcf_high = sens["wacc_x_g"].loc[0.10, 0.035]
    methods = {
        "DCF": {"low": dcf_low, "mid": pw, "high": dcf_high},
        "相对估值": {"low": rel["implied_price"].min(), "mid": rel["implied_price"].mean(),
                  "high": rel["implied_price"].max()},
        "分析师目标价": pt_pv,
    }
    # 合理区间 = 三种方法中值的最小值–最大值（方法间分歧即区间宽度）；综合中值 = 按权重加权的中值。
    # 各方法自身的低/高值只在表里展示，不参与区间端点。
    mids = {m: methods[m]["mid"] for m in methods}
    blend = {"low": min(mids.values()), "mid": sum(w[m] * mids[m] for m in w), "high": max(mids.values())}
    upside_mid = blend["mid"] / PRICE - 1
    pos = (PRICE - blend["low"]) / (blend["high"] - blend["low"])
    # 打分规则：综合中值相对现价每 +10% 加 1 分、每 −10% 减 1 分（四舍五入到整数），5 分 = 合理，0–10 截断
    score = int(np.clip(5 + np.floor(upside_mid / 0.10 + 0.5), 0, 10))

    # ---------- 打分稳健性：改一个关键假设，其余不变 ----------
    def blended_score(scen_map: dict, weights: dict, wacc_ov: float | None = None) -> tuple[float, float, int]:
        vals = {k: value(replace(sc, wacc_override=wacc_ov) if wacc_ov else sc)["per_share"]
                for k, sc in scen_map.items()}
        pw_ = sum(PROB[k] * vals[k] for k in vals)
        mids_ = {"DCF": pw_, "相对估值": methods["相对估值"]["mid"], "分析师目标价": methods["分析师目标价"]["mid"]}
        mid_ = sum(weights[m] * mids_[m] for m in weights)
        up_ = mid_ / PRICE - 1
        return pw_, mid_, int(np.clip(5 + np.floor(up_ / 0.10 + 0.5), 0, 10))

    ALT_G29 = 0.20   # 稳健性：FY29 不锚定一致预期时的替代增速（假设）
    no_cons29 = replace(base, growth=[ALT_G29] + base.growth[1:])
    robust = {}
    for label, sm, ww, wo in [
        ("定稿假设", scen, w, None),
        ("WACC −1pp", scen, w, wacc(base) - 0.01),
        ("WACC +1pp", scen, w, wacc(base) + 0.01),
        ("FY29 不用一致预期（+20%）", {**scen, "基础": no_cons29}, w, None),
        ("权重 70/20/10", scen, {"DCF": 0.7, "相对估值": 0.2, "分析师目标价": 0.1}, None),
        ("只用 DCF", scen, {"DCF": 1.0, "相对估值": 0.0, "分析师目标价": 0.0}, None),
    ]:
        pw_, mid_, sc_ = blended_score(sm, ww, wo)
        robust[label] = {"dcf_pw": pw_, "blend_mid": mid_, "upside": mid_ / PRICE - 1, "score": sc_}
    pd.DataFrame(robust).T.to_csv(OUT / "score_robustness.csv")

    base_fy29_20 = value(no_cons29)["per_share"]
    gm_minus1 = value(replace(base, gm=[x - 0.01 for x in base.gm]))["per_share"] - res["基础"]["per_share"]
    prob_shift = 0.10 * (res["基础"]["per_share"] - res["悲观"]["per_share"])
    betas = regression_betas()

    summary = {
        "asof": "2026-09-25", "price": PRICE, "rf": dcf.RF, "beta": BETA, "erp": ERP, "kd": KD,
        "ke": ke, "wacc": wacc(base), "debt_fv": dcf.DEBT_FV, "shares_diluted_bn": DIL0,
        "non_operating_net_bn": dcf.CASH_DEBTSEC + dcf.EQ_INV_MKT + dcf.EQ_INV_NONMKT - dcf.DEBT_FV,
        "fy29_growth_solved": g29, "fy29_eps_target": fy29_eps,
        "scenarios": {k: {kk: (float(vv) if isinstance(vv, (float, np.floating)) else vv)
                          for kk, vv in r.items() if kk != "table"} | {"prob": PROB[k]} for k, r in res.items()},
        "scenario_params": {k: {kk: vv for kk, vv in asdict(s).items() if kk != "notes"} for k, s in scen.items()},
        "prob_weighted": pw,
        "eps_path_base": eps_path(base).round(4).to_dict(orient="records"),
        "eps_path_bull": eps_path(BULL).round(4).to_dict(orient="records"),
        "eps_path_bear": eps_path(BEAR).round(4).to_dict(orient="records"),
        "reverse": {k: float(v) for k, v in rev.items()},
        "ntm_eps": ntm_eps,
        "relative": rel.to_dict(orient="records"), "relative_ref": rel_ref.to_dict(orient="records"),
        "pt_raw": pt, "pt_pv": pt_pv, "pt_recent_firms": int(len(recent)),
        "methods": methods, "weights": w, "blend": blend, "upside_mid": upside_mid,
        "price_position_in_range": pos, "score": score, "score_robustness": robust,
        "ps_base_fy29_20": base_fy29_20, "alt_fy29_growth": ALT_G29, "gm_minus1pt_delta": gm_minus1, "prob_shift_10pt_delta": prob_shift,
        "regression_betas": betas, "fy27h2_gm": FY27H2_GM, "fy27h2_opex": FY27H2_OPEX,
        "opex_q4_assumed": _opex_q4, "q_rev_cons": _q_rev, "opex_q2": _opex_q2,
        "shares_out_bn": dcf.SHARES_OUT, "rev_h1_fy27": dcf.REV_H1_FY27, "rev_fy26": dcf.REV_FY26,
        "dcf_value_over_fy28_eps": res["基础"]["per_share"] / dcf.CONS_EPS_FY28,
        "cons": {"rev_fy27": dcf.CONS_REV_FY27, "rev_fy28": dcf.CONS_REV_FY28, "eps_fy28": dcf.CONS_EPS_FY28,
                 "rev_fy28_low": dcf.CONS_REV_FY28_LOW, "rev_fy28_high": dcf.CONS_REV_FY28_HIGH},
    }
    (OUT / "valuation_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=float))

    print(f"β={BETA:.3f} ERP={ERP:.4f} ke={ke:.4f} WACC={wacc(base):.4f}  FY29 增速（反解）={g29:.4f}")
    for k, r in res.items():
        print(f"{k}: ${r['per_share']:.1f}  EV={r['ev']:.0f}  TV占比={r['tv_share']:.2f}  FY36收入={r['fy36_revenue']:.0f}"
              f"  FY36 EBIT率={r['fy36_ebit_margin']:.3f}  FY28-36 CAGR={r['rev_cagr_fy28_fy36']:.3f}")
    print(f"概率加权 ${pw:.1f}")
    print("基础情景 EPS 路径：\n", eps_path(base).round(3).to_string())
    print("反向 DCF：", {k: round(float(v), 4) for k, v in rev.items()})
    print(rel.round(2).to_string()); print(rel_ref.round(2).to_string())
    print("目标价：", pt, {k: round(v, 1) for k, v in pt_pv.items()}, "近 6 个月有目标价的机构数", len(recent))
    print("三法：", {m: {k: round(v, 1) for k, v in d.items()} for m, d in methods.items()})
    print("综合：", {k: round(v, 1) for k, v in blend.items()}, f"中值相对现价 {upside_mid:+.1%}  现价在区间位置 {pos:.2f}  分数 {score}")
    for name, df in sens.items():
        print(name); print(df.round(0).to_string())
    print(pd.DataFrame(robust).T.round(3).to_string())


if __name__ == "__main__":
    main()
