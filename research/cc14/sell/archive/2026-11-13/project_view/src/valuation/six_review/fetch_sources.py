"""仅补专项缺少的官方原文；不改既有 SEC 存档或冻结输入。"""
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'src'))
from cc_overvalued.options import sec_client as SC


def main():
    SC.RAW = ROOT/'data/valuation/six_review_2026-11-14/intc_release'
    SC.MANIFEST = SC.RAW/'manifest.json'
    c = SC.SecClient()
    url = 'https://www.sec.gov/Archives/edgar/data/50863/000005086326000188/q326earningsrelease.htm'
    c.fetch(url, 'q326earningsrelease.htm')
    c.save_manifest()
    print('saved:', (SC.RAW/'q326earningsrelease.htm').relative_to(ROOT))
    SC.RAW = ROOT/'data/valuation/six_review_2026-11-14/lite_merger_agreement'
    SC.MANIFEST = SC.RAW/'manifest.json'
    c = SC.SecClient()
    url = 'https://www.sec.gov/Archives/edgar/data/1633978/000119312526442758/d163169dex21.htm'
    c.fetch(url, 'd163169dex21.htm')
    c.save_manifest()
    print('saved:', (SC.RAW/'d163169dex21.htm').relative_to(ROOT))


if __name__ == '__main__':
    main()
