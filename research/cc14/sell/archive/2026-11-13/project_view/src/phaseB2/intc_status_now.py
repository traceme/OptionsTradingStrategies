#!/usr/bin/env python3
"""
Phase B-2 收尾：INTC 当前状态（只读，不做回测）。
- 信号：research/phaseB/signals_daily.csv 最新 INTC 日（H1 = iv30_pct_252obs ≥ 80；H3 = H1 且 (t, 到期] 内无实时可知财报）。
- 触发阈值：下一决策日要 pct252 ≥ 80 所需的 iv30（窗口 = 截至最新日的 252 个观测，定义同 build_signals.add_percentiles）。
- 预注册顺序模拟在样本末的状态：A_daily_H1/H3.csv 末行 + A_ledger 末笔。
- 参考合约：CBOE 快照 data/options/chains/INTC_2026-09-27.parquet，按 seqsim.ChainCache.candidates 的规则
  （到期 |dte−60| 最小且在 [48,75]，并列取短；行权价最接近 parity 现价 ×1.10，|moneyness−0.10| ≤ 0.03，bid>0 且 ask>0）。
- 下一次财报：seqsim.knowable_next_earnings（实时可知口径）+ data/earnings_dates.csv 原始行。
输出 research/phaseB2/F_intc_status.json；用法：python3 -W ignore src/phaseB2/intc_status_now.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
sys.path.insert(0, str(ROOT / 'src'))
import seqsim as S  # noqa: E402
from data_providers.dolthub_provider import _spot_from_parity  # noqa: E402

OUT = ROOT / 'research' / 'phaseB2'
CHAIN = ROOT / 'data' / 'options' / 'chains' / 'INTC_2026-09-27.parquet'
X, TOL, TARGET, LO, HI = 0.10, 0.03, 60, 48, 75


def main():
    sig = pd.read_csv(ROOT / 'research' / 'phaseB' / 'signals_daily.csv', parse_dates=['date'])
    g = sig[sig.ticker == 'INTC'].sort_values('date').reset_index(drop=True)
    last = g.iloc[-1]
    t = last['date']
    h1 = bool(last['iv30_pct_252obs'] >= 80)

    # 下一决策日的 pct252 ≥ 80 阈值：窗口 = 最近 252 个 iv30 观测（含最新日）
    prior = np.sort(g['iv30'].dropna().to_numpy()[-252:])
    need = int(np.ceil(0.8 * len(prior)))           # 需要至少 need 个观测严格小于新值
    iv_thr = float(prior[need - 1])                 # 新值须 > 第 need 小的观测
    last_trig = g.loc[g['iv30_pct_252obs'] >= 80, 'date'].max()

    # 实时可知的下一次财报
    E, T = S.load_earnings('INTC'), S.load_earnings_timing('INTC')
    ne, kind, tg = S.knowable_next_earnings('INTC', t, return_timing=True)
    ed = pd.read_csv(ROOT / 'data' / 'earnings_dates.csv')
    raw_next = ed[(ed.ticker == 'INTC') & (pd.to_datetime(ed.date) > t)].head(1).to_dict('records')

    # 参考合约（CBOE 快照；即使未触发也列出，只作参考）
    c = pd.read_parquet(CHAIN)
    qdate = pd.Timestamp(str(c['quote_time'].iloc[0])[:10])
    spot_par = _spot_from_parity(c)
    calls = c[c.option_type == 'C'].copy()
    calls['expiry'] = pd.to_datetime(calls['expiry'])
    ref = {}
    for base_name, base in [('asof_signal_date', t), ('next_trading_day', pd.Timestamp('2026-09-28'))]:
        calls['dte'] = (calls['expiry'] - base).dt.days
        ex = calls[['expiry', 'dte']].drop_duplicates()
        ex = ex[(ex.dte >= LO) & (ex.dte <= HI)].copy()
        if ex.empty:
            ref[base_name] = None
            continue
        ex['gap'] = (ex.dte - TARGET).abs()
        e = ex.sort_values(['gap', 'dte']).iloc[0]
        cc = calls[calls.expiry == e.expiry].copy()
        cc['kgap'] = (cc.strike - spot_par * (1 + X)).abs()
        r = cc.sort_values(['kgap', 'strike']).iloc[0]
        mny = r.strike / spot_par - 1
        in_win = S.event_in_window(ne, tg, np.datetime64(base.date(), 'D'), np.datetime64(e.expiry.date(), 'D'))
        ref[base_name] = dict(expiry=str(e.expiry.date()), dte=int(e.dte), strike=float(r.strike),
                              bid=float(r.bid), ask=float(r.ask), mid=float((r.bid + r.ask) / 2),
                              iv=float(r.implied_volatility), delta=float(r.delta), oi=float(r.open_interest),
                              moneyness_parity=float(mny), valid=bool(abs(mny - X) <= TOL and r.bid > 0 and r.ask > 0),
                              bid_over_spot=float(r.bid / spot_par), bid_over_close=float(r.bid / last['close_adj']),
                              earnings_in_window=bool(in_win))

    # 预注册顺序模拟在样本末的状态
    state = {}
    for sp in ['H1', 'H3']:
        d = pd.read_csv(OUT / f'A_daily_{sp}.csv').iloc[-1]
        L = pd.read_csv(OUT / f'A_ledger_{sp}.csv').iloc[-1]
        state[sp] = dict(date=d['date'], state=d['state'], W=float(d['W']), last_open=L['open_date'],
                         last_K=float(L['strike']), settle=L['settle_date'], close_exp=float(L['close_exp']),
                         assigned=int(L['assigned']), reentry=None if pd.isna(L['reentry_date']) else L['reentry_date'],
                         cash_wait_days=None if pd.isna(L['cash_wait_days']) else int(L['cash_wait_days']))

    h3 = h1 and not bool(ref['asof_signal_date'] and ref['asof_signal_date']['earnings_in_window'])
    out = dict(
        signal_date=str(t.date()), close=float(last['close_adj']), spot_parity_signal=float(last['spot_parity']),
        iv30=float(last['iv30']), iv30_pct_252obs=float(last['iv30_pct_252obs']),
        iv_over_rv63=float(last['iv_over_rv63']), H1_trigger=h1, H3_trigger=h3,
        iv30_needed_next_day_for_pct80=iv_thr, last_H1_trigger_date=str(last_trig.date()),
        next_earnings_knowable=str(ne), next_earnings_kind=kind, next_earnings_timing=tg,
        next_earnings_raw=raw_next,
        snapshot=dict(file=str(CHAIN.name), quote_date=str(qdate.date()), underlying_price=float(c['underlying_price'].iloc[0]),
                      spot_parity=float(spot_par)),
        reference_contract_H1=ref, seqsim_end_state=state,
    )
    (OUT / 'F_intc_status.json').write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == '__main__':
    main()
