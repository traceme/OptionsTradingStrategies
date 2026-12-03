"""Dated disclosure review: explicit audited rules, not an automatic news opinion.

Originals through 2026-11-27 were read before approving the rules below. Unknown
transaction codes/security types/new corporate forms fail closed. Capital facts
and conditional deal terms may change; long-term operating assumptions do not.
"""
import argparse
from copy import deepcopy
from datetime import date
from pathlib import Path
import json
import re
import sys
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[3]
sys.dont_write_bytecode = True
sys.path.insert(0,str(ROOT/'src'))
from valuation.six_weekly.disclosures import load, digest, recent_rows, fact_rows

# The transaction conclusion below was reviewed only through this date. Advancing
# --asof alone must never approve another week's transaction status.
PERSONALIS_REVIEWED_ASOF = '2026-11-27'


def source_text(path):
    return ' '.join(BeautifulSoup(path.read_text(), 'html.parser').get_text(' ', strip=True).split())


def cached_filing(asof, ticker, accession, name):
    """Use immutable originals by accession, without pretending they are new filings."""
    filename = f'{ticker}_{accession.replace("-", "")}_{name}'
    for directory in sorted((ROOT/'data/cc14/refresh').iterdir(), reverse=True):
        path = directory/'raw/sec/filings'/filename
        if directory.name <= asof and path.is_file():
            return path
    raise FileNotFoundError(filename)


def number(pattern, source):
    match = re.search(pattern, source)
    if not match:
        raise ValueError(f'Reviewed numeric excerpt missing: {pattern}')
    return float(match.group(1).replace(',', ''))


CORPORATE_POLICIES = {
    '0001193125-26-478564': ('TEM', '8-K', 'd51820d8k.htm'),
    '0001193125-26-478570': ('TEM', '425', 'd51820d425.htm'),
    '0001628280-26-075535': ('LITE', '8-K', 'lite-20261118.htm'),
    '0001193125-26-476165': ('LITE', '425', 'd157120d425.htm'),
    '0001046179-26-000807': ('TSM', '6-K', 'tsm-dividendadjustmentx202.htm'),
    '0001046179-26-000805': ('TSM', '6-K', 'tsm-monthend6kx20261125.htm'),
}


def reviewed_corporate(ticker, accession, form, source):
    expected = CORPORATE_POLICIES[accession]
    if (ticker, form) != expected[:2]:
        raise ValueError('Reviewed corporate disclosure identity mismatch')
    item = dict(decision='no_capital_change')
    if ticker == 'TEM':
        for excerpt in ('Initial funding under the Credit Agreement is subject',
                        'within one business day after such funding',
                        'closing of the transaction is subject to the adoption'):
            if excerpt not in source:
                raise ValueError('TEM financing/closing condition not reconciled')
        item.update(decision='pending_transaction',
            reason='已选择现金对价并签Ares融资；初始提款仍以交割/预计一个工作日内交割为条件，额度不作已提款债务或现款。仍待股东批准；8-K与425同项披露只记录一次。',
            transaction_facts=dict(
                cash_share_number=number(r'Cash Share Number is equal to ([\d,]+) shares', source),
                assumed_total_common_shares=number(r'assuming there are ([\d,]+) shares', source),
                cash_consideration_usd_m=number(r'Cash Consideration will be approximately \$([\d,.]+) million', source),
                term_loan_commitment_usd_m=number(r'\(i\) \$([\d,.]+) million in senior secured term loan', source),
                revolver_commitment_usd_m=number(r'\(ii\) \$([\d,.]+) million in revolving commitments', source),
                minimum_revolver_interest_principal_usd_m=number(r'\(y\) \$([\d,.]+) million', source),
                funded_amount_confirmed=False,
                limitation='提款金额/费用和交割股册未定；未把承诺当现款，亦未把融资利息成本当零。实际融资、税务现金比例约束及奖励转换尚未完整计价，跨表决/交割合约须拦截。'))
    elif ticker == 'LITE' and form == '8-K':
        for excerpt in ('2026 Annual Meeting', 'record date of September 24, 2026', 'Election of Directors'):
            if excerpt not in source:
                raise ValueError('LITE annual-meeting scope not reconciled')
        item['reason']='年度股东会董事/薪酬/审计师表决，非并购批准；9月24日投票登记股数不替换10月29日已核资本桥。'
    elif ticker == 'LITE':
        if 'November 19, 2026' not in source or 'Marvell intends to file' not in source:
            raise ValueError('LITE interview/proposed-transaction scope not reconciled')
        item.update(decision='pending_transaction', reason='11月24日重刊11月19日访谈；S-4仍拟提交且交易待审批，不是交割、对价修订或新已实现业绩。不凭管理层表态上调长期预测。')
    elif accession.endswith('000807'):
        if 'reclamation of shares from 2024 restricted stock awards' not in source:
            raise ValueError('TSM share-reclamation fact missing')
        item.update(decision='capital_measurement_limit',
            reason='限制股收回确已使普通股数微变，但本文件无精确收回股数/最新完整股册；总股息不变。不能从四舍五入每股股息伪造精确股数，量化资本桥沿用注明日期的股数，明确保留该测量限制。',
            capital_measurement_limit=dict(field='shares_bn', exact_current_share_count_disclosed=False,
                total_dividend_twd=number(r'distribute NT\$([\d,]+) as cash dividend', source),
                dividend_per_common_share_twd=number(r'adjusted to NT\$([\d.]+) per common share', source),
                payment_date='2027-01-07', treatment='disclosed_share_reclamation_not_quantified'))
    else:
        if 'for the month of October 2026' not in source or 'common shares: None' not in source:
            raise ValueError('TSM month-end period/cancellation scope not reconciled')
        item.update(reason='10月设施取得不是11月现款余额；当月无发债/注销，股东个人持仓变化不等于增发。不在DCF资本开支之外再次扣设施取得额。',
                    operating_fact=dict(period='2026-10', buildings_acquisitions_twd_bn=number(r'Buildings and facilities: NT\$([\d.]+) billion', source)))
    return item


