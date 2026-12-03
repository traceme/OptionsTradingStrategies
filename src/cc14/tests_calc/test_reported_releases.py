"""实际财报日期：纯合成原文，不联网、不运行 refresh build。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import pandas as pd
from cc14.sell import refresh as R


class EvidenceTests(unittest.TestCase):
    def test_original_announcement_date_not_report_period(self):
        text = ('Item 2.02 On October 29, 2026, Intel Corporation issued a press release '
                'announcing the financial results of its third quarter ended September 26, 2026.')
        found = R.actual_release_evidence('INTC', text, '8-K')
        self.assertEqual([d for d, _ in found], [pd.Timestamp('2026-10-29')])

    def test_dateline_with_reported_results(self):
        text = ('FORMFACTOR REPORTS THIRD QUARTER RESULTS. LIVERMORE, Calif. — October 28, 2026 — '
                'FormFactor, Inc. today announced its financial results for the third quarter ended September 26, 2026.')
        self.assertEqual(R.actual_release_evidence('FORM', text, '8-K', True)[0][0], pd.Timestamp('2026-10-28'))

    def test_future_announcement_is_not_actual(self):
        text = ('On October 20, 2026, Intel Corporation announced that it will release '
                'financial results for the third quarter on October 29, 2026.')
        self.assertEqual(R.actual_release_evidence('INTC', text, '8-K'), [])

    def test_preliminary_is_not_final_quarter(self):
        text = ('On October 20, 2026, Intel Corporation announced preliminary financial '
                'results for the third quarter ended September 26, 2026.')
        self.assertEqual(R.actual_release_evidence('INTC', text, '8-K'), [])

    def test_cover_and_signature_dates_do_not_confirm_release(self):
        text = ('Date of report October 29, 2026. Item 2.02 Financial results for the third '
                'quarter are attached. SIGNATURES October 30, 2026.')
        self.assertEqual(R.actual_release_evidence('INTC', text, '8-K'), [])

    def test_tsm_official_issued_date_and_quarter_evidence(self):
        text = ('Date: November 13, 2026. Exhibits 99.1 Press release issued by TSMC on '
                'October 1 5 , 2026. 99.2 2026 Third Quarter Earnings Conference Presentation Material.')
        self.assertEqual(R.actual_release_evidence('TSM', text, '6-K')[0][0], pd.Timestamp('2026-10-15'))

    def test_tsm_monthly_revenue_is_not_quarterly_earnings(self):
        text = ('TSMC October 2026 Revenue Report. November 10, 2026 - TSMC today '
                'announced its net revenue for October 2026.')
        self.assertEqual(R.actual_release_evidence('TSM', text, '6-K'), [])


class ArchiveTests(unittest.TestCase):
    def archive(self, root, text, filed='2026-11-03', items='2.02', form='8-K'):
        raw = root / 'raw'
        sub, filings = raw / 'sec/submissions', raw / 'sec/filings'
        sub.mkdir(parents=True)
        filings.mkdir(parents=True)
        recent = {'form': [form], 'filingDate': [filed], 'items': [items],
                  'accessionNumber': ['0001-26-000001'], 'primaryDocument': ['report.htm']}
        (sub / 'TEM_CIK0001.json').write_text(json.dumps({'filings': {'recent': recent}}))
        (filings / 'TEM_000126000001_report.htm').write_text('<p>' + text + '</p>')
        return raw

    def test_submission_date_used_only_for_cutoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            raw = self.archive(root, 'On November 2, 2026, Tempus AI, Inc. issued a press release '
                               'regarding its financial results for the quarter ended September 30, 2026.')
            with patch.object(R, 'RAW', raw), patch.object(R, 'ROOT', root):
                found = R.sec_reported_releases('TEM')
            self.assertEqual(found[0]['date'], pd.Timestamp('2026-11-02'))
            self.assertEqual(found[0]['timing'], 'UNK')
            self.assertIn('November 2, 2026', found[0]['source'])

    def test_future_filing_is_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            raw = self.archive(root, 'On November 2, 2026, Tempus announced financial results for the quarter.', filed='2026-11-16')
            with patch.object(R, 'RAW', raw), patch.object(R, 'ROOT', root):
                self.assertEqual(R.sec_reported_releases('TEM'), [])

    def test_non_earnings_item_is_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            raw = self.archive(root, 'On November 2, 2026, Tempus announced financial results for the quarter.', items='8.01')
            with patch.object(R, 'RAW', raw), patch.object(R, 'ROOT', root):
                self.assertEqual(R.sec_reported_releases('TEM'), [])

    def test_conflicting_original_dates_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            raw = self.archive(root, 'On November 2, 2026, Tempus announced financial results for the quarter.')
            (raw / 'sec/filings/TEM_000126000001_ex991.htm').write_text(
                'November 3, 2026 — Tempus today announced financial results for the quarter.')
            with patch.object(R, 'RAW', raw), patch.object(R, 'ROOT', root), self.assertRaisesRegex(ValueError, '原文冲突'):
                R.sec_reported_releases('TEM')

    def test_future_release_date_cannot_be_confirmed_by_earlier_filing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            raw = self.archive(root, 'On November 4, 2026, Tempus announced financial results for the quarter.')
            with patch.object(R, 'RAW', raw), patch.object(R, 'ROOT', root):
                self.assertEqual(R.sec_reported_releases('TEM'), [])

    def test_missing_original_date_is_explicit_and_not_reported(self):
        with patch.object(R, 'sec_reported_releases', return_value=[]), patch.object(R, 'ir_release_items', return_value=[]):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(R.reported_releases('TEM'), [])
            self.assertIn('缺失', out.getvalue())

    def test_ir_delivers_result_with_verified_time(self):
        item = {'pub_et': pd.Timestamp('2026-11-12 06:00', tz=R.NY), 'time_known': True,
                'title': 'Hudbay Delivers Record Third Quarter 2026 Results', 'archive': 'ir.json', 'link': 'official'}
        future = dict(item, title='Hudbay to Host Conference Call for Third Quarter 2026 Results')
        monthly = dict(item, title='Hudbay Reports October 2026 Revenue')
        with patch.object(R, 'sec_reported_releases', return_value=[]), patch.object(R, 'ir_release_items', return_value=[future, monthly, item]):
            found = R.reported_releases('HBM')
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['timing'], 'BMO')
        self.assertEqual(found[0]['date'], pd.Timestamp('2026-11-12'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
