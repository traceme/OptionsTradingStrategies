"""按一个月前的卡片样式重排本周修订数据；不重估、不重新选约、不覆盖旧版。"""
from pathlib import Path
import argparse
import csv
import hashlib
import html
import json
import math
import re
import subprocess
import sys
import pandas as pd
from bs4 import BeautifulSoup
from PIL import Image
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell.cards import CSS as OLD_CSS,crop_to_content
SELL=ROOT/'research/cc14/sell';CARDS=SELL/'cards'
BASE=CARDS/'revision_2026-11-15';OUT=CARDS/'classic_2026-11-15'
ASOF='2026-11-13';REVISION='2026-11-15';STEM=f'cards_{ASOF}-r3'
STYLE_REFERENCE=CARDS/'cards_2026-10-14.png'
COLORS={'有条件卖':'#0ca30c','先等待':'#ec835a','先观察':'#fab219'}
NAMES=['INTC','BE','TEM','MRVL','LITE','TSM']
CHROME=Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def px(v):return f'{float(v):,.2f}'
def yes(v):return str(v).lower() in ('true','1')
def esc(v):return html.escape(str(v))
def save_csv(name,rows):
    with (OUT/name).open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows)


def contrast(a,b):
    def lum(s):
        vals=[int(s[i:i+2],16)/255 for i in (1,3,5)]
        vals=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in vals]
        return sum(x*w for x,w in zip(vals,[.2126,.7152,.0722]))
    x,y=sorted([lum(a),lum(b)])
    return (y+.05)/(x+.05)


