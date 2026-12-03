#!/usr/bin/env python3
"""
OPT-06：Phase A 任务 B（被行权后等回落买回）的删失与生存口径。

为什么有这个脚本：
  phaseA_B_breach_reentry.py 的主口径 BE 只用 has_end 样本（t+T+252 完整），2025-08 之后每只约 250 个起点被丢掉
  （complete-case）；P(re63) 与 P(re252) 各自只要求本窗口可观测，分母不是同一批事件，出现 P63 > P252 的格子。
  本脚本不改原脚本、不重跑价格、不覆盖 v4 引用的 summary CSV，只读明细重算三种口径并列：
    1) complete-case BE（= 原 breakeven_monthly，复现用）
    2) 删失盯市 BE：终点截到样本最后交易日（2026-09-25），未回补的按该日盯市（= 原 breakeven_monthly_censored）
    3) Kaplan–Meier 回补概率（63/126/252 日）：全部行权事件入样，至今未回补的在"到期后可观测天数"处删失
  另给：删失计数、同一队列（re252 非空）上的 P63/P126、R1（到期立即买回）在删失盯市口径下的 BE。
  注意：删失集中在 2025–26 抛物线段，属于信息性删失，KM 也不是无偏估计；三种口径并列，风险表述取最不利者或给区间。

输入（只读）：
  research/phaseA/B_breach_reentry_detail.csv   逐 (ticker,t,x,T) 明细（wait_days、re63/126/252、relative_pnl*）
  data/prices_close.csv                         用于 KM 的可观测天数（n−1−e）与 R1 删失盯市
  research/phaseB/B1_detail.csv                 B-1 同法处理（PLAN OPT-06：B-1 明细有 wait_days）
  research/phaseA/B_breach_reentry_summary.csv  只用于复现核对
输出：
  research/phaseA/B_breach_reentry_censor.csv   每个 ticker×x×T 一行
  research/phaseB/B1_censor_km.csv              B-1：每个 ticker×x×target_dte 一行（KM、删失计数、同队列 P63）
  research/phaseA/B_censoring.md                简短说明（表内数字由本脚本写入）
复现检查不通过时以非零码退出。
"""
import sys
import hashlib
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
PA = ROOT / 'research' / 'phaseA'
PB = ROOT / 'research' / 'phaseB'
DETAIL = PA / 'B_breach_reentry_detail.csv'
SUMMARY = PA / 'B_breach_reentry_summary.csv'
OUT = PA / 'B_breach_reentry_censor.csv'
B1_DETAIL = PB / 'B1_detail.csv'
B1_OUT = PB / 'B1_censor_km.csv'

TICKERS = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC', 'CRWV', 'NBIS', 'LITE', 'CBRS', 'SOXX', 'SMH']
HS = [63, 126, 252]
HORIZON = 252
TOL_PP = 0.005          # 复现容差 0.5 个百分点

close = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)


# ------------------------------------------------------------------------------------------
# 工具
# ------------------------------------------------------------------------------------------
def be_monthly(mean_rel, T):
    """每期平均相对盈亏 -> 月化盈亏平衡权利金（与原脚本一致：max(0,-mean)*21/T）。"""
    return np.nan if pd.isna(mean_rel) else max(0.0, -mean_rel) * 21.0 / T


def phase_mean(g, col):
    """非重叠口径：每 T 个交易日一个起点，T 个相位各自求均值再平均（与原 summarize_nonoverlap 同法；截断在平均之后）。"""
    T = int(g['T'].iloc[0])
    ph = (g.i - g.i.min()) % T
    v = g[col]
    m = v.groupby(ph).apply(lambda s: s.dropna().mean() if s.notna().any() else np.nan)
    return m.mean(skipna=True)


def km_curve(dur, event, hs):
    """Kaplan–Meier：dur=事件或删失时间（交易日），event=是否观测到回补。返回 {h: P(回补 ≤ h)} 与 {h: h 处仍在风险集的个数}。
    同一时点先算事件、后算删失（标准约定）。"""
    dur = np.asarray(dur, float)
    event = np.asarray(event, bool)
    t_ev = np.unique(dur[event])
    surv = 1.0
    out, at_risk = {}, {}
    hs = sorted(hs)
    k = 0
    for t in t_ev:
        while k < len(hs) and hs[k] < t:
            out[hs[k]] = 1.0 - surv
            at_risk[hs[k]] = int((dur >= hs[k]).sum())
            k += 1
        n_r = (dur >= t).sum()
        d_t = ((dur == t) & event).sum()
        surv *= 1.0 - d_t / n_r
    while k < len(hs):
        out[hs[k]] = 1.0 - surv
        at_risk[hs[k]] = int((dur >= hs[k]).sum())
        k += 1
    # 最后一个观测是删失且 h 处已无人在风险集：S(h) 不可估（如 CBRS），置 NaN；S 已降到 0 的（全部回补）保留
    for h in hs:
        if at_risk[h] == 0 and out[h] < 1.0 - 1e-12:
            out[h] = np.nan
    return out, at_risk


def grade(r):
    """RESEARCH_FINDINGS §4.2.2 判据：BE/BS ≤1.0 可达、1.0–1.5 待检验、>1.5 不可达。"""
    if pd.isna(r):
        return ''
    return '可达' if r <= 1.0 else ('待检验' if r <= 1.5 else '不可达')


