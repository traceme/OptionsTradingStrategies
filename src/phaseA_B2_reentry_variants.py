#!/usr/bin/env python3
"""
Phase A – 任务 B2：被行权后买回规则变体

沿用 B 的口径：t 日卖 K=S_t(1+x) 的 call，T 个交易日到期；close[t+T] >= K 视为被行权（按 K 卖出 1 股）。
终点 E = t+T+252，relative_pnl = (slice 终值 − 持有不动终值)/S_t；未被行权 → 0；所有规则用同一 has_end 样本。

买回规则（被行权后，第 e=t+T 日起，含 e 日；close[e]>=K 所以 m=1 的规则实际从 e+1 起触发）：
  R0  无限等待：首次 close<=K 买回，E 前未回落则持现金到 E（= B 报告主口径）
  R1  到期立即按 close[e] 买回（= B 报告修复后的"立即买回"对照）
  R2/R3/R4  限时 L=21/42/63 日：期内首次 close<=K 买回，否则第 L 日按 close[e+L] 买回
  R5/R6  放宽价位：63 日内首次 close<=1.05K / 1.10K 买回，否则第 63 日按 close[e+63] 买回
  slice 终值 = K/买回价 × close[E]（买回）或 K（持现金）。

f_cash = E[现金天数]/(T + E[现金天数])：期数首尾相接时，slice 处于现金、不能卖 call 的稳态时间占比
（现金天数对未行权起点记 0；R0 未回落记 252，真实更长）。f_cash 只影响每年能卖的期数 (1−f_cash)·252/T，
不进入盈亏平衡：BE 是每期口径，现金期同时减少收权利金与承担损失的期数。
（核查 2026-09-27：删除了 BE_adj = BE/(1−f_cash)——它只给收入打 (1−f_cash) 折、不给损失打折，重复计入现金期；
零漂移 GBM 上串联执行的真实每期盈亏平衡与 BE 一致而与 BE_adj 不一致，见 src/phaseA_B2_verify.py §6。）

无前视：t 日只用 t 及之前数据（RV63）。输出：
  research/phaseA/B2_reentry_variants_detail.csv    逐 (ticker,t,x,T) 各规则 relative_pnl
  research/phaseA/B2_reentry_variants_summary.csv   按 (ticker,x,T,rule)
  research/phaseA/B2_reentry_variants_regime.csv    按 (ticker,x,T,rule,regime)
  research/phaseA/B2_reentry_variants_paired.csv    规则两两配对差（同一事件）
  research/phaseA/B2_reentry_variants.md            报告
"""
import numpy as np
import pandas as pd
from scipy.stats import norm
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'phaseA'
OUT.mkdir(parents=True, exist_ok=True)

NAMES = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC']
INDEX = ['SOXX', 'SMH']
APPENDIX = ['LITE']
TICKERS = NAMES + INDEX + APPENDIX
XS = [0.10, 0.12, 0.15]
TS = [21, 42]
HORIZON = 252
START = pd.Timestamp('2018-01-01')
WARMUP = 60
RV_WIN = 63
REGIMES = [('2018-2019', '2018-01-01', '2019-12-31'),
           ('2020-2021', '2020-01-01', '2021-12-31'),
           ('2022', '2022-01-01', '2022-12-31'),
           ('2023-2024', '2023-01-01', '2024-12-31'),
           ('2025-今', '2025-01-01', '2099-12-31')]
# rule -> (limit_days or None for unlimited, threshold multiple m, label)
RULES = {
    'R0': (None, 1.00, '无限等待 ≤K'),
    'R1': (0, 1.00, '到期立即买回'),
    'R2': (21, 1.00, '限时 21 日 ≤K'),
    'R3': (42, 1.00, '限时 42 日 ≤K'),
    'R4': (63, 1.00, '限时 63 日 ≤K'),
    'R5': (63, 1.05, '63 日 ≤1.05K'),
    'R6': (63, 1.10, '63 日 ≤1.10K'),
}
RULE_IDS = list(RULES)

close = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
LAST_DATE = close.index[-1]


def bs_call_pct(sigma, T_days, x):
    tau = T_days / 252.0
    k = 1.0 + x
    st = sigma * np.sqrt(tau)
    d1 = (-np.log(k) + 0.5 * sigma ** 2 * tau) / st
    d2 = d1 - st
    return norm.cdf(d1) - k * norm.cdf(d2)


def apply_rule(cv, e, K, Ec, limit, m):
    """在 [e, Ec] 可观测窗口内执行规则。返回 (buy_idx or None, cash_days, hit, determined)。
    determined=False 表示窗口不够长、规则尚未走到强制买回日（只在 censored 计算中出现）。"""
    if limit == 0:
        return e, 0, False, True
    last = Ec if limit is None else min(e + limit, Ec)
    seg = cv[e:last + 1]
    hit = np.nonzero(seg <= m * K)[0]
    if hit.size:
        j = e + int(hit[0])
        return j, j - e, True, True
    if limit is None:
        # 无限等待：到 Ec 仍持现金
        return None, Ec - e, False, (Ec - e) >= HORIZON
    if e + limit <= Ec:
        return e + limit, limit, False, True
    return None, Ec - e, False, False


