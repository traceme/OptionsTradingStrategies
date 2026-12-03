#!/usr/bin/env python3
"""
Phase B-2 通用顺序执行模拟器（预注册 research/phaseB2/PREREGISTRATION.md §3 的状态机）。

    data = load_data('INTC')                      # 价格/股息/拆股/利率/iv30/信号/期权链缓存/财报日
    spec = Spec('H1', trigger='iv30_pct_252obs', threshold=80, x=0.10, target_dte=60, dte_lo=48, dte_hi=75, rule='R0')
    res  = simulate('INTC', spec, data, Cfg())    # -> dict(daily=DataFrame, ledger=DataFrame, summary=dict)

执行规则（逐条对应预注册 §3）
  * slice 与持有不动基准同一初始股数（cfg.shares0，默认 = 13F INTC 股数 × 25%）、同一初始价值；状态机
    HOLD → SHORT_CALL → 到期：未行权 → HOLD；被行权按 K 卖出 → R1：当日收盘用全部现金买回 → HOLD；
    R0：CASH_WAIT，到期日之后首个未复权收盘 ≤ K 的交易日用全部现金买回 → HOLD。
  * 同一时间最多一张 call（覆盖开仓当日 slice 全部股数，允许非整数张）。只在"当日开盘前状态 = HOLD"、当日有 DoltHub 链、
    信号可得且触发、选到合格合约时开仓；回到 HOLD 的当天不再开仓（最早次一交易日）。
  * 合约：到期日 = 链中 dte ∈ [dte_lo, dte_hi] 且 |dte − target| 最小；行权价 = 该到期日 call 中最接近 spot×(1+x)、
    且 |K/spot − 1 − x| ≤ x_tol；spot = parity 反推现价（build_premium_panel.robust_spot）。要求 bid>0 且 ask>0，
    且 |log(未复权收盘/spot)| ≤ cfg.spot_tol（快照与收盘一致性，实时可知）。
  * 成交：按当日 bid 卖出；期权费用 cfg.opt_fee 美元/股（开仓）；股票买入价 = 收盘×(1+slip) + stk_fee/股；
    被行权按 K 卖出、收 stk_fee/股佣金（无滑点，价格由合约锁定）。
  * 行权判定：到期交易日（≤ expiry 的最后交易日）未复权收盘 ≥ K。
  * 提前行权：除息日前一交易日，若收盘 > K 且 call 时间价值（链 mid，否则 BS(iv30)）− (S − K) < 次日股息，当日按 K 被行权。
  * 股息：两条腿都在除息日按收盘×(1+slip)+fee 再投资；slice 在 CASH_WAIT 时只有残余股（开仓后股息再投资形成）收股息。
  * 拆股：拆股日 N、H、合约股数 ×ratio，K ÷ratio（开仓合约与 R0 等待阈值同步）。
  * 现金按 DTB3（act/360，前一交易日利率 × 日历日）计息；来源见 data/aux/dtb3_daily.csv 的 source 列。
  * 逐日盯市：链上同到期同行权价有报价（ask>0）→ mid；否则 BS(S=未复权收盘, K, τ=日历日/365, σ=当日 iv30, r=DTB3, q=0)。
    样本末未平仓头寸按盯市计入，不截尾。
  * 财报过滤（H3）：(t, expiry] 按事件生效时刻解释——开仓在 t 日收盘，到期判定在到期交易日收盘；AMC 财报在当日收盘后生效
    （t 日 AMC 算窗口内、到期日 AMC 不算），BMO/DMH 在当日收盘前生效（DEVIATIONS A-D14）。实时可知日期见 knowable_next_earnings。

超额分解（美元，逐日，恒等式 Σ分量 = Δ超额 每日断言）
  premium      开仓收到的 bid 权利金
  cap_loss     被行权/提前行权：−(收盘 − K)×合约股数
  opt_mtm      未平仓 short call 盯市变动（开仓日 −U_open，存续期 −ΔU，结算日 +U_prev；全期合计 = −末日未平仓 U）
  r0_rebuy     CASH_WAIT 期间 −已卖出股数×ΔP（= 卖出股数×(到期收盘 − 买回价)，未买回则到末日）
  carry        (N + 等待中已卖出股数 − H)×ΔP：此前累积超额在买回后变成持股差，随股价变动的部分
  interest     现金利息
  div_diff     (N − H)×每股股息（等待期未收股息为负）
  costs        期权费用、行权佣金、买回滑点与佣金、两条腿股息再投资成本之差
"""
from __future__ import annotations

import glob
import os
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'src' / 'phaseB'))
from data_providers.dolthub_provider import to_trading_date  # noqa: E402
from build_premium_panel import robust_spot  # noqa: E402

AUX = ROOT / 'data' / 'aux'
CACHE = AUX / 'cache'
CHAIN_DIR = ROOT / 'data' / 'options' / 'iv_history' / 'raw' / 'dolthub' / 'option_chain'
SIGNALS = ROOT / 'research' / 'phaseB' / 'signals_daily.csv'
IV_MASTER = ROOT / 'data' / 'options' / 'iv_history' / 'iv30_daily_master.csv'
COMPONENTS = ['premium', 'cap_loss', 'opt_mtm', 'r0_rebuy', 'carry', 'interest', 'div_diff', 'costs']
COMP_CN = {'premium': '权利金', 'cap_loss': '封顶损失', 'opt_mtm': '未平仓盯市变动', 'r0_rebuy': 'R0 回落买回',
           'carry': '累积超额持股随价', 'interest': '利息', 'div_diff': '股息差', 'costs': '成本'}


