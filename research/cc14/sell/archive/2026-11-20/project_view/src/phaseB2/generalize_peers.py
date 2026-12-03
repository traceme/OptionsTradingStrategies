#!/usr/bin/env python3
"""
Phase B-2 / 任务 E：外推检验 C4（预注册 §4）——H1 原样应用于预注册同业，用已核查的顺序模拟器 seqsim。

口径（预注册 §3/§4；偏离见 DEVIATIONS.md 任务 E 段）
  * 规格：H1（主，pct252≥80，x=10%，60d[48,75]，R0）、H2（次，pct252≥90，x=8%，60d，R0）、
    U（无条件对照：每个 HOLD 决策日都卖，x/期限/R0 同 H1）。
  * 决策日：主口径 = 预注册"每周首个有报价日"（premium_panel_peers.csv 的 sample=week_first）；
    敏感性 = 周首日 ∪ 周末日（等价于"周首日可开则开，否则同周最后一日"，C-D3）。
  * 盯市：主口径 = BS(iv30)（预注册 §4 对同业的规定；开仓当日按成交时 mid 记初值，E-D1），iv30 = 供应商 iv_current
    （signals_peers.csv），无记录日前值填充；敏感性 = seqsim 默认（链上同合约有报价时用 mid）。
  * 行权判定用未复权（成交口径）收盘，拆股日股数 ×ratio、K ÷ratio；股息、利息、成本同 INTC（seqsim 原样）。
  * 起点 = 该股 iv30_pct_252obs 首次可得日，终点 2026-09-25，末日未平仓/未买回按盯市/现金计入。
  * C4：可检验同业中 H1 累计超额 > 0 的比例 ≥ 1/2，且中位数 > 0。
  * INTC 对照：同一模拟器，H1 逐链日（预注册 INTC 口径，= 任务 A）vs 周首日 / 周第二个记录日 / 周末日 / 周首∪周末。

输出 research/phaseB2/
  E_peers_summary.csv        全部运行（ticker × 规格 × 决策日口径 × 盯市口径 × 窗口）的汇总
  E_peers_ledger.csv         全部运行的逐笔交易
  E_peers_yearly_decomp.csv  H1 主口径按年超额分解（% V0，Σ分量 = 当年 Δ超额，断言）
  E_intc_sampling.csv        INTC 逐日 vs 周抽样
  E_peers.md                 报告
  DEVIATIONS.md              追加/替换"任务 E"段
用法：python3 -W ignore src/phaseB2/generalize_peers.py
"""
from __future__ import annotations

import hashlib
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
import seqsim as S  # noqa: E402

OUT = ROOT / 'research' / 'phaseB2'
RAW = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub'
PEERS = ['AMD', 'QCOM', 'TXN', 'AVGO', 'MRVL', 'AMAT', 'LRCX', 'KLAC', 'ADI', 'MCHP', 'ON', 'NXPI']
END = '2026-09-25'
COMMON_START = '2022-11-30'          # 全部 11 只同业都有 pct252 的最早日（ON）
PREREG_SHA = '8ed58644bbf5b65da436229b23f1d4f2ad3d36ec2cd534fa615be0ec37b73099'
INTC_H1_A = -34.266004594242695      # 任务 A 已核查的 INTC H1 累计超额（% V0）


def always(sig: pd.DataFrame) -> pd.Series:
    return pd.Series(True, index=sig.index)


SPECS = {
    'H1': dict(),
    'H2': dict(threshold=90, x=0.08),
    'U': dict(trigger=always),
    'H1-R1': dict(rule='R1'),            # 诊断：被行权当日收盘立即买回（INTC 的预注册对照规格），区分"卖 call"与"R0 等待"
    'U-R1': dict(trigger=always, rule='R1'),
}
MAIN_SPECS = ('H1', 'H2', 'U')
DIAG_SPECS = ('H1-R1', 'U-R1')


class BSOnlyChain:
    """把链的同合约报价查询关掉：seqsim 的逐日盯市与提前行权判定只用 BS(iv30)。开仓选约（candidates）不变。"""

    def __init__(self, chain):
        self._chain = chain

    def __getattr__(self, name):
        return getattr(self._chain, name)

    def quote(self, *a, **k):
        return None


def run(tk, data, spec_name, dec, start, mtm, sampling, window):
    sp = S.Spec(spec_name, decision_days=dec, **SPECS[spec_name])
    d = replace(data, chain=BSOnlyChain(data.chain)) if mtm == 'bs' else data
    r = S.simulate(tk, sp, d, S.Cfg(start=str(pd.Timestamp(start).date()), end=END))
    sm = dict(r['summary'])
    L = r['ledger']
    sm.update(ticker=tk, sampling=sampling, mtm=mtm, window=window, start=pd.Timestamp(start).date(),
              n_decision_days=int(((dec >= pd.Timestamp(start)) & (dec <= pd.Timestamp(END))).sum()) if dec is not None else np.nan,
              worst_logw=float(L['log_w'].min()) if len(L) else np.nan,
              sum_logw_ex_worst=float(L['log_w'].sum() - L['log_w'].min()) if len(L) else np.nan,
              n_pos_trades=int((L['log_w'] > 0).sum()) if len(L) else 0,
              worst_open=L.loc[L['log_w'].idxmin(), 'open_date'].date() if len(L) else None,
              end_wait_K=np.nan)
    if len(L) and sm['end_state'] == 'CASH_WAIT':
        sm['end_wait_K'] = float(L.iloc[-1]['strike'])
    for k in ('skip', 'mtm_methods'):
        sm[k] = str(sm[k])
    if len(L):
        L = L.assign(ticker=tk, spec=spec_name, sampling=sampling, mtm=mtm, window=window)
    return sm, L, r['daily']


