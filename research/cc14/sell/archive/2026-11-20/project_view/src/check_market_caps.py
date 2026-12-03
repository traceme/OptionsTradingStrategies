"""一次性检查：data/market_caps.csv 的股数列与市值列是否自洽（OPT-08）。

只读，不抓取任何数据，不改 data/market_caps.csv。
读：data/market_caps.csv（yfinance.info，as_of 2026-09-27 = 9/25 收盘）、data/prices_close.csv（取 2026-09-25 收盘）。
写：research/phaseA/E_market_caps_check.csv。

implied_shares = market_cap_usd / price（CSV 里与市值同源的价格）；ratio = implied_shares / 股数列。
|ratio − 1| > 5% 打印 WARN。另列一手资料股数（10-Q 封面等）作对照。
股数列在旧 CSV 中名为 shares_outstanding，03 脚本改名后为 shares_primary_class，两者都认。
"""
from pathlib import Path
import sys
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CX_RAW = Path(__file__).resolve().parents[2] / 'OptionsTradingStrategies-codex' / 'work' / 'raw'  # 同级目录下的 Codex 研究（只读）
THRESH = 0.05
CLOSE_DATE = '2026-09-25'

# 一手资料股数（只收有原文副本的）；路径均为 Codex 存档（只读）
PRIMARY = {
    'CBRS': (112_247_109 + 111_601_424 + 13_715_508,
             '10-Q 封面 2026-08-05：A 112,247,109 + B 111,601,424 + N 13,715,508',
             f'{CX_RAW}/2026-09-27-intc-followup/CBRS-10q.txt L96'),
    'INTC': (5_044_000_000 + 210_526_315 + 31_578_947,
             '10-Q 封面 2026-07-17 流通 5,044M + 8 月发行 210,526,315 + 超额配售 31,578,947',
             f'{CX_RAW}/2026-09-27-intc-followup/intc-q2-10q.txt L62; intc-offering-close.txt L79/L124'),
}


def main():
    mc = pd.read_csv(ROOT / 'data' / 'market_caps.csv')
    shares_col = 'shares_primary_class' if 'shares_primary_class' in mc.columns else 'shares_outstanding'
    px = pd.read_csv(ROOT / 'data' / 'prices_close.csv', index_col='date')
    close = px.loc[CLOSE_DATE]

    rows, warns = [], []
    for r in mc.itertuples(index=False):
        t = r.ticker
        sh = float(getattr(r, shares_col))
        implied = r.market_cap_usd / r.price
        ratio = implied / sh
        c = float(close[t])
        prim = PRIMARY.get(t)
        row = dict(ticker=t, as_of=r.as_of, market_cap_usd=r.market_cap_usd, price_csv=r.price,
                   close_2026_09_25=round(c, 4), price_matches_close=abs(r.price - c) < 0.01,
                   shares_column=shares_col, shares_in_column=int(sh), implied_shares=round(implied),
                   ratio_implied_to_column=round(ratio, 4), warn=abs(ratio - 1) > THRESH,
                   primary_shares=prim[0] if prim else None,
                   implied_vs_primary=round(implied / prim[0] - 1, 6) if prim else None,
                   primary_note=prim[1] if prim else '', primary_source=prim[2] if prim else '')
        rows.append(row)
        if row['warn']:
            warns.append(f'WARN {t}: implied_shares {implied:,.0f} = 股数列 {sh:,.0f} ×{ratio:.2f}'
                         f'（市值 {r.market_cap_usd/1e9:,.2f}B ÷ 价格 {r.price}）')
    out = pd.DataFrame(rows)
    dst = ROOT / 'research' / 'phaseA' / 'E_market_caps_check.csv'
    out.to_csv(dst, index=False)
    print(out[['ticker', 'shares_in_column', 'implied_shares', 'ratio_implied_to_column', 'warn',
               'price_matches_close', 'implied_vs_primary']].to_string(index=False))
    print()
    for w in warns:
        print(w)
    print(f'\n{len(warns)} 个警告（阈值 ±{THRESH:.0%}）；股数列 = {shares_col}；写出 {dst.relative_to(ROOT)}')
    if not out.price_matches_close.all():
        print('注意：以下代码 CSV 价格与 9/25 收盘不一致：', list(out.loc[~out.price_matches_close, 'ticker']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