def assemble():
    summary=pd.read_csv(BASE/'summary.csv').set_index('ticker');contracts=pd.read_csv(BASE/'contracts.csv')
    others=pd.read_csv(BASE/'other_valuations.csv')
    cards=[];metrics=[]
    for t in NAMES:
        r=summary.loc[t];candidate=yes(r.candidate);price=float(r.comparison_price)
        box=([f'存托凭证 ${px(r.quote_price)}（本地股折算 ${px(price)}）'] if t=='TSM' else [f'现价 ${px(r.quote_price)} ｜ '+('两种基准均偏贵' if candidate else '估值方法有分歧')])
        box += [f'现金流基准 ${px(r.dcf)} ｜ 盈利基准 ${px(r.earnings)}']
        ls=contracts[contracts.ticker==t].sort_values('strike');contract=[];notes=[];act=[]
        if candidate:
            if ls.empty:raise ValueError('候选没有已核对合约')
            surface=pd.read_csv(SELL/'options'/f'surface_{t}.csv')
            for x in ls.itertuples():
                matched=surface[surface.contract==x.contract]
                if len(matched)!=1:raise ValueError('代表合约无法唯一匹配曲面')
                s=matched.iloc[0]
                metrics.append(dict(ticker=t,contract=x.contract,representative=x.contract==ls.iloc[0].contract,
                    expiry=x.expiry,strike=x.strike,iv=float(s.iv_K),spread=float(s.spread_pct),p_assign=x.p_assign,
                    annual_bid=x.annual_bid,premium_per_contract=x.bid*100,effective_price=x.strike+x.lowest,
                    effective_vs_price=(x.strike+x.lowest)/price-1,days20=math.ceil(x.lots20/x.daily_cap)))
            x=ls.iloc[0];m=next(m for m in metrics if m['ticker']==t and m['representative'])
            waiting=bool((ls.floor>ls.ask+1e-9).all());status='先等待' if waiting else '有条件卖'
            contract=[f'隐含波动 {m["iv"]:.0%} ｜ 年化权利金 {m["annual_bid"]:.0%}',
                      f'{x.expiry.replace("-","/")} 到期 · 行权价 {x.strike:g} · {int(x.dte)} 天',
                      f'买一 {x.bid:.2f} ／ 卖一 {x.ask:.2f} ｜ 价差 {m["spread"]:.0%}',
                      f'买一参考：每张 ${m["premium_per_contract"]:,.0f} ｜ 被行权概率 {m["p_assign"]:.0%}']
            notes=[f'若按最低挂价成交后被行权＝以 {px(m["effective_price"])} 卖出（比现价高 {m["effective_vs_price"]:.0%}）']
            if waiting:notes.append(f'底线 {x.floor:.2f} 高于卖一 {x.ask:.2f}，按本期报价卖不出')
            else:notes.append(f'{x.strike:g} 档底线 {x.floor:.2f} 高于买一 {x.bid:.2f}，须等对手成交')
            notes += [f'这几档未平仓共 {int(ls.oi.sum()):,} 张，最宽价差 {max(m["spread"] for m in metrics if m["ticker"]==t):.0%}',
                      f'财报 {r.next_earnings.replace("-","/")}（{r.earnings_status}）在到期后']
            act=[f'等待报价达到底线；候选共 {int(r.lots20):,} 张' if waiting else f'开盘核验后可研究卖出，共 {int(r.lots20):,} 张（参考覆盖 {r.cover20:.0%}）']
            for x in ls.itertuples():
                m=next(m for m in metrics if m['contract']==x.contract)
                split=f'（分 {m["days20"]} 天）' if m['days20']>1 else ''
                act.append(f'{x.expiry.replace("-","/")} · {x.strike:g} 档 {int(x.lots20):,} 张{split}：'+
                    (f'底线 {x.floor:.2f}' if waiting else f'{x.start:.2f}→{x.lowest:.2f}，底线 {x.floor:.2f}'))
            act += [f'股价低于 ${px(r.gate)} 时重审“两法均偏贵”', '此为观察边界，不是已批准的系统停卖价']
        else:
            status='先观察'
            contract=[f'现金流法偏离 {price/r.dcf-1:+.2%}（{r.dcf_class}）',
                      f'盈利倍数法偏离 {price/r.earnings-1:+.2%}（{r.earnings_class}）',
                      '本期不据估值分歧给出卖出合约', '不引用旧权利金、旧行权价或旧候选张数']
            notes={'MRVL':['盈利倍数法可以支持现价，现金流法较低','与 LITE 的换股完成价值须另列，不能混用'],
                   'LITE':['历史债转股会计损失不代表当前经营能力','独立经营与换股完成价值必须分开'],
                   'TSM':['现金流法仅刚越过一成门槛，结论不稳健','估值按本地股，不把存托凭证溢价算作高估']}[t]
            act=['暂不依据估值新卖备兑','原“确定偏贵”标签撤回，不代表确定便宜',
                 '不沿用旧停止价；经营或资本事项变化时重估','若另有减仓理由，行权价须经交易系统认可']
        cards.append(dict(ticker=t,status=status,box=box,contract=contract,notes=notes,act=act))
    legend=['覆盖持仓 20%–30%；1 张＝100 股。卡上张数先列两成参考规模',
            '张数按历史持仓测算，不代表执行账户；开仓前核对实时持仓',
            '期限约一至两个月；每档写完整到期日，跨年度不省略年份',
            '隐含波动：期权价格里含的年化波动；不是确定收益',
            '年化权利金：买一价÷现价×365÷距到期天数，仅为毛收入参考',
            '被行权概率：模型估计到期价高于行权价的概率，不是保证',
            '箭头：从起挂价逐步降到最低价；起点不低于底线',
            '底线：模型公允价＋费用；报价变化后须重新计算',
            '估值上下各一成的数值分类不变；本卡只保留两种基准均偏贵的候选',
            '两种基准共享经营预测、终值方法不同；不平均成新的合理中点',
            '观察边界＝两种基准较高值×1.1；不替代获认可的系统停卖规则',
            'FORM、HBM 缺本期有效期权报价，不沿用旧报价',
            '行权价须经交易系统认可；下单前用盈透证券实时报价重算',
            'NBIS、CRWV 沿用本期有条件专项值；其余公司的估值未在本次重估']
    return cards,metrics,others,legend


