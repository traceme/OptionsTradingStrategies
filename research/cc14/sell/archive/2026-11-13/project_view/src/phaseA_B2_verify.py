#!/usr/bin/env python3
"""
核查 phaseA_B2_reentry_variants.py：
  1. R0/R1 与 B 报告逐 (ticker,x,T) 一致
  2. 随机抽查行权事件，用独立的逐日循环重算 R0/R1/R3/R5，对照 detail csv
  3. 独立重算两个 (ticker,x,T) 组合的全部规则汇总（rel_mean、非重叠 BE、f_cash、P_hit、BE/BS），对照 summary csv
  4. 报告中引用的关键数字（regime、配对、day-e 触发比例、2018–2024 子样本）
  5. 敏感性：R5/R6 若从 e+1 起（而非 e 起）检查价位
  6. BE_adj = BE/(1−f_cash) 的概念检验：零漂移 GBM 上，"等 w 日再买回" 与 R1 的每期 BE 相同、f_cash 不同，
     串联执行的真实每期盈亏平衡权利金应与每期 BE 一致，而不是 BE/(1−f_cash)
输出：stdout + research/phaseA/B2_verify_spotchecks.csv
"""
import sys

import numpy as np
import pandas as pd
from pathlib import Path
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'research' / 'phaseA'
close = pd.read_csv(ROOT / 'data' / 'prices_close.csv', index_col=0, parse_dates=True)
detail = pd.read_csv(OUT / 'B2_reentry_variants_detail.csv', parse_dates=['date'])
summ = pd.read_csv(OUT / 'B2_reentry_variants_summary.csv')
paired = pd.read_csv(OUT / 'B2_reentry_variants_paired.csv')
reg = pd.read_csv(OUT / 'B2_reentry_variants_regime.csv')
bsum = pd.read_csv(OUT / 'B_breach_reentry_summary.csv')
HORIZON = 252
checks = []


def rec(check, reported, recomputed, tol=None, match=None):
    if match is None:
        match = abs(float(reported) - float(recomputed)) <= tol
    checks.append({'check': check, 'reported': reported, 'recomputed': recomputed, 'match': bool(match)})
    print(f"[{'OK ' if match else 'BAD'}] {check}: reported={reported} recomputed={recomputed}")


def bs_call_pct(sigma, T_days, x):
    tau = T_days / 252.0
    k = 1.0 + x
    st = sigma * np.sqrt(tau)
    d1 = (-np.log(k) + 0.5 * sigma ** 2 * tau) / st
    return norm.cdf(d1) - k * norm.cdf(d1 - st)


# ---------------------------------------------------------------- 独立实现（逐日循环，不复用原脚本函数）
def rule_event(cv, e, K, limit, m, start_offset=0):
    """从 e+start_offset 日起逐日检查 close<=m*K。返回 (买回日 j 或 None, 现金天数, 是否价位触发)。
    limit=None 无限等待到 E=e+252；limit=0 立即在 e 买回；否则限期 limit 日，未触发则第 limit 日按 close[e+limit] 买回。"""
    E = e + HORIZON
    if limit == 0:
        return e, 0, False
    last = E if limit is None else e + limit
    d = e + start_offset
    while d <= last:
        if cv[d] <= m * K:
            return d, d - e, True
        d += 1
    if limit is None:
        return None, HORIZON, False
    return e + limit, limit, False


def rel_pnl(cv, i, T, x, limit, m, start_offset=0):
    S = cv[i]
    K = S * (1 + x)
    e = i + T
    E = e + HORIZON
    if cv[e] < K:
        return 0.0, 0, np.nan
    j, cd, hit = rule_event(cv, e, K, limit, m, start_offset)
    val = K / cv[j] * cv[E] if j is not None else K
    return (val - cv[E]) / S, cd, (1.0 if hit else 0.0)


RULES = {'R0': (None, 1.0), 'R1': (0, 1.0), 'R2': (21, 1.0), 'R3': (42, 1.0), 'R4': (63, 1.0), 'R5': (63, 1.05), 'R6': (63, 1.10)}


