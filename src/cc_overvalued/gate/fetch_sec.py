#!/usr/bin/env python3
"""
从 SEC EDGAR companyfacts 取 INTC、LITE、NBIS、CBRS 的季度基本面（估值门控历史检验用）。

取什么：
  营收（多个 us-gaap 标签按优先级合并）、稀释 EPS、净利润、股东权益、稀释加权股数、
  封面股数（dei:EntityCommonStockSharesOutstanding，只作核对）、每股股利（INTC 未复权价重建用）。
  每条事实保留 start、end、val、filed、form、fy、fp、accn。filed 是防前视的依据。

输出：
  data/cc_overvalued/raw/sec/<T>.json        companyfacts 原文（已存在则不重取，不覆盖）
  data/cc_overvalued/raw/sec/company_tickers.json   代码到 CIK 的映射原文
  data/cc_overvalued/raw/sec/gate_fetch_log.json  取回时间（UTC）、HTTP 状态、sha256、字节数
  data/cc_overvalued/sec/<T>_facts.csv       整理后的长表（每次运行从原文重建）

联网约定：只访问 sec.gov；requests 自带证书；User-Agent 为 "OptionsTradingStrategies research <邮箱>"，
邮箱从 config/sec_contact.local 读取，不写入任何输出或日志；请求间隔 ≥ 0.25 秒（每秒不超过 4 个）。

用法（项目根目录）：
  python3 -W ignore src/cc_overvalued/gate/fetch_sec.py            # 缺哪只取哪只
  python3 -W ignore src/cc_overvalued/gate/fetch_sec.py --offline  # 不联网，只从已有原文重建 CSV
"""
import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / 'data' / 'cc_overvalued' / 'raw' / 'sec'
TIDY = ROOT / 'data' / 'cc_overvalued' / 'sec'
CONTACT = ROOT / 'config' / 'sec_contact.local'
TICKERS = ['INTC', 'LITE', 'NBIS', 'CBRS']
MIN_INTERVAL = 0.25

# 概念 → 候选标签（按优先级）。同一期间多个标签都有值时，取优先级最高的。
CONCEPTS = {
    'revenue': [('us-gaap', 'RevenueFromContractWithCustomerExcludingAssessedTax'),
                ('us-gaap', 'Revenues'),
                ('us-gaap', 'SalesRevenueNet'),
                ('us-gaap', 'RevenueFromContractWithCustomerIncludingAssessedTax'),
                ('us-gaap', 'SalesRevenueGoodsNet'),
                ('ifrs-full', 'Revenue')],
    'eps_diluted': [('us-gaap', 'EarningsPerShareDiluted'),
                    ('ifrs-full', 'DilutedEarningsLossPerShare')],
    'net_income': [('us-gaap', 'NetIncomeLoss'),
                   ('us-gaap', 'ProfitLoss'),
                   ('ifrs-full', 'ProfitLossAttributableToOwnersOfParent'),
                   ('ifrs-full', 'ProfitLoss')],
    'equity': [('us-gaap', 'StockholdersEquity'),
               ('us-gaap', 'StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest'),
               ('ifrs-full', 'EquityAttributableToOwnersOfParent'),
               ('ifrs-full', 'Equity')],
    'diluted_shares': [('us-gaap', 'WeightedAverageNumberOfDilutedSharesOutstanding'),
                       ('ifrs-full', 'AdjustedWeightedAverageShares')],
    'cover_shares': [('dei', 'EntityCommonStockSharesOutstanding')],
    'dps_declared': [('us-gaap', 'CommonStockDividendsPerShareDeclared'),
                     ('us-gaap', 'CommonStockDividendsPerShareCashPaid')],
}


def user_agent():
    if not CONTACT.exists():
        sys.exit(f'缺少 {CONTACT.relative_to(ROOT)}（SEC 要求 User-Agent 带联系邮箱）')
    em = CONTACT.read_text().strip()
    if '@' not in em or len(em) > 200:
        sys.exit('config/sec_contact.local 内容不像邮箱')
    return f'OptionsTradingStrategies research {em}'