def document(cards,others,legend):
    css=OLD_CSS+'''.title{font-size:42px}.head{font-size:27px}.dot[data-status="有条件卖"]{border-radius:50%}.dot[data-status="先等待"]{border-radius:4px}.dot[data-status="先观察"]{border-radius:3px;transform:rotate(45deg);width:19px;height:19px;margin:2px}.meta{font-size:18px}.tag{font-size:17px;color:#c6d3e6}.act .h b{color:#e6edf7}@media print,(forced-colors:active){.head,.act{border:2px solid currentColor}.dot{outline:2px solid currentColor}}'''
    out=[f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>本周备兑期权行动卡·经典版</title><style>{css}</style></head><body>',
         '<div class="top"><div class="title">本周备兑期权行动卡</div><div class="meta">',
         f'<div>更新：{REVISION} ｜ 行情：{ASOF} 美股收盘 ｜ 金额：美元</div>',
         '<div>三只偏贵候选，三只估值分歧观察；沿用一个月前的卡片布局与信息结构。</div>',
         '<div>开盘核验实时持仓、行权价与权利金；旧停止价不再沿用。</div></div></div><div class="grid">']
    lines=[]
    for c in cards:
        t=c['ticker'];color=COLORS[c['status']]
        out.append(f'<section class="card" data-ticker="{t}" style="--c:{color}"><div class="head"><span class="dot" data-status="{c["status"]}"></span><span>{t} — {c["status"]}</span></div>')
        for block,cls in [('box','box'),('contract','sec'),('notes','notes'),('act','act')]:
            out.append(f'<div class="{cls}" data-block="{block}">')
            for i,text in enumerate(c[block]):
                lines.append(dict(ticker=t,block=block,order=i,text=text))
                out.append((f'<div class="h"><b>行动：</b>{esc(text)}</div>' if block=='act' and i==0 else f'<div>{esc(text)}</div>'))
            out.append('</div>')
        out.append('</section>')
    out += ['<section class="card" style="--c:#3987e5;grid-column:span 3"><div class="head"><span class="dot"></span><span>统一口径与使用条件</span></div><div class="legend two">']
    for i,text in enumerate(legend):
        out.append('<div>'+esc(text)+'</div>');lines.append(dict(ticker='统一口径',block='legend',order=i,text=text))
    out += ['</div></section></div>',f'<section class="others"><div class="ttl">其余 {len(others)} 只：本期不因估值新卖备兑</div><div class="cols">']
    for verdict,label,color in [('合理','估值合理','#0ca30c'),('偏便宜','估值偏低','#3987e5')]:
        group=others[others.verdict==verdict]
        out += [f'<div class="grp" style="--c:{color}"><div class="gh">{label} · {len(group)} 只</div><table><thead><tr><th>股票</th><th>现价</th><th>采用基准</th><th>偏离</th></tr></thead><tbody>']
        for r in group.itertuples():
            cells=[r.ticker,px(r.price),px(r.fair),f'{r.over:+.1%}']
            out.append('<tr>'+''.join('<td>'+esc(x)+'</td>' for x in cells)+'</tr>')
            lines.append(dict(ticker=r.ticker,block='other',order=0,text=' ｜ '.join(cells)))
        out.append('</tbody></table></div>')
    out += ['</div><div class="fn">NBIS、CRWV 为有条件专项估值，不是确定目标价；MXL 实际持股以执行账户为准。绿色圆点＝有条件卖，橙色方点＝等权利金，黄色菱形＝估值分歧观察。</div></section>',
            '<div class="foot">来源：本期估值修订、芝加哥期权交易所报价、公司申报与一致预期。权利金按每股显示；报价非实时，未下单。原版及上一修订版均保留。</div>',
            '<script>document.fonts.ready.then(()=>{const bad=[...document.querySelectorAll(".card,td,th,.top,.title")].filter(e=>e.scrollWidth>e.clientWidth+2).map(e=>e.tagName+":"+e.textContent.slice(0,40));document.body.setAttribute("data-overflow",JSON.stringify(bad));document.body.setAttribute("data-height",document.body.scrollHeight)})</script></body></html>']
    return ''.join(out),lines