def full_recompute(tk, x, T, start_offset=0, rules=RULES, date_hi=None):
    c = close[tk].dropna()
    cv = c.values.astype(float)
    dates = c.index
    n = len(cv)
    start_idx = max(60, int(np.searchsorted(dates.values, np.datetime64('2018-01-01'))))
    lr = np.diff(np.log(cv), prepend=np.nan)
    rv = pd.Series(lr).rolling(63).std().values * np.sqrt(252)
    rows = []
    for i in range(start_idx, n):
        if i + T > n - 1:
            continue
        if date_hi is not None and dates[i] > pd.Timestamp(date_hi):
            continue
        has_end = i + T + HORIZON <= n - 1
        row = {'i': i, 'has_end': has_end, 'bs': bs_call_pct(rv[i], T, x), 'assigned': cv[i + T] >= cv[i] * (1 + x)}
        if has_end:
            for r, (lim, m) in rules.items():
                rp, cd, hit = rel_pnl(cv, i, T, x, lim, m, start_offset)
                row[f'rel_{r}'] = rp
                row[f'cash_{r}'] = cd
                row[f'hit_{r}'] = hit
        rows.append(row)
    df = pd.DataFrame(rows)
    p = df[df.has_end]
    phase = (p.i - p.i.min()) % T
    out = {}
    bs_m = df.bs.mean() * 21 / T
    for r in rules:
        m_no = p.groupby(phase)[f'rel_{r}'].mean().mean()
        be = max(0.0, -m_no) * 21 / T
        cash = p[f'cash_{r}'].mean()
        out[r] = {'rel_mean_all': p[f'rel_{r}'].mean(), 'BE_monthly': be, 'BE_over_BS': be / bs_m,
                  'f_cash': cash / (T + cash), 'P_hit': p.loc[p.assigned, f'hit_{r}'].mean(),
                  'n_pnl': len(p), 'n_assigned_pnl': int(p.assigned.sum()), 'bs_m': bs_m,
                  'day_e_share': (p.loc[p.assigned, f'cash_{r}'] == 0).mean()}
    return out, df


def pick(tk, T, x, r, col):
    q = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x) & (summ.rule == r)]
    return q.iloc[0][col]


print('=' * 80)
print('1. R0/R1 与 B 报告一致性（全部 ticker×x×T 交集）')
chk = summ[summ.rule.isin(['R0', 'R1'])].merge(bsum[['ticker', 'x', 'T', 'rel_pnl_mean', 'rel_imm_mean', 'n_pnl', 'no_breakeven_monthly', 'breakeven_monthly_immediate']],
                                               on=['ticker', 'x', 'T'], suffixes=('', '_B'))
d0 = (chk[chk.rule == 'R0'].rel_mean_all - chk[chk.rule == 'R0'].rel_pnl_mean).abs().max()
d1 = (chk[chk.rule == 'R1'].rel_mean_all - chk[chk.rule == 'R1'].rel_imm_mean).abs().max()
dn = (chk.n_pnl - chk.n_pnl_B).abs().max()
rec('max|R0 rel_mean_all − B rel_pnl_mean| (n=%d combos)' % (chk.rule == 'R0').sum(), 0.0, f'{d0:.2e}', match=d0 <= 1e-12)
rec('max|R1 rel_mean_all − B rel_imm_mean|', 0.0, f'{d1:.2e}', match=d1 <= 1e-12)
rec('max|n_pnl − n_pnl_B|', 0, int(dn), match=dn == 0)
rec('NVDA x=10% T=21 R0 BE 月化(非重叠) vs B no_breakeven_monthly', f"{pick('NVDA', 21, 0.10, 'R0', 'BE_monthly'):.6f}",
    f"{chk[(chk.ticker == 'NVDA') & (chk.x == 0.10) & (chk['T'] == 21) & (chk.rule == 'R0')].no_breakeven_monthly.iloc[0]:.6f}", tol=1e-9)
rec('NVDA x=10% T=21 R0 BE 月化(重叠) = 23.86%', 0.2386, pick('NVDA', 21, 0.10, 'R0', 'BE_monthly_overlap'), tol=5e-5)
rec('NVDA x=10% T=21 R1 BE 月化 = 6.66%', 0.0666, pick('NVDA', 21, 0.10, 'R1', 'BE_monthly'), tol=5e-5)

