"""cc14-rich A6 择时规则与 T3 决策矩阵（规格 research/cc14/rich/SPEC.md v0.3 §4 A6；评审 R3、PR1），并写 MODEL.md。

A6
  对 x ∈ {5, 10, 15, 20}%：每个周首决策日选一张合约：DTE 25–52 中最接近 35 天（并列取较短）的到期里，
  K/S_t − 1 最接近 x 且 |K/S_t − 1 − x| ≤ 2.5% 的行权价（并列取较低 K），且满足 §2 过滤（panel 行即已满足）。
  规则组与无条件组共用这张选约表。
  规则组：该合约的 A3 样本外预测 T1_bid > 0，且位于本股截至 t（不含 t）同一 x 的样本外预测历史（≥ 26 个）前 30%
  （历史中严格小于当前值的比例 ≥ 70%）时卖；否则顺延到下一个周首戳。
  两组都逐名、非重叠：下一笔在上一笔 e_session 之后的首个周首戳；起点 = 规则首次可评估的周首戳（历史 ≥ 26 且当期有预测），
  相位 k = 0…4 从起点后第 k 个周首戳开始。统计只用已实现的交易。
  主比较：规则组 − 无条件组的 T1_vol（bid 与 mid）与年化 T3（ΣT3/Σ(DTE/365)），名字配对、名字等权，
  季度块自助，五个相位的统计量取平均；T4、胜率为辅。触发率 = 规则组笔数 ÷ 不限季度的无条件组笔数（相位平均），
  < 10% 或规则组开仓 < 30 笔（相位平均）标"样本不足"；"同期"行（无条件组只留规则可触发季度）的触发率分母不变。
  主版本用本股模型（own）；合并模型（pooled，借用同业模型）版本作对照。

T3 决策矩阵
  panel 已实现候选，按（名字；合并、持仓组、对照组；另设 EW5 只为与 T 研究对照）× 期限档 × 虚值档 × 财报（全部 / 不跨 / 跨，
  跨 = 时点一致三态的"跨"或"不确定"）报 T3 均值（名字等权）与季度块自助 CI；CI 上限 < 0 记"LMT 显著"，下限 > 0 记"CC 显著"。
  查表（t3_lookup.csv）：名字格季度块 ≥ 8 用名字格，否则用合并组格。与 research/strategy/T_trim_rule_matrix.csv（T 研究 §4）逐格对照。
  §2（R7）：另设"持仓组去掉 INTC""仅 FORM ENTG"两级（探索，不进检验族；后者有名字不同（名字, 到期）< 60 时只列数字）。
  名字构成（t3_robust.csv）：组层面关键格去掉 INTC、去掉 FORM ENTG、去掉薄名字后的 T3 与 CI，"结论依赖薄名字"标记。

检验族与 Holm
  "LMT 显著""CC 显著"与 §6 按 B = 2000 的未校正 CI；Holm 一律用 md.B_HIGH 次自助重算的全族原始 p，
  Holm p 取精确二项蒙特卡罗区间（study.holm_mc），整体 < 0.05 通过、整体 ≥ 0.05 不通过、跨过记"近阈值"。

输出
  data/cc14/rich/models/a6_selection.parquet、a6_trades.parquet
  research/cc14/rich/model/a6_summary.csv、a6_phases.csv、a6_by_name.csv、t3_matrix.csv、t3_robust.csv、t3_lookup.csv、t3_vs_T_trim.csv、
  MODEL.md、run_manifest_rule.json
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common  # noqa: E402
from cc14.rich import model as md  # noqa: E402
from cc14.rich import panel as rp  # noqa: E402
from cc14.rich import study as st  # noqa: E402   只借用 Holm 的蒙特卡罗区间（holm_mc），不运行 study

OUT = md.OUT
OUT_DATA = md.OUT_DATA
SEL = OUT_DATA / "a6_selection.parquet"
TRADES = OUT_DATA / "a6_trades.parquet"
TRIM_MATRIX = ROOT / "research" / "strategy" / "T_trim_rule_matrix.csv"
TRIM_DOC = ROOT / "research" / "strategy" / "T_trim_execution.md"
SPEC = ROOT / "research" / "cc14" / "rich" / "SPEC.md"

XS = [0.05, 0.10, 0.15, 0.20]
X_TOL = 0.025
DTE_RANGE = (25, 52)
DTE_TARGET = 35
HIST_MIN = 26
TOP_SHARE = 0.30
PHASES = list(range(5))
MIN_TRIGGER = 0.10
MIN_RULE_TRADES = 30
EW5 = ["NVDA", "GOOGL", "MU", "INTC", "LITE"]
T14 = ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL", "MU", "HBM", "INTC", "NBIS", "LITE", "CBRS"]
EARN = {"全部": None, "不跨": False, "跨": True}
OTM_BINS = [b[2] for b in rp.sg.OTM_BINS]
DTE_BINS = [b[2] for b in rp.sg.DTE_BINS]
PERIODS = ["P1", "P2", "P3"]
TRIM_TENOR = {30: "21–35", 60: "36–52"}
TRIM_X = {0.08: "[5,10%)", 0.10: "[10,15%)", 0.15: "[15,25%)"}
TRIM_STRATUM = {"all": "全部", "ein=0": "不跨", "ein=1": "跨"}


# ================================================================== 用语（由数据决定）
def ci_phrase(lo, hi, unit: str = "") -> str:
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return f"季度块不足 {md.MIN_BLOCKS}，不报 CI"
    if lo > 0:
        return f"CI [{lo:+.2f}, {hi:+.2f}]{unit}，在 0 之上"
    if hi < 0:
        return f"CI [{lo:+.2f}, {hi:+.2f}]{unit}，在 0 之下"
    return f"CI [{lo:+.2f}, {hi:+.2f}]{unit}，含 0"


def ci_side(lo, hi) -> int:
    """+1：CI 在 0 之上；−1：在 0 之下；0：含 0 或无 CI。"""
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return 0
    return 1 if lo > 0 else (-1 if hi < 0 else 0)


def sign_phrase(x) -> str:
    if not np.isfinite(x):
        return "无值"
    return "大于 0" if x > 0 else ("小于 0" if x < 0 else "等于 0")


def t3_flag(lo, hi) -> str:
    s = ci_side(lo, hi)
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "无 CI"
    return {1: "CC 显著", -1: "LMT 显著", 0: "≈"}[s]


def ranking_phrase(lo, hi) -> str:
    s = ci_side(lo, hi)
    if s > 0:
        return "样本外预测与实现值的格内秩相关为正，CI 不含 0"
    if s < 0:
        return "样本外预测与实现值的格内秩相关为负，CI 不含 0"
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "季度块不足，无法判断秩相关"
    return "样本外预测与实现值的格内秩相关 CI 含 0，不能认为预测能排序"


NOLA_KEY = "去掉前视特征重估 · 全部评估行"


def ranking_verdict(lo, hi, la: pd.DataFrame | None) -> str:
    """排序结论：原模型 mid 目标的 CI 与“去掉用实际公布日的特征后重估”的 CI 一起判定。

    la：该模型 a3_lookahead 行，按 variant 索引。只有两者同侧不含 0，才作为排序证据；
    原模型不含 0 而重估含 0 时，写明排序证据不能与前视分开。"""
    base = ranking_phrase(lo, hi)
    if la is None or NOLA_KEY not in la.index:
        return base + "（缺少去掉前视特征的重估，未作前视检查）"
    c = la.loc[NOLA_KEY]
    s0, s1 = ci_side(lo, hi), ci_side(c.rho_ci_lo, c.rho_ci_hi)
    nola = f"去掉用实际公布日的特征后重估 {f2(c.rho_mid, 3)}（{ci_phrase(c.rho_ci_lo, c.rho_ci_hi)}）"
    if s0 != 0 and s1 == s0:
        return base + f"；{nola}，方向不变，可作为排序证据"
    if s0 != 0:
        return base + f"；但{nola}，排序证据不能与前视分开，不作为排序证据"
    if s1 != 0:
        return base + f"；{nola}，这是事后改设定的变体，只作探索，不作为预先设定模型的排序证据"
    return base + f"；{nola}"


def r2_phrase(r2) -> str:
    if not np.isfinite(r2):
        return "无 R²"
    if r2 > 0:
        return f"OOS R² {r2:+.4f}：加权平方误差小于训练集均值基准"
    return f"OOS R² {r2:+.4f}：加权平方误差不小于训练集均值基准"


def diff_phrase(est, lo, hi, what: str, unit: str, insufficient: bool = False) -> str:
    s = ci_side(lo, hi)
    if not np.isfinite(est):
        return f"{what}无值"
    base = f"{what} {est:+.2f}{unit}（{ci_phrase(lo, hi)}）"
    if insufficient:
        return base + "，样本不足，不作判断"
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return base + "，不作判断"
    if s > 0:
        return base + "，规则组更高且 CI 不含 0"
    if s < 0:
        return base + "，规则组更低且 CI 不含 0"
    return base + "，没有可靠差别"


def sample_flag(trigger_rate, n_rule) -> str:
    if not np.isfinite(trigger_rate) or trigger_rate < MIN_TRIGGER or n_rule < MIN_RULE_TRADES:
        return "样本不足"
    return ""


def cc_wording_ok(flag: str, period_means: list, hold_mean) -> bool:
    """§6：写"卖 call 比挂单更划算"须 T3 CI 在 0 之上、三段中至少两段为正、持仓组同格为正。"""
    npos = sum(1 for v in period_means if np.isfinite(v) and v > 0)
    return flag == "CC 显著" and npos >= 2 and np.isfinite(hold_mean) and hold_mean > 0


def years_str(years) -> str:
    ys = sorted({int(y) for y in years})
    if not ys:
        return "无"
    if ys == list(range(ys[0], ys[-1] + 1)) and len(ys) > 2:
        return f"{ys[0]}–{ys[-1]} 年"
    return "、".join(str(y) for y in ys) + " 年"


def period_phrase(rule_years, uncond_years) -> str:
    """规则组与无条件组已实现交易所在年份是否相同（全期差值是否混有时期差别）。"""
    r, u = {int(y) for y in rule_years}, {int(y) for y in uncond_years}
    if not r:
        return "规则组没有已实现交易"
    if r == u:
        return f"两组的已实现交易位于相同年份（{years_str(r)}）"
    return (f"规则组已实现交易全部位于 {years_str(r)}，无条件组位于 {years_str(u)}；"
            "全期差值因此混有时期差别，应以同期比较为准")


def bid_rank_phrase(rho, base, dlo, dhi) -> str:
    """bid 目标的秩相关与"只用 −半价差"基准之差：只有差的 CI 在 0 之上，才说 ŷ 在半价差之外有排序信息。"""
    if not (np.isfinite(rho) and np.isfinite(base)):
        return "bid 目标无值"
    head = f"bid 目标 {rho:+.3f}，只用 −半价差 作预测的基准 {base:+.3f}，差 {rho - base:+.3f}（{ci_phrase(dlo, dhi)}）"
    s = ci_side(dlo, dhi)
    if s > 0:
        return head + "，高于基准，ŷ 在半价差之外有排序信息"
    if s < 0:
        return head + "，低于基准（无信息的 ŷ 也会稀释 −半价差 的秩相关，这不说明预测有害，也不是排序证据）"
    return head + "，与基准没有可靠差别，bid 目标的秩相关不能作为排序能力的证据"


def gate_phrase(g: pd.DataFrame, share_col: str) -> str:
    """g：某模型按年的 intercept、yhat_sd、hs_vol_median 与预测 T1_bid > 0 的占比列 share_col。"""
    g = g.dropna(subset=["intercept", share_col])
    if g.empty:
        return "无数据"
    pos, neg = g[g.intercept > 0], g[g.intercept <= 0]

    def rng(v):
        a, b = pct0(v.min()), pct0(v.max())
        return a if a == b else f"{a}–{b}"
    parts = [f"截距为正的年份：{years_str(pos.Y)}" + (f"（预测 T1_bid > 0 的占比 {rng(pos[share_col])}）" if len(pos) else ""),
             f"截距不为正的年份：{years_str(neg.Y)}" + (f"（占比 {rng(neg[share_col])}）" if len(neg) else "")]
    txt = "；".join(parts) + "。"
    if len(pos) and len(neg) and neg[share_col].max() < pos[share_col].min():
        txt += "占比高低与截距正负一一对应"
    elif len(pos) == 0:
        txt += "每个打分年的截距都不为正"
    else:
        txt += "占比高低与截距正负并不一一对应"
    sd, hs = float(np.nanmedian(g.yhat_sd)), float(np.nanmedian(g.hs_vol_median))
    txt += f"；年内 ŷ 标准差（各年取中位数）{sd:.2f} 个波动率点，半价差中位数（各年取中位数）{hs:.2f} 个波动率点"
    gate = (len(pos) == 0 or (len(neg) and neg[share_col].max() < pos[share_col].min())) and sd < hs
    if gate:
        txt += ("。多数年份年内预测的离散小于半价差，“预测 T1_bid > 0”主要由截距（≈ 训练期加权平均 T1_mid_vol）决定，"
                "是按年份的水平闸门，不是年内相对贵贱的信号")
    else:
        txt += "。“预测 T1_bid > 0”不能只由截距解释"
    return txt


def holm(p: np.ndarray, alpha: float = 0.05) -> np.ndarray:
    """Holm 逐步校正：返回各检验是否拒绝。"""
    p = np.asarray(p, float)
    rej = np.zeros(len(p), bool)
    order = np.argsort(p)
    m = len(p)
    for i, k in enumerate(order):
        if p[k] <= alpha / (m - i):
            rej[k] = True
        else:
            break
    return rej


def two_sided_p(p_le0) -> np.ndarray:
    p = np.asarray(p_le0, float)
    return np.minimum(1.0, 2 * np.minimum(p, 1 - p))


HOLM_OK, HOLM_NEAR, HOLM_NO = "满足", "近阈值", "不满足"
HOLM_COLS = ["p_two_hiB", "p_holm", "p_holm_lo", "p_holm_hi", "holm_status", "holm_dir"]


def holm_hib(p_le0_hi) -> pd.DataFrame:
    """一族的 Holm 判定（原始单侧 p_le0 来自 md.B_HIGH 次自助）。双侧 p = 2·min(p, 1 − p)；NaN 不计入族。
    Holm p 的区间：全族原始 p 同时取精确二项区间的下限 / 上限各做一次 Holm（study.holm_mc）。
    判定：区间整体 < ALPHA“满足”，整体 ≥ ALPHA“不满足”，跨过 ALPHA“近阈值”。holm_dir：+1 在 0 之上，−1 在 0 之下。"""
    q = np.asarray(p_le0_hi, float)
    p2 = np.where(np.isfinite(q), two_sided_p(np.where(np.isfinite(q), q, 0.5)), np.nan)
    out = pd.DataFrame({"p_two_hiB": p2, "p_holm": np.nan, "p_holm_lo": np.nan, "p_holm_hi": np.nan,
                        "holm_status": "", "holm_dir": np.where(q < 0.5, 1, np.where(q > 0.5, -1, 0))})
    ok = np.isfinite(p2)
    if ok.any():
        adj, lo, hi = st.holm_mc(p2[ok], 2.0 / md.B_HIGH, md.B_HIGH, two_sided=True)
        out.loc[ok, "p_holm"], out.loc[ok, "p_holm_lo"], out.loc[ok, "p_holm_hi"] = adj, lo, hi
        out.loc[ok, "holm_status"] = np.where(hi < st.ALPHA, HOLM_OK, np.where(lo >= st.ALPHA, HOLM_NO, HOLM_NEAR))
    return out


def holm_iv(r) -> str:
    if r.p_holm_lo < 5e-5:
        return f"Holm p ≤ {r.p_holm_hi:.4f}"
    return f"Holm p {r.p_holm_lo:.4f}–{r.p_holm_hi:.4f}"


def family_line(label: str, lo, hi, correction: str, holm_df: pd.DataFrame | None = None, labels=None,
                max_list: int = 10) -> str:
    """一族检验：只计有有限 CI 的检验；报每侧 CI 不含 0 的个数、原假设下每侧预期个数（2.5%）与校正方法。
    holm_df（holm_hib 的输出，与 lo/hi 同序）给出时另报 Holm：满足且在 0 之上 / 之下的个数，近阈值的单独列出不计入。
    labels 给出且个数 ≤ max_list 时列出名称。"""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    ok = np.isfinite(lo) & np.isfinite(hi)
    n = int(ok.sum())
    npos, nneg = int((lo[ok] > 0).sum()), int((hi[ok] < 0).sum())
    txt = (f"{label}：有 CI 的检验 {n} 个（另有 {int((~ok).sum())} 个无 CI 不计），CI 在 0 之上 {npos} 个、在 0 之下 {nneg} 个；"
           f"原假设下每侧预期约 {0.025 * n:.1f} 个；{correction}")
    if holm_df is not None and n:
        h = holm_df.reset_index(drop=True)
        lab = list(labels) if labels is not None else [""] * len(h)
        stt, dr = h.holm_status.to_numpy(), h.holm_dir.to_numpy()

        def lst(mask):
            ix = np.flatnonzero(mask)
            if labels is None or not len(ix) or len(ix) > max_list:
                return ""
            return "：" + "；".join(f"{lab[i]}（{holm_iv(h.iloc[i])}）" for i in ix)
        up, dn, near = ok & (stt == HOLM_OK) & (dr > 0), ok & (stt == HOLM_OK) & (dr < 0), ok & (stt == HOLM_NEAR)
        txt += (f"；另作 Holm 校正（双侧 p = 2·min(p, 1 − p)；原始 p 以 {md.B_HIGH:,} 次自助重算，Holm p 取精确二项蒙特卡罗区间，"
                f"区间整体 < {st.ALPHA} 才算通过）：仍在 0 之上 {int(up.sum())} 个{lst(up)}；在 0 之下 {int(dn.sum())} 个{lst(dn)}")
        txt += (f"；区间跨过 {st.ALPHA} 的近阈值 {int(near.sum())} 个，不计入上述个数{lst(near)}" if near.any()
                else "；没有近阈值的检验")
    return txt + "。"


def bid_family_note(bid: pd.DataFrame) -> str:
    """bid 目标的秩相关行不计入排序检验族：预测与实现值共用 −半价差 项，原假设下不以 0 为中心。"""
    def fin(lo, hi):
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        return lo, hi, np.isfinite(lo) & np.isfinite(hi)
    lo, hi, ok = fin(bid.ci_lo, bid.ci_hi)
    blo, bhi, bok = fin(bid.hs_base_ci_lo, bid.hs_base_ci_hi)
    dlo, dhi, dok = fin(bid.minus_base_ci_lo, bid.minus_base_ci_hi)
    n_base_up = int((blo[bok] > 0).sum())
    base = (f"只用 −半价差 作预测的基准有 CI 的 {int(bok.sum())} 行中 {n_base_up} 行 CI 在 0 之上，−半价差 本身就带来正的秩相关"
            if n_base_up else f"只用 −半价差 作预测的基准有 CI 的 {int(bok.sum())} 行都不在 0 之上，但原假设仍不以 0 为中心")
    return (f"bid 目标 {len(bid)} 行不计入排序检验：预测（ŷ − 半价差）与实现值（y − 半价差）共用 −半价差 项，原假设下秩相关不以 0 为中心"
            f"（{base}）；bid 行 CI 在 0 之上的 {int((lo[ok] > 0).sum())} 行、在 0 之下的 {int((hi[ok] < 0).sum())} 行都不作为排序证据。"
            f"bid 行与基准之差（单侧旁证，不计入族；无信息的 ŷ 会使差偏负）：有 CI 的 {int(dok.sum())} 个，在 0 之上 "
            f"{int((dlo[dok] > 0).sum())} 个、在 0 之下 {int((dhi[dok] < 0).sum())} 个。")


def main_scope_mask(df: pd.DataFrame) -> np.ndarray:
    """检验族只计合并、持仓组、对照组（§2 R7 的两个版本只作探索）；没有 scope 列的表视为全部计入。"""
    if "in_family" in df:
        return df.in_family.astype(bool).to_numpy()
    if "scope" in df:
        return df.scope.isin(md.MAIN_SCOPES).to_numpy()
    return np.ones(len(df), bool)


def row_label(r) -> str:
    return f"{md.MODELS[r.model]['label']} · {r.subset} · {r.scope}"


def a3_family_text(sp: pd.DataFrame, qd: pd.DataFrame) -> str:
    """A3 检验族：秩相关只计合并、持仓组、对照组的 mid 行（原假设为 0），bid 行单列说明；Q5 − Q1 另为一族。
    Holm 用 B_HIGH 次重算的 p（p_le0_hiB 列）；没有该列时不报 Holm。"""
    fam = main_scope_mask(sp) & (sp.target == "mid").to_numpy()
    mid = sp[fam]
    bid = sp[sp.target == "bid"]
    if "scope" in sp:
        bid = bid[bid.scope.isin(md.MAIN_SCOPES)]
    hd = holm_hib(mid.p_le0_hiB) if "p_le0_hiB" in mid else None
    labels = [row_label(r) for r in mid.itertuples()] if {"model", "subset", "scope"} <= set(mid.columns) else None
    n_sub = int(((sp.target == "mid").to_numpy() & ~fam).sum())
    qf = qd[main_scope_mask(qd)]
    return (family_line(f"季度格内 Spearman，mid 目标（排序检验族，原假设为 0；两模型 × 子集 × 范围（合并、持仓组、对照组），共 {len(mid)} 行）",
                        mid.ci_lo, mid.ci_hi, "“为正”“为负”按未校正的 95% CI 描述（A3 为探索，§6 不据此用“贵”字）", hd, labels)
            + (f"§2（R7）的持仓组两个版本另有 mid 行 {n_sub} 行，只作探索，不计入。" if n_sub else "")
            + bid_family_note(bid)
            + family_line("Q5 − Q1（两模型 × 子集 × 范围（同上三组）× 4 个量）", qf.ci_lo, qf.ci_hi, "未校正（探索）"))


# ================================================================== T3：给基金经理的摘要（组层面）
USER_DTE = (25, 52)   # §5：DTE 25–52 用 A3 打分并下判断（用户期限 1–2 个月）


def bin_range(dte_bin: str) -> tuple[int, int]:
    a, b = str(dte_bin).replace("-", "–").split("–")
    return int(a), int(b)


def tenor_fit(dte_bin: str) -> str:
    """期限档与 §5 下判断的 DTE 25–52 的关系。"""
    lo, hi = bin_range(dte_bin)
    if lo >= USER_DTE[0] and hi <= USER_DTE[1]:
        return f"在 DTE {USER_DTE[0]}–{USER_DTE[1]} 之内"
    if hi < USER_DTE[0]:
        return f"短于 DTE {USER_DTE[0]}，不在用户 1–2 个月的期限内"
    if lo > USER_DTE[1]:
        return f"长于 DTE {USER_DTE[1]}"
    return f"只有一部分在 DTE {USER_DTE[0]}–{USER_DTE[1]} 之内"


def cell_desc(r) -> str:
    return f"{r.level} {r.dte_bin} 天、虚值 {r.otm_bin}、{r.earn}财报"


def cell_num(r) -> str:
    return f"T3 {pct(r.T3_mean)}［{pct(r.ci_lo)}, {pct(r.ci_hi)}］"


def count_phrase(n: int, what: str) -> str:
    if n == 0:
        return f"没有格{what}"
    if n == 1:
        return f"只有 1 格{what}"
    return f"有 {n} 格{what}"


SIDE_WORD = {1: "在 0 之上", -1: "在 0 之下", 0: "含 0"}


def var_num(mean, lo, hi) -> str:
    """变体的 T3 与 CI 方向（由数据决定）。"""
    if not np.isfinite(mean):
        return "无样本"
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return f"{pct(mean)}（季度块不足 {md.MIN_BLOCKS}，不报 CI）"
    return f"{pct(mean)}［{pct(lo)}, {pct(hi)}］（{SIDE_WORD[ci_side(lo, hi)]}）"


def rob_of(rob: pd.DataFrame | None, r):
    if rob is None or rob.empty:
        return None
    x = rob[(rob.level == r.level) & (rob.dte_bin == r.dte_bin) & (rob.otm_bin == r.otm_bin) & (rob.earn == r.earn)]
    return None if x.empty else x.iloc[0]


def variant_word(q, key: str, absent: str) -> str:
    if q is None or not bool(q.get(f"{key}_applies", False)):
        return absent
    return var_num(q.get(f"{key}_mean"), q.get(f"{key}_lo"), q.get(f"{key}_hi"))


def variant_holm_phrase(q, key: str, label: str) -> str:
    """Holm 通过（或近阈值）的格去掉某些名字后，替换进一族重做 Holm 的结果（由数据决定）。"""
    if q is None or not bool(q.get(f"{key}_applies", False)):
        return ""
    lo, hi = q.get(f"{key}_lo"), q.get(f"{key}_hi")
    head = f"{label}{' 后' if label[-1].isascii() else '后'} {var_num(q.get(f'{key}_mean'), lo, hi)}"
    stt = q.get(f"{key}_holm_status", "")
    if ci_side(lo, hi) == 0:
        why = "CI 含 0" if (np.isfinite(lo) and np.isfinite(hi)) else "不报 CI"
        return head + f"，{why}，在 Holm 下不成立"
    if stt == HOLM_OK:
        return head + "，替换进组层面一族重做 Holm 仍通过"
    if stt == HOLM_NEAR:
        return head + "，替换进组层面一族重做 Holm 近阈值"
    return head + "，CI 不含 0，但替换进组层面一族重做 Holm 不通过"


def thin_list(q) -> str:
    v = q.get("thin_names", "") if q is not None else ""
    return str(v).replace(" ", "、") if isinstance(v, str) else ""


def same_drop(q, a: str, b: str) -> bool:
    """两个变体去掉的名字相同（例如薄名字正是 FORM、ENTG）时只报一次。"""
    return (q is not None and bool(q.get(f"{a}_applies", False)) and bool(q.get(f"{b}_applies", False))
            and str(q.get(f"{a}_dropped", "")) == str(q.get(f"{b}_dropped", "")))


def variant_fails(q, key: str) -> bool:
    return q is not None and bool(q.get(f"{key}_applies", False)) and q.get(f"{key}_holm_status", "") != HOLM_OK


def thin_phrase(q) -> str:
    """一格的薄名字与“结论依赖薄名字”判定（由数据决定）。"""
    if q is None:
        return ""
    if not int(q.n_thin):
        return f"没有薄名字（全期不同（名字, 到期）< {md.MIN_NE_NAME} 或格内到期 < {md.THIN_CELL_EXP} 的名字）"
    txt = (f"薄名字（全期不同（名字, 到期）< {md.MIN_NE_NAME} 或格内到期 < {md.THIN_CELL_EXP}）{int(q.n_thin)} 只，"
           f"名字等权下合占 {int(q.n_thin)}/{int(q.n_names)} 的权重：{q.thin_detail}；去掉后 {variant_word(q, 'ex_thin', '无样本')}")
    return txt + ("，CI 结论依赖薄名字" if bool(q.depends_thin) else "，CI 结论不依赖薄名字")


def cell_robust_line(r, q) -> str:
    return (f"{cell_desc(r)}（{cell_num(r)}）：去掉 INTC {variant_word(q, 'ex_intc', '不适用（本格没有 INTC）')}；"
            f"去掉 FORM ENTG {variant_word(q, 'ex_fe', '不适用（本格没有 FORM、ENTG）')}；{thin_phrase(q)}")


def holm_cell_phrase(r, q) -> str:
    """Holm 通过的 §6 格：规模、期限，以及去掉 FORM ENTG、去掉薄名字后是否仍成立。"""
    txt = (f"{cell_desc(r)}（{int(r.n_names)} 只，{int(r.n):,} 张，{int(r.n_name_expiry)} 个不同（名字, 到期）；"
           f"{holm_iv(r)}；{tenor_fit(r.dte_bin)}）")
    same = same_drop(q, "ex_fe", "ex_thin")
    parts = [x for x in (variant_holm_phrase(q, "ex_fe", "去掉 FORM ENTG" + ("（也就是本格全部薄名字）" if same else "")),
                         "" if same else variant_holm_phrase(q, "ex_thin", "去掉薄名字")) if x]
    if parts:
        txt += "。" + "；".join(parts)
    fails = [lab for key, lab in (("ex_fe", "FORM、ENTG"),
                                  ("ex_thin", f"薄名字（{thin_list(q)}）"))
             if variant_fails(q, key) and not (key == "ex_thin" and same)]
    if fails:
        txt += f"。这一格的 Holm 结论依赖 {'与'.join(fails)}，去掉后不成立，不能作为结论"
    elif parts:
        txt += "。去掉这些名字后仍通过 Holm"
    return txt


def holm_fragile(mtx: pd.DataFrame, rob: pd.DataFrame | None) -> tuple[int, int]:
    """组层面满足 §6 且 Holm 通过的格数，以及其中去掉 FORM ENTG 或薄名字后不再通过的格数。"""
    grp = mtx[(mtx.kind == "组") & (mtx.earn != "全部") & mtx.cc_wording_ok.astype(bool) & (mtx.holm_status == HOLM_OK)]
    frag = sum(1 for r in grp.itertuples() if variant_fails(rob_of(rob, r), "ex_fe") or variant_fails(rob_of(rob, r), "ex_thin"))
    return len(grp), frag


def t3_pm_lines(mtx: pd.DataFrame, gate_own: pd.DataFrame | None = None, rob: pd.DataFrame | None = None) -> list[str]:
    """组层面 T3 决策矩阵的白话摘要（全部由数据决定）。rob：t3_robust 的输出（名字构成与 R7 版本）。"""
    grp = mtx[(mtx.kind == "组") & (mtx.earn != "全部")]
    hs = grp.holm_status if "holm_status" in grp else np.where(grp.holm_sig.astype(bool), HOLM_OK, HOLM_NO)
    grp = grp.assign(holm_status=hs)
    ok = grp[grp.cc_wording_ok.astype(bool)]
    ok_h = ok[ok.holm_status == HOLM_OK]
    ok_n = ok[ok.holm_status == HOLM_NEAR]
    lmt = grp[grp.flag == "LMT 显著"]
    lmt_h = lmt[lmt.holm_status == HOLM_OK]
    cc_other = grp[(grp.flag == "CC 显著") & ~grp.cc_wording_ok.astype(bool)]
    levels = list(dict.fromkeys(grp.level))
    per = len(grp) // max(len(levels), 1)
    L = [f"读法：T3 = 卖 call 与在同一 K 挂限价单两种做法到期时的财富差（每 1 元持仓，含方向暴露），为正表示卖 call 更好。"
         f"组层面共 {len(grp)} 格（{'、'.join(levels)}各 {per} 格：期限档 × 虚值档 × 跨/不跨财报）。格内均值名字等权："
         "一只名字在格内哪怕只有几个到期，也与其他名字同权。"]
    if len(ok):
        L.append(f"满足 §6“卖 call 比挂单更划算”全部条件（CI 在 0 之上、三段至少两段为正、持仓组同格为正）的 {len(ok)} 格："
                 + "；".join(f"{cell_desc(r)}，{cell_num(r)}" for r in ok.itertuples()) + "。")
    else:
        L.append("没有格满足 §6“卖 call 比挂单更划算”的全部条件。")
    if len(cc_other):
        L.append(f"另有 {len(cc_other)} 格 CI 在 0 之上但不满足 §6 的其他条件，不写“更划算”："
                 + "；".join(cell_desc(r) for r in cc_other.itertuples()) + "。")
    if rob is not None and len(ok):
        qs = [(r, rob_of(rob, r)) for r in ok.itertuples()]
        dep = [r for r, q in qs if q is not None and bool(q.depends_thin)]
        keep = [r for r, q in qs if not (q is not None and bool(q.depends_thin))]
        L.append(f"名字构成（§2 R7；逐格见 §4.1 与 `t3_robust.csv`）：满足 §6 的 {len(ok)} 格中，"
                 + (f"{len(dep)} 格的 CI 结论依赖薄名字（去掉后 CI 不再在 0 之上）：{'；'.join(cell_desc(r) for r in dep)}"
                    if dep else "没有格的 CI 结论依赖薄名字")
                 + (f"；去掉薄名字后 CI 仍在 0 之上的 {len(keep)} 格：{'；'.join(cell_desc(r) for r in keep)}" if keep else "") + "。")
        for r, q in qs:
            L.append("逐格：" + cell_robust_line(r, q) + "。")
    holm_txt = count_phrase(len(ok_h), "在 Holm 校正后仍在 0 之上")
    L.append(f"把 {len(grp)} 格当作同时检验（Holm 校正；原始 p 以 {md.B_HIGH:,} 次自助重算，Holm p 的蒙特卡罗区间整体 < {st.ALPHA} 才算通过）后，"
             f"满足 §6 的格中{holm_txt}"
             + ("：" + "；".join(holm_cell_phrase(r, rob_of(rob, r)) for r in ok_h.itertuples()) if len(ok_h) else "")
             + (f"。近阈值（区间跨过 {st.ALPHA}）{len(ok_n)} 格：" + "；".join(f"{cell_desc(r)}（{holm_iv(r)}）" for r in ok_n.itertuples())
                if len(ok_n) else "")
             + (f"。其余 {len(ok) - len(ok_h) - len(ok_n)} 格在多重检验下不能排除偶然" if len(ok) > len(ok_h) + len(ok_n) else "") + "。")
    if len(ok):
        fit = ok.dte_bin.map(tenor_fit)
        parts = [f"{int((fit == v).sum())} 格{v}" for v in dict.fromkeys(fit)]
        L.append(f"期限：用户的期限是 1–2 个月，§5 只对 DTE {USER_DTE[0]}–{USER_DTE[1]} 下判断；满足 §6 的格中，" + "，".join(parts) + "。")
    L.append(f"反方向：“LMT 显著”（挂限价单显著更好，§5(b) 据此输出“挂限价单”）的组层面格 {len(lmt)} 格"
             + ("：" + "；".join(f"{cell_desc(r)}，{cell_num(r)}" for r in lmt.itertuples()) if len(lmt) else "")
             + f"；其中{count_phrase(len(lmt_h), '在 Holm 校正后仍在 0 之下')}。")
    n_rest = len(grp) - len(grp[grp.flag.isin(["LMT 显著", "CC 显著"])])
    L.append(f"其余 {n_rest} 格 CI 含 0 或无 CI：卖 call 与挂限价单没有可靠差别。")
    if gate_own is not None and len(gate_own):
        g = gate_own.dropna(subset=["share_pred_bid_pos"])
        zero = g[g.share_pred_bid_pos <= 0].Y
        pos = g[g.share_pred_bid_pos > 0]
        txt = "T3 只对应三选一中的条件 (b)；卖 call 还须满足条件 (a)（本股模型预测 T1_bid > 0 且在本股前 30%）："
        if len(zero):
            txt += f"本股模型在 {years_str(zero)}的打分行中没有一张预测 T1_bid > 0"
            if len(pos):
                txt += f"，只有 {years_str(pos.Y)}有（占比 {pct0(pos.share_pred_bid_pos.min())}–{pct0(pos.share_pred_bid_pos.max())}）"
        else:
            txt += f"本股模型各打分年预测 T1_bid > 0 的占比 {pct0(g.share_pred_bid_pos.min())}–{pct0(g.share_pred_bid_pos.max())}"
        L.append(txt + "；逐年见 §3。")
    return L


def holm_cell_word(r) -> str:
    stt = getattr(r, "holm_status", "")
    if not stt:
        return "不在族内"
    return {HOLM_OK: "通过", HOLM_NEAR: "近阈值", HOLM_NO: "不通过"}[stt] + f"（{holm_iv(r)}）"


def t3_pm_table(mtx: pd.DataFrame, rob: pd.DataFrame | None = None) -> pd.DataFrame:
    x = robust_rows(mtx)
    qs = [rob_of(rob, r) for r in x.itertuples()]
    return pd.DataFrame({"组": x.level, "期限档": x.dte_bin, "虚值档": x.otm_bin, "财报": x.earn, "T3 均值": x.T3_mean.map(pct),
                         "95% CI": [f"[{pct(a)}, {pct(b)}]" for a, b in zip(x.ci_lo, x.ci_hi)], "判定": x.flag,
                         "三段 正/负": [f"{a}/{b}" for a, b in zip(x.n_periods_pos, x.n_periods_neg)],
                         "持仓组同格": x.hold_same_cell.map(pct), "满足 §6": x.cc_wording_ok.map({True: "是", False: "否"}),
                         "Holm 后": [holm_cell_word(r) for r in x.itertuples()],
                         "去掉 INTC": [variant_word(q, "ex_intc", "不适用") for q in qs],
                         "去掉 FORM ENTG": [variant_word(q, "ex_fe", "不适用") for q in qs],
                         "薄名字": [(thin_list(q) if q is not None and q.n_thin else "—") for q in qs],
                         "去掉薄名字": [variant_word(q, "ex_thin", "—") for q in qs],
                         "依赖薄名字": [("是" if q is not None and bool(q.depends_thin) else "否") for q in qs],
                         "张数": x.n, "名字": x.n_names, "不同（名字, 到期）": x.n_name_expiry, "季度块": x.n_blocks,
                         "与 DTE 25–52": x.dte_bin.map(tenor_fit)})


# ================================================================== A6：选约与序列
def select_contracts(panel: pd.DataFrame, x: float) -> pd.DataFrame:
    """每个（名字, 周首戳）一张：DTE 25–52 最接近 35（并列取短），再取 K/S−1 最接近 x（并列取低 K），|K/S−1−x| ≤ 2.5%。"""
    c = panel[(panel.dte >= DTE_RANGE[0]) & (panel.dte <= DTE_RANGE[1]) &
              ((panel.moneyness - x).abs() <= X_TOL + 1e-12)].copy()
    c["dd"] = (c.dte - DTE_TARGET).abs()
    c["dx"] = (c.moneyness - x).abs()
    c = c.sort_values(["ticker", "stamp", "dd", "dte", "dx", "strike"])
    s = c.drop_duplicates(["ticker", "stamp"], keep="first").drop(columns=["dd", "dx"])
    s["x"] = x
    return s.reset_index(drop=True)


def rule_flags(sel: pd.DataFrame, pred_col: str) -> pd.DataFrame:
    """逐名按 t 排序：历史 = 此前各周首戳所选合约的样本外预测（非缺失）；触发 = pred > 0、历史 ≥ 26、当前值高于历史的 70%。"""
    sel = sel.sort_values(["ticker", "t"]).copy()
    n_hist = np.zeros(len(sel), int)
    frac_below = np.full(len(sel), np.nan)
    for tk, idx in sel.groupby("ticker").indices.items():
        v = sel[pred_col].to_numpy(float)[idx]
        hist: list[float] = []
        for j, i in enumerate(idx):
            n_hist[i] = len(hist)
            if hist and np.isfinite(v[j]):
                h = np.asarray(hist)
                frac_below[i] = float((h < v[j]).mean())
            if np.isfinite(v[j]):
                hist.append(v[j])
    sel["pred"] = sel[pred_col]
    sel["n_hist"] = n_hist
    sel["frac_below"] = frac_below
    sel["evaluable"] = sel.pred.notna() & (sel.n_hist >= HIST_MIN)
    sel["trigger"] = sel.evaluable & (sel.pred > 0) & (sel.frac_below >= 1 - TOP_SHARE)
    return sel


def run_sequence(stamps: list, sel_by_t: dict, start: int, use_rule: bool) -> list:
    """非重叠：成交后跳到 e_session 之后的首个周首戳；未成交顺延一个戳。"""
    trades = []
    i, n = start, len(stamps)
    while i < n:
        t = stamps[i]
        row = sel_by_t.get(t)
        if row is not None and (not use_rule or bool(row["trigger"])):
            trades.append(row)
            es = row["e_session"]
            j = i + 1
            while j < n and stamps[j] <= es:
                j += 1
            i = j
        else:
            i += 1
    return trades


def build_trades(panel: pd.DataFrame, decision: pd.DataFrame, pred: pd.DataFrame, model: str,
                 names: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回（选约表，交易表）。交易表列 group ∈ {rule, uncond}、phase、x。"""
    pcol = f"yhat_bid_{model}"
    ok = "own_ok" if model == "own" else "pooled_ok"
    p = panel.merge(pred[["ticker", "stamp", "expiry", "strike", pcol, ok]], on=["ticker", "stamp", "expiry", "strike"],
                    how="left", validate="one_to_one")
    p[pcol] = p[pcol].where(p[ok].fillna(False).astype(bool))
    p = p[p.ticker.isin(names)]
    sels, trades = [], []
    for x in XS:
        sel = rule_flags(select_contracts(p, x), pcol)
        sel["model"] = model
        sels.append(sel)
        for tk in names:
            st = sorted(decision.loc[decision.ticker == tk, "t"])
            s_tk = sel[sel.ticker == tk]
            ev = s_tk[s_tk.evaluable]
            if ev.empty:
                continue
            s0 = st.index(ev.t.min())
            by_t = {r["t"]: r for r in s_tk.to_dict("records")}
            for k in PHASES:
                for grp, use in (("rule", True), ("uncond", False)):
                    for r in run_sequence(st, by_t, s0 + k, use):
                        trades.append({**r, "group": grp, "phase": k})
    tr = pd.DataFrame(trades)
    return pd.concat(sels, ignore_index=True), tr


