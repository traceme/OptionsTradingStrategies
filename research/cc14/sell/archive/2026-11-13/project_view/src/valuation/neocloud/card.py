"""两只专项估值补充卡；不混入旧期权报价。PNG + 可选深色的 HTML 数字卡。"""
from __future__ import annotations
import csv
import html
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/neocloud_2026-11-12'
FONT=Path('/System/Library/Fonts/STHeiti Medium.ttc')


def rows(name):
    with (BASE/name).open() as f:return list(csv.DictReader(f))


def main():
    vals=rows('valuation.csv');sense=rows('sensitivity.csv');reverse=rows('reverse.csv')
    data={}
    for t in ['NBIS','CRWV']:
        b=next(r for r in vals if r['ticker']==t and r['scenario']=='base')
        s=next(r for r in sense if r['ticker']==t and r['kind']=='no_capex_holiday')
        r=next(r for r in reverse if r['ticker']==t)
        data[t]=dict(close=float(b['close']),fair=float(b['fair']),verdict=b['verdict'],over=float(b['over']),no_holiday=float(s['fair']),capital_change=float(r['capital_ratio_change']))
    (BASE/'card_data.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    W,H=1800,1230
    im=Image.new('RGB',(W,H),'#fcfcfb');d=ImageDraw.Draw(im)
    ink='#0b0b0b';secondary='#52514e';blue='#2a78d6';border='#e1e0d9'
    def text(x,y,s,size=30,color=ink):
        font=ImageFont.truetype(str(FONT),size)
        box=d.textbbox((x,y),s,font=font)
        if box[2]>W-35: raise ValueError('卡片文字越界: '+s)
        d.text((x,y),s,font=font,fill=color)
    text(65,45,'备兑策略 · 历史估值补充卡',49)
    text(65,115,'NBIS 与 CRWV  |  行情：2026-11-12 收盘  |  最新财报与融资披露',27,secondary)
    text(65,163,'CRWV 主结论已修订：本图仅存历史，请使用 CRWV 估值修订卡。',29,ink)
    for i,(t,r) in enumerate(data.items()):
        x=65+i*860; y=230; width=810
        d.rounded_rectangle((x,y,x+width,1005),radius=16,outline=border,width=2)
        d.rounded_rectangle((x+30,y+32,x+37,y+82),radius=3,fill=blue)
        text(x+55,y+30,t if t=='NBIS' else 'CRWV（原主值已撤回）',45)
        text(x+35,y+109,'最新收盘价',27,secondary)
        text(x+425,y+109,'基准每股估值',27,secondary)
        text(x+35,y+153,f"${r['close']:.2f}",59)
        text(x+425,y+153,f"${r['fair']:.2f}",59)
        text(x+35,y+241,f"现价相对基准：{r['over']:+.1%}",29)
        text(x+35,y+292,f"基准条件下：{r['verdict']}  ·  非稳健结论",31)
        d.line((x+35,y+353,x+width-35,y+353),fill=border,width=2)
        text(x+35,y+387,'为何不能只看一个估值数字？',30)
        text(x+35,y+445,'若不允许资本开支暂时低于折旧：',27,secondary)
        if r['no_holiday']>0:
            text(x+35,y+489,f"每股估值变为 ${r['no_holiday']:.2f}",34)
        else:
            text(x+35,y+489,'股东残值为零（不是股价归零预测）',29)
        change=abs(r['capital_change'])*100
        if t=='NBIS':
            lines=[f'单位收入所需净资本提高约 {change:.1f}%，','即可使估值降至当前股价。','行动：不因本次估值加入高估卖出名单。']
        else:
            lines=[f'单位收入所需净资本减少约 {change:.1f}%，','即可使估值升至当前股价。','行动：仅列条件观察，勿直接照估值设价。']
        for j,line in enumerate(lines): text(x+35,y+556+j*46,line,27,secondary if j<2 else ink)
    text(65,1040,'使用边界',29)
    text(65,1090,'估值不是行权价。先确认愿意减仓的价格，再用最新可成交的期权报价选约。',27,secondary)
    text(65,1137,'本次未刷新其他公司的估值、期权链或张数；原行动卡保留，不与本卡混用。',27,secondary)
    (BASE/'valuation_card.png').parent.mkdir(parents=True,exist_ok=True)
    im.save(BASE/'valuation_card.png')
    cards=[]
    for t,r in data.items():
        cards.append(f'''<article><h2>{t}</h2><dl><dt>最新收盘</dt><dd>${r['close']:.2f}</dd><dt>基准估值</dt><dd>${r['fair']:.2f}</dd><dt>条件评级</dt><dd>{r['verdict']} · 非稳健结论</dd><dt>现价相对基准</dt><dd>{r['over']:+.1%}</dd><dt>不允许投资暂缓时的估值</dt><dd>${r['no_holiday']:.2f}</dd><dt>匹配现价的资本比率变化</dt><dd>{r['capital_change']:+.1%}</dd></dl></article>''')
    doc='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NBIS／CRWV 专项估值补充卡</title><style>
:root{color-scheme:light;--surface:#fcfcfb;--ink:#0b0b0b;--secondary:#52514e;--line:#e1e0d9}body{font-family:system-ui,sans-serif;background:var(--surface);color:var(--ink);margin:3rem;line-height:1.6}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:2rem}article{border:1px solid var(--line);border-radius:12px;padding:2rem}dl{display:grid;grid-template-columns:1fr 1fr}dd{font-variant-numeric:tabular-nums}p,dt{color:var(--secondary)}@media(prefers-color-scheme:dark){:root{color-scheme:dark;--surface:#1a1a19;--ink:#f0efec;--secondary:#c3c2b7;--line:#383835}}
</style><h1>备兑策略 · 专项估值补充卡</h1><p>行情：2026-11-12 收盘；财务基准：2026-09-30。基准值不是概率中位数或精确目标价。</p><section>'''+''.join(cards)+'''</section><p>NBIS：不因本次估值新增高估卖出；CRWV：仅列条件观察。资本效率变化可翻转评级。压力估值为零表示股东残值耗尽，不是预测股价归零。估值不是行权价；未抓新期权链，不提供具体合约。其他公司及原行动卡未更新。</p><p><a href="REPORT.md">完整报告</a> · <a href="valuation.csv">情景数据表</a> · <a href="sensitivity.csv">敏感性数据表</a></p></html>'''
    doc=doc.replace('</h1>', '</h1><p><strong>CRWV 主结论已修订：以下原主值和评级仅保留为历史。请看 <a href="../crwv_alt_2026-11-13/REPORT.md">当前重估报告</a> 与 <a href="../crwv_alt_2026-11-13/valuation_card.png">修订卡</a>。NBIS 本次未重估。</strong></p>')
    (BASE/'valuation_card.html').write_text(doc)
    print(BASE/'valuation_card.png')

if __name__=='__main__': main()
