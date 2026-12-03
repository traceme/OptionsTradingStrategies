"""估值再复核后的本周修订图：只更新判断展示，保留已核合约和原图。"""
from pathlib import Path
import hashlib
import html
import json
import re
import subprocess
import sys
import pandas as pd
from bs4 import BeautifulSoup
from PIL import Image
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import classic_card as C
ASOF='2026-11-20';UPDATED='2026-11-22'
CARDS=ROOT/'research/cc14/sell/cards';BASE=CARDS/f'weekly_{ASOF}'
REVIEW=ROOT/f'research/valuation/reassessment_{UPDATED}'
OUT=CARDS/f'reassessed_{UPDATED}';STEM=f'cards_{ASOF}-r2'
SOURCE=CARDS/f'cards_{ASOF}-final.html'
GROUPS=[('合理或偏低方向，仍有条件',['NVDA','MU','WDC','AXTI','NBIS','CRWV']),
        ('有分歧或模型待补，不确认低估',['GOOGL','FORM','ENTG','MXL','HBM','CBRS'])]
NOTES=[
'本次只修订估值判断展示，未重抓期权；合约、参考张数与底线沿用已核本期结果。',
'下表是审慎研究判断，不是统一的低估清单；上下各一成数值门槛未改变。',
'HBM 需铜价、矿山寿命与扩建投资模型；CBRS 需亏损收敛和增长再投资模型。旧参考中点不作可靠目标价。',
'NVDA 仍有治理及盈利质量风险；MU 须防高景气利润外推；NBIS、CRWV 依赖融资与经营兑现。']

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def validate_manifest(path):
    m=json.loads(path.read_text())
    for group in ('inputs','code','outputs'):
        for rel,h in m[group].items():
            if sha(ROOT/rel)!=h:raise ValueError('来源已漂移：'+rel)
    return m