print('=' * 80)
print('2. 随机行权事件独立重算（R0/R1/R3/R5，另加 R6），对照 detail csv（csv 保留 6 位小数）')
rng = np.random.default_rng(20260927)
ev = detail[(detail.has_end) & (detail.assigned == 1)]
sample_specs = [('NVDA', 0.10, 21, 4), ('MU', 0.15, 21, 2), ('TSM', 0.10, 42, 2), ('INTC', 0.12, 21, 2), ('GOOGL', 0.15, 42, 1)]
n_bad = 0
n_tot = 0
for tk, x, T, k in sample_specs:
    g = ev[(ev.ticker == tk) & (ev.x == x) & (ev['T'] == T)]
    pickrows = g.iloc[rng.choice(len(g), size=k, replace=False)]
    cv = close[tk].dropna().values.astype(float)
    for _, row in pickrows.iterrows():
        i = int(row.i)
        for r in ['R0', 'R1', 'R3', 'R5', 'R6']:
            lim, m = RULES[r]
            rp, cd, hit = rel_pnl(cv, i, T, x, lim, m)
            ok = abs(rp - row[f'rel_{r}']) <= 1.5e-6 and cd == row[f'cash_{r}'] and hit == row[f'hit_{r}']
            n_tot += 1
            n_bad += (not ok)
            if not ok or r in ('R3', 'R5'):
                print(f"   {'OK ' if ok else 'BAD'} {tk} {row.date.date()} x={x} T={T} {r}: rel {row[f'rel_{r}']:.6f} vs {rp:.6f}, cash {row[f'cash_{r}']:.0f} vs {cd}, hit {row[f'hit_{r}']:.0f} vs {hit:.0f}")
rec(f'随机 {n_tot // 5} 个行权事件 × 5 规则 逐位一致 (|diff|≤1.5e-6, cash/hit 相等)', n_tot, n_tot - n_bad, match=n_bad == 0)

print('=' * 80)
print('3. 独立重算两个组合的全部规则汇总')
for tk, x, T in [('NVDA', 0.10, 21), ('TSM', 0.15, 42)]:
    out, _ = full_recompute(tk, x, T)
    for r in RULES:
        for col, tol in [('rel_mean_all', 1e-9), ('BE_monthly', 1e-9), ('BE_over_BS', 1e-6), ('f_cash', 1e-9)]:
            rec(f'{tk} x={x} T={T} {r} {col}', f"{pick(tk, T, x, r, col):.6f}", f"{out[r][col]:.6f}", tol=tol)
        if r != 'R1':
            rec(f'{tk} x={x} T={T} {r} P_hit', f"{pick(tk, T, x, r, 'P_hit'):.6f}", f"{out[r]['P_hit']:.6f}", tol=1e-9)
    rec(f'{tk} x={x} T={T} n_pnl / n_assigned_pnl', f"{int(pick(tk, T, x, 'R0', 'n_pnl'))}/{int(pick(tk, T, x, 'R0', 'n_assigned_pnl'))}",
        f"{out['R0']['n_pnl']}/{out['R0']['n_assigned_pnl']}",
        match=(out['R0']['n_pnl'] == pick(tk, T, x, 'R0', 'n_pnl')) and (out['R0']['n_assigned_pnl'] == pick(tk, T, x, 'R0', 'n_assigned_pnl')))

print('=' * 80)
print('4. 报告引用数字')
# 4a. 2018–2024 子样本 MU R0
out_sub, _ = full_recompute('MU', 0.10, 21, date_hi='2024-12-31')
rec('MU x=10% T=21 R0 BE 月化 2018–2024', f"{pick('MU', 21, 0.10, 'R0', 'BE_monthly_2018_2024'):.6f}", f"{out_sub['R0']['BE_monthly']:.6f}", tol=1e-9)
rec('MU x=10% T=21 R1 BE/BS 2018–2024', f"{pick('MU', 21, 0.10, 'R1', 'BE_over_BS_2018_2024'):.4f}", f"{out_sub['R1']['BE_over_BS']:.4f}", tol=1e-3)
# 4b. regime NVDA 2023-2024 R1/R3 (重叠 BE)，MU 2025-今 censored R1/R3
_, dfn = full_recompute('NVDA', 0.10, 21)
cN = close['NVDA'].dropna()
dfn['date'] = cN.index[dfn.i.values]
g = dfn[(dfn.date >= '2023-01-01') & (dfn.date <= '2024-12-31') & dfn.has_end]
for r in ['R1', 'R3']:
    q = reg[(reg.ticker == 'NVDA') & (reg.x == 0.10) & (reg['T'] == 21) & (reg.rule == r) & (reg.regime == '2023-2024')].iloc[0]
    rec(f'NVDA 2023-2024 {r} BE 月化(重叠)', f"{q.BE_monthly:.6f}", f"{max(0, -g[f'rel_{r}'].mean()):.6f}", tol=1e-9)


