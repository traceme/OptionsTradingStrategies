#!/usr/bin/env python3
"""独立重算任务 B / C 的若干抽查点（与原脚本不共享任何函数；用显式循环实现）。

用法：python3 -W ignore src/phaseA_verify.py
输出：research/phaseA/verify_spotchecks.csv + stdout 对照表
"""
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = str(Path(__file__).resolve().parents[1])
close = pd.read_csv(f'{ROOT}/data/prices_close.csv', index_col=0, parse_dates=True)
high = pd.read_csv(f'{ROOT}/data/prices_high.csv', index_col=0, parse_dates=True)
summ = pd.read_csv(f'{ROOT}/research/phaseA/B_breach_reentry_summary.csv')
cond = pd.read_csv(f'{ROOT}/research/phaseA/C_conditional_stats.csv')
pool = pd.read_csv(f'{ROOT}/research/phaseA/C_pooled_stats.csv')
fx = pd.read_csv(f'{ROOT}/research/phaseA/C_fixed_threshold_stats.csv')
base = pd.read_csv(f'{ROOT}/research/phaseA/C_unconditional_base.csv')

rows = []


def add(check, reported, recomputed, tol):
    ok = (abs(reported - recomputed) <= tol) if (reported is not None and not np.isnan(reported)) else False
    rows.append(dict(check=check, reported=reported, recomputed=recomputed, abs_diff=abs(reported - recomputed), match=ok))


# ---------------------------------------------------------------- B：显式逐日循环重算
def breach_reentry(tk, x, T, start='2018-01-01', H=252, end_start=None):
    """返回每个起点的 dict：assigned, touched_high, re252(仅窗口完整), rel(完整终点), rel_imm_expiry, rel_imm_terminal"""
    c = close[tk].dropna()
    h = high[tk].reindex(c.index)
    cv, hv, dates = c.values, h.values, c.index
    n = len(cv)
    i0 = int(np.searchsorted(dates.values, pd.Timestamp(start).to_datetime64()))
    i0 = max(i0, 60)
    out = []
    for i in range(i0, n):
        e = i + T
        if e > n - 1:
            break
        if end_start is not None and dates[i] > pd.Timestamp(end_start):
            break
        S = cv[i]
        K = S * (1 + x)
        rec = dict(date=dates[i], S=S, K=K)
        rec['assigned'] = cv[e] >= K
        rec['touched_high'] = hv[i + 1:e + 1].max() >= K
        rec['touched_close'] = cv[i + 1:e + 1].max() >= K
        E = e + H
        rec['has_end'] = E <= n - 1
        rec['re252'] = np.nan
        rec['rel'] = np.nan
        rec['rel_imm_expiry'] = np.nan
        rec['rel_imm_terminal'] = np.nan
        rec['rel_imm_script'] = -(cv[e] / K - 1.0) * (1 + x) if rec['assigned'] else 0.0   # 原脚本：全部 has_exp 起点
        if rec['assigned']:
            # 到期后首次收盘 <= K
            j = None
            for k in range(e + 1, n):
                if cv[k] <= K:
                    j = k
                    break
            if (n - 1) - e >= H:
                rec['re252'] = 1.0 if (j is not None and j - e <= H) else 0.0
            if rec['has_end']:
                if j is not None and j <= E:
                    val = K / cv[j] * cv[E]
                else:
                    val = K
                rec['rel'] = (val - cv[E]) / S
                # 立即按到期收盘买回：损失 = (K - cv[e]) 美元 = (K/cv[e]-1) 股
                rec['rel_imm_expiry'] = (K - cv[e]) / S                       # 原脚本口径（在到期日计价）
                rec['rel_imm_terminal'] = (K / cv[e] - 1.0) * cv[E] / S       # 与等回落同一终点计价
        else:
            if rec['has_end']:
                rec['rel'] = 0.0
                rec['rel_imm_expiry'] = 0.0
                rec['rel_imm_terminal'] = 0.0
        out.append(rec)
    return pd.DataFrame(out)


def pick(tk, x, T, col):
    r = summ[(summ.ticker == tk) & (np.isclose(summ.x, x)) & (summ['T'] == T)]
    return float(r.iloc[0][col]) if len(r) else np.nan


