#!/usr/bin/env python3
"""
按时点构造"高估代理"门控（估值门控历史检验，第 2 步）。

定义（与用户"现价高于合理价 15% 以上"同构）：
  合理价_t = 过去 756 个交易日（含 t）该倍数的中位数 × t 日的 TTM 基本面（每股）
  高估代理_t = 现价_t ≥ 1.15 × 合理价_t  ⇔  倍数_t ≥ 1.15 × 中位数_t
  高估幅度 g_t = 现价_t / 合理价_t − 1（backtest_gate.py 的情景 (2) 用它）

倍数（预先指定，看结果之前写定）：
  主门控：两只都用 P/S（营收恒为正，口径全期一致）。
  次要门控：INTC 另报 P/B 与"P/S 且 P/B"；LITE 另报 P/E（只在 TTM 净利润为正、且窗口内至少 504 天为正时定义）。
  INTC 多期 EPS 为负，所以不用 P/E。

防前视：
  * 每条 SEC 事实带 filed 日期。t 日只用 filed < t（严格早于）的事实；同一期间有多次申报时取 t 之前最后一次（含重述）。
  * TTM = 最近 4 个连续财季之和。10-K 只给全年，第 4 季 = 全年 − 前 9 个月累计（缺累计时用 全年 − 前三季）。
  * 市值 = 未复权收盘价 × 封面股数（dei:EntityCommonStockSharesOutstanding，t 之前最后一次申报）。
    稀释加权股数只作核对：LITE 盈亏切换时可转债是否计入稀释股会让它跳 10%–20%，用它算市值会制造假信号。
  * 未复权价：INTC 2018-01-02 起取 data/aux/prices_unadj.csv 的 close_raw；更早用复权价除以分红因子重建
    （分红取 SEC 申报的年度每股股利、平均分到 2/5/8/11 月 6 日前后的除息日；方法在 2018–2024 用真实未复权价核对，误差见 gate_qc.csv）。
    LITE 不分红、未拆股，复权价即未复权价（与期权面板 spot 核对）。

输入（只读）：data/cc_overvalued/sec/<T>_facts.csv（fetch_sec.py 生成）、data/prices_close.csv、data/aux/prices_unadj.csv、
  data/options/premium_panel_dolthub.csv（只用于 LITE 价格核对）。
输出（research/cc_overvalued/gate/）：
  gate_daily.csv          每日倍数、中位数、合理价、高估幅度、门控状态
  gate_snapshots.csv      每次申报后的时点基本面（TTM 营收、TTM 净利润、权益、股数、所用季度）
  gate_trigger_rates.csv  触发比例（按名字 × 门控 × 年，另给期权面板期间合计）
  gate_now.csv            2026-09-25 的读数，与用户给定的估值结论对照
  gate_feasibility.csv    NBIS、CBRS 为什么构造不了门控
  gate_qc.csv             核对项
"""
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / 'data'
SEC = DATA / 'cc_overvalued' / 'sec'
OUT = ROOT / 'research' / 'cc_overvalued' / 'gate'
OUT.mkdir(parents=True, exist_ok=True)

GATE_TICKERS = ['INTC', 'LITE']
OTHER = ['NBIS', 'CBRS']
WIN = 756
PE_MIN_POS = 504
THRESH = 1.15
PANEL_START = {'INTC': '2019-02-08', 'LITE': '2019-05-24'}
USER_VIEW = {'INTC': '高估', 'LITE': '高估', 'NBIS': '高估', 'CBRS': '高估'}

close = pd.read_csv(DATA / 'prices_close.csv', index_col=0, parse_dates=True)
CAL = close.index
QC = []


def qc(ticker, item, value, note=''):
    QC.append(dict(ticker=ticker, item=item, value=value, note=note))


# ------------------------------------------------------------------ SEC 事实 → 时点快照
def load_facts(t):
    f = pd.read_csv(SEC / f'{t}_facts.csv', parse_dates=['start', 'end', 'filed'])
    return f


def latest_versions(q, asof):
    """filed ≤ asof 的事实里，每个 (start,end) 取最后一次申报；同日多标签取优先级最高（数字最小）的。"""
    k = q[q.filed <= asof]
    if not len(k):
        return k
    k = k.sort_values(['filed', 'priority'], ascending=[True, False])
    return k.drop_duplicates(['start', 'end'], keep='last')