def censored_mean(tk, x, T, r, lo, hi):
    """censored 终点：Ec=min(E,n-1)；限时规则未到强制买回日 → 持现金 K。"""
    c = close[tk].dropna()
    cv = c.values.astype(float)
    n = len(cv)
    lim, m = RULES[r]
    vals = []
    for i in range(60, n):
        d = c.index[i]
        if d < pd.Timestamp(lo) or d > pd.Timestamp(hi) or i + T > n - 1:
            continue
        S = cv[i]
        K = S * (1 + x)
        e = i + T
        Ec = min(e + HORIZON, n - 1)
        if cv[e] < K:
            vals.append(0.0)
            continue
        if Ec <= e:
            continue
        if lim == 0:
            j = e
        else:
            last = Ec if lim is None else min(e + lim, Ec)
            j = None
            for dd in range(e, last + 1):
                if cv[dd] <= m * K:
                    j = dd
                    break
            if j is None and lim is not None and e + lim <= Ec:
                j = e + lim
        valc = K / cv[j] * cv[Ec] if j is not None else K
        vals.append((valc - cv[Ec]) / S)
    return np.mean(vals), len(vals)


for r in ['R1', 'R3']:
    q = reg[(reg.ticker == 'MU') & (reg.x == 0.10) & (reg['T'] == 21) & (reg.rule == r) & (reg.regime == '2025-今')].iloc[0]
    mc, nc = censored_mean('MU', 0.10, 21, r, '2025-01-01', '2099-12-31')
    rec(f'MU 2025-今 {r} BE 月化 censored', f"{q.BE_monthly_censored:.6f} (n={int(q.n_pnl_censored)})", f"{max(0, -mc):.6f} (n={nc})", match=abs(q.BE_monthly_censored - max(0, -mc)) <= 1e-9 and nc == q.n_pnl_censored)
# 4c. 配对 NVDA R3−R1
pa = dfn[dfn.has_end & dfn.assigned]
d = pa.rel_R3 - pa.rel_R1
q = paired[(paired.ticker == 'NVDA') & (paired.x == 0.10) & (paired['T'] == 21) & (paired.pair == 'R3-R1')].iloc[0]
rec('NVDA R3−R1 胜率', f"{q.P_diff_pos:.4f}", f"{(d > 0).mean():.4f}", tol=1e-9)
rec('NVDA R3−R1 中位差', f"{q.diff_median:.6f}", f"{d.median():.6f}", tol=1e-9)
rec('NVDA R3−R1 均值差', f"{q.diff_mean:.6f}", f"{d.mean():.6f}", tol=1e-9)
rec('NVDA R3−R1 P10', f"{q.diff_p10:.6f}", f"{d.quantile(0.10):.6f}", tol=1e-9)
# 4d. R6 到期当天触发比例（x=10%, T=21，5 只）
main5 = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC']
shares = {}
for tk in main5:
    o, _ = full_recompute(tk, 0.10, 21)
    shares[tk] = o['R6']['day_e_share']
rec('R6 到期当天触发比例范围（报告 65%–95%）', '0.65–0.95', f"{min(shares.values()):.3f}–{max(shares.values()):.3f}",
    match=round(min(shares.values()), 2) == 0.65 and round(max(shares.values()), 2) == 0.95)
print('   R6 day-e share:', {k: round(v, 3) for k, v in shares.items()})

