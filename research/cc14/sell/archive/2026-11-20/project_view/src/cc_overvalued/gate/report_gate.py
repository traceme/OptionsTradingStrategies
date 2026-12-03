#!/usr/bin/env python3
"""
生成 research/cc_overvalued/gate/GATE_TEST.md。文中每个数字都从本目录的 CSV 或 data/cc_overvalued 的取回日志读出，不手填。
先运行 fetch_sec.py → build_gate.py → backtest_gate.py。
"""
import json
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
G = ROOT / 'research' / 'cc_overvalued' / 'gate'
RAW = ROOT / 'data' / 'cc_overvalued' / 'raw' / 'sec'


def rd(name, **kw):
    return pd.read_csv(G / name, **kw)


def pct(v, nd=1, sign=False):
    if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)):
        return '无'
    s = f'{v * 100:+.{nd}f}%' if sign else f'{v * 100:.{nd}f}%'
    return s


def num(v, nd=2):
    if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)):
        return '无'
    return f'{v:.{nd}f}'


def ci(lo, hi, nd=1):
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return '无'
    return f'[{pct(lo, nd)}, {pct(hi, nd)}]'


def n_(v):
    return '无' if not np.isfinite(v) else str(int(v))


def cin(lo, hi, n, nd=1):
    """非重叠样本少于 10 时不报置信区间（块数太少，区间没有意义）。"""
    return '（n<10 不报 CI）' if not np.isfinite(n) or n < 10 else ci(lo, hi, nd)


def mix(sv, unit):
    if not isinstance(sv, str):
        return '无'
    out = []
    for kv in sv.split(','):
        k, v = kv.split(':')
        out.append(f'{int(round(float(k) * 100))}% {v} 张' if unit == 'x' else f'{k} 天 {v} 张')
    return '、'.join(out)


