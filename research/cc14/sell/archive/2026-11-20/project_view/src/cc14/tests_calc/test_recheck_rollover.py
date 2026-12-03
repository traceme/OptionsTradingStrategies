"""ENTG/FORM 周更生命周期回归；纯合成输入，不联网、不改研究产出。

运行：python3 -I -W ignore src/cc14/tests_calc/test_recheck_rollover.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np
import pandas as pd
from cc14.sell.recheck import data as D
from cc14.sell.recheck import intrinsic as I


def projection_input(end="2026-06-27", ytd=200.0):
    return {"bs_end": end, "fy26_start": "2025-12-28", "fy26_end": "2026-12-26",
            "fy27_end": "2027-12-25", "fy2025_rev": 360.0, "fy26": 440.0,
            "ytd_rev": ytd, "m_run": .25, "tax": .20, "dep_m": .03,
            "capex_m": .05, "nwc_ratio": .12, "tau": 0.0,
            "net_claims": 50.0, "shares": 10.0, "ev_mkt": 1000.0}


def quarters():
    return pd.DataFrame({"period_start": ["2025-12-28", "2026-03-29", "2026-06-28", "2026-09-27"],
                         "period_end": ["2026-03-28", "2026-06-27", "2026-09-26", "2026-12-26"],
                         "revenue": [100., 110., 120., 130.]})


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.scenario = {"fy27": 500., "g_ind": .06, "m_ss": .30, "drawdown": None}

    def test_q2_remaining_half_and_midpoint(self):
        inp = projection_input()
        span, mid, end = I.fiscal_timing(inp, 2026)
        self.assertEqual(span, .5)
        self.assertAlmostEqual(mid, 91 / 365.25)
        table, _ = I.project(inp, self.scenario, .10)
        stub = table.iloc[0]
        self.assertEqual(stub["revenue"], 240.)
        self.assertAlmostEqual(stub["delta_nwc"], .12 * (440 - 360) * .5)
        self.assertEqual(end, pd.Timestamp("2026-12-26"))

    def test_q3_remaining_quarter_not_half(self):
        inp = projection_input("2026-09-26", 330.)
        span, mid, _ = I.fiscal_timing(inp, 2026)
        self.assertEqual(span, .25)
        self.assertAlmostEqual(mid, 45.5 / 365.25)
        table, _ = I.project(inp, self.scenario, .10)
        stub = table.iloc[0]
        self.assertEqual(stub["revenue"], 110.)
        self.assertAlmostEqual(stub["delta_nwc"], .12 * (440 - 360) * .25)
        terminal = table.iloc[-1]
        expected = (pd.Timestamp("2035-12-25") - pd.Timestamp("2026-09-26")).days / 365.25
        self.assertAlmostEqual(terminal["t_mid"], expected)
        # 原经济假设不变：税率、终值增长、稳态利润率和营运资金比例。
        self.assertEqual(terminal["growth"], I.P["g_terminal"])
        self.assertEqual(terminal["ebitda_margin"], self.scenario["m_ss"])

    def test_full_year_has_no_duplicate_stub(self):
        inp = projection_input("2026-12-26", 440.)
        table, _ = I.project(inp, self.scenario, .10)
        self.assertEqual(I.fiscal_timing(inp, 2026)[0], 0.)
        self.assertEqual(table.iloc[0]["year"], 2027)
        self.assertEqual(table.iloc[0]["revenue"], 500.)
        self.assertAlmostEqual(table.iloc[0]["t_mid"], 182 / 365.25)

    def test_fy_actual_must_replace_estimate(self):
        with self.assertRaisesRegex(ValueError, "完整 FY2026"):
            I.project(projection_input("2026-12-26", 430.), self.scenario, .10)

    def test_model_will_not_silently_roll_fixed_growth_assumptions(self):
        with self.assertRaisesRegex(ValueError, "显式滚动"):
            I.project(projection_input("2027-03-27", 100.), self.scenario, .10)

    def test_invalid_consensus_remaining_revenue_blocks(self):
        with self.assertRaisesRegex(ValueError, "预期财年"):
            I.project(projection_input("2026-09-26", 450.), self.scenario, .10)


class CompletenessTests(unittest.TestCase):
    def test_complete_ttm(self):
        q = D.complete_quarters(quarters())
        self.assertEqual(D.complete_sums(q, ["revenue"], ("revenue",))["revenue"], 460.)

    def test_three_quarters_block(self):
        with self.assertRaisesRegex(ValueError, "四个连续季度"):
            D.complete_quarters(quarters().iloc[:3])

    def test_gap_and_duplicate_block(self):
        q = quarters()
        q.loc[1, "period_end"] = "2026-03-28"
        with self.assertRaisesRegex(ValueError, "重复季度"):
            D.complete_quarters(q)
        q = quarters()
        q.loc[1, "period_start"] = "2026-04-02"
        with self.assertRaisesRegex(ValueError, "不连续"):
            D.complete_quarters(q)

    def test_optional_missing_not_zero_required_missing_blocks(self):
        q = quarters()
        q.loc[1, "revenue"] = np.nan
        self.assertTrue(np.isnan(D.complete_sums(q, ["revenue"])["revenue"]))
        with self.assertRaisesRegex(ValueError, "缺少完整四季"):
            D.complete_sums(q, ["revenue"], ("revenue",))

    def test_annual_ttm_is_annual_not_fy_plus_fy_minus_prior(self):
        pf = [{"form": "10-K", "end": pd.Timestamp("2026-12-26"), "F": pd.DataFrame()}]
        with patch.object(D, "pick_flow", return_value=(440., "Revenue", pd.Timestamp("2025-12-28"))):
            out = D.ttm_from_ytd("FORM", pf)
        self.assertEqual(out["revenue"], 440.)


class SourcesTests(unittest.TestCase):
    def test_release_period_from_original_not_latest_available_q(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "release.htm"
            p.write_text("<p>Results for the quarter ended September 26, 2026.</p>"
                         "<p>Guidance for the quarter ended December 26, 2026.</p>")
            self.assertEqual(D.release_period(p, "2026-10-28"), pd.Timestamp("2026-09-26"))

    def test_release_table_refuses_new_quarter_without_xbrl(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ex991.htm"
            p.write_text("<p>Results for the quarter ended September 26, 2026.</p>")
            fl = pd.DataFrame([{"ticker": "FORM", "form": "8-K", "items": "2.02", "files": "ex991.htm",
                                "accession": "new", "filed": pd.Timestamp("2026-10-28")}])
            q = pd.DataFrame({"period_end": ["2026-06-27"]})
            with patch.object(D, "filing_file", return_value=p), self.assertRaisesRegex(ValueError, "尚未进入季度表"):
                D.release_table("FORM", fl, q)

    def test_latest_earnings_discovery_is_asof_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            recent = {"form": ["8-K", "8-K", "8-K"], "items": ["2.02,9.01", "2.02,9.01", "8.01"],
                      "filingDate": ["2026-10-28", "2026-11-16", "2026-11-12"],
                      "accessionNumber": ["current", "future", "other"]}
            (p / "FORM_submissions.json").write_text(json.dumps({"filings": {"recent": recent}}))
            with patch.object(I.SD, "SEC_SNAP", p), patch.object(I, "ASOF_D", "2026-11-13"):
                self.assertEqual(I.latest_earnings_filing("FORM")["accessionNumber"], "current")

    def test_useful_life_uses_actual_nine_month_period(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "quarter.htm"
            p.write_text("reduction in depreciation expense of $ 3.0 million and $ 9.0 million, respectively, "
                         "and an increase in net income of approximately $ 2.0 million and $ 6.0 million")
            fl = pd.DataFrame([{"ticker": "ENTG", "form": "10-Q", "report_date": pd.Timestamp("2026-09-26"),
                                "accession": "new", "files": "quarter.htm;quarter_htm.xml"}])
            with patch.object(D, "filing_file", return_value=p), patch.object(D, "parse_instance", return_value=pd.DataFrame()), \
                 patch.object(D, "pick_flow", return_value=(300., "Revenue", pd.Timestamp("2026-01-01"))), \
                 patch.object(D, "rel", side_effect=str):
                out = D.entg_useful_life(fl)
            self.assertEqual(out["ni_increase_ytd"], 6e6)
            self.assertIn("2026-09-26", out["ytd_label"])
            self.assertNotIn("ni_increase_6m", out)

    def test_current_guidance_is_from_q3_release_not_old_q2(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            html = {
                "FORM": "<p>Results for the quarter ended September 26, 2026.</p>"
                        "<p>Gross margin for the third quarter of 2026 was 40.0%.</p>"
                        "<p>Outlook for the quarter ending December 26, 2026.</p>"
                        "<table><tr><td>Revenue</td><td>$120 million +/- $10 million</td></tr>"
                        "<tr><td>Gross margin</td><td>42.0% +/- 1.0%</td></tr></table>",
                "ENTG": "<p>Results for the quarter ended September 26, 2026.</p>"
                        "<p>Outlook for the quarter ending December 31, 2026.</p>"
                        "<p>expects sales of $900 million to $940 million.</p>"
                        "<p>Adjusted EBITDA of approximately 29.0% to 31.0% of sales.</p>"
                        "<p>Adjusted EBITDA - as a % of net sales 28.0 %</p>"}
            releases = {}
            for t in I.TICKERS:
                p, xml = root / f"{t}.htm", root / f"{t}.xml"
                p.write_text(html[t])
                xml.write_text("synthetic instance")
                releases[t] = {"file": p.name, "accession": f"{t}-new", "filed": "2026-10-29",
                               "period_end": "2026-09-26", "sha256": I.sha256(p), "instance": xml.name,
                               "instance_sha256": I.sha256(xml), "fiscal_year_start": "2025-12-28",
                               "fiscal_year_end": "2026-12-26"}
            index = root / "current_releases.json"
            index.write_text(json.dumps({"asof": I.ASOF_D, "releases": releases}))
            with patch.object(I, "ROOT", root), patch.object(I, "CURRENT_SEC", root), patch.object(I, "RELEASE_INDEX", index), \
                 patch.object(I, "latest_earnings_filing", side_effect=lambda t: {"accessionNumber": f"{t}-new"}):
                values, sources = I.current_release_sources()
            self.assertEqual(values["FORM_release_end"], pd.Timestamp("2026-09-26"))
            self.assertEqual(values["FORM_next_rev_guide"], 120e6)
            self.assertEqual(values["FORM_current_gm_gaap"], .40)
            self.assertEqual(values["FORM_next_gm_gaap_guide"], .42)
            self.assertEqual(values["ENTG_next_ebitda_guide"], .30)
            self.assertEqual(values["ENTG_current_ebitda_adj"], .28)
            gm_source = next(x for x in sources if x["key"] == "FORM_next_gm_gaap_guide")
            self.assertIn("42.0%", gm_source["quote"])

    def test_unknown_release_period_fails_instead_of_guessing(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "release.htm"
            p.write_text("<p>Financial results without an identifiable period.</p>")
            with self.assertRaisesRegex(ValueError, "未识别"):
                D.release_period(p, "2026-10-28")

    def test_previous_valuation_cannot_mix_with_current_financials(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            man = out / "run_manifest.json"
            with patch.object(D, "VOUT", out):
                with self.assertRaisesRegex(ValueError, "先完成 valuation build"):
                    D.require_current_valuation()
                man.write_text(json.dumps({"asof": "2026-10-14"}))
                with self.assertRaisesRegex(ValueError, "先完成 valuation build"):
                    D.require_current_valuation()
                man.write_text(json.dumps({"asof": D.ASOF_D}))
                D.require_current_valuation()

    def test_dynamic_source_paths_are_asof_isolated(self):
        self.assertIn(I.ASOF_D, str(I.MANIFEST))
        self.assertIn(I.ASOF_D, str(I.CURRENT_SEC))
        self.assertIn(D.ASOF_D, str(D.SEC_SNAP))
        self.assertIn(D.ASOF_D, str(D.MANIFEST))


class RuntimeDependencyTests(unittest.TestCase):
    def test_isolated_runtime_loads_only_known_installed_user_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve()
            fake = lambda name: SimpleNamespace(__file__=str(path / name / '__init__.py'), __version__='synthetic')
            original = list(sys.path)
            with patch.object(sys, 'path', original.copy()), patch('site.getusersitepackages', return_value=str(path)), \
                 patch('importlib.util.find_spec', return_value=None), patch('importlib.import_module', side_effect=fake):
                deps = I.spreadsheet_dependencies()
                self.assertEqual(sys.path, original + [str(path)])
            self.assertTrue(all(v['from_trusted_user_site'] for v in deps['packages'].values()))
            self.assertEqual(set(deps['packages']), {'openpyxl', 'xlrd'})
            self.assertEqual(deps['packages']['xlrd']['version'], 'synthetic')

    def test_available_dependencies_do_not_expand_module_search_path(self):
        original = list(sys.path)
        fake = SimpleNamespace(__file__=str(Path(__file__).resolve()), __version__='synthetic')
        with patch.object(sys, 'path', original.copy()), patch('importlib.util.find_spec', return_value=object()), \
             patch('importlib.import_module', return_value=fake):
            I.spreadsheet_dependencies()
            self.assertEqual(sys.path, original)


class InputRolloverTests(unittest.TestCase):
    def make_inputs(self, tmp, full_year=False):
        end = "2026-12-26" if full_year else "2026-09-26"
        fy0 = "2027-12-25" if full_year else "2026-12-27"
        estimates = pd.DataFrame({"period": ["0y", "+1y"], "avg": [500. if full_year else 440., 560. if full_year else 500.],
                                  "low": [480., 480.], "high": [520., 520.], "numberOfAnalysts": [4, 4]})
        estimates.to_csv(Path(tmp) / "FORM_revenue_estimate.csv", index=False)
        estimates.to_csv(Path(tmp) / "FORM_earnings_estimate.csv", index=False)
        snap = pd.Series({"bs_end": end, "fy0_end": fy0, "price": 10., "shares_ifc": 10., "mktcap_ifc": 100.,
                          "ev_ifc": 120., "debt": 30., "cash": 10., "st_investments": 0.})
        meta = {"last_q_end": end, "fiscal_start": pd.Timestamp("2025-12-28"), "fiscal_end": pd.Timestamp("2026-12-26"),
                "ytd_rev": 440. if full_year else 330., "n_q_ytd": 4 if full_year else 3, "fy2025_rev": 360.,
                "q_last": {"revenue": 110., "op_income": 20., "depreciation": 3., "amortization_intangibles": 1.},
                "m_run": .25, "m_ttm": .24, "m_med": .20, "m_peak": .30, "m_peak_year": "2021",
                "dep_m": .03, "capex_m": .05}
        sources = {"FORM_release_end": pd.Timestamp(end), "FORM_release_filed": "2027-02-01" if full_year else "2026-10-28",
                   "FORM_current_gm_gaap": .4, "FORM_next_rev_guide": 120., "FORM_next_gm_gaap_guide": .42}
        return snap, meta, sources

    def test_latest_working_capital_and_latest_guidance(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap, meta, sources = self.make_inputs(tmp)
            with patch.dict(I.P, {"consensus_dir": tmp}), patch.object(I, "effective_tax", return_value=(.20, [])), \
                 patch.object(I, "cost_of_debt", return_value=(.05, "synthetic")), \
                 patch.object(I, "cf_instant", side_effect=[20., 15., 10.]) as inst:
                inp = I.build_inputs("FORM", snap, meta, sources, .04)
            self.assertTrue(all(call.args[2] == "2026-09-26" for call in inst.call_args_list))
            self.assertAlmostEqual(inp["nwc_ratio"], 25. / 440.)
            self.assertEqual(inp["ytd_rev"], 330.)
            self.assertAlmostEqual(inp["m_guide"], (24 + 120 * .42 - 110 * .4) / 120)
            self.assertEqual(inp["fy27_period"], "+1y")

    def test_fiscal_rollover_uses_actual_fy26_and_0y_for_fy27(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap, meta, sources = self.make_inputs(tmp, True)
            with patch.dict(I.P, {"consensus_dir": tmp}), patch.object(I, "effective_tax", return_value=(.20, [])), \
                 patch.object(I, "cost_of_debt", return_value=(.05, "synthetic")), \
                 patch.object(I, "cf_instant", side_effect=[20., 15., 10.]), patch.object(I, "ASOF", "2027-02-01"):
                inp = I.build_inputs("FORM", snap, meta, sources, .04)
            self.assertEqual(inp["fy26"], 440.)
            self.assertEqual(inp["fy26_source"], "完整财年实际")
            self.assertEqual(inp["fy27_period"], "0y")
            self.assertEqual(inp["fy27_avg"], 500.)
            self.assertEqual(I.fiscal_timing(inp, 2026)[0], 0.)


if __name__ == "__main__":
    unittest.main(verbosity=2)
