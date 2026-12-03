"""val_lib 单元测试（合成数据，不读 raw）。运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc_overvalued/tests/test_val_lib.py
（本机未装 pytest；装了也可用 python3 -m pytest -q 同一文件。）
"""
import math
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import val_lib as V  # noqa: E402


def lens(name, vote, lo, mid, hi):
    return {"name": name, "vote": vote, "implied_fair_low": lo, "implied_fair_mid": mid, "implied_fair_high": hi}


NO_VETO = [{"name": "(a)", "triggered": False}, {"name": "(b)", "triggered": False}]


class TestReverseDCF(unittest.TestCase):
    def setUp(self):
        self.inp = {"fy1_rev": 100.0, "consensus_growth": [0.30], "fcf_margin_start": 0.10,
                    "fy1_end": "2026-12-31", "asof": "2026-09-25", "wacc": 0.10, "g_perp": 0.03, "years": 10,
                    "bridge_net": -20.0, "shares": 10.0, "margin_ramp_years": 5}
        self.base = {"fcf_margin_target": 0.25}

    def test_recovers_known_growth(self):
        for g in (-0.05, 0.08, 0.15, 0.40):
            sc = dict(self.base, growth_override=[g] * 9)
            price = V.dcf_scenario_value(self.inp, sc)["per_share"]
            out = V.reverse_dcf_revenue(price, self.inp, self.base)
            self.assertAlmostEqual(out["implied_cagr"], g, places=5)

    def test_value_increases_with_growth(self):
        v = [V.dcf_scenario_value(self.inp, dict(self.base, growth_override=[g] * 9))["per_share"]
             for g in (0.0, 0.1, 0.2)]
        self.assertTrue(v[0] < v[1] < v[2])

    def test_no_solution_returns_none(self):
        out = V.reverse_dcf_revenue(1e12, self.inp, self.base, lo=-0.5, hi=0.5)
        self.assertIsNone(out["implied_cagr"])
        self.assertIsNotNone(out["note"])

    def test_fcf_driver_recovers_growth(self):
        g_true, fcf0 = 0.12, 5.0
        w, gp = self.inp["wacc"], self.inp["g_perp"]
        pv = sum(fcf0 * (1 + g_true) ** k * (1 + w) ** (-(k - 0.5)) for k in range(1, 11))
        tv = fcf0 * (1 + g_true) ** 10 * (1 + gp) / (w - gp) * (1 + w) ** -10
        price = V.price_from_ev(pv + tv, self.inp["shares"], self.inp["bridge_net"])
        out = V.reverse_dcf_fcf(price, fcf0, self.inp)
        self.assertAlmostEqual(out["implied_cagr"], g_true, places=5)
        self.assertIsNone(V.reverse_dcf_fcf(price, -1.0, self.inp)["implied_cagr"])

    def test_single_period_closed_form(self):
        # 一年期、无增长、终值：FCFF 在 0.5 年折现，终值在 1 年末
        d = V.dcf_fcff([100.0], [0.2], [1.0], [1.0], 0.10, 0.03)
        exp = 20 / 1.1 ** 0.5 + 100 * 1.03 * 0.2 / 0.07 / 1.1
        self.assertAlmostEqual(d["ev"], exp, places=9)

    def test_wacc_below_g_raises(self):
        with self.assertRaises(ValueError):
            V.dcf_fcff([100.0], [0.2], [1.0], [1.0], 0.03, 0.03)

    def test_revenue_path_decay_hits_perp(self):
        rev, g = V.revenue_path(100.0, [0.5], {"decay_to_perp_by_year": 6}, 10, 0.03)
        self.assertAlmostEqual(g[1], 0.5)
        self.assertAlmostEqual(g[5], 0.03)          # FY6
        self.assertTrue(all(abs(x - 0.03) < 1e-12 for x in g[5:]))
        self.assertTrue(g[1] > g[2] > g[3] > g[4] > g[5])
        rev2, g2 = V.revenue_path(100.0, [0.5], {"growth_scale": 0.5}, 10, 0.03)
        self.assertAlmostEqual(g2[1], 0.25)
        self.assertAlmostEqual(g2[9], 0.03)         # 默认第 10 年到永续

    def test_fy1_stub_when_ended(self):
        t_end, fr = V.fy_times("2026-08-31", "2026-09-25", 10)
        self.assertEqual(fr[0], 0.0)
        self.assertLess(t_end[0], 0)


