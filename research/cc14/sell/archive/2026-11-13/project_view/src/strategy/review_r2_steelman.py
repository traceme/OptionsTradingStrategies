#!/usr/bin/env python3
"""
R2 复盘 / 钢人论证角度：STRATEGY_v2 是否过早否定了可行的备兑 call 做法。
全部是事后探索（2019–2026 同一段历史，已被 460 个规格用过），只能决定"值不值得预注册 / 文档怎么写"，
不能直接成为实盘规则。

检验（EW5 = NVDA/GOOGL/MU/INTC/LITE 各名字均值的等权平均；CI = 名字内日历块 bootstrap 2000 次）
  A  财报后卖 call（到期不跨下一次财报）：到期时点 CC−HOLD（T_trim_detail，bid），按"距上次财报天数"
     与"上次财报反应"分组；并看同组的事后 VRP（signals_daily.vrp_expost）。
  B  极远虚值（x = 15%、20%）：用面板真实 bid 按 T 的口径重算到期时点 CC−HOLD（x=15% 与 T 对账）。
  C  "IV 相对自身历史低"时卖 60 天 call：按 iv30_pct_252obs 分组的到期时点 CC−HOLD；
     加"接近 52 周高点"（估值贵的价格代理；真实估值历史不可得）。
  D  P-5（高抛低吸的股票单版本）：LMT 在 K 成交后，挂 N 日买入限价 L，不成交就保持减仓；
     e+126 时相对 HOLD 与相对"只减仓（LMT）"。与 T 的 V_LMT_e+126 对账。
  E  只持有财报事件的短 call（财报前收盘按 bid 卖 30 天 call，反应日收盘买回）：
     买回价优先用面板同合约 ask；无同合约时用反应日面板微笑插值的 BS 价 × (1 + 半价差)。
  F  限价卖单阶梯每一档相对持有的代价（T_trim_summary 摘录）。
输出：research/strategy/reviews/R2_steelman_*.csv，并打印。
"""
from __future__ import annotations

import math
import numpy as np
import pandas as pd
from pathlib import Path
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'strategy' / 'reviews'
MAIN = ['NVDA', 'GOOGL', 'MU', 'INTC', 'LITE']
N_BOOT = 2000
SEED = 20260928
pd.set_option('display.width', 250)
pd.set_option('display.max_columns', 40)


# ----------------------------------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------------------------------
def ew5_boot(df: pd.DataFrame, val: str, block: str, seed: int = SEED, names=MAIN):
    """EW5 均值（各名字均值的等权平均）与 95% CI。
    CI：日历块 bootstrap，块在名字间联合重抽（同一批块用于全部名字，保留名字间相关，与 T 报告口径一致）。
    另报 n、按名字等权的胜率与中位数。"""
    rng = np.random.default_rng(seed)
    d = df[df[val].notna() & df.ticker.isin(names)]
    if d.empty:
        return dict(n=0, mean=np.nan, lo=np.nan, hi=np.nan, win=np.nan, med=np.nan, names=0)
    tks = sorted(d.ticker.unique())
    blks = np.array(sorted(d[block].unique()))
    Ssum = np.zeros((len(tks), len(blks)))
    Cnt = np.zeros((len(tks), len(blks)))
    bi = {b: k for k, b in enumerate(blks)}
    for a, tk in enumerate(tks):
        g = d[d.ticker == tk].groupby(block)[val].agg(['sum', 'count'])
        for b_, row in g.iterrows():
            Ssum[a, bi[b_]] = row['sum']
            Cnt[a, bi[b_]] = row['count']
    means = Ssum.sum(1) / Cnt.sum(1)
    boots = np.full(N_BOOT, np.nan)
    for k in range(N_BOOT):
        idx = rng.integers(0, len(blks), len(blks))
        c = Cnt[:, idx].sum(1)
        ok = c > 0
        boots[k] = np.mean(Ssum[:, idx].sum(1)[ok] / c[ok])
    w = d.groupby('ticker')[val].transform(lambda x: 1.0 / len(x))
    win = (w * (d[val] > 0)).sum() / w.sum()
    order = np.argsort(d[val].values)
    cw = np.cumsum(w.values[order]) / w.sum()
    med = d[val].values[order][min(np.searchsorted(cw, 0.5), len(cw) - 1)]
    return dict(n=len(d), mean=float(np.mean(means)), lo=float(np.nanpercentile(boots, 2.5)),
                hi=float(np.nanpercentile(boots, 97.5)), win=float(win), med=float(med), names=len(tks))


