"""六只专项：经营利润—再投资现金流与中期经营利润倍数；不引用旧估值或现价定价。
货币单位十亿美元、股数十亿股，价格为美元/股（TSM每存托单位）。
"""
from copy import deepcopy
from pathlib import Path
import json
import math
import csv
import hashlib

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT/'research/valuation/six_review_2026-11-14'


def capital_claims(price, capital):
    """总资本索偿；转债本金不与转换股数重复计价，封顶看涨只取内在抵销值。"""
    value = capital['shares_bn'] * price + capital['fixed_claims_bn']
    for note in capital.get('convertibles', []):
        n = note['principal_bn'] / note['strike']
        value += max(note['principal_bn'], n * price)
        cap = note.get('call_cap')
        if cap is not None:
            value -= n * max(min(price, cap) - note['strike'], 0.)
    for w in capital.get('warrants', []):
        value += w['shares_bn'] * max(price - w['strike'], 0.)
    return value


def solve_equity(assets, capital):
    if capital['shares_bn'] <= 0:
        raise ValueError('股数必须为正')
    if assets <= capital_claims(0., capital):
        return 0.
    lo, hi = 0., max(1., assets / capital['shares_bn'])
    while capital_claims(hi, capital) < assets:
        hi *= 2
    for _ in range(120):
        p = (lo + hi) / 2
        if capital_claims(p, capital) < assets:
            lo = p
        else:
            hi = p
    return (lo + hi) / 2


def blend_path(first, final, years, reach):
    return [first + (final-first) * min(i/(reach-1), 1.) for i in range(years)]


def project(fact, assumption):
    """滚动未来年度：首年用同日NTM收入，明确经营利润率、税、资本需求，终值扣再投资。"""
    a = deepcopy(assumption)
    w, g, roic = a['discount'], a['terminal_growth'], a['terminal_roic']
    if not (0 <= g < w and roic > g):
        raise ValueError('终值要求折现率大于增长、资本回报率大于增长')
    years = len(a['growth_after_first']) + 1
    margins = a.get('margin_path') or blend_path(a['margin_first'], a['margin_terminal'], years, a['margin_reach_year'])
    if len(margins) != years or abs(margins[-1]-a['margin_terminal']) > 1e-10:
        raise ValueError('经营利润路径与终值利润率不一致')
    rows = []
    prev = fact['revenue_ttm_bn']
    revenue = fact['revenue_ntm_bn'] * a.get('first_revenue_scale', 1.)
    nol = a.get('loss_carryforward_bn', 0.)
    for i in range(years):
        year = i+1
        if i:
            revenue *= 1 + a['growth_after_first'][i-1]
        ebit = revenue * margins[i]
        used_loss = min(max(ebit,0.) * a.get('loss_use_fraction', 1.), nol)
        nol = nol - used_loss + max(-ebit, 0.)
        tax = max(ebit - used_loss, 0.) * a['tax_rate']
        nopat = ebit - tax
        if a['reinvestment_mode'] == 'sales_capital':
            reinvestment = (revenue-prev) / a['sales_capital']
            capex, depreciation, nwc = None, None, None
        elif a['reinvestment_mode'] == 'explicit':
            cp = blend_path(a['capex_first'], a['capex_terminal'], years, a['capital_reach_year'])[i]
            da = blend_path(a['da_first'], a['da_terminal'], years, a['capital_reach_year'])[i]
            capex, depreciation = revenue*cp, revenue*da
            nwc = (revenue-prev)*a['nwc_fraction']
            reinvestment = capex-depreciation+nwc+revenue*a.get('other_investment_fraction',0.)
        else:
            raise ValueError('未知再投资模型')
        fcff = nopat - reinvestment
        pv = fcff / (1+w)**year
        rows.append(dict(year=year,revenue_bn=revenue,growth=revenue/prev-1,margin=margins[i],
                         ebit_bn=ebit,tax_bn=tax,nopat_bn=nopat,reinvestment_bn=reinvestment,
                         capex_bn=capex,da_bn=depreciation,nwc_bn=nwc,fcff_bn=fcff,pv_bn=pv))
        prev = revenue
    tv_nopat = revenue*(1+g)*a['margin_terminal']*(1-a['tax_rate'])
    tv_reinvest = tv_nopat*g/roic
    terminal = (tv_nopat-tv_reinvest)/(w-g)
    pv_explicit = sum(x['pv_bn'] for x in rows)
    pv_terminal = terminal/(1+w)**years
    ev = pv_explicit+pv_terminal
    assets = ev+fact['capital']['nonoperating_assets_bn']
    fair = solve_equity(assets,fact['capital'])
    # 倍数法是另一种终值闭合，不伪称经营假设完全独立；前期FCFF含融资缺口。
    exit_year = a['multiple_exit_year']
    if not 1 <= exit_year <= years:
        raise ValueError('退出年份超出经营路径')
    exit_ebit = rows[exit_year-1]['ebit_bn']
    exit_ev = max(exit_ebit,0.)*a['exit_ebit_multiple']
    mult_ev = sum(x['pv_bn'] for x in rows[:exit_year])+exit_ev/(1+w)**exit_year
    mult_fair = solve_equity(mult_ev+fact['capital']['nonoperating_assets_bn'],fact['capital'])
    return dict(fair=fair,multiple_fair=mult_fair,enterprise_value_bn=ev,multiple_ev_bn=mult_ev,
                pv_explicit_bn=pv_explicit,pv_terminal_bn=pv_terminal,
                terminal_share=pv_terminal/ev if ev else math.nan,
                terminal_nopat_bn=tv_nopat,terminal_reinvestment_bn=tv_reinvest,
                year1_revenue_bn=rows[0]['revenue_bn'],last_revenue_bn=rows[-1]['revenue_bn'],
                exit_ebit_bn=exit_ebit,exit_ebit_multiple=a['exit_ebit_multiple'],
                discount=w,margin_terminal=a['margin_terminal']), rows


