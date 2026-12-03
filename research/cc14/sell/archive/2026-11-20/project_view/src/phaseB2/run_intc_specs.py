#!/usr/bin/env python3
"""
Phase B-2 / 任务 A：INTC 预注册规格 H1 / H1-R1 / H2 / H3 / H4 的顺序执行模拟（seqsim），C1/C2 判定（只看 H1）。

输出 research/phaseB2/
  A_daily_<spec>.csv / A_ledger_<spec>.csv   逐日净值与逐笔交易（5 个预注册规格）
  A_summary.csv                              各规格汇总（含 3 个非预注册诊断：H3-actual、H3-datewin、H1-reinvest）
  A_yearly_decomp.csv                        按年超额分解（% 初始 slice 价值），Σ分量 = 当年 Δ超额（断言）
  A_portfolio.csv                            组合层影响 = 超额 × 25% × INTC 13F 权重（10 只内归一）
  A_vs_B1.csv                                与 B-1 同规格"独立起点统计"的对照
  A_earnings_estimate_error.csv              实时可知财报日估计误差（INTC + 12 同业，逐事件）
  A_earnings_knowable_vs_actual.csv          INTC 链日上"窗口内有财报"的实时 vs 事后分类一致性
  A_sequential_sim.md                        报告
用法：python3 -W ignore src/phaseB2/run_intc_specs.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'phaseB2'))
import seqsim as S  # noqa: E402

OUT = ROOT / 'research' / 'phaseB2'
TK = 'INTC'
COVER = 0.25
PEERS = ['AMD', 'QCOM', 'TXN', 'AVGO', 'MRVL', 'AMAT', 'LRCX', 'KLAC', 'ADI', 'MCHP', 'ON', 'NXPI']

PREREG = [
    S.Spec('H1'),
    S.Spec('H1-R1', rule='R1'),
    S.Spec('H2', threshold=90, x=0.08),
    S.Spec('H3', earnings_filter='knowable'),
    S.Spec('H4', trigger='iv_over_rv63', threshold=1.2, x=0.10, target_dte=30, dte_lo=18, dte_hi=45),
]
DIAG = [(S.Spec('H3-actual', earnings_filter='actual'), S.Cfg(), '非预注册诊断：H3 改用事后实际财报日'),
        (S.Spec('H3-datewin', earnings_filter='knowable', earnings_timing=False), S.Cfg(),
         '非预注册诊断：H3 旧实现（窗口只按日期 t<E≤expiry，t 日盘后 AMC 财报不算窗口内）'),
        (S.Spec('H1-reinvest'), S.Cfg(reinvest_premium=True), '非预注册诊断：H1 开仓当日把净权利金买成股票（隔离"权利金留作现金"）')]


def f(v, nd=2, sign=True):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return '—'
    return f'{v:+.{nd}f}' if sign else f'{v:.{nd}f}'


def main():
    data = S.load_data(TK)
    w = pd.read_csv(ROOT / 'data' / 'portfolio_weights.csv')
    w_intc = float(w.loc[w.ticker == TK, 'weight'].iloc[0])

    res, rows, yd = {}, [], []
    for sp in PREREG:
        r = S.simulate(TK, sp, data, S.Cfg())
        res[sp.name] = r
        r['daily'].to_csv(OUT / f'A_daily_{sp.name}.csv', index=False, date_format='%Y-%m-%d', float_format='%.6f')
        r['ledger'].to_csv(OUT / f'A_ledger_{sp.name}.csv', index=False, date_format='%Y-%m-%d', float_format='%.6f')
        y = S.yearly_decomposition(r['daily'])
        y.insert(0, 'spec', sp.name)
        yd.append(y.reset_index().rename(columns={'index': 'year'}))
        rows.append(dict(r['summary'], role='预注册'))
    for sp, cfg, note in DIAG:
        r = S.simulate(TK, sp, data, cfg)
        res[sp.name] = r
        rows.append(dict(r['summary'], role=note))
    summ = pd.DataFrame(rows)
    summ['skip'] = summ['skip'].astype(str)
    summ['mtm_methods'] = summ['mtm_methods'].astype(str)
    summ['portfolio_impact_pct'] = summ['cum_excess_pct'] * COVER * w_intc
    summ['portfolio_impact_ann_pct'] = summ['ann_excess_pct'] * COVER * w_intc
    summ.to_csv(OUT / 'A_summary.csv', index=False, float_format='%.6f')
    ydf = pd.concat(yd, ignore_index=True)
    ydf.to_csv(OUT / 'A_yearly_decomp.csv', index=False, float_format='%.4f')
    port = summ[['spec', 'role', 'cum_excess_pct', 'ann_excess_pct', 'portfolio_impact_pct', 'portfolio_impact_ann_pct']].copy()
    port['intc_weight_10names'] = w_intc
    port['cover'] = COVER
    port.to_csv(OUT / 'A_portfolio.csv', index=False, float_format='%.6f')

    # ------------------------------------------------------------------ C1 / C2（只看 H1）
    h1 = summ.set_index('spec').loc['H1']
    c1 = bool(h1['cum_excess_pct'] > 0)
    c2 = bool(h1['p_boot_pos'] >= 0.90)

    # ------------------------------------------------------------------ H1 路径
    d1, L1 = res['H1']['daily'], res['H1']['ledger']
    ye = d1.groupby(d1['date'].dt.year).agg(W=('W', 'last'), excess=('excess', 'last'), state=('state', 'last'))
    V0 = d1['nav_hold'].iloc[0]
    ye['excess_pct_V0'] = ye['excess'] / V0 * 100
    worst = L1.loc[L1['log_w'].idxmin()]
    lw_max = L1.loc[L1['cash_wait_days'].idxmax()]
    prev_w = float(worst['W_start'])
    lw_rest = float(L1.loc[L1.index != worst.name, 'log_w'].sum())
    px = pd.Series(data.close, index=data.cal)
    after_min = float(px[worst['settle_date']:].min()) if pd.notna(worst['settle_date']) else np.nan
    pre_worst = d1[d1['date'] < worst['open_date']].iloc[-1]
    pre_worst_ex = pre_worst['excess'] / V0 * 100

    # ------------------------------------------------------------------ 财报日估计误差 / 实时 vs 事后分类
    errs = pd.concat([S.earnings_estimate_errors(t) for t in [TK] + PEERS], ignore_index=True)
    errs.to_csv(OUT / 'A_earnings_estimate_error.csv', index=False, date_format='%Y-%m-%d')
    e_intc = errs[errs.ticker == TK]['err_days']
    e_all = errs['err_days']
    cls_rows = []
    sp_k, sp_a = S.Spec('k', earnings_filter='knowable'), S.Spec('a', earnings_filter='actual')
    sp_kd = S.Spec('kd', earnings_filter='knowable', earnings_timing=False)
    for tgt, lo, hi in [(60, 48, 75), (30, 18, 45)]:
        cand = data.chain.candidates(tgt, lo, hi, 0.10, 0.03)
        cand = cand[(cand.index >= pd.Timestamp('2020-02-05')) & (cand.index <= pd.Timestamp('2026-09-25'))]
        E = data.earnings
        for dd, r in cand.iterrows():
            act = S._earnings_hit(sp_a, data, TK, dd, r['expiry'], data.cal)
            kn = S._earnings_hit(sp_k, data, TK, dd, r['expiry'], data.cal)
            kd = S._earnings_hit(sp_kd, data, TK, dd, r['expiry'], data.cal)
            est, kind = S.knowable_next_earnings(TK, dd, E, timing=data.earnings_timing)
            e_day = bool(any(np.datetime64(dd.date(), 'D') == E))
            cls_rows.append(dict(target_dte=tgt, date=dd, expiry=r['expiry'], actual_in_window=act, knowable_in_window=kn,
                                 knowable_in_window_datewin=kd, earnings_day=e_day, kind=kind))
    cls = pd.DataFrame(cls_rows)
    cls.to_csv(OUT / 'A_earnings_knowable_vs_actual.csv', index=False, date_format='%Y-%m-%d')
    dis = cls.groupby('target_dte').apply(lambda g: pd.Series(dict(n=len(g), disagree=int((g.actual_in_window != g.knowable_in_window).sum()),
                                                                   clamped=int((g.kind == 'estimated_clamped').sum()),
                                                                   eday=int(g.earnings_day.sum()),
                                                                   eday_datewin_pass=int((g.earnings_day & ~g.knowable_in_window_datewin).sum()))))
    same_h3 = (len(res['H3']['ledger']) == len(res['H3-actual']['ledger'])
               and (res['H3']['ledger']['open_date'].values == res['H3-actual']['ledger']['open_date'].values).all())

    # ------------------------------------------------------------------ 与 B-1 独立起点统计对照
    b1g = pd.read_csv(ROOT / 'research' / 'phaseB' / 'B1_conditional_grid.csv')
    g = b1g[(b1g.ticker == TK) & (b1g.x == 0.10) & (b1g.target_dte == 60) & (b1g.definition == 'pct252>=80')].iloc[0]
    det = pd.read_csv(ROOT / 'research' / 'phaseB' / 'B1_detail.csv', parse_dates=['date'])
    det = det[(det.ticker == TK) & (det.x == 0.10) & (det.target_dte == 60)]
    trg = det[det.iv30_pct_252obs >= 80]
    on_sim = det[det.date.isin(L1['open_date'])]
    last_start = det[det.date == worst['open_date']]
    y26 = trg[trg['tot_R0_bid'].isna()]          # 主口径因无完整 252 日终点而排除的触发起点
    vs = pd.DataFrame([
        dict(item='B-1：全部触发起点，完整 252 日终点（主口径）', n=int(g['n_pnl']), value_pct=100 * g['E_tot_R0_bid'], unit='每起点平均，% S_t'),
        dict(item='B-1：全部触发起点，截尾到 2026-09-25（cens）', n=int(g['n_trig']), value_pct=100 * g['E_tot_cens_R0_bid'], unit='每起点平均，% S_t'),
        dict(item=f'B-1：主口径因无完整终点排除的触发起点（{y26.date.min().date()} 起，cens 含）', n=len(y26), value_pct=100 * y26['tot_R0_bid_cens'].mean(), unit='每起点平均（cens），% S_t'),
        dict(item='B-1 口径：只取 H1 顺序模拟实际开仓的日期（完整终点）', n=int(on_sim['tot_R0_bid'].notna().sum()), value_pct=100 * on_sim['tot_R0_bid'].mean(), unit='每起点平均，% S_t'),
        dict(item='B-1 口径：只取 H1 顺序模拟实际开仓的日期（cens）', n=len(on_sim), value_pct=100 * on_sim['tot_R0_bid_cens'].mean(), unit='每起点平均，% S_t'),
        dict(item=f'B-1 口径：{worst["open_date"].date()} 单个起点（cens）', n=len(last_start), value_pct=100 * last_start['tot_R0_bid_cens'].mean(), unit='% S_t'),
        dict(item='B-2 顺序模拟 H1：累计超额', n=int(h1['n_trades']), value_pct=h1['cum_excess_pct'], unit='% 初始 slice 价值（复利路径）'),
        dict(item='B-2 顺序模拟 H1：每笔 log(W) 的算术均值 ×100', n=int(h1['n_trades']), value_pct=100 * L1['log_w'].mean(), unit='每笔，对数相对财富'),
    ])
    vs.to_csv(OUT / 'A_vs_B1.csv', index=False, float_format='%.4f')
    assert abs(100 * trg['tot_R0_bid'].mean() - 100 * g['E_tot_R0_bid']) < 1e-3, 'B-1 主口径复算不一致'

    # ------------------------------------------------------------------ 其他事实（报告用）
    live = d1[d1['state'] != 'CASH_WAIT']
    cash_share = live['cash'] / live['nav_slice']
    cs_year = cash_share.groupby(live['date'].dt.year).mean()
    p_start = float(px[d1.date.iloc[0]])
    low_2124 = px['2021-01-01':'2024-12-31']
    p_2024_low, d_2024_low = float(low_2124.min()), low_2124.idxmin()
    p_2504 = float(px[pd.Timestamp('2025-04-08')])
    p_2025_end = float(px[:'2025-12-31'].iloc[-1])
    p_end = float(px.iloc[-1])
    # 利率敏感性：DTB3 替代源若整体偏 ±50 bp
    from dataclasses import replace as _rp
    rate_sens = {}
    for dlt in (-0.005, 0.005):
        rr_ = S.simulate(TK, S.Spec('H1'), _rp(data, rate=np.maximum(data.rate + dlt, 0.0)), S.Cfg())['summary']
        rate_sens[dlt] = rr_['cum_excess_pct']
    # 同日开仓敏感性（A-D4）、C2 块长敏感性
    sd_same = {nm: S.simulate(TK, S.Spec(nm, earnings_filter=ef), data, S.Cfg(same_day_reopen=True))['summary']
               for nm, ef in [('H1', None), ('H3', 'knowable')]}
    blk = {b: S.block_bootstrap_p(L1['log_w'].values, block=b)['p_pos'] for b in range(1, 7)}
    # H4 最后一笔之后的触发情况
    L4 = res['H4']['ledger']
    last4 = L4.iloc[-1]
    back4 = last4['reentry_date'] if pd.notna(last4['reentry_date']) else last4['settle_date']
    sg = data.signals.loc[back4:, 'iv_over_rv63']
    h4_after = dict(back=back4, n_days=int(sg.notna().sum()), n_trig=int((sg >= 1.2).sum()), max=float(sg.max()))
    # 核查结果
    ver = pd.read_csv(OUT / 'A_verify.csv') if (OUT / 'A_verify.csv').exists() else pd.DataFrame(columns=['check', 'ok'])
    ver_ok, ver_n = int(ver['ok'].astype(bool).sum()), len(ver)
    ver['check'] = ver['check'].astype(str)
    ver_bad = ver.loc[~ver['ok'].astype(bool), 'check'].tolist()
    import json
    alog = json.loads((ROOT / 'data' / 'aux' / 'fetch_aux_log.json').read_text())
    n_fred_err = len(alog.get('fred_errors', []))

    # ------------------------------------------------------------------ 报告
    sm = summ.set_index('spec')
    names = [s.name for s in PREREG]
    desc = {'H1': 'pct252≥80，x=10%，60d，R0', 'H1-R1': '同 H1，R1', 'H2': 'pct252≥90，x=8%，60d，R0',
            'H3': 'H1 + 窗口内无实时可知财报', 'H4': 'IV/RV63≥1.2，x=10%，30d，R0',
            'H3-actual': 'H3 但用事后实际财报日', 'H3-datewin': 'H3 旧实现：窗口只按日期，t 日盘后财报不算',
            'H1-reinvest': 'H1，净权利金当日买成股票'}
    E_days = set(pd.DatetimeIndex(data.earnings.astype('datetime64[ns]')))
    Ld = res['H3-datewin']['ledger']
    n_dw_eday = int(Ld['open_date'].isin(E_days).sum())
    n_h3_eday = int(res['H3']['ledger']['open_date'].isin(E_days).sum())
    n_h1_eday = int(L1['open_date'].isin(E_days).sum())
    sg_in = data.signals.loc['2020-02-05':'2026-09-25', 'iv30_pct_252obs']
    trig_all = float((sg_in >= 80).mean())
    sg_e = sg_in[sg_in.index.isin(E_days)]
    trig_e, n_e = float((sg_e >= 80).mean()), len(sg_e)
    st_prev = d1.set_index('date')['state'].shift(1)
    n_e_nothold = int((st_prev.reindex(sg_e.index) != 'HOLD').sum())
    open_end = [nm for nm in names if sm.loc[nm, 'end_state'] == 'SHORT_CALL']
    end_note = ('五个预注册规格末日都没有未平仓 call，末日盯市方法不影响任何结果。' if not open_end else
                f'末日仍有未平仓 call：{"、".join(open_end)}（按盯市计入，见 end_call_mtm_pct）。')
    lines = []
    A = lines.append
    A('# Phase B-2 任务 A：INTC 顺序执行模拟（H1 / H1-R1 / H2 / H3 / H4）')
    A('')
    A(f'日期 2026-09-27。规则全部按 `PREREGISTRATION.md` §3（SHA-256 8ed58644…）；偏离见 `DEVIATIONS.md`。'
      f'模块 `src/phaseB2/seqsim.py`，运行 `src/phaseB2/run_intc_specs.py`，独立核查 `src/phaseB2/verify_seqsim.py` → `A_verify.csv`。'
      f'样本 {d1.date.iloc[0].date()} → {d1.date.iloc[-1].date()}（{h1["years"]:.2f} 年），slice = 13F INTC 股数 × 25%，'
      f'持有不动基准同股数；超额 = NAV_slice − NAV_hold，报告为占初始 slice 价值 V0 的 %。')
    A('')
    A('## 1. 结论')
    A('')
    A(f'- **H1 不满足 C1、也不满足 C2**：全期累计超额 **{f(h1["cum_excess_pct"])}% V0**（年化 {f(h1["ann_excess_pct"])} pp；'
      f'末日 slice/持有 = {h1["W_T"]:.3f}），交易块 bootstrap P(累计超额>0) = **{h1["p_boot_pos"]:.3f}**（门槛 0.90）。'
      f'按预注册 §4（C1–C4 须全部满足），**INTC 已不能通过 B-2**，C3/C4 的结果不会改变这一判定；按 §7，结论为"期权贵"过滤不能提高 INTC 总回报。')
    A(f'- **路径是"常赢小、偶输巨"的原样**：前 {int(h1["n_trades"]) - 1} 笔把 slice 相对持有推到 **{prev_w:.2f} 倍**'
      f'（Σlog W = {lw_rest:+.3f}，{worst["open_date"].date()} 前累计超额 {f(pre_worst_ex)}% V0）；'
      f'第 {int(worst.name) + 1} 笔（{worst["open_date"].date()} 收盘 {worst["close_open"]:.2f} 卖 K={worst["strike"]:g} call，bid {worst["bid"]:.2f}）'
      f'到期日 {worst["settle_date"].date()} 收盘 {worst["close_exp"]:.2f} 被行权，此后最低收盘 {after_min:.2f}，R0 从未等到 ≤{worst["strike"]:g}，'
      f'一笔 log W = {worst["log_w"]:+.3f}，把相对财富打到 {h1["W_T"]:.3f}。')
    A(f'- **R1（立即买回）更差**：H1-R1 {f(sm.loc["H1-R1","cum_excess_pct"])}% V0。'
      f'**实时可知财报过滤（H3）**：{f(sm.loc["H3","cum_excess_pct"])}% V0，P={sm.loc["H3","p_boot_pos"]:.3f}（{int(sm.loc["H3","n_trades"])} 笔），'
      f'{"高于" if sm.loc["H3","cum_excess_pct"] > h1["cum_excess_pct"] else "不高于"} H1，但同样够不上 0.90，且预注册不用 H3 判 C1/C2；'
      + ('与用事后财报日的版本逐笔相同（见 §4）。' if same_h3 else '与用事后财报日的版本逐笔不同（见 §4）。')
      + f'**此数已修正**：旧实现只按日期判定 (t, 到期]，INTC 财报全部盘后（AMC）公布，财报当天收盘卖出的 call 被当成"窗口内无财报"，'
      f'旧 H3 的 {len(Ld)} 笔里 {n_dw_eday} 笔恰好在财报日开仓，得 {f(sm.loc["H3-datewin","cum_excess_pct"])}% V0（P={sm.loc["H3-datewin","p_boot_pos"]:.3f}）；H1 判定不受影响（见 §7）。')
    A(f'- H2 {f(sm.loc["H2","cum_excess_pct"])}% V0（P={sm.loc["H2","p_boot_pos"]:.2f}）、H4 {f(sm.loc["H4","cum_excess_pct"])}% V0（P={sm.loc["H4","p_boot_pos"]:.2f}）为正，'
      f'但预注册只用 H1 判 C1/C2，这两个数不改变判定。H4 为正的直接原因是它在 2026 年上涨段没有持仓：最后一笔 {last4["open_date"].date()} 开仓、'
      f'{h4_after["back"].date()} 回到 HOLD 后 {h4_after["n_days"]} 个链日 IV/RV63 ≥1.2 只有 {h4_after["n_trig"]} 天（最高 {h4_after["max"]:.2f}）——上涨伴随高已实现波动，比值压在阈值下；'
      f'H2 是 B-1 事后扫描的最优格，本身就是被挑出来的。两者都要过 C3（数据挖掘校正）才有意义。')
    A('')
    A('## 2. 五个预注册规格（+3 个非预注册诊断）')
    A('')
    A('| 规格 | 定义 | 笔数 | 被行权 | 提前行权 | 累计超额 %V0 | 年化超额 pp | P(累计>0) | 2025-04-08→末 段超额 %V0 | 最长 CASH_WAIT（交易日） | 末日状态 | 组合层 %基金 |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for nm in names + [s.name for s, _, _ in DIAG]:
        r = sm.loc[nm]
        cw = f'{r["max_cash_wait_days"]:.0f}' + ('（未结束）' if r['max_cash_wait_censored'] else '')
        L = res[nm]['ledger']
        ongoing = L[(L.get('wait_censored') == 1)] if len(L) else L
        end_state = r['end_state'] + (f'（等待 {ongoing["cash_wait_days"].iloc[0]:.0f} 日）' if len(ongoing) and r['end_state'] == 'CASH_WAIT' else '')
        tag = nm if r['role'] == '预注册' else f'{nm}*'
        A(f'| {tag} | {desc[nm]} | {int(r["n_trades"])} | {int(r["n_assigned"])} | {int(r["n_early_ex"])} | {f(r["cum_excess_pct"])} | '
          f'{f(r["ann_excess_pct"])} | {r["p_boot_pos"]:.3f} | {f(r["excess_2025seg_pct"])} | {cw} | {end_state} | {f(r["portfolio_impact_pct"], 3)} |')
    A('')
    A(f'\\* 非预注册诊断，不参与判定。P(累计>0)：以交易为单位的循环块 bootstrap（相邻 3 笔一块，B=10,000），抽样单位为每笔交易区间'
      f'（开仓日 → 下笔开仓前）的 log(W_end/W_start)，W = NAV_slice/NAV_hold；Σlog W > 0 ⇔ 累计超额 > 0，且不受 INTC 价格水平放大。'
      f'以美元超额为单位的同法结果（H1）= {h1["p_boot_pos_usd"]:.3f}，结论相同。'
      f'组合层 = 累计超额 × 25% × INTC 13F 权重 {w_intc:.4f}（10 只内归一）；年化版本见 `A_portfolio.csv`（H1 {f(h1["portfolio_impact_ann_pct"], 3)} pp/年）。'
      f'段超额 = 段内美元超额变化 / V0（与累计超额同单位，段前 + 段内 = 全期）；H1 段内相对财富 W 变化 {f(h1["excess_2025seg_W_change_pct"], 1)}%'
      f'（2025-04-08 W = {h1["W_2025_04_08"]:.3f}）。' + end_note)
    A('')
    A('## 3. H1 的超额从哪里来、在哪里没的')
    A('')
    A('年末相对财富 W 与累计超额：')
    A('')
    A('| 年末 | ' + ' | '.join(str(y) for y in ye.index) + f' | {worst["open_date"].date()} 开仓前 |')
    A('|---|' + '---|' * (len(ye) + 1))
    A('| W = slice/持有 | ' + ' | '.join(f'{v:.3f}' for v in ye['W']) + f' | {prev_w:.3f} |')
    A('| 累计超额 %V0 | ' + ' | '.join(f(v, 1) for v in ye['excess_pct_V0']) + f' | {f(pre_worst_ex, 1)} |')
    A('')
    y1 = ydf[ydf.spec == 'H1'].set_index('year')
    A('按年超额分解（% V0；Σ分量 = 当年 Δ超额，脚本内逐日与逐年断言闭合）：')
    A('')
    A('| 年 | ' + ' | '.join(S.COMP_CN[c] for c in S.COMPONENTS) + ' | 当年 Δ超额 |')
    A('|---|' + '---|' * (len(S.COMPONENTS) + 1))
    for yy, r in y1.iterrows():
        A(f'| {yy} | ' + ' | '.join(f(r[c], 1) for c in S.COMPONENTS) + f' | **{f(r["d_excess"], 1)}** |')
    A('')
    rr = sm.loc['H1-reinvest']
    A(f'读法：权利金全期 {f(sm.loc["H1","comp_premium_pct"], 1)}% V0，封顶损失 {f(sm.loc["H1","comp_cap_loss_pct"], 1)}%，其中 2026 年一笔占 {f(y1.loc[2026, "cap_loss"], 1)}%。'
      f'"累积超额持股随价"= 此前积累的超额在买回后变成多出来的股数、随 INTC 上涨被放大（2026 年 INTC {p_2025_end:.2f} → {p_end:.2f}，该项 {f(y1.loc[2026, "carry"], 1)}%）；'
      f'但 {worst["settle_date"].date()} 被行权时卖掉的是**全部**股数（含这部分），所以同年封顶损失与"R0 回落买回"（未买回，按末日价计 {f(y1.loc[2026, "r0_rebuy"], 1)}%）也按全部股数计。三项相抵后 2026 年净 {f(y1.loc[2026, "d_excess"], 1)}%。'
      f'利息 {f(sm.loc["H1","comp_interest_pct"], 1)}%、股息差 {f(sm.loc["H1","comp_div_diff_pct"], 1)}%、成本 {f(sm.loc["H1","comp_costs_pct"], 1)}%：都不改变符号。')
    A('')
    A(f'**权利金留作现金的影响（小）**：§3 规定权利金留作现金计息，只在被行权后买回时才重新投入股票，所以 slice 在两次买回之间持有'
      f'少量现金（H1 非等待期现金占 slice 净值的日均 {100 * cash_share.mean():.1f}%，各年 {100 * cs_year.min():.1f}–{100 * cs_year.max():.1f}%）。'
      f'INTC 从样本起点 {p_start:.2f} 跌到 {d_2024_low.date()} 的 {p_2024_low:.2f}（{100 * (p_2024_low / p_start - 1):+.0f}%）时这是降仓收益，'
      f'2025-04-08（{p_2504:.2f}）→ 末日（{p_end:.2f}）上涨时是拖累。'
      f'把净权利金当日买成股票（H1-reinvest*）：累计超额 {f(rr["cum_excess_pct"])}% V0，P={rr["p_boot_pos"]:.3f}，末日 W {rr["W_T"]:.3f}——结论不变。')
    A('')
    L3l = res['H3']['ledger'].iloc[-1]
    A('## 4. 实时可知财报日（H3）')
    A('')
    A(f'规则：t 日若实际下一次财报日 ≤21 个日历日视为已公告；否则只用 t 之前已发生的财报估计——去年同季实际日 + 364 天（`seqsim.knowable_next_earnings`）。'
      f'"(t, 到期] 内有财报"按事件生效时刻判定：开仓在 t 日收盘、行权判定在到期交易日收盘，INTC 财报全部为盘后（AMC），'
      f'故 t 日当天的财报算窗口内、到期日当天的不算（DEVIATIONS A-D14）。INTC 链日中恰为财报日的 60d/30d 分别 {int(dis.loc[60, "eday"])}/{int(dis.loc[30, "eday"])} 天，'
      f'旧的纯日期口径把其中 {int(dis.loc[60, "eday_datewin_pass"])}/{int(dis.loc[30, "eday_datewin_pass"])} 天判为"窗口内无财报"。'
      f'财报日正是 H1 触发最集中的日子：样本内链日 pct252≥80 的比例 {100 * trig_all:.0f}%，{n_e} 个财报日链日中 {100 * trig_e:.0f}%。'
      f'H1 的 {int(h1["n_trades"])} 笔中 {n_h1_eday} 笔在财报日开仓（这 {n_e} 个财报日 H1 有 {n_e_nothold} 天开盘前已持有 call 或在 R0 等待），旧 H3 {len(Ld)} 笔中 {n_dw_eday} 笔，修正后 H3 {n_h3_eday} 笔。'
      f'估计误差（估计 − 实际，2019–2026 每个财报事件）：INTC {len(e_intc)} 次，中位 {e_intc.median():.0f} 天，|误差| ≤7 天 {100 * (e_intc.abs() <= 7).mean():.0f}%，最大 {e_intc.abs().max()} 天；'
      f'INTC + 12 同业 {len(e_all)} 次，中位 {e_all.median():.0f} 天，|误差| ≤7 天 {100 * (e_all.abs() <= 7).mean():.1f}%，最大 {e_all.abs().max()} 天（`A_earnings_estimate_error.csv`）。'
      f'INTC 链日上"(t, 到期] 内有财报"的实时 vs 事后分类：60d 窗口 {int(dis.loc[60, "disagree"])}/{int(dis.loc[60, "n"])} 天不一致，'
      f'30d 窗口 {int(dis.loc[30, "disagree"])}/{int(dis.loc[30, "n"])}。H3 与 H3-actual 逐笔{"相同" if same_h3 else "不同"}。'
      f'另：60d 窗口几乎总跨财报——H1 的 {int(h1["n_trades"])} 笔中 {int(L1["earn_in_window_actual"].sum())} 笔到期前有财报；H3 因此只剩 {int(sm.loc["H3","n_trades"])} 笔，'
      f'最后一笔（{L3l["open_date"].date()}，K={L3l["strike"]:g}）' + (f'在 {L3l["settle_date"].date()} 收盘 {L3l["close_exp"]:.2f} 被行权、至样本末未买回。' if (L3l['assigned'] == 1 and L3l['wait_censored'] == 1) else '未出现被行权后未买回。'))
    A('')
    A('## 5. 与 B-1 同规格"独立起点统计"的对照')
    A('')
    A('| 口径 | n | 值 | 单位 |')
    A('|---|---|---|---|')
    for _, r in vs.iterrows():
        A(f'| {r["item"]} | {r["n"]} | {f(r["value_pct"])}% | {r["unit"]} |')
    A('')
    A(f'差异来源（按大小）：(1) **B-1 主口径排除了没有完整 252 日终点的起点**——{y26.date.min().date()} 之后的 {len(y26)} 个触发起点（全部 {int(g["n_trig"])} 个的 '
      f'{100 * len(y26) / g["n_trig"]:.0f}%）不在 +5.46% 里，而本期唯一决定结果的那笔正在其中（单起点 cens {f(100 * last_start["tot_R0_bid_cens"].mean(), 1)}% S_t）；'
      f'(2) B-1 把重叠起点等权平均、每起点损益按 S_t 相加，顺序模拟一次只有一张 call、损益复利：最后一笔打在已是持有 {prev_w:.2f} 倍的 slice 全部股数上；'
      f'(3) B-1 的 R0 最多等 252 日后转持现金，顺序模拟无限期等待并末日盯市；(4) 成本、利息、股息在 H1 全期分别为 {f(sm.loc["H1","comp_costs_pct"], 1)} / {f(sm.loc["H1","comp_interest_pct"], 1)} / {f(sm.loc["H1","comp_div_diff_pct"], 1)}% V0，不是主因。'
      f'在同一批开仓日上，B-1 口径也从 {f(100 * on_sim["tot_R0_bid"].mean())}%（完整终点）变成 {f(100 * on_sim["tot_R0_bid_cens"].mean())}%（cens）——两种口径不矛盾，差在是否计入 2026 年那一笔。')
    A('')
    A('## 6. 需要知道的口径与局限')
    A('')
    A(f'- **利率源**：FRED DTB3 {n_fred_err} 次请求均超时，改用 yfinance ^IRX（13 周国库券贴现收益率，同一品种）。H1 全期利息 {f(sm.loc["H1","comp_interest_pct"], 1)}% V0；'
      f'把利率整体 −50/+50 bp，H1 累计超额 {f(rate_sens[-0.005])}% / {f(rate_sens[0.005])}% V0，不改变判定（DEVIATIONS A-D1）。')
    A(f'- **一条路径、{int(h1["n_trades"])} 笔**：bootstrap 只在这 {int(h1["n_trades"])} 笔内部重抽，不能代表 INTC 之外或 2026-09 之后；H1 当前处于 CASH_WAIT（K={worst["strike"]:g}，末日收盘 {px.iloc[-1]:.2f}），'
      f'未来若 INTC 回落到 {worst["strike"]:g} 以下才会买回，超额才可能部分收回。')
    A(f'- **止损标准回看**：预注册 §6(b)"任一次 R0 等待期超过 126 个交易日即停止"在 H1 历史上{"会在 " + str(lw_max["settle_date"].year) + " 年触发" if lw_max["cash_wait_days"] > 126 else "不会触发"}（{int(lw_max["cash_wait_days"])} 个交易日，{lw_max["settle_date"].date()} {"被提前行权" if lw_max["early_ex"] == 1 else "被行权"} → {lw_max["reentry_date"].date()} 买回），当前这次也已 {int(L1.loc[L1.wait_censored == 1, "cash_wait_days"].max()) if (L1.wait_censored == 1).any() else 0} 日。')
    mm = res['H1']['summary']['mtm_methods']
    A(f'- 盯市：H1 持有 short call 的 {sum(mm.values())} 天中 {mm.get("mid", 0)} 天用链上同合约 mid，其余用 BS(iv30)（DoltHub 链只含少数行权价）；只影响逐日净值形状与提前行权判定。' + end_note)
    A(f'- 开仓条件中的"有报价"= bid>0 且 ask>0 且 |log(未复权收盘/parity 现价)| ≤3%（B-1 的 spot_flag 用居中窗口、有前视，改成实时版）；'
      f'H1 触发日里 {res["H1"]["summary"]["skip"]["no_expiry"]} 天链上没有 48–75 天到期日、{res["H1"]["summary"]["skip"]["not_hold"]} 天不在 HOLD，因报价/现价条件跳过 {res["H1"]["summary"]["skip"]["no_contract"] + res["H1"]["summary"]["skip"]["spot_dev"]} 天。')
    A(f'- 核查（`A_verify.csv`，{ver_ok}/{ver_n} 项通过' + (f'；未通过：{"；".join(ver_bad)}' if ver_bad else '') + '）：见 §7。')
    A('')
    A('## 7. 对抗性核查（2026-09-27）与修正')
    A('')
    A('- **独立实现**（`verify_seqsim.py`，不调用 seqsim 的选约/状态机/计息/分解/bootstrap 代码）：直接读原始 DoltHub CSV、自算 parity 现价与选约，'
      '事件式状态机只算"无未平仓 call"日的已实现净值。H1/H1-R1/H3/H4 逐笔（开仓日、到期日、K、bid、是否/提前行权、结算日、买回日）完全一致；'
      '同一价格下已实现日两条腿净值逐日相对差 ≤ 5e-16，末日累计超额一致到 1e-12 pp；改用独立拉取的 yfinance 价格（float32 舍入）差 < 1e-5 pp。'
      '独立 bootstrap（不同代码与种子）H1 P = ' + f'{ver.loc[ver.check.str.startswith("H1: 交易块"), "independent"].iloc[0]}' + '。')
    trc = pd.read_csv(OUT / 'A_verify_trace.csv')
    tl = []
    for _, t in trc.iterrows():
        z = (f'{t.open_date}（链戳 {t.stamp}）K={t.K:g} 到期 {t.expiry} bid {t.bid:.2f}/ask {t.ask:.2f}：')
        if t.early_ex == 1:
            z += (f'{t.settle_date} 收盘 {t.close_settle:.2f}、次日除息 {t.next_div:g}，链上 mid {t.mid_settle:.2f} → 时间价值 {t.tv_settle:.2f} < 股息，提前行权；')
        elif t.assigned == 1:
            z += f'{t.settle_date} 收盘 {t.close_settle:.2f} ≥ K 被行权；'
        else:
            z += f'{t.settle_date} 收盘 {t.close_settle:.2f} < K 作废；'
        if t.assigned == 1:
            z += (f'{t.reentry_date} 收盘 {t.reentry_close:.2f} 为此后首个 ≤K（等 {int(t.wait_days)} 交易日）' if isinstance(t.reentry_date, str)
                  else f'此后至样本末最低收盘 {t.min_close_after:.2f}，未买回')
        z += '，与 ledger ' + ('一致' if t.match_ledger else '**不一致**')
        tl.append(z)
    A('- **手工逐笔**（原始链 CSV + 独立 yfinance 未复权收盘，`A_verify_trace.csv`）：' + '；'.join(tl) + '。'
      f'{worst["open_date"].date()} 这张报价价差极宽（bid {worst["bid"]:.2f} / ask {worst["ask"]:.2f}），按预注册用 bid 成交；'
      f'若按 mid 成交，权利金多 {100 * (worst["mid"] - worst["bid"]) * worst["n_shares"] / V0:.1f}% V0，不改变符号。')
    A('- **会计**：未被行权且 N=H 的 H1 交易（4 笔）Δ超额 = 权利金 − 期权费 + 区间利息，误差 1e-16 V0（`A_verify_unassigned_trades.csv`）；八分量逐日、逐年、全期闭合；已结束未行权交易的盯市分量合计为 0。')
    A('- **无前视**：iv30_pct_252obs 按定义（此前 252 个观测、不含当日）全量复算最大差 5e-5；rv63 按截至 t 的复权收盘复算；'
      '无链日不开仓（H1 样本内 498/1669 交易日无链，0 笔在无链日开仓）；knowable_next_earnings 用"截至 t 可得的信息"截断输入后 1758 个工作日结果全部不变。')
    A('- **边界**：合成"到期日落在周六"、合成"除息日恰为到期日"、真实的 CASH_WAIT 跨样本末（H1 末日残余股 0、全部为现金）、2024-08-07 之后股息暂停，均按规则处理，两实现一致。'
      'INTC 链上没有真实的假日到期日（DoltHub 已列为实际最后交易日），5 个规格的交易里也没有除息日恰为到期日的情况。')
    A(f'- **修正 1（实质，只影响 H3）**：财报窗口改为按生效时刻判定（见 §4）。H3 {f(sm.loc["H3-datewin","cum_excess_pct"])}% → {f(sm.loc["H3","cum_excess_pct"])}% V0，'
      f'P {sm.loc["H3-datewin","p_boot_pos"]:.3f} → {sm.loc["H3","p_boot_pos"]:.3f}，年化 {f(sm.loc["H3-datewin","ann_excess_pct"])} → {f(sm.loc["H3","ann_excess_pct"])} pp，'
      f'2025-04-08→末段 {f(sm.loc["H3-datewin","excess_2025seg_pct"])} → {f(sm.loc["H3","excess_2025seg_pct"])}% V0。H1、H1-R1、H2、H4 没有财报过滤，数字不变。')
    A('- **修正 2（潜在前视，结果不变）**：knowable_next_earnings 旧版用未公告的下一次实际财报日 E_i 判断"去年同季是否缺季"（E_i − E_{i−4} ∈ [340, 390]），'
      '且文件里没有 E_i 时直接返回"无财报"。改为只用已发生的事件（E_{i−4}+364 ≤ E_{i−1}+45 视为缺季，改用 E_{i−1}+91）。该分支在 403 次事件中从未触发，H3 逐笔不变。')
    A(f'- **敏感性（判定不变）**：DEVIATIONS A-D4 规定回到 HOLD 当天不再开仓；若允许同日开仓，H1 {f(sd_same["H1"]["cum_excess_pct"])}% V0（P={sd_same["H1"]["p_boot_pos"]:.3f}），'
      f'H3 {f(sd_same["H3"]["cum_excess_pct"])}%。C2 的块长 1–6 笔，H1 P = {min(blk.values()):.3f}–{max(blk.values()):.3f}。')
    (OUT / 'A_sequential_sim.md').write_text('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    print('\nC1', c1, 'C2', c2)


if __name__ == '__main__':
    main()