# ================================================================================================ 配置
@dataclass
class Spec:
    name: str
    trigger: str | Callable | pd.Series = 'iv30_pct_252obs'   # 信号列名 / f(signals)->bool Series / bool Series(index=date)
    threshold: float | None = 80.0
    op: str = '>='
    x: float = 0.10
    target_dte: int = 60
    dte_lo: int = 48
    dte_hi: int = 75
    rule: str = 'R0'                     # 'R0' | 'R1'
    earnings_filter: str | None = None   # None | 'knowable'（实时可知） | 'actual'（事后实际，仅诊断）
    earnings_timing: bool = True         # True：窗口按事件生效时刻（AMC=当日收盘后）判定；False：只按日期 (t, expiry]（旧口径，仅诊断）
    decision_days: str | pd.DatetimeIndex | None = None   # None=全部链日 | 'weekly_first' | 显式日期集合
    x_tol: float = 0.03


@dataclass
class Cfg:
    start: str = '2020-02-05'
    end: str = '2026-09-25'
    shares0: float = 1360958 * 0.25      # 13F（2026-06-30）INTC 股数 × 25%；结果以占初始 slice 价值 % 报告，与规模无关
    opt_fee: float = 0.0075              # 美元/股（期权佣金与费用）
    stk_fee: float = 0.005               # 美元/股（股票）
    slip: float = 0.0005                 # 5 bp
    spot_tol: float = 0.03               # |log(未复权收盘/parity spot)| 上限
    check_identity: bool = True
    reinvest_premium: bool = False       # 仅诊断（非预注册）：开仓当日把净权利金按收盘买成股票，隔离"权利金留作现金"的择时效应
    same_day_reopen: bool = False        # 仅敏感性（A-D4 的反面）：回到 HOLD 的当天允许再开仓


# ================================================================================================ 数据
class ChainCache:
    """一个标的的 DoltHub 链：每个交易日（同日多戳取最早戳，与 B-1 一致）的 parity 现价与 call 报价。"""

    def __init__(self, ticker: str, rebuild: bool = False):
        self.ticker = ticker
        CACHE.mkdir(parents=True, exist_ok=True)
        fc, fs = CACHE / f'chain_calls_{ticker}.parquet', CACHE / f'chain_spot_{ticker}.csv'
        files = sorted(glob.glob(str(CHAIN_DIR / ticker / '*.csv')))
        sig = f'{len(files)}:{os.path.basename(files[-1]) if files else ""}'
        if not rebuild and fc.exists() and fs.exists():
            spot = pd.read_csv(fs, parse_dates=['date'])
            if len(spot) and spot['sig'].iloc[0] == sig:
                self.spot = spot.set_index('date')
                self.calls = pd.read_parquet(fc)
                self._index()
                return
        rows, calls = [], []
        mapped = sorted(((to_trading_date(os.path.basename(f)[:-4]), os.path.basename(f)[:-4], f) for f in files))
        seen = set()
        for tdate, stamp, path in mapped:
            if tdate in seen:
                continue
            try:
                ch = pd.read_csv(path)
            except pd.errors.EmptyDataError:
                continue
            if ch.empty:
                continue
            seen.add(tdate)
            for c in ('strike', 'bid', 'ask', 'implied_volatility', 'delta'):
                ch[c] = pd.to_numeric(ch[c], errors='coerce')
            ts = pd.Timestamp(tdate)
            s, se = robust_spot(ch, ts)
            rows.append(dict(date=ts, stamp=stamp, spot=s, spot_expiry=se))
            cc = ch[ch['option_type'] == 'C'][['expiry', 'strike', 'bid', 'ask', 'implied_volatility']].copy()
            cc['date'] = ts
            calls.append(cc)
        self.spot = pd.DataFrame(rows).set_index('date')
        self.spot['sig'] = sig
        self.calls = pd.concat(calls, ignore_index=True)
        self.calls['expiry'] = pd.to_datetime(self.calls['expiry'])
        self.calls['bid'] = self.calls['bid'].fillna(0.0)
        self.calls['ask'] = self.calls['ask'].fillna(0.0)
        self.spot.reset_index().to_csv(fs, index=False, date_format='%Y-%m-%d')
        self.calls.to_parquet(fc, index=False)
        self._index()

    def _index(self):
        c = self.calls
        self.calls['k3'] = np.round(c['strike'].astype(float), 3)
        self._quote = {(d, e, k): (b, a) for d, e, k, b, a in
                       zip(c['date'].values.astype('datetime64[D]'), c['expiry'].values.astype('datetime64[D]'),
                           c['k3'].values, c['bid'].values, c['ask'].values)}
        self.dates = pd.DatetimeIndex(self.spot.index)
        self._cand = {}

    def quote(self, date, expiry, strike):
        """(bid, ask) 或 None。"""
        return self._quote.get((np.datetime64(date, 'D'), np.datetime64(expiry, 'D'), round(float(strike), 3)))

    def candidates(self, target: int, lo: int, hi: int, x: float, tol: float) -> pd.DataFrame:
        """每个链日按预注册规则选出的合约（index=date）：expiry, dte, strike, bid, ask, iv, spot, valid。"""
        key = (target, lo, hi, round(x, 6), round(tol, 6))
        if key in self._cand:
            return self._cand[key]
        c = self.calls.merge(self.spot[['spot']], left_on='date', right_index=True)
        c = c[np.isfinite(c['spot'])].copy()
        c['dte'] = (c['expiry'] - c['date']).dt.days
        ex = c[['date', 'expiry', 'dte']].drop_duplicates()
        ex = ex[(ex['dte'] >= lo) & (ex['dte'] <= hi)].copy()
        ex['gap'] = (ex['dte'] - target).abs()
        ex = ex.sort_values(['date', 'gap', 'dte']).drop_duplicates('date')      # |dte−target| 最小（并列取较短）
        cc = c.merge(ex[['date', 'expiry']], on=['date', 'expiry'])
        cc['kt'] = cc['spot'] * (1 + x)
        cc['kgap'] = (cc['strike'] - cc['kt']).abs()
        cc = cc.sort_values(['date', 'kgap', 'strike']).drop_duplicates('date')
        cc['moneyness'] = cc['strike'] / cc['spot'] - 1
        cc['valid'] = ((cc['moneyness'] - x).abs() <= tol) & (cc['bid'] > 0) & (cc['ask'] > 0)
        out = cc.set_index('date')[['expiry', 'dte', 'strike', 'bid', 'ask', 'implied_volatility', 'spot', 'moneyness', 'valid']]
        self._cand[key] = out
        return out


