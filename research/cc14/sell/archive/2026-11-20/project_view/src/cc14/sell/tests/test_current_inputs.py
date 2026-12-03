"""本期报价隔离、官方补表及专项接入的独立回归。"""
from pathlib import Path
import sys
import json
import tempfile
import unittest
import numpy as np
import pandas as pd
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import fundamentals as F, plan as P, options as O, release_inputs as R
from cc14.sell.prepare_unquoted_chains import mask_quotes
from bs4 import BeautifulSoup


class CurrentInputTests(unittest.TestCase):
    def test_stale_catalog_cannot_keep_market_values(self):
        frame=pd.DataFrame([dict(bid=4.,ask=5.,last=4.5,delta=.3,implied_volatility=.8,volume=100,open_interest=400,strike=110.)])
        masked=mask_quotes(frame,'2026-11-12')
        self.assertTrue(masked[['bid','ask','last','delta','implied_volatility','volume','open_interest']].isna().all().all())
        self.assertEqual(masked.strike.iloc[0],110)
        self.assertFalse(masked.quote_current.iloc[0])
        self.assertEqual(frame.bid.iloc[0],4.)

    def test_trade_gate_rejects_stale_even_with_valid_prices(self):
        s=pd.DataFrame([dict(S=100,dte=40,quote_valid=True,quote_current=False,bid_ge_min=True,is_integer_strike=True,
                             oi=1000,strike=110,spread_pct=.1,delta=.3,rich_vp_mid=2,bid=3,ask=3.3,vega_pt=.1)])
        self.assertTrue(P.candidates(s,100).empty)
        s['quote_current']=True
        self.assertEqual(len(P.candidates(s,100)),1)

    def test_manifest_selected_retry_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            (d/'X_info.json').write_text('{"price":1}')
            (d/'X_info_retry.json').write_text('{"price":2}')
            (d/'_manifest.json').write_text(json.dumps({'files':{'X_info':{'file':'X_info_retry.json'}}}))
            self.assertEqual(F.yf_load(d,'X','info')['price'],2)

    def test_report_rows_scope_eps_and_shares(self):
        tb=BeautifulSoup('<table><tr><td>Earnings per share:</td></tr><tr><td>Diluted</td><td>3.4</td><td>2.4</td></tr>'
                         '<tr><td>Weighted average number of shares:</td></tr><tr><td>Diluted</td><td>798</td><td>799</td></tr></table>','html.parser').table
        self.assertEqual(R.table_row(tb,'Diluted',2,'Earnings per share:'),[3.4,2.4])
        self.assertEqual(R.table_row(tb,'Diluted',2,'Weighted average number of shares:'),[798,799])
        with self.assertRaises(ValueError):R.table_row(tb,'Diluted',2)

    def test_special_price_override_does_not_change_model(self):
        vi={'special':True,'fams':{'peer':np.nan,'analyst':np.nan,'dcf':100.,'hist':np.nan}}
        self.assertEqual(P.band_mid(vi),100.)
        with self.assertRaises(ValueError):P.band_mid(vi,{'pt':200})

    def test_da_reconciliation_never_uses_later_filing(self):
        common=dict(ticker='X',period='Q',start=pd.Timestamp('2026-07-01'),end=pd.Timestamp('2026-09-30'),
                    currency='USD',form='10-Q',accn='x',tag='',source='test',derived='',vintage='first')
        first=pd.Timestamp('2026-10-30');later=pd.Timestamp('2026-11-03')
        data=pd.DataFrame([{**common,'item':'da','val':10.,'filed':first},
                           {**common,'item':'depreciation','val':10.,'filed':first},
                           {**common,'item':'amortization_intangibles','val':5.,'filed':later}])
        self.assertEqual(F.fill_da(data).query("item == 'da'").val.iloc[0],10.)
        data.loc[2,'filed']=first
        self.assertEqual(F.fill_da(data).query("item == 'da'").val.iloc[0],15.)
        self.assertEqual(data.loc[0,'val'],10.)

    def test_empty_term_has_no_implied_vol(self):
        term=pd.DataFrame({'w':pd.Series(dtype=float),'T':pd.Series(dtype=float)})
        out=O.vol.iv30_ex_event(term,pd.DataFrame(),pd.Timestamp('2026-11-13'))
        self.assertEqual(out['iv_case'],'no_term')
        self.assertTrue(np.isnan(out['iv30_raw']))


if __name__=='__main__':unittest.main()
