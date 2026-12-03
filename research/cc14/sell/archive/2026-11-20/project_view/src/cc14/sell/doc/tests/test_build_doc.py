"""cc14-sell 最终文档生成与核对的单元测试（可直接作为脚本运行）。

覆盖：
- 生成脚本与核对脚本的格式键、筛选条件、聚合、运算各自实现，结果须逐字一致；
- 允许清单：章节号、表号、标签、日期、价格表冲击标签不算未登记数字，其余阿拉伯数字算；
- 取不到值（行数不为 1、值为空、原文找不到）时生成脚本报错退出，不静默补值；
- 端到端：生成到临时目录后核对通过；改一个数字、塞一个未登记数字、留一个占位符、写一个不存在的路径、同一行里两个数字互换、
  写破折号、去掉文首标注、写“值不值得”的讨论、删掉一只名字的行，核对都须失败；
- 逐价停止价、逐腿下单顺序、单名压力、闸门、V5 每日停止价、重跑门槛与价格表格点取自 plan 输出，与核对脚本的独立重算逐行一致；
  plan 输出被改动（文档随之重生成、来源复核仍过）时，核对脚本的独立重算须失败；
- §0.1、§0.4、§4 卡片、§5.4 规模与压力、§5.5 执行前闸门写有规定的内容（D11 待用户决定、远档降低压力、逐名 G1–G5、重跑门槛、V5 每日停止价、--reprice 命令）；
- 目标价与一致预期变化一律用 --reprice 加 --pt、--ntm、--gcons 按当日输入重算停止价（不以 10-02 门槛取舍），算例取自 reprice_examples.csv；
  停止价随 V4 或 V5 移动的名字，其腿不写成免跑 --reprice；PLAN.md 不再把 iv_gap_to_floor_vp 写成成交所需的 IV 上升，本文 §7 也不再注记；
- 项目中的 research/CC14_SELL_PLAN.md 与现场重新生成的结果逐字相同（没有手改）；
- 核对脚本不 import 生成脚本（独立实现）。

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/doc/tests/test_build_doc.py
作为脚本运行时另写 src/cc14/sell/doc/tests/test_run_manifest.json（测试结果、时间、输入 sha256）。
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # src/cc14/sell/doc
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))      # src/cc14/sell

import build_doc as B            # noqa: E402
import verify_sell_doc as V      # noqa: E402

# 2026-10-02 那一期的具体读数（INTC C180 的数字、FORM 的流动性、ENTG 推迟开仓、AXTI 的 V5 滚动表等）只在该期核对；其余各期核对规则
WEEK_1002 = B.ASOF_D == "2026-10-02"


def card_of(sec4: str, t: str) -> str:
    """§4 中名字 t 的卡片：有推荐合约的名字按 sell_names 排序在前，推迟开仓的名字在其后。"""
    names = B.sell_names() + [x for x in B.defer_names() if x not in B.sell_names()]
    i = names.index(t) + 1
    return sec4.split(f"### 4.{i} {t}", 1)[1].split("### 4.", 1)[0]


SAMPLE = [0.0, -0.0, -0.0000001, 0.004999, -0.004999, 0.1234567, -0.1234567, 1234.5678, -98765.4321, 1.0, 12.3456, -0.61,
          0.000407, -0.000407, 0.0004, 1e-12, -1e-12, 0.00005, 0.075423, -2.569406, 1360958.0, 162403120.86]


def quiet(fn, *a, **k):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        return fn(*a, **k)


class TestFormats(unittest.TestCase):
    def test_spec_universe_does_not_depend_on_example_date(self):
        from unittest.mock import patch
        expected = set('BE TEM AXTI FORM WDC ENTG MRVL MXL MU HBM INTC NBIS LITE CBRS TSM NVDA GOOGL CRWV'.split())
        # 周度日期滚动，规格中的名单与示例日期无须改写。
        with patch.object(V, 'ASOF_D', '2026-11-27'):
            self.assertEqual(set(V.spec_tickers()), expected)
        self.assertIn(B.ASOF_D, V.MARK)
        self.assertIn('期权来源与报时限制', V.MARK)

    def test_numeric_formats_agree(self):
        keys = [k for k in B.FMTS if re.fullmatch(r"s?[fp]\d|i|mf1", k)]
        self.assertTrue(len(keys) >= 20)
        for k in keys:
            for v in SAMPLE:
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), f"{k} {v}")

    def test_word_formats_agree(self):
        for k in ("yn", "cross", "mo"):
            for v in (True, False, "True", "False", 1, 0):
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), f"{k} {v}")
        for v in ("estimated", "scheduled", "declared"):
            self.assertEqual(B.FMTS["est"][0](v), V.fmt("est", v))
        for v in ("investor_day", "investor_conference"):
            self.assertEqual(B.FMTS["evt"][0](v), V.fmt("evt", v))
        for v in ("2026-10-02", "2026-10-02T00:00:00"):
            self.assertEqual(B.FMTS["date"][0](v), V.fmt("date", v))
        self.assertEqual(B.FMTS["join"][0](["MU", "INTC"]), V.fmt("join", ["MU", "INTC"]))

    def test_sign_never_rounds_to_unsigned_zero(self):
        self.assertEqual(B.FMTS["sp1"][0](-0.0000123), "−0.001%")
        self.assertEqual(B.FMTS["sf2"][0](0.0004), "+0.0004")
        self.assertEqual(B.FMTS["f2"][0](-0.001), "0.00")

    def test_unknown_word_raises(self):
        with self.assertRaises(KeyError):
            B.FMTS["est"][0]("unknown")
        with self.assertRaises(KeyError):
            V.fmt("est", "unknown")


class TestSelect(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame({"a": ["x", "y", "x", "z"], "b": [1.0, -2.0, 3.0, None], "c": [True, False, True, False],
                                "d": ["高于 ask", "B", "底价高于 ask，不会成交", "C"], "e": ["2026-10-05", "2026-10-09", "2026-10-06", None]})
        self.key = "__test__/t.csv"
        B._CSV[self.key] = self.df
        V._CSV[self.key] = self.df

    def tearDown(self):
        B._CSV.pop(self.key, None)
        V._CSV.pop(self.key, None)

    def test_aggregations_agree(self):
        cases = [({"a": "x"}, "b", "max"), ({"a": "x"}, "b", "min"), ({"a": "x"}, "b", "sum"), ({}, "b", "mean"),
                 ({"c": True}, "a", "list"), ({}, "a", "nunique"), ({}, "a", "count"), ({}, "e", "maxstr"), ({}, "e", "minstr"),
                 ({"d": {"contains": "高于 ask"}}, "a", "list"), ({"b": {"gt": 0}}, "a", "count"), ({"b": {"notna": False}}, "a", None),
                 ({"a": ["x", "z"]}, "a", "count"), ({"a": {"ne": "x"}}, "a", "list"), ({"b": -2.0}, "a", None)]
        for where, col, agg in cases:
            self.assertEqual(B.csv_value(self.key, where, col, agg), V.value_of({"kind": "csv", "file": self.key, "where": where, "col": col, "agg": agg}),
                             f"{where} {col} {agg}")

    def test_not_unique_or_empty_raises(self):
        with self.assertRaises(KeyError):
            B.csv_value(self.key, {"a": "x"}, "b")
        with self.assertRaises(KeyError):
            V.value_of({"kind": "csv", "file": self.key, "where": {"a": "x"}, "col": "b"})
        with self.assertRaises(ValueError):
            B.csv_value(self.key, {"a": "z"}, "b")
        with self.assertRaises(ValueError):
            V.value_of({"kind": "csv", "file": self.key, "where": {"a": "z"}, "col": "b"})

    def test_calc_agree(self):
        a = {"kind": "csv", "file": self.key, "where": {"a": "y"}, "col": "b"}
        b = {"kind": "csv", "file": self.key, "where": {"a": "x"}, "col": "b", "agg": "mean"}
        for op in ("div", "sub", "add", "mul", "absdiv", "max", "min", "avg", "divm1", "mulexp", "div1p", "div1m"):
            spec = B.ck(op, a, b)
            self.assertEqual(B.spec_value(spec), V.value_of(spec), op)


class TestDerived(unittest.TestCase):
    """逐价估值停止价与逐腿下单顺序：plan.py 写入 management.csv 与 schedule.csv，文档只取值；核对脚本独立重算，结果须一致。"""

    @classmethod
    def setUpClass(cls):
        B.reset()
        cls.sells = B.sell_names()
        cls.mg = pd.read_csv(ROOT / B.MGT).set_index("ticker")
        cls.sch = pd.read_csv(ROOT / B.SCH)
        cls.rec = pd.read_csv(ROOT / B.REC)

    def test_doc_reads_plan_outputs(self):
        # 生成脚本不再自算：VS 与 SC 都是 csv 取值
        for t in self.sells:
            for f in ("stop_px", "stop_vs_S", "changes"):
                sp = B.VS(t, f)
                self.assertEqual((sp["kind"], sp["file"]), ("csv", B.MGT))
        self.assertFalse(hasattr(B, "vstop") or hasattr(B, "doc_schedule") or hasattr(B, "lenses_at"))

    def test_stop_csv_matches_verifier(self):
        for t in self.sells:
            ind = V.vstop_scan(t)
            self.assertAlmostEqual(float(self.mg.loc[t, "valuation_stop_px"]), ind["stop_px"], places=6, msg=t)
            self.assertAlmostEqual(float(self.mg.loc[t, "valuation_stop_vs_S"]), V.vstop_field(t, "stop_vs_S"), places=12, msg=t)
            self.assertEqual(str(self.mg.loc[t, "valuation_stop_changes"]), V.vstop_field(t, "changes"), t)

    def test_price_moves_v1_to_v3(self):
        # 停止价按用户 ±10% 口径（2026-10-04 决定）：价格本身就能把结论由偏贵翻到合理；management.csv 不得再写“价格单独翻不动”
        for t in self.sells:
            self.assertNotIn("翻不动", str(self.mg.loc[t, "valuation_stop_rule"]))
            ch = str(self.mg.loc[t, "valuation_stop_changes"])
            self.assertIn("偏贵→", ch, f"{t}：{ch}")

    def test_schedule_csv_matches_verifier(self):
        cols = {"qty": "qty", "cum": "cum_qty", "stage": "phase", "target": "stage_target", "rank": "order_rank", "ticker": "ticker"}
        n = 0
        for _, r in self.sch[self.sch.phase != "暂停"].iterrows():
            for f, c in cols.items():
                want = V.sched_field({"date": r["date"], "contract": r["contract"], "field": f})
                got = r[c]
                if isinstance(want, str):
                    self.assertEqual(str(got), want, f"{r['date']} {r['contract']} {f}")
                else:
                    self.assertAlmostEqual(float(got), float(want), places=9, msg=f"{r['date']} {r['contract']} {f}")
            n += 1
        self.assertEqual(sum(1 for _, r in self.sch.iterrows() if r["phase"] != "暂停" and r["qty"] > 0), V.sched_field({"field": "n_orders"}))
        for _, r in self.sch.drop_duplicates(["ticker", "date"]).iterrows():
            self.assertAlmostEqual(float(r["cum_cover_name"]), V.sched_field({"ticker": r["ticker"], "date": r["date"], "field": "cover_plan"}), places=12)
            self.assertAlmostEqual(float(r["cum_cover_fillable"]), V.sched_field({"ticker": r["ticker"], "date": r["date"], "field": "cover_fill"}), places=12)
            self.assertEqual(str(r["carry_until"]), V.sched_field({"ticker": r["ticker"], "field": "carry_end"}))
        self.assertGreater(n, 0)

    def test_schedule_is_per_leg(self):
        rec = self.rec[(self.rec.scenario == B.ADOPT) & (self.rec.status == "推荐")].set_index("contract")
        last = {}
        for _, r in self.sch[self.sch.phase != "暂停"].sort_values("date").iterrows():
            c = r["contract"]
            self.assertLessEqual(int(r["qty"]), int(rec.loc[c, "daily_cap"]))
            self.assertLessEqual(int(r["cum_qty"]), int(rec.loc[c, "contracts_30"]))
            if c in last and last[c] >= int(rec.loc[c, "contracts_20"]):
                self.assertEqual(r["phase"], "下限到上限", f"{r['date']} {c}")
            last[c] = int(r["cum_qty"])
            self.assertEqual(bool(r["conditional"]), str(rec.loc[c, "fill_status"]).startswith("底价高于 ask"))
        for t, g in self.sch.groupby("ticker"):
            if g.conditional.astype(bool).all():
                self.assertTrue((g.cum_cover_fillable == 0).all())

    def test_carry_end_before_earnings_and_window(self):
        man = json.loads((ROOT / B.PLM).read_text(encoding="utf-8"))
        ne = pd.read_csv(ROOT / B.NXE).set_index("ticker")
        for t in self.sells:
            ce = pd.Timestamp(self.sch[self.sch.ticker == t].carry_until.iloc[0])
            e = pd.Timestamp(self.rec[(self.rec.ticker == t) & (self.rec.scenario == B.ADOPT) & (self.rec.status == "推荐")].expiry.max())
            self.assertGreaterEqual((e - ce).days, man["params"]["window"][0])
            ed = pd.Timestamp(ne.loc[t, "next_date"])
            if pd.Timestamp(man["params"]["asof"]) < ed <= e:
                self.assertLess(ce, ed)


class TestAllowed(unittest.TestCase):
    def test_residual(self):
        for ok in ("§3.2 与表 4.1a", "2026-10-02 与 09-25", "V1–V4、P05、13F、cc14", "S −4% 与 S +2%", "`src/cc14/x_2.py`",
                   "现价 ÷ 中点 − 1", "### 4.3 BE", "10:00 到 15:45", "第 6 条", "G1–G5 与 D11"):
            self.assertFalse(B.residual(ok), ok)
            self.assertEqual(V.residual_digits(ok, []), [], ok)
        for bad in ("共 18 只", "阈值 0.30", "S −4.5%", "上限 25%"):
            self.assertTrue(B.residual(bad), bad)
            self.assertTrue(V.residual_digits(bad, []), bad)

    def test_builder_refuses_missing_source(self):
        B.reset()
        with self.assertRaises(SystemExit):
            quiet(B.Entry, B.cs(B.CMP, {"ticker": "NOPE"}, "verdict"), "raw")
        with self.assertRaises(SystemExit):
            quiet(B.Entry, {"kind": "text", "file": B.SPEC, "src": "这句话不在规格里", "line_has": []})
        with self.assertRaises(SystemExit):
            quiet(B.Entry, {"kind": "text", "file": B.SPEC, "src": "v0.2", "line_has": ["研究规格"]}, None, "v0.3")


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.doc, cls.reg, cls.out = d / "doc.md", d / "reg.md", d / "vs.json"
        B.reset()
        quiet(B.main, ["--out-doc", str(cls.doc), "--out-reg", str(cls.reg)])
        cls.text = cls.doc.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_verify(self, text=None):
        doc = self.doc
        if text is not None:
            doc = Path(self.tmp.name) / "doc_mut.md"
            doc.write_text(text, encoding="utf-8")
        rc = quiet(V.main, ["--doc", str(doc), "--registry", str(self.reg), "--out", str(self.out)])
        return rc, json.loads(self.out.read_text(encoding="utf-8"))

    def test_clean_passes(self):
        rc, st = self.run_verify()
        self.assertEqual(rc, 0, st["failures"][:5])
        self.assertEqual(st["status"], "passed")
        self.assertGreater(st["n_registry_rows"], 1000)

    def _mutate_line(self, pred, fn):
        lines = self.text.split("\n")
        for i, ln in enumerate(lines):
            if pred(ln):
                new = fn(ln)
                if new != ln:
                    lines[i] = new
                    return "\n".join(lines)
        self.fail("没有可改的行")

    def _leg_rows(self):
        """§0 表 0.1 中推荐合约的行（不写死某一期的合约与数字）。"""
        rec = pd.read_csv(ROOT / B.REC)
        cs = list(rec[(rec.scenario == B.ADOPT) & (rec.status == "推荐")].contract)
        return [l for l in self.text.split("\n") if any(l.startswith(f"| {c} |") for c in cs)]

    def test_changed_number_fails(self):
        def bump(l):                                  # 第 7 列（起点 / 最低 / 底价）的第一个数加 0.01
            cells = l.split(" | ")
            m = re.search(r"\d[\d,]*\.\d\d", cells[6])
            if not m:
                return l
            v = float(m.group(0).replace(",", "")) + 0.01
            cells[6] = cells[6][:m.start()] + f"{v:,.2f}" + cells[6][m.end():]
            return " | ".join(cells)
        rows_ = self._leg_rows()
        self.assertTrue(rows_)
        t = self._mutate_line(lambda l: l in rows_, bump)
        self.assertEqual(self.run_verify(t)[0], 1)

    def test_unregistered_digit_fails(self):
        t = self._mutate_line(lambda l: l.startswith("名字之间按"), lambda l: l + "另加 7 张。")
        rc, st = self.run_verify(t)
        self.assertEqual(rc, 1)
        self.assertTrue(any("未登记数字" in f for f in st["failures"]))

    def test_placeholder_fails(self):
        t = self.text.replace("## 6. 风险与局限", "## 6. 风险与局限\n\n{{left.over}}", 1)
        self.assertEqual(self.run_verify(t)[0], 1)

    def test_missing_path_fails(self):
        t = self.text.replace("## 7. 文件与复算", "## 7. 文件与复算\n\n- 另见 `research/cc14/sell/NO_SUCH_FILE.md`。", 1)
        rc, st = self.run_verify(t)
        self.assertEqual(rc, 1)
        self.assertTrue(any("反引号路径" in f for f in st["failures"]))

    def test_swapped_numbers_fail(self):
        def swap(l):                                  # 同一行里第一对不相等的 "a% / b%" 互换
            for m in re.finditer(r"(\d+\.\d%) / (\d+\.\d%)", l):
                if m.group(1) != m.group(2):
                    return l[:m.start()] + f"{m.group(2)} / {m.group(1)}" + l[m.end():]
            return l
        rows_ = self._leg_rows()
        self.assertTrue(rows_)
        t = self._mutate_line(lambda l: l in rows_, swap)
        self.assertEqual(self.run_verify(t)[0], 1)

    def test_dash_fails(self):
        t = self.text.replace("## 6. 风险与局限", "## 6. 风险与局限\n\n风险——简述。", 1)
        self.assertEqual(self.run_verify(t)[0], 1)

    def test_marker_required(self):
        t = self.text.replace("研究，不下单；", "研究；", 1)
        rc, st = self.run_verify(t)
        self.assertEqual(rc, 1)
        self.assertTrue(any("标注" in f for f in st["failures"]))

    def test_worth_it_debate_fails(self):
        t = self.text.replace("## 6. 风险与局限", "## 6. 风险与局限\n\n这里讨论值不值得卖。", 1)
        self.assertEqual(self.run_verify(t)[0], 1)

    def test_dropped_name_fails(self):
        t = "\n".join(l for l in self.text.split("\n") if not l.startswith("| CRWV | 偏便宜 |"))
        rc, st = self.run_verify(t)
        self.assertEqual(rc, 1)
        self.assertTrue(any("[覆盖]" in f for f in st["failures"]))

    def test_all_eighteen_present(self):
        names = V.spec_tickers()
        self.assertEqual(len(names), 18)
        self.assertEqual(sorted(names), sorted(B.EIGHTEEN))
        for n in names:
            self.assertIn(f"| {n} |", self.text)

    def test_fill_gap_not_described_as_iv_rise(self):
        # iv_gap_to_floor_vp 是 (fair_A − mid) ÷ vega 的线性折算，不是成交所需的 IV 上升；plan.py 已按此改写 PLAN.md，本文不引用该列，§7 也不再注记
        cols = set()

        def walk(sp):
            if sp.get("kind") == "calc":
                walk(sp["a"]); walk(sp["b"])
            elif "col" in sp:
                cols.add(sp["col"])
        for e in B.REG.values():
            walk(e.spec)
        self.assertNotIn("iv_gap_to_floor_vp", cols)
        self.assertNotIn("iv_gap_to_floor_vp", self.text)
        self.assertNotIn("IV 至少上升", self.text)
        self.assertNotIn("IV 须上升", self.text)
        self.assertNotIn("底价比 mid 高出", self.text)
        plan_md = (ROOT / B.PLMD).read_text(encoding="utf-8")
        self.assertNotIn("IV 至少上升", plan_md)
        self.assertNotIn("所需的 IV 上升", plan_md)
        self.assertFalse(hasattr(B, "_plan_ivgap_note"))

    def test_reprice_exemption_consistent_with_stop(self):
        # 停止价随 V4 或 V5 移动的名字每个下单日都要 --reprice：其腿在 §0.1 与表 0.1 都不能写成免跑
        rec = pd.read_csv(ROOT / B.REC)
        m = rec[(rec.scenario == B.ADOPT) & (rec.status == "推荐")]
        mv = list(dict.fromkeys(m[m.stop_moves.astype(str) == "True"].ticker))   # 文中按 recommendations.csv 的行序列出
        ex = list(m[m.reprice_exempt.astype(str) == "True"].contract)
        self.assertTrue(all(c.split()[0] not in mv for c in ex))
        sec0 = self.text.split("## 0.", 1)[1].split("## 1.", 1)[0]
        para = next(l for l in sec0.split("\n") if l.startswith("- **底价按实时现价取。**"))
        self.assertIn("所属名字的停止价不随 V4（平均目标价）或 V5（", para)
        if mv:
            self.assertIn("停止价随 V4 或 V5 移动的 " + "、".join(mv) + " 每个下单日都要用 `--reprice`", para)
        if not ex:
            self.assertIn("本期没有免跑的腿", para)
            self.assertNotIn("免跑 --reprice", self.text)
            self.assertNotIn("不必运行 `--reprice`", self.text)
        for c in m.contract:
            row = next((l for l in sec0.split("\n") if l.startswith(f"| {c} |")), None)
            self.assertIsNotNone(row, c)
            self.assertEqual("免跑 --reprice" in row, c in ex, c)
        # 定价条件满足但因停止价移动而不免跑的腿要点名（例：INTC C180）
        for c in m[(m.price_exempt.astype(str) == "True") & (m.reprice_exempt.astype(str) != "True")].contract:
            self.assertIn(c, para.split("只因停止价移动而不免跑的：", 1)[1])
        sec5 = self.text.split("## 5.", 1)[1].split("## 6.", 1)[0]
        r1 = next(l for l in sec5.split("\n") if l.startswith("1. **每笔下单前。**"))
        if mv:
            self.assertIn("停止价随 V4 或 V5 移动的 " + "、".join(mv) + "（§0.1），每个下单日都用", r1)

    def test_nonprice_inputs_use_reprice(self):
        # 目标价与一致预期：不以 10-02 门槛取舍，一律 --reprice 加当日输入；算例显示不加 --pt 会照卖
        sec5 = self.text.split("## 5.", 1)[1].split("## 6.", 1)[0]
        r0 = next(l for l in sec5.split("\n") if l.startswith("0. **每日开盘前例行"))
        self.assertIn("不论是否过 §5.2 的门槛都不必重跑", r0)
        for f in ("--pt T=<平均目标价>", "--ntm T=<NTM 营收增速>", "--gcons T=<一致预期增速>"):
            self.assertIn(f, r0)
        self.assertIn("不能用“未过门槛”免去这一步", r0)
        trg = pd.read_csv(ROOT / B.TRG)
        sel = trg[trg.ticker.isin(B.sell_names()) & (trg.kind != "申报")]
        self.assertFalse(sel.rerun_required.astype(bool).any())
        self.assertIn("须按 (c) 重跑的只有表 5.2 末段列出的申报", r0)
        flag = {"目标价": "--pt", "一致预期增速（V3）": "--gcons", "一致预期 NTM 增速（V2）": "--ntm"}
        for _, x in sel[sel.kind.isin(list(flag))].iterrows():
            self.assertIn(f"{flag[x.kind]} {x.ticker}=新值", x.action)
            self.assertIn(x.action, sec5)
        rex = pd.read_csv(ROOT / B.REX)
        s52 = sec5.split("### 5.2", 1)[1].split("### 5.3", 1)[0]
        self.assertIn("**目标价变化的算例", s52)
        sec4 = self.text.split("## 4.", 1)[1].split("## 5.", 1)[0]
        f2 = B.FMTS["f2"][0]
        sh = lambda x: f"{'下调' if x.pt_shift < 0 else '上调'}到 {f2(x.pt_new)}，合理中点 {f2(x.fair_mid_with)}、停止价 {f2(x.stop_with)}，"  # noqa: E731
        for t, g in rex.groupby("ticker"):
            g = g.sort_values("pt_shift")
            x0 = g.iloc[0]
            seg = (f"{t} {x0['asof']} 平均目标价 {f2(x0.pt_plan)}（不加 `--pt` 时合理中点 {f2(x0.fair_mid_without)}、停止价 {f2(x0.stop_without)}）："
                   + "，".join(sh(x) + ("照卖" if bool(x.sell_with) else "停止卖新的") for _, x in g.iterrows()))
            self.assertIn(seg, s52)
            self.assertIn("算例：" + seg, card_of(sec4, t))
        for i, t in enumerate(B.sell_names(), 1):
            card = sec4.split(f"### 4.{i} {t}", 1)[1].split("### 4.", 1)[0]
            rr = card.split("**重跑门槛（§5.2）。**", 1)[1].split("\n", 1)[0]
            # 用户 ±10% 口径（2026-10-04 起决定停卖）：价格以外只有平均目标价进入（分析师家族），复核名字与其余名字相同
            self.assertIn("目标价有变时用 `--reprice` 加 `--pt`（中位数 `--ptmed`）重算合理中点与当天停止价，不必重跑", rr)
            self.assertIn("一致预期与均线只影响规格综合（参考），不决定停卖", rr)
            self.assertNotIn("都不改变偏贵与否，不必为它们重跑。改变偏贵与否", rr)   # 旧版自相矛盾的写法
        self.assertNotIn("按 §5.2 的门槛判断是否须重跑", self.text)

    def test_other_session_attribution_from_data(self):
        # §2.5 每个名字的归因句按 v3_vs_other_session.csv 生成：单项替换越过另一会话 DCF 值的，写明“越过”；没有的，写明没有
        d = pd.read_csv(ROOT / B.V3O)
        sec = self.text.split("## 2.", 1)[1].split("## 3.", 1)[0]
        self.assertNotIn("差别主要来自", sec)
        for t, g in d.groupby("ticker"):
            base = g[g.counterfactual == "基准"].iloc[0]
            b, o = base.price_at_cons, base.other_dcf_pw
            line = next(l for l in sec.split("\n") if l.startswith(f"- {t}：另一会话来源"))
            sw = g[g.counterfactual.str.contains("另一会话") & g.price_at_cons.notna()]
            cross = sw[(sw.price_at_cons - o) * (b - o) < 0]
            for cf in cross.counterfactual:
                self.assertIn(f"单独换掉“{cf}”这一项", line)
                self.assertIn("越过另一会话的", line)
            if cross.empty and not sw.empty:
                self.assertIn("都没有越过另一会话的", line)
            # 敏感性改法（不是另一会话的假设）不作归因
            for cf in g[~g.counterfactual.str.contains("另一会话") & (g.counterfactual != "基准")].counterfactual:
                self.assertNotIn(f"单独换掉“{cf}”这一项", line)

    def test_beta_clip_disclosed(self):
        man = json.loads((ROOT / "research/cc14/sell/valuation/run_manifest.json").read_text(encoding="utf-8"))
        lo, hi = man["parameters"]["beta_clip"]
        d = pd.read_csv(ROOT / "research/cc14/sell/valuation/reverse_dcf.csv")
        clipped = d[d.beta_raw > hi].ticker.tolist()
        sec = self.text.split("## 2.", 1)[1].split("### 2.2", 1)[0]
        line = next(l for l in sec.split("\n") if l.startswith("- **V3 反向 DCF**"))
        self.assertIn(f"截到 [{lo:.1f}, {hi:.1f}]", line)
        self.assertIn(f"被截断的 {len(clipped)} 只（{'、'.join(clipped)}）", line)

    def test_review_fixes_present(self):
        sec0 = self.text.split("## 1.", 1)[0]
        self.assertIn("交易系统认可", sec0.split("### 0.4", 1)[1])
        self.assertIn("顺延", sec0)
        self.assertIn("假设全部成交", sec0)
        sec5 = self.text.split("## 5.", 1)[1].split("## 6.", 1)[0]
        for w in ("09:45", "研究台", "顺延截止日", "max(实时 bid, 底价)", "最后成交价"):
            self.assertIn(w, sec5)
        self.assertNotIn("翻不动", self.text)
        self.assertNotIn("不必为底价重算", self.text)
        self.assertNotIn("S −4% 到 S +4%", self.text)
        self.assertIn(f"不沿用 {B.ASOF_S} 的底价", sec0)
        self.assertIn("--asof", sec0)
        for w in ("### 5.2 ", "### 5.3 ", "### 5.4 ", "表 5.2", "表 5.4", "表 5.5", "表 5.6"):
            self.assertIn(w, sec5)
        if not pd.read_csv(ROOT / B.ROLL).empty:          # 表 5.3（V5 滚动停止价）只在 v5_rolling_stop.csv 有行时列出
            self.assertIn("表 5.3", sec5)
        for k in range(1, len(B.sell_names()) + 1):
            self.assertIn(f"**表 4.{k}c ", self.text)
        sec3 = self.text.split("## 3.", 1)[1].split("## 4.", 1)[0]
        self.assertNotIn("未被收取的部分", sec3)
        self.assertNotIn("跨财报的预期代价由底价中的跳空部分收取", sec3)
        self.assertNotIn("由含跳空的底价收取跳空的代价", sec3)
        self.assertNotIn("限制在 mid 到底价之间", sec3)
        self.assertIn("偏离规格字面", sec3)
        self.assertIn("合理（票数相抵，未定）", self.text)
        self.assertIn("表 2.5", self.text)

    def test_recheck_section(self):
        """§2.7：两只的复核结论、稳健性网格、合理价与原判定都写出；复核后偏贵、有推荐合约的名字有卡片、在表 0.1 与表 0.2，流动性限制在 §0.1、§0.4
        写明并问是否下单；推迟开仓的名字（plan 规则 13）在 §0.1 写明活动、可开仓日与参考腿，有卡片、不在表 0.1 与表 0.2；复核仍判合理的名字
        写出判偏贵的读法与条件方案（表 2.8、停止价范围）；规则改动写成待决定事项；口径由 ±15% 改为 ±10% 的历史说明在 §2.7 只写一次，数字取自数据。"""
        rc = pd.read_csv(ROOT / B.RCK).set_index("ticker")
        sec = self.text.split("### 2.7 ENTG 与 FORM 复核", 1)[1].split("## 3.", 1)[0]
        f2, sp0, sp1, i_ = B.FMTS["f2"][0], B.FMTS["sp0"][0], B.FMTS["sp1"][0], B.FMTS["i"][0]
        for t in rc.index:
            self.assertIn(f"**{t}：复核{rc.loc[t, 'verdict']}（{rc.loc[t, 'grid_stability']}", sec)
            self.assertIn(f"{f2(rc.loc[t, 'fair_low'])}–{f2(rc.loc[t, 'fair_high'])}（{f2(rc.loc[t, 'fair_mid'])}）", sec)
            self.assertIn(sp1(rc.loc[t, "over_pct"]), sec)
            self.assertIn(f"{i_(rc.loc[t, 'band_n_overvalued'])} / {i_(rc.loc[t, 'band_n_aggregations'])}（{sp0(rc.loc[t, 'band_over_min'])} 至 "
                          f"{sp0(rc.loc[t, 'band_over_max'])}）", sec)
        # 复核仍判合理的名字：判偏贵的读法、条件方案（表 2.8）与停止价
        cc = pd.read_csv(ROOT / B.RCC)
        for t in [x for x in rc.index if rc.loc[x, "verdict"] != "偏贵"]:
            self.assertIn(str(rc.loc[t, "readings_overvalued"]), sec)
            self.assertIn(f"**{t} 的条件方案（未采用；只在你认定 {t} 偏贵时用）。**", sec)
            if WEEK_1002:
                self.assertIn(f"**{t} 的条件方案（未采用；只在你认定 {t} 偏贵时用）。** 已排定 2026-11-09 公司主办的投资者日", sec)
            g = cc[(cc.ticker == t) & (cc.status == "条件方案（未采用）")]
            self.assertGreaterEqual(len(g), 1)
            t28 = sec.split("**表 2.8", 1)[1].split("\n\n", 2)[1]
            for _, x in g.iterrows():
                self.assertIn(f"| {t} {x.tier} | {x.contract} |", t28)
            self.assertIn(f"{f2(g.stop_lo.iloc[0])}（", sec)
            self.assertIn(f"{f2(g.stop_hi.iloc[0])}（", sec)
            if WEEK_1002:
                self.assertIn("2027-01-15（DTE 66，标准月度）", sec)
        if WEEK_1002:
            self.assertIn("标准月度 6 个、周度 0 个", sec)
            self.assertIn("取决于 V4 怎么读", sec)
        sec0 = self.text.split("## 1.", 1)[0]
        s01 = sec0.split("### 0.1", 1)[1].split("### 0.2", 1)[0]
        s04 = sec0.split("### 0.4", 1)[1]
        # 复核后偏贵、有推荐合约的名字（10-02 期为 FORM）：流动性限制在 §0.1 与 §0.4 都写明（OI、成交量、价差），10-02 期另问是否下单
        rec = pd.read_csv(ROOT / B.REC)
        adopt = rec[(rec.scenario == B.ADOPT) & (rec.status == "推荐")]
        rc_legs = [t for t in B.sell_names() if B.is_rc(t)]
        for t in rc_legs:
            for c in adopt[adopt.ticker == t].contract:
                for blk in (s01, s04):
                    self.assertIn(f"{c}（", blk, (t, c))
                    self.assertIn(f"{B.ASOF_S} 成交量", blk)
        if WEEK_1002:
            st = pd.read_csv(ROOT / B.STR)
            cov = st[(st.ticker == "FORM") & (st.contract == "名字合计") & (st.level == "下限")].cover.iloc[0]
            for blk in (s01, s04):
                self.assertIn("FORM 2026-11-20 C180（近档；OI 10，10-02 成交量 0，价差为 mid 的 38%）", blk)
                self.assertIn(f"覆盖 {B.FMTS['p1'][0](cov)}", blk)
            self.assertIn("**FORM 这一单是否下。**", s04)
        self.assertNotIn("是否按偏贵处理", s04)                       # 用户 2026-10-04 已决定 ENTG 偏贵
        self.assertNotIn("在线附近，条件方案", s01)
        # 推迟开仓：§0.1 写出活动、顺延截止日、可开仓日、参考腿与停止价；§2.7 有参考腿表与开仓前提
        dfr = rec[(rec.scenario == B.ADOPT) & (rec.status == B.DEFER)]
        self.assertEqual(list(dfr.ticker), list(B.defer_names()))
        if WEEK_1002:
            self.assertEqual(list(dfr.ticker), ["ENTG"])
        mg = pd.read_csv(ROOT / B.MGT).set_index("ticker")
        for _, d in dfr.iterrows():
            t = d.ticker
            self.assertIn(f"**{t}（复核后偏贵，用户 ±10% 口径）推迟开仓。**", s01)
            for w in (d.block_event, d.carry_until, d.first_open, f2(mg.loc[t, "valuation_stop_px"]), "P16"):
                self.assertIn(str(w), s01)
            g = cc[(cc.ticker == t) & (cc.status == B.RCC_DEFER)]
            self.assertGreaterEqual(len(g), 1)
            t28 = sec.split("**表 2.8", 1)[1].split("\n\n", 2)[1]
            for _, x in g.iterrows():
                self.assertIn(x.contract, s01)
                self.assertIn(f"| {t} {x.tier} | 推迟开仓 | {x.contract} |", t28)
                self.assertIn(f"{f2(x.bid_open)} / {f2(x.mid_open)}", s01)
            self.assertIn(f"**{t} 怎么卖（推迟开仓", sec)
            for tid in ("表 0.1", "表 0.2"):                                          # 不在表 0.1、表 0.2
                tb = sec0.split(f"**{tid} ", 1)[1].split("\n\n", 2)[1]
                self.assertFalse([ln for ln in tb.splitlines() if f" {t} " in ln or f"| {t}" in ln], (t, tid))
        # 口径改动的历史说明：§2.7 只写一次，数字取自估值运行清单（09-28 口径）与 recheck.csv
        prev = json.loads((ROOT / B.VAM).read_text(encoding="utf-8"))["user_band"]
        o = rc.loc["ENTG", "over_pct"]
        if 0.10 <= o < prev:                     # 只有 ENTG 在两种口径下结论不同时才有这句
            hist = (f"按此前的 ±{B.FMTS['p0'][0](prev)} 口径，ENTG 为合理（{sp1(o)}，低于 {B.FMTS['p0'][0](prev)}）；"
                    f"用户 2026-10-04 把口径改为 ±10%，ENTG 现为偏贵。")
            self.assertEqual(sec.count(hist), 1)
            self.assertEqual(self.text.count("按此前的 ±"), 1)
        self.assertLessEqual(self.text.count("按此前的 ±"), 1)
        rr = pd.read_csv(ROOT / B.RCR).set_index("key")
        self.assertIn("**估值复核建议的规则改动（§2.7），请决定是否采用。**", s04)
        for k in rr.index:
            self.assertIn(str(rr.loc[k, "changes"]), s04)
        s02 = sec0.split("### 0.2", 1)[1].split("### 0.3", 1)[0]
        for t in rc_legs:                          # 复核后偏贵、有推荐合约的名字：在表 0.2、有卡片
            for c in adopt[adopt.ticker == t].contract:
                self.assertIn(c, s02)
            self.assertTrue(any(l.startswith("### 4.") and l.endswith(f" {t}") for l in self.text.splitlines()), t)
        if WEEK_1002:
            self.assertIn("取决于 V4 怎么读", s04)
            self.assertIn("FORM、ENTG 退出卖出名单", s04)
            self.assertIn("FORM 2026-11-20 C180", s02)

    def test_sizing_gates_and_cards(self):
        sec0 = self.text.split("## 1.", 1)[0]
        s01 = sec0.split("### 0.1", 1)[1].split("### 0.2", 1)[0]
        self.assertIn("D11 待你决定", s01)
        self.assertIn("同一名字内行权价越远，每张压力损失越低", s01)
        s04 = sec0.split("### 0.4", 1)[1]
        self.assertIn("3. **执行前闸门 G1–G5", s04)
        gt = pd.read_csv(ROOT / B.GTS)
        for t in B.sell_names():
            g1 = gt[(gt.ticker == t) & (gt.gate == "G1")].iloc[0]
            self.assertIn(f"{t} {B.FMTS['i'][0](g1.need_shares_lo)} / {B.FMTS['i'][0](g1.need_shares_hi)}", s04)
        sec5 = self.text.split("## 5.", 1)[1].split("## 6.", 1)[0]
        s54 = sec5.split("### 5.4 规模与压力", 1)[1].split("### 5.5", 1)[0]
        self.assertIn("D11 由你决定，规格建议 25 bp", s54)
        self.assertIn("待你决定的事项", s54)
        self.assertIn("**远档降低压力。**", s54)
        self.assertIn("### 5.5 执行前闸门 G1–G5", sec5)
        self.assertIn("--reprice " + ",".join(f"{t}=<现价>" for t in B.sell_names()) + " --asof <下单日>", sec5)
        roll = set(pd.read_csv(ROOT / B.ROLL).ticker)
        sec4 = self.text.split("## 4.", 1)[1].split("## 5.", 1)[0]
        for i, t in enumerate(B.sell_names(), 1):
            card = sec4.split(f"### 4.{i} {t}", 1)[1].split("### 4.", 1)[0]
            self.assertIn("**执行前闸门（§5.5）。** G1 ", card)
            self.assertIn("**重跑门槛（§5.2）。**", card)
            self.assertEqual(f"--reprice {t}=<现价>" in card, t in roll, t)
        self.assertNotIn("management.csv 的停止价", self.text)
        self.assertNotIn("只让 V4、V5 随价格变", self.text)
        # 推迟开仓的名字：卡片在有推荐合约的名字之后，有闸门与重跑门槛，没有 a、b、c 表与下单顺序
        for j, t in enumerate(B.defer_names(), len(B.sell_names()) + 1):
            card = sec4.split(f"### 4.{j} {t}", 1)[1].split("### 4.", 1)[0]
            self.assertIn("**推迟开仓（§2.7、表 2.8）。**", card)
            self.assertIn("**执行前闸门（§5.5）。** G1 ", card)
            self.assertIn("**重跑门槛（§5.2）。**", card)
            self.assertNotIn(f"表 4.{j}a", card)
            self.assertNotIn("**下单顺序", card)

    def test_user_band_section(self):
        """§2.8：十八只按用户 ±10% 口径的表（user_band.csv），TSM 一句写明 ADR 溢价不计入与报价口径的偏离。"""
        ub = pd.read_csv(ROOT / B.UBD).set_index("ticker")
        sec = self.text.split("### 2.8 用户口径下的十八只", 1)[1].split("## 3.", 1)[0]
        tb = sec.split("**表 2.9", 1)[1].split("\n\n", 2)[1].splitlines()
        self.assertEqual(tb[0], "| 代码 | 现价（估值口径） | 合理价中点 | 偏离 | 判定 | 来源 | 规格综合 | 不含 DCF 三家族偏离 |")
        self.assertEqual(len(tb) - 2, 18)
        f2, sp1 = B.FMTS["f2"][0], B.FMTS["sp1"][0]
        for t, x in ub.iterrows():
            self.assertIn(f"| {t} | {f2(x.price_val)} | {f2(x.fair_mid)} | {sp1(x.over)} | {x.verdict} | {x.source} | {x.spec_verdict} | {sp1(x.over_3fam)} |", tb)
        x = ub.loc["TSM"]
        self.assertIn("TSM 的 ADR 溢价不计入", sec)
        for w in (f2(x.price_val), sp1(x.over), f2(x.price_quote), sp1(x.over_quote), B.FMTS["p1"][0](x.adr_prem)):
            self.assertIn(w, sec)
        want = "偏贵" if x.over >= 0.10 else ("偏便宜" if x.over <= -0.10 else "合理")   # 判定按估值口径（不含 ADR 溢价）
        self.assertEqual(x.verdict, want)
        if WEEK_1002:
            self.assertEqual(x.verdict, "合理")

    def test_changed_stop_fails(self):
        name = B.sell_names()[0]
        px = float(pd.read_csv(ROOT / B.MGT).set_index("ticker").loc[name, "valuation_stop_px"])
        tok = B.FMTS["f2"][0](px)
        bad = B.FMTS["f2"][0](px + 1)
        self.assertIn(f"{name} {tok}（", self.text)
        t = self.text.replace(f"{name} {tok}（", f"{name} {bad}（", 1)
        self.assertEqual(self.run_verify(t)[0], 1)

    def test_project_doc_matches_regeneration(self):
        proj = ROOT / "research" / "CC14_SELL_PLAN.md"
        if not proj.exists():
            self.skipTest("项目文档尚未生成")
        self.assertEqual(proj.read_text(encoding="utf-8"), self.text, "research/CC14_SELL_PLAN.md 与现场生成结果不同（手改过或输入已变）")


class TestIndependentRederivation(unittest.TestCase):
    """核对脚本对 plan 输出各列的独立重算与 CSV 逐行一致（不只是文档用到的行）。"""

    def _cmp(self, file, fn, cols, filt=lambda r: True):
        df = V.load_csv(file)
        n = 0
        for _, r in df.iterrows():
            if not filt(r):
                continue
            for c in cols:
                try:
                    a = fn(r, c)
                except NotImplementedError:
                    continue
                b = r[c]
                n += 1
                if isinstance(a, (bool, str)):
                    self.assertTrue(str(a) == str(b) or (V.missing(b) and a in ("", None)), f"{file} {dict(r)} {c}: {a!r} 对 {b!r}")
                elif V.missing(b):
                    self.assertFalse(V.finite(a), f"{file} {c}: {a!r} 对空值")
                else:
                    self.assertAlmostEqual(float(a), float(b), delta=1e-6 * max(1.0, abs(float(b))), msg=f"{file} {c} {dict(r)}")
        self.assertGreater(n, 0, file)

    def test_stress(self):
        self._cmp(V.STR_F, V.stress_row, ["n_contracts", "S", "K", "p_used", "R_own", "R_stress", "R_source", "S_stress", "loss_per_contract",
                                          "loss_usd", "loss_bp", "layer", "name_budget_usd", "share_of_budget", "name_budget_usd_14",
                                          "share_of_budget_14", "d11_required_bp", "cover"])

    def test_gates(self):
        self._cmp(V.GTS_F, V.gate_row, ["status", "status_zh", "in_sell_list", "gate_desc", "confirm_by", "evidence", "need_shares_lo",
                                        "need_shares_hi", "blocks_execution"], lambda r: r["status"] != "无记录")

    def test_rolling_stop(self):
        if V.load_csv(V.ROLL_F).empty:
            self.skipTest("本期没有停止价由 V5 决定的卖出名字（v5_rolling_stop.csv 只有表头）")
        self._cmp(V.ROLL_F, V.roll_row, ["sma200_adj", "stop_rule_1p4_sma", "ret_cond_px", "verdict_at_px", "stop_px", "stop_lens", "stop_vs_S"])

    def test_rerun_triggers(self):
        self._cmp(V.TRG_F, V.trigger_row, ["value_now", "threshold", "lens", "lens_now", "lens_after", "verdict_after", "sell_effect",
                                           "rerun_required", "cross_when"], lambda r: bool(r["in_sell_list"]) and r["kind"] != "申报")

    def test_price_table_grid(self):
        self._cmp(V.PTB_F, V.ptb_row, ["S_shock", "shock", "itm", "stop_triggered"], lambda r: r["scenario"] == V.ADOPT)

    def test_schedule_and_stops(self):
        self._cmp(V.SCH_F, V.sch_row, ["qty", "cum_qty", "phase", "stage_target", "order_rank", "conditional", "cum_cover_name",
                                       "cum_cover_fillable", "carry_until"])
        self._cmp(V.MGT_F, V.mgt_row, ["valuation_stop_px", "valuation_stop_vs_S", "valuation_stop_lens", "valuation_stop_changes"])
        self._cmp(V.REC_F, V.rec_row, ["iv_tol_min_vp", "price_exempt", "stop_moves", "reprice_exempt"],
                  lambda r: r["scenario"] == V.ADOPT and r["status"] == "推荐")

    def test_recheck(self):
        self._cmp(V.RC_F, V.rc_row, ["fair_mid", "fair_low", "fair_high", "over_pct", "verdict"])
        self._cmp(V.RCN_F, V.rcn_row, ["verdict_rc", "fair_low", "fair_mid", "fair_high", "over_pct", "sold", "stop_px", "block_through",
                                       "first_open", "n_expiries", "n_monthly", "n_weekly", "n_window", "oi_window", "window_expiries",
                                       "window_after_block"])
        self._cmp(V.RCR_F, V.rcr_row, ["n_changed", "changes", "n_changed_other", "changes_other", "changes_focus", "n_orig_band_over",
                                       "n_fam3_band_over", "fam3_over_list", "fam3_over_not_sold_spec"])
        self.assertEqual(sorted(V.rc_names()), ["ENTG", "FORM"])
        self.assertEqual(sorted(V.defer_indep()), sorted(B.defer_names()))
        if WEEK_1002:
            self.assertEqual(sorted(V.defer_indep()), ["ENTG"])
        self._cmp(V.REC_F, V.rec_row, ["first_open", "block_through", "window_expiries", "carry_until"], lambda r: r["status"] == V.DEFER)
        self._cmp(V.RCC_F, V.rcc_row, ["first_open", "anchor", "n20_total", "n30_total", "stop_main", "contracts_20_name", "contracts_30_name",
                                       "cover20_name", "expiry", "dte_open", "N_open", "sigma_open", "delta_open", "mid_open", "bid_open", "oi",
                                       "eff_vs_anchor", "contracts_20", "contracts_30"])

    def test_user_band(self):
        self._cmp(V.UBD_F, V.ub_row, ["price_val", "price_quote", "adr_prem", "fam_peer_fair", "fam_analyst_fair", "fam_dcf_fair", "fam_hist_fair",
                                      "n_fam", "fair_mid", "over", "verdict", "band", "source", "over_quote", "verdict_quote", "fair_mid_3fam",
                                      "over_3fam", "verdict_3fam", "spec_verdict"])

    def test_reprice_examples(self):
        self._cmp(V.REX_F, V.rex_row, ["asof", "S", "pt_plan", "pt_threshold", "pt_new", "spot", "stop_without", "verdict_without", "sell_without",
                                       "lenses_with", "verdict_with", "stop_with", "stop_lens_with", "sell_with"])


class TestTamperedPlanOutput(unittest.TestCase):
    """plan 输出被改、文档随之重生成（来源复核仍过）时，独立重算须失败。"""

    def _run(self, rel, edit, cat="独立重算"):
        orig = pd.read_csv(ROOT / rel, low_memory=False)
        bad = edit(orig.copy())
        saved_b, saved_v = B._CSV.get(rel), V._CSV.get(rel)
        tmp = tempfile.TemporaryDirectory()
        try:
            B._CSV[rel] = bad
            V._CSV[rel] = bad
            V._VS.clear(); V._SCH.clear(); V._ROLL.clear(); V._TRG.clear(); V._REX.clear(); V._RCN.clear(); V._RCC.clear()
            d = Path(tmp.name)
            B.reset()
            quiet(B.main, ["--out-doc", str(d / "doc.md"), "--out-reg", str(d / "reg.md")])
            rc = quiet(V.main, ["--doc", str(d / "doc.md"), "--registry", str(d / "reg.md"), "--out", str(d / "vs.json")])
            st = json.loads((d / "vs.json").read_text(encoding="utf-8"))
        finally:
            for cache, v in ((B._CSV, saved_b), (V._CSV, saved_v)):
                if v is None:
                    cache.pop(rel, None)
                else:
                    cache[rel] = v
            V._VS.clear(); V._SCH.clear(); V._ROLL.clear(); V._TRG.clear(); V._REX.clear(); V._RCN.clear(); V._RCC.clear()
            B.reset()
            tmp.cleanup()
        self.assertEqual(rc, 1)
        self.assertFalse(any(f.startswith("[来源复核]") for f in st["failures"]), st["failures"][:3])
        cats = (cat,) if isinstance(cat, str) else tuple(cat)
        self.assertTrue(any(f.startswith(tuple(f"[{c}]" for c in cats)) for f in st["failures"]), st["failures"][:3])

    def test_reprice_example(self):
        name = B.sell_names()[0]

        def ed(df):
            m = df["ticker"] == name
            df.loc[m, "stop_with"] = df.loc[m, "stop_with"] + 1
            return df
        self._run(B.REX, ed)

    def test_exemption_ignores_moving_stop(self):
        # 把一条不满足免跑条件的腿（10-02 期为 INTC C180）改成“停止价不移动、免跑”：文档随之写成免跑，核对须失败
        rec = pd.read_csv(ROOT / B.REC)
        cand = rec[(rec.scenario == B.ADOPT) & (rec.status == "推荐") & (rec.reprice_exempt.astype(str) != "True")]
        if cand.empty:
            self.skipTest("本期所有腿都已免跑")
        c = "INTC 2026-11-20 C180" if WEEK_1002 else cand.contract.iloc[0]

        def ed(df):
            m = (df["contract"] == c) & (df["scenario"] == B.ADOPT)
            df.loc[m, "stop_moves"] = False
            df.loc[m, "reprice_exempt"] = True
            return df
        self._run(B.REC, ed, cat=("名单一致", "独立重算"))

    def test_stress_loss(self):
        name = B.sell_names()[0]

        def ed(df):
            m = (df["contract"] != "名字合计") & (df["ticker"] == name)
            df.loc[m, "loss_per_contract"] = df.loc[m, "loss_per_contract"] * 0.9
            return df
        self._run(B.STR, ed)

    def test_schedule_qty(self):
        def ed(df):
            i = df.index[df["qty"] > 1][0]
            df.loc[i, "qty"] = df.loc[i, "qty"] - 1
            return df
        self._run(B.SCH, ed)

    def test_stop_price(self):
        name = B.sell_names()[0]

        def ed(df):
            m = df["ticker"] == name
            df.loc[m, "valuation_stop_px"] = df.loc[m, "valuation_stop_px"] + 1
            return df
        self._run(B.MGT, ed)

    def test_gate_shares(self):
        name = B.sell_names()[0]

        def ed(df):
            m = (df["ticker"] == name) & (df["gate"] == "G1")
            df.loc[m, "need_shares_lo"] = 500
            return df
        self._run(B.GTS, ed)

    def test_rolling_stop(self):
        roll = pd.read_csv(ROOT / B.ROLL)
        if roll.empty:
            self.skipTest("本期 v5_rolling_stop.csv 只有表头")
        name = roll.ticker.iloc[0]

        def ed(df):
            m = df["ticker"] == name
            df.loc[m, "stop_px"] = df.loc[m, "stop_px"] - 0.5
            return df
        self._run(B.ROLL, ed)

    def test_recheck_stop_price(self):
        # 复核后偏贵（10-02 期为 FORM）的停止价按复核口径独立重算
        rc_sold = [t for t in B.sell_names() + list(B.defer_names()) if B.is_rc(t)]
        if not rc_sold:
            self.skipTest("本期没有复核后偏贵的卖出名字")
        name = rc_sold[0]

        def ed(df):
            m = df["ticker"] == name
            df.loc[m, "valuation_stop_px"] = df.loc[m, "valuation_stop_px"] + 1
            return df
        self._run(B.MGT, ed)

    def test_recheck_fair_mid(self):
        # 复核合理价中点由四个家族的中位数独立重算
        def ed(df):
            m = df["ticker"] == "FORM"
            df.loc[m, "fair_mid"] = df.loc[m, "fair_mid"] + 5
            return df
        self._run(B.RCK, ed)

    def test_recheck_names_window(self):
        def ed(df):
            m = df["ticker"] == "FORM"
            df.loc[m, "oi_window"] = df.loc[m, "oi_window"] + 100
            return df
        self._run(B.RCN, ed)

    def test_user_band_mid(self):
        # 用户口径表的合理价中点由家族合理价独立重算（不 import user_band.py）
        def ed(df):
            m = df["ticker"] == "TSM"
            df.loc[m, "fair_mid"] = df.loc[m, "fair_mid"] + 5
            return df
        self._run(B.UBD, ed)

    def test_deferred_first_open(self):
        # 推迟开仓的可开仓日由事件表与交易日历独立重算
        if not B.defer_names():
            self.skipTest("本期没有推迟开仓的名字")
        name = B.defer_names()[0]

        def ed(df):
            m = (df["ticker"] == name) & (df["status"] == B.DEFER)
            df.loc[m, "first_open"] = str((pd.Timestamp(df.loc[m, "first_open"].iloc[0]) + pd.Timedelta(days=1)).date())
            return df
        self._run(B.REC, ed)

    def test_deferred_stop_main(self):
        # 推迟开仓参考腿的停止价 = 估值停止价（复核口径），独立重算
        if not B.defer_names():
            self.skipTest("本期没有推迟开仓的名字")
        name = B.defer_names()[0]

        def ed(df):
            m = df["ticker"] == name
            df.loc[m, "stop_main"] = df.loc[m, "stop_main"] + 1
            return df
        self._run(B.RCC, ed)

    def test_recheck_rules_changes(self):
        def ed(df):
            m = df["key"] == "band_fam3"
            df.loc[m, "n_changed"] = df.loc[m, "n_changed"] - 1
            return df
        self._run(B.RCR, ed)


class TestIndependence(unittest.TestCase):
    def test_verifier_does_not_import_builder(self):
        src = (ROOT / "src/cc14/sell/verify_sell_doc.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"^\s*(import|from)\s+build_doc", )
        self.assertNotIn("import build_doc", src)


def _write_manifest(result):
    files = ["src/cc14/sell/doc/build_doc.py", "src/cc14/sell/doc/template.md", "src/cc14/sell/verify_sell_doc.py",
             "src/cc14/sell/doc/tests/test_build_doc.py"]
    man = {"script": "src/cc14/sell/doc/tests/test_build_doc.py", "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors), "skipped": len(result.skipped),
           "ok": result.wasSuccessful(),
           "inputs_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files}}
    (HERE / "test_run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    prog = unittest.main(exit=False, verbosity=1)
    _write_manifest(prog.result)
    sys.exit(0 if prog.result.wasSuccessful() else 1)
