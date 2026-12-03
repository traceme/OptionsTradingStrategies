"""OPT-07：2026-09-25 快照的 RV20、IV30/RV20，以及 IV30 所用到期是否含财报（只读，不改任何输入）

输入（全部只读）
  data/prices_close.csv                                复权收盘；RV = 末 N 个对数收益的样本标准差 × sqrt(252)
  research/strategy/K_state_snapshot.csv               atm_iv30（§12.1 所用 IV30）、rv63、next_earnings、earnings_source
  data/options/chains/<T>_2026-09-27.parquet           Cboe 快照（IV30 由 iv_analytics.summarize_ticker 按总方差插值得到）
  research/strategy/K_yf_cache/HBM_chain_yf.parquet    HBM：yfinance 链，IV30 = 距 T0 最近 30 天的单一到期 ATM call IV（未插值）
  data/earnings_dates.csv                              财报 BMO/AMC（HBM 不在表内）

口径
  * RV20 / RV60 / RV63：截至 2026-09-25（含）末 20 / 60 / 63 个日对数收益，ddof=1，年化 sqrt(252)。
  * IV30 插值到期：复现 iv_analytics 的做法。每个到期取离现价最近的行权价，call/put IV 平均为该到期 ATM IV；
    DTE = 到期日 − quote_time 的日期（日历日）；t1 = DTE ≤ 30 的最后一个到期，t2 = DTE ≥ 30 的第一个到期；
    var(30) = v1 + (v2 − v1)(30 − t1)/(t2 − t1)，v = iv² × dte。脚本用重建的 IV30 与 K_state_snapshot.atm_iv30 比对（容差 1e-9）。
  * "某到期含财报"：财报反应日 ≤ 到期日。反应日：BMO = 公告日，AMC = 公告日后一个交易日（用日历日 +1 近似，
    这里所有日期都不涉及周末），时段未知按 AMC（保守地推迟一天）。
  * 事件方差进入 IV30 的权重：财报在 t1 内 → 1；只在 t2 内 → (30 − t1)/(t2 − t1)；都不在 → 0。
    iv30_window_has_earnings = 权重 > 0，也就是 PLAN OPT-07 的"IV30 插值所用到期是否含财报"。
  * HBM：IV30 只用一个到期（K 脚本 pick_expiry(dte, 30)，dte 从 T0 = 2026-09-28 起算），权重为 0 或 1。
  * 备选财报日（估算日的另一来源）只用于敏感性列 flag_if_alt_date，不改主列。

输出
  research/strategy/snapshot_windows_2026-09-25.csv
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research' / 'strategy' / 'snapshot_windows_2026-09-25.csv'
ASOF = pd.Timestamp('2026-09-25')
T0 = pd.Timestamp('2026-09-28')
FUND = ['TSM', 'INTC', 'NVDA', 'MU', 'NBIS', 'CRWV', 'LITE', 'GOOGL', 'CBRS', 'HBM']
TARGET = 30
# PLAN.md OPT-07 验收值（IV30/RV20，两位小数）
PLAN_IV_RV20 = dict(TSM=1.15, INTC=1.04, NVDA=0.94, MU=1.21, NBIS=1.13, CRWV=0.95, LITE=0.87, GOOGL=1.20, CBRS=1.05, HBM=1.07)
# 备选财报日：K_state_snapshot.earnings_source 中"备选"字段自动解析；GOOGL 11-04 来自 STRATEGY §12.2/§12.4 文字
EXTRA_ALT = {'GOOGL': ['2026-11-04']}


def rv(close: pd.Series, n: int) -> float:
    p = close.dropna()
    p = p[p.index <= ASOF]
    r = np.log(p).diff().dropna().tail(n)
    assert len(r) == n
    return float(r.std(ddof=1) * np.sqrt(252))


def atm_term(chain: pd.DataFrame, spot: float, qdate: pd.Timestamp) -> pd.DataFrame:
    out = []
    for e, g in chain.groupby('expiry'):
        k = g.loc[(g.strike - spot).abs().idxmin(), 'strike']
        ivs = g[(g.strike - k).abs() < 1e-6].implied_volatility.replace(0, np.nan).dropna()
        if ivs.empty:
            continue
        dte = max((pd.Timestamp(e) - qdate).days, 0)
        out.append(dict(expiry=pd.Timestamp(e), dte=dte, atm_iv=float(ivs.mean())))
    t = pd.DataFrame(out).sort_values('dte').reset_index(drop=True)
    return t[t.dte > 0].reset_index(drop=True)


def reaction_day(d: pd.Timestamp, timing: str) -> pd.Timestamp:
    return d if timing == 'BMO' else d + pd.Timedelta(days=1)


def main():
    close = pd.read_csv(ROOT / 'data' / 'prices_close.csv', parse_dates=['date']).set_index('date')
    ks = pd.read_csv(ROOT / 'research' / 'strategy' / 'K_state_snapshot.csv').set_index('ticker')
    ed = pd.read_csv(ROOT / 'data' / 'earnings_dates.csv', parse_dates=['date'])
    rows = []
    fails = []
    for t in FUND:
        iv30 = float(ks.loc[t, 'atm_iv30'])
        r20, r60, r63 = rv(close[t], 20), rv(close[t], 60), rv(close[t], 63)
        if abs(r63 - float(ks.loc[t, 'rv63'])) > 1e-9:
            fails.append(f'{t}: rv63 {r63} != K_state {ks.loc[t, "rv63"]}')
        ne = pd.Timestamp(ks.loc[t, 'next_earnings'])
        m = ed[(ed.ticker == t) & (ed.date == ne)]
        timing = str(m.timing.iloc[0]) if len(m) else 'unknown'
        react = reaction_day(ne, timing)
        # 上一次财报是否落在 RV20 窗口（窗口 = 末 20 个收益对应的交易日）
        p = close[t].dropna()
        p = p[p.index <= ASOF]
        win_days = p.index[-20:]
        prev = ed[(ed.ticker == t) & (ed.date <= ASOF)].sort_values('date')
        rv20_has_earn = False
        prev_e = ''
        if len(prev):
            pe = prev.iloc[-1]
            prev_e = f"{pe.date.date()} {pe.timing}"
            rd = reaction_day(pe.date, pe.timing)
            rv20_has_earn = bool(win_days[0] <= rd <= win_days[-1])
        # IV30 所用到期
        if t == 'HBM':
            ch = pd.read_parquet(ROOT / 'research' / 'strategy' / 'K_yf_cache' / 'HBM_chain_yf.parquet')
            ch['expiry'] = pd.to_datetime(ch['expiry'])
            c = ch[ch.option_type == 'C'].copy()
            c['dte'] = (c.expiry - T0).dt.days
            c = c[c.dte > 0]
            s = c.dte.drop_duplicates().sort_values()
            diff = (s - TARGET).abs()
            d30 = int(s[diff == diff.min()].max())
            sub = c[c.dte == d30]
            spot = float(close.loc[ASOF, 'HBM'])
            iv_rebuilt = float(sub.iloc[(sub.strike - spot).abs().argsort().iloc[0]].implied_volatility)
            e1 = e2 = sub.expiry.iloc[0]
            t1 = t2 = d30
            qdate = T0
            method = 'yfinance 单一到期 ATM call IV（未插值；dte 自 T0=2026-09-28）'
            w_t2 = 0.0
        else:
            ch = pd.read_parquet(ROOT / 'data' / 'options' / 'chains' / f'{t}_2026-09-27.parquet')
            spot = float(ch.underlying_price.dropna().iloc[0])
            qdate = pd.Timestamp(pd.to_datetime(ch.quote_time.iloc[0]).date())
            term = atm_term(ch, spot, qdate)
            below = term[term.dte <= TARGET].iloc[-1]
            above = term[term.dte >= TARGET].iloc[0]
            t1, t2 = int(below.dte), int(above.dte)
            e1, e2 = below.expiry, above.expiry
            if t1 == t2:
                iv_rebuilt = float(below.atm_iv)
                w_t2 = 0.0
            else:
                v1, v2 = below.atm_iv ** 2 * t1, above.atm_iv ** 2 * t2
                iv_rebuilt = float(np.sqrt((v1 + (v2 - v1) * (TARGET - t1) / (t2 - t1)) / TARGET))
                w_t2 = (TARGET - t1) / (t2 - t1)
            method = f'Cboe 快照，总方差插值（dte 自 quote 日 {qdate.date()}）'
        if abs(iv_rebuilt - iv30) > 1e-9:
            fails.append(f'{t}: rebuilt IV30 {iv_rebuilt} != K_state {iv30}')
        in1, in2 = bool(react <= e1), bool(react <= e2)
        w_evt = 1.0 if in1 else (w_t2 if in2 else 0.0)

        def flag_for(dt):
            rdt = reaction_day(pd.Timestamp(dt), timing)
            return bool(rdt <= e1) or (bool(rdt <= e2) and w_t2 > 0)

        src = str(ks.loc[t, 'earnings_source'])
        alts = re.findall(r'备选\s*([0-9;\-\s]+)', src)
        alt_list = [a.strip() for a in ';'.join(alts).split(';') if a.strip()] + EXTRA_ALT.get(t, [])
        alt_flags = ';'.join(f"{a}:{flag_for(a)}" for a in alt_list)
        cal30_end = qdate + pd.Timedelta(days=TARGET)
        iv_rv20 = iv30 / r20
        rows.append(dict(
            ticker=t, price_0925=float(close.loc[ASOF, t]), atm_iv30=iv30, rv20=r20, rv60=r60, rv63=r63,
            iv_over_rv20=iv_rv20, iv_over_rv60=iv30 / r60, iv_over_rv63=iv30 / r63,
            iv_over_rv20_gt1=bool(iv_rv20 > 1), plan_iv_over_rv20=PLAN_IV_RV20[t],
            plan_match_2dp=bool(abs(round(iv_rv20, 2) - PLAN_IV_RV20[t]) < 1e-9),
            iv30_method=method, iv30_rebuilt=iv_rebuilt, quote_date=str(qdate.date()),
            t1_expiry=str(pd.Timestamp(e1).date()), t1_dte=t1, t2_expiry=str(pd.Timestamp(e2).date()), t2_dte=t2,
            weight_t2_in_iv30=w_t2,
            next_earnings=str(ne.date()), earnings_status=ks.loc[t, 'earnings_status'], earnings_timing=timing,
            earnings_reaction_day=str(react.date()),
            earnings_in_t1=in1, earnings_in_t2=in2, event_var_weight_in_iv30=w_evt,
            iv30_window_has_earnings=bool(w_evt > 0),
            earnings_within_30cal_days_of_quote=bool(react <= cal30_end),
            alt_earnings_dates=';'.join(alt_list), flag_if_alt_date=alt_flags,
            rv20_window=f"{win_days[0].date()}~{win_days[-1].date()}", last_earnings=prev_e,
            rv20_window_has_earnings=rv20_has_earn,
        ))
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    pd.set_option('display.width', 250)
    print(df[['ticker', 'atm_iv30', 'rv20', 'rv60', 'rv63', 'iv_over_rv20', 'plan_iv_over_rv20', 'plan_match_2dp',
              'iv_over_rv63']].round(4).to_string(index=False))
    print(df[['ticker', 't1_expiry', 't1_dte', 't2_expiry', 't2_dte', 'weight_t2_in_iv30', 'next_earnings', 'earnings_timing',
              'earnings_in_t1', 'earnings_in_t2', 'event_var_weight_in_iv30', 'iv30_window_has_earnings',
              'earnings_within_30cal_days_of_quote', 'flag_if_alt_date']].round(3).to_string(index=False))
    print(df[['ticker', 'rv20_window', 'last_earnings', 'rv20_window_has_earnings']].to_string(index=False))
    print(f"IV/RV20 > 1: {int(df.iv_over_rv20_gt1.sum())}/{len(df)}；IV/RV63 > 1: {int((df.iv_over_rv63 > 1).sum())}/{len(df)}")
    print(f"IV30 所用到期含财报: {', '.join(df[df.iv30_window_has_earnings].ticker)}（{int(df.iv30_window_has_earnings.sum())}/{len(df)}）")
    print(f"PLAN 验收（两位小数一致）: {int(df.plan_match_2dp.sum())}/{len(df)}")
    if fails or not df.plan_match_2dp.all():
        print('FAIL:', fails, df[~df.plan_match_2dp].ticker.tolist())
        sys.exit(1)
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
