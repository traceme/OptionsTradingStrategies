#!/usr/bin/env python3
"""
独立核查 T（trim_execution.py）与 K（capacity_snapshot.py）的关键数字。
不 import 被核查脚本；逐行循环重算，与其输出 CSV / 报告数字对比。输出 research/strategy/V_verify_log.txt。

T 部分
  T1 逐起点重算（日期切片 + 逐行循环，不用向量化 searchsorted），与 T_trim_detail.csv 的状态 / V 值逐行对比
  T2 EW5 x=10% 的执行概率、状态占比、CC−LMT 均值（e 与 e+126），INTC 60d 10% CC−LMT
  T3 独立季度块 bootstrap（不同种子）复核 CI 方向
  T4 报告中硬编码的断言（"CI 全部跨 0"、"CI 全 >0"）与范围
  T5 事后判断对错拆分的范围（规则 (5) 的 "1–5%"）
  T6 非重叠：独立实现一个相位
  T7 权利金尺度与 B-1 premium_bid_pct 的差
K 部分
  K1–K8 直接从原始链快照 / 缓存 / 价格 / 13F 复核容量与状态表数字
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'strategy'
LOG = []


def say(*a):
    s = ' '.join(str(x) for x in a)
    print(s, flush=True)
    LOG.append(s)


# 断言（OPT-05）：每项把独立重算与被核查的 CSV 或报告口径比较；期望值现场从 CSV 读取，不写死结果
CHECKS = []


def vchk(name, ok, detail=''):
    CHECKS.append(dict(check=name, passed=bool(ok), detail=str(detail)))
    say(f"  [{'OK' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ''))


MAIN = ['NVDA', 'GOOGL', 'MU', 'INTC', 'LITE']

# =====================================================================================
# T
# =====================================================================================
say('=' * 30, 'T：目标价减仓执行', '=' * 30)
ohlc = pd.read_parquet(DATA / 'prices_ohlcv.parquet')
ohlc['date'] = pd.to_datetime(ohlc['date'])
cal = pd.DatetimeIndex(sorted(ohlc[ohlc.ticker == 'NVDA'].date.unique()))
last = cal[-1]

# 利率：前一交易日 ^IRX × 日历日 / 360，逐日复利（独立写法：Series.cumprod）
rt = pd.read_csv(DATA / 'aux' / 'dtb3_daily.csv', parse_dates=['date']).set_index('date')['rate_pct'] / 100
r_on_cal = rt.reindex(rt.index.union(cal)).ffill().reindex(cal).bfill()
days = pd.Series(cal, index=cal).diff().dt.days.fillna(0)
fac = 1 + r_on_cal.shift(1).fillna(0) * days / 360
G = fac.cumprod()

pan = pd.read_csv(DATA / 'options' / 'premium_panel_dolthub.csv', parse_dates=['date', 'expiry'])
pan = pan[pan.ticker.isin(MAIN + ['TSM']) & pan.target_dte.isin([30, 60])]
pan['x'] = pan.x.round(4)
pan = pan[pan.x.isin([0.08, 0.10, 0.15])]
pan = pan[pan.strike.notna() & (pan.illiquid == 0) & (pan.spot_flag == 0) & (pan.bid > 0) & (pan.expiry <= last)]
say(f'面板起点 {len(pan):,}（报告 30,694）')

rows = []
px = {tk: ohlc[ohlc.ticker == tk].set_index('date').sort_index().reindex(cal) for tk in MAIN + ['TSM']}
for r in pan.itertuples(index=False):
    p = px[r.ticker]
    t = r.date
    e_date = cal[cal <= r.expiry][-1]
    S = p.at[t, 'close']
    K = r.strike_adj
    prem = r.bid * r.adj_factor
    win = p.loc[(p.index > t) & (p.index <= e_date)]
    hit = win.index[win.high >= K]
    ce = p.at[e_date, 'close']
    if len(hit):
        jd = hit[0]
        fill = max(K, p.at[jd, 'open'])
    else:
        jd, fill = None, np.nan
    assigned = ce >= K
    state = 'a' if (jd is not None and assigned) else ('b' if jd is not None else ('c' if not assigned else 'd'))
    out = dict(ticker=r.ticker, date=t, x=r.x, target_dte=r.target_dte, state=state, filled=jd is not None, assigned=assigned,
               ein=bool(r.earnings_in_window), prem_pct=prem / S, prem_b1=r.premium_bid_pct)
    ie = cal.get_loc(e_date)
    for hn, d in (('e', 0), ('e+126', 126)):
        if ie + d > len(cal) - 1:
            out[f'cc_{hn}'] = out[f'lmt_{hn}'] = out[f'now_{hn}'] = out[f'hold_{hn}'] = np.nan
            out[f'close_{hn}'] = np.nan
            continue
        H = cal[ie + d]
        cH = p.at[H, 'close']
        cc = prem * G[H] / G[t] + (K * G[H] / G[e_date] if assigned else cH)
        lmt = fill * G[H] / G[jd] if jd is not None else cH
        out[f'cc_{hn}'] = cc / S
        out[f'lmt_{hn}'] = lmt / S
        out[f'now_{hn}'] = G[H] / G[t]
        out[f'hold_{hn}'] = cH / S
        out[f'right_{hn}'] = cH < K
    rows.append(out)
V = pd.DataFrame(rows)
V['d_e'] = V.cc_e - V.lmt_e
V['d_126'] = V['cc_e+126'] - V['lmt_e+126']
V['lmtnow_e'] = V.lmt_e - V.now_e
V['nowhold_e'] = V.now_e - V.hold_e
say(f"状态 d（CC 行权但 LMT 未成交）: {(V.state == 'd').sum()} 例")
vchk('状态 d（CC 行权但 LMT 未成交）不存在', (V.state == 'd').sum() == 0, int((V.state == 'd').sum()))

# ---- T1 与明细逐行对比
det = pd.read_csv(OUT / 'T_trim_detail.csv', parse_dates=['date'],
                  usecols=['ticker', 'date', 'x', 'target_dte', 'state', 'V_CC_e', 'V_LMT_e', 'V_CC_e+126', 'V_LMT_e+126'])
det['x'] = det.x.round(4)
m = V.merge(det, on=['ticker', 'date', 'x', 'target_dte'], how='outer', indicator=True)
say('T1 合并:', m._merge.value_counts().to_dict())
m = m[m._merge == 'both']
say(f"T1 状态不一致 {(m.state_x != m.state_y).sum()} 行；|ΔV_CC_e| max {np.nanmax(np.abs(m.cc_e - m.V_CC_e)):.2e}，"
    f"|ΔV_LMT_e| max {np.nanmax(np.abs(m.lmt_e - m.V_LMT_e)):.2e}，|ΔV_CC_e+126| max {np.nanmax(np.abs(m['cc_e+126'] - m['V_CC_e+126'])):.2e}，"
    f"|ΔV_LMT_e+126| max {np.nanmax(np.abs(m['lmt_e+126'] - m['V_LMT_e+126'])):.2e}")
_mv = m._merge.value_counts() if '_merge' in m else None
vchk('T1 起点集合与 T_trim_detail.csv 完全一致', len(m) == len(det) == len(V), f"独立 {len(V)}，明细 {len(det)}，合并 {len(m)}")
vchk('T1 状态逐行一致', int((m.state_x != m.state_y).sum()) == 0, int((m.state_x != m.state_y).sum()))
_dmax = max(np.nanmax(np.abs(m[a] - m[b])) for a, b in [('cc_e', 'V_CC_e'), ('lmt_e', 'V_LMT_e'), ('cc_e+126', 'V_CC_e+126'), ('lmt_e+126', 'V_LMT_e+126')])
vchk('T1 V 值逐行一致（CSV 6 位小数舍入内）', _dmax <= 1e-5, f"max |Δ| {_dmax:.2e}")


# ---- T2 关键数字
def ew(col, dte, x, f=None, tickers=MAIN):
    g = V[V.ticker.isin(tickers) & (V.target_dte == dte) & (V.x == x)]
    if f is not None:
        g = g[f(g)]
    return g.groupby('ticker')[col].mean().mean()


for dte in (30, 60):
    g = V[V.ticker.isin(MAIN) & (V.target_dte == dte) & (V.x == 0.10)]
    pl = g.groupby('ticker').filled.mean().mean()
    pc = g.groupby('ticker').assigned.mean().mean()
    sb = g.groupby('ticker').state.apply(lambda s: (s == 'b').mean()).mean()
    say(f"T2 EW5 {dte}d x=10%: P(LMT) {pl:.1%}  P(CC) {pc:.1%}  比 {pl / pc:.2f}  回落占比 {sb:.1%}  回落/LMT成交 {sb / pl:.1%}  "
        f"CC−LMT@e {ew('d_e', dte, 0.10):+.2%}  CC−LMT@e+126 {ew('d_126', dte, 0.10):+.2%}")
ratios = []
for dte in (30, 60):
    for x in (0.08, 0.10, 0.15):
        g = V[V.ticker.isin(MAIN) & (V.target_dte == dte) & (V.x == x)]
        ratios.append(g.groupby('ticker').filled.mean().mean() / g.groupby('ticker').assigned.mean().mean())
say(f"T2 P(LMT)/P(CC) 6 组合范围 {min(ratios):.3f}–{max(ratios):.3f}")
say(f"T2 INTC 60d 10% CC−LMT@e {V[(V.ticker == 'INTC') & (V.target_dte == 60) & (V.x == 0.10)].d_e.mean():+.2%}（报告 −1.56%）")
say(f"T2 NVDA 60d 10% 不跨财报 CC−LMT@e {V[(V.ticker == 'NVDA') & (V.target_dte == 60) & (V.x == 0.10) & ~V.ein].d_e.mean():+.2%}（报告 +1.09%）")
_ex = pd.read_csv(OUT / 'T_trim_exec.csv')
_sm = pd.read_csv(OUT / 'T_trim_summary.csv')
_sm['x'] = _sm.x.round(4)
_ex['x'] = _ex.x.round(4)


def _sm1(tk, dte, x, comp, hz='e', st='all', col='mean'):
    q = _sm[(_sm.ticker == tk) & (_sm.target_dte == dte) & (_sm.x == x) & (_sm.comp == comp) & (_sm.horizon == hz) & (_sm.stratum == st)]
    assert len(q) == 1, (tk, dte, x, comp, hz, st, len(q))
    return float(q.iloc[0][col])


for dte in (30, 60):
    g = V[V.ticker.isin(MAIN) & (V.target_dte == dte) & (V.x == 0.10)]
    er = _ex[(_ex.ticker == 'EW5') & (_ex.target_dte == dte) & (_ex.x == 0.10) & (_ex.stratum == 'all')].iloc[0]
    got = (g.groupby('ticker').filled.mean().mean(), g.groupby('ticker').assigned.mean().mean(),
           g.groupby('ticker').state.apply(lambda s_: (s_ == 'b').mean()).mean())
    want = (er.p_lmt_fill, er.p_cc_assign, er.share_b)
    vchk(f'T2 EW5 {dte}d x=10% 成交概率 / 行权概率 / 回落占比 = T_trim_exec.csv', max(abs(a - b) for a, b in zip(got, want)) < 5e-5,
        f"独立 {[round(v, 4) for v in got]} vs CSV {[round(float(v), 4) for v in want]}")
    for hz, col in (('e', 'd_e'), ('e+126', 'd_126')):
        a, b = ew(col, dte, 0.10), _sm1('EW5', dte, 0.10, 'CC-LMT', hz)
        vchk(f'T2 EW5 {dte}d x=10% CC−LMT@{hz} = T_trim_summary.csv', abs(a - b) < 5e-5, f"{a:+.4%} vs {b:+.4%}")
_a = V[(V.ticker == 'INTC') & (V.target_dte == 60) & (V.x == 0.10)].d_e.mean()
vchk('T2 INTC 60d 10% CC−LMT@e = T_trim_summary.csv', abs(_a - _sm1('INTC', 60, 0.10, 'CC-LMT')) < 5e-5,
    f"{_a:+.4%} vs {_sm1('INTC', 60, 0.10, 'CC-LMT'):+.4%}")

# ---- T3 独立块 bootstrap
rng = np.random.default_rng(7)


def boot_ci(g, col, nb=2000):
    g = g[g[col].notna()].copy()
    g['blk'] = g.date.dt.year * 4 + (g.date.dt.month - 1) // 3
    blks = np.sort(g.blk.unique())
    by = {tk: gg.groupby('blk')[col].agg(['sum', 'count']).reindex(blks).fillna(0) for tk, gg in g.groupby('ticker')}
    est = []
    for _ in range(nb):
        pick = rng.choice(blks, size=len(blks), replace=True)
        ms = []
        for tk, a in by.items():
            s, c = a.loc[pick, 'sum'].sum(), a.loc[pick, 'count'].sum()
            if c > 0:
                ms.append(s / c)
        est.append(np.mean(ms))
    return np.percentile(est, [2.5, 97.5])


for tk, dte in (('INTC', 60), ('EW5', 30), ('EW5', 60)):
    g = V[(V.ticker.isin(MAIN) if tk == 'EW5' else (V.ticker == tk)) & (V.target_dte == dte) & (V.x == 0.10)]
    lo, hi = boot_ci(g, 'd_e')
    say(f"T3 {tk} {dte}d 10% CC−LMT@e 独立季度块 CI [{lo:+.2%}, {hi:+.2%}]")
    slo, shi = _sm1(tk, dte, 0.10, 'CC-LMT', col='ci_lo'), _sm1(tk, dte, 0.10, 'CC-LMT', col='ci_hi')
    side = lambda l_, h_: 'neg' if h_ < 0 else ('pos' if l_ > 0 else 'cross')
    vchk(f'T3 {tk} {dte}d 10% CC−LMT@e 独立 CI 与脚本 CI 对 0 的位置相同', side(lo, hi) == side(slo, shi),
        f"独立 [{lo:+.2%}, {hi:+.2%}] vs 脚本 [{slo:+.2%}, {shi:+.2%}]")

# ---- T4 报告硬编码断言
sm = pd.read_csv(OUT / 'T_trim_summary.csv')
q = sm[(sm.ticker == 'EW5') & (sm.stratum == 'all') & (sm.horizon == 'e')]
a = q[q.comp == 'CC-LMT']
say(f"T4 EW5 CC−LMT@e 6 组合：均值 {a['mean'].min():+.2%}~{a['mean'].max():+.2%}，CI 跨 0 的 {int(((a.ci_lo < 0) & (a.ci_hi > 0)).sum())}/6；"
    f"最接近 0 的上限 {a.ci_hi.min():+.4%}（{int(a.loc[a.ci_hi.idxmin(), 'target_dte'])}d {a.loc[a.ci_hi.idxmin(), 'x']:.0%}）")
b = q[q.comp == 'LMT-NOW']
say(f"T4 EW5 LMT−NOW@e 均值 {b['mean'].min():+.2%}~{b['mean'].max():+.2%}，ci_lo>0 的 {int((b.ci_lo > 0).sum())}/6")
c = q[q.comp == 'NOW-HOLD']
say(f"T4 EW5 NOW−HOLD@e 均值 {c['mean'].max():+.2%}~{c['mean'].min():+.2%}")
say(f"T4 独立重算 EW5 LMT−NOW@e 30/10 {ew('lmtnow_e', 30, 0.10):+.2%}，60/10 {ew('lmtnow_e', 60, 0.10):+.2%}；NOW−HOLD 30/10 {ew('nowhold_e', 30, 0.10):+.2%}")
vchk('T4 "五只等权 6 个组合 CC−限价单 CI 全部跨 0"', len(a) == 6 and int(((a.ci_lo < 0) & (a.ci_hi > 0)).sum()) == 6,
    f"{int(((a.ci_lo < 0) & (a.ci_hi > 0)).sum())}/{len(a)}")
vchk('T4 "限价单 − 立即卖出 CI 下限全部 > 0"', len(b) == 6 and int((b.ci_lo > 0).sum()) == 6, f"{int((b.ci_lo > 0).sum())}/{len(b)}")
for dte in (30, 60):
    x1, x2 = ew('lmtnow_e', dte, 0.10), _sm1('EW5', dte, 0.10, 'LMT-NOW')
    vchk(f'T4 EW5 {dte}d 10% LMT−NOW@e 独立 = T_trim_summary.csv', abs(x1 - x2) < 5e-5, f"{x1:+.4%} vs {x2:+.4%}")
ex = pd.read_csv(OUT / 'T_trim_exec.csv')
e5 = ex[(ex.ticker == 'EW5') & (ex.stratum == 'all')]
say(f"T4 EW5 miss_lmt_e+63 范围 {e5['miss_lmt_e+63'].min():.4f}–{e5['miss_lmt_e+63'].max():.4f}（结论写 24–36%，报告第 1 节写 24%–35%）；"
    f"miss_cc_e+63 {e5['miss_cc_e+63'].min():.4f}–{e5['miss_cc_e+63'].max():.4f}")

# ---- T5 规则 (5)："判断正确时 LMT 比 CC 多 1–5%"
sk = pd.read_csv(OUT / 'T_trim_skill_split.csv')
k = sk[(sk.ticker == 'EW5') & (sk.x == 0.10)]
say(f"T5 EW5 x=10% 判断正确时 CC−LMT：{k['CC-LMT|right'].min():+.2%} ~ {k['CC-LMT|right'].max():+.2%}（全部时点，两期限）；"
    f"e+126: 30d {k[(k.target_dte == 30) & (k.horizon == 'e+126')]['CC-LMT|right'].iloc[0]:+.2%} / 60d {k[(k.target_dte == 60) & (k.horizon == 'e+126')]['CC-LMT|right'].iloc[0]:+.2%}")
kk = sk[sk.ticker.isin(MAIN) & (sk.horizon == 'e+126')]
say(f"T5 名字层面 e+126 判断正确时 CC−LMT 范围 {kk['CC-LMT|right'].min():+.2%} ~ {kk['CC-LMT|right'].max():+.2%}")
# 独立重算 EW5 30d x=10% e+126 right
g = V[V.ticker.isin(MAIN) & (V.target_dte == 30) & (V.x == 0.10) & V['cc_e+126'].notna()]
w = 1 / g.groupby('ticker').ticker.transform('size')  # 注意：原脚本权重分母含 NaN 行，这里只含非 NaN 行
rr = g['right_e+126'].astype(bool)
say(f"T5 独立 EW5 30d 10% e+126 right: CC−LMT {np.average(g.d_126[rr], weights=w[rr]):+.2%}；wrong {np.average(g.d_126[~rr], weights=w[~rr]):+.2%}")
_k = sk[(sk.ticker == 'EW5') & (sk.x.round(4) == 0.10) & (sk.target_dte == 30) & (sk.horizon == 'e+126')].iloc[0]
_r, _w = np.average(g.d_126[rr], weights=w[rr]), np.average(g.d_126[~rr], weights=w[~rr])
vchk('T5 EW5 30d 10% e+126 判断对/错时 CC−LMT 与 T_trim_skill_split.csv 同到 0.1 个百分点（权重分母口径不同，见上注）',
    abs(_r - _k['CC-LMT|right']) < 1e-3 and abs(_w - _k['CC-LMT|wrong']) < 1e-3,
    f"right {_r:+.2%} vs {_k['CC-LMT|right']:+.2%}；wrong {_w:+.2%} vs {_k['CC-LMT|wrong']:+.2%}")

# ---- T6 非重叠：INTC 60d 10% 相位 0
g = V[(V.ticker == 'INTC') & (V.target_dte == 60) & (V.x == 0.10)].sort_values('date').reset_index(drop=True)
e_of = {r.date: cal[cal <= pan[(pan.ticker == 'INTC') & (pan.target_dte == 60) & (pan.x == 0.10) & (pan.date == r.date)].expiry.iloc[0]][-1]
        for r in g.itertuples()}
pick, cur = [], g.date.iloc[0]
while True:
    cand = g[g.date >= cur]
    if not len(cand):
        break
    r0 = cand.iloc[0]
    pick.append(r0)
    cur = e_of[r0.date] + pd.Timedelta(days=1)
pk = pd.DataFrame(pick)
say(f"T6 INTC 60d 10% 相位 0 非重叠 n={len(pk)}，CC−LMT@e 均值 {pk.d_e.mean():+.2%}")
mp = pd.read_csv(OUT / 'T_trim_multiphase.csv')
im = mp[(mp.ticker == 'INTC') & (mp.horizon == 'e') & (mp.comp == 'CC-LMT')]
say(f"T6 INTC 多相位 6 组合均值 {sorted(im['mean'].round(4).tolist())}，为负 {int((im['mean'] < 0).sum())}/6")
vchk('T6 "INTC 非重叠多相位 6/6 为负"', len(im) == 6 and int((im['mean'] < 0).sum()) == 6, f"{int((im['mean'] < 0).sum())}/{len(im)}")

# ---- T7 权利金尺度
say(f"T7 bid×adj_factor/close_adj − premium_bid_pct（B-1）: 均值 {(V.prem_pct - V.prem_b1).mean():+.5f}，|max| {(V.prem_pct - V.prem_b1).abs().max():.5f}")
vchk('T7 权利金尺度与 B-1 premium_bid_pct 一致（均值差 < 1e-4，最大差 < 0.5%）',
    abs((V.prem_pct - V.prem_b1).mean()) < 1e-4 and (V.prem_pct - V.prem_b1).abs().max() < 0.005)

# ---- T8 earnings_in_window 的 t 时可知性：财报日距 t 的天数分布（跨财报行）
ed = pd.read_csv(DATA / 'earnings_dates.csv', parse_dates=['date'])
say(f"T8 earnings_dates.csv 行数 {len(ed)}，confirmed 分布 {ed.confirmed.value_counts().to_dict()}（历史行为事后真实日期；分层用于描述，不进入交易规则的前视只在财报日边界）")

# ---- T9 财报窗口边界：t 日盘后（AMC）财报的反应在 t+1，落在执行窗口内，但面板 earnings_in_window 记为 0
amc = ed[ed.timing == 'AMC'][['ticker', 'date']].drop_duplicates().assign(amc_t=True)
V2 = V.merge(amc, on=['ticker', 'date'], how='left')
V2['amc_t'] = V2.amc_t.fillna(False).astype(bool)
say(f"T9 AMC 在 t 日且面板 ein=0 的起点 {int((V2.amc_t & ~V2.ein).sum())}（{V2.amc_t.mean():.1%}）；这些行 CC−LMT@e 均值 {V2[V2.amc_t].d_e.mean():+.2%}")
for tk, dte, x in (('MU', 60, 0.08), ('MU', 60, 0.10), ('NVDA', 60, 0.10)):
    g = V2[(V2.ticker == tk) & (V2.target_dte == dte) & (V2.x == x)]
    say(f"T9 {tk} {dte}d {int(x * 100)}% 不跨财报 CC−LMT@e：面板口径 {g[~g.ein].d_e.mean():+.2%} → 修正后 {g[~(g.ein | g.amc_t)].d_e.mean():+.2%}")
g = V2[V2.ticker.isin(MAIN) & (V2.target_dte == 60) & (V2.x == 0.10)]
say(f"T9 EW5 60d 10% 不跨财报起点：面板 {int((~g.ein).sum())} → 修正 {int((~(g.ein | g.amc_t)).sum())} / {len(g)}")
chk = pd.read_csv(OUT / 'T_trim_detail.csv', usecols=['amc_on_t'])
say(f"T9 T_trim_detail.csv amc_on_t 行数 {int(chk.amc_on_t.sum())}")
vchk('T9 t 日盘后财报起点数 = T_trim_detail.csv amc_on_t', int((V2.amc_t & ~V2.ein).sum()) == int(chk.amc_on_t.sum()),
     f"{int((V2.amc_t & ~V2.ein).sum())} vs {int(chk.amc_on_t.sum())}")
_rm = pd.read_csv(OUT / 'T_trim_rule_matrix.csv')
for tk, dte, x in (('MU', 60, 0.08), ('MU', 60, 0.10), ('NVDA', 60, 0.08), ('NVDA', 60, 0.10)):
    g = V2[(V2.ticker == tk) & (V2.target_dte == dte) & (V2.x == x)]
    a_ = g[~(g.ein | g.amc_t)].d_e.mean()
    b_ = _rm[(_rm.ticker == tk) & (_rm.target_dte == dte) & (_rm.x.round(4) == x) & (_rm.stratum == 'ein=0') & (_rm.comp == 'CC-LMT')]['mean'].iloc[0]
    vchk(f'T9 {tk} {dte}d {int(x * 100)}% 不跨财报（含 t 日盘后）CC−LMT@e = T_trim_rule_matrix.csv ein=0', abs(a_ - b_) < 5e-5, f"{a_:+.4%} vs {b_:+.4%}")

# =====================================================================================
# K
# =====================================================================================
say('=' * 30, 'K：容量与状态', '=' * 30)
T0 = pd.Timestamp('2026-09-28')
w13 = pd.read_csv(DATA / 'portfolio_weights.csv').set_index('ticker')


def chain(t):
    d = pd.read_parquet(DATA / 'options' / 'chains' / f'{t}_2026-09-27.parquet')
    d['expiry'] = pd.to_datetime(d.expiry)
    return d


# K1 TSM 单一行权价
tsm = chain('TSM')
need = math.floor(w13.at['TSM', 'shares_13f'] * 0.25 / 100)
for ex_, K in (('2026-10-30', 495), ('2026-11-20', 500)):
    r = tsm[(tsm.option_type == 'C') & (tsm.expiry == ex_) & (tsm.strike == K)].iloc[0]
    cap = math.floor(min(0.2 * r.volume, 0.1 * r.open_interest))
    say(f"K1 TSM {ex_} K{K}: OI {int(r.open_interest)} vol {int(r.volume)} bid/ask {r.bid}/{r.ask} spread/mid {(r.ask - r.bid) / ((r.ask + r.bid) / 2):.1%}；"
        f"need25 {need}；cap {cap}；天数 {math.ceil(need / cap)}")
    kb = pd.read_csv(OUT / 'K_capacity_by_strike.csv')
    kb = kb[(kb.ticker == 'TSM') & (kb.expiry == ex_) & (kb.strike == K)].iloc[0]
    vchk(f'K1 TSM {ex_} K{K} 单日上限、天数、价差 = K_capacity_by_strike.csv',
         cap == int(kb.daily_cap) and math.ceil(need / cap) == int(kb.days25) and need == int(kb.need25)
         and abs((r.ask - r.bid) / ((r.ask + r.bid) / 2) - kb.spread_over_mid) < 1e-6,
         f"cap {cap}/{int(kb.daily_cap)}，天数 {math.ceil(need / cap)}/{int(kb.days25)}")
# TSM 10-30 与 11-20 之间的交易日（合约剩余）
say(f"K1 2026-09-28→2026-11-20 日历日 {(pd.Timestamp('2026-11-20') - T0).days}，工作日 {np.busday_count('2026-09-28', '2026-11-21')}")

# K2 TSM 区间 x=10%
spot = float(tsm.underlying_price.iloc[0])
c = tsm[tsm.option_type == 'C'].copy()
c['dte'] = (c.expiry - T0).dt.days
c['mny'] = c.strike / spot - 1
bb = c[(c.dte >= 30) & (c.dte <= 60) & (c.mny >= 0.05) & (c.mny <= 0.15)]
cap = math.floor(min(0.2 * bb.volume.fillna(0).sum(), 0.1 * bb.open_interest.fillna(0).sum()))
say(f"K2 TSM 区间 x=10%: 序列 {len(bb)}，OI {int(bb.open_interest.sum())}，量 {int(bb.volume.sum())}，cap {cap}，天数 {math.ceil(need / cap)}，占 OI {need / bb.open_interest.sum():.1%}")
ksum = pd.read_csv(OUT / 'K_capacity_summary.csv').set_index('ticker')
vchk('K2 TSM 区间 x=10% 上限、天数、占 OI = K_capacity_summary.csv',
     cap == int(ksum.at['TSM', 'bucket_cap_x10']) and math.ceil(need / cap) == int(ksum.at['TSM', 'bucket_days_x10'])
     and abs(need / bb.open_interest.sum() - ksum.at['TSM', 'bucket_need25_over_oi_x10']) < 1e-6,
     f"cap {cap}/{int(ksum.at['TSM', 'bucket_cap_x10'])}，天数 {math.ceil(need / cap)}/{int(ksum.at['TSM', 'bucket_days_x10'])}")

# K3 HBM
h = pd.read_parquet(OUT / 'K_yf_cache' / 'HBM_chain_yf.parquet')
h['expiry'] = pd.to_datetime(h.expiry)
hs = float(pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True).loc['2026-09-25', 'HBM'])
hc = h[(h.option_type == 'C')]
say(f"K3 HBM spot {hs:.2f}；10-16/11-20 call 行权价 {sorted(hc[hc.expiry.isin(['2026-10-16', '2026-11-20'])].strike.unique())}；K30 价外 {30 / hs - 1:.1%}")
for ex_ in ('2026-10-16', '2026-11-20'):
    r = hc[(hc.expiry == ex_) & (hc.strike == 30)].iloc[0]
    say(f"K3 HBM {ex_} K30 OI {int(r.open_interest)} vol {int(r.volume)} spread/mid {(r.ask - r.bid) / ((r.ask + r.bid) / 2):.0%}")
nh = math.floor(w13.at['HBM', 'shares_13f'] * 0.25 / 100)
say(f"K3 HBM need25 {nh}，天数 {math.ceil(nh / math.floor(min(0.2 * 70, 0.1 * 1975)))}，占 OI {nh / 1975:.1%}")
_r = hc[(hc.expiry == '2026-11-20') & (hc.strike == 30)].iloc[0]
_cap = math.floor(min(0.2 * _r.volume, 0.1 * _r.open_interest))
vchk('K3 HBM 11-20 K30 单日上限与天数 = K_capacity_summary.csv（60 天单一行权价）',
     nh == int(ksum.at['HBM', 'need25']) and _cap == int(ksum.at['HBM', 'single_cap_60d_x10'])
     and math.ceil(nh / _cap) == int(ksum.at['HBM', 'single_days_60d_x10']), f"cap {_cap}，天数 {math.ceil(nh / _cap)}")

# K4 股票成交量
act = []
for t in w13.index:
    o = ohlc[ohlc.ticker == t].set_index('date').sort_index()
    med = o.loc[:'2026-09-24', 'volume'].tail(63).median()
    act.append((t, math.floor(w13.at[t, 'shares_13f'] * 0.25) / med, o.at[pd.Timestamp('2026-09-25'), 'volume'] / med))
A = pd.DataFrame(act, columns=['t', 'need_over_med', 'v0925_over_med']).set_index('t')
say(f"K4 25% 股数 / 63 日中位量：min {A.need_over_med.min():.2%}（{A.need_over_med.idxmin()}） max {A.need_over_med.max():.2%}（{A.need_over_med.idxmax()}）；"
    f"09-25 量/中位 {A.v0925_over_med.min():.2f}–{A.v0925_over_med.max():.2f}")

# K5 状态表：IV30/RV63 与百分位
ivs = pd.read_csv(DATA / 'options' / 'iv_summary_2026-09-27.csv').set_index('ticker')
cl = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
for t in ('NVDA', 'TSM', 'INTC', 'NBIS'):
    lr = np.log(cl[t].loc[:'2026-09-25'].dropna()).diff().dropna().tail(63)
    rv = lr.std(ddof=1) * np.sqrt(252)
    say(f"K5 {t}: IV30 {ivs.at[t, 'atm_iv_30d']:.3f} RV63 {rv:.3f} IV/RV {ivs.at[t, 'atm_iv_30d'] / rv:.2f}")
ratios_all = []
for t in list(w13.index) + ['SOXX', 'SMH', 'QQQ']:
    lr = np.log(cl[t].loc[:'2026-09-25'].dropna()).diff().dropna().tail(63)
    rv = lr.std(ddof=1) * np.sqrt(252)
    iv = ivs.at[t, 'atm_iv_30d'] if t in ivs.index else np.nan
    ratios_all.append((t, iv / rv))
say('K5 IV30/RV63（HBM 无 CBOE）:', ', '.join(f'{t} {v:.2f}' for t, v in ratios_all))
kst = pd.read_csv(OUT / 'K_state_snapshot.csv').set_index('ticker')
_bad = [(t, round(v, 4), round(float(kst.at[t, 'iv_over_rv63']), 4)) for t, v in ratios_all
        if t in kst.index and np.isfinite(v) and abs(v - kst.at[t, 'iv_over_rv63']) > 0.005]
vchk('K5 IV30/RV63 与 K_state_snapshot.csv 一致到 0.005（快照 iv_summary_2026-09-27 对 CBOE 名字）', not _bad, _bad or 'all match')
mst = pd.read_csv(DATA / 'options' / 'iv_history' / 'iv30_daily_master.csv', parse_dates=['date'])
real = mst[mst.source_category.isin(['direct_db', 'chain_computed'])]
say('K5 真实 IV 最后日期:', real.groupby('ticker').date.max().dt.date.to_dict())
sig = pd.read_csv(ROOT / 'research' / 'phaseB' / 'signals_daily.csv', parse_dates=['date'])
for t in ('NVDA', 'LITE', 'MU', 'GOOGL', 'INTC'):
    s = sig[(sig.ticker == t) & (sig.date <= '2026-09-25')].sort_values('date').iloc[-1]
    rr = real[(real.ticker == t) & (real.date <= '2026-09-25')].sort_values('date').tail(252)
    own = (rr.iv30 <= rr.iv30.iloc[-1]).mean() * 100
    src = mst[(mst.ticker == t) & (mst.date == s.date)].source_category.tolist()
    say(f"K5 {t}: signals {s.date.date()} iv30_pct_252obs {s.iv30_pct_252obs:.1f}（source_used {s.source_used}；master 该日 {src}）；主表近 252 真实观测独立百分位 {own:.0f}")
    kp = float(str(kst.at[t, 'iv30_pct']).split('（')[0])
    vchk(f'K5 {t} IV 自身百分位：signals 与独立重算都与 K_state_snapshot.csv 相差 ≤ 1', abs(s.iv30_pct_252obs - kp) <= 1 and abs(own - kp) <= 1,
         f"signals {s.iv30_pct_252obs:.1f}，独立 {own:.0f}，快照表 {kp:g}")

# K6 财报
ed2 = ed[ed.date >= T0].sort_values('date').groupby('ticker').first()
for t in ('MU', 'TSM', 'INTC', 'GOOGL', 'NVDA'):
    say(f"K6 {t} 下次财报 {ed2.at[t, 'date'].date()} confirmed={ed2.at[t, 'confirmed']}；≤10-30 {ed2.at[t, 'date'] <= pd.Timestamp('2026-10-30')}；≤11-20 {ed2.at[t, 'date'] <= pd.Timestamp('2026-11-20')}")
    vchk(f'K6 {t} 下次财报日 earnings_dates.csv = K_state_snapshot.csv', str(ed2.at[t, 'date'].date()) == str(kst.at[t, 'next_earnings']),
         f"{ed2.at[t, 'date'].date()} vs {kst.at[t, 'next_earnings']}")
say(f"K6 HBM 在 earnings_dates.csv: {'HBM' in ed.ticker.values}")

# K7 股息
dv = json.load(open(OUT / 'K_yf_cache' / 'dividends_calendar_yf.json'))
tsd = pd.Series(dv['TSM']['divs']); tsd.index = pd.to_datetime(tsd.index)
ttm = tsd[(tsd.index > pd.Timestamp('2025-09-25')) & (tsd.index <= T0)].sum()
say(f"K7 TSM TTM {ttm:.3f}，/现价 {ttm / cl.at[pd.Timestamp('2026-09-25'), 'TSM']:.2%}，calendar Ex-Div {dv['TSM']['cal'].get('Ex-Dividend Date')}")
vchk('K7 TSM 近 12 个月股息与下次除息日 = K_state_snapshot.csv', abs(ttm - kst.at['TSM', 'div_ttm']) < 1e-3
     and str(dv['TSM']['cal'].get('Ex-Dividend Date')) == str(kst.at['TSM', 'next_exdiv']),
     f"{ttm:.3f} vs {kst.at['TSM', 'div_ttm']}；{dv['TSM']['cal'].get('Ex-Dividend Date')} vs {kst.at['TSM', 'next_exdiv']}")
say(f"K7 INTC 最后除息 {max(dv['INTC']['divs'])}；MU 最后两次 {sorted(dv['MU']['divs'].items())[-2:]}；"
    f"MU 单次 0.15/现价 {0.15 / cl.at[pd.Timestamp('2026-09-25'), 'MU']:.3%}")
mud = pd.Series(dv['MU']['divs']); mud.index = pd.to_datetime(mud.index)
say(f"K7 MU TTM 股息率 {mud[(mud.index > pd.Timestamp('2025-09-25'))].sum() / cl.at[pd.Timestamp('2026-09-25'), 'MU']:.3%}")

# K8 "1–3 个交易日" 是否对所有 x 成立
Bk = pd.read_csv(OUT / 'K_capacity_bucket.csv')
eight = Bk[~Bk.ticker.isin(['TSM', 'HBM'])]
say('K8 区间建 25% 天数（除 TSM/HBM）按 x:', eight.pivot(index='ticker', columns='x', values='days25').to_dict())
say(f"K8 x=10% 占区间 OI 范围 {eight[eight.x == 0.10].need25_over_oi.min():.2%}–{eight[eight.x == 0.10].need25_over_oi.max():.2%}；"
    f"全部 x {eight.need25_over_oi.min():.2%}–{eight.need25_over_oi.max():.2%}；binding {Bk.binding.value_counts().to_dict()}")

(OUT / 'V_verify_log.txt').write_text('\n'.join(LOG), encoding='utf-8')

# 状态（OPT-05）：任一断言失败即非零退出
import sys  # noqa: E402
sys.path.insert(0, str(ROOT / 'src'))
import verify_status as VS  # noqa: E402
sys.exit(VS.finish(OUT, 'verify_strategy_evidence', len(CHECKS), [f"{c['check']}: {c['detail']}" for c in CHECKS if not c['passed']],
                   '范围：执行研究 T（逐起点独立重算、关键均值、CI 方向、报告硬断言、多相位）与容量研究 K（容量、状态表、财报、股息）'
                   '对各自输出 CSV 的独立复核；单日快照结论无法用历史验证。',
                   outputs=[OUT / 'V_verify_log.txt'], extra={'checks': CHECKS}))
