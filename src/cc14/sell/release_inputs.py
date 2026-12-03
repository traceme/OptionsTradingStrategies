"""最新定期报告尚未到齐或使用自定义债务标签时的官方来源适配。"""
import json
import re
import pandas as pd
from bs4 import BeautifulSoup


def table_row(table, label, n, section=None):
    hits = []
    active = section is None
    for tr in table.find_all('tr'):
        cells = [x.get_text(' ', strip=True) for x in tr.find_all('td', recursive=False)]
        cells = [x for x in cells if x]
        if section is not None and cells and cells[0] in (
                'Earnings per share:', 'Weighted average number of shares:',
                'Net income per share:', 'Weighted average shares used in per share computation:'):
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


def _nvda_dates(table, n):
    """The release prints month/day and year on separate header rows."""
    rows = [[x.get_text(' ', strip=True) for x in tr.find_all('td', recursive=False)
             if x.get_text(' ', strip=True)] for tr in table.find_all('tr')]
    matches = []
    for days, years in zip(rows, rows[1:]):
        if (len(days) == len(years) == n
                and all(re.fullmatch(r'[A-Z][a-z]+ \d{1,2},', x) for x in days)
                and all(re.fullmatch(r'20\d{2}', x) for x in years)):
            matches.append(tuple(pd.Timestamp(f'{d} {y}') for d, y in zip(days, years)))
    if len(set(matches)) != 1:
        raise ValueError(f'NVDA 未找到唯一 {n} 列日期表头：{matches}')
    return matches[0]


def cached_release(refresh, asof, prefix, name):
    """按不可变accession读取已抓原文，不把旧发布日期或缓存时间冒充本周新披露。"""
    current=refresh/'raw/sec/filings'/(prefix+name)
    current_allowed=(not re.fullmatch(r'\d{4}-\d{2}-\d{2}',refresh.name)
                     or pd.Timestamp(refresh.name)<=asof)
    if current_allowed and current.is_file():return current
    for directory in sorted(refresh.parent.iterdir(),reverse=True):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',directory.name):continue
        if pd.Timestamp(directory.name)>asof:continue
        path=directory/'raw/sec/filings'/(prefix+name)
        if path.is_file():return path
    raise FileNotFoundError(f'申报原文尚未本地存档：{prefix}{name}')