def week_days(dates: pd.DatetimeIndex, which: str) -> pd.DatetimeIndex:
    """每个 ISO 周内（按记录日）取第一个 / 第二个 / 最后一个。"""
    d = pd.Series(pd.DatetimeIndex(dates).sort_values().unique())
    iso = d.dt.isocalendar()
    wk = iso['year'].astype(str) + '-' + iso['week'].astype(str).str.zfill(2)
    g = d.groupby(wk.values)
    if which == 'first':
        out = g.min()
    elif which == 'last':
        out = g.max()
    else:
        out = g.apply(lambda s: s.iloc[1] if len(s) > 1 else pd.NaT).dropna()
    return pd.DatetimeIndex(out.values).sort_values()


def dd_at(m: dict, d: pd.Timestamp) -> float:
    """开仓日收盘相对此前 252 个交易日最高收盘的回撤（成交口径价格先按拆股还原到同一尺度）。"""
    px = m['px_all'].copy()
    for sd, r in m['splits_all'].items():
        px[px.index < sd] = px[px.index < sd] / r
    w = px[:d].tail(252)
    return float(w.iloc[-1] / w.max() - 1)


def f(v, nd=2, sign=True):
    if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)):
        return '—'
    return f'{v:+.{nd}f}' if sign else f'{v:.{nd}f}'


def c4(vals: pd.Series) -> dict:
    v = vals.dropna()
    share = float((v > 0).mean())
    med = float(v.median())
    return dict(n=len(v), n_pos=int((v > 0).sum()), share=share, median=med, pass_=bool(share >= 0.5 and med > 0))