def extract_form4(path):
    root = ET.parse(path).getroot()
    notes = {n.attrib['id']:' '.join(''.join(n.itertext()).split()) for n in root.findall('.//footnotes/footnote')}
    rows = []
    for kind in ('nonDerivativeTransaction','derivativeTransaction'):
        for node in root.findall('.//'+kind):
            value = lambda k: node.findtext(k+'/value')
            rows.append(dict(table=kind,title=value('securityTitle'),date=value('transactionDate'),
                code=node.findtext('transactionCoding/transactionCode'),shares=float(value('transactionAmounts/transactionShares')),
                price=float(value('transactionAmounts/transactionPricePerShare') or 0),
                acquired_disposed=value('transactionAmounts/transactionAcquiredDisposedCode'),
                underlying_shares=float(value('underlyingSecurity/underlyingSecurityShares') or 0),
                footnotes=[notes[n.attrib['id']] for n in node.findall('.//footnoteId')]))
    return dict(owner=root.findtext('.//rptOwnerName'),transactions=rows,footnotes=notes)


def main(asof):
    asof = date.fromisoformat(asof).isoformat()
    out = ROOT/f'research/valuation/six_weekly_{asof}'
    out.mkdir(parents=True,exist_ok=True)
    if (out/'disclosure_review.json').exists():
        raise SystemExit('Review exists; refusing overwrite')
    raw = ROOT/f'data/valuation/six_weekly_{asof}'
    sources = {r['accession']:r for r in load(raw/'sources.json')}
    baseline = load(ROOT/'research/valuation/six_review_2026-11-14/facts.json')
    capitals = {t:deepcopy(f['capital']) for t,f in baseline['companies'].items()}
    measurement_dates={'MRVL':'2026-10-30','LITE':'2026-10-29'}
    contract=ROOT/'data/valuation/six_review_2026-11-14/lite_merger_agreement/d163169dex21.htm'
    contract_text=' '.join(BeautifulSoup(contract.read_text(),'html.parser').get_text(' ',strip=True).split())
    assert '1:00 p.m. Pacific Time on October 29, 2026' in contract_text
    assert '1:00 p.m. Pacific Time on October 30, 2026' in contract_text
    review = dict(asof=asof,baseline_asof=baseline['asof'],capital_measurement_dates=measurement_dates,
                  capital_measurement_source=dict(path=str(contract.relative_to(ROOT)),sha256=digest(contract)),
                  filings={},companyfacts={},capital_updates=[],operating_updates=[],transaction_updates=[],capital_measurement_limits=[],limitations=[
        'Form4资本桥仅覆盖本次新披露；不是截至本日的完整在外股数/现金对账。',
        '已计未归属奖励转为普通股不再加一次；二级市场卖出(含sell-to-cover)不从公司现金扣款。',
        '发行人扣留股票缴税按披露股数乘计价增加税款结算索偿代理，不改原财报现金；未声称银行实际付款或截至本日应付余额已核准。',
        'LITE员工购股计划本次披露股数纳入稀释，但未披露购价，不虚构现金流入；属保守待核桥。',
        'Form144仅审阅SEC头部确认售股通知类型，不把拟售数当已售或公司增发；INTC季度13F不替代完整资产负债表。',
    ])
    evidence = []
    for ticker in ('INTC','BE','TEM','MRVL','LITE','TSM'):
        sec = ROOT/'data/cc14/valuation/raw/sec/snap'
        before = load(sec/baseline['asof']/f'{ticker}_submissions.json')
        after = load(sec/asof/f'{ticker}_submissions.json')
        known = {r['accessionNumber'] for r in recent_rows(before,asof)}
        oldfacts=fact_rows(load(sec/baseline['asof']/f'{ticker}_companyfacts.json'),asof)
        newfacts=fact_rows(load(sec/asof/f'{ticker}_companyfacts.json'),asof)
        if oldfacts != newfacts:
            raise ValueError(f'{ticker}: unexpected companyfacts change, manual review required')
        for row in recent_rows(after,asof):
            accession = row['accessionNumber']
            if accession in known:
                continue
            item = dict(ticker=ticker,form=row['form'],filed=row['filingDate'],decision='no_capital_change',evidence=[])
            def cite(path):
                item['evidence'].append(dict(path=str(path.relative_to(ROOT)),sha256=digest(path)))
            if row['form'] == '4':
                source = sources[accession]
                path = ROOT/source['path']
                cite(path)
                data = extract_form4(path)
                if not data['transactions'] and (accession != '0001114357-26-000050' or
                        'This is the second of two filings' not in path.read_text()):
                    raise ValueError(f'Unreviewed holdings-only Form4: {accession}')
                evidence.append(dict(ticker=ticker,accession=accession,path=source['path'],sha256=digest(path),**data))
                grants,withheld,tax_proxy,espp = 0.,0.,0.,0.
                for transaction in data['transactions']:
                    code,qty=transaction['code'],transaction['shares']
                    if code in ('S','P'):
                        continue
                    if code in ('A','F') and (ticker not in measurement_dates or transaction['date'] <= measurement_dates[ticker]):
                        raise ValueError(f'Capital transaction not after prior measurement date: {accession}')
                    if code == 'A':
                        note=' '.join(transaction['footnotes']).lower()
                        if 'restricted stock unit' not in (transaction['title']+' '+note).lower() or transaction['acquired_disposed'] != 'A':
                            raise ValueError(f'Unreviewed award type: {accession}')
                        grants += transaction['underlying_shares'] or qty
                    elif code == 'F':
                        if transaction['acquired_disposed'] != 'D' or 'withhold' not in ' '.join(transaction['footnotes']).lower():
                            raise ValueError(f'Unreviewed tax settlement: {accession}')
                        withheld += qty
                        tax_proxy += qty*transaction['price']
                    elif code == 'M':
                        if transaction['price'] != 0:
                            raise ValueError('Option exercise requires separate proceeds/claims bridge')
                    else:
                        raise ValueError(f'Unreviewed Form4 code {code}: {accession}')
                common_m=sum(t['shares'] for t in data['transactions'] if t['code']=='M' and t['table']=='nonDerivativeTransaction')
                award_m=sum(t['underlying_shares'] for t in data['transactions'] if t['code']=='M' and t['table']=='derivativeTransaction' and t['title']=='Restricted Stock Units')
                if common_m != award_m:
                    raise ValueError(f'RSU conversion not reconciled: {accession}')
                for note in data['footnotes'].values():
                    for match in re.finditer(r'Includes ([\d,]+) shares acquired pursuant to the Issuer.s Employee Stock Purchase Plan',note):
                        if 'November 13, 2026' not in note or '2026-11-13' <= measurement_dates[ticker]:
                            raise ValueError(f'ESPP measurement date not reconciled: {accession}')
                        espp += float(match.group(1).replace(',',''))
                item['capital_movements'] = dict(new_rsu_shares=grants,withheld_shares=withheld,tax_claim_proxy_usd=tax_proxy,
                    espp_shares_price_unknown=espp,net_economic_shares=grants-withheld+espp,rsu_conversion_no_double_count=award_m)
                if grants or withheld or espp:
                    item['decision']='capital_update'
                    item['reason']='新授奖励/发行人代扣股票逐项进入资本桥；已计奖励归属不重复加股，二级市场售股不扣公司现金。'
                    for field,delta,reason in [('shares_bn',(grants-withheld+espp)/1e9,'新RSU + 员工购股 − 发行人扣留缴税股份；归属仅在已计奖励与普通股间转换'),
                        ('fixed_claims_bn',tax_proxy/1e9,'新增扣税结算索偿代理，保留原财报现金；未证明银行实际付款或当前应付余额。未核员工购股价格不加现金')]:
                        if delta:
                            old=capitals[ticker][field];new=old+delta
                            review['capital_updates'].append(dict(ticker=ticker,field=field,before=old,after=new,accession=accession,reason=reason,
                                                                  delta=delta,source_path=source['path']))
                            capitals[ticker][field]=new
                else:
                    item['reason']=('受30行限制拆成第二份的持仓续表，不含新增交易；不把持有人期末余额当公司增发。' if not data['transactions'] else
                                    '已读原始Form4与脚注：二级市场买卖或卖股缴税，不是发行人增发/回购；不对公司资本桥作无依据调整。')
            elif accession in CORPORATE_POLICIES:
                path = cached_filing(asof, ticker, accession, CORPORATE_POLICIES[accession][2])
                cite(path)
                item.update(reviewed_corporate(ticker, accession, row['form'], source_text(path)))
                if 'transaction_facts' in item and row['form'] == '8-K':
                    review['transaction_updates'].append(dict(ticker=ticker, accession=accession, **item['transaction_facts']))
                    review['limitations'].append(item['transaction_facts']['limitation'])
                if 'capital_measurement_limit' in item:
                    review['capital_measurement_limits'].append(dict(ticker=ticker, accession=accession, **item['capital_measurement_limit']))
                    review['limitations'].append(item['reason'])
            elif row['form'] in ('144','13F-HR'):
                path=cached_filing(asof, ticker, accession, 'index-headers.html')
                raw_header=path.read_text()
                if f'<TYPE>{row["form"]}' not in raw_header:
                    raise ValueError('Header type mismatch')
                cite(path)
                item['reason']='受限股拟售通知，非发行人融资，不等于交易已完成。' if row['form']=='144' else '季度机构投资持仓申报，非发行人新增融资；仍用原财报权益投资账面值及既定折价，不把13F持仓再加一次。'
            elif ticker=='TEM' and accession=='0001193125-26-466240':
                report=cached_filing(asof, ticker, accession, 'd138111d8k.htm')
                contract=cached_filing(asof, ticker, accession, 'd138111dex101.htm')
                cite(report);cite(contract)
                text=' '.join(BeautifulSoup(contract.read_text(),'html.parser').get_text(' ',strip=True).split())
                total=float(re.search(r'committed to a \$(\d+) million total financial commitment',text).group(1))
                minimum=float(re.search(r'agrees to spend no less than \$(\d+) million',text).group(1))
                target=float(re.search(r'Annual Target Total \$ ([\d.]+)M',text).group(1))
                assert 'shortfall will be waived (or reduced proportionately)' in text
                item['reason']='AstraZeneca续约是经营合同而非融资或Personalis交割；未来多年承诺不作当期现金资产，不机械叠加收入，共识已反映程度不明。'
                review['operating_updates'].append(dict(ticker='TEM',accession=accession,total_commitment_usd_m=total,
                    annual_target_usd_m=target,annual_floor_usd_m=minimum,term='2027-2031, shortfall rollover to 2032',
                    exception_excerpt='shortfall will be waived (or reduced proportionately)',
                    limitation='若干豁免/减额条件为[***]保密条款，非无条件保底现金流；本期不改经营路径。'))
            else:
                raise ValueError(f'New corporate disclosure requires manual policy: {ticker} {row["form"]} {accession}')
            review['filings'][accession]=item
    for filename,obj in [('disclosure_review.json',review),('form4_evidence.json',evidence)]:
        (out/filename).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(reviewed_filings=len(review['filings']),form4_originals=len(evidence),capital_updates=review['capital_updates'],
                         operating_updates=review['operating_updates']),ensure_ascii=False,indent=2))


