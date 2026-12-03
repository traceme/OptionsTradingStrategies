"""修订卡的来源、分组、合约不变及封存保护回归。"""
from pathlib import Path
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import patch
from bs4 import BeautifulSoup
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('reassessed_card',HERE/'reassessed_card.py')
B=importlib.util.module_from_spec(spec);spec.loader.exec_module(B)

class ReassessedCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page,cls.lines,cls.others=B.compose()
        cls.doc=BeautifulSoup(cls.page,'html.parser')
    def test_all_eighteen_once(self):
        names=[n['data-ticker'] for n in self.doc.select('[data-ticker]')]+[r['ticker'] for r in self.others]
        self.assertEqual(len(names),18);self.assertEqual(len(set(names)),18)
    def test_contracts_unchanged(self):
        old=BeautifulSoup(B.SOURCE.read_text(),'html.parser')
        for n in old.select('[data-ticker]'):
            new=self.doc.find(attrs={'data-ticker':n['data-ticker']})
            for block in ('contract','act','notes'):
                self.assertEqual(str(n.find(attrs={'data-block':block})),str(new.find(attrs={'data-block':block})))
    def test_no_target_price_for_unfitted_models(self):
        for t in ('HBM','CBRS'):
            cells=self.doc.find(attrs={'data-review-ticker':t}).select('td')
            self.assertEqual(len(cells),3);self.assertIn('不确认低估',cells[-1].get_text())
    def test_source_drift_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'input').write_text('changed')
            m=root/'manifest.json';m.write_text(json.dumps({'inputs':{'input':'wrong-hash'},'code':{},'outputs':{}}))
            with patch.object(B,'ROOT',root),self.assertRaisesRegex(ValueError,'来源已漂移'):B.validate_manifest(m)
    def test_duplicate_group_rejected(self):
        groups=[(label,list(names)) for label,names in B.GROUPS];groups[0][1].append('NVDA')
        with patch.object(B,'GROUPS',groups),self.assertRaisesRegex(ValueError,'分组重复'):B.compose()
    def test_sealed_card_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);status=root/'V_status_reassessed_card.json';status.write_text('{"status":"passed"}')
            with patch.object(B,'OUT',root),patch.object(B,'compose') as compose,self.assertRaisesRegex(SystemExit,'封存'):B.build()
            compose.assert_not_called();self.assertEqual(status.read_text(),'{"status":"passed"}')
    def test_quote_dates_and_research_sizing_disclosed(self):
        text=self.doc.get_text(' ',strip=True)
        for phrase in ('2026-11-20','2026-11-21','2026-11-22','本次未重抓','无逐档买卖报时','距到期天数按行情日','参考股数不是执行账户'):
            self.assertIn(phrase,text)

if __name__=='__main__':unittest.main()
