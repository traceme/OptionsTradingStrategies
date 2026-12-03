"""select_calls.py 的单元测试（合成数据，不读项目数据）。

运行（项目根目录；本机没有 pytest，用 unittest）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc_overvalued/options/tests -v

关于"μ 很大时超额趋于 p − (S − K)^+"：
  期望超额对 μ 严格递减，μ → +∞ 时 E_P[(S_T − K)^+] → ∞，超额 → −∞，不收敛到 p − (S − K)^+。
  p − (S − K)^+（再减费用）是 T → 0 的极限；μ → −∞ 的极限是 p·e^{rT} − 费用，
  对虚值合约（K ≥ S）且 r = 0、费用 = 0 时正好等于 p − (S − K)^+ = p。三个极限都在下面分别检验。
"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import select_calls as M  # noqa: E402


def bs_call(S, K, r, sigma, T):
    """教科书 Black-Scholes call（独立实现，用于对照）。"""
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    return S * norm.cdf(d1) - K * math.exp(-r * T) * norm.cdf(d2), norm.cdf(d2)


class TestClosedForm(unittest.TestCase):
    def test_textbook_value(self):
        # Hull 例：S=K=100, r=5%, σ=20%, T=1 → 10.4506
        e, p = M.call_moments(100, 100, 0.05, 0.20, 1.0)
        self.assertAlmostEqual(e * math.exp(-0.05), 10.4506, places=4)
        self.assertAlmostEqual(p, norm.cdf(0.15), places=12)

    def test_no_jump_equals_bs_grid(self):
        for S, K, mu, sg, T in [(123, 125, 0.042, 0.72, 56 / 365), (941.65, 1200, -0.44, 0.86, 56 / 365),
                                (206.75, 206.75, 1.37, 0.88, 28 / 365), (50, 80, 0.3, 1.5, 0.5)]:
            e, p = M.call_moments(S, K, mu, sg, T)
            c, n2 = bs_call(S, K, mu, sg, T)          # 以 μ 为"利率"的 BS，再按 e^{μT} 还原为不贴现期望
            self.assertAlmostEqual(e, c * math.exp(mu * T), places=10)
            self.assertAlmostEqual(p, n2, places=12)

    def test_zero_jump_is_no_jump(self):
        a = M.call_moments(100, 110, 0.1, 0.5, 0.2)
        b = M.call_moments(100, 110, 0.1, 0.5, 0.2, jumps=np.array([0.0]))
        self.assertAlmostEqual(a[0], b[0], places=12)
        self.assertAlmostEqual(a[1], b[1], places=12)

    def test_single_jump_shifts_spot(self):
        J = 0.07
        a = M.call_moments(100, 110, 0.1, 0.5, 0.2, jumps=np.array([J]))
        b = M.call_moments(100 * math.exp(J), 110, 0.1, 0.5, 0.2)
        self.assertAlmostEqual(a[0], b[0], places=12)

    def test_gauss_hermite_normal_jump_equals_total_variance(self):
        # 正态跳空 N(−s²/2, s²) 与扩散独立：等价于总方差 σ²T + s² 的对数正态
        S, K, mu, sg, T, sd = 206.75, 250, 0.045, 0.72, 56 / 365, 0.119
        x, w = M.normal_jump_nodes(sd)
        J, shift = M.normalize_jumps(x, w)
        self.assertAlmostEqual(shift, 0.5 * sd ** 2, places=10)
        e, p = M.call_moments(S, K, mu, sg, T, jumps=J, weights=w)
        sig_eff = math.sqrt((sg ** 2 * T + sd ** 2) / T)
        e2, p2 = M.call_moments(S, K, mu, sig_eff, T)
        self.assertAlmostEqual(e, e2, places=8)
        self.assertAlmostEqual(p, p2, places=8)

    def test_normalized_jumps_unit_mean(self):
        J = np.array([-0.30, -0.12, -0.05, 0.02, 0.21])
        Jn, shift = M.normalize_jumps(J)
        self.assertAlmostEqual(float(np.mean(np.exp(Jn))), 1.0, places=12)
        self.assertTrue(np.allclose(np.diff(Jn), np.diff(J)))      # 形状不变
        # 归一后 E[S_T] = S·e^{μT}：K → 0 时 E[(S_T − K)^+] → E[S_T]
        e, _ = M.call_moments(100, 1e-9, 0.2, 0.6, 0.25, jumps=Jn)
        self.assertAlmostEqual(e, 100 * math.exp(0.2 * 0.25), places=6)


class TestMuStar(unittest.TestCase):
    J = M.normalize_jumps(np.array([-0.30, -0.12, -0.09, -0.05, 0.03, 0.08, 0.21]))[0]

    def test_excess_strictly_decreasing_in_mu(self):
        for jumps in (None, self.J):
            mus = np.linspace(-3, 3, 121)
            ex = [M.expected_excess(13.15, 123, 125, m, 0.72, 56 / 365, 0.0415, jumps=jumps)[0] for m in mus]
            self.assertTrue(np.all(np.diff(ex) < 0))

    def test_root_precision(self):
        for jumps in (None, self.J):
            for K, p in [(125, 13.15), (150, 6.00), (190, 1.17)]:
                ms = M.solve_mu_star(p, 123, K, 0.72, 56 / 365, 0.0415, jumps=jumps)
                ex = M.expected_excess(p, 123, K, ms, 0.72, 56 / 365, 0.0415, jumps=jumps)[0]
                self.assertLess(abs(ex), 1e-9)
                # 根两侧符号
                self.assertGreater(M.expected_excess(p, 123, K, ms - 1e-6, 0.72, 56 / 365, 0.0415, jumps=jumps)[0], 0)
                self.assertLess(M.expected_excess(p, 123, K, ms + 1e-6, 0.72, 56 / 365, 0.0415, jumps=jumps)[0], 0)

    def test_deterministic_limit_analytic(self):
        # σ → 0、无跳空：超额 = p·e^{rT} − fee − (S·e^{μT} − K)^+ → μ* = ln((K + p·e^{rT} − fee)/S)/T
        S, K, p, r, T, fee = 100.0, 105.0, 2.5, 0.04, 0.2, 0.01
        ms = M.solve_mu_star(p, S, K, 1e-9, T, r, fee=fee)
        self.assertAlmostEqual(ms, math.log((K + p * math.exp(r * T) - fee) / S) / T, places=7)

    def test_mu_star_increases_with_premium(self):
        a = M.solve_mu_star(5.0, 123, 140, 0.72, 56 / 365, 0.04)
        b = M.solve_mu_star(6.0, 123, 140, 0.72, 56 / 365, 0.04)
        self.assertGreater(b, a)

    def test_mu_star_increases_with_strike_same_premium(self):
        a = M.solve_mu_star(5.0, 123, 140, 0.72, 56 / 365, 0.04)
        b = M.solve_mu_star(5.0, 123, 150, 0.72, 56 / 365, 0.04)
        self.assertGreater(b, a)

    def test_premium_below_fee(self):
        self.assertEqual(M.solve_mu_star(0.005, 100, 110, 0.5, 0.1, 0.0, fee=0.01), float("-inf"))


class TestLimits(unittest.TestCase):
    def test_mu_to_minus_inf(self):
        # E_P[(S_T − K)^+] → 0，超额 → p·e^{rT} − fee
        p, r, T, fee = 6.0, 0.04, 56 / 365, 0.01
        ex, prob = M.expected_excess(p, 123, 150, -400.0, 0.72, T, r, fee=fee)
        self.assertAlmostEqual(ex, p * math.exp(r * T) - fee, places=9)
        self.assertLess(prob, 1e-12)
        # 虚值、r = 0、fee = 0：等于 p − (S − K)^+ = p
        ex0, _ = M.expected_excess(p, 123, 150, -400.0, 0.72, T, 0.0, fee=0.0)
        self.assertAlmostEqual(ex0, p - max(123 - 150, 0), places=9)

    def test_mu_to_plus_inf(self):
        # 超额无下界：μ 越大越负，且远低于 p − (S − K)^+
        T = 56 / 365
        vals = [M.expected_excess(6.0, 123, 150, m, 0.72, T, 0.04)[0] for m in (1, 5, 20, 50)]
        self.assertTrue(all(a > b for a, b in zip(vals, vals[1:])))
        self.assertLess(vals[-1], -123 * (math.exp(50 * T) - 1) * 0.9)

    def test_T_to_zero(self):
        # T → 0：S_T → S，超额 → p − fee − (S − K)^+（虚值与实值都成立）
        # 平值处收敛速度是 √T：E[(S_T − K)^+] ≈ S·σ·√(T/2π)，所以检验误差上界而不是固定位数
        for K in (90.0, 100.0, 110.0):
            for T in (1e-6, 1e-10, 1e-16):
                ex, _ = M.expected_excess(7.0, 100.0, K, 0.3, 0.8, T, 0.04, fee=0.01)
                lim = 7.0 - 0.01 - max(100.0 - K, 0.0)
                self.assertLessEqual(abs(ex - lim), 100.0 * 0.8 * math.sqrt(T) * 0.5 + 100.0 * 0.3 * T + 7.0 * 0.04 * T + 1e-12)
            ex0, _ = M.expected_excess(7.0, 100.0, K, 0.3, 0.8, 0.0, 0.04, fee=0.01)
            self.assertAlmostEqual(ex0, 7.0 - 0.01 - max(100.0 - K, 0.0), places=12)

    def test_sigma_to_zero(self):
        S, K, mu, T = 100.0, 103.0, 0.5, 0.25
        e, prob = M.call_moments(S, K, mu, 1e-14, T)
        self.assertAlmostEqual(e, max(S * math.exp(mu * T) - K, 0.0), places=9)
        self.assertEqual(prob, 1.0)


class TestSigmaStar(unittest.TestCase):
    def test_round_trip(self):
        J = M.normalize_jumps(np.array([-0.2, -0.05, 0.0, 0.04, 0.15]))[0]
        for jumps in (None, J):
            ss = M.solve_sigma_star(6.0, 123, 150, 0.042, 56 / 365, 0.0415, jumps=jumps)
            ex = M.expected_excess(6.0, 123, 150, 0.042, ss, 56 / 365, 0.0415, jumps=jumps)[0]
            self.assertLess(abs(ex), 1e-8)

    def test_consistency_with_mu_star(self):
        # μ*(σ) > μ ⇔ σ*(μ) > σ
        T, r = 56 / 365, 0.0415
        ss = M.solve_sigma_star(6.0, 123, 150, 0.042, T, r)
        for sg in (ss - 0.01, ss + 0.01):
            ms = M.solve_mu_star(6.0, 123, 150, sg, T, r)
            self.assertEqual(ms > 0.042, ss > sg)


class TestFilters(unittest.TestCase):
    def test_bid_boundary(self):
        self.assertTrue(M.pass_bid(0.05))
        self.assertFalse(M.pass_bid(0.0499))
        self.assertFalse(M.pass_bid(float("nan")))

    def test_spread_boundary(self):
        sr = M.spread_ratio(0.925, 1.075)                   # (1.075 − 0.925)/1.0 = 15%
        self.assertAlmostEqual(sr, 0.15, places=12)
        self.assertTrue(M.pass_spread(sr))
        self.assertFalse(M.pass_spread(M.spread_ratio(0.92, 1.08)))   # 16%
        self.assertTrue(np.isnan(M.spread_ratio(1.0, 0.9)))           # ask < bid
        self.assertTrue(np.isnan(M.spread_ratio(0.0, 0.0)))
        self.assertFalse(M.pass_spread(float("nan")))

    def test_contracts_needed(self):
        self.assertEqual(M.contracts_needed(1_360_958, 200), 2721)
        self.assertEqual(M.contracts_needed(1_360_958, 300), 4082)
        self.assertEqual(M.contracts_needed(17_398, 200), 34)
        self.assertEqual(M.contracts_needed(1_000, 300), 3)      # 恰好整除
        self.assertEqual(M.contracts_needed(499, 200), 0)

    def test_capacity_boundary(self):
        self.assertTrue(M.pass_capacity(341, 1705))              # 341 = 20% × 1705
        self.assertFalse(M.pass_capacity(341, 1704))
        self.assertFalse(M.pass_capacity(0, 0))                  # OI = 0 不通过
        self.assertFalse(M.pass_capacity(1, float("nan")))

    def test_dte_window(self):
        self.assertTrue(M.in_dte_window(25))
        self.assertTrue(M.in_dte_window(70))
        self.assertFalse(M.in_dte_window(24))
        self.assertFalse(M.in_dte_window(71))


class TestSelection(unittest.TestCase):
    def frame(self):
        return pd.DataFrame({
            "expiry": ["2026-11-20"] * 4, "dte": [56] * 4, "strike": [125, 130, 140, 150],
            "ann_bid_yield": [0.70001, 0.70004, 0.60, 0.90],
            "p_assign_s2": [0.43, 0.38, 0.29, 0.21],
            "excess_pct_s2": [0.4, 0.5, 0.6, 0.9],
            "ok": [True, True, True, False]})

    def test_user_rule_tie_breaks_on_lower_assignment(self):
        r = M.pick_user_rule(self.frame(), "ok")
        self.assertEqual(r.strike, 130)          # 0.70001 与 0.70004 在 0.01 个百分点内并列，取被行权概率低的

    def test_only_passing_contracts(self):
        d = self.frame()
        self.assertEqual(M.pick_max_excess(d, "ok").strike, 140)
        d["ok"] = False
        self.assertIsNone(M.pick_user_rule(d, "ok"))


class TestInputs(unittest.TestCase):
    def test_reaction_table_amc_bmo(self):
        idx = pd.bdate_range("2026-01-01", "2026-01-31")
        close = pd.Series(np.exp(np.arange(len(idx)) * 0.01), index=idx)
        close.loc["2026-01-15"] *= 1.10                      # 15 日收盘跳 +10%
        ev = pd.DataFrame({"date": pd.to_datetime(["2026-01-14", "2026-01-15"]), "timing": ["AMC", "BMO"]})
        t = M.reaction_table(close, ev, idx, asof=pd.Timestamp("2026-01-31"))
        self.assertEqual(list(t.t1), [pd.Timestamp("2026-01-15")] * 2)
        self.assertAlmostEqual(t.J.iloc[0], 0.01 + math.log(1.10), places=12)

    def test_rv_excludes_reaction_days(self):
        idx = pd.bdate_range("2026-01-01", periods=30)
        r = np.tile([0.01, -0.01], 15)
        r[20] = 0.5
        close = pd.Series(100 * np.exp(np.cumsum(r)), index=idx)
        v, n_ex = M.rv_ex_earnings(close, [idx[20]], 10, asof=idx[-1], return_excluded=True)
        self.assertEqual(n_ex, 1)
        self.assertLess(v, 0.2)

    def test_tbill_rate(self):
        self.assertAlmostEqual(M.tbill_cont_rate(0.0), 0.0, places=12)
        self.assertAlmostEqual(M.tbill_cont_rate(4.07), -math.log(1 - 0.0407 * 91 / 360) * 365 / 91, places=12)

    def test_mu_scenarios(self):
        m = M.mu_scenarios(0.04, 2.0, 0.5)
        self.assertAlmostEqual(m["s1"], 0.14, places=12)
        self.assertAlmostEqual(m["s1"] - m["s2"], math.log(1.15) * math.log(2), places=12)
        self.assertAlmostEqual(m["s1"] - m["s3"], math.log(1.15) * math.log(2) * 6, places=12)
        self.assertEqual(m["s4"], 0.5)

    def test_weekly_beta_recovers_slope(self):
        rng = np.random.default_rng(0)
        idx = pd.bdate_range("2024-01-01", "2026-09-25")
        m = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx)))), index=idx)
        s = m ** 1.7                                            # 对数收益恰为 1.7 倍
        b = M.weekly_beta(s, m, pd.Timestamp("2026-09-25"))
        self.assertAlmostEqual(b["beta_raw"], 1.7, places=8)
        self.assertEqual(b["n_weeks"], 104)


if __name__ == "__main__":
    unittest.main()