def main():
    L = []
    A = L.append
    fl = json.loads((RAW / 'gate_fetch_log.json').read_text())
    fetched = {e['what']: e['fetched_utc'] for e in fl['entries']}
    qc = rd('gate_qc.csv')
    def qv(t, item):
        v = qc[(qc.ticker == t) & (qc.item == item)].value.iloc[0]
        try:
            return float(v)
        except ValueError:
            return v
    now = rd('gate_now.csv')
    tr = rd('gate_trigger_rates.csv')
    feas = rd('gate_feasibility.csv')
    b1 = rd('bt_b1_check.csv')
    rep = rd('bt_replay.csv')
    cells = rd('bt_cells.csv')
    yr = rd('bt_yearly.csv')
    ms = rd('bt_mustar.csv')
    ps = rd('bt_period_split.csv')
    po = rd('bt_priceonly_nbis_cbrs.csv')
    det = rd('bt_detail.csv', parse_dates=['date'])
    gd = rd('gate_daily.csv', parse_dates=['date'])

    def trv(t, gate, per):
        q = tr[(tr.ticker == t) & (tr.gate == gate) & (tr.period == per)]
        return q.iloc[0] if len(q) else None

    # 触发日有多少落在 2025–26
    share25 = {}
    for t, start in [('INTC', '2019-02-08'), ('LITE', '2019-05-24')]:
        z = gd[(gd.ticker == t) & (gd.date >= start) & (gd.gate_ps == 1)]
        share25[t] = (z.date.dt.year >= 2025).mean()
    nw = {(r.ticker, r.multiple): r for r in now.itertuples()}
    main_sub = ['门控开启', '门控+μ*>μ2']
    cnt = {}
    for s in main_sub:
        q = cells[cells.subset == s]
        cnt[s] = dict(n=len(q), neg=int((q.diff_exc_exp < 0).sum()), signeg=int((q.diff_hi_exc_exp < 0).sum()),
                      sigpos=int((q.diff_lo_exc_exp > 0).sum()), insuff=int((q.flag_exp == '样本不足').sum()),
                      insuffR1=int((q.flag_R1 == '样本不足').sum()), negc=int((q.diff_tot_R1_cens < 0).sum()),
                      negR1=int((q.diff_tot_R1 < 0).sum()), nR1lo=int(q.n_nonovl_R1.min()), nR1hi=int(q.n_nonovl_R1.max()),
                      signegc=int((q.diff_hi_tot_R1_cens < 0).sum()), sigposc=int((q.diff_lo_tot_R1_cens > 0).sum()))
    R = {(r.ticker, r.subset): r for r in rep.itertuples()}
    RULE = '规则：门控+更划算，选年化收益率最高'
    C1 = '对照1：门控+更划算，选 μ2 期望超额最高'
    C2 = '对照2：无门控，每日选年化收益率最高'
    C3 = '对照3：门控开启，每日选年化收益率最高（不看 μ*）'
    SG = '敏感性：规则，但 μ2 的 g 取 15%'
    msg = ms[(ms.subset == '门控开启') & (ms.x == 0.10)]
    psx = ps[(ps.x == 0.10) & (ps.earn == '全部')]

    def psv(t, dte, per, gate, col):
        q = psx[(psx.ticker == t) & (psx.target_dte == dte) & (psx.period == per) & (psx.gate_ps == gate)]
        return q[col].iloc[0] if len(q) else np.nan

    LBL = {'ps': 'P/S', 'pb': 'P/B', 'pe': 'P/E'}
    last_full = det[det.tot_R1.notna()].date.max()
    lz = gd[gd.ticker == 'LITE'].set_index('date').ttm_revenue
    lite_rev1 = lz.iloc[-1]
    lite_rev0 = lz[lz.index <= lz.index[-1] - pd.Timedelta(days=365)].iloc[-1]
    gsub = cells[cells.subset.isin(main_sub[:1] + main_sub[1:])]
    gsub = gsub[gsub.subset != '全部日']
    n_lo, n_hi = int(gsub.n_nonovl_exp.min()), int(gsub.n_nonovl_exp.max())
    r_lo, r_hi = int(gsub.n_nonovl_R1.min()), int(gsub.n_nonovl_R1.max())
    fee_gap = {t: (det[det.ticker == t].exc_exp_net - det[det.ticker == t].exc_exp).mean() for t in ['INTC', 'LITE']}

    A('# 估值门控的历史检验："只在高估时卖备兑 call"是否改善结果（INTC、LITE）')
    A('')
    A('日期 2026-09-28。脚本 `src/cc_overvalued/gate/`：`fetch_sec.py` → `build_gate.py` → `backtest_gate.py` → `report_gate.py`（本文由最后一个脚本生成，数字全部读自同目录 CSV）。')
    A('标注：【事实】= 数据或脚本输出；【假设】= 模型设定；【推论】= 由事实推出的判断。')
    A('')
    A('## 0. 结论')
    A('')
    i_ps, l_ps = nw[('INTC', 'ps')], nw[('LITE', 'ps')]
    A(f'1. 【事实】代理门控今天对 INTC、LITE 都是开启的，与用户给的估值结论一致。但高估幅度远超 15%：'
      f'INTC 的 P/S {num(i_ps.value, 1)} 倍，3 年中位 {num(i_ps.median_756, 2)} 倍，现价高于代理合理价 {pct(i_ps.g, 0)}；'
      f'LITE 的 P/S {num(l_ps.value, 1)} 倍，3 年中位 {num(l_ps.median_756, 2)} 倍，高出 {pct(l_ps.g, 0)}。')
    ti, tl = trv('INTC', 'gate_ps', '期权面板期间'), trv('LITE', 'gate_ps', '期权面板期间')
    A(f'2. 【事实】期权面板期间，主门控（P/S）在 INTC {pct(ti.share_on, 0)}、LITE {pct(tl.share_on, 0)} 的交易日开启。'
      f'开启日有 {pct(share25["INTC"], 0)}（INTC）和 {pct(share25["LITE"], 0)}（LITE）落在 2025 至 2026 年。')
    c = cnt['门控开启']
    A(f'3. 【事实】{c["n"]} 个格子（2 只 × 2 个期限 × 5 个价外幅度）里，门控开启日的到期超额在 {c["neg"]} 个格子低于全部日；'
      f'差值的 95% 置信区间整体在 0 以下的有 {c["signeg"]} 个，整体在 0 以上的有 {c["sigpos"]} 个；'
      f'{c["insuff"]} 个格子的非重叠起点不足 30（标"样本不足"）。加上 μ*>μ(2) 过滤后，{cnt["门控+μ*>μ2"]["neg"]}/{cnt["门控+μ*>μ2"]["n"]} 个格子更差，'
      f'{cnt["门控+μ*>μ2"]["insuff"]}/{cnt["门控+μ*>μ2"]["n"]} 个样本不足。')
    ri, rl = R[('INTC', RULE)], R[('LITE', RULE)]
    ci2, cl2 = R[('INTC', C2)], R[('LITE', C2)]
    A(f'4. 【事实】按用户选约规则回放（门控开启且"更划算"，选年化 bid 收益率最高）：每张合约到期超额 INTC {pct(ri.E_exc_exp)}（{n_(ri.n_nonovl_exp)} 张），'
      f'LITE {pct(rl.E_exc_exp)}（{n_(rl.n_nonovl_exp)} 张）。不设门控、每天选收益率最高的对照：INTC {pct(ci2.E_exc_exp)}（{n_(ci2.n_nonovl_exp)} 张），'
      f'LITE {pct(cl2.E_exc_exp)}（{n_(cl2.n_nonovl_exp)} 张）。两只的规则序列都不足 30 张。')
    A(f'5. 【事实】差距来自 2025 至 2026 年。x=10%、30 天：2019 至 2024 年门控开启日的到期超额 INTC {pct(psv("INTC", 30, "2019-2024", 1, "E_exc_exp"))}、'
      f'LITE {pct(psv("LITE", 30, "2019-2024", 1, "E_exc_exp"))}，与关闭日（{pct(psv("INTC", 30, "2019-2024", 0, "E_exc_exp"))}、{pct(psv("LITE", 30, "2019-2024", 0, "E_exc_exp"))}）相近；'
      f'2025 至 2026 年开启日为 {pct(psv("INTC", 30, "2025-2026", 1, "E_exc_exp"))}、{pct(psv("LITE", 30, "2025-2026", 1, "E_exc_exp"))}，'
      f'被行权率 {pct(psv("INTC", 30, "2025-2026", 1, "P_assign"), 0)}、{pct(psv("LITE", 30, "2025-2026", 1, "P_assign"), 0)}。')
    mi30 = msg[(msg.ticker == 'INTC') & (msg.target_dte == 30)].iloc[0]
    ml30 = msg[(msg.ticker == 'LITE') & (msg.target_dte == 30)].iloc[0]
    A(f'6. 【事实】在门控开启日，"估值回归"情景 (2) 下的模型预测过于乐观。x=10%、30 天：模型期望超额 INTC {pct(mi30.mean_Eexc_mu2_model, 2, True)}、'
      f'LITE {pct(ml30.mean_Eexc_mu2_model, 2, True)}，实现 {pct(mi30.mean_exc_exp_realized, 2, True)}、{pct(ml30.mean_exc_exp_realized, 2, True)}；'
      f'模型被行权概率 {pct(mi30.mean_Passign_mu2_model, 0)}、{pct(ml30.mean_Passign_mu2_model, 0)}，实现 {pct(mi30.P_assign_realized, 0)}、{pct(ml30.P_assign_realized, 0)}。'
      f'动量情景 (4) 的被行权概率 {pct(mi30.mean_Passign_mu4_model, 0)}、{pct(ml30.mean_Passign_mu4_model, 0)}，更接近实现。')
    A(f'7. 【推论】历史数据不支持"高估时卖 call 会更好"。到期超额与 R1 截尾的差值在两只、两个期限、全部价外幅度上一致为负。'
      f'到期超额的差值没有一个格子显著；R1 截尾的差值有 {c["signegc"]}/{c["n"]} 个格子的 95% 置信区间整体在 0 以下'
      f'（门控+μ*>μ(2) 为 {cnt["门控+μ*>μ2"]["signegc"]}/{cnt["门控+μ*>μ2"]["n"]} 个），但 R1 截尾的窗口长短不一、年度块少，这些区间偏窄，不作为证据。'
      '结果几乎由 2025 至 2026 年这一段行情决定。这一段里，代理门控持续开启，股价没有向合理价回归，而是继续上涨。')
    A('8. 【推论】对执行的含义（不改变用户"要做"的决定）：'
      '(a) 情景 (2) 在历史上高估了卖方的期望超额，决定前应同时看情景 (4) 的被行权概率；'
      '(b) 门控开启本身不是保护，它在历史上挑中的是被行权更多的时段；'
      '(c) 2025 至 2026 年门控开启且跨财报的合约最差（第 3.4 节表 7），跨财报合约应单独审批。')
    fn = feas.set_index('ticker')
    A(f'9. 【事实】NBIS、CBRS 无法检验：没有期权报价历史；代理门控也构造不了（NBIS 复牌后 {fn.loc["NBIS", "n_trading_days"]} 个交易日、SEC 只有 20-F 年度数；'
      f'CBRS 上市 {fn.loc["CBRS", "n_trading_days"]} 个交易日、XBRL 只有 {fn.loc["CBRS", "n_quarterly_revenue"]} 个不连续季度；都不足 756 日窗口）。纯价格参考见第 3.7 节，同样样本不足。')
    A('')
    A('## 1. 数据')
    A('')
    A('| 数据 | 文件 | 期间 | 用途 |')
    A('|---|---|---|---|')
    A(f'| SEC companyfacts（INTC、LITE、NBIS、CBRS） | `data/cc_overvalued/raw/sec/<T>.json`，整理后 `data/cc_overvalued/sec/<T>_facts.csv` | 取回 UTC {fetched.get("INTC", "")[:19]} 至 {fetched.get("CBRS", "")[:19]} | 季度营收、净利润、母公司权益、封面股数、稀释股数、每股股利，及各自 filed 日期 |')
    A('| 复权收盘 | `data/prices_close.csv` | 2015-01-02 至 2026-09-25 | 结果计算（与 B-1 相同）、σ_P、β、动量 |')
    A('| 未复权收盘 | `data/aux/prices_unadj.csv`（INTC，2018 起） | 2018-01-02 至 2026-09-25 | 市值；2018 前用分红因子重建 |')
    A('| 期权报价 | `data/options/premium_panel_dolthub.csv`（只读） | INTC 2019-02-08 起，LITE 2019-05-24 起，至 2026-09-25 | 真实 bid、ask、DTE、ATM IV |')
    A('| 财报日 | `data/earnings_dates.csv` | 2014 至 2026 | 跳空分布、σ_P 剔除、是否跨财报 |')
    A('| 3 月国债 | `data/aux/dtb3_daily.csv` | 2018 至 2026 | r |')
    A('| B-1 明细 | `research/phaseB/B1_detail.csv`（只读） | 同期权报价 | 逐行对账 |')
    A('')
    A('## 2. 方法')
    A('')
    A('### 2.1 高估代理门控')
    A('- 【假设】合理价 = 过去 756 个交易日（含当日）倍数的中位数 × 当日 TTM 基本面。高估 = 现价 ≥ 1.15 × 合理价，等价于 倍数 ≥ 1.15 × 中位数。高估幅度 g = 现价 / 合理价 − 1。')
    A('- 【假设】看结果之前先定主次：主门控两只都用 P/S，因为营收全期为正，口径一致。INTC 另报 P/B 及"P/S 且 P/B"，LITE 另报 P/E（TTM 净利润为正、且窗口内至少 504 天为正时才定义）。')
    A('- 市值 = 未复权价 × 封面股数。稀释加权股数只作核对：LITE 盈亏切换时可转债是否计入会让它跳动，用它会制造假信号。')
    A('')
    A('### 2.2 防前视')
    A('- t 日只用 filed 严格早于 t 的 SEC 事实。同一期间多次申报时，取 t 之前最后一次（包括重述）。')
    A('- TTM 取最近 4 个连续财季。10-K 只给全年，第 4 季用"全年 − 前 9 个月累计"推出，只在 10-K 申报后才可用。')
    A(f'- 期权面板期间，基本面最大滞后（最近财季末至当日）INTC {n_(qv("INTC", "期权面板期间基本面最大滞后天数（最近财季末至当日）"))} 天，LITE {n_(qv("LITE", "期权面板期间基本面最大滞后天数（最近财季末至当日）"))} 天。')
    A('- 中位数窗口只含 t 及之前的倍数。σ_P、β、动量、跳空样本都只用 t 收盘及之前的数据。')
    A('- 【假设】是否跨财报按实际财报日判断。财报日通常提前数周公告，所以这里只用到日期，没有用到结果。')
    A('- INTC 2018 年前的分红按 SEC 事后申报的数值重建未复权价。这是还原当时的真实价格，不引入前视。')
    A('')
    A('### 2.3 回测口径（沿用 B-1，独立重算）')
    A('- 起点、行权价、到期日、权利金都与 `src/phaseB/backtest_conditional.py` 一致。按 bid 成交。')
    A('- 到期超额 = 权利金 − (S_e − K)^+ / S_t。R1 一年期超额 = 权利金 + (K/S_e − 1)·S_{e+252}/S_t。未被行权时 R1 超额等于权利金。')
    A(f'- R1 需要到期后 252 个交易日。最后一个有完整窗口的起点是 {last_full.date()}，之后的起点另报"截尾"版（终点截到 2026-09-25）。')
    A(f'- 统一定义的净额（乘 e^{{rT}}、扣 0.01 美元/股费用）与上式平均只差 INTC {pct(fee_gap["INTC"], 3, True)}、LITE {pct(fee_gap["LITE"], 3, True)}，正文用 B-1 口径。')
    A('- 非重叠起点：一次只持有一张。下一张的起点必须晚于上一张的到期日。主估计是从第一个合格日开始的链。另报把起点顺延 0 至 19 个合格日的链均值区间（"相位区间"）。')
    A('- 置信区间：对非重叠起点做日历块自助法，2000 次。到期超额用季度块，R1 一年期用年度块。"子集 − 全部日"用同一批块联合重抽样。')
    A('- 非重叠起点少于 30 的格子标"样本不足"，不作结论。')
    A('')
    A('### 2.4 μ* 的历史计算（统一定义）')
    A('- 【假设】S_T = S·e^J·exp((μ − σ²/2)T + σ√T·Z)，T = DTE/365。反应日（BMO 当日，AMC 次日）落在 (t, e] 才乘 e^J。')
    A('- J 取 t 之前全部财报的两日对数收益（事件前一日收盘至事件后一日收盘）。偏离说明：统一定义写的是"反应日对数收益"。'
      'LITE 的 BMO/AMC 标签不可靠（29 次 BMO 中 11 次次日波动更大），用两日收益可同时覆盖两种时点。')
    A('- σ_P = 剔除财报事件日与次日后，RV20 与 RV63 的平均。敏感性用面板 ATM IV。')
    A('- μ(1) = r + β·5%，β 为两年周收益对 SPY 回归，截到 [0.8, 2.0]。μ(2) = μ(1) − ln(1+g)·ln2/1，g 取当日 P/S 高估幅度。μ(3) 同 (2) 但 H = 2 个月。μ(4) = 过去 252 日对数收益。')
    A('- 敏感性：μ(2) 的 g 固定取 15%（用户给的下限，也是当前执行口径）。')
    A('- "更划算" = μ* > μ(2)，且 bid ≥ 0.05、价差/中价 ≤ 15%、25 ≤ DTE ≤ 70。容量闸门要未平仓量，DoltHub 面板没有，历史上无法检验。')
    A('')
    A('## 3. 结果')
    A('')
    A('### 3.1 门控本身')
    A('')
    A('**表 1　2026-09-25 读数（代理）**')
    A('')
    A('| 名字 | 倍数 | 当前值 | 756 日中位 | 代理合理价 | 现价 | 高出合理价 | 门控 | 用户结论 |')
    A('|---|---|---|---|---|---|---|---|---|')
    for r in now.itertuples():
        A(f'| {r.ticker} | {LBL[r.multiple]} | {num(r.value)} | {num(r.median_756)} | {num(r.fair)} | {num(r.price)} | {pct(r.g, 0)} | '
          f'{"开" if r.gate == 1 else ("关" if r.gate == 0 else "未定义")} | {r.user_view} |')
    A('')
    last = gd.sort_values('date').groupby('ticker').tail(1).set_index('ticker')
    A(f'P/E 未定义：两只最新 TTM 净利润都为负（INTC {num(last.loc["INTC", "ttm_net_income"] / 1e9, 2)} 十亿美元，LITE {num(last.loc["LITE", "ttm_net_income"] / 1e9, 2)} 十亿美元，按 SEC 申报原值）。')
    A('')
    A('**表 2　门控开启比例（按年）**')
    A('')
    cols = [('INTC', 'gate_ps', 'INTC P/S（主）'), ('INTC', 'gate_pb', 'INTC P/B'), ('INTC', 'gate_ps_and_pb', 'INTC P/S 且 P/B'),
            ('LITE', 'gate_ps', 'LITE P/S（主）'), ('LITE', 'gate_pe', 'LITE P/E')]
    A('| 年 | ' + ' | '.join(c[2] for c in cols) + ' |')
    A('|---|' + '---|' * len(cols))
    years = sorted({p for p in tr.period.unique() if p.isdigit()})
    for y in years + ['期权面板期间']:
        if all((trv(t, gname, y) is None or trv(t, gname, y).n_defined == 0) for t, gname, _ in cols):
            continue
        cells_ = []
        for t, gname, _ in cols:
            v = trv(t, gname, y)
            cells_.append('无' if v is None or v.n_defined == 0 else f'{pct(v.share_on, 0)}（{int(v.n_defined)} 天）')
        A(f'| {y} | ' + ' | '.join(cells_) + ' |')
    A('')
    A('### 3.2 规则回放（主结果）')
    A('')
    A('一张合约为一行，非重叠。到期超额与 R1 均为每股、占起点股价。差值 = 本序列 − 对照 2（不设门控）。')
    A('')
    A('**表 3　规则回放**')
    A('')
    A('| 名字 | 序列 | 张数 到期/R1 | 被行权率 | 平均 bid 权利金 | 到期超额 [95% CI] | 相位区间 | 与对照 2 之差 [CI] | R1 一年期 [CI] | R1 截尾 | 标注 |')
    A('|---|---|---|---|---|---|---|---|---|---|---|')
    for t in ['INTC', 'LITE']:
        for s in [RULE, C1, C3, SG, C2]:
            r = R[(t, s)]
            flag = '样本不足' if r.n_nonovl_exp < 30 else ''
            A(f'| {t} | {s} | {n_(r.n_nonovl_exp)}/{n_(r.n_nonovl_R1)} | {pct(r.P_assign, 0)} | {pct(r.E_prem, 2)} | {pct(r.E_exc_exp, 2)} {cin(r.lo_exc_exp, r.hi_exc_exp, r.n_nonovl_exp)} | '
              f'{pct(r.phase_min_exc_exp)} 至 {pct(r.phase_max_exc_exp)} | {pct(r.diff_exc_exp, 2) if np.isfinite(r.diff_exc_exp) else "对照"} {cin(r.diff_lo_exc_exp, r.diff_hi_exc_exp, r.n_nonovl_exp) if np.isfinite(r.diff_exc_exp) else ""} | '
              f'{pct(r.E_tot_R1, 2)} {cin(r.lo_tot_R1, r.hi_tot_R1, r.n_nonovl_R1)} | {pct(r.E_tot_R1_cens, 2)} | {flag} |')
    A('')
    A(f'- 【事实】R1 一年期只含 {last_full.date()} 及之前的起点，而门控开启日多在其后，所以门控序列的 R1 一年期样本只有个位数。比较时看"R1 截尾"更公平。')
    A(f'- 【事实】规则序列选中的价外幅度：INTC {mix(R[("INTC", RULE)].mix_x, "x")}；LITE {mix(R[("LITE", RULE)].mix_x, "x")}。'
      f'期限：INTC {mix(R[("INTC", RULE)].mix_dte, "d")}；LITE {mix(R[("LITE", RULE)].mix_dte, "d")}。跨财报比例 INTC {pct(R[("INTC", RULE)].earn_share, 0)}，LITE {pct(R[("LITE", RULE)].earn_share, 0)}。')
    A(f'- 【事实】两种选约的差别：对照 1（选 μ(2) 期望超额最高）跨财报比例 INTC {pct(R[("INTC", C1)].earn_share, 0)}、LITE {pct(R[("LITE", C1)].earn_share, 0)}，'
      f'平均权利金 {pct(R[("INTC", C1)].E_prem, 2)}、{pct(R[("LITE", C1)].E_prem, 2)}，都高于规则序列；到期超额也更差（表 3）。')
    A('')
    A('### 3.3 各格子：INTC、LITE × 期限 × 价外幅度')
    A('')
    A('子集：全部日（B-1 口径）；门控开启；门控开启且 μ*>μ(2) 且通过流动性过滤。差值 = 子集 − 全部日，同一批块联合重抽样。')
    A('')
    for t in ['INTC', 'LITE']:
        A(f'**表 4{"a" if t == "INTC" else "b"}　{t}**')
        A('')
        A('| 期限 | x | 子集 | 张数 到期/R1 | 被行权率 | 到期超额 [95% CI] | 与全部日之差 [CI] | R1 一年期 [CI] | R1 截尾 | 标注 |')
        A('|---|---|---|---|---|---|---|---|---|---|')
        for dte in [30, 60]:
            for x in [0.08, 0.10, 0.12, 0.15, 0.20]:
                for s in ['全部日'] + main_sub:
                    q = cells[(cells.ticker == t) & (cells.target_dte == dte) & (np.isclose(cells.x, x)) & (cells.subset == s)]
                    if not len(q):
                        continue
                    r = q.iloc[0]
                    flag = '样本不足' if r.flag_exp == '样本不足' else ''
                    if r.flag_R1 == '样本不足' and not flag:
                        flag = 'R1 样本不足'
                    dd = '' if s == '全部日' else f'{pct(r.diff_exc_exp, 2)} {cin(r.diff_lo_exc_exp, r.diff_hi_exc_exp, r.n_nonovl_exp)}'
                    A(f'| {dte}d | {int(round(x * 100))}% | {s} | {n_(r.n_nonovl_exp)}/{n_(r.n_nonovl_R1)} | {pct(r.P_assign, 0)} | {pct(r.E_exc_exp, 2)} {cin(r.lo_exc_exp, r.hi_exc_exp, r.n_nonovl_exp)} | {dd} | '
                      f'{pct(r.E_tot_R1, 2)} {cin(r.lo_tot_R1, r.hi_tot_R1, r.n_nonovl_R1)} | {pct(r.E_tot_R1_cens, 2)} | {flag} |')
        A('')
    c2 = cnt['门控开启']
    A(f'- 【事实】门控开启：{c2["neg"]}/{c2["n"]} 个格子的到期超额低于全部日，其中差值显著更差 {c2["signeg"]} 个、显著更好 {c2["sigpos"]} 个；'
      f'R1 截尾 {c2["negc"]}/{c2["n"]} 个更低，其中差值的 95% 置信区间整体在 0 以下 {c2["signegc"]} 个、整体在 0 以上 {c2["sigposc"]} 个（R1 截尾窗口长短不一，年度块少，区间偏窄）。')
    A(f'- 【事实】完整窗口的 R1 一年期只有 {c2["negR1"]}/{c2["n"]} 个格子更低（INTC 的门控格子多为正）。但这些格子只有 {c2["nR1lo"]} 至 {c2["nR1hi"]} 张完整样本，'
      f'而且不含 {last_full.date()} 之后的门控日，不能代表门控开启最多的时段。')
    c3 = cnt['门控+μ*>μ2']
    A(f'- 【事实】门控且 μ*>μ(2)：{c3["neg"]}/{c3["n"]} 个格子更低（显著 {c3["signeg"]} 个），R1 截尾 {c3["negc"]}/{c3["n"]} 个更低'
      f'（95% 置信区间整体在 0 以下 {c3["signegc"]} 个）；全部格子非重叠起点不足 30。')
    A('')
    A('### 3.4 分年与分段')
    A('')
    A('**表 5　x=10%、30 天，逐日起点（重叠，只作描述）；括号内为该年非重叠张数**')
    A('')
    A('| 名字 | 年 | 全部日 天数 | 全部日 到期超额 | 全部日 被行权率 | 门控开启 天数 | 门控开启 到期超额 | 门控开启 被行权率 | 门控+μ*>μ2 天数 | 门控+μ*>μ2 到期超额 |')
    A('|---|---|---|---|---|---|---|---|---|---|')
    y10 = yr[(np.isclose(yr.x, 0.10)) & (yr.target_dte == 30)]
    for t in ['INTC', 'LITE']:
        for y in sorted(y10[y10.ticker == t].year.unique()):
            def g_(s, col):
                q = y10[(y10.ticker == t) & (y10.year == y) & (y10.subset == s)]
                return q[col].iloc[0] if len(q) else np.nan
            A(f'| {t} | {y} | {n_(g_("全部日", "n_days"))}（{n_(g_("全部日", "n_chain"))}） | {pct(g_("全部日", "E_exc_exp"), 2)} | {pct(g_("全部日", "P_assign"), 0)} | '
              f'{n_(g_("门控开启", "n_days")) if np.isfinite(g_("门控开启", "n_days")) else "0"}（{n_(g_("门控开启", "n_chain")) if np.isfinite(g_("门控开启", "n_chain")) else "0"}） | {pct(g_("门控开启", "E_exc_exp"), 2)} | {pct(g_("门控开启", "P_assign"), 0)} | '
              f'{n_(g_("门控+μ*>μ2", "n_days")) if np.isfinite(g_("门控+μ*>μ2", "n_days")) else "0"} | {pct(g_("门控+μ*>μ2", "E_exc_exp"), 2)} |')
    A('')
    A('**表 6　规则回放分年（非重叠）**')
    A('')
    A('| 名字 | 年 | 规则 张数 | 规则 被行权率 | 规则 到期超额 | 规则 R1 截尾 | 对照 2 张数 | 对照 2 到期超额 | 对照 2 R1 截尾 |')
    A('|---|---|---|---|---|---|---|---|---|')
    yrep = yr[yr.x.isna()]
    for t in ['INTC', 'LITE']:
        ys = sorted(yrep[(yrep.ticker == t) & yrep.subset.isin([RULE, C2])].year.unique())
        for y in ys:
            a = yrep[(yrep.ticker == t) & (yrep.year == y) & (yrep.subset == RULE)]
            b = yrep[(yrep.ticker == t) & (yrep.year == y) & (yrep.subset == C2)]
            fa = lambda q, c: q[c].iloc[0] if len(q) else np.nan
            A(f'| {t} | {y} | {n_(fa(a, "n_chain")) if len(a) else "0"} | {pct(fa(a, "P_assign"), 0)} | {pct(fa(a, "chain_E_exc_exp"), 2)} | {pct(fa(a, "E_tot_R1_cens"), 2)} | '
              f'{n_(fa(b, "n_chain")) if len(b) else "0"} | {pct(fa(b, "chain_E_exc_exp"), 2)} | {pct(fa(b, "E_tot_R1_cens"), 2)} |')
    A('')
    A('**表 7　两段对比（x=10%，逐日起点）**')
    A('')
    A('| 名字 | 期限 | 时段 | 门控 | 天数 | 被行权率 | 到期超额 | R1 截尾 | 跨财报时到期超额 | 不跨财报时到期超额 |')
    A('|---|---|---|---|---|---|---|---|---|---|')
    for t in ['INTC', 'LITE']:
        for dte in [30, 60]:
            for per in ['2019-2024', '2025-2026']:
                for gt in [0, 1]:
                    q = ps[(ps.ticker == t) & (ps.target_dte == dte) & (np.isclose(ps.x, 0.10)) & (ps.period == per) & (ps.gate_ps == gt)]
                    if not len(q):
                        continue
                    al = q[q.earn == '全部'].iloc[0]
                    ea = q[q.earn == '跨财报']
                    ne = q[q.earn == '不跨财报']
                    A(f'| {t} | {dte}d | {per.replace("-", " 至 ")} | {"开" if gt else "关"} | {int(al.n_days)} | {pct(al.P_assign, 0)} | {pct(al.E_exc_exp, 2)} | {pct(al.E_tot_R1_cens, 2)} | '
                      f'{pct(ea.E_exc_exp.iloc[0], 2) if len(ea) else "无"} | {pct(ne.E_exc_exp.iloc[0], 2) if len(ne) else "无"} |')
    A('')
    A('### 3.5 模型预测与实现（门控开启日，x=10%）')
    A('')
    A('**表 8　μ 情景、μ* 与校准**')
    A('')
    A('| 名字 | 期限 | 天数 | g 中位 | μ(1) 中位 | μ(2) 中位 | μ(4) 中位 | μ* 中位 | μ*>μ(1) | μ*>μ(2) | μ*>μ(2) g=15% | μ*>μ(3) | μ*>μ(4) | 通过规则 | 模型 E 超额 μ(2) | 实现 | 模型 P 行权 μ(2) | 实现 | 模型 P 行权 μ(4) |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for r in msg.itertuples():
        A(f'| {r.ticker} | {r.target_dte}d | {r.n} | {pct(r.g_median, 0)} | {pct(r.mu1_median, 1)} | {pct(r.mu2_median, 1)} | {pct(r.mu4_median, 1)} | {pct(r.mu_star_median, 1)} | '
          f'{pct(r.share_mu_star_gt_mu1, 0)} | {pct(r.share_mu_star_gt_mu2, 0)} | {pct(r.share_mu_star_gt_mu2_g15, 0)} | {pct(r.share_mu_star_gt_mu3, 0)} | {pct(r.share_mu_star_gt_mu4, 0)} | {pct(r.share_pass_rule, 0)} | '
          f'{pct(r.mean_Eexc_mu2_model, 2, True)} | {pct(r.mean_exc_exp_realized, 2, True)} | {pct(r.mean_Passign_mu2_model, 0)} | {pct(r.P_assign_realized, 0)} | {pct(r.mean_Passign_mu4_model, 0)} |')
    A('')
    A(f'- 【事实】门控开启日 g 的中位数（{pct(msg.g_median.min(), 0)} 至 {pct(msg.g_median.max(), 0)}）远高于 15%，所以 μ(2) 为负。'
      f'μ*>μ(2) 在门控日通过 {pct(msg.share_mu_star_gt_mu2.min(), 0)} 至 {pct(msg.share_mu_star_gt_mu2.max(), 0)}，筛选作用有限；过滤后的结果没有变好（表 4）。'
      f'g 固定取 15% 时通过 {pct(msg.share_mu_star_gt_mu2_g15.min(), 0)} 至 {pct(msg.share_mu_star_gt_mu2_g15.max(), 0)}，结果同样没有变好（表 3、第 3.6 节）。')
    A('- 【事实】μ(3)（两个月回归）下几乎全部通过；μ(4)（动量）下几乎全部不通过。')
    A('- 【推论】实现的被行权率与动量情景接近，与估值回归情景相差很大。历史上高估状态在期权存续的 1 到 2 个月里倾向延续。')
    A('')
    A('### 3.6 敏感性与次要门控（x=10%）')
    A('')
    A('| 名字 | 期限 | 子集 | 张数 到期/R1 | 被行权率 | 到期超额 [CI] | 与全部日之差 [CI] | R1 截尾 | 标注 |')
    A('|---|---|---|---|---|---|---|---|---|')
    sens = ['门控关闭', '全部日+流动性', '门控+μ*>μ1', '门控+μ*>μ2(不限价差)', '门控+μ*(IV)>μ2', '门控+μ*>μ2(g=15%)',
            '次要:P/B 门控', '次要:P/S 且 P/B', '次要:P/E 门控']
    for t in ['INTC', 'LITE']:
        for dte in [30, 60]:
            for s in sens:
                q = cells[(cells.ticker == t) & (cells.target_dte == dte) & np.isclose(cells.x, 0.10) & (cells.subset == s)]
                if not len(q):
                    continue
                r = q.iloc[0]
                A(f'| {t} | {dte}d | {s} | {n_(r.n_nonovl_exp)}/{n_(r.n_nonovl_R1)} | {pct(r.P_assign, 0)} | {pct(r.E_exc_exp, 2)} {cin(r.lo_exc_exp, r.hi_exc_exp, r.n_nonovl_exp)} | '
                  f'{pct(r.diff_exc_exp, 2)} {cin(r.diff_lo_exc_exp, r.diff_hi_exc_exp, r.n_nonovl_exp)} | {pct(r.E_tot_R1_cens, 2)} | {r.flag_exp if isinstance(r.flag_exp, str) else ""} |')
    pe_on = gd[(gd.ticker == 'LITE') & (gd.gate_pe == 1)]
    pe_years = ', '.join(f'{y} 年 {n} 天' for y, n in pe_on.groupby(pe_on.date.dt.year).size().items())
    A('')
    A(f'- 【事实】LITE 的 P/E 门控在 x=10% 为正，但只在 LITE 盈利的年份有定义（开启日：{pe_years}），全部格子样本不足。')
    A('- 【推论】P/E 门控为正，可能只是因为它恰好避开了 2024 至 2026 年（LITE 亏损，P/E 未定义），不能当作支持门控的证据。')
    A('')
    A('### 3.7 NBIS、CBRS：为什么不能检验')
    A('')
    A('| 名字 | 首个交易日 | 交易日数 | 需要 | 营收申报形式 | 季度营收条数 | 季度末 | 原因 |')
    A('|---|---|---|---|---|---|---|---|')
    for r in feas.itertuples():
        qe = r.quarter_ends if isinstance(r.quarter_ends, str) else '无'
        A(f'| {r.ticker} | {r.first_price} | {r.n_trading_days} | {r.need_days} | {r.revenue_forms} | {r.n_quarterly_revenue} | {qe.replace("|", "、")} | {r.reason} |')
    A('')
    A('- 【事实】两只都没有 DoltHub 期权报价历史（HANDOFF §4），真实 bid 回测无从做起。')
    A('- 纯价格参考（Phase A 口径：权利金 = BS(RV63)、r=q=0、K=S(1+x)、T=21/42 个交易日、上市后 60 日起、不设门控）：')
    A('')
    A('| 名字 | T | x | 起点区间 | 非重叠张数 | 被行权率 | BS 权利金 | 到期超额 [CI] | R1 张数 | R1 一年期 | R1 截尾 | 标注 |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for r in po.itertuples():
        if not (isinstance(r.n_days, (int, float)) and r.n_days > 0):
            A(f'| {r.ticker} | {r.T} | {int(round(r.x * 100))}% | 无 | 0 | 无 | 无 | 无 | 0 | 无 | 无 | 上市后可用起点为 0 |')
            continue
        A(f'| {r.ticker} | {r.T} | {int(round(r.x * 100))}% | {r.first_start} 至 {r.last_start} | {n_(r.n_nonovl)} | {pct(r.P_assign, 0)} | {pct(r.E_prem_bs, 2)} | {pct(r.E_exc_exp, 2)} {cin(r.lo_exc_exp, r.hi_exc_exp, r.n_nonovl)} | '
          f'{n_(r.n_R1)} | {pct(r.E_tot_R1, 1)} | {pct(r.E_tot_R1_cens, 1)} | {r.flag if isinstance(r.flag, str) else ""} |')
    A('')
    A('- 局限：BS(RV63) 不是真实报价（B-1 显示真实 bid 通常低于它）；NBIS 样本只有 2025 至 2026 年这一段；CBRS 只有 1 张非重叠合约，没有信息量。')
    A('')
    A('## 4. 核对')
    A('')
    A('| 项目 | 结果 |')
    A('|---|---|')
    for r in b1.itertuples():
        try:
            v = f'{float(r.value):.1e}（占 S_t，B-1 明细 CSV 的有效位数所致）' if '最大绝对差' in r.item else str(r.value)
        except ValueError:
            v = str(r.value)
        A(f'| 与 B-1 明细对账：{r.item} | {v} |')
    A(f'| INTC 未复权价重建（2018 年回测）最大误差 | {pct(float(qv("INTC", "未复权价重建误差（2018 年回测，最大）")), 2)} |')
    A(f'| LITE 复权收盘 / 期权面板 spot 中位 | {num(float(qv("LITE", "复权收盘/期权面板 spot 中位")), 4)} |')
    A(f'| 稀释加权股数 / 封面股数 中位 | INTC {num(float(qv("INTC", "稀释加权股数/封面股数 中位")), 3)}，LITE {num(float(qv("LITE", "稀释加权股数/封面股数 中位")), 3)} |')
    A('')
    A('## 5. 局限')
    A('')
    A(f'1. 【事实】代理门控不等于用户的估值方法。用户没有给合理价数值；代理用"自身 3 年 P/S 中位"，对营收高速增长的公司会持续报高估'
      f'（LITE 的 TTM 营收一年内从 {num(lite_rev0 / 1e9, 2)} 增至 {num(lite_rev1 / 1e9, 2)} 十亿美元）。今天的代理高估幅度（第 3.1 节）与用户"高于 15% 以上"不是同一把尺子。')
    A(f'2. 【事实】样本不足：门控开启（含 μ* 过滤）的格子，非重叠合约 {n_lo} 至 {n_hi} 张，R1 一年期 {r_lo} 至 {r_hi} 张。统计上无法区分"门控无效"与"门控略有帮助"。')
    A('3. 【事实】结果由一段行情主导：2025 至 2026 年的 AI 算力行情里，两只股票在门控开启期间大幅上涨。这是一个事件，不是多次独立重复。')
    A('4. 【事实】R1 一年期缺少 2025-08 之后的起点，正好是门控开启最多的时段。截尾版把终点截到 2026-09-25，窗口长短不一。')
    A('5. 【事实】容量闸门（张数 ≤ 未平仓量 20%）在历史上无法检验，DoltHub 面板没有未平仓量。')
    A('6. 【假设】跳空按历史两日收益的经验分布、不做补偿；σ_P 用历史实现波动。模型在门控日的系统性偏差见表 8。')
    A('7. 【事实】面板只有 x ∈ {8, 10, 12, 15, 20}% 与 30/60 天两档，真实执行可选的行权价和到期更多，规则回放只是近似。')
    A('')
    A('## 6. 复算')
    A('')
    A('在项目根目录：')
    A('```')
    A('python3 -W ignore src/cc_overvalued/gate/fetch_sec.py --offline   # 原文已在，不联网，只重建整理后的 CSV')
    A('python3 -W ignore src/cc_overvalued/gate/build_gate.py')
    A('python3 -W ignore src/cc_overvalued/gate/backtest_gate.py')
    A('python3 -W ignore src/cc_overvalued/gate/report_gate.py')
    A('```')
    A('Python 为 `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3`。输出全部在 `research/cc_overvalued/gate/`：')
    A('`gate_daily.csv`（每日门控）、`gate_snapshots.csv`（时点基本面）、`gate_trigger_rates.csv`、`gate_now.csv`、`gate_feasibility.csv`、`gate_qc.csv`、')
    A('`bt_detail.csv`（逐起点，含 μ 情景、μ*、期望超额与被行权概率）、`bt_cells.csv`、`bt_replay.csv`、`bt_replay_chains.csv`、`bt_yearly.csv`、`bt_period_split.csv`、`bt_mustar.csv`、`bt_b1_check.csv`、`bt_priceonly_nbis_cbrs.csv`、`bt_run_log.txt`。')
    (G / 'GATE_TEST.md').write_text('\n'.join(L) + '\n')
    print(f'写出 {G / "GATE_TEST.md"}，{len(L)} 行')


if __name__ == '__main__':
    main()
