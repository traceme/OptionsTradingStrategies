# -*- coding: utf-8 -*-
"""Verify the v5 document edits (Codex-learning round, research/codex_review/PLAN.md).

Read-only. Two groups of checks:
  A. Structure / wording on research/STRATEGY_OPTION_SELLING.md:
     - every §x / §x.y and 附录 X / F.n cross-reference resolves to a heading (refs to other documents are listed, not failed)
     - every "继续上涨" is no longer a condition that permits a call
     - "按原参数重下" is gone; "期权不贵" always carries its window (RV63 / 自身百分位)
     - PLAN acceptance items of OPT-01/02/07/10/11 (definitions present, F.9 row moved, §7.4 clause, 附录 A 性质 column,
       §0.6 evidence grades, line growth vs v4 <= 40, version/appendix E/header)
  B. Number anchors: each new number written into STRATEGY v5 / RESEARCH_FINDINGS is re-read from the upstream CSV and
     compared after the same rounding (no expected values are hard-coded except the literal text being searched).

Exit 0 = all pass, 1 = any failure. Writes research/strategy/V_v5_doc_edits.json.
Run: /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/strategy/verify_v5_doc_edits.py
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "research/STRATEGY_OPTION_SELLING.md"
V4 = ROOT / "research/strategy/drafts/STRATEGY_v4.md"
RF = ROOT / "research/RESEARCH_FINDINGS.md"
OUT = ROOT / "research/strategy/V_v5_doc_edits.json"

results: list[dict] = []


def check(group: str, name: str, ok: bool, detail: str = "") -> None:
    results.append({"group": group, "check": name, "passed": bool(ok), "detail": detail})
    print(f"  [{'OK' if ok else 'FAIL'}] {group} | {name}" + (f" — {detail}" if detail else ""))


def pct(v: float, nd: int = 2) -> str:
    return f"{v * 100:.{nd}f}%"


def pct1(v: float) -> str:
    return f"{v * 100:.1f}%"


def in_text(text: str, s: str) -> bool:
    return s in text


doc = DOC.read_text(encoding="utf-8")
rf = RF.read_text(encoding="utf-8")
lines = doc.split("\n")


# ---------------------------------------------------------------- sections
def headings(text: str) -> list[tuple[int, int, str]]:
    """(line_no, level, id). id like '0', '0.2', '附录 A', 'F.3b'."""
    out = []
    for i, ln in enumerate(text.split("\n")):
        m = re.match(r"^(#{2,3}) (.*)$", ln)
        if not m:
            continue
        lvl, title = len(m.group(1)), m.group(2).strip()
        m2 = re.match(r"^(\d+(?:\.\d+)?)\.? ", title)
        m3 = re.match(r"^附录 ([A-Z])", title)
        m4 = re.match(r"^(F\.\d+b?) ", title)
        if m4:
            out.append((i, lvl, m4.group(1)))
        elif m3:
            out.append((i, lvl, f"附录 {m3.group(1)}"))
        elif m2:
            out.append((i, lvl, m2.group(1)))
    return out


H = headings(doc)
HID = {h[2] for h in H}


def section(sid: str, text: str = doc) -> str:
    hs = headings(text)
    tl = text.split("\n")
    for k, (i, lvl, hid) in enumerate(hs):
        if hid == sid:
            end = len(tl)
            for (j, lvl2, _) in hs[k + 1:]:
                if lvl2 <= lvl:
                    end = j
                    break
            return "\n".join(tl[i:end])
    raise KeyError(sid)


print("== A. 结构与措辞（STRATEGY v5） ==")

# A1 cross references
EXTERNAL_MARKERS = ("执行研究", "E 报告", ".md", "预注册", "RESEARCH_FINDINGS", "PLAN", "报告", "复盘", "B-2 的", "招股书")
bad_refs, ext_refs, n_refs = [], [], 0
for i, ln in enumerate(lines):
    for m in re.finditer(r"§(\d+(?:\.\d+)?)", ln):
        n_refs += 1
        ref = m.group(1)
        pre = ln[max(0, m.start() - 30):m.start()]
        if ref in HID:
            continue
        if any(k in pre for k in EXTERNAL_MARKERS):
            ext_refs.append(f"L{i+1} §{ref}（前文：…{pre[-18:]}）")
            continue
        bad_refs.append(f"L{i+1} §{ref}: …{ln[max(0, m.start()-25):m.end()+10]}…")
    for m in re.finditer(r"附录 ([A-F])(?:\.(\d+b?))?", ln):
        n_refs += 1
        top = f"附录 {m.group(1)}"
        if top not in HID:
            bad_refs.append(f"L{i+1} {m.group(0)}")
        if m.group(2) and f"F.{m.group(2)}" not in HID:
            bad_refs.append(f"L{i+1} {m.group(0)}")
    for m in re.finditer(r"(?<![A-Za-z0-9.])F\.(\d+b?)(?![0-9])", ln):
        n_refs += 1
        if f"F.{m.group(1)}" not in HID:
            bad_refs.append(f"L{i+1} F.{m.group(1)}")
check("A", "交叉引用全部有效（§x.y、附录 X、F.n）", not bad_refs,
      f"{n_refs} 处引用，{len(bad_refs)} 处无效" + (f"：{bad_refs}" if bad_refs else "") +
      f"；指向其他文档、不在本文检查范围的 {len(ext_refs)} 处：{ext_refs}")

# A2 继续上涨
PERMIT = [r"继续上涨[^。；|]{0,20}(可用|才可|时可|允许|可以用)[^。；|]{0,8}call",
          r"(只有|才能|才可)[^。；|]{0,15}继续上涨",
          r"判断为[\"“]?继续上涨"]
occ, bad = [], []
for i, ln in enumerate(lines):
    for m in re.finditer("继续上涨", ln):
        ctx = ln[max(0, m.start() - 40):m.end() + 40]
        occ.append(f"L{i+1}: …{ctx}…")
        for pat in PERMIT:
            if re.search(pat, ln[max(0, m.start() - 40):m.end() + 40]):
                bad.append(f"L{i+1} 命中 {pat}")
check("A", "\"继续上涨\"不再是可用 call 的条件", not bad, f"共 {len(occ)} 处；违规 {len(bad)} 处 {bad}")
for o in occ:
    print("      ·", o)

# A3 按原参数重下
k = doc.count("按原参数重下")
check("A", "全文不再出现\"按原参数重下\"", k == 0, f"命中 {k} 处")

# A4 期权不贵 must carry its window
bad = []
for m in re.finditer("期权不贵", doc):
    sent_start = max(doc.rfind("。", 0, m.start()), doc.rfind("\n", 0, m.start()), doc.rfind("：", 0, m.start()))
    sent = doc[sent_start + 1:m.end()]
    if not ("RV63" in sent or "自身百分位" in sent):
        bad.append(sent)
s12 = section("12")
for m in re.finditer("不贵", s12):
    if s12[max(0, m.start() - 1):m.start()] == "贵":  # "贵不贵"
        continue
    sent_start = max(s12.rfind("。", 0, m.start()), s12.rfind("\n", 0, m.start()), s12.rfind("：", 0, m.start()))
    sent = s12[sent_start + 1:m.end()]
    if not ("RV63" in sent or "自身百分位" in sent):
        bad.append("§12: " + sent)
check("A", "\"期权不贵\"（全文）与 §12 的\"不贵\"都带口径", not bad,
      f"全文\"期权不贵\" {doc.count('期权不贵')} 处；无口径 {len(bad)} 处 {bad}")

# A5 OPT-01
s25 = section("2.5")
check("A", "OPT-01 §2.5 新增恒等式结论句", "S_T < K + p" in s25 and "不存在任何减仓意图能让 call 事前优于 LOC" in s25)
row3 = next(ln for ln in section("0.2").split("\n") if ln.startswith("| 是否保留"))
check("A", "OPT-01 §0.2 第 3 行写有两条理由", "两条理由" in row3 and "(1)" in row3 and "(2)" in row3 and "LOC 恒等式" in row3)
c1 = next(ln for ln in section("6.4").split("\n") if ln.startswith("| ① 来源与意图"))
check("A", "OPT-01 §6.4① 为\"判断会继续上涨时必须用 LOC\"", "判断会继续上涨时必须用 LOC" in c1 and "可用 call" not in c1)
check("A", "OPT-01 §0.4、附录 A、F.1、§13.2 例 3 同步",
      "判断会继续上涨时必须用 LOC" in section("0.4") and "判断继续上涨时须用 LOC" in section("附录 A")
      and "判断继续上涨时，执行方式不得选 call" in section("F.1") and "必须用 LOC（§2.5）" in section("13.2"))
# 独立复核（2026-09-28）：LOC 到期与持有等值，CC − LOC ≡ CC − 持有；"判断会回落"而选 call 就是以收益为目的卖 call，
# 各处须写明它不构成用 call 的理由；§6.3 统一原则须写明有条件腿的 call 属禁止一类、保留是书面例外。
check("A", "独立复核：\"判断会回落\"不构成用 call 的理由（§0.4、§2.5、§6.4①、§8、§13.2、附录 A、F.1），§6.3 统一原则与规则 3 不矛盾",
      "判断会回落也不构成用 call 的理由" in section("0.4") and "与 §2.4 以收益为目的卖 call 的条件完全相同" in s25
      and "判断会回落也不构成选 call 的理由" in c1 and "判断触及 P* 后会回落\"为理由、用 call 代替 LOC" in section("8")
      and "判断会回落也不构成用 call 的理由" in section("13.2") and "判断回落不作为用 call 的理由" in section("附录 A")
      and "\"回落\"或\"无判断\"也不作为选 call 的理由" in section("F.1") and "书面例外" in section("6.3"))

# A6 OPT-02
DEF = "未成交 + 撤单未确认 + 改单未确认（包括部分成交后剩下的部分）"
check("A", "OPT-02 §6.2 与 F.2 都有\"在途\"定义", DEF in section("6.2") and DEF in section("F.2"))
f9 = section("F.9")
unver = [ln for ln in f9.split("\n") if "未核实" in ln]
check("A", "OPT-02 F.9\"未核实\"行不再有 OCC 门槛；新增已核实行",
      all("OCC" not in ln for ln in unver) and "contrary intentions" in f9 and "403" in f9, f"未核实行：{unver}")
check("A", "OPT-02 F.5 改原单、§9.4 断线、F.7 pin 锁定、F.7⑦ 已核实",
      "同一 order ID" in section("F.5") and "券商断线或平台故障" in section("9.4")
      and "K ±2% 以内的合约，其覆盖股" in section("F.7") and "已核实（F.9）" in section("F.7"))

# A7 OPT-03 / OPT-04
check("A", "OPT-03 §11.4 第 7 条改为推断、待合规确认", "按 13F 申报主体名称推断管理人在新加坡，待合规确认" in section("11.4"))
s73, s104 = section("7.3"), section("10.4")
check("A", "OPT-04 §7.3、§10.4 命令改为 data/forward/<D>/ 并先 verify_inputs",
      "data/forward/D/" in s73 and "verify_inputs.py" in s73 and "--out-dir data/forward/D/prices" in s73
      and "--out-root data/forward/D/dolthub" in s73 and "--forward-snapshots" in s73
      and "写死的快照日期" not in s73 and "atm_iv_daily.csv" not in s73
      and "data/forward/<D>/cboe/" in s104 and "freeze_inputs.py --date <D>" in s104 and "verify_inputs.py" in s104
      and "iv_history/atm_iv_daily.csv" not in s104)

# A8 OPT-10
s74 = section("7.4")
check("A", "OPT-10 §7.4 有新条件与恒等式理由", "立即买回版本本身也要跑赢持有" in s74 and "Σ[p − (S_T − K)^+]" in s74)
s71 = section("7.1")
check("A", "OPT-10 §7.1 外部时间证据与提议登记", "OpenTimestamps" in s71 and "mtime" in s71 and "被否决的卖 call 提议" in s71)
check("A", "OPT-10 F.1 字段与 §10.3 指标", "call 路径未采用的条件" in section("F.1") and "call 路径实际可用次数" in section("10.3"))
sa = section("附录 A")
rows = [ln for ln in sa.split("\n") if ln.startswith("| ") and not ln.startswith("| 参数")]
bad = [ln[:30] for ln in rows if len([c for c in ln.strip().strip("|").split("|")]) != 4 or not ln.strip().strip("|").split("|")[3].strip()]
check("A", "OPT-10 附录 A 每一行都有性质", sa.split("\n")[1].startswith("| 参数 | 值 | 章节 | 性质 |") and not bad,
      f"{len(rows)} 行，缺性质 {bad}")
s06 = section("0.6")
facts = [ln for ln in s06.split("\n") if re.match(r"^\d\. ", ln)]
GRADES = ("价格统计", "真实 bid 回测", "预注册检验", "单日快照")
bad = [f[:12] for f in facts if not re.search(r"〔[^〕]*(" + "|".join(GRADES) + r")[^〕]*〕\s*$", f)]
check("A", "OPT-10 §0.6 七个事实都有证据等级", len(facts) == 7 and not bad, f"{len(facts)} 条，缺等级 {bad}")
n_v4, n_v5 = V4.read_text(encoding="utf-8").count("\n"), doc.count("\n")
check("A", "OPT-10 篇幅增加 ≤ 40 行（相对 drafts/STRATEGY_v4.md）", n_v5 - n_v4 <= 40, f"v4 {n_v4} 行 → v5 {n_v5} 行，+{n_v5 - n_v4}")

# A9 OPT-11 / OPT-08 sentences
s61 = section("6.1")
check("A", "OPT-11 §6.1 第 1、5 条；OPT-08 P/E 口径句",
      "反向估值陈述" in s61 and "股本与算术可以核验，情景假设未经验证" in s61 and "分母要剔除非经营损益" in s61
      and (ROOT / "research/strategy/valuation_note_template.md").exists())
check("A", "OPT-11 F.1 引用模板、§0.2 挂模板",
      "valuation_note_template.md" in section("F.1") and "valuation_note_template.md" in section("0.2"))

# A10 version / appendix E / header / §3.5 matrix / appendix C
check("A", "版本 v5、状态仍为草案、证据基础含 research/codex_review/",
      "| 版本 | v5" in doc and "| 状态 | **草案" in doc and "`research/codex_review/`" in doc[:doc.index("\n---\n")])
check("A", "附录 E 有 v5 行（学习 Codex 研究后的修改）",
      any(ln.startswith("| v5 | 2026-09-28 | 学习 Codex 研究后的修改") for ln in section("附录 E").split("\n")))
s35 = section("3.5")
dbl = next((ln for ln in s35.split("\n") if ln.startswith("| 双贵 AND")), "")
check("A", "OPT-09 §3.5 消融矩阵 6 行，双贵 AND 标\"未检验\"",
      len([ln for ln in s35.split("\n") if ln.startswith("| ") and not ln.startswith("| 规则变体")]) == 6 and "**未检验**" in dbl)
check("A", "OPT-09 附录 C delta 定义", "风险中性下到期价内的概率（N(d1) 略高于 N(d2)）" in section("附录 C"))
s124 = section("12.4")
check("A", "OPT-07 §12.4 CBRS 解禁改为约 8.2%", "9.0%" not in s124 and s124.count("约 8.2%") == 3 and "237,564,041" in s124)

# A11 RESEARCH_FINDINGS：本轮新增/修订行里的 § 引用（含 #### 小节）
rf_ids = set()
for ln in rf.split("\n"):
    m = re.match(r"^#{2,4} (\d+(?:\.\d+)*)\.? ", ln)
    if m:
        rf_ids.add(m.group(1))
bad = []
for i, ln in enumerate(rf.split("\n")):
    if "2026-09-28" not in ln and "已修订" not in ln:
        continue
    for m in re.finditer(r"§(\d+(?:\.\d+)*)", ln):
        pre = ln[max(0, m.start() - 30):m.start()]
        if m.group(1) in rf_ids or any(k in pre for k in ("PLAN", ".md", "策略文档", "v5", "预注册")):
            continue
        bad.append(f"L{i+1} §{m.group(1)}")
check("A", "RESEARCH_FINDINGS 本轮修订行的 § 引用有效", not bad, str(bad))

print("\n== B. 数字锚点（文档 ↔ 上游 CSV） ==")
cz = pd.read_csv(ROOT / "research/phaseA/B_breach_reentry_censor.csv")
b1 = pd.read_csv(ROOT / "research/phaseB/B1_censor_km.csv")
sw = pd.read_csv(ROOT / "research/strategy/snapshot_windows_2026-09-25.csv")
ks = pd.read_csv(ROOT / "research/strategy/K_state_snapshot.csv")
ew = pd.read_csv(ROOT / "research/strategy/T_trim_loc_call_year_ew_summary.csv")
cov = pd.read_csv(ROOT / "research/strategy/dolthub_chain_coverage_by_year.csv")
rep = pd.read_csv(ROOT / "research/strategy/codex_intc_replay_replication.csv")
fc = pd.read_csv(ROOT / "research/strategy/dolthub_chain_filecount_compare.csv")
efc = pd.read_csv(ROOT / "research/phaseA/E_fact_checks.csv")


def cell(df, **kw):
    q = df
    for k_, v in kw.items():
        q = q[q[k_] == v]
    assert len(q) == 1, (kw, len(q))
    return q.iloc[0]


def cz10(tk, T=21):
    return cell(cz, ticker=tk, T=T, x=0.10)


MAIN6 = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE"]

# §3.2 含删失列（非重叠）+ 注中的重叠值
s32 = section("3.2")
miss = []
for tk in MAIN6:
    r = cz10(tk)
    row = next(ln for ln in s32.split("\n") if ln.startswith(f"| {tk} | ") and "参考" not in ln)
    cells = [c.strip() for c in row.strip("|").split("|")]
    if cells[3] != pct(r.be_R0_cens_nonoverlap):
        miss.append(f"{tk} {cells[3]} vs {pct(r.be_R0_cens_nonoverlap)}")
for tk in ["NVDA", "MU", "LITE"]:
    if f"{tk} {pct(cz10(tk).be_R0_cens)}" not in s32:
        miss.append(f"注 {tk} 重叠 {pct(cz10(tk).be_R0_cens)}")
check("B", "STRATEGY §3.2 含删失列与注（be_R0_cens_nonoverlap / be_R0_cens）", not miss, str(miss))

# §3.2 B-1 note
miss = []
for tk, want in [("INTC", None), ("MU", None), ("NVDA", None), ("GOOGL", None), ("LITE", None)]:
    v = cell(b1, ticker=tk, x=0.10, target_dte=30).E_tot_R0_bid_cens
    s = f"{tk} −{abs(v) * 100:.2f}%"
    if s not in s32:
        miss.append(s)
check("B", "STRATEGY §3.2 B-1 删失注（B1_censor_km E_tot_R0_bid_cens，x=10%、30 天）", not miss, str(miss))

# §2.3 KM（cc）
s23 = section("2.3")
miss = [tk for tk in MAIN6 if f"{tk} {pct1(cz10(tk).P_re252_km)}（{pct1(cz10(tk).P_re252_cc)}）" not in s23]
check("B", "STRATEGY §2.3 R0 行 KM（complete-case）", not miss, f"不符 {miss}")

# §0.6 fact 5 & §3.3 ratios
ex = ["NVDA", "GOOGL", "TSM", "MU", "LITE"]
rc = [cz10(t).ratio_R0_over_R1_cc for t in ex]
rz = [cz10(t).ratio_R0_over_R1_cens for t in ex]
s_cc = f"{min(rc):.1f}–{max(rc):.1f} 倍（INTC {cz10('INTC').ratio_R0_over_R1_cc:.1f} 倍"
s_cz = f"{min(rz):.1f}–{max(rz):.1f} 倍（INTC {cz10('INTC').ratio_R0_over_R1_cens:.1f} 倍"
check("B", "STRATEGY §0.6 事实 5 两种口径倍数", s_cc in section("0.6") and s_cz in section("0.6"), f"{s_cc}；{s_cz}")
s_cz33 = f"删失口径 {min(rz):.1f}–{max(rz):.1f} 倍、INTC {cz10('INTC').ratio_R0_over_R1_cens:.1f} 倍"
check("B", "STRATEGY §3.3 删失倍数", s_cz33 in section("3.3"), s_cz33)

# share from wait (censored) 70–78
sh = [cz10(t).share_from_wait_cens for t in ["NVDA", "MU", "LITE", "TSM"]]
s_sh = f"删失口径 {min(sh) * 100:.0f}–{max(sh) * 100:.0f}%"
check("B", "STRATEGY §3.1/§8 等回落份额删失口径", doc.count(s_sh) == 2, f"{s_sh} 出现 {doc.count(s_sh)} 次")

# §6.3 year-EW
s63 = section("6.3")
miss = []
for tk in ["NVDA", "MU", "GOOGL"]:
    r = cell(ew, ticker=tk)
    s = f"{tk} {r.year_ew_mean * 100:+.2f}%"
    if s not in s63:
        miss.append(s)
g = cell(ew, ticker="GOOGL")
extra = f"GOOGL 只有 {int(g.n_years_positive)}/{int(g.n_years)} 年为正、剔除 2025 年即为 −{abs(g.leave_one_year_out_min) * 100:.2f}%"
check("B", "STRATEGY §6.3 按年等权", not miss and extra in s63, f"不符 {miss}；{extra}")

# §3.5 coverage
m5 = cov[cov.main5]
def rng(y):
    v = m5[m5.year == y].coverage_raw * 100
    return round(v.min()), round(v.max())
lo, hi = min(rng(y)[0] for y in range(2020, 2024)), max(rng(y)[1] for y in range(2020, 2024))
c24, c25, c26 = rng(2024), rng(2025), rng(2026)
s_cov = f"2020–23 年约 {lo}–{hi}%，2024 年约 {c24[1]}%，2025 年约 {c25[1]}%，2026 年约 {c26[0]}–{c26[1]}%"
check("B", "STRATEGY §3.5 DoltHub 逐年覆盖率（coverage_raw，五只主名）", s_cov in s35, s_cov)

# §12.1
s121 = section("12.1")
miss = []
for _, r in sw.iterrows():
    row = next(ln for ln in s121.split("\n") if ln.startswith(f"| {r.ticker} | "))
    cells = [c.strip() for c in row.strip("|").split("|")]
    has = {True: "是", False: "否"}[bool(r.iv30_window_has_earnings)]
    want = [pct1(r.rv20), f"{r.iv_over_rv20:.2f}", f"{r.iv_over_rv63:.2f}"]
    got = [cells[4], cells[5], cells[3]]
    if want != got or not cells[6].startswith("是" if has == "是" and r.event_var_weight_in_iv30 >= 1 else ("部分" if has == "是" else "否")):
        miss.append(f"{r.ticker} {got}/{cells[6]} vs {want}/{has}")
n_gt1 = int((sw.iv_over_rv20 > 1).sum())
check("B", "STRATEGY §12.1 RV20、IV/RV20、IV/RV63、含财报（snapshot_windows）", not miss, f"不符 {miss}；IV/RV20>1 共 {n_gt1}/10")
check("B", "STRATEGY \"7/10 偏贵\"与 CSV 计数一致", f"{n_gt1}/10 偏贵" in section("12") and f"{n_gt1}/10 偏贵" in s23)
earn = ", ".join(sw[sw.iv30_window_has_earnings].ticker)
check("B", "STRATEGY §12.3 含财报名单", "TSM、INTC、MU、GOOGL" in section("12.3") and earn == "TSM, INTC, MU, GOOGL", earn)

# CBRS 8.2%
tot = float(cell(efc, item="CBRS 总股本（A+B+N）").value)
share = 19.4e6 / tot
check("B", "STRATEGY §12.4 CBRS 解禁 ~19.4M ÷ 237,564,041", f"约 {share * 100:.1f}%" == "约 8.2%" and f"{int(tot):,}" == "237,564,041",
      f"{share * 100:.2f}%（分母取 E_fact_checks.csv）")

# manifest sha in header and summaries
sha = hashlib.sha256((ROOT / "research/manifests/inputs_2026-09-28.json").read_bytes()).hexdigest()
sums = [ROOT / "research/phaseA/PHASE_A_SUMMARY.md", ROOT / "research/phaseB/PHASE_B1_SUMMARY.md", ROOT / "research/phaseB2/PHASE_B2_SUMMARY.md"]
check("B", "各阶段 SUMMARY 页首的清单 sha256 与清单文件一致", all(sha in p.read_text(encoding="utf-8")[:1500] for p in sums), sha[:16])

print("\n== B. 数字锚点（RESEARCH_FINDINGS） ==")
s82 = section("8.2", rf)
miss = []
tick82 = ["TSM", "INTC", "NVDA", "MU", "NBIS", "CRWV", "LITE", "GOOGL", "CBRS", "SOXX"]
for tk in tick82:
    row = next(ln for ln in s82.split("\n") if ln.startswith(f"| {tk} | "))
    cells = [c.strip().strip("*") for c in row.strip("|").split("|")]
    bid = cell(ks, ticker=tk).call10_30d_bid_pct
    if cells[6].strip("*") != pct(bid):
        miss.append(f"{tk} bid {cells[6]} vs {pct(bid)}")
    if tk in set(sw.ticker) and cells[5] != f"{cell(sw, ticker=tk).iv_over_rv20:.2f}":
        miss.append(f"{tk} IV/RV20 {cells[5]}")
    if tk != "CBRS":
        r = cz10(tk)
        r0 = cells[7].split("/")[1].strip().strip("*")
        r1 = cells[8].split("/")[1].strip().strip("*")
        if r0 != pct(r.be_R0_cens_nonoverlap) or r1 != pct(r.be_R1_cens):
            miss.append(f"{tk} 删失 {r0}/{r1} vs {pct(r.be_R0_cens_nonoverlap)}/{pct(r.be_R1_cens)}")
        # coverage verdict vs worst-case: bid >= max(cc, cens) R1 ?
        r1_cc = float(cells[8].split("/")[0].strip().strip("*%")) / 100
        covers_r1_worst = bid >= max(r1_cc, r.be_R1_cens)
        verdict = cells[9]
        if covers_r1_worst and not ("立即买回" in verdict and "覆盖" in verdict):
            miss.append(f"{tk} 判定应覆盖立即买回")
        if not covers_r1_worst and verdict.startswith(("立即买回可覆盖", "**覆盖")):
            miss.append(f"{tk} 判定不应写覆盖")
check("B", "RESEARCH_FINDINGS §8.2 bid、IV/RV20、删失 BE 与覆盖判定", not miss, str(miss))
check("B", "RESEARCH_FINDINGS §8.2 标题日期改为 09-25", "2026-09-25 收盘期权链" in s82 and "2026-09-26 收盘" not in s82)

s422 = section("4.2", rf)
miss = []
def br(tk, T=None, xs=None):
    q = cz[cz.ticker == tk]
    if T:
        q = q[q["T"] == T]
    if xs:
        q = q[q.x.isin(xs)]
    return f"{q.be_over_bs_cens.min():.1f}–{q.be_over_bs_cens.max():.1f}"
for s in [f"NVDA 全部（{br('NVDA')}）", f"TSM 全部（{br('TSM')}）", f"MU 全部（{br('MU')}）", f"LITE 全部（{br('LITE')}）",
          f"NBIS（{br('NBIS')}）", f"GOOGL T=21 x=8–15%（{br('GOOGL', 21, [0.08, 0.10, 0.12, 0.15])}）",
          f"T=42 全部（{br('GOOGL', 42)}）", f"SOXX（{br('SOXX', 21)}）", f"SMH（{br('SMH', 21)}）", f"INTC 全部（{br('INTC')}）",
          f"GOOGL T=21 x=20%（{cell(cz, ticker='GOOGL', T=21, x=0.20).be_over_bs_cens:.2f}）",
          f"删失口径 {cell(cz, ticker='INTC', T=21, x=0.08).be_over_bs_cens:.2f}，不可达"]:
    if s not in s422:
        miss.append(s)
n_reach = cz[(cz.grade_cens == "可达") & ~cz.ticker.isin(["CRWV", "CBRS"])]
check("B", "RESEARCH_FINDINGS §4.2.2 删失口径分级区间", not miss and list(n_reach.ticker) == ["GOOGL"], f"不符 {miss}；删失可达（除 CRWV/CBRS）：{list(n_reach.ticker)}")
miss = [s for s in [f"NVDA {cz10('NVDA').share_from_wait_cens * 100:.1f}%", f"MU {cz10('MU').share_from_wait_cens * 100:.1f}%",
                    f"LITE {cz10('LITE').share_from_wait_cens * 100:.1f}%", f"TSM {cz10('TSM').share_from_wait_cens * 100:.1f}%",
                    f"NVDA {cz10('NVDA').be_R1_over_bs_cens:.2f}", f"MU {cz10('MU').be_R1_over_bs_cens:.2f}",
                    f"TSM {cz10('TSM').be_R1_over_bs_cens:.2f}"] if s not in s422]
check("B", "RESEARCH_FINDINGS §4.2.3 删失份额与 R1 BE/BS", not miss, str(miss))
i42 = cz10("INTC", 42)
s2 = section("2", rf)
check("B", "RESEARCH_FINDINGS §2 INTC T42 7.49%（BS 1.80%，0.36 → 4.16）",
      f"INTC T42 的 BE 为 {pct(i42.be_R0_cens)}（BS {pct(i42.bs_rv_premium_monthly)}，BE/BS {i42.be_over_bs_cc:.2f} → {i42.be_over_bs_cens:.2f}）" in s2)
s7 = section("7", rf)
k21, k42 = cz10("INTC", 21), cz10("INTC", 42)
check("B", "RESEARCH_FINDINGS §7 INTC KM 区间与风险集",
      f"{k21.P_re252_km * 100:.1f}–{k42.P_re252_km * 100:.1f}%" in s7 and f"{int(k21.n_at_risk_252_km)} / {int(k42.n_at_risk_252_km)} 个事件" in s7)
main = rep[rep.main_variant & (rep.price_source == "codex_json") & (rep.chain_source == "ours_full")]
mv = main.iloc[0] if len(main) else None
full = rep[rep.chain_source == "ours_full"]
intc = cell(fc, ticker="INTC")
s10 = section("10", rf)
ok10 = (mv is not None and f"−{abs(mv.relative_dollars):,.0f} 美元" in s10 and f"−{abs(mv.relative_pct_terminal_buyhold):.2f}%" in s10
        and f"{int((full.relative_dollars < 0).sum() / max(1, full.price_source.nunique()))}/24 为负" in s10
        and f"只有 {int(intc.codex_files_from_2025_04_12)} 个 INTC 链文件，而我们有 {int(intc.ours_files_from_2025_04_12)} 个" in s10)
check("B", "RESEARCH_FINDINGS §10 交叉复现（codex_intc_replay_replication / filecount_compare）", ok10,
      f"主变体 {mv.relative_dollars if mv is not None else None}，{mv.relative_pct_terminal_buyhold if mv is not None else None}%")

# ---------------------------------------------------------------- summary
n_fail = sum(not r["passed"] for r in results)
status = {"status": "passed" if n_fail == 0 else "failed", "n_checks": len(results), "failures": n_fail,
          "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
          "doc": str(DOC.relative_to(ROOT)), "doc_sha256": hashlib.sha256(DOC.read_bytes()).hexdigest(),
          "research_findings_sha256": hashlib.sha256(RF.read_bytes()).hexdigest(),
          "inputs_manifest_sha256": sha,
          "caveat": "只核对 v5 编辑写入的措辞与数字和上游 CSV 一致，不证明策略有效；OPT-05 的全文锚点表 verify_doc_numbers.py 尚未建立。",
          "results": results}
OUT.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"\n结果：{len(results)} 项，失败 {n_fail} 项 → {OUT.relative_to(ROOT)}")
sys.exit(1 if n_fail else 0)
