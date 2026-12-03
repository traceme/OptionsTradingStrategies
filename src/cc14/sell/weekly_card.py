"""本期最终行动卡：双方法六只＋其余当期估值，动态筛选，保留经典版与短方法说明。"""
from pathlib import Path
from datetime import datetime
import argparse
import csv
import hashlib
import html
import json
import math
import re
import subprocess
import sys
import numpy as np
import pandas as pd
from PIL import Image
from bs4 import BeautifulSoup
from copy import deepcopy
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import data as SD, plan as P, classic_card as C, card_methods as M, assessment as A
from cc14.sell.release_inputs import cached_release
ASOF=str(SD.ASOF.date());UPDATED=str((SD.ASOF+pd.Timedelta(days=1)).date())
SELL=ROOT/'research/cc14/sell';CARDS=SELL/'cards';OUT=CARDS/f'weekly_{ASOF}'
REVIEW=ROOT/f'research/valuation/six_weekly_{ASOF}'
STEM=f'cards_{ASOF}-final';SIX=['INTC','BE','TEM','MRVL','LITE','TSM']


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write_csv(name,rows,columns=None):
    pd.DataFrame(rows,columns=columns).to_csv(OUT/name,index=False,lineterminator='\n')
def boolval(x):return str(x).lower() in ('true','1')
def verdict(price,fair):return '偏贵' if price/fair-1>=.1 else '偏便宜' if price/fair-1<=-.1 else '合理'


def select(t,row,surface,pos,events,rate):
    """沿用已验证分档/容量和跨财报比较；估值锚取两法较高边界，不平均。"""
    if row.get('execution_block_reason'):
        return [],'收购表决及预计交割临近，资本桥未完整计价；事件后重算',{'execution_gate':row['execution_gate']}
    if not row['candidate']:return [],'不满足本卡估值筛选',{}
    counts=P.cover_counts(int(pos.shares_13f))
    if not counts['fits']:return [],'实时持仓确认前无合格研究张数',counts
    candidates=P.candidates(surface,row['gate'])
    if candidates.empty:return [],'没有满足价差、行权价与容量前置条件的合约',counts
    alloc=P.legs_alloc(candidates,counts['n_lo'],counts['n_hi'])
    audit=dict(cover=counts,anchor=row['gate'],candidate_contracts=sorted(candidates.contract),choice='主选')
    main=P.legs_summary(t,alloc,rate,row['gate']/1.1)
    if main.get('cross') and (~candidates.cross_earnings.astype(bool)).any():
        alt=P.legs_alloc(candidates[~candidates.cross_earnings.astype(bool)],counts['n_lo'],counts['n_hi'])
        summary=P.legs_summary(t,alt,rate,row['gate']/1.1)
        audit['cross_comparison']=dict(main=main,alternative=summary)
        if summary.get('n_legs',0)>0 and summary['gap20']==0 and summary['rich_w']>=main['rich_w']:
            alloc=alt;audit['choice']='不跨财报替代'
    if not alloc['legs']:return [],'没有可分配张数的合约',audit
    max_exp=max(x['row'].expiry for x in alloc['legs'])
    block=events[(events.ticker==t)&events['type'].isin(P.BLOCK_EVENT_TYPES)&(events.date>SD.ASOF)&(events.date<=max_exp)]
    if len(block):
        audit['blocked_events']=block[['date','type']].astype(str).to_dict('records')
        return [],'有未计价的已排定公司活动；活动后重算，不给当前开仓合约',audit
    if alloc['gap20'] or alloc['gap30']:
        audit.update(gap20=alloc['gap20'],gap30=alloc['gap30'])
        return [],'当前容量无法完整承接两至三成覆盖；暂不列执行张数',audit
    legs=[]
    for i,leg in enumerate(alloc['legs']):
        x=leg['row'];prices=P.order_prices(x)
        volume=float(x.volume) if pd.notna(x.volume) else 0.
        legs.append(dict(ticker=t,tier=leg['tier'],contract=x.contract,expiry=str(x.expiry.date()),strike=float(x.strike),
            dte=int(x.dte),S=float(x.S),bid=float(x.bid),ask=float(x.ask),mid=float(x.mid),floor=prices['floor'],
            start=prices['limit_start'],lowest=prices['limit_lowest'],lots20=alloc['a20'][i],lots30=alloc['a30'][i],
            oi=int(x.oi),volume=volume,daily_cap=max(P.BATCH_MIN,int(math.floor(P.BATCH_VOL_FRAC*volume))),
            p_assign=float(x.p_assign_real),annual_bid=float(x.ann_prem_bid),iv=float(x.iv_K),spread=float(x.spread_pct),
            fair_A=float(x.fair_A),tick_class=x.tick_class,cross_earnings=bool(x.cross_earnings),
            event_d=str(x.event_d),quote_source=str(x.quote_source),snapshot_time=str(x.snapshot_time),
            bbo_timestamp_available=boolval(x.option_bbo_timestamp_available),shares_13f=int(pos.shares_13f),gate=row['gate']))
    return legs,'权利金未达底线，等待' if all(x['floor']>x['ask']+1e-9 for x in legs) else '候选成立，须复核实时报价',audit