class TestWACC(unittest.TestCase):
    def test_textbook(self):
        w = V.wacc_calc(rf=0.04, beta=1.2, erp=0.05, equity_value=80, debt_value=20, kd_pre=0.06, tax_rate=0.25)
        self.assertAlmostEqual(w["ke"], 0.10)
        self.assertAlmostEqual(w["kd_after"], 0.045)
        self.assertAlmostEqual(w["wacc"], 0.8 * 0.10 + 0.2 * 0.045)

    def test_no_debt(self):
        w = V.wacc_calc(0.05, 1.5, 0.05, 100, 0, 0.07, 0.21)
        self.assertAlmostEqual(w["wacc"], 0.125)

    def test_weekly_beta_recovers_and_clips(self):
        rng = np.random.default_rng(0)
        idx = pd.bdate_range("2023-01-02", "2026-09-25")
        m = pd.Series(np.cumprod(1 + rng.normal(0, 0.01, len(idx))), index=idx)
        mw = m.resample("W-FRI").last()
        for true_b in (0.5, 1.3, 3.0):
            rw = mw.pct_change().fillna(0) * true_b
            s = (1 + rw).cumprod().reindex(idx, method="ffill").bfill()
            b = V.weekly_beta(s, m, "2026-09-25", 104)
            self.assertEqual(b["n_weeks"], 104)
            self.assertAlmostEqual(b["beta_raw"], true_b, places=6)
            lo, hi = V.PROTOCOL["beta_bounds"]
            self.assertEqual(V.clip(b["beta_raw"], lo, hi), min(max(true_b, lo), hi))


class TestPercentile(unittest.TestCase):
    def test_rank(self):
        vals = list(range(1, 101))
        self.assertAlmostEqual(V.percentile_rank(vals, 80.5), 80.0)
        self.assertAlmostEqual(V.percentile_rank(vals, 80), 79.5)        # 相等计一半
        self.assertAlmostEqual(V.percentile_rank(vals, 0), 0.0)
        self.assertAlmostEqual(V.percentile_rank(vals, 1000), 100.0)
        self.assertAlmostEqual(V.percentile_rank([5, 5, 5, 5], 5), 50.0)

    def test_ignores_nan(self):
        self.assertAlmostEqual(V.percentile_rank([1, 2, float("nan"), 3, 4], 2.5), 50.0)

    def test_ntm_weight(self):
        self.assertAlmostEqual(V.ntm_weight("2026-12-31", "2026-09-25"), 97 / 365)
        self.assertEqual(V.ntm_weight("2026-08-31", "2026-09-25"), 0.0)
        self.assertAlmostEqual(V.calendarize(10, 20, 0.25), 17.5)
        self.assertEqual(V.calendarize(None, 20, 0.0), 20)


