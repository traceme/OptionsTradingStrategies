#!/usr/bin/env python3
"""
用真实 bid 历史检验"只在高估时卖备兑 call"的门控（第 3 步）。对象：INTC、LITE（有 DoltHub 真实报价）。
NBIS、CBRS 没有期权报价历史，也构造不了门控，只给 Phase A 口径的纯价格参考（第 5 节）。

一、起点与结果（沿用 B-1：src/phaseB/backtest_conditional.py，不改原脚本，这里独立重算并与 B1_detail.csv 逐行对账）
  * 起点 = premium_panel_dolthub.csv 中 strike 非空、illiquid=0、spot_flag=0、bid>0、到期可观测的 (名字, 交易日, x, 30/60d) 行。
  * K = strike_adj；S_t = 复权收盘；e = ≤expiry 的最后交易日；权利金 = bid/spot（premium_bid_pct）。
  * 到期超额（每股，占 S_t）= 权利金 − (S_e − K)^+ / S_t。另给统一定义的净额版：权利金·e^{rT} − 0.01/spot − (S_e − K)^+/S_t。
  * R1 一年期超额 = 权利金 + (K/S_e − 1)·S_{e+252}/S_t（被行权后到期按收盘买回，计到到期后 252 日）；未被行权为权利金。
    e+252 超出样本记 NaN；另给截尾版（终点截到 2026-09-25，标"截尾"）。
  * 被行权 = S_e ≥ K。

二、门控（build_gate.py 输出 gate_daily.csv，t 日只用 t 之前 filed 的财报）
  主门控 gate_ps；次要 gate_pb、gate_ps_and_pb（INTC）、gate_pe（LITE）。

三、统一定义的 μ*（每个历史起点，只用 t 及之前的数据）
  * S_T = S·e^{J}·exp((μ − σ²/2)T + σ√T Z)；T = DTE/365；到期前有财报反应日才乘 e^{J}。
  * J 的经验分布 = t 之前该股全部财报的两日对数收益（事件日前一收盘 → 事件日后一收盘）。
    用两日收益是因为 earnings_dates.csv 的 BMO/AMC 标签对 LITE 不可靠（29 次 BMO 中 11 次次日波动更大）。
    是否跨财报：反应日（BMO 当日、AMC 次日）落在 (t, e]。
  * σ_P = 剔除财报事件日与次日后 RV20 与 RV63 的平均（年化 √252）；敏感性用面板的 ATM IV（iv_atm）。
  * r = t 日 3 月国债利率（data/aux/dtb3_daily.csv，%/100）；费用 0.01 美元/股。
  * 期望超额 E[excess](μ)/S = bid/S·e^{rT} − 0.01/spot − E_P[(S_T − K)^+]/S；μ* 使其为 0（二分，区间 [−3, 3]）。
  * μ 情景：(1) r + β·5%，β = 两年周收益对 SPY 回归，截到 [0.8, 2.0]；
            (2) (1) − ln(1+g)·ln2/1，g = 当日 P/S 高估幅度（g_ps）；(3) 同 (2) 但 H = 2/12 年；(4) 过去 252 日年化对数收益。
  * "更划算" = μ* > μ(2) 且 bid ≥ 0.05、(ask − bid)/mid ≤ 15%、25 ≤ DTE ≤ 70。容量闸门要 OI，面板没有，历史上无法检验。

四、比较与统计
  * 子集（每个 名字 × x × 期限）：全部日、门控开启、门控关闭、门控且 μ*>μ(2)（含流动性过滤）、门控且 μ*>μ(1)、
    流动性过滤后的全部日（前者的对照）、门控且 μ*>μ(2) 不加价差过滤（敏感性）、次要门控。
  * 规则回放（每个名字一条序列）：门控开启且通过"更划算"的合约里，每日选年化 bid 收益率最高的（并列取 μ(2) 下被行权概率低的）；
    对照 1：同一集合里选 μ(2) 下期望超额最高的；对照 2：不设门控、不设 μ* 条件，每天选年化收益率最高的流动合约。
  * 非重叠起点：按日期顺序贪心取，下一笔起点必须晚于上一笔的到期日（一次只持有一张，像真实卖方）。
    主估计 = 从第一个合格日开始的这条链；另报把起点顺延 0–19 个合格日得到的链均值区间（相位敏感性）和逐日均值（与 B-1 可比）。
  * 置信区间：对非重叠起点按日历块自助法（2000 次）：到期超额用季度块，R1 一年期超额用年度块（结果窗口约一年，季度块会偏窄）。
    "子集 − 全部日"的差用同一批块联合重抽样。
  * 非重叠起点少于 30 的格子标"样本不足"。

五、NBIS、CBRS 纯价格参考（Phase A 口径，src/phaseA_B_breach_reentry.py）
  权利金 = BS(RV63)、r=q=0；K = S(1+x)；T = 21/42 个交易日；上市后 60 个交易日起；无门控（原因见 gate_feasibility.csv）。

输出（research/cc_overvalued/gate/）：bt_detail.csv、bt_cells.csv、bt_replay.csv、bt_replay_chains.csv、bt_yearly.csv、
  bt_mustar.csv、bt_period_split.csv、bt_b1_check.csv、bt_priceonly_nbis_cbrs.csv、bt_run_log.txt
"""
import numpy as np
import pandas as pd
from pathlib import Path
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'cc_overvalued' / 'gate'
B1 = ROOT / 'research' / 'phaseB'

