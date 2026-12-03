"""只读核查六只专项：独立公式，不导入被核查模型；只写核查记录。"""
from pathlib import Path
from copy import deepcopy
from datetime import date
import csv
import hashlib
import json
import math
import sys
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/valuation/six_review_2026-11-14'
CHECKS=[]


def rows(name):
    with (OUT/name).open() as f:return list(csv.DictReader(f))


def check(key,ok,detail=''):
    CHECKS.append(dict(check=key,passed=bool(ok),detail=str(detail)))


def close(key,actual,expected):
    x,y=float(actual),float(expected)
    check(key,math.isfinite(x) and math.isfinite(y) and math.isclose(x,y,rel_tol=1e-9,abs_tol=1e-8),f'{x:.12g} vs {y:.12g}')


def claim(p,c):
    n=c['shares_bn'];d=c['fixed_claims_bn']
    for bond in c.get('convertibles',[]):
        principal=bond['principal_bn'];strike=bond['strike'];shares=principal/strike
        d+=principal if p<=strike else shares*p
        if 'call_cap' in bond and p>strike:
            d-=shares*(min(p,bond['call_cap'])-strike)
    for w in c.get('warrants',[]):
        if p>w['strike']:d+=w['shares_bn']*(p-w['strike'])
    return n*p+d


def equity(ev,c):
    assets=ev+c['nonoperating_assets_bn']
    if assets<=claim(0,c):return 0.
    # 资本索偿是分段线性，遍历转股/封顶/行权断点，直接解直线，不复用主模型二分。
    knots={0.}
    for b in c.get('convertibles',[]):
        knots.add(b['strike'])
        if 'call_cap' in b:knots.add(b['call_cap'])
    knots.update(w['strike'] for w in c.get('warrants',[]))
    knots=sorted(knots);knots.append(max(knots[-1]+1,assets/c['shares_bn']+1))
    for low,high in zip(knots[:-1],knots[1:]):
        x,y=claim(low,c),claim(high,c)
        if x<=assets<=y:return low+(assets-x)*(high-low)/(y-x)
    raise ValueError('no piecewise root')


def independently_project(f,a):
    n=len(a['growth_after_first'])+1
    previous=f['revenue_ttm_bn'];sales=f['revenue_ntm_bn']*a.get('first_revenue_scale',1.)
    loss=a.get('loss_carryforward_bn',0.);cf=[]
    for j in range(n):
        if j:sales*=1+a['growth_after_first'][j-1]
        m=a['margin_first']+(a['margin_terminal']-a['margin_first'])*min(j/(a['margin_reach_year']-1),1)
        if a.get('margin_path'):m=a['margin_path'][j]
        ebit=sales*m
        usable=min(loss,max(ebit,0.)*a.get('loss_use_fraction',1.))
        taxable=max(ebit-usable,0.)
        loss=loss-usable+max(-ebit,0.)
        tax=taxable*a['tax_rate']
        z=min(j/(a['capital_reach_year']-1),1.)
        cp=sales*((1-z)*a['capex_first']+z*a['capex_terminal'])
        da=sales*((1-z)*a['da_first']+z*a['da_terminal'])
        nwc=(sales-previous)*a['nwc_fraction']
        reinvest=cp-da+nwc+sales*a.get('other_investment_fraction',0.)
        cash=ebit-tax-reinvest
        cf.append(dict(year=j+1,revenue_bn=sales,growth=sales/previous-1,margin=m,ebit_bn=ebit,tax_bn=tax,
                       nopat_bn=ebit-tax,capex_bn=cp,da_bn=da,nwc_bn=nwc,reinvestment_bn=reinvest,
                       fcff_bn=cash,pv_bn=cash*(1+a['discount'])**(-j-1)))
        previous=sales
    final_profit=sales*(1+a['terminal_growth'])*a['margin_terminal']*(1-a['tax_rate'])
    investment=final_profit*a['terminal_growth']/a['terminal_roic']
    terminal=(final_profit-investment)/(a['discount']-a['terminal_growth'])/(1+a['discount'])**n
    ev=sum(r['pv_bn'] for r in cf)+terminal
    ex=a['multiple_exit_year']
    mev=sum(r['pv_bn'] for r in cf[:ex])+max(cf[ex-1]['ebit_bn'],0)*a['exit_ebit_multiple']/(1+a['discount'])**ex
    return dict(fair=equity(ev,f['capital']),multiple_fair=equity(mev,f['capital']),enterprise_value_bn=ev,multiple_ev_bn=mev,
                pv_explicit_bn=sum(r['pv_bn'] for r in cf),pv_terminal_bn=terminal,terminal_share=terminal/ev,
                terminal_nopat_bn=final_profit,terminal_reinvestment_bn=investment),cf