def main():
    assert hashlib.sha256((OUT / 'PREREGISTRATION.md').read_bytes()).hexdigest() == PREREG_SHA, '预注册文件被改动'
    sig_all = pd.read_csv(OUT / 'signals_peers.csv', parse_dates=['date'])
    pan = pd.read_csv(ROOT / 'data' / 'options' / 'premium_panel_peers.csv', parse_dates=['date'])

    rows, ledgers, yd, avail, missing, meta = [], [], [], [], [], {}
    for tk in PEERS:
        s = sig_all[sig_all.ticker == tk].set_index('date').sort_index()
        if s['iv30_pct_252obs'].notna().sum() == 0:
            missing.append(tk)
            continue
        avail.append(tk)
        start = s['iv30_pct_252obs'].first_valid_index()
        data = S.load_data(tk, signals=s, iv30=s['iv30'])
        wf = pd.DatetimeIndex(pan[(pan.ticker == tk) & (pan['sample'] == 'week_first')]['date'].unique()).sort_values()
        wl = pd.DatetimeIndex(pan[(pan.ticker == tk) & (pan['sample'] == 'week_last')]['date'].unique()).sort_values()
        assert wf.isin(data.cal).all() and wl.isin(data.cal).all()
        wfl = wf.union(wl)
        inwin = (data.cal >= start) & (data.cal <= pd.Timestamp(END))
        px = pd.Series(data.close, index=data.cal)[inwin]
        meta[tk] = dict(start=start.date(), wf_in_chain=int(wf.isin(data.chain.dates).sum()), n_wf=len(wf),
                        px_all=pd.Series(data.close, index=data.cal), splits_all=data.splits,
                        px_start=float(px.iloc[0]), px_end=float(px.iloc[-1]), splits=[k.date() for k in data.splits if start <= k],
                        px_mult=float(px.iloc[-1] / px.iloc[0] * np.prod([r for k, r in data.splits.items() if start < k <= pd.Timestamp(END)] or [1.0])))
        for spn in DIAG_SPECS:
            sm, L, _ = run(tk, data, spn, wf, start, 'bs', 'week_first', 'own')
            rows.append(sm)
            ledgers.append(L)
        for spn in MAIN_SPECS:
            for sampling, dec in (('week_first', wf), ('week_first_or_last', wfl)):
                for mtm in ('bs', 'mid'):
                    sm, L, daily = run(tk, data, spn, dec, start, mtm, sampling, 'own')
                    rows.append(sm)
                    ledgers.append(L)
                    if spn == 'H1' and sampling == 'week_first' and mtm == 'bs':
                        y = S.yearly_decomposition(daily)
                        y.insert(0, 'ticker', tk)
                        yd.append(y.reset_index().rename(columns={'index': 'year'}))
        # 共同窗口敏感性（全部同业自 2022-11-30 起）
        for spn in ('H1', 'U'):
            sm, L, _ = run(tk, data, spn, wf, max(start, pd.Timestamp(COMMON_START)), 'bs', 'week_first', 'common_2022-11-30')
            rows.append(sm)
            ledgers.append(L)
        print(f'[E] {tk}: start {start.date()} done', flush=True)
    assert missing == ['MRVL'], missing

    # ------------------------------------------------------------------ INTC：逐日 vs 周抽样
    di = S.load_data('INTC')
    vh = pd.read_csv(RAW / 'volatility_history_INTC.csv', parse_dates=['date'])
    vd = pd.DatetimeIndex(vh.loc[vh['date'] >= '2020-01-01', 'date'])
    i_first, i_second, i_last = week_days(vd, 'first'), week_days(vd, 'second'), week_days(vd, 'last')
    intc_sets = [('daily', None), ('week_first', i_first), ('week_second', i_second), ('week_last', i_last),
                 ('week_first_or_last', i_first.union(i_last))]
    irows = []
    for spn in ('H1', 'H2', 'U', 'H1-R1'):
        for sampling, dec in intc_sets:
            for mtm in ('mid', 'bs'):
                if spn != 'H1' and (mtm == 'bs' or sampling in ('week_second', 'week_last')):
                    continue
                if spn == 'H1-R1' and sampling not in ('daily', 'week_first'):
                    continue
                sm, L, _ = run('INTC', di, spn, dec, '2020-02-05', mtm, sampling, 'own')
                if sampling == 'daily':
                    sm['n_decision_days'] = int(((di.chain.dates >= '2020-02-05') & (di.chain.dates <= END)).sum())
                irows.append(sm)
                ledgers.append(L)
    idf = pd.DataFrame(irows)
    base = idf[(idf.spec == 'H1') & (idf.sampling == 'daily') & (idf.mtm == 'mid')].iloc[0]
    assert abs(base['cum_excess_pct'] - INTC_H1_A) < 1e-9, f'INTC H1 未复现任务 A：{base["cum_excess_pct"]}'
    i_cov = dict(first=int(i_first[(i_first >= '2020-02-05') & (i_first <= END)].isin(di.chain.dates).sum()),
                 n_first=int(((i_first >= '2020-02-05') & (i_first <= END)).sum()))

    # ------------------------------------------------------------------ 保存
    cols_front = ['ticker', 'spec', 'sampling', 'mtm', 'window', 'start', 'n_decision_days', 'n_trades', 'n_assigned', 'n_early_ex',
                  'n_pos_trades', 'cum_excess_pct', 'ann_excess_pct', 'W_T', 'excess_2025seg_pct', 'excess_2025seg_W_change_pct',
                  'p_boot_pos', 'worst_logw', 'worst_open', 'sum_logw_ex_worst', 'end_state', 'end_wait_K', 'max_cash_wait_days',
                  'nav_slice_T_pct', 'nav_hold_T_pct', 'years']
    summ = pd.DataFrame(rows)
    summ = summ[cols_front + [c for c in summ.columns if c not in cols_front]]
    summ.to_csv(OUT / 'E_peers_summary.csv', index=False, float_format='%.6f')
    idf = idf[cols_front + [c for c in idf.columns if c not in cols_front]]
    idf.to_csv(OUT / 'E_intc_sampling.csv', index=False, float_format='%.6f')
    led = pd.concat([x for x in ledgers if len(x)], ignore_index=True)
    lead = ['ticker', 'spec', 'sampling', 'mtm', 'window']
    led[lead + [c for c in led.columns if c not in lead]].to_csv(OUT / 'E_peers_ledger.csv', index=False,
                                                                  date_format='%Y-%m-%d', float_format='%.6f')
    ydf = pd.concat(yd, ignore_index=True)
    ydf.to_csv(OUT / 'E_peers_yearly_decomp.csv', index=False, float_format='%.4f')


    # ------------------------------------------------------------------ 与任务 A 逐项对账（INTC 逐链日）
    A = pd.read_csv(OUT / 'A_summary.csv').set_index('spec')
    for spn in ('H1', 'H1-R1', 'H2'):
        v = idf[(idf.spec == spn) & (idf.sampling == 'daily') & (idf.mtm == 'mid')].iloc[0]
        assert abs(v['cum_excess_pct'] - A.loc[spn, 'cum_excess_pct']) < 1e-6 and v['n_trades'] == A.loc[spn, 'n_trades'], spn

    # ------------------------------------------------------------------ C4 与对照
    own = summ[summ.window == 'own']
    com = summ[summ.window == 'common_2022-11-30']

    def P(spn, samp='week_first', mtm='bs', w=None):
        w = own if w is None else w
        return w[(w.spec == spn) & (w.sampling == samp) & (w.mtm == mtm)].set_index('ticker').reindex(avail)

    h1, h2, u, h1r1, ur1 = P('H1'), P('H2'), P('U'), P('H1-R1'), P('U-R1')
    h1wfl, uwfl = P('H1', 'week_first_or_last'), P('U', 'week_first_or_last')
    main_c4 = c4(h1['cum_excess_pct'])
    sens = [
        ('H1 周首日，BS 盯市（**C4 主口径**）', h1, True),
        ('H1 周首∪周末日，BS', h1wfl, True),
        ('H1 周首日，链上 mid 优先', P('H1', 'week_first', 'mid'), True),
        ('H1 周首∪周末日，mid 优先', P('H1', 'week_first_or_last', 'mid'), True),
        ('H1 共同窗口 2022-11-30 起（周首日，BS）', P('H1', w=com), True),
        ('H1 只看 9 只全窗口同业（2020-02-05 起）', h1.drop(['ON', 'NXPI']), True),
        ('H2 周首日，BS（次假设）', h2, False),
        ('H2 周首∪周末日，BS', P('H2', 'week_first_or_last'), False),
        ('U 无条件，周首日，BS', u, False),
        ('U 无条件，周首∪周末日，BS', uwfl, False),
        ('U 共同窗口 2022-11-30 起', P('U', w=com), False),
        ('H1-R1 周首日，BS（诊断：被行权当日买回）', h1r1, False),
        ('U-R1 周首日，BS（诊断）', ur1, False),
    ]
    sens_rows = []
    for k, df, is_h1 in sens:
        c = c4(df['cum_excess_pct'])
        sens_rows.append(dict(item=k.replace('**', ''), is_h1=is_h1, n=c['n'], n_pos=c['n_pos'], share=c['share'], median=c['median'],
                              ann_median=float(df['ann_excess_pct'].median()), W_median=float(df['W_T'].median()),
                              trades_median=float(df['n_trades'].median()), pass_c4_rule=c['pass_'], _label=k))
    sens_df = pd.DataFrame(sens_rows)
    sens_df.drop(columns=['_label']).to_csv(OUT / 'E_c4_sensitivity.csv', index=False, float_format='%.4f')
    h1_var = sens_df[sens_df.is_h1]
    # 盯市口径差异（全部同业运行 + INTC 周抽样）
    pv = own.pivot_table(index=['ticker', 'spec', 'sampling'], columns='mtm', values='cum_excess_pct').dropna()
    mtm_diff = float((pv['bs'] - pv['mid']).abs().max())
    ipv = idf.pivot_table(index=['spec', 'sampling'], columns='mtm', values='cum_excess_pct').dropna()
    i_mtm_diff = float((ipv['bs'] - ipv['mid']).abs().max())
    # 触发 vs 无条件
    cmp = pd.DataFrame({'H1': h1['cum_excess_pct'], 'U': u['cum_excess_pct'], 'H1_W': h1['W_T'], 'U_W': u['W_T'],
                        'H1_n': h1['n_trades'], 'U_n': u['n_trades'], 'H1R1': h1r1['cum_excess_pct'], 'UR1': ur1['cum_excess_pct'],
                        'H1R1_W': h1r1['W_T'], 'UR1_W': ur1['W_T']})
    cmp['d_logW'] = np.log(cmp['H1_W']) - np.log(cmp['U_W'])
    cmp['d_logW_wfl'] = np.log(h1wfl['W_T']) - np.log(uwfl['W_T'])
    cmp['d_logW_R1'] = np.log(cmp['H1R1_W']) - np.log(cmp['UR1_W'])
    Lp = led[(led.ticker != 'INTC') & (led.window == 'own') & (led.sampling == 'week_first') & (led.mtm == 'bs')]
    Lh = Lp[Lp.spec == 'H1']
    Lu = Lp[Lp.spec == 'U']
    same_path = [t for t in avail if len(Lh[Lh.ticker == t]) == len(Lu[Lu.ticker == t]) and
                 (Lh[Lh.ticker == t]['open_date'].values == Lu[Lu.ticker == t]['open_date'].values).all()]
    # 最差一笔（H1 主口径）
    wrows = []
    for t in avail:
        g = Lh[Lh.ticker == t]
        w = g.loc[g['log_w'].idxmin()]
        wrows.append(dict(ticker=t, open=pd.Timestamp(w['open_date']), settle=w['settle_date'], K=w['strike'], close_open=w['close_open'],
                          close_exp=w['close_exp'], logw=w['log_w'], censored=int(w['wait_censored'] == 1),
                          wait=w['cash_wait_days'], iv=w['iv30_open'], share=w['log_w'] / np.log(h1.loc[t, 'W_T']),
                          dd252=dd_at(meta[t], pd.Timestamp(w['open_date']))))
    wdf = pd.DataFrame(wrows).set_index('ticker')
    wneg = wdf[wdf['logw'] < 0]
    wy = wneg.groupby(wneg['open'].dt.to_period('M').astype(str)).apply(lambda g: '、'.join(g.index)).to_dict()
    n_cens = int(wdf['censored'].sum())
    # INTC 链日密度
    cy = pd.Series(1, index=di.chain.dates).groupby(di.chain.dates.year).sum()

    # ------------------------------------------------------------------ 报告
    ilk = lambda spn, samp, mtm='mid': idf[(idf.spec == spn) & (idf.sampling == samp) & (idf.mtm == mtm)].iloc[0]  # noqa: E731
    L_i = lambda spn, samp, mtm='mid': led[(led.ticker == 'INTC') & (led.spec == spn) & (led.sampling == samp) & (led.mtm == mtm)]  # noqa: E731
    li_d, li_w = L_i('H1', 'daily'), L_i('H1', 'week_first')
    common_open = int(li_w['open_date'].isin(li_d['open_date']).sum())
    lw_worst, ld_worst = li_w.loc[li_w['log_w'].idxmin()], li_d.loc[li_d['log_w'].idxmin()]
    ib, iw = ilk('H1', 'daily'), ilk('H1', 'week_first')
    h1_phase = idf[(idf.spec == 'H1') & (idf.mtm == 'mid')]
    samp_cn = {'daily': '逐链日', 'week_first': '周首日', 'week_second': '周第二个记录日', 'week_last': '周末日', 'week_first_or_last': '周首∪周末'}

    L = []
    L.append('# Phase B-2 任务 E：外推检验（C4）——H1 原样用于预注册同业\n')
    L.append(f'日期 2026-09-27。脚本 `src/phaseB2/generalize_peers.py`；模拟器 `src/phaseB2/seqsim.py`（已核查，未改动）。'
             f'`PREREGISTRATION.md` SHA-256 {PREREG_SHA[:8]}…，脚本运行时校验未变。偏离见 `DEVIATIONS.md` 任务 E 段（E-D1–E-D8）。'
             '超额 = NAV_slice − NAV_hold，以初始 slice 价值 V0 的 % 表示；W = NAV_slice/NAV_hold。终点 2026-09-25：R0 未买回的部分按现金计，未平仓的 call 按盯市计。'
             'INTC 用同一模拟器逐链日复算：H1、H1-R1、H2 与任务 A 逐项一致（脚本内断言）。\n')

    L.append('## 1. 结论\n')
    if main_c4['pass_']:
        L.append(f'- **C4 通过**：{main_c4["n_pos"]}/{main_c4["n"]} 只超额 > 0，中位数 {f(main_c4["median"])}% V0。')
    else:
        L.append(f'- **C4 不通过，而且差得远。** H1 主口径（预注册周首日决策、BS(iv30) 盯市）下，{main_c4["n"]} 只可检验同业里只有 '
                 f'**{main_c4["n_pos"]} 只超额 > 0**（{", ".join(h1.index[h1["cum_excess_pct"] > 0])}），中位数 **{f(main_c4["median"])}% V0**'
                 f'（年化中位 {f(h1["ann_excess_pct"].median())} pp，末日 W 中位 {h1["W_T"].median():.3f}）。门槛是至少一半 > 0 且中位数 > 0。MRVL 无数据，按预注册跳过、不替换。')
    L.append(f'- **换口径也不改变结论**：{len(h1_var)} 个 H1 口径（周首或周首∪周末日、BS 或 mid 盯市、各自窗口或 2022-11-30 起的共同窗口、只看 9 只全窗口同业）'
             f'中，满足 C4 规则的有 {int(h1_var["pass_c4_rule"].sum())} 个，超额 > 0 的最多 {int(h1_var["n_pos"].max())} 只（表 3）。'
             + ('BS 盯市与 mid 优先盯市的累计超额在全部同业运行上完全相同。' if mtm_diff < 1e-9 else f'BS 盯市与 mid 优先盯市的累计超额最大相差 {mtm_diff:.2g} pp。'))
    L.append(f'- **失败的机制与 INTC 相同**：{n_cens}/{len(wdf)} 只同业最差的一笔至今未买回。'
             f'H1 在 IV 分位高时卖出，而 IV 分位高的时候大多是急跌中：这些亏损的最差一笔开仓时，股价距 252 日高点的中位回撤为 {wneg["dd252"].median()*100:.0f}%。'
             '这时卖出 10% 虚值 call，随后 V 形反弹被行权；'
             'R0 规定收盘回到 K 以下才买回，但这些股票之后再没跌回 K，slice 就一直持有现金。按最差一笔的开仓月份：'
             + '；'.join(f'{k}：{v}' for k, v in sorted(wy.items())) +
             f'。其中 2020-03/04 开仓、2020-05/06 被行权的几只，到样本末已等待约 {int(wdf.loc[wdf["open"] < "2020-06-01", "wait"].max())} 个交易日。')
    n_better = int((cmp['d_logW'] > 0).sum())
    L.append(f'- **触发没有带来可见的改善**：U 是对照组，在同一批决策日、用同一合约规则，每个 HOLD 决策日都卖。U 的结果是 {int((u["cum_excess_pct"] > 0).sum())}/{len(u)} 只超额 > 0，'
             f'中位数 {f(u["cum_excess_pct"].median())}% V0。按 log W 比较，H1 在 {n_better}/{len(cmp)} 只上高于 U，差值中位数为 {f(cmp["d_logW"].median(), 3)}；'
             f'换成周首∪周末日，H1 在 {int((cmp["d_logW_wfl"] > 0).sum())}/{len(cmp)} 只上更高。{len(same_path)} 只（{"、".join(same_path)}）上 H1 与 U 的交易逐笔相同：'
             'U 第一次能卖出的时候正处在 2020 年急跌中，那时 H1 也已经触发，此后两者都卡在同一笔 R0 等待里。触发避不开这类事件，因为这类事件本身就是"期权贵"的时候。')
    L.append(f'- **把 R0 换成被行权当日买回（H1-R1，诊断，不参与判定）后**，{int((h1r1["cum_excess_pct"] > 0).sum())}/{len(h1r1)} 只超额 > 0，'
             f'中位数 {f(h1r1["cum_excess_pct"].median())}% V0（U-R1：{int((ur1["cum_excess_pct"] > 0).sum())}/{len(ur1)}，中位数 {f(ur1["cum_excess_pct"].median())}%）。'
             + (f'所以亏损并不只是因为 R0 等不到买回点：即使当日买回，封顶损失（中位 {f(h1r1["comp_cap_loss_pct"].median(), 1)}% V0）也超过了收到的权利金（中位 {f(h1r1["comp_premium_pct"].median(), 1)}%）。'
                if h1r1['cum_excess_pct'].median() < 0 else '即 R1 下中位数转正，亏损主要来自 R0 等待，而不是卖 call 本身。'))
    L.append(f'- **INTC 的周抽样对照**：逐链日决策的 H1 为 {f(ib["cum_excess_pct"])}% V0（任务 A），只在周首日决策为 {f(iw["cum_excess_pct"])}% V0。'
             f'换 5 种决策日相位，结果在 {f(h1_phase["cum_excess_pct"].min())}% 到 {f(h1_phase["cum_excess_pct"].max())}% 之间，'
             f'其中 {int((h1_phase["cum_excess_pct"] > 0).sum())}/{len(h1_phase)} 个 > 0（§5）。也就是说，INTC 单条路径的正负号取决于"哪一天开仓"。'
             '同业在周首、周首∪周末两种相位下都远低于 C4 门槛，可见同业的失败不是周抽样造成的。')
    n_u_neg = int((u['cum_excess_pct'] <= 0).sum())
    L.append('- **判定**：INTC 在任务 A 已不满足 C1/C2，现在 C4 也' + ('通过' if main_c4['pass_'] else '不通过') + '。按预注册 §7，结论为"期权贵"过滤不能提高总回报。'
             f'无条件卖出在 {n_u_neg}/{len(u)} 只同业上同样跑输持有，所以"持有半导体、卖 10% 虚值 60 天 call"这条路本身在这段样本上就是负的，加不加 IV 过滤都一样。\n')

    L.append('## 2. H1 逐只结果（C4 主口径：周首日决策，BS(iv30) 盯市）\n')
    L.append('| 同业 | 起点 | 决策日 | 笔数 | 被行权 | 盈利笔 | 累计超额 %V0 | 年化 pp | 末日 W | 2025-04-08→末 %V0 | P(累计>0) | 末日状态 | 窗口内股价倍数（拆股调整） |')
    L.append('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for tk in avail:
        r, m = h1.loc[tk], meta[tk]
        es = 'R0 等待' + (f'（K={r["end_wait_K"]:.4g}）' if np.isfinite(r['end_wait_K']) else '') if r['end_state'] == 'CASH_WAIT' else r['end_state']
        L.append(f'| {tk} | {m["start"]} | {int(r["n_decision_days"])} | {int(r["n_trades"])} | {int(r["n_assigned"])} | {int(r["n_pos_trades"])} | '
                 f'{f(r["cum_excess_pct"])} | {f(r["ann_excess_pct"])} | {r["W_T"]:.3f} | {f(r["excess_2025seg_pct"])} | {r["p_boot_pos"]:.3f} | {es} | '
                 f'×{m["px_mult"]:.2f} |')
    L.append(f'| **中位数** | | | {h1["n_trades"].median():.0f} | {h1["n_assigned"].median():.0f} | | **{f(h1["cum_excess_pct"].median())}** | '
             f'{f(h1["ann_excess_pct"].median())} | {h1["W_T"].median():.3f} | {f(h1["excess_2025seg_pct"].median())} | | | |')
    L.append('')
    L.append('累计超额以 V0 计，股价涨了几倍的名字，美元超额会被放大；跨名字比较时看 W 或年化。'
             '股价倍数 = 末日收盘 / 起点收盘，已按窗口内拆股（MCHP 2021、AVGO 2024、LRCX 2024、KLAC 2026）调整；模拟在拆股日同步调整股数与行权价，K 与收盘均为成交口径。'
             'P(累计>0) 为以交易为单位的循环块 bootstrap（3 笔一块，B=10,000，log W 单位，与 INTC 的 C2 同口径），只作参考。笔数很少（1–2 笔）的名字，这个 P 没有意义。'
             'ON、NXPI 的窗口较短。\n')
    L.append('**最差一笔**（事后诊断，只用来看损失是否集中在一次被行权）：\n')
    L.append('| 同业 | 开仓日 | 开仓收盘 | 距 252 日高点 | K（成交口径） | 开仓 iv30 | 到期收盘 | log W | 占全期 log W | R0 等待（交易日） |')
    L.append('|---|---|---|---|---|---|---|---|---|---|')
    for t, w in wdf.iterrows():
        L.append(f'| {t} | {w["open"].date()} | {w["close_open"]:.4g} | {w["dd252"]*100:+.0f}% | {w["K"]:.4g} | {w["iv"]:.2f} | {w["close_exp"]:.4g} | {w["logw"]:+.3f} | '
                 f'{w["share"]*100:.0f}% | {int(w["wait"]) if np.isfinite(w["wait"]) else "—"}{"（未结束）" if w["censored"] else ""} |')
    L.append('')
    L.append('### H1 全期超额分解（% V0；逐日、逐年断言 Σ分量 = 超额变动；按年分解见 `E_peers_yearly_decomp.csv`）\n')
    L.append('| 同业 | 权利金 | 封顶损失 | 未平仓盯市 | R0 回落买回 | 累积超额持股随价 | 利息 | 股息差 | 成本 | 合计 |')
    L.append('|---|---|---|---|---|---|---|---|---|---|')
    for tk in avail:
        r = h1.loc[tk]
        L.append(f'| {tk} | ' + ' | '.join(f(r[f'comp_{c}_pct'], 1) for c in S.COMPONENTS) + f' | **{f(r["cum_excess_pct"], 1)}** |')
    L.append('| 中位数 | ' + ' | '.join(f(float(h1[f'comp_{c}_pct'].median()), 1) for c in S.COMPONENTS) + f' | {f(h1["cum_excess_pct"].median(), 1)} |')
    L.append('')
    L.append('"R0 回落买回"为负，表示被行权后股价继续上涨，slice 却在持现金等待。在大多数同业上这是最大的负项；利息只抵消了一小部分，权利金则远不够覆盖。\n')

    L.append('## 3. C4 口径敏感性\n')
    L.append('| 口径 | n | 超额>0 | 比例 | 中位累计超额 %V0 | 中位年化 pp | 中位末日 W | 中位笔数 | 满足 C4 规则 |')
    L.append('|---|---|---|---|---|---|---|---|---|')
    for _, r in sens_df.iterrows():
        L.append(f'| {r["_label"]} | {r["n"]} | {r["n_pos"]} | {r["share"]*100:.0f}% | {f(r["median"])} | {f(r["ann_median"])} | '
                 f'{r["W_median"]:.3f} | {r["trades_median"]:.0f} | {"是" if r["pass_c4_rule"] else "否"} |')
    L.append('')
    L.append('只有第一行是预注册的 C4 判定口径，其余各行都是敏感性或对照，不改判。加入周末日后可开仓的周数约翻倍（C-D3），但被行权后 R0 占住了仓位，笔数增加有限。'
             f'有几个口径的中位数完全相同（{f(h1["cum_excess_pct"].median())}%），原因是中位数都落在 ADI，而 ADI 在这些口径下都只有 2020-03-23 那一笔（同一合约）。\n')

    L.append('## 4. 触发 vs 无条件（同业层面）\n')
    L.append('U = 每个 HOLD 决策日都卖（x=10%、60d、R0、同一批决策日，只去掉 pct252≥80 这个条件）。R1 = 被行权当日收盘买回（诊断）。\n')
    L.append('| 同业 | H1 %V0 | U %V0 | H1 笔数 | U 笔数 | Δlog W H1−U（周首） | Δlog W（周首∪周末） | H1-R1 %V0 | U-R1 %V0 | Δlog W（R1） |')
    L.append('|---|---|---|---|---|---|---|---|---|---|')
    for tk in avail:
        r = cmp.loc[tk]
        L.append(f'| {tk} | {f(r["H1"])} | {f(r["U"])} | {int(r["H1_n"])} | {int(r["U_n"])} | {f(r["d_logW"], 3)} | {f(r["d_logW_wfl"], 3)} | '
                 f'{f(r["H1R1"])} | {f(r["UR1"])} | {f(r["d_logW_R1"], 3)} |')
    L.append(f'| 中位数 | {f(cmp["H1"].median())} | {f(cmp["U"].median())} | | | {f(cmp["d_logW"].median(), 3)} | {f(cmp["d_logW_wfl"].median(), 3)} | '
             f'{f(cmp["H1R1"].median())} | {f(cmp["UR1"].median())} | {f(cmp["d_logW_R1"].median(), 3)} |')
    L.append('')
    L.append(f'H1 优于 U（Δlog W > 0）的只数：周首日 {int((cmp["d_logW"] > 0).sum())}/{len(cmp)}，周首∪周末日 {int((cmp["d_logW_wfl"] > 0).sum())}/{len(cmp)}，'
             f'R1 {int((cmp["d_logW_R1"] > 0).sum())}/{len(cmp)}。笔数中位 H1 {cmp["H1_n"].median():.0f}、U {cmp["U_n"].median():.0f}。'
             f'两者都远低于持有不动（H1 {int((cmp["H1"] > 0).sum())}/{len(cmp)}、U {int((cmp["U"] > 0).sum())}/{len(cmp)} 只 > 0），触发条件改变不了正负号。\n')

    L.append('## 5. INTC：逐链日决策 vs 周抽样（同一模拟器、同一信号）\n')
    L.append('INTC 的 DoltHub 链每年链日数为 ' + '、'.join(f'{y} 年 {n}' for y, n in cy.items() if y >= 2020) +
             '。2020–24 年大约每周 3 个快照，以周一/三/五为主；2025 年起为逐日。"逐链日"即任务 A 的预注册 INTC 口径。'
             f'周首日与同业规则相同，取每个 ISO 周第一个 volatility_history 记录日，模拟窗口内共 {i_cov["n_first"]} 个，其中 {i_cov["first"]} 个有链。\n')
    L.append('| 规格 | 决策日 | 盯市 | 决策日数 | 笔数 | 被行权 | 累计超额 %V0 | 年化 pp | 末日 W | P(累计>0) | 2025-04-08→末 %V0 | 末日状态 |')
    L.append('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for _, r in idf.iterrows():
        es = 'R0 等待' + (f'（K={r["end_wait_K"]:.4g}）' if np.isfinite(r['end_wait_K']) else '') if r['end_state'] == 'CASH_WAIT' else r['end_state']
        L.append(f'| {r["spec"]} | {samp_cn[r["sampling"]]} | {"mid 优先" if r["mtm"] == "mid" else "BS"} | {int(r["n_decision_days"])} | {int(r["n_trades"])} | '
                 f'{int(r["n_assigned"])} | {f(r["cum_excess_pct"])} | {f(r["ann_excess_pct"])} | {r["W_T"]:.3f} | {r["p_boot_pos"]:.3f} | '
                 f'{f(r["excess_2025seg_pct"])} | {es} |')
    L.append('')
    L.append(f'- **单看周抽样的影响**：H1 在逐链日决策下为 {f(ib["cum_excess_pct"])}%，改为只在周首日决策后为 {f(iw["cum_excess_pct"])}% V0。'
             f'周首日版共 {len(li_w)} 笔，其中 {common_open} 笔与逐链日版同日开仓。逐链日版的最差一笔在 {ld_worst["open_date"].date()} 开仓'
             f'（K={ld_worst["strike"]:.4g}，log W {ld_worst["log_w"]:+.3f}）；周首日版的最差一笔在 {lw_worst["open_date"].date()} 开仓'
             f'（K={lw_worst["strike"]:.4g}，log W {lw_worst["log_w"]:+.3f}）。两条路径都在 2026 年的上涨中被行权、至今卡在 R0 等待，'
             f'区别只在锁定的行权价：逐链日版锁在 K={ld_worst["strike"]:.4g}，周首日版锁在 K={lw_worst["strike"]:.4g}，末日收盘 {float(di.close[di.cal.get_loc(pd.Timestamp(END))]):.4g}。')
    L.append(f'- 5 种相位下 H1 的结果为：' + '，'.join(f'{samp_cn[r["sampling"]]} {f(r["cum_excess_pct"])}%' for _, r in h1_phase.iterrows()) +
             f'。为正的有 {int((h1_phase["cum_excess_pct"] > 0).sum())}/{len(h1_phase)} 种（' + '、'.join(samp_cn[x] for x in h1_phase.loc[h1_phase['cum_excess_pct'] > 0, 'sampling']) + '）。'
             f'逐链日的 {f(ib["cum_excess_pct"])}% 落在 4 种周抽样结果（{f(h1_phase.loc[h1_phase.sampling != "daily", "cum_excess_pct"].min())}% 到 '
             f'{f(h1_phase.loc[h1_phase.sampling != "daily", "cum_excess_pct"].max())}%）之内。可见周抽样并没有让 INTC 系统性变好或变坏，但 INTC 这一条路径的正负号取决于开仓落在哪一天。')
    L.append(('- INTC 上 BS 与 mid 优先两种盯市的累计超额完全相同。\n') if i_mtm_diff < 1e-9 else f'- INTC 上 BS 与 mid 优先两种盯市的累计超额最大相差 {i_mtm_diff:.2g} pp。\n')

    L.append('## 6. 需要知道的局限\n')
    L.append('- 11 只同业同属半导体，共同经历了 2020 年 V 形反弹和 2025–26 年的上涨，不是 11 个独立样本。C4 的"比例 + 中位数"规则没有考虑这种相关性。'
             f'不过这里的失败幅度远大于相关性修正能挽回的程度：{main_c4["n_pos"]}/{main_c4["n"]} 只为正，中位末日 W {h1["W_T"].median():.3f}。')
    L.append('- R0 无限期等待是预注册规则。多数同业的负超额来自"被行权后再也没跌回 K"，数值依赖样本终点（2026-09-25，半导体处于高位）；'
             '之后若回落，部分等待会以低于持有的价格买回。这是未来的路径，不能用来改判。'
             f'H1-R1 诊断（不等待）：{int((h1r1["cum_excess_pct"] > 0).sum())}/{len(h1r1)} 只 > 0，中位 {f(h1r1["cum_excess_pct"].median())}% V0。')
    L.append('- 同业只在周抽样日有链，因此开仓只能在周首日（主口径）。盯市用 BS(iv30)，2020–24 年 iv30 约每周 3 个记录，其余日前值填充。'
             '这只影响提前行权判定和末日未平仓 call；两种盯市口径的结果相同（见上）。')
    L.append('- `data/dividends_peers.csv` 标注为"未复权"，实际是拆股调整后的每股股息：AVGO、LRCX、KLAC 拆股前的股息被 ÷10，MCHP 被 ÷2。'
             '本任务用的是 `data/aux/dividends.csv` 的 `div_raw`（成交口径），见 E-D6。\n')

    L.append('## 7. 文件\n')
    L.append('- `research/phaseB2/E_peers_summary.csv`：全部同业运行（spec ∈ H1/H2/U × sampling ∈ week_first/week_first_or_last × mtm ∈ bs/mid；'
             'H1-R1/U-R1 诊断；window=common_2022-11-30 敏感性），含分解分量 comp_*_pct。')
    L.append('- `E_peers_ledger.csv`：逐笔交易（含 INTC 对照）；`E_peers_yearly_decomp.csv`：H1 主口径按年分解；`E_c4_sensitivity.csv`：表 3；`E_intc_sampling.csv`：表 5。')
    (OUT / 'E_peers.md').write_text('\n'.join(L) + '\n')

    write_deviations(avail, meta, i_cov, mtm_diff)
    print(h1[['n_trades', 'n_assigned', 'cum_excess_pct', 'ann_excess_pct', 'W_T', 'excess_2025seg_pct', 'end_state']].to_string())
    print(sens_df.drop(columns=['_label']).to_string())
    print(cmp[['H1', 'U', 'H1R1', 'UR1', 'd_logW', 'd_logW_wfl', 'd_logW_R1']].to_string())
    print(idf[['spec', 'sampling', 'mtm', 'n_trades', 'n_assigned', 'cum_excess_pct', 'W_T', 'end_state']].to_string())
    print(wdf.to_string())
    print('mtm_diff', mtm_diff, i_mtm_diff, 'same_path', same_path)
    print('C4', main_c4)


def write_deviations(avail, meta, i_cov, mtm_diff):
    """幂等：任务 E 标记之间整段替换。放在任务 D 段之前——stats_intc.py 写 D 段时会截掉 D 标记之后的全部内容。"""
    fp = OUT / 'DEVIATIONS.md'
    txt = fp.read_text()
    b, e = '<!-- 任务 E 开始', '<!-- 任务 E 结束 -->'
    if b in txt:
        txt = txt[:txt.index(b)].rstrip('\n') + '\n\n' + txt[txt.index(e) + len(e):].lstrip('\n')
    starts = '，'.join(f'{t} {meta[t]["start"]}' for t in avail if str(meta[t]['start']) != '2020-02-05')
    blk = f"""<!-- 任务 E 开始（由 src/phaseB2/generalize_peers.py 生成，重跑时整段替换；置于任务 D 段之前，因为 stats_intc.py 写 D 段时会截掉 D 标记之后的内容） -->

## 任务 E（外推检验 C4，`src/phaseB2/generalize_peers.py`，2026-09-27）

| 编号 | 预注册 / 任务要求 | 实际做法 | 原因 | 对结论的影响 |
|---|---|---|---|---|
| E-D1 | 同业盯市用 BS(iv30) | 逐日盯市与提前行权判定只用 BS(S=成交口径收盘, K, τ, iv30, r=^IRX, q=0)，不查链上同合约报价；开仓当日按成交时的链上 mid 记初值（seqsim 原样） | 按预注册；开仓日初值沿用模拟器，不改代码 | 已结束交易的盯市分量合计为 0。另跑了"链上 mid 优先"版：全部同业运行中累计超额最大相差 {mtm_diff:.1e} pp |
| E-D2 | BS 用当日 iv30 | iv30 = 供应商 iv_current（signals_peers.csv，不做链插值补缺）；无记录日前值填充（2020–24 年约每周只有周一/三/五有记录） | 同业没有 INTC 那样的逐日 iv30 主表（A-D8） | 只影响盯市路径与提前行权判定 |
| E-D3 | 决策日按"每周首个有报价日"抽样 | 主口径 = `premium_panel_peers.csv` 中 sample=week_first 的日期（每 ISO 周第一个 volatility_history 记录日，沿用任务 C 口径）；该日链为空（QCOM 2 天、ADI 1 天）时当周不开仓。敏感性 = 周首日 ∪ 周末日，等价于"周首日能开就开，否则用同周最后一日"（C-D3） | 按预注册；周首日约一半没有 48–75 天到期（C-D3） | 两种口径都不满足 C4（E_c4_sensitivity.csv） |
| E-D4 | 起点 = 该股 iv30_pct_252obs 首次可得日 | 9 只为 2020-02-05；{starts}。C4 用各自窗口的累计超额；另报全部从 2022-11-30 起的共同窗口 | C-D2 | 共同窗口同样不满足 C4 |
| E-D5 | C4"H1 原样应用" | 另跑 H2（次假设）、U（无条件：每个 HOLD 决策日都卖，只去掉触发，决策日、合约、R0 与 H1 相同；U 同样只在有 iv30 记录的日子开仓，以便与 H1 可比），以及诊断 H1-R1、U-R1（被行权当日买回） | 任务要求的对照；R1 用来区分"卖 call"与"R0 等待" | 不参与 C4 判定 |
| E-D6 | 股息同 INTC（成交口径） | 用 seqsim 默认输入：`data/aux/dividends.csv` 的 div_raw、`data/aux/prices_unadj.csv` 的 close_raw、`data/aux/splits.csv`。已核对 close_raw 与任务 C 的 `data/prices_close_peers_unadj.csv`：11 只逐日相同（最大 \\|log 差\\| = 0）。**`data/dividends_peers.csv` 实为拆股调整后的股息**（AVGO 2024-06 前、LRCX 2024-09 前、KLAC 2026-05 前 ÷10，MCHP 2021-08 前 ÷2），与其"未复权"标注不符，本任务未使用 | 避免拆股名字的股息被少算 10 倍 | 本任务无影响（未使用该文件）；下游使用者需要注意 |
| E-D7 | INTC"周抽样"对照 | 周首日 = `volatility_history_INTC.csv` 中每 ISO 周第一个记录日（与同业规则相同），模拟窗口内 {i_cov['n_first']} 个，其中 {i_cov['first']} 个有链；信号仍用 signals_daily.csv，盯市与任务 A 相同（mid 优先），另报纯 BS 版；另跑"周第二个记录日""周末日"两个相位 | 只隔离"决策日抽样"这一个因素 | 不参与判定 |
| E-D8 | slice = 起始日持仓的 25% | 同业不在 13F 组合中，沿用 seqsim 默认的名义股数；结果以 % V0 报告 | 允许非整数张、每股费用与股数无关，结果与规模无关 | 无 |

<!-- 任务 E 结束 -->
"""
    d = '<!-- 任务 D 开始'
    if d in txt:
        k = txt.index(d)
        txt = txt[:k].rstrip('\n') + '\n\n' + blk + '\n' + txt[k:]
    else:
        txt = txt.rstrip('\n') + '\n\n' + blk
    fp.write_text(txt)


if __name__ == '__main__':
    main()
