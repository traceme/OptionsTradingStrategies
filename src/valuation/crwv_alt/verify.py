"""独立闭式融资与分段线性索偿复核；只写核查记录，不重建研究输出。"""
from copy import deepcopy
from datetime import date, datetime, timezone
import csv
import hashlib
import importlib.util
import json
import math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/crwv_alt_2026-11-13'
OLD=ROOT/'research/valuation/neocloud_2026-11-12'
CHECKS=[]


def read(name):
 with (BASE/name).open() as h:return list(csv.DictReader(h))
def check(name,ok,detail=''):
 CHECKS.append(dict(check=name,status='passed' if ok else 'failed',detail=str(detail)))
def eq(name,got,want):
 check(name,math.isclose(float(got),float(want),rel_tol=1e-10,abs_tol=1e-8),f'{got} vs {want}')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def load_code(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def claims(price,f,increment=0.,shares_extra=0.):
 n=(f['shares']+f['existing_options']+f['existing_warrants'])/1e6+shares_extra
 value=n*price/1000+f['debt_face']+f['financelease']+f['accrued_interest']+increment
 for note in f['notes']:
  value-=note['principal']
  value+=max(note['redemption'],price*note['conversion_shares_m']/1000)
  strike=note['principal']*1000/note['conversion_shares_m']
  value-=min(max(price-strike,0),note['cap']-strike)*note['conversion_shares_m']/1000
 return value


def price_from_ev(ev,f,increment=0.,shares_extra=0.):
 assets=ev+f['cash']+f['securities']
 if assets<=claims(0,f,increment,shares_extra):return 0.
 knots=[0.,1e7]
 for note in f['notes']:
  knots.extend([note['redemption']*1000/note['conversion_shares_m'],note['principal']*1000/note['conversion_shares_m'],note['cap']])
 knots=sorted(set(knots))
 for left,right in zip(knots,knots[1:]):
  lv=claims(left,f,increment,shares_extra);rv=claims(right,f,increment,shares_extra)
  if lv<=assets<=rv:return left+(assets-lv)*(right-left)/(rv-lv)
 raise ValueError('未覆盖的索偿区间')


def independent(f,a,name,override=None,equity=0.):
 s={**a['scenarios'][name],**(override or {})};q=a['q4'];t=a['tax_rate']
 qr=q['revenue_full_year']-f['revenue_ytd'];qe=q['adj_operating_income_full_year']-f['adj_ebit_ytd']-q['sbc']
 qda=qr*q['adj_ebitda_margin']-q['sbc'];qd=q['deployment_capex_full_year']-f['deployment_capex_ytd']
 qtax=max(qe-q['interest'],0)*t
 qgap=qd+q['cip_change']+q['nwc_increase']+q['interest']+qtax-qda-q['net_customer_prepayments']
 sbc=s['revenue']*s['sbc_margin'];e=s['revenue']*s['adj_ebit_margin']-sbc;da=s['revenue']*s['adj_ebitda_margin']-sbc
 additions=s['deployment_capex']+s['cip_change'];A=additions+s['nwc_increase']-da-s['net_prepayments'];i0=q['interest']*4;h=s['new_debt_rate']/2
 # 闭式解：先检查不新增借款的分支，再分别解有／无所得税两段。
 gap=A+i0+t*max(e-i0,0)
 if gap>equity:
  gap=(A+i0-h*equity)/(1-h)
  if e>i0+h*(gap-equity):gap=(A+(1-t)*i0+t*e-(1-t)*h*equity)/(1-(1-t)*h)
 interest=i0+h*max(gap-equity,0);tax=t*max(e-interest,0)
 increment=qgap+gap-equity
 extra=equity*1000/(f['close']*(1-a['equity_raise_stress']['discount_to_current_quote'])) if equity else 0
 shares=(f['shares']+f['existing_options']+f['existing_warrants'])/1e6+extra
 years=(date.fromisoformat(a['valuation_exit'])-date.fromisoformat(a['asof'])).days/365.25
 discount=(1+s['equity_discount_rate'])**years;ev=e*s['ebit_multiple'];end=price_from_ev(ev,f,increment,extra)
 return dict(revenue=s['revenue'],adj_ebit_margin=s['adj_ebit_margin'],sbc=sbc,ebit=e,ebitda=da,deployment_capex=s['deployment_capex'],cip_change=s['cip_change'],ppe_additions=additions,interest=interest,tax=tax,net_prepayments=s['net_prepayments'],nwc_increase=s['nwc_increase'],funding_2027=gap,q4_funding=qgap,debt_increment=increment,net_debt_floor_exit=claims(0,f,increment,extra)-f['cash']-f['securities'],shares_m=shares,equity_raise=equity,ebit_multiple=s['ebit_multiple'],exit_ev=ev,exit_price=end,discount_factor=discount,fair=end/discount,close=f['close'],interest_coverage=e/interest,ebitda_net_debt=(claims(0,f,increment,extra)-f['cash']-f['securities'])/da,required_equity_return=s['equity_discount_rate'])


def main():
 f=json.loads((BASE/'facts.json').read_text());a=json.loads((BASE/'assumptions.json').read_text())
 for filename in ['manifest.json','reused_inputs.json']:
  for path,digest in json.loads((BASE/filename).read_text()).items():check('hash:'+path,sha(ROOT/path)==digest)
 sources=json.loads((BASE/'sources.json').read_text());required={'call_2026q3','slides_2026q3','proxy_2025'}
 for key in required:check('required source:'+key,key in sources and 'error' not in sources[key])
 for key,s in sources.items():
  if 'error' in s:continue
  for pathkey,hashkey in [('path','sha256'),('text_path','text_sha256')]:check('source:'+key+':'+pathkey,sha(ROOT/s[pathkey])==s[hashkey])
 reused=json.loads((OLD/'source_manifest.json').read_text())
 for key in ['crwv_results','crwv_10q','crwv_2031_terms','crwv_history','yf_CRWV']:
  for pk,hk in [('path','sha256'),('text_path','text_sha256')]:
   if pk in reused[key]:check('reused source:'+key+pk,sha(ROOT/reused[key][pk])==reused[key][hk])
 legacy=json.loads((OLD/'facts.json').read_text())['CRWV']
 for key,value in legacy.items():check('inherited fact:'+key,f[key]==value)
 for item in json.loads((BASE/'evidence.json').read_text()):
  p=ROOT/item['path'];text=' '.join(p.read_text().split())
  check('evidence hash:'+item['field'],sha(p)==item['sha256']);check('evidence quote:'+item['field'],item['excerpt'] in text);eq('evidence value:'+item['field'],f[item['field']],item['value'])
 slide=' '.join((ROOT/sources['slides_2026q3']['text_path']).read_text().split())
 check('capex definition','Capital expenditures are additions to property and equipment including assets acquired under finance leases, less changes to construction in progress' in slide)
 eq('guidance revenue midpoint',a['q4']['revenue_full_year'],(f['revenue_2026_guidance_low']+f['revenue_2026_guidance_high'])/2)
 eq('guidance deployment midpoint',a['q4']['deployment_capex_full_year'],(f['capex_2026_guidance_low']+f['capex_2026_guidance_high'])/2)
 eq('guidance operating profit midpoint',a['q4']['adj_operating_income_full_year'],(f['adj_ebit_2026_guidance_low']+f['adj_ebit_2026_guidance_high'])/2)
 eq('quarter interest midpoint',a['q4']['interest'],f['interest_q4_guidance_midpoint'])
 q=a['q4'];qr=q['revenue_full_year']-f['revenue_ytd'];qe=q['adj_operating_income_full_year']-f['adj_ebit_ytd']-q['sbc'];qd=q['deployment_capex_full_year']-f['deployment_capex_ytd'];qda=qr*q['adj_ebitda_margin']-q['sbc'];qtax=max(qe-q['interest'],0)*a['tax_rate']
 quarter_csv=read('q4_bridge.csv')[0]
 for key,value in dict(revenue=qr,ebit=qe,ebitda=qda,deployed_capex=qd,ppe_additions=qd+q['cip_change'],interest=q['interest'],tax=qtax,funding_gap=qd+q['cip_change']+q['nwc_increase']+q['interest']+qtax-qda-q['net_customer_prepayments'],adj_ebit_margin=(qe+q['sbc'])/qr).items():eq('quarter CSV:'+key,quarter_csv[key],value)
 eq('historical EBIT low',a['base_ebit_multiple_range'][0],f['historical_ebit_multiple_low']);eq('historical EBIT high',a['base_ebit_multiple_range'][-1],f['historical_ebit_multiple_high'])
 eq('historical EBITDA low',a['historical_ebitda_multiples'][0],f['historical_ebitda_multiple_low']);eq('historical EBITDA high',a['historical_ebitda_multiples'][-1],f['historical_ebitda_multiple_high'])
 eq('renewal first',a['renewal']['annual_revenue_2027_cohort'],f['renewal_2027_annual']);eq('renewal next',a['renewal']['annual_revenue_2028_cohort'],f['renewal_combined_annual']-f['renewal_2027_annual'])
 for filename in ['scenarios.csv','main_valuation.csv']:
  for i,row in enumerate(read(filename)):
   r=independent(f,a,row['scenario'],{'ebit_multiple':float(row['ebit_multiple'])})
   for key,want in r.items():eq(f'{filename}:{i}:{key}',row[key],want)
   eq(f'{filename}:{i}:funding conservation',r['funding_2027'],r['ppe_additions']+r['nwc_increase']+r['interest']+r['tax']-r['ebitda']-r['net_prepayments'])
   if r['fair']>0:eq(f'{filename}:{i}:capital conservation',claims(r['exit_price'],f,r['debt_increment']),r['exit_ev']+f['cash']+f['securities'])
 base=independent(f,a,'base')
 for i,row in enumerate(read('ebitda_check.csv')):
  mult=float(row['historical_multiple'])*a['ebitda_multiple_retained_fraction'];eq('EBITDA multiple:'+str(i),row['multiple'],mult)
  ev=base['ebitda']*mult;eq('EBITDA EV:'+str(i),row['exit_ev'],ev)
  eq('EBITDA price:'+str(i),row['fair'],price_from_ev(ev,f,base['debt_increment'])/base['discount_factor'])
 for i,row in enumerate(read('sensitivity.csv')):
  r=independent(f,a,'base',{'adj_ebit_margin':float(row['adj_ebit_margin']),'ebit_multiple':float(row['multiple'])})
  for key in ['fair','ebit','interest','net_debt_floor_exit']:eq(f'sensitivity:{i}:{key}',row[key],r[key])
 stress=[({},0.),({'new_debt_rate':.12},0.),({'cip_change':4.},0.),({'net_prepayments':0.},0.),({},a['equity_raise_stress']['proceeds'])]
 for i,(row,(over,equity)) in enumerate(zip(read('financing_stress.csv'),stress,strict=True)):
  r=independent(f,a,'base',over,equity)
  for key in ['fair','shares_m','net_debt_floor_exit']:eq(f'funding stress:{i}:{key}',row[key],r[key])
 for row in read('nav.csv'):
  value=f['book_equity']-f['goodwill']-f['intangibles']+f['ppe']*(float(row['ppe_recovery'])-1)+f['ar']*(float(row['ar_recovery'])-1)
  eq('NAV equity:'+row['case'],row['tangible_equity'],value);eq('NAV price:'+row['case'],row['per_share'],max(value,0)*1000/base['shares_m'])
 flows=read('renewal_flows.csv')
 for row in read('renewal.csv'):
  name=row['scenario'];p=a['renewal'][name];rs=[r for r in flows if r['scenario']==name];total=0
  for r in rs:
   cohort=int(r['cohort']);year=int(r['year']);life=p['service_years'];frac=.5 if year in (cohort,cohort+life) else 1
   annual=a['renewal'][f'annual_revenue_{cohort}_cohort'];revenue=annual*p['realization']*frac;op=revenue*p['cash_margin_before_tax'];tax=op*a['tax_rate'];maintenance=revenue*p['maintenance_revenue_ratio'];fcf=op-tax-maintenance
   pv=fcf/(1+p['discount'])**((date(year,12,31)-date.fromisoformat(a['asof'])).days/365.25)
   for key,value in dict(fraction=frac,revenue=revenue,cash_operating_profit=op,tax=tax,maintenance=maintenance,fcff=fcf,pv=pv).items():eq(f'renewal:{name}:{cohort}:{year}:{key}',r[key],value)
   total+=pv
  for cohort in [2027,2028]:eq(f'service years:{name}:{cohort}',sum(float(r['fraction']) for r in rs if int(r['cohort'])==cohort),p['service_years'])
  eq('renewal total:'+name,row['pv'],total);eq('renewal per share:'+name,row['per_basic_economic_share'],total*1000/base['shares_m'])
 summary=read('summary.csv')[0];low=independent(f,a,'base',{'ebit_multiple':min(a['base_ebit_multiple_range'])})['fair'];high=independent(f,a,'base',{'ebit_multiple':max(a['base_ebit_multiple_range'])})['fair'];mid=(low+high)/2
 for key,value in dict(close=f['close'],low=low,high=high,midpoint=mid,over=f['close']/mid-1,premium_boundary=mid*1.1,low_boundary=mid*.9,rpo_next24=f['rpo']*f['rpo_24m_fraction'],q4_guided_adj_margin=(a['q4']['adj_operating_income_full_year']-f['adj_ebit_ytd'])/(a['q4']['revenue_full_year']-f['revenue_ytd'])).items():eq('summary:'+key,summary[key],value)
 implied=independent(f,a,'base',{'adj_ebit_margin':float(summary['implied_adj_ebit_margin'])});eq('reverse valuation',implied['fair'],f['close'])
 verdict='偏贵' if f['close']>=mid*1.1 else '偏便宜' if f['close']<=mid*.9 else '合理';check('classification',summary['verdict']==verdict)
 # 以下才调用被测代码：非同源算术证明，仅作变形与边界测试。
 model=load_code('alt_model_for_boundary',ROOT/'src/valuation/crwv_alt/model.py')
 f2=deepcopy(f);f2['close']*=2
 eq('price independent of quote',model.operating_case(f2,a,'base')[0]['fair'],base['fair'])
 a2=deepcopy(a);a2['renewal']['annual_revenue_2027_cohort']*=2
 eq('no renewal double counting',model.operating_case(f,a2,'base')[0]['fair'],base['fair'])
 for over,up in [({'deployment_capex':42},False),({'cip_change':4},False),({'new_debt_rate':.12},False),({'net_prepayments':0},False),({'sbc_margin':.04},False),({'ebit_multiple':26},True)]:
  got=model.operating_case(f,a,'base',over)[0]['fair'];check('monotonic:'+str(over),got>base['fair'] if up else got<base['fair'])
 for over in [{'deployment_capex':0},{'adj_ebit_margin':.4},{'ebit_multiple':60},{'ebit_multiple':0}]:
  got=model.operating_case(f,a,'base',over)[0];want=independent(f,a,'base',over)
  for key in ['fair','interest','tax','funding_2027']:eq('boundary:'+str(over)+key,got[key],want[key])
 report=load_code('alt_report_for_tables',ROOT/'src/valuation/crwv_alt/report.py')
 check('table mapping to upstream',read('report_tables.csv')==report.tables())
 doc=(BASE/'REPORT.md').read_text()
 for row in read('report_tables.csv'):check('doc:'+row['section']+row['key'],'| '+' | '.join(json.loads(row['cells']))+' |' in doc)
 check('card data matches summary',json.loads((BASE/'card_data.json').read_text())==summary)
 check('old CRWV superseded','CRWV 主结论已修订' in (OLD/'REPORT.md').read_text())
 failed=[r for r in CHECKS if r['status']=='failed']
 with (BASE/'verification_checks.csv').open('w') as out:
  w=csv.DictWriter(out,fieldnames=['check','status','detail']);w.writeheader();w.writerows(CHECKS)
 status=dict(status='failed' if failed else 'passed',checked_at=datetime.now(timezone.utc).isoformat(),n_checks=len(CHECKS),n_failed=len(failed),failed=failed,optional_source_failures={k:s['error'] for k,s in sources.items() if 'error' in s},scope='来源完整性、独立公式、边界与数字转录；不验证未来盈利或估值倍数准确性')
 (BASE/'V_status_crwv_alt.json').write_text(json.dumps(status,ensure_ascii=False,indent=2)+'\n')
 for r in failed:print(r)
 print(f"CRWV 替代估值核查 {status['status']}: {len(CHECKS)} 项，失败 {len(failed)} 项")
 return bool(failed)

if __name__=='__main__':raise SystemExit(main())
