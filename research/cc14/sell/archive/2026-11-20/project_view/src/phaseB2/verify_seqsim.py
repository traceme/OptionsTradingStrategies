#!/usr/bin/env python3
"""
Phase B-2 / 任务 A 对抗性核查（2026-09-27 重写）：独立简化实现 + 边界与前视检查。

独立之处（不调用 seqsim 的选约、状态机、计息、股息、分解、bootstrap 代码；seqsim 只用来取"被核对的数"）
  * 价格/股息：自己用 yfinance（auto_adjust=False 的 Close + Dividends）拉取并缓存 data/aux/cache/verify_yf_INTC.csv，
    不读 data/aux/prices_unadj.csv / dividends.csv。
  * 期权链：直接读原始 DoltHub CSV；戳 → 最后一个 ≤ 戳的交易日（交易日历取自 yfinance），同日多戳取最早的非空文件；
    parity 现价自己实现（到期 ≥3 日且 ≥3 个双边 C/P 对的最近到期日，K + C_mid − P_mid 在 |C−P| 最小 3 个行权价上的中位数）。
  * 状态机：事件式，只算"已实现"净值（无未平仓 call 的日子 NAV = N·P + C，与盯市方法无关）；提前行权判定处才估 call 价
    （链上同合约 mid，否则 BS(iv30)）。
  * 财报过滤（H3）：自己实现"实时可知下一次财报"与按事件有效时刻（AMC=当日收盘后，BMO/DMH=当日收盘前）的窗口判定。
  * bootstrap：自己实现循环块抽样（不同随机种子），抽样单位 = 相邻两次开仓前一日之间的已实现 log W。
比较（写入 research/phaseB2/A_verify.csv）
  1. H1 / H1-R1 / H3 / H4 逐笔（开仓日、到期日、K、bid、是否/提前行权、结算日、买回日）完全一致；
  2. 全部"无未平仓 call"日（已实现部分）两条腿 NAV 逐日一致（相对误差 < 1e-9）；末日 NAV、累计超额一致；
  3. 未被行权且 N = H 的交易：Δ超额 = 权利金 − 期权费用 + 区间利息（独立实现内逐笔核对）；
     seqsim 分解：Σ分量 = 末日超额、每笔未行权交易 opt_mtm 合计 = 0；
  4. 信号无前视：iv30_pct_252obs 按定义（此前 252 个观测、严格小于当日的比例、<60 个为 NaN）全量复算；rv63 按截至 t 的复权收盘复算；
     knowable_next_earnings 用"截至 t 可得的信息"（已发生的财报 + 21 日内已公告的财报）截断输入后结果不变（全部工作日 + 5 个抽样日明细）；
  5. 边界：到期日为假日（合成：把到期日改成周六）、链缺失日不开仓、CASH_WAIT 跨样本末、除息日恰在到期日（合成）、股息暂停；
  6. 保留：拆股不变性（合成两次 10:1）、真实拆股未复权价跳变、持有腿 vs yfinance Adj Close。
用法：python3 -W ignore src/phaseB2/verify_seqsim.py
"""
from __future__ import annotations

import copy
import glob
import os
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
OUT = ROOT / 'research' / 'phaseB2'
AUX = ROOT / 'data' / 'aux'
CACHE = AUX / 'cache'
CHAIN_DIR = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub' / 'option_chain'
START, END = pd.Timestamp('2020-02-05'), pd.Timestamp('2026-09-25')
SH0 = 1360958 * 0.25
OPT_FEE, STK_FEE, SLIP, SPOT_TOL, X_TOL = 0.0075, 0.005, 0.0005, 0.03, 0.03
ANNOUNCE = 21


# ============================================================================ 独立数据层
def yf_prices(tk: str) -> pd.DataFrame:
    f = CACHE / f'verify_yf_{tk}.csv'
    if not f.exists():
        import yfinance as yf
        h = yf.Ticker(tk).history(start='2018-01-01', end='2026-09-27', auto_adjust=False, actions=True)
        h.index = h.index.tz_localize(None).normalize()
        CACHE.mkdir(parents=True, exist_ok=True)
        h[['Close', 'Adj Close', 'Dividends', 'Stock Splits']].to_csv(f, index_label='date')
    return pd.read_csv(f, parse_dates=['date']).set_index('date').sort_index()


