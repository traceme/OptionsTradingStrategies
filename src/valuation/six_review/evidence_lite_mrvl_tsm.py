#!/usr/bin/env python3
"""Local-only primary-source review; no price targets or trading conclusions.
Run with Python 3.12 -I -W ignore. Writes only the two named review outputs.
"""
from pathlib import Path
import csv
import hashlib
import json
import math
import re
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'research/valuation/six_review_2026-11-14'
FIL = 'data/cc14/refresh/2026-11-13/raw/sec/filings/'
VAL = 'data/cc14/valuation/raw/sec/filings/'
YF = 'data/cc14/valuation/raw/yf/20261113T233518Z/'
PATHS = {
    'lite_q': VAL + 'LITE_0001628280-26-069615_lite-20260926.htm',
    'lite_earnings': FIL + 'LITE_000162828026068655_lite_ex991xq1fy27.htm',
    'mrvl_q': 'data/cc14/raw/web/sec/MRVL_10-Q_2026-08-28_mrvl-20260801.htm',
    'mrvl_earnings': 'data/cc14/raw/events/sec/filings/MRVL_2026-08-27_000183563226000022_q227_8kx812026ex-991.htm',
    'mrvl_facts': 'data/cc14/valuation/raw/sec/snap/2026-11-13/MRVL_companyfacts.json',
    'mrvl_revolver': FIL + 'MRVL_000119312526430424_d147430d8k.htm',
    'deal_release': FIL + 'LITE_000119312526442758_d163169dex991.htm',
    'deal_slides': FIL + 'LITE_000119312526442758_d163169dex992.htm',
    'deal_8k': FIL + 'LITE_000119312526442758_d163169d8k.htm',
    'deal_contract': 'data/valuation/six_review_2026-11-14/lite_merger_agreement/d163169dex21.htm',
    'tsm_q': VAL + 'TSM_0001046179-26-000801_a2026q3consolidatedreport-.htm',
    'tsm_earnings': VAL + 'TSM_0001046179-26-000726_a3q26e_withguidancexfinal.htm',
    'tw_quote': YF + 'TW_2330_history.csv',
    'fx_quote': YF + 'FX_TWDX_history.csv',
}
SOURCES, TEXT, FACTS = {}, {}, {}
NUM = r'([\d,]+(?:\.\d+)?)'


def load(key):
    path = ROOT / PATHS[key]
    raw = path.read_bytes()
    SOURCES[key] = {'path': str(path.relative_to(ROOT)), 'sha256': hashlib.sha256(raw).hexdigest(),
                    'bytes': len(raw), 'kind': 'secondary_market_data' if key in ('tw_quote', 'fx_quote') else 'primary_SEC_filing'}
    text = raw.decode('utf-8', errors='strict')
    if path.suffix in ('.htm', '.html'):
        soup = BeautifulSoup(text, 'html.parser')
        for tag in soup.find_all(['ix:header', 'script', 'style']):
            tag.decompose()
        text = soup.get_text(' ', strip=True)
    TEXT[key] = re.sub(r'\s+', ' ', text)
    return text


def evidence(source, pattern, occurrence=0, context=90):
    matches = list(re.finditer(pattern, TEXT[source], re.I))
    if len(matches) <= occurrence:
        raise AssertionError(f'{source}: missing pattern {pattern!r}')
    m = matches[occurrence]
    excerpt = TEXT[source][max(0, m.start()-context):m.end()+context]
    abridged = len(excerpt) > 750
    if abridged:
        excerpt = excerpt[:280] + ' […] ' + excerpt[-450:]
    return m, {'source': source, 'path': SOURCES[source]['path'], 'sha256': SOURCES[source]['sha256'],
               'excerpt': excerpt, 'excerpt_abridged': abridged,
               'normalized_text_match_start': m.start(), 'normalized_text_match_end': m.end()}


def fact(key, source, pattern, unit, multiplier=1, group=1, occurrence=0):
    m, ev = evidence(source, pattern, occurrence)
    value = float(m.group(group).replace(',', '')) * multiplier
    FACTS[key] = {'value': value, 'unit': unit, 'classification': 'reported_fact', **ev}
    return value


def statement(key, source, pattern, interpretation):
    _, ev = evidence(source, pattern)
    FACTS[key] = {'classification': 'primary_disclosure_with_research_interpretation',
                  'interpretation': interpretation, **ev}


def f(key):
    return FACTS[key]['value']


def sec_fact(key, concept, start, end):
    raw = json.loads((ROOT / PATHS['mrvl_facts']).read_text())
    rows = raw['facts']['us-gaap'][concept]['units']['USD']
    row = next(x for x in reversed(rows) if x.get('start') == start and x['end'] == end and x['form'] == '10-K')
    FACTS[key] = {'value': row['val']/1e6, 'unit': 'USD million', 'classification': 'reported_SEC_XBRL_fact',
                  'source': 'mrvl_facts', 'path': SOURCES['mrvl_facts']['path'],
                  'sha256': SOURCES['mrvl_facts']['sha256'], 'concept': concept, 'excerpt': json.dumps(row)}


