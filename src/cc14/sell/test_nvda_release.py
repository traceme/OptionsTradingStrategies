"""Offline NVDA 8-K checks against independent Exhibit 99.3 tables and old TTM.

No fundbuild, fetches, or writes to research/data. Run directly with python -I.
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import re
import sys
import tempfile
import unittest

import pandas as pd
from lxml import html

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from cc14.sell import fundamentals as F, release_inputs as R

ASOF = pd.Timestamp('2026-11-20')
END = pd.Timestamp('2026-10-25')
REFRESH = ROOT / 'data/cc14/refresh/2026-11-20'
PREFIX = 'NVDA_000104581026000088_'
DIRECTORY = REFRESH / 'raw/sec/filings'
SNAP = ROOT / 'data/cc14/valuation/raw/sec/snap/2026-11-20'


def adapter(asof=ASOF, refresh=REFRESH):
    recent = json.loads((SNAP / 'NVDA_submissions.json').read_text())['filings']['recent']
    submissions = pd.DataFrame(recent)
    submissions['filingDate'] = pd.to_datetime(submissions.filingDate)
    periodic = submissions[submissions.form.isin(['10-Q', '10-K']) & (submissions.filingDate <= asof)]
    return SimpleNamespace(ASOF=asof, ROOT=ROOT, SD=SimpleNamespace(REFRESH=refresh), GAP_NOTES={},
                           submissions=lambda t: submissions.copy(),
                           latest_periodic=lambda t: periodic.sort_values('filingDate').iloc[-1])


def independent_rows(path):
    """lxml/whole-cell parsing, independent of the production BeautifulSoup regex."""
    tree = html.parse(str(path))
    result = []
    for tr in tree.xpath('//tr'):
        cells = [' '.join(' '.join(td.itertext()).split()) for td in tr.xpath('./td')]
        cells = [c for c in cells if c and c != '$']
        if not cells:
            continue
        values = []
        for cell in cells[1:]:
            token = cell.replace(',', '').replace('$', '').strip()
            if token in ('—', '–'):
                values.append(0.)
            elif re.fullmatch(r'\(?-?\d+(?:\.\d+)?\)?', token):
                values.append(float(token.replace('(', '-').replace(')', '')))
        result.append((cells[0], values))
    return result


class NvdaReleaseTests(unittest.TestCase):
    def test_all_values_match_separate_supplement(self):
        flow, stock = R.nvda(adapter())
        independent = independent_rows(DIRECTORY / (PREFIX + 'supplementalfinancialinfor.htm'))
        quarter = flow[flow.start == pd.Timestamp('2026-07-27')].set_index('item')
        ytd = flow[flow.start == pd.Timestamp('2026-01-26')].set_index('item')
        self.assertEqual(len(quarter), 11)
        self.assertEqual(len(ytd), 11)
        self.assertEqual(len(stock), 6)
        for row in flow.itertuples():
            label = row.tag.split(': ')[-1] if row.item in ('eps_diluted', 'diluted_shares', 'basic_shares') else row.tag
            matches = [v for key, v in independent if key == label and len(v) == 4]
            if row.item in ('diluted_shares', 'basic_shares'):
                matches = [v for v in matches if min(v) > 1000]
            elif row.item == 'eps_diluted':
                matches = [v for v in matches if max(v) < 100]
            self.assertEqual(len({tuple(v) for v in matches}), 1, row.item)
            col = 0 if row.start == pd.Timestamp('2026-07-27') else 2
            scale = 1 if row.item == 'eps_diluted' else 1e6
            sign = -1 if row.item == 'capex' else 1
            self.assertEqual(row.val, matches[0][col] * scale * sign)
            self.assertEqual(row.end, END)
            self.assertEqual(row.filed, pd.Timestamp('2026-11-17'))
        for row in stock.itertuples():
            values = [v for key, v in independent if key == row.tag and len(v) == 2]
            self.assertEqual(len(values), 1, row.item)
            self.assertEqual(row.val, values[0][0] * 1e6)
            self.assertEqual(row.end, END)
        # A second exhibit independently repeats the diluted shares and cash data.
        cfo = independent_rows(DIRECTORY / (PREFIX + 'q3fy27cfocommentary.htm'))
        for item, label, sign in [
                ('diluted_shares', 'Weighted average shares used in diluted net income per share computation', 1),
                ('ocf', 'GAAP net cash provided by operating activities', 1),
                ('capex', 'Purchases related to property and equipment and intangible assets', -1)]:
            values = [v for key, v in cfo if key == label and len(v) == 5]
            self.assertEqual(len(values), 1)
            self.assertEqual(quarter.loc[item, 'val'], values[0][0] * 1e6 * sign)
            self.assertEqual(ytd.loc[item, 'val'], values[0][3] * 1e6 * sign)
        # Equity securities are not merged into the cash-management bucket.
        self.assertNotEqual(stock.set_index('item').loc['st_investments', 'val'],
                            stock.set_index('item').loc['eq_securities_fvni', 'val'])

    def test_assemble_latest_ttm_and_currency_without_fetching(self):
        with patch.object(F, 'ASOF', ASOF), patch.object(F, 'SEC_SNAP', SNAP), \
             patch.object(F.SD, 'REFRESH', REFRESH), \
             patch.object(F, 'merge_missing_periodic', side_effect=lambda t, cf: (cf, '')), \
             patch.object(F, 'fetch_sec_doc', side_effect=AssertionError('No fetch allowed')), \
             patch.object(F, 'fetch_sec_index', side_effect=AssertionError('No fetch allowed')):
            old = F.build_long('NVDA')  # This week's companyfacts, before adding the release.
            long = F.assemble_long('NVDA')
        flow, _ = R.nvda(adapter())
        ytd = flow[flow.start == pd.Timestamp('2026-01-26')].set_index('item')
        quarter = flow[flow.start == pd.Timestamp('2026-07-27')].set_index('item')
        for item in ('revenue', 'cost_of_revenue', 'gross_profit', 'op_income', 'net_income', 'da', 'ocf', 'capex'):
            ttm = F.ttm_asof(long, 'NVDA', item, ASOF)
            self.assertEqual(ttm['end'], END, item)
            self.assertEqual(ttm['filed'], pd.Timestamp('2026-11-17'))
            fy = old[(old.item == item) & (old.period == 'FY') & (old.end == pd.Timestamp('2026-01-25'))]
            prior = old[(old.item == item) & (old.period == 'YTD') & (old.end == pd.Timestamp('2025-10-26'))]
            prior_quarters = (old[(old.item == item) & (old.period == 'Q') & (old.filed <= ASOF)]
                              .sort_values('filed').drop_duplicates('end', keep='last').sort_values('end').iloc[-3:])
            self.assertEqual(list(prior_quarters.end), list(pd.to_datetime(['2026-01-25', '2026-04-26', '2026-07-26'])))
            self.assertEqual(ttm['val'], prior_quarters.val.sum() + quarter.loc[item, 'val'], item)
            expected = fy.sort_values('filed').iloc[-1].val + ytd.loc[item, 'val'] - prior.sort_values('filed').iloc[-1].val
            # Independently reported Q and YTD amounts are rounded to millions;
            # this source has a one-million residual, not a stale-quarter gap.
            self.assertAlmostEqual(ttm['val'], expected, delta=1e6, msg=item)
        new = long[(long.end == END) & (long.filed == pd.Timestamp('2026-11-17'))]
        for item in ('diluted_shares', 'basic_shares'):
            self.assertEqual(set(new[new.item == item].currency), {'shares'})
        self.assertEqual(set(new[new.item == 'eps_diluted'].currency), {'USD/share'})
        self.assertEqual(set(new[~new.item.isin(['diluted_shares', 'basic_shares', 'eps_diluted'])].currency), {'USD'})
        self.assertEqual(F.debt_asof(long, 'NVDA', ASOF, END)['val'],
                         new[new.item == 'debt_noncurrent'].iloc[-1].val)

    def test_old_week_unchanged_and_periodic_filing_takes_precedence(self):
        old = adapter(pd.Timestamp('2026-11-13'))
        old.submissions = lambda t: self.fail('Pre-release week must not inspect a new release')
        self.assertTrue(all(frame.empty for frame in R.nvda(old)))
        old_snap = ROOT / 'data/cc14/valuation/raw/sec/snap/2026-11-13'
        with patch.object(F, 'ASOF', pd.Timestamp('2026-11-13')), patch.object(F, 'SEC_SNAP', old_snap), \
             patch.object(F, 'merge_missing_periodic', side_effect=lambda t, cf: (cf, '')):
            baseline = F.build_long('NVDA')
            integrated = F.assemble_long('NVDA')
        pd.testing.assert_frame_equal(baseline, integrated)
        newer = adapter()
        newer.latest_periodic = lambda t: SimpleNamespace(filingDate=pd.Timestamp('2026-11-18'))
        self.assertTrue(all(frame.empty for frame in R.nvda(newer)))

    def test_manifest_registers_all_four_local_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            yf = output / 'yf'
            self.assertFalse(yf.exists())
            yf.mkdir()
            with patch.object(F, 'OUT_DIR', output), patch.object(F, 'RAW_SEC', output / 'absent_raw'), \
                 patch.object(F, 'ASOF', ASOF), patch.object(F.SD, 'REFRESH', REFRESH):
                F.manifest({}, yf, 'offline unit test')
            manifest = json.loads((output / 'run_manifest.json').read_text())
            for name in ('index.json', 'q3fy27pr.htm', 'q3fy27cfocommentary.htm', 'supplementalfinancialinfor.htm'):
                path = DIRECTORY / (PREFIX + name)
                self.assertEqual(manifest['inputs'][str(path.relative_to(ROOT))], F.sha256(path))
            with patch.object(F, 'OUT_DIR', output), patch.object(F, 'RAW_SEC', output / 'absent_raw'), \
                 patch.object(F, 'ASOF', pd.Timestamp('2026-11-13')), patch.object(F.SD, 'REFRESH', REFRESH):
                F.manifest({}, yf, 'offline historical gate test')
            old = json.loads((output / 'run_manifest.json').read_text())
            self.assertFalse(any(PREFIX in path for path in old['inputs']))

    def test_cross_week_cache_keeps_original_source_path(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);old=root/'2026-11-20/raw/sec/filings';old.mkdir(parents=True)
            path=old/(PREFIX+'index.json');path.write_text('{}')
            self.assertEqual(R.cached_release(root/'2026-11-27',pd.Timestamp('2026-11-27'),PREFIX,'index.json'),path)
            for directory in ('2026-11-13','2026-11-20'):
                with self.assertRaises(FileNotFoundError):
                    R.cached_release(root/directory,pd.Timestamp('2026-11-13'),PREFIX,'index.json')

    def test_missing_local_attachment_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            refresh = Path(temp)
            with self.assertRaisesRegex(FileNotFoundError, '本地存档'):
                R.nvda(adapter(refresh=refresh))


if __name__ == '__main__':
    unittest.main(verbosity=2)
