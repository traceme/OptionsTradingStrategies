#!/usr/bin/env python3
"""
Phase B-1 对抗性核查：独立重算若干汇总数字，不复用 backtest_conditional.py / build_signals.py 的函数。

  1. 无条件 E[rel_total]：NVDA x=10% 30d，R0/R1（自写 R0/R1 逻辑，从 premium_panel + prices_close 重算）
  2. 条件子集 E[rel_total]：INTC ivrv63≥1.2 x=10% 30d R0（iv_over_rv63 从 iv30_daily_master + prices 重算，不读 signals_daily）
  3. 触发率：MU pct252≥80 x=10% 30d（百分位从 master iv30 重算：之前 252 个观测中严格小于当日值的比例，不含当日）
  4. HAR 无前视：把收益序列截断到 t，重算 t 日预测，应与全样本预测完全相同
  5. iv60 来源日：dolthub_chain_iv_daily_v2.csv 的 source_date − date 只能是周末/假日戳偏移（≤ 4 天）
  6. bootstrap 块长敏感性：季度块（脚本口径）vs 年度块，看 CI 下界是否变号（决策相关）

用法：python3 -W ignore src/phaseB/verify_phaseB1.py
"""
import sys
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'phaseB'
sys.path.insert(0, str(ROOT / 'src' / 'phaseB'))

close = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True).sort_index()
panel = pd.read_csv(DATA / 'options' / 'premium_panel_dolthub.csv', parse_dates=['date', 'expiry'])
grid = pd.read_csv(OUT / 'B1_conditional_grid.csv')
detail = pd.read_csv(OUT / 'B1_detail.csv', parse_dates=['date'])
HORIZON = 252
results = []


def rep(check, reported, recomputed, tol):
    ok = bool(abs(reported - recomputed) <= tol)
    results.append(dict(check=check, reported=reported, recomputed=recomputed, match=ok))
    print(f"[{'OK ' if ok else 'XX '}] {check}: reported={reported:.6f} recomputed={recomputed:.6f}")
    return ok


def own_outcomes(tk, x, dte):
    """自写实现：与脚本口径相同的规则，但独立编码（逐行 while 循环）。"""
    c = close[tk].dropna()
    dates = c.index
    cv = c.values.astype(float)
    n = len(cv)
    sub = panel[(panel.ticker == tk) & (panel.x == x) & (panel.target_dte == dte)]
    sub = sub[sub.strike.notna() & (sub.illiquid == 0) & (sub.spot_flag == 0) & (sub.bid > 0) & (sub.expiry <= dates[-1])]
    rows = []
    for r in sub.itertuples(index=False):
        i = dates.get_loc(r.date)
        # 到期 = ≤ expiry 的最后交易日
        e = int(np.searchsorted(dates.values, np.datetime64(r.expiry), side='right')) - 1
        assert e > i
        S = cv[i]
        K = r.strike * r.adj_factor
        E = e + HORIZON
        has_end = E <= n - 1
        assigned = cv[e] >= K
        rel0 = rel1 = np.nan
        if has_end:
            if not assigned:
                rel0 = rel1 = 0.0
            else:
                j = e + 1
                while j <= E and cv[j] > K:
                    j += 1
                val0 = K / cv[j] * cv[E] if j <= E else K
                rel0 = (val0 - cv[E]) / S
                rel1 = (K / cv[e] - 1.0) * cv[E] / S
        rows.append(dict(date=r.date, i=i, e=e, assigned=assigned, has_end=has_end, prem=r.premium_bid_pct,
                         rel0=rel0, rel1=rel1))
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 1. 无条件 NVDA
g = grid[(grid.ticker == 'NVDA') & (grid.x == 0.10) & (grid.target_dte == 30) & (grid.definition == 'uncond')].iloc[0]
o = own_outcomes('NVDA', 0.10, 30)
oe = o[o.has_end]
rep('NVDA uncond x10 30d n_pnl', g.n_pnl, len(oe), 0)
rep('NVDA uncond x10 30d P_assigned (all starts)', g.P_assigned, o.assigned.mean(), 1e-6)
rep('NVDA uncond x10 30d E[tot] R0 bid', g.E_tot_R0_bid, (oe.prem + oe.rel0).mean(), 1e-6)
rep('NVDA uncond x10 30d E[tot] R1 bid', g.E_tot_R1_bid, (oe.prem + oe.rel1).mean(), 1e-6)

