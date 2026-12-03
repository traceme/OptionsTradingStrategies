"""把已存档的最新 NBIS 官方季报补入本期季度输入；不改历史专项或旧季度 CSV。"""
from pathlib import Path
import hashlib
import json
import re
import sys
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import data as SD
SOURCE=ROOT/'research/valuation/neocloud_2026-11-12/raw/nbis_sec_results/source.txt'
OLD=ROOT/'research/valuation/nbis_2026-09-28/outputs/fin_quarterly.csv'


def row_values(text,label,count):
    matches=[]
    for line in text.splitlines():
        if not line.startswith(label+' |'):
            continue
        values=line.split('|',1)[1].replace('|',' ').replace('—','0')
        values=re.sub(r'\(\s*([\d,.]+)\s*\)',r'-\1',values)
        numbers=[float(v.replace(',','')) for v in re.findall(r'-?\d[\d,]*(?:\.\d+)?',values)]
        if len(numbers)==count:matches.append(tuple(numbers))
    unique=set(matches)
    if len(unique)!=1:raise ValueError(f'{label}: 需要唯一的{count}列财务行，实际 {unique}')
    return list(unique.pop())


def main():
    text=SOURCE.read_text();norm=' '.join(text.split())
    assert 'in millions of U.S. dollars' in norm
    end=pd.Timestamp(re.search(r'for the three and nine months ended (\w+\s+\d{1,2},\s+\d{4})',norm).group(1))
    filed=pd.Timestamp(re.search(r'Amsterdam, (\w+\s+\d{1,2},\s+\d{4})',norm).group(1))
    if filed>SD.ASOF:raise ValueError('本期尚未公开的季报不能纳入')
    mapping={'revenue':'Revenues','cost_of_revenue':'Cost of revenues (1)','product_dev':'Product development (1)',
             'sga':'Sales, general and administrative (1)','da':'Depreciation and amortization',
             'op_income':'Income / (loss) from operations','interest_expense':'Interest expense',
             'ni_cont':'Net income / (loss) from continuing operations',
             'ocf_cont':'Net cash provided by / (used in) operating activities – continuing operations',
             'capex':'Purchases of property and equipment and intangible assets',
             'd_deferred_rev':'Deferred revenue','sbc_cf':'Share-based compensation expense'}
    current={key:row_values(text,label,4)[1] for key,label in mapping.items()}
    current['sbc']=current['sbc_cf']
    stock={'cash':'Cash and cash equivalents','ppe':'Property and equipment, net','equity_inv':'Investments in non-marketable equity securities',
           'debt_current':'Debt, current','debt_noncurrent':'Debt, non-current','deferred_rev_current':'Deferred revenue, current',
           'deferred_rev_noncurrent':'Deferred revenue, non-current','op_lease_liab':'Operating lease liabilities, non-current',
           'equity':'Total shareholders’ equity','total_assets':'TOTAL ASSETS'}
    current.update({key:row_values(text,label,2)[1] for key,label in stock.items()})
    current.update(quarter=f'{end.year}Q{end.quarter}',period_end=str(end.date()),filed=str(filed.date()),flow_source=f'6k_{filed.date()}_126008_ex99-1',flow_col=1,
                   debt_total=current['debt_current']+current['debt_noncurrent'],deferred_rev_total=current['deferred_rev_current']+current['deferred_rev_noncurrent'],
                   gross_profit_ex_da=current['revenue']-current['cost_of_revenue'],fcf=current['ocf_cont']+current['capex'])
    # 调整后 EBITDA 的摘要有百分比列，单独从明确标签与季度位置取值，不与损益表四列混用。
    line=next(line for line in text.splitlines() if line.startswith('Adjusted EBITDA / (loss) |'))
    values=line.split('|',1)[1].replace('|',' ')
    values=re.sub(r'\(\s*([\d,.]+)\s*\)',r'-\1',values)
    current['adj_ebitda']=float(re.findall(r'-?\d[\d,]*(?:\.\d+)?',values)[1].replace(',',''))
    q=pd.read_csv(OLD)
    if str(end.date()) in set(q.period_end):raise ValueError('新季末已存在，不能覆盖历史输入')
    q=pd.concat([q,pd.DataFrame([current])],ignore_index=True)
    SD.REFRESH.mkdir(parents=True,exist_ok=True)
    q.to_csv(SD.REFRESH/'nbis_quarterly.csv',index=False)
    sh=re.search(r'total number of shares issued and outstanding as of (\w+\s+\d{1,2},\s+\d{4}) was ([\d,]+), including ([\d,]+) Class A shares and ([\d,]+) Class B shares',norm,re.I)
    if not sh:raise ValueError('没有明确的双股类已发行股数原文')
    shares=int(sh.group(2).replace(',',''));A=int(sh.group(3).replace(',',''));B=int(sh.group(4).replace(',',''))
    assert shares==A+B
    meta=dict(period_end=str(end.date()),filed=str(filed.date()),shares=shares,shares_date=str(pd.Timestamp(sh.group(1)).date()),classes={'A':A,'B':B},
              source=str(SOURCE.relative_to(ROOT)),sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest(),shares_excerpt=sh.group(),
              prior_source=str(OLD.relative_to(ROOT)),prior_sha256=hashlib.sha256(OLD.read_bytes()).hexdigest(),
              disclosure_note='复用同一份最新官方季报原文；本期还须用新SEC submissions核对没有更新的重大披露。不是重新抓取日期。')
    (SD.REFRESH/'nbis_latest.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(current,ensure_ascii=False,indent=2));print('NBIS shares',shares)

if __name__=='__main__':main()
