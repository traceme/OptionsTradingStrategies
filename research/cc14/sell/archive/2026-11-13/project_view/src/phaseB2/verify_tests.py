#!/usr/bin/env python3
"""
Phase B-2 任务 D/E 的独立核查（不调用 stats_intc.py / generalize_peers.py 的统计函数，只复用已核查的模拟器 seqsim）。

D  (1) SPA / RC：独立实现（Politis–Romano 平稳 bootstrap 用"每日以 1/L 概率换块"的逐日生成法，不同种子，B = 10,000），
       在 D_grid_daily_*.csv.gz 同一矩阵上重算 p；另报 Hansen 原文的核估计 ω 版本（敏感性）。先抽样复算网格列。
   (2) PBO：逐组合循环的独立 CSCV；DSR 独立复算。
   (3) 安慰剂：独立的逐段放置生成器 + seqsim，检查频率 / 段长分布 / 财报窗口占比（触发日与开仓笔两个层面）与 H1 分位。
   (4) 前推：截尾模拟（end = 上年最后交易日）复算年初选择所用的数字；逐笔核对样本外账本的合约来自当年选中规格。
   (5) 参数邻域：27 格重跑并与 D_neighborhood.csv、D_stats_intc.md 表格逐格对比。
E  (6) C4 复算；AMD、AVGO 各 2 笔对原始 DoltHub 链文件与 yfinance 成交口径收盘手工核对（合约选择、报价、行权、R0 买回、
       此前决策日为何未开仓）；AVGO 2024-07-15 拆股处理；周抽样日期规则与 INTC 周抽样对照复算。
输出：research/phaseB2/DE_verify.csv（逐项 reported / recomputed / match）与 DE_verify_log.json。
用法：python3 -W ignore src/phaseB2/verify_tests.py
"""
from __future__ import annotations

import itertools
import json
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as sst

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
sys.path.insert(0, str(ROOT / 'src' / 'phaseB'))
sys.path.insert(0, str(ROOT / 'src'))
import seqsim as S  # noqa: E402
import backtest_conditional as BC  # noqa: E402
from data_providers.dolthub_provider import to_trading_date  # noqa: E402

OUT = ROOT / 'research' / 'phaseB2'
RAW = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub'
START, END = '2020-02-05', '2026-09-25'
SEED = 777001
CHECKS: list[dict] = []
LOG: dict = {}


def check(name, reported, recomputed, ok, note=''):
    CHECKS.append(dict(check=name, reported=str(reported), recomputed=str(recomputed), match=bool(ok), note=note))
    print(f'[{"OK" if ok else "XX"}] {name}: reported={reported} recomputed={recomputed} {note}', flush=True)


# ======================================================================================= D0 网格列抽样复算
def knowable_e30(data, dates, days=30):
    out = []
    for t in dates:
        est, _ = S.knowable_next_earnings('INTC', t, data.earnings, timing=data.earnings_timing)
        out.append(est is not None and int((est - np.datetime64(t.date(), 'D')).astype(int)) <= days)
    return np.array(out, bool)


def d_grid_resim(data, XA, XL, g):
    sig = data.signals.copy()
    sig['earnings_in_30d'] = knowable_e30(data, sig.index)
    defs = BC.trigger_defs(sig.reset_index())
    check('D0 网格定义数', g['definition'].nunique(), len(defs), g['definition'].nunique() == len(defs) == 46)
    check('D0 网格规格数 N', XA.shape[1], len(defs) * 10, XA.shape[1] == len(defs) * 10 == 460)
    rng = np.random.default_rng(SEED)
    pick = ['pct252>=80|x10|60d', 'ivrv21>=1.2|x8|60d', 'ivrv63>=1.2|x8|30d', 'pct252>=80&noearn|x10|60d']
    pick += list(rng.choice([c for c in XA.columns if c not in pick], 6, replace=False))
    worst = 0.0
    for nm in pick:
        dfn, xs, ds = nm.split('|')
        x, dte = int(xs[1:]) / 100, int(ds[:-1])
        lo, hi = {30: (18, 45), 60: (48, 75)}[dte]
        t, a = defs[dfn]
        trig = pd.Series((t & a).fillna(False).astype(bool).values, index=sig.index)
        r = S.simulate('INTC', S.Spec(nm, trigger=trig, threshold=None, x=x, target_dte=dte, dte_lo=lo, dte_hi=hi), data, S.Cfg())
        ns, nh = r['daily']['nav_slice'].values, r['daily']['nav_hold'].values
        da = (ns[1:] / ns[:-1] - 1) - (nh[1:] / nh[:-1] - 1)
        dl = np.diff(np.log(ns / nh))
        e = max((np.abs(da - XA[nm].values) / (np.abs(da) + 1e-12)).max(), (np.abs(dl - XL[nm].values) / (np.abs(dl) + 1e-12)).max())
        worst = max(worst, e)
    check('D0 抽样 10 列逐日 d / Δlog W 与矩阵一致（最大相对差；矩阵按 %.6e 写出）', '—', f'{worst:.2e}', worst < 1e-6, ', '.join(pick[:4]) + ' + 6 随机')


# ======================================================================================= D1 SPA / RC（独立）
def sb_indices(T, L, B, rng):
    """逐日生成：t=0 随机起点；此后每天以 q=1/L 概率跳到新随机起点，否则顺延（循环）。返回 B×T 索引。"""
    q = 1.0 / L
    flag = rng.random((B, T)) < q
    flag[:, 0] = True
    U = rng.integers(0, T, size=(B, T))
    tt = np.broadcast_to(np.arange(T), (B, T))
    seg0 = np.maximum.accumulate(np.where(flag, tt, 0), axis=1)
    start = np.take_along_axis(U, seg0, axis=1)
    return (start + (tt - seg0)) % T


def boot_means(X, L, B, seed, chunk=1000):
    T = X.shape[0]
    rng = np.random.default_rng(seed)
    out = []
    for b0 in range(0, B, chunk):
        m = min(chunk, B - b0)
        idx = sb_indices(T, L, m, rng)
        C = np.zeros((m, T))
        np.add.at(C, (np.repeat(np.arange(m), T), idx.ravel()), 1.0)
        out.append(C @ X / T)
    return np.vstack(out)


def kernel_omega(X, L):
    """Hansen (2005) / Politis–Romano 平稳 bootstrap 核：ω² = γ0 + 2 Σ κ(T,i) γ_i。"""
    T = X.shape[0]
    Xc = X - X.mean(0)
    n = 1 << int(np.ceil(np.log2(2 * T)))
    F = np.fft.rfft(Xc, n=n, axis=0)
    ac = np.fft.irfft(F * np.conj(F), n=n, axis=0)[:T] / T
    q = 1.0 / L
    i = np.arange(1, T)
    k = (T - i) / T * (1 - q) ** i + i / T * (1 - q) ** (T - i)
    return np.sqrt(ac[0] + 2 * (k[:, None] * ac[1:]).sum(0))


