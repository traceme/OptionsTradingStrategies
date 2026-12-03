#!/usr/bin/env python3
"""
Phase B-2 / 任务 D：INTC 数据挖掘校正与稳健性（全部用已核查的顺序模拟器 seqsim，R0）。

预注册 research/phaseB2/PREREGISTRATION.md §4 C3 与 §5 诊断；偏离见 DEVIATIONS.md（D-D*）。

  1. 网格：B-1 backtest_conditional.trigger_defs() 全部 44 个定义 × x ∈ {8,10,12,15,20}% × 期限 {30,60} = 440 规格，
     逐一顺序模拟 → 逐日超额 d_k,t = r_slice − r_hold（主口径，任务定义）；另存 Δlog W（= 与 C1 总回报等价的口径）。
  2. C3a：Hansen SPA（consistent / lower / upper p）与 White RC，H0: max_k E[d_k] ≤ 0，Politis–Romano 平稳 bootstrap
     （平均块长 63，敏感性 126），B = 5,000。实现先在合成数据上验证（零均值 → p≈均匀；注入漂移 → p≈0）。
  3. C3b：CSCV PBO，S = 16 连续块，全部 C(16,8) = 12,870 组合；指标 = 超额均值（另报超额 Sharpe）。
  4. 通缩 Sharpe（Bailey & López de Prado 2014）：N = 网格规格数，V[SR] = 网格 Sharpe 方差，H1 的偏度/峰度，T = 日数。
  5. 安慰剂：1,000 组随机触发，按段（run）逐段放置：段长与 H1 完全相同、每段内财报窗口日数与 H1 该段相同（分层），
     互不相邻；其余执行规则同 H1。另报不分层版本作对照。
  6. 滚动前推：2022–2026 各年初按此前全部数据的累计超额在 H1–H4 中选最优，当年样本外执行（持仓按原规格了结），拼接。
  7. 参数邻域：pct ∈ {75,80,85} × x ∈ {8,10,12}% × 期限 {45:[33,60], 60:[48,75], 75:[63,90]}。
  8. C3 判定：SPA p < 0.10 且 PBO < 0.5。

用法：python3 -W ignore src/phaseB2/stats_intc.py            （全部；约 10 分钟）
输出：research/phaseB2/D_*.csv(.gz) 与 D_stats_intc.md
"""
from __future__ import annotations

import itertools
import json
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
import seqsim as S  # noqa: E402
import backtest_conditional as BC  # noqa: E402  （只用 trigger_defs；模块级只读 prices_close.csv）

OUT = ROOT / 'research' / 'phaseB2'
TK = 'INTC'
START, END = '2020-02-05', '2026-09-25'
SEED = 20260927
XS = [0.08, 0.10, 0.12, 0.15, 0.20]
DTE_WIN = {30: (18, 45), 60: (48, 75)}
B_SPA = 5000
BLOCK = 63
BLOCK_ALT = 126
S_CSCV = 16
N_PLACEBO = 1000
WF_YEARS = [2022, 2023, 2024, 2025, 2026]
NB_PCT = [75, 80, 85]
NB_X = [0.08, 0.10, 0.12]
NB_DTE = {45: (33, 60), 60: (48, 75), 75: (63, 90)}
EMC = 0.5772156649015329
LOG = {}


def log(k, v):
    LOG[k] = v
    print(f'[{k}] {v}', flush=True)


# ================================================================================================ 财报窗口标签（实时可知）
def knowable_e30(data: S.SimData, dates: pd.DatetimeIndex, days: int = 30) -> pd.Series:
    """t 日收盘时实时可知的下一次财报是否在 days 个日历日内（AMC 当日公布算在前方，= B-1 build_signals 口径，但不用事后日期）。"""
    E, T = data.earnings, data.earnings_timing
    out = np.zeros(len(dates), bool)
    for j, t in enumerate(dates):
        est, _ = S.knowable_next_earnings(TK, t, E, timing=T)
        if est is not None:
            out[j] = int((est - np.datetime64(t.date(), 'D')).astype(int)) <= days
    return pd.Series(out, index=dates)


# ================================================================================================ 网格
def grid_triggers(data: S.SimData, noearn: str = 'knowable') -> dict[str, pd.Series]:
    """B-1 trigger_defs() 的全部定义，在 INTC 信号日上求值。noearn='knowable'：&noearn 用实时可知财报日（D-D1）；
    'b1'：原样用 signals_daily.earnings_in_30d（事后确认日期，轻微前视，仅敏感性）。"""
    sig = data.signals.copy()
    if noearn == 'knowable':
        sig['earnings_in_30d'] = knowable_e30(data, sig.index).values
    d = sig.reset_index()
    defs = BC.trigger_defs(d)
    return {k: pd.Series((t & a).fillna(False).astype(bool).values, index=sig.index) for k, (t, a) in defs.items()}


def spec_name(defn, x, dte):
    return f'{defn}|x{int(round(100 * x))}|{dte}d'


