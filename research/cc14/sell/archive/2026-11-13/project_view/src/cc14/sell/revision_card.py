"""六只专项后的本周行动卡修订；只读上游，另存版本，不覆盖原卡或执行表。"""
from pathlib import Path
import csv
import hashlib
import html
import json
import math
import subprocess
import sys
import re
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import plan as P
from cc14.sell.cards import crop_to_content
ASOF='2026-11-13';REVISION='2026-11-15'
SELL=ROOT/'research/cc14/sell';CARDS=SELL/'cards';OUT=CARDS/f'revision_{REVISION}'
REVIEW=ROOT/'research/valuation/six_review_2026-11-14'
STEM=f'cards_{ASOF}-r2'
NAMES=['INTC','BE','TEM','MRVL','LITE','TSM']
CHROME=Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def esc(s):return html.escape(str(s))
def money(x):return f'{float(x):,.2f}'
def output_csv(name,rows):
    with (OUT/name).open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows)


def build():
    if str(P.ASOF.date())!=ASOF:raise ValueError('本修订只适用指定行情日，不得混入未来周数据')
    v=pd.read_csv(REVIEW/'summary.csv').set_index('ticker')
    b=pd.read_csv(SELL/'user_band/user_band.csv').set_index('ticker')
    pos=pd.read_csv(ROOT/f'data/cc14/refresh/{ASOF}/positions.csv').set_index('ticker')
    man=pd.read_csv(SELL/'plan/management.csv').set_index('ticker')
    events=pd.read_csv(ROOT/f'data/cc14/refresh/{ASOF}/event_calendar.csv')
    summaries=[];legs=[];pool_rows=[]
    for t in NAMES:
        r=v.loc[t];price=float(r.comparison_price);dcf=float(r.fair_mid);earn=float(r.multiple_fair)
        candidate=price>=1.1*dcf and price>=1.1*earn
        gate=1.1*max(dcf,earn) # 两种基准都偏贵的数学边界，不冒充用户批准的唯一停卖价。
        state='估值分歧，暂不据此卖出';selected=[]
        if candidate:
            surf=pd.read_csv(SELL/'options'/f'surface_{t}.csv',parse_dates=['expiry'])
            if set(surf['asof'].astype(str))!={ASOF}:raise ValueError('期权曲面时点不一致')
            cd=P.candidates(surf,dcf*1.1);ce=P.candidates(surf,earn*1.1)
            if set(cd.contract)!=set(ce.contract):raise ValueError('两种基准候选不同，不能省略情景分支')
            c=ce.copy();counts=P.cover_counts(int(pos.loc[t,'shares_13f']))
            if not counts['fits']:raise ValueError('没有覆盖范围内的整数张数')
            alloc=P.legs_alloc(c,counts['n_lo'],counts['n_hi'])
            # 本修订这三只没有跨财报腿；如以后变化，应回正式到期比较流程，不能静默跳过。
            if any(bool(lg['row'].cross_earnings) for lg in alloc['legs']):raise ValueError('需重做跨财报到期比较')
            if alloc['gap20'] or alloc['gap30']:raise ValueError('容量缺口需单独呈现')
            block=events[(events.ticker==t)&events['type'].isin(P.BLOCK_EVENT_TYPES)]
            if any(pd.Timestamp(x)>pd.Timestamp(ASOF) and pd.Timestamp(x)<=max(lg['row'].expiry for lg in alloc['legs']) for x in block.date):
                raise ValueError('候选存在已排定阻断事件')
            for _,x in c.iterrows():pool_rows.append(dict(ticker=t,contract=x.contract,anchor_dcf=dcf*1.1,anchor_earnings=earn*1.1))
            for i,lg in enumerate(alloc['legs']):
                x=lg['row'];op=P.order_prices(x)
                selected.append(dict(ticker=t,tier=lg['tier'],contract=x.contract,expiry=str(x.expiry.date()),strike=float(x.strike),
                    dte=int(x.dte),bid=float(x.bid),ask=float(x.ask),mid=float(x.mid),floor=op['floor'],start=op['limit_start'],lowest=op['limit_lowest'],
                    lots20=alloc['a20'][i],lots30=alloc['a30'][i],oi=int(x.oi),volume=int(x.volume),daily_cap=max(P.BATCH_MIN,int(math.floor(P.BATCH_VOL_FRAC*x.volume))),
                    p_assign=float(x.p_assign_real),annual_bid=float(x.ann_prem_bid),fair_A=float(x.fair_A),tick_class=x.tick_class,
                    quote_asof=ASOF,cross_earnings=bool(x.cross_earnings),price_condition=op['floor']<=float(x.ask)+1e-9,
                    shares_13f=int(pos.loc[t,'shares_13f']),gate=gate))
            state='价格条件较好，开盘复核' if any(x['price_condition'] for x in selected) else '权利金未达底线，等待'
            legs.extend(selected)
        summaries.append(dict(ticker=t,quote_price=float(r.quote_price),comparison_price=price,dcf=dcf,earnings=earn,
            dcf_class=r.verdict,earnings_class=r.multiple_verdict,candidate=candidate,status=state,gate=gate,
            lots20=sum(x['lots20'] for x in selected),lots30=sum(x['lots30'] for x in selected),
            cover20=sum(x['lots20'] for x in selected)*100/int(pos.loc[t,'shares_13f']) if selected else 0.,
            next_earnings=str(man.loc[t,'next_earnings']),earnings_status=str(man.loc[t,'earnings_status'])))
    rest=[dict(ticker=t,price=float(r.price_quote),fair=float(r.fair_mid),over=float(r.over),verdict=r.verdict,
               conditional=str(r.get('special',False)).lower()=='true') for t,r in b.iterrows() if t not in NAMES]
    return summaries,legs,rest,pool_rows


