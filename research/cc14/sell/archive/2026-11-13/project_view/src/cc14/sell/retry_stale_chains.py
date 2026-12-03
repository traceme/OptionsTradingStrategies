"""为缺少本期报价的名字另存取数尝试；只有通过时点检查才发布，旧响应逐字节保留。"""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import gzip
import hashlib
import json
import sys
import requests
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from cc14.sell import data as SD
from cc14.data import fetch_chains as FC


def main():
    ap=argparse.ArgumentParser();ap.add_argument('tickers',nargs='+');args=ap.parse_args()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out=SD.CHAIN_DIR;log_path=out/'_fetch_log.json';log=json.loads(log_path.read_text());failed=[]
    for ticker in args.tickers:
        if (out/f'{ticker}.parquet').exists():raise ValueError(f'{ticker} 已有本期链，不覆盖')
        attempt=out/'retries'/stamp/ticker;attempt.mkdir(parents=True,exist_ok=False)
        url=FC.BASE_URL.format(symbol=ticker)
        response=requests.get(url,headers=FC.HEADERS,params={'snapshot_request':stamp},timeout=60)
        meta=dict(url=response.url,http_status=response.status_code,retrieved_at_utc=datetime.now(timezone.utc).isoformat())
        try:
            response.raise_for_status();payload=response.json()
            raw=gzip.compress(json.dumps(payload).encode(),mtime=0);(attempt/'source.json.gz').write_bytes(raw)
            frame,parsed=FC.parse(ticker,payload);frame=FC.set_session_close(frame,parsed,str(SD.ASOF.date()))
            qt=pd.Timestamp(payload['timestamp'])
            if qt.date()!=SD.ASOF.date() or qt.time()<datetime.strptime('16:00','%H:%M').time():
                raise ValueError(f'期权报价不是本期收盘后：{qt}')
            if frame.empty:raise ValueError('没有标准期权合约')
            canonical=out/'raw'/f'{ticker}.json.gz'
            if canonical.exists():
                previous=canonical.read_bytes();(attempt/'previous_stale.json.gz').write_bytes(previous)
                meta['previous_sha256']=hashlib.sha256(previous).hexdigest()
            canonical.write_bytes(raw);frame.to_parquet(out/f'{ticker}.parquet',index=False)
            log['tickers'][ticker]=dict(status='ok',rows=len(frame),calls=int((frame.option_type=='C').sum()),roots_seen=parsed['roots'],underlying_fields=parsed['underlying'],expiries=int(frame.expiry.nunique()),underlying_price=float(frame.underlying_price.iloc[0]),quote_time=str(payload['timestamp']),retry_archive=str(attempt.relative_to(ROOT)))
            meta['status']='accepted';print(ticker,'本期链已验证',qt,len(frame),flush=True)
        except (requests.RequestException,ValueError,KeyError) as exc:
            failed.append(ticker);meta.update(status='rejected',error=str(exc));print(ticker,'未采用',str(exc),flush=True)
        (attempt/'metadata.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n')
    log.setdefault('later_batches',[]).append(dict(retrieved_at_utc=datetime.now(timezone.utc).isoformat(),tickers=args.tickers,failed=failed,archive=str((out/'retries'/stamp).relative_to(ROOT))))
    log_path.write_text(json.dumps(log,ensure_ascii=False,indent=2)+'\n')
    return int(bool(failed))

if __name__=='__main__':raise SystemExit(main())
