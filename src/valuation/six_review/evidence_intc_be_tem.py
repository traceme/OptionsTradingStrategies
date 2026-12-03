#!/usr/bin/env python3
"""Local-only evidence review; no price target, trading, network, or source mutation.
Run with Python 3.12 -I -W ignore. All USD amounts in millions unless noted.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from bs4 import BeautifulSoup
from lxml import etree

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'research/valuation/six_review_2026-11-14'
FILINGS = 'data/cc14/valuation/raw/sec/filings/'
REFRESH = 'data/cc14/refresh/2026-11-13/raw/sec/filings/'
YF = 'data/cc14/valuation/raw/yf/20261113T233518Z/'
PATHS = {
    'INTC_xbrl': FILINGS + 'INTC_0000050863-26-000191_intc-20260926_htm.xml',
    'BE_xbrl': FILINGS + 'BE_0001628280-26-066931_be-20260930_htm.xml',
    'TEM_xbrl': FILINGS + 'TEM_0001193125-26-442624_tem-20260930_htm.xml',
    'TEM_fy2025': FILINGS + 'TEM_0001193125-26-066961_tem-20251231_htm.xml',
    'INTC_release': 'data/valuation/six_review_2026-11-14/intc_release/q326earningsrelease.htm',
    'BE_release': REFRESH + 'BE_000162828026066890_ex991_q326financialresults.htm',
    'BE_supplement': REFRESH + 'BE_000162828026066890_ex992_q32026supplemental.htm',
    'TEM_release': REFRESH + 'TEM_000119312526442619_tem-ex99_1.htm',
    'TEM_s4a': REFRESH + 'TEM_000119312526426683_d864810ds4a.htm',
    'snapshot': 'data/cc14/valuation/snapshot.csv',
    # Explicitly authorized read-only copy of an official release, not Codex analysis.
    'PSNL_release': '../OptionsTradingStrategies-codex/work/raw/2026-11-07-six-stock-valuation/Personalis-Q3-release.txt',
}
NS = {'x': 'http://www.xbrl.org/2003/instance', 'd': 'http://xbrl.org/2006/xbrldi'}
SOURCES: dict = {}
EVIDENCE: dict = {}


def source(key):
    p = ROOT / PATHS[key]
    raw = p.read_bytes()
    SOURCES[key] = {'path': PATHS[key], 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
    return raw.decode('utf-8')


@lru_cache(None)
def soup(key):
    return BeautifulSoup(source(key), 'html.parser')


def norm(s):
    return ' '.join(s.split())


@lru_cache(None)
def xml(key):
    root = etree.fromstring(source(key).encode(), parser=etree.XMLParser(resolve_entities=False, no_network=True))
    contexts = {c.get('id'): c for c in root.findall('x:context', NS)}
    return root, contexts


def record(key, value, unit, source_key, selector, excerpt, kind='disclosed_fact'):
    EVIDENCE[key] = {'value': value, 'unit': unit, 'kind': kind, 'source': source_key,
                     'selector': selector, 'excerpt': norm(excerpt)[:1300]}
    return value


def xf(key, src, tag, start=None, end=None, scale=1e6):
    root, contexts = xml(src)
    found = []
    for e in root:
        if etree.QName(e).localname != tag or not e.get('unitRef'):
            continue
        c = contexts[e.get('contextRef')]
        if c.findall('.//d:explicitMember', NS) or c.findall('.//d:typedMember', NS):
            continue
        dates = [z.text for z in c.findall('x:period/*', NS)]
        if dates != ([start, end] if start else [end]):
            continue
        found.append(e)
    assert found, (key, tag, start, end)
    # MD&A/footnote duplicates may be rounded; use the most precise tagged occurrence.
    def precision(e):
        return 999 if e.get('decimals') == 'INF' else int(e.get('decimals', '-99'))
    best_precision = max(map(precision, found))
    found = [e for e in found if precision(e) == best_precision]
    assert len({float(e.text) for e in found}) == 1, (key, 'conflicting equally precise facts')
    e = found[0]
    return record(key, float(e.text) / scale, 'USD_m' if scale == 1e6 else 'native', src,
                  {'tag': tag, 'context': e.get('contextRef'), 'period': [start, end], 'scale': scale},
                  etree.tostring(e, encoding='unicode').split('>')[0][-300:] + '>' + e.text)


@lru_cache(None)
def note(src, tag):
    root, _ = xml(src)
    found = [norm(BeautifulSoup(e.text or '', 'html.parser').get_text(' ', strip=True))
             for e in root if etree.QName(e).localname == tag]
    assert found, (src, tag)
    return found[0]


def quote(key, src, needle, tag=None, length=700):
    text = note(src, tag) if tag else norm(soup(src).get_text(' ', strip=True))
    pos = text.lower().find(needle.lower())
    assert pos >= 0, (key, needle)
    snippet = text[max(0, pos - 80):pos + length]
    record(key, None, None, src, {'note': tag, 'contains': needle}, snippet)
    return snippet


def numeric_tokens(text):
    text = text.replace('—', ' 0 ').replace('−', '-')
    values = []
    for m in re.finditer(r'\(\s*(\d[\d,]*(?:\.\d+)?)\s*\)|(-?\d[\d,]*(?:\.\d+)?)', text):
        values.append(-float(m[1].replace(',', '')) if m[1] else float(m[2].replace(',', '')))
    return values


def row(key, src, table, label, index=0, scale=1, count=None):
    tab = soup(src).find_all('table')[table]
    found = []
    for tr in tab.find_all('tr'):
        text = norm(tr.get_text(' ', strip=True))
        if text.startswith(label):
            rest = text[len(label):]
            if re.match(r'\s*[A-Za-z,]', rest):
                continue
            vals = numeric_tokens(rest)
            if count is None or len(vals) == count:
                found.append((text, vals))
    found = list({text: (text, vals) for text, vals in found}.values())
    assert len(found) == 1, (key, label, found)
    text, vals = found[0]
    unit = 'USD_per_share' if 'eps' in key else ('USD_m' if scale in (1, 1000) else 'native')
    return record(key, vals[index] / scale, unit, src,
                  {'table_zero_based': table, 'row': label, 'column_zero_based': index, 'divisor': scale}, text)


def derive(key, value, formula, inputs, unit='USD_m', caveat=None):
    EVIDENCE[key] = {'value': value, 'unit': unit, 'kind': 'derived', 'formula': formula,
                     'inputs': inputs, 'caveat': caveat}
    return value


def v(key):
    return EVIDENCE[key]['value']


def load_forecasts(ticker):
    out = {}
    for suffix in ['earnings_estimate', 'revenue_estimate', 'eps_trend']:
        key = ticker + '_' + suffix
        PATHS[key] = YF + key + '.csv'
        text = source(key)
        rows = {r['period']: r for r in csv.DictReader(text.splitlines())}
        out[suffix] = rows
        for period in ['0y', '+1y']:
            r = rows[period]
            EVIDENCE[key + '_' + period] = {'kind': 'third_party_consensus', 'source': key,
                'selector': {'period': period}, 'excerpt': ','.join(r.values()), 'row': r}
    PATHS[ticker + '_info'] = YF + ticker + '_info.json'
    info = json.loads(source(ticker + '_info'))
    out['price_reference_only'] = info['currentPrice']
    out['scope'] = '0y=FY2026; +1y=FY2027, not next twelve months. Fiscal roll validated against reported FY2025 revenue.'
    out['eps_basis_status'] = ('Vendor CSV contains no analyst-by-analyst GAAP/adjusted definition. Treat as likely adjusted '
                               'consensus, not verified GAAP or owner earnings; no official FY2027 EPS guidance located.')
    return out


def main():
    consensus = {t: load_forecasts(t) for t in ['INTC', 'BE', 'TEM']}
    snapshots = {r['ticker']: r for r in csv.DictReader(source('snapshot').splitlines()) if r['ticker'] in consensus}
    periods = {'INTC': ('2026-09-26', '2026-06-28', '2025-12-28'),
               'BE': ('2026-09-30', '2026-07-01', '2026-01-01'),
               'TEM': ('2026-09-30', '2026-07-01', '2026-01-01')}
    for t, (end, qstart, ystart) in periods.items():
        for name, tag in [('revenue', 'RevenueFromContractWithCustomerExcludingAssessedTax'),
                          ('op_income', 'OperatingIncomeLoss')]:
            # BE electricity leases are outside ASC606 revenue; use release total below.
            if t == 'BE' and name == 'revenue':
                continue
            xf(t + '_q3_' + name, t + '_xbrl', tag, qstart, end)
        for name, tag in [('cash', 'CashAndCashEquivalentsAtCarryingValue')]:
            xf(t + '_' + name, t + '_xbrl', tag, end=end)
        for name, tag in [('ocf', 'NetCashProvidedByUsedInOperatingActivities'),
                          ('capex', 'PaymentsToAcquirePropertyPlantAndEquipment')]:
            xf(t + '_9m_' + name, t + '_xbrl', tag, ystart, end)
    for t, cover_date in [('INTC','2026-10-23'),('BE','2026-10-19'),('TEM','2026-10-29')]:
        root, contexts = xml(t+'_xbrl')
        shares=[]
        for e in root:
            if etree.QName(e).localname!='EntityCommonStockSharesOutstanding':
                continue
            c=contexts[e.get('contextRef')]
            dates=[z.text for z in c.findall('x:period/*',NS)]
            if dates==[cover_date]:
                shares.append({'shares':float(e.text),'context':e.get('contextRef'),
                               'dimensions':[z.text for z in c.findall('.//d:explicitMember',NS)]})
        assert shares,(t,'cover shares')
        record(t+'_cover_shares',sum(z['shares'] for z in shares),'shares',t+'_xbrl',
               {'tag':'EntityCommonStockSharesOutstanding','date':cover_date},json.dumps(shares))
    # Intel: consolidate once, retain recurring stock compensation, strip investment/escrow noise.
    for key, tag in [('INTC_short_investments', 'AvailableForSaleSecuritiesDebtSecuritiesCurrent'),
                     ('INTC_current_debt', 'DebtCurrent'), ('INTC_long_debt', 'LongTermDebtNoncurrent'),
                     ('INTC_nci', 'MinorityInterest'), ('INTC_equity_investments', 'EquitySecuritiesWithoutReadilyDeterminableFairValueAmount')]:
        if key == 'INTC_equity_investments':
            continue
        xf(key, 'INTC_xbrl', tag, end='2026-09-26')
    for key, table, label in [
        ('INTC_q3_sbc',11,'Share-based compensation'),
        ('INTC_q3_nongaap_op',11,'Non-GAAP operating income (loss)'),
        ('INTC_q3_nongaap_net',11,'Non-GAAP net income (loss) attributable to Intel'),
        ('INTC_q3_gaap_eps',12,'GAAP earnings (loss) per share attributable to Intel—diluted'),
        ('INTC_q3_nongaap_eps',12,'Non-GAAP earnings (loss) per share attributable to Intel—diluted'),
        ('INTC_q3_ocf',12,'GAAP net cash provided by (used for) operating activities'),
        ('INTC_q3_gross_capex',12,'Additions to property, plant, and equipment (gross capital expenditures)'),
        ('INTC_q3_partner_contribution_net',12,'Partner contributions, net'),
        ('INTC_q3_adjusted_fcf',12,'Adjusted free cash flow')]:
        if key == 'INTC_q3_sbc':
            # This table repeats SBC for several bridges. Use original segment reconciliation instead.
            text = note('INTC_xbrl', 'SegmentReportingDisclosureTextBlock')
            match = re.search(r'Share-based compensation ([\d,]+) ([\d,]+) ([\d,]+) ([\d,]+)', text)
            assert match
            record(key,float(match[1].replace(',','')),'USD_m','INTC_xbrl',{'note':'SegmentReportingDisclosureTextBlock'},match[0])
        else:
            row(key, 'INTC_release', table, label)
    for key, needle, tag in [
        ('INTC_segments', 'Net revenue, cost of sales', 'SegmentReportingDisclosureTextBlock'),
        ('INTC_segment_cost_scope', 'We do not allocate', 'SegmentReportingDisclosureTextBlock'),
        ('INTC_external_foundry', 'totaled $411 million', 'SegmentReportingDisclosureTextBlock'),
        ('INTC_nci_economics', 'On April 8, 2026', 'MinorityInterestDisclosureTextBlock'),
        ('INTC_escrow', 'The fair value of the Escrowed Shares derivative liability', 'EarningsPerShareTextBlock'),
        ('INTC_foundry_sale_warrant', 'We also issued warrants', 'EarningsPerShareTextBlock'),
        ('INTC_eps_numerator', 'adjusting net income attributable to Intel', 'EarningsPerShareTextBlock'),
        ('INTC_tax', 'In all periods presented', 'IncomeTaxDisclosureTextBlock'),
        ('INTC_altera', 'Altera In the third quarter', 'InvestmentsInDebtAndMarketableEquitySecuritiesAndCertainTradingAssetsDisclosureTextBlock'),
        ('INTC_classiq', 'Agreement to Acquire Classiq', 'MergersAcquisitionsAndDispositionsDisclosuresTextBlock')]:
        quote(key,'INTC_xbrl',needle,tag,1050)
    quote('INTC_q4_guidance','INTC_release',"Intel's guidance for the fourth quarter",length=700)
    quote('INTC_fy_end','INTC_xbrl','--12-26',tag='CurrentFiscalYearEndDate',length=60)
    derive('INTC_cash_minus_debt',v('INTC_cash')+v('INTC_short_investments')-v('INTC_current_debt')-v('INTC_long_debt'),
           'cash + short investments - current debt - long debt',['INTC_cash','INTC_short_investments','INTC_current_debt','INTC_long_debt'],
           caveat='Before minority claims, leases, escrow-share treatment, working liquidity and committed acquisitions.')
    # Reconciliation inputs are parsed from the original segment schedule (not the snapshot).
    seg = note('INTC_xbrl','ScheduleOfSegmentReportingInformationBySegmentTextBlock')
    m = re.search(r'Operating income \(loss\) \$ (.*?) Three Months Ended',seg)
    assert m
    ints=numeric_tokens(m[1]);assert len(ints)==8
    record('INTC_q3_segment_op_vector',ints,'USD_m','INTC_xbrl',{'note':'ScheduleOfSegmentReportingInformationBySegmentTextBlock'},m[0])
    derive('INTC_q3_segment_op_reconciled',ints[0]+ints[1]+sum(ints[3:7]),'CCPG + DCAI + Foundry + AllOther + Corporate + Eliminations',['INTC_q3_segment_op_vector'])
    assert abs(v('INTC_q3_segment_op_reconciled')-v('INTC_q3_op_income'))<0.001
    derive('INTC_q3_owner_op_before_acq_amort',v('INTC_q3_nongaap_op')-v('INTC_q3_sbc'),
           'nonGAAP operating income - recurring SBC',['INTC_q3_nongaap_op','INTC_q3_sbc'],
           caveat='Still adds back acquisition amortization/restructuring; not automatically distributable cash.')
    # Bloom: all amounts on earnings-release tables are thousands.
    bloom_rows = [
        ('q3_revenue',0,'Revenue'),('q3_sbc',10,'Stock-based compensation expense'),
        ('q3_nongaap_op',10,'Non-GAAP operating income'),('q3_da',12,'Depreciation & amortization'),
        ('q3_pretax',6,'Profit (loss) before income taxes'),('q3_tax',6,'Income tax provision'),
        ('q3_net_parent',6,'Net income (loss) attributable to common stockholders'),
        ('q3_ocf',7,'Net cash (used in) provided by operating activities'),
        ('q3_capex_signed',7,'Purchase of property, plant and equipment'),
        ('q3_contract_asset_cash_change',7,'Contract assets'),
        ('q3_customer_deposit_cash_change',7,'Deferred revenue and customer deposits'),
        ('financing_obligation_current',4,'Financing obligations'),
        ('financing_obligation_long',5,'Financing obligations')]
    # Long financing obligations are in the bottom continuation of table 4.
    for key, ti, label in bloom_rows:
        if key=='financing_obligation_current':
            # Two matching rows in table 4: current first, noncurrent second.
            vals=[]
            for tr in soup('BE_release').find_all('table')[4].find_all('tr'):
                text=norm(tr.get_text(' ',strip=True))
                if text.startswith('Financing obligations'):
                    vals.append((text,numeric_tokens(text[len('Financing obligations'):])[0]/1000))
            assert len(vals)==2
            for part,(text,amount) in zip(['current','long'],vals):
                record('BE_financing_obligation_'+part,amount,'USD_m','BE_release',{'table':4,'row':'Financing obligations','part':part},text)
        elif key!='financing_obligation_long':
            row('BE_'+key,'BE_release',ti,label,scale=1000)
    xf('BE_debt_carrying','BE_xbrl','LongTermDebt',end='2026-09-30')
    xf('BE_debt_principal','BE_xbrl','DebtInstrumentCarryingAmount',end='2026-09-30')
    xf('BE_nci','BE_xbrl','MinorityInterest',end='2026-09-30')
    xf('BE_operating_leases','BE_xbrl','OperatingLeaseLiability',end='2026-09-30')
    xf('BE_finance_leases','BE_xbrl','FinanceLeaseLiability',end='2026-09-30')
    for key, needle, tag in [
        ('BE_guidance','Revenue: $4.4B',None),
        ('BE_debt_terms','Initial conversion rate','DebtDisclosureTextBlock'),
        ('BE_tax','effective tax rates of 0.3%','IncomeTaxDisclosureTextBlock'),
        ('BE_contract_balances','Contract Balances','RevenueFromContractWithCustomerTextBlock'),
        ('BE_customer_warrant','aggregate fair value of the shares issued','RevenueFromContractWithCustomerTextBlock'),
        ('BE_jv','maximum exposure to loss','EquityMethodInvestmentsDisclosureTextBlock'),
        ('BE_sbc_note','The following table summarizes','ScheduleOfCompensationCostForShareBasedPaymentArrangementsAllocationOfShareBasedCompensationCostsByPlanTableTextBlock')]:
        quote(key,'BE_release' if tag is None else 'BE_xbrl',needle,tag,950)
    derive('BE_q3_fcf',v('BE_q3_ocf')+v('BE_q3_capex_signed'),'OCF - cash PP&E purchases',['BE_q3_ocf','BE_q3_capex_signed'])
    derive('BE_9m_fcf',v('BE_9m_ocf')-v('BE_9m_capex'),'9m OCF - 9m cash PP&E purchases',['BE_9m_ocf','BE_9m_capex'])
    derive('BE_q3_tax_rate',v('BE_q3_tax')/v('BE_q3_pretax'),'tax / pretax',['BE_q3_tax','BE_q3_pretax'],unit='fraction')
    derive('BE_q3_sbc_ratio',v('BE_q3_sbc')/v('BE_q3_revenue'),'SBC / revenue',['BE_q3_sbc','BE_q3_revenue'],unit='fraction')
    derive('BE_debt_like_less_cash',v('BE_debt_principal')+v('BE_financing_obligation_current')+v('BE_financing_obligation_long')+v('BE_finance_leases')-v('BE_cash'),
           'debt principal + financing obligations + finance leases - cash',['BE_debt_principal','BE_financing_obligation_current','BE_financing_obligation_long','BE_finance_leases','BE_cash'],
           caveat='Before NCI and operating leases; operating-lease treatment must match operating-profit definition.')
    # Tempus: economic cost of awards and acquired intangible assets is visible in original reconciliation.
    temp_rows = [
        ('q3_diagnostics_revenue',7,'Diagnostics revenue'),('q3_data_revenue',8,'Data and applications revenue'),
        ('q3_diagnostics_gp',7,'Gross profit, diagnostics'),('q3_data_gp',8,'Gross profit, data and applications'),
        ('q3_sbc',11,'Stock-based compensation expense'),('q3_sbc_payroll',11,'Employer payroll tax related to stock-based compensation'),
        ('q3_acq_amort',11,'Amortization of intangibles due to acquisition'),
        ('q3_nongaap_op',11,'Non-GAAP income (loss) from operations'),
        ('q3_adjusted_ebitda',13,'Adjusted EBITDA'),('q3_net_loss',1,'Net loss $'),
        ('q3_equity_fv_adjustment',12,'Fair value changes (1)'),
        ('q3_da_depreciation',13,'Depreciation'),('q3_da_amort',13,'Amortization '),
        ('marketable_current',2,'Marketable equity securities '),
        ('marketable_long',2,'Marketable equity securities, less current portion')]
    for key,ti,label in temp_rows:
        # Avoid overlapping row prefixes for current vs noncurrent securities and net loss per share.
        if key=='marketable_current':
            row('TEM_'+key,'TEM_release',2,'Marketable equity securities',scale=1000)
        else:
            row('TEM_'+key,'TEM_release',ti,label,scale=1000)
    xf('TEM_notes_carrying','TEM_xbrl','ConvertibleSeniorNotesNet',end='2026-09-30')
    xf('TEM_google_note','TEM_xbrl','ConvertibleDebtNoncurrent',end='2026-09-30')
    xf('TEM_9m_software_cash','TEM_xbrl','PaymentsToAcquireSoftware','2026-01-01','2026-09-30')
    xf('TEM_fy25_software_cash','TEM_fy2025','PaymentsToAcquireSoftware','2025-01-01','2025-12-31')
    xf('TEM_9m25_software_cash','TEM_xbrl','PaymentsToAcquireSoftware','2025-01-01','2025-09-30')
    # The XBRL DA facts are tagged negative although the cash-flow presentation is a positive addback.
    # Preserve raw sign and use explicitly documented presentation normalization, never generic abs().
    for key,src,start,end in [('TEM_9m_da_raw','TEM_xbrl','2026-01-01','2026-09-30'),
                              ('TEM_9m25_da_raw','TEM_xbrl','2025-01-01','2025-09-30'),
                              ('TEM_fy25_da_raw','TEM_fy2025','2025-01-01','2025-12-31')]:
        xf(key,src,'DepreciationOfTangibleAssetsAndAmortizationOfIntangibleAssets',start,end)
    row('TEM_9m_da_presentation','TEM_release',4,'Depreciation and amortization',scale=1000)
    assert v('TEM_9m_da_raw') == -v('TEM_9m_da_presentation')
    derive('TEM_ttm_da',-v('TEM_fy25_da_raw')+v('TEM_9m25_da_raw')-v('TEM_9m_da_raw'),
           'positive cash-flow presentation: FY25 DA - 9m25 DA + 9m26 DA',['TEM_fy25_da_raw','TEM_9m25_da_raw','TEM_9m_da_raw','TEM_9m_da_presentation'])
    derive('TEM_q3_owner_op_before_acq_amort',v('TEM_q3_nongaap_op')-v('TEM_q3_sbc')-v('TEM_q3_sbc_payroll'),
           'nonGAAP op - SBC - SBC payroll taxes',['TEM_q3_nongaap_op','TEM_q3_sbc','TEM_q3_sbc_payroll'])
    derive('TEM_q3_ebitda_retaining_sbc',v('TEM_q3_adjusted_ebitda')-v('TEM_q3_sbc')-v('TEM_q3_sbc_payroll'),
           'adjusted EBITDA - SBC - SBC payroll taxes',['TEM_q3_adjusted_ebitda','TEM_q3_sbc','TEM_q3_sbc_payroll'])
    derive('TEM_9m_fcf_including_software',v('TEM_9m_ocf')-v('TEM_9m_capex')-v('TEM_9m_software_cash'),
           'OCF - physical capex - capitalized software cash',['TEM_9m_ocf','TEM_9m_capex','TEM_9m_software_cash'])
    derive('TEM_debt_carrying_total',v('TEM_notes_carrying')+v('TEM_google_note'),'senior notes + Google note',['TEM_notes_carrying','TEM_google_note'])
    derive('TEM_debt_less_cash',v('TEM_debt_carrying_total')-v('TEM_cash'),'carrying debt - unrestricted cash',['TEM_debt_carrying_total','TEM_cash'])
    derive('TEM_marketable_equity',v('TEM_marketable_current')+v('TEM_marketable_long'),'current + noncurrent equity securities',['TEM_marketable_current','TEM_marketable_long'])
    for key,needle,tag in [
        ('TEM_guidance','Tempus is increasing its full year',None),
        ('TEM_awards','The following outstanding shares','ScheduleOfAntidilutiveSecuritiesExcludedFromComputationOfEarningsPerShareTextBlock'),
        ('TEM_google_note_terms','Convertible Promissory Note','DebtDisclosureTextBlock'),
        ('TEM_2032_terms','14.4388 shares','DebtDisclosureTextBlock'),
        ('TEM_capped_calls','Capped Call Transactions In connection','DebtDisclosureTextBlock'),
        ('TEM_securities','Personalis common stock is recorded','FairValueDisclosuresTextBlock'),
        ('TEM_tax','full valuation allowance','IncomeTaxDisclosureTextBlock'),
        ('TEM_bms','BMS will pay the Company','SubsequentEventsTextBlock'),
        ('TEM_pathos','aggregate fees of up to $ 55.0 million','SubsequentEventsTextBlock')]:
        quote(key,'TEM_release' if tag is None else 'TEM_xbrl',needle,tag,1100)
    # Original S-4A carries two DIFFERENT forecast authors, not two dates of the same projection.
    psnl = {}
    for name,ti,first,last,labels in [
        ('personalis_management',254,2026,2039,['Revenue (2)','EBIT (3)','(Plus): D&A','(Plus): SBC','NOPAT (5)','Unlevered Free Cash Flow (6)']),
        ('tempus_management_for_personalis',262,2026,2040,['Revenue','Adj. EBITDA (1)','Unlevered Free Cash Flow (2)'])]:
        years=list(range(first,last+1)); values={}
        for label in labels:
            for tr in soup('TEM_s4a').find_all('table')[ti].find_all('tr'):
                text=norm(tr.get_text(' ',strip=True))
                if text.startswith(label):
                    vals=numeric_tokens(text[len(label):]); assert len(vals)==len(years),(name,label,vals)
                    values[label]=dict(zip(map(str,years),vals))
                    record('PSNL_'+name+'_'+label,vals,'USD_m','TEM_s4a',{'table_zero_based':ti,'row':label},text,kind='management_projection_not_fact')
        psnl[name]={'years':years,'rows':values}
    quote('PSNL_tempus_fcf_definition','TEM_s4a','21.0% effective tax rate applied to Adjusted EBIT',length=550)
    quote('PSNL_forecast_revision','TEM_s4a','The final Projections reflect updates',length=1200)
    quote('TEM_merger_terms','TEM_s4a','Exchange Ratio,” which will be:',length=1200)
    quote('TEM_merger_vwap','TEM_s4a','“Tempus Stock Price” means the volume-weighted average',length=850)
    quote('TEM_merger_max_shares','TEM_s4a','maximum amount of shares of Tempus Class',length=950)
    quote('TEM_merger_illustrative_base','TEM_s4a','using 93,836,923 shares',length=650)
    txt=source('PSNL_release')
    for key,label in [('PSNL_cash','Cash and cash equivalents'),('PSNL_short_investments','Short-term investments')]:
        # Read exact balance-sheet row rather than rounded narrative cash total.
        match=re.search(r'^'+re.escape(label)+r'\s*\$?([\d,]+)',txt,re.M); assert match,(key,label)
        record(key,float(match[1].replace(',',''))/1000,'USD_m','PSNL_release',{'line_start':label},match[0])
    derive('PSNL_cash_and_short_investments',v('PSNL_cash')+v('PSNL_short_investments'),'cash + short investments',['PSNL_cash','PSNL_short_investments'])
    for name,d in psnl.items():
        fcf=next(z for label,z in d['rows'].items() if label.startswith('Unlevered'))
        negatives=[(int(y),x) for y,x in fcf.items() if int(y)>=2027 and x<0]
        d['undiscounted_negative_fcf_2027_forward']=sum(x for _,x in negatives)
        d['first_positive_fcf_year']=next(int(y) for y,x in fcf.items() if int(y)>=2027 and x>0)
    merger = {
        'status': 'Pending; shareholder meeting 2026-11-30, not yet closed at review cutoff.',
        'exchange_ratio_formula': '0.3356 if closing contractual VWAP <= 48.42; otherwise 16.25 / VWAP.',
        'exchange_ratio_max': 0.3356, 'exchange_ratio_min': None,
        'ratio_min_caveat': 'No fixed positive minimum ratio above floor; do not invent a two-sided collar.',
        'cash_election_max_fraction': 0.5,
        'cash_election_deadline': 'Prior to third business day before closing; subject to tax-treatment limitation.',
        'anticipated_max_new_TEM_shares_including_awards': 38874419,
        'registration_cap_verified': False,
        'illustrative_common_shares_excluding_cancelled_shares': 93836923,
        'illustrative_common_only_max_new_TEM_shares': 31491671,
        'target_cash_and_short_investments_2026_09_30_m': v('PSNL_cash_and_short_investments'),
        'source_evidence': ['TEM_merger_terms','TEM_merger_vwap','TEM_merger_max_shares','TEM_merger_illustrative_base','PSNL_cash_and_short_investments'],
        'ownership_warning': 'Cancel TEM-owned Personalis shares; do not add their listed stake value after consolidating all Personalis cash flows/assets. Awards are additional to common-share illustration.',
        'spot_price_used': False,
    }
    checks = {
        'BE_snapshot_debt_overstatement_m':float(snapshots['BE']['debt'])/1e6-v('BE_debt_carrying'),
        'TEM_snapshot_ttm_DA_m':float(snapshots['TEM']['ttm_da'])/1e6,
        'TEM_recomputed_ttm_DA_m':v('TEM_ttm_da'),
        'TEM_snapshot_ttm_EBITDA_m':float(snapshots['TEM']['ttm_ebitda'])/1e6,
        'TEM_recomputed_ttm_EBITDA_m':float(snapshots['TEM']['ttm_op_income'])/1e6+v('TEM_ttm_da'),
        'TEM_snapshot_latest_diluted_period':snapshots['TEM']['shares_diluted_latest_end'],
        'INTC_snapshot_fy2026_end':snapshots['INTC']['fy0_end'],
        'INTC_official_fy2026_end':'2026-12-26',
        'warnings':['TEM quarterly loss diluted share count excludes economically dilutive awards; never interpret zero dilution as zero award cost.',
                    'TEM TTM D&A correction is accounting only, not an improvement to cash economics.',
                    'INTC cash funding includes public equity proceeds; do not add issuance cash a second time.',
                    'BE debt carrying total excludes financing obligations; a larger problem than the small duplicate debt error.',
                    'Interpolated FY0/FY1 NTM is not a reported 12-month analyst forecast.']}
    # Research assumptions: no prices, target prices or historical valuation medians enter these grids.
    scenario = {
      'INTC': {
        'methods':['Segment-level FCFF with intersegment elimination and partner claims once',
                   'Mid-cycle consolidated EBIT multiple after recurring SBC, with owner equity bridge'],
        'evidence_boundary':'2027 revenue consensus 62.3–78.815bn; Q3 product margin ~34.5%, Foundry loss 1.853bn; Q4 weaker.',
        'bear_base_bull':{
          'fy2027_revenue_m':[62300,69132.47061,78815],
          'fy2027_ebit_margin_after_sbc':[0.08,0.14,0.20],
          'fy2030_ebit_margin_after_sbc':[0.10,0.18,0.24],
          'fy2028_to_2030_revenue_growth_per_year':[0.01,0.05,0.09],
          'normal_cash_tax_rate':[0.25,0.21,0.18],
          'fy2027_gross_capex_to_revenue':[0.25,0.22,0.20],
          'fy2027_da_to_revenue':[0.19,0.18,0.17],
          'working_capital_to_incremental_revenue':[0.18,0.12,0.08],
          'discount_rate':[0.12,0.105,0.095],
          'terminal_growth':[0.02,0.025,0.03],
          'fy2030_exit_ev_ebit':[12,16,20]},
        'guardrails':['Do not subtract Foundry losses separately from consolidated EBIT/FCFF.',
                      'SOTP products exclude SBC/acquisition charges: allocate centrally once.',
                      'Altera stake is already part of equity investments; Mobileye consolidated earnings must be removed if separately valued.',
                      'SCIP contribution is financing, not costless sustainable free cash flow; book NCI is not fair value.',
                      'Escrow liability vs additional shares are alternative treatments; no double subtraction; foundry separation may trigger 241m government warrants.']},
      'BE': {
        'methods':['Multi-stage FCFF with explicit capacity capex, working capital, customer consideration amortization and financing obligations',
                   'Mid-term normalized EBIT multiple retaining SBC and normalized taxes; cross-check output against revenue capacity'],
        'evidence_boundary':'FY2026 guide 4.4–4.6bn; FY2027 consensus 5.318–8.862bn; Q3 GAAP EBIT margin 18.24%, adjusted 23.12%; low tax not perpetual.',
        'bear_base_bull':{
          'fy2027_revenue_m':[5318,7085.94123,8861.64606],
          'fy2027_ebit_margin_after_sbc':[0.14,0.19,0.23],
          'fy2030_ebit_margin_after_sbc':[0.15,0.22,0.27],
          'fy2028_to_2030_revenue_growth_per_year':[0.08,0.20,0.32],
          'normal_cash_tax_rate':[0.25,0.23,0.21],
          'fy2027_gross_capex_to_revenue':[0.12,0.09,0.07],
          'fy2027_da_to_revenue':[0.02,0.02,0.02],
          'working_capital_to_incremental_revenue':[0.30,0.20,0.12],
          'discount_rate':[0.13,0.115,0.10],
          'terminal_growth':[0.02,0.025,0.03],
          'fy2030_exit_ev_ebit':[14,20,26]},
        'guardrails':['Keep SBC expense; existing unvested awards/converts need separate diluted ownership bridge, not repeated forecast SBC dilution.',
                      '0% coupon is not zero economic cost; either debt claim or if-converted shares plus removed debt, not both.',
                      'Capacity MW, factory throughput, realized ASP and binding offtake not verified in present primary attachments; bull remains conditional.',
                      'Customer deposits can finance working capital temporarily but are obligations, not distributable cash.',
                      'Oracle customer-consideration asset is prepaid share-based selling cost, not nonoperating surplus asset.']},
      'TEM': {
        'methods':['Diagnostics/data bottom-up FCFF plus separately modeled Personalis acquisition and its negative cash flows',
                   'FY2030+ consolidated EBIT multiple after SBC with explicit delay-to-profitability and dilution bridge'],
        'evidence_boundary':'FY2026 guide 1.600–1.605bn, adj EBITDA65m; FY2027 consensus ~1.988bn, EPS still negative; Q3 SBC-retaining EBITDA negative.',
        'bear_base_bull':{
          'fy2027_diagnostics_growth_vs_q3_annualized':[0.12,0.20,0.28],
          'fy2027_data_growth_vs_q3_annualized':[0.18,0.30,0.42],
          'fy2027_diagnostics_gross_margin':[0.60,0.63,0.65],
          'fy2027_data_gross_margin':[0.68,0.72,0.75],
          'fy2027_ebit_margin_after_sbc':[-0.14,-0.06,0.02],
          'fy2030_ebit_margin_after_sbc':[-0.02,0.10,0.18],
          'fy2028_to_2030_standalone_revenue_growth_per_year':[0.12,0.20,0.28],
          'normal_cash_tax_rate_when_profitable':[0.25,0.23,0.21],
          'physical_and_software_capex_to_revenue':[0.07,0.05,0.04],
          'working_capital_to_incremental_revenue':[0.20,0.15,0.10],
          'discount_rate':[0.15,0.13,0.115],
          'terminal_growth':[0.02,0.025,0.03],
          'fy2030_exit_ev_ebit':[None,22,28]},
        'guardrails':['Data revenue is not all recurring SaaS: bookings span years, delivery criteria, related parties and termination rights.',
                      'Do not count Personalis listed shares as saleable surplus after acquiring and consolidating Personalis.',
                      'Management Personalis FCFF is already SBC-burdened; do not subtract SBC twice.',
                      'A pre-acquisition standalone consensus cannot be combined with pro forma share count without pro forma cash flows.',
                      'Loss-period GAAP diluted shares omit 7.868m awards and 15.550m note shares, plus contingent Google note.',
                      'Merger VWAP must be modeled independently of intrinsic-value inputs. Spot is only an explicitly labeled execution sensitivity.']}}
    for t,d in scenario.items():
        a=d['bear_base_bull']
        if t=='TEM':
            rev=[4*v('TEM_q3_diagnostics_revenue')*(1+g)+4*v('TEM_q3_data_revenue')*(1+h)
                 for g,h in zip(a['fy2027_diagnostics_growth_vs_q3_annualized'],a['fy2027_data_growth_vs_q3_annualized'])]
            a['fy2027_standalone_revenue_m_derived']=rev
        else:
            rev=a['fy2027_revenue_m']
        d['derived_fy2027_ebit_m']=[r*m for r,m in zip(rev,a['fy2027_ebit_margin_after_sbc'])]
        d['classification']='Research sensitivity assumptions, not company guidance or final fair value; no price input.'
    result={'asof':'2026-11-13','review_date':'2026-11-14','units':'USD million except EPS, shares, rates or explicitly stated',
            'scope':'Independent local primary-evidence review; no final valuation or investment recommendation.',
            'sources':SOURCES,'evidence':EVIDENCE,'consensus':consensus,'snapshot_checks':checks,
            'personalis_management_forecasts':psnl,'personalis_merger':merger,'research_scenarios':scenario,
            'remaining_gaps':['YF lacks GAAP/non-GAAP definitions and post-Personalis analyst consolidation scope.',
                              'BE latest quantified MW capacity/ASP/capacity investment schedule absent in reviewed official attachments.',
                              'TEM 38,874,419 is disclosed anticipated maximum issuance including estimated awards, not a verified legal registration cap; original fee exhibit not present.',
                              'Personalis closing-date VWAP, final share/award count, cash election, target closing net cash and elimination entries remain unknown.',
                              'SCIP partner claim fair value, Intel escrow-share cover-count reconciliation and required operating liquidity need separate equity bridge.']}
    assert v('BE_debt_carrying')==2476.449
    assert abs(v('TEM_ttm_da')-105.3)<1e-7
    assert abs(v('TEM_debt_carrying_total')-1350.844)<1e-7
    assert abs(v('TEM_9m_fcf_including_software')+107.503)<1e-7
    assert psnl['tempus_management_for_personalis']['first_positive_fcf_year']==2034
    OUT.mkdir(parents=True,exist_ok=True)
    target=OUT/'evidence_intc_be_tem.json'
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'status':'passed','output':str(target),'sources':len(SOURCES),'evidence_items':len(EVIDENCE),
                      'checks':checks,'cash_flow_checks':{k:v(k) for k in ['INTC_q3_owner_op_before_acq_amort','BE_q3_fcf','BE_9m_fcf','BE_debt_like_less_cash','TEM_q3_owner_op_before_acq_amort','TEM_q3_ebitda_retaining_sbc','TEM_9m_fcf_including_software','PSNL_cash_and_short_investments']}},ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
