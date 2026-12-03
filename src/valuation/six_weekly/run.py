"""Roll the six-company valuation without rewriting the 2026-11-14 research.

Run only after the dated snapshot, risk run_manifest and SEC fetch are complete:
  python3 -I -W ignore src/valuation/six_weekly/run.py --asof 2026-11-20
No network, no market-price calibration, no average of the two methods.
"""
import argparse
from copy import deepcopy
import csv
from datetime import date
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'src'))
from valuation.six_review.model import project, merged_pair, solve_equity
from valuation.six_weekly.disclosures import audit_sec, digest, load

NAMES = ('INTC', 'BE', 'TEM', 'MRVL', 'LITE', 'TSM')
BASELINE = ROOT / 'research/valuation/six_review_2026-11-14'


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def csv_rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    if not rows:
        path.write_text('')
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def classify(price, value):
    # Integer scaling avoids 100 * 1.1 == 110.00000000000001 at the boundary.
    if value <= 0 or price * 10 >= value * 11:
        return '偏贵'
    if price * 10 <= value * 9:
        return '偏便宜'
    return '合理'


def joint_classification(price, dcf, earnings):
    first, second = classify(price, dcf), classify(price, earnings)
    return first if first == second else '方法分歧'


def validate_market_inputs(snapshot, risk_path, asof):
    rows = csv_rows(snapshot)
    s = {r['ticker']: r for r in rows}
    if any(sum(r['ticker'] == t for r in rows) != 1 for t in NAMES):
        raise ValueError('Snapshot must contain each company exactly once')
    if any(s[t]['asof'] != asof for t in NAMES):
        raise ValueError('Stale snapshot: every company must have requested asof')
    manifest_path = risk_path.parent / 'run_manifest.json'
    manifest = load(manifest_path)
    if manifest['asof'] != asof:
        raise ValueError('Stale risk run_manifest')
    if manifest['inputs_sha256'].get(str(snapshot.relative_to(ROOT))) != digest(snapshot):
        raise ValueError('Risk run uses another snapshot')
    if manifest['outputs_sha256'].get(str(risk_path.relative_to(ROOT))) != digest(risk_path):
        raise ValueError('Risk table hash mismatch')
    risk = {r['ticker']: r for r in csv_rows(risk_path)}
    for t in NAMES:
        r = risk[t]
        w = float(r['wacc_blume'])
        if not math.isclose(float(r['erp']), .05, abs_tol=1e-12):
            raise ValueError(f'Unapproved equity-risk-premium rule change: {t}')
        computed = float(r['r_10y']) + float(r['erp']) * max(.8, min(2., .67 * float(r['beta_raw']) + .33))
        if not math.isclose(w, computed, abs_tol=1e-9):
            raise ValueError(f'Blume risk formula mismatch: {t}')
        for key in ('price', 'ttm_revenue', 'rev_ntm', 'rev_fy1'):
            if not math.isfinite(float(s[t][key])) or float(s[t][key]) <= 0:
                raise ValueError(f'Invalid snapshot {t}.{key}')
        if not math.isfinite(w) or w <= .05:
            raise ValueError(f'Invalid risk rate: {t}')
    tsm = s['TSM']
    if tsm['price_local_date'] != asof:
        raise ValueError('TSM local comparison price is stale')
    expected = float(tsm['price_local']) * 5 / float(tsm['fx_local_per_usd'])
    if not math.isclose(expected, float(tsm['price_local_usd_per_unit']), rel_tol=1e-10):
        raise ValueError('TSM local price/ADS/FX mismatch')
    sources = {str(p.relative_to(ROOT)): digest(p) for p in (snapshot, risk_path, manifest_path)}
    return s, risk, sources


