"""2026-11-20 disclosure review: explicit audited rules, not an automatic news opinion.

The 27 new Form 4 originals and TEM agreement were read before these rules were
written. Unknown transaction codes/security types/new corporate forms fail closed.
Only new facts and capital claims are rolled; operating assumptions are untouched.
"""
from copy import deepcopy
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


def main():
    asof = '2026-11-20'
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
                  filings={},companyfacts={},capital_updates=[],operating_updates=[],limitations=[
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
                    item['reason']='已读原始Form4与脚注：二级市场买卖或卖股缴税，不是发行人增发/回购；不对公司资本桥作无依据调整。'
            elif row['form'] in ('144','13F-HR'):
                path=ROOT/f'data/cc14/refresh/{asof}/raw/sec/filings/{ticker}_{accession.replace("-", "")}_index-headers.html'
                raw_header=path.read_text()
                if f'<TYPE>{row["form"]}' not in raw_header:
                    raise ValueError('Header type mismatch')
                cite(path)
                item['reason']='受限股拟售通知，非发行人融资，不等于交易已完成。' if row['form']=='144' else '季度机构投资持仓申报，非发行人新增融资；仍用原财报权益投资账面值及既定折价，不把13F持仓再加一次。'
            elif ticker=='TEM' and accession=='0001193125-26-466240':
                directory=ROOT/f'data/cc14/refresh/{asof}/raw/sec/filings'
                report=directory/'TEM_000119312526466240_d138111d8k.htm'
                contract=directory/'TEM_000119312526466240_d138111dex101.htm'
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


def review_personalis():
    raw=ROOT/'data/valuation/six_weekly_2026-11-20/PSNL'
    out=ROOT/'research/valuation/six_weekly_2026-11-20/transaction_disclosure_review.json'
    if out.exists():
        raise SystemExit('Transaction disclosure review exists; refusing overwrite')
    submissions=load(raw/'submissions.json')
    new=[r for r in recent_rows(submissions,'2026-11-20') if r['filingDate']>'2026-11-13']
    if {(r['accessionNumber'],r['form']) for r in new}!={('0001193125-26-463441','425'),('0001193125-26-462584','SCHEDULE 13G/A')}:
        raise ValueError('Unexpected PSNL new filings; manual review required')
    letter=raw/'0001193125-26-463441/d171473d425.htm'
    text=' '.join(BeautifulSoup(letter.read_text(),'html.parser').get_text(' ',strip=True).split())
    assert 'November 30' in text and 'we have not yet received your vote' in text
    review=dict(asof='2026-11-20',ticker='PSNL',new_filings=new,conclusion='11月16日425为11月30日特别股东会催票通知；13G/A为持有人季度持仓报告。未见本周交割或条款修订文件，仍保留待股东批准/待交割状态。',
        model_action='原合约条款与目标经营预测沿用历史已审阅输入，未添加交易完成概率；独立经营反事实和完成条件值分列。',
        limits='本次目标端补查submissions及该周全部两份原文；没有新财报申报，不冒称重做目标财报或验证最终交割股册。',
        sources={str(p.relative_to(ROOT)):digest(p) for p in raw.rglob('*') if p.is_file()})
    out.write_text(json.dumps(review,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(review,ensure_ascii=False,indent=2))


if __name__=='__main__':
    if '--personalis' in sys.argv:
        review_personalis()
    else:
        main()
