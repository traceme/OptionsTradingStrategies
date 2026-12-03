"""verify_doc_numbers — 正本文档的数字对账（OPT-05，2026-09-28）。

对象：research/STRATEGY_OPTION_SELLING.md 的 §0.2、§0.6、§0.8、§2.3、§3.2、§6.3、§6.5、§12.1，research/RESEARCH_FINDINGS.md §2、§4.2.4、§10.6，
以及汇报讲稿 research/BRIEFING.md（OPT-12；锚点 id 以 "B-" 开头，按讲稿段落代号查找）。
做法：一张锚点表（ANCHORS，约 45 条）。每条写明文档章节、上游 CSV、筛选与舍入口径；期望文字由 CSV 现场读取、按文档的
舍入与符号写法生成，再到该章节里逐字查找（表格按行逐格比对）。期望值不写死；少数没有落盘 CSV 的数字（§0.8 的 call 时间窗、
§6.3 LOC 表的置信区间、§6.5 的容量表）按文档写明的规则从冻结的原始数据现场重算，口径写在 basis 里。
另两项结构检查：两份文档中的 §x.y 交叉引用都能对上标题；反引号里的项目路径都存在。
讲稿另有三项：旁注 research/strategy/briefing_numbers.md 逐行对账（每行文字在所列段落出现、由所列锚点核对，讲稿里每个数字都被登记）；
OPT-12 规格（≤ 150 行、路线时长、追问与纪律条数、q*）；讲稿的 § 引用与反引号路径。
讲稿锚点里的草案参数与门槛用 QUOTE 同时核对正本原文；方向与计数类表述用 CLAIM 由数据现场判定。

用法（项目根目录，Python 3.12）：
  python3 -W ignore src/strategy/verify_doc_numbers.py
  python3 -W ignore src/strategy/verify_doc_numbers.py --strategy <副本> --findings <副本> --briefing <副本> --out-dir <目录>   # 核对副本（验收用）
输出：<out-dir>/V_doc_numbers.csv（逐锚点：状态、期望、缺失项、口径）与 <out-dir>/V_status_verify_doc_numbers.json。
退出码：0 全部通过；1 有不一致。只读：不改任何文档或数据。
"""
from __future__ import annotations

import argparse
import functools
import glob
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CX = ROOT.parent / "OptionsTradingStrategies-codex"
sys.path.insert(0, str(ROOT / "src"))
M = "−"  # 文档里的负号（U+2212）

# ============================================================================================ 读取与格式
_CACHE: dict = {}


def csv(rel: str, **kw) -> pd.DataFrame:
    key = (rel, repr(sorted(kw.items())))
    if key not in _CACHE:
        _CACHE[key] = pd.read_csv(ROOT / rel, **kw)
    return _CACHE[key].copy()


def cell(df: pd.DataFrame, **kw) -> pd.Series:
    q = df
    for k, v in kw.items():
        q = q[np.isclose(q[k], v)] if isinstance(v, float) else q[q[k] == v]
    if len(q) != 1:
        raise KeyError(f"{kw} -> {len(q)} rows")
    return q.iloc[0]


def num(v: float, nd: int = 2, sign: bool = False) -> str:
    """文档写法：负号用 −，sign=True 时正数带 +；舍入到 0 时不带负号。"""
    s = f"{abs(v):.{nd}f}"
    if v < 0 and float(s) != 0:
        return M + s
    return ("+" if sign else "") + s


def pct(v: float, nd: int = 2, sign: bool = False) -> str:
    return num(v * 100, nd, sign) + "%"


def rng(lo: str, hi: str) -> str:
    return f"{lo}–{hi}"


# ============================================================================================ 文档与章节
def headings(text: str) -> list[tuple[int, int, str]]:
    out = []
    for i, ln in enumerate(text.split("\n")):
        m = re.match(r"^(#{2,4}) (.*)$", ln)
        if not m:
            continue
        lvl, title = len(m.group(1)), m.group(2).strip()
        m4 = re.match(r"^(F\.\d+b?) ", title)
        m3 = re.match(r"^附录 ([A-Z])", title)
        m2 = re.match(r"^(\d+(?:\.\d+)*)\.? ", title)
        hid = m4.group(1) if m4 else (f"附录 {m3.group(1)}" if m3 else (m2.group(1) if m2 else None))
        if hid:
            out.append((i, lvl, hid))
    return out


class Doc:
    def __init__(self, path: Path, label: str):
        self.path, self.label = path, label
        self.text = path.read_text(encoding="utf-8")
        self.lines = self.text.split("\n")
        self.h = headings(self.text)
        self.ids = {x[2] for x in self.h}

    def section(self, sid: str) -> str:
        for k, (i, lvl, hid) in enumerate(self.h):
            if hid == sid:
                end = len(self.lines)
                for (j, lvl2, _) in self.h[k + 1:]:
                    if lvl2 <= lvl:
                        end = j
                        break
                return "\n".join(self.lines[i:end])
        raise KeyError(f"{self.label} 找不到章节 §{sid}")


# ============================================================================================ 锚点表
ANCHORS: list[dict] = []


def anchor(aid: str, doc: str, sec: str, sources: list[str], basis: str):
    def deco(fn):
        ANCHORS.append(dict(id=aid, doc=doc, sec=sec, sources=sources, basis=basis, fn=fn))
        return fn
    return deco


def IN(s: str) -> tuple:
    return ("in", s)


def ROW(key: str, cells: list[str | None], table: str | None = None) -> tuple:
    """表格行：在表头含 table 的那张表里（None 为章节内第一行匹配），第一格等于 key（或以 "key（"、"key " 开头）的行逐格比较；
    cells 中 None 表示该格不查。"""
    return ("row", key, cells, table)


MAIN5 = ["NVDA", "GOOGL", "MU", "INTC", "LITE"]
MAIN6 = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE"]
BBS = "research/phaseA/B_breach_reentry_summary.csv"
BCZ = "research/phaseA/B_breach_reentry_censor.csv"
B2V = "research/phaseA/B2_reentry_variants_summary.csv"
B1U = "research/phaseB/B1_uncond_summary.csv"
B1C = "research/phaseB/B1_censor_km.csv"
TSUM = "research/strategy/T_trim_summary.csv"
TEXE = "research/strategy/T_trim_exec.csv"
TSTA = "research/strategy/T_trim_states.csv"
TSKL = "research/strategy/T_trim_skill_split.csv"
TRUL = "research/strategy/T_trim_rule_matrix.csv"
TDET = "research/strategy/T_trim_detail.csv"
TLOC = "research/strategy/T_trim_loc_call_year_ew_summary.csv"
KST = "research/strategy/K_state_snapshot.csv"
KBS = "research/strategy/K_capacity_by_strike.csv"
SW = "research/strategy/snapshot_windows_2026-09-25.csv"
SIG = "research/phaseB/signals_daily.csv"
SST = "research/phaseB/S_signal_stats.csv"
W13 = "data/portfolio_weights.csv"
A_SUM = "research/phaseB2/A_summary.csv"


def tsum(tk, dte, x, comp, hz="e", st="all", col="mean"):
    d = csv(TSUM)
    return float(cell(d[(d.stratum == st) & (d.horizon == hz) & (d.comp == comp)], ticker=tk, target_dte=dte, x=x)[col])


def texe(tk, dte, x, col, st="all"):
    d = csv(TEXE)
    return float(cell(d[d.stratum == st], ticker=tk, target_dte=dte, x=x)[col])


def b1(tk, col, x=0.10, dte=30):
    d = csv(B1U)
    return float(cell(d[d.definition == "uncond"], ticker=tk, x=x, target_dte=dte)[col])


def bsum(tk, col, x=0.10, T=21):
    return float(cell(csv(BBS), ticker=tk, x=x, T=T)[col])


def bcz(tk, col, x=0.10, T=21):
    return float(cell(csv(BCZ), ticker=tk, x=x, T=T)[col])


def b2v(tk, rule, col, x=0.10, T=21):
    return float(cell(csv(B2V), ticker=tk, x=x, T=T, rule=rule)[col])


def w13(tk, col):
    return float(csv(W13).set_index("ticker").at[tk, col])


def sig_stats():
    s = csv(SIG, usecols=["ticker", "vrp_expost"])
    return s.groupby("ticker").vrp_expost.agg(["mean", "median"])


def req_accuracy(r, comp):
    """事后按"判断对/错"分组：p·right + (1−p)·wrong = 0 的 p（comp 取"限价单 − 对照"的方向）。"""
    R, W = r[f"{comp}|right"], r[f"{comp}|wrong"]
    return -W / (R - W)


# -------------------------------------------------------------------------------------------- §0.6
@anchor("S0.6-1", "S", "0.6", [SIG, SST, W13],
        "事实 1：signals_daily.vrp_expost（iv30 − 未来 21 日 RV）按名字的均值、中位（×100，1 位小数）；"
        "正比例取 S_signal_stats.vrpp_share_pos（五只 min–max，取整）；13F 占比 = 五只 pct_of_fund 之和")
def a_s06_1():
    g = sig_stats().loc[MAIN5]
    share = csv(SST).set_index("ticker").loc[MAIN5, "vrpp_share_pos"]
    tot = sum(w13(t, "pct_of_fund") for t in MAIN5)
    return [IN(f"均值**为 {num(g['mean'].min() * 100, 1)} 到 {num(g['mean'].max() * 100, 1, True)} 个波动率点"),
            IN("中位数**为 " + "、".join(f"{t} {num(g.at[t, 'median'] * 100, 1, True)}" for t in MAIN5)),
            IN(f"占 {share.min() * 100:.0f}–{share.max() * 100:.0f}%"),
            IN(f"合计占 13F 申报组合 {tot * 100:.1f}%")]


@anchor("S0.6-2", "S", "0.6", [TSUM, B1U],
        "事实 2：到期时点 = T_trim_summary CC-HOLD、horizon e、stratum all、x=10%、30 天（五只 min/max 与 EW5，60 天 EW5）；"
        "一年后 = B1_uncond_summary uncond、x=10%、30 天的 E_tot_R1_bid / E_tot_R0_bid（五只 min/max）")
def a_s06_2():
    v = {t: tsum(t, 30, 0.10, "CC-HOLD") for t in MAIN5}
    lo_t, hi_t = max(v, key=v.get), min(v, key=v.get)
    r1 = [b1(t, "E_tot_R1_bid") for t in MAIN5]
    r0 = [b1(t, "E_tot_R0_bid") for t in MAIN5]
    return [IN(f"{lo_t} {pct(v[lo_t])} 到 {hi_t} {pct(v[hi_t])}"),
            IN(f"五只等权 {pct(tsum('EW5', 30, 0.10, 'CC-HOLD'))}（约 60 天为 {pct(tsum('EW5', 60, 0.10, 'CC-HOLD'))}）"),
            IN(f"{pct(max(r1))} 到 {pct(min(r1))}"), IN(f"{pct(max(r0))} 到 {pct(min(r0))}")]


@anchor("S0.6-4", "S", "0.6", [A_SUM, "research/phaseB2/D_spa_rc.csv", "research/phaseB2/E_peers_summary.csv"],
        "事实 4：A_summary H1 cum_excess_pct；D_spa_rc metric=arith、block=63 的 p_spa_c；"
        "E_peers_summary spec=H1、week_first、bs、own 的正数个数/总数")
def a_s06_4():
    h1 = cell(csv(A_SUM), spec="H1")
    spa = cell(csv("research/phaseB2/D_spa_rc.csv"), metric="arith", block=63)
    pe = csv("research/phaseB2/E_peers_summary.csv")
    pe = pe[(pe.spec == "H1") & (pe.sampling == "week_first") & (pe.mtm == "bs") & (pe.window == "own")]
    return [IN(f"跑输持有 {abs(h1.cum_excess_pct):.2f}%"), IN(f"p = {spa.p_spa_c:.3f}"),
            IN(f"{len(pe)} 只半导体同业，只有 {int((pe.cum_excess_pct > 0).sum())} 只为正")]


@anchor("S0.6-5", "S", "0.6", [BCZ, "research/phaseB2/A_daily_H1.csv", "research/phaseB2/A_ledger_H1.csv"],
        "事实 5：倍数 = B_breach_reentry_censor ratio_R0_over_R1_cc / _cens（x=10%、T=21，NVDA/GOOGL/TSM/MU/LITE 的 min–max，INTC 单列）；"
        "+79.5% = A_daily_H1.excess ÷ V0，取第 22 笔（ledger 最后一笔）开仓前一个交易日")
def a_s06_5():
    ex = ["NVDA", "GOOGL", "TSM", "MU", "LITE"]
    rc = [bcz(t, "ratio_R0_over_R1_cc") for t in ex]
    rz = [bcz(t, "ratio_R0_over_R1_cens") for t in ex]
    led = csv("research/phaseB2/A_ledger_H1.csv", parse_dates=["open_date"])
    dly = csv("research/phaseB2/A_daily_H1.csv", parse_dates=["date"]).set_index("date")
    last_open = led.open_date.iloc[-1]
    pre = dly[dly.index < last_open].iloc[-1]
    lead = pre.excess / cell(csv(A_SUM), spec="H1").V0
    return [IN(f"{min(rc):.1f}–{max(rc):.1f} 倍（INTC {bcz('INTC', 'ratio_R0_over_R1_cc'):.1f} 倍"),
            IN(f"{min(rz):.1f}–{max(rz):.1f} 倍（INTC {bcz('INTC', 'ratio_R0_over_R1_cens'):.1f} 倍"),
            IN(f"前 {len(led) - 1} 笔累计 {pct(lead, 1, True)} 的领先")]


@anchor("S0.6-6", "S", "0.6", [TDET, TSUM, TEXE, TLOC],
        "事实 6：起点数 = T_trim_detail 中五只主名行数；CC−限价单 = T_trim_summary EW5 CC-LMT@e 6 组合（30/60 天 × x 8/10/15%）min–max；"
        "成交概率倍数 = T_trim_exec EW5 p_lmt_fill/p_cc_assign 6 组合 min–max（1 位小数）；LOC 均值 = T_trim_loc_call_year_ew_summary.full_sample_mean")
def a_s06_6():
    det = csv(TDET, usecols=["ticker"])
    n5 = int(det.ticker.isin(MAIN5).sum())
    cl = [tsum("EW5", d, x, "CC-LMT") for d in (30, 60) for x in (0.08, 0.10, 0.15)]
    ra = [texe("EW5", d, x, "p_lmt_fill") / texe("EW5", d, x, "p_cc_assign") for d in (30, 60) for x in (0.08, 0.10, 0.15)]
    loc = csv(TLOC).set_index("ticker")
    return [IN(f"在 {n5:,} 个历史起点上"), IN(f"五只等权 {pct(min(cl))} 到 {pct(max(cl), sign=True)}"),
            IN(f"{min(ra):.1f}–{max(ra):.1f} 倍"),
            IN("、".join(f"{t} {pct(loc.at[t, 'full_sample_mean'], sign=True)}" for t in ["NVDA", "MU", "GOOGL"]))]


@anchor("S0.6-7", "S", "0.6", [TSKL],
        "事实 7：T_trim_skill_split EW5、x=10%；所需正确率 p* 满足 p·(LMT−HOLD|right) + (1−p)·(LMT−HOLD|wrong) = 0；"
        "到期（e）两期限 min–max 取整、e+126 取整；实际正确率 share_right（到期、e+126）min–max 取整")
def a_s06_7():
    k = csv(TSKL)
    k = k[(k.ticker == "EW5") & np.isclose(k.x, 0.10)]
    re_ = [req_accuracy(r, "LMT-HOLD") for _, r in k[k.horizon == "e"].iterrows()]
    r126 = [req_accuracy(r, "LMT-HOLD") for _, r in k[k.horizon == "e+126"].iterrows()]
    s_e = k[k.horizon == "e"].share_right
    s_126 = k[k.horizon == "e+126"].share_right
    out = [IN(f"约 {min(re_) * 100:.0f}–{max(re_) * 100:.0f}%"), IN(f"实际正确率到期时为 {s_e.min() * 100:.0f}–{s_e.max() * 100:.0f}%"),
           IN(f"半年后只有 {s_126.min() * 100:.0f}–{s_126.max() * 100:.0f}%")]
    if round(min(r126) * 100) == round(max(r126) * 100):
        out.append(IN(f"需要约 {max(r126) * 100:.0f}%"))
    else:
        out.append(IN(f"需要约 {min(r126) * 100:.0f}–{max(r126) * 100:.0f}%"))
    return out


# -------------------------------------------------------------------------------------------- §0.8
@anchor("S0.8-1", "S", "0.8", [A_SUM, W13, "research/phaseB2/A_daily_H1.csv"],
        "INTC 对 13F 申报组合的影响 = A_summary H1 cum_excess_pct（年化 ann_excess_pct）× 覆盖 25%（H1 规格 SH0 = 13F 股数 × 0.25）× INTC pct_of_fund；"
        "注意 A_summary.portfolio_impact_pct 用的是 10 只内归一的 weight 列（−1.60%），文档用 pct_of_fund 口径；"
        "v5.1 起另核美元口径：A_summary H1 V0 × cum_excess_pct，占 13F 申报总市值（06-30） = ÷（value_13f_usd ÷ pct_of_fund）；"
        "H1 规格 = A_summary x、target_dte，触发门槛核对附录 C 原文；全期起止 = A_daily_H1 首尾日期的年月")
def a_s08_1():
    h1 = cell(csv(A_SUM), spec="H1")
    f = 0.25 * w13("INTC", "pct_of_fund")
    loss = h1.V0 * h1.cum_excess_pct / 100  # 美元口径（v5.1）：与讲稿问5同一算法
    fund = w13("INTC", "value_13f_usd") / w13("INTC", "pct_of_fund")
    dd = csv("research/phaseB2/A_daily_H1.csv", usecols=["date"], parse_dates=["date"]).date
    return [QUOTE("S", "附录 C", "主假设（IV 百分位 ≥ 80）", "IV 百分位 ≥ 80 时卖"),
            IN(f"卖 +{h1.x * 100:.0f}%、约 {int(h1.target_dte)} 天的 call"),
            IN(f"{dd.min():%Y-%m} 至 {dd.max():%Y-%m} 全期少赚约 {abs(loss) / 1e4:,.0f} 万美元，约为 13F 申报总市值（06-30）的 {abs(loss) / fund * 100:.1f}%"),
            IN(f"若假设 INTC 始终占组合 {w13('INTC', 'pct_of_fund') * 100:.2f}%"),
            IN(f"约 {num(h1.cum_excess_pct * f, 1)}%（年化约 {num(h1.ann_excess_pct * f, 2)} 个百分点）")]


@anchor("S0.8-2", "S", "0.8", [W13, KST, TRUL],
        "NVDA 20% 减仓金额 = 13F 股数 × 20% × 09-25 收盘（万美元取整）；多收 = T_trim_rule_matrix NVDA 60 天 ein=0 CC-LMT x=8%/10% 的均值；"
        "美元量级 = 金额 × 两端均值（向下/向上取到 10 万）；基点 = 美元 ÷ 13F 申报组合总值（value_13f_usd ÷ pct_of_fund）四舍五入")
def a_s08_2():
    amt = w13("NVDA", "shares_13f") * 0.2 * float(cell(csv(KST), ticker="NVDA").price_0925)
    rm = csv(TRUL)
    v = rm[(rm.ticker == "NVDA") & (rm.target_dte == 60) & (rm.stratum == "ein=0") & (rm.comp == "CC-LMT") & rm.x.round(2).isin([0.08, 0.10])]["mean"]
    lo, hi = v.min(), v.max()
    fund = w13("NVDA", "value_13f_usd") / w13("NVDA", "pct_of_fund")
    bl, bh = round(amt * lo / fund * 1e4), round(amt * hi / fund * 1e4)
    out = [IN(f"约 {amt / 1e4:,.0f} 万美元"), IN(f"多收 {lo * 100:.2f}–{hi * 100:.2f}%"),
           IN(f"约 {math.floor(amt * lo / 1e5) * 10}–{math.ceil(amt * hi / 1e5) * 10} 万美元")]
    out.append(IN(f"约为 13F 申报组合的 {bl} 个基点" if bl == bh else f"约为 13F 申报组合的 {bl}–{bh} 个基点"))
    return out