@dataclass
class SimData:
    ticker: str
    cal: pd.DatetimeIndex
    close: np.ndarray                 # 未复权（as-traded）收盘
    divs: dict                        # Timestamp -> 每股股息（as-traded）
    splits: dict                      # Timestamp -> ratio
    rate: np.ndarray                  # 小数，按 cal 对齐、前值填充
    rate_source: str
    iv30: np.ndarray                  # 小数，按 cal 对齐、前值填充
    iv30_src: np.ndarray              # 当日 iv30 来源类别（'ffill' 表示前值）
    signals: pd.DataFrame             # index=date（链日）
    chain: ChainCache
    earnings: np.ndarray              # datetime64[D] 升序（已发生的实际日 + 未来已排期/估计日）
    earnings_timing: np.ndarray | None = None   # 与 earnings 对齐的 'AMC' / 'BMO' / 'DMH' / ''
    extra: dict = field(default_factory=dict)


def _earnings_frame(ticker: str) -> pd.DataFrame:
    e = pd.read_csv(ROOT / 'data' / 'earnings_dates.csv', parse_dates=['date'])
    e = e[e.ticker == ticker]
    if e.empty and (AUX / 'earnings_dates_peers.csv').exists():
        e = pd.read_csv(AUX / 'earnings_dates_peers.csv', parse_dates=['date'])
        e = e[e.ticker == ticker]
    e = e.sort_values('date', kind='mergesort')
    tm = e['timing'].fillna('').astype(str).str.upper() if 'timing' in e.columns else pd.Series('', index=e.index)
    return pd.DataFrame({'date': e['date'].values.astype('datetime64[D]'), 'timing': tm.values})


def load_earnings(ticker: str) -> np.ndarray:
    return _earnings_frame(ticker)['date'].values.astype('datetime64[D]')


def load_earnings_timing(ticker: str) -> np.ndarray:
    return _earnings_frame(ticker)['timing'].values.astype(object)


def _ahead(E: np.ndarray, T: np.ndarray | None, t64) -> np.ndarray:
    """t 日 16:00 收盘时事件是否仍在前方：日期 > t，或日期 = t 且 AMC（收盘后公布）。"""
    a = E > t64
    if T is not None:
        a = a | ((E == t64) & (np.asarray(T, dtype=object) == 'AMC'))
    return a


def event_in_window(e64, timing: str, t64, exp64) -> bool:
    """事件生效时刻是否落在 (t 日收盘, 到期交易日收盘]：AMC → t ≤ E < exp；BMO/DMH → t < E ≤ exp；未知 → t ≤ E ≤ exp（保守）。"""
    if e64 is None:
        return False
    if timing == 'AMC':
        return bool(t64 <= e64 < exp64)
    if timing in ('BMO', 'DMH'):
        return bool(t64 < e64 <= exp64)
    return bool(t64 <= e64 <= exp64)