def fmt(r, pct=True):
    f = (lambda v: f'{v*100:+.2f}%') if pct else (lambda v: f'{v:+.2f}')
    return f"{f(r['mean'])} [{f(r['lo'])}, {f(r['hi'])}] n={r['n']} win={r['win']*100:.0f}% med={f(r['med'])}"


def load_px():
    o = pd.read_parquet(DATA / 'prices_ohlcv.parquet')
    o['date'] = pd.to_datetime(o['date'])
    return {f: o.pivot(index='date', columns='ticker', values=f).sort_index() for f in ('open', 'high', 'low', 'close')}


def load_growth(cal: pd.DatetimeIndex) -> pd.Series:
    rt = pd.read_csv(DATA / 'aux' / 'dtb3_daily.csv', parse_dates=['date']).set_index('date')['rate_pct']
    r = (rt.reindex(cal.union(rt.index)).ffill().reindex(cal) / 100.0).bfill().values
    days = np.r_[0, np.diff(cal.values).astype('timedelta64[D]').astype(int)]
    g = np.ones(len(cal))
    for k in range(1, len(cal)):
        g[k] = g[k - 1] * (1.0 + r[k - 1] * days[k] / 360.0)
    return pd.Series(g, index=cal), pd.Series(r, index=cal)


def earnings_table(px_close: pd.DataFrame) -> pd.DataFrame:
    e = pd.read_csv(DATA / 'earnings_dates.csv', parse_dates=['date'])
    e = e[e.ticker.isin(MAIN) & e.confirmed.astype(bool)].copy()
    cal = px_close.index
    rows = []
    for _, r in e.iterrows():
        tk, D = r.ticker, r.date
        if D > cal[-1] or D < cal[0]:
            continue
        iD = cal.searchsorted(D)  # 第一个 ≥ D 的交易日
        if r.timing == 'BMO':
            react, pre = iD, iD - 1
        else:  # AMC / 未知按 AMC
            if cal[iD] != D:
                react, pre = iD, iD - 1
            else:
                react, pre = iD + 1, iD
        if react >= len(cal) or pre < 0:
            continue
        c = px_close[tk]
        rows.append(dict(ticker=tk, edate=D, timing=r.timing, pre=cal[pre], react=cal[react],
                         gap=c.iloc[react] / c.iloc[pre] - 1))
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------------------------
# 数据
# ----------------------------------------------------------------------------------------------
px = load_px()
cal = px['close'].index
G, R = load_growth(cal)
LAST = pd.Timestamp('2026-09-25')
T = pd.read_csv(ROOT / 'research/strategy/T_trim_detail.csv', parse_dates=['date', 'expiry', 'e_date', 'lmt_fill_date',
                                                                            'H_date_e+126'])
T = T[T.ticker.isin(MAIN)].copy()
SIG = pd.read_csv(ROOT / 'research/phaseB/signals_daily.csv', parse_dates=['date', 'last_earnings_date', 'next_earnings_date'])
EV = earnings_table(px['close'])
out_rows = []


def rec(test, label, r, **kw):
    d = dict(test=test, label=label, **{k: r[k] for k in ('n', 'mean', 'lo', 'hi', 'win', 'med')}, **kw)
    out_rows.append(d)
    print(f'  [{test}] {label:<58s} {fmt(r)}')


# ----------------------------------------------------------------------------------------------
# A  财报后卖 call
# ----------------------------------------------------------------------------------------------
print('\n=== A 财报后卖 call（到期不跨财报），到期时点 CC−HOLD，bid ===')
TA = T.merge(SIG[['date', 'ticker', 'days_since_last_earnings', 'last_earnings_date', 'vrp_expost', 'iv30_pct_252obs',
                  'iv_over_rv63']], on=['ticker', 'date'], how='left')
print('  signals 匹配率', TA.days_since_last_earnings.notna().mean().round(4))
# 上次财报的反应（按"最近一个反应日 ≤ t"匹配，避免 signals 的 AMC 定义差异）
EVs = EV.sort_values('react')
TA = TA.sort_values('date')
TA = pd.merge_asof(TA, EVs[['ticker', 'react', 'gap', 'edate']].rename(columns={'react': 'last_react'}),
                   left_on='date', right_on='last_react', by='ticker', direction='backward')
TA['td_since'] = [cal.searchsorted(d) - cal.searchsorted(r) if pd.notna(r) else np.nan
                  for d, r in zip(TA.date, TA.last_react)]
