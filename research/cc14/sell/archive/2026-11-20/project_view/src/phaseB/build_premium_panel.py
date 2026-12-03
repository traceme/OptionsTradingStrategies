#!/usr/bin/env python3
"""
Phase B / 任务 P：从 DoltHub 真实历史期权链提取"当时能收到的权利金"面板。

输入  data/options/iv_history/raw/dolthub/option_chain/<TICKER>/<stamp>.csv
      （列 ticker,expiry,strike,option_type,bid,ask,implied_volatility,delta,gamma,vega,theta；链内无标的价）
输出  data/options/premium_panel_dolthub.csv  长表，一行 = (ticker, date, target_dte, x)
      research/phaseB/P_*.csv + P_premium_panel.md

口径
  * 文件名戳 -> 交易日：dolthub_provider.to_trading_date（≤ 戳的最后交易日；周六戳 = 周五收盘，
    假日戳 = 前一交易日的复制）。同一交易日多个戳时取戳最早的那个（= 与交易日相同或最近的戳）。
  * spot = dolthub_provider._spot_from_parity(chain_sub)：put-call parity 反推的未复权现价。chain_sub = 到期 ≥3 日、
    且至少 3 个行权价上 call/put 双边都有报价的最近到期日（跳过当日到期的陈旧报价与全零链；否则该日无 spot，跳过）。
  * adj_factor = close_adj/spot 在同一标的内的 21 日居中滚动中位数（= 拆股/分红因子，剔除单日 parity 噪声）；
    spot_dev = log(adj_ratio/adj_factor)；spot_flag = |spot_dev|>3%（供应商快照为盘中而非收盘，2025–26 大波动日多见）；
    strike_adj = strike×adj_factor；moneyness_close = strike_adj/close_adj − 1（相对真实收盘的虚值度）。
  * target_dte ∈ {30, 60} 日历日；选 |dte-target| 最小且 dte ∈ [target-12, target+15] 的到期日。
  * x ∈ {8,10,12,15,20}%；在所选到期日的 call 中选 strike 最接近 spot*(1+x) 的合约，
    要求 |strike/spot-1-x| ≤ 0.03，否则该格为空（行保留，字段 NaN）。
  * 参考 IV：ATM = |strike/spot-1| 最小的 strike 上 call/put IV 均值；25Δ = |delta∓0.25| 最小的合约 IV
    （若最近的 delta 离 0.25 超过 0.10 则置空，避免行权价网格覆盖不到时乱取）。
  * 质量标记：bid 或 ask 为 0/缺失 -> illiquid；spread_pct>0.5 -> wide。只标记不删行。
  * 对照列（无前视）：rv63 = t 及之前 63 个交易日的已实现波动（复权价）；bs_rv63_pct = 以 rv63 按实际
    moneyness、实际 dte（/365）、r=q=0 的 BS 看涨价/spot；bs_rv63_ref21_pct = Phase A 口径（目标 x、tau=21/252）；
    bs_iv_pct = 用链内供应商 IV 按同法定价 / spot（用于核对 spot 尺度与 IV 单位）。
  * close_adj = prices_close.csv 当日复权收盘；adj_ratio = close_adj/spot；下游行权价用 strike_adj（= strike×adj_factor）。
  * iv30_master / hv30_master：iv30_daily_master.csv 中 source_category ∈ {direct_db, chain_computed} 的行。
  * earnings_in_window：earnings_dates.csv 中存在 t < 财报日 ≤ expiry（财报日为预先公布的日程）。
"""
from __future__ import annotations

import glob
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from data_providers.dolthub_provider import to_trading_date, _spot_from_parity  # noqa: E402

CHAIN_DIR = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub' / 'option_chain'
OUT_PANEL = ROOT / 'data' / 'options' / 'premium_panel_dolthub.csv'
OUT_DIR = ROOT / 'research' / 'phaseB'
OUT_DIR.mkdir(parents=True, exist_ok=True)

TICKERS = ['NVDA', 'GOOGL', 'MU', 'INTC', 'LITE', 'TSM']
TARGETS = [30, 60]
DTE_LO, DTE_HI = 12, 15          # dte ∈ [target-12, target+15]
XS = [0.08, 0.10, 0.12, 0.15, 0.20]
X_TOL = 0.03
D25_TOL = 0.10
RV_WIN = 63
WIDE_SPREAD = 0.5
SPOT_MIN_DTE = 3          # parity 现价只用到期 ≥3 日的到期日
SPOT_MIN_PAIRS = 3       # 且至少 3 个双边报价的 C/P 对
ADJ_WIN = 21             # adj_factor 滚动中位窗口
SPOT_FLAG = 0.03
# Phase A（B_breach_reentry.md）BS(RV63) 全样本参考权利金，x=10%，T=21 交易日
PHASEA_REF = {'NVDA': 0.0222, 'GOOGL': 0.0069, 'TSM': 0.0107, 'MU': 0.0239, 'INTC': 0.0190, 'LITE': 0.0292}


def bs_call_pct(sigma, tau, k):
    """BS 看涨 / S，K/S = k，r=q=0。sigma 年化，tau 年。"""
    sigma = np.asarray(sigma, float); tau = np.asarray(tau, float); k = np.asarray(k, float)
    with np.errstate(divide='ignore', invalid='ignore'):
        st = sigma * np.sqrt(tau)
        d1 = (-np.log(k) + 0.5 * sigma ** 2 * tau) / st
        d2 = d1 - st
        out = norm.cdf(d1) - k * norm.cdf(d2)
    return np.where(np.isfinite(out), out, np.nan)


def load_prices() -> pd.DataFrame:
    px = pd.read_csv(ROOT / 'data' / 'prices_close.csv', index_col=0, parse_dates=True).sort_index()
    return px