TICKERS = ['INTC', 'LITE']
XS = [0.08, 0.10, 0.12, 0.15, 0.20]
DTES = [30, 60]
HORIZON = 252
FEE = 0.01
BID_MIN = 0.05
SPREAD_MAX = 0.15
DTE_MIN, DTE_MAX = 25, 70
ERP = 0.05
BETA_LO, BETA_HI = 0.8, 2.0
G_H_BASE = 1.0
G_H_USER = 2.0 / 12.0
N_BOOT = 2000
SEED = 20260928
MIN_NONOVL = 30
N_PHASE = 20
MU_LO, MU_HI = -3.0, 3.0

close = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
CAL = close.index
LAST = CAL[-1]
LOG = []


def log(s=''):
    print(s)
    LOG.append(str(s))


# ------------------------------------------------------------------ 1. 事实输入：财报、σ_P、β、r
def earnings_events(tk):
    e = pd.read_csv(DATA / 'earnings_dates.csv', parse_dates=['date'])
    e = e[(e.ticker == tk)].sort_values('date')
    rows = []
    for r in e.itertuples(index=False):
        i = CAL.searchsorted(r.date)                 # 事件日（或其后第一个交易日）
        if i >= len(CAL):
            continue
        on_day = CAL[i] == r.date
        react = i if (r.timing == 'BMO' and on_day) else (i + 1 if on_day else i)
        rows.append(dict(date=r.date, timing=r.timing, i_evt=i if on_day else i - 1, i_react=react))
    return pd.DataFrame(rows)


def two_day_jumps(tk, ev):
    """每个事件的两日对数收益：close(事件日前一日) → close(事件日后一日)。AMC 与 BMO 都被覆盖。"""
    c = np.log(close[tk].values)
    j = []
    for r in ev.itertuples(index=False):
        a, b = r.i_evt - 1, r.i_evt + 1
        if a < 0 or b >= len(CAL) or np.isnan(c[a]) or np.isnan(c[b]):
            j.append(np.nan)
        else:
            j.append(c[b] - c[a])
    ev = ev.copy()
    ev['J'] = j
    ev['known_from'] = [CAL[min(r.i_evt + 1, len(CAL) - 1)] for r in ev.itertuples(index=False)]   # 该跳空在此日收盘后才可用
    return ev


def sigma_p(tk, ev):
    c = close[tk]
    lr = np.log(c).diff()
    mask = pd.Series(False, index=CAL)
    for r in ev.itertuples(index=False):
        for k in (r.i_evt, r.i_evt + 1):
            if 0 <= k < len(CAL):
                mask.iloc[k] = True
    x = lr.where(~mask)
    rv20 = x.rolling(20, min_periods=10).std() * np.sqrt(252)
    rv63 = x.rolling(63, min_periods=40).std() * np.sqrt(252)
    return ((rv20 + rv63) / 2.0).rename('sigma_p'), rv20, rv63


def beta_series(tk):
    w = close[[tk, 'SPY']].resample('W-FRI').last()
    r = np.log(w).diff()
    cov = r[tk].rolling(104, min_periods=104).cov(r['SPY'])
    var = r['SPY'].rolling(104, min_periods=104).var()
    b = (cov / var).clip(BETA_LO, BETA_HI).dropna()
    return b


def rate_series():
    r = pd.read_csv(DATA / 'aux' / 'dtb3_daily.csv', parse_dates=['date']).set_index('date')['rate_pct'] / 100.0
    return r.reindex(CAL).ffill()


# ------------------------------------------------------------------ 2. 起点与已实现结果
def load_panel():
    p = pd.read_csv(DATA / 'options' / 'premium_panel_dolthub.csv', parse_dates=['date', 'expiry'])
    p = p[p.ticker.isin(TICKERS)]
    ok = p.strike.notna() & (p.illiquid == 0) & (p.spot_flag == 0) & (p.bid > 0) & (p.expiry <= LAST)
    return p[ok].reset_index(drop=True)