for tk, x, T in [('NVDA', 0.12, 21), ('NVDA', 0.10, 21), ('MU', 0.10, 21), ('LITE', 0.10, 21), ('TSM', 0.10, 21), ('INTC', 0.10, 42)]:
    d = breach_reentry(tk, x, T)
    tag = f'{tk} x={x:.0%} T={T}'
    add(f'B {tag} P(assigned)', pick(tk, x, T, 'P_assigned'), d.assigned.mean(), 0.002)
    add(f'B {tag} P(touched_high)', pick(tk, x, T, 'P_touched_high'), d.touched_high.mean(), 0.002)
    a = d[d.assigned]
    add(f'B {tag} P(re252)', pick(tk, x, T, 'P_re252'), a.re252.mean(), 0.002)
    add(f'B {tag} n_re252', pick(tk, x, T, 'n_re252'), a.re252.notna().sum(), 0)
    p = d[d.rel.notna()]
    add(f'B {tag} n_pnl', pick(tk, x, T, 'n_pnl'), len(p), 0)
    be = max(0, -p.rel.mean()) * 21 / T
    add(f'B {tag} BE monthly (overlap)', pick(tk, x, T, 'breakeven_monthly'), be, 0.001)
    pa = p[p.assigned]
    add(f'B {tag} rel|assigned,no-reentry', pick(tk, x, T, 'rel_pnl_mean_if_assigned_no_reentry'),
        pa[pa.re252 == 0].rel.mean(), 0.005)
    # 2018-2024 子样本
    q = p[p.date <= '2024-12-31']
    add(f'B {tag} BE monthly 2018-2024', pick(tk, x, T, 'breakeven_monthly_2018_2024'), max(0, -q.rel.mean()) * 21 / T, 0.001)
    # 立即买回：原脚本口径（到期日计价、全部 has_exp 样本）vs 同终点口径（has_end 样本）
    # 修正后：breakeven_monthly_immediate = 同终点计价（has_end 样本）；旧口径保留在 *_expirypriced_old
    be_imm_exp = max(0, -p.rel_imm_expiry.mean()) * 21 / T
    be_imm_term = max(0, -p.rel_imm_terminal.mean()) * 21 / T
    add(f'B {tag} BE imm (fixed: terminal-priced, has_end)', pick(tk, x, T, 'breakeven_monthly_immediate'), be_imm_term, 0.001)
    add(f'B {tag} BE imm old def (expiry-priced, all has_exp)', pick(tk, x, T, 'breakeven_monthly_immediate_expirypriced_old'), max(0, -d.rel_imm_script.mean()) * 21 / T, 0.001)
    rows.append(dict(check=f'[info] B {tag} BE imm expiry-priced vs terminal-priced (same has_end sample)', reported=be_imm_exp, recomputed=be_imm_term,
                     abs_diff=abs(be_imm_exp - be_imm_term), match=True))
    print(f'{tag}: BE wait={be:.4f}  imm(expiry-priced)={be_imm_exp:.4f}  imm(terminal-priced)={be_imm_term:.4f}  share_from_wait_rule: {1-be_imm_exp/be:.2f} vs {1-be_imm_term/be:.2f}')

# ---------------------------------------------------------------- C：MU 21 日收益分位 >=80% → 42 日前瞻
def filt_check(tk, T, thr=0.8):
    c = close[tk].dropna()
    ret21 = c / c.shift(21) - 1
    # 滚动 252 日分位（含当日），显式循环
    vals = ret21.values
    pct = np.full(len(vals), np.nan)
    for i in range(251, len(vals)):
        w = vals[i - 251:i + 1]
        if np.isnan(w).any():
            continue
        # pandas rank(pct=True, method='average'): (rank)/n ；用 average 处理 ties
        r = (w < w[-1]).sum() + 0.5 * ((w == w[-1]).sum() + 1)
        pct[i] = r / 252
    fwd = (c.shift(-T) / c - 1).values
    # mdd valid: 需要 t+T 在样本内（与原脚本 mdd notna 等价）
    valid = ~np.isnan(pct) & ~np.isnan(fwd)
    st = pct[valid] >= thr
    f = fwd[valid]
    hit12 = (f >= 0.12)
    return dict(n_exp=int(st.sum()), n_not=int((~st).sum()), fwd_mean_exp=f[st].mean(), fwd_mean_not=f[~st].mean(),
                hit12_exp=hit12[st].mean(), hit12_not=hit12[~st].mean(), first=c.index[valid][0])


for tk, T in [('MU', 42), ('MU', 21), ('NVDA', 42)]:
    r = filt_check(tk, T)
    q = cond[(cond.ticker == tk) & (cond['filter'] == 'ret21') & (cond.thr == 0.8) & (cond['T'] == T)].iloc[0]
    tag = f'C {tk} ret21>=80% T={T}'
    add(f'{tag} n_exp', q.n_exp, r['n_exp'], 0)
    add(f'{tag} fwd_mean_exp', q.fwd_mean_exp, r['fwd_mean_exp'], 0.001)
    add(f'{tag} fwd_mean_not', q.fwd_mean_not, r['fwd_mean_not'], 0.001)
    add(f'{tag} hit12_exp', q.hit12_exp, r['hit12_exp'], 0.002)
    add(f'{tag} d_hit12', q.d_hit12, r['hit12_exp'] - r['hit12_not'], 0.002)
    print(tag, r)