# 4e. 结论 1 的文字："R1 输掉的组合都在 GOOGL T=21 与 INTC T=42"
lost = []
for tk in main5:
    for T in [21, 42]:
        for x in [0.10, 0.12, 0.15]:
            q = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)].set_index('rule')['BE_over_BS']
            if q.idxmin() != 'R1':
                lost.append(f'{tk} T={T} x={x:.0%}→{q.idxmin()} (gap {q["R1"] - q.min():.3f})')
print('   R1 在 BE/BS 下输掉的组合:', lost)
only_two = all(('GOOGL T=21' in s) or ('INTC T=42' in s) for s in lost)
print(f"   旧文字'都在 GOOGL T=21 与 INTC T=42' 成立？{only_two}（修复前报告文字错误，已改为程序生成列表）")
md = (OUT / 'B2_reentry_variants.md').read_text(encoding='utf-8')
line1 = [l for l in md.splitlines() if l.startswith('**1. 哪个规则')][0]
named = all(f"{s.split(' x=')[0]}" in line1 and f"x={s.split('x=')[1].split('→')[0]} {s.split('→')[1].split(' ')[0]}" in line1 for s in lost)
rec(f'结论1 现文字列出的 R1 输掉组合 = csv 中全部 {len(lost)} 个', f'{len(lost)} 个', '全部命名' if named else '有缺漏', match=named)

print('=' * 80)
print('5. 敏感性：R5/R6 价位检查从 e+1 起（当前脚本从 e 起）—— x=10%, T=21')
rows5 = []
for tk in main5:
    o0, _ = full_recompute(tk, 0.10, 21, start_offset=0, rules={'R1': RULES['R1'], 'R4': RULES['R4'], 'R5': RULES['R5'], 'R6': RULES['R6']})
    o1, _ = full_recompute(tk, 0.10, 21, start_offset=1, rules={'R4': RULES['R4'], 'R5': RULES['R5'], 'R6': RULES['R6']})
    rows5.append({'ticker': tk, 'R1': o0['R1']['BE_over_BS'], 'R4': o0['R4']['BE_over_BS'],
                  'R5(e)': o0['R5']['BE_over_BS'], 'R5(e+1)': o1['R5']['BE_over_BS'],
                  'R6(e)': o0['R6']['BE_over_BS'], 'R6(e+1)': o1['R6']['BE_over_BS'],
                  'R6 f_cash(e)': o0['R6']['f_cash'], 'R6 f_cash(e+1)': o1['R6']['f_cash']})
s5 = pd.DataFrame(rows5).set_index('ticker')
print(s5.round(3).to_string())
r6_still_worse = all(s5.loc[tk, 'R6(e+1)'] > s5.loc[tk, 'R1'] for tk in ['NVDA', 'TSM', 'MU', 'INTC'])
rec('R6 从 e+1 起后 NVDA/TSM/MU/INTC 仍高于 R1（结论 4 稳健）', 'True', str(r6_still_worse), match=r6_still_worse)

print('=' * 80)
print('6. BE_adj = BE/(1−f_cash) 概念检验（零漂移 GBM，σ=40%，T=21，x=10%，10 年 × 600 条路径）')
print('   零漂移下任何有界买回停时 j 都有 E[K·cv[E]/cv[j]] = K，所以 R1 / W42（固定等 42 日）/ R3（≤K 或第 42 日）的每期期望损失相同，f_cash 不同。')
print('   串联执行（一份 slice 连续卖 call，权利金按 S_t 的 p 收现金、不计息，终点与持有不动比）：真实每期盈亏平衡 p* = Σ缺口/ΣS_t。')
print('   若 BE_adj 正确，p*(等待规则)/p*(R1) 应 ≈ BE_adj 比值 = 1/(1−f_cash)；若 BE 已是正确的每期口径，应 ≈ 1。')
rng = np.random.default_rng(7)
sigma, T, x, W = 0.40, 21, 0.10, 42
n_days, n_paths = 252 * 10, 600
dt = 1 / 252
z = rng.standard_normal((n_paths, n_days))
logp = np.cumsum((-0.5 * sigma ** 2) * dt + sigma * np.sqrt(dt) * z, axis=1)
paths = 100 * np.exp(logp)


