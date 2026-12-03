"""core.py 计时基准（合成数据，不读项目数据）。

规模仿照筛选：14 个名字 × 5 个到期 × 约 143 个行权价 ≈ 10,000 张合约；一半跨财报；
跳空为"共同形状 × 名字尺度"（形状 400 个节点，逐合约尺度），每只有一笔股息；模型 B 的 ξ 样本 50,000 个。
计时项：
  A_full  模型 A 的 contract_metrics（5 个 μ 情景的 E[X]、μ*、σ*、P(被行权)、P(X<0)、CVaR5、三项分解、σ_M、p_min）
  A_ex    模型 A 单次 E[X]（一个 μ）
  A_mu    模型 A 的 μ*
  A_grid  模型 A 的底价表（7 档）
  B_full  模型 B 的 contract_metrics（无 σ*、分解）
  B_mu    模型 B 的 μ*
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
from scipy.special import ndtri

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import core  # noqa: E402


def make_batch(n_names=14, n_exp=5, n_strikes=143, seed=11):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_names):
        S = rng.uniform(10, 400)
        sig = rng.uniform(0.35, 1.0)
        for j, dte in enumerate(np.linspace(25, 70, n_exp).round().astype(int)):
            K = S * np.linspace(1.0, 1.6, n_strikes)
            rows.append(dict(S=np.full(n_strikes, S), K=K, dte=np.full(n_strikes, dte), sig=np.full(n_strikes, sig),
                             cross=np.full(n_strikes, j >= n_exp // 2), scale=np.full(n_strikes, rng.uniform(0.05, 0.15))))
    cat = {k: np.concatenate([r[k] for r in rows]) for k in rows[0]}
    T = cat["dte"] / 365.0
    N = np.round(cat["dte"] * 252 / 365)
    ref = core.black_price(cat["S"] * np.exp(0.04 * T), cat["K"], T, 0.04, cat["sig"]) * np.exp(0.04 * T)
    bid = np.maximum(0.05, np.round(ref * rng.uniform(0.7, 1.3, T.size), 2))
    ask = bid * 1.08 + 0.02
    U = rng.standard_t(4, 400)
    U = (U - U.mean()) / U.std()
    return dict(S=cat["S"], K=cat["K"], T=T, sig=cat["sig"], vf=core.var_factor(N=N, n_ex=np.where(cat["cross"], 2, 0)),
                cross=cat["cross"], scale=cat["scale"], bid=bid, ask=ask, dte=cat["dte"],
                jumps=core.JumpDist.from_sample(U), div_amt=cat["S"][:, None] * 0.003, div_tau=T[:, None] * 0.5)


def run():
    b = make_batch()
    n = b["S"].size
    kw = dict(cross=b["cross"], jumps=b["jumps"], jump_scale=b["scale"], div_amt=b["div_amt"], div_tau=b["div_tau"])
    prA = core.Pricer(b["S"], b["K"], b["T"], 0.04, b["sig"], b["vf"], **kw)
    u = (np.arange(50_000) + 0.5) / 50_000
    xi = core.XiSample.from_values(ndtri(u) + 0.1 * (ndtri(u) ** 2 - 1))
    prB = core.Pricer(b["S"], b["K"], b["T"], 0.04, b["sig"], b["vf"], xi=xi, **kw)
    mu = {"mu0": 0.04, "mu1": 0.12, "mu2": 0.02, "mu3": -0.3, "mu4": 0.6}
    out = {"n_contracts": int(n), "jump_nodes": int(b["jumps"].nodes.size), "xi_n": int(xi.xi.size),
           "n_distinct_V": int(np.unique(prA.V).size)}

    def tm(name, f):
        t0 = time.perf_counter()
        r = f()
        out[f"sec_{name}"] = round(time.perf_counter() - t0, 3)
        return r

    tm("A_ex", lambda: prA.expected_excess(b["bid"], 0.12))
    ms = tm("A_mu", lambda: prA.mu_star(b["bid"]))
    tm("A_grid", lambda: prA.p_min_grid(0.02))
    dfA = tm("A_full", lambda: core.contract_metrics(prA, b["bid"], b["ask"], mu, 0.02, b["dte"]))
    tm("B_mu", lambda: prB.mu_star(b["bid"]))
    tm("B_full", lambda: core.contract_metrics(prB, b["bid"], b["ask"], mu, 0.02, b["dte"]))
    out["A_mu_star_finite"] = int(np.isfinite(ms).sum())
    out["A_max_decomp_residual"] = float(dfA["decomp_residual"].abs().max())
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=1, ensure_ascii=False))
