"""cc14 财报跳空（src/cc14/model/jumps.py）与跳空研究辅助函数（src/cc14/study/jump_study.py）的测试。

运行（项目根目录；本机没有 pytest，用 unittest）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc14/study/tests -p "test_jumps.py" -v

覆盖：
 (1) J = ln(adj_close[d1]/adj_close[d_prev])，d_prev/d/d1 为相邻交易日（直接读价格文件核对）
 (2) 时点一致：jump_params(t) 只用 d1 ≤ t 的事件；越过某次 d1 时本股 n 恰好 +1；池统计与手算一致
 (3) 收缩公式与 n < 2 的退化；CBRS/NBIS/TEM 的 s_pool 特例
 (4) 形状样本：每只名字内 u 的均值 0、sd 1；节点归一 Σ w·e^J = 1（shrunk 与 own）
 (5) §5 未来合约规则（cross、n_ex）与 next_event
 (6) 与 core.Pricer 的衔接：K → 0 时 E[(S_T − K)^+] → F（跳空归一后远期不变）
 (7) 2021 年前形状样本退化的标注
 (8) 研究辅助：隐含 σ_E 与 vol.chain_iv30 / sigma_current.csv 一致（真实链）；pre_post 即规格公式；历史行可复现；两日换算；跨式报价
 (9) 报告第 8 条：三种读数并列，没有 CI 或方向不一致时不下方向结论
 (10) 报告里的方向与比较句由数据判定（非事件 vs 跳空、尺度偏低/偏高、似然差显著性、隐含/s）；成稿与 CSV 一致
"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "cc14" / "study"))
from cc14.model import common, core, jumps, vol  # noqa: E402
import jump_study as js  # noqa: E402

ASOF = common.ASOF


class TestEvents(unittest.TestCase):
    def test_J_matches_prices(self):
        raw = pd.read_csv(common.CC / "prices_daily.csv", parse_dates=["date"])
        ev = jumps.history(ASOF)
        rng = np.random.default_rng(1)
        s = common.sessions()
        for i in rng.choice(len(ev), 40, replace=False):
            e = ev.iloc[i]
            p = raw[raw.ticker == e.ticker].set_index("date").adj_close
            self.assertAlmostEqual(e.J, math.log(p[e.d1] / p[e.d_prev]), places=12)
            k = s.get_loc(e.d)
            self.assertEqual(s[k - 1], e.d_prev)
            self.assertEqual(s[k + 1], e.d1)
            self.assertGreaterEqual(e.d, e.announce)

    def test_no_duplicate_windows(self):
        ev = jumps.all_events()
        self.assertFalse(ev.duplicated(["ticker", "d"]).any())


class TestPointInTime(unittest.TestCase):
    def test_history_cutoff(self):
        t = pd.Timestamp("2023-06-30")
        self.assertTrue((jumps.history(t).d1 <= t).all())

    def test_n_increments_at_d1(self):
        e = jumps.history(ASOF, ["INTC"]).iloc[20]
        before = jumps.jump_params("INTC", e.d1 - pd.Timedelta(days=1))
        after = jumps.jump_params("INTC", e.d1)
        self.assertEqual(after.n, before.n + 1)

    def test_pool_stats_manual(self):
        t = pd.Timestamp("2024-03-15")
        ev = jumps.all_events()
        h = ev[ev.valid & (ev.d1 <= t)]
        st = jumps.pool_state(t).stats
        for tk in ["MU", "LITE", "NVDA", "BE"]:
            J = h[h.ticker == tk].J
            self.assertEqual(st.loc[tk, "n"], len(J))
            self.assertAlmostEqual(st.loc[tk, "sd"], J.std(ddof=1), places=12)

    def test_future_prices_do_not_enter(self):
        # t 当天之后的事件（d1 > t）不影响形状样本大小
        t = pd.Timestamp("2025-06-30")
        ps = jumps.pool_state(t)
        h = jumps.history(t)
        elig = ps.stats.index[ps.stats.n >= jumps.MIN_SHAPE_EVENTS]
        self.assertEqual(ps.U.size, int(h.ticker.isin(elig).sum()))


class TestScale(unittest.TestCase):
    def test_shrink_formula(self):
        self.assertAlmostEqual(jumps.shrunk_scale(10, 0.2, 0.1, 8), math.sqrt((10 * 0.04 + 8 * 0.01) / 18), places=15)
        self.assertEqual(jumps.shrunk_scale(1, 0.3, 0.1), 0.1)
        self.assertEqual(jumps.shrunk_scale(0, float("nan"), 0.1), 0.1)

    def test_params_consistent(self):
        for tk in common.TICKERS14:
            jp = jumps.jump_params(tk, ASOF)
            self.assertAlmostEqual(jp.s, jumps.shrunk_scale(jp.n, jp.s_own, jp.s_pool, 8), places=15)
            self.assertEqual(jp.small_sample, jp.n < 12)
            self.assertEqual(jp.own is not None, jp.n >= 12)

    def test_special_pool(self):
        st = jumps.pool_state(ASOF)
        ok = st.stats[(st.stats.n >= jumps.MIN_SD_EVENTS)]
        s_all = ok.sd.median()
        ref = ok.loc[[x for x in jumps.SPECIAL_REF if x in ok.index]].sd.median()
        for tk in ["CBRS", "NBIS", "TEM"]:
            self.assertAlmostEqual(jumps.jump_params(tk, ASOF).s_pool, max(ref, s_all), places=15)
        for tk in ["MU", "INTC", "BE"]:
            self.assertAlmostEqual(jumps.jump_params(tk, ASOF).s_pool, s_all, places=15)


class TestShapeNodes(unittest.TestCase):
    def test_u_standardized(self):
        shp, _ = js.build_shape(None)
        for tk, g in shp.groupby("ticker"):
            self.assertAlmostEqual(g.u.mean(), 0.0, places=10)
            self.assertAlmostEqual(g.u.std(ddof=1), 1.0, places=10)

    def test_nodes_normalized(self):
        for tk in common.TICKERS14:
            jp = jumps.jump_params(tk, ASOF)
            for v in ["shrunk"] + (["own"] if jp.own is not None else []):
                x, w = jp.nodes(v)
                self.assertAlmostEqual(float(w @ np.exp(x)), 1.0, places=12)
                self.assertAlmostEqual(float(w.sum()), 1.0, places=12)
            m, sd = jp.shape.mean_sd(jp.s)
            self.assertAlmostEqual(m, 0.0, places=10)

    def test_own_requires_12(self):
        with self.assertRaises(ValueError):
            jumps.jump_params("CBRS", ASOF).nodes("own")


class TestFutureRules(unittest.TestCase):
    """MU 下一次：公布 09-30（AMC），d = 09-30，d1 = 10-01。"""

    def test_next_event(self):
        ne = jumps.next_event("MU", ASOF)
        self.assertEqual(ne["d"], pd.Timestamp("2026-09-30"))
        self.assertEqual(ne["d1"], pd.Timestamp("2026-10-01"))
        self.assertTrue(ne["confirmed"])
        # t = d 当天，事件尚未完成（d1 > t），仍是下一次
        self.assertEqual(jumps.next_event("MU", "2026-09-30")["d"], pd.Timestamp("2026-09-30"))
        self.assertIsNone(jumps.next_event("MU", "2026-10-01"))     # 文件里只有下一次，之后没有
        self.assertEqual(jumps.next_event("MU", "2026-06-24")["d"], pd.Timestamp("2026-06-24"))
        for tk in common.TICKERS14:
            self.assertGreater(jumps.next_event(tk, ASOF)["d1"], ASOF)

    def test_cross_rules(self):
        c = jumps.cross_info("MU", ASOF, "2026-09-29")
        self.assertEqual((c["cross"], c["n_ex"]), (False, 0))
        c = jumps.cross_info("MU", ASOF, "2026-09-30")          # d ≤ e < d1
        self.assertEqual((c["cross"], c["n_ex"]), (False, 1))
        c = jumps.cross_info("MU", ASOF, "2026-10-02")          # t < d1 ≤ e
        self.assertEqual((c["cross"], c["n_ex"], c["n_events"]), (True, 2, 1))
        c = jumps.cross_info("MU", "2026-09-30", "2026-10-02")  # t = d：只剩 d1 在 (t, e]
        self.assertEqual((c["cross"], c["n_ex"]), (True, 1))
        d, s, cross, n_ex = jumps.jump_dist_for("MU", ASOF, "2026-09-29")
        self.assertIsNone(d)
        d, s, cross, n_ex = jumps.jump_dist_for("MU", ASOF, "2026-11-20")
        self.assertTrue(cross)
        self.assertAlmostEqual(s, jumps.jump_params("MU", ASOF).s)

    def test_unconfirmed_flag(self):
        c = jumps.cross_info("INTC", ASOF, "2026-11-20")
        self.assertTrue(c["cross"])
        self.assertTrue(c["any_unconfirmed"])


class TestPricerBridge(unittest.TestCase):
    def test_forward_preserved(self):
        d, s, cross, n_ex = jumps.jump_dist_for("NBIS", ASOF, "2026-11-20")
        S, T, r, mu = 238.38, 56 / 365, 0.04, 0.10
        N = common.sessions_between(ASOF, "2026-11-20")
        pr = core.make_pricer(S, np.array([1e-6]), T, r, 0.6, N=N, n_ex=n_ex, cross=np.array([cross]),
                              jumps=d, jump_scale=s)
        m = pr.moments(mu)
        self.assertAlmostEqual(float(m["C"][0]) / (S * math.exp(mu * T)), 1.0, places=6)


class TestEarlyFallback(unittest.TestCase):
    def test_degenerate_shape(self):
        jp = jumps.jump_params("MU", "2019-09-30")
        self.assertIn("退化", jp.shape_mode)
        self.assertIn("形状样本", jp.flag)
        self.assertTrue(np.isfinite(jp.s))
        jp = jumps.jump_params("MU", ASOF)
        self.assertEqual(jp.shape_mode, "≥12")


class TestImpliedHelpers(unittest.TestCase):
    """隐含 σ_E 只有一个口径：vol.atm_term + vol.iv30_ex_event（当前链经 vol.chain_iv30）。"""

    def test_two_day(self):
        self.assertAlmostEqual(js.two_day(0.08, 0.5), math.sqrt(0.08 ** 2 + 0.25 * 2 / 252), places=12)
        self.assertAlmostEqual(js.two_day(0.0, 0.5), 0.5 * math.sqrt(2 / 252), places=12)   # 事件方差置 0
        self.assertTrue(np.isnan(js.two_day(float("nan"), 0.5)))

    def test_current_equals_vol(self):
        """implied_vs_realized_current.csv 的 σ_E、IV30_ex 与 vol.chain_iv30 现场结果、vol 研究的 sigma_current.csv 一致（真实 09-25 链）。"""
        cur = pd.read_csv(common.RESEARCH / "jumps" / "implied_vs_realized_current.csv").set_index("ticker")
        vc = pd.read_csv(common.RESEARCH / "vol" / "sigma_current.csv").set_index("ticker")
        self.assertEqual(sorted(cur.index), sorted(common.TICKERS14))
        for tk in common.TICKERS14:
            v = vol.chain_iv30(tk, ASOF)
            with self.subTest(tk=tk):
                self.assertTrue(bool(cur.loc[tk, "event_matches_vol"]))
                self.assertEqual(cur.loc[tk, "iv_case"], v["iv_case"])
                for mine, live, csv in [("sigma_E", v["sigma_E"], vc.loc[tk, "sigma_E_implied"]),
                                        ("iv30_ex", v["iv30_ex"], vc.loc[tk, "iv30_ex"])]:
                    self.assertAlmostEqual(cur.loc[tk, mine], live, delta=1e-5 * max(1.0, abs(live)))
                    self.assertAlmostEqual(cur.loc[tk, mine], csv, delta=1e-5 * max(1.0, abs(live)))
                s = cur.loc[tk, "s_model"]
                self.assertEqual(bool(cur.loc[tk, "flag_gt_1p5s"]), js.two_day(v["sigma_E"], v["iv30_ex"]) > jumps.FLAG_RATIO * s)

    def test_prepost_is_spec_formula(self):
        """pre_post 情形下 vol.iv30_ex_event 的 σ_E² 即规格 §5 公式 T_post·(IV_post² − IV_pre²)（INTC 真实链）。"""
        tk = "INTC"
        c = common.load_chain(tk)
        S = float(common.load_prices("close_raw", [tk])[tk].loc[:ASOF].dropna().iloc[-1])
        dv = common.load_dividends()
        term = vol.atm_term(c, ASOF, common.rate(ASOF), S, dv[dv.ticker == tk][["ex_date", "amount"]])
        ne = jumps.next_event(tk, ASOF)
        res = vol.iv30_ex_event(term, common.event_windows(tk), ASOF)
        self.assertEqual(res["iv_case"], "pre_post")
        pre = term[(term.expiry < ne["d"]) & (term.dte >= vol.IV_PRE_MIN_DTE)].iloc[-1]
        post = term[term.expiry >= ne["d1"]].iloc[0]
        var = post["T"] * (post.atm_iv ** 2 - pre.atm_iv ** 2)
        self.assertGreater(var, 0)
        self.assertAlmostEqual(res["sigma_E"], math.sqrt(var), places=12)

    def test_hist_rows_reproduce(self):
        """历史表的 σ_E 可由同一戳上的 vol.atm_term + iv30_ex_event 复现（每棵树抽 4 行）。"""
        h = pd.read_csv(common.RESEARCH / "jumps" / "implied_vs_realized_hist.csv",
                        parse_dates=["stamp", "stamp_trade_date", "d"]).dropna(subset=["sigma_E"])
        dv = common.load_dividends()
        # 两棵树各抽行（tree 列记录该行来自哪棵 DoltHub 树）
        pick = pd.concat([g.sample(min(4, len(g)), random_state=3) for _, g in h.groupby("tree")])
        for _, r in pick.iterrows():
            f = common.ROOT / r.tree / "option_chain" / r.ticker / f"{r.stamp.date()}.csv"
            c = pd.read_csv(f)
            c["expiry"] = pd.to_datetime(c["expiry"])
            td = r.stamp_trade_date
            S = float(common.load_prices("close_raw", [r.ticker])[r.ticker].loc[td])
            term = vol.atm_term(c, td, common.rate(td), S, dv[dv.ticker == r.ticker][["ex_date", "amount"]])
            res = vol.iv30_ex_event(term, common.event_windows(r.ticker), td)
            with self.subTest(tk=r.ticker, d=str(r.d.date())):
                self.assertEqual(pd.Timestamp(res["event_d"]), r.d)
                self.assertAlmostEqual(res["sigma_E"], r.sigma_E, delta=1e-5 * max(1.0, r.sigma_E))
                self.assertAlmostEqual(js.two_day(res["sigma_E"], res["iv30_ex"]), r.sigma_J2d, delta=1e-5)

    def test_straddle_quote(self):
        e = pd.Timestamp("2026-10-16")
        c = pd.DataFrame({"expiry": e, "strike": [95.0, 95.0, 100.0, 100.0, 105.0, 105.0],
                          "option_type": ["C", "P"] * 3, "bid": [7, 2, 4, 4, 2, 7], "ask": [8, 3, 5, 5, 3, 8]})
        q = js.straddle_quote(c, 99.0, e)
        self.assertEqual(q["K"], 100.0)
        self.assertAlmostEqual(q["mid"], 9.0)
        self.assertAlmostEqual(q["bid"], 8.0)


class TestRecentItem(unittest.TestCase):
    """报告第 8 条（近段读数）：跨式、canon、prepost 三者并列；只有全部有 CI 且一致才下方向结论。"""

    @staticmethod
    def _G(st, cn, pp, ci):
        rows = []
        for m, v in [("straddle", st), ("canon", cn), ("prepost", pp)]:
            lo, hi = (v * 0.8, v * 1.2) if ci else (np.nan, np.nan)
            r = {"method": m, "group": "十四只", "period": "P3", "n_events_with_implied": 20, "n_quarters": 7,
                 "var_ratio": v, "var_ratio_ci_lo": lo, "var_ratio_ci_hi": hi,
                 "payoff_to_mid": v, "payoff_to_mid_ci_lo": lo, "payoff_to_mid_ci_hi": hi,
                 "seller_bid_mean_pct": -0.01, "mean_days_to_e1": 14.0}
            rows.append(r)
        return pd.DataFrame(rows).set_index(["method", "group", "period"])

    @staticmethod
    def _hist():
        return pd.DataFrame({"group": "十四只", "period": "P3", "st_mid_pct": [0.1, 0.1],
                             "S_close_raw": [100.0, 100.0], "st_S_e1": [120.0, 90.0], "J": [0.05, -0.02]})

    def test_no_ci_no_direction(self):
        t = js.recent_item(self._G(1.28, 0.55, 0.79, ci=False), self._hist(), "十四只", "P3")
        for x in ["1.28", "0.55", "0.79", "无法判定"]:
            self.assertIn(x, t)
        self.assertNotIn("偏便宜。", t)
        self.assertNotIn("一致指向", t)
        # 非事件部分：|ln(1.2) − 0.05|、|ln(0.9) + 0.02| 的平均
        ne = (abs(math.log(1.2) - 0.05) + abs(math.log(0.9) + 0.02)) / 2
        self.assertIn(f"{ne:.3f}", t)

    def test_disagree_with_ci(self):
        t = js.recent_item(self._G(1.5, 0.5, 0.79, ci=True), self._hist(), "十四只", "P3")
        self.assertIn("无法判定", t)

    def test_agree_with_ci(self):
        t = js.recent_item(self._G(0.5, 0.5, 0.6, ci=True), self._hist(), "十四只", "P3")
        self.assertIn("一致指向偏贵", t)

    def test_read_direction(self):
        self.assertEqual(js.read_direction(0.5, 0.4, 0.9), "偏贵")
        self.assertEqual(js.read_direction(1.5, 1.1, 1.9), "偏便宜")
        self.assertEqual(js.read_direction(1.0, 0.8, 1.2), "CI 含 1")
        self.assertEqual(js.read_direction(1.28, np.nan, np.nan), "无 CI")


class TestReportDirections(unittest.TestCase):
    """报告中陈述方向或比较的句子必须随数据翻转，不得写死。"""

    @staticmethod
    def _hist(S_e1, J):
        n = len(J)
        return pd.DataFrame({"group": "十四只", "period": "P3", "st_mid_pct": [0.1] * n,
                             "S_close_raw": [100.0] * n, "st_S_e1": S_e1, "J": J})

    def test_nonevent_both_directions(self):
        big = js.nonevent_sentence(self._hist([120.0, 90.0], [0.05, -0.02]), 14.0)     # 非事件 0.109 > |J| 0.035
        self.assertIn("非事件部分大于跳空本身", big)
        # S_e1 ≈ S·e^J：非事件部分接近 0，跳空更大
        small = js.nonevent_sentence(self._hist([100 * math.exp(0.10) * 1.01, 100 * math.exp(-0.08)], [0.10, -0.08]), 14.0)
        self.assertIn("跳空大于非事件部分", small)
        self.assertNotIn("非事件部分大于跳空本身", small)
        self.assertEqual(js.nonevent_sentence(self._hist([], []), 14.0), "")

    def test_shape_verdict_flips(self):
        self.assertIn("明显厚尾", js.shape_verdict(2.0))
        self.assertIn("轻度厚尾", js.shape_verdict(0.4))
        self.assertIn("不厚于正态", js.shape_verdict(-0.2))
        self.assertNotIn("厚尾；", js.shape_verdict(-0.2))

    def test_readers(self):
        self.assertEqual(js.nll_read(0.01, 0.05), "显著更差")
        self.assertEqual(js.nll_read(-0.05, -0.01), "显著更好")
        self.assertEqual(js.nll_read(-0.01, 0.01), "差别不显著")
        self.assertEqual(js.nll_read(np.nan, np.nan), "无 CI")
        self.assertEqual(js.scale_read(1.1, 2.0), "s 偏低")
        self.assertEqual(js.scale_read(0.5, 0.9), "s 偏高")
        self.assertEqual(js.scale_read(0.8, 1.3), "CI 含 1")
        self.assertEqual(js.sign_read(0.001, 0.02), "显著为正")
        self.assertEqual(js.sign_read(-0.02, -0.001), "显著为负")

    @staticmethod
    def _P(vr, lo, hi, rec=(1.0, 1.0), vn=(1.0, 1.0), dnll=(0.0, -0.01, 0.01)):
        rows = []
        for per in ["all", "P1", "P2", "P3", "P23"]:
            r = {"period": per, "subset": "全部", "n_events": 100, "n_quarters": 15,
                 "var_ratio_k8": vr, "var_ratio_k8_ci_lo": lo, "var_ratio_k8_ci_hi": hi,
                 "var_ratio_rec12": rec[0] if per == "P2" else rec[1], "var_ratio_volnorm": vn[0] if per == "P2" else vn[1]}
            for c in ["s_k0", "s_pool", "s_k4", "s_k16", "s_rec12", "s_volnorm"]:
                r[f"dnll_{c}_vs_k8"], r[f"dnll_{c}_ci_lo"], r[f"dnll_{c}_ci_hi"] = dnll
            rows.append(r)
        return pd.DataFrame(rows).set_index(["period", "subset"])

    def test_item4_flips(self):
        d, t = js.item4_text(self._P(1.7, 1.3, 2.1))
        self.assertEqual(d, "s 偏低")
        self.assertIn("尺度偏低", t)
        self.assertIn("偏乐观", t)
        d, t = js.item4_text(self._P(0.6, 0.45, 0.8))
        self.assertEqual(d, "s 偏高")
        self.assertIn("尺度偏高", t)
        self.assertNotIn("偏乐观", t)
        self.assertIn("方差只有 s² 的", t)                      # P2、P3 点估计都 < 1
        _, t = js.item4_text(self._P(1.05, 0.5, 0.9))           # CI < 1 但分段点估计 > 1：不得写"只有"
        self.assertNotIn("方差只有", t)
        self.assertIn("方差是 s² 的", t)
        d, t = js.item4_text(self._P(1.1, 0.8, 1.4))
        self.assertEqual(d, "CI 含 1")
        self.assertIn("不能排除校准", t)
        self.assertNotIn("对卖方的含义", t)
        # 敏感性尺度：两段都更接近 1 且似然显著更好 ⇒ 判为稳定改善
        _, t = js.item4_text(self._P(1.7, 1.3, 2.1, rec=(1.2, 1.1), dnll=(-0.05, -0.08, -0.02)))
        self.assertIn("只用最近 12 次在两段都更接近校准", t.replace("、按事件前波动标准化", ""))
        _, t = js.item4_text(self._P(1.7, 1.3, 2.1, rec=(1.9, 1.5)))
        self.assertIn("两者都不能稳定改善", t)

    def test_item3_flips(self):
        a = self._P(1.0, 0.9, 1.1, dnll=(0.03, 0.01, 0.05)).loc[("all", "全部")]
        t = js.item3_text(a)
        self.assertIn("收缩显著优于纯本股与纯池化", t)
        a = self._P(1.0, 0.9, 1.1, dnll=(-0.03, -0.05, -0.01)).loc[("all", "全部")]
        t = js.item3_text(a)
        self.assertIn("显著优于 k = 8", t)
        self.assertNotIn("收缩显著优于", t)

    def test_item5_band(self):
        def cur(r):
            return pd.DataFrame({"ticker": list("ABC"), "ratio_J2d_to_s": r, "flag_gt_1p5s": [False] * 3,
                                 "flag_gt_1p5s_literal": [False] * 3})
        self.assertIn("大体一致", js.item5_text(cur([0.9, 1.0, 1.1]), "s 偏低"))
        self.assertIn("系统性高于", js.item5_text(cur([1.4, 1.5, 1.45]), "CI 含 1"))
        self.assertIn("系统性低于", js.item5_text(cur([0.5, 0.6, 0.7]), "CI 含 1"))

    def test_boundary_flips(self):
        def G(r, lo, hi):
            return pd.DataFrame([{"method": "straddle", "group": "合并", "period": "all", "payoff_to_mid": r,
                                  "payoff_to_mid_ci_lo": lo, "payoff_to_mid_ci_hi": hi}]).set_index(["method", "group", "period"])
        t = js.boundary_text(G(0.98, 0.85, 1.12))
        self.assertIn("跨式未见偏贵或偏便宜（CI 含 1）", t)
        self.assertIn("不代表价外 call 公平", t)
        t = js.boundary_text(G(0.7, 0.6, 0.85))
        self.assertIn("跨式偏贵", t)
        self.assertNotIn("CI 含 1", t)
        self.assertNotIn("公平", t)
        t = js.boundary_text(G(1.3, 1.1, 1.5))
        self.assertIn("跨式偏便宜", t)
        self.assertNotIn("公平", t)
        t = js.boundary_text(G(1.3, np.nan, np.nan))
        self.assertIn("无法判定方向", t)

    def test_top_share(self):
        m, sh = js.top_share(np.array([0.3] + [0.01] * 19))
        self.assertEqual(m, 1)
        self.assertAlmostEqual(sh, 0.09 / (0.09 + 19 * 1e-4), places=12)


class TestReportMatchesCSV(unittest.TestCase):
    """成稿 JUMP_STUDY.md 的方向句与同目录 CSV 现场重算一致。"""

    @classmethod
    def setUpClass(cls):
        d = common.RESEARCH / "jumps"
        cls.md = (d / "JUMP_STUDY.md").read_text(encoding="utf-8")
        cls.hist = pd.read_csv(d / "implied_vs_realized_hist.csv")
        cls.pit = pd.read_csv(d / "scale_pit_eval.csv").set_index(["period", "subset"])

    def test_nonevent_sentence(self):
        s = self.hist[(self.hist.period == "P3") & (self.hist.group == "十四只") & np.isfinite(self.hist.st_mid_pct)]
        ne = (np.log(s.st_S_e1 / s.S_close_raw) - s.J).abs().mean()
        aj = s.J.abs().mean()
        self.assertIn(f"|ln(S_e1/S_报价) − J| 平均 {ne:.3f}，|J| 平均 {aj:.3f}", self.md)
        self.assertIn("非事件部分大于跳空本身" if ne > aj else "跳空大于非事件部分", self.md)

    def test_scale_heading(self):
        r = self.pit.loc[("P23", "全部")]
        d = js.scale_read(r.var_ratio_k8_ci_lo, r.var_ratio_k8_ci_hi)
        head = {"s 偏低": "4. **尺度偏低**", "s 偏高": "4. **尺度偏高**", "CI 含 1": "4. 尺度偏差不显著"}.get(d, "4. 尺度校准无法判定")
        self.assertIn(head, self.md)

    def test_boundary_matches_csv(self):
        h = pd.read_csv(common.RESEARCH / "jumps" / "implied_vs_realized_hist_summary.csv")
        G = h[h.level == "组"].set_index(["method", "group", "period"])
        self.assertIn(js.boundary_text(G), self.md)

    def test_impl_choices_listed(self):
        self.assertIn("规格未定的实现选择", self.md)
        self.assertIn(f"MIN_SD_EVENTS = {jumps.MIN_SD_EVENTS}", self.md)
        self.assertIn("n = 1 时", self.md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
