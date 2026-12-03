"""cc14-rich signals.py 的单元测试（不依赖面板输出）。

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/tests/test_signals.py

覆盖
 (1) T1：合成 GBM 路径、σ_K = 真实 σ 时 T1 均值 ≈ 0（两种漂移）；远虚值、对冲为 0 时 T1 = p·e^{rT} − f；
     单步对冲与股息项的手算核对
 (2) T3：定义与 T_trim 相同的状态 a/b/c 与财富（合成路径手算）；股息归属（LMT 成交日含除息日）
 (3) 时点一致：G8、G9、G10、σ_P（G3 分母）用截断到 t 的数据重算与全量相同；改动 t 之后的数据不改变信号
 (4) 分位规则边界：119/120 个观测、跨度 364/365 天、t 当日不计入、730 天窗口端点、并列取中位秩、同日多值按一日计
 (5) 财报三态（实际日版与时点一致版：改动 t 时未确认事件的实际日不改变时点一致版、提前量边界、区间已过、
     当期两版相同）、月度标记、候选漏斗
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
from cc14.model import common, vol  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402


def gbm_paths(S0, mu, sigma, T, n_steps, n_paths, seed):
    rng = np.random.default_rng(seed)
    dt = T / n_steps
    z = rng.standard_normal((n_paths, n_steps))
    lr = (mu - 0.5 * sigma ** 2) * dt + sigma * math.sqrt(dt) * z
    return S0 * np.exp(np.concatenate([np.zeros((n_paths, 1)), np.cumsum(lr, axis=1)], axis=1))


class TestT1(unittest.TestCase):
    def _mean_t1(self, mu):
        S0, K, sig, r, T, N, n = 100.0, 105.0, 0.40, 0.03, 30 / 365, 30, 20000
        paths = gbm_paths(S0, mu, sig, T, N, n, seed=11)
        times = np.linspace(0, T, N + 1)
        tau = T - times[:-1]
        p = float(sg.bs_call(S0, K, T, r, sig))
        vals = np.empty(n)
        for i in range(n):
            H = sg.hedge_pnl(paths[i], times, tau, np.array([K]), sig, r)
            payoff = max(paths[i, -1] - K, 0.0)
            vals[i] = sg.t1_value(p, payoff, H, r, T, fee=0.0)[0]
        return vals, p

    def test_gbm_mean_zero_when_sigma_matches(self):
        for mu in (0.30, -0.20):
            vals, p = self._mean_t1(mu)
            se = vals.std(ddof=1) / math.sqrt(len(vals))
            self.assertLess(abs(vals.mean()), 4 * se + 1e-9, f"μ={mu}: 均值 {vals.mean():.5f}，SE {se:.5f}")
            self.assertLess(abs(vals.mean()) / p, 0.02)

    def test_gbm_mispriced_sign(self):
        """卖价高于 σ_real 下的公允价时 T1 均值 > 0，低于时 < 0（输入翻转，结论翻转）。"""
        S0, K, sig, r, T, N, n = 100.0, 105.0, 0.40, 0.03, 30 / 365, 30, 4000
        paths = gbm_paths(S0, 0.1, sig, T, N, n, seed=5)
        times = np.linspace(0, T, N + 1)
        tau = T - times[:-1]
        for bump, sign in ((0.05, 1), (-0.05, -1)):
            p = float(sg.bs_call(S0, K, T, r, sig + bump))
            v = [sg.t1_value(p, max(x[-1] - K, 0), sg.hedge_pnl(x, times, tau, [K], sig, r), r, T, 0.0)[0] for x in paths]
            self.assertEqual(np.sign(np.mean(v)), sign)

    def test_far_otm_zero_hedge(self):
        S0, K, sig, r, T = 100.0, 1000.0, 0.30, 0.04, 40 / 365
        times = np.linspace(0, T, 29)
        path = S0 * np.exp(np.linspace(0, 0.1, 29))
        H = sg.hedge_pnl(path, times, T - times[:-1], [K], sig, r)
        self.assertLess(abs(H[0]), 1e-12)
        p = 0.07
        t1 = sg.t1_value(p, max(path[-1] - K, 0), H, r, T)[0]
        self.assertAlmostEqual(t1, p * math.exp(r * T) - sg.FEE, places=12)

    def test_single_step_and_dividend_term(self):
        """两步路径手算：H = Δ0(S1 − S0e^{rΔt})e^{r(T−t1)} + Δ1(S2 − S1e^{rΔt}) + Δ0·D·e^{r(T−t1)}（除息在第 1 个收盘）。"""
        S = np.array([100.0, 101.0, 99.5])
        times = np.array([0.0, 1 / 365, 2 / 365])
        tau = np.array([10 / 365, 9 / 365])
        K, sig, r, D = 100.0, 0.5, 0.05, 0.4
        H = sg.hedge_pnl(S, times, tau, [K], sig, r, div_idx=[1], div_amt=[D])[0]
        Sx0 = 100.0 - D * math.exp(-r * (times[1] - times[0]))
        d0 = float(sg.bs_delta(Sx0, K, tau[0], r, sig))
        d1 = float(sg.bs_delta(101.0, K, tau[1], r, sig))
        T = times[2]
        exp = (d0 * (101.0 - 100.0 * math.exp(r * times[1])) * math.exp(r * (T - times[1]))
               + d1 * (99.5 - 101.0 * math.exp(r * (times[2] - times[1]))) + d0 * D * math.exp(r * (T - times[1])))
        self.assertAlmostEqual(H, exp, places=12)


class TestT3(unittest.TestCase):
    def test_states_and_wealth(self):
        # 路径：t=0 收盘 100；1 日 high 111 开盘 104；2 日收盘 108；到期收盘 112 / 109 / 95
        times = np.array([0, 1, 2, 3]) / 365
        opens = np.array([100, 104, 106, 107.0])
        highs = np.array([101, 111, 109, 113.0])
        r = 0.0
        for Se, st in ((112.0, "a"), (109.0, "b"), (95.0, "c")):
            closes = np.array([100, 108, 108, Se])
            hs = highs.copy() if st != "c" else np.array([101, 105, 104, 100.0])
            res = sg.t3_trim(100.0, [110.0], [2.0], opens, hs, closes, times, r)
            self.assertEqual(res["state"][0], st)
            if st == "a":     # CC 2 + 110；LMT 成交 max(110, 104) = 110
                self.assertAlmostEqual(res["T3"][0], (2 + 110 - 110) / 100, places=12)
            if st == "b":     # CC 2 + 109（未行权）；LMT 110
                self.assertAlmostEqual(res["T3"][0], (2 + 109 - 110) / 100, places=12)
            if st == "c":
                self.assertAlmostEqual(res["T3"][0], 0.02, places=12)

    def test_gap_fill_at_open_and_dividend_on_fill_day(self):
        times = np.array([0, 1, 2]) / 365
        opens = np.array([100, 115, 116.0])
        highs = np.array([101, 118, 117.0])
        closes = np.array([100, 116, 113.0])
        res = sg.t3_trim(100.0, [110.0], [1.0], opens, highs, closes, times, 0.0, div_idx=[1], div_amt=[0.5])
        self.assertEqual(res["lmt_fill_px"][0], 115.0)          # 跳空按开盘成交
        # CC：1 + 110 + 0.5；LMT：115 + 0.5（成交日为除息日，得息）
        self.assertAlmostEqual(res["T3"][0], (111.5 - 115.5) / 100, places=12)
        res2 = sg.t3_trim(100.0, [110.0], [1.0], opens, highs, closes, times, 0.0, div_idx=[2], div_amt=[0.5])
        self.assertAlmostEqual(res2["T3"][0], (111.5 - 115.0) / 100, places=12)   # 成交后除息，LMT 不得息


class TestPIT(unittest.TestCase):
    T = pd.Timestamp("2023-06-15")

    def test_g8_truncation(self):
        tk = "MU"
        adj = sg.price_table(tk).adj_close
        full = sg.g8_price(adj, self.T, sg.listing_rows(tk, self.T))
        trunc = sg.g8_price(adj[adj.index <= self.T], self.T, sg.listing_rows(tk, self.T))
        bumped = adj.copy()
        bumped[bumped.index > self.T] *= 3.0
        flip = sg.g8_price(bumped, self.T, sg.listing_rows(tk, self.T))
        for k in full:
            self.assertTrue(np.isfinite(full[k]))
            self.assertEqual(full[k], trunc[k])
            self.assertEqual(full[k], flip[k])
        bumped2 = adj.copy()
        bumped2[bumped2.index == self.T] *= 1.5          # 改 t 当日本身，信号应当改变
        self.assertNotEqual(sg.g8_price(bumped2, self.T, 1000)["G8_ret5"], full["G8_ret5"])

    def test_g9_truncation(self):
        tk = "INTC"
        dr = sg.diffusion_returns(tk)
        n = sg.listing_rows(tk, self.T)
        full = sg.g9_rv_ratio(dr, self.T, n)
        trunc = sg.g9_rv_ratio(dr[dr.index <= self.T], self.T, n)
        noisy = dr.copy()
        noisy[noisy.index > self.T] = 0.5
        self.assertTrue(np.isfinite(full))
        self.assertEqual(full, trunc)
        self.assertEqual(full, sg.g9_rv_ratio(noisy, self.T, n))
        self.assertTrue(np.isnan(sg.g9_rv_ratio(dr, self.T, sg.LISTING_MIN_ROWS - 1)))

    def test_g10_truncation(self):
        spy = sg.spy_iv_series()
        full = sg.g10_spy(spy, self.T)
        self.assertEqual(full, sg.g10_spy(spy[spy.index <= self.T], self.T))
        s2 = spy.copy()
        s2[s2.index > self.T] = 9.9
        self.assertEqual(full, sg.g10_spy(s2, self.T))

    def test_sigma_p_truncation(self):
        """G3 的分母 σ_P：把预测表截到 date ≤ t 后重算，与全表相同。"""
        tk = "LITE"
        full = sg.sigma_p(tk, self.T)
        orig = vol._fc_index

        def trunc(ticker, h):
            d = orig(ticker, h)
            return d[d.index <= self.T]
        try:
            vol._fc_index = trunc
            v = vol.sigma_hat(tk, self.T, sg.SIGMA_P_H)
        finally:
            vol._fc_index = orig
        self.assertTrue(np.isfinite(full))
        self.assertEqual(full, v)


class TestPercentile(unittest.TestCase):
    def _days(self, n, step, end):
        return pd.DatetimeIndex([pd.Timestamp(end) - pd.Timedelta(days=step * i) for i in range(n)][::-1])

    def test_min_obs(self):
        t = pd.Timestamp("2024-01-01")
        for n_total, ok in ((119, False), (120, True)):
            d = self._days(n_total - 1, 3, t - pd.Timedelta(days=1))
            d = d.append(pd.DatetimeIndex([t - pd.Timedelta(days=700)]))   # 跨度 ≥ 365
            p, nobs, span = sg.pit_percentile(d, np.arange(len(d), dtype=float), [t], [5.0])
            self.assertEqual(nobs[0], n_total)
            self.assertGreaterEqual(span[0], 365)
            self.assertEqual(bool(np.isfinite(p[0])), ok)

    def test_min_span(self):
        t = pd.Timestamp("2024-01-01")
        last = t - pd.Timedelta(days=1)
        for sp, ok in ((364, False), (365, True)):
            days = pd.DatetimeIndex(sorted({last - pd.Timedelta(days=int(k)) for k in np.linspace(0, sp, 150).round()}))
            p, nobs, span = sg.pit_percentile(days, np.ones(len(days)), [t], [1.0])
            self.assertGreaterEqual(nobs[0], 120)
            self.assertEqual(span[0], sp)
            self.assertEqual(bool(np.isfinite(p[0])), ok)

    def test_excludes_t_and_window_edge(self):
        t = pd.Timestamp("2024-06-30")
        base = pd.DatetimeIndex([t - pd.Timedelta(days=k) for k in range(1, 400, 2)])     # 200 日，跨度 397
        vals = np.zeros(len(base))
        # t 当日一个极大值、t − 730 日一个极大值：都不得进入参照
        days = base.append(pd.DatetimeIndex([t, t - pd.Timedelta(days=730)]))
        v = np.r_[vals, 100.0, 100.0]
        p, nobs, _ = sg.pit_percentile(days, v, [t], [50.0])
        self.assertEqual(nobs[0], len(base))
        self.assertEqual(p[0], 1.0)
        days2 = base.append(pd.DatetimeIndex([t - pd.Timedelta(days=729)]))
        p2, nobs2, _ = sg.pit_percentile(days2, np.r_[vals, 100.0], [t], [50.0])
        self.assertEqual(nobs2[0], len(base) + 1)
        self.assertAlmostEqual(p2[0], len(base) / (len(base) + 1))

    def test_ties_nan_and_multi_values(self):
        t = pd.Timestamp("2024-06-30")
        days = pd.DatetimeIndex([t - pd.Timedelta(days=k) for k in range(1, 401, 2)])  # 200 日
        v = np.where(np.arange(200) < 100, 1.0, 2.0)
        p, _, _ = sg.pit_percentile(days, v, [t], [1.0])
        self.assertAlmostEqual(p[0], 0.25)                    # 100 个相等：0 + ½·100 / 200
        v2 = v.copy()
        v2[:90] = np.nan                                      # 无效值不计：只剩 110 日 → 不足 120
        p2, n2, _ = sg.pit_percentile(days, v2, [t], [1.0])
        self.assertEqual(n2[0], 110)
        self.assertTrue(np.isnan(p2[0]))
        # 同一天多个值：观测按日计，参照值全部计入
        d3 = days.append(days[:10])
        p3, n3, _ = sg.pit_percentile(d3, np.r_[v, np.full(10, 3.0)], [t], [2.5])
        self.assertEqual(n3[0], 200)
        self.assertAlmostEqual(p3[0], 200 / 210)


class TestEarningsAndMisc(unittest.TestCase):
    def test_three_state(self):
        s = common.sessions()
        t = pd.Timestamp("2026-09-25")

        def row(announce, est, lo=None, hi=None):
            lo = lo or announce
            hi = hi or announce

            def dd1(a):
                i = s.searchsorted(pd.Timestamp(a), side="left")
                return s[i], s[i + 1]
            d, d1 = dd1(announce)
            dl, d1l = dd1(lo)
            dh, d1h = dd1(hi)
            return {"announce": pd.Timestamp(announce), "d": d, "d1": d1, "estimated": est, "lo": pd.Timestamp(lo),
                    "hi": pd.Timestamp(hi), "d_lo": dl, "d1_lo": d1l, "d_hi": dh, "d1_hi": d1h}
        e = pd.Timestamp("2026-10-30")
        tab = pd.DataFrame([row("2026-10-21", False)])
        self.assertEqual(sg.earnings_state("X", t, e, tab)["state"], sg.EARN_CROSS)
        tab = pd.DataFrame([row("2026-11-10", False)])
        self.assertEqual(sg.earnings_state("X", t, e, tab)["state"], sg.EARN_NONE)
        tab = pd.DataFrame([row("2026-10-28", True, "2026-10-22", "2026-11-04")])     # 区间跨过 e
        self.assertEqual(sg.earnings_state("X", t, e, tab)["state"], sg.EARN_UNCERTAIN)
        tab = pd.DataFrame([row("2026-10-14", True, "2026-10-12", "2026-10-16")])     # 区间整体在 (t, e] 内
        self.assertEqual(sg.earnings_state("X", t, e, tab)["state"], sg.EARN_CROSS)
        self.assertGreater(sg.est_pad_days(), 0)

    def test_realised_history_certain_asof_not(self):
        """实际日版在历史上不会出现"不确定"（这正是前视）；时点一致版会，且"不确定"只来自公布日距 t 超过 L 的事件。"""
        L = sg.earn_lead_days()
        n_unsure = 0
        for tk in ("MU", "INTC", "WDC"):
            w = sg.earnings_table(tk)
            for t in pd.date_range("2019-03-01", "2025-06-01", freq="11D"):
                e = t + pd.Timedelta(days=45)
                self.assertIn(sg.earnings_state(tk, t, e)["state"], (sg.EARN_CROSS, sg.EARN_NONE))
                a = sg.earnings_state_asof(tk, t, e)
                if a["state"] == sg.EARN_UNCERTAIN:
                    n_unsure += 1
                    self.assertTrue(((w.announce - t).dt.days > L).any())
                    self.assertTrue(a["any_estimated"])
                # 下一次财报在 L 天以内（已确认）且之后没有其他事件落在 (t, e] 附近时，两版相同
                near = w[(w.announce > t) & (w.announce <= e + pd.Timedelta(days=30))]
                if len(near) and ((near.announce - t).dt.days <= L).all():
                    self.assertEqual(a["state"], sg.earnings_state(tk, t, e)["state"])
        self.assertGreater(n_unsure, 0)

    @staticmethod
    def _tab(announce, center, estimated_live=False):
        """合成一行 earnings_table：实际公布日 announce，时点一致点估计 center（± W）。"""
        s = common.sessions()
        W = sg.est_pad_days()

        def dd1(a):
            i = s.searchsorted(pd.Timestamp(a), side="left")
            return s[i], s[i + 1]
        a, c = pd.Timestamp(announce), pd.Timestamp(center)
        d, d1 = dd1(a)
        cd, cd1 = dd1(c)
        return pd.DataFrame([{
            "announce": a, "d": d, "d1": d1, "estimated": estimated_live, "lo": a, "hi": a, "d_lo": d, "d1_lo": d1,
            "d_hi": d, "d1_hi": d1, "c_announce": c, "c_src": "去年同季+364", "c_d": cd, "c_d1": cd1,
            "c_d1_lo": dd1(c - pd.Timedelta(days=W))[1], "c_d1_hi": dd1(c + pd.Timedelta(days=W))[1],
            "rc_d1_lo": dd1(a - pd.Timedelta(days=W))[1], "rc_d1_hi": dd1(a + pd.Timedelta(days=W))[1]}])

    def test_asof_ignores_unknown_future_date(self):
        """时点一致：t 时尚未确认的事件，改动其实际公布日（仍在 L 天以外）不改变 G7_state_asof；实际日版会变。"""
        t, e = pd.Timestamp("2023-03-01"), pd.Timestamp("2023-04-06")
        L = sg.earn_lead_days()
        center = pd.Timestamp("2023-04-10")
        outs, real = [], []
        for ann in ("2023-04-04", "2023-04-18"):
            self.assertGreater((pd.Timestamp(ann) - t).days, L)
            tab = self._tab(ann, center)
            outs.append(sg.earnings_state_asof("X", t, e, tab, lead=L))
            real.append(sg.earnings_state("X", t, e, tab)["state"])
        self.assertEqual(real, [sg.EARN_CROSS, sg.EARN_NONE])
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(outs[0]["state"], sg.EARN_UNCERTAIN)       # 点估计 ± W 跨过 e
        # 点估计远离 e 时是确定的类别，同样与实际日无关
        for ann in ("2023-04-04", "2023-04-18"):
            self.assertEqual(sg.earnings_state_asof("X", t, e, self._tab(ann, "2023-05-10"), lead=L)["state"], sg.EARN_NONE)
            self.assertEqual(sg.earnings_state_asof("X", t, e, self._tab(ann, "2023-03-20"), lead=L)["state"], sg.EARN_CROSS)

    def test_lead_boundary(self):
        """公布日距 t 恰为 L 天：已确认，取实际日；L + 1 天：估计日，取点估计 ± W。"""
        L = 22
        t = pd.Timestamp("2023-03-01")
        e = t + pd.Timedelta(days=L + 3)
        for gap, expect in ((L, sg.EARN_CROSS), (L + 1, sg.EARN_UNCERTAIN)):
            ann = t + pd.Timedelta(days=gap)
            tab = self._tab(ann, ann + pd.Timedelta(days=1))
            r = sg.earnings_state_asof("X", t, e, tab, lead=L)
            self.assertEqual(r["state"], expect, gap)
            self.assertEqual(r["any_estimated"], gap > L)

    def test_late_estimate(self):
        """点估计区间整段在 t 之前、事件实际尚未发生：挪到 t + L + 1 天。"""
        L = 22
        t = pd.Timestamp("2023-03-01")
        tab = self._tab("2023-04-20", "2023-02-10")
        r = sg.earnings_state_asof("X", t, t + pd.Timedelta(days=10), tab, lead=L)
        self.assertEqual(r["state"], sg.EARN_NONE)
        r2 = sg.earnings_state_asof("X", t, t + pd.Timedelta(days=L + 1), tab, lead=L)
        self.assertTrue(r2["late"])
        self.assertEqual(r2["state"], sg.EARN_UNCERTAIN)
        r3 = sg.earnings_state_asof("X", t, t + pd.Timedelta(days=L + 1 + 3 * sg.est_pad_days()), tab, lead=L)
        self.assertEqual(r3["state"], sg.EARN_CROSS)

    def test_live_equals_realised(self):
        """当期快照：事件都未公布，时点一致版与实际日版相同。"""
        t = common.ASOF
        for tk in ("MU", "INTC", "WDC", "LITE", "NVDA", "TSM", "GOOGL"):
            for dte in (7, 21, 35, 52):
                e = t + pd.Timedelta(days=dte)
                self.assertEqual(sg.earnings_state_asof(tk, t, e)["state"], sg.earnings_state(tk, t, e)["state"], (tk, dte))

    def test_distance_asof(self):
        t = pd.Timestamp("2023-03-01")
        tab = self._tab("2023-04-18", "2023-04-10")
        a = sg.earnings_distance_asof("X", t, tab, lead=22)
        self.assertTrue(a["earn_next_est_asof"])
        self.assertEqual(a["earn_next_d_asof"], tab.c_d.iloc[0])
        self.assertEqual(a["earn_days_to_asof"], common.sessions_between(t, tab.c_d.iloc[0]))
        b = sg.earnings_distance_asof("X", t, self._tab("2023-03-15", "2023-03-20"), lead=22)
        self.assertFalse(b["earn_next_est_asof"])

    def test_lead_from_snapshot(self):
        info = sg.earn_lead_info()
        if info["rule"].startswith("快照"):
            self.assertEqual(info["L"], info["min_unconfirmed_lead"] - 1)
            if info["max_confirmed_lead"] is not None:
                self.assertGreaterEqual(info["L"], info["max_confirmed_lead"])
        else:
            self.assertEqual(info["L"], sg.EARN_LEAD_FALLBACK)

    def test_monthly(self):
        self.assertTrue(sg.is_monthly("2023-03-17"))
        self.assertFalse(sg.is_monthly("2023-03-24"))
        self.assertTrue(sg.is_monthly("2019-04-18"))          # 耶稣受难日周五休市，月度到期挪到周四
        self.assertFalse(sg.is_monthly("2019-04-11"))

    def test_candidate_funnel(self):
        t = pd.Timestamp("2023-03-01")
        e1, e2 = pd.Timestamp("2023-03-31"), pd.Timestamp("2023-06-16")
        rows = [
            ("C", e1, 100, 3.0, 3.2), ("C", e1, 105, 1.5, 1.6),   # 合格
            ("P", e1, 105, 1.5, 1.6),                             # put
            ("C", e2, 105, 4.0, 4.2),                             # DTE > 52
            ("C", e1, 95, 6.0, 6.2), ("C", e1, 150, 0.06, 0.07),  # 实值、虚值 > 40%
            ("C", e1, 130, 0.04, 0.06),                           # bid < 0.05
            ("C", e1, 120, 0.30, 0.30),                           # ask = bid
            ("C", e1, 125, 0.10, 0.20),                           # 价差 67%
        ]
        ch = pd.DataFrame(rows, columns=["option_type", "expiry", "strike", "bid", "ask"])
        c, f = sg.candidates(ch, t, 100.0, 0.04, div_fn=lambda e: (np.array([]), np.array([])))
        self.assertEqual((f["n_calls"], f["n_dte"], f["n_otm"], f["n_bid"], f["n_ask"], f["n_spread"]), (8, 7, 5, 4, 3, 2))
        self.assertEqual(len(c), 2)
        self.assertTrue((c.sigma_src == "mid").all())
        self.assertTrue((c.vega_S >= sg.VEGA_S_MIN).all())
        self.assertEqual(list(c.otm_bin), ["[0,5%)", "[5,10%)"])
        # vega 下限：极短期、远虚值合约剔除并计数
        ch2 = pd.DataFrame([("C", pd.Timestamp("2023-03-08"), 139, 0.05, 0.06)],
                           columns=["option_type", "expiry", "strike", "bid", "ask"])
        c2, f2 = sg.candidates(ch2, t, 100.0, 0.04, div_fn=lambda e: (np.array([]), np.array([])))
        self.assertEqual(f2["n_vega_drop"] + f2["n_no_iv"], 1)
        self.assertEqual(len(c2), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