def excess_series(daily: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    ns, nh = daily['nav_slice'].values, daily['nav_hold'].values
    d_ar = (ns[1:] / ns[:-1] - 1.0) - (nh[1:] / nh[:-1] - 1.0)
    d_lg = np.diff(np.log(ns / nh))
    return d_ar, d_lg


def run_grid(data, trig: dict[str, pd.Series], tag: str):
    rows, DA, DL = [], {}, {}
    dates = None
    for defn, ser in trig.items():
        for dte, (lo, hi) in DTE_WIN.items():
            for x in XS:
                nm = spec_name(defn, x, dte)
                sp = S.Spec(nm, trigger=ser, threshold=None, x=x, target_dte=dte, dte_lo=lo, dte_hi=hi, rule='R0')
                r = S.simulate(TK, sp, data, S.Cfg())
                dl, sm, L = r['daily'], r['summary'], r['ledger']
                da, dg = excess_series(dl)
                if dates is None:
                    dates = dl['date'].values[1:]
                DA[nm], DL[nm] = da, dg
                key = '|'.join(f'{pd.Timestamp(a).date()}:{b:.3f}' for a, b in zip(L['open_date'], L['strike'])) if len(L) else ''
                rows.append(dict(spec=nm, definition=defn, x=x, target_dte=dte, n_trades=sm['n_trades'],
                                 n_assigned=sm['n_assigned'], cum_excess_pct=sm['cum_excess_pct'],
                                 ann_excess_pct=sm['ann_excess_pct'], W_T=sm['W_T'], p_boot_pos=sm['p_boot_pos'],
                                 mean_d=da.mean(), sd_d=da.std(ddof=1), sum_dlogW=dg.sum(), mean_dlogW=dg.mean(),
                                 sd_dlogW=dg.std(ddof=1), n_trig_days=int(sm['skip']['trig_days']),
                                 trade_key=key))
    g = pd.DataFrame(rows)
    g['sharpe_d'] = np.where(g['sd_d'] > 0, g['mean_d'] / g['sd_d'], np.nan)
    g['sharpe_dlogW'] = np.where(g['sd_dlogW'] > 0, g['mean_dlogW'] / g['sd_dlogW'], np.nan)
    g['distinct_group'] = g.groupby('trade_key', sort=False).ngroup()
    XA = pd.DataFrame(DA, index=pd.DatetimeIndex(dates))
    XL = pd.DataFrame(DL, index=pd.DatetimeIndex(dates))
    return g, XA, XL


# ================================================================================================ 平稳 bootstrap / SPA / RC
def sb_boot_means(X: np.ndarray, B: int, L: float, rng: np.random.Generator, chunk: int = 100) -> np.ndarray:
    """Politis–Romano 平稳 bootstrap（循环、几何块长均值 L）的 B 个重抽样均值（B×N），所有列共用同一批块（保留截面相关）。
    每次重抽样 = 若干块（起点 ~ U{0..T−1}，长度 ~ Geom(1/L)，循环），总长截到 T。实现：先把块转成每个原始日期被抽中的次数
    C（B×T，差分数组），再算 C @ X / T。"""
    X = np.asarray(X, float)
    T, N = X.shape
    out = np.empty((B, N))
    nb = int(T / L + 8 * np.sqrt(T / L) + 20)
    p = 1.0 / L
    for b0 in range(0, B, chunk):
        m = min(chunk, B - b0)
        while True:
            lens = rng.geometric(p, size=(m, nb))
            cum = np.cumsum(lens, axis=1)
            if (cum[:, -1] >= T).all():
                break
            nb *= 2
        starts = rng.integers(0, T, size=(m, nb))
        eff = np.clip(T - (cum - lens), 0, lens)          # 截到总长 T
        D = np.zeros((m, 2 * T + 1))
        rows = np.repeat(np.arange(m), starts.shape[1])
        np.add.at(D, (rows, starts.ravel()), 1.0)
        np.add.at(D, (rows, (starts + eff).ravel()), -1.0)
        Cd = np.cumsum(D[:, :2 * T], axis=1)
        C = Cd[:, :T] + Cd[:, T:]
        out[b0:b0 + m] = C @ X / T
    return out


def _sb_boot_means_gather(X, B, L, rng, chunk=100):
    """旧实现（前缀和 gather），仅用于核对新实现逐位一致。"""
    X = np.asarray(X, float)
    T, N = X.shape
    CS = np.zeros((2 * T + 1, N))
    CS[1:] = np.cumsum(np.vstack([X, X]), axis=0)
    out = np.empty((B, N))
    nb = int(T / L + 8 * np.sqrt(T / L) + 20)
    for b0 in range(0, B, chunk):
        m = min(chunk, B - b0)
        while True:
            lens = rng.geometric(1.0 / L, size=(m, nb))
            cum = np.cumsum(lens, axis=1)
            if (cum[:, -1] >= T).all():
                break
            nb *= 2
        starts = rng.integers(0, T, size=(m, nb))
        eff = np.clip(T - (cum - lens), 0, lens)
        out[b0:b0 + m] = (CS[starts + eff] - CS[starts]).sum(axis=1) / T
    return out


def spa_rc(X: np.ndarray, B: int = B_SPA, L: float = BLOCK, seed: int = SEED, M: np.ndarray | None = None) -> dict:
    """Hansen (2005) SPA（studentized；ω² = bootstrap 方差）与 White (2000) RC（非 studentized）。H0: max_k E[d_k] ≤ 0。"""
    X = np.asarray(X, float)
    T, N = X.shape
    dbar = X.mean(0)
    if M is None:
        M = sb_boot_means(X, B, L, np.random.default_rng(seed))
    sq = np.sqrt(T)
    omega = np.sqrt(T * ((M - dbar) ** 2).mean(0))
    ok = omega > 0                                        # 零方差列（= 基准本身）不参与 max
    if not ok.all():
        X, dbar, M, omega = X[:, ok], dbar[ok], M[:, ok], omega[ok]
        N = int(ok.sum())
    t = sq * dbar / omega
    stat = max(0.0, float(t.max()))
    A = np.sqrt(2 * np.log(np.log(T)))
    idx = np.nonzero(ok)[0]
    res = dict(T=T, N=N, stat_spa=stat, best_t_idx=int(idx[t.argmax()]), best_t=float(t.max()), best_mean_idx=int(idx[dbar.argmax()]))
    for nm, g in [('c', dbar * (t >= -A)), ('l', np.maximum(dbar, 0.0)), ('u', dbar)]:
        Z = sq * (M - g) / omega
        Tb = np.maximum(0.0, Z.max(axis=1))
        res[f'p_spa_{nm}'] = float((Tb >= stat).mean())
    V = sq * float(dbar.max())
    Vb = sq * (M - dbar).max(axis=1)
    res['stat_rc'] = V
    res['p_rc'] = float((Vb >= V).mean())
    return res


# ================================================================================================ 合成数据验证
def validate_spa(XA: np.ndarray, h1_col: int, rng_seed: int = SEED + 1, n_null: int = 300, n_pow: int = 100, B: int = 1000,
                 n_impl: int = 3000, ntr: np.ndarray | None = None):
    """合成数据验证。实现检验：(a) 高斯一因子零均值噪声（N 同网格，ρ=0.5），用 iid 数据的正确块长 L=1 → p 应近似均匀；
    (b) 同 (a) 但一列注入漂移（t=3/5）→ p 应趋 0。本设定下的有限样本表现（与实际检验同块长 63）：(c) 高斯零均值 L=63；
    (d) 现实零假设：网格实际 d 逐列去均值后平稳重抽成新序列（保留自相关、截面相关与厚尾，总体均值严格为 0）；
    (e) 在 (d) 上给 H1 列注入漂移，使其长期 t 值 = 2/3/4/5（功效）。"""
    rng = np.random.default_rng(rng_seed)
    T, N = XA.shape
    rows = []

    def one(X, L):
        r = spa_rc(X, B=B, L=L, seed=int(rng.integers(1 << 30)))
        stats_last.update(stat_spa=r['stat_spa'], stat_rc=r['stat_rc'],
                          argmax_t_ntrades=(float(ntr[r['best_t_idx']]) if ntr is not None and X.shape[1] == len(ntr) else np.nan))
        return r['p_spa_c'], r['p_rc']

    stats_last = {}

    def gauss():
        f = rng.standard_normal((T, 1))
        return np.sqrt(0.5) * f + np.sqrt(0.5) * rng.standard_normal((T, N))

    for i in range(1000):                                # 实现检验（N = 1，理论上尺寸精确）
        pc, pr = one(rng.standard_normal((T, 1)), 1)
        rows.append(dict(case='gauss_null_N1_L1', block=1, drift_t=0.0, p_spa=pc, p_rc=pr, **stats_last))
    for i in range(n_impl):                              # 实现检验（N = 460）：3,000 次，拒绝率抽样误差 ±0.55 pp
        pc, pr = one(gauss(), 1)
        rows.append(dict(case='gauss_null_L1', block=1, drift_t=0.0, p_spa=pc, p_rc=pr, **stats_last))
    for tv in (3.0, 5.0):
        for i in range(n_pow):
            X = gauss()
            X[:, h1_col] += tv / np.sqrt(T)                  # 列方差 = 1、iid → 长期 t = tv
            pc, pr = one(X, 1)
            rows.append(dict(case='gauss_drift_L1', block=1, drift_t=tv, p_spa=pc, p_rc=pr, **stats_last))
    for i in range(500):                                 # 机制检查：单列时块长 63 的尺寸
        pc, pr = one(rng.standard_normal((T, 1)), BLOCK)
        rows.append(dict(case='gauss_null_N1_L63', block=BLOCK, drift_t=0.0, p_spa=pc, p_rc=pr, **stats_last))
    for i in range(n_null):
        pc, pr = one(gauss(), BLOCK)
        rows.append(dict(case='gauss_null_L63', block=BLOCK, drift_t=0.0, p_spa=pc, p_rc=pr, **stats_last))
    Xc = XA - XA.mean(0)
    for i in range(n_null):
        pc, pr = one(sb_resample(Xc, BLOCK, rng), BLOCK)
        rows.append(dict(case='real_null', block=BLOCK, drift_t=0.0, p_spa=pc, p_rc=pr, **stats_last))
    M = sb_boot_means(XA, 2000, BLOCK, np.random.default_rng(rng_seed + 7))
    om = float(np.sqrt(T * ((M[:, h1_col] - XA[:, h1_col].mean()) ** 2).mean()))
    for tv in (2.0, 3.0, 4.0, 5.0):
        delta = tv * om / np.sqrt(T)
        for i in range(n_pow):
            X = sb_resample(Xc, BLOCK, rng)
            X[:, h1_col] += delta
            pc, pr = one(X, BLOCK)
            rows.append(dict(case='real_drift_H1', block=BLOCK, drift_t=tv, p_spa=pc, p_rc=pr, drift_per_day=delta, **stats_last))
    return pd.DataFrame(rows), om


def sb_resample(X: np.ndarray, L: float, rng: np.random.Generator) -> np.ndarray:
    """一条平稳 bootstrap 重抽样路径（T×N，同一批块用于所有列）。"""
    T = X.shape[0]
    idx = np.empty(T, int)
    pos = 0
    while pos < T:
        s = int(rng.integers(0, T))
        ln = int(rng.geometric(1.0 / L))
        ln = min(ln, T - pos)
        idx[pos:pos + ln] = (s + np.arange(ln)) % T
        pos += ln
    return X[idx].copy()


# ================================================================================================ CSCV / PBO
def cscv_pbo(X: np.ndarray, S_: int = S_CSCV, metric: str = 'mean') -> dict:
    X = np.asarray(X, float)
    T, N = X.shape
    blocks = np.array_split(np.arange(T), S_)
    s1 = np.array([X[b].sum(0) for b in blocks])
    s2 = np.array([(X[b] ** 2).sum(0) for b in blocks])
    n = np.array([len(b) for b in blocks], float)
    combs = list(itertools.combinations(range(S_), S_ // 2))
    Cm = np.zeros((len(combs), S_))
    for i, c in enumerate(combs):
        Cm[i, list(c)] = 1.0
    Om = 1.0 - Cm

    def perf(W):
        nn = W @ n
        m1 = (W @ s1) / nn[:, None]
        if metric == 'mean':
            return m1
        m2 = (W @ s2) / nn[:, None]
        var = np.maximum(m2 - m1 ** 2, 0.0) * nn[:, None] / (nn[:, None] - 1)
        sd = np.sqrt(var)
        return np.where(sd > 0, m1 / np.where(sd > 0, sd, 1.0), 0.0)

    P_is, P_oos = perf(Cm), perf(Om)
    best = P_is.argmax(axis=1)
    rk = sst.rankdata(P_oos, axis=1)                       # 1..N，并列取平均
    r_best = rk[np.arange(len(combs)), best]
    w = r_best / (N + 1)
    lam = np.log(w / (1 - w))
    oos_best = P_oos[np.arange(len(combs)), best]
    is_best = P_is[np.arange(len(combs)), best]
    slope = float(np.polyfit(is_best, oos_best, 1)[0]) if np.std(is_best) > 0 else np.nan
    return dict(pbo=float((lam <= 0).mean()), n_comb=len(combs), N=N, median_oos_rank_pct=float(np.median(w)),
                p_oos_best_loss=float((oos_best <= 0).mean()), mean_is_best=float(is_best.mean()),
                mean_oos_best=float(oos_best.mean()), slope_oos_on_is=slope,
                best_is_mode=int(pd.Series(best).mode().iloc[0]), lam=lam, best=best)


# ================================================================================================ 通缩 Sharpe
def expected_max_sr(var_sr: float, N: int) -> float:
    return float(np.sqrt(var_sr) * ((1 - EMC) * sst.norm.ppf(1 - 1.0 / N) + EMC * sst.norm.ppf(1 - 1.0 / (N * np.e))))


def psr(sr: float, sr0: float, T: int, g3: float, g4: float) -> float:
    den = 1 - g3 * sr + (g4 - 1) / 4.0 * sr * sr
    return float(sst.norm.cdf((sr - sr0) * np.sqrt(T - 1) / np.sqrt(den)))


# ================================================================================================ 安慰剂
def runs_of(b: np.ndarray) -> list[tuple[int, int]]:
    out, i, n = [], 0, len(b)
    while i < n:
        if b[i]:
            j = i
            while j < n and b[j]:
                j += 1
            out.append((i, j - i))
            i = j
        else:
            i += 1
    return out


def placebo_trigger(h1: np.ndarray, elab: np.ndarray, rng: np.random.Generator, stratify: bool = True,
                    max_try: int = 50) -> tuple[np.ndarray, int]:
    """逐段放置：H1 每段（连续触发的信号日）长度 L_r、段内财报窗口日数 e_r；随机起点 s 满足 [s, s+L_r) 内财报窗口日数 = e_r
    （stratify）、与已放段不重叠且不相邻。按段长降序（同长随机）放置；若无精确匹配位置，取 |差| 最小者（计数返回）。"""
    M = len(h1)
    runs = runs_of(h1)
    PE = np.r_[0, np.cumsum(elab.astype(int))]
    for _ in range(max_try):
        occ = np.zeros(M, bool)
        trig = np.zeros(M, bool)
        order = sorted(range(len(runs)), key=lambda r: (-runs[r][1], rng.random()))
        relaxed, ok = 0, True
        for r in order:
            s0, L = runs[r]
            e = int(elab[s0:s0 + L].sum())
            s_all = np.arange(0, M - L + 1)
            PO = np.r_[0, np.cumsum(occ.astype(int))]
            lo = np.maximum(s_all - 1, 0)
            hi = np.minimum(s_all + L + 1, M)
            free = (PO[hi] - PO[lo]) == 0
            if not free.any():
                ok = False
                break
            if stratify:
                ec = PE[s_all + L] - PE[s_all]
                gap = np.abs(ec - e)
                gmin = gap[free].min()
                cand = s_all[free & (gap == gmin)]
                relaxed += int(gmin > 0)
            else:
                cand = s_all[free]
            s = int(rng.choice(cand))
            trig[s:s + L] = True
            occ[s:s + L] = True
        if ok:
            return trig, relaxed
    raise RuntimeError('placebo placement failed')


# ================================================================================================ 滚动前推（复合规格）
class CompositeChain:
    """把不同规格在不同年份的开仓候选拼成一个候选表；报价（盯市）仍用原链。seqsim 其余逻辑不变。"""

    def __init__(self, base: S.ChainCache, cand: pd.DataFrame):
        self.base, self._c, self.dates = base, cand, base.dates

    def candidates(self, *a, **k):
        return self._c

    def quote(self, *a):
        return self.base.quote(*a)


def folded_trigger(spec: S.Spec, data: S.SimData) -> tuple[pd.Series, pd.DataFrame]:
    """规格的触发序列（财报过滤并入触发：开仓条件全部是 AND，结果与 simulate 内部过滤相同）与开仓候选表。"""
    cand = data.chain.candidates(spec.target_dte, spec.dte_lo, spec.dte_hi, spec.x, spec.x_tol)
    trig = S._trigger_series(spec, data).copy()
    if spec.earnings_filter is not None:
        for d in trig.index[trig.values]:
            if d in cand.index:
                if S._earnings_hit(spec, data, TK, d, cand.loc[d, 'expiry'], data.cal):
                    trig[d] = False
    return trig, cand


def composite_sim(data, choice: dict[int, S.Spec], start: str, end: str = END):
    parts_c, parts_t = [], []
    for y, sp in choice.items():
        tr, cd = folded_trigger(sp, data)
        a, b = pd.Timestamp(f'{y}-01-01'), pd.Timestamp(f'{y}-12-31')
        parts_c.append(cd[(cd.index >= a) & (cd.index <= b)])
        parts_t.append(tr[(tr.index >= a) & (tr.index <= b)])
    cand = pd.concat(parts_c).sort_index()
    trig = pd.concat(parts_t).sort_index()
    d2 = replace(data, chain=CompositeChain(data.chain, cand))
    sp = S.Spec('WF', trigger=trig, threshold=None, rule='R0')
    return S.simulate(TK, sp, d2, S.Cfg(start=start, end=end))


# ================================================================================================ 主流程
def main():
    t0 = time.time()
    data = S.load_data(TK)
    PRE = {'H1': S.Spec('H1'),
           'H2': S.Spec('H2', threshold=90, x=0.08),
           'H3': S.Spec('H3', earnings_filter='knowable'),
           'H4': S.Spec('H4', trigger='iv_over_rv63', threshold=1.2, x=0.10, target_dte=30, dte_lo=18, dte_hi=45)}
    pre_res = {k: S.simulate(TK, v, data, S.Cfg()) for k, v in PRE.items()}
    Asum = pd.read_csv(OUT / 'A_summary.csv').set_index('spec')
    for k in PRE:
        assert abs(pre_res[k]['summary']['cum_excess_pct'] - Asum.loc[k, 'cum_excess_pct']) < 1e-6, f'{k} 与任务 A 不一致'

    # ------------------------------------------------------------------ 1. 网格
    trig = grid_triggers(data, 'knowable')
    log('n_definitions', len(trig))
    g, XA, XL = run_grid(data, trig, 'knowable')
    N_nom = len(g)
    log('grid_N_nominal', N_nom)
    for k, nm in [('H1', spec_name('pct252>=80', 0.10, 60)), ('H2', spec_name('pct252>=90', 0.08, 60)),
                  ('H4', spec_name('ivrv63>=1.2', 0.10, 30))]:
        v = float(g.set_index('spec').loc[nm, 'cum_excess_pct'])
        assert abs(v - Asum.loc[k, 'cum_excess_pct']) < 1e-6, f'网格 {nm} 与任务 A {k} 不一致'
    act = g['n_trades'] > 0
    g['in_tests'] = act
    N_act = int(act.sum())
    N_dist = int(g.loc[act, 'distinct_group'].nunique())
    log('grid_N_with_trades', N_act)
    log('grid_N_distinct_trade_sets', N_dist)
    g.drop(columns=['trade_key']).to_csv(OUT / 'D_grid_specs.csv', index=False, float_format='%.8g')
    XA.to_csv(OUT / 'D_grid_daily_d_arith.csv.gz', float_format='%.6e', date_format='%Y-%m-%d')
    XL.to_csv(OUT / 'D_grid_daily_dlogW.csv.gz', float_format='%.6e', date_format='%Y-%m-%d')
    cols = g.loc[act, 'spec'].tolist()
    A_ = XA[cols].values
    L_ = XL[cols].values
    h1_nm = spec_name('pct252>=80', 0.10, 60)
    h1c = cols.index(h1_nm)
    T = A_.shape[0]
    log('T_days', T)

    # 敏感性网格：&noearn 原样用 B-1 事后财报日
    trig_b1 = grid_triggers(data, 'b1')
    ne = {k: v for k, v in trig_b1.items() if k.endswith('&noearn')}
    g_b1, XA_b1, XL_b1 = run_grid(data, ne, 'b1')

    # ------------------------------------------------------------------ 2. SPA / RC
    spa_rows = []
    for Lb in (1, BLOCK):                                  # 计数矩阵实现 = 前缀和 gather 实现（同一随机数）
        assert np.abs(sb_boot_means(A_, 200, Lb, np.random.default_rng(5)) -
                      _sb_boot_means_gather(A_, 200, Lb, np.random.default_rng(5))).max() < 1e-14
    M63 = sb_boot_means(A_, B_SPA, BLOCK, np.random.default_rng(SEED))
    main_res = spa_rc(A_, M=M63)
    variants = [('arith', 'd = r_slice − r_hold（主）', A_, BLOCK, M63),
                ('arith', 'd = r_slice − r_hold（主）', A_, BLOCK_ALT, None),
                ('dlogW', 'Δlog W（总回报口径）', L_, BLOCK, None),
                ('dlogW', 'Δlog W（总回报口径）', L_, BLOCK_ALT, None)]
    b1cols = [c for c in cols if not c.split('|')[0].endswith('&noearn')]
    b1ne = [c for c in g_b1.loc[g_b1.n_trades > 0, 'spec']]
    XA_mix = np.hstack([XA[b1cols].values, XA_b1[b1ne].values])
    XL_mix = np.hstack([XL[b1cols].values, XL_b1[b1ne].values])
    variants += [('arith_b1noearn', 'd，&noearn 用 B-1 事后财报日', XA_mix, BLOCK, None),
                 ('dlogW_b1noearn', 'Δlog W，&noearn 用 B-1 事后财报日', XL_mix, BLOCK, None)]
    names_mix = b1cols + b1ne
    for key, desc, X, Lb, M in variants:
        r = main_res if M is M63 else spa_rc(X, L=Lb, M=M)
        nm = names_mix if key.endswith('b1noearn') else cols
        spa_rows.append(dict(metric=key, desc=desc, block=Lb, B=B_SPA, N=X.shape[1], T=X.shape[0],
                             p_spa_c=r['p_spa_c'], p_spa_l=r['p_spa_l'], p_spa_u=r['p_spa_u'], p_rc=r['p_rc'],
                             stat_spa=r['stat_spa'], best_t_spec=nm[r['best_t_idx']], best_t=r['best_t'],
                             best_mean_spec=nm[r['best_mean_idx']],
                             best_mean_ann_pct=100 * 252 * float(X[:, r['best_mean_idx']].mean())))
    spa = pd.DataFrame(spa_rows)
    spa.to_csv(OUT / 'D_spa_rc.csv', index=False, float_format='%.6g')
    print(spa.to_string())
    # 单独对 H1（N=1）的 studentized 检验（参考）
    r1 = spa_rc(A_[:, [h1c]], M=M63[:, [h1c]])
    r1l = spa_rc(L_[:, [h1c]], L=BLOCK)
    log('H1_alone_p_arith', r1['p_spa_c'])
    log('H1_alone_p_dlogW', r1l['p_spa_c'])
    log('H1_t_arith', r1['best_t'])
    log('H1_t_dlogW', r1l['best_t'])

    # ------------------------------------------------------------------ 2b. 合成验证
    val, om_h1 = validate_spa(A_, h1c, ntr=g.loc[act, 'n_trades'].values)
    val.to_csv(OUT / 'D_spa_validation.csv', index=False, float_format='%.6g')
    vs = []
    for (case, dt), gg in val.groupby(['case', 'drift_t'], sort=False):
        row = dict(case=case, block=int(gg['block'].iloc[0]), drift_t=dt, n=len(gg))
        for c in ('p_spa', 'p_rc'):
            p = gg[c].values
            row[f'{c}_rej05'] = float((p < 0.05).mean())
            row[f'{c}_rej10'] = float((p < 0.10).mean())
            row[f'{c}_median'] = float(np.median(p))
            row[f'{c}_ks_uniform_p'] = float(sst.kstest(p, 'uniform').pvalue) if dt == 0 else np.nan
        vs.append(row)
    vsum = pd.DataFrame(vs)
    # 尺寸校正功效：以真实型零假设下检验统计量的 90% 分位为临界值（p 在 B = 1,000 时于 0 处饱和，不能用 p 的分位）
    for c, st in (('p_spa', 'stat_spa'), ('p_rc', 'stat_rc')):
        crit = float(np.quantile(val.loc[val['case'] == 'real_null', st].values, 0.90))
        vsum[f'{c}_rej10_sizeadj'] = [float((val.loc[(val['case'] == r.case) & (val['drift_t'] == r.drift_t), st].values > crit).mean())
                                      if r.case in ('real_drift_H1', 'real_null') else np.nan for r in vsum.itertuples()]
        log(f'{st}_realnull_crit90', crit)
    log('stat_spa_observed', main_res['stat_spa'])
    log('stat_spa_observed_pct_in_realnull', float(100 * (val.loc[val['case'] == 'real_null', 'stat_spa'].values < main_res['stat_spa']).mean()))
    rn_ = val[val['case'] == 'real_null']
    hi = rn_['stat_spa'] >= LOG['stat_spa_realnull_crit90']
    log('realnull_argmax_ntrades_median_top10pct', float(rn_.loc[hi, 'argmax_t_ntrades'].median()))
    log('realnull_argmax_ntrades_median_rest', float(rn_.loc[~hi, 'argmax_t_ntrades'].median()))
    log('grid_ntrades_median', float(g['n_trades'].median()))
    log('stat_rc_observed', main_res['stat_rc'])
    log('stat_rc_observed_pct_in_realnull', float(100 * (val.loc[val['case'] == 'real_null', 'stat_rc'].values < main_res['stat_rc']).mean()))
    # 按零假设模拟校准实际 p：P_null(p ≤ p_obs)（有限样本过度拒绝时，名义 p 需要这样换算）
    for case in ('gauss_null_L63', 'real_null'):
        pv = val.loc[val['case'] == case, 'p_spa'].values
        log(f'calibrated_p_spa_{case}', float((pv <= main_res['p_spa_c']).mean()))
        pv = val.loc[val['case'] == case, 'p_rc'].values
        log(f'calibrated_p_rc_{case}', float((pv <= main_res['p_rc']).mean()))
    vsum.to_csv(OUT / 'D_spa_validation_summary.csv', index=False, float_format='%.4g')
    print(vsum.to_string())
    log('omega_H1', om_h1)

    # ------------------------------------------------------------------ 3. PBO
    pbo_rows = []
    pbo_main = None
    for key, X in [('arith', A_), ('dlogW', L_)]:
        for met in ('mean', 'sharpe'):
            r = cscv_pbo(X, S_CSCV, met)
            if key == 'arith' and met == 'mean':
                pbo_main = r
            pbo_rows.append(dict(series=key, metric=met, S=S_CSCV, n_comb=r['n_comb'], N=r['N'], pbo=r['pbo'],
                                 median_oos_rank_pct=r['median_oos_rank_pct'], p_oos_best_loss=r['p_oos_best_loss'],
                                 mean_is_best_ann_pct=(100 * 252 * r['mean_is_best'] if met == 'mean' else np.nan),
                                 mean_oos_best_ann_pct=(100 * 252 * r['mean_oos_best'] if met == 'mean' else np.nan),
                                 mean_is_best=r['mean_is_best'], mean_oos_best=r['mean_oos_best'],
                                 slope_oos_on_is=r['slope_oos_on_is'], most_selected=cols[r['best_is_mode']],
                                 most_selected_share=float((r['best'] == r['best_is_mode']).mean())))
    pbo = pd.DataFrame(pbo_rows)
    pbo.to_csv(OUT / 'D_pbo.csv', index=False, float_format='%.6g')
    print(pbo.to_string())

    # ------------------------------------------------------------------ 4. DSR
    dsr_rows = []
    for key, X in [('arith', A_), ('dlogW', L_)]:
        sr = X.mean(0) / X.std(0, ddof=1)
        vsr = float(np.var(sr, ddof=1))
        for N_use, nlab in [(N_nom, '网格名义规格数'), (N_act, '有交易规格数'), (N_dist, '交易序列不同的规格数')]:
            sr0 = expected_max_sr(vsr, N_use)
            for who, c in [('H1', h1c), ('grid_best_SR', int(sr.argmax()))]:
                x = X[:, c]
                g3 = float(sst.skew(x))
                g4 = float(sst.kurtosis(x, fisher=False))
                dsr_rows.append(dict(series=key, N=N_use, N_label=nlab, who=who, spec=cols[c], T=T, SR_daily=float(sr[c]),
                                     SR_ann=float(sr[c] * np.sqrt(252)), skew=g3, kurt=g4, var_SR_grid=vsr,
                                     SR0_daily=sr0, SR0_ann=sr0 * np.sqrt(252), DSR=psr(float(sr[c]), sr0, T, g3, g4),
                                     PSR0=psr(float(sr[c]), 0.0, T, g3, g4)))
    dsr = pd.DataFrame(dsr_rows)
    dsr.to_csv(OUT / 'D_dsr.csv', index=False, float_format='%.6g')
    print(dsr.to_string())

    # ------------------------------------------------------------------ 5. 安慰剂
    sig = data.signals
    sd = sig.index[(sig.index >= pd.Timestamp(START)) & (sig.index <= pd.Timestamp(END))]
    h1_trig = S._trigger_series(PRE['H1'], data).reindex(sd).fillna(False).values.astype(bool)
    elab = knowable_e30(data, sd).values
    h1_runs = runs_of(h1_trig)
    h1_e_share = float(elab[h1_trig].mean())
    log('placebo_h1_trig_freq', float(h1_trig.mean()))
    log('placebo_h1_runs', len(h1_runs))
    log('placebo_h1_e_share', h1_e_share)
    log('placebo_base_e_share', float(elab.mean()))
    rng = np.random.default_rng(SEED + 11)
    pl_rows = []
    h1_sum = pre_res['H1']['summary']
    for strat in (True, False):
        for i in range(N_PLACEBO):
            tr, relaxed = placebo_trigger(h1_trig, elab, rng, stratify=strat)
            ser = pd.Series(tr, index=sd)
            r = S.simulate(TK, S.Spec(f'PL{i}', trigger=ser, threshold=None), data, S.Cfg(check_identity=False))
            sm = r['summary']
            da, dg = excess_series(r['daily'])
            pl_rows.append(dict(stratified=strat, i=i, relaxed_runs=relaxed, trig_freq=float(tr.mean()),
                                e_share=float(elab[tr].mean()), n_runs=len(runs_of(tr)), n_trades=sm['n_trades'],
                                n_assigned=sm['n_assigned'], cum_excess_pct=sm['cum_excess_pct'], W_T=sm['W_T'],
                                sum_dlogW=float(dg.sum()), mean_d=float(da.mean()),
                                excess_pre_250408_pct=float(r['daily'].loc[r['daily']['date'] <= pd.Timestamp('2025-04-08'), 'excess'].iloc[-1]
                                                            / r['daily']['nav_hold'].iloc[0] * 100),
                                n_trades_on_eday=int(r['ledger']['open_date'].isin(
                                    pd.DatetimeIndex(data.earnings.astype('datetime64[ns]'))).sum()) if len(r['ledger']) else 0))
    pl = pd.DataFrame(pl_rows)
    pl.to_csv(OUT / 'D_placebo.csv', index=False, float_format='%.6g')
    pls = []
    for strat, gg in pl.groupby('stratified'):
        v = gg['cum_excess_pct'].values
        h = h1_sum['cum_excess_pct']
        pls.append(dict(stratified=strat, n=len(v), h1_cum_excess_pct=h,
                        h1_percentile=float(100 * ((v < h).mean() + 0.5 * (v == h).mean())),
                        median=float(np.median(v)), mean=float(v.mean()), p05=float(np.percentile(v, 5)),
                        p25=float(np.percentile(v, 25)), p75=float(np.percentile(v, 75)), p95=float(np.percentile(v, 95)),
                        share_pos=float((v > 0).mean()), median_trades=float(gg['n_trades'].median()),
                        median_W_T=float(gg['W_T'].median()),
                        e_share_mean=float(gg['e_share'].mean()), trig_freq_mean=float(gg['trig_freq'].mean()),
                        relaxed_runs_total=int(gg['relaxed_runs'].sum()),
                        h1_percentile_logW=float(100 * (gg['sum_dlogW'].values < np.log(h1_sum['W_T'])).mean())))
    pls = pd.DataFrame(pls)
    pls.to_csv(OUT / 'D_placebo_summary.csv', index=False, float_format='%.6g')
    gS = pl[pl.stratified]
    pl_pre_med, pl_post_med = float(gS['excess_pre_250408_pct'].median()), float((gS['cum_excess_pct'] - gS['excess_pre_250408_pct']).median())
    pxs = pd.Series(data.close, index=data.cal)
    px_2504, px_end = float(pxs[pd.Timestamp('2025-04-08')]), float(pxs[pd.Timestamp(END)])
    print(pls.to_string())

    # ------------------------------------------------------------------ 6. 滚动前推
    # 验证复合实现：单一规格经 CompositeChain 必须逐笔复现 simulate
    for k in ('H1', 'H3', 'H4'):
        rr = composite_sim(data, {y: PRE[k] for y in range(2020, 2027)}, START)
        a, b = rr['ledger'], pre_res[k]['ledger']
        assert len(a) == len(b) and (a['open_date'].values == b['open_date'].values).all() and \
            np.allclose(a['strike'].values, b['strike'].values), f'复合实现不能复现 {k}'
        assert abs(rr['summary']['cum_excess_pct'] - pre_res[k]['summary']['cum_excess_pct']) < 1e-9
    wf_rows, choice = [], {}
    for y in WF_YEARS:
        cut = pd.Timestamp(f'{y - 1}-12-31')
        ins = {}
        for k, r in pre_res.items():
            dd = r['daily']
            row = dd[dd['date'] <= cut].iloc[-1]
            ins[k] = float(row['excess'] / dd['nav_hold'].iloc[0] * 100)
        best = max(ins, key=ins.get)
        choice[y] = PRE[best]
        wf_rows.append(dict(year=y, **{f'is_{k}': v for k, v in ins.items()}, chosen=best))
    wf_start = str(data.cal[data.cal >= pd.Timestamp('2022-01-01')][0].date())
    wf = composite_sim(data, choice, wf_start)
    dW = wf['daily']
    V0w = dW['nav_hold'].iloc[0]
    fixed = {k: S.simulate(TK, PRE[k], data, S.Cfg(start=wf_start)) for k in PRE}
    for row in wf_rows:
        y = row['year']
        m = dW['date'].dt.year == y
        prev = dW[dW['date'] < pd.Timestamp(f'{y}-01-01')]
        x0 = prev['excess'].iloc[-1] if len(prev) else 0.0
        row['oos_year_excess_pct_V0'] = float((dW.loc[m, 'excess'].iloc[-1] - x0) / V0w * 100)
        row['oos_cum_excess_pct_V0'] = float(dW.loc[m, 'excess'].iloc[-1] / V0w * 100)
        row['oos_W_end'] = float(dW.loc[m, 'W'].iloc[-1])
        for k, r in fixed.items():
            dk = r['daily']
            pk = dk[dk['date'] < pd.Timestamp(f'{y}-01-01')]
            xk0 = pk['excess'].iloc[-1] if len(pk) else 0.0
            row[f'fixed_{k}_year_excess_pct_V0'] = float((dk.loc[dk['date'].dt.year == y, 'excess'].iloc[-1] - xk0) / V0w * 100)
        row['state_at_year_start'] = str(prev['state'].iloc[-1]) if len(prev) else 'HOLD(起点)'
    wf_tab = pd.DataFrame(wf_rows)
    wf_tab.to_csv(OUT / 'D_walkforward.csv', index=False, float_format='%.4f')
    wf['ledger'].to_csv(OUT / 'D_walkforward_ledger.csv', index=False, date_format='%Y-%m-%d', float_format='%.6f')
    wf_oos = float(wf['summary']['cum_excess_pct'])
    log('wf_start', wf_start)
    log('wf_oos_cum_excess_pct', wf_oos)
    log('wf_oos_W_T', float(wf['summary']['W_T']))
    log('wf_oos_p_boot', float(wf['summary']['p_boot_pos']))
    fixed_tot = {k: float(r['summary']['cum_excess_pct']) for k, r in fixed.items()}
    log('wf_fixed_from_start', fixed_tot)
    print(wf_tab.to_string())

    # ------------------------------------------------------------------ 7. 参数邻域
    nb_rows = []
    for pct in NB_PCT:
        for dte, (lo, hi) in NB_DTE.items():
            for x in NB_X:
                sp = S.Spec(f'pct{pct}|x{int(100 * x)}|{dte}d', threshold=pct, x=x, target_dte=dte, dte_lo=lo, dte_hi=hi)
                r = S.simulate(TK, sp, data, S.Cfg())
                sm = r['summary']
                sk = sm['skip']
                nb_rows.append(dict(pct=pct, x=x, dte=dte, window=f'[{lo},{hi}]', n_trades=sm['n_trades'],
                                    n_assigned=sm['n_assigned'], cum_excess_pct=sm['cum_excess_pct'], W_T=sm['W_T'],
                                    p_boot_pos=sm['p_boot_pos'], trig_days=sk['trig_days'], no_expiry=sk['no_expiry'],
                                    no_contract=sk['no_contract'], not_hold=sk['not_hold'],
                                    no_expiry_share=sk['no_expiry'] / max(sk['trig_days'] + sk['no_expiry'], 1),
                                    excess_pre_250408_pct=sm['cum_excess_pct'] - sm['excess_2025seg_pct'],
                                    excess_seg_250408_pct=sm['excess_2025seg_pct'],
                                    worst_open=r['ledger'].loc[r['ledger']['log_w'].idxmin(), 'open_date'].date(),
                                    worst_K=float(r['ledger'].loc[r['ledger']['log_w'].idxmin(), 'strike']),
                                    worst_logw=float(r['ledger']['log_w'].min()),
                                    end_state=sm['end_state']))
    nb = pd.DataFrame(nb_rows)
    ref = nb[nb.dte == 60].set_index(['pct', 'x'])['n_trades']
    nb['n_trades_vs_60d'] = [r.n_trades / ref.loc[(r.pct, r.x)] if ref.loc[(r.pct, r.x)] > 0 else np.nan for r in nb.itertuples()]
    ref_ne = nb[nb.dte == 60].set_index(['pct', 'x'])['no_expiry_share']
    nb['flag_tenor'] = [(r.dte != 60) and ((r.n_trades_vs_60d < 0.6) or (r.no_expiry_share - ref_ne.loc[(r.pct, r.x)] > 0.25))
                        for r in nb.itertuples()]
    nb.to_csv(OUT / 'D_neighborhood.csv', index=False, float_format='%.6g')
    nb_share = float((nb['cum_excess_pct'] > 0).mean())
    log('neighborhood_share_pos', nb_share)
    print(nb.to_string())

    # ------------------------------------------------------------------ 8. C3
    spa_p = main_res['p_spa_c']
    rc_p = main_res['p_rc']
    pbo_v = pbo_main['pbo']
    c3 = bool(spa_p < 0.10 and pbo_v < 0.5)
    log('C3_pass', c3)
    best_mean_spec = cols[main_res['best_mean_idx']]
    best_t_spec = cols[main_res['best_t_idx']]
    gi = g.set_index('spec')
    top = g[act].sort_values('mean_d', ascending=False).head(10)

    res = dict(N_nom=N_nom, N_act=N_act, N_dist=N_dist, T=T, spa=spa, main=main_res, val=vsum, om_h1=om_h1, pbo=pbo,
               dsr=dsr, pls=pls, pl=pl, wf_tab=wf_tab, wf=wf, wf_oos=wf_oos, fixed_tot=fixed_tot, nb=nb, nb_share=nb_share,
               c3=c3, best_mean_spec=best_mean_spec, best_t_spec=best_t_spec, g=g, gi=gi, top=top, h1_nm=h1_nm,
               h1_runs=h1_runs, h1_trig=h1_trig, elab=elab, h1_e_share=h1_e_share, pre_res=pre_res, wf_start=wf_start,
               g_b1=g_b1, r1=r1, r1l=r1l, cols=cols, pl_pre_med=pl_pre_med, pl_post_med=pl_post_med, px_2504=px_2504, px_end=px_end)
    write_report(res)
    json.dump({k: (v if not isinstance(v, (np.floating, np.integer)) else float(v)) for k, v in LOG.items()},
              open(OUT / 'D_log.json', 'w'), ensure_ascii=False, indent=1, default=str)
    print(f'done in {time.time() - t0:.0f}s')
    return res


def _f(v, nd=2, sign=True):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return '—'
    return f'{v:+.{nd}f}' if sign else f'{v:.{nd}f}'


def write_report(res):
    g, gi, spa, main, pbo, dsr, pls, nb = res['g'], res['gi'], res['spa'], res['main'], res['pbo'], res['dsr'], res['pls'], res['nb']
    val, wf_tab, wf = res['val'], res['wf_tab'], res['wf']
    h1 = res['h1_nm']
    act = g[g['in_tests']]
    rk_mean = act['mean_d'].rank(ascending=False)
    rk_cum = act['cum_excess_pct'].rank(ascending=False)
    rank_of = lambda nm: (int(rk_mean[act['spec'] == nm].iloc[0]), int(rk_cum[act['spec'] == nm].iloc[0]))  # noqa: E731
    sp = spa.set_index(['metric', 'block'])
    m63, m126 = sp.loc[('arith', BLOCK)], sp.loc[('arith', BLOCK_ALT)]
    l63, l126 = sp.loc[('dlogW', BLOCK)], sp.loc[('dlogW', BLOCK_ALT)]
    pb = pbo.set_index(['series', 'metric'])
    pm = pb.loc[('arith', 'mean')]
    ds = dsr.set_index(['series', 'N_label', 'who'])
    dH1 = ds.loc[('arith', '网格名义规格数', 'H1')]
    dB = ds.loc[('arith', '网格名义规格数', 'grid_best_SR')]
    ps = pls.set_index('stratified')
    pS, pU = ps.loc[True], ps.loc[False]
    vv = val.set_index(['case', 'drift_t'])
    g1, gn, rn = vv.loc[('gauss_null_L1', 0.0)], vv.loc[('gauss_null_L63', 0.0)], vv.loc[('real_null', 0.0)]
    g0 = vv.loc[('gauss_null_N1_L1', 0.0)]
    cal_r, cal_g = LOG['calibrated_p_spa_real_null'], LOG['calibrated_p_spa_gauss_null_L63']
    om = res['om_h1']
    T = res['T']
    ann_se = om / np.sqrt(T) * 252 * 100          # H1 列日均超额的标准误（年化 %/年，算术）
    best = res['best_mean_spec']
    bt = res['best_t_spec']
    h1r = rank_of(h1)
    pr = res['pre_res']
    wf_oos = res['wf_oos']
    fixed = res['fixed_tot']
    c3 = res['c3']
    L = []
    A = L.append
    A('# Phase B-2 任务 D：INTC 数据挖掘校正与稳健性（C3 + 诊断）')
    A('')
    A(f'日期 2026-09-27。全部结果来自已核查的顺序模拟器 `src/phaseB2/seqsim.py`（R0，规则按 `PREREGISTRATION.md` §3），脚本 `src/phaseB2/stats_intc.py`。'
      f'样本 {START} → {END}，逐日超额 T = {T} 个交易日。偏离见 `DEVIATIONS.md` D-D1…D-D10。')
    A('')
    A('## 1. 结论')
    A('')
    A(f'- **C3 {"通过" if c3 else "不通过"}**：在 B-1 全网格 {res["N_nom"]} 个规格上，Hansen SPA（consistent）p = **{main["p_spa_c"]:.3f}**，White RC p = **{main["p_rc"]:.3f}**'
      f'（门槛 0.10；平均块长 63，B = {B_SPA:,}）。PBO = {pm["pbo"]:.3f} < 0.5，但预注册要求两者同时满足。'
      f'加上任务 A 的 C1（H1 累计超额 {pr["H1"]["summary"]["cum_excess_pct"]:+.2f}% V0）与 C2（P = {pr["H1"]["summary"]["p_boot_pos"]:.3f}）不通过，'
      f'**INTC 未通过 B-2**，C4 的结果不会改变这一点。按 §7，"期权贵"过滤不能提高 INTC 的总回报。')
    assert not (pr['H1']['summary']['cum_excess_pct'] > 0), 'C1 状态与报告措辞不符'
    pmin = float(spa['p_spa_c'].min())
    A(f'- **{"换成最有利的设定，p 值仍不低于 0.10" if pmin >= 0.10 else "个别设定下 p < 0.10，结论对口径敏感"}**（所有变体中最小 SPA p = {pmin:.3f}）：Δlog W 口径（与"总回报"判据等价）块长 63/126 时 SPA p = {l63["p_spa_c"]:.3f} / {l126["p_spa_c"]:.3f}；'
      f'算术口径块长 126 时 p = {m126["p_spa_c"]:.3f}。&noearn 改回 B-1 的事后财报日：p = {sp.loc[("arith_b1noearn", BLOCK), "p_spa_c"]:.3f}（算术）/ '
      f'{sp.loc[("dlogW_b1noearn", BLOCK), "p_spa_c"]:.3f}（Δlog W）。'
      + (f'合成检验还显示，在本设定（N = 460、T = {T}、块长 63）下 SPA 的名义 p 值**偏小**：真实数据型零假设下，名义 10% 的检验实际拒绝率为 {100 * rn["p_spa_rej10"]:.0f}%，'
         f'高斯零均值噪声下为 {100 * gn["p_spa_rej10"]:.0f}%。按零假设模拟校准后，实际 p 相当于 {cal_r:.2f}（真实型）/ {cal_g:.2f}（高斯）。所以真实 p 值只会更大，不会更小。'
         if rn['p_spa_rej10'] > 0.13 else f'真实数据型零假设下名义 10% 的检验拒绝率为 {100 * rn["p_spa_rej10"]:.0f}%。'))
    A(f'- **即使策略真有优势，这段样本也几乎测不出来**：H1 日超额均值的标准误相当于 **±{ann_se:.0f}%/年**（算术，年化）。在 H1 上注入漂移，'
      f't = 2 / 3 / 4（约 {2 * ann_se:.0f} / {3 * ann_se:.0f} / {4 * ann_se:.0f}%/年）时，全网格 SPA 在尺寸校正后的 10% 水平检出率分别为 '
      f'{100 * vv.loc[("real_drift_H1", 2.0), "p_spa_rej10_sizeadj"]:.0f}% / {100 * vv.loc[("real_drift_H1", 3.0), "p_spa_rej10_sizeadj"]:.0f}% / {100 * vv.loc[("real_drift_H1", 4.0), "p_spa_rej10_sizeadj"]:.0f}%。'
      f'不做 studentize 的 RC 功效较高（{100 * vv.loc[("real_drift_H1", 2.0), "p_rc_rej10_sizeadj"]:.0f}% / {100 * vv.loc[("real_drift_H1", 3.0), "p_rc_rej10_sizeadj"]:.0f}% / '
      f'{100 * vv.loc[("real_drift_H1", 4.0), "p_rc_rej10_sizeadj"]:.0f}%），而实际 RC p = {main["p_rc"]:.3f}，其统计量位于真实型零假设分布的第 {LOG["stat_rc_observed_pct_in_realnull"]:.0f} 百分位。'
      f'这里"不显著"的意思是：一条 6.6 年的 INTC 路径分辨不了每年几个百分点的优势，并不说明这个优势等于 0。')
    A(f'- **通缩 Sharpe**：H1 的 DSR = {dH1["DSR"]:.3f}（日 SR {dH1["SR_daily"]:+.4f}，年化 {dH1["SR_ann"]:+.2f}；通缩门槛年化 {dH1["SR0_ann"]:.2f}）。'
      f'网格 Sharpe 最高的规格（{dB["spec"]}，年化 {dB["SR_ann"]:+.2f}）DSR = {dB["DSR"]:.3f}。两者都远低于 0.95。')
    A(f'- **安慰剂**：H1 在"财报窗口占比匹配"的 1,000 组随机触发中位于第 **{pS["h1_percentile"]:.1f}** 百分位。随机触发的中位超额是 **{pS["median"]:+.1f}% V0**，'
      f'其中超额为正的只占 {100 * pS["share_pos"]:.1f}%。也就是说，随机择时、但财报窗口占比与 H1 相同（{100 * pS["e_share_mean"]:.0f}%）地卖 60 天 10% 虚值 call，'
      f'中位结果是跑输持有 {abs(pS["median"]):.0f}% V0。'
      f'不分层的随机触发中位是 {pU["median"]:+.1f}%，H1 位于第 {pU["h1_percentile"]:.1f} 百分位。IV 信号比随机择时少亏，但仍然跑输持有；'
      f'H1 相对安慰剂的这部分优势没有经过网格校正（网格校正见 SPA）。')
    A(f'- **滚动前推（样本外）**：从 {res["wf_start"]} 起，每年初在 H1–H4 中按此前累计超额选最优，拼接后的样本外累计超额为 **{wf_oos:+.2f}% V0**'
      f'（同期固定 H1 {fixed["H1"]:+.2f}%，H2 {fixed["H2"]:+.2f}%，H3 {fixed["H3"]:+.2f}%，H4 {fixed["H4"]:+.2f}%）。')
    A(f'- **参数邻域**：H1 周围 27 格中只有 **{int((nb.cum_excess_pct > 0).sum())}/27（{100 * res["nb_share"]:.0f}%）** 的超额 > 0，H1 本格为 {pr["H1"]["summary"]["cum_excess_pct"]:+.2f}%。')
    A('')
    A('## 2. 网格（C3 的检验对象）')
    A('')
    A(f'B-1 `trigger_defs()` 共 {len(g.definition.unique())} 个定义：uncond、pct252≥70/80/90、ivrv21/ivrv63≥1.0/1.2/1.5、vrp≥0.05/0.10/0.15、skew≥0/0.02/0.05、term≤0，'
      f'6 个 AND 组合，以及以上 23 个定义各自的 &noearn 版本。乘以 x ∈ {{8,10,12,15,20}}%，再乘以期限 {{30,60}}，共 **N = {res["N_nom"]}** 个规格，全部至少有 1 笔交易'
      f'（{res["N_act"]} 个）。按"开仓日 + 行权价"去重后有 {res["N_dist"]} 组不同的交易序列。'
      f'每个规格的交易笔数中位 {act.n_trades.median():.0f}（{act.n_trades.min()}–{act.n_trades.max()}）。'
      f'网格中累计超额 > 0 的规格占 {100 * (act.cum_excess_pct > 0).mean():.1f}%，日均算术超额 > 0 的占 {100 * (act.mean_d > 0).mean():.1f}%，'
      f'累计超额中位 {act.cum_excess_pct.median():+.1f}% V0。H1 在 {len(act)} 个规格中按日均超额排第 {h1r[0]}，按累计超额排第 {h1r[1]}。')
    A('')
    A('日均超额前 10（算术口径；SPA 的"最优"）：')
    A('')
    A('| 规格 | 笔数 | 累计超额 %V0 | 日均超额 ×252 (%/年) | 日超额 Sharpe（年化） | Σ Δlog W |')
    A('|---|---|---|---|---|---|')
    for r in res['top'].itertuples():
        A(f'| {r.spec} | {r.n_trades} | {r.cum_excess_pct:+.1f} | {100 * 252 * r.mean_d:+.2f} | {r.sharpe_d * np.sqrt(252):+.2f} | {r.sum_dlogW:+.3f} |')
    A('')
    A(f'口径：d = r_slice − r_hold（日收益差，任务定义），另报 Δlog W = Δlog(NAV_slice/NAV_hold)，满足 Σ Δlog W > 0 ⇔ 累计超额 > 0（C1 判据）。'
      f'两种口径差一个方差项：Σd ≈ ΣΔlog W + ½Σ(r_s² − r_h²)。slice 的波动低于持有，所以算术口径系统性偏低。'
      f'H1 的 Σd = {float(res["g"].set_index("spec").loc[h1, "mean_d"]) * T:+.3f}，ΣΔlog W = {float(res["g"].set_index("spec").loc[h1, "sum_dlogW"]):+.3f}。'
      f'因此两种口径都报告。两者在 C3 上都不通过（见 §3）。')
    A('')
    A('## 3. C3a：SPA 与 Reality Check')
    A('')
    A('| 序列 | 块长 | N | SPA p (consistent) | SPA p (lower) | SPA p (upper) | RC p | 最大 t | 最大 t 的规格 | 均值最大的规格（%/年） |')
    A('|---|---|---|---|---|---|---|---|---|---|')
    for r in spa.itertuples():
        A(f'| {r.desc} | {r.block} | {r.N} | **{r.p_spa_c:.3f}** | {r.p_spa_l:.3f} | {r.p_spa_u:.3f} | {r.p_rc:.3f} | {r.best_t:.2f} | {r.best_t_spec} | {r.best_mean_spec}（{r.best_mean_ann_pct:+.1f}） |')
    A('')
    A(f'H0: max_k E[d_k] ≤ 0。Politis–Romano 平稳 bootstrap（循环，几何块长），B = {B_SPA:,}，所有规格共用同一批重抽样。'
      f'ω_k² 取 √T·d̄* 的 bootstrap 方差；consistent 版的重新居中阈值为 −√(2 log log T) = {-np.sqrt(2 * np.log(np.log(T))):.2f}。'
      f'SPA 与 RC 的结论一致（都不拒绝）。只检验 H1 一个规格（N = 1，不做多重校正）时：算术 t = {res["r1"]["best_t"]:+.2f}，p = {res["r1"]["p_spa_c"]:.3f}；'
      f'Δlog W 口径 t = {res["r1l"]["best_t"]:+.2f}，p = {res["r1l"]["p_spa_c"]:.3f}。')
    A('')
    A('### 实现验证（合成数据；每组内每次都重新生成数据并重做 SPA，B = 1,000）')
    A('')
    A('| 情形 | 次数 | SPA 拒绝率 @5% | SPA 拒绝率 @10% | SPA p 中位 | KS 均匀性 p | RC 拒绝率 @10% | RC p 中位 | 尺寸校正后检出率 @10%（SPA / RC） |')
    A('|---|---|---|---|---|---|---|---|---|')
    cn = {'gauss_null_N1_L63': '【本设定·单列】iid 高斯零均值，N = 1，块长 63', 'gauss_null_N1_L1': '【实现】iid 高斯零均值，N = 1，块长 1', 'gauss_null_L1': '【实现】高斯一因子零均值（N=460, ρ=0.5），块长 1', 'gauss_drift_L1': '【实现】同上，一列注入漂移，块长 1',
          'gauss_null_L63': '【本设定】高斯一因子零均值，块长 63', 'real_null': '【本设定】真实数据型零假设（网格 d 去均值后平稳重抽），块长 63',
          'real_drift_H1': '【功效】真实型 + H1 列注入漂移，块长 63'}
    for (case, dt), r in vv.iterrows():
        lab = cn[case] + ((f'，t = {dt:.0f}（≈ {dt * ann_se:.0f}%/年）' if case == 'real_drift_H1' else f'，t = {dt:.0f}') if dt > 0 else '')
        A(f'| {lab} | {int(r["n"])} | {100 * r["p_spa_rej05"]:.1f}% | {100 * r["p_spa_rej10"]:.1f}% | {r["p_spa_median"]:.3f} | '
          f'{_f(r["p_spa_ks_uniform_p"], 3, False)} | {100 * r["p_rc_rej10"]:.1f}% | {r["p_rc_median"]:.3f} | '
          + (f'{100 * r["p_spa_rej10_sizeadj"]:.0f}% / {100 * r["p_rc_rej10_sizeadj"]:.0f}%' if np.isfinite(r['p_spa_rej10_sizeadj']) else '—') + ' |')
    A('')
    uni_ok = abs(g0['p_spa_rej10'] - 0.10) < 3 * np.sqrt(0.09 / g0['n']) and abs(g1['p_spa_rej10'] - 0.10) < 0.03
    d5 = vv.loc[('gauss_drift_L1', 5.0)]
    A(f'读法：(1) **{"实现正确" if uni_ok else "实现需复查"}**：iid 高斯零均值噪声配 iid 数据的正确块长（1）。N = 1 时，名义 5% / 10% 的检验实际拒绝率为 '
      f'{100 * g0["p_spa_rej05"]:.1f}% / {100 * g0["p_spa_rej10"]:.1f}%（{int(g0["n"])} 次）；N = 460（ρ = 0.5）时为 {100 * g1["p_spa_rej05"]:.1f}% / {100 * g1["p_spa_rej10"]:.1f}%'
      f'（{int(g1["n"])} 次，抽样误差约 ±{100 * np.sqrt(0.09 / g1["n"]):.1f} pp）。'
      f'KS 检验不适合这里：零假设下 p 在 1 处有质量（全部 t ≤ 0 时统计量为 0），所以以拒绝率为准；次数的调整见 DEVIATIONS D-D4。'
      f'注入 t = 5 的漂移后，p 中位 {d5["p_spa_median"]:.4f}，10% 水平检出率 {100 * d5["p_spa_rej10"]:.0f}%。'
      f'(2) **本设定下的有限样本偏差**：块长 63 时，单列（N = 1）的拒绝率为 {100 * vv.loc[("gauss_null_N1_L63", 0.0), "p_spa_rej10"]:.1f}%；'
      f'460 列时，高斯零均值下名义 10% 的拒绝率为 {100 * gn["p_spa_rej10"]:.0f}%（RC {100 * gn["p_rc_rej10"]:.0f}%）。'
      f'这与以下机制一致：T = {T}、块长 63 时每列只有约 {T / BLOCK:.0f} 个块，逐列长期方差 ω̂ 的估计噪声大；在 460 列里取 max，会偏向 ω̂ 被低估的列。'
      f'换成真实网格 d 的结构（厚尾，H1 日超额峰度 {dH1["kurt"]:.0f}；少数几笔行权主导路径；某些重抽样路径恰好没抽到大额亏损段）时，拒绝率为 {100 * rn["p_spa_rej10"]:.0f}%（RC {100 * rn["p_rc_rej10"]:.0f}%）。'
      f'因此在本设定下，名义 p 只会偏向"显著"。实际 p = {main["p_spa_c"]:.3f}，按零假设模拟校准后相当于 {cal_r:.2f}（真实型）/ {cal_g:.2f}（高斯），不显著的结论是稳的。'
      f'(3) **功效很低**：H1 列 ω = {om:.4f}，日均超额的标准误约为 {ann_se:.0f}%/年。表中"尺寸校正后检出率"以真实型零假设下 SPA 统计量（max t）的 90% 分位'
      f'（{LOG["stat_spa_realnull_crit90"]:.2f}；RC 用其统计量的 90% 分位）为临界值，扣除了过度拒绝的部分。'
      f'实际统计量 {LOG["stat_spa_observed"]:.2f} 位于真实型零假设分布的第 {LOG["stat_spa_observed_pct_in_realnull"]:.0f} 百分位（RC 第 {LOG["stat_rc_observed_pct_in_realnull"]:.0f} 百分位）。'
      f'SPA 尺寸校正后功效低于 RC，原因是零分布右尾由交易很少的规格造成：真实型零假设下 max t 落在最高 10% 的那些重抽样里，取到 max 的规格交易笔数中位为 '
      f'{LOG["realnull_argmax_ntrades_median_top10pct"]:.0f}，其余重抽样为 {LOG["realnull_argmax_ntrades_median_rest"]:.0f}，网格中位为 {LOG["grid_ntrades_median"]:.0f}'
      '（这类规格 ω̂ 小，studentize 后 t 容易很大）。')
    A('')
    A('## 4. C3b：CSCV 过拟合概率')
    A('')
    A('| 序列 | 绩效指标 | PBO | 样本内最优在样本外的排名中位（分位） | 样本外为负的比例 | 样本内最优均值 | 样本外均值 | 样本外对样本内的斜率 | 最常被选中（占比） |')
    A('|---|---|---|---|---|---|---|---|---|')
    for r in pbo.itertuples():
        unit = (lambda v: f'{100 * 252 * v:+.2f}%/年') if r.metric == 'mean' else (lambda v: f'{v * np.sqrt(252):+.2f}（年化 SR）')
        A(f'| {"d 算术" if r.series == "arith" else "Δlog W"} | {"超额均值" if r.metric == "mean" else "超额 Sharpe"} | **{r.pbo:.3f}** | {r.median_oos_rank_pct:.2f} | '
          f'{100 * r.p_oos_best_loss:.1f}% | {unit(r.mean_is_best)} | {unit(r.mean_oos_best)} | {r.slope_oos_on_is:+.2f} | {r.most_selected}（{100 * r.most_selected_share:.0f}%） |')
    A('')
    A(f'S = {S_CSCV} 个连续时间块（每块约 {T // S_CSCV} 日），全部 C(16,8) = 12,870 种切分。PBO < 0.5 只说明网格内的相对排名在两半样本之间有持续性：'
      f'样本内最优最常是 {pm["most_selected"]}（{100 * pm["most_selected_share"]:.0f}% 的切分），在样本外的排名中位位于第 {100 * pm["median_oos_rank_pct"]:.0f} 百分位。'
      f'但它不说明被选出的规格能赚钱：样本内最优在样本外的超额均值为 {100 * 252 * pm["mean_oos_best"]:+.2f}%/年'
      f'（样本内 {100 * 252 * pm["mean_is_best"]:+.2f}%/年），{100 * pm["p_oos_best_loss"]:.0f}% 的切分里样本外为负，样本外对样本内的回归斜率为 {pm["slope_oos_on_is"]:+.2f}'
      f'{"（样本内越好、样本外越差）" if pm["slope_oos_on_is"] < 0 else ""}。')
    A('')
    A('## 5. 通缩 Sharpe')
    A('')
    A('| 序列 | N | 对象 | 规格 | 日 SR | 年化 SR | 偏度 | 峰度 | 网格 SR 方差 | 通缩门槛 SR₀（年化） | DSR | PSR(0) |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for r in dsr[~((dsr.N_label == '有交易规格数') & (res['N_act'] == res['N_nom']))].itertuples():
        A(f'| {"d 算术" if r.series == "arith" else "Δlog W"} | {r.N}（{r.N_label}） | {r.who} | {r.spec} | {r.SR_daily:+.4f} | {r.SR_ann:+.2f} | {r.skew:+.2f} | {r.kurt:.1f} | '
          f'{r.var_SR_grid:.2e} | {r.SR0_ann:.2f} | **{r.DSR:.3f}** | {r.PSR0:.3f} |')
    A('')
    A('DSR = Φ((SR − SR₀)√(T−1) / √(1 − γ₃SR + (γ₄−1)/4·SR²))，SR₀ = √V[SR]·((1−γ)Φ⁻¹(1−1/N) + γΦ⁻¹(1−1/(Ne)))。主口径是 H1 的偏度和峰度，另列网格最优规格。'
      f'N 取名义规格数（{res["N_nom"]}，全部有交易）和去重规格数（{res["N_dist"]}）时，结论相同。')
    A('')
    A('## 6. 安慰剂：IV 信号，还是只是在财报窗口卖')
    A('')
    runs = res['h1_runs']
    A(f'H1 触发（pct252 ≥ 80）在样本内 {len(res["h1_trig"])} 个信号日中占 {100 * res["h1_trig"].mean():.1f}%，共 {len(runs)} 段（段长 1–{max(l for _, l in runs)} 日，'
      f'中位 {int(np.median([l for _, l in runs]))}）。触发日中 {100 * res["h1_e_share"]:.1f}% 落在 30 日财报窗口内（实时可知口径），全样本基准为 {100 * res["elab"].mean():.1f}%。'
      '分层安慰剂把 H1 的每一段随机挪到别处：段长不变，段内财报窗口日数不变，段与段不相邻；合约、R0 等其余规则与 H1 完全相同。')
    A('')
    A('| 安慰剂 | 组数 | 触发频率 | 财报窗口占比 | 中位笔数 | 超额中位 %V0 | 5% | 25% | 75% | 95% | 超额 > 0 占比 | H1（' + f'{pS["h1_cum_excess_pct"]:+.2f}%）分位' + ' | H1 分位（Σ Δlog W） |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for strat, r in ps.iterrows():
        A(f'| {"分层（匹配财报窗口占比）" if strat else "不分层（只匹配频率与段长）"} | {int(r["n"])} | {100 * r["trig_freq_mean"]:.1f}% | {100 * r["e_share_mean"]:.1f}% | {r["median_trades"]:.0f} | '
          f'**{r["median"]:+.1f}** | {r["p05"]:+.1f} | {r["p25"]:+.1f} | {r["p75"]:+.1f} | {r["p95"]:+.1f} | {100 * r["share_pos"]:.1f}% | **{r["h1_percentile"]:.1f}** | {r["h1_percentile_logW"]:.1f} |')
    A('')
    A(f'读法：只按"财报窗口 + 同样频率"随机卖 call，中位{"跑输" if pS["median"] < 0 else "跑赢"}持有 {abs(pS["median"]):.0f}% V0。'
      f'分层安慰剂在 2025-04-08 前的超额中位为 {res["pl_pre_med"]:+.1f}% V0，此后为 {res["pl_post_med"]:+.1f}% V0；同期 INTC 收盘从 {res["px_2504"]:.2f} 涨到 {res["px_end"]:.2f}，'
      f'随机开仓一再被行权，R0 又等不到回落。'
      f'H1 排在安慰剂分布的第 {pS["h1_percentile"]:.0f} 百分位，说明 IV 分位信号在这条路径上比随机择时少亏，但 H1 仍然跑输持有 {abs(pr["H1"]["summary"]["cum_excess_pct"]):.0f}% V0，'
      f'而这个百分位还没有做 {res["N_nom"]} 规格的多重比较校正。把财报窗口占比从 {100 * pU["e_share_mean"]:.0f}% 提高到 {100 * pS["e_share_mean"]:.0f}%，'
      f'安慰剂中位只变了 {pS["median"] - pU["median"]:+.1f} pp，仍是 {pS["median"]:+.0f}% V0。所以"在财报窗口卖"本身不能把结果扳正。'
      f'分层放置中无法精确匹配、只能取最接近位置的段合计 {int(pS["relaxed_runs_total"])} 次（1,000 组 × {len(runs)} 段）。')
    A('')
    A('## 7. 滚动前推（样本外）')
    A('')
    A('| 年 | 年初样本内累计超额 %V0：H1 / H2 / H3 / H4 | 选中 | 年初状态 | 样本外当年超额 %V0′ | 样本外累计 %V0′ | 固定 H1 当年 | 固定 H2 当年 | 固定 H3 当年 | 固定 H4 当年 |')
    A('|---|---|---|---|---|---|---|---|---|---|')
    for r in wf_tab.itertuples():
        A(f'| {r.year} | {r.is_H1:+.1f} / {r.is_H2:+.1f} / {r.is_H3:+.1f} / {r.is_H4:+.1f} | **{r.chosen}** | {r.state_at_year_start} | {r.oos_year_excess_pct_V0:+.2f} | {r.oos_cum_excess_pct_V0:+.2f} | '
          f'{r.fixed_H1_year_excess_pct_V0:+.2f} | {r.fixed_H2_year_excess_pct_V0:+.2f} | {r.fixed_H3_year_excess_pct_V0:+.2f} | {r.fixed_H4_year_excess_pct_V0:+.2f} |')
    A('')
    wfs = wf['summary']
    A(f'V0′ = {res["wf_start"]} 的 slice 价值（样本外从此日起重新开始，slice = 持有）。样本外合计 {wfs["n_trades"]} 笔，被行权 {wfs["n_assigned"]} 笔，'
      f'末日 W = {wfs["W_T"]:.3f}，末日状态 {wfs["end_state"]}，交易块 bootstrap P(累计 > 0) = {wfs["p_boot_pos"]:.3f}。'
      f'年初若有未平仓 call 或 R0 等待，按原合约（K、到期日）了结，新开仓用当年选中的规格（实现：按年拼接开仓候选与触发序列；'
      f'已验证单一规格经此路径可逐笔复现 H1、H3、H4）。逐笔见 `D_walkforward_ledger.csv`。')
    ch = wf_tab['chosen'].tolist()
    best_fixed = max(fixed, key=fixed.get)
    A('')
    A(f'读法：各年选中的依次是 {" / ".join(ch)}。事后看全程最好的是 {best_fixed}（{fixed[best_fixed]:+.1f}%），它只在 {ch.count(best_fixed)} 年被选中。'
      f'样本外合计 {wf_oos:+.2f}% V0′（W = {wfs["W_T"]:.3f}）'
      + ('，和 0 没有区别。也就是说，在四个预注册规格里"按过去表现挑"，不能事前挑出事后赚钱的那个。' if 0.2 < wfs['p_boot_pos'] < 0.8
         else f'，交易块 bootstrap P = {wfs["p_boot_pos"]:.3f}。'))
    A('')
    A('## 8. 参数邻域（H1 = pct 80 / x 10% / 60d）')
    A('')
    A('单元格 = 累计超额 %V0（笔数）；† = 期限不可得导致交易骤减（笔数 < 同 pct、x 的 60d 格的 60%，或"链上无该期限到期日"的触发日占比比 60d 格高 25 pp 以上）。')
    A('')
    for dte, (lo, hi) in NB_DTE.items():
        A(f'**期限 {dte}d（窗口 [{lo},{hi}]）**')
        A('')
        A('| pct \\ x | 8% | 10% | 12% | 无到期日的触发日占比 |')
        A('|---|---|---|---|---|')
        for pct in NB_PCT:
            cells = []
            ne_share = []
            for x in NB_X:
                r = nb[(nb.pct == pct) & (nb.dte == dte) & (np.isclose(nb.x, x))].iloc[0]
                mark = '†' if r.flag_tenor else ''
                bold = '**' if (pct == 80 and dte == 60 and np.isclose(x, 0.10)) else ''
                cells.append(f'{bold}{r.cum_excess_pct:+.1f}{bold}（{r.n_trades}）{mark}')
                ne_share.append(r.no_expiry_share)
            A(f'| {pct} | ' + ' | '.join(cells) + f' | {100 * np.mean(ne_share):.0f}% |')
        A('')
    A(f'27 格中超额 > 0 的有 {int((nb.cum_excess_pct > 0).sum())} 格（{100 * res["nb_share"]:.0f}%）；带 † 的有 {int(nb.flag_tenor.sum())} 格。'
      f'分期限看，超额 > 0 的格数：45d {int((nb[nb.dte == 45].cum_excess_pct > 0).sum())}/9，60d {int((nb[nb.dte == 60].cum_excess_pct > 0).sum())}/9，'
      f'75d {int((nb[nb.dte == 75].cum_excess_pct > 0).sum())}/9；在带 † 的格子里是 {int((nb[nb.flag_tenor].cum_excess_pct > 0).sum())}/{int(nb.flag_tenor.sum())}，'
      f'不带 † 的是 {int((nb[~nb.flag_tenor].cum_excess_pct > 0).sum())}/{int((~nb.flag_tenor).sum())}。')
    A('')
    A('按期限拆成 2025-04-08 前后两段（%V0，9 格均值）；另列每格最差一笔的开仓日与 log W：')
    A('')
    A('| 期限 | 2025-04-08 前 | 2025-04-08 → 末 | 全期 | 最差一笔（众数开仓日，log W 均值） |')
    A('|---|---|---|---|---|')
    for dte in NB_DTE:
        q = nb[nb.dte == dte]
        A(f'| {dte}d | {q.excess_pre_250408_pct.mean():+.1f} | {q.excess_seg_250408_pct.mean():+.1f} | {q.cum_excess_pct.mean():+.1f} | '
          f'{pd.Series(q.worst_open.astype(str)).mode().iloc[0]}（{q.worst_logw.mean():+.3f}） |')
    A('')
    pre_m = nb.groupby('dte').excess_pre_250408_pct.mean()
    seg_m = nb.groupby('dte').excess_seg_250408_pct.mean()
    ne75 = float(nb[nb.dte == 75].no_expiry_share.mean())
    if (pre_m.max() - pre_m.min()) < 0.5 * (seg_m.max() - seg_m.min()):
        A(f'读法：三个期限在 2025-04-08 之前的超额相近（均值差 {pre_m.max() - pre_m.min():.0f} pp），差别集中在之后的上涨段（均值差 {seg_m.max() - seg_m.min():.0f} pp），'
          '而且由最后一笔被行权交易的开仓时点决定（期限窗口不同，可选的到期日不同）。这是路径上的时点差异，不说明某个期限的信号更好。')
    else:
        A(f'读法：2025-04-08 前各期限均值差 {pre_m.max() - pre_m.min():.0f} pp，之后差 {seg_m.max() - seg_m.min():.0f} pp。')
    A(f'75d 窗口 [63,90] 在 {100 * ne75:.0f}% 的触发日链上没有合格到期日（60d 为 {100 * float(nb[nb.dte == 60].no_expiry_share.mean()):.0f}%），实际上是另一种、更稀疏的开仓节奏。')
    A('')
    A('## 9. C3 判定')
    A('')
    A(f'| 条件 | 值 | 门槛 | 结果 |')
    A('|---|---|---|---|')
    A(f'| SPA p（consistent，算术 d，块长 63） | {main["p_spa_c"]:.3f} | < 0.10 | {"通过" if main["p_spa_c"] < 0.10 else "**不通过**"} |')
    A(f'| （参考）White RC p | {main["p_rc"]:.3f} | < 0.10 | {"通过" if main["p_rc"] < 0.10 else "不通过"} |')
    A(f'| PBO（S = 16，超额均值） | {pm["pbo"]:.3f} | < 0.5 | {"通过" if pm["pbo"] < 0.5 else "**不通过**"} |')
    A(f'| **C3** | | 两者同时满足 | **{"通过" if c3 else "不通过"}** |')
    A('')
    A('## 10. 局限')
    A('')
    A('- 只有一条路径、6.6 年、约 20 笔交易/规格：检验功效低（见 §3），所以"不显著"不能读成"证明无效"。但在预注册标准下，这就是不通过。')
    A('- 利率仍用 yfinance ^IRX 代替 FRED DTB3（A-D1）。任务 A 已表明 ±50 bp 不改变 H1 判定；网格内所有规格使用同一利率，SPA/PBO 比较的是规格之间的差异。')
    A('- 盯市：没有链上报价时按 BS(iv30) 估值，会给逐日 d 加入噪声（抬高方差、降低 t 值）。这对已平仓交易的累计超额没有影响；对 SPA，只影响 t 值的大小。')
    A('')
    A('中间文件：`D_grid_specs.csv`（460 规格汇总）、`D_grid_daily_d_arith.csv.gz` / `D_grid_daily_dlogW.csv.gz`（逐日超额矩阵）、`D_spa_rc.csv`、`D_spa_validation.csv` / `D_spa_validation_summary.csv`、'
      '`D_pbo.csv`、`D_dsr.csv`、`D_placebo.csv` / `D_placebo_summary.csv`、`D_walkforward.csv` / `D_walkforward_ledger.csv`、`D_neighborhood.csv`、`D_log.json`。')
    (OUT / 'D_stats_intc.md').write_text('\n'.join(L) + '\n', encoding='utf-8')


DEV_BEGIN = '<!-- 任务 D 开始（由 src/phaseB2/stats_intc.py 生成，重跑时整段替换） -->'
DEV_END = '<!-- 任务 D 结束 -->'


def write_deviations():
    """由已写出的 D_* 输出生成 DEVIATIONS.md 的任务 D 段（幂等：标记之间整段替换）。"""
    spa = pd.read_csv(OUT / 'D_spa_rc.csv').set_index(['metric', 'block'])
    lg = json.loads((OUT / 'D_log.json').read_text())
    pls = pd.read_csv(OUT / 'D_placebo_summary.csv').set_index('stratified')
    vs = pd.read_csv(OUT / 'D_spa_validation_summary.csv').set_index(['case', 'drift_t'])
    g = pd.read_csv(OUT / 'D_grid_specs.csv')
    data = S.load_data(TK)
    sig = data.signals
    sd = sig.index[(sig.index >= pd.Timestamp(START)) & (sig.index <= pd.Timestamp(END))]
    kn = knowable_e30(data, sd)
    dis = int((kn.values != sig.loc[sd, 'earnings_in_30d'].astype(bool).values).sum())
    p = lambda m, b=BLOCK: spa.loc[(m, b), 'p_spa_c']  # noqa: E731
    g1 = vs.loc[('gauss_null_L1', 0.0)]
    rows = [
        ('D-D1', 'C3 网格 = `trigger_defs()` 全部定义（含 &noearn）',
         '&noearn 的 `earnings_in_30d` 改为实时可知版：`seqsim.knowable_next_earnings`（AMC 当日算在前方）距 t ≤ 30 个日历日',
         'B-1 `signals_daily.earnings_in_30d` 用事后确认的财报日（build_signals 自述"轻微前视"），违背无前视铁律',
         f'样本内 {len(sd)} 个信号日中 {dis} 天分类不同；SPA p（算术，块长 63）{p("arith"):.3f}，改回 B-1 原口径为 {p("arith_b1noearn"):.3f}；'
         f'Δlog W 口径 {p("dlogW"):.3f} → {p("dlogW_b1noearn"):.3f}。判定不变'),
        ('D-D2', '网格规格数 N', f'N = {g.definition.nunique()} 个定义 × 5 × 2 = {len(g)}（23 个基础定义，含 uncond 与 6 个 AND 组合，各加 &noearn），'
         f'全部有交易；按"开仓日 + 行权价"去重后 {lg["grid_N_distinct_trade_sets"]} 组',
         '预注册 §0 的"约 325"是 B-1 的相关组合数；C3 的定义是 trigger_defs 全部 × x × 期限', 'DSR 用 N = 460，取 457 时结论相同'),
        ('D-D3', 'SPA/RC 的逐日损失差', '主口径 d = r_slice − r_hold（任务定义）；另报 Δlog W = Δlog(NAV_slice/NAV_hold)',
         '预注册未规定；Σ Δlog W > 0 ⇔ C1 的累计超额 > 0。算术口径多一个方差项，对波动较低的 slice 系统性不利',
         f'Δlog W 口径 SPA p = {p("dlogW"):.3f}（块长 63）/ {p("dlogW", BLOCK_ALT):.3f}（块长 126），仍 ≥ 0.10'),
        ('D-D4', 'SPA 实现', f'ω_k² 取同一批平稳 bootstrap 的 √T·d̄* 方差（Hansen 2005 允许），p = P(T* ≥ T)，B = {B_SPA:,}，同一批重抽样用于全部规格。'
         f'合成验证"实现检验"组（iid 高斯、N = 460、块长 1）由 300 次增至 {int(g1["n"])} 次，并加一组 N = 1',
         '该组 300 次与 1,000 次的前两次运行（同一种子）得到名义 10% 拒绝率 15.0% / 13.2%；临时诊断用 4 个种子（含该种子）各 400 次，得到 7.5%–15.0%，合并 10.9%；'
         '种子之间的差异大于二项误差的预期。所以扩大次数来确定尺寸。种子不变（SEED + 1），但新增的 N = 1 组排在前面，所以这 3,000 次是新的抽样序列，并不包含前两次运行的样本',
         f'最终 {int(g1["n"])} 次：名义 5% / 10% 的实际拒绝率为 {100 * g1["p_spa_rej05"]:.1f}% / {100 * g1["p_spa_rej10"]:.1f}%。不影响任何判定（实际 p = {p("arith"):.3f}，远离门槛）'),
        ('D-D5', 'CSCV', 'S = 16 个连续块（`np.array_split`，每块 104–105 日），全部 12,870 种切分；460 个规格全部参与。Sharpe 版中，样本内方差为 0 的规格'
         '（首笔交易前 d ≡ 0）绩效记为 0', '预注册未规定', '无'),
        ('D-D6', '通缩 Sharpe', 'SR 用逐日 d（不年化）；V[SR] = 460 个规格日 SR 的样本方差；偏度与峰度取 H1（另列网格 SR 最高的规格）；T = 1,668',
         '按任务要求', '无'),
        ('D-D7', '安慰剂"匹配财报窗口占比（分层）"',
         '财报窗口 = 实时可知的 30 日内财报（同 D-D1）。逐段分层：H1 的每一段触发（连续信号日）随机移到别处，段长与段内财报窗口日数都与原段相同，'
         f'段与段不相邻；找不到精确位置时取最接近的（1,000 组 × {int(lg["placebo_h1_runs"])} 段中共 {int(pls.loc[True, "relaxed_runs_total"])} 次）。另报不分层版本作对照',
         '预注册未规定分层单位；逐段匹配能同时保证频率、段长分布与占比', '无'),
        ('D-D8', '滚动前推', f'样本外从 {lg["wf_start"]} 重新起算（slice = 持有）；年初按全样本模拟在上年末的累计超额选规格（因果，只用此前数据）；'
         '实现为按年拼接开仓候选与触发序列（H3 的财报过滤并入触发，开仓条件全为 AND，因此等价），并验证了单一规格走此路径可逐笔复现 H1、H3、H4',
         'seqsim 一次只接受一个规格；不修改已核查的模拟器', '无'),
        ('D-D9', '参数邻域', '期限窗口按任务：45:[33,60]、60:[48,75]、75:[63,90]。"交易数骤减"定义为：笔数 < 同 pct、x 的 60d 格的 60%，'
         '或"链上无该期限到期日"的触发日占比（分母 = 样本内全部触发信号日）比 60d 格高 25 pp 以上', '预注册未定义"骤减"', '无'),
        ('D-D10', '现金按 DTB3 计息', '沿用 A-D1（yfinance ^IRX）', '同 A-D1', '网格内全部规格使用同一利率序列'),
    ]
    L = [DEV_BEGIN, '', '## 任务 D（INTC 数据挖掘校正与稳健性，`src/phaseB2/stats_intc.py`，2026-09-27）', '',
         '| 编号 | 预注册 / 任务要求 | 实际做法 | 原因 | 对结论的影响 |', '|---|---|---|---|---|']
    L += [f'| {a} | {b} | {c} | {d} | {e} |' for a, b, c, d, e in rows]
    L += ['', DEV_END]
    f = OUT / 'DEVIATIONS.md'
    txt = f.read_text(encoding='utf-8')
    if DEV_BEGIN in txt:
        txt = txt[:txt.index(DEV_BEGIN)].rstrip('\n') + '\n'
    f.write_text(txt.rstrip('\n') + '\n\n' + '\n'.join(L) + '\n', encoding='utf-8')


if __name__ == '__main__':
    if '--deviations-only' in sys.argv:
        write_deviations()
    else:
        main()
        write_deviations()
