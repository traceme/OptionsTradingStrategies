"""只读核查行动卡修订版；写入自身核查记录，不调用构建或抓取。"""
from pathlib import Path
import csv
import hashlib
import json
import math
import re
import sys
import pandas as pd
from bs4 import BeautifulSoup
from PIL import Image
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import data as SD,plan as P
ASOF='2026-11-13';OUT=ROOT/'research/cc14/sell/cards/revision_2026-11-15'
CARDS=OUT.parent;SELL=CARDS.parent;REVIEW=ROOT/'research/valuation/six_review_2026-11-14'
CHECKS=[]


def check(name,ok,detail=''):CHECKS.append(dict(check=name,passed=bool(ok),detail=str(detail)))
def close(name,x,y):check(name,math.isclose(float(x),float(y),rel_tol=1e-9,abs_tol=1e-8),f'{x} vs {y}')
def yes(x):return str(x).lower() in ('true','1')
def round_up(x,kind):
    tick=(.01 if x<3 else .05) if kind=='penny' else (.05 if x<3 else .10)
    return math.ceil(round(x/tick,10)-1e-9)*tick


def main():
    manifest=json.loads((OUT/'run_manifest.json').read_text())
    check('market date',manifest['asof']==ASOF)
    for kind in ['inputs','code','outputs']:
        for rel,digest in manifest[kind].items():
            p=ROOT/rel;check(kind+':'+rel,p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==digest)
    summary=pd.read_csv(OUT/'summary.csv').set_index('ticker');legs=pd.read_csv(OUT/'contracts.csv')
    val=pd.read_csv(REVIEW/'summary.csv').set_index('ticker');band=pd.read_csv(SELL/'user_band/user_band.csv').set_index('ticker')
    rest=pd.read_csv(OUT/'other_valuations.csv').set_index('ticker')
    pos=pd.read_csv(ROOT/f'data/cc14/refresh/{ASOF}/positions.csv').set_index('ticker')
    candidates=[];pools=[]
    check('six unique names',set(summary.index)==set(val.index) and len(summary)==6)
    check('18 names covered once',len(rest)==12 and set(rest.index).isdisjoint(summary.index) and set(rest.index)|set(summary.index)==set(band.index))
    for t,r in summary.iterrows():
        v=val.loc[t];both=float(v.comparison_price)>=max(float(v.fair_mid),float(v.multiple_fair))*1.1
        check(t+'.candidate',yes(r.candidate)==both)
        for field,source in [('quote_price','quote_price'),('comparison_price','comparison_price'),('dcf','fair_mid'),('earnings','multiple_fair')]:close(t+'.'+field,r[field],v[source])
        close(t+'.gate',r.gate,max(v.fair_mid,v.multiple_fair)*1.1)
        if both:candidates.append(t)
        else:check(t+'.no stale recommendation',not (legs.ticker==t).any() and r.lots20==r.lots30==0)
    check('candidate names',set(candidates)=={'INTC','BE','TEM'})
    check('no duplicate contracts',not legs.contract.duplicated().any())
    SD.use_refresh()
    rate=json.loads((SELL/'options/run_manifest.json').read_text())['params']['r']
    for t in candidates:
        s=pd.read_csv(SELL/'options'/f'surface_{t}.csv',parse_dates=['expiry']);ch=pd.read_parquet(ROOT/f'data/cc14/chains/{ASOF}/{t}.parquet')
        r=summary.loc[t];sh=int(pos.loc[t,'shares_13f']);lo=math.ceil(.2*sh/100-1e-9);hi=math.floor(.3*sh/100+1e-9)
        selected=legs[legs.ticker==t]
        close(t+'.sum20',selected.lots20.sum(),lo);close(t+'.sum30',selected.lots30.sum(),hi)
        close(t+'.cover20',r.cover20,lo*100/sh)
        # 独立重建基础候选条件、两种估值锚与分档集合。
        valid=(s.dte.between(25,70)&s.quote_valid.map(yes)&s.quote_current.map(yes)&(s.bid>=.05)&
               ((s.strike-s.strike.round()).abs()<1e-8)&(s.oi>0)&(s.strike>=s.S-1e-9)&(s.spread_pct<=.5)&
               s.delta.notna()&s.rich_vp_mid.notna()&s.delta.between(.05,.35))
        d=s[valid & (s.strike+s.bid>=float(r.dcf)*1.1-1e-9)];e=s[valid & (s.strike+s.bid>=float(r.earnings)*1.1-1e-9)]
        check(t+'.same method candidate pool',set(d.contract)==set(e.contract))
        pools.extend((t,x) for x in e.contract)
        # 重选使用已测试的原分档函数；报价、模型底线、容量及图文另独立核查。
        allocated=P.legs_alloc(P.candidates(s,r.gate),lo,hi)
        expected={x['row'].contract:(allocated['a20'][i],allocated['a30'][i]) for i,x in enumerate(allocated['legs'])}
        check(t+'.selection',set(expected)==set(selected.contract))
        for x in selected.itertuples():
            key=t+'.'+str(x.strike);raw=s[s.contract==x.contract].iloc[0]
            chain=ch[(ch.option_type=='C')&(ch.expiry.astype(str)==x.expiry)&((ch.strike-x.strike).abs()<1e-8)]
            check(key+'.one raw quote',len(chain)==1)
            if len(chain)==1:
                q=chain.iloc[0]
                for outcol,incol in [('bid','bid'),('ask','ask'),('volume','volume'),('oi','open_interest')]:close(key+'.raw.'+outcol,getattr(x,outcol),q[incol])
            check(key+'.allocation',expected[x.contract]==(x.lots20,x.lots30))
            check(key+'.coverage',0<x.lots20<=x.lots30<=math.floor(.25*x.oi))
            check(key+'.single tier share',x.lots20<=math.floor(.6*lo) and x.lots30<=math.floor(.6*hi))
            check(key+'.no earnings cross',not yes(x.cross_earnings) and not yes(raw.cross_earnings))
            check(key+'.asof',x.quote_asof==ASOF and (pd.Timestamp(x.expiry)-pd.Timestamp(ASOF)).days==x.dte)
            close(key+'.daily cap',x.daily_cap,max(10,math.floor(.5*x.volume)))
            pr,T=P.build_pricer(t,raw,rate)
            fair=float(pr.moments(rate)['C'][0])*math.exp(-rate*T)
            floor=round_up(fair+.01*math.exp(-rate*T),x.tick_class)
            close(key+'.model fair',x.fair_A,fair);close(key+'.floor',x.floor,floor)
            start=round_up(max((x.bid+x.ask)/2,floor),x.tick_class)
            low=min(start,round_up(max(x.bid,floor),x.tick_class))
            close(key+'.start',x.start,start);close(key+'.lowest',x.lowest,low)
            check(key+'.price status',yes(x.price_condition)==(floor<=x.ask+1e-9))
        good=selected.apply(lambda x:x.floor<=x.ask+1e-9,axis=1).any()
        check(t+'.status',r.status==('价格条件较好，开盘复核' if good else '权利金未达底线，等待'))
    recorded=pd.read_csv(OUT/'candidate_checks.csv')
    check('recorded candidate pools',set(zip(recorded.ticker,recorded.contract))==set(pools))
    for t,r in rest.iterrows():
        b=band.loc[t]
        for field,key in [('price','price_quote'),('fair','fair_mid'),('over','over')]:close(t+'.other.'+field,r[field],b[key])
        check(t+'.other.class',r.verdict==b.verdict)
    page=CARDS/f'cards_{ASOF}-r2.html';soup=BeautifulSoup(page.read_text(),'html.parser')
    text=soup.get_text(' ',strip=True)
    check('correct date',ASOF in text and manifest['revision'] in text)
    check('no option abbreviations',not re.search(r'\b(?:IV|DCF|Bid|Ask|DTE|OI)\b|\bC\d+\b|Δ',text))
    check('no single-midpoint claim','没有把它们平均成新的合理中点' in text and '旧单点停止价不再沿用' in text)
    check('no execution holdings claim','不是执行账户确认张数' in text)
    for t,r in summary.iterrows():
        card=soup.find(attrs={'data-ticker':t});check(t+'.card exists',card is not None)
        if card is None:continue
        txt=card.get_text(' ',strip=True)
        for field in ['quote_price','dcf','earnings']:
            check(t+'.display.'+field,f'{r[field]:,.2f}' in txt)
        if not yes(r.candidate):check(t+'.no contracts in observation',not card.find('table') and '不沿用旧行权价' in txt)
    for row in csv.DictReader((OUT/'display_rows.csv').open()):
        if row['kind']=='contract':
            card=soup.find(attrs={'data-ticker':row['ticker']});all_rows=[' | '.join(td.get_text(strip=True) for td in tr.find_all('td')) for tr in card.find_all('tr')]
        else:
            all_rows=[' | '.join(td.get_text(strip=True) for td in tr.find_all('td')) for tr in soup.select('.rest tr')]
        check('rendered row '+row['ticker']+row['text'],row['text'] in all_rows)
    layout=json.loads((OUT/'layout_check.json').read_text());png=Image.open(CARDS/f'cards_{ASOF}-r2.png')
    check('no overflow',not layout['overflow'] and layout['css_height']<3400)
    check('image dimensions',png.size==(layout['png_width'],layout['png_height']) and png.width==3600)
    with (OUT/'verification_checks.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(CHECKS[0]),lineterminator='\n');w.writeheader();w.writerows(CHECKS)
    failed=[x for x in CHECKS if not x['passed']]
    result=dict(status='failed' if failed else 'passed',checks=len(CHECKS),failures=failed,
                scope='名单、原始报价、两法候选集合、分档与容量、模型底线重算、图文及图片指纹；不证明股价预测或可成交')
    (OUT/'V_status_revision_card.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    for x in failed[:15]:print(x)
    print(f"revision_card {result['status']}: {len(CHECKS)-len(failed)}/{len(CHECKS)}")
    return bool(failed)


if __name__=='__main__':sys.exit(main())