def quarters_from(k):
    """由时长事实推出财季值：直接季度（80–100 天）+ 由全年/累计倒推的缺失季度。返回按 end 排序的 DataFrame(start,end,val,src)。"""
    k = k.dropna(subset=['start'])
    q = k[(k.days >= 80) & (k.days <= 100)][['start', 'end', 'val']].assign(src='q')
    q = q.sort_values('end').drop_duplicates('end', keep='last')
    have = list(q.end)

    def has_end(e):
        return any(abs((e - h).days) <= 5 for h in have)

    extra = []
    for _, fy in k[(k.days >= 350) & (k.days <= 380)].iterrows():
        if has_end(fy.end):
            continue
        y9 = k[(k.days >= 260) & (k.days <= 290) & ((k.start - fy.start).abs() <= pd.Timedelta(days=5))]
        if len(y9):
            y9 = y9.sort_values('end').iloc[-1]
            extra.append(dict(start=y9.end + pd.Timedelta(days=1), end=fy.end, val=fy.val - y9.val, src='FY-9M'))
            continue
        inside = q[(q.start >= fy.start - pd.Timedelta(days=5)) & (q.end <= fy.end - pd.Timedelta(days=60))]
        if len(inside) == 3:
            extra.append(dict(start=inside.end.max() + pd.Timedelta(days=1), end=fy.end, val=fy.val - inside.val.sum(),
                              src='FY-3Q'))
    # 缺失的第 2、3 季：6 个月 − 第 1 季；9 个月 − 6 个月
    for lo, hi, lo2, hi2, tag in [(170, 195, 80, 100, 'H1-Q1'), (260, 290, 170, 195, '9M-H1')]:
        for _, ytd in k[(k.days >= lo) & (k.days <= hi)].iterrows():
            if has_end(ytd.end):
                continue
            prev = k[(k.days >= lo2) & (k.days <= hi2) & ((k.start - ytd.start).abs() <= pd.Timedelta(days=5))]
            if len(prev):
                prev = prev.sort_values('end').iloc[-1]
                extra.append(dict(start=prev.end + pd.Timedelta(days=1), end=ytd.end, val=ytd.val - prev.val, src=tag))
    if extra:
        q = pd.concat([q, pd.DataFrame(extra)], ignore_index=True)
    return q.sort_values('end').drop_duplicates('end', keep='first').reset_index(drop=True)


def ttm(qs):
    """最近 4 个连续财季之和；不连续返回 NaN。"""
    if len(qs) < 4:
        return np.nan, None, None
    last = qs.iloc[-4:]
    gaps = (last.start.values[1:] - last.end.values[:-1]).astype('timedelta64[D]').astype(int)
    span = (last.end.iloc[-1] - last.start.iloc[0]).days
    if (np.abs(gaps - 1) > 7).any() or not (350 <= span <= 380):
        return np.nan, None, None
    return float(last.val.sum()), last.end.iloc[-1], '|'.join(last.src)


def latest_instant(k):
    if not len(k):
        return np.nan, None
    k = k.sort_values(['end', 'filed', 'priority'], ascending=[True, True, False])
    r = k.iloc[-1]
    return float(r.val), r.end