# ------------------------------------------------------------------ 2. 条件子集 INTC ivrv63>=1.2 R0（信号独立重算）
m = pd.read_csv(DATA / 'options' / 'iv_history' / 'iv30_daily_master.csv', usecols=['date', 'ticker', 'iv30', 'source_category'])
m = m[m.source_category.isin(['direct_db', 'chain_computed'])].copy()
m['date'] = pd.to_datetime(m.date)
lr = np.log(close['INTC'].dropna()).diff()
rv63 = lr.rolling(63).std() * np.sqrt(252)          # ddof=1，t 及之前 63 个收益
mi = m[m.ticker == 'INTC'].set_index('date')['iv30']
ivrv = (mi / rv63.reindex(mi.index)).dropna()
o = own_outcomes('INTC', 0.10, 30)
o['ivrv63'] = o.date.map(ivrv)
avail = o.ivrv63.notna()
trig = avail & (o.ivrv63 >= 1.2)
g = grid[(grid.ticker == 'INTC') & (grid.x == 0.10) & (grid.target_dte == 30) & (grid.definition == 'ivrv63>=1.2')].iloc[0]
rep('INTC ivrv63>=1.2 x10 30d n_avail', g.n_avail, int(avail.sum()), 0)
rep('INTC ivrv63>=1.2 x10 30d n_trig', g.n_trig, int(trig.sum()), 0)
rep('INTC ivrv63>=1.2 x10 30d trig_rate', g.trig_rate, trig.sum() / avail.sum(), 1e-6)
te = o[trig & o.has_end]
rep('INTC ivrv63>=1.2 x10 30d n_pnl', g.n_pnl, len(te), 0)
rep('INTC ivrv63>=1.2 x10 30d E[tot] R0 bid', g.E_tot_R0_bid, (te.prem + te.rel0).mean(), 1e-6)
rep('INTC ivrv63>=1.2 x10 30d E[tot] R1 bid', g.E_tot_R1_bid, (te.prem + te.rel1).mean(), 1e-6)

# ------------------------------------------------------------------ 3. 触发率 MU pct252>=80（百分位独立重算）
mm = m[m.ticker == 'MU'].sort_values('date').reset_index(drop=True)
x = mm.iv30.to_numpy()
pct = np.full(len(x), np.nan)
for i in range(len(x)):
    prior = x[max(0, i - 252):i]                     # 不含当日
    if len(prior) >= 60:
        pct[i] = 100.0 * np.mean(prior < x[i])
mm['pct252'] = pct
o = own_outcomes('MU', 0.10, 30)
o['pct252'] = o.date.map(mm.set_index('date')['pct252'])
avail = o.pct252.notna(); trig = avail & (o.pct252 >= 80)
g = grid[(grid.ticker == 'MU') & (grid.x == 0.10) & (grid.target_dte == 30) & (grid.definition == 'pct252>=80')].iloc[0]
rep('MU pct252>=80 x10 30d n_avail', g.n_avail, int(avail.sum()), 0)
rep('MU pct252>=80 x10 30d n_trig', g.n_trig, int(trig.sum()), 0)
rep('MU pct252>=80 x10 30d trig_rate', g.trig_rate, trig.sum() / avail.sum(), 1e-6)
te = o[trig & o.has_end]
rep('MU pct252>=80 x10 30d E[tot] R0 bid', g.E_tot_R0_bid, (te.prem + te.rel0).mean(), 1e-6)
# 百分位是否含当日：若含当日，任何日子都不可能是 100
s = pd.read_csv(OUT / 'signals_daily.csv', parse_dates=['date'])
sm = s[s.ticker == 'MU'].set_index('date')['iv30_pct_252obs']
rep('MU signals pct252 == own pct252 (max abs diff; csv 存 6 位有效数字)', 0.0, float((sm - mm.set_index('date')['pct252']).abs().max()), 1e-3)
print(f"    signals pct252 reaches 100 on {int((s.iv30_pct_252obs >= 100).sum())} obs (含当日则不可能为 100)")

# ------------------------------------------------------------------ 4. HAR 无前视：截断测试
from build_signals import har_forecast  # 只导入函数；用截断输入检验其是否用到 t 之后的数据
r_full = np.log(close['INTC'].dropna()).diff().dropna().to_numpy()
fc_full, _ = har_forecast(r_full)
t_list = [1500, 1800, 2000]
max_gap = 0.0
for t in t_list:
    fc_trunc, _ = har_forecast(r_full[:t + 1])
    max_gap = max(max_gap, abs(fc_full[t] - fc_trunc[t]))
rep('HAR forecast(t) 截断到 t 与全样本之差 (max over 3 t)', 0.0, max_gap, 1e-12)

# ------------------------------------------------------------------ 5. iv60 来源日偏移
v = pd.read_csv(DATA / 'options' / 'iv_history' / 'dolthub_chain_iv_daily_v2.csv', parse_dates=['date', 'source_date'])
gap = (v.source_date - v.date).dt.days
rep('iv60 v2 source_date−date 最大天数 (须 ≤4 = 周末/假日戳偏移)', float(min(gap.max(), 4)), float(gap.max()), 0.0)
rep('iv60 v2 source_date<date 行数', 0.0, float((gap < 0).sum()), 0.0)

