"""专项独立核查：源文件、输入语义、现金流恒等式、索偿守恒及报告数字。"""
from __future__ import annotations
import csv
import hashlib
import importlib.util
import json
import math
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/neocloud_2026-11-12'
SPEC=importlib.util.spec_from_file_location('neocloud_model',Path(__file__).with_name('model.py'))
M=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(M)
checks=[]


def check(name,ok,detail=''):
    checks.append(dict(name=name,passed=bool(ok),detail=str(detail)))


def near(a,b): return math.isclose(float(a),float(b),rel_tol=1e-9,abs_tol=1e-8)
def read(name):
    with (BASE/name).open() as f:return list(csv.DictReader(f))


def main():
    facts,ass=M.load()
    for key,item in json.loads((BASE/'source_manifest.json').read_text()).items():
        check('source-success:'+key,'error' not in item)
        for pk,hk in [('path','sha256'),('text_path','text_sha256')]:
            if pk in item: check('source-sha:'+key+':'+pk,hashlib.sha256((ROOT/item[pk]).read_bytes()).hexdigest()==item[hk])
    for ev in json.loads((BASE/'evidence.json').read_text()):
        p=ROOT/ev['path'];check('evidence-sha:'+ev['ticker']+':'+ev['field'],hashlib.sha256(p.read_bytes()).hexdigest()==ev['source_sha256'])
        if ev['value'] is not None:
            check('fact-evidence:'+ev['ticker']+':'+ev['field'],near(facts[ev['ticker']][ev['field']],ev['value']))
            check('excerpt:'+ev['ticker']+':'+ev['field'],ev['excerpt'] in p.read_text())
    # 手工核过的原文资产负债表格子，专防同名现金流行被当作余额。
    for t,k,v in [('NBIS','ar',4.0399),('NBIS','investments',1.6039),('NBIS','da_ytd',.8264),('NBIS','cash',7.4256),('CRWV','cash',4.122),('CRWV','debt_face',47.505),('CRWV','financelease',.649)]:
        check('semantic:'+t+':'+k,near(facts[t][k],v))
    for t,f in facts.items():
        check('positive-assets:'+t,all(f[k]>=0 for k in ['cash','ar','ppe','investments']))
        check('negative-investing-outflow:'+t,f['capex_cash_ytd']<0)
        check('balance-debt:'+t,f['debt_book']>0)
        p=BASE/'raw'/f'yf_{t}'/'history.csv'
        with p.open() as h:prices=list(csv.DictReader(h))
        check('close-asof:'+t,prices[-1]['Date'].startswith(ass['asof']) and near(prices[-1]['Close'],f['close']))
        history=(BASE/'raw'/f'{t.lower()}_history'/'source.txt').read_text()
        check('second-price-source:'+t,f"{f['close']:.2f}" in history)
    for path,digest in json.loads((BASE/'model_manifest.json').read_text()).items():
        check('model-input:'+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest)
    projs=read('projections.csv');vals=read('valuation.csv')
    for r in vals:
        t,s=r['ticker'],r['scenario'];a=ass[t][s];f=facts[t]
        label=t+':'+s
        rows=[x for x in projs if x['ticker']==t and x['scenario']==s]
        check('projection-count:'+label,len(rows)==ass['common']['last_year']-2026+1)
        last_k=f['ppe'];last_ar=f['ar'];last_dr=f['prepayment_liabilities'];last_pre=f['working_prepaid'];last_ap=f['working_payables'];pv=0
        for x in rows:
            y=x['year'];z={k:float(v) for k,v in x.items() if k not in ('ticker','scenario')}
            check('capital-continuity:'+label+y,near(z['ppe_start'],last_k))
            check('capital-identity:'+label+y,near(z['ppe_end'],z['ppe_start']-z['dep']+z['capex']))
            check('asset-nonnegative:'+label+y,min(z[k] for k in ['ppe_end','dep','capex','ar','dr'])>=0)
            check('working-capital:'+label+y,near(z['delta_ar'],z['ar']-last_ar) and near(z['delta_dr'],z['dr']-last_dr))
            check('payables-prepaid:'+label+y,near(z['delta_prepaid'],z['prepaid']-last_pre) and near(z['delta_payables'],z['payables']-last_ap))
            check('net-working-capital:'+label+y,near(z['delta_nwc'],z['delta_ar']+z['delta_prepaid']-z['delta_payables']))
            independently=z['ebitda']-z['tax']-z['capex']-z['delta_ar']-z['delta_prepaid']+z['delta_payables']+z['delta_dr']
            check('fcff:'+label+y,near(z['fcff'],independently))
            check('cash-tax:'+label+y,near(z['tax'],max(z['ebitda']-z['dep'],0)*ass['common']['tax']))
            pv+=independently*z['remaining_fraction']/(1+a['wacc'])**z['time']
            last_k,last_ar,last_dr,last_pre,last_ap=z['ppe_end'],z['ar'],z['dr'],z['prepaid'],z['payables']
        # 终值从最后一年收入及统一规则独立重算。
        last=rows[-1];R=float(last['revenue']);Rn=R*(1+a['g']);K=a['net_capital_ratio']*Rn
        da=K*a['dep_terminal'];ebitda=Rn*a['margin_terminal']
        capex=da+K*a['g']
        dr=a['dr_terminal_ratio']*(Rn-R)
        ar=(ass['common']['ar_revenue_ratio']+ass['common']['ar_deferred_ratio']*a['dr_terminal_ratio'])*(Rn-R)
        dpre=ass[t]['prepaid_revenue_ratio']*(Rn-R)
        dap=ass[t]['payables_capex_ratio']*(capex-float(last['capex']))+ass[t]['payables_revenue_ratio']*(Rn-R)
        tf=ebitda-max(0,ebitda-da)*ass['common']['tax']-capex+dr-ar-dpre+dap
        tv=max(0,tf)/(a['wacc']-a['g'])/(1+a['wacc'])**float(last['time'])
        check('terminal-reinvestment:'+label,near(r['terminal_reinvestment'],K*a['g']))
        check('terminal-cashflow:'+label,near(r['terminal_fcf'],tf))
        check('terminal-capital-continuity:'+label,near(float(last['ppe_end']),K))
        check('discounted-ev:'+label,near(r['ev'],pv+tv))
        check('terminal-share:'+label,near(r['pv_terminal'],tv))
        check('equity-bridge:'+label,near(r['claim_assets'],float(r['ev'])+float(r['cash'])+float(r['investments'])+float(r['stub_bridge'])))
        cap=M.capital(f,t);P=float(r['fair']);assets=float(r['claim_assets'])
        check('claims-conservation:'+label,near(M.claims(P,*cap),assets) if P>0 else assets<=M.claims(0,*cap))
        check('limited-liability:'+label,P>=0)
        check('dilution-stress:'+label,0<=float(r['equity_raise_stress_fair'])<=P+1e-9)
        rr,pp=M.project(t,s,facts,ass)
        for k,v in rr.items():
            if isinstance(v,(float,int)): check('repro:'+label+':'+k,near(v,r[k]))
            elif v is None: check('repro:'+label+':'+k,r[k]=='')
            else: check('repro:'+label+':'+k,v==r[k])
    # 人工可算的小模型，避免“重跑相同公式”成为唯一测试。
    c=(1000.,0.,[])
    check('unit:plain-equity',near(M.solve_price(100,c),100))
    note=dict(principal=10.,redemption=10.,conversion_shares_m=100.,cap=None)
    c=(1000.,0.,[note])
    check('unit:convert-out-of-money',near(M.solve_price(60,c),50))
    check('unit:convert-at-money',near(M.solve_price(110,c),100))
    check('unit:convert-in-money-no-double-debt',near(M.solve_price(220,c),200))
    note=dict(note,cap=150.)
    check('unit:capped-call',near(M.solve_price(215,(1000.,0.,[note])),200))
    check('unit:debt-floor',M.solve_price(9,c)==0)
    for r in read('reverse.csv'):
        check('reverse-revenue:'+r['ticker'],r['matched']=='True' and near(r['fair'],facts[r['ticker']]['close']))
        check('reverse-capital:'+r['ticker'],near(r['capital_fair'],facts[r['ticker']]['close']))
    for t in facts:
        grid=[r for r in read('sensitivity.csv') if r['ticker']==t and r['kind']=='grid']
        for w in sorted(set(r['wacc'] for r in grid)):
            rr=sorted([r for r in grid if r['wacc']==w],key=lambda r:float(r['net_capital_ratio']))
            check('monotone-capital:'+t+w,all(float(x['fair'])>=float(y['fair']) for x,y in zip(rr,rr[1:])))
        for k in sorted(set(r['net_capital_ratio'] for r in grid)):
            rr=sorted([r for r in grid if r['net_capital_ratio']==k],key=lambda r:float(r['wacc']))
            check('monotone-discount:'+t+k,all(float(x['fair'])>=float(y['fair']) for x,y in zip(rr,rr[1:])))
    report=(BASE/'REPORT.md').read_text()
    rspec=importlib.util.spec_from_file_location('neocloud_report',Path(__file__).with_name('build_report.py'))
    RM=importlib.util.module_from_spec(rspec);rspec.loader.exec_module(RM)
    saved=read('report_tables.csv')
    expected=RM.tables()
    check('report-register-derived',saved[:len(expected)]==expected and len(saved)==len(expected)+1)
    extra=json.loads(saved[-1]['cells'])
    check('report-extra-derived',extra==['CRWV',RM.num(facts['CRWV']['debt_due_2027']),RM.num(facts['CRWV']['prepayments_3m_outlook'])])
    for r in read('facts.csv'):
        check('facts-csv:'+r['ticker']+r['field'],near(r['value'],facts[r['ticker']][r['field']]))
    for r in saved:
        expected='| '+' | '.join(json.loads(r['cells']))+' |'
        check('report-row:'+r['section']+':'+r['key'],expected in report)
    if (BASE/'card_data.json').exists():
        card=json.loads((BASE/'card_data.json').read_text())
        for t in facts:
            vr=next(r for r in vals if r['ticker']==t and r['scenario']=='base')
            check('card:'+t,near(card[t]['fair'],vr['fair']) and near(card[t]['close'],vr['close']) and card[t]['verdict']==vr['verdict'])
    failed=[c for c in checks if not c['passed']]
    status=dict(passed=not failed,checks=len(checks),failed=failed,scope='验证来源完整性、财务行语义、公式及数值转录；不证明预测会实现，未给融资/违约/期限期权做完整定价。')
    (BASE/'V_status_neocloud.json').write_text(json.dumps(status,ensure_ascii=False,indent=2)+'\n')
    with (BASE/'verification_checks.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=['name','passed','detail']);w.writeheader();w.writerows(checks)
    print(json.dumps(status,ensure_ascii=False,indent=2))
    return int(bool(failed))

if __name__=='__main__':raise SystemExit(main())