class TestVerdict(unittest.TestCase):
    def test_two_above_no_veto_is_overvalued(self):
        L = [lens("A", "above", 80, 90, 100), lens("B", "above", 85, 95, 105), lens("C", "within", 70, 100, 130)]
        r = V.synthesize(120, L, NO_VETO)
        self.assertEqual(r["verdict"], "高估")
        self.assertEqual((r["fair_low"], r["fair_high"]), (85, 100))
        self.assertEqual(r["fair_mid"], 95)
        self.assertEqual(r["range_method"], "intersection")
        self.assertEqual(r["confidence"], "中")

    def test_two_above_but_veto_triggered_is_fair(self):
        L = [lens("A", "above", 80, 90, 100), lens("B", "above", 85, 95, 105), lens("C", "within", 70, 100, 130)]
        veto = [{"name": "(a)", "triggered": False}, {"name": "(b) 上修", "triggered": True}]
        r = V.synthesize(120, L, veto)
        self.assertEqual(r["verdict"], "合理")
        self.assertIn("(b) 上修", r["vetoes_triggered"])

    def test_unchecked_veto_blocks_overvalued(self):
        L = [lens("A", "above", 80, 90, 100), lens("B", "above", 85, 95, 105)]
        veto = [{"name": "(a)", "triggered": False}, {"name": "(b)", "triggered": None}]
        r = V.synthesize(120, L, veto)
        self.assertEqual(r["verdict"], "合理")
        self.assertIn("(b)", r["vetoes_unchecked"])

    def test_single_lens_cannot_be_overvalued(self):
        L = [lens("A", NA_, None, None, None) for NA_ in [V.NA]] + \
            [lens("B", V.NA, None, None, None), lens("C", "above", 50, 60, 70)]
        r = V.synthesize(1000, L, NO_VETO)
        self.assertEqual(r["n_votes"], 1)
        self.assertNotEqual(r["verdict"], "高估")
        self.assertEqual(r["verdict"], "数据不足")
        r2 = V.synthesize(60, [lens("C", "within", 50, 60, 70)], NO_VETO)
        self.assertEqual(r2["verdict"], "合理")
        self.assertEqual(r2["confidence"], "低")

    def test_no_voting_lens(self):
        r = V.synthesize(10, [lens("A", V.NA, None, None, None)], NO_VETO)
        self.assertEqual(r["verdict"], "数据不足")

    def test_two_above_but_price_inside_union_is_fair(self):
        # 区间不相交 → 取并集并降级；现价未超过并集上沿 → 合理
        L = [lens("A", "above", 10, 12, 14), lens("B", "above", 20, 22, 24), lens("C", "within", 15, 20, 30)]
        r = V.synthesize(25, L, NO_VETO)
        self.assertEqual(r["range_method"], "union")
        self.assertEqual((r["fair_low"], r["fair_high"]), (10, 30))
        self.assertEqual(r["verdict"], "合理")

    def test_union_downgrades_confidence(self):
        L = [lens("A", "above", 10, 12, 14), lens("B", "above", 20, 22, 24), lens("C", "above", 15, 20, 30)]
        r = V.synthesize(100, L, NO_VETO)
        self.assertEqual(r["range_method"], "union")
        self.assertEqual(r["confidence"], "中")      # 三票同向本为高，并集降一级
        self.assertEqual(r["verdict"], "高估")

    def test_boundary_price_equal_upper_edge_not_overvalued(self):
        L = [lens("A", "above", 80, 90, 100), lens("B", "above", 85, 95, 100)]
        self.assertEqual(V.synthesize(100, L, NO_VETO)["verdict"], "合理")    # 需严格大于上沿
        self.assertEqual(V.synthesize(100.01, L, NO_VETO)["verdict"], "高估")

    def test_undervalued(self):
        L = [lens("A", "below", 100, 120, 140), lens("B", "below", 110, 130, 150), lens("C", "below", 105, 125, 145)]
        r = V.synthesize(90, L, NO_VETO)
        self.assertEqual(r["verdict"], "低估")
        self.assertEqual(r["confidence"], "高")

    def test_split_votes_low_confidence(self):
        L = [lens("A", "above", 80, 90, 100), lens("B", "below", 85, 95, 105)]
        r = V.synthesize(95, L, NO_VETO)
        self.assertEqual(r["verdict"], "合理")
        self.assertEqual(r["confidence"], "低")