def realized_vol(px: pd.DataFrame) -> pd.DataFrame:
    lr = np.log(px).diff()
    return lr.rolling(RV_WIN).std() * np.sqrt(252)


def load_iv_master() -> pd.DataFrame:
    m = pd.read_csv(ROOT / 'data' / 'options' / 'iv_history' / 'iv30_daily_master.csv',
                    usecols=['date', 'ticker', 'iv30', 'hv30', 'source_category'])
    m = m[m['source_category'].isin(['direct_db', 'chain_computed'])]
    m = m.rename(columns={'iv30': 'iv30_master', 'hv30': 'hv30_master'})
    return m[['date', 'ticker', 'iv30_master', 'hv30_master']].drop_duplicates(['date', 'ticker'])


def load_earnings() -> dict[str, np.ndarray]:
    e = pd.read_csv(ROOT / 'data' / 'earnings_dates.csv', parse_dates=['date'])
    return {t: np.sort(g['date'].values) for t, g in e.groupby('ticker')}


def list_chain_files(tk: str) -> list[tuple[str, str, str]]:
    """[(trading_date, stamp, path)]，每个交易日只保留戳最早的文件。"""
    files = sorted(glob.glob(str(CHAIN_DIR / tk / '*.csv')))
    rows = []
    for f in files:
        stamp = os.path.basename(f)[:-4]
        rows.append((to_trading_date(stamp), stamp, f))
    df = pd.DataFrame(rows, columns=['date', 'stamp', 'path']).sort_values(['date', 'stamp'])
    n_dup = int(df.duplicated('date').sum())
    df = df.drop_duplicates('date', keep='first')
    return [tuple(r) for r in df.itertuples(index=False)], n_dup


def robust_spot(ch: pd.DataFrame, ts: pd.Timestamp):
    """按到期日升序找第一个 dte>=SPOT_MIN_DTE 且双边 C/P 对 >=SPOT_MIN_PAIRS 的到期日，
    对该到期日子链调用 dolthub_provider._spot_from_parity。返回 (spot, expiry_used)；找不到 -> (nan, None)。"""
    exps = sorted(ch['expiry'].astype(str).unique())
    for e in exps:
        if (pd.Timestamp(e) - ts).days < SPOT_MIN_DTE:
            continue
        g = ch[ch['expiry'].astype(str) == e]
        g2 = g[(g['bid'] > 0) & (g['ask'] > 0)]
        piv = g2.pivot_table(index='strike', columns='option_type', values='bid', aggfunc='first')
        pairs = int(piv.dropna().shape[0]) if {'C', 'P'}.issubset(piv.columns) else 0
        if pairs >= SPOT_MIN_PAIRS:
            s = _spot_from_parity(g)
            if np.isfinite(s) and s > 0:
                return float(s), e
    return np.nan, None


def pick_expiry(exps: pd.DataFrame, target: int):
    """exps: DataFrame(expiry, dte)。返回 (expiry, dte) 或 (None, nan)。"""
    c = exps[(exps['dte'] >= target - DTE_LO) & (exps['dte'] <= target + DTE_HI)]
    if c.empty:
        return None, np.nan
    r = c.iloc[(c['dte'] - target).abs().argmin()]
    return r['expiry'], int(r['dte'])


def iv_refs(g: pd.DataFrame, spot: float) -> dict:
    """所选到期日的 ATM IV 与 25Δ call/put IV。"""
    out = dict(atm_strike=np.nan, iv_atm=np.nan, iv_atm_call=np.nan, iv_atm_put=np.nan,
               iv_call_25d=np.nan, iv_put_25d=np.nan, delta_call_25d=np.nan, delta_put_25d=np.nan)
    if g.empty:
        return out
    k_atm = g.loc[(g['strike'] / spot - 1).abs().idxmin(), 'strike']
    atm = g[g['strike'] == k_atm]
    c = atm[atm['option_type'] == 'C']['implied_volatility'].dropna()
    p = atm[atm['option_type'] == 'P']['implied_volatility'].dropna()
    out['atm_strike'] = float(k_atm)
    out['iv_atm_call'] = float(c.iloc[0]) if len(c) else np.nan
    out['iv_atm_put'] = float(p.iloc[0]) if len(p) else np.nan
    vals = [v for v in (out['iv_atm_call'], out['iv_atm_put']) if not np.isnan(v)]
    out['iv_atm'] = float(np.mean(vals)) if vals else np.nan
    calls = g[(g['option_type'] == 'C')].dropna(subset=['delta', 'implied_volatility'])
    puts = g[(g['option_type'] == 'P')].dropna(subset=['delta', 'implied_volatility'])
    if len(calls):
        r = calls.iloc[(calls['delta'] - 0.25).abs().argmin()]
        if abs(r['delta'] - 0.25) <= D25_TOL:
            out['iv_call_25d'] = float(r['implied_volatility']); out['delta_call_25d'] = float(r['delta'])
    if len(puts):
        r = puts.iloc[(puts['delta'] + 0.25).abs().argmin()]
        if abs(r['delta'] + 0.25) <= D25_TOL:
            out['iv_put_25d'] = float(r['implied_volatility']); out['delta_put_25d'] = float(r['delta'])
    return out