# ------------------------------------------------------------------------------------------
# Phase A
# ------------------------------------------------------------------------------------------
def enrich_phaseA(d):
    """补到期后可观测天数 avail（KM 删失时间），并按价格重算 R1 删失盯市 rel_imm_cens（行权日恰为最后交易日的事件与 v4 一样不计入）。"""
    parts = []
    for tk, g in d.groupby('ticker', sort=False):
        c = close[tk].dropna()
        cv = c.values.astype(float)
        n = len(cv)
        g = g.copy()
        i = g.i.values
        # 明细的 i 是 close[tk].dropna() 上的位置：核对日期与 S
        assert (c.index[i] == pd.to_datetime(g.date).values).all(), f'{tk}: i 与日期不对应'
        assert np.allclose(g.S.values, cv[i], rtol=1e-6, atol=1e-6), f'{tk}: S 与 prices_close 不一致（价格文件可能已被改写）'
        e = i + g['T'].values
        ok = g.has_exp.values
        e_c = np.minimum(e, n - 1)
        Ec = np.minimum(e + HORIZON, n - 1)
        g['avail'] = np.where(ok, (n - 1) - e, np.nan)                  # 到期后可观测交易日数
        S = cv[i]
        K = S * (1.0 + g.x.values)
        imm_c = (K / cv[e_c] - 1.0) * cv[Ec] / S                        # R1：到期按 close_e 买回，终点截到 Ec 盯市
        asg = g.assigned.values == 1
        # 与等回落删失版同样本（relative_pnl_censored 非空），未被行权记 0
        g['rel_imm_cens'] = np.where(g.relative_pnl_censored.notna(), np.where(asg, imm_c, 0.0), np.nan)
        # 复核：完整终点样本上按价格重算的 R1 与明细 relative_pnl_immediate 一致
        full = g.relative_pnl_immediate.notna().values
        imm_full = np.where(asg, (K / cv[e_c] - 1.0) * cv[np.minimum(e + HORIZON, n - 1)] / S, 0.0)
        assert np.allclose(imm_full[full], g.relative_pnl_immediate.values[full], atol=2e-6), f'{tk}: R1 重算与明细不符'
        parts.append(g)
    return pd.concat(parts).sort_index()


def summarize_cell(g):
    T = int(g['T'].iloc[0])
    r = {}
    e = g[g.has_exp]
    a = e[e.assigned == 1]
    r['n_start'] = len(e)
    r['n_assigned'] = len(a)
    r['P_assigned'] = e.assigned.mean() if len(e) else np.nan
    # ---- BE：complete-case vs 删失盯市（R0 等回落 / R1 立即买回） ----
    cc = g[g.relative_pnl.notna()]
    ce = g[g.relative_pnl_censored.notna()]
    r['n_pnl_cc'] = len(cc)
    r['n_pnl_cens'] = len(ce)
    r['n_pnl_added_by_cens'] = len(ce) - len(cc)
    added = ce[~ce.has_end]
    r['n_added_assigned'] = int((added.assigned == 1).sum())
    r['n_added_assigned_not_reentered'] = int(((added.assigned == 1) & added.wait_days.isna()).sum())
    r['last_start_cc'] = cc.date.max() if len(cc) else ''
    r['last_start_cens'] = ce.date.max() if len(ce) else ''
    r['be_R0_cc'] = be_monthly(cc.relative_pnl.mean(), T) if len(cc) else np.nan
    r['be_R0_cens'] = be_monthly(ce.relative_pnl_censored.mean(), T) if len(ce) else np.nan
    r['be_R0_cc_nonoverlap'] = be_monthly(phase_mean(g, 'relative_pnl'), T) if len(cc) else np.nan
    r['be_R0_cens_nonoverlap'] = be_monthly(phase_mean(g, 'relative_pnl_censored'), T) if len(ce) else np.nan
    r['be_R1_cc'] = be_monthly(cc.relative_pnl_immediate.mean(), T) if len(cc) else np.nan
    r['be_R1_cens'] = be_monthly(ce.rel_imm_cens.mean(), T) if len(ce) else np.nan
    r['be_R1_cc_nonoverlap'] = be_monthly(phase_mean(g, 'relative_pnl_immediate'), T) if len(cc) else np.nan
    r['be_R1_cens_nonoverlap'] = be_monthly(phase_mean(g, 'rel_imm_cens'), T) if len(ce) else np.nan
    r['be_R0_worst'] = np.nanmax([r['be_R0_cc'], r['be_R0_cens']]) if len(ce) else np.nan
    r['be_R1_worst'] = np.nanmax([r['be_R1_cc'], r['be_R1_cens']]) if len(ce) else np.nan
    for tag in ['cc', 'cens']:
        r0, r1 = r[f'be_R0_{tag}'], r[f'be_R1_{tag}']
        r[f'ratio_R0_over_R1_{tag}'] = r0 / r1 if (pd.notna(r1) and r1 > 0) else np.nan
        r[f'share_from_wait_{tag}'] = 1.0 - r1 / r0 if (pd.notna(r0) and r0 > 0 and pd.notna(r1)) else np.nan
    # BS 参考权利金（全部 has_exp 起点，同原 bs_rv_premium_monthly）与可达性
    r['bs_rv_premium_monthly'] = e.bs_rv_premium.mean() * 21.0 / T if len(e) else np.nan
    for tag in ['cc', 'cens']:
        bs = r['bs_rv_premium_monthly']
        r[f'be_R1_over_bs_{tag}'] = r[f'be_R1_{tag}'] / bs if (pd.notna(bs) and bs > 0) else np.nan
    for tag in ['cc', 'cens', 'worst']:
        bs = r['bs_rv_premium_monthly']
        r[f'be_over_bs_{tag}'] = r[f'be_R0_{tag}'] / bs if (pd.notna(bs) and bs > 0) else np.nan
        r[f'grade_{tag}'] = grade(r[f'be_over_bs_{tag}'])
    # ---- 回补概率：complete-case（原口径，各窗口分母不同） ----
    for h in HS:
        v = a[f're{h}'].dropna()
        r[f'P_re{h}_cc'] = v.mean() if len(v) else np.nan
        r[f'n_re{h}_cc'] = len(v)
    # ---- 同一队列（re252 非空）上的 P63/P126 ----
    coh = a[a.re252.notna()]
    r['n_cohort252'] = len(coh)
    for h in [63, 126]:
        r[f'P_re{h}_samecohort'] = (coh.wait_days <= h).mean() if len(coh) else np.nan   # wait NaN -> False
    r['P_re252_samecohort'] = coh.re252.mean() if len(coh) else np.nan
    # ---- KM ----
    if len(a):
        obs = a.wait_days.notna().values
        dur = np.where(obs, a.wait_days.values, a.avail.values)
        assert (a.wait_days[obs] <= a.avail[obs]).all()
        km, risk = km_curve(dur, obs, HS)
    else:
        obs = np.array([], bool)
        km, risk = {h: np.nan for h in HS}, {h: 0 for h in HS}
    for h in HS:
        r[f'P_re{h}_km'] = km[h]
        r[f'n_at_risk_{h}_km'] = risk[h]
    # ---- 删失计数 ----
    r['n_not_reentered_to_date'] = int((~obs).sum())                      # 截至最后交易日仍未回补（含窗口已完整者）
    for h in HS:
        # h 日时状态未知：未回补且可观测天数 < h
        r[f'n_censored_before_{h}'] = int(((~obs) & (a.avail.values < h)).sum()) if len(a) else 0
    # 与裁判 A 表"2025 年起的事件中仍删失的个数"同口径：2025 年起的行权事件中至今未回补的个数
    r['n_not_reentered_start2025'] = int(((~obs) & (a.date.values >= '2025-01-01')).sum()) if len(a) else 0
    r['P_re252_worst'] = np.nanmin([r['P_re252_cc'], r['P_re252_km']]) if len(a) else np.nan
    return pd.Series(r)