PERIOD_ALL = "全期"
PERIOD_SAME = "同期（规则可触发季度）"


def trigger_quarters(sel: pd.DataFrame) -> set:
    """（x, 名字, 季度）：该名字、该 x 在这个季度至少有一个周首戳满足规则。同期比较只保留这些季度的交易。"""
    t = sel[sel.trigger.astype(bool)]
    return set(zip(t.x.round(4), t.ticker, md.quarter_label(t.t).values))


def restrict_same_period(tr: pd.DataFrame, tq: set) -> pd.DataFrame:
    q = md.quarter_label(tr.t).values
    keep = np.array([(round(float(x), 4), tk, qq) in tq for x, tk, qq in zip(tr.x, tr.ticker, q)], bool)
    return tr[keep]


def a6_by_year(tr: pd.DataFrame, model: str, scopes: dict[str, list[str]]) -> pd.DataFrame:
    """已实现交易按年份的笔数（相位平均）与有交易的季度数（五个相位合并）。"""
    tr = tr[tr.realised.astype(bool)]
    rows = []
    for x in XS:
        for scope, names in scopes.items():
            d = tr[(tr.x == x) & tr.ticker.isin(names)]
            for grp in ("rule", "uncond"):
                g = d[d.group == grp]
                for Y, gy in g.groupby(g.t.dt.year):
                    rows.append({"model": model, "x": x, "scope": scope, "group": grp, "year": int(Y),
                                 "n_trades_phase_mean": len(gy) / len(PHASES),
                                 "n_quarters": int(md.quarter_label(gy.t).nunique())})
    return pd.DataFrame(rows, columns=["model", "x", "scope", "group", "year", "n_trades_phase_mean", "n_quarters"])


