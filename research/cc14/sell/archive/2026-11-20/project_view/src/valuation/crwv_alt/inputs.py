"""建立替代估值的事实表、来源摘录和输入绑定；不改变上一期输入。"""
import csv
import hashlib
import json
import re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/crwv_alt_2026-11-13'
OLD=ROOT/'research/valuation/neocloud_2026-11-12'


def build():
 f=json.loads((OLD/'facts.json').read_text())['CRWV'];ev=[]
 def quote(key,value,unit,p,pattern):
  text=' '.join(p.read_text().split());m=re.search(pattern,text,re.I)
  if not m:raise ValueError(f'{key}: 原文未命中 {pattern}')
  f[key]=value
  ev.append(dict(field=key,value=value,unit=unit,path=str(p.relative_to(ROOT)),excerpt=m.group(),sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
 def old(name):return OLD/'raw'/name/'source.txt'
 def new(name):return BASE/'raw'/name/'source.txt'
 def bs(key,label):
  p=old('crwv_results');rows=[ln for ln in p.read_text().splitlines() if ln.startswith(label+' |')]
  if len(rows)!=1:raise ValueError(f'报表行歧义 {label}')
  vals=re.findall(r'\d[\d,]*(?:\.\d+)?',rows[0].split('|',1)[1]);value=float(vals[0].replace(',',''))/1000
  quote(key,value,'十亿美元',p,re.escape(' '.join(rows[0].split())))
 for k,label in [('book_equity','Total stockholders\' equity'),('goodwill','Goodwill'),('intangibles','Intangible assets, net')]:bs(k,label)
 quote('adj_ebit_ytd',.528,'十亿美元',old('crwv_results'),r'Adjusted operating income \|.{0,120}379.{0,120}217.{0,120}528.{0,120}580')
 quote('adj_ebit_2026_guidance_low',1.275,'十亿美元',old('crwv_results'),r'guidance to a range of \$1\.275 billion to \$1\.375 billion')
 quote('adj_ebit_2026_guidance_high',1.375,'十亿美元',old('crwv_results'),r'guidance to a range of \$1\.275 billion to \$1\.375 billion')
 quote('interest_q4_guidance_midpoint',1.1,'十亿美元，指引中点',new('call_2026q3'),r'For the fourth quarter, we expect interest expense of \$1\.05 billion to \$1\.15 billion')
 quote('adj_ebitda_q3',2.256,'十亿美元',old('crwv_results'),r'Adjusted EBITDA \|.{0,30}2,256.{0,70}838')
 quote('deployment_capex_ytd',30.650,'十亿美元，投产指标非现金购买',new('slides_2026q3'),r'Capital expenditures1 \$1,850 \$14,511 \$6,645 \$30,650')
 quote('cip',9.339,'十亿美元',old('crwv_10q'),r'Construction in progress \| 9,339.{0,30}9,376')
 quote('rpo',132.3,'十亿美元，已签履约义务非估值',old('crwv_10q'),r'\$ 132\.3 billion of unsatisfied RPO.{0,300}')
 quote('rpo_24m_fraction',.36,'比例',old('crwv_10q'),r'132\.3 billion of unsatisfied RPO.{0,100}36 %.{0,150}')
 quote('renewal_2027_annual',4,'十亿美元，接近值／当前定价潜力',new('call_2026q3'),r'2027 renewals would generate approaching \$4 billion.{0,130}')
 quote('renewal_combined_annual',10,'十亿美元，接近值／含次年批次',new('call_2026q3'),r'This grows to nearly \$10 billion.{0,150}')
 quote('historical_ebit_multiple_low',20,'倍，历史2025分析',new('proxy_2025'),r'TEV / Adjusted EBIT multiples for CoreWeave of 20\.0x to 24\.0x for 2027E')
 quote('historical_ebit_multiple_high',24,'倍，历史2025分析',new('proxy_2025'),r'TEV / Adjusted EBIT multiples for CoreWeave of 20\.0x to 24\.0x for 2027E')
 quote('historical_ebitda_multiple_low',9,'倍，历史2025分析',new('proxy_2025'),r'12\.0x to 18\.0x for 2026E and 9\.0x to 13\.0x for 2027E')
 quote('historical_ebitda_multiple_high',13,'倍，历史2025分析',new('proxy_2025'),r'12\.0x to 18\.0x for 2026E and 9\.0x to 13\.0x for 2027E')
 (BASE/'facts.json').write_text(json.dumps(f,ensure_ascii=False,indent=2)+'\n')
 (BASE/'evidence.json').write_text(json.dumps(ev,ensure_ascii=False,indent=2)+'\n')
 with (BASE/'facts.csv').open('w') as o:
  w=csv.DictWriter(o,fieldnames=['field','value']);w.writeheader();w.writerows(dict(field=k,value=v) for k,v in f.items() if isinstance(v,(int,float)))
 paths=[OLD/'facts.json',OLD/'source_manifest.json',OLD/'evidence.json']+[ROOT/e['path'] for e in ev]
 (BASE/'reused_inputs.json').write_text(json.dumps({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in set(paths)},indent=2)+'\n')
 print('新增原文锚点',len(ev))

if __name__=='__main__':build()