def assemble():
    dual=pd.read_csv(REVIEW/'summary.csv').set_index('ticker')
    band=pd.read_csv(SELL/'user_band/user_band.csv').set_index('ticker')
    pos=SD.load_positions();events=SD.load_event_calendar();rate=SD.rate()
    earnings=pd.read_csv(SELL/'data/next_earnings.csv').set_index('ticker')
    execution_gates=SD.reviewed_execution_gates()
    summaries=[];legs=[];audits={};inputs=[REVIEW/'summary.csv',REVIEW/'manifest.json',REVIEW/'assumptions.json',
        SELL/'user_band/user_band.csv',SELL/'data/next_earnings.csv',SD.REFRESH/'positions.csv',SD.REFRESH/'event_calendar.csv',
        SD.REFRESH/'prices_daily.csv',SD.REFRESH/'dtb3_daily.csv',SELL/'options/run_manifest.json',SD.CHAIN_DIR/'_yahoo_fetch_log.json']
    for t in SD.TICKERS18:
        b=band.loc[t];is_six=t in SIX
        if is_six:
            d=dual.loc[t];price=float(d.comparison_price);dcf=float(d.dcf);earn=float(d.earnings)
            candidate=verdict(price,dcf)=='偏贵' and verdict(price,earn)=='偏贵'
            r=dict(ticker=t,quote_price=float(d.quote_price),comparison_price=price,dcf=dcf,earnings=earn,
                dcf_class=verdict(price,dcf),earnings_class=verdict(price,earn),candidate=candidate,
                gate=1.1*max(dcf,earn),fair=np.nan,over=np.nan,verdict='两法均偏贵' if candidate else '不满足两法均偏贵',method='双方法')
        else:
            r=dict(ticker=t,quote_price=float(b.price_quote),comparison_price=float(b.price_val),dcf=np.nan,earnings=np.nan,
                dcf_class='',earnings_class='',candidate=b.verdict=='偏贵',gate=1.1*float(b.fair_mid),
                fair=float(b.fair_mid),over=float(b.over),verdict=b.verdict,method=str(b.source))
        r.update(A.assess(t,r['comparison_price'],adopted=r['fair'],dcf=r['dcf'],earnings=r['earnings'],
            families={k:b[f'fam_{k}_fair'] for k in ('peer','dcf','hist','analyst')}))
        gate=execution_gates.get(t,{})
        r.update(execution_gate=gate,execution_block_reason=gate.get('reason',''))
        path=SELL/f'options/surface_{t}.csv';surface=pd.read_csv(path,parse_dates=['expiry'])
        if set(surface['asof'].astype(str))!={ASOF}:raise ValueError(t+' 曲面日期错误')
        inputs.extend([path,SD.CHAIN_DIR/f'{t}.parquet'])
        with SD.use_refresh():selected,reason,audit=select(t,r,surface,pos.loc[t],events,rate)
        audits[t]=audit;legs.extend(selected)
        r.update(status=reason,lots20=sum(x['lots20'] for x in selected),lots30=sum(x['lots30'] for x in selected),
            shares_13f=int(pos.loc[t,'shares_13f']),next_earnings=str(earnings.loc[t,'next_date']),
            earnings_status='已确认' if boolval(earnings.loc[t,'confirmed']) else '估计')
        r['cover20']=r['lots20']*100/r['shares_13f'] if r['shares_13f'] else 0.
        summaries.append(r)
    return summaries,legs,audits,inputs


