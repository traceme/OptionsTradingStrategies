#!/usr/bin/env python3
"""
Phase B-1 – 任务 B：用真实权利金回测备兑 call，无条件 vs "期权贵"条件触发

问题：在"期权贵"触发的子集里，用当时真实可收到的权利金（DoltHub 链 bid / mid），备兑 slice 的总回报能否 ≥ 持有不动？
     分别看 R0（被行权后等收盘回落到 K 再买回）与 R1（到期立即按市价买回）。以及反向假设：触发日是否集中在被穿越最多的抛物线段。

口径（沿用 src/phaseA_B_breach_reentry.py）：
  * 起点 t = 权利金面板 data/options/premium_panel_dolthub.csv 中有有效报价的交易日：strike 非空 & illiquid=0（双边报价）& spot_flag=0。
  * 行权价：K_adj = strike_adj = strike × adj_factor（滚动中位拆股/分红因子，面板推荐口径；close_adj×strike/spot 只作 QC 对照，
    两者差 = parity 现价的盘中快照噪声）。到期日 e = 面板 expiry 映射到 ≤ expiry 的最后交易日。
  * 被行权：close_adj(e) ≥ K_adj，按 K_adj 卖出 1 股 slice。
      R0：e 之后首次 close_adj ≤ K_adj 按当日收盘买回（持股数 K/close_j），否则持现金到终点；
      R1：e 日按 close_adj(e) 买回（持股数 K/close_e）。
    终点 E = e + 252 交易日；relative_pnl = (slice 终值 − 持有不动终值)/S_t，S_t = close_adj(t)。未被行权 → 0。
    E 超出样本 → 完整 horizon 样本缺失（NaN），另给 censored 版本（终点截到最后交易日，标 cens）。
  * 权利金：premium_bid_pct（卖方按 bid 成交，主口径）与 premium_mid_pct（乐观口径），t 日收到、不计息。
  * rel_total = 权利金 + relative_pnl。用户成功标准 = E[rel_total] ≥ 0。
  * 条件触发信号来自 research/phaseB/signals_daily.csv（t 日及之前的数据）；ex-post 列（fwd42、rv_fwd21）只用于反向假设归因，明确标注。
  * 置信区间：非重叠日历季度块（91 天 ≥ 60 天期限）bootstrap，2000 次，同一 (名字,x,dte) 组内所有定义共用同一批重抽样，
    因此"触发 − 无条件"的差也有 CI。块长短于 252 日结果窗口，CI 偏窄。

输出（research/phaseB/）：
  B1_detail.csv                 逐 (ticker,t,x,target_dte) 明细（含 R0/R1、bid/mid 的 rel_total）
  B1_uncond_summary.csv         无条件汇总
  B1_vs_phaseA_BE.csv           真实权利金 / 盈亏平衡权利金（Phase A 与本样本）
  B1_conditional_grid.csv       条件触发全网格（长表）
  B1_reverse_hypothesis.csv     反向假设：触发日的 regime 分布、未来 42 日涨幅、被行权率、财报占比
  B1_earnings_split.csv         跨财报 / 不跨财报分层
  B1_regime_best.csv            最优定义分 regime
  B1_portfolio.csv              组合层（13F 权重，5 只内归一）
  B1_verdict.csv                结论表
  B1_options_expensive_backtest.md  报告
"""
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'phaseB'
OUT.mkdir(parents=True, exist_ok=True)

MAIN = ['NVDA', 'GOOGL', 'MU', 'INTC', 'LITE']
APPX = ['TSM']
TICKERS = MAIN + APPX
XS = [0.08, 0.10, 0.12, 0.15, 0.20]
DTES = [30, 60]
HORIZON = 252
FWD_DAYS = 42
FWD_THRESH = 0.12
N_BOOT = 2000
SEED = 20260927
MIN_N_PNL = 30          # 结论表：触发子集完整 horizon 样本下限
MIN_Q = 4               # 结论表：触发子集至少覆盖的季度块数
COVER = 0.25
OOS_SPLIT = '2022-12-31'   # 样本外检验的时间切点
REGIMES = [('2018-2019', '2018-01-01', '2019-12-31'),
           ('2020-2021', '2020-01-01', '2021-12-31'),
           ('2022', '2022-01-01', '2022-12-31'),
           ('2023-2024', '2023-01-01', '2024-12-31'),
           ('2025-今', '2025-01-01', '2099-12-31')]
REG_NAMES = [r[0] for r in REGIMES]
RULES = ['R0', 'R1']
BASES = ['bid', 'mid']

close = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
LAST_DATE = close.index[-1]


# ----------------------------------------------------------------------------------------------
# 1. 逐起点结果
# ----------------------------------------------------------------------------------------------
def load_panel():
    p = pd.read_csv(DATA / 'options' / 'premium_panel_dolthub.csv', parse_dates=['date', 'expiry'])
    p = p[p.ticker.isin(TICKERS)]
    valid = p.strike.notna() & (p.illiquid == 0) & (p.spot_flag == 0) & (p.bid > 0)
    p = p[valid].copy()
    p = p[p.expiry <= LAST_DATE].copy()          # 到期可观测
    return p.reset_index(drop=True)


def outcomes_for_ticker(pt, tk):
    c = close[tk].dropna()
    dates = c.index
    cv = c.values.astype(float)
    n = len(cv)
    i = dates.get_indexer(pt.date)
    assert (i >= 0).all(), f'{tk}: 面板日期不在价格序列中'
    e = np.searchsorted(dates.values, pt.expiry.values, side='right') - 1
    assert (e > i).all(), f'{tk}: 到期日不晚于起点'
    S = cv[i]
    K = pt.strike_adj.values.astype(float)
    K_alt = pt.close_adj.values * pt.strike.values / pt.spot.values      # QC 对照
    close_e = cv[e]
    assigned = close_e >= K
    assigned_alt = close_e >= K_alt
    E = e + HORIZON
    has_end = E <= n - 1
    Ec = np.minimum(E, n - 1)
    m = len(pt)
    wait = np.full(m, np.nan)
    re252 = np.full(m, np.nan)
    rel0 = np.where(has_end, 0.0, np.nan)
    rel1 = np.where(has_end, 0.0, np.nan)
    rel0_c = np.zeros(m)
    rel1_c = np.zeros(m)
    cash_days = np.full(m, np.nan)
    for a in np.nonzero(assigned)[0]:
        ee = e[a]
        hit = np.nonzero(cv[ee + 1:] <= K[a])[0]
        w = int(hit[0]) + 1 if hit.size else np.nan
        wait[a] = w
        if (n - 1) - ee >= HORIZON:
            re252[a] = 1.0 if (not np.isnan(w) and w <= HORIZON) else 0.0
        if has_end[a]:
            EE = E[a]
            if not np.isnan(w) and w <= HORIZON:
                val = K[a] / cv[ee + w] * cv[EE]
                cash_days[a] = w
            else:
                val = K[a]
                cash_days[a] = HORIZON
            rel0[a] = (val - cv[EE]) / S[a]
            rel1[a] = (K[a] / cv[ee] - 1.0) * cv[EE] / S[a]
        EC = Ec[a]
        if not np.isnan(w) and w <= (EC - ee):
            valc = K[a] / cv[ee + w] * cv[EC]
        else:
            valc = K[a]
        rel0_c[a] = (valc - cv[EC]) / S[a]
        rel1_c[a] = (K[a] / cv[ee] - 1.0) * cv[EC] / S[a]
    fwd_idx = i + FWD_DAYS
    fwd42 = np.where(fwd_idx <= n - 1, cv[np.minimum(fwd_idx, n - 1)] / S - 1.0, np.nan)
    out = pt[['ticker', 'date', 'x', 'target_dte', 'expiry', 'dte', 'strike', 'strike_adj', 'close_adj', 'spot',
              'moneyness_close', 'bid', 'ask', 'mid', 'spread_pct', 'premium_bid_pct', 'premium_mid_pct', 'iv',
              'earnings_in_window', 'rv63', 'bs_rv63_pct']].copy()
    out['T_trading'] = e - i
    out['K_adj'] = K
    out['assigned'] = assigned.astype(float)
    out['assigned_altK'] = assigned_alt.astype(float)
    out['overshoot'] = np.where(assigned, close_e / K - 1.0, np.nan)
    out['wait_days'] = wait
    out['re252'] = re252
    out['cash_days'] = cash_days
    out['has_end'] = has_end
    out['end_date'] = dates[Ec]
    out['rel_R0'] = rel0
    out['rel_R1'] = rel1
    out['rel_R0_cens'] = rel0_c
    out['rel_R1_cens'] = rel1_c
    out['fwd42_ret_expost'] = fwd42
    return out


def build_detail():
    p = load_panel()
    frames = [outcomes_for_ticker(p[p.ticker == tk].reset_index(drop=True), tk) for tk in TICKERS]
    d = pd.concat(frames, ignore_index=True)
    for rule in RULES:
        for b in BASES:
            d[f'tot_{rule}_{b}'] = d[f'premium_{b}_pct'] + d[f'rel_{rule}']
            d[f'tot_{rule}_{b}_cens'] = d[f'premium_{b}_pct'] + d[f'rel_{rule}_cens']
    # 信号
    s = pd.read_csv(OUT / 'signals_daily.csv', parse_dates=['date'])
    sig_cols = ['iv30', 'iv30_pct_252obs', 'iv_over_rv21', 'iv_over_rv63', 'vrp_exante', 'skew_25d', 'term_slope',
                'earnings_in_30d', 'days_to_next_earnings', 'rv_fwd21', 'vrp_expost']
    d = d.merge(s[['ticker', 'date'] + sig_cols], on=['ticker', 'date'], how='left')
    d['has_signal'] = d.iv30.notna()
    d['regime'] = d.date.map(regime_of)
    d['qblock'] = (d.date.dt.year - 2019) * 4 + (d.date.dt.month - 1) // 3
    return d


def regime_of(dt):
    for name, a, b in REGIMES:
        if pd.Timestamp(a) <= dt <= pd.Timestamp(b):
            return name
    return None


