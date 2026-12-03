#!/usr/bin/env python3
"""
Phase A – 任务 B：被行权概率、回落到行权价的概率、盈亏平衡权利金

规则（用户）：t 日卖出 K = S_t*(1+x) 的 call，T 个交易日后到期。到期收盘 >= K 视为被行权（按 K 卖出）。
此后等首次收盘 <= K 时按该收盘价买回；若到 t+T+252 仍未回落，则该部分一直持现金（不计利息）。
relative_pnl = (slice 终值 - 持有不动终值) / S_t，终点 = t+T+252。未被行权 -> 0。
breakeven_premium = max(0, -mean(relative_pnl))，即每期需要收到的权利金（占 S_t 比例）才能与持有不动打平。
对照"到期立即按市价买回"：relative_pnl_immediate = (K/close_exp − 1)·close_E / S_t，与等回落版本用同一终点 t+T+252、同一现金计价
（核查修正 2026-09-27：此前用 (K − close_exp)/S_t 在到期日计价，比等回落版本少乘 close_E/close_exp，低估趋势段代价 1.5–3.6 倍）。

无前视：t 日只用 t 及之前的数据（realized vol 用 t 及之前 63 日）。
输出：
  research/phaseA/B_breach_reentry_detail.csv      逐 (ticker,t,x,T) 明细
  research/phaseA/B_breach_reentry_summary.csv     按 (ticker,x,T) 汇总（重叠窗口 + 非重叠相位平均）
  research/phaseA/B_breach_reentry_regime.csv      分 regime
  research/phaseA/B_breach_reentry.md              报告
"""
import numpy as np
import pandas as pd
from scipy.stats import norm
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'phaseA'
OUT.mkdir(parents=True, exist_ok=True)

NAMES = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC', 'CRWV', 'NBIS', 'LITE', 'CBRS']
INDEX = ['SOXX', 'SMH']
TICKERS = NAMES + INDEX
XS = [0.08, 0.10, 0.12, 0.15, 0.20]
TS = [21, 42]
H_LIST = [63, 126, 252]
HORIZON = 252
START = pd.Timestamp('2018-01-01')
WARMUP = 60          # 上市后 60 个交易日再开始
RV_WIN = 63          # 用于 BS 参考权利金的历史波动率窗口（t 及之前）
CASH_RATE = 0.04     # 现金计息敏感性
REGIMES = [('2018-2019', '2018-01-01', '2019-12-31'),
           ('2020-2021', '2020-01-01', '2021-12-31'),
           ('2022', '2022-01-01', '2022-12-31'),
           ('2023-2024', '2023-01-01', '2024-12-31'),
           ('2025-今', '2025-01-01', '2099-12-31')]

close = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
high = pd.read_csv(DATA / 'prices_high.csv', index_col=0, parse_dates=True)
assert (close.index == high.index).all()
LAST_DATE = close.index[-1]


def bs_call_pct(sigma, T_days, x):
    """BS 看涨价格 / S，K=S(1+x)，r=q=0。sigma 年化。作为 Phase B 之前的粗略参考。"""
    tau = T_days / 252.0
    k = 1.0 + x
    st = sigma * np.sqrt(tau)
    d1 = (-np.log(k) + 0.5 * sigma ** 2 * tau) / st
    d2 = d1 - st
    return norm.cdf(d1) - k * norm.cdf(d2)


def run_ticker(tk):
    c = close[tk].dropna()
    h = high[tk].reindex(c.index)
    assert h.notna().all() and (h.values >= c.values - 1e-9).all(), tk
    dates = c.index
    cv = c.values.astype(float)
    hv = h.values.astype(float)
    n = len(cv)
    logret = np.diff(np.log(cv), prepend=np.nan)
    rv = pd.Series(logret).rolling(RV_WIN).std().values * np.sqrt(252)   # t 及之前
    start_idx = max(WARMUP, int(np.searchsorted(dates.values, START.to_datetime64())))
    if start_idx >= n:
        return pd.DataFrame()
    idx = np.arange(start_idx, n)
    out = []
    for T in TS:
        fwd_max_c = pd.Series(cv).rolling(T).max().shift(-T).values   # max close[i+1..i+T]
        fwd_max_h = pd.Series(hv).rolling(T).max().shift(-T).values   # max high[i+1..i+T]
        exp_idx = idx + T
        has_exp = exp_idx <= n - 1
        for x in XS:
            S = cv[idx]
            K = S * (1.0 + x)
            close_exp = np.where(has_exp, cv[np.minimum(exp_idx, n - 1)], np.nan)
            assigned = has_exp & (close_exp >= K)
            touched_c = np.where(has_exp, fwd_max_c[idx] >= K, np.nan)
            touched_h = np.where(has_exp, fwd_max_h[idx] >= K, np.nan)
            overshoot = np.where(assigned, close_exp / K - 1.0, np.nan)
            end_idx = exp_idx + HORIZON
            has_end = end_idx <= n - 1
            m = len(idx)
            wait = np.full(m, np.nan)                 # 到期后首次 close<=K 的等待交易日数（不限期）
            re = {hh: np.full(m, np.nan) for hh in H_LIST}
            rel = np.full(m, np.nan)                  # 完整 252 日终点
            rel_cens = np.full(m, np.nan)             # 终点截断到最后一个交易日（短样本用，标 censored）
            rel_imm = np.full(m, np.nan)              # 对照：到期立即按 close_exp 买回，同终点 E 计价
            cash_days = np.full(m, np.nan)            # 在 252 日窗口内持现金天数
            reentry_px_ratio = np.full(m, np.nan)     # 买回价 / K
            # 未被行权且终点可观测 -> relative_pnl = 0
            rel[(~assigned) & has_exp & has_end] = 0.0
            rel_imm[(~assigned) & has_exp & has_end] = 0.0
            rel_cens[(~assigned) & has_exp] = 0.0
            for a in np.nonzero(assigned)[0]:
                i = idx[a]
                e = i + T
                j0 = e + 1
                hit = np.nonzero(cv[j0:] <= K[a])[0]
                w = int(hit[0]) + 1 if hit.size else np.nan       # 等待天数 = j - e
                wait[a] = w
                avail = (n - 1) - e                                # 到期后可观测天数
                for hh in H_LIST:
                    # 只对窗口完整可观测（到期后至少 hh 个交易日）的事件定义，避免"早回落的算 1、未回落的不算"的向上偏差
                    if avail >= hh:
                        re[hh][a] = 1.0 if (not np.isnan(w) and w <= hh) else 0.0
                # 完整 horizon
                E = e + HORIZON
                if E <= n - 1:
                    if not np.isnan(w) and w <= HORIZON:
                        j = e + w
                        val = K[a] / cv[j] * cv[E]
                        cash_days[a] = w
                        reentry_px_ratio[a] = cv[j] / K[a]
                    else:
                        val = K[a]
                        cash_days[a] = HORIZON
                    rel[a] = (val - cv[E]) / S[a]
                    rel_imm[a] = (K[a] / cv[e] - 1.0) * cv[E] / S[a]
                # 截断版本
                Ec = min(E, n - 1)
                if Ec > e:
                    if not np.isnan(w) and w <= (Ec - e):
                        j = e + w
                        valc = K[a] / cv[j] * cv[Ec]
                    else:
                        valc = K[a]
                    rel_cens[a] = (valc - cv[Ec]) / S[a]
            bs = bs_call_pct(rv[idx], T, x)
            df = pd.DataFrame({
                'ticker': tk, 'date': dates[idx], 'i': idx, 'T': T, 'x': x,
                'S': S, 'K': K, 'has_exp': has_exp, 'has_end': has_end,
                'assigned': np.where(has_exp, assigned.astype(float), np.nan),
                'touched_close': touched_c, 'touched_high': touched_h,
                'overshoot': overshoot, 'wait_days': wait,
                're63': re[63], 're126': re[126], 're252': re[252],
                'reentry_px_ratio': reentry_px_ratio, 'cash_days': cash_days,
                'relative_pnl': rel, 'relative_pnl_censored': rel_cens, 'relative_pnl_immediate': rel_imm,
                'rv63': rv[idx], 'bs_rv_premium': bs,
            })
            out.append(df)
    return pd.concat(out, ignore_index=True)


