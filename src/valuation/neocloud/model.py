"""可审计的净生产资本 DCF。只写本次独立研究目录，不读取旧通用估值。"""
from __future__ import annotations
import csv
import hashlib
import json
from copy import deepcopy
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT/'research/valuation/neocloud_2026-11-12'
SCENARIOS = ('bear','base','bull')


def load():
    return json.loads((BASE/'facts.json').read_text()), json.loads((BASE/'assumptions.json').read_text())


def write_csv(name, rows):
    with (BASE/name).open('w') as f:
        w=csv.DictWriter(f, fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def capital(f, ticker, remove_warrants=False, book_debt=False):
    notes=deepcopy(f['notes'])
    if ticker=='NBIS':
        shares=(f['shares']+(0 if remove_warrants else f['warrants']))/1e6
        straight=f['debt_book']-sum(n['principal'] for n in notes)
        if book_debt:
            for n in notes: n['redemption']=n['principal']
    else:
        shares=(f['shares']+f['existing_options']+f['existing_warrants'])/1e6
        straight=f['debt_face']+f['financelease']+f['accrued_interest']-sum(n['principal'] for n in notes)
    return shares, straight, notes


def claims(price, shares, straight, notes, capped=True):
    # bn = dollars per share * million shares / 1000
    amount=shares*price/1000+straight
    for n in notes:
        amount+=max(n['redemption'],n['conversion_shares_m']*price/1000)
        if capped and n['cap'] is not None:
            strike=n['principal']*1000/n['conversion_shares_m']
            amount-=n['conversion_shares_m']/1000*min(max(price-strike,0), n['cap']-strike)
    return amount


def solve_price(assets, cap, capped=True):
    shares,straight,notes=cap
    if assets<=claims(0,*cap,capped=capped): return 0.0
    lo,hi=0.,100.
    while claims(hi,*cap,capped=capped)<assets: hi*=2
    for _ in range(100):
        mid=(lo+hi)/2
        if claims(mid,*cap,capped=capped)<assets: lo=mid
        else: hi=mid
    return (lo+hi)/2


def project(ticker, scenario, facts=None, assumptions=None, overrides=None):
    if facts is None: facts,assumptions=load()
    f=facts[ticker]; common=assumptions['common']; company=assumptions[ticker]
    a=deepcopy(company[scenario]); a.update(overrides or {})
    assert a['wacc']>a['g']>=0
    asof=date.fromisoformat(assumptions['asof']); start=date.fromisoformat(assumptions['balance_date']); end=date(2026,12,31)
    elapsed=(asof-start).days/(end-start).days
    scale=a.get('revenue_scale',1.)
    rev={2026:a['revenue_2026']}
    rev.update({2027+i:r*(scale if i else 1.) for i,r in enumerate(a['revenue_path'])})
    last=common['last_year']
    for y in range(2036,last+3): rev[y]=rev[y-1]*(1+a['g'])
    rows=[]; K=f['ppe']; AR=f['ar']; DR=f['prepayment_liabilities']; taxrate=common['tax']
    PRE=f['working_prepaid']; AP=f['working_payables']
    Rq=rev[2026]-f['revenue_ytd']; da=f['da_q3']*company['stub_da_multiplier']
    ebitda=Rq*company['stub_margin']; tax=max(ebitda-da,0)*taxrate
    dq=a['dr_q4_end']-DR; dar=0.0  # 期末应收不凭空释放
    fcff=ebitda-tax-a['capex_q4']+dq-dar
    bridge_stub=elapsed*(fcff-company['stub_interest'])
    def append(year,R,Kstart,Kend,dep,ebitda,tax,capex,ar,dr,dar,ddr,fcff,remaining=1.,pre=None,ap=None,dpre=0.,dap=0.):
        t=(date(year,12,31)-asof).days/365.25
        rows.append(dict(ticker=ticker,scenario=scenario,year=year,revenue=R,ppe_start=Kstart,ppe_end=Kend,dep=dep,ebitda=ebitda,tax=tax,capex=capex,ar=ar,dr=dr,delta_ar=dar,delta_dr=ddr,prepaid=PRE if pre is None else pre,payables=AP if ap is None else ap,delta_prepaid=dpre,delta_payables=dap,delta_nwc=dar+dpre-dap,fcff=fcff,remaining_fraction=remaining,time=t,pv=fcff*remaining/(1+a['wacc'])**t))
    append(2026,Rq,K,K-da+a['capex_q4'],da,ebitda,tax,a['capex_q4'],AR,a['dr_q4_end'],dar,dq,fcff,1-elapsed)
    K=rows[-1]['ppe_end'];DR=a['dr_q4_end']
    dr27=DR+a['prepayments_2027']-common['prepaid_revenue_fraction']*rev[2027]
    assert dr27>=0, '预付款消耗不能产生负负债'
    ratio27=dr27/rev[2027]
    for y in range(2027,last+1):
        ramp=min((y-2027)/6,1.)
        dep_rate=a['dep_start']+(a['dep_terminal']-a['dep_start'])*ramp
        margin=a['margin_2027']+(a['margin_terminal']-a['margin_2027'])*ramp
        da=K*dep_rate
        target=a['net_capital_ratio']*rev[y+1]
        capex=a[f'capex_{y}'] if y in (2027,2028) else max(0,target-K+da,a.get('maintenance_floor',0)*da)
        ebitda=rev[y]*margin; tax=max(ebitda-da,0)*taxrate
        ratio=ratio27+(a['dr_terminal_ratio']-ratio27)*ramp
        dr=ratio*rev[y]
        ar=common['ar_revenue_ratio']*rev[y]+common['ar_deferred_ratio']*dr
        pre=company['prepaid_revenue_ratio']*rev[y]
        ap=company['payables_capex_ratio']*capex+company['payables_revenue_ratio']*rev[y]
        dar=ar-AR;ddr=dr-DR;dpre=pre-PRE;dap=ap-AP
        fcff=ebitda-tax-capex-dar-dpre+dap+ddr
        append(y,rev[y],K,K-da+capex,da,ebitda,tax,capex,ar,dr,dar,ddr,fcff,pre=pre,ap=ap,dpre=dpre,dap=dap)
        K=rows[-1]['ppe_end']; AR=ar; DR=dr; PRE=pre; AP=ap
    # 稳态终值必须仍为同一资本/营运资本关系；不能把末年增长资本支出删除。
    rt=rev[last+1];Kt=a['net_capital_ratio']*rt
    term_da=Kt*a['dep_terminal'];term_ebitda=rt*a['margin_terminal']
    term_tax=max(term_ebitda-term_da,0)*taxrate
    term_growth_capex=a['net_capital_ratio']*(rev[last+2]-rt)
    term_capex=term_da+term_growth_capex
    term_ddr=a['dr_terminal_ratio']*(rt-rev[last])
    term_dar=(common['ar_revenue_ratio']+common['ar_deferred_ratio']*a['dr_terminal_ratio'])*(rt-rev[last])
    term_dpre=company['prepaid_revenue_ratio']*(rt-rev[last])
    term_dap=company['payables_capex_ratio']*(term_capex-rows[-1]['capex'])+company['payables_revenue_ratio']*(rt-rev[last])
    term_fcf=term_ebitda-term_tax-term_capex-term_dar-term_dpre+term_dap+term_ddr
    terminal=max(0,term_fcf)/(a['wacc']-a['g'])
    pvterm=terminal/(1+a['wacc'])**rows[-1]['time']
    ev=sum(r['pv'] for r in rows)+pvterm
    cash=f['cash']+f.get('securities',0)
    investments=f['investments']*(1-a['investments_haircut'])
    assets=ev+cash+investments+bridge_stub
    cap=capital(f,ticker,a.get('remove_warrants',False),a.get('book_debt',False))
    fair=solve_price(assets,cap,capped=not a.get('remove_capped_calls',False))
    # 流动性压力：无新增融资、计现有债利息、不给亏损税盾；不表示实际借款计划。
    liquidity=cash-f.get('accrued_interest',0); worst=0; mincash=1.0; peak_year=2026
    for r in rows:
        interest=company['stub_interest'] if r['year']==2026 else f['debt_book']*company['interest_rate_stress']
        liquidity+=r['fcff']-interest
        if mincash-liquidity>worst:
            worst=mincash-liquidity;peak_year=r['year']
    funding=max(0,worst)
    d=common['dilution_discount_stress']
    price_equity_raise=solve_price(assets-funding*d/(1-d),cap)
    over=f['close']/fair-1 if fair>0 else None
    verdict='偏贵' if fair==0 or over>=.1 else ('偏便宜' if over<=-.1 else '合理')
    r2030=next(r for r in rows if r['year']==2030)
    result=dict(ticker=ticker,scenario=scenario,close=f['close'],fair=fair,over=over,verdict=verdict,
        ev=ev,pv_explicit=sum(r['pv'] for r in rows),pv_terminal=pvterm,tv_share=pvterm/ev if ev>0 else None,
        cash=cash,investments=investments,stub_bridge=bridge_stub,claim_assets=assets,shares_m=cap[0],straight_debt=cap[1],
        debt_floor=claims(0,*cap),funding_gap=funding,funding_peak_year=peak_year,equity_raise_stress_fair=price_equity_raise,
        revenue_2027=rev[2027],revenue_2030=rev[2030],revenue_2035=rev[2035],capex_2030=r2030['capex'],
        wacc=a['wacc'],g=a['g'],net_capital_ratio=a['net_capital_ratio'],dep_terminal=a['dep_terminal'],margin_terminal=a['margin_terminal'],
        terminal_fcf_margin=term_fcf/rt,terminal_reinvestment=term_capex-term_da,terminal_fcf=term_fcf,
        terminal_ppe_gap=K-Kt,stop_new_calls=fair*1.1,
        cumulative_fcff_through_2028=sum(r['fcff'] for r in rows if r['year']<=2028))
    return result,rows


def main():
    facts,assumptions=load();results=[];projections=[];sensitivity=[];reverse=[]
    for ticker in facts:
        for scenario in SCENARIOS:
            res,rows=project(ticker,scenario,facts,assumptions);results.append(res);projections+=rows
        base=assumptions[ticker]['base']
        for w in [base['wacc']-.02,base['wacc'],base['wacc']+.02]:
            for k in [base['net_capital_ratio']-.2,base['net_capital_ratio'],base['net_capital_ratio']+.2]:
                r,_=project(ticker,'base',facts,assumptions,dict(wacc=w,net_capital_ratio=k))
                sensitivity.append(dict(ticker=ticker,kind='grid',wacc=w,net_capital_ratio=k,fair=r['fair'],verdict=r['verdict']))
        for name,override in [('no_capex_holiday',{'maintenance_floor':1.}),('zero_terminal_growth',{'g':0.}),('remove_warrants',{'remove_warrants':True}) if ticker=='NBIS' else ('remove_capped_calls',{'remove_capped_calls':True}),('book_debt',{'book_debt':True}) if ticker=='NBIS' else ('capex_q4_high',{'capex_q4':13.})]:
            r,_=project(ticker,'base',facts,assumptions,override)
            sensitivity.append(dict(ticker=ticker,kind=name,wacc=r['wacc'],net_capital_ratio=r['net_capital_ratio'],fair=r['fair'],verdict=r['verdict']))
        # 固定 2027 收入与早期资本投入，只改 2028 起收入规模；不是预测或概率。
        lo,hi=.5,3.
        for _ in range(80):
            mid=(lo+hi)/2;r,_=project(ticker,'base',facts,assumptions,{'revenue_scale':mid})
            if r['fair']<facts[ticker]['close']: lo=mid
            else: hi=mid
        r,_=project(ticker,'base',facts,assumptions,{'revenue_scale':(lo+hi)/2})
        kl,kh=.4,2.
        for _ in range(80):
            km=(kl+kh)/2;kr,_=project(ticker,'base',facts,assumptions,{'net_capital_ratio':km})
            if kr['fair']>facts[ticker]['close']: kl=km
            else: kh=km
        kr,_=project(ticker,'base',facts,assumptions,{'net_capital_ratio':(kl+kh)/2})
        br,_=project(ticker,'base',facts,assumptions)
        required_ev=claims(facts[ticker]['close'],*capital(facts[ticker],ticker))-br['cash']-br['investments']-br['stub_bridge']
        reverse.append(dict(ticker=ticker,scale=(lo+hi)/2,implied_revenue_2027=r['revenue_2027'],implied_revenue_2030=r['revenue_2030'],fair=r['fair'],matched=abs(r['fair']-facts[ticker]['close'])<1e-6,
            implied_net_capital_ratio=(kl+kh)/2,capital_ratio_change=(kl+kh)/2/base['net_capital_ratio']-1,capital_fair=kr['fair'],market_implied_ev=required_ev,market_ev_to_2027_revenue=required_ev/br['revenue_2027']))
    write_csv('valuation.csv',results);write_csv('projections.csv',projections);write_csv('sensitivity.csv',sensitivity);write_csv('reverse.csv',reverse)
    inputs=[BASE/'facts.json',BASE/'assumptions.json',Path(__file__),BASE/'source_manifest.json',BASE/'evidence.json']
    (BASE/'model_manifest.json').write_text(json.dumps({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},indent=2)+'\n')
    for r in results: print(r['ticker'],r['scenario'],f"fair={r['fair']:.2f} EV={r['ev']:.2f} TV={r['tv_share']} gap={r['funding_gap']:.2f}")
    print('reverse',reverse)

if __name__=='__main__': main()