def snapshots(t):
    f = load_facts(t)
    f = f[f.form.isin(['10-Q', '10-K', '10-K/A', '10-Q/A', '8-K', '20-F', '20-F/A'])]
    by = {c: f[f.concept == c] for c in ['revenue', 'net_income', 'equity', 'cover_shares', 'diluted_shares', 'eps_diluted']}
    rows = []
    for fd in sorted(f.filed.unique()):
        fd = pd.Timestamp(fd)
        r = dict(ticker=t, filed=fd)
        for c in ['revenue', 'net_income']:
            qs = quarters_from(latest_versions(by[c], fd))
            v, qe, src = ttm(qs)
            r[f'ttm_{c}'] = v
            r[f'ttm_{c}_qend'] = qe
            r[f'ttm_{c}_src'] = src
        eq = latest_versions(by['equity'], fd)
        eq = eq[eq.priority == 0] if (eq.priority == 0).any() else eq          # 只用母公司权益，避免与含少数股东权益混用
        r['equity'], r['equity_end'] = latest_instant(eq)
        r['cover_shares'], r['cover_shares_date'] = latest_instant(latest_versions(by['cover_shares'], fd))
        ds = latest_versions(by['diluted_shares'], fd)
        ds = ds[(ds.days >= 80) & (ds.days <= 100)]
        r['diluted_shares_q'], r['diluted_shares_qend'] = latest_instant(ds)
        eps = quarters_from(latest_versions(by['eps_diluted'], fd))
        v, _, _ = ttm(eps)
        r['ttm_eps_diluted_sum'] = v
        rows.append(r)
    s = pd.DataFrame(rows)
    s['shares_used'] = s.cover_shares.where(s.cover_shares.notna(), s.diluted_shares_q)
    s['shares_src'] = np.where(s.cover_shares.notna(), 'cover', 'diluted_q')
    return s


# ------------------------------------------------------------------ 未复权价
def intc_unadj():
    u = pd.read_csv(DATA / 'aux' / 'prices_unadj.csv', parse_dates=['date'])
    u = u[u.ticker == 'INTC'].set_index('date')
    adj = close['INTC'].dropna()
    # 1. prices_close 与 aux 的复权价是否一致（两次下载）
    both = adj.reindex(u.index).dropna()
    qc('INTC', 'prices_close vs aux adj_close 最大相对差', float((both / u.adj_close.reindex(both.index) - 1).abs().max()))
    # 2. SEC 年度每股股利 → 近似除息日
    f = load_facts('INTC')
    d = f[f.concept == 'dps_declared'].sort_values(['filed', 'priority']).drop_duplicates(['start', 'end'], keep='last')
    ann = {}
    for fy_start in sorted(d.start.dropna().unique()):
        g = d[d.start == fy_start]
        full = g[(g.days >= 350)]
        nine = g[(g.days >= 260) & (g.days <= 290)]
        v = full.val.iloc[-1] if len(full) else (nine.val.iloc[-1] if len(nine) else np.nan)
        end = (full.end.iloc[-1] if len(full) else (nine.end.iloc[-1] if len(nine) else None))
        if end is not None and not np.isnan(v):
            yr = (pd.Timestamp(fy_start) + pd.Timedelta(days=10)).year
            ann[yr] = v
    divs = []
    for yr, v in ann.items():
        for m in (2, 5, 8, 11):
            i = CAL.searchsorted(pd.Timestamp(yr, m, 6))
            if i < len(CAL):
                divs.append((CAL[i], v / 4.0))
    divs = pd.DataFrame(divs, columns=['ex', 'div']).sort_values('ex')

    def rebuild(anchor_date, anchor_factor, lo):
        """从 anchor 往前逐个除息日乘分红因子，返回 [lo, anchor) 的未复权价。factor = 复权价/未复权价。"""
        seg = adj[(adj.index >= lo) & (adj.index < anchor_date)]
        F = pd.Series(np.nan, index=seg.index)
        fac = anchor_factor
        cur = anchor_date
        for ex, dv in divs[(divs.ex > lo) & (divs.ex <= anchor_date)].sort_values('ex', ascending=False).itertuples(index=False):
            m = (seg.index >= ex) & (seg.index < cur)
            F[m] = fac
            i = adj.index.get_loc(ex)
            a = adj.iloc[i - 1] / fac                 # 只按更晚分红调整过的价
            fac = fac * a / (a + dv)
            cur = ex
        F[seg.index < cur] = fac
        return seg / F

    for yr in sorted(ann):
        if 2014 <= yr <= 2018:
            qc('INTC', f'SEC 年度每股股利 {yr}', float(ann[yr]))
    # 3. 核对：SEC 股利在 2019–2024 不完整，只能在 2018 年回测方法：以 2019-02-01（2019 首次除息前）为锚重建 2018 全年，
    #    与真实未复权价比较。误差来源 = 除息日近似 + 股利均分。
    anc = pd.Timestamp('2019-02-01')
    test = rebuild(anc, float(adj[anc] / u.close_raw[anc]), pd.Timestamp('2018-01-02'))
    err = (test / u.close_raw.reindex(test.index) - 1).abs()
    qc('INTC', '未复权价重建误差（2018 年回测，最大）', float(err.max()), '锚 2019-02-01；分红=SEC 年度每股股利/4，除息日近似为 2/5/8/11 月 6 日')
    qc('INTC', '未复权价重建误差（2018 年回测，中位）', float(err.median()))
    # 4. 正式：2018-01-02 之前用重建，之后用真实
    a0 = pd.Timestamp('2018-01-02')
    pre = rebuild(a0, float(adj[a0] / u.close_raw[a0]), adj.index[0])
    px = pd.concat([pre, u.close_raw[u.index >= a0]]).sort_index()
    return px.reindex(CAL)


