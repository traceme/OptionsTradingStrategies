"""最终周更卡的边界回归；合成数据不写入研究目录。"""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import weekly_card as W
from cc14.sell.verify_weekly_card import round_up


class WeeklyCardTests(unittest.TestCase):
    def test_no_candidate_no_options(self):
        self.assertEqual(W.select('TEST',{'candidate':False},None,None,None,None)[0],[])
    def test_unpriced_transaction_blocks_before_selection(self):
        gate=dict(block_new_calls=True,reason='待完成的资本桥')
        row=dict(candidate=True,execution_block_reason=gate['reason'],execution_gate=gate)
        with patch.object(W.P,'candidates',side_effect=AssertionError('Blocked before selecting')):
            legs,reason,audit=W.select('TEM',row,None,None,None,None)
        self.assertEqual(legs,[]);self.assertIn('事件后重算',reason)
        self.assertEqual(audit['execution_gate'],gate)

    def test_generic_plan_uses_same_transaction_gate(self):
        gate=dict(block_new_calls=True,reason='资本桥待核')
        inputs=dict(surf={'TEM':pd.DataFrame()},pos=pd.DataFrame({'shares_13f':[1000]},index=['TEM']),
                    comp=pd.DataFrame(index=['TEM']),execution_gates={'TEM':gate})
        with patch.object(W.P,'fair_of',return_value={'verdict':'偏贵','src':'test'}), \
             patch.object(W.P,'candidates',return_value=pd.DataFrame()), \
             patch.object(W.P,'expiry_review',return_value={}), \
             patch.object(W.P,'legs_alloc',side_effect=AssertionError('Blocked before allocation')):
            rows,prices,audit=W.P.recommend('TEM',inputs,100,'test',W.P.SCEN_MAIN,.04)
        self.assertEqual(prices,[]);self.assertNotEqual(rows[0]['status'],'推荐')
        self.assertEqual(audit['execution_gate'],gate)

    def test_no_covered_position_no_options(self):
        result=W.select('TEST',{'candidate':True},None,SimpleNamespace(shares_13f=0),None,None)
        self.assertEqual(result[0],[])
    def test_ten_percent_threshold(self):
        self.assertEqual(W.verdict(110,100),'偏贵')
        self.assertEqual(W.verdict(100,100),'合理')
        self.assertEqual(W.verdict(89,100),'偏便宜')
    def test_tick_boundary(self):
        self.assertEqual(round_up(2.991,'penny'),3.)
        self.assertEqual(round_up(3.001,'penny'),3.05)
        self.assertEqual(round_up(2.971,'nonpenny'),3.)
        self.assertEqual(round_up(3.001,'nonpenny'),3.1)
    def test_both_nonexpensive_does_not_claim_disagreement(self):
        summary=[]
        for t in W.SD.TICKERS18:
            summary.append(dict(ticker=t,quote_price=50,comparison_price=50,dcf=100,earnings=150,dcf_class='偏便宜',
                earnings_class='偏便宜',candidate=False,gate=165,fair=100,over=-.5,verdict='偏便宜',method='test',
                status='不满足本卡估值筛选',lots20=0,lots30=0,shares_13f=1000,next_earnings='2027-02-01',earnings_status='估计',cover20=0,
                assessment='条件性偏低',research_group=W.A.DIRECTION,reason='合成测试条件'))
        cards,others,legend=W.card_data(summary,[])
        self.assertEqual(len(cards)+len(others),18)
        self.assertFalse(any('方法有分歧' in s for c in cards for group in ['box','contract','notes','act'] for s in c[group]))
        self.assertTrue(all(c['status']=='先观察' for c in cards))
    def test_single_other_category_uses_both_columns(self):
        others=pd.DataFrame([dict(ticker=f'T{i}',price=50,fair=100,over=-.5,verdict='偏便宜') for i in range(12)])
        page,_=W.C.document([],others,[])
        doc=W.BeautifulSoup(W.balance_others(page),'html.parser')
        self.assertEqual([len(g.select('tbody tr')) for g in doc.select('.others .grp')],[6,6])
        self.assertIn('估值合理：无',doc.select_one('.others .ttl').get_text())
        self.assertEqual([tr.select_one('td').get_text() for tr in doc.select('.others tbody tr')],list(others.ticker))

    def test_empty_eligible_pool_is_explicit(self):
        with patch.object(W.P,'candidates',return_value=pd.DataFrame()):
            legs,reason,_=W.select('TEST',{'candidate':True,'gate':60},pd.DataFrame(),SimpleNamespace(shares_13f=1000),None,.04)
        self.assertEqual(legs,[]);self.assertIn('没有满足',reason)


if __name__=='__main__':unittest.main()