TA['D'] = TA['D_CC-HOLD_e']
for dte in (30, 60):
    for x in (0.08, 0.10):
        base = TA[(TA.target_dte == dte) & (TA.x.round(2) == x)]
        ne = base[~base.ein.astype(bool)]
        rec('A', f'{dte}d x={x:.0%} 全部', ew5_boot(base, 'D', 'bQ'), dte=dte, x=x)
        rec('A', f'{dte}d x={x:.0%} 不跨财报', ew5_boot(ne, 'D', 'bQ'), dte=dte, x=x)
        rec('A', f'{dte}d x={x:.0%} 跨财报', ew5_boot(base[base.ein.astype(bool)], 'D', 'bQ'), dte=dte, x=x)
        post = ne[(ne.td_since >= 0) & (ne.td_since <= 5)]
        rec('A', f'{dte}d x={x:.0%} 不跨且反应日后 0–5 个交易日', ew5_boot(post, 'D', 'bQ'), dte=dte, x=x)
        rec('A', f'{dte}d x={x:.0%} 不跨且反应日后 6+ 个交易日', ew5_boot(ne[ne.td_since > 5], 'D', 'bQ'), dte=dte, x=x)
        for lab, m in (('上次财报 gap ≥ +5%', post.gap >= 0.05), ('上次财报 |gap| < 5%', post.gap.abs() < 0.05),
                       ('上次财报 gap ≤ −5%', post.gap <= -0.05)):
            rec('A', f'{dte}d x={x:.0%} 财报后 0–5 日 & {lab}', ew5_boot(post[m], 'D', 'bQ'), dte=dte, x=x)
# 事后 VRP：signals 全样本按"反应日后天数"分组（30 日内无财报）
S2 = SIG[SIG.ticker.isin(MAIN)].copy().sort_values('date')
S2 = pd.merge_asof(S2, EVs[['ticker', 'react', 'gap']].rename(columns={'react': 'last_react'}), left_on='date',
                   right_on='last_react', by='ticker', direction='backward')
S2['td_since'] = [cal.searchsorted(d) - cal.searchsorted(r) if pd.notna(r) else np.nan for d, r in zip(S2.date, S2.last_react)]
S2['bQ'] = S2.date.dt.year * 4 + (S2.date.dt.month - 1) // 3
S2['vrp'] = S2.vrp_expost
print('  事后 VRP（iv30 − 未来 21 日 RV，波动率点），30 日内无财报：')
for lab, m in (('反应日后 0–5 日', (S2.td_since <= 5)), ('反应日后 6–30 日', (S2.td_since > 5) & (S2.td_since <= 30)),
               ('反应日后 31+ 日', S2.td_since > 30)):
    sub = S2[m & ~S2.earnings_in_30d.astype(bool)] if 'earnings_in_30d' in S2 else S2[m]
    r = ew5_boot(sub, 'vrp', 'bQ')
    print(f'    {lab:<16s} {r["mean"]*100:+.2f} [{r["lo"]*100:+.2f}, {r["hi"]*100:+.2f}] n={r["n"]}')
    out_rows.append(dict(test='A-vrp', label=lab, **{k: r[k] for k in ('n', 'mean', 'lo', 'hi', 'win', 'med')}))
S3 = SIG[SIG.ticker.isin(MAIN)].copy()
S3['bQ'] = S3.date.dt.year * 4 + (S3.date.dt.month - 1) // 3
S3['vrp'] = S3.vrp_expost
for lab, m in (('30 日内无财报（全部）', ~S3.earnings_in_30d.astype(bool)), ('30 日内有财报', S3.earnings_in_30d.astype(bool))):
    r = ew5_boot(S3[m], 'vrp', 'bQ')
    print(f'    {lab:<16s} {r["mean"]*100:+.2f} [{r["lo"]*100:+.2f}, {r["hi"]*100:+.2f}] n={r["n"]}')
    for tk in MAIN:
        v = S3[m & (S3.ticker == tk)].vrp.mean() * 100
        print(f'       {tk} {v:+.2f}')

# ----------------------------------------------------------------------------------------------
# B  极远虚值（x = 15%、20%），到期时点 CC−HOLD
# ----------------------------------------------------------------------------------------------
print('\n=== B 极远虚值，到期时点 CC−HOLD（bid；等同到期立即买回 R1 的到期口径） ===')
P = pd.read_csv(DATA / 'options' / 'premium_panel_dolthub.csv', parse_dates=['date', 'expiry'])
P['x'] = P.x.round(4)
ok = P.ticker.isin(MAIN) & P.strike.notna() & (P.illiquid == 0) & (P.spot_flag == 0) & (P.bid > 0) & (P.expiry <= LAST)
PB = P[ok & P.x.isin([0.15, 0.20])].copy()
ci = px['close']
i = cal.get_indexer(PB.date)
assert (i >= 0).all()
e = np.searchsorted(cal.values, PB.expiry.values, side='right') - 1
S = np.array([ci[tk].iloc[k] for tk, k in zip(PB.ticker, i)])
SE = np.array([ci[tk].iloc[k] for tk, k in zip(PB.ticker, e)])
K = PB.strike_adj.values
pb = PB.bid.values * PB.adj_factor.values
g = G.values[e] / G.values[i]
PB['D'] = (pb * g - np.maximum(SE - K, 0)) / S
PB['prem'] = pb / S
PB['assigned'] = SE >= K
# 起点当日盘后（AMC）公布：EV.pre 对 AMC 就是公布日本身，反应落在窗口内，按跨财报计（与 T 相同）
PB['ein'] = PB.earnings_in_window.astype(bool) | pd.Series(
    [(tk, d) in set(zip(EV[EV.timing != 'BMO'].ticker, EV[EV.timing != 'BMO'].pre)) for tk, d in zip(PB.ticker, PB.date)],
    index=PB.index)
