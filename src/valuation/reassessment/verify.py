"""独立核查本次下跌后估值复核；不导入生产脚本，不写任何历史输入。"""
from pathlib import Path
import hashlib
import json
import math
import sys
import numpy as np
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/valuation/reassessment_2026-11-22'
DATA=ROOT/'data/valuation/reassessment_2026-11-22'
TICKERS=set('TSM NVDA GOOGL MU INTC CRWV NBIS LITE CBRS HBM BE TEM AXTI FORM WDC ENTG MRVL MXL'.split())
SIX=set('INTC BE TEM MRVL LITE TSM'.split())
FAMILY={'peer':['F1_v2','F6_grp_evs','F7_grp_pe','F8_ebitda_reg'],'dcf':['F2_v3_clip','F3_v3_yf'],
        'analyst':['F4_pt_mean','F5_pt_median'],'history':['F9_hist_evs','F10_hist_pe']}

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def classify(p,f):
    ratio=p/f
    return '偏贵' if ratio>=1.1-1e-12 else '偏低' if ratio<=.9+1e-12 else '合理'
def main():
    checks=[]
    def ck(key,ok,detail=''):checks.append(dict(check=key,passed=bool(ok),detail=str(detail)))
    def eq(key,a,b):ck(key,math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-7),f'{a} / {b}')
    man=json.loads((OUT/'manifest.json').read_text());asof=man['asof']
    for group in ('inputs','code','outputs'):
        for rel,h in man[group].items():ck(group+':'+rel,(ROOT/rel).is_file() and sha(ROOT/rel)==h)
    for name,record in man['provenance'].items():ck('copied:'+name,sha(OUT/'inputs'/name)==record['sha256'])
    S=pd.read_csv(OUT/'summary.csv').set_index('ticker');B=pd.read_csv(OUT/'inputs/user_band.csv').set_index('ticker')
    D=pd.read_csv(OUT/'inputs/dual.csv').set_index('ticker');F=pd.read_csv(OUT/'inputs/fair_values.csv')
    R=pd.read_csv(OUT/'inputs/recheck.csv').set_index('ticker');O=pd.read_csv(OUT/'inputs/previous_user_band.csv').set_index('ticker')
    methods=pd.read_csv(OUT/'method_readings.csv');families=pd.read_csv(OUT/'family_sensitivity.csv').set_index('ticker')
    rawquotes=json.loads((DATA/'raw/stockanalysis/quotes.json').read_text());quotes={x['ticker']:x for x in rawquotes}
    fresh=json.loads((DATA/'freshness.json').read_text());fresh={x['ticker']:x for x in fresh['companies']}
    ck('unique universe',set(S.index)==TICKERS and S.index.is_unique and set(quotes)==TICKERS and len(rawquotes)==len(TICKERS))
    ck('source universe',set(fresh)==TICKERS);ck('dated report',S['asof'].eq(asof).all())
    for t,r in S.iterrows():
        q=quotes[t]['payload']['data'];b=B.loc[t]
        ck(t+'.quote status',quotes[t]['http_status']==200 and quotes[t]['payload']['status']==200 and q['ms']=='closed')
        ck(t+'.quote date',q['u']=='Nov 20, 2026, 4:00 PM EST')
        eq(t+'.quote',r.quote_price,q['p']);eq(t+'.prior close match',r.quote_price,b.price_quote)
        eq(t+'.weekly move',r.change_since_1113,r.quote_price/O.loc[t,'price_quote']-1)
        old=ROOT/f'data/cc14/valuation/raw/sec/snap/{asof}'
        nsub=json.loads((DATA/f'raw/sec/{t}_submissions.json').read_text())
        osub=json.loads((old/f'{t}_submissions.json').read_text())
        known=set(osub['filings']['recent']['accessionNumber'])
        added=set(nsub['filings']['recent']['accessionNumber'])-known
        ck(t+'.no new filings independently checked',not added and fresh[t]['new_filings']==[])
        nf=json.loads((DATA/f'raw/sec/{t}_companyfacts.json').read_text())['facts']
        of=json.loads((old/f'{t}_companyfacts.json').read_text())['facts']
        ck(t+'.facts equality',nf==of and fresh[t]['facts_unchanged'] is True)
        if t in SIX:
            for k in ('comparison_price','dcf','earnings'):eq(t+'.'+k,r[k],D.loc[t,k])
            ck(t+'.dual classes',r.mechanical_class==classify(r.comparison_price,r.dcf)+'／'+classify(r.comparison_price,r.earnings))
            ck(t+'.no averaged value',pd.isna(r.adopted_fair))
        else:
            eq(t+'.comparison price',r.comparison_price,b.price_val);eq(t+'.reference value',r.adopted_fair,b.fair_mid)
            eq(t+'.premium',r.adopted_over,r.comparison_price/r.adopted_fair-1)
            ck(t+'.mechanical class',r.mechanical_class==classify(r.comparison_price,r.adopted_fair))
            if t in ('NBIS','CRWV'):
                ck(t+'.special kept',b.source==t+'专项' and t not in families.index)
            else:
                ff=families.loc[t];expected={}
                for fam,estimators in FAMILY.items():
                    source=F[(F.ticker==t)&F.estimator.isin(estimators)&F.in_pool.astype(bool)&F.fair.notna()]
                    values=list(source.fair*r.comparison_price/source.price_cmp)
                    expected[fam]=float(np.median(values)) if values else np.nan
                    if t in ('FORM','ENTG') and fam=='dcf':expected[fam]=R.loc[t,'fam_mktdcf_fair']
                    if values:eq(t+'.family.'+fam,ff[fam],expected[fam])
                    else:ck(t+'.family missing.'+fam,pd.isna(ff[fam]))
                vals=[expected[fam] for fam in ('peer','dcf','history') if math.isfinite(expected[fam])]
                eq(t+'.without analyst',ff.without_analyst,float(np.median(vals)))
                ck(t+'.without analyst class',ff.without_analyst_class==classify(r.comparison_price,ff.without_analyst))
                eq(t+'.adopted median',r.adopted_fair,float(np.median([x for x in expected.values() if math.isfinite(x)])))
    for i,x in enumerate(methods.itertuples()):
        r=S.loc[x.ticker];eq(str(i)+'.method premium',x.over,r.comparison_price/x.fair-1)
        ck(str(i)+'.method class',x.classification==classify(r.comparison_price,x.fair))
        if x.ticker in SIX:
            key='dcf' if x.method=='专项现金流法' else 'earnings';eq(str(i)+'.dual source',x.fair,r[key])
        elif x.ticker in ('NBIS','CRWV'):eq(str(i)+'.special source',x.fair,r.adopted_fair)
        else:
            z=F[(F.ticker==x.ticker)&F.label.eq(x.method)]
            ck(str(i)+'.unique estimator',len(z)==1)
            a=z.iloc[0];eq(str(i)+'.source reading',x.fair,a.fair*r.comparison_price/a.price_cmp)
    doc=(OUT/'REPORT.md').read_text();lines=pd.read_csv(OUT/'display_lines.csv')
    for i,x in enumerate(lines.text):ck('text:'+str(i),x in doc)
    ck('no universal cheap claim','不是全部进入合理或偏低区间' in doc)
    ck('scope honest','不是声称已为所有公司重新建立' in doc and '未穷尽重扫公司新闻' in doc)
    ck('source distinction','一成半分类标签' in doc and '不是新估值模型' in doc)
    bad=[r for r in checks if not r['passed']]
    pd.DataFrame(checks).to_csv(OUT/'verification_checks.csv',index=False)
    status={'status':'failed' if bad else 'passed','checks':len(checks),'failed':bad}
    (OUT/'V_status_reassessment.json').write_text(json.dumps(status,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(status,ensure_ascii=False,indent=2));return bool(bad)

if __name__=='__main__':sys.exit(main())
