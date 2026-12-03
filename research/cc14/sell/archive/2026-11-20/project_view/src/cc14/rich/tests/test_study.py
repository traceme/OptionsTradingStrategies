"""cc14-rich study.py（A1、A2、A4、A5）的单元测试。

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/tests/test_study.py

覆盖
 (1) 汇总：名字等权 T1_vol 与 panel.t1_vol_pooled 相同；复制某名的行不改变名字等权、改变合约加权；行序无关
 (2) 季度块自助：CI 落在季度值范围内；块 < 8 不报 CI 与 p；整块进出（同一季度内的名字同时进出）
 (3) Holm 校正的手算例
 (4) 五分组：格内排序、并列同组、各格独立；Q5 − Q1 的符号随数据翻转；名字内配对
 (5) 判定函数（A1“贵”、H、段条件、A4 配对）与用语函数：翻转输入即翻转结论
 (6) A4 分档与配对（共同虚值档、档内年化）
 (7) 报告：由结果表生成的文字随输入翻转（“贵”、H 成立）；STUDY.md 用语规则（“贵”只在 A1 语境与原文摘录中，
     写 T4 的行必写 T3）；结论中的数字与 CSV 一致；运行清单的输出 sha256 与文件一致
 (8) Holm 的分辨率下限（p = 0 → “< m/N_BOOT”）；种子敏感性与其用语；A1 敏感性（合约加权、名字门槛、v0.2 公式）的用语随输入翻转；
     信号前视的披露随判定翻转、受影响行数按定义计数
 (9) SPEC v0.3：T1_vol 与股价水平无关（v0.2 公式随股价路径变化，同一戳内两式相同）；精确二项蒙特卡罗区间与触发复核
     （1 次越过在 15 格一族触发）；名字贡献与驱动名字；信号覆盖计数；前视总括随判定翻转；报告的单位句、§4.5、驱动名字
测试运行清单写到 research/cc14/rich/study/run_manifest_test_study.json。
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

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from cc14.rich import panel as rp  # noqa: E402
from cc14.rich import study as st  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402


def synth(n_q=12, names=("MU", "INTC"), per_q=20, seed=0, slope=0.0):
    """合成面板：每季度每名 per_q 张；T1/S = slope·(信号 − 0.5)·vega_S + 噪声·vega_S。"""
    rng = np.random.default_rng(seed)
    rows = []
    for qi in range(n_q):
        t = pd.Timestamp("2020-01-15") + pd.DateOffset(months=3 * qi)
        for tk in names:
            for k in range(per_q):
                sig = rng.uniform()
                v = rng.uniform(5e-4, 1.5e-3)
                S = 100.0
                y = slope * (sig - 0.5) + rng.normal(0, 1)
                rows.append({"ticker": tk, "stamp": t, "t": t, "expiry": t + pd.Timedelta(days=30 + k % 3 * 7),
                             "S": S, "bid": 1.0, "mid": 1.1, "dte": 30 + k % 3 * 7, "monthly": bool(k % 2),
                             "otm_bin": st.OTM[k % 2], "dte_bin": st.DTE[1], "moneyness": 0.02 + 0.05 * (k % 2),
                             "vega_S": v, "prem_S_mid": 0.01, "prem_S_bid": 0.009,
                             "T1_mid": y * v * S, "T1_bid": (y - 1) * v * S, "T3": rng.normal(0, 0.02),
                             "ret_te": rng.normal(0, 0.1), "realised": True, "period": rp.period_of(t),
                             "cc_assigned": bool(rng.uniform() < 0.3), "lmt_filled": bool(rng.uniform() < 0.5),
                             "sig": sig})
    return st.prep(pd.DataFrame(rows))


class TestAggregation(unittest.TestCase):
    def test_matches_panel_pooled(self):
        p = pd.read_parquet(rp.PANEL, columns=st.PANEL_COLS)
        p = p[p.ticker.isin(["MU", "INTC", "GOOGL"]) & p.realised & (p.period == "P2")]
        ref = rp.t1_vol_pooled(p, "T1_mid")
        mine = st.ratio_stat(st.prep(p.reset_index(drop=True)), "T1m", "vega_S", B=0)
        self.assertAlmostEqual(mine["est"], ref["T1_vol_ew"], places=10)
        self.assertEqual(mine["n_ne"], ref["n_name_expiry"])

    def test_name_equal_and_order(self):
        d = synth(seed=1)
        a = st.ratio_stat(d, "T1m", "vega_S", B=0)["est"]
        dup = pd.concat([d] + [d[d.ticker == "MU"]] * 9, ignore_index=True)
        b = st.ratio_stat(dup, "T1m", "vega_S", B=0)["est"]
        self.assertAlmostEqual(a, b, places=12)
        cw_a = d.T1m.sum() / d.vega_S.sum()
        cw_b = dup.T1m.sum() / dup.vega_S.sum()
        self.assertNotAlmostEqual(cw_a, cw_b, places=6)
        c = st.ratio_stat(d.sample(frac=1, random_state=3), "T1m", "vega_S", B=0)["est"]
        self.assertAlmostEqual(a, c, places=12)


class TestBootstrap(unittest.TestCase):
    def test_ci_within_quarter_range_and_blocks(self):
        d = synth(n_q=10, seed=2)
        # 每季度的名字等权比值
        qv = []
        for q, g in d.groupby("q"):
            qv.append(st.ratio_stat(g, "T1m", "vega_S", B=0)["est"])
        r = st.ratio_stat(d, "T1m", "vega_S")
        self.assertEqual(r["n_blocks"], 10)
        self.assertTrue(np.isfinite(r["lo"]) and np.isfinite(r["p_le0"]))
        # 自助统计量是若干季度的加权组合，逐名比值在季度比值的凸包内；名字等权后仍在逐名季度范围的均值界内
        per_name_lo = np.mean([min(st.ratio_stat(g[g.ticker == tk], "T1m", "vega_S", B=0)["est"]
                                   for _, g in d.groupby("q")) for tk in ("MU", "INTC")])
        per_name_hi = np.mean([max(st.ratio_stat(g[g.ticker == tk], "T1m", "vega_S", B=0)["est"]
                                   for _, g in d.groupby("q")) for tk in ("MU", "INTC")])
        self.assertGreaterEqual(r["lo"], per_name_lo - 1e-9)
        self.assertLessEqual(r["hi"], per_name_hi + 1e-9)
        few = synth(n_q=st.MIN_BLOCKS - 1, seed=3)
        r2 = st.ratio_stat(few, "T1m", "vega_S")
        self.assertEqual(r2["n_blocks"], st.MIN_BLOCKS - 1)
        self.assertTrue(np.isnan(r2["lo"]) and np.isnan(r2["hi"]) and np.isnan(r2["p_le0"]))
        self.assertTrue(np.isfinite(r2["est"]))

    def test_whole_quarter_blocks(self):
        """同一季度两名的值完全相关（同号同量）：若按名字分开抽，自助分布会变窄；整块抽取时名字等权统计量
        = 季度值的加权平均，其自助分布与“直接对季度值做块自助”相同。"""
        rows = []
        vals = np.linspace(-3, 3, 10)
        for qi, v in enumerate(vals):
            t = pd.Timestamp("2020-02-01") + pd.DateOffset(months=3 * qi)
            for tk in ("MU", "INTC"):
                rows.append({"ticker": tk, "t": t, "expiry": t + pd.Timedelta(days=30), "dte": 30, "S": 1.0,
                             "bid": 1.0, "vega_S": 1.0, "T1_mid": v, "T1_bid": v})
        d = st.prep(pd.DataFrame(rows))
        r = st.ratio_stat(d, "T1m", "vega_S")
        W = st.block_weights(10)
        ref = W @ vals / 10
        self.assertAlmostEqual(r["lo"], float(np.percentile(ref, st.CI_Q[0])), places=10)
        self.assertAlmostEqual(r["hi"], float(np.percentile(ref, st.CI_Q[1])), places=10)

    def test_holm(self):
        adj = st.holm([0.01, 0.04, 0.03, 0.005])
        np.testing.assert_allclose(adj, [0.03, 0.06, 0.06, 0.02])
        self.assertEqual(st.holm([np.nan, 0.01])[0], 1.0)

    def test_holm_floor_and_pv(self):
        m = len(st.CELLS)
        p = np.array([0.0] + [0.5] * (m - 1))
        adj, bound = st.holm_floor(p, 1 / st.N_BOOT)
        self.assertAlmostEqual(adj[0], m / st.N_BOOT, places=12)
        self.assertTrue(bound[0])
        self.assertFalse(bound[1:].any())
        self.assertEqual(st.pv(adj[0], bound[0]), f"< {m / st.N_BOOT:.4f}")
        self.assertEqual(st.pv(0.0), f"< {1 / st.N_BOOT:.4f}")
        self.assertEqual(st.pv(0.0, floor=2 / st.N_BOOT), f"< {2 / st.N_BOOT:.4f}")
        self.assertEqual(st.pv(0.0123), "0.012")
        self.assertEqual(st.pv(0.0075), "0.0075")
        # 没有 0 时与 holm 相同、不是上界
        q = [0.01, 0.04, 0.03, 0.005]
        a2, b2 = st.holm_floor(q, 1 / st.N_BOOT)
        np.testing.assert_allclose(a2, st.holm(q))
        self.assertFalse(b2.any())
        # 两个 0：都为上界；非零值经逐步取大继承上界时也标上界
        a3, b3 = st.holm_floor([0.0, 0.0, 1 / st.N_BOOT], 1 / st.N_BOOT)
        self.assertTrue(b3[0] and b3[1])
        self.assertTrue(b3[2])
        self.assertAlmostEqual(a3[2], 3 / st.N_BOOT)

    def test_seed_check(self):
        calls = []

        def pfun(s):
            calls.append(s)
            return [0.001, 0.004 if s % 2000 == 0 else 0.0, 0.5]
        r = st.seed_check(pfun, 1 / st.N_BOOT, [1])
        self.assertEqual(len(calls), st.N_SEEDS)
        self.assertEqual(set(r), {1})
        self.assertEqual(r[1]["seed_n"], st.N_SEEDS)
        self.assertEqual(st.seed_check(pfun, 1 / st.N_BOOT, []), {})
        # 种子改变自助矩阵
        self.assertFalse(np.array_equal(st.block_weights(12, 50, st.SEEDS_SENS[0]), st.block_weights(12, 50)))


    def test_resolve_near(self):
        calls = []

        def hi(vals):
            def f_():
                calls.append(1)
                return vals
            return f_
        fl = 1 / st.N_BOOT
        # 无接近阈值的检验：不重算，按主结果
        r = st.resolve_near([0.0005, 0.5, 0.9], fl, hi([0.0, 0.5, 0.9]))
        self.assertEqual(calls, [])
        self.assertEqual(list(r["status"]), ["满足", "不满足", "不满足"])
        self.assertTrue(np.isnan(r["p_holm_hiB"]).all())
        # 3 个检验，最小 p 0.012 → Holm 0.036（接近阈值）
        m = 3
        cases = {"满足": 0.0100, "不满足": 0.0200, "不确定": 0.05 / m}
        for want, ph in cases.items():
            calls.clear()
            r = st.resolve_near([0.012, 0.5, 0.9], fl, hi([ph, 0.5, 0.9]))
            self.assertEqual(len(calls), 1)
            self.assertEqual(r["status"][0], want, (want, ph, r))
            self.assertEqual(r["status"][1], "不满足")
            self.assertTrue(np.isnan(r["p_holm_hiB"][1]))          # 只记录接近阈值的检验
            self.assertLessEqual(r["p_holm_hiB_lo"][0], r["p_holm_hiB"][0])
            self.assertLessEqual(r["p_holm_hiB"][0], r["p_holm_hiB_hi"][0])
        # 双侧标准误 = 2√(q(1 − q)/B)，q = p/2
        self.assertAlmostEqual(st.mc_se(0.1, 1000, True), 2 * np.sqrt(0.05 * 0.95 / 1000))


class TestQuintiles(unittest.TestCase):
    def test_in_cell_and_ties(self):
        d = pd.DataFrame({"otm_bin": ["a"] * 10 + ["b"] * 10,
                          "dte_bin": ["x"] * 20,
                          "s": list(range(10)) + [5.0] * 10})
        q = st.quintile_in_cell(d, "s")
        self.assertEqual(q.iloc[:10].tolist(), [1, 1, 2, 2, 3, 3, 4, 4, 5, 5])
        self.assertEqual(q.iloc[10:].nunique(), 1)          # 并列同组

    def test_q5q1_sign_flips(self):
        d = synth(n_q=12, seed=4, slope=4.0)
        d["quint"] = st.quintile_in_cell(d, "sig")
        r = st.diff_stat(d[d.quint == 5], d[d.quint == 1], "T1m", "vega_S")
        self.assertGreater(r["est"], 0)
        self.assertLess(r["p_le0"], 0.05)
        e = synth(n_q=12, seed=4, slope=-4.0)
        e["quint"] = st.quintile_in_cell(e, "sig")
        r2 = st.diff_stat(e[e.quint == 5], e[e.quint == 1], "T1m", "vega_S")
        self.assertLess(r2["est"], 0)
        self.assertGreater(r2["p_le0"], 0.95)

    def test_q5q1_within_name(self):
        """一名只在 Q5 出现、且水平很高：名字内配对不受它影响。"""
        d = synth(n_q=10, seed=5, names=("MU",))
        d["quint"] = np.where(d.sig > 0.5, 5, 1)
        extra = synth(n_q=10, seed=6, names=("NVDA",))
        extra["T1m"] = extra["T1m"] + 1.0
        extra["quint"] = 5
        base = st.diff_stat(d[d.quint == 5], d[d.quint == 1], "T1m", "vega_S")["est"]
        both = pd.concat([d, extra], ignore_index=True)
        withx = st.diff_stat(both[both.quint == 5], both[both.quint == 1], "T1m", "vega_S")
        self.assertAlmostEqual(base, withx["est"], places=12)
        self.assertEqual(withx["n_names"], 1)


class TestVerdicts(unittest.TestCase):
    def test_a1(self):
        self.assertTrue(st.a1_verdict(0.01, 2))
        self.assertFalse(st.a1_verdict(0.06, 3))
        self.assertFalse(st.a1_verdict(0.01, 1))
        self.assertFalse(st.a1_verdict(np.nan, 3))
        self.assertEqual(st.a1_label(True, "mid"), "贵")
        self.assertEqual(st.a1_label(True, "bid"), "bid 口径为正")
        self.assertEqual(st.a1_label(False, "mid"), "未满足")

    def test_period_condition(self):
        ok, n, _ = st.period_condition({"P1": (1.0, True), "P2": (0.5, True), "P3": (-2.0, False)})
        self.assertTrue(ok)
        self.assertEqual(n, 2)
        ok, n, why = st.period_condition({"P1": (1.0, True), "P2": (-0.5, True), "P3": (2.0, True)})
        self.assertFalse(ok)
        self.assertIn("不全为正", why)
        ok, n, why = st.period_condition({"P1": (1.0, True), "P2": (0.5, False), "P3": (2.0, False)})
        self.assertFalse(ok)
        self.assertIn("少于 2", why)

    def test_h(self):
        self.assertTrue(st.h_verdict(0.01, True, 0.3)[0])
        self.assertFalse(st.h_verdict(0.01, True, -0.3)[0])
        self.assertFalse(st.h_verdict(0.2, True, 0.3)[0])
        ok, why = st.h_verdict(0.01, False, 0.3, "足够的段不全为正")
        self.assertFalse(ok)
        self.assertIn("足够的段不全为正", why[0])

    def test_paired(self):
        seg = {"P1": (1.0, True), "P2": (2.0, True), "P3": (-1.0, False)}
        self.assertTrue(st.paired_verdict(0.01, 1.5, seg, 0.4)[0])
        self.assertFalse(st.paired_verdict(0.01, 1.5, seg, -0.4)[0])
        neg = {k: (-v, ok) for k, (v, ok) in seg.items()}
        self.assertTrue(st.paired_verdict(0.01, -1.5, neg, -0.4)[0])
        self.assertFalse(st.paired_verdict(0.01, -1.5, seg, -0.4)[0])

    def test_three_state(self):
        self.assertEqual(st.a1_verdict(0.045, 3, "不确定"), False)
        self.assertTrue(st.a1_uncertain(3, "不确定"))
        self.assertFalse(st.a1_uncertain(1, "不确定"))              # 段条件不满足：不成立，不是不确定
        self.assertTrue(st.a1_verdict(0.06, 2, "满足"))             # 以重算结果为准
        self.assertEqual(st.a1_label(False, "bid", None, True), st.UNC_WORD)
        ok, why = st.h_verdict(0.045, True, 0.3, "", "不确定")
        self.assertFalse(ok)
        self.assertEqual(st.verdict_of(ok, why), "不确定")
        ok, why = st.h_verdict(0.045, False, 0.3, "x", "不确定")
        self.assertEqual(st.verdict_of(ok, why), "不成立")          # 其他条件也未满足
        ok, why = st.h_verdict(0.045, True, 0.3, "", "满足")
        self.assertEqual(st.verdict_of(ok, why), "成立")
        ok, why = st.paired_verdict(0.045, 1.0, {"P1": (1, True), "P2": (1, True)}, 0.5, "不确定")
        self.assertEqual(st.verdict_of(ok, why), "不确定")
        self.assertEqual(st.holds_word(False, "不确定"), st.UNC_WORD)
        self.assertEqual(st.holds_word(True, "不确定"), "成立")
        self.assertEqual(st.holds_word(False, "不成立"), "不成立")

    def test_seed_word(self):
        self.assertEqual(st.seed_word(0.3, 5, 20), "")                     # 不在阈值附近：不写
        self.assertEqual(st.seed_word(0.045, np.nan, np.nan), "")
        w = st.seed_word(0.045, 8, 20)
        self.assertIn("8/20", w)
        self.assertIn("结论随种子变化", w)
        self.assertIn("全部种子一致", st.seed_word(0.045, 20, 20))
        self.assertIn("全部种子一致", st.seed_word(0.09, 0, 20))
        mc = st.seed_word(0.0075, 19, 20, st.WHY_MC)                     # 远离 band、由蒙特卡罗不确定性触发
        self.assertIn("蒙特卡罗不确定性", mc)
        self.assertIn("19/20", mc)
        self.assertNotIn("接近阈值", mc)
        self.assertEqual(st.seed_word(0.0075, 19, 20, np.nan), "")          # CSV 读回的空原因：按 band 推断

    def _fam_row(self, cw=True, rn=True):
        return pd.Series({"cw_est": 4.9, "cw_lo": -1.6, "cw_hi": 13.3, "cw_p": 0.075, "cw_p_holm": 1.0, "cw_p_holm_bound": False,
                          "cw_n_pos_periods": 3, "cw_pass": cw, "cw_seed_n": np.nan, "cw_seed_pass": np.nan,
                          "rn_est": 3.7, "rn_lo": -4.3, "rn_hi": 13.0, "rn_p": 0.19, "rn_p_holm": 0.03, "rn_p_holm_bound": False,
                          "rn_n_pos_periods": 2, "rn_pass": rn, "rn_n_names": 7, "rn_seed_n": 20, "rn_seed_pass": 11})

    def test_sensitivity_words_flip(self):
        both = st.sens_status(self._fam_row(True, True))
        self.assertIn("两项敏感性也满足", both)
        one = st.sens_status(self._fam_row(False, True))
        self.assertIn("合约加权", one)
        self.assertIn("依赖名字等权", one)
        self.assertNotIn("个不同到期的名字", one)
        two = st.sens_status(self._fam_row(False, False))
        self.assertIn("合约加权、格内", two)
        s1 = st.sens_sentence(self._fam_row(True, False))
        self.assertIn("合约加权 +4.90", s1)
        self.assertIn("满足同一判定；", s1)
        self.assertIn("11/20", s1)                                             # 名字门槛版在阈值附近：写种子结果
        self.assertIn("未满足同一判定", st.sens_sentence(self._fam_row(False, False)))
        self.assertEqual(st.a1_label(True, "mid", False), "贵（敏感性未满足）")
        self.assertEqual(st.a1_label(True, "mid", True), "贵")
        self.assertEqual(st.a1_label(False, "mid", True), "未满足")

    def test_lookahead_line_flip(self):
        r = {"id": "H4", "signal": "G7_evratio", "source": "G7_evratio", "uses_actual": True, "n_rows": 100,
             "n_affected": 30, "n_uncertain": 0, "n_opposite": 0, "affected_def": "下一次财报在 t 时仍属估计日",
             "share_affected": 0.3}
        no = st.lookahead_line(r, False)
        self.assertIn("不是时点一致的", no)
        self.assertIn("结论方向不变", no)
        yes = st.lookahead_line(r, True)
        self.assertIn("须用时点一致的信号复核", yes)
        self.assertNotIn("结论方向不变", yes)
        self.assertIn("时点一致。", st.lookahead_line({**r, "uses_actual": False}, False))

    def test_lookahead_counts(self):
        d = synth(n_q=4, seed=9)
        n = len(d)
        d["G3_pct"] = 0.5
        d["G4_pct"] = 0.5
        d["G7_evratio"] = 1.0
        for c in ("G1_pct", "G6_pct"):
            d[c] = 0.5
        d["G7_state"] = [sg.EARN_CROSS] * n
        d["G7_state_asof"] = [sg.EARN_UNCERTAIN] * 3 + [sg.EARN_NONE] * 2 + [sg.EARN_CROSS] * (n - 5)
        d["G7_cross_eff_asof"] = d["G7_state_asof"] != sg.EARN_NONE
        d["earn_next_est_asof"] = [True] * 7 + [False] * (n - 7)
        la = st.lookahead(d).set_index("id")
        self.assertEqual(la.loc["H2", "n_uncertain"], 3)
        self.assertEqual(la.loc["H2", "n_opposite"], 2)
        self.assertEqual(la.loc["H2", "n_affected"], 5)
        self.assertEqual(la.loc["H1", "n_affected"], 7)
        self.assertEqual(la.loc["H4", "n_rows"], n - 2)                     # 只算按跨处理的行
        self.assertFalse(la.loc["H3", "uses_actual"])

    def test_words(self):
        self.assertEqual(st.sign_word(1.0), "为正")
        self.assertEqual(st.sign_word(-1.0), "为负")
        self.assertEqual(st.ci_word(0.1, 0.2), "CI 在 0 之上")
        self.assertEqual(st.ci_word(-0.2, -0.1), "CI 在 0 之下")
        self.assertEqual(st.ci_word(-0.1, 0.2), "CI 含 0")
        self.assertEqual(st.holds_word(True), "成立")
        self.assertEqual(st.holds_word(False), "不成立")
        self.assertTrue(st.order_words({"a": 1.0, "b": 2.0}).startswith("b"))
        self.assertTrue(st.order_words({"a": 3.0, "b": 2.0}).startswith("a"))


class TestA4(unittest.TestCase):
    def test_bins(self):
        d = pd.DataFrame({"earn_days_since": [3, 10, 10, 10, 10, 6],
                          "earn_days_to_asof": [40, 0, 5, 6, 16, 15]})
        self.assertEqual(st.a4_bin(d).tolist(), ["财报后 1–5", "财报前 0–5", "财报前 0–5", "财报前 6–15",
                                                 "财报前 16+", "财报前 6–15"])

    def test_pair_events(self):
        E = pd.Timestamp("2022-05-01")
        base = {"ticker": "MU", "E": E, "event": "MU|2022-05-01", "ne": 0}
        X = pd.DataFrame([{**base, "otm_bin": "[0,5%)", "T1b": 0.02, "T1m": 0.03, "T3": 0.01, "yrs": 0.1},
                          {**base, "otm_bin": "[0,5%)", "T1b": 0.00, "T1m": 0.01, "T3": 0.01, "yrs": 0.1},
                          {**base, "otm_bin": "[5,10%)", "T1b": 0.05, "T1m": 0.05, "T3": 0.0, "yrs": 0.1}])
        Y = pd.DataFrame([{**base, "otm_bin": "[0,5%)", "T1b": -0.01, "T1m": 0.0, "T3": 0.0, "yrs": 0.1}])
        e = st.pair_events(X, Y)
        self.assertEqual(len(e), 1)
        self.assertEqual(int(e.n_bins.iloc[0]), 1)                  # 只有共同虚值档
        self.assertAlmostEqual(float(e.d_t1b.iloc[0]), 0.02 / 0.2 - (-0.01 / 0.1), places=12)
        self.assertAlmostEqual(float(e.d_t3.iloc[0]), 0.02 / 0.2, places=12)


class TestTercile(unittest.TestCase):
    def test_balanced(self):
        d = synth(n_q=6, seed=7)
        k = st.ret_tercile(d)
        cnt = pd.Series(k).groupby([d.ticker, d.dte_bin]).value_counts()
        for (tk, dt), g in cnt.groupby(level=[0, 1]):
            self.assertLessEqual(g.max() - g.min(), 1)


class TestV03(unittest.TestCase):
    def _two_stamps(self, S2):
        """一名两戳：第一戳 S = 100，第二戳 S = S2；两戳的 T1/S 与 vega_S 相同。"""
        rows = []
        for i, (t, S) in enumerate(((pd.Timestamp("2020-01-15"), 100.0), (pd.Timestamp("2021-01-15"), S2))):
            y = 4.0 if i == 0 else -1.0
            v = 1e-3
            rows.append({"ticker": "MU", "t": t, "expiry": t + pd.Timedelta(days=30), "dte": 30, "S": S, "bid": 1.0,
                         "vega_S": v, "T1_mid": y * v * S, "T1_bid": y * v * S})
        return st.prep(pd.DataFrame(rows))

    def test_price_level_neutral(self):
        a = self._two_stamps(100.0)
        b = self._two_stamps(2000.0)                                       # 第二戳股价涨 20 倍
        va, vb = (st.ratio_stat(x, "T1m", "vega_S", B=0)["est"] for x in (a, b))
        self.assertAlmostEqual(va, vb, places=12)                         # v0.3：与股价水平无关
        self.assertAlmostEqual(va, 1.5, places=12)
        wa, wb = (st.ratio_stat(x, "T1_mid", "vD", B=0)["est"] for x in (a, b))
        self.assertAlmostEqual(wa, va, places=12)                         # 股价不变时两式相同
        self.assertLess(wb, 0)                                            # v0.2：权重落在高价戳，符号翻转
        self.assertAlmostEqual(wb, (4 * 100 - 1 * 2000) / 2100, places=12)
        one = a.iloc[:1]
        self.assertAlmostEqual(st.ratio_stat(one, "T1m", "vega_S", B=0)["est"],
                               st.ratio_stat(one, "T1_mid", "vD", B=0)["est"], places=12)

    def test_mc_interval(self):
        B = 2000
        lo, hi = st.mc_interval([0.0, 1 / B, 0.3], B)
        self.assertEqual(lo[0], 0.0)
        a = 2 * st.norm.sf(st.Z_MC)
        self.assertAlmostEqual(hi[0], 1 - (a / 2) ** (1 / B), places=6)   # k = 0 的精确上限
        self.assertTrue(lo[1] < 1 / B < hi[1] and hi[1] > 4 / B)          # 1 次越过：上限约 5.7 倍
        self.assertTrue(lo[2] < 0.3 < hi[2])
        self.assertAlmostEqual(hi[2] - 0.3, st.Z_MC * np.sqrt(0.3 * 0.7 / B), delta=2e-3)   # 大 k 时接近正态
        l2, h2 = st.mc_interval([0.01], B, two_sided=True)
        l1, h1 = st.mc_interval([0.005], B)
        self.assertAlmostEqual(h2[0], 2 * h1[0], places=12)
        self.assertTrue(np.isnan(st.mc_interval([np.nan], B)[1][0]))

    def test_trigger(self):
        m = len(st.CELLS)
        fl = 1 / st.N_BOOT
        single = [1 / st.N_BOOT] + [0.5] * (m - 1)
        self.assertEqual(st.check_trigger(single, fl)[0], st.WHY_MC)        # 1 次越过，15 格一族：触发
        self.assertEqual(st.check_trigger([0.0] + [0.5] * (m - 1), fl)[0], st.WHY_MC)
        self.assertEqual(st.check_trigger([1 / st.N_BOOT] + [0.5] * 4, fl)[0], "")   # 5 个一族：不触发
        self.assertEqual(st.check_trigger([0.3] * m, fl)[0], "")
        self.assertEqual(st.check_trigger([0.012, 0.5, 0.9], fl)[0], st.WHY_BAND)
        self.assertGreaterEqual(st.trigger_ratio(1, m), st.R_MC)
        self.assertLess(st.trigger_ratio(1, len(st.HYPS)), st.R_MC)
        self.assertIn("触发", st.trigger_examples())
        # 触发即重算：1 次越过的族调用 B_HIGH 函数，结果按重算判定
        calls = []

        def hi_(vals):
            def f_():
                calls.append(1)
                return vals
            return f_
        r = st.resolve_near(single, fl, hi_([0.0016] + [0.5] * (m - 1)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(r["why"][0], st.WHY_MC)
        self.assertEqual(r["status"][0], "满足")
        self.assertAlmostEqual(r["p_holm_hiB"][0], 0.0016 * m, places=10)
        r = st.resolve_near(single, fl, hi_([0.0034] + [0.5] * (m - 1)))     # 重算后 Holm 约 0.051：跨过
        self.assertEqual(r["status"][0], "不确定")
        r = st.resolve_near(single, fl, hi_([0.006] + [0.5] * (m - 1)))
        self.assertEqual(r["status"][0], "不满足")

    def test_contrib_and_drivers(self):
        d = synth(n_q=10, names=("MU", "INTC", "LITE"), seed=11)
        g = st.name_contrib(d, "T1m")
        self.assertAlmostEqual(g.contrib.sum(), st.ratio_stat(d, "T1m", "vega_S", B=0)["est"], places=10)
        self.assertEqual(set(g.ticker), {"MU", "INTC", "LITE"})
        self.assertTrue((np.diff(g.contrib.to_numpy()) <= 1e-15).all())
        back = st.parse_contrib(st.contrib_str(g))
        np.testing.assert_allclose(back.contrib, g.contrib, rtol=1e-5)
        # 一只主导
        one = "A:30:10:5:5|B:0.3:0.1:50:40|C:-0.6:-0.2:50:40"
        dv = st.drivers(st.parse_contrib(one))
        self.assertEqual(dv["drivers"], ["A"])
        self.assertEqual(dv["drv_thin"], {"A": 5})
        w = st.driver_sentence(one)
        self.assertIn("驱动该格的名字：A（", w)
        self.assertIn("由一只名字驱动", w)
        self.assertIn("A（5）", w)
        self.assertIn("去掉贡献最大的 A 后，其余 2 只名字等权 -0.15（为负）", w)
        # 分散：三只都需要
        spread = "A:3:1:50:40|B:3:1:50:40|C:3:1:50:40"
        w2 = st.driver_sentence(spread)
        self.assertIn("驱动该格的名字：A、B、C（全部 3 只）", w2)
        self.assertNotIn("由一只名字驱动", w2)
        self.assertIn(f"驱动名字格内不同到期都 ≥ {st.MIN_NE_CELL}", w2)
        self.assertIn("（为正）", w2)
        # 估计不为正
        neg = "A:-3:-1:50:40|B:-3:-1:50:40"
        self.assertIn("不定义驱动名字", st.driver_sentence(neg))
        self.assertEqual(st.driver_sentence(np.nan), "")

    def test_coverage(self):
        d = synth(n_q=24, seed=12)                                         # 2020Q1–2025Q4：三段都有
        n = len(d)
        for col, _, _, _ in st.HYPS:
            d[col] = 0.5
            d[st.raw_col(col)] = 1.0
        for col, _ in st.EXPLORE:
            d[col] = 0.5
            d[st.raw_col(col)] = 1.0
        d["G7_cross_eff_asof"] = True
        p1 = (d.period == "P1").to_numpy()
        d.loc[p1, "G3_pct"] = np.nan                                       # P1：分位不足（原始值有）
        d.loc[d.index[:3], "G3"] = np.nan                                  # 前 3 行原始值也缺
        d.loc[d.index[:3], "G3_pct"] = np.nan
        cov = st.coverage(d)
        c = cov[(cov.signal == "G3_pct") & (cov.scope == "合并")].set_index("period")
        self.assertEqual(int(c.loc["all", "n_cand"]), n)
        nd = int((p1 | (np.arange(n) < 3)).sum())
        self.assertEqual(int(c.loc["all", "n_drop"]), nd)
        self.assertEqual(int(c.loc["all", "n_drop_raw"]), 3)
        self.assertEqual(int(c.loc["all", "n_drop_pct"]), nd - 3)
        self.assertAlmostEqual(c.loc["P1", "share_drop"], 1.0)
        self.assertEqual(c.loc["P1", "names_all_dropped"], "INTC MU")
        other = cov[(cov.signal == "G4_pct") & (cov.scope == "合并") & (cov.period == "all")].iloc[0]
        self.assertEqual(int(other.n_drop), 0)
        w = st.coverage_sentence(cov, ["H1", "H2"])
        self.assertIn(f"{st.PLABEL['P1']} 50.0%", w)                     # H1 在 P1 全剔除、H2 不剔除：合计一半
        self.assertIn(f"{st.PLABEL['P2']} 0.0%", w)
        self.assertIn(f"{st.PLABEL['P1']} 最多", w)
        d.loc[p1, "G3_pct"] = 0.5                                          # 翻转：P1 恢复后最多的不再是 P1
        d.loc[(d.period == "P3").to_numpy(), "G4_pct"] = np.nan
        w = st.coverage_sentence(st.coverage(d), ["H1", "H2"])
        self.assertIn(f"{st.PLABEL['P3']} 最多", w)

    def test_lookahead_summary_flip(self):
        la = pd.DataFrame({"id": ["H1", "H2", "H3"], "uses_actual": [True, True, False],
                           "source": ["G3（由 G1_ex 算出）", "G4（cross_J、n_ex）", "G1_pct"]})
        hyp = pd.DataFrame({"id": ["H1", "H2", "H3"], "measure": "mid", "holds": [False, False, False],
                            "verdict": ["不成立"] * 3})
        no = st.lookahead_summary(la, hyp)
        self.assertIn("G1_ex", no)
        self.assertIn("G7 事件波动比", no)
        self.assertIn("“不成立”的判定是保守的", no)
        self.assertNotIn("H3", no)
        hyp.loc[0, ["holds", "verdict"]] = [True, "成立"]
        yes = st.lookahead_summary(la, hyp)
        self.assertNotIn("判定是保守的：", yes)
        self.assertIn("H1 成立", yes)
        self.assertIn("H2 不成立，这一方向是保守的", yes)
        hyp.loc[0, ["holds", "verdict"]] = [False, "不确定"]
        self.assertIn(f"H1 判定{st.UNC_WORD}", st.lookahead_summary(la, hyp))
        self.assertIn("没有前视", st.lookahead_summary(la.assign(uses_actual=False), hyp))

    def test_v2_words_flip(self):
        r = pd.Series({"holds": False, "verdict": "不成立", "v2_est": 1.2, "v2_lo": -2.0, "v2_hi": 4.0, "v2_p_holm": 0.6,
                       "v2_p_holm_bound": False, "v2_holds": False, "v2_verdict": "不成立"})
        self.assertIn("与主口径判定相同", st.v2_words(r))
        r["v2_holds"], r["v2_verdict"] = True, "成立"
        w = st.v2_words(r)
        self.assertIn("成立，与主口径判定不同", w)


def load_results(out: Path) -> dict | None:
    if not all((out / fn).exists() for fn in st.FILES.values()):
        return None
    res = {k: pd.read_csv(out / fn) for k, fn in st.FILES.items()}
    res["quotes"] = st.prior_quotes()
    return res


class TestReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = load_results(st.OUT)
        cls.md = (st.OUT / "STUDY.md").read_text(encoding="utf-8") if (st.OUT / "STUDY.md").exists() else None

    def setUp(self):
        if self.res is None or self.md is None:
            self.skipTest("先运行 study.py")

    def _render(self, res):
        with tempfile.TemporaryDirectory() as td:
            return st.write_study(res, {"run_utc": "test"}, Path(td))

    def test_flip_a1(self):
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        res["a1_family"]["is_pass"] = False
        txt = self._render(res)
        concl = txt.split("## 1.")[0]
        self.assertEqual(concl.count("的格：无。"), 4)
        self.assertNotIn("| 贵 |", txt)
        res["a1_family"]["is_pass"] = True
        res["a1_family"]["cw_pass"] = True
        res["a1_family"]["rn_pass"] = True
        res["a1_family"]["v2_pass"] = True
        txt = self._render(res)
        self.assertNotIn("的格：无。", txt.split("## 1.")[0])
        self.assertIn("| 贵 |", txt)
        self.assertIn("三项敏感性也满足同一判定", txt.split("## 1.")[0])
        self.assertNotIn("依赖名字等权", txt)
        res["a1_family"]["cw_pass"] = False
        txt = self._render(res)
        self.assertIn("| 贵（敏感性未满足） |", txt)
        self.assertIn("合约加权 敏感性未满足同一判定", txt.split("## 1.")[0])
        self.assertNotIn("三项敏感性也满足同一判定", txt.split("## 1.")[0])
        self.assertNotIn("v0.3 的每 1 元股价口径", txt.split("## 1.")[0])
        res["a1_family"]["cw_pass"] = True
        res["a1_family"]["v2_pass"] = False
        concl = self._render(res).split("## 1.")[0]
        self.assertIn("v0.2 公式 敏感性未满足同一判定", concl)
        self.assertIn("依赖 v0.3 的每 1 元股价口径", concl)
        self.assertNotIn("依赖名字等权", concl)

    def test_flip_seed_and_bound(self):
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        fam = res["a1_family"]
        i = fam.index[0]
        fam["is_pass"] = False
        fam["is_uncertain"] = False                     # 只留下被改动的一格进入 §0
        fam.loc[i, ["is_pass", "p_holm", "p_holm_bound", "seed_n", "seed_pass"]] = [True, 0.045, False, 20, 8]
        concl = self._render(res).split("## 1.")[0]
        self.assertIn("8/20 个 Holm 后 p < 0.05，结论随种子变化", concl)
        fam.loc[i, "seed_pass"] = 20
        concl = self._render(res).split("## 1.")[0]
        self.assertIn("20/20 个 Holm 后 p < 0.05，全部种子一致", concl)
        fam.loc[i, ["p_holm", "p_holm_bound"]] = [len(st.CELLS) / st.N_BOOT, True]
        concl = self._render(res).split("## 1.")[0]
        self.assertIn(f"Holm p < {len(st.CELLS) / st.N_BOOT:.4f}", concl)
        self.assertNotIn("个种子", concl.split("A2 预先规定")[0])

    def test_flip_lookahead(self):
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        res["a2_hyp"]["holds"] = False
        txt = self._render(res)
        s41 = txt.split("### 4.1")[1].split("### 4.2")[0]
        self.assertNotIn("须用时点一致的信号复核", s41)
        res["a2_hyp"]["holds"] = True
        s41 = self._render(res).split("### 4.1")[1].split("### 4.2")[0]
        n_used = int(res["a2_lookahead"].uses_actual.sum())
        self.assertEqual(s41.count("须用时点一致的信号复核"), n_used)
        self.assertIn("前视", self.md.split("## 7.")[1])

    def test_flip_h(self):
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        res["a2_hyp"]["holds"] = False
        res["a2_hyp"]["why_not"] = "x"
        self.assertNotIn("**成立**", self._render(res))
        res["a2_hyp"]["holds"] = True
        res["a2_hyp"]["why_not"] = ""
        txt = self._render(res)
        for hid in ("H1", "H2", "H3", "H4", "H5"):
            self.assertRegex(txt, rf"{hid}（[^\n]*：\*\*成立\*\*")

    def test_premium_needs_t3(self):
        """§1 PR1：§0 中写权利金的行必须同时写 T3；翻转 T3 数值后文字随之变化。"""
        concl = self.md.split("## 1.")[0].split("## 0.")[1]
        for ln in concl.splitlines():
            if "权利金" in ln:
                self.assertIn("T3", ln, ln[:80])
                self.assertLess(ln.index("T3"), ln.index("权利金"), ln[:80])
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        fam = res["a1_family"]
        fam["is_pass"] = True
        fam["T3_mean"], fam["T3_ann"] = -0.0123, 0.0456
        concl = self._render(res).split("## 1.")[0]
        self.assertIn("均值 -1.230%", concl)
        self.assertIn("年化 T3 +4.56%", concl)
        for ln in concl.splitlines():
            if "权利金" in ln:
                self.assertIn("T3", ln)

    def test_flip_name_rule(self):
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        nm = res["a1_names"]
        tot = (nm.period == "all") & (nm.otm_bin == "全部") & (nm.dte_bin == "全部")
        sc = st.NAME_RULE_SCOPES[0]
        members = st.SCOPES[sc]
        nm.loc[tot & nm.ticker.isin(members), "n_ne"] = st.MIN_NE_NAME + 5
        s33 = self._render(res).split("### 3.3")[1].split("### 3.4")[0]
        self.assertIn(f"< {st.MIN_NE_NAME} 的名字：无", s33)
        self.assertIn(f"| {sc}（探索） |", s33)
        self.assertNotIn(f"| {sc}（只列数字） |", s33)
        nm.loc[tot & (nm.ticker == members[0]), "n_ne"] = st.MIN_NE_NAME - 1
        s33 = self._render(res).split("### 3.3")[1].split("### 3.4")[0]
        self.assertIn(f"其中 < {st.MIN_NE_NAME} 的名字：{members[0]}。", s33)
        self.assertIn(f"| {sc}（只列数字） |", s33)
        self.assertNotIn(f"| {sc}（探索） |", s33)
        # 实际输出与 a1_names 一致
        s33 = self.md.split("### 3.3")[1].split("### 3.4")[0]
        n0 = self.res["a1_names"]
        n0 = n0[(n0.period == "all") & (n0.otm_bin == "全部") & (n0.dte_bin == "全部")].set_index("ticker")["n_ne"]
        for t in members:
            self.assertIn(f"{t} {int(n0[t])}", s33)

    def test_flip_uncertain(self):
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        fam = res["a1_family"]
        fam["is_pass"], fam["is_uncertain"] = False, False
        i = fam.index[(fam.scope == "合并") & (fam.measure == "bid")][0]
        fam.loc[i, ["is_uncertain", "p_status", "p_raw_hiB", "p_holm_hiB", "p_holm_hiB_lo", "p_holm_hiB_hi", "p_holm"]] = \
            [True, "不确定", 0.0034, 0.051, 0.046, 0.056, 0.045]
        txt = self._render(res)
        concl = txt.split("## 1.")[0]
        self.assertIn(f"判定{st.UNC_WORD}的格", concl)
        self.assertIn("区间跨过 0.05", concl)
        self.assertEqual(concl.count("的格：无。"), 4)
        self.assertIn(f"| {st.UNC_WORD} |", txt)
        fam.loc[i, ["is_uncertain", "is_pass", "p_status"]] = [False, True, "满足"]
        concl = self._render(res).split("## 1.")[0]
        self.assertNotIn(f"判定{st.UNC_WORD}的格", concl)
        self.assertEqual(concl.count("的格：无。"), 3)
        # 真实输出：接近阈值且重算后跨过阈值的格不得写成满足
        f0 = self.res["a1_family"]
        u = f0[f0.p_status == "不确定"]
        self.assertFalse(st.col_truthy(u, "is_pass").any())

    def test_word_rules(self):
        lines = self.md.splitlines()
        sec = None
        for ln in lines:
            if ln.startswith("## "):
                sec = ln
            if "贵" in ln:
                ok = ("A1" in ln) or (sec or "").startswith("## 3. A1") or ("RF §2" in ln)
                self.assertTrue(ok, f"“贵”出现在 A1 语境之外：{ln[:80]}")
            if "T4" in ln:
                self.assertIn("T3", ln, f"写 T4 的行没有 T3：{ln[:80]}")
        # 除 A1 一族与预先规定的判定外，其余小节标“探索”
        for head in ("### 3.3", "### 3.4", "### 3.5", "### 4.2", "### 4.3", "### 5.1", "### 5.2", "## 6. A5"):
            h = [ln for ln in lines if ln.startswith(head)]
            self.assertTrue(h and ("探索" in h[0]), head)

    def test_numbers_match_csv(self):
        c = self.res["a1_cells"]
        tot = c[(c.scope == "合并") & (c.period == "all") & (c.monthly == "all") & (c.otm_bin == "全部") & (c.dte_bin == "全部")].iloc[0]
        self.assertIn(f"合并组全部格 T1_vol mid {st.f(tot.mid)} {st.ci(tot.mid_lo, tot.mid_hi)}", self.md)
        san = pd.read_csv(rp.OUT / "t1_sanity.csv")
        s = san[(san.scope == "合并") & (san.period == "all")].iloc[0]
        self.assertAlmostEqual(tot.mid, s.mid_ew, places=9)
        self.assertAlmostEqual(tot.bid, s.bid_ew, places=9)
        q = self.res["quotes"]
        self.assertIn(q["RF"][10], self.md)
        self.assertIn(q["T"][2], self.md)

    def test_v03_report(self):
        head = self.md.split("## 0.")[0]
        self.assertIn("SPEC.md` v0.3", head)
        self.assertIn("每名 Σ(T1/S_t)/Σvega_S", head)
        self.assertIn("v0.2 的 ΣT1/Σ(vega_S·S_t)（按美元 vega 加权）只作敏感性", head)
        dev = self.md.split("## 7.")[1]
        self.assertIn("SPEC v0.3 §1", dev)
        # §0：持仓组通过或“不确定”的格旁边写名字构成，名字取自 name_contrib
        fam = self.res["a1_family"]
        hc = fam[(fam.scope == "持仓组") & (st.col_truthy(fam, "is_pass") | st.col_truthy(fam, "is_uncertain"))]
        concl = self.md.split("## 1.")[0]
        for _, r in hc.iterrows():
            dv = st.drivers(st.parse_contrib(r.name_contrib))
            self.assertIn(f"{r.otm_bin}×{r.dte_bin} 天的名字构成", concl)
            if dv["drivers"]:
                self.assertIn("驱动该格的名字：" + "、".join(dv["drivers"]), concl)
        # 翻转：去掉 name_contrib 后不写名字构成
        res = {k: (v.copy() if isinstance(v, pd.DataFrame) else v) for k, v in self.res.items()}
        res["a1_family"]["name_contrib"] = np.nan
        self.assertNotIn("的名字构成", self._render(res))
        # §4.5 覆盖表与 §0 的覆盖句
        s45 = self.md.split("### 4.5")[1].split("## 5.")[0]
        cov = self.res["a2_coverage"]
        x = cov[(cov.signal == "G3_pct") & (cov.scope == "合并") & (cov.period == "P1")].iloc[0]
        self.assertIn(f"{st.share(x.share_drop)}（{st.share(x.share_drop_pct)}）/ {int(x.n_cand):,}", s45)
        self.assertIn(st.coverage_sentence(cov, [h[1] for h in st.HYPS]), concl)
        # 前视总括：§0、§4.1、§7 都有，且与判定一致
        summ = st.lookahead_summary(self.res["a2_lookahead"], self.res["a2_hyp"])
        self.assertEqual(self.md.count(summ), 3)
        for nm_ in ("G3", "G4", "G1_ex", "G7 事件波动比"):
            self.assertIn(nm_, summ)
        if not self.res["a2_hyp"][self.res["a2_hyp"].measure == "mid"].holds.map(st._truthy).any():
            self.assertIn("“不成立”的判定是保守的", summ)
        # H 的 v0.2 敏感性与 CSV 一致
        h = self.res["a2_hyp"]
        for r in h[h.measure == "mid"].itertuples():
            self.assertIn(f"v0.2 公式 ΣT1/Σ(vega_S·S_t) 敏感性：Q5 − Q1 {st.f(r.v2_est)}", concl)

    def test_manifest(self):
        m = json.loads((st.OUT / "run_manifest_study.json").read_text(encoding="utf-8"))
        for k in ("inputs_sha256", "code_sha256", "parameters", "run_utc", "outputs"):
            self.assertIn(k, m)
        for relp, h in m["outputs"].items():
            self.assertEqual(hashlib.sha256((ROOT / relp).read_bytes()).hexdigest(), h, relp)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


if __name__ == "__main__":
    prog = unittest.main(exit=False, verbosity=1)
    r = prog.result
    out = st.OUT
    if out.exists():
        (out / "run_manifest_test_study.json").write_text(json.dumps({
            "script": "src/cc14/rich/tests/test_study.py", "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "code_sha256": {st.rel(Path(__file__)): _sha(Path(__file__)), st.rel(Path(st.__file__)): _sha(Path(st.__file__))},
            "inputs_sha256": {st.rel(p): _sha(p) for p in [rp.PANEL, out / "STUDY.md", out / "run_manifest_study.json"] if p.exists()},
            "tests_run": r.testsRun, "failures": len(r.failures), "errors": len(r.errors), "skipped": len(r.skipped),
            "passed": r.wasSuccessful()}, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if r.wasSuccessful() else 1)
