#!/usr/bin/env python3
"""
策略文档 / 任务 T：目标价减仓的执行方式对比（CC vs 限价单 vs 立即卖出，HOLD 为参照）

问题：基金经理在 t 日已经决定"若价格到 K = S_t×(1+x) 就卖出 1 股"。用哪种方式执行更好？
  CC      t 日按 bid 卖 1 张 call（面板中该 (t,x,target_dte) 的真实合约），权利金入现金；
          到期日 e（≤ expiry 的最后交易日）收盘 ≥ K 则按 K 卖出，否则保留股票。CC_mid = 按 mid 成交（乐观敏感性）。
  LMT     t 日收盘后挂 GTC 限价卖单 K，有效到 e：t+1…e 首个 high ≥ K 的交易日成交，成交价 = max(K, 当日 open)。
          LMT_thru（敏感性）= 需 high ≥ K×1.005 才算成交（排队/触价不成交的保守口径），成交价仍 = max(K, open)。
  NOW     t 日收盘卖出。
  HOLD    不动（参照）。

口径（沿用 B-1 src/phaseB/backtest_conditional.py）
  * 起点 = premium_panel_dolthub.csv 中 strike 非空 & illiquid=0 & spot_flag=0 & bid>0 & expiry ≤ 最后交易日 的行；
    x ∈ {8,10,15}%（面板名义档；实际虚值度 = moneyness_close，另报），target ∈ {30,60} 日历日。
  * 全部复权价尺度：S_t = 复权收盘；K = strike_adj = strike×adj_factor；权利金 = bid×adj_factor（与 K 同一换算）。
    复权 open/high/close 来自 prices_ohlcv.parquet（close 与 prices_close.csv 一致，最大差 5e-7）。
  * 现金计息：^IRX（data/aux/dtb3_daily.csv，DEVIATIONS A-D1），act/360，前一交易日利率 × 日历日，逐日复利；
    权利金自 t、NOW 自 t、LMT 自成交日 j、CC 行权款自 e 起计息。股息已含在复权价中（持股方自动获得）。
  * 计值时点 h ∈ {e, e+21, e+63, e+126} 交易日；V = 现金 + 持股×收盘；全部除以 S_t（= 每 1 元初始市值的差）。
    h 超出样本 → 该时点缺失（不截断）。
  * 状态：(a) LMT 成交且 CC 被行权；(b) LMT 成交、CC 未行权（触及后回落）；(c) 都未成交；
    (d) CC 被行权但 LMT 未成交——逻辑上不可能（close_e ≥ K ⇒ high_e ≥ K），脚本断言为 0。
  * 统计：每组 (名字, target, x, h) 报 mean / median / p10 / p90 / 胜率 P(>0) / 平局 P(=0)。
    - 95% CI：日历块 bootstrap（2000 次，块长 ≥ 结果窗口：h=e 用季度块，e+21 与 e+63 用半年块，e+126 用年块），
      同一组内全部比较共用同一批重抽样。
    - 非重叠多相位：每 (名字,target,x)，相位 k = 0…P−1（P = 该组中位期限交易日数），从第 k 个交易日起贪心取
      "下一起点 > 上一到期日 e"的起点序列，得到期权窗口互不重叠的子样本；各统计量在相位间平均。
    - 5 只等权（EW5）：均值 = 各名字均值的平均；分位数/胜率 = 每行权重 1/n_名字 的加权分位。
  * 无前视：K、bid、财报窗口（预先公布的财报日程）在 t 日可知；结果只用 t 之后价格。
    财报分层 ein = 面板 earnings_in_window（t < 财报日 ≤ expiry）或 t 日盘后（AMC）发布财报（反应在 t+1，落在窗口内）。
    样本过滤 spot_flag 用 21 日居中窗口（与 B-1 同，含未来 10 日的快照一致性，只影响选样，不影响决策变量）。

输出（research/strategy/）
  T_trim_detail.csv        逐起点明细（状态、成交日、各方法在各时点的 V/S_t）
  T_trim_exec.csv          执行概率、成交/行权价差、错过涨幅
  T_trim_summary.csv       全部比较 × 时点 × 分层（all / 财报 / regime）的描述统计 + 块 bootstrap CI
  T_trim_states.csv        状态分解（占比、各状态 CC−LMT 均值、贡献）
  T_trim_multiphase.csv    非重叠多相位统计
  T_trim_skill_split.csv   事后按"减仓判断对错"（h 时收盘 < K）拆分的 CC−LMT 等（机制说明，不可交易）
  T_trim_rule_matrix.csv   到期时点 CC−LMT（及 CC_mid、LMT_thru 敏感性）按名字×期限×x×财报的显著性判定
  T_trim_execution.md      报告
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data'
OUT = ROOT / 'research' / 'strategy'
OUT.mkdir(parents=True, exist_ok=True)

MAIN = ['NVDA', 'GOOGL', 'MU', 'INTC', 'LITE']
APPX = ['TSM']
TICKERS = MAIN + APPX
XS = [0.08, 0.10, 0.15]
DTES = [30, 60]
HZ = [('e', 0), ('e+21', 21), ('e+63', 63), ('e+126', 126)]
HZN = [h for h, _ in HZ]
BLOCK_OF = {'e': 'bQ', 'e+21': 'bH', 'e+63': 'bH', 'e+126': 'bY'}
THRU = 0.005
N_BOOT = 2000
SEED = 20260928
EPS = 1e-12
REGIMES = [('2019', '2019-01-01', '2019-12-31'),
           ('2020-2021', '2020-01-01', '2021-12-31'),
           ('2022', '2022-01-01', '2022-12-31'),
           ('2023-2024', '2023-01-01', '2024-12-31'),
           ('2025-今', '2025-01-01', '2099-12-31')]
REG_NAMES = [r[0] for r in REGIMES]
METHODS = ['CC', 'CC_mid', 'LMT', 'LMT_thru', 'NOW', 'HOLD']
COMPS = [('CC', 'HOLD'), ('CC_mid', 'HOLD'), ('LMT', 'HOLD'), ('NOW', 'HOLD'),
         ('CC', 'LMT'), ('CC', 'NOW'), ('LMT', 'NOW'), ('CC_mid', 'LMT'), ('CC', 'LMT_thru')]
CNAME = [f'{a}-{b}' for a, b in COMPS]


# ----------------------------------------------------------------------------------------------
# 0. 数据
# ----------------------------------------------------------------------------------------------
def load_prices():
    o = pd.read_parquet(DATA / 'prices_ohlcv.parquet')
    o = o[o.ticker.isin(TICKERS)]
    wide = {f: o.pivot(index='date', columns='ticker', values=f).sort_index() for f in ('open', 'high', 'close')}
    ref = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
    d = (wide['close'][TICKERS] - ref[TICKERS].reindex(wide['close'].index)).abs().max().max()
    assert d < 1e-4, f'ohlcv close 与 prices_close.csv 不一致: {d}'
    return wide


def load_growth(cal: pd.DatetimeIndex) -> np.ndarray:
    rt = pd.read_csv(DATA / 'aux' / 'dtb3_daily.csv', parse_dates=['date']).set_index('date')['rate_pct']
    r = (rt.reindex(cal.union(rt.index)).ffill().reindex(cal) / 100.0).bfill().values
    days = np.r_[0, np.diff(cal.values).astype('timedelta64[D]').astype(int)]
    g = np.ones(len(cal))
    for k in range(1, len(cal)):
        g[k] = g[k - 1] * (1.0 + r[k - 1] * days[k] / 360.0)
    return g


def load_panel(last_date):
    p = pd.read_csv(DATA / 'options' / 'premium_panel_dolthub.csv', parse_dates=['date', 'expiry'])
    p = p[p.ticker.isin(TICKERS) & p.x.round(4).isin(XS) & p.target_dte.isin(DTES)]
    ok = p.strike.notna() & (p.illiquid == 0) & (p.spot_flag == 0) & (p.bid > 0) & (p.expiry <= last_date)
    p = p[ok].copy()
    p['x'] = p.x.round(4)
    return p.reset_index(drop=True)


def regime_of(dt):
    for name, a, b in REGIMES:
        if pd.Timestamp(a) <= dt <= pd.Timestamp(b):
            return name
    return None


# ----------------------------------------------------------------------------------------------
# 1. 逐起点结果
# ----------------------------------------------------------------------------------------------
def run_ticker(pt: pd.DataFrame, tk: str, px, G, cal) -> pd.DataFrame:
    c = px['close'][tk].values.astype(float)
    o = px['open'][tk].values.astype(float)
    h = px['high'][tk].values.astype(float)
    n = len(cal)
    i = cal.get_indexer(pt.date)
    assert (i >= 0).all(), f'{tk}: 面板日期不在价格序列'
    e = np.searchsorted(cal.values, pt.expiry.values, side='right') - 1
    assert (e > i).all(), f'{tk}: 到期日不晚于起点'
    S = c[i]
    K = pt.strike_adj.values.astype(float)
    pb = pt.bid.values * pt.adj_factor.values
    pm = pt.mid.values * pt.adj_factor.values
    m = len(pt)
    j = np.full(m, -1)
    j2 = np.full(m, -1)
    for r in range(m):
        seg = h[i[r] + 1:e[r] + 1]
        hit = np.flatnonzero(seg >= K[r])
        if hit.size:
            j[r] = i[r] + 1 + hit[0]
        hit2 = np.flatnonzero(seg >= K[r] * (1 + THRU))
        if hit2.size:
            j2[r] = i[r] + 1 + hit2[0]
    filled = j >= 0
    filled2 = j2 >= 0
    jj = np.where(filled, j, 0)
    jj2 = np.where(filled2, j2, 0)
    fill = np.where(filled, np.maximum(K, o[jj]), np.nan)
    fill2 = np.where(filled2, np.maximum(K, o[jj2]), np.nan)
    ce = c[e]
    assigned = ce >= K
    n_d = int((assigned & ~filled).sum())
    assert n_d == 0, f'{tk}: 出现 CC 行权但 LMT 未成交 {n_d} 例'
    state = np.where(filled & assigned, 'a', np.where(filled & ~assigned, 'b', 'c'))

    out = pt[['ticker', 'date', 'x', 'target_dte', 'expiry', 'dte', 'strike', 'strike_adj', 'adj_factor', 'close_adj',
              'moneyness_close', 'bid', 'ask', 'mid', 'spread_pct', 'iv', 'earnings_in_window']].copy()
    out['e_date'] = cal[e]
    out['T_trading'] = e - i
    out['S'] = S
    out['K'] = K
    out['prem_bid_pct'] = pb / S
    out['prem_mid_pct'] = pm / S
    out['lmt_filled'] = filled
    out['lmt_fill_date'] = pd.NaT
    out.loc[filled, 'lmt_fill_date'] = cal[j[filled]]
    out['lmt_days_to_fill'] = np.where(filled, j - i, np.nan)
    out['lmt_fill_px'] = fill
    out['lmt_gap_bonus'] = fill / K - 1.0                               # 跳空高开多卖的部分（相对 K）
    out['lmt_thru_filled'] = filled2
    out['cc_assigned'] = assigned
    out['close_e'] = ce
    out['cc_overshoot'] = np.where(assigned, ce / K - 1.0, np.nan)      # 到期收盘高出 K 的部分（被封顶放弃的涨幅）
    out['state'] = state
    out['fallback_b'] = np.where(state == 'b', (fill - ce) / S, np.nan)  # 触及后回落：LMT 成交价 − 到期收盘
    out['ret_t_e'] = ce / S - 1.0
    for hn, d in HZ:
        H = e + d
        okh = H <= n - 1
        Hc = np.minimum(H, n - 1)
        gi = G[Hc] / G[i]
        V = {
            'HOLD': c[Hc],
            'NOW': S * gi,
            'LMT': np.where(filled, fill * G[Hc] / G[jj], c[Hc]),
            'LMT_thru': np.where(filled2, fill2 * G[Hc] / G[jj2], c[Hc]),
            'CC': pb * gi + np.where(assigned, K * G[Hc] / G[e], c[Hc]),
            'CC_mid': pm * gi + np.where(assigned, K * G[Hc] / G[e], c[Hc]),
        }
        for mth in METHODS:
            out[f'V_{mth}_{hn}'] = np.where(okh, V[mth] / S, np.nan)
        out[f'H_date_{hn}'] = pd.Series(cal[Hc]).where(okh, pd.NaT).values
        # 执行后的"错过涨幅"：成交/行权价之后股价继续涨了多少（持有的是现金，不含利息）
        out[f'miss_cc_{hn}'] = np.where(okh & assigned, c[Hc] / K - 1.0, np.nan)
        out[f'miss_lmt_{hn}'] = np.where(okh & filled, c[Hc] / np.where(filled, fill, 1.0) - 1.0, np.nan)
    for a, b in COMPS:
        for hn in HZN:
            out[f'D_{a}-{b}_{hn}'] = out[f'V_{a}_{hn}'] - out[f'V_{b}_{hn}']
    return out


def build_detail():
    px = load_prices()
    cal = px['close'].index
    G = load_growth(cal)
    p = load_panel(cal[-1])
    frames = [run_ticker(p[p.ticker == tk].sort_values(['date', 'target_dte', 'x']).reset_index(drop=True), tk, px, G, cal)
              for tk in TICKERS]
    d = pd.concat(frames, ignore_index=True)
    d['regime'] = d.date.map(regime_of)
    d['bQ'] = d.date.dt.year * 4 + (d.date.dt.month - 1) // 3
    d['bH'] = d.date.dt.year * 2 + (d.date.dt.month - 1) // 6
    d['bY'] = d.date.dt.year
    # 财报窗口：面板 earnings_in_window = t < 财报日 ≤ expiry。t 日盘后（AMC）发布的财报，反应在 t+1 开盘，落在 LMT/CC 窗口内，
    # 但被面板记为不跨财报——这里补上（t 日可知：财报日程预先公布）。BMO 在 t 日的反应已含在 S_t 中，不补。
    ed = pd.read_csv(DATA / 'earnings_dates.csv', parse_dates=['date'])
    amc = ed[ed.timing == 'AMC'][['ticker', 'date']].drop_duplicates().assign(amc_on_t=True)
    d = d.merge(amc, on=['ticker', 'date'], how='left')
    d['amc_on_t'] = d.amc_on_t.fillna(False).astype(bool)
    d['ein'] = d.earnings_in_window.astype(bool) | d.amc_on_t
    return d, cal


# ----------------------------------------------------------------------------------------------
# 2. 统计工具
# ----------------------------------------------------------------------------------------------
def wquant(v, w, q):
    o = np.argsort(v)
    v, w = v[o], w[o]
    cw = np.cumsum(w) - 0.5 * w
    cw /= w.sum()
    return float(np.interp(q, cw, v))


def desc(v, w=None):
    ok = ~np.isnan(v)
    v = v[ok]
    if len(v) == 0:
        return dict(n=0, mean=np.nan, median=np.nan, p10=np.nan, p90=np.nan, win=np.nan, tie=np.nan)
    if w is None:
        return dict(n=len(v), mean=float(v.mean()), median=float(np.median(v)), p10=float(np.percentile(v, 10)),
                    p90=float(np.percentile(v, 90)), win=float((v > EPS).mean()), tie=float((np.abs(v) <= EPS).mean()))
    w = w[ok] / w[ok].sum()
    return dict(n=len(v), mean=float((v * w).sum()), median=wquant(v, w, .5), p10=wquant(v, w, .1), p90=wquant(v, w, .9),
                win=float(w[v > EPS].sum()), tie=float(w[np.abs(v) <= EPS].sum()))


class Boot:
    """日历块 bootstrap。blocks: 行的块 id；groups: 行所属名字（EW5 时按名字求均值再平均）。"""

    def __init__(self, blocks, groups, rng):
        self.ub, self.inv = np.unique(blocks, return_inverse=True)
        self.B = len(self.ub)
        self.ug, self.ginv = np.unique(groups, return_inverse=True)
        self.idx = rng.integers(0, self.B, size=(N_BOOT, self.B))

    def ci(self, v):
        ok = ~np.isnan(v)
        if ok.sum() < 5:
            return np.nan, np.nan
        means = []
        for gk in range(len(self.ug)):
            sel = ok & (self.ginv == gk)
            if sel.sum() == 0:
                continue
            s = np.bincount(self.inv[sel], weights=v[sel], minlength=self.B)
            cnt = np.bincount(self.inv[sel], minlength=self.B).astype(float)
            with np.errstate(invalid='ignore', divide='ignore'):
                means.append(s[self.idx].sum(1) / cnt[self.idx].sum(1))
        mm = np.nanmean(np.vstack(means), axis=0) if len(means) > 1 else means[0]
        mm = mm[np.isfinite(mm)]
        return float(np.percentile(mm, 2.5)), float(np.percentile(mm, 97.5))


def ew_weights(g):
    cnt = g.groupby('ticker')['ticker'].transform('size').values.astype(float)
    return 1.0 / cnt


def groups_iter(d):
    """(label_ticker, target, x, subframe, is_pooled)"""
    for tk in TICKERS:
        for dte in DTES:
            for x in XS:
                g = d[(d.ticker == tk) & (d.target_dte == dte) & (d.x == x)]
                if len(g):
                    yield tk, dte, x, g, False
    for dte in DTES:
        for x in XS:
            g = d[d.ticker.isin(MAIN) & (d.target_dte == dte) & (d.x == x)]
            yield 'EW5', dte, x, g, True


def strata(g):
    yield 'all', g
    yield 'ein=1', g[g.ein]
    yield 'ein=0', g[~g.ein]
    for r in REG_NAMES:
        yield f'reg={r}', g[g.regime == r]


# ----------------------------------------------------------------------------------------------
# 3. 汇总
# ----------------------------------------------------------------------------------------------
def summarize(d):
    rng = np.random.default_rng(SEED)
    rows = []
    for tk, dte, x, g0, pooled in groups_iter(d):
        for sname, g in strata(g0):
            if len(g) == 0:
                continue
            w = ew_weights(g) if pooled else None
            boots = {bk: Boot(g[bk].values, g.ticker.values, rng) for bk in ('bQ', 'bH', 'bY')}
            for hn in HZN:
                bt = boots[BLOCK_OF[hn]]
                for cn in CNAME:
                    v = g[f'D_{cn}_{hn}'].values.astype(float)
                    st = desc(v, w)
                    if pooled and st['n']:
                        # 等权均值 = 各名字均值的平均
                        st['mean'] = float(g.assign(_v=v).groupby('ticker')['_v'].mean().mean())
                    lo, hi = bt.ci(v)
                    rows.append(dict(ticker=tk, target_dte=dte, x=x, stratum=sname, horizon=hn, comp=cn,
                                     n_blocks=bt.B, **st, ci_lo=lo, ci_hi=hi))
    return pd.DataFrame(rows)


def exec_table(d):
    rows = []
    for tk, dte, x, g0, pooled in groups_iter(d):
        for sname, g in strata(g0):
            if len(g) == 0:
                continue
            w = ew_weights(g) if pooled else np.ones(len(g))

            def wm(col, mask=None):
                v = g[col].values.astype(float)
                ww = w.copy()
                if mask is not None:
                    ww = np.where(mask, ww, 0.0)
                ok = ~np.isnan(v) & (ww > 0)
                return float((v[ok] * ww[ok]).sum() / ww[ok].sum()) if ok.any() else np.nan

            st = g.state.values
            r = dict(ticker=tk, target_dte=dte, x=x, stratum=sname, n=len(g),
                     moneyness_close=wm('moneyness_close'), T_trading=wm('T_trading'),
                     prem_bid_pct=wm('prem_bid_pct'), prem_mid_pct=wm('prem_mid_pct'),
                     p_lmt_fill=wm('lmt_filled'), p_lmt_thru_fill=wm('lmt_thru_filled'), p_cc_assign=wm('cc_assigned'),
                     share_a=float(w[st == 'a'].sum() / w.sum()), share_b=float(w[st == 'b'].sum() / w.sum()),
                     share_c=float(w[st == 'c'].sum() / w.sum()),
                     p_assign_given_fill=wm('cc_assigned', g.lmt_filled.values),
                     lmt_days_to_fill=wm('lmt_days_to_fill'),
                     lmt_gap_bonus=wm('lmt_gap_bonus'), lmt_gap_bonus_a=wm('lmt_gap_bonus', st == 'a'),
                     cc_overshoot=wm('cc_overshoot'), fallback_b=wm('fallback_b'))
            for hn in HZN:
                r[f'miss_cc_{hn}'] = wm(f'miss_cc_{hn}')
                r[f'miss_lmt_{hn}'] = wm(f'miss_lmt_{hn}')
            r['miss_lmt_e_a'] = wm('miss_lmt_e', st == 'a')     # 一路上涨状态下 LMT 成交后到 e 的涨幅
            r['miss_lmt_e_b'] = wm('miss_lmt_e', st == 'b')
            rows.append(r)
    return pd.DataFrame(rows)


def state_table(d):
    rows = []
    for tk, dte, x, g0, pooled in groups_iter(d):
        for sname, g in strata(g0):
            if sname.startswith('reg=') or len(g) == 0:
                continue
            for hn in HZN:
                v = g[f'D_CC-LMT_{hn}'].values.astype(float)
                vn = g[f'D_CC-NOW_{hn}'].values.astype(float)
                vl = g[f'D_LMT-HOLD_{hn}'].values.astype(float)
                ok = ~np.isnan(v)
                w = (ew_weights(g) if pooled else np.ones(len(g))) * ok
                if w.sum() == 0:
                    continue
                r = dict(ticker=tk, target_dte=dte, x=x, stratum=sname, horizon=hn, n=int(ok.sum()))
                tot = 0.0
                for s in 'abc':
                    msk = (g.state.values == s) & ok
                    sh = float(w[msk].sum() / w.sum())
                    mu = float((v[msk] * w[msk]).sum() / w[msk].sum()) if msk.any() else np.nan
                    r[f'share_{s}'] = sh
                    r[f'ccmlmt_{s}'] = mu
                    r[f'ccmlmt_{s}_median'] = wquant(v[msk], w[msk], .5) if msk.any() else np.nan
                    r[f'ccmlmt_{s}_win'] = float(w[msk & (v > EPS)].sum() / w[msk].sum()) if msk.any() else np.nan
                    r[f'contrib_{s}'] = sh * mu if msk.any() else 0.0
                    r[f'ccmnow_{s}'] = float((vn[msk] * w[msk]).sum() / w[msk].sum()) if msk.any() else np.nan
                    r[f'lmtmhold_{s}'] = float((vl[msk] * w[msk]).sum() / w[msk].sum()) if msk.any() else np.nan
                    tot += r[f'contrib_{s}']
                r['ccmlmt_total'] = tot
                rows.append(r)
    return pd.DataFrame(rows)


def multiphase(d, cal):
    rows = []
    for tk in TICKERS:
        for dte in DTES:
            for x in XS:
                g = d[(d.ticker == tk) & (d.target_dte == dte) & (d.x == x)].sort_values('date').reset_index(drop=True)
                if len(g) == 0:
                    continue
                cal_i = g['date'].values
                e_d = g['e_date'].values
                P = int(np.median(g.T_trading))
                i0 = cal.get_loc(pd.Timestamp(cal_i[0]))
                phases = []
                for k in range(P):
                    # 相位 k：从第一个起点后第 k 个交易日开始；之后每个起点严格晚于上一张的到期日 e（期权窗口不重叠）
                    pos = np.searchsorted(cal_i, cal.values[i0 + k], side='left')
                    pick = []
                    while pos < len(g):
                        pick.append(pos)
                        pos = np.searchsorted(cal_i, e_d[pos], side='right')
                    phases.append(pick)
                for hn in HZN:
                    for cn in CNAME:
                        stats = []
                        for pk in phases:
                            v = g.loc[pk, f'D_{cn}_{hn}'].values.astype(float)
                            s = desc(v)
                            if s['n'] >= 3:
                                stats.append(s)
                        if not stats:
                            continue
                        sd = pd.DataFrame(stats)
                        rows.append(dict(ticker=tk, target_dte=dte, x=x, horizon=hn, comp=cn, n_phases=len(sd),
                                         n_per_phase=float(sd.n.mean()), mean=float(sd['mean'].mean()),
                                         median=float(sd['median'].mean()), p10=float(sd.p10.mean()),
                                         p90=float(sd.p90.mean()), win=float(sd.win.mean()),
                                         mean_min_phase=float(sd['mean'].min()), mean_max_phase=float(sd['mean'].max())))
    mp = pd.DataFrame(rows)
    ew = mp[mp.ticker.isin(MAIN)].groupby(['target_dte', 'x', 'horizon', 'comp'])[
        ['n_per_phase', 'mean', 'median', 'p10', 'p90', 'win']].mean().reset_index()
    ew['ticker'] = 'EW5'
    return pd.concat([mp, ew], ignore_index=True)


def skill_split(d):
    """事后按"减仓判断是否正确"分组：正确 = h 时收盘 < K（在 K 卖出胜过持有到 h）。只作机制说明，不可交易。"""
    rows = []
    for tk, dte, x, g, pooled in groups_iter(d):
        for hn in HZN:
            v = g[f'D_CC-LMT_{hn}'].values.astype(float)
            ok = ~np.isnan(v)
            if ok.sum() == 0:
                continue
            w = (ew_weights(g) if pooled else np.ones(len(g))) * ok
            right = (g[f'V_HOLD_{hn}'].values * g.S.values < g.K.values) & ok
            wrong = ~right & ok
            r = dict(ticker=tk, target_dte=dte, x=x, horizon=hn, n=int(ok.sum()), share_right=float(w[right].sum() / w.sum()))
            for lab, msk in (('right', right), ('wrong', wrong)):
                for cn in ('CC-LMT', 'CC-HOLD', 'LMT-HOLD', 'NOW-HOLD'):
                    vv = g[f'D_{cn}_{hn}'].values.astype(float)
                    r[f'{cn}|{lab}'] = float((vv[msk] * w[msk]).sum() / w[msk].sum()) if msk.any() else np.nan
            rows.append(r)
    return pd.DataFrame(rows)


def rule_matrix(sm):
    """h=e 的 CC−LMT：CI 下限 >0 → CC 优；上限 <0 → LMT 优；否则无可靠差别。"""
    q = sm[(sm.horizon == 'e') & sm.comp.isin(['CC-LMT', 'CC_mid-LMT', 'CC-LMT_thru']) & sm.stratum.isin(['all', 'ein=0', 'ein=1'])].copy()
    q['verdict'] = np.where(q.ci_lo > 0, 'CC', np.where(q.ci_hi < 0, 'LMT', '≈'))
    return q[['ticker', 'target_dte', 'x', 'stratum', 'comp', 'n', 'mean', 'ci_lo', 'ci_hi', 'median', 'win', 'verdict']]


def write_report(d, ex, stt, sm, mp, sk, rm, cal):
    def pc(v, nd=2):
        return '—' if v is None or not np.isfinite(v) else f'{100 * v:+.{nd}f}%'

    def pu(v, nd=1):
        return '—' if v is None or not np.isfinite(v) else f'{100 * v:.{nd}f}%'

    def ci(r):
        return f"[{100 * r['ci_lo']:+.2f}, {100 * r['ci_hi']:+.2f}]" if np.isfinite(r['ci_lo']) else '—'

    def S_(tk, dte, x, hn, comp, stratum='all'):
        q = sm[(sm.ticker == tk) & (sm.target_dte == dte) & (sm.x == x) & (sm.horizon == hn) & (sm.comp == comp) & (sm.stratum == stratum)]
        return q.iloc[0] if len(q) else None

    def E_(tk, dte, x, stratum='all'):
        q = ex[(ex.ticker == tk) & (ex.target_dte == dte) & (ex.x == x) & (ex.stratum == stratum)]
        return q.iloc[0] if len(q) else None

    def T_(tk, dte, x, hn, stratum='all'):
        q = stt[(stt.ticker == tk) & (stt.target_dte == dte) & (stt.x == x) & (stt.horizon == hn) & (stt.stratum == stratum)]
        return q.iloc[0] if len(q) else None

    def M_(tk, dte, x, hn, comp):
        q = mp[(mp.ticker == tk) & (mp.target_dte == dte) & (mp.x == x) & (mp.horizon == hn) & (mp.comp == comp)]
        return q.iloc[0] if len(q) else None

    def K_(tk, dte, x, hn):
        q = sk[(sk.ticker == tk) & (sk.target_dte == dte) & (sk.x == x) & (sk.horizon == hn)]
        return q.iloc[0] if len(q) else None

    combos = [(dte, x) for dte in DTES for x in XS]
    rm_all = rm
    rm = rm_all[rm_all.comp == 'CC-LMT']
    sens = rm_all.pivot_table(index=['ticker', 'target_dte', 'x', 'stratum'], columns='comp', values='verdict', aggfunc='first').reset_index()
    sens = sens[sens.ticker.isin(MAIN + ['EW5'])]
    chg = sens[(sens['CC-LMT'] != sens['CC_mid-LMT']) | (sens['CC-LMT'] != sens['CC-LMT_thru'])]
    robust_lmt = sens[(sens['CC-LMT'] == 'LMT') & (sens['CC_mid-LMT'] == 'LMT') & (sens['CC-LMT_thru'] == 'LMT')]
    px = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
    mult = {tk: px[tk].iloc[-1] / px[tk][px.index >= d[d.ticker == tk].date.min()].iloc[0] for tk in MAIN}
    L = []
    L.append('# T：目标价减仓的执行方式——卖 call（CC）vs 限价单（LMT）vs 立即卖（NOW）\n')
    L.append(f'日期 2026-09-28。脚本 `src/strategy/trim_execution.py`；明细与汇总 `research/strategy/T_trim_*.csv`。'
             f'数据：DoltHub 真实期权链 bid/ask（`premium_panel_dolthub.csv`），复权 OHLC，^IRX 计息；最后交易日 {cal[-1].date()}。'
             f'起点 {len(d):,} 个（名字×日期×x×期限）。所有数字来自脚本输出。\n')
    L.append('**设定**：t 日已决定"到 K=S_t×(1+x) 就卖 1 股"。CC = t 日按 bid 卖 1 张 call（面板真实合约，K = strike_adj），到期收盘 ≥K 按 K 卖；'
             'LMT = GTC 限价 K 至到期日 e，t+1…e 首个 high≥K 日成交，价 = max(K, 开盘)；NOW = t 日收盘卖；HOLD = 不动。'
             '所有差值 = (方法A − 方法B 的财富)/S_t，即"每 1 元初始持仓"的差。EW5 = NVDA/GOOGL/MU/INTC/LITE 等权。\n')

    # ------------------------------------------------------------------ 0. 结论
    ew_e = [S_('EW5', dte, x, 'e', 'CC-LMT') for dte, x in combos]
    mn, mx = min(r['mean'] for r in ew_e), max(r['mean'] for r in ew_e)
    rm_main = rm[rm.ticker.isin(MAIN)]
    cnt = rm_main.groupby(['stratum', 'verdict']).size()
    n_cells = int((rm_main.stratum == 'all').sum())
    lmt_cells = rm_main[(rm_main.verdict == 'LMT')]
    cc_cells = rm_main[(rm_main.verdict == 'CC')]
    e30, e60 = E_('EW5', 30, 0.10), E_('EW5', 60, 0.10)
    t30, t60 = T_('EW5', 30, 0.10, 'e'), T_('EW5', 60, 0.10, 'e')
    t30L, t60L = T_('EW5', 30, 0.10, 'e+126'), T_('EW5', 60, 0.10, 'e+126')
    L.append('## 0. 结论\n')
    L.append(f"1. **在执行时点（到期日 e）CC 与 LMT 没有可靠差别。** EW5 的 CC−LMT 均值 {pc(mn)} ~ {pc(mx)}（6 个 期限×x 组合，95% CI 跨 0 的 {sum(1 for r in ew_e if r['ci_lo'] < 0 < r['ci_hi'])}/6；上限最接近 0 的是 {combos[int(np.argmin([r['ci_hi'] for r in ew_e]))][0]} 天 {int(combos[int(np.argmin([r['ci_hi'] for r in ew_e]))][1] * 100)}%：{100 * min(r['ci_hi'] for r in ew_e):+.3f}%）。"
             f"主样本 5 名字×2 期限×3 档共 {n_cells} 格：LMT 显著占优 {int(cnt.get(('all', 'LMT'), 0))} 格"
             f"（{', '.join(sorted(set(lmt_cells[lmt_cells.stratum == 'all'].ticker)))}），CC 显著占优 {int(cnt.get(('all', 'CC'), 0))} 格，其余无差别；"
             f"按财报分层后（{2 * n_cells} 格）CC 显著占优 {int(cnt.get(('ein=0', 'CC'), 0) + cnt.get(('ein=1', 'CC'), 0))} 格，LMT {int(cnt.get(('ein=0', 'LMT'), 0) + cnt.get(('ein=1', 'LMT'), 0))} 格。"
             f"原因：call 的 bid 权利金 ≈ 你放弃的那部分——\"触及 K 又回落\"时 LMT 已经卖在 K 而 CC 没卖。")
    ratios = [E_('EW5', dte, x)['p_lmt_fill'] / E_('EW5', dte, x)['p_cc_assign'] for dte, x in combos]
    rt_s = f"{min(ratios):.1f}–{max(ratios):.1f}"
    pab = [1 - E_('EW5', dte, x)['p_assign_given_fill'] for dte, x in combos]
    L.append(f"2. **LMT 的成交概率是 CC 行权概率的 {rt_s} 倍**（EW5, x=10%：30 天 {pu(e30['p_lmt_fill'])} vs {pu(e30['p_cc_assign'])}，"
             f"60 天 {pu(e60['p_lmt_fill'])} vs {pu(e60['p_cc_assign'])}）。差额就是\"触及后回落\"：占全部起点 {pu(t30['share_b'])}（30 天）/ {pu(t60['share_b'])}（60 天），"
             f"占 LMT 成交的 {pu(1 - e30['p_assign_given_fill'])} / {pu(1 - e60['p_assign_given_fill'])}。选 CC 等于把减仓从\"到价就卖\"改成\"到期那天还在 K 上方才卖\"。")
    L.append(f"3. **谁在什么路径下赢**（EW5, x=10%, 到期时点）：一路上涨（两者都成交）CC 多赚 {pc(t30['ccmlmt_a'])} / {pc(t60['ccmlmt_a'])}（30/60 天，≈ 权利金 − LMT 跳空溢价 − 利息差）；"
             f"都未成交 CC 多赚 {pc(t30['ccmlmt_c'])} / {pc(t60['ccmlmt_c'])}（= 权利金）；触及后回落 LMT 多赚 {pc(-t30['ccmlmt_b'])} / {pc(-t60['ccmlmt_b'])}（中位 {pc(-t30['ccmlmt_b_median'])} / {pc(-t60['ccmlmt_b_median'])}）。"
             f"三者加权后正负抵消。")
    L.append(f"4. **更长时点 CC 看似大胜 LMT，但那是\"没卖掉的股票\"在牛市里的涨幅，不是执行优势。** e+126 日 EW5 CC−LMT {pc(S_('EW5', 30, 0.10, 'e+126', 'CC-LMT')['mean'])} / {pc(S_('EW5', 60, 0.10, 'e+126', 'CC-LMT')['mean'])}，"
             f"其中\"触及后回落\"状态贡献 {pc(t30L['contrib_b'])} / {pc(t60L['contrib_b'])}；该状态下 LMT 相对持有 {pc(t30L['lmtmhold_b'])} / {pc(t60L['lmtmhold_b'])}。"
             f"按事后\"减仓判断是否正确\"（e+126 收盘 < K）拆开：判断正确时 CC−LMT {pc(K_('EW5', 30, 0.10, 'e+126')['CC-LMT|right'])} / {pc(K_('EW5', 60, 0.10, 'e+126')['CC-LMT|right'])}（LMT 赢），"
             f"判断错误时 {pc(K_('EW5', 30, 0.10, 'e+126')['CC-LMT|wrong'])} / {pc(K_('EW5', 60, 0.10, 'e+126')['CC-LMT|wrong'])}（CC 赢）。**长期谁赢由减仓判断的对错决定，执行方式只是按\"实际卖出的比例\"放大或缩小这个对错。**")
    ein_rows = [(S_('EW5', dte, x, 'e', 'CC-LMT', 'ein=1')['mean'], S_('EW5', dte, x, 'e', 'CC-LMT', 'ein=0')['mean']) for dte, x in combos]
    diffs = [a - b for a, b in ein_rows]
    ga = [E_('EW5', dte, x, 'ein=1')['lmt_gap_bonus_a'] for dte, x in combos]
    gb = [E_('EW5', dte, x, 'ein=0')['lmt_gap_bonus_a'] for dte, x in combos]
    fb1 = [E_('EW5', dte, x, 'ein=1')['fallback_b'] for dte, x in combos]
    fb0 = [E_('EW5', dte, x, 'ein=0')['fallback_b'] for dte, x in combos]
    sb1 = [E_('EW5', dte, x, 'ein=1')['share_b'] for dte, x in combos]
    sb0 = [E_('EW5', dte, x, 'ein=0')['share_b'] for dte, x in combos]
    L.append(f"5. **跨财报时 CC 相对更差**：EW5 的 CC−LMT（到期时点）跨财报比不跨财报低 {100 * -max(diffs):.2f}–{100 * -min(diffs):.2f} 个百分点"
             f"（{sum(1 for v in diffs if v < 0)}/6 组合同向；EW5 单格 CI 仍跨 0；名字层面跨财报时 LMT 显著占优的格子："
             + '、'.join(f"{r.ticker} {int(r.target_dte)} 天 {int(r.x * 100)}%" for r in rm[rm.ticker.isin(MAIN) & (rm.stratum == 'ein=1') & (rm.verdict == 'LMT')].itertuples())
             + f"；跨财报时 CC 显著占优的格子 {int(((rm.ticker.isin(MAIN)) & (rm.stratum == 'ein=1') & (rm.verdict == 'CC')).sum())} 个）。"
             f"原因：财报跳空穿越 K 时 LMT 按开盘成交，一路上涨状态的跳空溢价 {pu(min(ga))}–{pu(max(ga))}（不跨财报 {pu(min(gb))}–{pu(max(gb))}）；"
             f"触及后回落在 {sum(1 for a, b in zip(sb1, sb0) if a > b)}/6 个组合里更常见（占比高 {100 * min(a - b for a, b in zip(sb1, sb0)):.1f}–{100 * max(a - b for a, b in zip(sb1, sb0)):.1f} 个百分点）、"
             f"{sum(1 for a, b in zip(fb1, fb0) if a > b)}/6 个组合里更深（LMT 成交价高出到期收盘的幅度多 {100 * min(a - b for a, b in zip(fb1, fb0)):.1f}–{100 * max(a - b for a, b in zip(fb1, fb0)):.1f} 个百分点的 S_t）。财报窗口更高的权利金没有补足。")
    intc = [S_('INTC', dte, x, 'e', 'CC-LMT') for dte, x in combos]
    intc_mp = [M_('INTC', dte, x, 'e', 'CC-LMT')['mean'] for dte, x in combos]
    intc_rob = robust_lmt[robust_lmt.ticker == 'INTC']
    near = rm[rm.ticker.isin(['NVDA', 'MU', 'LITE']) & (rm.target_dte == 60) & rm.x.isin([0.08, 0.10]) & (rm.stratum == 'ein=0')]
    L.append(f"6. **INTC 一律 LMT**：6 个组合 CC−LMT 全为负（{pc(max(r['mean'] for r in intc))} ~ {pc(min(r['mean'] for r in intc))}），非重叠多相位 {sum(1 for v in intc_mp if v < 0)}/6 为负；"
             f"CI 不含 0 的有 " + '、'.join(f"{int(r.target_dte)} 天 {int(r.x * 100)}%" for r in rm[(rm.ticker == 'INTC') & (rm.stratum == 'all') & (rm.verdict == 'LMT')].itertuples()) + "，其中在 CC 按 mid、LMT 需穿价两个敏感性下仍显著的是："
             + '、'.join(f"{int(r.target_dte)} 天 {int(r.x * 100)}%（{ {'all': '全部', 'ein=0': '不跨财报', 'ein=1': '跨财报'}[r.stratum] }）" for r in intc_rob.itertuples()) + '。'
             f"其余名字最接近\"CC 占优\"的是 60 天、x=8–10%、不跨财报的 NVDA/MU/LITE（{pc(near['mean'].min())} ~ {pc(near['mean'].max())}，CI 下限 {pc(near['ci_lo'].min())} ~ {pc(near['ci_lo'].max())}），"
             f"MU/LITE 的正值集中在 2025–26（第 5 节）。")
    now_e = [S_('EW5', dte, x, 'e', 'LMT-NOW')['mean'] for dte, x in combos]
    nowh = [S_('EW5', dte, x, 'e', 'NOW-HOLD')['mean'] for dte, x in combos]
    L.append(f"7. **NOW 不是\"在 K 减仓\"的执行方式。** 到期时点 EW5 LMT−NOW {pc(min(now_e))} ~ {pc(max(now_e))}（CI 下限 >0 的 {sum(1 for dte, x in combos if S_('EW5', dte, x, 'e', 'LMT-NOW')['ci_lo'] > 0)}/6）。无漂移时\"到价卖\"与\"现在卖\"期望相同，"
             f"差额来自 t→e 的上涨漂移（同期 NOW−持有 {pc(max(nowh))} ~ {pc(min(nowh))}）；"
             f"与持有相比，三种减仓在 e+126 全部为负（EW5, x=10%, 30 天：CC {pc(S_('EW5', 30, 0.10, 'e+126', 'CC-HOLD')['mean'])}、LMT {pc(S_('EW5', 30, 0.10, 'e+126', 'LMT-HOLD')['mean'])}、NOW {pc(S_('EW5', 30, 0.10, 'e+126', 'NOW-HOLD')['mean'])}），"
             f"排序只反映卖出比例。2019–2026 这 5 只的大涨让任何减仓都亏，这是减仓决定本身的结果，执行方式改变不了符号。\n")

    L.append('### 决策规则\n')
    L.append('前提：减仓决定和目标价 K 已定；以下只回答"怎么执行"。')
    r30 = rm[rm.ticker.isin(['NVDA', 'GOOGL', 'MU', 'LITE']) & (rm.target_dte == 30) & (rm.stratum == 'ein=0')]
    r6015 = rm[rm.ticker.isin(['NVDA', 'GOOGL', 'MU', 'LITE']) & (rm.target_dte == 60) & (rm.x == 0.15) & (rm.stratum == 'ein=0')]
    L.append(f'- **默认 LMT（GTC 限价 K，有效期与拟用期权同长）。** 到期时点期望与 CC 持平，但执行率高 {rt_s} 倍、跨财报时吃到跳空。若你对减仓有把握（相信 K 以上不值得持有），这是唯一与决定一致的方式。')
    L.append(f'- **CC 只在同时满足以下条件时可以替代 LMT**：① 你接受"到期收盘不在 K 上方就不减"（减仓是有条件的，回落后继续持有）；② 到期日前无财报；③ 非 INTC；④ 60 天、x≈8–10%（NVDA/MU/LITE）。'
             f'此时 CC−LMT 均值 {pc(near["mean"].min())} ~ {pc(near["mean"].max())}，CI 跨 0（仅在 CC 按 mid 的乐观口径下 MU 60 天 10% 显著），视为"等价替代 + 多拿权利金"，不是更优执行；'
             f'60 天 x=15% 降到 {pc(r6015["mean"].min())} ~ {pc(r6015["mean"].max())}。'
             f'30 天（除 INTC）即使不跨财报 CC−LMT 也只有 {pc(r30["mean"].min())} ~ {pc(r30["mean"].max())}，用 CC 等于放弃约四成的执行而无补偿。')
    L.append('- **NOW 只在你认为现价已经该卖（不需要等 K）时用。** 若你设定了 K，说明你认为还会涨到 K，用 NOW 就是与自己的判断相反。')
    L.append('- **与持有不动的关系**：执行方式只决定"卖出的概率与价格"，不决定减仓对不对。判断正确（到期后收盘 < K）时 LMT > CC；判断错误时 CC 因卖得少而少亏。若你认为自己的目标价减仓判断正确率不高，问题在减仓决定本身，用 CC"少卖一点"只是把决定打折执行。\n')

    # ------------------------------------------------------------------ 1. 执行概率
    L.append('## 1. 执行概率与"错过涨幅"\n')
    L.append('P(LMT) = 期内触及 K 的比例；P(CC) = 到期收盘 ≥K 的比例；回落 = 触及但到期收盘 <K 的比例（占全部起点）。跳空溢价 = LMT 成交价/K−1（一路上涨状态）；'
             'CC 超出 K = 行权时到期收盘/K−1（被封顶放弃的涨幅）；执行后涨幅 = 执行价之后到 e / e+63 的股价涨幅（执行后持有现金所错过的）。\n')
    L.append('| 名字 | 期限 | x | n | 实际虚值 | bid 权利金 | P(LMT) | P(CC) | 回落占比 | LMT 平均成交日 | 跳空溢价 | CC 超出 K | LMT 成交后→e | CC 行权后→e+63 | LMT 成交后→e+63 |')
    L.append('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for tk in ['EW5'] + MAIN:
        for dte, x in (combos if tk == 'EW5' else [(30, 0.10), (60, 0.10)]):
            r = E_(tk, dte, x)
            L.append(f"| {tk} | {dte} | {int(x * 100)}% | {r['n']} | {pu(r['moneyness_close'])} | {pu(r['prem_bid_pct'], 2)} | {pu(r['p_lmt_fill'])} | {pu(r['p_cc_assign'])} | {pu(r['share_b'])} | "
                     f"{r['lmt_days_to_fill']:.1f} | {pu(r['lmt_gap_bonus_a'], 2)} | {pu(r['cc_overshoot'])} | {pc(r['miss_lmt_e'], 1)} | {pc(r['miss_cc_e+63'], 1)} | {pc(r['miss_lmt_e+63'], 1)} |")
    ov30 = [E_('EW5', 30, x)['cc_overshoot'] for x in XS]; ov60 = [E_('EW5', 60, x)['cc_overshoot'] for x in XS]
    m63c = [E_('EW5', dte, x)['miss_cc_e+63'] for dte, x in combos]; m63l = [E_('EW5', dte, x)['miss_lmt_e+63'] for dte, x in combos]
    L.append(f'\n读法：被 CC 行权的路径都是强势路径，行权时到期收盘平均已高出 K {pu(min(ov30))}–{pu(max(ov30))}（30 天）/ {pu(min(ov60))}–{pu(max(ov60))}（60 天），行权后到 e+63 再涨 {pu(min(m63c), 0)}–{pu(max(m63c), 0)}；'
             f'LMT 成交的路径里 {pu(min(pab), 0)}–{pu(max(pab), 0)} 是"触及后回落"，所以成交后平均涨幅较小（到 e+63 {pu(min(m63l), 0)}–{pu(max(m63l), 0)}）。'
             '"错过涨幅"是牛市样本里减仓的代价，两种方式都承担，CC 承担在更少的路径上。其余 x 与名字见 `T_trim_exec.csv`。\n')

    # ------------------------------------------------------------------ 2. 状态分解
    L.append('## 2. 状态分解（决策关键）\n')
    L.append('(a) 两者都成交＝一路上涨到期仍在 K 上方；(b) LMT 成交、CC 未行权＝触及后回落；(c) 都未成交。CC 行权而 LMT 未成交的状态逻辑上不存在（脚本断言为 0 例）。'
             '"贡献" = 占比 × 该状态均值，三者之和 = CC−LMT 总均值。\n')
    L.append('**到期时点 e**\n')
    L.append('| 名字 | 期限 | x | 占比 a / b / c | CC−LMT：a（一路上涨） | b（触及后回落） | b 中位 | c（都未成交） | 贡献 a / b / c | 合计 [95% CI] |')
    L.append('|---|---|---|---|---|---|---|---|---|---|')
    for tk in ['EW5'] + MAIN:
        for dte, x in (combos if tk == 'EW5' else [(30, 0.10), (60, 0.10)]):
            r = T_(tk, dte, x, 'e')
            c = S_(tk, dte, x, 'e', 'CC-LMT')
            L.append(f"| {tk} | {dte} | {int(x * 100)}% | {pu(r['share_a'], 0)} / {pu(r['share_b'], 0)} / {pu(r['share_c'], 0)} | {pc(r['ccmlmt_a'])} | {pc(r['ccmlmt_b'])} | {pc(r['ccmlmt_b_median'])} | {pc(r['ccmlmt_c'])} | "
                     f"{pc(r['contrib_a'])} / {pc(r['contrib_b'])} / {pc(r['contrib_c'])} | {pc(c['mean'])} {ci(c)} |")
    L.append('\n**到期后 126 个交易日**（a、c 两状态双方都已是现金或都持股，差值几乎不变；变化全在 b：CC 还拿着股票）\n')
    L.append('| 名字 | 期限 | x | b：CC−LMT 均值 | b 中位 | b 中 CC 胜率 | b 中 LMT−持有 | 贡献 b | 合计 CC−LMT [95% CI] |')
    L.append('|---|---|---|---|---|---|---|---|---|')
    for tk in ['EW5'] + MAIN:
        for dte, x in (combos if tk == 'EW5' else [(30, 0.10), (60, 0.10)]):
            r = T_(tk, dte, x, 'e+126')
            c = S_(tk, dte, x, 'e+126', 'CC-LMT')
            L.append(f"| {tk} | {dte} | {int(x * 100)}% | {pc(r['ccmlmt_b'])} | {pc(r['ccmlmt_b_median'])} | {pu(r['ccmlmt_b_win'], 0)} | {pc(r['lmtmhold_b'])} | {pc(r['contrib_b'])} | {pc(c['mean'])} {ci(c)} |")
    L.append('\n回答任务问题：**触及后回落**——到期时 LMT 赢（EW5 x=10% 均值 '
             f"{pc(-t30['ccmlmt_b'])} / {pc(-t60['ccmlmt_b'])}，胜率 {pu(1 - t30['ccmlmt_b_win'], 0)} / {pu(1 - t60['ccmlmt_b_win'], 0)}）；"
             f"再过半年反转为 CC 赢（{pc(t30L['ccmlmt_b'])} / {pc(t60L['ccmlmt_b'])}，中位 {pc(t30L['ccmlmt_b_median'])} / {pc(t60L['ccmlmt_b_median'])}），因为回落只是牛市中的回调。"
             f"**一路上涨**——CC 赢，幅度 ≈ 权利金减 LMT 跳空溢价（{pc(t30['ccmlmt_a'])} / {pc(t60['ccmlmt_a'])}），且之后不变。**都未成交**——CC 赢权利金（{pc(t30['ccmlmt_c'])} / {pc(t60['ccmlmt_c'])}）。\n")

    # ------------------------------------------------------------------ 3. 两两比较
    L.append('## 3. 两两比较与相对持有（EW5）\n')
    q3 = sm[(sm.ticker == 'EW5') & (sm.stratum == 'all') & sm.comp.isin(['CC-LMT', 'CC-NOW', 'LMT-NOW', 'CC-HOLD', 'LMT-HOLD', 'NOW-HOLD'])]
    sg = q3.groupby(['comp', 'target_dte', 'horizon'])['mean'].agg(lambda v: len(set(np.sign(v))) == 1)
    bad = sg[~sg]
    L.append('均值 [95% 块 bootstrap CI] / 中位 / p10 / p90 / 胜率 P(>0)。x=10%；8% 与 15% 见 `T_trim_summary.csv`：'
             f'{len(sg)} 个 (比较, 期限, 时点) 中三档 x 同号 {int(sg.sum())} 个'
             + ('' if bad.empty else '，不同号的是 ' + '、'.join(f"{c} {t} 天 {h}" for c, t, h in bad.index) + '（到期时点 CC−LMT 本就在 0 附近）') + '。\n')
    L.append('| 期限 | 时点 | CC−LMT | CC−NOW | LMT−NOW |')
    L.append('|---|---|---|---|---|')
    for dte in DTES:
        for hn in HZN:
            cells = []
            for cn in ('CC-LMT', 'CC-NOW', 'LMT-NOW'):
                r = S_('EW5', dte, 0.10, hn, cn)
                cells.append(f"{pc(r['mean'])} {ci(r)} / {pc(r['median'])} / {pc(r['p10'])} / {pc(r['p90'])} / {pu(r['win'], 0)}")
            L.append(f"| {dte} | {hn} | " + ' | '.join(cells) + ' |')
    L.append('\n| 期限 | 时点 | CC−持有 | LMT−持有 | NOW−持有 | CC_mid−LMT | CC−LMT(需穿价 0.5%) |')
    L.append('|---|---|---|---|---|---|---|')
    for dte in DTES:
        for hn in HZN:
            cells = [f"{pc(S_('EW5', dte, 0.10, hn, cn)['mean'])} {ci(S_('EW5', dte, 0.10, hn, cn))}" for cn in ('CC-HOLD', 'LMT-HOLD', 'NOW-HOLD')]
            cells += [pc(S_('EW5', dte, 0.10, hn, cn)['mean']) for cn in ('CC_mid-LMT', 'CC-LMT_thru')]
            L.append(f"| {dte} | {hn} | " + ' | '.join(cells) + ' |')
    dm = rm_all.pivot_table(index=['ticker', 'target_dte', 'x', 'stratum'], columns='comp', values='mean')
    dm = dm[dm.index.get_level_values(0).isin(MAIN + ['EW5'])]
    d_mid = dm['CC_mid-LMT'] - dm['CC-LMT']
    d_thr = dm['CC-LMT_thru'] - dm['CC-LMT']
    L.append(f"\n敏感性（到期时点，全部名字×分层格子）：CC 按 mid 使 CC−LMT 上移 {100 * d_mid.min():.2f}–{100 * d_mid.max():.2f} 个百分点；LMT 需穿价 0.5% 才成交使其移动 {100 * d_thr.min():+.2f}~{100 * d_thr.max():+.2f} 个百分点。"
             f"显著性发生变化的格子（主口径 → mid / 穿价）："
             + '；'.join(f"{r.ticker} {int(r.target_dte)}天 {int(r.x * 100)}% {r.stratum}: {r['CC-LMT']}→{r['CC_mid-LMT']}/{r['CC-LMT_thru']}" for _, r in chg.iterrows())
             + f"。显著方向直接翻转（LMT↔CC）的格子 {int(((chg['CC-LMT'] == 'LMT') & ((chg['CC_mid-LMT'] == 'CC') | (chg['CC-LMT_thru'] == 'CC'))).sum() + ((chg['CC-LMT'] == 'CC') & ((chg['CC_mid-LMT'] == 'LMT') | (chg['CC-LMT_thru'] == 'LMT'))).sum())} 个；变化都在显著性边界上。\n")

    # ------------------------------------------------------------------ 4. 决策矩阵
    L.append('## 4. 决策矩阵：到期时点 CC−LMT，按名字 × 期限 × x × 财报\n')
    L.append('每格：均值 [95% CI]；**CC** = CI 下限 >0，**LMT** = CI 上限 <0，≈ = 无可靠差别。\n')
    L.append('| 名字 | 期限 | x | 全部 | 不跨财报 | 跨财报 |')
    L.append('|---|---|---|---|---|---|')
    for tk in MAIN + ['EW5']:
        for dte, x in combos:
            cells = []
            for st in ('all', 'ein=0', 'ein=1'):
                q = rm[(rm.ticker == tk) & (rm.target_dte == dte) & (rm.x == x) & (rm.stratum == st)]
                if not len(q):
                    cells.append('—'); continue
                r = q.iloc[0]
                tag = f"**{r['verdict']}**" if r['verdict'] != '≈' else '≈'
                cells.append(f"{pc(r['mean'])} [{100 * r['ci_lo']:+.2f}, {100 * r['ci_hi']:+.2f}] {tag} (n={int(r['n'])})")
            L.append(f"| {tk} | {dte} | {int(x * 100)}% | " + ' | '.join(cells) + ' |')
    L.append('')

    # ------------------------------------------------------------------ 5. regime
    L.append('## 5. 分 regime（到期时点 CC−LMT 均值）\n')
    L.append('| 名字 | 期限 | x | ' + ' | '.join(REG_NAMES) + ' |')
    L.append('|---|---|---|' + '---|' * len(REG_NAMES))
    for tk in ['EW5'] + MAIN:
        for dte, x in (combos if tk == 'EW5' else [(30, 0.10), (60, 0.10)]):
            cells = []
            for rg in REG_NAMES:
                r = S_(tk, dte, x, 'e', 'CC-LMT', f'reg={rg}')
                cells.append('—' if r is None or r['n'] == 0 else f"{pc(r['mean'])} (n={int(r['n'])})")
            L.append(f"| {tk} | {dte} | {int(x * 100)}% | " + ' | '.join(cells) + ' |')
    def regv(tk, dte, x, rg):
        r = S_(tk, dte, x, 'e', 'CC-LMT', f'reg={rg}')
        return np.nan if r is None or r['n'] == 0 else r['mean']
    neg22 = sum(1 for dte, x in combos if regv('EW5', dte, x, '2022') < 0)
    neg2324 = sum(1 for dte, x in combos if regv('EW5', dte, x, '2023-2024') < 0)
    pos25_60 = sum(1 for x in XS if regv('EW5', 60, x, '2025-今') > 0)
    intc60 = sum(1 for x in XS for rg in REG_NAMES if regv('INTC', 60, x, rg) < 0)
    all_pos = [(tk, dte, x) for tk in MAIN + ['EW5'] for dte, x in combos
               if all((regv(tk, dte, x, rg) > 0) for rg in REG_NAMES if np.isfinite(regv(tk, dte, x, rg)))]
    g6 = d[d.ticker.isin(MAIN) & (d.target_dte == 60) & (d.x == 0.10)]
    prof = g6.assign(sa=(g6.state == 'a').astype(float), sb=(g6.state == 'b').astype(float)) \
        .groupby(['regime', 'ticker'])[['prem_bid_pct', 'sa', 'sb']].mean().groupby('regime').mean()
    oth = prof.drop(index='2025-今')
    L.append(f'\nEW5 在 2022 年 {neg22}/6、2023–24 年 {neg2324}/6 个组合为负；2025–今 60 天 {pos25_60}/3 为正。'
             f"原因（60 天 x=10%，EW5）：2025–今 bid 权利金 {pu(prof.at['2025-今', 'prem_bid_pct'], 2)}（其他 regime {pu(oth.prem_bid_pct.min(), 2)}–{pu(oth.prem_bid_pct.max(), 2)}），"
             f"一路上涨状态占 {pu(prof.at['2025-今', 'sa'], 0)}（其他 {pu(oth.sa.min(), 0)}–{pu(oth.sa.max(), 0)}），触及后回落占 {pu(prof.at['2025-今', 'sb'], 0)}（其他 {pu(oth.sb.min(), 0)}–{pu(oth.sb.max(), 0)}）——高 IV 叠加单边上涨。"
             f'所有 regime 均为正（CC 稳定占优）的 名字×期限×x 组合：{len(all_pos)} 个'
             + ('' if not all_pos else '（' + '、'.join(f"{a} {b} 天 {int(c * 100)}%" for a, b, c in all_pos) + '）')
             + f'。INTC 60 天三档×五个 regime 共 15 格中 {intc60} 格为负。\n')

    # ------------------------------------------------------------------ 6. 非重叠
    L.append('## 6. 非重叠处理\n')
    L.append('主口径 CI：日历块 bootstrap（2000 次），块长不短于结果窗口——e 用季度块，e+21 与 e+63 用半年块，e+126 用年块（2019–2026 共 8 块，CI 偏宽且粗）。'
             '稳健性：非重叠多相位——每 (名字, 期限, x) 从第 k 个交易日起（k = 0…中位期限交易日数−1）贪心取"下一起点晚于上一到期日"的序列，统计量在相位间平均。'
             '多相位只保证期权窗口不重叠；e+126 的结果窗口仍重叠，因此长时点以年块 CI 为准。\n')
    L.append('| 名字 | 期限 | x | e：全样本均值 [CI] | e：多相位均值（相位最小~最大） | 每相位 n | e+126：全样本 [CI] | e+126：多相位 |')
    L.append('|---|---|---|---|---|---|---|---|')
    for tk in ['EW5'] + MAIN:
        for dte, x in (combos if tk == 'EW5' else [(30, 0.10), (60, 0.10)]):
            a = S_(tk, dte, x, 'e', 'CC-LMT'); b = M_(tk, dte, x, 'e', 'CC-LMT')
            a2 = S_(tk, dte, x, 'e+126', 'CC-LMT'); b2 = M_(tk, dte, x, 'e+126', 'CC-LMT')
            rng_s = '' if tk == 'EW5' else f"（{pc(b['mean_min_phase'])}~{pc(b['mean_max_phase'])}）"
            L.append(f"| {tk} | {dte} | {int(x * 100)}% | {pc(a['mean'])} {ci(a)} | {pc(b['mean'])}{rng_s} | {b['n_per_phase']:.0f} | {pc(a2['mean'])} {ci(a2)} | {pc(b2['mean'])} |")
    diffs_mp = []
    for tk in MAIN + ['EW5']:
        for dte, x in combos:
            a = S_(tk, dte, x, 'e', 'CC-LMT'); b = M_(tk, dte, x, 'e', 'CC-LMT')
            diffs_mp.append((b['mean'] - a['mean'], np.sign(a['mean']) == np.sign(b['mean'])))
    L.append(f'\n到期时点全部 {len(diffs_mp)} 格：多相位均值与全样本均值同号 {sum(s for _, s in diffs_mp)} 格，差值 {100 * min(v for v, _ in diffs_mp):+.2f}~{100 * max(v for v, _ in diffs_mp):+.2f} 个百分点。'
             '到期时点的"持平"与 INTC 的"LMT 占优"不是重叠样本造成的。'
             + f"e+126 时多相位均值为正的格子 {sum(1 for tk in MAIN + ['EW5'] for dte, x in combos if M_(tk, dte, x, 'e+126', 'CC-LMT')['mean'] > 0)}/36。\n")

    # ------------------------------------------------------------------ 7. 判断对错
    L.append('## 7. 与"持有不动"比较的含义：按事后减仓判断对错拆分（EW5, x=10%）\n')
    L.append('判断正确 = h 时收盘 < K（在 K 卖出胜过持有到 h）。这是事后分组，只用于说明机制，不可交易。\n')
    L.append('| 期限 | 时点 | 判断正确占比 | 正确时 CC−LMT | 正确时 LMT−持有 | 错误时 CC−LMT | 错误时 CC−持有 | 错误时 LMT−持有 |')
    L.append('|---|---|---|---|---|---|---|---|')
    for dte in DTES:
        for hn in HZN:
            r = K_('EW5', dte, 0.10, hn)
            L.append(f"| {dte} | {hn} | {pu(r['share_right'], 0)} | {pc(r['CC-LMT|right'])} | {pc(r['LMT-HOLD|right'])} | {pc(r['CC-LMT|wrong'])} | {pc(r['CC-HOLD|wrong'])} | {pc(r['LMT-HOLD|wrong'])} |")
    L.append('\n减仓判断对的时候，LMT 更好地兑现了判断；判断错的时候，CC 因为卖得少而少亏。执行方式不能把错误的减仓变成正确的。\n')

    # ------------------------------------------------------------------ 附录 TSM
    L.append('## 附录：TSM（仅 2019-05 → 2020-12，7 个季度块，CI 不可靠）\n')
    L.append('| 期限 | x | n | P(LMT) | P(CC) | 回落占比 | CC−LMT@e [CI] | CC−LMT@e+126 | LMT−NOW@e |')
    L.append('|---|---|---|---|---|---|---|---|---|')
    for dte, x in combos:
        r = E_('TSM', dte, x); c = S_('TSM', dte, x, 'e', 'CC-LMT'); c2 = S_('TSM', dte, x, 'e+126', 'CC-LMT'); c3 = S_('TSM', dte, x, 'e', 'LMT-NOW')
        if r is None:
            continue
        L.append(f"| {dte} | {int(x * 100)}% | {r['n']} | {pu(r['p_lmt_fill'])} | {pu(r['p_cc_assign'])} | {pu(r['share_b'])} | {pc(c['mean'])} {ci(c)} | {pc(c2['mean'])} | {pc(c3['mean'])} |")
    tsm_np = [M_('TSM', dte, 0.10, 'e', 'CC-LMT')['n_per_phase'] for dte in DTES]
    L.append(f'\nTSM 2019–20 的 60 天 CC 略优于 LMT（回落占比低），但只有 1.6 年，每相位非重叠窗口 30 天 {tsm_np[0]:.0f} 个、60 天 {tsm_np[1]:.0f} 个，不能外推到今天。\n')

    # ------------------------------------------------------------------ 口径
    L.append('## 口径与局限\n')
    yc = d[d.ticker.isin(MAIN) & (d.target_dte == 30) & (d.x == 0.10)].groupby([d.date.dt.year, 'ticker']).size().groupby(level=0).mean()
    L.append('- 起点 = 面板中 strike 非空、双边报价、spot_flag=0、bid>0、已到期的 (t, x, 期限)；x 为面板名义档，实际虚值度见第 1 节。'
             '每名字每年起点数（30 天 10%）：' + '、'.join(f"{int(y)} {v:.0f}" for y, v in yc.items())
             + '。全样本均值按起点计数，报价逐日的 2024 年后权重更大；多相位每个到期周期只取一个起点，近似按时间等权——两者结论一致（第 6 节）。')
    dv = pd.read_csv(DATA / 'aux' / 'dividends.csv', parse_dates=['ex_date'])
    un = pd.read_csv(DATA / 'aux' / 'prices_unadj.csv', parse_dates=['date'])
    dvi = dv[(dv.ticker == 'INTC') & (dv.ex_date >= d.date.min())]
    pu_i = un[un.ticker == 'INTC'].set_index('date')['close_raw'].sort_index()
    dy = pd.Series([r.div_raw / pu_i[pu_i.index < r.ex_date].iloc[-1] for r in dvi.itertuples()])
    L.append(f'- 全部用复权价：K = strike×adj_factor，权利金 = bid×adj_factor；LMT 触价用复权 high。INTC 样本期内 {len(dy)} 次除息，每次股息/前收盘 均值 {pu(dy.mean(), 2)}（最大 {pu(dy.max(), 2)}），'
             '除息日落在 t 与到期之间时，复权价与真实挂单价的比较有同量级偏差，对 CC 的行权判断与 LMT 的触价判断同向；其余 4 只不在 dividends.csv 中，未逐次核对。')
    L.append(f"- 财报分层：面板 earnings_in_window 只看 t < 财报日 ≤ 到期；t 日盘后（AMC）发布的财报反应在 t+1、落在执行窗口内，面板记为不跨财报。本文把这 {int(d.amc_on_t.sum())} 个起点（{d.amc_on_t.mean():.1%}）改记为跨财报（t 日可知）。")
    L.append('- 不计佣金与股票卖出冲击；CC 按 bid（保守），LMT 触价即成交（另报需穿价 0.5% 的敏感性）。不含美式提前行权、到期日盘后价格变动。')
    L.append('- 现金按 ^IRX（13 周国库券贴现率）act/360 计息（DEVIATIONS A-D1）。')
    L.append('- 样本期是这 5 只的大牛市（首个起点到 2026-09-25 复权涨幅 ' + '、'.join(f"{tk} {mult[tk]:.1f} 倍" for tk in MAIN)
             + '），任何"卖出"相对持有都亏；第 4 节的到期时点比较受漂移影响最小，长时点比较主要反映漂移。')
    L.append('- 本文只比较执行方式；基金规模下期权能否承接（13F 股数 vs 未平仓量/成交量）不在本任务内。')
    (OUT / 'T_trim_execution.md').write_text('\n'.join(L), encoding='utf-8')


def main():
    d, cal = build_detail()
    print(f'[T] 明细 {len(d)} 行；最后交易日 {cal[-1].date()}', flush=True)
    d.to_csv(OUT / 'T_trim_detail.csv', index=False, float_format='%.6g')
    ex = exec_table(d)
    ex.to_csv(OUT / 'T_trim_exec.csv', index=False, float_format='%.6g')
    stt = state_table(d)
    stt.to_csv(OUT / 'T_trim_states.csv', index=False, float_format='%.6g')
    sm = summarize(d)
    sm.to_csv(OUT / 'T_trim_summary.csv', index=False, float_format='%.6g')
    mp = multiphase(d, cal)
    mp.to_csv(OUT / 'T_trim_multiphase.csv', index=False, float_format='%.6g')
    sk = skill_split(d)
    sk.to_csv(OUT / 'T_trim_skill_split.csv', index=False, float_format='%.6g')
    rm = rule_matrix(sm)
    rm.to_csv(OUT / 'T_trim_rule_matrix.csv', index=False, float_format='%.6g')
    print('[T] 汇总完成', flush=True)
    write_report(d, ex, stt, sm, mp, sk, rm, cal)
    print('[T] 报告写入', OUT / 'T_trim_execution.md', flush=True)
    return d, ex, stt, sm, mp


if __name__ == '__main__':
    main()