def load_data(ticker: str, signals: pd.DataFrame | None = None, iv30: pd.Series | None = None,
              rebuild_chain: bool = False) -> SimData:
    px = pd.read_csv(AUX / 'prices_unadj.csv', parse_dates=['date'])
    px = px[px.ticker == ticker].sort_values('date')
    cal = pd.DatetimeIndex(px['date'])
    close = px['close_raw'].values.astype(float)
    dv = pd.read_csv(AUX / 'dividends.csv', parse_dates=['ex_date'])
    dv = dv[dv.ticker == ticker]
    divs = {pd.Timestamp(d): float(a) for d, a in zip(dv['ex_date'], dv['div_raw'])}
    sp = pd.read_csv(AUX / 'splits.csv', parse_dates=['date'])
    sp = sp[sp.ticker == ticker]
    splits = {pd.Timestamp(d): float(r) for d, r in zip(sp['date'], sp['ratio'])}
    rt = pd.read_csv(AUX / 'dtb3_daily.csv', parse_dates=['date']).set_index('date')
    rate = (rt['rate_pct'].reindex(cal.union(rt.index)).ffill().reindex(cal) / 100.0).bfill().values
    if signals is None:
        s = pd.read_csv(SIGNALS, parse_dates=['date'])
        signals = s[s.ticker == ticker].set_index('date').sort_index()
    if iv30 is None:
        m = pd.read_csv(IV_MASTER, usecols=['date', 'ticker', 'iv30', 'iv30_adj', 'source_category'], parse_dates=['date'])
        m = m[(m.ticker == ticker)].set_index('date').sort_index()
        v = m['iv30_adj'].where(m['iv30_adj'].notna(), m['iv30'])
        src = m['source_category'].where(v.notna())
        v = v.dropna()
        src = src.dropna()
    else:
        v = iv30.dropna()
        src = pd.Series('given', index=v.index)
    ivs = v.reindex(cal)
    srcs = src.reindex(cal).astype(object)
    srcs[ivs.isna()] = 'ffill'
    ivs = ivs.ffill().bfill()
    return SimData(ticker=ticker, cal=cal, close=close, divs=divs, splits=splits, rate=rate,
                   rate_source=str(rt['source'].iloc[-1]), iv30=ivs.values.astype(float), iv30_src=srcs.values,
                   signals=signals, chain=ChainCache(ticker, rebuild=rebuild_chain), earnings=load_earnings(ticker),
                   earnings_timing=load_earnings_timing(ticker))


# ================================================================================================ 实时可知财报日
def knowable_next_earnings(ticker: str, t, earnings: np.ndarray | None = None, announce_days: int = 21,
                           timing: np.ndarray | None = None, return_timing: bool = False):
    """日期 t（收盘时）"实时可知"的下一次财报日。只用 t 时可得的信息：
    * 下一次事件 E_i = 第一个在 t 收盘时仍在前方的实际事件（日期 > t，或 = t 且 AMC）。若 E_i − t ≤ announce_days 个日历日
      → 视为已公告，返回 E_i（kind='announced'）。
    * 否则只用已发生的事件 E_0..E_{i−1} 估计：去年同季 E_{i−4} + 364 天（kind='estimated'）；若该估计 ≤ E_{i−1} + 45 天
      （说明历史缺季，E_{i−4} 不是同季）→ E_{i−1} + 91（kind='estimated_q'）。不再用未公告的 E_i 做任何判断。
    * 估计日 ≤ t + announce_days 时（按规则此时尚未公告即说明实际日还在 announce_days 之后）→ t + announce_days + 1
      （kind='estimated_clamped'）。
    timing（与 earnings 对齐）给出时按生效时刻判定"已发生"；估计事件的时点取去年同季（或上一季）事件的时点。
    返回 (date: np.datetime64[D] | None, kind)；return_timing=True 时返回 (date, kind, timing)。"""
    if earnings is None:
        E, T = load_earnings(ticker), load_earnings_timing(ticker)
    else:
        E, T = earnings, timing
    t64 = np.datetime64(pd.Timestamp(t).date(), 'D')
    ah = _ahead(E, T, t64)
    i = int(np.argmax(ah)) if ah.any() else len(E)          # E 升序 → 前方事件是一个后缀
    tm = lambda j: (str(T[j]) if T is not None else '')     # noqa: E731
    out = None
    if i < len(E) and (E[i] - t64).astype(int) <= announce_days:
        out = (E[i], 'announced', tm(i))
    elif i >= 4:
        est, kind, tg = E[i - 4] + np.timedelta64(364, 'D'), 'estimated', tm(i - 4)
        if est <= E[i - 1] + np.timedelta64(45, 'D'):
            est, kind, tg = E[i - 1] + np.timedelta64(91, 'D'), 'estimated_q', tm(i - 1)
        out = (est, kind, tg)
    elif i >= 1:
        out = (E[i - 1] + np.timedelta64(91, 'D'), 'estimated_q', tm(i - 1))
    if out is None:
        return (None, 'none', '') if return_timing else (None, 'none')
    est, kind, tg = out
    if kind != 'announced':
        floor = t64 + np.timedelta64(announce_days + 1, 'D')
        if est < floor:
            est, kind = floor, 'estimated_clamped'
    return (est, kind, tg) if return_timing else (est, kind)


def earnings_estimate_errors(ticker: str, since: str = '2019-01-01', until: str = '2026-09-25') -> pd.DataFrame:
    """每个实际财报日 E_i 的"去年同季 + 364"估计误差（估计 − 实际，日历日）；缺季判定与 knowable_next_earnings 相同（只用 E_{i−1}、E_{i−4}）。"""
    E = load_earnings(ticker)
    rows = []
    for i in range(4, len(E)):
        if not (np.datetime64(since) <= E[i] <= np.datetime64(until)):
            continue
        est = E[i - 4] + np.timedelta64(364, 'D')
        ok = est > E[i - 1] + np.timedelta64(45, 'D')
        if not ok:
            est = E[i - 1] + np.timedelta64(91, 'D')
        rows.append(dict(ticker=ticker, actual=pd.Timestamp(E[i]), estimate=pd.Timestamp(est),
                         err_days=int((est - E[i]).astype(int)), method='E[i-4]+364' if ok else 'E[i-1]+91'))
    return pd.DataFrame(rows)