def card_data(summaries,legs):
    by={r['ticker']:r for r in summaries}
    featured=SIX+[r['ticker'] for r in summaries if r['candidate'] and r['ticker'] not in SIX]
    cards=[]
    for t in featured:
        r=by[t];ls=sorted([x for x in legs if x['ticker']==t],key=lambda x:x['strike'])
        box=[f'现价 ${C.px(r["quote_price"])}']
        if t=='TSM':box.append(f'估值比较价：本地股折算 ${C.px(r["comparison_price"])}')
        if t in SIX:box.append(f'现金流基准 ${C.px(r["dcf"])} ｜ 盈利基准 ${C.px(r["earnings"])}')
        else:box.append(f'采用基准 ${C.px(r["fair"])} ｜ 偏离 {r["over"]:+.1%}')
        box.append('本期估值判断：'+r['assessment'])
        notes=[]
        if ls:
            x=ls[0];waiting=all(z['floor']>z['ask']+1e-9 for z in ls)
            status='先等待' if waiting else '有条件卖'
            contract=[f'隐含波动 {x["iv"]:.0%} ｜ 年化权利金 {x["annual_bid"]:.0%}',
                f'{x["expiry"].replace("-","/")} 到期 · 行权价 {x["strike"]:g} · {x["dte"]} 天',
                f'买一 {x["bid"]:.2f} ／ 卖一 {x["ask"]:.2f} ｜ 价差 {x["spread"]:.0%}',
                f'买一参考：每张 ${x["bid"]*100:,.0f} ｜ 被行权概率 {x["p_assign"]:.0%}']
            effective=x['strike']+x['lowest']
            notes=[f'若最低挂价成交后被行权＝以 {C.px(effective)} 卖出（比现价高 {effective/r["quote_price"]-1:.0%}）',
                f'所列各档未平仓共 {sum(z["oi"] for z in ls):,} 张；最宽价差 {max(z["spread"] for z in ls):.0%}',
                f'财报 {r["next_earnings"].replace("-","/")}（{r["earnings_status"]}）｜'+('部分合约跨财报' if any(z['cross_earnings'] for z in ls) else '所列合约不跨财报'),
                '买卖报价未提供逐档时间；不是可直接执行的报价']
            action=[f'等待权利金达到底线；参考共 {r["lots20"]:,} 张' if waiting else f'实时复核后研究卖出，共 {r["lots20"]:,} 张（覆盖 {r["cover20"]:.0%}）']
            for z in ls:
                split=math.ceil(z['lots20']/z['daily_cap'])
                action.append(f'{z["expiry"].replace("-","/")} · {z["strike"]:g} 档 {z["lots20"]:,} 张'+(f'（分 {split} 天）' if split>1 else '')+f'：{z["start"]:.2f}→{z["lowest"]:.2f}，底线 {z["floor"]:.2f}')
            action += [f'股价低于 ${C.px(r["gate"])} 时重审候选',
                       '六只双方法边界不是已批准的系统停卖价' if t in SIX else '按现有合理基准的一成门槛停卖新的']
        else:
            status='先等待' if r['candidate'] else '先观察'
            contract=([f'现金流法偏离 {r["comparison_price"]/r["dcf"]-1:+.2%}（{r["dcf_class"]}）',
                       f'盈利倍数法偏离 {r["comparison_price"]/r["earnings"]-1:+.2%}（{r["earnings_class"]}）'] if t in SIX else [r['verdict']])
            contract += ['本期不列开仓合约','不沿用旧权利金、旧行权价或旧张数']
            notes=[r['status']]
            if t in ('MRVL','LITE'):notes.append('独立经营价值与并购完成价值分开；交易状态见本周复核')
            if t=='TSM':notes.append('不把存托凭证溢价算作基本面高估')
            action=['暂不依据本卡新卖备兑',
                    '估值筛选通过仍须满足事件及报价门禁' if r['candidate'] else '不满足共同高估不代表确定便宜；模型仍有条件',
                    '若另有减仓理由，行权价须经交易系统认可']
            if r.get('execution_block_reason'):
                g=r['execution_gate']
                notes.append(f'表决 {g["vote_date"]}；预计交割 {g["expected_close_start"]} 至 {g["expected_close_end"]}')
                action=['暂停新卖；不挂跨表决或交割的合约','预计日期不等于已完成，不自动恢复开仓','事件明确后重算资本桥、估值与期权']
        cards.append(dict(ticker=t,status=status,box=box,contract=contract,notes=notes,act=action))
    others=pd.DataFrame([dict(ticker=r['ticker'],price=r['quote_price'],fair=r['fair'],over=r['over'],verdict=r['verdict'],
        assessment=r['assessment'],research_group=r['research_group'],reason=r['reason']) for r in summaries if r['ticker'] not in featured])
    legend=['覆盖持仓 20%–30%；1 张＝100 股。卡上张数为两成研究参考规模',
        '参考股数不是执行账户；开仓前核对实时可覆盖持仓与已卖合约',
        f'期限约一至两个月；距到期天数按 {ASOF} 行情日计算，不承诺成交',
        '年化权利金＝买一价÷现价×365÷距到期天数，仅为毛收入参考',
        '被行权概率为模型估计，不是保证；隐含波动不是收益率',
        '箭头为起挂价→最低价；底线为模型公允价加费用并按档位向上取整',
        '六只沿用双方法复核；只保留两种基准均偏贵者，不机械平均',
        '上下各一成门槛未变；采用中点偏低不等于已确认稳健低估',
        '六只重审边界＝两种基准较高值×1.1；不替代交易系统认可规则',
        '本周重新取得雅虎财经收盘后快照；未提供逐档买卖报价时间',
        '股价只取常规收盘，不取盘后成交；估值事实可含收盘后披露',
        '历史价格、财报、预期与资本事项重新核对；无新披露不等于假设无风险',
        '所有合约须以盈透证券实时报价和认可行权价重算后再决定',
        'NBIS、CRWV 使用独立专项；不是通用四类估值的机械平均',
        'NVDA 管理层已复职；仍须结合最新披露审视治理与盈利质量',
        '绿色圆点＝有条件候选；橙色方点＝等待；黄色菱形＝暂不新卖']
    return cards,others,legend


