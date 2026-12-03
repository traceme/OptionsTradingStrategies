"""跨季度和冬令时回归测试；合成输入，不联网、不改研究数据。"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import pandas as pd
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import data as SD, refresh as RF
from cc14.sell import fundamentals as F


class TestWeekRollover(unittest.TestCase):
    def test_winter_close(self):
        with patch.object(SD,'ASOF',pd.Timestamp('2026-11-13')):
            self.assertFalse(SD.stamp_ok('20261113T203000Z'))
            self.assertFalse(SD.stamp_ok('20261113T210000Z'))
            self.assertTrue(SD.stamp_ok('20261113T210001Z'))

    def test_summer_close(self):
        with patch.object(SD,'ASOF',pd.Timestamp('2026-10-14')):
            self.assertFalse(SD.stamp_ok('20261014T195959Z'))
            self.assertTrue(SD.stamp_ok('20261014T200001Z'))

    def test_half_day_close(self):
        with patch.object(SD,'ASOF',pd.Timestamp('2026-11-27')):
            self.assertFalse(SD.stamp_ok('20261127T180000Z'))
            self.assertTrue(SD.stamp_ok('20261127T180001Z'))
        self.assertEqual(SD.session_close('2026-11-27').hour,13)
        with self.assertRaises(ValueError):SD.session_close('2026-11-26')

    def test_half_day_event_cutoff(self):
        with patch.object(RF,'WIN_START_ET',SD.session_close('2026-11-20')),patch.object(RF,'WIN_END_ET',SD.session_close('2026-11-27')):
            self.assertTrue(RF.in_window(pd.Timestamp('2026-11-27 13:00',tz=RF.NY),True))
            self.assertFalse(RF.in_window(pd.Timestamp('2026-11-27 13:01',tz=RF.NY),True))

    def test_only_actual_results_are_reported(self):
        def item(day,title):
            return dict(pub_et=pd.Timestamp(day,tz=RF.NY),time_known=True,title=title,link='https://example.invalid/results',archive='fixture.json')
        records=[item('2026-10-20 08:00','Company to Report Third Quarter Financial Results'),item('2026-11-05 16:05','Company Reports Third Quarter Financial Results'),item('2026-11-16 08:00','Company Reports Fourth Quarter Financial Results')]
        with patch.object(RF,'ASOF',pd.Timestamp('2026-11-13')),patch.object(RF,'PREV_ASOF',pd.Timestamp('2026-10-14')),patch.object(RF,'ir_release_items',return_value=records):
            rows=RF.reported_releases('TEST')
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['date'],pd.Timestamp('2026-11-05'))
        self.assertEqual(rows[0]['timing'],'AMC')
        self.assertTrue(rows[0]['confirmed'])

    def test_calendar_remains_unconfirmed(self):
        prior=pd.DataFrame([dict(date=pd.Timestamp('2026-11-05'),timing='AMC')])
        with patch.object(RF,'ASOF',pd.Timestamp('2026-11-13')),patch.object(RF,'yf_events_date',return_value='11-13'):
            row=RF.roll_earnings_estimate('TEST',prior,[],'2026-11-05,2027-02-04')
        self.assertEqual(row['date'],pd.Timestamp('2027-02-04'))
        self.assertFalse(row['confirmed'])
        self.assertEqual(row['status'],'estimated')

    def test_reported_date_is_next_quarter_anchor(self):
        prior=pd.DataFrame([dict(date=pd.Timestamp('2026-11-04'),timing='AMC')])
        with patch.object(RF,'ASOF',pd.Timestamp('2026-11-13')):
            row=RF.roll_earnings_estimate('TEST',prior,[dict(date=pd.Timestamp('2026-11-05'))],'')
        self.assertEqual(row['date'],pd.Timestamp('2027-02-04'))
        self.assertFalse(row['confirmed'])

    def test_failed_download_not_complete(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td);(d/'info.err.json').write_text('{"error":"temporary"}')
            m={'files':{'TEST_info':{'file':'info.err.json'}}}
            self.assertFalse(F.yf_item_ok(d,m,'TEST_info'))
            (d/'info.json').write_text('{}');m['files']['TEST_info']['file']='info.json'
            self.assertTrue(F.yf_item_ok(d,m,'TEST_info'))
            self.assertFalse(F.yf_item_ok(d,m,'MISSING'))

    def test_build_replaces_expired_prediction_with_actual(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);(base/'data').mkdir()
            pd.DataFrame([dict(ticker='TEST',date='2026-08-06',timing='AMC',source='historical',confirmed=True,status='reported'),dict(ticker='TEST',date='2026-11-04',timing='AMC',source='prior estimate',confirmed=False,status='estimated')]).to_csv(base/'earnings_dates.csv',index=False)
            pd.DataFrame([dict(ticker='TEST',est_method='old',alt_date='',alt_method='')]).to_csv(base/'data/next_earnings.csv',index=False)
            actual=[dict(ticker='TEST',date=pd.Timestamp('2026-11-05'),timing='AMC',source='actual company release',confirmed=True,status='reported')]
            with patch.multiple(RF,BASE=base,PREV_BASE=base,PREV_ARCH=base,TARGETS=['TEST'],WEEKLY=True,ASOF=pd.Timestamp('2026-11-13'),PREV_ASOF=pd.Timestamp('2026-10-14')),patch.object(RF,'reported_releases',return_value=actual),patch.object(RF,'yf_calendar_date',return_value='2027-02-04'),patch.object(RF,'yf_events_date',return_value='11-13'),patch.object(RF,'ir_files',return_value=[]):
                E,nxt=RF.build_earnings(pd.DataFrame(),None)
            self.assertNotIn('2026-11-04',set(E.date))
            self.assertEqual(E.set_index('date').loc['2026-11-05','status'],'reported')
            self.assertEqual(nxt.iloc[0].prev_cc14_date,'2026-11-04')
            self.assertEqual(nxt.iloc[0].next_date,'2027-02-04')
            self.assertFalse(nxt.iloc[0].confirmed)


if __name__=='__main__':unittest.main()
