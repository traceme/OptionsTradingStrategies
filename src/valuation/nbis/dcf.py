"""NBIS DCF（FCFF，资本存量驱动）、敏感性、反向 DCF。估值日 2026-09-25（收盘 237.33）。

为什么用资本存量模型：AI 云的收入由已部署的算力（GPU + 数据中心）决定，资本开支 = 新增产能 + 旧设备更替。
  K_t   年末经营资本存量（PP&E 原值口径）= κ_t × R_{t+1}：产能先于收入到位，κ = 每 1 美元次年收入所需资本（资本密集度）
  D&A_t = δ × K_{t−1}（直线法：原值 × 各类资产 1/年限的加权；按上年末存量计）；δ 由 20-F 的 PP&E 构成与折旧年限算出
  Capex_t = K_t − K_{t−1} + D&A_t（原值口径下，维持性更替 = 到期报废的原值；稳态时等于折旧，高增长期略高估，偏保守）
  ROIC_t = EBIT_t ×(1−税率) / K_{t−1}（以原值为分母，低于以净值为分母的常见口径）
  EBITDA_t = m_t × R_t（m 含 SBC：SBC 视为现金成本）
  税 = 25.8% × max(0, EBIT − 可用亏损抵扣)
  客户预付款（递延收入）余额 DR_t = φ_t × R_{t+1}（为次年服务预收）；ΔDR 计入 FCFF（2026 下半年从 6/30 实际余额 59.75 亿起算）
  FCFF = EBITDA − 税 − Capex + ΔDR
  终值 = FCFF_{T+1} / (WACC − g)，T+1 年按同一存量规则计算（κ、φ 不变 → 永续期再投资 = κ·g·R + δ·K − φ·g·R）
股权桥：EV + 6/30 现金 + 6/30 后新增融资净现金 + 股权投资账面值 − 非转换债务 − 价外可转债账面值；
       6/30 的递延收入已作为 ΔDR 的起点进入现金流，不再另扣；
       价内可转债按已转换计股数，并与每股价值迭代到一致（capital.NOTES）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq

import capital as cap

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nbis_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"
ASOF = pd.Timestamp("2026-09-25")
PRICE = 237.33
TAX = 0.258                 # 荷兰法定税率（中期报表 Note 10）
FACTS = {f["key"]: f for f in json.loads((INP / "web_facts.json").read_text())["facts"]}
PPE_2025 = FACTS["ppe_mix_2025"]["value"]["gross"] / 1e3   # 2025-12-31 PP&E 原值（含未投用资产，十亿美元）
_H1 = pd.read_csv(OUT / "table_annual.csv").set_index("period").loc["2026H1"]
H1_CAPEX = _H1["capex"] / 1e3                               # 2026 上半年资本开支（十亿美元）
H1_EBITDA_INCL_SBC = (_H1["adj_ebitda"] - _H1["sbc"]) / 1e3  # 2026 上半年 EBITDA（含 SBC）
YEARS = list(range(2026, 2036))   # 2026（按下半年计现金流）… 2035


@dataclass
class Scenario:
    name: str
    rev: list[float]            # 2026…2035 收入（十亿美元，10 个）
    margin: list[float]         # EBITDA 率（含 SBC），2026…2035
    kappa: list[float]          # 资本密集度，2026…2035（K_t = κ_t × R_{t+1}）
    delta: float = 0.17
    g: float = 0.03
    wacc: float = 0.13
    phi: list[float] | None = None  # 递延收入 / 次年收入，2026…2035（None = 0，即不建模预付款）
    nol: float = 3.0            # 可用于抵扣的税务亏损（十亿美元，假设）
    extra_claims: float = 0.0   # 额外扣减（十亿美元）


def ust_rf() -> float:
    u = pd.read_csv(INP / "macro/UST_daily_yield_curve_2026.csv")
    u["Date"] = pd.to_datetime(u["Date"])
    return float(u.loc[u["Date"] == ASOF, "10 Yr"].iloc[0]) / 100


def project(s: Scenario) -> pd.DataFrame:
    R = np.array(s.rev)
    R_next = np.r_[R[1:], R[-1] * (1 + s.g)]
    K = np.array(s.kappa) * R_next
    K_prev = np.r_[PPE_2025, K[:-1]]
    da = s.delta * K_prev
    capex = K - K_prev + da
    ebitda = np.array(s.margin) * R
    ebit = ebitda - da
    tax, nol = [], s.nol
    for e in ebit:
        use = min(max(e, 0), nol)
        nol -= use
        tax.append(TAX * max(e - use, 0))
    phi = np.array(s.phi if s.phi is not None else [0.0] * len(R))
    DR = phi * R_next
    d_dr = DR - np.r_[cap.DEFERRED_REV_0630 / 1e3, DR[:-1]]
    p = pd.DataFrame({"year": YEARS, "revenue": R, "ebitda_margin": s.margin, "ebitda": ebitda, "da": da,
                      "ebit": ebit, "tax": tax, "capex": capex, "K_end": K, "kappa": s.kappa, "DR_end": DR, "d_dr": d_dr})
    p["fcff"] = p["ebitda"] - p["tax"] - p["capex"] + p["d_dr"]
    # 2026：只计下半年（上半年已发生，现金在 6/30 资产负债表里），扣除上半年实际资本开支与 EBITDA（含 SBC）
    p.loc[0, "fcff"] = (p.loc[0, "ebitda"] - H1_EBITDA_INCL_SBC) - p.loc[0, "tax"] - (p.loc[0, "capex"] - H1_CAPEX) \
        + p.loc[0, "d_dr"]
    mid = [pd.Timestamp("2026-10-01")] + [pd.Timestamp(f"{y}-07-01") for y in YEARS[1:]]
    p["t"] = [max((m - ASOF).days / 365, 0.0) for m in mid]
    return p


def terminal(s: Scenario, p: pd.DataFrame) -> float:
    R1 = p.iloc[-1]["revenue"] * (1 + s.g)
    K0 = p.iloc[-1]["K_end"]
    K1 = s.kappa[-1] * R1 * (1 + s.g)
    ebitda = s.margin[-1] * R1
    da = s.delta * K0
    ebit = ebitda - da
    phi = (s.phi[-1] if s.phi is not None else 0.0)
    d_dr = phi * R1 * (1 + s.g) - p.iloc[-1]["DR_end"]
    fcff = ebitda - TAX * max(ebit, 0) - (K1 - K0 + da) + d_dr
    return fcff / (s.wacc - s.g)


def equity_bridge(ev: float, s: Scenario) -> dict:
    """EV（十亿美元）→ 每股价值；价内可转债按已转换并迭代。"""
    base_claims = (cap.CASH_0630 + cap.NEW_FIN_NET_M + cap.EQUITY_INV_0630) / 1e3 \
        - (cap.OTHER_DEBT_0630_M + cap.SECURED_DEBT_M) / 1e3 - s.extra_claims
    price = max(ev * 1e3 / cap.basic_shares(), 1.0)  # 初值
    for _ in range(50):
        d = cap.diluted(price)
        eq = ev + base_claims - d["convertible_debt_m"] / 1e3
        new = eq * 1e9 / d["shares"]
        if abs(new - price) < 1e-6:
            break
        price = new
    return {"equity": eq, "per_share": price, "shares": d["shares"], "itm": d["itm_notes"],
            "non_operating_net": base_claims - d["convertible_debt_m"] / 1e3}


def value(s: Scenario) -> dict:
    p = project(s)
    p["df"] = (1 + s.wacc) ** -p["t"]
    p["pv"] = p["fcff"] * p["df"]
    tv = terminal(s, p)
    t_end = (pd.Timestamp("2035-12-31") - ASOF).days / 365
    pv_tv = tv * (1 + s.wacc) ** -t_end
    ev = p["pv"].sum() + pv_tv
    b = equity_bridge(ev, s)
    last = p.iloc[-1]
    roic = last["ebit"] * (1 - TAX) / p.iloc[-2]["K_end"]
    return {"scenario": s.name, "ev": ev, "pv_explicit": p["pv"].sum(), "tv": tv, "pv_tv": pv_tv,
            "tv_share": pv_tv / ev if ev > 0 else np.nan, **b, "upside": b["per_share"] / PRICE - 1,
            "rev_2030": p.loc[p["year"] == 2030, "revenue"].iloc[0], "rev_2035": last["revenue"],
            "roic_2035": roic, "cum_fcff_2026_2029": p.loc[p["year"] <= 2029, "fcff"].sum(), "table": p}


def sensitivity(s: Scenario) -> dict[str, pd.DataFrame]:
    """网格以基础情景为中心：WACC ±1/±2pp；长期 EBITDA 率 40%–65%；长期 κ 1.0–2.0。"""
    out = {}
    waccs = [round(s.wacc + d, 4) for d in (-0.02, -0.01, 0.0, 0.01, 0.02)]
    margins = [0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
    kappas = [1.0, 1.2, 1.4, 1.6, 1.8, 2.0]

    def with_lt(sc: Scenario, m: float | None = None, k: float | None = None) -> Scenario:
        mg = list(sc.margin)
        kp = list(sc.kappa)
        if m is not None:  # 长期 EBITDA 率：替换基础路径中从 2029 年起向长期值的过渡与长期值（过渡段按同样步长线性）
            mg = mg[:3] + [mg[2] + (m - mg[2]) * i / 3 for i in (1, 2)] + [m] * 5
        if k is not None:  # 从 2029 起的长期资本密集度
            kp = kp[:3] + [k] * 7
        return replace(sc, margin=mg, kappa=kp)

    out["wacc_x_margin"] = pd.DataFrame([[value(replace(with_lt(s, m=m), wacc=w))["per_share"] for m in margins]
                                         for w in waccs], index=waccs, columns=margins)
    out["kappa_x_margin"] = pd.DataFrame([[value(with_lt(s, m=m, k=k))["per_share"] for m in margins]
                                          for k in kappas], index=kappas, columns=margins)
    gs = [0.02, 0.025, 0.03, 0.035, 0.04]
    out["wacc_x_g"] = pd.DataFrame([[value(replace(s, wacc=w, g=g))["per_share"] for g in gs] for w in waccs],
                                   index=waccs, columns=gs)
    scales = [0.6, 0.8, 1.0, 1.2, 1.4]  # 2029 年起收入整体缩放（相对基础路径；2026–2028 为一致预期，不缩放）

    def scaled(sc: Scenario, f: float) -> Scenario:
        return replace(sc, rev=list(sc.rev[:3]) + [x * f for x in sc.rev[3:]])

    out["revscale_x_wacc"] = pd.DataFrame([[value(replace(scaled(s, f), wacc=w))["per_share"] for w in waccs]
                                           for f in scales], index=scales, columns=waccs)
    return out


def reverse(s: Scenario) -> dict:
    """反向 DCF：其余假设取基础情景，分别反解 (1) 2029–2035 收入统一增速（2026–2028 为一致预期）；(2) 长期 EBITDA 率；
    (3) 长期资本密集度；(4) 隐含折现率。"""
    tgt = PRICE

    def f_g(x):
        rev = list(s.rev[:3])
        for _ in range(7):
            rev.append(rev[-1] * (1 + x))
        return value(replace(s, rev=rev))["per_share"] - tgt

    def f_m(m):
        mg = list(s.margin[:3]) + [s.margin[2] + (m - s.margin[2]) * i / 3 for i in (1, 2)] + [m] * 5
        return value(replace(s, margin=mg))["per_share"] - tgt

    def f_k(k):
        return value(replace(s, kappa=list(s.kappa[:3]) + [k] * 7))["per_share"] - tgt

    def f_w(w):
        return value(replace(s, wacc=w))["per_share"] - tgt

    out = {}
    for name, f, lo, hi in [("implied_growth_2029_35", f_g, -0.3, 1.5), ("implied_lt_margin", f_m, 0.05, 0.95),
                            ("implied_lt_kappa", f_k, 0.3, 5.0), ("implied_wacc", f_w, 0.04, 0.40)]:
        try:
            out[name] = brentq(f, lo, hi)
        except ValueError:
            out[name] = np.nan
    if not np.isnan(out.get("implied_growth_2029_35", np.nan)):
        out["implied_rev_2035"] = s.rev[2] * (1 + out["implied_growth_2029_35"]) ** 7
    return out
