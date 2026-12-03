"""NVDA 估值报告核查：报告 = 脚本输出；估值恒等式成立；关键数字与一手原文一致；文字引文逐字可查。

退出码 0 = 全部通过；1 = 有失败项。结果写入 outputs/V_status_verify_nvda_valuation.json。
只证明报告与脚本、原文一致，不证明假设正确。
用法（项目根目录）：python3 -W ignore src/valuation/nvda/verify_report.py
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
OUT, INP = BASE / "outputs", BASE / "inputs"
REPORT = ROOT / "research/valuation/NVDA_估值分析_2026-09-28.md"
PY = sys.executable
checks: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def main() -> int:
    # 1) 报告 = 模板 + 输出：重新渲染到内存后与磁盘文件逐字比较
    sys.path.insert(0, str(HERE))
    import render_report as rr

    before = REPORT.read_text()
    rr.market(); rr.sec1(); rr.sec2(); rr.sec3(); rr.sec4(); rr.sec5(); rr.sec6_7_9(); rr.extra()
    tpl = rr.TEMPLATE.read_text()
    rendered = re.sub(r"\{\{([^{}]+)\}\}", lambda m: (
        rr.fact(*(m.group(1)[2:].partition("|")[::2])) if m.group(1).startswith("F:") and "|" in m.group(1)
        else rr.fact(m.group(1)[2:], "raw") if m.group(1).startswith("F:")
        else rr.F[m.group(1)[2:]]["source"] if m.group(1).startswith("S:")
        else rr.T[m.group(1)[2:]] if m.group(1).startswith("T:") else rr.V[m.group(1)]), tpl)
    check("报告与脚本渲染结果逐字一致", rendered == before, f"{len(before)} 字符")
    check("报告中没有未替换的占位符", "{{" not in before)

    # 2) 文字事实逐字可查
    r = subprocess.run([PY, "-W", "ignore", str(HERE / "check_web_facts.py")], capture_output=True, text=True)
    check("web_facts 原文片段逐字核对", r.returncode == 0, r.stdout.strip().splitlines()[0] if r.stdout else r.stderr[-200:])

    # 3) 估值恒等式
    S = json.loads((OUT / "valuation_summary.json").read_text())
    import dcf
    import valuation as vm

    for k, sc in S["scenarios"].items():
        eq = sc["ev"] + S["non_operating_net_bn"] - S["scenario_params"][k]["extra_claims"]
        check(f"{k}：股权价值 = EV + 非经营净资产 − 额外扣减", close(eq, sc["equity"], 1e-6))
        check(f"{k}：每股 = 股权价值 / 稀释股数", close(sc["equity"] / S["shares_diluted_bn"], sc["per_share"], 1e-9))
    pw = sum(sc["prob"] * sc["per_share"] for sc in S["scenarios"].values())
    check("概率加权 = Σ 概率 × 每股价值", close(pw, S["prob_weighted"], 1e-9))
    check("情景概率之和 = 1", close(sum(sc["prob"] for sc in S["scenarios"].values()), 1.0, 1e-12))
    mids = {m: v["mid"] for m, v in S["methods"].items()}
    check("综合中值 = Σ 权重 × 各法中值", close(sum(S["weights"][m] * mids[m] for m in mids), S["blend"]["mid"], 1e-9))
    check("区间 = 各法中值的最小–最大", close(min(mids.values()), S["blend"]["low"], 1e-9)
          and close(max(mids.values()), S["blend"]["high"], 1e-9))
    import numpy as np
    check("打分 = 规则(综合中值相对现价)",
          S["score"] == int(np.clip(5 + np.floor(S["upside_mid"] / 0.10 + 0.5), 0, 10)), f"score={S['score']}")
    base = replace(vm.BASE, growth=[S["fy29_growth_solved"]] + vm.BASE.growth[1:])
    check("FY29 反解后 EPS = 一致预期", close(vm.eps_path(base).iloc[1]["eps"], S["fy29_eps_target"], 1e-6))
    v_imp = dcf.value(replace(base, wacc_override=S["reverse"]["implied_wacc"]))["per_share"]
    check("反向 DCF：隐含折现率下价值 = 现价", close(v_imp, S["price"], 0.01), f"{v_imp:.2f}")

    # 4) 与一手原文对照
    q = pd.read_csv(OUT / "fin_quarterly.csv").set_index("label")
    pr = (INP / "sec/q2fy27_pr.txt").read_text()
    check("Q2 FY27 收入（XBRL）= 新闻稿 96,221", q.loc["Q2 FY27", "revenue"] == 96_221e6 and "$96,221" in pr)
    check("Q2 FY27 净利润（XBRL）= 新闻稿 59,688", q.loc["Q2 FY27", "net_income"] == 59_688e6 and "$59,688" in pr)
    fy26 = q.loc[["Q1 FY26", "Q2 FY26", "Q3 FY26", "Q4 FY26"], "revenue"].sum()
    cfo = (INP / "sec/q4fy26_cfo.txt").read_text()
    check("FY2026 收入（四季相加）= CFO 解读全年 215,938", fy26 == 215_938e6 and "215,938" in cfo)
    ng = pd.read_csv(OUT / "fin_nongaap.csv")
    chk = ng[~ng["recast"]].set_index("label")["ocf_company"]
    diff = max(abs(chk[k] - q.loc[k, "ocf"] / 1e6) for k in chk.index)
    check("单季经营现金流：XBRL 派生 vs 新闻稿，差 ≤ 300 万美元", diff <= 3, f"最大差 {diff:.0f} 百万")
    both = q[q["capex_xbrl"].notna() & q["capex_filing"].notna()]
    check("资本开支：XBRL vs 原文现金流量表逐期一致", (both["capex_xbrl"] - both["capex_filing"]).abs().max() == 0,
          f"{len(both)} 期")
    px = pd.read_csv(INP / "yf/hist_NVDA.csv", parse_dates=["date"]).set_index("date")["Close"]
    check("估值用价格 = 2026-09-25 收盘", close(px.loc["2026-09-25"], S["price"], 0.005))
    ust = pd.read_csv(INP / "macro/UST_daily_yield_curve_2026.csv")
    check("无风险利率 = 财政部 2026-09-25 10 年期", close(float(ust.iloc[0]["10 Yr"]) / 100, S["rf"], 1e-12)
          and ust.iloc[0]["Date"] == "09/25/2026")
    comps = pd.read_csv(OUT / "comps.csv").set_index("ticker")
    yfi = json.loads((INP / "yf/NVDA.json").read_text())["info"]
    check("NVDA EV/EBITDA 自算 vs Yahoo 字段（差 < 1%）",
          abs(comps.loc["NVDA", "ev_ebitda_ttm"] / yfi["enterpriseToEbitda"] - 1) < 0.01,
          f"{comps.loc['NVDA', 'ev_ebitda_ttm']:.2f} vs {yfi['enterpriseToEbitda']:.2f}")

    ok = all(c["ok"] for c in checks)
    status = {"script": "src/valuation/nvda/verify_report.py", "ran_at": dt.datetime.now().isoformat(timespec="seconds"),
              "passed": ok, "n_checks": len(checks), "n_failed": sum(not c["ok"] for c in checks), "checks": checks,
              "caveat": "只证明报告与脚本输出、一手原文一致，不证明假设或结论正确。"}
    (OUT / "V_status_verify_nvda_valuation.json").write_text(json.dumps(status, ensure_ascii=False, indent=1))
    print(f"\n{'全部通过' if ok else '有失败项'}：{len(checks)} 项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