def roll_inputs(original_facts, original_assumptions, snapshot, risk, evidence, asof, reviews):
    facts, assumptions = deepcopy(original_facts), deepcopy(original_assumptions)
    facts['asof'] = asof
    facts['baseline_asof'] = original_facts['asof']
    facts['companies'] = {t: facts['companies'][t] for t in NAMES}
    audit = []

    def update(ticker, field, old, new, reason):
        audit.append(dict(ticker=ticker, field=field, before=old, after=new, changed=old != new, reason=reason))
        return new

    for t, f in facts['companies'].items():
        r = snapshot[t]
        for key, col, scale in [('quote_price', 'price', 1), ('comparison_price', 'price_local_usd_per_unit' if t == 'TSM' else 'price', 1),
                                ('revenue_ttm_bn', 'ttm_revenue', 1e9), ('revenue_ntm_bn', 'rev_ntm', 1e9),
                                ('fy1_revenue_bn', 'rev_fy1', 1e9), ('forward_eps_vendor', 'eps_fy1', 1)]:
            f[key] = update(t, key, f[key], float(r[col]) / scale, f'本期snapshot.{col}；预期不冒充公司指引')
        f['source_dates'] = {k: r[k] for k in ('asof', 'bs_end', 'ttm_end', 'shares_sec_date', 'yf_estimates_fetched_at_utc')}
        for case, a in assumptions['companies'][t].items():
            shift = original_assumptions['companies'][t][case]['discount'] - original_assumptions['companies'][t]['base']['discount']
            a['discount'] = update(t, f'{case}.discount', a['discount'], float(risk[t]['wacc_blume']) + shift,
                                   '本期Blume风险率；保留原熊牛风险差和全部经营假设')
    tax = next(x for x in facts['supplemental'] if x.get('term') == 'refundable_tax_receivables')
    old_pv = tax['pv_bn']
    elapsed = (date.fromisoformat(asof) - date.fromisoformat(original_facts['asof'])).days / 365.25
    tax['remaining_receipt_years'] = [max(0., y - elapsed) for y in tax['assumed_receipt_years']]
    tax['discount'] = assumptions['companies']['INTC']['base']['discount']
    tax['pv_bn'] = sum(amount / (1 + tax['discount']) ** years for amount, years in zip(
        [tax['current_bn'], tax['long_bn']], tax['remaining_receipt_years']))
    capital = facts['companies']['INTC']['capital']
    capital['nonoperating_assets_bn'] = update('INTC', 'capital.nonoperating_assets_bn', capital['nonoperating_assets_bn'],
        capital['nonoperating_assets_bn'] - old_pv + tax['pv_bn'],
        '税收应收款原假设回收时点不变；推进估值日并重折现，不添加新税盾')
    e = evidence['facts']
    value = lambda key: float(e[key]['value'])
    fx = float(snapshot['TSM']['fx_local_per_usd'])
    capital = facts['companies']['TSM']['capital']
    translated = {
        'shares_bn': float(snapshot['TSM']['shares_used']) / 1e9,
        'fixed_claims_bn': (evidence['derived']['TSM']['debt_current_plus_noncurrent_excl_leases_twdm'] + 38162.573) / 1000 / fx + float(snapshot['TSM']['nci']) / 1e9,
        'nonoperating_assets_bn': sum(value(k) for k in ('tsm_cash', 'tsm_liquid_fvoci_current', 'tsm_liquid_amortized_current')) / 1000 / fx - 8.,
    }
    for key, new in translated.items():
        capital[key] = update('TSM', 'capital.' + key, capital[key], new,
                              '原台币财报金额按本期汇率重译；保留经营现金储备、租赁及完整流动债口径')
    facts['companies']['TSM']['fx_twd_per_usd'] = fx
    for item in facts['supplemental']:
        if item.get('term') == 'total lease carrying amount':
            item['value_usd_bn'] = item['value_twd_m'] / 1000 / fx
    # Explicit, evidence-backed replacement only; never add a vendor share delta blindly.
    amended_accessions = set()
    for amendment in reviews.get('capital_updates', []):
        t, key = amendment['ticker'], amendment['field']
        accession = amendment['accession']
        if reviews['filings'][accession]['decision'] != 'capital_update':
            raise ValueError('Capital amendment lacks reviewed disclosure')
        c = facts['companies'][t]['capital']
        if c[key] != amendment['before'] or not amendment.get('reason'):
            raise ValueError(f'Capital bridge amendment baseline mismatch: {t}.{key}')
        c[key] = update(t, 'capital.' + key, c[key], amendment['after'], amendment['reason'] + '; ' + accession)
        amended_accessions.add(accession)
    required = {k for k, v in reviews.get('filings', {}).items() if v['decision'] == 'capital_update'}
    if amended_accessions != required:
        raise ValueError('Every capital-update disclosure needs a recorded capital bridge amendment')
    for t in NAMES:
        audit.append(dict(ticker=t, field='capital_bridge_review', before=original_facts['companies'][t]['capital'],
                          after=facts['companies'][t]['capital'], changed=original_facts['companies'][t]['capital'] != facts['companies'][t]['capital'],
                          reason='保留已核财报资本索偿；SEC新增披露按disclosure_review逐项处理。没有新披露不等于现款/股数逐日不变。'))
    assumptions['baseline_path'] = str(BASELINE.relative_to(ROOT))
    assumptions['asof'] = asof
    assumptions['classification_rule'] = '每法按含边界±10%；只有两法均偏贵才标两法偏贵。不平均，不预设名字。'
    assumptions['weekly_economic_change_rule'] = '全部增长、利润、税、再投资、倍数、终值及熊牛差沿用原假设；仅更新公开事实、市场输入及估值时点。'
    return facts, assumptions, audit