class RawChain:
    def __init__(self, tk: str, cal: pd.DatetimeIndex):
        self.path = {}
        for p in sorted(glob.glob(str(CHAIN_DIR / tk / '*.csv'))):
            st = pd.Timestamp(os.path.basename(p)[:-4])
            pos = cal.searchsorted(st, side='right') - 1
            if pos < 0:
                continue
            d = cal[pos]
            if d in self.path:
                continue
            if os.path.getsize(p) == 0:
                continue
            ch = pd.read_csv(p)
            if ch.empty:
                continue
            self.path[d] = p
        self._c = {}

    def get(self, d):
        if d not in self._c:
            ch = pd.read_csv(self.path[d])
            for c in ('strike', 'bid', 'ask'):
                ch[c] = pd.to_numeric(ch[c], errors='coerce')
            ch['bid'] = ch['bid'].fillna(0.0)
            ch['ask'] = ch['ask'].fillna(0.0)
            ch['expiry'] = pd.to_datetime(ch['expiry'])
            self._c[d] = ch
        return self._c[d]

    def spot(self, d):
        ch = self.get(d)
        for e in sorted(ch['expiry'].unique()):
            if (pd.Timestamp(e) - d).days < 3:
                continue
            g = ch[(ch.expiry == e) & (ch.bid > 0) & (ch.ask > 0)].sort_values('strike')
            c = g[g.option_type == 'C'].drop_duplicates('strike').set_index('strike')
            p = g[g.option_type == 'P'].drop_duplicates('strike').set_index('strike')
            ks = c.index.intersection(p.index)
            if len(ks) < 3:
                continue
            cm = (c.loc[ks, 'bid'] + c.loc[ks, 'ask']) / 2
            pm = (p.loc[ks, 'bid'] + p.loc[ks, 'ask']) / 2
            gap = (cm - pm).abs().sort_index()
            k3 = gap.nsmallest(3).index
            s = float(np.median(np.asarray(k3, float) + cm[k3].values - pm[k3].values))
            if np.isfinite(s) and s > 0:
                return s
        return np.nan

    def mid(self, d, expiry, K):
        if d not in self.path:
            return None
        ch = self.get(d)
        r = ch[(ch.option_type == 'C') & (ch.expiry == expiry) & np.isclose(ch.strike, K)]
        if r.empty or not r['ask'].iloc[0] > 0:
            return None
        return 0.5 * (r['bid'].iloc[0] + r['ask'].iloc[0])


def bs(S, K, tau, s, r):
    if tau <= 0 or not s > 0:
        return max(S - K, 0.0)
    v = s * np.sqrt(tau)
    d1 = (np.log(S / K) + (r + 0.5 * s * s) * tau) / v
    return S * norm.cdf(d1) - K * np.exp(-r * tau) * norm.cdf(d1 - v)


def load_inputs(tk='INTC'):
    y = yf_prices(tk)
    cal = pd.DatetimeIndex(y.index)
    close = y['Close'].astype(float)
    divs = y.loc[y['Dividends'] > 0, 'Dividends'].astype(float).to_dict()
    rt = pd.read_csv(AUX / 'dtb3_daily.csv', parse_dates=['date']).set_index('date')['rate_pct'] / 100
    rate = rt.reindex(cal.union(rt.index)).ffill().reindex(cal).bfill()
    m = pd.read_csv(ROOT / 'data' / 'options' / 'iv_history' / 'iv30_daily_master.csv',
                    usecols=['date', 'ticker', 'iv30', 'iv30_adj'], parse_dates=['date'])
    m = m[m.ticker == tk].set_index('date').sort_index()
    iv = m['iv30_adj'].fillna(m['iv30']).dropna().reindex(cal).ffill().bfill()
    sig = pd.read_csv(ROOT / 'research' / 'phaseB' / 'signals_daily.csv', parse_dates=['date'])
    sig = sig[sig.ticker == tk].set_index('date').sort_index()
    e = pd.read_csv(ROOT / 'data' / 'earnings_dates.csv', parse_dates=['date'])
    e = e[e.ticker == tk].sort_values('date')
    chain = RawChain(tk, cal)
    return dict(cal=cal, close=close, divs=divs, rate=rate, iv=iv, sig=sig, E=list(zip(e['date'], e['timing'].str.upper())),
                chain=chain, adj=y['Adj Close'].astype(float))


# ============================================================================ 实时可知财报（独立实现）
def _effective_after(e_date, timing, t):
    """事件是否在 t 日 16:00 收盘之后才生效。"""
    return e_date > t or (e_date == t and timing == 'AMC')


def knowable_event(E, t):
    past = [(d, tm) for d, tm in E if not _effective_after(d, tm, t)]
    fut = [(d, tm) for d, tm in E if _effective_after(d, tm, t)]
    if fut and (fut[0][0] - t).days <= ANNOUNCE:
        return fut[0]
    if len(past) >= 4:
        est, tm = past[-4][0] + pd.Timedelta(days=364), past[-4][1]
        if est <= past[-1][0] + pd.Timedelta(days=45):
            est, tm = past[-1][0] + pd.Timedelta(days=91), past[-1][1]
    elif past:
        est, tm = past[-1][0] + pd.Timedelta(days=91), past[-1][1]
    else:
        return None
    return max(est, t + pd.Timedelta(days=ANNOUNCE + 1)), tm


def actual_event(E, t):
    fut = [(d, tm) for d, tm in E if _effective_after(d, tm, t)]
    return fut[0] if fut else None


def in_window(ev, t, exp_day):
    """事件生效时刻 ∈ (t 收盘, 到期交易日收盘]。"""
    if ev is None:
        return False
    d, tm = ev
    if tm == 'AMC':
        return t <= d < exp_day
    if tm in ('BMO', 'DMH'):
        return t < d <= exp_day
    return t <= d <= exp_day


