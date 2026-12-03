"""cc14-rich 策略文档生成与核对的单元测试（可直接作为脚本运行）。

覆盖：
- 生成脚本与核对脚本的格式键、筛选条件、聚合、运算各自实现，结果须逐字一致；
- 用语函数（由数据选定写法）在数据越过前提时改写：CI 位置、A1 判定、v0.2 公式敏感性、去掉前视特征后的变化方向、假设成立与否、
  T3 Holm、当期判断、ŷ 上界与去掉前视特征后的 ŷ 上界、§0.0 各条、财报分档、截面秩相关名单、按虚值档的 T3 形态与方向暴露、
  价格路径与模型的分歧、容量与持仓量、手工评分脚本的用处、重估判据的取值、名字层面 T3 格（翻转测试）；
- 特征盒 ŷ 上界（box 来源）、文字最大值聚合（maxstr）、json 的 relspread 聚合、重估判据（oos 来源：生成脚本经 refit_share.py
  调用评分代码的门槛函数，核对脚本独立实现；另把被评预测整体上移，让两个模型都有通过的，结果仍须一致）在两个脚本中各自实现，结果一致；
- refit_share.py --fit-year 用当年拟合重新打分，与样本外预测文件逐行一致；
- 端到端：生成到临时目录后核对通过；改一个数字、塞一个未登记数字、留一个占位符、写一个不存在的路径、同一句里两个数字互换、
  单写 T4、不加引号地用“贵”、写破折号、用裸“§6”指措辞条件，核对都须失败；
- 项目中的 research/STRATEGY_CC14_RICH.md 与现场重新生成的结果逐字相同（没有手改）；
- 核对脚本不 import 生成脚本（独立实现）。

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/doc/tests/test_build_doc.py
作为脚本运行时另写 src/cc14/rich/doc/tests/test_run_manifest.json（测试结果、时间、输入 sha256）。
"""
from __future__ import annotations

import hashlib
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
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # src/cc14/rich/doc
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))      # src/cc14/rich

import build_doc as B          # noqa: E402
import verify_rich_doc as V    # noqa: E402

SAMPLE = [0.0, -0.0, -0.0000001, 0.004999, -0.004999, 0.1234567, -0.1234567, 1234.5678, -98765.4321, 1.0, 12.3456, -0.61,
          0.000407, -0.000407, 0.0004, 1e-12, -1e-12, 0.00005, 0.0000999, 0.075423, -2.569406]


class TestFormats(unittest.TestCase):
    def test_numeric_formats_agree(self):
        keys = [k for k in B.FMTS if re.fullmatch(r"s?[fp]\d|ap\d|i|g4|p1s|y", k)]
        for k in keys:
            for v in SAMPLE:
                if k == "y" and abs(v) < 1:
                    continue
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), f"{k} {v}")

    def test_word_formats_agree(self):
        for k in ("ci0", "a1m", "a1b"):
            for v in (1, 0, -1):
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v))
        for v in ("满足", "不满足", "近阈值"):
            self.assertEqual(B.FMTS["holm"][0](v), V.fmt("holm", v))
        for v in ("7–20", "21–35", "36–52"):
            self.assertEqual(B.FMTS["dterel"][0](v), V.fmt("dterel", v))
        for v in (True, False, "True", "False"):
            self.assertEqual(B.FMTS["yn"][0](v), V.fmt("yn", v))
        self.assertEqual(B.FMTS["join"][0]("2021 2022"), V.fmt("join", "2021 2022"))
        self.assertEqual(B.FMTS["join"][0](["MU", "INTC"]), V.fmt("join", ["MU", "INTC"]))

    def test_sign_never_rounds_to_unsigned_zero(self):
        self.assertEqual(B.FMTS["sp2"][0](-0.0000123), "−0.001%")
        self.assertEqual(B.FMTS["sf2"][0](0.0004), "+0.0004")

    def test_p1s_zero(self):
        self.assertEqual(B.FMTS["p1s"][0](0), "< 0.0005")
        self.assertEqual(B.FMTS["p1s"][0](0.0450), "0.0450")