CSS='''
:root{color-scheme:dark;--bg:#0e1828;--panel:#142338;--box:#0b1726;--ink:#f0efec;--muted:#c3c2b7;--accent:#3987e5;--line:#344a64}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:"PingFang SC","Microsoft YaHei",sans-serif;width:1800px;padding:28px;font-size:22px;line-height:1.55}
h1,h2,h3,p{margin:0}h1{font-size:43px;letter-spacing:1px}h2{font-size:28px}h3{font-size:25px}.top,.notice,.card,.rules,.rest{border:1px solid var(--line);border-radius:12px;background:var(--panel)}
.top{padding:22px 26px;border-top:4px solid var(--accent)}.meta{color:var(--muted);margin-top:7px}.notice{padding:14px 24px;margin:16px 0 20px;font-weight:600}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:18px}.card{padding:18px;min-width:0;display:flex;flex-direction:column;gap:13px}
.head{font-size:27px;font-weight:700;padding-bottom:10px;border-bottom:2px solid var(--accent)}.status{font-size:21px}.box{background:var(--box);padding:12px 15px;border-radius:7px}.price{font-size:26px;font-weight:650}.valuation{display:flex;justify-content:space-between;gap:10px}.small{font-size:19px;color:var(--muted)}.sub{font-size:21px;font-weight:600}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:19px}th{font-weight:500;color:var(--muted);font-size:18px}td,th{padding:8px 5px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}td:first-child,th:first-child{text-align:left}.contract-table{font-size:18px}.contract-table th{font-size:17px}.action{margin-top:auto;background:var(--box);padding:13px 15px;border-radius:7px;font-size:21px}.action b{display:block;margin-bottom:5px}.observation{margin-top:18px}.observation .card{gap:10px}.rules,.rest{margin-top:20px;padding:20px 24px}.two{display:grid;grid-template-columns:1fr 1fr;gap:24px}.rules p{margin-top:7px;font-size:21px}.rest h3{margin-bottom:10px}.section{font-size:26px;font-weight:650;margin:18px 0 12px}.foot{text-align:center;font-size:18px;color:var(--muted);padding-top:17px}.label{font-size:19px;color:var(--muted)}.gate{font-size:19px}.watch-note{font-size:22px;min-height:70px}.rest table{font-size:21px}.rest th{font-size:19px}.rest .box{margin-top:12px}.check{font-weight:700}
@media print,(forced-colors:active){.card,.box,.action{border:1px solid currentColor}body{background:white;color:black}.head{border-bottom:double 3px currentColor}}
'''