def outcomes(p):
    frames = []
    rates = rate_series()
    for tk in TICKERS:
        pt = p[p.ticker == tk].reset_index(drop=True)
        c = close[tk]
        cv = c.values.astype(float)
        n = len(cv)
        i = CAL.get_indexer(pt.date)
        assert (i >= 0).all()
        e = np.searchsorted(CAL.values, pt.expiry.values, side='right') - 1
        assert (e > i).all()
        S = cv[i]
        K = pt.strike_adj.values.astype(float)
        Se = cv[e]
        E = e + HORIZON
        has_end = E <= n - 1
        SE = np.where(has_end, cv[np.minimum(E, n - 1)], np.nan)
        SEc = cv[np.minimum(E, n - 1)]
        prem = pt.premium_bid_pct.values
        T = pt.dte.values / 365.0
        r = rates.values[i]
        call_e = np.maximum(Se - K, 0.0) / S
        o = pt[['ticker', 'date', 'x', 'target_dte', 'expiry', 'dte', 'strike', 'strike_adj', 'spot', 'close_adj',
                'bid', 'ask', 'mid', 'spread_pct', 'premium_bid_pct', 'iv', 'iv_atm', 'earnings_in_window']].copy()
        o['i'] = i
        o['e'] = e
        o['S'] = S
        o['K_over_S'] = K / S
        o['r'] = r
        o['assigned'] = (Se >= K).astype(float)
        o['exc_exp'] = prem - call_e
        o['exc_exp_net'] = prem * np.exp(r * T) - FEE / pt.spot.values - call_e
        rel1 = np.where(Se >= K, (K / Se - 1.0) * SE / S, 0.0)
        rel1c = np.where(Se >= K, (K / Se - 1.0) * SEc / S, 0.0)
        o['has_end'] = has_end
        o['tot_R1'] = np.where(has_end, prem + rel1, np.nan)
        o['tot_R1_cens'] = prem + rel1c
        o['ann_yield'] = prem * 365.0 / pt.dte.values
        o['liq'] = (pt.bid >= BID_MIN) & (pt.spread_pct <= SPREAD_MAX)
        o['dte_ok'] = (pt.dte >= DTE_MIN) & (pt.dte <= DTE_MAX)
        frames.append(o)
    return pd.concat(frames, ignore_index=True)


def b1_check(d):
    b = pd.read_csv(B1 / 'B1_detail.csv', parse_dates=['date'], usecols=['ticker', 'date', 'x', 'target_dte', 'assigned',
                                                                           'tot_R1_bid', 'tot_R1_bid_cens', 'has_end'])
    b = b[b.ticker.isin(TICKERS)]
    m = d.merge(b, on=['ticker', 'date', 'x', 'target_dte'], how='outer', suffixes=('', '_b1'), indicator=True)
    both = m[m._merge == 'both']
    rows = [dict(item='行数 本脚本 / B1 / 共同', value=f'{len(d)} / {len(b)} / {len(both)}'),
            dict(item='被行权不一致行数', value=int((both.assigned != both.assigned_b1).sum())),
            dict(item='R1 一年期超额 最大绝对差', value=float((both.tot_R1 - both.tot_R1_bid).abs().max())),
            dict(item='R1 截尾 最大绝对差', value=float((both.tot_R1_cens - both.tot_R1_bid_cens).abs().max())),
            dict(item='完整终点标记不一致行数', value=int((both.has_end != both.has_end_b1).sum()))]
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 3. 模型：E_P[(S_T−K)^+]、μ*
def attach_model(d):
    parts = []
    rng_note = []
    for tk in TICKERS:
        q = d[d.ticker == tk].copy()
        ev = two_day_jumps(tk, earnings_events(tk))
        sp, rv20, rv63 = sigma_p(tk, ev)
        q['sigma_p'] = sp.values[q.i.values]
        q['rv20_ex'] = rv20.values[q.i.values]
        q['rv63_ex'] = rv63.values[q.i.values]
        b = beta_series(tk)
        bd = b.reindex(CAL, method='ffill')             # 周五标签，t 日取最近一个已结束的周
        q['beta'] = bd.values[q.i.values]
        cv = close[tk].values
        q['mu4'] = np.where(q.i.values >= 252, np.log(cv[q.i.values] / cv[np.maximum(q.i.values - 252, 0)]), np.nan)
        # 跨财报：反应日 ∈ (t, e]
        react = ev.i_react.values
        q['n_earn'] = [int(((react > a) & (react <= b_)).sum()) for a, b_ in zip(q.i.values, q.e.values)]
        # J 样本：t 日收盘时已知（known_from ≤ t）的历史两日跳空
        evk = ev.dropna(subset=['J'])
        kf = CAL.get_indexer(evk.known_from)
        q['n_J'] = [int((kf <= a).sum()) for a in q.i.values]
        parts.append((q, evk.J.values, kf))
        rng_note.append(f'{tk}: 财报事件 {len(ev)} 次，可用两日跳空 {len(evk)} 次；起点处可用 J 样本数 最少 {q.n_J.min()}、中位 {int(q.n_J.median())}；'
                        f'跨 2 次财报的起点 {int((q.n_earn >= 2).sum())} 行')
    for s in rng_note:
        log(s)
    out = []
    for q, Jall, kf in parts:
        q = q.copy()
        Lmax = len(Jall)
        n = len(q)
        J = np.zeros((n, Lmax))
        W = np.zeros((n, Lmax))
        for r_i, (a, ne) in enumerate(zip(q.i.values, q.n_earn.values)):
            if ne >= 1:
                ok = kf <= a
                k = ok.sum()
                if k < 4:
                    raise RuntimeError('历史财报样本不足 4 次，需要 IV 隐含或同业池（本检验的 INTC/LITE 起点不应出现）')
                J[r_i, :k] = Jall[ok]
                W[r_i, :k] = 1.0 / k
            else:
                W[r_i, 0] = 1.0
        assert (q.n_earn <= 1).all(), '出现跨两次财报的起点，需要卷积处理'
        k = q.K_over_S.values[:, None]
        T = (q.dte.values / 365.0)[:, None]
        base = q.premium_bid_pct.values * np.exp(q.r.values * q.dte.values / 365.0) - FEE / q.spot.values

        def ecall(mu, sig):
            sig = sig[:, None]
            mu = mu[:, None]
            st = sig * np.sqrt(T)
            d1 = (J - np.log(k) + (mu + 0.5 * sig ** 2) * T) / st
            d2 = d1 - st
            c = np.exp(J + mu * T) * norm.cdf(d1) - k * norm.cdf(d2)
            p = norm.cdf(d2)
            return (c * W).sum(1), (p * W).sum(1)

        def solve(sig):
            lo = np.full(n, MU_LO)
            hi = np.full(n, MU_HI)
            f_lo = base - ecall(lo, sig)[0]
            f_hi = base - ecall(hi, sig)[0]
            for _ in range(60):
                mid = 0.5 * (lo + hi)
                f = base - ecall(mid, sig)[0]
                pos = f > 0
                lo = np.where(pos, mid, lo)
                hi = np.where(pos, hi, mid)
            ms = 0.5 * (lo + hi)
            ms = np.where(f_lo <= 0, -np.inf, ms)          # 漂移再低也不划算
            ms = np.where(f_hi > 0, np.inf, ms)            # 漂移再高也划算
            return ms

        sig = q.sigma_p.values
        q['mu1'] = q.r + q.beta * ERP
        q['g'] = q.g_ps
        q['mu2'] = q.mu1 - np.log1p(q.g.clip(lower=-0.99)) * np.log(2) / G_H_BASE
        q['mu3'] = q.mu1 - np.log1p(q.g.clip(lower=-0.99)) * np.log(2) / G_H_USER
        q['mu2_g15'] = q.mu1 - np.log(1.15) * np.log(2) / G_H_BASE      # 敏感性：g 取用户给的下限 15%（当前执行口径）
        good = np.isfinite(sig) & np.isfinite(q.mu1.values)
        q['mu_star'] = np.where(good, solve(np.where(good, sig, 0.5)), np.nan)
        ivs = q.iv_atm.values
        good_iv = np.isfinite(ivs) & (ivs > 0)
        q['mu_star_iv'] = np.where(good_iv, solve(np.where(good_iv, ivs, 0.5)), np.nan)
        for s in ['mu1', 'mu2', 'mu3', 'mu4']:
            mu = q[s].values
            okm = good & np.isfinite(mu)
            c, pr = ecall(np.where(okm, mu, 0.0), np.where(good, sig, 0.5))
            q[f'Eexc_{s}'] = np.where(okm, base - c, np.nan)
            q[f'Passign_{s}'] = np.where(okm, pr, np.nan)
        out.append(q)
    return pd.concat(out, ignore_index=True)


