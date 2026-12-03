"""OPT-09(a)：DoltHub 期权链逐年覆盖率（只读目录列表与文件 mtime，不读写任何数据文件内容）

输入（只读）
  data/options/iv_history/raw/dolthub/option_chain/<T>/<YYYY-MM-DD>.csv      我们的完整链（每个文件 = 一个快照日）
  data/prices_close.csv                                                      交易日历（SPY 非空的日期，至 2026-09-25）
  ../OptionsTradingStrategies-codex/work/raw/2026-09-27-strategy/external-data/options/iv_history/raw/dolthub/option_chain/<T>/
                                                                             Codex 冻结的截断副本（只读，只列文件名）

口径
  * 覆盖区间 span：[该标的首个快照日, 末个快照日] 与交易日历的交集（周末 / 假日戳先映射到前一交易日再定区间端点）；
    五只主名（INTC、NVDA、GOOGL、MU、LITE）都是 2019-02 或 2019-05 起、2026-09-25 止。
  * coverage_raw = 文件日期恰为交易日的个数 ÷ span 内交易日数。这是 PLAN OPT-09 的主口径"有链文件的交易日 ÷ 交易日"。
  * coverage_mapped（敏感性）= 把周末 / 假日戳的文件映射到前一交易日后，被覆盖的交易日数 ÷ span 内交易日数。
    DoltHub 2019 年是周六快照（对应周五收盘），2020–23 年多为周一 / 三 / 五。
  * Codex 副本列同口径，分母用我们的 span（同一标的、同一日历），以便直接对比。
  * 快照时刻 = 该标的目录下文件的最大 mtime（本地时间）。

输出
  research/strategy/dolthub_chain_coverage_by_year.csv   标的 × 年
  research/strategy/dolthub_chain_filecount_compare.csv  标的级：文件总数、2025-04-12 起文件数、只在一边的文件数（我们 vs Codex）
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CHAIN = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub' / 'option_chain'
CODEX = ROOT.parent / 'OptionsTradingStrategies-codex' / 'work' / 'raw' / '2026-09-27-strategy' / 'external-data' / \
    'options' / 'iv_history' / 'raw' / 'dolthub' / 'option_chain'
OUT_Y = ROOT / 'research' / 'strategy' / 'dolthub_chain_coverage_by_year.csv'
OUT_C = ROOT / 'research' / 'strategy' / 'dolthub_chain_filecount_compare.csv'
MAIN5 = ['INTC', 'NVDA', 'GOOGL', 'MU', 'LITE']
CUT = pd.Timestamp('2025-04-12')


def list_dates(d: Path) -> pd.DatetimeIndex:
    if not d.exists():
        return pd.DatetimeIndex([])
    return pd.DatetimeIndex(sorted(pd.Timestamp(f[:-4]) for f in os.listdir(d) if f.endswith('.csv')))


def map_prev(dates: pd.DatetimeIndex, cal: pd.DatetimeIndex) -> pd.DatetimeIndex:
    pos = cal.searchsorted(dates, side='right') - 1
    pos = pos[pos >= 0]
    return pd.DatetimeIndex(cal[pos]).unique()


def main():
    px = pd.read_csv(ROOT / 'data' / 'prices_close.csv', usecols=['date', 'SPY'], parse_dates=['date'])
    cal = pd.DatetimeIndex(px.dropna().date)
    tickers = sorted(p.name for p in CHAIN.iterdir() if p.is_dir())
    yrows, crows = [], []
    for t in tickers:
        ours = list_dates(CHAIN / t)
        cdx = list_dates(CODEX / t)
        mt = max(os.path.getmtime(CHAIN / t / f) for f in os.listdir(CHAIN / t) if f.endswith('.csv'))
        ours_m = map_prev(ours, cal)
        lo, hi = ours_m.min(), ours_m.max()
        span = cal[(cal >= lo) & (cal <= hi)]
        on_td = ours[ours.isin(cal)]
        cdx_td = cdx[cdx.isin(cal)]
        cdx_m = map_prev(cdx, cal)
        for y in sorted(set(span.year)):
            sp = span[span.year == y]
            n_td = len(sp)
            r = dict(ticker=t, main5=t in MAIN5, year=y, span_start=str(sp.min().date()), span_end=str(sp.max().date()),
                     trading_days=n_td,
                     n_files=int((ours.year == y).sum()),
                     n_files_on_trading_days=int((on_td.year == y).sum()),
                     n_files_non_trading_stamp=int(((ours.year == y) & ~ours.isin(cal)).sum()),
                     coverage_raw=float((on_td.year == y).sum() / n_td),
                     n_trading_days_covered_mapped=int(ours_m.isin(sp).sum()),
                     coverage_mapped=float(ours_m.isin(sp).sum() / n_td))
            if len(cdx):
                r.update(codex_n_files=int((cdx.year == y).sum()),
                         codex_n_files_on_trading_days=int((cdx_td.year == y).sum()),
                         codex_coverage_raw=float((cdx_td.year == y).sum() / n_td),
                         codex_coverage_mapped=float(cdx_m.isin(sp).sum() / n_td))
            else:
                r.update(codex_n_files=np.nan, codex_n_files_on_trading_days=np.nan,
                         codex_coverage_raw=np.nan, codex_coverage_mapped=np.nan)
            r['snapshot_last_write'] = datetime.fromtimestamp(mt).strftime('%Y-%m-%d %H:%M:%S')
            yrows.append(r)
        so, sc = set(ours), set(cdx)
        crows.append(dict(ticker=t, main5=t in MAIN5, ours_files=len(ours), codex_files=len(cdx) if CODEX.joinpath(t).exists() else np.nan,
                          ours_files_from_2025_04_12=int((ours >= CUT).sum()),
                          codex_files_from_2025_04_12=int((cdx >= CUT).sum()) if len(cdx) else np.nan,
                          only_ours=len(so - sc) if len(cdx) else np.nan, only_codex=len(sc - so) if len(cdx) else np.nan,
                          ours_first=str(ours.min().date()), ours_last=str(ours.max().date()),
                          codex_last=str(cdx.max().date()) if len(cdx) else '',
                          ours_last_write=datetime.fromtimestamp(mt).strftime('%Y-%m-%d %H:%M:%S')))
    Y = pd.DataFrame(yrows)
    C = pd.DataFrame(crows)
    Y.to_csv(OUT_Y, index=False)
    C.to_csv(OUT_C, index=False)
    pd.set_option('display.width', 250)
    m5 = Y[Y.main5]
    print('=== 五只主名：coverage_raw（有链文件的交易日 ÷ 交易日）===')
    print(m5.pivot(index='year', columns='ticker', values='coverage_raw').round(3).to_string())
    print('=== 五只主名：coverage_mapped（周末/假日戳映射到前一交易日）===')
    print(m5.pivot(index='year', columns='ticker', values='coverage_mapped').round(3).to_string())
    print('=== 五只主名：Codex 副本 coverage_raw（同分母）===')
    print(m5.pivot(index='year', columns='ticker', values='codex_coverage_raw').round(3).to_string())
    g = m5.groupby('year').agg(raw_min=('coverage_raw', 'min'), raw_max=('coverage_raw', 'max'),
                               map_min=('coverage_mapped', 'min'), map_max=('coverage_mapped', 'max'),
                               cdx_min=('codex_coverage_raw', 'min'), cdx_max=('codex_coverage_raw', 'max'))
    print(g.round(3).to_string())
    print('=== TSM ===')
    print(Y[Y.ticker == 'TSM'][['year', 'trading_days', 'n_files', 'coverage_raw', 'coverage_mapped', 'codex_coverage_raw']].round(3).to_string(index=False))
    print('=== 文件数对比 ===')
    print(C.to_string(index=False))
    print(f'wrote {OUT_Y}\nwrote {OUT_C}')


if __name__ == '__main__':
    main()