# ----------------------------------------------------------------------------------------------
# 2. 触发定义
# ----------------------------------------------------------------------------------------------
def trigger_defs(d):
    """返回 {name: (trig_mask, avail_mask)}。avail = 该定义所需信号非空（含 uncond 的 has_exp 全部行）。"""
    ge = lambda col, th: (d[col] >= th, d[col].notna())
    le = lambda col, th: (d[col] <= th, d[col].notna())
    defs = {'uncond': (pd.Series(True, index=d.index), pd.Series(True, index=d.index))}
    for th in [70, 80, 90]:
        defs[f'pct252>={th}'] = ge('iv30_pct_252obs', th)
    for th in [1.0, 1.2, 1.5]:
        defs[f'ivrv21>={th}'] = ge('iv_over_rv21', th)
        defs[f'ivrv63>={th}'] = ge('iv_over_rv63', th)
    for th in [0.05, 0.10, 0.15]:
        defs[f'vrp>={th}'] = ge('vrp_exante', th)
    for th in [0.0, 0.02, 0.05]:
        defs[f'skew>={th}'] = ge('skew_25d', th)
    defs['term<=0'] = le('term_slope', 0.0)

    def AND(a, b):
        return (defs[a][0] & defs[b][0], defs[a][1] & defs[b][1])
    defs['pct252>=80&ivrv21>=1.2'] = AND('pct252>=80', 'ivrv21>=1.2')
    defs['pct252>=80&ivrv63>=1.2'] = AND('pct252>=80', 'ivrv63>=1.2')
    defs['vrp>=0.05&skew>=0.0'] = AND('vrp>=0.05', 'skew>=0.0')
    defs['ivrv63>=1.2&skew>=0.0'] = AND('ivrv63>=1.2', 'skew>=0.0')
    defs['ivrv21>=1.2&ivrv63>=1.2'] = AND('ivrv21>=1.2', 'ivrv63>=1.2')
    defs['pct252>=80&term<=0'] = AND('pct252>=80', 'term<=0')
    # 剔除财报窗口（earnings_in_30d = 30 日内有财报，signals 口径）
    noearn = d.earnings_in_30d == False
    for k in list(defs.keys()):
        t, a = defs[k]
        defs[k + '&noearn'] = (t & noearn, a & d.earnings_in_30d.notna())
    return defs


# ----------------------------------------------------------------------------------------------
# 3. 块 bootstrap 统计
# ----------------------------------------------------------------------------------------------
class BlockBoot:
    """在一个样本（行）上按季度块重抽样。sums/counts 按块聚合，所有统计共用同一批块索引。"""

    def __init__(self, qblock, rng):
        self.blocks, self.inv = np.unique(qblock, return_inverse=True)
        self.B = len(self.blocks)
        self.idx = rng.integers(0, self.B, size=(N_BOOT, self.B))

    def mean_ci(self, values, mask):
        """values: array (NaN 允许), mask: bool array（子集）。返回 (mean, lo, hi, n_blocks_with_obs)。"""
        ok = mask & ~np.isnan(values)
        if ok.sum() == 0:
            return np.nan, np.nan, np.nan, 0
        s = np.bincount(self.inv[ok], weights=values[ok], minlength=self.B)
        c = np.bincount(self.inv[ok], minlength=self.B).astype(float)
        S = s[self.idx].sum(axis=1)
        C = c[self.idx].sum(axis=1)
        with np.errstate(invalid='ignore', divide='ignore'):
            means = S / C
        means = means[np.isfinite(means)]
        return values[ok].mean(), np.percentile(means, 2.5), np.percentile(means, 97.5), int((c > 0).sum())

    def diff_ci(self, values, mask_a, mask_b):
        """mean(a) − mean(b) 的 CI（同一批块）。"""
        oa = mask_a & ~np.isnan(values)
        ob = mask_b & ~np.isnan(values)
        if oa.sum() == 0 or ob.sum() == 0:
            return np.nan, np.nan, np.nan
        sa = np.bincount(self.inv[oa], weights=values[oa], minlength=self.B)
        ca = np.bincount(self.inv[oa], minlength=self.B).astype(float)
        sb = np.bincount(self.inv[ob], weights=values[ob], minlength=self.B)
        cb = np.bincount(self.inv[ob], minlength=self.B).astype(float)
        with np.errstate(invalid='ignore', divide='ignore'):
            dm = sa[self.idx].sum(axis=1) / ca[self.idx].sum(axis=1) - sb[self.idx].sum(axis=1) / cb[self.idx].sum(axis=1)
        dm = dm[np.isfinite(dm)]
        return values[oa].mean() - values[ob].mean(), np.percentile(dm, 2.5), np.percentile(dm, 97.5)


def stats_block(g, defs_g, bb, label):
    """对一个 (ticker,x,dte) 子样本 g，逐定义、逐 (rule,basis) 计算统计。"""
    rows = []
    tot = {(r, b): g[f'tot_{r}_{b}'].values for r in RULES for b in BASES}
    totc = {(r, b): g[f'tot_{r}_{b}_cens'].values for r in RULES for b in BASES}
    rel = {r: g[f'rel_{r}'].values for r in RULES}
    prem = {b: g[f'premium_{b}_pct'].values for b in BASES}
    assigned = g.assigned.values
    re252 = g.re252.values
    fwd = g.fwd42_ret_expost.values
    ein = g.earnings_in_window.values.astype(float)
    e30 = g.earnings_in_30d.values.astype(float)
    Ttr = g.T_trading.values.astype(float)
    has_end = g.has_end.values
    unc_t, unc_a = defs_g['uncond']
    for name, (trig, avail) in defs_g.items():
        trig = trig.values & avail.values
        avail = avail.values
        n_avail = int(avail.sum()); n_trig = int(trig.sum())
        base = dict(group=label, ticker=g.ticker.iloc[0], x=g.x.iloc[0], target_dte=int(g.target_dte.iloc[0]),
                    definition=name, n_avail=n_avail, n_trig=n_trig,
                    trig_rate=n_trig / n_avail if n_avail else np.nan,
                    n_pnl=int((trig & has_end).sum()),
                    T_trading_mean=Ttr[trig].mean() if n_trig else np.nan,
                    P_assigned=assigned[trig].mean() if n_trig else np.nan,
                    P_assigned_uncond=assigned[avail].mean() if n_avail else np.nan,
                    P_re252=np.nanmean(re252[trig & (assigned == 1)]) if (trig & (assigned == 1) & ~np.isnan(re252)).sum() else np.nan,
                    n_re252=int((trig & (assigned == 1) & ~np.isnan(re252)).sum()),
                    earn_window_share=ein[trig].mean() if n_trig else np.nan,
                    earn30_share=np.nanmean(e30[trig]) if n_trig else np.nan,
                    P_fwd42_ge12=np.nanmean((fwd[trig] >= FWD_THRESH).astype(float)) if (trig & ~np.isnan(fwd)).sum() else np.nan,
                    P_fwd42_ge12_uncond=np.nanmean((fwd[avail] >= FWD_THRESH).astype(float)) if (avail & ~np.isnan(fwd)).sum() else np.nan,
                    n_q_trig=len(np.unique(g.qblock.values[trig & has_end])) if (trig & has_end).sum() else 0)
        for b in BASES:
            # 核查修正 2026-09-27：E_prem 改为与 E_tot / E_rel 同样本（trig & has_end，完整 252 日终点），
            # 否则 E_tot ≠ E_prem + E_rel，且 bid/BE 混用两个样本（2025–26 censored 起点 IV 高，权利金被抬高：INTC 1.78%→1.25%）。
            te = trig & has_end
            base[f'E_prem_{b}'] = prem[b][te].mean() if te.sum() else np.nan
            base[f'E_prem_{b}_all'] = prem[b][trig].mean() if n_trig else np.nan     # 全部触发起点（含 censored），只作参考
        for r in RULES:
            v = rel[r]
            base[f'E_rel_{r}'] = np.nanmean(v[trig]) if (trig & ~np.isnan(v)).sum() else np.nan
        for (r, b), v in tot.items():
            mean, lo, hi, nb = bb.mean_ci(v, trig)
            dmean, dlo, dhi = bb.diff_ci(v, trig, avail)
            ok = trig & ~np.isnan(v)
            base.update({f'E_tot_{r}_{b}': mean, f'ci_lo_{r}_{b}': lo, f'ci_hi_{r}_{b}': hi,
                         f'med_tot_{r}_{b}': np.median(v[ok]) if ok.sum() else np.nan,
                         f'p10_tot_{r}_{b}': np.percentile(v[ok], 10) if ok.sum() else np.nan,
                         f'cvar10_tot_{r}_{b}': np.sort(v[ok])[:max(1, int(np.ceil(ok.sum() * 0.10)))].mean() if ok.sum() else np.nan,
                         f'diff_{r}_{b}': dmean, f'diff_lo_{r}_{b}': dlo, f'diff_hi_{r}_{b}': dhi,
                         f'E_tot_cens_{r}_{b}': np.nanmean(totc[(r, b)][trig]) if n_trig else np.nan})
        rows.append(base)
    return rows


def run_grid(d):
    rng = np.random.default_rng(SEED)
    rows = []
    groups = [(tk, x, dte) for tk in TICKERS for x in XS for dte in DTES] + [('ALL5', x, dte) for x in XS for dte in DTES]
    for tk, x, dte in groups:
        if tk == 'ALL5':
            g = d[d.ticker.isin(MAIN) & (d.x == x) & (d.target_dte == dte)]
        else:
            g = d[(d.ticker == tk) & (d.x == x) & (d.target_dte == dte)]
        if len(g) < 20:
            continue
        g = g.reset_index(drop=True)
        defs_g = trigger_defs(g)
        bb = BlockBoot(g.qblock.values, rng)
        label = 'ALL5' if tk == 'ALL5' else tk
        if tk == 'ALL5':
            g = g.assign(ticker='ALL5')
        rows.extend(stats_block(g, defs_g, bb, label))
    grid = pd.DataFrame(rows)
    grid['ann_factor'] = 252.0 / grid.T_trading_mean
    for r in RULES:
        for b in BASES:
            grid[f'ann_b2b_{r}_{b}'] = grid[f'E_tot_{r}_{b}'] * grid.ann_factor              # 若每期连续卖
            grid[f'ann_flow_{r}_{b}'] = grid[f'E_tot_{r}_{b}'] * grid.ann_factor * grid.trig_rate   # 只在触发时卖（近似）
    return grid


# ----------------------------------------------------------------------------------------------
# 4. 各分析表
# ----------------------------------------------------------------------------------------------
def vs_phaseA(grid):
    pa = pd.read_csv(ROOT / 'research' / 'phaseA' / 'B_breach_reentry_summary.csv')
    rows = []
    u = grid[grid.definition == 'uncond']
    for _, r in u.iterrows():
        if r.ticker == 'ALL5':
            continue
        T = 21 if r.target_dte == 30 else 42
        q = pa[(pa.ticker == r.ticker) & (pa.x == r.x) & (pa['T'] == T)]
        if not len(q):
            continue
        q = q.iloc[0]
        be0_pa = q.no_breakeven_monthly * r.T_trading_mean / 21.0          # Phase A（非重叠）每期 BE，换到实际期限
        be1_pa = q.breakeven_monthly_immediate * r.T_trading_mean / 21.0
        be0_own = max(0.0, -r.E_rel_R0) if not np.isnan(r.E_rel_R0) else np.nan
        be1_own = max(0.0, -r.E_rel_R1) if not np.isnan(r.E_rel_R1) else np.nan
        rows.append(dict(ticker=r.ticker, x=r.x, target_dte=r.target_dte, T_phaseA=T, T_trading_mean=r.T_trading_mean,
                         n_pnl=r.n_pnl, E_prem_bid=r.E_prem_bid, E_prem_mid=r.E_prem_mid, E_prem_bid_all=r.E_prem_bid_all,
                         BE_R0_phaseA_per_period=be0_pa, BE_R1_phaseA_per_period=be1_pa,
                         BE_R0_own=be0_own, BE_R1_own=be1_own,
                         P_assigned_phaseA=q.no_P_assigned, P_assigned_own=r.P_assigned,
                         bid_over_BE_R0_phaseA=r.E_prem_bid / be0_pa if be0_pa > 0 else np.inf,
                         bid_over_BE_R1_phaseA=r.E_prem_bid / be1_pa if be1_pa > 0 else np.inf,
                         bid_over_BE_R0_own=r.E_prem_bid / be0_own if be0_own > 0 else np.inf,
                         bid_over_BE_R1_own=r.E_prem_bid / be1_own if be1_own > 0 else np.inf,
                         mid_over_BE_R0_own=r.E_prem_mid / be0_own if be0_own > 0 else np.inf,
                         mid_over_BE_R1_own=r.E_prem_mid / be1_own if be1_own > 0 else np.inf))
    return pd.DataFrame(rows)