def review_personalis(asof):
    asof = date.fromisoformat(asof).isoformat()
    if asof != PERSONALIS_REVIEWED_ASOF:
        raise ValueError('PSNL transaction policy has not been reviewed for this asof; read the current disclosures first')
    raw=ROOT/f'data/valuation/six_weekly_{asof}/PSNL'
    out=ROOT/f'research/valuation/six_weekly_{asof}/transaction_disclosure_review.json'
    if out.exists():
        raise SystemExit('Transaction disclosure review exists; refusing overwrite')
    submissions=load(raw/'submissions.json')
    new=[r for r in recent_rows(submissions,asof) if r['filingDate']>'2026-11-13']
    approved = {
        '0001193125-26-478699': ('425', 'd166557d425.htm', '现金选择公告的425版本，与同日8-K去重。'),
        '0001193125-26-478697': ('8-K', 'd166557d8k.htm', '现金选择不可撤回；现金比例可因税务阈值下调，最新预计合资格股数替代旧普通股示例。'),
        '0001193125-26-475641': ('425', 'd352007d425.htm', '员工股权FAQ：预计12月1至3日交割，但仍有条件；奖励承担/净额转换与普通股现金选择不同，不能混用。'),
        '0001193125-26-471000': ('425', 'd126024d425.htm', '同日8-K及完整投资者演示稿；Moderna成功已含于原管理层预测，不再加一次；独立经营仍有融资/竞争风险。'),
        '0001193125-26-470996': ('8-K', 'd126024d8k.htm', '代理顾问支持交易，11月30日表决；不是股东已批准或已交割。'),
        '0001193125-26-463441': ('425', 'd171473d425.htm', '11月16日催票通知，股东会为11月30日。'),
        '0001193125-26-462584': ('SCHEDULE 13G/A', 'primary_doc.xml', '持有人季度持仓申报，不是公司增发。'),
    }
    if {(r['accessionNumber'],r['form']) for r in new} != {(k,v[0]) for k,v in approved.items()}:
        raise ValueError('Unexpected PSNL new filings; manual review required')
    contents = {acc:source_text(raw/acc/entry[1]) for acc,entry in approved.items()}
    announcement = contents['0001193125-26-478697']
    duplicate = contents['0001193125-26-478699']
    body = announcement[announcement.index('Item 8.01'):]
    if body != duplicate[duplicate.index('Item 8.01'):]:
        raise ValueError('PSNL cash-election duplicate is not reconciled')
    for excerpt in ('Parent Cash Election is irrevocable', 'subject to automatic reduction',
                    'closing of the transaction is subject to the adoption'):
        if excerpt not in announcement:
            raise ValueError('PSNL cash-election condition missing')
    if 'December 1, 2, or 3, 2026' not in contents['0001193125-26-475641'] or 'November 30, 2026' not in contents['0001193125-26-470996']:
        raise ValueError('PSNL vote/conditional closing window not reconciled')
    election = dict(
        cash_share_number=number(r'Cash Share Number is equal to ([\d,]+) shares', announcement),
        eligible_common_shares_estimated=number(r'divided by ([\d,]+), being the estimated number', announcement),
        total_common_shares_assumed=number(r'assuming there are ([\d,]+) shares', announcement),
        cash_fraction_reported=number(r'Fraction is expected to be approximately ([\d.]+)', announcement),
        cash_consideration_usd_m=number(r'Cash Consideration will be approximately \$([\d.]+) million', announcement),
        irrevocable=True, subject_to_reorg_threshold=True, capital_already_paid=False,
        limitation='公布的是交割前普通股估计；奖励另按各自条款承担/转换，不把普通股现金比例套到全部奖励。最终VWAP、税务阈值和交割股册未定。')
    review=dict(asof=asof,ticker='PSNL',baseline_asof='2026-11-13',new_filings=new,
        submissions_path=str((raw/'submissions.json').relative_to(ROOT)),
        filings={acc:dict(form=entry[0],reason=entry[2],path=str((raw/acc/entry[1]).relative_to(ROOT)),sha256=digest(raw/acc/entry[1])) for acc,entry in approved.items()},
        cash_election=election,
        conclusion='最新现金选择已确认且不可撤回，约6亿美元现金、其余股票，仍受税务阈值及最终股册约束；11月30日待表决，员工FAQ预计12月1至3日有条件交割，不声称已批准/已完成。',
        model_action='独立经营基准不把未提款额度当现金/债务；增加公布普通股现金选择条件值，旧零/半现金混合仅保留作历史压力，不再冒充本期选择。长期目标经营预测不因股价或宣传稿而上调。',
        execution_gate=dict(ticker='TEM',block_new_calls=True,vote_date='2026-11-30',expected_close_start='2026-12-01',expected_close_end='2026-12-03',
            reason='现金/股票对价、融资利息和奖励转换的交割桥尚未完整计价；跨表决/交割的合约须拦截，不能仅加一句提示后继续卖。'),
        limits='本次检查11月13日后至本期的全部目标端申报原文及425内嵌演示稿；目标演示稿引用历史预测，不是新季度报表。未验证最终股册、实际提款/费用或交割完成。',
        sources={str(p.relative_to(ROOT)):digest(p) for p in raw.rglob('*') if p.is_file()})
    out.write_text(json.dumps(review,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(review,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asof', required=True, type=date.fromisoformat)
    parser.add_argument('--personalis', action='store_true')
    args = parser.parse_args()
    (review_personalis if args.personalis else main)(args.asof.isoformat())