def run_phaseA():
    d = pd.read_csv(DETAIL)
    d = enrich_phaseA(d)
    rows = []
    for (tk, x, T), g in d.groupby(['ticker', 'x', 'T'], sort=False):
        s = summarize_cell(g)
        rows.append(pd.concat([pd.Series({'ticker': tk, 'x': x, 'T': T}), s]))
    out = pd.DataFrame(rows)
    out['ticker'] = pd.Categorical(out.ticker, TICKERS, ordered=True)
    out = out.sort_values(['ticker', 'T', 'x']).reset_index(drop=True)
    out['ticker'] = out.ticker.astype(str)
    return d, out


# ------------------------------------------------------------------------------------------
# B-1（真实 bid；只补 KM、删失计数、同队列 P63；E_tot_cens 已在 B1_uncond_summary 中）
# ------------------------------------------------------------------------------------------
def run_B1():
    b = pd.read_csv(B1_DETAIL, parse_dates=['date', 'expiry'])
    parts = []
    for tk, g in b.groupby('ticker', sort=False):
        c = close[tk].dropna()
        n = len(c)
        g = g.copy()
        i = c.index.get_indexer(g.date)
        assert (i >= 0).all()
        e = np.searchsorted(c.index.values, g.expiry.values, side='right') - 1
        assert (e - i == g.T_trading.values).all(), f'{tk}: B-1 到期索引与 T_trading 不符'
        g['avail'] = (n - 1) - e
        parts.append(g)
    b = pd.concat(parts)
    rows = []
    for (tk, x, dte), g in b.groupby(['ticker', 'x', 'target_dte'], sort=False):
        a = g[g.assigned == 1]
        r = {'ticker': tk, 'x': x, 'target_dte': dte, 'n_start': len(g), 'n_assigned': len(a)}
        v = a.re252.dropna()
        r['P_re252_cc'] = v.mean() if len(v) else np.nan
        r['n_re252_cc'] = len(v)
        coh = a[a.re252.notna()]
        r['P_re63_samecohort'] = (coh.wait_days <= 63).mean() if len(coh) else np.nan
        if len(a):
            obs = a.wait_days.notna().values
            dur = np.where(obs, a.wait_days.values, a.avail.values)
            assert (a.wait_days[obs] <= a.avail[obs]).all()
            km, risk = km_curve(dur, obs, HS)
        else:
            obs = np.array([], bool)
            km, risk = {h: np.nan for h in HS}, {h: 0 for h in HS}
        for h in HS:
            r[f'P_re{h}_km'] = km[h]
        r['n_at_risk_252_km'] = risk[252]
        r['n_not_reentered_to_date'] = int((~obs).sum())
        for h in HS:
            r[f'n_censored_before_{h}'] = int(((~obs) & (a.avail.values < h)).sum()) if len(a) else 0
        r['P_re252_worst'] = np.nanmin([r['P_re252_cc'], r['P_re252_km']]) if len(a) else np.nan
        # 两种终点口径的每笔总回报（bid），便于并列；与 B1_uncond_summary 的 E_tot_*_bid / E_tot_cens_*_bid 对应
        he = g[g.has_end]
        for rule in ['R0', 'R1']:
            r[f'E_tot_{rule}_bid_cc'] = (he.premium_bid_pct + he[f'rel_{rule}']).mean() if len(he) else np.nan
            r[f'E_tot_{rule}_bid_cens'] = (g.premium_bid_pct + g[f'rel_{rule}_cens']).mean()
        r['n_pnl_cc'] = len(he)
        rows.append(r)
    return pd.DataFrame(rows).sort_values(['ticker', 'target_dte', 'x']).reset_index(drop=True)


