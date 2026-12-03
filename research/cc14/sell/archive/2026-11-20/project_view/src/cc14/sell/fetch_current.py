"""本期一次性取数入口：只对暂时性服务器/连接故障做有限退避，不重试访问拒绝。"""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import json
import sys
import time
import requests
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'src'))
from src.cc_overvalued.options import sec_client
from cc14.sell import data as SD


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('target',choices=['events','fundamentals'])
    args=parser.parse_args()
    original=sec_client.SecClient.fetch
    retries=[]
    def fetch(self,url,name):
        for attempt in range(4):
            try:
                return original(self,url,name)
            except (RuntimeError,requests.ConnectionError,requests.Timeout) as exc:
                transient=isinstance(exc,(requests.ConnectionError,requests.Timeout)) or any(f'HTTP {status}' in str(exc) for status in [500,502,503,504])
                if not transient or attempt==3:
                    raise
                retries.append(dict(at=datetime.now(timezone.utc).isoformat(),url=url,attempt=attempt+1,error=str(exc),wait_seconds=2**(attempt+1)))
                print(f'[temporary error] attempt={attempt+1}; waiting {2**(attempt+1)}s: {exc}',flush=True)
                time.sleep(2**(attempt+1))
    sec_client.SecClient.fetch=fetch
    try:
        if args.target=='events':
            from cc14.sell import refresh
            refresh.fetch_events()
        else:
            from cc14.sell import fundamentals
            fundamentals.fetch_sec();fundamentals.fetch_yf()
    finally:
        out=SD.REFRESH/'raw'/'transport_logs'
        out.mkdir(parents=True,exist_ok=True)
        stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        (out/f'{args.target}_{stamp}.json').write_text(json.dumps(retries,ensure_ascii=False,indent=2)+'\n')
        sec_client.SecClient.fetch=original

if __name__=='__main__':main()
