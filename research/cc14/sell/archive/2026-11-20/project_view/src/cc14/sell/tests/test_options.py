"""cc14-sell §3.1 期权曲面的测试（SPEC v0.2，18 只）（unittest，可直接作为脚本运行；不联网）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_options.py
前半部分是不依赖输出文件的单元测试；后半部分核对 src/cc14/sell/options.py 已写出的结果（缺文件时跳过）。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
from scipy.special import ndtr

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core  # noqa: E402
from cc14.sell import data as SD  # noqa: E402
from cc14.sell import options as OP  # noqa: E402

OUT = OP.OUT
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
REQUIRED = ["bid", "ask", "mid", "spread_pct", "oi", "volume", "is_monthly", "iv_K", "delta", "p_assign_rn",
            "p_assign_real", "iv_over_sigmaP", "skew_vs_atm", "ann_prem_bid", "ann_prem_mid", "eff_sell_bid",
            "eff_sell_mid", "eff_bid_vs_S", "eff_bid_vs_fair_hi", "cross_earnings", "sigma_E_implied",
            "cap_ratio_20", "cap_ratio_30", "tick_class", "fair_A", "rich_vp_mid", "p_floor_A",
            "fair_hi", "eff_mid_vs_fair_hi", "p_floor_spec", "p_floor_spec_tick", "mid_minus_floor_spec", "floor_cR1_term"]


class TestHelpers(unittest.TestCase):
    def test_third_friday(self):
        self.assertEqual(OP.third_friday(2026, 10), pd.Timestamp("2026-10-16"))
        self.assertEqual(OP.third_friday(2026, 11), pd.Timestamp("2026-11-20"))
        self.assertEqual(OP.third_friday(2027, 1), pd.Timestamp("2027-01-15"))

    def test_is_monthly(self):
        s = SD.sessions()
        self.assertTrue(OP.is_monthly("2026-10-16", s))
        self.assertFalse(OP.is_monthly("2026-10-09", s))
        self.assertFalse(OP.is_monthly("2026-10-23", s))
        # 2025-04-18 耶稣受难日休市：当月标准到期为 04-17（星期四）
        if pd.Timestamp("2025-04-18") not in s:
            self.assertTrue(OP.is_monthly("2025-04-17", s))
            self.assertFalse(OP.is_monthly("2025-04-18", s))

    def test_vega_matches_finite_difference(self):
        F, K, T, r, sg = 100.0, 110.0, 0.2, 0.04, 0.6
        h = 1e-5
        fd = (core.black_price(F, K, T, r, sg + h) - core.black_price(F, K, T, r, sg - h)) / (2 * h) / 100
        self.assertAlmostEqual(float(OP.black_vega_pt(F, K, T, r, sg)), float(fd), places=7)

    def test_d2_is_risk_neutral_probability(self):
        F, K, T, sg = 100.0, 120.0, 0.3, 0.5
        d1, d2 = OP.black_d12(F, K, T, sg)
        self.assertAlmostEqual(float(d1 - d2), sg * math.sqrt(T), places=12)
        z = np.random.default_rng(0).standard_normal(400_000)
        ST = F * np.exp(-0.5 * sg * sg * T + sg * math.sqrt(T) * z)
        self.assertAlmostEqual(float((ST > K).mean()), float(ndtr(d2)), delta=0.003)

    def test_interp_at(self):
        x, y = np.array([0.3, 0.1, 0.2]), np.array([3.0, 1.0, 2.0])
        self.assertAlmostEqual(OP.interp_at(x, y, 0.15), 1.5)
        self.assertTrue(math.isnan(OP.interp_at(x, y, 0.05)))
        self.assertTrue(math.isnan(OP.interp_at(np.array([0.1]), np.array([1.0]), 0.1)))

    def test_fair_value_equals_black_without_jumps(self):
        """模型 A、无跳空、无股息、日历口径 v = T、μ = r：公允价 = Black(F = S·e^{rT})，相对公允 = 0。"""
        S, K, T, r, sg = 100.0, np.array([100.0, 110.0, 130.0]), 45 / 365, 0.04, 0.55
        pr = core.Pricer(S, K, T, r, sg, core.var_factor(T=T, time_basis="calendar"))
        fair = pr.moments(r)["C"] * math.exp(-r * T)
        bl = core.black_price(S * math.exp(r * T), K, T, r, sg)
        np.testing.assert_allclose(fair, bl, rtol=1e-9, atol=1e-10)
        iv = core.black_implied_vol(fair, S * math.exp(r * T), K, T, r)
        np.testing.assert_allclose(iv, sg, atol=1e-8)

    def test_fair_range_loader(self):
        self.assertIsNone(OP.load_fair_range(None))
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.csv"
            pd.DataFrame({"ticker": ["INTC"], "fair_low": [80.0], "fair_high": [100.0]}).to_csv(f, index=False)
            fr = OP.load_fair_range(f)
            self.assertEqual(float(fr.loc["INTC", "fair_hi"]), 100.0)
            pd.DataFrame({"ticker": ["INTC"], "x": [1]}).to_csv(f, index=False)
            with self.assertRaises(ValueError):
                OP.load_fair_range(f)

    def test_resolve_fair_range(self):
        self.assertIsNone(OP.resolve_fair_range("none"))
        self.assertIsNone(OP.resolve_fair_range(None))
        exp = OP.FAIR_RANGE_DEFAULT if OP.FAIR_RANGE_DEFAULT.exists() else None
        self.assertEqual(OP.resolve_fair_range("auto"), exp)
        self.assertEqual(OP.resolve_fair_range("research/x.csv"), ROOT / "research" / "x.csv")

    def test_cap_ratio_no_shares(self):
        """无持仓（n = 0）时容量不适用：比值为 NaN，任何 OI 下都不会被判为满足。"""
        oi = np.array([0.0, 1.0, 10.0, 1e6])
        r = OP.cap_ratio(0, oi)
        self.assertTrue(np.isnan(r).all())
        self.assertFalse((r <= OP.CAP_MAX_FRAC).any())
        r = OP.cap_ratio(8, oi)
        self.assertTrue(np.isinf(r[0]))
        np.testing.assert_allclose(r[1:], 8 / oi[1:])

    def test_universe_is_18(self):
        self.assertEqual(len(OP.TICKERS), 18)
        self.assertEqual(set(OP.TICKERS), set(common.TICKERS14) | {"TSM", "NVDA", "GOOGL", "CRWV"})

    def test_tick_classes_cover_18(self):
        tc, src = OP.tick_classes()
        self.assertEqual(list(tc.index), OP.TICKERS)
        self.assertTrue(tc.isin(["penny", "nonpenny"]).all())
        facts = pd.read_csv(OP.FACTS / "tick_classes.csv").set_index("ticker")
        for t in common.TICKERS14:   # 十四只与 cc14 facts 一致
            self.assertEqual(tc[t] == "penny", str(facts.loc[t, "in_penny_program"]).lower() == "true", t)
        roots = set(pd.read_csv(OP.penny_list_path())["OSI Root"].astype(str).str.strip())
        for t in SD.ADDED4:          # ADDED4 按同一份 Cboe 清单判定
            self.assertEqual(tc[t] == "penny", t in roots, t)
            self.assertIn("cone_options_rpt_penny_tick_type", src[t])
        # 同一份清单对十四只的判定须与 facts 表一致（规则复现）
        for t in common.TICKERS14:
            self.assertEqual(t in roots, tc[t] == "penny", t)


class TestVolatilityVintages(unittest.TestCase):
    """直接重算波动率，不写输出、不建整张期权曲面；修订后的回算不能冒充原版本复现。"""
    @classmethod
    def setUpClass(cls):
        cls.original_cc = common.CC
        with SD.use_refresh():
            vf, cls.diag = OP.vol_forecasts()
        cls.vf = vf.set_index("ticker")
        cls.published = pd.read_csv(OP.SIGMA_PREV).set_index("ticker")

    def test_prior_vintage_reproduces_published(self):
        names = self.published.index.intersection(OP.TICKERS)
        for h in (21, 42):
            actual = self.vf.loc[names, f"sigma_P_{OP.P}_recomputed_h{h}"]
            expected = self.published.loc[names, f"sigma_P_h{h}"]
            self.assertTrue(np.isfinite(actual).all())
            self.assertLess(float((actual - expected).abs().max()), 1e-6)
            np.testing.assert_allclose(self.vf.loc[names, f"repro_diff_{OP.P}_h{h}"],
                                       actual - expected, rtol=0, atol=1e-15)
        self.assertEqual(common.CC, self.original_cc)
        self.assertEqual(self.diag["prior_vintage_reproduction"]["asof"], str(SD.PREV_ASOF.date()))
        self.assertEqual(self.diag["current_vintage_backcast"]["input_dir"], OP.rel(SD.REFRESH))

    def test_current_revision_changes_backcast_not_reproduction(self):
        load_inputs = OP.vol.load_inputs
        def revised_inputs(*args, **kwargs):
            panel, iv, evd = load_inputs(*args, **kwargs)
            panel["TEM"] = panel["TEM"].copy()
            eligible = panel["TEM"].loc[:SD.PREV_ASOF]
            day = eligible.index[~eligible.excl][-1]
            panel["TEM"].loc[day, "ogk"] *= 1.5
            return panel, iv, evd
        with SD.use_refresh(), mock.patch.object(OP.vol, "load_inputs", side_effect=revised_inputs):
            revised, _ = OP.vol_forecasts()
            self.assertEqual(common.CC, SD.REFRESH)
        revised = revised.set_index("ticker")
        for h in (21, 42):
            np.testing.assert_allclose(revised[f"sigma_P_{OP.P}_recomputed_h{h}"],
                                       self.vf[f"sigma_P_{OP.P}_recomputed_h{h}"], rtol=0, atol=1e-15)
            col = f"sigma_P_{OP.P}_current_vintage_backcast_h{h}"
            self.assertGreater(abs(revised.loc["TEM", col] - self.vf.loc["TEM", col]), 1e-6)
            np.testing.assert_allclose(revised[f"backcast_diff_{OP.P}_h{h}"],
                                       revised[col] - revised[f"sigma_P_{OP.P}_published_h{h}"],
                                       rtol=0, atol=1e-15)

    def test_prior_input_hash_drift_is_rejected(self):
        digest = OP.sha256
        prior_prices = OP.prior_vol_input_files()[1]
        with mock.patch.object(OP, "sha256", side_effect=lambda p: "changed" if p == prior_prices else digest(p)):
            with self.assertRaisesRegex(ValueError, "上一期 F5 输入与发布清单不符"):
                OP.prior_vol_forecasts()

    def test_prior_published_hash_drift_is_rejected(self):
        digest = OP.sha256
        with mock.patch.object(OP, "sha256", side_effect=lambda p: "changed" if p == OP.SIGMA_PREV else digest(p)):
            with self.assertRaisesRegex(ValueError, "上一期波动率发布表与发布清单不符"):
                OP.prior_vol_forecasts()

    def test_nested_context_restored_on_failure(self):
        with SD.use_refresh():
            with mock.patch.object(OP.vol, "load_name", side_effect=RuntimeError("load failed")):
                with self.assertRaisesRegex(RuntimeError, "load failed"):
                    OP.prior_vol_forecasts()
            self.assertEqual(common.CC, SD.REFRESH)
            self.assertEqual(common.ASOF, SD.ASOF)
        self.assertEqual(common.CC, self.original_cc)


def _need(path: Path):
    if not path.exists():
        raise unittest.SkipTest(f"缺少 {path}，先运行 src/cc14/sell/options.py")


class TestOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _need(OUT / "run_manifest.json")
        cls.surf = {t: pd.read_csv(OUT / f"surface_{t}.csv", parse_dates=["expiry"]) for t in OP.TICKERS}
        cls.vf = pd.read_csv(OUT / "vol_forecast.csv").set_index("ticker")
        cls.ei = pd.read_csv(OUT / "earnings_implied.csv").set_index("ticker")
        cls.ts = pd.read_csv(OUT / "term_skew.csv")
        cls.md = (OUT / "OPTIONS.md").read_text(encoding="utf-8")
        cls.man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))

    def test_universe_and_filters(self):
        for t, s in self.surf.items():
            S = SD.close_raw(t, SD.ASOF)
            self.assertTrue((s.strike >= S - 1e-9).all(), t)
            self.assertTrue(s.dte.between(OP.DTE_LO, OP.DTE_HI).all(), t)
            self.assertTrue(np.allclose(s.S, S), t)
            c = SD.load_chain(t)
            c = c[c.option_type.astype(str).str.upper().str.startswith("C")].copy()
            c["dte"] = (c.expiry - SD.ASOF).dt.days
            c = c[c.dte.between(OP.DTE_LO, OP.DTE_HI) & (c.strike >= S - 1e-9)].drop_duplicates(["expiry", "strike"])
            self.assertEqual(len(s), len(c), f"{t}：链上符合条件的 call 应全部列出")
            self.assertFalse(s.duplicated(["expiry", "strike"]).any(), t)

    def test_required_columns(self):
        for t, s in self.surf.items():
            miss = [c for c in REQUIRED if c not in s.columns]
            self.assertEqual(miss, [], t)

    def test_probabilities_and_monotonicity(self):
        for t, s in self.surf.items():
            for c in ("p_assign_rn", "p_assign_real", "p_assign_real_mu_r", "delta"):
                v = s[c].dropna()
                self.assertTrue(((v >= 0) & (v <= 1)).all(), (t, c))
            for e, g in s.groupby("expiry"):
                g = g.sort_values("strike")
                self.assertTrue((np.diff(g.p_assign_real.values) <= 1e-12).all(), (t, e))
                self.assertTrue((np.diff(g.fair_A.values) <= 1e-10).all(), (t, e))

    def test_formulas(self):
        for t, s in self.surf.items():
            np.testing.assert_allclose(s.ann_prem_bid, s.bid / s.S * 365 / s.dte, rtol=1e-12)
            np.testing.assert_allclose(s.eff_sell_bid, s.strike + s.bid, rtol=1e-12)
            ok = (s.oi > 0) & (s.n30 > 0)
            np.testing.assert_allclose(s.cap_ratio_30[ok], s.n30[ok] / s.oi[ok], rtol=1e-12)
            v = s[np.isfinite(s.iv_K)]
            np.testing.assert_allclose(v.iv_over_sigmaP, v.iv_K / v.sigma_P, rtol=1e-12)
            np.testing.assert_allclose(v.rich_vp_mid, (v.mid - v.fair_A) / v.vega_pt, rtol=1e-9)
            self.assertTrue((s.p_floor_A >= s.fair_A - 1e-12).all(), t)
            self.assertTrue((s.p_floor_A_tick >= s.p_floor_A - 1e-9).all(), t)
            np.testing.assert_allclose(s.mid_minus_floor_spec, s.mid - s.p_floor_spec, rtol=1e-12, atol=1e-12)

    def test_floor_spec(self):
        """§3.2 底价 = 公允价 + 费用（f 记在到期，折现）；不含 c_R1；cc14 p_min 只多出 c_R1·P(被行权 | r)·e^{−rT}。"""
        r = self.man["params"]["r"]
        for t, s in self.surf.items():
            T = np.array([core.year_frac(SD.ASOF, e) for e in s.expiry])
            disc = np.exp(-r * T)
            np.testing.assert_allclose(s.p_floor_spec, s.fair_A + core.FEE * disc, rtol=1e-10, atol=1e-12, err_msg=t)
            cr1 = core.CR1_FIXED + core.CR1_HALF_SPREAD * s.S
            np.testing.assert_allclose(s.floor_cR1_term, cr1 * s.p_assign_real_mu_r * disc, rtol=1e-8, atol=1e-12, err_msg=t)
            np.testing.assert_allclose(s.p_floor_A, s.p_floor_spec + s.floor_cR1_term, rtol=1e-10, atol=1e-12, err_msg=t)
            self.assertTrue((s.p_floor_spec_tick >= s.p_floor_spec - 1e-9).all(), t)
            self.assertTrue((s.p_floor_spec_tick <= s.p_floor_A_tick + 1e-9).all(), t)
            # 取整结果在合法价位上，且不多于一个价位
            tick = core.tick_size(s.p_floor_spec_tick.values, s.tick_class.iloc[0])
            self.assertTrue(np.allclose(np.round(s.p_floor_spec_tick / tick) * tick, s.p_floor_spec_tick, atol=1e-9), t)
            self.assertTrue(((s.p_floor_spec_tick - s.p_floor_spec) < tick + 1e-9).all(), t)

    def test_fair_range_current(self):
        """输出不得落后于估值阶段：manifest 记录的 composite.csv sha256 须等于现有文件；composite 覆盖的名字 fair_hi 必须有值且相等。"""
        f = OP.FAIR_RANGE_DEFAULT
        if not f.exists():
            self.assertIsNone(self.man["params"]["fair_range"])
            return
        key = OP.rel(f)
        self.assertEqual(self.man["params"]["fair_range"], key, "options 输出没有读入估值阶段的 composite.csv，须重跑")
        self.assertEqual(self.man["inputs"].get(key), hashlib.sha256(f.read_bytes()).hexdigest(),
                         "composite.csv 在 options 运行后已改动，须重跑 options.py")
        comp = pd.read_csv(f).set_index("ticker")
        for t, s in self.surf.items():
            fh = float(comp.loc[t, "fair_high"]) if t in comp.index else float("nan")
            if np.isfinite(fh):
                self.assertTrue(np.allclose(s.fair_hi, fh), t)
                np.testing.assert_allclose(s.eff_bid_vs_fair_hi, s.eff_sell_bid / fh - 1, rtol=1e-12, err_msg=t)
            else:
                self.assertTrue(s.fair_hi.isna().all(), t)
            # σ_K 只从两侧有报价的合约反解
            self.assertTrue(s.loc[s.bid <= 0, "iv_K"].isna().all(), t)

    def test_sigma_h_rule(self):
        for t, s in self.surf.items():
            h21 = s.sigma_P_h == 21
            self.assertTrue(np.allclose(s.loc[h21, "sigma_P"], self.vf.loc[t, "sigma_P_h21"]), t)
            self.assertTrue(np.allclose(s.loc[~h21, "sigma_P"], self.vf.loc[t, "sigma_P_h42"]), t)
            self.assertTrue(set(s.sigma_P_h) <= {21, 42}, t)
            n_eff = s.N_sessions - s.n_ex
            self.assertTrue(((n_eff <= 32) == h21).all(), t)   # nearest_h 网格间距 5：N − n_ex ≤ 32 → h ≤ 30

    def test_vol_reproduces_prev(self):
        """上一期 σ_P 必须用上一期输入及重估日严格复现；本期版本回算另列，不放宽复现容差。
        09-25 为 cc14 冻结的十四只；周度刷新为上一期存档的十八只。"""
        P = SD.dk(SD.PREV_ASOF)
        self.assertEqual(P, OP.P)
        pub = self.vf[f"sigma_P_{P}_published_h21"]
        has = pub.index[np.isfinite(pub)]
        if OP.WEEKLY:
            self.assertEqual(set(has), set(OP.TICKERS))                       # 上一期发布了十八只
        else:
            self.assertEqual(set(has), set(common.TICKERS14))
            self.assertTrue(self.vf.loc[SD.ADDED4, f"sigma_P_{P}_published_h21"].isna().all())
        d = self.vf.loc[has, [f"repro_diff_{P}_h21", f"repro_diff_{P}_h42"]].abs().values
        self.assertTrue(np.isfinite(d).all())
        self.assertLess(float(np.max(d)), 1e-6)
        archived = pd.read_csv(OP.SIGMA_PREV).set_index("ticker")
        for h in (21, 42):
            published = self.vf.loc[has, f"sigma_P_{P}_published_h{h}"]
            recomputed = self.vf.loc[has, f"sigma_P_{P}_recomputed_h{h}"]
            np.testing.assert_allclose(published, archived.loc[has, f"sigma_P_h{h}"], rtol=0, atol=1e-15)
            np.testing.assert_allclose(self.vf.loc[has, f"repro_diff_{P}_h{h}"],
                                       recomputed - published, rtol=0, atol=1e-15)
            # 回算必须保留，不得用重置 repro_diff 或复制发布值来掩盖输入版本差异。
            backcast = self.vf.loc[has, f"sigma_P_{P}_current_vintage_backcast_h{h}"]
            self.assertTrue(np.isfinite(backcast).all())
            np.testing.assert_allclose(self.vf.loc[has, f"backcast_diff_{P}_h{h}"],
                                       backcast - published, rtol=0, atol=1e-15)
        prior_diag = self.man["diagnostics"]["prior_vintage_reproduction"]
        self.assertEqual(prior_diag["asof"], str(SD.PREV_ASOF.date()))
        for f in OP.prior_vol_input_files():
            self.assertEqual(self.man["inputs"][OP.rel(f)], OP.sha256(f))
        self.assertIn("本期版本回算（current-vintage backcast）", self.md)
        for t in OP.TICKERS:   # 有发布值时变化按发布值计；无发布值时按重算的上一期值计
            v = self.vf.loc[t]
            base = v[f"sigma_P_{P}_published_h21"] if t in has else v[f"sigma_P_{P}_recomputed_h21"]
            self.assertAlmostEqual(v.d_sigma_P_h21_pts, 100 * (v.sigma_P_h21 - base), places=9)
        self.assertEqual(set(self.vf.index), set(OP.TICKERS))
        self.assertTrue(np.isfinite(self.vf[["sigma_P_h21", "sigma_P_h42", "sigma_F1_h21", "sigma_F4_ewma_h21"]].values).all())
        self.assertTrue((pd.to_datetime(self.vf.fit_date_h21) == OP.FIT_DATES[1]).all())
        self.assertTrue((pd.to_datetime(self.vf["asof"]) == SD.ASOF).all())

    def test_earnings(self):
        self.assertEqual(set(self.ei.index), set(OP.TICKERS))
        self.assertTrue((pd.to_datetime(self.ei.last_event_d.dropna()) <= SD.ASOF).all())   # 已发生的财报都在 ASOF 之前（含）
        if SD.ASOF == pd.Timestamp("2026-10-02"):
            self.assertEqual(str(self.ei.loc["MU", "last_event_d"]), "2026-09-30")   # 10-02 期：MU 09-30 的财报已计入历史
        self.assertTrue((pd.to_datetime(self.ei.next_announce) > SD.ASOF).all())
        v = self.ei.sigma_E_implied.dropna()
        self.assertTrue((v >= 0).all())

    def test_cross_flag_consistent_with_event_date(self):
        for t, s in self.surf.items():
            d1 = pd.Timestamp(self.ei.loc[t, "next_d1"])
            exp_cross = s.expiry >= d1
            self.assertTrue((s.cross_earnings == exp_cross).all(), t)

    def test_term_skew(self):
        missing = set()
        for t in OP.TICKERS:
            chain = pd.read_parquet(SD.CHAIN_DIR / f'{t}.parquet')
            if 'quote_asof' in chain:
                missing.add(t)
                self.assertTrue(chain[['bid', 'ask', 'implied_volatility']].isna().all().all())
                self.assertFalse(self.surf[t].quote_valid.any())
        self.assertEqual(set(self.ts.ticker), set(OP.TICKERS) - missing)
        self.assertTrue(self.ts.dte.between(OP.DTE_LO, OP.DTE_HI).all())
        self.assertTrue((self.ts.atm_iv > 0).all())

    def test_markdown(self):
        self.assertIsNone(EMAIL_RE.search(self.md))
        for t in OP.TICKERS:
            self.assertIn(f"### {t}", self.md)
            self.assertIn(f"| {t} |", self.md)   # 总表一行
        self.assertNotIn("——", self.md)
        for w in ("便宜", "划算", "值得"):
            self.assertNotIn(w, self.md)
        self.assertIn("不下单", self.md)

    def test_manifest_hashes(self):
        for p, h in self.man["outputs"].items():
            self.assertEqual(hashlib.sha256((ROOT / p).read_bytes()).hexdigest(), h, p)
        for p, h in self.man["code"].items():
            self.assertEqual(hashlib.sha256((ROOT / p).read_bytes()).hexdigest(), h, p)
        self.assertEqual(self.man["params"]["dte_range"], [OP.DTE_LO, OP.DTE_HI])
        self.assertEqual(self.man["tickers"], OP.TICKERS)
        for t in OP.TICKERS:
            self.assertIn(f"research/cc14/sell/options/surface_{t}.csv", self.man["outputs"])
            self.assertIn(f"data/cc14/chains/{SD.ASOF.date()}/{t}.parquet", self.man["inputs"])

    def test_capacity_uses_refresh_positions(self):
        pos = pd.read_csv(SD.REFRESH / "positions.csv").set_index("ticker")
        for t, s in self.surf.items():
            self.assertTrue((s.n20 == pos.loc[t, "contracts_20pct"]).all(), t)
            self.assertTrue((s.n30 == pos.loc[t, "contracts_30pct"]).all(), t)
            self.assertTrue((s.shares_13f == pos.loc[t, "shares_13f"]).all(), t)

    def test_no_shares_never_cap_ok(self):
        """只卖由现有股票覆盖的 call：13F 持股为 0 的名字 coverable = False，cap_ok 从不为 True，cap_ratio 为空。"""
        pos = pd.read_csv(SD.REFRESH / "positions.csv").set_index("ticker")
        nocov = [t for t in OP.TICKERS if int(pos.loc[t, "shares_13f"]) == 0 or int(pos.loc[t, "contracts_30pct"]) == 0]
        for t, s in self.surf.items():
            cov = t not in nocov
            self.assertTrue((s.coverable == cov).all(), t)
            if not cov:
                self.assertFalse(s.cap_ok_20.any(), t)
                self.assertFalse(s.cap_ok_30.any(), t)
                self.assertTrue(s.cap_ratio_20.isna().all() and s.cap_ratio_30.isna().all(), t)
                sec = self.md.split(f"### {t}\n", 1)[1].split("\n### ", 1)[0]
                self.assertIn("不能卖备兑 call", sec, t)
                self.assertNotIn("同时满足窄价差、30% 容量、0.05–0.40Δ 的合约", sec, t)
            else:
                self.assertTrue((s.cap_ok_30 == (s.cap_ratio_30 <= OP.CAP_MAX_FRAC)).all(), t)


if __name__ == "__main__":
    unittest.main(verbosity=2)