def compose():
    validate_manifest(BASE/'run_manifest.json');validate_manifest(REVIEW/'manifest.json')
    review=pd.read_csv(REVIEW/'summary.csv').set_index('ticker')
    if len(review)!=18 or not review['asof'].eq(ASOF).all():raise ValueError('估值复核日期或名单不匹配')
    doc=BeautifulSoup(SOURCE.read_text(),'html.parser')
    originals=json.loads((BASE/'cards_data.json').read_text());featured={c['ticker'] for c in originals}
    grouped=[t for _,names in GROUPS for t in names]
    if len(grouped)!=len(set(grouped)) or set(grouped)!=set(review.index)-featured:raise ValueError('分组重复、遗漏或加入了错误公司')
    contracts=pd.read_csv(BASE/'contracts.csv');quote_dates={str(x)[:10] for x in contracts.snapshot_time}
    if len(quote_dates)!=1:raise ValueError('期权采集跨日，须分别说明')
    quote_date=quote_dates.pop()
    meta=doc.select('.top .meta > div')
    meta[0].string=f'更新：{UPDATED} ｜ 股票：{ASOF} 美股收盘 ｜ 金额：美元'
    meta[1].string='纳入最新估值再复核：INTC、TEM 仍偏贵；不把其余股票统一标成已确认低估。'
    meta[2].string=f'期权：{quote_date} 周末快照（本次未重抓），无逐档买卖报时；开盘必须复核。'
    for c in originals:
        t=c['ticker'];node=doc.find(attrs={'data-ticker':t})
        new=doc.new_tag('div',attrs={'class':'review-assessment'})
        new.string='最新估值判断：'+review.loc[t,'assessment']
        node.select_one('[data-block="box"]').append(new)
    for node in doc.select('.legend > div'):
        if node.get_text()=='其余股票按本期采用基准上下各一成分类；并非全部使用双方法':
            node.string='数值门槛未变；下表区分条件性偏低、方法分歧与模型局限'
        if node.get_text()=='期限约一至两个月；所列日期为实际到期日，不承诺成交':
            node.string=f'距到期天数按行情日 {ASOF} 计算；不承诺成交'
    section=doc.select_one('.others');section.clear()
    title=doc.new_tag('div',attrs={'class':'ttl'});title.string=f'其余 {len(review)-len(featured)} 只：本期不列新卖合约，不等于全部确认低估';section.append(title)
    columns=doc.new_tag('div',attrs={'class':'cols'});section.append(columns)
    other_rows=[]
    for heading,names in GROUPS:
        group=doc.new_tag('div',attrs={'class':'grp','style':'--c:#3987e5'})
        h=doc.new_tag('div',attrs={'class':'gh'});h.string=f'{heading} · {len(names)} 只';group.append(h)
        table=doc.new_tag('table',attrs={'class':'review-table'})
        thead=doc.new_tag('thead');tr=doc.new_tag('tr')
        for label in ('股票','现价','本次估值复核判断'):
            cell=doc.new_tag('th');cell.string=label;tr.append(cell)
        thead.append(tr);table.append(thead);body=doc.new_tag('tbody')
        for t in names:
            r=review.loc[t];cells=[t,f'{r.quote_price:,.2f}',r.assessment]
            tr=doc.new_tag('tr',attrs={'data-review-ticker':t})
            for value in cells:
                cell=doc.new_tag('td');cell.string=value;tr.append(cell)
            body.append(tr);other_rows.append(dict(ticker=t,price=r.quote_price,assessment=r.assessment,group=heading))
        table.append(body);group.append(table);columns.append(group)
    notes=doc.new_tag('div',attrs={'class':'fn review-notes'})
    for text in NOTES:
        p=doc.new_tag('div');p.string=text;notes.append(p)
    section.append(notes)
    doc.select_one('.foot').string='来源：本周估值底稿、最新估值再复核与雅虎财经公开期权快照；原期权来源本次访问失败。研究用途，非实时报价，未下单。原版保留。'
    style=doc.new_tag('style')
    style.string='''.review-assessment{margin-top:7px;color:#e6edf7;font-weight:650;font-size:18px}.review-table{table-layout:fixed}.review-table th:first-child,.review-table td:first-child{width:90px}.review-table th:nth-child(2),.review-table td:nth-child(2){width:110px;text-align:right;white-space:nowrap}.review-table th:last-child,.review-table td:last-child{text-align:left;padding-left:20px;font-size:18px;line-height:1.6;overflow-wrap:anywhere}.review-notes{line-height:1.8;font-size:17px}.review-notes>div{margin-top:7px}.others .gh{font-size:22px}'''
    doc.head.append(style)
    # 纳入新表格及估值判断节点的横向溢出检查。
    for script in doc.find_all('script'):
        if script.string and 'data-overflow' in script.string:
            script.string=script.string.replace('.card,td,th,.top,.title','.card,td,th,.top,.title,.grp,.gh,.review-assessment')
    display=[]
    for node in doc.select('.top .meta > div'):display.append(dict(block='meta',ticker='',text=node.get_text()))
    for node in doc.select('[data-ticker]'):
        t=node['data-ticker']
        for block in ('box','contract','notes','act'):
            for line in node.select(f'[data-block="{block}"] > div'):
                display.append(dict(block=block,ticker=t,text=line.get_text('',strip=True)))
    for node in doc.select('.legend > div,.others .ttl,.others .gh,.review-notes > div,.foot'):
        display.append(dict(block='context',ticker='',text=node.get_text('',strip=True)))
    for row in other_rows:display.append(dict(block='other',ticker=row['ticker'],text=f'{row["ticker"]} ｜ {row["price"]:,.2f} ｜ {row["assessment"]}'))
    for node in doc.select('.method-title,.method-body'):display.append(dict(block='method',ticker='',text=node.get_text('',strip=True)))
    return str(doc),display,other_rows