# ------------------------------------------------------------------ 4. 非重叠链与块自助法
def chain_idx(dates_i, e_i, skip=0):
    """dates_i 升序的起点交易日下标，e_i 对应到期下标。返回链成员位置。"""
    n = len(dates_i)
    if n <= skip:
        return np.array([], dtype=int)
    nxt = np.searchsorted(dates_i, e_i, side='right')
    sel = []
    j = skip
    while j < n:
        sel.append(j)
        j = nxt[j]
    return np.array(sel, dtype=int)


def qblock(dates):
    return dates.dt.year.values * 4 + (dates.dt.month.values - 1) // 3


def yblock(dates):
    return dates.dt.year.values


def boot_mean(v, blk, rng):
    ok = ~np.isnan(v)
    v, blk = v[ok], blk[ok]
    if len(v) < 2:
        return np.nan, np.nan
    ub, inv = np.unique(blk, return_inverse=True)
    s = np.bincount(inv, weights=v, minlength=len(ub))
    c = np.bincount(inv, minlength=len(ub)).astype(float)
    idx = rng.integers(0, len(ub), size=(N_BOOT, len(ub)))
    with np.errstate(invalid='ignore', divide='ignore'):
        m = s[idx].sum(1) / c[idx].sum(1)
    m = m[np.isfinite(m)]
    return np.percentile(m, 2.5), np.percentile(m, 97.5)


def boot_diff(va, ba, vb, bb, rng):
    oka, okb = ~np.isnan(va), ~np.isnan(vb)
    va, ba, vb, bb = va[oka], ba[oka], vb[okb], bb[okb]
    if len(va) < 2 or len(vb) < 2:
        return np.nan, np.nan, np.nan
    ub = np.unique(np.concatenate([ba, bb]))
    ia, ib = np.searchsorted(ub, ba), np.searchsorted(ub, bb)
    sa = np.bincount(ia, weights=va, minlength=len(ub)); ca = np.bincount(ia, minlength=len(ub)).astype(float)
    sb = np.bincount(ib, weights=vb, minlength=len(ub)); cb = np.bincount(ib, minlength=len(ub)).astype(float)
    idx = rng.integers(0, len(ub), size=(N_BOOT, len(ub)))
    with np.errstate(invalid='ignore', divide='ignore'):
        dm = sa[idx].sum(1) / ca[idx].sum(1) - sb[idx].sum(1) / cb[idx].sum(1)
    dm = dm[np.isfinite(dm)]
    return va.mean() - vb.mean(), np.percentile(dm, 2.5), np.percentile(dm, 97.5)