def transaction_cases(facts, assumptions, results):
    """Conditional values, never blended into standalone base values."""
    rows = []
    companies, a = facts['companies'], assumptions['companies']
    cfg = assumptions['transactions']['mrvl_lite']
    w, g = a['MRVL']['base']['discount'], a['MRVL']['base']['terminal_growth']
    for annual in cfg['synergy_annual_bn']:
        net = annual * (1 - a['MRVL']['base']['tax_rate']) * (1 - g / .25)
        synergy = sum(net * min(max((year - cfg['first_synergy_year'] + 1) / (cfg['full_synergy_year'] - cfg['first_synergy_year'] + 1), 0), 1) / (1+w)**year for year in range(1, 11))
        synergy += net * (1+g) / (w-g) / (1+w)**10
        for method, evkey in [('dcf', 'enterprise_value_bn'), ('earnings', 'multiple_ev_bn')]:
            mrvl, lite = merged_pair(companies['MRVL'], companies['LITE'], results['MRVL'][evkey], results['LITE'][evkey],
                                     cfg['exchange_ratio'], synergy, cfg['integration_cost_bn'])
            rows.append(dict(transaction='MRVL_LITE', method=method, annual_synergy_bn=annual, mrvl=mrvl, lite=lite,
                             ratio=cfg['exchange_ratio'], synergy_pv_bn=synergy, note='完成交易条件值；无完成概率、不得代替独立基准'))
    cfg = assumptions['transactions']['tem_personalis']
    terms = facts['personalis_merger']
    w, g = a['TEM']['base']['discount'], cfg['terminal_growth']
    for owner, forecast in facts['personalis_forecasts'].items():
        data = forecast['rows']
        key = next(k for k in data if k.startswith('Unlevered Free Cash Flow'))
        pv = 0.
        for year in forecast['years']:
            if year < 2027:
                continue
            cash = (data[key][str(year)] - data.get('(Plus): SBC', {}).get(str(year), 0.)) / 1000
            years = (date(year, 12, 31) - date.fromisoformat(facts['asof'])).days / 365.25
            pv += cash / (1+w)**years
        target = pv + cash * (1+g) / (w-g) / (1+w)**years
        eligible = {'common_illustration': terms['illustrative_common_shares_excluding_cancelled_shares'] / 1e9,
                    'including_awards_estimated_upper': terms['anticipated_max_new_TEM_shares_including_awards'] / terms['exchange_ratio_max'] / 1e9}
        election = facts.get('target_cash_election', {})
        if election:
            eligible['announced_common_estimate'] = election['eligible_common_shares_estimated'] / 1e9
        for basis, shares in eligible.items():
            fractions = ([election['cash_share_number'] / election['eligible_common_shares_estimated']]
                         if basis == 'announced_common_estimate' else cfg['cash_fraction_scenarios'])
            for vwap in cfg['vwap_scenarios']:
                ratio = .3356 if vwap <= 48.42 else 16.25 / vwap
                for cash_fraction in fractions:
                    for incremental in (0., 1.):
                        capital = deepcopy(companies['TEM']['capital'])
                        capital['shares_bn'] += shares * (1-cash_fraction) * ratio
                        assets = results['TEM']['enterprise_value_bn'] + capital['nonoperating_assets_bn'] - .75 * .212276
                        assets += incremental * target + cfg['target_cash_bn'] - cfg['target_burn_and_costs_bn'] - shares * cash_fraction * 16.25
                        rows.append(dict(transaction='TEM_Personalis', method='dcf', owner=owner, share_basis=basis, vwap=vwap,
                                         cash_fraction=cash_fraction, incremental_target_fraction=incremental, target_ev_bn=target,
                                         tem=solve_equity(assets, capital),
                                         note=('公布普通股现金选择条件值，税务阈值调整/奖励/融资费用未闭环，不能作为可执行估值' if basis == 'announced_common_estimate'
                                               else '历史现金比例压力，非本期已选择对价；共识去重上下端，不是交割预测')))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asof', required=True)
    args = parser.parse_args()
    asof = date.fromisoformat(args.asof).isoformat()
    out = ROOT / f'research/valuation/six_weekly_{asof}'
    if (out / 'manifest.json').exists():
        raise SystemExit('Sealed weekly output exists; refusing overwrite. Verify it instead.')
    review_path = out / 'disclosure_review.json'
    reviews = load(review_path)
    target_review_path = out / 'transaction_disclosure_review.json'
    target_review = load(target_review_path)
    if reviews['asof'] != asof or target_review['asof'] != asof:
        raise ValueError('Disclosure review date mismatch')
    snapshot_path = ROOT / 'data/cc14/valuation/snapshot.csv'
    risk_path = ROOT / 'research/cc14/sell/recheck/method/v3_beta.csv'
    snapshot, risk, sources = validate_market_inputs(snapshot_path, risk_path, asof)
    old_facts, old_assumptions = load(BASELINE / 'facts.json'), load(BASELINE / 'assumptions.json')
    sec_dir = ROOT / f'data/cc14/valuation/raw/sec/snap/{asof}'
    old_sec = sec_dir.parent / old_facts['asof']
    sec_audit, filings, fact_changes, sec_sources = audit_sec(ROOT, sec_dir, old_sec, NAMES, asof, reviews)
    sources.update(sec_sources)
    sources[str(target_review_path.relative_to(ROOT))] = digest(target_review_path)
    for rel, expected in target_review['sources'].items():
        if digest(ROOT / rel) != expected:
            raise ValueError(f'Target-company evidence drift: {rel}')
        sources[rel] = expected
    # Retained primary facts stay explicitly dated. Current mutable inputs are not
    # misrepresented as the baseline archive; new market inputs have their own hashes.
    for rel, expected in old_facts['sources'].items():
        if rel in ('data/cc14/valuation/snapshot.csv', 'research/cc14/sell/recheck/method/v3_beta.csv'):
            continue
        if digest(ROOT / rel) != expected:
            raise ValueError(f'Baseline evidence drift: {rel}')
        sources[rel] = expected
    for path in [review_path, BASELINE / 'facts.json', BASELINE / 'assumptions.json',
                 ROOT / f'data/valuation/six_weekly_{asof}/manifest.json',
                 ROOT / f'data/valuation/six_weekly_{asof}/sources.json']:
        sources[str(path.relative_to(ROOT))] = digest(path)
    evidence = load(BASELINE / 'evidence_lite_mrvl_tsm.json')
    facts, assumptions, updates = roll_inputs(old_facts, old_assumptions, snapshot, risk, evidence, asof, reviews)
    facts['sources'] = sources
    facts['weekly_operating_disclosures'] = reviews.get('operating_updates', [])
    facts['weekly_transaction_disclosures'] = reviews.get('transaction_updates', [])
    facts['capital_measurement_limits'] = reviews.get('capital_measurement_limits', [])
    facts['target_cash_election'] = target_review.get('cash_election', {})
    facts['transaction_execution_gate'] = target_review.get('execution_gate', {})
    facts['capital_measurement_dates'] = reviews.get('capital_measurement_dates', {})
    facts['target_transaction_status_review'] = target_review['conclusion']
    assumptions['common_limits'] += reviews.get('limitations', []) + [target_review['limits']]
    assumptions['common_limits'] += [
        '两法共用经营路径，仅终值闭合不同；不能称为两套独立经营预测，不能平均成唯一合理价。',
        '本期SEC最新submissions/companyfacts仅证明已核申报范围；资本桥仍有季末至当前经营现金流和激励归属盲区。',
        '行情采用本期常规交易收盘（半日市为提前收盘），披露为实际研究采集时点可得且SEC filingDate不晚于行情日的申报，可能含当日盘后信息；不声称均在收盘前已知，不是严格收盘前信息集。',
        '二手分析师预期采用本期实际抓取值，逐只时间见facts.source_dates；采集可发生于周五盘后，不保证这些预期在常规交易收盘前已经可得。',
        '期权以美股报价执行；TSM估值分类只用本地五股折美元比较价，不把存托溢价当公司高估。',
        'MRVL/LITE及TEM/Personalis保持独立经营反事实与完成交易条件值分列；不臆定交割概率。',
        '持仓和备兑执行数量不在本专项；输出是估值输入，不是下单指令。',
    ]
    results, cases, flows, summary = {}, [], [], []
    for t in NAMES:
        f = facts['companies'][t]
        for case, a in assumptions['companies'][t].items():
            result, cashflows = project(f, a)
            cases.append(dict(ticker=t, scenario=case, **result))
            flows.extend(dict(ticker=t, scenario=case, **r) for r in cashflows)
            if case == 'base':
                results[t] = result
        r = results[t]
        dcf, earnings, price = r['fair'], r['multiple_fair'], f['comparison_price']
        dc, ec = classify(price, dcf), classify(price, earnings)
        classification = joint_classification(price, dcf, earnings)
        summary.append(dict(ticker=t, asof=asof, comparison_price=price, quote_price=f['quote_price'], dcf=dcf, earnings=earnings,
                            dcf_class=dc, earnings_class=ec, classification=classification,
                            both_overvalued=dc == ec == '偏贵', method_low=min(dcf, earnings), method_high=max(dcf, earnings),
                            stop_dcf=1.1*dcf, stop_earnings=1.1*earnings,
                            dcf_premium=price/dcf-1 if dcf else None, earnings_premium=price/earnings-1 if earnings else None,
                            basis='本地股折算每存托单位美元' if t == 'TSM' else '美元每股',
                            confidence='两基准同向；条件性偏贵' if dc == ec == '偏贵' else '两法同向' if dc == ec else '方法分歧；不确认高估'))
    save(out / 'facts.json', facts)
    save(out / 'assumptions.json', assumptions)
    save(out / 'update_audit.json', dict(asof=asof, baseline_asof=old_facts['asof'], updates=updates, sec_review=sec_audit,
                                      no_market_price_fitting=True, retained_limits=assumptions['common_limits']))
    save(out / 'disclosure_filings.json', filings)
    save(out / 'companyfacts_changes.json', fact_changes)
    write_csv(out / 'disclosure_audit.csv', sec_audit)
    write_csv(out / 'summary.csv', summary)
    numbers = []
    def number(ticker, key, value, display, source_field):
        numbers.append(dict(key=ticker+'.'+key,ticker=ticker,value=value,display=display,source_field=source_field))
    for row in summary:
        ticker=row['ticker']
        for key in ('comparison_price','quote_price','dcf','earnings','method_low','method_high','stop_dcf','stop_earnings'):
            number(ticker,key,row[key],f'{row[key]:.2f}','summary.csv:'+key)
        for key in ('dcf_premium','earnings_premium'):
            if row[key] is not None:
                number(ticker,key,row[key],f'{row[key]:+.1%}','summary.csv:'+key)
        a=assumptions['companies'][ticker]['base']
        for key in ('multiple_exit_year','exit_ebit_multiple','discount','terminal_growth','margin_first','margin_terminal'):
            value=a[key]
            number(ticker,key,value,f'{value:g}' if key in ('multiple_exit_year','exit_ebit_multiple') else f'{value:.2%}',
                   'assumptions.json:companies.base.'+key)
        for key in ('new_rsu_shares','withheld_shares','tax_claim_proxy_usd','espp_shares_price_unknown','net_economic_shares'):
            value=sum(r.get('capital_movements',{}).get(key,0.) for r in reviews['filings'].values() if r['ticker']==ticker)
            number(ticker,key,value,f'{value:,.2f}' if key=='tax_claim_proxy_usd' else f'{value:,.0f}',
                   'disclosure_review.json:sum(capital_movements.'+key+')')
    for update in reviews.get('operating_updates',[]):
        for key in ('total_commitment_usd_m','annual_target_usd_m','annual_floor_usd_m'):
            number(update['ticker'],key,update[key],f'{update[key]:g}','disclosure_review.json:operating_updates.'+key)
    write_csv(out / 'number_register.csv', numbers)
    write_csv(out / 'operating_cases.csv', cases)
    write_csv(out / 'cashflows.csv', flows)
    write_csv(out / 'transaction_cases.csv', transaction_cases(facts, assumptions, results))
    old_tree = {str(p.relative_to(ROOT)): digest(p) for folder in (BASELINE, ROOT / 'src/valuation/six_review')
                for p in folder.rglob('*') if p.is_file() and '__pycache__' not in str(p)}
    code = {str(p.relative_to(ROOT)): digest(p) for p in Path(__file__).parent.glob('*.py')}
    outputs = {str(p.relative_to(ROOT)): digest(p) for p in out.iterdir() if p.is_file()}
    save(out / 'manifest.json', dict(schema='six-weekly/1', asof=asof, inputs_sha256=sources,
                                    code_sha256=code, preserved_baseline_sha256=old_tree, outputs_sha256=outputs))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