def run():
    for key in PATHS:
        load(key)
    # LITE Q1 FY2027 (quarter ending 2026-09-26); values in millions.
    for key, label in [('revenue', 'Net revenue'), ('gaap_ebit', 'Income from operations'),
                       ('net_income', 'Net income'), ('cash', 'Cash and cash equivalents'),
                       ('short_investments', 'Short-term investments'), ('current_debt', 'Current portion of long-term debt'),
                       ('long_debt', 'Long-term debt')]:
        fact('lite_' + key, 'lite_earnings', (r'(?<!of )' if key == 'long_debt' else '') + re.escape(label) + r' \$? ?' + NUM + r' \$? ?[\d,]', 'USD million')
    fact('lite_non_gaap_ebit', 'lite_earnings', r'Income from operations on non-GAAP basis \$ ' + NUM, 'USD million')
    fact('lite_non_gaap_net_income', 'lite_earnings', r'Non-GAAP net income for the first quarter of fiscal year 2027 was \$' + NUM, 'USD million')
    fact('lite_diluted_shares', 'lite_earnings', r'Diluted ' + NUM + r' 78\.3', 'million shares')
    fact('lite_sbc', 'lite_q', r'Total stock-based compensation \$ ' + NUM, 'USD million')
    fact('lite_accelerated_sbc', 'lite_q', r'acceleration of \$ ' + NUM + r' million of stock-based compensation', 'USD million')
    fact('lite_sbc_payroll_addback', 'lite_earnings', r'Income from operations on GAAP basis \$ 359\.8.*?Stock-based compensation and related payroll taxes \(1\) ' + NUM, 'USD million')
    fact('lite_debt_extinguishment_loss', 'lite_q', r'loss on debt extinguishment of \$ ' + NUM + r' million', 'USD million')
    fact('lite_conversion_excess', 'lite_q', r'loss consisted primarily of \$ ' + NUM + r' million of conversion value', 'USD million')
    fact('lite_cfo', 'lite_q', r'Net cash provided by operating activities ' + NUM, 'USD million')
    fact('lite_capex', 'lite_q', r'Payments for acquisition of property, plant and equipment \( ' + NUM + r' \)', 'USD million')
    fact('lite_da', 'lite_q', r'Depreciation expense ' + NUM, 'USD million')
    fact('lite_unpaid_capex', 'lite_q', r'Unpaid property, plant and equipment in accounts payable and accrued expenses ' + NUM, 'USD million')
    fact('lite_withholding_cash', 'lite_q', r'Payment of withholding taxes related to net share settlement of restricted stock units \( ' + NUM, 'USD million')
    fact('lite_conversion_cash', 'lite_q', r'Payment for conversions of convertible notes \( ' + NUM, 'USD million')
    fact('lite_note_principal', 'lite_q', r'Principal \$ 4\.2 \$ 21\.1 \$ 27\.2 \$ 1,265\.0 \$ ' + NUM, 'USD million')
    fact('lite_note_book', 'lite_q', r'Net carrying amount of the liability component \$ 4\.2 \$ 21\.1 \$ 27\.1 \$ 1,256\.4 \$ ' + NUM, 'USD million')
    statement('lite_all_note_terms', 'lite_q', r'aggregate principal amounts of the 2032 Notes.{0,1200}2026 Notes', '四系列本金/票息/到期/转换价格见原文；实际稀释随转换时点、股票价值、支付方式和make-whole条款变化。')
    fact('lite_2032_conversion_price', 'lite_q', r'initial conversion price of approximately \$ ' + NUM, 'USD per share')
    fact('lite_2032_cap_price', 'lite_q', r'cap price of the 2032 Capped Call Options was initially \$ ?' + NUM, 'USD per share')
    statement('lite_conversion_cash_policy', 'lite_q', r'paying cash equal to the principal amount.{0,260}', '本金必须现金偿付；超额可以现金或股，不能把全部本金转换股数与净债扣除重复计入。')
    statement('lite_make_whole', 'lite_q', r'make-whole fundamental change.{0,420}increase the conversion rate.{0,130}', '特定根本变更可提高债券转换率；不是普通股并购交换率自动调整。精确额外股数须到期/交割时依债券契约和通知计算。')
    statement('lite_next_quarter_guidance', 'lite_earnings', r'Net revenue in the range of \$1\.575 billion to \$1\.625 billion.{0,200}', 'Q2 FY2027独立经营指引，不是合并公司收入；非GAAP利润率45–46%、EPS5.90–6.20不是经济股东利润。')
    statement('lite_guidance_reconciliation', 'lite_earnings', r'We have not provided reconciliations.{0,480}', '未来非GAAP EPS没有完整可验证GAAP调节表，不能把分析师EPS视为一手GAAP盈利。')
    statement('lite_customer_commitments', 'lite_earnings', r'purchase commitments exceeding \$5 billion.{0,170}', '承诺不是本季度已实现收入；没有本地完整交付排程，不按5bn一次性计收入。')
    # MRVL Q2 FY2027, six months ending 2026-08-01.
    for key, label in [('revenue', 'Net revenue'), ('gaap_ebit', 'Operating income'), ('net_income', 'Net income')]:
        fact('mrvl_' + key, 'mrvl_q', re.escape(label) + r' \$? ?' + NUM + r' \$? ?[\d,]', 'USD million')
    for key, pattern in {
        'cash': r'Cash and cash equivalents \$ ' + NUM,
        'debt': r'Long-term debt ' + NUM,
        'debt_face': r'Total borrowings \$ ' + NUM,
        'diluted_shares': r'Diluted ' + NUM + r' 870\.4',
        'sbc': r'Stock-based compensation 326\.2 153\.6 ' + NUM,
        'cfo_6m': r'Net cash provided by operating activities ' + NUM,
        'capex_6m': r'Purchases of property and equipment \( ' + NUM,
        'tech_purchase_6m': r'Purchases of technology licenses \( ' + NUM,
        'tech_principal_6m': r'Payments on technology license obligations \( ' + NUM,
        'revenue_6m': r'Net revenue \$ 2,739\.3 \$ 2,006\.1 \$ ' + NUM,
        'contingent_cash_max': r'maximum potential settlement is approximately \$ ' + NUM,
        'contingent_shares_max': r'undiscounted cash consideration and approximately ' + NUM + r' million shares',
        'contingent_liability': r'Balance at August 1, 2026 \$ ' + NUM + r' \$ 749\.5',
    }.items():
        fact('mrvl_' + key, 'mrvl_q', pattern, 'million shares' if 'shares' in key else 'USD million')
    fact('mrvl_non_gaap_ebit', 'mrvl_earnings', r'Non-GAAP operating income \$ ' + NUM, 'USD million')
    fact('mrvl_q2_sbc', 'mrvl_earnings', r'GAAP operating income \$ 459\.7.*?Stock-based compensation ' + NUM, 'USD million')
    fact('mrvl_non_gaap_net_income', 'mrvl_earnings', r'Non-GAAP net income for the second quarter of fiscal 2027 was \$' + NUM, 'USD million')
    fact('mrvl_data_center', 'mrvl_q', r'Data center \$ ' + NUM, 'USD million')
    sec_fact('mrvl_fy2026_gain_sale', 'GainLossOnSaleOfBusiness', '2025-02-02', '2026-01-31')
    sec_fact('mrvl_fy2026_net_income', 'NetIncomeLoss', '2025-02-02', '2026-01-31')
    statement('mrvl_completed_acquisitions', 'mrvl_q', r'On February 2, 2026, the Company completed the acquisition.{0,180}', 'Celestial和XConn已于2026年2月完成，当前报表和股数已纳入；与尚未交割LITE区别处理。')
    statement('mrvl_contingent_remeasurement', 'mrvl_q', r'Change in fair value of contingent consideration liability 433\.7.{0,170}', '排除重估费用可帮助正常化经营，但不能删除实际或有现金/股份资本索偿；现金结算远期不是无成本取消该索偿。')
    statement('mrvl_revolver_undrawn', 'mrvl_revolver', r'As of the effective date.{0,110}no Revolving Loans were outstanding', '2026-10-22是循环信贷安排（额度3bn），并非LITE收购公告；未提款额度不是债务余额或可加到权益价值的现金。')
    statement('mrvl_next_guidance', 'mrvl_earnings', r'Net revenue is expected to be \$3\.150 billion.{0,720}', 'Q3指引非GAAP EPS1.10、稀释921m；11-02收入确认中点不变，区间收窄到±2%。')
    # Merger facts and agreement capitalization, not stale vendor share counts.
    fact('deal_ratio', 'deal_release', r'fixed exchange ratio of ' + NUM + r' shares', 'MRVL shares per LITE common share')
    statement('deal_timing', 'deal_release', r'expected to close in the first half of calendar year 2028.{0,150}', '不是已完成合并；需要双方股东与监管批准，时间为管理层预期。')
    statement('deal_ownership', 'deal_release', r'approximately 67%.{0,160}approximately 33%', '67/33是公告时完全稀释近似数，不是仅普通流通股的静态比率或永久权利。')
    statement('deal_synergies', 'deal_release', r'more than \$1 billion in annual run-rate cost synergies.{0,140}', '管理层前瞻目标而非已实现利润；主要为销售成本，单列实现率/时滞/整合现金支出。')
    statement('deal_capital_conversion', 'deal_contract', r'each holder of Company Convertible -70- Notes.{0,330}', '§6.16保留债券契约下的转换权，转换标的承接为合并对价。')
    statement('deal_capped_settlement', 'deal_contract', r'facilitate the settlement of the Company Capped Call Confirmations.{0,470}', '封顶看涨保护可在交割时结算；不能假定对所有股价永久完全抵消可转债。')
    statement('deal_ratio_adjustment', 'deal_contract', r'the Exchange Ratio and any other similarly dependent items.{0,200}same economic effect', '§3.3针对拆并股等资本重组保持等经济效果，普通的债券转换不是提高每股4.5比例的理由。')
    for key, pattern, mult in [
        ('lite_common', r'\(A\) ' + NUM + r' shares of Company Common Stock were issued', 1),
        ('lite_preferred', r'\(C\) ' + NUM + r' shares of Company Series A Preferred Stock', 1),
        ('lite_options', r'\(D\) ' + NUM + r' shares of Company Common Stock', 1),
        ('lite_rsus', r'\(E\) ' + NUM + r' shares of Company Common Stock', 1),
        ('lite_psus_target', r'\(F\) ' + NUM + r' shares of Company Common Stock', 1),
        ('lite_convertible_reserved', r'\(H\) ' + NUM + r' shares of Company Common Stock', 1),
        ('mrvl_common', r'\(A\) ' + NUM + r' shares of Parent Common Stock were issued', 1),
        ('mrvl_preferred', r'\(C\) ' + NUM + r' shares of Parent Series A Preferred Stock', 1),
        ('mrvl_preferred_ratio', r'each outstanding share of Parent Series A Preferred Stock is convertible into ' + NUM, 1),
        ('mrvl_options', r'\(D\) ' + NUM + r' shares of Parent Common Stock', 1),
        ('mrvl_rsus', r'\(E\) ' + NUM + r' shares of Parent Common Stock', 1),
        ('mrvl_psus_target', r'\(F\) ' + NUM + r' shares of Parent Common Stock', 1),
        ('mrvl_large_warrant', r'\(G\) \(i\) ' + NUM + r' shares of Parent Common Stock', 1),
        ('mrvl_large_warrant_strike', r'Parent Warrants at an exercise price of \$' + NUM + r' per share', 1),
    ]:
        fact(key, 'deal_contract', pattern, 'shares' if key not in ('mrvl_preferred_ratio','mrvl_large_warrant_strike') else 'ratio_or_USD_per_share', mult)
    # TSM primary financial statements are NT$ THOUSANDS, earnings release NT$ MILLIONS.
    for key, pattern in {
        'revenue_q': r'NET REVENUE \(Notes 20, 31 and 37\) \$ ' + NUM,
        'revenue_9m': r'NET REVENUE \(Notes 20, 31 and 37\) \$ 1,494,243,284 100 \$ 989,918,318 100 \$ ' + NUM,
        'ebit_q': r'INCOME FROM OPERATIONS \(Note 37\) ' + NUM,
        'ebit_9m': r'INCOME FROM OPERATIONS \(Note 37\) 876,445,164 59 500,684,818 51 ' + NUM,
        'cash': r'Cash and cash equivalents \(Note 6\) \$ ' + NUM,
        'liquid_fvoci_current': r'Financial assets at fair value through other comprehensive income \(Note 8\) ' + NUM,
        'liquid_amortized_current': r'Financial assets at amortized cost \(Note 9\) ' + NUM,
        'bonds_noncurrent': r'Bonds payable \(Notes 17 and 29\) ' + NUM,
        'bank_noncurrent': r'Long-term bank loans \(Note 18\) ' + NUM,
        'debt_current': r'Long-term liabilities - current portion \(Notes 17, 18 and 29\) ' + NUM,
        'leases_noncurrent': r'Lease liabilities \(Note 15\) ' + NUM,
        'cfo_9m': r'Net cash generated by operating activities ' + NUM,
        'capex_9m': r'Property, plant and equipment \(' + NUM + r'\)',
        'intangible_capex_9m': r'Intangible assets \(' + NUM + r'\)',
        'da_9m': r'Depreciation expense ' + NUM,
        'grants_9m': r'Proceeds from government grants - property, plant and equipment ' + NUM,
        'vis_gain': r'gain on disposal of NT\$' + NUM + r' thousand',
    }.items():
        fact('tsm_' + key, 'tsm_q', pattern, 'TWD million', multiplier=.001)
    fact('tsm_bonds_current', 'tsm_q', r'Less: Current portion \(' + NUM + r'\)', 'TWD million', multiplier=.001)
    fact('tsm_bank_current', 'tsm_q', r'Less: Current portion \(' + NUM + r'\)', 'TWD million', multiplier=.001, occurrence=1)
    fact('tsm_ads_outstanding_thousands', 'tsm_q', r'outstanding ADSs were ' + NUM + r' thousand units', 'thousand ADS')
    fact('tsm_ads_common_equivalent_thousands', 'tsm_q', r'outstanding ADSs were 1,062,645 thousand units, representing ' + NUM + r' thousand common shares', 'thousand common shares')
    fact('tsm_diluted_shares', 'tsm_earnings', r'Based on ' + NUM + r' million weighted average outstanding shares', 'million common shares')
    fact('tsm_eps_twd', 'tsm_earnings', r'diluted earnings per share of NT\$' + NUM, 'TWD per common share')
    fact('tsm_eps_adr_usd', 'tsm_earnings', r'US\$' + NUM + r' per ADR unit', 'USD per ADR')
    statement('tsm_guidance', 'tsm_earnings', r'Revenue is expected to be between US\$52\.3 billion and US\$54\.3 billion.{0,300}', 'Q4 CY2026指引基于31.8 TWD/USD；不能把财务报表台币收入与美元每ADS盈利直接相除。')
    statement('tsm_vis_gain_note', 'tsm_q', r'In May 2026, the Company disposed.{0,660}', 'VIS失去重大影响，剩余持股公允价值重估也进入处置收益；不是持续代工利润或全额现金流。')
    # Vendor inputs retained only as labeled secondary anchors, never silently primary.
    estimates = {}
    for ticker in ('LITE','MRVL','TSM'):
        estimates[ticker] = {}
        for kind in ('revenue_estimate','earnings_estimate','info'):
            name = f'{ticker}_{kind}'
            PATHS[name] = YF + name + ('.json' if kind == 'info' else '.csv')
            load(name)
            SOURCES[name]['kind'] = 'secondary_Yahoo_estimate_or_quote'
            if kind == 'info':
                info = json.loads((ROOT / PATHS[name]).read_text())
                estimates[ticker][kind] = {k:info.get(k) for k in ('currentPrice','sharesOutstanding','impliedSharesOutstanding','totalDebt','totalCash','trailingEps','forwardEps','financialCurrency','currency')}
            else:
                estimates[ticker][kind] = list(csv.DictReader((ROOT / PATHS[name]).open()))
    quotes = {}
    for key in ('tw_quote','fx_quote'):
        rows = list(csv.DictReader((ROOT / PATHS[key]).open()))
        row = next(x for x in reversed(rows) if x['Date'] == '2026-11-13')
        quotes[key] = float(row['Close'])
    fx = quotes['fx_quote']; ratio = f('deal_ratio')
    lite_net_cash = f('lite_cash')+f('lite_short_investments')-f('lite_current_debt')-f('lite_long_debt')
    lite_recurring_sbc_payroll = f('lite_sbc_payroll_addback')-f('lite_accelerated_sbc')
    mrvl_fd_proxy = f('mrvl_diluted_shares'); lite_fd_proxy = f('lite_diluted_shares')
    combined_proxy = mrvl_fd_proxy+ratio*lite_fd_proxy
    tsm_debt = f('tsm_bonds_noncurrent')+f('tsm_bank_noncurrent')+f('tsm_debt_current')
    tsm_liquid = f('tsm_cash')+f('tsm_liquid_fvoci_current')+f('tsm_liquid_amortized_current')
    derived = {
        'LITE': {
            'net_cash_excluding_leases_usdm': lite_net_cash,
            'net_cash_note_principal_adjusted_excluding_leases_usdm': lite_net_cash-(f('lite_note_principal')-f('lite_note_book')),
            'debt_book_excluding_leases_usdm': f('lite_current_debt')+f('lite_long_debt'),
            'quarter_gaap_ebit_margin': f('lite_gaap_ebit')/f('lite_revenue'),
            'quarter_non_gaap_ebit_margin': f('lite_non_gaap_ebit')/f('lite_revenue'),
            'quarter_recurring_sbc_after_disclosed_acceleration_usdm': f('lite_sbc')-f('lite_accelerated_sbc'),
            'quarter_recurring_sbc_including_payroll_proxy_usdm': lite_recurring_sbc_payroll,
            'quarter_normalized_ebit_after_recurring_sbc_proxy_usdm': f('lite_non_gaap_ebit')-lite_recurring_sbc_payroll,
            'quarter_normalized_ebit_margin_proxy': (f('lite_non_gaap_ebit')-lite_recurring_sbc_payroll)/f('lite_revenue'),
            'quarter_cfo_less_cash_capex_usdm': f('lite_cfo')-f('lite_capex'),
            'quarter_cfo_less_cash_capex_less_all_sbc_usdm': f('lite_cfo')-f('lite_capex')-f('lite_sbc'),
            'quarter_capex_to_sales': f('lite_capex')/f('lite_revenue'),
            'common_plus_pref_shares_m': (f('lite_common')+f('lite_preferred'))/1e6,
            'reserved_awards_and_convertibles_gross_share_count_m_NOT_fd': sum(f(k) for k in ('lite_common','lite_preferred','lite_options','lite_rsus','lite_psus_target','lite_convertible_reserved'))/1e6,
        },
        'MRVL': {
            'quarter_revenue_growth_yoy': f('mrvl_revenue')/2006.1-1,
            'data_center_share_of_revenue': f('mrvl_data_center')/f('mrvl_revenue'),
            'quarter_gaap_ebit_margin': f('mrvl_gaap_ebit')/f('mrvl_revenue'),
            'quarter_non_gaap_ebit_margin': f('mrvl_non_gaap_ebit')/f('mrvl_revenue'),
            'quarter_ebit_after_sbc_proxy_usdm': f('mrvl_non_gaap_ebit')-f('mrvl_q2_sbc'),
            'quarter_ebit_after_sbc_margin_proxy': (f('mrvl_non_gaap_ebit')-f('mrvl_q2_sbc'))/f('mrvl_revenue'),
            'six_month_cfo_less_capex_usdm': f('mrvl_cfo_6m')-f('mrvl_capex_6m'),
            'six_month_owner_cash_proxy_usdm': f('mrvl_cfo_6m')-f('mrvl_capex_6m')-f('mrvl_tech_purchase_6m')-f('mrvl_tech_principal_6m')-f('mrvl_sbc'),
            'net_debt_excluding_leases_contingent_and_licenses_usdm': f('mrvl_debt')-f('mrvl_cash'),
            'net_debt_face_excluding_leases_contingent_and_licenses_usdm': f('mrvl_debt_face')-f('mrvl_cash'),
            'common_plus_asconverted_pref_shares_m': (f('mrvl_common')+f('mrvl_preferred')*f('mrvl_preferred_ratio'))/1e6,
            'large_warrant_max_gross_dilution_vs_common': f('mrvl_large_warrant')/f('mrvl_common'),
            'annual_disposal_gain_over_gaap_net_income_NOT_aftertax_fraction': f('mrvl_fy2026_gain_sale')/f('mrvl_fy2026_net_income'),
        },
        'TSM': {
            'adr_ratio_verified': f('tsm_ads_common_equivalent_thousands')/f('tsm_ads_outstanding_thousands'),
            'local_close_twd': quotes['tw_quote'], 'fx_spot_twd_per_usd': fx,
            'local_adr_equivalent_usd': quotes['tw_quote']*5/fx,
            'adr_premium_diagnostic_not_value_input': estimates['TSM']['info']['currentPrice']/(quotes['tw_quote']*5/fx)-1,
            'quarter_ebit_margin': f('tsm_ebit_q')/f('tsm_revenue_q'),
            'nine_month_cfo_less_ppe_intangibles_twdm': f('tsm_cfo_9m')-f('tsm_capex_9m')-f('tsm_intangible_capex_9m'),
            'nine_month_cash_ppe_capex_to_sales': f('tsm_capex_9m')/f('tsm_revenue_9m'),
            'nine_month_depreciation_to_sales': f('tsm_da_9m')/f('tsm_revenue_9m'),
            'debt_current_plus_noncurrent_excl_leases_twdm': tsm_debt,
            'cash_current_financial_assets_less_debt_twdm_NOT_all_excess_cash': tsm_liquid-tsm_debt,
            'cash_current_financial_assets_less_debt_usdm_NOT_all_excess_cash': (tsm_liquid-tsm_debt)/fx,
            'vendor_debt_missing_current_component_usdm': f('tsm_debt_current')/fx,
            'vis_gain_normalization_tax_sensitivity_0_to_20pct_twdm': [f('tsm_vis_gain')*.8, f('tsm_vis_gain')],
        },
        'transaction': {
            'common_and_preferred_only_combined_shares_m_NOT_fd': (f('mrvl_common')+f('mrvl_preferred')*f('mrvl_preferred_ratio')+ratio*(f('lite_common')+f('lite_preferred')))/1e6,
            'quarter_average_diluted_share_proxy_m_NOT_closing_cap_table': combined_proxy,
            'lite_ownership_using_quarter_average_proxy': ratio*lite_fd_proxy/combined_proxy,
            'combined_annualized_revenue_slide_usdb': 12.6+5.1,
            'combined_annualized_adjusted_ebit_using_slide_margins_usdb': 12.6*.37+5.1*.42,
            'combined_annualized_adjusted_margin_using_slide': (12.6*.37+5.1*.42)/(12.6+5.1),
            'warning': 'Slides combine MRVL Q3 guidance annualized with LITE Q1 actual annualized, not FY2028 forecast. Share proxies mix fiscal quarter dates and are audit checks only.'
        }
    }
    scenarios = build_scenarios()
    constraints = {
        'all_parameters_are_research_assumptions': True,
        'no_fair_value_or_valuation_classification_produced': True,
        'perimeter': 'LITE FY2028 = year ending June 2028 standalone counterfactual; MRVL FY2028 = year ending Jan 2028; TSM CY2027. Do not sum unmatched fiscal periods. Successful deal requires calendarized cash flows before/after actual close.',
        'probability': 'Do not infer success probability from market spread; use p=0,0.5,1 sensitivity labels, not estimated probabilities.',
        'linkage': 'At the same successful-close date V_LITE = 4.5 * V_combined_MRVL (common shares). Before close use separately discounted success/failure cash-flow branches; no perpetual independence without explicitly labeling failed-deal counterfactual.',
        'shares': 'Combined diluted shares = MRVL old common + preferred equivalents + already-granted equity/contingent/warrant dilution + 4.5*(LITE common + preferred equivalents + already-granted equity/convertible premium dilution). Do not add those again to a diluted share starting point.',
        'convertible': 'For principal-cash settlement subtract debt principal in EV-to-equity bridge and add only above-principal stock-settled conversion value, net of capped-call benefit if substantiated. Alternative full-conversion equity model removes converted debt. No double subtraction.',
        'warrants': 'For intrinsic-value sensitivity, gross n shares must add n*K exercise proceeds; treasury-stock proxy n*max(1-K/V,0) is an approximation requiring vesting checks. V is scenario intrinsic value, not current trading price. 58.970907m warrants are conditional and not all automatically diluted.',
        'mrvl_contingent': 'Either deduct fair-value liability or scenario cash+shares (up to 233m cash and 22.4m shares), never both. If using fair value, separate associated cash-settled forward asset. S-4/formal close cap table still required.',
        'sbc': 'Normalize genuinely accelerated recognition separately; retain recurring compensation economic cost. Existing granted dilution and future compensation policy differ. Avoid expensing future SBC and adding same hypothetical issuance again without equivalent repurchase/financing treatment.',
        'tsm_cash': 'Cash plus eligible investments must deduct current debt, operating liquidity reserve, and appropriate noncontrolling claims. Do not add cash on top of PE that already capitalizes interest income without adjustment.',
        'terminal': 'Explicit operating forecasts must fade to mature growth; terminal reinvestment = g/ROIC, FCFF = NOPAT*(1-g/ROIC). Do not assume growth with zero reinvestment. The coordinator owns the unified 10-year rolling-NTM model and EV/EBIT cross-check; these are evidence-based parameter ranges only.',
    }
    gaps = [
        'LITE各系列债券make-whole表、交割时转换通知及封顶看涨结算价未完整核准，故不输出精确交割稀释数。完整合并协议已核准，足以确认4.5比率与承接关系。',
        'MRVL 58.970907m、206.58美元认股权的全部分期归属条件未在本次资料闭环；协议证明其存在，不把全部直接视为当期稀释。',
        'MRVL汽车以太网处置收益1.8304bn由SEC companyfacts的10-K条目核准；本地未找到该年度10-K原文税务附注，不对处置税后收益给伪精确单点。',
        'TSM Q3完整合并报表已核准。全年资本开支口头指引未从现有文字附件核准；不以董事会单次批准额度冒充全年实际资本支出。',
        'Yahoo forward EPS可能为调整后EPS；TWD收入/美元ADS EPS混币已由一手收入EPS验证。所有分析师预测只作二手边界，不视为公司承诺。',
        '正式S-4、未公开交易披露附表与交割净债/期权奖励表尚不足，条件模型必须保留未决项。',
    ]
    result = {'as_of':'2026-11-13','review_date':'2026-11-14','sources':SOURCES,'facts':FACTS,
              'derived':derived,'secondary_estimates':estimates,'scenarios':scenarios,
              'model_constraints':constraints,'unresolved_evidence':gaps}
    checks(result)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'evidence_lite_mrvl_tsm.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    (OUT/'NOTES_LITE_MRVL_TSM.md').write_text(notes(result))
    print(json.dumps({'status':'passed','fact_count':len(FACTS),'source_count':len(SOURCES),
                      'outputs':['research/valuation/six_review_2026-11-14/evidence_lite_mrvl_tsm.json',
                                 'research/valuation/six_review_2026-11-14/NOTES_LITE_MRVL_TSM.md'],
                      'derived':derived}, ensure_ascii=False, indent=2))