PB['bQ'] = PB.date.dt.year * 4 + (PB.date.dt.month - 1) // 3
# 对账：x=15% 与 T 的 D_CC-HOLD_e
chk = PB[PB.x == 0.15].merge(T[T.x.round(2) == 0.15][['ticker', 'date', 'target_dte', 'D_CC-HOLD_e']],
                              on=['ticker', 'date', 'target_dte'], how='inner')
print(f'  x=15% 与 T 对账：{len(chk)} 行，最大绝对差 {np.abs(chk.D - chk["D_CC-HOLD_e"]).max():.2e}')
for dte in (30, 60):
    for x in (0.15, 0.20):
        b = PB[(PB.target_dte == dte) & (PB.x == x)]
        rec('B', f'{dte}d x={x:.0%} 全部 (权利金 {b.groupby("ticker").prem.mean().mean()*100:.2f}%, '
                 f'P(行权) {b.groupby("ticker").assigned.mean().mean()*100:.0f}%)', ew5_boot(b, 'D', 'bQ'), dte=dte, x=x)
        rec('B', f'{dte}d x={x:.0%} 不跨财报', ew5_boot(b[~b.ein], 'D', 'bQ'), dte=dte, x=x)
        for tk in MAIN:
            bt = b[b.ticker == tk]
            print(f'      {tk:<5s} mean {bt.D.mean()*100:+.2f}%  prem {bt.prem.mean()*100:.2f}%  '
                  f'P(assign) {bt.assigned.mean()*100:.1f}%  worst1% {np.percentile(bt.D, 1)*100:+.1f}%')
            out_rows.append(dict(test='B-name', label=f'{tk} {dte}d x={x:.0%}', n=len(bt), mean=bt.D.mean(),
                                 lo=np.nan, hi=np.nan, win=(bt.D > 0).mean(), med=bt.D.median(), dte=dte, x=x))

# ----------------------------------------------------------------------------------------------
# C  IV 相对自身历史低（+ 接近 52 周高点）
# ----------------------------------------------------------------------------------------------
print('\n=== C IV 自身百分位分组，到期时点 CC−HOLD（x=10%） ===')
hi252 = ci.rolling(252, min_periods=200).max()
TA['near_high'] = [ci[tk].loc[d] / hi252[tk].loc[d] >= 0.95 if pd.notna(hi252[tk].loc[d]) else np.nan
                   for tk, d in zip(TA.ticker, TA.date)]
for dte in (30, 60):
    base = TA[(TA.target_dte == dte) & (TA.x.round(2) == 0.10)]
    for lab, m in (('IV 百分位 ≤ 20', base.iv30_pct_252obs <= 20), ('IV 百分位 20–80', base.iv30_pct_252obs.between(20, 80, inclusive='neither')),
                   ('IV 百分位 ≥ 80', base.iv30_pct_252obs >= 80),
                   ('IV 百分位 ≤ 20 & 不跨财报', (base.iv30_pct_252obs <= 20) & ~base.ein.astype(bool)),
                   ('IV 百分位 ≤ 30 & 距 252 日高点 ≤ 5%', (base.iv30_pct_252obs <= 30) & (base.near_high == True)),
                   ('距 252 日高点 ≤ 5%（任意 IV）', base.near_high == True)):
        rec('C', f'{dte}d x=10% {lab}', ew5_boot(base[m], 'D', 'bQ'), dte=dte, x=0.10)
    for lab, m in (('IV 百分位 ≤ 20', base.iv30_pct_252obs <= 20), ('IV 百分位 ≥ 80', base.iv30_pct_252obs >= 80)):
        r = ew5_boot(base[m], 'vrp_expost', 'bQ')
        print(f'    事后 VRP {dte}d {lab}: {r["mean"]*100:+.2f} [{r["lo"]*100:+.2f}, {r["hi"]*100:+.2f}] 波动率点')