def earnings_split(d):
    rows = []
    for (tk, x, dte, ein), g in d[d.has_end].groupby(['ticker', 'x', 'target_dte', 'earnings_in_window']):
        rows.append(dict(ticker=tk, x=x, target_dte=dte, earnings_in_window=ein, n=len(g),
                         P_assigned=g.assigned.mean(), E_prem_bid=g.premium_bid_pct.mean(), E_prem_mid=g.premium_mid_pct.mean(),
                         E_rel_R0=g.rel_R0.mean(), E_rel_R1=g.rel_R1.mean(),
                         E_tot_R0_bid=g.tot_R0_bid.mean(), E_tot_R1_bid=g.tot_R1_bid.mean(),
                         E_tot_R0_mid=g.tot_R0_mid.mean(), E_tot_R1_mid=g.tot_R1_mid.mean(),
                         iv_mean=g.iv.mean(), rv63_mean=g.rv63.mean()))
    return pd.DataFrame(rows)


def reverse_hypothesis(d, grid):
    """触发日的 regime 分布 vs 全样本；x=10%, 30d。"""
    rows = []
    defs_main = ['pct252>=80', 'ivrv21>=1.2', 'ivrv63>=1.2', 'vrp>=0.05', 'skew>=0.0', 'term<=0',
                 'pct252>=80&ivrv21>=1.2', 'vrp>=0.05&skew>=0.0']
    for tk in TICKERS:
        g = d[(d.ticker == tk) & (d.x == 0.10) & (d.target_dte == 30)].reset_index(drop=True)
        if not len(g):
            continue
        defs_g = trigger_defs(g)
        for name in ['uncond'] + defs_main:
            t, a = defs_g[name]
            t = (t & a).values; a = a.values
            row = dict(ticker=tk, definition=name, n_avail=int(a.sum()), n_trig=int(t.sum()),
                       trig_rate=t.sum() / a.sum() if a.sum() else np.nan)
            for rg in REG_NAMES:
                m = (g.regime == rg).values
                row[f'share_{rg}'] = (t & m).sum() / t.sum() if t.sum() else np.nan
                row[f'share_uncond_{rg}'] = (a & m).sum() / a.sum() if a.sum() else np.nan
                row[f'rate_in_{rg}'] = (t & m).sum() / (a & m).sum() if (a & m).sum() else np.nan
            fwd = g.fwd42_ret_expost.values
            row['P_fwd42_ge12'] = np.nanmean((fwd[t] >= FWD_THRESH).astype(float)) if (t & ~np.isnan(fwd)).sum() else np.nan
            row['P_fwd42_ge12_uncond'] = np.nanmean((fwd[a] >= FWD_THRESH).astype(float)) if (a & ~np.isnan(fwd)).sum() else np.nan
            row['fwd42_mean'] = np.nanmean(fwd[t]) if (t & ~np.isnan(fwd)).sum() else np.nan
            row['fwd42_mean_uncond'] = np.nanmean(fwd[a]) if (a & ~np.isnan(fwd)).sum() else np.nan
            row['P_assigned'] = g.assigned.values[t].mean() if t.sum() else np.nan
            row['P_assigned_uncond'] = g.assigned.values[a].mean() if a.sum() else np.nan
            row['earn30_share'] = np.nanmean(g.earnings_in_30d.values[t].astype(float)) if t.sum() else np.nan
            row['earn30_share_uncond'] = np.nanmean(g.earnings_in_30d.values[a].astype(float)) if a.sum() else np.nan
            # 剔除财报窗口后的 E[tot]（来自 grid）
            for r in RULES:
                q = grid[(grid.ticker == tk) & (grid.x == 0.10) & (grid.target_dte == 30)]
                row[f'E_tot_{r}_bid'] = q[q.definition == name][f'E_tot_{r}_bid'].iloc[0]
                row[f'ci_lo_{r}_bid'] = q[q.definition == name][f'ci_lo_{r}_bid'].iloc[0]
                qq = q[q.definition == name + '&noearn']
                row[f'E_tot_{r}_bid_noearn'] = qq[f'E_tot_{r}_bid'].iloc[0] if len(qq) else np.nan
                row[f'ci_lo_{r}_bid_noearn'] = qq[f'ci_lo_{r}_bid'].iloc[0] if len(qq) else np.nan
                row[f'n_pnl_noearn'] = qq['n_pnl'].iloc[0] if len(qq) else np.nan
            rows.append(row)
    return pd.DataFrame(rows)


ROBUST_N = 100          # 稳健层：触发子集完整样本 ≥100、跨 ≥12 季度、CI 下界 ≥0 且含 2025–26 的 cens 均值 ≥0
ROBUST_Q = 12
PRESPEC = [('ivrv63>=1.2', 0.10, 30), ('ivrv63>=1.2', 0.10, 60), ('pct252>=80', 0.10, 30), ('pct252>=80', 0.10, 60),
           ('ivrv63>=1.2&noearn', 0.10, 30), ('pct252>=80&noearn', 0.10, 30)]   # 信号任务预先推荐的定义


def verdict(grid):
    """每 (ticker, rule)：bid 口径下，有没有任何"期权贵"定义（任意 x、dte）使 CI 下界 ≥ 0；没有则最接近者。
    三层：any（n≥30、≥4 季度）/ robust（n≥100、≥12 季度、CI 下界≥0 且 cens≥0）/ prespec（预设定义 x=10%）。"""
    rows = []
    for tk in TICKERS + ['ALL5']:
        for r in RULES:
            g = grid[(grid.ticker == tk) & ~grid.definition.isin(['uncond', 'uncond&noearn'])]
            g = g[(g.n_pnl >= MIN_N_PNL) & (g.n_q_trig >= MIN_Q)]
            u = grid[(grid.ticker == tk) & (grid.definition == 'uncond') & (grid.x == 0.10) & (grid.target_dte == 30)]
            if not len(g) or not len(u):
                continue
            u = u.iloc[0]
            col_lo, col_m, col_c = f'ci_lo_{r}_bid', f'E_tot_{r}_bid', f'E_tot_cens_{r}_bid'
            gg = g.dropna(subset=[col_lo])
            best = gg.loc[gg[col_lo].idxmax()]
            best_m = gg.loc[gg[col_m].idxmax()]
            n_pass = int((gg[col_lo] >= 0).sum())
            n_pass_mean = int((gg[col_m] >= 0).sum())
            n_pass_cens = int(((gg[col_lo] >= 0) & (gg[col_c] >= 0)).sum())
            rb = gg[(gg.n_pnl >= ROBUST_N) & (gg.n_q_trig >= ROBUST_Q)]
            rb_pass = rb[(rb[col_lo] >= 0) & (rb[col_c] >= 0)]
            rb_best = rb_pass.loc[rb_pass[col_lo].idxmax()] if len(rb_pass) else (rb.loc[rb[col_lo].idxmax()] if len(rb) else None)
            # 预设定义
            pre = {}
            for name, x, dte in PRESPEC:
                q = grid[(grid.ticker == tk) & (grid.definition == name) & (grid.x == x) & (grid.target_dte == dte)]
                key = f'{name}_{dte}'
                if len(q) and q.iloc[0].n_pnl >= MIN_N_PNL:
                    q = q.iloc[0]
                    pre[key] = (q[col_m], q[col_lo], q[f'ci_hi_{r}_bid'], q[col_c], int(q.n_pnl), bool(q[col_lo] >= 0))
                else:
                    pre[key] = (np.nan, np.nan, np.nan, np.nan, 0, False)
            row = dict(ticker=tk, rule=r, n_tested=len(gg), n_pass_ci=n_pass, n_pass_mean=n_pass_mean, n_pass_ci_and_cens=n_pass_cens,
                       share_pass_ci=n_pass / len(gg),
                       uncond_E_tot_x10_30d=u[col_m], uncond_ci_lo_x10_30d=u[f'ci_lo_{r}_bid'], uncond_ci_hi_x10_30d=u[f'ci_hi_{r}_bid'],
                       uncond_E_tot_cens_x10_30d=u[col_c], uncond_E_prem_bid=u.E_prem_bid, uncond_P_assigned=u.P_assigned,
                       best_def=best.definition, best_x=best.x, best_dte=best.target_dte, best_n_pnl=best.n_pnl,
                       best_n_q=best.n_q_trig, best_trig_rate=best.trig_rate, best_E_tot=best[col_m],
                       best_ci_lo=best[col_lo], best_ci_hi=best[f'ci_hi_{r}_bid'],
                       best_E_tot_mid=best[f'E_tot_{r}_mid'], best_ci_lo_mid=best[f'ci_lo_{r}_mid'],
                       best_P_assigned=best.P_assigned, best_P_assigned_uncond=best.P_assigned_uncond, best_earn30_share=best.earn30_share,
                       best_E_tot_cens=best[col_c], best_E_prem=best.E_prem_bid, best_ann_flow=best[f'ann_flow_{r}_bid'],
                       bestmean_def=best_m.definition, bestmean_x=best_m.x, bestmean_dte=best_m.target_dte,
                       bestmean_E_tot=best_m[col_m], bestmean_ci_lo=best_m[col_lo], bestmean_n_pnl=best_m.n_pnl,
                       passes_any=bool(best[col_lo] >= 0),
                       n_robust_tested=len(rb), n_robust_pass=len(rb_pass), passes_robust=bool(len(rb_pass) > 0),
                       robust_best_def=rb_best.definition if rb_best is not None else None,
                       robust_best_x=rb_best.x if rb_best is not None else np.nan,
                       robust_best_dte=rb_best.target_dte if rb_best is not None else np.nan,
                       robust_best_n_pnl=rb_best.n_pnl if rb_best is not None else np.nan,
                       robust_best_E_tot=rb_best[col_m] if rb_best is not None else np.nan,
                       robust_best_ci_lo=rb_best[col_lo] if rb_best is not None else np.nan,
                       robust_best_ci_hi=rb_best[f'ci_hi_{r}_bid'] if rb_best is not None else np.nan,
                       robust_best_E_tot_cens=rb_best[col_c] if rb_best is not None else np.nan,
                       robust_best_P_assigned=rb_best.P_assigned if rb_best is not None else np.nan,
                       robust_best_P_assigned_uncond=rb_best.P_assigned_uncond if rb_best is not None else np.nan,
                       passes_prespec_any=any(v[5] for v in pre.values()))
            for key, v in pre.items():
                row[f'pre_{key}_E'], row[f'pre_{key}_lo'], row[f'pre_{key}_hi'], row[f'pre_{key}_cens'], row[f'pre_{key}_n'], row[f'pre_{key}_pass'] = v
            rows.append(row)
    return pd.DataFrame(rows)


