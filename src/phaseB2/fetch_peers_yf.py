#!/usr/bin/env python3
"""
Phase B-2 / 任务 C：同业价格与财报日（yfinance，公开免登录）。
输出
  data/prices_close_peers.csv          复权收盘（auto_adjust=True，与 data/prices_close.csv 同口径），宽表
  data/prices_close_peers_unadj.csv    **按成交时口径（as-traded）**的收盘：yfinance auto_adjust=False 的 Close 仍是拆股调整过的
                                       （实测 AVGO 2024-01-02 = 108.5，而当时成交价约 1085），故乘回该日之后全部拆股比例的累乘，
                                       使之与 DoltHub 链上的历史行权价同尺度（行权判定用）。未做股息调整。
  data/splits_peers.csv                拆股事件（date,ticker,ratio）
  data/dividends_peers.csv             除息日与每股股息（未复权，yfinance actions）
  data/earnings_dates_peers.csv        ticker,date,timing,source,confirmed（与 data/earnings_dates.csv 同格式）
用法：python3 -W ignore src/phaseB2/fetch_peers_yf.py
"""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np
import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[2]
PEERS = ['AMD', 'QCOM', 'TXN', 'AVGO', 'MRVL', 'AMAT', 'LRCX', 'KLAC', 'ADI', 'MCHP', 'ON', 'NXPI']
START, END = '2015-01-01', '2026-09-26'


def prices():
    adj = yf.download(PEERS, start=START, end=END, auto_adjust=True, progress=False, actions=False)['Close']
    raw = yf.download(PEERS, start=START, end=END, auto_adjust=False, progress=False, actions=True)
    un = raw['Close']
    spl = raw['Stock Splits'][PEERS].stack().rename('ratio').reset_index()
    spl.columns = ['date', 'ticker', 'ratio']
    spl = spl[spl['ratio'] > 0].copy()
    spl['date'] = pd.to_datetime(spl['date'])
    un = un.copy()
    for _, r in spl.iterrows():   # 拆股日之前的收盘 × ratio -> as-traded
        un.loc[un.index < r['date'], r['ticker']] *= r['ratio']
    spl.assign(date=spl['date'].dt.strftime('%Y-%m-%d')).to_csv(ROOT / 'data' / 'splits_peers.csv', index=False)
    for df, name in ((adj, 'prices_close_peers.csv'), (un, 'prices_close_peers_unadj.csv')):
        df = df[PEERS].copy(); df.index.name = 'date'
        df.index = pd.to_datetime(df.index).strftime('%Y-%m-%d')
        df.to_csv(ROOT / 'data' / name, float_format='%.6f')
    div = raw['Dividends'][PEERS].stack().rename('dividend').reset_index()
    div.columns = ['date', 'ticker', 'dividend']
    div = div[div['dividend'] > 0]
    div['date'] = pd.to_datetime(div['date']).dt.strftime('%Y-%m-%d')
    div.sort_values(['ticker', 'date']).to_csv(ROOT / 'data' / 'dividends_peers.csv', index=False)
    print('splits:\n', spl.to_string(index=False))
    # 交易日历核对
    cal = pd.read_csv(ROOT / 'data' / 'prices_close.csv', usecols=['date'])['date']
    cal = cal[(cal >= '2015-01-02') & (cal <= '2026-09-25')]
    print('calendar mismatch (prices_close vs peers):', len(set(cal) ^ set(adj.index.strftime('%Y-%m-%d'))))
    print(adj.notna().sum().to_string())


def earnings():
    rows = []
    for t in PEERS:
        for attempt in range(3):
            try:
                e = yf.Ticker(t).get_earnings_dates(limit=60)
                break
            except Exception as ex:
                print(t, 'err', ex, file=sys.stderr); time.sleep(5); e = None
        if e is None or e.empty:
            print(t, 'no earnings'); continue
        e = e.reset_index()
        dcol = e.columns[0]
        ts = pd.to_datetime(e[dcol])
        try:
            ts = ts.dt.tz_convert('America/New_York')
        except Exception:
            pass
        timing = np.where(ts.dt.hour < 12, 'BMO', 'AMC')
        rep = e['Reported EPS'] if 'Reported EPS' in e.columns else pd.Series(np.nan, index=e.index)
        for d, tm, r in zip(ts.dt.strftime('%Y-%m-%d'), timing, rep):
            rows.append(dict(ticker=t, date=d, timing=tm, source='yfinance', confirmed=bool(pd.notna(r)) or d <= '2026-09-25'))
        time.sleep(1)
    out = pd.DataFrame(rows).drop_duplicates(['ticker', 'date']).sort_values(['ticker', 'date'])
    out.to_csv(ROOT / 'data' / 'earnings_dates_peers.csv', index=False)
    print(out.groupby('ticker')['date'].agg(['count', 'min', 'max']).to_string())


if __name__ == '__main__':
    prices()
    if '--prices-only' not in sys.argv:
        earnings()