def lite_unadj():
    px = close['LITE']
    p = pd.read_csv(DATA / 'options' / 'premium_panel_dolthub.csv', usecols=['ticker', 'date', 'spot', 'close_adj'],
                    parse_dates=['date'])
    p = p[p.ticker == 'LITE'].drop_duplicates('date').set_index('date')
    r = (px.reindex(p.index) / p.spot).dropna()
    qc('LITE', '复权收盘/期权面板 spot 中位', float(r.median()), '≈1 说明复权价即未复权价（LITE 不分红、未拆股）')
    qc('LITE', '复权收盘/期权面板 spot 的 1%–99% 分位', f'{r.quantile(.01):.4f}–{r.quantile(.99):.4f}', 'spot 为平价推算的盘中快照，有噪声')
    return px


# ------------------------------------------------------------------ 每日倍数与门控
def daily(t, px, snap):
    d = pd.DataFrame({'date': CAL, 'price_unadj': px.reindex(CAL).values, 'price_adj': close[t].reindex(CAL).values})
    d = d.dropna(subset=['price_unadj'])
    s = snap.sort_values('filed').rename(columns={'filed': 'fund_filed'})
    d = pd.merge_asof(d.sort_values('date'), s, left_on='date', right_on='fund_filed', allow_exact_matches=False)
    d['ticker'] = t
    mcap = d.price_unadj * d.shares_used
    d['mcap'] = mcap
    d['ps'] = mcap / d.ttm_revenue
    d['pb'] = np.where(d.equity > 0, mcap / d.equity, np.nan)
    d['pe'] = np.where(d.ttm_net_income > 0, mcap / d.ttm_net_income, np.nan)
    d['stale_days'] = (d.date - pd.to_datetime(d.ttm_revenue_qend)).dt.days
    for m in ['ps', 'pb']:
        d[f'med_{m}'] = d[m].rolling(WIN, min_periods=WIN).median()
    d['n_pos_pe'] = d.pe.notna().rolling(WIN, min_periods=WIN).sum()
    d['med_pe'] = d.pe.rolling(WIN, min_periods=PE_MIN_POS).median().where(d.n_pos_pe >= PE_MIN_POS)
    for m in ['ps', 'pb', 'pe']:
        ratio = d[m] / d[f'med_{m}']
        d[f'g_{m}'] = ratio - 1.0
        d[f'fair_{m}'] = d.price_unadj / ratio
        d[f'gate_{m}'] = np.where(ratio.notna(), (ratio >= THRESH).astype(float), np.nan)
    d['gate_ps_and_pb'] = np.where(d.gate_ps.notna() & d.gate_pb.notna(), d.gate_ps * d.gate_pb, np.nan)
    return d


def trigger_rates(daily_all):
    rows = []
    gates = {'INTC': ['gate_ps', 'gate_pb', 'gate_ps_and_pb'], 'LITE': ['gate_ps', 'gate_pe']}
    for t, gs in gates.items():
        d = daily_all[daily_all.ticker == t]
        for gname in gs:
            for per, sub in [('全期', d), ('期权面板期间', d[d.date >= PANEL_START[t]])] + \
                    [(str(y), g) for y, g in d.groupby(d.date.dt.year)]:
                v = sub[gname].dropna()
                rows.append(dict(ticker=t, gate=gname, period=per, n_defined=len(v),
                                 share_on=v.mean() if len(v) else np.nan, n_on=int(v.sum()) if len(v) else 0,
                                 first_defined=sub.loc[sub[gname].notna(), 'date'].min()))
    return pd.DataFrame(rows)


