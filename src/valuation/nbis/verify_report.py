"""NBIS 估值报告核查：报告 = 脚本输出；DCF 与股权桥恒等式成立；基础情景 2026–2028 年复现一致预期；关键数字与一手原文一致；
文字引文逐字可查。

退出码 0 = 全部通过；1 = 有失败项。结果写入 outputs/V_status_verify_nbis_valuation.json。
只证明报告与脚本、原文一致，不证明假设正确。
用法（项目根目录）：python3 -W ignore src/valuation/nbis/verify_report.py
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT / "research/valuation/nbis_2026-09-28"
OUT, INP = BASE / "outputs", BASE / "inputs"
REPORT = ROOT / "research/valuation/NBIS_估值分析_2026-09-28.md"
PY = sys.executable
checks: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def norm(t: str) -> str:
    return re.sub(r"\s+", " ", t)


def main() -> int:
    sys.path.insert(0, str(HERE))
    import render_report as rr

    # 1) 报告 = 模板 + 输出
    before = REPORT.read_text()
    rr.build()
    rendered, missing = rr.render_text()
    check("报告与脚本渲染结果逐字一致", rendered == before and not missing, f"{len(before)} 字符")
    check("报告中没有未替换的占位符", "{{" not in before)

    # 2) 文字事实逐字可查
    r = subprocess.run([PY, "-W", "ignore", str(HERE / "check_web_facts.py")], capture_output=True, text=True)
    check("web_facts 原文片段逐字核对", r.returncode == 0, r.stdout.strip().splitlines()[0] if r.stdout else r.stderr[-200:])

    # 3) DCF 恒等式（逐情景、逐年）
    import capital as cap
    import dcf
    import valuation as vm

    S = json.loads((OUT / "valuation_summary.json").read_text())
    F = {f["key"]: f for f in json.loads((INP / "web_facts.json").read_text())["facts"]}
    for k, en in [("悲观", "bear"), ("基础", "base"), ("乐观", "bull")]:
        p = pd.read_csv(OUT / f"dcf_projection_{en}.csv")
        sp, sc = S["scenario_params"][k], S["scenarios"][k]
        k_prev = np.r_[dcf.PPE_2025, p["K_end"].values[:-1]]
        check(f"{k}：折旧 = δ × 上年末资本存量", np.allclose(p["da"], sp["delta"] * k_prev, atol=1e-9))
        check(f"{k}：资本开支 = ΔK + 折旧", np.allclose(p["capex"], p["K_end"] - k_prev + p["da"], atol=1e-9))
        check(f"{k}：K = κ × 次年收入", np.allclose(p["K_end"], np.array(sp["kappa"]) *
                                                np.r_[p["revenue"].values[1:], p["revenue"].values[-1] * (1 + sp["g"])], atol=1e-9))
        f_full = p["ebitda"] - p["tax"] - p["capex"] + p["d_dr"]
        f26 = (p.loc[0, "ebitda"] - dcf.H1_EBITDA_INCL_SBC) - p.loc[0, "tax"] - (p.loc[0, "capex"] - dcf.H1_CAPEX) + p.loc[0, "d_dr"]
        check(f"{k}：FCFF = EBITDA − 税 − 资本开支 + Δ递延收入（2026 年只计下半年）",
              np.allclose(p["fcff"].values[1:], f_full.values[1:], atol=1e-9) and close(p.loc[0, "fcff"], f26, 1e-9))
        check(f"{k}：EV = 显式期现值 + 终值现值", close(p["pv"].sum() + sc["pv_tv"], sc["ev"], 1e-9))
        check(f"{k}：股权价值 = EV + 非经营净资产", close(sc["ev"] + sc["non_operating_net"], sc["equity"], 1e-9))
        check(f"{k}：每股 × 股数 = 股权价值", close(sc["per_share"] * sc["shares"] / 1e9, sc["equity"], 1e-6))
        if sc["per_share"] > 0:
            check(f"{k}：可转债稀释迭代到不动点", close(cap.diluted(sc["per_share"])["shares"], sc["shares"], 1e-3))
        check(f"{k}：有限责任下限", close(sc["per_share_floored"], max(sc["per_share"], 0.0), 1e-12))
        v = dcf.value(Scenario_from(sp))
        check(f"{k}：由参数重算每股价值一致", close(v["per_share"], sc["per_share"], 1e-6), f"{v['per_share']:.4f}")

    # 4) 基础情景复现一致预期（2026–2028）
    b = pd.read_csv(OUT / "dcf_projection_base.csv").set_index("year")
    yre = json.loads((INP / "yf/NBIS.json").read_text())["revenue_estimate"]
    yre = pd.DataFrame(yre["data"], index=yre["index"], columns=yre["columns"])
    ms_r, ms_e = F["ms_sales"]["value"], F["ms_ebitda"]["value"]
    check("基础情景 2026–2027 年收入 = S&P Global（Yahoo）一致预期",
          close(b.loc[2026, "revenue"], yre.loc["0y", "avg"] / 1e9, 1e-9) and close(b.loc[2027, "revenue"], yre.loc["+1y", "avg"] / 1e9, 1e-9))
    check("基础情景 2028 年收入 = MarketScreener 一致预期", close(b.loc[2028, "revenue"], ms_r[2] / 1e3, 1e-9))
    sbc = S["sbc"]
    adj = [b.loc[y, "ebitda"] + sbc[str(y)] / 1e3 for y in (2026, 2027, 2028)]
    check("基础情景 2026–2028 调整后 EBITDA 与一致预期差 < 0.1%",
          all(abs(a / (e / 1e3) - 1) < 1e-3 for a, e in zip(adj, ms_e)), ", ".join(f"{a:.3f}" for a in adj))
    check("2026 年模型资本开支 = 指引中值（κ 保留 4 位小数，容差 100 万美元）",
          close(b.loc[2026, "capex"], sum(F["call_capex_guide"]["value"]) / 2, 1e-3), f"{b.loc[2026, 'capex']:.4f}")
    mix = F["ppe_mix_2025"]["value"]
    d_ind = (mix["server"] / 5 + mix["land_bldg"] / 20 + mix["infra"] / 6.5 + mix["other"] / 6) / \
        (mix["server"] + mix["land_bldg"] + mix["infra"] + mix["other"])
    check("δ = 20-F PP&E 构成 × 1/年限（独立重算）", close(round(d_ind, 4), S["delta"], 1e-12), f"{d_ind:.4f}")
    check("资本存量起点 = 20-F PP&E 原值", close(dcf.PPE_2025, mix["gross"] / 1e3, 1e-12))

    # 5) 汇总：概率加权、三法综合、打分、反向 DCF、相对估值、目标价
    pw = sum(sc["prob"] * sc["per_share_floored"] for sc in S["scenarios"].values())
    check("概率加权 = Σ 概率 × 每股（下限 0）", close(pw, S["prob_weighted"], 1e-9))
    check("情景概率之和 = 1", close(sum(sc["prob"] for sc in S["scenarios"].values()), 1.0, 1e-12))
    mids = {m: v["mid"] for m, v in S["methods"].items()}
    check("综合中值 = Σ 权重 × 各法中值", close(sum(S["weights"][m] * mids[m] for m in mids), S["blend"]["mid"], 1e-9))
    check("区间 = 各法中值的最小–最大", close(min(mids.values()), S["blend"]["low"], 1e-9)
          and close(max(mids.values()), S["blend"]["high"], 1e-9))
    check("打分 = 规则(综合中值相对现价)",
          S["score"] == int(np.clip(5 + np.floor(S["upside_mid"] / 0.10 + 0.5), 0, 10)), f"score={S['score']}")
    rb = pd.read_csv(OUT / "score_robustness.csv", index_col=0)
    check("稳健性各行分数符合同一规则",
          all(int(r.score) == int(np.clip(5 + np.floor(r.upside / 0.10 + 0.5), 0, 10)) for r in rb.itertuples()))
    rv = S["reverse"]
    base = vm.BASE
    v_w = dcf.value(replace(base, wacc=rv["implied_wacc"]))["per_share"]
    check("反向 DCF：隐含折现率下价值 = 现价", close(v_w, S["price"], 0.01), f"{v_w:.2f}")
    kp = list(base.kappa[:3]) + [rv["implied_lt_kappa"]] * 7
    v_k = dcf.value(replace(base, kappa=kp))["per_share"]
    check("反向 DCF：隐含 κ 下价值 = 现价", close(v_k, S["price"], 0.01), f"{v_k:.2f}")
    rev = list(base.rev[:3])
    for _ in range(7):
        rev.append(rev[-1] * (1 + rv["implied_growth_2029_35"]))
    v_g = dcf.value(replace(base, rev=rev))["per_share"]
    check("反向 DCF：隐含增速下价值 = 现价", close(v_g, S["price"], 0.01), f"{v_g:.2f}")
    comps = pd.read_csv(OUT / "comps.csv").set_index("ticker")
    ok_rel = all(close(dcf.equity_bridge(r["multiple"] * comps.loc["NBIS", "rev_fy2_bn"], base)["per_share"],
                       r["implied_price"], 1e-6) for r in S["relative"])
    check("相对估值：倍数 × FY2027 收入 → 同一股权桥", ok_rel)
    check("目标价现值 = 目标价 /(1 + 股权成本)",
          all(close(S["pt_raw"][k] / (1 + S["ke"]), S["pt_pv"][k], 1e-9) for k in S["pt_raw"]))

    # 6) 一手原文对照
    q = pd.read_csv(OUT / "fin_quarterly.csv").set_index("quarter")
    rel_q2 = norm((INP / "sec/6k_2026-08-12_094568_ex99-1.txt").read_text(errors="ignore"))
    check("Q2 2026 收入 582.3 = 新闻稿", q.loc["2026Q2", "revenue"] == 582.3 and "Revenues | 105.1 | 582.3" in rel_q2)
    check("6/30 现金 8,042.1 = 新闻稿资产负债表", q.loc["2026Q2", "cash"] == 8042.1 and "8,042.1" in rel_q2)
    check("6/30 递延收入合计 = capital.DEFERRED_REV_0630", close(q.loc["2026Q2", "deferred_rev_total"], cap.DEFERRED_REV_0630, 1e-6))
    check("6/30 债务账面值 = capital.DEBT_CARRYING_0630", close(q.loc["2026Q2", "debt_total"], cap.DEBT_CARRYING_0630, 1e-6))
    f20 = norm((INP / "sec/20f_fy2025.txt").read_text(errors="ignore"))
    ta = pd.read_csv(OUT / "table_annual.csv").set_index("period")
    check("FY2025 收入 529.8 = 20-F", ta.loc["FY2025", "revenue"] == 529.8 and "529.8" in f20)
    check("PP&E 原值 6,190.3 = 20-F 附注 7", "Total | 1,083.0 | 6,190.3" in f20)
    ms = norm((INP / "web/cons_marketscreener.txt").read_text(errors="ignore"))
    check("FY2028 收入一致预期 23,022 = MarketScreener 原文", "| 12,341 | 23,022 |" in ms)
    px = pd.read_csv(INP / "yf/hist_NBIS.csv", parse_dates=["date"]).set_index("date")["Close"]
    check("估值用价格 = 2026-09-25 收盘", close(px.loc["2026-09-25"], S["price"], 0.005), f"{px.loc['2026-09-25']:.2f}")
    ust = pd.read_csv(INP / "macro/UST_daily_yield_curve_2026.csv")
    row = ust[ust["Date"] == "09/25/2026"]
    check("无风险利率 = 财政部 2026-09-25 10 年期", len(row) == 1 and close(float(row.iloc[0]["10 Yr"]) / 100, S["rf"], 1e-12))
    xb = json.loads((INP / "sec/companyfacts_CIK0001513845.json").read_text())
    rev_units = xb["facts"]["us-gaap"].get("Revenues", {}).get("units", {}).get("USD", [])
    fy = [u for u in rev_units if u.get("fy") == 2025 and u.get("fp") == "FY" and u.get("form") == "20-F"
          and u.get("end") == "2025-12-31" and u.get("start") == "2025-01-01"]
    check("FY2025 收入：XBRL = 20-F 表格", any(close(u["val"] / 1e6, 529.8, 0.05) for u in fy), f"{len(fy)} 条 XBRL 记录")

    ok = all(c["ok"] for c in checks)
    status = {"script": "src/valuation/nbis/verify_report.py", "ran_at": dt.datetime.now().isoformat(timespec="seconds"),
              "passed": ok, "n_checks": len(checks), "n_failed": sum(not c["ok"] for c in checks), "checks": checks,
              "caveat": "只证明报告与脚本输出、一手原文一致，不证明假设或结论正确。"}
    (OUT / "V_status_verify_nbis_valuation.json").write_text(json.dumps(status, ensure_ascii=False, indent=1))
    print(f"\n{'全部通过' if ok else '有失败项'}：{len(checks)} 项")
    return 0 if ok else 1


def Scenario_from(sp: dict):
    import dcf
    return dcf.Scenario(**sp)


if __name__ == "__main__":
    sys.exit(main())