def merged_pair(first, second, ev_first, ev_second, ratio, synergy_pv=0., extra_costs=0.):
    """并购完成条件：统一权益索偿求解，而非把两只独立价格直接平均。"""
    assets = (ev_first+ev_second+first['capital']['nonoperating_assets_bn']+
              second['capital']['nonoperating_assets_bn']+synergy_pv-extra_costs)
    def claim(p):
        return capital_claims(p,first['capital'])+capital_claims(ratio*p,second['capital'])
    lo,hi = 0., max(1., assets/first['capital']['shares_bn'])
    if assets <= claim(0.):
        return 0.,0.
    for _ in range(120):
        mid=(lo+hi)/2
        if claim(mid)<assets:lo=mid
        else:hi=mid
    p=(lo+hi)/2
    return p,ratio*p


def write_csv(path,rows):
    with path.open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def verdict(price,fair):
    return '偏贵' if fair<=0 or price/fair-1>=.1 else '偏便宜' if price/fair-1<=-.1 else '合理'


def main():
    facts=json.loads((OUT/'facts.json').read_text())
    assumptions=json.loads((OUT/'assumptions.json').read_text())
    results=[];flows=[]
    for ticker,f in facts['companies'].items():
        for case,a in assumptions['companies'][ticker].items():
            r,cf=project(f,a)
            r.update(ticker=ticker,scenario=case,price=f['comparison_price'],
                     over=f['comparison_price']/r['fair']-1 if r['fair'] else None,
                     verdict=verdict(f['comparison_price'],r['fair']))
            results.append(r)
            flows += [dict(ticker=ticker,scenario=case,**x) for x in cf]
    write_csv(OUT/'operating_cases.csv',results)
    write_csv(OUT/'cashflows.csv',flows)
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