def call_window_share(tk: str, wait: int = 11, gap_days: int = 7) -> float:
    """§0.4②④ 的时间条件：2019-06-01 至 2026-06-30 的交易日中，满足"上次财报公告日后第 wait 个交易日或之后签发，
    且存在距签发日 45–75 个日历日、早于下一次财报 − gap_days 天的标准月度到期（第三个周五）"的比例。"""
    cal = pd.DatetimeIndex(csv("data/prices_close.csv", usecols=["date"], parse_dates=["date"]).date)
    ed = csv("data/earnings_dates.csv", parse_dates=["date"])
    e = pd.DatetimeIndex(sorted(ed[ed.ticker == tk].date.unique()))
    days = cal[(cal >= "2019-06-01") & (cal <= "2026-06-30")]
    fr = pd.date_range("2019-01-01", "2027-12-31", freq="WOM-3FRI")
    ok = 0
    for d in days:
        prev, nxt = e[e <= d], e[e > d]
        if not len(prev) or not len(nxt):
            continue
        if cal.get_loc(d) - cal.searchsorted(prev[-1]) < wait:
            continue
        exps = fr[((fr - d).days >= 45) & ((fr - d).days <= 75)]
        if any(x < nxt[0] - pd.Timedelta(days=gap_days) for x in exps):
            ok += 1
    return ok / len(days)


@anchor("S0.8-3", "S", "0.8", ["data/prices_close.csv", "data/earnings_dates.csv", W13],
        "call 时间窗（无 CSV，按规则现场重算）：2019-06-01 至 2026-06-30 共 1,779 个交易日；公告日为第 0 天、第 11 个交易日起可签发；"
        "存在 45–75 个日历日的第三个周五到期且早于下次财报 7 天以上（与 R3_facts F-4 复算一致）；GOOGL 占比取 pct_of_fund")
def a_s08_3():
    return [IN("、".join(f"{t} {call_window_share(t) * 100:.1f}%" for t in ["NVDA", "MU", "GOOGL"])),
            IN(f"GOOGL（占 13F 申报组合 {w13('GOOGL', 'pct_of_fund') * 100:.2f}%）")]


# -------------------------------------------------------------------------------------------- §2.3
@anchor("S2.3-1", "S", "2.3", [SIG, TSUM],
        "定价项：signals_daily.vrp_expost 均值、中位（×100，1 位小数，带符号）；漂移项：T_trim_summary CC-HOLD@e 30 天 x=10% 五只 min/max")
def a_s23_1():
    g = sig_stats().loc[MAIN5]
    v = {t: tsum(t, 30, 0.10, "CC-HOLD") for t in MAIN5}
    lo_t, hi_t = max(v, key=v.get), min(v, key=v.get)
    return [IN("均值：" + "、".join(f"{t} {num(g.at[t, 'mean'] * 100, 1, True)}" for t in MAIN5) + " 个点"),
            IN("中位 " + "、".join(num(g.at[t, "median"] * 100, 1, True) for t in MAIN5)),
            IN(f"{lo_t} {pct(v[lo_t])} 到 {hi_t} {pct(v[hi_t])}（x = 10%，约 30 天）")]


@anchor("S2.3-2", "S", "2.3", [BCZ, BBS],
        "R0 路径项（v5 删失）：B_breach_reentry_censor x=10%、T=21 的 P_re252_km（P_re252_cc），1 位小数；"
        "未回落代价 = B_breach_reentry_summary rel_pnl_mean_if_assigned_no_reentry（重叠口径）六只中绝对值最小/最大，取整")
def a_s23_2():
    out = [IN(f"{t} {bcz(t, 'P_re252_km') * 100:.1f}%（{bcz(t, 'P_re252_cc') * 100:.1f}%）") for t in MAIN6]
    v = {t: bsum(t, "rel_pnl_mean_if_assigned_no_reentry") for t in MAIN6}
    a, b = max(v, key=v.get), min(v, key=v.get)
    out.append(IN(f"{pct(v[a], 0)}（{a}）到 {pct(v[b], 0)}（{b}）"))
    return out


@anchor("S2.3-3", "S", "2.3", [KST, SW],
        "表下快照句（v5 RV20）：IV/RV63 = K_state_snapshot 十只（不含 ETF）min–max；偏贵个数 = snapshot_windows iv_over_rv20 > 1 的个数")
def a_s23_3():
    k = csv(KST)
    k = k[~k.ticker.isin(["SOXX", "SMH", "QQQ"])]
    sw = csv(SW)
    return [IN(f"IV/RV63 {k.iv_over_rv63.min():.2f}–{k.iv_over_rv63.max():.2f}"), IN(f"按 RV20 看有 {int((sw.iv_over_rv20 > 1).sum())}/{len(sw)} 偏贵")]


# -------------------------------------------------------------------------------------------- §3.2
@anchor("S3.2-A", "S", "3.2", [BBS, BCZ, B2V],
        "Phase A 表（x=10%、T=21）：被行权概率 = summary.P_assigned（1 位）；等回落 = B2_reentry_variants R0 BE_monthly（非重叠相位）；"
        "含删失 = censor.be_R0_cens_nonoverlap；到期立即买回 = B2 R1 BE_monthly（非重叠，与等回落列同口径）；参考 = bs_rv_premium_monthly；"
        "倍数 = R0 BE_monthly ÷ 参考（1 位）")
def a_s32_a():
    out = []
    for t in MAIN6:
        r0, r1 = b2v(t, "R0", "BE_monthly"), b2v(t, "R1", "BE_monthly")
        bs = b2v(t, "R0", "bs_rv_premium_monthly")
        out.append(ROW(t, [pct(bsum(t, "P_assigned"), 1), pct(r0), pct(bcz(t, "be_R0_cens_nonoverlap")), pct(r1), pct(bs), f"{r0 / bs:.1f}"],
                       table="| 名字 | 被行权概率 | 等回落买回 |"))
    return out


@anchor("S3.2-A-note", "S", "3.2", ["research/phaseB/P_vs_phaseA_ref.csv", BCZ],
        "Phase A 表注：bid ÷ 参考 = P_vs_phaseA_ref.mult_bid_sameday_median 六只 min–max（2 位）；重叠起点口径 = censor.be_R0_cens（NVDA、MU、LITE）")
def a_s32_an():
    p = csv("research/phaseB/P_vs_phaseA_ref.csv").set_index("ticker").loc[MAIN6, "mult_bid_sameday_median"]
    return [IN(f"参考值的 {p.min():.2f}–{p.max():.2f} 倍"),
            IN("（重叠起点口径 " + "、".join(f"{t} {pct(bcz(t, 'be_R0_cens'))}" for t in ["NVDA", "MU", "LITE"]) + "，其余相同）")]


@anchor("S3.2-B1", "S", "3.2", [B1U, TSUM],
        "B-1 表（x=10%、约 30 天）：被行权概率 = B1 P_assigned（取整）；bid 权利金 = E_prem_bid；到期时点 = T_trim_summary CC-HOLD@e；"
        "立即买回/等回落一年后 = E_tot_R1_bid / E_tot_R0_bid（complete-case）")
def a_s32_b1():
    out = []
    for t in MAIN5 + ["TSM"]:
        out.append(ROW(t, [f"{b1(t, 'P_assigned') * 100:.0f}%", pct(b1(t, "E_prem_bid")), pct(tsum(t, 30, 0.10, "CC-HOLD")),
                           pct(b1(t, "E_tot_R1_bid")), pct(b1(t, "E_tot_R0_bid"))], table="| 名字 | 被行权概率 | 真实 bid 权利金 |"))
    return out


@anchor("S3.2-B1-cens", "S", "3.2", [B1C],
        "B-1 表注（v5 删失）：B1_censor_km x=10%、30 天的 E_tot_R0_bid_cens")
def a_s32_b1c():
    d = csv(B1C)
    return [IN(f"{t} {pct(float(cell(d, ticker=t, x=0.10, target_dte=30).E_tot_R0_bid_cens))}") for t in ["INTC", "MU", "NVDA", "GOOGL", "LITE"]]


@anchor("S3.2-B2", "S", "3.2", [A_SUM, "research/phaseB2/D_spa_rc.csv", "research/phaseB2/D_pbo.csv", "research/phaseB2/E_peers_summary.csv"],
        "B-2 表：C1 = A_summary H1 cum_excess_pct / ann_excess_pct；C2 = p_boot_pos（1 位）；C3 = D_spa_rc arith block 63 p_spa_c、"
        "D_pbo series=arith metric=mean pbo；C4 = E_peers_summary H1/week_first/bs/own 正数个数与中位")
def a_s32_b2():
    h1 = cell(csv(A_SUM), spec="H1")
    spa = cell(csv("research/phaseB2/D_spa_rc.csv"), metric="arith", block=63)
    pbo = cell(csv("research/phaseB2/D_pbo.csv"), series="arith", metric="mean")
    pe = csv("research/phaseB2/E_peers_summary.csv")
    pe = pe[(pe.spec == "H1") & (pe.sampling == "week_first") & (pe.mtm == "bs") & (pe.window == "own")]
    T = "| 标准 | 要求 | 结果 |"
    return [ROW("C1", [None, f"{num(h1.cum_excess_pct, 2)}%（年化 {num(h1.ann_excess_pct, 2)} 个百分点）"], T),
            ROW("C2", [None, f"{h1.p_boot_pos * 100:.1f}%"], T),
            ROW("C3", [None, f"SPA p {spa.p_spa_c:.3f}；过拟合概率 {pbo.pbo:.3f}"], T),
            ROW("C4", [None, f"{len(pe)} 只中 {int((pe.cum_excess_pct > 0).sum())} 只为正，中位 {num(pe.cum_excess_pct.median(), 0)}%"], T)]


# -------------------------------------------------------------------------------------------- §6.3
@anchor("S6.3-hdr", "S", "6.3", [TDET],
        "证据说明句：T_trim_detail 五只主名行数与 TSM 行数")
def a_s63_hdr():
    det = csv(TDET, usecols=["ticker"])
    return [IN(f"共 {int(det.ticker.isin(MAIN5).sum()):,} 个起点上（另含 TSM 2019–20 的 {int((det.ticker == 'TSM').sum()):,} 个）")]


@anchor("S6.3-touch", "S", "6.3", [TEXE],
        "触及即卖表 1：T_trim_exec EW5、x=10%、stratum all：p_lmt_fill、p_cc_assign、share_b（1 位）、prem_bid_pct（2 位）")
def a_s63_touch():
    return [ROW(lab, [pct(texe("EW5", d, 0.10, "p_lmt_fill"), 1), pct(texe("EW5", d, 0.10, "p_cc_assign"), 1),
                      pct(texe("EW5", d, 0.10, "share_b"), 1), pct(texe("EW5", d, 0.10, "prem_bid_pct"))], table="| 期限 | 限价单成交概率 |")
            for lab, d in (("约 30 天", 30), ("约 60 天", 60))]


@anchor("S6.3-states", "S", "6.3", [TSTA, TSUM],
        "触及即卖表 2：T_trim_states EW5、x=10%、all、horizon e 的 ccmlmt_a/b/c（2 位，带符号）与 share_a/b/c（取整）；"
        "合计 = T_trim_summary EW5 CC-LMT@e 均值与 CI")
def a_s63_states():
    st = csv(TSTA)
    out = []
    for lab, d in (("约 30 天", 30), ("约 60 天", 60)):
        r = cell(st[(st.stratum == "all") & (st.horizon == "e")], ticker="EW5", target_dte=d, x=0.10)
        cells = [f"{pct(r[f'ccmlmt_{s}'], sign=True)}（{r[f'share_{s}'] * 100:.0f}%）" for s in "abc"]
        cells.append(f"{pct(tsum('EW5', d, 0.10, 'CC-LMT'), sign=True)} [{pct(tsum('EW5', d, 0.10, 'CC-LMT', col='ci_lo'), sign=True).rstrip('%')}, "
                     f"{pct(tsum('EW5', d, 0.10, 'CC-LMT', col='ci_hi'), sign=True).rstrip('%')}]")
        out.append(ROW(lab, cells, table="| 期限 | 状态内均值"))
    return out


@anchor("S6.3-readme", "S", "6.3", [TSTA, TRUL],
        "读法：状态 b（触及后回落）到期时 −ccmlmt_b_median、e+126 的 contrib_b、lmtmhold_b@e+126（1 位）；"
        "显著格数 = T_trim_rule_matrix all、CC-LMT、五只主名 30 格的 verdict 计数")
def a_s63_readme():
    st = csv(TSTA)
    q = lambda d, hz: cell(st[(st.stratum == "all") & (st.horizon == hz)], ticker="EW5", target_dte=d, x=0.10)
    rm = csv(TRUL)
    a = rm[(rm.stratum == "all") & (rm.comp == "CC-LMT") & rm.ticker.isin(MAIN5)]
    n_l, n_c = int((a.verdict == "LMT").sum()), int((a.verdict == "CC").sum())
    lmt_names = sorted(a[a.verdict == "LMT"].ticker.unique())
    return [IN(f"限价单中位多赚 {pct(-q(30, 'e').ccmlmt_b_median)}（约 30 天）/ {pct(-q(60, 'e').ccmlmt_b_median)}（约 60 天）"),
            IN(f"call 领先的 {pct(q(30, 'e+126').contrib_b, sign=True)} / {pct(q(60, 'e+126').contrib_b, sign=True)}"),
            IN(f"限价单相对持有为 {pct(q(30, 'e+126').lmtmhold_b, 1)} / {pct(q(60, 'e+126').lmtmhold_b, 1)}"),
            IN(f"{len(a)} 个\"名字 × 期限 × 行权价\"格子里，限价单显著占优 {n_l} 格（全是 {'、'.join(lmt_names)}），call 显著占优 {n_c} 格")]


@functools.lru_cache(maxsize=None)
def loc_boot_ci(tk: str, n_boot: int = 4000, seed: int = 20260928) -> tuple[float, float]:
    d = csv(TDET, usecols=["ticker", "x", "target_dte", "ein", "bQ", "D_CC-HOLD_e"])
    g = d[(d.ticker == tk) & (d.target_dte == 60) & d.x.round(2).isin([0.08, 0.10]) & ~d.ein.astype(bool)].dropna(subset=["D_CC-HOLD_e"])
    v = -g["D_CC-HOLD_e"].values
    ub, inv = np.unique(g.bQ.values, return_inverse=True)
    s, c = np.bincount(inv, weights=v, minlength=len(ub)), np.bincount(inv, minlength=len(ub)).astype(float)
    idx = np.random.default_rng(seed).integers(0, len(ub), size=(n_boot, len(ub)))
    mm = s[idx].sum(1) / c[idx].sum(1)
    return float(np.percentile(mm, 2.5)), float(np.percentile(mm, 97.5))


def _ci_ok(doc_lo: float, doc_hi: float, lo: float, hi: float) -> bool:
    tol = max(0.005, 0.05 * (hi - lo))
    return abs(doc_lo - lo) <= tol and abs(doc_hi - hi) <= tol and ((doc_lo > 0) == (lo > 0)) and ((doc_hi < 0) == (hi < 0))


@anchor("S6.3-LOC", "S", "6.3", [TLOC, TDET],
        "有条件减仓表：n、均值、中位、call 胜出比例 = T_trim_loc_call_year_ew_summary（筛选：60 天、x 8/10%、ein=False，LOC−call = −D_CC-HOLD_e）；"
        "置信区间没有落盘 CSV（R3 复盘时算出），这里用独立季度块 bootstrap（T_trim_detail.bQ，4000 次，固定种子）重算，"
        "容差 ±max(0.5 个百分点, 区间宽 5%)，且是否含 0 必须一致")
def a_s63_loc():
    loc = csv(TLOC).set_index("ticker")
    out = []
    for t in ["NVDA", "MU", "GOOGL"]:
        r = loc.loc[t]
        out.append(ROW(t, [f"{int(r.n)}", None, pct(r.full_sample_median), f"{r.full_sample_call_win * 100:.0f}%"], table="| 名字 | 起点数 | LOC − call"))
        out.append(("ci", t, r.full_sample_mean, loc_boot_ci(t)))
    return out


@anchor("S6.3-yearEW", "S", "6.3", [TLOC],
        "按年等权（v5）：year_ew_mean（2 位，带符号）；GOOGL n_years_positive/n_years 与 leave_one_year_out_min")
def a_s63_yew():
    loc = csv(TLOC).set_index("ticker")
    g = loc.loc["GOOGL"]
    return [IN("方向不变：" + "、".join(f"{t} {pct(loc.at[t, 'year_ew_mean'], sign=True)}" for t in ["NVDA", "MU", "GOOGL"])),
            IN(f"GOOGL 只有 {int(g.n_years_positive)}/{int(g.n_years)} 年为正、剔除 2025 年即为 {pct(g.leave_one_year_out_min)}")]


@anchor("S6.3-hold", "S", "6.3", [TSUM],
        "持有 3–6 个月表：T_trim_summary EW5 CC-LMT、x=10%、horizon e+63 / e+126 的均值与 CI（2 位，带符号）")
def a_s63_hold():
    def f(d, hz):
        return (f"{pct(tsum('EW5', d, 0.10, 'CC-LMT', hz), sign=True)} [{pct(tsum('EW5', d, 0.10, 'CC-LMT', hz, col='ci_lo'), sign=True).rstrip('%')}, "
                f"{pct(tsum('EW5', d, 0.10, 'CC-LMT', hz, col='ci_hi'), sign=True).rstrip('%')}]")
    return [ROW(lab, [f(d, "e+63"), f(d, "e+126")], table="| 期限 | CC − 限价单：到期后 63 日") for lab, d in (("约 30 天", 30), ("约 60 天", 60))]


@anchor("S6.3-skill", "S", "6.3", [TSKL],
        "减仓判断要多准表：T_trim_skill_split EW5、x=10%：share_right（1 位）；所需正确率（取整）按 p·right + (1−p)·wrong = 0，"
        "胜过持有用 LMT−HOLD，胜过 call 用 −(CC−LMT)")
def a_s63_skill():
    k = csv(TSKL)
    k = k[(k.ticker == "EW5") & np.isclose(k.x, 0.10)]
    out = []
    for d in (30, 60):
        for hz, lab in (("e", "到期"), ("e+126", "到期后 126 日")):
            r = cell(k, target_dte=d, horizon=hz)
            rr = r.copy()
            rr["LMT-CC|right"], rr["LMT-CC|wrong"] = -r["CC-LMT|right"], -r["CC-LMT|wrong"]
            out.append(("row2", f"约 {d} 天", lab, [f"{r.share_right * 100:.1f}%", f"{req_accuracy(r, 'LMT-HOLD') * 100:.0f}%",
                                                   f"{req_accuracy(rr, 'LMT-CC') * 100:.0f}%"]))
    return out


@anchor("S6.3-rules", "S", "6.3", [TRUL, TSUM, TSKL],
        "执行规则 3：T_trim_rule_matrix ein=0、60 天、NVDA/MU、x 8/10% 的 CC-LMT 均值与 ci_lo 的 min–max；规则 5：EW5 LMT-NOW@e 6 组合 min–max；"
        "规则 7：EW5 30 天 x=10% e+126 的 CC/LMT/NOW − HOLD，skill_split 判断对/错时 CC−LMT（e+126，30/60 天）")
