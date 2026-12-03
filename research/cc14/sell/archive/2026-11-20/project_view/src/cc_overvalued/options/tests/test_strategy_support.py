"""strategy_support.py 的纯函数测试。运行：python3 -m unittest discover -s src/cc_overvalued/options/tests"""
import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import select_calls as sc  # noqa: E402
import strategy_support as ss  # noqa: E402


class TestSupport(unittest.TestCase):
    def test_p_min_is_breakeven(self):
        # 以 p_min 卖出时，期望超额为 0，μ* 恰好等于所用 μ
        S, K, mu, sig, T, r = 100.0, 110.0, 0.05, 0.6, 56 / 365, 0.04
        pm = ss.p_min(S, K, mu, sig, T, r, None, None)
        ex, _ = sc.expected_excess(pm, S, K, mu, sig, T, r)
        self.assertAlmostEqual(ex, 0.0, places=10)
        self.assertAlmostEqual(sc.solve_mu_star(pm, S, K, sig, T, r), mu, places=8)

    def test_pbinom_tail_matches_binomial(self):
        from math import comb
        p, n = 0.3, 8
        tail = ss.pbinom_tail([p] * n)
        for c in range(n + 1):
            exact = sum(comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(c, n + 1))
            self.assertAlmostEqual(tail[c], exact, places=12)

    def test_max_run(self):
        f = np.array([[True, True, False, True, True, True], [False] * 6, [True] * 6])
        self.assertEqual(list(ss.max_run(f)), [3, 0, 6])

    def test_sample_ST_mean(self):
        # 无跳空时 E[S_T] = S·e^{μT}
        rng = np.random.default_rng(1)
        S, mu, sig, T = 100.0, 0.1, 0.5, 0.25
        st = ss.sample_ST(rng, 400_000, S, mu, sig, T, None, None)
        self.assertAlmostEqual(st.mean() / (S * math.exp(mu * T)), 1.0, delta=0.003)

    # ---- v0.2 新增
    def test_reversion_avg_ratio(self):
        # T → 0 时平均速度等于初始速度；T = H 时 = (1 − 1/2) / ln2
        self.assertAlmostEqual(ss.reversion_avg_ratio(1e-9, 1.0), 1.0, places=6)
        self.assertAlmostEqual(ss.reversion_avg_ratio(1.0, 1.0), 0.5 / math.log(2.0), places=12)
        # 与直接积分一致：(ln(1+g) − ln(1+g)·2^{−T/H}) / T = 初始速度 × 比值
        g, T, H = 0.15, 56 / 365, 1.0
        direct = math.log(1 + g) * (1 - 2 ** (-T / H)) / T
        self.assertAlmostEqual(direct, sc.reversion_drift(g, H) * ss.reversion_avg_ratio(T, H), places=12)

    def test_tag_of(self):
        mus = {"s1": 0.14, "s2": 0.045, "s3": -0.44}
        self.assertEqual(ss.tag_of(0.15, mus), "定价本身有利")
        self.assertEqual(ss.tag_of(0.05, mus), "靠估值回归")
        self.assertEqual(ss.tag_of(0.0, mus), "只靠信念")
        self.assertEqual(ss.tag_of(-0.5, mus), "各情景都不利")

    def test_infer_ticks(self):
        import pandas as pd
        ch = pd.DataFrame({"bid": [0.01, 0.37, 3.05, 4.10], "ask": [0.02, 0.40, 3.15, 4.20]})
        self.assertEqual(ss.infer_ticks(ch), {"lo": 0.01, "hi": 0.05})
        ch2 = pd.DataFrame({"bid": [0.05, 0.40, 3.10, 4.20], "ask": [0.10, 0.45, 3.30, 4.40]})
        self.assertEqual(ss.infer_ticks(ch2), {"lo": 0.05, "hi": 0.10})

    def test_nonoverlap_count(self):
        import pandas as pd
        d = pd.DataFrame({"date": pd.to_datetime(["2020-01-01", "2020-01-10", "2020-02-05", "2020-02-06"]),
                          "expiry": pd.to_datetime(["2020-02-01", "2020-02-10", "2020-03-06", "2020-03-07"])})
        self.assertEqual(ss.nonoverlap_count(d), 2)

    def test_bs_vega_matches_finite_difference(self):
        from scipy.stats import norm
        S, K, sig, T, r = 123.0, 140.0, 0.73, 56 / 365, 0.04

        def bs(s):
            sd = s * math.sqrt(T)
            d1 = (math.log(S / K) + (r + 0.5 * s * s) * T) / sd
            return S * norm.cdf(d1) - K * math.exp(-r * T) * norm.cdf(d1 - sd)
        fd = (bs(sig + 1e-5) - bs(sig - 1e-5)) / 2e-5 * 0.01
        self.assertAlmostEqual(ss.bs_vega_pt(S, K, sig, T, r), fd, places=8)

    def test_contracts_csv_consistency(self):
        """strat_contracts.csv 的新增列与定义一致（输出存在时才检查）。"""
        import pandas as pd
        f = ss.OUT / "strat_contracts.csv"
        if not f.exists():
            self.skipTest("strat_contracts.csv 不存在")
        c = pd.read_csv(f)
        self.assertTrue((c.n_build_5d == c[["n_contracts_20", "v5_daily_cap"]].assign(
            b=lambda x: x.v5_daily_cap * ss.BUILD_DAYS)[["n_contracts_20", "b"]].min(axis=1)).all())
        for m in ["IVc", "IVd", "IVk"]:
            self.assertTrue(((c[f"exec_margin_{m}"] - (c.bid - c[f"p_min_s2_{m}"])).abs() < 1e-4).all())
            self.assertTrue((c[f"exec_ok_{m}"] == (c[f"exec_margin_{m}"] >= c.exec_need - 1e-6)).all())
        # IVk 未跨财报时等于链上 IV；IVkd = IVk + 偏差修正
        self.assertTrue(((c.sigma_IVkd - c.sigma_IVk - c.iv_bias_adj).abs() < 1e-5).all())

    # ---- v0.3 新增
    def test_v03_columns(self):
        """g*、p_min 与中间价/ask 之差、起始限价与定义一致；IVd+IVkd 的通过张数 = 两个口径同时通过的张数。"""
        import pandas as pd
        f, fp = ss.OUT / "strat_contracts.csv", ss.OUT / "strat_picks.csv"
        if not f.exists() or not fp.exists():
            self.skipTest("输出不存在")
        c = pd.read_csv(f)
        for m in ["IVd", "IVk", "IVkd"]:
            # μ(2)(g*) = μ(1) − ln(1 + g*)·ln2 / H = μ*
            back = c.mu_s1 - c[f"g_star_{m}"].map(lambda g: sc.reversion_drift(g, sc.H_BASE))
            self.assertTrue(((back - c[f"mu_star_{m}"]).abs() < 1e-5).all())
            # g > g* 与 μ* > μ(2)（g = 15%）一致
            self.assertTrue(((c[f"g_star_{m}"] < sc.G_BASE) == c[f"pass_s2_{m}"]).all())
        self.assertTrue(((c.pmin_minus_mid_IVk - (c.p_min_s2_IVk - c["mid"])).abs() < 1e-4).all())
        self.assertTrue(((c.pmin_minus_ask_IVkd - (c.p_min_s2_IVkd - c.ask)).abs() < 1e-4).all())
        self.assertTrue((c.pmin_gt_ask_IVkd == (c.p_min_s2_IVkd > c.ask)).all())
        self.assertTrue(((c.exec_start_limit >= c["mid"] - 1e-9) & (c.exec_start_limit < c["mid"] + c.tick - 1e-9)).all())
        p = pd.read_csv(fp)
        for tk, g in c.groupby("ticker"):
            n = int((g.pass_s2_IVd & g.pass_s2_IVkd).sum())
            self.assertEqual(int(p[(p.ticker == tk) & (p.sigma_method == "IVd+IVkd")].n_pass.iloc[0]), n)

    def test_vol_discrim(self):
        """strat_vol_discrim.csv：倍数 = 差距的一半 / (单周期误差 / √n)；所需周期使倍数 = 2。"""
        import pandas as pd
        f = ss.OUT / "strat_vol_discrim.csv"
        if not f.exists():
            self.skipTest("strat_vol_discrim.csv 不存在")
        d = pd.read_csv(f)
        half = (d.sigma_P - d.sigma_IVa) / 2 / d.sigma_IVa
        self.assertTrue(((half - d.half_gap_rel_IVa).abs() < 1e-5).all())
        for n in ss.CYCLES:
            self.assertTrue(((d[f"z_{n}c"] - half / (d.rel_err_rmse_1cycle / math.sqrt(n))).abs() < 1e-4).all())
        z = half / (d.rel_err_rmse_1cycle / d.cycles_for_2se.map(math.sqrt))
        self.assertTrue(((z - 2).abs() < 1e-4).all())


if __name__ == "__main__":
    unittest.main()