def summarize(df):
    """对一个 (ticker,x,T) 子集计算统计量。"""
    r = {}
    e = df[df.has_exp]
    r['n_start'] = len(e)
    r['P_assigned'] = e.assigned.mean() if len(e) else np.nan
    r['P_touched_close'] = e.touched_close.mean() if len(e) else np.nan
    r['P_touched_high'] = e.touched_high.mean() if len(e) else np.nan
    a = e[e.assigned == 1]
    r['n_assigned'] = len(a)
    r['overshoot_mean'] = a.overshoot.mean()
    r['overshoot_median'] = a.overshoot.median()
    for hh in H_LIST:
        v = a[f're{hh}'].dropna()
        r[f'P_re{hh}'] = v.mean() if len(v) else np.nan
        r[f'n_re{hh}'] = len(v)
    w = a.wait_days[(a.re252 == 1)]
    r['wait_median_if_re252'] = w.median()
    r['wait_mean_if_re252'] = w.mean()
    r['reentry_px_ratio_mean'] = a.reentry_px_ratio.mean()
    p = df[df.relative_pnl.notna()]
    r['n_pnl'] = len(p)
    r['rel_pnl_mean'] = p.relative_pnl.mean()
    pa = p[p.assigned == 1]
    r['rel_pnl_mean_if_assigned'] = pa.relative_pnl.mean()
    r['rel_pnl_mean_if_assigned_reentered'] = pa[pa.re252 == 1].relative_pnl.mean()
    r['rel_pnl_mean_if_assigned_no_reentry'] = pa[pa.re252 == 0].relative_pnl.mean()
    r['rel_pnl_p10_if_assigned'] = pa.relative_pnl.quantile(0.10)
    r['P_assigned_in_pnl_sample'] = p.assigned.mean() if len(p) else np.nan
    r['cash_days_mean_if_assigned'] = pa.cash_days.mean()
    r['rel_pnl_median_if_assigned'] = pa.relative_pnl.median()
    r['P_rel_pnl_pos_if_assigned'] = (pa.relative_pnl > 0).mean() if len(pa) else np.nan
    # 亏损集中度：最差 10% 行权事件贡献的总亏损占比
    if len(pa):
        losses = -pa.relative_pnl.clip(upper=0)
        k = max(1, int(np.ceil(len(pa) * 0.10)))
        r['loss_share_worst10pct'] = losses.nlargest(k).sum() / losses.sum() if losses.sum() > 0 else np.nan
    else:
        r['loss_share_worst10pct'] = np.nan
    T = df['T'].iloc[0]
    be = max(0.0, -r['rel_pnl_mean']) if not np.isnan(r['rel_pnl_mean']) else np.nan
    r['breakeven_per_period'] = be
    r['breakeven_monthly'] = be * 21.0 / T
    # 对照：到期被行权后立刻按到期收盘买回（不等回落）。持股数从 1 变成 K/close_exp，缺口在同一终点 E 计价：
    # rel_imm = (K/close_exp - 1) * close_E / S_t，样本与等回落版本相同（has_end）。
    r['rel_imm_mean'] = p.relative_pnl_immediate.mean() if len(p) else np.nan
    r['breakeven_monthly_immediate'] = max(0.0, -r['rel_imm_mean']) * 21.0 / T if len(p) else np.nan
    p_sub = p[(p.date >= '2018-01-01') & (p.date <= '2024-12-31')]
    r['breakeven_monthly_immediate_2018_2024'] = max(0.0, -p_sub.relative_pnl_immediate.mean()) * 21.0 / T if len(p_sub) else np.nan
    # 旧口径（到期日计价，(K-close_exp)/S_t，全部 has_exp 起点）仅留作对照
    imm_old = (-e.overshoot.fillna(0.0) * (1.0 + e.x))
    r['breakeven_monthly_immediate_expirypriced_old'] = max(0.0, -imm_old.mean()) * 21.0 / T if len(e) else np.nan
    # 现金按 4% 年化计息的敏感性
    cash_adj = (p.cash_days.fillna(0) / 252.0 * CASH_RATE * (1.0 + p.x)).where(p.assigned == 1, 0.0)
    m_adj = (p.relative_pnl + cash_adj).mean() if len(p) else np.nan
    r['breakeven_monthly_cash4pct'] = max(0.0, -m_adj) * 21.0 / T if len(p) else np.nan
    # 去掉 2025 以后起点 / 只看 2018-2022
    for tag, lo, hi in [('2018_2024', '2018-01-01', '2024-12-31'), ('2018_2022', '2018-01-01', '2022-12-31')]:
        q = p[(p.date >= lo) & (p.date <= hi)]
        r[f'n_pnl_{tag}'] = len(q)
        r[f'rel_pnl_mean_{tag}'] = q.relative_pnl.mean() if len(q) else np.nan
        r[f'breakeven_monthly_{tag}'] = max(0.0, -q.relative_pnl.mean()) * 21.0 / T if len(q) else np.nan
        qa = q[q.assigned == 1]
        r[f'P_re252_{tag}'] = qa.re252.mean() if len(qa) else np.nan
        qe = df[(df.has_exp) & (df.date >= lo) & (df.date <= hi)]
        r[f'P_assigned_{tag}'] = qe.assigned.mean() if len(qe) else np.nan
        r[f'bs_rv_premium_monthly_{tag}'] = qe.bs_rv_premium.mean() * 21.0 / T if len(qe) else np.nan
    pc = df[df.relative_pnl_censored.notna()]
    r['n_pnl_censored'] = len(pc)
    r['rel_pnl_mean_censored'] = pc.relative_pnl_censored.mean()
    bec = max(0.0, -r['rel_pnl_mean_censored']) if len(pc) else np.nan
    r['breakeven_monthly_censored'] = bec * 21.0 / T
    r['bs_rv_premium_mean'] = e.bs_rv_premium.mean()
    r['bs_rv_premium_monthly'] = r['bs_rv_premium_mean'] * 21.0 / T
    r['rv63_mean'] = e.rv63.mean()
    r['breakeven_over_bs_rv'] = (r['breakeven_monthly'] / r['bs_rv_premium_monthly']
                                 if r['bs_rv_premium_monthly'] and not np.isnan(be) else np.nan)
    r['first_start'] = df.date.min().date()
    r['last_pnl_start'] = p.date.max().date() if len(p) else None
    return pd.Series(r)