METRICS = [('exc_exp', qblock), ('tot_R1', yblock), ('tot_R1_cens', yblock)]


def chain_stats(sub, base_chain, rng, label):
    """sub：一条序列的候选起点（每个日期至多一行，按日期排序）。base_chain：同名同格子"全部日"的链（DataFrame）用于差值。"""
    sub = sub.sort_values('date').reset_index(drop=True)
    r = dict(subset=label, n_days=len(sub))
    if not len(sub):
        return r, sub.iloc[:0]
    di, ei = sub.i.values, sub.e.values
    ch = sub.iloc[chain_idx(di, ei)]
    r['n_nonovl_exp'] = int(ch.exc_exp.notna().sum())
    r['n_nonovl_R1'] = int(ch.tot_R1.notna().sum())
    r['first_start'] = ch.date.min().date() if len(ch) else None
    r['last_start'] = ch.date.max().date() if len(ch) else None
    r['P_assign'] = ch.assigned.mean()
    r['E_prem'] = ch.premium_bid_pct.mean()
    for m, bf in METRICS:
        v = ch[m].values.astype(float)
        r[f'E_{m}'] = np.nanmean(v) if np.isfinite(v).any() else np.nan
        lo, hi = boot_mean(v, bf(ch.date), rng)
        r[f'lo_{m}'], r[f'hi_{m}'] = lo, hi
        r[f'daily_{m}'] = sub[m].mean()
        if base_chain is not None and len(base_chain):
            dm, dlo, dhi = boot_diff(v, bf(ch.date), base_chain[m].values.astype(float), bf(base_chain.date), rng)
            r[f'diff_{m}'], r[f'diff_lo_{m}'], r[f'diff_hi_{m}'] = dm, dlo, dhi
        # 相位敏感性
        vals = []
        for k in range(min(N_PHASE, len(sub))):
            c2 = sub.iloc[chain_idx(di, ei, skip=k)]
            if c2[m].notna().any():
                vals.append(c2[m].mean())
        r[f'phase_min_{m}'] = min(vals) if vals else np.nan
        r[f'phase_max_{m}'] = max(vals) if vals else np.nan
    r['daily_P_assign'] = sub.assigned.mean()
    for c in ['Eexc_mu1', 'Eexc_mu2', 'Eexc_mu4', 'Passign_mu2', 'mu_star', 'mu2']:
        if c in ch:
            v = ch[c].replace([np.inf, -np.inf], np.nan)
            r[f'mean_{c}'] = v.mean()
    r['flag_exp'] = '样本不足' if r['n_nonovl_exp'] < MIN_NONOVL else ''
    r['flag_R1'] = '样本不足' if r['n_nonovl_R1'] < MIN_NONOVL else ''
    return r, ch


def subsets(g, tk):
    gate = g.gate_ps == 1
    liq = g.liq & g.dte_ok
    m2 = g.mu_star > g.mu2
    m1 = g.mu_star > g.mu1
    s = {'全部日': np.ones(len(g), bool),
         '门控开启': gate,
         '门控关闭': g.gate_ps == 0,
         '全部日+流动性': liq,
         '门控+μ*>μ2': gate & m2 & liq,
         '门控+μ*>μ1': gate & m1 & liq,
         '门控+μ*>μ2(不限价差)': gate & m2 & (g.bid >= BID_MIN) & g.dte_ok,
         '门控+μ*(IV)>μ2': gate & (g.mu_star_iv > g.mu2) & liq,
         '门控+μ*>μ2(g=15%)': gate & (g.mu_star > g.mu2_g15) & liq}
    if tk == 'INTC':
        s['次要:P/B 门控'] = g.gate_pb == 1
        s['次要:P/S 且 P/B'] = g.gate_ps_and_pb == 1
    else:
        s['次要:P/E 门控'] = g.gate_pe == 1
    return {k: np.asarray(v, bool) for k, v in s.items()}


def run_cells(d, rng):
    rows, chains = [], []
    for tk in TICKERS:
        for x in XS:
            for dte in DTES:
                g = d[(d.ticker == tk) & (d.x == x) & (d.target_dte == dte)].sort_values('date').reset_index(drop=True)
                ss = subsets(g, tk)
                _, base_ch = chain_stats(g, None, rng, '全部日')
                for name, msk in ss.items():
                    r, ch = chain_stats(g[msk], None if name == '全部日' else base_ch, rng, name)
                    r.update(ticker=tk, x=x, target_dte=dte)
                    rows.append(r)
                    chains.append(ch.assign(subset=name))
    return pd.DataFrame(rows), pd.concat(chains, ignore_index=True)