# ================================================================================================ 定价
def bs_call(S, K, tau, sigma, r):
    if tau <= 0 or not np.isfinite(sigma) or sigma <= 0:
        return max(S - K, 0.0)
    st = sigma * np.sqrt(tau)
    d1 = (np.log(S / K) + (r + 0.5 * sigma * sigma) * tau) / st
    return float(S * norm.cdf(d1) - K * np.exp(-r * tau) * norm.cdf(d1 - st))


# ================================================================================================ 模拟
def _trigger_series(spec: Spec, data: SimData) -> pd.Series:
    sig = data.signals
    if isinstance(spec.trigger, pd.Series):
        return spec.trigger.reindex(sig.index).fillna(False).astype(bool)
    if callable(spec.trigger):
        return spec.trigger(sig).reindex(sig.index).fillna(False).astype(bool)
    col = sig[spec.trigger]
    if spec.op == '>=':
        t = col >= spec.threshold
    elif spec.op == '<=':
        t = col <= spec.threshold
    elif spec.op == '>':
        t = col > spec.threshold
    else:
        t = col < spec.threshold
    return (t & col.notna()).astype(bool)


def _earnings_hit(spec: Spec, data: SimData, ticker: str, d: pd.Timestamp, expiry: pd.Timestamp, cal: pd.DatetimeIndex) -> bool:
    """(t, 到期] 内是否有财报。earnings_timing=True：按生效时刻（t 日收盘 → 到期交易日收盘），AMC 当日公布算在前方、
    到期交易日 AMC 不算；False：只按日期 t < E ≤ expiry（旧口径）。"""
    t64 = np.datetime64(d.date(), 'D')
    E = data.earnings
    T = data.earnings_timing if spec.earnings_timing else None
    if spec.earnings_timing:
        pos = int(cal.searchsorted(expiry, side='right')) - 1
        exp64 = np.datetime64((cal[pos] if expiry <= cal[-1] else expiry).date(), 'D')
    else:
        exp64 = np.datetime64(expiry.date(), 'D')
    if spec.earnings_filter == 'knowable':
        est, _, tg = knowable_next_earnings(ticker, d, E, timing=T, return_timing=True)
    else:
        ah = _ahead(E, T, t64)
        if not ah.any():
            return False
        j = int(np.argmax(ah))
        est, tg = E[j], (str(T[j]) if T is not None else '')
    if est is None:
        return False
    if not spec.earnings_timing:
        return bool(t64 < est <= exp64)
    return event_in_window(est, tg, t64, exp64)


def _decision_mask(spec: Spec, dates: pd.DatetimeIndex) -> np.ndarray:
    if spec.decision_days is None:
        return np.ones(len(dates), bool)
    if isinstance(spec.decision_days, str) and spec.decision_days == 'weekly_first':
        iso = dates.isocalendar()
        key = iso['year'].astype(str) + '-' + iso['week'].astype(str)
        return ~pd.Series(key.values).duplicated().values
    allowed = pd.DatetimeIndex(spec.decision_days)
    return dates.isin(allowed)