# ============================================================================ 独立状态机
def run(inp, trig_col, th, x, target, lo, hi, rule, earn=None):
    cal, close, divs, rate, iv, sig, chain = (inp[k] for k in ('cal', 'close', 'divs', 'rate', 'iv', 'sig', 'chain'))
    trig = (sig[trig_col] >= th) & sig[trig_col].notna()
    days = cal[(cal >= START) & (cal <= END)]
    N = H = SH0
    C = 0.0
    state, call, wait = 'HOLD', None, None
    trades, rows = [], []
    interest_acc = 0.0
    for k, d in enumerate(days):
        P = float(close[d])
        if k:
            dp = days[k - 1]
            it = C * rate[dp] * (d - dp).days / 360.0
            C += it
            interest_acc += it
        q = divs.get(d)
        if q:
            bp = P * (1 + SLIP) + STK_FEE
            H += H * q / bp
            N += N * q / bp
        s0 = state
        if state == 'SHORT_CALL':
            K = call['K']
            early = False
            if d != call['exp_day']:
                j = cal.get_loc(d) + 1
                nd = cal[j] if j < len(cal) else None
                if nd is not None and nd in divs and P > K:
                    v = chain.mid(d, call['expiry'], K)
                    if v is None:
                        v = bs(P, K, (call['expiry'] - d).days / 365.0, float(iv[d]), float(rate[d]))
                    early = (v - (P - K)) < divs[nd]
            if d == call['exp_day'] or early:
                tr = trades[-1]
                if P >= K:
                    N -= call['n']
                    C += (K - STK_FEE) * call['n']
                    tr.update(settle=d, assigned=1, early=int(early))
                    if rule == 'R1':
                        N += C / (P * (1 + SLIP) + STK_FEE)
                        C = 0.0
                        state = 'HOLD'
                        tr.update(reentry=d)
                    else:
                        state, wait = 'CASH_WAIT', dict(K=K, day=d)
                else:
                    tr.update(settle=d, assigned=0, early=0)
                    state = 'HOLD'
                call = None
        elif state == 'CASH_WAIT' and d > wait['day'] and P <= wait['K']:
            N += C / (P * (1 + SLIP) + STK_FEE)
            C = 0.0
            state = 'HOLD'
            trades[-1].update(reentry=d)
        if s0 == 'HOLD' and state == 'HOLD' and d in chain.path and bool(trig.get(d, False)):
            ch = chain.get(d)
            spot = chain.spot(d)
            c = ch[ch.option_type == 'C'].copy()
            c['dte'] = (c.expiry - d).dt.days
            ex = c[(c.dte >= lo) & (c.dte <= hi)][['expiry', 'dte']].drop_duplicates()
            if np.isfinite(spot) and len(ex):
                ex = ex.assign(gap=(ex.dte - target).abs()).sort_values(['gap', 'dte'])
                e = ex.iloc[0]
                g = c[c.expiry == e.expiry].copy()
                g['kg'] = (g.strike - spot * (1 + x)).abs()
                r = g.sort_values(['kg', 'strike']).iloc[0]
                ok = (abs(r.strike / spot - 1 - x) <= X_TOL and r.bid > 0 and r.ask > 0 and abs(np.log(P / spot)) <= SPOT_TOL)
                pos = cal.searchsorted(e.expiry, side='right') - 1
                exp_day = cal[pos] if e.expiry <= cal[-1] else pd.Timestamp('2100-01-01')
                if ok and earn is not None:
                    ev = knowable_event(inp['E'], d) if earn == 'knowable' else actual_event(inp['E'], d)
                    ok = not in_window(ev, d, exp_day)
                if ok:
                    n = N
                    C += (r.bid - OPT_FEE) * n
                    call = dict(K=float(r.strike), expiry=e.expiry, exp_day=exp_day, n=n)
                    trades.append(dict(open=d, expiry=e.expiry, K=float(r.strike), bid=float(r.bid), n=n,
                                       assigned=np.nan, early=np.nan, settle=pd.NaT, reentry=pd.NaT,
                                       interest_before=interest_acc))
                    state = 'SHORT_CALL'
        U = 0.0
        if state == 'SHORT_CALL':      # 仅作记录（非已实现）：链 mid，否则 BS(iv30)
            v = chain.mid(d, call['expiry'], call['K'])
            U = call['n'] * (v if v is not None else bs(P, call['K'], (call['expiry'] - d).days / 365.0, float(iv[d]), float(rate[d])))
        rows.append(dict(date=d, state=state, N=N, C=C, H=H, P=P, nav_s=N * P + C - U, nav_h=H * P, U=U, interest_acc=interest_acc))
    return pd.DataFrame(rows), pd.DataFrame(trades)