# ------------------------------------------------------------------------------------------
# 复现检查
# ------------------------------------------------------------------------------------------
def checks(out, b1):
    fails, lines = [], []

    def log(t):
        print(t)
        lines.append(t)

    summ = pd.read_csv(SUMMARY)
    m = out.merge(summ, on=['ticker', 'x', 'T'], how='left', validate='1:1', suffixes=('', '_v4'))

    # 明细 CSV 的 relative_pnl 等列已四舍五入到 6 位小数，故容差 1e-6
    def cmp(col_new, col_old, tol=1e-6, label=None):
        diff = (m[col_new] - m[col_old]).abs()
        both = m[col_new].notna() & m[col_old].notna()
        nan_mismatch = (m[col_new].isna() != m[col_old].isna()).sum()
        mx = diff[both].max() if both.any() else 0.0
        ok = (mx <= tol) and nan_mismatch == 0
        log(f'  [{"OK" if ok else "FAIL"}] {label or col_new} vs summary.{col_old}: max|Δ|={mx:.2e}, NaN 不一致 {nan_mismatch}')
        if not ok:
            fails.append(f'{col_new} vs {col_old}')

    log('== 与 v4 summary CSV 逐格复现（同一明细、同一公式） ==')
    cmp('be_R0_cc', 'breakeven_monthly')
    cmp('be_R0_cens', 'breakeven_monthly_censored')
    cmp('be_R1_cc', 'breakeven_monthly_immediate')
    cmp('be_R0_cc_nonoverlap', 'no_breakeven_monthly')
    cmp('P_re63_cc', 'P_re63')
    cmp('P_re126_cc', 'P_re126')
    cmp('P_re252_cc', 'P_re252')
    cmp('bs_rv_premium_monthly', 'bs_rv_premium_monthly_v4')
    # 原 no_breakeven_monthly_censored 在相位内先截断再平均（有向上偏差）；本 CSV 截断在平均之后，只在有正相位均值的格子不同
    d_no = (m.be_R0_cens_nonoverlap - m.no_breakeven_monthly_censored).abs()
    log(f'  [info] be_R0_cens_nonoverlap vs no_breakeven_monthly_censored: max|Δ|={d_no.max():.2e}'
          f'（{int((d_no > 1e-6).sum())} 格不同：{", ".join(m.loc[d_no > 1e-6, "ticker"] + " T" + m.loc[d_no > 1e-6, "T"].astype(str) + " x" + (m.loc[d_no > 1e-6, "x"] * 100).round().astype(int).astype(str))}）')

    log('== PLAN OPT-06 复现目标（偏差 >0.5pp 视为不通过） ==')
    targets = [('be_R0_cens', 'INTC', 42, 0.10, 0.0749), ('be_R0_cens', 'INTC', 21, 0.10, 0.0943),
               ('be_R0_cens', 'NVDA', 21, 0.10, 0.2112),
               ('P_re252_km', 'INTC', 21, 0.10, 0.809), ('P_re252_km', 'MU', 21, 0.10, 0.744),
               ('P_re252_km', 'NBIS', 21, 0.10, 0.496),
               # 裁判 A 的其余复算值（参考）
               ('P_re252_km', 'INTC', 42, 0.10, 0.841), ('P_re252_km', 'MU', 42, 0.10, 0.672),
               ('P_re252_km', 'LITE', 42, 0.10, 0.689), ('P_re252_km', 'NVDA', 21, 0.10, 0.593),
               ('P_re63_samecohort', 'NBIS', 21, 0.10, 0.074), ('P_re63_samecohort', 'INTC', 21, 0.10, 0.761),
               ('P_re63_samecohort', 'INTC', 42, 0.10, 0.738), ('P_re63_samecohort', 'GOOGL', 21, 0.15, 0.678)]
    for col, tk, T, x, exp in targets:
        v = out.loc[(out.ticker == tk) & (out['T'] == T) & np.isclose(out.x, x), col].iloc[0]
        ok = abs(v - exp) <= TOL_PP
        log(f'  [{"OK" if ok else "FAIL"}] {col:<18} {tk:<5} T{T} x{int(round(x * 100))}: {v * 100:6.2f}%  (目标 {exp * 100:.2f}%, Δ {(v - exp) * 100:+.2f}pp)')
        if not ok:
            fails.append(f'{col} {tk} T{T} x{x}')

    log('== 删失计数与裁判 A 对照（2025 年起行权、至今未回补） ==')
    for tk, T, exp in [('INTC', 21, 92), ('INTC', 42, 133), ('MU', 21, 143), ('MU', 42, 213), ('LITE', 42, 235),
                       ('NVDA', 21, 53), ('NBIS', 21, 105)]:
        v = int(out.loc[(out.ticker == tk) & (out['T'] == T) & np.isclose(out.x, 0.10), 'n_not_reentered_start2025'].iloc[0])
        log(f'  [{"OK" if v == exp else "FAIL"}] {tk:<5} T{T} x10: {v}（裁判 A {exp}）')
        if v != exp:
            fails.append(f'censor count {tk} T{T}')

    log('== 同队列单调性 ==')
    sc = out[out.n_cohort252 > 0]
    viol = sc[(sc.P_re63_samecohort > sc.P_re126_samecohort + 1e-12) | (sc.P_re126_samecohort > sc.P_re252_samecohort + 1e-12)]
    log(f'  [{"OK" if len(viol) == 0 else "FAIL"}] 同队列 P63 ≤ P126 ≤ P252：{len(sc)} 格中违反 {len(viol)}')
    if len(viol):
        fails.append('same-cohort monotonicity')
    kmv = out[out.n_assigned > 0]
    kviol = kmv[(kmv.P_re63_km > kmv.P_re126_km + 1e-12) | (kmv.P_re126_km > kmv.P_re252_km + 1e-12)]
    log(f'  [{"OK" if len(kviol) == 0 else "FAIL"}] KM P63 ≤ P126 ≤ P252：{len(kmv)} 格中违反 {len(kviol)}')
    if len(kviol):
        fails.append('KM monotonicity')
    g = out[(out.x >= 0.10) & out.P_re63_cc.notna() & out.P_re252_cc.notna()]
    bad = g[g.P_re63_cc > g.P_re252_cc]
    log(f'  [info] 原口径（不同队列）x=10–20%：{len(g)} 格中 P63 > P252 有 {len(bad)} 格'
          f'（{bad.ticker.value_counts().to_dict()}）；裁判 A 记 13/82，82 为有行权事件的格子数'
          f'（本表 {int(((out.x >= 0.10) & (out.n_assigned > 0)).sum())}），分母口径不同、违反数一致')

    log('== B-1 与 B1_uncond_summary 复现 ==')
    bs = pd.read_csv(PB / 'B1_uncond_summary.csv')
    bs = bs[bs.ticker != 'ALL5']
    mb = b1.merge(bs, on=['ticker', 'x', 'target_dte'], how='inner', validate='1:1')
    for new, old in [('P_re252_cc', 'P_re252'), ('E_tot_R0_bid_cc', 'E_tot_R0_bid'), ('E_tot_R0_bid_cens', 'E_tot_cens_R0_bid'),
                     ('E_tot_R1_bid_cc', 'E_tot_R1_bid'), ('E_tot_R1_bid_cens', 'E_tot_cens_R1_bid')]:
        both = mb[new].notna() & mb[old].notna()
        mx = (mb[new] - mb[old]).abs()[both].max()
        ok = mx <= 1e-5 and len(mb) == len(b1)
        log(f'  [{"OK" if ok else "FAIL"}] B-1 {new} vs {old}: {len(mb)}/{len(b1)} 格, max|Δ|={mx:.2e}')
        if not ok:
            fails.append(f'B1 {new}')
    return fails, lines


