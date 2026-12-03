"""一次性备用期权快照；不覆盖 Cboe 原始记录，不把下载时间冒充逐档报价时间。

Yahoo 不提供买卖报价逐档时间：quote_time 留空，snapshot_time 记取得时刻，
underlying_session_time 单独记录常规收盘时刻。仅用于条件研究，执行须核实时价。
允许周五期权收市后的标的盘后状态及周末闭市；只取 regularMarketPrice，不取盘后股价。
缓存优先；只取得未来 110 天到期，覆盖本研究 25–70 天窗口及波动率插值。
"""
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import argparse
import hashlib
import json
import sys
import time
import numpy as np
import pandas as pd
import yfinance as yf
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'src'))
from cc14.sell import data as SD
from data_providers.base import OPTION_CHAIN_COLUMNS


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def parse(ticker, payload, captured, asof):
    results = payload.get('optionChain', {}).get('result', [])
    if len(results) != 1:
        raise ValueError('无唯一期权响应')
    result = results[0]
    quote = result.get('quote', {})
    stamp = datetime.fromtimestamp(quote['regularMarketTime'], ZoneInfo('America/New_York'))
    if stamp.date().isoformat() != asof or quote.get('marketState') not in ('POST','POSTPOST','CLOSED'):
        raise ValueError(f'不是目标常规收盘后的快照: {stamp}, {quote.get("marketState")}')
    obtained = datetime.fromisoformat(captured).astimezone(ZoneInfo('America/New_York'))
    close = SD.session_close(asof)
    # POST 是标的盘后状态，不是期权仍开市；始终只用 regularMarketPrice。
    # 周五收盘后留出15分钟缓冲，最迟到周日；下一交易日和盘中均拒绝。
    age = (obtained.date()-stamp.date()).days
    if (pd.Timestamp(asof).dayofweek != 4 or obtained.weekday() not in (4,5,6)
            or age not in (0,1,2) or obtained < close + pd.Timedelta(minutes=15)):
        raise ValueError('周五收盘后／周末采样窗口不符')
    rows = []
    for group in result.get('options', []):
        expiry = datetime.fromtimestamp(group['expirationDate'], timezone.utc).date().isoformat()
        for key, cp in [('calls','C'), ('puts','P')]:
            for o in group.get(key, []):
                expected = ticker + pd.Timestamp(expiry).strftime('%y%m%d') + cp + f'{round(float(o["strike"])*1000):08d}'
                if o.get('contractSymbol') != expected or o.get('contractSize') != 'REGULAR' or o.get('currency') != 'USD':
                    continue
                rows.append(dict(ticker=ticker, expiry=expiry, strike=float(o['strike']), option_type=cp,
                    bid=o.get('bid',np.nan), ask=o.get('ask',np.nan), last=o.get('lastPrice',np.nan),
                    volume=o.get('volume',np.nan), open_interest=o.get('openInterest',np.nan),
                    implied_volatility=o.get('impliedVolatility',np.nan), delta=np.nan,gamma=np.nan,vega=np.nan,theta=np.nan,
                    underlying_price=float(quote['regularMarketPrice']), quote_time='', source='yfinance',
                    snapshot_time=captured, underlying_session_time=stamp.isoformat(),
                    option_bbo_timestamp_available=False, underlying_market_state=quote.get('marketState'), contract_symbol=o['contractSymbol'],
                    last_trade_time=datetime.fromtimestamp(o['lastTradeDate'],timezone.utc).isoformat() if o.get('lastTradeDate') else '',
                    quote_time_note='逐档买卖报价时间未提供；snapshot_time仅为采集时刻；开盘须复核'))
    return rows, result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tickers', default=','.join(SD.TICKERS18));args=parser.parse_args()
    out=SD.CHAIN_DIR;raw=out/'raw/yahoo';raw.mkdir(parents=True,exist_ok=True)
    logpath=out/'_yahoo_fetch_log.json'
    log=json.loads(logpath.read_text()) if logpath.exists() else dict(asof=str(SD.ASOF.date()),source='Yahoo Finance via yfinance',
        timestamp_limitation='买卖报价无逐档时间；周五收盘后或周末采集，标的常规收盘独立核验；POST不代表期权开市，研究候选不得直接下单',tickers={})
    def save():logpath.write_text(json.dumps(log,ensure_ascii=False,indent=2)+'\n')
    def get(tk,t,epoch=None):
        path=raw/f'{t}_{epoch if epoch is not None else "discovery"}.json'
        if path.exists():
            saved=json.loads(path.read_text());return saved['payload'],saved['captured_at_utc'],path
        url=f'https://query2.finance.yahoo.com/v7/finance/options/{t}'+(f'?date={epoch}' if epoch is not None else '')
        response=tk._data.get(url=url,timeout=30)
        response.raise_for_status()
        payload=response.json();captured=datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(dict(url=url,captured_at_utc=captured,payload=payload),ensure_ascii=False)+'\n')
        time.sleep(1)
        return payload,captured,path
    bad=[]
    for t in args.tickers.split(','):
        dest=out/f'{t}.parquet'
        if dest.exists():
            prior=log['tickers'].get(t,{})
            if prior.get('status')=='ok' and prior.get('parquet_sha256')==sha(dest):
                print(t,'cached',flush=True);continue
            raise SystemExit(f'拒绝覆盖现有链 {dest.relative_to(ROOT)}')
        try:
            tk=yf.Ticker(t);payload,captured,p=get(tk,t)
            _,result=parse(t,payload,captured,str(SD.ASOF.date()))
            expiries=[e for e in result.get('expirationDates',[]) if 0<(pd.Timestamp(e,unit='s').normalize()-SD.ASOF).days<=110]
            rows=[];inputs={str(p.relative_to(ROOT)):sha(p)}
            for epoch in expiries:
                pld,cap,path=get(tk,t,epoch)
                chunk,_=parse(t,pld,cap,str(SD.ASOF.date()));rows.extend(chunk)
                inputs[str(path.relative_to(ROOT))]=sha(path)
            if not rows:raise ValueError('没有窗口内标准合约')
            frame=pd.DataFrame(rows).sort_values(['expiry','option_type','strike']).reset_index(drop=True)
            if frame.contract_symbol.duplicated().any():raise ValueError('重复合约')
            if frame.underlying_price.nunique()!=1:raise ValueError('标的收盘价在分批中变化')
            frame.to_parquet(dest,index=False)
            log['tickers'][t]=dict(status='ok',rows=len(frame),expiries=len(expiries),inputs=inputs,
                parquet_sha256=sha(dest),underlying_fields=dict(close=float(frame.underlying_price.iloc[0]),
                last_trade_time=frame.underlying_session_time.iloc[0]),snapshot_time_min=frame.snapshot_time.min(),snapshot_time_max=frame.snapshot_time.max())
            print(t,len(frame),'rows',len(expiries),'expiries; no per-contract BBO timestamp',flush=True)
        except Exception as exc:
            log['tickers'][t]=dict(status='error',error=f'{type(exc).__name__}: {exc}');bad.append(t)
            print(t,'FAILED',str(exc),flush=True)
        save()
    return bool(bad)


if __name__=='__main__':sys.exit(main())