def balance_others(page):
    """单一分类时用两列排表，空分类只留标题说明，避免半页空框。"""
    doc=BeautifulSoup(page,'html.parser');groups=doc.select('.others .grp')
    filled=[g for g in groups if g.select('tbody tr')]
    if len(filled)!=1 or len(groups)!=2:return page
    empty=next(g for g in groups if not g.select('tbody tr'))
    title=doc.select_one('.others .ttl')
    title.append(' ｜ '+empty.select_one('.gh').get_text().split(' · ')[0]+'：无')
    original=filled[0];rows=original.select('tbody tr');mid=math.ceil(len(rows)/2)
    cols=doc.select_one('.others .cols');cols.clear()
    for chunk in (rows[:mid],rows[mid:]):
        if not chunk:continue
        group=deepcopy(original);body=group.select_one('tbody');body.clear()
        group.select_one('.gh').string=original.select_one('.gh').get_text().split(' · ')[0]+f' · {len(chunk)} 只'
        for row in chunk:body.append(deepcopy(row))
        cols.append(group)
    return str(doc)


def review_others(page,others):
    """呈现本期研究判断，不再把机械偏低名单整齐包装为确认低估。"""
    doc=BeautifulSoup(page,'html.parser');section=doc.select_one('.others')
    title=f'其余 {len(others)} 只：本期不列新卖合约，不等于全部确认低估'
    parts=[f'<div class="ttl">{html.escape(title)}</div><div class="cols">'];lines=[]
    for heading in (A.DIRECTION,A.CAUTION):
        group=others[others.research_group==heading]
        parts.append(f'<div class="grp" style="--c:#3987e5"><div class="gh">{heading} · {len(group)} 只</div><table class="review-table"><thead><tr><th>股票</th><th>现价</th><th>本期估值判断</th></tr></thead><tbody>')
        for r in group.itertuples():
            values=[r.ticker,f'{r.price:,.2f}',r.assessment]
            parts.append('<tr data-review-ticker="'+r.ticker+'">'+''.join('<td>'+html.escape(v)+'</td>' for v in values)+'</tr>')
            lines.append(dict(ticker=r.ticker,block='other',order=0,text=' ｜ '.join(values)))
        parts.append('</tbody></table></div>')
    note='HBM、CBRS 仍需专属模型，旧通用中点不作可靠目标价；NVDA 须核盈利质量与治理风险，MU 须防周期高点利润外推；NBIS、CRWV 依赖融资与经营兑现。CRWV 股数变动核查有资料缺口，沿用最近披露基数。'
    parts.append('</div><div class="fn">'+note+'</div>')
    section.replace_with(BeautifulSoup('<section class="others">'+''.join(parts)+'</section>','html.parser'))
    style=doc.new_tag('style');style.string='.review-table{table-layout:fixed}.review-table th:first-child,.review-table td:first-child{width:90px}.review-table th:nth-child(2),.review-table td:nth-child(2){width:110px;text-align:right}.review-table th:last-child,.review-table td:last-child{text-align:left;padding-left:20px;font-size:18px;line-height:1.6;overflow-wrap:anywhere}.others .gh{font-size:22px}.others .fn{font-size:17px;line-height:1.8}'
    doc.head.append(style)
    lines.append(dict(ticker='模型局限',block='context',order=0,text=note))
    return str(doc),lines