def nvda(F):
    """FY2027 Q3: locally archived 8-K financial tables before the next 10-Q.

    Do not fetch from this parser. Pre-release historical weeks remain unchanged;
    a subsequent periodic filing takes precedence over this interim supplement.
    """
    first_release = pd.Timestamp('2026-11-17')
    if F.ASOF < first_release:
        return pd.DataFrame(), pd.DataFrame()
    sub = F.submissions('NVDA')
    q = sub[(sub.form == '8-K') & sub['items'].str.contains(r'2\.02', na=False)
            & (sub.filingDate >= first_release) & (sub.filingDate <= F.ASOF)].sort_values('filingDate')
    if q.empty:
        return pd.DataFrame(), pd.DataFrame()
    latest = q.iloc[-1]
    per = F.latest_periodic('NVDA')
    if latest.filingDate <= per.filingDate:
        return pd.DataFrame(), pd.DataFrame()
    prefix = f"NVDA_{latest.accessionNumber.replace('-', '')}_"
    index = cached_release(F.SD.REFRESH,F.ASOF,prefix,'index.json')
    docs = [x['name'] for x in json.loads(index.read_text())['directory']['item']
            if re.fullmatch(r'q[1-4]fy\d+pr\.htm', x['name'])]
    if len(docs) != 1:
        raise ValueError(f'NVDA 最新业绩附件不唯一：{docs}')
    path = cached_release(F.SD.REFRESH,F.ASOF,prefix,docs[0])
    soup = BeautifulSoup(path.read_text(), 'html.parser')
    text = soup.get_text(' ', strip=True)
    # Reject billion-dollar summaries or a changed unit convention rather than
    # silently applying the million-dollar/share scaling to the wrong table.
    if not re.search(r'CONDENSED CONSOLIDATED STATEMENTS OF INCOME\s*'
                     r'\(In millions, except per share data\)', text):
        raise ValueError('NVDA GAAP损益表单位不是百万（每股数据除外）')
    tables = soup.find_all('table')

    def pick(terms):
        hits = [tb for tb in tables if all(s in tb.get_text(' ', strip=True) for s in terms)]
        if len(hits) != 1:
            raise ValueError(f'NVDA 财务表不唯一：{terms}')
        return hits[0]

    inc = pick(['Weighted average shares used in per share computation:', 'Operating income', 'Revenue'])
    cash = pick(['Cash flows from operating activities:', 'Depreciation and amortization',
                 'Net cash provided by operating activities'])
    bs = pick(['Total assets', "Shareholders' equity", 'Marketable debt securities'])
    for table in (cash, bs):
        if '(In millions)' not in table.get_text(' ', strip=True):
            raise ValueError('NVDA 现金流量表/资产负债表单位不是百万')
    for table in (inc, cash):
        header = table.get_text(' ', strip=True)
        if 'Three Months Ended' not in header or 'Nine Months Ended' not in header:
            raise ValueError('NVDA 只支持已核实的本季及九个月累计列，不能猜其他季度布局')
    dates = _nvda_dates(inc, 4)
    end, prior_end, ytd_end, prior_ytd_end = dates
    bs_end, fy_end = _nvda_dates(bs, 2)
    if (end != ytd_end or prior_end != prior_ytd_end or end != bs_end
            or _nvda_dates(cash, 4) != dates or (end - prior_end).days not in (364, 371)):
        raise ValueError('NVDA 三张财务表的期间不一致')
    q_start = pd.Timestamp(per.reportDate) + pd.Timedelta(days=1)
    fy_start = fy_end + pd.Timedelta(days=1)
    if ((end - q_start).days + 1 not in (91, 98)
            or (end - fy_start).days + 1 not in (273, 280) or end > latest.filingDate):
        raise ValueError('NVDA 本季/九个月期间不连续或期末晚于披露日')
    meta = dict(end=end, filed=latest.filingDate, form='8-K ex99.1', accn=latest.accessionNumber,
                source=str(path.relative_to(F.ROOT)) + '；GAAP原表，百万美元/百万股（每股数据除外）')
    flows, stocks = [], []
    for table, mapping in [
            (inc, {'revenue': 'Revenue', 'cost_of_revenue': 'Cost of revenue', 'gross_profit': 'Gross profit',
                   'op_income': 'Operating income', 'net_income': 'Net income'}),
            (cash, {'da': 'Depreciation and amortization', 'ocf': 'Net cash provided by operating activities',
                    'capex': 'Purchases related to property and equipment and intangible assets'})]:
        for item, label in mapping.items():
            values = table_row(table, label, 4)
            for j, start in ((0, q_start), (2, fy_start)):
                value = values[j] * 1e6 * (-1 if item == 'capex' else 1)
                flows.append(dict(meta, item=item, start=start, val=value, tag=label))
    for item, label, section, scale in [
            ('eps_diluted', 'Diluted', 'Net income per share:', 1),
            ('diluted_shares', 'Diluted', 'Weighted average shares used in per share computation:', 1e6),
            ('basic_shares', 'Basic', 'Weighted average shares used in per share computation:', 1e6)]:
        values = table_row(inc, label, 4, section)
        for j, start in ((0, q_start), (2, fy_start)):
            flows.append(dict(meta, item=item, start=start, val=values[j] * scale, tag=section + ' ' + label))
    for item, label in {'cash': 'Cash and cash equivalents', 'st_investments': 'Marketable debt securities',
                        'eq_securities_fvni': 'Marketable equity securities', 'debt_current': 'Short-term debt',
                        'debt_noncurrent': 'Long-term debt', 'equity': "Shareholders' equity"}.items():
        stocks.append(dict(meta, item=item, val=table_row(bs, label, 2)[0] * 1e6, tag=label))
    F.GAP_NOTES.setdefault('NVDA', []).append(
        f'最新8-K业绩先于10-Q：补入截至{end.date()}的单季、九个月累计、资产负债表及加权平均股数；'
        '美元/股数百万单位已换算，每股收益不放大；债务证券计现金类投资，权益证券单列；'
        '加权平均股数不是期末/封面流通股数，不伪造新闻稿未披露的封面股数')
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
