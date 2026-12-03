"""最新定期报告尚未到齐或使用自定义债务标签时的官方来源适配。"""
import re
import pandas as pd
from bs4 import BeautifulSoup


def table_row(table, label, n, section=None):
    hits = []
    active = section is None
    for tr in table.find_all('tr'):
        cells = [x.get_text(' ', strip=True) for x in tr.find_all('td', recursive=False)]
        cells = [x for x in cells if x]
        if section is not None and cells and cells[0] in ('Earnings per share:', 'Weighted average number of shares:'):
            active = cells[0] == section
        if not active or not cells or cells[0] != label:
            continue
        text = ' '.join(cells[1:]).replace('—','0').replace('–','0')
        text = re.sub(r'\(\s*([\d,.]+)\s*\)',r'-\1',text)
        values = [float(x.replace(',','')) for x in re.findall(r'-?\d[\d,]*(?:\.\d+)?',text)]
        if len(values) == n:
            hits.append(tuple(values))
    if len(set(hits)) != 1:
        raise ValueError(f'{label} 未找到唯一{n}列财务行：{hits}')
    return list(hits[0])


def amat(F):
    sub = F.submissions('AMAT')
    q = sub[(sub.form=='8-K') & sub['items'].str.contains('2.02',na=False) & (sub.filingDate <= F.ASOF)].sort_values('filingDate')
    latest = q.iloc[-1]
    per = F.latest_periodic('AMAT')
    if latest.filingDate <= per.filingDate:
        return pd.DataFrame(), pd.DataFrame()
    idx = F.fetch_sec_index('AMAT',latest.accessionNumber)
    docs = [x['name'] for x in idx['directory']['item'] if 'earningsre' in x['name'].lower() and x['name'].endswith('.htm')]
    if len(docs)!=1:
        raise ValueError('AMAT 最新业绩附件不唯一')
    path = F.fetch_sec_doc('AMAT',latest.accessionNumber,docs[0])
    soup = BeautifulSoup(path.read_text(),'html.parser')
    tables = soup.find_all('table')
    pick = lambda terms: next(tb for tb in tables if all(s in tb.get_text(' ',strip=True) for s in terms))
    inc = pick(['Gross profit','Income from operations','Weighted average number of shares'])
    cash = pick(['Depreciation and amortization','Cash provided by operating activities','Capital expenditures'])
    bs = pick(['Total assets','Total liabilities','Total stockholders’ equity'])
    date_rx = r'(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4}'
    dates = list(dict.fromkeys(pd.Timestamp(x) for x in re.findall(date_rx,inc.get_text(' ',strip=True))))
    if len(dates)!=2 or dates[0] <= dates[1]:
        raise ValueError(f'AMAT 财报表头期末异常：{dates}')
    end, last_end = dates
    fy_start = last_end+pd.Timedelta(days=1)
    if (end-last_end).days not in (364,371):
        raise ValueError('AMAT 非52/53周财年')
    q_start = fy_start+pd.Timedelta(weeks=39)
    meta = dict(end=end,filed=latest.filingDate,form='8-K',accn=latest.accessionNumber,source=str(path.relative_to(F.ROOT)))
    flows=[]; stocks=[]
    for tb, mapping in [(inc, {'revenue':'Revenue','cost_of_revenue':'Cost of products sold','gross_profit':'Gross profit',
                              'op_income':'Income from operations','net_income':'Net income'}),
                        (cash,{'da':'Depreciation and amortization','ocf':'Cash provided by operating activities','capex':'Capital expenditures'})]:
        for item,label in mapping.items():
            vals=table_row(tb,label,4)
            for j,start in [(0,q_start),(2,fy_start)]:
                value=vals[j]*1e6*(-1 if item=='capex' else 1)
                flows.append(dict(meta,item=item,start=start,val=value))
    for item,label,section,scale in [('eps_diluted','Diluted','Earnings per share:',1),
                                     ('diluted_shares','Diluted','Weighted average number of shares:',1e6),
                                     ('basic_shares','Basic','Weighted average number of shares:',1e6)]:
        vals=table_row(inc,label,4,section)
        for j,start in [(0,q_start),(2,fy_start)]:
            flows.append(dict(meta,item=item,start=start,val=vals[j]*scale))
    for item,label in {'cash':'Cash and cash equivalents','st_investments':'Short-term investments',
                       'debt_current':'Short-term debt','debt_noncurrent':'Long-term debt','equity':'Total stockholders’ equity'}.items():
        stocks.append(dict(meta,item=item,val=table_row(bs,label,2)[0]*1e6))
    F.GAP_NOTES.setdefault('AMAT',[]).append(f'最新8-K业绩先于10-K：补入截至{end.date()}的全年、末季及资产负债表；不使用Yahoo旧季度作为最新')
    return pd.DataFrame(flows), pd.DataFrame(stocks)


def crwv_debt(F):
    per=F.latest_periodic('CRWV')
    end=pd.Timestamp(per.reportDate)
    facts=F.instance_dim_facts('CRWV',per.accessionNumber)
    facts=facts[(facts.end==end) & facts.start.isna() & facts.dims.map(lambda x:not x)]
    rows=[]
    for item,tags in [('debt_current',['RecourseDebtCurrent','NonRecourseDebtCurrent']),
                      ('debt_noncurrent',['RecourseDebtNonCurrent','NonRecourseDebtNonCurrent'])]:
        values=[]
        for tag in tags:
            vals=facts.loc[facts.tag==tag,'val'].drop_duplicates()
            if len(vals)!=1:
                raise ValueError(f'CRWV最新报告缺少唯一债务标签 {tag}')
            values.append(float(vals.iloc[0]))
        rows.append(dict(item=item,end=end,filed=per.filingDate,val=sum(values),form=per.form,accn=per.accessionNumber,
                         source=f'SEC 最新XBRL {per.accessionNumber}；'+ '+'.join(tags),tag='+'.join(tags)))
    F.GAP_NOTES.setdefault('CRWV',[]).append('债务自定义标签：有追索权＋无追索权；不把本金到期表与账面值混加、不重复加租赁')
    return pd.DataFrame(rows)
