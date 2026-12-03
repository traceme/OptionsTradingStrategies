"""复核分类、模型分歧、封存保护和行情时间的回归测试。"""
from pathlib import Path
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import patch
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('reassessment_build',HERE/'build.py')
B=importlib.util.module_from_spec(spec);spec.loader.exec_module(B)

class ReassessmentTests(unittest.TestCase):
    def test_exact_thresholds(self):
        self.assertEqual(B.band(110,100),'偏贵')
        self.assertEqual(B.band(90,100),'偏低')
        self.assertEqual(B.band(109.99,100),'合理')
        self.assertEqual(B.band(90.01,100),'合理')
        with self.assertRaises(ValueError):B.band(100,0)
    def test_no_automatic_cheap_claim_for_model_mismatch(self):
        for t in ('HBM','CBRS'):
            self.assertIn('不确认低估',B.ASSESS[t][0])
        self.assertEqual(B.ASSESS['INTC'][0],'仍偏贵')
        self.assertEqual(B.ASSESS['TEM'][0],'仍偏贵')
    def test_passed_report_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);(out/'manifest.json').write_text('{}')
            (out/'V_status_reassessment.json').write_text('{"status":"passed"}')
            with patch.object(B,'OUT',out),self.assertRaisesRegex(SystemExit,'封存'):B.build()
            self.assertEqual((out/'manifest.json').read_text(),'{}')
    def test_copied_input_drift_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source.csv';source.write_text('first')
            with patch.object(B,'OUT',root/'report'),patch.object(B,'ROOT',root):
                B.copy_input('copy.csv',source,{})
                source.write_text('changed')
                with self.assertRaisesRegex(ValueError,'拒绝改写'):B.copy_input('copy.csv',source,{})
    def test_all_public_quotes_are_closed_same_session(self):
        rows=json.loads((B.DATA/'raw/stockanalysis/quotes.json').read_text())
        self.assertEqual({r['ticker'] for r in rows},set(B.ORDER))
        for r in rows:
            self.assertEqual(r['http_status'],200)
            self.assertEqual(r['payload']['data']['ms'],'closed')
            self.assertEqual(r['payload']['data']['u'],'Nov 20, 2026, 4:00 PM EST')

if __name__=='__main__':unittest.main()
