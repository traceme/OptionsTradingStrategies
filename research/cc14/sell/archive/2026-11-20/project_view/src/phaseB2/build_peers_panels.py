#!/usr/bin/env python3
"""
Phase B-2 / 任务 C：同业信号面板 + 60 天权利金面板 + 覆盖报告（不做回测）。

输入
  data/options/iv_history/raw/dolthub/volatility_history_<T>.csv   （fetch_peers_dolthub.py --volhist）
  data/options/iv_history/raw/dolthub/option_chain/<T>/<stamp>.csv  （fetch_peers_dolthub.py --chains，决策日）
  data/prices_close_peers.csv / prices_close_peers_unadj.csv / earnings_dates_peers.csv （fetch_peers_yf.py）
输出
  research/phaseB2/signals_peers.csv
  data/options/premium_panel_peers.csv
  research/phaseB2/C_peers_data.md, research/phaseB2/C_peers_coverage.csv

口径（与 INTC 的 B-1 一致之处直接复用原函数）
  iv30             volatility_history.iv_current（按交易日去重取最后一戳 = dolthub_provider.get_iv_history 口径）；
                   INTC 主表在 iv_current 缺失的少数日用链插值补（chain_computed），同业只有周抽样链，不补（缺失即无观测）。
  iv30_pct_252obs  build_signals.add_percentiles 原函数（之前 252 个可用观测中严格小于当日值的比例，<60 观测 NaN）。
  rv21/rv63        复权收盘（yfinance auto_adjust=True）对数收益 rolling std(ddof=1)×√252，同 build_signals.price_side。
  earnings_*       build_signals.add_earnings 同一算法（AMC/BMO 有效时刻），财报日来自 yfinance（与 INTC 的 earnings_dates.csv 同源）。
  权利金面板       build_premium_panel.build_ticker 原函数（robust_spot 反推未复权现价、pick_expiry 取 [48,75] 内最接近 60 日的到期、
                   行权价最接近 spot×(1+x) 且 |moneyness−x| ≤ 0.03），只保留 target=60、x ∈ {8,10}%。
                   B-1 的 adj_factor 为 close_adj/spot 的 21 日滚动中位；同业是周抽样，改用 yfinance 精确因子
                   close_adj/close_astraded（as-traded = 拆股还原的收盘），moneyness_close = strike/close_astraded − 1。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'src' / 'phaseB'))
import build_signals as bs          # noqa: E402
import build_premium_panel as bpp   # noqa: E402

PEERS = ['AMD', 'QCOM', 'TXN', 'AVGO', 'MRVL', 'AMAT', 'LRCX', 'KLAC', 'ADI', 'MCHP', 'ON', 'NXPI']
RAW = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub'
OUT = ROOT / 'research' / 'phaseB2'
DECISION_START = '2020-01-01'
SIM_START, SIM_END = '2020-02-05', '2026-09-25'
ANN = np.sqrt(252.0)


def load_px():
    adj = pd.read_csv(ROOT / 'data' / 'prices_close_peers.csv', parse_dates=['date']).set_index('date').sort_index()
    un = pd.read_csv(ROOT / 'data' / 'prices_close_peers_unadj.csv', parse_dates=['date']).set_index('date').sort_index()
    return adj, un


def add_earnings(p: pd.DataFrame, e: pd.DataFrame) -> pd.DataFrame:
    """build_signals.add_earnings 的逐行复刻，只把输入文件换成同业财报日。"""
    e = e.copy()
    e['date'] = pd.to_datetime(e['date'])
    e['timing'] = e['timing'].astype(str).str.upper()
    e['eff'] = e['date'] + pd.to_timedelta(np.where(e['timing'] == 'BMO', 8.0, 16.5), unit='h')
    p['next_earnings_date'] = pd.NaT
    p['last_earnings_date'] = pd.NaT
    for t, g in p.groupby('ticker'):
        ev = e[e['ticker'] == t].sort_values('eff').reset_index(drop=True)
        obs = g['date'] + pd.Timedelta(hours=16)
        pos = np.searchsorted(ev['eff'].to_numpy().astype('datetime64[ns]'), obs.to_numpy().astype('datetime64[ns]'), side='right')
        nd = ev['date'].to_numpy()
        nxt = np.where(pos < len(ev), nd[np.clip(pos, 0, len(ev) - 1)], np.datetime64('NaT'))
        prv = np.where(pos - 1 >= 0, nd[np.clip(pos - 1, 0, len(ev) - 1)], np.datetime64('NaT'))
        p.loc[g.index, 'next_earnings_date'] = pd.to_datetime(nxt)
        p.loc[g.index, 'last_earnings_date'] = pd.to_datetime(prv)
    p['next_earnings_date'] = pd.to_datetime(p['next_earnings_date'])
    p['last_earnings_date'] = pd.to_datetime(p['last_earnings_date'])
    p['days_to_next_earnings'] = (p['next_earnings_date'] - p['date']).dt.days
    p['days_since_last_earnings'] = (p['date'] - p['last_earnings_date']).dt.days
    p['earnings_in_30d'] = p['days_to_next_earnings'] <= 30
    p['earnings_in_60d'] = p['days_to_next_earnings'] <= 60
    return p


def build_signals(adj: pd.DataFrame, earn: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    frames, qc = [], {}
    for t in PEERS:
        fp = RAW / f'volatility_history_{t}.csv'
        if not fp.exists():
            continue
        v = pd.read_csv(fp)
        n0 = len(v)
        v = v[v['iv_30d'].notna() & (v['iv_30d'] > 0)]
        qc[t] = dict(vh_rows=n0, iv_missing=n0 - len(v))
        if v.empty:
            continue
        frames.append(pd.DataFrame({'date': pd.to_datetime(v['date']), 'ticker': t, 'iv30': v['iv_30d'].to_numpy(),
                                    'hv30': v['hv_30d'].to_numpy(), 'source_date': v['source_date'].to_numpy()}))
    p = pd.concat(frames, ignore_index=True).sort_values(['ticker', 'date']).reset_index(drop=True)
    assert not p.duplicated(['ticker', 'date']).any()
    p = bs.add_percentiles(p)
    rows = []
    for t in PEERS:
        s = adj[t].dropna()
        r = np.log(s / s.shift(1)).dropna()
        rows.append(pd.DataFrame({'date': r.index, 'ticker': t, 'close_adj': s.loc[r.index].to_numpy(),
                                  'rv21': (r.rolling(21).std() * ANN).to_numpy(), 'rv63': (r.rolling(63).std() * ANN).to_numpy()}))
    p = p.merge(pd.concat(rows, ignore_index=True), on=['date', 'ticker'], how='left')
    for t in PEERS:   # 价格口径核对：rv30 vs 供应商 hv30
        g = p[p['ticker'] == t]
        if g.empty:
            continue
        s = adj[t].dropna(); r = np.log(s / s.shift(1))
        rv30 = (r.rolling(30).std() * ANN).reindex(g['date']).to_numpy()
        qc[t]['hv30_mad_vs_rv30'] = float(np.nanmedian(np.abs(g['hv30'].to_numpy() - rv30)))
        qc[t]['rv63_missing'] = int(g['rv63'].isna().sum())
    p['iv_over_rv21'] = p['iv30'] / p['rv21']
    p['iv_over_rv63'] = p['iv30'] / p['rv63']
    p = add_earnings(p, earn)
    p['trig_ivpct252_80'] = (p['iv30_pct_252obs'] >= 80).fillna(False)
    p['trig_ivpct252_90'] = (p['iv30_pct_252obs'] >= 90).fillna(False)
    p['trig_ivrv63_1p2'] = (p['iv_over_rv63'] >= 1.2).fillna(False)
    cols = ['date', 'ticker', 'source_date', 'close_adj', 'iv30', 'hv30', 'iv30_pct_252obs', 'iv30_pct_126obs',
            'rv21', 'rv63', 'iv_over_rv21', 'iv_over_rv63', 'days_to_next_earnings', 'days_since_last_earnings',
            'earnings_in_30d', 'earnings_in_60d', 'next_earnings_date', 'last_earnings_date',
            'trig_ivpct252_80', 'trig_ivpct252_90', 'trig_ivrv63_1p2']
    return p[cols].sort_values(['ticker', 'date']).reset_index(drop=True), qc


def build_premium(adj: pd.DataFrame, un: pd.DataFrame, earn: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    bpp.TARGETS = [60]
    bpp.XS = [0.08, 0.10]
    rv = bpp.realized_vol(adj)
    ed = earn.copy(); ed['date'] = pd.to_datetime(ed['date'])
    edict = {t: np.sort(g['date'].values) for t, g in ed.groupby('ticker')}
    frames, qcs = [], []
    for t in PEERS:
        if not (bpp.CHAIN_DIR / t).exists():
            continue
        df, qc = bpp.build_ticker(t, adj, rv, edict)
        frames.append(df); qcs.append(qc)
        print(f"[C] {t}: dates={qc['n_dates']} empty={qc['n_empty']} no_spot={qc['n_no_spot']} dup={qc['n_dup_stamps']}", flush=True)
    panel = pd.concat(frames, ignore_index=True)
    ts = pd.to_datetime(panel['date'])
    panel['close_astraded'] = [un.at[d, t] if d in un.index else np.nan for d, t in zip(ts, panel['ticker'])]
    panel['adj_factor'] = panel['close_adj'] / panel['close_astraded']
    panel['spot_dev'] = np.log(panel['spot'] / panel['close_astraded'])
    panel['spot_flag'] = (panel['spot_dev'].abs() > bpp.SPOT_FLAG).astype(int)
    panel['strike_adj'] = panel['strike'] * panel['adj_factor']
    panel['moneyness_close'] = panel['strike'] / panel['close_astraded'] - 1
    cols = ['ticker', 'date', 'stamp', 'target_dte', 'x', 'spot', 'spot_expiry', 'close_astraded', 'close_adj', 'adj_factor',
            'spot_dev', 'spot_flag', 'n_contracts', 'n_expiries', 'expiry', 'dte', 'strike', 'strike_adj', 'moneyness',
            'moneyness_close', 'bid', 'ask', 'mid', 'spread_pct', 'premium_bid_pct', 'premium_mid_pct', 'iv', 'delta',
            'illiquid', 'wide', 'iv_atm', 'rv63', 'earnings_in_window']
    panel = panel[cols].sort_values(['ticker', 'date', 'x']).reset_index(drop=True)
    panel.to_csv(ROOT / 'data' / 'options' / 'premium_panel_peers.csv', index=False, float_format='%.6g')
    return panel, pd.DataFrame(qcs)


def fmtp(v, nd=1):
    return '—' if v is None or not np.isfinite(v) else f'{100 * v:.{nd}f}%'


def main():
    adj, un = load_px()
    earn = pd.read_csv(ROOT / 'data' / 'earnings_dates_peers.csv')
    sig, sqc = build_signals(adj, earn)
    out = sig.copy(); out['date'] = out['date'].dt.strftime('%Y-%m-%d')
    out.to_csv(OUT / 'signals_peers.csv', index=False, float_format='%.6g')
    prem, pqc = build_premium(adj, un, earn)

    # 决策日（fetch 口径重算）：2020-01 起每 ISO 周首个（预注册）/ 最后一个（补充）有 volatility_history 的交易日
    sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
    from fetch_peers_dolthub import decision_stamps
    samp = {}
    for t in PEERS:
        for w in ('first', 'last'):
            for st in decision_stamps(t, w):
                samp[(t, st)] = f'week_{w}'
    prem['sample'] = [samp.get((t, st), 'other') for t, st in zip(prem['ticker'], prem['stamp'])]
    prem['week'] = pd.to_datetime(prem['date']).dt.strftime('%G-%V')
    prem.to_csv(ROOT / 'data' / 'options' / 'premium_panel_peers.csv', index=False, float_format='%.6g')
    sig_i = sig.set_index(['ticker', 'date'])['iv30_pct_252obs']
    prem['pct252'] = [sig_i.get((t, pd.Timestamp(d)), np.nan) for t, d in zip(prem['ticker'], prem['date'])]
    rows = []
    for t in PEERS:
        g = sig[sig['ticker'] == t]
        st = decision_stamps(t, 'first')
        files = [x for x in st if (bpp.CHAIN_DIR / t / f'{x}.csv').exists()]
        pr = prem[prem['ticker'] == t]
        x10 = pr[pr['x'] == 0.10]
        f10, l10 = x10[x10['sample'] == 'week_first'], x10[x10['sample'] == 'week_last']
        sel10 = f10[f10['strike'].notna()]
        insim = lambda d: d[(d['date'] >= SIM_START) & (d['date'] <= SIM_END)]
        ok = lambda d: d['strike'].notna() & (d['bid'].fillna(0) > 0)
        fs, ls = insim(f10), insim(l10)
        trig_f = fs['pct252'] >= 80
        exec_f = trig_f & ok(fs)
        # 补充口径：周首日可开则开；否则同周最后一日（当日信号 + 当日合约，无前视）
        wk_first_exec = set(fs.loc[exec_f, 'week'])
        exec_l = (ls['pct252'] >= 80) & ok(ls) & ~ls['week'].isin(wk_first_exec)
        pct_start = g.loc[g['iv30_pct_252obs'].notna(), 'date'].min()
        rows.append(dict(
            ticker=t,
            vh_first=g['date'].min().date() if len(g) else None, vh_last=g['date'].max().date() if len(g) else None,
            vh_obs=len(g), iv_missing=sqc.get(t, {}).get('iv_missing', np.nan),
            hv30_mad=sqc.get(t, {}).get('hv30_mad_vs_rv30', np.nan),
            pct252_start=pct_start.date() if pd.notna(pct_start) else None,
            decision_days=len(st), chain_files=len(files),
            chain_nonempty_spot=int(f10['spot'].notna().sum()),
            exp60_hit=float(f10['expiry'].notna().mean()) if len(f10) else np.nan,
            exp60_hit_last=float(l10['expiry'].notna().mean()) if len(l10) else np.nan,
            x10_valid=float(f10['strike'].notna().mean()) if len(f10) else np.nan,
            x8_valid=float(pr[(pr['x'] == 0.08) & (pr['sample'] == 'week_first')]['strike'].notna().mean()) if len(f10) else np.nan,
            bid0_x10=float((sel10['bid'] <= 0).mean()) if len(sel10) else np.nan,
            bid0_x8=float((pr[(pr['x'] == 0.08) & pr['strike'].notna()]['bid'] <= 0).mean()) if len(pr) else np.nan,
            spot_flag=float(pr.drop_duplicates('date')['spot_flag'].mean()) if len(pr) else np.nan,
            mny_close_med=float(sel10['moneyness_close'].median()) if len(sel10) else np.nan,
            prem_bid_med=float(sel10.loc[sel10['bid'] > 0, 'premium_bid_pct'].median()) if len(sel10) else np.nan,
            sim_weeks=int(fs['week'].nunique()), h1_trig_days=int(trig_f.sum()), h1_exec_days=int(exec_f.sum()),
            h1_exec_weeks_with_last=int(exec_f.sum() + exec_l.sum()),
        ))
    cov = pd.DataFrame(rows)
    cov.to_csv(OUT / 'C_peers_coverage.csv', index=False)
    print(cov.to_string(index=False))
    write_report(cov, sig, prem)
    return sig, prem, cov, sqc


def write_report(cov: pd.DataFrame, sig: pd.DataFrame, prem: pd.DataFrame):
    import json
    prog = json.loads((RAW / 'peers_progress.json').read_text()) if (RAW / 'peers_progress.json').exists() else {}
    chk = prog.get('check', {})
    L = ['# Phase B-2 / 任务 C：预注册同业数据（DoltHub post-no-preference/options，CC BY-SA 4.0）\n',
         '日期 2026-09-27。脚本 `src/phaseB2/fetch_peers_dolthub.py`（DoltHub，单进程 ≤1 req/s）、`fetch_peers_yf.py`（价格/拆股/股息/财报日）、'
         '`build_peers_panels.py`（面板与本报告）。所有数字由 `build_peers_panels.py` 生成。**不含任何回测。**\n']
    usable = cov[cov['pct252_start'].notna()]
    missing = [t for t in PEERS if t not in set(usable['ticker'])]
    late = usable[pd.to_datetime(usable['pct252_start']) > pd.Timestamp(SIM_START)]
    same = usable[pd.to_datetime(usable['pct252_start']) <= pd.Timestamp(SIM_START)]
    ali = prog.get('aliases', {})
    L.append('## 对下游（C4 同业外推）有影响的事实\n')
    mr = cov.set_index('ticker')
    L.append('1. **可检验同业 = ' + str(len(usable)) + ' 只**。' +
             (('不可检验：' + '、'.join(f"{t}（volatility_history 仅 {mr.at[t, 'vh_first']} 起 {mr.at[t, 'vh_obs']} 个观测，"
                                       f"`iv30_pct_252obs` 从未可得；两表在 2020-01-06 与 2023-06-02 点查均无该代码，"
                                       f"前缀别名点查 {', '.join(sorted({x for v in ali.values() for x in v})) or '无'} 均非该公司）" for t in missing) +
               '，按预注册记为无数据、不替换。') if missing else '全部可检验。'))
    L.append('2. `iv30_pct_252obs` 起点：' + '、'.join(same['ticker']) + ' 与 INTC 相同（2020-02-05）；' +
             ('、'.join(f"{r.ticker} 晚至 {r.pct252_start}（volatility_history 自 {r.vh_first} 起）" for r in late.itertuples()) +
              '，这些名字的 H1 模拟窗口短于 INTC。' if len(late) else '无更晚者。'))
    f_hit = usable['exp60_hit'].median(); l_hit = usable['exp60_hit_last'].median()
    L.append(f'3. **预注册的"周首日"抽样有系统性缺陷**：供应商每个快照只存 2–4 个到期日（2020–22 恒为 3 个），周一最长到期常 < 48 日。'
             f'同业周首日 60 天（48–75 日）到期命中率中位数 {fmtp(f_hit, 0)}，周末日 {fmtp(l_hit, 0)}；INTC 全部链日按星期几同样如此（见按年表）。'
             '只用周首日会让约一半触发周无合约可卖，并且可卖的周一集中在月度到期周期的固定相位。为此**额外抓取每周最后一个交易日**'
             '（面板列 `sample`=week_last；DEVIATIONS 记录）。下游建议：主结果用预注册周首日；敏感性用"周首日可开则开，否则同周最后一日'
             '（当日信号、当日合约，无前视）"，下表 `h1_exec_days` vs `h1_exec_weeks_with_last`。')
    L.append(f"4. 流动性不是约束：选中的 x=10%/8% 合约 bid=0 比例全部 ≤ {fmtp(float(usable[['bid0_x10', 'bid0_x8']].max().max()), 1)}；"
             f"parity 现价与收盘偏离 >3% 的决策日 ≤ {fmtp(float(usable['spot_flag'].max()), 1)}；选中合约相对收盘的虚值度中位数 "
             f"{fmtp(float(usable['mny_close_med'].min()), 1)}–{fmtp(float(usable['mny_close_med'].max()), 1)}。")
    L.append('5. 行权判定用的收盘价：yfinance `auto_adjust=False` 的 Close 实际已做拆股调整（AVGO 2024-01-02 = 108.5，当时成交约 1085），'
             '`data/prices_close_peers_unadj.csv` 已按 `data/splits_peers.csv`（MCHP 2021-10 2:1、AVGO 2024-07 10:1、LRCX 2024-10 10:1、KLAC 2026-06 10:1）'
             '还原为成交时口径，与链上历史行权价同尺度。下游对这四只必须用该文件或 `strike_adj` 对复权价，不可把链行权价直接与复权价比较。\n')
    L.append('## 覆盖表\n')
    L.append('列：vh = volatility_history（去重后交易日观测）；decision_days = 2020-01 起周决策日；chain_nonempty_spot = 链非空且能 parity 反推现价的决策日；'
             'exp60_hit = 决策日中 [48,75] 日内有到期日的比例；x10_valid / x8_valid = 行权价在目标 ±3pt 内的比例；bid0 = 选中合约 bid=0 的比例；'
             'spot_flag = parity 现价与当日收盘差 >3% 的比例；prem_bid_med = x=10% 合约 bid/spot 中位数；'
             'exp60_hit_last = 同口径的周末日样本；sim_weeks / h1_trig_days / h1_exec_days = 2020-02-05→2026-09-25 内周首日数 / 其中 pct252≥80 / 且 x=10% 60 天合约存在且 bid>0；'
             'h1_exec_weeks_with_last = 加上"周首日不可开则用同周最后一日"后的可开仓周数（仅计数，未考虑持仓占用，不是交易笔数）。\n')
    c = cov.copy()
    for col in ['exp60_hit', 'exp60_hit_last', 'x10_valid', 'x8_valid', 'bid0_x10', 'bid0_x8', 'spot_flag']:
        c[col] = c[col].map(lambda v: fmtp(v, 1))
    c['prem_bid_med'] = c['prem_bid_med'].map(lambda v: fmtp(v, 2))
    c['mny_close_med'] = c['mny_close_med'].map(lambda v: fmtp(v, 1))
    c['hv30_mad'] = c['hv30_mad'].map(lambda v: '—' if not np.isfinite(v) else f'{v:.4f}')
    cols = ['ticker', 'vh_first', 'vh_obs', 'iv_missing', 'pct252_start', 'decision_days', 'chain_files', 'chain_nonempty_spot',
            'exp60_hit', 'exp60_hit_last', 'x10_valid', 'x8_valid', 'bid0_x10', 'bid0_x8', 'spot_flag', 'mny_close_med', 'prem_bid_med',
            'sim_weeks', 'h1_trig_days', 'h1_exec_days', 'h1_exec_weeks_with_last', 'hv30_mad']
    L.append(bs.md_table(c[cols]))
    L.append('\n`hv30_mad` = 供应商 hv30 与本地复权收盘 30 日已实现波动的中位绝对差，用于核对价格序列与日期映射（INTC 口径下为 0.0003）。\n')
    # 60 天到期命中率按年（含 INTC 同口径参照：B-1 面板 target=60，全部链日 / 仅周决策日）
    pr = prem[prem['sample'] == 'week_first'].drop_duplicates(['ticker', 'date']).assign(year=lambda d: d['date'].str[:4])
    hy = pr.groupby(['ticker', 'year'])['expiry'].agg(lambda s: s.notna().mean()).unstack()
    prl = prem[prem['sample'] == 'week_last'].drop_duplicates(['ticker', 'date']).assign(year=lambda d: d['date'].str[:4])
    hyl = prl.groupby(['ticker', 'year'])['expiry'].agg(lambda s: s.notna().mean()).unstack()
    hyl.index = [f'{t}(周末日)' for t in hyl.index]
    ip = pd.read_csv(ROOT / 'data' / 'options' / 'premium_panel_dolthub.csv', usecols=['ticker', 'date', 'target_dte', 'expiry'])
    ip = ip[(ip['ticker'] == 'INTC') & (ip['target_dte'] == 60) & (ip['date'] >= DECISION_START)].drop_duplicates('date')
    ip['year'] = ip['date'].str[:4]
    ip['wk'] = pd.to_datetime(ip['date']).dt.strftime('%G-%V')
    hy.loc['INTC(全部链日)'] = ip.groupby('year')['expiry'].agg(lambda s: s.notna().mean())
    hy.loc['INTC(周首日)'] = ip.drop_duplicates('wk').groupby('year')['expiry'].agg(lambda s: s.notna().mean())
    hy.loc['INTC(周末日)'] = ip.drop_duplicates('wk', keep='last').groupby('year')['expiry'].agg(lambda s: s.notna().mean())
    hy = pd.concat([hy.reindex([t for t in PEERS if t in hy.index] + ['INTC(全部链日)', 'INTC(周首日)', 'INTC(周末日)']),
                    hyl.reindex([f'{t}(周末日)' for t in PEERS if f'{t}(周末日)' in hyl.index])])
    hy.to_csv(OUT / 'C_peers_exp60_hit_by_year.csv')
    L.append('## 60 天（48–75 日）到期命中率，按年\n')
    L.append('命中失败 = 当日链上最长到期 < 48 日（供应商每个快照只存 2–4 个到期日，2020–22 恒为 3 个），不是行权价问题。周首日样本见上半部分，周末日样本见 `(周末日)` 行。INTC 行为同口径参照。\n')
    hh = hy.reset_index().rename(columns={'index': 'ticker'})
    L.append(bs.md_table(hh, {c: (lambda v: fmtp(v, 0)) for c in hh.columns if c != 'ticker'}))
    L.append('')
    if chk:
        L.append('## 存在性点查（原始 API 返回）\n')
        L.append('| 日期 | ' + ' | '.join(PEERS) + ' |')
        L.append('|---|' + '---|' * len(PEERS))
        for d, m in chk.items():
            L.append(f'| {d} (vh / chain 行数) | ' + ' | '.join(f"{int(m[t]['volatility_history'])} / {m[t]['option_chain_rows']}" for t in PEERS) + ' |')
        L.append('')
    L.append('## 文件\n')
    L.append('- `research/phaseB2/signals_peers.csv`：date,ticker,iv30,iv30_pct_252obs,iv30_pct_126obs,rv21,rv63,iv_over_rv21,iv_over_rv63,earnings_in_30d/60d,next/last_earnings_date,trig_*（全部 volatility_history 观测日，不只决策日）。')
    L.append('- `data/options/premium_panel_peers.csv`：决策日 × x∈{8,10}% × target 60；spot=parity 未复权现价，close_astraded=成交口径收盘，strike_adj=strike×(复权/成交口径)。')
    L.append('- `data/prices_close_peers.csv`（复权）、`prices_close_peers_unadj.csv`（成交口径）、`splits_peers.csv`、`dividends_peers.csv`（未复权每股股息）、`earnings_dates_peers.csv`（yfinance，与 INTC 同源）。')
    L.append('- 原始：`data/options/iv_history/raw/dolthub/volatility_history_<T>.csv`、`volatility_history_peers_raw.csv`、`option_chain/<T>/<戳>.csv`；进度 `peers_progress.json`。')
    (OUT / 'C_peers_data.md').write_text('\n'.join(L) + '\n')


if __name__ == '__main__':
    main()