# C 无条件基准 vs B 的 P(assigned)：样本窗口不同（C 自 2015、B 自 2018）
for tk in ['NVDA', 'MU']:
    c = close[tk].dropna()
    fwd42 = c.shift(-42) / c - 1
    full = (fwd42.dropna() >= 0.12).mean()
    sub = (fwd42.dropna().loc['2018-01-01':] >= 0.12).mean()
    add(f'C base {tk} T42 P(>=+12%) 2015起', float(base[(base.ticker == tk) & (base['T'] == 42)].hit12.iloc[0]), full, 0.002)
    add(f'B {tk} x=12% T=42 P(assigned) 2018起 (vs C base 同定义)', pick(tk, 0.12, 42, 'P_assigned'), sub, 0.002)
    print(tk, 'C base(2015+)', round(full, 4), 'B(2018+)', round(sub, 4))

# ---------------------------------------------------------------- C POOL6 点估计：dist52w>=80% T42 ΔP(hit12)；固定阈值 ret21>=20% T42
LONG = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC', 'LITE']


def pool_delta(filter_fn, T, mode):
    ex, nt = [], []
    for tk in LONG:
        c = close[tk].dropna()
        sig = filter_fn(c)
        fwd = (c.shift(-T) / c - 1)
        # 原脚本 valid 还要求 mdd notna，即 t+T 在样本内，与 fwd notna 等价
        v = sig.notna() & fwd.notna()
        s = sig[v].values >= (0.8 if mode == 'pct' else mode)
        h = (fwd[v].values >= 0.12).astype(float)
        ex.append(h[s]); nt.append(h[~s])
    ex, nt = np.concatenate(ex), np.concatenate(nt)
    return ex.mean() - nt.mean(), len(ex), len(nt)


def dist52w_pct(c):
    d = c / c.rolling(252).max() - 1
    return d.rolling(252).rank(pct=True)


def ret21_raw(c):
    return c / c.shift(21) - 1


dd, ne, nn = pool_delta(dist52w_pct, 42, 'pct')
q = pool[(pool['filter'] == 'dist52w') & (pool.thr == 0.8) & (pool['T'] == 42)].iloc[0]
add('C POOL6 dist52w>=80% T42 dP(hit12)', q.d_hit12, dd, 0.002)
add('C POOL6 dist52w>=80% T42 n_exp', q.n_exp, ne, 0)
dd2, ne2, nn2 = pool_delta(ret21_raw, 42, 0.20)
q2 = fx[(fx.ticker == 'POOL6') & (fx['filter'] == 'ret21') & (fx['T'] == 42)].iloc[0]
add('C POOL6 ret21>=+20% T42 dP(hit12)', q2.d_hit12, dd2, 0.002)
add('C POOL6 ret21>=+20% T42 n_exp', q2.n_exp, ne2, 0)

# ---------------------------------------------------------------- 复权连续性
nv = close['NVDA']
add('NVDA 2024-06-07→06-10 复权日收益 (应≈+0.75%)', 0.0075, nv.loc['2024-06-10'] / nv.loc['2024-06-07'] - 1, 0.002)

res = pd.DataFrame(rows)
pd.set_option('display.width', 250)
print(res.to_string())
res.to_csv(f'{ROOT}/research/phaseA/verify_spotchecks.csv', index=False)
print('\nmismatches:', int((~res.match).sum()))

# ---------------------------------------------------------------- 断言与状态（OPT-05）：不一致即非零退出
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_status as VS  # noqa: E402
fails = [f"{r.check}: reported={r.reported} recomputed={r.recomputed}" for r in res.itertuples() if not bool(r.match)]
if len(res) < 80:  # 90 项核查（2026-09-27 基线），少于 80 说明某段核查被跳过
    fails.append(f'核查项数 {len(res)} < 80')
sys.exit(VS.finish(f'{ROOT}/research/phaseA', 'phaseA_verify', len(res), fails,
                   '范围：Phase A 任务 B（等回落/立即买回 BE、回补概率）、任务 C（技术过滤器）若干格点的独立逐日重算，与 B_/C_ 汇总 CSV 比对。',
                   outputs=[f'{ROOT}/research/phaseA/verify_spotchecks.csv']))
