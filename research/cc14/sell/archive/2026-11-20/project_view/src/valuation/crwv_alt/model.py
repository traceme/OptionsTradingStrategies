"""CRWV 替代估值：盈利倍数 + 未来融资桥；NAV 和有限续租批次只作校验。"""
from copy import deepcopy
from datetime import date
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/crwv_alt_2026-11-13'
# 只复用已核对的债券分段索偿，不调用旧现金流模型，不读取旧估值结果。
CAP_PATH=ROOT/'src/valuation/neocloud/model.py'
SPEC=importlib.util.spec_from_file_location('capital_claims',CAP_PATH)
C=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(C)


def load():return json.loads((BASE/'facts.json').read_text()),json.loads((BASE/'assumptions.json').read_text())
def write(name,rows):
 with (BASE/name).open('w') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def quarter(f,a):
 q=a['q4'];r=q['revenue_full_year']-f['revenue_ytd']
 ebit=q['adj_operating_income_full_year']-f['adj_ebit_ytd']-q['sbc']
 ebitda=r*q['adj_ebitda_margin']-q['sbc']
 deployed=q['deployment_capex_full_year']-f['deployment_capex_ytd']
 additions=deployed+q['cip_change']
 tax=max(ebit-q['interest'],0)*a['tax_rate']
 gap=additions+q['nwc_increase']+q['interest']+tax-ebitda-q['net_customer_prepayments']
 return dict(revenue=r,ebit=ebit,ebitda=ebitda,deployed_capex=deployed,ppe_additions=additions,interest=q['interest'],tax=tax,funding_gap=gap,
             adj_ebit_margin=(ebit+q['sbc'])/r)


def operating_case(f,a,name,overrides=None,equity_raise=0.):
 s=deepcopy(a['scenarios'][name]);s.update(overrides or {})
 q=quarter(f,a);revenue=s['revenue'];sbc=revenue*s['sbc_margin']
 ebit=revenue*s['adj_ebit_margin']-sbc
 ebitda=revenue*s['adj_ebitda_margin']-sbc
 additions=s['deployment_capex']+s['cip_change']
 # 不推演全套贷款逐日摊还；以季末净索偿、季度预算和年度净增融资衔接。
 existing_interest=a['q4']['interest']*4
 gap=0.
 for _ in range(500):
  interest=existing_interest+0.5*s['new_debt_rate']*max(gap-equity_raise,0.)
  tax=max(ebit-interest,0)*a['tax_rate']
  next_gap=additions+s['nwc_increase']+interest+tax-ebitda-s['net_prepayments']
  if abs(next_gap-gap)<1e-12:
   gap=next_gap;break
  gap=next_gap
 else:raise ValueError('融资利息迭代不收敛')
 N,D,notes=C.capital(f,'CRWV')
 issue_price=f['close']*(1-a['equity_raise_stress']['discount_to_current_quote'])
 new_shares=equity_raise*1000/issue_price if equity_raise else 0.
 debt_increment=q['funding_gap']+gap-equity_raise
 cap=(N+new_shares,D+debt_increment,notes)
 cash=f['cash']+f['securities']
 exit_ev=ebit*s['ebit_multiple']
 exit_price=C.solve_price(exit_ev+cash,cap)
 years=(date.fromisoformat(a['valuation_exit'])-date.fromisoformat(a['asof'])).days/365.25
 discount=(1+s['equity_discount_rate'])**years
 fair=exit_price/discount
 net_floor=C.claims(0,*cap)-cash
 over=f['close']/fair-1 if fair>0 else None
 verdict='偏贵' if fair==0 or over>=.1 else '偏便宜' if over<=-.1 else '合理'
 result=dict(scenario=name,revenue=revenue,adj_ebit_margin=s['adj_ebit_margin'],sbc=sbc,ebit=ebit,ebitda=ebitda,
             deployment_capex=s['deployment_capex'],cip_change=s['cip_change'],ppe_additions=additions,interest=interest,tax=tax,
             net_prepayments=s['net_prepayments'],nwc_increase=s['nwc_increase'],funding_2027=gap,q4_funding=q['funding_gap'],
             debt_increment=debt_increment,net_debt_floor_exit=net_floor,shares_m=N+new_shares,equity_raise=equity_raise,
             ebit_multiple=s['ebit_multiple'],exit_ev=exit_ev,exit_price=exit_price,discount_factor=discount,fair=fair,close=f['close'],over=over,verdict=verdict,
             interest_coverage=ebit/interest,ebitda_net_debt=net_floor/ebitda,required_equity_return=s['equity_discount_rate'])
 return result,cap,cash


def renewal(f,a,name):
 p=a['renewal'][name];rows=[];pv=0.
 for start,annual in [(2027,a['renewal']['annual_revenue_2027_cohort']),(2028,a['renewal']['annual_revenue_2028_cohort'])]:
  life=p['service_years']
  for year in range(start,start+life+1):
   fraction=.5 if year in (start,start+life) else 1.
   revenue=annual*p['realization']*fraction
   op=revenue*p['cash_margin_before_tax'];tax=op*a['tax_rate'];maintenance=revenue*p['maintenance_revenue_ratio']
   fcff=op-tax-maintenance
   t=(date(year,12,31)-date.fromisoformat(a['asof'])).days/365.25
   value=fcff/(1+p['discount'])**t;pv+=value
   rows.append(dict(scenario=name,cohort=start,year=year,fraction=fraction,revenue=revenue,cash_operating_profit=op,tax=tax,maintenance=maintenance,fcff=fcff,pv=value))
 N,_,_=C.capital(f,'CRWV')
 return dict(scenario=name,pv=pv,per_basic_economic_share=pv*1000/N,realization=p['realization'],service_years=p['service_years']),rows