def build_scenarios():
    # These are proposed sensitivities, not fitted to spot prices or company forecasts.
    assumptions = {
        'LITE': {'horizon':'FY2028 standalone counterfactual; June 2028 fiscal year end', 'revenue_unit':'USD billion',
                 'revenue':[8.5,10.5,11.8], 'normalized_ebit_margin':[.32,.40,.44], 'tax':[.20,.18,.165],
                 'cash_capex_to_sales':[.16,.13,.10], 'depreciation_to_sales':[.035,.03,.025],
                 'incremental_nwc_to_incremental_sales':[.18,.15,.12], 'discount_rate':[.13,.115,.10],
                 'terminal_growth':[.02,.03,.035], 'terminal_roic':[.15,.20,.25], 'normalized_pe':[20,26,32],
                 'rationale':'收入锚：二手FY2028区间8.628–11.788bn，中点10.525bn；一手Q2 FY2027收入1.575–1.625bn、非GAAP利润率45–46%。先扣经常SBC/工资税，熊情景再压利润率；当前现金capex18.2%不支持无再投资高增长。倍数/贴现率均研究敏感性，非一手事实。',
                 'methods':['正常化盈利资本化（保留经常股权激励，剔除历史债转股会计损失；用价值相关的稀释股数与可转债索偿桥）','制造业FCFF DCF（营运资金、扩产现金支出、已承诺未付capex、经常股权激励均保留）；交易成功分支用合并公司联动而非独立永续']},
        'MRVL': {'horizon':'FY2028 standalone LITE-excluded; January 2028 fiscal year end', 'revenue_unit':'USD billion',
                 'revenue':[18.0,19.8,22.0], 'normalized_ebit_margin':[.27,.32,.36], 'tax':[.16,.14,.12],
                 'cash_capex_including_technology_to_sales':[.075,.065,.055], 'depreciation_to_sales':[.04,.035,.03],
                 'incremental_nwc_to_incremental_sales':[.20,.15,.10], 'discount_rate':[.125,.11,.095],
                 'terminal_growth':[.02,.03,.035], 'terminal_roic':[.18,.24,.30], 'normalized_pe':[22,28,34],
                 'rationale':'二手FY2028收入18.05–22.047bn，均值19.778bn；一手Q3收入指引3.15bn、非GAAP毛利率57.5–58.5%。Q2扣SBC后的调整经营利润率24.7%，27/32/36%要求不同程度经营杠杆与SBC摊薄，不能直接沿用高非GAAP净利率。未含LITE、已含Celestial/XConn。',
                 'methods':['经常盈利/股东现金收益资本化：剔除汽车以太网处置及或有对价重估，保留股权激励、技术许可证和真正收购索偿','分业务收入驱动FCFF DCF：数据中心/通信其他分别增长，成本按实际产品组合；无分部利润披露时不得编造分部毛利，再以合并总利润和现金流约束']},
        'TSM': {'horizon':'CY2027, domestic common-share valuation, no ADR-premium add-on', 'revenue_unit':'TWD trillion',
                'revenue':[6.88,7.69,8.53], 'normalized_ebit_margin':[.50,.56,.59], 'tax':[.18,.17,.165],
                'cash_capex_to_sales':[.36,.32,.30], 'depreciation_to_sales':[.17,.15,.14],
                'incremental_nwc_to_incremental_sales':[.10,.08,.06], 'discount_rate':[.10,.09,.08],
                'terminal_growth':[.025,.03,.035], 'terminal_roic':[.18,.23,.28], 'normalized_pe':[18,23,28],
                'rationale':'二手CY2027收入6.879–8.534TWD trillion，均值7.691；一手Q3经营利润率58.7%、Q4指引56.5–58.5%，熊情景测试正常化至50%。9个月现金PPE资本开支33.1%收入，折旧14.8%，不可把折旧当全部维持capex。',
                'methods':['台股每普通股正常化EPS×研究倍数，再以每ADS五普通股及统一汇率翻译成美元；剔除VIS处置/重估收益，禁止把ADR溢价当内在价值','台币收入与现金再投资驱动FCFF DCF：资本开支/折旧/补助分开，经营利润率跨周期正常化，净债含流动部分；最后统一换算ADS美元']}
    }
    for item in assumptions.values():
        item['classification'] = 'research_sensitivity_not_price_calibrated'
        item['scenario_order'] = ['bear','base','bull']
        item['nopat_in_revenue_unit'] = [r*m*(1-t) for r,m,t in zip(item['revenue'],item['normalized_ebit_margin'],item['tax'])]
        item['terminal_reinvestment_fraction'] = [g/roic for g,roic in zip(item['terminal_growth'],item['terminal_roic'])]
        item['note'] = 'NOPAT是经营参数核算，不是目标价；PE适用净利润而非NOPAT，须另桥接利息、非经营资产与资本索偿。'
    return assumptions