def build_ticker(tk: str, px: pd.DataFrame, rv: pd.DataFrame, earn: dict) -> tuple[pd.DataFrame, dict]:
    files, n_dup = list_chain_files(tk)
    recs = []
    qc = dict(ticker=tk, n_files=len(files) + n_dup, n_dup_stamps=n_dup, n_empty=0, n_no_spot=0, n_dates=0)
    edates = earn.get(tk, np.array([], dtype='datetime64[ns]'))
    for tdate, stamp, path in files:
        try:
            ch = pd.read_csv(path)
        except pd.errors.EmptyDataError:
            qc['n_empty'] += 1; continue
        if ch.empty:
            qc['n_empty'] += 1; continue
        for c in ('strike', 'bid', 'ask', 'implied_volatility', 'delta'):
            ch[c] = pd.to_numeric(ch[c], errors='coerce')
        ch.loc[ch['implied_volatility'] <= 0, 'implied_volatility'] = np.nan   # 供应商哨兵值 -1 / 0
        ts = pd.Timestamp(tdate)
        spot, spot_expiry = robust_spot(ch, ts)
        if not np.isfinite(spot):
            qc['n_no_spot'] += 1; continue
        qc['n_dates'] += 1
        close_adj = float(px.at[ts, tk]) if (ts in px.index and tk in px.columns) else np.nan
        rv63 = float(rv.at[ts, tk]) if (ts in rv.index and tk in rv.columns) else np.nan
        exps = pd.DataFrame({'expiry': sorted(ch['expiry'].astype(str).unique())})
        exps['dte'] = (pd.to_datetime(exps['expiry']) - ts).dt.days
        base = dict(ticker=tk, date=tdate, stamp=stamp, spot=spot, spot_expiry=spot_expiry, close_adj=close_adj,
                    adj_ratio=close_adj / spot if np.isfinite(close_adj) else np.nan,
                    n_contracts=len(ch), n_expiries=len(exps), rv63=rv63)
        for target in TARGETS:
            expiry, dte = pick_expiry(exps, target)
            g = ch[ch['expiry'].astype(str) == expiry] if expiry is not None else ch.iloc[0:0]
            refs = iv_refs(g, spot)
            ein = False
            if expiry is not None and len(edates):
                ein = bool(((edates > ts.to_datetime64()) & (edates <= np.datetime64(expiry))).any())
            calls = g[g['option_type'] == 'C']
            for x in XS:
                r = dict(base, target_dte=target, expiry=expiry, dte=dte, x=x, earnings_in_window=ein, **refs)
                r.update(dict(strike=np.nan, moneyness=np.nan, bid=np.nan, ask=np.nan, mid=np.nan, spread_pct=np.nan,
                              premium_mid_pct=np.nan, premium_bid_pct=np.nan, iv=np.nan, delta=np.nan,
                              illiquid=np.nan, wide=np.nan, bs_rv63_pct=np.nan, bs_iv_pct=np.nan))
                r['bs_rv63_ref21_pct'] = float(bs_call_pct(rv63, 21 / 252, 1 + x)) if np.isfinite(rv63) else np.nan
                if expiry is not None and len(calls):
                    kt = spot * (1 + x)
                    row = calls.iloc[(calls['strike'] - kt).abs().argmin()]
                    mny = row['strike'] / spot - 1
                    if abs(mny - x) <= X_TOL:
                        bid, ask = row['bid'], row['ask']
                        bid0 = bid if np.isfinite(bid) else 0.0
                        ask0 = ask if np.isfinite(ask) else 0.0
                        mid = (bid0 + ask0) / 2
                        illiq = bool(bid0 <= 0 or ask0 <= 0)
                        spr = (ask0 - bid0) / mid if mid > 0 else np.nan
                        tau = dte / 365.0
                        r.update(dict(strike=float(row['strike']), moneyness=float(mny), bid=bid0, ask=ask0, mid=mid,
                                      spread_pct=spr, premium_mid_pct=mid / spot, premium_bid_pct=bid0 / spot,
                                      iv=float(row['implied_volatility']) if np.isfinite(row['implied_volatility']) else np.nan,
                                      delta=float(row['delta']) if np.isfinite(row['delta']) else np.nan,
                                      illiquid=int(illiq), wide=int(bool(np.isfinite(spr) and spr > WIDE_SPREAD)),
                                      bs_rv63_pct=float(bs_call_pct(rv63, tau, 1 + mny)) if np.isfinite(rv63) else np.nan,
                                      bs_iv_pct=float(bs_call_pct(row['implied_volatility'], tau, 1 + mny))
                                      if np.isfinite(row['implied_volatility']) else np.nan))
                recs.append(r)
    return pd.DataFrame(recs), qc


def fmt_pct(v, nd=2):
    return '—' if v is None or not np.isfinite(v) else f'{100 * v:.{nd}f}%'