def main():
 f,a=load();scenarios=[];mains=[];ebitdas=[];sens=[];fund=[];tails=[];tailrows=[]
 for name in ['bear','base','bull']:
  r,_,_=operating_case(f,a,name);scenarios.append(r)
  t,rs=renewal(f,a,name);tails.append(t);tailrows+=rs
 for mult in a['base_ebit_multiple_range']:
  r,_,_=operating_case(f,a,'base',{'ebit_multiple':mult});mains.append(r)
 base,cap,cash=operating_case(f,a,'base')
 for hist in a['historical_ebitda_multiples']:
  multiple=hist*a['ebitda_multiple_retained_fraction'];ev=base['ebitda']*multiple
  endprice=C.solve_price(ev+cash,cap)
  ebitdas.append(dict(method='EBITDA辅助',historical_multiple=hist,retained_fraction=a['ebitda_multiple_retained_fraction'],multiple=multiple,
                      ebitda=base['ebitda'],exit_ev=ev,net_debt_floor_exit=base['net_debt_floor_exit'],exit_price=endprice,fair=endprice/base['discount_factor']))
 for margin in [.18,.22,.26]:
  for mult in [18,22,26]:
   r,_,_=operating_case(f,a,'base',{'adj_ebit_margin':margin,'ebit_multiple':mult})
   sens.append(dict(adj_ebit_margin=margin,multiple=mult,ebit=r['ebit'],interest=r['interest'],net_debt_floor_exit=r['net_debt_floor_exit'],fair=r['fair'],verdict=r['verdict']))
 for label,over,eq in [('基准',{},0.),('新增借款利率升高',{'new_debt_rate':.12},0.),('在建工程继续增加',{'cip_change':4.},0.),('预付款净增归零',{'net_prepayments':0.},0.),('折价股权融资',{},a['equity_raise_stress']['proceeds'])]:
  r,_,_=operating_case(f,a,'base',over,eq)
  fund.append(dict(case=label,new_equity=eq,net_debt_floor_exit=r['net_debt_floor_exit'],shares_m=r['shares_m'],fair=r['fair']))
 nav=[]
 for s in a['nav']:
  adjustment=f['ppe']*(s['ppe_recovery']-1)+f['ar']*(s['ar_recovery']-1)
  raw_equity=f['book_equity']-f['goodwill']-f['intangibles']+adjustment
  nav.append(dict(case=s['name'],ppe_recovery=s['ppe_recovery'],ar_recovery=s['ar_recovery'],tangible_equity=raw_equity,per_share=max(raw_equity,0)*1000/base['shares_m']))
 lo,hi=.05,.45
 for _ in range(100):
  mid=(lo+hi)/2;r,_,_=operating_case(f,a,'base',{'adj_ebit_margin':mid})
  if r['fair']<f['close']:lo=mid
  else:hi=mid
 implied=(lo+hi)/2;r,_,_=operating_case(f,a,'base',{'adj_ebit_margin':implied})
 low=min(x['fair'] for x in mains);high=max(x['fair'] for x in mains);midpoint=(low+high)/2
 summary=[dict(ticker='CRWV',asof=a['asof'],close=f['close'],low=low,high=high,midpoint=midpoint,
               over=f['close']/midpoint-1,verdict='偏贵' if f['close']>=midpoint*1.1 else '偏便宜' if f['close']<=midpoint*.9 else '合理',
               premium_boundary=midpoint*1.1,low_boundary=midpoint*.9,implied_adj_ebit_margin=implied,implied_price=r['fair'],
               q4_guided_adj_margin=quarter(f,a)['adj_ebit_margin'],rpo_next24=f['rpo']*f['rpo_24m_fraction'])]
 for name,rs in [('scenarios.csv',scenarios),('main_valuation.csv',mains),('ebitda_check.csv',ebitdas),('sensitivity.csv',sens),('financing_stress.csv',fund),('nav.csv',nav),('renewal.csv',tails),('renewal_flows.csv',tailrows),('summary.csv',summary),('q4_bridge.csv',[quarter(f,a)])]:write(name,rs)
 paths=[BASE/'facts.json',BASE/'assumptions.json',BASE/'evidence.json',BASE/'reused_inputs.json',BASE/'sources.json',BASE/'SPEC.md',Path(__file__),Path(__file__).with_name('inputs.py'),Path(__file__).with_name('report.py'),CAP_PATH]
 (BASE/'manifest.json').write_text(json.dumps({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},indent=2)+'\n')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
 for r in scenarios:print(r['scenario'],'fair',round(r['fair'],2),'netdebt',round(r['net_debt_floor_exit'],2),'EBIT',round(r['ebit'],2))
 print('EBITDA',[round(r['fair'],2) for r in ebitdas]);print('NAV',nav);print('renewal',tails)

if __name__=='__main__':main()