class TestLensB(unittest.TestCase):
    def test_regression_exact_line(self):
        g = [0.1, 0.2, 0.3, 0.4, 0.5]
        m = [math.exp(2 + 3 * math.log1p(x)) for x in g]
        fit = V.peer_regression(m, g, 0.25)
        self.assertAlmostEqual(fit["b"], 3, places=9)
        self.assertAlmostEqual(fit["fair_multiple"], math.exp(2 + 3 * math.log1p(0.25)), places=6)
        self.assertLess(fit["resid_sd"], 1e-9)

    def test_regression_negative_slope_clamped(self):
        fit = V.peer_regression([30, 25, 20, 15, 10], [0.1, 0.2, 0.3, 0.4, 0.5], 0.9)
        self.assertTrue(fit["b_clamped_to_zero"])
        self.assertAlmostEqual(fit["fair_multiple"], math.exp(np.mean(np.log([30, 25, 20, 15, 10]))))

    def test_peg(self):
        fit = V.peer_peg([20, 30, 40], [0.2, 0.3, 0.4], 0.5)
        self.assertAlmostEqual(fit["median_peg"], 1.0)
        self.assertAlmostEqual(fit["fair_multiple"], 50.0)

    def test_vote_threshold_min_20pct(self):
        v = V.lens_b_vote(119, 100, 0.01)
        self.assertEqual(v["vote"], "within")
        self.assertEqual(V.lens_b_vote(121, 100, 0.01)["vote"], "above")
        self.assertEqual(V.lens_b_vote(80, 100, 0.01)["vote"], "below")
        self.assertEqual(V.lens_b_vote(140, 100, 0.5)["vote"], "within")   # 残差 sd 更大时用 sd


class TestVetoes(unittest.TestCase):
    def setUp(self):
        self.sess = pd.bdate_range("2026-09-01", "2026-10-15")

    def test_event_window_amc(self):
        # 盘后 9/16 → 反应日 9/17；到 9/25 含两端 7 个交易日 → 触发
        r = V.event_window_check([{"date": "2026-09-16", "timing": "AMC"}], self.sess, "2026-09-25")
        self.assertTrue(r["triggered"])
        self.assertEqual(r["last_event"]["sessions_since"], 7)
        # 盘后 9/15 → 反应日 9/16；8 个交易日 → 不触发
        r = V.event_window_check([{"date": "2026-09-15", "timing": "AMC"}], self.sess, "2026-09-25")
        self.assertFalse(r["triggered"])
        self.assertEqual(r["last_event"]["sessions_since"], 8)

    def test_event_window_bmo_and_next(self):
        r = V.event_window_check([{"date": "2026-09-17", "timing": "BMO"},
                                  {"date": "2026-09-30", "timing": "AMC"}], self.sess, "2026-09-25")
        self.assertTrue(r["triggered"])
        self.assertEqual(r["next_event"]["sessions_until"], 3)

    def test_revision_ntm_pure(self):
        et = pd.DataFrame({"current": [10.0, 15.0], "90daysAgo": [9.0, 12.0]}, index=["0y", "+1y"])
        r = V.revision_check(et, 0.25)
        exp = (0.25 * 10 + 0.75 * 15) / (0.25 * 9 + 0.75 * 12) - 1
        self.assertEqual(r["basis"], "NTM")
        self.assertAlmostEqual(r["revision"], exp)
        self.assertTrue(r["triggered"])
        et2 = pd.DataFrame({"current": [10.0, 12.5], "90daysAgo": [9.8, 12.0]}, index=["0y", "+1y"])
        self.assertFalse(V.revision_check(et2, 0.25)["triggered"])

    def test_revision_negative_falls_back_or_unchecked(self):
        et = pd.DataFrame({"current": [-1.0, 1.3], "90daysAgo": [-1.2, 1.0]}, index=["0y", "+1y"])
        r = V.revision_check(et, 0.27)
        self.assertEqual(r["basis"], "FY2")
        self.assertTrue(r["triggered"])
        et2 = pd.DataFrame({"current": [-1.0, -0.5], "90daysAgo": [-1.2, -0.8]}, index=["0y", "+1y"])
        r2 = V.revision_check(et2, 0.27)
        self.assertIsNone(r2["triggered"])

    def test_revision_basis_fy2_from_config(self):
        # FY1 大幅上修（如非经营收益）但 FY2 平稳：NTM 口径触发，FY2 口径不触发
        et = pd.DataFrame({"current": [20.6, 14.9], "90daysAgo": [14.2, 14.5]}, index=["0y", "+1y"])
        self.assertTrue(V.revision_check(et, 0.27)["triggered"])
        r = V.revision_check(et, 0.27, basis="fy2")
        self.assertEqual(r["basis"], "FY2")
        self.assertFalse(r["triggered"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