class Client:
    def __init__(self):
        import requests
        self.s = requests.Session()
        self.s.headers.update({'User-Agent': user_agent(), 'Accept-Encoding': 'gzip, deflate'})
        self.last = 0.0

    def get(self, url):
        wait = MIN_INTERVAL - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        r = self.s.get(url, timeout=60)
        self.last = time.monotonic()
        return r


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def fetch(offline):
    RAW.mkdir(parents=True, exist_ok=True)
    log_path = RAW / 'gate_fetch_log.json'
    log = json.loads(log_path.read_text()) if log_path.exists() else {'entries': []}
    need = [t for t in TICKERS if not (RAW / f'{t}.json').exists()]
    if offline or not need:
        return log
    cli = Client()
    map_path = RAW / 'company_tickers.json'
    if not map_path.exists():
        r = cli.get('https://www.sec.gov/files/company_tickers.json')
        r.raise_for_status()
        map_path.write_bytes(r.content)
        log['entries'].append(dict(what='company_tickers.json', url='https://www.sec.gov/files/company_tickers.json',
                                   fetched_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                   status=r.status_code, bytes=len(r.content), sha256=sha256(r.content)))
    cmap = {v['ticker']: int(v['cik_str']) for v in json.loads(map_path.read_text()).values()}
    for t in need:
        cik = cmap.get(t)
        entry = dict(what=t, cik=cik, fetched_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'))
        if cik is None:
            entry.update(status='no_cik')
            log['entries'].append(entry)
            continue
        url = f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json'
        r = cli.get(url)
        entry.update(url=url, status=r.status_code, bytes=len(r.content))
        if r.status_code == 200:
            (RAW / f'{t}.json').write_bytes(r.content)
            entry['sha256'] = sha256(r.content)
            entry['entity'] = r.json().get('entityName')
        log['entries'].append(entry)
        print(t, cik, r.status_code, len(r.content))
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1))
    return log


def tidy(t):
    p = RAW / f'{t}.json'
    if not p.exists():
        return None
    j = json.loads(p.read_text())
    facts = j.get('facts', {})
    rows = []
    for concept, cands in CONCEPTS.items():
        for prio, (tax, tag) in enumerate(cands):
            node = facts.get(tax, {}).get(tag)
            if not node:
                continue
            for unit, arr in node.get('units', {}).items():
                for f in arr:
                    rows.append(dict(ticker=t, concept=concept, priority=prio, taxonomy=tax, tag=tag, unit=unit,
                                     start=f.get('start'), end=f.get('end'), val=f.get('val'), filed=f.get('filed'),
                                     form=f.get('form'), fy=f.get('fy'), fp=f.get('fp'), frame=f.get('frame'),
                                     accn=f.get('accn')))
    df = pd.DataFrame(rows)
    if len(df):
        for c in ['start', 'end', 'filed']:
            df[c] = pd.to_datetime(df[c])
        df['days'] = (df.end - df.start).dt.days
        df = df.sort_values(['concept', 'priority', 'end', 'filed']).reset_index(drop=True)
    TIDY.mkdir(parents=True, exist_ok=True)
    df.to_csv(TIDY / f'{t}_facts.csv', index=False)
    return df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--offline', action='store_true', help='不联网，只从已有原文重建 CSV')
    a = ap.parse_args()
    log = fetch(a.offline)
    summ = []
    for t in TICKERS:
        df = tidy(t)
        if df is None:
            summ.append(dict(ticker=t, status='missing_raw'))
            continue
        for concept in CONCEPTS:
            q = df[df.concept == concept]
            summ.append(dict(ticker=t, concept=concept, n_facts=len(q),
                             tags='|'.join(sorted(q.tag.unique())) if len(q) else '',
                             first_end=q.end.min().date() if len(q) else None,
                             last_end=q.end.max().date() if len(q) else None,
                             last_filed=q.filed.max().date() if len(q) else None))
    s = pd.DataFrame(summ)
    s.to_csv(TIDY / 'coverage.csv', index=False)
    fetched = {e['what']: e['fetched_utc'] for e in log.get('entries', [])}
    print(s.to_string(index=False))
    print('取回时间(UTC):', json.dumps(fetched, ensure_ascii=False))


if __name__ == '__main__':
    main()