def pick(df, key, tie):
    df = df.sort_values(['date', key, tie], ascending=[True, False, True])
    return df.drop_duplicates('date', keep='first')


def run_replay(d, rng):
    rows, chains = [], []
    for tk in TICKERS:
        g = d[d.ticker == tk]
        cand = g[(g.gate_ps == 1) & (g.mu_star > g.mu2) & g.liq & g.dte_ok]
        seq = {'规则：门控+更划算，选年化收益率最高': pick(cand, 'ann_yield', 'Passign_mu2'),
               '对照1：门控+更划算，选 μ2 期望超额最高': pick(cand, 'Eexc_mu2', 'Passign_mu2'),
               '对照2：无门控，每日选年化收益率最高': pick(g[g.liq & g.dte_ok], 'ann_yield', 'Passign_mu2'),
               '对照3：门控开启，每日选年化收益率最高（不看 μ*）': pick(g[(g.gate_ps == 1) & g.liq & g.dte_ok], 'ann_yield', 'Passign_mu2'),
               '敏感性：规则，但 μ2 的 g 取 15%': pick(g[(g.gate_ps == 1) & (g.mu_star > g.mu2_g15) & g.liq & g.dte_ok], 'ann_yield', 'Passign_mu2')}
        _, base_ch = chain_stats(seq['对照2：无门控，每日选年化收益率最高'], None, rng, 'base')
        for name, s in seq.items():
            r, ch = chain_stats(s, None if name.startswith('对照2') else base_ch, rng, name)
            r.update(ticker=tk)
            if len(ch):
                r['mix_x'] = ','.join(f'{k:.2f}:{v}' for k, v in ch.x.value_counts().sort_index().items())
                r['mix_dte'] = ','.join(f'{k}:{v}' for k, v in ch.target_dte.value_counts().sort_index().items())
                r['earn_share'] = (ch.n_earn > 0).mean()
            rows.append(r)
            chains.append(ch.assign(subset=name))
    return pd.DataFrame(rows), pd.concat(chains, ignore_index=True)


def yearly(d, chains_cells, chains_rep):
    rows = []
    keep = ['全部日', '门控开启', '门控+μ*>μ2']
    for tk in TICKERS:
        for x in XS:
            for dte in DTES:
                g = d[(d.ticker == tk) & (d.x == x) & (d.target_dte == dte)]
                ss = subsets(g.reset_index(drop=True), tk)
                gg = g.reset_index(drop=True)
                for name in keep:
                    sub = gg[ss[name]]
                    chn = chains_cells[(chains_cells.ticker == tk) & (chains_cells.x == x) &
                                       (chains_cells.target_dte == dte) & (chains_cells.subset == name)]
                    for y, q in sub.groupby(sub.date.dt.year):
                        cy = chn[chn.date.dt.year == y]
                        rows.append(dict(ticker=tk, x=x, target_dte=dte, subset=name, year=y, n_days=len(q),
                                         n_chain=len(cy), P_assign=q.assigned.mean(), E_exc_exp=q.exc_exp.mean(),
                                         E_tot_R1=q.tot_R1.mean(), n_R1=int(q.tot_R1.notna().sum()),
                                         E_tot_R1_cens=q.tot_R1_cens.mean(),
                                         chain_E_exc_exp=cy.exc_exp.mean() if len(cy) else np.nan,
                                         chain_E_tot_R1=cy.tot_R1.mean() if len(cy) else np.nan))
        for name in chains_rep.subset.unique():
            cy_all = chains_rep[(chains_rep.ticker == tk) & (chains_rep.subset == name)]
            for y, q in cy_all.groupby(cy_all.date.dt.year):
                rows.append(dict(ticker=tk, x=np.nan, target_dte=np.nan, subset=name, year=y, n_days=np.nan,
                                 n_chain=len(q), P_assign=q.assigned.mean(), E_exc_exp=np.nan, E_tot_R1=np.nan,
                                 n_R1=int(q.tot_R1.notna().sum()), E_tot_R1_cens=q.tot_R1_cens.mean(),
                                 chain_E_exc_exp=q.exc_exp.mean(), chain_E_tot_R1=q.tot_R1.mean()))
    return pd.DataFrame(rows)


