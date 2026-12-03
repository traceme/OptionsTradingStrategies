"""cc14 事实层的测试：输出结构、闸门口径、出处可复核、存档完整、联系邮箱不落盘。

运行（项目根目录；本机没有 pytest，用 unittest）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc14/facts/tests -v
先运行 build_facts.py 生成输出。
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(ROOT))
import build_facts as B  # noqa: E402

OUT = ROOT / "research" / "cc14" / "facts"
T14 = ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL", "MU", "HBM", "INTC", "NBIS", "LITE", "CBRS"]


def claims(text: str) -> list[str]:
    """把一段文字按论断切开：在括号外的句号、分号（中英）与换行处切分；括号内的分号（如失败记录的 URL；状态；时间）不切。"""
    out, buf, depth = [], [], 0
    for ch in text:
        if ch in "（(【[":
            depth += 1
        elif ch in "）)】]" and depth:
            depth -= 1
        if depth == 0 and ch in "。；;\n":
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return [x.strip() for x in out if x.strip()]


def read(name: str) -> pd.DataFrame:
    return pd.read_csv(OUT / name, keep_default_na=False)


def plain(p: Path) -> str:
    """测试自带的规范化（不调用构建代码）：PDF 读 pdftotext 派生的 .txt，HTML 去 script/style/标签，空白合并。"""
    if p.suffix == ".pdf":
        t = p.with_suffix(".txt").read_text(encoding="utf-8", errors="ignore")
    else:
        t = p.read_text(encoding="utf-8", errors="ignore")
        t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)
        t = re.sub(r"<ix:header>.*?</ix:header>", " ", t, flags=re.S | re.I)
        t = html.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ").replace("\u200b", " ")
    return re.sub(r"\s+", " ", t).strip()


def check_segments(tc: unittest.TestCase, df: pd.DataFrame, label: str) -> int:
    """每段引语与其所列出处逐一对齐，且原样出现在该存档文件里。返回核对的段数。"""
    n = 0
    for i, r in df.iterrows():
        if not r.quote:
            continue
        segs = r.quote.split(" ‖ ")
        lists = {c: str(r[c]).split(";") for c in ["quote_kind", "source_url", "archived_file", "archived_sha256", "date_checked"]}
        for c, v in lists.items():
            tc.assertEqual(len(v), len(segs), f"{label} 第 {i + 2} 行 {c} 与引语段数不一致")
        for k, seg in enumerate(segs):
            p = ROOT / lists["archived_file"][k]
            tc.assertTrue(p.exists(), p)
            tc.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), lists["archived_sha256"][k], p)
            tc.assertTrue(lists["source_url"][k].startswith("https://"))
            kind = lists["quote_kind"][k]
            if kind == "text":
                t = plain(p)
                for piece in B.text_pieces(seg):
                    tc.assertIn(piece, t, f"{label} 第 {i + 2} 行第 {k + 1} 段不在 {p.name}：{piece[:80]!r}")
            else:
                tc.assertIn(kind, ("json", "xlsx_row"))
                json.loads(seg) if kind == "json" else None
            tc.assertTrue(B.segment_resolves(seg, kind, p), f"{label} 第 {i + 2} 行第 {k + 1} 段不在 {p.name}")
            n += 1
    return n


class TestSentence(unittest.TestCase):
    """引语截句：缩写不当句末。"""

    def test_abbreviations(self):
        t = "On May 12, 2026, Tempus AI, Inc. (the Company) sold notes to J.P. Morgan in the U.S. at 6:00 a.m. today. Next sentence."
        end = B._sentence_end(t, 0)
        self.assertEqual(t[:end + 1], "On May 12, 2026, Tempus AI, Inc. (the Company) sold notes to J.P. Morgan in the U.S. at 6:00 a.m. today.")

    def test_decimal_not_end(self):
        t = "Price was $ 20.00 per share. Done."
        self.assertEqual(t[:B._sentence_end(t, 0) + 1], "Price was $ 20.00 per share.")


class TestGates(unittest.TestCase):
    def setUp(self):
        self.g = read("gates.csv")

    def test_shape_and_status(self):
        self.assertEqual(len(self.g), 14 * 5)
        self.assertEqual(set(self.g.ticker), set(T14))
        self.assertTrue(set(self.g.status) <= {"pass", "fail", "pending", "not_applicable"})
        for c in ["evidence", "confirm_by", "date_checked"]:
            self.assertIn(c, self.g.columns)

    def test_rules(self):
        s = self.g.set_index(["ticker", "gate"]).status
        self.assertEqual(s[("MXL", "G4")], "fail")
        self.assertEqual(s[("CBRS", "G2")], "pending")
        self.assertEqual(s[("HBM", "G3")], "pending")
        for t in T14:
            self.assertEqual(s[(t, "G5")], "pending")
            self.assertEqual(s[(t, "G1")], "fail" if t == "MXL" else "pending")
            if t != "CBRS":
                self.assertEqual(s[(t, "G2")], "not_applicable")
        # 没有任何名字全部闸门通过
        blk = self.g[self.g.blocks_execution.astype(str) == "True"].ticker.unique()
        self.assertEqual(set(blk), set(T14))

    def test_g5_is_order_time_quote_source(self):
        """G5 = 下单报价取自 IB 界面（§9.0），由交易台逐单确认；法务确认数据源属于 §11.8，不是 G5 的确认人。
        p_floor、B_max 是模型量（§7、§11.2），不来自 09-25 快照报价；快照只用于研究阶段的筛选与选约。"""
        g5 = self.g[self.g.gate == "G5"]
        for _, r in g5.iterrows():
            self.assertIn("IB", r.evidence)
            self.assertIn("交易台", r.confirm_by)
            self.assertNotIn("法务", r.confirm_by)
            self.assertIn("p_floor 与 B_max 不来自任何报价快照", r.evidence)
            self.assertIn("只用于研究阶段的筛选与选约", r.evidence)
            self.assertNotRegex(r.evidence, r"快照只用于计算 ?p_floor")
            self.assertIn("research/cc14/MODEL_SPEC.md:", r.evidence)

    def test_long_format_documented(self):
        """gates.csv 是长表（每只 × 每条闸门一行）；FACTS.md 须如实说明，并注明规格的宽表布局由筛选阶段生成。"""
        self.assertIn("gate", self.g.columns)
        self.assertFalse({"G1", "G2", "G3", "G4", "G5"} & set(self.g.columns))
        self.assertEqual(len(self.g.drop_duplicates(["ticker", "gate"])), len(self.g))
        md = (OUT / "FACTS.md").read_text(encoding="utf-8")
        sec1 = md.split("## 1.")[1].split("## 2.")[0]
        self.assertIn("长表", sec1)
        self.assertIn("每只 × 每条闸门一行", sec1)
        self.assertIn("由筛选阶段", sec1)
        self.assertIn("research/cc14/screen/gates.csv", sec1)

    def test_cbrs_lockup_date_full(self):
        r = self.g[(self.g.ticker == "CBRS") & (self.g.gate == "G2")].iloc[0]
        self.assertIn("2026-05-13 + 180 天 = 2026-11-09", r.evidence)
        self.assertIn("2026-11-10", r.evidence)
        self.assertNotIn("…（", r.evidence)


class TestFailedFetches(unittest.TestCase):
    """每次失败的取回都登记在存档清单的 failed_fetches；输出不得把不存在的存档当出处，也不得写死失败说明。"""

    @classmethod
    def setUpClass(cls):
        cls.man = json.loads((ROOT / "data" / "cc14" / "raw" / "web" / "_manifest.json").read_text(encoding="utf-8"))
        cls.web = ROOT / "data" / "cc14" / "raw" / "web"

    def test_every_missing_error_is_logged(self):
        ff = self.man.get("failed_fetches", [])
        logged = {e["rel"] for e in ff}
        for rel, rec in self.man["files"].items():
            if rec.get("error") and not (self.web / rel).exists():
                self.assertIn(rel, logged, rel)
        for e in ff:
            for k in ("url", "attempted_at_utc", "rel"):
                self.assertTrue(e.get(k), (k, e))
            self.assertTrue(e.get("http_status") or e.get("error"), e)

    def test_no_citation_of_missing_archive(self):
        for name in ["event_risks.csv", "ib_execution.csv"]:
            df = read(name)
            for _, r in df.iterrows():
                for f in [x for x in str(r.archived_file).split(";") if x]:
                    self.assertTrue((ROOT / f).exists(), f"{name}：{r.get('event', r.get('item'))} 引用不存在的存档 {f}")

    def test_failures_reported_from_manifest(self):
        md = (OUT / "FACTS.md").read_text(encoding="utf-8")
        for e in self.man.get("failed_fetches", []):
            if (self.web / e["rel"]).exists():
                continue
            self.assertIn(e["url"], md)
            self.assertIn(e["attempted_at_utc"], md)
            if e.get("http_status"):
                self.assertIn(f"HTTP {e['http_status']}", md)
        er = read("event_risks.csv")
        nv = er[(er.category == "index") & (er.status == "not_verified")]
        self.assertEqual(set(nv.ticker), {"NBIS", "HBM"})
        spx = next((e for e in self.man.get("failed_fetches", []) if e.get("source_id") == "spx_methodology"), None)
        if spx and not (self.web / spx["rel"]).exists():
            for _, r in nv.iterrows():
                self.assertIn(spx["attempted_at_utc"], r.note)
                self.assertIn(spx["url"], r.note)
                self.assertNotIn(spx["rel"], r.archived_file)
        # 没有登记的取回失败不得出现在报告里
        for w in ("OCC 的对应页面", "Nasdaq Trader 的清单页", "OCC penny 清单"):
            self.assertNotIn(w, md)

    def test_every_not_retrieved_is_a_logged_failure(self):
        """凡写"未取回"的论断（按句切分，见 claims()），同一论断里必须出现 failed_fetches 登记过的 URL：
        同一行里另一句引了登记的 URL，不能替这一句作证。"""
        urls = [e["url"] for e in self.man.get("failed_fetches", [])]
        n = 0
        for name, _, cl in self._units():
            for c in cl:
                if "未取回" in c:
                    n += 1
                    self.assertTrue(any(x in c for x in urls), f"{name} 有未登记的'未取回'：{c[:160]!r}")
        if not urls:
            self.assertEqual(n, 0)


    # 取回失败类措辞（中英）；出现即须对应一条登记的失败，或明说"未尝试"
    FETCH_FAIL_WORDS = re.compile(r"未取[到回得]|没有?取[到回得]|未能取[到回得]|取不到|未存档|未获取|未能获取|无法取[得到]|无法获取|"
                                  r"未下载|未能下载|未抓取|抓取失败|取回失败|未找到|未查到|没有?找到|"
                                  r"not (?:obtained|archived|retrieved|fetched|found)|"
                                  r"could not (?:be )?(?:fetch|retriev|obtain|download|found|find)", flags=re.I)
    NOT_ATTEMPTED = re.compile(r"未尝试|not attempted", flags=re.I)
    # "没找到"类措辞：可以是读过的存档原文里没找到某项内容（合法，须引该存档），也可以是没找到某个页面或原文（须有失败登记或写明未尝试）
    SEARCH_MISS = re.compile(r"未找到|未查到|没有?找到|not found|could not (?:be )?(?:found|find)", flags=re.I)
    DOC_WORDS = r"(?:页面|原文|指南|网页|文件|手册|page|guide|document|manual)"
    DOC_MISS = re.compile(DOC_WORDS + r"\s*(?:未找到|未查到|没有?找到|(?:was |were )?not found)|"
                          r"(?:未找到|未查到|没有?找到|not find|not found)\s*\S{0,8}?" + DOC_WORDS, flags=re.I)
    ARCHIVE_REF = re.compile(r"(?:data/cc14/raw/web/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.(?:htm|html|pdf|json|csv|xlsx|txt))")

    def _units(self):
        """(文件名, 整行文本, 论断列表)：FACTS.md 按行，CSV 按行；论断 = 每个单元格再按句切分（claims）。"""
        units = [("FACTS.md", ln, claims(ln)) for ln in (OUT / "FACTS.md").read_text(encoding="utf-8").splitlines()]
        for f in sorted(OUT.glob("*.csv")):
            for r in pd.read_csv(f, keep_default_na=False).itertuples(index=False):
                cells = list(map(str, r))
                units.append((f.name, " ".join(cells), [c for x in cells for c in claims(x)]))
        return units

    def _cites_archive(self, u: str) -> bool:
        web = ROOT / "data" / "cc14" / "raw" / "web"
        return any((web / m.group(1)).is_file() for m in self.ARCHIVE_REF.finditer(u))

    def _claim_ok(self, c: str, row: str, urls: list[str]) -> bool:
        """一个论断里的取回失败类措辞是否有依据：论断本身带登记的失败 URL，或本身写明未尝试；
        只含"没找到"类措辞、说的不是页面或原文本身、且所在行引了一份存在的存档文件时（存档常在另一列），
        视为读过原文后的内容结论。"""
        if not self.FETCH_FAIL_WORDS.search(c):
            return True
        if any(x in c for x in urls) or self.NOT_ATTEMPTED.search(c):
            return True
        only_search = not self.FETCH_FAIL_WORDS.search(self.SEARCH_MISS.sub("", c))
        return only_search and not self.DOC_MISS.search(c) and self._cites_archive(row)

    def _wording_ok(self, u: str, urls: list[str], row: str | None = None) -> bool:
        """一段文字（一行或一格）的每个论断都有依据。"""
        return all(self._claim_ok(c, u if row is None else row, urls) for c in claims(u))

    def test_fetch_failure_wording_is_backed(self):
        """凡说原文"未取到/未取回/未存档/未找到/not obtained/not found"之类的地方（FACTS.md 的一行、CSV 的一行），
        同一行里要么出现 failed_fetches 登记过的 URL，要么明说"未尝试"（本任务没有去取）；
        读过并引用了存档原文、只是原文里没找到某项内容的行（如 FORM 10-Q 行）另按 _wording_ok 放行。"""
        urls = [e["url"] for e in self.man.get("failed_fetches", [])]
        n = 0
        for name, row, cl in self._units():
            for c in cl:
                if self.FETCH_FAIL_WORDS.search(c):
                    n += 1
                    self.assertTrue(self._claim_ok(c, row, urls),
                                    f"{name} 说原文没取到或没找到，但这一句里既没有登记的失败，也没说未尝试：{c[:200]!r}")
        self.assertGreater(n, 0)
        # 正则本身：典型措辞都能识别
        for w in ("未取到手机端指南原文", "未存档", "source not archived", "guide was not obtained", "IB 页面未找到", "未查到 IB 页面",
                  "没找到原文", "page not found"):
            self.assertRegex(w, self.FETCH_FAIL_WORDS)
        # 判定本身：旧的半日交易行（引了交易所存档，但说 IB 页面未找到）不放行；FORM 10-Q 行（原文已存档、没找到的是内容）放行
        form = "FORM export_control 最新 10-Q 只在前瞻陈述中一般性提及出口管制；本任务未找到名字特有的待决事件 data/cc14/raw/web/sec/FORM_10-Q_2026-08-04_form-20260627.htm"
        self.assertTrue(self._wording_ok(form, []))
        half_old = "半日交易期权时段 交易所（IB 页面未找到） Cboe：… data/cc14/raw/web/" + B.SOURCES["cboe_options_hours"]["rel"]
        self.assertFalse(self._wording_ok(half_old, []))
        self.assertFalse(self._wording_ok("本任务未找到名字特有的待决事件", []))   # 没有引存档
        self.assertFalse(self._wording_ok("IBKR Mobile 指南未取到 data/cc14/raw/web/sec/FORM_10-Q_2026-08-04_form-20260627.htm", []))
        # 逐论断：同一行另一句的登记 URL 或"未尝试"不能替没有依据的一句作证
        u0 = "https://example.invalid/a"
        self.assertTrue(self._wording_ok(f"A 原文未取回（{u0}，HTTP 403；2026-09-28）", [u0]))
        self.assertFalse(self._wording_ok(f"A 原文未取回（{u0}，HTTP 403；2026-09-28）；B 指南未取到。", [u0]))
        self.assertFalse(self._wording_ok("C 页面未尝试取回；D 原文未存档", []))
        self.assertTrue(self._wording_ok("C 页面未尝试取回；D 原文未存档（未尝试）", []))
        self.assertEqual(claims("甲（乙；丙）；丁。戊"), ["甲（乙；丙）", "丁", "戊"])

    def test_half_day_row_states_what_was_checked(self):
        """半日交易行：登记表里没有 IB 交易时段/假日页面，清单也无失败记录，只能写"未查 IB 页面、未尝试取回"，不能写"IB 页面未找到"。"""
        ib = read("ib_execution.csv")
        r = ib[ib["item"] == "半日交易期权时段"].iloc[0]
        from sources import SOURCES  # noqa: E402
        hours_src = [k for k, v in SOURCES.items() if re.search(B.IB_HOURS_URL, v["url"], flags=re.I)]
        self.assertNotRegex(r.platform + r.finding, r"未找到|未查到")
        if not hours_src:
            self.assertIn("未查 IB 页面", r.platform)
            self.assertIn("本任务未查找 IB 交易时段或假日页面，未尝试取回（登记表 sources.py 无此来源）", r.finding)
        self.assertTrue(all(k.startswith(("cboe_", "nyse_")) for k in r.source_doc.split(";")), r.source_doc)

    def test_ib_mobile_row_states_what_was_checked(self):
        """IBKR Mobile 行：只查了订单类型页；登记表与清单里都没有手机端指南，故只能写"未查找、未尝试"，不能写"未取到"。"""
        ib = read("ib_execution.csv")
        r = ib[(ib["item"].str.contains("Adaptive")) & (ib.platform == "IBKR Mobile")].iloc[0]
        sys.path.insert(0, str(HERE.parent))
        from sources import SOURCES  # noqa: E402
        mob_src = [k for k, v in SOURCES.items() if "mobile" in v["url"].lower()]
        mob_fail = [e for e in self.man.get("failed_fetches", []) if "mobile" in e["url"].lower()]
        self.assertEqual(r.source_doc, "ib_ordertypes_adaptive")
        self.assertNotRegex(r.finding + r.status, r"未取到|未取回")
        if not mob_src and not mob_fail:
            self.assertIn("未查找 IBKR Mobile 用户指南原文，未尝试取回", r.finding)
            self.assertIn("登记表 sources.py 无此来源", r.finding)

    def test_source_state_branches(self):
        """source_state 按登记表与清单判定措辞：无来源 → 未尝试；有来源且失败 → 引失败记录；有来源未取 → 未尝试；已存档 → 报错。"""
        saved_src, saved_man = dict(B.SOURCES), B.MAN
        try:
            self.assertIn("未尝试取回（登记表 sources.py 无此来源）", B.source_state("X 原文", r"^no-such-scheme://"))
            B.SOURCES["zz_fake"] = {"url": "https://example.invalid/zz-fake-guide", "rel": "zz_fake/none.html"}
            B.MAN = {"files": {}, "failed_fetches": []}
            self.assertIn(B.NO_ATTEMPT, B.source_state("X 原文", r"zz-fake-guide"))
            B.MAN = {"files": {}, "failed_fetches": [{"rel": "zz_fake/none.html", "source_id": "zz_fake", "url": "https://example.invalid/zz-fake-guide",
                                                      "method": "GET", "http_status": 404, "error": "", "attempted_at_utc": "2026-09-28T00:00:00+00:00"}]}
            t = B.source_state("X 原文", r"zz-fake-guide")
            self.assertIn("未取回", t)
            self.assertIn("https://example.invalid/zz-fake-guide", t)
            self.assertIn("HTTP 404", t)
            with self.assertRaises(ValueError):
                B.source_state("订单类型页", r"interactivebrokers\.com/en/trading/orders/adaptive-algo")
        finally:
            B.SOURCES.clear()
            B.SOURCES.update(saved_src)
            B.MAN = saved_man


class TestSummaryFromData(unittest.TestCase):
    """FACTS.md §0 的状态、名字、计数与日期须与 gates.csv、event_risks.csv 一致（报告文字由数据生成，不写死）。"""

    @classmethod
    def setUpClass(cls):
        cls.md = (OUT / "FACTS.md").read_text(encoding="utf-8")
        sec0 = cls.md.split("## 0.")[1].split("## 1.")[0]
        cls.items = {int(m.group(1)): m.group(2) for m in re.finditer(r"^(\d+)\. (.*)$", sec0, flags=re.M)}
        cls.g = read("gates.csv")
        cls.er = read("event_risks.csv")

    def test_gate_counts_and_names(self):
        it = self.items[1]
        blocked = self.g[self.g.blocks_execution.astype(str) == "True"].ticker.nunique()
        self.assertIn(f"{blocked}/{len(T14)} 只", it)
        gates = sorted(self.g.gate.unique())
        for i, gt in enumerate(gates):
            seg = it.split(f"{gt}（", 1)[1]
            if i + 1 < len(gates):
                seg = seg.split(f"；{gates[i + 1]}（", 1)[0]
            else:
                seg = seg.split("。", 1)[0]
            sub = self.g[self.g.gate == gt]
            for st, n in sub.status.value_counts().items():
                self.assertIn(f"{st} {n} 只", seg, (gt, st))
                ts = sub[sub.status == st].ticker.tolist()
                if n * 2 <= len(sub):          # 少数派逐个列名
                    for t in ts:
                        self.assertIn(t, seg, (gt, st, t))
                elif n < len(sub):             # 多数派写"除 …"
                    for t in set(sub.ticker) - set(ts):
                        self.assertIn(t, seg.split(f"{st} {n} 只")[1].split("）")[0], (gt, st, t))
        for _, r in self.g[self.g.status == "fail"].iterrows():
            self.assertIn(f"{r.ticker} {r.gate}——", it)

    def test_no_blanket_g1_pending(self):
        """MXL 的 G1 为 fail：报告不得再说 G1 对全部名字 pending。"""
        g1 = self.g[self.g.gate == "G1"]
        if (g1.status != "pending").any():
            for w in ("对全部名字都是 pending", "G1 对全部名字 pending", "G1（全部名字 pending）"):
                self.assertNotIn(w, self.md)
            inf = [ln for ln in self.md.splitlines() if ln.startswith("- 【推论】G1")]
            self.assertEqual(len(inf), 1)
            for t in g1[g1.status == "fail"].ticker:
                self.assertIn(f"{t} 为 fail", inf[0])
            n_pend = int((g1.status == "pending").sum())
            self.assertIn(f"{n_pend} 只", inf[0])

    def test_event_items_from_csv(self):
        it = self.items[4]
        e = self.er[~self.er.category.isin(["index", "short_interest", "listing"])]
        pend = e[e.status == "pending"]
        self.assertIn(f"待决（status = pending）{len(pend)} 条", it)
        for _, r in pend.iterrows():
            self.assertIn(f"{r.ticker}：", it)
            for d in filter(None, r.key_date.split(";")):
                self.assertIn(d, it, (r.ticker, d))
        asof = pd.Timestamp("2026-09-25")
        ong = e[e.status == "ongoing"]
        fut = ong.key_date.map(lambda k: any(pd.to_datetime(x, errors="coerce") > asof for x in k.split(";") if x))
        self.assertIn(f"之后 {int(fut.sum())} 条", it)
        for _, r in ong[fut].iterrows():
            self.assertIn(r.key_date.split(";")[0], it)
        self.assertIn(f"关键日期的 {int((~fut).sum())} 条", it)
        # 旧的写死日期不得残留为独立事实（只能来自 key_date）
        dates_in_item = set(re.findall(r"20\d\d-\d\d-\d\d", it))
        allowed = {d for k in e.key_date for d in k.split(";") if d} | {"2026-09-25"}
        allowed |= set(re.findall(r"20\d\d-\d\d-\d\d", " ".join(e.event)))
        self.assertTrue(dates_in_item <= allowed, dates_in_item - allowed)

    def test_tick_item_from_csv(self):
        """§0 第 2 条的报告日期、tick 与分界价取自 tick_classes.csv 与登记表，不写死。"""
        it = self.items[2]
        tk = read("tick_classes.csv")
        man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        d = re.search(r"_(\d{8})\.csv$", man["parameters"]["penny_report"]).group(1)
        self.assertIn(f"Cboe {d[:4]}-{d[4:6]}-{d[6:]} 的 Penny Tick Type", it)
        self.assertTrue(tk.list_file.str.endswith(man["parameters"]["penny_report"]).all())
        brk = tk.tick_breakpoint.astype(float).unique()
        self.assertEqual(len(brk), 1)
        b = f"{brk[0]:g}"
        pen = tk.in_penny_program.astype(str) == "True"
        for mask, fmt in ((pen, "{b} 美元以下 {lo}、以上 {hi}"), (~pen, "为 {lo} / {hi}")):
            if not mask.any():
                continue
            pairs = tk[mask][["tick_below_3", "tick_at_or_above_3"]].astype(float).drop_duplicates()
            self.assertEqual(len(pairs), 1)
            lo, hi = pairs.iloc[0]
            self.assertIn(fmt.format(b=b, lo=f"{lo:.2f}", hi=f"{hi:.2f}"), it)
        # 除报告日期与链日期外，本条出现的数只能是计数、tick 或分界价
        nums = set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"\d{4}-\d\d-\d\d|\d\d-\d\d", " ", it)))
        allowed = {f"{v:.2f}" for v in pd.concat([tk.tick_below_3, tk.tick_at_or_above_3]).astype(float)} | {b}
        allowed |= {str(n) for n in (len(tk), int(pen.sum()), int((~pen).sum()), int((tk.chain_check == "一致").sum()))}
        self.assertTrue(nums <= allowed, nums - allowed)

    def test_prior_and_ib_counts(self):
        pe = read("prior_evidence.csv")
        new8 = [t for t in T14 if t not in B.STUDIED10]
        own = pe[pe.ticker.isin(new8) & (pe.scope == "本名")]
        unseen = [t for t in new8 if (own[own.ticker == t].study == "no prior research").all()]
        self.assertIn(f"不在已研究十只之内的 {len(new8)} 只", self.items[3])
        self.assertIn(f"其余 {len(unseen)} 只（{'、'.join(unseen)}）no prior research", self.items[3])
        ib = read("ib_execution.csv")
        att = ib[~ib.status.str.match(r"^(支持|事实)")]
        self.assertIn(f"`ib_execution.csv` {len(ib)} 条", self.items[5])
        self.assertIn(f"的 {len(att)} 条", self.items[5])


class TestTicks(unittest.TestCase):
    def test_ticks(self):
        tk = read("tick_classes.csv")
        self.assertEqual(list(tk.ticker), T14)
        for _, r in tk.iterrows():
            pen = str(r.in_penny_program) == "True"
            # tick 与分界价须与该行 rule_source 引语（Rule 5.4(a) 原文）一致：penny 取第一段、非 penny 取第二段
            seg = r.rule_source.split("：", 1)[1].split(" ‖ ")[0 if pen else 1]
            a = [float(x) for x in re.findall(r"\$(\d+\.\d+)", seg)]
            self.assertEqual((float(r.tick_below_3), float(r.tick_at_or_above_3), float(r.tick_breakpoint)), (a[0], a[2], a[1]))
            self.assertEqual((float(r.tick_below_3), float(r.tick_at_or_above_3)), (0.01, 0.05) if pen else (0.05, 0.10))
            self.assertIn(r.chain_check, ("一致", "无链数据"))
        src = ROOT / tk.list_file.iloc[0]
        self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), tk.list_sha256.iloc[0])
        # 清单原文复核
        d = pd.read_csv(src).set_index("OSI Root")
        for _, r in tk.iterrows():
            self.assertEqual(r.ticker in d.index, str(r.in_penny_program) == "True")


class TestTickMethod(unittest.TestCase):
    """§2 的核对方法句：每类的"整数倍"用本类 tick；非 penny tick 只作 penny 类的区分依据。链核对结果独立复算。"""

    @classmethod
    def setUpClass(cls):
        cls.tk = read("tick_classes.csv")
        cls.md = (OUT / "FACTS.md").read_text(encoding="utf-8")

    def ticks(self, pen: bool) -> tuple[str, str]:
        sub = self.tk[(self.tk.in_penny_program.astype(str) == "True") == pen]
        pairs = sub[["tick_below_3", "tick_at_or_above_3"]].astype(float).drop_duplicates()
        self.assertEqual(len(pairs), 1)
        return tuple(f"{v:.2f}" for v in pairs.iloc[0])

    def test_method_sentence_uses_own_tick(self):
        ln = next(x for x in self.md.splitlines() if x.startswith("- 【事实】核对方法："))
        b = f"{self.tk.tick_breakpoint.astype(float).iloc[0]:g}"
        (pl, ph), (nl, nh) = self.ticks(True), self.ticks(False)
        self.assertIn(f"penny 类 {b} 美元以下全部是 {pl} 的倍数、以上全部是 {ph} 的倍数", ln)
        self.assertIn(f"非 penny 类 {b} 美元以下全部是 {nl} 的倍数、以上全部是 {nh} 的倍数", ln)
        self.assertIn(f"penny 类 {b} 美元以下还应出现不是 {nl}", ln)
        self.assertNotIn(f"penny 类在 {b} 美元以下应出现非 {nl} 整数倍", ln)

    def test_chain_check_recomputed(self):
        def off(s, inc):
            return float((np.abs(np.round(s / inc) - s / inc) > 1e-6).mean()) if len(s) else np.nan
        non = self.ticks(False)
        n = 0
        for _, r in self.tk.iterrows():
            if not r.chain_file:
                self.assertEqual(r.chain_check, "无链数据")
                continue
            c = pd.read_parquet(ROOT / r.chain_file)
            if "option_type" in c:
                c = c[c["option_type"].astype(str).str.lower().str.startswith("c")]
            q = pd.concat([c["bid"], c["ask"]]).astype(float)
            q = q[q > 0]
            b = float(r.tick_breakpoint)
            ql, qh = q[q < b], q[q >= b]
            ok = (len(ql) == 0 or off(ql, float(r.tick_below_3)) == 0) and (len(qh) == 0 or off(qh, float(r.tick_at_or_above_3)) == 0)
            if str(r.in_penny_program) == "True":
                ok = ok and (len(ql) == 0 or off(ql, float(non[0])) > 0)
            self.assertEqual(r.chain_check, "一致" if ok else "不一致", r.ticker)
            n += 1
        self.assertGreater(n, 0)


class TestRule54d(unittest.TestCase):
    """Rule 5.4(d)：新增途径的条数由原文数出；(d)(3)、(d)(4) 的门槛、价格上限、加入时点与停留期各取自自己的条款。"""
    ZH = {1: "一", 2: "两", 3: "三", 4: "四", 5: "五"}

    @classmethod
    def setUpClass(cls):
        t = plain(ROOT / "data" / "cc14" / "raw" / "web" / "cboe" / "C1_Exchange_Rule_Book.pdf")
        cls.d = re.search(r"\(d\) Requirements for Penny Interval Program\.(.*?)\(6\) Delisted or Ineligible Option Classes\.", t).group(1)
        cls.d3 = re.search(r"\(3\) Newly listed Option Classes\.(.*?)\(4\) Classes with Significant Growth", cls.d).group(1)
        cls.d4 = re.search(r"\(4\) Classes with Significant Growth in Activity\.(.*?)\(5\) Corporate Actions\.", t).group(1)
        cls.ln = next(x for x in (OUT / "FACTS.md").read_text(encoding="utf-8").splitlines() if x.startswith("- 【推论】Rule 5.4(d)"))
        # 测试自己数新增条款：按 "(n) 标题." 与 "(A) 标题." 切分 (d)，写有 "will be added … on the first trading day" 的子条款即一条途径
        pieces = re.split(r"(?=\((?:\d|[A-Z])\) [A-Z][A-Za-z ]+\. )", cls.d)
        cls.adds = [x[:40] for x in pieces if re.search(r"will be added (?:to the Penny Program )?on the first trading day", x)]

    def test_addition_clause_count(self):
        r = B.rule_54d()
        self.assertEqual(len(self.adds), r["n_add_paths"], self.adds)
        self.assertEqual(r["add_paths"], ["(d)(2)(A)", "(d)(3)", "(d)(4)"])
        self.assertIn(f"新增 penny 类有{self.ZH[len(self.adds)]}条途径", self.ln)
        for k in r["add_paths"]:
            self.assertIn(k, self.ln)
        for n, z in self.ZH.items():
            if n != len(self.adds):
                self.assertNotIn(f"{z}条途径", self.ln)

    def test_parser_reads_d3_own_terms(self):
        r = B.rule_54d()
        self.assertEqual(r["newly_rank"], int(re.search(r"among the (\d+) most actively traded", self.d3).group(1)))
        self.assertEqual(r["newly_px_cap"], float(re.search(r"underlying security is priced below \$(\d+)", self.d3).group(1)))
        self.assertEqual(re.search(r"in its (\w+) full calendar month of trading", self.d3).group(1), "first")
        self.assertEqual(r["newly_window_month"], "一")
        self.assertIn("added on the first trading day of the month after it qualifies", self.d3)
        self.assertEqual({"one": 1}[re.search(r"remain in the Penny Program for (\w+) full calendar year", self.d3).group(1)], r["newly_stay_years"])
        self.assertIn(f"期权上市后第一个完整日历月的成交量排名进入前 {r['newly_rank']} 且标的价格低于 {r['newly_px_cap']:g} 美元", self.ln)
        self.assertIn("加入日为符合条件的下一个月首个交易日", self.ln)
        self.assertIn(f"留满 {r['newly_stay_years']} 个完整日历年", self.ln)

    def test_parser_reads_d4_own_terms(self):
        r = B.rule_54d()
        self.assertEqual(r["growth_rank"], int(re.search(r"among the (\d+) most actively traded", self.d4).group(1)))
        self.assertEqual(r["growth_px_cap"], float(re.search(r"underlying security is priced below \$(\d+)", self.d4).group(1)))
        self.assertEqual(r["growth_lookback_months"], {"six": 6}[re.search(r"in the past (\w+) full calendar months", self.d4).group(1)])
        self.assertEqual(re.search(r"added on the first trading day of the (\w+) full month after it qualifies", self.d4).group(1), "second")
        self.assertEqual(r["growth_added_full_month"], "二")

    def test_report_sentence(self):
        r = B.rule_54d()
        self.assertIn(f"过去 {r['growth_lookback_months']} 个完整日历月的成交量排名进入前 {r['growth_rank']} 且标的价格低于 {r['growth_px_cap']:g} 美元", self.ln)
        self.assertIn("符合条件后第二个完整月的首个交易日", self.ln)
        self.assertIn("留到当年年底", self.ln)
        self.assertNotIn("随时", self.ln)
        self.assertIn(f"低于 {r['px_cap']:g} 美元且成交量排名进入前 {r['add_rank']}，{r['add_month']}首个交易日加入", self.ln)

    def test_names_by_price_window_and_listing(self):
        """不在清单、ASOF 收盘不低于上限的名字：(d)(4) 窗口起点（或上市日）以来的最低收盘由测试自己从价格表算出；
        曾低于上限的不能写成"一直不低于上限"；近一年 IPO 的名字须写明 (d)(3) 的观察月未核查。"""
        r = B.rule_54d()
        cap = r["px_cap"]
        tk = read("tick_classes.csv")
        non = tk[tk.in_penny_program.astype(str) != "True"].ticker.tolist()
        pr = pd.read_csv(ROOT / "data" / "cc14" / "prices_daily.csv", parse_dates=["date"])
        meta = pd.read_csv(ROOT / "data" / "cc14" / "ticker_meta.csv", parse_dates=["first_valid_date"]).set_index("ticker")
        asof = B.C.ASOF
        pr = pr[pr.date <= asof]
        win0 = (asof.to_period("M") - r["growth_lookback_months"]).start_time
        asof_s = asof.strftime("%m-%d")
        n_hi = 0
        for t in non:
            s = pr[pr.ticker == t].set_index("date").close_raw
            fv = meta.loc[t, "first_valid_date"]
            if s.iloc[-1] >= cap:
                n_hi += 1
                lo = s[s.index >= max(win0, fv)].min()
                self.assertIn(f"最低收盘 {lo:.2f} 美元", self.ln, t)
                if lo < cap:
                    self.assertIn(f"{t} {asof_s} 收盘 {s.iloc[-1]:.2f} 美元不低于上限", self.ln)
                    self.assertIn(f"不能只凭 {asof_s} 的价格排除", self.ln)
            if fv >= asof - pd.DateOffset(years=r["newly_stay_years"]) and "IPO" in meta.loc[t, "note"]:
                self.assertIn(f"{t} 于 {fv.date()} 上市，(d)(3) 看的是其期权上市后第一个完整日历月，该月是哪个月、当月排名与当时股价本任务未核查", self.ln)
        self.assertGreater(n_hi, 0)

    def test_names_below_cap_not_listed(self):
        """不在清单、ASOF 收盘低于上限的名字（AXTI、FORM、ENTG、MXL、HBM）：
        最近一次年度复核排名窗口起点（原文 (d)(2) 引言，测试自己解析）以来最高收盘由测试从价格表算出；
        一直低于上限的，不得再写"复核时股价不低于上限"；须写 (d)(4) 已符合条件但尚未到加入日的可能。"""
        r = B.rule_54d()
        cap = r["px_cap"]
        rv = re.search(r"Annual Review\. Commencing in December \d{4} and each December thereafter, OCC will rank .*? "
                       r"for the \w+ full calendar months from (\w+) (\d+) through", self.d)
        mon = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                           "September", "October", "November", "December"], 1)}
        asof = B.C.ASOF
        p0 = min(pd.Timestamp(asof.year - 1, mon[rv.group(1)], int(rv.group(2))),
                 (asof.to_period("M") - r["growth_lookback_months"]).start_time)
        tk = read("tick_classes.csv")
        non = tk[tk.in_penny_program.astype(str) != "True"].ticker.tolist()
        pr = pd.read_csv(ROOT / "data" / "cc14" / "prices_daily.csv", parse_dates=["date"])
        pr = pr[pr.date <= asof]
        below = [t for t in non if pr[pr.ticker == t].close_raw.iloc[-1] < cap]
        self.assertEqual(sorted(below), sorted(["AXTI", "FORM", "ENTG", "MXL", "HBM"]))
        k = {"first": 1, "second": 2, "third": 3}[re.search(r"added on the first trading day of the (\w+) full month after it qualifies", self.d4).group(1)]
        q0 = asof.to_period("M") - k + 1
        self.assertIn("也可能已按 (d)(4) 符合条件、但还没到加入日", self.ln)
        self.assertIn(f"{q0.year} 年 {q0.month} 月及以后才符合条件的名字最早 {(q0 + k).year} 年 {(q0 + k).month} 月才加入", self.ln)
        n_out = 0
        for t in below:
            s = pr[pr.ticker == t].set_index("date").close_raw
            hi = s[s.index >= p0].max()
            with self.subTest(ticker=t):
                self.assertIn(f"{t} ", self.ln)
                self.assertIn(f"最高收盘 {hi:.2f} 美元", self.ln)
                n_out += hi < cap
        if n_out == len(below):
            self.assertNotIn("复核时股价不低于上限", self.ln)
            self.assertIn("价格不是原因", self.ln)
        self.assertNotIn("可能是成交量未达标，也可能复核时股价不低于上限。", self.ln)


class TestPrior(unittest.TestCase):
    def test_own_outputs_not_counted_as_prior(self):
        """"已有研究"检索不含 cc14 自己的输出（research/cc14/ 与 research/STRATEGY_CC14.md）。"""
        fs = B.research_files()
        self.assertFalse(any("cc14" in p.name.lower() or "cc14" in p.parts for p in fs))
        self.assertIn(ROOT / "research" / "RESEARCH_FINDINGS.md", fs)

    def test_citations_resolve(self):
        pe = read("prior_evidence.csv")
        self.assertEqual(set(pe.ticker), set(T14))
        for _, r in pe[pe.study != "no prior research"].iterrows():
            lines = (ROOT / r.source_file).read_text(encoding="utf-8").splitlines()
            ln = re.sub(r"\s+", " ", lines[int(r.line) - 1]).strip()
            self.assertTrue(ln.startswith(r.quote.replace(" …", "")[:60]), f"{r.locator} 引语与原文不符")

    def test_required_conclusions(self):
        pe = read("prior_evidence.csv")
        for t in T14:
            sub = pe[pe.ticker == t]
            self.assertTrue(sub.locator.str.contains("STRATEGY_OPTION_SELLING.md:").any())
            self.assertTrue(sub.conclusion.str.contains("默认不卖").any(), t)
            self.assertTrue(sub.conclusion.str.contains("6/6").any(), t)
        intc = pe[pe.ticker == "INTC"].conclusion
        self.assertTrue(intc.str.contains("0/4").any())
        self.assertTrue(intc.str.contains("一律用股票订单").any())
        for t in ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MXL"]:
            self.assertTrue((pe[pe.ticker == t].study == "no prior research").any(), t)


class TestEvents(unittest.TestCase):
    def test_sources_archived(self):
        er = read("event_risks.csv")
        self.assertEqual(set(er.ticker), set(T14))
        for _, r in er.iterrows():
            self.assertTrue(r.source_url.startswith("https://"), r.event)
            p = ROOT / r.archived_file
            if r.status == "not_verified":
                continue
            self.assertTrue(len(r.quote) > 10, r.event)
            self.assertTrue(r.date_checked)
        self.assertGreater(check_segments(self, er, "event_risks.csv"), len(er))
        for t in T14:
            sub = er[er.ticker == t]
            self.assertTrue((sub.category == "short_interest").any(), t)
            self.assertTrue((sub.category != "short_interest").any(), t)
        # INTC 增发锁定期：key_date 为规则两端中较早者（(1) 招股补充书日期 + 90 天；(2) 该季财报公布日）
        lk = er[(er.ticker == "INTC") & (er.category == "lockup")].iloc[0]
        ps = re.search(r"The date of this prospectus supplement is (\w+ \d{1,2}, \d{4})", lk.quote).group(1)
        d90 = pd.Timestamp(ps) + pd.Timedelta(days=90)
        e = pd.read_csv(ROOT / "data" / "cc14" / "earnings_dates.csv", parse_dates=["date"])
        nxt = e[(e.ticker == "INTC") & (e.date > pd.Timestamp("2026-09-26"))].date.min()
        self.assertEqual(lk.key_date, str(min(d90, nxt).date()))
        need = {("AXTI", "export_control"), ("MXL", "litigation"), ("INTC", "government_stake"), ("CBRS", "lockup")}
        have = set(zip(er.ticker, er.category))
        self.assertTrue(need <= have, need - have)


class TestPriorWording(unittest.TestCase):
    def test_sigma_ratio_column_not_misread(self):
        """'财报日中位 / 普通日 σ' 是中位 |反应| ÷ 普通日日 σ，不是'财报日 σ 为普通日的倍数'。"""
        pe = read("prior_evidence.csv")
        self.assertFalse(pe.conclusion.str.contains("财报日 σ 为普通日").any())
        r = pe[pe.quote.str.contains("| INTC | 35 | 8.1% | 19.0% |", regex=False)].iloc[0]
        self.assertIn("中位 |反应| ÷ 普通日日收益 σ", r.conclusion)


class TestIB(unittest.TestCase):
    def test_loo_cutoff_by_listing(self):
        """IB 页面的 LOO 截止时间只写 Nasdaq：按上市地分行，NYSE 上市名字（BE、HBM）标未核实，不套用 Nasdaq 时间。"""
        ib = read("ib_execution.csv")
        loo = ib[ib["item"].str.contains("LOO")]
        self.assertFalse((loo.platform == "全部").any())
        ex = {t: json.loads((ROOT / "data" / "cc14" / "raw" / "web" / "sec" / f"{t}_submissions.json").read_text())["exchanges"] for t in T14}
        nys = [t for t in T14 if ex[t] == ["NYSE"]]
        nas = [t for t in T14 if ex[t] == ["Nasdaq"]]
        self.assertEqual(sorted(nys + nas), sorted(T14))
        rn = loo[loo.platform.str.startswith("Nasdaq 上市")].iloc[0]
        ry = loo[loo.platform.str.startswith("NYSE 上市")].iloc[0]
        self.assertEqual(rn.platform, "Nasdaq 上市：" + "、".join(nas))
        self.assertEqual(ry.platform, "NYSE 上市：" + "、".join(nys))
        self.assertIn("未核实", ry.status)
        self.assertNotIn("未取回", ry.finding)       # 本任务没有尝试取 NYSE 规则原文，不能说"未取回"
        self.assertIn("09:28", rn.quote)

    def test_items(self):
        ib = read("ib_execution.csv")
        items = " ".join(ib["item"])
        for k in ["Adaptive", "DAY 限价单", "LOO", "指派", "半日交易"]:
            self.assertIn(k, items)
        self.assertTrue((ib.quote.str.len() > 10).all())
        self.assertGreaterEqual(check_segments(self, ib, "ib_execution.csv"), len(ib))
        # 多源行：半日交易行须同时引 Cboe 与 NYSE 页面
        half = ib[ib["item"].str.contains("半日交易")].iloc[0]
        self.assertIn("cboe/hours_us_options.html", half.archived_file)
        self.assertIn("nyse/hours-calendars.html", half.archived_file)
        # Client Portal 的 Adaptive：两处 IB 页面矛盾，不能记为"不支持"；须同时引订单类型页与指南页
        cp = ib[(ib["item"].str.contains("Adaptive")) & (ib.platform == "Client Portal")]
        self.assertEqual(len(cp), 1)
        self.assertNotIn("不支持", cp.status.iloc[0])
        self.assertIn("矛盾", cp.status.iloc[0])
        self.assertIn("Available in : Client Portal", cp.quote.iloc[0])
        self.assertIn("ib/ibkrguides_ibkrdesktop_algorithmic-trading.htm", cp.archived_file.iloc[0])
        self.assertIn("ib/orders_adaptive-algo.html", cp.archived_file.iloc[0])
        # 该指南页只标注 Client Portal，不得再被当作 Desktop 的证据
        dsk = ib[(ib["item"].str.contains("Adaptive")) & (ib.platform == "IBKR Desktop")]
        self.assertFalse(dsk.quote.str.contains("Available in : Client Portal").any())
        md = (OUT / "FACTS.md").read_text(encoding="utf-8")
        self.assertNotIn("Client Portal 不可用", md)
        self.assertNotIn("没有 Adaptive，§11.7 的手动改价规程是唯一选择", md)


# `文件:行号` 引用：`a.md:12`，其后可跟续引 `、:13` 或 `` `:13` ``（沿用同一文件）
REF = re.compile(r"(?P<f>[A-Za-z0-9_./-]+\.(?:md|csv|json|py)):(?P<n>\d+)|(?:(?<=、)|(?<=`)):(?P<c>\d+)")


def line_refs(text: str) -> list[tuple[str, int]]:
    out = []
    for ln in text.splitlines():
        cur = None
        for m in REF.finditer(ln):
            if m.group("f"):
                cur = m.group("f")
                out.append((cur, int(m.group("n"))))
            elif cur:
                out.append((cur, int(m.group("c"))))
    return out


class TestLineCitations(unittest.TestCase):
    """FACTS.md 与各 CSV 里每个 `文件:行号` 都须在运行清单登记锚点，且锚点原样出现在该文件该行。"""

    @classmethod
    def setUpClass(cls):
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        cls.reg: dict[tuple[str, int], list[str]] = {}
        for d in m["line_citations"]:
            cls.reg.setdefault((d["file"], d["line"]), []).append(d["anchor"])

    def _line(self, f: str, n: int) -> str:
        lines = (ROOT / f).read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(n, len(lines), f"{f}:{n} 超出文件行数")
        return lines[n - 1]

    def test_every_ref_resolves(self):
        texts = {"FACTS.md": (OUT / "FACTS.md").read_text(encoding="utf-8")}
        for name in ["gates.csv", "prior_evidence.csv", "event_risks.csv", "ib_execution.csv", "tick_classes.csv"]:
            texts[name] = (OUT / name).read_text(encoding="utf-8")
        n = 0
        for name, t in texts.items():
            for f, k in line_refs(t):
                self.assertIn((f, k), self.reg, f"{name} 引用 {f}:{k} 未登记锚点")
                for a in self.reg[(f, k)]:
                    self.assertIn(a, self._line(f, k), f"{name} 引用 {f}:{k}：锚点 {a[:40]!r} 不在该行")
                n += 1
        self.assertGreater(n, 20)

    def test_parser(self):
        self.assertEqual(line_refs("x（`a/b.md:850`）、y（`:851`）、13:00，c.csv:5、:6"),
                         [("a/b.md", 850), ("a/b.md", 851), ("c.csv", 5), ("c.csv", 6)])

    def test_legal_bullet_points_at_each_source(self):
        md = (OUT / "FACTS.md").read_text(encoding="utf-8")
        ln = next(x for x in md.splitlines() if x.startswith("- 【事实】数据源法务确认"))
        refs = [k for f, k in line_refs(ln) if f == "research/STRATEGY_OPTION_SELLING.md"]
        self.assertEqual(len(refs), 3)
        for k, kw in zip(refs, ["**Cboe**", "**DoltHub**", "**yfinance**"]):
            self.assertIn(kw, self._line("research/STRATEGY_OPTION_SELLING.md", k))
        self.assertIn("许可有效性无法核实", self._line("research/STRATEGY_OPTION_SELLING.md", refs[1]))
        self.assertIn("限个人使用", self._line("research/STRATEGY_OPTION_SELLING.md", refs[2]))

    def test_cbrs_g2_13f_point(self):
        g = read("gates.csv")
        ev = g[(g.ticker == "CBRS") & (g.gate == "G2")].evidence.iloc[0]
        f = "research/cc_overvalued/FACTS.md"
        refs = [k for ff, k in line_refs(ev) if ff == f]
        self.assertEqual(len(refs), 3)
        self.assertIn("13F 只显示 06-30 持有", self._line(f, refs[0]))
        self.assertIn("13F 前后对比也分不出股份来源", self._line(f, refs[1]))
        self.assertIn("若这些股份是 IPO 配售或二级市场买入", self._line(f, refs[2]))


class TestManifest(unittest.TestCase):
    def test_common_inputs_recorded(self):
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        for f in ["data/cc14/prices_daily.csv", "data/cc14/trading_calendar.csv", "data/cc14/ticker_meta.csv",
                  "data/himension_13f_2026Q2_full.csv", "research/cc_overvalued/facts_cbrs_lockup_check.csv"]:
            self.assertIn(f, m["inputs_sha256"])
            self.assertRegex(m["inputs_sha256"][f], r"^[0-9a-f]{64}$")
        for f, h in m["outputs_sha256"].items():
            self.assertEqual(hashlib.sha256((OUT / f).read_bytes()).hexdigest(), h, f)


class TestNoEmail(unittest.TestCase):
    def test_contact_not_written(self):
        sys.path.insert(0, str(ROOT / "src" / "cc_overvalued" / "options"))
        import sec_client  # noqa: E402
        email = sec_client._contact()
        roots = [OUT, ROOT / "data" / "cc14" / "raw" / "web", ROOT / "src" / "cc14" / "facts"]
        for base in roots:
            for p in base.rglob("*"):
                if p.is_file() and p.suffix in (".csv", ".md", ".json", ".py", ".txt"):
                    self.assertNotIn(email, p.read_text(encoding="utf-8", errors="ignore"), str(p))


if __name__ == "__main__":
    unittest.main()