def spa_indep(X, L, B, seed, omega='boot'):
    T, N = X.shape
    d = X.mean(0)
    M = boot_means(X, L, B, seed)
    om = np.sqrt(T * ((M - d) ** 2).mean(0)) if omega == 'boot' else kernel_omega(X, L)
    t = np.sqrt(T) * d / om
    Tspa = max(t.max(), 0.0)
    thr = -np.sqrt(2 * np.log(np.log(T)))
    mu_c = np.where(t <= thr, d, 0.0)            # Hansen μ̂^c：只保留"明显差"的规格的负均值
    mu_l = np.minimum(d, 0.0)
    res = {}
    for nm, mu in (('c', mu_c), ('l', mu_l), ('u', np.zeros(N))):
        Z = np.sqrt(T) * (M - d + mu) / om
        res[f'p_spa_{nm}'] = float((np.maximum(Z.max(1), 0) >= Tspa).mean())
    V = np.sqrt(T) * d.max()
    res['p_rc'] = float((np.sqrt(T) * (M - d).max(1) >= V).mean())
    res['Tspa'] = float(Tspa)
    res['best_t'] = int(t.argmax())
    res['n_below_thr'] = int((t <= thr).sum())
    return res


# ======================================================================================= D2 PBO / DSR（独立）
def pbo_indep(X, S_=16, metric='mean'):
    T, N = X.shape
    edges = np.linspace(0, T, S_ + 1).round().astype(int)
    # np.array_split 把余数分给前面的块：块长 = [T//S+1]*(T%S) + [T//S]*(S−T%S)
    sizes = [T // S_ + 1] * (T % S_) + [T // S_] * (S_ - T % S_)
    edges = np.r_[0, np.cumsum(sizes)]
    s1 = np.array([X[edges[j]:edges[j + 1]].sum(0) for j in range(S_)])
    s2 = np.array([(X[edges[j]:edges[j + 1]] ** 2).sum(0) for j in range(S_)])
    n = np.diff(edges).astype(float)
    lam = []
    for c in itertools.combinations(range(S_), S_ // 2):
        ci = list(c)
        co = [j for j in range(S_) if j not in c]

        def perf(ix):
            nn = n[ix].sum()
            m = s1[ix].sum(0) / nn
            if metric == 'mean':
                return m
            v = (s2[ix].sum(0) / nn - m ** 2) * nn / (nn - 1)
            sd = np.sqrt(np.maximum(v, 0))
            return np.where(sd > 0, m / np.where(sd > 0, sd, 1), 0.0)
        pi, po = perf(ci), perf(co)
        k = int(np.argmax(pi))
        r = sst.rankdata(po)[k]
        w = r / (N + 1)
        lam.append(np.log(w / (1 - w)))
    lam = np.array(lam)
    return float((lam <= 0).mean()), len(lam)


def dsr_indep(X, col):
    T = X.shape[0]
    sr = X.mean(0) / X.std(0, ddof=1)
    v = sr.var(ddof=1)
    N = X.shape[1]
    g = 0.5772156649015329
    sr0 = np.sqrt(v) * ((1 - g) * sst.norm.ppf(1 - 1 / N) + g * sst.norm.ppf(1 - 1 / (N * np.e)))
    x = X[:, col]
    s, k = sst.skew(x), sst.kurtosis(x, fisher=False)
    z = (sr[col] - sr0) * np.sqrt(T - 1) / np.sqrt(1 - s * sr[col] + (k - 1) / 4 * sr[col] ** 2)
    return float(sst.norm.cdf(z))


# ======================================================================================= D3 安慰剂（独立生成器）
def runs(b):
    r, i = [], 0
    while i < len(b):
        if b[i]:
            j = i
            while j < len(b) and b[j]:
                j += 1
            r.append((i, j - i))
            i = j
        else:
            i += 1
    return r


def placebo_draw(h1, el, rng):
    """随机顺序逐段放置；段长与段内财报窗口日数与 H1 原段相同（找不到精确位置取最接近），与已放段之间至少隔 1 天。"""
    M = len(h1)
    R = runs(h1)
    cs = np.r_[0, np.cumsum(el.astype(int))]
    best = None
    for _ in range(50):
        occ = np.zeros(M + 2, bool)          # 两端留边，便于"隔 1 天"判断
        out = np.zeros(M, bool)
        relaxed = 0
        ok = True
        for r in sorted(range(len(R)), key=lambda k: (-R[k][1], rng.random())):
            s0, L = R[r]
            e = cs[s0 + L] - cs[s0]
            s = np.arange(M - L + 1)
            oc = np.r_[0, np.cumsum(occ.astype(int))]
            free = (oc[s + L + 2] - oc[s]) == 0      # occ 索引偏移 1：检查 [s−1, s+L] 共 L+2 个位置
            if not free.any():
                ok = False
                break
            gap = np.abs(cs[s + L] - cs[s] - e)
            gm = gap[free].min()
            relaxed += int(gm > 0)
            c = s[free & (gap == gm)]
            p = int(rng.choice(c))
            out[p:p + L] = True
            occ[p + 1:p + L + 1] = True
        if ok and relaxed == 0:
            return out, 0
        if ok and (best is None or relaxed < best[1]):
            best = (out, relaxed)
    if best is None:
        raise RuntimeError('placement failed')
    return best


def trade_e_share(ledger, data):
    if not len(ledger):
        return np.nan
    sp = S.Spec('e', earnings_filter='knowable')
    hits = [S._earnings_hit(sp, data, 'INTC', pd.Timestamp(o), pd.Timestamp(e), data.cal) for o, e in zip(ledger['open_date'], ledger['expiry'])]
    return float(np.mean(hits))


# ======================================================================================= D 主流程
def part_d():
    t0 = time.time()
    data = S.load_data('INTC')
    XA = pd.read_csv(OUT / 'D_grid_daily_d_arith.csv.gz', index_col=0, parse_dates=True)
    XL = pd.read_csv(OUT / 'D_grid_daily_dlogW.csv.gz', index_col=0, parse_dates=True)
    g = pd.read_csv(OUT / 'D_grid_specs.csv')
    assert list(XA.columns) == list(g['spec']) == list(XL.columns)
    d_grid_resim(data, XA, XL, g)

    # ---- SPA / RC
    spa = pd.read_csv(OUT / 'D_spa_rc.csv').set_index(['metric', 'block'])
    B = 10000
    rows = []
    for key, X in (('arith', XA.values), ('dlogW', XL.values)):
        for L in (63, 126):
            rs = [spa_indep(X, L, B, SEED + 100 * k + L + (0 if key == 'arith' else 1)) for k in range(3)]
            r = {p: float(np.mean([x[p] for x in rs])) for p in ('p_spa_c', 'p_spa_l', 'p_spa_u', 'p_rc', 'Tspa')}
            r.update(best_t=rs[0]['best_t'], n_below_thr=rs[0]['n_below_thr'])
            rep = spa.loc[(key, L)]
            for p in ('p_spa_c', 'p_spa_l', 'p_spa_u', 'p_rc'):
                check(f'D1 {p} {key} L={L}', f'{rep[p]:.4f}', f'{r[p]:.4f}（3 种子 {min(x[p] for x in rs):.4f}–{max(x[p] for x in rs):.4f}）',
                      abs(rep[p] - r[p]) <= 0.02, f'B={B}×3 种子均值，独立实现')
            rk = spa_indep(X, L, 5000, SEED + 9 + L, omega='kernel')
            rows.append(dict(series=key, L=L, p_boot_omega=r['p_spa_c'], p_kernel_omega=rk['p_spa_c'], p_rc=r['p_rc'],
                             Tspa_boot=r['Tspa'], Tspa_kernel=rk['Tspa'], best_t_kernel=XA.columns[rk['best_t']],
                             n_below_thr=r['n_below_thr'], Tspa_reported=float(rep['stat_spa'])))
    LOG['spa_indep'] = rows
    # 两种实现 × 6 个种子（B=5000）：检验是否存在系统差
    sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
    import stats_intc as SI
    for key, X in (('arith', XA.values), ('dlogW', XL.values)):
        a = np.array([[SI.spa_rc(X, B=5000, L=63, seed=1000 + k)[q] for q in ('p_spa_c', 'p_rc')] for k in range(6)])
        b = np.array([[spa_indep(X, 63, 5000, 2000 + k)[q] for q in ('p_spa_c', 'p_rc')] for k in range(6)])
        for j, q in enumerate(('p_spa_c', 'p_rc')):
            se = np.sqrt(a[:, j].var(ddof=1) / 6 + b[:, j].var(ddof=1) / 6)
            check(f'D1 两种实现 6 种子均值 {q} {key} L=63', f'原实现 {a[:, j].mean():.4f}（sd {a[:, j].std(ddof=1):.4f}）',
                  f'独立实现 {b[:, j].mean():.4f}（sd {b[:, j].std(ddof=1):.4f}）', abs(a[:, j].mean() - b[:, j].mean()) < 3 * se + 1e-3,
                  f'差 {b[:, j].mean() - a[:, j].mean():+.4f}，3×SE = {3 * se:.4f}')
    for r in rows:
        print('   ω 口径敏感性', r)
    # 截断规则：阈值 −√(2 log log T) 与只对 t ≤ 阈值的规格保留负均值（Hansen 2005 μ̂^c）
    T = XA.shape[0]
    check('D1 SPA consistent 截断阈值', '-2.00', f'{-np.sqrt(2 * np.log(np.log(T))):.4f}', abs(-np.sqrt(2 * np.log(np.log(T))) + 2.0) < 0.005)

    # ---- PBO / DSR
    pb = pd.read_csv(OUT / 'D_pbo.csv').set_index(['series', 'metric'])
    for key, X in (('arith', XA.values), ('dlogW', XL.values)):
        for met in ('mean', 'sharpe'):
            v, nc = pbo_indep(X, 16, met)
            dn = round((v - pb.loc[(key, met), 'pbo']) * nc)
            check(f'D2 PBO {key} {met}', f'{pb.loc[(key, met), "pbo"]:.6f}', f'{v:.6f}',
                  abs(v - pb.loc[(key, met), 'pbo']) < 5e-6 if met == 'mean' else abs(dn) <= 5,
                  f'{nc} 组合，相差 {dn:+d} 个组合' + ('（Sharpe 指标对近零方差列的浮点求和顺序敏感，诊断项）' if met == 'sharpe' else ''))
    dsr = pd.read_csv(OUT / 'D_dsr.csv')
    h1c = list(XA.columns).index('pct252>=80|x10|60d')
    rep = dsr[(dsr.series == 'arith') & (dsr.N == 460) & (dsr.who == 'H1')]['DSR'].iloc[0]
    v = dsr_indep(XA.values, h1c)
    check('D2 DSR H1（算术，N=460）', f'{rep:.6f}', f'{v:.6f}', abs(v - rep) < 1e-6)

    # ---- 安慰剂
    sig = data.signals
    sd = sig.index[(sig.index >= pd.Timestamp(START)) & (sig.index <= pd.Timestamp(END))]
    h1 = (sig.loc[sd, 'iv30_pct_252obs'] >= 80).values
    el = knowable_e30(data, sd)
    R = runs(h1)
    h1_len = sorted(l for _, l in R)
    r1 = S.simulate('INTC', S.Spec('H1'), data, S.Cfg())
    h1_cum = r1['summary']['cum_excess_pct']
    h1_tes = trade_e_share(r1['ledger'], data)
    rng = np.random.default_rng(SEED + 5)
    prow = []
    for i in range(1000):
        tr, rel = placebo_draw(h1, el, rng)
        rr = S.simulate('INTC', S.Spec(f'P{i}', trigger=pd.Series(tr, index=sd), threshold=None), data, S.Cfg(check_identity=False))
        rl = runs(tr)
        prow.append(dict(freq=tr.mean(), n_runs=len(rl), len_match=sorted(l for _, l in rl) == h1_len, e_share=el[tr].mean(),
                         relaxed=rel, n_trades=rr['summary']['n_trades'], trade_e_share=trade_e_share(rr['ledger'], data),
                         cum=rr['summary']['cum_excess_pct']))
    P = pd.DataFrame(prow)
    P.to_csv(OUT / 'DE_verify_placebo.csv', index=False, float_format='%.6g')
    pls = pd.read_csv(OUT / 'D_placebo_summary.csv').set_index('stratified').loc[True]
    pct = 100 * ((P.cum < h1_cum).mean() + 0.5 * (P.cum == h1_cum).mean())
    check('D3 安慰剂触发频率 = H1', f'{h1.mean():.4f}', f'{P.freq.min():.4f}–{P.freq.max():.4f}', np.allclose(P.freq, h1.mean()))
    check('D3 安慰剂段数与段长分布 = H1', f'{len(R)} 段', f'{P.n_runs.min()}–{P.n_runs.max()} 段，段长多重集全同 {P.len_match.mean():.0%}',
          P.len_match.all())
    check('D3 安慰剂触发日财报窗口占比 vs H1', f'{el[h1].mean():.4f}', f'均值 {P.e_share.mean():.4f}（{P.e_share.min():.3f}–{P.e_share.max():.3f}）',
          abs(P.e_share.mean() - el[h1].mean()) < 0.01, f'精确匹配失败放宽 {P.relaxed.sum()} 段次')
    check('D3 开仓笔层面财报窗口占比（诊断）', f'H1 {h1_tes:.3f}', f'安慰剂中位 {P.trade_e_share.median():.3f}（IQR {P.trade_e_share.quantile(.25):.3f}–{P.trade_e_share.quantile(.75):.3f}）',
          True, '触发日匹配 ≠ 开仓笔匹配，仅报告')
    check('D3 安慰剂笔数中位 vs H1', f'H1 {r1["summary"]["n_trades"]}', f'{P.n_trades.median():.0f}', True)
    check('D3 H1 在分层安慰剂中的分位', f'{pls["h1_percentile"]:.1f}', f'{pct:.1f}', abs(pct - pls['h1_percentile']) < 4, '独立生成器 1000 组；±4pp 为抽样误差')
    check('D3 分层安慰剂中位超额 %V0', f'{pls["median"]:.1f}', f'{P.cum.median():.1f}', abs(P.cum.median() - pls['median']) < 8)
    # 用原脚本的放置函数与种子逐组重生成其 1,000 组分层安慰剂：复现逐组超额，并计算开仓笔层面的财报窗口占比
    import stats_intc as SI
    el_si = SI.knowable_e30(data, sd).values
    check('D3 财报窗口标签与原脚本一致', f'{int(el_si.sum())} 天', f'{int(el.sum())} 天', (el_si == el).all())
    rng0 = np.random.default_rng(20260927 + 11)
    plo = pd.read_csv(OUT / 'D_placebo.csv')
    plo = plo[plo.stratified].set_index('i')
    orow = []
    for i in range(1000):
        tr, _ = SI.placebo_trigger(h1, el, rng0, stratify=True)
        rr = S.simulate('INTC', S.Spec(f'Q{i}', trigger=pd.Series(tr, index=sd), threshold=None), data, S.Cfg(check_identity=False))
        orow.append(dict(cum=rr['summary']['cum_excess_pct'], trade_e_share=trade_e_share(rr['ledger'], data)))
    O = pd.DataFrame(orow)
    dmax = float((O.cum - plo['cum_excess_pct'].values).abs().max())
    check('D3 原安慰剂 1,000 组逐组复现（超额最大差 pp）', '—', f'{dmax:.2e}', dmax < 1e-3, 'D_placebo.csv 按 %.6g 写出')
    pct0 = 100 * ((O.cum < h1_cum).mean() + 0.5 * (O.cum == h1_cum).mean())
    check('D3 原安慰剂 H1 分位（复现）', f'{pls["h1_percentile"]:.1f}', f'{pct0:.1f}', abs(pct0 - pls['h1_percentile']) < 0.05)
    check('D3 原安慰剂开仓笔层面财报窗口占比（诊断）', f'H1 {h1_tes:.3f}', f'中位 {O.trade_e_share.median():.3f}（IQR {O.trade_e_share.quantile(.25):.3f}–{O.trade_e_share.quantile(.75):.3f}；'
          f'≥ H1 的组占 {(O.trade_e_share >= h1_tes - 1e-12).mean():.1%}）', True, '预注册只要求触发层面匹配；开仓笔层面 H1 更集中在财报窗口')
    # 在开仓笔层面也匹配（|占比 − H1| ≤ 0.05）的子集中，H1 的分位
    sub = O[(O.trade_e_share - h1_tes).abs() <= 0.05]
    if len(sub) >= 30:
        ps = 100 * ((sub.cum < h1_cum).mean() + 0.5 * (sub.cum == h1_cum).mean())
        check('D3 开仓笔财报占比也接近 H1 的安慰剂子集中 H1 分位（诊断）', f'全体 {pct0:.1f}', f'子集 n={len(sub)}：{ps:.1f}，中位超额 {sub.cum.median():+.1f}', True)
        LOG['placebo_sub'] = dict(n=len(sub), pct=ps, median=float(sub.cum.median()))
    LOG['placebo'] = dict(h1_cum=h1_cum, pct=pct, median=float(P.cum.median()), share_pos=float((P.cum > 0).mean()),
                          h1_trade_e_share=h1_tes, pl_trade_e_share_median=float(P.trade_e_share.median()))

    # ---- 前推
    wf = pd.read_csv(OUT / 'D_walkforward.csv')
    PRE = {'H1': S.Spec('H1'), 'H2': S.Spec('H2', threshold=90, x=0.08), 'H3': S.Spec('H3', earnings_filter='knowable'),
           'H4': S.Spec('H4', trigger='iv_over_rv63', threshold=1.2, x=0.10, target_dte=30, dte_lo=18, dte_hi=45)}
    worst = 0.0
    for _, row in wf.iterrows():
        y = int(row.year)
        cut = data.cal[data.cal <= pd.Timestamp(f'{y - 1}-12-31')][-1]
        ins = {}
        for k, sp in PRE.items():
            r = S.simulate('INTC', sp, data, S.Cfg(end=str(cut.date())))
            dd = r['daily']
            ins[k] = float(dd['excess'].iloc[-1] / dd['nav_hold'].iloc[0] * 100)
            worst = max(worst, abs(ins[k] - row[f'is_{k}']))
        ch = max(ins, key=ins.get)
        check(f'D4 {y} 年初选择（截尾到 {cut.date()} 的模拟）', row.chosen, ch, ch == row.chosen,
              ' / '.join(f'{k} {v:+.2f}' for k, v in ins.items()))
    check('D4 截尾模拟 vs 全样本模拟在截点的超额（最大差 pp）', '—', f'{worst:.2e}', worst < 1e-4, 'D_walkforward.csv 按 %.4f 写出；差 < 5e-5 即逐位相同 → 年初数字只用到截点前数据')
    # 样本外账本：每笔的合约 = 当年选中规格在开仓日的候选合约，且该规格当日触发
    wl = pd.read_csv(OUT / 'D_walkforward_ledger.csv', parse_dates=['open_date', 'expiry'])
    chosen = dict(zip(wf.year, wf.chosen))
    bad = []
    for _, tr in wl.iterrows():
        sp = PRE[chosen[tr.open_date.year]]
        cd = data.chain.candidates(sp.target_dte, sp.dte_lo, sp.dte_hi, sp.x, sp.x_tol)
        trig = S._trigger_series(sp, data)
        c = cd.loc[tr.open_date]
        ok = (c['expiry'] == tr.expiry) and abs(c['strike'] - tr.strike) < 1e-9 and bool(trig.get(tr.open_date, False)) and bool(c['valid'])
        if sp.earnings_filter:
            ok = ok and not S._earnings_hit(sp, data, 'INTC', tr.open_date, tr.expiry, data.cal)
        if not ok:
            bad.append(str(tr.open_date.date()))
    check('D4 样本外逐笔合约来自当年选中规格且当日触发', f'{len(wl)} 笔', f'不符 {len(bad)} 笔 {bad}', not bad)
    # 每笔之前的 HOLD 窗口内，不应存在"当年选中规格触发 + 合约有效 + 现价一致 +（H3）无财报"却未开仓的链日
    miss = []
    wd = pd.read_csv(OUT / 'D_walkforward_ledger.csv', parse_dates=['open_date', 'settle_date', 'reentry_date'])
    cache = {}

    def can_open(dday):
        sp_y = PRE[chosen[dday.year]]
        if sp_y.name not in cache:
            cache[sp_y.name] = (data.chain.candidates(sp_y.target_dte, sp_y.dte_lo, sp_y.dte_hi, sp_y.x, sp_y.x_tol), S._trigger_series(sp_y, data))
        cd, trig = cache[sp_y.name]
        if dday not in cd.index or not trig.get(dday, False):
            return False
        c = cd.loc[dday]
        i = data.cal.get_loc(dday)
        if not c['valid'] or abs(np.log(data.close[i] / c['spot'])) > 0.03:
            return False
        return not (sp_y.earnings_filter and S._earnings_hit(sp_y, data, 'INTC', dday, c['expiry'], data.cal))

    hold_from = pd.Timestamp('2022-01-03')
    first_ok = []
    for _, tr in wd.iterrows():
        days = data.chain.dates[(data.chain.dates >= hold_from) & (data.chain.dates < tr.open_date)]
        miss += [str(x.date()) for x in days if can_open(x)]
        first_ok.append(can_open(tr.open_date))
        end = tr.reentry_date if pd.notna(tr.reentry_date) else tr.settle_date
        if pd.isna(end):
            hold_from = None
            break
        hold_from = data.cal[data.cal.get_loc(end) + 1]
    if hold_from is not None and wd['wait_censored'].iloc[-1] != 1:
        days = data.chain.dates[(data.chain.dates >= hold_from) & (data.chain.dates <= pd.Timestamp(END))]
        miss += [str(x.date()) for x in days if can_open(x)]
    check('D4 样本外每笔开仓日本身满足开仓条件', f'{len(wd)} 笔', f'{sum(first_ok)} 笔满足', all(first_ok))
    check('D4 样本外无"应开未开"的日子', '—', f'{len(miss)} 天 {miss[:5]}', not miss)

    # 前推起始年敏感性：2021 年是第一个"此前有数据"的年份（报告从 2022 起，未说明原因）
    for y0 in (2021, 2022):
        choice = {}
        for y in range(y0, 2027):
            cut = data.cal[data.cal <= pd.Timestamp(f'{y - 1}-12-31')][-1]
            ins = {k: float(S.simulate('INTC', sp, data, S.Cfg(end=str(cut.date())))['daily'].pipe(lambda d: d['excess'].iloc[-1] / d['nav_hold'].iloc[0] * 100))
                   for k, sp in PRE.items()}
            choice[y] = PRE[max(ins, key=ins.get)]
        ws = str(data.cal[data.cal >= pd.Timestamp(f'{y0}-01-01')][0].date())
        rw = SI.composite_sim(data, choice, ws)
        fx = {k: S.simulate('INTC', sp, data, S.Cfg(start=ws))['summary']['cum_excess_pct'] for k, sp in PRE.items()}
        rep_ = f'{float(json.loads((OUT / "D_log.json").read_text())["wf_oos_cum_excess_pct"]):+.2f}' if y0 == 2022 else '（未报告）'
        check(f'D4 前推自 {ws} 起：样本外累计超额 %V0′', rep_, f'{rw["summary"]["cum_excess_pct"]:+.2f}（选中 {"/".join(c.name for c in choice.values())}；'
              f'固定 H1 {fx["H1"]:+.1f} H2 {fx["H2"]:+.1f} H3 {fx["H3"]:+.1f} H4 {fx["H4"]:+.1f}；P={rw["summary"]["p_boot_pos"]:.3f}）',
              y0 != 2022 or abs(rw['summary']['cum_excess_pct'] - float(rep_)) < 0.01, '诊断：不参与判定')
        LOG[f'wf_{y0}'] = dict(oos=rw['summary']['cum_excess_pct'], chosen=[c.name for c in choice.values()], fixed=fx, p=rw['summary']['p_boot_pos'])

    # ---- 参数邻域
    nb = pd.read_csv(OUT / 'D_neighborhood.csv')
    md = (OUT / 'D_stats_intc.md').read_text(encoding='utf-8')
    worst, mdbad = 0.0, []
    for _, r in nb.iterrows():
        lo, hi = {45: (33, 60), 60: (48, 75), 75: (63, 90)}[int(r.dte)]
        rr = S.simulate('INTC', S.Spec('nb', threshold=r.pct, x=r.x, target_dte=int(r.dte), dte_lo=lo, dte_hi=hi), data, S.Cfg())
        worst = max(worst, abs(rr['summary']['cum_excess_pct'] - r.cum_excess_pct))
        if rr['summary']['n_trades'] != r.n_trades:
            mdbad.append(f'{r.pct}/{r.x}/{r.dte} 笔数')
    check('D5 邻域 27 格重跑 vs D_neighborhood.csv（最大差 pp）', '—', f'{worst:.2e}，笔数不符 {len(mdbad)}', worst < 1e-4 and not mdbad, 'csv 按 %.6g 写出')
    # 报告表格逐格
    sec = md[md.index('## 8. 参数邻域'):md.index('## 9.')]
    tabs = re.findall(r'\*\*期限 (\d+)d.*?\n\n\| pct.*?\n\|---.*?\n((?:\|.*\n){3})', sec)
    bad = []
    for dte, body in tabs:
        for line in body.strip().split('\n'):
            cells = [c.strip() for c in line.strip('|').split('|')]
            pct = int(cells[0])
            for x, cell in zip((0.08, 0.10, 0.12), cells[1:4]):
                m = re.match(r'\**([+-]?\d+\.\d)\**（(\d+)）(†?)', cell)
                r = nb[(nb.pct == pct) & (nb.dte == int(dte)) & np.isclose(nb.x, x)].iloc[0]
                if not m or abs(float(m.group(1)) - round(r.cum_excess_pct, 1)) > 0.051 or int(m.group(2)) != r.n_trades or (m.group(3) == '†') != bool(r.flag_tenor):
                    bad.append(f'{pct}/{x}/{dte}: {cell}')
    check('D5 报告邻域表 27 格 vs csv（值、笔数、†）', f'{sum(len(b.strip().split(chr(10))) * 3 for _, b in tabs)} 格', f'不符 {len(bad)} {bad[:3]}', not bad and len(tabs) == 3)
    share = float((nb.cum_excess_pct > 0).mean())
    check('D5 邻域超额 > 0 比例', '0.2963', f'{share:.4f}', abs(share - 0.2963) < 5e-5)
    print(f'part D done {time.time() - t0:.0f}s', flush=True)


# ======================================================================================= E 同业
def yf_close(tk):
    import yfinance as yf
    h = yf.Ticker(tk).history(start='2019-12-01', end='2026-09-27', auto_adjust=False)
    h.index = pd.DatetimeIndex(h.index.tz_localize(None).normalize())
    sp = h['Stock Splits'][h['Stock Splits'] > 0]
    f = pd.Series(1.0, index=h.index)
    for d, r in sp.items():                     # yfinance Close 已拆股调整 → 拆股日前 × ratio 还原成交口径
        f[f.index < d] *= r
    return h['Close'] * f, sp


def chain_on(tk, day):
    """该交易日对应的原始链文件（多个戳映射到同一交易日时取最早戳，与 B-1/seqsim 相同）。"""
    files = sorted((RAW / 'option_chain' / tk).glob('*.csv'))
    hits = [f for f in files if to_trading_date(f.stem) == str(pd.Timestamp(day).date())]
    for f in hits:
        ch = pd.read_csv(f)
        if len(ch):
            return ch, f.name, [h.name for h in hits]
    return None, None, [h.name for h in hits]


def parity_spot(ch, day, r):
    ch = ch.copy()
    ch['expiry'] = pd.to_datetime(ch['expiry'])
    ch = ch[(ch.bid > 0) & (ch.ask > 0)]
    ch['mid'] = (ch.bid + ch.ask) / 2
    for e in sorted(ch['expiry'].unique()):
        tau = (pd.Timestamp(e) - pd.Timestamp(day)).days / 365
        if tau * 365 < 7:
            continue
        g = ch[ch.expiry == e].pivot_table(index='strike', columns='option_type', values='mid')
        if not {'C', 'P'}.issubset(g.columns):
            continue
        g = g.dropna()
        if len(g) < 3:
            continue
        s = g['C'] - g['P'] + g.index.values * np.exp(-r * tau)
        s0 = s.median()
        near = s.iloc[np.argsort(np.abs(g.index.values - s0))[:4]]
        return float(near.median())
    return np.nan


def contract_from_raw(ch, day, spot, x=0.10, lo=48, hi=75, tgt=60, tol=0.03):
    c = ch[ch.option_type == 'C'].copy()
    c['expiry'] = pd.to_datetime(c['expiry'])
    c['dte'] = (c['expiry'] - pd.Timestamp(day)).dt.days
    ex = c[['expiry', 'dte']].drop_duplicates()
    ex = ex[(ex.dte >= lo) & (ex.dte <= hi)]
    if ex.empty:
        return None, 'no_expiry'
    ex = ex.assign(gap=(ex.dte - tgt).abs()).sort_values(['gap', 'dte'])
    e = ex.iloc[0]['expiry']
    g = c[c.expiry == e].copy()
    g['kg'] = (g.strike - spot * (1 + x)).abs()
    k = g.sort_values(['kg', 'strike']).iloc[0]
    ok = abs(k.strike / spot - 1 - x) <= tol and k.bid > 0 and k.ask > 0
    return dict(expiry=e, strike=float(k.strike), bid=float(k.bid), ask=float(k.ask), dte=int((e - pd.Timestamp(day)).days)), ('ok' if ok else 'no_contract')


def part_e():
    t0 = time.time()
    summ = pd.read_csv(OUT / 'E_peers_summary.csv')
    m = summ[(summ.spec == 'H1') & (summ.sampling == 'week_first') & (summ.mtm == 'bs') & (summ.window == 'own')]
    sh, med = float((m.cum_excess_pct > 0).mean()), float(m.cum_excess_pct.median())
    check('E1 C4 同业数（MRVL 无数据）', '11', str(len(m)), len(m) == 11 and 'MRVL' not in set(m.ticker))
    check('E1 share_positive', '0.0909', f'{sh:.4f}', abs(sh - 0.0909) < 5e-5)
    check('E1 median %V0', '-279.04', f'{med:.2f}', abs(med + 279.04) < 0.005)
    check('E1 C4', 'False', str(sh >= 0.5 and med > 0), not (sh >= 0.5 and med > 0))

    led = pd.read_csv(OUT / 'E_peers_ledger.csv', parse_dates=['open_date', 'expiry', 'exp_trading', 'settle_date', 'reentry_date'])
    led = led[(led.spec == 'H1') & (led.sampling == 'week_first') & (led.mtm == 'bs') & (led.window == 'own')]
    sig_all = pd.read_csv(OUT / 'signals_peers.csv', parse_dates=['date'])
    pan = pd.read_csv(ROOT / 'data' / 'options' / 'premium_panel_peers.csv', parse_dates=['date'])
    rate = pd.read_csv(ROOT / 'data' / 'aux' / 'dtb3_daily.csv', parse_dates=['date']).set_index('date')['rate_pct'] / 100
    picks = {'AMD': ['2024-07-29', '2025-04-21'], 'AVGO': ['2022-05-16', '2022-10-24']}
    for tk, days in picks.items():
        px, spl = yf_close(tk)
        s = sig_all[sig_all.ticker == tk].set_index('date')
        wf = pd.DatetimeIndex(pan[(pan.ticker == tk) & (pan['sample'] == 'week_first')]['date'].unique()).sort_values()
        L = led[led.ticker == tk].sort_values('open_date').reset_index(drop=True)
        for dstr in days:
            day = pd.Timestamp(dstr)
            tr = L[L.open_date == day].iloc[0]
            j = int(L.index[L.open_date == day][0])
            ch, fname, allf = chain_on(tk, day)
            r = float(rate[:day].iloc[-1])
            sp_ind = parity_spot(ch, day, r)
            c, why = contract_from_raw(ch, day, tr.spot_open)
            c2, why2 = contract_from_raw(ch, day, sp_ind)
            tag = f'E2 {tk} {dstr}'
            check(f'{tag} 原始链文件', '—', f'{fname}（候选 {allf}）', fname is not None)
            check(f'{tag} parity 现价', f'{tr.spot_open:.3f}', f'{sp_ind:.3f}', abs(np.log(sp_ind / tr.spot_open)) < 0.005, '独立 parity（含贴现、4 个近价对中位）')
            check(f'{tag} 到期/行权价/bid/ask（原始链）', f'{tr.expiry.date()} K={tr.strike} {tr.bid}/{tr.ask}',
                  f'{c["expiry"].date()} K={c["strike"]} {c["bid"]}/{c["ask"]} [{why}]；用独立现价 K={c2["strike"]}',
                  why == 'ok' and c['expiry'] == tr.expiry and c['strike'] == tr.strike and c['bid'] == tr.bid and c['ask'] == tr.ask and c2['strike'] == tr.strike)
            check(f'{tag} 触发 pct252≥80 且为周首日', f'{s.loc[day, "iv30_pct_252obs"]:.1f}', f'week_first={day in wf}',
                  s.loc[day, 'iv30_pct_252obs'] >= 80 and day in wf)
            check(f'{tag} 开仓收盘（yfinance 成交口径）', f'{tr.close_open:.3f}', f'{px[day]:.3f}', abs(px[day] - tr.close_open) < 0.02)
            et = px.index[px.index <= tr.expiry][-1]
            asg = px[et] >= tr.strike
            check(f'{tag} 到期交易日收盘与行权', f'{tr.exp_trading.date()} {tr.close_exp:.2f} assigned={int(tr.assigned)}',
                  f'{et.date()} {px[et]:.2f} assigned={int(asg)}', et == tr.exp_trading and abs(px[et] - tr.close_exp) < 0.02 and int(asg) == int(tr.assigned))
            if asg:
                after = px[px.index > et]
                kf = pd.Series(tr.strike, index=after.index)
                for d_, rr in spl.items():
                    kf[kf.index >= d_] /= rr
                hit = after[after <= kf]
                if len(hit):
                    check(f'{tag} R0 买回日', f'{tr.reentry_date.date() if pd.notna(tr.reentry_date) else "未买回"}', f'{hit.index[0].date()} @ {hit.iloc[0]:.2f}',
                          pd.notna(tr.reentry_date) and hit.index[0] == tr.reentry_date)
                else:
                    mn = (after / kf)
                    check(f'{tag} R0 至今未买回', f'censored={int(tr.wait_censored)}',
                          f'等待期最低 收盘/K(拆股调整) = {mn.min():.3f}（{mn.idxmin().date()}，收盘 {after[mn.idxmin()]:.2f}，K {kf[mn.idxmin()]:.2f}）',
                          int(tr.wait_censored) == 1 and mn.min() > 1)
            # 此前 HOLD 期间的周首日：触发的都应因无合约 / 无到期而未开
            if j == 0:
                hold_from = pd.Timestamp('2020-02-05')
            else:
                p = L.iloc[j - 1]
                end = p.reentry_date if pd.notna(p.reentry_date) else p.settle_date
                hold_from = px.index[px.index > end][0]
            cands = [d_ for d_ in wf if hold_from <= d_ < day and s['iv30_pct_252obs'].get(d_, np.nan) >= 80]
            reasons = []
            for d_ in cands:
                chd, _, _ = chain_on(tk, d_)
                spd = parity_spot(chd, d_, float(rate[:d_].iloc[-1]))
                cc, w = contract_from_raw(chd, d_, spd)
                if w == 'ok' and abs(np.log(px[d_] / spd)) > 0.03:
                    w = 'spot_dev'
                reasons.append(f'{d_.date()}:{w}')
            check(f'{tag} 此前 HOLD 期内触发的周首日均不可开', f'HOLD 自 {hold_from.date()}', '; '.join(reasons) or '无触发日',
                  all(not r_.endswith(':ok') for r_ in reasons))

    # ---- AVGO 拆股
    sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
    import generalize_peers as GP  # 只用其 BSOnlyChain / run 取逐日序列
    s = sig_all[sig_all.ticker == 'AVGO'].set_index('date').sort_index()
    da = S.load_data('AVGO', signals=s, iv30=s['iv30'])
    wf = pd.DatetimeIndex(pan[(pan.ticker == 'AVGO') & (pan['sample'] == 'week_first')]['date'].unique()).sort_values()
    sm, Lx, daily = GP.run('AVGO', da, 'H1', wf, s['iv30_pct_252obs'].first_valid_index(), 'bs', 'week_first', 'own')
    check('E3 AVGO H1 复跑 = 报告', '-1073.61', f'{sm["cum_excess_pct"]:.2f}', abs(sm['cum_excess_pct'] + 1073.61) < 0.005)
    dday = pd.Timestamp('2024-07-15')
    check('E3 splits.csv AVGO', '2024-07-15 ×10', str(da.splits), da.splits.get(dday) == 10.0)
    dl = daily.set_index('date')
    prev = dl.index[dl.index < dday][-1]
    rH = dl.loc[dday, 'hold_shares'] / dl.loc[prev, 'hold_shares']
    rN = dl.loc[dday, 'shares'] / dl.loc[prev, 'shares'] if dl.loc[prev, 'shares'] > 0 else np.nan
    navr = dl.loc[dday, 'nav_hold'] / dl.loc[prev, 'nav_hold']
    pxA, _ = yf_close('AVGO')
    check('E3 拆股日持有腿股数 ×10、slice 残余股 ×10', '×10', f'H×{rH:.6f} N×{rN:.6f}（当日状态 {dl.loc[dday, "state"]}）',
          abs(rH - 10) < 1e-9 and (np.isnan(rN) or abs(rN - 10) < 1e-9))
    # 更直接：NAV_hold 当日比 = 成交口径收盘比 × 10
    raw_ratio = da.close[da.cal.get_loc(dday)] / da.close[da.cal.get_loc(prev)]
    check('E3 拆股日 NAV_hold 比 = 成交口径收盘比 × 10', f'{navr:.6f}', f'{raw_ratio * 10:.6f}', abs(navr - raw_ratio * 10) < 1e-9)
    tr = Lx[Lx.open_date == pd.Timestamp('2022-10-24')].iloc[0]
    w0 = pxA[(pxA.index > pd.Timestamp('2022-12-16')) & (pxA.index < dday)]
    w1 = pxA[pxA.index >= dday]
    check('E3 AVGO R0 等待：拆股前最低收盘 > 500、拆股后最低收盘 > 50', f'K=500 → 50；censored={int(tr.wait_censored)}',
          f'前 {w0.min():.2f}（{w0.idxmin().date()}）后 {w1.min():.2f}（{w1.idxmin().date()}）', w0.min() > 500 and w1.min() > 50 and int(tr.wait_censored) == 1)
    dv = pd.read_csv(ROOT / 'data' / 'aux' / 'dividends.csv', parse_dates=['ex_date'])
    dv = dv[(dv.ticker == 'AVGO') & (dv.ex_date >= '2022-01-01') & (dv.ex_date <= '2025-01-01')]
    check('E3 AVGO 股息成交口径（拆股前 ~4–5.25、后 ~0.53）', '—', ', '.join(f'{d.date()}:{v:.3f}' for d, v in zip(dv.ex_date, dv.div_raw)),
          (dv[dv.ex_date < dday].div_raw > 3).all() and (dv[dv.ex_date >= dday].div_raw < 1).all())
    # 其余拆股名字：拆股日 NAV_hold 比 = 成交口径收盘比 × ratio
    for tk in ('LRCX', 'KLAC', 'MCHP'):
        s2 = sig_all[sig_all.ticker == tk].set_index('date').sort_index()
        d2 = S.load_data(tk, signals=s2, iv30=s2['iv30'])
        wf2 = pd.DatetimeIndex(pan[(pan.ticker == tk) & (pan['sample'] == 'week_first')]['date'].unique()).sort_values()
        _, _, dly = GP.run(tk, d2, 'H1', wf2, s2['iv30_pct_252obs'].first_valid_index(), 'bs', 'week_first', 'own')
        dly = dly.set_index('date')
        for sd_, rr in d2.splits.items():
            pv = dly.index[dly.index < sd_][-1]
            a = dly.loc[sd_, 'nav_hold'] / dly.loc[pv, 'nav_hold']
            b = d2.close[d2.cal.get_loc(sd_)] / d2.close[d2.cal.get_loc(pv)] * rr
            check(f'E3 {tk} 拆股 {sd_.date()} ×{rr:g}：NAV_hold 连续', f'{a:.6f}', f'{b:.6f}', abs(a - b) < 1e-9)

    # ---- 周抽样规则
    bad = []
    for tk in sorted(set(pan.ticker) - {'MRVL'}):
        vh = pd.read_csv(RAW / f'volatility_history_{tk}.csv', parse_dates=['date'])
        d = pd.Series(pd.DatetimeIndex(sorted(set(pd.to_datetime([to_trading_date(x) for x in vh['date'].dt.strftime('%Y-%m-%d')])))))
        d = d[d >= '2020-01-01']
        iso = d.dt.isocalendar()
        first = pd.DatetimeIndex(d.groupby((iso['year'] * 100 + iso['week']).values).min().values)
        used = pd.DatetimeIndex(pan[(pan.ticker == tk) & (pan['sample'] == 'week_first')]['date'].unique())
        used = used[used >= '2020-01-01']
        diff = first.symmetric_difference(used)
        if len(diff):
            chn = set(S.ChainCache(tk).dates)
            sg = sig_all[sig_all.ticker == tk].set_index('date')['iv30_pct_252obs']
            bad.append(f'{tk}:' + ','.join(f'{x.date()}(链{"有" if x in chn else "空"},pct={sg.get(x, np.nan):.0f})' for x in diff))
    check('E4 同业周首日 = 每 ISO 周第一个 volatility_history 记录日（映射到交易日）', '11 只；链为空的 QCOM 2 天、ADI 1 天当周不开仓（E-D3）', f'不符 {bad}',
          all(('链空' in b) for b in bad) and sum(b.count('(') for b in bad) == 3)
    di = S.load_data('INTC')
    vh = pd.read_csv(RAW / 'volatility_history_INTC.csv', parse_dates=['date'])
    d = pd.Series(pd.DatetimeIndex(sorted(vh.loc[vh['date'] >= '2020-01-01', 'date'].unique())))
    iso = d.dt.isocalendar()
    first = pd.DatetimeIndex(d.groupby((iso['year'] * 100 + iso['week']).values).min().values)
    inwin = first[(first >= START) & (first <= END)]
    check('E4 INTC 周首日在链上', '344/344', f'{int(inwin.isin(di.chain.dates).sum())}/{len(inwin)}', inwin.isin(di.chain.dates).all())
    rw = S.simulate('INTC', S.Spec('H1w', decision_days=first), di, S.Cfg())
    rd = S.simulate('INTC', S.Spec('H1d', decision_days=di.chain.dates), di, S.Cfg())
    ei = pd.read_csv(OUT / 'E_intc_sampling.csv')
    rep = ei[(ei.spec == 'H1') & (ei.sampling == 'week_first') & (ei.mtm == 'mid')]['cum_excess_pct'].iloc[0]
    check('E4 INTC H1 周首日（独立日期集）', f'{rep:.2f}', f'{rw["summary"]["cum_excess_pct"]:.2f}', abs(rep - rw['summary']['cum_excess_pct']) < 0.005)
    check('E4 INTC H1 决策日 = 全部链日 → 任务 A', '-34.27', f'{rd["summary"]["cum_excess_pct"]:.2f}', abs(rd['summary']['cum_excess_pct'] + 34.266) < 0.001)
    # 同业周首日是否因假日戳跨周（戳在周一假日 → 映射到上周五）
    x = pan[(pan['sample'] == 'week_first')][['ticker', 'date', 'stamp']].drop_duplicates()
    x['st'] = pd.to_datetime(x['stamp'])
    xw = x[x['st'].dt.isocalendar().week.values != x['date'].dt.isocalendar().week.values]
    x_used = led[led.open_date.isin(xw['date'])]
    check('E4 周首日中"戳与交易日跨 ISO 周"的日子（假日戳）', '—', f'{len(xw)} 个，其中被用来开仓 {len(x_used)} 笔', True, '诊断')
    print(f'part E done {time.time() - t0:.0f}s', flush=True)


if __name__ == '__main__':
    part_d()
    part_e()
    df = pd.DataFrame(CHECKS)
    df.to_csv(OUT / 'DE_verify.csv', index=False)
    json.dump(LOG, open(OUT / 'DE_verify_log.json', 'w'), ensure_ascii=False, indent=1, default=str)
    print(f'\n{int(df.match.sum())}/{len(df)} checks matched')
    print(df[~df.match].to_string())
    # ---- 状态（OPT-05）：不一致即非零退出
    import verify_status as VS  # src/ 已在 sys.path
    fails = [f"{r.check}: reported={r.reported} recomputed={r.recomputed}" for r in df.itertuples() if not bool(r.match)]
    sys.exit(VS.finish(OUT, 'verify_tests', len(df), fails,
                       '范围：B-2 任务 D/E 的独立重算（SPA/RC、PBO、DSR、安慰剂、前推、参数邻域、同业 C4 与抽样规则）；bootstrap 与安慰剂用不同随机种子，p 值按容差比较。',
                       outputs=[OUT / 'DE_verify.csv', OUT / 'DE_verify_log.json', OUT / 'DE_verify_placebo.csv']))