def stamp_shares_by_year(sel: pd.DataFrame, model: str) -> pd.DataFrame:
    """可评估周首戳（合并范围，四个 x 合并）按年：预测 T1_bid > 0 的占比、满足规则的占比。"""
    e = sel[(sel.model == model) & sel.evaluable & sel.ticker.isin(md.POOL21)]
    g = e.groupby(e.t.dt.year)
    return pd.DataFrame({"model": model, "Y": g.size().index.astype(int), "n_evaluable_stamps": g.size().to_numpy(),
                         "a6_share_pred_pos": g.pred.apply(lambda v: float((v > 0).mean())).to_numpy(),
                         "a6_share_trigger": g.trigger.mean().to_numpy()})


def a6_stats(tr: pd.DataFrame, model: str, names_scope: dict[str, list[str]],
             period: str = PERIOD_ALL, uncond_ref: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """汇总（相位平均）与逐相位表。

    uncond_ref：触发率的分母所用的交易表（取其中不限季度的无条件组）；缺省为 tr 本身。"同期"比较中 tr 的无条件组
    只留规则可触发的季度，触发率仍须对不限季度的无条件组计算，否则分母被人为缩小（SPEC §4 A6 的 < 10% 规则）。"""
    tr = tr[tr.realised.astype(bool)].copy()
    ref = tr if uncond_ref is None else uncond_ref[uncond_ref.realised.astype(bool)]
    ref = ref[ref.group == "uncond"]
    tr["num_mid"] = tr.T1_mid / tr.S
    tr["num_bid"] = tr.T1_bid / tr.S
    tr["one"] = 1.0
    tr["dte_years"] = tr.dte / 365.0
    tr["win_t1"] = (tr.T1_bid > 0).astype(float)
    tr["win_t3"] = (tr.T3 > 0).astype(float)
    tr["quarter"] = md.quarter_label(tr.t).values
    summ, phases = [], []
    stats = [("T1_vol_bid", "num_bid", "vega_S"), ("T1_vol_mid", "num_mid", "vega_S"), ("T3_ann", "T3", "dte_years"),
             ("T3_mean", "T3", "one"), ("T4_mean", "T4", "one"), ("win_T1_bid", "win_t1", "one"), ("win_T3", "win_t3", "one")]
    for x in XS:
        for scope, names in names_scope.items():
            d = tr[(tr.x == x) & tr.ticker.isin(names)]
            if d.empty:
                continue
            nm = sorted(d.ticker.unique())
            boot = md.QBoot(d.quarter)
            rec = {"model": model, "period": period, "x": x, "scope": scope, "n_names": len(nm)}
            dr, du = d[d.group == "rule"], d[d.group == "uncond"]
            rec["rule_years"] = " ".join(str(y) for y in sorted(dr.t.dt.year.unique()))
            rec["uncond_years"] = " ".join(str(y) for y in sorted(du.t.dt.year.unique()))
            rec["n_rule_quarters"] = int(dr.quarter.nunique())
            rec["n_uncond_quarters"] = int(du.quarter.nunique())
            n_r = [int(((d.phase == k) & (d.group == "rule")).sum()) for k in PHASES]
            n_u = [int(((d.phase == k) & (d.group == "uncond")).sum()) for k in PHASES]
            dref = ref[(ref.x == x) & ref.ticker.isin(names)]
            n_ref = [int((dref.phase == k).sum()) for k in PHASES]
            rec["n_rule_mean"] = float(np.mean(n_r))
            rec["n_uncond_mean"] = float(np.mean(n_u))
            rec["n_uncond_ref_mean"] = float(np.mean(n_ref))
            rec["trigger_rate"] = float(np.mean([a / b if b else np.nan for a, b in zip(n_r, n_ref)]))
            rec["flag"] = sample_flag(rec["trigger_rate"], rec["n_rule_mean"])
            rec["n_names_with_rule"] = int(d[d.group == "rule"].ticker.nunique())
            for sname, num, den in stats:
                pts_r, pts_u, pts_d, reps_d = [], [], [], []
                for k in PHASES:
                    a = d[(d.phase == k) & (d.group == "rule")]
                    b = d[(d.phase == k) & (d.group == "uncond")]
                    pa, qa, ba, ca = boot.sums(a, num, den, nm)
                    pb, qb, bb, cb = boot.sums(b, num, den, nm)
                    ra, rb_ = md._ratio(pa, qa), md._ratio(pb, qb)
                    pts_r.append(md._nanmean(ra))
                    pts_u.append(md._nanmean(rb_))
                    pts_d.append(md._nanmean(ra - rb_))
                    reps_d.append(md._nanmean(md._ratio(ba, ca) - md._ratio(bb, cb), axis=1))
                    phases.append({"model": model, "period": period, "x": x, "scope": scope, "phase": k, "stat": sname,
                                   "rule": float(md._nanmean(ra)), "uncond": float(md._nanmean(rb_)),
                                   "diff": float(md._nanmean(ra - rb_)), "n_rule": int(len(a)), "n_uncond": int(len(b))})
                reps = md._nanmean(np.vstack(reps_d).T, axis=1)
                s = md.summarize(float(np.nanmean(pts_d)) if np.isfinite(pts_d).any() else np.nan, reps,
                                 md.pair_blocks(dr, du))
                rec[f"{sname}_rule"] = float(np.nanmean(pts_r)) if np.isfinite(pts_r).any() else np.nan
                rec[f"{sname}_uncond"] = float(np.nanmean(pts_u)) if np.isfinite(pts_u).any() else np.nan
                rec[f"{sname}_diff"] = s["est"]
                rec[f"{sname}_diff_lo"] = s["ci_lo"]
                rec[f"{sname}_diff_hi"] = s["ci_hi"]
                rec[f"{sname}_diff_p_le0"] = s["p_le0"]
                rec["n_blocks"] = s["n_blocks"]
            summ.append(rec)
    return pd.DataFrame(summ), pd.DataFrame(phases)


def stamp_shares(sel: pd.DataFrame, model: str, scopes: dict[str, list[str]]) -> pd.DataFrame:
    """可评估的周首戳（历史 ≥ 26 且有预测）中：预测 T1_bid > 0 的占比、满足规则的占比。"""
    rows = []
    for x in XS:
        for scope, names in scopes.items():
            e = sel[(sel.model == model) & (sel.x == x) & sel.ticker.isin(names) & sel.evaluable]
            rows.append({"model": model, "x": x, "scope": scope, "n_evaluable_stamps": int(len(e)),
                         "share_pred_pos": float((e.pred > 0).mean()) if len(e) else np.nan,
                         "share_trigger": float(e.trigger.mean()) if len(e) else np.nan})
    return pd.DataFrame(rows)


# ================================================================== T3 决策矩阵
_BOOTS: dict = {}


def _boot(quarters) -> md.QBoot:
    key = tuple(sorted(set(quarters)))
    if key not in _BOOTS:
        _BOOTS[key] = md.QBoot(key)
    return _BOOTS[key]


_HIB: dict = {}


def _boot_hi(quarters) -> md.QBoot:
    """B_HIGH 次的季度整块自助（种子 SEED_HIGH）。每个矩阵约 20 MB，只留最近 8 个。"""
    key = tuple(sorted(set(quarters)))
    if key not in _HIB:
        if len(_HIB) >= 8:
            _HIB.pop(next(iter(_HIB)))
        _HIB[key] = md.QBoot(key, B=md.B_HIGH, seed=md.SEED_HIGH)
    return _HIB[key]


def t3_stat(g: pd.DataFrame, hi_b: bool = False) -> dict:
    """一格（或其变体）的名字等权 T3 均值与季度块自助（B = md.B）；hi_b 时另给 B_HIGH 次的 p_le0。"""
    if g.empty:
        return {"est": np.nan, "ci_lo": np.nan, "ci_hi": np.nan, "p_le0": np.nan, "n_blocks": 0, "n_names": 0,
                "p_le0_hiB": np.nan}
    nm = sorted(g.ticker.unique())
    s = md.ew_ratio(_boot(g.quarter), g, "T3", "one", nm)
    s["n_names"] = len(nm)
    s["p_le0_hiB"] = md.ew_ratio(_boot_hi(g.quarter), g, "T3", "one", nm)["p_le0"] if hi_b else np.nan
    return s


def t3_data(panel: pd.DataFrame) -> pd.DataFrame:
    d = panel[panel.realised.astype(bool)].copy()
    d["one"] = 1.0
    d["dte_years"] = d.dte / 365.0
    d["quarter"] = md.quarter_label(d.t).values
    d["cross"] = d.G7_cross_eff_asof.astype(bool)
    return d


def name_expiry_counts(panel: pd.DataFrame) -> dict[str, int]:
    """每名全期已实现候选的不同（名字, 到期）数（§2 R7 的 60 门槛按此判定）。"""
    d = panel[panel.realised.astype(bool)]
    return {str(k): int(v) for k, v in d.groupby("ticker").expiry.nunique().items()}


def r7_tag(scope: str, name_ne: dict) -> str:
    """§2（R7）：“仅 FORM ENTG”中有名字 < MIN_NE_NAME 时“只列数字”；两个持仓组版本其余情况为“探索”；主范围为空。"""
    if scope in md.R7_SCOPES and any(name_ne.get(t, 0) < md.MIN_NE_NAME for t in md.SCOPES[scope]):
        return "只列数字"
    return "探索" if scope in md.SUB_SCOPES else ""


def r7_t3_sentence(mtx: pd.DataFrame, name_ne: dict) -> str:
    """§2（R7）的两个持仓组版本在 T3 矩阵中的概况（由数据决定）。"""
    out = []
    for lev in md.SUB_SCOPES:
        g = mtx[(mtx.level == lev) & (mtx.earn != "全部")]
        if g.empty:
            continue
        tag = r7_tag(lev, name_ne)
        ne_txt = "、".join(f"{t} {name_ne.get(t, 0)}" for t in md.SCOPES[lev])
        head = f"{lev}（全期不同（名字, 到期）{ne_txt}；{tag}）" if tag == "只列数字" else f"{lev}（{tag}）"
        txt = (f"{head}有 CI 的 {int((np.isfinite(g.ci_lo) & np.isfinite(g.ci_hi)).sum())} 格中 LMT 显著 "
               f"{int((g.flag == 'LMT 显著').sum())} 格、CC 显著 {int((g.flag == 'CC 显著').sum())} 格")
        out.append(txt + ("，只列数字，不下结论" if tag == "只列数字" else f"，满足 §6 的有 {int(g.cc_wording_ok.astype(bool).sum())} 格"))
    return ("§2（R7）的持仓组版本（不进检验族）：" + "；".join(out) + "。") if out else ""


def scope_label(scope: str, name_ne: dict) -> str:
    t = r7_tag(scope, name_ne)
    return f"{scope}（{t}）" if t else scope


T3_LEVELS = [("合并", "组", md.POOL21), ("持仓组", "组", md.HOLD), ("对照组", "组", md.CTRL)] + \
    [(k, "持仓组版本", v) for k, v in md.SUB_SCOPES.items()] + [("EW5", "对照用", EW5)]
LEVEL_MEMBERS = {k: v for k, _, v in T3_LEVELS}


def cell_rows(d: pd.DataFrame, names, dte_bin, otm_bin, earn) -> pd.DataFrame:
    g = d[d.ticker.isin(names) & (d.dte_bin == dte_bin) & (d.otm_bin == otm_bin)]
    ev = EARN[earn]
    return g if ev is None else g[g.cross == ev]


def t3_matrix(panel: pd.DataFrame) -> pd.DataFrame:
    d = t3_data(panel)
    name_ne = name_expiry_counts(panel)
    levels = [(t, "名字", [t]) for t in rp.NAMES] + T3_LEVELS
    rows = []
    for lev, kind, names in levels:
        dl = d[d.ticker.isin(names)]
        for tb in DTE_BINS:
            for ob in OTM_BINS:
                for ek in EARN:
                    g = cell_rows(dl, names, tb, ob, ek)
                    rec = {"level": lev, "kind": kind, "dte_bin": tb, "otm_bin": ob, "earn": ek, "n": int(len(g)),
                           "n_names": int(g.ticker.nunique()),
                           "n_name_expiry": int(g.drop_duplicates(["ticker", "expiry"]).shape[0])}
                    if g.empty:
                        rec.update({"T3_mean": np.nan, "ci_lo": np.nan, "ci_hi": np.nan, "n_blocks": 0, "T3_ann": np.nan,
                                    "flag": "无样本"})
                        rows.append(rec)
                        continue
                    nm = sorted(g.ticker.unique())
                    b = _boot(g.quarter)
                    s = md.ew_ratio(b, g, "T3", "one", nm)
                    sa = md.ew_ratio(b, g, "T3", "dte_years", nm)
                    in_fam = ek != "全部" and kind in ("组", "名字") and np.isfinite(s["ci_lo"]) and np.isfinite(s["ci_hi"])
                    rec.update({"T3_mean": s["est"], "ci_lo": s["ci_lo"], "ci_hi": s["ci_hi"], "p_le0": s["p_le0"],
                                "p_le0_hiB": (md.ew_ratio(_boot_hi(g.quarter), g, "T3", "one", nm)["p_le0"]
                                              if in_fam else np.nan),
                                "n_blocks": s["n_blocks"], "T3_ann": sa["est"], "T3_ann_lo": sa["ci_lo"],
                                "T3_ann_hi": sa["ci_hi"], "flag": t3_flag(s["ci_lo"], s["ci_hi"]),
                                "share_state_b": float((g.trim_state == "b").mean()),
                                "p_cc_assigned": float(g.cc_assigned.mean()), "p_lmt_filled": float(g.lmt_filled.mean()),
                                "T4_mean": float(g.T4.mean())})
                    for per in PERIODS:
                        gp = g[g.period == per]
                        rec[f"T3_mean_{per}"] = float(gp.groupby("ticker").T3.mean().mean()) if len(gp) else np.nan
                        rec[f"n_{per}"] = int(len(gp))
                    rows.append(rec)
    m = pd.DataFrame(rows)
    m["r7_tag"] = [r7_tag(lv, name_ne) if k == "持仓组版本" else "" for lv, k in zip(m.level, m.kind)]
    hold = m[m.level == "持仓组"].set_index(["dte_bin", "otm_bin", "earn"]).T3_mean
    m["hold_same_cell"] = [hold.get((r.dte_bin, r.otm_bin, r.earn), np.nan) for r in m.itertuples()]
    m["cc_wording_ok"] = [cc_wording_ok(r.flag, [getattr(r, f"T3_mean_{p}", np.nan) for p in PERIODS], r.hold_same_cell)
                          and r.r7_tag != "只列数字" for r in m.itertuples()]
    m["n_periods_pos"] = [sum(1 for p in PERIODS if np.isfinite(getattr(r, f"T3_mean_{p}", np.nan)) and
                              getattr(r, f"T3_mean_{p}") > 0) for r in m.itertuples()]
    m["n_periods_neg"] = [sum(1 for p in PERIODS if np.isfinite(getattr(r, f"T3_mean_{p}", np.nan)) and
                              getattr(r, f"T3_mean_{p}") < 0) for r in m.itertuples()]
    # 检验族（§4"每族写出检验数与校正方法"）：组层面（合并、持仓组、对照组 × 30 格）与名字层面（探索）各为一族，
    # 只计有有限 CI 的格；Holm 用 B_HIGH 次重算的原始 p 与蒙特卡罗区间（holm_hib）。§2 R7 的持仓组版本与 EW5 不进族。
    m["family"] = np.where((m.earn != "全部") & (m.kind == "组"), "组层面",
                           np.where((m.earn != "全部") & (m.kind == "名字"), "名字层面", ""))
    for c in HOLM_COLS:
        m[c] = "" if c == "holm_status" else np.nan
    for fam in ("组层面", "名字层面"):
        ix = m.index[(m.family == fam) & np.isfinite(m.ci_lo) & np.isfinite(m.ci_hi)]
        h = holm_hib(m.loc[ix, "p_le0_hiB"].to_numpy(float))
        for c in HOLM_COLS:
            m.loc[ix, c] = h[c].to_numpy()
    m["holm_sig"] = m.holm_status == HOLM_OK
    return m


ROB_VARIANTS = [("ex_intc", "去掉 INTC", ["INTC"]), ("ex_fe", "去掉 FORM ENTG", ["FORM", "ENTG"]), ("ex_thin", "去掉薄名字", None)]


def robust_rows(m: pd.DataFrame) -> pd.DataFrame:
    """需要稳健性检查的组层面格：满足 §6、CI 不含 0，或 Holm 未判为不满足。"""
    grp = m[(m.kind == "组") & (m.earn != "全部")]
    return grp[grp.cc_wording_ok.astype(bool) | grp.flag.isin(["LMT 显著", "CC 显著"])
               | grp.holm_status.isin([HOLM_OK, HOLM_NEAR])]


def t3_robust(panel: pd.DataFrame, m: pd.DataFrame) -> pd.DataFrame:
    """组层面关键格的名字构成（§2 R7 与名字等权下的薄名字）：去掉 INTC、去掉 FORM ENTG、去掉薄名字三个版本的 T3 均值与 CI；
    Holm 未判为不满足的格，其变体的 B_HIGH 次原始 p 替换进组层面一族重做 Holm。"""
    d = t3_data(panel)
    name_ne = name_expiry_counts(panel)
    fam = m[(m.family == "组层面") & np.isfinite(m.p_le0_hiB.astype(float))]
    pos = {ix: i for i, ix in enumerate(fam.index)}
    p_fam = fam.p_le0_hiB.to_numpy(float)
    rows = []
    for ix, r in robust_rows(m).iterrows():
        g = cell_rows(d, LEVEL_MEMBERS[r.level], r.dte_bin, r.otm_bin, r.earn)
        per = g.groupby("ticker").agg(n=("T3", "size"), n_exp=("expiry", "nunique"), mu=("T3", "mean"))
        thin = [t for t in per.index if name_ne.get(t, 0) < md.MIN_NE_NAME or per.loc[t, "n_exp"] < md.THIN_CELL_EXP]
        rec = {"level": r.level, "dte_bin": r.dte_bin, "otm_bin": r.otm_bin, "earn": r.earn, "T3_mean": r.T3_mean,
               "ci_lo": r.ci_lo, "ci_hi": r.ci_hi, "n_names": int(len(per)), "holm_status": r.holm_status,
               "thin_names": " ".join(thin), "n_thin": len(thin),
               "thin_detail": "；".join(f"{t} {pct(per.loc[t, 'mu'])}（{int(per.loc[t, 'n'])} 张，格内 {int(per.loc[t, 'n_exp'])} 个到期，"
                                       f"全期 {name_ne.get(t, 0)} 个）" for t in sorted(thin, key=lambda t: -per.loc[t, "mu"])),
               "name_detail": "；".join(f"{t} {pct(v.mu)}（{int(v.n)} 张，{int(v.n_exp)} 个到期）"
                                       for t, v in per.sort_values("mu", ascending=False).iterrows())}
        for key, _, drop in ROB_VARIANTS:
            drop = thin if drop is None else drop
            present = [t for t in drop if t in per.index]
            rec[f"{key}_applies"] = bool(present)
            rec[f"{key}_dropped"] = " ".join(sorted(present))
            if not present:
                continue
            sub = g[~g.ticker.isin(present)]
            do_holm = ix in pos and r.holm_status in (HOLM_OK, HOLM_NEAR)
            sv = t3_stat(sub, hi_b=do_holm)
            rec.update({f"{key}_mean": sv["est"], f"{key}_lo": sv["ci_lo"], f"{key}_hi": sv["ci_hi"],
                        f"{key}_n_names": sv["n_names"], f"{key}_n_blocks": sv["n_blocks"], f"{key}_holm_status": ""})
            if do_holm:
                pp = p_fam.copy()
                pp[pos[ix]] = sv["p_le0_hiB"]
                h = holm_hib(pp).iloc[pos[ix]]
                ok_ci = np.isfinite(sv["ci_lo"]) and np.isfinite(sv["ci_hi"])
                rec[f"{key}_holm_status"] = h.holm_status if (ok_ci and np.isfinite(sv["p_le0_hiB"])) else HOLM_NO
                rec[f"{key}_p_holm_lo"], rec[f"{key}_p_holm_hi"] = h.p_holm_lo, h.p_holm_hi
        s0 = ci_side(r.ci_lo, r.ci_hi)
        s1 = ci_side(rec.get("ex_thin_lo", np.nan), rec.get("ex_thin_hi", np.nan))
        rec["depends_thin"] = bool(thin) and s0 != 0 and s1 != s0
        rows.append(rec)
    return pd.DataFrame(rows)


def t3_lookup(m: pd.DataFrame) -> pd.DataFrame:
    """§5(b) 查表：名字格有 CI（季度块 ≥ 8）用名字格，否则用合并组格。"""
    rows = []
    pooled = m[m.level == "合并"].set_index(["dte_bin", "otm_bin", "earn"])
    names = list(dict.fromkeys(T14 + rp.NAMES))
    for tk in names:
        mine = m[m.level == tk].set_index(["dte_bin", "otm_bin", "earn"]) if (m.level == tk).any() else None
        for tb in DTE_BINS:
            for ob in OTM_BINS:
                for ek in ("不跨", "跨"):
                    key = (tb, ob, ek)
                    use_name = mine is not None and key in mine.index and mine.loc[key, "n_blocks"] >= md.MIN_BLOCKS \
                        and np.isfinite(mine.loc[key, "ci_hi"])
                    src = mine.loc[key] if use_name else pooled.loc[key]
                    rows.append({"ticker": tk, "dte_bin": tb, "otm_bin": ob, "earn": ek,
                                 "source": tk if use_name else "合并（借用）", "T3_mean": src.T3_mean,
                                 "ci_lo": src.ci_lo, "ci_hi": src.ci_hi, "n": int(src.n), "n_blocks": int(src.n_blocks),
                                 "flag": src.flag, "lmt_significant": src.flag == "LMT 显著"})
    return pd.DataFrame(rows)


def compare_trim(m: pd.DataFrame) -> pd.DataFrame:
    t = pd.read_csv(TRIM_MATRIX)
    t = t[t.comp == "CC-LMT"]
    mi = m.set_index(["level", "dte_bin", "otm_bin", "earn"])
    rows = []
    for r in t.itertuples():
        key = (r.ticker, TRIM_TENOR[int(r.target_dte)], TRIM_X[round(float(r.x), 2)], TRIM_STRATUM[r.stratum])
        o = mi.loc[key] if key in mi.index else None
        tv = {"≈": "≈", "LMT": "LMT 显著", "CC": "CC 显著"}[r.verdict]
        rec = {"ticker": r.ticker, "T_target_dte": int(r.target_dte), "T_x": float(r.x), "T_stratum": r.stratum,
               "dte_bin": key[1], "otm_bin": key[2], "earn": key[3], "T_n": int(r.n), "T_mean": r.mean,
               "T_ci_lo": r.ci_lo, "T_ci_hi": r.ci_hi, "T_verdict": tv}
        if o is not None:
            rec.update({"n": int(o.n), "T3_mean": o.T3_mean, "ci_lo": o.ci_lo, "ci_hi": o.ci_hi, "flag": o.flag,
                        "same_sign": bool(np.sign(o.T3_mean) == np.sign(r.mean)), "same_verdict": bool(o.flag == tv)})
        rows.append(rec)
    return pd.DataFrame(rows)


# ================================================================== MODEL.md
def f2(x, d=2):
    return "—" if x is None or not np.isfinite(x) else f"{x:+.{d}f}"


def pct(x, d=2):
    return "—" if x is None or not np.isfinite(x) else f"{100 * x:+.{d}f}%"


def pct0(x, d=1):
    return "—" if x is None or not np.isfinite(x) else f"{100 * x:.{d}f}%"


def md_table(df: pd.DataFrame) -> list[str]:
    cols = list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df.itertuples(index=False):
        out.append("| " + " | ".join(str(v) for v in r) + " |")
    return out


def parse_years(v) -> list[int]:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return []
    return [int(float(y)) for y in str(v).split()]


def gate_of(ctx: dict, model: str) -> pd.DataFrame:
    return ctx["gate"][ctx["gate"].model == model].sort_values("Y")


def lookahead_sentence(la: pd.DataFrame) -> str:
    """la：某模型 a3_lookahead 行，按 variant 索引。"""
    keys = ["原模型 · 全部评估行", "原模型 · 时点一致判定 = 实际日判定的行", "去掉前视特征重估 · 全部评估行"]
    if not all(k in la.index for k in keys):
        return ""
    a, b, c = (la.loc[k] for k in keys)
    return (f"前视：{str(a.dropped_features).replace(' ', '、')} 用实际公布日；只保留时点一致跨财报判定与实际日判定相同的行"
            f"（{pct0(b.share_rows_kept)}）时 Spearman {f2(b.rho_mid,3)}（全部行 {f2(a.rho_mid,3)}）；去掉这些特征重估后 "
            f"{f2(c.rho_mid,3)}（{ci_phrase(c.rho_ci_lo, c.rho_ci_hi)}），见 §2.1。")


def write_report(ctx: dict, path: Path):
    tt, sp, r2, qd, qq = ctx["train"], ctx["spearman"], ctx["r2"], ctx["qdiff"], ctx["quint"]
    a6, mtx, cmp_, look = ctx["a6"], ctx["t3"], ctx["cmp"], ctx["lookup"]
    L = []
    L.append("# cc14-rich 样本外打分（A3）、择时规则（A6）与 T3 决策矩阵")
    L.append("")
    L.append(f"脚本 `src/cc14/rich/model.py`、`src/cc14/rich/rule.py`；规格 `research/cc14/rich/SPEC.md` v0.3 §4。运行 {ctx['run_utc']}，"
             f"数据截至 {common.ASOF.date()}。本页全部数字由脚本从输出文件现场计算；样本为周首决策日 panel 的已实现候选。")
    L.append("")
    # ---------------- 结论
    L.append("## 0. 结论")
    L.append("")
    for model in md.MODELS:
        s = sp[(sp.model == model) & (sp.subset == "全部") & (sp.scope == "合并")].set_index("target")
        r = r2[(r2.model == model) & (r2.subset == "全部") & (r2.scope == "合并") & (r2.year.astype(str) == "全部")].iloc[0]
        q = qd[(qd.model == model) & (qd.subset == "全部") & (qd.scope == "合并")].set_index("stat")
        lam = tt[tt.model == model]
        n_max = int((lam["lambda"] >= max(md.LAMBDAS) - 1e-9).sum())
        b = s.loc["bid"]
        la = ctx["lookahead"]
        la = la[la.model == model].set_index("variant")
        L.append(f"- **A3 {md.MODELS[model]['label']}**（合并，{int(s.loc['mid','n_names'])} 只，{int(s.loc['mid','n_rows']):,} 张，"
                 f"{int(s.loc['mid','n_quarters'])} 个季度）：以 mid 目标判断排序，{ranking_verdict(s.loc['mid','ci_lo'], s.loc['mid','ci_hi'], la)}"
                 f"（季度格内 Spearman 均值 {f2(s.loc['mid','rho_mean'],3)}，{ci_phrase(s.loc['mid','ci_lo'], s.loc['mid','ci_hi'])}）。"
                 f"{bid_rank_phrase(b.rho_mean, b.rho_hs_base, b.minus_base_ci_lo, b.minus_base_ci_hi)}。"
                 f"{r2_phrase(r['r2'])}。预测五分组 Q5 − Q1 的 T1_vol（bid）{f2(q.loc['T1_vol_bid','Q5_minus_Q1'])} 个波动率点"
                 f"（{ci_phrase(q.loc['T1_vol_bid','ci_lo'], q.loc['T1_vol_bid','ci_hi'])}），T3 年化 {pct(q.loc['T3_ann','Q5_minus_Q1'])}"
                 f"（{ci_phrase(100*q.loc['T3_ann','ci_lo'], 100*q.loc['T3_ann','ci_hi'], ' 个百分点')}）。"
                 f"交叉验证在 {len(lam)} 次年度重估中有 {n_max} 次选到网格上限 λ = {max(md.LAMBDAS):g}"
                 f"（各年最大 |标准化系数| {', '.join(f'{v:.3f}' for v in gate_of(ctx, model).max_abs_coef_std)}）。"
                 + lookahead_sentence(la))
    L.append("- **检验族（A3）**：" + a3_family_text(sp, qd))
    L.append("")
    a6 = a6.assign(flag=a6.flag.fillna(""))
    full = a6[(a6.period == PERIOD_ALL)]
    same = a6[(a6.period == PERIOD_SAME)].set_index(["model", "x", "scope"])
    main = full[(full.model == "own") & (full.scope == "合并")]
    for r in main.itertuples():
        ins = bool(r.flag)
        tail = f"，标“{r.flag}”，不下结论" if ins else ""
        sm = same.loc[("own", r.x, "合并")] if ("own", r.x, "合并") in same.index else None
        line = (f"- **A6 x = {int(round(100*r.x))}%**（本股模型，{r.n_names} 只）：可评估的周首戳中预测 T1_bid > 0 的占 "
                f"{pct0(r.share_pred_pos)}、满足规则的占 {pct0(r.share_trigger)}；按交易计的触发率 {pct0(r.trigger_rate)}，规则组每相位平均 "
                f"{r.n_rule_mean:.1f} 笔（{r.n_rule_quarters} 个季度）、无条件组 {r.n_uncond_mean:.1f} 笔（{r.n_uncond_quarters} 个季度）{tail}。"
                f"{period_phrase(parse_years(r.rule_years), parse_years(r.uncond_years))}。"
                f"全期：" + diff_phrase(r.T1_vol_bid_diff, r.T1_vol_bid_diff_lo, r.T1_vol_bid_diff_hi, "规则 − 无条件 T1_vol（bid）",
                                     " 个波动率点", ins)
                + "；" + diff_phrase(100 * r.T3_ann_diff, 100 * r.T3_ann_diff_lo, 100 * r.T3_ann_diff_hi, "年化 T3 之差",
                                    " 个百分点", ins) + "。")
        if sm is not None:
            ins2 = bool(sm.flag)
            line += (f"同期（无条件组只留规则可触发的季度，每相位平均 {sm.n_uncond_mean:.1f} 笔，{int(sm.n_blocks)} 个季度块；"
                     f"触发率 {pct0(sm.trigger_rate)}，分母为不限季度的无条件组"
                     + (f"，标“{sm.flag}”" if ins2 else "") + "）："
                     + diff_phrase(sm.T1_vol_bid_diff, sm.T1_vol_bid_diff_lo, sm.T1_vol_bid_diff_hi, "T1_vol（bid）之差",
                                   " 个波动率点", ins2)
                     + "；" + diff_phrase(100 * sm.T3_ann_diff, 100 * sm.T3_ann_diff_lo, 100 * sm.T3_ann_diff_hi, "年化 T3 之差",
                                         " 个百分点", ins2) + "。")
        line += f"两组的 T4 均值为 {pct0(r.T4_mean_rule)} 与 {pct0(r.T4_mean_uncond)}（T4 必须与 T3 并读）。"
        L.append(line)
    pm = full[(full.model == "pooled") & (full.scope == "合并")]
    L.append(f"- **A6 合并模型版本**（对照）：可评估戳中预测 T1_bid > 0 的占比 {', '.join(pct0(v) for v in pm.share_pred_pos)}"
             f"（x = {', '.join(str(int(round(100*v))) + '%' for v in pm.x)}），规则组每相位平均 "
             f"{', '.join(f'{v:.1f}' for v in pm.n_rule_mean)} 笔；标记 {', '.join(sorted(set(f or '—' for f in pm.flag)))}。")
    for model in md.MODELS:
        g = gate_of(ctx, model)
        L.append(f"- **A6 为什么很少触发（{md.MODELS[model]['label']}）**：{gate_phrase(g, 'a6_share_pred_pos')}（逐年数字见 §3）。")
    a6f = a6[a6.scope.isin(md.MAIN_SCOPES)]
    a6s = a6[a6.scope.isin(md.SUB_SCOPES)]
    L.append("- **检验族（A6）**：" + family_line(
        f"规则 − 无条件（两模型 × 全期/同期 × 4 个 x × {a6f.scope.nunique()} 个范围（合并、持仓组、对照组）× T1_vol bid、T1_vol mid、年化 T3）",
        np.concatenate([a6f[f"{k}_diff_lo"].to_numpy(float) for k in ("T1_vol_bid", "T1_vol_mid", "T3_ann")]),
        np.concatenate([a6f[f"{k}_diff_hi"].to_numpy(float) for k in ("T1_vol_bid", "T1_vol_mid", "T3_ann")]),
        "未校正（探索）；标“样本不足”的行不下结论")
        + (f"§2（R7）的持仓组两个版本另有 {len(a6s)} 行（{'、'.join(scope_label(x, ctx['name_ne']) for x in dict.fromkeys(a6s.scope))}），"
           f"其中有 CI 的 {int((np.isfinite(a6s.T1_vol_bid_diff_lo) & np.isfinite(a6s.T1_vol_bid_diff_hi)).sum())} 行（T1_vol bid），不计入。"
           if len(a6s) else ""))
    L.append("")
    pool = mtx[(mtx.level == "合并") & (mtx.earn != "全部")]
    hold = mtx[(mtx.level == "持仓组") & (mtx.earn != "全部")]
    nm = mtx[(mtx.kind == "名字") & (mtx.earn != "全部")]
    nm_lmt = nm[nm.flag == "LMT 显著"]
    nm_cc = nm[nm.flag == "CC 显著"]
    grp_ok = mtx[(mtx.kind == "组") & (mtx.earn != "全部")].cc_wording_ok
    L.append(f"- **T3 决策矩阵**（期限档 × 虚值档 × 跨/不跨财报 = {len(pool)} 格）：合并组 LMT 显著 {int((pool.flag=='LMT 显著').sum())} 格、"
             f"CC 显著 {int((pool.flag=='CC 显著').sum())} 格；持仓组 LMT 显著 {int((hold.flag=='LMT 显著').sum())} 格、"
             f"CC 显著 {int((hold.flag=='CC 显著').sum())} 格。名字格（{nm.level.nunique()} 只 × {len(pool)} 格，探索）LMT 显著 "
             f"{len(nm_lmt)} 格、CC 显著 {len(nm_cc)} 格。满足 §6“卖 call 比挂单更划算”全部条件（CI 在 0 之上、三段至少两段为正、"
             f"持仓组同格为正；§6 不要求多重检验校正）的格：组层面（合并、持仓组、对照组）{int(grp_ok.sum())} 个，"
             f"名字层面（探索）{int(nm.cc_wording_ok.sum())} 个；其中经族内 Holm 校正（原始 p 以 {md.B_HIGH:,} 次自助重算）后通过的："
             f"组层面 {int((grp_ok & (mtx.loc[grp_ok.index, 'holm_status'] == HOLM_OK)).sum())} 个"
             f"（近阈值 {int((grp_ok & (mtx.loc[grp_ok.index, 'holm_status'] == HOLM_NEAR)).sum())} 个"
             + (f"；其中去掉 FORM ENTG 或薄名字后不再通过的 {holm_fragile(mtx, ctx['robust'])[1]} 个，见下"
                if holm_fragile(mtx, ctx["robust"])[0] else "")
             + "），名字层面 "
             f"{int((nm.cc_wording_ok & (nm.holm_status == HOLM_OK)).sum())} 个"
             f"（近阈值 {int((nm.cc_wording_ok & (nm.holm_status == HOLM_NEAR)).sum())} 个）。"
             + r7_t3_sentence(mtx, ctx["name_ne"]))
    grp = mtx[(mtx.kind == "组") & (mtx.earn != "全部")]
    L.append("- **检验族（T3）**：" + family_line(f"组层面（{grp.level.nunique()} 组 × {len(pool)} 格 = {len(grp)} 格）",
                                                  grp.ci_lo, grp.ci_hi, "“LMT 显著”“CC 显著”按未校正的 95% CI 判定",
                                                  grp[HOLM_COLS], [cell_desc(r) for r in grp.itertuples()])
             + family_line(f"名字层面（{nm.level.nunique()} 只 × {len(pool)} 格 = {len(nm)} 格，探索）", nm.ci_lo, nm.ci_hi,
                           "“LMT 显著”“CC 显著”按未校正的 95% CI 判定", nm[HOLM_COLS], [cell_desc(r) for r in nm.itertuples()]))
    L.append("- **T3 给基金经理的摘要**（组层面；逐格见 §4.1）：")
    for t in t3_pm_lines(mtx, gate_of(ctx, "own"), ctx["robust"]):
        L.append(f"  - {t}")
    c = cmp_.dropna(subset=["T3_mean"])
    L.append(f"- **与 T 研究 §4 对照**（{len(cmp_)} 个 T 研究格，可映射且本研究有样本 {len(c)} 格）：均值同号 {int(c.same_sign.sum())} 格，"
             f"判定相同 {int(c.same_verdict.sum())} 格；T 研究 LMT 显著 {int((cmp_.T_verdict=='LMT 显著').sum())} 格、CC 显著 "
             f"{int((cmp_.T_verdict=='CC 显著').sum())} 格，本研究对应格 LMT 显著 {int((c.flag=='LMT 显著').sum())} 格、CC 显著 "
             f"{int((c.flag=='CC 显著').sum())} 格。")
    L.append("")
    # ---------------- 已有证据并列
    L.append("## 1. 已有证据与本研究并列")
    L.append("")
    tm = pd.read_csv(TRIM_MATRIX)
    tm = tm[tm.comp == "CC-LMT"]
    intc = tm[tm.ticker == "INTC"]
    ein1 = tm[tm.stratum == "ein=1"]
    ow = sp[(sp.model == "own") & (sp.subset == "全部") & (sp.scope == "合并") & (sp.target == "mid")].iloc[0]
    la_own = ctx["lookahead"][ctx["lookahead"].model == "own"].set_index("variant")
    L.extend(md_table(pd.DataFrame([
        {"已有证据": "RESEARCH_FINDINGS §2 第 10 条：5 只 30 天平值 IV 是未来 21 日已实现波动的无偏预测；事前“贵”与事后波动溢价的秩相关约为零",
         "本研究对应数字": f"本股模型样本外季度格内 Spearman（mid）{f2(ow.rho_mean,3)}（CI [{f2(ow.ci_lo)}, {f2(ow.ci_hi)}]）：{ranking_verdict(ow.ci_lo, ow.ci_hi, la_own)}（§2.1）；"
                          f"{r2_phrase(r2[(r2.model=='own')&(r2.subset=='全部')&(r2.scope=='合并')&(r2.year.astype(str)=='全部')].r2.iloc[0])}"},
        {"已有证据": f"T 研究 §4（`T_trim_rule_matrix.csv`，CC−LMT {len(tm)} 格）：LMT 显著 {int((tm.verdict=='LMT').sum())} 格，"
                   f"CC 显著 {int((tm.verdict=='CC').sum())} 格；INTC {len(intc)} 格中 LMT 显著 {int((intc.verdict=='LMT').sum())} 格；"
                   f"跨财报 {len(ein1)} 格中 CC 显著 {int((ein1.verdict=='CC').sum())} 格",
         "本研究对应数字": f"见 §4：本研究名字格 LMT 显著 {len(nm_lmt)} 格（其中 INTC {int((nm_lmt.level=='INTC').sum())} 格），"
                          f"CC 显著 {len(nm_cc)} 格；跨财报名字格 CC 显著 {int(((nm_cc.earn=='跨')).sum())} 格"},
        {"已有证据": "B-1（`research/phaseB/`）：“期权贵”过滤器按相对持有的总回报评判，被漂移主导",
         "本研究对应数字": "A6 改用对冲后的 T1_vol 与同一选约下的 T3 比较规则组与无条件组，见 §3"},
    ])))
    L.append("")
    # ---------------- A3
    L.append("## 2. A3 样本外打分")
    L.append("")
    L.append("每年 Y 在第一个交易日重估，训练行 t < Y 年初且到期 ≤ Y 年前最后一个交易日；“排除未到期”= t < Y 年初、特征齐全、"
             "但到期晚于该日而不进训练的行。λ 由训练集内逐年留一交叉验证选定（训练年数 < 2 时 λ = 1）。系数见 "
             "`data/cc14/rich/models/coef_<model>.csv`。")
    L.append("")
    t2 = tt.assign(model=tt.model.map(lambda m: md.MODELS[m]["label"]), **{"lambda": tt["lambda"].map(lambda v: f"{v:g}")})
    t2 = t2[["model", "Y", "refit_date", "n_train", "n_excluded_unexpired", "n_train_names", "train_years", "lambda", "lambda_rule"]]
    t2.columns = ["模型", "打分年", "重估日", "训练行", "排除未到期", "训练名字", "训练年", "λ", "λ 规则"]
    L.extend(md_table(t2))
    L.append("")
    L.append("季度格内 Spearman（格 = 虚值档 × 期限档，季度值为各格等权平均；CI 为季度序列均值的自助）。bid 目标的预测"
             "（ŷ − 半价差）与实现值（y − 半价差）共用同一个 −半价差 项，即使 ŷ 没有信息秩相关也会为正，所以 bid 行另列"
             "“只用 −半价差 作预测”的基准、与基准之差（逐季度差的均值与 CI）以及 ŷ 对 y_bid 的秩相关。排序检验只计 mid 行"
             "（原假设为 0）；bid 行不计入排序检验族，“与基准之差”只作单侧旁证：在 0 之上说明 ŷ 在半价差之外有信息，"
             "在 0 之下不说明什么（无信息的 ŷ 会稀释 −半价差 的秩相关）。§2（R7）的“持仓组去掉 INTC”“仅 FORM ENTG”行只作探索，"
             f"不计入；“Holm”列为 mid 排序族的判定（原始 p 以 {md.B_HIGH:,} 次自助重算，括号内为 Holm p 的蒙特卡罗区间）。")
    L.append("")
    s2 = sp.copy().reset_index(drop=True)
    isb = s2.target == "bid"
    fam = main_scope_mask(s2) & ~isb.to_numpy()
    hw = np.full(len(s2), "", dtype=object)
    if "p_le0_hiB" in s2 and fam.any():
        hd = holm_hib(s2.loc[fam, "p_le0_hiB"])
        hw[np.flatnonzero(fam)] = [holm_cell_word(r) for r in hd.itertuples()]
    s2 = pd.DataFrame({"模型": s2.model.map(lambda m: md.MODELS[m]["label"]), "子集": s2.subset,
                       "范围": s2.scope.map(lambda x: scope_label(x, ctx["name_ne"])),
                       "目标": s2.target, "计入排序检验": np.where(fam, "是", "否"), "Holm": hw,
                       "Spearman 均值": s2.rho_mean.map(lambda v: f2(v, 3)),
                       "95% CI": [f"[{f2(a,3)}, {f2(b,3)}]" for a, b in zip(s2.ci_lo, s2.ci_hi)],
                       "−半价差 基准": [f"{f2(v,3)} [{f2(a,3)}, {f2(b,3)}]" if i else "" for v, a, b, i in
                                     zip(s2.rho_hs_base, s2.hs_base_ci_lo, s2.hs_base_ci_hi, isb)],
                       "与基准之差": [f"{f2(v,3)} [{f2(a,3)}, {f2(b,3)}]" if i else "" for v, a, b, i in
                                  zip(s2.rho_minus_hs_base, s2.minus_base_ci_lo, s2.minus_base_ci_hi, isb)],
                       "ŷ 对 y_bid": [f"{f2(v,3)} [{f2(a,3)}, {f2(b,3)}]" if i else "" for v, a, b, i in
                                     zip(s2.rho_yhat_mid_vs_ybid, s2.yhat_mid_ci_lo, s2.yhat_mid_ci_hi, isb)],
                       "季度为正占比": s2.share_quarters_pos.map(pct0), "季度数": s2.n_quarters, "张数": s2.n_rows,
                       "名字": s2.n_names, "不同（名字, 到期）": s2.n_name_expiry})
    L.extend(md_table(s2))
    L.append("")
    spq = ctx["spearman_q"]
    spq = spq[(spq.subset == "全部") & (spq.scope == "合并")].assign(year=lambda d: d.quarter.str[:4])
    if len(spq):
        L.append("按打分年的季度格内 Spearman 均值（合并；逐季度值见 `a3_spearman_quarterly.csv`）：")
        L.append("")
        yv = spq.groupby(["model", "target", "year"]).rho.mean().unstack()
        yv = yv.map(lambda v: f2(v, 3)).reset_index()
        yv.insert(0, "模型 · 目标", yv.model.map(lambda m: md.MODELS[m]["label"]) + " · " + yv.target)
        L.extend(md_table(yv.drop(columns=["model", "target"])))
        L.append("")
    L.append("OOS R²（合并；权重 vega_S × 名字等权因子；缩尾 y，括号内为未缩尾 y）：")
    L.append("")
    rr = r2[(r2.scope == "合并")]
    piv = rr.assign(v=[f"{f2(a,4)}（{f2(b,4)}）" for a, b in zip(rr.r2, rr.r2_raw_y)],
                    m=rr.model.map(lambda m: md.MODELS[m]["label"]) + " · " + rr.subset) \
        .pivot(index="m", columns="year", values="v").reset_index().rename(columns={"m": "模型 · 子集"})
    piv.columns = [str(c) for c in piv.columns]
    L.extend(md_table(piv))
    L.append("")
    L.append("格内预测五分组（合并，打分年 × 格内分组；T1_vol 为名字等权、波动率点；T3 为名字等权；T4 与 T3 并列）：")
    L.append("")
    q2 = qq[qq.scope == "合并"]
    q2 = pd.DataFrame({"模型 · 子集": q2.model.map(lambda m: md.MODELS[m]["label"]) + " · " + q2.subset, "组": q2.quintile,
                       "张数": q2.n_rows, "T1_vol mid": q2.T1_vol_mid.map(f2), "T1_vol bid": q2.T1_vol_bid.map(f2),
                       "bid 95% CI": [f"[{f2(a)}, {f2(b)}]" for a, b in zip(q2.T1_vol_bid_lo, q2.T1_vol_bid_hi)],
                       "T3 均值": q2.T3_mean.map(pct), "T3 年化": q2.T3_ann.map(pct),
                       "预测 T1_bid > 0 占比": q2.share_pred_bid_pos.map(pct0)})
    L.extend(md_table(q2))
    L.append("")
    L.append("Q5 − Q1（名字配对，季度块自助；单侧 p = 自助样本中 ≤ 0 的比例）：")
    L.append("")
    d2 = qd.copy()
    d2 = pd.DataFrame({"模型 · 子集": d2.model.map(lambda m: md.MODELS[m]["label"]) + " · " + d2.subset, "范围": d2.scope,
                       "量": d2.stat, "Q5 − Q1": [pct(v) if s.startswith("T3") else f2(v) for v, s in zip(d2.Q5_minus_Q1, d2.stat)],
                       "95% CI": [(f"[{pct(a)}, {pct(b)}]" if s.startswith("T3") else f"[{f2(a)}, {f2(b)}]")
                                  for a, b, s in zip(d2.ci_lo, d2.ci_hi, d2.stat)],
                       "p(≤0)": d2.p_le0.map(lambda v: "—" if not np.isfinite(v) else f"{v:.3f}"), "季度块": d2.n_blocks,
                       "名字": d2.n_names})
    L.extend(md_table(d2))
    L.append("")
    # ---------------- 前视
    la = ctx["lookahead"]
    L.append("### 2.1 前视（实际公布日）")
    L.append("")
    lf = sorted({f for v in la.dropped_features for f in str(v).split()})
    L.append("§3 要求信号只用 t 之前的数据。下列特征仍用实际财报公布日（`research/cc14/rich/panel/PANEL.md` §9）："
             + "；".join(md.LOOKAHEAD_FEATURES[f] for f in lf if f in md.LOOKAHEAD_FEATURES)
             + "。H4 的跨财报指示用时点一致版，不在其列。下表给两种敏感性（合并范围）：(1) 原预测只在时点一致跨财报判定与实际日判定"
             "相同的行上评估，去掉的是跨/不跨判定不同的行，G1_ex 插值用到的相邻到期与窗口内的具体公布日仍按实际日，这部分影响未量化；"
             "(2) 去掉上述特征后按同样的训练窗口与 λ 规则逐年重估，在同一批行上打分，它衡量这些特征整体的贡献，"
             "不能把其中的前视成分与正当信息分开。")
    L.append("")
    L.extend(md_table(pd.DataFrame({
        "模型": la.model.map(lambda m: md.MODELS[m]["label"]), "版本": la.variant,
        "行数（占比）": [f"{n:,}（{pct0(k)}）" for n, k in zip(la.n_rows, la.share_rows_kept)],
        "Spearman mid": [f"{f2(v,3)} [{f2(a,3)}, {f2(b,3)}]" for v, a, b in zip(la.rho_mid, la.rho_ci_lo, la.rho_ci_hi)],
        "OOS R²": la.r2.map(lambda v: f2(v, 4)),
        "Q5 − Q1 T1_vol bid": [f"{f2(v)} [{f2(a)}, {f2(b)}]" for v, a, b in
                               zip(la.q5q1_T1_vol_bid, la.q5q1_T1_vol_bid_lo, la.q5q1_T1_vol_bid_hi)],
        "Q5 − Q1 年化 T3": [f"{pct(v)} [{pct(a)}, {pct(b)}]" for v, a, b in
                           zip(la.q5q1_T3_ann, la.q5q1_T3_ann_lo, la.q5q1_T3_ann_hi)]})))
    L.append("")
    # ---------------- A6
    L.append("## 3. A6 择时规则（规则组 − 无条件组，同一选约）")
    L.append("")
    L.append(f"选约：DTE {DTE_RANGE[0]}–{DTE_RANGE[1]} 最接近 {DTE_TARGET} 天，K/S − 1 最接近 x（容差 ±{X_TOL*100:.1f}%）。规则：预测 T1_bid > 0 且高于本股"
             f"此前至少 {HIST_MIN} 个样本外预测的 {int((1-TOP_SHARE)*100)}%。非重叠、相位 k = {PHASES[0]}…{PHASES[-1]}，统计量为相位平均。"
             "T1_vol 单位为波动率点；T3 年化 = ΣT3/Σ(DTE/365)；T4 = b/S_t × 365/DTE，只与 T3 并列。")
    L.append("")
    a2 = a6.copy()
    a2 = pd.DataFrame({"模型": a2.model.map(lambda m: md.MODELS[m]["label"]), "比较": a2.period,
                       "x": (a2.x * 100).round().astype(int).astype(str) + "%",
                       "范围": a2.scope.map(lambda x: scope_label(x, ctx["name_ne"])), "名字": a2.n_names, "规则组笔数": a2.n_rule_mean.map(lambda v: f"{v:.1f}"),
                       "规则组季度": a2.n_rule_quarters, "无条件组季度": a2.n_uncond_quarters,
                       "季度块（取较小者）": a2.n_blocks,
                       "无条件笔数": a2.n_uncond_mean.map(lambda v: f"{v:.1f}"),
                       "触发率分母（不限季度的无条件笔数）": a2.n_uncond_ref_mean.map(lambda v: f"{v:.1f}"),
                       "触发率": a2.trigger_rate.map(pct0),
                       "标记": a2.flag.replace("", "—"),
                       "T1_vol bid 差": a2.T1_vol_bid_diff.map(f2),
                       "CI": [f"[{f2(a)}, {f2(b)}]" for a, b in zip(a2.T1_vol_bid_diff_lo, a2.T1_vol_bid_diff_hi)],
                       "T1_vol mid 差": a2.T1_vol_mid_diff.map(f2),
                       "T3 年化差": a2.T3_ann_diff.map(pct),
                       "T3 CI": [f"[{pct(a)}, {pct(b)}]" for a, b in zip(a2.T3_ann_diff_lo, a2.T3_ann_diff_hi)],
                       "T4 规则/无条件": [f"{pct0(a)} / {pct0(b)}" for a, b in zip(a2.T4_mean_rule, a2.T4_mean_uncond)],
                       "胜率 T1_bid>0 规则/无条件": [f"{pct0(a)} / {pct0(b)}" for a, b in zip(a2.win_T1_bid_rule, a2.win_T1_bid_uncond)]})
    L.extend(md_table(a2))
    L.append("")
    L.append("“同期”：无条件组只保留该名字、该 x 在这个季度至少有一个周首戳满足规则的交易（规则组不变），季度块自助只在这些季度上抽。"
             f"触发率 = 规则组笔数 ÷ 不限季度的无条件组笔数（相位平均），全期与同期两行相同；< {int(MIN_TRIGGER*100)}% 或规则组开仓 < "
             f"{MIN_RULE_TRADES} 笔标“样本不足”。限制季度后的无条件笔数只用于差值，不作触发率的分母。"
             f"季度块取规则组与无条件组各自季度数的较小者，少于 {md.MIN_BLOCKS} 个不报 CI（差的不确定性主要来自季度少的一组）。"
             "逐相位与逐名结果见 `a6_phases.csv`、`a6_by_name.csv`（名字层面一律为探索）。")
    L.append("")
    ay = ctx["a6_year"]
    ay = ay[(ay.scope == "合并")]
    if len(ay):
        L.append("已实现交易按年份（合并范围，每相位平均笔数；`a6_by_year.csv`）：")
        L.append("")
        pv = ay.assign(k=ay.model.map(lambda m: md.MODELS[m]["label"]) + " · x = "
                       + (ay.x * 100).round().astype(int).astype(str) + "% · " + ay.group.map({"rule": "规则组", "uncond": "无条件组"})) \
            .pivot_table(index="k", columns="year", values="n_trades_phase_mean", aggfunc="sum", sort=False)
        pv = pv.map(lambda v: "0" if not np.isfinite(v) else f"{v:.1f}").reset_index().rename(columns={"k": "模型 · x · 组"})
        pv.columns = [str(c) for c in pv.columns]
        L.extend(md_table(pv))
        L.append("")
    g = ctx["gate"].sort_values(["model", "Y"])
    L.append("“预测 T1_bid > 0”按打分年（`a6_gate_by_year.csv`）：截距、训练集加权平均 y、λ、最大 |标准化系数| 来自 `fit_<model>.json`；"
             "ŷ 均值与标准差、半价差中位数、预测 T1_bid > 0 占比按该年全部打分行；A6 两列按可评估周首戳（四个 x 合并）。")
    L.append("")
    L.extend(md_table(pd.DataFrame({
        "模型": g.model.map(lambda m: md.MODELS[m]["label"]), "打分年": g.Y, "截距": g.intercept.map(f2),
        "训练加权均值 y": g.ybar_train_w.map(f2), "λ": g["lambda"].map(lambda v: f"{v:g}"),
        "最大绝对系数": g.max_abs_coef_std.map(lambda v: f"{v:.3f}"), "ŷ 均值": g.yhat_mean.map(f2),
        "ŷ 标准差": g.yhat_sd.map(lambda v: "—" if not np.isfinite(v) else f"{v:.3f}"),
        "半价差中位数": g.hs_vol_median.map(lambda v: "—" if not np.isfinite(v) else f"{v:.2f}"),
        "预测 T1_bid > 0（全部打分行）": g.share_pred_bid_pos.map(pct0),
        "A6 可评估戳": g.n_evaluable_stamps.map(lambda v: "0" if not np.isfinite(v) else f"{int(v)}"),
        "A6 预测 > 0": g.a6_share_pred_pos.map(pct0), "A6 触发": g.a6_share_trigger.map(pct0)})))
    L.append("")
    for model in md.MODELS:
        L.append(f"- {md.MODELS[model]['label']}：{gate_phrase(gate_of(ctx, model), 'a6_share_pred_pos')}。")
    L.append("")
    # ---------------- T3
    L.append("## 4. T3 决策矩阵（卖 call − 在 K 挂限价单，到期时点，每 1 元初始持仓）")
    L.append("")
    L.append("格内均值名字等权；CI 为季度块自助；“LMT 显著”= CI 上限 < 0，“CC 显著”= CI 下限 > 0。“跨”含时点一致三态的“不确定”。"
             "完整表 `t3_matrix.csv`；§5 查表 `t3_lookup.csv`（名字格季度块 ≥ 8 用名字格，否则借用合并组格）。")
    L.append("")
    for lev in ["合并", "持仓组"] + list(md.SUB_SCOPES):
        g = mtx[(mtx.level == lev) & (mtx.earn != "全部")]
        if g.empty:
            continue
        tag = r7_tag(lev, ctx["name_ne"])
        ne_txt = "、".join(f"{t} {ctx['name_ne'].get(t, 0)}" for t in md.SCOPES.get(lev, []))
        note = {"只列数字": f"；§2 R7：成员全期不同（名字, 到期）{ne_txt}，有名字 < {md.MIN_NE_NAME}，只列数字，不下结论",
                "探索": "；§2 R7 版本，探索，不进检验族"}.get(tag, "")
        L.append(f"**{lev}**（行 = 期限档 × 财报，列 = 虚值档；格内为 T3 均值、判定与张数{note}）：")
        L.append("")
        rows = []
        for tb in DTE_BINS:
            for ek in ("不跨", "跨"):
                rec = {"期限档": tb, "财报": ek}
                for ob in OTM_BINS:
                    r = g[(g.dte_bin == tb) & (g.otm_bin == ob) & (g.earn == ek)].iloc[0]
                    rec[ob] = f"{pct(r.T3_mean)} {r.flag}（{r.n}）"
                rows.append(rec)
        L.extend(md_table(pd.DataFrame(rows)))
        L.append("")
    if len(nm_lmt):
        L.append("名字格中 LMT 显著的格（探索）：")
        L.append("")
        x = nm_lmt.sort_values(["level", "dte_bin", "otm_bin", "earn"])
        L.extend(md_table(pd.DataFrame({"名字": x.level, "期限档": x.dte_bin, "虚值档": x.otm_bin, "财报": x.earn,
                                        "T3 均值": x.T3_mean.map(pct),
                                        "95% CI": [f"[{pct(a)}, {pct(b)}]" for a, b in zip(x.ci_lo, x.ci_hi)],
                                        "张数": x.n, "季度块": x.n_blocks})))
        L.append("")
    if len(nm_cc):
        L.append("名字格中 CC 显著的格（探索；是否满足 §6 条件见 cc_wording_ok 列）：")
        L.append("")
        x = nm_cc.sort_values(["level", "dte_bin", "otm_bin", "earn"])
        L.extend(md_table(pd.DataFrame({"名字": x.level, "期限档": x.dte_bin, "虚值档": x.otm_bin, "财报": x.earn,
                                        "T3 均值": x.T3_mean.map(pct),
                                        "95% CI": [f"[{pct(a)}, {pct(b)}]" for a, b in zip(x.ci_lo, x.ci_hi)],
                                        "三段为正": x.n_periods_pos, "持仓组同格": x.hold_same_cell.map(pct),
                                        "满足 §6": x.cc_wording_ok.map({True: "是", False: "否"})})))
        L.append("")
    L.append("### 4.1 给基金经理的摘要（组层面：满足 §6、CI 不含 0 或 Holm 未判为不通过的格）")
    L.append("")
    L.append("“满足 §6”= CI 在 0 之上、三段至少两段为正、持仓组同格为正；“Holm 后”= 组层面 "
             f"{len(mtx[(mtx.kind == '组') & (mtx.earn != '全部')])} 格同时检验的 Holm 校正（原始 p 以 {md.B_HIGH:,} 次自助重算，"
             f"括号内为 Holm p 的蒙特卡罗区间，整体 < {st.ALPHA} 为通过、跨过 {st.ALPHA} 为近阈值）；“与 DTE 25–52”对照 §5 下判断的期限"
             "（用户期限 1–2 个月）。名字构成（§2 R7）：“去掉 INTC”“去掉 FORM ENTG”“去掉薄名字”为同格去掉这些名字后的名字等权 T3 与 CI；"
             f"薄名字 = 格内有候选、且全期不同（名字, 到期）< {md.MIN_NE_NAME} 或格内不同到期 < {md.THIN_CELL_EXP} 的名字；"
             "“依赖薄名字”= 去掉后 CI 的方向结论改变（或季度块不足、无样本）。逐名数字见 `t3_robust.csv`。白话摘要见 §0。")
    L.append("")
    L.extend(md_table(t3_pm_table(mtx, ctx["robust"])))
    L.append("")
    L.append("### 4.2 与 T 研究 §4 对照（`t3_vs_T_trim.csv`）")
    L.append("")
    L.append("映射：T 研究 " + "，".join(f"{k} 天 → {v} 天档" for k, v in TRIM_TENOR.items())
             + f"（本研究候选 DTE ≤ {DTE_BINS[-1].split('–')[-1]}，超出的 T 研究期限只映射到最近档）；"
             + "，".join(f"x = {int(round(100*k))}% → {v}" for k, v in TRIM_X.items())
             + "；ein=1/0 → 跨/不跨。T 研究按日起点、复权口径、`earnings_in_window`（t 日盘后公布记为跨）；"
             "本研究按周首戳全部候选、未复权加显式股息、时点一致三态。逐合约差异来源见 `research/cc14/rich/panel/PANEL.md` §6。")
    L.append("")
    agg = []
    for (dte, stratum), g in cmp_.groupby(["T_target_dte", "T_stratum"]):
        gg = g.dropna(subset=["T3_mean"])
        agg.append({"T 期限": dte, "T 分层": stratum, "格数": len(g), "均值同号": int(gg.same_sign.sum()),
                    "判定相同": int(gg.same_verdict.sum()), "T 研究 LMT/CC": f"{int((g.T_verdict=='LMT 显著').sum())}/{int((g.T_verdict=='CC 显著').sum())}",
                    "本研究 LMT/CC": f"{int((gg.flag=='LMT 显著').sum())}/{int((gg.flag=='CC 显著').sum())}"})
    L.extend(md_table(pd.DataFrame(agg)))
    L.append("")
    diffv = cmp_.dropna(subset=["T3_mean"])
    diffv = diffv[~diffv.same_verdict]
    if len(diffv):
        L.append("判定不同的格：")
        L.append("")
        L.extend(md_table(pd.DataFrame({"名字": diffv.ticker, "T 期限": diffv.T_target_dte, "x": diffv.T_x, "分层": diffv.T_stratum,
                                        "T 研究": [f"{pct(a)} [{pct(b)}, {pct(c)}] {v}" for a, b, c, v in
                                                 zip(diffv.T_mean, diffv.T_ci_lo, diffv.T_ci_hi, diffv.T_verdict)],
                                        "本研究": [f"{pct(a)} [{pct(b)}, {pct(c)}] {v}（{n}）" for a, b, c, v, n in
                                                zip(diffv.T3_mean, diffv.ci_lo, diffv.ci_hi, diffv.flag, diffv.n)]})))
        L.append("")
    # ---------------- 用语
    L.append("## 5. 用语与使用限制")
    L.append("")
    L.append("- 本页不使用“贵”字下结论：§6 规定“贵”只用于 A1 格（Holm 校正、三段同号），A3/A6 与名字层面的结果一律为探索。")
    L.append("- “卖 call 比挂单更划算”只在 T3 的 CI 在 0 之上、三段中至少两段为正、持仓组同格为正时使用；上表“满足 §6”列逐格给出。")
    L.append("- T4 只与 T3 并列出现；T4 不是增加的收益，卖 call 的代价在 T3 中（触及 K 后回落时限价单已成交而 call 未被行权）。")
    L.append("- T3 含方向暴露，与 T 研究同口径；T1 经 δ 对冲，残余取决于 Γ 所在位置的实现方差。")
    cov = ctx["own_cov"]
    no_own = [t for t in T14 if cov.get(t, (0, 0))[0] == 0]
    part = [f"{t}（本股模型 0 张、合并模型 {cov[t][1]} 张）" for t in no_own if t in cov and cov[t][1] > 0]
    none_ = [t for t in no_own if t not in cov or cov[t][1] == 0]
    L.append(f"- 十四只中，{ctx['last_year']} 年没有本股模型预测的名字：{'、'.join(no_own)}。其中有合并模型预测的："
             f"{'、'.join(part) if part else '无'}；两个模型都没有预测（面板中没有该年特征齐全的候选）的：{'、'.join(none_) if none_ else '无'}。"
             "这些名字只能“借用同业模型”；§5 的价格路径检验不在本脚本内。")
    L.append("")
    L.append("## 6. 与规格的差异")
    L.append("")
    L.append("下列各条是相对规格 v0.3 §4（及其引用的 §1、§3、§6）的全部差异；同一清单写入 `run_manifest_model.json` 与 "
             "`run_manifest_rule.json` 的 deviations。")
    L.append("")
    for d in md.ALL_DEVIATIONS:
        L.append(f"- {d}")
    L.append("")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


DEVIATIONS = md.DEVIATIONS_A6_T3   # 全部差异的清单在 model.py（ALL_DEVIATIONS），两个运行清单都写全表


def own_coverage(panel: pd.DataFrame, pred: pd.DataFrame) -> dict:
    """最近打分年每名有预测的行数：{ticker: (本股模型 own_ok 行数, 合并模型行数)}。"""
    Y = max(md.YEARS)
    m = (panel.t.dt.year == Y).to_numpy()
    p = pred[m]
    cov = {tk: (int(g.own_ok.sum()), int(g.pooled_ok.sum())) for tk, g in p.groupby("ticker")}
    return {"own_cov": cov, "last_year": Y}


def main():
    t0 = datetime.now(timezone.utc)
    panel = md.load_panel()
    pred = pd.read_parquet(md.PRED)
    cd = pd.read_parquet(md.CHAINDAY, columns=["ticker", "t", "decision"])
    decision = cd[cd.decision][["ticker", "t"]].drop_duplicates()
    sels, trs, summs, phs, years, sshare = [], [], [], [], [], []
    scopes = dict(md.SCOPES)   # 合并、持仓组、对照组 + §2（R7）两个持仓组版本（探索，不进检验族）
    for model in md.MODELS:
        names = md.POOL21
        sel, tr = build_trades(panel, decision, pred, model, names)
        sels.append(sel)
        trs.append(tr.assign(model=model))
        tq = trigger_quarters(sel)
        for period, t_ in ((PERIOD_ALL, tr), (PERIOD_SAME, restrict_same_period(tr, tq))):
            s, p = a6_stats(t_, model, scopes, period, uncond_ref=tr)
            s = s.merge(stamp_shares(sel, model, scopes), on=["model", "x", "scope"], how="left")
            summs.append(s)
            phs.append(p)
        years.append(a6_by_year(tr, model, scopes))
        sshare.append(stamp_shares_by_year(sel, model))
    sel = pd.concat(sels, ignore_index=True)
    tr = pd.concat(trs, ignore_index=True)
    a6y = pd.concat(years, ignore_index=True)
    a6y.to_csv(OUT / "a6_by_year.csv", index=False)
    gate = pd.read_csv(OUT / "a3_gate_by_year.csv").merge(pd.concat(sshare, ignore_index=True), on=["model", "Y"], how="left")
    gate.to_csv(OUT / "a6_gate_by_year.csv", index=False)
    keep = ["model", "x", "ticker", "stamp", "t", "expiry", "e_session", "strike", "S", "bid", "mid", "dte", "moneyness",
            "pred", "n_hist", "frac_below", "evaluable", "trigger"]
    sel[keep].to_parquet(SEL, index=False)
    tkeep = keep + ["group", "phase", "realised", "T1_mid", "T1_bid", "vega_S", "T3", "T4"]
    tr[tkeep].to_parquet(TRADES, index=False)
    a6 = pd.concat(summs, ignore_index=True)
    a6.to_csv(OUT / "a6_summary.csv", index=False)
    pd.concat(phs, ignore_index=True).to_csv(OUT / "a6_phases.csv", index=False)
    # 逐名（探索）
    byn = []
    for model in md.MODELS:
        t_m = tr[tr.model == model]
        sc_n = {tk: [tk] for tk in md.POOL21}
        s, _ = a6_stats(t_m, model, sc_n, PERIOD_ALL)
        s = s.merge(stamp_shares(sel, model, sc_n), on=["model", "x", "scope"], how="left")
        byn.append(s)
    pd.concat(byn, ignore_index=True).to_csv(OUT / "a6_by_name.csv", index=False)
    # T3 决策矩阵
    mtx = t3_matrix(panel)
    mtx.to_csv(OUT / "t3_matrix.csv", index=False)
    look = t3_lookup(mtx)
    look.to_csv(OUT / "t3_lookup.csv", index=False)
    cmp_ = compare_trim(mtx)
    cmp_.to_csv(OUT / "t3_vs_T_trim.csv", index=False)
    rob = t3_robust(panel, mtx)
    rob.to_csv(OUT / "t3_robust.csv", index=False)
    ctx = {"run_utc": t0.isoformat(timespec="seconds"), "train": pd.read_csv(OUT / "a3_train.csv"),
           "spearman": pd.read_csv(OUT / "a3_spearman.csv"),
           "spearman_q": pd.read_csv(OUT / "a3_spearman_quarterly.csv", dtype={"quarter": str}), "r2": pd.read_csv(OUT / "a3_r2.csv"),
           "qdiff": pd.read_csv(OUT / "a3_quintile_diff.csv"), "quint": pd.read_csv(OUT / "a3_quintiles.csv"),
           "a6": a6, "t3": mtx, "cmp": cmp_, "lookup": look, "a6_year": a6y, "gate": gate,
           "lookahead": pd.read_csv(OUT / "a3_lookahead.csv"), "robust": rob, "name_ne": name_expiry_counts(panel),
           **own_coverage(panel, pred)}
    write_report(ctx, OUT / "MODEL.md")
    outputs = [SEL, TRADES] + [OUT / f for f in ["a6_summary.csv", "a6_phases.csv", "a6_by_name.csv", "a6_by_year.csv",
                                                 "a6_gate_by_year.csv", "t3_matrix.csv", "t3_robust.csv",
                                                 "t3_lookup.csv", "t3_vs_T_trim.csv", "MODEL.md"]]
    inputs = [md.PANEL, md.PRED, md.CHAINDAY, TRIM_MATRIX, TRIM_DOC, SPEC] + \
             [OUT / f for f in ["a3_train.csv", "a3_spearman.csv", "a3_spearman_quarterly.csv", "a3_r2.csv", "a3_quintile_diff.csv",
                                "a3_quintiles.csv", "a3_gate_by_year.csv", "a3_lookahead.csv"]] + \
             [md.OUT_DATA / f"fit_{m}.json" for m in md.MODELS]
    manifest = {
        "script": md.rel(Path(__file__)), "spec": "research/cc14/rich/SPEC.md v0.3 §4 A6、T3 决策矩阵",
        "run_utc": t0.isoformat(timespec="seconds"),
        "inputs_sha256": {md.rel(p): md.sha256(p) for p in inputs},
        "code_sha256": {md.rel(p): md.sha256(p) for p in [Path(__file__).resolve(), Path(md.__file__).resolve(),
                                                          Path(rp.__file__).resolve(), Path(st.__file__).resolve()]},
        "parameters": {"xs": XS, "x_tol": X_TOL, "dte_range": DTE_RANGE, "dte_target": DTE_TARGET, "hist_min": HIST_MIN,
                       "top_share": TOP_SHARE, "phases": PHASES, "min_trigger": MIN_TRIGGER,
                       "min_rule_trades": MIN_RULE_TRADES, "bootstrap_B": md.B, "seed": md.SEED,
                       "holm_bootstrap_B": md.B_HIGH, "holm_seed": md.SEED_HIGH, "holm_z_mc": st.Z_MC, "alpha": st.ALPHA,
                       "min_ne_name": md.MIN_NE_NAME, "thin_cell_expiries": md.THIN_CELL_EXP,
                       "scopes": md.SCOPES, "r7_scopes": md.R7_SCOPES,
                       "min_blocks": md.MIN_BLOCKS, "ew5": EW5, "trim_mapping": {"tenor": TRIM_TENOR,
                       "x": {str(k): v for k, v in TRIM_X.items()}, "stratum": TRIM_STRATUM}},
        "deviations": md.ALL_DEVIATIONS,
        "counts": {"selection_rows": int(len(sel)), "trades": int(len(tr)), "t3_cells": int(len(mtx))},
        "outputs": {md.rel(p): md.sha256(p) for p in outputs},
    }
    (OUT / "run_manifest_rule.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str),
                                                encoding="utf-8")
    print(a6[["model", "period", "x", "scope", "n_rule_mean", "n_uncond_mean", "trigger_rate", "flag", "T1_vol_bid_diff",
              "T1_vol_bid_diff_lo", "T1_vol_bid_diff_hi", "T3_ann_diff"]].to_string(index=False))


if __name__ == "__main__":
    main()