def render(summary,legs,rest):
    out=[f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>本周备兑期权行动卡·估值修订版</title><style>{CSS}</style></head><body>',
         '<header class="top"><h1>本周备兑期权行动卡 · 估值修订版</h1>',
         f'<div class="meta">行情：{ASOF} 美股收盘　｜　更新：{REVISION}　｜　金额：美元　｜　仅卖已有股票覆盖的看涨期权</div></header>',
         '<div class="notice">本周结论：INTC、BE、TEM 保留偏贵候选；MRVL、LITE、TSM 改为估值分歧观察。不是六只都确认高估。</div>',
         '<div class="section">偏贵候选：两种基准都支持偏贵，是否开仓仍看合约与实时持仓</div><main class="grid">']
    registered=[]
    for r in summary:
        if not r['candidate']:continue
        t=r['ticker'];ls=[x for x in legs if x['ticker']==t]
        expiries=sorted(set(x['expiry'] for x in ls))
        if len(expiries)!=1:raise ValueError('图片需逐行展示不同到期日')
        out += [f'<section class="card" data-ticker="{t}"><div class="head">{t} <span class="status">｜ {esc(r["status"])}</span></div>',
                f'<div class="box"><div class="price">现价 ${money(r["quote_price"])}</div><div class="valuation"><span>现金流基准</span><span>${money(r["dcf"])}</span></div><div class="valuation"><span>盈利倍数基准</span><span>${money(r["earnings"])}</span></div></div>',
                f'<div><div class="sub">到期：{expiries[0]} · 距行情日 {ls[0]["dte"]} 天</div><div class="small">两种估值分别筛选，候选集合一致；沿用原分档规则重选。</div></div>',
                '<table class="contract-table"><thead><tr><th>行权价</th><th>买一／卖一</th><th>底线</th><th>起挂→最低</th><th>参考张数</th></tr></thead><tbody>']
        for x in ls:
            cells=[f'{x["strike"]:g}',f'{x["bid"]:.2f}／{x["ask"]:.2f}',f'{x["floor"]:.2f}',f'{x["start"]:.2f}→{x["lowest"]:.2f}',f'{x["lots20"]:,}']
            out.append('<tr>'+''.join(f'<td>{esc(s)}</td>' for s in cells)+'</tr>')
            registered.append(dict(ticker=t,kind='contract',text=' | '.join(cells)))
        out += ['</tbody></table>',f'<div class="small">历史持仓测算：合计 {r["lots20"]:,} 张，覆盖 {r["cover20"]:.1%}。不是执行账户确认张数。</div>']
        if t=='INTC':note='新增较近的行权价档；其底线高于买一，不能保证成交。其余两档也须开盘重新核价。'
        else:note='各档模型底线均高于卖一；按这份收盘报价不会成交，不追价、不降低底线。'
        out += [f'<div class="action"><b>行动：{esc(note)}</b>',
                f'<div>财报：{r["next_earnings"]}（{esc(r["earnings_status"])}），本次合约到期后。</div>',
                f'<div class="gate">两法均偏贵的边界：${money(r["gate"])}<br>低于此值应重审候选；不是已批准的系统停卖价。</div></div></section>']
    out += ['</main><div class="section">估值分歧观察：不继续展示旧推荐合约，也不代表确定便宜</div><div class="grid observation">']
    notes={'MRVL':'现金流法与盈利倍数法结论不同；不能再仅凭历史估值中点自动列入卖出名单。',
           'LITE':'历史债转股会计损失不等于当前经营能力；独立价值与换股完成价值必须分开。',
           'TSM':'现金流法仅刚越过高估门槛，盈利法方向不同；不把存托凭证溢价算作公司高估。'}
    for r in summary:
        if r['candidate']:continue
        t=r['ticker'];out += [f'<section class="card" data-ticker="{t}"><div class="head">{t} <span class="status">｜ 估值有分歧，先观察</span></div>',
            f'<div class="box"><div class="price">美股报价 ${money(r["quote_price"])}</div>']
        if t=='TSM':out.append(f'<div>估值比较价：本地股折算 ${money(r["comparison_price"])}</div>')
        out += [f'<div class="valuation"><span>现金流基准 · {r["dcf_class"]}</span><span>${money(r["dcf"])}</span></div>',
                f'<div class="valuation"><span>盈利倍数基准 · {r["earnings_class"]}</span><span>${money(r["earnings"])}</span></div></div>',
                f'<div class="watch-note">{notes[t]}</div><div class="action"><b>行动：暂不依据估值新卖</b>不沿用旧行权价、旧停止价和旧候选张数。若因其他减仓理由卖出，行权价另经交易系统认可。</div></section>']
    out += ['</div><section class="rules"><h2>统一口径与使用条件</h2><div class="two"><div>',
            '<p>• 用户上下各一成的数值分类不变。本卡按两种基准是否均偏贵保留候选，分歧另列。</p>',
            '<p>• 两种估值共享经营预测，只是终值方法不同；没有把它们平均成新的合理中点。</p>',
            '<p>• 图中边界是两种基准较高值乘以一加一成，仅作重审提示；旧单点停止价不再沿用。</p>',
            '<p>• 各行权价须获交易系统认可。候选通过不等于可以直接下单；无足额股票不得卖出。</p>',
            '</div><div>',
            '<p>• 表内权利金按每股显示；一张对应一百股。参考张数按历史持仓的两成覆盖测算。</p>',
            '<p>• 目标覆盖两至三成；增加到上限须重新分配，并遵守未平仓容量与每日成交量限制。</p>',
            '<p>• 挂单不得低于模型底线。开盘后按盈透证券实时买卖价、剩余期限和事件重算。</p>',
            '<p>• FORM、HBM 缺本期有效期权报价，禁止沿用旧报价；本图未重新抓取行情。</p>',
            '</div></div></section><section class="rest"><h2>其余股票：本期不因估值新卖备兑</h2><div class="two">']
    for verdict,label in [('合理','估值合理'),('偏便宜','估值偏低')]:
        rr=[x for x in rest if x['verdict']==verdict]
        out += [f'<div class="box"><h3>{label} · {len(rr)} 只</h3><table><thead><tr><th>股票</th><th>现价</th><th>采用基准</th><th>偏离</th></tr></thead><tbody>']
        for r in rr:
            cells=[r['ticker'],money(r['price']),money(r['fair']),f'{r["over"]:+.1%}']
            out.append('<tr>'+''.join('<td>'+esc(s)+'</td>' for s in cells)+'</tr>')
            registered.append(dict(ticker=r['ticker'],kind='other',text=' | '.join(cells)))
        out.append('</tbody></table></div>')
    out += ['</div><p class="small">其余股票沿用本期已发布估值，未在六只专项中重估。NBIS、CRWV 是有条件专项值，不是确定目标价；MXL 实际持股以执行账户为准。</p></section>',
            f'<footer class="foot">来源：本项目六只估值复核、{ASOF} 期权曲面及本期估值表。报价非实时；原版保留，本图替代其六只偏贵标签的确定式解读。未下单。</footer>',
            '<script>document.fonts.ready.then(()=>{let bad=[...document.querySelectorAll(".card,td,th,.top,.notice")].filter(e=>e.scrollWidth>e.clientWidth+2).map(e=>e.tagName+":"+e.textContent.slice(0,50));document.body.setAttribute("data-overflow",JSON.stringify(bad));document.body.setAttribute("data-height",document.body.scrollHeight)})</script></body></html>']
    return ''.join(out),registered


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    summary,legs,rest,pools=build()
    output_csv('summary.csv',summary);output_csv('contracts.csv',legs);output_csv('other_valuations.csv',rest);output_csv('candidate_checks.csv',pools)
    text,registered=render(summary,legs,rest);output_csv('display_rows.csv',registered)
    page=CARDS/f'{STEM}.html';png=CARDS/f'{STEM}.png';page.write_text(text)
    rendered=subprocess.run([str(CHROME),'--headless=new','--disable-gpu','--hide-scrollbars','--force-device-scale-factor=2',
        '--window-size=1800,3400','--virtual-time-budget=1500','--dump-dom',f'--screenshot={png}',page.as_uri()],capture_output=True,text=True,check=True,timeout=120)
    dom=rendered.stdout
    match=re.search(r'data-overflow="([^"]*)"',dom)
    if not match:raise ValueError('无法取得浏览器布局检查')
    overflow=json.loads(html.unescape(match.group(1)))
    height=int(re.search(r'data-height="(\d+)"',dom).group(1))
    if overflow or height>=3400:raise ValueError((overflow,height))
    crop_to_content(png)
    from PIL import Image
    size=Image.open(png).size
    (OUT/'layout_check.json').write_text(json.dumps(dict(overflow=overflow,css_height=height,png_width=size[0],png_height=size[1]),indent=2)+'\n')
    lines=['# 本周行动卡：六只专项后的修订版','',f'行情：{ASOF}；图片更新：{REVISION}。原图保留，未覆盖现行 user_band、plan 或旧 card manifest。',
           '', '## 1. 修订名单与估值', '', '| 股票 | 报价 | 比较价 | 现金流基准 | 盈利倍数基准 | 状态 | 两法均偏贵边界 |', '|---|---:|---:|---:|---:|---|---:|']
    for r in summary:lines.append('| '+' | '.join([r['ticker']]+[money(r[k]) for k in ['quote_price','comparison_price','dcf','earnings']]+[r['status'],money(r['gate']) if r['candidate'] else '不适用'])+' |')
    lines += ['', '边界为两种基准较高值乘以一加一成，只作重新审查提示，不是新批准的系统停卖价。没有取任意平均。三只观察名字不显示原推荐合约；其余公司的估值不重算。',
              '', '## 2. 条件合约', '', '| 股票·到期·行权价 | 买一 | 卖一 | 底线 | 起挂 | 最低 | 参考两成张数 | 三成上限张数 | 单日张数上限 |', '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for x in legs:
        key=f'{x["ticker"]}·{x["expiry"]}·{x["strike"]:g}'
        cells=[key]+[money(x[k]) for k in ['bid','ask','floor','start','lowest']]+[str(x[k]) for k in ['lots20','lots30','daily_cap']]
        lines.append('| '+' | '.join(cells)+' |')
    lines += ['', '候选分别按两种基准的一成高估边界筛选，候选池相同才合并展示；不将新估值硬套进旧推荐。到期、分档、容量与价差选择沿用原计划纯函数。',
              '期权模型底线的漂移使用无风险利率，与股票合理中点无直接关系；报价及模型底线读同一期曲面，核查器再从模型参数复算底价。开盘必须核对执行账户实时持仓、认可行权价和实时权利金。',
              '', '## 3. 文件与复算', '', f'- 图片：`../{STEM}.png`；可选文字版：`../{STEM}.html`。',
              '- 数据：`summary.csv`、`contracts.csv`、`other_valuations.csv`；布局：`layout_check.json`；逐行转录：`display_rows.csv`。',
              '- 构建：`src/cc14/sell/revision_card.py`；只读核查：`src/cc14/sell/verify_revision_card.py`。总核查入口也包含本修订。',
              '- 本次没有重新抓取数据，不更新其他公司估值、不改既有冻结输入、不下单。后续周更不能在新行情下原地重跑本期修订。','']
    (OUT/'README.md').write_text('\n'.join(lines))
    inputs=[REVIEW/'summary.csv',REVIEW/'manifest.json',SELL/'user_band/user_band.csv',SELL/'plan/management.csv',
            ROOT/f'data/cc14/refresh/{ASOF}/positions.csv',ROOT/f'data/cc14/refresh/{ASOF}/event_calendar.csv',SELL/'options/run_manifest.json']
    inputs += [SELL/'options'/f'surface_{t}.csv' for t in ['INTC','BE','TEM']]
    inputs += [ROOT/f'data/cc14/chains/{ASOF}/{t}.parquet' for t in ['INTC','BE','TEM']]
    code=[Path(__file__),ROOT/'src/cc14/sell/verify_revision_card.py',ROOT/'src/cc14/sell/plan.py',ROOT/'src/cc14/sell/cards.py']
    outputs=[p for p in OUT.iterdir() if p.is_file() and p.name not in {'run_manifest.json','V_status_revision_card.json','verification_checks.csv'}]+[page,png]
    manifest=dict(asof=ASOF,revision=REVISION,inputs={str(p.relative_to(ROOT)):sha(p) for p in inputs},
                  code={str(p.relative_to(ROOT)):sha(p) for p in code},outputs={str(p.relative_to(ROOT)):sha(p) for p in outputs})
    (OUT/'run_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    print('rendered',png.relative_to(ROOT),size,'overflow',overflow)
    for x in legs:print(x['ticker'],x['expiry'],x['strike'],x['floor'],x['lots20'])


if __name__=='__main__':main()