def a_s63_rules():
    rm = csv(TRUL)
    q = rm[(rm.stratum == "ein=0") & (rm.comp == "CC-LMT") & (rm.target_dte == 60) & rm.ticker.isin(["NVDA", "MU"]) & rm.x.round(2).isin([0.08, 0.10])]
    ln = [tsum("EW5", d, x, "LMT-NOW") for d in (30, 60) for x in (0.08, 0.10, 0.15)]
    k = csv(TSKL)
    k = k[(k.ticker == "EW5") & np.isclose(k.x, 0.10) & (k.horizon == "e+126")].set_index("target_dte")
    return [IN(f"点估计为 {pct(q['mean'].min(), sign=True)} 到 {pct(q['mean'].max(), sign=True)}、置信区间下限 {pct(q.ci_lo.min())} 到 {pct(q.ci_lo.max())}"),
            IN(f"多 {rng(pct(min(ln)).rstrip('%'), pct(max(ln)))}"),
            IN(f"call {pct(tsum('EW5', 30, 0.10, 'CC-HOLD', 'e+126'))}、限价单 {pct(tsum('EW5', 30, 0.10, 'LMT-HOLD', 'e+126'))}、"
               f"立即卖出 {pct(tsum('EW5', 30, 0.10, 'NOW-HOLD', 'e+126'))}"),
            IN(f"比限价单少赚 {pct(-k.at[30, 'CC-LMT|right'])} / {pct(-k.at[60, 'CC-LMT|right'])}"),
            IN(f"少亏 {pct(k.at[30, 'CC-LMT|wrong'])} / {pct(k.at[60, 'CC-LMT|wrong'])}")]


# -------------------------------------------------------------------------------------------- §6.5
def chain_calls(tk: str, expiry: str) -> pd.DataFrame:
    c = pd.read_parquet(ROOT / "data" / "options" / "chains" / f"{tk}_2026-09-27.parquet")
    c = c[(c.option_type == "C") & (pd.to_datetime(c.expiry) == pd.Timestamp(expiry)) & (c.bid > 0)].copy()
    return c


@functools.lru_cache(maxsize=None)
def capacity(tk: str, pstar_mult: float, cut: float) -> dict | None:
    """§6.5 闸门 2：合规行权价 = [P*, 1.03P*] ∩ [1.07S, 1.11S]（S = 09-25 收盘，11-20 月度到期）；
    单日上限 = floor(min(Σ量×20%, ΣOI×10%))；减 cut 的张数 = floor(13F 股数 × cut / 100)。"""
    S = float(cell(csv(KST), ticker=tk).price_0925)
    P = S * pstar_mult
    c = chain_calls(tk, "2026-11-20")
    ks = c[(c.strike >= P) & (c.strike <= 1.03 * P) & (c.strike >= 1.07 * S) & (c.strike <= 1.11 * S)]
    if ks.empty:
        return None
    vol, oi = ks.volume.fillna(0).sum(), ks.open_interest.fillna(0).sum()
    cap = math.floor(min(0.2 * vol, 0.1 * oi))
    need = math.floor(w13(tk, "shares_13f") * cut / 100)
    return dict(strikes=sorted(ks.strike.tolist()), cap=cap, need=need, days=math.ceil(need / cap) if cap else math.inf,
                oi_share=need / oi, spread=((ks.ask - ks.bid) / ((ks.ask + ks.bid) / 2)).tolist())


def _k(v: float) -> str:
    return f"{v:g}"


@anchor("S6.5-cap", "S", "6.5", ["data/options/chains/*_2026-09-27.parquet", KST, W13],
        "参考容量表（无 CSV，按闸门 2 从 2026-09-27 抓取的 Cboe 链现场重算，11-20 到期、bid > 0 的 call）：合规行权价、单日上限、减 10%/20% 的张数、"
        "天数与占合计 OI（1 位）；P* = 现价 × 1.08 与 × 1.10 两档")
def a_s65_cap():
    out = []
    for tk in ["NVDA", "MU", "GOOGL", "LITE", "CRWV", "TSM"]:
        c8a, c8b, c10 = capacity(tk, 1.08, 0.10), capacity(tk, 1.08, 0.20), capacity(tk, 1.10, 0.10)
        ks = c8a["strikes"]
        kcell = f"{_k(ks[0])}–{_k(ks[-1])}" if len(ks) > 2 else "、".join(_k(k) for k in ks)
        out.append(("cap", tk, kcell, c8a, c8b, c10))
    return out


@anchor("S6.5-misc", "S", "6.5", ["data/options/chains/*_2026-09-27.parquet", KST, KBS, "data/prices_ohlcv.parquet", W13],
        "价差 = 合规合约 (ask−bid)/mid（1 位）；股票瓶颈 = 13F 股数 × 25% ÷ 截至 09-24 的 63 日成交量中位（10 只 min/max）；"
        "半价差 = K_capacity_by_strike 60 天、x=10% 的 half_spread_pct_spot（10 只 min/max）")
def a_s65_misc():
    out = []
    parts = []
    for tk in ["NVDA", "MU", "GOOGL", "LITE", "TSM"]:
        sp = sorted(capacity(tk, 1.08, 0.10)["spread"] + (capacity(tk, 1.10, 0.10) or {"spread": []})["spread"])
        parts.append(f"{tk} K{_k(capacity(tk, 1.08, 0.10)['strikes'][0])} {sp[0] * 100:.1f}%" if tk == "NVDA"
                     else f"{tk} {sp[0] * 100:.1f}–{sp[-1] * 100:.1f}%")
    out.append(IN("合规合约的价差：" + "；".join(parts)))
    o = pd.read_parquet(ROOT / "data" / "prices_ohlcv.parquet")
    o["date"] = pd.to_datetime(o["date"])
    w = csv(W13).set_index("ticker")
    r = {}
    for t in w.index:
        med = o[(o.ticker == t) & (o.date <= "2026-09-24")].sort_values("date").volume.tail(63).median()
        r[t] = math.floor(w.at[t, "shares_13f"] * 0.25) / med
    a, b = min(r, key=r.get), max(r, key=r.get)
    out.append(IN(f"只占各股 63 日成交量中位的 {r[a] * 100:.2f}%（{a}）到 {r[b] * 100:.2f}%（{b}）"))
    kb = csv(KBS)
    h = kb[(kb.target == 60) & np.isclose(kb.x, 0.10)].set_index("ticker").half_spread_pct_spot
    out.append(IN(f"半价差占现价 {h.min() * 100:.2f}%（{h.idxmin()}）到 {h.max() * 100:.2f}%（{h.idxmax()}）"))
    return out


# -------------------------------------------------------------------------------------------- §12.1
@anchor("S12.1", "S", "12.1", [KST, SW],
        "期权贵不贵表（逐格）：IV30 = K_state_snapshot.atm_iv30（1 位；HBM 另注低质量）；RV63、IV/RV63、IV 自身百分位（首个整数，或\"无历史\"）、"
        "25Δ 偏度 = skew25_put_minus_call×100（1 位，带符号）；RV20、IV/RV20、含财报（v5）= snapshot_windows（event_var_weight_in_iv30 < 1 记\"部分\"）")
def a_s121():
    k = csv(KST).set_index("ticker")
    sw = csv(SW).set_index("ticker")
    out = []
    for t in sw.index:
        r, s = k.loc[t], sw.loc[t]
        iv = pct(r.atm_iv30, 1) + ("（低质量）" if t == "HBM" else "")
        p = str(r.iv30_pct)
        pc = re.match(r"^(\d+)", p).group(1) if re.match(r"^\d", p) else None
        if bool(s.iv30_window_has_earnings):
            earn = "是" if s.event_var_weight_in_iv30 >= 0.999 else f"部分（约 {s.event_var_weight_in_iv30 * 100:.0f}%）"
        else:
            earn = "否"
        skew = "—" if pd.isna(r.skew25_put_minus_call) else num(r.skew25_put_minus_call * 100, 1, True)
        out.append(ROW(t, [iv, pct(r.rv63, 1), f"{r.iv_over_rv63:.2f}", pct(s.rv20, 1), f"{s.iv_over_rv20:.2f}", earn,
                           pc if pc else ("prefix:无历史"), skew], table="| 名字 | IV30 |"))
    return out


# -------------------------------------------------------------------------------------------- RESEARCH_FINDINGS §2
@anchor("RF2-1", "RF", "2", [B2V, BCZ, BBS],
        "第 1 条：等回落 BE = B2 R0 BE_monthly（非重叠）；参考 = bs_rv_premium_monthly（1 位）；INTC 两个月期 = x=10%、T=42 的 be_R0_cc_nonoverlap vs bs（2 位）；"
        "删失（v5）= be_R0_cens（T42，重叠）与 be_R0_cens_nonoverlap（T21）；BE/BS = be_over_bs_cc → be_over_bs_cens；GOOGL +20% 被行权概率 = censor P_assigned（1 位）")
def a_rf2_1():
    t3 = ["NVDA", "TSM", "MU"]
    i42 = cell(csv(BCZ), ticker="INTC", x=0.10, T=42)
    g20 = cell(csv(BCZ), ticker="GOOGL", x=0.20, T=21)
    return [IN(f"NVDA 每月需要收到股价 {pct(b2v('NVDA', 'R0', 'BE_monthly'))} 的权利金才打平，TSM {pct(b2v('TSM', 'R0', 'BE_monthly'))}，MU {pct(b2v('MU', 'R0', 'BE_monthly'))}"),
            IN("参考权利金只有 " + "、".join(pct(b2v(t, "R0", "bs_rv_premium_monthly"), 1) for t in t3)),
            IN(f"两个月期，{pct(i42.be_R0_cc_nonoverlap)} vs {pct(i42.bs_rv_premium_monthly)}"),
            IN(f"INTC T42 的 BE 为 {pct(i42.be_R0_cens)}（BS {pct(i42.bs_rv_premium_monthly)}，BE/BS {i42.be_over_bs_cc:.2f} → {i42.be_over_bs_cens:.2f}）"),
            IN("NVDA、TSM、MU 的 BE 变为 " + "、".join(pct(bcz(t, "be_R0_cens_nonoverlap")) for t in t3)),
            IN(f"被行权概率 {pct(g20.P_assigned, 1)}")]


@anchor("RF2-2", "RF", "2", [BCZ, B2V],
        "第 2 条：等回落份额 = censor.share_from_wait_cc / _cens（NVDA、MU、LITE、TSM 的 min–max，取整）；立即买回 = B2 R1 BE_monthly（非重叠）与 BE_over_BS（1 位）")
def a_rf2_2():
    t4 = ["NVDA", "MU", "LITE", "TSM"]
    sc = [bcz(t, "share_from_wait_cc") for t in t4]
    sz = [bcz(t, "share_from_wait_cens") for t in t4]
    t3 = ["NVDA", "MU", "TSM"]
    return [IN(f"占代价的 {min(sc) * 100:.0f}%–{max(sc) * 100:.0f}%"),
            IN("NVDA/MU/TSM 的盈亏平衡权利金降到 " + "/".join(pct(b2v(t, "R1", "BE_monthly")) for t in t3)),
            IN("参考权利金的 " + "/".join(f"{b2v(t, 'R1', 'BE_over_BS'):.1f}" for t in t3) + " 倍"),
            IN(f"删失口径下等回落占代价 {min(sz) * 100:.0f}–{max(sz) * 100:.0f}%")]


@anchor("RF2-3", "RF", "2", ["research/phaseA/B_breach_reentry_regime.csv"],
        "第 3 条：B_breach_reentry_regime x=10%、T=21；NVDA 2023–2024 取 breakeven_monthly；MU 2025–今取 breakeven_monthly_censored"
        "（B 报告 regime 表对 2025–今段标 cens；complete-case 为 270.26%）")
def a_rf2_3():
    r = csv("research/phaseA/B_breach_reentry_regime.csv")
    nv = cell(r, ticker="NVDA", x=0.10, T=21, regime="2023-2024").breakeven_monthly
    mu = cell(r, ticker="MU", x=0.10, T=21, regime="2025-今").breakeven_monthly_censored
    return [IN(f"NVDA 在 2023–2024 为 {pct(nv)}，MU 在 2025 至今为 {pct(mu)}")]


@anchor("RF2-4", "RF", "2", ["research/phaseA/C_fixed_threshold_stats.csv"],
        "第 4 条：C_fixed_threshold_stats POOL6、ret21 ≥ +20%、T=42 的 d_hit12（百分点，1 位）与 p 值 < 0.05")
def a_rf2_4():
    c = cell(csv("research/phaseA/C_fixed_threshold_stats.csv"), ticker="POOL6", filter="ret21", T=42)
    return [IN(f"高 {c.d_hit12 * 100:.1f} 个百分点（p<0.05）" if c.d_hit12_p < 0.05 else "p 值 ≥ 0.05")]


@anchor("RF2-6", "RF", "2", ["research/phaseA/D_window_share_portfolio.csv", "research/phaseA/D_post_earnings_drift.csv"],
        "第 6 条：避开财报的日子 = 1 − D_window_share_portfolio 六只 W=21 的 share_any_earnings；≥+12% 跳空后 21 日中位 = D_post_earnings_drift ALL 行 median")
def a_rf2_6():
    w = csv("research/phaseA/D_window_share_portfolio.csv")
    w = w[w.group.str.startswith("6只") & (w.W == 21)].iloc[0]
    d = csv("research/phaseA/D_post_earnings_drift.csv")
    d = d[(d.iloc[:, 0] == "ALL") & (d.bucket == "gap>=+12%")].iloc[0]
    return [IN(f"只占 {pct(1 - w.share_any_earnings, 1)} 的日子"), IN(f"21 日中位再涨 {pct(d['median'], 1)}")]


B3 = "research/phaseA/B3_portfolio_13f.csv"
BIG5 = ["NVDA", "GOOGL", "TSM", "MU", "INTC"]  # B3 的"5 只大权重"组


def b3_big5(rule: str, col: str = "weighted_BE_monthly") -> float:
    b = csv(B3)
    return float(cell(b[b.group == "5 只大权重"], T=21, x=0.10, rule=rule)[col])


def big5_bs_ref() -> float:
    """5 只组加权 BS(RV63) 参考（没有落盘）：按 phaseA_B3_portfolio_13f.py 的权重规则现场重算——
    portfolio_weights.weight 在 5 只内归一，乘 B_breach_reentry_summary x=10%、T=21 的 bs_rv_premium_monthly（即 RF §4.2.1 的"BS(RV63) 参考"列）。"""
    w = csv(W13).set_index("ticker")["weight"][BIG5]
    return float(sum(w[t] / w.sum() * bsum(t, "bs_rv_premium_monthly") for t in BIG5))


@anchor("RF2-7", "RF", "2", [B3, BBS, W13],
        "第 7 条：B3_portfolio_13f \"5 只大权重\"、T=21、x=10%：R0/R1 的 portfolio_drag_monthly_25pct 与 R1 weighted_BE_monthly；"
        "\"约 1.9 倍\" = R1 weighted_BE_monthly ÷ 5 只组加权 BS(RV63) 参考（portfolio_weights.weight 5 只内归一 × "
        "B_breach_reentry_summary bs_rv_premium_monthly，现场重算），1 位小数")
def a_rf2_7():
    r1 = b3_big5("R1 立即买回")
    return [IN(f"等回落规则每月拖累 {pct(b3_big5('R0 等回落', 'portfolio_drag_monthly_25pct'))}，立即买回 {pct(b3_big5('R1 立即买回', 'portfolio_drag_monthly_25pct'))}"),
            IN(f"立即买回的加权盈亏平衡权利金 {pct(r1)}/月是已实现波动参考的约 {r1 / big5_bs_ref():.1f} 倍")]


@anchor("RF4.2.4", "RF", "4.2.4", [B3, BBS, W13],
        "13F 权重版表 \"5 只大权重\" x=10% 行 = B3_portfolio_13f T=21 的 weighted_BE_monthly 与 portfolio_drag_monthly_25pct（2 位）；"
        "表下第 1 条：加权 BS(RV63) 参考 = portfolio_weights.weight 5 只内归一 × B_breach_reentry_summary x=10%、T=21 bs_rv_premium_monthly"
        "（没有落盘，现场重算，2 位）；R1、R0 倍数 = weighted_BE_monthly ÷ 该参考（1 位）")
def a_rf4_2_4():
    r0, r1, ref = b3_big5("R0 等回落"), b3_big5("R1 立即买回"), big5_bs_ref()
    d = lambda rule: pct(b3_big5(rule, "portfolio_drag_monthly_25pct"))
    return [ROW("5 只大权重（NVDA/GOOGL/TSM/MU/INTC）", ["10%", pct(r0), d("R0 等回落"), pct(r1), d("R1 立即买回"),
                                                    pct(b3_big5("R0 等回落 2018–2024")), pct(b3_big5("R1 立即买回 2018–2024"))], "| 组 | x | R0 等回落 BE"),
            IN(f"5 只组按 §4.2.1 的 BS(RV63) 参考加权约 {pct(ref)}/月（T=21、x=10%）：R1 立即买回的 BE 是参考的约 {r1 / ref:.1f} 倍，"
               f"R0 等回落约 {r0 / ref:.1f} 倍")]


@anchor("RF2-8", "RF", "2", [B1U, "research/phaseB/B1_vs_phaseA_BE.csv"],
        "第 8 条：B1 uncond x=10% 30 天 E_tot_R0_bid / E_tot_R1_bid 五只 min/max（1 位）；权利金 ÷ 盈亏平衡 = B1_vs_phaseA_BE bid_over_BE_R0_own / _R1_own，"
        "x=10%、30 与 60 天、五只主名 min–max（取整）")
def a_rf2_8():
    r0 = {t: b1(t, "E_tot_R0_bid") for t in MAIN5}
    r1 = [b1(t, "E_tot_R1_bid") for t in MAIN5]
    a, b = max(r0, key=r0.get), min(r0, key=r0.get)
    v = csv("research/phaseB/B1_vs_phaseA_BE.csv")
    v = v[np.isclose(v.x, 0.10) & v.ticker.isin(MAIN5)]
    return [IN(f"每期 R0 {pct(r0[a], 1)}（{a}）到 {pct(r0[b], 1)}（{b}），R1 {pct(max(r1), 1)} 到 {pct(min(r1), 1)}"),
            IN(f"只有盈亏平衡的 {v.bid_over_BE_R0_own.min() * 100:.0f}–{v.bid_over_BE_R0_own.max() * 100:.0f}%（R0）或 "
               f"{v.bid_over_BE_R1_own.min() * 100:.0f}–{v.bid_over_BE_R1_own.max() * 100:.0f}%（R1）")]


@anchor("RF2-9", "RF", "2", ["research/phaseB/B1_conditional_grid.csv", "research/phaseB/B1_oos.csv"],
        "第 9 条（口径差异，保留）：\"+2.9% 到 +6.1%\"只有在 30 与 60 天、x 8/10%、IV 百分位 ≥80/90 的 E_tot_R0_bid 合起来时成立"
        "（文档写\"60 天\"；只取 60 天为 +5.5% 到 +6.1%）；样本外 = B1_oos select≤2022 的 R0 out_E_tot")
def a_rf2_9():
    g = csv("research/phaseB/B1_conditional_grid.csv")
    q = g[(g.ticker == "INTC") & g.definition.isin(["pct252>=80", "pct252>=90"]) & g.x.round(2).isin([0.08, 0.10])]
    o = csv("research/phaseB/B1_oos.csv")
    o = o[(o.ticker == "INTC") & (o.rule == "R0") & o.split.str.startswith("select<=")].iloc[0]
    return [IN(f"每期 {pct(q.E_tot_R0_bid.min(), 1, True)} 到 {pct(q.E_tot_R0_bid.max(), 1, True)}"), IN(f"样本外 {pct(o.out_E_tot, 1, True)}")]


@anchor("RF2-10", "RF", "2", [SIG, "research/phaseB/B1_conditional_grid.csv"],
        "第 10 条：vrp_expost 均值五只 max/min（1 位）；触发日落在财报前 30 日的比例 = B1_conditional_grid 两个事前定义"
        "（pct252>=80、ivrv63>=1.2）、x=10%、30 天、五只的 earn30_share min–max（取整；与 PHASE_B1_SUMMARY 同口径。"
        "信号层 S_earnings_domination 同两定义为 57–83%）")
def a_rf2_10():
    g = sig_stats().loc[MAIN5, "mean"]
    b = csv("research/phaseB/B1_conditional_grid.csv")
    b = b[b.definition.isin(["pct252>=80", "ivrv63>=1.2"]) & b.ticker.isin(MAIN5) & np.isclose(b.x, 0.10) & (b.target_dte == 30)]
    return [IN(f"差 {num(g.max() * 100, 1, True)} 到 {num(g.min() * 100, 1)} 个波动率点"),
            IN(f"触发日 {b.earn30_share.min() * 100:.0f}–{b.earn30_share.max() * 100:.0f}% 在财报前 30 日内")]


