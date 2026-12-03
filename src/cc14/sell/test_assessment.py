"""本期研究判断的合成边界回归，不用测试数值替代市场数据。"""
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import assessment as A

class AssessmentTests(unittest.TestCase):
    def test_exact_thresholds(self):
        for p,expected in ((110,'偏贵'),(109.99,'合理'),(90,'偏低'),(90.01,'合理')):
            self.assertEqual(A.band(p,100),expected)
    def test_nonpositive_input_rejected(self):
        for fair in (0,-1,float('nan')):
            with self.assertRaises(ValueError):A.band(100,fair)
    def test_two_methods_not_averaged(self):
        self.assertIn('分歧',A.assess('INTC',100,dcf=60,earnings=180)['assessment'])
        self.assertEqual(A.assess('INTC',100,dcf=60,earnings=80)['assessment'],'两法均偏贵')
    def test_unfitted_models_not_called_cheap(self):
        for ticker in ('HBM','CBRS'):
            r=A.assess(ticker,50,adopted=100,families=dict(peer=100,dcf=100,hist=100,analyst=100))
            self.assertIn('不确认低估',r['assessment']);self.assertEqual(r['mechanical_class'],'偏低')
    def test_dcf_disagreement_blocks_stronger_label(self):
        r=A.assess('NVDA',100,adopted=150,families=dict(peer=150,dcf=60,hist=150,analyst=180))
        self.assertNotIn('证据相对较强',r['assessment']);self.assertIn('分歧',r['assessment'])
    def test_analyst_sensitivity_is_not_new_adopted_value(self):
        r=A.assess('GOOGL',100,adopted=130,families=dict(peer=100,dcf=100,hist=100,analyst=180))
        self.assertEqual(r['mechanical_class'],'偏低');self.assertEqual(r['without_analyst_fair'],100)
        self.assertEqual(r['assessment'],'合理至条件性偏低')
    def test_special_model_stays_conditional(self):
        r=A.assess('NBIS',50,adopted=100)
        self.assertIn('专项',r['assessment']);self.assertIn('条件性',r['assessment'])
    def test_reviewed_historical_gap_stays_explicit(self):
        for t in ('WDC','CBRS'):
            r=A.assess(t,100,adopted=150,families=dict(peer=200,dcf=80,hist=float('nan'),analyst=180))
            self.assertEqual(r['without_analyst_fair'],140)
            self.assertIn('历史家族不可用',r['reason'])
            self.assertNotIn('证据相对较强',r['assessment'])
        with self.assertRaises(ValueError):
            A.assess('WDC',100,adopted=150,families=dict(peer=200,analyst=180))

    def test_missing_family_fails_closed(self):
        with self.assertRaises(ValueError):A.assess('NVDA',50,adopted=100,families={'dcf':100})

if __name__=='__main__':unittest.main()
