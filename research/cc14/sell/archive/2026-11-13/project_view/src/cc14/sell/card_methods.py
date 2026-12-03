"""在经典版行动卡中追加短方法说明；原数据、合约和文字保持不变。"""
from pathlib import Path
import argparse
import csv
import hashlib
import html
import json
import re
import subprocess
import sys
from bs4 import BeautifulSoup
from PIL import Image
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell.cards import crop_to_content
CARDS=ROOT/'research/cc14/sell/cards';BASE=CARDS/'classic_2026-11-15'
OUT=CARDS/'methods_2026-11-15';ASOF='2026-11-13'
SOURCE=CARDS/f'cards_{ASOF}-r3.html';STEM=f'cards_{ASOF}-r4'
ASSUMPTIONS=ROOT/'research/valuation/six_review_2026-11-14/assumptions.json'
CHROME=Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
LIMIT=300


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def method_rows():
    a=json.loads(ASSUMPTIONS.read_text())
    periods={len(v['base']['growth_after_first'])+1 for v in a['companies'].values()}
    if len(periods)!=1:raise ValueError('各公司显式期不同，说明须分别处理')
    years=periods.pop()
    descriptions=[('方法一 · 现金流折现法',
        f'预测未来{years}年的收入及扣除经常性股权薪酬后的营业利润，减现金税、净资本开支和新增营运资金，得到企业自由现金流。终值现金流为稳态税后营业利润×（1−长期增长率÷资本回报率），再按永续增长公式资本化。折现后加非经营资产，经普通股、转债及其他索偿分配，求出每股价值。核心变量是增长、利润率、投入强度与折现率；本次折现率采用偏保守的全权益要求回报代理，并非精确加权资本成本。'),
        ('方法二 · 中期盈利倍数法',
         '将同一经营预测下的中期经济营业利润，乘以假定的企业价值／营业利润倍数，得到退出企业价值；折现并加此前自由现金流现值，再通过同一资本结构桥换算每股价值。倍数隐含退出后的增长、资本回报和再投资要求，是研究假设，并非已观察到的交易报价。它只更换终值闭合方式，应视为方法敏感性检验，而非第二份独立证据。两法不机械平均；本卡仅保留两种基准均判偏贵的候选。')]
    rows=[dict(title=title,text=text,char_count=len(title)+len(text),limit=LIMIT) for title,text in descriptions]
    if any(r['char_count']>LIMIT for r in rows):raise ValueError('说明超出字符限制')
    return rows


