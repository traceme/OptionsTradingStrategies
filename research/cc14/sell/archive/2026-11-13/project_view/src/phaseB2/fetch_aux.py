#!/usr/bin/env python3
"""
Phase B-2 / 任务 A-1：辅助数据（只用公开免登录源，如实 User-Agent）。

输出 data/aux/
  dtb3_daily.csv            date, rate_pct, source      3 个月美国国库券利率（FRED DTB3，%；act/360 计息用）。
                            FRED 不可达时回退 yfinance ^IRX（13 周国库券贴现收益率，同为 %），source 列逐行标注。
  prices_unadj.csv          date, ticker, open, high, low, close, adj_close, volume, split_factor_after, close_raw, ...
                            yfinance auto_adjust=False：Close = 只按拆股调整、不按股息调整的收盘；
                            split_factor_after(t) = Π_{拆股日 s > t} ratio_s；*_raw = *_yf × split_factor_after = 当时实际成交价（as-traded），
                            与 DoltHub 期权链的行权价同尺度。
  dividends.csv             ticker, ex_date, div_yf, split_factor_after, div_raw   （yfinance 股息按拆股调整过，div_raw 还原为当时每股金额）
  splits.csv                ticker, date, ratio                                       （ratio = 新股/旧股，如 10:1 → 10）
  earnings_dates_peers.csv  ticker, date, timing, source, confirmed                  同业历史财报日（yfinance get_earnings_dates；
                            与 data/earnings_dates.csv 中 INTC 的来源相同）。DoltHub 姊妹库仅在全局抓取锁空闲时做交叉核对。
  fetch_aux_log.json        各源的状态与核对结果

用法：python3 -W ignore src/phaseB2/fetch_aux.py
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import yfinance as yf

ROOT = Path(__file__).resolve().parents[2]
AUX = ROOT / 'data' / 'aux'
AUX.mkdir(parents=True, exist_ok=True)
START = '2018-01-01'
TICKERS = ['INTC', 'AMD', 'QCOM', 'TXN', 'AVGO', 'MRVL', 'AMAT', 'LRCX', 'KLAC', 'ADI', 'MCHP', 'ON', 'NXPI']
PEERS = TICKERS[1:]
UA = 'OptionsTradingStrategies-research/1.0 (personal non-commercial research; python-requests)'
FRED_URL = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3'
LAST_TRADING = pd.Timestamp('2026-09-25')
DOLT_LOCK = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub' / 'peers_fetch.lock'
LOG: dict = {'run_at': time.strftime('%Y-%m-%d %H:%M:%S')}


# ---------------------------------------------------------------------------------------------- 利率
def fetch_fred_dtb3(attempts: int = 3) -> pd.DataFrame | None:
    for i in range(attempts):
        try:
            r = requests.get(FRED_URL, headers={'User-Agent': UA}, timeout=60)
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text))
            df.columns = ['date', 'rate_pct']
            df['date'] = pd.to_datetime(df['date'])
            df['rate_pct'] = pd.to_numeric(df['rate_pct'], errors='coerce')
            df = df[df['date'] >= START].dropna()
            df['source'] = 'FRED DTB3'
            return df
        except Exception as e:  # noqa: BLE001
            LOG.setdefault('fred_errors', []).append(f'attempt {i + 1}: {type(e).__name__}: {str(e)[:160]}')
            time.sleep(5 * (i + 1))
    return None


def fetch_irx() -> pd.DataFrame:
    h = yf.Ticker('^IRX').history(start=START, auto_adjust=False)
    h.index = h.index.tz_localize(None).normalize()
    return pd.DataFrame({'date': h.index, 'rate_pct': h['Close'].values, 'source': 'yfinance ^IRX (13w T-bill discount yield)'})


def build_rates():
    fred = fetch_fred_dtb3()
    irx = fetch_irx()
    if fred is not None and len(fred) > 1000:
        out = fred
        both = fred.merge(irx, on='date', suffixes=('_fred', '_irx'))
        LOG['rate_check_fred_minus_irx_bp'] = dict(n=len(both), median=float(((both.rate_pct_fred - both.rate_pct_irx) * 100).median()),
                                                   p95_abs=float(((both.rate_pct_fred - both.rate_pct_irx).abs() * 100).quantile(.95)))
    else:
        out = irx
        LOG['rate_source'] = 'FRED DTB3 unreachable (see fred_errors) -> yfinance ^IRX fallback'
    out = out.sort_values('date').reset_index(drop=True)
    out.to_csv(AUX / 'dtb3_daily.csv', index=False, date_format='%Y-%m-%d')
    LOG['rates'] = dict(source=out['source'].iloc[0], n=len(out), first=str(out.date.min().date()), last=str(out.date.max().date()))
    print(f"[aux] rates: {LOG['rates']}", flush=True)


# ---------------------------------------------------------------------------------------------- 价格 / 股息 / 拆股
def split_factor_after(dates: pd.DatetimeIndex, splits: pd.Series) -> np.ndarray:
    """Π_{s > t} ratio_s（拆股当日及之后为 1，之前乘上该次比例）。"""
    f = np.ones(len(dates))
    for d, r in splits.items():
        f[dates < d] *= float(r)
    return f


def build_prices():
    px_rows, div_rows, spl_rows, chk = [], [], [], {}
    for tk in TICKERS:
        t = yf.Ticker(tk)
        h = t.history(start=START, auto_adjust=False, actions=True)
        if h.empty:
            chk[tk] = 'NO DATA'
            continue
        h.index = h.index.tz_localize(None).normalize()
        spl_all = t.splits
        spl_all.index = spl_all.index.tz_localize(None).normalize()
        spl = spl_all[(spl_all.index >= START) & (spl_all > 0)]
        dv = t.dividends
        dv.index = dv.index.tz_localize(None).normalize()
        dv = dv[dv.index >= START]
        f = split_factor_after(h.index, spl)
        df = pd.DataFrame({'date': h.index, 'ticker': tk, 'open': h['Open'].values, 'high': h['High'].values,
                           'low': h['Low'].values, 'close': h['Close'].values, 'adj_close': h['Adj Close'].values,
                           'volume': h['Volume'].values, 'split_factor_after': f})
        for c in ('open', 'high', 'low', 'close'):
            df[c + '_raw'] = df[c] * df['split_factor_after']
        px_rows.append(df)
        fd = split_factor_after(dv.index, spl)
        div_rows.append(pd.DataFrame({'ticker': tk, 'ex_date': dv.index, 'div_yf': dv.values, 'split_factor_after': fd,
                                      'div_raw': dv.values * fd}))
        spl_rows.append(pd.DataFrame({'ticker': tk, 'date': spl.index, 'ratio': spl.values}))
        # 核对：history 的 Dividends / Stock Splits 列与 Ticker.dividends / splits 一致
        hd = h['Dividends'][h['Dividends'] > 0]
        hs = h['Stock Splits'][h['Stock Splits'] > 0]
        chk[tk] = dict(n_days=len(h), first=str(h.index[0].date()), last=str(h.index[-1].date()),
                       n_div=len(dv), div_match=bool(len(hd) == len(dv) and np.allclose(hd.values, dv.reindex(hd.index).values)),
                       splits={str(k.date()): float(v) for k, v in spl.items()},
                       split_match=bool(len(hs) == len(spl)))
        print(f'[aux] {tk}: {chk[tk]}', flush=True)
        time.sleep(0.5)
    px = pd.concat(px_rows, ignore_index=True)
    px.to_csv(AUX / 'prices_unadj.csv', index=False, date_format='%Y-%m-%d', float_format='%.6f')
    pd.concat(div_rows, ignore_index=True).to_csv(AUX / 'dividends.csv', index=False, date_format='%Y-%m-%d', float_format='%.6f')
    spl_df = pd.concat(spl_rows, ignore_index=True) if spl_rows else pd.DataFrame(columns=['ticker', 'date', 'ratio'])
    spl_df.to_csv(AUX / 'splits.csv', index=False, date_format='%Y-%m-%d')
    LOG['prices'] = chk
    # INTC 交叉核对：close_raw vs 项目复权价 / DoltHub parity 现价（B-1 面板）
    intc = px[px.ticker == 'INTC'].set_index('date')
    pc = pd.read_csv(ROOT / 'data' / 'prices_close.csv', index_col=0, parse_dates=True)['INTC']
    both = pd.concat([intc['adj_close'], pc], axis=1, keys=['yf_adj', 'proj']).dropna()
    LOG['intc_adjclose_vs_prices_close_maxrel'] = float((both.yf_adj / both.proj - 1).abs().max())
    pan = pd.read_csv(ROOT / 'data' / 'options' / 'premium_panel_dolthub.csv', usecols=['ticker', 'date', 'spot'])
    pan = pan[pan.ticker == 'INTC'].drop_duplicates('date')
    pan['date'] = pd.to_datetime(pan['date'])
    m = pan.merge(intc[['close_raw']].reset_index(), on='date')
    dev = np.log(m.close_raw / m.spot)
    LOG['intc_closeraw_vs_parity_spot'] = dict(n=len(m), median_logdev=float(dev.median()), p05=float(dev.quantile(.05)),
                                                p95=float(dev.quantile(.95)), share_abs_gt_3pct=float((dev.abs() > 0.03).mean()))
    print(f"[aux] INTC close_raw vs parity spot: {LOG['intc_closeraw_vs_parity_spot']}", flush=True)


# ---------------------------------------------------------------------------------------------- 同业财报日
def timing_of(ts: pd.Timestamp) -> str:
    h = ts.hour + ts.minute / 60
    if h >= 16:
        return 'AMC'
    if h < 9.5:
        return 'BMO'
    return 'DMH'


def build_peer_earnings():
    rows, chk = [], {}
    for tk in PEERS:
        e = None
        for i in range(3):
            try:
                e = yf.Ticker(tk).get_earnings_dates(limit=60)
                break
            except Exception as ex:  # noqa: BLE001
                LOG.setdefault('yf_earn_errors', []).append(f'{tk} attempt {i + 1}: {str(ex)[:120]}')
                time.sleep(3 * (i + 1))
        if e is None or e.empty:
            chk[tk] = 'NO DATA'
            continue
        idx = e.index.tz_convert('America/New_York') if e.index.tz is not None else e.index
        rep = e['Reported EPS'] if 'Reported EPS' in e.columns else pd.Series(np.nan, index=e.index)
        df = pd.DataFrame({'ticker': tk, 'date': idx.tz_localize(None).normalize(),
                           'timing': [timing_of(t) for t in idx],
                           'reported': rep.notna().values})
        # 已发生（≤ 样本末日）的日期视为实际财报日；yfinance 偶有已发生但未填 Reported EPS 的行（如 AVGO 2026-09-02），
        # 只在 source 中标注，不当作估计值
        df['confirmed'] = df['date'] <= LAST_TRADING
        df['source'] = np.where(~df['confirmed'], 'yfinance(estimate, unconfirmed)',
                                np.where(df['reported'], 'yfinance', 'yfinance(past date, EPS missing)'))
        df = df.drop_duplicates('date').sort_values('date')
        df = df[df['date'] >= '2016-01-01']
        rows.append(df[['ticker', 'date', 'timing', 'source', 'confirmed']])
        gaps = df[df.confirmed]['date'].diff().dt.days.dropna()
        chk[tk] = dict(n=int(len(df)), n_confirmed=int(df.confirmed.sum()), first=str(df.date.min().date()),
                       last=str(df.date.max().date()), gap_min=int(gaps.min()) if len(gaps) else None,
                       gap_max=int(gaps.max()) if len(gaps) else None)
        print(f'[aux] earnings {tk}: {chk[tk]}', flush=True)
        time.sleep(1.0)
    out = pd.concat(rows, ignore_index=True)
    LOG['peer_earnings'] = chk
    # DoltHub 姊妹库交叉核对：仅当全局抓取锁空闲（任务要求全局最多 1 个 DoltHub 抓取进程）
    lock_busy = False
    if DOLT_LOCK.exists():
        try:
            pid = int(DOLT_LOCK.read_text().strip() or 0)
            os.kill(pid, 0)
            lock_busy = True
        except (ValueError, ProcessLookupError, PermissionError):
            lock_busy = False
    if lock_busy:
        LOG['dolthub_earnings_crosscheck'] = 'skipped: DoltHub fetch lock held by another process (global single-fetcher rule)'
    else:
        try:
            sys.path.insert(0, str(ROOT / 'src'))
            from data_providers import dolthub_provider as dp  # noqa: E402
            xc = {}
            for tk in PEERS:
                rr = dp._sql(f"SELECT act_symbol, date, `when` FROM earnings_calendar WHERE act_symbol='{tk}' "
                             f"AND date >= '2018-01-01' AND date <= '2026-09-27' ORDER BY date", repo=dp.EARNINGS_REPO)
                dd = pd.to_datetime(pd.DataFrame(rr)['date']) if rr else pd.Series([], dtype='datetime64[ns]')
                mine = out[(out.ticker == tk) & out.confirmed & (out.date >= '2018-01-01')]['date']
                # 同一季度匹配：最近日期差
                diffs = [int(np.min(np.abs((dd - d).dt.days))) if len(dd) else None for d in mine]
                dfs = [x for x in diffs if x is not None]
                xc[tk] = dict(n_yf=int(len(mine)), n_dolt=int(len(dd)), exact=int(sum(1 for x in dfs if x == 0)),
                              within1=int(sum(1 for x in dfs if x <= 1)), max_absdiff=int(max(dfs)) if dfs else None)
            LOG['dolthub_earnings_crosscheck'] = xc
        except Exception as ex:  # noqa: BLE001
            LOG['dolthub_earnings_crosscheck'] = f'failed: {str(ex)[:200]}'
    out.to_csv(AUX / 'earnings_dates_peers.csv', index=False, date_format='%Y-%m-%d')


def main():
    build_rates()
    build_prices()
    build_peer_earnings()
    (AUX / 'fetch_aux_log.json').write_text(json.dumps(LOG, indent=1, default=str, ensure_ascii=False))
    print('[aux] done', flush=True)


if __name__ == '__main__':
    main()