# ----------------------------------------------------------------------------------------------
# D  P-5：限价卖出成交后，N 日内挂买入限价 L，不成交保持减仓
# ----------------------------------------------------------------------------------------------
print('\n=== D P-5：LMT 成交后 N 日买入限价 L，不成交保持减仓；e+126 时 ===')
op, lo_, cl = px['open'], px['low'], px['close']
Gv = G.values


def p5_value(row, L_rule, N):
    """返回 (V_H / S_t, 是否回补)；未成交 LMT 的起点返回 V_HOLD。"""
    tk = row.ticker
    iH = cal.get_loc(row['H_date_e+126'])
    S_t = row.S
    if not row.lmt_filled:
        return cl[tk].iloc[iH] / S_t, False
    j = cal.get_loc(row.lmt_fill_date)
    Pf = row.lmt_fill_px
    L = {'Pf-5%': Pf * 0.95, 'Pf-10%': Pf * 0.90, 'S_t': S_t}[L_rule]
    lo_a = lo_[tk].values
    op_a = op[tk].values
    for k in range(j + 1, min(j + N, iH) + 1):
        if lo_a[k] <= L:
            px_buy = min(L, op_a[k])
            cash = Pf * Gv[k] / Gv[j]
            return cash / px_buy * cl[tk].iloc[iH] / S_t, True
    return Pf * Gv[iH] / Gv[j] / S_t, False


TD = T[T['H_date_e+126'].notna() & T.x.round(2).isin([0.08, 0.10, 0.15])].copy()
# 对账：不回补版本 = T 的 V_LMT_e+126
v0 = []
for _, row in TD[TD.x.round(2) == 0.10].head(3000).iterrows():
    tk = row.ticker
    iH = cal.get_loc(row['H_date_e+126'])
    if row.lmt_filled:
        j = cal.get_loc(row.lmt_fill_date)
        v0.append(row.lmt_fill_px * Gv[iH] / Gv[j] / row.S - row['V_LMT_e+126'])
    else:
        v0.append(cl[tk].iloc[iH] / row.S - row['V_LMT_e+126'])
print(f'  不回补版本与 T 的 V_LMT_e+126 对账（3000 行）最大绝对差 {np.max(np.abs(v0)):.2e}')
for dte in (30, 60):
    for x in (0.10,):
        base = TD[(TD.target_dte == dte) & (TD.x.round(2) == x)].copy()
        base['D_LMT'] = base['V_LMT_e+126'] - base['V_HOLD_e+126']
        rec('D', f'{dte}d x={x:.0%} 只减仓 LMT−HOLD（对照）', ew5_boot(base, 'D_LMT', 'bY'), dte=dte, x=x)
        for L_rule in ('Pf-5%', 'Pf-10%', 'S_t'):
            for N in (21, 63):
                res = [p5_value(r, L_rule, N) for _, r in base.iterrows()]
                base['V_P5'] = [a for a, _ in res]
                base['rebuy'] = [b for _, b in res]
                base['P5_HOLD'] = base.V_P5 - base['V_HOLD_e+126']
                base['P5_LMT'] = base.V_P5 - base['V_LMT_e+126']
                filled = base[base.lmt_filled.astype(bool)]
                rb = filled.groupby('ticker').rebuy.mean().mean()
                rec('D', f'{dte}d x={x:.0%} P-5 L={L_rule} N={N}: P5−HOLD (回补率 {rb*100:.0f}%)',
                    ew5_boot(base, 'P5_HOLD', 'bY'), dte=dte, x=x)
                rec('D', f'{dte}d x={x:.0%} P-5 L={L_rule} N={N}: P5−LMT', ew5_boot(base, 'P5_LMT', 'bY'), dte=dte, x=x)

# ----------------------------------------------------------------------------------------------
# E  只持有财报事件的短 call
# ----------------------------------------------------------------------------------------------
print('\n=== E 事件短 call：财报前收盘按 bid 卖 30 天 call，反应日收盘买回（叠加层相对持有） ===')


def bs_call(S, K, T_, r, sig):
    if T_ <= 0 or sig <= 0:
        return max(S - K, 0.0)
    d1 = (math.log(S / K) + (r + 0.5 * sig * sig) * T_) / (sig * math.sqrt(T_))
    d2 = d1 - sig * math.sqrt(T_)
    return S * norm.cdf(d1) - K * math.exp(-r * T_) * norm.cdf(d2)