def simulate(ticker: str, spec: Spec, data: SimData, cfg: Cfg | None = None) -> dict:
    cfg = cfg or Cfg()
    cal, P = data.cal, data.close
    i0 = int(cal.searchsorted(pd.Timestamp(cfg.start)))
    i1 = int(cal.searchsorted(pd.Timestamp(cfg.end), side='right')) - 1
    assert cal[i0] == pd.Timestamp(cfg.start), f'start {cfg.start} 不是交易日'
    n_days = i1 - i0 + 1

    # --- 开仓候选（链日）
    cand = data.chain.candidates(spec.target_dte, spec.dte_lo, spec.dte_hi, spec.x, spec.x_tol)
    trig = _trigger_series(spec, data)
    cdates = cand.index
    ok_dec = pd.Series(_decision_mask(spec, data.chain.dates), index=data.chain.dates)
    cand = cand.assign(trig=trig.reindex(cdates).fillna(False).values,
                       dec=ok_dec.reindex(cdates).fillna(False).values)
    sig_iv = data.signals['iv30'] if 'iv30' in data.signals.columns else pd.Series(dtype=float)
    cal_pos = {d: k for k, d in enumerate(cal)}

    # --- 状态
    N = H = float(cfg.shares0)
    C, U = 0.0, 0.0
    state = 'HOLD'
    call: dict | None = None
    wait: dict | None = None
    trades: list[dict] = []
    comps = {k: np.zeros(n_days) for k in COMPONENTS}
    rec = dict(nav_slice=np.zeros(n_days), nav_hold=np.zeros(n_days), cash=np.zeros(n_days), shares=np.zeros(n_days),
               hold_shares=np.zeros(n_days), call_mtm=np.zeros(n_days))
    st_arr = np.empty(n_days, dtype=object)
    mtm_m = np.empty(n_days, dtype=object)
    skip = dict(trig_days=0, no_expiry=0, no_contract=0, spot_dev=0, earnings=0, not_decision=0, not_hold=0)
    trig_in_range = trig[(trig.index >= cal[i0]) & (trig.index <= cal[i1])]
    skip['no_expiry'] = int(trig_in_range[~trig_in_range.index.isin(cdates)].sum())   # 触发日但链上无 [lo,hi] 期限到期日

    def buy_px(i):
        return P[i] * (1 + cfg.slip) + cfg.stk_fee

    def call_value(i, cl):
        d = cal[i]
        q = data.chain.quote(d, cl['expiry'], cl['K'])
        if q is not None and q[1] > 0:
            return 0.5 * (q[0] + q[1]), 'mid'
        tau = (cl['expiry'] - d).days / 365.0
        m = 'bs_iv30' if data.iv30_src[i] != 'ffill' else 'bs_iv30_ffill'
        return bs_call(P[i], cl['K'], tau, data.iv30[i], data.rate[i]), m

    def assign(i, k, early):
        nonlocal N, C, state, wait, call
        cl = call
        comps['cap_loss'][k] += -(P[i] - cl['K']) * cl['n']
        N -= cl['n']
        C += cl['K'] * cl['n'] - cfg.stk_fee * cl['n']
        comps['costs'][k] += -cfg.stk_fee * cl['n']
        tr = trades[cl['tid']]
        tr.update(settle_date=cal[i], close_exp=P[i], assigned=1, early_ex=int(early))
        if spec.rule == 'R1':
            px = buy_px(i)
            dn = C / px
            comps['costs'][k] += -dn * (P[i] * cfg.slip + cfg.stk_fee)
            N += dn
            C = 0.0
            state = 'HOLD'
            tr.update(reentry_date=cal[i], reentry_px=P[i], cash_wait_days=0, cash_wait_cal_days=0, wait_censored=0)
        else:
            state = 'CASH_WAIT'
            wait = dict(K=cl['K'], n=cl['n'], start_i=i, tid=cl['tid'])
        call = None

    for k in range(n_days):
        i = i0 + k
        d = cal[i]
        state_start = state
        method = ''
        if k > 0:
            p_prev = P[i - 1]
            r = data.splits.get(d)
            if r:
                N *= r; H *= r; p_prev = p_prev / r
                if call is not None:
                    call['n'] *= r; call['K'] /= r
                if wait is not None:
                    wait['n'] *= r; wait['K'] /= r
            dP = P[i] - p_prev
            # 利息（前一交易日利率 × 日历日 / 360）
            intr = C * data.rate[i - 1] * (d - cal[i - 1]).days / 360.0
            C += intr
            comps['interest'][k] += intr
            # 股价变动
            nw = wait['n'] if state == 'CASH_WAIT' else 0.0
            comps['carry'][k] += (N + nw - H) * dP
            comps['r0_rebuy'][k] += -nw * dP
            # 股息（除息日收盘再投资）
            dv = data.divs.get(d)
            if dv:
                comps['div_diff'][k] += (N - H) * dv
                px = buy_px(i)
                dh = H * dv / px
                dn = N * dv / px
                comps['costs'][k] += -dn * (P[i] * cfg.slip + cfg.stk_fee) + dh * (P[i] * cfg.slip + cfg.stk_fee)
                H += dh
                N += dn
            # 期权：到期 / 提前行权 / 盯市
            if state == 'SHORT_CALL':
                if i == call['exp_i']:
                    comps['opt_mtm'][k] += U
                    U = 0.0
                    method = 'settle'
                    if P[i] >= call['K']:
                        assign(i, k, early=False)
                    else:
                        trades[call['tid']].update(settle_date=d, close_exp=P[i], assigned=0, early_ex=0)
                        state = 'HOLD'
                        call = None
                else:
                    early = False
                    val, method = call_value(i, call)
                    nd = cal[i + 1] if i + 1 < len(cal) else None
                    if nd is not None and nd in data.divs and P[i] > call['K']:
                        if val - (P[i] - call['K']) < data.divs[nd]:
                            early = True
                    if early:
                        comps['opt_mtm'][k] += U
                        U = 0.0
                        method = 'early_ex'
                        assign(i, k, early=True)
                    else:
                        u_new = call['n'] * val
                        comps['opt_mtm'][k] += -(u_new - U)
                        U = u_new
            elif state == 'CASH_WAIT' and i > wait['start_i'] and P[i] <= wait['K']:
                px = buy_px(i)
                dn = C / px
                comps['costs'][k] += -dn * (P[i] * cfg.slip + cfg.stk_fee)
                N += dn
                C = 0.0
                state = 'HOLD'
                trades[wait['tid']].update(reentry_date=d, reentry_px=P[i], cash_wait_days=i - wait['start_i'],
                                           cash_wait_cal_days=(d - cal[wait['start_i']]).days, wait_censored=0)
                wait = None
        # 开仓
        if d in cand.index:
            row = cand.loc[d]
            if row['trig']:
                skip['trig_days'] += 1
                reason = None
                if not (state == 'HOLD' and (state_start == 'HOLD' or cfg.same_day_reopen)):
                    reason = 'not_hold'
                elif not row['dec']:
                    reason = 'not_decision'
                elif not row['valid']:
                    reason = 'no_contract'
                elif abs(np.log(P[i] / row['spot'])) > cfg.spot_tol:
                    reason = 'spot_dev'
                elif spec.earnings_filter is not None:
                    hit = _earnings_hit(spec, data, ticker, d, row['expiry'], cal)
                    if hit:
                        reason = 'earnings'
                if reason:
                    skip[reason] += 1
                else:
                    exp_i = int(cal.searchsorted(row['expiry'], side='right')) - 1
                    if row['expiry'] > cal[-1]:
                        exp_i = 10 ** 9          # 到期在价格序列之后：样本内不结算，末日盯市
                    n_c = N
                    bid, ask = float(row['bid']), float(row['ask'])
                    C += bid * n_c - cfg.opt_fee * n_c
                    comps['premium'][k] += bid * n_c
                    comps['costs'][k] += -cfg.opt_fee * n_c
                    if cfg.reinvest_premium:
                        cash_in = (bid - cfg.opt_fee) * n_c
                        dn = cash_in / buy_px(i)
                        comps['costs'][k] += -dn * (P[i] * cfg.slip + cfg.stk_fee)
                        N += dn
                        C -= cash_in
                    U = n_c * 0.5 * (bid + ask)
                    comps['opt_mtm'][k] += -U
                    method = 'mid'
                    tid = len(trades)
                    ein_act = _earnings_hit(replace(spec, earnings_filter='actual', earnings_timing=True), data, ticker, d, row['expiry'], cal)
                    est, kind = knowable_next_earnings(ticker, d, data.earnings, timing=data.earnings_timing)
                    trades.append(dict(tid=tid, open_date=d, expiry=row['expiry'], exp_trading=cal[min(exp_i, len(cal) - 1)],
                                       dte=int(row['dte']), strike=float(row['strike']), n_shares=n_c, bid=bid, ask=ask,
                                       mid=0.5 * (bid + ask), premium_cash=bid * n_c, premium_pct=bid / P[i],
                                       spot_open=float(row['spot']), close_open=P[i],
                                       moneyness_close=float(row['strike']) / P[i] - 1,
                                       iv30_open=float(sig_iv.get(d, np.nan)), vendor_iv=float(row['implied_volatility']),
                                       earn_in_window_actual=int(ein_act),
                                       earn_knowable_est=pd.Timestamp(est) if est is not None else pd.NaT, earn_knowable_kind=kind,
                                       settle_date=pd.NaT, close_exp=np.nan, assigned=np.nan, early_ex=np.nan,
                                       reentry_date=pd.NaT, reentry_px=np.nan, cash_wait_days=np.nan,
                                       cash_wait_cal_days=np.nan, wait_censored=np.nan))
                    call = dict(tid=tid, expiry=row['expiry'], exp_i=exp_i, K=float(row['strike']), n=n_c)
                    state = 'SHORT_CALL'
        if state == 'SHORT_CALL' and method == '':
            method = 'mid'
        # 记录
        nav_s = N * P[i] + C - U
        nav_h = H * P[i]
        rec['nav_slice'][k] = nav_s; rec['nav_hold'][k] = nav_h; rec['cash'][k] = C
        rec['shares'][k] = N; rec['hold_shares'][k] = H; rec['call_mtm'][k] = U
        st_arr[k] = state
        mtm_m[k] = method if (state == 'SHORT_CALL' or method in ('settle', 'early_ex')) else ''

    # 末日：未平仓交易 / 未买回等待
    last = cal[i1]
    if call is not None:
        trades[call['tid']].update(settle_date=pd.NaT, close_exp=np.nan, assigned=np.nan, early_ex=0)
    if wait is not None:
        trades[wait['tid']].update(cash_wait_days=i1 - wait['start_i'], cash_wait_cal_days=(last - cal[wait['start_i']]).days,
                                   wait_censored=1)

    daily = pd.DataFrame({'date': cal[i0:i1 + 1], **rec})
    daily['excess'] = daily['nav_slice'] - daily['nav_hold']
    daily['state'] = st_arr
    daily['mtm_method'] = mtm_m
    for c in COMPONENTS:
        daily[c] = comps[c]
    V0 = daily['nav_hold'].iloc[0]
    # 恒等式：Σ分量 = Δ超额（每日）
    dex = daily['excess'].diff().fillna(daily['excess'].iloc[0])
    resid = dex - daily[COMPONENTS].sum(axis=1)
    max_resid = float(resid.abs().max() / V0)
    if cfg.check_identity:
        assert max_resid < 1e-9, f'{spec.name}: 分解恒等式残差 {max_resid:.2e}'
    daily['W'] = daily['nav_slice'] / daily['nav_hold']

    ledger = pd.DataFrame(trades)
    ledger = _trade_attribution(ledger, daily)
    summary = _summary(spec, daily, ledger, V0, skip, max_resid, data)
    return dict(daily=daily, ledger=ledger, summary=summary)


