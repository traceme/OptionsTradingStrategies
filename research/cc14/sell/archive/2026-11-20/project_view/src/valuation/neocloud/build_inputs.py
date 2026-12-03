"""把原始披露转成可追溯事实；研究假设另存 assumptions.json，不混入事实。"""
from __future__ import annotations
import csv
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / 'research/valuation/neocloud_2026-11-12'
OLD = ROOT / 'research/valuation/nbis_2026-09-28/inputs/sec'


def numbers(row):
    s = row.split('|', 1)[1].replace('|', ' ')
    return [0.0 if v == '—' else float(v.replace(',', '').replace(' ', '').replace('(', '-').replace(')', ''))
            for v in re.findall(r'\(\s*[\d,]+(?:\.\d+)?\s*\)|[\d,]+(?:\.\d+)?|—', s)]


def build():
    evidence, facts = [], {'NBIS': {}, 'CRWV': {}}
    def row(ticker, field, key, label, col, n_values=2):
        p = BASE / 'raw' / key / 'source.txt'
        found = [(i, ln) for i, ln in enumerate(p.read_text().splitlines(), 1)
                 if '|' in ln and ln.split('|')[0].strip() == label and len(numbers(ln)) == n_values]
        if not found: raise ValueError(f'无符合表头列数的财务行: {key}/{label}/{n_values}')
        values={numbers(ln)[col] for _,ln in found}
        if len(values)!=1: raise ValueError(f'同名同列数财务行歧义: {key}/{label}/{values}')
        i, ln = found[0]
        value = numbers(ln)[col] / 1000  # 全部金额为十亿美元
        facts[ticker][field] = value
        evidence.append(dict(ticker=ticker, field=field, value=value, unit='十亿美元', path=str(p.relative_to(ROOT)), line=i, excerpt=ln, source_sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    for ticker, key, q, y, bs in [('NBIS','nbis_sec_results',1,3,1), ('CRWV','crwv_results',0,2,0)]:
        labels = {'revenue_q3': ('Revenues' if ticker=='NBIS' else 'Revenue',q), 'revenue_ytd': ('Revenues' if ticker=='NBIS' else 'Revenue',y),
                  'cash': ('Cash and cash equivalents',bs), 'ppe': ('Property and equipment, net',bs),
                  'ar': ('Accounts receivable' if ticker=='NBIS' else 'Accounts receivable, net',bs),
                  'dr_current': ('Deferred revenue, current',bs), 'dr_long': ('Deferred revenue, non-current',bs),
                  'da_q3': ('Depreciation and amortization',q), 'da_ytd': ('Depreciation and amortization',y),
                  'cfo_q3': ('Net cash provided by / (used in) operating activities' if ticker=='NBIS' else 'Net cash provided by operating activities',q),
                  'cfo_ytd': ('Net cash provided by / (used in) operating activities' if ticker=='NBIS' else 'Net cash provided by operating activities',y),
                  'capex_cash_ytd': ('Purchases of property and equipment and intangible assets' if ticker=='NBIS' else 'Purchases of property and equipment, including capitalized internal-use software',y),
                  'dr_flow_ytd': ('Deferred revenue',y),
                  'sbc_q3': ('Share-based compensation expense' if ticker=='NBIS' else 'Stock-based compensation expense',q)}
        for field,(label,col) in labels.items():
            row(ticker,field,key,label,col,2 if field in ('cash','ppe','ar','dr_current','dr_long') else 4)
    for field,label in {'debt_current':'Debt, current', 'debt_long':'Debt, non-current', 'investments':'Investments in non-marketable equity securities', 'ap':'Accounts payable, accrued and other liabilities'}.items():
        row('NBIS',field,'nbis_sec_results',label,1)
    for field,label in {'securities':'Marketable securities','recourse_current':'Recourse debt, current','recourse_long':'Recourse debt, non-current','nonrecourse_current':'Non-recourse debt, current','nonrecourse_long':'Non-recourse debt, non-current','financelease_current':'Finance lease liabilities, current','financelease_long':'Finance lease liabilities, non-current','restricted_current':'Restricted cash and cash equivalents, current','restricted_long':'Restricted cash and cash equivalents, non-current','ap':'Accounts payable','accrued':'Accrued liabilities'}.items():
        row('CRWV',field,'crwv_results',label,0)

    def quoted(ticker, field, value, unit, p, pattern):
        text=p.read_text(); match=re.search(pattern,text,re.I|re.S)
        if not match: raise ValueError(f'证据未命中 {field}: {pattern}')
        facts[ticker][field]=value
        evidence.append(dict(ticker=ticker,field=field,value=value,unit=unit,path=str(p.relative_to(ROOT)),line=text.count('\n',0,match.start())+1,excerpt=match.group(),source_sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    def raw(key): return BASE/'raw'/key/'source.txt'
    quoted('NBIS','shares',292902405,'股',raw('nbis_sec_results'),r'total number of shares.{0,120}292,902,405')
    quoted('NBIS','warrants',21065936,'股，三月发行；六月仍在，九月状态作假设',OLD/'6k_2026-08-12_094844_ex99-2.txt',r'.{0,90}21,065,936.{0,180}')
    quoted('NBIS','one_off_q3',.325,'十亿美元',raw('nbis_sec_letter'),r'.{0,160}325.{0,160}')
    quoted('NBIS','capex_2026_guidance',27,'十亿美元，公司指引',raw('nbis_sec_letter'),r'Capital expenditures: Approximately \$27 billion')
    quoted('NBIS','revenue_2027_guidance_low',12,'十亿美元，公司指引',raw('nbis_sec_letter'),r'\$12[–-]13B')
    quoted('NBIS','revenue_2027_guidance_high',13,'十亿美元，公司指引',raw('nbis_sec_letter'),r'\$12[–-]13B')
    quoted('NBIS','capex_2027_guidance_low',40,'十亿美元，公司指引',raw('nbis_sec_letter'),r'anticipate capex of \$40-45 billion')
    quoted('NBIS','capex_2027_guidance_high',45,'十亿美元，公司指引',raw('nbis_sec_letter'),r'anticipate capex of \$40-45 billion')
    quoted('CRWV','revenue_2026_guidance_low',13,'十亿美元，公司指引',raw('crwv_results'),r'2026 revenue guidance to a range of \$13.0 billion to \$13.3 billion')
    quoted('CRWV','revenue_2026_guidance_high',13.3,'十亿美元，公司指引',raw('crwv_results'),r'2026 revenue guidance to a range of \$13.0 billion to \$13.3 billion')
    quoted('CRWV','capex_2026_guidance_low',37,'十亿美元，公司指引',raw('crwv_results'),r'2026 capital expenditures of \$37 billion to \$39 billion')
    quoted('CRWV','capex_2026_guidance_high',39,'十亿美元，公司指引',raw('crwv_results'),r'2026 capital expenditures of \$37 billion to \$39 billion')
    quoted('CRWV','prepayments_3m_outlook',9,'十亿美元，公司预期、非现金余额',raw('crwv_results'),r'approximately \$9 billion in customer prepayments and deposits expected in the next three months')
    quoted('CRWV','shares_A',465847732,'股，截至十月三十日',raw('crwv_10q'),r'.{0,150}465,847,732.{0,250}')
    quoted('CRWV','shares_B',90277992,'股，截至十月三十日',raw('crwv_10q'),r'.{0,150}90,277,992.{0,150}')
    quoted('CRWV','debt_face',47.505,'十亿美元',raw('crwv_10q'),r'.{0,100}47,505.{0,100}')
    quoted('CRWV','debt_due_2027',10.974,'十亿美元',raw('crwv_10q'),r'.{0,70}10,974.{0,70}')
    quoted('CRWV','existing_options',23000000,'股，保守全额稀释、不计行权现金',raw('crwv_10q'),r'Outstanding stock options.{0,40}23')
    quoted('CRWV','existing_warrants',4000000,'股，保守全额稀释、不计行权现金',raw('crwv_10q'),r'Outstanding warrants to purchase common stock.{0,40}4')
    row('NBIS','prepaid','nbis_sec_results','Prepaid expenses',1)
    row('NBIS','vat','nbis_sec_results','VAT reclaimable',1)
    row('CRWV','prepaid','crwv_results','Prepaid expenses and other current assets',0)
    row('CRWV','accrued_purchases','crwv_10q','Accrued purchases',0)
    row('CRWV','accrued_interest','crwv_10q','Accrued interest',0)
    row('CRWV','other_accrued','crwv_10q','Other accrued liabilities',0)
    row('CRWV','customer_liabilities','crwv_10q','Customer liabilities',0)
    # 只核对证据存在，不把来源中不能机械提取的资本事件冒充新季度精确余额。
    notes_n=[('2029',.1,1.20,19.4363),('2031-old',.1,1.25,19.4363),('2030-Sep',1.58125,1.15,7.2072),('2032-Sep',1.58125,1.15,7.2072),('2031-Mar',2.5875,1.20,5.4579),('2033-Mar',1.75,1.20,5.546),('2030-Aug',3.45,1.10,3.1902),('2034-Aug',2.3,1.25,3.0802)]
    old_sources=[OLD/'20f_fy2025.txt', OLD/'6k_2026-08-12_094844_ex99-2.txt', OLD/'6k_2026-08-20_098924_ex99-1.txt', OLD/'6k_2026-08-24_100347_ex99-1.txt']
    for p in old_sources:
        evidence.append(dict(ticker='NBIS',field='convertible_terms_source',value=None,unit='资本事件原文',path=str(p.relative_to(ROOT)),line=1,excerpt='原文整体通过 SHA256 绑定；本金额及赎回累增见 capital_assumptions 注释。',source_sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    union=' '.join(p.read_text() for p in old_sources)
    assert all(str(rate) in union for _,_,_,rate in notes_n)
    facts['NBIS']['notes']=[dict(name=n,principal=face,redemption=face*acc,conversion_shares_m=face*rate,cap=None) for n,face,acc,rate in notes_n]
    facts['CRWV']['notes']=[dict(name=n,principal=face,redemption=face,conversion_shares_m=face*rate,cap=cap) for n,face,rate,cap in [('2031',2.5875,9.2764,215.60),('2032',4,8.3612,230),('2033',4.2,10.2194,199.70)]]
    for rate in ['9.2764','215.60']:
        assert rate in raw('crwv_2031_terms').read_text()
    for rate in ['8.3612','10.2194','230','199.70']:
        assert rate in raw('crwv_10q').read_text()
    for ticker in facts:
        with (BASE/'raw'/f'yf_{ticker}'/'history.csv').open() as f:
            prices=list(csv.DictReader(f))
        assert prices[-1]['Date'].startswith('2026-11-12')
        facts[ticker]['close']=float(prices[-1]['Close'])
        facts[ticker]['dr']=facts[ticker]['dr_current']+facts[ticker]['dr_long']
    facts['NBIS']['working_prepaid']=facts['NBIS']['prepaid']+facts['NBIS']['vat']
    facts['CRWV']['working_prepaid']=facts['CRWV']['prepaid']
    facts['NBIS']['working_payables']=facts['NBIS']['ap']
    facts['CRWV']['working_payables']=facts['CRWV']['ap']+facts['CRWV']['accrued_purchases']+facts['CRWV']['other_accrued']
    facts['NBIS']['prepayment_liabilities']=facts['NBIS']['dr']
    facts['CRWV']['prepayment_liabilities']=facts['CRWV']['dr']+facts['CRWV']['customer_liabilities']
    facts['NBIS']['debt_book']=facts['NBIS']['debt_current']+facts['NBIS']['debt_long']
    facts['CRWV']['shares']=facts['CRWV']['shares_A']+facts['CRWV']['shares_B']
    facts['CRWV']['debt_book']=sum(facts['CRWV'][k] for k in ['recourse_current','recourse_long','nonrecourse_current','nonrecourse_long'])
    facts['CRWV']['financelease']=facts['CRWV']['financelease_current']+facts['CRWV']['financelease_long']
    facts['CRWV']['investments']=0  # 未把商誉/未拆分的战略投资加价；不是断言没有此类资产
    (BASE/'facts.json').write_text(json.dumps(facts,ensure_ascii=False,indent=2)+'\n')
    (BASE/'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')
    with (BASE/'facts.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=['ticker','field','value']);w.writeheader()
        w.writerows(dict(ticker=t,field=k,value=v) for t,fs in facts.items() for k,v in fs.items() if isinstance(v,(float,int)))
    print('facts',len(evidence),'anchors')

if __name__=='__main__': build()
