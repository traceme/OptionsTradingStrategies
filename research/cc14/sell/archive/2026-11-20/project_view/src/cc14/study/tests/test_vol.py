"""vol.py、xi.py、vol_study.py 的单元测试（合成数据为主，另有对已生成输出的冒烟检查）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc14/study/tests -v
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
from cc14.model import common, core, vol, xi  # noqa: E402
import vol_study as vs  # noqa: E402


# ------------------------------------------------------------------ 合成数据
def synth_name(n, seed, start_i=0, excl_every=63, vol_level=0.02):
    """GARCH 型日收益与一致的 OHLC 日方差；每 excl_every 天两个财报日。index 取真实交易日。"""
    rng = np.random.default_rng(seed)
    s = common.sessions()
    idx = s[(s >= pd.Timestamp("2018-01-02"))][start_i:start_i + n]
    om, al, be = vol_level ** 2 * 0.05, 0.08, 0.87
    h = vol_level ** 2
    r = np.empty(n)
    for i in range(n):
        r[i] = math.sqrt(h) * rng.standard_normal()
        h = om + al * r[i] ** 2 + be * h
    ogk = r ** 2 * rng.uniform(0.6, 1.4, n) + 1e-6
    excl = np.zeros(n, bool)
    ev = []
    for k in range(30, n - 1, excl_every):
        excl[k] = excl[k + 1] = True
        ev += [idx[k], idx[k + 1]]
    r[0] = np.nan
    excl[0] = True
    return pd.DataFrame({"r": r, "ogk": ogk, "excl": excl}, index=idx), pd.DatetimeIndex(ev)


def synth_panel(n=900):
    panel, evd, iv = {}, {}, {}
    for k, t in enumerate(["AAA", "BBB", "CCC", "DDD"]):
        nd, ev = synth_name(n - 100 * (k == 3), seed=k + 1, start_i=100 * (k == 3), vol_level=0.015 + 0.005 * k)
        panel[t], evd[t] = nd, ev
        if k < 3:
            rng = np.random.default_rng(100 + k)
            rv = np.sqrt(252 * (nd.r.fillna(0) ** 2).rolling(21, min_periods=5).mean()).bfill()
            iv[t] = (rv * np.exp(0.1 * rng.standard_normal(len(rv)))).clip(lower=0.05)
    return panel, iv, evd


def fit_dates_of(idx):
    s = pd.Series(idx, index=idx)
    return pd.DatetimeIndex(s.groupby([idx.year, idx.month]).max().values)[:-1]


# ------------------------------------------------------------------ 损失与检验
class TestStats(unittest.TestCase):
    def test_qlike(self):
        self.assertAlmostEqual(float(vs.qlike(0.3, 0.3)), 0.0, places=14)
        self.assertTrue(np.all(vs.qlike(np.array([0.1, 0.5]), np.array([0.3, 0.3])) > 0))
        # 同等比例误差下，低估（f < y）的损失大于高估
        self.assertGreater(float(vs.qlike(1.0, 0.5)), float(vs.qlike(1.0, 2.0)))

    def test_nw_lrv(self):
        rng = np.random.default_rng(0)
        e = rng.standard_normal(200)
        e -= e.mean()
        self.assertAlmostEqual(vs.nw_lrv(e, 0), float(e @ e), places=10)
        L = 3
        man = sum((1 - abs(l) / (L + 1)) * sum(e[t] * e[t - abs(l)] for t in range(abs(l), len(e))) for l in range(-L, L + 1))
        self.assertAlmostEqual(vs.nw_lrv(e, L), man, places=8)

    def test_dm_single_series(self):
        rng = np.random.default_rng(1)
        n = 4000
        dates = pd.date_range("2020-01-01", periods=n)
        d = rng.standard_normal(n)
        r = vs.dm_test(pd.Series(d), pd.Series(dates), 0)
        self.assertAlmostEqual(r["dm_stat"], d.mean() / (math.sqrt(((d - d.mean()) ** 2).sum()) / n), places=10)
        self.assertLess(abs(r["dm_stat"]), 4)
        r2 = vs.dm_test(pd.Series(d - 0.2), pd.Series(dates), 5)
        self.assertLess(r2["p_one_a_better"], 1e-6)

    def test_dm_panel_aggregation(self):
        # 同日两名字：按日期求和后再做 NW
        dates = pd.Series(np.repeat(pd.date_range("2021-01-01", periods=50), 2))
        d = pd.Series(np.tile([1.0, -1.0], 50) + 0.1)
        r = vs.dm_test(d, dates, 2)
        self.assertAlmostEqual(r["mean_diff"], 0.1, places=12)
        self.assertEqual(r["n_obs"], 100)
        self.assertEqual(r["n_dates"], 50)

    def test_pooled_boot_identity(self):
        rng = np.random.default_rng(2)
        sub = pd.DataFrame({"ticker": rng.choice(["A", "B", "C"], 300), "q": rng.choice(["2020Q1", "2020Q2", "2020Q3", "2020Q4"], 300),
                            "x": rng.standard_normal(300), "y": rng.standard_normal(300)})
        qc = np.array(sorted(sub.q.unique()))
        C = np.ones((1, len(qc)))
        for wt in ["obs", "name_equal"]:
            b = vs.pooled_boot(sub, ["x", "y"], wt, C, qc)[0]
            np.testing.assert_allclose(b, vs.point_mean(sub, ["x", "y"], wt), rtol=1e-12)


# ------------------------------------------------------------------ F1–F6 基本块
class TestBlocks(unittest.TestCase):
    def test_ewma(self):
        rng = np.random.default_rng(3)
        r2 = rng.standard_normal(100) ** 2
        out = vol.ewma_var(r2, 0.94, 20)
        s = r2[:20].mean()
        for k in range(20, 100):
            s = 0.94 * s + 0.06 * r2[k]
            self.assertAlmostEqual(out[k], s, places=12)
        self.assertTrue(np.isnan(out[18]))

    def test_garch_filter_and_h_avg(self):
        rng = np.random.default_rng(4)
        r2 = rng.standard_normal(50) ** 2
        om, al, be, s0 = 0.1, 0.1, 0.8, 1.0
        out = vol.garch_filter(r2, om, al, be, s0)
        s = s0
        for k in range(1, 51):
            s = om + al * r2[k - 1] + be * s
            self.assertAlmostEqual(out[k], s, places=12)
        s1 = np.array([2.0])
        self.assertAlmostEqual(float(vol.garch_h_avg(s1, om, al, be, 1)[0]), 2.0, places=12)
        # h 天平均 = 逐日期望方差的平均
        sbar = om / (1 - al - be)
        man = np.mean([sbar + (2.0 - sbar) * (al + be) ** (k - 1) for k in range(1, 22)])
        self.assertAlmostEqual(float(vol.garch_h_avg(s1, om, al, be, 21)[0]), man, places=12)

    def test_garch_fit_recovers(self):
        rng = np.random.default_rng(5)
        n, om, al, be = 8000, 2e-5, 0.08, 0.9
        h = om / (1 - al - be)
        r = np.empty(n)
        for i in range(n):
            r[i] = math.sqrt(h) * rng.standard_normal()
            h = om + al * r[i] ** 2 + be * h
        p = vol.garch_fit(r ** 2)
        self.assertLess(abs(p["alpha"] - al), 0.03)
        self.assertLess(abs(p["beta"] - be), 0.04)
        self.assertLess(abs(p["omega"] / (1 - p["alpha"] - p["beta"]) / (om / (1 - al - be)) - 1), 0.25)

    def test_features_and_targets(self):
        nd, _ = synth_name(300, seed=7)
        f = vol.price_features(nd)
        d = nd[~nd.excl]
        t = d.index[100]
        last20 = d.r.loc[:t].values[-20:]
        self.assertAlmostEqual(f.loc[t, "rv20"], 252 * np.mean(last20 ** 2), places=12)
        self.assertAlmostEqual(f.loc[t, "F1"], (0.5 * (math.sqrt(f.loc[t, "rv20"]) + math.sqrt(f.loc[t, "rv63"]))) ** 2, places=12)
        # 财报日当天的特征 = 前一个扩散日的特征
        ex = nd.index[nd.excl][3]
        prev = d.index[d.index < ex][-1]
        self.assertAlmostEqual(f.loc[ex, "rv20"], f.loc[prev, "rv20"], places=14)
        tg = vol.targets(nd, 21)
        j = 25
        win = nd.iloc[j + 1:j + 22]
        w = win[~win.excl]
        self.assertAlmostEqual(tg.y.iloc[j], 252 * np.mean(w.r.values ** 2), places=12)
        self.assertEqual(tg.h_eff.iloc[j], len(w))
        self.assertEqual(tg.t_end.iloc[j], nd.index[j + 21])
        self.assertTrue(np.isnan(tg.y.iloc[-1]))

    def test_no_event_ahead(self):
        dates = pd.DatetimeIndex(["2024-01-02", "2024-01-20", "2024-02-10"])
        ev = pd.DatetimeIndex(["2024-02-01"])
        np.testing.assert_array_equal(vol.no_event_ahead(dates, ev, 30), [False, False, True])


# ------------------------------------------------------------------ 时点一致
class TestPointInTime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel, cls.iv, cls.evd = synth_panel()
        idx = cls.panel["AAA"].index
        cls.fd = fit_dates_of(idx)
        cls.fc, cls.prm = vol.build_forecasts(cls.panel, cls.iv, cls.evd, fit_dates=cls.fd)

    def test_truncation_invariance(self):
        """把 cut 之后的数据改成任意值（或删去），cut 及以前的全部预测不变。"""
        cut = self.fd[-8]
        pt = {t: nd[nd.index <= cut] for t, nd in self.panel.items()}
        ivt = {t: s[s.index <= cut] for t, s in self.iv.items()}
        fct, _ = vol.build_forecasts(pt, ivt, self.evd, fit_dates=self.fd[self.fd <= cut])
        a = self.fc[self.fc.date <= cut].sort_values(["ticker", "h", "date"]).reset_index(drop=True)
        b = fct.sort_values(["ticker", "h", "date"]).reset_index(drop=True)
        self.assertEqual(len(a), len(b))
        for m in vol.ALL_METHODS + vol.LOGNORM_METHODS:
            np.testing.assert_allclose(a[m].values, b[m].values, rtol=1e-10, equal_nan=True, err_msg=m)
        for m in ["F5", "F6", "F7"]:
            self.assertGreater(np.isfinite(a[m]).sum(), 100, m)

    def test_future_shock_does_not_leak(self):
        cut = self.fd[-6]
        pp = {}
        for t, nd in self.panel.items():
            nd2 = nd.copy()
            nd2.loc[nd2.index > cut, "r"] *= 5.0
            nd2.loc[nd2.index > cut, "ogk"] *= 25.0
            pp[t] = nd2
        fc2, _ = vol.build_forecasts(pp, self.iv, self.evd, fit_dates=self.fd)
        a = self.fc[self.fc.date <= cut].sort_values(["ticker", "h", "date"])
        b = fc2[fc2.date <= cut].sort_values(["ticker", "h", "date"])
        for m in vol.ALL_METHODS + vol.LOGNORM_METHODS:
            np.testing.assert_allclose(a[m].values, b[m].values, rtol=1e-10, equal_nan=True, err_msg=m)
        c = fc2[fc2.date > cut]
        self.assertGreater((c.F2.values / self.fc[self.fc.date > cut].sort_values(["ticker", "h", "date"]).F2.values).max(), 2)

    def test_f5_bias_correction_and_f7_range(self):
        p = self.prm[(self.prm.method == "F5") & (self.prm.h == 21)]
        self.assertTrue((p[p.param == "s2"].value > 0).all())
        self.assertTrue((p[p.param == "smear"].value > 1).all())
        # v0.3：F5 = exp(ŷ)·S_D，F5_lognorm = exp(ŷ + ½s²)，两者之比 = S_D / exp(½s²)（同一重估日、同一 h）
        for meth, col, lcol in (("F5", "F5", "F5_lognorm"), ("F7", "F7", "F7_lognorm")):
            q = self.prm[(self.prm.method == meth) & self.prm.param.isin(["s2", "smear"])
                         & (self.prm.ticker.isna() | (self.prm.ticker == ""))]
            w = q.pivot_table(index=["fit_date", "h"], columns="param", values="value")
            f = self.fc[np.isfinite(self.fc[col])]
            self.assertGreater(len(f), 50, meth)
            exp_ratio = (w.smear / np.exp(0.5 * w.s2)).reindex(pd.MultiIndex.from_arrays([f.fit_date, f.h])).values
            np.testing.assert_allclose((f[col] / f[lcol]).values, exp_ratio, rtol=1e-10, err_msg=meth)
        r = self.fc[(self.fc.h == 21) & np.isfinite(self.fc.F7)]
        self.assertTrue(r.f7_in_range.all())
        self.assertTrue(((r.f7_pct >= vol.F7_PCT[0] - 1e-9) & (r.f7_pct <= 100)).all())
        # 不在范围内的起点 F7 为空
        out = self.fc[(self.fc.h == 21) & np.isfinite(self.fc.iv30) & ~self.fc.f7_in_range & self.fc.fit_date.notna()]
        self.assertTrue(out.F7.isna().all())

    def test_garch_pooled_then_own(self):
        f6 = self.prm[(self.prm.method == "F6") & (self.prm.param == "pooled") & (self.prm.ticker == "AAA")]
        self.assertEqual(f6.value.iloc[0], 1.0)       # 早期观测 < 500：合并参数
        self.assertEqual(f6.value.iloc[-1], 0.0)      # 后期：逐名 MLE


class TestDuan(unittest.TestCase):
    def test_duan_helper(self):
        self.assertAlmostEqual(vol.duan_smear(np.array([0.3, 0.3, np.nan])), math.exp(0.3), places=14)
        rng = np.random.default_rng(12)
        e = 0.6 * rng.standard_normal(400_000)
        self.assertAlmostEqual(vol.duan_smear(e) / math.exp(0.5 * 0.36), 1.0, delta=0.01)   # 正态时与 exp(½s²) 一致
        # 右偏残差（中心化的对数正态型）：smearing 大于 exp(½s²)
        z = rng.standard_normal(400_000)
        e2 = np.exp(0.8 * z)
        e2 = e2 - e2.mean()
        self.assertGreater(vol.duan_smear(e2), math.exp(0.5 * e2.var()))

    def test_smear_uses_training_residuals(self):
        """合成面板：重估日 m 的 S_D = 该次训练样本（t_end ≤ m，自有 FE 名字）组内残差的 mean(exp(e))。"""
        panel, iv, evd = synth_panel(700)
        fd = fit_dates_of(panel["AAA"].index)
        fc, prm = vol.build_forecasts(panel, iv, evd, fit_dates=fd, horizons=(21,))
        m = fd[-3]
        tg = vol.all_targets(panel, (21,))
        d = fc.merge(tg, on=["ticker", "date", "h"])
        feats = pd.concat([vol.price_features(panel[t]).assign(ticker=t, date=lambda x: x.index) for t in panel], ignore_index=True)
        d = d.merge(feats[["ticker", "date", "lv1", "lv5", "lv22"]], on=["ticker", "date"])
        tr = d[np.isfinite(d[["lv1", "lv5", "lv22"]]).all(axis=1) & np.isfinite(np.log(d.y)) & (d.t_end <= m)].copy()
        cnt = tr.groupby("ticker").size()
        tr = tr[tr.ticker.isin(cnt[cnt >= vol.F5_FE_MIN_ROWS].index)]
        tr["ly"] = np.log(tr.y)
        X = ["lv1", "lv5", "lv22"]
        g = tr.groupby("ticker")
        Xd = (tr[X] - g[X].transform("mean")).values
        yd = (tr.ly - g.ly.transform("mean")).values
        b = np.linalg.lstsq(Xd, yd, rcond=None)[0]
        sD = float(np.mean(np.exp(yd - Xd @ b)))
        got = prm[(prm.method == "F5") & (prm.fit_date == m) & (prm.param == "smear")].value.iloc[0]
        self.assertAlmostEqual(got, sD, places=10)


# ------------------------------------------------------------------ F5 新上市名字的收缩固定效应
class TestF5Shrink(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        panel, evd = {}, {}
        for k, t in enumerate(["AAA", "BBB", "CCC"]):
            panel[t], evd[t] = synth_name(900, seed=k + 1, vol_level=0.015 + 0.003 * k)
        panel["NEWX"], evd["NEWX"] = synth_name(300, seed=9, start_i=600, vol_level=0.05)   # 晚上市、高波动
        cls.panel, cls.evd = panel, evd
        cls.fd = fit_dates_of(panel["AAA"].index)
        cls.fc, cls.prm = vol.build_forecasts(panel, {}, evd, fit_dates=cls.fd)

    def test_prior_rule(self):
        fe = pd.Series({"GOOGL": -0.9, "TXN": -0.8, "NBIS": 0.1, "TEM": -0.1, "MU": -0.5})
        self.assertEqual(vol.f5_fe_prior("CBRS", fe, -0.6), (0.0, "analog"))        # 中位数(0.1, −0.1)
        self.assertEqual(vol.f5_fe_prior("NBIS", fe, -0.6), (-0.1, "analog"))       # 不含本名
        self.assertEqual(vol.f5_fe_prior("CBRS", fe, 0.5), (0.5, "pool"))           # 取两者较大
        self.assertEqual(vol.f5_fe_prior("BE", fe, -0.6), (-0.6, "pool"))           # 非类比名字
        self.assertEqual(vol.f5_fe_prior("CBRS", pd.Series({"MU": -0.5}), -0.5), (-0.5, "pool"))  # 类比组都无自有 FE

    def test_shrinkage_formula(self):
        p = self.prm[(self.prm.method == "F5") & (self.prm.ticker == "NEWX")]
        w = p.pivot_table(index=["fit_date", "h"], columns="param", values="value", dropna=False)
        self.assertTrue(w.fe.notna().any())                      # 满 126 行后改用自有 FE
        w = w[w.fe_w.notna()]                                    # 只看收缩阶段
        w["fe_own_raw"] = w.fe_own_raw.astype(float)
        self.assertTrue(len(w) > 0 and (w.fe_w > 0).any() and (w.fe_w == 0).any())
        g = self.prm[(self.prm.method == "F5") & (self.prm.ticker.isna() | (self.prm.ticker == ""))]
        k = g[g.param == "fe_k"].set_index(["fit_date", "h"]).value
        for (m, h), r in w.iterrows():
            ne = r.fe_own_rows / h
            exp_w = ne / (ne + k.loc[(m, h)]) if r.fe_own_rows >= vol.F5_FE_OWN_MIN else 0.0
            self.assertAlmostEqual(r.fe_w, exp_w, places=12)
            exp_a = r.fe_w * r.fe_own_raw + (1 - r.fe_w) * r.fe_prior if r.fe_w > 0 else r.fe_prior
            self.assertAlmostEqual(r.fe_used, exp_a, places=12)
        # 本名数据权重随训练行数单调不减（同一 h）
        for h, g2 in w.reset_index().groupby("h"):
            self.assertTrue((np.diff(g2.sort_values("fit_date").fe_w.values) >= -1e-12).all())

    def test_high_vol_new_name_not_pulled_down(self):
        """高波动新名字：本名残差为正，收缩后的 F5 高于旧规则（借全池中位数）；自有 FE 名字两列相同。"""
        f = self.fc[(self.fc.ticker == "NEWX") & self.fc.f5_fe_borrowed & (self.fc.f5_fe_w > 0) & np.isfinite(self.fc.F5)]
        self.assertGreater(len(f), 20)
        self.assertTrue((f.F5 > f.F5_fe_poolmed).all())
        o = self.fc[~self.fc.f5_fe_borrowed & np.isfinite(self.fc.F5)]
        np.testing.assert_allclose(o.F5.values, o.F5_fe_poolmed.values, rtol=1e-12)
        self.assertTrue((o.f5_fe_w == 1.0).all() and (o.f5_fe_prior == "own").all())

    def test_truncation_invariance_new_name(self):
        cut = self.panel["NEWX"].index[80]
        pt = {t: nd[nd.index <= cut] for t, nd in self.panel.items()}
        fct, _ = vol.build_forecasts(pt, {}, self.evd, fit_dates=self.fd[self.fd <= cut])
        a = self.fc[self.fc.date <= cut].sort_values(["ticker", "h", "date"]).reset_index(drop=True)
        b = fct.sort_values(["ticker", "h", "date"]).reset_index(drop=True)
        for m in ["F5", "F5_fe_poolmed", "f5_fe_w"]:
            np.testing.assert_allclose(a[m].values.astype(float), b[m].values.astype(float), rtol=1e-10, equal_nan=True, err_msg=m)


# ------------------------------------------------------------------ ξ
class TestXi(unittest.TestCase):
    def test_xi_name(self):
        nd, _ = synth_name(200, seed=9)
        sig = pd.Series(0.3, index=nd.index)
        x = xi.xi_name(nd, sig, sig * 2, grid=(10, 35), start=nd.index[0], entry=nd.index[5])
        self.assertTrue((x.t >= nd.index[5]).all())
        d = nd[~nd.excl]
        m = d.r.mean()
        row = x[(x.h == 10)].iloc[7]
        j = nd.index.get_loc(row.t)
        win = nd.iloc[j + 1:j + 11]
        w = win[~win.excl].r.values
        self.assertEqual(row.h_eff, len(w))
        self.assertAlmostEqual(row.xi, (w - m).sum() / (0.3 * math.sqrt(len(w) / 252)), places=10)
        self.assertAlmostEqual(row.xi_raw, w.sum() / (0.3 * math.sqrt(len(w) / 252)), places=10)
        # h > 30 用 42 日预测
        self.assertTrue(np.allclose(x[x.h == 35].sigma_hat, 0.6))
        self.assertTrue((x[x.h == 35].sigma_h == 42).all())

    def test_xi_pit_uses_only_data_through_t(self):
        """xi_pit 的均值 m̄_t 只用起点 t 收盘及以前的扩散日收益（≥ 63 个），与窗口 (t, t+h] 无关。"""
        nd, _ = synth_name(400, seed=21)
        sig = pd.Series(0.3, index=nd.index)
        x = xi.xi_name(nd, sig, sig, grid=(10,), start=nd.index[0])
        pm = xi.pit_mean(nd)
        # 门槛：截至 t 的扩散观测 < 63 时为 nan
        cc = (~nd.excl).cumsum()
        self.assertTrue(pm[cc < xi.PIT_MIN_OBS].isna().all())
        self.assertTrue(pm[cc >= xi.PIT_MIN_OBS].notna().all())
        self.assertTrue(x[x.t.map(cc) < xi.PIT_MIN_OBS].xi_pit.isna().all())
        row = x[x.t == nd.index[150]].iloc[0]
        j = 150
        d_ = nd.iloc[:j + 1]
        m_t = d_[~d_.excl].r.mean()
        self.assertAlmostEqual(row.m_pit, m_t, places=14)
        win = nd.iloc[j + 1:j + 11]
        w = win[~win.excl].r.values
        self.assertAlmostEqual(row.xi_pit, (w - m_t).sum() / (0.3 * math.sqrt(len(w) / 252)), places=10)

    def test_xi_pit_truncation_invariance(self):
        """截断 t 之后的数据：m̄_t 不变；截断到窗口终点：xi_pit(t) 不变。"""
        nd, _ = synth_name(400, seed=22)
        sig = pd.Series(0.3, index=nd.index)
        full = xi.xi_name(nd, sig, sig, grid=(10, 20), start=nd.index[0])
        pm = xi.pit_mean(nd)
        for j in (70, 150, 300):
            t = nd.index[j]
            self.assertEqual(xi.pit_mean(nd.iloc[:j + 1]).iloc[-1], pm.iloc[j])
            for h in (10, 20):
                cut = xi.xi_name(nd.iloc[:j + h + 1], sig, sig, grid=(h,), start=nd.index[0])
                a = full[(full.t == t) & (full.h == h)].xi_pit.iloc[0]
                b = cut[cut.t == t].xi_pit.iloc[0]
                self.assertEqual(a, b)
                # 截断到 t（窗口数据全无）时该起点没有行，但更早起点的 m_pit 不变
                c2 = xi.xi_name(nd.iloc[:j + 1], sig, sig, grid=(h,), start=nd.index[0])
                if len(c2):
                    chk = full[(full.h == h)].set_index("t").m_pit.reindex(c2.t)
                    np.testing.assert_array_equal(c2.m_pit.values, chk.values)

    def test_xi_pit_window_shift(self):
        """把窗口 (t, t+h] 内的扩散日收益整体加 c：xi_pit(t) 恰好变化 h_eff·c/den（均值不含窗口；旧口径会一起移动）。"""
        nd, _ = synth_name(400, seed=23)
        sig = pd.Series(0.3, index=nd.index)
        j, h, c = 200, 20, 0.01
        nd2 = nd.copy()
        win = nd2.index[j + 1:j + h + 1]
        nd2.loc[win, "r"] += c
        a = xi.xi_name(nd, sig, sig, grid=(h,), start=nd.index[0])
        b = xi.xi_name(nd2, sig, sig, grid=(h,), start=nd.index[0])
        ra, rb = a[a.t == nd.index[j]].iloc[0], b[b.t == nd.index[j]].iloc[0]
        self.assertEqual(ra.m_pit, rb.m_pit)
        den = 0.3 * math.sqrt(ra.h_eff / 252)
        self.assertAlmostEqual(rb.xi_pit - ra.xi_pit, ra.h_eff * c / den, places=10)
        self.assertNotAlmostEqual(rb.xi - ra.xi, ra.h_eff * c / den, places=4)   # 全样本均值版本会随之移动

    def test_weights_and_asof(self):
        pool = pd.DataFrame({"ticker": ["A"] * 3 + ["B"] * 1 + ["A"] * 2, "h": [10, 10, 10, 10, 20, 20],
                             "t": pd.to_datetime(["2020-01-01"] * 6), "t_end": pd.to_datetime(["2020-01-10", "2020-02-10", "2020-03-10", "2020-01-10", "2020-01-10", "2020-01-10"]),
                             "xi": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6], "xi_pit": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6]})
        w = xi.add_weights(pool)
        g = w.groupby(["h", "ticker"]).w.sum()
        self.assertAlmostEqual(g.loc[(10, "A")], 0.5)
        self.assertAlmostEqual(g.loc[(10, "B")], 0.5)
        self.assertAlmostEqual(g.loc[(20, "A")], 1.0)
        a = xi.pool_asof("2020-01-31", 10, pool=pool)
        self.assertEqual(len(a), 2)
        self.assertAlmostEqual(a.w.sum(), 1.0)

    def test_wstats_equal_weights(self):
        rng = np.random.default_rng(11)
        v = np.sort(rng.standard_normal(1001))
        st = xi._wstats(v, np.full((1, len(v)), 1 / len(v)))
        for q in xi.QS:
            k = f"q{q * 100:g}".replace(".", "")
            self.assertAlmostEqual(float(st[k][0]), float(np.quantile(v, q, method="inverted_cdf")), places=12)
        self.assertAlmostEqual(float(st["var"][0]), float(v.var()), places=12)


# ------------------------------------------------------------------ IV30 剔除财报
def synth_chain(asof, S, r, sd, se, event_dte, dtes, strikes_rel=np.arange(0.7, 1.31, 0.05)):
    rows = []
    for dte in dtes:
        T = dte / 365
        w = sd ** 2 * T + (se ** 2 if dte >= event_dte + 1 else 0.0)
        iv = math.sqrt(w / T)
        F = S * math.exp(r * T)
        for k in strikes_rel:
            K = round(S * k, 2)
            c = float(core.black_price(F, K, T, r, iv))
            p = c - math.exp(-r * T) * (F - K)
            for typ, pr in (("call", c), ("put", p)):
                rows.append({"expiry": asof + pd.Timedelta(days=dte), "strike": K, "option_type": typ,
                             "bid": pr * 0.999, "ask": pr * 1.001})
    return pd.DataFrame(rows)


class TestIV30(unittest.TestCase):
    def test_pre_post(self):
        asof, S, r, sd, se = pd.Timestamp("2026-09-25"), 50.0, 0.04, 0.5, 0.10
        ch = synth_chain(asof, S, r, sd, se, 20, [14, 35, 63])
        term = vol.atm_term(ch, asof, r, S)
        np.testing.assert_allclose(term.atm_iv.iloc[0], sd, rtol=2e-3)
        ev = pd.DataFrame({"d": [asof + pd.Timedelta(days=20)], "d1": [asof + pd.Timedelta(days=21)]})
        res = vol.iv30_ex_event(term, ev, asof)
        self.assertEqual(res["iv_case"], "pre_post")
        self.assertAlmostEqual(res["iv30_ex"], sd, delta=0.003)
        self.assertAlmostEqual(res["sigma_E"], se, delta=0.003)
        self.assertGreater(res["iv30_raw"], res["iv30_ex"])

    def test_post_regression(self):
        asof, S, r, sd, se = pd.Timestamp("2026-09-25"), 80.0, 0.04, 0.6, 0.12
        ch = synth_chain(asof, S, r, sd, se, 3, [7, 14, 28, 49])
        term = vol.atm_term(ch, asof, r, S)
        ev = pd.DataFrame({"d": [asof + pd.Timedelta(days=3)], "d1": [asof + pd.Timedelta(days=4)]})
        res = vol.iv30_ex_event(term, ev, asof)
        self.assertEqual(res["iv_case"], "post_regression")
        self.assertAlmostEqual(res["iv30_ex"], sd, delta=0.005)
        self.assertAlmostEqual(res["sigma_E"], se, delta=0.005)

    def test_stale_spot_parity_forward(self):
        """报价按真实现价 50 生成。用真实收盘作参考：全部到期采用平价远期并还原真实 IV；
        用比真实低 4% 的陈旧现价定远期（旧做法），ATM IV 明显偏离（方向取决于偏斜，真实链上偏高）；
        若参考现价本身偏离 > 2%，平价远期被质检拒绝并注明（所以 chain_iv30 用收盘价而非链文件 underlying_price 作参考）。"""
        asof, S, r, sd = pd.Timestamp("2026-09-25"), 50.0, 0.04, 0.5
        ch = synth_chain(asof, S, r, sd, 0.0, 999, [14, 35, 63])
        good = vol.atm_term(ch, asof, r, S)
        self.assertTrue((good.F_src == "parity").all())
        np.testing.assert_allclose(good.atm_iv.values, sd, rtol=2e-3)
        np.testing.assert_allclose(good.F.values, S * np.exp(r * good["T"].values), rtol=1e-6)
        bad = vol.atm_term(ch, asof, r, S * 0.96, forward="spot")
        self.assertTrue((np.abs(bad.atm_iv.values - sd) > 0.02).all(), bad.atm_iv.values)
        guard = vol.atm_term(ch, asof, r, S * 0.96)
        self.assertTrue(guard.F_src.str.startswith("spot(平价偏离").all(), guard.F_src.tolist())

    def test_parity_forward_small_offset(self):
        """参考现价偏离 1%（< 2%）时采用平价远期，IV 不受参考现价影响。"""
        asof, S, r, sd = pd.Timestamp("2026-09-25"), 80.0, 0.04, 0.6
        ch = synth_chain(asof, S, r, sd, 0.0, 999, [21, 42])
        t1 = vol.atm_term(ch, asof, r, S * 1.01)
        self.assertTrue((t1.F_src == "parity").all())
        np.testing.assert_allclose(t1.atm_iv.values, sd, rtol=2e-3)
        np.testing.assert_allclose(t1.S_parity.values, S, rtol=1e-4)

    def test_no_event(self):
        asof, S, r = pd.Timestamp("2026-09-25"), 20.0, 0.04
        ch = synth_chain(asof, S, r, 0.4, 0.0, 999, [21, 42])
        term = vol.atm_term(ch, asof, r, S)
        res = vol.iv30_ex_event(term, pd.DataFrame(columns=["d", "d1"]), asof)
        self.assertEqual(res["iv_case"], "no_event_in_term")
        self.assertAlmostEqual(res["iv30_ex"], 0.4, delta=0.002)


# ------------------------------------------------------------------ 已生成输出的冒烟检查
@unittest.skipUnless(vol.FORECAST_CACHE.exists() and vol.SELECTION.exists(), "尚未运行 vol_study.py")
class TestOutputs(unittest.TestCase):
    def test_api_current(self):
        m = vol.selected_method()
        self.assertIn(m, vol.PRICE_METHODS)
        for t in common.TICKERS14:
            for h in vol.HORIZONS:
                s = vol.sigma_hat(t, common.ASOF, h)
                self.assertTrue(np.isfinite(s) and 0.05 < s < 3.0, (t, h, s))
        # 周六查询返回周五的值；最早日期之前为 nan
        self.assertEqual(vol.forecast_var("MU", "2026-09-26", m, 21), vol.forecast_var("MU", "2026-09-25", m, 21))
        self.assertTrue(np.isnan(vol.forecast_var("MU", "2010-01-01", m, 21)))

    def test_sigma_current_spot_check(self):
        """§1：链文件 underlying_price 偏离收盘 > 0.5% 须报警（报警列与偏离一致）；平价现价与收盘一致（< 1%）。
        v0.3：Cboe 链已按收盘重建，当前应无报警；S_close_raw 即 prices_daily 的 ASOF close_raw。"""
        sc = pd.read_csv(vs.OUT / "sigma_current.csv")
        np.testing.assert_array_equal(sc.S_dev_warn.values, (np.abs(sc.S_chain / sc.S_close_raw - 1) > 0.005).values)
        self.assertTrue((np.abs(sc.S_parity / sc.S_close_raw - 1) < 0.01).all(), sc[["ticker", "S_parity", "S_close_raw"]])
        self.assertFalse(sc.S_dev_warn.any(), sc[sc.S_dev_warn][["ticker", "S_chain", "S_close_raw"]])
        cr = common.load_prices("close_raw", common.TICKERS14).loc[common.ASOF]
        np.testing.assert_allclose(sc.set_index("ticker").S_close_raw.reindex(cr.index).values, cr.values, rtol=1e-12)

    def test_sigma_current_file(self):
        sc = pd.read_csv(vs.OUT / "sigma_current.csv")
        self.assertEqual(sorted(sc.ticker), sorted(common.TICKERS14))
        m = vol.selected_method()
        for r in sc.itertuples():
            self.assertAlmostEqual(r.sigma_P_pure_h21, math.sqrt(vol.forecast_var(r.ticker, common.ASOF, m, 21)), places=10)

    def test_xi_pool(self):
        p = xi.load_pool()
        self.assertTrue((p.t_end <= common.ASOF).all())
        self.assertTrue((p.t >= vol.SAMPLE_START).all())
        np.testing.assert_allclose(p.groupby("h").w.sum().values, 1.0, rtol=1e-9)
        cb = p[p.ticker == "CBRS"]
        if len(cb):
            self.assertGreaterEqual(cb.t.min(), xi.entry_date("CBRS"))
        # sigma_fe_borrowed 与预测缓存一致
        fc = vol.load_forecasts()
        chk = p.sample(2000, random_state=1).merge(fc[["ticker", "date", "h", "f5_fe_borrowed"]],
                                                     left_on=["ticker", "t", "sigma_h"], right_on=["ticker", "date", "h"],
                                                     suffixes=("", "_fc"))
        np.testing.assert_array_equal(chk.sigma_fe_borrowed.values, chk.f5_fe_borrowed.values.astype(bool))

    def test_api_pit_frame(self):
        m = vol.selected_method()
        f = vol.pit_sigma_frame("INTC", 21)
        self.assertEqual(list(f.columns), ["sigma_sel", "sigma_F1", "method_sel", "fit_date"])
        t = pd.Timestamp("2024-06-14")
        self.assertAlmostEqual(f.loc[:t].sigma_sel.iloc[-1], vol.sigma_hat("INTC", t, 21), places=12)
        self.assertAlmostEqual(f.loc[:t].sigma_F1.iloc[-1], vol.sigma_hat("INTC", t, 21, "F1"), places=12)
        self.assertEqual(vol.sigma_series("INTC", 42).name, m)
        self.assertTrue((f.fit_date.dropna() <= f.index[f.fit_date.notna()]).all())

    def test_smearing_in_cache(self):
        """缓存中 F5/F5_lognorm、F7/F7_lognorm 之比 = 该重估日的 S_D / exp(½s²)。"""
        fc = vol.load_forecasts()
        prm = pd.read_csv(vol.FIT_PARAMS, parse_dates=["fit_date"])
        for meth, lcol in vol.LOGNORM_VARIANT.items():
            q = prm[(prm.method == meth) & prm.param.isin(["s2", "smear"]) & prm.ticker.isna()]
            w = q.pivot_table(index=["fit_date", "h"], columns="param", values="value")
            f = fc[np.isfinite(fc[meth])].sample(5000, random_state=3)
            exp_ratio = (w.smear / np.exp(0.5 * w.s2)).reindex(pd.MultiIndex.from_arrays([f.fit_date, f.h])).values
            np.testing.assert_allclose((f[meth] / f[lcol]).values, exp_ratio, rtol=1e-9, err_msg=meth)

    def test_revision_outputs(self):
        sel = vol.selection()
        rv = sel["v03_smearing_revision"]
        rev = pd.read_csv(vs.OUT / "smearing_revision.csv")
        r = rev[(rev.h == 21) & (rev["sample"] == "common") & (rev.weighting == "obs")].set_index("method")
        self.assertAlmostEqual(rv["after_duan"]["h21_common_qlike"]["F5"], r.loc["F5", "qlike_after"], places=12)
        self.assertAlmostEqual(rv["before_lognorm"]["h21_common_qlike"]["F5"], r.loc["F5", "qlike_before"], places=12)
        # 未受影响的方法修订前后相同
        un = rev[~rev.affected]
        np.testing.assert_allclose(un.qlike_after.values, un.qlike_before.values, rtol=1e-12)
        self.assertEqual(rv["selection_changed"], rv["before_lognorm"]["sigma_p_method"] != rv["after_duan"]["sigma_p_method"])

    def test_sigma_current_bias_columns(self):
        sc = pd.read_csv(vs.OUT / "sigma_current.csv").set_index("ticker")
        bnp = pd.read_csv(vs.OUT / "bias_by_name_period.csv")
        m = vol.selected_method()
        for t in vs.FOCUS:
            for h in vol.HORIZONS:
                for pk, pn in vs.BIAS_PERIODS.items():
                    b = bnp[(bnp.h == h) & (bnp["sample"] == "common") & (bnp.ticker == t) & (bnp.method == m) & (bnp.period == pn)]
                    self.assertAlmostEqual(sc.loc[t, f"bias_P_h{h}_{pk}"], b.bias_ratio.iloc[0], places=12)
                    self.assertEqual(sc.loc[t, f"n_bias_h{h}_{pk}"], b.n_obs.iloc[0])
                self.assertTrue(np.isfinite(sc.loc[t, f"bias_P_h{h}_P3"]), (t, h))
                self.assertAlmostEqual(sc.loc[t, f"sigma_P_adjP3_h{h}"],
                                       sc.loc[t, f"sigma_P_pure_h{h}"] * math.sqrt(sc.loc[t, f"bias_P_h{h}_P3"]), places=12)
                self.assertEqual(bool(sc.loc[t, f"underfc_P3_h{h}"]), sc.loc[t, f"bias_P_h{h}_P3"] > vs.BIAS_FLAG)
        for h in vol.HORIZONS:
            self.assertTrue((sc[f"sigma_sens_lo_h{h}"] <= sc[f"sigma_P_pure_h{h}"] + 1e-12).all())
            self.assertTrue((sc[f"sigma_sens_hi_h{h}"] >= sc[f"sigma_P_pure_h{h}"] - 1e-12).all())
        # 行数不足时不给值
        small = sc[sc.n_bias_h21_P3 < vs.BIAS_MIN_OBS]
        self.assertTrue(small.bias_P_h21_P3.isna().all())

    def test_sigma_current_f7_smear(self):
        sc = pd.read_csv(vs.OUT / "sigma_current.csv")
        prm = pd.read_csv(vol.FIT_PARAMS, parse_dates=["fit_date"])
        fd = vol.load_forecasts().query("date == @common.ASOF").fit_date.max()
        for h in vol.HORIZONS:
            q = prm[(prm.method == "F7") & (prm.fit_date == fd) & (prm.h == h)].set_index("param").value
            ok = sc[np.isfinite(sc[f"sigma_F7_h{h}"])]
            self.assertGreater(len(ok), 0)
            np.testing.assert_allclose((ok[f"sigma_F7_h{h}"] / ok[f"sigma_F7_lognorm_h{h}"]) ** 2,
                                       q["smear"] / math.exp(0.5 * q["s2"]), rtol=1e-10)

    def test_xi_pit_real(self):
        """真实数据：xi_pool 的 m_pit 与 xi_pit 按起点 t 及以前的扩展均值重算一致。"""
        p = xi.load_pool()
        nd = vol.load_name("MU")
        pm = xi.pit_mean(nd)
        sub = p[p.ticker == "MU"].sample(500, random_state=5)
        np.testing.assert_allclose(sub.m_pit.values, pm.reindex(sub.t).values, rtol=1e-12, equal_nan=True)
        r2 = nd.r.where(~nd.excl, 0.0).fillna(0.0)
        cs = r2.cumsum()
        num = cs.reindex(sub.t_end).values - cs.reindex(sub.t).values
        exp_x = (num - sub.h_eff.values * sub.m_pit.values) / (sub.sigma_hat.values * np.sqrt(sub.h_eff.values / 252))
        np.testing.assert_allclose(sub.xi_pit.values, exp_x, rtol=1e-9, equal_nan=True)
        self.assertGreater(p.xi_pit.notna().mean(), 0.95)

    def test_cbrs_fe_rule(self):
        """CBRS 当前 F5 用类比组先验，不低于旧规则（借全池中位数）。"""
        sc = pd.read_csv(vs.OUT / "sigma_current.csv").set_index("ticker")
        r = sc.loc["CBRS"]
        if bool(r.f5_fe_borrowed):
            self.assertEqual(r.f5_fe_prior_h21, "analog")
            self.assertGreater(r.sigma_F5_h21, r.sigma_F5_fe_poolmed_h21)


if __name__ == "__main__":
    unittest.main(verbosity=2)
