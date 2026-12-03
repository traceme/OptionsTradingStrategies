"""条件交易、单因素压力和最终研究判断；不将反推参数写回主情景。"""
from pathlib import Path
from copy import deepcopy
from datetime import date
import sys
import json
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from valuation.six_review.model import OUT,project,capital_claims,solve_equity,merged_pair,write_csv,verdict


def target_value(forecast,w,g):
    rows=forecast['rows']
    key=next(k for k in rows if k.startswith('Unlevered Free Cash Flow'))
    sbc=rows.get('(Plus): SBC',{})
    cf=[]
    for year in forecast['years']:
        if year<2027:continue
        t=(date(year,12,31)-date(2026,11,13)).days/365.25
        economic=(rows[key][str(year)]-sbc.get(str(year),0.))/1000
        cf.append(dict(year=year,time=t,reported_fcf_bn=rows[key][str(year)]/1000,
                       sbc_deduction_bn=sbc.get(str(year),0.)/1000,economic_fcf_bn=economic,
                       pv_bn=economic/(1+w)**t))
    # 已含投入的管理层末年经济FCF延伸；不是新增承诺，不额外加回SBC。
    tv=cf[-1]['economic_fcf_bn']*(1+g)/(w-g)/(1+w)**cf[-1]['time']
    return sum(x['pv_bn'] for x in cf)+tv,cf,tv


def reverse_discount(f,a,price):
    low,high=.06,.25
    al,ah=deepcopy(a),deepcopy(a)
    al['discount']=low;ah['discount']=high
    if not project(f,al)[0]['fair']>=price>=project(f,ah)[0]['fair']:return None
    for _ in range(80):
        mid=(low+high)/2;b=deepcopy(a);b['discount']=mid
        if project(f,b)[0]['fair']>price:low=mid
        else:high=mid
    return (low+high)/2