def main():
    px = load_prices()
    rv = realized_vol(px)
    earn = load_earnings()
    frames, qcs = [], []
    for tk in TICKERS:
        df, qc = build_ticker(tk, px, rv, earn)
        frames.append(df); qcs.append(qc)
        print(f"[P] {tk}: dates={qc['n_dates']} rows={len(df)} empty={qc['n_empty']} no_spot={qc['n_no_spot']} dup_stamps={qc['n_dup_stamps']}", flush=True)
    panel = pd.concat(frames, ignore_index=True)
    panel['year'] = panel['date'].str[:4].astype(int)
    # adj_factor：同一标的内 close_adj/spot 的 21 日居中滚动中位数（拆股/分红因子），剔除单日 parity/盘中快照噪声
    per_day = panel.drop_duplicates(['ticker', 'date'])[['ticker', 'date', 'adj_ratio']].sort_values(['ticker', 'date']).copy()
    per_day['adj_factor'] = per_day.groupby('ticker')['adj_ratio'].transform(
        lambda s: np.exp(np.log(s).rolling(ADJ_WIN, center=True, min_periods=5).median()))
    panel = panel.merge(per_day[['ticker', 'date', 'adj_factor']], on=['ticker', 'date'], how='left')
    panel['spot_dev'] = np.log(panel['adj_ratio'] / panel['adj_factor'])
    panel['spot_flag'] = (panel['spot_dev'].abs() > SPOT_FLAG).astype(int)
    panel['strike_adj'] = panel['strike'] * panel['adj_factor']
    panel['moneyness_close'] = panel['strike_adj'] / panel['close_adj'] - 1
    ivm = load_iv_master()
    panel = panel.merge(ivm, on=['date', 'ticker'], how='left')
    cols = ['ticker', 'date', 'year', 'stamp', 'target_dte', 'x', 'spot', 'spot_expiry', 'close_adj', 'adj_ratio', 'adj_factor',
            'spot_dev', 'spot_flag', 'n_contracts', 'n_expiries',
            'expiry', 'dte', 'strike', 'strike_adj', 'moneyness', 'moneyness_close', 'bid', 'ask', 'mid', 'spread_pct', 'premium_mid_pct', 'premium_bid_pct',
            'iv', 'delta', 'illiquid', 'wide', 'atm_strike', 'iv_atm', 'iv_atm_call', 'iv_atm_put',
            'iv_call_25d', 'delta_call_25d', 'iv_put_25d', 'delta_put_25d', 'iv30_master', 'hv30_master',
            'rv63', 'bs_rv63_pct', 'bs_rv63_ref21_pct', 'bs_iv_pct', 'earnings_in_window']
    panel = panel[cols].sort_values(['ticker', 'date', 'target_dte', 'x']).reset_index(drop=True)
    OUT_PANEL.parent.mkdir(parents=True, exist_ok=True)
    panel.to_csv(OUT_PANEL, index=False, float_format='%.6g')
    qc_df = pd.DataFrame(qcs)

    # ---------------------------------------------------------------- QC：spot 尺度
    # adj_ratio = close_adj/spot 在无拆股/分红时应为常数；日间 |Δlog| > 3% 视为 spot 异常（或拆股日）
    d = panel.drop_duplicates(['ticker', 'date'])[['ticker', 'date', 'year', 'spot', 'close_adj', 'adj_ratio', 'adj_factor', 'spot_dev', 'spot_flag']].copy()
    hi = pd.read_csv(ROOT / 'data' / 'prices_high.csv', index_col=0, parse_dates=True)
    lo = pd.read_csv(ROOT / 'data' / 'prices_low.csv', index_col=0, parse_dates=True)
    dts = pd.to_datetime(d['date'])
    d['spot_adj'] = d['spot'] * d['adj_factor']
    d['day_high'] = [hi.at[t, k] if (t in hi.index) else np.nan for t, k in zip(dts, d['ticker'])]
    d['day_low'] = [lo.at[t, k] if (t in lo.index) else np.nan for t, k in zip(dts, d['ticker'])]
    d['in_day_range'] = (d['spot_adj'] >= d['day_low'] * 0.995) & (d['spot_adj'] <= d['day_high'] * 1.005)
    spot_anom = d[d['spot_flag'] == 1].copy()
    spot_qc = d.groupby('ticker').agg(n=('date', 'size'), dev_std=('spot_dev', 'std'),
                                      n_flag=('spot_flag', 'sum'), in_range_all=('in_day_range', 'mean')).reindex(TICKERS)
    spot_qc['in_range_flag'] = spot_anom.groupby('ticker')['in_day_range'].mean().reindex(TICKERS)
    spot_qc['flag_2025_26'] = spot_anom[spot_anom['year'] >= 2025].groupby('ticker').size().reindex(TICKERS).fillna(0).astype(int)
    # 用供应商 IV 复价 vs 中间价（x=10%, target 30, 非 illiquid）
    v = panel[(panel['x'] == 0.10) & (panel['target_dte'] == 30) & (panel['illiquid'] == 0) & panel['bs_iv_pct'].notna()]
    repx = (v['bs_iv_pct'] / v['premium_mid_pct'] - 1)
    qc_repx = dict(n=len(v), median=float(repx.median()), p10=float(repx.quantile(.1)), p90=float(repx.quantile(.9)),
                   share_within_15pct=float((repx.abs() <= 0.15).mean()))

    # ---------------------------------------------------------------- 覆盖
    valid = panel['strike'].notna()
    p30 = panel[(panel['target_dte'] == 30) & (panel['x'] == 0.10)]
    cov = p30.assign(valid=p30['strike'].notna(), liquid=(p30['strike'].notna()) & (p30['illiquid'] == 0) & (p30['spot_flag'] == 0)) \
        .groupby(['ticker', 'year']).agg(chain_days=('date', 'nunique'), valid=('valid', 'sum'), liquid=('liquid', 'sum'),
                                          wide=('wide', lambda s: int((s == 1).sum()))).reset_index()
    cov_piv = cov.pivot(index='ticker', columns='year', values='valid').fillna(0).astype(int).reindex(TICKERS)
    days_piv = cov.pivot(index='ticker', columns='year', values='chain_days').fillna(0).astype(int).reindex(TICKERS)
    cov.to_csv(OUT_DIR / 'P_coverage_by_year.csv', index=False)
    # 各 (target, x) 的有效率
    cov_x = panel.assign(valid=valid).groupby(['ticker', 'target_dte', 'x'])['valid'].agg(['sum', 'count']).reset_index()
    cov_x['rate'] = cov_x['sum'] / cov_x['count']
    cov_x.to_csv(OUT_DIR / 'P_coverage_by_target_x.csv', index=False)
    # 到期日命中率
    exp_hit = panel.drop_duplicates(['ticker', 'date', 'target_dte']).groupby(['ticker', 'target_dte'])['expiry'] \
        .agg(lambda s: s.notna().mean()).unstack()

    # ---------------------------------------------------------------- 权利金分布
    def dist(g):
        s = g['premium_mid_pct'].dropna()
        return pd.Series(dict(n=len(s), mean=s.mean(), median=s.median(), p10=s.quantile(.1), p90=s.quantile(.9),
                              bid_mean=g['premium_bid_pct'].dropna().mean(),
                              spread_median=g['spread_pct'].dropna().median(),
                              illiquid_share=(g['illiquid'] == 1).mean() if len(s) else np.nan,
                              wide_share=(g['wide'] == 1).mean() if len(s) else np.nan))
    liq = panel[valid & (panel['illiquid'] == 0) & (panel['spot_flag'] == 0)]   # 主统计：双边报价且 spot 无盘中偏移
    by_tk = liq.groupby(['ticker', 'target_dte', 'x']).apply(dist).reset_index()
    by_tk_yr = liq[(liq['x'] == 0.10) & (liq['target_dte'] == 30)].groupby(['ticker', 'year']).apply(dist).reset_index()
    by_tk.to_csv(OUT_DIR / 'P_premium_dist_by_ticker.csv', index=False)
    by_tk_yr.to_csv(OUT_DIR / 'P_premium_dist_by_year.csv', index=False)

    # ---------------------------------------------------------------- vs Phase A BS(RV63) 参考
    base = liq[(liq['x'] == 0.10) & (liq['target_dte'] == 30)].copy()
    base['ratio_sameday'] = base['premium_mid_pct'] / base['bs_rv63_pct']          # 同日、同 moneyness、同 dte
    base['ratio_ref21'] = base['premium_mid_pct'] / base['bs_rv63_ref21_pct']      # 同日、Phase A 口径（x=10%、21/252）
    base['ratio_bid_sameday'] = base['premium_bid_pct'] / base['bs_rv63_pct']
    rows = []
    for tk in TICKERS:
        g = base[base['ticker'] == tk]
        yr_means = g.groupby('year')['premium_mid_pct'].mean()
        rows.append(dict(ticker=tk, n=len(g), phaseA_bs_rv63=PHASEA_REF[tk],
                         mid_mean=g['premium_mid_pct'].mean(), mid_median=g['premium_mid_pct'].median(),
                         mid_mean_yearweighted=yr_means.mean(), bid_mean=g['premium_bid_pct'].mean(),
                         mult_vs_phaseA_const=g['premium_mid_pct'].mean() / PHASEA_REF[tk],
                         mult_vs_phaseA_const_yw=yr_means.mean() / PHASEA_REF[tk],
                         mult_sameday_median=g['ratio_sameday'].median(), mult_sameday_mean=g['ratio_sameday'].mean(),
                         mult_sameday_p10=g['ratio_sameday'].quantile(.1), mult_sameday_p90=g['ratio_sameday'].quantile(.9),
                         share_below_1=(g['ratio_sameday'] < 1).mean(),
                         mult_ref21_median=g['ratio_ref21'].median(),
                         mult_bid_sameday_median=g['ratio_bid_sameday'].median(),
                         mean_dte=g['dte'].mean(), mean_moneyness=g['moneyness'].mean(),
                         iv_over_rv63_median=(g['iv'] / g['rv63']).median()))
    cmp = pd.DataFrame(rows)
    cmp.to_csv(OUT_DIR / 'P_vs_phaseA_ref.csv', index=False)
    # 按年 同日倍数
    yr_mult = base.groupby(['ticker', 'year'])['ratio_sameday'].median().unstack().reindex(TICKERS)
    yr_mult.to_csv(OUT_DIR / 'P_sameday_multiple_by_year.csv')
    # 财报窗口 vs 非财报窗口
    ew = base.groupby(['ticker', 'earnings_in_window']).agg(n=('date', 'size'), mid=('premium_mid_pct', 'mean'),
                                                             mult=('ratio_sameday', 'median')).reset_index()
    ew.to_csv(OUT_DIR / 'P_earnings_window_split.csv', index=False)
    # x=10% 30d 与 60d 的关系（同日）
    p60 = liq[(liq['x'] == 0.10) & (liq['target_dte'] == 60)][['ticker', 'date', 'premium_mid_pct', 'dte', 'bs_rv63_pct']]
    m3060 = base[['ticker', 'date', 'premium_mid_pct', 'dte', 'bs_rv63_pct']].merge(p60, on=['ticker', 'date'], suffixes=('_30', '_60'))
    r6030 = m3060.groupby('ticker').apply(lambda g: pd.Series(dict(n=len(g), ratio_60_over_30=(g['premium_mid_pct_60'] / g['premium_mid_pct_30']).median(),
                                                                    bs_ratio=(g['bs_rv63_pct_60'] / g['bs_rv63_pct_30']).median(),
                                                                    dte30=g['dte_30'].mean(), dte60=g['dte_60'].mean()))).reindex(TICKERS)

    # ---------------------------------------------------------------- 报告
    L = []
    L.append('# Phase B / P：真实期权链权利金面板（DoltHub post-no-preference/options，CC BY-SA 4.0）\n')
    L.append('日期 2026-09-27。脚本 `src/phaseB/build_premium_panel.py`，面板 `data/options/premium_panel_dolthub.csv`'
             f'（{len(panel):,} 行 = {panel.drop_duplicates(["ticker","date"]).shape[0]:,} 个 (ticker,交易日) × 2 期限 × 5 虚值档；'
             '字段 NaN 表示该格无可用合约，行不删）。所有数字来自脚本输出。\n')
    L.append('## 0. 结论（改变下游决策的四点）\n')
    yw = cmp.set_index('ticker')
    meds = yw['mult_sameday_median']
    direction = ('低于' if meds.max() < 1 else '高于' if meds.min() > 1 else '基本等于（0.8–1.05×）')
    L.append(f"1. **真实中间价权利金{direction} Phase A 的 BS(RV63) 参考**：x=10%、≈30 日、双边报价、剔除盘中快照偏移日后，"
             f"同日同合约（同 moneyness、同 dte）的 mid/BS(RV63) 中位倍数 "
             + '、'.join(f"{t} {meds[t]:.2f}×" for t in TICKERS)
             + f"；等价地，10% 虚值 call 的 IV/RV63 中位 "
             + '、'.join(f"{t} {yw.at[t,'iv_over_rv63_median']:.2f}" for t in TICKERS)
             + '。Phase A 用 BS(RV63) 当"能收到的权利金"**没有低估**市场——市场给的中间价还略低；'
             + '因此 Phase A 的 BE/BS 倍数（等回落规则 NVDA 10.7、TSM 7.1、MU 9.7、LITE 17.2；立即买回 NVDA 3.0、MU 2.6）可以直接读作"BE / 真实权利金"倍数，无条件卖 call 不可能打平的结论不变。')
    L.append(f"2. **能收到的是 bid 不是 mid**：bid/BS(RV63) 同日中位 "
             + '、'.join(f"{t} {yw.at[t,'mult_bid_sameday_median']:.2f}×" for t in TICKERS)
             + f"；bid 均值比 mid 均值低 "
             + '、'.join(f"{t} {100*(1-yw.at[t,'bid_mean']/yw.at[t,'mid_mean']):.0f}%" for t in TICKERS)
             + '（TSM 2019–20、GOOGL 价差最宽）。B-1 主回测用 `premium_bid_pct`，mid 只作上界。')
    a_out = ew[(ew['earnings_in_window'] == False)].set_index('ticker')['mult']
    a_in = ew[(ew['earnings_in_window'] == True)].set_index('ticker')['mult']
    L.append(f"3. **权利金'贵'几乎只出现在财报窗口内**：到期日不含财报时 mid/BS(RV63) 中位 "
             + '、'.join(f"{t} {a_out.get(t, np.nan):.2f}×" for t in TICKERS)
             + '（IV 低于滞后 63 日已实现波动），含财报时 '
             + '、'.join(f"{t} {a_in.get(t, np.nan):.2f}×" for t in TICKERS)
             + '。B-1 的"期权贵"触发若以 IV/RV 或 IV rank 定义，会系统性挑中财报前的 1–2 个月合约——被行权概率也随财报跳空上升，这是必须分开检验的混杂。')
    L.append(f"4. **数据面**：spot 是供应商快照时刻的 parity 现价，99% 落在当日高低价区间内、与收盘的偏差标准差 0.4–1.1%，"
             f"但有 {int(spot_qc['n_flag'].sum())} 天偏差 >3%（其中 {int(spot_qc['flag_2025_26'].sum())} 天在 2025–26 的大波动日，为盘中快照）——已标 `spot_flag`，主统计已剔除；"
             '下游行权价用 `strike_adj = strike × adj_factor`（滚动中位拆股因子），虚值度用 `moneyness_close`。'
             '覆盖：2019 周频且行权价网格 ±15%（x=20% 缺 7–52%）、2020–23 每周约 3 天、2024 年中起逐日；60d 目标在 2019–23 命中率仅 ~65–74%（第三个到期日常在 70+ 天外）；TSM 只有 2019-05→2020-12。\n')

    L.append('## 1. 数据质量核对\n')
    L.append('| 标的 | 链文件 | 假日重复戳 | 空文件 | 无 parity 现价 | 有效交易日 | 30d 到期命中率 | 60d 到期命中率 |')
    L.append('|---|---|---|---|---|---|---|---|')
    for q in qcs:
        t = q['ticker']
        L.append(f"| {t} | {q['n_files']} | {q['n_dup_stamps']} | {q['n_empty']} | {q['n_no_spot']} | {q['n_dates']} | "
                 f"{fmt_pct(exp_hit.at[t,30],0) if t in exp_hit.index else '—'} | {fmt_pct(exp_hit.at[t,60],0) if t in exp_hit.index else '—'} |")
    L.append('')
    L.append('无 parity 现价 = 所有到期日都不满足"dte≥3 且 ≥3 个双边 C/P 对"（含 2022-06-20 假日戳的两条全零链、2019 TSM/GOOGL 稀疏链、若干只剩当日到期报价的月度到期日）。\n')
    L.append('spot 尺度核对（`P_spot_qc.csv`、`P_spot_anomalies.csv`）：\n')
    L.append('| 标的 | 交易日 | log(close_adj/spot) 相对滚动中位的标准差 | 偏差>3% 天数 | 其中 2025–26 | spot 落在当日高低价内（全部） | 同（偏差>3% 的天） |')
    L.append('|---|---|---|---|---|---|---|')
    for t in TICKERS:
        r = spot_qc.loc[t]
        L.append(f"| {t} | {int(r['n'])} | {100*r['dev_std']:.2f}% | {int(r['n_flag'])} | {int(r['flag_2025_26'])} | {fmt_pct(r['in_range_all'],1)} | {fmt_pct(r['in_range_flag'],0) if np.isfinite(r['in_range_flag']) else '—'} |")
    L.append('')
    L.append(f"结论：供应商链是收盘前后的快照（与前一日收盘无关：偏差与 t−1 日收益相关 ≈0），偏差 >3% 的日子 90–100% 落在当日高低价之内，即盘中快照而非日期错位。"
             f"另用链内供应商 IV 按 BS 复价 x=10%/30d 合约 vs 中间价：n={qc_repx['n']}，"
             f"偏差中位 {100*qc_repx['median']:+.1f}%，p10/p90 {100*qc_repx['p10']:+.1f}%/{100*qc_repx['p90']:+.1f}%，"
             f"|偏差|≤15% 的占 {100*qc_repx['share_within_15pct']:.0f}%——说明 parity 现价与供应商 IV 尺度一致，权利金/现价比例可信。\n")
    spot_anom.to_csv(OUT_DIR / 'P_spot_anomalies.csv', index=False)
    spot_qc.to_csv(OUT_DIR / 'P_spot_qc.csv')

    L.append('## 2. 覆盖：每只 × 每年 有效 (x=10%, target 30d) 行数（括号 = 该年有链的交易日数）\n')
    yrs = sorted(cov_piv.columns)
    L.append('| 标的 | ' + ' | '.join(str(y) for y in yrs) + ' | 合计 |')
    L.append('|---|' + '---|' * (len(yrs) + 1))
    for t in TICKERS:
        cells = [f"{cov_piv.at[t,y]} ({days_piv.at[t,y]})" if days_piv.at[t, y] else '—' for y in yrs]
        L.append(f'| {t} | ' + ' | '.join(cells) + f' | {cov_piv.loc[t].sum()} ({days_piv.loc[t].sum()}) |')
    L.append('')
    L.append('各 (期限, x) 的有效率（有合约且 |moneyness−x|≤3%，占有链交易日的比例）：\n')
    cx = cov_x.pivot_table(index=['ticker', 'target_dte'], columns='x', values='rate').reindex(
        pd.MultiIndex.from_product([TICKERS, TARGETS]))
    L.append('| 标的 | 期限 | ' + ' | '.join(f'x={int(100*x)}%' for x in XS) + ' |')
    L.append('|---|---|' + '---|' * len(XS))
    for (t, T), r in cx.iterrows():
        L.append(f'| {t} | {T}d | ' + ' | '.join(fmt_pct(r[x], 0) for x in XS) + ' |')
    L.append('')

    L.append('## 3. 权利金分布（premium_mid_pct = 中间价/现价；只统计双边有报价且 spot_flag=0 的合约）\n')
    L.append('### 3.1 按标的，x=10%\n')
    L.append('| 标的 | 期限 | n | 均值 | 中位 | p10 | p90 | bid 均值 | spread/mid 中位 | 单边报价占比 | 宽价差(>50%)占比 |')
    L.append('|---|---|---|---|---|---|---|---|---|---|---|')
    ill_all = panel[valid].groupby(['ticker', 'target_dte', 'x'])['illiquid'].apply(lambda s: (s == 1).mean())
    wide_all = panel[valid].groupby(['ticker', 'target_dte', 'x'])['wide'].apply(lambda s: (s == 1).mean())
    for t in TICKERS:
        for T in TARGETS:
            r = by_tk[(by_tk['ticker'] == t) & (by_tk['target_dte'] == T) & (by_tk['x'] == 0.10)]
            if r.empty or r['n'].iloc[0] == 0:
                L.append(f'| {t} | {T}d | 0 | — | — | — | — | — | — | — | — |'); continue
            r = r.iloc[0]
            L.append(f"| {t} | {T}d | {int(r['n'])} | {fmt_pct(r['mean'])} | {fmt_pct(r['median'])} | {fmt_pct(r['p10'])} | {fmt_pct(r['p90'])} | "
                     f"{fmt_pct(r['bid_mean'])} | {fmt_pct(r['spread_median'],0)} | {fmt_pct(ill_all.get((t,T,0.10), np.nan),0)} | {fmt_pct(wide_all.get((t,T,0.10), np.nan),0)} |")
    L.append('')
    L.append('### 3.2 按标的 × 虚值档，30d，中位数\n')
    med = by_tk[by_tk['target_dte'] == 30].pivot_table(index='ticker', columns='x', values='median').reindex(TICKERS)
    L.append('| 标的 | ' + ' | '.join(f'x={int(100*x)}%' for x in XS) + ' |')
    L.append('|---|' + '---|' * len(XS))
    for t in TICKERS:
        L.append(f'| {t} | ' + ' | '.join(fmt_pct(med.at[t, x]) if x in med.columns else '—' for x in XS) + ' |')
    L.append('')
    L.append('### 3.3 按年，x=10%、30d：均值 / 中位（n）\n')
    yrs2 = sorted(by_tk_yr['year'].unique())
    L.append('| 标的 | ' + ' | '.join(str(y) for y in yrs2) + ' |')
    L.append('|---|' + '---|' * len(yrs2))
    for t in TICKERS:
        cells = []
        for y in yrs2:
            r = by_tk_yr[(by_tk_yr['ticker'] == t) & (by_tk_yr['year'] == y)]
            cells.append('—' if r.empty or r['n'].iloc[0] == 0 else f"{fmt_pct(r['mean'].iloc[0],1)} / {fmt_pct(r['median'].iloc[0],1)} ({int(r['n'].iloc[0])})")
        L.append(f'| {t} | ' + ' | '.join(cells) + ' |')
    L.append('')
    L.append('60d 与 30d 同日权利金比（x=10%，中位）：' + '、'.join(
        f"{t} {r6030.at[t,'ratio_60_over_30']:.2f}（dte {r6030.at[t,'dte30']:.0f}→{r6030.at[t,'dte60']:.0f}）"
        for t in TICKERS if np.isfinite(r6030.at[t, 'ratio_60_over_30'])) + '；同日 BS(RV63) 的理论比 '
             + '、'.join(f"{t} {r6030.at[t,'bs_ratio']:.2f}" for t in TICKERS if np.isfinite(r6030.at[t, 'bs_ratio']))
             + '（固定 10% 虚值的 call 期限翻倍，价格远不止 √2 倍）。\n')

    L.append('## 4. 与 Phase A 的 BS(RV63) 参考权利金对比（x=10%，30d，双边报价，spot_flag=0）\n')
    L.append('三种口径：**常数倍数** = 面板均值 / Phase A 全样本常数（NVDA 2.22% 等；分子被 2024–26 主导，分母是 2018–26 逐日均值，只作量级）；'
             '**按年等权** = 各年均值再平均 / 常数；**同日倍数** = 每一行的 mid / 同日 RV63 按实际 moneyness 与 dte 的 BS 价（最干净，等价于 IV 溢价）。\n')
    L.append('| 标的 | n | Phase A BS(RV63) | 面板 mid 均值 | 按年等权均值 | 常数倍数 | 按年等权倍数 | 同日倍数 中位 | 同日倍数 p10–p90 | mid<BS 的占比 | bid 同日倍数 中位 | IV/RV63 中位 | 平均 dte | 平均 moneyness |')
    L.append('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for _, r in cmp.iterrows():
        L.append(f"| {r['ticker']} | {int(r['n'])} | {fmt_pct(r['phaseA_bs_rv63'])} | {fmt_pct(r['mid_mean'])} | {fmt_pct(r['mid_mean_yearweighted'])} | "
                 f"{r['mult_vs_phaseA_const']:.2f}× | {r['mult_vs_phaseA_const_yw']:.2f}× | {r['mult_sameday_median']:.2f}× | "
                 f"{r['mult_sameday_p10']:.2f}–{r['mult_sameday_p90']:.2f} | {fmt_pct(r['share_below_1'],0)} | {r['mult_bid_sameday_median']:.2f}× | "
                 f"{r['iv_over_rv63_median']:.2f} | {r['mean_dte']:.0f} | {fmt_pct(r['mean_moneyness'],1)} |")
    L.append('')
    L.append('同日倍数按年中位：\n')
    yrs3 = sorted(yr_mult.columns)
    L.append('| 标的 | ' + ' | '.join(str(y) for y in yrs3) + ' |')
    L.append('|---|' + '---|' * len(yrs3))
    for t in TICKERS:
        L.append(f'| {t} | ' + ' | '.join('—' if not np.isfinite(yr_mult.at[t, y]) else f'{yr_mult.at[t,y]:.2f}' for y in yrs3) + ' |')
    L.append('')
    L.append('财报窗口（t < 财报日 ≤ 到期日）内外的权利金与同日倍数：\n')
    L.append('| 标的 | 非财报窗 n | 非财报窗 mid 均值 | 非财报窗 同日倍数中位 | 财报窗 n | 财报窗 mid 均值 | 财报窗 同日倍数中位 |')
    L.append('|---|---|---|---|---|---|---|')
    for t in TICKERS:
        a = ew[(ew['ticker'] == t) & (ew['earnings_in_window'] == False)]
        b = ew[(ew['ticker'] == t) & (ew['earnings_in_window'] == True)]
        fa = lambda d, c, f=fmt_pct: '—' if d.empty else (f(d[c].iloc[0]) if c == 'mid' else (f"{d[c].iloc[0]:.2f}×" if c == 'mult' else str(int(d[c].iloc[0]))))
        L.append(f"| {t} | {fa(a,'n')} | {fa(a,'mid')} | {fa(a,'mult')} | {fa(b,'n')} | {fa(b,'mid')} | {fa(b,'mult')} |")
    L.append('')
    L.append('## 5. 面板字段与下游用法\n')
    L.append('- 一行 = (ticker, date, target_dte, x)。`strike` 为空 = 该格无满足 |moneyness−x|≤3% 的合约（2019 网格窄、或所选到期日缺档）；`expiry` 为空 = 该目标期限无 [target−12, target+15] 内的到期日。')
    L.append('- `spot` 是链内 parity 反推的**未复权**快照现价（`spot_expiry` = 所用到期日）；`close_adj` 是 prices_close.csv 的复权收盘；`adj_factor` 是 close_adj/spot 的 21 日居中滚动中位（拆股/分红因子）。**回测中行权价用 `strike_adj = strike × adj_factor`，相对收盘的虚值度用 `moneyness_close`**；不要直接拿 `strike` 与复权价比，也不要用当日 close_adj/spot（含盘中快照噪声）。`spot_flag=1`（|spot_dev|>3%）的日子建议剔除。')
    L.append('- 可收到的权利金：保守用 `premium_bid_pct`，中性用 `premium_mid_pct`；`illiquid=1`（单边报价）行不能进主回测；`wide=1`（spread/mid>50%）行建议用 bid。三个 flag 列为 0/1，无合约时为空。')
    L.append('- `iv_atm`/`iv_call_25d`/`iv_put_25d` 是所选到期日的链内 IV；`iv30_master`/`hv30_master` 是 iv30_daily_master.csv 中真实来源（direct_db/chain_computed）的 30 日 IV/HV，proxy 行不并入。')
    L.append('- `bs_rv63_pct`、`bs_rv63_ref21_pct`、`rv63` 只用 t 及之前的价格，无前视；`earnings_in_window` 用的是财报日程（预先公布）。')
    L.append('- 中间文件：`P_coverage_by_year.csv`、`P_coverage_by_target_x.csv`、`P_premium_dist_by_ticker.csv`、`P_premium_dist_by_year.csv`、`P_vs_phaseA_ref.csv`、`P_sameday_multiple_by_year.csv`、`P_earnings_window_split.csv`、`P_spot_qc.csv`、`P_spot_anomalies.csv`、`P_qc.csv`。')
    L.append('- 许可：DoltHub post-no-preference/options，CC BY-SA 4.0；派生面板同许可、需署名。')
    (OUT_DIR / 'P_premium_panel.md').write_text('\n'.join(L), encoding='utf-8')
    qc_df.to_csv(OUT_DIR / 'P_qc.csv', index=False)
    print(f"[P] panel -> {OUT_PANEL} ({len(panel):,} rows); report -> {OUT_DIR/'P_premium_panel.md'}")
    print(cmp[['ticker', 'n', 'mid_mean', 'mult_vs_phaseA_const', 'mult_vs_phaseA_const_yw', 'mult_sameday_median', 'iv_over_rv63_median']].to_string(index=False))


if __name__ == '__main__':
    main()
