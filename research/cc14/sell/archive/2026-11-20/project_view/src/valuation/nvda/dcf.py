"""NVDA 绝对估值：FCFF 三阶段 DCF、敏感性、反向 DCF、三情景。估值日 2026-09-25（收盘价 225.07）。

结构
  期间：FY27 下半年（2026-07-27 至 2027-01-31）+ FY28…FY36 共 9 个完整财年，终值在 FY36 末。
  折现：期中折现，时间 = 期间中点距估值日的年数（ACT/365）。
  FCFF = EBIT×(1−税率) + 折旧摊销 − 资本开支 − Δ经营营运资本 − Δ其他长期经营资产
  EBIT = 收入 ×（毛利率 − 经营费用率）；FY27 起公司非 GAAP 口径已含 SBC，这里把 SBC 当作现金成本，不加回。
  终值 = NOPAT(FY36)×(1+g)×(1 − g/RONIC) / (WACC − g)：永续期再投资率由 g 与新增资本回报率一致决定。
  股权价值 = 经营 EV + 现金与有价债券 + 股权投资（上市按 7/26 公允价、非上市按账面）− 债务公允价值；
  每股 = 股权价值 / 稀释股数（7/26 流通 24,147M + Q2 稀释增量 95M）。

所有假设集中在 ASSUMPTIONS 与 SCENARIOS；每个假设的依据写在报告第 5 节。
输入：outputs/fin_quarterly.csv（资产负债表与 FY26/FY27 实际）、inputs/yf/NVDA.json（一致预期）、
      inputs/macro/UST_daily_yield_curve_2026.csv（无风险利率）
输出：outputs/dcf_*.csv、outputs/dcf_summary.json
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
ASOF = pd.Timestamp("2026-09-25")
PRICE = 225.07

# ---------- 事实输入（来自申报与行情快照，脚本内读取或核对） ----------
q = pd.read_csv(OUT / "fin_quarterly.csv", parse_dates=["period_end"]).set_index("label")
yf = json.loads((INP / "yf/NVDA.json").read_text())


def yf_frame(k: str) -> pd.DataFrame:
    o = yf[k]
    return pd.DataFrame(o["data"], index=o["index"], columns=o["columns"])


EE, RE = yf_frame("earnings_estimate"), yf_frame("revenue_estimate")
REV_FY26 = q.loc[["Q1 FY26", "Q2 FY26", "Q3 FY26", "Q4 FY26"], "revenue"].sum() / 1e9
REV_H1_FY27 = q.loc[["Q1 FY27", "Q2 FY27"], "revenue"].sum() / 1e9
CONS_REV_FY27, CONS_REV_FY28 = RE.loc["0y", "avg"] / 1e9, RE.loc["+1y", "avg"] / 1e9
CONS_REV_FY28_LOW, CONS_REV_FY28_HIGH = RE.loc["+1y", "low"] / 1e9, RE.loc["+1y", "high"] / 1e9
CONS_EPS_FY28 = EE.loc["+1y", "avg"]
b = q.loc["Q2 FY27"]
CASH_DEBTSEC = (b["cash"] + b["mkt_debt_sec"]) / 1e9          # 22,443 + 34,143
EQ_INV_MKT = b["mkt_equity_sec"] / 1e9                        # 42,783（公允价，7/26）
EQ_INV_NONMKT = 51.157                                        # 10-Q 资产负债表 "Non-marketable securities"（账面）
DEBT_FV = 31.4                                                # 10-Q Note 9：债务公允价值 314 亿（账面 333.66 亿）
SHARES_OUT, DILUTIVE = 24.147, 0.095                          # 十亿股：7/26 流通；Q2 稀释加权 − 基本加权
# 经营营运资本 = 应收 + 存货 + 预付 − 应付 − 应计（百万，新闻稿资产负债表）
NWC_FY26_END = 38_466 + 21_403 + 3_180 - 9_812 - 21_352       # 2026-01-25
NWC_Q2FY27 = 63_059 + 31_575 + 3_409 - 15_059 - 26_960       # 2026-07-26
OTHER_LT_Q2FY27, OTHER_LT_FY26_END = 15_746, 8_301            # "Other assets"（含长期预付供应款）

ust = pd.read_csv(INP / "macro/UST_daily_yield_curve_2026.csv")
ust["Date"] = pd.to_datetime(ust["Date"])
RF = float(ust.loc[ust["Date"] == ASOF, "10 Yr"].iloc[0]) / 100  # 5.17%


@dataclass
class Scenario:
    name: str
    rev_fy27: float                      # 十亿美元
    rev_fy28: float
    growth: list[float]                  # FY29…FY36 收入增速（8 个）
    gm: list[float]                      # FY27H2, FY28…FY36 毛利率（10 个）
    opex: list[float]                    # 同上，经营费用率（含 SBC）
    tax: list[float]                     # 同上，税率
    capex_pct: float = 0.030             # 资本开支 / 收入
    da_pct: float | list[float] = 0.013  # 折旧摊销 / 收入（标量或 10 个期间的路径）
    nwc_pct: float = NWC_FY26_END / 1e3 / REV_FY26   # 经营营运资本 / 当年收入（FY26 末校准 = 14.8%）
    other_pct: float = OTHER_LT_FY26_END / 1e3 / REV_FY26  # 其他长期经营资产 / 当年收入（3.8%）
    g: float = 0.03                      # 永续增长
    ronic: float = 0.25                  # 永续期新增资本回报率
    beta: float = 1.50
    erp: float = 0.045
    kd: float = 0.056                    # 税前债务成本
    extra_claims: float = 0.0            # 额外扣减（十亿美元，情景用：担保/承诺风险）
    wacc_override: float | None = None
    notes: dict = field(default_factory=dict)


def wacc(s: Scenario) -> float:
    if s.wacc_override is not None:
        return s.wacc_override
    ke = RF + s.beta * s.erp
    e = PRICE * SHARES_OUT
    wd = DEBT_FV / (e + DEBT_FV)
    return (1 - wd) * ke + wd * s.kd * (1 - 0.17)


def periods() -> pd.DataFrame:
    """FY27H2 + FY28…FY36 的起止日与折现时点。"""
    rows = [("FY27H2", pd.Timestamp("2026-07-27"), pd.Timestamp("2027-01-31"))]
    start = pd.Timestamp("2027-02-01")
    for fy in range(2028, 2037):
        end = start + pd.DateOffset(years=1) - pd.Timedelta(days=1)
        rows.append((f"FY{fy % 100}", start, end))
        start = end + pd.Timedelta(days=1)
    p = pd.DataFrame(rows, columns=["period", "start", "end"])
    mid = p["start"] + (p["end"] - p["start"]) / 2
    # FY27H2 的中点在估值日之后约 1 个月；已发生部分已在现金里，这里只按中点折现（影响 <0.2%）
    p["t"] = ((mid - ASOF).dt.days / 365).clip(lower=0.0)
    p["t_end"] = (p["end"] - ASOF).dt.days / 365
    return p


def project(s: Scenario) -> pd.DataFrame:
    p = periods()
    rev = [s.rev_fy27, s.rev_fy28]
    for gr in s.growth:
        rev.append(rev[-1] * (1 + gr))
    fy_rev = np.array(rev)                                   # FY27…FY36（10 个）
    period_rev = fy_rev.copy()
    period_rev[0] = s.rev_fy27 - REV_H1_FY27                 # FY27 下半年
    p["revenue"] = period_rev
    p["fy_revenue"] = fy_rev
    p["gm"], p["opex_pct"], p["tax"] = s.gm, s.opex, s.tax
    p["ebit_margin"] = p["gm"] - p["opex_pct"]
    p["ebit"] = p["revenue"] * p["ebit_margin"]
    p["nopat"] = p["ebit"] * (1 - p["tax"])
    p["da_pct"] = s.da_pct if isinstance(s.da_pct, list) else [s.da_pct] * len(p)
    p["da"] = p["revenue"] * p["da_pct"]
    p["capex"] = p["revenue"] * s.capex_pct
    nwc = s.nwc_pct * fy_rev
    oth = s.other_pct * fy_rev
    p["d_nwc"] = np.diff(np.r_[NWC_Q2FY27 / 1e3, nwc])       # FY27H2 从 7/26 实际值起算
    p["d_other"] = np.diff(np.r_[OTHER_LT_Q2FY27 / 1e3, oth])
    p["fcff"] = p["nopat"] + p["da"] - p["capex"] - p["d_nwc"] - p["d_other"]
    return p


def value(s: Scenario) -> dict:
    p = project(s)
    w = wacc(s)
    p["df"] = (1 + w) ** -p["t"]
    p["pv"] = p["fcff"] * p["df"]
    last = p.iloc[-1]
    fcff_t1 = last["nopat"] * (1 + s.g) * (1 - s.g / s.ronic)
    tv = fcff_t1 / (w - s.g)
    pv_tv = tv * (1 + w) ** -last["t_end"]
    ev = p["pv"].sum() + pv_tv
    equity = ev + CASH_DEBTSEC + EQ_INV_MKT + EQ_INV_NONMKT - DEBT_FV - s.extra_claims
    per_share = equity / (SHARES_OUT + DILUTIVE)
    return {"scenario": s.name, "wacc": w, "pv_explicit": p["pv"].sum(), "tv": tv, "pv_tv": pv_tv,
            "tv_share": pv_tv / ev, "ev": ev, "equity": equity, "per_share": per_share,
            "upside": per_share / PRICE - 1, "tv_multiple_nopat": tv / last["nopat"],
            "fy36_revenue": last["fy_revenue"], "fy36_ebit_margin": last["ebit_margin"],
            "rev_cagr_fy28_fy36": (last["fy_revenue"] / s.rev_fy28) ** (1 / 8) - 1, "table": p}


# ---------- 假设 ----------
FY27H2_GM = 0.740   # Q3 指引 74.0%±0.5pt；Q4 取同值
FY27H2_OPEX = round(9.0 / 108.0, 3)  # Q3 非 GAAP 经营费用指引 90 亿 / 收入指引 1,080 亿 = 8.3%
BASE = Scenario(
    name="基础",
    rev_fy27=CONS_REV_FY27, rev_fy28=CONS_REV_FY28,
    growth=[0.20, 0.12, 0.08, 0.06, 0.05, 0.04, 0.04, 0.035],
    gm=[FY27H2_GM, 0.740, 0.730, 0.720, 0.710, 0.700, 0.690, 0.680, 0.670, 0.660],
    opex=[FY27H2_OPEX, 0.078, 0.080, 0.085, 0.090, 0.095, 0.100, 0.105, 0.110, 0.110],
    tax=[0.17, 0.17, 0.17, 0.17, 0.17, 0.18, 0.18, 0.18, 0.18, 0.18],
)
SCENARIOS: dict[str, Scenario] = {}  # 在 main() 里按报告定稿参数填写


def sensitivity(s: Scenario) -> dict[str, pd.DataFrame]:
    out = {}
    waccs = [0.09, 0.10, 0.11, 0.12, 0.13]
    gs = [0.02, 0.025, 0.03, 0.035, 0.04]
    out["wacc_x_g"] = pd.DataFrame([[value(replace(s, wacc_override=w, g=g))["per_share"] for g in gs]
                                    for w in waccs], index=waccs, columns=gs)
    margins = [0.40, 0.45, 0.50, 0.55, 0.60, 0.65]

    def with_terminal_margin(m: float) -> Scenario:
        # 终值年 EBIT 率 = m：毛利率路径不变，经营费用率从 FY29 起线性调整到 (毛利率 − m)
        target_opex = s.gm[-1] - m
        opex = list(s.opex[:2]) + list(np.linspace(s.opex[2], target_opex, 8))
        return replace(s, opex=opex)

    out["wacc_x_margin"] = pd.DataFrame([[value(replace(with_terminal_margin(m), wacc_override=w))["per_share"]
                                          for m in margins] for w in waccs], index=waccs, columns=margins)
    shifts = [-0.10, -0.05, 0.0, 0.05, 0.10]

    def with_growth_shift(d: float) -> Scenario:
        return replace(s, growth=[max(x + d, -0.5) for x in s.growth[:3]] + s.growth[3:])

    fy28s = [CONS_REV_FY28_LOW, 550.0, CONS_REV_FY28, 750.0, CONS_REV_FY28_HIGH]
    out["fy28rev_x_wacc"] = pd.DataFrame([[value(replace(s, rev_fy28=r, wacc_override=w))["per_share"]
                                           for w in waccs] for r in fy28s], index=[round(x, 1) for x in fy28s],
                                         columns=waccs)
    out["growth_shift_x_wacc"] = pd.DataFrame([[value(replace(with_growth_shift(d), wacc_override=w))["per_share"]
                                                for w in waccs] for d in shifts], index=shifts, columns=waccs)
    return out


def reverse(s: Scenario) -> dict:
    """反向 DCF：给定现价，分别反解 (1) FY29–FY36 统一收入增速；(2) 终值年 EBIT 率；(3) 隐含折现率；
    (4) FY28 之后的单阶段永续增长（EV = FCFF_FY29 / (WACC − g)）。其余假设取基础情景。"""
    target = PRICE

    def f_growth(x):
        return value(replace(s, growth=[x] * 8))["per_share"] - target

    def f_margin(m):
        opex = list(s.opex[:2]) + list(np.linspace(s.opex[2], s.gm[-1] - m, 8))
        return value(replace(s, opex=opex))["per_share"] - target

    def f_wacc(w):
        return value(replace(s, wacc_override=w))["per_share"] - target

    res = {"implied_uniform_growth_fy29_36": brentq(f_growth, -0.20, 0.60),
           "implied_terminal_ebit_margin": brentq(f_margin, 0.05, 0.95),
           "implied_wacc": brentq(f_wacc, 0.05, 0.25)}
    # 单阶段：以 FY28 为基年
    base = value(s)
    p = base["table"]
    w = base["wacc"]
    ev_mkt = target * (SHARES_OUT + DILUTIVE) - (CASH_DEBTSEC + EQ_INV_MKT + EQ_INV_NONMKT - DEBT_FV)
    pv_h2 = p.iloc[0]["pv"]
    fcff28 = p.iloc[1]["fcff"]
    # EV − PV(FY27H2) = FCFF_FY28 × (1+w)^(−t28) × (1+w)/(w−g) 近似：以 FY28 为第一年现金流的永续
    t28 = p.iloc[1]["t"]
    lhs = (ev_mkt - pv_h2) * (1 + w) ** t28
    res["implied_perpetual_growth_after_fy27"] = w - fcff28 / lhs
    res["market_ev_operating"] = ev_mkt
    res["uniform_growth_fy36_revenue"] = CONS_REV_FY28 * (1 + res["implied_uniform_growth_fy29_36"]) ** 8
    return res