def build():
    status=OUT/'V_status_reassessed_card.json'
    if status.exists() and json.loads(status.read_text()).get('status')=='passed':
        raise SystemExit('修订卡已核查封存；需要更新时另建版本，禁止原地覆盖。')
    page,display,others=compose();OUT.mkdir(parents=True,exist_ok=True)
    target=CARDS/f'{STEM}.html';png=CARDS/f'{STEM}.png';target.write_text(page)
    result=subprocess.run([str(C.CHROME),'--headless=new','--disable-gpu','--hide-scrollbars','--force-device-scale-factor=2',
        '--window-size=1800,4400','--virtual-time-budget=1500','--dump-dom',f'--screenshot={png}',target.as_uri()],capture_output=True,text=True,check=True,timeout=120)
    overflow=json.loads(html.unescape(re.search(r'data-overflow="([^"]*)"',result.stdout).group(1)))
    height=int(re.search(r'data-height="(\d+)"',result.stdout).group(1))
    if overflow or height>=4400:raise ValueError((overflow,height))
    C.crop_to_content(png);size=Image.open(png).size
    pd.DataFrame(display).to_csv(OUT/'display_lines.csv',index=False)
    pd.DataFrame(others).to_csv(OUT/'other_assessments.csv',index=False)
    (OUT/'layout_check.json').write_text(json.dumps(dict(overflow=overflow,css_height=height,png_size=size),indent=2)+'\n')
    palette={'role':'status only; icon and text retained; review groups share neutral styling',
             'status_contrast':{k:C.contrast(v,'#1b2f4b') for k,v in C.COLORS.items()},'text_contrast':C.contrast('#e6edf7','#1b2f4b')}
    if min(palette['status_contrast'].values())<3 or palette['text_contrast']<4.5:raise ValueError('对比度不足')
    (OUT/'palette_check.json').write_text(json.dumps(palette,ensure_ascii=False,indent=2)+'\n')
    report=['# 本周备兑期权行动卡：估值再复核修订版','',f'更新 {UPDATED}；行情 {ASOF}。本次未重抓期权、未改变已核合约、参考张数或底线。',
            '',f'![本周修订卡](../{STEM}.png)','', '## 1. 卡片文字与数字登记','']
    report += ['- '+row['text'] for row in display]
    report += ['', '## 来源与范围','', '- 估值解释采用本次再复核，不把“未共同偏贵”解释为已确认便宜。原图保留；本图为当前展示版本。',
               '- 原始行权价、容量、挂单底线及报价限制仍由原本周期权核查负责；本次检查逐项保持一致。',
               '- 生成 `src/cc14/sell/reassessed_card.py`；核查 `src/cc14/sell/verify_reassessed_card.py`。未下单。','']
    (OUT/'README.md').write_text('\n'.join(report))
    inputs=[SOURCE,CARDS/f'cards_{ASOF}-final.png',BASE/'run_manifest.json',BASE/'cards_data.json',BASE/'contracts.csv',BASE/'methods.csv',
            REVIEW/'manifest.json',REVIEW/'summary.csv',REVIEW/'REPORT.md']
    code=[Path(__file__),Path(__file__).with_name('verify_reassessed_card.py'),Path(__file__).with_name('test_reassessed_card.py'),ROOT/'src/cc14/sell/classic_card.py',ROOT/'src/cc14/sell/cards.py']
    outputs=[p for p in OUT.iterdir() if p.is_file() and p.name not in ('run_manifest.json','verification_checks.csv','V_status_reassessed_card.json')]+[target,png]
    (OUT/'run_manifest.json').write_text(json.dumps(dict(asof=ASOF,updated=UPDATED,inputs={str(p.relative_to(ROOT)):sha(p) for p in inputs},
        code={str(p.relative_to(ROOT)):sha(p) for p in code},outputs={str(p.relative_to(ROOT)):sha(p) for p in outputs}),ensure_ascii=False,indent=2)+'\n')
    print('rendered',png.relative_to(ROOT),size)

if __name__=='__main__':build()