def build():
    OUT.mkdir(parents=True,exist_ok=True)
    manifest=json.loads((BASE/'run_manifest.json').read_text())
    for kind in ['inputs','code','outputs']:
        for rel,digest in manifest[kind].items():
            if sha(ROOT/rel)!=digest:raise ValueError('经典版基础已变化: '+rel)
    methods=method_rows()
    with (OUT/'methods.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(methods[0]),lineterminator='\n');w.writeheader();w.writerows(methods)
    style='''\n.method-columns{display:grid;grid-template-columns:1fr 1fr;gap:24px;padding:4px 10px 10px}.method-box{background:#0b1626;border:1px solid #2b4466;border-radius:8px;padding:14px 18px;min-width:0}.method-title{font-size:22px;font-weight:700;color:#e6edf7;margin-bottom:9px}.method-body{font-size:19px;line-height:1.8;color:#d5deeb;text-align:justify}\n'''
    panel='<section id="valuation-methods" class="card" style="--c:#3987e5;grid-column:span 3"><div class="head"><span class="dot"></span><span>两种估值方法 · 简要说明</span></div><div class="method-columns">'
    for r in methods:
        panel+=f'<div class="method-box"><div class="method-title">{html.escape(r["title"])}</div><div class="method-body">{html.escape(r["text"])}</div></div>'
    panel+='</div></section>'
    original=SOURCE.read_text();marker='<section class="card" style="--c:#3987e5;grid-column:span 3">'
    if original.count(marker)!=1 or original.count('</style>')!=1:raise ValueError('经典版插入点不唯一')
    page=original.replace('</style>',style+'</style>',1).replace(marker,panel+marker,1)
    target=CARDS/f'{STEM}.html';png=CARDS/f'{STEM}.png';target.write_text(page)
    rendered=subprocess.run([str(CHROME),'--headless=new','--disable-gpu','--hide-scrollbars','--force-device-scale-factor=2',
        '--window-size=1800,3400','--virtual-time-budget=1500','--dump-dom',f'--screenshot={png}',target.as_uri()],check=True,capture_output=True,text=True,timeout=120)
    overflow=json.loads(html.unescape(re.search(r'data-overflow="([^"]*)"',rendered.stdout).group(1)))
    height=int(re.search(r'data-height="(\d+)"',rendered.stdout).group(1))
    if overflow or height>=3400:raise ValueError((overflow,height))
    crop_to_content(png);size=Image.open(png).size
    (OUT/'layout_check.json').write_text(json.dumps(dict(overflow=overflow,css_height=height,png_size=size),indent=2)+'\n')
    lines=['# 经典版行动卡：追加估值方法说明','',f'行情仍为 {ASOF}，只在经典版图片中添加说明；原估值、合约、参考张数和风险提示不变。',
           '', '## 1. 方法说明','', '| 方法 | 简要介绍 | 含标题字符数 | 上限 |', '|---|---|---:|---:|']
    for r in methods:lines.append(f'| {r["title"]} | {r["text"]} | {r["char_count"]} | {r["limit"]} |')
    lines += ['', '字符数包含标题、正文、标点、数字及空格，比仅计算中文字更严格。方法说明不是增加新估值，也没有修改筛选规则。',
              '', '## 2. 文件与复算','',f'- 图片：`../{STEM}.png`；文字版：`../{STEM}.html`；来源：`../{SOURCE.name}`。',
              '- 构建：`src/cc14/sell/card_methods.py`；加 `--verify` 只核查。使用项目指定解释器及 `-I -W ignore`。',
              '- 字数与文案在 `methods.csv`，原卡逐字保留由独立比对检查；截图没有横向溢出，已目视检查。','']
    (OUT/'README.md').write_text('\n'.join(lines))
    inputs=[SOURCE,BASE/'run_manifest.json',ASSUMPTIONS,ROOT/'src/valuation/six_review/model.py']
    outputs=[OUT/'methods.csv',OUT/'layout_check.json',OUT/'README.md',target,png]
    (OUT/'run_manifest.json').write_text(json.dumps(dict(asof=ASOF,inputs={str(p.relative_to(ROOT)):sha(p) for p in inputs},
        code={str(Path(__file__).relative_to(ROOT)):sha(Path(__file__)), 'src/cc14/sell/cards.py':sha(ROOT/'src/cc14/sell/cards.py')},
        outputs={str(p.relative_to(ROOT)):sha(p) for p in outputs}),ensure_ascii=False,indent=2)+'\n')
    print('rendered',png.relative_to(ROOT),size)
    for r in methods:print(r['title'],r['char_count'],'characters including title')


def verify():
    checks=[]
    def check(name,ok):checks.append(dict(check=name,passed=bool(ok)))
    manifest=json.loads((OUT/'run_manifest.json').read_text())
    for kind in ['inputs','code','outputs']:
        for rel,digest in manifest[kind].items():check(kind+':'+rel,(ROOT/rel).is_file() and sha(ROOT/rel)==digest)
    with (OUT/'methods.csv').open() as f:methods=list(csv.DictReader(f))
    new=BeautifulSoup((CARDS/f'{STEM}.html').read_text(),'html.parser');old=BeautifulSoup(SOURCE.read_text(),'html.parser')
    panel=new.select_one('#valuation-methods');check('one methods panel',len(new.select('#valuation-methods'))==1)
    boxes=panel.select('.method-box') if panel else []
    check('two methods',len(methods)==2 and len(boxes)==2)
    report=(OUT/'README.md').read_text()
    for i,(r,box) in enumerate(zip(methods,boxes)):
        count=len(r['title'])+len(r['text'])
        check(f'method.{i}.limit',count==int(r['char_count']) and 0<count<=int(r['limit'])==300)
        check(f'method.{i}.title',box.select_one('.method-title').get_text()==r['title'])
        check(f'method.{i}.text',box.select_one('.method-body').get_text()==r['text'])
        check(f'method.{i}.doc',f'| {r["title"]} | {r["text"]} | {r["char_count"]} | {r["limit"]} |' in report)
    if panel:panel.decompose()
    check('original card text unchanged',new.get_text(' ',strip=True)==old.get_text(' ',strip=True))
    for ticker in ['INTC','BE','TEM','MRVL','LITE','TSM']:
        check(ticker+'.content unchanged',str(new.find(attrs={'data-ticker':ticker}))==str(old.find(attrs={'data-ticker':ticker})))
    check('method assumptions disclosed','并非精确加权资本成本' in methods[0]['text'] and '而非第二份独立证据' in methods[1]['text'])
    periods={len(x['base']['growth_after_first'])+1 for x in json.loads(ASSUMPTIONS.read_text())['companies'].values()}
    check('projection horizon matches',len(periods)==1 and f'未来{next(iter(periods))}年' in methods[0]['text'])
    layout=json.loads((OUT/'layout_check.json').read_text());size=Image.open(CARDS/f'{STEM}.png').size
    check('layout and dimensions',not layout['overflow'] and layout['css_height']<3400 and size==tuple(layout['png_size']) and size[0]==3600)
    with (OUT/'verification_checks.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(checks[0]),lineterminator='\n');w.writeheader();w.writerows(checks)
    failed=[r for r in checks if not r['passed']]
    (OUT/'V_status_card_methods.json').write_text(json.dumps(dict(status='failed' if failed else 'passed',checks=len(checks),failures=failed),ensure_ascii=False,indent=2)+'\n')
    for r in failed:print(r)
    print('card_methods','failed' if failed else 'passed',f'{len(checks)-len(failed)}/{len(checks)}')
    return bool(failed)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--verify',action='store_true');args=parser.parse_args()
    if not args.verify:build()
    sys.exit(verify())