class TestSelect(unittest.TestCase):
    def test_mask_and_select_agree(self):
        df = pd.DataFrame({"a": ["x", "y", "x", "z"], "b": [1.0, -2.0, 3.0, None], "c": [True, False, True, False],
                           "d": ["A_PRED|X", "B", "A_PRED", "C"]})
        df["k"] = [135.0, 136.0, None, 150.0]
        conds = [{"a": "x"}, {"b": {"gt": 0}}, {"b": {"le": -2}}, {"c": True}, {"a": ["x", "z"]}, {"b": {"notna": True}},
                 {"b": {"notna": False}}, {"d": {"contains": "A_PRED"}}, {"a": {"ne": "x"}}, {"b": 3},
                 {"k": {"mod5": True}}, {"k": {"mod5": False}}, {"k": {"mod5": True}, "a": "z"}]
        for w in conds:
            self.assertEqual(list(df[B.mask(df, w)].index), list(V.select(df, w).index), str(w))
        self.assertEqual(list(df[B.mask(df, {"k": {"mod5": True}})].index), [0, 3])

    def test_median_agrees(self):
        for vals in ([1.0, 5.0, 2.0], [4.0, 1.0, 3.0, 2.0], [7.0]):
            self.assertEqual(float(pd.Series(vals).median()), V.median(vals))


class TestBoxAndMaxstr(unittest.TestCase):
    def test_box_agrees(self):
        for f in B.FIT_NOLA.values():
            for y in B.load_json(f):
                spec = {"kind": "box", "file": f, "Y": y, "consts": B.CURPY}
                self.assertAlmostEqual(B.spec_value(spec), V.value_of(spec), places=12, msg=f"{f} {y}")

    def test_box_rejects_undefined_feature(self):
        spec = {"kind": "box", "file": "data/cc14/rich/models/fit_own.json", "Y": "2026", "consts": B.CURPY}
        with self.assertRaises(KeyError):
            B.spec_value(spec)
        with self.assertRaises(KeyError):
            V.value_of(spec)

    def test_json_relspread_agrees(self):
        for f in B.FIT.values():
            spec = {"kind": "json", "file": f, "path": ["2026", "cv_sse"], "agg": "relspread"}
            xs = list(B.load_json(f)["2026"]["cv_sse"].values())
            self.assertAlmostEqual(B.spec_value(spec), (max(xs) - min(xs)) / min(xs), places=15)
            self.assertAlmostEqual(B.spec_value(spec), V.value_of(spec), places=15)

    def test_oos_agrees(self):
        # 生成脚本调用评分代码的门槛函数，核对脚本独立实现；把被评候选的预测整体上移，让两个模型都有通过的，结果须一致
        for shift in (0.0, 3.0):
            for m in ("own", "pooled", "all"):
                for st in ("n", "pos", "pass"):
                    spec = dict(B.oos(m, st, 13), shift=shift)
                    self.assertEqual(B.spec_value(spec), V.value_of(spec), f"{shift} {m} {st}")
        spec = dict(B.oos("own", "pass", 13), shift=3.0)
        self.assertGreater(B.spec_value(spec), 0)
        self.assertLess(B.spec_value(spec), B.spec_value(dict(spec, stat="pos")))     # 前 30% 门槛确实起作用
        for st in ("first", "last"):
            self.assertEqual(B.spec_value(B.oos("all", st, 13)), V.value_of(B.oos("all", st, 13)))

    def test_refit_rows_reproduces_predictions(self):
        # --fit-year 用当年拟合重新打分，须与样本外预测文件逐行一致
        import refit_share as RS
        pr, _ = RS._base()
        rows = RS.recent(pr)
        rr = RS.refit_rows(rows, 2026).set_index(RS.KEYS)
        base = rows.set_index(RS.KEYS)
        for c in ("yhat_bid_own", "yhat_bid_pooled"):
            a, b = base[c].sort_index(), rr[c].sort_index()
            self.assertTrue(((a - b).abs().fillna(0) < 1e-9).all() and (a.isna() == b.isna()).all(), c)
        self.assertTrue((base.own_ok.sort_index() == rr.own_ok.sort_index()).all())

    def test_refit_drops_training_rows(self):
        # 模拟 2026-01-02 重估：重估前最近 13 周的候选里已到期的进了训练集，--fit-year 须先去掉，只对样本外打分
        import refit_share as RS
        pr, _ = RS._base()
        rows = RS.recent(pr[pd.to_datetime(pr.t) < pd.Timestamp("2026-01-01")])
        kept, n_drop = RS.drop_training(rows, 2026)
        self.assertGreater(n_drop, 0)
        self.assertEqual(len(kept) + n_drop, len(rows))
        self.assertTrue(RS.in_training(kept, 2026).empty)
        last = pd.Timestamp(B.load_json(B.FIT["own"])["2026"]["last_train_expiry"])
        self.assertTrue((pd.to_datetime(RS.in_training(rows, 2026).expiry) <= last).all())
        with self.assertRaises(ValueError):
            RS.refit_rows(rows, 2026)
        self.assertEqual(len(RS.refit_rows(kept, 2026)), len(kept))
        # 现有窗口（2026 年的候选）不含 2026 年训练行
        self.assertEqual(RS.drop_training(RS.recent(pr), 2026)[1], 0)

    def test_maxstr_agrees(self):
        # 用项目里的价格文件（两个脚本的来源登记只收项目内路径）；两种实现须与直接取最大日期一致
        for where in ({}, {"ticker": "MU"}, {"ticker": "INTC"}):
            spec = {"kind": "csv", "file": B.PX, "where": where, "col": "date", "agg": "maxstr"}
            df = pd.read_csv(ROOT / B.PX, usecols=["date", "ticker"])
            if where:
                df = df[df.ticker == where["ticker"]]
            self.assertEqual(B.spec_value(spec), max(df.date.astype(str)))
            self.assertEqual(V.value_of(spec), max(df.date.astype(str)))


