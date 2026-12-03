"""为本次新专项生成来源/产物指纹，不修改项目冻结输入或CURRENT。"""
from pathlib import Path
import json
import hashlib
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/valuation/six_review_2026-11-14'


def main():
    files=list((ROOT/'src/valuation/six_review').glob('*.py'))
    files += [p for p in OUT.iterdir() if p.is_file() and p.name not in {
        'manifest.json','verification_checks.csv','V_status_six_review.json'}]
    result={'asof':'2026-11-13','scope':'仅本次新专项，非项目冻结输入清单',
            'sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}}
    (OUT/'manifest.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print('six-review manifest files:',len(files))


if __name__=='__main__':main()