def write_md(out, b1, lines, fails):
    """简短说明；表内数字全部取自本次计算结果，不手抄。"""
    L = []
    A = L.append
    pct = lambda v, nd=2: '—' if pd.isna(v) else f'{v * 100:.{nd}f}%'
    rat = lambda v: '—' if pd.isna(v) else f'{v:.2f}'
    cell = lambda tk, T, x=0.10: out[(out.ticker == tk) & (out['T'] == T) & np.isclose(out.x, x)].iloc[0]
    six = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC', 'LITE']
    extra = ['NBIS', 'CRWV', 'SOXX', 'SMH']
    last = close.index[-1].date()
    g = out[(out.x >= 0.10) & out.P_re63_cc.notna() & out.P_re252_cc.notna()]
    nbad = int((g.P_re63_cc > g.P_re252_cc).sum())
    n21 = cell('NVDA', 21)

    A('# Phase A 任务 B：删失与生存口径（OPT-06）')
    A('')
    A(f'脚本 `src/phaseA_B_censoring.py`，只读 v4 明细 `research/phaseA/B_breach_reentry_detail.csv` 与 `data/prices_close.csv`'
      f'（B-1 部分另读 `research/phaseB/B1_detail.csv`），不改原脚本，不覆盖 v4 引用的 summary CSV。'
      f'输出 `research/phaseA/B_breach_reentry_censor.csv`（{len(out)} 行，每个 名字×x×T 一行）、`research/phaseB/B1_censor_km.csv`（{len(b1)} 行）和本文件。'
      f'独立核对 `src/phaseA_B_censoring_check.py`：不读明细，从价格逐起点重算，KM 用向右重分配算法。样本最后交易日 {last}。')
    sha = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()[:16]
    man = ROOT / 'research' / 'manifests' / 'inputs_2026-09-28.sha256'
    A('')
    A(f'输入指纹（sha256 前 16 位）：`B_breach_reentry_detail.csv` {sha(DETAIL)}，`prices_close.csv` {sha(DATA / "prices_close.csv")}，'
      f'`B1_detail.csv` {sha(B1_DETAIL)}'
      + (f'；冻结清单 `research/manifests/inputs_2026-09-28.json` 的 sha256 {man.read_text().split()[0][:16]}（prices_close 在清单内，两份明细是派生输出，不在清单内）。'
         if man.exists() else '。'))
    A('')
    A('## 1. 为什么重算')
    A(f'- v4 主口径（complete-case）只用 t+T+252 完整的起点。x=10%、T=21 时每只丢掉 {int(n21.n_pnl_added_by_cens)} 个起点'
      f'（最后一个完整起点 {n21.last_start_cc}），正好是 2025–26 抛物线段。')
    A(f'- v4 的 P(63d) 与 P(252d) 分母不是同一批事件。x=10–20% 两者都有值的 {len(g)} 格中，{nbad} 格出现 P63 > P252。')
    A('')
    A('## 2. 口径')
    A('- **complete-case BE**：同 v4 `breakeven_monthly`，只用终点完整的起点。')
    A(f'- **删失盯市 BE**：同 v4 `breakeven_monthly_censored`，终点截到 {last}；到那天仍未回补的，现金按 K 计，与持有的差额按当天收盘盯市。')
    A('- **R1 删失盯市 BE**（新）：到期按 close_e 立即买回，(K/close_e − 1)·close_Ec/S_t，与 R0 删失版同一样本。')
    A('- **KM 回补概率**：全部行权事件入样；事件 = 到期后首次收盘 ≤ K；至今未回补的在"到期后可观测交易日数"处删失；P(h) = 1 − S(h)。')
    A('- **同队列 P63**：只用到期后可观测 ≥252 日的事件（`re252` 非空），与 P252 同一分母。')
    s6 = out.ticker.isin(six)
    gap = max((out.loc[s6, a] - out.loc[s6, a + '_nonoverlap']).abs().max()
              for a in ['be_R0_cc', 'be_R0_cens', 'be_R1_cc', 'be_R1_cens'])
    gapn = (out.loc[out.ticker == 'NBIS', 'be_R0_cc'] - out.loc[out.ticker == 'NBIS', 'be_R0_cc_nonoverlap']).abs().max()
    A('- BE 主列为重叠起点均值，PLAN 引用的就是这一列。`_nonoverlap` 列是非重叠相位平均，截断放在平均之后；'
      f'STRATEGY §3.2 和 RESEARCH_FINDINGS 的"等回落买回"列用的是非重叠版（NVDA {pct(n21.be_R0_cc_nonoverlap)}）。'
      f'六只主名字上两者最多差 {gap * 100:.2f}pp；NBIS 最多差 {gapn * 100:.2f}pp。')
    i21, i42 = cell('INTC', 21), cell('INTC', 42)
    A(f'- **局限**：删失集中在 2025–26，属于信息性删失，KM 假设删失与回补无关，同样有偏。252 日时仍在风险集的事件很少'
      f'（INTC T21 {int(i21.n_at_risk_252_km)} 个、T42 {int(i42.n_at_risk_252_km)} 个），KM 尾部主要由 2018–24 事件决定。'
      '起点重叠，有效样本远小于 n。所以三种口径并列，风险表述取最不利值（`be_R0_worst`、`P_re252_worst`）或给区间。')
    A('')

    def table(T):
        A(f'### x=10%，T={T}')
        A('')
        A('| 名字 | R0 BE cc | R0 BE 删失 | R1 BE cc | R1 BE 删失 | 等回落÷立即 cc→删失 | P252 cc [n] | P252 KM | 同队列 P63 | v4 P63 | 至今未回补/行权事件 |')
        A('|---|---|---|---|---|---|---|---|---|---|---|')
        for tk in six + extra:
            r = cell(tk, T)
            A(f'| {tk} | {pct(r.be_R0_cc)} | **{pct(r.be_R0_cens)}** | {pct(r.be_R1_cc)} | {pct(r.be_R1_cens)} | '
              f'{rat(r.ratio_R0_over_R1_cc)}→{rat(r.ratio_R0_over_R1_cens)} | {pct(r.P_re252_cc, 1)} [{int(r.n_re252_cc)}] | '
              f'**{pct(r.P_re252_km, 1)}** | {pct(r.P_re63_samecohort, 1)} | {pct(r.P_re63_cc, 1)} | '
              f'{int(r.n_not_reentered_to_date)}/{int(r.n_assigned)} |')
        A('')

    A('## 3. 结果')
    A('')
    table(21)
    table(42)
    A('BE 为月化、占股价；"等回落÷立即"是 R0 BE ÷ R1 BE；CRWV 的 R0 BE 两种口径都是 0，比值无意义。')
    A('')
    A('## 4. 偏差方向不一致')
    for T in [21, 42]:
        sub = out[np.isclose(out.x, 0.10) & (out['T'] == T) & out.ticker.isin(six + ['NBIS'])]
        up = sub[sub.be_R0_cens > sub.be_R0_cc + 1e-9].ticker.tolist()
        dn = sub[sub.be_R0_cens < sub.be_R0_cc - 1e-9].ticker.tolist()
        kup = sub[sub.P_re252_km > sub.P_re252_cc + 1e-9].ticker.tolist()
        kdn = sub[sub.P_re252_km < sub.P_re252_cc - 1e-9].ticker.tolist()
        A(f'- T={T}、x=10%：删失 BE 高于 complete-case 的有 {"、".join(up)}，低于的有 {"、".join(dn)}；'
          f'KM 回补概率低于 complete-case 的有 {"、".join(kdn)}，高于的有 {"、".join(kup)}。')
    A('- 所以不能写"删失口径一律更负"。风险表述按格子取最不利值：BE 取两者较大，回补概率取两者较小。')
    A('')
    A('## 5. 可达性（BE/BS：≤1.0 可达，1.0–1.5 待检验，>1.5 不可达）')
    ch = out[(out.grade_cc != out.grade_cens) & (out.grade_cc != '')]
    for _, r in ch.iterrows():
        A(f'- {r.ticker} T={int(r["T"])} x={int(round(r.x * 100))}%：{r.grade_cc}（{rat(r.be_over_bs_cc)}）→ {r.grade_cens}（{rat(r.be_over_bs_cens)}）')
    keep = out[(out.grade_cens == '可达') & (out.grade_cc == '可达')]
    kc = keep[keep.ticker == 'CRWV']
    ko = keep[keep.ticker != 'CRWV']
    A(f'- 两种口径都可达的只剩：{"、".join(f"{r.ticker} T{int(r.T)} x{int(round(r.x * 100))}" for r in ko.itertuples())}'
      f'（被行权概率 {pct(cell("GOOGL", 21, 0.20).P_assigned, 1)}），以及 CRWV {len(kc)} 格（单一路径，不可外推）。')
    A('')
    A('## 6. 下游文档要用的数')
    A('')
    A('| 用途 | 数 |')
    A('|---|---|')
    A('| STRATEGY §3.2 Phase A 表"含删失"列（x=10%，T=21，重叠版，与 PLAN 一致） | '
      + '、'.join(f'{tk} {pct(cell(tk, 21).be_R0_cens)}' for tk in six) + ' |')
    A('| 同上，非重叠版（与该表"等回落买回"列同一算法） | '
      + '、'.join(f'{tk} {pct(cell(tk, 21).be_R0_cens_nonoverlap)}' for tk in six) + ' |')
    A('| 同上，"到期立即买回"的删失版 | ' + '、'.join(f'{tk} {pct(cell(tk, 21).be_R1_cens)}' for tk in six) + ' |')
    A('| STRATEGY §2.3 R0 行：KM（complete-case） | '
      + '、'.join(f'{tk} {pct(cell(tk, 21).P_re252_km, 1)}（{pct(cell(tk, 21).P_re252_cc, 1)}）' for tk in six) + ' |')
    rc = out[np.isclose(out.x, 0.10) & (out['T'] == 21) & out.ticker.isin([t for t in six if t != 'INTC'])]
    A(f'| STRATEGY §0.6 事实 5：等回落 ÷ 立即买回 | complete-case {rc.ratio_R0_over_R1_cc.min():.1f}–{rc.ratio_R0_over_R1_cc.max():.1f} 倍'
      f'（INTC {cell("INTC", 21).ratio_R0_over_R1_cc:.1f}）；删失 {rc.ratio_R0_over_R1_cens.min():.1f}–{rc.ratio_R0_over_R1_cens.max():.1f} 倍'
      f'（INTC {cell("INTC", 21).ratio_R0_over_R1_cens:.1f}）|')
    A(f'| RESEARCH_FINDINGS §2：INTC T42 x10 | BE {pct(i42.be_R0_cc)} → {pct(i42.be_R0_cens)}（BS {pct(i42.bs_rv_premium_monthly)}），'
      f'BE/BS {rat(i42.be_over_bs_cc)} → {rat(i42.be_over_bs_cens)} |')
    A(f'| RESEARCH_FINDINGS §8.2：INTC T21 x10 R0 / R1 BE | complete-case {pct(i21.be_R0_cc)} / {pct(i21.be_R1_cc)}；'
      f'删失 {pct(i21.be_R0_cens)} / {pct(i21.be_R1_cens)} |')
    sh = out[np.isclose(out.x, 0.10) & (out['T'] == 21) & out.ticker.isin(['NVDA', 'MU', 'LITE', 'TSM'])]
    A(f'| RESEARCH_FINDINGS §2 第 2 条："等回落"占代价份额（NVDA/MU/LITE/TSM，T21） | complete-case {sh.share_from_wait_cc.min() * 100:.0f}–{sh.share_from_wait_cc.max() * 100:.0f}%；'
      f'删失 {sh.share_from_wait_cens.min() * 100:.0f}–{sh.share_from_wait_cens.max() * 100:.0f}% |')
    A(f'| RESEARCH_FINDINGS §7：INTC 被行权后一年内回落 | complete-case {pct(i21.P_re252_cc, 1)}–{pct(i42.P_re252_cc, 1)}；'
      f'KM {pct(i21.P_re252_km, 1)}–{pct(i42.P_re252_km, 1)}（T21–T42） |')
    A('')
    A('## 7. B-1（真实 bid，`research/phaseB/B1_censor_km.csv`）')
    A('')
    A('B-1 明细里已有 wait_days，这里补 KM 与删失计数。含删失的 E[tot] 在 v4 `B1_uncond_summary.csv` 里已经有（`E_tot_cens_*`），此处复现后并列。')
    A('')
    A('| 名字 | 期限 | P(回K) cc [n] | P(回K) KM | 至今未回补/行权事件 | E[tot] R0 bid cc → 删失 | E[tot] R1 bid cc → 删失 |')
    A('|---|---|---|---|---|---|---|')
    for r in b1[np.isclose(b1.x, 0.10)].itertuples():
        A(f'| {r.ticker} | {int(r.target_dte)}d | {pct(r.P_re252_cc, 1)} [{int(r.n_re252_cc)}] | **{pct(r.P_re252_km, 1)}** | '
          f'{int(r.n_not_reentered_to_date)}/{int(r.n_assigned)} | {pct(r.E_tot_R0_bid_cc)} → {pct(r.E_tot_R0_bid_cens)} | '
          f'{pct(r.E_tot_R1_bid_cc)} → {pct(r.E_tot_R1_bid_cens)} |')
    A('')
    A('## 8. 复现检查')
    A('')
    A('```')
    L.extend(lines)
    A(f'结果：{"全部通过" if not fails else "失败 " + str(fails)}')
    A('```')
    A('')
    A('## 9. 列说明（`B_breach_reentry_censor.csv`，比例均为小数）')
    A('- 样本：`n_start` 可观测到期的起点；`n_assigned` 行权事件；`n_pnl_cc` / `n_pnl_cens` 两种口径的盈亏样本；'
      '`n_pnl_added_by_cens`、`n_added_assigned`、`n_added_assigned_not_reentered` 删失口径新增的起点、其中行权、其中至今未回补。')
    A('- BE：`be_R0_cc`、`be_R0_cens`、`be_R1_cc`、`be_R1_cens`（月化），`*_nonoverlap` 非重叠版，`be_R0_worst`/`be_R1_worst` 两口径较大者；'
      '`ratio_R0_over_R1_*`、`share_from_wait_*`（=1−R1/R0，R1>R0 时为负）；`bs_rv_premium_monthly`、`be_over_bs_*`、`be_R1_over_bs_*`、`grade_*`。')
    A('- 回补：`P_re{63,126,252}_cc`（v4 口径，分母各异）与 `n_re*_cc`；`P_re{63,126,252}_samecohort` 与 `n_cohort252`；'
      '`P_re{63,126,252}_km` 与 `n_at_risk_*_km`；`P_re252_worst` = min(cc, KM)。')
    A('- 删失计数：`n_not_reentered_to_date` 至今未回补（含窗口已完整者）；`n_not_reentered_start2025` 其中 2025 年起的；'
      '`n_censored_before_{63,126,252}` 在 h 日时状态未知（未回补且可观测 < h）。')
    A('')
    A('## 10. 复算')
    A('```')
    A('/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/phaseA_B_censoring.py')
    A('/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/phaseA_B_censoring_check.py')
    A('```')
    (PA / 'B_censoring.md').write_text('\n'.join(L) + '\n', encoding='utf-8')


