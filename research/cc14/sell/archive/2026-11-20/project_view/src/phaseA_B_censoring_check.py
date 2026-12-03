#!/usr/bin/env python3
"""
OPT-06 独立核对：不读明细、不 import 任何被核对脚本，直接从 data/prices_close.csv 按规则逐起点重算，
抽查 research/phaseA/B_breach_reentry_censor.csv 的若干格子。

与主脚本（src/phaseA_B_censoring.py，读 v4 明细 + 乘积限 KM）刻意用不同实现：
  * 路径：逐起点 Python 循环，从价格重建 K、行权、等待天数、两种终点（完整 252 日 / 截到最后交易日）；
  * KM：用 Efron "向右重分配"（redistribute-to-the-right）算法，而不是乘积限公式；两者在数学上等价；
  * 同队列 P63：直接按"到期后可观测 ≥252 日"筛事件，而不是用明细的 re252 列。
规则（取自 B_breach_reentry.md 文字说明）：起点 = max(2018-01-01, 上市后第 60 个交易日)；K = S_t(1+x)；到期 e=t+T；
close_e ≥ K 为行权；此后首次 close ≤ K 按该收盘买回；R1 = 到期按 close_e 买回；终点 E=e+252（complete-case 要求 E 可观测）；
删失盯市终点 Ec=min(E, 最后交易日)，行权日恰为最后交易日的事件无法盯市，与原明细一致不计入。
不通过时以非零码退出。
"""
import sys
import numpy as np
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
close = pd.read_csv(ROOT / 'data' / 'prices_close.csv', index_col=0, parse_dates=True)
csv = pd.read_csv(ROOT / 'research' / 'phaseA' / 'B_breach_reentry_censor.csv')

CELLS = [('INTC', 42, 0.10), ('INTC', 21, 0.10), ('NVDA', 21, 0.10), ('MU', 21, 0.10), ('NBIS', 21, 0.10),
         ('LITE', 21, 0.10), ('GOOGL', 21, 0.15)]
PLAN = {('INTC', 42, 0.10): {'be_R0_cens': 0.0749}, ('INTC', 21, 0.10): {'be_R0_cens': 0.0943, 'P_re252_km': 0.809},
        ('NVDA', 21, 0.10): {'be_R0_cens': 0.2112}, ('MU', 21, 0.10): {'P_re252_km': 0.744},
        ('NBIS', 21, 0.10): {'P_re252_km': 0.496}}
H = 252


def km_rttr(times, events, hs):
    """Efron 向右重分配：按时间排序（同一时点事件在前），每个观测初始质量 1/n；
    遇到删失观测，把其质量平均分给排在它后面的所有观测。F(h) = 时间 ≤ h 的事件质量之和。"""
    order = sorted(range(len(times)), key=lambda k: (times[k], 0 if events[k] else 1))
    t = [times[k] for k in order]
    ev = [events[k] for k in order]
    n = len(t)
    mass = [1.0 / n] * n
    for pos in range(n):
        if not ev[pos]:
            rest = n - pos - 1
            if rest > 0:
                share = mass[pos] / rest
                for q in range(pos + 1, n):
                    mass[q] += share
            mass[pos] = 0.0
    return {h: sum(m for tt, e, m in zip(t, ev, mass) if e and tt <= h) for h in hs}


def recompute(tk, T, x):
    c = close[tk].dropna()
    px = c.values.tolist()
    n = len(px)
    first = next(k for k, d in enumerate(c.index) if d >= pd.Timestamp('2018-01-01'))
    start = max(60, first)
    rel_cc, rel_imm_cc, rel_ce, rel_imm_ce = [], [], [], []
    ev_t, ev_e = [], []
    cohort_w = []
    for i in range(start, n):
        e = i + T
        if e > n - 1:
            break
        S = px[i]
        K = S * (1 + x)
        E = e + H
        Ec = min(E, n - 1)
        if px[e] < K:                                     # 未行权
            if E <= n - 1:
                rel_cc.append(0.0); rel_imm_cc.append(0.0)
            rel_ce.append(0.0); rel_imm_ce.append(0.0)
            continue
        j = None
        for q in range(e + 1, n):
            if px[q] <= K:
                j = q
                break
        # KM 输入
        if j is not None:
            ev_t.append(j - e); ev_e.append(True)
        else:
            ev_t.append((n - 1) - e); ev_e.append(False)
        if (n - 1) - e >= H:
            cohort_w.append(None if j is None else j - e)
        # complete-case
        if E <= n - 1:
            val = K / px[j] * px[E] if (j is not None and j - e <= H) else K
            rel_cc.append((val - px[E]) / S)
            rel_imm_cc.append((K / px[e] - 1) * px[E] / S)
        # 删失盯市
        if Ec > e:
            val = K / px[j] * px[Ec] if (j is not None and j <= Ec) else K
            rel_ce.append((val - px[Ec]) / S)
            rel_imm_ce.append((K / px[e] - 1) * px[Ec] / S)
    be = lambda v: max(0.0, -sum(v) / len(v)) * 21 / T
    km = km_rttr(ev_t, ev_e, [63, 126, 252])
    return {
        'be_R0_cc': be(rel_cc), 'be_R0_cens': be(rel_ce), 'be_R1_cc': be(rel_imm_cc), 'be_R1_cens': be(rel_imm_ce),
        'P_re63_km': km[63], 'P_re126_km': km[126], 'P_re252_km': km[252],
        'P_re63_samecohort': sum(1 for w in cohort_w if w is not None and w <= 63) / len(cohort_w),
        'P_re252_samecohort': sum(1 for w in cohort_w if w is not None and w <= 252) / len(cohort_w),
        'n_assigned': len(ev_t), 'n_not_reentered_to_date': sum(1 for e in ev_e if not e),
        'n_pnl_cc': len(rel_cc), 'n_pnl_cens': len(rel_ce), 'n_cohort252': len(cohort_w),
    }


def main():
    fails = []
    for tk, T, x in CELLS:
        row = csv[(csv.ticker == tk) & (csv['T'] == T) & np.isclose(csv.x, x)].iloc[0]
        got = recompute(tk, T, x)
        print(f'--- {tk} T{T} x{int(round(x * 100))}')
        for k, v in got.items():
            ref = row[k]
            tol = 0.5 if k.startswith('n_') else 3e-6       # CSV 与明细均四舍五入到 6 位小数
            ok = abs(v - ref) <= tol
            show = (lambda z: f'{z * 100:9.4f}%') if not k.startswith('n_') else (lambda z: f'{int(z):9d} ')
            print(f'  [{"OK" if ok else "FAIL"}] {k:<24} 独立重算 {show(v)}   CSV {show(ref)}')
            if not ok:
                fails.append(f'{tk} T{T} x{x} {k}')
        for k, exp in PLAN.get((tk, T, x), {}).items():
            ok = abs(got[k] - exp) <= 0.005
            print(f'  [{"OK" if ok else "FAIL"}] PLAN 目标 {k} {exp * 100:.2f}% → 独立重算 {got[k] * 100:.2f}%')
            if not ok:
                fails.append(f'PLAN {tk} T{T} {k}')
    if fails:
        print('\n核对失败：', fails)
        sys.exit(1)
    print(f'\n独立核对通过：{len(CELLS)} 个格子')


if __name__ == '__main__':
    main()
