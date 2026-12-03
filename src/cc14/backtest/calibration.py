"""cc14 §13.4 模型校准：在真实 bid 回测面板上检验模型 A 的 E[X]、P(被行权) 与分布（PIT），并给出 δ、φ。

规格：research/cc14/MODEL_SPEC.md v0.3 §13.4 (a)–(f)，另见 §9.1（δ）、§12（φ）。面板由 panel.py 生成，
序列回放复用 strategies.py 的选约与序列函数（只读导入）。

样本
- 面板 data/cc14/backtest/panel.parquet 中已实现（X 非空、未跨拆股）的候选合约。
- 组：持仓组 = A 层 + 校准样本（MU INTC LITE FORM WDC MXL ENTG；与 strategies.py 的"持仓组"相同，MRVL 只列出、
  不进合并统计）；对照组 = 十四只同业（非持仓选入）；合并 = 两组之和。
- σ 口径：选定方法（vol.selected_method()）与 F1 各一套（v0.3 §13.2）；μ：μ1_t（可实现）与 ĝ（事后诊断）。
- 分段：全期、P1（起点–2022-12）、P2（2023–2024）、P3（2025-01–2026-09）、剔除 2025–26（§13.0.1）；
  子集：全部、不跨财报（只检验 σ_P）、跨财报（σ_P + J）。

推断（§13.4 (a)）
- 推断单位 = 戳：季度块自助 10000 次，按决策日所在日历季度整块抽取（一块 = 该季度内所有名字的所有戳及其全部候选）；
  合并组每次抽样对所有名字取同一批季度。点估计按候选等权为主（预先规定），偏差、δ、信号实现另报戳等权
  （每戳权重 1，戳内候选均分）。块数（有数据的季度）< 8 时不报 CI。
- 蒙特卡洛护栏：判定用的 CI 若端点贴近参照值（自助抽样落在参照值另一侧的比例与 2.5% 相差 ≤ 2 个二项标准误），
  判"边缘（随抽样种子变化）"，不下显著结论。
- 有效样本数 = 不同 (名字, 到期) 的个数；另报戳数与季度块数。
- 同一 (组, 分段) 的全部指标、两套 σ、两种 μ 共用同一批抽样，因此 σ 之间、μ 之间的差可以配对比较。

指标
- (a) 按预测 E[X]/S 分十组（等频），报组均值（预测、实现）、实现 − 预测及 CI；斜率（实现对预测的 OLS）、
  Spearman（秩在全样本上计算一次，自助时秩固定）、可靠性 REL = Σ_k n_k·(预测均值_k − 实现均值_k)²/n；
  另报戳内 Spearman（每戳 ≥ 5 个候选，戳等权平均）与"戳内 E[X] 最高者 − 戳内平均"的实现差。
- (b) 偏差 = mean(预测 − 实现)；μ1 与 ĝ 各一次；漂移成分 = 偏差(μ1) − 偏差(ĝ) = mean(E[X|μ1] − E[X|ĝ])。
  σ_P 看 ĝ 下"不跨财报"子集的偏差；J 看 ĝ 下"跨财报 − 不跨财报"的偏差差。
- (c) PIT：每个名字 U-δ0.20 的非重叠序列（相位 0；10 个相位合并作敏感性），u = F_A(S_e | μ = ĝ)（面板列 u_ghat_<σ>）。
- (d) P(被行权) 按预测概率五等分（等频）的可靠性，μ1 与 ĝ 各一次。
- (e) δ = ĝ 校准下预测 E[X|ĝ]/S > 0 的候选的 mean(预测 − 实现)，下限 0（单位：占 S 的比例，与 §9.1 的 E[X]/S 同单位）。
  主值取合并组、全期（预先规定）；持仓组、对照组与分段另报。
- (f) φ = Var_q(A_q − ΣP_q) / mean_q ΣP(1 − P)_q，q = 日历季度，下限 1。交易 = M-μ1[σ] 的非重叠序列（§12 检验的对象
  是实际卖出的合约），P = P(被行权 | μ1_t)（实盘检验用 μ_base，是可实现量）；10 个相位各算一次取平均。
  主值取持仓组（预先规定：名字构成与实盘组合最接近）；对照组、合并、U-δ0.20 与 ĝ 版本作敏感性。

σ 口径判定（预先规定）：合并组、全期、μ = ĝ 的 REL 较低者为"校准更好"，要求配对自助差的 95% CI 不含 0；
  否则判"无显著差别"，维持 §8 的选定方法。μ1 下的 REL 与"E[X|μ1] > 0 的候选的实现均值"作辅助。

输出（research/cc14/backtest/calibration/）
  summary.csv            每 (σ, μ, 组或名字, 分段, 子集) 一行的全部校准指标
  drift.csv              漂移成分（μ1 与 ĝ 偏差之差）
  decile_<σ>.csv         十分组表（(a)，全期、全部子集；μ1 与 ĝ）
  reliability_<σ>.csv    P(被行权) 五分组可靠性（(d)）
  pit_<σ>.csv            PIT（(c)），逐名与各组
  sigma_compare.csv      σ 口径配对比较
  phi_detail.csv         φ 的逐 (σ, 策略, P 口径, 组) 结果
  delta.json、phi.json、CALIBRATION.md、run_manifest_calibration.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import chi2 as chi2_dist
from scipy.stats import norm
from scipy.stats import rankdata

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc14.model import common, vol  # noqa: E402
import panel as pnl  # noqa: E402
import strategies as stg  # noqa: E402

OUT = ROOT / "research" / "cc14" / "backtest" / "calibration"
N_BOOT = 10000
MARGINAL = "边缘（随抽样种子变化）"
MC_Z = 2.0          # 蒙特卡洛护栏：CI 端点贴近参照值（尾部比例与 2.5% 相差 ≤ MC_Z 个二项标准误）时判"边缘"
SEED = stg.SEED
BLOCKS_MIN = stg.BLOCKS_MIN
N_DECILE = 10
N_PGROUP = 5
MIN_WITHIN = 5
SIGMAS = pnl.SIGMAS
MUS = ("mu1", "ghat")
SEL_METHOD = vol.selected_method()
SIGMA_LABEL = {"sel": f"{SEL_METHOD}（选定）", "F1": "F1（旧口径）"}
SIGMA_SHORT = {"sel": SEL_METHOD, "F1": "F1"}
MU_LABEL = {"mu1": "μ = μ1_t（可实现）", "ghat": "μ = ĝ（事后诊断）"}
GROUPS = {"holding": pnl.HOLD_A + pnl.HOLD_CAL, "control": list(pnl.CTRL)}
GROUPS["pooled"] = GROUPS["holding"] + GROUPS["control"]
GROUP_LABEL = {"holding": "持仓组（十四只中有历史期权的七只）", "control": "对照组（非持仓选入）",
               "pooled": "合并（持仓组 + 对照组）"}
GROUP_SHORT = {"holding": "持仓组", "control": "对照组", "pooled": "合并"}
PERIODS = ["all", "P1", "P2", "P3", "ex2526"]
PERIOD_LABEL = pnl.PERIOD_LABEL
SUBSETS = {"all": None, "nocross": False, "cross": True}
SUBSET_LABEL = {"all": "全部", "nocross": "不跨财报", "cross": "跨财报"}
DELTA_PRIMARY = ("pooled", "all")
PHI_PRIMARY = "holding"
PIT_STRATEGY = next(s for s in stg.STRATEGIES if s["name"] == "U-δ0.20")
PHI_STRATEGY = {s: next(x for x in stg.STRATEGIES if x["name"] == f"M-μ1[{s}]") for s in SIGMAS}


# ================================================================== 小工具
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    return pnl.rel(p)


def ci(x) -> tuple[float, float]:
    return stg.ci(np.asarray(x, float))


def period_mask(t: pd.Series, per: str) -> np.ndarray:
    a, b = stg.PERIOD_RANGE[per]
    t = pd.to_datetime(t)
    return ((t >= a) & (t <= b)).to_numpy()


def subset_mask(cross: pd.Series, sub: str) -> np.ndarray:
    v = SUBSETS[sub]
    c = cross.astype(bool).to_numpy()
    return np.ones(len(c), bool) if v is None else (c == v)


def equal_bins(x: np.ndarray, k: int) -> np.ndarray:
    """等频分组（0..k−1），按秩（并列按出现次序）切分，保证各组数目相差 ≤ 1。"""
    n = len(x)
    if n == 0:
        return np.zeros(0, int)
    r = np.empty(n, int)
    r[np.argsort(x, kind="mergesort")] = np.arange(n)
    return np.minimum((r * k) // n, k - 1)


class Boot:
    """季度块自助：W 为 (B, Q) 的抽中次数矩阵；sums(q, v) 返回 (点估计总和, 每次抽样的总和)。"""

    def __init__(self, quarters, key, n_boot: int = N_BOOT):
        self.quarters = np.unique(np.asarray(quarters, int))
        self.Q = len(self.quarters)
        self.B = n_boot
        self.W = stg.boot_weights(self.Q, n_boot, stg.rng_for("calibration", *key)) if self.Q else np.zeros((n_boot, 0))

    def qsum(self, q, v) -> np.ndarray:
        idx = np.searchsorted(self.quarters, np.asarray(q, int))
        return np.bincount(idx, weights=np.asarray(v, float), minlength=self.Q)

    def sums(self, q, v):
        s = self.qsum(q, v)
        return float(s.sum()), self.W @ s

    def many(self, q, arrays: dict):
        pt, bs = {}, {}
        for k, v in arrays.items():
            pt[k], bs[k] = self.sums(q, v)
        return pt, bs


def _safe_div(a, b):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(np.asarray(b) != 0, np.asarray(a, float) / np.where(np.asarray(b) != 0, b, 1.0), np.nan)


# ================================================================== (a)(b) 候选层指标
def cand_arrays(x: np.ndarray, y: np.ndarray, pa: np.ndarray, asg: np.ndarray, k: int = N_DECILE,
                w: np.ndarray | None = None) -> dict:
    """充分统计量（逐行），之后按季度求和。x = 预测 E[X]/S，y = 实现 X/S，pa = 预测 P(被行权)，asg = 实际被行权；
    w = 戳等权权重（缺省全 1，此时 *_sw 与候选等权相同）。"""
    rx, ry = rankdata(x), rankdata(y)
    w = np.ones(len(x)) if w is None else np.asarray(w, float)
    a = {"n": np.ones(len(x)), "sx": x, "sy": y, "sxx": x * x, "sxy": x * y, "syy": y * y,
         "srx": rx, "sry": ry, "srxx": rx * rx, "sryy": ry * ry, "srxy": rx * ry, "sp": pa, "sa": asg,
         "wn": w, "wsx": w * x, "wsy": w * y}
    b = equal_bins(x, k)
    for j in range(k):
        m = (b == j).astype(float)
        a[f"n_{j}"] = m
        a[f"d_{j}"] = (x - y) * m
    return a


def cand_stats(d: dict, k: int = N_DECILE) -> dict:
    """由（点或自助）总和计算指标；对自助数组逐元素向量化。"""
    n = d["n"]
    with np.errstate(invalid="ignore", divide="ignore"):
        mx, my = d["sx"] / n, d["sy"] / n
        vx = d["sxx"] / n - mx * mx
        cxy = d["sxy"] / n - mx * my
        slope = cxy / vx
        mrx, mry = d["srx"] / n, d["sry"] / n
        vrx = d["srxx"] / n - mrx * mrx
        vry = d["sryy"] / n - mry * mry
        spear = (d["srxy"] / n - mrx * mry) / np.sqrt(vrx * vry)
        rel_ = 0.0
        for j in range(k):
            nj = d[f"n_{j}"]
            rel_ = rel_ + np.where(nj > 0, d[f"d_{j}"] ** 2 / np.where(nj > 0, nj, 1.0), 0.0)
        rel_ = rel_ / n
        wmx, wmy = d["wsx"] / d["wn"], d["wsy"] / d["wn"]
    return {"mean_pred": mx, "mean_real": my, "bias": mx - my, "slope": slope, "intercept": my - slope * mx,
            "spearman": spear, "rel": rel_, "mean_p_assign": d["sp"] / n, "assign_rate": d["sa"] / n,
            "assign_gap": (d["sa"] - d["sp"]) / n, "mean_pred_sw": wmx, "mean_real_sw": wmy, "bias_sw": wmx - wmy}


def within_stamp(df: pd.DataFrame, xcol: str, ycol: str = "x_pct") -> pd.DataFrame:
    """每戳：候选数、戳内 Spearman（≥ MIN_WITHIN 个候选且两边都有变化）、E[X] 最高者的实现 − 戳内平均实现。"""
    g = df[["stamp_id", "q", xcol, ycol]].copy()
    gb = g.groupby("stamp_id", sort=False)
    g["rx"] = gb[xcol].rank()
    g["ry"] = gb[ycol].rank()
    g["rxx"], g["ryy"], g["rxy"] = g.rx ** 2, g.ry ** 2, g.rx * g.ry
    g["xx"], g["xy"] = g[xcol] ** 2, g[xcol] * g[ycol]
    s = g.groupby("stamp_id", sort=False).agg(q=("q", "first"), n=("rx", "size"), srx=("rx", "sum"),
                                                sry=("ry", "sum"), srxx=("rxx", "sum"), sryy=("ryy", "sum"),
                                                srxy=("rxy", "sum"), ymean=(ycol, "mean"), xmean=(xcol, "mean"),
                                                sxx=("xx", "sum"), sxy=("xy", "sum"))
    with np.errstate(invalid="ignore", divide="ignore"):
        n = s.n.values.astype(float)
        vx = s.srxx / n - (s.srx / n) ** 2
        vy = s.sryy / n - (s.sry / n) ** 2
        rho = (s.srxy / n - (s.srx / n) * (s.sry / n)) / np.sqrt(vx * vy)
    rho = np.where((n >= MIN_WITHIN) & (vx > 1e-12) & (vy > 1e-12), rho, np.nan)
    top_idx = df.groupby("stamp_id", sort=False)[xcol].idxmax()
    ytop = df.loc[top_idx.values, ycol].to_numpy()
    s["rho"] = rho
    # 戳内去均值的离差积与平方和（固定效应斜率 = Σ fe_num / Σ fe_den）
    s["fe_num"] = s.sxy - n * s.xmean * s.ymean
    s["fe_den"] = s.sxx - n * s.xmean ** 2
    s["top_minus_mean"] = np.where(n >= 2, pd.Series(ytop, index=top_idx.index).reindex(s.index).values - s.ymean.values,
                                   np.nan)
    return s.reset_index()


def within_stats(ws: pd.DataFrame, boot: Boot):
    r_ok = np.isfinite(ws.rho.values)
    t_ok = np.isfinite(ws.top_minus_mean.values)
    xb, yb = ws.xmean.values, ws.ymean.values
    pt, bs = boot.many(ws.q.values, {"nr": r_ok.astype(float), "sr": np.where(r_ok, ws.rho.values, 0.0),
                                     "nt": t_ok.astype(float), "st": np.where(t_ok, ws.top_minus_mean.values, 0.0),
                                     "fn": ws.fe_num.values, "fd": ws.fe_den.values,
                                     "bn": np.ones(len(ws)), "bx": xb, "by": yb, "bxx": xb * xb, "bxy": xb * yb})

    def f(d):
        with np.errstate(invalid="ignore", divide="ignore"):
            mx, my = d["bx"] / d["bn"], d["by"] / d["bn"]
            return {"within_spearman": d["sr"] / d["nr"], "top_minus_mean": d["st"] / d["nt"],
                    "within_slope": d["fn"] / d["fd"],
                    "between_slope": (d["bxy"] / d["bn"] - mx * my) / (d["bxx"] / d["bn"] - mx * mx)}
    return f(pt), f(bs), int(r_ok.sum()), int(t_ok.sum())


def sample_counts(df: pd.DataFrame) -> dict:
    return {"n_cand": int(len(df)), "n_stamps": int(df.stamp_id.nunique()), "n_eff": int(df.ne_id.nunique()),
            "n_names": int(df.ticker.nunique()), "n_quarters": int(df.q.nunique())}


# 判定用指标的参照值：CI 是否含参照值决定结论，故另存"自助抽样落在参照值另一侧的比例"与蒙特卡洛边缘标记
REF = {"bias": 0.0, "bias_sw": 0.0, "within_slope": 0.0, "between_slope": 0.0, "top_minus_mean": 0.0, "spearman": 0.0,
       "within_spearman": 0.0, "assign_gap": 0.0, "bias_mu1": 0.0, "bias_ghat": 0.0, "drift_component": 0.0,
       "bias_mu1_sw": 0.0, "bias_ghat_sw": 0.0, "drift_component_sw": 0.0, "mean_real": 0.0, "mean_real_sw": 0.0,
       "gap": 0.0, "gap_sw": 0.0, "drift_part": 0.0, "drift_part_sw": 0.0, "non_drift_part": 0.0,
       "delta_raw": 0.0, "delta_raw_sw": 0.0, "diff_sel_minus_F1": 0.0, "p_gt90": 0.10, "p_gt95": 0.05,
       "p_lt10": 0.10, "p_lt05": 0.05, "p_tail2": 0.20, "p_tail2_05": 0.10, "mean_u": 0.5, "mean_z": 0.0,
       "sd_z": 1.0, "mean_z_resid": 0.0, "mean_z_noclip": 0.0, "sd_z_noclip": 1.0}


def tail_frac(bs_vals, ref: float) -> tuple[float, int]:
    """自助抽样中落在参照值两侧的较小比例（百分位 95% CI 不含 ref ⇔ 该比例 < 2.5%），及有效抽样数。"""
    x = np.asarray(bs_vals, float)
    x = x[np.isfinite(x)]
    if x.size < 100:
        return np.nan, int(x.size)
    return float(min((x <= ref).mean(), (x >= ref).mean())), int(x.size)


def mc_marginal(tail: float, n: int) -> bool:
    """尾部比例与 2.5% 的距离在 MC_Z 个二项标准误以内 ⇒ "CI 是否含参照值"随抽样种子变化。"""
    if not np.isfinite(tail) or n <= 0:
        return False
    return bool(abs(tail - 0.025) <= MC_Z * np.sqrt(0.025 * 0.975 / n))


def add_ci(row: dict, name: str, bs_vals, n_q: int, ref: float | None = None):
    ok = n_q >= BLOCKS_MIN and bs_vals is not None
    if ok:
        row[f"{name}_lo"], row[f"{name}_hi"] = ci(bs_vals)
    else:
        row[f"{name}_lo"] = row[f"{name}_hi"] = np.nan
    ref = REF.get(name) if ref is None else ref
    if ref is not None:
        t, n = tail_frac(bs_vals, ref) if ok else (np.nan, 0)
        row[f"{name}_tail"] = t
        row[f"{name}_mc"] = mc_marginal(t, n)


def stamp_weights(df: pd.DataFrame) -> np.ndarray:
    """戳等权：每行权重 = 1 / 该戳在本子集内的候选数（每个戳合计权重 1）。"""
    return 1.0 / df.groupby("stamp_id", sort=False).stamp_id.transform("size").to_numpy(float)


CAND_METRICS = ("mean_pred", "mean_real", "bias", "slope", "intercept", "spearman", "rel", "mean_p_assign",
                "assign_rate", "assign_gap", "mean_pred_sw", "mean_real_sw", "bias_sw")
# 配对比较（σ 口径、J、漂移）要用到的自助数组；其余不保留以省内存（N_BOOT = 10000）
KEEP_BOOT = ("bias", "bias_sw", "rel", "spearman", "within_spearman", "within_slope", "top_minus_mean", "slope")
WITHIN_METRICS = ("within_spearman", "top_minus_mean", "within_slope", "between_slope")


def calib_cell(df: pd.DataFrame, s: str, mu: str, boot: Boot) -> tuple[dict, dict]:
    """一格（σ, μ, 行子集）：点估计 + 自助数组。"""
    x = df[f"ex_pct_{mu}_{s}"].to_numpy(float)
    y = df.x_pct.to_numpy(float)
    pa = df[f"p_assign_{mu}_{s}"].to_numpy(float)
    asg = df.assigned.to_numpy(float)
    pt, bs = boot.many(df.q.values, cand_arrays(x, y, pa, asg, w=stamp_weights(df)))
    P, BS = cand_stats(pt), cand_stats(bs)
    ws = within_stamp(df, f"ex_pct_{mu}_{s}")
    wp, wb, n_r, n_t = within_stats(ws, boot)
    P.update(wp)
    BS.update(wb)
    P["n_stamps_within"], P["n_stamps_top"] = n_r, n_t
    return P, BS


# ================================================================== 数据
def load_panel(path: Path = None) -> pd.DataFrame:
    p = pd.read_parquet(path or pnl.PANEL)
    return p


def realised_rows(p: pd.DataFrame) -> pd.DataFrame:
    d = p[p.ticker.isin(GROUPS["pooled"]) & ~p.span_split.astype(bool) & p.x_pct.notna()].copy()
    d["q"] = stg.quarter_code(d.t)
    d["stamp_id"] = d.ticker + "|" + pd.to_datetime(d.t).dt.strftime("%Y-%m-%d")
    d["ne_id"] = d.ticker + "|" + pd.to_datetime(d.expiry).dt.strftime("%Y-%m-%d")
    d["assigned"] = d.assigned.astype(float)
    return d.reset_index(drop=True)


# ================================================================== 序列回放（PIT 与 φ）
def replay_rows(nd, st: dict, offset: int) -> list[dict]:
    """与 strategies.replay 同一选约与序列规则，但返回所选面板行的全部列（含 u_ghat、p_assign）。"""
    def choose(i):
        df = nd.cands(i)
        j = stg.pick(df, st)
        if j is None:
            return None
        return df.iloc[j].to_dict()
    if offset >= len(nd.dates):
        return []
    return stg.run_sequence(nd.dates, choose, offset)


def sequences(panel: pd.DataFrame, stamps: pd.DataFrame, strategies: list[dict], names=None,
              offsets=range(stg.N_OFFSETS)) -> pd.DataFrame:
    rows = []
    for tk in (names or GROUPS["pooled"]):
        nd = stg.NameData(tk, panel, stamps)
        if len(nd.dates) == 0:
            continue
        for st in strategies:
            for k in offsets:
                for r in replay_rows(nd, st, k):
                    r = dict(r)
                    r.update({"strategy": st["name"], "offset": k})
                    rows.append(r)
    out = pd.DataFrame(rows)
    if len(out):
        out["excluded"] = out.span_split.astype(bool)
        out["q"] = stg.quarter_code(out.t)
    return out


# ================================================================== (c) PIT
PIT_KEYS = ["n"] + [f"b{j}" for j in range(10)] + ["gt90", "gt95", "lt10", "lt05", "su", "sz", "szz"]
Z_CLIP = 1e-3       # Φ⁻¹(u) 前把 u 截到 [0.001, 0.999]（|z| ≤ 3.09），防止极端 u 主导 z 的标准差
# 截断的来历：首版只看上尾，没有 Φ⁻¹(u)；第二版改用对称量时，sd Φ⁻¹(u) 与这一截断同时加入，阈值不是预先规定的，
# 是在首版结果之后的修订中定的。因此 mean、sd Φ⁻¹(u) 一律并列报告不截断的版本（*_noclip），结论不同时明说。
Z_CLIP_INTRODUCED = "第二版中与 sd Φ⁻¹(u) 一同加入的（首版只看上尾，没有 Φ⁻¹(u)），阈值不是预先规定的"


def pit_arrays(u: np.ndarray, zp: np.ndarray | None = None) -> dict:
    """PIT 充分统计量。尺度（σ_P、J 是否偏宽/偏窄）只能用对称量判断：两尾之和 P(u>0.90) + P(u<0.10)（目标 0.20）
    与 sd Φ⁻¹(u)（目标 1）；位置（漂移是否对齐）用 mean u（目标 0.5）与 mean Φ⁻¹(u)（目标 0）。单看一侧尾部会把位置
    偏移误读成尺度偏差。"""
    b = np.minimum(np.floor(u * 10).astype(int), 9)
    z = norm.ppf(np.clip(u, Z_CLIP, 1 - Z_CLIP))
    with np.errstate(divide="ignore", invalid="ignore"):
        zn = norm.ppf(u)                      # 不截断；u 在浮点上为 0 或 1 时为 ±∞，计数后不进均值与标准差
    fin = np.isfinite(zn)
    zn = np.where(fin, zn, 0.0)
    a = {"n": np.ones(len(u)), "su": u, "gt90": (u > 0.90).astype(float), "gt95": (u > 0.95).astype(float),
         "lt10": (u < 0.10).astype(float), "lt05": (u < 0.05).astype(float), "sz": z, "szz": z * z,
         "nclip": ((u < Z_CLIP) | (u > 1 - Z_CLIP)).astype(float),
         "nnc": fin.astype(float), "sznc": zn, "szznc": zn * zn}
    if zp is not None:
        zp = np.asarray(zp, float)
        a["nzp"] = np.isfinite(zp).astype(float)
        a["szp"] = np.where(np.isfinite(zp), zp, 0.0)
    for j in range(10):
        a[f"b{j}"] = (b == j).astype(float)
    return a


def pit_stats(d: dict) -> dict:
    n = d["n"]
    with np.errstate(invalid="ignore", divide="ignore"):
        out = {f"freq_{j + 1:02d}": d[f"b{j}"] / n for j in range(10)}
        out.update({"p_gt90": d["gt90"] / n, "p_gt95": d["gt95"] / n, "p_lt10": d["lt10"] / n,
                    "p_lt05": d["lt05"] / n, "mean_u": d["su"] / n})
        out["p_tail2"] = out["p_gt90"] + out["p_lt10"]
        out["p_tail2_05"] = out["p_gt95"] + out["p_lt05"]
        out["mean_z"] = d["sz"] / n
        out["sd_z"] = np.sqrt(np.maximum(d["szz"] / n - out["mean_z"] ** 2, 0.0) * n / (n - 1))
        if "nnc" in d:
            m = d["nnc"]
            out["n_clipped"] = d["nclip"]
            out["n_z_infinite"] = n - m
            out["mean_z_noclip"] = d["sznc"] / m
            out["sd_z_noclip"] = np.sqrt(np.maximum(d["szznc"] / m - out["mean_z_noclip"] ** 2, 0.0) * m / (m - 1))
        if "szp" in d:
            out["mean_z_alloc"] = d["szp"] / d["nzp"]
            out["mean_z_resid"] = out["mean_z"] - out["mean_z_alloc"]
        out["chi2"] = n * sum((out[f"freq_{j + 1:02d}"] - 0.1) ** 2 / 0.1 for j in range(10))
    return out


PIT_CI = ("p_gt90", "p_gt95", "p_lt10", "p_lt05", "mean_u", "p_tail2", "p_tail2_05", "mean_z", "sd_z", "mean_z_alloc",
          "mean_z_resid", "mean_z_noclip", "sd_z_noclip") + tuple(f"freq_{j:02d}" for j in range(1, 11))


def pit_table(seq: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """逐 σ、逐序列口径（相位 0 / 相位 0–9）、逐名字与组、逐子集。返回表与自助数组（σ 配对比较用）。"""
    rows, boots = [], {}
    s0 = seq[(seq.strategy == PIT_STRATEGY["name"]) & ~seq.excluded].copy()
    for seqk, sub0 in (("offset0", s0[s0.offset == 0]), ("offsets0-9", s0)):
        levels = [("group", g, GROUPS[g]) for g in GROUPS] + [("name", tk, [tk]) for tk in GROUPS["pooled"]]
        for lvl, who, mem in levels:
            d0 = sub0[sub0.ticker.isin(mem)]
            if d0.empty:
                continue
            boot = Boot(d0.q.values, ("pit", seqk, who))
            for subk in (SUBSETS if lvl == "group" else ["all"]):
                d = d0[subset_mask(d0.cross, subk)]
                if d.empty:
                    continue
                for s in SIGMAS:
                    u = d[f"u_ghat_{s}"].to_numpy(float)
                    ok = np.isfinite(u)
                    dd = d[ok]
                    zp = alloc_shift(dd, s) if "ghat_ex" in dd else None
                    pt, bs = boot.many(dd.q.values, pit_arrays(u[ok], zp))
                    P, BS = pit_stats(pt), pit_stats(bs)
                    nq = int(dd.q.nunique())
                    row = {"sigma": s, "sigma_label": SIGMA_LABEL[s], "sequence": seqk, "level": lvl, "who": who,
                           "who_label": GROUP_LABEL.get(who, who), "subset": subk, "n_trades": int(len(dd)),
                           "n_names": int(dd.ticker.nunique()), "n_quarters": nq,
                           "n_eff": int((dd.ticker + dd.expiry.astype(str)).nunique()), **P,
                           "chi2_p_naive": float(chi2_dist.sf(P["chi2"], 9)) if np.isfinite(P["chi2"]) else np.nan}
                    for m in PIT_CI:
                        add_ci(row, m, BS[m], nq)
                    row["ci_flag"] = "" if nq >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
                    rows.append(row)
                    boots[(s, seqk, lvl, who, subk)] = BS
    return pd.DataFrame(rows), boots


# ================================================================== ĝ 的财报日分摊（PIT 位置偏移的来源）
def ghat_event_split(ghat_csv: Path | None = None) -> pd.DataFrame:
    """ĝ（panel.ghat_table）用全部交易日：财报日 d、d+1 的收益与方差也平摊进了不跨财报的窗口。
    逐 (名字, 分段) 在 ĝ 的同一区间上重算：ĝ（全部日，核对 = ghat.csv）、ĝ_ex（剔除 common.excluded_days，
    即 σ_P 的样本口径）、区间内财报对（d、d+1 两日合计）对数收益的 ln 均值 e^J（c_ev）与方差。"""
    gh = pd.read_csv(ghat_csv or (pnl.OUT / "ghat.csv"), parse_dates=["window_start", "window_end"])
    rows = []
    for tk, g in gh.groupby("ticker", sort=False):
        lr = np.log(pnl.price_frame(tk).adj_close).diff().dropna()
        exd = common.excluded_days(tk)
        ev = common.event_windows(tk)
        for r in g.itertuples():
            x = lr[(lr.index > r.window_start) & (lr.index <= r.window_end)]
            xe = x[~x.index.isin(exd)]
            evw = ev[(ev.d > r.window_start) & (ev.d1 <= r.window_end)]
            jp = np.array([x.get(a, np.nan) + x.get(b, np.nan) for a, b in zip(evw.d, evw.d1)], float)
            jp = jp[np.isfinite(jp)]
            gfull = float(x.mean() * 252 + 0.5 * x.var(ddof=1) * 252) if len(x) > 1 else np.nan
            gex = float(xe.mean() * 252 + 0.5 * xe.var(ddof=1) * 252) if len(xe) > 1 else np.nan
            rows.append({"ticker": tk, "period": r.period, "window_start": r.window_start.date(),
                         "window_end": r.window_end.date(), "n_days": len(x), "n_excluded_days": int(len(x) - len(xe)),
                         "n_events": int(len(jp)), "ghat": r.ghat, "ghat_recomputed": gfull, "ghat_ex": gex,
                         "ghat_minus_ghat_ex": (r.ghat - gex) if np.isfinite(gex) else np.nan,
                         "event_mean_log": float(jp.mean()) if len(jp) else np.nan,
                         "event_c": float(np.log(np.mean(np.exp(jp)))) if len(jp) else np.nan,
                         "event_var": float(jp.var(ddof=1)) if len(jp) > 1 else np.nan})
    return pd.DataFrame(rows)


def attach_ghat_ex(seq: pd.DataFrame, split: pd.DataFrame) -> pd.DataFrame:
    m = split.set_index(["ticker", "period"])[["ghat_ex", "event_c", "event_var"]]
    return seq.join(m, on=["ticker", "period"])


def alloc_shift(dd: pd.DataFrame, s: str) -> np.ndarray:
    """ĝ 平摊财报日造成的 Φ⁻¹(u) 期望位移（近似）：模型 A 在 μ = ĝ 下把整段的平均增长（含财报日）均摊到每个窗口，
    跳空 J 已去均值（E[e^{J − c_J}] = 1）。不跨财报窗口的应有增长 = ĝ_ex·T，跨财报窗口 = ĝ_ex·T + n_events·c_ev；
    位移 = (应有 − ĝ·T) / sd，sd = √(σ̂²T + n_events·var_ev)。忽略 ξ、vfac 与股息，只作方向与量级参考。"""
    T = dd["T"].to_numpy(float)
    sig = dd[f"sigma_{s}"].to_numpy(float)
    ne = np.where(dd.cross.astype(bool).to_numpy(), dd.n_events.to_numpy(float), 0.0)
    c = np.nan_to_num(dd.event_c.to_numpy(float))
    v = np.nan_to_num(dd.event_var.to_numpy(float))
    num_ = (dd.ghat_ex.to_numpy(float) - dd.ghat.to_numpy(float)) * T + ne * c
    return num_ / np.sqrt(sig * sig * T + ne * v)


# ================================================================== (f) φ
def phi_one(tr: pd.DataFrame, pcol: str, boot: Boot, offsets) -> dict:
    """tr：一组名字的序列交易（已去掉剔除交易）；逐相位按季度求 A、E、V，φ_相位 = Var(D_q)/mean(V_q)，取相位平均。"""
    Q = boot.Q
    phis, bphis, detail = [], [], []
    for k in offsets:
        t = tr[tr.offset == k]
        if t.empty:
            continue
        P = t[pcol].to_numpy(float)
        A = boot.qsum(t.q.values, t.assigned.astype(float).values)
        E = boot.qsum(t.q.values, P)
        V = boot.qsum(t.q.values, P * (1 - P))
        m = (V > 0).astype(float)
        D = A - E
        nq = int(m.sum())
        if nq < 3:
            continue
        Dm = D[m > 0]
        phis.append(float(np.var(Dm, ddof=1) / V[m > 0].mean()))
        Wm = boot.W * m
        sw = Wm.sum(1)
        with np.errstate(invalid="ignore", divide="ignore"):
            mu = (Wm @ D) / sw
            var = (Wm @ (D * D) - sw * mu * mu) / (sw - 1)
            bphis.append(var / ((Wm @ V) / sw))
        detail.append({"offset": k, "n_trades": int(len(t)), "A": float(A.sum()), "E": float(E.sum()),
                       "V": float(V.sum()), "n_quarters": nq})
    if not phis:
        return {"phi_raw": np.nan, "phi_boot": None, "detail": detail}
    return {"phi_raw": float(np.mean(phis)), "phi_boot": np.nanmean(np.vstack(bphis), axis=0), "detail": detail,
            "phi_by_offset": phis}


def phi_table(seq: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for s in SIGMAS:
        for st_name in (PHI_STRATEGY[s]["name"], PIT_STRATEGY["name"]):
            t0 = seq[(seq.strategy == st_name) & ~seq.excluded]
            for pk in MUS:
                pcol = f"p_assign_{pk}_{s}"
                for g, mem in GROUPS.items():
                    t = t0[t0.ticker.isin(mem)]
                    if t.empty:
                        continue
                    boot = Boot(t.q.values, ("phi", g, st_name))
                    r = phi_one(t, pcol, boot, range(stg.N_OFFSETS))
                    det = pd.DataFrame(r["detail"])
                    row = {"sigma": s, "sigma_label": SIGMA_LABEL[s], "strategy": st_name, "p_basis": pk,
                           "group": g, "group_label": GROUP_LABEL[g], "n_offsets": int(len(det)),
                           "trades_per_offset": float(det.n_trades.mean()) if len(det) else np.nan,
                           "quarters_per_offset": float(det.n_quarters.mean()) if len(det) else np.nan,
                           "A_per_offset": float(det.A.mean()) if len(det) else np.nan,
                           "sumP_per_offset": float(det.E.mean()) if len(det) else np.nan,
                           "sumPQ_per_offset": float(det.V.mean()) if len(det) else np.nan,
                           "phi_raw": r["phi_raw"], "phi": max(1.0, r["phi_raw"]) if np.isfinite(r["phi_raw"]) else np.nan}
                    nq = int(t.q.nunique())
                    add_ci(row, "phi_raw", r["phi_boot"], nq)
                    row["n_quarters"] = nq
                    with np.errstate(invalid="ignore", divide="ignore"):
                        row["z_naive"] = (row["A_per_offset"] - row["sumP_per_offset"]) / np.sqrt(row["sumPQ_per_offset"])
                        row["z_phi"] = row["z_naive"] / np.sqrt(row["phi"]) if np.isfinite(row["phi"]) else np.nan
                    row["ci_flag"] = "" if nq >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
                    rows.append(row)
    return pd.DataFrame(rows)


def phi_z_by_period(seq: pd.DataFrame, phi: pd.DataFrame) -> pd.DataFrame:
    """§12 被行权次数检验按分段：A、ΣP、ΣP(1 − P) 为相位平均（只算该分段有交易的相位），
    z_phi 用全期 φ（φ 是离散参数，分段内季度太少，不单独估计；分段内自估的 φ 只作参考列）。"""
    rows = []
    for r in phi.itertuples():
        pcol = f"p_assign_{r.p_basis}_{r.sigma}"
        t0 = seq[(seq.strategy == r.strategy) & ~seq.excluded & seq.ticker.isin(GROUPS[r.group])]
        for per in PERIODS:
            t = t0[period_mask(t0.t, per)]
            if t.empty:
                continue
            A, E, V, n = [], [], [], []
            for k, tk in t.groupby("offset"):
                P = tk[pcol].to_numpy(float)
                A.append(float(tk.assigned.astype(float).sum()))
                E.append(float(P.sum()))
                V.append(float((P * (1 - P)).sum()))
                n.append(len(tk))
            a_, e_, v_ = float(np.mean(A)), float(np.mean(E)), float(np.mean(V))
            own = phi_one(t, pcol, Boot(t.q.values, ("phi", r.group, r.strategy, per), n_boot=200), range(stg.N_OFFSETS))
            with np.errstate(invalid="ignore", divide="ignore"):
                zn = (a_ - e_) / np.sqrt(v_)
            rows.append({"sigma": r.sigma, "strategy": r.strategy, "p_basis": r.p_basis, "group": r.group,
                         "period": per, "period_label": PERIOD_LABEL[per], "n_offsets": len(A),
                         "trades_per_offset": float(np.mean(n)), "n_quarters": int(t.q.nunique()),
                         "A_per_offset": a_, "sumP_per_offset": e_, "sumPQ_per_offset": v_,
                         "phi_full_period": float(r.phi), "z_naive": float(zn),
                         "z_phi": float(zn / np.sqrt(r.phi)) if np.isfinite(r.phi) else np.nan,
                         "phi_raw_within_period": own["phi_raw"]})
    return pd.DataFrame(rows)


# ================================================================== 主计算
def run_calibration(d: pd.DataFrame):
    """summary、drift、decile、reliability 与配对比较所需的自助数组。"""
    summary, drift, deciles, relia = [], [], [], []
    boots = {}
    cells = [("group", g, GROUPS[g], per) for g in GROUPS for per in PERIODS] + \
            [("name", tk, [tk], "all") for tk in GROUPS["holding"]]
    for lvl, who, mem, per in cells:
        d0 = d[d.ticker.isin(mem) & period_mask(d.t, per)]
        if d0.empty:
            continue
        boot = Boot(d0.q.values, ("cal", lvl, who, per))
        for subk in (SUBSETS if lvl == "group" else ["all"]):
            dd = d0[subset_mask(d0.cross, subk)].reset_index(drop=True)
            if dd.empty:
                continue
            cnt = sample_counts(dd)
            nq = cnt["n_quarters"]
            for s in SIGMAS:
                cell = {}
                for mu in MUS:
                    P, BS = calib_cell(dd, s, mu, boot)
                    cell[mu] = (P, BS)
                    row = {"sigma": s, "sigma_label": SIGMA_LABEL[s], "mu": mu, "level": lvl, "who": who,
                           "who_label": GROUP_LABEL.get(who, who), "period": per, "period_label": PERIOD_LABEL[per],
                           "subset": subk, **cnt}
                    for m in CAND_METRICS + WITHIN_METRICS:
                        row[m] = float(P[m])
                        add_ci(row, m, BS[m], nq)
                    row["n_stamps_within"], row["n_stamps_top"] = P["n_stamps_within"], P["n_stamps_top"]
                    row["ci_flag"] = "" if nq >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
                    summary.append(row)
                    if lvl == "group":
                        boots[(s, mu, lvl, who, per, subk)] = {k: BS[k] for k in KEEP_BOOT}
                # 漂移成分 = 偏差(μ1) − 偏差(ĝ)
                dp = cell["mu1"][0]["bias"] - cell["ghat"][0]["bias"]
                db = cell["mu1"][1]["bias"] - cell["ghat"][1]["bias"]
                row = {"sigma": s, "sigma_label": SIGMA_LABEL[s], "level": lvl, "who": who,
                       "who_label": GROUP_LABEL.get(who, who), "period": per, "period_label": PERIOD_LABEL[per],
                       "subset": subk, **cnt, "bias_mu1": float(cell["mu1"][0]["bias"]),
                       "bias_ghat": float(cell["ghat"][0]["bias"]), "drift_component": float(dp),
                       "bias_mu1_sw": float(cell["mu1"][0]["bias_sw"]), "bias_ghat_sw": float(cell["ghat"][0]["bias_sw"]),
                       "drift_component_sw": float(cell["mu1"][0]["bias_sw"] - cell["ghat"][0]["bias_sw"])}
                add_ci(row, "bias_mu1", cell["mu1"][1]["bias"], nq)
                add_ci(row, "bias_ghat", cell["ghat"][1]["bias"], nq)
                add_ci(row, "drift_component", db, nq)
                add_ci(row, "bias_mu1_sw", cell["mu1"][1]["bias_sw"], nq)
                add_ci(row, "bias_ghat_sw", cell["ghat"][1]["bias_sw"], nq)
                add_ci(row, "drift_component_sw", cell["mu1"][1]["bias_sw"] - cell["ghat"][1]["bias_sw"], nq)
                row["ci_flag"] = "" if nq >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
                drift.append(row)
                if lvl == "group" and per == "all" and subk == "all":
                    for mu in MUS:
                        deciles += decile_rows(dd, s, mu, who, boot)
                        relia += reliability_rows(dd, s, mu, who, boot)
    return (pd.DataFrame(summary), pd.DataFrame(drift), pd.DataFrame(deciles), pd.DataFrame(relia), boots)


def _bin_rows(dd: pd.DataFrame, x: np.ndarray, y: np.ndarray, bins: np.ndarray, k: int, boot: Boot, base: dict,
              extra: dict | None = None) -> list[dict]:
    rows = []
    nq_all = int(dd.q.nunique())
    arrays = {}
    for j in range(k):
        m = (bins == j).astype(float)
        arrays[f"n{j}"], arrays[f"x{j}"], arrays[f"y{j}"] = m, x * m, y * m
        for ek, ev in (extra or {}).items():
            arrays[f"{ek}{j}"] = ev * m
    pt, bs = boot.many(dd.q.values, arrays)
    for j in range(k):
        m = bins == j
        sub = dd[m]
        nq = int(sub.q.nunique())
        with np.errstate(invalid="ignore", divide="ignore"):
            mp, mr = pt[f"x{j}"] / pt[f"n{j}"], pt[f"y{j}"] / pt[f"n{j}"]
            bp, br = bs[f"x{j}"] / bs[f"n{j}"], bs[f"y{j}"] / bs[f"n{j}"]
        row = {**base, "bin": j + 1, "pred_min": float(x[m].min()), "pred_max": float(x[m].max()),
               "n_cand": int(m.sum()), "n_stamps": int(sub.stamp_id.nunique()), "n_eff": int(sub.ne_id.nunique()),
               "n_quarters": nq, "mean_pred": float(mp), "mean_real": float(mr), "real_minus_pred": float(mr - mp)}
        add_ci(row, "mean_real", br, nq_all)
        add_ci(row, "real_minus_pred", br - bp, nq_all)
        for ek in (extra or {}):
            with np.errstate(invalid="ignore", divide="ignore"):
                row[ek] = float(pt[f"{ek}{j}"] / pt[f"n{j}"])
        rows.append(row)
    return rows


def decile_rows(dd, s, mu, who, boot):
    x = dd[f"ex_pct_{mu}_{s}"].to_numpy(float)
    y = dd.x_pct.to_numpy(float)
    base = {"sigma": s, "sigma_label": SIGMA_LABEL[s], "mu": mu, "group": who, "group_label": GROUP_LABEL[who]}
    return _bin_rows(dd, x, y, equal_bins(x, N_DECILE), N_DECILE, boot, base,
                     {"mean_real_dn": dd.x_dn_pct.to_numpy(float), "assign_rate": dd.assigned.to_numpy(float),
                      "share_cross": dd.cross.astype(float).to_numpy()})


def reliability_rows(dd, s, mu, who, boot):
    p = dd[f"p_assign_{mu}_{s}"].to_numpy(float)
    a = dd.assigned.to_numpy(float)
    base = {"sigma": s, "sigma_label": SIGMA_LABEL[s], "mu": mu, "group": who, "group_label": GROUP_LABEL[who]}
    rows = _bin_rows(dd, p, a, equal_bins(p, N_PGROUP), N_PGROUP, boot, base)
    for r in rows:
        r["mean_p_pred"], r["assign_rate"], r["rate_minus_pred"] = r.pop("mean_pred"), r.pop("mean_real"), \
            r.pop("real_minus_pred")
        r["assign_rate_lo"], r["assign_rate_hi"] = r.pop("mean_real_lo"), r.pop("mean_real_hi")
        r["rate_minus_pred_lo"], r["rate_minus_pred_hi"] = r.pop("real_minus_pred_lo"), r.pop("real_minus_pred_hi")
    # 全体一行（等价于 summary 的 assign_gap）
    pt, bs = boot.many(dd.q.values, {"n": np.ones(len(p)), "p": p, "a": a})
    row = {**base, "bin": "all", "pred_min": float(p.min()), "pred_max": float(p.max()), "n_cand": int(len(p)),
           "n_stamps": int(dd.stamp_id.nunique()), "n_eff": int(dd.ne_id.nunique()), "n_quarters": int(dd.q.nunique()),
           "mean_p_pred": pt["p"] / pt["n"], "assign_rate": pt["a"] / pt["n"],
           "rate_minus_pred": (pt["a"] - pt["p"]) / pt["n"]}
    nq = int(dd.q.nunique())
    add_ci(row, "assign_rate", bs["a"] / bs["n"], nq)
    add_ci(row, "rate_minus_pred", (bs["a"] - bs["p"]) / bs["n"], nq)
    rows.append(row)
    return rows


# ================================================================== (e) δ
def delta_cell(dd: pd.DataFrame, s: str, mu: str, boot: Boot) -> dict:
    x = dd[f"ex_pct_{mu}_{s}"].to_numpy(float)
    y = dd.x_pct.to_numpy(float)
    m = x > 0
    sub = dd[m]
    w = stamp_weights(sub) if len(sub) else np.zeros(0)
    pt, bs = boot.many(sub.q.values, {"n": np.ones(int(m.sum())), "d": (x - y)[m], "x": x[m], "y": y[m],
                                      "wn": w, "wd": w * (x - y)[m], "wx": w * x[m], "wy": w * y[m]})
    nq = int(sub.q.nunique())
    with np.errstate(invalid="ignore", divide="ignore"):
        raw = pt["d"] / pt["n"] if pt["n"] > 0 else np.nan
        braw = bs["d"] / bs["n"]
        raw_sw = pt["wd"] / pt["wn"] if pt["wn"] > 0 else np.nan
        braw_sw = bs["wd"] / bs["wn"]
    lo, hi = ci(braw) if nq >= BLOCKS_MIN else (np.nan, np.nan)
    extra = {"delta_raw_sw": float(raw_sw), "delta_sw": float(max(0.0, raw_sw)) if np.isfinite(raw_sw) else np.nan,
             "mean_pred_sw": float(pt["wx"] / pt["wn"]) if pt["wn"] else np.nan,
             "mean_real_sw": float(pt["wy"] / pt["wn"]) if pt["wn"] else np.nan}
    add_ci(extra, "delta_raw_sw", braw_sw, nq)
    add_ci(extra, "delta_raw", braw, nq)
    extra.pop("delta_raw_lo"), extra.pop("delta_raw_hi")
    return {**extra, "n_cand": int(m.sum()), "n_stamps": int(sub.stamp_id.nunique()), "n_eff": int(sub.ne_id.nunique()),
            "n_names": int(sub.ticker.nunique()), "n_quarters": nq, "share_of_candidates": float(m.mean()) if len(m) else np.nan,
            "mean_pred": float(pt["x"] / pt["n"]) if pt["n"] else np.nan,
            "mean_real": float(pt["y"] / pt["n"]) if pt["n"] else np.nan,
            "delta_raw": float(raw), "delta_raw_lo": lo, "delta_raw_hi": hi,
            "delta": float(max(0.0, raw)) if np.isfinite(raw) else np.nan,
            "delta_lo": float(max(0.0, lo)) if np.isfinite(lo) else np.nan,
            "delta_hi": float(max(0.0, hi)) if np.isfinite(hi) else np.nan,
            "ci_flag": "" if nq >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}", "_boot": braw, "_boot_sw": braw_sw}


def delta_table(d: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    rows, boots = [], {}
    for g, mem in GROUPS.items():
        for per in PERIODS:
            d0 = d[d.ticker.isin(mem) & period_mask(d.t, per)]
            if d0.empty:
                continue
            boot = Boot(d0.q.values, ("cal", "group", g, per))      # 与 run_calibration 同一批抽样
            for s in SIGMAS:
                for mu in MUS:
                    r = delta_cell(d0, s, mu, boot)
                    boots[(s, mu, g, per)] = r.pop("_boot")
                    r.pop("_boot_sw")
                    rows.append({"sigma": s, "sigma_label": SIGMA_LABEL[s], "mu": mu, "group": g,
                                 "group_label": GROUP_LABEL[g], "period": per, "period_label": PERIOD_LABEL[per], **r})
    return pd.DataFrame(rows), boots


# ================================================================== σ 口径配对比较
COMPARE_METRICS = [("rel", "lower", "REL（十分组可靠性，越小越好）"),
                   ("abs_bias", "lower", "偏差的绝对值（越小越好）"),
                   ("spearman", "higher", "Spearman（越大越好）"),
                   ("within_spearman", "higher", "戳内 Spearman（越大越好）"),
                   ("abs_within_gap", "lower", "戳内斜率与 1 的距离（越小越好）"),
                   ("top_minus_mean", "higher", "戳内最高 E[X] − 戳内平均（越大越好）"),
                   ("abs_slope_gap", "lower", "斜率与 1 的距离（越小越好）")]


# PIT 对称量（U-δ0.20 序列，相位 0，μ = ĝ）：差 < 0 ⇒ 选定口径的实现落在模型两尾的频率更低 / Φ⁻¹(u) 更集中 ⇒ 模型分布更宽
PIT_SCALE_METRICS = [("p_tail2", "PIT 两尾之和 P(u>0.90) + P(u<0.10)（目标 20%）"),
                     ("p_tail2_05", "PIT 两尾之和 P(u>0.95) + P(u<0.05)（目标 10%）"),
                     ("sd_z", f"PIT sd Φ⁻¹(u)（u 截到 [{Z_CLIP}, {1 - Z_CLIP}]，目标 1）"),
                     ("sd_z_noclip", "PIT sd Φ⁻¹(u)（不截断，目标 1）")]


def scale_verdict(lo, hi, mc) -> str:
    """PIT 对称量配对差（选定 − F1）的判定：CI < 0 ⇒ 选定口径的模型分布更宽；> 0 ⇒ 更窄。"""
    if mc:
        return MARGINAL
    if np.isfinite(lo) and hi < 0:
        return f"{SIGMA_SHORT['sel']} 更宽"
    if np.isfinite(lo) and lo > 0:
        return f"{SIGMA_SHORT['sel']} 更窄"
    return "无显著差别"


def _metric_arrays(P: dict, BS: dict, m: str):
    if m == "abs_bias":
        return abs(P["bias"]), np.abs(BS["bias"])
    if m == "abs_slope_gap":
        return abs(P["slope"] - 1), np.abs(BS["slope"] - 1)
    if m == "abs_within_gap":
        return abs(P["within_slope"] - 1), np.abs(BS["within_slope"] - 1)
    return P[m], BS[m]


def sigma_compare(summary: pd.DataFrame, boots: dict, pit_boots: dict, pit: pd.DataFrame) -> pd.DataFrame:
    rows = []
    sm = summary.set_index(["sigma", "mu", "level", "who", "period", "subset"])
    for g in GROUPS:
        for per in PERIODS:
            for mu in MUS:
                for sub in SUBSETS:
                    ka, kb = ("sel", mu, "group", g, per, sub), ("F1", mu, "group", g, per, sub)
                    if ka not in boots or kb not in boots:
                        continue
                    nq = int(sm.loc[ka, "n_quarters"])
                    for m, better, label in COMPARE_METRICS:
                        pa_, ba = _metric_arrays(sm.loc[ka].to_dict(), boots[ka], m)
                        pb_, bb = _metric_arrays(sm.loc[kb].to_dict(), boots[kb], m)
                        row = {"group": g, "period": per, "mu": mu, "subset": sub, "metric": m, "metric_label": label,
                               "better_if": better, "sel": float(pa_), "F1": float(pb_), "diff_sel_minus_F1": float(pa_ - pb_),
                               "n_quarters": nq}
                        add_ci(row, "diff_sel_minus_F1", ba - bb, nq)
                        lo, hi = row["diff_sel_minus_F1_lo"], row["diff_sel_minus_F1_hi"]
                        if row["diff_sel_minus_F1_mc"]:
                            row["verdict"] = MARGINAL
                        elif np.isfinite(lo) and (lo > 0 or hi < 0):
                            sel_better = (hi < 0) if better == "lower" else (lo > 0)
                            row["verdict"] = SIGMA_SHORT["sel"] if sel_better else "F1"
                        else:
                            row["verdict"] = "无显著差别"
                        rows.append(row)
    # PIT 尺度：F5 与 F1 在对称量上的直接配对比较（同一批季度块抽样，差 = 选定 − F1）。只报"谁更宽"，不折叠成
    # "与目标的距离"：|x − 目标| 在目标附近的自助分布有折叠偏差，会把两者的真实差别压成"无显著差别"。
    # 各自相对目标的位置见 pit_<σ>.csv 的 CI。
    for g in GROUPS:
        for sub in SUBSETS:
            ka, kb = ("sel", "offset0", "group", g, sub), ("F1", "offset0", "group", g, sub)
            if ka not in pit_boots or kb not in pit_boots:
                continue
            pr = pit[(pit.sequence == "offset0") & (pit.level == "group") & (pit.who == g) & (pit.subset == sub)] \
                .set_index("sigma")
            nq = int(pr.loc["sel", "n_quarters"])
            for m, label in PIT_SCALE_METRICS:
                row = {"group": g, "period": "all", "mu": "ghat", "subset": sub, "metric": f"pit_{m}",
                       "metric_label": label, "better_if": "scale", "sel": float(pr.loc["sel", m]),
                       "F1": float(pr.loc["F1", m]), "diff_sel_minus_F1": float(pr.loc["sel", m] - pr.loc["F1", m]),
                       "n_quarters": nq}
                add_ci(row, "diff_sel_minus_F1", pit_boots[ka][m] - pit_boots[kb][m], nq)
                row["verdict"] = scale_verdict(row["diff_sel_minus_F1_lo"], row["diff_sel_minus_F1_hi"],
                                               row["diff_sel_minus_F1_mc"])
                rows.append(row)
    return pd.DataFrame(rows)


def signal_quality(d: pd.DataFrame) -> pd.DataFrame:
    """"E[X|μ] > 0"信号：被标为划算的候选的预测与实现（按 σ、μ、组、分段；候选等权与戳等权各一套）。
    与 run_calibration 同 (组, 分段) 共用同一批季度块抽样。"""
    rows = []
    for g, mem in GROUPS.items():
        for per in PERIODS:
            d0 = d[d.ticker.isin(mem) & period_mask(d.t, per)]
            if d0.empty:
                continue
            boot = Boot(d0.q.values, ("cal", "group", g, per))
            for s in SIGMAS:
                for mu in MUS:
                    x = d0[f"ex_pct_{mu}_{s}"].to_numpy(float)
                    y = d0.x_pct.to_numpy(float)
                    xg = d0[f"ex_pct_ghat_{s}"].to_numpy(float)
                    for sign, m in (("pos", x > 0), ("nonpos", x <= 0)):
                        sub = d0[m]
                        if sub.empty:
                            continue
                        w = stamp_weights(sub)
                        xm, ym, xgm = x[m], y[m], xg[m]
                        pt, bs = boot.many(sub.q.values, {"n": np.ones(int(m.sum())), "y": ym, "x": xm, "xg": xgm,
                                                          "wn": w, "wy": w * ym, "wx": w * xm, "wxg": w * xgm})
                        nq = int(sub.q.nunique())
                        row = {"sigma": s, "sigma_label": SIGMA_LABEL[s], "mu": mu, "group": g, "period": per,
                               "period_label": PERIOD_LABEL[per], "signal": sign,
                               "n_cand": int(m.sum()), "share": float(m.mean()), "n_stamps": int(sub.stamp_id.nunique()),
                               "cand_per_stamp": float(m.sum() / sub.stamp_id.nunique()),
                               "n_eff": int(sub.ne_id.nunique()), "n_quarters": nq}
                        for sfx, n_, x_, y_, xg_ in (("", "n", "x", "y", "xg"), ("_sw", "wn", "wx", "wy", "wxg")):
                            with np.errstate(invalid="ignore", divide="ignore"):
                                row[f"mean_pred{sfx}"] = pt[x_] / pt[n_]
                                row[f"mean_real{sfx}"] = pt[y_] / pt[n_]
                                row[f"mean_pred_ghat{sfx}"] = pt[xg_] / pt[n_]
                                row[f"gap{sfx}"] = (pt[x_] - pt[y_]) / pt[n_]
                                row[f"drift_part{sfx}"] = (pt[x_] - pt[xg_]) / pt[n_]
                                row[f"non_drift_part{sfx}"] = (pt[xg_] - pt[y_]) / pt[n_]
                                bn = bs[n_]
                                add_ci(row, f"mean_real{sfx}", bs[y_] / bn, nq)
                                add_ci(row, f"gap{sfx}", (bs[x_] - bs[y_]) / bn, nq)
                                add_ci(row, f"drift_part{sfx}", (bs[x_] - bs[xg_]) / bn, nq)
                                add_ci(row, f"non_drift_part{sfx}", (bs[xg_] - bs[y_]) / bn, nq)
                        row["ci_flag"] = "" if nq >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
                        rows.append(row)
    return pd.DataFrame(rows)


def stamp_density(d: pd.DataFrame) -> pd.DataFrame:
    """每组、每个决策年份的戳数、候选数与每戳候选数（说明候选等权下各年的实际权重）。"""
    rows = []
    yr = pd.to_datetime(d.t).dt.year
    for g, mem in GROUPS.items():
        m = d.ticker.isin(mem)
        for y_, dd in d[m].groupby(yr[m]):
            rows.append({"group": g, "year": int(y_), "n_cand": int(len(dd)), "n_stamps": int(dd.stamp_id.nunique()),
                         "cand_per_stamp": float(len(dd) / dd.stamp_id.nunique())})
    out = pd.DataFrame(rows)
    out["share_cand"] = out.n_cand / out.groupby("group").n_cand.transform("sum")
    out["share_stamps"] = out.n_stamps / out.groupby("group").n_stamps.transform("sum")
    return out


# ================================================================== 按虚值程度（moneyness）与 delta 分桶（第 10 节）
# 目的：当前选中的合约被压力预算推到 26–53% 虚值，而回测策略多在平值附近成交；这里把证据按 K/S − 1 与市场 delta
# 分桶，回答"平坦 σ_P + 跳空的模型在远虚值上是低估还是高估了 call"。桶边界在看偏差结果之前按任务说明固定。
MNY_EDGES = np.array([0.0, 0.05, 0.10, 0.15, 0.25, np.inf])
MNY_LABELS = ["[0, 5%)", "[5%, 10%)", "[10%, 15%)", "[15%, 25%)", "[25%, ∞)"]
DLT_EDGES = np.array([0.0, 0.05, 0.10, 0.20, 0.35, np.inf])
DLT_LABELS = ["[0, 0.05)", "[0.05, 0.10)", "[0.10, 0.20)", "[0.20, 0.35)", "[0.35, 1]"]
IVR_EDGES = np.array([0.0, 1.0, 1.2, np.inf])
IVR_LABELS = ["[0, 1.0)", "[1.0, 1.2)", "[1.2, ∞)"]
IVR_MIN_MNY = 0.15         # IV/σ_P 分桶只在 K/S − 1 ≥ 15% 的候选里做（远虚值上市场与模型分歧的大小）
BUCKET_DIMS = {"moneyness": ("moneyness", MNY_EDGES, MNY_LABELS, "K/S − 1"),
               "delta": ("delta", DLT_EDGES, DLT_LABELS, "市场 delta（DoltHub）"),
               "ivr": (None, IVR_EDGES, IVR_LABELS, "市场 IV / σ_P（仅 K/S − 1 ≥ 15%）")}
ALL_LABEL = "全部"
BUCKET_ROUND = 10          # 分桶前把 K/S − 1 与 delta 四舍五入到 1e-10，避免 1.15 − 1 = 0.1499…9 这类浮点噪声落错桶
MNY_PERIODS = ("all", "ex2526")
FAR_BUCKETS = (4, 3)       # [25%, ∞)、[15%, 25%)：第 (2)(3) 问关注的两个远虚值桶
THIN_MIN_EFF_ASSIGNED = 10  # 桶内被行权过的 (名字, 到期) 少于此数 ⇒ 远虚值的赔付只由极少几次事件决定，记"样本太薄"
SCREEN = ROOT / "research" / "cc14" / "screen"
PRIOR_PICKS = ROOT / "research" / "cc_overvalued" / "options" / "strat_picks.csv"


def bucket_index(x, edges) -> np.ndarray:
    """左闭右开分桶，返回 0..len(edges)−2；NaN 或低于 edges[0] 返回 −1。"""
    x = np.round(np.asarray(x, float), BUCKET_ROUND)
    ok = ~np.isnan(x) & (x >= edges[0])
    j = np.searchsorted(edges, np.where(ok, x, edges[0]), side="right") - 1
    return np.where(ok, np.minimum(j, len(edges) - 2), -1)


def bucket_arrays(dd: pd.DataFrame, idx: np.ndarray, k: int, vals: dict, wvals=()) -> dict:
    """逐行充分统计量：每桶 j（0..k−1）与"全部"（j = k，idx ≥ 0 的行）各一套。
    n|j = 指示；c|j = 值 × 指示；wn|j、wc|j = 戳等权（权重 = 1 / 该戳在该桶内的行数；"全部"用该戳 idx ≥ 0 的行数）。"""
    idx = np.asarray(idx, int)
    ones = pd.Series(1.0, index=dd.index)
    wb = 1.0 / ones.groupby([dd.stamp_id.to_numpy(), idx]).transform("size").to_numpy(float)
    wa = 1.0 / ones.groupby([dd.stamp_id.to_numpy(), idx >= 0]).transform("size").to_numpy(float)
    out = {}
    for j in range(k + 1):
        m = (idx >= 0) if j == k else (idx == j)
        mf = m.astype(float)
        w = (wa if j == k else wb) * mf
        out[f"n|{j}"], out[f"wn|{j}"] = mf, w
        for c, v in vals.items():
            out[f"{c}|{j}"] = np.asarray(v, float) * mf
        for c in wvals:
            out[f"w{c}|{j}"] = np.asarray(vals[c], float) * w
    return out


def _f64(t: dict) -> dict:
    """点估计（Python float）转成 np.float64，使 0/0 得 NaN 而不是抛错；自助数组原样返回。"""
    return {k: (np.float64(v) if np.isscalar(v) else v) for k, v in t.items()}


def bucket_metrics(t: dict, j: int) -> dict:
    """由（点或自助）总和计算桶 j 的均值：预测、实现、偏差 = 预测 − 实现、P(被行权) 与实际行权率，另报戳等权。"""
    g = lambda c: t[f"{c}|{j}"]  # noqa: E731
    with np.errstate(invalid="ignore", divide="ignore"):
        n, wn = g("n"), g("wn")
        return {"mean_pred": g("x") / n, "mean_real": g("y") / n, "bias": (g("x") - g("y")) / n,
                "mean_p_assign": g("p") / n, "assign_rate": g("a") / n, "assign_gap": (g("a") - g("p")) / n,
                "mean_pred_sw": g("wx") / wn, "mean_real_sw": g("wy") / wn, "bias_sw": (g("wx") - g("wy")) / wn}


def bucket_counts(sub: pd.DataFrame) -> dict:
    asg = sub[sub.assigned > 0]
    return {**sample_counts(sub), "n_assigned": int(len(asg)), "n_eff_assigned": int(asg.ne_id.nunique()),
            "n_q_assigned": int(asg.q.nunique())}


def bias_verdict(row: dict, name: str = "bias") -> str:
    lo, hi = row.get(f"{name}_lo"), row.get(f"{name}_hi")
    if lo is None or not (np.isfinite(lo) and np.isfinite(hi)):
        return f"块数<{BLOCKS_MIN}，不报 CI"
    if row.get(f"{name}_mc"):
        return MARGINAL
    if lo > 0:
        return "模型高估 E[X]（低估赔付）"
    if hi < 0:
        return "模型低估 E[X]（高估赔付）"
    return "无显著偏差"


def thin_flag(row: dict) -> bool:
    """样本太薄（预先规定）：不报 CI；或桶内被行权过的 (名字, 到期) < THIN_MIN_EFF_ASSIGNED；
    或偏差 CI 的半宽 ≥ 桶内平均权利金 bid/S（不确定性与权利金本身同量级，定不了价差的方向）。"""
    lo, hi = row.get("bias_lo"), row.get("bias_hi")
    if lo is None or not (np.isfinite(lo) and np.isfinite(hi)):
        return True
    if row["n_eff_assigned"] < THIN_MIN_EFF_ASSIGNED:
        return True
    return bool((hi - lo) / 2 >= row["mean_bid_pct"])


def _context(sub: pd.DataFrame, s: str) -> dict:
    with np.errstate(invalid="ignore", divide="ignore"):
        ivr = (sub.implied_volatility / sub[f"sigma_{s}"]).replace([np.inf, -np.inf], np.nan)
    return {"mny_min": float(sub.moneyness.min()), "mny_mean": float(sub.moneyness.mean()),
            "mny_max": float(sub.moneyness.max()), "delta_mean": float(sub.delta.mean()),
            "mean_bid_pct": float((sub.bid / sub.S).mean()), "iv_over_sigma_median": float(ivr.median()),
            "share_cross": float(sub.cross.astype(float).mean()), "dte_mean": float(sub.dte.mean())}


def dim_index(d0: pd.DataFrame, dim: str, s: str) -> np.ndarray:
    """分桶下标。ivr 维度 = 市场 IV / σ_P（σ 口径相关），只对 K/S − 1 ≥ IVR_MIN_MNY 的候选分桶，其余为 −1。"""
    col, edges, _, _ = BUCKET_DIMS[dim]
    if dim != "ivr":
        return bucket_index(d0[col], edges)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = d0.implied_volatility.to_numpy(float) / d0[f"sigma_{s}"].to_numpy(float)
    far = np.round(d0.moneyness.to_numpy(float), BUCKET_ROUND) >= IVR_MIN_MNY
    return np.where(far, bucket_index(r, edges), -1)


def moneyness_table(d: pd.DataFrame, periods=MNY_PERIODS) -> pd.DataFrame:
    """第 (1) 问：按 K/S − 1、市场 delta 与（远虚值内）市场 IV/σ_P 分桶的校准（σ 两套 × μ ∈ {ĝ, μ1} × 三组 × 分段）。
    每 (组, 分段) 与 run_calibration 共用同一批季度块抽样（整块抽戳）。IV/σ_P 维度另按跨财报 / 不跨财报拆开
    （IV 含财报方差而 σ_P 不含，高 IV/σ_P 的桶多为跨财报窗口），并报最高桶 − 最低桶的配对差。"""
    rows = []
    for g, mem in GROUPS.items():
        for per in periods:
            d0 = d[d.ticker.isin(mem) & period_mask(d.t, per)].reset_index(drop=True)
            if d0.empty:
                continue
            boot = Boot(d0.q.values, ("cal", "group", g, per))
            for dim, (col, edges, labels, dim_label) in BUCKET_DIMS.items():
                k = len(labels)
                for s in SIGMAS:
                    idx0 = dim_index(d0, dim, s)
                    for mu in MUS:
                        vals = {"x": d0[f"ex_pct_{mu}_{s}"].to_numpy(float), "y": d0.x_pct.to_numpy(float),
                                "p": d0[f"p_assign_{mu}_{s}"].to_numpy(float), "a": d0.assigned.to_numpy(float)}
                        for subk in (SUBSETS if dim == "ivr" else ["all"]):
                            idx = np.where(subset_mask(d0.cross, subk), idx0, -1)
                            pt, bs = boot.many(d0.q.values, bucket_arrays(d0, idx, k, vals, ("x", "y")))
                            pt = _f64(pt)
                            # "全部"只在 moneyness 维度输出一次（各维的"全部"相同）
                            brow = {}
                            for j in (range(k + 1) if dim == "moneyness" else range(k)):
                                m = (idx >= 0) if j == k else (idx == j)
                                if not m.any():
                                    continue
                                sub = d0[m]
                                cnt = bucket_counts(sub)
                                P, B = bucket_metrics(pt, j), bucket_metrics(bs, j)
                                row = {"dim": dim if j < k else "all", "dim_label": dim_label if j < k else ALL_LABEL,
                                       "subset": subk, "bucket": j if j < k else "all",
                                       "bucket_label": labels[j] if j < k else ALL_LABEL,
                                       "sigma": s, "sigma_label": SIGMA_LABEL[s], "mu": mu, "group": g,
                                       "group_label": GROUP_LABEL[g], "period": per, "period_label": PERIOD_LABEL[per], **cnt,
                                       **_context(sub, s)}
                                for mname, v in P.items():
                                    row[mname] = float(v)
                                for mname in ("mean_real", "bias", "assign_gap", "mean_real_sw", "bias_sw"):
                                    add_ci(row, mname, B[mname], cnt["n_quarters"])
                                row["bias_over_premium"] = row["bias"] / row["mean_bid_pct"] if row["mean_bid_pct"] > 0 else np.nan
                                row["boot_valid"] = float(np.isfinite(B["bias"]).mean())
                                row["ci_flag"] = "" if cnt["n_quarters"] >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
                                row["verdict"] = bias_verdict(row)
                                row["thin"] = thin_flag(row)
                                rows.append(row)
                                brow[j] = row
                            if dim == "ivr":
                                r_ = ivr_diff_row(d0, idx, k, pt, bs, g, per, s, mu, brow)
                                r_["subset"] = subk
                                rows.append(r_)
    return pd.DataFrame(rows)


IVR_DIFF_LABEL = f"{IVR_LABELS[-1]} − {IVR_LABELS[0]}"


def ivr_diff_row(d0, idx, k, pt, bs, g, per, s, mu, brow: dict | None = None) -> dict:
    """远虚值内 IV/σ_P 最高桶与最低桶的偏差之差（同一批季度块抽样，配对）。差 > 0：市场比模型贵得越多，
    模型高估 E[X] 越多，即市场多出的 IV 在历史上有信息；差 < 0：相反。
    brow = 同格各桶的行（{桶下标: row}）：任一端桶"样本太薄"（或缺失）则差也记"样本太薄"——差的两端各自只由
    少数几次被行权决定时，差的方向同样定不了。"""
    hi_, lo_ = k - 1, 0
    Pt, Pl, Bt, Bl = bucket_metrics(pt, hi_), bucket_metrics(pt, lo_), bucket_metrics(bs, hi_), bucket_metrics(bs, lo_)
    m = (idx == hi_) | (idx == lo_)
    nq = int(d0[(idx == hi_)].q.nunique()), int(d0[(idx == lo_)].q.nunique())
    row = {"dim": "ivr", "dim_label": BUCKET_DIMS["ivr"][3], "bucket": "diff", "bucket_label": IVR_DIFF_LABEL,
           "sigma": s, "sigma_label": SIGMA_LABEL[s], "mu": mu, "group": g, "group_label": GROUP_LABEL[g], "period": per,
           "period_label": PERIOD_LABEL[per], **bucket_counts(d0[m]), "n_quarters_min": min(nq),
           "bias": float(Pt["bias"] - Pl["bias"]), "bias_sw": float(Pt["bias_sw"] - Pl["bias_sw"])}
    add_ci(row, "bias", Bt["bias"] - Bl["bias"], min(nq))
    add_ci(row, "bias_sw", Bt["bias_sw"] - Bl["bias_sw"], min(nq))
    row["ci_flag"] = "" if min(nq) >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
    brow = brow or {}
    ends = {"hi": brow.get(hi_), "lo": brow.get(lo_)}
    for e, br in ends.items():
        row[f"n_eff_assigned_{e}"] = int(br["n_eff_assigned"]) if br is not None else 0
        row[f"thin_{e}"] = bool(br["thin"]) if br is not None else True
    row["thin"] = row["thin_hi"] or row["thin_lo"]
    lo, hi = row["bias_lo"], row["bias_hi"]
    if not (np.isfinite(lo) and np.isfinite(hi)):
        row["verdict"] = f"块数<{BLOCKS_MIN}，不报 CI"
    elif row["bias_mc"]:
        row["verdict"] = MARGINAL
    elif lo > 0:
        row["verdict"] = "IV/σ_P 高的远虚值合约，模型高估 E[X] 显著更多"
    elif hi < 0:
        row["verdict"] = "IV/σ_P 高的远虚值合约，模型高估 E[X] 显著更少"
    else:
        row["verdict"] = "无显著差别"
    return row


def favourable_table(d: pd.DataFrame, delta_by_sigma: dict, periods=PERIODS) -> pd.DataFrame:
    """第 (2) 问与按虚值程度的 δ：
    selection = fav_mu1：可实现口径下的"更划算"候选 E[X|μ1]/S > δ（δ = 该 σ 的决策 δ，delta.json 同源），报实现 X/S；
    selection = pos_ghat：δ 的定义子集 E[X|ĝ]/S > 0，桶内 mean(预测 − 实现) 即"按虚值程度的 δ"（下限 0），
    并与决策 δ 比较（截断后的 CI 不含决策 δ 才判不同）及与同格全部桶的配对差。"""
    rows = []
    for g, mem in GROUPS.items():
        for per in periods:
            d0 = d[d.ticker.isin(mem) & period_mask(d.t, per)].reset_index(drop=True)
            if d0.empty:
                continue
            boot = Boot(d0.q.values, ("cal", "group", g, per))
            idx = bucket_index(d0.moneyness, MNY_EDGES)
            k = len(MNY_LABELS)
            for s in SIGMAS:
                dlt = float(delta_by_sigma[s])
                xg = d0[f"ex_pct_ghat_{s}"].to_numpy(float)
                for sel, mu, thr in (("fav_mu1", "mu1", dlt), ("pos_ghat", "ghat", 0.0)):
                    x = d0[f"ex_pct_{mu}_{s}"].to_numpy(float)
                    flag = x > thr
                    idf = np.where(flag, idx, -1)
                    vals = {"x": x, "xg": xg, "y": d0.x_pct.to_numpy(float)}
                    pt, bs = boot.many(d0.q.values, bucket_arrays(d0, idf, k, vals, ("x", "xg", "y")))
                    pt = _f64(pt)

                    def mets(t, j):
                        f = lambda c: t[f"{c}|{j}"]  # noqa: E731
                        with np.errstate(invalid="ignore", divide="ignore"):
                            n, wn = f("n"), f("wn")
                            return {"mean_pred": f("x") / n, "mean_pred_ghat": f("xg") / n, "mean_real": f("y") / n,
                                    "gap": (f("x") - f("y")) / n, "drift_part": (f("x") - f("xg")) / n,
                                    "non_drift_part": (f("xg") - f("y")) / n, "mean_real_sw": f("wy") / wn,
                                    "gap_sw": (f("wx") - f("wy")) / wn}
                    ball = mets(bs, k)
                    for j in range(k + 1):
                        m = (idf >= 0) if j == k else (idf == j)
                        base_n = int((idx >= 0).sum()) if j == k else int((idx == j).sum())
                        if not m.any():
                            continue
                        sub = d0[m]
                        cnt = bucket_counts(sub)
                        nq = cnt["n_quarters"]
                        P, B = mets(pt, j), mets(bs, j)
                        row = {"selection": sel, "mu": mu, "threshold": thr, "bucket": j if j < k else "all",
                               "bucket_label": MNY_LABELS[j] if j < k else ALL_LABEL, "sigma": s,
                               "sigma_label": SIGMA_LABEL[s], "group": g, "group_label": GROUP_LABEL[g], "period": per,
                               "period_label": PERIOD_LABEL[per], "n_bucket": base_n,
                               "share_of_bucket": cnt["n_cand"] / base_n if base_n else np.nan, **cnt, **_context(sub, s)}
                        for mname, v in P.items():
                            row[mname] = float(v)
                        for mname in ("mean_real", "gap", "drift_part", "non_drift_part", "mean_real_sw", "gap_sw"):
                            add_ci(row, mname, B[mname], nq, ref=0.0)
                        row["ci_flag"] = "" if nq >= BLOCKS_MIN else f"块数<{BLOCKS_MIN}"
                        row["thin"] = thin_flag({"bias_lo": row["mean_real_lo"], "bias_hi": row["mean_real_hi"],
                                                 "n_eff_assigned": row["n_eff_assigned"], "mean_bid_pct": row["mean_bid_pct"]})
                        if sel == "pos_ghat":
                            row["delta_bucket"] = max(0.0, row["gap"]) if np.isfinite(row["gap"]) else np.nan
                            row["delta_bucket_lo"] = max(0.0, row["gap_lo"]) if np.isfinite(row["gap_lo"]) else np.nan
                            row["delta_bucket_hi"] = max(0.0, row["gap_hi"]) if np.isfinite(row["gap_hi"]) else np.nan
                            row["delta_decision"] = dlt
                            if j < k:
                                row["gap_minus_all"] = row["gap"] - float(mets(pt, k)["gap"])
                                add_ci(row, "gap_minus_all", B["gap"] - ball["gap"], nq, ref=0.0)
                            t_, n_ = tail_frac(B["gap"], dlt) if nq >= BLOCKS_MIN else (np.nan, 0)
                            row["delta_vs_decision_mc"] = mc_marginal(t_, n_)
                            row["delta_vs_decision"] = delta_differs(row)
                        rows.append(row)
    return pd.DataFrame(rows)


def delta_differs(row: dict) -> str:
    """按虚值程度的 δ 与决策 δ 是否不同（预先规定）：截断后的 CI [max(0, lo), max(0, hi)] 不含决策 δ 才判不同。"""
    lo, hi, dd = row.get("delta_bucket_lo"), row.get("delta_bucket_hi"), row["delta_decision"]
    if lo is None or not (np.isfinite(lo) and np.isfinite(hi)):
        return f"块数<{BLOCKS_MIN}，不报 CI"
    if row.get("delta_vs_decision_mc"):
        return MARGINAL
    if lo > dd:
        return "更大"
    if hi < dd:
        return "更小"
    return "无显著差别"


def picks_context(d: pd.DataFrame) -> pd.DataFrame:
    """当前筛选选中的合约（research/cc14/screen/selection.csv，只读）的 K/S − 1、市场 delta、IV/σ_P，
    与回测面板在"至少同样虚值"处的覆盖（候选数、(名字, 到期) 数、其中被行权过的）。"""
    f = SCREEN / "selection.csv"
    if not f.exists():
        return pd.DataFrame()
    sel = pd.read_csv(f)
    sel = sel[sel.contract.notna()]
    rows = []
    for (tk, con), gg in sel.groupby(["ticker", "contract"], sort=False):
        r = gg.iloc[0]
        cf = SCREEN / f"candidates_{tk}.csv"
        c = pd.read_csv(cf) if cf.exists() else pd.DataFrame()
        c = c[c.contract == con] if len(c) else c
        mny = float(r.strike / r.S - 1)
        row = {"ticker": tk, "contract": con, "rules": "/".join(sorted(set(gg.rule.astype(str)))),
               "S": float(r.S), "strike": float(r.strike), "moneyness": mny,
               "bucket_label": MNY_LABELS[int(bucket_index([mny], MNY_EDGES)[0])],
               "delta": float(c.delta.iloc[0]) if len(c) else np.nan,
               "iv": float(c.implied_volatility.iloc[0]) if len(c) else np.nan,
               "sigma_used": float(r.sigma_used),
               "ex_pct_base": float(c.A_ex_pct_base.iloc[0]) / 100 if len(c) else np.nan,   # candidates 中为 %，这里换成占 S 的比例
               "bid_pct": float(r.bid / r.S), "cross": bool(r.cross)}
        row["iv_over_sigma"] = row["iv"] / row["sigma_used"] if row["sigma_used"] else np.nan
        for g in ("pooled", "holding"):
            dd = d[d.ticker.isin(GROUPS[g]) & (np.round(d.moneyness.to_numpy(float), BUCKET_ROUND) >= round(mny, BUCKET_ROUND))]
            row[f"bt_n_{g}"] = int(len(dd))
            row[f"bt_eff_{g}"] = int(dd.ne_id.nunique())
            row[f"bt_eff_assigned_{g}"] = int(dd[dd.assigned > 0].ne_id.nunique())
        rows.append(row)
    return pd.DataFrame(rows)


def mny_inputs(picks: pd.DataFrame) -> list[Path]:
    """第 10 节读取的只读背景文件（存在才记）。"""
    fs = [SCREEN / "selection.csv", PRIOR_PICKS]
    if len(picks):
        fs += [SCREEN / f"candidates_{t}.csv" for t in sorted(picks.ticker.unique())]
    return [f for f in fs if f.exists()]


def prior_ivk() -> dict:
    """research/cc_overvalued 的 IVk 发现（只读）：各 σ 口径的通过张数合计。"""
    if not PRIOR_PICKS.exists():
        return {}
    p = pd.read_csv(PRIOR_PICKS)
    return {m: int(p[p.sigma_method == m].n_pass.sum()) for m in ("IVa", "IVb", "IVc", "IVd", "IVk", "IVkd")}


DIR_HI = "模型高估 E[X]（低估赔付）"
DIR_LO = "模型低估 E[X]（高估赔付）"


def ci_sign(r, name: str):
    """CI 相对 0 的位置：1 = 整个在 0 以上，-1 = 整个在 0 以下，0 = 含 0，"mc" = 端点贴近 0（蒙特卡洛边缘，不算显著），
    None = 不报 CI。"""
    lo, hi = r[f"{name}_lo"], r[f"{name}_hi"]
    if lo is None or hi is None or not (np.isfinite(lo) and np.isfinite(hi)):
        return None
    if is_mc(r, name):
        return "mc"
    return 1 if lo > 0 else (-1 if hi < 0 else 0)


def moneyness_verdict(M: pd.DataFrame, F: pd.DataFrame, picks: pd.DataFrame, s: str, d: pd.DataFrame,
                      ivk: dict) -> dict:
    """第 (3) 问：由数字生成的结论句。主格 = 决策 σ、合并组、全期、μ = ĝ、两个远虚值桶（σ_P 与 J 是否定错价只看 ĝ，
    §13.4(b)）；对照格 = 三组 × {全期, 剔除 2025–26} × 远虚值桶，另加远虚值内市场 IV/σ_P ≥ 1.2 的桶。"""
    def mrow(g, per, mu, j, dim="moneyness", sub="all", sig=None):
        r = M[(M.sigma == (sig or s)) & (M.group == g) & (M.period == per) & (M.mu == mu) & (M.dim == dim)
              & (M.bucket == j) & (M.subset == sub)]
        return r.iloc[0] if len(r) else None

    def frow(g, per, sel, j):
        r = F[(F.sigma == s) & (F.group == g) & (F.period == per) & (F.selection == sel) & (F.bucket == j)]
        return r.iloc[0] if len(r) else None

    def ci_txt(r, name="bias"):
        return (f"{pct(r[name])}（CI {cis(r[f'{name}_lo'], r[f'{name}_hi'])}"
                + (f"，{MARGINAL}" if is_mc(r, name) else "") + "）")

    out = {}
    bt_max = float(d.moneyness.max())
    n4 = int((bucket_index(d.moneyness, MNY_EDGES) == 4).sum())
    n_far = int((np.round(d.moneyness.to_numpy(float), BUCKET_ROUND) >= IVR_MIN_MNY).sum())
    far_ivr_top = len(IVR_LABELS) - 1
    # ---- 覆盖
    if len(picks):
        beyond = picks[np.round(picks.moneyness, BUCKET_ROUND) > round(bt_max, BUCKET_ROUND)]
        far = picks[picks.moneyness >= IVR_MIN_MNY]
        r4 = mrow("pooled", "all", "ghat", 4)
        rtop = mrow("pooled", "all", "ghat", far_ivr_top, "ivr")
        out["coverage"] = (
            f"回测面板中 K/S − 1 的最大值为 {pct(bt_max, 1, False)}（{MNY_LABELS[4]} 桶合并 {n4} 个候选）。当前筛选选中的 "
            f"{len(picks)} 张合约中，{len(far)} 张在 15% 以上虚值（{pct(far.moneyness.min(), 1, False) if len(far) else '—'}–"
            f"{pct(far.moneyness.max(), 1, False) if len(far) else '—'}），其中 {len(beyond)} 张超出回测样本的最大虚值"
            + (f"（{'、'.join(f'{r.ticker} {r.contract}（{pct(r.moneyness, 1, False)}）' for r in beyond.itertuples())}）"
               "，对它们回测没有任何同等虚值的直接证据" if len(beyond) else "")
            + "。"
            + (f"这 {len(far)} 张的市场 IV / σ_P 为 {num(far.iv_over_sigma.min(), 2)}–{num(far.iv_over_sigma.max(), 2)}，"
               f"市场 delta 为 {num(far.delta.min(), 2)}–{num(far.delta.max(), 2)}；回测 {MNY_LABELS[4]} 桶的 IV / σ_P 中位数为 "
               f"{num(r4.iv_over_sigma_median, 2) if r4 is not None else '—'}、平均 delta {num(r4.delta_mean, 2) if r4 is not None else '—'}，"
               f"回测中远虚值（≥ 15%）且 IV / σ_P ≥ {IVR_EDGES[far_ivr_top]:.1f} 的候选有 {int(rtop.n_cand) if rtop is not None else 0} 个"
               f"（占远虚值候选的 {pct(rtop.n_cand / n_far, 1, False) if rtop is not None and n_far else '—'}，"
               f"被行权过的 (名字, 到期) {int(rtop.n_eff_assigned) if rtop is not None else 0} 个）。"
               "即选中合约属于“远虚值、且市场比模型贵”的一类；按 delta 匹配的回测桶则以平值附近的合约为主"
               "（见第 10.4 节的平均 K/S − 1），不是同一种合约。" if len(far) else ""))
    else:
        out["coverage"] = f"回测面板中 K/S − 1 的最大值为 {pct(bt_max, 1, False)}；未读到当前筛选结果（selection.csv），不列选中合约。"

    # ---- 主格定价方向（ĝ）
    parts, prim = [], {}
    for j in FAR_BUCKETS:
        r = mrow("pooled", "all", "ghat", j)
        if r is None:
            continue
        prim[j] = (r.verdict, bool(r.thin))
        parts.append(f"{MNY_LABELS[j]}：{r.n_cand} 个候选、{r.n_eff} 个 (名字, 到期)、其中被行权过的 {r.n_eff_assigned} 个、"
                     f"{r.n_quarters} 个季度块；预测 E[X|ĝ]/S {pct(r.mean_pred)}、实现 {pct(r.mean_real)}，偏差 {ci_txt(r)}，"
                     f"平均权利金 {pct(r.mean_bid_pct, 2, False)} 的 S → {r.verdict}" + ("，样本太薄" if r.thin else "")
                     + f"；预测 P(被行权) {pct(r.mean_p_assign, 1, False)}、实际 {pct(r.assign_rate, 1, False)}"
                     f"（差 {pct(r.assign_gap, 1)}，CI {cis(r.assign_gap_lo, r.assign_gap_hi, pct, nd=1)}）")
    out["pricing"] = "主格（合并组、全期、μ = ĝ）：" + "；".join(parts) + "。"

    # ---- 对照格：显著的列出
    sig, checked = [], 0
    for g in GROUPS:
        for per in MNY_PERIODS:
            cells = [(j, "moneyness", MNY_LABELS[j]) for j in FAR_BUCKETS] + \
                    [(far_ivr_top, "ivr", f"≥ 15% 且 IV/σ_P {IVR_LABELS[far_ivr_top]}")]
            for j, dim, lab in cells:
                if g == "pooled" and per == "all" and dim == "moneyness":
                    continue
                r = mrow(g, per, "ghat", j, dim)
                if r is None:
                    continue
                checked += 1
                if r.verdict in (DIR_HI, DIR_LO):
                    sig.append((r.verdict, bool(r.thin), f"{GROUP_SHORT[g]}·{PERIOD_LABEL[per]}·{lab}：偏差 {ci_txt(r)}，"
                                f"被行权过的 (名字, 到期) {r.n_eff_assigned} 个" + ("，样本太薄" if r.thin else "")))
    if sig:
        out["contrast"] = (f"对照格（三组 × 全期 / 剔除 2025–26 × 两个远虚值桶与远虚值内 IV/σ_P 最高桶，μ = ĝ，共 {checked} 格）中偏差显著的 "
                           f"{len(sig)} 格：" + "；".join(t for _, _, t in sig) + "。")
    else:
        out["contrast"] = f"对照格（共 {checked} 格，μ = ĝ）中没有偏差显著的格。"
    sig_dirs = {v for v, _, _ in sig}
    sig_solid = [x for x in sig if not x[1]]

    # ---- 远虚值内按 IV/σ_P
    parts = []
    for j in range(len(IVR_LABELS)):
        r = mrow("pooled", "all", "ghat", j, "ivr")
        if r is None:
            continue
        parts.append(f"{IVR_LABELS[j]}：{r.n_cand} 个候选（被行权过的 (名字, 到期) {r.n_eff_assigned} 个），偏差 {ci_txt(r)} → {r.verdict}"
                     + ("，样本太薄" if r.thin else ""))
    out["ivr"] = "远虚值（K/S − 1 ≥ 15%）内按市场 IV / σ_P 分桶（合并组、全期、ĝ）：" + "；".join(parts) + "。"

    # ---- IVk 对照
    prim_dirs = {v for v, _ in prim.values() if v in (DIR_HI, DIR_LO)}
    rtop = mrow("pooled", "all", "ghat", far_ivr_top, "ivr")
    t = (f"此前 `research/cc_overvalued` 的发现：各行权价改用自身市场 IV（IVk）后通过 {ivk.get('IVk', '—')} 张"
         f"（平值口径 IVa 通过 {ivk.get('IVa', '—')} 张），即远虚值行权价上的市场 IV 高于平坦 σ_P。若市场是对的，"
         "平坦 σ_P 的模型应在远虚值、尤其 IV/σ_P 高的桶上高估 E[X]（ĝ 下偏差 > 0）。") if ivk else ""
    if prim_dirs == {DIR_HI}:
        t += "主格支持这一点：模型低估了远虚值 call 的实际赔付。"
    elif prim_dirs == {DIR_LO}:
        t += "主格方向相反：模型高估了远虚值 call 的实际赔付。"
    else:
        t += "主格偏差的 CI 含 0，既不支持也不否定。"
    if rtop is not None:
        t += (f"IV/σ_P {IVR_LABELS[far_ivr_top]} 的远虚值桶（最接近选中合约的情形）偏差 {ci_txt(rtop)} → {rtop.verdict}"
              + ("，样本太薄" if rtop.thin else "") + "。")
    out["ivk"] = t

    # ---- μ1（可实现）
    parts = []
    for j in FAR_BUCKETS:
        r, rx = mrow("pooled", "all", "mu1", j), mrow("pooled", "ex2526", "mu1", j)
        if r is None:
            continue
        parts.append(f"{MNY_LABELS[j]}：偏差 {ci_txt(r)} → {r.verdict}"
                     + (f"；剔除 2025–26 {ci_txt(rx)} → {rx.verdict}" if rx is not None else ""))
    out["mu1"] = "可实现口径（μ = μ1_t，偏差含漂移成分）合并组：" + "；".join(parts) + "。"

    # ---- (2) 更划算候选的实现
    parts = []
    for j in FAR_BUCKETS:
        for g in ("pooled", "holding"):
            r, rx = frow(g, "all", "fav_mu1", j), frow(g, "ex2526", "fav_mu1", j)
            if r is None:
                parts.append(f"{MNY_LABELS[j]}·{GROUP_SHORT[g]}：没有更划算候选")
                continue
            t = (f"{MNY_LABELS[j]}·{GROUP_SHORT[g]}：{r.n_cand} 个（占该桶 {pct(r.share_of_bucket, 1, False)}，"
                 f"被行权过的 (名字, 到期) {r.n_eff_assigned} 个），预测 {pct(r.mean_pred)}、实现 {ci_txt(r, 'mean_real')}"
                 + ("，样本太薄" if r.thin else ""))
            t += (f"；剔除 2025–26：{rx.n_cand} 个，实现 {ci_txt(rx, 'mean_real')}" + ("，样本太薄" if rx.thin else "")
                  if rx is not None else "；剔除 2025–26 没有这类候选")
            parts.append(t)
    thr = F[(F.sigma == s) & (F.selection == "fav_mu1")].threshold
    fav_all = [frow("pooled", "all", "fav_mu1", j) for j in FAR_BUCKETS]
    fav_all = [r for r in fav_all if r is not None]
    tail = ""
    if fav_all:
        sides = [ci_sign(r, "mean_real") for r in fav_all]
        if -1 in sides:
            tail = "合并组全期有远虚值桶的“更划算”候选实现 X/S 显著为负（跑输持有）。"
        elif 1 in sides:
            tail = "合并组全期有远虚值桶的“更划算”候选实现 X/S 显著为正（跑赢持有）。"
        else:
            tail = "合并组全期两个远虚值桶的“更划算”候选实现 X/S 的 CI 都含 0（或为边缘）：不能说它们跑赢持有，也不能说跑输。"
    # 判定本身准不准：预测 − 实现 = 漂移成分（E[X|μ1] − E[X|ĝ]）+ 非漂移成分（E[X|ĝ] − 实现）
    gparts, sig_cells, ex_sig, ex_drift = [], [], [], []
    for g in ("pooled", "holding"):
        for j in FAR_BUCKETS:
            r = frow(g, "all", "fav_mu1", j)
            if r is None:
                continue
            gparts.append(f"{GROUP_SHORT[g]}·{MNY_LABELS[j]} {ci_txt(r, 'gap')}，其中漂移 {ci_txt(r, 'drift_part')}、"
                          f"非漂移 {ci_txt(r, 'non_drift_part')}")
            if ci_sign(r, "gap") in (1, -1):
                sig_cells.append((g, j, r, ci_sign(r, "gap")))
            rx = frow(g, "ex2526", "fav_mu1", j)
            if rx is None:
                continue
            if ci_sign(rx, "gap") in (1, -1):
                ex_sig.append(f"{GROUP_SHORT[g]}·{MNY_LABELS[j]} {ci_txt(rx, 'gap')}")
            if ci_sign(rx, "drift_part") in (1, -1):
                ex_drift.append(f"{GROUP_SHORT[g]}·{MNY_LABELS[j]} {ci_txt(rx, 'drift_part')}")
    if not gparts:
        judg = ""
    elif sig_cells:
        dirs = {sd for *_, sd in sig_cells}
        where = "；".join(f"{GROUP_SHORT[g]}·{MNY_LABELS[j]} {ci_txt(r, 'gap')}，漂移 {ci_txt(r, 'drift_part')}"
                         for g, j, r, _ in sig_cells)
        drift_only = all(ci_sign(r, "drift_part") == sd and ci_sign(r, "non_drift_part") in (0, "mc", None)
                         for _, _, r, sd in sig_cells)
        word = {frozenset({1}): "偏乐观（预测的卖方超额高于实现", frozenset({-1}): "偏保守（预测的卖方超额低于实现"}.get(
            frozenset(dirs), "有偏差但各格方向不一致（")
        judg = f"“更划算”判定本身在全期显著{word}；显著且不属边缘的格：{where}）"
        if any(bool(r.thin) for *_, r, _ in sig_cells):
            judg += "。这些格按预先规定标为样本太薄（实现 X/S 的 CI 半宽不小于权利金），但预测 − 实现的 CI 不含 0"
        if len(dirs) == 1:
            judg += ("；差距来自漂移成分，即用 μ1_t 代替事后增长率 ĝ，非漂移成分（σ_P 与 J 的定价）不显著"
                     if drift_only else "；差距不全来自漂移成分")
        if ex_sig:
            judg += f"；剔除 2025–26 后仍显著：{'；'.join(ex_sig)}"
        else:
            judg += ("；剔除 2025–26 后各格预测 − 实现都不显著"
                     + (f"（漂移成分仍显著：{'；'.join(ex_drift)}）" if ex_drift else "")
                     + "，即这一偏差主要由 2025–26 驱动")
        judg += "。"
    else:
        judg = "全期各远虚值格的预测 − 实现都不显著（或为边缘）：没有证据表明“更划算”判定偏乐观或偏保守。"
    out["favourable_judgement"] = judg
    out["favourable"] = (f"“更划算”候选（E[X|μ1]/S > δ = {pct(float(thr.iloc[0]) if len(thr) else np.nan, 2, False)}）的实现 X/S："
                         + "；".join(parts) + "。" + tail
                         + ("预测 − 实现（全期）：" + "；".join(gparts) + "。" if gparts else "") + judg)

    # ---- 按虚值程度的 δ
    parts, diff_any, thin_b, flat_b = [], [], [], []
    dd_ = F[(F.sigma == s) & (F.selection == "pos_ghat")].delta_decision
    dd0 = float(dd_.iloc[0]) if len(dd_) else np.nan
    for j in FAR_BUCKETS:
        r = frow("pooled", "all", "pos_ghat", j)
        if r is None:
            continue
        parts.append(f"{MNY_LABELS[j]}：{pct(r.delta_bucket, 2, False)}（未截断 {ci_txt(r, 'gap')}，"
                     f"被行权过的 (名字, 到期) {r.n_eff_assigned} 个" + ("，样本太薄" if bool(r.thin) else "")
                     + f"）→ {r.delta_vs_decision}")
        if bool(r.thin):
            thin_b.append(MNY_LABELS[j])
        elif r.delta_vs_decision in ("更大", "更小"):
            diff_any.append(f"{MNY_LABELS[j]}（{r.delta_vs_decision}）")
        else:
            flat_b.append(MNY_LABELS[j])
    only_up = np.isfinite(dd0) and dd0 <= 0
    close = []
    if diff_any:
        close.append(f"{'、'.join(diff_any)} 与决策 δ 显著不同；本文不改 δ，是否按虚值程度分设 δ 由规格负责人决定")
    if thin_b:
        close.append(f"{'、'.join(thin_b)} 样本太薄，说不清远虚值是否需要{'更大的' if only_up else '不同的'} δ")
    if flat_b:
        close.append(f"{'、'.join(flat_b)} 与决策 δ 无显著差别")
    if not diff_any and not thin_b and flat_b:
        close.append("按虚值程度分设 δ 不会改变门槛")
    out["delta"] = (f"按虚值程度的 δ（§13.4(e) 同一定义只限该桶：合并组、全期、E[X|ĝ]/S > 0 的候选，下限 0）与决策 δ = "
                    f"{pct(dd0, 2, False)} 比较：" + "；".join(parts) + "。"
                    + ("；".join(close) + "。" if close else "")
                    + ("决策 δ = 0 而桶内 δ 下限为 0，这里只能检验“更大”。" if only_up else ""))

    # ---- 总结
    if not prim:
        concl = "回测没有远虚值候选，无法回答。"
    elif prim_dirs == {DIR_HI}:
        concl = "有证据表明模型在远虚值上定价偏低（低估赔付、高估卖方超额），方向与 IVk 的发现一致。"
    elif prim_dirs == {DIR_LO}:
        concl = "有证据表明模型在远虚值上定价偏高（高估赔付、低估卖方超额），方向与 IVk 的发现相反。"
    elif len(prim_dirs) > 1:
        concl = "两个远虚值桶的偏差方向相反，不能说模型在远虚值上系统性地偏向某一方。"
    else:
        prim_thin = all(t_ for _, t_ in prim.values())
        thin_l = [MNY_LABELS[j] for j, (_, t_) in prim.items() if t_]
        concl = "主格（合并组、全期）没有显著的误定价证据"
        if prim_thin:
            concl += "，且两个远虚值桶都样本太薄"
        elif thin_l:
            concl += "，其中 " + "、".join(thin_l) + " 样本太薄"
        concl += "。"
        dword = ("低估赔付（高估 E[X]）" if DIR_HI in sig_dirs else "高估赔付（低估 E[X]）") if len(sig_dirs) == 1 else ""
        if dword and sig_solid:
            concl += (f"对照格中有 {len(sig)} 格显著，方向一致，都是模型{dword}（其中 {len(sig_solid)} 格不算太薄）；"
                      "这是弱证据：主格不显著，显著的格只是多个对照中的一部分。")
            concl += ("方向与 IVk 的担忧一致。" if DIR_HI in sig_dirs else
                      "方向与 IVk 的担忧相反：在这些格里，历史上远虚值 call 的实际赔付低于模型预测。")
        elif len(sig_dirs) > 1:
            concl += f"对照格中显著的 {len(sig)} 格方向不一致，不构成单一方向的证据。"
        elif sig:
            concl += f"对照格中显著的 {len(sig)} 格都样本太薄，不据此下结论。"
        else:
            concl += "对照格也没有显著的格。"
        if prim_thin and not sig_solid:
            concl += "总的判断：样本太薄，说不清模型在远虚值上是高估还是低估了 call。"
        elif dword and sig_solid:
            concl += f"总的判断：没有可靠证据表明模型在远虚值上系统性地错定价；已有的弱证据指向模型{dword}。"
        else:
            concl += "总的判断：没有可靠证据表明模型在远虚值上系统性地错定价。"
    # ---- 远虚值内误差是否随 IV/σ_P 变化（最高桶 − 最低桶，配对）
    def thin_d(r):
        if not bool(r.thin):
            return ""
        ends = "两端桶" if bool(r.thin_hi) and bool(r.thin_lo) else ("高桶" if bool(r.thin_hi) else "低桶")
        return (f"，样本太薄（{ends}样本太薄；被行权过的 (名字, 到期)：高桶 {int(r.n_eff_assigned_hi)} 个、"
                f"低桶 {int(r.n_eff_assigned_lo)} 个）")

    def is_more(r):
        return str(r.verdict).endswith("显著更多")

    def is_less(r):
        return str(r.verdict).endswith("显著更少")

    def plab(per, subk):
        return f"{PERIOD_LABEL[per]}·{SUBSET_LABEL[subk]}"

    parts, grad = [], {}
    for per in MNY_PERIODS:
        for subk in SUBSETS:
            r = mrow("pooled", per, "ghat", "diff", "ivr", subk)
            if r is None:
                continue
            grad[(per, subk)] = r
            parts.append(f"{plab(per, subk)}：{ci_txt(r)} → {r.verdict}{thin_d(r)}")
    other = [x for x in SIGMAS if x != s]
    o_rows = {}
    for s2 in other:
        for per in MNY_PERIODS:
            r = mrow("pooled", per, "ghat", "diff", "ivr", "all", s2)
            if r is not None:
                o_rows[(s2, per)] = r
    oparts = [f"{SIGMA_SHORT[s2]}·{PERIOD_LABEL[per]} {ci_txt(r)} → {r.verdict}{thin_d(r)}" for (s2, per), r in o_rows.items()]
    out["ivr_diff"] = (f"远虚值（K/S − 1 ≥ 15%）内，市场 IV / σ_P {IVR_DIFF_LABEL} 两桶的偏差之差（合并组、μ = ĝ、{SIGMA_SHORT[s]}；"
                       "差 > 0 即市场比模型贵得越多，模型越高估 E[X]；任一端桶样本太薄则差也记样本太薄）：" + "；".join(parts) + "。"
                       + (f"另一套 σ：{'；'.join(oparts)}。" if oparts else ""))
    allcells = {**{(s, *k_): r for k_, r in grad.items()}, **{(s2, per, "all"): r for (s2, per), r in o_rows.items()}}
    more = [k_ for k_, r in allcells.items() if is_more(r) and not bool(r.thin)]
    less = [k_ for k_, r in allcells.items() if is_less(r) and not bool(r.thin)]
    sig_thin = [k_ for k_, r in allcells.items() if (is_more(r) or is_less(r)) and bool(r.thin)]
    n_sig = len(more) + len(less) + len(sig_thin)

    def clab(k_):
        s_, per, subk = k_
        return f"{SIGMA_SHORT[s_]}·{plab(per, subk)}"

    def cell_detail(k_):
        s_, per, subk = k_
        r = allcells[k_]
        hi = mrow("pooled", per, "ghat", far_ivr_top, "ivr", subk, s_)
        lo = mrow("pooled", per, "ghat", 0, "ivr", subk, s_)
        t_ = f"{clab(k_)} 差 {ci_txt(r)}"
        if hi is not None and lo is not None:
            t_ += f"（高桶偏差 {ci_txt(hi)}、低桶 {ci_txt(lo)}"
            if lo.verdict == DIR_LO and hi.verdict not in (DIR_HI, DIR_LO):
                t_ += "：差来自低桶被模型低估 E[X]，高桶自身不显著"
            elif hi.verdict == DIR_HI and lo.verdict not in (DIR_HI, DIR_LO):
                t_ += "：差来自高桶被模型高估 E[X]"
            t_ += "）"
        return t_

    tops = [(per, mrow("pooled", per, "ghat", far_ivr_top, "ivr")) for per in MNY_PERIODS]
    tops = [(per, r) for per, r in tops if r is not None]
    top_ns = bool(tops) and all(r.verdict not in (DIR_HI, DIR_LO) for _, r in tops)
    prim = grad.get(("all", "all"))
    prim_sig = prim is not None and (is_more(prim) or is_less(prim)) and not bool(prim.thin)
    out["conclusion"] = concl
    fin = "回答第 (3) 问：" + (concl.split("总的判断：")[-1] if "总的判断：" in concl else concl)
    fp = picks[picks.moneyness >= IVR_MIN_MNY] if len(picks) else picks
    picks_txt = ""
    if len(fp):
        n_hi = int((fp.iv_over_sigma >= IVR_EDGES[-2]).sum())
        n_cr = int(fp.cross.astype(bool).sum()) if "cross" in fp else 0
        picks_txt = (f"选中的 {len(fp)} 张远虚值合约 IV/σ_P 为 {num(fp.iv_over_sigma.min(), 2)}–{num(fp.iv_over_sigma.max(), 2)}"
                     f"（{n_hi} 张 ≥ {IVR_EDGES[-2]:.1f}，{n_cr} 张跨财报），落在 IV/σ_P 高的一侧")
    if more and not less:
        if prim_sig:
            fin += (f"但误差在远虚值内不均匀：与 IV/σ_P 低的远虚值合约相比，在市场 IV 比 σ_P 高得多的远虚值合约上，模型相对高估 E[X]"
                    f"（主格 {SIGMA_SHORT[s]}·{plab('all', 'all')} {ci_txt(prim)}）。")
        else:
            fin += (f"远虚值内误差随 IV/σ_P 变化只有迹象：主格（{SIGMA_SHORT[s]}·{plab('all', 'all')}）两桶之差 "
                    + (f"{ci_txt(prim)}不显著{thin_d(prim)}。" if prim is not None else "—。"))
        fin += "显著且两端都不算太薄的格：" + "；".join(cell_detail(k_) for k_ in more)
        if sig_thin:
            fin += f"；显著但一端样本太薄、不计的：{'、'.join(clab(k_) for k_ in sig_thin)}"
        fin += (f"。共检验 {len(allcells)} 格（{SIGMA_SHORT[s]} {len(grad)} 格、另一套 σ {len(o_rows)} 格），显著 {n_sig} 格"
                + (f"，其中 {len(sig_thin)} 格一端样本太薄" if sig_thin else "")
                + ("；主格不显著，属弱证据。" if not prim_sig else "。"))
        if top_ns:
            fin += (f"IV/σ_P {IVR_LABELS[far_ivr_top]} 桶自身的偏差在全期与剔除 2025–26 都不显著（"
                    + "；".join(f"{PERIOD_LABEL[per]} {ci_txt(r)}" for per, r in tops)
                    + "），所以这是相对于低 IV/σ_P 桶的差，不是在选中合约这一类上测到的高估。")
        if picks_txt:
            fin += (picks_txt + "，即相对偏乐观的一侧；方向与 IVk 的担忧一致。"
                    "所以回测“平均没有偏差”不能为这些合约的“更划算”判定背书。")
    elif less and not more:
        fin += "远虚值内误差随 IV/σ_P 的变化方向与 IVk 的担忧相反（市场多出的 IV 越多，模型越低估 E[X]）。"
    elif more and less:
        fin += "远虚值内误差随 IV/σ_P 的变化在不同格方向不一致，不下结论。"
    elif sig_thin:
        fin += (f"远虚值内误差随 IV/σ_P 变化：显著的 {len(sig_thin)} 格（{'、'.join(clab(k_) for k_ in sig_thin)}）"
                "都有一端样本太薄，不据此下结论。")
        if picks_txt:
            fin += picks_txt + "，回测在这一侧的证据太薄，不能为这些合约的“更划算”判定背书。"
    else:
        fin += "也没有证据表明远虚值内的误差随市场 IV/σ_P 变化。"
    if len(picks):
        n_beyond = int((np.round(picks.moneyness, BUCKET_ROUND) > round(bt_max, BUCKET_ROUND)).sum())
        if n_beyond:
            fin += f"另外，{n_beyond} 张选中合约的虚值程度超出回测样本，对它们没有直接证据。"
    if judg:
        fin += "回答第 (2) 问：" + judg
    out["final"] = fin
    return out


# ================================================================== 报告
def pct(x, nd=2, sign=True) -> str:
    if x is None or not np.isfinite(x):
        return "—"
    return f"{x * 100:+.{nd}f}%" if sign else f"{x * 100:.{nd}f}%"


def num(x, nd=3, sign=False) -> str:
    if x is None or not np.isfinite(x):
        return "—"
    return f"{x:+.{nd}f}" if sign else f"{x:.{nd}f}"


def cis(lo, hi, f=pct, **kw) -> str:
    if lo is None or not (np.isfinite(lo) and np.isfinite(hi)):
        return "不报 CI"
    return f"[{f(lo, **kw)}, {f(hi, **kw)}]"


def is_mc(r, name: str) -> bool:
    v = r.get(f"{name}_mc", False) if hasattr(r, "get") else False
    return bool(v) if isinstance(v, (bool, np.bool_)) else False


def cim(r, name: str, f=None, **kw) -> str:
    """表格用 CI；端点贴近参照值（蒙特卡洛边缘）时加 †。"""
    return cis(r[f"{name}_lo"], r[f"{name}_hi"], f or pct, **kw) + ("†" if is_mc(r, name) else "")


def ci_side(lo, hi) -> str:
    """CI 相对 0 的位置：'>0'、'<0'、'跨0'、'无'。"""
    if lo is None or not (np.isfinite(lo) and np.isfinite(hi)):
        return "无"
    return ">0" if lo > 0 else ("<0" if hi < 0 else "跨0")


def build_report(ctx: dict) -> str:
    S, DR, DEC, REL, PIT, CMP, SIG, DT, PHI = (ctx[k] for k in ("summary", "drift", "decile", "reliability", "pit",
                                                                  "compare", "signal", "delta_table", "phi_table"))
    dj, pj = ctx["delta_json"], ctx["phi_json"]
    L = []
    w = L.append

    def srow(s, mu, who, per="all", sub="all", lvl="group"):
        r = S[(S.sigma == s) & (S.mu == mu) & (S.level == lvl) & (S.who == who) & (S.period == per) & (S.subset == sub)]
        return r.iloc[0] if len(r) else None

    def drow(s, who, per="all", sub="all", lvl="group"):
        r = DR[(DR.sigma == s) & (DR.level == lvl) & (DR.who == who) & (DR.period == per) & (DR.subset == sub)]
        return r.iloc[0] if len(r) else None

    def prow(s, who, sub="all", seq="offset0", lvl="group"):
        r = PIT[(PIT.sigma == s) & (PIT.sequence == seq) & (PIT.level == lvl) & (PIT.who == who) & (PIT.subset == sub)]
        return r.iloc[0] if len(r) else None

    sel = SIGMA_SHORT["sel"]
    w("# cc14 §13.4 模型校准（真实 bid 回测面板）")
    w("")
    w(f"由 `src/cc14/backtest/calibration.py` 生成（{ctx['run_utc']}）。规格见 `research/cc14/MODEL_SPEC.md` v0.3 §13.4 (a)–(f)，"
      f"面板为 `data/cc14/backtest/panel.parquet`（sha256 {ctx['panel_sha'][:12]}…，列说明见 `research/cc14/backtest/panel_columns.csv`）。"
      "本文数字全部来自同目录的 CSV 与 JSON，运行清单见 `run_manifest_calibration.json`。")
    w("")
    w(f"σ̂ 两套：{SIGMA_LABEL['sel']}、{SIGMA_LABEL['F1']}。μ 两种：μ1_t（决策日可得，**可实现**）与 ĝ（该名字同一分段的事后平均收益，"
      "**事后诊断，不可实现**）。E[X] 与实现值都以占 S 的比例表示（X/S），每张合约持有到期、按 bid 成交、到期收盘 R1 买回；"
      "回测未检验容量。方法选择用了 2020–2026 的数据，与回测期重叠，属轻度选择前视。")
    w("")

    # ---------------- 要点
    w("## 要点")
    w("")
    # 排序
    for s in SIGMAS:
        parts = []
        for who in ("pooled", "holding"):
            r = srow(s, "mu1", who)
            if r is None:
                continue
            parts.append(f"{GROUP_SHORT[who]}戳内斜率 {num(r.within_slope, 2)}（CI {cis(r.within_slope_lo, r.within_slope_hi, num, nd=2)}），"
                         f"戳内 E[X] 最高者比戳内平均 {pct(r.top_minus_mean)}（CI {cis(r.top_minus_mean_lo, r.top_minus_mean_hi)}），"
                         f"戳间斜率 {num(r.between_slope, 2)}（CI {cis(r.between_slope_lo, r.between_slope_hi, num, nd=2)}），"
                         f"合并 Spearman {num(r.spearman)}（CI {cis(r.spearman_lo, r.spearman_hi, num)}），"
                         f"戳内 Spearman {num(r.within_spearman)}（CI {cis(r.within_spearman_lo, r.within_spearman_hi, num)}）")
        w(f"- **排序指标（{SIGMA_LABEL[s]}，μ1，全期）**：" + "；".join(parts) + "。")
    w("- " + ctx["verdict_rank"])
    w("- " + ctx["verdict_signal"])
    w("- " + ctx["verdict_level"])
    w("- " + ctx["verdict_sigmaP"])
    w("- " + ctx["verdict_J"])
    w("- " + ctx["verdict_sigma"])
    w("- " + ctx["verdict_zphi"])
    ds = dj["by_sigma"]
    w(f"- **δ（§9.1 赢家诅咒修正，(e)）**：{SIGMA_LABEL['sel']} δ = {pct(ds['sel']['delta'], 2, False)} 的 S"
      f"（未截断值 {pct(ds['sel']['delta_raw'])}，CI {cis(ds['sel']['delta_raw_lo'], ds['sel']['delta_raw_hi'])}，"
      f"{ds['sel']['n_cand']} 个候选、{ds['sel']['n_eff']} 个 (名字, 到期)、{ds['sel']['n_quarters']} 个季度块）；"
      f"F1 δ = {pct(ds['F1']['delta'], 2, False)}（未截断 {pct(ds['F1']['delta_raw'])}，CI "
      f"{cis(ds['F1']['delta_raw_lo'], ds['F1']['delta_raw_hi'])}）。取合并组、全期（预先规定），写入 `delta.json`。"
      f"戳等权：{SIGMA_SHORT['sel']} 未截断 {pct(ds['sel']['delta_raw_sw'])}（CI {cis(ds['sel']['delta_raw_sw_lo'], ds['sel']['delta_raw_sw_hi'])}）、"
      f"F1 {pct(ds['F1']['delta_raw_sw'])}（CI {cis(ds['F1']['delta_raw_sw_lo'], ds['F1']['delta_raw_sw_hi'])}）；"
      f"剔除 2025–26：{SIGMA_SHORT['sel']} {pct(dj['by_group']['sel']['pooled']['ex2526']['delta_raw'])}"
      f"（CI {cis(dj['by_group']['sel']['pooled']['ex2526']['delta_raw_lo'], dj['by_group']['sel']['pooled']['ex2526']['delta_raw_hi'])}）、"
      f"F1 {pct(dj['by_group']['F1']['pooled']['ex2526']['delta_raw'])}"
      f"（CI {cis(dj['by_group']['F1']['pooled']['ex2526']['delta_raw_lo'], dj['by_group']['F1']['pooled']['ex2526']['delta_raw_hi'])}）。"
      + ctx["delta_caveat"])
    ps = pj["by_sigma"]
    w(f"- **φ（§12 离散因子，(f)）**：{SIGMA_LABEL['sel']} φ = {num(ps['sel']['phi'], 2)}（未截断 {num(ps['sel']['phi_raw'], 2)}，"
      f"CI {cis(ps['sel']['phi_raw_lo'], ps['sel']['phi_raw_hi'], num, nd=2)}）；F1 φ = {num(ps['F1']['phi'], 2)}（未截断 "
      f"{num(ps['F1']['phi_raw'], 2)}，CI {cis(ps['F1']['phi_raw_lo'], ps['F1']['phi_raw_hi'], num, nd=2)}）。"
      f"取持仓组 M-μ1 序列、P(被行权 | μ1)（预先规定），写入 `phi.json`。")
    if "mny_text" in ctx:
        w("- **远虚值合约的证据（第 10 节）**：" + ctx["mny_text"]["final"])
    w("")

    # ---------------- 1 样本
    w("## 1. 样本与推断")
    w("")
    w("| 组 | 名字 | 候选合约 | 戳 | 有效样本（不同 (名字, 到期)） | 季度块 | 跨财报占比 |")
    w("|---|---|---|---|---|---|---|")
    for g in GROUPS:
        r = srow("sel", "mu1", g)
        rc = srow("sel", "mu1", g, sub="cross")
        share = rc.n_cand / r.n_cand if rc is not None else np.nan
        w(f"| {GROUP_LABEL[g]} | {' '.join(GROUPS[g])} | {r.n_cand} | {r.n_stamps} | {r.n_eff} | {r.n_quarters} | {pct(share, 1, False)} |")
    w("")
    w(f"- 样本 = 面板中已实现的候选（X 非空、(t, e] 不含拆股或分拆）。剔除跨拆股的 {ctx['n_split_rows']} 行；MRVL（{ctx['n_mrvl']} 行）只列出，不进统计（与 BACKTEST.md 相同）。")
    w(f"- 推断单位 = 戳：季度块自助 {N_BOOT} 次，按决策日所在日历季度整块抽取，块内所有名字的所有戳连同全部候选一起进出；合并组每次抽样对所有名字取同一批季度。"
      f"同一 (组, 分段) 的全部指标、两套 σ、两种 μ 共用同一批抽样，σ 与 μ 之间的差为配对比较。有数据的季度 < {BLOCKS_MIN} 时不报 CI。")
    w("- 点估计以候选等权为主（预先规定），偏差、δ 与“更划算”信号的实现另报戳等权（每戳权重 1，戳内候选均分）。同一戳的候选共享同一个 S_e，彼此高度相关，"
      "所以候选数远大于信息量；有效样本数（不同 (名字, 到期)）才是量级参考，CI 已按季度整块计入这种相关。")
    w(f"- 蒙特卡洛护栏：自助抽样中落在参照值另一侧的比例与 2.5% 相差不超过 {MC_Z:.0f} 个二项标准误（{N_BOOT} 次抽样时约 ±"
      f"{MC_Z * np.sqrt(0.025 * 0.975 / N_BOOT) * 100:.2f} 个百分点）时，“CI 是否含参照值”会随抽样种子变化，判定写作“{MARGINAL}”。")
    w("")
    DN = ctx["density"]
    yrs = sorted(DN.year.unique())
    w("每戳候选数（按决策年份）。候选等权时，每戳的权重正比于其候选数，所以候选较密的年份权重更大：")
    w("")
    w("| 组 | " + " | ".join(str(y) for y in yrs) + " |")
    w("|---|" + "---|" * len(yrs))
    for g in GROUPS:
        cells = []
        for y in yrs:
            r = DN[(DN.group == g) & (DN.year == y)]
            cells.append("—" if r.empty else f"{num(r.iloc[0].cand_per_stamp, 1)}（戳 {r.iloc[0].n_stamps}，候选占 "
                                             f"{pct(r.iloc[0].share_cand, 0, False)}）")
        w(f"| {GROUP_SHORT[g]} | " + " | ".join(cells) + " |")
    w("")

    # ---------------- 2 排序与校准
    w("## 2. E[X] 的排序与校准（(a)(b)）")
    w("")
    w("偏差 = mean(预测 E[X]/S − 实现 X/S)：> 0 表示模型高估了卖方超额（实际赔付大于模型），< 0 表示低估。斜率 = 实现对预测的 OLS 斜率（完美校准为 1；< 1 表示预测的离散度过大）。"
      "REL = Σ_k n_k·(组预测均值 − 组实现均值)²/n（十组，越小越好；单位为 (X/S)²，表中 ×10⁴；它是平方量，自助分布右偏，CI 可能不含点估计）。"
      "戳内斜率 = 各戳内去均值后实现对预测的 OLS 斜率（固定效应；回答“同一戳挑哪张”，完美为 1）；戳间斜率 = 戳平均实现对戳平均预测的斜率（戳等权；回答“这一戳卖不卖”）。"
      "戳内 Spearman：每戳 ≥ 5 个候选，戳等权平均。")
    w("")
    w(ctx["spearman_note"])
    w("")
    w("| σ | μ | 组 | 预测均值 | 实现均值 | 偏差（CI） | 偏差·戳等权（CI） | 斜率（CI） | 戳内斜率（CI） | 戳间斜率（CI） | Spearman（CI） | 戳内 Spearman（CI） | 戳内最高 − 平均（CI） | REL×10⁴（CI） |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for mu in MUS:
            for g in GROUPS:
                r = srow(s, mu, g)
                w(f"| {SIGMA_SHORT[s]} | {'μ1' if mu == 'mu1' else 'ĝ'} | {GROUP_SHORT[g]} | {pct(r.mean_pred)} | {pct(r.mean_real)} | "
                  f"{pct(r.bias)} {cim(r, 'bias')} | {pct(r.bias_sw)} {cim(r, 'bias_sw')} | "
                  f"{num(r.slope, 2)} {cis(r.slope_lo, r.slope_hi, num, nd=2)} | "
                  f"{num(r.within_slope, 2)} {cis(r.within_slope_lo, r.within_slope_hi, num, nd=2)} | "
                  f"{num(r.between_slope, 2)} {cis(r.between_slope_lo, r.between_slope_hi, num, nd=2)} | "
                  f"{num(r.spearman)} {cis(r.spearman_lo, r.spearman_hi, num)} | {num(r.within_spearman)} "
                  f"{cis(r.within_spearman_lo, r.within_spearman_hi, num)} | {pct(r.top_minus_mean)} "
                  f"{cis(r.top_minus_mean_lo, r.top_minus_mean_hi)} | {num(r.rel * 1e4, 2)} "
                  f"{cis(r.rel_lo * 1e4, r.rel_hi * 1e4, num, nd=2)} |")
    w("")
    w(f"† = 蒙特卡洛边缘：CI 端点贴近参照值（偏差类为 0，PIT 尾部频率为目标值 10% 或 5%；自助抽样落在参照值另一侧的比例与 2.5% 相差 ≤ {MC_Z:.0f} 个二项标准误），“是否显著”随抽样种子变化，不据此下结论。下文各表同。")
    w("")
    w("### 2.1 十分组（全期，全部候选）")
    w("")
    for s in SIGMAS:
        for g in ("pooled", "holding"):
            w(f"**{SIGMA_LABEL[s]}，{GROUP_LABEL[g]}**")
            w("")
            w("| 组 | 预测区间 | 候选 | 有效样本 | 预测均值（μ1） | 实现均值 | 实现 − 预测（CI） | 漂移中性实现 | 预测均值（ĝ，按 ĝ 分组） | 实现 − 预测（ĝ，CI） |")
            w("|---|---|---|---|---|---|---|---|---|---|")
            a = DEC[(DEC.sigma == s) & (DEC.group == g) & (DEC.mu == "mu1")].sort_values("bin")
            b = DEC[(DEC.sigma == s) & (DEC.group == g) & (DEC.mu == "ghat")].sort_values("bin")
            for (_, x), (_, y) in zip(a.iterrows(), b.iterrows()):
                w(f"| {x.bin} | {pct(x.pred_min)} ~ {pct(x.pred_max)} | {x.n_cand} | {x.n_eff} | {pct(x.mean_pred)} | "
                  f"{pct(x.mean_real)} | {pct(x.real_minus_pred)} {cis(x.real_minus_pred_lo, x.real_minus_pred_hi)} | "
                  f"{pct(x.mean_real_dn)} | {pct(y.mean_pred)} | {pct(y.real_minus_pred)} "
                  f"{cis(y.real_minus_pred_lo, y.real_minus_pred_hi)} |")
            w("")
    w("两套分组各自按对应 μ 下的预测等频切分（ĝ 列与 μ1 列的第 k 组不是同一批合约）。“漂移中性实现”为 X^dn/S（§13.0.3，事后诊断）。完整表见 `decile_<σ>.csv`。")
    w("")
    w("### 2.2 漂移成分（(b)）")
    w("")
    w("漂移成分 = 偏差(μ1) − 偏差(ĝ) = mean(E[X|μ1] − E[X|ĝ])/S：模型因为用了 μ1 而不是事后的 ĝ 所多算（或少算）的超额。")
    w("")
    w("| σ | 组 | 分段 | 偏差（μ1） | 偏差（ĝ） | 漂移成分（CI） | 偏差 μ1·戳等权（CI） | 偏差 ĝ·戳等权（CI） | 漂移·戳等权（CI） |")
    w("|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for g in GROUPS:
            for per in PERIODS:
                r = drow(s, g, per)
                if r is None:
                    continue
                w(f"| {SIGMA_SHORT[s]} | {GROUP_SHORT[g]} | {PERIOD_LABEL[per]} | {pct(r.bias_mu1)} {cim(r, 'bias_mu1')} | "
                  f"{pct(r.bias_ghat)} {cim(r, 'bias_ghat')} | {pct(r.drift_component)} {cim(r, 'drift_component')} | "
                  f"{pct(r.bias_mu1_sw)} {cim(r, 'bias_mu1_sw')} | {pct(r.bias_ghat_sw)} {cim(r, 'bias_ghat_sw')} | "
                  f"{pct(r.drift_component_sw)} {cim(r, 'drift_component_sw')} |")
    w("")

    # ---------------- 3 σ_P 与 J
    w("## 3. σ_P 与 J 是否有偏（只看 μ = ĝ）")
    w("")
    w("不跨财报的合约只受 σ_P 影响；跨财报的合约另含 J。偏差 > 0 ⇒ 实际赔付大于模型 ⇒ 模型分布偏窄（σ_P 或 J 偏小）；< 0 ⇒ 偏宽。"
      "ĝ 只把每个名字、每个分段的**平均**漂移对齐；分段内漂移的时变（动量、行情段）仍会表现为“分布偏窄”，所以 ĝ 下的正偏差是 σ_P 偏低的上界而非纯度量。"
      "偏差同时受位置与尺度影响，所以 σ_P、J 的尺度只看 PIT 的对称量：两尾之和与 sd Φ⁻¹(u)；位置只看 mean Φ⁻¹(u)，其 CI 不含 0 才判位置偏移。"
      "只有一侧尾部显著、mean Φ⁻¹(u) 不显著时记为“不确定（单侧尾部）”，既不作尺度证据，也不作位置证据。")
    w("")
    w("| σ | 组 | 子集 | 候选 | 有效样本 | 偏差 ĝ（CI） | 斜率 ĝ（CI） | 被行权率 − P̂（CI） | PIT P(u>0.90)（CI） | PIT P(u<0.10)（CI） | 两尾之和（CI） | sd Φ⁻¹(u)（CI） | mean Φ⁻¹(u)（CI） |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for g in GROUPS:
            for sub in SUBSETS:
                r = srow(s, "ghat", g, sub=sub)
                p = prow(s, g, sub)
                if r is None:
                    continue
                pt_ = (f"{pct(p.p_gt90, 1, False)} {cim(p, 'p_gt90', nd=1, sign=False)} | "
                       f"{pct(p.p_lt10, 1, False)} {cim(p, 'p_lt10', nd=1, sign=False)} | "
                       f"{pct(p.p_tail2, 1, False)} {cim(p, 'p_tail2', nd=1, sign=False)} | "
                       f"{num(p.sd_z)} {cim(p, 'sd_z', num, nd=3)} | "
                       f"{num(p.mean_z, 3, True)} {cim(p, 'mean_z', num, nd=3, sign=True)}") if p is not None \
                    else "— | — | — | — | —"
                w(f"| {SIGMA_SHORT[s]} | {GROUP_SHORT[g]} | {SUBSET_LABEL[sub]} | {r.n_cand} | {r.n_eff} | {pct(r.bias)} "
                  f"{cim(r, 'bias')} | {num(r.slope, 2)} {cis(r.slope_lo, r.slope_hi, num, nd=2)} | "
                  f"{pct(r.assign_gap)} {cim(r, 'assign_gap')} | {pt_} |")
    w("")
    w("PIT 列取自 U-δ0.20 的非重叠序列（相位 0），其余列取自全部候选。PIT 的目标值：P(u>0.90) = P(u<0.10) = 10%，两尾之和 20%，"
      f"sd Φ⁻¹(u) = 1（尺度），mean Φ⁻¹(u) = 0（位置）。尺度偏窄 ⇒ 两尾都厚、sd > 1；位置偏移 ⇒ 一尾厚一尾薄、sd 不变。"
      f"Φ⁻¹ 前 u 截到 [{Z_CLIP}, {1 - Z_CLIP}]，不截断的结果见第 4.1 节。")
    w("")
    w("J 的检验：跨财报与不跨财报的 ĝ 偏差之差（同一批自助抽样，配对）。")
    w("")
    w("| σ | 组 | 偏差差（跨 − 不跨，CI） |")
    w("|---|---|---|")
    for s in SIGMAS:
        for g in GROUPS:
            jd = ctx["J_diff"][(s, g)]
            w(f"| {SIGMA_SHORT[s]} | {GROUP_SHORT[g]} | {pct(jd['diff'])} {cis(jd['diff_lo'], jd['diff_hi'])}{'（' + MARGINAL + '）' if jd['diff_mc'] else ''} |")
    w("")
    w("逐名（持仓组，ĝ，全期，全部候选；FORM WDC MXL ENTG 为校准样本，不单独出结论）：")
    w("")
    w("| σ | 名字 | 候选 | 有效样本 | 季度块 | 偏差 ĝ（CI） | 偏差 μ1（CI） | Spearman μ1 | 戳内 Spearman μ1 | PIT P(u>0.90) | PIT 笔数 |")
    w("|---|---|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for tk in GROUPS["holding"]:
            r = srow(s, "ghat", tk, lvl="name")
            r1 = srow(s, "mu1", tk, lvl="name")
            p = prow(s, tk, lvl="name")
            if r is None:
                continue
            w(f"| {SIGMA_SHORT[s]} | {tk} | {r.n_cand} | {r.n_eff} | {r.n_quarters} | {pct(r.bias)} {cis(r.bias_lo, r.bias_hi)} | "
              f"{pct(r1.bias)} {cis(r1.bias_lo, r1.bias_hi)} | {num(r1.spearman)} | {num(r1.within_spearman)} | "
              f"{pct(p.p_gt90, 1, False) if p is not None else '—'} | {p.n_trades if p is not None else 0} |")
    w("")

    # ---------------- 4 PIT
    w("## 4. PIT（(c)）")
    w("")
    w("u = F_A(S_e | ·, μ = ĝ)：模型 A 在事后平均漂移下给出的到期价累积概率。模型正确时 u 服从均匀分布，每个十分位 10%。"
      "序列 = 每个名字 U-δ0.20 的非重叠序列（相位 0；10 个相位合并作敏感性，见 CSV）。χ² 为对均匀分布的拟合统计量，p 值假设独立（未按块调整），只作参考。")
    w("")
    w("| σ | 组 | 笔数 | 季度块 | 十分位频数（1→10） | P(u>0.90) | P(u>0.95) | P(u<0.10) | P(u<0.05) | 两尾之和 | sd Φ⁻¹(u) | mean Φ⁻¹(u)（ĝ 平摊可解释） | 均值 u | χ²（p） |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for g in GROUPS:
            p = prow(s, g)
            fr = " ".join(f"{p[f'freq_{j:02d}'] * 100:.0f}" for j in range(1, 11))
            w(f"| {SIGMA_SHORT[s]} | {GROUP_SHORT[g]} | {p.n_trades} | {p.n_quarters} | {fr} | {pct(p.p_gt90, 1, False)} "
              f"{cim(p, 'p_gt90', nd=1, sign=False)} | {pct(p.p_gt95, 1, False)} "
              f"{cim(p, 'p_gt95', nd=1, sign=False)} | {pct(p.p_lt10, 1, False)} {cim(p, 'p_lt10', nd=1, sign=False)} | "
              f"{pct(p.p_lt05, 1, False)} | {pct(p.p_tail2, 1, False)} {cim(p, 'p_tail2', nd=1, sign=False)} | "
              f"{num(p.sd_z)} {cim(p, 'sd_z', num, nd=3)} | {num(p.mean_z, 3, True)} {cim(p, 'mean_z', num, nd=3, sign=True)}"
              f"（{num(p.mean_z_alloc, 3, True)}） | {num(p.mean_u)} | {num(p.chi2, 1)}（{num(p.chi2_p_naive, 3)}） |")
    w("")
    w("逐名见 `pit_<σ>.csv`（level = name）。")
    w("")
    w("### 4.1 u 截断的敏感性")
    w("")
    w(f"Φ⁻¹(u) 前把 u 截到 [{Z_CLIP}, {1 - Z_CLIP}]（|Φ⁻¹(u)| ≤ {norm.ppf(1 - Z_CLIP):.2f}），防止少数极端 u 主导标准差。"
      f"截断是{Z_CLIP_INTRODUCED}，所以下表并列不截断的结果（同一批季度块抽样）。"
      "u 在浮点上为 0 或 1 时不截断的 Φ⁻¹(u) 为无穷，这类笔数单列，不进不截断的均值与标准差。")
    w("")
    w("| σ | 组 | 子集 | 笔数 | 被截断笔数 | Φ⁻¹ 为无穷 | mean Φ⁻¹(u) 截断（CI） | mean 不截断（CI） | sd Φ⁻¹(u) 截断（CI） | sd 不截断（CI） | 尺度判定 截断 / 不截断 | 位置判定 截断 / 不截断 |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for g in GROUPS:
            for sub in SUBSETS:
                p = prow(s, g, sub)
                if p is None:
                    continue
                cl = ctx["clip_cells"][(s, g, sub)]
                w(f"| {SIGMA_SHORT[s]} | {GROUP_SHORT[g]} | {SUBSET_LABEL[sub]} | {p.n_trades} | {int(p.n_clipped)} | "
                  f"{int(p.n_z_infinite)} | {num(p.mean_z, 3, True)} {cim(p, 'mean_z', num, nd=3, sign=True)} | "
                  f"{num(p.mean_z_noclip, 3, True)} {cim(p, 'mean_z_noclip', num, nd=3, sign=True)} | "
                  f"{num(p.sd_z)} {cim(p, 'sd_z', num, nd=3)} | {num(p.sd_z_noclip)} {cim(p, 'sd_z_noclip', num, nd=3)} | "
                  f"{cl['scale']} / {cl['scale_nc']} | {cl['loc']} / {cl['loc_nc']} |")
    w("")
    w(ctx["clip_note"])
    w("")

    # ---------------- 5 P(assign)
    w("## 5. P(被行权) 的可靠性（(d)）")
    w("")
    w("按预测概率等频分五组；每组报预测均值、实际被行权率及差（CI）。")
    w("")
    for s in SIGMAS:
        for mu in MUS:
            w(f"**{SIGMA_LABEL[s]}，{MU_LABEL[mu]}**")
            w("")
            w("| 组 | " + " | ".join(GROUP_SHORT[g] + "：预测 / 实际（差，CI）" for g in GROUPS) + " |")
            w("|---|" + "---|" * len(GROUPS))
            for b in list(range(1, N_PGROUP + 1)) + ["all"]:
                cells = []
                for g in GROUPS:
                    r = REL[(REL.sigma == s) & (REL.mu == mu) & (REL.group == g) & (REL.bin.astype(str) == str(b))]
                    if r.empty:
                        cells.append("—")
                        continue
                    r = r.iloc[0]
                    cells.append(f"{pct(r.mean_p_pred, 1, False)} / {pct(r.assign_rate, 1, False)}（{pct(r.rate_minus_pred, 1)}，"
                                 f"{cis(r.rate_minus_pred_lo, r.rate_minus_pred_hi, pct, nd=1)}）")
                w(f"| {'全部' if b == 'all' else b} | " + " | ".join(cells) + " |")
            w("")

    # ---------------- 6 δ
    w("## 6. δ：赢家诅咒修正（(e)，§9.1）")
    w("")
    w("δ = 在 μ = ĝ 下预测 E[X|ĝ]/S > 0 的候选中，mean(预测 − 实现)，下限 0。单位是占 S 的比例，与 §9.1 的门槛 E[X|μ_base]/S > δ 同单位。"
      "主值预先规定为合并组、全期；δ 修正的是模型估计误差（与名字无关的性质），合并组样本最大。")
    w("")
    w("| σ | μ | 组 | 分段 | 候选（占全部） | 有效样本 | 季度块 | 预测均值 | 实现均值 | 未截断 δ（CI） | δ | 未截断 δ·戳等权（CI） |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for mu in MUS:
            for g in GROUPS:
                for per in PERIODS:
                    r = DT[(DT.sigma == s) & (DT.mu == mu) & (DT.group == g) & (DT.period == per)]
                    if r.empty:
                        continue
                    r = r.iloc[0]
                    w(f"| {SIGMA_SHORT[s]} | {'μ1' if mu == 'mu1' else 'ĝ'} | {GROUP_SHORT[g]} | {PERIOD_LABEL[per]} | {r.n_cand}"
                      f"（{pct(r.share_of_candidates, 1, False)}） | {r.n_eff} | {r.n_quarters} | {pct(r.mean_pred)} | {pct(r.mean_real)} | "
                      f"{pct(r.delta_raw)} {cim(r, 'delta_raw')} | {pct(r.delta, 2, False)} | "
                      f"{pct(r.delta_raw_sw)} {cim(r, 'delta_raw_sw')} |")
    w("")
    w("μ1 行是可实现口径的对照（含漂移成分），不用于 δ。戳等权 = 每个有合格候选的戳权重 1，戳内合格候选均分。")
    w("")
    w("“E[X] > 0”信号的实现（pos = 模型判定划算，nonpos = 不划算；全期、剔除 2025–26、仅 2025–26；完整分段见 `signal_quality.csv`）：")
    w("")
    w("| σ | μ | 组 | 分段 | 信号 | 候选（占比） | 每戳候选 | 预测均值 | 实现均值（CI） | 实现·戳等权（CI） | 预测 − 实现（CI） | 其中漂移（CI） |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in SIG[SIG.period.isin(["all", "ex2526", "P3"])].iterrows():
        w(f"| {SIGMA_SHORT[r.sigma]} | {'μ1' if r.mu == 'mu1' else 'ĝ'} | {GROUP_SHORT[r.group]} | {PERIOD_LABEL[r.period]} | {r.signal} | "
          f"{r.n_cand}（{pct(r.share, 1, False)}） | {num(r.cand_per_stamp, 1)} | {pct(r.mean_pred)} | "
          f"{pct(r.mean_real)} {cim(r, 'mean_real')} | {pct(r.mean_real_sw)} {cim(r, 'mean_real_sw')} | "
          f"{pct(r.gap)} {cim(r, 'gap')} | {pct(r.drift_part)} {cim(r, 'drift_part')} |")
    w("")

    # ---------------- 7 φ
    w("## 7. φ：被行权次数的离散因子（(f)，§12）")
    w("")
    w("φ = Var_q(A_q − ΣP_q) / mean_q ΣP(1 − P)_q，q 为日历季度，A_q 为该季度决策的合约中实际被行权的张数，P 为模型给出的 P(被行权)。"
      "交易 = 非重叠序列（§12 的检验对象是实际卖出的合约，不是全部候选：同一戳的候选共享 S_e，会人为放大离散）；"
      "10 个相位各算一次后平均。φ 下限 1。z = (A − ΣP)/√(φ·ΣP(1 − P)) 为回测内的被行权次数检验（相位平均的 A、ΣP）。")
    w("")
    w("| σ | 序列 | P 口径 | 组 | 笔数/相位 | 季度块 | A / ΣP（相位平均） | φ 未截断（CI） | φ | z（未调整） | z（按 φ） |")
    w("|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in PHI.iterrows():
        w(f"| {SIGMA_SHORT[r.sigma]} | {r.strategy} | {'μ1' if r.p_basis == 'mu1' else 'ĝ'} | {GROUP_SHORT[r.group]} | "
          f"{num(r.trades_per_offset, 1)} | {r.n_quarters} | {num(r.A_per_offset, 1)} / {num(r.sumP_per_offset, 1)} | "
          f"{num(r.phi_raw, 2)} {cis(r.phi_raw_lo, r.phi_raw_hi, num, nd=2)} | {num(r.phi, 2)} | {num(r.z_naive, 2, True)} | "
          f"{num(r.z_phi, 2, True)} |")
    w("")
    w(f"主值预先规定为持仓组、M-μ1[σ]、P(被行权 | μ1)：持仓组的名字构成（半导体与存储、彼此相关）最接近实盘组合，跨名字的同涨同跌正是 φ 要吸收的离散。")
    w("")
    w("§12 检验按分段（M-μ1[σ] 序列；z 用全期 φ，分段内季度太少，自估的 φ 只作参考）：")
    w("")
    w("| σ | P 口径 | 组 | 分段 | 笔数/相位 | 季度块 | A / ΣP（相位平均） | z（未调整） | z（按全期 φ） | 分段内自估 φ |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    PZ = ctx["phi_z"]
    for _, r in PZ[PZ.strategy.str.startswith("M-")].iterrows():
        w(f"| {SIGMA_SHORT[r.sigma]} | {'μ1' if r.p_basis == 'mu1' else 'ĝ'} | {GROUP_SHORT[r.group]} | {PERIOD_LABEL[r.period]} | "
          f"{num(r.trades_per_offset, 1)} | {r.n_quarters} | {num(r.A_per_offset, 1)} / {num(r.sumP_per_offset, 1)} | "
          f"{num(r.z_naive, 2, True)} | {num(r.z_phi, 2, True)} | {num(r.phi_raw_within_period, 2)} |")
    w("")

    # ---------------- 8 σ
    w("## 8. 哪个 σ 口径应驱动决策")
    w("")
    w(f"预先规定的判定：合并组、全期、μ = ĝ 下 REL 较低者校准更好，要求配对自助差的 95% CI 不含 0；否则判“无显著差别”，维持 §8 的选定方法（{sel}）。其余指标作辅助。")
    w("")
    w("| 组 | μ | 子集 | 指标 | " + f"{sel} | F1 | 差（{sel} − F1，CI） | 判定 |")
    w("|---|---|---|---|---|---|---|---|")
    cm = CMP[(CMP.period == "all")]
    for _, r in cm.iterrows():
        if r.subset != "all" and not str(r.metric).startswith("pit"):
            continue
        f_ = (lambda v, **k: num(v * 1e4, 2, **k)) if r.metric == "rel" else (num if r.metric in (
            "spearman", "within_spearman", "abs_slope_gap", "abs_within_gap", "pit_sd_z", "pit_sd_z_noclip") else pct)
        unit = "（×10⁴）" if r.metric == "rel" else ""
        fv = (lambda v: pct(v, 2, False)) if str(r.metric).startswith("pit_p_tail") else f_
        w(f"| {GROUP_SHORT[r.group]} | {'μ1' if r.mu == 'mu1' else 'ĝ'} | {SUBSET_LABEL[r.subset]} | {r.metric_label}{unit} | "
          f"{fv(r.sel)} | {fv(r.F1)} | {f_(r.diff_sel_minus_F1)} {cis(r.diff_sel_minus_F1_lo, r.diff_sel_minus_F1_hi, f_)} | {r.verdict} |")
    w("")
    w("PIT 行（μ = ĝ，U-δ0.20 序列）是对称量本身的配对差，不是“与目标的距离”：差 < 0 表示选定口径的实现落在模型两尾的频率更低、"
      "Φ⁻¹(u) 更集中，即选定口径给出的分布比 F1 宽；判定只说哪个更宽，哪个更接近目标看第 3、4 节各自相对目标的 CI。")
    w("")
    w(ctx["pit_pair_txt"])
    w("")
    w(ctx["verdict_sigma_detail"])
    w("")

    # ---------------- 9 分段
    w("## 9. 分段（§13.0.1）")
    w("")
    w("| σ | μ | 组 | 分段 | 候选 | 有效样本 | 季度块 | 偏差（CI） | Spearman（CI） | 戳内 Spearman | 斜率 |")
    w("|---|---|---|---|---|---|---|---|---|---|---|")
    for s in SIGMAS:
        for mu in MUS:
            for g in GROUPS:
                for per in PERIODS:
                    r = srow(s, mu, g, per)
                    if r is None:
                        continue
                    w(f"| {SIGMA_SHORT[s]} | {'μ1' if mu == 'mu1' else 'ĝ'} | {GROUP_SHORT[g]} | {PERIOD_LABEL[per]} | {r.n_cand} | "
                      f"{r.n_eff} | {r.n_quarters} | {pct(r.bias)} {cis(r.bias_lo, r.bias_hi)} | {num(r.spearman)} "
                      f"{cis(r.spearman_lo, r.spearman_hi, num)} | {num(r.within_spearman)} | {num(r.slope, 2)} |")
    w("")
    if ctx["flips"]:
        w("**全期与“剔除 2025–26”方向相反的偏差**（§13.0.1）：" + "；".join(ctx["flips"]) + "。")
    else:
        w("全期与“剔除 2025–26”的偏差方向在所有 (σ, μ, 组) 上一致（§13.0.1）。")
    w("")

    # ---------------- 10 按虚值程度
    if "mny" in ctx:
        L.extend(moneyness_section(ctx))

    # ---------------- 11 偏离
    w("## 11. 口径选择与偏离（规格未写明或与字面不同之处）")
    w("")
    for x in ctx["deviations"]:
        w(f"- {x}")
    w("")
    w("## 12. 文件")
    w("")
    for k, v in ctx["outputs_sha"].items():
        w(f"- `{k}`（sha256 {v[:12]}…）")
    w("")
    return "\n".join(L)


def moneyness_section(ctx: dict) -> list[str]:
    """第 10 节：按虚值程度的校准。全部数字取自 moneyness.csv、moneyness_favourable.csv、moneyness_picks.csv（同一次运行）。"""
    M, F, PK, s, T = ctx["mny"], ctx["fav"], ctx["picks"], ctx["mny_sigma"], ctx["mny_text"]
    L = []
    w = L.append
    sh = SIGMA_SHORT[s]
    mu_s = {"ghat": "ĝ", "mu1": "μ1"}

    def v_txt(r):
        return str(r.verdict) + ("；样本太薄" if bool(r.thin) else "")

    w("## 10. 按虚值程度的校准：远虚值合约的证据")
    w("")
    w("当前筛选选中的合约被压力预算推到远虚值，而第 2–9 节的样本以平值附近的合约为主，那里的结论不一定适用于选中的合约。"
      "本节把同一面板按行权价的虚值程度重新切开：K/S − 1（决策日收盘价）分 "
      + "、".join(MNY_LABELS) + " 五桶；市场 delta（DoltHub）分 " + "、".join(DLT_LABELS) + " 五桶；"
      f"另在 K/S − 1 ≥ {IVR_MIN_MNY:.0%} 的候选里按市场 IV / σ_P 分 " + "、".join(IVR_LABELS) + " 三桶，"
      "检验“市场比模型贵”的程度是否预示模型的误差。")
    w("")
    w("读法：偏差 = 预测 E[X]/S − 实现 X/S。偏差 > 0 表示模型高估了卖方超额，即低估了 call 的实际赔付（模型把 call 定便宜了）；"
      "偏差 < 0 相反。σ_P 与 J 是否把远虚值定错价只看 μ = ĝ（事后诊断）；μ = μ1_t 是可实现口径，偏差里含漂移成分。"
      f"CI 为季度块自助 {N_BOOT} 次（整块抽戳，与第 2 节同一批抽样），桶内有数据的季度 < {BLOCKS_MIN} 时不报。"
      f"“样本太薄”：不报 CI，或桶内被行权过的 (名字, 到期) 少于 {THIN_MIN_EFF_ASSIGNED} 个，或偏差 CI 的半宽不小于桶内平均权利金 bid/S；两桶之差在任一端桶样本太薄时也记样本太薄。"
      f"CI 后的 † = 蒙特卡洛边缘（端点贴近 0，是否显著随抽样种子变化，不算显著；文字中写作“{MARGINAL}”）。"
      f"表中数字用决策 σ（{sh}）；另一套 σ 见 CSV。")
    w("")
    w("### 10.1 结论")
    w("")
    for k in ("final", "coverage", "pricing", "contrast", "ivr", "ivr_diff", "ivk", "mu1", "favourable", "delta"):
        w(f"- {T[k]}")
    w("")

    # ---- 10.2 选中合约
    w("### 10.2 当前选中的合约与回测覆盖")
    w("")
    if len(PK):
        w("来源：`research/cc14/screen/selection.csv` 与 `candidates_<名字>.csv`（只读）。“回测中至少同样虚值”= 面板里 K/S − 1 不小于该合约的候选。")
        w("")
        w("| 名字 | 合约 | 规则 | K/S − 1 | 桶 | 市场 delta | 市场 IV | σ_P | IV / σ_P | 跨财报 | bid/S | 预测 E[X]/S（μ_base） | 回测中至少同样虚值：合并候选 / (名字, 到期) / 被行权过的 | 持仓组 |")
        w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in PK.itertuples():
            w(f"| {r.ticker} | {r.contract} | {r.rules} | {pct(r.moneyness, 1, False)} | {r.bucket_label} | {num(r.delta, 3)} | "
              f"{pct(r.iv, 1, False)} | {pct(r.sigma_used, 1, False)} | {num(r.iv_over_sigma, 2)} | {'是' if r.cross else '否'} | "
              f"{pct(r.bid_pct, 2, False)} | {pct(r.ex_pct_base, 2)} | {r.bt_n_pooled} / {r.bt_eff_pooled} / {r.bt_eff_assigned_pooled} | "
              f"{r.bt_n_holding} / {r.bt_eff_holding} / {r.bt_eff_assigned_holding} |")
        w("")
    else:
        w("未读到 `research/cc14/screen/selection.csv`，不列选中合约。")
        w("")

    def mtable(dim, mus, subsets=("all",), title_note=""):
        w("| μ | 组 | 分段 | " + ("子集 | " if len(subsets) > 1 else "") + "桶 | 候选 | 有效样本 | 被行权过的 (名字, 到期) | 季度块 | "
          "平均 K/S − 1 | 平均 delta | 权利金 bid/S | IV/σ_P 中位 | 预测 E[X]/S | 实现 X/S（CI） | 偏差（CI） | "
          "预测 P(被行权) / 实际 | 判定 |")
        w("|---|---|---|" + ("---|" if len(subsets) > 1 else "") + "---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for mu in mus:
            for g in GROUPS:
                for per in MNY_PERIODS:
                    for subk in subsets:
                        q = M[(M.sigma == s) & (M.mu == mu) & (M.group == g) & (M.period == per) & (M.subset == subk)
                              & ((M.dim == dim) | ((M.dim == "all") & (dim == "moneyness")))]
                        for _, r in q.iterrows():
                            sub_c = f"{SUBSET_LABEL[subk]} | " if len(subsets) > 1 else ""
                            if r.bucket == "diff":
                                w(f"| {mu_s[mu]} | {GROUP_SHORT[g]} | {PERIOD_LABEL[per]} | {sub_c}{r.bucket_label} | — | — | "
                                  f"{int(r.n_eff_assigned_hi)} / {int(r.n_eff_assigned_lo)}（高桶 / 低桶） | — | — | — | — | — | — | — | "
                                  f"{pct(r.bias)} {cim(r, 'bias')} | — | {v_txt(r)} |")
                                continue
                            w(f"| {mu_s[mu]} | {GROUP_SHORT[g]} | {PERIOD_LABEL[per]} | {sub_c}{r.bucket_label} | {r.n_cand} | {r.n_eff} | "
                              f"{r.n_eff_assigned} | {r.n_quarters} | {pct(r.mny_mean, 1, False)} | {num(r.delta_mean, 2)} | "
                              f"{pct(r.mean_bid_pct, 2, False)} | {num(r.iv_over_sigma_median, 2)} | {pct(r.mean_pred)} | "
                              f"{pct(r.mean_real)} {cim(r, 'mean_real')} | {pct(r.bias)} {cim(r, 'bias')} | "
                              f"{pct(r.mean_p_assign, 1, False)} / {pct(r.assign_rate, 1, False)} | {v_txt(r)} |")
        w("")

    w(f"### 10.3 按 K/S − 1 分桶（{sh}）")
    w("")
    mtable("moneyness", ("ghat", "mu1"))
    w(f"### 10.4 按市场 delta 分桶（{sh}）")
    w("")
    w("市场 delta 由市场 IV 算出。选中合约 delta 与回测里平值附近的合约相近，但虚值程度与 IV/σ_P 完全不同（看“平均 K/S − 1”列），"
      "所以按 delta 匹配不能替代按虚值程度匹配。")
    w("")
    mtable("delta", ("ghat", "mu1"))
    w(f"### 10.5 远虚值（K/S − 1 ≥ {IVR_MIN_MNY:.0%}）内按市场 IV / σ_P 分桶（{sh}，μ = ĝ）")
    w("")
    w(f"市场 IV 含财报方差，σ_P 不含，所以 IV/σ_P 高的桶以跨财报窗口为主；表中另按跨财报 / 不跨财报拆开。“{IVR_DIFF_LABEL}”行"
      "是两桶偏差之差（同一批抽样，配对）：> 0 表示市场比模型贵得越多，模型越高估 E[X]。μ1 版本见 CSV。")
    w("")
    mtable("ivr", ("ghat",), tuple(SUBSETS))

    # ---- 10.6 更划算候选
    thr = F[(F.sigma == s) & (F.selection == "fav_mu1")].threshold
    w(f"### 10.6 “更划算”候选的实现（E[X|μ1]/S > δ = {pct(float(thr.iloc[0]) if len(thr) else np.nan, 2, False)}，{sh}）")
    w("")
    w("“更划算”按 §9.1 的可实现口径（μ1_t 代替 μ_base），δ 为 `delta.json` 中同一 σ 的决策 δ。预测 − 实现 = 漂移成分"
      "（E[X|μ1] − E[X|ĝ]，用 μ1_t 代替事后增长率 ĝ 带来的差）+ 非漂移成分（E[X|ĝ] − 实现，σ_P 与 J 的定价误差）。"
      "† = 蒙特卡洛边缘（见第 2 节），不算显著。")
    w("")
    w("| 组 | 分段 | 桶 | 候选（占该桶） | 有效样本 | 被行权过的 (名字, 到期) | 季度块 | 预测 E[X]/S（μ1） | 实现 X/S（CI） | 预测 − 实现（CI） | 其中漂移（CI） | 其中非漂移（CI） | 戳等权实现（CI） | 样本太薄 |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for g in GROUPS:
        for per in PERIODS:
            for j in (4, 3, "all"):
                q = F[(F.sigma == s) & (F.selection == "fav_mu1") & (F.group == g) & (F.period == per) & (F.bucket == j)]
                if q.empty:
                    continue
                r = q.iloc[0]
                w(f"| {GROUP_SHORT[g]} | {PERIOD_LABEL[per]} | {r.bucket_label} | {r.n_cand}（{pct(r.share_of_bucket, 1, False)}） | "
                  f"{r.n_eff} | {r.n_eff_assigned} | {r.n_quarters} | {pct(r.mean_pred)} | "
                  f"{pct(r.mean_real)} {cim(r, 'mean_real')} | {pct(r.gap)} {cim(r, 'gap')} | "
                  f"{pct(r.drift_part)} {cim(r, 'drift_part')} | {pct(r.non_drift_part)} {cim(r, 'non_drift_part')} | "
                  f"{pct(r.mean_real_sw)} {cim(r, 'mean_real_sw')} | {'是' if r.thin else '否'} |")
    w("")

    # ---- 10.7 δ
    dd_ = F[(F.sigma == s) & (F.selection == "pos_ghat")].delta_decision
    w(f"### 10.7 按虚值程度的 δ（{sh}，决策 δ = {pct(dd_.iloc[0] if len(dd_) else np.nan, 2, False)}，本文不改 δ）")
    w("")
    w("与 §13.4(e) 同一定义，只限该桶：μ = ĝ 下 E[X|ĝ]/S > 0 的候选的 mean(预测 − 实现)，下限 0。截断后的 CI 不含决策 δ 才判“更大 / 更小”。"
      "“与全部桶之差”是该桶未截断 δ 减去同组同分段全部桶的未截断 δ（配对）。")
    w("")
    w("| 组 | 分段 | 桶 | 候选（占该桶） | 被行权过的 (名字, 到期) | 季度块 | 预测 E[X]/S（ĝ） | 实现 X/S | 未截断 δ（CI） | δ（截断后 CI） | 与全部桶之差（CI） | 与决策 δ |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for g in GROUPS:
        for per in MNY_PERIODS:
            for j in list(range(len(MNY_LABELS))) + ["all"]:
                q = F[(F.sigma == s) & (F.selection == "pos_ghat") & (F.group == g) & (F.period == per) & (F.bucket == j)]
                if q.empty:
                    continue
                r = q.iloc[0]
                dif = (f"{pct(r.gap_minus_all)} {cim(r, 'gap_minus_all')}"
                       if j != "all" and np.isfinite(r.gap_minus_all) else "—")
                w(f"| {GROUP_SHORT[g]} | {PERIOD_LABEL[per]} | {r.bucket_label} | {r.n_cand}（{pct(r.share_of_bucket, 1, False)}） | "
                  f"{r.n_eff_assigned}{'（样本太薄）' if bool(r.thin) else ''} | {r.n_quarters} | {pct(r.mean_pred)} | {pct(r.mean_real)} | {pct(r.gap)} {cim(r, 'gap')} | "
                  f"{pct(r.delta_bucket, 2, False)} {cis(r.delta_bucket_lo, r.delta_bucket_hi, pct, nd=2, sign=False)} | {dif} | "
                  f"{r.delta_vs_decision} |")
    w("")
    return L


def deviations(ctx: dict) -> list[str]:
    """第 11 节“口径选择与偏离”。涉及数据的说法（每戳候选数）从 ctx 现算。"""
    dens = ctx["density"]
    return [
    "组：持仓组 = MU INTC LITE FORM WDC MXL ENTG（与 strategies.py 的持仓组相同）；MRVL 样本过短只列出，不进统计；对照组为十四只同业；“合并”为两组之和。",
    "点估计以候选等权为主（首版即如此规定，看到结果后不改主口径），推断按戳（季度整块抽戳，块内全部候选随戳进出）；规格未写点估计的权重。"
    f"候选等权下候选多的戳权重大，而各年每戳候选数不同（合并组 {density_note(dens, 'pooled')}；持仓组 {density_note(dens, 'holding')}；"
    f"逐年见第 1 节），所以偏差、δ 与“更划算”信号的实现另报戳等权（权重 = 1/该戳在所算子集内的候选数，同一批季度块抽样），"
    "两者方向或显著性不同时报告里生成对照句。有数据的季度 < 8 时不报 CI（沿用 §14 与 BACKTEST.md 的规则）。",
    "自助 10000 次（首版 2000 次）；判定另加蒙特卡洛护栏：自助抽样落在参照值另一侧的比例与 2.5% 相差 ≤ 2 个二项标准误时判“边缘（随抽样种子变化）”，"
    "不据此下显著结论；σ 口径配对比较同理（“边缘”视同无显著差别）。σ_P 与 J 的尺度只用对称量判断（两尾之和 P(u>0.90) + P(u<0.10) 对 20%、sd Φ⁻¹(u) 对 1，二者同向显著才判有偏）；"
    "E[X|ĝ] 偏差同时含位置与尺度，只作辅助。首版只看上尾，会把位置偏移误读成尺度偏差，已改。",
    "位置只由 mean Φ⁻¹(u) 判定（CI 不含 0 才判上移或下移）。上一版把“只有一侧尾部显著”也判为位置偏移；"
    "现在 mean 不显著时，只有一侧尾部显著记为“不确定（单侧尾部）”，上下尾反向显著记为“不确定（两尾反向）”，都不下位置结论。",
    f"Φ⁻¹ 前 u 截到 [{Z_CLIP}, {1 - Z_CLIP}]。截断是{Z_CLIP_INTRODUCED}；"
    "因此 mean、sd Φ⁻¹(u) 与 σ 口径的 sd 比较都并列报告不截断的结果（第 4.1 节、第 8 节），判定不同时在要点里写明。",
    "σ 口径之间的 PIT 尺度比较：上一版比较的是各自“与目标的距离”|x − 目标|，这种折叠量在目标附近的自助分布有偏，"
    "会把两套 σ 之间的真实差别压成“无显著差别”，已弃用。现在直接对对称量本身（两尾之和、sd Φ⁻¹(u)，截断与不截断）做配对差"
    "（选定 − F1，同一批季度块抽样），只判“哪个更宽”；哪个更接近目标看各自相对目标的 CI。它不是预先规定的 σ 判据，不改变决策口径。",
    "PIT 位置偏移的来源诊断（规格未要求）：在 ĝ 的同一区间上剔除财报日 d、d+1 重算 ĝ_ex（ghat_event_split.csv），"
    "按 (ĝ_ex − ĝ)·T（跨财报窗口另加 n_events × ln 均值 e^{J 对}）÷ √(σ̂²T + n_events·var) 近似 ĝ 平摊财报日造成的 Φ⁻¹(u) 位移，"
    "忽略 ξ、vfac 与股息，只作方向与量级参考。这是唯一检验过的来源；扣除后的剩余位移来源没有检验，文中只列作假设。",
    "§13.0.1 分段：信号实现、δ 的 μ1 对照与 §12 z 都按全期、P1–P3、剔除 2025–26 计算；要点里每个全期数字旁给出剔除 2025–26 的值，"
    "剔除后不再显著或反向时生成“该结论主要来自 2025–26 段”。分段 z 用全期 φ（分段内季度太少，φ 不单独估计）。",
    "Spearman 的秩在全样本上计算一次，自助时秩固定、只重抽季度块（相当于对秩变换后的 Pearson 相关做块自助），以便用充分统计量计算全部抽样。",
    "另报“戳内 Spearman”（每戳 ≥ 5 个候选，戳等权）和“戳内 E[X] 最高者 − 戳内平均”：用户规则是在同一戳内挑合约，合并排序混入了名字与时期之间的差别。",
    "十分组、五分组都是等频分组（按秩切分），分组边界在点估计上确定，自助时不重切。P(被行权) 用等频五组而非固定概率区间（固定区间的高概率组样本极少）。",
    "σ_P 与 J 的分别判断：σ_P 看 ĝ 下不跨财报合约的偏差，J 看跨财报与不跨财报偏差之差（规格只说“看 ĝ 的结果”）。两子集的合约不同，差值是诊断而非严格分离。",
    "PIT 的非重叠序列 = strategies.py 的 U-δ0.20 回放（决策戳 t ≤ 2026-09-25 − 52 天，相位 0 为主；10 个相位合并作敏感性）；跨拆股的交易不计。",
    "δ：主值取合并组、全期、ĝ（预先规定）；按候选等权；CI 为未截断值的季度块自助 95% 区间，截断后的区间 = max(0, ·)。持仓组、对照组、分段与 μ1 版本只作对照。",
    "φ：规格未说明用哪些合约；本文用 M-μ1[σ] 的非重叠序列（实际会卖出的合约），P = P(被行权 | μ1_t)，季度内被行权张数减 ΣP 的方差（ddof = 1）÷ 季度平均 ΣP(1 − P)，10 个相位取平均；只用有交易的季度。主值取持仓组（预先规定）。",
    "σ 口径判定规则（合并组、全期、ĝ 下 REL 的配对差 CI 不含 0）为本文预先规定；规格只要求回答“哪个口径的信号更可靠”。",
    "实现值 X 用到期收盘 R1 买回口径（与 E[X] 的 variant='close' 一致）；R1-open 不另做校准。",
    "第 10 节（按虚值程度，规格未要求，为回答“选中的远虚值合约是否有回测证据”而加）：K/S − 1 用面板 moneyness 列（决策日收盘价），"
    f"桶边界 {'、'.join(MNY_LABELS)} 按任务说明；市场 delta 桶边界 {'、'.join(DLT_LABELS)} 为本文设定；"
    f"远虚值内 IV/σ_P 桶边界 {'、'.join(IVR_LABELS)} 按选中合约的 IV/σ_P 设定，是在看各桶偏差之前定的，但不是预先注册的。"
    f"分桶左闭右开，先四舍五入到 1e-{BUCKET_ROUND}（避免 1.15 − 1 这类浮点噪声落错桶）。",
    "第 10 节的推断：与第 2 节同一 (组, 分段) 共用同一批季度块抽样，所以桶之间、桶与全部之间的差可以配对；"
    f"是否报 CI 按该桶自己有数据的季度数（< {BLOCKS_MIN} 不报）；某次抽样没抽到该桶的季度时，这次抽样不计（moneyness.csv 的 boot_valid 列为有效比例）。"
    f"“样本太薄”为本文规则：不报 CI，或被行权过的 (名字, 到期) < {THIN_MIN_EFF_ASSIGNED}，或偏差 CI 半宽 ≥ 桶内平均 bid/S。",
    "第 10 节的“更划算”用 E[X|μ1]/S > δ（μ1_t 代替 μ_base，δ 取 delta.json 同一 σ 的决策值）；按虚值程度的 δ 用 §13.4(e) 的定义只限该桶，"
    "截断后的 CI 不含决策 δ 才判不同；δ 与 φ 均不因本节改变。",
    "第 10.2 节读取 `research/cc14/screen/selection.csv` 与 `candidates_<名字>.csv` 作背景（不参与任何校准数字）；"
    "筛选重跑后，本节的选中合约表要重跑本脚本才会更新。IVk 的通过张数读自 `research/cc_overvalued/options/strat_picks.csv`。",
    ]


# ================================================================== 结论文字（全部由数据计算）
def side_of(r, name: str, shift: float = 0.0) -> str:
    """CI 相对参照值的位置，带蒙特卡洛护栏：'>0'、'<0'、'跨0'、'无'，或'边缘'（CI 端点贴近参照值，随抽样种子变化）。"""
    base = ci_side(r[f"{name}_lo"] - shift, r[f"{name}_hi"] - shift)
    if base != "无" and is_mc(r, name):
        return "边缘"
    return base



SC_WORD = {">0": "两尾都偏厚，模型分布偏窄", "<0": "两尾都偏薄，模型分布偏宽", "跨0": "尺度与模型一致",
           "不一致": "两尾之和与 sd Φ⁻¹(u) 的结论不一致，不下尺度结论", "边缘": f"尺度偏离{MARGINAL}", "无": "尺度无法判断"}
LOC_WORD = {"上移": "实现整体偏高（mean Φ⁻¹(u) 显著 > 0，位置上移）",
            "下移": "实现整体偏低（mean Φ⁻¹(u) 显著 < 0，位置下移）",
            "单尾": "不确定（单侧尾部）：只有一侧尾部显著，mean Φ⁻¹(u) 不显著，不下位置结论",
            "反向": "不确定（两尾反向）：上下尾反向显著，但 mean Φ⁻¹(u) 不显著，不下位置结论",
            "边缘": f"mean Φ⁻¹(u) {MARGINAL}，不下位置结论", "无": "位置无显著偏移"}
SHORT_LOC = {"上移": "上移", "下移": "下移", "单尾": "不确定（单侧尾部）", "反向": "不确定（两尾反向）",
             "边缘": "边缘", "无": "无"}
UNSURE_TAG = {"单尾": "单侧尾部", "反向": "两尾反向", "边缘": "均值边缘"}
SC_SHORT = {">0": "偏窄", "<0": "偏宽", "跨0": "一致", "不一致": "不一致", "边缘": "边缘", "无": "无"}


def density_note(dens: pd.DataFrame, g: str) -> str:
    """最后一个决策年份与此前各年合计的每戳候选数及其比值（由 stamp_density 现算，不写死）。"""
    d = dens[dens.group == g]
    last = int(d.year.max())
    prev = d[d.year < last]
    x = float(d[d.year == last].cand_per_stamp.iloc[0])
    y = float(prev.n_cand.sum() / prev.n_stamps.sum())
    return (f"{last} 年每戳 {x:.1f} 个候选，{int(prev.year.min())}–{last - 1} 年合计每戳 {y:.1f} 个，"
            f"前者是后者的 {x / y:.1f} 倍")


def scale_of(p, nc: bool = False) -> str:
    """尺度：两尾之和与 sd Φ⁻¹(u) 同向显著才判尺度偏差；只有一个显著判'不一致'。'>0' = 两尾偏厚（模型偏窄）。
    nc = True 时 sd 用不截断的 Φ⁻¹(u)。"""
    t2, sz = side_of(p, "p_tail2", 0.20), side_of(p, "sd_z_noclip" if nc else "sd_z", 1.0)
    if t2 in (">0", "<0") and sz == t2:
        return t2
    if t2 in (">0", "<0") or sz in (">0", "<0"):
        return "不一致"
    if "边缘" in (t2, sz):
        return "边缘"
    return "无" if t2 == "无" else "跨0"


def loc_of(p, nc: bool = False) -> str:
    """位置只由 mean Φ⁻¹(u) 判定：CI 不含 0 才判'上移'/'下移'。mean 不显著时：只有一侧尾部显著 ⇒ '单尾'，
    上下尾反向显著 ⇒ '反向'（都记为不确定）；两尾同向显著是尺度（归 scale_of），不算位置。"""
    mz = side_of(p, "mean_z_noclip" if nc else "mean_z", 0.0)
    if mz == ">0":
        return "上移"
    if mz == "<0":
        return "下移"
    if mz == "边缘":
        return "边缘"
    up, lo = side_of(p, "p_gt90", 0.10), side_of(p, "p_lt10", 0.10)
    sig = lambda x: x in (">0", "<0")
    if sig(up) and sig(lo):
        return "无" if up == lo else "反向"
    return "单尾" if (sig(up) or sig(lo)) else "无"


def clip_summary(pit: pd.DataFrame) -> tuple[dict, str]:
    """u 截断与不截断的尺度、位置判定（U-δ0.20 相位 0，各组各子集），及判定不同的格。"""
    cells, diff, n_cl, n_inf = {}, [], {}, {}
    for s in SIGMAS:
        for g in GROUPS:
            for sub in SUBSETS:
                r = pit[(pit.sigma == s) & (pit.sequence == "offset0") & (pit.level == "group") & (pit.who == g)
                        & (pit.subset == sub)]
                if r.empty:
                    continue
                p = r.iloc[0]
                c = {"scale": SC_SHORT[scale_of(p)], "scale_nc": SC_SHORT[scale_of(p, True)],
                     "loc": SHORT_LOC[loc_of(p)], "loc_nc": SHORT_LOC[loc_of(p, True)]}
                cells[(s, g, sub)] = c
                if sub == "all" and g == "pooled":
                    n_cl[s], n_inf[s] = int(p.n_clipped), int(p.n_z_infinite)
                    n_all = int(p.n_trades)
                if c["scale"] != c["scale_nc"] or c["loc"] != c["loc_nc"]:
                    diff.append(f"{SIGMA_SHORT[s]}·{GROUP_SHORT[g]}·{SUBSET_LABEL[sub]}（尺度 {c['scale']} → {c['scale_nc']}，"
                                f"位置 {c['loc']} → {c['loc_nc']}）")
    note = (f"合并组全部窗口 {n_all} 笔中，u 落在 [{Z_CLIP}, {1 - Z_CLIP}] 之外被截断的："
            + "、".join(f"{SIGMA_SHORT[s]} {n_cl[s]} 笔" for s in SIGMAS)
            + "；不截断时 Φ⁻¹(u) 为无穷的：" + "、".join(f"{SIGMA_SHORT[s]} {n_inf[s]} 笔" for s in SIGMAS) + "。"
            + ("截断与不截断下尺度或位置判定不同的格：" + "；".join(diff) + "。" if diff else
               "各组各子集的尺度与位置判定在截断与不截断下相同。"))
    return cells, note


def per_note(full_side: str, ex_side: str, full_v: float, ex_v: float, what: str, ex_txt: str) -> str:
    """全期结论与"剔除 2025–26"的对照句（§13.0.1）；ex_txt 为已格式化的剔除后数值。"""
    flip = np.isfinite(ex_v) and np.isfinite(full_v) and np.sign(ex_v) != np.sign(full_v)
    if full_side in (">0", "<0"):
        if flip:
            return f"剔除 2025–26 后{what}方向反转（{ex_txt}），**该结论主要来自 2025–26 段**"
        if ex_side != full_side:
            return f"剔除 2025–26 后{what}不再显著（{ex_txt}），**该结论主要来自 2025–26 段**"
        return f"剔除 2025–26 后{what}仍显著、方向相同（{ex_txt}）"
    if flip:
        return f"剔除 2025–26 后{what}点估计方向相反（{ex_txt}）"
    return f"剔除 2025–26 后{what}为 {ex_txt}"


def sw_note(cand_side: str, sw_side: str, sw_v: float, cand_v: float, what: str, sw_txt: str, dens_txt: str = "") -> str:
    """候选等权与戳等权的对照句；dens_txt 为 density_note 的结果（每戳候选数的年份差别，现算）。"""
    flip = np.isfinite(sw_v) and np.isfinite(cand_v) and np.sign(sw_v) != np.sign(cand_v)
    if cand_side in (">0", "<0") and (flip or sw_side != cand_side):
        return (f"戳等权时{what} {sw_txt}，" + ("方向相反" if flip else "不再显著")
                + "，结论依赖候选等权下候选较多的戳的权重" + (f"（{dens_txt}）" if dens_txt else ""))
    return f"戳等权时{what} {sw_txt}"


def verdicts(ctx: dict) -> dict:
    S, CMP, PIT = ctx["summary"], ctx["compare"], ctx["pit"]
    DR, SG, DT, PZ = ctx["drift"], ctx["signal"], ctx["delta_table"], ctx["phi_z"]
    sel = SIGMA_SHORT["sel"]

    def srow(s, mu, who, per="all", sub="all"):
        r = S[(S.sigma == s) & (S.mu == mu) & (S.level == "group") & (S.who == who) & (S.period == per) & (S.subset == sub)]
        return r.iloc[0]

    def drow(s, who, per="all", sub="all"):
        return DR[(DR.sigma == s) & (DR.level == "group") & (DR.who == who) & (DR.period == per) & (DR.subset == sub)].iloc[0]

    def sgrow(s, mu, who, per="all", sign="pos"):
        r = SG[(SG.sigma == s) & (SG.mu == mu) & (SG.group == who) & (SG.period == per) & (SG.signal == sign)]
        return r.iloc[0] if len(r) else None

    def dtrow(s, mu, who, per="all"):
        return DT[(DT.sigma == s) & (DT.mu == mu) & (DT.group == who) & (DT.period == per)].iloc[0]

    def pci(r, name, **kw):
        tag = f"，{MARGINAL}" if is_mc(r, name) else ""
        return f"{pct(r[name], **kw)}（CI {cis(r[name + '_lo'], r[name + '_hi'], pct, **kw)}{tag}）"

    out = {}
    dn = lambda g: density_note(ctx["density"], g)
    # 排序：以选定 σ、μ1、合并组与持仓组；均值口径（戳内斜率、戳内最高 − 平均、戳间斜率）为判据，秩相关只作参考
    parts, within_ok, between_ok, top_ok = [], {}, {}, {}
    for who in ("pooled", "holding"):
        r = srow("sel", "mu1", who)
        wsd, tm, bsd = side_of(r, "within_slope"), side_of(r, "top_minus_mean"), side_of(r, "between_slope")
        within_ok[who], between_ok[who], top_ok[who] = wsd == ">0", bsd == ">0", tm == ">0"
        d1 = {">0": f"同一戳内 E[X] 较高的合约实现也较高（戳内斜率 {num(r.within_slope, 2)}，CI 在 0 以上）",
              "<0": f"同一戳内 E[X] 的高低与实现**相反**（戳内斜率 {num(r.within_slope, 2)}）",
              "跨0": f"同一戳内 E[X] 的高低与实现无显著关系（戳内斜率 {num(r.within_slope, 2)}，CI 跨 0）",
              "边缘": f"同一戳内 E[X] 与实现的关系{MARGINAL}（戳内斜率 {num(r.within_slope, 2)}）",
              "无": "同一戳内无法判断（不报 CI）"}[wsd]
        d2 = {">0": f"挑 E[X] 最高者比同戳平均多 {pct(r.top_minus_mean)}（显著）",
              "<0": f"挑 E[X] 最高者比同戳平均**少** {pct(-r.top_minus_mean, sign=False)}（显著）",
              "跨0": f"挑 E[X] 最高者与同戳平均无显著差别（{pct(r.top_minus_mean)}）",
              "边缘": f"挑 E[X] 最高者比同戳平均 {pct(r.top_minus_mean)}，{MARGINAL}", "无": "挑最高者的效果无法判断"}[tm]
        d3 = {">0": f"不同戳之间 E[X] 高的戳实现也高（戳间斜率 {num(r.between_slope, 2)}，CI 在 0 以上）",
              "<0": f"不同戳之间 E[X] 高的戳实现反而低（戳间斜率 {num(r.between_slope, 2)}，显著为负）",
              "跨0": f"不同戳之间 E[X] 的高低与实现无显著关系（戳间斜率 {num(r.between_slope, 2)}，CI 跨 0）",
              "边缘": f"不同戳之间 E[X] 与实现的关系{MARGINAL}（戳间斜率 {num(r.between_slope, 2)}）",
              "无": "不同戳之间无法判断"}[bsd]
        parts.append(f"{GROUP_SHORT[who]}：{d1}，{d2}；{d3}")
    if all(within_ok.values()):
        c1 = "(1) 同一戳内挑合约：E[X] 可以用（合并组与持仓组的戳内斜率都显著为正）"
    elif within_ok["pooled"] or top_ok["pooled"]:
        c1 = ("(1) 同一戳内挑合约：只有弱证据。合并组"
              + ("戳内斜率显著为正" if within_ok["pooled"] else "“挑最高者”显著好于同戳平均，但戳内斜率 CI 跨 0")
              + "；持仓组" + ("戳内斜率显著为正" if within_ok["holding"] else
                              ("“挑最高者”显著好于同戳平均" if top_ok["holding"] else "两项都不显著")))
    else:
        c1 = "(1) 同一戳内挑合约：没有得到显著支持（戳内斜率与“挑最高者”两项都不显著）"
    c2 = ("(2) 判断这一戳卖不卖：E[X|μ1] 的高低有实现值支持（戳间斜率显著为正）" if all(between_ok.values()) else
          "(2) 判断这一戳卖不卖：**不能**依赖 E[X|μ1] 的高低（戳间斜率不显著为正，跨戳的排序没有得到实现值支持）")
    out["verdict_rank"] = (f"**E[X] 是否把合约排对（{sel}，μ1，全期）**：" + "；".join(parts) + "。结论：" + c1 + "；" + c2
                           + "。水平是否可信见下一条。")
    out["within_ok"], out["between_ok"] = within_ok, between_ok
    rs = ctx["rho_split"]
    out["spearman_note"] = (
        f"秩相关为何为负：同一戳的候选共用同一个到期价。{SIGMA_SHORT['sel']}、μ1、合并组中，{pct(rs['share_none'], 1, False)} 的戳（≥ 5 个候选）"
        f"没有任何候选被行权，这些戳的戳内 Spearman 平均 {num(rs['rho_none'])}（行权价越低、权利金越高，实现越好）；"
        f"有候选被行权的戳平均 {num(rs['rho_some'])}。E[X] 是期望值，低行权价在少数大涨路径上的大额赔付拉低了它的期望；"
        "在单一路径上，多数结果是“没涨过行权价”，秩相关因此被多数结果主导。判断 E[X] 的排序对不对应看均值口径（戳内斜率、戳内最高 − 平均），秩相关只作参考。")

    # ---------- "E[X|μ1] > 0" 信号的实现（可实现口径），全期 / 剔除 2025–26 / 仅 2025–26，候选等权与戳等权
    sparts = []
    for who in ("pooled", "holding"):
        q, qx, q3 = sgrow("sel", "mu1", who), sgrow("sel", "mu1", who, "ex2526"), sgrow("sel", "mu1", who, "P3")
        t = (f"{GROUP_SHORT[who]}全期 {q.n_cand} 个候选（{pct(q.share, 1, False)}），预测均值 {pct(q.mean_pred)}、实现均值 "
             f"{pci(q, 'mean_real')}，戳等权实现 {pci(q, 'mean_real_sw')}")
        if qx is not None:
            t += f"；剔除 2025–26：{qx.n_cand} 个候选，实现 {pci(qx, 'mean_real')}，戳等权 {pci(qx, 'mean_real_sw')}"
        if q3 is not None:
            t += f"；仅 2025–26：{q3.n_cand} 个候选（占全期 {pct(q3.n_cand / q.n_cand, 0, False)}），实现 {pct(q3.mean_real)}"
            t += "" if np.isfinite(q3.mean_real_lo) else f"（季度块 < {BLOCKS_MIN}，不报 CI）"
        sparts.append(t)
    qh, qhx = sgrow("sel", "mu1", "holding"), sgrow("sel", "mu1", "holding", "ex2526")
    sd_real, sdx_real = side_of(qh, "mean_real"), side_of(qhx, "mean_real")
    concl = ("持仓组被判定划算的合约全期平均跑输持有" if qh.mean_real < 0 else "持仓组被判定划算的合约全期平均跑赢持有") \
        + {">0": "，CI 不含 0", "<0": "，CI 不含 0", "跨0": "，但 CI 含 0", "边缘": f"，CI 是否含 0 {MARGINAL}",
           "无": ""}[sd_real]
    concl += "；" + per_note(sd_real, sdx_real, qh.mean_real, qhx.mean_real, "实现均值",
                            f"{pct(qhx.mean_real)}，CI {cis(qhx.mean_real_lo, qhx.mean_real_hi)}")
    concl += "；" + sw_note(sd_real, side_of(qh, "mean_real_sw"), qh.mean_real_sw, qh.mean_real, "全期实现均值",
                           f"{pct(qh.mean_real_sw)}（CI {cis(qh.mean_real_sw_lo, qh.mean_real_sw_hi)}）", dn("holding")) + "。"
    main_drift = abs(qh.drift_part) > abs(qh.non_drift_part)
    gap_txt = (f"持仓组预测与实现之差全期 {pci(qh, 'gap')}，其中漂移成分（E[X|μ1] − E[X|ĝ]）{pci(qh, 'drift_part')}，"
               f"其余（E[X|ĝ] − 实现，σ_P、J 与抽样）{pci(qh, 'non_drift_part')}"
               + ("：主要是漂移" if main_drift else "：漂移不是主要部分"))
    gap_txt += ("；剔除 2025–26 后差 " + pci(qhx, "gap") + "，漂移成分 " + pci(qhx, "drift_part") + "（"
                + per_note(side_of(qh, "gap"), side_of(qhx, "gap"), qh.gap, qhx.gap, "预测与实现之差", pct(qhx.gap))
                + "；" + per_note(side_of(qh, "drift_part"), side_of(qhx, "drift_part"), qh.drift_part, qhx.drift_part,
                                  "漂移成分", pct(qhx.drift_part)) + "）")
    q3h = sgrow("sel", "mu1", "holding", "P3")
    if q3h is not None:
        gap_txt += f"；仅 2025–26 漂移成分 {pct(q3h.drift_part)}"
    gap_txt += "；" + sw_note(side_of(qh, "gap"), side_of(qh, "gap_sw"), qh.gap_sw, qh.gap, "全期差",
                             f"{pct(qh.gap_sw)}（漂移 {pct(qh.drift_part_sw)}）", dn("holding")) + "。"
    out["verdict_signal"] = (f"**“更划算”信号的实现（{sel}，E[X|μ1]/S > 0）**：" + "；".join(sparts) + "。" + concl + gap_txt)

    # ---------- 水平：μ1 与 ĝ 下偏差，全期 vs 剔除 2025–26，候选等权 vs 戳等权
    lparts = []
    for who in ("pooled", "holding"):
        r1, rx = srow("sel", "mu1", who), srow("sel", "mu1", who, "ex2526")
        rg, rgx = srow("sel", "ghat", who), srow("sel", "ghat", who, "ex2526")
        dr, drx = drow("sel", who), drow("sel", who, "ex2526")
        b_side = side_of(r1, "bias")
        lparts.append(
            f"{GROUP_SHORT[who]}：μ1 下预测均值 {pct(r1.mean_pred)}、实现 {pct(r1.mean_real)}，偏差 {pci(r1, 'bias')}"
            f"；{per_note(b_side, side_of(rx, 'bias'), r1.bias, rx.bias, '偏差', pct(rx.bias) + '，CI ' + cis(rx.bias_lo, rx.bias_hi))}；"
            f"{sw_note(b_side, side_of(r1, 'bias_sw'), r1.bias_sw, r1.bias, '全期偏差', pct(r1.bias_sw) + '（CI ' + cis(r1.bias_sw_lo, r1.bias_sw_hi) + '）', dn(who))}；"
            f"漂移成分 {pct(dr.drift_component)}（CI {cis(dr.drift_component_lo, dr.drift_component_hi)}；剔除 2025–26 后 "
            f"{pct(drx.drift_component)}，CI {cis(drx.drift_component_lo, drx.drift_component_hi)}）；"
            f"扣除漂移后（ĝ）偏差 {pci(rg, 'bias')}，剔除 2025–26 后 {pct(rgx.bias)}（CI {cis(rgx.bias_lo, rgx.bias_hi)}），"
            f"戳等权 {pct(rg.bias_sw)}（CI {cis(rg.bias_sw_lo, rg.bias_sw_hi)}）")
    r1p = srow("sel", "mu1", "pooled")
    out["verdict_level"] = (f"**E[X] 的水平（{sel}；偏差 > 0 即模型高估了卖方超额）**：" + "；".join(lparts) + "。"
                            + ("可实现口径下全期偏差为正" if r1p.bias > 0 else "可实现口径下全期偏差为负")
                            + "，扣除漂移（ĝ）后偏差是否为 0 见 ĝ 行。")

    # ---------- σ_P 与 J：尺度用对称量（两尾之和、sd Φ⁻¹(u)）；位置只由 mean Φ⁻¹(u) 判定
    def prow_(s, who, sub):
        return PIT[(PIT.sigma == s) & (PIT.sequence == "offset0") & (PIT.level == "group") & (PIT.who == who)
                   & (PIT.subset == sub)].iloc[0]

    def pp(r, name, ref, nd=1):
        tag = f"，{MARGINAL}" if is_mc(r, name) else ""
        return f"{pct(r[name], nd, False)}（CI {cis(r[name + '_lo'], r[name + '_hi'], pct, nd=nd, sign=False)}{tag}，目标 {pct(ref, 0, False)}）"

    def pz(r, name, ref):
        sg = not name.startswith("sd_z")
        tag = f"，{MARGINAL}" if is_mc(r, name) else ""
        return f"{num(r[name], 3, sg)}（CI {cis(r[name + '_lo'], r[name + '_hi'], num, nd=3, sign=sg)}{tag}，目标 {num(ref, 0)}）"

    sp_parts, j_parts, scale_off, loc_cells, unsure_cells, bias_sig = [], [], [], [], [], []
    unsure_cross = []
    for s in SIGMAS:
        for who in ("pooled", "holding"):
            lab = f"{SIGMA_SHORT[s]}·{GROUP_SHORT[who]}"
            r = srow(s, "ghat", who, sub="nocross")
            pn, pc = prow_(s, who, "nocross"), prow_(s, who, "cross")
            sc, ln_, lc = scale_of(pn), loc_of(pn), loc_of(pc)
            if sc in (">0", "<0"):
                scale_off.append(f"{lab}（{SC_WORD[sc]}）")
            for tag_, lv in (("不跨财报", ln_), ("跨财报", lc)):
                if lv in ("上移", "下移"):
                    loc_cells.append(f"{lab}·{tag_}（{SHORT_LOC[lv]}）")
                elif lv != "无":
                    unsure_cells.append(f"{lab}·{tag_}（{UNSURE_TAG[lv]}）")
                    if tag_ == "跨财报":
                        unsure_cross.append(lab)
            side = side_of(r, "bias")
            if side in (">0", "<0"):
                bias_sig.append(lab)
            ld_ = ctx["loc_diff"][(s, who)]
            sp_parts.append(
                f"{lab}（不跨财报 {pn.n_trades} 笔）：两尾之和 P(u>0.90) + P(u<0.10) = {pp(pn, 'p_tail2', 0.20)}，"
                f"sd Φ⁻¹(u) = {pz(pn, 'sd_z', 1.0)} → {SC_WORD[sc]}；位置：mean Φ⁻¹(u) = {pz(pn, 'mean_z', 0.0)}"
                f"（上尾 P(u>0.90) = {pp(pn, 'p_gt90', 0.10)}，下尾 P(u<0.10) = {pp(pn, 'p_lt10', 0.10)}）→ {LOC_WORD[ln_]}；"
                f"跨财报窗口 mean Φ⁻¹(u) = {pz(pc, 'mean_z', 0.0)} → {LOC_WORD[lc]}；"
                f"跨 − 不跨之差 {num(ld_['diff'], 3, True)}（CI {cis(ld_['diff_lo'], ld_['diff_hi'], num, nd=3, sign=True)}"
                f"{'，' + MARGINAL if is_mc(ld_, 'diff') else ''}）；"
                f"ĝ 平摊财报日可解释的位移（近似）不跨 {num(pn.mean_z_alloc, 3, True)}、跨 {num(pc.mean_z_alloc, 3, True)}"
                f"；E[X|ĝ] 偏差 {pct(r.bias)}（CI {cis(r.bias_lo, r.bias_hi)}）")
            # J：跨财报窗口的两尾与位置，外加跨 − 不跨的偏差差
            jd = ctx["J_diff"][(s, who)]
            jside = side_of(jd, "diff")
            jw = {">0": "跨财报合约的实际赔付额外大于模型", "<0": "跨财报合约的实际赔付额外小于模型",
                  "跨0": "偏差差不显著", "边缘": f"偏差差{MARGINAL}", "无": "无法判断"}[jside]
            rc = srow(s, "ghat", who, sub="cross")
            j_parts.append(
                f"{lab}（跨财报 {pc.n_trades} 笔）：两尾之和 {pp(pc, 'p_tail2', 0.20)}，sd Φ⁻¹(u) = {pz(pc, 'sd_z', 1.0)} → "
                f"{SC_WORD[scale_of(pc)]}；mean Φ⁻¹(u) = {pz(pc, 'mean_z', 0.0)}（上尾 {pp(pc, 'p_gt90', 0.10)}，"
                f"下尾 {pp(pc, 'p_lt10', 0.10)}）→ {LOC_WORD[lc]}；E[X|ĝ] 偏差 {pct(rc.bias)}，比不跨财报多 {pct(jd['diff'])}"
                f"（CI {cis(jd['diff_lo'], jd['diff_hi'])}）→ {jw}")
    j_scale = [f"{SIGMA_SHORT[s]}·{GROUP_SHORT[w_]}" for s in SIGMAS for w_ in ("pooled", "holding")
               if scale_of(prow_(s, w_, "cross")) in (">0", "<0")]
    # 跨 − 不跨的 mean Φ⁻¹(u) 之差（配对 CI）：单个窗口类别内不显著时，两类之差仍可能显著
    diff_sig = [f"{SIGMA_SHORT[s]}·{GROUP_SHORT[w_]}（{num(ctx['loc_diff'][(s, w_)]['diff'], 3, True)}）"
                for s in SIGMAS for w_ in ("pooled", "holding")
                if side_of(ctx["loc_diff"][(s, w_)], "diff") in (">0", "<0")]
    pn0, pc0 = prow_("sel", "pooled", "nocross"), prow_("sel", "pooled", "cross")
    ld = ctx["loc_diff"][("sel", "pooled")]

    def explain(alloc, meas):
        if not (np.isfinite(alloc) and np.isfinite(meas)) or meas == 0:
            return "无法判断"
        share = alloc / meas
        if share >= 0.5:
            return f"能解释大部分（{pct(share, 0, False)}）"
        if share > 0.1:
            return f"只解释一小部分（{pct(share, 0, False)}）"
        return "几乎不能解释（方向相反或接近 0）"
    alloc_d = pc0.mean_z_alloc - pn0.mean_z_alloc
    alloc_txt = (f"以 {sel}·合并组为例（跨 − 不跨之差 {num(ld['diff'], 3, True)}"
                 f"，CI {cis(ld['diff_lo'], ld['diff_hi'], num, nd=3, sign=True)}{'，' + MARGINAL if is_mc(ld, 'diff') else ''}），"
                 "检验过的一个来源是 ĝ 的定义：ĝ 取自同一分段全部交易日（含财报日 d、d+1，panel.ghat_table），"
                 "模型在 μ = ĝ 下把财报日的平均收益均摊到每个窗口（跳空 J 已去均值）。按剔除财报日重算的 ĝ_ex 近似，"
                 f"这一来源造成的位移为不跨 {num(pn0.mean_z_alloc, 3, True)}、跨 {num(pc0.mean_z_alloc, 3, True)}，"
                 f"对跨 − 不跨之差贡献 {num(alloc_d, 3, True)}（{explain(alloc_d, ld['diff'])}）；"
                 f"扣除后跨 − 不跨之差 {num(ld['resid_diff'], 3, True)}"
                 f"（CI {cis(ld['resid_diff_lo'], ld['resid_diff_hi'], num, nd=3, sign=True)}"
                 f"{'，' + MARGINAL if is_mc(ld, 'resid_diff') else ''}"
                 f"{'，仍显著' if side_of(ld, 'resid_diff') in ('>0', '<0') else '，不显著'}）。"
                 "剩余部分的来源本文**没有检验**；可能的来源只是假设：所抽窗口内的漂移偏离分段平均（ĝ 只对齐分段平均），"
                 "序列窗口内财报跳空的平均方向与分段整体不同，以及抽样误差")
    loc_txt = ("位置只看 mean Φ⁻¹(u)（CI 不含 0 才判偏移）。"
               + ("mean Φ⁻¹(u) 显著偏离 0 的格：" + "、".join(loc_cells) + "。" if loc_cells else
                  "不跨财报与跨财报窗口分开看，各格 mean Φ⁻¹(u) 的 CI 都含 0，单看任一类窗口都没有显著的位置偏移。")
               + ("不确定的格：" + "、".join(unsure_cells) + "；这些格只有尾部偏离、均值不显著，"
                  "单侧尾部偏离既不是尺度证据（两尾之和与 sd 未同向显著），也不足以确认位置偏移。" if unsure_cells else "")
               + ("跨财报与不跨财报窗口的 mean Φ⁻¹(u) 之差（配对）显著的格：" + "、".join(diff_sig) + "。" if diff_sig else
                  "跨财报与不跨财报窗口的 mean Φ⁻¹(u) 之差在各格都不显著。")
               + alloc_txt + "。")
    # σ 口径之间的尺度比较：F5 − F1 的配对差（对称量本身）
    def cmp_row(g, sub, m):
        r = CMP[(CMP.group == g) & (CMP.period == "all") & (CMP.subset == sub) & (CMP.metric == f"pit_{m}")]
        return r.iloc[0] if len(r) else None
    wider, narrower = f"{sel} 更宽", f"{sel} 更窄"
    both, one, pair_parts = [], [], []
    for g in ("pooled", "holding", "control"):
        for sub in SUBSETS:
            t2, sd_ = cmp_row(g, sub, "p_tail2"), cmp_row(g, sub, "sd_z")
            if t2 is None or sd_ is None:
                continue
            cell = f"{GROUP_SHORT[g]}·{SUBSET_LABEL[sub]}"
            sig_v = [v for v in (t2.verdict, sd_.verdict) if v in (wider, narrower)]
            if len(sig_v) == 2 and sig_v[0] == sig_v[1]:
                both.append(f"{cell}（{sig_v[0]}）")
            elif sig_v:
                one.append(f"{cell}（{'两尾之和' if t2.verdict in (wider, narrower) else 'sd Φ⁻¹(u)'} {sig_v[0]}）")
    for g in ("pooled", "holding"):
        t2, sd_, sdn = (cmp_row(g, "all", m) for m in ("p_tail2", "sd_z", "sd_z_noclip"))
        pair_parts.append(
            f"{GROUP_SHORT[g]}·全部窗口：两尾之和 {sel} {pct(t2.sel, 1, False)}、F1 {pct(t2.F1, 1, False)}，差 {pct(t2.diff_sel_minus_F1, 1)}"
            f"（CI {cis(t2.diff_sel_minus_F1_lo, t2.diff_sel_minus_F1_hi, pct, nd=1)}）→ {t2.verdict}；"
            f"sd Φ⁻¹(u) {num(sd_.sel)}、{num(sd_.F1)}，差 {num(sd_.diff_sel_minus_F1, 3, True)}"
            f"（CI {cis(sd_.diff_sel_minus_F1_lo, sd_.diff_sel_minus_F1_hi, num, nd=3, sign=True)}）→ {sd_.verdict}；"
            f"不截断的 sd 差 {num(sdn.diff_sel_minus_F1, 3, True)}"
            f"（CI {cis(sdn.diff_sel_minus_F1_lo, sdn.diff_sel_minus_F1_hi, num, nd=3, sign=True)}）→ {sdn.verdict}")
    tgt_parts = []
    for s in SIGMAS:
        pa = prow_(s, "pooled", "all")
        tgt_parts.append(f"{SIGMA_SHORT[s]} 两尾之和 {pp(pa, 'p_tail2', 0.20)}、sd Φ⁻¹(u) = {pz(pa, 'sd_z', 1.0)} → {SC_WORD[scale_of(pa)]}")
    pair_txt = ("σ 口径之间的尺度比较（对称量本身的配对差，选定 − F1，同一批季度块抽样；差 < 0 即选定口径的分布更宽）："
                + "；".join(pair_parts) + "。"
                + ("两尾之和与 sd Φ⁻¹(u) 同向显著的格：" + "、".join(both) + "。" if both else
                   "没有两尾之和与 sd Φ⁻¹(u) 同向显著的格。")
                + ("只有一项显著的格：" + "、".join(one) + "。" if one else "")
                + "各自相对目标（合并组、全部窗口）：" + "；".join(tgt_parts) + "。")
    out["pit_pair_txt"] = pair_txt
    summ = ("尺度只用对称量判断：两尾之和 P(u>0.90) + P(u<0.10)（目标 20%）与 sd Φ⁻¹(u)（目标 1）同向显著才判 σ_P 有偏。"
            + ("σ_P 尺度显著偏离的格：" + "、".join(scale_off) + "。" if scale_off else
               "不跨财报窗口各格 σ_P 的尺度都没有得到两项同向显著的证据，**相对目标不能说 σ_P 偏高或偏低**。")
            + "两套 σ 直接比较（合并组、不跨财报，选定 − F1 的配对差）：" + "；".join(
                f"{lbl} {pct(r_.diff_sel_minus_F1, 1) if m == 'p_tail2' else num(r_.diff_sel_minus_F1, 3, True)}"
                f"（CI {cis(r_.diff_sel_minus_F1_lo, r_.diff_sel_minus_F1_hi, pct, nd=1) if m == 'p_tail2' else cis(r_.diff_sel_minus_F1_lo, r_.diff_sel_minus_F1_hi, num, nd=3, sign=True)}）→ {r_.verdict}"
                for m, lbl in (("p_tail2", "两尾之和差"), ("sd_z", "sd Φ⁻¹(u) 差"), ("sd_z_noclip", "不截断 sd 差"))
                for r_ in [cmp_row("pooled", "nocross", m)]) + "（详见第 8 节）。"
            + loc_txt
            + ("E[X|ĝ] 偏差显著的格：" + "、".join(bias_sig) + "（偏差同时含位置与尺度，只作辅助）。" if bias_sig else
               "E[X|ĝ] 偏差在各格都不显著。"))
    # 全部窗口（不跨 + 跨）的尺度：σ_P 与 J 合在一起，只作补充
    all_parts = []
    for s in SIGMAS:
        for who in ("pooled", "holding"):
            pa = prow_(s, who, "all")
            sca = scale_of(pa)
            if sca != "跨0":
                all_parts.append(f"{SIGMA_SHORT[s]}·{GROUP_SHORT[who]} 两尾之和 {pp(pa, 'p_tail2', 0.20)}、sd Φ⁻¹(u) = "
                                 f"{pz(pa, 'sd_z', 1.0)} → {SC_WORD[sca]}")
    summ += ("全部窗口合在一起（含跨财报）：" + ("；".join(all_parts) if all_parts else "各格尺度都与模型一致")
             + "（见第 4 节）。σ 口径之间的尺度比较见“哪个 σ 口径应驱动决策”一条与第 8 节。截断敏感性（第 4.1 节）："
             + ctx["clip_note"])
    out["verdict_sigmaP"] = "**σ_P 是否有偏（μ = ĝ，不跨财报）**：" + summ + "逐格：" + "；".join(sp_parts) + "。"
    out["verdict_J"] = ("**J 是否有偏（μ = ĝ，跨财报）**：尺度同样看两尾之和与 sd Φ⁻¹(u)，位置只看 mean Φ⁻¹(u)。"
                        + ("跨财报窗口尺度显著偏离的格：" + "、".join(j_scale) + "。" if j_scale else
                           "跨财报窗口各格都没有两项同向显著的尺度偏离，J 没有尺度偏差的证据"
                           + ("；跨财报窗口的尾部偏离（" + "、".join(unsure_cross) + "）记为不确定，见上条。"
                              if unsure_cross else "。"))
                        + "逐格：" + "；".join(j_parts) + "。")
    out["sigmaP_scale_off"], out["J_scale_off"], out["pit_location_cells"] = scale_off, j_scale, loc_cells
    out["pit_unsure_cells"] = unsure_cells

    # ---------- §12 被行权次数检验：全期 / 剔除 2025–26 / 仅 2025–26
    def zrow(pk, per):
        r = PZ[(PZ.sigma == "sel") & (PZ.strategy == PHI_STRATEGY["sel"]["name"]) & (PZ.group == PHI_PRIMARY)
               & (PZ.p_basis == pk) & (PZ.period == per)]
        return r.iloc[0] if len(r) else None
    z1, zg, z1x, z13 = zrow("mu1", "all"), zrow("ghat", "all"), zrow("mu1", "ex2526"), zrow("mu1", "P3")
    ztxt = (f"**§12 被行权次数检验在回测中的表现（{sel}，持仓组 M-μ1 序列，相位平均，φ = {num(z1.phi_full_period, 2)}）**："
            f"全期实际被行权 {num(z1.A_per_offset, 1)} 张，模型（μ1）预期 {num(z1.sumP_per_offset, 1)} 张，z = {num(z1.z_phi, 2, True)}"
            + ("，超过 1.96，按 §12 会触发“重新校准 σ_P 或 J”" if abs(z1.z_phi) > 1.96 else "，未超过 1.96"))
    if z1x is not None:
        ztxt += (f"；剔除 2025–26：{num(z1x.A_per_offset, 1)} 张 vs 预期 {num(z1x.sumP_per_offset, 1)} 张，z = {num(z1x.z_phi, 2, True)}"
                 + ("，也超过 1.96" if abs(z1x.z_phi) > 1.96 else "，未超过 1.96"))
    if z13 is not None:
        ztxt += f"；仅 2025–26：{num(z13.A_per_offset, 1)} 张 vs {num(z13.sumP_per_offset, 1)} 张，z = {num(z13.z_phi, 2, True)}"
    if z1x is not None and abs(z1.z_phi) > 1.96 and abs(z1x.z_phi) <= 1.96:
        ztxt += "，**触发主要来自 2025–26 段**"
    ztxt += f"；全期换成 ĝ 后预期 {num(zg.sumP_per_offset, 1)} 张，z = {num(zg.z_phi, 2, True)}。"
    if abs(z1.z_phi) > 1.96 and abs(zg.z_phi) <= 1.96:
        ztxt += "两者的差说明超额行权来自漂移而非 σ_P/J，§12 的触发规则应先区分漂移。"
    out["verdict_zphi"] = ztxt

    # ---------- δ 的 μ1 对照：全期 / 剔除 2025–26，候选等权与戳等权
    cparts = []
    for who in ("pooled", "holding"):
        dm, dx = dtrow("sel", "mu1", who), dtrow("sel", "mu1", who, "ex2526")
        cs = ci_side(dm.delta_raw_lo, dm.delta_raw_hi)
        cparts.append(f"{GROUP_SHORT[who]}全期 {pct(dm.delta_raw)}（CI {cis(dm.delta_raw_lo, dm.delta_raw_hi)}，戳等权 "
                      f"{pct(dm.delta_raw_sw)}，CI {cis(dm.delta_raw_sw_lo, dm.delta_raw_sw_hi)}）；"
                      + per_note(cs, ci_side(dx.delta_raw_lo, dx.delta_raw_hi), dm.delta_raw, dx.delta_raw, "",
                                 f"{pct(dx.delta_raw)}，CI {cis(dx.delta_raw_lo, dx.delta_raw_hi)}"))
    dh, dhx = dtrow("sel", "mu1", "holding"), dtrow("sel", "mu1", "holding", "ex2526")
    robust = ci_side(dhx.delta_raw_lo, dhx.delta_raw_hi) == ">0"
    out["delta_caveat"] = ("注意：δ 按规格只修正 ĝ 下的高估。可实现口径下（μ1）同一算法的高估：" + "；".join(cparts) + "。"
                           "这部分主要是漂移成分，δ 不覆盖；"
                           + ("§9.1 的“更划算”门槛若只加 δ，在全期和剔除 2025–26 后都会放行平均亏损的合约。" if robust else
                              "全期看，§9.1 的“更划算”门槛若只加 δ 会放行平均亏损的合约，但剔除 2025–26 后这一高估不显著，"
                              "即系统性放行主要发生在 2025–26 的大涨段。"))
    out["_ex2526_signal_driven"] = {"signal": sdx_real != sd_real, "delta_mu1": not robust,
                                    "z_phi": bool(z1x is not None and abs(z1.z_phi) > 1.96 and abs(z1x.z_phi) <= 1.96)}

    # σ 口径
    key = CMP[(CMP.group == "pooled") & (CMP.period == "all") & (CMP.mu == "ghat") & (CMP.subset == "all")
              & (CMP.metric == "rel")].iloc[0]
    aux = CMP[(CMP.group == "pooled") & (CMP.period == "all")]
    wins = aux[aux.verdict.isin([SIGMA_SHORT["sel"], "F1"])]
    win_txt = "；".join(f"{'μ1' if r.mu == 'mu1' else 'ĝ'}·{SUBSET_LABEL[r.subset]} {r.metric_label} → {r.verdict}"
                        for _, r in wins.iterrows()) or "无"
    marg = aux[aux.verdict == MARGINAL]
    if len(marg):
        win_txt += "；" + MARGINAL + "（不计入）：" + "；".join(
            f"{'μ1' if r.mu == 'mu1' else 'ĝ'}·{SUBSET_LABEL[r.subset]} {r.metric_label}" for _, r in marg.iterrows())
    if key.verdict not in (SIGMA_SHORT["sel"], "F1"):
        choice = SIGMA_SHORT["sel"]
        why = (f"主判据{'无显著差别' if key.verdict == '无显著差别' else key.verdict}，按预先规定维持 §8 的选定方法 {choice}")
    else:
        choice = key.verdict
        why = f"主判据显著偏向 {choice}"
    out["sigma_choice"] = choice
    out["sigma_choice_reason"] = why
    t2p, sdp, sdnp = (cmp_row("pooled", "all", m) for m in ("p_tail2", "sd_z", "sd_z_noclip"))
    pit_v = {t2p.verdict, sdp.verdict}
    pit_sig = pit_v <= {wider} or pit_v <= {narrower}
    pit_sent = (f"PIT 尺度（辅助，不属于预先规定的判据；合并组、全部窗口、μ = ĝ，选定 − F1 的配对差）：两尾之和差 "
                f"{pct(t2p.diff_sel_minus_F1, 1)}（CI {cis(t2p.diff_sel_minus_F1_lo, t2p.diff_sel_minus_F1_hi, pct, nd=1)}）→ {t2p.verdict}，"
                f"sd Φ⁻¹(u) 差 {num(sdp.diff_sel_minus_F1, 3, True)}"
                f"（CI {cis(sdp.diff_sel_minus_F1_lo, sdp.diff_sel_minus_F1_hi, num, nd=3, sign=True)}）→ {sdp.verdict}，"
                f"不截断 {num(sdnp.diff_sel_minus_F1, 3, True)}"
                f"（CI {cis(sdnp.diff_sel_minus_F1_lo, sdnp.diff_sel_minus_F1_hi, num, nd=3, sign=True)}）→ {sdnp.verdict}。")
    if pit_sig:
        pa_s, pa_f = prow_("sel", "pooled", "all"), prow_("F1", "pooled", "all")
        pit_sent += (f"两项同向显著：{sel} 给出的分布比 F1 {'宽' if pit_v <= {wider} else '窄'}。相对目标，{sel} 为"
                     f"“{SC_WORD[scale_of(pa_s)]}”，F1 为“{SC_WORD[scale_of(pa_f)]}”（各自 CI 见第 4 节）。"
                     "预先规定的判据只用 REL，所以决策口径不因此改变；是否据此调整选定方法的 σ_P，须由规格负责人决定。")
    out["verdict_sigma"] = (f"**哪个 σ 口径应驱动决策**：合并组、全期、ĝ 下 REL {sel} = {num(key.sel * 1e4, 2)}×10⁻⁴、"
                            f"F1 = {num(key.F1 * 1e4, 2)}×10⁻⁴，差 {num(key.diff_sel_minus_F1 * 1e4, 2)}×10⁻⁴"
                            f"（CI {cis(key.diff_sel_minus_F1_lo * 1e4, key.diff_sel_minus_F1_hi * 1e4, num, nd=2)}）→ {key.verdict}。"
                            f"{why}；决策用 **{choice}**。合并组全期辅助指标中有显著差别的：{win_txt}。" + pit_sent)
    out["pit_sigma_pair_significant"] = bool(pit_sig)
    out["verdict_sigma_detail"] = out["verdict_sigma"]
    return out


# ================================================================== 主程序
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="输出目录（缺省 research/cc14/backtest/calibration）")
    a = ap.parse_args()
    out_dir = Path(a.out) if a.out else OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    panel = load_panel()
    stamps = pd.read_parquet(pnl.STAMPS)
    d = realised_rows(panel)
    n_split = int((panel.ticker.isin(GROUPS["pooled"]) & panel.span_split.astype(bool)).sum())
    n_mrvl = int((panel.ticker == "MRVL").sum())

    summary, drift, dec, relia, boots = run_calibration(d)
    dtab, dboots = delta_table(d)
    seq = sequences(panel, stamps, [PIT_STRATEGY] + [PHI_STRATEGY[s] for s in SIGMAS])
    gsplit = ghat_event_split()
    seq = attach_ghat_ex(seq, gsplit)
    pit, pit_boots = pit_table(seq)
    phi = phi_table(seq)
    phi_z = phi_z_by_period(seq, phi)
    cmp_ = sigma_compare(summary, boots, pit_boots, pit)
    sig = signal_quality(d)
    dens = stamp_density(d)

    # J：跨财报 − 不跨财报（ĝ，全期，配对）
    J_diff = {}
    for s in SIGMAS:
        for g in GROUPS:
            sm = summary.set_index(["sigma", "mu", "level", "who", "period", "subset"])
            kc, kn = (s, "ghat", "group", g, "all", "cross"), (s, "ghat", "group", g, "all", "nocross")
            diff = float(sm.loc[kc, "bias"] - sm.loc[kn, "bias"])
            nq = int(sm.loc[("sel", "ghat", "group", g, "all", "all"), "n_quarters"])
            J_diff[(s, g)] = {"diff": diff}
            add_ci(J_diff[(s, g)], "diff", boots[kc]["bias"] - boots[kn]["bias"], nq, ref=0.0)

    # PIT 位置：跨财报 − 不跨财报的 mean Φ⁻¹(u) 之差（同一批季度块抽样，配对）
    loc_diff = {}
    for s in SIGMAS:
        for g in GROUPS:
            kc, kn = (s, "offset0", "group", g, "cross"), (s, "offset0", "group", g, "nocross")
            if kc not in pit_boots or kn not in pit_boots:
                continue
            pr = pit[(pit.sigma == s) & (pit.sequence == "offset0") & (pit.level == "group") & (pit.who == g)].set_index("subset")
            nq = int(pr.loc["all", "n_quarters"])
            loc_diff[(s, g)] = {"diff": float(pr.loc["cross", "mean_z"] - pr.loc["nocross", "mean_z"]),
                                "resid_diff": float(pr.loc["cross", "mean_z_resid"] - pr.loc["nocross", "mean_z_resid"])}
            add_ci(loc_diff[(s, g)], "diff", pit_boots[kc]["mean_z"] - pit_boots[kn]["mean_z"], nq, ref=0.0)
            add_ci(loc_diff[(s, g)], "resid_diff", pit_boots[kc]["mean_z_resid"] - pit_boots[kn]["mean_z_resid"], nq, ref=0.0)

    # 方向核对（偏差，全期 vs 剔除 2025–26）
    flips = []
    for s in SIGMAS:
        for mu in MUS:
            for g in GROUPS:
                q = summary[(summary.sigma == s) & (summary.mu == mu) & (summary.level == "group") & (summary.who == g)
                            & (summary.subset == "all")].set_index("period")
                a_, b_ = q.loc["all", "bias"], q.loc["ex2526", "bias"]
                if np.sign(a_) != np.sign(b_):
                    flips.append(f"{SIGMA_SHORT[s]}·{'μ1' if mu == 'mu1' else 'ĝ'}·{GROUP_SHORT[g]}（全期 {pct(a_)}，剔除后 {pct(b_)}）")

    ws = within_stamp(d, "ex_pct_mu1_sel").set_index("stamp_id")
    anyasg = d.groupby("stamp_id").assigned.max().reindex(ws.index)
    okr = np.isfinite(ws.rho.values)
    rho_split = {"share_none": float((anyasg[okr] == 0).mean()), "rho_none": float(ws.rho[okr & (anyasg == 0).values].mean()),
                 "rho_some": float(ws.rho[okr & (anyasg > 0).values].mean()), "n_stamps": int(okr.sum())}
    ctx = {"summary": summary, "drift": drift, "decile": dec, "reliability": relia, "pit": pit, "compare": cmp_, "rho_split": rho_split,
           "signal": sig, "delta_table": dtab, "phi_table": phi, "phi_z": phi_z, "density": dens, "J_diff": J_diff,
           "flips": flips, "ghat_split": gsplit, "loc_diff": loc_diff,
           "n_split_rows": n_split, "n_mrvl": n_mrvl}
    ctx["clip_cells"], ctx["clip_note"] = clip_summary(pit)
    ctx.update(verdicts(ctx))

    # ---------------- delta.json
    def drec(s, mu, g, per):
        r = dtab[(dtab.sigma == s) & (dtab.mu == mu) & (dtab.group == g) & (dtab.period == per)].iloc[0]
        return {k: (None if isinstance(v, float) and not np.isfinite(v) else (v.item() if hasattr(v, "item") else v))
                for k, v in r.items() if k not in ("sigma_label", "group_label", "period_label")}
    g0, p0 = DELTA_PRIMARY
    delta_json = {
        "spec": "research/cc14/MODEL_SPEC.md v0.3 §13.4(e)、§9.1",
        "definition": "δ = mean(E[X|ĝ]/S − X/S) over candidates with E[X|ĝ]/S > 0 (μ = ĝ calibration), floored at 0",
        "units": "fraction of S (same units as E[X|μ_base]/S in §9.1)",
        "weighting": "candidate-equal (primary, pre-specified); *_sw fields = stamp-equal (each stamp with ≥1 qualifying "
                     "candidate weighs 1, split equally among its qualifying candidates), same quarter-block bootstrap",
        "n_boot": N_BOOT, "mc_guard": f"*_mc = true when the bootstrap tail share beyond 0 is within {MC_Z} binomial SE of 2.5%",
        "period_dependence": {k: bool(v) for k, v in ctx["_ex2526_signal_driven"].items()},
        "primary": {"group": g0, "period": p0, "mu": "ghat",
                    "rule": "预先规定：合并组（持仓组 + 对照组）、全期；持仓组、对照组与分段只作对照"},
        "status": "已校准（§13.4，回测样本 DoltHub 2019–2026）",
        "by_sigma": {s: {"sigma_method": SIGMA_SHORT[s], **drec(s, "ghat", g0, p0)} for s in SIGMAS},
        "by_group": {s: {g: {per: drec(s, "ghat", g, per) for per in PERIODS
                             if len(dtab[(dtab.sigma == s) & (dtab.mu == "ghat") & (dtab.group == g) & (dtab.period == per)])}
                         for g in GROUPS} for s in SIGMAS},
        "mu1_reference": {s: {g: {per: drec(s, "mu1", g, per) for per in PERIODS
                                  if len(dtab[(dtab.sigma == s) & (dtab.mu == "mu1") & (dtab.group == g) & (dtab.period == per)])}
                              for g in GROUPS} for s in SIGMAS},
        "better_calibrated_sigma": {"choice": ctx["sigma_choice"], "choice_key": "sel" if ctx["sigma_choice"] == SIGMA_SHORT["sel"] else "F1",
                                    "reason": ctx["sigma_choice_reason"],
                                    "rule": "合并组、全期、μ = ĝ 的十分组 REL，配对季度块自助差的 95% CI 不含 0 才判优；否则维持 §8 选定方法",
                                    "comparisons": cmp_[(cmp_.group == "pooled") & (cmp_.period == "all") & (cmp_.subset == "all")]
                                    [["mu", "metric", "sel", "F1", "diff_sel_minus_F1", "diff_sel_minus_F1_lo",
                                      "diff_sel_minus_F1_hi", "verdict"]].replace({np.nan: None}).to_dict("records")},
        "delta_for_decisions": None,
    }
    ck = delta_json["better_calibrated_sigma"]["choice_key"]
    delta_json["delta_for_decisions"] = {"sigma": ck, "sigma_method": SIGMA_SHORT[ck],
                                         "delta": delta_json["by_sigma"][ck]["delta"]}
    # ---------------- phi.json
    def prec(s, strat, pk, g):
        r = phi[(phi.sigma == s) & (phi.strategy == strat) & (phi.p_basis == pk) & (phi.group == g)]
        if r.empty:
            return None
        r = r.iloc[0]
        return {k: (None if isinstance(v, float) and not np.isfinite(v) else (v.item() if hasattr(v, "item") else v))
                for k, v in r.items() if k not in ("sigma_label", "group_label")}
    phi_json = {
        "spec": "research/cc14/MODEL_SPEC.md v0.3 §13.4(f)、§12",
        "definition": "φ = Var_q(A_q − ΣP_q) / mean_q ΣP(1−P)_q over calendar quarters q of decision dates; floored at 1",
        "trades": "non-overlapping M-μ1[σ] sequences (strategies.py rules), 10 phase offsets averaged; excluded (split) trades dropped",
        "p_basis": "P(assign | μ1_t) (implementable; live test uses μ_base)",
        "primary": {"group": PHI_PRIMARY, "rule": "预先规定：持仓组（名字构成最接近实盘组合）；对照组、合并、U-δ0.20 与 ĝ 版本作敏感性"},
        "by_sigma": {s: {"sigma_method": SIGMA_SHORT[s], **prec(s, PHI_STRATEGY[s]["name"], "mu1", PHI_PRIMARY)} for s in SIGMAS},
        "sensitivity": [prec(r.sigma, r.strategy, r.p_basis, r.group) for r in phi.itertuples()],
        "z_by_period": {s: phi_z[(phi_z.sigma == s) & (phi_z.strategy == PHI_STRATEGY[s]["name"]) & (phi_z.group == PHI_PRIMARY)]
                        [["p_basis", "period", "trades_per_offset", "n_quarters", "A_per_offset", "sumP_per_offset",
                          "sumPQ_per_offset", "z_naive", "z_phi", "phi_full_period"]].replace({np.nan: None}).to_dict("records")
                        for s in SIGMAS},
        "z_by_period_note": "z_phi uses the full-period φ; §12 trigger |z| > 1.96",
        "phi_for_decisions": None,
    }
    phi_json["phi_for_decisions"] = {"sigma": ck, "sigma_method": SIGMA_SHORT[ck], "phi": phi_json["by_sigma"][ck]["phi"]}
    ctx["delta_json"], ctx["phi_json"] = delta_json, phi_json

    # ---------------- 第 10 节：按虚值程度（δ、φ 不变；δ 取上面的决策值）
    mny = moneyness_table(d)
    fav = favourable_table(d, {s: delta_json["by_sigma"][s]["delta"] for s in SIGMAS})
    picks = picks_context(d)
    ctx.update({"mny": mny, "fav": fav, "picks": picks, "mny_sigma": ck,
                "mny_text": moneyness_verdict(mny, fav, picks, ck, d, prior_ivk())})

    # ---------------- 写出
    files = {}
    summary.to_csv(out_dir / "summary.csv", index=False)
    drift.to_csv(out_dir / "drift.csv", index=False)
    for s in SIGMAS:
        dec[dec.sigma == s].to_csv(out_dir / f"decile_{s}.csv", index=False)
        relia[relia.sigma == s].to_csv(out_dir / f"reliability_{s}.csv", index=False)
        pit[pit.sigma == s].to_csv(out_dir / f"pit_{s}.csv", index=False)
    cmp_.to_csv(out_dir / "sigma_compare.csv", index=False)
    sig.to_csv(out_dir / "signal_quality.csv", index=False)
    dtab.to_csv(out_dir / "delta_table.csv", index=False)
    phi.to_csv(out_dir / "phi_detail.csv", index=False)
    phi_z.to_csv(out_dir / "phi_z_period.csv", index=False)
    dens.to_csv(out_dir / "stamp_density.csv", index=False)
    gsplit.to_csv(out_dir / "ghat_event_split.csv", index=False)
    mny.to_csv(out_dir / "moneyness.csv", index=False)
    fav.to_csv(out_dir / "moneyness_favourable.csv", index=False)
    picks.to_csv(out_dir / "moneyness_picks.csv", index=False)
    (out_dir / "delta.json").write_text(json.dumps(delta_json, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "phi.json").write_text(json.dumps(phi_json, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    outs = sorted(p for p in out_dir.glob("*") if p.suffix in (".csv", ".json") and not p.name.startswith("run_manifest")
                  and not p.name.startswith("test_"))
    files = {rel(p): sha256(p) for p in outs}
    ctx["outputs_sha"] = files
    ctx["run_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    ctx["panel_sha"] = sha256(pnl.PANEL)
    ctx["deviations"] = deviations(ctx)
    (out_dir / "CALIBRATION.md").write_text(build_report(ctx), encoding="utf-8")
    files[rel(out_dir / "CALIBRATION.md")] = sha256(out_dir / "CALIBRATION.md")
    manifest = {
        "script": rel(Path(__file__)), "spec": "research/cc14/MODEL_SPEC.md v0.3 §13.4 (a)–(f)",
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runtime_sec": round(time.time() - t_start, 1),
        "inputs_sha256": {rel(p): sha256(p) for p in [pnl.PANEL, pnl.STAMPS, vol.SELECTION, pnl.OUT / "ghat.csv",
                                                       common.CC / "prices_daily.csv", common.CC / "earnings_dates.csv"]
                          + mny_inputs(picks)},
        "code_sha256": {rel(p): sha256(p) for p in [Path(__file__).resolve(), Path(pnl.__file__).resolve(),
                                                     Path(stg.__file__).resolve()]},
        "parameters": {"n_boot": N_BOOT, "seed": SEED, "blocks_min_for_ci": BLOCKS_MIN, "n_decile": N_DECILE,
                       "n_pgroup": N_PGROUP, "min_within_stamp": MIN_WITHIN, "sigmas": {s: SIGMA_SHORT[s] for s in SIGMAS},
                       "mus": list(MUS), "groups": GROUPS, "periods": PERIODS, "subsets": list(SUBSETS),
                       "delta_primary": list(DELTA_PRIMARY), "phi_primary": PHI_PRIMARY,
                       "pit_strategy": PIT_STRATEGY["name"], "pit_z_clip": Z_CLIP,
                       "pit_z_clip_introduced": Z_CLIP_INTRODUCED, "pit_noclip_reported": True, "phi_strategy": {s: PHI_STRATEGY[s]["name"] for s in SIGMAS},
                       "cutoff_sequences": str(stg.CUTOFF.date()),
                       "moneyness": {"mny_edges": [float(x) for x in MNY_EDGES], "delta_edges": [float(x) for x in DLT_EDGES],
                                     "ivr_edges": [float(x) for x in IVR_EDGES], "ivr_min_moneyness": IVR_MIN_MNY,
                                     "periods": list(MNY_PERIODS), "bucket_round": BUCKET_ROUND,
                                     "thin_min_eff_assigned": THIN_MIN_EFF_ASSIGNED, "sigma_for_text": ck}},
        "counts": {"rows_realised": int(len(d)), "rows_span_split_dropped": n_split, "rows_mrvl_dropped": n_mrvl,
                   "sequence_trades": int(len(seq))},
        "outputs": files,
    }
    (out_dir / "run_manifest_calibration.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str),
                                                           encoding="utf-8")
    print(f"校准完成：{len(d)} 个候选，{len(seq)} 笔序列交易，{time.time() - t_start:.0f} 秒 → {rel(out_dir)}")
    print(ctx["verdict_sigma"])


if __name__ == "__main__":
    main()