def mustar_table(d):
    rows = []
    for (tk, x, dte), g in d.groupby(['ticker', 'x', 'target_dte']):
        for lab, m in [('全部日', np.ones(len(g), bool)), ('门控开启', (g.gate_ps == 1).values)]:
            q = g[m]
            if not len(q):
                continue
            ms = q.mu_star.replace([np.inf, -np.inf], np.nan)
            rows.append(dict(ticker=tk, x=x, target_dte=dte, subset=lab, n=len(q),
                             mu_star_median=ms.median(), mu1_median=q.mu1.median(), mu2_median=q.mu2.median(),
                             mu3_median=q.mu3.median(), mu4_median=q.mu4.median(), g_median=q.g.median(),
                             sigma_p_median=q.sigma_p.median(), iv_atm_median=q.iv_atm.median(),
                             share_mu_star_gt_mu1=(q.mu_star > q.mu1).mean(), share_mu_star_gt_mu2=(q.mu_star > q.mu2).mean(),
                             share_mu_star_gt_mu3=(q.mu_star > q.mu3).mean(), share_mu_star_gt_mu4=(q.mu_star > q.mu4).mean(),
                             share_mu_star_gt_mu2_g15=(q.mu_star > q.mu2_g15).mean(),
                             share_liq=(q.liq & q.dte_ok).mean(),
                             share_pass_rule=((q.mu_star > q.mu2) & q.liq & q.dte_ok).mean(),
                             share_mu_star_iv_gt_mu2=(q.mu_star_iv > q.mu2).mean(),
                             mean_Eexc_mu2_model=q.Eexc_mu2.mean(), mean_exc_exp_realized=q.exc_exp.mean(),
                             mean_Passign_mu2_model=q.Passign_mu2.mean(), P_assign_realized=q.assigned.mean(),
                             mean_Eexc_mu4_model=q.Eexc_mu4.mean(), mean_Passign_mu4_model=q.Passign_mu4.mean()))
    return pd.DataFrame(rows)


def period_split(d):
    """逐日起点（重叠，只作描述）：2019 至 2024 与 2025 至 2026 两段，门控开/关，是否跨财报。"""
    rows = []
    d = d.assign(period=np.where(d.date.dt.year >= 2025, '2025-2026', '2019-2024'))
    for (tk, x, dte, per, gt), g in d.groupby(['ticker', 'x', 'target_dte', 'period', 'gate_ps']):
        for lab, m in [('全部', np.ones(len(g), bool)), ('不跨财报', (g.n_earn == 0).values), ('跨财报', (g.n_earn > 0).values)]:
            q = g[m]
            if not len(q):
                continue
            rows.append(dict(ticker=tk, x=x, target_dte=dte, period=per, gate_ps=int(gt), earn=lab, n_days=len(q),
                             P_assign=q.assigned.mean(), E_exc_exp=q.exc_exp.mean(), E_tot_R1=q.tot_R1.mean(),
                             n_R1=int(q.tot_R1.notna().sum()), E_tot_R1_cens=q.tot_R1_cens.mean(),
                             mean_Eexc_mu2_model=q.Eexc_mu2.mean(), mean_Passign_mu2_model=q.Passign_mu2.mean(),
                             mean_g=q.g.mean()))
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 5. NBIS、CBRS 纯价格参考（Phase A 口径）
def bs_call_pct(sigma, T_days, x):
    tau = T_days / 252.0
    k = 1.0 + x
    st = sigma * np.sqrt(tau)
    d1 = (-np.log(k) + 0.5 * sigma ** 2 * tau) / st
    return norm.cdf(d1) - k * norm.cdf(d1 - st)


def priceonly(rng):
    rows = []
    for tk in ['NBIS', 'CBRS']:
        c = close[tk].dropna()
        cv = c.values
        n = len(cv)
        lr = np.diff(np.log(cv), prepend=np.nan)
        rv = pd.Series(lr).rolling(63).std().values * np.sqrt(252)
        for T in (21, 42):
            for x in XS:
                idx = np.arange(60, n - T)
                idx = idx[np.isfinite(rv[idx])]
                if not len(idx):
                    rows.append(dict(ticker=tk, T=T, x=x, n_days=0, note='上市后可用起点为 0'))
                    continue
                S, e = cv[idx], idx + T
                K = S * (1 + x)
                Se = cv[e]
                prem = bs_call_pct(rv[idx], T, x)
                exc = prem - np.maximum(Se - K, 0) / S
                E = e + HORIZON
                has = E <= n - 1
                SE = np.where(has, cv[np.minimum(E, n - 1)], np.nan)
                r1 = np.where(has, np.where(Se >= K, (K / Se - 1) * SE / S, 0.0) + prem, np.nan)
                r1c = np.where(Se >= K, (K / Se - 1) * cv[np.minimum(E, n - 1)] / S, 0.0) + prem
                dates = c.index[idx]
                ch = chain_idx(idx, e)
                blk = pd.Series(dates[ch])
                lo, hi = boot_mean(exc[ch], qblock(blk), rng)
                rows.append(dict(ticker=tk, T=T, x=x, first_start=dates[0].date(), last_start=dates[-1].date(),
                                 n_days=len(idx), n_nonovl=len(ch), P_assign=(Se >= K)[ch].mean(),
                                 E_prem_bs=prem[ch].mean(), E_exc_exp=exc[ch].mean(), lo_exc_exp=lo, hi_exc_exp=hi,
                                 n_R1=int(np.isfinite(r1[ch]).sum()), E_tot_R1=np.nanmean(r1[ch]) if np.isfinite(r1[ch]).any() else np.nan,
                                 E_tot_R1_cens=r1c[ch].mean(),
                                 daily_E_exc_exp=exc.mean(), daily_P_assign=(Se >= K).mean(),
                                 flag='样本不足' if len(ch) < MIN_NONOVL else ''))
    return pd.DataFrame(rows)