def _trade_attribution(ledger: pd.DataFrame, daily: pd.DataFrame) -> pd.DataFrame:
    """交易区间 = [开仓日, 下一笔开仓日)（末笔到样本末）。区间内逐日分量归该笔；log_w = log(W_end/W_start)，
    W = NAV_slice/NAV_hold（区间起点取开仓前一日；首笔前 W ≡ 1）。Σ区间 Δ超额 = 末日超额。"""
    if ledger.empty:
        return ledger
    dates = daily['date'].values
    starts = np.searchsorted(dates, ledger['open_date'].values.astype('datetime64[ns]'))
    ends = np.r_[starts[1:], len(daily)]
    W = daily['W'].values
    ex = daily['excess'].values
    rows = []
    for s, e in zip(starts, ends):
        w0 = W[s - 1] if s > 0 else 1.0
        x0 = ex[s - 1] if s > 0 else 0.0
        seg = daily.iloc[s:e]
        r = {f'pnl_{c}': float(seg[c].sum()) for c in COMPONENTS}
        r.update(interval_end=daily['date'].iloc[e - 1], d_excess=float(ex[e - 1] - x0), W_start=w0, W_end=W[e - 1],
                 log_w=float(np.log(W[e - 1] / w0)))
        rows.append(r)
    return pd.concat([ledger.reset_index(drop=True), pd.DataFrame(rows)], axis=1)