PA = P[P.ticker.isin(MAIN) & P.strike.notna() & (P.bid > 0) & (P.spot_flag == 0)].copy()
pdates = {tk: np.array(sorted(PA[PA.ticker == tk].date.unique())) for tk in MAIN}
PAi = PA.set_index(['ticker', 'date']).sort_index()
rows = []
for _, ev in EV.iterrows():
    tk = ev.ticker
    dts = pdates[tk]
    ks = np.searchsorted(dts, np.datetime64(ev.pre), side='right') - 1
    kb = np.searchsorted(dts, np.datetime64(ev.react), side='left')
    if ks < 0 or kb >= len(dts):
        continue
    s, b = pd.Timestamp(dts[ks]), pd.Timestamp(dts[kb])
    if cal.get_loc(ev.pre) - cal.get_loc(s) > 2 or cal.get_loc(b) - cal.get_loc(ev.react) > 2:
        continue
    try:
        ps = PAi.loc[(tk, s)]
        pbq = PAi.loc[(tk, b)]
    except KeyError:
        continue
    for x in (0.10, 0.15, 0.20):
        r0 = ps[(ps.target_dte == 30) & (ps.x.round(2) == x)]
        if r0.empty:
            continue
        r0 = r0.iloc[0]
        if r0.expiry <= b:
            continue
        S_s, S_b = ci[tk].loc[s], ci[tk].loc[b]
        K_adj = r0.strike_adj
        sell = r0.bid * r0.adj_factor
        same = pbq[(pbq.expiry == r0.expiry) & (np.isclose(pbq.strike, r0.strike))]
        sm = pbq[pbq.target_dte == 30].dropna(subset=['iv'])
        if sm.empty:
            continue
        # 模型价（无论是否有同合约报价都算，用于核对模型偏差）
        pts = sorted(set(zip(sm.moneyness_close.values, sm.iv.values)))
        atm = sm.iv_atm_call.dropna()
        if len(atm):
            pts = sorted(pts + [(0.0, float(atm.iloc[0]))])
        m_ = K_adj / S_b - 1
        xs_, ys_ = zip(*pts)
        sig_ = float(np.interp(m_, xs_, ys_))
        mid_model = bs_call(S_b, K_adj, (r0.expiry - b).days / 365.0, float(R.loc[b]), sig_)
        near_ = sm.iloc[np.argmin(np.abs(sm.moneyness_close.values - m_))]
        hs_ = min(float(near_.spread_pct) / 2, 0.5) if pd.notna(near_.spread_pct) else 0.05
        ask_model = mid_model * (1 + hs_)
        if not same.empty and same.iloc[0].ask > 0:
            buy = same.iloc[0].ask * same.iloc[0].adj_factor
            mid_b = same.iloc[0].mid * same.iloc[0].adj_factor
            src = 'quote'
        else:
            pts = sorted(set(zip(sm.moneyness_close.values, sm.iv.values)))
            atm = sm.iv_atm_call.dropna()
            if len(atm):
                pts = sorted(pts + [(0.0, float(atm.iloc[0]))])
            m = K_adj / S_b - 1
            xs_, ys_ = zip(*pts)
            sig = float(np.interp(m, xs_, ys_))
            T_rem = (r0.expiry - b).days / 365.0
            rr = float(R.loc[b])
            mid = bs_call(S_b, K_adj, T_rem, rr, sig)
            near = sm.iloc[np.argmin(np.abs(sm.moneyness_close.values - m))]
            hs = min(float(near.spread_pct) / 2, 0.5) if pd.notna(near.spread_pct) else 0.05
            buy = mid * (1 + hs) + (0.0 if mid > 0 else 0.01 * r0.adj_factor)
            mid_b = mid
            src = 'model'
        g_ = G.loc[b] / G.loc[s]
        rows.append(dict(ticker=tk, edate=ev.edate, s=s, b=b, x=x, gap=ev.gap, S_s=S_s, S_b=S_b, K=K_adj,
                         sell=sell / S_s, buy=buy / S_s, pnl=(sell * g_ - buy) / S_s, src=src,
                         pnl_mid=(r0.mid * r0.adj_factor * g_ - mid_b) / S_s, ask_model=ask_model / S_s,
                         itm=S_b >= K_adj, yr=s.year))