def feasibility():
    rows = []
    for t in OTHER:
        px = close[t].dropna()
        f = load_facts(t)
        rev = f[f.concept == 'revenue']
        forms = ','.join(sorted(rev.form.unique()))
        s = snapshots(t)
        n_ttm = int(s.ttm_revenue.notna().sum())
        qs = quarters_from(latest_versions(rev, pd.Timestamp('2026-09-25')))
        rows.append(dict(ticker=t, first_price=px.index[0].date(), n_trading_days=len(px), need_days=WIN,
                         revenue_forms=forms, n_quarterly_revenue=int(len(qs)),
                         quarter_ends='|'.join(str(e.date()) for e in qs.end),
                         n_snapshots_with_ttm=n_ttm,
                         reason=('20-F 只有年度营收，没有季度 TTM；复牌后交易日数不足 756'
                                 if t == 'NBIS' else 'XBRL 只有 4 个不连续季度，拼不出 TTM；上市交易日数不足 756')))
    return pd.DataFrame(rows)


def main():
    snaps, days = [], []
    for t in GATE_TICKERS:
        s = snapshots(t)
        snaps.append(s)
        px = intc_unadj() if t == 'INTC' else lite_unadj()
        d = daily(t, px, s)
        days.append(d)
        # 核对
        v = s.dropna(subset=['ttm_revenue'])
        qc(t, '稀释加权股数/封面股数 中位', float((s.diluted_shares_q / s.cover_shares).median()),
           '只作核对；市值用封面股数')
        dd = d[d.date >= PANEL_START[t]]
        qc(t, '期权面板期间基本面最大滞后天数（最近财季末至当日）', int(dd.stale_days.max()))
        qc(t, '期权面板期间 P/S 门控可定义的比例', float(dd.gate_ps.notna().mean()))
        qc(t, 'TTM 营收快照数', int(len(v)))
    snap = pd.concat(snaps, ignore_index=True)
    dly = pd.concat(days, ignore_index=True)
    cols = ['ticker', 'date', 'price_unadj', 'price_adj', 'fund_filed', 'ttm_revenue', 'ttm_revenue_qend', 'ttm_net_income',
            'equity', 'equity_end', 'shares_used', 'shares_src', 'mcap', 'stale_days',
            'ps', 'med_ps', 'fair_ps', 'g_ps', 'gate_ps', 'pb', 'med_pb', 'fair_pb', 'g_pb', 'gate_pb',
            'pe', 'n_pos_pe', 'med_pe', 'fair_pe', 'g_pe', 'gate_pe', 'gate_ps_and_pb']
    dly[cols].to_csv(OUT / 'gate_daily.csv', index=False, float_format='%.6g')
    snap.to_csv(OUT / 'gate_snapshots.csv', index=False, float_format='%.6g')
    tr = trigger_rates(dly)
    tr.to_csv(OUT / 'gate_trigger_rates.csv', index=False, float_format='%.4f')
    # 当前读数
    now = []
    for t in GATE_TICKERS:
        r = dly[dly.ticker == t].iloc[-1]
        for m in ['ps', 'pb', 'pe']:
            now.append(dict(ticker=t, date=r.date.date(), multiple=m, price=r.price_unadj, value=r[m], median_756=r[f'med_{m}'],
                            fair=r[f'fair_{m}'], g=r[f'g_{m}'], gate=r[f'gate_{m}'], user_view=USER_VIEW[t],
                            fund_filed=r.fund_filed.date(), ttm_qend=r.ttm_revenue_qend))
    pd.DataFrame(now).to_csv(OUT / 'gate_now.csv', index=False, float_format='%.4f')
    feas = feasibility()
    feas.to_csv(OUT / 'gate_feasibility.csv', index=False)
    pd.DataFrame(QC).to_csv(OUT / 'gate_qc.csv', index=False)
    print(pd.DataFrame(QC).to_string(index=False))
    print(tr[tr.period.isin(['全期', '期权面板期间'])].to_string(index=False))
    print(pd.DataFrame(now).to_string(index=False))
    print(feas.to_string(index=False))


if __name__ == '__main__':
    main()