def oos_test(grid_in, grid_out, split_label):
    """样本内选最优定义（按 CI 下界，n_in ≥ 20、≥4 季度），样本外评估。"""
    rows = []
    for tk in TICKERS + ['ALL5']:
        for r in RULES:
            col_lo, col_m, col_c = f'ci_lo_{r}_bid', f'E_tot_{r}_bid', f'E_tot_cens_{r}_bid'
            gi = grid_in[(grid_in.ticker == tk) & ~grid_in.definition.isin(['uncond', 'uncond&noearn'])]
            gi = gi[(gi.n_pnl >= 20) & (gi.n_q_trig >= 4)].dropna(subset=[col_lo])
            if not len(gi):
                continue
            best = gi.loc[gi[col_lo].idxmax()]
            go = grid_out[(grid_out.ticker == tk) & (grid_out.definition == best.definition) & (grid_out.x == best.x) & (grid_out.target_dte == best.target_dte)]
            uo = grid_out[(grid_out.ticker == tk) & (grid_out.definition == 'uncond') & (grid_out.x == best.x) & (grid_out.target_dte == best.target_dte)]
            row = dict(split=split_label, ticker=tk, rule=r, n_in_tested=len(gi), n_in_pass=int((gi[col_lo] >= 0).sum()),
                       best_def=best.definition, x=best.x, target_dte=best.target_dte,
                       in_n=best.n_pnl, in_E_tot=best[col_m], in_ci_lo=best[col_lo], in_P_assigned=best.P_assigned)
            if len(go):
                go = go.iloc[0]
                row.update(out_n=go.n_pnl, out_n_trig=go.n_trig, out_E_tot=go[col_m], out_ci_lo=go[col_lo], out_ci_hi=go[f'ci_hi_{r}_bid'],
                           out_E_tot_cens=go[col_c], out_P_assigned=go.P_assigned, out_P_assigned_uncond=go.P_assigned_uncond,
                           out_uncond_E_tot=uo.iloc[0][col_m] if len(uo) else np.nan, out_pass=bool(go[col_lo] >= 0 and go.n_pnl >= 20))
            else:
                row.update(out_n=0, out_n_trig=0, out_E_tot=np.nan, out_ci_lo=np.nan, out_ci_hi=np.nan, out_E_tot_cens=np.nan,
                           out_P_assigned=np.nan, out_P_assigned_uncond=np.nan, out_uncond_E_tot=np.nan, out_pass=False)
            rows.append(row)
    return pd.DataFrame(rows)


def regime_table(d, grid, ver):
    """最优定义（结论表）与两条推荐定义在各 regime 的 E[tot]（bid）。"""
    rows = []
    for tk in TICKERS:
        for r in RULES:
            picks = []
            v = ver[(ver.ticker == tk) & (ver.rule == r)]
            if len(v):
                v = v.iloc[0]
                picks.append((v.best_def, v.best_x, v.best_dte, 'best_any'))
                if v.robust_best_def and (v.robust_best_def, v.robust_best_x, v.robust_best_dte) != (v.best_def, v.best_x, v.best_dte):
                    picks.append((v.robust_best_def, v.robust_best_x, v.robust_best_dte, 'best_robust'))
            picks += [('ivrv63>=1.2', 0.10, 30, 'recommended'), ('pct252>=80', 0.10, 30, 'recommended'), ('uncond', 0.10, 30, 'baseline')]
            for name, x, dte, tag in picks:
                g = d[(d.ticker == tk) & (d.x == x) & (d.target_dte == dte)].reset_index(drop=True)
                if not len(g):
                    continue
                defs_g = trigger_defs(g)
                t, a = defs_g[name]
                t = (t & a).values
                for rg in REG_NAMES:
                    m = (g.regime == rg).values & t
                    mf = m & g.has_end.values
                    rows.append(dict(ticker=tk, rule=r, pick=tag, definition=name, x=x, target_dte=dte, regime=rg,
                                     n_trig=int(m.sum()), n_pnl=int(mf.sum()),
                                     P_assigned=g.assigned.values[m].mean() if m.sum() else np.nan,
                                     E_prem_bid=g.premium_bid_pct.values[m].mean() if m.sum() else np.nan,
                                     E_tot_bid=g[f'tot_{r}_bid'].values[mf].mean() if mf.sum() else np.nan,
                                     E_tot_bid_cens=g[f'tot_{r}_bid_cens'].values[m].mean() if m.sum() else np.nan))
    return pd.DataFrame(rows)


def portfolio(grid, ver):
    w = pd.read_csv(DATA / 'portfolio_weights.csv').set_index('ticker')['weight']
    w5 = w.reindex(MAIN); w5 = w5 / w5.sum()
    rows = []
    for dte in DTES:
        for x in [0.10, 0.15]:
            for r in RULES:
                for b in BASES:
                    for tag in ['uncond', 'ivrv63>=1.2', 'pct252>=80', 'ivrv63>=1.2&noearn', 'best_per_name']:
                        parts = []
                        for tk in MAIN:
                            if tag == 'best_per_name':
                                v = ver[(ver.ticker == tk) & (ver.rule == r)]
                                if not len(v):
                                    continue
                                q = grid[(grid.ticker == tk) & (grid.definition == v.iloc[0].best_def) &
                                         (grid.x == v.iloc[0].best_x) & (grid.target_dte == v.iloc[0].best_dte)]
                            else:
                                q = grid[(grid.ticker == tk) & (grid.definition == tag) & (grid.x == x) & (grid.target_dte == dte)]
                            if not len(q) or np.isnan(q.iloc[0][f'E_tot_{r}_{b}']):
                                continue
                            q = q.iloc[0]
                            parts.append((tk, q[f'E_tot_{r}_{b}'], q.trig_rate, q.ann_factor, q[f'ci_lo_{r}_{b}'], q[f'ci_hi_{r}_{b}'], q[f'E_tot_cens_{r}_{b}']))
                        if not parts:
                            continue
                        ww = w5.reindex([p[0] for p in parts]); ww = ww / ww.sum()
                        per_period = float(sum(wi * p[1] for wi, p in zip(ww, parts)))
                        ann_b2b = float(sum(wi * p[1] * p[3] for wi, p in zip(ww, parts)))
                        ann_flow = float(sum(wi * p[1] * p[2] * p[3] for wi, p in zip(ww, parts)))
                        ann_flow_lo = float(sum(wi * p[4] * p[2] * p[3] for wi, p in zip(ww, parts)))
                        ann_flow_hi = float(sum(wi * p[5] * p[2] * p[3] for wi, p in zip(ww, parts)))
                        ann_flow_cens = float(sum(wi * p[6] * p[2] * p[3] for wi, p in zip(ww, parts)))
                        rows.append(dict(target_dte=dte, x=x, rule=r, basis=b, definition=tag, names=','.join(p[0] for p in parts),
                                         weight_in_13F=float(w.reindex([p[0] for p in parts]).sum()),
                                         E_tot_weighted_per_period=per_period,
                                         ann_slice_backtoback=ann_b2b, ann_slice_flow=ann_flow,
                                         portfolio_ann_at_25pct_cover=COVER * ann_flow,
                                         portfolio_monthly_at_25pct_cover=COVER * ann_flow / 12.0,
                                         portfolio_ann_at_25pct_cover_lo=COVER * ann_flow_lo,
                                         portfolio_ann_at_25pct_cover_hi=COVER * ann_flow_hi,
                                         portfolio_ann_at_25pct_cover_cens=COVER * ann_flow_cens,
                                         trig_rate_weighted=float(sum(wi * p[2] for wi, p in zip(ww, parts)))))
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------------------------
# 5. 报告
# ----------------------------------------------------------------------------------------------
def pct(v, nd=2):
    return '—' if v is None or (isinstance(v, float) and (np.isnan(v) or np.isinf(v))) else f'{v * 100:.{nd}f}%'


def num(v, nd=2):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return '—'
    if isinstance(v, float) and np.isinf(v):
        return '∞'
    return f'{v:.{nd}f}'


def ci(lo, hi, nd=1):
    return f'[{pct(lo, nd)}, {pct(hi, nd)}]'