def main():
    F=json.loads((OUT/'facts.json').read_text());A=json.loads((OUT/'assumptions.json').read_text())
    facts=F['companies'];ass=A['companies'];base={};flows={};sensitivity=[];reverse=[]
    for t,f in facts.items():
        a=ass[t]['base'];base[t],flows[t]=project(f,a)
        changes=[('discount_down_2pp',{'discount':a['discount']-.02}),('discount_up_2pp',{'discount':a['discount']+.02}),
                 ('margin_down_5pp',{'margin_first':a['margin_first']-.05,'margin_terminal':a['margin_terminal']-.05}),
                 ('margin_up_5pp',{'margin_first':a['margin_first']+.05,'margin_terminal':a['margin_terminal']+.05}),
                 ('capex_down_2pp',{'capex_first':a['capex_first']-.02,'capex_terminal':a['capex_terminal']-.02}),
                 ('capex_up_2pp',{'capex_first':a['capex_first']+.02,'capex_terminal':a['capex_terminal']+.02}),
                 ('terminal_growth_2pct',{'terminal_growth':.02}),('terminal_growth_4pct',{'terminal_growth':.04}),
                 ('terminal_roic_down_5pp',{'terminal_roic':a['terminal_roic']-.05}),
                 ('terminal_roic_up_5pp',{'terminal_roic':a['terminal_roic']+.05}),
                 ('no_loss_tax_offset',{'loss_use_fraction':0.})]
        if t=='TEM':
            changes += [('existing_federal_tax_shield_mechanical_upper',{'loss_carryforward_bn':.3328/.21}),
                        ('profitability_failure',{'margin_first':-.06,'margin_terminal':0.})]
        for label,delta in changes:
            b=deepcopy(a);b.update(delta);r,_=project(f,b)
            sensitivity.append(dict(ticker=t,test=label,fair=r['fair'],multiple_fair=r['multiple_fair'],verdict=verdict(f['comparison_price'],r['fair'])))
        for label in ['shares_plus_5pct']+({'INTC':['nci_plus_25pct','nci_plus_10bn','nci_minus_10bn','tax_receivables_zero','tax_receivables_par','control_warrant_only','classiq_cash_only'],
                                            'MRVL':['unvested_large_warrant_excluded'],
                                            'TSM':['omit_existing_leases_counterfactual']}.get(t,[])):
            ff=deepcopy(f);c=ff['capital']
            if label=='shares_plus_5pct':c['shares_bn']*=1.05
            elif label=='nci_plus_25pct':c['fixed_claims_bn']+=16.642*.25
            elif label=='nci_plus_10bn':c['fixed_claims_bn']+=10.
            elif label=='nci_minus_10bn':c['fixed_claims_bn']-=10.
            elif label.startswith('tax_receivables_'):
                pv=next(x['pv_bn'] for x in F['supplemental'] if x.get('term')=='refundable_tax_receivables')
                c['nonoperating_assets_bn']+= (9.9 if label=='tax_receivables_par' else 0.)-pv
            elif label=='control_warrant_only':c['warrants'].append(dict(shares_bn=.241,strike=20.))
            elif label=='classiq_cash_only':c['nonoperating_assets_bn']-=2.25
            elif label=='unvested_large_warrant_excluded':c['warrants']=c['warrants'][1:]
            elif label=='omit_existing_leases_counterfactual':c['fixed_claims_bn']-=next(x['value_usd_bn'] for x in F['supplemental'] if x.get('term')=='total lease carrying amount')
            r,_=project(ff,a)
            sensitivity.append(dict(ticker=t,test=label,fair=r['fair'],multiple_fair=r['multiple_fair'],verdict=verdict(f['comparison_price'],r['fair'])))
        n=a['multiple_exit_year'];cf=flows[t];assets_required=capital_claims(f['comparison_price'],f['capital'])-f['capital']['nonoperating_assets_bn']
        multiple=(assets_required-sum(x['pv_bn'] for x in cf[:n]))*(1+a['discount'])**n/cf[n-1]['ebit_bn']
        reverse.append(dict(ticker=t,base_discount=a['discount'],price_justifying_discount=reverse_discount(f,a,f['comparison_price']),
                            base_exit_multiple=a['exit_ebit_multiple'],price_justifying_exit_multiple=multiple,exit_year=n))
    write_csv(OUT/'sensitivity.csv',sensitivity);write_csv(OUT/'reverse_checks.csv',reverse)
    # 同一业务预测不同闭合方式，取区间展示方法风险，不制造加权中点。
    interpretation={
      'INTC':'两种基准都低于现价，偏贵倾向较明确，但价值取决于代工止亏和产品恢复，不能把基准现金流值当硬底价。参考卡的恢复/强转型均值不是概率期望；牛情景倍数法仍可能推翻偏贵。',
      'BE':'两种基准都支持偏贵倾向。估值依赖扩产兑现、现金回收与正常税率；高增长/高倍数联合情景可支持现价，因此不是无条件高估或做空结论。',
      'MRVL':'现金流法与中期盈利倍数法方向不同，不能稳健确认高估。维持高增长和合理盈利倍数可支持现价；尚未完成的换股合并需与LITE共同估值，不能用单一历史家族给确定卖出标签。',
      'TEM':'两种基准都支持偏贵倾向，且应在扣经常股权薪酬后考察经营利润。收购目标也有持续现金消耗，不能将管理层远期收入直接当现值；该判断仍依赖数据业务增长和费用摊薄。',
      'LITE':'现金流法与中期盈利倍数法分歧明显，不能稳健确认高估。债转股造成的历史会计亏损不能作低估值依据，真实稀释和扩产现金投入仍须计入；交易完成时应按固定换股比例共同判断。',
      'TSM':'现金流基准贴近一成阈值，而盈利倍数法可支持更高价值；这点微小越线不足以形成稳健高估判断。只用本地折算价，不能用存托凭证溢价把合理公司判贵。'}
    summary=[]
    for t,f in facts.items():
        r=base[t];lo=min(r['fair'],r['multiple_fair']);hi=max(r['fair'],r['multiple_fair'])
        both=all(verdict(f['comparison_price'],v)=='偏贵' for v in [lo,hi])
        summary.append(dict(ticker=t,quote_price=f['quote_price'],comparison_price=f['comparison_price'],fair_mid=r['fair'],
                            over=f['comparison_price']/r['fair']-1,verdict=verdict(f['comparison_price'],r['fair']),
                            multiple_fair=r['multiple_fair'],multiple_verdict=verdict(f['comparison_price'],r['multiple_fair']),
                            method_low=lo,method_high=hi,stop_dcf=r['fair']*1.1,stop_multiple=r['multiple_fair']*1.1,
                            confidence='两基准同向；条件性偏贵' if both else '方法分歧；不确认高估',
                            interpretation=interpretation[t]))
    write_csv(OUT/'summary.csv',summary)
    transaction=[];pair=[];p=A['transactions']['mrvl_lite'];w=ass['MRVL']['base']['discount'];g=ass['MRVL']['base']['terminal_growth']
    for case in ['bear','base','bull']:
        rm,_=project(facts['MRVL'],ass['MRVL'][case]);rl,_=project(facts['LITE'],ass['LITE'][case])
        for annual in p['synergy_annual_bn']:
            # 税后协同、稳态再投资及逐步兑现；不预设交割概率。
            net=annual*(1-ass['MRVL']['base']['tax_rate'])*(1-g/.25)
            synergy=sum(net*min(max((year-p['first_synergy_year']+1)/(p['full_synergy_year']-p['first_synergy_year']+1),0),1)/(1+w)**year for year in range(1,11))
            synergy+=net*(1+g)/(w-g)/(1+w)**10
            for method,ev_key in [('dcf','enterprise_value_bn'),('multiple','multiple_ev_bn')]:
                pm,pl=merged_pair(facts['MRVL'],facts['LITE'],rm[ev_key],rl[ev_key],p['exchange_ratio'],synergy,p['integration_cost_bn'])
                pair.append(dict(scenario=case,method=method,annual_synergy_bn=annual,synergy_pv_bn=synergy,
                                 integration_cost_bn=p['integration_cost_bn'],mrvl_ev_bn=rm[ev_key],lite_ev_bn=rl[ev_key],mrvl_fair=pm,lite_fair=pl,ratio=p['exchange_ratio']))
    write_csv(OUT/'merger_pair.csv',pair)
    for method in ['dcf','multiple']:
        rows=[r for r in pair if r['scenario']=='base' and r['method']==method]
        transaction.append(dict(label='MRVL/LITE完成条件—'+('现金流法' if method=='dcf' else '盈利倍数法'),
            detail=f"基准经营路径、税前年度协同从{p['synergy_annual_bn'][0]:.2f}到{p['synergy_annual_bn'][-1]:.2f}十亿美元、整合支出{p['integration_cost_bn']:.2f}十亿美元时，MRVL为{min(r['mrvl_fair'] for r in rows):.2f}–{max(r['mrvl_fair'] for r in rows):.2f}美元；LITE为{min(r['lite_fair'] for r in rows):.2f}–{max(r['lite_fair'] for r in rows):.2f}美元，严格保持{p['exchange_ratio']:.1f}倍。未覆盖未知make-whole与最终股册变动；不是无条件目标价。"))
    # TEM的交易增量不是默认含进主值；共识是否已含并购未知，以增量全加/不加两端压力。
    p=A['transactions']['tem_personalis'];terms=F['personalis_merger'];tem=facts['TEM'];cap=tem['capital']
    tem_cases=[];target_flows=[];target_values=[]
    eligible={'common_illustration':terms['illustrative_common_shares_excluding_cancelled_shares']/1e9,
              'including_awards_estimated_upper':terms['anticipated_max_new_TEM_shares_including_awards']/terms['exchange_ratio_max']/1e9}
    for owner,forecast in F['personalis_forecasts'].items():
        value,cf,tv=target_value(forecast,ass['TEM']['base']['discount'],p['terminal_growth'])
        target_flows.extend(dict(owner=owner,**r) for r in cf)
        target_values.append(dict(owner=owner,enterprise_value_bn=value,terminal_pv_bn=tv,
                                  terminal_share=tv/value if value else None))
        for basis,shares in eligible.items():
            for vwap in p['vwap_scenarios']:
                ratio=.3356 if vwap<=48.42 else 16.25/vwap
                for cash_fraction in p['cash_fraction_scenarios']:
                    new=shares*(1-cash_fraction)*ratio;cash=shares*cash_fraction*16.25
                    for incremental in [0.,1.]:
                        c=deepcopy(cap);c['shares_bn']+=new
                        # 移除原股票资产后加目标现金；零增量端表示共识已含全部目标经营价值。
                        assets=base['TEM']['enterprise_value_bn']+cap['nonoperating_assets_bn']-.75*.212276
                        assets+=incremental*value+p['target_cash_bn']-p['target_burn_and_costs_bn']-cash
                        fair=solve_equity(assets,c)
                        tem_cases.append(dict(owner=owner,share_basis=basis,eligible_shares_bn=shares,vwap=vwap,exchange_ratio=ratio,
                                              cash_fraction=cash_fraction,new_tem_shares_bn=new,cash_consideration_bn=cash,
                                              incremental_target_fraction=incremental,target_ev_bn=value,assets_bn=assets,fair=fair))
    write_csv(OUT/'personalis_cashflows.csv',target_flows);write_csv(OUT/'personalis_values.csv',target_values);write_csv(OUT/'tem_transaction.csv',tem_cases)
    for value in target_values:
        rows=[r for r in tem_cases if r['owner']==value['owner']]
        transaction.append(dict(label='TEM/Personalis—'+('目标公司管理层预测' if value['owner']=='personalis_management' else '收购方管理层预测'),
            detail=f"目标经营价值{value['enterprise_value_bn']:.3f}十亿美元；不同交割均价、现金选择、奖励股数与共识去重压力下，完成交易的TEM条件价值{min(r['fair'] for r in rows):.2f}–{max(r['fair'] for r in rows):.2f}美元。目标公司预测扣回其加回的股权薪酬，收购方预测不重复扣。"))
    transaction.append(dict(label='TEM交易边界',detail='交割均价情景为'+ ' / '.join(f'{x:.2f}' for x in p['vwap_scenarios'])+'美元；现金选择为'+ ' / '.join(f'{x:.0%}' for x in p['cash_fraction_scenarios'])+'。含奖励股数仅为披露预期上界，不是法律登记上限。目标年末现金流按实际剩余年数折现，交割前现金消耗/费用用保守缓冲；不声称共识并表及双方内部交易已完全去重。'))
    transaction.append(dict(label='资本压力',detail='少数股东权益仍是账面代理，未闭环奖励/债券补偿以额外股数压力呈现；INTC控制权权证压力只改变资本索偿，不模拟失去代工控制权的业务价值，Classiq现金压力不计取得资产价值，均不是完整交易估值。'))
    write_csv(OUT/'transaction_cases.csv',transaction)
    print('ticker price DCF multiple method-range judgement')
    for r in summary:print(r['ticker'],*[round(r[k],3) for k in ['comparison_price','fair_mid','multiple_fair']],r['confidence'])
    for r in transaction:print(r['label'],r['detail'])


if __name__=='__main__':main()