def block_bootstrap_p(values: np.ndarray, block: int = 3, B: int = 10000, seed: int = 20260927) -> dict:
    """相邻交易成块的循环块 bootstrap：重抽 ceil(n/block) 个长度 block 的块、截到 n 笔，统计 P(Σ > 0)。"""
    v = np.asarray(values, float)
    n = len(v)
    if n == 0:
        return dict(p_pos=np.nan, lo=np.nan, hi=np.nan, n=0)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / block))
    st = rng.integers(0, n, size=(B, nb))
    idx = (st[:, :, None] + np.arange(block)[None, None, :]) % n
    idx = idx.reshape(B, -1)[:, :n]
    sums = v[idx].sum(axis=1)
    return dict(p_pos=float((sums > 0).mean()), lo=float(np.percentile(sums, 5)), hi=float(np.percentile(sums, 95)), n=n)


def _summary(spec, daily, ledger, V0, skip, max_resid, data) -> dict:
    d0, d1 = daily['date'].iloc[0], daily['date'].iloc[-1]
    yrs = (d1 - d0).days / 365.25
    nav_s, nav_h = daily['nav_slice'].iloc[-1], daily['nav_hold'].iloc[-1]
    cum = (nav_s - nav_h) / V0
    ann = (nav_s / V0) ** (1 / yrs) - (nav_h / V0) ** (1 / yrs)
    n_tr = len(ledger)
    n_as = int(np.nansum(ledger['assigned'])) if n_tr else 0
    n_ee = int(np.nansum(ledger['early_ex'])) if n_tr else 0
    bs = block_bootstrap_p(ledger['log_w'].values if n_tr else np.array([]))
    bs_d = block_bootstrap_p(ledger['d_excess'].values if n_tr else np.array([]))
    # 2025-04-08 → 末日段
    a = daily[daily['date'] <= pd.Timestamp('2025-04-08')].iloc[-1]    # 段起点 = 2025-04-08 收盘
    seg_usd = ((nav_s - nav_h) - a['excess']) / V0                   # 与累计超额同单位（% 初始 slice 价值），段前 + 段内 = 全期
    seg_W = daily['W'].iloc[-1] / a['W'] - 1                          # 段内相对财富比变化（与价格水平无关）
    cw = ledger['cash_wait_days'].max() if n_tr and ledger['cash_wait_days'].notna().any() else 0
    cw_cens = int(ledger.loc[ledger['cash_wait_days'] == cw, 'wait_censored'].max()) if n_tr and cw else 0
    comp_tot = {c: float(daily[c].sum() / V0) for c in COMPONENTS}
    mm = daily.loc[daily['state'] == 'SHORT_CALL', 'mtm_method'].value_counts().to_dict()
    return dict(spec=spec.name, rule=spec.rule, x=spec.x, target_dte=spec.target_dte, n_trades=n_tr, n_assigned=n_as,
                n_early_ex=n_ee, cum_excess_pct=100 * cum, ann_excess_pct=100 * ann, W_T=float(daily['W'].iloc[-1]),
                p_boot_pos=bs['p_pos'], boot_logw_p05=bs['lo'], boot_logw_p95=bs['hi'], p_boot_pos_usd=bs_d['p_pos'],
                excess_2025seg_pct=100 * seg_usd, excess_2025seg_W_change_pct=100 * seg_W, W_2025_04_08=float(a['W']),
                max_cash_wait_days=float(cw), max_cash_wait_censored=cw_cens,
                days_short_call=int((daily['state'] == 'SHORT_CALL').sum()),
                days_cash_wait=int((daily['state'] == 'CASH_WAIT').sum()),
                end_state=str(daily['state'].iloc[-1]), end_call_mtm_pct=100 * daily['call_mtm'].iloc[-1] / V0,
                V0=V0, years=yrs, nav_slice_T_pct=100 * nav_s / V0, nav_hold_T_pct=100 * nav_h / V0,
                max_identity_resid=max_resid, skip=skip, mtm_methods=mm, rate_source=data.rate_source,
                **{f'comp_{c}_pct': 100 * v for c, v in comp_tot.items()})


def yearly_decomposition(daily: pd.DataFrame) -> pd.DataFrame:
    """按年汇总分量（% 初始 slice 价值），断言 Σ分量 = 当年 Δ超额。"""
    V0 = daily['nav_hold'].iloc[0]
    d = daily.copy()
    d['year'] = d['date'].dt.year
    d['d_excess'] = d['excess'].diff().fillna(d['excess'].iloc[0])
    g = d.groupby('year')[COMPONENTS + ['d_excess']].sum() / V0 * 100
    g['sum_components'] = g[COMPONENTS].sum(axis=1)
    assert np.allclose(g['sum_components'], g['d_excess'], atol=1e-8), '年度分解不闭合'
    tot = g.sum().to_frame('全期').T
    return pd.concat([g, tot])