def per_trade_logw(daily, trades):
    W = (daily['nav_s'] / daily['nav_h']).values
    dates = daily['date'].values
    s = np.searchsorted(dates, trades['open'].values.astype('datetime64[ns]'))
    w0 = np.r_[[W[i - 1] if i > 0 else 1.0 for i in s]]
    w1 = np.r_[w0[1:], W[-1]]
    return np.log(w1 / w0), s


def my_block_bootstrap(v, block=3, B=10000, seed=7):
    rng = np.random.default_rng(seed)
    n = len(v)
    nb = -(-n // block)
    cnt = 0
    for _ in range(B):
        idx = []
        for s in rng.integers(0, n, nb):
            idx.extend([(s + j) % n for j in range(block)])
        cnt += v[idx[:n]].sum() > 0
    return cnt / B


# ============================================================================ 主程序
def main():
    import seqsim as S
    inp = load_inputs('INTC')
    data = S.load_data('INTC')
    rows = []

    def add(check, reported, recomputed, ok):
        rows.append(dict(check=check, seqsim=reported, independent=recomputed, ok=bool(ok)))

    # ---- 0. 数据：本地未复权收盘/股息 vs 独立 yfinance
    loc = pd.Series(data.close, index=data.cal)
    yc = inp['close'].reindex(loc.index)
    add('INTC 未复权收盘：data/aux vs 独立 yfinance（最大绝对差）', float(np.nanmax(np.abs(loc - yc))), 0.0, np.nanmax(np.abs(loc - yc)) < 1e-4)
    dl = {k: v for k, v in data.divs.items() if k >= pd.Timestamp('2018-01-01')}
    add('INTC 股息（除息日, 金额）：data/aux vs yfinance 完全一致', len(dl), len(inp['divs']), dl == {k: v for k, v in inp['divs'].items()})
    last_div = max(inp['divs'])
    add('股息暂停：最后除息日（此后至 2026-09-25 无股息）', str(max(data.divs).date()), str(last_div.date()), max(data.divs) == last_div)

    specs = [('H1', S.Spec('H1'), ('iv30_pct_252obs', 80, 0.10, 60, 48, 75, 'R0', None)),
             ('H1-R1', S.Spec('H1-R1', rule='R1'), ('iv30_pct_252obs', 80, 0.10, 60, 48, 75, 'R1', None)),
             ('H3', S.Spec('H3', earnings_filter='knowable'), ('iv30_pct_252obs', 80, 0.10, 60, 48, 75, 'R0', 'knowable')),
             ('H4', S.Spec('H4', trigger='iv_over_rv63', threshold=1.2, x=0.10, target_dte=30, dte_lo=18, dte_hi=45),
              ('iv_over_rv63', 1.2, 0.10, 30, 18, 45, 'R0', None))]
    # 会计核对用"同一份价格"（data/aux 未复权收盘与股息）排除 yfinance float32 舍入（≈5e-7 美元）的干扰；
    # 另用独立 yfinance 价格再跑一遍，只作数据源独立性核对（容差 1e-6）。
    assert (pd.DatetimeIndex(inp['cal'][inp['cal'] >= data.cal[0]]) == data.cal[data.cal <= inp['cal'][-1]]).all(), '交易日历不一致'
    inp_loc = dict(inp, close=pd.Series(data.close, index=data.cal).reindex(inp['cal']), divs=dict(data.divs))
    detail = []
    for name, spec, args in specs:
        a = S.simulate('INTC', spec, data, S.Cfg())
        L, dA, sm = a['ledger'], a['daily'], a['summary']
        dB, tB = run(inp_loc, *args)
        dY, _ = run(inp, *args)
        cum_y = (dY['nav_s'].iloc[-1] - dY['nav_h'].iloc[-1]) / (SH0 * inp['close'][START]) * 100
        V0 = dA['nav_hold'].iloc[0]
        # 逐笔
        same = len(L) == len(tB)
        if same:
            same = (all(pd.Timestamp(u) == v for u, v in zip(L['open_date'], tB['open']))
                    and all(pd.Timestamp(u) == v for u, v in zip(L['expiry'], tB['expiry']))
                    and np.allclose(L['strike'], tB['K']) and np.allclose(L['bid'], tB['bid'])
                    and (L['assigned'].fillna(-1).values == tB['assigned'].fillna(-1).values).all()
                    and (L['early_ex'].fillna(0).values == tB['early'].fillna(0).values).all()
                    and all((pd.isna(u) and pd.isna(v)) or pd.Timestamp(u) == v for u, v in zip(L['settle_date'], tB['settle']))
                    and all((pd.isna(u) and pd.isna(v)) or pd.Timestamp(u) == v for u, v in zip(L['reentry_date'], tB['reentry'])))
        add(f'{name}: 逐笔 开仓日/到期日/K/bid/行权/提前行权/结算日/买回日 一致', f'{len(L)} 笔', f'{len(tB)} 笔', same)
        if not same:
            print(name, 'seqsim\n', L[['open_date', 'expiry', 'strike', 'bid', 'assigned', 'early_ex', 'settle_date', 'reentry_date']])
            print(name, 'indep\n', tB)
        # 已实现部分：无未平仓 call 的日子逐日净值
        m = dA[['date', 'nav_slice', 'nav_hold', 'state']].merge(dB[['date', 'nav_s', 'nav_h', 'state']], on='date', suffixes=('', '_b'))
        real = m[(m.state != 'SHORT_CALL') & (m.state_b != 'SHORT_CALL')]
        e_s = float((real.nav_slice / real.nav_s - 1).abs().max())
        e_h = float((m.nav_hold / m.nav_h - 1).abs().max())
        add(f'{name}: 已实现日（{len(real)} 天无未平仓 call）NAV_slice 最大相对差（同一价格）', e_s, 0.0, e_s < 1e-10)
        add(f'{name}: 全部 {len(m)} 天 NAV_hold 最大相对差（同一价格）', e_h, 0.0, e_h < 1e-10)
        cum_b = (dB['nav_s'].iloc[-1] - dB['nav_h'].iloc[-1]) / (SH0 * data.close[data.cal.get_loc(START)]) * 100
        add(f'{name}: 累计超额 % V0（末日，同一价格）', sm['cum_excess_pct'], cum_b, abs(sm['cum_excess_pct'] - cum_b) < 1e-8)
        add(f'{name}: 累计超额 % V0（末日，独立 yfinance 价格）', sm['cum_excess_pct'], cum_y, abs(sm['cum_excess_pct'] - cum_y) < 1e-4)
        sc_diff = float(((m.nav_slice - m.nav_s).abs() / V0)[(m.state == 'SHORT_CALL')].max()) if (m.state == 'SHORT_CALL').any() else 0.0
        rows.append(dict(check=f'{name}: 持有 short call 日 NAV_slice 差 / V0（两边盯市实现不同，仅信息）', seqsim=sc_diff, independent=0.0, ok=True))
        # bootstrap（独立代码、不同种子）
        if len(tB):
            lw, starts = per_trade_logw(dB, tB)
            pb = my_block_bootstrap(lw)
            add(f'{name}: 交易块 bootstrap P(Σlog W>0)（独立实现，种子不同；MC 标准误≈0.005）', sm['p_boot_pos'], pb,
                abs(sm['p_boot_pos'] - pb) < 0.02)
            add(f'{name}: 每笔 log W（已实现区间端点）与 ledger 一致', float(L['log_w'].sum()), float(lw.sum()),
                len(lw) == len(L) and np.allclose(lw, L['log_w'].values, atol=1e-9))
        # 未被行权且 N = H 的交易：Δ超额 = 权利金 − 期权费 + 区间利息
        if name in ('H1', 'H1-R1') and len(tB):
            ex = (dB['nav_s'] - dB['nav_h']).values
            ia = dB['interest_acc'].values
            nh_eq = np.isclose(dB['N'], dB['H'], rtol=1e-12)
            n_chk, max_err = 0, 0.0
            for j, t in tB.iterrows():
                s = starts[j]
                e = starts[j + 1] - 1 if j + 1 < len(tB) else len(dB) - 1
                if t['assigned'] == 0 and nh_eq[s - 1] and nh_eq[e]:
                    x0 = ex[s - 1]
                    lhs = ex[e] - x0
                    rhs = (t['bid'] - OPT_FEE) * t['n'] + (ia[e] - ia[s - 1])
                    max_err = max(max_err, abs(lhs - rhs) / V0)
                    n_chk += 1
                    detail.append(dict(spec=name, open=t['open'].date(), d_excess_pctV0=100 * lhs / V0,
                                       premium_net_pctV0=100 * (t['bid'] - OPT_FEE) * t['n'] / V0,
                                       interest_pctV0=100 * (ia[e] - ia[s - 1]) / V0))
            add(f'{name}: 未行权且 N=H 的 {n_chk} 笔：Δ超额 = 权利金 − 期权费 + 利息（最大误差 / V0）', 0.0, max_err, max_err < 1e-12)
        # seqsim 分解
        tot = float(dA[S.COMPONENTS].sum().sum())
        add(f'{name}: seqsim Σ八分量 = 末日超额（% V0）', 100 * tot / V0, 100 * dA['excess'].iloc[-1] / V0, abs(tot - dA['excess'].iloc[-1]) / V0 < 1e-9)
        closed_unas = L[(L['assigned'] == 0)]
        add(f'{name}: 已结束未行权交易的 opt_mtm 区间合计 = 0（最大 / V0）', float(closed_unas['pnl_opt_mtm'].abs().max() / V0) if len(closed_unas) else 0.0,
            0.0, (closed_unas['pnl_opt_mtm'].abs().max() / V0 if len(closed_unas) else 0) < 1e-12)
    pd.DataFrame(detail).to_csv(OUT / 'A_verify_unassigned_trades.csv', index=False, float_format='%.6f')

    # ---- 3b. 手工逐笔追踪（原始链 CSV + 独立 yfinance 收盘）：H1 的提前行权 ×2、到期行权 + R0 买回、到期行权未买回
    L1s = S.simulate('INTC', S.Spec('H1'), data, S.Cfg())['ledger']
    yc_all = inp['close']
    trace = []
    for od in ('2020-12-21', '2022-12-23', '2023-09-27', '2026-03-06'):
        od = pd.Timestamp(od)
        led = L1s[L1s['open_date'] == od].iloc[0]
        ch = inp_loc['chain'].get(od)
        stamp = os.path.basename(inp_loc['chain'].path[od])[:-4]
        spot = inp_loc['chain'].spot(od)
        c = ch[(ch.option_type == 'C')].copy()
        c['dte'] = (c.expiry - od).dt.days
        ex = c[(c.dte >= 48) & (c.dte <= 75)][['expiry', 'dte']].drop_duplicates().assign(gap=lambda z: (z.dte - 60).abs()).sort_values(['gap', 'dte']).iloc[0]
        g = c[c.expiry == ex.expiry].assign(kg=lambda z: (z.strike - spot * 1.1).abs()).sort_values(['kg', 'strike']).iloc[0]
        cal = inp['cal']
        exp_day = cal[cal.searchsorted(ex.expiry, side='right') - 1]
        # 结算：到期前每个"次日除息"的交易日检查提前行权
        settle, early, tv, mid_s, nd_div = exp_day, 0, np.nan, np.nan, np.nan
        for dd in cal[(cal > od) & (cal < exp_day)]:
            nd = cal[cal.get_loc(dd) + 1]
            if nd in inp['divs'] and yc_all[dd] > g.strike:
                mid = inp_loc['chain'].mid(dd, ex.expiry, g.strike)
                if mid is not None and mid - (yc_all[dd] - g.strike) < inp['divs'][nd]:
                    settle, early, tv, mid_s, nd_div = dd, 1, mid - (yc_all[dd] - g.strike), mid, inp['divs'][nd]
                    break
        assigned = int(yc_all[settle] >= g.strike)
        after = yc_all[(yc_all.index > settle) & (yc_all.index <= END)]
        hit = after[after <= g.strike]
        re_d = hit.index[0] if assigned and len(hit) else None
        row = dict(open_date=str(od.date()), stamp=stamp, spot=spot, expiry=str(ex.expiry.date()), K=float(g.strike), bid=float(g.bid), ask=float(g.ask),
                   settle_date=str(settle.date()), close_settle=float(yc_all[settle]), assigned=assigned, early_ex=early, next_div=nd_div,
                   mid_settle=mid_s, tv_settle=tv, reentry_date=str(re_d.date()) if re_d is not None else None,
                   reentry_close=float(yc_all[re_d]) if re_d is not None else np.nan,
                   wait_days=int(cal.get_loc(re_d) - cal.get_loc(settle)) if re_d is not None else int(cal.get_loc(END) - cal.get_loc(settle)),
                   min_close_after=float(after.min()) if len(after) else np.nan)
        row['match_ledger'] = bool(row['K'] == led['strike'] and abs(row['bid'] - led['bid']) < 1e-9 and pd.Timestamp(row['expiry']) == led['expiry']
                                   and pd.Timestamp(row['settle_date']) == led['settle_date'] and row['assigned'] == led['assigned']
                                   and row['early_ex'] == led['early_ex']
                                   and ((re_d is None and pd.isna(led['reentry_date'])) or (re_d is not None and re_d == led['reentry_date'])))
        trace.append(row)
    trace = pd.DataFrame(trace)
    trace.to_csv(OUT / 'A_verify_trace.csv', index=False, float_format='%.4f')
    add('手工逐笔（H1：2020-12-21 / 2022-12-23 提前行权、2023-09-27 行权+R0 买回、2026-03-06 行权未买回）：原始链 + yfinance 与 ledger 一致',
        4, int(trace['match_ledger'].sum()), trace['match_ledger'].all())

    # ---- 4. 信号无前视
    sig = inp['sig']
    iv = sig['iv30'].values
    pct = np.full(len(iv), np.nan)
    for i in range(len(iv)):
        prev = iv[max(0, i - 252):i]
        prev = prev[np.isfinite(prev)]
        if len(prev) >= 60 and np.isfinite(iv[i]):
            pct[i] = 100 * (prev < iv[i]).mean()
    both = np.isfinite(pct) | sig['iv30_pct_252obs'].notna().values
    dmax = float(np.nanmax(np.abs(pct[both] - sig['iv30_pct_252obs'].values[both])))
    nan_mis = int((np.isfinite(pct) != sig['iv30_pct_252obs'].notna().values).sum())
    add('iv30_pct_252obs 全量复算（此前 252 观测、不含当日；最大差 / NaN 位置不一致数）', dmax, nan_mis, dmax < 1e-3 and nan_mis == 0)
    pc = pd.read_csv(ROOT / 'data' / 'prices_close.csv', parse_dates=['date']).set_index('date')['INTC'].dropna()
    rv = np.log(pc).diff().rolling(63).std() * np.sqrt(252)
    rvs = rv.reindex(sig.index)
    ok_rv = (rvs / sig['rv63'] - 1).abs()
    add('rv63 截至 t 复算（复权收盘 63 日 std×√252；最大相对差）', float(ok_rv.max()), 0.0, ok_rv.max() < 1e-4)
    # knowable：用截至 t 可得的信息（已生效的财报 + 21 日内已公告的下一次）截断输入，结果应不变
    E_all = inp['E']
    Earr = S.load_earnings('INTC')
    Tarr = S.load_earnings_timing('INTC')
    bad, n_days, samples = 0, 0, []
    samp = {pd.Timestamp(s) for s in ('2020-03-02', '2021-06-15', '2023-01-10', '2024-10-15', '2026-04-08')}
    for d in pd.bdate_range('2020-01-01', '2026-09-25'):
        full = S.knowable_next_earnings('INTC', d, Earr, timing=Tarr)
        keep = np.array([not _effective_after(pd.Timestamp(e), tm, d) or (pd.Timestamp(e) - d).days <= ANNOUNCE
                         for e, tm in zip(Earr, Tarr)])
        cens = S.knowable_next_earnings('INTC', d, Earr[keep], timing=Tarr[keep])
        mine = knowable_event(E_all, d)
        f_date = pd.Timestamp(full[0]) if full[0] is not None else None
        same_c = (full[0] == cens[0]) if (full[0] is not None and cens[0] is not None) else (full[0] is None and cens[0] is None)
        same_m = mine is not None and f_date == mine[0]
        bad += int(not (same_c and same_m))
        n_days += 1
        if d in samp:
            nxt = actual_event(E_all, d)
            samples.append(f'{d.date()}→{f_date.date() if f_date is not None else None}({full[1]};实际 {nxt[0].date()})')
    add(f'knowable_next_earnings：{n_days} 个工作日 全信息 vs 截至 t 可得信息 vs 独立实现 不一致天数；抽样 ' + '；'.join(samples), bad, 0, bad == 0)

    # ---- 5. 边界
    # (a) 链缺失日不开仓、盯市用 BS
    dH1 = S.simulate('INTC', S.Spec('H1'), data, S.Cfg())
    L1, d1 = dH1['ledger'], dH1['daily']
    chain_days = set(data.chain.dates)
    in_s = [d for d in d1['date'] if START <= d <= END]
    n_miss = sum(1 for d in in_s if d not in chain_days)
    opened_off = int((~L1['open_date'].isin(chain_days)).sum())
    mm_off = d1[(~d1['date'].isin(chain_days)) & (d1['state'] == 'SHORT_CALL')]['mtm_method'].value_counts().to_dict()
    add(f'链缺失日：样本内 {n_miss}/{len(in_s)} 个交易日无链；在无链日开仓笔数；无链日持仓盯市方法 {mm_off}', opened_off, 0,
        opened_off == 0 and set(mm_off) <= {'bs_iv30', 'bs_iv30_ffill', 'settle', 'early_ex'})
    # (b) 到期日为假日（合成）：把 H1 所用到期日全部改成次日（周六），exp_trading 应仍为周五，结果不变
    ch2 = copy.copy(data.chain)
    ch2.calls = data.chain.calls.copy()
    used = set(L1['expiry'])
    msk = ch2.calls['expiry'].isin(used)
    ch2.calls.loc[msk, 'expiry'] = ch2.calls.loc[msk, 'expiry'] + pd.Timedelta(days=1)
    ch2._index()
    alt = S.simulate('INTC', S.Spec('H1'), replace(data, chain=ch2), S.Cfg())
    La = alt['ledger']
    same_trades = len(La) == len(L1) and (La['open_date'].values == L1['open_date'].values).all()
    same_exp = same_trades and (pd.to_datetime(La['exp_trading']).values == pd.to_datetime(L1['exp_trading']).values).all()
    add('到期日为假日（合成：H1 所用 22 个到期日各 +1 天到周六）：逐笔开仓日、到期交易日、累计超额不变',
        dH1['summary']['cum_excess_pct'], alt['summary']['cum_excess_pct'],
        same_exp and abs(dH1['summary']['cum_excess_pct'] - alt['summary']['cum_excess_pct']) < 1e-6)
    # (c) CASH_WAIT 跨样本末：末日 NAV_slice = 残余股×P + 现金（被行权所得 + 此前现金 + 利息），且无未平仓 call
    last = d1.iloc[-1]
    Lw = L1[L1['wait_censored'] == 1]
    ok_c = (last['state'] == 'CASH_WAIT' and last['call_mtm'] == 0 and abs(last['nav_slice'] - (last['shares'] * loc.iloc[-1] + last['cash'])) < 1e-6
            and len(Lw) == 1)
    add('CASH_WAIT 跨样本末：H1 末日状态、残余股×P+现金 = NAV_slice、未结束等待计为截尾', f"{last['state']} 等待 {int(Lw['cash_wait_days'].iloc[0]) if len(Lw) else 0} 日",
        f"残余股 {last['shares']:.4f}，现金 {last['cash']:.0f}", ok_c)
    # (d) 除息日恰在到期日（合成）：给 H1 第 14 笔（2024-04-12 开、2024-05-31 到期、未行权）加 2024-05-31 除息 0.125；
    #     两种实现都应：前一日不提前行权（价外），到期日两条腿按全部股数再投资，call 到期作废；两边末日超额一致
    fake = pd.Timestamp('2024-05-31')
    data_d = replace(data, divs={**data.divs, fake: 0.125})
    sd = S.simulate('INTC', S.Spec('H1'), data_d, S.Cfg())
    inp_d = dict(inp_loc, divs={**inp_loc['divs'], fake: 0.125})
    dBd, tBd = run(inp_d, 'iv30_pct_252obs', 80, 0.10, 60, 48, 75, 'R0', None)
    cum_d = (dBd['nav_s'].iloc[-1] - dBd['nav_h'].iloc[-1]) / (SH0 * data.close[data.cal.get_loc(START)]) * 100
    row = sd['daily'].set_index('date').loc[fake]
    ok_d = (abs(sd['summary']['cum_excess_pct'] - cum_d) < 1e-8 and row['state'] == 'HOLD'
            and sd['ledger'].set_index('open_date').loc[pd.Timestamp('2024-04-12'), 'assigned'] == 0)
    add('除息日恰在到期日（合成 2024-05-31 除息 0.125）：到期作废、两条腿全股数再投资，两实现累计超额一致', sd['summary']['cum_excess_pct'], cum_d, ok_d)

    # ---- 6. 保留检查
    y = inp['adj']
    tr = y[END] / y[START]
    hold = dH1['summary']['nav_hold_T_pct'] / 100
    add('持有腿总回报 vs yfinance Adj Close（差 = 再投资成本 + 复权公式差）', hold, float(tr), abs(hold / tr - 1) < 0.01)
    cfg0 = S.Cfg(opt_fee=0.0, stk_fee=0.0)
    base = S.simulate('INTC', S.Spec('H1'), data, cfg0)['summary']
    sp = {pd.Timestamp('2023-10-16'): 10.0, pd.Timestamp('2024-01-16'): 10.0}
    fac = np.ones(len(data.cal))
    for dd, r in sp.items():
        fac[data.cal >= dd] *= r
    ch = copy.copy(data.chain)
    ch.calls = data.chain.calls.copy()
    ch.spot = data.chain.spot.copy()
    fc = pd.Series(fac, index=data.cal)
    f_calls = fc.reindex(ch.calls['date']).values
    for c in ('strike', 'bid', 'ask'):
        ch.calls[c] = ch.calls[c].values / f_calls
    ch.spot['spot'] = ch.spot['spot'].values / fc.reindex(ch.spot.index).values
    ch._index()
    divs = {dd: v / fc[dd] for dd, v in data.divs.items()}
    a2 = S.simulate('INTC', S.Spec('H1'), replace(data, close=data.close / fac, divs=divs, splits=sp, chain=ch), cfg0)['summary']
    add('拆股不变性（H1，0 费用，合成两次 10:1：一次持有 short call 中、一次 R0 等待中）：累计超额相同', base['cum_excess_pct'],
        a2['cum_excess_pct'], abs(base['cum_excess_pct'] - a2['cum_excess_pct']) < 1e-6 and base['n_trades'] == a2['n_trades'])
    px = pd.read_csv(AUX / 'prices_unadj.csv', parse_dates=['date'])
    spl = pd.read_csv(AUX / 'splits.csv', parse_dates=['date'])
    for _, r in spl.iterrows():
        g = px[px.ticker == r.ticker].set_index('date')['close_raw']
        i = g.index.get_loc(r.date)
        jump = g.iloc[i - 1] / g.iloc[i]
        add(f'{r.ticker} {r.date.date()} 拆股 {r.ratio:g}:1 — 未复权收盘前一日/当日', r.ratio, round(float(jump), 3), abs(np.log(jump / r.ratio)) < 0.15)

    out = pd.DataFrame(rows)
    out.to_csv(OUT / 'A_verify.csv', index=False)
    pd.set_option('display.width', 250)
    pd.set_option('display.max_colwidth', 140)
    print(out.to_string())
    print('\n通过', int(out.ok.sum()), '/', len(out))
    # ---- 状态（OPT-05）：不一致即非零退出
    sys.path.insert(0, str(ROOT / 'src'))
    import verify_status as VS
    fails = [f"{r.check}: seqsim={r.seqsim} independent={r.independent}" for r in out.itertuples() if not bool(r.ok)]
    return VS.finish(OUT, 'verify_seqsim', len(out), fails,
                     '范围：B-2 顺序模拟器 seqsim 的独立简化实现（逐笔账本、已实现 NAV、分解恒等式、信号无前视、边界与拆股不变性）。',
                     outputs=[OUT / 'A_verify.csv', OUT / 'A_verify_trace.csv', OUT / 'A_verify_unassigned_trades.csv'])


if __name__ == '__main__':
    sys.exit(main())
