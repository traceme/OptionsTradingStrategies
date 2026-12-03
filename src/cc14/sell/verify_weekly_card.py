"""只读核查本期最终卡：原始快照、双方法门槛、覆盖容量、独立底线算式、转录及图片。"""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import json
import math
import re
import sys
import numpy as np
import pandas as pd
from bs4 import BeautifulSoup
from PIL import Image
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import data as SD, plan as P
D=str(SD.ASOF.date());SELL=ROOT/'research/cc14/sell';OUT=SELL/f'cards/weekly_{D}';SIX=set('INTC BE TEM MRVL LITE TSM'.split())


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def truth(x):return str(x).lower() in ('true','1')
def class_of(p,f):return '偏贵' if p/f-1>=.1 else '偏便宜' if p/f-1<=-.1 else '合理'
def round_up(value,kind):
    # 独立复写报价档位；不调用 order_prices / tick_size / round_sell_up。
    if kind=='penny_all':tick=.01
    elif kind=='penny':tick=.01 if value<3 else .05
    else:tick=.05 if value<3 else .10
    return round(math.ceil(value/tick-1e-10)*tick,2)


def main():
    checks=[]
    def ck(name,ok,detail=''):checks.append(dict(check=name,passed=bool(ok),detail=str(detail)))
    def eq(name,a,b):ck(name,np.isclose(a,b,rtol=1e-8,atol=1e-6,equal_nan=True),f'{a} / {b}')
    manifest=json.loads((OUT/'run_manifest.json').read_text());ck('asof',manifest['asof']==D)
    for bucket in ('inputs','code','outputs'):
        for rel,h in manifest[bucket].items():ck(bucket+':'+rel,(ROOT/rel).is_file() and sha(ROOT/rel)==h)
    summary=pd.read_csv(OUT/'summary.csv').set_index('ticker');legs=pd.read_csv(OUT/'contracts.csv')
    dual=pd.read_csv(ROOT/f'research/valuation/six_weekly_{D}/summary.csv').set_index('ticker')
    band=pd.read_csv(SELL/'user_band/user_band.csv').set_index('ticker')
    prices=pd.read_csv(SD.REFRESH/'prices_daily.csv');prices=prices[prices.date==D].set_index('ticker')
    positions=SD.load_positions();events=SD.load_event_calendar();rate=SD.rate()
    transaction=json.loads((ROOT/f'research/valuation/six_weekly_{D}/transaction_disclosure_review.json').read_text())
    ck('transaction review current',transaction['asof']==D)
    gate=transaction.get('execution_gate',{})
    if gate.get('block_new_calls'):
        t=gate['ticker']
        ck(t+'.unpriced transaction blocks calls',legs[legs.ticker==t].empty and summary.loc[t,'lots20']==0 and summary.loc[t,'lots30']==0)
        ck(t+'.transaction restriction disclosed',bool(summary.loc[t,'execution_block_reason']) and '事件后重算' in summary.loc[t,'status'])
        for key in ('vote_date','expected_close_end'):
            ck(t+'.event calendar.'+key,((events.ticker==t)&(events.date==pd.Timestamp(gate[key]))).any())
    ck('all eighteen once',set(summary.index)==set(SD.TICKERS18) and summary.index.is_unique)
    log=json.loads((SD.CHAIN_DIR/'_yahoo_fetch_log.json').read_text());ck('source date',log['asof']==D)
    raw_maps={}
    calendar=pd.read_csv(ROOT/'data/cc14/trading_calendar.csv').set_index('date')
    cal=calendar.loc[D];ck('session is open',int(cal.is_session)==1)
    close=pd.Timestamp(f'{D} {13 if int(cal.early_close)==1 else 16}:00',tz='America/New_York')
    for t,r in summary.iterrows():
        # 卡片行情统一到美分；来源的 float32 尾数（如 73.019997）不是另一报价。
        eq(t+'.price cents',r.quote_price,round(float(prices.loc[t,'close_raw']),2))
        if t in SIX:
            for k in ('quote_price','comparison_price','dcf','earnings'):eq(t+'.dual.'+k,r[k],dual.loc[t,k])
            expected=class_of(r.comparison_price,r.dcf)=='偏贵' and class_of(r.comparison_price,r.earnings)=='偏贵'
            ck(t+'.research candidate matches',truth(dual.loc[t,'both_overvalued'])==expected)
            ck(t+'.classification',r.dcf_class==class_of(r.comparison_price,r.dcf) and r.earnings_class==class_of(r.comparison_price,r.earnings))
            eq(t+'.joint boundary',r.gate,1.1*max(r.dcf,r.earnings))
        else:
            eq(t+'.adopted fair',r.fair,band.loc[t,'fair_mid']);expected=band.loc[t,'over']>=.1
            eq(t+'.over',r.over,r.comparison_price/r.fair-1)
            ck(t+'.classification',r.verdict==class_of(r.comparison_price,r.fair))
        ck(t+'.dynamic candidate',truth(r.candidate)==expected)
        ck(t+'.assessment explicit',isinstance(r.assessment,str) and len(r.assessment)>2)
        if t not in SIX|{'NBIS','CRWV'}:
            families=[band.loc[t,'fam_'+k+'_fair'] for k in ('peer','dcf','hist')]
            if not np.isfinite(families[2]):
                ck(t+'.missing historical family explicit',t in ('WDC','CBRS') and '历史家族不可用' in r.reason and np.isfinite(families[:2]).all())
            eq(t+'.without analyst sensitivity',r.without_analyst_fair,float(np.nanmedian(families)))
            ck(t+'.mechanical class unchanged',r.mechanical_class==class_of(r.comparison_price,r.fair).replace('偏便宜','偏低'))
            if '证据相对较强' in r.assessment:
                classes=[class_of(r.comparison_price,v) for v in families[:2]]
                ck(t+'.stronger evidence conditions',class_of(r.comparison_price,r.fair)=='偏便宜'
                   and class_of(r.comparison_price,np.median(families))=='偏便宜'
                   and '偏贵' not in classes and '偏便宜' in classes)
            if t in ('HBM','CBRS'):
                ck(t+'.model limitations retained','模型' in r.reason and ('不确认低估' in r.assessment or '待专项复核' in r.assessment))
            if t in ('FORM','ENTG','MXL'):
                ck(t+'.method dependence retained','依赖' in r.assessment)
        eq(t+'.shares',r.shares_13f,positions.loc[t,'shares_13f'])
        selected=legs[legs.ticker==t];ck(t+'.noncandidate has no options',expected or selected.empty)
        eq(t+'.lots20 sum',r.lots20,selected.lots20.sum());eq(t+'.lots30 sum',r.lots30,selected.lots30.sum())
        if len(selected):
            eq(t+'.two tenths',r.lots20,math.ceil(.2*r.shares_13f/100-1e-9))
            eq(t+'.three tenths',r.lots30,math.floor(.3*r.shares_13f/100+1e-9))
        record=log['tickers'][t];chainpath=SD.CHAIN_DIR/f'{t}.parquet'
        ck(t+'.chain hash',sha(chainpath)==record['parquet_sha256'])
        chain=pd.read_parquet(chainpath);raw_maps[t]={}
        ck(t+'.no forged BBO time',chain.quote_time.fillna('').eq('').all() and not chain.option_bbo_timestamp_available.any())
        ck(t+'.source',chain.source.eq('yfinance').all())
        eq(t+'.underlying close',chain.underlying_price.iloc[0],r.quote_price)
        for rel,h in record['inputs'].items():
            path=ROOT/rel;ck('raw:'+rel,sha(path)==h)
            obj=json.loads(path.read_text());stamp=datetime.fromisoformat(obj['captured_at_utc']).astimezone(ZoneInfo('America/New_York'))
            source=obj['payload']['optionChain']['result'][0];quote=source['quote']
            session=datetime.fromtimestamp(quote['regularMarketTime'],ZoneInfo('America/New_York'))
            ck(rel+'.regular session closed',session.date().isoformat()==D and quote['marketState'] in ('POST','POSTPOST','CLOSED'))
            ck(rel+'.captured after options close',pd.Timestamp(D).dayofweek==4 and stamp.weekday() in (4,5,6)
               and (stamp.date()-session.date()).days in (0,1,2) and stamp>=close+pd.Timedelta(minutes=15))
            for group in source['options']:
                for raw in group.get('calls',[]):raw_maps[t][raw['contractSymbol']]=raw
    surfaces={t:pd.read_csv(SELL/f'options/surface_{t}.csv',parse_dates=['expiry']) for t in set(legs.ticker)}
    for x in legs.itertuples():
        key=x.contract;t=x.ticker;r=summary.loc[t];surface=surfaces[t]
        match=surface[surface.contract==key];ck(key+'.unique surface',len(match)==1)
        s=match.iloc[0]
        rawkey=t+pd.Timestamp(x.expiry).strftime('%y%m%d')+'C'+f'{round(x.strike*1000):08d}'
        raw=raw_maps[t][rawkey]
        for field,sourcekey in [('bid','bid'),('ask','ask'),('oi','openInterest'),('volume','volume')]:
            eq(key+'.raw.'+field,getattr(x,field),raw.get(sourcekey,0))
        ck(key+'.standard delivery',raw['contractSize']=='REGULAR' and raw['currency']=='USD')
        ck(key+'.screen',25<=x.dte<=70 and x.strike>=x.S and x.strike==round(x.strike) and x.oi>0 and x.bid>=.05 and
            x.ask>=x.bid and x.spread<=.5 and .05<=s.delta<=.35 and x.strike+x.bid>=r.gate-1e-9)
        ck(key+'.capacity',x.lots30<=math.floor(.25*x.oi) and x.lots20>=0 and x.lots30>=x.lots20)
        eq(key+'.daily',x.daily_cap,max(10,math.floor(.5*x.volume)))
        eq(key+'.dte',x.dte,(pd.Timestamp(x.expiry)-SD.ASOF).days)
        eq(key+'.annual',x.annual_bid,x.bid/x.S*365/x.dte)
        eq(key+'.spread',x.spread,(x.ask-x.bid)/((x.ask+x.bid)/2))
        with SD.use_refresh():pricer,T=P.build_pricer(t,s,rate)
        fair=pricer.moments(rate)['C']*math.exp(-rate*T)
        eq(key+'.fair recompute',x.fair_A,float(np.asarray(fair).reshape(-1)[0]))
        fee=float(np.asarray(pricer.fee).reshape(-1)[0])
        floor=round_up(x.fair_A+fee*math.exp(-rate*T),x.tick_class)
        eq(key+'.floor',x.floor,floor);eq(key+'.start',x.start,round_up(max(x.mid,floor),x.tick_class))
        eq(key+'.minimum',x.lowest,round_up(max(x.bid,floor),x.tick_class))
        block=events[(events.ticker==t)&events['type'].isin(('investor_day','lockup_release'))&(events.date>SD.ASOF)&(events.date<=pd.Timestamp(x.expiry))]
        ck(key+'.unpriced event',block.empty)
        ck(key+'.source limitation retained',not truth(x.bbo_timestamp_available) and x.quote_source=='yfinance')
    htmlpath=SELL/f'cards/cards_{D}-final.html';doc=BeautifulSoup(htmlpath.read_text(),'html.parser');text=doc.get_text(' ',strip=True)
    report=(OUT/'README.md').read_text();display=pd.read_csv(OUT/'display_lines.csv')
    for x in display.itertuples():
        # 方法标题和正文在独立节点；其余行逐字匹配。
        if x.block=='other':
            visible=[[td.get_text(strip=True) for td in tr.select('td')] for tr in doc.select('.others tbody tr')]
            expected=x.text.split(' ｜ ')
            ck('text:'+str(x.Index),expected in visible and x.text in report)
            r=summary.loc[x.ticker]
            ck(x.ticker+'.other numeric text',expected==[x.ticker,f'{r.quote_price:,.2f}',r.assessment])
            ck(x.ticker+'.not target price display',len(expected)==3)
        elif x.block!='method':ck('text:'+str(x.Index),x.text in text and x.text in report)
    cards=json.loads((OUT/'cards_data.json').read_text())
    for card in cards:
        node=doc.find(attrs={'data-ticker':card['ticker']});ck(card['ticker']+'.card visible',node is not None)
        for block in ('box','contract','notes','act'):
            ck(card['ticker']+'.'+block,[e.get_text('',strip=True).removeprefix('行动：') for e in node.select(f'[data-block="{block}"] > div')]==card[block])
    methods=pd.read_csv(OUT/'methods.csv');ck('two methods',len(methods)==2)
    for x in methods.itertuples():
        ck(x.title+'.limit',len(x.title)+len(x.text)==x.char_count<=300)
        ck(x.title+'.visible',x.title in text and x.text in text and x.text in report)
    for t in SD.TICKERS18:ck(t+'.coverage in image',re.search(r'\b'+t+r'\b',text) is not None)
    ck('source caveat visible','逐档买卖报时' in text and '雅虎财经' in text and '本次访问失败' in text)
    ck('no English jargon',re.search(r'\b(?:IV|Bid|Ask|Delta)\b',text) is None)
    layout=json.loads((OUT/'layout_check.json').read_text());size=Image.open(SELL/f'cards/cards_{D}-final.png').size
    ck('layout',not layout['overflow'] and layout['css_height']<4400 and tuple(layout['png_size'])==size and size[0]==3600)
    palette=json.loads((OUT/'palette_check.json').read_text())
    ck('palette',min(palette['status_contrast'].values())>=3 and palette['text_contrast']>=4.5)
    pd.DataFrame(checks).to_csv(OUT/'verification_checks.csv',index=False,lineterminator='\n')
    failed=[r for r in checks if not r['passed']]
    (OUT/'V_status_weekly_card.json').write_text(json.dumps(dict(status='failed' if failed else 'passed',checks=len(checks),failures=failed),ensure_ascii=False,indent=2)+'\n')
    for f in failed:print(f)
    print('weekly_card','failed' if failed else 'passed',f'{len(checks)-len(failed)}/{len(checks)}')
    return bool(failed)


if __name__=='__main__':sys.exit(main())
