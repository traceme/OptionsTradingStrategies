"""cc14-sell §2 估值判定的测试（SPEC v0.2，18 只）（unittest，可直接作为脚本运行；不联网）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_valuation.py
前半部分是不依赖输出文件的单元测试；后半部分核对 src/cc14/sell/valuation.py 已写出的结果（缺文件时跳过）。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import data as SD  # noqa: E402
from cc14.sell import valuation as V  # noqa: E402

OUT = V.OUT
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
E, N, C, NA = V.EXP, V.NEU, V.CHP, V.NA


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ================================================================== 规则（不依赖输出）
class TestRules(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(len(V.TARGETS), 18)
        self.assertEqual(set(V.TARGETS), set(SD.TICKERS18))
        self.assertEqual(len(V.PEERS), 11)
        self.assertFalse(set(V.TARGETS) & set(V.PEERS))
        self.assertEqual(len(V.POOL), 29)
        for t in ["TSM", "NVDA", "GOOGL", "CRWV"]:
            self.assertIn(t, V.TARGETS)

    def test_user_0928_covers_original_ten(self):
        self.assertEqual(set(V.USER_0928), {"INTC", "NBIS", "LITE", "CBRS", "TSM", "GOOGL", "MU", "HBM", "NVDA", "CRWV"})
        self.assertEqual({k for k, v in V.USER_0928.items() if v == "高估"}, {"INTC", "NBIS", "LITE", "CBRS"})
        self.assertEqual({k for k, v in V.USER_0928.items() if v == "低估"}, {"NVDA", "CRWV"})

    def test_composite(self):
        self.assertEqual(V.composite([E, E, E, N], "不成立")[0], "偏贵")
        self.assertEqual(V.composite([E, E, N, N], "成立")[0], "偏贵")
        self.assertEqual(V.composite([E, E, N, N], "不成立")[0], "合理")
        self.assertEqual(V.composite([E, E, NA, NA], "无")[0], "合理")
        self.assertEqual(V.composite([C, C, N, N], "成立")[0], "偏便宜")
        self.assertEqual(V.composite([C, C, E, N], "不成立")[0], "合理")      # 有“贵”就不偏便宜
        self.assertEqual(V.composite([E, NA, NA, NA], "成立")[0], "数据不足")
        self.assertEqual(V.composite([E, E, E, C], "无")[1:], (3, 1, 4))

    def test_lens_verdicts(self):
        self.assertEqual(V.verdict_v2(0.30), E)
        self.assertEqual(V.verdict_v2(0.2999), N)
        self.assertEqual(V.verdict_v2(-0.30), C)
        self.assertEqual(V.verdict_v2(float("nan")), NA)
        self.assertEqual(V.verdict_v3(0.25, 0.30)[0], E)
        self.assertEqual(V.verdict_v3(0.1501, 0.10)[0], E)      # ≥ 1.5 × 一致预期
        self.assertEqual(V.verdict_v3(0.14, 0.10)[0], N)
        self.assertEqual(V.verdict_v3(0.20, -0.05)[0], N)       # 一致预期为负时只看绝对阈值
        self.assertEqual(V.verdict_v3(float("nan"), 0.1)[0], NA)
        self.assertEqual(V.verdict_v4(101, 100), E)
        self.assertEqual(V.verdict_v4(84.9, 100), C)
        self.assertEqual(V.verdict_v4(90, 100), N)
        self.assertEqual(V.verdict_v5(1.4, 1.0), "成立")
        self.assertEqual(V.verdict_v5(1.39, 2.0), "不成立")
        self.assertEqual(V.verdict_v5(float("nan"), 2.0), NA)

    def test_v1_metric(self):
        hist = np.arange(1, 201, dtype=float)               # 中位数 100.5
        m = V.v1_metric(hist, 160.0)
        self.assertAlmostEqual(m["pct"], 80.0)
        self.assertEqual(m["verdict"], E)                   # 80 分位且高于中位数 59%
        self.assertEqual(V.v1_metric(hist, 140.0)["verdict"], N)
        self.assertEqual(V.v1_metric(np.arange(50.0), 100.0)["verdict"], NA)   # 样本不足 104 周

    def test_v1_combine(self):
        self.assertEqual(V.v1_combine([E, N]), N)
        self.assertEqual(V.v1_combine([E, NA]), E)
        self.assertEqual(V.v1_combine([E, N], either=True), E)
        self.assertEqual(V.v1_combine([NA, NA]), NA)

    @staticmethod
    def _row(**kw):
        base = {"v1_evs_verdict": NA, "v1_evs_pct": np.nan, "v1_evs_vs_median": np.nan, "v1_pe_verdict": NA, "v1_pe_pct": np.nan,
                "v1_pe_vs_median": np.nan, "v1_verdict": NA, "v2_resid": 0.0, "v2_verdict": N, "v3_g_star": 0.10, "v3_g_cons": 0.20,
                "v3_verdict": N, "v4_vs_pt": -0.10, "v4_verdict": N, "v5_px_over_sma": 1.0, "v5_ret252": 0.0, "v5_flag": "不成立"}
        base.update(kw)
        return pd.Series(base)

    def test_near_hits_v5_and_v1(self):
        # AXTI 型：V5 比值 1.423 距 1.40 不足 0.03 且涨幅远超 100%，翻转后 V5 不成立
        r = self._row(v5_px_over_sma=1.423, v5_ret252=16.0, v5_flag="成立")
        h = V.near_hits(r)
        self.assertEqual([(x["lens"], x["lens_flip"]) for x in h], [("V5", "不成立")])
        self.assertEqual(V.apply_hit([E, N, E, N], "成立", h[0]), "合理")
        # FORM 型：P/E 分位 79.3（相对中位数已满足），翻转后 P/E 贵，EV/Sales 已贵，V1 变贵
        r = self._row(v1_evs_verdict=E, v1_evs_pct=97.0, v1_evs_vs_median=2.0, v1_pe_verdict=N, v1_pe_pct=79.3,
                      v1_pe_vs_median=1.4, v1_verdict=N)
        h = V.near_hits(r)
        self.assertEqual([(x["lens"], x["condition"], x["lens_flip"]) for x in h], [("V1", "V1 P/E 分位", E)])
        self.assertEqual(V.apply_hit([N, N, E, E], "不成立", h[0]), "偏贵")
        # 分位接近 80 但相对中位数不满足：翻转无效，不列
        r = self._row(v1_pe_verdict=N, v1_pe_pct=79.3, v1_pe_vs_median=0.2, v1_verdict=N)
        self.assertEqual(V.near_hits(r), [])
        # V5 比值接近但涨幅不足：翻转无效
        self.assertEqual(V.near_hits(self._row(v5_px_over_sma=1.39, v5_ret252=0.5)), [])

    def test_near_hits_v2_v3_v4(self):
        h = V.near_hits(self._row(v2_resid=0.298))
        self.assertEqual([(x["lens"], x["lens_flip"]) for x in h], [("V2", E)])
        h = V.near_hits(self._row(v2_resid=-0.31, v2_verdict=C))
        self.assertEqual([(x["lens"], x["lens_flip"]) for x in h], [("V2", N)])
        # V3：g* 0.255 ≥ 25%，另一条件（1.5 × 0.30）不满足 → 翻转后中性
        h = V.near_hits(self._row(v3_g_star=0.255, v3_g_cons=0.30, v3_verdict=E))
        self.assertEqual([(x["lens"], x["lens_flip"]) for x in h], [("V3", N)])
        # V3：g* 0.255 但 1.5 × 0.10 也满足 → 翻转绝对阈值无效
        self.assertEqual(V.near_hits(self._row(v3_g_star=0.255, v3_g_cons=0.10, v3_verdict=E)), [])
        # V3：g*/一致预期 = 1.48，接近 1.5 → 翻转后贵
        h = V.near_hits(self._row(v3_g_star=0.148, v3_g_cons=0.10, v3_verdict=N))
        self.assertEqual([(x["condition"], x["lens_flip"]) for x in h], [("V3 g* ÷ 一致预期增速", E)])
        # V4：现价 ÷ 目标价 1.02 → 中性；0.86 → 便宜
        self.assertEqual([x["lens_flip"] for x in V.near_hits(self._row(v4_vs_pt=0.02, v4_verdict=E))], [N])
        self.assertEqual([x["lens_flip"] for x in V.near_hits(self._row(v4_vs_pt=-0.14, v4_verdict=N))], [C])

    def test_user_band(self):
        self.assertEqual(V.user_label_band(0.15), "高估")
        self.assertEqual(V.user_label_band(0.1499), "合理")
        self.assertEqual(V.user_label_band(-0.15), "低估")
        self.assertEqual(V.user_label_band(float("nan")), NA)
        self.assertTrue(V.user_implied_F("高估", 115.0).startswith("F ≤ 100.00"))
        self.assertTrue(V.user_implied_F("低估", 85.0).startswith("F ≥ 100.00"))
        self.assertEqual(V.user_implied_F("合理", 115.0), "100.00 < F < 135.29")

    def test_fair_range(self):
        self.assertEqual(V.fair_range(10.0, 20.0)[:3], (10.0, 20.0, 15.0))
        self.assertEqual(V.fair_range(float("nan"), 20.0)[3], "只有 V3")
        self.assertTrue(math.isnan(V.fair_range(float("nan"), float("nan"))[2]))


class TestDCF(unittest.TestCase):
    def test_gstar_roundtrip(self):
        for g in [-0.05, 0.08, 0.25, 0.6]:
            ev = V.dcf_ev(100.0, V.path_const(g, 10), 0.3, 0.11, 0.03)
            gs, how = V.solve_gstar(ev, 100.0, 0.3, 0.11, 0.03, 10)
            self.assertAlmostEqual(gs, g, places=7)
            self.assertEqual(how, "二分收敛")

    def test_gstar_no_solution(self):
        self.assertTrue(math.isnan(V.solve_gstar(1e3, 100.0, -0.1, 0.11, 0.03, 10)[0]))

    def test_other_fcf_margin(self):
        o = {"base_tv": 100.0, "base_wacc": 0.11, "base_g": 0.03, "base_rev_T": 40.0}
        self.assertAlmostEqual(V.other_fcf_margin(o), 100 * 0.08 / (40 * 1.03))
        self.assertTrue(math.isnan(V.other_fcf_margin({"base_tv": None})))

    def test_dcf_closed_form(self):
        # g = gT 时 EV = rev0·(1+g)·m / (W − g)（Gordon），10 年 + 终值应与之相等
        ev = V.dcf_ev(100.0, V.path_const(0.03, 10), 0.2, 0.10, 0.03)
        self.assertAlmostEqual(ev, 100 * 1.03 * 0.2 / 0.07, places=6)

    def test_path_consensus(self):
        p = V.path_consensus(0.5, 2.0, 0.4, 0.03, 1.0, 10)
        self.assertAlmostEqual(p[0], 1.5)
        self.assertAlmostEqual(p[1], 2.25)
        g_late = p[9] / p[8] - 1
        self.assertLess(g_late, 0.04)                       # 超额增速每年减半，第 10 年接近终值增长
        self.assertGreater(g_late, 0.03)


class TestOLS(unittest.TestCase):
    def test_against_lstsq_and_loo(self):
        rng = np.random.default_rng(0)
        X = rng.normal(size=(29, 2))
        y = 1 + X @ np.array([0.5, -0.3]) + rng.normal(scale=0.2, size=29)
        r = V.ols(X, y, ["a", "b"])
        b = np.linalg.lstsq(np.column_stack([np.ones(29), X]), y, rcond=None)[0]
        np.testing.assert_allclose(r["b"], b, atol=1e-10)
        i = 7
        m = np.ones(29, bool)
        m[i] = False
        bi = np.linalg.lstsq(np.column_stack([np.ones(28), X[m]]), y[m], rcond=None)[0]
        self.assertAlmostEqual(r["loo"][i], y[i] - (bi[0] + X[i] @ bi[1:]), places=10)
        self.assertAlmostEqual(r["resid"].sum(), 0.0, places=10)


class TestInputsBasis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = V.load_snapshot()

    def test_implied_price_identity(self):
        # 以本股自身 EV 反推，应得估值口径现价（TSM 为台股价折成每 ADS 美元，其余为 10-02 收盘）
        for t in V.TARGETS:
            r = self.s.loc[t]
            self.assertAlmostEqual(V.implied_price_from_ev(float(r["ev_ifc_local"]), r) / V.price_val(r), 1.0, places=6, msg=t)

    def test_tsm_local_basis(self):
        r = self.s.loc["TSM"]
        self.assertLess(V.price_val(r), float(r["price"]))
        self.assertAlmostEqual(V.price_val(r), float(r["price_local_usd_per_unit"]))
        for t in V.TARGETS:
            if t != "TSM":
                self.assertAlmostEqual(V.price_val(self.s.loc[t]), float(self.s.loc[t, "price"]), msg=t)

    def test_tsm_v1_twd(self):
        long = V.load_long()
        h = V.v1_history(long, "TSM")
        self.assertTrue((h["currency"] == "TWD").all())
        tw = V.local_close("TSM")
        d = h["date"].iloc[-1]
        self.assertAlmostEqual(h["price"].iloc[-1], float(tw.loc[d]))
        # 10-02 当周的时点一致 EV/Sales 与 snapshot 的台股口径一致（1% 内）
        cur = h[(h["date"] == V.ASOF) & h["valid"]]["ev_sales"].iloc[0]
        self.assertAlmostEqual(cur / float(self.s.loc["TSM", "ev_sales_ttm_local"]), 1.0, delta=0.01)

    def test_split_continuity(self):
        # NVDA 2024-06-10 1 拆 10：拆股前后两周的市值不应出现 10 倍跳变
        long = V.load_long()
        h = V.v1_history(long, "NVDA").set_index("date")
        a = h.loc[:pd.Timestamp("2024-06-07"), "mktcap"].iloc[-1]
        b = h.loc[pd.Timestamp("2024-06-14"):, "mktcap"].iloc[0]
        self.assertLess(abs(math.log(b / a)), math.log(1.3))
        self.assertIn(10.0, set(h["split_factor"].dropna()))


# ================================================================== 输出核对
@unittest.skipUnless((OUT / "composite.csv").exists(), "valuation.py 尚未运行")
class TestOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.C = pd.read_csv(OUT / "composite.csv")
        cls.L = pd.read_csv(OUT / "lenses.csv")
        cls.D = pd.read_csv(OUT / "reverse_dcf.csv")
        cls.R = pd.read_csv(OUT / "peer_regression.csv")
        cls.G = pd.read_csv(OUT / "reverse_dcf_sensitivity.csv")
        cls.M = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        cls.doc = (OUT / "VALUATION.md").read_text(encoding="utf-8")

    def test_all_18(self):
        for df in (self.C, self.L, self.D):
            self.assertEqual(list(df["ticker"]), V.TARGETS)
        self.assertEqual(len(self.R), 29)
        self.assertEqual(set(self.R["ticker"]), set(V.POOL))
        self.assertEqual(set(self.G["ticker"]), set(V.TARGETS))
        n_g = len(V.P["v3_grid_wacc_pp"]) * len(V.P["v3_grid_gT"]) * len(V.P["v3_grid_margin_mult"])
        self.assertTrue((self.G[self.G["kind"] == "g_star"].groupby("ticker").size() == n_g).all())

    def test_composite_recomputes(self):
        Li = self.L.set_index("ticker").fillna({"v5_flag": NA})
        for r in self.C.fillna({"V1": NA, "V2": NA, "V3": NA, "V4": NA, "V5": NA}).itertuples():
            l = Li.loc[r.ticker]
            lens = [str(l["v1_verdict"]), str(l["v2_verdict"]), str(l["v3_verdict"]), str(l["v4_verdict"])]
            self.assertEqual([r.V1, r.V2, r.V3, r.V4], lens, r.ticker)
            self.assertEqual(V.composite(lens, str(l["v5_flag"]))[0], r.verdict, r.ticker)

    def test_lens_thresholds_from_values(self):
        for r in self.L.itertuples():
            self.assertEqual(V.verdict_v2(r.v2_resid), r.v2_verdict, r.ticker)
            self.assertEqual(V.verdict_v4(r.price, r.v4_pt_mean), r.v4_verdict, r.ticker)
        for r in self.D.itertuples():
            self.assertEqual(V.verdict_v3(r.g_star, r.g_cons, str(r.g_star_solver))[0], r.verdict, r.ticker)
            self.assertAlmostEqual(r.wacc, max(V.P["v3_wacc_floor"], r.r_10y + r.beta_used * V.P["v3_erp"]), places=12)
            self.assertLessEqual(r.fcf_margin_ss, r.fcf_margin_peer_pctl + 1e-12)

    def test_fair_range_and_over(self):
        for r in self.C.itertuples():
            self.assertLessEqual(r.fair_low_val, r.fair_high_val)
            self.assertAlmostEqual(r.fair_mid_val, (r.fair_low_val + r.fair_high_val) / 2)
            self.assertAlmostEqual(r.over_mid, r.price_val / r.fair_mid_val - 1, places=10)
            self.assertAlmostEqual(r.over_mid, r.price / r.fair_mid - 1, places=10)    # 报价口径同一比值
            self.assertAlmostEqual(min(r.price_v2, r.price_v3_cons), r.fair_low_val)
            if r.ticker != "TSM":
                self.assertAlmostEqual(r.fair_high, r.fair_high_val)

    def test_user_and_other_session(self):
        Ci = self.C.set_index("ticker")
        for t, u in V.USER_0928.items():
            self.assertEqual(Ci.loc[t, "user_0928"], u)
            self.assertEqual(Ci.loc[t, "band_label_mid"], V.user_label_band(Ci.loc[t, "over_mid"]))
        self.assertEqual(int((self.C["user_0928"].fillna(NA) != NA).sum()), 10)
        for t in ["NBIS", "NVDA"]:
            self.assertNotEqual(str(Ci.loc[t, "other_session_label"]), NA)
            self.assertTrue(np.isfinite(Ci.loc[t, "other_session_mid"]))

    def test_v3_price_cons_reproduces(self):
        s = V.load_snapshot()
        for d in self.D.itertuples():
            d = pd.Series(d._asdict())
            if np.isfinite(d["price_at_cons"]):
                self.assertAlmostEqual(V.v3_price_cons(s.loc[d["ticker"]], d) / d["price_at_cons"], 1.0, places=9, msg=d["ticker"])

    def test_near_threshold_recomputes(self):
        NR = pd.read_csv(OUT / "near_threshold.csv").fillna({"under_variant": ""})
        Li = self.L.set_index("ticker")
        Ci = self.C.set_index("ticker")
        for t in V.TARGETS:
            l = Li.loc[t].copy()
            l["v5_flag"] = NA if pd.isna(l["v5_flag"]) else l["v5_flag"]
            hits = V.near_hits(l)
            got = NR[(NR["ticker"] == t) & (NR["under_variant"] == "")]
            self.assertEqual([h["condition"] for h in hits], list(got["condition"]), t)
            lens = [str(Ci.loc[t, k]) for k in ("V1", "V2", "V3", "V4")]
            for h, row in zip(hits, got.itertuples()):
                self.assertEqual(V.apply_hit(lens, str(l["v5_flag"]), h), row.composite_flip, t)
                self.assertEqual(row.composite_now, Ci.loc[t, "verdict"])
            flips = any(V.apply_hit(lens, str(l["v5_flag"]), h) != Ci.loc[t, "verdict"] for h in hits)
            self.assertEqual(bool(Ci.loc[t, "near_flip_changes_verdict"]), flips, t)
            vchg = [c for c, _ in V.VARIANTS if Ci.loc[t, c] != Ci.loc[t, "verdict"]]
            self.assertEqual(bool(Ci.loc[t, "borderline"]), bool(flips or vchg), t)

    def test_v3_nonpos_variant(self):
        Di = self.D.set_index("ticker")
        for r in self.C.itertuples():
            pk = Di.loc[r.ticker, "fcf_margin_own_peak"]
            nonpos = not (np.isfinite(pk) and pk > 0)
            self.assertEqual(bool(r.v3_own_peak_nonpos), nonpos, r.ticker)
            lens = [str(r.V1), str(r.V2), NA if nonpos else str(r.V3), str(r.V4)]
            self.assertEqual(V.composite(lens, str(r.V5) if isinstance(r.V5, str) else NA)[0], r.verdict_v3_nonpos_na, r.ticker)

    def test_attribution_and_tornado(self):
        A = pd.read_csv(OUT / "v3_vs_other_session.csv")
        T = pd.read_csv(OUT / "reverse_dcf_tornado.csv")
        Di = self.D.set_index("ticker")
        for t, g in A.groupby("ticker"):
            b = g[g["counterfactual"] == "基准"].iloc[0]
            self.assertAlmostEqual(b["price_at_cons"], Di.loc[t, "price_at_cons"], places=6)
            self.assertEqual(int(g["largest_mover"].sum()), 1)
            for r in g[g["counterfactual"] != "基准"].dropna(subset=["price_at_cons"]).itertuples():
                closer = abs(r.price_at_cons - r.other_dcf_pw) < abs(r.base - r.other_dcf_pw)
                self.assertEqual(r.toward_other, "更近" if closer else "更远", (t, r.counterfactual))
        self.assertEqual(set(T["ticker"]), set(V.TARGETS))
        self.assertTrue((T.groupby(["ticker", "target"])["largest"].sum() == 1).all())
        for (t, tgt), g in T.groupby(["ticker", "target"]):
            self.assertAlmostEqual(g.loc[g["largest"], "range"].iloc[0], g["range"].max())

    def test_doc_covers_all(self):
        self.assertNotIn("WACC 是 V3 最主要的假设", self.doc)
        self.assertIn("临界（near_threshold.csv）", self.doc)
        self.assertIn("边界名单", self.doc)
        for t in V.TARGETS:
            self.assertIn(f"**{t}**　", self.doc, t)
            self.assertIn(f"| {t} |", self.doc, t)
        self.assertIn("偏贵：", self.doc)
        for t in ["NBIS", "NVDA"]:
            self.assertIn(f"**{t}**\n", self.doc)
        self.assertNotIn("十四只中", self.doc)

    def test_manifest_and_privacy(self):
        for k, h in self.M["outputs"].items():
            self.assertEqual(sha(ROOT / k), h, k)
        for k, h in self.M["code"].items():
            self.assertEqual(len(h), 64)
        self.assertEqual(self.M["targets"], V.TARGETS)
        for p in OUT.glob("*.*"):
            if p.suffix in (".csv", ".md", ".json"):
                self.assertIsNone(EMAIL_RE.search(p.read_text(encoding="utf-8")), p.name)


if __name__ == "__main__":
    unittest.main(verbosity=1)