E5 = pd.DataFrame(rows)
E5['blk'] = E5.edate.dt.year * 4 + (E5.edate.dt.month - 1) // 3
print('  事件数', E5.groupby('x').size().to_dict(), ' 买回价来源', E5.groupby(['x', 'src']).size().to_dict())
for x in (0.10, 0.15, 0.20):
    ex = E5[E5.x == x]
    rec('E', f'x={x:.0%} 全部事件', ew5_boot(ex, 'pnl', 'blk'), x=x)
    rec('E', f'x={x:.0%} 2023 年起', ew5_boot(ex[ex.yr >= 2023], 'pnl', 'blk'), x=x)
    rec('E', f'x={x:.0%} 2019–2022', ew5_boot(ex[ex.yr < 2023], 'pnl', 'blk'), x=x)
    rec('E', f'x={x:.0%} 只用真实报价买回的事件', ew5_boot(ex[ex.src == 'quote'], 'pnl', 'blk'), x=x)
    for tk in MAIN:
        et = ex[ex.ticker == tk]
        print(f'      {tk:<5s} n={len(et):2d} mean {et.pnl.mean()*100:+.2f}% med {et.pnl.median()*100:+.2f}% '
              f'win {(et.pnl > 0).mean()*100:.0f}% worst {et.pnl.min()*100:+.1f}% 卖价 {et.sell.mean()*100:.2f}% '
              f'买回 {et.buy.mean()*100:.2f}% 价内 {et.itm.mean()*100:.0f}%')
        out_rows.append(dict(test='E-name', label=f'{tk} x={x:.0%}', n=len(et), mean=et.pnl.mean(), lo=np.nan, hi=np.nan,
                             win=(et.pnl > 0).mean(), med=et.pnl.median(), x=x))
# 模型买回价 vs 真实 ask 的偏差（有同合约报价的事件上，用模型重算一次）
E5.to_csv(OUT / 'R2_steelman_event_trades.csv', index=False)

# E 补充：模型核对与 mid-to-mid
q_ = E5[E5.src == 'quote']
print(f'  模型买回价 / 真实 ask（有同合约报价的 {len(q_)} 个事件）：中位 {np.median(q_.ask_model / q_.buy):.3f}，'
      f'均值 {np.mean(q_.ask_model / q_.buy):.3f}；按占 S 计平均差 {np.mean(q_.ask_model - q_.buy)*100:+.3f} pt')
for x in (0.10, 0.15, 0.20):
    ex = E5[E5.x == x]
    rec('E', f'x={x:.0%} mid-to-mid（不计价差）', ew5_boot(ex, 'pnl_mid', 'blk'), x=x)
    # 只看有同合约报价的事件时，按模型价重算，检验"真实报价子样本为正"是否只是选样
    qq = ex[ex.src == 'quote'].copy()
    qq['pnl_model'] = qq.sell - qq.ask_model
    print(f'    x={x:.0%} 报价子样本：真实 ask {qq.pnl.mean()*100:+.2f}%  模型 ask {qq.pnl_model.mean()*100:+.2f}%  '
          f'该子样本平均 gap {qq.gap.mean()*100:+.1f}% vs 全部 {ex.gap.mean()*100:+.1f}%；价内 {qq.itm.mean()*100:.0f}% vs {ex.itm.mean()*100:.0f}%')

# B 补充：到期损失 / 权利金（30 天，按名字；x=10% 取自 T）
print('\n=== B 补充：到期时点 CC−HOLD ÷ bid 权利金（越远越"贵"还是越"便宜"）===')
T10 = T[(T.target_dte == 30) & (T.x.round(2) == 0.10)]
for tk in MAIN:
    a = T10[T10.ticker == tk]
    r10 = a['D_CC-HOLD_e'].mean() / a.prem_bid_pct.mean()
    b15 = PB[(PB.ticker == tk) & (PB.target_dte == 30) & (PB.x == 0.15)]
    b20 = PB[(PB.ticker == tk) & (PB.target_dte == 30) & (PB.x == 0.20)]
    print(f'  {tk:<5s} x=10% {r10:+.2f}  x=15% {b15.D.mean()/b15.prem.mean():+.2f}  x=20% {b20.D.mean()/b20.prem.mean():+.2f}')
ew = lambda d, c: d.groupby('ticker')[c].mean().mean()
print(f'  EW5   x=10% {ew(T10, "D_CC-HOLD_e")/ew(T10, "prem_bid_pct"):+.2f}  '
      f'x=15% {ew(PB[(PB.target_dte==30)&(PB.x==0.15)], "D")/ew(PB[(PB.target_dte==30)&(PB.x==0.15)], "prem"):+.2f}  '
      f'x=20% {ew(PB[(PB.target_dte==30)&(PB.x==0.20)], "D")/ew(PB[(PB.target_dte==30)&(PB.x==0.20)], "prem"):+.2f}')

