"""任务 K：规模容量与当前状态快照（2026-09-28）

输入
  data/portfolio_weights.csv                     13F 股数 shares_13f
  data/options/chains/<T>_2026-09-27.parquet     CBOE 延迟报价快照（周五 2026-09-25 收盘后的报价 / 当日 volume / OI）
  data/options/iv_summary_2026-09-27.csv         ATM IV30/60、25Δ skew、期限斜率（由同一快照算出）
  data/prices_close.csv, data/prices_ohlcv.parquet  复权收盘（RV63）、股票成交量
  research/phaseB/signals_daily.csv              IV30 自身百分位（仅真实 IV 历史）
  data/options/iv_history/iv30_daily_master.csv  真实 IV 覆盖检查（source_category ∈ {direct_db, chain_computed}）
  data/earnings_dates.csv, research/phaseA/D_events.md  下一次财报
  yfinance（HBM 期权链、股息、calendar）          首次运行缓存到 research/strategy/K_yf_cache/，之后只读缓存

口径
  * 下单日 T0 = 2026-09-28（快照之后第一个交易日）；DTE = 到期日 − T0（日历日）。
  * 30/60 天到期：在该标的全部上市到期中取 |DTE−30|、|DTE−60| 最小者（平局取较晚者），标注 monthly（当月第三个周五）/weekly。
  * x% OTM 行权价：该到期 call 中与 spot×(1+x) 最近的行权价。spot = 快照 underlying_price（HBM 用 09-25 收盘）。
  * 需要合约数 = floor(shares_13f × 覆盖比例 / 100)。
  * 单日可成交上限（假设）：min(20% × 当日成交量, 10% × 未平仓量)，向下取整；两者都是对"一天"的限制，
    且用的是快照这一天（2026-09-25）的成交量——只有一天样本。
  * 区间容量：DTE ∈ [30, 60] 的全部到期 × 行权价 moneyness ∈ [x−5%, x+5%] 的 call 合计 OI 与 volume。
  * 建完 25% 覆盖所需交易日 = ceil(需要合约数 / 单日上限)。
  * DoltHub 链（premium_panel / raw option_chain）无 volume / OI 字段（raw 列: bid, ask, vol=IV, greeks），无法给历史中位；
    用"09-25 股票成交量 / 此前 63 日股票成交量中位"判断快照这一天是否异常活跃（仅作代理）。
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research' / 'strategy'
CACHE = OUT / 'K_yf_cache'
OUT.mkdir(parents=True, exist_ok=True)
CACHE.mkdir(parents=True, exist_ok=True)

T0 = pd.Timestamp('2026-09-28')          # 下单日
ASOF = pd.Timestamp('2026-09-25')        # 快照对应交易日
FUND = ['TSM', 'INTC', 'NVDA', 'MU', 'NBIS', 'CRWV', 'LITE', 'GOOGL', 'CBRS', 'HBM']
REF = ['SOXX', 'SMH', 'QQQ']
XS = [0.08, 0.10, 0.15]
COVERS = [0.20, 0.25, 0.30]
VOL_CAP, OI_CAP = 0.20, 0.10


def third_friday(y, m):
    d = date(y, m, 15)
    while d.weekday() != 4:
        d += timedelta(days=1)
    return d


def is_monthly(e: pd.Timestamp) -> bool:
    tf = third_friday(e.year, e.month)
    return e.date() in (tf, tf - timedelta(days=1))  # 节假日前移到周四


# ---------------------------------------------------------------- 数据
w = pd.read_csv(ROOT / 'data' / 'portfolio_weights.csv').set_index('ticker')
close = pd.read_csv(ROOT / 'data' / 'prices_close.csv', parse_dates=['date']).set_index('date')
ohlcv = pd.read_parquet(ROOT / 'data' / 'prices_ohlcv.parquet')
ohlcv['date'] = pd.to_datetime(ohlcv['date'])
ivs = pd.read_csv(ROOT / 'data' / 'options' / 'iv_summary_2026-09-27.csv').set_index('ticker')


def yf_cached(name, fn):
    p = CACHE / name
    if p.exists():
        return pd.read_parquet(p) if p.suffix == '.parquet' else json.loads(p.read_text())
    obj = fn()
    if isinstance(obj, pd.DataFrame):
        obj.to_parquet(p)
    else:
        p.write_text(json.dumps(obj, default=str, indent=1))
    return obj


def fetch_hbm_chain():
    import yfinance as yf
    t = yf.Ticker('HBM')
    rows = []
    for e in t.options:
        oc = t.option_chain(e)
        for typ, df in (('C', oc.calls), ('P', oc.puts)):
            d = df[['strike', 'bid', 'ask', 'lastPrice', 'volume', 'openInterest', 'impliedVolatility']].copy()
            d.columns = ['strike', 'bid', 'ask', 'last', 'volume', 'open_interest', 'implied_volatility']
            d['expiry'] = e
            d['option_type'] = typ
            rows.append(d)
    out = pd.concat(rows, ignore_index=True)
    out['ticker'] = 'HBM'
    out['underlying_price'] = float(close.loc[ASOF, 'HBM'])
    out['delta'] = np.nan
    out['quote_time'] = pd.Timestamp.now().strftime('%Y-%m-%d %H:%M')
    out['source'] = 'yfinance'
    return out


def load_chain(t):
    if t == 'HBM':
        d = yf_cached('HBM_chain_yf.parquet', fetch_hbm_chain)
    else:
        d = pd.read_parquet(ROOT / 'data' / 'options' / 'chains' / f'{t}_2026-09-27.parquet')
    d = d.copy()
    d['expiry'] = pd.to_datetime(d['expiry'])
    d['dte'] = (d['expiry'] - T0).dt.days
    d['volume'] = d['volume'].fillna(0)
    d['open_interest'] = d['open_interest'].fillna(0)
    return d[d['dte'] > 0]


def pick_expiry(exps_dte: pd.Series, target):
    s = exps_dte.drop_duplicates().sort_values()
    diff = (s - target).abs()
    m = diff.min()
    return s[diff == m].max()


# ---------------------------------------------------------------- 1. 容量
strike_rows, bucket_rows = [], []
chains = {}
for t in FUND:
    ch = load_chain(t)
    chains[t] = ch
    calls = ch[ch.option_type == 'C'].copy()
    spot = float(calls['underlying_price'].iloc[0])
    sh = float(w.loc[t, 'shares_13f'])
    need = {c: int(math.floor(sh * c / 100)) for c in COVERS}
    calls['mny'] = calls['strike'] / spot - 1
    for tgt in (30, 60):
        dte_sel = pick_expiry(calls['dte'], tgt)
        sub = calls[calls['dte'] == dte_sel]
        e = sub['expiry'].iloc[0]
        for x in XS:
            r = sub.iloc[(sub['strike'] - spot * (1 + x)).abs().argsort().iloc[0]]
            mid = (r.bid + r.ask) / 2
            cap = math.floor(min(VOL_CAP * r.volume, OI_CAP * r.open_interest))
            strike_rows.append(dict(
                ticker=t, target=tgt, expiry=e.date(), dte=int(dte_sel),
                exp_type='monthly' if is_monthly(e) else 'weekly', x=x, spot=spot, strike=r.strike,
                moneyness=r.strike / spot - 1, bid=r.bid, ask=r.ask, mid=mid,
                spread_over_mid=(r.ask - r.bid) / mid if mid > 0 else np.nan,
                bid_pct_spot=r.bid / spot, half_spread_pct_spot=(r.ask - r.bid) / 2 / spot,
                iv=r.implied_volatility, delta=r.delta,
                oi=int(r.open_interest), volume=int(r.volume),
                need20=need[0.20], need25=need[0.25], need30=need[0.30],
                need25_over_oi=need[0.25] / r.open_interest if r.open_interest > 0 else np.inf,
                need25_over_vol=need[0.25] / r.volume if r.volume > 0 else np.inf,
                daily_cap=cap, days25=math.ceil(need[0.25] / cap) if cap > 0 else np.inf,
            ))
    b = calls[(calls['dte'] >= 30) & (calls['dte'] <= 60)]
    for x in XS:
        bb = b[(b['mny'] >= x - 0.05) & (b['mny'] <= x + 0.05)]
        voi, vv = bb['open_interest'].sum(), bb['volume'].sum()
        cap = math.floor(min(VOL_CAP * vv, OI_CAP * voi))
        bucket_rows.append(dict(
            ticker=t, x=x, expiries=';'.join(sorted({str(d.date()) for d in bb['expiry']})),
            n_series=len(bb), n_series_bid_pos=int((bb['bid'] > 0).sum()),
            oi=int(voi), volume=int(vv),
            need20=need[0.20], need25=need[0.25], need30=need[0.30],
            need25_over_oi=need[0.25] / voi if voi > 0 else np.inf,
            need25_over_vol=need[0.25] / vv if vv > 0 else np.inf,
            daily_cap=cap, binding='volume' if VOL_CAP * vv < OI_CAP * voi else 'OI',
            days25=math.ceil(need[0.25] / cap) if cap > 0 else np.inf,
        ))

S = pd.DataFrame(strike_rows)
B = pd.DataFrame(bucket_rows)
S.to_csv(OUT / 'K_capacity_by_strike.csv', index=False)
B.to_csv(OUT / 'K_capacity_bucket.csv', index=False)

# 快照当天是否异常活跃：09-25 股票成交量 vs 此前 63 日中位
act = []
for t in FUND + REF:
    o = ohlcv[ohlcv.ticker == t].set_index('date').sort_index()
    v0 = float(o.loc[ASOF, 'volume'])
    med = float(o.loc[:ASOF - pd.Timedelta(days=1), 'volume'].tail(63).median())
    ch = chains.get(t) if t in chains else load_chain(t)
    act.append(dict(ticker=t, stock_vol_0925=v0, stock_vol_med63=med, ratio=v0 / med,
                    call_vol_total=int(ch[ch.option_type == 'C']['volume'].sum()),
                    call_oi_total=int(ch[ch.option_type == 'C']['open_interest'].sum()),
                    need25_shares=(int(math.floor(w.loc[t, 'shares_13f'] * 0.25)) if t in w.index else np.nan)))
A = pd.DataFrame(act)
A['need25_shares_over_med_stock_vol'] = A['need25_shares'] / A['stock_vol_med63']
A.to_csv(OUT / 'K_snapshot_activity.csv', index=False)

# 汇总：每只 25% 覆盖
summ = []
for t in FUND:
    s = S[(S.ticker == t)]
    b = B[B.ticker == t]
    s10 = s[(s.x == 0.10)]
    b10 = b[b.x == 0.10].iloc[0]
    best = b.sort_values('daily_cap', ascending=False).iloc[0]
    summ.append(dict(
        ticker=t, shares_13f=int(w.loc[t, 'shares_13f']),
        need20=int(s.need20.iloc[0]), need25=int(s.need25.iloc[0]), need30=int(s.need30.iloc[0]),
        e30=f"{s10[s10.target == 30].expiry.iloc[0]}({s10[s10.target == 30].dte.iloc[0]}d,{s10[s10.target == 30].exp_type.iloc[0]})",
        e60=f"{s10[s10.target == 60].expiry.iloc[0]}({s10[s10.target == 60].dte.iloc[0]}d,{s10[s10.target == 60].exp_type.iloc[0]})",
        single_cap_30d_x10=int(s10[s10.target == 30].daily_cap.iloc[0]),
        single_days_30d_x10=s10[s10.target == 30].days25.iloc[0],
        single_cap_60d_x10=int(s10[s10.target == 60].daily_cap.iloc[0]),
        single_days_60d_x10=s10[s10.target == 60].days25.iloc[0],
        bucket_cap_x10=int(b10.daily_cap), bucket_days_x10=b10.days25, bucket_binding_x10=b10.binding,
        bucket_need25_over_oi_x10=b10.need25_over_oi,
        best_bucket_x=best.x, best_bucket_cap=int(best.daily_cap), best_bucket_days=best.days25,
    ))
SUM = pd.DataFrame(summ)
SUM.to_csv(OUT / 'K_capacity_summary.csv', index=False)

# ---------------------------------------------------------------- 2. 当前状态
sig = pd.read_csv(ROOT / 'research' / 'phaseB' / 'signals_daily.csv', parse_dates=['date'])
master = pd.read_csv(ROOT / 'data' / 'options' / 'iv_history' / 'iv30_daily_master.csv', parse_dates=['date'])
real = master[master.source_category.isin(['direct_db', 'chain_computed'])]
real_last = real.groupby('ticker')['date'].max()
earn = pd.read_csv(ROOT / 'data' / 'earnings_dates.csv', parse_dates=['date'])
dev = (ROOT / 'research' / 'phaseA' / 'D_events.md').read_text()
dev_rows = {}
for line in dev.splitlines():
    m = re.match(r'\|\s*(2026-\d\d-\d\d)\s*\|\s*([A-Z]+)\s*\|\s*earnings\s*\|[^|]*\|\s*(是|否)\s*\|\s*([^|]*)\|', line)
    if m:
        dev_rows[m.group(2)] = (m.group(1), m.group(3), m.group(4).strip())


def fetch_divs():
    import yfinance as yf
    out = {}
    for t in FUND + REF:
        tk = yf.Ticker(t)
        d = tk.dividends
        try:
            cal = tk.calendar or {}
        except Exception:
            cal = {}
        out[t] = dict(divs={str(k.date()): float(v) for k, v in d.items()},
                      cal={k: (str(v) if not isinstance(v, list) else [str(i) for i in v]) for k, v in cal.items()},
                      fetched=pd.Timestamp.now().strftime('%Y-%m-%d %H:%M'))
    return out


DIV = yf_cached('dividends_calendar_yf.json', fetch_divs)


def rv63(t):
    p = close[t].dropna()
    p = p[p.index <= ASOF]
    r = np.log(p).diff().dropna().tail(63)
    return float(r.std(ddof=1) * np.sqrt(252))


state = []
for t in FUND + REF:
    spot = float(close.loc[ASOF, t])
    rv = rv63(t)
    if t in ivs.index:
        iv30 = float(ivs.loc[t, 'atm_iv_30d']); iv60 = float(ivs.loc[t, 'atm_iv_60d'])
        skew = float(ivs.loc[t, 'skew_25delta']); term = float(ivs.loc[t, 'term_slope_60_minus_30'])
        ivsrc = f"CBOE 快照(ref {ivs.loc[t, 'ref_expiry']})"
    else:  # HBM：yfinance 链上最近 ATM 的 IV，仅月度到期，质量低
        ch = chains['HBM']; c = ch[ch.option_type == 'C']
        def atm_iv(dsel):
            s = c[c.dte == dsel]
            return float(s.iloc[(s.strike - spot).abs().argsort().iloc[0]].implied_volatility)
        d30 = pick_expiry(c.dte, 30); d60 = pick_expiry(c.dte, 60)
        iv30 = atm_iv(d30); iv60 = atm_iv(d60); term = iv60 - iv30; skew = np.nan
        ivsrc = f'yfinance ATM IV（{d30}d/{d60}d 月度，未插值，低质量）'
    # 百分位：ASOF 之前一年内至少 60 个真实观测（同 build_signals 的 PCT_MIN_OBS）才给；
    # 只有快照日一个真实点（新股、ETF）或历史止于多年前（TSM 2020-12）时写"无历史"
    rt = real[real.ticker == t].sort_values('date')
    prior = rt[rt.date < ASOF]
    has_hist = (t in real_last.index and real_last[t] >= ASOF - pd.Timedelta(days=10)
                and int((prior.date > ASOF - pd.Timedelta(days=365)).sum()) >= 60)
    if has_hist:
        ss = sig[(sig.ticker == t) & (sig.date <= ASOF)].sort_values('date')
        if len(ss) and pd.notna(ss.iloc[-1]['iv30_pct_252obs']):
            pct = f"{ss.iloc[-1]['iv30_pct_252obs']:.0f}（{ss.iloc[-1]['date'].date()}，近252个真实观测）"
        else:
            rr = rt.tail(252)
            pct = f"{(rr.iv30 <= rr.iv30.iloc[-1]).mean() * 100:.0f}（主表近252个真实观测）"
    else:
        pct = '无历史' + (f'（真实IV止于 {prior.date.max().date()}）' if len(prior) else '')
    # 财报
    if t in REF:
        ne, conf, esrc = '—', '', 'ETF'
    else:
        e = earn[(earn.ticker == t) & (earn.date >= T0)].sort_values('date')
        if len(e):
            ne = str(e.iloc[0].date.date()); conf = '已确认' if bool(e.iloc[0].confirmed) else '估算'
            esrc = str(e.iloc[0].source)
            if t in dev_rows:
                esrc = dev_rows[t][2]
        else:
            cal = DIV[t]['cal'].get('Earnings Date')
            ne = cal[0] if cal else '未知'; conf = '估算'; esrc = 'yfinance calendar（earnings_dates.csv 无此标的）'
    # 股息
    dv = pd.Series(DIV[t]['divs']); dv.index = pd.to_datetime(dv.index)
    dv = dv[dv.index <= T0]
    ttm = float(dv[dv.index > ASOF - pd.Timedelta(days=365)].sum())
    cal_ex = DIV[t]['cal'].get('Ex-Dividend Date')
    if ttm == 0:
        last_div = dv.index.max().date() if len(dv) else None
        nex, namt, nsrc = '无', np.nan, f'近12个月无派息' + (f'（最后一次 {last_div}）' if last_div else '')
    elif cal_ex and pd.Timestamp(cal_ex) > ASOF:
        nex, namt, nsrc = cal_ex, float(dv.iloc[-1]), 'yfinance calendar 已列（金额按上次）'
    else:
        gaps = dv.index.to_series().diff().dt.days.dropna().tail(4)
        g = int(gaps.median()) if len(gaps) else 91
        nex = str((dv.index.max() + pd.Timedelta(days=g)).date()); namt = float(dv.iloc[-1])
        nsrc = f'估算 = 上次 {dv.index.max().date()} + 中位间隔 {g} 天'
    # 10% OTM call bid 占现价
    if t in FUND:
        s10 = S[(S.ticker == t) & (S.x == 0.10)]
        b30 = float(s10[s10.target == 30].bid_pct_spot.iloc[0]); b60 = float(s10[s10.target == 60].bid_pct_spot.iloc[0])
        e30 = f"{s10[s10.target == 30].expiry.iloc[0]}/K{s10[s10.target == 30].strike.iloc[0]:g}"
        e60 = f"{s10[s10.target == 60].expiry.iloc[0]}/K{s10[s10.target == 60].strike.iloc[0]:g}"
    else:
        ch = load_chain(t); c = ch[ch.option_type == 'C']; sp = float(c.underlying_price.iloc[0])
        out = []
        for tg in (30, 60):
            ds = pick_expiry(c.dte, tg); s = c[c.dte == ds]
            r = s.iloc[(s.strike - sp * 1.1).abs().argsort().iloc[0]]
            out.append((r.bid / sp, f"{r.expiry.date()}/K{r.strike:g}"))
        (b30, e30), (b60, e60) = out
    state.append(dict(
        ticker=t, price_0925=spot, atm_iv30=iv30, atm_iv60=iv60, rv63=rv, iv_over_rv63=iv30 / rv,
        iv30_pct=pct, skew25_put_minus_call=skew, term_60_minus_30=term, iv_source=ivsrc,
        next_earnings=ne, earnings_status=conf, earnings_source=esrc,
        next_exdiv=nex, next_div_amt=namt, div_ttm=ttm, div_yield_ttm=ttm / spot, div_source=nsrc,
        call10_30d_bid_pct=b30, call10_30d=e30, call10_60d_bid_pct=b60, call10_60d=e60,
        earn_before_e30=(ne not in ('—', '未知') and pd.Timestamp(ne) <= pd.Timestamp(e30.split('/')[0])),
        earn_before_e60=(ne not in ('—', '未知') and pd.Timestamp(ne) <= pd.Timestamp(e60.split('/')[0])),
        exdiv_before_e60=(nex != '无' and pd.Timestamp(nex) <= pd.Timestamp(e60.split('/')[0])),
    ))
ST = pd.DataFrame(state)
ST.to_csv(OUT / 'K_state_snapshot.csv', index=False)

# ---------------------------------------------------------------- 输出摘要（报告数字来源）
pd.set_option('display.width', 250); pd.set_option('display.max_columns', 40)
print('=== strike-level (x=10%) ===')
print(S[S.x == 0.10][['ticker', 'target', 'expiry', 'dte', 'exp_type', 'strike', 'bid', 'ask', 'spread_over_mid', 'oi',
                      'volume', 'need25', 'need25_over_oi', 'need25_over_vol', 'daily_cap', 'days25']].to_string(index=False))
print('=== strike-level all ===')
print(S[['ticker', 'target', 'expiry', 'dte', 'x', 'strike', 'moneyness', 'bid', 'ask', 'spread_over_mid', 'bid_pct_spot', 'half_spread_pct_spot', 'oi',
         'volume', 'daily_cap', 'days25']].to_string(index=False))
print('=== bucket ===')
print(B.drop(columns=['expiries']).to_string(index=False))
print(B[['ticker', 'expiries']].drop_duplicates('ticker').to_string(index=False))
print('=== summary ===')
print(SUM.to_string(index=False))
print('=== activity ===')
print(A.to_string(index=False))
print('=== state ===')
print(ST.drop(columns=['earnings_source', 'div_source', 'iv_source']).to_string(index=False))
print(ST[['ticker', 'iv_source', 'earnings_source', 'div_source']].to_string(index=False))