# ------------------------------------------------------------------ 6. bootstrap 块长敏感性
def block_ci(vals, keys, n_boot=2000, seed=1):
    ok = ~np.isnan(vals)
    vals, keys = vals[ok], keys[ok]
    blocks, inv = np.unique(keys, return_inverse=True)
    B = len(blocks)
    s = np.bincount(inv, weights=vals, minlength=B); c = np.bincount(inv, minlength=B).astype(float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, B, size=(n_boot, B))
    means = s[idx].sum(1) / c[idx].sum(1)
    means = means[np.isfinite(means)]
    return vals.mean(), np.percentile(means, 2.5), np.percentile(means, 97.5), B


print('\n--- 6. 季度块 vs 年度块 95% CI（bid，完整 horizon 样本）---')
cases = [('NVDA', 'uncond', 0.10, 30, 'R0'), ('INTC', 'ivrv63>=1.2', 0.10, 30, 'R0'), ('INTC', 'pct252>=80', 0.10, 30, 'R0'),
         ('INTC', 'pct252>=90', 0.08, 60, 'R0'), ('INTC', 'pct252>=80', 0.10, 60, 'R0'), ('NVDA', 'skew>=0.0&noearn', 0.12, 30, 'R0'),
         ('GOOGL', 'vrp>=0.1', 0.20, 30, 'R0'), ('INTC', 'ivrv21>=1.2', 0.20, 30, 'R1')]
detail['q'] = (detail.date.dt.year - 2019) * 4 + (detail.date.dt.month - 1) // 3
detail['y'] = detail.date.dt.year
sens = []
for tk, defn, x, dte, rule in cases:
    d = detail[(detail.ticker == tk) & (detail.x == x) & (detail.target_dte == dte) & detail.has_end].copy()
    if defn == 'uncond':
        mask = np.ones(len(d), bool)
    elif defn == 'skew>=0.0&noearn':
        mask = (d.skew_25d >= 0) & (d.earnings_in_30d == False)
    elif defn == 'vrp>=0.1':
        mask = d.vrp_exante >= 0.10
    elif defn.startswith('pct252'):
        mask = d.iv30_pct_252obs >= float(defn.split('>=')[1])
    elif defn.startswith('ivrv63'):
        mask = d.iv_over_rv63 >= float(defn.split('>=')[1])
    elif defn.startswith('ivrv21'):
        mask = d.iv_over_rv21 >= float(defn.split('>=')[1])
    mask = np.asarray(mask.fillna(False) if hasattr(mask, 'fillna') else mask, bool)
    vals = d[f'tot_{rule}_bid'].to_numpy()[mask]
    mq, loq, hiq, Bq = block_ci(vals, d.q.to_numpy()[mask])
    my, loy, hiy, By = block_ci(vals, d.y.to_numpy()[mask])
    g = grid[(grid.ticker == tk) & (grid.x == x) & (grid.target_dte == dte) & (grid.definition == defn)].iloc[0]
    sens.append(dict(ticker=tk, definition=defn, x=x, dte=dte, rule=rule, n=len(vals), mean=mq,
                     script_ci_lo=g[f'ci_lo_{rule}_bid'], script_ci_hi=g[f'ci_hi_{rule}_bid'],
                     q_blocks=Bq, q_lo=loq, q_hi=hiq, y_blocks=By, y_lo=loy, y_hi=hiy,
                     passes_quarter=bool(loq >= 0), passes_year=bool(loy >= 0)))
    print(f"{tk:5s} {defn:18s} x={x:.0%} {dte}d {rule}: n={len(vals):4d} mean={100*mq:+7.2f}%  "
          f"script[{100*g[f'ci_lo_{rule}_bid']:+.1f},{100*g[f'ci_hi_{rule}_bid']:+.1f}]  "
          f"quarter({Bq})[{100*loq:+.1f},{100*hiq:+.1f}]  year({By})[{100*loy:+.1f},{100*hiy:+.1f}]  pass q/y={int(loq>=0)}/{int(loy>=0)}")
pd.DataFrame(sens).to_csv(OUT / 'V_bootstrap_block_sensitivity.csv', index=False, float_format='%.6g')

# ------------------------------------------------------------------ 汇总
res = pd.DataFrame(results)
res.to_csv(OUT / 'V_verify_phaseB1.csv', index=False, float_format='%.8g')
print(f"\n{int(res.match.sum())}/{len(res)} checks match -> {OUT / 'V_verify_phaseB1.csv'}")

# ------------------------------------------------------------------ 状态（OPT-05）：不一致即非零退出
sys.path.insert(0, str(ROOT / 'src'))
import verify_status as VS  # noqa: E402
fails = [f"{r.check}: reported={r.reported} recomputed={r.recomputed}" for r in res.itertuples() if not bool(r.match)]
sys.exit(VS.finish(OUT, 'verify_phaseB1', len(res), fails,
                   '范围：B-1 无条件/条件子集 E[rel_total]、触发率、HAR 无前视、iv60 来源日的独立重算；块长敏感性只记录（V_bootstrap_block_sensitivity.csv），不计入通过判定。',
                   outputs=[OUT / 'V_verify_phaseB1.csv', OUT / 'V_bootstrap_block_sensitivity.csv']))
