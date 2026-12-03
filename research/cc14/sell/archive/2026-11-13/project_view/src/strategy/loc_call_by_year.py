"""OPT-09(b)：STRATEGY §6.3 有条件减仓表（LOC − call）的按年等权稳健性（只读 T_trim_detail.csv）

筛选与 §6.3 完全相同
  research/strategy/T_trim_detail.csv：ticker ∈ {NVDA, MU, GOOGL}，target_dte = 60，x ∈ {0.08, 0.10}，ein = False
  （ein = 面板 earnings_in_window 或 t 日盘后财报，见 trim_execution.py L215–221；R3 汇总时用 earnings_in_window = False，
   n 为 700/732/733，§6.3 定稿用 ein = False，n 为 656/694/721。）
  LOC − call（到期时点）= −D_CC-HOLD_e（LOC 在指定日的价值恒等于持有）。

口径
  * 全样本：所有起点等权（= §6.3 表的均值、中位、call 胜出比例；本脚本先复现这三项再往下算）。
  * 按年等权（主口径）：按起点日期的日历年分组，先取年内均值，再对各年简单平均。
  * 按年、交易日加权（敏感性，handbook 读者的口径）：年内均值按该年交易日数加权；首尾两年只计样本起止日之间的交易日。
  * call 胜出 = LOC − call < 0（即 D_CC-HOLD_e > 1e-12，与 trim_execution.desc 的 EPS 相同）。

输出
  research/strategy/T_trim_loc_call_by_year.csv          名字 × 年：n、均值、中位、call 胜出比例
  research/strategy/T_trim_loc_call_year_ew_summary.csv  名字级：全样本 vs 按年等权 vs 交易日加权
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'research' / 'strategy' / 'T_trim_detail.csv'
OUT_Y = ROOT / 'research' / 'strategy' / 'T_trim_loc_call_by_year.csv'
OUT_S = ROOT / 'research' / 'strategy' / 'T_trim_loc_call_year_ew_summary.csv'
NAMES = ['NVDA', 'MU', 'GOOGL']
EPS = 1e-12
# STRATEGY §6.3 有条件减仓表（复现校验）
S63 = dict(NVDA=(656, 0.0326, -0.0127, 0.53), MU=(694, 0.1192, -0.0173, 0.59), GOOGL=(721, 0.0069, -0.0084, 0.74))


def main():
    d = pd.read_csv(SRC, usecols=['ticker', 'date', 'x', 'target_dte', 'ein', 'earnings_in_window', 'D_CC-HOLD_e'],
                    parse_dates=['date'])
    q = d[d.ticker.isin(NAMES) & (d.target_dte == 60) & d.x.round(2).isin([0.08, 0.10]) & (~d.ein.astype(bool))].copy()
    q['loc_minus_call'] = -q['D_CC-HOLD_e']
    q = q[q.loc_minus_call.notna()]
    q['year'] = q.date.dt.year
    cal = pd.DatetimeIndex(pd.read_csv(ROOT / 'data' / 'prices_close.csv', usecols=['date', 'SPY'], parse_dates=['date'])
                           .dropna().date)
    yrows, srows, fails = [], [], []
    for t in NAMES:
        g = q[q.ticker == t]
        v = g.loc_minus_call.values
        full = dict(n=len(v), mean=float(v.mean()), median=float(np.median(v)), call_win=float((v < -EPS).mean()))
        n0, m0, med0, w0 = S63[t]
        if not (full['n'] == n0 and round(full['mean'], 4) == m0 and round(full['median'], 4) == med0
                and round(full['call_win'], 2) == w0):
            fails.append((t, full))
        lo, hi = g.date.min(), g.date.max()
        ys = []
        for y, gy in g.groupby('year'):
            vy = gy.loc_minus_call.values
            td = int(((cal.year == y) & (cal >= lo) & (cal <= hi)).sum())
            r = dict(ticker=t, year=int(y), n=len(vy), n_x08=int((gy.x.round(2) == 0.08).sum()),
                     n_x10=int((gy.x.round(2) == 0.10).sum()), trading_days_in_span=td,
                     mean=float(vy.mean()), median=float(np.median(vy)), call_win=float((vy < -EPS).mean()))
            yrows.append(r)
            ys.append(r)
        Y = pd.DataFrame(ys)
        ew = float(Y['mean'].mean())
        tdw = float((Y['mean'] * Y.trading_days_in_span).sum() / Y.trading_days_in_span.sum())
        # 剔除单一年份后的按年等权（留一年），看是否有某一年单独决定符号
        loo = [float(Y[Y.year != y]['mean'].mean()) for y in Y.year]
        srows.append(dict(ticker=t, n=full['n'], full_sample_mean=full['mean'], full_sample_median=full['median'],
                          full_sample_call_win=full['call_win'],
                          year_ew_mean=ew, year_tdays_weighted_mean=tdw,
                          n_years=len(Y), n_years_positive=int((Y['mean'] > 0).sum()),
                          worst_year=int(Y.loc[Y['mean'].idxmin(), 'year']), worst_year_mean=float(Y['mean'].min()),
                          best_year=int(Y.loc[Y['mean'].idxmax(), 'year']), best_year_mean=float(Y['mean'].max()),
                          leave_one_year_out_min=min(loo), leave_one_year_out_max=max(loo),
                          sign_unchanged=bool(np.sign(ew) == np.sign(full['mean'])),
                          filter='target_dte=60; x in {0.08,0.10}; ein=False; LOC-call=-D_CC-HOLD_e'))
    YY = pd.DataFrame(yrows)
    SS = pd.DataFrame(srows)
    YY.to_csv(OUT_Y, index=False)
    SS.to_csv(OUT_S, index=False)
    pd.set_option('display.width', 250)
    print(YY.assign(mean=lambda z: (z['mean'] * 100).round(2), median=lambda z: (z['median'] * 100).round(2),
                    call_win=lambda z: (z.call_win * 100).round(1)).to_string(index=False))
    show = SS.drop(columns=['filter']).copy()
    for c in ['full_sample_mean', 'full_sample_median', 'year_ew_mean', 'year_tdays_weighted_mean', 'worst_year_mean',
              'best_year_mean', 'leave_one_year_out_min', 'leave_one_year_out_max']:
        show[c] = (show[c] * 100).round(2)
    show['full_sample_call_win'] = (show.full_sample_call_win * 100).round(1)
    print(show.to_string(index=False))
    # 另报 R3 口径（earnings_in_window = False）作对照，说明 n 差异来源
    r3 = d[d.ticker.isin(NAMES) & (d.target_dte == 60) & d.x.round(2).isin([0.08, 0.10]) & (~d.earnings_in_window.astype(bool))]
    r3 = r3.assign(v=-r3['D_CC-HOLD_e'], year=r3.date.dt.year).dropna(subset=['v'])
    print('R3 口径（earnings_in_window=False）对照：',
          {t: (len(g), round(g.v.mean() * 100, 2), round(g.groupby('year').v.mean().mean() * 100, 2)) for t, g in r3.groupby('ticker')})
    if fails:
        print('FAIL: §6.3 复现不一致', fails)
        sys.exit(1)
    print('§6.3 全样本复现：n、均值、中位、call 胜出比例全部一致')
    print(f'wrote {OUT_Y}\nwrote {OUT_S}')


if __name__ == '__main__':
    main()