def run_ticker(tk):
    c = close[tk].dropna()
    dates = c.index
    cv = c.values.astype(float)
    n = len(cv)
    logret = np.diff(np.log(cv), prepend=np.nan)
    rv = pd.Series(logret).rolling(RV_WIN).std().values * np.sqrt(252)
    start_idx = max(WARMUP, int(np.searchsorted(dates.values, START.to_datetime64())))
    if start_idx >= n:
        return pd.DataFrame()
    idx = np.arange(start_idx, n)
    out = []
    for T in TS:
        exp_idx = idx + T
        has_exp = exp_idx <= n - 1
        end_idx = exp_idx + HORIZON
        has_end = end_idx <= n - 1
        for x in XS:
            S = cv[idx]
            K = S * (1.0 + x)
            close_exp = np.where(has_exp, cv[np.minimum(exp_idx, n - 1)], np.nan)
            assigned = has_exp & (close_exp >= K)
            overshoot = np.where(assigned, close_exp / K - 1.0, np.nan)
            m_ = len(idx)
            cols = {}
            for r in RULE_IDS:
                cols[f'rel_{r}'] = np.full(m_, np.nan)
                cols[f'relc_{r}'] = np.full(m_, np.nan)      # censored 终点版本
                cols[f'cash_{r}'] = np.full(m_, np.nan)
                cols[f'hit_{r}'] = np.full(m_, np.nan)
                cols[f'bpx_{r}'] = np.full(m_, np.nan)       # 买回价 / K
            base = (~assigned) & has_exp
            for r in RULE_IDS:
                cols[f'rel_{r}'][base & has_end] = 0.0
                cols[f'relc_{r}'][base] = 0.0
                cols[f'cash_{r}'][base & has_end] = 0.0
            for a in np.nonzero(assigned)[0]:
                i = idx[a]
                e = i + T
                E = e + HORIZON
                Ec = min(E, n - 1)
                for r, (limit, mm, _) in RULES.items():
                    if E <= n - 1:
                        j, cd, hit, _det = apply_rule(cv, e, K[a], E, limit, mm)
                        val = K[a] / cv[j] * cv[E] if j is not None else K[a]
                        cols[f'rel_{r}'][a] = (val - cv[E]) / S[a]
                        cols[f'cash_{r}'][a] = cd
                        cols[f'hit_{r}'][a] = 1.0 if hit else 0.0
                        cols[f'bpx_{r}'][a] = cv[j] / K[a] if j is not None else np.nan
                    if Ec > e:
                        j, cd, hit, det = apply_rule(cv, e, K[a], Ec, limit, mm)
                        valc = K[a] / cv[j] * cv[Ec] if j is not None else K[a]
                        cols[f'relc_{r}'][a] = (valc - cv[Ec]) / S[a]
            df = pd.DataFrame({
                'ticker': tk, 'date': dates[idx], 'i': idx, 'T': T, 'x': x,
                'S': S, 'K': K, 'has_exp': has_exp, 'has_end': has_end,
                'assigned': np.where(has_exp, assigned.astype(float), np.nan),
                'overshoot': overshoot,
                'rv63': rv[idx], 'bs_rv_premium': bs_call_pct(rv[idx], T, x),
                **cols,
            })
            out.append(df)
    return pd.concat(out, ignore_index=True)


def summarize(df, r):
    """对一个 (ticker,x,T) 子集、规则 r 的统计量。"""
    T = df['T'].iloc[0]
    e = df[df.has_exp]
    p = df[df.has_end & df.has_exp]
    pa = p[p.assigned == 1]
    rel = p[f'rel_{r}']
    rela = pa[f'rel_{r}']
    out = {'n_start': len(e), 'n_pnl': len(p), 'n_assigned_pnl': len(pa),
           'P_assigned': e.assigned.mean() if len(e) else np.nan,
           'overshoot_mean': pa.overshoot.mean(), 'overshoot_median': pa.overshoot.median()}
    out['P_hit'] = pa[f'hit_{r}'].mean() if len(pa) and RULES[r][0] != 0 else np.nan
    out['buyback_over_K_mean'] = pa[f'bpx_{r}'].mean()
    out['buyback_over_K_forced_mean'] = pa.loc[pa[f'hit_{r}'] == 0, f'bpx_{r}'].mean() if len(pa) else np.nan
    out['rel_mean_all'] = rel.mean() if len(p) else np.nan
    out['rel_mean_if_assigned'] = rela.mean() if len(pa) else np.nan
    out['rel_median_if_assigned'] = rela.median() if len(pa) else np.nan
    out['rel_p10_if_assigned'] = rela.quantile(0.10) if len(pa) else np.nan
    if len(pa):
        k = max(1, int(np.ceil(len(pa) * 0.10)))
        out['rel_worst10_mean'] = rela.nsmallest(k).mean()
        out['P_rel_pos_if_assigned'] = (rela > 0).mean()
    else:
        out['rel_worst10_mean'] = np.nan
        out['P_rel_pos_if_assigned'] = np.nan
    be = max(0.0, -out['rel_mean_all']) if not np.isnan(out['rel_mean_all']) else np.nan
    out['BE_monthly_overlap'] = be * 21.0 / T
    cash_mean = p[f'cash_{r}'].mean() if len(p) else np.nan       # 含未行权 0
    out['cash_days_mean_all'] = cash_mean
    out['cash_days_mean_if_assigned'] = pa[f'cash_{r}'].mean() if len(pa) else np.nan
    out['f_cash'] = cash_mean / (T + cash_mean) if not np.isnan(cash_mean) else np.nan
    # BS 参考
    out['bs_rv_premium_monthly'] = e.bs_rv_premium.mean() * 21.0 / T if len(e) else np.nan
    # censored
    pc = df[df.has_exp & df[f'relc_{r}'].notna()]
    out['n_pnl_censored'] = len(pc)
    out['rel_mean_censored'] = pc[f'relc_{r}'].mean() if len(pc) else np.nan
    out['BE_monthly_censored'] = max(0.0, -out['rel_mean_censored']) * 21.0 / T if len(pc) else np.nan
    return out


def nonoverlap_be(df, r):
    """T 个相位分别求 rel 均值再平均，之后截断于 0。"""
    T = df['T'].iloc[0]
    p = df[df.has_end & df.has_exp]
    if not len(p):
        return np.nan, np.nan, np.nan, np.nan
    phase = (p.i - p.i.min()) % T
    means = p.groupby(phase)[f'rel_{r}'].mean()
    m = means.mean()
    bes = (-means).clip(lower=0) * 21.0 / T
    return max(0.0, -m) * 21.0 / T, m, bes.min(), bes.max()


def regime_of(d):
    for name, a, b in REGIMES:
        if pd.Timestamp(a) <= d <= pd.Timestamp(b):
            return name
    return None


def fmt_pct(v, nd=1):
    return '—' if v is None or (isinstance(v, float) and np.isnan(v)) else f'{v * 100:.{nd}f}%'


def fmt_num(v, nd=1):
    return '—' if v is None or (isinstance(v, float) and np.isnan(v)) else f'{v:.{nd}f}'