def classify(p,v):
    if v<=0:return '偏贵'
    return '偏贵' if p>=v*1.1 else '偏便宜' if p<=v*.9 else '合理'


def main():
    F=json.loads((OUT/'facts.json').read_text());A=json.loads((OUT/'assumptions.json').read_text())
    E1=json.loads((OUT/'evidence_intc_be_tem.json').read_text());E2=json.loads((OUT/'evidence_lite_mrvl_tsm.json').read_text())
    for rel,digest in F['sources'].items():
        check('source:'+rel,(ROOT/rel).is_file() and hashlib.sha256((ROOT/rel).read_bytes()).hexdigest()==digest)
    manifest=json.loads((OUT/'manifest.json').read_text())
    for rel,digest in manifest['sha256'].items():
        check('sealed:'+rel,(ROOT/rel).is_file() and hashlib.sha256((ROOT/rel).read_bytes()).hexdigest()==digest)
    c=F['companies'];a=A['companies'];calcs={};flow={(r['ticker'],r['scenario'],int(r['year'])):r for r in rows('cashflows.csv')}
    check('six unique names',set(c)=={'INTC','BE','MRVL','TEM','LITE','TSM'})
    check('18 scenario rows',len(rows('operating_cases.csv'))==18)
    check('180 cashflow rows',len(flow)==180)
    for r in rows('operating_cases.csv'):
        t,case=r['ticker'],r['scenario'];v,cf=independently_project(c[t],a[t][case]);calcs[t,case]=(v,cf)
        for k,x in v.items():close(f'{t}.{case}.{k}',r[k],x)
        for year in cf:
            for k,x in year.items():close(f'{t}.{case}.year{year["year"]}.{k}',flow[t,case,year['year']][k],x)
        check(f'{t}.{case}.classification',r['verdict']==classify(c[t]['comparison_price'],v['fair']))
        if v['fair']>0:close(f'{t}.{case}.capital_residual',claim(float(r['fair']),c[t]['capital']),v['enterprise_value_bn']+c[t]['capital']['nonoperating_assets_bn'])
        ff=deepcopy(c[t]);ff['comparison_price']=9999;ff['quote_price']=1
        close(f'{t}.{case}.price_not_valuation_input',independently_project(ff,a[t][case])[0]['fair'],v['fair'])
    # 主要资本桥从证据账本重算，避免只检验总值代数。
    e=lambda k:E1['evidence'][k]['value'];q=lambda k:E2['facts'][k]['value']
    close('INTC shares',c['INTC']['capital']['shares_bn'],e('INTC_cover_shares')/1e9+.132)
    close('INTC fixed',c['INTC']['capital']['fixed_claims_bn'],(e('INTC_current_debt')+e('INTC_long_debt')+e('INTC_nci'))/1000)
    tax=next(x for x in F['supplemental'] if x.get('term')=='refundable_tax_receivables')
    taxpv=7.4/(1+a['INTC']['base']['discount'])+2.5/(1+a['INTC']['base']['discount'])**2
    close('INTC refundable tax PV',tax['pv_bn'],taxpv)
    investment=next(x['value'] for x in F['supplemental'] if x.get('tag')=='EquityInvestments')/1e9
    close('INTC assets',c['INTC']['capital']['nonoperating_assets_bn'],(e('INTC_cash')+e('INTC_short_investments'))/1000+.8*investment-3+taxpv)
    close('BE fixed',c['BE']['capital']['fixed_claims_bn'],.002950+(e('BE_financing_obligation_current')+e('BE_financing_obligation_long')+e('BE_finance_leases')+e('BE_nci'))/1000)
    close('MRVL fixed',c['MRVL']['capital']['fixed_claims_bn'],(q('mrvl_debt_face')+q('mrvl_contingent_liability'))/1000+.1)
    close('MRVL shares',c['MRVL']['capital']['shares_bn'],(q('mrvl_common')+q('mrvl_preferred')*q('mrvl_preferred_ratio')+q('mrvl_rsus')+q('mrvl_psus_target')+q('mrvl_options'))/1e9)
    close('LITE fixed',c['LITE']['capital']['fixed_claims_bn'],(q('lite_current_debt')+q('lite_long_debt')-q('lite_note_book')+q('lite_unpaid_capex'))/1000)
    close('LITE shares',c['LITE']['capital']['shares_bn'],sum(q('lite_'+k) for k in ['common','preferred','rsus','psus_target','options'])/1e9)
    close('TEM assets',c['TEM']['capital']['nonoperating_assets_bn'],(e('TEM_cash')+.75*e('TEM_marketable_current')+.75*e('TEM_marketable_long'))/1000-.1)
    snap={r['ticker']:r for r in csv.DictReader((ROOT/'data/cc14/valuation/snapshot.csv').open())}
    fx=E2['derived']['TSM']['fx_spot_twd_per_usd']
    close('TSM debt and lease',c['TSM']['capital']['fixed_claims_bn'],(E2['derived']['TSM']['debt_current_plus_noncurrent_excl_leases_twdm']+38162.573)/1000/fx+float(snap['TSM']['nci'])/1e9)
    close('TSM local comparison',c['TSM']['comparison_price'],float(snap['TSM']['price_local_usd_per_unit']))
    summary=rows('summary.csv');check('six summary rows',len(summary)==6 and len({r['ticker'] for r in summary})==6)
    for r in summary:
        t=r['ticker'];v=calcs[t,'base'][0];p=c[t]['comparison_price']
        for k,expected in [('fair_mid',v['fair']),('multiple_fair',v['multiple_fair']),('over',p/v['fair']-1),('method_low',min(v['fair'],v['multiple_fair'])),('method_high',max(v['fair'],v['multiple_fair'])),('stop_dcf',v['fair']*1.1),('stop_multiple',v['multiple_fair']*1.1)]:close(t+'.summary.'+k,r[k],expected)
        check(t+'.summary.class',r['verdict']==classify(p,v['fair']) and r['multiple_verdict']==classify(p,v['multiple_fair']))
        both=all(classify(p,v[k])=='偏贵' for k in ['fair','multiple_fair'])
        check(t+'.summary.strength',r['confidence']==('两基准同向；条件性偏贵' if both else '方法分歧；不确认高估'))
    for r in rows('reverse_checks.csv'):
        t=r['ticker'];aa=deepcopy(a[t]['base']);cf=calcs[t,'base'][1];n=int(r['exit_year']);w=aa['discount'];p=c[t]['comparison_price']
        ev=sum(x['pv_bn'] for x in cf[:n])+cf[n-1]['ebit_bn']*float(r['price_justifying_exit_multiple'])/(1+w)**n
        close(t+'.reverse.multiple',claim(p,c[t]['capital']),ev+c[t]['capital']['nonoperating_assets_bn'])
        if r['price_justifying_discount']:
            aa['discount']=float(r['price_justifying_discount']);close(t+'.reverse.rate',independently_project(c[t],aa)[0]['fair'],p)
    for r in rows('sensitivity.csv'):
        t=r['ticker'];ff=deepcopy(c[t]);aa=deepcopy(a[t]['base']);test=r['test']
        if test.startswith('discount_'):aa['discount']+=-.02 if 'down' in test else .02
        elif test.startswith('margin_'):
            for k in ['margin_first','margin_terminal']:aa[k]+= -.05 if 'down' in test else .05
        elif test.startswith('capex_'):
            for k in ['capex_first','capex_terminal']:aa[k]+= -.02 if 'down' in test else .02
        elif test.startswith('terminal_growth'):aa['terminal_growth']=.02 if '2pct' in test else .04
        elif test.startswith('terminal_roic'):aa['terminal_roic']+=-.05 if 'down' in test else .05
        elif test=='shares_plus_5pct':ff['capital']['shares_bn']*=1.05
        elif test=='nci_plus_25pct':ff['capital']['fixed_claims_bn']+=16.642/4
        elif test=='nci_plus_10bn':ff['capital']['fixed_claims_bn']+=10.
        elif test=='nci_minus_10bn':ff['capital']['fixed_claims_bn']-=10.
        elif test.startswith('tax_receivables_'):
            w=a['INTC']['base']['discount'];pv=7.4/(1+w)+2.5/(1+w)**2
            ff['capital']['nonoperating_assets_bn']+=(9.9 if test=='tax_receivables_par' else 0.)-pv
        elif test=='no_loss_tax_offset':aa['loss_use_fraction']=0.
        elif test=='existing_federal_tax_shield_mechanical_upper':aa['loss_carryforward_bn']=.3328/.21
        elif test=='profitability_failure':aa.update(margin_first=-.06,margin_terminal=0.)
        elif test=='control_warrant_only':ff['capital']['warrants'].append({'shares_bn':.241,'strike':20.})
        elif test=='classiq_cash_only':ff['capital']['nonoperating_assets_bn']-=2.25
        elif test=='unvested_large_warrant_excluded':ff['capital']['warrants']=ff['capital']['warrants'][1:]
        elif test=='omit_existing_leases_counterfactual':ff['capital']['fixed_claims_bn']-=38162.573/1000/fx
        else:raise ValueError(test)
        v,_=independently_project(ff,aa)
        for k in ['fair','multiple_fair']:close(t+'.'+test+'.'+k,r[k],v[k])
    for i,r in enumerate(rows('merger_pair.csv')):
        case=r['scenario'];evkey='enterprise_value_bn' if r['method']=='dcf' else 'multiple_ev_bn'
        evm=calcs['MRVL',case][0][evkey];evl=calcs['LITE',case][0][evkey]
        w=a['MRVL']['base']['discount'];g=a['MRVL']['base']['terminal_growth'];annual=float(r['annual_synergy_bn'])
        net=annual*(1-a['MRVL']['base']['tax_rate'])*(1-g/.25)
        pv=sum(net*min((year-2)/3,1)/(1+w)**year for year in range(3,11))+net*(1+g)/(w-g)/(1+w)**10
        close(f'merger.{i}.synergy',r['synergy_pv_bn'],pv)
        close(f'merger.{i}.ratio',r['lite_fair'],float(r['mrvl_fair'])*E2['facts']['deal_ratio']['value'])
        assets=evm+evl+c['MRVL']['capital']['nonoperating_assets_bn']+c['LITE']['capital']['nonoperating_assets_bn']+pv-float(r['integration_cost_bn'])
        close(f'merger.{i}.capital',claim(float(r['mrvl_fair']),c['MRVL']['capital'])+claim(float(r['lite_fair']),c['LITE']['capital']),assets)
    target={};stored={(r['owner'],int(r['year'])):r for r in rows('personalis_cashflows.csv')}
    for owner,f in F['personalis_forecasts'].items():
        data=f['rows'];key=next(k for k in data if k.startswith('Unlevered Free Cash Flow'));w=a['TEM']['base']['discount'];g=A['transactions']['tem_personalis']['terminal_growth'];total=0.
        for year in f['years'][1:]:
            cash=(data[key][str(year)]-data.get('(Plus): SBC',{}).get(str(year),0.))/1000
            time=(date(year,12,31)-date(2026,11,13)).days/365.25;pv=cash/(1+w)**time;total+=pv
            close(f'{owner}.{year}.economic',stored[owner,year]['economic_fcf_bn'],cash)
            close(f'{owner}.{year}.pv',stored[owner,year]['pv_bn'],pv)
        terminal=cash*(1+g)/(w-g)/(1+w)**time;target[owner]=total+terminal
        v=next(r for r in rows('personalis_values.csv') if r['owner']==owner)
        close(owner+'.target_EV',v['enterprise_value_bn'],target[owner]);close(owner+'.terminal',v['terminal_pv_bn'],terminal)
    for i,r in enumerate(rows('tem_transaction.csv')):
        eligible=float(r['eligible_shares_bn']);vwap=float(r['vwap']);fraction=float(r['cash_fraction'])
        ratio=.3356 if vwap<=48.42 else 16.25/vwap;new=eligible*(1-fraction)*ratio;cash=eligible*fraction*16.25
        terms=F['personalis_merger'];expected_eligible=(terms['illustrative_common_shares_excluding_cancelled_shares'] if r['share_basis']=='common_illustration' else terms['anticipated_max_new_TEM_shares_including_awards']/.3356)/1e9
        close(f'TEM.{i}.eligible',eligible,expected_eligible);close(f'TEM.{i}.ratio',r['exchange_ratio'],ratio)
        close(f'TEM.{i}.new_shares',r['new_tem_shares_bn'],new);close(f'TEM.{i}.cash',r['cash_consideration_bn'],cash)
        cap=deepcopy(c['TEM']['capital']);cap['shares_bn']+=new
        cfg=A['transactions']['tem_personalis']
        ev=calcs['TEM','base'][0]['enterprise_value_bn']-.75*e('TEM_marketable_long')/1000+float(r['incremental_target_fraction'])*target[r['owner']]+cfg['target_cash_bn']-cfg['target_burn_and_costs_bn']-cash
        close(f'TEM.{i}.fair',r['fair'],equity(ev,cap))
        close(f'TEM.{i}.assets',r['assets_bn'],ev+cap['nonoperating_assets_bn'])
    doc=(OUT/'REPORT.md').read_text()
    for i,r in enumerate(rows('report_tables.csv')):
        cells=json.loads(r['cells']);line='| '+' | '.join(cells)+' |'
        check(f'doc.table.{i}',line in doc)
    for i,r in enumerate(rows('report_prose.csv')):check(f'doc.prose.{i}',r['text'] in doc)
    check('source tracing disclosed','不是已观测的可比交易报价' in doc and '不支持确定式偏贵标签' in doc)
    # 核查只写自己的记录。
    with (OUT/'verification_checks.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(CHECKS[0]));writer.writeheader();writer.writerows(CHECKS)
    failed=[x for x in CHECKS if not x['passed']]
    status=dict(status='failed' if failed else 'passed',checks=len(CHECKS),failures=failed,
                scope='来源/输出指纹、独立经营公式、分段线性股权求解、敏感性、交易索偿及文档转录；不证明假设正确')
    (OUT/'V_status_six_review.json').write_text(json.dumps(status,ensure_ascii=False,indent=2)+'\n')
    for x in failed[:20]:print(x)
    print(f"six_review {status['status']}: {len(CHECKS)-len(failed)}/{len(CHECKS)}")
    return bool(failed)


if __name__=='__main__':sys.exit(main())