@anchor("RF2-12", "RF", "2", [A_SUM, "research/phaseB2/A_ledger_H1.csv", "research/phaseB2/A_daily_H1.csv", "research/phaseB2/D_spa_rc.csv",
                               "research/phaseB2/E_peers_summary.csv"],
        "第 12 条：A_summary H1（cum/ann/p_boot_pos 2 位）；前 21 笔领先同事实 5；第 22 笔 = A_ledger_H1 最后一行 strike 与 close_exp；"
        "规格数 = D_spa_rc N；SPA p；同业同事实 4")
def a_rf2_12():
    h1 = cell(csv(A_SUM), spec="H1")
    led = csv("research/phaseB2/A_ledger_H1.csv", parse_dates=["open_date"])
    last = led.iloc[-1]
    dly = csv("research/phaseB2/A_daily_H1.csv", parse_dates=["date"]).set_index("date")
    lead = dly[dly.index < last.open_date].iloc[-1].excess / h1.V0
    spa = cell(csv("research/phaseB2/D_spa_rc.csv"), metric="arith", block=63)
    pe = csv("research/phaseB2/E_peers_summary.csv")
    pe = pe[(pe.spec == "H1") & (pe.sampling == "week_first") & (pe.mtm == "bs") & (pe.window == "own")]
    return [IN(f"主假设全期跑输持有 {abs(h1.cum_excess_pct):.2f}%（年化 {num(h1.ann_excess_pct, 1)} 个百分点），bootstrap 为正概率 {h1.p_boot_pos:.2f}"),
            IN(f"前 {len(led) - 1} 笔累计领先 {pct(lead, 1, True)}"),
            IN(f"以 {last.strike:g} 美元行权价卖出，4 月在 {last.close_exp:.2f} 被行权"),
            IN(f"{int(spa.N)} 个规格的网格经数据挖掘校正 SPA p={spa.p_spa_c:.3f}"),
            IN(f"{len(pe)} 只半导体同业只有 {int((pe.cum_excess_pct > 0).sum())} 只为正，中位 {num(pe.cum_excess_pct.median(), 0)}%")]


@anchor("RF2-11", "RF", "2", [SST, B1U, B2V],
        "第 11 条：TSM 天数 = S_signal_stats TSM n；bid 权利金 = B1 TSM E_prem_bid；盈亏平衡 = B2 TSM R0/R1 BE_monthly（非重叠）")
def a_rf2_11():
    n = int(csv(SST).set_index("ticker").at["TSM", "n"])
    return [IN(f"2019–20 的 {n} 天"),
            IN(f"bid 权利金 {pct(b1('TSM', 'E_prem_bid'))} vs 盈亏平衡 {pct(b2v('TSM', 'R0', 'BE_monthly'))}/{pct(b2v('TSM', 'R1', 'BE_monthly'))}")]


# -------------------------------------------------------------------------------------------- STRATEGY §0.2、RF §10.6（讲稿引用、原先没有锚点的数字）
CXR = "research/strategy/codex_intc_replay_replication.csv"
CXF = "research/strategy/dolthub_chain_filecount_compare.csv"
LEDGER = "research/phaseB2/A_ledger_H1.csv"
R2S = "research/strategy/reviews/R2_steelman_results.csv"
COV = "research/strategy/dolthub_chain_coverage_by_year.csv"


def usd(v: float) -> str:
    """美元整数，千分位，负号用 −。"""
    return (M if round(v) < 0 else "") + f"{abs(v):,.0f}"


def codex_replay() -> dict:
    """Codex INTC 重放的交叉复现：price_source = codex_json；截断副本（codex_trunc）的主变体，完整数据（ours_full）的 24 个变体。"""
    c = csv(CXR)
    c = c[c.price_source == "codex_json"]
    trunc, full = c[c.chain_source == "codex_trunc"], c[c.chain_source == "ours_full"]
    mt, mf = trunc[trunc.main_variant.astype(bool)].iloc[0], full[full.main_variant.astype(bool)].iloc[0]
    f = cell(csv(CXF), ticker="INTC")
    return dict(plus=float(mt.relative_dollars), n_full=len(full), n_neg=int((full.relative_dollars < 0).sum()),
                usd=float(mf.relative_dollars), pct=float(mf.relative_pct_terminal_buyhold),
                files_cx=int(f.codex_files_from_2025_04_12), files_ours=int(f.ours_files_from_2025_04_12))


def h1_ledger() -> pd.DataFrame:
    return csv(LEDGER, parse_dates=["open_date", "settle_date", "reentry_date"])


def peers_h1() -> pd.DataFrame:
    pe = csv("research/phaseB2/E_peers_summary.csv")
    return pe[(pe.spec == "H1") & (pe.sampling == "week_first") & (pe.mtm == "bs") & (pe.window == "own")]


@anchor("S0.2", "S", "0.2", [W13],
        "拍板表 TSM 行：portfolio_weights pct_of_fund（2 位）")
def a_s02():
    return [IN(f"TSM 占 13F 申报组合 {w13('TSM', 'pct_of_fund') * 100:.2f}%")]


@anchor("RF10.6", "RF", "10.6", [A_SUM, W13, LEDGER, CXR, CXF],
        "组合层 = A_summary portfolio_impact_pct / _ann_pct（H1 3 位与 2 位，H1-R1 3 位），权重 = portfolio_weights INTC weight（10 只内归一，1 位）；"
        "等待 = A_ledger_H1 最后一行 settle_date、cash_wait_days、strike；交叉复现 = codex_intc_replay_replication（price_source = codex_json；"
        "codex_trunc 主变体、ours_full 全部变体）与 dolthub_chain_filecount_compare INTC 行")
def a_rf10_6():
    a = csv(A_SUM).set_index("spec")
    last = h1_ledger().iloc[-1]
    cx = codex_replay()
    return [IN(f"13F 权重 INTC {w13('INTC', 'weight') * 100:.1f}%，覆盖 25%"),
            IN(f"H1 全期 {num(a.at['H1', 'portfolio_impact_pct'], 3)}% 基金（年化 {num(a.at['H1', 'portfolio_impact_ann_pct'], 2)} pp）；"
               f"H1-R1 {num(a.at['H1-R1', 'portfolio_impact_pct'], 3)}%"),
            IN(f"H1 自 {last.settle_date:%Y-%m-%d} 被行权后一直处于等待买回状态（已 {int(last.cash_wait_days)} 个交易日"),
            IN(f"远高于 K={last.strike:g}"),
            IN(f"{cx['n_neg']}/{cx['n_full']} 为负（主变体 {usd(cx['usd'])} 美元，相对期末持有 {num(cx['pct'], 2)}%）"),
            IN(f"它得到 +{cx['plus']:.0f}"),
            IN(f"只有 {cx['files_cx']} 个 INTC 链文件，而我们有 {cx['files_ours']} 个")]


# ============================================================================================ 讲稿 research/BRIEFING.md（OPT-12）
# 段落代号：标题（含文首讲者备注）、路线、开场、一…六、展开、A–E、追问、问1…问N（按出现顺序）、纪律。锚点 id = "B-" + 段落代号，只在该段落里逐字查找。
# 统计量从 CSV 现场读取（与上面同名锚点同一算法，basis 写明复用哪一条）；草案参数与门槛用 QUOTE 同时核对正本原文与讲稿写法；
# 方向、计数类表述用 CLAIM（文字须在讲稿中，且条件由数据现场判定）。

def CLAIM(text: str, ok: bool, why: str = "") -> tuple:
    """文字须在段落中出现，且 ok 由数据现场判定为真。"""
    return ("claim", text, bool(ok), why)


def QUOTE(doc: str, sec: str, src: str, brief: str | None = None) -> tuple:
    """草案参数或门槛：src 须在正本（doc 的 §sec）中逐字出现，brief（讲稿写法，默认同 src）须在讲稿段落中逐字出现。"""
    return ("quote", doc, sec, src, brief if brief is not None else src)


def cc_hold_e30() -> tuple[dict, str, str]:
    """事实 2：T_trim_summary CC-HOLD@e、30 天、x=10%，五只；返回 (值, 最不负的名字, 最负的名字)。"""
    v = {t: tsum(t, 30, 0.10, "CC-HOLD") for t in MAIN5}
    return v, max(v, key=v.get), min(v, key=v.get)


def b2_verdict() -> tuple[int, int]:
    """B-2 四条标准现场判定（门槛按预注册，RF §10.1）：C1 累计超额 > 0；C2 P(>0) ≥ 0.90；C3 SPA p < 0.10 且 PBO < 0.5；
    C4 同业正数 ≥ 一半且中位 > 0。返回 (满足条数, 条数)。"""
    h1 = cell(csv(A_SUM), spec="H1")
    spa = cell(csv("research/phaseB2/D_spa_rc.csv"), metric="arith", block=63)
    pbo = cell(csv("research/phaseB2/D_pbo.csv"), series="arith", metric="mean")
    pe = peers_h1()
    c = [h1.cum_excess_pct > 0, h1.p_boot_pos >= 0.90, spa.p_spa_c < 0.10 and pbo.pbo < 0.5,
         (pe.cum_excess_pct > 0).sum() >= len(pe) / 2 and pe.cum_excess_pct.median() > 0]
    return int(sum(bool(x) for x in c)), len(c)


def skill_nums() -> dict:
    """事实 7（同 S0.6-7 的算法）：所需正确率与实际正确率，取整后的 min–max 文字。"""
    k = csv(TSKL)
    k = k[(k.ticker == "EW5") & np.isclose(k.x, 0.10)]
    r_e = [req_accuracy(r, "LMT-HOLD") for _, r in k[k.horizon == "e"].iterrows()]
    r_126 = [req_accuracy(r, "LMT-HOLD") for _, r in k[k.horizon == "e+126"].iterrows()]
    s_e, s_126 = k[k.horizon == "e"].share_right, k[k.horizon == "e+126"].share_right
    f = lambda a, b: f"{a * 100:.0f}" if f"{a * 100:.0f}" == f"{b * 100:.0f}" else f"{a * 100:.0f}–{b * 100:.0f}"
    return dict(req_e=f(min(r_e), max(r_e)), req_126=f(min(r_126), max(r_126)), act_e=f(s_e.min(), s_e.max()),
                act_126=f(s_126.min(), s_126.max()))


def rng_int(vals, scale: float = 100.0) -> str:
    lo, hi = min(vals) * scale, max(vals) * scale
    return f"{lo:.0f}" if f"{lo:.0f}" == f"{hi:.0f}" else f"{lo:.0f}–{hi:.0f}"


def hold_lead() -> tuple[list, list]:
    """§6.3 持有 3–6 个月表：EW5 CC-LMT、x=10%、30/60 天、e+63/e+126 的均值与 ci_lo。"""
    m = [tsum("EW5", d, 0.10, "CC-LMT", hz) for d in (30, 60) for hz in ("e+63", "e+126")]
    lo = [tsum("EW5", d, 0.10, "CC-LMT", hz, col="ci_lo") for d in (30, 60) for hz in ("e+63", "e+126")]
    return m, lo


_P5: dict = {}


def p5_rebuy(dte: int, N: int = 63) -> dict:
    """§6.6 选项 (b) 允许的最高回补价（B = 决定日股价 S，W = N 个交易日）的独立重算，没有落盘 CSV。
    规则照 §6.6 与 review_r2_steelman.py 的 D 段：x = 10% 的限价单成交后，W 日内最低价 ≤ B 则按 min(B, 开盘价) 用全部现金
    （按 ^IRX 计息）买回，否则保持减仓；到期后 126 日计值。"判断正确" = 该日收盘 < K。EW5 = 五只各自均值的等权平均。
    自检：P5−HOLD、P5−LMT 全样本均值须与 R2_steelman_results.csv 同一变体一致（差 < 1e-6）。"""
    if (dte, N) in _P5:
        return _P5[(dte, N)]
    o = pd.read_parquet(ROOT / "data" / "prices_ohlcv.parquet")
    o["date"] = pd.to_datetime(o["date"])
    px = {f: o.pivot(index="date", columns="ticker", values=f).sort_index() for f in ("open", "low", "close")}
    cal = px["close"].index
    rt = csv("data/aux/dtb3_daily.csv", parse_dates=["date"]).set_index("date")["rate_pct"]
    r = (rt.reindex(cal.union(rt.index)).ffill().reindex(cal) / 100.0).bfill().values
    days = np.r_[0, np.diff(cal.values).astype("timedelta64[D]").astype(int)]
    G = np.cumprod(np.r_[1.0, 1.0 + r[:-1] * days[1:] / 360.0])
    cols = ["ticker", "x", "target_dte", "S", "K", "lmt_filled", "lmt_fill_date", "lmt_fill_px", "H_date_e+126", "V_HOLD_e+126", "V_LMT_e+126"]
    d = csv(TDET, usecols=cols, parse_dates=["lmt_fill_date", "H_date_e+126"])
    d = d[d.ticker.isin(MAIN5) & d["H_date_e+126"].notna() & (d.target_dte == dte) & (d.x.round(2) == 0.10)].copy()
    ci = {t: i for i, t in enumerate(px["close"].columns)}
    O, Lo, C = px["open"].values, px["low"].values, px["close"].values
    iH = cal.get_indexer(d["H_date_e+126"])
    jf = cal.get_indexer(d["lmt_fill_date"])
    val, right, rebuy = [], [], []
    for (tk, S, K, filled, Pf), h, j in zip(d[["ticker", "S", "K", "lmt_filled", "lmt_fill_px"]].itertuples(index=False), iH, jf):
        c = ci[tk]
        right.append(C[h, c] < K)
        if not bool(filled):
            val.append(C[h, c] / S)
            rebuy.append(False)
            continue
        v = None
        for k in range(j + 1, min(j + N, h) + 1):
            if Lo[k, c] <= S:
                v = Pf * G[k] / G[j] / min(S, O[k, c]) * C[h, c] / S
                break
        rebuy.append(v is not None)
        val.append(v if v is not None else Pf * G[h] / G[j] / S)
    d["V_P5"], d["right"], d["rebuy"] = val, right, rebuy
    d["P5_LMT"], d["P5_HOLD"] = d.V_P5 - d["V_LMT_e+126"], d.V_P5 - d["V_HOLD_e+126"]
    ew = lambda df, col: float(df.dropna(subset=[col]).groupby("ticker")[col].mean().mean())
    rs = csv(R2S)
    rs = rs[rs.test == "D"]
    ref = lambda suffix: float(rs[rs.label.str.startswith(f"{dte}d x=10% P-5 L=S_t N={N}: {suffix}")]["mean"].iloc[0])
    out = dict(right=ew(d[d.right], "P5_LMT"), wrong=ew(d[~d.right], "P5_LMT"), hold=ew(d, "P5_HOLD"), lmt=ew(d, "P5_LMT"),
               rebuy_rate=float(d[d.lmt_filled.astype(bool)].groupby("ticker").rebuy.mean().mean()))
    out["selfcheck"] = abs(out["hold"] - ref("P5−HOLD")) < 1e-6 and abs(out["lmt"] - ref("P5−LMT")) < 1e-6
    out["hold_csv"] = ref("P5−HOLD")
    _P5[(dte, N)] = out
    return out


def qstar() -> dict:
    """OPT-12：坏路径的盈亏平衡概率 q* = (p/P_ass + g)/(g + L)。B_breach_reentry_summary x=10%、T=21：p = bs_rv_premium_mean（参考权利金，
    对卖方有利的一侧；真实 bid 为其 0.57–0.90 倍），P_ass = P_assigned_in_pnl_sample，g = rel_pnl_mean_if_assigned_reentered，
    L = −rel_pnl_mean_if_assigned_no_reentry；实测回不来的概率 = 1 − censor.P_re252_km。
    自检：P_ass·[(1−q)g − qL]（q = 1 − P_re252）须还原 rel_pnl_mean（差 < 1e-9），即 g、L 与盈亏平衡权利金同一口径。"""
    q, km, ok = {}, {}, True
    for t in MAIN6:
        r = cell(csv(BBS), ticker=t, x=0.10, T=21)
        g, L = r.rel_pnl_mean_if_assigned_reentered, -r.rel_pnl_mean_if_assigned_no_reentry
        q[t] = (r.bs_rv_premium_mean / r.P_assigned_in_pnl_sample + g) / (g + L)
        km[t] = 1 - bcz(t, "P_re252_km")
        qq = 1 - r.P_re252
        ok &= abs(r.P_assigned_in_pnl_sample * ((1 - qq) * g - qq * L) - r.rel_pnl_mean) < 1e-9
    return dict(q=q, km=km, ok=ok)


def soxx_drawdown(start: str = "2026-01-01") -> tuple:
    """SOXX 自 start 起的最大回撤（收盘价，data/prices_close.csv）：(峰值日, 谷值日, 跌幅)。"""
    s = csv("data/prices_close.csv", usecols=["date", "SOXX"], parse_dates=["date"]).set_index("date").SOXX
    s = s[s.index >= start].dropna()
    dd = s / s.cummax() - 1
    tr = dd.idxmin()
    return s[:tr].idxmax(), tr, float(dd.min())


def last_close_date() -> pd.Timestamp:
    return pd.Timestamp(csv("data/prices_close.csv", usecols=["date"]).date.max())


def opt_exp_positive() -> list[str]:
    """B-1 事前写定的两个"期权贵"定义（pct252>=80、ivrv63>=1.2），x=10%、30 天：五只中 E_tot_R0_bid 或 E_tot_R1_bid 有正值的名字。"""
    g = csv("research/phaseB/B1_conditional_grid.csv")
    q = g[g.definition.isin(["pct252>=80", "ivrv63>=1.2"]) & np.isclose(g.x, 0.10) & (g.target_dte == 30) & g.ticker.isin(MAIN5)]
    return sorted(q[(q.E_tot_R0_bid > 0) | (q.E_tot_R1_bid > 0)].ticker.unique())


R2E = "research/strategy/reviews/R2_steelman_event_trades.csv"


def nvda_trim() -> dict:
    """S0.8-2 的算法：NVDA 20% 减仓金额、相对 GTD 的历史点估计（60 天、不跨财报、x = 8%/10%）与折合 13F 申报组合的基点。"""
    amt = w13("NVDA", "shares_13f") * 0.2 * float(cell(csv(KST), ticker="NVDA").price_0925)
    rm = csv(TRUL)
    mm = rm[(rm.ticker == "NVDA") & (rm.target_dte == 60) & (rm.stratum == "ein=0") & (rm.comp == "CC-LMT") & rm.x.round(2).isin([0.08, 0.10])]["mean"]
    lo, hi = float(mm.min()), float(mm.max())
    fund = w13("NVDA", "value_13f_usd") / w13("NVDA", "pct_of_fund")
    bl, bh = round(amt * lo / fund * 1e4), round(amt * hi / fund * 1e4)
    return dict(amt=amt, lo=lo, hi=hi, bl=bl, bh=bh, bp=f"{bl}" if bl == bh else f"{bl}–{bh}")


def rebuy_need() -> tuple[list, str]:
    """回补 (b)：p5_rebuy 30/60 天；只减仓要胜过回补所需的正确率 = 错 ÷（错 − 对），取整后的 min–max 文字。"""
    p = [p5_rebuy(d) for d in (30, 60)]
    return p, rng_int([x["wrong"] / (x["wrong"] - x["right"]) for x in p])


@anchor("B-标题", "B", "标题", ["data/options/iv_history/iv30_daily_master.csv", "research/manifests/CURRENT"],
        "讲者备注：\"09-25 一日改用 Cboe 快照值\" = iv30_daily_master 中 source_used 或 iv60_source 为 cboe_snapshot 的行只有一个日期；"
        "\"新输入清单已冻结\" = research/manifests/CURRENT 所指清单及其 .sha256 存在")
