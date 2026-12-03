"""cc14 策略文档生成与核对的单元测试（可直接作为脚本运行）。

覆盖：
- 生成脚本与核对脚本的格式键、筛选条件、聚合各自实现，结果须逐字一致；
- 数字边界匹配（“4”不命中“14”）与未登记数字检查（允许清单与登记写法互不拆坏）；
- 带正负号的格式：非零值舍入为 0 时保留符号并加位小数（CI 端点 +0.04% 不能写成 0.0%）；
- 端到端：生成到临时目录后核对通过；改一个数字、塞一个未登记数字、留一个占位符、删一个路径、同一句或同一格内两个数字互换位置、
  改单位（bp 改 %）、删限定词（“年化”），核对都须失败；
- 拆分名字的 μ*：决策卡给出每条腿的 μ* 与整单门槛（各腿最小），放弃条件按整单门槛；
- 不卖名字的底价句：只有 ask 也低于底价时才写“bid 到 ask 之间任何价格”；
- 表 3.4 的组名写明剔除规则，并给出含全部名字的结果；
- 须拆分的名字：合计按拆分后的下单腿，决策卡有每条腿的底价与阈值表；不卖名字的卡片称“参考合约”；
- 项目中的 research/STRATEGY_CC14.md 与现场重新生成的结果逐字相同（没有手改）；
- 新增的格式键（cn、gate、grade、selst）、运算（rdiff、maxdev1、m1、gt、lt）与派生量（engine、engine_names、hstress、set_ex、
  bt_fund、margin_names、cmp_names）在生成脚本与核对脚本中各自实现，结果须一致；派生量先复现上游 CSV 的值；
- 期限匹配的组合压力不超过各名字单独压力之和（各集合）；
- 不卖名字的决策卡不出底价表、挂价、分批与阈值表；§0 有汇总表、漂移判断表、四选项表、第 0 与第 6 项决定、术语；
  文档中没有规格章节号（§11 以上、§9.0）、没有 pending 等英文状态词、没有 ASCII 单引号对、没有“回归期”；
- 本轮修订：远虚值证据（发现四、表 3.10 到 3.13）、σ 放大的单侧主口径与双侧对照、σ 偏低一侧的 PIT 精度、A 层策略层结果、
  对数与算术口径的标注、INTC 整单口径、R0 与期限窗口两项决定、运行周期一节、机器标签译成中文（格式键 tier、mukey、capb、tick、evnote）；
  新派生量（engine 的 wmean 与 sigma_vars、engine_names 的 legs、bt_fund 的 need_ci、trades_stat）两脚本结果一致。
- 复核意见：两项放大（σ 单侧放大与跳空方差比）在全部候选中按用户规则与压力步骤重新筛选（rescreen、rescreen_names），
  先逐名逐 σ 变体复现 sensitivity.csv 的选约；§0.5 第 3 项“没有可以卖的合约”须以重新筛选为据；候选 σ 上界写明定义。
- 第二轮复核：最小变动价位规则（余量 E[X] − δ·S 不足卖价上一个最小变动价位记为约为 0，不算仍更划算；engine 的 margin_usd、tick_usd、cls，
  engine_names 的 tick_rule 与 zero，rescreen 的 tick_rule 与 budget_scale，rescreen_elig）；底价表的 σ 放大一列（pmin，先复现 pmin_tables.csv）；
  整单各腿的 IV/σ_P 与 P(被行权)（order_stat）；表 0.3 的最小 μ* 与仍更划算的名字数（set_stat）；格式键 fav3、mgn。两脚本各自实现，结果须一致；
  内容上：§0.1 第 8 项合并各研究建议、§0.5 第 1 项选项 (a) 在第 3 项下的结论与基金层面 CI、§1 与 §9 的税、§6.1 与 §8 的计算器口径、§9 第 15 项。

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/doc/tests/test_build_doc.py
  或 python3 -W ignore -m unittest discover -s src/cc14/doc/tests -v
作为脚本运行时另写 src/cc14/doc/tests/test_run_manifest.json（测试结果、时间、输入 sha256）。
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
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # src/cc14/doc
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))      # src/cc14

import build_doc as B          # noqa: E402
import verify_cc14_doc as V    # noqa: E402

SAMPLE = [0.0, -0.0, -0.0000001, 0.004999, -0.004999, 0.1234567, -0.1234567, 1234.5678, -98765.4321, 1.0, 12.3456, -0.61,
          0.000407, -0.000407, 0.0004, 1e-12, -1e-12, 0.00005, 0.0000999]


class TestFormats(unittest.TestCase):
    def test_numeric_formats_agree(self):
        keys = [k for k in B.FMTS if re.fullmatch(r"s?[fpq]\d", k)] + ["i"]
        for k in keys:
            for v in SAMPLE:
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), f"{k} {v}")

    def test_text_formats_agree(self):
        for k, vals in {"raw": ["abc", 3], "date": ["2026-09-25 00:00:00"], "yn": [True, False, "True", "x"],
                        "conf": [True, False], "k": [170.0, 1400.0, 92.5], "argv": [["--a", 1, "b"]], "hz": ["1y", "3y"],
                        "ci0": [1, -1, 0], "blocks": ["NBIS:7;CBRS:1", "CBRS:0"]}.items():
            for v in vals:
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), f"{k} {v}")

    def test_minus_and_zero(self):
        self.assertEqual(B.FMTS["sp2"][0](-0.00001), "−0.001%")        # 非零值舍入为 0 时加位小数、保留符号
        self.assertEqual(B.FMTS["sp1"][0](0.000407), "+0.04%")         # INTC 剔除 2025–26 的 CI 下界
        self.assertEqual(B.FMTS["sp1"][0](0.0), "0.0%")                # 真正的 0 不带符号
        self.assertEqual(B.FMTS["sf2"][0](-1e-12), "−0.000000")        # 加满 4 位仍为 0：保留符号
        self.assertEqual(B.FMTS["f2"][0](-0.001), "0.00")              # 不带符号的格式照旧
        self.assertEqual(B.FMTS["sp2"][0](-0.1234), "−12.34%")         # 负号用 U+2212
        self.assertEqual(B.FMTS["sp2"][0](0.1234), "+12.34%")
        self.assertEqual(B.FMTS["f0"][0](1234567.4), "1,234,567")


class TestSelectAgree(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame({"t": ["A", "B", "C", "D"], "x": [1.0, 2.5, None, -3.0], "flag": [True, False, True, False],
                                "s": ["限额下达不到 20%", "不卖", "限额下达不到 20%", "卖"], "k": [10, 20, 30, 40]})
        B._CSV["__t.csv"] = self.df
        V._CSV["__t.csv"] = self.df

    def tearDown(self):
        B._CSV.pop("__t.csv", None)
        V._CSV.pop("__t.csv", None)

    def test_specs(self):
        specs = [({"t": "B"}, "x", None), ({"flag": True}, "t", "list"), ({"x": {"gt": 0}}, "t", "count"), ({"t": ["A", "D"]}, "x", "sum"),
                 ({"s": {"startswith": "限额"}}, "t", "list"), ({}, "t", "argmax:x"), ({}, "t", "argmin:k"), ({"k": 30}, "s", None),
                 ({"x": {"notna": True}}, "x", "min"), ({"s": "卖"}, "t", "count"), ({"t": "Z"}, "t", "count"), ({}, "k", "median")]
        for w, col, agg in specs:
            b = B.csv_value("__t.csv", w, col, agg)
            v = V.value_of({"kind": "csv", "file": "__t.csv", "where": w, "col": col, "agg": agg})
            self.assertEqual(b, v, f"{w} {col} {agg}")

    def test_ci0_calc_agrees(self):
        for lo, hi, exp in [(0.1, 2.5, 1), (-3.0, -0.1, -1), (-3.0, 2.5, 0), (0.0, 2.5, 0)]:
            df = pd.DataFrame({"t": ["A"], "lo": [lo], "hi": [hi]})
            B._CSV["__c.csv"] = df
            V._CSV["__c.csv"] = df
            spec = {"kind": "calc", "op": "ci0", "a": {"kind": "csv", "file": "__c.csv", "where": {"t": "A"}, "col": "lo", "agg": None},
                    "b": {"kind": "csv", "file": "__c.csv", "where": {"t": "A"}, "col": "hi", "agg": None}}
            self.assertEqual(B.spec_value(spec), exp)
            self.assertEqual(V.value_of(spec), exp)
        B._CSV.pop("__c.csv", None)
        V._CSV.pop("__c.csv", None)

    def test_single_row_required(self):
        with self.assertRaises(KeyError):
            B.csv_value("__t.csv", {"flag": True}, "t")
        with self.assertRaises(KeyError):
            V.value_of({"kind": "csv", "file": "__t.csv", "where": {"flag": True}, "col": "t", "agg": None})

    def test_empty_value_rejected(self):
        with self.assertRaises(ValueError):
            B.csv_value("__t.csv", {"t": "C"}, "x")


class TestNewFormatsAndOps(unittest.TestCase):
    def test_new_text_formats_agree(self):
        for k, vals in {"cn": ["历史数据不支持'高估时卖 call 会更好'", "按 §11.7 把限价设为 p_floor；§11.5：查看", "无历史期权数据（§13.1）",
                               "仅作模型校准样本（§13.1，不单独出结论）", "x = 10%、T = 21：BE 月化 23.09%，不可达", "（§9.0 G2）"],
                        "gate": ["G1 pending；G5 pending", "不可执行（闸门 G1、G5 未过：pending）", "pass", "fail", "not_applicable"],
                        "grade": ["有且 CI 不含 0（为负）", "有但 CI 跨 0", "样本不足", "无"],
                        "selst": ["no_sell", "below_20pct", "ok"]}.items():
            for v in vals:
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), f"{k} {v}")
        self.assertEqual(B.FMTS["cn"][0]("a'b'c"), "a“b”c")
        self.assertEqual(B.FMTS["gate"][0]("G1 pending"), "G1 待确认")
        self.assertNotIn("§13.1", B.FMTS["cn"][0]("仅作模型校准样本（§13.1，不单独出结论）"))

    def test_label_formats_agree(self):
        """机器标签译成中文的格式键：tier、mukey、capb、tick、evnote。"""
        for k, vals in {"tier": ["A", "B", "C", "none"], "mukey": ["mu0", "mu1", "mu2", "mu4"], "capb": ["OI", "volume", "batch", "压力"],
                        "tick": ["penny", "nonpenny"],
                        "evnote": ["declared；0.06 USD/股", "estimated；0.15 USD/股", "会议 October 27-28，第二天 14:00 ET 声明", "感恩节 Thanksgiving",
                                   "新年 New Year's Day", "合规未确认（§9.0 G2）", "规则推得并与链文件核对"]}.items():
            for v in vals:
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), f"{k} {v}")
        self.assertEqual(B.FMTS["tier"][0]("none"), "无持仓")
        self.assertEqual(B.FMTS["mukey"][0]("mu2"), "μ2")
        self.assertEqual(B.FMTS["capb"][0]("batch"), "分批可完成量")
        self.assertEqual(B.FMTS["evnote"][0]("estimated；0.15 USD/股"), "0.15 美元/股")
        self.assertEqual(B.FMTS["evnote"][0]("会议 October 27-28，第二天 14:00 ET 声明"), "会议 10 月 27 日到 28 日，第二天 14:00 ET 声明")
        self.assertEqual(B.FMTS["evnote"][0]("感恩节 Thanksgiving"), "感恩节")

    def test_new_calc_ops_agree(self):
        df = pd.DataFrame({"t": ["A"], "a": [0.864], "b": [1.111]})
        B._CSV["__o.csv"] = df
        V._CSV["__o.csv"] = df
        a = {"kind": "csv", "file": "__o.csv", "where": {"t": "A"}, "col": "a", "agg": None}
        b = {"kind": "csv", "file": "__o.csv", "where": {"t": "A"}, "col": "b", "agg": None}
        for op in ["rdiff", "maxdev1", "m1", "gt", "lt", "div", "mul"]:
            spec = {"kind": "calc", "op": op, "a": a, "b": b}
            self.assertEqual(B.spec_value(spec), V.value_of(spec), op)
        nested = {"kind": "calc", "op": "mul", "a": {"kind": "calc", "op": "div", "a": a, "b": b}, "b": b}
        self.assertAlmostEqual(B.spec_value(nested), V.value_of(nested), places=15)
        self.assertAlmostEqual(B.spec_value({"kind": "calc", "op": "maxdev1", "a": a, "b": b}), 0.136, places=12)
        B._CSV.pop("__o.csv", None)
        V._CSV.pop("__o.csv", None)


class TestDerived(unittest.TestCase):
    """派生量：生成脚本与核对脚本各自实现，结果一致；并检查经济含义上的不变量。"""

    @classmethod
    def setUpClass(cls):
        cls.fin = B.fin_names()

    def _same(self, spec, tol=1e-12):
        b, v = B.spec_value(spec), V.value_of(spec)
        if isinstance(b, str):
            self.assertEqual(b, v, spec)
        else:
            self.assertAlmostEqual(float(b), float(v), delta=tol * max(1.0, abs(float(b))), msg=str(spec))
        return b

    def test_engine_reproduces_and_agrees(self):
        for tk in self.fin:
            ct = str(B.val(B.DEC, {"ticker": tk}, "contract"))
            base = self._same(B.eng(tk, [ct], "ex_pct"))
            self.assertAlmostEqual(base, float(B.val(B.DEC, {"ticker": tk}, "ex_A_base_pct")), places=9)     # 不改输入时复现筛选结果
            self._same(B.eng(tk, [ct], "ex_pct", B.SIGADJ))
            self._same(B.eng(tk, [ct], "ex_pct", B.SIGADJ, True))
            self._same(B.eng(tk, [ct], "ex_frac", B.SIGADJ))
            ms = self._same(B.eng(tk, [ct], "mu_star"), tol=1e-9)
            self.assertAlmostEqual(ms, float(B.val(B.DEC, {"ticker": tk}, "mu_star_A")), places=6)
        for tk in self.fin:
            cts = B.fin_contracts(tk)
            if len(cts) > 1:
                self._same(B.eng(tk, cts, "mu_star", B.SIGADJ, agg="min"), tol=1e-9)

    def test_engine_names_agree(self):
        for sign in ["neg", "pos"]:
            for jv in [None, B.JVR]:
                self._same(B.dv("engine_names", tickers=self.fin, sigma_var=B.SIGADJ, jump_var_ratio=jv, sign=sign))

    def test_portfolio_derived_agree_and_bounded(self):
        ps = pd.read_csv(ROOT / B.PSTR)
        for s_ in ["final_limited", "final_split", "option_a_all20", "user_top_20", "max_yield_20"]:
            usd = self._same(B.dv("hstress", set=s_, out="loss_usd"), tol=1e-10)
            self._same(B.dv("hstress", set=s_, out="loss_bp"), tol=1e-10)
            self._same(B.dv("hstress", set=s_, out="pct_set_d11"), tol=1e-10)
            solo = float(ps[(ps.set == s_) & (ps.scope == "portfolio")].standalone_stress_usd.iloc[0])
            self.assertLessEqual(usd, solo + 1e-6, s_)          # 期限匹配时组合损失不超过单名压力之和
        for s_ in ["final_split", "option_a_all20"]:
            for mu in ["base", "mu4"]:
                self._same(B.dv("set_ex", set=s_, mu=mu))
            self._same(B.dv("bt_fund", set=s_))
        dec = pd.read_csv(ROOT / B.DEC)
        fin = dec[(dec.tier.isin(["A", "B"])) & (dec.contract_kind == "终选")]
        self.assertAlmostEqual(B.spec_value(B.dv("set_ex", set="final_split", mu="base")), fin.split_ex_A_base_bp_ann.sum(), places=9)

    def test_name_lists_agree(self):
        pw = {"sigma": "sel", "sequence": "offset0", "level": "group", "who": "holding", "subset": "nocross"}
        th = B.ck("maxdev1", B.cs(B.CPIT, pw, "sd_z_lo"), B.cs(B.CPIT, pw, "sd_z_hi"))
        for below in [True, False]:
            self._same(B.dv("margin_names", tickers=self.fin, threshold=th, below=below))
        for a in ["ret_21d_ann_log", "ret_252d_ann_log"]:
            self._same(B.dv("cmp_names", file=B.DEC, tickers=self.fin, a=a, b="mu_star_A", op="gt"))


class TestRevisionDerived(unittest.TestCase):
    """本轮新增的派生量：按张数加权与 σ 变体取最小（engine）、整单口径的名单（engine_names 的 legs）、
    回测参照不计没有 CI 的名字（bt_fund 的 need_ci）、回测逐笔成交的统计（trades_stat）。两脚本各自实现，结果须一致。"""

    @classmethod
    def setUpClass(cls):
        cls.fin = B.fin_names()
        cls.split = [t for t in cls.fin if len(B.split_legs(t))]

    def _same(self, spec, tol=1e-12):
        b, v = B.spec_value(spec), V.value_of(spec)
        if isinstance(b, str):
            self.assertEqual(b, v, spec)
        else:
            self.assertAlmostEqual(float(b), float(v), delta=tol * max(1.0, abs(float(b))), msg=str(spec))
        return b

    def test_wmean_and_sigma_vars(self):
        for tk in self.split:
            cts = B.fin_contracts(tk)
            for jump in [False, True]:
                spec = B.dv("engine", ticker=tk, contracts=cts, sigma_var=B.SIGADJ, jump_var_ratio=B.JVR if jump else None, out="ex_pct",
                            agg="wmean", weights=B.leg_weights(tk))
                got = self._same(spec)
                legs = B.split_legs(tk)
                one = [B.spec_value(B.eng(tk, [c], "ex_pct", B.SIGADJ, jump)) for c in cts]
                self.assertAlmostEqual(got, sum(a * n for a, n in zip(one, legs.n_contracts)) / legs.n_contracts.sum(), places=12)
                self.assertGreaterEqual(got, min(one) - 1e-12)
        for tk in self.fin:
            cts = B.fin_contracts(tk)
            rin = pd.read_csv(ROOT / B.INP).set_index("ticker").loc[tk]
            h = B._hkey(B._cand(tk, cts[0]))
            svs = [v for v in B.SIG_CANDS if B.isnum(rin.get(f"{v}_{h}", float("nan")))]
            lo = self._same(B.dv("engine", ticker=tk, contracts=cts, sigma_vars=svs, out="ex_pct", agg="min"), tol=1e-10)
            for sv in svs:      # 最小值不大于任何一个 σ 变体下的值
                self.assertLessEqual(lo, min(B.spec_value(B.eng(tk, [c], "ex_pct", sv)) for c in cts) + 1e-12)

    def test_engine_names_whole_order(self):
        lm = B.legs_map(self.fin)
        for jv in [None, B.JVR]:
            neg = self._same(B.dv("engine_names", tickers=self.fin, sigma_var=B.SIGADJ, jump_var_ratio=jv, sign="neg", legs=lm))
            pos = self._same(B.dv("engine_names", tickers=self.fin, sigma_var=B.SIGADJ, jump_var_ratio=jv, sign="pos", legs=lm))
            self.assertFalse(set(neg.split("、")) & set(pos.split("、")) - {"无"})
            for tk in self.split:        # 拆分名字：有一条腿为负就算为负
                legs_neg = any(B.spec_value(B.eng(tk, [c], "ex_pct", B.SIGADJ, jv is not None)) < 0 for c in lm[tk])
                self.assertEqual(tk in neg.split("、"), legs_neg, tk)

    def test_rescreen_reproduces_screen_and_agrees(self):
        """两项放大的重新筛选：同一函数在不放大跳空时须逐名、逐 σ 变体复现 sensitivity.csv 的选约（状态、合约、更划算且过滤通过的个数）；
        两脚本结果一致；叠加跳空后更划算的合约只会减少。"""
        sn = pd.read_csv(ROOT / B.SENS)
        n = 0
        for tk in B.AB:
            for v in B.SIG_CANDS + ["sigma_IV30ex"]:
                r = sn[(sn.variant == v) & (sn.ticker == tk)]
                if not len(r):
                    continue
                r = r.iloc[0]
                got = B._rescreen_raw(tk, v, None)
                want = r.select_contract if isinstance(r.select_contract, str) else None
                self.assertEqual((got["status"], got["pick"], got["n_eligible"]), (r.select_status, want, int(r.n_eligible)), (tk, v))
                n += 1
        self.assertGreater(n, 50)
        jn = B.joint_names()
        for sign in ["sell", "none"]:
            self._same(B.dv("rescreen_names", tickers=jn, sigma_var=B.SIGADJ, jump_var_ratio=B.JVR, sign=sign))
        jv = B.spec_value(B.JVR)
        for tk in jn:
            for out in ["status", "n", "n_eligible"]:
                self._same(B.dv("rescreen", ticker=tk, sigma_var=B.SIGADJ, jump_var_ratio=B.JVR, out=out))
            if B._rescreen_raw(tk, B.SIGADJ, jv)["pick"] is not None:
                for out in ["contract", "ex_pct"]:
                    self._same(B.dv("rescreen", ticker=tk, sigma_var=B.SIGADJ, jump_var_ratio=B.JVR, out=out))
            self.assertLessEqual(B._rescreen_raw(tk, B.SIGADJ, jv)["n_eligible"], B._rescreen_raw(tk, B.SIGADJ, None)["n_eligible"], tk)

    def test_one_sided_sigma_never_below_sigma_p(self):
        inp = pd.read_csv(ROOT / B.INP)
        for h in ["h21", "h42"]:
            ok = inp[f"{B.SIGADJ}_{h}"].notna()
            self.assertTrue((inp.loc[ok, f"{B.SIGADJ}_{h}"] >= inp.loc[ok, f"sigma_P_{h}"] - 1e-12).all(), h)

    def test_bt_fund_need_ci(self):
        be = pd.read_csv(ROOT / B.BTE).set_index("ticker")
        st = pd.read_csv(ROOT / B.STL).set_index("ticker")
        ps = pd.read_csv(ROOT / B.PSTR)
        for s_ in ["final_split", "option_a_all20"]:
            a = self._same(B.dv("bt_fund", set=s_))
            b = self._same(B.dv("bt_fund", set=s_, need_ci=True))
            rows = ps[(ps.set == s_) & (ps.scope == "name")]
            drop = sum(float(be.loc[t, "bt_all_fund_bp_per_year"]) * float(g.n_contracts.sum()) / float(st.loc[t, "n20"])
                       for t, g in rows.groupby("ticker") if B.isnum(be.loc[t, "bt_all_fund_bp_per_year"]) and not B.isnum(be.loc[t, "bt_all_fund_bp_lo"]))
            self.assertAlmostEqual(a - b, drop, places=10)

    def test_trades_stat(self):
        tw = {"strategy": "M-μ1[sel]", "role": ["A层", "校准样本"], "excluded": False}
        for stat, extra in [("median", {}), ("mean", {}), ("count", {}), ("share_ge", {"x": 0.25}), ("n_offsets", {}), ("per_offset", {}), ("n_unique", {})]:
            self._same(B.dv("trades_stat", file=B.TRADES, where=tw, col="moneyness", stat=stat, **extra))
        t = pd.read_parquet(ROOT / B.TRADES)
        t = t[(t.strategy == "M-μ1[sel]") & t.role.isin(["A层", "校准样本"]) & ~t.excluded]
        # 每相位笔数 = 合计 ÷ 相位数；不同合约数不超过合计、不低于每相位的最大笔数
        n, k = len(t), t.offset.nunique()
        self.assertAlmostEqual(B.spec_value(B.dv("trades_stat", file=B.TRADES, where=tw, col="moneyness", stat="per_offset")), n / k)
        nu = B.spec_value(B.dv("trades_stat", file=B.TRADES, where=tw, col="moneyness", stat="n_unique"))
        self.assertTrue(t.groupby("offset").size().max() <= nu <= n)
        self.assertEqual(sorted(t.ticker.unique()), sorted(str(pd.read_csv(ROOT / B.BTP).query("strategy == 'M-μ1[sel]' and group == '持仓组' and period == 'all'").names.iloc[0]).split()))


class TestTickRuleDerived(unittest.TestCase):
    """第二轮复核新增的派生量：两脚本各自实现，结果须一致；并检查经济含义上的不变量。"""

    @classmethod
    def setUpClass(cls):
        cls.fin = B.fin_names()
        cls.orders = {t: B.fin_contracts(t) for t in cls.fin}

    def _same(self, spec, tol=1e-12):
        b, v = B.spec_value(spec), V.value_of(spec)
        if isinstance(b, str):
            self.assertEqual(b, v, spec)
        else:
            self.assertAlmostEqual(float(b), float(v), delta=tol * max(1.0, abs(float(b))), msg=str(spec))
        return b

    def test_new_formats_agree(self):
        for k in ["fav3", "mgn"]:
            for v in [1, 0, -1]:
                self.assertEqual(B.FMTS[k][0](v), V.fmt(k, v), (k, v))
        self.assertEqual(B.FMTS["mgn"][0](0), "约为 0（不足一个最小变动价位）")

    def test_margin_tick_class(self):
        tc = pd.read_csv(ROOT / B.TICKF).set_index("ticker")
        for tk in self.fin:
            for ct in self.orders[tk]:
                for jump in [False, True]:
                    m = self._same(B.eng(tk, [ct], "margin_usd", B.SIGADJ, jump), tol=1e-10)
                    t = self._same(B.eng(tk, [ct], "tick_usd", B.SIGADJ, jump))
                    k = self._same(B.eng(tk, [ct], "cls", B.SIGADJ, jump))
                    self.assertEqual(k, 1 if m >= t else (-1 if m <= -t else 0))
                    c = B._cand(tk, ct)
                    r = tc.loc[tk]
                    self.assertEqual(t, r.tick_below_3 if c.bid < r.tick_breakpoint else r.tick_at_or_above_3)
                    ex = B.spec_value(B.eng(tk, [ct], "ex_frac", B.SIGADJ, jump))
                    self.assertAlmostEqual(m, (ex - c.delta_wc) * float(B.val(B.INP, {"ticker": tk}, "S")), places=9)
            # σ_P 下所选合约的余量都不少于一个最小变动价位（本期所选合约在基准口径下都更划算）
            self.assertEqual(B.spec_value(B.eng(tk, self.orders[tk], "cls", agg="min" if len(self.orders[tk]) > 1 else None)), 1, tk)

    def test_engine_names_tick_partition(self):
        lm = B.legs_map(self.fin)
        for jv in [None, B.JVR]:
            got = {sg: self._same(B.dv("engine_names", tickers=self.fin, sigma_var=B.SIGADJ, jump_var_ratio=jv, sign=sg, legs=lm, tick_rule=True))
                   for sg in ["neg", "zero", "pos"]}
            names = [t for sg in got for t in got[sg].split("、") if t != "无"]
            self.assertEqual(sorted(names), sorted(self.fin))          # 三类互不重叠、合起来是全部所选名字
            pos_plain = B.spec_value(B.dv("engine_names", tickers=self.fin, sigma_var=B.SIGADJ, jump_var_ratio=jv, sign="pos", legs=lm))
            self.assertTrue(set(got["pos"].split("、")) - {"无"} <= set(pos_plain.split("、")))    # 规则只会减少“仍为正”

    def test_rescreen_tick_and_budget(self):
        jn = B.joint_names()
        bs = B.ck("div", B.cs(B.PSTR, {"set": "option_a_all20", "scope": "portfolio"}, "set_D11_bp"), B.cs(B.PSTR, {"set": "final_split", "scope": "portfolio"}, "set_D11_bp"))
        for jv in [None, B.JVR]:
            for sign in ["sell", "none"]:
                self._same(B.dv("rescreen_names", tickers=jn, sigma_var=B.SIGADJ, jump_var_ratio=jv, sign=sign, tick_rule=True))
            self._same(B.dv("rescreen_elig", tickers=jn, sigma_var=B.SIGADJ, jump_var_ratio=jv, tick_rule=True))
        jv_ = B.spec_value(B.JVR)
        for tk in jn:
            a, b = B._rescreen_raw(tk, B.SIGADJ, None), B._rescreen_raw(tk, B.SIGADJ, None, True)
            self.assertLessEqual(b["n_eligible"], a["n_eligible"], tk)       # 最小变动价位规则只会减少更划算的合约
            self.assertLessEqual(B._rescreen_raw(tk, B.SIGADJ, jv_, True)["n_eligible"], b["n_eligible"], tk)
            for out in ["status", "n", "n_eligible"]:
                self._same(B.dv("rescreen", ticker=tk, sigma_var=B.SIGADJ, out=out, tick_rule=True))
            if tk in self.fin:
                for out in ["status", "n"]:
                    self._same(B.dv("rescreen", ticker=tk, sigma_var=B.SIGADJ, out=out, tick_rule=True, budget_scale=bs))
                big = B._rescreen_raw(tk, B.SIGADJ, None, True, B.spec_value(bs))
                self.assertGreaterEqual(big["n"], b["n"], tk)                  # 预算放大后张数不减

    def test_pmin_amplified(self):
        pm = pd.read_csv(ROOT / B.PMIN)
        n = 0
        for tk in self.fin:
            for ct in self.orders[tk]:
                rule = B.leg_rule(tk, ct)
                for m in pm[(pm.ticker == tk) & (pm.rule == rule) & (pm.contract == ct)].S_mult:
                    base = dict(ticker=tk, contract=ct, rule=rule, S_mult=float(m), sigma_var=B.SIGADJ)
                    p1 = self._same(B.dv("pmin", out="p_min", **base), tol=1e-10)
                    up = self._same(B.dv("pmin", out="floor_up", **base))
                    p0 = float(pm[(pm.ticker == tk) & (pm.rule == rule) & (pm.contract == ct) & ((pm.S_mult - m).abs() < 1e-9)].p_min.iloc[0])
                    self.assertGreaterEqual(p1, p0 - 1e-12)              # σ 放大只会提高底价
                    self.assertGreaterEqual(up, max(p0, p1) - 1e-12)
                    self.assertLess(up - max(p0, p1), 0.10 + 1e-9)
                    n += 1
        self.assertGreater(n, 30)

    def test_order_and_set_stats(self):
        for out in ["iv_over_sigma", "p_assign"]:
            lo = self._same(B.dv("order_stat", legs=self.orders, out=out, agg="min"))
            hi = self._same(B.dv("order_stat", legs=self.orders, out=out, agg="max"))
            self.assertLessEqual(lo, hi)
        pk = pd.read_csv(ROOT / B.MPICK)
        pk = pk[pk.ticker.isin(self.fin) & pk.rules.str.contains("user")]
        self.assertGreaterEqual(B.spec_value(B.dv("order_stat", legs=self.orders, out="iv_over_sigma", agg="max")), pk.iv_over_sigma.max() - 1e-12)
        for s_ in ["option_a_all20", "final_split"]:
            self._same(B.dv("set_stat", set=s_, out="mu_star_min"))
            for jv in [None, B.JVR]:
                n1 = self._same(B.dv("set_stat", set=s_, out="n_fav", sigma_var=B.SIGADJ, jump_var_ratio=jv))
                self._same(B.dv("set_stat", set=s_, out="fav_names", sigma_var=B.SIGADJ, jump_var_ratio=jv))
            self.assertLessEqual(n1, B.spec_value(B.dv("set_stat", set=s_, out="n_fav", sigma_var=B.SIGADJ, jump_var_ratio=None)))


class TestTokens(unittest.TestCase):
    def test_boundaries(self):
        self.assertFalse(V.has_token("共 14 只", "4"))
        self.assertTrue(V.has_token("共 4 只", "4"))
        self.assertFalse(V.has_token("0.15", "0.1"))
        self.assertTrue(V.has_token("约 −6.00%（CI", "−6.00%"))

    def test_residual_structure_not_broken_by_short_tokens(self):
        self.assertEqual(V.residual_digits("（§0.5 第 2、3 项）", ["2"]), [])
        self.assertEqual(V.residual_digits("主要来自 2025–26 的漂移", ["26"]), [])
        self.assertEqual(V.residual_digits("均值 +11.92%（CI 不含 0）", ["+11.92%（CI 不含 0）"]), [])
        self.assertEqual(V.residual_digits("未登记的 37 个", ["3"]), ["37"])


def _build(tmp: Path):
    doc, reg = tmp / "doc.md", tmp / "reg.md"
    B.main(["--out-doc", str(doc), "--out-reg", str(reg)])
    return doc, reg


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cc14doc_"))
        cls.doc, cls.reg = _build(cls.tmp)
        cls.text = cls.doc.read_text(encoding="utf-8")

    def _verify(self, doc_text=None, reg_text=None):
        d = self.tmp / "d2.md"
        r = self.tmp / "r2.md"
        d.write_text(doc_text if doc_text is not None else self.text, encoding="utf-8")
        r.write_text(reg_text if reg_text is not None else self.reg.read_text(encoding="utf-8"), encoding="utf-8")
        out = self.tmp / "vs.json"
        rc = V.main(["--doc", str(d), "--registry", str(r), "--out", str(out)])
        return rc, json.loads(out.read_text(encoding="utf-8"))

    def test_clean_passes(self):
        rc, st = self._verify()
        self.assertEqual(rc, 0, st["failures"][:5])
        self.assertGreater(st["n_registry_rows"], 1000)

    def test_changed_number_fails(self):
        old = "年化期望增益 E[X|μ_base] 为 "
        i = self.text.index(old) + len(old)
        j = self.text.index(" bp", i)
        bad = self.text[:i] + "9.99" + self.text[j:]
        rc, st = self._verify(bad)
        self.assertEqual(rc, 1)
        self.assertTrue(any("位置查找" in f for f in st["failures"]))

    def test_unregistered_number_fails(self):
        bad = self.text.replace("### 2.1 结构\n\n", "### 2.1 结构\n\n另有 42.42% 的说法。\n\n", 1)
        rc, st = self._verify(bad)
        self.assertEqual(rc, 1)
        self.assertTrue(any("未登记数字" in f and "42.42" in f for f in st["failures"]))

    def test_table_cell_number_fails(self):
        lines = self.text.split("\n")
        k = next(i for i, ln in enumerate(lines) if ln.startswith("| INTC | A | 1,026.8 |"))
        lines[k] = lines[k].replace("| 123.00 |", "| 124.00 |", 1)
        rc, st = self._verify("\n".join(lines))
        self.assertEqual(rc, 1)

    def test_swapped_labels_fail(self):
        """同一段里两个已登记的数字互换位置（各自仍在本章节出现），须因左侧语境不符而失败。"""
        a = "单名压力损失合计 " + B.REG["tot.stress.bp"].doc + " bp"
        b = "同时亏损 " + B.REG["pf.loss.bp"].doc + " bp"
        self.assertIn(a, self.text)
        self.assertIn(b, self.text)
        bad = self.text.replace(a, "@@A@@", 1).replace(b, "同时亏损 " + B.REG["tot.stress.bp"].doc + " bp", 1)
        bad = bad.replace("@@A@@", "单名压力损失合计 " + B.REG["pf.loss.bp"].doc + " bp", 1)
        rc, st = self._verify(bad)
        self.assertEqual(rc, 1)
        self.assertTrue(any("位置查找：章节" in f and "tot.stress.bp" in f for f in st["failures"]), st["failures"][:5])

    def test_swapped_cell_parts_fail(self):
        """复合单元格里两个数字互换次序，须失败。"""
        lines = self.text.split("\n")
        k = next(i for i, ln in enumerate(lines) if ln.startswith("| μ* |"))
        m = re.search(r"（模型 A）(\S+) 到 (\S+?)；", lines[k])
        self.assertIsNotNone(m)
        lines[k] = lines[k].replace(m.group(0), f"（模型 A）{m.group(2)} 到 {m.group(1)}；", 1)
        rc, st = self._verify("\n".join(lines))
        self.assertEqual(rc, 1)

    def test_every_entry_has_anchor(self):
        head, rows, _ = V.read_registry(self.reg)
        self.assertIn("左侧语境", head)
        self.assertIn("右侧语境", head)
        for r in rows:
            anc = json.loads(r["左侧语境"])
            rt = json.loads(r["右侧语境"])
            self.assertTrue(anc, r["编号"])
            self.assertEqual([a[0] for a in anc], [b[0] for b in rt], r["编号"])

    def test_unit_change_fails(self):
        """数字在句末时改单位（bp 改成 %）：须因右侧语境不符而失败。"""
        a = "为 " + B.REG["tot.base"].doc + " bp（占 13F 总市值）"
        self.assertIn(a, self.text)
        rc, st = self._verify(self.text.replace(a, "为 " + B.REG["tot.base"].doc + "%（占 13F 总市值）", 1))
        self.assertEqual(rc, 1)
        self.assertTrue(any("tot.base" in f for f in st["failures"]), st["failures"][:5])

    def test_qualifier_drop_fails(self):
        """删掉离数字十几个字符的限定词“年化”：须因左侧语境不符而失败。"""
        a = "只合计年化期望增益 E[X|μ_base] 为 " + B.REG["tot.base"].doc
        self.assertIn(a, self.text)
        rc, st = self._verify(self.text.replace(a, a.replace("年化", ""), 1))
        self.assertEqual(rc, 1)
        self.assertTrue(any("tot.base" in f for f in st["failures"]), st["failures"][:5])

    def test_table_unit_change_fails(self):
        """表格复合单元格里改单位：须失败。"""
        lines = self.text.split("\n")
        cap = next(i for i, ln in enumerate(lines) if ln.startswith("**表 3.6 "))
        k = next(i for i in range(cap, len(lines)) if lines[i].startswith("| INTC |"))
        m = re.search(r"（([−+]?[0-9.]+)% 到 ", lines[k])
        self.assertIsNotNone(m)
        lines[k] = lines[k].replace(m.group(0), f"（{m.group(1)} bp 到 ", 1)
        rc, _ = self._verify("\n".join(lines))
        self.assertEqual(rc, 1)

    def test_split_mu_star_per_leg(self):
        """须拆分的名字：决策卡写出每条腿的 μ*，整单门槛与放弃条件取各腿最小。"""
        sp = pd.read_csv(ROOT / B.SPL)
        sp = sp[(sp.rule == "user") & (sp.split_status == "ok_same_n")]
        for tk, g in sp.groupby("ticker"):
            k = B.card_no(tk)
            card = self.text.split(f"### 5.{k} {tk}（", 1)[1].split("\n### ", 1)[0]
            for _, r in g.iterrows():
                self.assertIn(f"| μ*（模型 A），{r.contract} 腿 | {B.FMTS['p1'][0](r.mu_star_A)} |", card)
            lo = B.FMTS["p1"][0](g.mu_star_A.min())
            ct = g.loc[g.mu_star_A.idxmin(), "contract"]
            self.assertIn(f"| μ*（模型 A），整单门槛 | {lo} |", card)
            stop = card.split(f"#### 5.{k}.9 放弃条件", 1)[1]
            self.assertIn(f"整单门槛 μ* = {lo}（各腿最小，{ct} 腿）", stop)
            self.assertIn(f"各腿中最小的 μ* = {lo}（{ct} 腿）", card)

    def test_no_sell_floor_sentence(self):
        dec = pd.read_csv(ROOT / B.DEC)
        self.assertNotIn("按任何不低于 bid 的价格卖出", self.text)
        for _, r in dec[(dec.row_type == "name") & dec.tier.isin(["A", "B"]) & dec.contract.notna()].iterrows():
            k = B.card_no(r.ticker)
            card = self.text.split(f"### 5.{k} {r.ticker}（", 1)[1].split("\n### ", 1)[0]
            has_sentence = "在 bid 到 ask 之间任何价格卖出" in card
            st = B.val(B.SEL, {"ticker": r.ticker, "rule": "user"}, "status")
            self.assertEqual(has_sentence, st == "no_sell" and float(r.ask) < float(r.p_min), r.ticker)

    def test_hist_group_labels(self):
        self.assertNotRegex(self.text, r"\| 十四只，\d+ 日")
        self.assertRegex(self.text, r"\| 十四只（块数 ≥ \d+），42 日，2025–26 \|")

    def test_ci_bounds_keep_sign(self):
        """剔除 2025–26 的 CI 端点：非零值不写成无符号的 0，并带 CI 相对 0 的判定。"""
        be = pd.read_csv(ROOT / B.BTE)
        r = be[be.ticker == "INTC"].iloc[0]
        lo = B.FMTS["sp1"][0](r.bt_ex2526_ann_excess_lo)
        self.assertNotEqual(lo.lstrip("+−"), "0.0%")
        z = "CI 不含 0，为正" if r.bt_ex2526_ann_excess_lo > 0 else ("CI 不含 0，为负" if r.bt_ex2526_ann_excess_hi < 0 else "CI 含 0")
        self.assertIn(f"（{lo} 到 {B.FMTS['sp1'][0](r.bt_ex2526_ann_excess_hi)}；{z}）", self.text)

    def test_split_totals_and_leg_tables(self):
        """须拆分的名字：§0 与表 5.1 的合计按拆分后的下单腿；决策卡给出每条腿的底价与阈值表。"""
        dec = pd.read_csv(ROOT / B.DEC)
        fin = dec[(dec.tier.isin(["A", "B"])) & (dec.contract_kind == "终选")]
        self.assertEqual(B.REG["tot.base"].doc, B.FMTS["f2"][0](fin.split_ex_A_base_bp_ann.sum()))
        self.assertEqual(B.REG["tot.mu4"].doc, B.FMTS["f2"][0](fin.split_ex_A_mu4_bp_ann.sum()))
        self.assertEqual(B.REG["tot.stress.usd"].doc, B.FMTS["f0"][0](fin.split_stress_loss_usd.sum()))
        sp = pd.read_csv(ROOT / B.SPL)
        sp = sp[(sp.rule == "user") & (sp.split_status == "ok_same_n")]
        for tk, g in sp.groupby("ticker"):
            k = B.card_no(tk)
            for ct in g.contract:
                self.assertRegex(self.text, rf"\*\*表 5\.{k}\.\d+ {tk} {re.escape(ct)} 持仓管理阈值表")
                self.assertIn(f"| {ct} · 1.00 |", self.text)

    def test_reference_cards_not_called_selected(self):
        dec = pd.read_csv(ROOT / B.DEC)
        for tk in dec[(dec.tier.isin(["A", "B"])) & dec.contract_kind.astype(str).str.startswith("参考")].ticker:
            k = B.card_no(tk)
            sec = self.text.split(f"#### 5.{k}.5 是否跨财报", 1)[1].split("####", 1)[0]
            self.assertIn("参考合约", sec)
            self.assertNotIn("所选合约", sec)

    def test_placeholder_and_path_fail(self):
        bad = self.text.replace("## 10. 文件索引与复算命令", "## 10. 文件索引与复算命令\n\n{{未替换}} `research/cc14/不存在的文件.csv`", 1)
        rc, st = self._verify(bad)
        self.assertEqual(rc, 1)
        names = {c["name"]: c["failed"] for c in st["checks"]}
        self.assertGreater(names["结构"], 0)
        self.assertGreater(names["反引号路径"], 0)

    def test_registry_value_change_fails(self):
        reg = self.reg.read_text(encoding="utf-8")
        row = next(ln for ln in reg.split("\n") if ln.startswith("| tot.base |"))
        bad_row = row.replace("| tot.base | ", "| tot.base | 0.01", 1)
        rc, st = self._verify(reg_text=reg.replace(row, bad_row))
        self.assertEqual(rc, 1)
        self.assertTrue(any("tot.base" in f for f in st["failures"]))

    def test_project_doc_is_generated(self):
        proj = ROOT / "research" / "STRATEGY_CC14.md"
        if not proj.exists():
            self.skipTest("项目中尚无 research/STRATEGY_CC14.md")
        self.assertEqual(proj.read_text(encoding="utf-8"), self.text, "项目中的文档与现场生成的不同：被手改过，或上游 CSV 已变而文档未重新生成")

    def test_no_sell_cards_have_no_order_tables(self):
        dec = pd.read_csv(ROOT / B.DEC)
        for tk in B.AB:
            r = dec[dec.ticker == tk].iloc[0]
            if not isinstance(r.contract, str) or B.val(B.SEL, {"ticker": tk, "rule": "user"}, "status") != "no_sell":
                continue
            k = B.card_no(tk)
            card = self.text.split(f"### 5.{k} {tk}（", 1)[1].split("\n### ", 1)[0]
            self.assertNotIn("底价表 p_min(S′)", card, tk)
            self.assertNotIn("持仓管理阈值表 B_max", card, tk)
            self.assertNotIn("无法盘中值守时只挂一次", card, tk)
            self.assertIn("不适用：本期不卖", card, tk)

    def test_front_sections(self):
        head = self.text.split("## 1. 目标与成功标准", 1)[0]
        for part in ["**表 0.1 ", "**表 0.2 ", "**表 0.3 ", "**表 0.4 ", "σ 放大后所选合约 E[X]（占 S）/ 仍更划算", "\n0. **你对各名字到期前漂移的判断。**",
                     "\n6. **INTC 是否豁免 B-2 预注册的重启条件。**", "### 0.6 术语", "研究建议", "期限不匹配", "(b′)"]:
            self.assertIn(part, head, part)
        self.assertNotIn("守住了各名字预算，没有守住组合限额", self.text)
        self.assertNotIn("限额按名字分配，没有约束组合", self.text)

    def test_wording_cleanups(self):
        self.assertIsNone(re.search(r"§1[1-6](\.\d+)*|§9\.0", self.text))
        self.assertNotRegex(self.text, r"\bpending\b")
        self.assertNotRegex(self.text, r"'[^'\n|]{1,40}'")
        self.assertNotIn("回归期", self.text)
        self.assertIn("半衰期", self.text)
        self.assertNotIn("BE 月化", self.text)
        self.assertNotIn("所以 σ_P 与 J 的尺度与实现一致", self.text)
        self.assertNotIn("E[X] 的高低与实现无关", self.text)
        self.assertNotIn("每笔 E[X] > 0 保证期望上跑赢持有", self.text)
        self.assertNotIn("判断卖不卖看后者", self.text)
        self.assertNotIn("继续持有的价值 − 买回成本", self.text)
        self.assertIn("QLIKE 比 F5 高", self.text)

    def test_derived_tamper_fails(self):
        reg = self.reg.read_text(encoding="utf-8")
        row = next(ln for ln in reg.split("\n") if ln.startswith("| hs.loss.bp |"))
        tok = B.REG["hs.loss.bp"].doc
        rc, st = self._verify(self.text.replace("同时亏损 " + tok + " bp", "同时亏损 9.99 bp", 1))
        self.assertEqual(rc, 1)
        rc, st = self._verify(reg_text=reg.replace(row, row.replace('"out": "loss_bp"', '"out": "loss_usd"', 1)))
        self.assertEqual(rc, 1)
        self.assertTrue(any("hs.loss.bp" in f for f in st["failures"]), st["failures"][:5])

    def test_revision_items(self):
        t = self.text
        head = t.split("## 1. 目标与成功标准", 1)[0]
        # 1 远虚值证据；M-μ1[sel] 不再称作本期选约规则的对应
        for part in ["**发现四：", "**表 3.10 ", "**表 3.11 ", "**表 3.12 ", "**表 3.13 ", "回测参照（近平值，非同一种合约）基金 bp/年", "没有压力步骤"]:
            self.assertIn(part, t, part)
        self.assertNotIn("与本期选约规则对应", t)
        self.assertNotIn("同一规则回测", t)
        # 2 σ 放大：单侧主口径、双侧对照并列；§0.5 第 3 项逐名交代
        self.assertIn("√max(1, 2025–26 偏差比)", head)
        self.assertIn("双侧对照", head)
        sec3 = head.split("\n3. **σ 口径。**", 1)[1].split("\n4. **", 1)[0]
        for tk in B.two_sided_diff():
            self.assertIn(f"{tk} 只在双侧对照下出现可卖的合约", sec3)
        # 3 表 3.2 注、逐名 QLIKE 名次与全部候选 σ
        self.assertIn("三段都 > 1", t)
        intc = t.split("### 5.2 INTC（", 1)[1].split("\n### ", 1)[0]
        self.assertIn("QLIKE 名次为第", intc)
        self.assertIn("在每一种候选 σ 下都仍更划算", intc)
        # 4 σ 偏低一侧用 CI 上端
        self.assertIn(f"只有超过 {B.REG['pit.up'].doc} 的低估才能被排除", head)
        # 5 A 层策略层结果
        self.assertIn(f"A 层三只全期年化 {B.REG['bta.all.ann'].doc}", head)
        # 6 对数与算术
        self.assertIn("过去 21 日（年化对数）", head)
        self.assertIn("μ*（算术）", head)
        # 8 R0、10 期限窗口、9 运行周期
        self.assertIn("\n7. **被行权后的回补：cc14 是否放弃 R0。**", head)
        self.assertIn("\n8. **期限窗口。**", head)
        self.assertIn("### 7.4 运行周期：重新筛选、逐笔记录与评估", t)
        self.assertIn("只用 2026-09-25 之后的数据检验", head)
        # 复核意见：表 0.3 注按每相位计数；§0.5 第 3 项与 MU 卡给出替代合约的数字、WDC 的余量
        self.assertIn(f"持仓组每相位约 {B.REG['mny.tr.nper'].doc} 笔成交（{B.REG['mny.tr.noff'].doc} 个相位合计 {B.REG['mny.tr.n'].doc} 笔", head)
        for tk in [k[len("alt."):-len(".ex")] for k in B.REG if k.startswith("alt.") and k.endswith(".ex")]:
            for key in ["ex", "exj", "mny"]:
                self.assertIn(B.REG[f"alt.{tk}.{key}"].doc, sec3, (tk, key))
            self.assertTrue(any(f"改选 {B.REG[f's3.cc.{tk}'].doc}（§0.5 第 3 项的替代合约）" in c for c in t.split("\n### 5.")), tk)
        for tk in str(B.REG["s3.pos"].raw).split("、"):
            if tk in B.fin_names() and not len(B.split_legs(tk)):
                self.assertIn(f"{tk} {B.REG[f's3.v.{tk}'].doc}", sec3, tk)
        # 11 机器标签
        for bad in ["（mu1）", "（mu2）", "约束：batch", "estimated", "declared", "| none |", "ASOF", "类别 penny"]:
            self.assertNotIn(bad, t, bad)

    def test_joint_stress_claim_needs_rescreen(self):
        """§0.5 第 3 项：“没有可以卖的合约”只能在两项放大的重新筛选（rescreen_names）也没有合约时出现；有合约的名字须写出所选合约。"""
        sec = self.text.split("### 0.5 ", 1)[1].split("\n4. ", 1)[0]
        self.assertIn("重新筛选", sec)
        _, rows, _ = V.read_registry(self.reg)
        spec = json.loads(next(r for r in rows if r["编号"] == "sj.pos")["机读条件"])
        self.assertEqual((spec["fn"], spec["sigma_var"], spec["sign"]), ("rescreen_names", B.SIGADJ, "sell"))
        self.assertIsInstance(spec.get("jump_var_ratio"), dict)
        pos = [t for t in str(B.REG["sj.pos"].raw).split("、") if t != "无"]
        if pos:
            self.assertNotIn("没有可以卖的合约", sec)
        for tk in pos:
            self.assertIn(f"{tk} 选 {B.REG[f'sj.{tk}.ct'].doc}", sec, tk)
        self.assertIn(f"仍有合约的：{B.REG['sj.pos'].doc}", sec)

    def test_second_review_items(self):
        t = self.text
        head = t.split("## 1. 目标与成功标准", 1)[0]
        # 1 表 0.3 的新列与 §0.5 第 1 项选项 (a) 在第 3 项下的结论
        for col in ["最小 μ*（算术）", "σ 放大后仍更划算的名字", "σ 放大并叠加跳空放大后仍更划算的名字"]:
            self.assertIn(col, head)
        sec1 = head.split("\n1. **D11 压力限额与规模。**", 1)[1].split("\n2. **", 1)[0]
        self.assertIn(f"选项 (a) 所列 {B.REG['oa3.n'].doc} 只的合约中仍更划算的：{B.REG['oa3.fav'].doc}", sec1)
        # 8 基金层面 CI 与成功标准
        self.assertIn(f"（CI {B.REG['bt.a.fund.lo'].doc} 到 {B.REG['bt.a.fund.hi'].doc}，{B.REG['bt.a.fund.ci0'].doc}", sec1)
        self.assertIn("成功标准是基金总回报（§1）", sec1)
        # 2 底价表的 σ 放大一列、§6.1 与 §8 的计算器口径、B_max 按 σ_P
        for tk in B.fin_names():
            card = t.split(f"### 5.{B.card_no(tk)} {tk}（", 1)[1].split("\n### ", 1)[0]
            self.assertIn("| p_min（σ 放大） | 两者较大，向上取整 |", card, tk)
            self.assertIn("按决策日的 σ_P，没有 σ 放大的版本", card, tk)
        s61 = t.split("### 6.1 下单", 1)[1].split("### 6.2", 1)[0]
        s8 = t.split("## 8. 计算器用法", 1)[1].split("## 9.", 1)[0]
        for sec in (s61, s8):
            self.assertIn("`--sigma-method P_adjP3`", sec)
        self.assertIn("两者较大，向上取整", s61)
        self.assertIn("B_max 只按 σ_P 算", s8)
        # 3 税
        s1 = t.split("## 1. 目标与成功标准", 1)[1].split("## 2.", 1)[0]
        s9 = t.split("## 9. 局限与未决事项", 1)[1].split("## 10.", 1)[0]
        self.assertIn("税前", s1)
        self.assertIn(B.REG["cl.tax"].doc, s1)
        self.assertIn(f"P(被行权) 为 {B.REG['pa.min'].doc} 到 {B.REG['pa.max'].doc}", s9)
        # 4 研究建议合在一起
        s01 = head.split("\n8. **按规则，本期不卖。**", 1)[1].split("\n", 1)[0]
        self.assertIn("研究建议全部采纳", s01)
        if str(B.REG.get("all.sell").raw if "all.sell" in B.REG else "无") == "无":
            self.assertIn("本期也没有一只可卖", s01)
        # 5 余量不足一个最小变动价位：写“约为 0”，不算仍更划算，并给出美元/股余量
        zero = [x for x in str(B.REG["s3.zero"].raw).split("、") if x != "无"]
        for tk in zero:
            row = next(ln for ln in head.split("\n") if ln.startswith(f"| {tk} |"))
            self.assertIn("否，约为 0（不足一个最小变动价位）", row, tk)
            self.assertNotIn(tk, str(B.REG["s3.pos"].raw).split("、"))
            self.assertRegex(row, r"余量 [+−]0\.0\d+ 美元/股", tk)
        # 6 §9 第 15 项与全部候选的重新筛选一致
        self.assertIn("全部候选的重新筛选", s9)
        self.assertNotIn("只算了本期所选合约", s9)
        # 7 IV/σ_P 覆盖整单各腿
        self.assertIn(f"本期所选合约（整单各腿）的 IV/σ_P 为 {B.REG['mny.pick.ivr.min'].doc} 到 {B.REG['mny.pick.ivr.max'].doc}", head)
        spec = B.REG["mny.pick.ivr.max"].spec
        self.assertEqual(spec["fn"], "order_stat")
        for tk in B.fin_names():
            self.assertEqual(spec["legs"][tk], B.fin_contracts(tk))

    def test_tick_rule_tamper_fails(self):
        reg = self.reg.read_text(encoding="utf-8")
        row = next(ln for ln in reg.split("\n") if ln.startswith("| s3.zero |"))
        rc, st = self._verify(reg_text=reg.replace(row, row.replace('"tick_rule": true', '"tick_rule": false', 1)))
        self.assertEqual(rc, 1)
        self.assertTrue(any("s3.zero" in f for f in st["failures"]), st["failures"][:5])

    def test_card_structure(self):
        for tk in B.AB:
            self.assertRegex(self.text, rf"### 5\.\d+ {tk}（")
        for field in ["闸门", "结论与改变结论的条件", "合约与下单", "数字", "是否跨财报", "事件日历", "历史证据", "持仓管理阈值表", "放弃条件"]:
            self.assertIn(field, self.text)
        for part in ["## 0. 结论", "## 2. 期权计算模型", "### 2.11 参数表", "## 9. 局限与未决事项", "## 10. 文件索引与复算命令"]:
            self.assertIn(part, self.text)


def _write_manifest(result):
    files = ["src/cc14/doc/build_doc.py", "src/cc14/doc/template.md", "src/cc14/verify_cc14_doc.py", "src/cc14/doc/tests/test_build_doc.py"]
    m = {
        "script": "src/cc14/doc/tests/test_build_doc.py",
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors), "skipped": len(result.skipped),
        "ok": result.wasSuccessful(),
        "inputs_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files},
    }
    (HERE / "test_run_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    _write_manifest(res)
    sys.exit(0 if res.wasSuccessful() else 1)
