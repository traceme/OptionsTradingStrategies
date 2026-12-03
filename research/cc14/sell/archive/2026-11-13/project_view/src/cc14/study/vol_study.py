"""cc14 §8 扩散波动预测研究与 §4 ξ 样本池。

步骤
  1. 构建 F1–F7 的时点一致日预测（vol.build_forecasts），写 data/cc14/model/vol_forecasts.parquet 与 vol_fit_params.csv。
  2. 评估（起点 2020-01-01..2026-08-31，h ∈ {21, 42}）：QLIKE（主）、MSE、偏差比 mean(y)/mean(f)；
     共同样本（F1–F6 都有值）；逐名与合并；合并的 CI 用季度块自助 2000 次（同一季度所有名字一起抽）。
  3. Diebold–Mariano：损失差按日期合并（同日各名字求和），Newey–West 滞后 h−1。
  4. 选择规则（§8，预先规定）：h = 21 合并 QLIKE 最低的纯价格方法为 σ_P 基准；
     F7 在其有值子集上 QLIKE 比同子集最佳纯价格方法低 ≥ 5% 且 DM 单侧 p < 0.05 时，当前筛选改用 F7。
  5. 当前（2026-09-25）逐名 σ：sigma_current.csv（F7 用各自链的剔除财报 ATM IV30）。
  6. VRP：DoltHub IV30 − 随后 21 个交易日已实现波动，逐名、按 §13.0 三段。
  7. ξ 样本池与汇总（xi.py）。
  8. VOL_STUDY.md 与运行清单。
  v0.3：F5、F7 的对数偏差修正由 exp(½s²) 改为 Duan smearing。步骤 2–4 另对修订前口径（F5_lognorm、F7_lognorm 顶替 F5、F7）
  用同一自助抽样重跑一遍，修订前后的 QLIKE、偏差比（合并、逐名、§13.0 三段）与选择结果写入 smearing_revision.csv、
  bias_by_name_period.csv 与 selection.json 的 v03_smearing_revision。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/study/vol_study.py [--n-boot 2000]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, vol, xi  # noqa: E402

OUT = common.RESEARCH / "vol"
EVAL_START = pd.Timestamp("2020-01-01")
EVAL_END = pd.Timestamp("2026-08-31")
N_BOOT = 2000
SEED = 20260928
F7_REL_GAIN = 0.05
F7_P = 0.05
PERIODS = [("P1_start_2022", None, pd.Timestamp("2022-12-31")),
           ("P2_2023_2024", pd.Timestamp("2023-01-01"), pd.Timestamp("2024-12-31")),
           ("P3_2025_2026", pd.Timestamp("2025-01-01"), None),
           ("ALL", None, None)]
MIN_QUARTERS_CI = 8
SAMPLES = {"common": "F1–F6 均有值", "common_14": "共同样本中只取十四只", "f7_subset": "F1–F7 均有值且未来 30 日无财报",
           "common_P1": "共同样本，起点 2020-01..2022-12", "common_P2": "共同样本，起点 2023-01..2024-12",
           "common_P3": "共同样本，起点 2025-01..2026-08"}


# ================================================================== 损失与检验
def qlike(y, f):
    x = np.asarray(y, float) / np.asarray(f, float)
    return x - np.log(x) - 1.0


def nw_lrv(e: np.ndarray, lag: int) -> float:
    """Newey–West（Bartlett）长期方差 Σ_{|l|≤L} (1 − |l|/(L+1)) Σ_t e_t e_{t−l}（e 已中心化，未除以 T）。"""
    e = np.asarray(e, float)
    v = float(e @ e)
    for l in range(1, lag + 1):
        v += 2.0 * (1.0 - l / (lag + 1.0)) * float(e[l:] @ e[:-l])
    return v


def dm_test(d: pd.Series, dates: pd.Series, lag: int) -> dict:
    """DM：d = 损失差（a − b），可含同日多名字。按日期合并 S_t = Σ_i d_it，d̄ = ΣS/Σn，
    Var(d̄) = NW(S_t − n_t·d̄)/(Σn)²。stat < 0 表示 a 更好；p_one = P(Z ≤ stat)（H1：a 损失更低）。"""
    g = pd.DataFrame({"d": np.asarray(d, float), "t": np.asarray(dates)}).groupby("t").d.agg(["sum", "count"]).sort_index()
    S, n = g["sum"].values, g["count"].values.astype(float)
    dbar = S.sum() / n.sum()
    e = S - n * dbar
    se = math.sqrt(max(nw_lrv(e, lag), 0.0)) / n.sum()
    stat = dbar / se if se > 0 else float("nan")
    return {"mean_diff": float(dbar), "dm_stat": float(stat), "p_two": float(2 * norm.sf(abs(stat))),
            "p_one_a_better": float(norm.cdf(stat)), "n_obs": int(n.sum()), "n_dates": int(len(S)), "nw_lag": int(lag)}


def boot_counts(n_blocks: int, n_boot: int, rng) -> np.ndarray:
    return rng.multinomial(n_blocks, np.full(n_blocks, 1.0 / n_blocks), size=n_boot).astype(float)


def pooled_boot(sub: pd.DataFrame, cols: list, weighting: str, C: np.ndarray, qcodes: np.ndarray) -> np.ndarray:
    """返回 (B, len(cols)) 的自助均值。sub 须含 q（季度）列；C = (B, Q) 季度抽取次数，qcodes 为季度顺序。"""
    qi = pd.Categorical(sub.q, categories=qcodes).codes
    if weighting == "obs":
        Q = len(qcodes)
        S = np.zeros((Q, len(cols)))
        np.add.at(S, qi, sub[cols].values)
        N = np.bincount(qi, minlength=Q).astype(float)
        return (C @ S) / (C @ N)[:, None]
    # 名字等权
    names = np.unique(sub.ticker)
    ni = pd.Categorical(sub.ticker, categories=names).codes
    Q, I = len(qcodes), len(names)
    S = np.zeros((I, Q, len(cols)))
    np.add.at(S, (ni, qi), sub[cols].values)
    N = np.zeros((I, Q))
    np.add.at(N, (ni, qi), 1.0)
    num = np.einsum("bq,iqm->bim", C, S)
    den = C @ N.T
    with np.errstate(divide="ignore", invalid="ignore"):
        m = num / den[:, :, None]
    return np.nanmean(m, axis=1)


def point_mean(sub: pd.DataFrame, cols: list, weighting: str) -> np.ndarray:
    if weighting == "obs":
        return sub[cols].mean().values
    return sub.groupby("ticker")[cols].mean().mean().values


# ================================================================== 评估表
def eval_table(fc: pd.DataFrame, tg: pd.DataFrame) -> pd.DataFrame:
    E = fc.merge(tg, on=["ticker", "date", "h"], how="left")
    E = E[(E.date >= EVAL_START) & (E.date <= EVAL_END) & np.isfinite(E.y)].copy()
    for m in vol.ALL_METHODS:
        E[f"ql_{m}"] = qlike(E.y, E[m])
        E[f"se_{m}"] = (E.y - E[m]) ** 2
    E["q"] = E.date.dt.to_period("Q").astype(str)
    pure_ok = np.isfinite(E[list(vol.PRICE_METHODS)]).all(axis=1)
    E["s_common"] = pure_ok
    E["s_common_14"] = pure_ok & E.ticker.isin(common.TICKERS14)
    E["s_f7_subset"] = pure_ok & np.isfinite(E.F7) & E.no_event_30
    for pname, lo, hi in PERIODS[:3]:
        m = pure_ok.copy()
        if lo is not None:
            m &= E.date >= lo
        if hi is not None:
            m &= E.date <= hi
        E[f"s_common_{pname[:2]}"] = m
    return E


def lognorm_fc(fc: pd.DataFrame) -> pd.DataFrame:
    """修订前（v0.2）口径：F5、F7 换成 exp(½s²) 修正的版本（F5_fe_poolmed 不参与评估，不换）。"""
    f = fc.copy()
    for m, v in vol.LOGNORM_VARIANT.items():
        f[m] = f[v]
    return f


def period_mask(dates: pd.Series, pname: str) -> np.ndarray:
    for nm, lo, hi in PERIODS:
        if nm == pname:
            m = np.ones(len(dates), bool)
            if lo is not None:
                m &= (dates >= lo).values
            if hi is not None:
                m &= (dates <= hi).values
            return m
    raise KeyError(pname)


def bias_by_name_period(E: pd.DataFrame) -> pd.DataFrame:
    """逐名 × §13.0 三段（按起点）× h 的偏差比 mean(y)/mean(f) 与 QLIKE（观测等权），另给合并（POOLED）。
    common 样本：F1–F6 + F5_lognorm；f7_subset：F7、F7_lognorm 与 F1–F6。E 须含 F5_lognorm、F7_lognorm 列。"""
    rows = []
    specs = [("common", list(vol.PRICE_METHODS) + ["F5_lognorm"]),
             ("f7_subset", list(vol.PRICE_METHODS) + ["F7", "F7_lognorm"])]
    for h in sorted(E.h.unique()):
        for sname, methods in specs:
            sub = E[(E.h == h) & E[f"s_{sname}"]]
            for pname, _, _ in PERIODS:
                sp = sub[period_mask(sub.date, pname)]
                if sp.empty:
                    continue
                for tk, g in [("POOLED", sp)] + list(sp.groupby("ticker")):
                    ym = g.y.mean()
                    for m in methods:
                        rows.append({"h": h, "sample": sname, "period": pname, "ticker": tk, "method": m,
                                     "n_obs": len(g), "n_names": g.ticker.nunique(), "n_quarters": g.q.nunique(),
                                     "first_date": str(g.date.min().date()), "last_date": str(g.date.max().date()),
                                     "bias_ratio": float(ym / g[m].mean()),
                                     "qlike": float(qlike(g.y, g[m]).mean())})
    return pd.DataFrame(rows)


def revision_table(pa: pd.DataFrame, pb: pd.DataFrame) -> pd.DataFrame:
    """合并评估修订前（pb，v0.2 exp(½s²)）与修订后（pa，v0.3 Duan smearing）的并列表。"""
    k = ["h", "sample", "weighting", "method"]
    c = ["n_obs", "qlike", "qlike_ci_lo", "qlike_ci_hi", "bias_ratio", "rank", "best_pure", "rel_gain_vs_best_pure"]
    m = pa[k + c].merge(pb[k + c], on=k, suffixes=("_after", "_before"))
    assert (m.n_obs_after == m.n_obs_before).all()
    m["qlike_change"] = m.qlike_after - m.qlike_before
    m["bias_change"] = m.bias_ratio_after - m.bias_ratio_before
    m["affected"] = m.method.isin(list(vol.LOGNORM_VARIANT))
    return m.drop(columns="n_obs_before").rename(columns={"n_obs_after": "n_obs"})


def selection_brief(sel: dict) -> dict:
    return {"sigma_p_method": sel["sigma_p_method"], "second_best": sel["second_best"],
            "h21_common_qlike": sel["h21_common_qlike"], "best_vs_second_rel_gain": sel["best_vs_second_rel_gain"],
            "best_vs_second_dm_p_one": sel["best_vs_second_dm_p_one"], "h42_best_pure": sel["h42_best_pure"],
            "h21_name_equal_best": sel["h21_name_equal_best"], "h21_common14_best": sel["h21_common14_best"],
            "f7_qlike": sel["f7"]["qlike_F7"], "f7_best_pure_on_subset": sel["f7"]["best_pure_on_subset"],
            "f7_rel_gain": sel["f7"]["rel_gain"], "f7_dm_p_one": sel["f7"]["dm_p_one"], "f7_switch": sel["f7"]["switch"],
            "current_screening_method": sel["current_screening_method"]}


def smear_history(params: pd.DataFrame) -> pd.DataFrame:
    """每次重估的 Duan 因子 S_D 与正态假设下的 exp(½s²)。"""
    p = params[params.method.isin(["F5", "F7"]) & params.param.isin(["s2", "smear"])
               & (params.ticker.isna() | (params.ticker == ""))]
    w = p.pivot_table(index=["method", "h", "fit_date"], columns="param", values="value").reset_index()
    w["exp_half_s2"] = np.exp(0.5 * w.s2)
    w["ratio"] = w.smear / w.exp_half_s2
    return w


def evaluate(E: pd.DataFrame, n_boot: int, rng):
    pooled, byname, dms = [], [], []
    for h in sorted(E.h.unique()):
        for sname in SAMPLES:
            sub = E[(E.h == h) & E[f"s_{sname}"]]
            if sub.empty:
                continue
            methods = list(vol.PRICE_METHODS) + (["F7"] if sname == "f7_subset" else [])
            qc = np.array(sorted(sub.q.unique()))
            C = boot_counts(len(qc), n_boot, rng)
            ql_cols = [f"ql_{m}" for m in methods]
            for wt in ["obs", "name_equal"]:
                L = point_mean(sub, ql_cols, wt)
                MSE = point_mean(sub, [f"se_{m}" for m in methods], wt)
                Lb = pooled_boot(sub, ql_cols, wt, C, qc)
                if wt == "obs":
                    ym = sub.y.mean()
                    fm = sub[methods].mean().values
                else:
                    ym = sub.groupby("ticker").y.mean().mean()
                    fm = sub.groupby("ticker")[methods].mean().mean().values
                pure_idx = [i for i, m in enumerate(methods) if m in vol.PRICE_METHODS]
                ib = pure_idx[int(np.argmin(L[pure_idx]))]
                rank = pd.Series(L).rank(method="min").astype(int).values
                for i, m in enumerate(methods):
                    d = Lb[:, i] - Lb[:, ib]
                    rel = 1.0 - Lb[:, i] / Lb[:, ib]
                    pooled.append({"h": h, "sample": sname, "weighting": wt, "method": m, "n_obs": len(sub),
                                   "n_names": sub.ticker.nunique(), "n_quarters": len(qc),
                                   "qlike": L[i], "qlike_ci_lo": np.percentile(Lb[:, i], 2.5),
                                   "qlike_ci_hi": np.percentile(Lb[:, i], 97.5), "mse": MSE[i],
                                   "bias_ratio": ym / fm[i], "rank": rank[i], "best_pure": methods[ib],
                                   "diff_vs_best_pure": L[i] - L[ib], "diff_ci_lo": np.percentile(d, 2.5),
                                   "diff_ci_hi": np.percentile(d, 97.5), "rel_gain_vs_best_pure": 1 - L[i] / L[ib],
                                   "rel_ci_lo": np.percentile(rel, 2.5), "rel_ci_hi": np.percentile(rel, 97.5)})
                if wt != "obs":
                    continue
                # ---- DM（合并，观测等权）：最佳纯价格方法 vs 其他；F7 vs 各纯价格方法
                pairs = [(methods[ib], m) for m in methods if m != methods[ib] and m != "F7"]
                if "F7" in methods:
                    pairs = [("F7", m) for m in vol.PRICE_METHODS] + pairs
                for a, b in pairs:
                    r = dm_test(sub[f"ql_{a}"] - sub[f"ql_{b}"], sub.date, h - 1)
                    ia, ibb = methods.index(a), methods.index(b)
                    d = Lb[:, ia] - Lb[:, ibb]
                    dms.append({"h": h, "sample": sname, "scope": "POOLED", "method_a": a, "method_b": b,
                                "qlike_a": L[ia], "qlike_b": L[ibb], "rel_gain_a": 1 - L[ia] / L[ibb], **r,
                                "boot_ci_lo": np.percentile(d, 2.5), "boot_ci_hi": np.percentile(d, 97.5),
                                "boot_p_one_a_better": float(np.mean(d >= 0))})
            # ---- 逐名
            if sname != "common" and sname != "f7_subset":
                continue
            for t, g in sub.groupby("ticker"):
                L = g[ql_cols].mean().values
                rank = pd.Series(L).rank(method="min").astype(int).values
                for i, m in enumerate(methods):
                    byname.append({"ticker": t, "h": h, "sample": sname, "method": m, "n_obs": len(g),
                                   "n_quarters": g.q.nunique(), "qlike": L[i], "mse": g[f"se_{m}"].mean(),
                                   "bias_ratio": g.y.mean() / g[m].mean(), "rank": rank[i]})
            # 逐名 DM：合并最佳纯价格方法 vs 其他纯价格方法；F7 子集另报 F7 vs 同子集最佳纯价格方法
            Lp = point_mean(sub, ql_cols, "obs")
            pure_idx = [i for i, m in enumerate(methods) if m in vol.PRICE_METHODS]
            best_pure = methods[pure_idx[int(np.argmin(Lp[pure_idx]))]]
            pairs = [("F7", best_pure)] if "F7" in methods else [(best_pure, m) for m in vol.PRICE_METHODS if m != best_pure]
            for t, g in sub.groupby("ticker"):
                for a, b in pairs:
                    r = dm_test(g[f"ql_{a}"] - g[f"ql_{b}"], g.date, h - 1)
                    dms.append({"h": h, "sample": sname, "scope": t, "method_a": a, "method_b": b,
                                "qlike_a": g[f"ql_{a}"].mean(), "qlike_b": g[f"ql_{b}"].mean(),
                                "rel_gain_a": 1 - g[f"ql_{a}"].mean() / g[f"ql_{b}"].mean(), **r,
                                "boot_ci_lo": np.nan, "boot_ci_hi": np.nan, "boot_p_one_a_better": np.nan})
    return pd.DataFrame(pooled), pd.DataFrame(byname), pd.DataFrame(dms)


def select(pooled: pd.DataFrame, dms: pd.DataFrame) -> dict:
    p = pooled[(pooled.h == 21) & (pooled["sample"] == "common") & (pooled.weighting == "obs")
               & pooled.method.isin(vol.PRICE_METHODS)].sort_values("qlike")
    best, second = p.iloc[0], p.iloc[1]
    dm_bs = dms[(dms.h == 21) & (dms["sample"] == "common") & (dms.scope == "POOLED")
                & (dms.method_a == best.method) & (dms.method_b == second.method)].iloc[0]
    f = pooled[(pooled.h == 21) & (pooled["sample"] == "f7_subset") & (pooled.weighting == "obs")]
    f7 = f[f.method == "F7"].iloc[0]
    bp = f7.best_pure
    fbp = f[f.method == bp].iloc[0]
    dm7 = dms[(dms.h == 21) & (dms["sample"] == "f7_subset") & (dms.scope == "POOLED")
              & (dms.method_a == "F7") & (dms.method_b == bp)].iloc[0]
    rel = 1.0 - f7.qlike / fbp.qlike
    switch = bool(rel >= F7_REL_GAIN and dm7.p_one_a_better < F7_P)
    h42 = pooled[(pooled.h == 42) & (pooled["sample"] == "common") & (pooled.weighting == "obs")
                 & pooled.method.isin(vol.PRICE_METHODS)].sort_values("qlike")
    ne = pooled[(pooled.h == 21) & (pooled["sample"] == "common") & (pooled.weighting == "name_equal")
                & pooled.method.isin(vol.PRICE_METHODS)].sort_values("qlike")
    c14 = pooled[(pooled.h == 21) & (pooled["sample"] == "common_14") & (pooled.weighting == "obs")
                 & pooled.method.isin(vol.PRICE_METHODS)].sort_values("qlike")
    f7_42 = pooled[(pooled.h == 42) & (pooled["sample"] == "f7_subset") & (pooled.weighting == "obs")]
    return {
        "rule": "σ_P 基准 = h=21 共同样本（F1–F6 均有值）合并 QLIKE（观测等权）最低的纯价格方法；"
                "F7 在其有值子集（未来 30 日无财报）上 QLIKE 比同子集最佳纯价格方法低 ≥ 5% 且 DM 单侧 p < 0.05 时，当前筛选改用 F7。"
                "模型 B 的 ξ 与 §12 R_pool 一律用最佳纯价格方法。",
        "sigma_p_method": str(best.method),
        "xi_sigma_method": str(best.method),
        "xi_h_map": {"h<=30": 21, "h>30": 42},
        "h21_common_qlike": {r.method: float(r.qlike) for r in p.itertuples()},
        "h21_n_obs": int(best.n_obs), "h21_n_names": int(best.n_names), "h21_n_quarters": int(best.n_quarters),
        "second_best": str(second.method),
        "best_minus_second_qlike": float(best.qlike - second.qlike),
        "best_minus_second_ci": [float(-second.diff_ci_hi), float(-second.diff_ci_lo)],
        "best_vs_second_rel_gain": float(1 - best.qlike / second.qlike),
        "best_vs_second_dm_stat": float(dm_bs.dm_stat), "best_vs_second_dm_p_one": float(dm_bs.p_one_a_better),
        "h42_best_pure": str(h42.iloc[0].method),
        "h42_common_qlike": {r.method: float(r.qlike) for r in h42.itertuples()},
        "h21_name_equal_best": str(ne.iloc[0].method),
        "h21_common14_best": str(c14.iloc[0].method),
        "f7": {"n_obs": int(f7.n_obs), "n_names": int(f7.n_names), "qlike_F7": float(f7.qlike),
               "best_pure_on_subset": str(bp), "qlike_best_pure_on_subset": float(fbp.qlike),
               "rel_gain": float(rel), "rel_gain_ci": [float(f7.rel_ci_lo), float(f7.rel_ci_hi)],
               "dm_stat": float(dm7.dm_stat), "dm_p_one": float(dm7.p_one_a_better),
               "threshold_rel_gain": F7_REL_GAIN, "threshold_p": F7_P, "switch": switch,
               "h42_rel_gain_vs_best_pure": float(f7_42[f7_42.method == "F7"].rel_gain_vs_best_pure.iloc[0]) if len(f7_42) else None},
        "current_screening_method": "F7" if switch else str(best.method),
        "caveat": "方法选择用了 2020–2026 的数据，与回测期重叠，属轻度选择前视。",
        "eval_window": [str(EVAL_START.date()), str(EVAL_END.date())],
    }


# ================================================================== 当前 σ
def f7_fit_sample(fc: pd.DataFrame, tg: pd.DataFrame, fit_date, h: int) -> pd.DataFrame:
    """重建 fit_date 的 F7 训练样本（与 vol.build_forecasts 同一筛选）。"""
    d = fc[fc.h == h].merge(tg[tg.h == h], on=["ticker", "date", "h"], how="left")
    lx = np.log(d.iv30 ** 2)
    lf = np.log(d.F1)
    ok = np.isfinite(lx) & np.isfinite(lf) & d.no_event_30 & np.isfinite(np.log(d.y)) & (d.t_end <= pd.Timestamp(fit_date))
    return pd.DataFrame({"lx_iv": lx[ok], "lx_f1": lf[ok], "ly": np.log(d.y[ok])})


def fe_rule_check(fc: pd.DataFrame, tg: pd.DataFrame) -> pd.DataFrame:
    """训练行 < 126 的名字（F5 无自有固定效应）：新规则（收缩 FE，列 F5）与旧规则（借全池中位数，列 F5_fe_poolmed）
    的样本外 QLIKE 与偏差比 mean(y)/mean(f)。sample = eval（2020-01-01 至 2026-08）或 all（2018 起全部起点）。"""
    d = fc[fc.f5_fe_borrowed & np.isfinite(fc.F5)].merge(tg, on=["ticker", "date", "h"], how="left")
    d = d[np.isfinite(d.y)]
    rows = []
    for smp, dd in [("all", d), ("eval", d[(d.date >= EVAL_START) & (d.date <= EVAL_END)])]:
        for h, g in dd.groupby("h"):
            for tk, gg in [("POOLED", g)] + list(g.groupby("ticker")):
                rows.append({"sample": smp, "h": h, "ticker": tk, "n_obs": len(gg),
                             "first_date": str(gg.date.min().date()), "last_date": str(gg.date.max().date()),
                             "fe_w_mean": float(gg.f5_fe_w.mean()),
                             "qlike_shrunk": float(qlike(gg.y, gg.F5).mean()),
                             "qlike_poolmed": float(qlike(gg.y, gg.F5_fe_poolmed).mean()),
                             "bias_shrunk": float(gg.y.mean() / gg.F5.mean()),
                             "bias_poolmed": float(gg.y.mean() / gg.F5_fe_poolmed.mean())})
    return pd.DataFrame(rows)


BIAS_MIN_OBS = 21          # 逐名分段偏差比至少 21 个起点（约一个不重叠窗口）才给值
BIAS_FLAG = 1.10           # 偏差比 > 1.10（方差口径，约等于波动低估 > 5%）记为"低估"
BIAS_PERIODS = {"P1": "P1_start_2022", "P2": "P2_2023_2024", "P3": "P3_2025_2026", "ALL": "ALL"}


def name_bias(bnp: pd.DataFrame, ticker: str, h: int, method: str, period: str):
    r = bnp[(bnp.h == h) & (bnp["sample"] == "common") & (bnp.ticker == ticker) & (bnp.method == method)
            & (bnp.period == period)]
    if r.empty:
        return float("nan"), 0
    n = int(r.n_obs.iloc[0])
    return (float(r.bias_ratio.iloc[0]) if n >= BIAS_MIN_OBS else float("nan")), n


def sigma_current(fc, tg, params, sel, bnp, asof=common.ASOF):
    rows = []
    fcur = fc[fc.date == asof]
    fit_date = fcur.fit_date.dropna().max()
    f7p = {}
    for h in vol.HORIZONS:
        pp = params[(params.method == "F7") & (params.fit_date == fit_date) & (params.h == h)].set_index("param").value
        smp = f7_fit_sample(fc, tg, fit_date, h)
        X = np.column_stack([np.ones(len(smp)), smp.lx_iv, smp.lx_f1])
        b, *_ = np.linalg.lstsq(X, smp.ly.values, rcond=None)
        assert np.allclose(b, [pp["a"], pp["b_ln_iv2"], pp["c_ln_f1"]], atol=1e-9), "F7 训练样本重建不一致"
        assert abs(vol.duan_smear(smp.ly.values - X @ b) / pp["smear"] - 1) < 1e-9, "F7 smearing 因子重建不一致"
        f7p[h] = (pp, np.sort(smp.lx_iv.values))
    ivinfo = {}
    for t in common.TICKERS14:
        try:
            ivinfo[t] = vol.chain_iv30(t, asof)
        except Exception as ex:  # 链文件缺失等
            ivinfo[t] = {"iv30_ex": float("nan"), "iv30_raw": float("nan"), "sigma_E": float("nan"),
                         "iv_case": "error", "iv_note": f"{type(ex).__name__}: {ex}", "event_d": pd.NaT}
    best = sel["sigma_p_method"]
    switch = sel["f7"]["switch"]
    for t in common.TICKERS14:
        row = {"ticker": t, "asof": str(asof.date())}
        g = fcur[fcur.ticker == t].set_index("h")
        row["n_obs"] = int(g.n_diff.iloc[0]) if len(g) else 0
        row["first_valid"] = str(common.first_valid(t).date())
        info = ivinfo[t]
        flags = []
        for h in vol.HORIZONS:
            for m in vol.PRICE_METHODS:
                v = g.loc[h, m] if h in g.index else np.nan
                row[f"sigma_{m}_h{h}"] = float(np.sqrt(v)) if np.isfinite(v) else np.nan
            pp, srt = f7p[h]
            iv = info.get("iv30_ex", np.nan)
            f1 = g.loc[h, "F1"] if h in g.index else np.nan
            if np.isfinite(iv) and iv > 0 and np.isfinite(f1):
                lx = math.log(iv ** 2)
                core_ = math.exp(pp["a"] + pp["b_ln_iv2"] * lx + pp["c_ln_f1"] * math.log(f1))
                inr = pp["lx_iv_p01"] <= lx <= pp["lx_iv_p99"]
                row[f"f7_pct_h{h}"] = 100.0 * np.searchsorted(srt, lx, side="right") / len(srt)
                row[f"sigma_F7_h{h}"] = math.sqrt(core_ * pp["smear"]) if inr else np.nan
                row[f"sigma_F7_lognorm_h{h}"] = math.sqrt(core_ * math.exp(0.5 * pp["s2"])) if inr else np.nan
                row[f"f7_in_range_h{h}"] = bool(inr)
            else:
                row[f"f7_pct_h{h}"] = np.nan
                row[f"sigma_F7_h{h}"] = np.nan
                row[f"sigma_F7_lognorm_h{h}"] = np.nan
                row[f"f7_in_range_h{h}"] = False
            v_old = g.loc[h, "F5_fe_poolmed"] if h in g.index else np.nan
            row[f"sigma_F5_fe_poolmed_h{h}"] = float(np.sqrt(v_old)) if np.isfinite(v_old) else np.nan
            row[f"f5_fe_w_h{h}"] = float(g.loc[h, "f5_fe_w"]) if h in g.index else np.nan
            row[f"f5_fe_prior_h{h}"] = str(g.loc[h, "f5_fe_prior"]) if h in g.index else ""
            row[f"sigma_P_pure_h{h}"] = row[f"sigma_{best}_h{h}"]
            use_f7 = switch and np.isfinite(row[f"sigma_F7_h{h}"])
            row[f"sigma_P_h{h}"] = row[f"sigma_F7_h{h}"] if use_f7 else row[f"sigma_{best}_h{h}"]
            row[f"sigma_P_method_h{h}"] = "F7" if use_f7 else best
            v_ln = g.loc[h, "F5_lognorm"] if h in g.index else np.nan
            row[f"sigma_F5_lognorm_h{h}"] = float(np.sqrt(v_ln)) if np.isfinite(v_ln) else np.nan
            lnm = vol.LOGNORM_VARIANT.get(row[f"sigma_P_method_h{h}"])
            row[f"sigma_P_lognorm_h{h}"] = row[f"sigma_{lnm}_h{h}"] if lnm else row[f"sigma_P_h{h}"]
            # ---- 逐名分段偏差比（所选纯价格方法与 F1；共同样本；方差口径 mean(y)/mean(f)）
            for pk, pn in BIAS_PERIODS.items():
                bP, nP = name_bias(bnp, t, h, best, pn)
                bF1, _ = name_bias(bnp, t, h, "F1", pn)
                row[f"bias_P_h{h}_{pk}"] = bP
                row[f"bias_F1_h{h}_{pk}"] = bF1
                row[f"n_bias_h{h}_{pk}"] = nP
            row[f"underfc_P3_h{h}"] = bool(np.isfinite(row[f"bias_P_h{h}_P3"]) and row[f"bias_P_h{h}_P3"] > BIAS_FLAG)
            # ---- 敏感性：按本名偏差比放大（波动口径 ×√偏差比），以及候选 σ 的上下界
            sp = row[f"sigma_P_pure_h{h}"]
            for pk in ("P3", "ALL"):
                bb = row[f"bias_P_h{h}_{pk}"]
                row[f"sigma_P_adj{pk}_h{h}"] = sp * math.sqrt(bb) if np.isfinite(bb) and np.isfinite(sp) else np.nan
            cand = {"P": sp, "P_adjP3": row[f"sigma_P_adjP3_h{h}"], "F1": row[f"sigma_F1_h{h}"],
                    "F6": row[f"sigma_F6_h{h}"], "IV30ex": info.get("iv30_ex", np.nan)}
            cand = {k: v for k, v in cand.items() if v is not None and np.isfinite(v)}
            if cand:
                khi, klo = max(cand, key=cand.get), min(cand, key=cand.get)
                row[f"sigma_sens_hi_h{h}"], row[f"sigma_sens_hi_src_h{h}"] = cand[khi], khi
                row[f"sigma_sens_lo_h{h}"], row[f"sigma_sens_lo_src_h{h}"] = cand[klo], klo
            else:
                row[f"sigma_sens_hi_h{h}"] = row[f"sigma_sens_lo_h{h}"] = np.nan
                row[f"sigma_sens_hi_src_h{h}"] = row[f"sigma_sens_lo_src_h{h}"] = ""
        row["iv30_ex"] = info.get("iv30_ex", np.nan)
        row["iv30_raw"] = info.get("iv30_raw", np.nan)
        row["sigma_E_implied"] = info.get("sigma_E", np.nan)
        ed = info.get("event_d", pd.NaT)
        row["next_event_d"] = str(pd.Timestamp(ed).date()) if pd.notna(ed) else ""
        row["iv_case"] = info.get("iv_case", "")
        for k in ("S_chain", "S_close_raw", "S_parity", "S_dev", "S_parity_dev", "iv30_ex_chainS"):
            row[k] = info.get(k, np.nan)
        row["S_dev_warn"] = bool(info.get("S_dev_warn", False))
        row["iv30_dolthub"] = float(g.iv30.iloc[0]) if len(g) and np.isfinite(g.iv30.iloc[0]) else np.nan
        row["f5_fe_borrowed"] = bool(g.f5_fe_borrowed.any()) if len(g) else False
        row["f6_pooled"] = bool(g.f6_pooled.any()) if len(g) else False
        if row["S_dev_warn"]:
            flags.append(f"§1 报警：链文件 underlying_price {row['S_chain']:.2f} 与未复权收盘 {row['S_close_raw']:.2f} "
                         f"相差 {100 * row['S_dev']:+.1f}%（> 0.5%）；IV30 已改用收盘价与逐到期平价远期计算"
                         f"（平价现价 {row['S_parity']:.2f}，{100 * row['S_parity_dev']:+.1f}%）")
        if row["n_obs"] < 252:
            flags.append(f"短历史（扩散观测 {row['n_obs']} < 252）")
        if row["f5_fe_borrowed"]:
            flags.append(f"F5 固定效应为收缩估计（训练行 < {vol.F5_FE_MIN_ROWS}；先验 {row['f5_fe_prior_h21']}，"
                         f"本名数据权重 h21 {row['f5_fe_w_h21']:.2f}、h42 {row['f5_fe_w_h42']:.2f}；"
                         f"旧规则借全池中位数时 σ_F5 h21 = {row['sigma_F5_fe_poolmed_h21']:.3f}）")
        if row["f6_pooled"]:
            flags.append("F6 用同业合并参数（< 500 观测）")
        if row["underfc_P3_h21"]:
            flags.append(f"{best} 在 2025–26 段低估（h21 偏差比 {row['bias_P_h21_P3']:.2f} > {BIAS_FLAG:.2f}，"
                         f"{row['n_bias_h21_P3']} 个起点；按此放大 σ_P h21 = {row['sigma_P_adjP3_h21']:.3f}）")
        if not np.isfinite(row["iv30_ex"]):
            flags.append("IV30 无法剔除财报：" + (info.get("iv_note") or info.get("iv_case", "")))
        elif not row["f7_in_range_h21"]:
            flags.append("当前 ln IV30² 在 F7 拟合样本 1–99 百分位之外，F7 不适用")
        notes = [x for x in (info.get("iv_note") or "").split("；") if x and not x.startswith("第二次财报日未知")]
        if notes:
            flags.append("IV 备注：" + "；".join(notes))
        row["flags"] = "；".join(flags)
        rows.append(row)
    cols = (["ticker", "asof", "first_valid", "n_obs"]
            + [f"sigma_{m}_h{h}" for h in vol.HORIZONS for m in vol.ALL_METHODS]
            + [f"sigma_P_h{h}" for h in vol.HORIZONS] + [f"sigma_P_method_h{h}" for h in vol.HORIZONS]
            + [f"sigma_P_pure_h{h}" for h in vol.HORIZONS]
            + ["iv30_ex", "iv30_raw", "sigma_E_implied", "next_event_d", "iv_case", "iv30_dolthub"]
            + ["S_chain", "S_close_raw", "S_parity", "S_dev", "S_dev_warn", "S_parity_dev", "iv30_ex_chainS"]
            + [f"f7_pct_h{h}" for h in vol.HORIZONS] + [f"f7_in_range_h{h}" for h in vol.HORIZONS]
            + ["f5_fe_borrowed"] + [f"f5_fe_prior_h{h}" for h in vol.HORIZONS] + [f"f5_fe_w_h{h}" for h in vol.HORIZONS]
            + [f"sigma_F5_fe_poolmed_h{h}" for h in vol.HORIZONS] + ["f6_pooled"]
            + [f"sigma_{m}_lognorm_h{h}" for h in vol.HORIZONS for m in ("F5", "F7")] + [f"sigma_P_lognorm_h{h}" for h in vol.HORIZONS]
            + [f"{c}_h{h}_{pk}" for h in vol.HORIZONS for c in ("bias_P", "bias_F1", "n_bias") for pk in BIAS_PERIODS]
            + [f"underfc_P3_h{h}" for h in vol.HORIZONS]
            + [f"sigma_P_adj{pk}_h{h}" for h in vol.HORIZONS for pk in ("P3", "ALL")]
            + [f"sigma_sens_{s_}_h{h}" for h in vol.HORIZONS for s_ in ("hi", "hi_src", "lo", "lo_src")]
            + ["flags"])
    return pd.DataFrame(rows)[cols], fit_date


# ================================================================== VRP
def total_rv(nd: pd.DataFrame, h: int) -> pd.Series:
    """(t, t+h] 全部交易日（含财报日）的 r² 均值 ×252。"""
    r2 = np.nan_to_num(nd.r.values) ** 2
    cs = np.concatenate([[0.0], np.cumsum(r2)])
    n = len(nd)
    j = np.arange(n)
    end = j + h
    ok = end <= n - 1
    ee = np.minimum(end, n - 1)
    return pd.Series(np.where(ok, 252 * (cs[ee + 1] - cs[j + 1]) / h, np.nan), index=nd.index)


def vrp_history(fc, tg, panel, n_boot, rng):
    f = fc[(fc.h == 21) & np.isfinite(fc.iv30)][["ticker", "date", "iv30", "no_event_30"]]
    f = f.merge(tg[tg.h == 21][["ticker", "date", "y"]], on=["ticker", "date"], how="left")
    tot = pd.concat([total_rv(panel[t], 21).rename("y_all").to_frame().assign(ticker=t, date=lambda d: d.index)
                     for t in f.ticker.unique()], ignore_index=True)
    f = f.merge(tot, on=["ticker", "date"], how="left")
    rows = []
    samples = {"no_event_30": (f.no_event_30 & np.isfinite(f.y), "y"), "all": (np.isfinite(f.y_all), "y_all")}
    for sname, (mask, ycol) in samples.items():
        s = f[mask].copy()
        s["rv"] = np.sqrt(s[ycol])
        s["vrp"] = s.iv30 - s.rv
        s["q"] = s.date.dt.to_period("Q").astype(str)
        for pname, lo, hi in PERIODS:
            p = s
            if lo is not None:
                p = p[p.date >= lo]
            if hi is not None:
                p = p[p.date <= hi]
            groups = [(t, g) for t, g in p.groupby("ticker")] + [("POOLED", p)]
            for t, g in groups:
                if g.empty:
                    continue
                qc = np.array(sorted(g.q.unique()))
                row = {"ticker": t, "sample": sname, "period": pname, "start": str(g.date.min().date()),
                       "end": str(g.date.max().date()), "n_obs": len(g), "n_names": g.ticker.nunique(),
                       "n_quarters": len(qc), "iv30_mean": g.iv30.mean(), "rv_mean": g.rv.mean(),
                       "vrp_mean": g.vrp.mean(), "vrp_median": g.vrp.median(),
                       "var_ratio_iv2_rv2": (g.iv30 ** 2).mean() / (g.rv ** 2).mean(),
                       "frac_iv_above_rv": float((g.vrp > 0).mean())}
                if len(qc) >= MIN_QUARTERS_CI:
                    C = boot_counts(len(qc), n_boot, rng)
                    b = pooled_boot(g, ["vrp"], "obs", C, qc)[:, 0]
                    row["vrp_ci_lo"], row["vrp_ci_hi"] = np.percentile(b, [2.5, 97.5])
                    row["ci_note"] = ""
                else:
                    row["vrp_ci_lo"] = row["vrp_ci_hi"] = np.nan
                    row["ci_note"] = "样本不足（季度块 < 8）"
                rows.append(row)
    return pd.DataFrame(rows)


def dolthub_alignment(panel) -> dict:
    """DoltHub hv_30d 与本地 21 日全日 RMS 波动（截至 t 或 t−1）的平均绝对差与相关，用来判断快照对应哪天收盘。"""
    out = {}
    for t, f in vol.iv_sources().items():
        if t not in panel:
            continue
        hv = pd.read_csv(f, parse_dates=["date"]).set_index("date")["hv_30d"]
        hv = pd.to_numeric(hv, errors="coerce")
        hv = hv[~hv.index.duplicated(keep="last")]
        rv = np.sqrt(252 * (panel[t].r ** 2).rolling(21).mean())
        row = {}
        for name, x in (("t", rv), ("t_minus_1", rv.shift(1))):
            d = pd.concat([hv, x], axis=1).dropna()
            d = d[d.index >= EVAL_START]
            if len(d) > 50:
                row[name] = {"mad": float((d.iloc[:, 0] - d.iloc[:, 1]).abs().mean()), "corr": float(d.corr().iloc[0, 1]), "n": int(len(d))}
        out[t] = row
    ok = [v for v in out.values() if "t" in v and "t_minus_1" in v]
    out["_summary"] = {"n_names": len(ok), "n_names_t_minus_1_closer": int(sum(v["t_minus_1"]["mad"] < v["t"]["mad"] for v in ok))}
    return out


# ================================================================== 文档
def fmt(x, nd=3):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{x:.{nd}f}"


def pct(x, nd=1):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{100 * x:.{nd}f}%"


FOCUS = ["INTC", "MU", "LITE", "MRVL", "WDC"]


def revision_section(sel, rev, bnp, smh, byname_b, byname, xs, xpool) -> list:
    """§0：v0.3 smearing 修订前后对照（全部数字取自本次运行的表）。"""
    L = []
    rv = sel["v03_smearing_revision"]
    b, a = rv["before_lognorm"], rv["after_duan"]
    L.append("## 0. v0.3 修订：对数偏差修正改为 Duan smearing（事后修订）")
    fb = rev[(rev.h == 21) & (rev["sample"] == "common") & (rev.weighting == "obs") & (rev.method == "F5")].iloc[0]
    L.append(f"- **这是看到核查意见后做的事后修订。** 核查发现 v0.2 的 F5（当时选中的 σ_P 方法）合并偏差比 mean(y)/mean(f) 偏高"
             f"（本次重算修订前口径：h = 21 共同样本 {fb.bias_ratio_before:.3f}），即预测系统性偏低；"
             "原因是 exp(ŷ + ½s²) 假设对数残差正态，而对数 HAR 残差右偏。规格 v0.3 §8 据此把 F5、F7 的修正改为 Duan smearing："
             "预测方差 = exp(ŷ)·S_D，S_D = mean(exp(e))，e 为每次月度重估训练样本（只含目标窗口终点 ≤ 重估日的行）的残差，时点一致。选择规则本身未改。")
    L.append("- 修订前后由本脚本同一次运行算出：修订前口径存为 `vol_forecasts.parquet` 的 F5_lognorm、F7_lognorm，评估与选择用同一种子的季度块自助重跑。"
             "表见 `smearing_revision.csv`（合并）、`bias_by_name_period.csv`（逐名 × 三段）、`smear_factors.csv`（每次重估的 S_D 与 exp(½s²)）。")
    ch = "未改变" if not rv["selection_changed"] else "**改变**"
    L.append(f"- **选择结果{ch}**：σ_P 基准修订前 {b['sigma_p_method']}（次优 {b['second_best']}，相对低 {pct(b['best_vs_second_rel_gain'])}，DM 单侧 p = {fmt(b['best_vs_second_dm_p_one'], 4)}），"
             f"修订后 {a['sigma_p_method']}（次优 {a['second_best']}，相对低 {pct(a['best_vs_second_rel_gain'])}，DM 单侧 p = {fmt(a['best_vs_second_dm_p_one'], 4)}）。"
             f"F7 切换：修订前 {'满足' if b['f7_switch'] else '不满足'}（相对 {b['f7_best_pure_on_subset']} {pct(b['f7_rel_gain'])}，p = {fmt(b['f7_dm_p_one'], 4)}），"
             f"修订后 {'满足' if a['f7_switch'] else '不满足'}（相对 {a['f7_best_pure_on_subset']} {pct(a['f7_rel_gain'])}，p = {fmt(a['f7_dm_p_one'], 4)}）。"
             f"当前筛选方法：{b['current_screening_method']} → {a['current_screening_method']}。"
             f"稳健性（h = 42 / 名字等权 / 只看十四只）最优：修订前 {b['h42_best_pure']} / {b['h21_name_equal_best']} / {b['h21_common14_best']}，"
             f"修订后 {a['h42_best_pure']} / {a['h21_name_equal_best']} / {a['h21_common14_best']}。")
    last = smh[smh.fit_date == smh.fit_date.max()]
    L.append("- smearing 因子（最近一次重估 " + str(pd.Timestamp(smh.fit_date.max()).date()) + "）："
             + "；".join(f"{r.method} h = {int(r.h)} S_D = {r.smear:.3f}，exp(½s²) = {r.exp_half_s2:.3f}（比 {r.ratio:.3f}）" for r in last.itertuples())
             + "。全部重估日的 S_D / exp(½s²)："
             + "；".join(f"{m} h = {int(h)} 中位数 {g.ratio.median():.3f}、范围 [{g.ratio.min():.3f}, {g.ratio.max():.3f}]"
                         for (m, h), g in smh.groupby(["method", "h"])) + "。")
    L.append("")
    L.append("合并（共同样本，观测等权）修订前 → 修订后（只有 F5 变化；其余方法数值相同，名次可能随 F5 移动）：")
    L.append("")
    L.append("| h | 方法 | QLIKE 前 | QLIKE 后 | 偏差比 前 | 偏差比 后 | 名次 前→后 |")
    L.append("|---|---|---|---|---|---|---|")
    r0 = rev[(rev["sample"] == "common") & (rev.weighting == "obs")].sort_values(["h", "qlike_after"])
    for r in r0.itertuples():
        L.append(f"| {r.h} | {r.method} | {r.qlike_before:.4f} | {r.qlike_after:.4f} | {r.bias_ratio_before:.3f} | {r.bias_ratio_after:.3f} | {int(r.rank_before)}→{int(r.rank_after)} |")
    L.append("")
    r7 = rev[(rev["sample"] == "f7_subset") & (rev.weighting == "obs") & rev.method.isin(["F7", "F5"])].sort_values(["h", "method"])
    L.append("F7 子集（观测等权）：" + "；".join(
        f"h = {r.h} {r.method} QLIKE {r.qlike_before:.4f} → {r.qlike_after:.4f}，偏差比 {r.bias_ratio_before:.3f} → {r.bias_ratio_after:.3f}"
        + (f"，相对同子集最佳纯价格方法 {pct(r.rel_gain_vs_best_pure_before)} → {pct(r.rel_gain_vs_best_pure_after)}" if r.method == "F7" else "")
        for r in r7.itertuples()) + "。")
    f7r = rev[(rev.h == 21) & (rev["sample"] == "f7_subset") & (rev.weighting == "obs") & (rev.method == "F7")]
    if len(f7r):
        f7r = f7r.iloc[0]
        if f7r.bias_ratio_before < 1 and f7r.qlike_after > f7r.qlike_before:
            L.append(f"- F7 在修订前已偏高（h = 21 偏差比 {f7r.bias_ratio_before:.3f} < 1），smearing 因子大于 exp(½s²)，把预测进一步抬高，偏差比降到 "
                     f"{f7r.bias_ratio_after:.3f}，QLIKE 变差（{f7r.qlike_before:.4f} → {f7r.qlike_after:.4f}）。规格对 F5、F7 统一改用 smearing，这里照做，"
                     "F7 离切换门槛更远。")
    pp21 = bnp[(bnp.ticker == "POOLED") & (bnp["sample"] == "common") & (bnp.h == 21) & (bnp.method == "F5")].set_index("period").bias_ratio
    L.append(f"- smearing 只消除了一部分低估：F5 合并偏差比 {fb.bias_ratio_before:.3f} → {fb.bias_ratio_after:.3f}（h = 21），仍 > 1。"
             "S_D 用的是训练样本内残差，而预测是样本外的；样本外残差的均值随时期变化（修订后 h = 21 三段偏差比 "
             + "、".join(f"{k} {pp21.get(v, float('nan')):.3f}" for k, v in list(BIAS_PERIODS.items())[:3])
             + "），这部分是水平漂移，不是对数偏差修正能处理的。")
    L.append("")
    L.append("§13.0 三段（按起点；合并、共同样本、观测等权）的偏差比 mean(y)/mean(f)，修订前 F5_lognorm → 修订后 F5，另列 F1 对照：")
    L.append("")
    L.append("| h | 段 | 行数 | F5 偏差比 前 | F5 偏差比 后 | F5 QLIKE 前 | F5 QLIKE 后 | F1 偏差比 |")
    L.append("|---|---|---|---|---|---|---|---|")
    pp = bnp[(bnp.ticker == "POOLED") & (bnp["sample"] == "common")]
    for h in vol.HORIZONS:
        for pn in BIAS_PERIODS.values():
            g = pp[(pp.h == h) & (pp.period == pn)].set_index("method")
            if g.empty:
                continue
            L.append(f"| {h} | {pn} | {int(g.n_obs.iloc[0])} | {g.loc['F5_lognorm', 'bias_ratio']:.3f} | {g.loc['F5', 'bias_ratio']:.3f} | "
                     f"{g.loc['F5_lognorm', 'qlike']:.4f} | {g.loc['F5', 'qlike']:.4f} | {g.loc['F1', 'bias_ratio']:.3f} |")
    L.append("")
    L.append("十四只逐名（h = 21，共同样本）F5 偏差比，修订前 → 修订后；P3 = 2025-01 起的起点。偏差比 > 1 即预测偏低：")
    L.append("")
    L.append("| 名字 | 全期行数 | 全期 前 | 全期 后 | P3 行数 | P3 前 | P3 后 | P3 F1 | F5 逐名 QLIKE 名次 前→后 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    bn = bnp[(bnp.h == 21) & (bnp["sample"] == "common")]
    for t in common.TICKERS14:
        ga = bn[(bn.ticker == t) & (bn.period == "ALL")].set_index("method")
        g3 = bn[(bn.ticker == t) & (bn.period == "P3_2025_2026")].set_index("method")
        if ga.empty:
            L.append(f"| {t} | 0 | — | — | — | — | — | — | — |")
            continue
        rb = byname_b[(byname_b.h == 21) & (byname_b["sample"] == "common") & (byname_b.ticker == t) & (byname_b.method == "F5")]
        ra = byname[(byname.h == 21) & (byname["sample"] == "common") & (byname.ticker == t) & (byname.method == "F5")]
        rk = f"{int(rb['rank'].iloc[0])}→{int(ra['rank'].iloc[0])}" if len(rb) and len(ra) else "—"
        p3 = (f"{int(g3.n_obs.iloc[0])} | {g3.loc['F5_lognorm', 'bias_ratio']:.3f} | {g3.loc['F5', 'bias_ratio']:.3f} | {g3.loc['F1', 'bias_ratio']:.3f}"
              if len(g3) and int(g3.n_obs.iloc[0]) >= BIAS_MIN_OBS else
              (f"{int(g3.n_obs.iloc[0])} | — | — | —" if len(g3) else "0 | — | — | —"))
        if int(ga.n_obs.iloc[0]) < BIAS_MIN_OBS:
            L.append(f"| {t} | {int(ga.n_obs.iloc[0])} | — | — | {p3} | —（行数 < {BIAS_MIN_OBS}） |")
            continue
        mark = "**" if t in FOCUS else ""
        L.append(f"| {mark}{t}{mark} | {int(ga.n_obs.iloc[0])} | {ga.loc['F5_lognorm', 'bias_ratio']:.3f} | {ga.loc['F5', 'bias_ratio']:.3f} | {p3} | {rk} |")
    L.append("")
    pa = pp[(pp.h == 21) & (pp.period == "ALL")].set_index("method")
    p3 = pp[(pp.h == 21) & (pp.period == "P3_2025_2026")].set_index("method")
    und = bn[(bn.period == "P3_2025_2026") & (bn.method == "F5") & bn.ticker.isin(common.TICKERS14)
             & (bn.n_obs >= BIAS_MIN_OBS) & (bn.bias_ratio > BIAS_FLAG)].sort_values("bias_ratio", ascending=False)
    L.append(f"- 读法：修订后合并偏差比 {pa.loc['F5', 'bias_ratio']:.3f}（h = 21 全期），2025–26 段 {p3.loc['F5', 'bias_ratio']:.3f}。"
             + (f"修订后 2025–26 段偏差比仍 > {BIAS_FLAG:.2f}（方差口径）的十四只：" + "、".join(f"{r.ticker} {r.bias_ratio:.2f}" for r in und.itertuples())
                + "。这些名字的 σ_P 在决策卡上应并列 `sigma_current.csv` 的 sigma_P_adjP3（σ_P × √P3 偏差比）与 sigma_sens_hi（候选 σ 上界）。" if len(und) else "")
             + "偏差比是事后的样本均值，不是可直接乘上去的校准因子：三段之间方向不稳定时，放大后的 σ 只作敏感性，不替代 σ_P。")
    L.append("")
    L.append("**ξ 的时点一致版本（xi_pit）同时修正（同样是看到核查意见后的事后修正）**：此前 xi_pit 的去均值用到窗口终点为止的扩展均值，"
             "包含了窗口 (t, t+h] 本身的收益，属前视。现改为只用起点 t 收盘及以前的扩散日收益的扩展均值（≥ "
             f"{xi.PIT_MIN_OBS} 个观测才给值），单元测试验证截断 t 之后的数据不改变 m̄_t，且窗口内收益整体平移只通过分子影响 xi_pit。")
    for h in (20, 40):
        rr = xs[(xs.scope == "POOLED") & (xs.weighting == "name_equal") & (xs.h == h)].set_index("variant")
        if {"xi", "xi_pit"} <= set(rr.index):
            npit = int(xpool[(xpool.h == h)].xi_pit.notna().sum())
            L.append(f"  - h = {h}（名字等权）：xi var {rr.loc['xi', 'var']:.3f}、q99 {rr.loc['xi', 'q99']:.3f}；"
                     f"xi_pit var {rr.loc['xi_pit', 'var']:.3f}、q99 {rr.loc['xi_pit', 'q99']:.3f}（{npit} / {int((xpool.h == h).sum())} 行有值）。")
    L.append("")
    return L


def write_doc(sel, pooled, byname, dms, sc, vrp, xs, xpool, man, fit_date, fchk, rev, bnp, smh, byname_b):
    L = []
    best = sel["sigma_p_method"]
    f7 = sel["f7"]
    L.append("# cc14 扩散波动预测研究（§8）与模型 B 的 ξ 样本池（§4）")
    L.append("")
    L.append(f"生成：`src/cc14/study/vol_study.py`，{man['generated_at']}。本文件所有数字由该脚本从同目录 CSV/JSON 写出，不手工改。规格：`research/cc14/MODEL_SPEC.md` v0.3。")
    L.append("")
    L += revision_section(sel, rev, bnp, smh, byname_b, byname, xs, xpool)
    L.append("## 1. 结论")
    L.append(f"- **σ_P 基准方法 = {best}**（{METHOD_DESC[best]}）。规则：h = 21 共同样本合并 QLIKE 最低的纯价格方法（预先规定）。")
    L.append(f"  - 合并 QLIKE：{best} {fmt(sel['h21_common_qlike'][best], 4)}，次优 {sel['second_best']} {fmt(sel['h21_common_qlike'][sel['second_best']], 4)}；"
             f"差 {fmt(sel['best_minus_second_qlike'], 4)}（季度块自助 95% CI [{fmt(sel['best_minus_second_ci'][0], 4)}, {fmt(sel['best_minus_second_ci'][1], 4)}]），"
             f"相对低 {pct(sel['best_vs_second_rel_gain'])}，DM 单侧 p = {fmt(sel['best_vs_second_dm_p_one'], 4)}。")
    L.append(f"  - 样本：{sel['h21_n_names']} 个名字、{sel['h21_n_obs']} 个 (名字, 起点)、{sel['h21_n_quarters']} 个季度。")
    L.append(f"  - 稳健性：h = 42 最优 {sel['h42_best_pure']}；名字等权最优 {sel['h21_name_equal_best']}；只看十四只最优 {sel['h21_common14_best']}。")
    sw = "满足" if f7["switch"] else "不满足"
    L.append(f"- **F7（IV 组合）切换条件{sw}**：在 F7 子集（{f7['n_names']} 个有 DoltHub IV 的名字、{f7['n_obs']} 行、未来 30 日无财报）上，"
             f"F7 QLIKE {fmt(f7['qlike_F7'], 4)}，同子集最佳纯价格方法 {f7['best_pure_on_subset']} {fmt(f7['qlike_best_pure_on_subset'], 4)}，"
             f"相对低 {pct(f7['rel_gain'])}（CI [{pct(f7['rel_gain_ci'][0])}, {pct(f7['rel_gain_ci'][1])}]；门槛 5%），DM 单侧 p = {fmt(f7['dm_p_one'], 4)}（门槛 0.05）。")
    if f7["switch"]:
        L.append(f"  - 因此**当前筛选**改用 F7（当前 IV30 取各自链的 ATM 期限结构并剔除财报事件方差，且 ln IV30² 须在拟合样本 1–99 百分位内；不满足的名字仍用 {best}）。纯价格方法 {best} 留作敏感性。")
    else:
        L.append(f"  - 因此当前筛选仍用 {best}；F7 数值只作对照。")
    L.append(f"- 模型 B 的 ξ 标准化与 §12 的 R_pool 一律用 {best}（h ≤ 30 用 21 日预测，h > 30 用 42 日预测）。")
    pb = pooled[(pooled.h == 21) & (pooled["sample"] == "common") & (pooled.weighting == "obs") & (pooled.method == best)].bias_ratio.iloc[0]
    bn = byname[(byname.h == 21) & (byname["sample"] == "common") & (byname.method == best) & byname.ticker.isin(common.TICKERS14)]
    hi_bias = bn[(bn.bias_ratio > 1.2) & (bn.n_obs >= 252)].sort_values("bias_ratio", ascending=False)
    low_rank = bn[(bn["rank"] >= 4) & (bn.n_obs >= 252)]
    gap = sc[np.isfinite(sc.iv30_ex)].assign(g=lambda d: d.iv30_ex - d.sigma_P_pure_h21)
    gap_neg = gap[gap.g < 0].sort_values("g")
    gap = gap[gap.g > 0.10].sort_values("g", ascending=False)
    L.append(f"- **偏低提示（影响模型 A）**：{best} 合并偏差比 mean(y)/mean(f) = {pb:.3f}（> 1 即预测偏低）。"
             + ("十四只中偏差比 > 1.2 的：" + "、".join(f"{r.ticker} {r.bias_ratio:.2f}" for r in hi_bias.itertuples()) + "。" if len(hi_bias) else "")
             + ("逐名 QLIKE 排第 4 名及以后的：" + "、".join(f"{r.ticker}（第 {int(r.rank)}）" for r in low_rank.itertuples()) + "。" if len(low_rank) else "")
             + ("当前 σ_P 比剔除财报 IV30 低 10 个百分点以上的：" + "、".join(f"{r.ticker}（{r.sigma_P_pure_h21:.3f} 对 {r.iv30_ex:.3f}）" for r in gap.itertuples()) + "。" if len(gap) else "")
             + ("反过来 σ_P 高于剔除财报 IV30 的：" + "、".join(f"{r.ticker}（{r.sigma_P_pure_h21:.3f} 对 {r.iv30_ex:.3f}）" for r in gap_neg.itertuples()) + "。" if len(gap_neg) else "")
             + "σ_P 偏低会高估卖 call 的 E[X]，下游决策卡应以 F1/F6 与 IV 作敏感性。"
             + ("（IV30 用 ASOF 未复权收盘与逐到期平价远期计算；链文件 underlying_price 偏离收盘 > 0.5% 的 "
                + "、".join(sc[sc.S_dev_warn].ticker) + " 不用该值，见 §5。）" if sc.S_dev_warn.any() else ""))
    L.append(f"- **注意（轻度选择前视）**：{sel['caveat']}")
    L.append("")
    L.append("## 2. 口径")
    L.append("- 日收益：ln(adj_close) 差分；剔除 §5 两日财报窗 d、d+1 与 WDC 2025-02-24（`common.excluded_days`）。样本从 2018-01-01 起（财报日文件从 2018 年开始，此前无法剔除财报日），且不早于 first_valid_date。")
    L.append("- 波动一律 RMS（不去均值），年化 ×252；预测以年化方差存储。目标 y = (t, t+h] 内扩散日 r² 均值 ×252，h ∈ {21, 42}；窗口内扩散日须 ≥ 0.75h。")
    L.append("- 方法：")
    for m in vol.ALL_METHODS:
        L.append(f"  - {m}：{METHOD_DESC[m]}")
    L.append("- 时点一致：F1–F4 在 t 只用 t 及以前的扩散观测；F5–F7 在每月最后一个交易日 m 用扩展窗口重估，训练行只含目标窗口终点 ≤ m 的起点，t 日用 m ≤ t 的最近一次估计。")
    L.append(f"  当前（{common.ASOF.date()}）的 F5–F7 用 {pd.Timestamp(fit_date).date()} 的估计。")
    L.append("- 评估：起点 2020-01-01 至 2026-08-31 的每个交易日（2018–2019 为预热）；损失在方差口径：QLIKE = y/f − ln(y/f) − 1（主），MSE、偏差比 mean(y)/mean(f)（辅）。")
    L.append("- 共同样本：F1–F6 都有值的 (名字, 起点)。F7 子集：另要求 F7 有值（有 DoltHub IV、IV 在拟合样本 1–99 百分位内）且未来 30 个日历日内无财报窗日。")
    L.append("- 显著性：DM 检验对损失差按日期合并（同日各名字求和，观测等权），Newey–West 滞后 h − 1；季度块自助 2000 次，同一季度所有名字、所有日期一起抽。")
    L.append("")
    L.append("## 3. 合并结果（观测等权，共同样本）")
    for h in vol.HORIZONS:
        p = pooled[(pooled.h == h) & (pooled["sample"] == "common") & (pooled.weighting == "obs")].sort_values("qlike")
        L.append(f"### h = {h}（{int(p.n_obs.iloc[0])} 行，{int(p.n_names.iloc[0])} 名，{int(p.n_quarters.iloc[0])} 季度）")
        L.append("| 方法 | QLIKE | 95% CI | 与最佳之差 | 差的 95% CI | MSE | 偏差比 y/f |")
        L.append("|---|---|---|---|---|---|---|")
        for r in p.itertuples():
            L.append(f"| {r.method} | {r.qlike:.4f} | [{r.qlike_ci_lo:.4f}, {r.qlike_ci_hi:.4f}] | {r.diff_vs_best_pure:+.4f} | "
                     f"[{r.diff_ci_lo:+.4f}, {r.diff_ci_hi:+.4f}] | {r.mse:.4f} | {r.bias_ratio:.3f} |")
        L.append("")
    L.append("DM（合并，最佳纯价格方法 a 对其他方法 b；stat < 0 表示 a 更好）：")
    L.append("")
    L.append("| h | a | b | 平均损失差 | DM | 单侧 p | 自助 CI |")
    L.append("|---|---|---|---|---|---|---|")
    d = dms[(dms["sample"] == "common") & (dms.scope == "POOLED")]
    for r in d.itertuples():
        L.append(f"| {r.h} | {r.method_a} | {r.method_b} | {r.mean_diff:+.4f} | {r.dm_stat:.2f} | {r.p_one_a_better:.4f} | [{r.boot_ci_lo:+.4f}, {r.boot_ci_hi:+.4f}] |")
    L.append("")
    L.append("敏感性（h = 21）：")
    for s, w in [("common", "name_equal"), ("common_14", "obs")]:
        p = pooled[(pooled.h == 21) & (pooled["sample"] == s) & (pooled.weighting == w)].sort_values("qlike")
        L.append(f"- {SAMPLES[s]}、{'名字等权' if w == 'name_equal' else '观测等权'}："
                 + "，".join(f"{r.method} {r.qlike:.4f}" for r in p.itertuples()))
    L.append("")
    L.append("分段（h = 21，共同样本，观测等权；段按起点划分，§13.0 三段中第一段从 2020-01 起）：")
    L.append("")
    L.append("| 段 | 行数 | " + " | ".join(f"{m} QLIKE（偏差比）" for m in vol.PRICE_METHODS) + " | 最优 |")
    L.append("|---|---" + "|---" * len(vol.PRICE_METHODS) + "|---|")
    for sp in ["common_P1", "common_P2", "common_P3"]:
        p = pooled[(pooled.h == 21) & (pooled["sample"] == sp) & (pooled.weighting == "obs")].set_index("method")
        if p.empty:
            continue
        cells = " | ".join(f"{p.loc[m, 'qlike']:.4f}（{p.loc[m, 'bias_ratio']:.3f}）" for m in vol.PRICE_METHODS)
        L.append(f"| {SAMPLES[sp].split('，')[1]} | {int(p.n_obs.iloc[0])} | {cells} | {p.qlike.idxmin()} |")
    L.append("")
    L.append(f"偏差比 = mean(y)/mean(f)，> 1 表示预测偏低。{best} 在全样本的偏差比为 "
             f"{pooled[(pooled.h == 21) & (pooled['sample'] == 'common') & (pooled.weighting == 'obs') & (pooled.method == best)].bias_ratio.iloc[0]:.3f}"
             f"（波动口径约低 {pct(math.sqrt(pooled[(pooled.h == 21) & (pooled['sample'] == 'common') & (pooled.weighting == 'obs') & (pooled.method == best)].bias_ratio.iloc[0]) - 1)}）。"
             "QLIKE 对低估的惩罚重于高估，但它按比例误差计分，均值口径的偏低仍可能存在；模型 A 直接用 σ_P，偏低会使卖出 call 看起来更划算，下游须按偏差比做敏感性。")
    L.append("")
    L.append(f"十四只逐名（h = 21，共同样本；逐名最优只作参考，规则按合并结果选 {best}；DM 双侧 p 为 {best} 对该名最优方法）：")
    L.append("")
    L.append(f"| 名字 | 行数 | 逐名最优 | 其 QLIKE | {best} QLIKE | {best} 名次 | {best} 偏差比 | DM 双侧 p |")
    L.append("|---|---|---|---|---|---|---|---|")
    bn = byname[(byname.h == 21) & (byname["sample"] == "common") & byname.ticker.isin(common.TICKERS14)]
    for t in common.TICKERS14:
        g = bn[bn.ticker == t].set_index("method")
        if g.empty:
            L.append(f"| {t} | 0 | — | — | — | — | — | — |")
            continue
        nb = g.qlike.idxmin()
        dd = dms[(dms.h == 21) & (dms["sample"] == "common") & (dms.scope == t) & (dms.method_a == best) & (dms.method_b == nb)]
        pv = f"{dd.p_two.iloc[0]:.3f}" if len(dd) else "—"
        L.append(f"| {t} | {int(g.n_obs.iloc[0])} | {nb} | {g.loc[nb, 'qlike']:.3f} | {g.loc[best, 'qlike']:.3f} | {int(g.loc[best, 'rank'])} | {g.loc[best, 'bias_ratio']:.3f} | {pv} |")
    L.append("")
    L.append("## 4. F7 子集")
    for h in vol.HORIZONS:
        p = pooled[(pooled.h == h) & (pooled["sample"] == "f7_subset") & (pooled.weighting == "obs")].sort_values("qlike")
        if p.empty:
            continue
        L.append(f"- h = {h}（{int(p.n_obs.iloc[0])} 行，{int(p.n_names.iloc[0])} 名）：" + "，".join(f"{r.method} {r.qlike:.4f}" for r in p.itertuples())
                 + f"；F7 相对同子集最佳纯价格方法 {p.best_pure.iloc[0]} 低 {pct(float(p[p.method == 'F7'].rel_gain_vs_best_pure.iloc[0]))}。")
    al = man["dolthub_alignment"]["_summary"]
    L.append(f"- DoltHub 日期对齐：{al['n_names']} 个名字中有 {al['n_names_t_minus_1_closer']} 个的 hv_30d 与本地截至 t−1 的 21 日波动更接近（见 run_manifest.json `dolthub_alignment`），"
             "说明标为 t 的快照可能对应前一交易日收盘；F7 在 t 使用它不会前视，只会略滞后。")
    L.append("- DoltHub IV 覆盖：十四只中只有 INTC、MU、LITE（2019 起）与 MRVL（2026-07 起）；其余为同业池。FORM WDC MXL ENTG 的 IV 历史"
             + ("已用 `data/cc14/raw/dolthub/`。" if man["cc14_dolthub_complete"] else "在 `data/cc14/raw/dolthub/` 下载未完成（无 `_COMPLETE.json`），本次未用。"))
    L.append("")
    L.append(f"## 5. 当前 σ（{common.ASOF.date()}，年化）")
    L.append(f"完整表见 `sigma_current.csv`（每种方法 h = 21、42 各一列，另有 IV30、百分位与标记）。σ_P 方法：{', '.join(sorted(set(sc.sigma_P_method_h21)))}。")
    L.append("")
    L.append("| 名字 | 扩散观测 | F1 | " + " | ".join(f"{m}" for m in vol.PRICE_METHODS[1:]) + " | F7 | σ_P h21 | σ_P h42 | IV30 剔除财报 | IV30 原始 | 标记 |")
    L.append("|---|---" + "|---" * (len(vol.PRICE_METHODS) + 6) + "|")
    for r in sc.itertuples():
        vals = " | ".join(fmt(getattr(r, f"sigma_{m}_h21")) for m in vol.ALL_METHODS)
        L.append(f"| {r.ticker} | {r.n_obs} | {vals} | {fmt(r.sigma_P_h21)} | {fmt(r.sigma_P_h42)} | {fmt(r.iv30_ex)} | {fmt(r.iv30_raw)} | {r.flags or '—'} |")
    L.append("")
    L.append(f"逐名分段偏差比与敏感性（h = 21；{best} 与 F1 在共同样本上的 mean(y)/mean(f)，行数 < {BIAS_MIN_OBS} 不给值；"
             f"粗体为 {'、'.join(FOCUS)}；h = 42 与各段行数见 `sigma_current.csv` 的 bias_P_h42_*、n_bias_*）：")
    L.append("")
    L.append(f"| 名字 | P1 | P2 | P3（2025–26） | 全期 | F1 P3 | σ_P h21 | σ_P×√P3 偏差比 | 修订前 σ_P | 候选 σ 下界（来源） | 候选 σ 上界（来源） |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in sc.itertuples():
        mk = "**" if r.ticker in FOCUS else ""
        L.append(f"| {mk}{r.ticker}{mk} | {fmt(r.bias_P_h21_P1, 2)} | {fmt(r.bias_P_h21_P2, 2)} | {fmt(r.bias_P_h21_P3, 2)}"
                 + ("↑" if r.underfc_P3_h21 else "") + f" | {fmt(r.bias_P_h21_ALL, 2)} | {fmt(r.bias_F1_h21_P3, 2)} | {fmt(r.sigma_P_pure_h21)} | "
                 f"{fmt(r.sigma_P_adjP3_h21)} | {fmt(r.sigma_P_lognorm_h21)} | {fmt(r.sigma_sens_lo_h21)}（{r.sigma_sens_lo_src_h21}） | "
                 f"{fmt(r.sigma_sens_hi_h21)}（{r.sigma_sens_hi_src_h21}） |")
    L.append("")
    L.append(f"↑ = P3 偏差比 > {BIAS_FLAG:.2f}（列 `underfc_P3_h21`）。候选 σ = {{σ_P, σ_P×√P3 偏差比, F1, F6, 剔除财报 IV30}}，"
             "列 `sigma_sens_lo/hi_h21/h42` 与 `*_src`；修订前 σ_P = 同一方法用 exp(½s²) 修正的值（`sigma_P_lognorm_h21/h42`）。")
    L.append("")
    L.append("说明：")
    L.append("- 表中 F1–F7 为 h = 21。F7 用当前链的剔除财报 ATM IV30（mid 价反解 Black IV，k = ln(K/F) = 0 处插值；财报前到期定扩散方差，第一个财报后到期减去它得到事件方差；无财报前到期时对财报后到期做 w = σ_d²T + σ_E² 回归）。")
    L.append("- 远期与现价：参考现价取 ASOF 的未复权收盘（`prices_daily.csv` close_raw，§1、§13.1 口径）；每个到期的远期取近平值（|K/S − 1| < 10%）"
             "成对 mid 的 K + e^{rT}(C − P) 中位数（报价自身隐含的远期，已含股息与借券成本），与收盘价远期偏离 > 2% 或无成对报价时退回收盘价远期。"
             "不用链文件的 underlying_price：它只作 §1 核对。")
    w = sc[sc.S_dev_warn]
    if len(w):
        L.append("- **§1 报警（链文件现价陈旧）**：" + "；".join(
            f"{r.ticker} underlying_price {r.S_chain:.2f}，未复权收盘 {r.S_close_raw:.2f}（{100 * r.S_dev:+.1f}%），平价现价 {r.S_parity:.2f}（{100 * r.S_parity_dev:+.1f}%）"
            for r in w.itertuples())
            + "。期权报价隐含的平价现价与收盘一致、与 underlying_price 不一致，因此 underlying_price 是陈旧值。"
            + "若按它定远期（旧做法，列 `iv30_ex_chainS`），剔除财报 IV30 为："
            + "、".join(f"{r.ticker} {r.iv30_ex_chainS:.3f}（现值 {r.iv30_ex:.3f}，{100 * (r.iv30_ex_chainS - r.iv30_ex):+.1f} 个波动点）" for r in w.itertuples())
            + "（远期偏低时虚值一侧选错、put 换算 call 带入远期误差）。下游凡用链文件 S 定价的（模型 A、筛选、决策卡），这些名字须改用收盘价。")
    ok = sc[~sc.S_dev_warn & np.isfinite(sc.S_parity_dev)]
    if len(ok):
        L.append(f"- 其余名字平价现价与收盘的偏离在 [{100 * ok.S_parity_dev.min():+.2f}%, {100 * ok.S_parity_dev.max():+.2f}%] 之内（列 `S_parity_dev`）。")
    L.append("- 链的 IV（本项目抓取的 09-25 报价）与 DoltHub iv_30d（F7 的拟合口径）来源不同，F7 的当前值含这一口径差。")
    L.append("- 短历史名字的 F6 参数可能借用同业合并参数，见标记列。")
    bor = sc[sc.f5_fe_borrowed]
    if len(bor):
        L.append("- **F5 固定效应的收缩估计**（§8 未规定，本研究的选择；规则见第 8 节）：当前 "
                 + "；".join(f"{r.ticker} 先验 {r.f5_fe_prior_h21}、本名数据权重 h21 {r.f5_fe_w_h21:.2f} / h42 {r.f5_fe_w_h42:.2f}，"
                             f"σ_F5 h21 = {r.sigma_F5_h21:.3f}（旧规则借全池中位数为 {r.sigma_F5_fe_poolmed_h21:.3f}），"
                             f"h42 = {r.sigma_F5_h42:.3f}（旧 {r.sigma_F5_fe_poolmed_h42:.3f}）；F1 {r.sigma_F1_h21:.3f}、F6 {r.sigma_F6_h21:.3f}、剔除财报 IV30 {fmt(r.iv30_ex)}"
                             for r in bor.itertuples())
                 + "。本名数据权重很低，σ_P 主要由类比组先验决定，不确定性大；下游对这些名字宜同时看 F1、F6 与 IV30 的敏感性。")
    L.append("")
    L.append("## 6. 波动风险溢价（VRP）历史")
    L.append("IV30（DoltHub）减随后 21 个交易日已实现波动（剔除财报日），只取未来 30 日无财报的起点；vol 点（0.05 = 5 个百分点）。完整表（含逐名、含财报口径）见 `vrp_history.csv`。")
    L.append("")
    L.append("| 名字 | 段 | 行数 | IV30 均值 | 实现均值 | VRP 均值 | 95% CI | IV>RV 比例 |")
    L.append("|---|---|---|---|---|---|---|---|")
    v = vrp[(vrp["sample"] == "no_event_30") & (vrp.ticker.isin(["POOLED"] + common.TICKERS14))]
    for r in v.itertuples():
        L.append(f"| {r.ticker} | {r.period} | {r.n_obs} | {r.iv30_mean:.3f} | {r.rv_mean:.3f} | {r.vrp_mean:+.3f} | "
                 f"[{fmt(r.vrp_ci_lo)}, {fmt(r.vrp_ci_hi)}] | {r.frac_iv_above_rv:.2f} |")
    L.append("")
    L.append("## 7. 模型 B 的 ξ 样本池")
    L.append(f"- 文件 `data/cc14/model/xi_pool.parquet`：{len(xpool)} 行，{xpool.ticker.nunique()} 个名字，h ∈ {{{', '.join(str(h) for h in sorted(xpool.h.unique()))}}}；"
             f"起点 {xpool.t.min().date()} 至 {xpool.t.max().date()}。标准化用 {best}。")
    L.append(f"- 列：ticker, t, t_end, h, h_eff, xi（名字全样本均值去均值，基准）, xi_raw（不去均值）, xi_pit（起点 t 收盘及以前的扩展均值去均值，≥ {xi.PIT_MIN_OBS} 个观测，回测用）, m_pit（其所用均值）, sigma_hat, sigma_h, sigma_fe_borrowed, w（名字等权 × 名字内观测等权）。")
    L.append("- 历史决策日只取 t_end ≤ 决策日的行（`xi.pool_asof`）。")
    L.append("- 解读：σ̂ 的水平偏差以第 3 节的偏差比为准；ξ 的离散度还包含名字内的漂移波动，不能直接读作 σ̂ 低估。")
    L.append("")
    L.append("合并（名字等权，xi）与 N(0,1) 对照（N(0,1)：var 1、q90 1.282、q95 1.645、q99 2.326、q99.5 2.576）：")
    L.append("")
    L.append("| h | 名字数 | 观测 | var [CI] | q95 [CI] | q99 [CI] | q99.5 [CI] |")
    L.append("|---|---|---|---|---|---|---|")
    x = xs[(xs.scope == "POOLED") & (xs.variant == "xi") & (xs.weighting == "name_equal")]
    for r in x.itertuples():
        L.append(f"| {r.h} | {r.n_names} | {r.n_obs} | {r.var:.3f} [{r.var_lo:.3f}, {r.var_hi:.3f}] | {r.q95:.3f} [{r.q95_lo:.3f}, {r.q95_hi:.3f}] | "
                 f"{r.q99:.3f} [{r.q99_lo:.3f}, {r.q99_hi:.3f}] | {r.q995:.3f} [{r.q995_lo:.3f}, {r.q995_hi:.3f}] |")
    L.append("")
    L.append("逐名、不去均值版本（xi_raw）、时点一致版本（xi_pit，缺值行剔除）、观测等权版本见 `xi_summary.csv`（CI 用 (名字, 季度) 块自助 2000 次；逐名按季度块）。")
    L.append("")
    fb = xpool[xpool.sigma_fe_borrowed]
    L.append(f"σ̂ 来自 F5 收缩固定效应（训练行 < {vol.F5_FE_MIN_ROWS}）的行：列 `sigma_fe_borrowed` = True，共 {len(fb)} 行"
             f"（{100 * len(fb) / len(xpool):.1f}%），名字 {', '.join(sorted(fb.ticker.unique()))}。它们保留在基准池中、权重不变；"
             "`xi_summary.csv` 另给剔除它们的合并统计（scope = POOLED_OWN_FE）。h = 20、40 的对照：")
    L.append("")
    L.append("| h | 口径 | 观测 | var [CI] | q99 [CI] | 这些行在名字等权下的权重和 |")
    L.append("|---|---|---|---|---|---|")
    for h in (20, 40):
        wb = float(xpool[(xpool.h == h) & xpool.sigma_fe_borrowed].w.sum())
        for scope, lab in [("POOLED", "基准（含）"), ("POOLED_OWN_FE", "剔除")]:
            r = xs[(xs.scope == scope) & (xs.variant == "xi") & (xs.weighting == "name_equal") & (xs.h == h)]
            if r.empty:
                continue
            r = r.iloc[0]
            L.append(f"| {h} | {lab} | {int(r.n_obs)} | {r['var']:.3f} [{r.var_lo:.3f}, {r.var_hi:.3f}] | {r.q99:.3f} [{r.q99_lo:.3f}, {r.q99_hi:.3f}] | "
                     + (f"{wb:.3f}" if scope == "POOLED" else "—") + " |")
    L.append("")
    vb = xpool[xpool.h == 20].groupby(["ticker", "sigma_fe_borrowed"]).xi.agg(["var", "size"]).reset_index()
    vb = vb[vb.ticker.isin(fb.ticker.unique())]
    L.append("逐名 h = 20 的 var(ξ)（收缩行 / 自有 FE 行，括号内为行数；重叠窗口，独立信息约为行数 / 20）："
             + "；".join(f"{tk} " + " / ".join(
                 (f"{g[g.sigma_fe_borrowed == fl]['var'].iloc[0]:.2f}（{int(g[g.sigma_fe_borrowed == fl]['size'].iloc[0])}）"
                  if (g.sigma_fe_borrowed == fl).any() else "—") for fl in (True, False))
                 for tk, g in vb.groupby("ticker")) + "。")
    L.append("")
    L.append("## 8. 偏离与局限")
    for d_ in DEVIATIONS:
        L.append(f"- {d_}")
    ck = fchk[(fchk["sample"] == "eval") & (fchk.ticker == "POOLED")]
    if len(ck):
        L.append("- F5 收缩固定效应与旧规则的对照（`f5_fe_rule_check.csv`，评估期内无自有 FE 的行，观测等权）："
                 + "；".join(f"h = {r.h}（{r.n_obs} 行，本名数据平均权重 {r.fe_w_mean:.2f}）QLIKE {r.qlike_shrunk:.3f} 对 {r.qlike_poolmed:.3f}，"
                             f"偏差比 {r.bias_shrunk:.2f} 对 {r.bias_poolmed:.2f}" for r in ck.itertuples())
                 + "。新规则在这些行上 QLIKE 更低、偏差比更接近 1，但偏差比仍 > 1（预测仍偏低），且这些行只来自 "
                 + "、".join(sorted(set(fchk[(fchk["sample"] == "eval") & (fchk.ticker != "POOLED")].ticker)))
                 + " 的上市初期，"
                 "独立信息少（重叠窗口），不能据此认为收缩规则已充分校准；这些名字的 σ_P 应视为不确定性较大的估计。")
    L.append("")
    L.append("## 9. 文件与复算")
    L.append("- `forecast_eval_pooled.csv`：合并 QLIKE/MSE/偏差比与 CI（sample × weighting × h × method）。")
    L.append("- `forecast_eval_by_name.csv`：逐名。`dm_tests.csv`：DM 检验（合并与逐名）。`selection.json`：选择结果。")
    L.append("- `sigma_current.csv`、`vrp_history.csv`、`xi_summary.csv`、`f5_fe_rule_check.csv`（F5 收缩 FE 与旧规则对照）；`run_manifest.json`（输入 sha256、参数、时间）。")
    L.append("- v0.3 修订对照：`smearing_revision.csv`（合并，修订前后并列）、`bias_by_name_period.csv`（逐名 × 三段 × h 的偏差比与 QLIKE，含 F5_lognorm、F7_lognorm）、`smear_factors.csv`；`selection.json` 的 `v03_smearing_revision`。")
    L.append("- 预测缓存 `data/cc14/model/vol_forecasts.parquet`（回测接口 `vol.forecast_var`、`vol.sigma_hat`、`vol.sigma_series`、`vol.pit_sigma_frame`，签名见 `src/cc14/model/vol.py` 模块说明）；系数 `data/cc14/model/vol_fit_params.csv`（含每次重估的 smear 与 s2）。")
    L.append("- 复算：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/study/vol_study.py`；测试：`python3 -W ignore -m unittest discover -s src/cc14/study/tests -v`。")
    (OUT / "VOL_STUDY.md").write_text("\n".join(L) + "\n", encoding="utf-8")


METHOD_DESC = {
    "F1": "½(RV20 + RV63)，旧口径（先平均波动再平方）",
    "F2": "RV20",
    "F3": "RV63",
    "F4": "EWMA，λ = 0.94（前 20 个观测均值初始化）",
    "F5": "对数 HAR，日方差 = 隔夜² + Garman–Klass，面板名字固定效应，预测 = exp(ŷ)·S_D（Duan smearing，v0.3；v0.2 为 exp(ŷ + ½s²)）；目标为收盘对收盘已实现方差",
    "F6": "GARCH(1,1) 零均值，逐名 MLE（≥ 500 个扩散观测），不足时用同业合并的 α、β 并按本名样本方差定标",
    "F7": "ln y = a + b·ln IV30² + c·ln F1²，面板合并（无固定效应），只用未来 30 日无财报的起点拟合，预测 = exp(ŷ)·S_D（v0.3）；ln IV30² 须在拟合样本 1–99 百分位内",
}

DEVIATIONS = [
    "样本从 2018-01-01 起：`data/cc14/earnings_dates.csv` 从 2018 年开始，2016–2017 的日收益无法剔除财报日，因此不用（§8 写的是 2019 预热，这里 2018–2019 都是预热）。",
    "RV20、RV63 取截至 t 的最近 20、63 个扩散观测（跳过财报日，而不是日历上最近 20、63 个交易日中剔除后的剩余）。",
    "F5 的目标用收盘对收盘的已实现扩散方差（即评估目标），回归元用隔夜² + GK；名字固定效应吸收两者的水平差。",
    "F5 新上市/复牌名字的固定效应（§8 未规定）：训练行 < 126 的名字不进面板（斜率只由有自有 FE 的名字估计），其 a_i 用经验贝叶斯收缩："
    "a_i = w·ā_own + (1 − w)·a_prior。ā_own = 本名训练行（t_end ≤ 重估日）残差 ln y − Xb 的均值，本名行数 ≥ 22 才用，否则 w = 0；"
    "w = n_eff/(n_eff + k)，n_eff = 本名行数 / h（重叠窗口折算为独立窗口），k = s²/τ²（s² 为面板残差方差，τ² 为自有 FE 的截面方差）。"
    "a_prior：CBRS、NBIS、TEM、CRWV 取 max(NBIS/CRWV/TEM 中已有自有 FE 者（不含本名）的中位数, 全池中位数)，仿 §5(b) 的类比组；其余名字取全池中位数。"
    "理由：全池中位数由大盘与模拟芯片股主导，直接借用会把新上市高波动名字的 σ̂ 压低"
    "（旧规则下 CBRS 的当前 σ_F5 低于 F1、F6 与剔除财报 IV30，数字见第 5 节）。旧规则的预测另存为 `vol_forecasts.parquet` 的 F5_fe_poolmed 与 sigma_current 的 sigma_F5_fe_poolmed_h21/h42；"
    "两规则在这些行上的样本外 QLIKE 与偏差比见 `f5_fe_rule_check.csv`。该规则是看到核查意见（2026-09-28）后改定的，属事后修改，已在 2018–2026 的全部借用行上对照新旧规则。",
    "F6 的同业合并参数：各名字按本名样本均方标准化后共用 α、β（方差定标）。§8 只写'同业池合并参数'，未规定合并方式。",
    "F7 为面板合并、无名字固定效应（§8 只写'面板合并估计'）；这样才能用于没有 DoltHub IV 历史的名字。1–99 百分位限制在历史评估中也逐起点应用（F7 超出范围的起点视为无值）。",
    "F5–F7 每月最后一个交易日重估；ASOF（2026-09-25）当月未结束，当前值用 2026-08-31 的估计。",
    "DM 的合并版本按日期把各名字的损失差求和后做 Newey–West（观测等权，与合并 QLIKE 一致），而不是先对每日求截面平均。",
    "xi_pool 另存 xi_pit（按起点 t 收盘及以前的扩散日收益的扩展均值去均值，至少 63 个观测，列 m_pit 为所用均值），供回测时点一致使用；§4 的 xi 列按规格用名字全样本均值。"
    "§4 写'只用 t 以前的扩展均值'：本研究把 t 当日收益（t 收盘已知，σ̂_t 也用到它）算作 t 以前，窗口 (t, t+h] 内的收益一律不用。"
    "v0.2 构建时 xi_pit 用到窗口终点为止的均值（含窗口本身，前视），核查指出后修正。",
    "Duan smearing 的残差 e 取每次重估的面板训练残差（F5：自有 FE 名字的组内残差；F7：合并回归残差），不含训练行 < 126 的收缩 FE 名字；"
    "这些名字与旧规则 F5_fe_poolmed 用同一个 S_D。smearing 用样本内残差，未做样本外（留一）修正。",
    f"sigma_current.csv 的逐名分段偏差比（bias_P_h*_P1/P2/P3/ALL）按起点分段，只用共同样本，行数 < {BIAS_MIN_OBS} 为空；"
    f"underfc_P3 的门槛 {BIAS_FLAG}（方差口径）与 sigma_P_adjP3 = σ_P × √P3 偏差比 是本研究为下游决策卡定的敏感性口径，规格未规定。",
    "IV30 剔除财报用日历年口径的总方差 w = IV²·T（与 DoltHub iv_30d 同为日历口径）；到期落在 [d, d+1) 的不用，第二次财报之后的到期不用。",
    "当前 IV30 的参考现价一律用 ASOF 未复权收盘（v0.3 §1 口径），逐到期平价远期定 F；链文件 underlying_price 只作 > 0.5% 报警核对"
    "（sigma_current 列 S_chain、S_close_raw、S_parity、S_dev_warn）。v0.2 构建时 8 只 Cboe 链存的是盘前现价、与收盘相差数个百分点；"
    "`fetch_chains.py` 修正后链文件已重建，现值见第 5 节。",
]


# ================================================================== 主程序
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    a = ap.parse_args()
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    vol.MODEL_DIR.mkdir(parents=True, exist_ok=True)

    panel, iv, evd = vol.load_inputs()
    print(f"[vol_study] inputs: {len(panel)} names, IV for {sorted(iv)}", flush=True)
    fc, params = vol.build_forecasts(panel, iv, evd, verbose=True)
    fc.to_parquet(vol.FORECAST_CACHE, index=False)
    params.to_csv(vol.FIT_PARAMS, index=False)
    tg = vol.all_targets(panel)
    print(f"[vol_study] forecasts {fc.shape} ({time.time() - t0:.0f}s)", flush=True)

    E = eval_table(fc, tg)
    pooled, byname, dms = evaluate(E, a.n_boot, rng)
    pooled.to_csv(OUT / "forecast_eval_pooled.csv", index=False)
    byname.to_csv(OUT / "forecast_eval_by_name.csv", index=False)
    dms.to_csv(OUT / "dm_tests.csv", index=False)
    sel = select(pooled, dms)
    print(f"[vol_study] best = {sel['sigma_p_method']}, F7 switch = {sel['f7']['switch']} ({time.time() - t0:.0f}s)", flush=True)
    # ---- v0.3 修订对照：修订前口径（exp(½s²)）用同一种子的自助抽样重跑评估与选择
    Eb = eval_table(lognorm_fc(fc), tg)
    pooled_b, byname_b, dms_b = evaluate(Eb, a.n_boot, np.random.default_rng(SEED))
    sel_b = select(pooled_b, dms_b)
    rev = revision_table(pooled, pooled_b)
    rev.to_csv(OUT / "smearing_revision.csv", index=False)
    bnp = bias_by_name_period(E)
    bnp.to_csv(OUT / "bias_by_name_period.csv", index=False)
    smh = smear_history(params)
    smh.to_csv(OUT / "smear_factors.csv", index=False)
    before, after = selection_brief(sel_b), selection_brief(sel)
    sel["v03_smearing_revision"] = {
        "note": "v0.3：F5、F7 的对数偏差修正由 exp(½s²) 改为 Duan smearing S_D = mean(exp(e))。"
                "该修订是在看到核查意见（F5 合并偏差比约 1.12）之后做的，属事后修订；选择规则未改，按同一规则重新选择。",
        "before_lognorm": before, "after_duan": after,
        "selection_changed": before["sigma_p_method"] != after["sigma_p_method"],
        "f7_switch_changed": before["f7_switch"] != after["f7_switch"],
        "screening_method_changed": before["current_screening_method"] != after["current_screening_method"]}
    print(f"[vol_study] before: best = {sel_b['sigma_p_method']}, F7 switch = {sel_b['f7']['switch']} ({time.time() - t0:.0f}s)", flush=True)

    sc, fit_date = sigma_current(fc, tg, params, sel, bnp)
    sc.to_csv(OUT / "sigma_current.csv", index=False)
    fchk = fe_rule_check(fc, tg)
    fchk.to_csv(OUT / "f5_fe_rule_check.csv", index=False)
    vrp = vrp_history(fc, tg, panel, a.n_boot, rng)
    vrp.to_csv(OUT / "vrp_history.csv", index=False)

    xpool = xi.build_pool(panel, fc, sel["xi_sigma_method"])
    xpool.to_parquet(xi.XI_POOL, index=False)
    print(f"[vol_study] xi pool {xpool.shape} ({time.time() - t0:.0f}s)", flush=True)
    xs = xi.summarize(xpool, n_boot=a.n_boot, seed=SEED)
    # 敏感性：剔除 σ̂ 来自收缩固定效应（训练行 < 126）的行后的合并统计
    xo = xpool[~xpool.sigma_fe_borrowed]
    xs_o = xi.summarize(xi.add_weights(xo.drop(columns="w")), n_boot=a.n_boot, seed=SEED)
    xs_o = xs_o[xs_o.scope == "POOLED"].assign(scope="POOLED_OWN_FE")
    xs = pd.concat([xs, xs_o], ignore_index=True)
    xs.to_csv(OUT / "xi_summary.csv", index=False)
    sel["xi_pool_rows"] = int(len(xpool))
    sel["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (OUT / "selection.json").write_text(json.dumps(sel, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[vol_study] xi summary ({time.time() - t0:.0f}s)", flush=True)

    ivsrc = vol.iv_sources()
    inputs = [common.CC / f for f in ["prices_daily.csv", "trading_calendar.csv", "ticker_meta.csv", "earnings_dates.csv", "dividends.csv"]]
    inputs += [common.DATA / "aux" / "dtb3_daily.csv"] + list(ivsrc.values()) + [common.CHAIN_PATHS[t] for t in common.TICKERS14]
    inputs += [ROOT / "src" / "cc14" / "model" / f for f in ["common.py", "core.py", "vol.py", "xi.py"]] + [Path(__file__)]
    outputs = [OUT / f for f in ["forecast_eval_pooled.csv", "forecast_eval_by_name.csv", "dm_tests.csv", "selection.json",
                                 "sigma_current.csv", "vrp_history.csv", "xi_summary.csv", "f5_fe_rule_check.csv",
                                 "smearing_revision.csv", "bias_by_name_period.csv", "smear_factors.csv"]]
    outputs += [vol.FORECAST_CACHE, vol.FIT_PARAMS, xi.XI_POOL]
    man = {
        "script": rel(Path(__file__)), "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "params": {"sample_start": str(vol.SAMPLE_START.date()), "eval": [str(EVAL_START.date()), str(EVAL_END.date())],
                   "horizons": list(vol.HORIZONS), "ewma_lambda": vol.EWMA_LAMBDA, "garch_min_obs": vol.GARCH_MIN_OBS,
                   "f5_fe_min_rows": vol.F5_FE_MIN_ROWS, "f5_fe_own_min": vol.F5_FE_OWN_MIN,
                   "f5_analog_set": list(vol.F5_ANALOG_SET), "f5_analog_targets": list(vol.F5_ANALOG_TARGETS), "f7_pct": list(vol.F7_PCT), "event_lookahead_days": vol.EVENT_LOOKAHEAD_DAYS,
                   "target_min_frac": vol.TARGET_MIN_FRAC, "n_boot": a.n_boot, "seed": SEED, "f7_rel_gain": F7_REL_GAIN, "f7_p": F7_P,
                   "xi_h_grid": list(xi.XI_H_GRID), "xi_entry_lag": xi.ENTRY_LAG, "asof": str(common.ASOF.date()),
                   "f5_f7_fit_date_for_asof": str(pd.Timestamp(fit_date).date()),
                   "iv30_spot": "close_raw(ASOF)", "iv30_forward": "parity", "par_band": vol.PAR_BAND,
                   "par_max_dev": vol.PAR_MAX_DEV, "s_dev_warn": vol.S_DEV_WARN,
                   "log_bias_correction": "duan_smearing (v0.3); before = exp(0.5*s2) (v0.2)",
                   "xi_pit_mean": "expanding mean of diffusion returns through t (window start), min obs",
                   "xi_pit_min_obs": xi.PIT_MIN_OBS, "bias_min_obs": BIAS_MIN_OBS, "bias_flag": BIAS_FLAG},
        "cc14_dolthub_complete": (vol.IV_DIR_CC14 / "_COMPLETE.json").exists(),
        "iv_tickers": sorted(ivsrc),
        "dolthub_alignment": dolthub_alignment(panel),
        "inputs": {rel(p): sha256(p) for p in inputs if Path(p).exists()},
        "runtime_s": round(time.time() - t0, 1),
    }
    write_doc(sel, pooled, byname, dms, sc, vrp, xs, xpool, man, fit_date, fchk,
              rev=rev, bnp=bnp, smh=smh, byname_b=byname_b)
    outputs.append(OUT / "VOL_STUDY.md")
    man["outputs"] = {rel(p): sha256(p) for p in outputs}
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[vol_study] done ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
