"""V2 周更回归：主规格可在毛利率/营业利润率之间切换，复核不得锁死前者。"""
from pathlib import Path
import sys
import unittest
import numpy as np
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell.recheck import method as M


class PrimaryMarginTests(unittest.TestCase):
    def test_both_primary_specs_reproduce(self):
        snapshot=M.V.load_snapshot();frame=M.v2_frame(snapshot)
        for margin in ('gross_margin_ttm','op_margin_ttm'):
            idx,X,y,_,_=M.V.v2_design(snapshot,margin)
            expected=M.V.ols(X,y,['ln1p_ntm_growth',margin])['resid']
            regression=pd.DataFrame({'primary_spec':margin,'resid':expected},index=idx)
            fit=M.fit_resid(frame,'y',['x_g',M.primary_margin(regression)])
            np.testing.assert_allclose(fit['resid'].reindex(idx),expected,atol=1e-9)
    def test_current_published_baseline(self):
        data=M.load_inputs();margin=M.primary_margin(data['R'])
        fit=M.fit_resid(M.v2_frame(data['s']),'y',['x_g',margin])
        np.testing.assert_allclose(fit['resid'].reindex(data['R'].index),data['R'].resid,atol=1e-9)
    def test_ambiguous_baseline_fails_closed(self):
        for values in ([],['gross_margin_ttm','op_margin_ttm'],['unknown']):
            with self.assertRaises(ValueError):M.primary_margin(pd.DataFrame({'primary_spec':values}))


if __name__=='__main__':unittest.main()
