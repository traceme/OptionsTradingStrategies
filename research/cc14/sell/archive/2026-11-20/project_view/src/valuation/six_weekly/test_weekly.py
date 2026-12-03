"""Offline regression tests; no research outputs or external data are written."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'src'))
from valuation.six_weekly.run import classify, joint_classification, roll_inputs, validate_market_inputs, BASELINE
from valuation.six_weekly.disclosures import fact_rows, recent_rows, audit_sec
from valuation.six_review.model import project
from valuation.six_review.verify import independently_project


class WeeklyTests(unittest.TestCase):
    def test_inclusive_classification_boundaries(self):
        self.assertEqual(classify(110.,100.),'偏贵')
        self.assertEqual(classify(90.,100.),'偏便宜')
        self.assertEqual(classify(100.,100.),'合理')
        self.assertEqual(classify(100.,0.),'偏贵')

    def test_candidates_are_price_dependent_not_named(self):
        self.assertEqual(joint_classification(250.,100.,200.),'偏贵')
        self.assertEqual(joint_classification(150.,100.,200.),'方法分歧')
        self.assertEqual(joint_classification(50.,100.,200.),'偏便宜')
        self.assertEqual(joint_classification(100.,100.,105.),'合理')

    def test_companyfacts_detects_revisions_not_just_new_dates(self):
        old = {'facts':{'us-gaap':{'Cash':{'units':{'USD':[{'end':'2026-09-30','filed':'2026-11-01','val':10}]}}}}}
        new = deepcopy(old)
        new['facts']['us-gaap']['Cash']['units']['USD'][0]['val']=11
        self.assertNotEqual(set(fact_rows(old,'2026-11-20')),set(fact_rows(new,'2026-11-20')))
        new['facts']['us-gaap']['Cash']['units']['USD'][0]['filed']='2026-11-21'
        self.assertFalse(fact_rows(new,'2026-11-20'))

    def test_submission_cutoff(self):
        data = {'filings':{'recent':{'accessionNumber':['x','y'],'filingDate':['2026-11-21','2026-11-20'],'form':['8-K','4']}}}
        self.assertEqual([r['accessionNumber'] for r in recent_rows(data,'2026-11-20')],['y'])

    def fixture(self):
        facts = json.loads((BASELINE/'facts.json').read_text())
        assumptions = json.loads((BASELINE/'assumptions.json').read_text())
        evidence = json.loads((BASELINE/'evidence_lite_mrvl_tsm.json').read_text())
        snapshot, risk = {}, {}
        for t,f in facts['companies'].items():
            snapshot[t] = {'price':f['quote_price']*.8,'price_local_usd_per_unit':f['comparison_price']*.8,
                'ttm_revenue':f['revenue_ttm_bn']*1e9,'rev_ntm':f['revenue_ntm_bn']*1e9,
                'rev_fy1':f['fy1_revenue_bn']*1e9,'eps_fy1':f['forward_eps_vendor'],
                'asof':'2026-11-20','bs_end':'2026-09-30','ttm_end':'2026-09-30','shares_sec_date':'2026-10-29',
                'yf_estimates_fetched_at_utc':'2026-11-21T00:00:00Z'}
            risk[t] = {'wacc_blume':assumptions['companies'][t]['base']['discount']+.001}
        fx = evidence['derived']['TSM']['fx_spot_twd_per_usd']
        snapshot['TSM'].update(fx_local_per_usd=fx,shares_used=facts['companies']['TSM']['capital']['shares_bn']*1e9,
            nci=(facts['companies']['TSM']['capital']['fixed_claims_bn']-(evidence['derived']['TSM']['debt_current_plus_noncurrent_excl_leases_twdm']+38162.573)/1000/fx)*1e9)
        return facts,assumptions,snapshot,risk,evidence

    def test_no_market_decline_parameter_fitting(self):
        f,a,s,r,e = self.fixture()
        original_f,original_a = deepcopy(f),deepcopy(a)
        new_f,new_a,_ = roll_inputs(f,a,s,r,e,'2026-11-20',{})
        self.assertEqual(f,original_f)
        self.assertEqual(a,original_a)
        for t,cases in new_a['companies'].items():
            for case,params in cases.items():
                self.assertEqual({k:v for k,v in params.items() if k!='discount'},
                                 {k:v for k,v in a['companies'][t][case].items() if k!='discount'})
        for t in ('BE','TEM','MRVL','LITE'):
            self.assertEqual(new_f['companies'][t]['capital'],f['companies'][t]['capital'])
        self.assertAlmostEqual(new_f['companies']['TSM']['capital']['fixed_claims_bn'],f['companies']['TSM']['capital']['fixed_claims_bn'])

    def test_independent_recomputation_all_cases(self):
        f,a,s,r,e = self.fixture()
        nf,na,_ = roll_inputs(f,a,s,r,e,'2026-11-20',{})
        for t,fact in nf['companies'].items():
            for case,assumption in na['companies'][t].items():
                actual=project(fact,assumption)[0]
                expected=independently_project(fact,assumption)[0]
                self.assertAlmostEqual(actual['fair'],expected['fair'],places=8)
                self.assertAlmostEqual(actual['multiple_fair'],expected['multiple_fair'],places=8)

    def test_required_capital_update_cannot_be_omitted(self):
        f,a,s,r,e = self.fixture()
        review = {'filings':{'accession':{'decision':'capital_update'}},'capital_updates':[]}
        with self.assertRaisesRegex(ValueError,'recorded capital bridge'):
            roll_inputs(f,a,s,r,e,'2026-11-20',review)

    def test_tsm_fx_translates_both_capital_sides(self):
        f,a,s,r,e = self.fixture()
        s['TSM']['fx_local_per_usd'] *= 1.1
        s['TSM']['nci'] /= 1.1
        nf,_,_ = roll_inputs(f,a,s,r,e,'2026-11-20',{})
        old,new = f['companies']['TSM']['capital'],nf['companies']['TSM']['capital']
        self.assertAlmostEqual(new['fixed_claims_bn'],old['fixed_claims_bn']/1.1)
        self.assertAlmostEqual(new['nonoperating_assets_bn']+8.,(old['nonoperating_assets_bn']+8.)/1.1)

    def test_new_disclosure_is_not_silently_ignored(self):
        new_dir, old_dir = ROOT/'new-sec',ROOT/'old-sec'
        item = {'http_status':200,'sha256':'hash','retrieved_at_utc':'2026-11-21T00:00:00+00:00'}
        empty = {'filings':{'recent':{'accessionNumber':[],'filingDate':[],'form':[],'primaryDocument':[]}}}
        amended = {'filings':{'recent':{'accessionNumber':['new'],'filingDate':['2026-11-18'],'form':['8-K'],'primaryDocument':['8k.htm']}}}
        files = {new_dir/'_manifest.json':{'files':{f'snap/2026-11-20/INTC_{k}.json':item for k in ('companyfacts','submissions')}},
            new_dir/'INTC_submissions.json':amended,old_dir/'INTC_submissions.json':empty,
            new_dir/'INTC_companyfacts.json':{'facts':{}},old_dir/'INTC_companyfacts.json':{'facts':{}}}
        with patch('valuation.six_weekly.disclosures.load',side_effect=lambda p:files[p]), patch('valuation.six_weekly.disclosures.digest',return_value='hash'):
            with self.assertRaisesRegex(ValueError,'Unreviewed new disclosure'):
                audit_sec(ROOT,new_dir,old_dir,('INTC',),'2026-11-20',{})

    def test_fresh_risk_requires_same_premium_rule(self):
        _,_,s,_,_=self.fixture()
        snapshot=ROOT/'synthetic-snapshot.csv'
        risk=ROOT/'synthetic-risk.csv'
        s['TSM'].update(price_local_date='2026-11-20',price_local=2000.,fx_local_per_usd=32.,price_local_usd_per_unit=312.5)
        sr=[dict(ticker=t,**row) for t,row in s.items()]
        rr=[dict(ticker=t,r_10y=.04,erp=.05,beta_raw=1.,wacc_blume=.09) for t in s]
        manifest={'asof':'2026-11-20','inputs_sha256':{str(snapshot.relative_to(ROOT)):'hash'},
                  'outputs_sha256':{str(risk.relative_to(ROOT)):'hash'}}
        with patch('valuation.six_weekly.run.csv_rows',side_effect=lambda p:sr if p==snapshot else rr), patch('valuation.six_weekly.run.load',return_value=manifest), patch('valuation.six_weekly.run.digest',return_value='hash'):
            self.assertEqual(len(validate_market_inputs(snapshot,risk,'2026-11-20')[0]),6)
            rr[0]['erp']=.04
            with self.assertRaisesRegex(ValueError,'Unapproved equity-risk-premium'):
                validate_market_inputs(snapshot,risk,'2026-11-20')

    def test_stale_snapshot_fails_before_risk_or_sec(self):
        with self.assertRaisesRegex(ValueError,'Stale snapshot'):
            validate_market_inputs(ROOT/'data/cc14/valuation/snapshot.csv',ROOT/'research/cc14/sell/recheck/method/v3_beta.csv','1900-01-01')


if __name__ == '__main__':
    unittest.main()