def b_title():
    m = csv("data/options/iv_history/iv30_daily_master.csv", usecols=["date", "source_used", "iv60_source"])
    snap = sorted(m[(m.source_used == "cboe_snapshot") | (m.iv60_source == "cboe_snapshot")].date.unique())
    cur = ROOT / "research" / "manifests" / (ROOT / "research" / "manifests" / "CURRENT").read_text(encoding="utf-8").strip()
    return [CLAIM(f"IV 主表 {str(snap[0])[5:] if snap else '?'} 一日已改用 Cboe 快照值", len(snap) == 1),
            CLAIM("新输入清单已冻结", cur.exists() and cur.with_suffix(".sha256").exists())]


@anchor("B-一", "B", "一", [TDET, "data/prices_ohlcv.parquet", "data/aux/dtb3_daily.csv", R2S, TSKL, W13, KST, TRUL, TLOC],
        "第一件：基点同 S0.8-2（nvda_trim，触及即卖对照 GTD 的有利上限，讲者备注）；call 胜出比例同 S6.3-LOC（三只 min–max，有条件减仓对照 LOC）；约 60 天、12 月中旬核对 §0.5、§0.8 原文。第二件：p5_rebuy 独立重算 B = 决定日股价、W = 63 的"
        "\"回补 − 只减仓\"（e+126，EW5）按判断对/错拆分，取整后 min–max（自检与 R2_steelman_results 一致）；所需正确率 = 错/(错 − 对)（30/60 天，取整）；"
        "实际正确率 = T_trim_skill_split e+126 share_right（同 S0.6-7）；\"相对一直持有仍为负\" = P5−HOLD 30/60 天均 < 0；W、x、计值时点、2025–26 核对 §6.6 原文，"
        "\"涨到 +10% 就减\"核对 §6.3 判断准确率表的 x。估值行：用户原话、范围（只挡来源 a）与\"落实前不允许用 call、不允许写回补条件\"核对 §6.1 原文，"
        "参考数字同 S0.6-7（讲者备注），1–3 个月核对 §3.5 原文；TSM 同 S0.2；拍板期限与\"最大 30%\"核对 §0.2 原文")
def b_1():
    p, need = rebuy_need()
    ok = all(x["selfcheck"] for x in p)
    k = skill_nums()
    nt = nvda_trim()
    w = csv(TLOC).set_index("ticker").loc[["NVDA", "MU", "GOOGL"], "full_sample_call_win"]
    return [QUOTE("S", "0.2", "本周，09-28 至 10-02"),
            QUOTE("S", "0.5", "约 60 天备兑 call 代替 LOC", "用约 60 天的 call 代替 LOC"),
            QUOTE("S", "0.8", "本轮到 12 月中旬"),
            IN(f"每次约 {nt['bp']} 个基点（占 13F 申报组合）"),
            IN(f"call 胜出的比例 {rng_int(w)}%"),
            QUOTE("S", "6.6", "W ≤ 63 个交易日", "最长 63 个交易日"),
            CLAIM("价格不高于决定日股价", ok, "p5_rebuy 按 B = 决定日股价重算，与 R2_steelman_results 一致"),
            QUOTE("S", "6.6", "探索性回测（x = 10%"), QUOTE("S", "6.6", "到期后 126 日计值", "到期后 126 个交易日计值"),
            CLAIM(f"判断对时少赚约 {rng_int([-x['right'] for x in p])}%，判断错时多赚约 {rng_int([x['wrong'] for x in p])}%", ok,
                  "独立重算与 R2_steelman_results 一致"),
            IN(f"须约 {need}% 判断正确"), IN(f"自认半年后能对约 {need}% 以上"),
            QUOTE("S", "6.3", "（五只等权，x = 10%，全部发起的减仓", "涨到 +10% 就减"),
            IN(f"半年后只有约 {k['act_126']}% 是对的"),
            QUOTE("S", "6.6", "优势主要来自 2025–26 年"),
            CLAIM("回补相对一直持有仍为负", all(x["hold"] < 0 for x in p), "P5−HOLD 30/60 天"),
            QUOTE("S", "0.2", "最大 30%"),
            IN(f"TSM 占 13F 申报组合 {w13('TSM', 'pct_of_fund') * 100:.2f}%"),
            QUOTE("S", "6.1", "估值低的股票不交筹码"), QUOTE("S", "6.1", "来源 b、c 不受此限", "权重类、风险类减仓不受此限"),
            QUOTE("S", "6.1", "不允许用 call，不允许写回补条件", "不允许用 call，也不允许写回补条件"),
            QUOTE("S", "3.5", "估值对 1–3 个月收益没有预测力"),
            IN(f"到期时打平持有须约 {k['req_e']}% 正确，历史上机械减仓实际 {k['act_e']}%。到期后半年须约 {k['req_126']}%，实际 {k['act_126']}%")]


@anchor("B-二", "B", "二", [A_SUM, "research/phaseB/B1_conditional_grid.csv"],
        "\"只有 INTC 有正面迹象\" = opt_exp_positive()；0/4 = b2_verdict 现场判定；覆盖比例与期限核对 §0.7 原文")
def b_2():
    n, m = b2_verdict()
    return [QUOTE("S", "0.7", "每只 20–30%", "卖覆盖 20–30%"), QUOTE("S", "0.7", "1–2 个月", "1–2 个月的备兑 call"),
            CLAIM("按\"期权贵\"卖只有 INTC 有正面迹象", opt_exp_positive() == ["INTC"], "B1_conditional_grid 两个事前定义下有正值的名字"),
            CLAIM(f"但它的预注册检验（标准事先写定）{n}/{m}", n == 0)]


@anchor("B-三", "B", "三", [TSUM], "同 S0.6-2 到期时点：T_trim_summary CC-HOLD@e 30 天 x=10% 五只 max/min")
def b_3():
    v, a, b = cc_hold_e30()
    return [IN(f"到期时每笔 {pct(v[a])} 到 {pct(v[b])}")]


@anchor("B-四", "B", "四", [TSUM, B1U, SIG, A_SUM, "research/phaseB2/D_spa_rc.csv", "research/phaseB2/E_peers_summary.csv", BCZ],
        "第 1 条同 S0.6-2（到期时点 min/max 与 EW5；B1 E_tot_R1/R0_bid 五只 max/min）、S0.6-1（vrp_expost 均值 min/max）；"
        "\"部分置信区间跨 0\" = B1 五只 R0/R1 的 ci_hi 有 > 0 也有 < 0；第 2 条同 S0.6-4、S3.2-B2（p_boot_pos 取整，0/4 = b2_verdict）；"
        "第 3 条同 S0.6-5（B_breach_reentry_censor ratio_R0_over_R1_cc，MAIN6 = 五只主名加 TSM，六只均有值）；参数与门槛核对 §3.2、§0.6 原文")
def b_4():
    v, a, b = cc_hold_e30()
    r1, r0 = [b1(t, "E_tot_R1_bid") for t in MAIN5], [b1(t, "E_tot_R0_bid") for t in MAIN5]
    his = [b1(t, c) for t in MAIN5 for c in ("ci_hi_R0_bid", "ci_hi_R1_bid")]
    g = sig_stats().loc[MAIN5]
    h1 = cell(csv(A_SUM), spec="H1")
    spa = cell(csv("research/phaseB2/D_spa_rc.csv"), metric="arith", block=63)
    pe = peers_h1()
    n, m = b2_verdict()
    rc = [bcz(t, "ratio_R0_over_R1_cc") for t in ["NVDA", "GOOGL", "TSM", "MU", "LITE"]]
    six = [bcz(t, "ratio_R0_over_R1_cc") for t in MAIN6]
    return [QUOTE("S", "3.2", "（x = 10%，约 30 天，每笔，占该笔股票价值）", "行权价比现价高 10%（x = 10%），约 30 天"),
            CLAIM("真实报价回测：五只全负", all(v[t] < 0 for t in MAIN5) and max(r1) < 0 and max(r0) < 0),
            IN(f"到期时每笔相对持有为 {pct(v[a])}（{a}）到 {pct(v[b])}（{b}），五只等权 {pct(tsum('EW5', 30, 0.10, 'CC-HOLD'))}"),
            QUOTE("S", "3.2", "计量到到期后 252 个交易日", "计到到期后一年"),
            IN(f"R1（被行权后立即买回）为 {pct(max(r1))} 到 {pct(min(r1))}"),
            IN(f"R0（等回落到行权价再买回）为 {pct(max(r0))} 到 {pct(min(r0))}"),
            CLAIM("只计已满一年的样本；部分置信区间跨 0", any(x > 0 for x in his) and any(x < 0 for x in his)),
            QUOTE("S", "0.6", "30 天隐含波动率减未来 21 天已实现波动率", "30 天 IV（期权价格隐含的波动率）减随后 21 个交易日的实际波动"),
            IN(f"均值为 {num(g['mean'].min() * 100, 1)} 到 {num(g['mean'].max() * 100, 1, True)} 个波动率点"),
            CLAIM(f"INTC 预注册检验 {n}/{m}", n == 0),
            IN(f"全期累计超额 {num(h1.cum_excess_pct, 2)}%（占起始被覆盖市值）"),
            IN(f"为正的概率 {h1.p_boot_pos * 100:.0f}%"), QUOTE("S", "3.2", "≥ 90%", "要求 90%"),
            IN(f"对 {int(spa.N)} 个规格做数据挖掘校正后，p 值 {spa.p_spa_c:.3f}"), QUOTE("S", "0.6", "0.10 的门槛", "门槛 0.10"),
            IN(f"{len(pe)} 只半导体同业，只有 {int((pe.cum_excess_pct > 0).sum())} 只为正"),
            IN(f"{min(rc):.1f}–{max(rc):.1f} 倍（INTC {bcz('INTC', 'ratio_R0_over_R1_cc'):.1f} 倍）"),
            QUOTE("S", "3.2", "（x = 10%，T = 21 个交易日，占股价）", "x = 10%、约 1 个月，六只含 TSM"),
            CLAIM("六只含 TSM", "TSM" in MAIN6 and len(MAIN6) == 6 and all(np.isfinite(x) and x > 0 for x in six),
                  "倍数取 MAIN6（五只主名加 TSM）在 B_breach_reentry_censor x=10%、T=21 的 ratio_R0_over_R1_cc，六只均有值")]


@anchor("B-五", "B", "五", [W13, TDET, "data/prices_ohlcv.parquet", "data/aux/dtb3_daily.csv", R2S],
        "13F 占比同 S0.6-1；回补门槛同 B-一（rebuy_need）；TSM 数据终点、重开条件、模式 2 晋级门槛（口播摘要与讲者备注中的其余门槛，含\"每一个\"大涨区间与首期两道上限）"
        "与\"没有假设在运行\"逐条核对 §3.5、§5.3、§7、§7.4 原文")
def b_5():
    tot = sum(w13(t, "pct_of_fund") for t in MAIN5)
    _, need = rebuy_need()
    return [IN(f"半年后能对约 {need}% 以上"),
            IN(f"合计占 13F 申报组合 {tot * 100:.1f}%"),
            QUOTE("S", "3.5", "2020-12 之后没有任何真实期权历史", "TSM 2020-12 之后没有真实期权历史"),
            QUOTE("S", "7.4", "前推 ≥ 24 个月"), QUOTE("S", "7.4", "已结束交易 ≥ 16 笔", "≥ 16 笔"), QUOTE("S", "7.4", "覆盖 ≥ 6 次财报"),
            QUOTE("S", "7.4", "42 个交易日涨幅 ≥ +25%", "42 个交易日涨 ≥ 25%"), QUOTE("S", "7.4", "这样的区间中，相对持有的最大回撤都 ≤ slice（被覆盖的那部分持仓）价值的 10%", "每一次这样的行情中回撤 ≤ 被覆盖部分的 10%"),
            QUOTE("S", "7.4", "P(累计超额 > 0) ≥ 0.90", "为正的概率 ≥ 90%"),
            QUOTE("S", "7.4", "首期实盘规模 ≤ 该股持仓的 10%，且 ≤ 基金净值的 1%", "首期 ≤ 该股持仓的 10%，且 ≤ 净值的 1%"),
            QUOTE("S", "7", "当前没有任何假设在运行", "目前没有任何假设在前推"),
            QUOTE("S", "5.3", "TSM 取得 2021 年后的期权历史数据", "拿到 TSM 2021 年后的期权数据")]


@anchor("B-六", "B", "六", [], "期限核对 §0.2 原文")
def b_6():
    return [QUOTE("S", "0.2", "10 月第一周")]


@anchor("B-A", "B", "A", [TDET, TSUM, TEXE, TLOC, TSKL, "research/strategy/T_trim_loc_call_by_year.csv"],
        "同 S0.6-6（起点数、CC−GTD min–max、成交概率倍数、LOC 均值）、S6.3-LOC（call 胜出比例；不含 0 的名字 = 独立 bootstrap 下限 > 0）、"
        "S6.3-yearEW、S6.3-hold（均值 min–max，ci_lo 全 > 0）、S0.6-7；\"MU 主要来自 2025–26\" = T_trim_loc_call_by_year MU 年均值最大的两年，"
        "且两年之和大于其余年份之和；合格区核对 §6.3 原文")
def b_a():
    det = csv(TDET, usecols=["ticker"])
    cl = [tsum("EW5", d, x, "CC-LMT") for d in (30, 60) for x in (0.08, 0.10, 0.15)]
    ra = [texe("EW5", d, x, "p_lmt_fill") / texe("EW5", d, x, "p_cc_assign") for d in (30, 60) for x in (0.08, 0.10, 0.15)]
    loc = csv(TLOC).set_index("ticker")
    t3 = ["NVDA", "MU", "GOOGL"]
    excl = [t for t in t3 if loc_boot_ci(t)[0] > 0]
    y = csv("research/strategy/T_trim_loc_call_by_year.csv")
    mu = y[y.ticker == "MU"].set_index("year")["mean"].sort_values(ascending=False)
    top = sorted(mu.index[:2])
    gg = loc.loc["GOOGL"]
    mh, mlo = hold_lead()
    k = skill_nums()
    return [IN(f"在 {int(det.ticker.isin(MAIN5).sum()):,} 个历史起点上"), IN(f"五只等权 {pct(min(cl))} 到 {pct(max(cl), sign=True)}"),
            IN(f"{min(ra):.1f}–{max(ra):.1f} 倍"),
            QUOTE("S", "6.3", "合格区：60 天，x = 8% 与 10% 两档，不跨财报", "合格区：约 60 天、行权价 +8% 或 +10%、不跨财报"),
            IN("LOC 相对 call 的均值为 " + "、".join(f"{t} {pct(loc.at[t, 'full_sample_mean'], sign=True)}" for t in t3)),
            IN(f"{'、'.join(excl)} 的置信区间不含 0"),
            IN("call 胜出的比例为 " + "、".join(f"{t} {loc.at[t, 'full_sample_call_win'] * 100:.0f}%" for t in t3)),
            IN("按年等权后方向不变：" + "、".join(f"{t} {pct(loc.at[t, 'year_ew_mean'], sign=True)}" for t in t3)),
            CLAIM(f"MU 的幅度主要来自 {top[0]}–{str(top[1])[2:]}", top[1] == top[0] + 1 and mu.iloc[:2].sum() > mu.iloc[2:].sum()),
            IN(f"GOOGL 只有 {int(gg.n_years_positive)}/{int(gg.n_years)} 年为正、剔除 2025 年即为 {pct(gg.leave_one_year_out_min)}"),
            IN(f"到期后 63、126 个交易日，call 相对 GTD 领先 {pct(min(mh), sign=True)} 到 {pct(max(mh), sign=True)}"),
            CLAIM("置信区间都不含 0", all(v > 0 for v in mlo)),
            IN(f"正确率需约 {k['req_e']}%，半年后需约 {k['req_126']}%。历史样本里实际到期时 {k['act_e']}%，半年后 {k['act_126']}%")]


@anchor("B-B", "B", "B", [B1U, TSUM, TDET, B1C, BCZ, "research/phaseB/B1_vs_phaseA_BE.csv", "data/prices_close.csv"],
        "逐只表同 S3.2-B1；表头\"到期时一列含 2025-08 之后的起点\" = T_trim_detail 五只 30 天 x=10% 的最晚起点晚于 B_breach_reentry_censor last_start_cc；"
        "含未满一年行同 S3.2-B1-cens，删失起点 = last_start_cc 的年月，盯市日 = prices_close 最后一日，更负/略好 = E_tot_R0_bid_cens 相对 E_tot_R0_bid；"
        "跨 0 = B1 uncond x=10% 30 天 ci_lo < 0 < ci_hi（六只按表序）；权利金 ÷ 盈亏平衡同 RF2-8，期限集合 = B1_vs_phaseA_BE 的 target_dte")
def b_b():
    out = [QUOTE("S", "3.2", "（x = 10%，约 30 天，每笔，占该笔股票价值）", "x = 10%，约 30 天，真实 bid；每笔"),
           QUOTE("S", "3.2", "TSM（仅 2019–20）")]
    for t in MAIN5 + ["TSM"]:
        out.append(ROW(t, [f"{b1(t, 'P_assigned') * 100:.0f}%", pct(b1(t, "E_prem_bid")), pct(tsum(t, 30, 0.10, "CC-HOLD")),
                           pct(b1(t, "E_tot_R1_bid")), pct(b1(t, "E_tot_R0_bid"))], table="| 名字 | 被行权概率 | bid 权利金 |"))
    bz = csv(BCZ)
    starts = bz[bz.ticker.isin(MAIN6) & np.isclose(bz.x, 0.10) & (bz["T"] == 21)].last_start_cc.unique()
    ym = str(starts[0])[:7]
    det = csv(TDET, usecols=["ticker", "date", "x", "target_dte"])
    det = det[det.ticker.isin(MAIN5) & (det.target_dte == 30) & (det.x.round(2) == 0.10)]
    d = csv(B1C)
    order = ["INTC", "MU", "NVDA", "GOOGL", "LITE"]
    cz = {t: float(cell(d, ticker=t, x=0.10, target_dte=30).E_tot_R0_bid_cens) for t in order}
    worse = [t for t in order if cz[t] < b1(t, "E_tot_R0_bid")]
    better = [t for t in order if t not in worse]
    fmt = lambda ts: "、".join(f"{t} {pct(cz[t])}" for t in ts)
    cross = lambda r: [t for t in ["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE"] if b1(t, f"ci_lo_{r}_bid") < 0 < b1(t, f"ci_hi_{r}_bid")]
    c0, c1 = cross("R0"), cross("R1")
    v = csv("research/phaseB/B1_vs_phaseA_BE.csv")
    v = v[np.isclose(v.x, 0.10) & v.ticker.isin(MAIN5)]
    dtes = sorted(v.target_dte.unique())
    out += [CLAIM(f"含 {ym} 之后的起点", len(starts) == 1 and str(det.date.max())[:10] > str(starts[0])[:10],
                  "T_trim_detail 最晚起点晚于 last_start_cc"),
            CLAIM(f"计入 {ym} 之后开始", len(starts) == 1),
            IN(f"按 {last_close_date():%Y-%m-%d} 盯市。此时 R0 更负的是 {fmt(worse)}。略好的是 {fmt(better)}"),
            IN(f"R0 的置信区间在 {'、'.join(c0)} 跨 0；R1 只有 {'、'.join(c1)} 跨 0" if len(c1) == 1 else f"R1 在 {'、'.join(c1)} 跨 0"),
            IN(f"只有盈亏平衡的 {v.bid_over_BE_R0_own.min() * 100:.0f}–{v.bid_over_BE_R0_own.max() * 100:.0f}%（R0）或 "
               f"{v.bid_over_BE_R1_own.min() * 100:.0f}–{v.bid_over_BE_R1_own.max() * 100:.0f}%（R1）"),
            CLAIM(f"（{dtes[0]} 与 {dtes[1]} 天合计）", len(dtes) == 2)]
    return out


