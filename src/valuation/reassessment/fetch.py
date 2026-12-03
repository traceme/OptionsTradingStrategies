"""本次估值复核的新来源检查；只写新目录，绝不改写已封存周更输入。"""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import hashlib
import json
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import data as SD
from cc_overvalued.options import sec_client as SC
DATE='2026-11-22'
OUT=ROOT/f'data/valuation/reassessment_{DATE}'
OLD=ROOT/'data/cc14/valuation/raw/sec/snap'/str(SD.ASOF.date())
TICKERS=SD.TICKERS18

def digest(data):return hashlib.sha256(data).hexdigest()
def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':')).encode()

def quotes():
    out=OUT/'raw/stockanalysis/quotes.json';out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():
        print('cached',out.relative_to(ROOT));return
    # 浏览器已按技能指引单独打开；只读取公开报价，不使用登录或代理。
    js='''(async()=>{const result=[];for(const t of TICKERS){
      const url='https://stockanalysis.com/api/quotes/s/'+t;
      const captured_at_utc=new Date().toISOString();
      const response=await fetch(url);const payload=await response.json();
      result.push({ticker:t,url,captured_at_utc,http_status:response.status,payload});
      if(!response.ok)break;
      await new Promise(resolve=>setTimeout(resolve,1100));
    }return JSON.stringify(result)})()'''.replace('TICKERS',json.dumps(TICKERS))
    proc=subprocess.run(['browser-act','--session','valuation-20261122','eval',js],capture_output=True,text=True,timeout=180,check=True)
    rows=json.loads(proc.stdout)
    if not isinstance(rows,list):raise ValueError('Unexpected browser output')
    out.write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
    print('quotes recorded',len(rows),out.relative_to(ROOT))

def sec():
    SC.RAW=OUT/'raw/sec';SC.MANIFEST=SC.RAW/'manifest.json';SC.MIN_INTERVAL=.5
    client=SC.SecClient();rows=[]
    for t in TICKERS:
        old_sub=json.loads((OLD/f'{t}_submissions.json').read_text())
        old_facts=json.loads((OLD/f'{t}_companyfacts.json').read_text())
        cik=int(old_sub['cik']);result={'ticker':t,'comparison_date':str(SD.ASOF.date())}
        for kind,url in [('submissions',f'https://data.sec.gov/submissions/CIK{cik:010d}.json'),
                         ('companyfacts',f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json')]:
            name=f'{t}_{kind}.json'
            # 已登记的访问拒绝不重复尝试；缺数据明确报告，不能冒充检查完成。
            prior=client.manifest['files'].get(name,{})
            if prior.get('error'):
                result[kind+'_error']=prior['error'];continue
            try:
                fresh=json.loads(client.fetch(url,name))
            except Exception as exc:
                result[kind+'_error']=str(exc);continue
            if kind=='submissions':
                known=set(old_sub['filings']['recent']['accessionNumber'])
                recent=fresh['filings']['recent'];keys=list(recent)
                additions=[{k:recent[k][i] for k in keys} for i,acc in enumerate(recent['accessionNumber']) if acc not in known]
                result['new_filings']=additions
            else:
                result['facts_unchanged']=canonical(fresh['facts'])==canonical(old_facts['facts'])
                result['old_facts_sha256']=digest(canonical(old_facts['facts']))
                result['new_facts_sha256']=digest(canonical(fresh['facts']))
        rows.append(result)
        print(t,'new filings',len(result.get('new_filings',[])),'facts unchanged',result.get('facts_unchanged'),flush=True)
    client.save_manifest()
    (OUT/'freshness.json').write_text(json.dumps({'checked_at_utc':datetime.now(timezone.utc).isoformat(),'baseline_asof':str(SD.ASOF.date()),'companies':rows},ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('target',choices=['quotes','sec']);a=p.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    if a.target=='quotes':quotes()
    else:sec()
