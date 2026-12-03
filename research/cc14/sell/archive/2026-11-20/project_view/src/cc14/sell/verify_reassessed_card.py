"""独立核查估值复核修订卡；不调用生成器，保留原卡的逐档期权核查。"""
from pathlib import Path
import hashlib
import json
import re
import pandas as pd
from bs4 import BeautifulSoup
from PIL import Image
ROOT=Path(__file__).resolve().parents[3]
ASOF='2026-11-20';DATE='2026-11-22'
CARDS=ROOT/'research/cc14/sell/cards';BASE=CARDS/f'weekly_{ASOF}'
OUT=CARDS/f'reassessed_{DATE}';REVIEW=ROOT/f'research/valuation/reassessment_{DATE}'
STEM=f'cards_{ASOF}-r2'

def verify():
    checks=[]
    def ck(name,ok):checks.append(dict(check=name,passed=bool(ok)))
    for manifest in (BASE/'run_manifest.json',REVIEW/'manifest.json',OUT/'run_manifest.json'):
        m=json.loads(manifest.read_text())
        for group in ('inputs','code','outputs'):
            for rel,h in m[group].items():
                p=ROOT/rel
                ck(f'{manifest.parent.name}.{group}.{rel}',p.exists() and hashlib.sha256(p.read_bytes()).hexdigest()==h)
    for path in (BASE/'V_status_weekly_card.json',REVIEW/'V_status_reassessment.json'):
        ck(path.name,json.loads(path.read_text())['status']=='passed')
    old=BeautifulSoup((CARDS/f'cards_{ASOF}-final.html').read_text(),'html.parser')
    doc=BeautifulSoup((CARDS/f'{STEM}.html').read_text(),'html.parser')
    review=pd.read_csv(REVIEW/'summary.csv').set_index('ticker')
    cards=json.loads((BASE/'cards_data.json').read_text())
    heads=doc.select('[data-ticker]');rows=doc.select('[data-review-ticker]')
    tickers=[n['data-ticker'] for n in heads]+[n['data-review-ticker'] for n in rows]
    ck('all eighteen exactly once',len(tickers)==len(set(tickers))==18 and set(tickers)==set(review.index))
    ck('review dates',review['asof'].eq(ASOF).all())
    ck('six featured cards',len(heads)==6)
    for card in cards:
        t=card['ticker'];before=old.find(attrs={'data-ticker':t});after=doc.find(attrs={'data-ticker':t})
        ck(t+'.status and icon unchanged',str(before.select_one('.head'))==str(after.select_one('.head')))
        for block in ('contract','notes','act'):
            ck(t+'.'+block+' unchanged',str(before.find(attrs={'data-block':block}))==str(after.find(attrs={'data-block':block})))
        lines=[n.get_text('',strip=True) for n in after.select('[data-block="box"] > div')]
        ck(t+'.original valuation retained',lines[:-1]==card['box'])
        ck(t+'.assessment',lines[-1]=='最新估值判断：'+review.loc[t,'assessment'])
        ck(t+'.price',lines[0]==f'现价 ${review.loc[t,"quote_price"]:,.2f}')
    table=pd.read_csv(OUT/'other_assessments.csv').set_index('ticker')
    ck('other table rows',len(table)==len(rows)==12 and not table.index.duplicated().any())
    for row in rows:
        t=row['data-review-ticker'];values=[c.get_text('',strip=True) for c in row.select('td')]
        expected=[t,f'{review.loc[t,"quote_price"]:,.2f}',review.loc[t,'assessment']]
        ck(t+'.table source',values==expected)
        ck(t+'.csv source',table.loc[t,'price']==review.loc[t,'quote_price'] and table.loc[t,'assessment']==review.loc[t,'assessment'])
        if t in ('HBM','CBRS'):
            ck(t+'.no implied target',len(values)==3 and '不确认低估' in values[-1])
    methods=pd.read_csv(BASE/'methods.csv')
    titles=doc.select('.method-title');bodies=doc.select('.method-body')
    ck('two methods',len(titles)==len(bodies)==2)
    for i,r in enumerate(methods.itertuples()):
        title=titles[i].get_text();body=bodies[i].get_text()
        ck(f'method.{i}.source',title==r.title and body==r.text)
        ck(f'method.{i}.length',len(title)+len(body)==r.char_count and r.char_count<=r.limit==300)
    text=doc.get_text(' ',strip=True)
    quotes=pd.read_csv(BASE/'contracts.csv')
    dates=set(quotes.snapshot_time.str[:10]);ck('one snapshot date',len(dates)==1)
    ck('snapshot date label',all(d in text for d in dates))
    for label in (DATE,ASOF,'本次未重抓','无逐档买卖报时','开盘必须复核','距到期天数按行情日',
                  '数值门槛未变','不等于全部确认低估','原版保留','模型','实时报价','执行账户','未下单'):
        ck('disclosure.'+label,label in text)
    ck('no old blanket heading','估值偏低 · 12 只' not in text and '估值偏低（12只）' not in text)
    ck('chinese option terminology',not re.search(r'\b(?:IV|Delta|Bid|Ask|DCF)\b|\d+C\b|Δ',text))
    lines=pd.read_csv(OUT/'display_lines.csv').fillna('');readme=(OUT/'README.md').read_text()
    for i,r in enumerate(lines.itertuples()):
        ck(f'readme.{i}',r.text in readme)
        if r.block=='other':
            cells=[n.get_text('',strip=True) for n in doc.find(attrs={'data-review-ticker':r.ticker}).select('td')]
            ck(f'display.{i}',r.text==' ｜ '.join(cells))
        else:ck(f'display.{i}',r.text in doc.get_text('',strip=True))
    ck('all added assessments registered',sum(lines.text.str.startswith('最新估值判断：'))==6)
    ck('all table rows registered',sum(lines.block=='other')==12)
    layout=json.loads((OUT/'layout_check.json').read_text());size=Image.open(CARDS/f'{STEM}.png').size
    ck('layout',not layout['overflow'] and 0<layout['css_height']<4400)
    ck('image dimensions',list(size)==layout['png_size'] and size[0]==3600 and 0<size[1]<=8800)
    palette=json.loads((OUT/'palette_check.json').read_text())
    ck('status contrast',min(palette['status_contrast'].values())>=3)
    ck('text contrast',palette['text_contrast']>=4.5)
    ck('neutral research groups',len(doc.select('.others .grp'))==2 and all(n.get('style')=='--c:#3987e5' for n in doc.select('.others .grp')))
    frame=pd.DataFrame(checks);frame.to_csv(OUT/'verification_checks.csv',index=False)
    failures=frame.loc[~frame.passed,'check'].tolist()
    result=dict(status='failed' if failures else 'passed',checks=len(frame),passed=int(frame.passed.sum()),failures=failures)
    (OUT/'V_status_reassessed_card.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False));return bool(failures)

if __name__=='__main__':raise SystemExit(verify())