def checks(result):
    assert f('deal_ratio') == 4.5
    assert math.isclose(result['derived']['TSM']['adr_ratio_verified'], 5)
    assert math.isclose(f('lite_revenue'),1262.6)
    assert math.isclose(f('lite_current_debt'),1360.3)
    assert math.isclose(f('lite_long_debt'),39.3)
    assert math.isclose(result['derived']['LITE']['net_cash_excluding_leases_usdm'],580.0)
    assert math.isclose(f('mrvl_revenue'),2739.3)
    assert math.isclose(f('tsm_revenue_q'),1494243.284)
    assert math.isclose(f('mrvl_sbc'),533.8)
    assert math.isclose(f('mrvl_large_warrant'),58970907)
    expected = {'lite_cash':1272.2, 'lite_short_investments':707.4, 'lite_sbc':132.5,
                'lite_accelerated_sbc':89.4, 'lite_cfo':267.7, 'lite_note_principal':1317.5,
                'lite_note_book':1308.8, 'lite_2032_conversion_price':187.77, 'lite_2032_cap_price':268.24,
                'mrvl_cash':3932.8, 'mrvl_debt':4962.9, 'mrvl_debt_face':4999.9,
                'mrvl_diluted_shares':921.2, 'mrvl_contingent_cash_max':233.0,
                'mrvl_contingent_shares_max':22.4, 'mrvl_q2_sbc':326.2,
                'tsm_cfo_9m':2402116.725, 'tsm_capex_9m':1289970.777,
                'tsm_debt_current':213198.411, 'tsm_vis_gain':63202.285}
    for key,value in expected.items():
        assert math.isclose(f(key),value), (key,f(key),value)
    assert math.isclose(f('tsm_bonds_current')+f('tsm_bank_current'),f('tsm_debt_current'))
    assert result['derived']['TSM']['debt_current_plus_noncurrent_excl_leases_twdm'] > estimates_debt(result)
    for item in result['scenarios'].values():
        assert all(w > g >= 0 for w,g in zip(item['discount_rate'],item['terminal_growth']))
        assert all(0 < n < 1 for n in item['terminal_reinvestment_fraction'])
    for item in FACTS.values():
        assert len(item['sha256']) == 64 and item['excerpt']
    assert all((ROOT / s['path']).exists() for s in SOURCES.values())