def main():
    frames = []
    for tk in TICKERS:
        d = run_ticker(tk)
        frames.append(d)
        print(f'{tk}: {len(d)} rows, {d.date.min().date()} → {d.date.max().date()}')
    detail = pd.concat(frames, ignore_index=True)
    dout = detail.copy()
    for c in dout.columns:
        if dout[c].dtype == float:
            dout[c] = dout[c].round(6)
    dout['date'] = dout['date'].dt.strftime('%Y-%m-%d')
    dout.to_csv(OUT / 'B2_reentry_variants_detail.csv', index=False)

    # ---------- summary ----------
    rows = []
    for (tk, x, T), g in detail.groupby(['ticker', 'x', 'T'], sort=False):
        for r in RULE_IDS:
            s = summarize(g, r)
            be_no, m_no, be_min, be_max = nonoverlap_be(g, r)
            s.update({'ticker': tk, 'x': x, 'T': T, 'rule': r, 'rule_label': RULES[r][2],
                      'BE_monthly': be_no, 'rel_mean_nonoverlap': m_no,
                      'BE_phase_min': be_min, 'BE_phase_max': be_max})
            s['BE_over_BS'] = be_no / s['bs_rv_premium_monthly'] if s['bs_rv_premium_monthly'] else np.nan
            s['sell_periods_per_year'] = (1.0 - s['f_cash']) * 252.0 / T if not np.isnan(s['f_cash']) else np.nan
            # 2018-2024 子样本
            sub = g[(g.date >= '2018-01-01') & (g.date <= '2024-12-31')]
            be_sub, _, _, _ = nonoverlap_be(sub, r)
            s['BE_monthly_2018_2024'] = be_sub
            bs_sub = sub[sub.has_exp].bs_rv_premium.mean() * 21.0 / T if len(sub) else np.nan
            s['BE_over_BS_2018_2024'] = be_sub / bs_sub if bs_sub else np.nan
            rows.append(s)
    summ = pd.DataFrame(rows)
    front = ['ticker', 'x', 'T', 'rule', 'rule_label', 'n_start', 'n_pnl', 'n_assigned_pnl', 'P_assigned',
             'P_hit', 'rel_mean_all', 'rel_mean_if_assigned', 'rel_median_if_assigned', 'rel_worst10_mean',
             'BE_monthly', 'bs_rv_premium_monthly', 'BE_over_BS', 'f_cash', 'sell_periods_per_year']
    summ = summ[front + [c for c in summ.columns if c not in front]]
    summ['ticker'] = pd.Categorical(summ.ticker, TICKERS, ordered=True)
    summ = summ.sort_values(['ticker', 'T', 'x', 'rule']).reset_index(drop=True)
    summ.to_csv(OUT / 'B2_reentry_variants_summary.csv', index=False)

    # ---------- paired differences (same events) ----------
    prs = []
    p = detail[detail.has_end & detail.has_exp & (detail.assigned == 1)]
    for (tk, x, T), g in p.groupby(['ticker', 'x', 'T'], sort=False):
        for a, b in [('R2', 'R1'), ('R3', 'R1'), ('R4', 'R1'), ('R0', 'R1'), ('R5', 'R1'), ('R6', 'R1'),
                     ('R5', 'R4'), ('R6', 'R4'), ('R3', 'R0')]:
            d = g[f'rel_{a}'] - g[f'rel_{b}']
            prs.append({'ticker': tk, 'x': x, 'T': T, 'pair': f'{a}-{b}', 'n_events': len(g),
                        'diff_mean': d.mean(), 'diff_median': d.median(), 'P_diff_pos': (d > 0).mean(),
                        'diff_p10': d.quantile(0.10), 'diff_min': d.min(),
                        'diff_mean_monthly_per_start': d.sum() / max(1, len(detail[(detail.ticker == tk) & (detail.x == x) & (detail['T'] == T) & detail.has_end & detail.has_exp])) * 21.0 / T})
    paired = pd.DataFrame(prs)
    paired['ticker'] = pd.Categorical(paired.ticker, TICKERS, ordered=True)
    paired = paired.sort_values(['ticker', 'T', 'x', 'pair']).reset_index(drop=True)
    paired.to_csv(OUT / 'B2_reentry_variants_paired.csv', index=False)

    # ---------- regime ----------
    detail['regime'] = detail.date.map(regime_of)
    regs = []
    for (tk, x, T, rg), g in detail.groupby(['ticker', 'x', 'T', 'regime'], sort=False):
        for r in RULE_IDS:
            s = summarize(g, r)
            regs.append({'ticker': tk, 'x': x, 'T': T, 'regime': rg, 'rule': r,
                         'n_start': s['n_start'], 'n_pnl': s['n_pnl'], 'n_assigned_pnl': s['n_assigned_pnl'],
                         'P_assigned': s['P_assigned'], 'P_hit': s['P_hit'],
                         'rel_mean_all': s['rel_mean_all'], 'rel_mean_if_assigned': s['rel_mean_if_assigned'],
                         'BE_monthly': s['BE_monthly_overlap'], 'BE_monthly_censored': s['BE_monthly_censored'],
                         'n_pnl_censored': s['n_pnl_censored'], 'f_cash': s['f_cash'],
                         'bs_rv_premium_monthly': s['bs_rv_premium_monthly']})
    reg = pd.DataFrame(regs)
    reg['ticker'] = pd.Categorical(reg.ticker, TICKERS, ordered=True)
    reg['regime'] = pd.Categorical(reg.regime, [r[0] for r in REGIMES], ordered=True)
    reg = reg.sort_values(['ticker', 'T', 'x', 'regime', 'rule']).reset_index(drop=True)
    reg.to_csv(OUT / 'B2_reentry_variants_regime.csv', index=False)

    # ---------- 自检：R0/R1 与 B 报告一致 ----------
    b = pd.read_csv(OUT / 'B_breach_reentry_summary.csv')
    chk = summ[summ.rule.isin(['R0', 'R1'])].merge(b[['ticker', 'x', 'T', 'rel_pnl_mean', 'rel_imm_mean', 'n_pnl']],
                                                  on=['ticker', 'x', 'T'], suffixes=('', '_B'))
    d0 = (chk[chk.rule == 'R0'].rel_mean_all - chk[chk.rule == 'R0'].rel_pnl_mean).abs().max()
    d1 = (chk[chk.rule == 'R1'].rel_mean_all - chk[chk.rule == 'R1'].rel_imm_mean).abs().max()
    dn = (chk.n_pnl - chk.n_pnl_B).abs().max()
    print(f'self-check vs B: max|R0-rel_pnl_mean|={d0:.2e}, max|R1-rel_imm_mean|={d1:.2e}, max|n_pnl diff|={dn}')

    write_report(detail, summ, paired, reg)


