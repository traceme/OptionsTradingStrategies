"""cc14 §4：模型 B 的 ξ 样本池（以 §8 最佳纯价格方法标准化的经验分布）。

构造（§4）
- 分子：名字 i、起点 t、网格 h ∈ {10,…,50}：窗口 (t, t+h]（该名字的 h 个交易日）内非财报日的日对数收益
  减去名字均值 m̄ 后求和。m̄ = 该名字样本期（2018 起、first_valid 起，至 ASOF）全部扩散日收益的均值。
  另存：不去均值的 xi_raw（敏感性），以及时点一致的 xi_pit（回测用）：
    xi_pit 的均值 m̄_t = 起点 t 收盘及以前（即窗口 (t, t+h] 开始之前）全部扩散日收益的扩展均值，
    扩散观测 ≥ PIT_MIN_OBS（63）才给值，否则 xi_pit = nan。窗口内与窗口之后的收益一律不进入 m̄_t（§4"回测中只用 t 以前的扩展均值"）。
    （v0.3 修正：此前的 xi_pit 用到窗口终点为止的扩展均值，包含窗口本身的收益，属前视；是看到核查意见后修正的。）
- 标准化：ξ = 分子 / (σ̂_t·√(h_eff/252))，σ̂_t = 最佳纯价格方法在 t 的预测；h ≤ 30 用 21 日预测，h > 30 用 42 日预测。
  h_eff = 窗口内扩散日个数（须 ≥ 0.75h）。
- 样本池：十四只 + 同业池，起点 t ≥ 2018-01-01，且 t ≥ first_valid 之后第 63 个交易日；σ̂_t 缺失的起点不进入。
- 权重 w：同一 h 内名字等权、名字内按观测等权（Σw = 1）。按观测等权作敏感性（summary 中给出）。
- 历史决策日使用时只取 t_end ≤ 决策日的行，并在子集内重新归一权重。

输出列：ticker, t, t_end, h, h_eff, xi, xi_raw, xi_pit, m_pit, sigma_hat, sigma_h, sigma_fe_borrowed, w。
m_pit = xi_pit 所用的 m̄_t（日对数收益）。
sigma_fe_borrowed = True：该行 σ̂ 来自训练行 < 126 的名字（F5 固定效应为收缩估计，见 vol.f5_fe_prior）。
这些行保留在基准池中（权重不变）；summary 另报剔除它们的合并统计（scope = POOLED_OWN_FE）作敏感性。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, vol  # noqa: E402

XI_H_GRID = core.XI_H_GRID
ENTRY_LAG = 63                  # 上市或复牌满 63 个交易日后进入
PIT_MIN_OBS = 63                # xi_pit 的扩展均值至少 63 个扩散观测（截至起点 t）
POOL_START = vol.SAMPLE_START
XI_POOL = vol.MODEL_DIR / "xi_pool.parquet"
QS = (0.90, 0.95, 0.99, 0.995)
VARIANTS = ("xi", "xi_raw", "xi_pit")   # xi_pit 缺值（扩展均值观测 < 63）的行在该变体中剔除


def entry_date(ticker: str) -> pd.Timestamp:
    """first_valid 之后第 63 个交易日（first_valid 在样本起点之前的名字不受限制）。"""
    fv = common.first_valid(ticker)
    s = common.sessions()
    i = s.searchsorted(fv, side="left")
    return s[min(i + ENTRY_LAG, len(s) - 1)]


def pit_mean(nd: pd.DataFrame, min_obs: int = PIT_MIN_OBS) -> pd.Series:
    """时点一致的名字均值 m̄_t：t 收盘及以前（含 t 当日收益，不含 t 之后）全部扩散日对数收益的扩展均值；
    扩散观测 < min_obs 时为 nan。只依赖 index ≤ t 的行，因此截断 t 之后的数据不改变 t 的值。"""
    c = (~nd.excl.values).astype(float)
    rr = np.where(nd.excl.values, 0.0, np.nan_to_num(nd.r.values))
    cs, cc = np.cumsum(rr), np.cumsum(c)
    with np.errstate(divide="ignore", invalid="ignore"):
        m = np.where(cc >= min_obs, cs / cc, np.nan)
    return pd.Series(m, index=nd.index)


def xi_name(nd: pd.DataFrame, sig21: pd.Series, sig42: pd.Series, grid=XI_H_GRID,
            start=POOL_START, entry=None) -> pd.DataFrame:
    """单名 ξ。nd = vol.load_name 格式；sig21/sig42 = σ̂ 日序列（index = date，年化波动）。"""
    n = len(nd)
    c = (~nd.excl.values).astype(float)
    rr = np.where(nd.excl.values, 0.0, np.nan_to_num(nd.r.values))
    csr = np.concatenate([[0.0], np.cumsum(rr)])
    csc = np.concatenate([[0.0], np.cumsum(c)])
    m_full = csr[-1] / csc[-1] if csc[-1] > 0 else np.nan
    m_pit = pit_mean(nd).values          # 截至起点 t（行 j）的扩展均值，不含窗口 (t, t+h]
    idx = nd.index
    s21 = sig21.reindex(idx).values
    s42 = sig42.reindex(idx).values
    j = np.arange(n)
    ok_start = (idx >= pd.Timestamp(start))
    if entry is not None:
        ok_start &= idx >= pd.Timestamp(entry)
    out = []
    for h in grid:
        end = j + h
        ok = ok_start & (end <= n - 1)
        ee = np.minimum(end, n - 1)
        s = csr[ee + 1] - csr[j + 1]
        k = csc[ee + 1] - csc[j + 1]
        ok &= k >= vol.TARGET_MIN_FRAC * h
        sig = s21 if vol.xi_sigma_h(h) == 21 else s42
        ok &= np.isfinite(sig) & (sig > 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            den = sig * np.sqrt(k / 252.0)
            xi = (s - k * m_full) / den
            xr = s / den
            xp = (s - k * m_pit) / den
        sel = np.flatnonzero(ok)
        out.append(pd.DataFrame({"t": idx[sel], "t_end": idx[ee[sel]], "h": h, "h_eff": k[sel].astype(int),
                                 "xi": xi[sel], "xi_raw": xr[sel], "xi_pit": xp[sel], "m_pit": m_pit[sel],
                                 "sigma_hat": sig[sel],
                                 "sigma_h": vol.xi_sigma_h(h)}))
    return pd.concat(out, ignore_index=True)


def add_weights(pool: pd.DataFrame) -> pd.DataFrame:
    """w：同一 h 内名字等权、名字内观测等权。"""
    n_name = pool.groupby(["h", "ticker"]).xi.transform("size")
    n_names = pool.groupby("h").ticker.transform("nunique")
    pool = pool.copy()
    pool["w"] = 1.0 / (n_names * n_name)
    return pool


def build_pool(panel: dict, fc: pd.DataFrame, method: str, grid=XI_H_GRID) -> pd.DataFrame:
    """全部名字的 ξ 池。fc = vol.build_forecasts 的输出；method = 最佳纯价格方法。"""
    out = []
    for t, nd in panel.items():
        f = fc[fc.ticker == t]
        s21 = np.sqrt(f[f.h == 21].set_index("date")[method])
        s42 = np.sqrt(f[f.h == 42].set_index("date")[method])
        x = xi_name(nd, s21, s42, grid=grid, entry=entry_date(t))
        # σ̂ 是否来自无自有固定效应的 F5（新上市/复牌名字的收缩 FE）；非 F5 方法恒为 False
        if method == "F5" and "f5_fe_borrowed" in f.columns:
            fl = f.set_index(["date", "h"]).f5_fe_borrowed.astype(bool)
            key = pd.MultiIndex.from_arrays([x.t, x.sigma_h])
            x["sigma_fe_borrowed"] = fl.reindex(key).fillna(False).values.astype(bool)
        else:
            x["sigma_fe_borrowed"] = False
        out.append(x.assign(ticker=t))
    pool = pd.concat(out, ignore_index=True)
    pool = add_weights(pool)
    return pool[["ticker", "t", "t_end", "h", "h_eff", "xi", "xi_raw", "xi_pit", "m_pit", "sigma_hat", "sigma_h",
                 "sigma_fe_borrowed", "w"]]


# ------------------------------------------------------------------ 汇总与块自助
def _wstats(v_sorted: np.ndarray, W: np.ndarray, qs=QS) -> dict:
    """W：(R, n) 权重（各行和为 1），v_sorted 升序。返回各统计量的 (R,) 数组。"""
    mean = W @ v_sorted
    var = W @ (v_sorted ** 2) - mean ** 2
    cum = np.cumsum(W, axis=1)
    out = {"mean": mean, "var": var}
    for q in qs:
        i = np.minimum((cum < q - 1e-12).sum(axis=1), len(v_sorted) - 1)
        out[f"q{q * 100:g}".replace(".", "")] = v_sorted[i]
    return out


def _stat_names(qs=QS):
    return ["mean", "var"] + [f"q{q * 100:g}".replace(".", "") for q in qs]


def summarize(pool: pd.DataFrame, n_boot: int = 2000, seed: int = 20260928, chunk: int = 100) -> pd.DataFrame:
    """逐名与合并的 mean、var、sd、q90、q95、q99、q99.5、观测数；CI（2.5%、97.5%）用 (名字, 季度) 块自助。
    合并：name_equal（基准）与 obs_equal（敏感性）；逐名：名字内按观测等权，块 = 季度。"""
    rng = np.random.default_rng(seed)
    rows = []
    names = _stat_names()
    for h, g in pool.groupby("h"):
        g = g.copy()
        g["q"] = g.t.dt.to_period("Q").astype(str)
        for variant in VARIANTS:
            gv = g[np.isfinite(g[variant].values)]
            if gv.empty:
                continue
            # -------- 合并
            order = np.argsort(gv[variant].values, kind="stable")
            v = gv[variant].values[order]
            tk = gv.ticker.values[order]
            blk_key = (gv.ticker + "|" + gv.q).values[order]
            blk_codes, blk = np.unique(blk_key, return_inverse=True)
            nm_codes, nmi = np.unique(tk, return_inverse=True)
            nb, nn = len(blk_codes), len(nm_codes)
            n_b = np.bincount(blk, minlength=nb).astype(float)
            b_name = np.array([np.flatnonzero(nm_codes == k.split("|")[0])[0] for k in blk_codes])
            Mbn = np.zeros((nb, nn))
            Mbn[np.arange(nb), b_name] = n_b
            n_name = np.bincount(nmi, minlength=nn).astype(float)
            w_ne = 1.0 / (nn * n_name[nmi])
            w_oe = np.full(len(v), 1.0 / len(v))
            pt = {"name_equal": _wstats(v, w_ne[None, :]), "obs_equal": _wstats(v, w_oe[None, :])}
            bs = {"name_equal": {k: [] for k in names}, "obs_equal": {k: [] for k in names}}
            done = 0
            while done < n_boot:
                R = min(chunk, n_boot - done)
                C = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=R).astype(float)
                W = C[:, blk]
                tot = W.sum(axis=1, keepdims=True)
                st = _wstats(v, W / tot)
                for k in names:
                    bs["obs_equal"][k].append(st[k])
                NT = C @ Mbn
                present = (NT > 0).sum(axis=1, keepdims=True)
                with np.errstate(divide="ignore", invalid="ignore"):
                    Wn = np.where(W > 0, W / NT[:, nmi], 0.0) / present
                st = _wstats(v, Wn)
                for k in names:
                    bs["name_equal"][k].append(st[k])
                done += R
            for wt in ["name_equal", "obs_equal"]:
                row = {"h": h, "scope": "POOLED", "variant": variant, "weighting": wt, "n_obs": len(v),
                       "n_names": nn, "n_blocks": nb}
                for k in names:
                    row[k] = float(pt[wt][k][0])
                row["sd"] = float(np.sqrt(row["var"]))
                for k in names:
                    arr = np.concatenate(bs[wt][k])
                    row[f"{k}_lo"], row[f"{k}_hi"] = (float(x) for x in np.percentile(arr, [2.5, 97.5]))
                rows.append(row)
            # -------- 逐名
            for t, gt in gv.groupby("ticker"):
                order = np.argsort(gt[variant].values, kind="stable")
                v = gt[variant].values[order]
                qc, qb = np.unique(gt.q.values[order], return_inverse=True)
                nbq = len(qc)
                pt1 = _wstats(v, np.full((1, len(v)), 1.0 / len(v)))
                C = rng.multinomial(nbq, np.full(nbq, 1.0 / nbq), size=n_boot).astype(float)
                W = C[:, qb]
                st = _wstats(v, W / W.sum(axis=1, keepdims=True))
                row = {"h": h, "scope": t, "variant": variant, "weighting": "within_name", "n_obs": len(v),
                       "n_names": 1, "n_blocks": nbq}
                for k in names:
                    row[k] = float(pt1[k][0])
                row["sd"] = float(np.sqrt(row["var"]))
                for k in names:
                    row[f"{k}_lo"], row[f"{k}_hi"] = (float(x) for x in np.percentile(st[k], [2.5, 97.5]))
                rows.append(row)
    cols = ["h", "scope", "variant", "weighting", "n_obs", "n_names", "n_blocks", "mean", "var", "sd",
            "q90", "q95", "q99", "q995"] + [f"{k}_{s}" for k in names for s in ("lo", "hi")]
    return pd.DataFrame(rows)[cols]


def load_pool() -> pd.DataFrame:
    return pd.read_parquet(XI_POOL)


def pool_asof(t, h: int, pool: pd.DataFrame | None = None, column: str = "xi_pit") -> pd.DataFrame:
    """历史决策日 t 可用的 ξ（t_end ≤ t），权重在子集内按名字等权重新归一。回测建议用 xi_pit。"""
    p = load_pool() if pool is None else pool
    sub = p[(p.h == h) & (p.t_end <= pd.Timestamp(t))].dropna(subset=[column])
    return add_weights(sub)