class TestWording(unittest.TestCase):
    """翻转测试：数据越过前提时，写法随之改变。"""

    def test_ci_pos(self):
        self.assertEqual(B.ci_pos(0.1, 0.2), 1)
        self.assertEqual(B.ci_pos(-0.2, -0.1), -1)
        self.assertEqual(B.ci_pos(-0.1, 0.1), 0)

    def test_avg_flips(self):
        self.assertIn("没有可靠差别", B.avg_answer(-5, 0.4, -7, -2))
        self.assertIn("bid 卖出，平均低于", B.avg_answer(-5, 0.4, -7, -2))
        self.assertIn("mid 卖出，平均高于", B.avg_answer(0.1, 2, -1, 1))
        self.assertIn("bid 卖出，平均高于", B.avg_answer(0.1, 2, 0.1, 1))
        self.assertIn("不“贵”", B.avg_headline(-5, 0.4, -7, -2))
        self.assertIn("已经“贵”", B.avg_headline(0.1, 2, -7, -2))
        self.assertIn("没有可靠差别", B.avg_headline(-1, 1, -1, 1))

    def test_a1_head_flips(self):
        self.assertIn("没有一格", B.a1_headline(0, 0))
        self.assertIn("最多只有一格", B.a1_headline(1, 1))
        self.assertIn("多格", B.a1_headline(2, 1))

    def test_h_head_flips(self):
        self.assertIn("全部不成立", B.h_headline(0, 5))
        self.assertIn("有成立的", B.h_headline(1, 5))

    def test_t3_head_flips(self):
        self.assertIn("没有一格", B.t3_headline(0, 0, 0))
        self.assertIn("在你的期限", B.t3_headline(1, 0, 0))
        self.assertIn("仍显示", B.t3_headline(1, 1, 0))
        self.assertIn("仍显示", B.t3_headline(1, 0, 1))

    def test_now_and_box_flip(self):
        self.assertIn("全部是“不操作”", B.now_answer(0, 0, 716))
        self.assertIn("见表 4.1", B.now_answer(1, 0, 716))
        self.assertIn("都不会成立", B.box_answer(-1.2, -0.3))
        self.assertIn("取决于具体报价", B.box_answer(-1.2, 0.1))

    def test_v2_flips(self):
        self.assertIn("与主口径相同", B.v2_cmp(1, 1, "a", "b"))
        self.assertIn("v0.2 公式下为", B.v2_cmp(0, 1, "a", "b"))
        self.assertIn("判定相同", B.bid_formula((1, 1)))
        self.assertIn("取决于加权公式", B.bid_formula((0, 1)))
        self.assertIn("不能当作稳定", B.v2_bullet((1, 1), (0, 1), (1, -1)))
        self.assertIn("都不随加权公式变化", B.v2_bullet((1, 1), (0, 0), (1, 1)))
        self.assertIn("不能当作稳定", B.v2_bullet((1, -1), (0, 0), (1, 1)))

    def test_lookahead_flips(self):
        mixed = B.la_example({"own": -1, "pooled": 1})
        self.assertIn("两个方向都有", mixed)
        self.assertIn("本股模型的秩相关由 {{a3.own.rho}} 下降为", mixed)
        self.assertIn("借用同业模型的秩相关由 {{a3.pooled.rho}} 上升为", mixed)
        self.assertIn("不能说明前视本身的方向", mixed)
        same = B.la_example({"own": -1, "pooled": -1})
        self.assertNotIn("两个方向都有", same)
        self.assertIn("不能说明前视本身的方向", same)
        self.assertNotIn("反例", mixed + same)

    def test_near_tenor_flips(self):
        only_hold = B.near_tenor(1, 0, 0)
        self.assertIn("有未校正为正的结果", only_hold)
        self.assertIn("只有持仓组按 mid", only_hold)
        self.assertIn("{{near.hold.mid.ph}}", only_hold)
        both = B.near_tenor(1, 1, 0)
        self.assertIn("也有未校正为正的", both)
        self.assertNotIn("只有持仓组按 mid", both)
        self.assertIn("也有未校正为正的", B.near_tenor(0, 0, 1))
        none = B.near_tenor(0, 0, 0)
        self.assertIn("也没有可靠为正的结果", none)
        self.assertNotIn("只有持仓组", none)
        self.assertIn("也没有可靠为正的结果", B.near_tenor(0, -1, -1))

    def test_box_nola_flips(self):
        self.assertIn("不因前视而改变", B.box_nola(-1.2, -1.19))
        self.assertIn("须重看", B.box_nola(-1.2, 0.01))
        self.assertIn("须重看", B.box_nola(0.2, -1.0))

    def test_hot_and_box_rich_flip(self):
        same = {(g, m): (1, 1) for g, m, _ in B.V2_LAB}
        real = {("pool", "mid"): (1, 1), ("pool", "bid"): (0, 1), ("hold", "mid"): (1, -1)}
        s = B.hot_short(0, False, False, real)
        self.assertIn("按 bid 为“{{hot.pool.bid.v}}”", s)
        self.assertIn("按合约加权、只用不同到期够多的名字都不满足", s)
        self.assertIn("合并组 bid 由“{{hot.pool.bid.v}}”变为“{{hot.pool.v2.bid.v}}”", s)
        self.assertIn("持仓组 mid 由“{{hot.hold.mid.v}}”变为“{{hot.hold.v2.mid.v}}”", s)
        self.assertIn("合并组 mid（“{{hot.pool.v2.mid.v}}”）不变", s)
        self.assertNotIn("都不稳", s)
        s2 = B.hot_short(1, True, False, same)
        self.assertIn("只用不同到期够多的名字都不满足", s2)
        self.assertNotIn("按 bid", s2)
        self.assertNotIn("按合约加权", s2)
        self.assertIn("判定不变", s2)
        self.assertIn("都成立", B.hot_short(1, True, True, same))
        self.assertIn("判定不变", B.v2_changes(same))
        self.assertIn("低于对冲成本", B.box_rich(-1, "x"))
        self.assertIn("每次约亏", B.box_rich(-1, "x"))
        self.assertIn("没有可靠差别", B.box_rich(0, "x"))
        self.assertNotIn("亏", B.box_rich(0, "x"))
        self.assertIn("高于对冲成本", B.box_rich(1, "x"))

    def test_a4_timing_flips(self):
        order = ["pre05", "pre615", "post15", "pre16"]
        mid = {"pre05": 0, "pre615": 0, "pre16": -1, "post15": 0}
        bid = {k: -1 for k in order}
        hold = {"pre05": (1, 0), "pre615": (1, 0), "pre16": (-1, -1), "post15": (-1, 0)}
        s = B.a4_timing(mid, bid, order, hold, [])
        self.assertIn("相对最高的是“{{a4b.pre05.bin}}”开仓（{{a4b.pre05.pool.mid}}）", s)
        self.assertIn("最低的是“{{a4b.pre16.bin}}”", s)
        self.assertNotIn("贵", s)
        s1 = B.a4_timing(mid, bid, order, hold, ["pre615"])
        self.assertNotIn("相对最高的是", s1)
        self.assertIn("“{{a4b.pre05.bin}}”（{{a4b.pre05.pool.mid}}）、“{{a4b.pre615.bin}}”（{{a4b.pre615.pool.mid}}）开仓最高", s1)
        self.assertIn("分不出哪一档相对最高", s1)
        self.assertIn("最低的是“{{a4b.pre16.bin}}”", s1)
        sa = B.a4_timing(mid, bid, order, hold, order[1:])
        self.assertIn("从高到低依次是", sa)
        self.assertIn("[{{a4b.pre05.pool.mid.lo}}, {{a4b.pre05.pool.mid.hi}}]", sa)
        self.assertNotIn("最低的是", sa)
        self.assertIn("“{{a4b.pre16.bin}}”的 CI 在 0 之下", s)
        self.assertIn("没有一档可靠为正", s)
        self.assertIn("CI 都含 0", s)
        s2 = B.a4_timing(dict(mid, pre05=1), dict(bid, pre05=1), order, dict(hold, pre05=(1, 1)), [])
        self.assertIn("“{{a4b.pre05.bin}}”的 CI 在 0 之上", s2)
        self.assertIn("“{{a4b.pre05.bin}}”可靠为正", s2)
        self.assertIn("其中“{{a4b.pre05.bin}}”的 CI 在 0 之上", s2)
        s3 = B.a4_timing(mid, bid, order, {k: (-1, 0) for k in order}, [])
        self.assertNotIn("持仓组", s3)

    def test_box_timing_flips(self):
        self.assertIn("弱而一致", B.box_timing(0, 9, 12, [-0.003, 0.0003]))
        self.assertIn("没有一致的相关", B.box_timing(0, 2, 12, [-0.003, 0.0003]))
        self.assertIn("与只用训练期平均差不多", B.box_timing(0, 9, 12, [-0.003, 0.0003]))
        self.assertNotIn("差不多", B.box_timing(0, 9, 12, [0.05, 0.0003]))
        self.assertIn("有成立的", B.box_timing(1, 9, 12, [0.0, 0.0]))

    def test_t3_pattern_and_direction_flip(self):
        near_far = {"[0,5%)": 1, "[5,10%)": 1, "[10,15%)": -1, "[15,25%)": -1, "[25,40%]": -1}
        self.assertIn("K 贴近现价（[0,5%)、[5,10%)）时点估计偏向卖 call", B.t3_pattern(near_far))
        mixed = {"[0,5%)": -1, "[5,10%)": 1, "[10,15%)": -1, "[15,25%)": 1, "[25,40%]": -1}
        self.assertIn("点估计偏向卖 call 的虚值档：[5,10%)、[15,25%)", B.t3_pattern(mixed))
        self.assertIn("方向暴露", B.dir_read(-0.03, 0.03))
        self.assertIn("不随股价方向反号", B.dir_read(0.01, 0.03))
        self.assertIn("不是可靠优势", B.box_t3(0, "p", True))
        self.assertIn("没有可靠差别", B.box_t3(0, "p", True))
        self.assertNotIn("没有可靠差别", B.box_t3(1, "p", False))
        self.assertNotIn("不是可靠优势", B.box_t3(1, "p", False))
        self.assertIn("方向暴露", B.default_reason3(True))
        self.assertNotIn("方向暴露", B.default_reason3(False))

    def test_now_tool_flip(self):
        self.assertIn("只会给出“不操作”", B.box_now(-1.2, -0.3))
        self.assertIn("须逐张评分", B.box_now(-1.2, 0.1))
        self.assertIn("不需要运行", B.tool_use(-1.2, -0.3))
        self.assertIn("refit_share.py --fit-year", B.tool_use(-1.2, -0.3))
        self.assertIn("不要只看两个 ŷ 上界", B.tool_use(-1.2, -0.3))
        self.assertNotIn("不需要运行", B.tool_use(0.2, -0.3))

    def test_refit_now_flip(self):
        self.assertIn("预测 T1_bid > 0 的也是 {{oos.pos}} 张", B.refit_now(0, 0, 0))
        self.assertIn("都没进本股前", B.refit_now(0, 0, 3))
        self.assertIn("须重看", B.refit_now(2, 0, 3))
        self.assertIn("须重看", B.refit_now(0, 1, 1))

    def test_t3_names_flip(self):
        s = B.t3_names(5, 5, 4, True)
        self.assertIn("以上是未校正的计数", s)
        self.assertNotIn("没有校正", s)
        self.assertIn("方向暴露", s)
        self.assertIn("{{t3n.in.cc.near}}", s)
        self.assertNotIn("方向暴露", B.t3_names(5, 5, 4, False))
        self.assertNotIn("方向暴露", B.t3_names(5, 5, 0, True))
        self.assertNotIn("不能据此", B.t3_names(0, 0, 0, True))

    def test_t3_names_holm(self):
        # 名字层面 Holm：按 holm_status 报通过的格，方向与历史短的名字随数据变化
        cc = [(0, "36–52", 1), (1, "21–35", 1)]
        s = B.t3_names(5, 5, 4, True, cc, 0, "FORM")
        self.assertIn("{{t3nh0.level}}", s)
        self.assertIn("{{t3nh1}}", s)
        self.assertIn("方向都是 CC", s)
        self.assertIn("{{t3nh.short.names}}", s)
        self.assertNotIn("近阈值", s)
        self.assertIn("方向都是 LMT", B.t3_names(5, 5, 4, True, [(0, "36–52", -1)]))
        self.assertIn("{{t3nh.lmt}}", B.t3_names(5, 5, 4, True, [(0, "36–52", -1), (1, "21–35", 1)]))
        self.assertIn("{{t3nh.near}}", B.t3_names(5, 5, 4, True, cc, 2))
        self.assertNotIn("历史短", B.t3_names(5, 5, 4, True, cc, 0, ""))
        self.assertIn("不能据此", B.t3_names(0, 0, 0, True, cc))
        self.assertIn("没有一格", B.t3_names_short(0, 0))
        self.assertIn("{{t3nh.short}}", B.t3_names_short(5, 3))
        self.assertNotIn("历史短", B.t3_names_short(5, 0))


    def test_path_flips(self):
        self.assertIn("MU（{{path.MU.spos}}/{{path.MU.sn}}", B.path_split(["MU"]))
        self.assertIn("没有名字", B.path_split([]))
        r = B.path_rule([("MU", "本股模型"), ("MRVL", "借用同业模型")], [-0.003, 0.0003])
        self.assertIn("MU 用本股模型，条件 (a) 只看模型预测", r)
        self.assertIn("MRVL 用借用同业模型", r)
        self.assertIn("R² 约为 0", r)
        self.assertNotIn("借用同业模型，条件", B.path_rule([("MU", "本股模型")], [-0.003, 0.0003]))
        self.assertNotIn("R² 约为 0", B.path_rule([("MU", "本股模型")], [0.2, 0.0003]))
        self.assertEqual(B.path_rule([], [0, 0]), "")
        self.assertTrue(B.path_decide(["MU"]).startswith("6. **是否据价格路径放行。**"))
        self.assertEqual(B.path_decide([]), "")
        self.assertIn("目前的例子：MU", B.path_guide(["MU"]))
        self.assertNotIn("目前的例子", B.path_guide([]))
        self.assertIn("T3", B.path_guide([]))
        self.assertIn("没有分歧", B.box_path([]))
        self.assertIn("在 MU 上与模型不一致", B.box_path(["MU"]))

    def test_capacity_flips(self):
        self.assertIn("容量都够", B.box_cap(716, 716, ["INTC"]))
        c = B.box_cap(90, 716, ["INTC", "MU"])
        self.assertIn("INTC {{cap.INTC.ok}}/{{cap.INTC.n}}、MU {{cap.MU.ok}}", c)
        self.assertIn("{{asof}}", c)
        self.assertIn("不是缺失", B.oi_read(0, 0.29, 0.25))
        self.assertIn("持仓量未知", B.oi_read(3, 0.29, 0.25))
        self.assertIn("不是缺值造成的", B.oi_read(0, 0.29, 0.25))
        self.assertIn("有合约容量够", B.oi_read(0, 0.2, 0.25))

    def test_a2x_list_flip(self):
        rows = [("G4_pct", "H2", "G4 模型溢价高", 1), ("G3_inc_pct", "探索", "G3 含事件版本", 1),
                ("G8_ret5_pct", "探索", "G8 过去 5 日收益", -1), ("G8_ret21_pct", "探索", "G8 过去 21 日收益", -1),
                ("G10_pct", "探索", "G10 SPY 30 天 IV", 1)]
        s = B.a2x_list(rows)
        self.assertIn("为正的是 H2、G3（含事件版本）、G10", s)
        self.assertIn("为负的是 G8 的两个版本", s)
        self.assertEqual(B.a2x_list([]), "没有")
        self.assertNotIn("为负", B.a2x_list(rows[:2]))

    def test_tercile_flip(self):
        self.assertIn("两端都亏", B.tercile_read(-4, 2, -5))
        self.assertNotIn("两端都亏", B.tercile_read(-4, 2, 3))

    def test_wording_checks(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.md"
            p.write_text("# 标题\n\n## 4. 当期（示例，已过期）\n\nT4 很高。\n这张 call 贵。\nA1 这格贵。\n“贵”可以。\n最贵的地方。\n", encoding="utf-8")
            res = V.wording_checks(V.Document(p))
            bad = [m for ok, m in res if not ok]
            self.assertTrue(any("T4" in m for m in bad))
            self.assertEqual(sum("贵" in m for m in bad), 1)


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.doc, cls.reg, cls.out = d / "doc.md", d / "reg.md", d / "vs.json"
        B.main(["--out-doc", str(cls.doc), "--out-reg", str(cls.reg)])
        cls.text = cls.doc.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_verify(self, text):
        p = Path(self.tmp.name) / "mut.md"
        p.write_text(text, encoding="utf-8")
        return V.main(["--doc", str(p), "--registry", str(self.reg), "--out", str(self.out)])

    def test_t3_names_holm_matches_matrix(self):
        # 文档里名字层面 Holm 通过的格数，与 t3_matrix 的 holm_status 直接计数一致
        t = pd.read_csv(ROOT / B.T3M)
        holds = B.json_value(B.MANP, ["parameters", "names", "持仓组"])
        n = t[(t.family == "名字层面") & t.level.isin(holds) & t.dte_bin.isin(["21–35", "36–52"]) & (t.holm_status == "满足")]
        self.assertIn(f"有 {len(n)} 格通过 Holm 校正", self.text)
        self.assertIn(f"通过 Holm 的 {len(n)} 格", self.text)

    def test_clean_passes(self):
        self.assertEqual(self.run_verify(self.text), 0)

    def test_changed_number_fails(self):
        self.assertIn("−2.57 [−5.25, +0.41]", self.text)
        self.assertEqual(self.run_verify(self.text.replace("−2.57 [−5.25, +0.41]", "−2.58 [−5.25, +0.41]", 1)), 1)

    def test_unregistered_number_fails(self):
        self.assertEqual(self.run_verify(self.text.replace("你的问题换了", "你的问题换了 37 次", 1)), 1)

    def test_placeholder_fails(self):
        self.assertEqual(self.run_verify(self.text + "\n{{x}}\n"), 1)

    def test_bad_path_fails(self):
        self.assertEqual(self.run_verify(self.text + "\n`research/cc14/rich/no_such_file.csv`\n"), 1)

    def test_swap_fails(self):
        a, b = "合并 2.41、持仓组 3.29", "合并 3.29、持仓组 2.41"
        self.assertIn(a, self.text)
        self.assertEqual(self.run_verify(self.text.replace(a, b, 1)), 1)

    def test_t4_alone_fails(self):
        self.assertEqual(self.run_verify(self.text + "\nT4 很高。\n"), 1)

    def test_unquoted_gui_fails(self):
        self.assertEqual(self.run_verify(self.text + "\n这些期权很贵。\n"), 1)

    def test_bare_section6_wording_fails(self):
        self.assertIn("措辞条件（规格 §6）", self.text)
        self.assertEqual(self.run_verify(self.text + "\n满足 §6 措辞条件的格。\n"), 1)

    def test_dash_fails(self):
        self.assertEqual(self.run_verify(self.text + "\n结论——不卖。\n"), 1)

    def test_project_doc_is_generated(self):
        proj = ROOT / "research" / "STRATEGY_CC14_RICH.md"
        self.assertTrue(proj.exists(), "项目中还没有生成文档")
        self.assertEqual(proj.read_text(encoding="utf-8"), self.text, "项目文档与现场重新生成的结果不同（被手改或输入已变）")


class TestIndependence(unittest.TestCase):
    def test_verifier_does_not_import_builder(self):
        src = (ROOT / "src" / "cc14" / "rich" / "verify_rich_doc.py").read_text(encoding="utf-8")
        self.assertNotIn("import build_doc", src)
        self.assertNotIn("from build_doc", src)


def _write_manifest(result):
    files = ["src/cc14/rich/doc/build_doc.py", "src/cc14/rich/doc/template.md", "src/cc14/rich/doc/refit_share.py",
             "src/cc14/rich/verify_rich_doc.py", "src/cc14/rich/doc/tests/test_build_doc.py"]
    m = {"script": "src/cc14/rich/doc/tests/test_build_doc.py", "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors), "skipped": len(result.skipped),
         "ok": result.wasSuccessful(),
         "inputs_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files}}
    (HERE / "test_run_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=1).run(suite)
    _write_manifest(res)
    sys.exit(0 if res.wasSuccessful() else 1)
