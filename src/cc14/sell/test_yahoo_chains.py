"""备用期权源：时间、交割物、报时缺口测试（全部合成测试值，不是市场输入）。"""
from pathlib import Path
import sys
import copy
import unittest
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell.fetch_yahoo_chains import parse


def epoch(s):return int(datetime.fromisoformat(s).timestamp())


class QuoteTests(unittest.TestCase):
    def setUp(self):
        option=dict(contractSymbol='TEST261218C00060000',strike=60,contractSize='REGULAR',currency='USD',bid=1,ask=2,
                    lastTradeDate=epoch('2026-11-19T20:00:00+00:00'))
        self.payload={'optionChain':{'result':[{'quote':{'regularMarketTime':epoch('2026-11-20T21:00:01+00:00'),
            'regularMarketPrice':50,'marketState':'CLOSED'},'options':[{'expirationDate':epoch('2026-12-18T00:00:00+00:00'),
            'calls':[option],'puts':[]}]}]}}
    def runparse(self,payload=None,captured='2026-11-21T10:00:00+00:00'):
        return parse('TEST',payload or self.payload,captured,'2026-11-20')[0]
    def test_no_invented_quote_timestamp(self):
        row=self.runparse()[0]
        self.assertEqual(row['quote_time'],'');self.assertFalse(row['option_bbo_timestamp_available'])
        self.assertTrue(row['last_trade_time'].startswith('2026-11-19'))
        self.assertTrue(row['snapshot_time'].startswith('2026-11-21'))
    def test_stale_underlying_rejected(self):
        self.payload['optionChain']['result'][0]['quote']['regularMarketTime']=epoch('2026-11-19T21:00:00+00:00')
        with self.assertRaises(ValueError):self.runparse()
    def test_next_session_rejected(self):
        with self.assertRaises(ValueError):self.runparse(captured='2026-11-23T15:00:00+00:00')
    def test_adjusted_contract_rejected(self):
        self.payload['optionChain']['result'][0]['options'][0]['calls'][0]['contractSymbol']='TEST1261218C00060000'
        self.assertEqual(self.runparse(),[])
    def test_friday_postmarket_keeps_regular_close(self):
        q=self.payload['optionChain']['result'][0]['quote']
        q.update(regularMarketTime=epoch('2026-11-27T18:00:01+00:00'),marketState='POST',postMarketPrice=99)
        row=parse('TEST',self.payload,'2026-11-27T23:30:00+00:00','2026-11-27')[0][0]
        self.assertEqual(row['underlying_price'],50)
        self.assertEqual(row['underlying_market_state'],'POST')
        self.assertEqual(row['quote_time'],'')
    def test_half_day_before_close_and_buffer_rejected(self):
        q=self.payload['optionChain']['result'][0]['quote']
        q.update(regularMarketTime=epoch('2026-11-27T18:00:00+00:00'),marketState='POST')
        for stamp in ('2026-11-27T17:59:00+00:00','2026-11-27T18:14:00+00:00'):
            with self.assertRaises(ValueError):parse('TEST',self.payload,stamp,'2026-11-27')
    def test_market_not_closed_rejected(self):
        self.payload['optionChain']['result'][0]['quote']['marketState']='REGULAR'
        with self.assertRaises(ValueError):self.runparse()


if __name__=='__main__':unittest.main()