def build():
    OUT.mkdir(parents=True,exist_ok=True)
    base=json.loads((BASE/'run_manifest.json').read_text())
    if base['asof']!=ASOF:raise ValueError('行情日期不匹配')
    for bucket in ['inputs','code','outputs']:
        for rel,h in base[bucket].items():
            if sha(ROOT/rel)!=h:raise ValueError('上版修订输入/代码/输出已变化: '+rel)
    cards,metrics,others,legend=assemble();page,lines=document(cards,others,legend)
    (OUT/'cards_data.json').write_text(json.dumps(cards,ensure_ascii=False,indent=2)+'\n')
    save_csv('metrics.csv',metrics);save_csv('display_lines.csv',lines)
    (CARDS/f'{STEM}.html').write_text(page)
    result=subprocess.run([str(CHROME),'--headless=new','--disable-gpu','--hide-scrollbars','--force-device-scale-factor=2',
        '--window-size=1800,3400','--virtual-time-budget=1500','--dump-dom',f'--screenshot={CARDS/f"{STEM}.png"}',(CARDS/f'{STEM}.html').as_uri()],
        check=True,capture_output=True,text=True,timeout=120)
    overflow=json.loads(html.unescape(re.search(r'data-overflow="([^"]*)"',result.stdout).group(1)))
    height=int(re.search(r'data-height="(\d+)"',result.stdout).group(1))
    if overflow or height>=3400:raise ValueError((overflow,height))
    crop_to_content(CARDS/f'{STEM}.png');size=Image.open(CARDS/f'{STEM}.png').size
    (OUT/'layout_check.json').write_text(json.dumps(dict(overflow=overflow,css_height=height,png_size=size),indent=2)+'\n')
    palette=dict(role='status borders plus icons and labels; not categorical series',background='#1b2f4b',
                 status_contrast={k:contrast(v,'#1b2f4b') for k,v in COLORS.items()},text_contrast=contrast('#e6edf7','#1b2f4b'))
    (OUT/'palette_check.json').write_text(json.dumps(palette,ensure_ascii=False,indent=2)+'\n')
    if min(palette['status_contrast'].values())<3 or palette['text_contrast']<4.5:raise ValueError('对比度不足')
    report=['# 本周备兑期权行动卡：经典版','',f'更新 {REVISION}；行情 {ASOF}。版式参考原图，数据沿用本周估值修订及重新分档结果，不使用一个月前的价格。',
            '', '## 1. 卡片文字与数字登记','']
    for c in cards:
        report += ['### '+c['ticker'],'']
        for block in ['box','contract','notes','act']:report += ['- '+s for s in c[block]]
        report.append('')
    report += ['### 统一口径','']+['- '+s for s in legend]
    report += ['', '### 其余股票','']+['- '+r['text'] for r in lines if r['block']=='other']
    report += ['', '## 2. 来源与复算','',f'- 风格参考：`../{STYLE_REFERENCE.name}`。新图片：`../{STEM}.png`；文字版：`../{STEM}.html`。',
               '- 合约和估值：上一修订目录的 summary.csv、contracts.csv、other_valuations.csv；补充隐含波动与价差来自同一期期权曲面。',
               '- 旧“可以卖”的标题改为“有条件卖”，避免将延迟报价条件误写为已获准交易；候选及张数不变。',
               '- 颜色只表示状态，配合圆形/方形/菱形及文字标签；文字不使用状态色。',
               '- 脚本：`src/cc14/sell/classic_card.py`；加 `--verify` 只核查、不重画。采用项目指定解释器并加 `-I -W ignore`。',
               '- 新版本另存，旧图、上版修订、现行选约表及冻结输入均不覆盖。下单前仍须核对账户持仓、行权价与报价。','']
    (OUT/'README.md').write_text('\n'.join(report))
    inputs=[BASE/'summary.csv',BASE/'contracts.csv',BASE/'other_valuations.csv',BASE/'run_manifest.json',STYLE_REFERENCE]
    inputs += [SELL/'options'/f'surface_{t}.csv' for t in ['INTC','BE','TEM']]
    code=[Path(__file__),ROOT/'src/cc14/sell/cards.py']
    outputs=[p for p in OUT.iterdir() if p.is_file() and p.name not in {'run_manifest.json','verification_checks.csv','V_status_classic_card.json'}]+[CARDS/f'{STEM}.html',CARDS/f'{STEM}.png']
    (OUT/'run_manifest.json').write_text(json.dumps(dict(asof=ASOF,revision=REVISION,inputs={str(p.relative_to(ROOT)):sha(p) for p in inputs},
        code={str(p.relative_to(ROOT)):sha(p) for p in code},outputs={str(p.relative_to(ROOT)):sha(p) for p in outputs}),ensure_ascii=False,indent=2)+'\n')
    print('rendered',CARDS/f'{STEM}.png',size,'overflow',overflow)


