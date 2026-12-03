#!/usr/bin/env python3
"""
Phase B / 任务 S：构建"期权贵"信号面板（无前视）
====================================================
输出
  research/phaseB/signals_daily.csv      每 (date, ticker) 一行；日期 = 主表中 source_category ∈ {direct_db, chain_computed}
                                         的真实 IV 观测日；标的 NVDA GOOGL MU INTC LITE TSM
  research/phaseB/S_*.csv                报告用中间表（覆盖、描述统计、触发频率、财报主导、相关、HAR 样本外、事后 VRP、触发段）
  research/phaseB/S_signals.md           报告

口径（每列只用 t 及之前的数据，除明确标注 ex-post 的列）
  iv30            主表 iv30：DoltHub volatility_history.iv_current（30 天 IV 指数；与 CBOE iv30 差 <0.1 pt），
                  iv_current 缺失的 95 天用链插值（chain_computed）。proxy_model 行不进面板。
  iv60            **不用主表 iv60**（其 84% 由 proxy 模型填充，iv60_source=proxy）。改用
                  data/options/iv_history/dolthub_chain_iv_daily_v2.csv 的 iv60_kept：链上 ATM 总方差插值到 60 日
                  （被两侧到期日夹住 = iv60_bracketed=True），或最长到期日在 60±10 日内时取该到期日 ATM IV
                  （iv60_bracketed=False）。库早期每日只留 3–4 个到期日、最长约 42–58 DTE，因此 iv60 约 56% 覆盖。
  iv_call_25d / iv_put_25d   主表（DoltHub 链，供应商 delta 最接近 ±0.25 的合约 IV，到期日取最接近 30 DTE）。
  skew_25d        iv_call_25d − iv_put_25d（正 = call 更贵 = 反向偏度）。
  term_slope      iv60 − iv30（负 = 近月更贵 = 倒挂）。
  iv30_pct_252obs / iv30_pct_126obs   iv30 在**之前**（不含当日）最近 252 / 126 个可用观测中的百分位（0–100，
                  = 之前观测中严格小于当日值的比例）。按观测数而非交易日数：2019 周频、2020–23 每周 ≈3 点，
                  252 个观测在 2020–23 约跨 1.7 年，2024 起为 1 年。之前观测 <60 个则 NaN。
  rv21 / rv63     截至 t 的已实现波动：复权收盘对数收益 rolling std（ddof=1）× √252。窗口 30 时与供应商 hv30
                  四位小数一致（MAD 0.0003），验证了收益序列口径。
  iv_over_rv21 / iv_over_rv63   iv30 / rv。
  har_rv_fcst21   HAR-RV（Corsi 2009）对未来 21 交易日已实现波动的预测（年化波动率尺度）：
                    y_t = std(r_{t+1..t+21})·√252 ~ c + b_d·σ_d(t) + b_w·σ_w(t) + b_m·σ_m(t)
                    σ_d = |r_t|·√252，σ_w = RMS(r_{t-4..t})·√252，σ_m = RMS(r_{t-21..t})·√252
                  每只单独、扩展窗、每个交易日重新 OLS；t 日训练集只含 s ≤ t−21 的样本（其目标窗到 t 已全部实现）；
                  训练样本 ≥500 后才输出（各只约 2017 年起，早于 IV 起点 2019-02）。预测裁到 [0.05, 3.0]。
  vrp_exante      iv30 − har_rv_fcst21。
  rv_fwd21 / vrp_expost   【ex-post】未来 21 交易日实际已实现波动 / iv30 − rv_fwd21。只用于事后归因，不作触发。
  earnings_*      data/earnings_dates.csv（confirmed 与估算都用，next_earnings_confirmed 标注）。
                  AMC 事件在 t 日收盘时仍在前方（days_to_next=0）；BMO 事件在 t 日已发生（days_since_last=0）。
                  距离用日历日；earnings_in_30d/60d = days_to_next ≤ 30/60。
                  注意：用的是**事后确认**的实际日期；实时只知道大致季度节律与提前 2–4 周的公告，属轻微前视，
                  对 30 日窗口影响有限（财报日期误差通常 ≤ 1 周）。
  regime          2018-2019 / 2020-2021 / 2022 / 2023-2024 / 2025-今（Phase A 同口径）。
  spot_parity     链 put-call parity 反推的当日未复权现价（供 B-1 把行权价换算成相对比例）。
  trig_*          报告用的固定阈值触发布尔列（见 TRIGGERS）；原信号为 NaN 时记 False，可用性以原列是否 NaN 判断。

用法：python3 -W ignore src/phaseB/build_signals.py
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data'
IVDIR = DATA / 'options' / 'iv_history'
OUT = ROOT / 'research' / 'phaseB'
OUT.mkdir(parents=True, exist_ok=True)

TICKERS = ['NVDA', 'GOOGL', 'MU', 'INTC', 'LITE', 'TSM']
REAL_CATEGORIES = {'direct_db', 'chain_computed'}
REGIMES = [('2018-2019', '2018-01-01', '2019-12-31'),
           ('2020-2021', '2020-01-01', '2021-12-31'),
           ('2022', '2022-01-01', '2022-12-31'),
           ('2023-2024', '2023-01-01', '2024-12-31'),
           ('2025-今', '2025-01-01', '2099-12-31')]
PCT_MIN_OBS = 60
HAR_MIN_TRAIN = 500
HAR_H = 21
ANN = np.sqrt(252.0)

# 报告用触发定义：(列名, 说明, 判定函数)
TRIGGERS = [
    ('trig_ivpct252_80', 'iv30_pct_252obs ≥ 80', lambda d: d['iv30_pct_252obs'] >= 80),
    ('trig_ivpct126_80', 'iv30_pct_126obs ≥ 80', lambda d: d['iv30_pct_126obs'] >= 80),
    ('trig_ivrv63_1p2', 'iv_over_rv63 ≥ 1.2', lambda d: d['iv_over_rv63'] >= 1.2),
    ('trig_ivrv63_1p5', 'iv_over_rv63 ≥ 1.5', lambda d: d['iv_over_rv63'] >= 1.5),
    ('trig_vrp_5pt', 'vrp_exante ≥ 0.05', lambda d: d['vrp_exante'] >= 0.05),
    ('trig_vrp_10pt', 'vrp_exante ≥ 0.10', lambda d: d['vrp_exante'] >= 0.10),
    ('trig_skew_pos', 'skew_25d ≥ 0（call ≥ put）', lambda d: d['skew_25d'] >= 0),
    ('trig_term_inv', 'term_slope ≤ −0.02（倒挂 ≥2 pt）', lambda d: d['term_slope'] <= -0.02),
    ('earnings_in_30d', '30 日内有财报', lambda d: d['earnings_in_30d']),
]
CONT_SIGNALS = ['iv30', 'iv30_pct_252obs', 'iv30_pct_126obs', 'iv_over_rv21', 'iv_over_rv63',
                'vrp_exante', 'skew_25d', 'term_slope', 'days_to_next_earnings', 'rv21', 'vrp_expost']


def regime_of(d: pd.Timestamp) -> str:
    for name, a, b in REGIMES:
        if pd.Timestamp(a) <= d <= pd.Timestamp(b):
            return name
    return 'pre-2018'


# ---------------------------------------------------------------- 1. IV 面板骨架
def load_iv_panel() -> pd.DataFrame:
    m = pd.read_csv(IVDIR / 'iv30_daily_master.csv')
    # cboe_snapshot 是 2026-09-25 单日的 Cboe 快照行（2026-09-28 主表切换为"真实快照优先"后进入主表）。它没有对应的
    # DoltHub 链、也没有前瞻结果；并入信号面板只会让 TSM 多出一行、用 2019–20 的观测给 2026 年的值排百分位。所以排除。
    m = m[m['source_category'].isin(REAL_CATEGORIES) & m['ticker'].isin(TICKERS)
          & (m['source_used'] != 'cboe_snapshot')].copy()
    m['date'] = pd.to_datetime(m['date'])
    keep = ['date', 'ticker', 'iv30', 'iv_call_25d', 'iv_put_25d', 'hv30', 'source_used', 'source_category']
    m = m[keep].sort_values(['ticker', 'date']).reset_index(drop=True)
    assert not m.duplicated(['ticker', 'date']).any()
    assert m['iv30'].notna().all()

    v = pd.read_csv(IVDIR / 'dolthub_chain_iv_daily_v2.csv')
    v['date'] = pd.to_datetime(v['date'])
    v = v[v['ticker'].isin(TICKERS)]
    v = v.rename(columns={'spot': 'spot_parity', 'iv60_kept': 'iv60', 'n_expiries': 'chain_n_expiries',
                          'max_dte': 'chain_max_dte', 'ref_dte': 'chain_ref_dte'})
    v['iv60_bracketed'] = v['iv60'].notna() & ~v['iv60_chain_extrapolated'].astype(bool)
    v.loc[v['iv60'].isna(), 'iv60_bracketed'] = np.nan
    v = v[['date', 'ticker', 'spot_parity', 'iv60', 'iv60_bracketed', 'chain_n_expiries', 'chain_max_dte', 'chain_ref_dte']]
    p = m.merge(v, on=['date', 'ticker'], how='left')
    p['skew_25d'] = p['iv_call_25d'] - p['iv_put_25d']
    p['term_slope'] = p['iv60'] - p['iv30']
    return p


def add_percentiles(p: pd.DataFrame) -> pd.DataFrame:
    for win in (252, 126):
        col = f'iv30_pct_{win}obs'
        p[col] = np.nan
        for t, g in p.groupby('ticker'):
            x = g['iv30'].to_numpy()
            out = np.full(len(x), np.nan)
            for i in range(len(x)):
                prior = x[max(0, i - win):i]
                if len(prior) >= PCT_MIN_OBS:
                    out[i] = 100.0 * np.mean(prior < x[i])
            p.loc[g.index, col] = out
    return p


# ---------------------------------------------------------------- 2. 价格侧：RV、HAR-RV
def har_forecast(r: np.ndarray, win: int | None = None, quarterly: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """r: 日对数收益（无 NaN）。返回 (har_fcst21[t], rv_fwd21[t])，年化波动率尺度。
    har_fcst21[t] 只用 s ≤ t−21 的 (x_s, y_s) 训练（y_s 的窗口 s+1..s+21 ≤ t 已全部实现）。
    基线 = 扩展窗、日/周/月三分量；win（滚动窗样本数）与 quarterly（加 63 日分量）只用于 §7 的变体对照。"""
    n = len(r)
    s = pd.Series(r)
    sig_d = np.abs(r) * ANN
    sig_w = np.sqrt((s ** 2).rolling(5).mean()).to_numpy() * ANN
    sig_m = np.sqrt((s ** 2).rolling(22).mean()).to_numpy() * ANN
    cols = [np.ones(n), sig_d, sig_w, sig_m]
    if quarterly:
        cols.append(np.sqrt((s ** 2).rolling(63).mean()).to_numpy() * ANN)
    # 目标：t+1..t+21 的 std(ddof=1)
    y = s.shift(-HAR_H).rolling(HAR_H).std().to_numpy() * ANN   # rolling over r[t+1..t+21]
    X = np.column_stack(cols)
    ok_x = np.isfinite(X).all(axis=1)
    fc = np.full(n, np.nan)
    for t in range(n):
        last_train = t - HAR_H          # 样本 s 的目标窗结束于 s+21 ≤ t
        if last_train < 0 or not ok_x[t]:
            continue
        lo = 0 if win is None else max(0, last_train - win + 1)
        idx = np.arange(lo, last_train + 1)
        idx = idx[ok_x[idx] & np.isfinite(y[idx])]
        if len(idx) < HAR_MIN_TRAIN:
            continue
        beta, *_ = np.linalg.lstsq(X[idx], y[idx], rcond=None)
        fc[t] = float(np.clip(X[t] @ beta, 0.05, 3.0))
    return fc, y


def price_side() -> pd.DataFrame:
    px = pd.read_csv(DATA / 'prices_close.csv', parse_dates=['date']).set_index('date').sort_index()
    rows = []
    for t in TICKERS:
        s = px[t].dropna()
        r = np.log(s / s.shift(1)).dropna()
        rv21 = r.rolling(21).std() * ANN
        rv63 = r.rolling(63).std() * ANN
        fc, fwd = har_forecast(r.to_numpy())
        rows.append(pd.DataFrame({'date': r.index, 'ticker': t, 'close_adj': s.loc[r.index].to_numpy(),
                                  'rv21': rv21.to_numpy(), 'rv63': rv63.to_numpy(),
                                  'har_rv_fcst21': fc, 'rv_fwd21': fwd}))
    return pd.concat(rows, ignore_index=True)


# ---------------------------------------------------------------- 3. 财报
def add_earnings(p: pd.DataFrame) -> pd.DataFrame:
    e = pd.read_csv(DATA / 'earnings_dates.csv')
    e = e[e['ticker'].isin(TICKERS)].copy()
    e['date'] = pd.to_datetime(e['date'])
    e['timing'] = e['timing'].astype(str).str.upper()
    e['confirmed'] = e['confirmed'].astype(str).str.lower() == 'true'
    # 事件有效时刻：AMC = 收盘后 16:30，BMO = 开盘前 08:00；观测时刻 = t 日 16:00 收盘
    e['eff'] = e['date'] + pd.to_timedelta(np.where(e['timing'] == 'BMO', 8.0, 16.5), unit='h')
    cols = ['days_to_next_earnings', 'days_since_last_earnings', 'next_earnings_date', 'next_earnings_confirmed',
            'last_earnings_date']
    for c in cols:
        p[c] = pd.NaT if c.endswith('_date') else np.nan
    for t, g in p.groupby('ticker'):
        ev = e[e['ticker'] == t].sort_values('eff').reset_index(drop=True)
        obs = g['date'] + pd.Timedelta(hours=16)
        pos = np.searchsorted(ev['eff'].to_numpy().astype('datetime64[ns]'), obs.to_numpy().astype('datetime64[ns]'), side='right')   # ev[pos] = 第一个 eff > obs 的事件
        nxt = np.where(pos < len(ev), pos, -1)
        prv = pos - 1
        nd = ev['date'].to_numpy()
        nxt_date = np.where(nxt >= 0, nd[np.clip(nxt, 0, len(ev) - 1)], np.datetime64('NaT'))
        prv_date = np.where(prv >= 0, nd[np.clip(prv, 0, len(ev) - 1)], np.datetime64('NaT'))
        nxt_conf = np.where(nxt >= 0, ev['confirmed'].to_numpy()[np.clip(nxt, 0, len(ev) - 1)], np.nan)
        p.loc[g.index, 'next_earnings_date'] = pd.to_datetime(nxt_date)
        p.loc[g.index, 'last_earnings_date'] = pd.to_datetime(prv_date)
        p.loc[g.index, 'next_earnings_confirmed'] = nxt_conf
    p['next_earnings_date'] = pd.to_datetime(p['next_earnings_date'])
    p['last_earnings_date'] = pd.to_datetime(p['last_earnings_date'])
    p['days_to_next_earnings'] = (p['next_earnings_date'] - p['date']).dt.days
    p['days_since_last_earnings'] = (p['date'] - p['last_earnings_date']).dt.days
    p['earnings_in_30d'] = p['days_to_next_earnings'] <= 30
    p['earnings_in_60d'] = p['days_to_next_earnings'] <= 60
    return p


# ---------------------------------------------------------------- 4. 组装
def build() -> pd.DataFrame:
    p = load_iv_panel()
    p = add_percentiles(p)
    ps = price_side()
    p = p.merge(ps, on=['date', 'ticker'], how='left')
    assert p['rv63'].notna().all(), 'price join failed'
    p['iv_over_rv21'] = p['iv30'] / p['rv21']
    p['iv_over_rv63'] = p['iv30'] / p['rv63']
    p['vrp_exante'] = p['iv30'] - p['har_rv_fcst21']
    p['vrp_expost'] = p['iv30'] - p['rv_fwd21']
    p = add_earnings(p)
    p['regime'] = p['date'].map(regime_of)
    for col, _, fn in TRIGGERS:
        if col.startswith('trig_'):
            p[col] = fn(p).fillna(False).astype(bool)   # 输入 NaN → False；可用性以原列是否 NaN 判断
    order = ['date', 'ticker', 'regime', 'source_used', 'spot_parity', 'close_adj',
             'iv30', 'iv60', 'iv60_bracketed', 'iv_call_25d', 'iv_put_25d', 'skew_25d', 'term_slope',
             'iv30_pct_252obs', 'iv30_pct_126obs',
             'hv30', 'rv21', 'rv63', 'iv_over_rv21', 'iv_over_rv63',
             'har_rv_fcst21', 'vrp_exante', 'rv_fwd21', 'vrp_expost',
             'days_to_next_earnings', 'days_since_last_earnings', 'earnings_in_30d', 'earnings_in_60d',
             'next_earnings_date', 'next_earnings_confirmed', 'last_earnings_date',
             'chain_n_expiries', 'chain_max_dte', 'chain_ref_dte'] + [c for c, _, _ in TRIGGERS if c.startswith('trig_')]
    p = p[order].sort_values(['ticker', 'date']).reset_index(drop=True)
    return p


# ---------------------------------------------------------------- 5. 报告
def q(s, x):
    return float(s.quantile(x)) if s.notna().any() else np.nan


def fmt(x, nd=2, pct=False):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return '—'
    return f'{x * 100:.{nd}f}%' if pct else f'{x:.{nd}f}'


def md_table(df: pd.DataFrame, fmts: dict | None = None) -> str:
    fmts = fmts or {}
    cols = list(df.columns)
    lines = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            f = fmts.get(c)
            if f is None:
                cells.append(str(v) if not (isinstance(v, float) and np.isnan(v)) else '—')
            else:
                cells.append(f(v))
        lines.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(lines)


def analyze(p: pd.DataFrame) -> dict:
    T = {}
    tick_order = {t: i for i, t in enumerate(TICKERS)}
    p = p.copy()
    p['year'] = p['date'].dt.year

    # 5.1 覆盖
    cov = []
    for t, g in p.groupby('ticker'):
        cov.append(dict(ticker=t, n=len(g), start=g['date'].min().date(), end=g['date'].max().date(),
                        n_2019=int((g.year == 2019).sum()), n_2020_23_per_yr=round(g[g.year.between(2020, 2023)].groupby('year').size().mean(), 0) if (g.year.between(2020, 2023)).any() else np.nan,
                        n_2024_26_per_yr=round(g[g.year.between(2024, 2026)].groupby('year').size().mean(), 0) if (g.year.between(2024, 2026)).any() else np.nan,
                        iv60_cov=g['iv60'].notna().mean(), iv60_bracketed_cov=(g['iv60_bracketed'] == True).mean(),
                        skew_cov=g['skew_25d'].notna().mean(),
                        pct252_start=g.loc[g['iv30_pct_252obs'].notna(), 'date'].min().date() if g['iv30_pct_252obs'].notna().any() else None,
                        pct126_start=g.loc[g['iv30_pct_126obs'].notna(), 'date'].min().date() if g['iv30_pct_126obs'].notna().any() else None,
                        har_cov=g['har_rv_fcst21'].notna().mean(), expost_cov=g['vrp_expost'].notna().mean(),
                        spot_cov=g['spot_parity'].notna().mean(), n_abs_skew_gt_0p3=int((g['skew_25d'].abs() > 0.3).sum()),
                        share_next_earn_unconfirmed=(g['next_earnings_confirmed'] == False).mean()))
    T['coverage'] = pd.DataFrame(cov).sort_values('ticker', key=lambda s: s.map(tick_order))

    # 5.2 描述统计
    des = []
    for t, g in p.groupby('ticker'):
        des.append(dict(ticker=t, n=len(g),
                        iv30_p10=q(g.iv30, .1), iv30_p50=q(g.iv30, .5), iv30_p90=q(g.iv30, .9),
                        skew_p10=q(g.skew_25d, .1), skew_p50=q(g.skew_25d, .5), skew_p90=q(g.skew_25d, .9),
                        term_p10=q(g.term_slope, .1), term_p50=q(g.term_slope, .5), term_p90=q(g.term_slope, .9),
                        ivrv63_p10=q(g.iv_over_rv63, .1), ivrv63_p50=q(g.iv_over_rv63, .5), ivrv63_p90=q(g.iv_over_rv63, .9),
                        ivrv21_p50=q(g.iv_over_rv21, .5),
                        vrpx_p10=q(g.vrp_exante, .1), vrpx_p50=q(g.vrp_exante, .5), vrpx_p90=q(g.vrp_exante, .9),
                        vrpp_p10=q(g.vrp_expost, .1), vrpp_p50=q(g.vrp_expost, .5), vrpp_p90=q(g.vrp_expost, .9),
                        vrpp_share_pos=(g.vrp_expost > 0).sum() / g.vrp_expost.notna().sum(),
                        e30_rate=g.earnings_in_30d.mean(), e60_rate=g.earnings_in_60d.mean()))
    T['describe'] = pd.DataFrame(des).sort_values('ticker', key=lambda s: s.map(tick_order))

    # 5.3 触发频率（分母 = 该信号可用的观测）
    freq = []
    for t, g in p.groupby('ticker'):
        row = dict(ticker=t, n=len(g))
        for col, desc, fn in TRIGGERS:
            v = fn(g)
            avail = v.notna() & g[_src_col(col)].notna()
            row[col] = float(v[avail].mean()) if avail.any() else np.nan
            row[col + '_n'] = int(v[avail].sum())
        freq.append(row)
    T['trigger_freq'] = pd.DataFrame(freq).sort_values('ticker', key=lambda s: s.map(tick_order))

    # 5.4 触发 × regime（份额 = 该 regime 内触发观测 / 该 regime 内信号可用观测）
    reg_rows = []
    for (t, rg), g in p.groupby(['ticker', 'regime']):
        row = dict(ticker=t, regime=rg, n=len(g))
        for col in ['trig_ivpct252_80', 'trig_ivrv63_1p2', 'trig_vrp_5pt', 'trig_term_inv', 'earnings_in_30d']:
            avail = g[_src_col(col)].notna()
            row[col] = float(g.loc[avail, col].mean()) if avail.any() else np.nan
            row[col + '_n'] = int(g.loc[avail, col].sum())
        reg_rows.append(row)
    reg = pd.DataFrame(reg_rows)
    reg['regime'] = pd.Categorical(reg['regime'], [r[0] for r in REGIMES], ordered=True)
    T['trigger_regime'] = reg.sort_values(['ticker', 'regime'], key=lambda s: s.map(tick_order) if s.name == 'ticker' else s).reset_index(drop=True)

    # 5.5 财报主导性
    dom = []
    for t, g in p.groupby('ticker'):
        for col in ['trig_ivpct252_80', 'trig_ivpct126_80', 'trig_ivrv63_1p2', 'trig_vrp_5pt', 'trig_vrp_10pt', 'trig_term_inv', 'trig_skew_pos']:
            a = g[g[_src_col(col)].notna()]
            if len(a) == 0:
                continue
            e30 = a['earnings_in_30d'].astype(bool)
            tr = a[col].astype(bool)
            p_e = e30.mean()
            p_t = tr.mean()
            p_t_e = tr[e30].mean() if e30.any() else np.nan
            p_t_ne = tr[~e30].mean() if (~e30).any() else np.nan
            p_e_t = e30[tr].mean() if tr.any() else np.nan
            dom.append(dict(ticker=t, trigger=col, n=len(a), n_trig=int(tr.sum()),
                            base_e30=p_e, p_trig=p_t, p_e30_given_trig=p_e_t,
                            p_trig_given_e30=p_t_e, p_trig_given_noe30=p_t_ne,
                            lift=p_t_e / p_t_ne if p_t_ne and p_t_ne > 0 else np.nan,
                            n_trig_outside_e30=int((tr & ~e30).sum()),
                            spearman_vs_days_to_earn=a[_src_col(col)].corr(a['days_to_next_earnings'], method='spearman')))
    T['earnings_dom'] = pd.DataFrame(dom)

    # 5.6 两两相关（每只 Spearman，取各只中位数；另给合并）
    mats = []
    for t, g in p.groupby('ticker'):
        if len(g) < 200:
            continue
        mats.append(g[CONT_SIGNALS].corr(method='spearman'))
    T['corr_median'] = pd.concat(mats).groupby(level=0).median().loc[CONT_SIGNALS, CONT_SIGNALS]
    T['corr_pooled'] = p[CONT_SIGNALS].corr(method='spearman')
    T['corr_by_ticker'] = pd.concat({t: g[CONT_SIGNALS].corr(method='spearman') for t, g in p.groupby('ticker')}, names=['ticker', 'signal'])

    # 5.7 HAR 样本外（在 IV 观测日上，目标 rv_fwd21）
    oos = []
    for t, g in p.groupby('ticker'):
        a = g.dropna(subset=['rv_fwd21', 'har_rv_fcst21', 'rv21', 'iv30', 'hv30'])
        y = a['rv_fwd21']
        row = dict(ticker=t, n=len(a))
        for name in ['har_rv_fcst21', 'rv21', 'hv30', 'iv30']:
            err = a[name] - y
            row[f'rmse_{name}'] = float(np.sqrt((err ** 2).mean()))
            row[f'bias_{name}'] = float(err.mean())
            row[f'corr_{name}'] = float(a[name].corr(y))
        oos.append(row)
    T['har_oos'] = pd.DataFrame(oos).sort_values('ticker', key=lambda s: s.map(tick_order))

    # 5.7b HAR / iv30 / rv21 对未来 21 日 RV 的偏差，按 regime（单位波动率点）
    hb = p.dropna(subset=['rv_fwd21']).copy()
    hb['e_har'] = (hb['har_rv_fcst21'] - hb['rv_fwd21']) * 100
    hb['e_iv30'] = (hb['iv30'] - hb['rv_fwd21']) * 100
    hb['e_rv21'] = (hb['rv21'] - hb['rv_fwd21']) * 100
    hbr = hb.groupby(['ticker', 'regime']).agg(n=('e_har', 'size'), e_har=('e_har', 'mean'), e_iv30=('e_iv30', 'mean'), e_rv21=('e_rv21', 'mean')).reset_index()
    hbr['regime'] = pd.Categorical(hbr['regime'], [r[0] for r in REGIMES], ordered=True)
    T['har_bias_regime'] = hbr.sort_values(['ticker', 'regime'], key=lambda s: s.map(tick_order) if s.name == 'ticker' else s).reset_index(drop=True)

    # 5.8 【ex-post】触发日 vs 非触发日的 vrp_expost
    xp = []
    for t, g in p.groupby('ticker'):
        for col in ['trig_ivpct252_80', 'trig_ivrv63_1p2', 'trig_vrp_5pt', 'trig_term_inv', 'trig_skew_pos', 'earnings_in_30d']:
            a = g.dropna(subset=['vrp_expost', _src_col(col)])
            tr = a[col].astype(bool)
            if tr.sum() < 10 or (~tr).sum() < 10:
                continue
            xp.append(dict(ticker=t, trigger=col, n_trig=int(tr.sum()), n_non=int((~tr).sum()),
                           vrp_expost_trig=a.loc[tr, 'vrp_expost'].mean(), vrp_expost_non=a.loc[~tr, 'vrp_expost'].mean(),
                           share_pos_trig=(a.loc[tr, 'vrp_expost'] > 0).mean(), share_pos_non=(a.loc[~tr, 'vrp_expost'] > 0).mean(),
                           rv_fwd21_trig=a.loc[tr, 'rv_fwd21'].mean(), rv_fwd21_non=a.loc[~tr, 'rv_fwd21'].mean(),
                           iv30_trig=a.loc[tr, 'iv30'].mean(), iv30_non=a.loc[~tr, 'iv30'].mean()))
    T['expost'] = pd.DataFrame(xp)

    # 5.9 触发段（连续观测，间隔 >10 日历日算新段）
    ep = []
    for t, g in p.groupby('ticker'):
        for col in ['trig_ivpct252_80', 'trig_ivrv63_1p2', 'trig_vrp_5pt']:
            d = g.loc[g[col].astype(bool), 'date'].sort_values()
            if len(d) == 0:
                ep.append(dict(ticker=t, trigger=col, n_trig_obs=0, n_episodes=0, median_len_obs=np.nan, median_len_days=np.nan))
                continue
            new = d.diff().dt.days.fillna(999) > 10
            eid = new.cumsum()
            grp = d.groupby(eid.values)
            lens = grp.size()
            span = grp.agg(lambda s: (s.max() - s.min()).days + 1)
            ep.append(dict(ticker=t, trigger=col, n_trig_obs=len(d), n_episodes=int(len(lens)),
                           median_len_obs=float(lens.median()), median_len_days=float(span.median()),
                           max_len_days=int(span.max())))
    T['episodes'] = pd.DataFrame(ep)
    return T


def har_variants(p: pd.DataFrame) -> pd.DataFrame:
    """§7 对照：基线（扩展窗 d/w/m）vs 滚动 750 样本 vs 加季度分量，在 IV 观测日上对 rv_fwd21 的 RMSE/偏差。"""
    px = pd.read_csv(DATA / 'prices_close.csv', parse_dates=['date']).set_index('date').sort_index()
    rows = []
    for t in TICKERS:
        s = px[t].dropna()
        r = np.log(s / s.shift(1)).dropna()
        g = p[(p['ticker'] == t) & p['rv_fwd21'].notna()].set_index('date')
        fcs = {'expanding_dwm': g['har_rv_fcst21'],
               'rolling750_dwm': pd.Series(har_forecast(r.to_numpy(), win=750)[0], index=r.index).reindex(g.index),
               'expanding_dwmq': pd.Series(har_forecast(r.to_numpy(), quarterly=True)[0], index=r.index).reindex(g.index),
               'iv30': g['iv30'], 'rv21': g['rv21']}
        for name, fc in fcs.items():
            err = fc - g['rv_fwd21']
            rows.append(dict(ticker=t, model=name, n=int(err.notna().sum()), rmse_pt=float(np.sqrt((err ** 2).mean()) * 100),
                             bias_pt=float(err.mean() * 100), corr=float(fc.corr(g['rv_fwd21']))))
    return pd.DataFrame(rows)


def _src_col(trig_col: str) -> str:
    return {'trig_ivpct252_80': 'iv30_pct_252obs', 'trig_ivpct126_80': 'iv30_pct_126obs',
            'trig_ivrv63_1p2': 'iv_over_rv63', 'trig_ivrv63_1p5': 'iv_over_rv63',
            'trig_vrp_5pt': 'vrp_exante', 'trig_vrp_10pt': 'vrp_exante',
            'trig_skew_pos': 'skew_25d', 'trig_term_inv': 'term_slope',
            'earnings_in_30d': 'days_to_next_earnings'}[trig_col]


def write_report(p: pd.DataFrame, T: dict) -> None:
    pc = lambda x: fmt(x, 1, pct=True)
    pc0 = lambda x: fmt(x, 0, pct=True)
    f2 = lambda x: fmt(x, 2)
    pt = lambda x: '—' if not np.isfinite(x) else f'{x * 100:+.1f}'   # 小数 → 波动率点
    pt1 = lambda x: '—' if not np.isfinite(x) else f'{x:+.1f}'        # 已是波动率点
    f1 = lambda x: f'{x:.1f}'
    f0 = lambda x: f'{x:.0f}'
    five = ['NVDA', 'GOOGL', 'MU', 'INTC', 'LITE']
    J = lambda vals: '/'.join(vals)
    dom = T['earnings_dom']
    D = {k: dom[dom.trigger == k].set_index('ticker') for k in dom.trigger.unique()}
    fr = T['trigger_freq'].set_index('ticker')
    xp = T['expost']
    XP = {k: xp[xp.trigger == k].set_index('ticker') for k in xp.trigger.unique()}
    oos = T['har_oos'].set_index('ticker')
    cm = T['corr_median']
    reg = T['trigger_regime']
    R = lambda t, rg, col: reg[(reg.ticker == t) & (reg.regime == rg)][col].iloc[0]
    hb = T['har_bias_regime']
    HB = lambda t, rg, col: hb[(hb.ticker == t) & (hb.regime == rg)][col].iloc[0]
    ep = T['episodes']
    E = {k: ep[ep.trigger == k].set_index('ticker') for k in ep.trigger.unique()}
    hv = T['har_variants']
    HV = lambda m, t: hv[(hv.model == m) & (hv.ticker == t)]['bias_pt'].iloc[0]
    desc = {c: d for c, d, _ in TRIGGERS}
    # 结论 2 用：三类触发的 (触发 − 非触发) 事后 VRP 差，pt
    _dd = pd.concat({k: (XP[k].loc[five, 'vrp_expost_trig'] - XP[k].loc[five, 'vrp_expost_non']) * 100
                     for k in ['trig_ivrv63_1p2', 'trig_ivpct252_80', 'trig_vrp_5pt']})
    dmed, dmax = float(_dd.abs().median()), float(_dd.abs().max())
    _k, _t = _dd.abs().idxmax()
    dmax_where = f"{_t} {desc[_k].split(' ')[0]}"

    L = []
    A = L.append
    A('# Phase B / S：“期权贵”信号面板（无前视）')
    A('')
    A(f'日期 2026-09-27。脚本 `src/phaseB/build_signals.py`，面板 `research/phaseB/signals_daily.csv`（{len(p):,} 行 × {p.shape[1]} 列），'
      f'本文每张表对应 `research/phaseB/S_*.csv`，全部可重现。只写改变 B-1 设计的内容；数字顺序均为 NVDA/GOOGL/MU/INTC/LITE（TSM 见表）。')
    A('')
    A('## 0. 结论（改变 B-1 设计的六点）')
    A('')
    A("1. **所有“期权贵”信号都被财报主导。** 触发日里 30 日内有财报的比例（基准率 ≈34%）："
      f"iv30_pct_252obs≥80 为 {J(pc0(D['trig_ivpct252_80'].loc[t, 'p_e30_given_trig']) for t in five)}，"
      f"iv_over_rv63≥1.2 为 {J(pc0(D['trig_ivrv63_1p2'].loc[t, 'p_e30_given_trig']) for t in five)}，"
      f"vrp_exante≥5pt 为 {J(pc0(D['trig_vrp_5pt'].loc[t, 'p_e30_given_trig']) for t in five)}；"
      f"财报窗内触发概率是窗外的 {J(f1(D['trig_ivpct252_80'].loc[t, 'lift']) for t in five)} / "
      f"{J(f1(D['trig_ivrv63_1p2'].loc[t, 'lift']) for t in five)} / {J(f1(D['trig_vrp_5pt'].loc[t, 'lift']) for t in five)} 倍。"
      "机制是机械的：财报前 IV 抬升直接进入 iv30，而 rv63 与 HAR 都是回看量。财报窗外剩余触发观测数："
      f"pct {J(str(int(D['trig_ivpct252_80'].loc[t, 'n_trig_outside_e30'])) for t in five)}、"
      f"iv/rv {J(str(int(D['trig_ivrv63_1p2'].loc[t, 'n_trig_outside_e30'])) for t in five)}、"
      f"vrp {J(str(int(D['trig_vrp_5pt'].loc[t, 'n_trig_outside_e30'])) for t in five)}。"
      "**B-1 必须按 earnings_in_30d 分层**，否则回答的只是“财报前卖 call 行不行”。")
    A("2. **事前“贵”不预示事后贵；无条件 VRP 均值≈0。**【ex-post】触发日 vs 非触发日的 iv30 − 未来 21 日 RV（pt）："
      f"iv_over_rv63≥1.2 为 {J(pt(XP['trig_ivrv63_1p2'].loc[t, 'vrp_expost_trig']) for t in five)}（非触发 {J(pt(XP['trig_ivrv63_1p2'].loc[t, 'vrp_expost_non']) for t in five)}），"
      f"pct252≥80 为 {J(pt(XP['trig_ivpct252_80'].loc[t, 'vrp_expost_trig']) for t in five)}（{J(pt(XP['trig_ivpct252_80'].loc[t, 'vrp_expost_non']) for t in five)}），"
      f"vrp≥5pt 为 {J(pt(XP['trig_vrp_5pt'].loc[t, 'vrp_expost_trig']) for t in five)}（{J(pt(XP['trig_vrp_5pt'].loc[t, 'vrp_expost_non']) for t in five)}）——符号在各只间不一致，|触发 − 非触发| 中位 {dmed:.1f} pt、最大 {dmax:.1f} pt（{dmax_where}）；"
      f"vrp_expost 与三个事前信号的 Spearman 为 {cm.loc['vrp_expost', 'iv_over_rv63']:.2f} / {cm.loc['vrp_expost', 'iv30_pct_252obs']:.2f} / {cm.loc['vrp_expost', 'vrp_exante']:.2f}（≈0）。"
      f"无条件：mean(iv30 − rv_fwd21) = {J(pt1(oos.loc[t, 'bias_iv30'] * 100) for t in five)} pt，中位数 "
      f"{J(pt(T['describe'].set_index('ticker').loc[t, 'vrpp_p50']) for t in five)} pt。即 2019–26 这些名字的 30 日 IV 平均是未来 RV 的**无偏**预测，"
      "没有系统性的波动率溢价可收；卖 vol 的形态是“常赢小、偶输大”（中位数 > 均值），与 Phase A 的 covered call 盈亏同构。")
    A("3. **vrp_exante 在 2025–今是模型伪影，会把触发集中到抛物线段。** HAR 在 IV 观测日低估未来 RV "
      f"{J(pt1(oos.loc[t, 'bias_har_rv_fcst21'] * 100) for t in five)} pt，且集中在 2025–今："
      f"MU/INTC/LITE 分别 {J(pt1(HB(t, '2025-今', 'e_har')) for t in ['MU', 'INTC', 'LITE'])} pt（iv30 同期 {J(pt1(HB(t, '2025-今', 'e_iv30')) for t in ['MU', 'INTC', 'LITE'])}）。"
      f"于是 vrp_exante≥5pt 在 2025–今触发了 MU/INTC/LITE {J(pc0(R(t, '2025-今', 'trig_vrp_5pt')) for t in ['MU', 'INTC', 'LITE'])} 的观测——恰是 Phase A 亏损最重的段。"
      f"换滚动窗（750 样本）只把 NVDA/GOOGL 的 bias 拉回 {J(pt1(HV('rolling750_dwm', t)) for t in ['NVDA', 'GOOGL'])}，MU/INTC/LITE 仍 "
      f"{J(pt1(HV('rolling750_dwm', t)) for t in ['MU', 'INTC', 'LITE'])} pt；加季度分量 {J(pt1(HV('expanding_dwmq', t)) for t in ['MU', 'INTC', 'LITE'])}（§7 变体表，RMSE 同量级）。"
      f"模型无关的 iv_over_rv63≥1.2 在同段份额为 {J(pc0(R(t, '2025-今', 'trig_ivrv63_1p2')) for t in ['MU', 'INTC', 'LITE'])}，不集中。"
      "B-1 不要用 vrp_exante 固定阈值作主触发。")
    A("4. **信号只有两族加两个附属，B-1 每族取一个。** A 族 = {iv30, iv30_pct_252/126, vrp_exante}（各只 Spearman 中位 "
      f"{cm.loc['iv30', 'iv30_pct_252obs']:.2f}/{cm.loc['iv30', 'vrp_exante']:.2f}/{cm.loc['iv30_pct_252obs', 'vrp_exante']:.2f}）；"
      f"B 族 = {{iv_over_rv21, iv_over_rv63}}（{cm.loc['iv_over_rv21', 'iv_over_rv63']:.2f}；与 A 族 {cm.loc['iv_over_rv63', 'iv30_pct_252obs']:.2f}–{cm.loc['iv_over_rv63', 'vrp_exante']:.2f}）；"
      f"term_slope 倒挂 ≈ 财报（lift {dom[dom.trigger == 'trig_term_inv'].set_index('ticker').loc[five, 'lift'].min():.0f}–{dom[dom.trigger == 'trig_term_inv'].set_index('ticker').loc[five, 'lift'].max():.0f}，与 pct {cm.loc['term_slope', 'iv30_pct_252obs']:.2f}），且只有 56% 覆盖；"
      f"skew_25d 与一切无关（|ρ| ≤ {cm.loc['skew_25d'].drop('skew_25d').abs().max():.2f}）、与财报无关（lift "
      f"{dom[dom.trigger == 'trig_skew_pos'].set_index('ticker').loc[five, 'lift'].min():.1f}–{dom[dom.trigger == 'trig_skew_pos'].set_index('ticker').loc[five, 'lift'].max():.1f}），是唯一独立信息，但有单合约异常值。"
      "建议 A 族用 iv30_pct_252obs、B 族用 iv_over_rv63。")
    A("5. **反向假设的初读（§4）。** pct252≥80 的触发在 NVDA 集中于 2022（"
      f"{pc0(R('NVDA', '2022', 'trig_ivpct252_80'))}，熊市高 IV，不是抛物线段），2023–24 只有 {pc0(R('NVDA', '2023-2024', 'trig_ivpct252_80'))}；"
      f"MU/LITE 在 2025–今为 {pc0(R('MU', '2025-今', 'trig_ivpct252_80'))}/{pc0(R('LITE', '2025-今', 'trig_ivpct252_80'))}（抛物线段，全样本 "
      f"{pc0(fr.loc['MU', 'trig_ivpct252_80'])}/{pc0(fr.loc['LITE', 'trig_ivpct252_80'])}）。iv_over_rv63≥1.2 在 NVDA 2023–24 {pc0(R('NVDA', '2023-2024', 'trig_ivrv63_1p2'))}、"
      f"MU 2025–今 {pc0(R('MU', '2025-今', 'trig_ivrv63_1p2'))}、LITE {pc0(R('LITE', '2025-今', 'trig_ivrv63_1p2'))}，均不高于全样本。"
      "即 IV 分位触发对 MU/LITE 的抛物线段有正暴露、IV/RV 触发没有——两类都要报，且要与 Phase A 的“被行权+一年未回落”事件交叉。")
    A("6. **有效样本按段算。** iv_over_rv63≥1.2 的触发在各只聚成 "
      f"{J(str(int(E['trig_ivrv63_1p2'].loc[t, 'n_episodes'])) for t in five)} 段（中位每段 {J(f0(E['trig_ivrv63_1p2'].loc[t, 'median_len_days']) for t in five)} 日历日），"
      f"pct252≥80 为 {J(str(int(E['trig_ivpct252_80'].loc[t, 'n_episodes'])) for t in five)} 段；分层后每格只剩几段到二十几段，显著性以段为单位。"
      f"TSM 只有 {int(fr.loc['TSM', 'n'])} 个观测（2019-05→2020-12，DoltHub 2020-12 后无 ADR），占组合 52% 权重的名字在 Phase B 只能描述。")
    A('')
    A('## 1. 面板口径与覆盖')
    A('')
    A('- 日期集 = 主表 `iv30_daily_master.csv` 中 `source_category ∈ {direct_db, chain_computed}` 的行（DoltHub `iv_current` 30 天 IV 指数 + 95 个链插值日）；proxy 行不进面板。'
      '2019 周频（周六戳已映射到周五）、2020–23 每周约 3 点、2024 年中起逐日。')
    A('- **iv60 不取主表**：主表 iv60 有 84% 是 proxy 模型填充（`iv60_source=proxy`）。改用链推算 `dolthub_chain_iv_daily_v2.csv` 的 `iv60_kept`（60 日被两侧到期日夹住时方差插值；否则最长到期日在 60±10 日内取其 ATM IV，`iv60_bracketed=False`）。'
      '库早期每日只留 3–4 个到期日、最长 42–58 DTE，所以 iv60/term_slope 覆盖约 56%，其中夹住插值只占约 20%。')
    A('- rv = 复权收盘对数收益 rolling std(ddof=1)×√252，窗口 30 时与供应商 hv30 四位小数一致（MAD 0.0003），收益口径经验证。`spot_parity/close_adj` 为分段常数（NVDA 40→10→1），确认两者只差拆股因子。')
    A('- HAR-RV：每只扩展窗、每日重拟合 OLS，y = 未来 21 日 RV，x = |r_t|、5 日 RMS、22 日 RMS（年化）；训练集只含目标窗到 t 已完全实现的样本；≥500 样本后输出。')
    A('- 百分位按**观测数**：2020–23 的 252 个观测约跨 1.7 年；<60 个先行观测为 NaN。')
    A('- 财报距离用日历日、含估算日期（`next_earnings_confirmed` 标注）；用的是事后确认的实际日期（轻微前视，误差通常 ≤1 周）。AMC 事件在当日收盘时算“在前方”（days_to_next=0）。')
    A('')
    cov = T['coverage']
    A(md_table(cov[['ticker', 'n', 'start', 'end', 'n_2019', 'n_2020_23_per_yr', 'n_2024_26_per_yr', 'iv60_cov', 'iv60_bracketed_cov', 'pct252_start', 'har_cov', 'expost_cov', 'n_abs_skew_gt_0p3', 'share_next_earn_unconfirmed']],
                 {'iv60_cov': pc0, 'iv60_bracketed_cov': pc0, 'har_cov': pc0, 'expost_cov': pc0, 'share_next_earn_unconfirmed': pc,
                  'n_2020_23_per_yr': lambda x: fmt(x, 0), 'n_2024_26_per_yr': lambda x: fmt(x, 0)}))
    A('')
    A('`n_abs_skew_gt_0p3` = |skew_25d|>0.3 的观测数（供应商单合约 IV 噪声/财报周异常，未剔除，B-1 用 skew 时应 winsorize）。`share_next_earn_unconfirmed` = 下一财报日为估算的观测比例（只在样本末尾）。')
    A('')
    A('## 2. 描述统计（按只；p10 / p50 / p90）')
    A('')
    de = T['describe']
    rows = []
    for _, r in de.iterrows():
        rows.append(dict(ticker=r.ticker, n=int(r.n),
                         iv30=f"{r.iv30_p10:.2f} / {r.iv30_p50:.2f} / {r.iv30_p90:.2f}",
                         skew_25d=f"{r.skew_p10 * 100:+.1f} / {r.skew_p50 * 100:+.1f} / {r.skew_p90 * 100:+.1f}",
                         term_slope=f"{r.term_p10 * 100:+.1f} / {r.term_p50 * 100:+.1f} / {r.term_p90 * 100:+.1f}" if np.isfinite(r.term_p50) else '—',
                         iv_over_rv63=f"{r.ivrv63_p10:.2f} / {r.ivrv63_p50:.2f} / {r.ivrv63_p90:.2f}",
                         iv_over_rv21_p50=f"{r.ivrv21_p50:.2f}",
                         vrp_exante=f"{r.vrpx_p10 * 100:+.1f} / {r.vrpx_p50 * 100:+.1f} / {r.vrpx_p90 * 100:+.1f}",
                         vrp_expost_ex_post=f"{r.vrpp_p10 * 100:+.1f} / {r.vrpp_p50 * 100:+.1f} / {r.vrpp_p90 * 100:+.1f}",
                         share_vrp_expost_pos=pc0(r.vrpp_share_pos), e30_rate=pc0(r.e30_rate), e60_rate=pc0(r.e60_rate)))
    A(md_table(pd.DataFrame(rows)))
    A('')
    A('skew/term/vrp 单位为波动率点（×100）。skew_25d 中位数全部为负（put 贵于 call，正常偏度）。iv_over_rv63 中位数 ≈1.0。'
      'vrp_expost（ex-post）中位数 ' + f"{pt(de.set_index('ticker').loc[five, 'vrpp_p50'].min())}~{pt(de.set_index('ticker').loc[five, 'vrpp_p50'].max())} pt 但均值 ≈0（§7 的 bias iv30），正比例 "
      + '–'.join(pc0(x) for x in [de.vrpp_share_pos.min(), de.vrpp_share_pos.max()]) + '：分布右偏、无系统性溢价。')
    A('')
    A('## 3. 触发频率（占该信号可用观测；括号 = 触发观测数）')
    A('')
    rows = []
    for _, r in T['trigger_freq'].iterrows():
        row = dict(ticker=r.ticker, n=int(r.n))
        for col, d_, _ in TRIGGERS:
            row[d_] = f"{pc0(r[col])} ({int(r[col + '_n'])})" if np.isfinite(r[col]) else '—'
        rows.append(row)
    A(md_table(pd.DataFrame(rows)))
    A('')
    A('pct≥80 的频率在 MU/INTC/LITE 为 30–35%（平稳序列应 ≈20%）：IV 水平 2025–26 单边上行。vrp_exante≥5pt 高达 33–51%，见 §7 的 HAR 偏差。')
    A('')
    A('## 4. 触发 × regime（份额 = regime 内触发观测 / regime 内可用观测）')
    A('')
    for col, name in [('trig_ivpct252_80', 'iv30_pct_252obs ≥ 80'), ('trig_ivrv63_1p2', 'iv_over_rv63 ≥ 1.2'), ('trig_vrp_5pt', 'vrp_exante ≥ 5pt'), ('earnings_in_30d', '30 日内财报（基准）')]:
        pv = reg.pivot(index='ticker', columns='regime', values=col).reindex(TICKERS)
        pn = reg.pivot(index='ticker', columns='regime', values=col + '_n').reindex(TICKERS)
        tbl = pv.copy().astype(object)
        for i in tbl.index:
            for c in tbl.columns:
                v = pv.loc[i, c]
                tbl.loc[i, c] = f"{pc0(v)} ({int(pn.loc[i, c])})" if np.isfinite(v) else '—'
        A(f'**{name}**')
        A('')
        A(md_table(tbl.reset_index()))
        A('')
    A('见结论 5：IV 分位触发在 NVDA 落在 2022 熊市、在 MU/LITE 落在 2025–今抛物线段；IV/RV 触发在各 regime 分布平坦；vrp_exante 触发 2025–今的集中是 HAR 低估造成的（§7）。')
    A('')
    A('## 5. 财报主导性')
    A('')
    A('P(E30|trig) = 触发日里 30 日内有财报的比例；lift = P(trig|E30) / P(trig|¬E30)；n_trig_outside_e30 = 财报窗外触发观测数；最后一列 = 信号原值与 days_to_next_earnings 的 Spearman。')
    A('')
    for col, name in [('trig_ivpct252_80', 'iv30_pct_252obs ≥ 80'), ('trig_ivpct126_80', 'iv30_pct_126obs ≥ 80'),
                      ('trig_ivrv63_1p2', 'iv_over_rv63 ≥ 1.2'), ('trig_vrp_5pt', 'vrp_exante ≥ 5pt'), ('trig_term_inv', 'term_slope ≤ −2pt'), ('trig_skew_pos', 'skew_25d ≥ 0')]:
        d = dom[dom.trigger == col].set_index('ticker').reindex([t for t in TICKERS if t in dom[dom.trigger == col].ticker.values])
        tbl = d[['n', 'n_trig', 'base_e30', 'p_e30_given_trig', 'p_trig_given_e30', 'p_trig_given_noe30', 'lift', 'n_trig_outside_e30', 'spearman_vs_days_to_earn']].reset_index()
        A(f'**{name}**')
        A('')
        A(md_table(tbl, {'base_e30': pc0, 'p_e30_given_trig': pc0, 'p_trig_given_e30': pc0, 'p_trig_given_noe30': pc0, 'lift': f2, 'spearman_vs_days_to_earn': f2}))
        A('')
    A('读法：三类“贵”信号（IV 分位、IV/RV、vrp_exante）都是财报驱动（lift 2–10 倍；原值与 days_to_next_earnings 的 Spearman −0.3~−0.7），倒挂更是（lift 7–25，倒挂几乎就是“财报在近月内”）；'
      '只有 skew_25d 与财报无关（lift 0.7–1.6、Spearman ≈0）。机制：财报前 IV 抬升 5–15 pt 直接进入 iv30，而 rv63 与 HAR 都是回看量，比值和差值同步抬升。')
    A('')
    A('## 6. 信号两两相关（各只 Spearman 的中位数；TSM 因样本短不计）')
    A('')
    cmr = cm.copy().round(2)
    A(md_table(cmr.reset_index().rename(columns={'index': 'signal'}), {c: f2 for c in cmr.columns}))
    A('')
    A('两族结构见结论 4。vrp_expost（ex-post）一行全部 |ρ| ≤ 0.15：没有任何事前信号在观测层面预测事后 VRP。'
      'iv30 水平与 iv_over_rv63 的 ρ 只有 ' + f"{cm.loc['iv30', 'iv_over_rv63']:.2f}" + '——高 IV 不等于相对贵。逐只矩阵见 `S_signal_corr_by_ticker.csv`。')
    A('')
    A('## 7. HAR-RV 样本外表现（IV 观测日；目标 = 未来 21 日 RV；单位波动率点）')
    A('')
    oo = T['har_oos'].copy()
    tbl = oo[['ticker', 'n']].copy()
    for name, lab in [('har_rv_fcst21', 'HAR'), ('rv21', 'rv21'), ('hv30', 'hv30'), ('iv30', 'iv30')]:
        tbl[f'RMSE {lab}'] = (oo[f'rmse_{name}'] * 100).round(1)
        tbl[f'bias {lab}'] = (oo[f'bias_{name}'] * 100).round(1)
        tbl[f'corr {lab}'] = oo[f'corr_{name}'].round(2)
    A(md_table(tbl))
    A('')
    A('**按 regime 的偏差（预测 − 实际，pt；格子 = HAR / iv30 / rv21）**')
    A('')
    piv = {}
    for t in TICKERS:
        piv[t] = {}
        for rg in [r[0] for r in REGIMES]:
            sub = hb[(hb.ticker == t) & (hb.regime == rg)]
            piv[t][rg] = '—' if sub.empty else f"{sub.e_har.iloc[0]:+.1f} / {sub.e_iv30.iloc[0]:+.1f} / {sub.e_rv21.iloc[0]:+.1f}"
    A(md_table(pd.DataFrame(piv).T.reset_index().rename(columns={'index': 'ticker'})))
    A('')
    A('**变体对照（同一 IV 观测日样本）**')
    A('')
    hvt = hv.pivot(index='model', columns='ticker', values='rmse_pt').reindex(columns=TICKERS).round(1)
    hvb = hv.pivot(index='model', columns='ticker', values='bias_pt').reindex(columns=TICKERS).round(1)
    tbl = pd.DataFrame({t: [f"{hvt.loc[m, t]:.1f} / {hvb.loc[m, t]:+.1f}" for m in hvt.index] for t in TICKERS}, index=hvt.index)
    A(md_table(tbl.reset_index().rename(columns={'index': 'model（RMSE / bias）'})))
    A('')
    A('HAR 的 RMSE 略优于 rv21/hv30，但系统性低估（负 bias），低估集中在 2025–今（MU/INTC/LITE −12~−25 pt）：扩展窗把预测拉向长期均值，跟不上抛物线段的波动上台阶；'
      '滚动窗/季度分量不能修复。iv30 是四者中相关最高、整体最接近无偏的预测（NVDA/GOOGL/LITE bias ≈0，MU/INTC −2~−4）。'
      '因此 vrp_exante = iv30 − HAR 的“正溢价”很大一部分是 HAR 的低估，尤其在 2025–今；作为触发只能用它自身的滚动分位，不能用固定阈值。')
    A('')
    A('## 8. 【ex-post】触发日 vs 非触发日：iv30 − 未来 21 日 RV（波动率点）')
    A('')
    xpp = xp.copy()
    xpp['trigger'] = xpp['trigger'].map(desc)
    for c in ['vrp_expost_trig', 'vrp_expost_non', 'rv_fwd21_trig', 'rv_fwd21_non', 'iv30_trig', 'iv30_non']:
        xpp[c] = (xpp[c] * 100).round(1)
    A(md_table(xpp[['ticker', 'trigger', 'n_trig', 'n_non', 'iv30_trig', 'iv30_non', 'rv_fwd21_trig', 'rv_fwd21_non', 'vrp_expost_trig', 'vrp_expost_non', 'share_pos_trig', 'share_pos_non']],
               {'share_pos_trig': pc0, 'share_pos_non': pc0}))
    A('')
    e30 = XP['earnings_in_30d']
    n_tk = xp['ticker'].nunique()
    hi_all = [k for k in XP if int((XP[k]['vrp_expost_trig'] > XP[k]['vrp_expost_non']).sum()) == len(XP[k]) == n_tk]
    A(f'触发日的 iv30 确实更高（iv30_trig > iv30_non），但 rv_fwd21 也同步更高——“贵”的 IV 大多被随后的实际波动兑现。在全部 {n_tk} 只上事后 VRP 都更高的条件只有 '
      + '、'.join(desc[k] for k in hi_all) + f'（earnings_in_30d：' + J(f"{t} {pt(e30.loc[t, 'vrp_expost_trig'])} vs {pt(e30.loc[t, 'vrp_expost_non'])}" for t in five)
      + '）——倒挂本身就是“财报在近月内”（§5 lift 7–25），两者是同一件事：财报事件溢价平均被高估，这是事件溢价而不是 IV 水平信号。'
      ' iv_over_rv63≥1.2 在 MU/INTC/LITE 上事后 VRP 反而更低：IV/RV 高常常是 rv63 处于低位而随后回升（RV 均值回复）。')
    A('')
    A('## 9. 触发段（连续触发观测，间隔 >10 日历日为新段）')
    A('')
    epp = ep.copy()
    epp['trigger'] = epp['trigger'].map(desc)
    A(md_table(epp, {'median_len_obs': lambda x: fmt(x, 0), 'median_len_days': lambda x: fmt(x, 0)}))
    A('')
    A('## 10. 数据质量与限制')
    A('')
    A('- TSM 只有 2019-05→2020-12 的 172 个观测（DoltHub 2020-12 起移出 ADR），占组合 52% 权重的名字在 Phase B 只能做描述，不能做统计推断。')
    A('- 2019–2023 采样稀疏：百分位窗口按观测数，实际跨度 1.7 年；触发段长度用日历日衡量。2024 年中起逐日。')
    A('- iv60/term_slope 覆盖 56%，且其中 64% 为“最近到期日 ATM”而非插值；2019–2023 最长到期日多为 42–51 DTE，term_slope 早期系统性缺失，不宜作主触发。')
    A('- skew_25d 用供应商单合约 IV，存在 |skew|>0.3 的异常观测（§1），用作条件时先 winsorize 到 [−0.15, +0.15]。')
    A('- earnings_in_30d 用事后确认日期（轻微前视）；样本末尾少数观测的下一财报为估算日期。')
    A('- vrp_expost / rv_fwd21 为 ex-post 列，样本最后 21 个交易日为 NaN；只用于归因。')
    A('- HAR 只有日频收盘价可用（无日内 RV），日分量 |r_t| 噪声大；模型在 2025–今系统性低估（§7）。')
    A('')
    A('## 11. 对 B-1 的建议')
    A('')
    A('1. 触发用两个、各来自一族：`iv_over_rv63 ≥ 1.2`（模型无关）与 `iv30_pct_252obs ≥ 80`；每个都按 `earnings_in_30d` 分层成两格报告。vrp_exante 若用，只用其自身滚动分位；term_slope 不用（≈财报且覆盖 56%）。')
    A('2. 既然无条件 mean(iv30 − rv_fwd21) ≈ 0（结论 2），真实权利金平均只是“公允”，备兑 slice 相对持有不动的差异会由触发后 1–2 个月的**价格漂移**决定（Phase A 的结论）；B-1 应同时报告触发子集的前瞻漂移与被行权率，而不只看权利金。')
    A('3. 有效样本按触发段（§9）计，显著性以段为单位；TSM 只描述。')
    A('4. 反向假设：把触发日与 Phase A 的“被行权 + 一年未回落”事件交叉，按 regime 报（§4 已给方向：IV 分位触发对 MU/LITE 抛物线段有正暴露）。')
    A('5. 权利金用链上真实 bid（卖方保守取 bid），行权价用 `spot_parity` 换算成相对比例再映射到复权价：K_adj(t) = close_adj(t) × K / spot_parity(t)。')
    A('')
    A('---')
    A('数据：DoltHub post-no-preference/options（CC BY-SA 4.0）；价格 data/prices_close.csv；财报 data/earnings_dates.csv。')
    (OUT / 'S_signals.md').write_text('\n'.join(L), encoding='utf-8')


def main():
    p = build()
    out = p.copy()
    out['date'] = out['date'].dt.strftime('%Y-%m-%d')
    for c in ['next_earnings_date', 'last_earnings_date']:
        out[c] = pd.to_datetime(out[c]).dt.strftime('%Y-%m-%d')
    out.to_csv(OUT / 'signals_daily.csv', index=False, float_format='%.6g')
    T = analyze(p)
    T['har_variants'] = har_variants(p)
    T['har_variants'].to_csv(OUT / 'S_har_variants.csv', index=False)
    T['har_bias_regime'].to_csv(OUT / 'S_har_bias_regime.csv', index=False)
    T['coverage'].to_csv(OUT / 'S_coverage.csv', index=False)
    T['describe'].to_csv(OUT / 'S_signal_stats.csv', index=False)
    T['trigger_freq'].to_csv(OUT / 'S_trigger_freq.csv', index=False)
    T['trigger_regime'].to_csv(OUT / 'S_trigger_regime.csv', index=False)
    T['earnings_dom'].to_csv(OUT / 'S_earnings_domination.csv', index=False)
    T['corr_median'].to_csv(OUT / 'S_signal_corr_median.csv')
    T['corr_pooled'].to_csv(OUT / 'S_signal_corr_pooled.csv')
    T['corr_by_ticker'].to_csv(OUT / 'S_signal_corr_by_ticker.csv')
    T['har_oos'].to_csv(OUT / 'S_har_oos.csv', index=False)
    T['expost'].to_csv(OUT / 'S_expost_by_trigger.csv', index=False)
    T['episodes'].to_csv(OUT / 'S_trigger_episodes.csv', index=False)
    write_report(p, T)
    print(f'signals_daily.csv rows={len(p)} cols={p.shape[1]}')
    print(p.groupby('ticker').agg(n=('date', 'size'), start=('date', 'min'), end=('date', 'max'),
                                  iv60=('iv60', 'count'), pct252=('iv30_pct_252obs', 'count'),
                                  har=('har_rv_fcst21', 'count'), expost=('vrp_expost', 'count')).to_string())


if __name__ == '__main__':
    main()