def synth_buyback(cv, e, K, kind):
    """返回买回日 j。R1: e；W42: e+42；R3: e..e+42 内首次 close<=K，否则 e+42。"""
    if kind == 'R1':
        return e
    if kind == 'W42':
        return e + W
    for d in range(e, e + W + 1):
        if cv[d] <= K:
            return d
    return e + W


def per_start_stats(cv, kind):
    n = len(cv)
    rels, cash = [], []
    for i in range(0, n - T - HORIZON):
        S = cv[i]
        K = S * (1 + x)
        e = i + T
        E = e + HORIZON
        if cv[e] < K:
            rels.append(0.0)
            cash.append(0)
            continue
        j = synth_buyback(cv, e, K, kind)
        rels.append((K / cv[j] * cv[E] - cv[E]) / S)
        cash.append(j - e)
    rels, cash = np.array(rels), np.array(cash)
    return -rels.mean(), cash.mean() / (T + cash.mean())


def chained(cv, kind):
    """串联：返回 (Σ sh_t·S_t 权利金基数, 终点股数缺口价值)。"""
    n = len(cv)
    sh, t, prem_base = 1.0, 0, 0.0
    while t + T + W <= n - 1:
        prem_base += sh * cv[t]
        e = t + T
        K = cv[t] * (1 + x)
        if cv[e] >= K:
            j = synth_buyback(cv, e, K, kind)
            sh = sh * K / cv[j]
            t = j
        else:
            t = e
    return prem_base, (1.0 - sh) * cv[n - 1]


res = {}
for kind in ['R1', 'W42', 'R3']:
    be_ps, fc, pb, sf = [], [], 0.0, 0.0
    for k in range(n_paths):
        b, f = per_start_stats(paths[k], kind)
        be_ps.append(b)
        fc.append(f)
        a, s = chained(paths[k], kind)
        pb += a
        sf += s
    be_ps, fc = np.mean(be_ps), np.mean(fc)
    res[kind] = {'BE_per_period': be_ps, 'f_cash': fc, 'BE_adj': be_ps / (1 - fc), 'chained_p*': sf / pb}
    print(f"   {kind:4s}: 每期 BE={be_ps:.4f}  f_cash={fc:.3f}  BE_adj=BE/(1−f)={be_ps / (1 - fc):.4f}  串联真实 p*={sf / pb:.4f}")
for kind in ['W42', 'R3']:
    ratio_be = res[kind]['BE_per_period'] / res['R1']['BE_per_period']
    ratio_adj = res[kind]['BE_adj'] / res['R1']['BE_adj']
    ratio_chain = res[kind]['chained_p*'] / res['R1']['chained_p*']
    print(f"   {kind}/R1 比值：每期 BE {ratio_be:.3f}；BE_adj {ratio_adj:.3f}；串联真实 p* {ratio_chain:.3f}")
    rec(f'零漂移 GBM：串联真实 p*({kind})/p*(R1) 接近 BE 比值(≈1) 而非 BE_adj 比值', f'BE_adj 比值 {ratio_adj:.3f}',
        f'串联 {ratio_chain:.3f}（BE 比值 {ratio_be:.3f}）', match=abs(ratio_chain - ratio_be) < abs(ratio_chain - ratio_adj))

pd.DataFrame(checks).to_csv(OUT / 'B2_verify_spotchecks.csv', index=False)
nb = sum(not c['match'] for c in checks)
print('=' * 80)
print(f'共 {len(checks)} 项核对，{nb} 项不一致。写入 research/phaseA/B2_verify_spotchecks.csv')

# ---------------------------------------------------------------- 断言与状态（OPT-05）：不一致即非零退出
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_status as VS  # noqa: E402
fails = [f"{c['check']}: reported={c['reported']} recomputed={c['recomputed']}" for c in checks if not c['match']]
if len(checks) < 85:  # 92 项核查（2026-09-27 基线），少于 85 说明某段核查被跳过
    fails.append(f'核查项数 {len(checks)} < 85')
sys.exit(VS.finish(OUT, 'phaseA_B2_verify', len(checks), fails,
                   '范围：买回规则变体（R0–R6）的逐事件独立重算、两组 (ticker,x,T) 全规则汇总、报告引用数字与 BE_adj 概念检验（零漂移 GBM，固定种子）。',
                   outputs=[OUT / 'B2_verify_spotchecks.csv']))
