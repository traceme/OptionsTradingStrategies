"""Independent weekly checks: re-use only the prior independent verifier's pure math.

Does NOT call project/solve_equity from the production model. Capital roots use
piecewise linear interpolation, not production bisection. Writes only this week's
verification records. A failed source fetch cannot be upgraded to a passing result.
"""
import argparse
from copy import deepcopy
import csv
from datetime import date
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'src'))
from valuation.six_review.verify import independently_project, claim, equity


def verify(asof):
    out = ROOT / f'research/valuation/six_weekly_{asof}'
    read = lambda name: json.loads((out / name).read_text())
    def rows(name):
        with (out / name).open() as stream:
            return list(csv.DictReader(stream))
    checks = []
    def check(key, ok, detail=''):
        checks.append(dict(check=key, passed=bool(ok), detail=str(detail)))
    def close(key, x, y):
        x, y = float(x), float(y)
        check(key, math.isfinite(x) and math.isfinite(y) and math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-8), f'{x:.12g} vs {y:.12g}')
    def classify(price, fair):
        return '偏贵' if fair <= 0 or price * 10 >= 11 * fair else '偏便宜' if price * 10 <= 9 * fair else '合理'
    manifest = read('manifest.json')
    for group in ('inputs_sha256', 'code_sha256', 'preserved_baseline_sha256', 'outputs_sha256'):
        for rel, expected in manifest[group].items():
            p = ROOT / rel
            check(group + ':' + rel, p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == expected)
    facts, assumptions = read('facts.json'), read('assumptions.json')
    old = ROOT / assumptions['baseline_path']
    original = json.loads((old / 'assumptions.json').read_text())
    old_facts = json.loads((old / 'facts.json').read_text())
    e1 = json.loads((old / 'evidence_intc_be_tem.json').read_text())
    e2 = json.loads((old / 'evidence_lite_mrvl_tsm.json').read_text())
    names = {'INTC', 'BE', 'TEM', 'MRVL', 'LITE', 'TSM'}
    check('exact company set', set(facts['companies']) == names)
    check('asof', facts['asof'] == assumptions['asof'] == manifest['asof'] == asof)
    snap = {r['ticker']: r for r in csv.DictReader((ROOT / 'data/cc14/valuation/snapshot.csv').open())}
    risk = {r['ticker']: r for r in csv.DictReader((ROOT / assumptions['risk_source']).open())}
    stored_flows = {(r['ticker'], r['scenario'], int(r['year'])): r for r in rows('cashflows.csv')}
    cases = rows('operating_cases.csv')
    check('18 scenario records', len(cases) == 18 and len({(r['ticker'], r['scenario']) for r in cases}) == 18)
    check('180 independent annual flows', len(stored_flows) == 180)
    computed = {}
    for t in names:
        check(t + '.snapshot date', snap[t]['asof'] == asof)
        f = facts['companies'][t]
        for key, col, scale in [('quote_price', 'price', 1), ('comparison_price', 'price_local_usd_per_unit' if t == 'TSM' else 'price', 1),
                                ('revenue_ttm_bn', 'ttm_revenue', 1e9), ('revenue_ntm_bn', 'rev_ntm', 1e9),
                                ('fy1_revenue_bn', 'rev_fy1', 1e9), ('forward_eps_vendor', 'eps_fy1', 1)]:
            close(t + '.snapshot.' + key, f[key], float(snap[t][col]) / scale)
        for case, a in assumptions['companies'][t].items():
            old_a = original['companies'][t][case]
            check(t + '.' + case + '.economic assumptions unchanged', {k:v for k,v in a.items() if k != 'discount'} == {k:v for k,v in old_a.items() if k != 'discount'})
            base = original['companies'][t]['base']['discount']
            close(t + '.' + case + '.risk update', a['discount'], float(risk[t]['wacc_blume']) + old_a['discount'] - base)
            computed[t, case] = independently_project(f, a)
            expected, cashflows = computed[t, case]
            record = next(r for r in cases if r['ticker'] == t and r['scenario'] == case)
            for key, value in expected.items():
                close(t + '.' + case + '.' + key, record[key], value)
            for cash in cashflows:
                for key, value in cash.items():
                    close(t + '.' + case + '.year' + str(cash['year']) + '.' + key, stored_flows[t, case, cash['year']][key], value)
            changed_quote = deepcopy(f)
            changed_quote.update(quote_price=1., comparison_price=999999.)
            independent = independently_project(changed_quote, a)[0]
            close(t + '.' + case + '.price independence dcf', independent['fair'], expected['fair'])
            close(t + '.' + case + '.price independence earnings', independent['multiple_fair'], expected['multiple_fair'])
    summary = rows('summary.csv')
    check('six distinct summary rows', len(summary) == 6 and {r['ticker'] for r in summary} == names)
    for r in summary:
        t = r['ticker']
        v = computed[t, 'base'][0]
        f = facts['companies'][t]
        p, d, e = f['comparison_price'], v['fair'], v['multiple_fair']
        for key, expected in [('comparison_price', p), ('quote_price', f['quote_price']), ('dcf', d), ('earnings', e),
                              ('method_low', min(d,e)), ('method_high', max(d,e)), ('stop_dcf', d*1.1), ('stop_earnings', e*1.1)]:
            close(t + '.summary.' + key, r[key], expected)
        for key, fair in [('dcf_premium',d),('earnings_premium',e)]:
            if fair:
                close(t+'.summary.'+key,r[key],p/fair-1)
            else:
                check(t+'.summary.'+key,r[key]=='')
        dc, ec = classify(p,d), classify(p,e)
        check(t + '.method classifications', r['dcf_class'] == dc and r['earnings_class'] == ec)
        check(t + '.dynamic joint class', r['classification'] == (dc if dc == ec else '方法分歧'))
        check(t + '.dynamic candidate', r['both_overvalued'] == str(dc == ec == '偏贵'))
        check(t + '.no average field', 'fair_mid' not in r)
    # Rebuild the original capital bridge from primary evidence, not saved totals.
    e = lambda key: float(e1['evidence'][key]['value'])
    q = lambda key: float(e2['facts'][key]['value'])
    supplement = old_facts['supplemental']
    fixed = {}
    tax = next(x for x in supplement if x.get('term') == 'refundable_tax_receivables')
    elapsed = (date.fromisoformat(asof) - date.fromisoformat(old_facts['asof'])).days / 365.25
    w = assumptions['companies']['INTC']['base']['discount']
    tax_pv = 7.4 / (1+w)**max(0.,1-elapsed) + 2.5 / (1+w)**max(0.,2-elapsed)
    investment = next(x['value'] for x in supplement if x.get('tag') == 'EquityInvestments') / 1e9
    fixed['INTC'] = dict(shares_bn=e('INTC_cover_shares')/1e9+.132,
        fixed_claims_bn=(e('INTC_current_debt')+e('INTC_long_debt')+e('INTC_nci'))/1000,
        nonoperating_assets_bn=(e('INTC_cash')+e('INTC_short_investments'))/1000+.8*investment-3+tax_pv)
    rsu = next(x['value'] for x in supplement if x.get('dimension') == 'us-gaap:RestrictedStockUnitsRSUMember')
    fixed['BE'] = dict(shares_bn=e('BE_cover_shares')/1e9+rsu/1e9,
        fixed_claims_bn=.002950+(e('BE_financing_obligation_current')+e('BE_financing_obligation_long')+e('BE_finance_leases')+e('BE_nci'))/1000,
        nonoperating_assets_bn=e('BE_cash')/1000-.25)
    fixed['TEM'] = dict(shares_bn=e('TEM_cover_shares')/1e9+.007868429, fixed_claims_bn=.2388+.022501,
        nonoperating_assets_bn=(e('TEM_cash')+.75*e('TEM_marketable_current')+.75*e('TEM_marketable_long'))/1000-.1)
    fixed['MRVL'] = dict(shares_bn=(q('mrvl_common')+q('mrvl_preferred')*q('mrvl_preferred_ratio')+q('mrvl_rsus')+q('mrvl_psus_target')+q('mrvl_options'))/1e9,
        fixed_claims_bn=(q('mrvl_debt_face')+q('mrvl_contingent_liability'))/1000+.1, nonoperating_assets_bn=q('mrvl_cash')/1000-.5)
    fixed['LITE'] = dict(shares_bn=sum(q('lite_'+k) for k in ('common','preferred','rsus','psus_target','options'))/1e9,
        fixed_claims_bn=(q('lite_current_debt')+q('lite_long_debt')-q('lite_note_book')+q('lite_unpaid_capex'))/1000,
        nonoperating_assets_bn=(q('lite_cash')+q('lite_short_investments'))/1000-.25)
    fx = float(snap['TSM']['fx_local_per_usd'])
    fixed['TSM'] = dict(shares_bn=float(snap['TSM']['shares_used'])/1e9,
        fixed_claims_bn=(e2['derived']['TSM']['debt_current_plus_noncurrent_excl_leases_twdm']+38162.573)/1000/fx+float(snap['TSM']['nci'])/1e9,
        nonoperating_assets_bn=sum(q(k) for k in ('tsm_cash','tsm_liquid_fvoci_current','tsm_liquid_amortized_current'))/1000/fx-8.)
    reviewed = read('disclosure_review.json')
    for t in names:
        for key in ('convertibles', 'warrants'):
            fixed[t][key] = deepcopy(old_facts['companies'][t]['capital'][key])
    # Read the originals again with a separate extraction path; do not trust the
    # generated review's delta or its copied transaction table for this check.
    raw_changes = {t:dict(shares=0.,claims=0.,new_rsu_shares=0.,withheld_shares=0.,espp_shares_price_unknown=0.) for t in ('MRVL','LITE')}
    measurement = {'MRVL':'2026-10-30','LITE':'2026-10-29'}
    for filing in read('form4_evidence.json'):
        t = filing['ticker']
        if t not in raw_changes:
            continue
        xml = ET.parse(ROOT/filing['path']).getroot()
        grant = withheld = tax_claim = espp = 0.
        for node in xml.findall('.//nonDerivativeTransaction')+xml.findall('.//derivativeTransaction'):
            code = node.findtext('transactionCoding/transactionCode')
            if code not in ('A','F'):
                continue
            check(filing['accession']+'.date after capital measurement',node.findtext('transactionDate/value') > measurement[t])
            quantity = float(node.findtext('transactionAmounts/transactionShares/value'))
            if code=='A':
                grant += float(node.findtext('underlyingSecurity/underlyingSecurityShares/value') or quantity)
            else:
                withheld += quantity
                tax_claim += quantity*float(node.findtext('transactionAmounts/transactionPricePerShare/value'))
        for note in xml.findall('.//footnotes/footnote'):
            text = ''.join(note.itertext())
            for match in re.finditer(r'Includes ([\d,]+) shares acquired pursuant to the Issuer.s Employee Stock Purchase Plan',text):
                check(filing['accession']+'.ESPP date after measurement','November 13, 2026' in text and '2026-11-13'>measurement[t])
                espp += float(match.group(1).replace(',',''))
        raw_changes[t]['shares'] += grant-withheld+espp
        raw_changes[t]['claims'] += tax_claim
        raw_changes[t]['new_rsu_shares'] += grant
        raw_changes[t]['withheld_shares'] += withheld
        raw_changes[t]['espp_shares_price_unknown'] += espp
    before_form4 = deepcopy(fixed)
    for change in reviewed.get('capital_updates', []):
        t, key = change['ticker'], change['field']
        close(t+'.amendment prior value', fixed[t][key], change['before']) if isinstance(change['before'], (int, float)) else check(t+'.amendment prior claims', fixed[t][key] == change['before'])
        fixed[t][key] = change['after']
    for t, delta in raw_changes.items():
        close(t+'.Form4 independent share bridge',fixed[t]['shares_bn'],before_form4[t]['shares_bn']+delta['shares']/1e9)
        close(t+'.Form4 independent tax settlement claim',fixed[t]['fixed_claims_bn'],before_form4[t]['fixed_claims_bn']+delta['claims']/1e9)
        close(t+'.Form4 no invented bank payment',fixed[t]['nonoperating_assets_bn'],before_form4[t]['nonoperating_assets_bn'])
    for t, capital in fixed.items():
        for key, expected in capital.items():
            actual = facts['companies'][t]['capital'][key]
            if isinstance(expected, list):
                check(t+'.capital.'+key, actual == expected)
            else:
                close(t+'.capital.'+key, actual, expected)
    close('TSM local price', facts['companies']['TSM']['comparison_price'], float(snap['TSM']['price_local'])*5/fx)
    # Independently check conditional transactions, including target cash burn and elapsed time.
    for i, row in enumerate(rows('transaction_cases.csv')):
        if row['transaction'] == 'MRVL_LITE':
            cfg = assumptions['transactions']['mrvl_lite']
            w = assumptions['companies']['MRVL']['base']['discount']
            g = assumptions['companies']['MRVL']['base']['terminal_growth']
            net = float(row['annual_synergy_bn'])*(1-assumptions['companies']['MRVL']['base']['tax_rate'])*(1-g/.25)
            pv = sum(net*min((year-2)/3,1)/(1+w)**year for year in range(3,11))+net*(1+g)/(w-g)/(1+w)**10
            close(f'transaction.{i}.synergy', row['synergy_pv_bn'], pv)
            close(f'transaction.{i}.ratio', row['lite'], float(row['mrvl'])*cfg['exchange_ratio'])
            key = 'enterprise_value_bn' if row['method'] == 'dcf' else 'multiple_ev_bn'
            assets = sum(computed[t,'base'][0][key]+facts['companies'][t]['capital']['nonoperating_assets_bn'] for t in ('MRVL','LITE'))+pv-cfg['integration_cost_bn']
            close(f'transaction.{i}.claims', claim(float(row['mrvl']),facts['companies']['MRVL']['capital'])+claim(float(row['lite']),facts['companies']['LITE']['capital']), assets)
        else:
            cfg = assumptions['transactions']['tem_personalis']
            forecast = facts['personalis_forecasts'][row['owner']]
            data = forecast['rows']
            key = next(k for k in data if k.startswith('Unlevered Free Cash Flow'))
            w = assumptions['companies']['TEM']['base']['discount']
            target = 0.
            for year in forecast['years'][1:]:
                cash = (data[key][str(year)]-data.get('(Plus): SBC',{}).get(str(year),0.))/1000
                time = (date(year,12,31)-date.fromisoformat(asof)).days/365.25
                target += cash/(1+w)**time
            target += cash*(1+cfg['terminal_growth'])/(w-cfg['terminal_growth'])/(1+w)**time
            close(f'transaction.{i}.target value',row['target_ev_bn'],target)
            terms = facts['personalis_merger']
            if row['share_basis'] == 'announced_common_estimate':
                election = facts['target_cash_election']
                shares = election['eligible_common_shares_estimated']/1e9
                close(f'transaction.{i}.announced cash fraction', row['cash_fraction'], election['cash_share_number']/election['eligible_common_shares_estimated'])
            else:
                shares = (terms['illustrative_common_shares_excluding_cancelled_shares'] if row['share_basis']=='common_illustration' else terms['anticipated_max_new_TEM_shares_including_awards']/.3356)/1e9
            vwap, fraction = float(row['vwap']),float(row['cash_fraction'])
            ratio = min(.3356,16.25/vwap)
            capital = deepcopy(facts['companies']['TEM']['capital'])
            capital['shares_bn'] += shares*(1-fraction)*ratio
            ev = computed['TEM','base'][0]['enterprise_value_bn']-.75*e('TEM_marketable_long')/1000+float(row['incremental_target_fraction'])*target+cfg['target_cash_bn']-cfg['target_burn_and_costs_bn']-shares*fraction*16.25
            close(f'transaction.{i}.TEM value',row['tem'],equity(ev,capital))
    # Source-ledger differences must equal the audit, including when there are none.
    changes = read('companyfacts_changes.json')
    filings = read('disclosure_filings.json')
    for r in rows('disclosure_audit.csv'):
        t = r['ticker']
        sec_root=ROOT/'data/cc14/valuation/raw/sec/snap'
        old_sub=json.loads((sec_root/old_facts['asof']/f'{t}_submissions.json').read_text())['filings']['recent']
        new_sub=json.loads((sec_root/asof/f'{t}_submissions.json').read_text())['filings']['recent']
        old_accessions=set(old_sub['accessionNumber'])
        new_accessions={acc for acc,day in zip(new_sub['accessionNumber'],new_sub['filingDate']) if day<=asof}-old_accessions
        check(t+'.independent new accession coverage',new_accessions=={x['accessionNumber'] for x in filings if x['ticker']==t})
        ledgers=[]
        for day in (old_facts['asof'],asof):
            raw=json.loads((sec_root/day/f'{t}_companyfacts.json').read_text())['facts']
            ledger=set()
            for namespace,tags in raw.items():
                for tag,record in tags.items():
                    for unit,entries in record.get('units',{}).items():
                        for entry in entries:
                            if entry.get('filed','')<=asof:
                                ledger.add(json.dumps(dict(namespace=namespace,tag=tag,unit=unit,**entry),sort_keys=True))
            ledgers.append(ledger)
        check(t+'.independent companyfacts added',int(r['facts_added'])==len(ledgers[1]-ledgers[0]))
        check(t+'.independent companyfacts removed',int(r['facts_removed'])==len(ledgers[0]-ledgers[1]))
        check(t+'.disclosure audit count',int(r['new_filings']) == sum(x['ticker']==t for x in filings))
        check(t+'.added facts count',int(r['facts_added']) == sum(x['ticker']==t and x['change']=='added_or_revised' for x in changes))
        check(t+'.removed facts count',int(r['facts_removed']) == sum(x['ticker']==t and x['change']=='removed_or_revised' for x in changes))
    registers=rows('number_register.csv')
    check('numeric registry unique keys',len(registers)==len({r['key'] for r in registers}))
    summary_by_ticker={r['ticker']:r for r in summary}
    for number in registers:
        t,key=number['ticker'],number['key'].split('.',1)[1]
        source=number['source_field']
        if source.startswith('summary.csv:'):
            expected=float(summary_by_ticker[t][key])
            display=f'{expected:+.1%}' if key.endswith('_premium') else f'{expected:.2f}'
        elif source.startswith('assumptions.json:'):
            expected=assumptions['companies'][t]['base'][key]
            display=f'{expected:g}' if key in ('multiple_exit_year','exit_ebit_multiple') else f'{expected:.2%}'
        elif 'sum(capital_movements.' in source:
            raw_key={'tax_claim_proxy_usd':'claims','net_economic_shares':'shares'}.get(key,key)
            expected=raw_changes.get(t,{}).get(raw_key,0.)
            display=f'{expected:,.2f}' if key=='tax_claim_proxy_usd' else f'{expected:,.0f}'
        else:
            expected=next(x[key] for x in reviewed['operating_updates'] if x['ticker']==t)
            display=f'{expected:g}'
        close('registry.'+number['key'],number['value'],expected)
        check('registry.display.'+number['key'],number['display']==display)
    target_review=read('transaction_disclosure_review.json')
    check('target review date', target_review['asof']==asof)
    target_sub=json.loads((ROOT/target_review['submissions_path']).read_text())['filings']['recent']
    actual_target={acc for acc,day in zip(target_sub['accessionNumber'],target_sub['filingDate']) if target_review['baseline_asof']<day<=asof}
    check('target independent complete accession coverage', actual_target==set(target_review['filings'])=={r['accessionNumber'] for r in target_review['new_filings']})
    def original_text(path):
        return ' '.join(BeautifulSoup(path.read_text(),'html.parser').get_text(' ',strip=True).split())
    election=target_review['cash_election']
    announcement=original_text(ROOT/target_review['filings']['0001193125-26-478697']['path'])
    for key,pattern in [('cash_share_number', r'Cash Share Number is equal to ([\d,]+) shares'),
                        ('eligible_common_shares_estimated', r'divided by ([\d,]+), being the estimated number'),
                        ('total_common_shares_assumed', r'assuming there are ([\d,]+) shares'),
                        ('cash_fraction_reported', r'Fraction is expected to be approximately ([\d.]+)'),
                        ('cash_consideration_usd_m', r'Cash Consideration will be approximately \$([\d.]+) million')]:
        match=re.search(pattern,announcement)
        check('target cash election primary excerpt.'+key,match is not None)
        if match: close('target cash election.'+key,election[key],match.group(1).replace(',',''))
    check('target election copied without alteration',facts['target_cash_election']==election)
    check('target conditional not completed','Parent Cash Election is irrevocable' in announcement and
          'closing of the transaction is subject to the adoption' in announcement and election['capital_already_paid'] is False)
    gate=target_review['execution_gate']
    check('TEM unpriced-transaction execution gate',gate['block_new_calls'] is True and facts['transaction_execution_gate']==gate)
    financing=next(r for r in facts['weekly_transaction_disclosures'] if r['ticker']=='TEM')
    funding_path=ROOT/reviewed['filings'][financing['accession']]['evidence'][0]['path']
    funding=original_text(funding_path)
    for key,pattern in [('term_loan_commitment_usd_m',r'\(i\) \$([\d.]+) million in senior secured term loan'),
                        ('revolver_commitment_usd_m',r'\(ii\) \$([\d.]+) million in revolving commitments'),
                        ('minimum_revolver_interest_principal_usd_m',r'\(y\) \$([\d.]+) million')]:
        match=re.search(pattern,funding)
        check('TEM facility primary excerpt.'+key,match is not None)
        if match: close('TEM facility.'+key,financing[key],match.group(1))
    check('TEM no invented facility drawing',financing['funded_amount_confirmed'] is False and 'within one business day after such funding' in funding)
    limits=facts['capital_measurement_limits']
    check('capital measurement limitations retained',limits==reviewed['capital_measurement_limits'])
    tsm_limit=next(r for r in limits if r['ticker']=='TSM')
    tsm_source=original_text(ROOT/reviewed['filings'][tsm_limit['accession']]['evidence'][0]['path'])
    check('TSM documented reclamation not false unchanged shares','reclamation of shares from 2024 restricted stock awards' in tsm_source and tsm_limit['exact_current_share_count_disclosed'] is False)
    failed = [c for c in checks if not c['passed']]
    with (out/'verification_checks.csv').open('w') as stream:
        writer = csv.DictWriter(stream,fieldnames=['check','passed','detail'])
        writer.writeheader();writer.writerows(checks)
    result = dict(status='passed' if not failed else 'failed', asof=asof, total=len(checks), failed=failed,
                  method='独立逐年现金流/税损复算；资本索偿分段线性解；原假设不变、全部来源及历史文件哈希核查')
    (out/'V_status_six_weekly.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return not failed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asof',required=True)
    args = parser.parse_args()
    raise SystemExit(0 if verify(args.asof) else 1)