def write_report(detail, summ, paired, reg):
    L = []
    A = L.append

    def pick(tk, T, x, r, col):
        q = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x) & (summ.rule == r)]
        return q.iloc[0][col] if len(q) else np.nan

    def pr(tk, T, x, pair, col):
        q = paired[(paired.ticker == tk) & (paired['T'] == T) & (paired.x == x) & (paired.pair == pair)]
        return q.iloc[0][col] if len(q) else np.nan

    def rg(tk, T, x, r, regime, col):
        q = reg[(reg.ticker == tk) & (reg['T'] == T) & (reg.x == x) & (reg.rule == r) & (reg.regime == regime)]
        return q.iloc[0][col] if len(q) else np.nan

    def regime_be(tk, T, x, r, regime):
        q = reg[(reg.ticker == tk) & (reg['T'] == T) & (reg.x == x) & (reg.rule == r) & (reg.regime == regime)]
        if not len(q):
            return np.nan, False
        q = q.iloc[0]
        if q.n_pnl > 0 and q.n_pnl >= 0.5 * q.n_start:
            return q.BE_monthly, False
        return q.BE_monthly_censored, True

    main5 = NAMES
    n_pnl = int(pick('NVDA', 21, 0.10, 'R0', 'n_pnl'))
    ev = detail[(detail.x == 0.10) & (detail['T'] == 21) & detail.has_end & (detail.assigned == 1)]
    day_e_share = {r: {tk: (ev[ev.ticker == tk][f'cash_{r}'] == 0).mean() for tk in main5} for r in ['R5', 'R6']}

    A('# Phase A – 任务 B2：被行权后买回规则变体（R0–R6）')
    A('')
    A(f'数据：yfinance 复权收盘，2015-01-02 → {LAST_DATE.date()}；起点 2018-01-01 或上市后 60 个交易日。脚本 `src/phaseA_B2_reentry_variants.py`；'
      '输出 `research/phaseA/B2_reentry_variants_{detail,summary,paired,regime}.csv`。口径与 B 报告一致：t 日卖 K=S_t(1+x) 的 call，T 日到期，'
      f'close[t+T]≥K 记为被行权、按 K 卖出 1 股；终点 E=t+T+252；relative_pnl=(slice 终值 − 持有不动终值)/S_t，未行权记 0；所有规则用同一 has_end 样本（每只 {n_pnl} 个起点，T=21）。'
      'BE 月化 = 使平均 relative_pnl 归零所需的每期权利金（占 S_t）×21/T，非重叠相位平均；BS = BS(RV63) 月化参考；'
      'f_cash = E[现金天数]/(T+E[现金天数])，即期数首尾相接时 slice 处于现金、不能卖 call 的稳态时间占比——它只压缩每年可卖期数 (=(1−f_cash)·252/T)，'
      '不进入 BE：BE 是每期口径，现金期同时少收权利金、少承担损失。')
    A('')
    A('| 规则 | 定义（被行权后，从到期日 e 起） |')
    A('|---|---|')
    for r, (lim, m, lab) in RULES.items():
        if lim is None:
            d = '首次 close≤K 买回；到 E 仍未回落则持现金到 E（B 报告主口径）'
        elif lim == 0:
            d = '按 close[e] 立即买回（标准备兑，只损失 overshoot）'
        else:
            d = f'{lim} 日内首次 close≤{m:.2f}K 买回，否则第 {lim} 日按 close[e+{lim}] 买回'
        A(f'| {r} {lab} | {d} |')
    A('')

    # ---------------- 0 结论 ----------------
    def best_rule(tk, T, x, col):
        q = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)].set_index('rule')[col].dropna()
        return (q.idxmin(), q.min()) if len(q) else (None, np.nan)

    def win_count(col):
        w = {r: 0 for r in RULE_IDS}
        for tk in main5:
            for T in TS:
                for x in XS:
                    rb, _ = best_rule(tk, T, x, col)
                    if rb is not None:
                        w[rb] += 1
        return w

    def worst_regime_be(tk, T, x, r):
        vals = [regime_be(tk, T, x, r, rgm)[0] for rgm, _, _ in REGIMES]
        vals = [v for v in vals if not np.isnan(v)]
        return max(vals) if vals else np.nan

    tot = len(main5) * len(TS) * len(XS)
    win_raw, win_sub = win_count('BE_over_BS'), win_count('BE_over_BS_2018_2024')
    gap_raw = max(pick(tk, T, x, 'R1', 'BE_over_BS') - best_rule(tk, T, x, 'BE_over_BS')[1] for tk in main5 for T in TS for x in XS)
    r1_lost = {}
    for tk in main5:
        for T in TS:
            for x in XS:
                rb, vb = best_rule(tk, T, x, 'BE_over_BS')
                if rb != 'R1':
                    r1_lost.setdefault(f'{tk} T={T}', []).append(f"x={x:.0%} {rb} 差 {fmt_num(pick(tk, T, x, 'R1', 'BE_over_BS') - vb, 2)}")
    r1_lost_txt = '；'.join(f"{k}（{'，'.join(v)}）" for k, v in r1_lost.items())
    n_lost = sum(len(v) for v in r1_lost.values())
    fmt_win = lambda w: '，'.join(f'{r} {w[r]}' for r in RULE_IDS if w[r])

    A('## 0. 结论（x=10%, T=21 为基准；数字全部来自下文表格与 csv）')
    A('')
    parts = []
    for tk in main5:
        rb, v = best_rule(tk, 21, 0.10, 'BE_over_BS')
        r1 = f"R1 {fmt_num(pick(tk, 21, 0.10, 'R1', 'BE_over_BS'), 2)}，" if rb != 'R1' else ''
        parts.append(f"{tk} {rb} {fmt_num(v, 2)}（{r1}R0 {fmt_num(pick(tk, 21, 0.10, 'R0', 'BE_over_BS'), 2)}）")
    A(f'**1. 哪个规则 BE/BS 最低。** 全样本 {tot} 个 (名字,x,T) 组合：BE/BS 最低计数 ' + fmt_win(win_raw) +
      f'。R1 输掉的 {n_lost} 个组合与最优规则的差距 ≤{fmt_num(gap_raw, 2)} 倍 BS：{r1_lost_txt}。基准口径：' + '；'.join(parts) + '。')
    parts = []
    for tk in main5:
        rb, v = best_rule(tk, 21, 0.10, 'BE_over_BS_2018_2024')
        parts.append(f"{tk} {rb} {fmt_num(v, 2)}" + (f"（R1 {fmt_num(pick(tk, 21, 0.10, 'R1', 'BE_over_BS_2018_2024'), 2)}）" if rb != 'R1' else ''))
    A(f'**但只看 2018–2024 起点（剔除 2025–26 抛物线段）排名翻转**：最低计数 ' + fmt_win(win_sub) + '；' + '；'.join(parts) +
      '。MU/INTC 这类均值回归名字在非抛物线样本里"等回落"确实更好，NVDA/TSM 在任何样本里都是 R1 最好。规则排名取决于你卖出时处于哪种 regime。')
    A('')
    parts = []
    for tk in main5:
        parts.append(f"{tk} {fmt_pct(pick(tk, 21, 0.10, 'R1', 'BE_monthly'), 2)}→{fmt_pct(pick(tk, 21, 0.10, 'R2', 'BE_monthly'), 2)}/"
                     f"{fmt_pct(pick(tk, 21, 0.10, 'R3', 'BE_monthly'), 2)}/{fmt_pct(pick(tk, 21, 0.10, 'R4', 'BE_monthly'), 2)}")
    A('**2. 限时等待相对立即买回没有稳定改善。** 全样本 BE 月化 R1→R2/R3/R4：' + '；'.join(parts) + '，5 只全部高于 R1；NVDA/GOOGL/TSM/MU 限期越长越差，INTC 三个限期持平。')
    parts = []
    for tk in main5:
        parts.append(f"{tk} {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'P_diff_pos'), 0)} / {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'diff_median'), 1)} / {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'diff_mean'), 1)} / {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'diff_p10'), 0)}")
    A('同一行权事件配对 R3−R1（胜率 / 中位差 / 均值差 / P10）：' + '；'.join(parts) +
      '。等待在过半事件里赢 overshoot 量级的小钱，在一成事件里输掉几十个百分点，均值符号由趋势事件决定。')
    A('')
    improved = {}
    for regime, _, _ in REGIMES:
        improved[regime] = [tk for tk in main5 if regime_be(tk, 21, 0.10, 'R3', regime)[0] < regime_be(tk, 21, 0.10, 'R1', regime)[0] - 1e-6]
    reg_lines = []
    for regime, _, _ in REGIMES:
        cells = []
        for tk in main5:
            b1, _ = regime_be(tk, 21, 0.10, 'R1', regime)
            b3, c3 = regime_be(tk, 21, 0.10, 'R3', regime)
            arrow = '↓' if b3 < b1 - 1e-6 else ('↑' if b3 > b1 + 1e-6 else '=')
            cells.append(f"{tk} {fmt_pct(b1, 1)}→{fmt_pct(b3, 1)}{arrow}")
        reg_lines.append(f"{regime}{'（cens）' if regime.startswith('2025') else ''}：" + '，'.join(cells))
    A('**3. 分 regime（R1→R3 的 BE 月化，↓=等待更好）**：' + '；'.join(reg_lines) +
      '。等待有改善的 (regime, 名字)：' + '；'.join(f"{rgm} {'/'.join(imp) if imp else '无'}" for rgm, imp in improved.items()) +
      '。即只在震荡段与均值回归名字上改善，在 2020–21 与 2025–今对 5 只全部恶化，NVDA 五段全部恶化。'
      '各名字最差 regime 的 BE：R1 ' + '/'.join(fmt_pct(worst_regime_be(tk, 21, 0.10, 'R1'), 0) for tk in main5) +
      ' vs R3 ' + '/'.join(fmt_pct(worst_regime_be(tk, 21, 0.10, 'R3'), 0) for tk in main5) + '（NVDA/GOOGL/TSM/MU/INTC）。')
    A('')
    parts = []
    for tk in main5:
        parts.append(f"{tk} {fmt_num(pick(tk, 21, 0.10, 'R4', 'BE_over_BS'), 2)}/{fmt_num(pick(tk, 21, 0.10, 'R5', 'BE_over_BS'), 2)}/{fmt_num(pick(tk, 21, 0.10, 'R6', 'BE_over_BS'), 2)}"
                     f"（回落成功 {fmt_pct(pick(tk, 21, 0.10, 'R4', 'P_hit'), 0)}/{fmt_pct(pick(tk, 21, 0.10, 'R5', 'P_hit'), 0)}/{fmt_pct(pick(tk, 21, 0.10, 'R6', 'P_hit'), 0)}）")
    A('**4. 放宽价位到 1.05K/1.10K 只是向 R1 插值，不值得单独采用。** BE/BS R4/R5/R6：' + '；'.join(parts) +
      f"。R6 比 R4 好（INTC 除外：INTC 均值回归，等到 K 比 1.05K 先买回更划算，R5 {fmt_num(pick('INTC', 21, 0.10, 'R5', 'BE_over_BS'), 2)} > R4 {fmt_num(pick('INTC', 21, 0.10, 'R4', 'BE_over_BS'), 2)}），"
      f"但 R6 只在 GOOGL 上略低于 R1（{fmt_num(pick('GOOGL', 21, 0.10, 'R6', 'BE_over_BS'), 2)} vs {fmt_num(pick('GOOGL', 21, 0.10, 'R1', 'BE_over_BS'), 2)}），其余仍高于 R1。"
      f"R6 的回落成功 {fmt_pct(min(pick(tk, 21, 0.10, 'R6', 'P_hit') for tk in main5), 0)}–{fmt_pct(max(pick(tk, 21, 0.10, 'R6', 'P_hit') for tk in main5), 0)}，其中 {fmt_pct(min(day_e_share['R6'].values()), 0)}–{fmt_pct(max(day_e_share['R6'].values()), 0)} 的行权事件在到期当天就触发（overshoot ≤10%），本质上已是 R1。")
    A('')
    A(f'**5. 建议 Phase B 基准规则：R1（到期立即按市价买回）**，R3 作对照列；MU/INTC 上"等回落"作为 Phase C 条件触发候选。理由见 §5。')
    A('')

    # ---------------- 1 主表 ----------------
    A('## 1. 主表：各规则的代价（x=10%, T=21）')
    A('')
    A('列：回落成功=行权事件中按价位条件买回（而非到限期强制买回/一直持现金）的比例；rel|行权 均/中=行权事件 relative_pnl 均值/中位数（占 S_t）；'
      '最差10%=行权事件中最差 10% 的 relative_pnl 均值；买回/K=平均买回价相对 K（含强制买回）；**BE**=月化盈亏平衡权利金（含未行权 0，非重叠）；'
      'BE/BS=BE÷BS(RV63) 月化；f_cash=现金时间占比（只压缩可卖期数，不进入 BE）；期数/年=(1−f_cash)×252/T；18–24 = 只用 2018–2024 起点的 BE/BS。')
    A('')
    for tk in TICKERS:
        A(f'### {tk}（P(行权) {fmt_pct(pick(tk, 21, 0.10, "R0", "P_assigned"))}，n 行权事件 {int(pick(tk, 21, 0.10, "R0", "n_assigned_pnl"))}，BS {fmt_pct(pick(tk, 21, 0.10, "R0", "bs_rv_premium_monthly"), 2)}）')
        A('')
        A('| 规则 | 回落成功 | rel\\|行权 均 / 中 | 最差10% | 买回/K | **BE** | BE/BS | f_cash | 期数/年 | BE/BS 18–24 |')
        A('|---|---|---|---|---|---|---|---|---|---|')
        for r in RULE_IDS:
            q = summ[(summ.ticker == tk) & (summ['T'] == 21) & (summ.x == 0.10) & (summ.rule == r)].iloc[0]
            A(f"| {r} {RULES[r][2]} | {fmt_pct(q.P_hit, 0)} | {fmt_pct(q.rel_mean_if_assigned, 1)} / {fmt_pct(q.rel_median_if_assigned, 1)} | "
              f"{fmt_pct(q.rel_worst10_mean, 0)} | {fmt_num(q.buyback_over_K_mean, 3)} | **{fmt_pct(q.BE_monthly, 2)}** | {fmt_num(q.BE_over_BS, 2)} | "
              f"{fmt_pct(q.f_cash, 1)} | {fmt_num(q.sell_periods_per_year, 1)} | {fmt_num(q.BE_over_BS_2018_2024, 2)} |")
        A('')

    # ---------------- 2 全参数 BE/BS ----------------
    A('## 2. 全参数：BE/BS，名字 × 规则')
    A('')
    A('每格 = BE÷BS(RV63)。加粗 = 该 (名字,x,T) 行里最低。')
    A('')
    for col, title in [('BE_over_BS', 'BE/BS')]:
        A(f'### {title}')
        A('')
        A('| 名字 | T | x | ' + ' | '.join(RULE_IDS) + ' |')
        A('|---|---|---|' + '---|' * len(RULE_IDS))
        for tk in TICKERS:
            for T in TS:
                for x in XS:
                    q = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)].set_index('rule')[col]
                    if not len(q) or q.isna().all():
                        continue
                    best = q.idxmin()
                    cells = [f"**{fmt_num(q[r], 2)}**" if r == best else fmt_num(q[r], 2) for r in RULE_IDS]
                    A(f'| {tk} | {T} | {x:.0%} | ' + ' | '.join(cells) + ' |')
        A('')

    # ---------------- 3 配对 ----------------
    A('## 3. 同一行权事件的配对比较（限时等待 vs 立即买回）')
    A('')
    A('对每个被行权事件算 rel(规则A) − rel(规则B)。胜率=差>0 的事件比例；ΔBE = −均值差×P(行权)×21/T，即 A 相对 B 使月化 BE 增加多少（负=降低）。'
      '等待规则赢的事件（成功回落）每次只赢 overshoot 量级，输的事件（趋势延续、到限期高价买回）一次输掉几十个百分点。')
    A('')
    A('| 名字 | T | x | 配对 | n | 胜率 | 中位差 | 均值差 | 差 P10 | 差最小 | ΔBE 月化 (A−B) |')
    A('|---|---|---|---|---|---|---|---|---|---|---|')
    for tk in TICKERS:
        for T in TS:
            for x in [0.10, 0.15]:
                for pair in ['R2-R1', 'R3-R1', 'R4-R1', 'R0-R1']:
                    q = paired[(paired.ticker == tk) & (paired['T'] == T) & (paired.x == x) & (paired.pair == pair)]
                    if not len(q):
                        continue
                    q = q.iloc[0]
                    A(f"| {tk} | {T} | {x:.0%} | {pair} | {int(q.n_events)} | {fmt_pct(q.P_diff_pos, 0)} | {fmt_pct(q.diff_median, 2)} | "
                      f"{fmt_pct(q.diff_mean, 1)} | {fmt_pct(q.diff_p10, 0)} | {fmt_pct(q.diff_min, 0)} | {fmt_pct(-q.diff_mean_monthly_per_start, 2)} |")
    A('')

    # ---------------- 4 regime ----------------
    A('## 4. 分 regime：R0 / R1 / R3 的 BE 月化（重叠窗口，按卖出日 t 划分）')
    A('')
    A('格子 = R0 / R1 / R3。2025–今 的 252 日窗口大多未走完，用 censored 终点（截到最后交易日，标 cens）。'
      '事件结果可延伸到下一段（2023–2024 的终点最晚在 2026-02）。')
    A('')
    for T in TS:
        for x in [0.10, 0.15]:
            A(f'### T={T}, x={x:.0%}')
            A('')
            A('| 名字 | ' + ' | '.join(r[0] for r in REGIMES) + ' |')
            A('|---|' + '---|' * len(REGIMES))
            for tk in TICKERS:
                cells = []
                for regime, _, _ in REGIMES:
                    vals = []
                    cens = False
                    for r in ['R0', 'R1', 'R3']:
                        b, c = regime_be(tk, T, x, r, regime)
                        cens = cens or c
                        vals.append(fmt_pct(b, 1))
                    pa = rg(tk, T, x, 'R0', regime, 'P_assigned')
                    cells.append(' / '.join(vals) + (' cens' if cens else '') + f' (P {fmt_pct(pa, 0)})')
                A(f'| {tk} | ' + ' | '.join(cells) + ' |')
            A('')
    # R3 vs R1 regime summary count
    A('### R3 相对 R1 在各 regime 的方向（x=10%，T=21；正=R3 的平均 rel 更高即代价更低）')
    A('')
    A('| 名字 | ' + ' | '.join(r[0] for r in REGIMES) + ' |')
    A('|---|' + '---|' * len(REGIMES))
    for tk in TICKERS:
        cells = []
        for regime, _, _ in REGIMES:
            q1 = reg[(reg.ticker == tk) & (reg['T'] == 21) & (reg.x == 0.10) & (reg.rule == 'R1') & (reg.regime == regime)]
            q3 = reg[(reg.ticker == tk) & (reg['T'] == 21) & (reg.x == 0.10) & (reg.rule == 'R3') & (reg.regime == regime)]
            if not len(q1):
                cells.append('—'); continue
            q1, q3 = q1.iloc[0], q3.iloc[0]
            if q1.n_pnl > 0 and q1.n_pnl >= 0.5 * q1.n_start:
                d = (q3.rel_mean_all - q1.rel_mean_all)
                tag = ''
            else:
                tag = 'cens'
                d = -(q3.BE_monthly_censored - q1.BE_monthly_censored)
            cells.append(f"{'+' if d > 0 else ''}{fmt_pct(d, 2)} {tag}".strip())
        A(f'| {tk} | ' + ' | '.join(cells) + ' |')
    A('')

    # ---------------- 5 建议 ----------------
    A('## 5. 直接回答与建议')
    A('')
    A('**Q1. 哪个规则在 NVDA/GOOGL/TSM/MU/INTC 上 BE/BS 最低？**')
    A('')
    for tk in main5:
        rb, vb = best_rule(tk, 21, 0.10, 'BE_over_BS')
        rbs, vbs = best_rule(tk, 21, 0.10, 'BE_over_BS_2018_2024')
        full_r1 = f"，R1 {fmt_num(pick(tk, 21, 0.10, 'R1', 'BE_over_BS'), 2)}" if rb != 'R1' else ''
        sub_r1 = f"，R1 {fmt_num(pick(tk, 21, 0.10, 'R1', 'BE_over_BS_2018_2024'), 2)}" if rbs != 'R1' else ''
        A(f"- {tk}：全样本 BE/BS 最低 {rb}（{fmt_num(vb, 2)}{full_r1}）；2018–2024 最低 {rbs}（{fmt_num(vbs, 2)}{sub_r1}）。")
    A('')
    A(f'{tot} 个组合的计数：全样本 BE/BS ' + fmt_win(win_raw) + '；2018–2024 ' + fmt_win(win_sub) +
      '。没有任何规则在任何名字上把全样本 BE/BS 压到 1.0 以下（INTC 最低 ' + fmt_num(min(pick('INTC', T, x, r, 'BE_over_BS') for T in TS for x in XS for r in RULE_IDS), 2) +
      '，NVDA 最低 ' + fmt_num(min(pick('NVDA', T, x, r, 'BE_over_BS') for T in TS for x in XS for r in RULE_IDS), 2) +
      '）——买回规则决定"多亏多少"，不改变"无条件卖不可达"的结论。')
    A('')
    A('**Q2. 限时等待相对立即买回有没有稳定改善？**')
    A('')
    A('没有。它是"高胜率小赢 + 低概率大输"的结构，净值由趋势段决定：')
    for tk in main5:
        d = {r: pick(tk, 21, 0.10, r, 'BE_monthly') - pick(tk, 21, 0.10, 'R1', 'BE_monthly') for r in ['R2', 'R3', 'R4']}
        regs_txt = []
        for regime, _, _ in REGIMES:
            b1, _ = regime_be(tk, 21, 0.10, 'R1', regime)
            b3, c3 = regime_be(tk, 21, 0.10, 'R3', regime)
            regs_txt.append(f"{regime} {fmt_pct(b1, 1)}→{fmt_pct(b3, 1)}{' cens' if c3 else ''}")
        A(f"- {tk}：全样本 ΔBE 相对 R1：R2 {'+' if d['R2'] > 0 else ''}{fmt_pct(d['R2'], 2)}、R3 {'+' if d['R3'] > 0 else ''}{fmt_pct(d['R3'], 2)}、R4 {'+' if d['R4'] > 0 else ''}{fmt_pct(d['R4'], 2)}；"
          f"配对 R3−R1 胜率 {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'P_diff_pos'), 0)}、中位 {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'diff_median'), 2)}、均值 {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'diff_mean'), 1)}、最差 {fmt_pct(pr(tk, 21, 0.10, 'R3-R1', 'diff_min'), 0)}；"
          f"R1→R3 分 regime：" + '，'.join(regs_txt) + '。')
    A('')
    A('规律：(a) 除 INTC 外限期越长（21→42→63）大输尾部越长、BE 越高，限期越短越接近 R1——限时等待是 R1 与 R0 之间的插值，没有"甜点"；'
      '(b) 只在震荡段 / 均值回归名字上改善（' + '；'.join(f"{rgm} {'/'.join(imp) if imp else '无'}" for rgm, imp in improved.items()) + '），在 2020–21 与 2025–今对 5 只全部恶化，NVDA 五段全部恶化；'
      '(c) 2018–2024 子样本里 MU/INTC 的 R0 确实好于 R1（' + f"MU {fmt_num(pick('MU', 21, 0.10, 'R0', 'BE_over_BS_2018_2024'), 2)} vs {fmt_num(pick('MU', 21, 0.10, 'R1', 'BE_over_BS_2018_2024'), 2)}，INTC {fmt_num(pick('INTC', 21, 0.10, 'R0', 'BE_over_BS_2018_2024'), 2)} vs {fmt_num(pick('INTC', 21, 0.10, 'R1', 'BE_over_BS_2018_2024'), 2)}" +
      '），但仅 2025 一段就把 MU 的 R0 从 ' + fmt_pct(pick('MU', 21, 0.10, 'R0', 'BE_monthly_2018_2024'), 2) + ' 拉到 ' + fmt_pct(pick('MU', 21, 0.10, 'R0', 'BE_monthly'), 2) +
      '。用户策略要在"AI 资本开支加速"时卖——正是趋势段，等待规则在那里最伤。')
    A('')
    A('**Q3. 放宽价位到 1.05K / 1.10K 值不值？**')
    A('')
    for tk in main5:
        A(f"- {tk}：BE/BS R4/R5/R6 = {fmt_num(pick(tk, 21, 0.10, 'R4', 'BE_over_BS'), 2)}/{fmt_num(pick(tk, 21, 0.10, 'R5', 'BE_over_BS'), 2)}/{fmt_num(pick(tk, 21, 0.10, 'R6', 'BE_over_BS'), 2)}（R1 {fmt_num(pick(tk, 21, 0.10, 'R1', 'BE_over_BS'), 2)}）；"
          f"回落成功 {fmt_pct(pick(tk, 21, 0.10, 'R4', 'P_hit'), 0)}→{fmt_pct(pick(tk, 21, 0.10, 'R5', 'P_hit'), 0)}→{fmt_pct(pick(tk, 21, 0.10, 'R6', 'P_hit'), 0)}；"
          f"最差 10% 均值 {fmt_pct(pick(tk, 21, 0.10, 'R4', 'rel_worst10_mean'), 0)}→{fmt_pct(pick(tk, 21, 0.10, 'R5', 'rel_worst10_mean'), 0)}→{fmt_pct(pick(tk, 21, 0.10, 'R6', 'rel_worst10_mean'), 0)}；"
          f"f_cash {fmt_pct(pick(tk, 21, 0.10, 'R4', 'f_cash'), 1)}→{fmt_pct(pick(tk, 21, 0.10, 'R5', 'f_cash'), 1)}→{fmt_pct(pick(tk, 21, 0.10, 'R6', 'f_cash'), 1)}。")
    A('')
    A('不值得作为独立规则。放宽价位让更多事件在到期当天（overshoot 已在容忍内）就买回，行为向 R1 收敛：BE、尾部、现金期同步向 R1 靠近，'
      f"R6 只在 GOOGL 上以 {fmt_num(pick('GOOGL', 21, 0.10, 'R6', 'BE_over_BS'), 2)} vs {fmt_num(pick('GOOGL', 21, 0.10, 'R1', 'BE_over_BS'), 2)} 略胜 R1，NVDA/TSM/MU/INTC 上仍高于 R1；"
      '对均值回归的 INTC 放宽反而变差（R5 > R4）。它的意义是"让等待少亏"，不是"比不等更好"。')
    A('')
    A('**Q4. 建议 Phase B 的基准规则：R1（到期立即按 close[e] 买回）**')
    A('')
    A(f'1. 全样本 {tot} 个大权重组合里 R1 的 BE/BS 有 {win_raw["R1"]} 个最低；R1 输掉时差距 ≤{fmt_num(gap_raw, 2)} 倍 BS，R1 赢时对 R3 的优势是 ' +
      f"NVDA {fmt_num(pick('NVDA', 21, 0.10, 'R3', 'BE_over_BS') - pick('NVDA', 21, 0.10, 'R1', 'BE_over_BS'), 1)}、MU {fmt_num(pick('MU', 21, 0.10, 'R3', 'BE_over_BS') - pick('MU', 21, 0.10, 'R1', 'BE_over_BS'), 1)}、TSM {fmt_num(pick('TSM', 21, 0.10, 'R3', 'BE_over_BS') - pick('TSM', 21, 0.10, 'R1', 'BE_over_BS'), 1)} 倍 BS。输小赢大。")
    A('2. 最差 regime 的 BE，R1 在 5 只上都低于 R3（' + '、'.join(f"{tk} {fmt_pct(worst_regime_be(tk, 21, 0.10, 'R1'), 0)} vs {fmt_pct(worst_regime_be(tk, 21, 0.10, 'R3'), 0)}" for tk in main5) +
      '）。基准规则要在用户实际会卖出的 regime（趋势段）里可控，R1 是唯一满足的。')
    A('3. R1 是唯一 f_cash=0 的规则：slice 永远持股，每年卖满 ' + fmt_num(pick('NVDA', 21, 0.10, 'R1', 'sell_periods_per_year'), 0) + ' 期；等待规则每年只卖 (1−f_cash) 的期数，NVDA 上 R0 ' +
      fmt_num(pick('NVDA', 21, 0.10, 'R0', 'sell_periods_per_year'), 1) + ' 期、R3 ' + fmt_num(pick('NVDA', 21, 0.10, 'R3', 'sell_periods_per_year'), 1) + ' 期、R4 ' + fmt_num(pick('NVDA', 21, 0.10, 'R4', 'sell_periods_per_year'), 1) +
      ' 期。这压缩的是收入规模，不是盈亏平衡——BE 是每期口径，现金期少收权利金也少承担损失，所以 BE 不需要按 f_cash 修正；Phase B 可直接用 BE 对照真实 IV 权利金。')
    A('4. R1 的代价只有 overshoot，就是标准备兑 call 的损失，可以被期权市场直接定价（Phase B 的核心问题"IV 权利金能否覆盖 BE"口径最干净）；等待规则的代价混入了买回后的股票漂移，与期权定价无关。')
    A(f"5. 反证要保留：MU/INTC 在 2018–2024 上 R0 明显更好（BE/BS {fmt_num(pick('MU', 21, 0.10, 'R0', 'BE_over_BS_2018_2024'), 2)}/{fmt_num(pick('INTC', 21, 0.10, 'R0', 'BE_over_BS_2018_2024'), 2)} vs R1 {fmt_num(pick('MU', 21, 0.10, 'R1', 'BE_over_BS_2018_2024'), 2)}/{fmt_num(pick('INTC', 21, 0.10, 'R1', 'BE_over_BS_2018_2024'), 2)}），"
      '说明"等回落"在均值回归名字的非趋势段有真实价值。这应作为 Phase C 的 **条件触发**（无趋势信号时才允许等待）进入检验，而不是进基准。Phase B 表格里对 R1 基准并列一列 R3 即可。')
    A('')

    # ---------------- 附 ----------------
    A('## 附 A：非重叠相位离散度（R1 vs R3，x=10%）')
    A('')
    A('| 名字 | T | R1 BE 相位 min–max | R3 BE 相位 min–max | R0 BE 相位 min–max |')
    A('|---|---|---|---|---|')
    for tk in TICKERS:
        for T in TS:
            cells = []
            for r in ['R1', 'R3', 'R0']:
                cells.append(f"{fmt_pct(pick(tk, T, 0.10, r, 'BE_phase_min'), 2)}–{fmt_pct(pick(tk, T, 0.10, r, 'BE_phase_max'), 2)}")
            A(f'| {tk} | {T} | ' + ' | '.join(cells) + ' |')
    A('')
    A('## 附 B：口径说明')
    A('')
    A('- R0 与 B 报告的 `rel_pnl_mean`、R1 与 B 报告的 `rel_imm_mean` 逐 (名字,x,T) 一致（见脚本自检输出）。')
    A('- 价位条件从到期日 e 起检查（含 e）。对 m=1 的规则 close[e]≥K 使 e 日不触发（除 close[e]=K 的等号情形），与 B 报告一致；对 R5/R6，若 overshoot 已 ≤5%/10% 则在 e 日按 close[e] 买回 = 该事件退化为 R1。')
    A('- f_cash 用稳态视角：一个周期 = T 日持股（收一期权利金）+ 被行权后 w 日现金；E[w] 对未行权起点记 0，对 R0 未回落记 252（真实更长，R0 的 f_cash 是下界）。'
      'f_cash 不作为 BE 的修正因子：BE/(1−f_cash) 只给权利金打折、不给损失打折，重复计入现金期；零漂移 GBM 上串联执行的真实每期盈亏平衡与 BE 一致、与 BE/(1−f_cash) 不一致（`src/phaseA_B2_verify.py` §6）。')
    A('- R5/R6 从 e 日起检查价位是定义选择（overshoot 已在容忍内 → 当天按 close[e] 买回 = R1）。改为 e+1 起的敏感性见 `src/phaseA_B2_verify.py` §5：R6 在 NVDA/TSM/MU/INTC 上仍高于 R1，结论 4 不变。')
    A('- 现金不计息；复权价；无条件（每个交易日都卖）。Phase B 在触发子集上重算。')
    A('- LITE、SOXX、SMH 只作对照，未进入"5 只大权重"计数。')
    (OUT / 'B2_reentry_variants.md').write_text('\n'.join(L), encoding='utf-8')
    print('report written')


if __name__ == '__main__':
    main()