def build():
    OUT.mkdir(parents=True,exist_ok=True)
    summaries,legs,audits,inputs=assemble();cards,others,legend=card_data(summaries,legs)
    C.ASOF=ASOF;C.REVISION=UPDATED
    page,lines=C.document(cards,others,legend)
    n=sum(r['candidate'] for r in summaries)
    page=page.replace('三只偏贵候选，三只估值分歧观察；沿用一个月前的卡片布局与信息结构。',
        f'十八只按本周资料更新：{n} 只通过估值筛选；合约和张数均重新计算。')
    page=page.replace('开盘核验实时持仓、行权价与权利金；旧停止价不再沿用。',
        f'股票：{ASOF} 美东 {SD.session_close(ASOF):%H:%M} 常规收盘；期权：本次收盘后取得，无逐档买卖报时，开盘必须复核。')
    page=page.replace('NBIS、CRWV 为有条件专项估值，不是确定目标价；MXL 实际持股以执行账户为准。绿色圆点＝有条件卖，橙色方点＝等权利金，黄色菱形＝估值分歧观察。',
        'NBIS、CRWV 为有条件专项值，不是确定目标价；其余列表均用本期资料。MXL 实际股数以执行账户为准。')
    page=page.replace('来源：本期估值修订、芝加哥期权交易所报价、公司申报与一致预期。权利金按每股显示；报价非实时，未下单。原版及上一修订版均保留。',
        '来源：本周公司申报与一致预期、雅虎财经公开快照；原期权来源本次访问失败，未沿用旧行情。报价非实时，未下单。')
    M.ASSUMPTIONS=REVIEW/'assumptions.json';methods=M.method_rows()
    methods[1]['text']=methods[1]['text'].replace('本卡仅保留两种基准均判偏贵的候选。','六只专项仅保留两种基准均判偏贵的候选；其余股票另用本期采用基准。')
    methods[1]['char_count']=len(methods[1]['title'])+len(methods[1]['text'])
    if any(x['char_count']>300 for x in methods):raise ValueError('方法说明超长')
    styles='.method-columns{display:grid;grid-template-columns:1fr 1fr;gap:24px;padding:4px 10px 10px}.method-box{background:#0b1626;border:1px solid #2b4466;border-radius:8px;padding:14px 18px;min-width:0}.method-title{font-size:22px;font-weight:700;color:#e6edf7;margin-bottom:9px}.method-body{font-size:19px;line-height:1.8;color:#d5deeb;text-align:justify}'
    panel='<section id="valuation-methods" class="card" style="--c:#3987e5;grid-column:span 3"><div class="head"><span class="dot"></span><span>六只专项的两种估值方法</span></div><div class="method-columns">'
    for r in methods:
        panel+=f'<div class="method-box"><div class="method-title">{html.escape(r["title"])}</div><div class="method-body">{html.escape(r["text"])}</div></div>'
        lines.append(dict(ticker='估值方法',block='method',order=len(lines),text=r['title']+'：'+r['text']))
    panel+='</div></section>'
    marker='<section class="card" style="--c:#3987e5;grid-column:span 3">'
    if page.count(marker)!=1:raise ValueError('方法插入点不唯一')
    page=page.replace('</style>',styles+'</style>',1).replace(marker,panel+marker,1)
    page,review_lines=review_others(page,others)
    lines=[r for r in lines if r['block']!='other']+review_lines
    parsed=BeautifulSoup(page,'html.parser')
    for i,node in enumerate(parsed.select('.top .meta > div,.others .ttl,.others .gh')):
        lines.append(dict(ticker='数据时点与布局',block='layout',order=i,text=node.get_text('',strip=True)))
    target=CARDS/f'{STEM}.html';png=CARDS/f'{STEM}.png';target.write_text(page)
    rendered=subprocess.run([str(C.CHROME),'--headless=new','--disable-gpu','--hide-scrollbars','--force-device-scale-factor=2',
        '--window-size=1800,4400','--virtual-time-budget=1500','--dump-dom',f'--screenshot={png}',target.as_uri()],capture_output=True,text=True,check=True,timeout=120)
    overflow=json.loads(html.unescape(re.search(r'data-overflow="([^"]*)"',rendered.stdout).group(1)))
    height=int(re.search(r'data-height="(\d+)"',rendered.stdout).group(1))
    if overflow or height>=4400:raise ValueError((overflow,height))
    C.crop_to_content(png);size=Image.open(png).size
    write_csv('summary.csv',summaries)
    contract_columns=list(legs[0]) if legs else ['ticker','contract','expiry','strike','lots20','lots30']
    write_csv('contracts.csv',legs,contract_columns);write_csv('other_valuations.csv',others.to_dict('records'))
    write_csv('methods.csv',methods);write_csv('display_lines.csv',lines)
    (OUT/'selection_audit.json').write_text(json.dumps(audits,ensure_ascii=False,indent=2,default=str)+'\n')
    (OUT/'cards_data.json').write_text(json.dumps(cards,ensure_ascii=False,indent=2)+'\n')
    (OUT/'layout_check.json').write_text(json.dumps(dict(overflow=overflow,css_height=height,png_size=size),indent=2)+'\n')
    palette=dict(status_contrast={k:C.contrast(v,'#1b2f4b') for k,v in C.COLORS.items()},text_contrast=C.contrast('#e6edf7','#1b2f4b'),
        role='status only; icon and text label accompany every color')
    if min(palette['status_contrast'].values())<3 or palette['text_contrast']<4.5:raise ValueError('对比度不足')
    (OUT/'palette_check.json').write_text(json.dumps(palette,indent=2)+'\n')
    report=['# 本周最终备兑期权行动卡','',f'更新 {UPDATED}；股票常规收盘 {ASOF} 美东 {SD.session_close(ASOF):%H:%M}；期权为本次收盘后公开快照，不提供逐档买卖报价时刻。',
        '', '**本文件和最终图片是当前行动口径。** 通用周更表仅作单方法诊断，六只采用本期双方法复核后的共同高估筛选；不能从通用中位数表恢复已撤回的确定性高估判断。',
        '',f'![本周行动卡](../{STEM}.png)','', '## 1. 卡片文字与数字登记','']
    for row in lines:report.append('- '+row['text'])
    report += ['', '## 可复核输入与限制','',
        '- 最新估值事实、资本事项审阅与条件见本期六只估值周更；双方法共享经营预测，不是两份独立证据。',
        '- 期权报价来自雅虎财经；Cboe 原始失败日志保留。未把采集时间或标的收盘时间冒充期权买卖报价时间；所有候选必须在开盘后用实时数据复算。',
        '- 只取得研究窗口附近到期；不是全部期限的完整交易所链。模型重新反解隐含波动，不把缺失的交易所希腊值伪造成报价。',
        '- 缺持仓、容量不足、未计价公司事件或缺合格报价时不列执行合约；容量和报价条件不是成交保证。',
        '- 生成：`src/cc14/sell/weekly_card.py`；独立核查：`src/cc14/sell/verify_weekly_card.py`。原图与上期数据保留，未下单。','']
    (OUT/'README.md').write_text('\n'.join(report))
    (SELL/'ACTION_CARD.md').write_text('\n'.join(report).replace(f'../{STEM}.png',f'cards/{STEM}.png'))
    inputs += [REVIEW/'facts.json',ROOT/'src/valuation/six_review/model.py',
        cached_release(SD.REFRESH,SD.ASOF,'NVDA_000104581026000088_','q3fy27pr.htm'),
        SD.REFRESH/'raw/sec/filings/NVDA_000104581026000090_nvda-20261122.htm']
    code=[Path(__file__),ROOT/'src/cc14/sell/verify_weekly_card.py',ROOT/'src/cc14/sell/plan.py',ROOT/'src/cc14/sell/options.py',
        ROOT/'src/cc14/sell/data.py',ROOT/'src/cc14/sell/classic_card.py',ROOT/'src/cc14/sell/card_methods.py',ROOT/'src/cc14/sell/cards.py',
        ROOT/'src/cc14/sell/fetch_yahoo_chains.py',ROOT/'src/cc14/sell/assessment.py',ROOT/'src/cc14/sell/release_inputs.py']
    inputs.extend([ROOT/'data/cc14/trading_calendar.csv',SD.TRANSACTION_REVIEW])
    outputs=[p for p in OUT.iterdir() if p.is_file() and p.name not in {'run_manifest.json','verification_checks.csv','V_status_weekly_card.json'}]+[target,png,SELL/'ACTION_CARD.md']
    (OUT/'run_manifest.json').write_text(json.dumps(dict(asof=ASOF,updated=UPDATED,inputs={str(p.relative_to(ROOT)):sha(p) for p in inputs},
        code={str(p.relative_to(ROOT)):sha(p) for p in code},outputs={str(p.relative_to(ROOT)):sha(p) for p in outputs}),ensure_ascii=False,indent=2)+'\n')
    print('rendered',png.relative_to(ROOT),size,'candidates',[r['ticker'] for r in summaries if r['candidate']])


if __name__=='__main__':build()