def summarize_nonoverlap(df):
    """每 T 个交易日取一个起点，T 个相位分别统计后取平均；同时给相位间离散度。"""
    T = df['T'].iloc[0]
    i0 = df.i.min()
    phase = (df.i - i0) % T
    keys = ['P_assigned', 'P_touched_close', 'P_touched_high', 'overshoot_mean', 'overshoot_median',
            'P_re63', 'P_re126', 'P_re252', 'rel_pnl_mean', 'rel_pnl_mean_if_assigned',
            'rel_pnl_mean_if_assigned_no_reentry', 'breakeven_per_period', 'breakeven_monthly',
            'breakeven_monthly_censored', 'bs_rv_premium_monthly', 'n_start', 'n_assigned', 'n_pnl', 'n_re252']
    rows = []
    for p in range(T):
        sub = df[phase == p]
        if len(sub) == 0:
            continue
        rows.append(summarize(sub)[keys])
    ph = pd.DataFrame(rows)
    res = ph.mean(numeric_only=True)
    # breakeven 在相位平均之后再截断于 0（避免逐相位截断的向上偏差）
    res['breakeven_per_period'] = max(0.0, -res['rel_pnl_mean']) if not np.isnan(res['rel_pnl_mean']) else np.nan
    res['breakeven_monthly'] = res['breakeven_per_period'] * 21.0 / T
    res.index = ['no_' + k for k in res.index]
    for k in ['P_assigned', 'P_re252', 'rel_pnl_mean', 'breakeven_monthly']:
        res['no_' + k + '_phase_std'] = ph[k].std()
        res['no_' + k + '_phase_min'] = ph[k].min()
        res['no_' + k + '_phase_max'] = ph[k].max()
    res['no_n_phases'] = len(ph)
    return res


def regime_of(d):
    for name, a, b in REGIMES:
        if pd.Timestamp(a) <= d <= pd.Timestamp(b):
            return name
    return None


def fmt_pct(v, nd=1):
    return '—' if v is None or (isinstance(v, float) and np.isnan(v)) else f'{v * 100:.{nd}f}%'


def fmt_num(v, nd=0):
    return '—' if v is None or (isinstance(v, float) and np.isnan(v)) else f'{v:.{nd}f}'


def main():
    frames = []
    for tk in TICKERS:
        d = run_ticker(tk)
        if len(d):
            frames.append(d)
            print(f'{tk}: {len(d)} rows, starts {d.date.min().date()} → {d.date.max().date()}')
    detail = pd.concat(frames, ignore_index=True)
    detail_out = detail.copy()
    for col in ['S', 'K', 'overshoot', 'reentry_px_ratio', 'relative_pnl', 'relative_pnl_censored',
                'relative_pnl_immediate', 'rv63', 'bs_rv_premium']:
        detail_out[col] = detail_out[col].round(6)
    detail_out['date'] = detail_out['date'].dt.strftime('%Y-%m-%d')
    detail_out.to_csv(OUT / 'B_breach_reentry_detail.csv', index=False)

    # ---------- 汇总（重叠 + 非重叠） ----------
    summ = []
    for (tk, x, T), g in detail.groupby(['ticker', 'x', 'T'], sort=False):
        s = summarize(g)
        s_no = summarize_nonoverlap(g)
        s = pd.concat([pd.Series({'ticker': tk, 'x': x, 'T': T}), s, s_no])
        summ.append(s)
    summ = pd.DataFrame(summ)
    summ['ticker'] = pd.Categorical(summ.ticker, TICKERS, ordered=True)
    summ = summ.sort_values(['ticker', 'T', 'x']).reset_index(drop=True)
    summ.to_csv(OUT / 'B_breach_reentry_summary.csv', index=False)

    # ---------- regime ----------
    detail['regime'] = detail.date.map(regime_of)
    reg = []
    for (tk, x, T, rg), g in detail.groupby(['ticker', 'x', 'T', 'regime'], sort=False):
        s = summarize(g)
        reg.append(pd.concat([pd.Series({'ticker': tk, 'x': x, 'T': T, 'regime': rg}),
                              s[['n_start', 'P_assigned', 'P_touched_close', 'n_assigned', 'P_re252', 'n_re252',
                                 'rel_pnl_mean', 'n_pnl', 'rel_pnl_mean_censored', 'n_pnl_censored',
                                 'breakeven_monthly', 'breakeven_monthly_censored', 'bs_rv_premium_monthly']]]))
    reg = pd.DataFrame(reg)
    reg['ticker'] = pd.Categorical(reg.ticker, TICKERS, ordered=True)
    reg['regime'] = pd.Categorical(reg.regime, [r[0] for r in REGIMES], ordered=True)
    reg = reg.sort_values(['ticker', 'T', 'x', 'regime']).reset_index(drop=True)
    reg.to_csv(OUT / 'B_breach_reentry_regime.csv', index=False)

    port = portfolio_drag(summ)
    write_report(detail, summ, reg, port)