def main():
    d, out = run_phaseA()
    b1 = run_B1()
    fails, lines = checks(out, b1)

    # 写出（保留 6 位小数；比例列均为小数，不是百分数）
    num = out.select_dtypes('number').columns.difference(['x', 'T'])
    out_w = out.copy()
    out_w[num] = out_w[num].round(6)
    out_w.to_csv(OUT, index=False)
    b1_w = b1.copy()
    nb = b1_w.select_dtypes('number').columns.difference(['x', 'target_dte'])
    b1_w[nb] = b1_w[nb].round(6)
    b1_w.to_csv(B1_OUT, index=False)
    write_md(out, b1, lines, fails)
    print(f'\n写出 {OUT.relative_to(ROOT)}（{len(out)} 行）、{B1_OUT.relative_to(ROOT)}（{len(b1)} 行）与 research/phaseA/B_censoring.md')

    # ---- 下游文档要用的格子 ----
    six = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC', 'LITE']
    k = out[(np.isclose(out.x, 0.10)) & (out['T'] == 21)].set_index('ticker')
    pct = lambda v: '—' if pd.isna(v) else f'{v * 100:.2f}%'
    print('\n== §3.2 Phase A 表 / §2.3 R0 行 / §0.6 事实 5（x=10%，T=21） ==')
    print(f'{"名字":<6}{"R0 cc":>9}{"R0 cc no":>10}{"R0 cens":>9}{"R0 cens no":>11}{"R1 cc":>8}{"R1 cens":>9}'
          f'{"R0/R1 cc":>9}{"R0/R1 cens":>11}{"P252 cc":>9}{"P252 KM":>9}{"删失<252":>8}')
    for tk in six + ['NBIS', 'CRWV', 'SOXX', 'SMH']:
        r = k.loc[tk]
        print(f'{tk:<6}{pct(r.be_R0_cc):>9}{pct(r.be_R0_cc_nonoverlap):>10}{pct(r.be_R0_cens):>9}{pct(r.be_R0_cens_nonoverlap):>11}'
              f'{pct(r.be_R1_cc):>8}{pct(r.be_R1_cens):>9}{r.ratio_R0_over_R1_cc:>9.2f}{r.ratio_R0_over_R1_cens:>11.2f}'
              f'{pct(r.P_re252_cc):>9}{pct(r.P_re252_km):>9}{int(r.n_censored_before_252):>8}')
    rc = k.loc[[t for t in six if t != 'INTC']]
    print(f'  等回落 ÷ 立即买回（除 INTC）：complete-case {rc.ratio_R0_over_R1_cc.min():.2f}–{rc.ratio_R0_over_R1_cc.max():.2f}；'
          f'删失 {rc.ratio_R0_over_R1_cens.min():.2f}–{rc.ratio_R0_over_R1_cens.max():.2f}；'
          f'INTC {k.loc["INTC"].ratio_R0_over_R1_cc:.2f} → {k.loc["INTC"].ratio_R0_over_R1_cens:.2f}')

    if fails:
        print('\n复现检查失败：', fails)
        sys.exit(1)
    print('\n全部复现检查通过')


if __name__ == '__main__':
    main()