def main():
    rng = np.random.default_rng(SEED)
    p = load_panel()
    d = outcomes(p)
    chk = b1_check(d)
    chk.to_csv(OUT / 'bt_b1_check.csv', index=False)
    log('== 与 B-1 明细对账 ==')
    log(chk.to_string(index=False))
    gate = pd.read_csv(OUT / 'gate_daily.csv', parse_dates=['date'])
    d = d.merge(gate[['ticker', 'date', 'gate_ps', 'g_ps', 'gate_pb', 'gate_pe', 'gate_ps_and_pb', 'fund_filed']],
                on=['ticker', 'date'], how='left')
    log(f'门控未定义的起点行数：{int(d.gate_ps.isna().sum())}')
    d = attach_model(d)
    log(f'净额版（e^rT、费用）减 B-1 口径的平均差：INTC {(d.exc_exp_net - d.exc_exp)[d.ticker == "INTC"].mean():.5f}，'
        f'LITE {(d.exc_exp_net - d.exc_exp)[d.ticker == "LITE"].mean():.5f}（占 S_t）')
    log(f'μ* = −∞（漂移再低也不划算）行数 {int(np.isneginf(d.mu_star).sum())}；μ* = +∞ 行数 {int(np.isposinf(d.mu_star).sum())}')
    cols = ['ticker', 'date', 'x', 'target_dte', 'expiry', 'dte', 'strike', 'K_over_S', 'bid', 'ask', 'spread_pct',
            'premium_bid_pct', 'ann_yield', 'liq', 'dte_ok', 'r', 'sigma_p', 'rv20_ex', 'rv63_ex', 'iv_atm', 'beta',
            'n_earn', 'n_J', 'gate_ps', 'g', 'gate_pb', 'gate_pe', 'gate_ps_and_pb', 'fund_filed',
            'mu1', 'mu2', 'mu3', 'mu4', 'mu2_g15', 'mu_star', 'mu_star_iv',
            'Eexc_mu1', 'Eexc_mu2', 'Eexc_mu3', 'Eexc_mu4', 'Passign_mu1', 'Passign_mu2', 'Passign_mu3', 'Passign_mu4',
            'assigned', 'exc_exp', 'exc_exp_net', 'has_end', 'tot_R1', 'tot_R1_cens']
    d[cols].to_csv(OUT / 'bt_detail.csv', index=False, float_format='%.6g')
    period_split(d).to_csv(OUT / 'bt_period_split.csv', index=False, float_format='%.6g')
    ms = mustar_table(d)
    ms.to_csv(OUT / 'bt_mustar.csv', index=False, float_format='%.5g')
    cells, ch_cells = run_cells(d, rng)
    lead = ['ticker', 'x', 'target_dte', 'subset']
    cells = cells[lead + [c for c in cells.columns if c not in lead]]
    cells.to_csv(OUT / 'bt_cells.csv', index=False, float_format='%.6g')
    rep, ch_rep = run_replay(d, rng)
    rep = rep[['ticker', 'subset'] + [c for c in rep.columns if c not in ('ticker', 'subset')]]
    rep.to_csv(OUT / 'bt_replay.csv', index=False, float_format='%.6g')
    ch_rep.to_csv(OUT / 'bt_replay_chains.csv', index=False, float_format='%.6g', columns=[c for c in cols + ['subset'] if c in ch_rep])
    yr = yearly(d, ch_cells, ch_rep)
    yr.to_csv(OUT / 'bt_yearly.csv', index=False, float_format='%.6g')
    po = priceonly(rng)
    po.to_csv(OUT / 'bt_priceonly_nbis_cbrs.csv', index=False, float_format='%.6g')
    log('== 规则回放 ==')
    show = ['ticker', 'subset', 'n_days', 'n_nonovl_exp', 'n_nonovl_R1', 'P_assign', 'E_prem', 'E_exc_exp', 'lo_exc_exp',
            'hi_exc_exp', 'E_tot_R1', 'lo_tot_R1', 'hi_tot_R1', 'E_tot_R1_cens', 'diff_exc_exp', 'diff_tot_R1']
    log(rep[[c for c in show if c in rep]].to_string(index=False, float_format=lambda v: f'{v:.4f}'))
    log('== 格子（x=10%）==')
    s2 = ['ticker', 'x', 'target_dte', 'subset', 'n_days', 'n_nonovl_exp', 'n_nonovl_R1', 'P_assign', 'E_exc_exp',
          'lo_exc_exp', 'hi_exc_exp', 'E_tot_R1', 'lo_tot_R1', 'hi_tot_R1', 'diff_exc_exp', 'diff_lo_exc_exp', 'diff_hi_exc_exp']
    log(cells[cells.x == 0.10][s2].to_string(index=False, float_format=lambda v: f'{v:.4f}'))
    log('== μ* ==')
    log(ms[ms.x == 0.10].to_string(index=False, float_format=lambda v: f'{v:.3f}'))
    log('== NBIS/CBRS 纯价格 ==')
    log(po.to_string(index=False, float_format=lambda v: f'{v:.4f}'))
    (OUT / 'bt_run_log.txt').write_text('\n'.join(LOG) + '\n')


if __name__ == '__main__':
    main()