# D 补充：P-5（L = Pf−5%，N = 63）按事后判断对错与 regime 拆分；与 CC 比较
print('\n=== D 补充：P-5（L=Pf−5%，N=63）拆分 ===')
for dte in (30, 60):
    base = TD[(TD.target_dte == dte) & (TD.x.round(2) == 0.10)].copy()
    res = [p5_value(r, 'Pf-5%', 63) for _, r in base.iterrows()]
    base['V_P5'] = [a for a, _ in res]
    base['rebuy'] = [b for _, b in res]
    base['P5_HOLD'] = base.V_P5 - base['V_HOLD_e+126']
    base['P5_LMT'] = base.V_P5 - base['V_LMT_e+126']
    base['P5_CC'] = base.V_P5 - base['V_CC_e+126']
    base['CC_HOLD'] = base['V_CC_e+126'] - base['V_HOLD_e+126']
    rec('D2', f'{dte}d CC−HOLD e+126（对照）', ew5_boot(base, 'CC_HOLD', 'bY'), dte=dte)
    rec('D2', f'{dte}d P5−CC e+126', ew5_boot(base, 'P5_CC', 'bY'), dte=dte)
    closeH = np.array([cl[tk].loc[h] for tk, h in zip(base.ticker, base['H_date_e+126'])])
    right = closeH < base.K.values
    rec('D2', f'{dte}d 判断正确(收盘H<K) P5−LMT', ew5_boot(base[right], 'P5_LMT', 'bY'), dte=dte)
    rec('D2', f'{dte}d 判断错误(收盘H≥K) P5−LMT', ew5_boot(base[~right], 'P5_LMT', 'bY'), dte=dte)
    f_ = base[base.lmt_filled.astype(bool)]
    rec('D2', f'{dte}d 已回补的路径 P5−HOLD', ew5_boot(f_[f_.rebuy], 'P5_HOLD', 'bY'), dte=dte)
    rec('D2', f'{dte}d LMT 成交但未回补 P5−HOLD', ew5_boot(f_[~f_.rebuy], 'P5_HOLD', 'bY'), dte=dte)
    for reg in ('2022', '2023-2024', '2025-今'):
        sub = base[base.regime == reg]
        rec('D2', f'{dte}d regime {reg} P5−LMT', ew5_boot(sub, 'P5_LMT', 'bQ'), dte=dte)
        rec('D2', f'{dte}d regime {reg} P5−HOLD', ew5_boot(sub, 'P5_HOLD', 'bQ'), dte=dte)

# ----------------------------------------------------------------------------------------------
# F  阶梯每档代价（T_trim_summary 摘录）
# ----------------------------------------------------------------------------------------------
print('\n=== F 限价阶梯每一档：LMT−HOLD（EW5，全部起点）===')
TS = pd.read_csv(ROOT / 'research/strategy/T_trim_summary.csv')
q = TS[(TS.ticker == 'EW5') & (TS.comp == 'LMT-HOLD') & (TS.stratum == 'all') & TS.horizon.isin(['e', 'e+126'])]
print(q[['target_dte', 'x', 'horizon', 'mean', 'ci_lo', 'ci_hi', 'median', 'win']].to_string(index=False))

pd.DataFrame(out_rows).to_csv(OUT / 'R2_steelman_results.csv', index=False)
print('\n写出', OUT / 'R2_steelman_results.csv')

# ----------------------------------------------------------------------------------------------
# D3  回补率是"均值回复"还是"波动率"：与无漂移 GBM 的首达概率对比
#     P(N 日内最低 ≤ L) 的无漂移基准 = 2·Φ(ln(L/Pf) / (σ·√(N/252)))，σ = 成交日前 63 日已实现波动
# ----------------------------------------------------------------------------------------------
print('\n=== D3 回补率 vs 无漂移随机游走基准（x=10%，LMT 成交的起点）===')
lr = np.log(cl).diff()
rv63 = lr.rolling(63).std() * np.sqrt(252)
for dte in (30, 60):
    base = TD[(TD.target_dte == dte) & (TD.x.round(2) == 0.10) & TD.lmt_filled.astype(bool)].copy()
    for L_rule, N in (('Pf-5%', 63), ('S_t', 63), ('Pf-10%', 63)):
        act, bench = [], []
        for _, r in base.iterrows():
            v, rb = p5_value(r, L_rule, N)
            act.append(rb)
            Pf = r.lmt_fill_px
            L = {'Pf-5%': Pf * 0.95, 'Pf-10%': Pf * 0.90, 'S_t': r.S}[L_rule]
            sig = rv63[r.ticker].loc[r.lmt_fill_date]
            bench.append(min(1.0, 2 * norm.cdf(math.log(L / Pf) / (sig * math.sqrt(N / 252)))))
        base['act'] = act
        base['bench'] = bench
        a = base.groupby('ticker').act.mean().mean()
        bm = base.groupby('ticker').bench.mean().mean()
        print(f'  {dte}d L={L_rule} N={N}: 实际回补率 {a*100:.0f}%  无漂移基准 {bm*100:.0f}%')
