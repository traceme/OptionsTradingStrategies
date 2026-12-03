from copy import deepcopy
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from valuation.six_review import model as M


class TestModel(unittest.TestCase):
    def setUp(self):
        self.f={'revenue_ttm_bn':10.,'revenue_ntm_bn':12.,'comparison_price':50.,
                'capital':{'shares_bn':1.,'fixed_claims_bn':2.,'nonoperating_assets_bn':3.,
                           'convertibles':[],'warrants':[]}}
        self.a={'discount':.12,'terminal_growth':.03,'terminal_roic':.2,
                'growth_after_first':[.1]*4+[.05]*5,'margin_first':.2,'margin_terminal':.25,
                'margin_reach_year':5,'tax_rate':.2,'reinvestment_mode':'sales_capital','sales_capital':3.,
                'multiple_exit_year':3,'exit_ebit_multiple':18.}

    def test_simple_equity_bridge(self):
        self.assertAlmostEqual(M.solve_equity(102.,self.f['capital']),100.)
        self.assertEqual(M.solve_equity(1.,self.f['capital']),0.)

    def test_convertible_no_double_count(self):
        c={'shares_bn':1.,'fixed_claims_bn':0.,'convertibles':[{'principal_bn':2.,'strike':10.}]}
        self.assertAlmostEqual(M.solve_equity(7.,c),5.)
        self.assertAlmostEqual(M.solve_equity(24.,c),20.)
        self.assertAlmostEqual(M.capital_claims(10.,c),12.)

    def test_capped_call(self):
        c={'shares_bn':1.,'fixed_claims_bn':0.,'convertibles':[{'principal_bn':2.,'strike':10.,'call_cap':20.}]}
        self.assertAlmostEqual(M.capital_claims(15.,c),17.)
        self.assertAlmostEqual(M.capital_claims(30.,c),34.)
        self.assertAlmostEqual(M.solve_equity(34.,c),30.)

    def test_warrants_cash_exercise(self):
        c={'shares_bn':1.,'fixed_claims_bn':0.,'warrants':[{'shares_bn':.1,'strike':10.}]}
        self.assertAlmostEqual(M.capital_claims(20.,c),21.)
        self.assertAlmostEqual(M.solve_equity(21.,c),20.)

    def test_price_does_not_set_value(self):
        r,_=M.project(self.f,self.a)
        f=deepcopy(self.f);f['comparison_price']=9999.
        s,_=M.project(f,self.a)
        self.assertEqual(r,s)

    def test_first_cash_flow_and_terminal(self):
        r,cf=M.project(self.f,self.a)
        self.assertAlmostEqual(cf[0]['fcff_bn'],12*.2*.8-2/3)
        self.assertAlmostEqual(r['terminal_reinvestment_bn']/r['terminal_nopat_bn'],.03/.2)
        self.assertAlmostEqual(r['enterprise_value_bn'],sum(x['pv_bn'] for x in cf)+r['pv_terminal_bn'])

    def test_sensitivity_direction(self):
        base,_=M.project(self.f,self.a)
        for change in [{'discount':.15},{'sales_capital':2.},{'margin_terminal':.2},{'terminal_roic':.15}]:
            a={**self.a,**change};r,_=M.project(self.f,a)
            self.assertLess(r['fair'],base['fair'],change)

    def test_explicit_reinvestment(self):
        a={**self.a,'reinvestment_mode':'explicit','capex_first':.15,'capex_terminal':.15,
           'da_first':.08,'da_terminal':.08,'nwc_fraction':.1,'capital_reach_year':5}
        _,cf=M.project(self.f,a)
        self.assertAlmostEqual(cf[0]['reinvestment_bn'],12*(.15-.08)+2*.1)

    def test_losses_are_not_tax_credits(self):
        a={**self.a,'margin_first':-.2}
        _,cf=M.project(self.f,a)
        self.assertEqual(cf[0]['tax_bn'],0.)
        self.assertLess(cf[0]['fcff_bn'],0.)

    def test_loss_offset_limits(self):
        a={**self.a,'loss_carryforward_bn':100.,'loss_use_fraction':0.}
        _,cf=M.project(self.f,a)
        self.assertAlmostEqual(cf[0]['tax_bn'],12*.2*.2)
        a['loss_use_fraction']=.8
        _,cf=M.project(self.f,a)
        self.assertAlmostEqual(cf[0]['tax_bn'],12*.2*.2*.2)

    def test_independent_piecewise_solver(self):
        from valuation.six_review.verify import equity
        c={'shares_bn':1.,'fixed_claims_bn':2.,'nonoperating_assets_bn':3.,
           'convertibles':[{'principal_bn':2.,'strike':10.,'call_cap':20.}],
           'warrants':[{'shares_bn':.3,'strike':15.}]}
        for price in [0.,5.,10.,15.,20.,100.]:
            assets=M.capital_claims(price,c)
            self.assertAlmostEqual(equity(assets-3.,c),price)

    def test_personalis_sbc_definition(self):
        from valuation.six_review.analyze import target_value
        f={'years':[2026,2027,2028],'rows':{'Unlevered Free Cash Flow':[0]}}
        f['rows']={'Unlevered Free Cash Flow':{'2026':0.,'2027':20.,'2028':30.},
                   '(Plus): SBC':{'2026':0.,'2027':5.,'2028':7.}}
        v,cf,_=target_value(f,.12,.03)
        self.assertAlmostEqual(cf[0]['economic_fcf_bn'],.015)
        f['rows'].pop('(Plus): SBC')
        w,_,_=target_value(f,.12,.03)
        self.assertGreater(w,v)

    def test_invalid_terminal(self):
        with self.assertRaises(ValueError):M.project(self.f,{**self.a,'terminal_growth':.12})

    def test_merged_exchange_and_claims(self):
        first,second=deepcopy(self.f),deepcopy(self.f)
        p,q=M.merged_pair(first,second,40.,60.,4.5,1.,2.)
        self.assertAlmostEqual(q,4.5*p)
        self.assertAlmostEqual(M.capital_claims(p,first['capital'])+M.capital_claims(q,second['capital']),105.)


if __name__=='__main__':unittest.main()
