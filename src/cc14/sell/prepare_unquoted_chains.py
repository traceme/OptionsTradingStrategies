"""缺本期报价时只保留已上市合约目录；清空旧价格，禁止旧报价进入选约。
原始响应保留在 raw/，本文件不联网、不覆盖已有标准链。
"""
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import sys
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from cc14.sell import data as SD
from cc14.data import fetch_chains as FC


def mask_quotes(frame, quote_asof):
    out = frame.copy()
    for col in ('bid', 'ask', 'last', 'implied_volatility', 'delta', 'gamma', 'vega', 'theta', 'rho', 'volume', 'open_interest'):
        if col in out:
            out[col] = np.nan
    out['quote_asof'] = str(quote_asof)
    out['quote_current'] = False
    out['quote_status'] = '缺本期报价；只保留上市合约目录，禁止选约'
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('tickers', nargs='+')
    args = ap.parse_args()
    lp = SD.CHAIN_DIR / '_fetch_log.json'
    log = json.loads(lp.read_text())
    for t in args.tickers:
        dest = SD.CHAIN_DIR / f'{t}.parquet'
        if dest.exists():
            raise ValueError(f'{t} 已有标准链，不覆盖')
        raw = SD.CHAIN_DIR / 'raw' / f'{t}.json.gz'
        payload = json.loads(gzip.decompress(raw.read_bytes()))
        frame, meta = FC.parse(t, payload)
        qdate = pd.Timestamp(meta['underlying']['last_trade_time']).date()
        if qdate >= SD.ASOF.date():
            raise ValueError('此入口仅用于缺失本期报价；本期原始报价必须通过正常抓取门禁')
        frame = FC.set_session_close(frame, meta, str(qdate))
        mask_quotes(frame, qdate).to_parquet(dest, index=False)
        log['tickers'].setdefault(t, {}).update(
            status='missing_current_quote', executable=False,
            underlying_fields=meta['underlying'], roots_seen=meta['roots'],
            unquoted_catalog=dict(source=str(raw.relative_to(ROOT)), sha256=hashlib.sha256(raw.read_bytes()).hexdigest(),
                                  source_session=str(qdate), reason='前一交易日响应只用作合约目录，旧买卖价等行情全部清空；不供选约'))
        print(t, '本期不可选约；已清空旧报价', qdate)
    lp.write_text(json.dumps(log, ensure_ascii=False, indent=2)+'\n')


if __name__ == '__main__':
    main()