def verify():
    checks=[]
    def check(key,ok):checks.append(dict(check=key,passed=bool(ok)))
    def close(key,x,y):check(key,math.isclose(float(x),float(y),rel_tol=1e-9,abs_tol=1e-8))
    m=json.loads((OUT/'run_manifest.json').read_text())
    for bucket in ['inputs','code','outputs']:
        for rel,h in m[bucket].items():check(bucket+':'+rel,(ROOT/rel).is_file() and sha(ROOT/rel)==h)
    contracts=pd.read_csv(BASE/'contracts.csv').set_index('contract');summ=pd.read_csv(BASE/'summary.csv').set_index('ticker')
    metric=pd.read_csv(OUT/'metrics.csv');cards=json.loads((OUT/'cards_data.json').read_text())
    check('same selected contracts',set(metric.contract)==set(contracts.index) and len(metric)==len(contracts))
    for x in metric.itertuples():
        src=contracts.loc[x.contract];t=x.ticker
        s=pd.read_csv(SELL/'options'/f'surface_{t}.csv').set_index('contract').loc[x.contract]
        for k,v in [('iv',s.iv_K),('spread',(src.ask-src.bid)/src.mid),('annual_bid',src.bid/summ.loc[t,'quote_price']*365/src.dte),
                    ('p_assign',s.p_assign_real),('premium_per_contract',src.bid*100),('effective_price',src.strike+src.lowest),
                    ('effective_vs_price',(src.strike+src.lowest)/summ.loc[t,'quote_price']-1),('days20',math.ceil(src.lots20/src.daily_cap))]:
            close(x.contract+'.'+k,getattr(x,k),v)
        close(x.contract+'.probability upstream',x.p_assign,src.p_assign)
    soup=BeautifulSoup((CARDS/f'{STEM}.html').read_text(),'html.parser');text=soup.get_text(' ',strip=True)
    check('six names only',set(c['ticker'] for c in cards)==set(NAMES) and len(cards)==6)
    for c in cards:
        t=c['ticker'];r=summ.loc[t];node=soup.find(attrs={'data-ticker':t});check(t+'.card',node is not None)
        if node is None:continue
        body=node.get_text(' ',strip=True)
        expected='先观察' if not yes(r.candidate) else ('先等待' if '等待' in r.status else '有条件卖')
        check(t+'.status',c['status']==expected)
        for k in ['quote_price','dcf','earnings']:check(t+'.value.'+k,px(r[k]) in body)
        if yes(r.candidate):
            group=metric[metric.ticker==t];rep=group[group.representative.map(yes)]
            check(t+'.one representative',len(rep)==1)
            x=rep.iloc[0];check(t+'.nearest strike',x.strike==group.strike.min())
            for value in [f'{x.iv:.0%}',f'{x.annual_bid:.0%}',f'{x.p_assign:.0%}',f'{x.premium_per_contract:,.0f}',px(x.effective_price)]:check(t+'.representative.'+value,value in body)
            selected=contracts[contracts.ticker==t]
            for key,row in selected.iterrows():
                check(key+'.action line',any(row.expiry.replace('-','/') in line and f'{row.strike:g} 档 {int(row.lots20):,} 张' in line and f'底线 {row.floor:.2f}' in line for line in c['act']))
            check(t+'.not approved stop','不是已批准的系统停卖价' in body)
        else:check(t+'.no option metrics','年化权利金' not in body and '不引用旧权利金' in body)
    report=(OUT/'README.md').read_text();registry=list(csv.DictReader((OUT/'display_lines.csv').open()))
    for i,r in enumerate(registry):
        check(f'doc.{i}',r['text'] in report)
        if r['block']=='other':
            values=r['text'].split(' ｜ ')
            check(f'html.{i}',any([td.get_text(strip=True) for td in tr.find_all('td')]==values for tr in soup.select('.others tr')))
        else:check(f'html.{i}',r['text'] in text)
    check('full 18 coverage',set(summ.index)|set(pd.read_csv(BASE/'other_valuations.csv').ticker)==set(r['ticker'] for r in registry if r['ticker']!='统一口径'))
    check('Chinese option terms',not re.search(r'\b(?:IV|Bid|Ask|DCF|DTE|OI|ADR)\b|\bC\d+\b|Δ',text))
    layout=json.loads((OUT/'layout_check.json').read_text());size=Image.open(CARDS/f'{STEM}.png').size
    check('layout',not layout['overflow'] and layout['css_height']<3400 and size==tuple(layout['png_size']) and size[0]==3600)
    for state,color in COLORS.items():check('status contrast '+state,contrast(color,'#1b2f4b')>=3)
    check('text contrast',contrast('#e6edf7','#1b2f4b')>=4.5)
    save_csv('verification_checks.csv',checks)
    failed=[x for x in checks if not x['passed']]
    (OUT/'V_status_classic_card.json').write_text(json.dumps(dict(status='failed' if failed else 'passed',checks=len(checks),failures=failed),ensure_ascii=False,indent=2)+'\n')
    for x in failed[:20]:print(x)
    print('classic_card', 'failed' if failed else 'passed', f'{len(checks)-len(failed)}/{len(checks)}')
    return bool(failed)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--verify',action='store_true');args=parser.parse_args()
    if args.verify:sys.exit(verify())
    build();sys.exit(verify())