def estimates_debt(result):
    return result['secondary_estimates']['TSM']['info']['totalDebt']/1e6


def notes(result):
    d=result['derived']; l=d['LITE']; m=d['MRVL']; t=d['TSM']; x=d['transaction']
    lines = [
        '# LITE / MRVL / TSM 独立一手核查（2026-11-14）',
        '',
        '范围：截至2026-11-13可得本地资料；未参照其他研究结论，不输出最终合理价或高低估判定。所有原文短摘录、相对路径、SHA256、事实值及计算见同目录JSON；脚本只写这两份结果。',
        '', '## 一、先修正口径',
        '',
        '- LITE/MRVL协议签署日为11月1日、公告11月2日；10月22日MRVL文件是循环信贷安排，不是这宗合并。交割预期为2028上半年，未完成。普通股每1股LITE换4.5股MRVL；公告完全稀释占比约33%/67%。',
        '- 两只独立经营模型必须标注“未完成/失败交易的反事实基准”。交易成功分支须在同一交割日满足 LITE每股权益 = 4.5 × 合并后MRVL每股权益；不得把并购收入放入旧MRVL股数，或把两者当永远独立。',
        f'- 仅用已发行普通股+优先股等价的合计股数为{x["common_and_preferred_only_combined_shares_m_NOT_fd"]:.3f}百万；两家公司各自季度平均稀释股数相加的检查值为{x["quarter_average_diluted_share_proxy_m_NOT_closing_cap_table"]:.3f}百万、LITE占比{x["lite_ownership_using_quarter_average_proxy"]:.2%}。两者都不是交割股本表，不能代替正式S-4。',
        '- 推介材料17.7bn美元收入是MRVL指引季度年化12.6bn + LITE已报季度年化5.1bn，非同一财年的正式合并预测；1bn+成本协同是管理层目标，不是已实现利润。',
        '', '## 二、LITE：会计巨亏不等于经营崩溃，但也不是无成本',
        '',
        f'- FY2026债务消灭损失{f("lite_debt_extinguishment_loss"):.1f}m美元，其中转换价值超过本金{f("lite_conversion_excess"):.1f}m。核心是已发生债转股的会计处理，不能照搬成未来经营亏损；也不能因此删除股数稀释。',
        f'- 最新Q1 FY2027收入{f("lite_revenue"):.1f}m、GAAP净利{f("lite_net_income"):.1f}m、GAAP经营利润率{l["quarter_gaap_ebit_margin"]:.2%}；非GAAP经营利润率{l["quarter_non_gaap_ebit_margin"]:.2%}。最新季度与过去巨亏不可混为同一运行状态。',
        f'- SBC {f("lite_sbc"):.1f}m内含高管退休后咨询安排修改导致加速确认{f("lite_accelerated_sbc"):.1f}m，剔除后{l["quarter_recurring_sbc_after_disclosed_acceleration_usdm"]:.1f}m；加上相关工资税的经常代理值{l["quarter_recurring_sbc_including_payroll_proxy_usdm"]:.1f}m。把这一成本从非GAAP经营利润扣回，得到{l["quarter_normalized_ebit_after_recurring_sbc_proxy_usdm"]:.1f}m/{l["quarter_normalized_ebit_margin_proxy"]:.2%}，仅是透明正常化代理，非公司报告数。',
        f'- CFO {f("lite_cfo"):.1f}m减现金capex {f("lite_capex"):.1f}m仅余{l["quarter_cfo_less_cash_capex_usdm"]:.1f}m；capex/收入{l["quarter_capex_to_sales"]:.2%}，另有已入应付未付capex {f("lite_unpaid_capex"):.1f}m。现金流还受转债结算{f("lite_conversion_cash"):.1f}m及股权净额结算代扣税{f("lite_withholding_cash"):.1f}m影响，不把非GAAP净利当可分配现金。',
        f'- 现金+短投减账面债（不含租赁）净现金{l["net_cash_excluding_leases_usdm"]:.1f}m；但转债本金{f("lite_note_principal"):.1f}m须现金偿还。2032债转换价{f("lite_2032_conversion_price"):.2f}、封顶看涨保护上限{f("lite_2032_cap_price"):.2f}，不是永久无稀释。',
        '- 协议§6.16保留原债券契约转换权并使其承接合并对价；§3.3仅对拆并股等作等经济调整。可能的make-whole增加债券权利/股数，不自动改变普通股4.5换股率。本金现金偿付模型只能加超额股票转换稀释，不能再加全部本金对应股数。',
        f'- 10月29日普通股{f("lite_common")/1e6:.6f}m、NVIDIA优先股{f("lite_preferred")/1e6:.6f}m（1:1转换），另外有奖励及转债预留{f("lite_convertible_reserved")/1e6:.6f}m。Yahoo仅普通股不能代表经济全稀释资本。',
        '', '## 三、MRVL：增长真实，利润口径、认股权和或有收购对价不能遗漏',
        '',
        f'- Q2 FY2027收入{f("mrvl_revenue"):.1f}m、同比{m["quarter_revenue_growth_yoy"]:.2%}；数据中心占{m["data_center_share_of_revenue"]:.2%}。GAAP经营利润率{m["quarter_gaap_ebit_margin"]:.2%}、非GAAP{m["quarter_non_gaap_ebit_margin"]:.2%}，扣回SBC后代理值{m["quarter_ebit_after_sbc_margin_proxy"]:.2%}。',
        f'- FY2026 GAAP净利{f("mrvl_fy2026_net_income"):.1f}m包含汽车以太网处置税前收益{f("mrvl_fy2026_gain_sale"):.1f}m。不能直接把3.04美元TTM EPS作为正常化盈利；税前处置数不能直接当税后调整额。',
        f'- 六个月CFO减PPE capex为{m["six_month_cfo_less_capex_usdm"]:.1f}m，再扣技术购买/许可证本金与SBC的保守股东现金代理为{m["six_month_owner_cash_proxy_usdm"]:.1f}m；不是GAAP指标，也非永久FCF预测。',
        f'- 净债（不含租赁、许可证、或有收购对价）{m["net_debt_excluding_leases_contingent_and_licenses_usdm"]:.1f}m。Celestial/XConn已完成并在当前报表；Celestial或有对价最高{f("mrvl_contingent_cash_max"):.1f}m现金+{f("mrvl_contingent_shares_max"):.1f}m股。去掉重估损益不代表去掉索偿；公允价值负债与情景现金/股份只能选一条桥。',
        f'- 10月30日普通股{f("mrvl_common")/1e6:.6f}m，优先转换等价后{m["common_plus_asconverted_pref_shares_m"]:.6f}m；季度稀释{f("mrvl_diluted_shares"):.1f}m。合并协议另披露{f("mrvl_large_warrant")/1e6:.6f}m认股权、行权价{f("mrvl_large_warrant_strike"):.2f}美元，另有旧客户认股权。牛市/长周期必须检查归属与行权，不可简单沿用静态旧股数；也不能不加行权款就把全部认股权当无偿新股。',
        '', '## 四、TSM：币种、ADR、流动债务和资本再投资',
        '',
        f'- Q3收入{f("tsm_revenue_q")/1000:.3f}bn台币，普通股EPS {f("tsm_eps_twd"):.2f}台币、每ADS {f("tsm_eps_adr_usd"):.2f}美元；期末ADS与其代表普通股披露严格验证1:5。加权普通股{f("tsm_diluted_shares"):.0f}m，不能误用实际在外ADS份数作为全公司股本。',
        f'- 11月13日本地收盘{t["local_close_twd"]:.2f}台币、汇率{t["fx_spot_twd_per_usd"]:.3f}台币/美元，五股折算每ADS等价{t["local_adr_equivalent_usd"]:.2f}美元。与美国价格的{t["adr_premium_diagnostic_not_value_input"]:.2%}差异仅诊断，不加入基本面价值或高估判断。市场数据为Yahoo二手报价，不冒充公司披露。',
        f'- 一手有息债务含流动部分合计{t["debt_current_plus_noncurrent_excl_leases_twdm"]/1000:.3f}bn台币；Yahoo totalDebt遗漏流动{f("tsm_debt_current")/1000:.3f}bn（折{t["vendor_debt_missing_current_component_usdm"]/1000:.3f}bn美元）。现金+流动金融资产减该债约{t["cash_current_financial_assets_less_debt_usdm_NOT_all_excess_cash"]/1000:.3f}bn美元，尚未扣经营现金储备、少数股东/租赁等，不能全数机械加回。',
        f'- 前九个月现金PPE资本开支占收入{t["nine_month_cash_ppe_capex_to_sales"]:.2%}，折旧{t["nine_month_depreciation_to_sales"]:.2%}；CFO减PPE及无形资产购置{t["nine_month_cfo_less_ppe_intangibles_twdm"]/1000:.3f}bn台币。政府PPE补助{f("tsm_grants_9m")/1000:.3f}bn另在投资现金流，利息收付也有分类差异；不可把这些代理当精确无杠杆FCFF。',
        f'- 2026年5月减持VIS及剩余持股重估产生{f("tsm_vis_gain")/1000:.3f}bn台币税前收益，正常化利润应移除；本稿不假定该项恰好按统一税率纳税。Q3经营利润率{t["quarter_ebit_margin"]:.2%}，Q4指导56.5–58.5%，不能把局部高点永久化。',
        '', '## 五、建议方法与熊/基准/牛输入（全部是研究假设）',
        '',
        '收入边界参考明确标注的二手预测区间，并用已报业绩/近期一手指引作现实检验；利润率、资本支出、贴现率和倍数是待决敏感性，不是“公司指引”或由现价反推。财年不同，禁止直接加总。'
    ]
    for ticker, a in result['scenarios'].items():
        lines += ['',f'### {ticker} — {a["horizon"]}', '', *['- 方法：'+v for v in a['methods']],
                  '- 证据边界：'+a['rationale'], '', '| 参数 | 熊 | 基准 | 牛 |','|---|---:|---:|---:|']
        for key, name in [('revenue','收入（'+a['revenue_unit']+'）'),('normalized_ebit_margin','保留经常SBC后的正常化经营利润率'),('tax','正常税率'),('cash_capex_to_sales','现金资本开支/收入'),('cash_capex_including_technology_to_sales','含技术许可证现金投资/收入'),('depreciation_to_sales','非并购摊销折旧/收入'),('incremental_nwc_to_incremental_sales','增量营运资金/增量收入'),('discount_rate','研究贴现率'),('terminal_growth','终值增速'),('terminal_roic','终值ROIC'),('normalized_pe','正常化盈利倍数')]:
            if key in a:
                vals=[f'{v:.2f}' if key in ('revenue','normalized_pe') else f'{v:.1%}' for v in a[key]]
                lines.append('| '+name+' | '+' | '.join(vals)+' |')
    lines += ['', '## 六、交易成功联动与使用边界', '',
              '- 主框架：独立经营反事实 + 成功/失败条件分支。交割时间先用2028上半年，敏感性延后；两家公司收入先按季度桥成同一日历年再加总。',
              '- 成功分支：企业价值 = 两家公司同期间经营现金流现值 + 税后协同现值 − 整合现金成本；减合并净债/或有现金索偿，加可核实非经营资产；除以合并全稀释股数。同期LITE普通股权益 = 4.5倍合并MRVL权益。',
              '- 协同建议只做0/0.5/1.0bn美元年运行率敏感性，在交割后分期兑现；这是相对公司1bn+目标的研究折扣，不是事实。归属概率p=0/0.5/1仅情景标签，不根据价格价差反推真实完成概率。',
              '- 终值增长必须有相应再投资（g/ROIC）；利润倍数只乘正常化税后净利，不乘NOPAT。PE与DCF对现金、利息、租赁、股权奖励须保持同一资本口径。',
              '', '## 七、仍未闭环', '', *['- '+v for v in result['unresolved_evidence']],
              '', '## 复算与自检', '',
              '`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -I -W ignore src/valuation/six_review/evidence_lite_mrvl_tsm.py`',
              '', '自检覆盖：原文模式命中、路径与SHA256、季度关键收入、ADR比例、认股权数量、流动债务补足、贴现率大于终值增长、终值再投资为正。未运行总核查、未提交。', '']
    return '\n'.join(lines)


if __name__ == '__main__':
    run()