def portfolio_drag(summ):
    """按 portfolio_weights.csv（去 HBM、去无 pnl 样本的名字，重新归一）计算组合层面的每期相对损失。"""
    w = pd.read_csv(DATA / 'portfolio_weights.csv').set_index('ticker')['weight']
    w = w.drop('HBM', errors='ignore')
    rows = []
    for T in TS:
        for x in XS:
            g = summ[(summ['T'] == T) & (summ.x == x) & (summ.ticker.isin(NAMES))].set_index('ticker')
            for tag, col_rel, col_bs in [('全样本', 'rel_pnl_mean', 'bs_rv_premium_monthly'),
                                         ('2018-2024', 'rel_pnl_mean_2018_2024', 'bs_rv_premium_monthly_2018_2024')]:
                ok = g.index[g[col_rel].notna()]
                ww = w.reindex(ok).dropna()
                ww = ww / ww.sum()
                drag = float((ww * g.loc[ww.index, col_rel]).sum())            # 每期，占被覆盖名义
                bs = float((ww * g.loc[ww.index, col_bs]).sum())                # 月化
                rows.append({'T': T, 'x': x, 'sample': tag, 'names': ','.join(ww.index),
                             'weight_covered': float(ww.sum()),
                             'rel_pnl_per_period_weighted': drag,
                             'breakeven_monthly_weighted': max(0.0, -drag) * 21.0 / T,
                             'bs_rv_monthly_weighted': bs,
                             'portfolio_drag_monthly_at_25pct_cover': 0.25 * drag * 21.0 / T})
    df = pd.DataFrame(rows)
    df.to_csv(OUT / 'B_breach_reentry_portfolio.csv', index=False)
    return df


