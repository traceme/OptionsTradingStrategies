"""本期显式接入 NBIS / CRWV 专项估值；不改历史专项文件，不套用通用四家族。
复用最近已验证的同一份季报事实及经济假设，刷新收盘价、折现日期和资本事项核对。
"""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import re
import sys
import numpy as np
import pandas as pd
from bs4 import BeautifulSoup
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from cc14.sell import data as SD, fundamentals as F
from valuation.neocloud import model as N
from valuation.crwv_alt import model as C
OUT = ROOT / 'research/cc14/sell/special' / str(SD.ASOF.date())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    nf, na = N.load()
    cf, ca = C.load()
    old_asof = na['asof']
    snap = pd.read_csv(F.VAL / 'snapshot.csv').set_index('ticker')
    inputs = [N.BASE/'facts.json', N.BASE/'assumptions.json', C.BASE/'facts.json', C.BASE/'assumptions.json',
              Path(N.__file__), Path(C.__file__), Path(__file__), F.VAL/'snapshot.csv']
    checks = []
    for t in ('NBIS', 'CRWV'):
        subpath = F.SEC_SNAP / f'{t}_submissions.json'
        inputs.append(subpath)
        sub = pd.DataFrame(json.loads(subpath.read_text())['filings']['recent'])
        newer = sub[(sub.filingDate > old_asof) & (sub.filingDate <= str(SD.ASOF.date())) &
                    sub.form.isin(['6-K', '8-K', '10-Q', '10-K', '20-F', '40-F', '424B5', '424B2', 'F-3ASR', 'S-3ASR'])]
        if len(newer):
            raise ValueError(f'{t} 有专项之后的新资本/财务申报，须先审阅更新事实：{newer.accessionNumber.tolist()}')
        if str(snap.loc[t, 'ttm_end']) != na['balance_date']:
            raise ValueError(f'{t} 已跨季，不能复用旧专项季报')
        checks.append(dict(ticker=t,check='专项之后缓存未见新增财务/融资类申报',passed=True,
                           latest_filings=sub[sub.filingDate >= old_asof][['form','filingDate','accessionNumber']].to_dict('records')))
        ownership=sub[(sub.filingDate>old_asof)&(sub.filingDate<=str(SD.ASOF.date()))&sub.form.isin(['4','4/A'])]
        if t=='CRWV' and len(ownership):
            checks.append(dict(ticker=t,check='Form4交易正文与完整资本桥',status='incomplete',
                filings=ownership[['form','filingDate','accessionNumber']].to_dict('records'),
                note='现有缓存只有申报索引，缺交易正文；未凭内部人士持仓变动调整公司股数，也不确认股数精确不变。'))
    # 最新 NBIS 完整附注（与业绩稿同日公布），验证权证、现金和股数，并保留期后事项原文。
    # 不把同一份已核季度附注复制到新日期伪装成新披露；按 accession 复用不可变缓存。
    note_name = 'raw/sec/filings/NBIS_000110465926126238_nbis-ex99d2.htm'
    available = [ROOT/'data/cc14/refresh'/day/note_name for day in reversed(SD.WEEKS)
                 if day <= str(SD.ASOF.date()) and (ROOT/'data/cc14/refresh'/day/note_name).is_file()]
    if not available:
        raise ValueError('缺少已核实的 NBIS 完整季度附注缓存')
    note = available[0]
    inputs.append(note)
    text = ' '.join(BeautifulSoup(note.read_text(), 'html.parser').get_text(' ', strip=True).split())
    for label, pattern, expected in [
        ('预融资权证', r'Pre-Funded Warrants to purchase ([\d,]+) Class A', nf['NBIS']['warrants']),
        ('现金', r'Cash and cash equivalents 4 3,678\.1\s*[​ ]*\s*([\d,.]+)', nf['NBIS']['cash']*1000),
    ]:
        match = re.search(pattern, text)
        if not match or not np.isclose(float(match.group(1).replace(',', '')), expected):
            raise ValueError(f'NBIS 完整附注与专项{label}不一致')
        checks.append(dict(ticker='NBIS',check=label,passed=True,excerpt=match.group()))
    subsequent = text[text.rfind('SUBSEQUENT EVENTS'):]
    if 'Inferize' not in subsequent or 'Citi Facility' not in subsequent:
        raise ValueError('缺少最新期后事项原文')
    checks.append(dict(ticker='NBIS', check='完整附注期后事项已审阅', passed=True,
                       source=str(note.relative_to(ROOT)), excerpt=subsequent))
    for t, facts in [('NBIS', nf['NBIS']), ('CRWV', cf)]:
        for field, skey, scale in [('cash','cash',1e9), ('shares','shares_used',1)]:
            if not np.isclose(facts[field]*scale, float(snap.loc[t,skey]), rtol=1e-8):
                raise ValueError(f'{t} {field} 与本期基本面不一致')
    nf['NBIS']['close'] = float(snap.loc['NBIS','price'])
    cf['close'] = float(snap.loc['CRWV','price'])
    na['asof'] = ca['asof'] = str(SD.ASOF.date())
    na['NBIS']['capital_assumptions'] = na['NBIS']['capital_assumptions'].replace('六月仍未行权', '最新九月附注披露的')
    nr, flows = N.project('NBIS', 'base', nf, na)
    ncases = [N.project('NBIS', name, nf, na)[0] for name in ('bear','base','bull')]
    cmains = [C.operating_case(cf, ca, 'base', {'ebit_multiple': m})[0] for m in ca['base_ebit_multiple_range']]
    ccases = [C.operating_case(cf, ca, name)[0] for name in ('bear','base','bull')]
    low, high = min(x['fair'] for x in cmains), max(x['fair'] for x in cmains)
    mid = (low+high)/2
    rows = []
    for t, fair, lo, hi, method, report in [
        ('NBIS',nr['fair'],nr['fair'],nr['fair'],'资本存量与融资压力专项现金流折现',N.BASE/'REPORT.md'),
        ('CRWV',mid,low,high,'营业利润倍数＋未来融资桥',C.BASE/'REPORT.md'),
    ]:
        px = float(snap.loc[t,'price']); over = px/fair-1
        rows.append(dict(ticker=t,asof=na['asof'],price=px,fair_mid=fair,fair_low=lo,fair_high=hi,over=over,
                         verdict='偏贵' if over>=.1 else '偏便宜' if over<=-.1 else '合理',
                         source=f'{t}专项',method=method,source_report=str(report.relative_to(ROOT)),conditional=True))
    pd.DataFrame(rows).to_csv(OUT/'summary.csv',index=False)
    for name,data in [('nbis_scenarios',ncases),('nbis_flows',flows),('crwv_main',cmains),('crwv_scenarios',ccases)]:
        pd.DataFrame(data).to_csv(OUT/f'{name}.csv',index=False)
    for name,obj in [('nbis_facts',nf['NBIS']),('nbis_assumptions',na),('crwv_facts',cf),('crwv_assumptions',ca),('checks',checks)]:
        (OUT/f'{name}.json').write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
    lines = ['# 本周 NBIS、CRWV 专项估值接入','',f'价格和估值日：{SD.ASOF.date()}；财务事实：最近已验证季报。仅更新日期与收盘价，不为贴近市场价改经济假设。',
             '', '## 1. 本期主值', '', '| 公司 | 收盘价 | 合理中点 | 偏离 | 判定 | 方法 |','|---|---:|---:|---:|---|---|']
    for r in rows:
        lines.append(f"| {r['ticker']} | {r['price']:.2f} | {r['fair_mid']:.2f} | {r['over']:+.1%} | {r['verdict']}（有条件） | {r['method']} |")
    lines += ['', '**不与通用四家族平均。** NBIS采用专项基准情景，不把悲观和乐观情景中点当合理价；CRWV采用专项主倍数区间中点，不恢复已撤回的旧主估值。',
              '', '## 2. 最新附注核对', '', 'NBIS完整季度附注核对现金、权证和普通股。权证另加在实际普通股数之外；不是把已含权证的每股收益加权股数再加一次。',
              '期后Inferize收购价及购买价分摊尚未确定；Citi融资为已签设施额度，不等于已全额提款，不凭额度单边扣债。基准融资/投资路径仍为研究假设，不代表资金已落实。',
              '', 'NBIS融资、资本开支、预付款与终值高度敏感；CRWV退出倍数是历史材料的情景锚，不是本周同业实时倍数。',
              'CRWV普通股、存量期权与权证仍沿用专项最近披露基数，不代表本期末精确股册。本周内部人士交易申报仅有索引、缺交易正文，不能逐笔核对奖励归属、行权、转类和税款扣股；资本变动核查不完整，不能把未见新增财务/融资类申报说成股数不变。未凭董事持仓变动擅调公司股数，也未假定所有新增奖励都已被原稀释口径覆盖。',
              '', f'完整期后事项原文及来源记录在 `checks.json`；官方附注：`{note.relative_to(ROOT)}`。', '', '## 3. 原专项说明', '',
              f'- NBIS：`{(N.BASE/"REPORT.md").relative_to(ROOT)}`', f'- CRWV：`{(C.BASE/"REPORT.md").relative_to(ROOT)}`']
    (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n')
    (OUT/'manifest.json').write_text(json.dumps(dict(asof=na['asof'],generated_utc=datetime.now(timezone.utc).isoformat(),
        inputs={str(p.relative_to(ROOT)):sha(p) for p in inputs}, checks=checks,
        outputs={p.name:sha(p) for p in sorted(OUT.iterdir()) if p.is_file() and p.name!='manifest.json'}),ensure_ascii=False,indent=2)+'\n')
    print(pd.DataFrame(rows).to_string(index=False))


if __name__ == '__main__':
    main()