@anchor("B-C", "B", "C", [A_SUM, "research/phaseB2/D_spa_rc.csv", "research/phaseB2/D_pbo.csv", "research/phaseB2/E_peers_summary.csv", LEDGER,
                          "research/phaseB2/A_daily_H1.csv"],
        "H1 参数 = A_summary x（取整）、target_dte，触发门槛核对附录 C 原文；C1–C4 同 S3.2-B2（C1、C4 加注 V0）；期末财富 = W_T（3 位）；规格数 = D_spa_rc N；"
        "前 21 笔领先同 S0.6-5；第 22 笔 = A_ledger_H1 最后一行 strike、settle_date 的月份、close_exp，\"没有回到\" = reentry_date 为空且 wait_censored = 1；"
        "预注册要求核对 §3.2 B-2 表原文")
def b_c():
    h1 = cell(csv(A_SUM), spec="H1")
    spa = cell(csv("research/phaseB2/D_spa_rc.csv"), metric="arith", block=63)
    pbo = cell(csv("research/phaseB2/D_pbo.csv"), series="arith", metric="mean")
    pe = peers_h1()
    led = h1_ledger()
    last = led.iloc[-1]
    dly = csv("research/phaseB2/A_daily_H1.csv", parse_dates=["date"]).set_index("date")
    lead = dly[dly.index < last.open_date].iloc[-1].excess / h1.V0
    T = "| 标准 | 预注册写定的要求 | 结果 |"
    return [QUOTE("S", "附录 C", "主假设（IV 百分位 ≥ 80）", "IV 百分位 ≥ 80"),
            IN(f"卖行权价 +{h1.x * 100:.0f}%、约 {int(h1.target_dte)} 天的 call"),
            QUOTE("S", "3.2", "全期超额 > 0", "全期相对持有的超额 > 0"), QUOTE("S", "3.2", "超额为正的概率 ≥ 90%", "bootstrap 为正的概率 ≥ 90%"),
            QUOTE("S", "3.2", "SPA p < 0.10，且过拟合概率 < 0.5"), QUOTE("S", "3.2", "同业至少一半为正且中位为正", "同业至少一半为正，且中位 > 0"),
            ROW("C1", [None, f"{num(h1.cum_excess_pct, 2)}% V0（年化 {num(h1.ann_excess_pct, 2)} 个百分点）"], T),
            ROW("C2", [None, f"{h1.p_boot_pos * 100:.1f}%"], T),
            ROW("C3", [None, f"SPA p {spa.p_spa_c:.3f}；过拟合概率 {pbo.pbo:.3f}"], T),
            ROW("C4", [None, f"{len(pe)} 只中 {int((pe.cum_excess_pct > 0).sum())} 只为正，中位 {num(pe.cum_excess_pct.median(), 0)}% V0"], T),
            IN(f"在 {int(spa.N)} 个规格里挑最优"),
            IN(f"期末财富为持有的 {h1.W_T:.3f} 倍"),
            IN(f"前 {len(led) - 1} 笔累计领先 {pct(lead, 1, True)} V0"),
            IN(f"第 {len(led)} 笔以 {last.strike:g} 美元行权价卖出，{last.settle_date.month} 月在 {last.close_exp:.2f} 被行权"),
            CLAIM(f"之后没有回到 {last.strike:g}", pd.isna(last.reentry_date) and int(last.wait_censored) == 1)]


@anchor("B-D", "B", "D", [BCZ, BBS, B2V],
        "回到行权价的概率与未回落代价同 S2.3-2（P_re252_km 为\"含未回来样本的估计\"，P_re252_cc 为\"只计已满一年的样本\"）；门槛 = qstar()（六只 min–max 取整，自检 g、L 口径）；"
        "实测回不来 = 1 − P_re252_km（六只 min–max 取整）；含未满一年样本的倍数同 S0.6-5（ratio_R0_over_R1_cens）；R0 BE 与含未满一年 BE 同 RF2-1"
        "（后者为 be_R0_cens_nonoverlap）；份额与 R1 同 RF2-2")
def b_d():
    km = [f"{t} {bcz(t, 'P_re252_km') * 100:.1f}%" for t in MAIN6]
    cc = [f"{bcz(t, 'P_re252_cc') * 100:.1f}%" for t in MAIN6]
    v = {t: bsum(t, "rel_pnl_mean_if_assigned_no_reentry") for t in MAIN6}
    a, b = max(v, key=v.get), min(v, key=v.get)
    qs = qstar()
    ex = ["NVDA", "GOOGL", "TSM", "MU", "LITE"]
    rz = [bcz(t, "ratio_R0_over_R1_cens") for t in ex]
    t3 = ["NVDA", "TSM", "MU"]
    t4 = ["NVDA", "MU", "LITE", "TSM"]
    sc, sz = [bcz(t, "share_from_wait_cc") for t in t4], [bcz(t, "share_from_wait_cens") for t in t4]
    r1 = ["NVDA", "MU", "TSM"]
    return [IN(f"含未回来样本的估计：{'、'.join(km[:3])}；{'、'.join(km[3:])}。只计已满一年的样本：{'、'.join(cc[:3])}；{'、'.join(cc[3:])}"),
            IN(f"{pct(v[a], 0)}（{a}）到 {pct(v[b], 0)}（{b}）"),
            CLAIM("那条追问里的门槛", qs["ok"], "g、L 与 rel_pnl_mean 同一口径"),
            IN(f"六只只有 {rng_int(qs['q'].values())}%，实测回不来的概率 {rng_int(qs['km'].values())}%"),
            IN(f"含未满一年的样本时，R0 打平所需权利金是立即买回的 {min(rz):.1f}–{max(rz):.1f} 倍（INTC {bcz('INTC', 'ratio_R0_over_R1_cens'):.1f} 倍）"),
            IN(f"NVDA 每月需要收到股价 {pct(b2v('NVDA', 'R0', 'BE_monthly'))} 的权利金才打平，TSM {pct(b2v('TSM', 'R0', 'BE_monthly'))}，"
               f"MU {pct(b2v('MU', 'R0', 'BE_monthly'))}（只计已满一年的样本）。含未满一年的样本时为 " + "、".join(pct(bcz(t, "be_R0_cens_nonoverlap")) for t in t3)),
            IN("参考权利金只有 " + "、".join(pct(b2v(t, "R0", "bs_rv_premium_monthly"), 1) for t in t3)),
            IN(f"等回落占代价的 {min(sc) * 100:.0f}%–{max(sc) * 100:.0f}%（含未满一年的样本时 {min(sz) * 100:.0f}–{max(sz) * 100:.0f}%）"),
            IN("NVDA/MU/TSM 的盈亏平衡权利金降到 " + "/".join(pct(b2v(t, "R1", "BE_monthly")) for t in r1)),
            IN("参考权利金的 " + "/".join(f"{b2v(t, 'R1', 'BE_over_BS'):.1f}" for t in r1) + " 倍")]


@anchor("B-E", "B", "E", [KST, SW],
        "同 S12.1、S2.3-3：IV/RV20 > 1 的名字按 snapshot_windows 行序（前 4 只与其余以分号分开）；IV/RV63 十只 min–max 且 max < 1；含财报 = event_var_weight_in_iv30 ≥ 0.999，"
        "部分 = 0 < 权重 < 1；自身百分位 = K_state_snapshot iv30_pct 首个整数，按值升序；快照日与窗口核对 §12、§12.1 原文")
def b_e():
    sw = csv(SW).set_index("ticker")
    k = csv(KST)
    k = k[~k.ticker.isin(["SOXX", "SMH", "QQQ"])].set_index("ticker")
    hi = sw[sw.iv_over_rv20 > 1]
    items = [f"{t} {hi.at[t, 'iv_over_rv20']:.2f}" for t in hi.index]
    full = [t for t in sw.index if sw.at[t, "event_var_weight_in_iv30"] >= 0.999]
    part = [t for t in sw.index if 0 < sw.at[t, "event_var_weight_in_iv30"] < 0.999]
    pc = {t: int(re.match(r"^(\d+)", str(k.at[t, "iv30_pct"])).group(1)) for t in k.index if re.match(r"^\d", str(k.at[t, "iv30_pct"]))}
    return [QUOTE("S", "12", "数据截至 2026-09-25 收盘", "快照日 2026-09-25"),
            IN(f"IV/RV20 大于 1 的有 {len(hi)} 只"),
            IN("、".join(items[:4]) + "；" + "、".join(items[4:])),
            CLAIM("按 RV63 全部小于 1", k.iv_over_rv63.max() < 1), IN(f"IV/RV63 {k.iv_over_rv63.min():.2f}–{k.iv_over_rv63.max():.2f}"),
            QUOTE("S", "12.1", "最近 20、63 个日对数收益", "最近 20、63 个交易日的已实现波动"),
            IN(f"{'、'.join(full)} 的 30 天 IV 含财报；" + "；".join(f"{t} 部分含（约 {sw.at[t, 'event_var_weight_in_iv30'] * 100:.0f}%）" for t in part)),
            IN("IV 在自身历史中的百分位：" + "、".join(f"{t} {v}" for t, v in sorted(pc.items(), key=lambda x: x[1])))]


@anchor("B-问1", "B", "问1", [CXR, CXF], "同 RF10.6 的交叉复现：+366 = codex_trunc 主变体；24 个变体全为负；主变体 ours_full；文件数 = filecount_compare INTC")
def b_q1():
    cx = codex_replay()
    return [IN(f"唯一的正面数字 +{cx['plus']:.0f} 美元"),
            IN(f"2025-04-12 之后只有 {cx['files_cx']} 个 INTC 期权链文件（我们有 {cx['files_ours']} 个）"),
            CLAIM(f"同一规则的 {cx['n_full']} 个参数变体全部为负", cx["n_neg"] == cx["n_full"]),
            IN(f"主变体 {usd(cx['usd'])} 美元（相对期末持有 {num(cx['pct'], 2)}%")]


@anchor("B-问2", "B", "问2", [SW, KST, SIG, "research/phaseB/B1_conditional_grid.csv", R2S, R2E],
        "同 S2.3-3、B-E（含财报）、RF2-10（触发日比例）；专做财报 = R2_steelman_results test E\"全部事件\"三档（x = 10/15/20%）的事件数 min–max、"
        "x = 10% 与 20% 的均值，\"按中间价约 0\" = 三档 mid-to-mid 均值绝对值 < 0.1%，最差一次 = R2_steelman_event_trades pnl 最小值（1 位）；做法核对 §3.3 原文")
def b_q2():
    sw = csv(SW).set_index("ticker")
    k = csv(KST)
    k = k[~k.ticker.isin(["SOXX", "SMH", "QQQ"])]
    full = [t for t in sw.index if sw.at[t, "event_var_weight_in_iv30"] >= 0.999 and sw.at[t, "iv_over_rv20"] > 1]
    part = [t for t in sw.index if 0 < sw.at[t, "event_var_weight_in_iv30"] < 0.999 and sw.at[t, "iv_over_rv20"] > 1]
    b = csv("research/phaseB/B1_conditional_grid.csv")
    b = b[b.definition.isin(["pct252>=80", "ivrv63>=1.2"]) & b.ticker.isin(MAIN5) & np.isclose(b.x, 0.10) & (b.target_dte == 30)]
    e = csv(R2S)
    e = e[e.test == "E"]
    allev = e[e.label.str.endswith("全部事件")].set_index("x")
    mid = e[e.label.str.contains("mid-to-mid")]
    ev = csv(R2E)
    w = ev.loc[ev.pnl.idxmin()]
    return [IN(f"按 RV20 看有 {int((sw.iv_over_rv20 > 1).sum())}/{len(sw)} 偏贵，按 IV/RV63 {k.iv_over_rv63.min():.2f}–{k.iv_over_rv63.max():.2f} 则全部不贵"),
            IN(f"{'、'.join(full)} 的 30 天 IV 含财报，" + "，".join(f"{t} 部分含（约 {sw.at[t, 'event_var_weight_in_iv30'] * 100:.0f}%）" for t in part)),
            IN(f"触发日 {b.earn30_share.min() * 100:.0f}–{b.earn30_share.max() * 100:.0f}% 在财报前 30 日内"),
            QUOTE("S", "3.3", "财报前卖 30 天 call，反应日买回", "财报前卖 30 天 call、反应日买回"),
            IN(f"共 {int(allev.n.min())}–{int(allev.n.max())} 次事件"),
            IN(f"每次相对持有 {pct(float(allev.at[0.10, 'mean']))} 到 {pct(float(allev.at[0.20, 'mean']))}（x = 10% 到 20%）"),
            CLAIM("按中间价约 0", len(mid) == 3 and (mid["mean"].abs() < 0.001).all(), "三档 mid-to-mid 均值"),
            IN(f"最差一次 {pct(float(w.pnl), 1)}（{w.ticker}）")]


@anchor("B-问3", "B", "问3", ["research/phaseB/B1_conditional_grid.csv", A_SUM],
        "两个事先写定的标准核对 RF §2 第 8 条原文；\"没有翻正\" = B1_conditional_grid pct252>=80、ivrv63>=1.2，x=10%，30 天，"
        "NVDA/GOOGL/MU/LITE 的 E_tot_R0_bid 与 E_tot_R1_bid 全 < 0；0/4 = b2_verdict")
def b_q3():
    g = csv("research/phaseB/B1_conditional_grid.csv")
    q = g[g.definition.isin(["pct252>=80", "ivrv63>=1.2"]) & np.isclose(g.x, 0.10) & (g.target_dte == 30) & g.ticker.isin(["NVDA", "GOOGL", "MU", "LITE"])]
    n, m = b2_verdict()
    return [QUOTE("RF", "2", "IV 相对已实现波动 ≥1.2、IV 百分位 ≥80", "IV/RV ≥ 1.2、IV 百分位 ≥ 80"),
            CLAIM("没有把 NVDA、GOOGL、MU、LITE 任何一只翻正", len(q) == 8 and (q.E_tot_R0_bid < 0).all() and (q.E_tot_R1_bid < 0).all()),
            CLAIM(f"INTC 预注册 {n}/{m}", n == 0)]


@anchor("B-问4", "B", "问4", [A_SUM], "0/4 = b2_verdict；累计超额与 P(>0) 同 S3.2-B2；晋级门槛核对 §7.4 原文")
def b_q4():
    h1 = cell(csv(A_SUM), spec="H1")
    n, m = b2_verdict()
    return [CLAIM(f"{n}/{m} 是不是说明一定亏", n == 0), CLAIM(f"不是，{n}/{m} 说明证明不了它跑赢持有", n == 0),
            IN(f"全期累计超额 {num(h1.cum_excess_pct, 2)}%（占起始被覆盖市值），为正的概率 {h1.p_boot_pos * 100:.1f}%"),
            QUOTE("S", "7.4", "前推 ≥ 24 个月", "前推 ≥ 24 个月等")]


@anchor("B-问5", "B", "问5", [B1U, TSUM, A_SUM, "research/phaseB2/A_daily_H1.csv", W13, KST, TRUL],
        "权利金 = B1 E_prem_bid 五只 min–max（1 位）；到期时点同 S0.6-2（绝对值）；H1 规格 = A_summary x、target_dte，触发门槛核对附录 C 原文；"
        "全期起止 = A_daily_H1 首尾日期的年月；INTC 美元与占 13F 申报总市值同 S0.8-1 美元口径；年化 = ann_excess_pct × 25% × INTC pct_of_fund（同 S0.8-1）；"
        "NVDA 20% 减仓同 S0.8-2（nvda_trim，相对 GTD）；覆盖 25% 核对 RF §10.6 原文")
def b_q5():
    prem = [b1(t, "E_prem_bid") for t in MAIN5]
    v, a, b = cc_hold_e30()
    h1 = cell(csv(A_SUM), spec="H1")
    loss = h1.V0 * h1.cum_excess_pct / 100
    fund = w13("INTC", "value_13f_usd") / w13("INTC", "pct_of_fund")
    f = 0.25 * w13("INTC", "pct_of_fund")
    dd = csv("research/phaseB2/A_daily_H1.csv", usecols=["date"], parse_dates=["date"]).date
    nt = nvda_trim()
    return [IN(f"权利金每月约为被覆盖市值的 {min(prem) * 100:.1f}–{max(prem) * 100:.1f}%"),
            IN(f"平均每笔到期时跑输持有 {abs(v[a]) * 100:.2f}–{abs(v[b]) * 100:.2f}%"),
            QUOTE("S", "附录 C", "主假设（IV 百分位 ≥ 80）", "IV 百分位 ≥ 80 时卖"),
            IN(f"卖 +{h1.x * 100:.0f}%、约 {int(h1.target_dte)} 天的 call"),
            QUOTE("RF", "10.6", "覆盖 25%", "按当前 13F 股数的 25% 回测"),
            CLAIM(f"{dd.min():%Y-%m} 至 {dd.max():%Y-%m} 全期累计少赚约 {abs(loss) / 1e4:,.0f} 万美元，约为 13F 申报总市值（06-30）的 {abs(loss) / fund * 100:.1f}%",
                  loss < 0),
            IN(f"若假设 INTC 始终占组合 {w13('INTC', 'pct_of_fund') * 100:.2f}%，年化约 {num(h1.ann_excess_pct * f, 2)} 个百分点"),
            QUOTE("S", "0.8", "NVDA 20% 的触及即卖减仓"),
            IN(f"约 {nt['amt'] / 1e4:,.0f} 万美元"),
            IN(f"相对 GTD 的历史点估计 {num(nt['lo'] * 100, 2, True)}–{nt['hi'] * 100:.2f}%"),
            IN(f"约 {math.floor(nt['amt'] * nt['lo'] / 1e5) * 10}–{math.ceil(nt['amt'] * nt['hi'] / 1e5) * 10} 万美元"),
            IN(f"约为 13F 申报组合的 {nt['bp']} 个基点")]


@anchor("B-问7", "B", "问7", [BBS, BCZ, LEDGER, A_SUM, "research/phaseB2/A_daily_H1.csv"],
        "门槛 q* 同 B-D（公式在讲者备注）；第 22 笔与前 21 笔领先同 S0.6-5、B-C")
def b_q7():
    qs = qstar()
    led = h1_ledger()
    h1 = cell(csv(A_SUM), spec="H1")
    dly = csv("research/phaseB2/A_daily_H1.csv", parse_dates=["date"]).set_index("date")
    lead = dly[dly.index < led.open_date.iloc[-1]].iloc[-1].excess / h1.V0
    return [CLAIM("q* = (p/P_ass + g)/(g + L)", qs["ok"], "g、L 与 rel_pnl_mean 同一口径"),
            IN(f"这个门槛只有 {rng_int(qs['q'].values())}%，实测回不来的概率是 {rng_int(qs['km'].values())}%"),
            IN(f"第 {len(led)} 笔一笔抹掉了前 {len(led) - 1} 笔累计 {pct(lead, 1, True)}（占起始被覆盖市值）的领先")]


@anchor("B-问8", "B", "问8", ["research/phaseA/B_breach_reentry_regime.csv", "data/prices_close.csv", B1U],
        "盈亏平衡同 RF2-3（NVDA 2023-2024 breakeven_monthly；MU 2025-今 breakeven_monthly_censored，即含未满一年的样本）；"
        "SOXX = 2026 年起收盘最大回撤的峰谷日与跌幅（取整）；权利金同 B-问5")
def b_q8():
    r = csv("research/phaseA/B_breach_reentry_regime.csv")
    nv = cell(r, ticker="NVDA", x=0.10, T=21, regime="2023-2024").breakeven_monthly
    mu = cell(r, ticker="MU", x=0.10, T=21, regime="2025-今").breakeven_monthly_censored
    pk, tr, dd = soxx_drawdown()
    prem = [b1(t, "E_prem_bid") for t in MAIN5]
    return [IN(f"NVDA 在 2023–2024 为 {pct(nv)}，MU 在 2025 至今为 {pct(mu)}（MU 含未满一年的样本）"),
            IN(f"{pk:%m-%d} 至 {tr:%m-%d} SOXX 跌 {abs(dd) * 100:.0f}%"),
            IN(f"一个月期权利金只有 {min(prem) * 100:.1f}–{max(prem) * 100:.1f}%")]


