"""cc14-rich §4 的 A1、A2、A4、A5：描述与假设检验（面板见 panel.py，规格 research/cc14/rich/SPEC.md v0.3）。

输入（只读）：data/cc14/rich/panel.parquet（周首决策日，A1、A2、A5）、alldays.parquet（全部合格链文件日，A4）。
输出：research/cc14/rich/study/ 下 STUDY.md、a1_*.csv、a2_*.csv、a4_*.csv、a5_*.csv、run_manifest_study.json。

口径（§1、§4）
  T1_vol（v0.3）= 每名 Σ(T1/S_t)/Σvega_S（每 1 元股价的口径，与股价水平无关；与 panel.t1_vol_pooled 同法），
  再对名字取算术平均（名字等权）。敏感性：合约加权 Σ(T1/S_t)/Σvega_S；v0.2 公式 ΣT1/Σ(vega_S·S_t)（按美元 vega
  加权，股价涨得多的名字权重落在高价时期；同一（名字, 戳）内两式相同），用于 A1 一族与 H1–H5。
  其他比值量（保留率、年化 T1、年化 T3、T3 均值、概率）同样"每名比值之和 → 名字等权"。
  合并 = 21 只（持仓组 6 只 + 对照组 15 只，不含只列出的 MRVL）；只用已实现的候选（realised）。
推断
  日历季度整块自助 N_BOOT 次：每次有放回抽取与原样本同数的季度，块内全部名字、全部候选一起进出；
  季度块 < MIN_BLOCKS 时不报 CI 与 p。单侧 p = 自助统计量 ≤ 0 的比例。每族 Holm 校正。
A1  格 = 虚值档 × 期限档（15 格），另分月度/周度；三段与全期；合并、持仓组、对照组、持仓组去掉 INTC、仅 FORM ENTG；
    名字层面；(t, e] 收益三分位（每名 × 期限档内分三组）诊断。"贵"只用于合并组、持仓组 mid 口径的 15 格一族
    （Holm 后单侧 p < 0.05，且三段中至少两段 T1_vol > 0）。
A2  每个信号在（虚值档 × 期限档）格内按名字内分位分五组（并列同组），再跨格合并；Q5 − Q1 = 同时出现在 Q1 与 Q5 的名字
    的 (T1_vol_Q5 − T1_vol_Q1) 等权平均。H1–H5 以 mid 口径判定（bid 另报），族 = 5，Holm；段条件：Q1、Q5 都有
    ≥ MIN_NE 个不同（名字, 到期）的段为"足够"，足够段 ≥ 2 且全部为正；对照组 Q5 − Q1 > 0。稳健性：季度 × 格内
    （名字, 戳）单元的截面 Spearman，季度均值与块自助 CI。
A4  全部合格链文件日；跨/不跨（时点一致版为主，实际日版对照）；距财报分档（每档不同财报事件数，< MIN_EVENTS 标样本不足）；
    预先规定的配对比较 X（E 前 16–25 个交易日开仓、DTE 25–52、跨 E）对 Y（E 后第 1–5 个交易日开仓、DTE 25–52、不跨），
    同一虚值档内比较年化 T1_bid 与年化 T3（Σ/Σ(DTE/365)），每次财报取各共同虚值档之差的平均，按财报季度整块自助。
A5  按期限档：T1_vol 与年化 T1 = Σ(T1/S_t)/Σ(DTE/365)（不逐张年化），另报年化 T3；结论限定 7–52 天。

运行（项目根目录）：/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/study.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import beta as beta_dist, norm, spearmanr

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.rich import panel as rp  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402

OUT = ROOT / "research" / "cc14" / "rich" / "study"
SPEC = ROOT / "research" / "cc14" / "rich" / "SPEC.md"
RF = ROOT / "research" / "RESEARCH_FINDINGS.md"
TTRIM = ROOT / "research" / "strategy" / "T_trim_execution.md"

N_BOOT = 2000
SEED = 20260929
MIN_BLOCKS = 8                      # §4 推断：季度块 < 8 不报 CI
MIN_NE = 30                         # A2 段条件：Q1、Q5 各 ≥ 30 个不同（名字, 到期）
MIN_EVENTS = 30                     # A4：每档 / 每段 ≥ 30 个不同财报事件
MIN_NE_NAME = rp.MIN_NAME_EXPIRY    # §2（R7）：不同（名字, 到期）< 60 只列数字
ALPHA = 0.05
CI_Q = (2.5, 97.5)
MIN_UNITS = 10                      # Spearman：季度 × 格内至少 10 个（名字, 戳）单元
N_QUINT = 5
MIN_NE_CELL = 10                    # A1 敏感性：只保留格内不同（名字, 到期）≥ 10 的名字
NEAR_BAND = (0.02, 0.10)            # Holm p 落在此区间的检验另做种子敏感性
N_SEEDS = 20
SEEDS_SENS = [SEED + 1000 * k for k in range(1, N_SEEDS + 1)]   # 与主种子（SEED + 季度数）不重叠
B_HIGH = 50000                      # Holm p 接近阈值时，以 B_HIGH 次自助重算整族的原始 p，判定以此为准
SEED_HIGH = SEED + 500              # 与主种子、敏感性种子都不重叠
Z_MC = 2.0                          # 蒙特卡罗区间：原始 p 的精确二项（Clopper–Pearson）区间，置信度 = 1 − 2Φ(−Z_MC)
R_MC = 0.4                          # 触发复核：Holm p 的蒙特卡罗半宽 ≥ R_MC × |Holm p − ALPHA|（见 check_trigger）
NAME_RULE_SCOPES = ["仅 FORM ENTG"]  # §2（R7）：成员中有名字不同（名字, 到期）< MIN_NE_NAME 时，该组只列数字

POOLED = [t for t in rp.NAMES if t not in rp.LIST_ONLY]
HOLD = list(rp.HOLD)
CTRL = list(rp.CTRL)
SCOPES = {"合并": POOLED, "持仓组": HOLD, "对照组": CTRL,
          "持仓组去掉 INTC": [t for t in HOLD if t != "INTC"], "仅 FORM ENTG": ["FORM", "ENTG"]}
MAIN_SCOPES = ["合并", "持仓组", "对照组"]
A1_FAMILY_SCOPES = ["合并", "持仓组"]          # §6：只有这两组的 A1 格可写"贵"
PERIODS = ["all", "P1", "P2", "P3"]
PLABEL = rp.PERIOD_LABEL
OTM = [b[2] for b in sg.OTM_BINS]
DTE = [b[2] for b in sg.DTE_BINS]
CELLS = [(o, d) for o in OTM for d in DTE]
MONTHLY = {"all": None, "月度": True, "周度": False}
NAME_INDEX = {t: i for i, t in enumerate(rp.NAMES)}

# A2 信号：(列, 编号, 说明, 行限制)
HYPS = [("G3_pct", "H1", "G3 IV 对预测（剔除财报事件）高", None),
        ("G4_pct", "H2", "G4 模型溢价高", None),
        ("G1_pct", "H3", "G2 IV 分位高", None),
        ("G7_evratio", "H4", "跨财报且事件波动比 σ_E/s 高", "cross"),
        ("G6_pct", "H5", "G6 call 偏度高（只看虚值 ≥ 5%）", "otm5")]
EXPLORE = [("G3_inc_pct", "G3 含事件版本"), ("G5_pct", "G5 期限结构"), ("G8_ret5_pct", "G8 过去 5 日收益"),
           ("G8_ret21_pct", "G8 过去 21 日收益"), ("G8_dd252_pct", "G8 距 252 日高点回撤"), ("G9_pct", "G9 RV5/RV63"),
           ("G10_pct", "G10 SPY 30 天 IV")]

# A4
X_DAYS, Y_DAYS, PAIR_DTE = (16, 25), (1, 5), (25, 52)
BINS_A4 = ["财报前 0–5", "财报前 6–15", "财报前 16+", "财报后 1–5"]

DEVIATIONS = [
    "T1_vol 按 SPEC v0.3 §1：每名 Σ(T1/S_t)/Σvega_S（每 1 元股价口径，与股价水平无关），与 panel.t1_vol_pooled 同法。"
    "v0.2 的 ΣT1/Σ(vega_S·S_t) 在同一（名字, 戳）内与之相同，跨戳按美元 vega 加权（股价涨得多的名字把权重放在高价时期），"
    "作为 A1 一族与 H1–H5 的敏感性另报，不参与主判定。",
    "名字等权的实现：每名 Σ(T1/S_t)/Σvega_S，再对名字取算术平均；评审 R1(4) 的"
    "“权重 = 1/（戳, 格）数”未采用，因为它会让每名内部变成逐单元比值的均值，与“格内之和的比值”冲突。",
    "A1“贵”的一族 = 合并组与持仓组各 15 格（mid 口径，月度与周度合并、全期），各自 Holm；“三段同号”取三段中至少两段 T1_vol > 0。"
    "bid 口径按同一规则另报，结论写作“bid 口径为正”，不写“贵”。",
    "A2 的 H1–H5 以 mid 口径判定（§4 A1：“哪里最贵”看 T1_mid），bid 口径的 Holm 结果另报；Q5 − Q1 = 同时有 Q1 与 Q5 的名字"
    "的差的等权平均（名字内配对，避免名字构成随分组变化）。",
    f"A2 五分组在合并 21 只的已实现候选上、（虚值档 × 期限档）格内按名字内分位排序（并列同组，组号 = ⌈{N_QUINT}·平均秩/n⌉），"
    "各组别、各段沿用同一组号。",
    "H4 取“跨财报”（时点一致版 G7_cross_eff_asof，含“不确定”按跨处理）的候选，按原始比值 G7_evratio 五分组（§3：G7 用原始比值，不做分位）。",
    "H5 只用虚值 ≥ 5% 的候选（G6 是 10% 虚值处的偏度，§4 H5 的对象是虚值 call）。",
    "A2 段条件中的“同号”取与假设方向相同（> 0）；对照组条件取对照组全期 Q5 − Q1 > 0（只看符号，不要求 CI）。",
    f"Spearman 稳健性的单元 = （名字, 戳, 虚值档, 期限档）：y = 单元内 Σ(T1/S_t)/Σvega_S，x = 单元内信号均值；每季度在各格内"
    f"算截面 Spearman（单元 ≥ {MIN_UNITS}），按单元数加权成季度值。",
    "A4 分档：t 在上一次财报后 1–5 个交易日（earn_days_since，t = 反应首日记 1）优先记“财报后 1–5”；其余按时点一致的"
    "earn_days_to_asof 分档，距离 0（t 为公布日、盘后公布）并入“财报前 0–5”。事件数按实际财报日计。",
    "A4 配对：X 用时点一致版（earn_days_to_asof ∈ [16, 25] 且 G7_cross_eff_asof），Y 用 earn_days_since ∈ [1, 5] 且"
    " G7_state_asof = 不跨；实际日版作敏感性。每次财报取两边共有的虚值档，档内年化后相减，再对档取等权平均；"
    "以财报为单位等权（不再按名字等权），自助按财报日所在季度整块抽取；判定用双侧 p（两个度量 Holm）、段条件（每段 ≥ 30 次财报）"
    "与对照组同号。",
    "持有年数取 DTE/365（§4 A5）；T4 年化列用 Σ(b/S_t)/Σ(DTE/365)，只在 T3 旁边出现。",
    "季度块 < 8 时不报 CI 与 p（P3 = 2025–26 只有 7 个季度，段内只报点估计）。",
    f"A1 敏感性的“名字门槛”取格内 ≥ {MIN_NE_CELL} 个不同（名字, 到期）（规格未给数值；取 10 使每名在格内至少有约一个季度的"
    "独立到期）；名字集合按全期确定，三段沿用同一集合。",
    f"种子敏感性（规格未规定）：触发复核的检验另取 {N_SEEDS} 个种子重算整族；主结果仍用固定种子 {SEED}。",
    "Holm 校正时原始自助 p = 0 以分辨率（单侧 1/N_BOOT，双侧 2/N_BOOT）代入，得到上界；判定按上界做，比按 0 做更保守。",
    f"触发复核（规格未规定）：Holm p 落在 {NEAR_BAND[0]}–{NEAR_BAND[1]}，或 Holm p 的蒙特卡罗半宽（全族原始 p 换成精确二项区间上 / 下限后"
    f"再做 Holm，取朝阈值一侧）≥ {R_MC:g} × |Holm p − {ALPHA}|。第二条针对原始 p 只来自极少次越过的情形"
    "（半宽与距离之比的算例见 §2）。触发后以 "
    f"{B_HIGH} 次自助（种子 {SEED_HIGH}）重算整族原始 p 再做 Holm；原始 p 的精确二项（Clopper–Pearson，置信度 1 − 2Φ(−{Z_MC:g})）"
    f"区间上下限各做一次 Holm，区间整体 < {ALPHA} 记 p 条件满足，整体 ≥ {ALPHA} 记不满足，"
    f"跨过 {ALPHA} 记“不确定（随自助抽样变化）”，此时 A1 不写“贵”或“bid 口径为正”，A2、A4 不写“成立”。{N_BOOT} 次仍是 CI 与表中主 p 的口径。",
    "A1 通过或“不确定”的格另报名字构成：逐名 T1_vol、对名字等权估计的贡献（= 该名 T1_vol ÷ 名字数，贡献之和 = 格内估计）"
    "与不同到期数；“驱动名字”= 按贡献从大到小累加、贡献之和首次不小于格内估计的最少几只名字（其余名字合计贡献不为正）；"
    "另报去掉贡献最大的一只后的名字等权估计（点估计，不做自助）。",
    "A2 信号覆盖（§4.5）：候选因信号为 NaN 不进五分组，按组别 × 时期报剔除比例，并拆出“原始值有、名字内分位不足”的部分；"
    "被剔除的候选不回填（§3），A2 的结论只适用于有信号的候选。",
    "前视：G3（由 G1_ex 算出）、G4（cross_J、n_ex）、G1_ex 与 G7 事件波动比用实际财报公布日（SPEC v0.3 已知局限），"
    "未改为时点一致版；前视通常只会让 H 更容易成立，所以 H 判定为“不成立”时方向是保守的，判定为“成立”时须复核。",
    "§0 的 A1 结论句中，每格先写同格 T3（每张均值与年化，名字等权，均带季度块 CI），权利金（(b − f)/S_t）只在其后并列（§1 PR1）。",
    f"§2（R7）的“只列数字”：{'、'.join(NAME_RULE_SCOPES)} 的成员中有名字全期不同（名字, 到期）< {MIN_NE_NAME} 时，§3.3 中该组各行标“只列数字”"
    "（CI 照列，不作结论）；名单与计数从 a1_names 现场读取。",
]


# ================================================================== 小工具
def sha256(p: Path) -> str:
    return rp.sha256(p)


def rel(p) -> str:
    return rp.rel(p)


def qindex(t: pd.Series) -> np.ndarray:
    t = pd.to_datetime(t)
    return (t.dt.year * 4 + (t.dt.month - 1) // 3).to_numpy()


def qlabel(code: int) -> str:
    return f"{code // 4}Q{code % 4 + 1}"


def holm(p) -> np.ndarray:
    """Holm 逐步校正；NaN 视为 1。"""
    p = np.asarray(p, float)
    p = np.where(np.isnan(p), 1.0, p)
    m = len(p)
    order = np.argsort(p, kind="mergesort")
    adj = np.empty(m)
    run = 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (m - i) * p[k]))
        adj[k] = run
    return adj


def holm_floor(p, floor: float) -> tuple[np.ndarray, np.ndarray]:
    """Holm；原始 p = 0（自助中没有一次越过 0）只说明 p < floor（自助分辨率），以 floor 代入。
    返回 (校正后 p, 是否只是上界)：上界来自 floor 代入的值（含经逐步取大继承来的），报告写“< 值”。"""
    p = np.asarray(p, float)
    p = np.where(np.isnan(p), 1.0, p)
    zero = p == 0
    q = np.where(zero, floor, p)
    m = len(q)
    order = np.argsort(q, kind="mergesort")
    adj, bound = np.empty(m), np.zeros(m, bool)
    run, rb = 0.0, False
    for i, k in enumerate(order):
        v = min(1.0, (m - i) * q[k])
        if v > run:
            run, rb = v, bool(zero[k])
        elif v == run:
            rb = rb and bool(zero[k])
        adj[k], bound[k] = run, rb
    return adj, bound


def near_alpha(p_holm) -> bool:
    return bool(np.isfinite(p_holm) and NEAR_BAND[0] <= p_holm <= NEAR_BAND[1])


def seed_check(pfun, floor: float, targets) -> dict:
    """pfun(seed) → 一族原始 p（与主结果同序）。对 targets 中的位置返回 {位置: 种子结果}。
    每个种子重算整族再做 Holm（Holm p 依赖族内其他 p 的排序）。"""
    if not len(targets):
        return {}
    raw = np.vstack([np.asarray(pfun(s), float) for s in SEEDS_SENS])
    adj = np.vstack([holm_floor(r, floor)[0] for r in raw])
    return {i: {"seed_n": len(SEEDS_SENS), "seed_pass": int((adj[:, i] < ALPHA).sum()),
                "seed_p_raw_sd": float(np.nanstd(raw[:, i], ddof=1)), "seed_p_holm_min": float(adj[:, i].min()),
                "seed_p_holm_max": float(adj[:, i].max())} for i in targets}


SEED_COLS = ["seed_n", "seed_pass", "seed_p_raw_sd", "seed_p_holm_min", "seed_p_holm_max"]


def mc_se(p_raw: float, B: int = N_BOOT, two_sided: bool = False) -> float:
    """原始自助 p 的蒙特卡罗标准误：单侧 √(p(1 − p)/B)；双侧 p = 2q 时为 2√(q(1 − q)/B)。"""
    if not np.isfinite(p_raw):
        return np.nan
    if two_sided:
        q = min(p_raw, 1.0) / 2
        return float(2 * np.sqrt(q * (1 - q) / B))
    return float(np.sqrt(p_raw * (1 - p_raw) / B))


P_STATUS = ("满足", "不满足", "不确定")
HB_COLS = ["p_raw_hiB", "p_holm_hiB", "p_holm_hiB_lo", "p_holm_hiB_hi"]
WHY_BAND, WHY_MC = "band", "mc"


def mc_interval(p_raw, B: int = N_BOOT, two_sided: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """原始自助 p 的蒙特卡罗区间（逐个）：越过次数 k = p·B（双侧 p = 2q 时 k = q·B），取精确二项
    Clopper–Pearson 区间，置信度 1 − 2Φ(−Z_MC)（Z_MC = 2 时约 95.45%）。k = 0 或 1 时正态标准误不可靠，
    精确区间仍给出上限（k = 0：约 3.8/B）。双侧再乘 2，截到 [0, 1]。NaN 原样返回。"""
    p = np.atleast_1d(np.asarray(p_raw, float))
    a = 2 * norm.sf(Z_MC)
    q = p / 2 if two_sided else p
    k = np.round(np.where(np.isfinite(q), q, 0) * B)
    lo = np.where(k > 0, beta_dist.ppf(a / 2, np.maximum(k, 1), B - k + 1), 0.0)
    hi = np.where(k < B, beta_dist.ppf(1 - a / 2, k + 1, np.maximum(B - k, 1)), 1.0)
    mult = 2.0 if two_sided else 1.0
    lo, hi = np.clip(mult * lo, 0, 1), np.clip(mult * hi, 0, 1)
    bad = ~np.isfinite(p)
    return np.where(bad, np.nan, lo), np.where(bad, np.nan, hi)


def holm_mc(p_raw, floor: float, B: int = N_BOOT, two_sided: bool = False):
    """一族的 Holm 点值与蒙特卡罗区间：点值 = holm_floor(p)；下 / 上界 = 把全族原始 p 同时换成
    mc_interval 的下 / 上限再做 Holm（Holm 对每个原始 p 单调不减，所以同时换得到的是区间的端点）。"""
    p = np.asarray(p_raw, float)
    adj, _ = holm_floor(p, floor)
    lo, hi = mc_interval(p, B, two_sided)
    fin = np.isfinite(p)
    a_lo, _ = holm_floor(np.where(fin, lo, np.nan), floor)
    a_hi, _ = holm_floor(np.where(fin, np.maximum(hi, np.where(p == 0, floor, 0)), np.nan), floor)
    # holm_floor 会把 0 换成 floor；下界允许为 0
    a_lo = np.where(fin & (lo == 0), np.minimum(a_lo, adj), a_lo)
    return adj, a_lo, a_hi


def check_trigger(p_raw, floor: float, B: int = N_BOOT, two_sided: bool = False) -> np.ndarray:
    """哪些检验要复核（返回原因数组，""= 不复核）：
    band：Holm p 落在 NEAR_BAND；
    mc：Holm p 的蒙特卡罗半宽（朝阈值一侧：Holm p < ALPHA 时取 上界 − 点值，否则取 点值 − 下界）
        ≥ R_MC × |Holm p − ALPHA|。例：15 格一族中原始 p 来自 1 次越过（1/2000），Holm p 0.0075，
        上界约 0.043，半宽约为距离的 0.8 倍，触发。"""
    p = np.asarray(p_raw, float)
    adj, a_lo, a_hi = holm_mc(p, floor, B, two_sided)
    out = np.full(len(p), "", dtype=object)
    for i in range(len(p)):
        if not np.isfinite(p[i]):
            continue
        if near_alpha(adj[i]):
            out[i] = WHY_BAND
            continue
        dist = abs(adj[i] - ALPHA)
        half = (a_hi[i] - adj[i]) if adj[i] < ALPHA else (adj[i] - a_lo[i])
        if np.isfinite(half) and half >= R_MC * dist:
            out[i] = WHY_MC
    return out


def trigger_ratio(k: int, m: int, B: int = N_BOOT) -> float:
    """算例：m 个检验一族，最小原始 p = k/B（k 次越过），其余 p = 0.5；返回该检验朝阈值一侧的
    蒙特卡罗半宽 ÷ |Holm p − ALPHA|（check_trigger 的 (b) 条件：≥ R_MC 触发）。"""
    p = np.array([k / B] + [0.5] * (m - 1))
    adj, a_lo, a_hi = holm_mc(p, 1.0 / B, B)
    half = (a_hi[0] - adj[0]) if adj[0] < ALPHA else (adj[0] - a_lo[0])
    return float(half / abs(adj[0] - ALPHA))


def trigger_examples() -> str:
    """§2 的触发算例（由函数现场计算）。"""
    out = []
    for m in (len(CELLS), len(HYPS)):
        for k in (0, 1, 2):
            r = trigger_ratio(k, m)
            out.append(f"{m} 个检验一族、{k} 次越过：比值 {r:.2f}，{'触发' if r >= R_MC else '不触发'}")
    return "；".join(out)


def resolve_near(p_main, floor: float, pfun_hi, two_sided: bool = False) -> dict:
    """p 条件的判定（一族）。p_main = 主结果（N_BOOT 次）的原始 p。
    check_trigger 不触发的检验按主结果判定；触发的（Holm p 在 NEAR_BAND，或蒙特卡罗半宽相对到阈值的距离大）
    以 pfun_hi()（B_HIGH 次自助、整族）重算原始 p 再做 Holm，并以 mc_interval（B_HIGH）的上下限各做一次 Holm
    得到区间：区间整体 < ALPHA 记“满足”，整体 ≥ ALPHA 记“不满足”，跨过 ALPHA 记“不确定”。
    返回按列数组：status、why（触发原因）与 HB_COLS。"""
    p_main = np.asarray(p_main, float)
    m = len(p_main)
    adj, _ = holm_floor(p_main, floor)
    why = check_trigger(p_main, floor, N_BOOT, two_sided)
    trig = why != ""
    status = np.array(["满足" if (np.isfinite(a) and a < ALPHA) else "不满足" for a in adj], dtype=object)
    out = {c: np.full(m, np.nan) for c in HB_COLS}
    if trig.any() and pfun_hi is not None:
        ph = np.asarray(pfun_hi(), float)
        fl = (2.0 if two_sided else 1.0) / B_HIGH
        a_mid, a_lo, a_hi = holm_mc(ph, fl, B_HIGH, two_sided)
        for i in np.flatnonzero(trig):
            out["p_raw_hiB"][i], out["p_holm_hiB"][i] = ph[i], a_mid[i]
            out["p_holm_hiB_lo"][i], out["p_holm_hiB_hi"][i] = a_lo[i], a_hi[i]
            status[i] = "满足" if a_hi[i] < ALPHA else ("不满足" if a_lo[i] >= ALPHA else "不确定")
    return {"status": status, "why": why, **out}


_W: dict = {}


def block_weights(nq: int, B: int = N_BOOT, seed: int = SEED) -> np.ndarray:
    """B × nq 的季度抽取次数矩阵（有放回抽 nq 个季度）。同一 (nq, B, seed) 复用同一矩阵。"""
    k = (nq, B, seed)
    if k not in _W:
        rng = np.random.default_rng(seed + nq)
        idx = rng.integers(0, nq, size=(B, nq))
        W = np.zeros((B, nq))
        np.add.at(W, (np.arange(B)[:, None], idx), 1.0)
        _W[k] = W
    return _W[k]


def prep(d: pd.DataFrame) -> pd.DataFrame:
    """加统计用列：q（季度码）、ni（名字码）、x1（全 1）、yrs（DTE/365）、T1m、T1b（÷S_t）、bS、ne（名字×到期码）。"""
    d = d.copy()
    d["q"] = qindex(d["t"])
    d["ni"] = d["ticker"].map(NAME_INDEX).astype(int)
    d["x1"] = 1.0
    d["yrs"] = d["dte"] / 365.0
    d["T1m"] = d["T1_mid"] / d["S"]
    d["T1b"] = d["T1_bid"] / d["S"]
    d["bS"] = d["bid"] / d["S"]
    d["vD"] = d["vega_S"] * d["S"]          # 美元 vega（每 1 个波动率点、每股），v0.2 公式的分母
    d["ne"] = pd.factorize(d["ticker"].astype(str) + "|" + d["expiry"].astype(str))[0]
    return d


def n_ne(d: pd.DataFrame) -> int:
    return int(np.unique(d["ne"].to_numpy()).size) if len(d) else 0


def _mats(d: pd.DataFrame, num: str, den: str, ew: bool = True):
    """季度 × 名字 的 Σnum、Σden 矩阵（只保留有数据的季度与名字）。ew = False 时名字合成一列。"""
    q = d["q"].to_numpy()
    q0 = q.min()
    qi = q - q0
    K = len(NAME_INDEX) if ew else 1
    ni = d["ni"].to_numpy() if ew else np.zeros(len(d), int)
    Q = int(qi.max()) + 1
    key = qi * K + ni
    N = np.bincount(key, weights=d[num].to_numpy(float), minlength=Q * K).reshape(Q, K)
    D = np.bincount(key, weights=d[den].to_numpy(float), minlength=Q * K).reshape(Q, K)
    C = np.bincount(key, minlength=Q * K).reshape(Q, K)
    rows = C.sum(1) > 0
    return N, D, C, rows, q0


def _ew(N: np.ndarray, D: np.ndarray) -> np.ndarray:
    """每行：各名字 N/D（D > 0）之等权平均。"""
    with np.errstate(invalid="ignore", divide="ignore"):
        R = np.where(D > 0, N / np.where(D > 0, D, 1.0), np.nan)
    out = np.full(R.shape[0], np.nan)
    ok = np.isfinite(R).any(1)
    out[ok] = np.nanmean(R[ok], axis=1)
    return out


def _summ(est, bt, n_blocks) -> dict:
    o = {"est": float(est) if est is not None else np.nan, "lo": np.nan, "hi": np.nan, "p_le0": np.nan, "p_ge0": np.nan,
         "n_blocks": int(n_blocks)}
    if bt is not None and n_blocks >= MIN_BLOCKS:
        b = bt[np.isfinite(bt)]
        if len(b):
            o["lo"], o["hi"] = (float(x) for x in np.percentile(b, CI_Q))
            o["p_le0"] = float(np.mean(b <= 0))
            o["p_ge0"] = float(np.mean(b >= 0))
    return o


def ratio_stat(d: pd.DataFrame, num: str, den: str, ew: bool = True, B: int = N_BOOT, seed: int = SEED) -> dict:
    """名字等权的 Σnum/Σden 与季度块自助 CI。ew = False：全部行合成一个比值（合约 / 事件加权）。"""
    d = d[np.isfinite(d[num].to_numpy(float)) & np.isfinite(d[den].to_numpy(float))]
    base = {"n_rows": int(len(d)), "n_names": int(d["ticker"].nunique()) if len(d) else 0, "n_ne": n_ne(d)}
    if d.empty:
        return {**base, **_summ(np.nan, None, 0)}
    N, D, C, rows, _ = _mats(d, num, den, ew)
    N, D = N[rows], D[rows]
    est = _ew(N.sum(0, keepdims=True), D.sum(0, keepdims=True))[0]
    nb = int(rows.sum())
    bt = None
    if nb >= MIN_BLOCKS and B > 0:
        W = block_weights(nb, B, seed)
        bt = _ew(W @ N, W @ D)
    return {**base, **_summ(est, bt, nb)}


def diff_stat(dh: pd.DataFrame, dl: pd.DataFrame, num: str, den: str, B: int = N_BOOT, seed: int = SEED) -> dict:
    """Q5 − Q1：同时出现在两组的名字的 (Σnum/Σden)_hi − (Σnum/Σden)_lo 的等权平均；两组共用季度块。"""
    dh = dh[np.isfinite(dh[num].to_numpy(float)) & np.isfinite(dh[den].to_numpy(float))]
    dl = dl[np.isfinite(dl[num].to_numpy(float)) & np.isfinite(dl[den].to_numpy(float))]
    base = {"n_hi": int(len(dh)), "n_lo": int(len(dl)), "ne_hi": n_ne(dh), "ne_lo": n_ne(dl)}
    if dh.empty or dl.empty:
        return {**base, "n_names": 0, **_summ(np.nan, None, 0)}
    both = pd.concat([dh.assign(_g=1), dl.assign(_g=0)], ignore_index=True)
    q0 = both["q"].min()
    Q = int(both["q"].max() - q0) + 1
    K = len(NAME_INDEX)

    def mat(x, col):
        key = (x["q"].to_numpy() - q0) * K + x["ni"].to_numpy()
        return np.bincount(key, weights=x[col].to_numpy(float), minlength=Q * K).reshape(Q, K)

    Nh, Dh, Nl, Dl = mat(dh, num), mat(dh, den), mat(dl, num), mat(dl, den)
    cnt = np.bincount((both["q"].to_numpy() - q0), minlength=Q)
    rows = cnt > 0
    Nh, Dh, Nl, Dl = Nh[rows], Dh[rows], Nl[rows], Dl[rows]

    def f(nh, dh_, nl, dl_):
        with np.errstate(invalid="ignore", divide="ignore"):
            ok = (dh_ > 0) & (dl_ > 0)
            diff = np.where(ok, nh / np.where(dh_ > 0, dh_, 1) - nl / np.where(dl_ > 0, dl_, 1), np.nan)
        out = np.full(diff.shape[0], np.nan)
        g = np.isfinite(diff).any(1)
        out[g] = np.nanmean(diff[g], axis=1)
        return out, ok

    est_arr, ok0 = f(Nh.sum(0, keepdims=True), Dh.sum(0, keepdims=True), Nl.sum(0, keepdims=True), Dl.sum(0, keepdims=True))
    nb = int(rows.sum())
    bt = None
    if nb >= MIN_BLOCKS and B > 0:
        W = block_weights(nb, B, seed)
        bt, _ = f(W @ Nh, W @ Dh, W @ Nl, W @ Dl)
    return {**base, "n_names": int(ok0.sum()), **_summ(est_arr[0], bt, nb)}


def mean_by_quarter_stat(v: pd.Series, B: int = N_BOOT) -> dict:
    """季度值序列（index = 季度码）的均值与季度块自助 CI。"""
    v = v.dropna()
    nb = len(v)
    if nb == 0:
        return _summ(np.nan, None, 0)
    x = v.to_numpy(float)
    bt = block_weights(nb, B) @ x / nb if nb >= MIN_BLOCKS else None
    return _summ(x.mean(), bt, nb)


def subset(d: pd.DataFrame, scope: str | None = None, period: str = "all", monthly=None, otm=None, dte=None) -> pd.DataFrame:
    m = np.ones(len(d), bool)
    if scope is not None:
        m &= d["ticker"].isin(SCOPES[scope]).to_numpy()
    if period != "all":
        m &= (d["period"] == period).to_numpy()
    if monthly is not None:
        m &= (d["monthly"] == monthly).to_numpy()
    if otm is not None:
        m &= (d["otm_bin"] == otm).to_numpy()
    if dte is not None:
        m &= (d["dte_bin"] == dte).to_numpy()
    return d[m]


# ================================================================== 数据
PANEL_COLS = ["ticker", "stamp", "t", "expiry", "strike", "bid", "mid", "S", "dte", "monthly", "otm_bin", "dte_bin", "moneyness",
              "vega_S", "prem_S_mid", "prem_S_bid", "T1_mid", "T1_bid", "T3", "ret_te", "realised", "period",
              "cc_assigned", "lmt_filled", "G7_state", "G7_state_asof", "G7_cross_eff_asof", "G7_evratio",
              "earn_days_to", "earn_days_to_asof", "earn_days_since", "earn_next_d", "earn_prev_d",
              "earn_next_est_asof", "cross_J"] + \
             [h[0] for h in HYPS if h[0] != "G7_evratio"] + [e[0] for e in EXPLORE] + \
             [c[:-4] for c in [h[0] for h in HYPS] + [e[0] for e in EXPLORE] if c.endswith("_pct")]


def load(path: Path) -> pd.DataFrame:
    d = pd.read_parquet(path, columns=list(dict.fromkeys(PANEL_COLS)))
    d = d[d["realised"] & d["ticker"].isin(POOLED) & d["T1_mid"].notna() & d["T1_bid"].notna() & (d["vega_S"] > 0)]
    return prep(d.reset_index(drop=True))


# ================================================================== A1
def a1_row(d: pd.DataFrame) -> dict:
    m = ratio_stat(d, "T1m", "vega_S")
    b = ratio_stat(d, "T1b", "vega_S")
    rm = ratio_stat(d, "T1m", "prem_S_mid", B=0)
    rb = ratio_stat(d, "T1b", "prem_S_bid", B=0)
    pb = ratio_stat(d, "prem_S_bid", "x1", B=0)
    t1s = ratio_stat(d, "T1b", "x1", B=0)
    t3 = ratio_stat(d, "T3", "x1")          # 每张 T3 的名字等权均值（PR1：权利金数字旁必须有 T3）
    t3a = ratio_stat(d, "T3", "yrs")        # 年化 T3 = ΣT3/Σ(DTE/365)，名字等权
    cw_m = d["T1m"].sum() / d["vega_S"].sum() if len(d) else np.nan
    cw_b = d["T1b"].sum() / d["vega_S"].sum() if len(d) else np.nan
    return {"n_rows": m["n_rows"], "n_names": m["n_names"], "n_ne": m["n_ne"], "n_blocks": m["n_blocks"],
            "mid": m["est"], "mid_lo": m["lo"], "mid_hi": m["hi"], "mid_p": m["p_le0"],
            "bid": b["est"], "bid_lo": b["lo"], "bid_hi": b["hi"], "bid_p": b["p_le0"],
            "mid_cw": cw_m, "bid_cw": cw_b, "retain_mid": rm["est"], "retain_bid": rb["est"],
            "prem_bid_mean": pb["est"], "T1_bid_S_mean": t1s["est"],
            "T3_mean": t3["est"], "T3_lo": t3["lo"], "T3_hi": t3["hi"],
            "T3_ann": t3a["est"], "T3_ann_lo": t3a["lo"], "T3_ann_hi": t3a["hi"]}


def a1_cells(p: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for sc in SCOPES:
        for per in PERIODS:
            for mk, mv in MONTHLY.items():
                base = subset(p, sc, per, mv)
                for o, dt in CELLS + [(o, "全部") for o in OTM] + [("全部", dt) for dt in DTE] + [("全部", "全部")]:
                    d = subset(base, otm=None if o == "全部" else o, dte=None if dt == "全部" else dt)
                    rows.append({"scope": sc, "period": per, "monthly": mk, "otm_bin": o, "dte_bin": dt, **a1_row(d)})
    return pd.DataFrame(rows)


def a1_verdict(p_holm: float, n_pos_periods: int, p_status: str | None = None) -> bool:
    """§6：Holm 后单侧 p < ALPHA 且三段中至少两段 T1_vol > 0。p_status 给出时（resolve_near 的结果），
    p 条件以它为准（“满足”才算）。"""
    p_ok = (p_status == "满足") if p_status is not None else bool(np.isfinite(p_holm) and p_holm < ALPHA)
    return bool(p_ok and n_pos_periods >= 2)


def a1_uncertain(n_pos_periods: int, p_status: str | None) -> bool:
    """段条件满足、但 p 条件随自助抽样变化（resolve_near 记“不确定”）。"""
    return bool(p_status == "不确定" and n_pos_periods >= 2)


def name_counts(d: pd.DataFrame) -> pd.DataFrame:
    """格内逐名：张数与不同（名字, 到期）数，按张数从多到少。"""
    if d.empty:
        return pd.DataFrame(columns=["n_c", "n_e"])
    g = d.groupby("ticker").agg(n_c=("ne", "size"), n_e=("ne", "nunique"))
    return g.sort_values(["n_c", "n_e"], ascending=False)


def _fam_block(stats: list[dict], periods: list[dict], floor: float, pfun_hi=None) -> dict:
    """一族（15 格）的一个版本：Holm（带分辨率下限）与段条件；Holm p 接近阈值时按 resolve_near 以 B_HIGH 重算。
    返回按列的数组。"""
    p = np.array([x["p_le0"] for x in stats])
    adj, bound = holm_floor(p, floor)
    npos = np.array([sum(1 for v in pv_.values() if np.isfinite(v) and v > 0) for pv_ in periods])
    rs = resolve_near(p, floor, pfun_hi)
    return {"est": np.array([x["est"] for x in stats]), "lo": np.array([x["lo"] for x in stats]),
            "hi": np.array([x["hi"] for x in stats]), "p": p, "p_holm": adj, "bound": bound, "npos": npos,
            "p_status": rs["status"], "why": rs["why"], **{c: rs[c] for c in HB_COLS},
            "pass": np.array([a1_verdict(a, n, st_) for a, n, st_ in zip(adj, npos, rs["status"])]),
            "uncertain": np.array([a1_uncertain(n, st_) for n, st_ in zip(npos, rs["status"])])}


SENS = [("cw_", "合约加权"), ("rn_", None), ("v2_", "v0.2 公式 ΣT1/Σ(vega_S·S_t)")]


def trig_idx(blk: dict) -> list[int]:
    return [i for i, w in enumerate(blk["why"]) if w]


def name_contrib(d: pd.DataFrame, num: str, den: str = "vega_S") -> pd.DataFrame:
    """格内逐名：T1_vol_n = Σnum/Σden、对名字等权估计的贡献 T1_vol_n / 名字数、张数、不同到期数；按贡献从大到小。
    贡献之和 = 名字等权估计。"""
    x = d[np.isfinite(d[num].to_numpy(float)) & np.isfinite(d[den].to_numpy(float))]
    if x.empty:
        return pd.DataFrame(columns=["ticker", "t1v", "contrib", "n_c", "n_e"])
    g = x.groupby("ticker").agg(sn=(num, "sum"), sd=(den, "sum"), n_c=("ne", "size"), n_e=("ne", "nunique"))
    g = g[g.sd > 0]
    g["t1v"] = g.sn / g.sd
    g["contrib"] = g.t1v / len(g)
    return g.sort_values("contrib", ascending=False).reset_index()[["ticker", "t1v", "contrib", "n_c", "n_e"]]


def contrib_str(g: pd.DataFrame) -> str:
    """CSV 存法：ticker:T1_vol_n:贡献:张数:不同到期数，以“|”分隔。"""
    return "|".join(f"{r.ticker}:{r.t1v:.6g}:{r.contrib:.6g}:{int(r.n_c)}:{int(r.n_e)}" for r in g.itertuples())


def parse_contrib(sv) -> pd.DataFrame:
    if not isinstance(sv, str) or not sv:
        return pd.DataFrame(columns=["ticker", "t1v", "contrib", "n_c", "n_e"])
    rows = [x.split(":") for x in sv.split("|")]
    return pd.DataFrame({"ticker": [r[0] for r in rows], "t1v": [float(r[1]) for r in rows],
                         "contrib": [float(r[2]) for r in rows], "n_c": [int(r[3]) for r in rows],
                         "n_e": [int(r[4]) for r in rows]})


def drivers(g: pd.DataFrame) -> dict:
    """由数据判定驱动格内名字等权估计的名字：按贡献从大到小累加，最少几只名字的贡献之和 ≥ 全格估计
    （其余名字合计贡献 ≤ 0）。估计 ≤ 0 时不定义驱动名字。另给：去掉贡献最大的一只后的名字等权估计、
    驱动名字的不同到期数合计与占全格的比例、正贡献之和中驱动名字所占比例。"""
    est = float(g.contrib.sum()) if len(g) else np.nan
    out = {"est": est, "n_names": int(len(g)), "drivers": [], "loo_top": np.nan, "top": None,
           "drv_ne": 0, "all_ne": int(g.n_e.sum()) if len(g) else 0, "drv_pos_share": np.nan, "drv_thin": {}}
    if not len(g) or not np.isfinite(est):
        return out
    out["top"] = g.iloc[0].ticker
    if len(g) > 1:
        out["loo_top"] = float(g.t1v.iloc[1:].mean())
    if est <= 0:
        return out
    cs = g.contrib.cumsum().to_numpy()
    k = int(np.argmax(cs >= est - 1e-12)) + 1
    dr = g.iloc[:k]
    pos = g.contrib[g.contrib > 0].sum()
    out.update(drivers=dr.ticker.tolist(), drv_ne=int(dr.n_e.sum()),
               drv_thin={r.ticker: int(r.n_e) for r in dr.itertuples() if r.n_e < MIN_NE_CELL},
               drv_pos_share=float(dr.contrib.clip(lower=0).sum() / pos) if pos > 0 else np.nan)
    return out


def driver_sentence(sv, label: str = "") -> str:
    """驱动名字的说明句（由 name_contrib 数据生成）。"""
    g = parse_contrib(sv)
    if g.empty:
        return ""
    dv = drivers(g)
    lst = "、".join(f"{r.ticker} {f(r.t1v)}（贡献 {f(r.contrib)}，{int(r.n_e)} 个不同到期）" for r in g.itertuples())
    head = (f"{label}逐名 T1_vol（贡献 = 该名 T1_vol ÷ {dv['n_names']} 只，贡献之和 = 格内估计 {f(dv['est'])}；按贡献排序）：{lst}。")
    if not dv["drivers"]:
        return head + "格内估计不为正，不定义驱动名字。"
    k = len(dv["drivers"])
    who = "、".join(dv["drivers"])
    rest = dv["n_names"] - k
    body = (f"驱动该格的名字：{who}（贡献最大的 {k} 只合计已不小于全格估计，其余 {rest} 只合计贡献不为正）"
            if rest > 0 else f"驱动该格的名字：{who}（全部 {k} 只）")
    body += (f"；它们共 {dv['drv_ne']} 个不同（名字, 到期），占全格 {dv['all_ne']} 个的 {share(dv['drv_ne'] / dv['all_ne'])}")
    if k == 1:
        body += "，由一只名字驱动"
    thin = dv["drv_thin"]
    if thin:
        body += (f"；驱动名字中格内不同到期 < {MIN_NE_CELL} 的：" + "、".join(f"{t}（{n}）" for t, n in thin.items())
                 + ("（全部驱动名字都是）" if len(thin) == k else f"（{k} 只中 {len(thin)} 只）"))
    else:
        body += f"；驱动名字格内不同到期都 ≥ {MIN_NE_CELL}"
    if np.isfinite(dv["loo_top"]):
        body += (f"；去掉贡献最大的 {dv['top']} 后，其余 {dv['n_names'] - 1} 只名字等权 {f(dv['loo_top'])}"
                 f"（{sign_word(dv['loo_top'])}）")
    return head + body + "。"


def a1_family(cells: pd.DataFrame, p: pd.DataFrame) -> pd.DataFrame:
    """A1“贵”的一族（合并组、持仓组各 15 格）。主口径 = 名字等权 Σ(T1/S_t)/Σvega_S（v0.3）；敏感性（§1）：
    cw = 合约加权 Σ(T1/S_t)/Σvega_S；rn = 只保留格内不同（名字, 到期）≥ MIN_NE_CELL 的名字，名字等权；
    v2 = v0.2 公式 ΣT1/Σ(vega_S·S_t)，名字等权。三个敏感性各自按同一规则（15 格 Holm、三段中至少两段 > 0）判定。
    check_trigger 触发的检验另做种子敏感性与 B_HIGH 次重算。每格另存逐名贡献（name_contrib）。"""
    rows = []
    floor = 1.0 / N_BOOT
    for sc in A1_FAMILY_SCOPES:
        ds = subset(p, sc)
        cd = {k: subset(ds, otm=k[0], dte=k[1]) for k in CELLS}
        cnt = {k: name_counts(cd[k]) for k in CELLS}
        keep = {k: cnt[k].index[cnt[k]["n_e"] >= MIN_NE_CELL].tolist() for k in CELLS}
        rd = {k: cd[k][cd[k].ticker.isin(keep[k])] for k in CELLS}
        for meas in ("mid", "bid"):
            num = "T1m" if meas == "mid" else "T1b"
            raw = "T1_mid" if meas == "mid" else "T1_bid"
            fam = cells[(cells.scope == sc) & (cells.period == "all") & (cells.monthly == "all")]
            fam = fam.set_index(["otm_bin", "dte_bin"]).loc[CELLS].reset_index()
            per = {k: {pp: cells[(cells.scope == sc) & (cells.monthly == "all") & (cells.otm_bin == k[0]) &
                                 (cells.dte_bin == k[1]) & (cells.period == pp)].iloc[0] for pp in ("P1", "P2", "P3")}
                   for k in CELLS}
            main = _fam_block([{"est": r[meas], "lo": r[f"{meas}_lo"], "hi": r[f"{meas}_hi"], "p_le0": r[f"{meas}_p"]}
                               for _, r in fam.iterrows()],
                              [{pp: per[k][pp][meas] for pp in per[k]} for k in CELLS], floor,
                              lambda: [ratio_stat(cd[k], num, "vega_S", B=B_HIGH, seed=SEED_HIGH)["p_le0"] for k in CELLS])
            cw = _fam_block([ratio_stat(cd[k], num, "vega_S", ew=False) for k in CELLS],
                            [{pp: per[k][pp][f"{meas}_cw"] for pp in per[k]} for k in CELLS], floor,
                            lambda: [ratio_stat(cd[k], num, "vega_S", ew=False, B=B_HIGH, seed=SEED_HIGH)["p_le0"]
                                     for k in CELLS])
            rn = _fam_block([ratio_stat(rd[k], num, "vega_S") for k in CELLS],
                            [{pp: ratio_stat(rd[k][rd[k].period == pp], num, "vega_S", B=0)["est"]
                              for pp in ("P1", "P2", "P3")} for k in CELLS], floor,
                            lambda: [ratio_stat(rd[k], num, "vega_S", B=B_HIGH, seed=SEED_HIGH)["p_le0"] for k in CELLS])
            v2 = _fam_block([ratio_stat(cd[k], raw, "vD") for k in CELLS],
                            [{pp: ratio_stat(cd[k][cd[k].period == pp], raw, "vD", B=0)["est"]
                              for pp in ("P1", "P2", "P3")} for k in CELLS], floor,
                            lambda: [ratio_stat(cd[k], raw, "vD", B=B_HIGH, seed=SEED_HIGH)["p_le0"] for k in CELLS])
            seeds = {
                "": seed_check(lambda s_: [ratio_stat(cd[k], num, "vega_S", seed=s_)["p_le0"] for k in CELLS], floor,
                               trig_idx(main)),
                "cw_": seed_check(lambda s_: [ratio_stat(cd[k], num, "vega_S", ew=False, seed=s_)["p_le0"] for k in CELLS],
                                  floor, trig_idx(cw)),
                "rn_": seed_check(lambda s_: [ratio_stat(rd[k], num, "vega_S", seed=s_)["p_le0"] for k in CELLS], floor,
                                  trig_idx(rn)),
                "v2_": seed_check(lambda s_: [ratio_stat(cd[k], raw, "vD", seed=s_)["p_le0"] for k in CELLS], floor,
                                  trig_idx(v2))}
            for i, (k, r) in enumerate(zip(CELLS, fam.itertuples())):
                g = cnt[k]
                row = {"scope": sc, "measure": meas, "otm_bin": k[0], "dte_bin": k[1],
                       "est": main["est"][i], "lo": main["lo"][i], "hi": main["hi"][i], "p_one_sided": main["p"][i],
                       "p_holm": main["p_holm"][i], "p_holm_bound": bool(main["bound"][i]), "m_family": len(CELLS),
                       "P1": per[k]["P1"][meas], "P2": per[k]["P2"][meas], "P3": per[k]["P3"][meas],
                       "n_pos_periods": int(main["npos"][i]), "n_ne": r.n_ne, "n_names": r.n_names,
                       "prem_bid_mean": r.prem_bid_mean, "T1_bid_S_mean": r.T1_bid_S_mean,
                       **{c: getattr(r, c) for c in ("T3_mean", "T3_lo", "T3_hi", "T3_ann", "T3_ann_lo", "T3_ann_hi")},
                       "is_pass": bool(main["pass"][i]), "is_uncertain": bool(main["uncertain"][i]),
                       "p_status": main["p_status"][i], "check_why": main["why"][i], **{c: main[c][i] for c in HB_COLS},
                       "mc_se_p": mc_se(main["p"][i])}
                for pre, blk in (("cw_", cw), ("rn_", rn), ("v2_", v2)):
                    row.update({f"{pre}est": blk["est"][i], f"{pre}lo": blk["lo"][i], f"{pre}hi": blk["hi"][i],
                                f"{pre}p": blk["p"][i], f"{pre}p_holm": blk["p_holm"][i],
                                f"{pre}p_holm_bound": bool(blk["bound"][i]), f"{pre}n_pos_periods": int(blk["npos"][i]),
                                f"{pre}pass": bool(blk["pass"][i]), f"{pre}uncertain": bool(blk["uncertain"][i]),
                                f"{pre}p_status": blk["p_status"][i], f"{pre}check_why": blk["why"][i],
                                **{f"{pre}{c}": blk[c][i] for c in HB_COLS}})
                row.update({"cw_P1": per[k]["P1"][f"{meas}_cw"], "cw_P2": per[k]["P2"][f"{meas}_cw"],
                            "cw_P3": per[k]["P3"][f"{meas}_cw"], "rn_n_names": len(keep[k]),
                            "rn_names": " ".join(keep[k]), "n_names_below": int((g["n_e"] < MIN_NE_CELL).sum()),
                            "name_counts": "；".join(f"{t} {int(x.n_c)}/{int(x.n_e)}" for t, x in g.iterrows()),
                            "name_contrib": contrib_str(name_contrib(cd[k], num))})
                for pre, sd in seeds.items():
                    for c in SEED_COLS:
                        row[f"{pre}{c}"] = sd.get(i, {}).get(c, np.nan)
                rows.append(row)
    return pd.DataFrame(rows)


def a1_names(p: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for tk in POOLED:
        dn = p[p.ticker == tk]
        for per in PERIODS:
            dp = dn if per == "all" else dn[dn.period == per]
            for o, dt in CELLS + [("全部", "全部")]:
                d = subset(dp, otm=None if o == "全部" else o, dte=None if dt == "全部" else dt)
                if d.empty:
                    continue
                rows.append({"ticker": tk, "group": rp.GROUP[tk], "period": per, "otm_bin": o, "dte_bin": dt,
                             **a1_row(d)})
    out = pd.DataFrame(rows)
    tot = out[(out.period == "all") & (out.otm_bin == "全部")].set_index("ticker")["n_ne"]
    out["name_ne_total"] = out.ticker.map(tot)
    out["only_numbers"] = out.name_ne_total < MIN_NE_NAME
    return out


def ret_tercile(p: pd.DataFrame) -> pd.Series:
    """(t, e] 收益三分位：每名 × 期限档内按 ret_te 平均秩分三组（1 = 最低）。"""
    r = p.groupby(["ticker", "dte_bin"])["ret_te"].rank(method="average", pct=True)
    return np.clip(np.ceil(r * 3), 1, 3).astype(int)


def a1_tercile(p: pd.DataFrame) -> pd.DataFrame:
    p = p.assign(ret_t=ret_tercile(p))
    rows = []
    for sc in MAIN_SCOPES:
        for k in (1, 2, 3):
            for o in OTM + ["全部"]:
                d = subset(p[p.ret_t == k], sc, otm=None if o == "全部" else o)
                rr = ratio_stat(d, "ret_te", "x1", B=0)
                rows.append({"scope": sc, "ret_tercile": k, "otm_bin": o, "ret_mean": rr["est"], **a1_row(d)})
    return pd.DataFrame(rows)


# ================================================================== A2
def quintile_in_cell(d: pd.DataFrame, col: str) -> pd.Series:
    """（虚值档 × 期限档）格内按 col 的平均秩分五组；并列同组；组号 = ⌈5·平均秩/n⌉。"""
    x = d[d[col].notna()]
    r = x.groupby(["otm_bin", "dte_bin"])[col].rank(method="average", pct=True)
    q = np.clip(np.ceil(r * N_QUINT - 1e-12), 1, N_QUINT).astype(int)
    return q.reindex(d.index)


def signal_rows(p: pd.DataFrame, col: str, restrict: str | None) -> pd.DataFrame:
    d = restricted(p, restrict)
    d = d[d[col].notna()].copy()
    d["quint"] = quintile_in_cell(d, col)
    return d


def a2_signal(p: pd.DataFrame, col: str, restrict: str | None, label: str, hid: str) -> tuple[list, list]:
    d = signal_rows(p, col, restrict)
    qrows, drows = [], []
    for sc in SCOPES:
        for per in PERIODS:
            ds = subset(d, sc, per)
            for k in range(1, N_QUINT + 1):
                dk = ds[ds.quint == k]
                m = ratio_stat(dk, "T1m", "vega_S", B=0)
                b = ratio_stat(dk, "T1b", "vega_S", B=0)
                t3 = ratio_stat(dk, "T3", "x1", B=0)
                qrows.append({"signal": col, "id": hid, "label": label, "scope": sc, "period": per, "quint": k,
                              "mid": m["est"], "bid": b["est"], "T3_mean": t3["est"], "n_rows": m["n_rows"],
                              "n_ne": m["n_ne"], "n_names": m["n_names"]})
            hi, lo = ds[ds.quint == N_QUINT], ds[ds.quint == 1]
            m = diff_stat(hi, lo, "T1m", "vega_S")
            b = diff_stat(hi, lo, "T1b", "vega_S")
            t3 = diff_stat(hi, lo, "T3", "x1")
            vm = diff_stat(hi, lo, "T1_mid", "vD")          # v0.2 公式敏感性
            vb = diff_stat(hi, lo, "T1_bid", "vD")
            drows.append({"signal": col, "id": hid, "label": label, "scope": sc, "period": per,
                          "mid": m["est"], "mid_lo": m["lo"], "mid_hi": m["hi"], "mid_p": m["p_le0"],
                          "bid": b["est"], "bid_lo": b["lo"], "bid_hi": b["hi"], "bid_p": b["p_le0"],
                          "T3_diff": t3["est"], "T3_lo": t3["lo"], "T3_hi": t3["hi"],
                          "ne_q1": m["ne_lo"], "ne_q5": m["ne_hi"], "n_q1": m["n_lo"], "n_q5": m["n_hi"],
                          "n_names_both": m["n_names"], "n_blocks": m["n_blocks"],
                          "sufficient": bool(m["ne_lo"] >= MIN_NE and m["ne_hi"] >= MIN_NE),
                          "v2_mid": vm["est"], "v2_mid_lo": vm["lo"], "v2_mid_hi": vm["hi"], "v2_mid_p": vm["p_le0"],
                          "v2_bid": vb["est"], "v2_bid_lo": vb["lo"], "v2_bid_hi": vb["hi"], "v2_bid_p": vb["p_le0"]})
    return qrows, drows


def period_condition(seg: dict[str, tuple[float, bool]]) -> tuple[bool, int, str]:
    """段条件（R4(3)）：seg = {段: (估计, 是否足够)}。足够段 ≥ 2 且全部 > 0。返回 (满足, 足够段数, 说明)。"""
    suff = {k: v for k, (v, ok) in seg.items() if ok}
    n = len(suff)
    pos = all(np.isfinite(v) and v > 0 for v in suff.values())
    ok = n >= 2 and pos
    return ok, n, ("" if ok else ("足够的段少于 2 个" if n < 2 else "足够的段不全为正"))


P_WHY_FAIL = "Holm 校正后 p 不小于阈值"
P_WHY_UNC = f"Holm 校正后 p 接近阈值，以 {B_HIGH} 次自助重算后仍随自助抽样变化（不确定）"


def _p_cond(p_holm: float, p_status: str | None) -> str | None:
    """p 条件未满足的原因；满足时 None。p_status 给出时以它为准。"""
    if p_status is None:
        return None if (np.isfinite(p_holm) and p_holm < ALPHA) else P_WHY_FAIL
    return {"满足": None, "不确定": P_WHY_UNC}.get(p_status, P_WHY_FAIL)


def verdict_of(ok: bool, why: list[str]) -> str:
    """三态：成立 / 不确定（唯一未满足的是 p 条件且为“不确定”）/ 不成立。"""
    if ok:
        return "成立"
    return "不确定" if (len(why) == 1 and why[0] == P_WHY_UNC) else "不成立"


def h_verdict(p_holm: float, period_ok: bool, ctrl_est: float, period_note: str = "",
              p_status: str | None = None) -> tuple[bool, list[str]]:
    """H 判定（R5）：Holm 后单侧 p < ALPHA（接近阈值时以 resolve_near 的 p_status 为准）；段条件；
    对照组 Q5 − Q1 > 0。返回 (成立, 未满足的条件)。"""
    why = []
    pw = _p_cond(p_holm, p_status)
    if pw:
        why.append(pw)
    if not period_ok:
        why.append("段条件未满足" + (f"（{period_note}）" if period_note else ""))
    if not (np.isfinite(ctrl_est) and ctrl_est > 0):
        why.append("对照组 Q5 − Q1 不为正")
    return len(why) == 0, why


def a2_hypotheses(diffs: pd.DataFrame, p: pd.DataFrame | None = None) -> pd.DataFrame:
    """H1–H5 判定。p 给出时，对 check_trigger 触发的假设用 N_SEEDS 个种子重算整族、以 B_HIGH 次自助重算。
    另按 v0.2 公式 ΣT1/Σ(vega_S·S_t) 用同一规则判定（敏感性，列前缀 v2_，单独一族 Holm）。"""
    rows = []
    floor = 1.0 / N_BOOT
    hl = None
    if p is not None:
        hl = []
        for col, hid, label, restrict in HYPS:
            d = subset(signal_rows(p, col, restrict), "合并")
            hl.append((d[d.quint == N_QUINT], d[d.quint == 1]))
    for meas in ("mid", "bid"):
        num = "T1m" if meas == "mid" else "T1b"
        raw = "T1_mid" if meas == "mid" else "T1_bid"
        pooled = diffs[(diffs.scope == "合并") & (diffs.period == "all") & diffs.id.str.startswith("H")].set_index("id")
        pooled = pooled.loc[[h[1] for h in HYPS]]
        ph, pb = holm_floor(pooled[f"{meas}_p"].to_numpy(), floor)
        ph2, pb2 = holm_floor(pooled[f"v2_{meas}_p"].to_numpy(), floor)
        sd = {}
        rs = resolve_near(pooled[f"{meas}_p"].to_numpy(), floor, None)
        rs2 = resolve_near(pooled[f"v2_{meas}_p"].to_numpy(), floor, None)
        if hl is not None:
            sd = seed_check(lambda s_: [diff_stat(h_, l_, num, "vega_S", seed=s_)["p_le0"] for h_, l_ in hl], floor,
                            [i for i, w in enumerate(rs["why"]) if w])
            rs = resolve_near(pooled[f"{meas}_p"].to_numpy(), floor,
                              lambda: [diff_stat(h_, l_, num, "vega_S", B=B_HIGH, seed=SEED_HIGH)["p_le0"] for h_, l_ in hl])
            rs2 = resolve_near(pooled[f"v2_{meas}_p"].to_numpy(), floor,
                               lambda: [diff_stat(h_, l_, raw, "vD", B=B_HIGH, seed=SEED_HIGH)["p_le0"] for h_, l_ in hl])
        for j, ((hid, r), phk) in enumerate(zip(pooled.iterrows(), ph)):
            row = {"id": hid, "measure": meas, "label": r.label, "signal": r.signal}
            for pre, pcol, padj, pbd, rss in (("", meas, ph, pb, rs), ("v2_", f"v2_{meas}", ph2, pb2, rs2)):
                seg = {}
                for per in ("P1", "P2", "P3"):
                    x = diffs[(diffs.id == hid) & (diffs.scope == "合并") & (diffs.period == per)].iloc[0]
                    seg[per] = (x[pcol], bool(x.sufficient))
                pok, nsuf, pwhy = period_condition(seg)
                ctrl = diffs[(diffs.id == hid) & (diffs.scope == "对照组") & (diffs.period == "all")].iloc[0][pcol]
                hold = diffs[(diffs.id == hid) & (diffs.scope == "持仓组") & (diffs.period == "all")].iloc[0][pcol]
                ok, why = h_verdict(padj[j], pok, ctrl, pwhy, rss["status"][j])
                row.update({f"{pre}est": r[pcol], f"{pre}lo": r[f"{pcol}_lo"], f"{pre}hi": r[f"{pcol}_hi"],
                            f"{pre}p_one_sided": r[f"{pcol}_p"], f"{pre}p_holm": padj[j],
                            **{f"{pre}{k}_est": v[0] for k, v in seg.items()},
                            f"{pre}period_ok": pok, f"{pre}ctrl_est": ctrl, f"{pre}hold_est": hold,
                            f"{pre}holds": ok, f"{pre}verdict": verdict_of(ok, why), f"{pre}p_status": rss["status"][j],
                            f"{pre}check_why": rss["why"][j], **{f"{pre}{c}": rss[c][j] for c in HB_COLS},
                            f"{pre}why_not": "；".join(why), f"{pre}p_holm_bound": bool(pbd[j])})
                if not pre:
                    row.update({"m_family": len(pooled), **{f"{k}_sufficient": v[1] for k, v in seg.items()},
                                "n_sufficient": nsuf, "period_note": pwhy})
            row.update({"mc_se_p": mc_se(r[f"{meas}_p"]), **{c: sd.get(j, {}).get(c, np.nan) for c in SEED_COLS}})
            rows.append(row)
    return pd.DataFrame(rows)


def unit_table(d: pd.DataFrame, col: str) -> pd.DataFrame:
    g = d.groupby(["ticker", "stamp", "otm_bin", "dte_bin"], sort=False).agg(
        q=("q", "first"), x=(col, "mean"), nm=("T1m", "sum"), nb=("T1b", "sum"), v=("vega_S", "sum")).reset_index()
    g["y_mid"] = g.nm / g.v
    g["y_bid"] = g.nb / g.v
    return g


def quarterly_spearman(u: pd.DataFrame, y: str) -> pd.Series:
    """每季度：各格内（单元 ≥ MIN_UNITS）截面 Spearman，按单元数加权平均。"""
    out = {}
    for q, gq in u.groupby("q"):
        num = den = 0.0
        for _, gc in gq.groupby(["otm_bin", "dte_bin"]):
            if len(gc) < MIN_UNITS or gc.x.nunique() < 2 or gc[y].nunique() < 2:
                continue
            rho = spearmanr(gc.x, gc[y]).statistic
            if np.isfinite(rho):
                num += rho * len(gc)
                den += len(gc)
        if den > 0:
            out[q] = num / den
    return pd.Series(out, dtype=float)


def a2_spearman(p: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for col, hid, label, restrict in [(h[0], h[1], h[2], h[3]) for h in HYPS] + [(e[0], "探索", e[1], None) for e in EXPLORE]:
        d = signal_rows(p, col, restrict)
        for sc in MAIN_SCOPES:
            u = unit_table(subset(d, sc), col)
            for y in ("y_mid", "y_bid"):
                s = quarterly_spearman(u, y)
                st = mean_by_quarter_stat(s)
                rows.append({"signal": col, "id": hid, "label": label, "scope": sc, "measure": y[2:],
                             "rho_mean": st["est"], "lo": st["lo"], "hi": st["hi"], "n_quarters": st["n_blocks"],
                             "share_pos": float((s > 0).mean()) if len(s) else np.nan, "n_units": int(len(u))})
    return pd.DataFrame(rows)


LOOKAHEAD_SRC = {"G3_pct": "G3（由 G1_ex 算出）", "G4_pct": "G4（cross_J、n_ex）", "G7_evratio": "G7_evratio"}


def lookahead(p: pd.DataFrame) -> pd.DataFrame:
    """H 信号的时点一致性（PANEL.md §9）。G1_ex、G7_evratio 用实际公布日判断哪些到期含下一次财报：受影响的行 =
    下一次财报在 t 时仍属估计日（earn_next_est_asof）。G4 的 cross_J、n_ex 用实际公布日判断 (t, e] 是否含财报：
    受影响的行 = 时点一致三态为“不确定”，或确定但与实际日版相反。"""
    unc = (p["G7_state_asof"] == sg.EARN_UNCERTAIN).to_numpy()
    opp = (~unc) & (p["G7_state"] != p["G7_state_asof"]).to_numpy()
    est = p["earn_next_est_asof"].astype(bool).to_numpy()
    pos = pd.Series(np.arange(len(p)), index=p.index)
    rows = []
    for col, hid, label, restrict in HYPS:
        ix = pos.loc[signal_rows(p, col, restrict).index].to_numpy()
        r = {"id": hid, "signal": col, "label": label, "n_rows": int(len(ix)), "uses_actual": col in LOOKAHEAD_SRC,
             "source": LOOKAHEAD_SRC.get(col, col), "n_affected": 0, "n_uncertain": 0, "n_opposite": 0, "affected_def": ""}
        if col == "G4_pct":
            r.update(n_uncertain=int(unc[ix].sum()), n_opposite=int(opp[ix].sum()),
                     n_affected=int((unc[ix] | opp[ix]).sum()), affected_def="时点一致三态为“不确定”或与实际日版相反")
        elif col in LOOKAHEAD_SRC:
            r.update(n_affected=int(est[ix].sum()), affected_def="下一次财报在 t 时仍属估计日")
        r["share_affected"] = r["n_affected"] / r["n_rows"] if r["n_rows"] else np.nan
        rows.append(r)
    return pd.DataFrame(rows)


def raw_col(col: str) -> str:
    """分位列对应的原始值列（G3_pct → G3）；G7_evratio 本身就是原始值。"""
    return col[:-4] if col.endswith("_pct") else col


def restricted(p: pd.DataFrame, restrict: str | None) -> pd.DataFrame:
    if restrict == "cross":
        return p[p["G7_cross_eff_asof"]]
    if restrict == "otm5":
        return p[p["moneyness"] >= sg.OTM_BINS[1][0]]
    return p


def coverage(p: pd.DataFrame) -> pd.DataFrame:
    """A2 信号覆盖：每个信号在其候选集（H4 只取按跨处理的、H5 只取虚值 ≥ 5%）内，因信号为 NaN 而不进五分组的比例。
    NaN 分两类：原始值缺失；原始值有、名字内分位为 NaN（§3 参照集 < 120 个观测或跨度 < 365 天）。按组别 × 时期。"""
    rows = []
    for col, hid, label, restrict in [(h[0], h[1], h[2], h[3]) for h in HYPS] + [(e[0], "探索", e[1], None) for e in EXPLORE]:
        d = restricted(p, restrict)
        rc = raw_col(col)
        for sc in MAIN_SCOPES:
            for per in PERIODS:
                x = subset(d, sc, per)
                n = len(x)
                nan = x[col].isna().to_numpy()
                rnan = x[rc].isna().to_numpy() if rc in x else nan
                rows.append({"signal": col, "id": hid, "label": label, "scope": sc, "period": per, "n_cand": n,
                             "n_drop": int(nan.sum()), "share_drop": nan.mean() if n else np.nan,
                             "n_drop_raw": int((nan & rnan).sum()), "n_drop_pct": int((nan & ~rnan).sum()),
                             "share_drop_pct": (nan & ~rnan).mean() if n else np.nan,
                             "n_names_cand": int(x.ticker.nunique()), "n_names_kept": int(x.loc[~nan, "ticker"].nunique()),
                             "names_all_dropped": " ".join(sorted(set(x.ticker) - set(x.loc[~nan, "ticker"])))})
    return pd.DataFrame(rows)


def coverage_sentence(cov: pd.DataFrame, ids: list[str], sc: str = "合并") -> str:
    """H 信号覆盖的一句话（由 coverage 生成）：全期剔除比例的范围，与剔除比例最高的时期。"""
    c = cov[(cov.scope == sc) & cov.id.isin(ids)]
    a = c[c.period == "all"]
    if a.empty:
        return ""
    lo_, hi_ = a.share_drop.min(), a.share_drop.max()
    seg = c[(c.period != "all") & (c.n_cand > 0)].groupby("period").apply(lambda g: g.n_drop.sum() / max(g.n_cand.sum(), 1),
                                                         include_groups=False)
    worst = seg.idxmax() if len(seg) else None
    return (f"{sc}组全期因信号缺失而不进五分组的候选占 {share(lo_)}–{share(hi_)}（逐个信号）"
            + (f"；各信号按时期合计：" + "、".join(f"{PLABEL[k]} {share(v)}" for k, v in seg.items())
               + f"，{PLABEL[worst]} 最多" if worst is not None else "")
            + "；剔除的候选不进入 Q1–Q5，结论只适用于有信号的候选")


# ================================================================== A4
def a4_bin(d: pd.DataFrame) -> pd.Series:
    since = d["earn_days_since"].to_numpy(float)
    to = d["earn_days_to_asof"].to_numpy(float)
    lab = np.full(len(d), None, object)
    post = (since >= Y_DAYS[0]) & (since <= Y_DAYS[1])
    lab[post] = BINS_A4[3]
    rest = ~post & np.isfinite(to)
    lab[rest & (to <= 5)] = BINS_A4[0]
    lab[rest & (to >= 6) & (to <= 15)] = BINS_A4[1]
    lab[rest & (to >= 16)] = BINS_A4[2]
    return pd.Series(lab, index=d.index)


def event_key(d: pd.DataFrame, which: str) -> pd.Series:
    col = "earn_prev_d" if which == "prev" else "earn_next_d"
    return d["ticker"].astype(str) + "|" + pd.to_datetime(d[col]).dt.strftime("%Y-%m-%d")


def a4_cross(a: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for ver, col in (("时点一致版", "G7_state_asof"), ("实际日版", "G7_state")):
        for st in [sg.EARN_CROSS, sg.EARN_NONE, sg.EARN_UNCERTAIN, "按跨处理（跨 + 不确定）"]:
            if st.startswith("按跨"):
                m = a[col].isin([sg.EARN_CROSS, sg.EARN_UNCERTAIN])
            else:
                m = a[col] == st
            for sc in MAIN_SCOPES:
                for per in PERIODS:
                    d = subset(a[m], sc, per)
                    if d.empty:
                        continue
                    t3 = ratio_stat(d, "T3", "x1")
                    rows.append({"version": ver, "state": st, "scope": sc, "period": per, **a1_row(d),
                                 "T3_mean": t3["est"], "T3_lo": t3["lo"], "T3_hi": t3["hi"]})
    return pd.DataFrame(rows)


def a4_bins(a: pd.DataFrame) -> pd.DataFrame:
    a = a.assign(bin=a4_bin(a))
    a["event"] = np.where(a["bin"] == BINS_A4[3], event_key(a, "prev"), event_key(a, "next"))
    rows = []
    for b in BINS_A4:
        for cs, cm in (("全部", None), ("按跨处理", True), ("不跨", False)):
            db = a[a["bin"] == b]
            if cm is not None:
                db = db[db["G7_cross_eff_asof"] == cm]
            for sc in MAIN_SCOPES:
                d = subset(db, sc)
                nev = int(d["event"].nunique())
                t3 = ratio_stat(d, "T3", "x1")
                rows.append({"bin": b, "cross": cs, "scope": sc, "n_events": nev, "insufficient": nev < MIN_EVENTS,
                             **a1_row(d), "T3_mean": t3["est"], "T3_lo": t3["lo"], "T3_hi": t3["hi"]})
    return pd.DataFrame(rows)


def pair_sets(a: pd.DataFrame, version: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    dte_ok = (a["dte"] >= PAIR_DTE[0]) & (a["dte"] <= PAIR_DTE[1])
    if version == "时点一致版":
        xm = dte_ok & a["earn_days_to_asof"].between(*X_DAYS) & a["G7_cross_eff_asof"]
        ym = dte_ok & a["earn_days_since"].between(*Y_DAYS) & (a["G7_state_asof"] == sg.EARN_NONE)
    else:
        xm = dte_ok & a["earn_days_to"].between(*X_DAYS) & (a["G7_state"] == sg.EARN_CROSS)
        ym = dte_ok & a["earn_days_since"].between(*Y_DAYS) & (a["G7_state"] == sg.EARN_NONE)
    X = a[xm].assign(event=lambda x: event_key(x, "next"), E=lambda x: pd.to_datetime(x["earn_next_d"]))
    Y = a[ym].assign(event=lambda x: event_key(x, "prev"), E=lambda x: pd.to_datetime(x["earn_prev_d"]))
    return X, Y


def pair_events(X: pd.DataFrame, Y: pd.DataFrame) -> pd.DataFrame:
    """每次财报 × 共同虚值档：档内年化（Σ/Σ(DTE/365)）后 X − Y；再对档等权平均。"""
    def agg(z):
        g = z.groupby(["event", "otm_bin"]).agg(ticker=("ticker", "first"), E=("E", "first"), t1b=("T1b", "sum"),
                                                t1m=("T1m", "sum"), t3=("T3", "sum"), yrs=("yrs", "sum"), n=("T3", "size"),
                                                ne=("ne", "nunique"))
        for c in ("t1b", "t1m", "t3"):
            g[c] = g[c] / g["yrs"]
        return g
    gx, gy = agg(X), agg(Y)
    j = gx.join(gy, how="inner", lsuffix="_x", rsuffix="_y").reset_index()
    if j.empty:
        return pd.DataFrame(columns=["event", "ticker", "E", "n_bins", "d_t1b", "d_t1m", "d_t3", "x_t1b", "y_t1b",
                                     "x_t3", "y_t3", "n_x", "n_y"])
    for c in ("t1b", "t1m", "t3"):
        j[f"d_{c}"] = j[f"{c}_x"] - j[f"{c}_y"]
    e = j.groupby("event").agg(ticker=("ticker_x", "first"), E=("E_x", "first"), n_bins=("otm_bin", "size"),
                               d_t1b=("d_t1b", "mean"), d_t1m=("d_t1m", "mean"), d_t3=("d_t3", "mean"),
                               x_t1b=("t1b_x", "mean"), y_t1b=("t1b_y", "mean"), x_t3=("t3_x", "mean"),
                               y_t3=("t3_y", "mean"), n_x=("n_x", "sum"), n_y=("n_y", "sum")).reset_index()
    return e


def period_of_dates(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s).map(rp.period_of)


def paired_verdict(p_holm: float, est: float, seg: dict[str, tuple[float, bool]], ctrl_est: float,
                   p_status: str | None = None) -> tuple[bool, list[str]]:
    """A4 判定（同 H，但方向不预设）：双侧 Holm p < ALPHA（接近阈值时以 p_status 为准）；足够段 ≥ 2 且与合并估计同号；
    对照组同号。"""
    why = []
    s = np.sign(est) if np.isfinite(est) else 0.0
    pw = _p_cond(p_holm, p_status)
    if pw:
        why.append(pw)
    suff = [v for v, ok in seg.values() if ok]
    if len(suff) < 2:
        why.append("足够的段少于 2 个")
    elif not all(np.isfinite(v) and np.sign(v) == s and s != 0 for v in suff):
        why.append("足够的段与合并估计不全同号")
    if not (np.isfinite(ctrl_est) and s != 0 and np.sign(ctrl_est) == s):
        why.append("对照组与合并估计不同号")
    return len(why) == 0, why


def p_two(st: dict) -> float:
    """双侧自助 p = 2·min(P(≤ 0), P(≥ 0))，上限 1。"""
    return min(1.0, 2 * min(st["p_le0"], st["p_ge0"])) if np.isfinite(st["p_le0"]) else np.nan


def a4_paired(a: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    ev_all, rows, ev_pooled = [], [], {}
    for ver in ("时点一致版", "实际日版"):
        X, Y = pair_sets(a, ver)
        ev = pair_events(X, Y)
        ev["version"] = ver
        ev["group"] = ev.ticker.map(rp.GROUP)
        ev["period"] = period_of_dates(ev.E) if len(ev) else []
        ev_all.append(ev)
        per_scope = {}
        for sc in MAIN_SCOPES:
            e = ev[ev.ticker.isin(SCOPES[sc])].copy()
            e["q"] = qindex(e.E) if len(e) else []
            e["ni"] = 0
            e["x1"] = 1.0
            e["ne"] = np.arange(len(e))
            e["win_b"] = (e.d_t1b > 0).astype(float)
            e["win_3"] = (e.d_t3 > 0).astype(float)
            for per in PERIODS:
                ep = e if per == "all" else e[e.period == per]
                for meas, col, win in (("T1_bid 年化", "d_t1b", "win_b"), ("T3 年化", "d_t3", "win_3"),
                                       ("T1_mid 年化", "d_t1m", None)):
                    st = ratio_stat(ep, col, "x1", ew=False) if len(ep) else _summ(np.nan, None, 0)
                    p2 = p_two(st)
                    rows.append({"version": ver, "scope": sc, "period": per, "measure": meas, "est": st["est"],
                                 "lo": st["lo"], "hi": st["hi"], "p_two_sided": p2,
                                 "win_rate": float(ep[win].mean()) if (win and len(ep)) else np.nan,
                                 "n_events": int(len(ep)), "n_names": int(ep.ticker.nunique()) if len(ep) else 0,
                                 "n_blocks": st["n_blocks"], "sufficient": bool(len(ep) >= MIN_EVENTS),
                                 "x_ne": int(X[X.ticker.isin(SCOPES[sc]) & X.event.isin(ep.event)]["ne"].nunique()) if len(ep) else 0,
                                 "y_ne": int(Y[Y.ticker.isin(SCOPES[sc]) & Y.event.isin(ep.event)]["ne"].nunique()) if len(ep) else 0,
                                 "x_mean": float(ep[{"d_t1b": "x_t1b", "d_t3": "x_t3", "d_t1m": "x_t1b"}[col]].mean()) if len(ep) and col != "d_t1m" else np.nan,
                                 "y_mean": float(ep[{"d_t1b": "y_t1b", "d_t3": "y_t3", "d_t1m": "y_t1b"}[col]].mean()) if len(ep) and col != "d_t1m" else np.nan})
            per_scope[sc] = e
        ev_pooled[ver] = per_scope["合并"]
    out = pd.DataFrame(rows)
    # 判定：合并、全期，族 = {T1_bid 年化, T3 年化}，双侧 Holm
    out["p_holm"] = np.nan
    out["p_holm_bound"] = False
    out["mc_se_p"] = np.nan
    for c in SEED_COLS:
        out[c] = np.nan
    out["holds"] = pd.NA
    out["verdict"] = ""
    out["p_status"] = ""
    out["check_why"] = ""
    for c in HB_COLS:
        out[c] = np.nan
    out["why_not"] = ""
    for ver in ("时点一致版", "实际日版"):
        m = (out.version == ver) & (out.scope == "合并") & (out.period == "all") & out.measure.isin(["T1_bid 年化", "T3 年化"])
        idx = out.index[m]
        adj, bnd = holm_floor(out.loc[idx, "p_two_sided"].to_numpy(), 2.0 / N_BOOT)
        out.loc[idx, "p_holm"] = adj
        out.loc[idx, "p_holm_bound"] = bnd
        e = ev_pooled[ver]
        cols = [{"T1_bid 年化": "d_t1b", "T3 年化": "d_t3"}[x] for x in out.loc[idx, "measure"]]
        why = check_trigger(out.loc[idx, "p_two_sided"].to_numpy(), 2.0 / N_BOOT, N_BOOT, two_sided=True)
        sd = seed_check(lambda s_: [p_two(ratio_stat(e, c_, "x1", ew=False, seed=s_)) for c_ in cols], 2.0 / N_BOOT,
                        [j for j, w in enumerate(why) if w])
        rs = resolve_near(out.loc[idx, "p_two_sided"].to_numpy(), 2.0 / N_BOOT,
                          lambda: [p_two(ratio_stat(e, c_, "x1", ew=False, B=B_HIGH, seed=SEED_HIGH)) for c_ in cols],
                          two_sided=True)
        for j, i in enumerate(idx):
            out.loc[i, "p_status"] = rs["status"][j]
            out.loc[i, "check_why"] = rs["why"][j]
            for c in HB_COLS:
                out.loc[i, c] = rs[c][j]
            out.loc[i, "mc_se_p"] = mc_se(out.loc[i, "p_two_sided"], two_sided=True)
            for c in SEED_COLS:
                out.loc[i, c] = sd.get(j, {}).get(c, np.nan)
        for i in idx:
            r = out.loc[i]
            seg = {}
            for per in ("P1", "P2", "P3"):
                x = out[(out.version == ver) & (out.scope == "合并") & (out.period == per) & (out.measure == r.measure)].iloc[0]
                seg[per] = (x.est, bool(x.sufficient))
            ctrl = out[(out.version == ver) & (out.scope == "对照组") & (out.period == "all") & (out.measure == r.measure)].iloc[0].est
            ok, why = paired_verdict(r.p_holm, r.est, seg, ctrl, r.p_status)
            out.loc[i, "holds"] = ok
            out.loc[i, "verdict"] = verdict_of(ok, why)
            out.loc[i, "why_not"] = "；".join(why)
    return pd.concat(ev_all, ignore_index=True), out


# ================================================================== A5
def a5_row(d: pd.DataFrame) -> dict:
    base = a1_row(d)
    am = ratio_stat(d, "T1m", "yrs")
    ab = ratio_stat(d, "T1b", "yrs")
    a4 = ratio_stat(d, "bS", "yrs", B=0)
    pl = ratio_stat(d.assign(f=d.lmt_filled.astype(float)), "f", "x1", B=0)
    pc = ratio_stat(d.assign(f=d.cc_assigned.astype(float)), "f", "x1", B=0)
    return {**base, "ann_mid": am["est"], "ann_mid_lo": am["lo"], "ann_mid_hi": am["hi"],
            "ann_bid": ab["est"], "ann_bid_lo": ab["lo"], "ann_bid_hi": ab["hi"],
            "ann_T3": base["T3_ann"], "ann_T3_lo": base["T3_ann_lo"], "ann_T3_hi": base["T3_ann_hi"],
            "ann_T4_with_T3": a4["est"],
            "p_lmt": pl["est"], "p_cc": pc["est"], "dte_max": int(d.dte.max()) if len(d) else np.nan}


def a5_tenor(p: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for sc in SCOPES:
        for per in PERIODS:
            for mk, mv in MONTHLY.items():
                base = subset(p, sc, per, mv)
                for dt in DTE + ["全部"]:
                    for o in ["全部"] + (OTM if (per == "all" and mk == "all") else []):
                        d = subset(base, dte=None if dt == "全部" else dt, otm=None if o == "全部" else o)
                        rows.append({"scope": sc, "period": per, "monthly": mk, "dte_bin": dt, "otm_bin": o, **a5_row(d)})
    return pd.DataFrame(rows)


def a5_names(p: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for tk in POOLED:
        dn = p[p.ticker == tk]
        for dt in DTE + ["全部"]:
            d = subset(dn, dte=None if dt == "全部" else dt)
            if d.empty:
                continue
            rows.append({"ticker": tk, "group": rp.GROUP[tk], "dte_bin": dt, **a5_row(d)})
    out = pd.DataFrame(rows)
    tot = out[out.dte_bin == "全部"].set_index("ticker")["n_ne"]
    out["only_numbers"] = out.ticker.map(tot) < MIN_NE_NAME
    return out


# ================================================================== 已有证据（从原文现场摘取）
def _items(path: Path, section_pat: str, nums: list[int]) -> dict[int, str]:
    txt = path.read_text(encoding="utf-8").splitlines()
    out, on = {}, False
    for ln in txt:
        if re.match(r"^## ", ln):
            on = bool(re.match(section_pat, ln))
            continue
        m = re.match(r"^(\d+)\. \*\*(.+?)\*\*(.*)$", ln) if on else None
        if m and int(m.group(1)) in nums:
            rest = m.group(3).lstrip("：:").strip()
            first = rest.split("。")[0].strip()
            bold = m.group(2).strip()
            sep = "" if (bold.endswith("。") or first.startswith("（")) else "："
            out[int(m.group(1))] = bold + (sep + first + "。" if first else "")
    missing = [n for n in nums if n not in out]
    if missing:
        raise RuntimeError(f"{rel(path)} 中找不到条目 {missing}")
    return out


def prior_quotes() -> dict:
    return {"RF": _items(RF, r"^## 2\. ", [8, 10]), "T": _items(TTRIM, r"^## 0\. ", [1, 2, 5, 6])}


# ================================================================== 文字
def f(x, d=2, sign=True) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{x:+.{d}f}" if sign else f"{x:.{d}f}"


def pct(x, d=2) -> str:
    return "—" if not np.isfinite(x) else f"{100 * x:+.{d}f}%"


def share(x, d=1) -> str:
    return "—" if not np.isfinite(x) else f"{100 * x:.{d}f}%"


def ci(lo, hi, d=2, scale=1.0) -> str:
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "（无 CI）"
    u = "%" if scale == 100 else ""
    return f"[{scale * lo:+.{d}f}{u}, {scale * hi:+.{d}f}{u}]"


def sign_word(x) -> str:
    if not np.isfinite(x):
        return "无数据"
    return "为正" if x > 0 else ("为负" if x < 0 else "为零")


def ci_word(lo, hi) -> str:
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "无 CI（季度块不足）"
    if lo > 0:
        return "CI 在 0 之上"
    if hi < 0:
        return "CI 在 0 之下"
    return "CI 含 0"


def pv(x, bound=False, floor: float | None = None) -> str:
    """p 值。bound = True：x 只是上界（Holm 以分辨率下限代入得到），写“< x”。
    原始 p = 0：写“< floor”（单侧 1/N_BOOT，双侧 2/N_BOOT）。"""
    if x is None or not np.isfinite(x):
        return "—"
    if _truthy(bound):
        return f"< {x:.4f}"
    if x == 0:
        return f"< {(floor if floor is not None else 1 / N_BOOT):.4f}"
    return f"{x:.4f}" if x < 0.01 else f"{x:.3f}"       # 自助分辨率 1/N_BOOT = 0.0005，小 p 多保留一位


def _truthy(b) -> bool:
    if b is None or (isinstance(b, float) and np.isnan(b)):
        return False
    if isinstance(b, str):
        return b.strip().lower() == "true"
    return bool(b)


def why_of(why, p_holm=np.nan) -> str:
    """触发原因（CSV 读回时空串是 NaN）。未记录原因时按 Holm p 是否在 NEAR_BAND 推断。"""
    if isinstance(why, str) and why in (WHY_BAND, WHY_MC):
        return why
    return WHY_BAND if near_alpha(p_holm) else ""


def trigger_head(why: str) -> str:
    if why == WHY_BAND:
        return f"接近阈值（Holm p 在 {NEAR_BAND[0]}–{NEAR_BAND[1]} 之间）"
    if why == WHY_MC:
        return (f"Holm p 的蒙特卡罗不确定性相对到 {ALPHA} 的距离大（精确二项区间朝阈值一侧的半宽 ≥ {R_MC:g} 倍距离，"
                f"如原始 p 只来自 0 或 1 次越过）")
    return ""


def seed_word(p_holm, n_pass, n_seed, why=None) -> str:
    """触发复核（check_trigger）时的种子敏感性说明（由数据生成）；未触发或未做时为空。"""
    w = why_of(why, p_holm)
    if not w or n_seed is None or not np.isfinite(n_seed) or n_seed <= 0:
        return ""
    n_pass, n_seed = int(n_pass), int(n_seed)
    tail = ("全部种子一致" if n_pass in (0, n_seed) else "结论随种子变化")
    return (f"{trigger_head(w)}：另取 {n_seed} 个种子各重算整族，"
            f"{n_pass}/{n_seed} 个 Holm 后 p < {ALPHA}，{tail}")


def rget(r, c, default=np.nan):
    """行 r（Series 或 namedtuple）的列 c；不存在时 default。"""
    if hasattr(r, "get"):
        v = r.get(c, default)
    else:
        v = getattr(r, c, default)
    return default if v is None else v


def meets_word(b, uncertain=False) -> str:
    if _truthy(b):
        return "满足"
    return "不确定是否满足" if _truthy(uncertain) else "未满足"


def sens_items(r) -> list[tuple[str, str]]:
    """A1 一族的敏感性：(列前缀, 名称)。v0.2 公式列不存在（旧结果）时不列。"""
    out = []
    for pre, name in SENS:
        if f"{pre}pass" not in (r.index if hasattr(r, "index") else r._fields):
            continue
        if pre == "rn_":
            name = f"只保留格内 ≥ {MIN_NE_CELL} 个不同（名字, 到期）的名字（{int(r['rn_n_names'])} 只）"
        out.append((pre, name))
    return out


def sens_sentence(r) -> str:
    """A1 一族某格的敏感性（合约加权、只保留格内 ≥ MIN_NE_CELL 个不同到期的名字、v0.2 公式）。"""
    out = []
    for pre, name in sens_items(r):
        sw = seed_word(r[f"{pre}p_holm"], rget(r, f"{pre}seed_pass"), rget(r, f"{pre}seed_n"), rget(r, f"{pre}check_why", None))
        hw = hib_word(r, pre)
        extra = "；".join(x for x in (sw, hw) if x)
        out.append(f"{name} {f(r[f'{pre}est'])} {ci(r[f'{pre}lo'], r[f'{pre}hi'])}，单侧 p {pv(r[f'{pre}p'])}，"
                   f"Holm p {pv(r[f'{pre}p_holm'], r[f'{pre}p_holm_bound'])}，三段中为正 {int(r[f'{pre}n_pos_periods'])} 段，"
                   f"{meets_word(r[f'{pre}pass'], r.get(f'{pre}uncertain'))}同一判定" + (f"（{extra}）" if extra else ""))
    return "；".join(out)


CN_NUM = {1: "一", 2: "两", 3: "三", 4: "四"}


def sens_status(r) -> str:
    """各敏感性是否也满足同一判定（由数据生成）。"""
    items = [("合约加权" if pre == "cw_" else (f"格内 ≥ {MIN_NE_CELL} 个不同到期的名字" if pre == "rn_" else "v0.2 公式"), pre)
             for pre, _ in sens_items(r)]
    fails = [n for n, k in items if not _truthy(r[f"{k}pass"]) and not _truthy(r.get(f"{k}uncertain"))]
    unc = [n for n, k in items if not _truthy(r[f"{k}pass"]) and _truthy(r.get(f"{k}uncertain"))]
    if not fails and not unc:
        return f"{CN_NUM.get(len(items), len(items))}项敏感性也满足同一判定"
    parts = []
    if fails:
        parts.append("、".join(fails) + " 敏感性未满足同一判定")
    if unc:
        parts.append("、".join(unc) + f" 敏感性{UNC_WORD}")
    tail = []
    if any(k in ("cw_", "rn_") for n, k in items if n in fails + unc):
        tail.append("该格的判定依赖名字等权（每名权重相同，与格内合约数无关）")
    if any(k == "v2_" for n, k in items if n in fails + unc):
        tail.append("该格的判定依赖 v0.3 的每 1 元股价口径（v0.2 按美元 vega 加权时不成立）")
    return "；".join(parts + tail)


def sens_robust(r) -> bool:
    return all(_truthy(r[f"{pre}pass"]) for pre, _ in sens_items(r))


def lookahead_line(r, holds, verdict=None) -> str:
    """H 信号的前视披露（由 a2_lookahead 与判定生成）。"""
    if not _truthy(r["uses_actual"]):
        return f"{r['id']}（{r['source']}）：信号不用财报日期，时点一致。"
    extra = (f"（其中“不确定” {int(r['n_uncertain']):,} 张、确定但与实际相反 {int(r['n_opposite']):,} 张）"
             if r["signal"] == "G4_pct" else "")
    head = (f"{r['id']}（{r['source']}）：信号用实际公布日，不是时点一致的（前视）；H 样本 {int(r['n_rows']):,} 张中"
            f"{r['affected_def']}的 {int(r['n_affected']):,} 张（{share(r['share_affected'])}）{extra}"
            + ("受影响。" if r["signal"] == "G4_pct" else
               "可能受影响（上界：估计日与实际日相差不改变所用到期时，信号不变）。"))
    if _truthy(holds):
        return head + "该假设成立，成立可能部分来自 t 时拿不到的信息，须用时点一致的信号复核后才能采用。"
    if verdict == "不确定":
        return head + (f"该假设判定{UNC_WORD}；前视通常只会让假设更容易成立，"
                       "即使以后判定为成立，也须用时点一致的信号复核后才能采用。")
    return (head + "前视让信号含有 t 时拿不到的信息，通常只会让假设更容易成立；带前视的信号下该假设仍不成立，"
            "所以“不成立”的结论方向不变（未用时点一致信号复算，面板没有时点一致版的该信号）。")


LOOKAHEAD_NAMES = "G3（由剔除财报事件的 G1_ex 算出）、G4（cross_J、n_ex）、G1_ex 与 G7 事件波动比"


def lookahead_summary(la: pd.DataFrame, hyp: pd.DataFrame) -> str:
    """前视的总括（由 a2_lookahead 与 H 判定生成）：哪些 H 的信号用实际公布日；按 mid 判定，
    全部不成立时写明“不成立”的方向是保守的；有成立或不确定的，写明须复核。"""
    la = la.reset_index() if "id" not in la.columns else la
    used = la[la.uses_actual.map(_truthy)]
    if used.empty:
        return "H1–H5 的信号都不用财报日期，没有前视。"
    ids = used.id.tolist()
    hm = hyp[(hyp.measure == "mid") & hyp.id.isin(ids)]
    held = hm[hm.holds.map(_truthy)].id.tolist()
    unc = hm[~hm.holds.map(_truthy) & (hm.get("verdict", pd.Series("", index=hm.index)) == "不确定")].id.tolist()
    head = (f"{LOOKAHEAD_NAMES}用实际财报公布日（t 时拿不到的信息，前视），不是时点一致的；受影响的假设："
            + "、".join(f"{r.id}（{r.source}）" for r in used.itertuples())
            + "。前视让信号多含事后信息，通常只会让假设更容易成立。")
    if not held and not unc:
        return head + (f"这 {len(ids)} 个假设在带前视的信号下仍全部不成立，所以“不成立”的判定是保守的："
                       "改用时点一致的信号通常只会更难成立，结论方向不变。")
    parts = []
    if held:
        parts.append("、".join(held) + " 成立，成立可能部分来自前视，须改用时点一致的信号重新检验后才能采用")
    if unc:
        parts.append("、".join(unc) + f" 判定{UNC_WORD}，即使以后判定为成立也须改用时点一致的信号重新检验")
    rest = [i for i in ids if i not in held + unc]
    if rest:
        parts.append("、".join(rest) + " 不成立，这一方向是保守的")
    return head + "；".join(parts) + "。"


def v2_words(r) -> str:
    """H 的 v0.2 公式敏感性（由数据生成）。"""
    if not np.isfinite(rget(r, "v2_est")):
        return ""
    return (f"v0.2 公式 ΣT1/Σ(vega_S·S_t) 敏感性：Q5 − Q1 {f(rget(r, 'v2_est'))} {ci(rget(r, 'v2_lo'), rget(r, 'v2_hi'))}，"
            f"Holm p {pv(rget(r, 'v2_p_holm'), rget(r, 'v2_p_holm_bound', False))}，"
            f"{holds_word(rget(r, 'v2_holds', False), rget(r, 'v2_verdict', None))}"
            + ("，与主口径判定相同" if vword(r) == holds_word(rget(r, "v2_holds", False), rget(r, "v2_verdict", None))
               else "，与主口径判定不同"))


def holds_word(b, verdict=None) -> str:
    """判定用语：holds 为真 → 成立；否则 verdict = “不确定”→ 不确定（随自助抽样变化）；其余 → 不成立。"""
    if _truthy(b):
        return "成立"
    return UNC_WORD if verdict == "不确定" else "不成立"


def vword(r) -> str:
    """行 r（Series 或 namedtuple）的三态判定用语。"""
    return holds_word(getattr(r, "holds"), getattr(r, "verdict", None))


def a1_label(passed: bool, meas: str, robust=None, uncertain=False) -> str:
    """A1 一族的判定用语：只有 mid 口径通过时写“贵”；bid 口径通过写“bid 口径为正”。
    robust = False（敏感性未全部满足）时加注。uncertain：段条件满足但 p 条件随自助抽样变化。"""
    if not _truthy(passed):
        return UNC_WORD if _truthy(uncertain) else "未满足"
    w = "贵" if meas == "mid" else "bid 口径为正"
    return w + ("（敏感性未满足）" if robust is not None and not _truthy(robust) else "")


UNC_WORD = "不确定（随自助抽样变化）"


def col_truthy(df: pd.DataFrame, col: str) -> pd.Series:
    """布尔列（CSV 读回可能是字符串）；列不存在时全 False。"""
    if col not in df:
        return pd.Series(False, index=df.index)
    return df[col].map(_truthy).astype(bool)


def a1_cell_words(r) -> str:
    """A1 结论句中的一格：T1_vol 与 CI、样本量；每张 T3（CC − LMT）与年化 T3 各带 CI，
    权利金只在 T3 之后出现（§1 PR1：权利金收益率不得单独出现）。"""
    return (f"{r.otm_bin}×{r.dte_bin} 天（{f(r.est)} {ci(r.lo, r.hi)}，{int(r.n_names)} 只、{int(r.n_ne):,} 个不同（名字, 到期）；"
            f"同格每张 T3（CC − LMT，/S_t）均值 {pct(r.T3_mean, 3)} {ci(r.T3_lo, r.T3_hi, 3, 100)}、年化 T3 "
            f"{pct(r.T3_ann)} {ci(r.T3_ann_lo, r.T3_ann_hi, 2, 100)}；与之并列：同格平均 bid 权利金 "
            f"{pct(r.prem_bid_mean, 3)[1:]} 的 S_t，T1_bid/S_t 均值 {pct(r.T1_bid_S_mean, 3)}）")


def hib_word(r, pre: str = "") -> str:
    """Holm p 接近阈值时，B_HIGH 次自助重算的结果（由数据生成）；未重算时为空。"""
    ph = r.get(f"{pre}p_holm_hiB") if hasattr(r, "get") else getattr(r, f"{pre}p_holm_hiB", np.nan)
    if ph is None or not np.isfinite(ph):
        return ""
    g = (lambda c: r.get(f"{pre}{c}")) if hasattr(r, "get") else (lambda c: getattr(r, f"{pre}{c}"))
    stt = g("p_status")
    tail = {"满足": f"区间整体 < {ALPHA}，p 条件满足", "不满足": f"区间整体 ≥ {ALPHA}，p 条件不满足"}.get(
        stt, f"区间跨过 {ALPHA}，p 条件{UNC_WORD}")
    return (f"以 {B_HIGH} 次自助重算整族：原始 p {g('p_raw_hiB'):.5f}，Holm p {g('p_holm_hiB'):.4f}"
            f"（原始 p 的精确二项区间，约 ±{Z_MC:g} 个蒙特卡罗标准误，对应 Holm p {g('p_holm_hiB_lo'):.4f}–{g('p_holm_hiB_hi'):.4f}），{tail}")


def pv_hib(r, pre: str = "") -> str:
    """表格中的 Holm p：主结果；做过 B_HIGH 次重算的，附重算的 Holm p。"""
    g = (lambda c: r.get(f"{pre}{c}")) if hasattr(r, "get") else (lambda c: getattr(r, f"{pre}{c}", np.nan))
    base = pv(g("p_holm"), g("p_holm_bound"))
    ph = g("p_holm_hiB")
    return base + (f"（{B_HIGH} 次：{ph:.4f}）" if ph is not None and np.isfinite(ph) else "")


def name_totals(nm: pd.DataFrame, sc: str) -> dict[str, int]:
    """组内各名全期、全部格的不同（名字, 到期）数（a1_names）；没有数据的名字记 0。"""
    x = nm[(nm.period == "all") & (nm.otm_bin == "全部") & (nm.dte_bin == "全部")].set_index("ticker")["n_ne"]
    return {t: int(x.get(t, 0)) for t in SCOPES[sc]}


def scope_tag(sc: str, per: str, mk: str, nm: pd.DataFrame) -> str:
    """§3.3 的组别标注：A1 一族（合并、持仓组全期全部合约）不加；NAME_RULE_SCOPES 中有名字 < MIN_NE_NAME 的组
    标“只列数字”（§2 R7）；其余标“探索”。"""
    if sc in NAME_RULE_SCOPES and any(v < MIN_NE_NAME for v in name_totals(nm, sc).values()):
        return "（只列数字）"
    return "" if (sc in A1_FAMILY_SCOPES and per == "all" and mk == "all") else "（探索）"


def name_rule_sentence(sc: str, nm: pd.DataFrame) -> str:
    """NAME_RULE_SCOPES 的说明句（由数据生成）。"""
    tot = name_totals(nm, sc)
    below = {t: v for t, v in tot.items() if v < MIN_NE_NAME}
    counts = "、".join(f"{t} {v}" for t, v in tot.items())
    if below:
        return (f"“{sc}”各名不同（名字, 到期）数：{counts}；其中 < {MIN_NE_NAME} 的名字："
                + "、".join(below) + "。按 §2（R7）该组只列数字，不下结论。")
    return f"“{sc}”各名不同（名字, 到期）数：{counts}；< {MIN_NE_NAME} 的名字：无，该组按“探索”标注。"


def order_words(vals: dict[str, float]) -> str:
    """按数值从高到低排列标签（描述用，不含评价）。"""
    items = [(k, v) for k, v in vals.items() if np.isfinite(v)]
    items.sort(key=lambda kv: -kv[1])
    return " > ".join(f"{k}（{f(v)}）" for k, v in items)


def md_table(header: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def write_study(res: dict, manifest: dict, out: Path) -> str:
    c, fam, nm, ter = res["a1_cells"], res["a1_family"], res["a1_names"], res["a1_tercile"]
    diffs, hyp, sp, qu = res["a2_q5q1"], res["a2_hyp"], res["a2_spearman"], res["a2_quint"]
    cr, bins, pr = res["a4_cross"], res["a4_bins"], res["a4_paired"]
    ten, tnm = res["a5_tenor"], res["a5_names"]
    la = res["a2_lookahead"].set_index("id")
    Q = res["quotes"]
    hyp = hyp.assign(why_not=hyp["why_not"].fillna("").astype(str))
    pr = pr.assign(why_not=pr["why_not"].fillna("").astype(str))
    L = []
    A = L.append

    def cell(sc, per="all", mk="all", o="全部", dt="全部", df=c):
        x = df[(df.scope == sc) & (df.period == per) & (df.monthly == mk) & (df.otm_bin == o) & (df.dte_bin == dt)]
        return x.iloc[0]

    A("# cc14-rich 研究：A1、A2、A4、A5（描述与假设检验）")
    A("")
    A(f"脚本 `src/cc14/rich/study.py`；规格 `research/cc14/rich/SPEC.md` v0.3 §1、§4、§6；输入 `data/cc14/rich/panel.parquet`"
      f"（A1、A2、A5，周首决策日）与 `alldays.parquet`（A4，全部合格链文件日）。运行 {manifest['run_utc']}。"
      "本页全部数字由脚本从输出数据现场计算；已有证据的原文由脚本从原文件摘取。")
    A("")
    A(f"单位：T1_vol 为波动率点，按 SPEC v0.3 §1 = 每名 Σ(T1/S_t)/Σvega_S（每 1 元股价的口径，与股价水平无关），再对名字等权；"
      "v0.2 的 ΣT1/Σ(vega_S·S_t)（按美元 vega 加权）只作敏感性（A1 一族与 H1–H5）；"
      f"年化量为每 1 元股票每年（Σ/Σ(DTE/365)）。合并 = {len(POOLED)} 只"
      f"（持仓组 {len(HOLD)} 只 + 对照组 {len(CTRL)} 只，不含只列出的 MRVL），只用已实现候选。"
      f"CI = 日历季度整块自助 {N_BOOT} 次的 {CI_Q[0]}%–{CI_Q[1]}% 分位；季度块 < {MIN_BLOCKS} 不报 CI。")
    A("")
    # ---------------- 0. 结论
    A("## 0. 结论")
    A("")
    tot = cell("合并")
    A(f"1. **A1 无条件**：合并组全部格 T1_vol mid {f(tot.mid)} {ci(tot.mid_lo, tot.mid_hi)}（{ci_word(tot.mid_lo, tot.mid_hi)}），"
      f"bid {f(tot.bid)} {ci(tot.bid_lo, tot.bid_hi)}（{ci_word(tot.bid_lo, tot.bid_hi)}）；"
      f"{tot.n_rows:,} 张、{tot.n_ne:,} 个不同（名字, 到期）、{tot.n_blocks} 个季度。")
    top = fam[(fam.scope == "合并") & (fam.measure == "mid")].sort_values("est", ascending=False).head(3)
    A(f"   - A1 合并组 mid 点估计最高的三格：{order_words({f'{r.otm_bin}×{r.dte_bin} 天': r.est for r in top.itertuples()})}。")
    for sc in A1_FAMILY_SCOPES:
        for meas in ("mid", "bid"):
            fx = fam[(fam.scope == sc) & (fam.measure == meas)]
            passed = fx[col_truthy(fx, "is_pass")]
            unc = fx[col_truthy(fx, "is_uncertain") & ~col_truthy(fx, "is_pass")]
            npos = int((fx.est > 0).sum())
            lst = "、".join(a1_cell_words(r) for r in passed.itertuples()) or "无"
            ulst = "、".join(a1_cell_words(r) for r in unc.itertuples())
            word = "“贵”" if meas == "mid" else "“bid 口径为正”"
            A(f"   - A1 {sc}（{meas} 口径）：{len(fx)} 格中点估计为正 {npos} 格；满足{word}判定（Holm 校正后单侧 p < {ALPHA}，"
              f"三段中至少两段为正）的格：{lst}。"
              + (f"判定{UNC_WORD}的格（段条件满足；Holm p 触发复核，{B_HIGH} 次自助的蒙特卡罗区间跨过 {ALPHA}，"
                 f"不写{word}）：{ulst}。" if ulst else ""))
            for _, r in pd.concat([passed, unc]).iterrows():
                sw = seed_word(r.p_holm, r.seed_pass, r.seed_n, rget(r, "check_why", None))
                hw = hib_word(r)
                A(f"     - {r.otm_bin}×{r.dte_bin} 天：主口径（名字等权）单侧 p {pv(r.p_one_sided)}，Holm p "
                  f"{pv(r.p_holm, r.p_holm_bound)}" + (f"，{sw}" if sw else "") + (f"；{hw}" if hw else "")
                  + f"。敏感性：{sens_sentence(r)}。{sens_status(r)}。")
                dw = driver_sentence(rget(r, "name_contrib", None))
                if dw:
                    A(f"     - {r.otm_bin}×{r.dte_bin} 天的名字构成：{dw}")
    A("")
    A("2. **A2 预先规定的假设（族 = 5，mid 口径判定）**：")
    for r in hyp[hyp.measure == "mid"].itertuples():
        rb = hyp[(hyp.measure == "bid") & (hyp.id == r.id)].iloc[0]
        sw = [x for x in (seed_word(r.p_holm, r.seed_pass, r.seed_n, rget(r, "check_why", None)), hib_word(r),
                          ("bid 口径" + seed_word(rb.p_holm, rb.seed_pass, rb.seed_n, rget(rb, "check_why", None))) if seed_word(rb.p_holm, rb.seed_pass, rb.seed_n, rget(rb, "check_why", None)) else "",
                          ("bid 口径" + hib_word(rb)) if hib_word(rb) else "")
              if x]
        lk = "；信号用实际公布日（前视），见 §4.1" if _truthy(la.loc[r.id, "uses_actual"]) else ""
        A(f"   - {r.id}（{r.label} → T1_vol 更高）：**{vword(r)}**。合并 Q5 − Q1 mid {f(r.est)} {ci(r.lo, r.hi)}，"
          f"单侧 p {pv(r.p_one_sided)}，Holm p {pv(r.p_holm, r.p_holm_bound)}；对照组 {f(r.ctrl_est)}，持仓组 {f(r.hold_est)}；"
          f"bid 口径 {f(rb.est)} {ci(rb.lo, rb.hi)}，Holm p {pv(rb.p_holm, rb.p_holm_bound)}（{vword(rb)}）"
          + (f"。未满足：{r.why_not}" if r.why_not else "") + (f"。{'；'.join(sw)}" if sw else "") + lk
          + f"。{v2_words(r)}。")
    cs = coverage_sentence(res["a2_coverage"], [h[1] for h in HYPS])
    if cs:
        A(f"   - 信号覆盖（H1–H5，见 §4.5）：{cs}。")
    A(f"   - 前视：{lookahead_summary(res['a2_lookahead'], hyp)}")
    A("")
    for ver in ("时点一致版",):
        x = pr[(pr.version == ver) & (pr.scope == "合并") & (pr.period == "all")].set_index("measure")
        b, t = x.loc["T1_bid 年化"], x.loc["T3 年化"]
        A(f"3. **A4 财报配对（{ver}，预先规定）**：X（财报前 {X_DAYS[0]}–{X_DAYS[1]} 个交易日开仓、跨财报）− Y（财报后第 "
          f"{Y_DAYS[0]}–{Y_DAYS[1]} 个交易日开仓、不跨）的年化 T1_bid {pct(b.est)} {ci(b.lo, b.hi, 2, 100)}，"
          f"X 较高的财报占 {share(b.win_rate)}，{vword(b)}"
          + (f"（未满足：{b.why_not}）" if b.why_not else "") +
          f"；年化 T3 {pct(t.est)} {ci(t.lo, t.hi, 2, 100)}，X 较高的财报占 {share(t.win_rate)}，{vword(t)}"
          + (f"（未满足：{t.why_not}）" if t.why_not else "") + f"；{int(b.n_events)} 次财报、{int(b.n_names)} 只"
          + "".join(f"；{m_} {w_}" for m_, w_ in (("年化 T1_bid", seed_word(b.p_holm, b.seed_pass, b.seed_n, rget(b, "check_why", None))),
                                                  ("年化 T1_bid", hib_word(b)),
                                                  ("年化 T3", seed_word(t.p_holm, t.seed_pass, t.seed_n, rget(t, "check_why", None))),
                                                  ("年化 T3", hib_word(t))) if w_) + "。")
    A("")
    ta = ten[(ten.scope == "合并") & (ten.period == "all") & (ten.monthly == "all") & (ten.otm_bin == "全部") & (ten.dte_bin != "全部")]
    dmax = int(ten[(ten.scope == "合并") & (ten.period == "all") & (ten.monthly == "all") & (ten.dte_bin == "全部") &
                   (ten.otm_bin == "全部")].iloc[0].dte_max)
    A(f"4. **A5 期限（探索）**：在 {DTE[0].split('–')[0]}–{dmax} 天范围内（面板最长 DTE {dmax} 天，53–60 天没有期权历史），"
      f"合并组年化 T1_bid 按期限档从高到低为 {order_words({r.dte_bin + ' 天': 100 * r.ann_bid for r in ta.itertuples()})}"
      f"（百分点/年）；年化 T3 按期限档为 "
      + "、".join(f"{r.dte_bin} 天 {pct(r.ann_T3)} {ci(r.ann_T3_lo, r.ann_T3_hi, 2, 100)}" for r in ta.itertuples()) + "。")
    A("")
    # ---------------- 1. 已有证据并列
    A("## 1. 与已有证据并列")
    A("")
    A("左列为原文摘录（脚本从原文件读取），右列为本研究的对应数字。本研究的 T1 是对冲后的卖方损益（与漂移的一阶暴露无关），"
      "B-1 的判据是相对持有不动的总回报，两者度量不同。")
    A("")
    h3 = hyp[(hyp.measure == "mid") & (hyp.id == "H3")].iloc[0]
    h1 = hyp[(hyp.measure == "mid") & (hyp.id == "H1")].iloc[0]
    sp3 = sp[(sp.id == "H3") & (sp.scope == "合并") & (sp.measure == "mid")].iloc[0]
    sp1 = sp[(sp.id == "H1") & (sp.scope == "合并") & (sp.measure == "mid")].iloc[0]
    t5h = ten[(ten.scope == "持仓组") & (ten.period == "all") & (ten.monthly == "all") & (ten.otm_bin == "全部") & (ten.dte_bin == "全部")].iloc[0]
    t5a = ten[(ten.scope == "合并") & (ten.period == "all") & (ten.monthly == "all") & (ten.otm_bin == "全部") & (ten.dte_bin == "全部")].iloc[0]
    crs = cr[(cr.version == "时点一致版") & (cr.scope == "合并") & (cr.period == "all")].set_index("state")
    intc = tnm[(tnm.ticker == "INTC") & (tnm.dte_bin == "全部")].iloc[0]
    rows = [
        [f"> RF §2 第 10 条：{Q['RF'][10]}",
         f"A1 合并组 T1_vol mid {f(tot.mid)} {ci(tot.mid_lo, tot.mid_hi)}、bid {f(tot.bid)} {ci(tot.bid_lo, tot.bid_hi)}；"
         f"H3（IV 分位）季度截面 Spearman 均值 {f(sp3.rho_mean, 3)} {ci(sp3.lo, sp3.hi, 3)}，H1（IV/σ_P）{f(sp1.rho_mean, 3)} "
         f"{ci(sp1.lo, sp1.hi, 3)}"],
        [f"> RF §2 第 8 条：{Q['RF'][8]}",
         f"改用对冲后度量：H3 Q5 − Q1 mid {f(h3.est)} {ci(h3.lo, h3.hi)}，{vword(h3)}；H1 {f(h1.est)} "
         f"{ci(h1.lo, h1.hi)}，{vword(h1)}"],
        [f"> T_trim §0 第 1 条：{Q['T'][1]}",
         f"A5 年化 T3（CC − LMT）：合并 {pct(t5a.ann_T3)} {ci(t5a.ann_T3_lo, t5a.ann_T3_hi, 2, 100)}，持仓组 "
         f"{pct(t5h.ann_T3)} {ci(t5h.ann_T3_lo, t5h.ann_T3_hi, 2, 100)}（每年）"],
        [f"> T_trim §0 第 2 条：{Q['T'][2]}",
         f"本面板 LMT 成交比例 {share(t5a.p_lmt)}、CC 被行权比例 {share(t5a.p_cc)}，比值 "
         f"{f(t5a.p_lmt / t5a.p_cc, 2, False)}（合并，名字等权）"],
        [f"> T_trim §0 第 5 条：{Q['T'][5]}",
         f"A4 时点一致版 T3 均值（每 1 元持仓）：按跨处理 {pct(crs.loc['按跨处理（跨 + 不确定）'].T3_mean)} "
         f"{ci(crs.loc['按跨处理（跨 + 不确定）'].T3_lo, crs.loc['按跨处理（跨 + 不确定）'].T3_hi, 2, 100)}，不跨 "
         f"{pct(crs.loc[sg.EARN_NONE].T3_mean)} {ci(crs.loc[sg.EARN_NONE].T3_lo, crs.loc[sg.EARN_NONE].T3_hi, 2, 100)}"],
        [f"> T_trim §0 第 6 条：{Q['T'][6]}",
         f"A5 INTC 年化 T3 {pct(intc.ann_T3)} {ci(intc.ann_T3_lo, intc.ann_T3_hi, 2, 100)}，年化 T1_bid "
         f"{pct(intc.ann_bid)} {ci(intc.ann_bid_lo, intc.ann_bid_hi, 2, 100)}（每年，探索）"],
    ]
    A("| 已有证据（原文） | 本研究 |")
    A("|---|---|")
    for a_, b_ in rows:
        A(f"| {a_[2:]} | {b_} |")
    A("")
    # ---------------- 2. 方法
    A("## 2. 检验族与校正")
    A("")
    A(f"- A1“贵”：合并组、持仓组各一族，每族 {len(CELLS)} 格（mid 口径，全期，月度与周度合并），单侧自助 p = 自助 T1_vol ≤ 0 的比例，"
      f"Holm 校正后 < {ALPHA}，且三段中至少两段 T1_vol > 0，才写 A1“贵”。bid 口径按同一规则另报。其他组别、名字层面、时期层面只标“探索”。")
    A(f"- A1 敏感性（§1“合约加权只作敏感性”）：每格另算合约加权 Σ(T1/S_t)/Σvega_S，以及只保留格内 ≥ {MIN_NE_CELL} 个不同（名字, 到期）"
      "的名字的名字等权版本，以及 v0.2 公式 ΣT1/Σ(vega_S·S_t)（名字等权；SPEC v0.3 §1 改为每 1 元股价口径后作敏感性）；"
      "三者各自按同一规则（15 格 Holm、三段中至少两段为正）判定，只作说明，不改变主判定。H1–H5 另按 v0.2 公式判定一次（单独一族 Holm）。")
    A(f"- 自助 p 的分辨率：原始 p = 0 只说明 p < 1/{N_BOOT}（双侧 < 2/{N_BOOT}）；Holm 校正时以此代入，得到的是上界，写作“< 值”"
      f"（15 格一族最小为 < {len(CELLS) / N_BOOT:.4f}）。")
    A(f"- 触发复核：主结果固定 {N_BOOT} 次、种子 {SEED}。一族中的检验满足以下任一条件即触发：(a) Holm p 落在 "
      f"{NEAR_BAND[0]}–{NEAR_BAND[1]}；(b) Holm p 的蒙特卡罗不确定性相对到 {ALPHA} 的距离大：把全族原始 p 换成其精确二项"
      f"（Clopper–Pearson，约 ±{Z_MC:g} 个标准误）区间的上 / 下限再做 Holm，朝阈值一侧的半宽 ≥ {R_MC:g} × |Holm p − {ALPHA}|。"
      f"(b) 针对原始 p 只来自极少次越过的情形（{N_BOOT} 次中 1 次越过时相对标准误约 100%，正态标准误不可靠）；"
      f"算例（最小原始 p = k/{N_BOOT}，其余 0.5，半宽 ÷ 距离）：{trigger_examples()}。"
      f"触发的检验另取 {N_SEEDS} 个种子各重算整族（Holm p 依赖族内排序），报告 Holm 后 p < {ALPHA} 的种子数；"
      f"原始 p 的正态蒙特卡罗标准误 √(p(1 − p)/{N_BOOT}) 见各 CSV 的 mc_se_p，触发原因见 check_why（band / mc）。")
    A(f"- 触发后的判定：p 条件不按 {N_BOOT} 次的结果判定，而以 {B_HIGH} 次自助重算整族原始 p 后做 Holm；"
      f"原始 p 的精确二项区间对应的 Holm 区间整体 < {ALPHA} 为满足、整体 ≥ {ALPHA} 为不满足、跨过 {ALPHA} 为“{UNC_WORD}”。"
      "“不确定”的检验，A1 不写“贵”或“bid 口径为正”，A2、A4 不写“成立”。列见 CSV 的 p_raw_hiB、p_holm_hiB、p_holm_hiB_lo、p_holm_hiB_hi、p_status。")
    A(f"- A2：H1–H5 一族（{len(HYPS)} 个），单侧 p = 自助 Q5 − Q1 ≤ 0 的比例，Holm；段条件（Q1、Q5 各 ≥ {MIN_NE} 个不同（名字, 到期）"
      f"的段为足够；足够段 ≥ 2 且全部为正）；对照组 Q5 − Q1 > 0。其余 {len(EXPLORE)} 个信号为“探索”，不校正、不判定。")
    A(f"- A4 配对：一族 2 个（年化 T1_bid、年化 T3），双侧 p，Holm；段条件为每段 ≥ {MIN_EVENTS} 次财报；对照组同号。"
      f"分档表中不同财报事件 < {MIN_EVENTS} 的档标“样本不足”。")
    A("- A5：描述（探索），不做检验。")
    A("")
    # ---------------- 3. A1
    A("## 3. A1 无条件 T1_vol")
    A("")
    for sc in A1_FAMILY_SCOPES:
        A(f"### 3.{A1_FAMILY_SCOPES.index(sc) + 1} A1 {sc}：15 格（全期；mid 用于“贵”的判定，bid 用于“值不值得卖”）")
        A("")
        hdr = ["虚值档", "期限档", "mid [CI]", "单侧 p", "Holm p", "三段 mid（P1/P2/P3）", "A1 判定（mid）",
               "mid 合约加权 [CI]（Holm p）", f"mid 格内 ≥ {MIN_NE_CELL} 到期的名字 [CI]（只数，Holm p）",
               "mid v0.2 公式 [CI]（Holm p）", "bid [CI]",
               "Holm p（bid）", "A1 判定（bid）", "不同（名字, 到期）", f"名字（其中 < {MIN_NE_CELL} 个到期）"]
        rr = []
        for o, dt in CELLS:
            m = fam[(fam.scope == sc) & (fam.measure == "mid") & (fam.otm_bin == o) & (fam.dte_bin == dt)].iloc[0]
            b = fam[(fam.scope == sc) & (fam.measure == "bid") & (fam.otm_bin == o) & (fam.dte_bin == dt)].iloc[0]
            rr.append([o, dt, f"{f(m.est)} {ci(m.lo, m.hi)}", pv(m.p_one_sided), pv_hib(m),
                       f"{f(m.P1)} / {f(m.P2)} / {f(m.P3)}",
                       a1_label(m["is_pass"], "mid", sens_robust(m), m.get("is_uncertain")),
                       f"{f(m.cw_est)} {ci(m.cw_lo, m.cw_hi)}（{pv(m.cw_p_holm, m.cw_p_holm_bound)}）",
                       f"{f(m.rn_est)} {ci(m.rn_lo, m.rn_hi)}（{int(m.rn_n_names)}，{pv(m.rn_p_holm, m.rn_p_holm_bound)}）",
                       f"{f(m.v2_est)} {ci(m.v2_lo, m.v2_hi)}（{pv(m.v2_p_holm, m.v2_p_holm_bound)}）",
                       f"{f(b.est)} {ci(b.lo, b.hi)}", pv_hib(b),
                       a1_label(b["is_pass"], "bid", sens_robust(b), b.get("is_uncertain")),
                       f"{int(m.n_ne):,}",
                       f"{int(m.n_names)}（{int(m.n_names_below)}）"])
        L.extend(md_table(hdr, rr))
        A("")
        pc = fam[(fam.scope == sc) & (col_truthy(fam, "is_pass") | col_truthy(fam, "is_uncertain"))]
        for key in dict.fromkeys(zip(pc.otm_bin, pc.dte_bin)):
            for _, r in pc[(pc.otm_bin == key[0]) & (pc.dte_bin == key[1])].iterrows():
                sw = seed_word(r.p_holm, r.seed_pass, r.seed_n, rget(r, "check_why", None))
                hw = hib_word(r)
                A(f"- {key[0]}×{key[1]} 天（{r.measure} 口径，{a1_label(r.is_pass, r.measure, None, r.get('is_uncertain'))}）："
                  + (f"{sw}；" if sw else "") + (f"{hw}；" if hw else "")
                  + f"敏感性：{sens_sentence(r)}。{sens_status(r)}。")
            A(f"- {key[0]}×{key[1]} 天逐名张数 / 不同到期数（按张数排序）：{pc[(pc.otm_bin == key[0]) & (pc.dte_bin == key[1])].iloc[0].name_counts}。")
            for _, r in pc[(pc.otm_bin == key[0]) & (pc.dte_bin == key[1])].iterrows():
                dw = driver_sentence(rget(r, "name_contrib", None))
                if dw:
                    A(f"- {key[0]}×{key[1]} 天的名字构成（{r.measure} 口径）：{dw}")
        if len(pc):
            A("")
    A("### 3.3 A1 组别 × 时期 × 月度/周度（全部格合计；除合并组、持仓组全期外标“探索”；"
      f"{'、'.join(NAME_RULE_SCOPES)} 有名字不同（名字, 到期）< {MIN_NE_NAME} 时标“只列数字”）")
    A("")
    hdr = ["组别", "时期", "合约", "mid [CI]", "bid [CI]", "mid（合约加权）", "保留率 mid / bid", "张数", "不同（名字, 到期）", "名字", "季度"]
    rr = []
    for sc in SCOPES:
        for per in PERIODS:
            for mk in MONTHLY:
                x = cell(sc, per, mk)
                if x.n_rows == 0:
                    continue
                tag = scope_tag(sc, per, mk, nm)
                rr.append([sc + tag, PLABEL[per], mk if mk != "all" else "全部", f"{f(x.mid)} {ci(x.mid_lo, x.mid_hi)}",
                           f"{f(x.bid)} {ci(x.bid_lo, x.bid_hi)}", f(x.mid_cw), f"{f(x.retain_mid)} / {f(x.retain_bid)}",
                           f"{int(x.n_rows):,}", f"{int(x.n_ne):,}", int(x.n_names), int(x.n_blocks)])
    L.extend(md_table(hdr, rr))
    A("")
    A("保留率 = Σ(T1/S_t)/Σ((p − f)/S_t)：每收 1 元权利金，对冲后留下的部分。"
      + "".join(name_rule_sentence(sc, nm) for sc in NAME_RULE_SCOPES))
    A("")
    A("### 3.4 A1 按 (t, e] 收益三分位（诊断，探索）")
    A("")
    A("三分位在每名 × 期限档内按 (t, e] 收益排序（1 = 最低）。对冲消去一阶方向暴露；残余取决于 Γ 所在位置的实现方差，"
      "对虚值 call 在上涨路径上更大。")
    A("")
    hdr = ["组别", "收益三分位", "平均 (t, e] 收益"] + [f"mid {o}" for o in OTM] + ["mid 全部", "bid 全部"]
    rr = []
    for sc in MAIN_SCOPES:
        for k in (1, 2, 3):
            x = ter[(ter.scope == sc) & (ter.ret_tercile == k)].set_index("otm_bin")
            rr.append([sc, k, pct(x.loc["全部"].ret_mean, 1)] + [f(x.loc[o].mid) for o in OTM] +
                      [f(x.loc["全部"].mid), f(x.loc["全部"].bid)])
    L.extend(md_table(hdr, rr))
    A("")
    A("### 3.5 A1 名字层面（全期、全部格；探索）")
    A("")
    hdr = ["名字", "组", "mid [CI]", "bid [CI]", "张数", "不同（名字, 到期）", "备注"]
    rr = []
    for tk in POOLED:
        x = nm[(nm.ticker == tk) & (nm.period == "all") & (nm.otm_bin == "全部")]
        if x.empty:
            continue
        x = x.iloc[0]
        rr.append([tk, x.group, f"{f(x.mid)} {ci(x.mid_lo, x.mid_hi)}", f"{f(x.bid)} {ci(x.bid_lo, x.bid_hi)}",
                   f"{int(x.n_rows):,}", f"{int(x.n_ne):,}", f"只列数字（< {MIN_NE_NAME}）" if x.only_numbers else "探索"])
    L.extend(md_table(hdr, rr))
    A("")
    A("逐格、逐段见 `a1_names.csv`；全部组别 × 时期 × 月度/周度 × 格见 `a1_cells.csv`；判定族见 `a1_family.csv`。")
    A("")
    # ---------------- 4. A2
    A("## 4. A2 单信号分组")
    A("")
    A("### 4.1 A2 预先规定的假设 H1–H5（合并组，全期）")
    A("")
    hdr = ["编号", "信号", "Q5 − Q1 mid [CI]", "单侧 p", "Holm p", "P1 / P2 / P3（足够？）", "对照组", "持仓组",
           "Q5 − Q1 bid [CI]", "Holm p（bid）", "T3 Q5 − Q1（描述）", "判定（mid）", "v0.2 公式 mid [CI]（Holm p，判定）"]
    rr = []
    for r in hyp[hyp.measure == "mid"].itertuples():
        rb = hyp[(hyp.measure == "bid") & (hyp.id == r.id)].iloc[0]
        dd = diffs[(diffs.id == r.id) & (diffs.scope == "合并") & (diffs.period == "all")].iloc[0]
        segs = " / ".join(f"{f(getattr(r, f'{k}_est'))}（{'足够' if getattr(r, f'{k}_sufficient') else '不足'}）"
                          for k in ("P1", "P2", "P3"))
        rr.append([r.id, r.label, f"{f(r.est)} {ci(r.lo, r.hi)}", pv(r.p_one_sided), pv_hib(r), segs, f(r.ctrl_est),
                   f(r.hold_est), f"{f(rb.est)} {ci(rb.lo, rb.hi)}", pv_hib(rb),
                   f"{pct(dd.T3_diff)} {ci(dd.T3_lo, dd.T3_hi, 2, 100)}", vword(r),
                   f"{f(r.v2_est)} {ci(r.v2_lo, r.v2_hi)}（{pv(r.v2_p_holm, r.v2_p_holm_bound)}，"
                   f"{holds_word(r.v2_holds, r.v2_verdict)}）"])
    L.extend(md_table(hdr, rr))
    A("")
    A("足够 = 该段 Q1 与 Q5 各有 ≥ " + str(MIN_NE) + " 个不同（名字, 到期）。T3 只描述，不参与判定。")
    A("")
    for _, r in hyp.iterrows():
        sw = seed_word(r.p_holm, r.seed_pass, r.seed_n, rget(r, "check_why", None))
        hw = hib_word(r)
        if sw or hw:
            A(f"- {r.id}（{r.measure} 口径，Holm p {pv(r.p_holm, r.p_holm_bound)}）：" + "；".join(x for x in (sw, hw) if x) + "。")
    A("")
    A("信号的时点一致性（PANEL.md §9）：")
    A("")
    for hid in [h[1] for h in HYPS]:
        hr = hyp[(hyp.measure == "mid") & (hyp.id == hid)].iloc[0]
        A("- " + lookahead_line(la.loc[hid].to_dict() | {"id": hid}, hr.holds, hr.get("verdict")))
    A("")
    A(f"总括：{lookahead_summary(res['a2_lookahead'], hyp)}")
    A("")
    A("### 4.2 A2 探索性信号（探索；合并组，全期；不校正、不判定）")
    A("")
    hdr = ["信号", "Q5 − Q1 mid [CI]", "Q5 − Q1 bid [CI]", "P1 / P2 / P3 mid", "对照组 mid", "持仓组 mid", "T3 Q5 − Q1"]
    rr = []
    for col, label in EXPLORE:
        g = diffs[(diffs.signal == col)]
        a_ = g[(g.scope == "合并") & (g.period == "all")].iloc[0]
        segs = " / ".join(f(g[(g.scope == "合并") & (g.period == k)].iloc[0].mid) for k in ("P1", "P2", "P3"))
        rr.append([f"{label}（探索）", f"{f(a_.mid)} {ci(a_.mid_lo, a_.mid_hi)}", f"{f(a_.bid)} {ci(a_.bid_lo, a_.bid_hi)}",
                   segs, f(g[(g.scope == "对照组") & (g.period == "all")].iloc[0].mid),
                   f(g[(g.scope == "持仓组") & (g.period == "all")].iloc[0].mid), pct(a_.T3_diff)])
    L.extend(md_table(hdr, rr))
    A("")
    A("### 4.3 A2 与时期无关的稳健性：季度 × 格内截面 Spearman（探索）")
    A("")
    hdr = ["信号", "组别", "mid：季度均值 [CI]", "bid：季度均值 [CI]", "mid 为正的季度占比", "季度数"]
    rr = []
    for col, hid, label, _ in [(h[0], h[1], h[2], h[3]) for h in HYPS] + [(e[0], "探索", e[1], None) for e in EXPLORE]:
        for sc in MAIN_SCOPES:
            m = sp[(sp.signal == col) & (sp.scope == sc) & (sp.measure == "mid")].iloc[0]
            b = sp[(sp.signal == col) & (sp.scope == sc) & (sp.measure == "bid")].iloc[0]
            rr.append([f"{hid} {label}", sc, f"{f(m.rho_mean, 3)} {ci(m.lo, m.hi, 3)}", f"{f(b.rho_mean, 3)} {ci(b.lo, b.hi, 3)}",
                       share(m.share_pos, 0), int(m.n_quarters)])
    L.extend(md_table(hdr, rr))
    A("")
    A("### 4.4 A2 五分组明细（合并组，全期；T3 只描述）")
    A("")
    hdr = ["编号", "信号"] + [f"Q{k} mid / bid / T3" for k in range(1, N_QUINT + 1)]
    rr = []
    for col, hid, label, _ in HYPS:
        g = qu[(qu.signal == col) & (qu.scope == "合并") & (qu.period == "all")].set_index("quint")
        rr.append([hid, label] + [f"{f(g.loc[k].mid)} / {f(g.loc[k].bid)} / {pct(g.loc[k].T3_mean)}" for k in range(1, N_QUINT + 1)])
    L.extend(md_table(hdr, rr))
    A("")
    A("五分组明细对出现在该组的全部名字等权；Q5 − Q1 只用同时有 Q1 与 Q5 的名字（名字内配对），所以不一定等于表中 Q5 与 Q1 两列相减。")
    A("")
    A("各组别 × 时期的五分组见 `a2_quintiles.csv`，Q5 − Q1 见 `a2_q5q1.csv`，判定见 `a2_hypotheses.csv`，Spearman 见 `a2_spearman.csv`。")
    A("")
    A("### 4.5 A2 信号覆盖：因信号缺失而不进五分组的候选（按时期）")
    A("")
    cov = res["a2_coverage"]
    A("候选集 = 已实现候选（H4 只取按跨处理的、H5 只取虚值 ≥ 5%）。每格写“剔除占比（其中名字内分位不足占比）/ 候选张数”；"
      "名字内分位不足 = 原始值有、但 §3 参照集（t 前 730 天）不足 120 个观测或跨度 < 365 天。")
    A("")
    hdr = ["编号", "信号", "组别"] + [PLABEL[k] for k in PERIODS] + ["全期无信号的名字"]
    rr = []
    for col, hid, label, _ in [(h[0], h[1], h[2], h[3]) for h in HYPS] + [(e[0], "探索", e[1], None) for e in EXPLORE]:
        for sc in (MAIN_SCOPES if hid != "探索" else ["合并"]):
            g = cov[(cov.signal == col) & (cov.scope == sc)].set_index("period")
            cells_ = []
            for k in PERIODS:
                x = g.loc[k]
                cells_.append(f"{share(x.share_drop)}（{share(x.share_drop_pct)}）/ {int(x.n_cand):,}" if x.n_cand else "—")
            nm_ = g.loc["all"].names_all_dropped
            rr.append([hid, label, sc] + cells_ + [nm_ if isinstance(nm_, str) and nm_ else "无"])
    L.extend(md_table(hdr, rr))
    A("")
    cs = coverage_sentence(cov, [h[1] for h in HYPS])
    if cs:
        A(f"H1–H5 小结：{cs}。逐组别、逐时期的计数见 `a2_coverage.csv`。")
        A("")
    # ---------------- 5. A4
    A("## 5. A4 财报择时（全部合格链文件日）")
    A("")
    A("### 5.1 A4 跨与不跨（全期；探索）")
    A("")
    hdr = ["版本", "三态", "组别", "mid [CI]", "bid [CI]", "T3 均值 [CI]", "张数", "不同（名字, 到期）"]
    rr = []
    for r in cr[(cr.period == "all")].itertuples():
        rr.append([r.version, r.state, r.scope, f"{f(r.mid)} {ci(r.mid_lo, r.mid_hi)}", f"{f(r.bid)} {ci(r.bid_lo, r.bid_hi)}",
                   f"{pct(r.T3_mean)} {ci(r.T3_lo, r.T3_hi, 2, 100)}", f"{int(r.n_rows):,}", f"{int(r.n_ne):,}"])
    L.extend(md_table(hdr, rr))
    A("")
    A("### 5.2 A4 按开仓时距财报的交易日数（时点一致版；探索）")
    A("")
    hdr = ["档", "是否跨", "组别", "mid [CI]", "bid [CI]", "T3 均值", "不同财报事件", "不同（名字, 到期）", "备注"]
    rr = []
    for r in bins.itertuples():
        rr.append([r.bin, r.cross, r.scope, f"{f(r.mid)} {ci(r.mid_lo, r.mid_hi)}", f"{f(r.bid)} {ci(r.bid_lo, r.bid_hi)}",
                   pct(r.T3_mean), f"{r.n_events:,}", f"{int(r.n_ne):,}", "样本不足" if r.insufficient else ""])
    L.extend(md_table(hdr, rr))
    A("")
    A("### 5.3 A4 预先规定的配对比较 X − Y")
    A("")
    A(f"X：财报 E 前 {X_DAYS[0]}–{X_DAYS[1]} 个交易日开仓、DTE {PAIR_DTE[0]}–{PAIR_DTE[1]}、跨 E；Y：E 后第 {Y_DAYS[0]}–{Y_DAYS[1]} 个交易日开仓、"
      f"DTE {PAIR_DTE[0]}–{PAIR_DTE[1]}、不跨；两边取相同虚值档。数值为百分点/年；胜率 = X − Y > 0 的财报占比。判定只对合并组、全期。")
    A("")
    hdr = ["版本", "组别", "时期", "度量", "X 均值", "Y 均值", "X − Y [CI]", "双侧 p", "Holm p", "胜率", "财报数", "X / Y 不同（名字, 到期）", "判定"]
    rr = []
    for r in pr[pr.measure != "T1_mid 年化"].itertuples():
        verdict = "" if pd.isna(r.holds) else (vword(r) + (f"（{r.why_not}）" if r.why_not else ""))
        tag = ("（敏感性）" if r.version == "实际日版" else "") if verdict else "（探索）"
        rr.append([r.version, r.scope + tag, PLABEL[r.period], r.measure, pct(r.x_mean), pct(r.y_mean),
                   f"{pct(r.est)} {ci(r.lo, r.hi, 2, 100)}", pv(r.p_two_sided, floor=2 / N_BOOT),
                   pv_hib(r),
                   share(r.win_rate), f"{r.n_events:,}", f"{r.x_ne:,} / {r.y_ne:,}", verdict])
    L.extend(md_table(hdr, rr))
    A("")
    for _, r in pr.iterrows():
        hw = hib_word(r)
        if hw:
            A(f"- {r.version} {r.measure}（Holm p {pv(r.p_holm, r.p_holm_bound)}）：{hw}。")
    A("逐次财报见 `a4_paired_events.csv`。")
    A("")
    # ---------------- 6. A5
    A("## 6. A5 期限（探索）")
    A("")
    A(f"结论只限 {DTE[0].split('–')[0]}–{dmax} 天：DoltHub 历史候选最长 {dmax} 天，53–60 天没有期权历史。年化 = Σ/Σ(DTE/365)，不逐张年化。"
      "年化 T4 = Σ(b/S_t)/Σ(DTE/365)，只与年化 T3 并列出现。")
    A("")
    hdr = ["组别", "合约", "期限档", "T1_vol mid / bid", "年化 T1 mid [CI]", "年化 T1 bid [CI]", "年化 T3 [CI]", "年化 T4（与 T3 并列）",
           "P(LMT) / P(CC)", "不同（名字, 到期）"]
    rr = []
    for sc in MAIN_SCOPES:
        for mk in MONTHLY:
            for dt in DTE + ["全部"]:
                x = ten[(ten.scope == sc) & (ten.period == "all") & (ten.monthly == mk) & (ten.dte_bin == dt) & (ten.otm_bin == "全部")]
                if x.empty or x.iloc[0].n_rows == 0:
                    continue
                x = x.iloc[0]
                rr.append([sc, mk if mk != "all" else "全部", dt, f"{f(x.mid)} / {f(x.bid)}",
                           f"{pct(x.ann_mid)} {ci(x.ann_mid_lo, x.ann_mid_hi, 2, 100)}",
                           f"{pct(x.ann_bid)} {ci(x.ann_bid_lo, x.ann_bid_hi, 2, 100)}",
                           f"{pct(x.ann_T3)} {ci(x.ann_T3_lo, x.ann_T3_hi, 2, 100)}", f"{pct(x.ann_T4_with_T3)}（T3 {pct(x.ann_T3)}）",
                           f"{share(x.p_lmt)} / {share(x.p_cc)}", f"{int(x.n_ne):,}"])
    L.extend(md_table(hdr, rr))
    A("")
    A("### 6.1 A5 持仓组名字（全期；探索）")
    A("")
    hdr = ["名字", "期限档", "年化 T1 bid [CI]", "年化 T3 [CI]", "不同（名字, 到期）", "备注"]
    rr = []
    for tk in HOLD:
        for dt in DTE:
            x = tnm[(tnm.ticker == tk) & (tnm.dte_bin == dt)]
            if x.empty:
                continue
            x = x.iloc[0]
            rr.append([tk, dt, f"{pct(x.ann_bid)} {ci(x.ann_bid_lo, x.ann_bid_hi, 2, 100)}",
                       f"{pct(x.ann_T3)} {ci(x.ann_T3_lo, x.ann_T3_hi, 2, 100)}", f"{int(x.n_ne):,}",
                       f"只列数字（< {MIN_NE_NAME}）" if x.only_numbers else "探索"])
    L.extend(md_table(hdr, rr))
    A("")
    A("各时期、虚值档 × 期限档见 `a5_tenor.csv`；全部名字见 `a5_names.csv`。")
    A("")
    # ---------------- 7. 口径
    A("## 7. 口径与偏离")
    A("")
    for dv in DEVIATIONS:
        A(f"- {dv}")
    lk = la[la.uses_actual.map(_truthy)]
    A("- 前视（PANEL.md §9）：" + "、".join(f"{i}（{r.source}，受影响 {share(r.share_affected)}）" for i, r in lk.iterrows())
      + " 的信号用实际公布日，不是时点一致的；逐条说明与方向见 §4.1。" if len(lk) else "- 前视：H1–H5 的信号都不用财报日期。")
    A(f"- 前视的方向：{lookahead_summary(res['a2_lookahead'], hyp)}")
    A("")
    txt = "\n".join(L) + "\n"
    (out / "STUDY.md").write_text(txt, encoding="utf-8")
    return txt


# ================================================================== 主程序
def run(panel_path: Path, alldays_path: Path, out: Path) -> dict:
    t0 = time.time()
    p = load(panel_path)
    print(f"panel 已实现 {len(p):,} 张", flush=True)
    res = {}
    res["a1_cells"] = a1_cells(p)
    res["a1_family"] = a1_family(res["a1_cells"], p)
    res["a1_names"] = a1_names(p)
    res["a1_tercile"] = a1_tercile(p)
    print(f"A1 完成 {time.time() - t0:.0f} 秒", flush=True)
    qrows, drows = [], []
    for col, hid, label, restrict in HYPS:
        q_, d_ = a2_signal(p, col, restrict, label, hid)
        qrows += q_
        drows += d_
    for col, label in EXPLORE:
        q_, d_ = a2_signal(p, col, None, label, "探索")
        qrows += q_
        drows += d_
    res["a2_quint"] = pd.DataFrame(qrows)
    res["a2_q5q1"] = pd.DataFrame(drows)
    res["a2_hyp"] = a2_hypotheses(res["a2_q5q1"], p)
    res["a2_spearman"] = a2_spearman(p)
    res["a2_lookahead"] = lookahead(p)
    res["a2_coverage"] = coverage(p)
    print(f"A2 完成 {time.time() - t0:.0f} 秒", flush=True)
    a = load(alldays_path)
    print(f"alldays 已实现 {len(a):,} 张", flush=True)
    res["a4_cross"] = a4_cross(a)
    res["a4_bins"] = a4_bins(a)
    res["a4_events"], res["a4_paired"] = a4_paired(a)
    print(f"A4 完成 {time.time() - t0:.0f} 秒", flush=True)
    res["a5_tenor"] = a5_tenor(p)
    res["a5_names"] = a5_names(p)
    res["quotes"] = prior_quotes()
    res["_n"] = {"panel_realised_pooled": int(len(p)), "alldays_realised_pooled": int(len(a)),
                 "panel_quarters": int(p.q.nunique()), "alldays_quarters": int(a.q.nunique())}
    return res


FILES = {"a1_cells": "a1_cells.csv", "a1_family": "a1_family.csv", "a1_names": "a1_names.csv", "a1_tercile": "a1_tercile.csv",
         "a2_quint": "a2_quintiles.csv", "a2_q5q1": "a2_q5q1.csv", "a2_hyp": "a2_hypotheses.csv", "a2_spearman": "a2_spearman.csv",
         "a2_lookahead": "a2_lookahead.csv", "a2_coverage": "a2_coverage.csv",
         "a4_cross": "a4_cross.csv", "a4_bins": "a4_bins.csv", "a4_events": "a4_paired_events.csv", "a4_paired": "a4_paired.csv",
         "a5_tenor": "a5_tenor.csv", "a5_names": "a5_names.csv"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=None, help="调试输出目录（缺省写 research/cc14/rich/study）")
    a = ap.parse_args()
    out = Path(a.out_dir) if a.out_dir else OUT
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    res = run(rp.PANEL, rp.ALLDAYS, out)
    for k, fn in FILES.items():
        res[k].to_csv(out / fn, index=False)
    code = [Path(__file__).resolve(), Path(rp.__file__).resolve(), Path(sg.__file__).resolve()]
    manifest = {
        "script": rel(Path(__file__)), "spec": "research/cc14/rich/SPEC.md v0.3 §1 §4 A1 A2 A4 A5、§6",
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "inputs_sha256": {rel(x): sha256(x) for x in [rp.PANEL, rp.ALLDAYS, rp.COLS, SPEC, RF, TTRIM]},
        "code_sha256": {rel(x): sha256(x) for x in code},
        "parameters": {"n_boot": N_BOOT, "seed": SEED, "min_blocks": MIN_BLOCKS, "min_ne_period": MIN_NE,
                       "min_events": MIN_EVENTS, "min_ne_name": MIN_NE_NAME, "alpha": ALPHA, "ci_q": list(CI_Q),
                       "min_units_spearman": MIN_UNITS, "n_quint": N_QUINT, "min_ne_cell_sens": MIN_NE_CELL,
                       "near_band": list(NEAR_BAND), "b_high": B_HIGH, "seed_high": SEED_HIGH, "z_mc": Z_MC, "r_mc": R_MC, "name_rule_scopes": NAME_RULE_SCOPES, "seeds_sens": SEEDS_SENS, "x_days": list(X_DAYS), "y_days": list(Y_DAYS),
                       "pair_dte": list(PAIR_DTE), "scopes": SCOPES, "otm_bins": OTM, "dte_bins": DTE,
                       "hypotheses": [{"id": h[1], "signal": h[0], "label": h[2], "restrict": h[3]} for h in HYPS],
                       "explore": [e[0] for e in EXPLORE], "a4_bins": BINS_A4},
        "counts": res["_n"],
        "deviations": DEVIATIONS,
        "outputs": {},
    }
    write_study(res, manifest, out)
    manifest["runtime_sec"] = round(time.time() - t0, 1)
    for fn in list(FILES.values()) + ["STUDY.md"]:
        manifest["outputs"][rel(out / fn)] = sha256(out / fn)
    (out / "run_manifest_study.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"完成，{time.time() - t0:.0f} 秒")


if __name__ == "__main__":
    main()