def write_report(d, grid, vsA, earn, rev, reg, port, ver, oos):
    L = []
    A = L.append
    G = lambda tk, x, dte, name: grid[(grid.ticker == tk) & (grid.x == x) & (grid.target_dte == dte) & (grid.definition == name)].iloc[0]
    n_rows = len(d); n_full = int(d.has_end.sum())
    A('# Phase B-1 – 任务 B：真实权利金回测——无条件 vs "期权贵"条件触发，备兑 slice 能否 ≥ 持有不动')
    A('')
    A(f'脚本 `src/phaseB/backtest_conditional.py`（一次运行生成本文全部表格与 `research/phaseB/B1_*.csv`）。'
      f'起点 = `premium_panel_dolthub.csv` 中双边报价、spot_flag=0 的 (名字, 交易日, x, 30/60d) 行：{n_rows:,} 行，'
      f'其中完整 252 日终点可观测 {n_full:,} 行（起点 ≤ 2025-08）。权利金 = 当日链上 **bid**（主口径，卖方保守）/ mid（上界）；'
      f'行权价 K_adj = strike×adj_factor；到期 e = ≤expiry 的最后交易日；R0 = 被行权后等收盘 ≤K 买回、否则持现金到 e+252；'
      f'R1 = 到期按收盘买回；rel_total = 权利金 + relative_pnl（占 S_t）。**用户标准：E[rel_total] ≥ 0**。'
      f'CI = 季度块 bootstrap 95%（{N_BOOT} 次）。数据许可 CC BY-SA 4.0（DoltHub post-no-preference/options）。')
    A('')

    # ---------- 0 结论 ----------
    A('## 0. 结论')
    A('')
    u10 = {tk: G(tk, 0.10, 30, 'uncond') for tk in MAIN}
    A('**1. 无条件（每个有报价的交易日都卖，x=10%，30d，bid）：五只全部为负。** E[rel_total] 每期 R0 / R1 = ' +
      '；'.join(f"{tk} **{pct(u10[tk].E_tot_R0_bid)}** {ci(u10[tk].ci_lo_R0_bid, u10[tk].ci_hi_R0_bid)} / **{pct(u10[tk].E_tot_R1_bid)}** {ci(u10[tk].ci_lo_R1_bid, u10[tk].ci_hi_R1_bid)}"
               for tk in MAIN) + '。真实 bid 权利金均值（与 E[tot] 同一完整样本）' + '/'.join(pct(u10[tk].E_prem_bid) for tk in MAIN) +
      '（NVDA/GOOGL/MU/INTC/LITE；含 2025–26 censored 起点的全部起点均值 ' + '/'.join(pct(u10[tk].E_prem_bid_all) for tk in MAIN) +
      '，2025–26 高 IV 抬高了 MU/INTC/LITE），被行权率 ' + '/'.join(pct(u10[tk].P_assigned, 0) for tk in MAIN) + '。')
    A('')
    va = vsA[(vsA.x == 0.10) & (vsA.target_dte == 30)].set_index('ticker')
    A('**2. 真实权利金只有盈亏平衡权利金的一小部分**（同一起点样本，bid ÷ BE）：R0 ' +
      '；'.join(f"{tk} {num(va.loc[tk].bid_over_BE_R0_own, 2)}" for tk in MAIN) + '；R1 ' +
      '；'.join(f"{tk} {num(va.loc[tk].bid_over_BE_R1_own, 2)}" for tk in MAIN) +
      '。用 mid 也一样（R1：' + '/'.join(num(va.loc[tk].mid_over_BE_R1_own, 2) for tk in MAIN) + '）。与 Phase A 的 BE 对照见 §1.1：真实权利金没有高于 BS(RV63) 参考，Phase A 的"不可达"结论成立。')
    A('')
    vm = ver[ver.ticker.isin(MAIN)].set_index(['ticker', 'rule'])
    def pre_cell(tk, r, key):
        v = vm.loc[(tk, r)]
        return f"{pct(v[f'pre_{key}_E'])} [{pct(v[f'pre_{key}_lo'])}, {pct(v[f'pre_{key}_hi'])}]{'（cens ' + pct(v[f'pre_{key}_cens']) + '）' if r == 'R0' else ''}"
    A('**3. 事前推荐的"期权贵"定义（ivrv63≥1.2、pct252≥80，x=10%）没有把任何名字翻正，INTC R0 除外。** R0：' +
      '；'.join(f"{tk} ivrv63 {pre_cell(tk, 'R0', 'ivrv63>=1.2_30')}，pct252 {pre_cell(tk, 'R0', 'pct252>=80_30')}" for tk in MAIN) +
      '。R1：' + '；'.join(f"{tk} {pre_cell(tk, 'R1', 'ivrv63>=1.2_30')} / {pre_cell(tk, 'R1', 'pct252>=80_30')}" for tk in MAIN) + '。')
    A('')
    rv10 = rev[rev.definition.isin(['ivrv63>=1.2', 'pct252>=80']) & rev.ticker.isin(MAIN)]
    worse = [r.ticker for _, r in rv10[rv10.definition == 'pct252>=80'].iterrows()
             if r.P_assigned > r.P_assigned_uncond and r.E_tot_R0_bid < grid[(grid.ticker == r.ticker) & (grid.x == 0.10) & (grid.target_dte == 30) & (grid.definition == 'uncond')].iloc[0].E_tot_R0_bid]
    A('**4. 反向假设部分成立：IV 百分位触发（pct252≥80）在 ' + '/'.join(worse) + ' 挑中了被行权更多的起点、E[tot] 比无条件更差；在其余名字不成立。** x=10%，30d，P(行权) 触发 vs 无条件；未来 42 日涨 ≥12% 的比例（ex-post）触发 vs 无条件；Δ = 触发 − 无条件：' +
      '；'.join(f"{r.ticker} {r.definition}：{pct(r.P_assigned, 0)} vs {pct(r.P_assigned_uncond, 0)}，{pct(r.P_fwd42_ge12, 0)} vs {pct(r.P_fwd42_ge12_uncond, 0)}，Δ E[tot] R0 {pct(r.E_tot_R0_bid - grid[(grid.ticker == r.ticker) & (grid.x == 0.10) & (grid.target_dte == 30) & (grid.definition == 'uncond')].iloc[0].E_tot_R0_bid)}"
               for _, r in rv10.iterrows()) +
      '。触发日 30 日内有财报的比例 ' + '/'.join(pct(r.earn30_share, 0) for _, r in rv10[rv10.definition == 'pct252>=80'].iterrows()) +
      '（基准 ' + '/'.join(pct(r.earn30_share_uncond, 0) for _, r in rv10[rv10.definition == 'pct252>=80'].iterrows()) + '）；剔除财报窗口后（§3 最右两列）符号不变。')
    A('')
    def vrow(tk, r):
        return vm.loc[(tk, r)]
    A(f'**5. 全网格事后扫描（§2.1–2.3）：按用户原判据（任意定义、n≥{MIN_N_PNL}、≥{MIN_Q} 季度、CI 下界 ≥0）五只都能找到"通过"的组，但那是在每只 ≈{int(ver.n_tested.median())} 个相关组里挑出来的；'
      f'加上 n≥{ROBUST_N}、≥{ROBUST_Q} 季度、含 2025–26 的 cens 均值 ≥0 后：** ' +
      '；'.join(f"{tk} R0 {int(vrow(tk, 'R0').n_robust_pass)}/{int(vrow(tk, 'R0').n_robust_tested)}、R1 {int(vrow(tk, 'R1').n_robust_pass)}/{int(vrow(tk, 'R1').n_robust_tested)}" for tk in MAIN) +
      '。稳健层通过的定义：' +
      '；'.join(f"{tk} {r}：{v.robust_best_def} x={v.robust_best_x:.0%} {int(v.robust_best_dte)}d，E={pct(v.robust_best_E_tot)} {ci(v.robust_best_ci_lo, v.robust_best_ci_hi)}，cens {pct(v.robust_best_E_tot_cens)}，n={int(v.robust_best_n_pnl)}，P(行权) {pct(v.robust_best_P_assigned, 0)} vs {pct(v.robust_best_P_assigned_uncond, 0)}"
               for (tk, r), v in vm.iterrows() if v.passes_robust) + '。' +
      '样本外（≤2022 选、2023+ 测）通过的只有：' +
      ('、'.join(f"{r.ticker} {r.rule}（{r.best_def} x={r.x:.0%} {int(r.target_dte)}d，样本外 E={pct(r.out_E_tot)} {ci(r.out_ci_lo, r.out_ci_hi)}，cens {pct(r.out_E_tot_cens)}）"
                for _, r in oos[oos.split.str.startswith('select<=') & oos.out_pass & oos.ticker.isin(MAIN)].iterrows()) or '无') +
      '；其余样本外 E[tot]：' + '；'.join(f"{r.ticker} {r.rule} {pct(r.out_E_tot)}" for _, r in oos[oos.split.str.startswith('select<=') & ~oos.out_pass & oos.ticker.isin(MAIN)].iterrows()) + '。')
    A('')
    pr = port[(port.x == 0.10) & (port.target_dte == 30) & (port.basis == 'bid')]
    def P(defn, r):
        q = pr[(pr.definition == defn) & (pr.rule == r)]
        return q.iloc[0] if len(q) else None
    A('**6. 组合层**（13F 权重在 NVDA/INTC/MU/LITE/GOOGL 内归一，五只合计只占基金 ' + pct(P('uncond', 'R0').weight_in_13F, 1) +
      '；TSM 51.9% 无 2021 后期权数据，无法检验；覆盖 25%，x=10%，30d，bid；年化相对持有不动）：无条件 R0 / R1 ' +
      f"**{pct(P('uncond', 'R0').portfolio_ann_at_25pct_cover)} / {pct(P('uncond', 'R1').portfolio_ann_at_25pct_cover)}**（月 {pct(P('uncond', 'R0').portfolio_monthly_at_25pct_cover)} / {pct(P('uncond', 'R1').portfolio_monthly_at_25pct_cover)}；R0 年化按每期连续卖累加，是量级）；"
      f"ivrv63≥1.2 触发 {pct(P('ivrv63>=1.2', 'R0').portfolio_ann_at_25pct_cover)} / {pct(P('ivrv63>=1.2', 'R1').portfolio_ann_at_25pct_cover)}；"
      f"pct252≥80 触发 {pct(P('pct252>=80', 'R0').portfolio_ann_at_25pct_cover)} / {pct(P('pct252>=80', 'R1').portfolio_ann_at_25pct_cover)}；"
      f"每只各取事后最优定义（上界）{pct(P('best_per_name', 'R0').portfolio_ann_at_25pct_cover)} / {pct(P('best_per_name', 'R1').portfolio_ann_at_25pct_cover)}"
      f"（含 2025–26 cens：{pct(P('best_per_name', 'R0').portfolio_ann_at_25pct_cover_cens)} / {pct(P('best_per_name', 'R1').portfolio_ann_at_25pct_cover_cens)}）。")
    A('')
    prem_up = '、'.join(f"{tk} {pct(u10[tk].E_prem_bid)}→{pct(G(tk, 0.10, 30, 'ivrv63>=1.2').E_prem_bid)}" for tk in ['NVDA', 'MU', 'LITE'])
    tail0 = '/'.join(pct(u10[tk].cvar10_tot_R0_bid, 0) for tk in ['NVDA', 'MU', 'LITE'])
    tail1 = '/'.join(pct(u10[tk].cvar10_tot_R1_bid, 0) for tk in ['NVDA', 'MU', 'LITE'])
    mult0 = '/'.join(num(-u10[tk].cvar10_tot_R0_bid / u10[tk].E_prem_bid, 0) for tk in ['NVDA', 'MU', 'LITE'])
    mult1 = '/'.join(num(-u10[tk].cvar10_tot_R1_bid / u10[tk].E_prem_bid, 0) for tk in ['NVDA', 'MU', 'LITE'])
    intc = close['INTC'].dropna()
    intc_mult = intc.iloc[-1] / intc.loc['2025-01-01':].min()
    intc_low = intc.loc['2025-01-01':].idxmin().date()
    gv = {r: vm.loc[('GOOGL', r)] for r in RULES}
    g_ann = '/'.join(pct(gv[r].robust_best_E_tot * G('GOOGL', gv[r].robust_best_x, gv[r].robust_best_dte, gv[r].robust_best_def).ann_factor, 1) for r in RULES)
    rob = {tk: (int(vm.loc[(tk, 'R0')].n_robust_pass), int(vm.loc[(tk, 'R0')].n_robust_tested), int(vm.loc[(tk, 'R1')].n_robust_pass)) for tk in ['NVDA', 'MU', 'LITE']}
    nv = vm.loc[('NVDA', 'R0')]
    A(f'**7. 决策含义**：(i) MU/LITE 在两种买回规则下没有任何"期权贵"定义在稳健层通过（R0 {rob["MU"][0]}/{rob["MU"][1]}、{rob["LITE"][0]}/{rob["LITE"][1]}；R1 {rob["MU"][2]}、{rob["LITE"][2]}），样本外方向 1 全部深度为负；'
      f'NVDA 只有 {nv.robust_best_def}（call 比 put 贵且 30 日内无财报，触发率 {pct(G("NVDA", nv.robust_best_x, nv.robust_best_dte, nv.robust_best_def).trig_rate, 0)}）在 R0/R1 各 {rob["NVDA"][0]}/{rob["NVDA"][1]} 组通过，'
      f'靠的是被行权率从 {pct(nv.robust_best_P_assigned_uncond, 0)} 降到 {pct(nv.robust_best_P_assigned, 0)} 而不是权利金，分段样本只有 §5 所示的几十个，且样本外按 CI 下界选出的定义失败——是待验证的假设，不是可执行的结论。'
      f'损失由漂移决定：ivrv63≥1.2 触发只把 bid 权利金从 {prem_up}，而无条件下最差 10% 起点的平均 rel_total 为 R0 {tail0}、R1 {tail1}（NVDA/MU/LITE，每期占 S_t），相当于 {mult0}（R0）/ {mult1}（R1）期的权利金；'
      f'(ii) INTC R0 是唯一在大样本、多定义、样本外都为正的组合，但含 2025–26 的 cens 值对多数定义转负——它的"可行"依赖 INTC 从 {intc_low} 低点到 {LAST_DATE.date()} 涨 {num(intc_mult, 1)} 倍的行情不在完整样本内；'
      f'(iii) GOOGL 稳健层"通过"的定义每期只有 +{pct(gv["R0"].robust_best_E_tot)} / +{pct(gv["R1"].robust_best_E_tot)}（R0/R1），年化 slice {g_ann}，GOOGL 占基金 0.8%，可忽略；'
      '(iv) 权重 51.9% 的 TSM 无法检验。若仍要做，只有 INTC 的 R0 + 高 IV 百分位（pct252≥80/90）+ 60d 这一组合值得进 Phase B-2 做更严的检验；R1 在任何名字上都没有稳健为正的定义（INTC R1 稳健层 1/200，E=+0.4%）。')
    A('')

    # ---------- 1 无条件 ----------
    A('## 1. 无条件回测（所有有效报价起点）')
    A('')
    A('n = 完整 252 日终点样本数（括号：含 censored 的全部起点）；P(行权)=到期收盘 ≥K_adj；P(回K)=行权后 252 日内收盘 ≤K 的比例（窗口完整事件）；'
      'E[权]=bid 权利金均值（占 S_t；与 E[tot] 同一完整 horizon 样本，故 E[tot]=E[权]+E[rel]；全部起点的权利金均值见 `E_prem_bid_all`）；E[rel]=不含权利金的 relative_pnl；**E[tot]**=权利金+rel（每期，占 S_t），CI 为季度块 bootstrap；中位/p10 为 tot 分布；'
      '年化 = E[tot]×252/T̄（每期连续卖）；cens = 含 2025–26 未走完窗口、终点截到 2026-09-25 的均值。')
    A('')
    for dte in DTES:
        A(f'### target {dte}d（实际到期中位 ≈ {int(d[d.target_dte == dte].dte.median())} 日历日）')
        A('')
        A('| 名字 | x | n | P(行权) | P(回K) | E[权 bid] | E[权 mid] | R0 E[rel] | **R0 E[tot] bid** | CI | 中位/最差10%均 | 年化 | cens | R1 E[rel] | **R1 E[tot] bid** | CI | 年化 | cens | R0 tot mid | R1 tot mid |')
        A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
        for tk in TICKERS + ['ALL5']:
            for x in XS:
                q = grid[(grid.ticker == tk) & (grid.x == x) & (grid.target_dte == dte) & (grid.definition == 'uncond')]
                if not len(q):
                    continue
                r = q.iloc[0]
                A(f"| {tk} | {x:.0%} | {int(r.n_pnl)} ({int(r.n_trig)}) | {pct(r.P_assigned, 0)} | {pct(r.P_re252, 0)} | {pct(r.E_prem_bid)} | {pct(r.E_prem_mid)} | "
                  f"{pct(r.E_rel_R0)} | **{pct(r.E_tot_R0_bid)}** | {ci(r.ci_lo_R0_bid, r.ci_hi_R0_bid)} | {pct(r.med_tot_R0_bid)}/{pct(r.cvar10_tot_R0_bid, 0)} | {pct(r.ann_b2b_R0_bid, 1)} | {pct(r.E_tot_cens_R0_bid)} | "
                  f"{pct(r.E_rel_R1)} | **{pct(r.E_tot_R1_bid)}** | {ci(r.ci_lo_R1_bid, r.ci_hi_R1_bid)} | {pct(r.ann_b2b_R1_bid, 1)} | {pct(r.E_tot_cens_R1_bid)} | "
                  f"{pct(r.E_tot_R0_mid)} | {pct(r.E_tot_R1_mid)} |")
        A('')
    A('### 1.1 真实权利金 vs 盈亏平衡权利金')
    A('')
    A('BE_own = max(0, −E[rel]) 在本样本（2019–2025 起点、按报价日抽样）上的每期盈亏平衡权利金；BE_PhaseA = Phase A 非重叠 BE 月化 × T̄/21（2018–2026 逐日起点）。'
      '倍数 = E[bid] ÷ BE；≥1 才可能打平。')
    A('')
    A('| 名字 | dte | T̄ | n | E[bid] | E[mid] | BE R0 own | bid/BE | mid/BE | BE R1 own | bid/BE | mid/BE | BE R0 PhaseA | bid/BE | BE R1 PhaseA | bid/BE | P(行权) own/PhaseA |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for _, r in vsA[vsA.x == 0.10].sort_values(['target_dte', 'ticker']).iterrows():
        A(f"| {r.ticker} | {int(r.target_dte)} | {num(r.T_trading_mean, 1)} | {int(r.n_pnl)} | {pct(r.E_prem_bid)} | {pct(r.E_prem_mid)} | "
          f"{pct(r.BE_R0_own)} | {num(r.bid_over_BE_R0_own)} | {num(r.mid_over_BE_R0_own)} | {pct(r.BE_R1_own)} | {num(r.bid_over_BE_R1_own)} | {num(r.mid_over_BE_R1_own)} | "
          f"{pct(r.BE_R0_phaseA_per_period)} | {num(r.bid_over_BE_R0_phaseA)} | {pct(r.BE_R1_phaseA_per_period)} | {num(r.bid_over_BE_R1_phaseA)} | {pct(r.P_assigned_own, 0)}/{pct(r.P_assigned_phaseA, 0)} |")
    A('')
    A('（x=10% 之外的行见 `B1_vs_phaseA_BE.csv`。）')
    A('')

    # ---------- 2 条件触发 ----------
    A('## 2. 条件触发："期权贵"各定义下的 E[rel_total]（x=10%，30d，bid）')
    A('')
    A('触发率 = 触发起点/该信号可用起点；n = 触发子集完整 horizon 样本；Δ = 触发子集 E[tot] − 同信号可用样本的无条件 E[tot]，CI 用同一批季度块；'
      'P(行权) 触发 vs 无条件；财报 = 触发日 30 日内有财报的比例。加粗 = CI 下界 ≥ 0。`&noearn` = 同时剔除 30 日内有财报的起点。')
    A('')
    show_defs = ['uncond', 'pct252>=70', 'pct252>=80', 'pct252>=90', 'ivrv21>=1.0', 'ivrv21>=1.2', 'ivrv21>=1.5',
                 'ivrv63>=1.0', 'ivrv63>=1.2', 'ivrv63>=1.5', 'vrp>=0.05', 'vrp>=0.1', 'vrp>=0.15',
                 'skew>=0.0', 'skew>=0.02', 'skew>=0.05', 'term<=0',
                 'pct252>=80&ivrv21>=1.2', 'pct252>=80&ivrv63>=1.2', 'vrp>=0.05&skew>=0.0', 'ivrv63>=1.2&skew>=0.0', 'ivrv21>=1.2&ivrv63>=1.2', 'pct252>=80&term<=0',
                 'uncond&noearn', 'pct252>=80&noearn', 'ivrv63>=1.2&noearn', 'ivrv21>=1.2&noearn', 'vrp>=0.05&noearn', 'skew>=0.0&noearn']
    for tk in MAIN + ['ALL5']:
        A(f'### {tk}')
        A('')
        A('| 定义 | 触发率 | n | P(行权) 触/无 | 财报 | E[权] | **R0 E[tot]** | CI | Δ vs 无条件 [CI] | **R1 E[tot]** | CI | Δ vs 无条件 [CI] | R0 mid | R1 mid |')
        A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
        for name in show_defs:
            q = grid[(grid.ticker == tk) & (grid.x == 0.10) & (grid.target_dte == 30) & (grid.definition == name)]
            if not len(q):
                continue
            r = q.iloc[0]
            def bold(v, lo):
                s = pct(v)
                return f'**{s}**' if (not np.isnan(lo) and lo >= 0) else s
            A(f"| {name} | {pct(r.trig_rate, 0)} | {int(r.n_pnl)} | {pct(r.P_assigned, 0)}/{pct(r.P_assigned_uncond, 0)} | {pct(r.earn30_share, 0)} | {pct(r.E_prem_bid)} | "
              f"{bold(r.E_tot_R0_bid, r.ci_lo_R0_bid)} | {ci(r.ci_lo_R0_bid, r.ci_hi_R0_bid)} | {pct(r.diff_R0_bid)} {ci(r.diff_lo_R0_bid, r.diff_hi_R0_bid)} | "
              f"{bold(r.E_tot_R1_bid, r.ci_lo_R1_bid)} | {ci(r.ci_lo_R1_bid, r.ci_hi_R1_bid)} | {pct(r.diff_R1_bid)} {ci(r.diff_lo_R1_bid, r.diff_hi_R1_bid)} | "
              f"{pct(r.E_tot_R0_mid)} | {pct(r.E_tot_R1_mid)} |")
        A('')
    A('### 2.1 全网格扫描：任意 x / dte / 定义（bid；n ≥ 30、≥ 4 季度；不含 uncond&noearn）')
    A('')
    A('"通过" = CI 下界 ≥ 0；"通过且 cens≥0" = 同时含 2025–26 未走完起点（终点截到 2026-09-25）的均值也 ≥ 0；'
      f'稳健层 = n ≥ {ROBUST_N} 且跨 ≥ {ROBUST_Q} 季度且通过且 cens≥0。P(行权) 列 = 最优子集 / 无条件。')
    A('')
    A('| 名字 | 规则 | 组数 | 通过 | 通过且cens≥0 | 稳健层 组/通过 | 最优（按 CI 下界） | E[tot] [CI] | cens | n / 季 | 触发率 | P(行权) | 财报 | 稳健层最优 | E[tot] [CI] | cens |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for _, r in ver.iterrows():
        rb = (f"{r.robust_best_def} x={r.robust_best_x:.0%} {int(r.robust_best_dte)}d (n={int(r.robust_best_n_pnl)})" if r.robust_best_def else '—')
        A(f"| {r.ticker} | {r.rule} | {int(r.n_tested)} | {int(r.n_pass_ci)} | {int(r.n_pass_ci_and_cens)} | {int(r.n_robust_tested)}/{int(r.n_robust_pass)} | "
          f"{r.best_def} x={r.best_x:.0%} {int(r.best_dte)}d | {pct(r.best_E_tot)} {ci(r.best_ci_lo, r.best_ci_hi)} | {pct(r.best_E_tot_cens)} | {int(r.best_n_pnl)} / {int(r.best_n_q)} | "
          f"{pct(r.best_trig_rate, 0)} | {pct(r.best_P_assigned, 0)}/{pct(r.best_P_assigned_uncond, 0)} | {pct(r.best_earn30_share, 0)} | {rb} | "
          f"{pct(r.robust_best_E_tot)} {ci(r.robust_best_ci_lo, r.robust_best_ci_hi)} | {pct(r.robust_best_E_tot_cens)} |")
    A('')
    A(f'每个 (名字, 规则) 测试 ≈{int(ver.n_tested.median())} 个高度相关的组（同一信号族、相邻阈值、相邻 x），"通过组数"不能按独立检验解读；'
      '纯噪声下 5% 名义水平也会有约 2.5% 的组 CI 下界 ≥ 0，而且"没被行权"的小子集 rel_total ≡ 权利金 > 0，CI 必然在 0 之上。')
    A('')
    A('### 2.2 样本外检验：一段选最优定义，另一段评估（bid）')
    A('')
    A(f'切点 {OOS_SPLIT}。样本内在全部 x/dte/定义中按 CI 下界选最优（n_in ≥ 20、≥ 4 季度），样本外报告同一定义的 E[tot]、CI、cens（含 2025–26）与同期无条件 E[tot]；样本外通过 = CI 下界 ≥ 0 且 n ≥ 20。'
      '方向 1（≤2022 选、2023+ 测）是有意义的检验；方向 2 的测试段 2019–22 本身温和，多只名字无条件卖 call 也 ≈0 或为正，通过不说明条件有效。')
    A('')
    A('| 切分 | 名字 | 规则 | 样本内最优 | 样本内 E[tot] [CI下界] (n) | 样本外 E[tot] | CI | cens | n | P(行权) 触/无 | 样本外无条件 E[tot] | 样本外通过？ |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for _, r in oos.iterrows():
        A(f"| {r.split} | {r.ticker} | {r.rule} | {r.best_def} x={r.x:.0%} {int(r.target_dte)}d | {pct(r.in_E_tot)} [{pct(r.in_ci_lo)}] ({int(r.in_n)}) | {pct(r.out_E_tot)} | "
          f"{ci(r.out_ci_lo, r.out_ci_hi)} | {pct(r.out_E_tot_cens)} | {int(r.out_n)} | {pct(r.out_P_assigned, 0)}/{pct(r.out_P_assigned_uncond, 0)} | {pct(r.out_uncond_E_tot)} | {'**是**' if r.out_pass else '否'} |")
    A('')
    A('### 2.3 预设定义（信号任务事前推荐；x=10%）')
    A('')
    A('| 名字 | 规则 | ' + ' | '.join(f'{n} {dte}d' for n, _, dte in PRESPEC) + ' |')
    A('|---|---|' + '---|' * len(PRESPEC))
    for _, r in ver.iterrows():
        cells = []
        for name, _, dte in PRESPEC:
            k = f'{name}_{dte}'
            v = r[f'pre_{k}_E']
            cells.append('—' if np.isnan(v) else (f"{'**' if r[f'pre_{k}_pass'] else ''}{pct(v)}{'**' if r[f'pre_{k}_pass'] else ''} [{pct(r[f'pre_{k}_lo'])}, {pct(r[f'pre_{k}_hi'])}] cens {pct(r[f'pre_{k}_cens'])} n={int(r[f'pre_{k}_n'])}"))
        A(f"| {r.ticker} | {r.rule} | " + ' | '.join(cells) + ' |')
    A('')

    # ---------- 3 反向假设 ----------
    A('## 3. 反向假设：触发日是否集中在被穿越最多的段（x=10%，30d）')
    A('')
    A('regime 份额 = 触发日落在该段的比例（括号：无条件样本份额）；段内触发率 = 该段内触发日/该段起点；'
      'fwd42 ≥12% = 起点后 42 个交易日涨幅 ≥12% 的比例（**ex-post**，只作归因）；P(行权) 触发/无条件；财报 = 30 日内有财报占比。'
      '最右两列：剔除 30 日内有财报的起点后的 E[tot]（bid）与 CI 下界。')
    A('')
    A('| 名字 | 定义 | 触发率 | ' + ' | '.join(REG_NAMES) + ' | fwd42≥12% 触/无 | fwd42 均 触/无 | P(行权) 触/无 | 财报 触/无 | R0 E[tot] → 剔财报 [CI下界] | R1 E[tot] → 剔财报 [CI下界] |')
    A('|---|---|---|' + '---|' * len(REG_NAMES) + '---|---|---|---|---|---|')
    for _, r in rev[rev.ticker.isin(MAIN)].iterrows():
        cells = [f"{pct(r[f'share_{rg}'], 0)} ({pct(r[f'share_uncond_{rg}'], 0)}) 率{pct(r[f'rate_in_{rg}'], 0)}" for rg in REG_NAMES]
        A(f"| {r.ticker} | {r.definition} | {pct(r.trig_rate, 0)} | " + ' | '.join(cells) +
          f" | {pct(r.P_fwd42_ge12, 0)}/{pct(r.P_fwd42_ge12_uncond, 0)} | {pct(r.fwd42_mean, 1)}/{pct(r.fwd42_mean_uncond, 1)} | {pct(r.P_assigned, 0)}/{pct(r.P_assigned_uncond, 0)} | "
          f"{pct(r.earn30_share, 0)}/{pct(r.earn30_share_uncond, 0)} | {pct(r.E_tot_R0_bid)} → {pct(r.E_tot_R0_bid_noearn)} [{pct(r.ci_lo_R0_bid_noearn)}] | "
          f"{pct(r.E_tot_R1_bid)} → {pct(r.E_tot_R1_bid_noearn)} [{pct(r.ci_lo_R1_bid_noearn)}] |")
    A('')

    # ---------- 4 财报分层 ----------
    A('## 4. 财报分层（到期前是否跨财报，`earnings_in_window`；无条件；bid）')
    A('')
    A('| 名字 | dte | 跨财报 | n | P(行权) | E[权 bid] | E[权 mid] | 合约 IV 均 | R0 E[rel] | R0 E[tot] | R1 E[rel] | R1 E[tot] | R0 tot mid | R1 tot mid |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for _, r in earn[(earn.x == 0.10)].sort_values(['target_dte', 'ticker', 'earnings_in_window']).iterrows():
        A(f"| {r.ticker} | {int(r.target_dte)} | {'是' if r.earnings_in_window else '否'} | {int(r.n)} | {pct(r.P_assigned, 0)} | {pct(r.E_prem_bid)} | {pct(r.E_prem_mid)} | {pct(r.iv_mean, 0)} | "
          f"{pct(r.E_rel_R0)} | {pct(r.E_tot_R0_bid)} | {pct(r.E_rel_R1)} | {pct(r.E_tot_R1_bid)} | {pct(r.E_tot_R0_mid)} | {pct(r.E_tot_R1_mid)} |")
    A('')

    # ---------- 5 regime ----------
    A('## 5. 分 regime：最优定义与推荐定义的 E[rel_total]（bid；regime 按起点 t）')
    A('')
    A('格子 = E[tot]（完整 horizon）[n]；2025–今 用 cens（终点截到 2026-09-25）。best = §2.1 中按 CI 下界选出的定义（事后选择）。')
    A('')
    for r_ in RULES:
        A(f'### {r_}')
        A('')
        A('| 名字 | 定义 | x/dte | ' + ' | '.join(REG_NAMES) + ' | 符号一致？ |')
        A('|---|---|---|' + '---|' * len(REG_NAMES) + '---|')
        sub = reg[reg.rule == r_]
        for (tk, pick, name, x, dte), g in sub.groupby(['ticker', 'pick', 'definition', 'x', 'target_dte'], sort=False):
            if tk not in MAIN:
                continue
            cells, signs = [], []
            for rg in REG_NAMES:
                q = g[g.regime == rg]
                if not len(q) or q.iloc[0].n_trig == 0:
                    cells.append('—'); continue
                q = q.iloc[0]
                if rg == '2025-今' or q.n_pnl < 0.5 * q.n_trig:
                    cells.append(f"{pct(q.E_tot_bid_cens)} cens [{int(q.n_trig)}]")
                    if q.n_trig >= 10: signs.append(np.sign(q.E_tot_bid_cens))
                else:
                    cells.append(f"{pct(q.E_tot_bid)} [{int(q.n_pnl)}]")
                    if q.n_pnl >= 10: signs.append(np.sign(q.E_tot_bid))
            cons = '是(+)' if signs and all(s > 0 for s in signs) else ('是(−)' if signs and all(s < 0 for s in signs) else '否')
            A(f"| {tk} | {name} ({pick}) | {x:.0%}/{int(dte)} | " + ' | '.join(cells) + f' | {cons} |')
        A('')

    # ---------- 6 组合 ----------
    A('## 6. 组合层（13F 权重，5 只内归一；覆盖 25%；年化相对持有不动）')
    A('')
    A('年化 slice 流 = Σ w_i × E[tot_i|触发] × 触发率_i × 252/T̄_i（只在触发时卖、一次一张）；组合 = ×25%；月 = 年化/12（与 Phase A 的"组合月拖累"同口径）。'
      '这是把每个起点的 252 日终点结果按期数累加，R0 下被行权的 slice 实际持现金、不能再卖，真实可卖期数更少，R0 年化数字是量级而非精确值；R1 每期都买回、可连续卖，年化口径准确。'
      'best_per_name = 每只各取 §2.1 的最优定义（事后选择，上界）。CI 按各名字 CI 端点加权（忽略跨名字相关，偏窄）。')
    A('')
    A('| dte | x | 规则 | 口径 | 定义 | 加权触发率 | 加权 E[tot]/期 | 年化 slice（连续卖） | 年化 slice（触发流） | **组合年化 @25%** | 组合月 | CI | 含 2025–26 cens |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for _, r in port[port.x == 0.10].iterrows():
        A(f"| {int(r.target_dte)} | {r.x:.0%} | {r.rule} | {r.basis} | {r.definition} | {pct(r.trig_rate_weighted, 0)} | {pct(r.E_tot_weighted_per_period)} | "
          f"{pct(r.ann_slice_backtoback, 1)} | {pct(r.ann_slice_flow, 2)} | **{pct(r.portfolio_ann_at_25pct_cover, 2)}** | {pct(r.portfolio_monthly_at_25pct_cover, 2)} | {ci(r.portfolio_ann_at_25pct_cover_lo, r.portfolio_ann_at_25pct_cover_hi, 2)} | {pct(r.portfolio_ann_at_25pct_cover_cens, 2)} |")
    A('')

    # ---------- 7 结论表 ----------
    A('## 7. 结论表 verdict_per_name（bid 口径）')
    A('')
    A('三层判据：**any** = 任意 x/dte/定义、n ≥ 30、≥ 4 季度、CI 下界 ≥ 0（用户原问题，事后选择）；'
      f'**robust** = 另加 n ≥ {ROBUST_N}、≥ {ROBUST_Q} 季度、含 2025–26 的 cens 均值 ≥ 0；**prespec** = 事前推荐定义（§2.3）任一通过；**OOS** = §2.2 两个方向都通过。')
    A('')
    A('| 名字 | 规则 | 无条件 E[tot] x10/30d [CI]；cens | any | 最优定义 | E[tot] [CI]；cens | 差距（CI 下界） | robust | prespec | OOS（≤22→23+ / 23+→≤22） |')
    A('|---|---|---|---|---|---|---|---|---|---|')
    for _, r in ver.iterrows():
        o1 = oos[(oos.ticker == r.ticker) & (oos.rule == r.rule) & oos.split.str.startswith('select<=')]
        o2 = oos[(oos.ticker == r.ticker) & (oos.rule == r.rule) & oos.split.str.startswith('select>')]
        o = lambda q: ('是' if q.iloc[0].out_pass else '否') if len(q) else '—'
        A(f"| {r.ticker} | {r.rule} | {pct(r.uncond_E_tot_x10_30d)} {ci(r.uncond_ci_lo_x10_30d, r.uncond_ci_hi_x10_30d)}；{pct(r.uncond_E_tot_cens_x10_30d)} | {'**是**' if r.passes_any else '否'} ({int(r.n_pass_ci)}/{int(r.n_tested)}) | "
          f"{r.best_def} x={r.best_x:.0%} {int(r.best_dte)}d n={int(r.best_n_pnl)} | {pct(r.best_E_tot)} {ci(r.best_ci_lo, r.best_ci_hi)}；{pct(r.best_E_tot_cens)} | {pct(r.best_ci_lo)} | "
          f"{'**是**' if r.passes_robust else '否'} ({int(r.n_robust_pass)}/{int(r.n_robust_tested)}) | {'**是**' if r.passes_prespec_any else '否'} | {o(o1)} / {o(o2)} |")
    A('')

    # ---------- 附 ----------
    A('## 附 A. TSM（仅 2019-05 → 2020-12，172 个交易日，价差中位 52%）')
    A('')
    t = grid[(grid.ticker == 'TSM') & (grid.definition == 'uncond')]
    A('| x | dte | n | P(行权) | E[bid] | E[mid] | R0 E[tot] bid [CI] | R1 E[tot] bid [CI] | R0 mid | R1 mid |')
    A('|---|---|---|---|---|---|---|---|---|---|')
    for _, r in t.iterrows():
        A(f"| {r.x:.0%} | {int(r.target_dte)} | {int(r.n_pnl)} | {pct(r.P_assigned, 0)} | {pct(r.E_prem_bid)} | {pct(r.E_prem_mid)} | {pct(r.E_tot_R0_bid)} {ci(r.ci_lo_R0_bid, r.ci_hi_R0_bid)} | "
          f"{pct(r.E_tot_R1_bid)} {ci(r.ci_lo_R1_bid, r.ci_hi_R1_bid)} | {pct(r.E_tot_R0_mid)} | {pct(r.E_tot_R1_mid)} |")
    A('')
    A('TSM 样本只覆盖 2019–20（含 2020 疫情段），且 2021 起无 ADR 期权链；条件触发结果见 `B1_conditional_grid.csv`（ticker=TSM），只作描述。')
    A('')
    A('## 附 B. 口径与诚实标注')
    A('')
    qc = d.groupby(['ticker']).apply(lambda g: pd.Series(dict(P_assigned_strikeadj=g.assigned.mean(), P_assigned_altK=g.assigned_altK.mean(), n=len(g))))
    A('- **K_adj 口径**：主口径 strike×adj_factor（滚动中位拆股因子）。对照 close_adj×strike/spot（含 parity 快照噪声）的 P(行权)：' +
      '；'.join(f"{tk} {pct(qc.loc[tk].P_assigned_strikeadj, 1)} vs {pct(qc.loc[tk].P_assigned_altK, 1)}" for tk in TICKERS) + '。差异不改变任何结论。')
    A('- **起点稀疏且不均**：2019 周频、2020–23 每周约 3 天、2024 年中起逐日；均值被 2024–25 加权更重。相邻起点的结果窗口高度重叠，有效样本约 n×T̄/252。')
    A(f'- **CI**：季度块（91 天）bootstrap，块长 ≥ 期限但 < 252 日结果窗口，CI 偏窄；触发子集只落在少数季度时 CI 由这几个季度决定。')
    A('- **权利金**：bid 口径 = 卖方按买价成交（保守）；mid 为上界。GOOGL/LITE/TSM 价差宽，bid 比 mid 低 9%/16%/32%。权利金 = bid/parity 现价（快照），与 S_t=收盘 尺度差 <1%。')
    A('- **censored**：2025-08 之后的起点没有完整 252 日终点，主表不含；cens 列把终点截到 2026-09-25，只表示"到目前为止"。2025–26 是 MU/LITE 的抛物线段，主表低估该段代价。')
    A('- **财报日**：`earnings_in_30d` 用事后确认的实际财报日（实时只知节律与提前 2–4 周公告），轻微前视；只影响 `&noearn` 变体与分层。')
    A('- **多重比较**：§2.1/§7 的"最优定义"是在数十个相关组里事后挑出的，其 CI 不是独立检验的 CI；结论表把"没有一组通过"读作强证据、把"少数组通过"读作弱证据。')
    A('- **组合层**：只覆盖基金 38.5% 的名字（TSM 51.9% 缺席）；触发流年化假设触发日可持续卖出、一次一张；忽略跨名字相关。')
    A('- 复权价含分红再投资，与 Phase A 一致；未计现金利息、交易成本、税。K_adj 用 t 日因子而非 e 日因子，等于把 t→e 的分红计入被行权判定，'
      '核查（verify_phaseB1）显示 x=10% 30d 全样本只翻转 NVDA 7、LITE 3、INTC 1 个起点，P(行权) 变化 ≤0.6 pt，不影响任何数字的第二位。')
    va10 = vsA[(vsA.x == 0.10) & (vsA.target_dte == 30)].set_index('ticker')
    A('- **E[权] 样本口径（核查修正 2026-09-27）**：所有 E_prem / bid÷BE 与 E[tot]、E[rel] 同用完整 252 日终点样本；此前版本 E_prem 取全部触发起点（含 2025–26 censored 高 IV 段），'
      '使 x=10% 30d 的 bid÷BE 被高估（旧→新：R0 ' +
      '、'.join(f"{tk} {num(va10.loc[tk].E_prem_bid_all / va10.loc[tk].BE_R0_own)}→{num(va10.loc[tk].bid_over_BE_R0_own)}" for tk in MAIN) + '；R1 ' +
      '、'.join(f"{tk} {num(va10.loc[tk].E_prem_bid_all / va10.loc[tk].BE_R1_own)}→{num(va10.loc[tk].bid_over_BE_R1_own)}" for tk in MAIN) + '）。方向不变。')
    (OUT / 'B1_options_expensive_backtest.md').write_text('\n'.join(L), encoding='utf-8')


# ----------------------------------------------------------------------------------------------
def main():
    import time
    t0 = time.time()
    d = build_detail()
    print(f'detail: {len(d):,} rows, has_end {int(d.has_end.sum()):,}, has_signal {int(d.has_signal.sum()):,}  ({time.time() - t0:.0f}s)')
    dout = d.copy()
    for c in ['date', 'expiry', 'end_date']:
        dout[c] = dout[c].dt.strftime('%Y-%m-%d')
    dout.to_csv(OUT / 'B1_detail.csv', index=False, float_format='%.6g')

    grid = run_grid(d)
    print(f'grid: {len(grid):,} rows ({time.time() - t0:.0f}s)')
    grid.to_csv(OUT / 'B1_conditional_grid.csv', index=False, float_format='%.6g')
    grid[grid.definition == 'uncond'].to_csv(OUT / 'B1_uncond_summary.csv', index=False, float_format='%.6g')

    vsA = vs_phaseA(grid); vsA.to_csv(OUT / 'B1_vs_phaseA_BE.csv', index=False, float_format='%.6g')
    earn = earnings_split(d); earn.to_csv(OUT / 'B1_earnings_split.csv', index=False, float_format='%.6g')
    rev = reverse_hypothesis(d, grid); rev.to_csv(OUT / 'B1_reverse_hypothesis.csv', index=False, float_format='%.6g')
    ver = verdict(grid); ver.to_csv(OUT / 'B1_verdict.csv', index=False, float_format='%.6g')
    reg = regime_table(d, grid, ver); reg.to_csv(OUT / 'B1_regime_best.csv', index=False, float_format='%.6g')
    port = portfolio(grid, ver); port.to_csv(OUT / 'B1_portfolio.csv', index=False, float_format='%.6g')
    # 样本外：≤2022 选、2023+ 测；反向 2023+ 选、≤2022 测
    split = pd.Timestamp(OOS_SPLIT)
    g_early = run_grid(d[d.date <= split]); g_late = run_grid(d[d.date > split])
    oos = pd.concat([oos_test(g_early, g_late, f'select<= {OOS_SPLIT} / test >'), oos_test(g_late, g_early, f'select> {OOS_SPLIT} / test <=')],
                    ignore_index=True)
    oos.to_csv(OUT / 'B1_oos.csv', index=False, float_format='%.6g')
    print(f'oos done ({time.time() - t0:.0f}s)')
    write_report(d, grid, vsA, earn, rev, reg, port, ver, oos)
    print(f'done ({time.time() - t0:.0f}s)')
    print(ver[['ticker', 'rule', 'n_tested', 'n_pass_ci', 'n_pass_ci_and_cens', 'uncond_E_tot_x10_30d', 'best_def', 'best_x', 'best_dte', 'best_E_tot', 'best_ci_lo',
               'best_E_tot_cens', 'best_n_pnl', 'passes_any', 'n_robust_tested', 'n_robust_pass', 'robust_best_def', 'robust_best_E_tot', 'robust_best_ci_lo', 'robust_best_E_tot_cens', 'passes_prespec_any']].to_string())
    print(oos[['split', 'ticker', 'rule', 'best_def', 'x', 'target_dte', 'in_n', 'in_E_tot', 'in_ci_lo', 'out_n', 'out_E_tot', 'out_ci_lo', 'out_ci_hi', 'out_E_tot_cens', 'out_uncond_E_tot', 'out_pass']].to_string())


if __name__ == '__main__':
    main()