@anchor("B-问9", "B", "问9", [COV], "dolthub_chain_coverage_by_year 五只主名 coverage_raw：2020–2023 年与 2025–2026 年各自 min–max（取整）")
def b_q9():
    c = csv(COV)
    c = c[c.main5.astype(bool)]
    a = c[c.year.between(2020, 2023)].coverage_raw
    b = c[c.year >= 2025].coverage_raw
    return [IN(f"（2020–23 年 {rng_int(a)}%），2025 年起 {rng_int(b)}%")]


@anchor("B-问10", "B", "问10", [TSUM, TLOC],
        "同 B-A（持有 3–6 个月领先 min–max）与 S6.3-LOC（call 胜出比例三只 min–max）；敏感性核对 §6.3 原文（\"限价单\"即触及即卖对照的 GTD）")
def b_q10():
    mh, _ = hold_lead()
    loc = csv(TLOC).set_index("ticker")
    w = loc.loc[["NVDA", "MU", "GOOGL"], "full_sample_call_win"]
    return [IN(f"到期后 63、126 个交易日 call 相对 GTD 领先 {pct(min(mh), sign=True)} 到 {pct(max(mh), sign=True)}"),
            QUOTE("S", "6.3", "限价单须穿价 0.5% 才成交", "GTD 须穿价 0.5% 才成交"),
            QUOTE("S", "6.3", "五只等权 60 天 8% 不跨财报变为 call 显著", "五只等权 60 天 8% 不跨财报时，call 相对 GTD 变得显著"),
            IN(f"call 胜出的比例 {rng_int(w)}%")]


@anchor("B-问12", "B", "问12", [W13, SST, B1U, TSUM, "data/options/chains/TSM_2026-09-27.parquet", KST, "research/phaseB2/E_peers_summary.csv"],
        "13F 占比同 S0.2，十只内权重 = portfolio_weights weight（取整）；天数同 RF2-11；TSM 三列同 S3.2-B1 的 TSM 行；"
        "容量与价差同 S6.5-cap、S6.5-misc 的 TSM（P* = 现价 × 1.08，减 10%；价差含 × 1.10 档）；同业数同 S0.6-4；数据终点与执行研究结论核对 §3.5、§4.2 原文")
def b_q12():
    n = int(csv(SST).set_index("ticker").at["TSM", "n"])
    t3 = [tsum("TSM", 30, 0.10, "CC-HOLD"), b1("TSM", "E_tot_R1_bid"), b1("TSM", "E_tot_R0_bid")]
    c = capacity("TSM", 1.08, 0.10)
    sp = sorted(c["spread"] + (capacity("TSM", 1.10, 0.10) or {"spread": []})["spread"])
    return [IN(f"TSM 占 13F 申报组合 {w13('TSM', 'pct_of_fund') * 100:.2f}%（占研究的十只 {w13('TSM', 'weight') * 100:.0f}%）"),
            QUOTE("S", "3.5", "2020-12 之后没有任何真实期权历史", "2020-12 之后没有真实期权历史"),
            IN(f"2019–20 的 {n} 天"),
            CLAIM(f"在真实报价回测中全负（到期 {pct(t3[0])}、R1 {pct(t3[1])}、R0 {pct(t3[2])}）", max(t3) < 0),
            IN(f"五只与 {len(peers_h1())} 只同业一致"),
            IN(f"按满足准入条件的期权合约，减 10% 需 {c['days']} 个交易日、占未平仓量 {c['oi_share'] * 100:.1f}%，价差 {sp[0] * 100:.1f}–{sp[-1] * 100:.1f}%"),
            QUOTE("S", "4.2", "2019–20 年 60 天 call 略优于限价单，样本 1.6 年不可外推", "TSM 2019–20 年 60 天 call 略优于限价单，但样本 1.6 年，不可外推")]


# ============================================================================================ 评估
def split_row(ln: str) -> list[str]:
    return [c.strip() for c in ln.strip().strip("|").split("|")]


def table_lines(text: str, table: str | None) -> list[str]:
    lines = text.split("\n")
    if table is None:
        return lines
    for i, ln in enumerate(lines):
        if ln.startswith("| ") and table in ln:
            out = []
            for x in lines[i + 1:]:
                if not x.startswith("|"):
                    break
                out.append(x)
            return out
    return []


def find_row(text: str, key: str, table: str | None = None) -> str | None:
    for ln in table_lines(text, table):
        if ln.startswith("| "):
            c0 = split_row(ln)[0]
            if c0 == key or c0.startswith(key + "（") or c0.startswith(key + " "):
                return ln
    return None


def evaluate(a: dict, docs: dict) -> dict:
    res = dict(id=a["id"], doc=docs[a["doc"]].label, section=f"§{a['sec']}", sources="; ".join(a["sources"]), basis=a["basis"],
               n_items=0, n_ok=0, missing=[], expected=[])
    try:
        text = docs[a["doc"]].section(a["sec"])
        items = a["fn"]()
    except Exception as e:  # 章节或 CSV 行找不到也算失败
        res.update(status="error", missing=[f"{type(e).__name__}: {e}"])
        return res
    for it in items:
        kind = it[0]
        if kind == "in":
            res["n_items"] += 1
            res["expected"].append(it[1])
            if it[1] in text:
                res["n_ok"] += 1
            else:
                res["missing"].append(f"找不到：{it[1]}")
        elif kind == "claim":  # 讲稿中的方向、计数类表述：文字在段落中，且条件由数据现场判定为真
            _, s, ok, why = it
            res["n_items"] += 1
            res["expected"].append(s)
            if s in text and ok:
                res["n_ok"] += 1
            else:
                res["missing"].append(f"找不到：{s}" if s not in text else f"条件不成立：{s}（{why or '见 basis'}）")
        elif kind == "quote":  # 草案参数或门槛：正本原文与讲稿写法同时存在
            _, dk, sec, src, brief = it
            res["n_items"] += 1
            res["expected"].append(brief)
            try:
                stext = docs[dk].section(sec)
            except KeyError:
                stext = ""
            if brief in text and src in stext:
                res["n_ok"] += 1
            else:
                res["missing"].append((f"找不到：{brief}" if brief not in text else "") +
                                      (f"（{docs[dk].label} §{sec} 找不到原文：{src}）" if src not in stext else ""))
        elif kind == "row":
            _, key, cells, table = it
            ln = find_row(text, key, table)
            if ln is None:
                res["n_items"] += 1
                res["missing"].append(f"找不到表格行：{key}")
                continue
            got = split_row(ln)[1:]
            for j, want in enumerate(cells):
                if want is None:
                    continue
                res["n_items"] += 1
                res["expected"].append(f"{key}[{j + 1}]={want}")
                g = got[j].replace("**", "") if j < len(got) else None
                ok = g is not None and (g.startswith(want[7:]) if want.startswith("prefix:") else g == want)
                if ok:
                    res["n_ok"] += 1
                else:
                    res["missing"].append(f"{key} 第 {j + 2} 列：文档 {g!r}，CSV {want!r}")
        elif kind == "row2":  # 前两格同时匹配（§6.3 判断准确率表：期限 × 时点）
            _, k1, k2, cells = it
            ln = next((x for x in text.split("\n") if x.startswith("| ") and split_row(x)[:2] == [k1, k2]), None)
            if ln is None:
                res["n_items"] += 1
                res["missing"].append(f"找不到表格行：{k1} | {k2}")
                continue
            got = split_row(ln)[2:]
            for j, want in enumerate(cells):
                res["n_items"] += 1
                res["expected"].append(f"{k1}/{k2}[{j + 3}]={want}")
                if j < len(got) and got[j] == want:
                    res["n_ok"] += 1
                else:
                    res["missing"].append(f"{k1} {k2} 第 {j + 3} 列：文档 {got[j] if j < len(got) else None!r}，CSV {want!r}")
        elif kind == "ci":  # §6.3 LOC：均值逐字、CI 按容差
            _, t, mean, (lo, hi) = it
            ln = find_row(text, t, "| 名字 | 起点数 | LOC − call")
            res["n_items"] += 1
            m = re.search(r"([+−-]?\d+\.\d+)% \[([+−-]?\d+\.\d+), ([+−-]?\d+\.\d+)\]", ln or "")
            if not m:
                res["missing"].append(f"{t} 找不到\"均值 [CI]\"")
                continue
            f = lambda s: float(s.replace("−", "-")) / 100
            want_mean = pct(mean, sign=True)
            ok = (m.group(1) + "%") == want_mean and _ci_ok(f(m.group(2)), f(m.group(3)), lo, hi)
            res["expected"].append(f"{t} {want_mean} [独立 bootstrap {lo * 100:+.2f}, {hi * 100:+.2f}]")
            if ok:
                res["n_ok"] += 1
            else:
                res["missing"].append(f"{t}：文档 {m.group(0)}；CSV 均值 {want_mean}，独立 CI [{lo * 100:+.2f}, {hi * 100:+.2f}]")
        elif kind == "cap":  # §6.5 容量表逐格
            _, tk, kcell, c8a, c8b, c10 = it
            ln = find_row(text, tk, "| 名字 | P* = 现价 +8%")
            if ln is None:
                res["n_items"] += 1
                res["missing"].append(f"找不到表格行：{tk}")
                continue
            got = split_row(ln)[1:]
            checks = [(0, kcell, lambda g, w: g == w),
                      (1, f"{c8a['cap']} 张", lambda g, w: g == w),
                      (2, f"{c8a['need']:,} 张，{c8a['days']} 天", lambda g, w: g.startswith(w)),
                      (3, f"{c8b['need']:,} 张，{c8b['days']} 天", lambda g, w: g.startswith(w))]
            for col, c_ in ((2, c8a), (3, c8b)):
                if "占 OI" in got[col] or re.search(r"天，\d", got[col]):
                    checks.append((col, f"{c_['oi_share'] * 100:.1f}%", lambda g, w: w in g))
            if c10 is None:
                checks.append((4, "无", lambda g, w: g.startswith(w)))
            else:
                checks.append((4, f"K{_k(c10['strikes'][0])}", lambda g, w: g.startswith(w)))
                if "张/日" in got[4]:
                    checks.append((4, f"{c10['cap']} 张/日", lambda g, w: w in g))
            for col, want, fn in checks:
                res["n_items"] += 1
                res["expected"].append(f"{tk}[{col + 2}]⊇{want}")
                if col < len(got) and fn(got[col], want):
                    res["n_ok"] += 1
                else:
                    res["missing"].append(f"{tk} 第 {col + 2} 列：文档 {got[col] if col < len(got) else None!r}，重算 {want!r}")
    res["status"] = "passed" if res["n_items"] and res["n_ok"] == res["n_items"] else "failed"
    return res


# ============================================================================================ 结构检查
EXTERNAL_MARKERS = ("执行研究", "E 报告", ".md", "预注册", "RESEARCH_FINDINGS", "PLAN", "报告", "复盘", "B-2 的", "招股书",
                    "策略文档", "STRATEGY", "v5", "正本")


def check_xrefs(doc: Doc, other: Doc | None) -> tuple[bool, str, int]:
    bad, ext, n = [], 0, 0
    for i, ln in enumerate(doc.lines):
        for m in re.finditer(r"§(\d+(?:\.\d+)*)", ln):
            n += 1
            ref, pre = m.group(1), ln[max(0, m.start() - 30):m.start()]
            if ref in doc.ids:
                continue
            if any(k in pre for k in EXTERNAL_MARKERS):
                ext += 1
                if other is not None and any(k in pre for k in ("策略文档", "STRATEGY", "正本")) and ref not in other.ids:
                    bad.append(f"L{i + 1} §{ref}（指向策略文档，但该文档无此节）")
                continue
            bad.append(f"L{i + 1} §{ref}: …{ln[max(0, m.start() - 20):m.end() + 8]}…")
    return (not bad), f"{n} 处 § 引用，{len(bad)} 处无效{('：' + '；'.join(bad[:30])) if bad else ''}；指向其他文档 {ext} 处", n


PATH_EXT = (".md", ".csv", ".py", ".json", ".parquet", ".sh", ".txt", ".htm", ".html", ".sha256", ".gz")
# 反引号里出现、但不是本项目已有文件的写法：未来产物、模板、数据库名、Codex 路径、片段。逐条写明理由。
PATH_EXEMPT = {
    "iv_summary.csv": "§7.3 每日脚本的未来产物（data/forward/D/cboe/ 下）",
    "atm_iv.csv": "§7.3 每日脚本的未来产物（data/forward/D/cboe/ 下）",
    "_consolidated.md": "文件名片段（R1_/R2_/R3_ 前缀见同行）",
    ".sha256": "扩展名片段",
    "post-no-preference/options": "DoltHub 数据库名，不是路径",
}


def path_candidates(span: str) -> list[str]:
    toks = re.findall(r"[\w./<>*\-–…{}\[\]]+", span)
    out = []
    for t in toks:
        t = t.strip("[](),，")
        if not t or t.startswith("--"):
            continue
        if "/" in t or t.endswith(PATH_EXT) or re.search(r"\*\.\w+$", t):
            out.append(t)
    return out


def resolve_path(t: str) -> tuple[bool, str]:
    if t in PATH_EXEMPT:
        return True, "exempt: " + PATH_EXEMPT[t]
    if any(c in t for c in "<>…{}") or t.startswith("data/forward/"):
        return True, "exempt: 模板或每日脚本的未来输出路径"
    if t.startswith(("work/", "outputs/")):
        return (CX / t).exists(), "Codex 路径（同级目录）"
    t2 = t.replace("v1–v5", "v*")
    if "*" in t2:
        hits = [h for base in (ROOT, ROOT / "research", ROOT / "src") for h in glob.glob(str(base / "**" / t2), recursive=True)]
        hits += glob.glob(str(ROOT / t2))
        return bool(hits), f"glob {len(hits)} 个"
    if (ROOT / t).exists():
        return True, "项目根"
    if "/" in t.rstrip("/"):
        for base in ("research", "src", "data", "data/options/iv_history", "src/data_providers"):
            if (ROOT / base / t).exists():
                return True, base
        return False, "不存在"
    for base in ("research", "src", "data"):  # 裸文件名：在项目内按文件名查找
        if next((ROOT / base).rglob(t.rstrip("/")), None) is not None:
            return True, f"{base} 下按文件名找到"
    return False, "不存在"


def check_paths(doc: Doc) -> tuple[bool, str, int]:
    bad, n = [], 0
    for i, ln in enumerate(doc.lines):
        for span in re.findall(r"`([^`\n]+)`", ln):
            for t in path_candidates(span):
                n += 1
                ok, why = resolve_path(t)
                if not ok:
                    bad.append(f"L{i + 1} `{t}`")
    return (not bad), f"{n} 个反引号路径，{len(bad)} 个不存在{('：' + '；'.join(bad)) if bad else ''}", n


# ============================================================================================ 讲稿的段落、旁注表与规格
CN_NUM = "一二三四五六七八九十"


class BriefDoc:
    """讲稿按段落代号取文字（见 B 锚点说明）。blocks: 代号 -> (起始行, 结束行)，含标题行。"""

    def __init__(self, path: Path, label: str = "BRIEFING"):
        self.path, self.label = path, label
        self.text = path.read_text(encoding="utf-8")
        self.lines = self.text.split("\n")
        self.offs = np.cumsum([0] + [len(x) + 1 for x in self.lines]).tolist()
        heads = []
        for i, ln in enumerate(self.lines):
            m = re.match(r"^(#{1,3}) (.*)$", ln)
            if not m:
                continue
            lvl, title = len(m.group(1)), m.group(2).strip()
            if lvl == 1:
                code = "标题"
            elif title.startswith("路线"):
                code = "路线"
            elif title[:1] in CN_NUM and title[1:2] == "、":
                code = title[0]
            elif title.startswith("证据展开"):
                code = "展开"
            elif re.match(r"^[A-Z]\. ", title):
                code = title[0]
            elif title.startswith("追问"):
                code = "追问"
            elif title.startswith("表述纪律"):
                code = "纪律"
            else:
                code = title
            heads.append((i, lvl, code))
        self.blocks = {}
        for k, (i, lvl, code) in enumerate(heads):
            end = next((j for (j, lvl2, _) in heads[k + 1:] if lvl2 <= lvl), len(self.lines))
            self.blocks[code] = (i, end)
        first2 = next((i for (i, lvl, _) in heads if lvl >= 2), len(self.lines))
        self.blocks["标题"] = (0, first2)
        if "追问" in self.blocks:
            s, e = self.blocks["追问"]
            qs = [i for i in range(s, e) if self.lines[i].startswith("- **问：")]
            for n, i in enumerate(qs, 1):
                self.blocks[f"问{n}"] = (i, qs[n] if n < len(qs) else e)

    def section(self, code: str) -> str:
        if code not in self.blocks:
            raise KeyError(f"{self.label} 找不到段落 {code}")
        s, e = self.blocks[code]
        return "\n".join(self.lines[s:e])

    def char_span(self, code: str) -> tuple[int, int]:
        s, e = self.blocks[code]
        return self.offs[s], self.offs[e] - 1


DIGIT_RE = re.compile(r"[0-9①②③④⑤⑥⑦⑧⑨⑩]")
SIDE_HDR = "| # | 讲稿中的文字 | 段落 | 锚点 | 说明 |"


def check_briefing_numbers(B: BriefDoc, side: Path, results: dict) -> tuple[bool, str, int]:
    """旁注表逐行对账：①"讲稿中的文字"在所列每个段落中逐字出现；②锚点列为锚点 id 时，每个所列段落都须有一个所列的、在该段落上查找的
    讲稿锚点（doc = B），该锚点通过，且这段文字是它某条期望文字的片段；③讲稿里每个阿拉伯数字与圈码至少被一行覆盖。"""
    if not side.exists():
        return False, f"旁注不存在：{side}", 0
    anchors = {a["id"]: a for a in ANCHORS}
    rows, bad = [], []
    in_tab = False
    for ln in side.read_text(encoding="utf-8").split("\n"):
        if ln.strip() == SIDE_HDR:
            in_tab = True
            continue
        if in_tab and ln.startswith("|---"):
            continue
        if in_tab and ln.startswith("| "):
            c = split_row(ln)
            rows.append(c)
            continue
        in_tab = False
    covered = np.zeros(len(B.text), dtype=bool)
    for c in rows:
        if len(c) < 4:
            bad.append(f"#{c[0]} 列数不足")
            continue
        n, txt, secs, anc = c[0], c[1], [s.strip() for s in c[2].split("、")], [a.strip() for a in c[3].split("、")]
        for s in secs:
            if s not in B.blocks:
                bad.append(f"#{n} 段落代号不存在：{s}")
                continue
            a0, a1 = B.char_span(s)
            seg = B.text[a0:a1]
            hits = [m.start() for m in re.finditer(re.escape(txt), seg)]
            if not hits:
                bad.append(f"#{n} 在段落 {s} 找不到：{txt}")
                continue
            for h in hits:
                covered[a0 + h:a0 + h + len(txt)] = True
            if anc == ["结构"]:
                continue
            cands = [anchors[a] for a in anc if a in anchors and anchors[a]["doc"] == "B" and anchors[a]["sec"] == s]
            if not cands:
                bad.append(f"#{n} 段落 {s} 没有对应的讲稿锚点（列出的是 {'、'.join(anc)}）")
                continue
            inexp = [a["id"] for a in cands if any(txt in e for e in results.get(a["id"], {}).get("expected", []))]
            if not inexp:
                bad.append(f"#{n} 段落 {s}：{txt} 不在 {'、'.join(a['id'] for a in cands)} 的期望文字中")
            elif not any(results[i]["status"] == "passed" for i in inexp):
                bad.append(f"#{n} 段落 {s}：锚点 {'、'.join(inexp)} 未通过")
    unc = [m.start() for m in DIGIT_RE.finditer(B.text) if not covered[m.start()]]
    toks = [m for m in re.finditer(r"[0-9][0-9,.:\-–/]*|[①②③④⑤⑥⑦⑧⑨⑩]", B.text) if not covered[m.start():m.end()].all()]
    for m in toks[:40]:
        li = int(np.searchsorted(B.offs, m.start(), side="right")) - 1
        ctx = B.text[max(0, m.start() - 10):m.end() + 4].replace("\n", "⏎")
        bad.append(f"未登记的数字 L{li + 1}「{m.group(0)}」：…{ctx}…")
    if len(toks) > 40:
        bad.append(f"另有 {len(toks) - 40} 处未登记的数字")
    n_dig = len(DIGIT_RE.findall(B.text))
    return (not bad), f"旁注 {len(rows)} 行，讲稿数字字符 {n_dig} 个，未覆盖 {len(unc)} 个，问题 {len(bad)} 条{('：' + '；'.join(bad[:40])) if bad else ''}", len(rows)