def write_report(detail, summ, reg, port):
    L = []
    A = L.append

    def pick(tk, T, x, col):
        r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)]
        return r.iloc[0][col] if len(r) else np.nan

    A('# Phase A – 任务 B：被行权后"等回落到 K 买回"——历史完成率、代价、盈亏平衡权利金')
    A('')
    A(f'数据：yfinance 复权收盘/最高，2015-01-02 → {LAST_DATE.date()}；起点 2018-01-01 或上市后 60 个交易日。'
      f'脚本 `src/phaseA_B_breach_reentry.py`；输出 `research/phaseA/B_breach_reentry_detail.csv`（逐起点明细）、'
      f'`B_breach_reentry_summary.csv`（按 名字×x×T）、`B_breach_reentry_regime.csv`、`B_breach_reentry_portfolio.csv`。')
    A('')
    A('规则（可检验）：t 日卖 K=S_t(1+x) 的 call，T 个交易日到期；到期收盘 ≥K 记为被行权、按 K 卖出；之后首次收盘 ≤K 按该收盘买回；'
      '到 t+T+252 仍未回落则一直持现金（不计利息）。relative_pnl=(slice 终值 − 持有不动终值)/S_t，未被行权记 0；'
      'breakeven=使平均 relative_pnl 归零所需的每期权利金（占 S_t），月化 = ×21/T。'
      '主报告用非重叠版本（每 T 个交易日一个起点、T 个相位平均）；条件统计（overshoot、回落概率、行权事件内的 pnl）用全部行权事件。')
    A('')
    A('样本量：完整 252 日终点要求 t ≤ 最后交易日 − T − 252，relative_pnl 样本止于 2025-09 前后（每只 1922 个起点，T=21）；'
      'CRWV 43 个、NBIS 151 个、CBRS 0 个，短样本名字的结论仅为描述。"BS(RV63)" 是用 t 日前 63 日实现波动率、r=q=0 算的 BS 看涨价（占 S），'
      '**只是 Phase B 之前的量级参考，不是能收到的权利金**。')
    A('')

    # ---------------- 0 结论 ----------------
    A('## 0. 结论（数字全部来自下文表格；x=10%, T=21 为基准口径）')
    A('')
    big = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC', 'LITE']
    def row(tk, col, T=21, x=0.10, nd=1):
        return fmt_pct(pick(tk, T, x, col), nd)
    A('**1. 一年内能回到 K 的比例**（被行权事件中）：' +
      '；'.join(f"{tk} {row(tk, 'P_re252')}" for tk in big + ['SOXX', 'SMH']) +
      f"；NBIS {row('NBIS', 'P_re252')}（2025 年样本）。" +
      '只看 2018–2024：' + '；'.join(f"{tk} {row(tk, 'P_re252_2018_2024')}" for tk in big) + '。')
    A('')
    A('**2. 完不成时的代价**（一年后仍持现金，占 S_t）：' +
      '；'.join(f"{tk} {row(tk, 'rel_pnl_mean_if_assigned_no_reentry', nd=0)}" for tk in big + ['SOXX']) +
      '。完成时的收益只有 ' + '/'.join(f"{row(tk, 'rel_pnl_mean_if_assigned_reentered')}" for tk in ['NVDA', 'GOOGL', 'MU']) +
      '（NVDA/GOOGL/MU）。行权事件的中位 relative_pnl 为正（' +
      '/'.join(f"{row(tk, 'rel_pnl_median_if_assigned')}" for tk in ['NVDA', 'GOOGL', 'MU']) +
      '），但均值为 ' + '/'.join(f"{row(tk, 'rel_pnl_mean_if_assigned', nd=0)}" for tk in ['NVDA', 'GOOGL', 'MU']) +
      '：亏损集中在最差 10% 事件（占总亏损 ' + '/'.join(f"{row(tk, 'loss_share_worst10pct', nd=0)}" for tk in ['NVDA', 'GOOGL', 'MU']) + '）。')
    A('')
    A('**3. 每月要收多少权利金才打平**（全样本 / 2018–2024，占 S_t；括号 BS(RV63) 参考）：' +
      '；'.join(f"{tk} **{row(tk, 'no_breakeven_monthly', nd=1)}** / {row(tk, 'breakeven_monthly_2018_2024', nd=1)}（{row(tk, 'no_bs_rv_premium_monthly', nd=1)}）"
               for tk in big + ['SOXX', 'SMH']) + '。')
    A('')
    A('**4. 可达 / 不可达**：全样本下只有 INTC（T=42，BE/BS≈' + fmt_num(pick('INTC', 42, 0.10, 'breakeven_over_bs_rv'), 1) +
      '）和 GOOGL x=20%（' + fmt_num(pick('GOOGL', 21, 0.20, 'breakeven_over_bs_rv'), 1) + '）落在 IV≈RV 即可打平的范围；'
      'NVDA/TSM/MU/LITE/SOXX/SMH 需要 IV 是 RV 的 ' +
      '/'.join(fmt_num(pick(tk, 21, 0.10, 'breakeven_over_bs_rv'), 0) for tk in ['NVDA', 'TSM', 'MU', 'LITE', 'SOXX', 'SMH']) +
      ' 倍，明显不可达。剔除 2025–26 抛物线段（2018–2024）：MU/INTC/LITE 的 BE 降到 ' +
      '/'.join(row(tk, 'breakeven_monthly_2018_2024', nd=2) for tk in ['MU', 'INTC', 'LITE']) +
      '，低于 BS 参考 → 可达；NVDA/TSM/GOOGL/SOXX/SMH 仍是 BS 的 ' +
      '/'.join(fmt_num(pick(tk, 21, 0.10, 'breakeven_monthly_2018_2024') / pick(tk, 21, 0.10, 'bs_rv_premium_monthly_2018_2024'), 1)
               for tk in ['NVDA', 'TSM', 'GOOGL', 'SOXX', 'SMH']) + ' 倍。')
    A('')
    A('**5. 损失来源**：把"等回落到 K"改成"到期立即按市价买回"，BE 从 ' +
      '/'.join(row(tk, 'no_breakeven_monthly', nd=1) for tk in ['NVDA', 'MU', 'LITE', 'TSM']) + ' 降到 ' +
      '/'.join(row(tk, 'breakeven_monthly_immediate', nd=1) for tk in ['NVDA', 'MU', 'LITE', 'TSM']) +
      '（NVDA/MU/LITE/TSM）。即 ' +
      '/'.join(fmt_pct(1 - pick(tk, 21, 0.10, 'breakeven_monthly_immediate') / pick(tk, 21, 0.10, 'no_breakeven_monthly'), 0)
               for tk in ['NVDA', 'MU', 'LITE', 'TSM']) +
      ' 的代价来自等回落规则本身，其余来自 cap 本身。但立即买回版本的 BE 仍是 BS 参考的 ' +
      '/'.join(fmt_num(pick(tk, 21, 0.10, 'breakeven_monthly_immediate') / pick(tk, 21, 0.10, 'no_bs_rv_premium_monthly'), 1)
               for tk in ['NVDA', 'MU', 'LITE', 'TSM']) + ' 倍：即使不等回落、只承担 cap，趋势段的名字也收不到足够权利金。'
      '（两个版本都在 t+T+252 以现金计价；若改成在到期日计价，立即买回版 BE 只有 ' +
      '/'.join(row(tk, 'breakeven_monthly_immediate_expirypriced_old', nd=1) for tk in ['NVDA', 'MU', 'LITE', 'TSM']) +
      '，那是把"少持有的股数"按到期价而不是按一年后的价格算，与等回落版本不可比。）')
    A('')
    A('**6. regime 依赖**：同一名字的 BE 在 2018–19 / 2022 多数为 0（覆盖不吃亏），在 NVDA 2023–24 为 ' +
      fmt_pct(reg[(reg.ticker == 'NVDA') & (reg['T'] == 21) & (reg.x == 0.10) & (reg.regime == '2023-2024')].iloc[0].breakeven_monthly, 0) +
      '，MU/LITE 2025–今（censored）为 ' +
      '/'.join(fmt_pct(reg[(reg.ticker == tk) & (reg['T'] == 21) & (reg.x == 0.10) & (reg.regime == '2025-今')].iloc[0].breakeven_monthly_censored, 0)
               for tk in ['MU', 'LITE']) +
      '。全部亏损来自抛物线段——恰好是用户判断"AI 资本开支加速"时最可能出现的段。')
    A('')
    A('**7. 参数不是杠杆**：BE/BS 倍数在 x=8%→20% 之间基本不变（NVDA ' +
      '→'.join(fmt_num(pick('NVDA', 21, x, 'breakeven_over_bs_rv'), 1) for x in [0.08, 0.20]) +
      '，TSM ' + '→'.join(fmt_num(pick('TSM', 21, x, 'breakeven_over_bs_rv'), 1) for x in [0.08, 0.20]) +
      '，MU 2018–2024 ' + '→'.join(fmt_num(pick('MU', 21, x, 'breakeven_monthly_2018_2024') / pick('MU', 21, x, 'bs_rv_premium_monthly_2018_2024'), 1) for x in [0.08, 0.20]) +
      '），T=42 也不改变量级。这是漂移（drift）的性质，改行权价/期限救不了；只有条件触发（避开抛物线段）才可能。')
    A('')
    pr = port[(port['T'] == 21) & (port.x == 0.10)]
    pf, ps = pr[pr['sample'] == '全样本'].iloc[0], pr[pr['sample'] == '2018-2024'].iloc[0]
    A(f"**8. 组合层面**（portfolio_weights.csv，25% 覆盖，T=21，x=10%，无条件）：每月相对持有不动拖累 "
      f"{fmt_pct(pf.portfolio_drag_monthly_at_25pct_cover, 2)}（2018–2024：{fmt_pct(ps.portfolio_drag_monthly_at_25pct_cover, 2)}）；"
      f"被覆盖名义上需要 {fmt_pct(pf.breakeven_monthly_weighted, 1)}（{fmt_pct(ps.breakeven_monthly_weighted, 1)}）/月的权利金，"
      f"BS(RV63) 参考 {fmt_pct(pf.bs_rv_monthly_weighted, 2)}（{fmt_pct(ps.bs_rv_monthly_weighted, 2)}）。")
    A('')

    # ---------------- 1 ----------------
    A('## 1. 核心汇总（非重叠相位平均）')
    A('')
    A('列：P(行权)=到期收盘≥K；P(触及·收)/P(触及·高)=到期前任一日收盘/盘中≥K；ovs=行权时 到期收盘/K−1 均值/中位；'
      'P(63d)/P(252d)=行权后 63/252 个交易日内收盘≤K 的比例（分母=窗口完整的事件数 n）；'
      'rel|行权 中位=行权事件 relative_pnl 中位数；rel|未回落=一年内未回落、全程持现金事件的平均代价；'
      '**BE 月化**=盈亏平衡权利金（月化，占 S_t）；BE 18–24=只用 2018–2024 起点；BS=BS(RV63) 月化；倍=BE÷BS（全样本）。')
    A('')

    def core_table(T):
        A(f'### T = {T} 个交易日')
        A('')
        A('| 名字 | x | n | P(行权) | P(触及·收) | P(触及·高) | ovs 均/中 | P(63d) | P(252d) [n] | rel 均(每期) | rel\\|行权 中位 | rel\\|未回落 | **BE 月化** | BE 18–24 | BS | 倍 |')
        A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
        for tk in TICKERS:
            for x in XS:
                r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)]
                if not len(r):
                    continue
                r = r.iloc[0]
                be = fmt_pct(r.no_breakeven_monthly, 2) if not np.isnan(r.no_breakeven_monthly) else (
                    f'({fmt_pct(r.breakeven_monthly_censored, 2)} cens)' if not np.isnan(r.breakeven_monthly_censored) else '—')
                A(f"| {tk} | {x:.0%} | {int(r.n_start)} | {fmt_pct(r.no_P_assigned)} | {fmt_pct(r.no_P_touched_close)} | {fmt_pct(r.no_P_touched_high)} | "
                  f"{fmt_pct(r.overshoot_mean)}/{fmt_pct(r.overshoot_median)} | {fmt_pct(r.P_re63)} | {fmt_pct(r.P_re252)} [{int(r.n_re252)}] | "
                  f"{fmt_pct(r.no_rel_pnl_mean, 2)} | {fmt_pct(r.rel_pnl_median_if_assigned)} | {fmt_pct(r.rel_pnl_mean_if_assigned_no_reentry)} | "
                  f"**{be}** | {fmt_pct(r.breakeven_monthly_2018_2024, 2)} | {fmt_pct(r.no_bs_rv_premium_monthly, 2)} | {fmt_num(r.breakeven_over_bs_rv, 1)} |")
        A('')

    core_table(21)
    core_table(42)

    # ---------------- 2 ----------------
    A('## 2. 直接回答')
    A('')
    A('### 2.1 被行权后一年内回到 K 的比例（P(行权) → P(252d 回 K) [n]）')
    A('')
    A('| 名字 | T | x=10% | x=15% | x=20% | 2018–2024 子样本 x=10% |')
    A('|---|---|---|---|---|---|')
    for tk in TICKERS:
        for T in TS:
            cells = []
            for x in [0.10, 0.15, 0.20]:
                r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)]
                if not len(r):
                    cells.append('—'); continue
                r = r.iloc[0]
                cells.append(f"{fmt_pct(r.no_P_assigned)} → {fmt_pct(r.P_re252)} [{int(r.n_re252)}]")
            r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == 0.10)]
            sub = '—'
            if len(r):
                r = r.iloc[0]
                sub = f"{fmt_pct(r.P_assigned_2018_2024)} → {fmt_pct(r.P_re252_2018_2024)}"
            A(f'| {tk} | {T} | ' + ' | '.join(cells) + f' | {sub} |')
    A('')

    A('### 2.2 完不成时的代价，以及代价的集中度（x=10%, 15%）')
    A('')
    A('rel 均/中 = 行权事件的 relative_pnl 均值/中位数（占 S_t）；P(rel>0)=行权事件中 slice 跑赢持有的比例；'
      '最差10%占比 = 行权事件总亏损中来自最差 10% 事件的份额；买回/K = 成功回落时买回价相对 K。')
    A('')
    A('| 名字 | T | x | P(行权) | 未回落比例 | rel\\|未回落 | rel\\|回落成功 | rel\\|行权 均 / 中 | P(rel>0) | 最差10%占比 | ovs 中位 | 买回/K |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for tk in TICKERS:
        for T in TS:
            for x in [0.10, 0.15]:
                r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)]
                if not len(r) or r.iloc[0].n_re252 == 0 or np.isnan(r.iloc[0].rel_pnl_mean_if_assigned):
                    continue
                r = r.iloc[0]
                A(f"| {tk} | {T} | {x:.0%} | {fmt_pct(r.no_P_assigned)} | {fmt_pct(1 - r.P_re252)} | "
                  f"{fmt_pct(r.rel_pnl_mean_if_assigned_no_reentry)} | {fmt_pct(r.rel_pnl_mean_if_assigned_reentered)} | "
                  f"{fmt_pct(r.rel_pnl_mean_if_assigned)} / {fmt_pct(r.rel_pnl_median_if_assigned)} | {fmt_pct(r.P_rel_pnl_pos_if_assigned)} | "
                  f"{fmt_pct(r.loss_share_worst10pct)} | {fmt_pct(r.overshoot_median)} | {fmt_num(r.reentry_px_ratio_mean, 3)} |")
    A('')

    A('### 2.3 每月要收多少权利金才打平（占 S_t，非重叠均值）')
    A('')
    A('格子 = **全样本 BE 月化** / 2018–2024 BE / 2018–2022 BE ；括号 = BS(RV63) 月化参考（全样本）。')
    A('')
    A('| 名字 | ' + ' | '.join(f'T={T} x={x:.0%}' for T in TS for x in XS) + ' |')
    A('|---|' + '---|' * (len(TS) * len(XS)))
    for tk in TICKERS:
        cells = []
        for T in TS:
            for x in XS:
                r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)]
                if not len(r):
                    cells.append('—'); continue
                r = r.iloc[0]
                if np.isnan(r.no_breakeven_monthly):
                    cells.append(f"({fmt_pct(r.breakeven_monthly_censored, 2)} cens; BS {fmt_pct(r.no_bs_rv_premium_monthly, 2)})"
                                 if not np.isnan(r.breakeven_monthly_censored) else f"— (BS {fmt_pct(r.no_bs_rv_premium_monthly, 2)})")
                    continue
                cells.append(f"**{fmt_pct(r.no_breakeven_monthly, 2)}** / {fmt_pct(r.breakeven_monthly_2018_2024, 2)} / "
                             f"{fmt_pct(r.breakeven_monthly_2018_2022, 2)} ({fmt_pct(r.no_bs_rv_premium_monthly, 2)})")
        A(f'| {tk} | ' + ' | '.join(cells) + ' |')
    A('')

    A('### 2.4 可达 / 不可达（机械分类：BE ÷ BS(RV63)；Phase B 用真实 IV 覆核）')
    A('')
    A('判据：≤1.0 → IV≈RV 即打平，**可达**；1.0–1.5 → 需 IV 明显高于 RV（常见 IV−RV 溢价幅度），**待检验**；>1.5 → **基本不可达**。'
      '左列用全样本，右列用 2018–2024 起点（剔除 2025–26 抛物线段）。CBRS 无样本。')
    A('')
    A('| 名字 | T | 全样本：可达 | 待检验 | 不可达 | 2018–2024：可达 | 待检验 | 不可达 |')
    A('|---|---|---|---|---|---|---|---|')
    for tk in TICKERS:
        for T in TS:
            g = summ[(summ.ticker == tk) & (summ['T'] == T)]
            if not len(g) or g.breakeven_over_bs_rv.isna().all():
                A(f'| {tk} | {T} | 样本不足 | | | 样本不足 | | |')
                continue
            buckets = {'full': ([], [], []), 'sub': ([], [], [])}
            for _, r in g.iterrows():
                for key, be, bs in [('full', r.breakeven_monthly, r.bs_rv_premium_monthly),
                                    ('sub', r.breakeven_monthly_2018_2024, r.bs_rv_premium_monthly_2018_2024)]:
                    if np.isnan(be) or not bs:
                        continue
                    ratio = be / bs
                    s = f"{r.x:.0%}({ratio:.1f})"
                    (buckets[key][0] if ratio <= 1.0 else buckets[key][1] if ratio <= 1.5 else buckets[key][2]).append(s)
            f, sb = buckets['full'], buckets['sub']
            A(f"| {tk} | {T} | {' '.join(f[0]) or '—'} | {' '.join(f[1]) or '—'} | {' '.join(f[2]) or '—'} | "
              f"{' '.join(sb[0]) or '—'} | {' '.join(sb[1]) or '—'} | {' '.join(sb[2]) or '—'} |")
    A('')

    A('### 2.5 组合层面（按 data/portfolio_weights.csv，去 HBM 与无样本名字后归一）')
    A('')
    A('对每只持仓 25% 股数卖 call、无条件每期执行，组合相对持有不动的每月拖累（不含权利金）：')
    A('')
    A('| T | x | 样本 | 覆盖名字 | 加权 rel_pnl/期（占被覆盖名义） | 加权 BE 月化 | 加权 BS(RV63) 月化 | 组合月拖累@25%覆盖 |')
    A('|---|---|---|---|---|---|---|---|')
    for _, r in port.iterrows():
        if r.x not in (0.10, 0.15):
            continue
        A(f"| {int(r['T'])} | {r.x:.0%} | {r['sample']} | {r.names} | {fmt_pct(r.rel_pnl_per_period_weighted, 2)} | "
          f"**{fmt_pct(r.breakeven_monthly_weighted, 2)}** | {fmt_pct(r.bs_rv_monthly_weighted, 2)} | {fmt_pct(r.portfolio_drag_monthly_at_25pct_cover, 2)} |")
    A('')

    A('### 2.6 损失来自 cap 本身还是来自"等回落到 K"规则？（月化 BE，占 S_t）')
    A('')
    A('"立即买回"=到期被行权后按到期收盘立刻买回（只损失被 cap 掉的 overshoot，不等回落），持股数变为 K/close_exp，'
      '缺口按同一终点 t+T+252 的价格计价、样本与等回落版本相同。两者之差 = 等回落规则的额外代价。'
      '（csv 中 `breakeven_monthly_immediate_expirypriced_old` 为到期日计价的旧口径，仅作对照。）')
    A('')
    A('| 名字 | T | x | BE 等回落（全样本） | BE 立即买回（全样本） | 差 | BE 等回落（18–24） | BE 立即买回（18–24） | BS(RV63) |')
    A('|---|---|---|---|---|---|---|---|---|')
    for tk in TICKERS:
        for T in TS:
            for x in [0.10, 0.15]:
                r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)]
                if not len(r) or np.isnan(r.iloc[0].no_breakeven_monthly):
                    continue
                r = r.iloc[0]
                A(f"| {tk} | {T} | {x:.0%} | {fmt_pct(r.no_breakeven_monthly, 2)} | {fmt_pct(r.breakeven_monthly_immediate, 2)} | "
                  f"{fmt_pct(r.no_breakeven_monthly - r.breakeven_monthly_immediate, 2)} | {fmt_pct(r.breakeven_monthly_2018_2024, 2)} | "
                  f"{fmt_pct(r.breakeven_monthly_immediate_2018_2024, 2)} | {fmt_pct(r.no_bs_rv_premium_monthly, 2)} |")
    A('')

    # ---------------- 3 ----------------
    A('## 3. 分 regime（重叠窗口）')
    A('')
    A('格子 = P(行权) / P(252d 回 K) [n] / BE 月化。regime 按**卖出日 t** 划分，事件的结果（到期、回落、终点 t+T+252）可以延伸到下一段：'
      '"2023-2024" 的终点最晚落在 2026-02。2025–今 的 252 日窗口大多未走完：P(252d) 只含窗口完整事件，'
      'BE 用 censored 终点（截到最后交易日，标 cens），表示"到目前为止"的代价。')
    A('')
    for T in TS:
        for x in [0.10, 0.15]:
            A(f'### T={T}, x={x:.0%}')
            A('')
            A('| 名字 | ' + ' | '.join(r[0] for r in REGIMES) + ' |')
            A('|---|' + '---|' * len(REGIMES))
            for tk in TICKERS:
                cells = []
                for rg, _, _ in REGIMES:
                    r = reg[(reg.ticker == tk) & (reg['T'] == T) & (reg.x == x) & (reg.regime == rg)]
                    if not len(r) or r.iloc[0].n_start == 0:
                        cells.append('—'); continue
                    r = r.iloc[0]
                    if r.n_pnl > 0 and r.n_pnl >= 0.5 * r.n_start:
                        be_s = fmt_pct(r.breakeven_monthly, 2)
                    else:
                        be_s = f'{fmt_pct(r.breakeven_monthly_censored, 2)} cens'
                    cells.append(f"{fmt_pct(r.P_assigned)} / {fmt_pct(r.P_re252)} [{int(r.n_re252)}] / {be_s}")
                A(f'| {tk} | ' + ' | '.join(cells) + ' |')
            A('')

    # ---------------- 4 ----------------
    A('## 4. 非重叠相位离散度（x=10%, 15%）')
    A('')
    A('同一 (名字,x,T) 的 T 个相位各算一遍，给 min–max。相邻相位高度相关，这个范围**低估**真实不确定性。')
    A('')
    A('| 名字 | T | x | 每相位起点数 | P(行权) 重叠 / 非重叠均 | 相位 min–max | BE 月化 重叠 / 非重叠均 | 相位 min–max |')
    A('|---|---|---|---|---|---|---|---|')
    for tk in TICKERS:
        for T in TS:
            for x in [0.10, 0.15]:
                r = summ[(summ.ticker == tk) & (summ['T'] == T) & (summ.x == x)]
                if not len(r):
                    continue
                r = r.iloc[0]
                A(f"| {tk} | {T} | {x:.0%} | {fmt_num(r.no_n_start)} | {fmt_pct(r.P_assigned)} / {fmt_pct(r.no_P_assigned)} | "
                  f"{fmt_pct(r.no_P_assigned_phase_min)}–{fmt_pct(r.no_P_assigned_phase_max)} | "
                  f"{fmt_pct(r.breakeven_monthly, 2)} / {fmt_pct(r.no_breakeven_monthly, 2)} | "
                  f"{fmt_pct(r.no_breakeven_monthly_phase_min, 2)}–{fmt_pct(r.no_breakeven_monthly_phase_max, 2)} |")
    A('')

    # ---------------- 5 ----------------
    A('## 5. 现金计息敏感性（T=21, x=10%；现金按 4% 年化）')
    A('')
    A('| 名字 | 行权后平均持现金天数 | BE 月化（不计息） | BE 月化（4% 计息） |')
    A('|---|---|---|---|')
    for tk in TICKERS:
        r = summ[(summ.ticker == tk) & (summ['T'] == 21) & (summ.x == 0.10)]
        if not len(r) or np.isnan(r.iloc[0].breakeven_monthly):
            continue
        r = r.iloc[0]
        A(f"| {tk} | {fmt_num(r.cash_days_mean_if_assigned)} | {fmt_pct(r.breakeven_monthly, 2)} | {fmt_pct(r.breakeven_monthly_cash4pct, 2)} |")
    A('')

    # ---------------- 附 ----------------
    A('## 附：样本范围与口径')
    A('')
    A('| 名字 | 首个起点 | 完整 252 日 pnl 的最后起点 | 起点数 (T=21) | 完整 pnl 样本 (T=21) | 2018–2024 pnl 样本 |')
    A('|---|---|---|---|---|---|')
    for tk in TICKERS:
        r = summ[(summ.ticker == tk) & (summ['T'] == 21) & (summ.x == 0.10)]
        if not len(r):
            continue
        r = r.iloc[0]
        A(f'| {tk} | {r.first_start} | {r.last_pnl_start} | {int(r.n_start)} | {int(r.n_pnl)} | {int(r.n_pnl_2018_2024)} |')
    A('')
    A('- 复权价含分红再投资，"收盘≤K" 用复权价判断等价于总回报口径；TSM/INTC 这类有分红的名字按未复权价触发会略容易一点（差异 ≤ 年股息率）。')
    A('- 终点固定在 t+T+252：用户规则没有时间上限，未回落事件在一年后仍继续持现金，真实代价 ≥ 此处数字。')
    A('- 这是**无条件**统计（每个交易日都卖）。用户策略是条件触发（估值贵 ∧ 期权贵），Phase B 必须在触发子集上重算同一组数字，而不是直接用这里的 BE。')
    A('- BE 假设每个起点都有一整股可以覆盖、都能收到权利金。实际上被行权后等回落期间该 slice 是现金、不能再卖 covered call（用户不卖 put），'
      '收权利金的期数少于起点数，真实 BE ≥ 此处数字；重叠起点也使 n_assigned 不是独立事件数（有效样本约 n/T）。')
    (OUT / 'B_breach_reentry.md').write_text('\n'.join(L), encoding='utf-8')
    print('report written')


if __name__ == '__main__':
    main()
