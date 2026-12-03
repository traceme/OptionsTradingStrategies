"""user_band.py 的核对：判定与 ±10% 一致；复核两只取复核主口径；其余 16 只按家族中位数独立重算；TSM 按估值口径（不含 ADR 溢价）。"""
import math
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
S = ROOT / "research" / "cc14" / "sell"
FAM = {"F1_v2": "peer", "F6_grp_evs": "peer", "F7_grp_pe": "peer", "F8_ebitda_reg": "peer", "F4_pt_mean": "analyst",
       "F5_pt_median": "analyst", "F2_v3_clip": "dcf", "F3_v3_yf": "dcf", "F9_hist_evs": "hist", "F10_hist_pe": "hist"}


class TestUserBand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cc14.sell import user_band as U
        cls.U = U
        cls.D = U.build().set_index("ticker")
        cls.saved = pd.read_csv(S / "user_band" / "user_band.csv").set_index("ticker")

    def test_saved_matches_build(self):
        pd.testing.assert_frame_equal(self.D.replace('', np.nan).sort_index(), self.saved.sort_index(), check_dtype=False, check_exact=False, rtol=1e-12)

    def test_band_rule(self):
        for t, r in self.D.iterrows():
            want = "偏贵" if r.over >= 0.10 else ("偏便宜" if r.over <= -0.10 else "合理")
            self.assertEqual(r.verdict, want, t)
            self.assertAlmostEqual(r.over, r.price_val / r.fair_mid - 1, places=12)

    def test_recheck_names(self):
        rc = pd.read_csv(S / "recheck" / "recheck.csv").set_index("ticker")
        for t in rc.index:
            self.assertAlmostEqual(self.D.loc[t, "fair_mid"], rc.loc[t, "fair_mid"], places=9)
            mid = rc.loc[t, "fair_mid"]
            if self.D.loc[t, "verdict"] != "偏贵":
                self.assertTrue(pd.isna(self.D.loc[t, "band_stop_px"]))
                continue
            stop = self.D.loc[t, "band_stop_px"]
            self.assertLess(stop / mid - 1, 0.10)
            self.assertGreaterEqual((stop + 0.01) / mid - 1, 0.10 - 1e-12)

    def test_band_stop_all_overvalued(self):
        for t, r in self.D.iterrows():
            if r.verdict == "偏贵":
                self.assertLess(r.band_stop_px / r.fair_mid - 1, 0.10, t)
                self.assertGreaterEqual((r.band_stop_px + 0.01) / r.fair_mid - 1, 0.10 - 1e-12, t)
            else:
                self.assertTrue(np.isnan(r.band_stop_px), t)

    def test_family_median_independent(self):
        fv = pd.read_csv(S / "recheck" / "method" / "fair_values.csv")
        fv = fv[fv.in_pool.astype(bool)].dropna(subset=["fair"])
        rc = set(pd.read_csv(S / "recheck" / "recheck.csv").ticker)
        special = S / 'special' / str(self.U.M.ASOF.date())
        nb = pd.read_csv(special / 'nbis_scenarios.csv').set_index('scenario').loc['base', 'fair']
        cr = pd.read_csv(special / 'crwv_main.csv').fair
        for t, mid in [('NBIS', nb), ('CRWV', (cr.min() + cr.max()) / 2)]:
            self.assertEqual(self.D.loc[t, 'source'], f'{t}专项')
            self.assertEqual(self.D.loc[t, 'n_fam'], 1)
            self.assertAlmostEqual(self.D.loc[t, 'fair_mid'], mid, places=9)
        for t in [x for x in self.D.index if x not in rc | {'NBIS', 'CRWV'}]:
            g = fv[fv.ticker == t]
            pv = g[g.basis == "估值口径"].price_cmp.iloc[0]
            fams = {}
            for _, x in g.iterrows():
                fams.setdefault(FAM[x.estimator], []).append(x.fair * pv / x.price_cmp)
            mid = float(np.median([np.median(v) for v in fams.values()]))
            self.assertAlmostEqual(self.D.loc[t, "fair_mid"], mid, places=9, msg=t)

    def test_tsm_valuation_basis(self):
        """TSM：判定按估值口径（本地股，不含 ADR 溢价）的 over，报价口径只作参考（不写死本周的判定结果）。"""
        r = self.D.loc["TSM"]
        self.assertGreater(r.adr_prem, 0)
        self.assertNotEqual(r.price_val, r.price_quote)
        self.assertAlmostEqual(r.over_quote, (1 + r.over) * (1 + r.adr_prem) - 1, places=12)
        want = "偏贵" if r.over >= 0.10 else ("偏便宜" if r.over <= -0.10 else "合理")
        self.assertEqual(r.verdict, want)
        want_q = "偏贵" if r.over_quote >= 0.10 else ("偏便宜" if r.over_quote <= -0.10 else "合理")
        self.assertEqual(r.verdict_quote, want_q)
        for t in self.D.index.drop("TSM"):     # 其余美国主上市：两口径相同
            self.assertEqual(self.D.loc[t, "adr_prem"], 0.0, t)


if __name__ == "__main__":
    unittest.main()