REQUIRED_Q = ["另一份研究说 INTC 是正的", "IV/RV20 > 1，是不是说明期权贵", "我的双贵规则测过没有", "0/4 是不是说明一定亏", "一年能多赚多少"]


def check_briefing_spec(B: BriefDoc, max_lines: int = 150) -> tuple[bool, str, int]:
    """OPT-12 规格：≤ 150 行；路线表 10 分钟路线合计 10、25 分钟路线合计 25；追问 ≥ 10 条且含 5 条必答；表述纪律 5 条；
    讲"为什么不等回落买回"的追问写出 q*；全文没有破折号。"""
    bad = []
    n_lines = len(B.text.rstrip("\n").split("\n"))
    if n_lines > max_lines:
        bad.append(f"{n_lines} 行 > {max_lines}")
    t10 = t25 = 0.0
    for ln in table_lines(B.section("路线"), "| 段落 |"):
        c = split_row(ln)
        if len(c) < 3 or set(c[0]) <= set("-"):
            continue
        mm = re.search(r"([A-Z])–([A-Z])", c[0])
        span = ord(mm.group(2)) - ord(mm.group(1)) + 1 if mm else 1  # "证据展开 A–E" = 5 段
        v = []
        for col in (1, 2):
            m = re.search(r"(各 )?(\d+(?:\.\d+)?) 分钟", c[col])
            v.append(0.0 if m is None else float(m.group(2)) * (span if m.group(1) else 1))
        t10, t25 = t10 + v[0], t25 + v[1]
    if abs(t10 - 10) > 1e-9 or abs(t25 - 25) > 1e-9:
        bad.append(f"路线合计 10 分钟路线 {t10:g}、25 分钟路线 {t25:g}")
    qs = [c for c in B.blocks if c.startswith("问")]
    qtext = B.section("追问") if "追问" in B.blocks else ""
    miss = [q for q in REQUIRED_Q if q not in qtext]
    if len(qs) < 10 or miss:
        bad.append(f"追问 {len(qs)} 条；缺必答：{'、'.join(miss) or '无'}")
    nd = sum(1 for ln in B.section("纪律").split("\n") if ln.startswith("- ")) if "纪律" in B.blocks else 0
    if nd != 5:
        bad.append(f"表述纪律 {nd} 条")
    qwait = [c for c in qs if "等回落" in B.lines[B.blocks[c][0]]]
    if not qwait or not any("q* = (p/P_ass + g)/(g + L)" in B.section(c) for c in qwait):
        bad.append("\"为什么不等回落买回\"的追问没有 q*")
    if "——" in B.text:
        bad.append("含破折号")
    return (not bad), f"{n_lines} 行；路线 {t10:g}/{t25:g} 分钟；追问 {len(qs)} 条；纪律 {nd} 条{('；问题：' + '；'.join(bad)) if bad else ''}", 6


def check_briefing_xrefs(B: BriefDoc, targets: dict) -> tuple[bool, str, int]:
    """讲稿的 §x.y：按同一行里前面最近的 STRATEGY / RF / PLAN 前缀定文档（没有前缀时为 STRATEGY），须能对上该文档的标题。"""
    bad, n = [], 0
    for i, ln in enumerate(B.lines):
        for m in re.finditer(r"§(\d+(?:\.\d+)*)", ln):
            n += 1
            pre = ln[:m.start()]
            pos = {k: pre.rfind(k) for k in targets}
            k = max(pos, key=pos.get) if max(pos.values()) >= 0 else "STRATEGY"
            if m.group(1) not in targets[k].ids:
                bad.append(f"L{i + 1} {k} §{m.group(1)}")
    return (not bad), f"{n} 处 § 引用，{len(bad)} 处无效{('：' + '；'.join(bad)) if bad else ''}", n


# NBIS / CRWV 专项：表格格值来自本次 CSV，独立专项核查另验证其上游计算。
NC_TABLES = "research/valuation/neocloud_2026-11-12/report_tables.csv"
for _nc_sec in ("1", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13"):
    @anchor(f"NC-{_nc_sec}", "NC", _nc_sec, [NC_TABLES],
            "专项表格逐格对本期输出 CSV；事实、现金流及资本索偿由 neocloud/verify.py 另核")
    def _nc_table(sec=_nc_sec):
        import json
        df = csv(NC_TABLES, dtype=str)
        rows = df[df.section == sec]
        if rows.empty:
            raise ValueError(f"专项缺少 §{sec} 数字登记")
        return [ROW(r.key, json.loads(r.cells)[1:]) for r in rows.itertuples()]


# CRWV 替代方法：独立核查上游公式，文档从 CSV 现场读取格值。
CA_TABLES = "research/valuation/crwv_alt_2026-11-13/report_tables.csv"
for _ca_sec in [str(i) for i in range(1, 13)] + ["14"]:
    @anchor(f"CA-{_ca_sec}", "CA", _ca_sec, [CA_TABLES],
            "CRWV 替代估值逐格对账；独立公式与来源核查见 crwv_alt/verify.py")
    def _ca_table(sec=_ca_sec):
        import json
        df = csv(CA_TABLES, dtype=str)
        rows = df[df.section == sec]
        if rows.empty:
            raise ValueError(f"CRWV 重估缺少 §{sec} 数字登记")
        return [ROW(r.key, json.loads(r.cells)[1:]) for r in rows.itertuples()]


# 本周专项采用值：直接读取本期 CSV，不沿用历史报告价。
from cc14.sell.data import ASOF as SELL_ASOF
WS_DIR = f"research/cc14/sell/special/{SELL_ASOF.date()}"


@anchor("WS-1", "WS", "1", [f"{WS_DIR}/summary.csv"],
        "本周专项主值逐格核对 CSV；价格、分类和输入哈希另经 current_week_verify.py 核对")
def _weekly_special():
    df = csv(f"{WS_DIR}/summary.csv")
    if set(df.ticker) != {"NBIS", "CRWV"} or not (df["asof"] == str(SELL_ASOF.date())).all():
        raise ValueError("专项输出不是本期两家公司")
    return [ROW(r.ticker, [f"{r.price:.2f}", f"{r.fair_mid:.2f}", f"{r.over:+.1%}",
                           f"{r.verdict}（有条件）", r.method]) for r in df.itertuples()]


WEEK_CSV = "research/cc14/sell/weekly_summary.csv"


@anchor("WK-1", "WK", "1", [WEEK_CSV], "周更主表逐格来自本期估值、行动与财报期间 CSV")
def _weekly_overview():
    return [ROW(r.ticker, [f"{r.price_quote:.2f}", f"{r.price_val:.2f}", f"{r.fair_mid:.2f}",
                           f"{r.over:+.1%}", r.verdict, r.action, r.ttm_end])
            for r in csv(WEEK_CSV).itertuples()]


@anchor("WK-2", "WK", "2", [WEEK_CSV], "价格与估值影响从 CSV 现场读取，不把方法变化说成纯价格变化")
def _weekly_changes():
    return [ROW(r.ticker, [f"{r.prev_fair_mid:.2f}", f"{r.fair_mid:.2f}", r.prev_verdict, r.verdict,
                           f"{r.over_change_price*100:+.1f}", f"{r.over_change_valuation*100:+.1f}"])
            for r in csv(WEEK_CSV).itertuples()]


# 六只估值专项：表格及数字文字逐格从本次登记CSV读；独立核查另重算上游。
SR_DIR = "research/valuation/six_review_2026-11-14"
for _sr_sec in ('1', '1.1', '2', '3', '6', '7', '7.1', '8'):
    @anchor(f"SR-{_sr_sec}", "SR", _sr_sec, [f"{SR_DIR}/report_tables.csv"],
            "六只重估表格逐格对CSV；来源、现金流、交易及资本索偿另经six_review/verify.py核查")
    def _six_review_table(sec=_sr_sec):
        import json
        df = csv(f"{SR_DIR}/report_tables.csv", dtype=str)
        selected = df[df.section == sec]
        if selected.empty:
            raise ValueError(f"六只专项缺少 §{sec} 表格数字登记")
        return [ROW(r.key, json.loads(r.cells)[1:]) for r in selected.itertuples()]

for _sr_sec in ('4', '5'):
    @anchor(f"SR-{_sr_sec}", "SR", _sr_sec, [f"{SR_DIR}/report_prose.csv"],
            "资本说明与交易数值文字直接对本次CSV登记，不能沿用其他期数值")
    def _six_review_prose(sec=_sr_sec):
        df = csv(f"{SR_DIR}/report_prose.csv", dtype=str)
        selected = df[df.section == sec]
        if selected.empty:
            raise ValueError(f"六只专项缺少 §{sec} 文字登记")
        return [IN(r.text) for r in selected.itertuples()]


RVC_DIR = "research/cc14/sell/cards/revision_2026-11-15"


@anchor("RVC-1", "RVC", "1", [f"{RVC_DIR}/summary.csv"], "行动卡修订名单、双估值及诊断边界逐格对CSV，不混用旧单点")
def _revision_card_summary():
    return [ROW(r.ticker, [f"{getattr(r, k):,.2f}" for k in ("quote_price", "comparison_price", "dcf", "earnings")]
                + [r.status, f"{r.gate:,.2f}" if r.candidate else "不适用"])
            for r in csv(f"{RVC_DIR}/summary.csv").itertuples()]


@anchor("RVC-2", "RVC", "2", [f"{RVC_DIR}/contracts.csv"], "修订选约与挂单逐格对CSV；原始链、底价重算和图像另经专项核查")
def _revision_card_contracts():
    return [ROW(f"{r.ticker}·{r.expiry}·{r.strike:g}",
                [f"{getattr(r, k):,.2f}" for k in ("bid", "ask", "floor", "start", "lowest")]
                + [str(getattr(r, k)) for k in ("lots20", "lots30", "daily_cap")])
            for r in csv(f"{RVC_DIR}/contracts.csv").itertuples()]


CLC_DIR = "research/cc14/sell/cards/classic_2026-11-15"


@anchor("CLC-1", "CLC", "1", [f"{CLC_DIR}/display_lines.csv"],
        "经典版行动卡全部数字文字来自CSV；代表合约、概率、年化及行权收入另经classic_card.py核查")
def _classic_card_lines():
    df = csv(f"{CLC_DIR}/display_lines.csv", dtype=str)
    if df.empty:
        raise ValueError("经典版缺少图文数字登记")
    return [IN(r.text) for r in df.itertuples()]


MTC_DIR = "research/cc14/sell/cards/methods_2026-11-15"


@anchor("MTC-1", "MTC", "1", [f"{MTC_DIR}/methods.csv"],
        "方法简介、显式预测期及字符数从CSV核对；另检查每段含标题不超过用户字数限制")
def _card_method_notes():
    return [ROW(r.title, [r.text, str(r.char_count), str(r.limit)])
            for r in csv(f"{MTC_DIR}/methods.csv").itertuples()]


WKC_DIR = f"research/cc14/sell/cards/weekly_{SELL_ASOF.date()}"


@anchor("WKC-1", "WKC", "1", [f"{WKC_DIR}/display_lines.csv"],
        "本周最终行动卡的全部数值文字对CSV；另由独立核查对原始快照、估值门槛、底线和容量")
def _weekly_card_lines():
    frame = csv(f"{WKC_DIR}/display_lines.csv", dtype=str)
    if frame.empty:
        raise ValueError("本期最终行动卡缺少数字登记")
    return [IN(r.text) for r in frame.itertuples()]


RA22_DIR = 'research/valuation/reassessment_2026-11-22'
for _section in map(str, range(8)):
    @anchor('RA22-' + _section, 'RA22', _section, [f'{RA22_DIR}/display_lines.csv'],
            '下跌后估值复核逐节数字文字对CSV；新来源、采用基准及现行门槛另经独立核查')
    def _reassessment_lines(section=_section):
        frame = csv(f'{RA22_DIR}/display_lines.csv', dtype=str)
        selected = frame[frame.section == section]
        if selected.empty:
            raise ValueError('复核报告缺章节数字登记：' + section)
        return [IN(r.text) for r in selected.itertuples()]


RAC_DIR = 'research/cc14/sell/cards/reassessed_2026-11-22'


@anchor('RAC-1', 'RAC', '1', [f'{RAC_DIR}/display_lines.csv'],
        '估值复核修订卡全部数字文字对CSV；独立核查确保原合约不变及最新判断一致')
def _reassessed_card_lines():
    frame = csv(f'{RAC_DIR}/display_lines.csv', dtype=str)
    if frame.empty:
        raise ValueError('修订卡缺少数字登记')
    return [IN(r.text) for r in frame.itertuples()]


# ============================================================================================ main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strategy", default=str(ROOT / "research" / "STRATEGY_OPTION_SELLING.md"))
    ap.add_argument("--findings", default=str(ROOT / "research" / "RESEARCH_FINDINGS.md"))
    ap.add_argument("--briefing", default=str(ROOT / "research" / "BRIEFING.md"), help="汇报讲稿（默认 research/BRIEFING.md）")
    ap.add_argument("--briefing-numbers", default=str(ROOT / "research" / "strategy" / "briefing_numbers.md"), help="讲稿数字登记（旁注）")
    ap.add_argument("--out-dir", default=str(ROOT / "research" / "strategy"))
    a = ap.parse_args()
    S, RF = Doc(Path(a.strategy), "STRATEGY"), Doc(Path(a.findings), "RESEARCH_FINDINGS")
    B = BriefDoc(Path(a.briefing))
    PL = Doc(ROOT / "research" / "codex_review" / "PLAN.md", "PLAN")
    NC = Doc(ROOT / "research/valuation/neocloud_2026-11-12/REPORT.md", "NEOCLOUD")
    CA = Doc(ROOT / "research/valuation/crwv_alt_2026-11-13/REPORT.md", "CRWV_ALT")
    WS = Doc(ROOT / WS_DIR / "REPORT.md", "WEEKLY_SPECIAL")
    WK = Doc(ROOT / "research/cc14/sell/WEEKLY_UPDATE.md", "WEEKLY_UPDATE")
    SR = Doc(ROOT / SR_DIR / "REPORT.md", "SIX_REVIEW")
    RVC = Doc(ROOT / RVC_DIR / "README.md", "REVISION_CARD")
    CLC = Doc(ROOT / CLC_DIR / "README.md", "CLASSIC_CARD")
    MTC = Doc(ROOT / MTC_DIR / "README.md", "CARD_METHODS")
    WKC = Doc(ROOT / WKC_DIR / "README.md", "WEEKLY_FINAL_CARD")
    RA22 = Doc(ROOT / RA22_DIR / 'REPORT.md', 'VALUATION_REASSESSMENT')
    RAC = Doc(ROOT / RAC_DIR / 'README.md', 'REASSESSED_CARD')
    docs = {"S": S, "RF": RF, "B": B, "NC": NC, "CA": CA, "WS": WS, "WK": WK, "SR": SR, "RVC": RVC, "CLC": CLC, "MTC": MTC, "WKC": WKC, "RA22": RA22, "RAC": RAC}
    rows = []
    for an in ANCHORS:
        r = evaluate(an, docs)
        rows.append(r)
        flag = "OK  " if r["status"] == "passed" else "FAIL"
        print(f"[{flag}] {r['id']:14s} {r['doc']} {r['section']:6s} {r['n_ok']}/{r['n_items']}")
        for m in r["missing"]:
            print(f"         {m}")
    struct = []
    for d, other in ((S, RF), (RF, S)):
        ok, det, n = check_xrefs(d, other)
        struct.append(dict(id=f"xref-{d.label}", doc=d.label, section="全文", status="passed" if ok else "failed", n_items=n,
                           n_ok=n if ok else None, missing=[] if ok else [det], basis="§x.y 交叉引用须能对上本文标题；指向其他文档的只核对指向策略文档的那部分", detail=det))
        ok, det, n = check_paths(d)
        struct.append(dict(id=f"paths-{d.label}", doc=d.label, section="全文", status="passed" if ok else "failed", n_items=n,
                           n_ok=n if ok else None, missing=[] if ok else [det], basis="反引号中的项目路径须存在（模板、未来产物按 PATH_EXEMPT 逐条豁免）", detail=det))
    res_by_id = {r["id"]: r for r in rows}
    for sid, fn, basis in (("briefing-numbers", lambda: check_briefing_numbers(B, Path(a.briefing_numbers), res_by_id),
                            "旁注逐行：文字在所列段落出现；锚点行由所列讲稿锚点核对（文字是其期望文字的片段、锚点通过）；讲稿每个数字与圈码都被登记"),
                           ("briefing-spec", lambda: check_briefing_spec(B), "OPT-12：≤ 150 行、路线 10/25 分钟、追问 ≥ 10 条含 5 条必答、纪律 5 条、q*、无破折号"),
                           ("xref-BRIEFING", lambda: check_briefing_xrefs(B, {"STRATEGY": S, "RF": RF, "PLAN": PL}),
                            "讲稿 § 引用按同行最近的 STRATEGY/RF/PLAN 前缀对上该文档标题"),
                           ("paths-BRIEFING", lambda: check_paths(B), "讲稿反引号中的项目路径须存在")):
        ok, det, n = fn()
        struct.append(dict(id=sid, doc="BRIEFING", section="全文", status="passed" if ok else "failed", n_items=n,
                           n_ok=n if ok else None, missing=[] if ok else [det], basis=basis, detail=det))
    for s_ in struct:
        print(f"[{'OK  ' if s_['status'] == 'passed' else 'FAIL'}] {s_['id']:22s} {s_['detail']}")
    allr = rows + struct
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame([{k: (" | ".join(v) if isinstance(v, list) else v) for k, v in r.items() if k != "detail"} for r in allr])
    df.to_csv(out_dir / "V_doc_numbers.csv", index=False)
    n_items = int(sum(r["n_items"] for r in rows))
    fails = [f"{r['id']} {r.get('doc')} {r.get('section')}: {'；'.join(r['missing'])}" for r in allr if r["status"] != "passed"]
    print(f"\n锚点 {len(rows)} 条（{n_items} 个数字或表格格），结构检查 {len(struct)} 项；失败 {len(fails)} 项 -> {out_dir / 'V_doc_numbers.csv'}")
    import hashlib
    import verify_status as VS
    code = VS.finish(out_dir, "verify_doc_numbers", len(allr), fails,
                     "范围：正本文档 §0.2、§0.6、§0.8、§2.3、§3.2、§6.3、§6.5、§12.1，RESEARCH_FINDINGS §2、§4.2.4、§10.6，以及汇报讲稿 BRIEFING.md "
                     "的数字对上游 CSV（或按文档规则从冻结数据重算）；讲稿的草案参数与门槛核对正本原文，旁注逐行对账并要求讲稿每个数字都被登记。"
                     "只证明文档转录与数据一致，不证明数据或结论正确。口径差异写在 V_doc_numbers.csv 的 basis 列。",
                     outputs=[out_dir / "V_doc_numbers.csv"],
                     extra=dict(n_anchors=len(rows), n_numbers_checked=n_items,
                                strategy=str(S.path), strategy_sha256=hashlib.sha256(S.path.read_bytes()).hexdigest(),
                                findings=str(RF.path), findings_sha256=hashlib.sha256(RF.path.read_bytes()).hexdigest(),
                                briefing=str(B.path), briefing_sha256=hashlib.sha256(B.path.read_bytes()).hexdigest(),
                                briefing_numbers=str(Path(a.briefing_numbers)),
                                briefing_numbers_sha256=hashlib.sha256(Path(a.briefing_numbers).read_bytes()).hexdigest()
                                if Path(a.briefing_numbers).exists() else None))
    sys.exit(code)


if __name__ == "__main__":
    main()
