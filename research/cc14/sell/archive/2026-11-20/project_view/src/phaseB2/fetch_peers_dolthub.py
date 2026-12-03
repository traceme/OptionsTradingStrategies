#!/usr/bin/env python3
"""
Phase B-2 / 任务 C：预注册同业的 DoltHub 抓取（post-no-preference/options，CC BY-SA 4.0）。

同业（PREREGISTRATION.md §4，不替换）：AMD QCOM TXN AVGO MRVL AMAT LRCX KLAC ADI MCHP ON NXPI

步骤（均为单进程、经 dolthub_provider._sql 节流 ≤1 请求/秒、deadline/网络错误指数退避重试）
  --check     某个近期与早期日期上点查 volatility_history / option_chain 是否有该代码
  --volhist   volatility_history 全历史：WHERE act_symbol IN (12) AND date > last ORDER BY date,act_symbol LIMIT 1000
              键集分页（满页时丢弃最后一个可能不完整的日期、从上一完整日期继续）。
              -> raw/dolthub/volatility_history_peers_raw.csv（原始行）
              -> raw/dolthub/volatility_history_<T>.csv（与既有 INTC 文件同格式：date=交易日, iv_30d, hv_30d, ..., source_date）
  --chains    决策日链：每只 2020-01-01 起按 ISO 周取"首个有 volatility_history 记录的交易日"（同一交易日多戳取最早戳，
              与 build_premium_panel.list_chain_files 一致），链文件以原始戳命名。
              同一戳上需要的多只代码合并为一个查询：WHERE date=戳 AND act_symbol IN (...) ORDER BY 全主键 LIMIT 1000 OFFSET k
              （单日结果集 ≤ 数千行，OFFSET 在单日内确定性分页）。某日全部分页取完才落盘 -> 断点续传安全。
              有 volatility_history 但链为空的 (T, 戳) 写仅表头文件，避免重复请求。
              -> raw/dolthub/option_chain/<T>/<stamp>.csv（列同既有布局）
              进度 -> raw/dolthub/peers_progress.json
用法：python3 -W ignore src/phaseB2/fetch_peers_dolthub.py --check --volhist --chains

OPT-04（2026-09-28）：raw/dolthub/ 已冻结（research/manifests/inputs_2026-09-28.json）并由 _COMPLETE.json 封存；
树里有 _COMPLETE.json 时拒绝运行（退出码 3），加 --force 才继续。运行开始写 _IN_PROGRESS_fetch_peers_dolthub.json，
正常结束时原子写 _COMPLETE.json（有戳永久失败或被 --max-requests 截断时 status=partial，freeze 不接受）；
异常退出则保留 _IN_PROGRESS，freeze 拒绝。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from data_providers import dolthub_provider as dp  # noqa: E402
import io_guard  # noqa: E402

PEERS = ['AMD', 'QCOM', 'TXN', 'AVGO', 'MRVL', 'AMAT', 'LRCX', 'KLAC', 'ADI', 'MCHP', 'ON', 'NXPI']
RAW = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub'
CHAIN_DIR = RAW / 'option_chain'
PROGRESS = RAW / 'peers_progress.json'
LOCK = RAW / 'peers_fetch.lock'
DECISION_START = '2020-01-01'
CHAIN_COLS = ['ticker', 'expiry', 'strike', 'option_type', 'bid', 'ask', 'implied_volatility', 'delta', 'gamma', 'vega', 'theta']
BACKOFF = [10, 20, 40, 80, 160, 300]

STATE = {'started': time.strftime('%Y-%m-%d %H:%M:%S'), 'n_requests': 0, 'n_retries': 0, 'errors': []}


def save_progress(**kw):
    STATE.update(kw)
    STATE['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
    tmp = PROGRESS.with_suffix('.tmp')
    tmp.write_text(json.dumps(STATE, indent=1, default=str))
    os.replace(tmp, PROGRESS)


def q(sql: str) -> list[dict]:
    """_sql (节流 1 s) + 退避重试。"""
    for i, wait in enumerate([0] + BACKOFF):
        if wait:
            STATE['n_retries'] += 1
            time.sleep(wait)
        try:
            STATE['n_requests'] += 1
            return dp._sql(sql, timeout=90, retries=0)
        except (RuntimeError, requests.RequestException, ValueError) as e:
            msg = str(e)[:200]
            print(f'[peers] attempt {i+1} failed: {msg}', file=sys.stderr, flush=True)
            if i == len(BACKOFF):
                STATE['errors'].append({'sql': sql[:160], 'err': msg, 't': time.strftime('%H:%M:%S')})
                raise
    raise RuntimeError('unreachable')


def acquire_lock():
    if LOCK.exists():
        pid = int(LOCK.read_text().strip() or 0)
        try:
            os.kill(pid, 0)
            sys.exit(f'another peers fetch process is running (pid {pid})')
        except (OSError, ValueError):
            pass
    LOCK.write_text(str(os.getpid()))


def ins(ts):
    return ','.join(f"'{t}'" for t in ts)


# ------------------------------------------------------------------ check
def check():
    out = {}
    for d in ['2026-09-25', '2023-06-02', '2020-01-06']:
        vh = {r['act_symbol'] for r in q(f"SELECT act_symbol FROM volatility_history WHERE date='{d}' AND act_symbol IN ({ins(PEERS)})")}
        oc = {r['act_symbol']: int(r['n']) for r in q(f"SELECT act_symbol, COUNT(*) n FROM option_chain WHERE date='{d}' "
                                                         f"AND act_symbol IN ({ins(PEERS)}) GROUP BY act_symbol")}
        out[d] = {t: {'volatility_history': t in vh, 'option_chain_rows': oc.get(t, 0)} for t in PEERS}
        print(d, {t: (int(v['volatility_history']), v['option_chain_rows']) for t, v in out[d].items()}, flush=True)
    save_progress(check=out)
    return out


def aliases():
    """MRVL/ON/NXPI 早期无记录：检查同日是否以其他代码形式存在（前缀匹配，date 为主键前缀，单日扫描）。"""
    out = {}
    for d in ['2020-01-06', '2021-01-04', '2023-06-02']:
        r = q(f"SELECT act_symbol FROM volatility_history WHERE date='{d}' AND (act_symbol LIKE 'MRV%' OR act_symbol LIKE 'ON%' "
              f"OR act_symbol LIKE 'NXP%' OR act_symbol LIKE 'MVL%')")
        out[d] = sorted(x['act_symbol'] for x in r)
        print(d, out[d], flush=True)
    save_progress(aliases=out)
    return out


# ------------------------------------------------------------------ volatility_history
def volhist():
    """日期窗分页：每页 date ∈ (last, last+WIN]（WIN=10 日历日，单页 ≈8 s；60 日窗实测 49 s 接近服务端 deadline）。
    不带日期上界的 `date > last ... LIMIT 1000` 在服务端超时（实测，2026-09-27），故加窗。满页时报错而不静默截断。"""
    WIN = 10
    rows = []
    lo, end = pd.Timestamp('2018-12-31'), pd.Timestamp('2026-09-30')
    while lo < end:
        hi = lo + pd.Timedelta(days=WIN)
        batch = q(f"SELECT * FROM volatility_history WHERE date > '{lo:%Y-%m-%d}' AND date <= '{hi:%Y-%m-%d}' "
                  f"AND act_symbol IN ({ins(PEERS)}) ORDER BY date, act_symbol LIMIT {dp.MAX_ROWS_PER_CALL}")
        if len(batch) >= dp.MAX_ROWS_PER_CALL:
            raise RuntimeError(f'full page in window {lo:%Y-%m-%d}..{hi:%Y-%m-%d}; shrink WIN')
        rows.extend(batch)
        lo = hi
        print(f'[peers] volhist rows={len(rows)} through {hi:%Y-%m-%d} (+{len(batch)})', flush=True)
        save_progress(phase='volhist', volhist_rows=len(rows), volhist_last=f'{hi:%Y-%m-%d}')
    raw = pd.DataFrame(rows)
    assert not raw.duplicated(['date', 'act_symbol']).any()
    raw.to_csv(RAW / 'volatility_history_peers_raw.csv', index=False)
    num = ['hv_current', 'hv_week_ago', 'hv_month_ago', 'hv_year_high', 'hv_year_low',
           'iv_current', 'iv_week_ago', 'iv_month_ago', 'iv_year_high', 'iv_year_low']
    for c in num:
        raw[c] = pd.to_numeric(raw[c], errors='coerce')
    summ = {}
    for t in PEERS:
        df = raw[raw['act_symbol'] == t]
        out = pd.DataFrame({
            'date': df['date'].map(dp.to_trading_date), 'ticker': t,
            'iv_30d': df['iv_current'], 'hv_30d': df['hv_current'],
            'iv_week_ago': df['iv_week_ago'], 'iv_month_ago': df['iv_month_ago'],
            'iv_year_high': df['iv_year_high'], 'iv_year_low': df['iv_year_low'],
            'hv_week_ago': df['hv_week_ago'], 'hv_month_ago': df['hv_month_ago'],
            'source_date': df['date'], 'source': 'dolthub'})
        out = out.sort_values(['date', 'source_date']).drop_duplicates('date', keep='last').reset_index(drop=True)
        out.to_csv(RAW / f'volatility_history_{t}.csv', index=False)
        summ[t] = {'rows_raw': int(len(df)), 'rows': int(len(out)),
                   'first': out['date'].min() if len(out) else None, 'last': out['date'].max() if len(out) else None}
        print(f'[peers] volatility_history {t}: {summ[t]}', flush=True)
    save_progress(phase='volhist_done', volhist=summ)
    return summ


# ------------------------------------------------------------------ decision days
def decision_stamps(t: str, which: str = 'first') -> list[str]:
    """2020-01 起每 ISO 周首个（which='first'，预注册口径）或最后一个（which='last'，补充样本）
    有 volatility_history 记录的交易日 -> 其最早原始戳。'last' 中与 'first' 同日的周不重复列出。
    补充原因：供应商每日只存 3 个到期日，周一最长到期常 <48 日（INTC 周一 60 天命中 45%，周五 99.7%）。"""
    fp = RAW / 'volatility_history_peers_raw.csv'
    raw = pd.read_csv(fp, usecols=['date', 'act_symbol', 'iv_current'], dtype={'date': str})
    raw = raw[(raw['act_symbol'] == t)]
    if raw.empty:
        return []
    d = pd.DataFrame({'stamp': raw['date']})
    d['tdate'] = pd.to_datetime(d['stamp'].map(dp.to_trading_date))
    d = d[d['tdate'] >= pd.Timestamp(DECISION_START)].sort_values(['tdate', 'stamp'])
    d = d.drop_duplicates('tdate', keep='first')
    iso = d['tdate'].dt.isocalendar()
    d['wk'] = iso['year'].astype(str) + '-' + iso['week'].astype(str).str.zfill(2)
    first = d.drop_duplicates('wk', keep='first')['stamp']
    if which == 'first':
        return first.tolist()
    last = d.drop_duplicates('wk', keep='last')['stamp']
    return [x for x in last.tolist() if x not in set(first)]


def to_layout(g: pd.DataFrame, t: str) -> pd.DataFrame:
    if g.empty:
        return pd.DataFrame(columns=CHAIN_COLS)
    return pd.DataFrame({
        'ticker': t, 'expiry': g['expiration'].astype(str),
        'strike': pd.to_numeric(g['strike']), 'option_type': g['call_put'].map({'Call': 'C', 'Put': 'P'}),
        'bid': pd.to_numeric(g['bid']), 'ask': pd.to_numeric(g['ask']),
        'implied_volatility': pd.to_numeric(g['vol']).replace(0, np.nan),
        'delta': pd.to_numeric(g['delta']), 'gamma': pd.to_numeric(g['gamma']),
        'vega': pd.to_numeric(g['vega']), 'theta': pd.to_numeric(g['theta'])})[CHAIN_COLS]


def chains(max_requests: int | None = None, which: str = 'first'):
    need: dict[str, list[str]] = {}
    per_t = {}
    for t in PEERS:
        st = decision_stamps(t, which)
        (CHAIN_DIR / t).mkdir(parents=True, exist_ok=True)
        todo = [s for s in st if not (CHAIN_DIR / t / f'{s}.csv').exists()]
        per_t[t] = {'decision_days': len(st), 'todo_at_start': len(todo)}
        for s in todo:
            need.setdefault(s, []).append(t)
    stamps = sorted(need)
    print(f'[peers] chains: {len(stamps)} stamps to fetch; per ticker {per_t}', flush=True)
    save_progress(phase=f'chains_{which}', **{f'chains_per_ticker_{which}': per_t}, chain_stamps_total=len(stamps), chain_stamps_done=0)
    n0 = STATE['n_requests']
    t0 = time.time()
    n_failed, stopped = 0, False
    for i, s in enumerate(stamps):
        if max_requests is not None and STATE['n_requests'] - n0 >= max_requests:
            print('[peers] max_requests reached (resumable)', flush=True)
            stopped = True
            break
        tks = need[s]
        rows, off = [], 0
        try:
            while True:
                b = q(f"SELECT act_symbol,expiration,strike,call_put,bid,ask,vol,delta,gamma,theta,vega FROM option_chain "
                      f"WHERE date='{s}' AND act_symbol IN ({ins(tks)}) "
                      f"ORDER BY act_symbol,expiration,strike,call_put LIMIT {dp.MAX_ROWS_PER_CALL} OFFSET {off}")
                rows.extend(b)
                if len(b) < dp.MAX_ROWS_PER_CALL:
                    break
                off += dp.MAX_ROWS_PER_CALL
        except Exception as e:  # 全部退避失败：跳过该戳，下次运行重试
            print(f'[peers] stamp {s} failed permanently this run: {e}', file=sys.stderr, flush=True)
            n_failed += 1
            continue
        df = pd.DataFrame(rows)
        if not df.empty:
            assert not df.duplicated(['act_symbol', 'expiration', 'strike', 'call_put']).any(), s
        for t in tks:
            g = df[df['act_symbol'] == t] if not df.empty else df
            to_layout(g, t).to_csv(CHAIN_DIR / t / f'{s}.csv', index=False)
        if (i + 1) % 10 == 0 or i == len(stamps) - 1:
            el = time.time() - t0
            print(f'[peers] {i+1}/{len(stamps)} stamps  last={s} rows={len(rows)} reqs={STATE["n_requests"]} '
                  f'{el/(i+1):.1f}s/stamp', flush=True)
            save_progress(chain_stamps_done=i + 1, chain_last_stamp=s)
    done = {t: len([s for s in decision_stamps(t, which) if (CHAIN_DIR / t / f'{s}.csv').exists()]) for t in PEERS}
    save_progress(phase=f'chains_{which}_done', **{f'chain_files_present_{which}': done})
    print(f'[peers] chain files present per ticker: {done}', flush=True)
    return n_failed == 0 and not stopped


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--volhist', action='store_true')
    ap.add_argument('--chains', action='store_true')
    ap.add_argument('--aliases', action='store_true')
    ap.add_argument('--which', default='first', choices=['first', 'last'])
    ap.add_argument('--max-requests', type=int, default=None)
    ap.add_argument('--force', action='store_true', help='OPT-04: write into the sealed/frozen raw/dolthub tree')
    a = ap.parse_args()
    io_guard.refuse_if_sealed(RAW, a.force, __file__)  # 在加锁、任何请求之前
    acquire_lock()
    io_guard.begin_collection(RAW, 'fetch_peers_dolthub')
    status = 'complete'
    try:
        if PROGRESS.exists():
            try:
                old = json.loads(PROGRESS.read_text())
                STATE['history'] = old.get('history', []) + [{k: old.get(k) for k in ('started', 'updated', 'phase', 'n_requests')}]
                for k in ('check', 'volhist', 'chains_per_ticker', 'chain_files_present', 'aliases', 'chains_per_ticker_first', 'chain_files_present_first', 'chains_per_ticker_last', 'chain_files_present_last'):
                    if k in old:
                        STATE[k] = old[k]
            except Exception:
                pass
        if a.check:
            check()
        if a.aliases:
            aliases()
        if a.volhist:
            volhist()
        if a.chains and not chains(a.max_requests, a.which):
            status = 'partial'
        io_guard.finish_collection(RAW, 'fetch_peers_dolthub', status,
                                   extra={'run': {k: getattr(a, k) for k in ('check', 'aliases', 'volhist', 'chains', 'which')}})
    finally:
        LOCK.unlink(missing_ok=True)
