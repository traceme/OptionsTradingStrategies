"""cc14 定价与决策引擎（src/cc14/model/core.py）的测试。

运行（项目根目录；本机没有 pytest，用 unittest）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc14/model/tests -v
或连同基准计时与运行清单：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/model/tests/run_tests.py

编号对应任务要求：
 (1) 与 select_calls.py 回归（calendar 口径、无股息、单日跳空）：随机输入与 candidates_*.csv 全部行，≤ 1e-9
 (2) 蒙特卡洛（2e6 路径，固定种子）对模型 A 闭式（含跳空与股息），4 个标准误内
 (3) 三项分解恒等式
 (4) E[X] 对 μ、σ 单调；μ* 是根
 (5) CVaR 闭式对蒙特卡洛
 (6) E[X](p_min(S)) = 0（整张底价表）；Δ_M 对有限差分
 (7) 模型 B 用大样本 N(0,1) ξ 收敛到模型 A
 (8) B_max 与换约的边界
 (9) 最小变动价位取整
 (10) μ2(T) 在 T → 0 时回到瞬时公式；g* 是 μ2 的反函数
 其余：常量与 common.py 一致、容量三项、选约并列、压力限额、覆盖比例、μ4、篮子窗口等。
"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtri

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "cc_overvalued" / "options"))
from cc14.model import core  # noqa: E402
import select_calls as sc  # noqa: E402

N_MC = 2_000_000
SEED = 20260928
DIAG: dict = {}          # 关键偏差，run_tests.py 写入运行清单


def rand_inputs(rng, n):
    """随机合约：K ≥ S、25–70 天、σ 0.3–1.2、p 为 BS 价的 0.5–1.5 倍（至少 0.05）。"""
    S = rng.uniform(20, 300, n)
    K = S * rng.uniform(1.0, 1.4, n)
    dte = rng.integers(25, 71, n)
    T = dte / 365.0
    sig = rng.uniform(0.3, 1.2, n)
    r = rng.uniform(0.0, 0.06, n)
    mu = rng.uniform(-0.8, 1.0, n)
    ref = core.black_price(S * np.exp(r * T), K, T, r, sig) * np.exp(r * T)
    p = np.maximum(0.05, ref * rng.uniform(0.5, 1.5, n))
    return S, K, T, sig, r, mu, p, dte


def rand_jumps(rng, n_nodes=30, sd=0.09):
    return rng.normal(0.01, sd, n_nodes) + 0.02 * rng.standard_t(3, n_nodes)


# ---------------------------------------------------------------------------- (1)
class TestRegressionSelectCalls(unittest.TestCase):
    def test_random_inputs(self):
        rng = np.random.default_rng(1)
        n = 300
        S, K, T, sig, r, mu, p, _ = rand_inputs(rng, n)
        Jraw = rand_jumps(rng)
        Jn, _ = sc.normalize_jumps(Jraw)
        cross = rng.random(n) < 0.5
        for jumps_kind in ("empirical", "normal"):
            if jumps_kind == "empirical":
                Jl, Wl = Jn, None
                jd = core.JumpDist.from_sample(Jn)
            else:
                x, w = sc.normal_jump_nodes(0.08)
                Jl, _ = sc.normalize_jumps(x, w)
                Wl = w
                jd = core.JumpDist.from_sample(Jl, w)
            pr = core.Pricer(S, K, T, r, sig, core.var_factor(T=T, time_basis="calendar"),
                             cross=cross, jumps=jd, cr1=0.0)
            ex, pa = pr.expected_excess(p, mu)
            ms = pr.mu_star(p)
            ss = pr.sigma_star(p, mu)
            for i in range(n):
                J, W = (Jl, Wl) if cross[i] else (None, None)
                e_l, p_l = sc.expected_excess(p[i], S[i], K[i], mu[i], sig[i], T[i], r[i], jumps=J, weights=W)
                self.assertLessEqual(abs(ex[i] - e_l), 1e-9)
                self.assertLessEqual(abs(pa[i] - p_l), 1e-9)
                m_l = sc.solve_mu_star(p[i], S[i], K[i], sig[i], T[i], r[i], jumps=J, weights=W)
                if np.isfinite(m_l):
                    DIAG["reg_random_max_abs_dmu"] = max(DIAG.get("reg_random_max_abs_dmu", 0.0), abs(ms[i] - m_l))
                    self.assertLessEqual(abs(ms[i] - m_l), 1e-9, (i, ms[i], m_l))
                else:
                    self.assertEqual(ms[i], m_l)
                s_l = sc.solve_sigma_star(p[i], S[i], K[i], mu[i], T[i], r[i], jumps=J, weights=W)
                if np.isfinite(s_l):
                    self.assertLessEqual(abs(ss[i] - s_l), 1e-9, (i, ss[i], s_l))
                else:
                    self.assertEqual(ss[i], s_l)

    def test_edge_cases_match_legacy(self):
        # p·e^{rT} ≤ f → −inf；σ* 在 p 极大时为 inf、p 极小为 0
        pr = core.Pricer([100, 100, 100], [100, 150, 101], 30 / 365, 0.04, 0.5,
                         core.var_factor(T=30 / 365, time_basis="calendar"), cr1=0.0)
        p = np.array([0.005, 40.0, 0.06])
        ms = pr.mu_star(p)
        self.assertEqual(ms[0], sc.solve_mu_star(0.005, 100, 100, 0.5, 30 / 365, 0.04))
        self.assertLessEqual(abs(ms[1] - sc.solve_mu_star(40.0, 100, 150, 0.5, 30 / 365, 0.04)), 1e-9)
        # p 极大、T 极短：根很大（μ* ≈ 365·ln 2.1），仍一致
        pr1 = core.Pricer(100, 150, 1 / 365, 0.04, 0.5, 1 / 365, cr1=0.0)
        self.assertLessEqual(abs(pr1.mu_star(60.0)[0] - sc.solve_mu_star(60.0, 100, 150, 0.5, 1 / 365, 0.04)), 1e-9)
        # T ≤ 0 → nan
        self.assertTrue(np.isnan(core.Pricer(100, 150, 0.0, 0.04, 0.5, 0.0).mu_star(1.0)[0]))
        ss = pr.sigma_star(p, 0.1)
        for i, (K, pp) in enumerate(zip([100, 150, 101], p)):
            leg = sc.solve_sigma_star(pp, 100, K, 0.1, 30 / 365, 0.04)
            if np.isfinite(leg) and leg > 0:
                self.assertLessEqual(abs(ss[i] - leg), 1e-9)
            else:
                self.assertEqual(ss[i], leg)

    def test_candidates_rows(self):
        """candidates_*.csv 每一行：用 select_calls 的原始输入（σ_P、r、跳空）重算 μ*，
        core 与 select_calls.solve_mu_star 之差 ≤ 1e-9；与 CSV 里（%.6g 存储）的 μ* 相差 ≤ 1e-5·max(1,|μ*|)。"""
        px, ed, rt, pw = sc.load_inputs()
        total = 0
        for tk in sc.TICKERS:
            chain = pd.read_parquet(sc.DATA / "options" / "chains" / f"{tk}_{sc.CHAIN_TAG}.parquet")
            info = sc.ticker_inputs(tk, px, ed, rt, pw)
            term = sc.atm_term(chain, info["S"])
            jm, _, _ = sc.jump_model(tk, info, term, px, ed)
            cand = pd.read_csv(ROOT / "research" / "cc_overvalued" / "options" / f"candidates_{tk}.csv")
            T = cand.dte.values / 365.0
            cross = cand.crosses_earnings.values.astype(bool)
            leg = np.array([sc.solve_mu_star(b, S, K, info["sigma_p"], t, info["r"],
                                             jumps=jm["jumps"] if c else None, weights=jm["weights"] if c else None)
                            for b, S, K, t, c in zip(cand.bid, cand.S, cand.strike, T, cross)])
            pr = core.Pricer(cand.S.values, cand.strike.values, T, info["r"], info["sigma_p"],
                             core.var_factor(T=T, time_basis="calendar"), cross=cross,
                             jumps=core.JumpDist.from_sample(jm["jumps"], jm["weights"]), cr1=0.0)
            ms = pr.mu_star(cand.bid.values)
            fin = np.isfinite(leg)
            np.testing.assert_array_equal(ms[~fin], leg[~fin])
            DIAG[f"reg_candidates_{tk}"] = {"n_rows": int(len(cand)), "n_finite": int(fin.sum()),
                                            "max_abs_dmu_vs_select_calls": float(np.max(np.abs(ms[fin] - leg[fin]))),
                                            "max_abs_dmu_vs_csv": float(np.max(np.abs(leg[fin] - cand.mu_star.values[fin])))}
            self.assertLessEqual(float(np.max(np.abs(ms[fin] - leg[fin]))), 1e-9, tk)
            csv = cand.mu_star.values
            self.assertTrue(np.all(np.abs(leg[fin] - csv[fin]) <= 1e-5 * np.maximum(1, np.abs(csv[fin]))), tk)
            ex, pa = pr.expected_excess(cand.bid.values, cand.mu_s2.values)
            self.assertTrue(np.all(np.abs(ex / cand.S.values * 100 - cand.excess_pct_s2.values)
                                   <= 1e-5 * np.maximum(1, np.abs(cand.excess_pct_s2.values))), tk)
            total += len(cand)
        self.assertGreater(total, 500)


# ---------------------------------------------------------------------------- (2)、(5) 蒙特卡洛
def _mc_setup():
    rng = np.random.default_rng(SEED)
    S, K, T, r, sig, mu = 100.0, 108.0, 52 / 365.0, 0.041, 0.55, 0.12
    N, n_ex = 36, 2
    vf = (N - n_ex) / 252
    V = sig ** 2 * vf
    Jraw = np.array([-0.21, -0.12, -0.08, -0.05, -0.02, 0.0, 0.03, 0.06, 0.09, 0.15, 0.24, 0.31])
    Jw = np.array([1, 2, 2, 3, 3, 3, 3, 3, 2, 2, 1, 1], float)
    Jw /= Jw.sum()
    D, tex = 0.9, 20 / 365.0
    # 独立构造：F^ex = S e^{μT} − D e^{μ(T − t_ex)}；c_J = ln Σ w e^J
    F = S * math.exp(mu * T) - D * math.exp(mu * (T - tex))
    cJ = math.log(float(Jw @ np.exp(Jraw)))
    z = rng.standard_normal(N_MC)
    J = Jraw[rng.choice(Jraw.size, size=N_MC, p=Jw)]
    ST = F * np.exp(-0.5 * V + math.sqrt(V) * z + J - cJ)
    pr = core.Pricer(S, K, T, r, sig, vf, cross=True, jumps=core.JumpDist.from_sample(Jraw, Jw),
                     div_amt=[D, 0.5], div_tau=[tex, 0.4])      # 第二笔股息在到期后，不应计入
    return dict(S=S, K=K, T=T, r=r, mu=mu, ST=ST, pr=pr, F=F)


class TestMonteCarlo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _mc_setup()

    def _within(self, x, closed, k=4.0, tag=None):
        se = x.std(ddof=1) / math.sqrt(x.size)
        if tag:
            DIAG[f"mc_{tag}_z"] = float((x.mean() - closed) / se)
        self.assertLessEqual(abs(x.mean() - closed), k * se, (x.mean(), closed, se))

    def test_modelA_closed_form(self):
        m = self.m
        ST, K, pr = m["ST"], m["K"], m["pr"]
        self.assertAlmostEqual(float(pr.forward(m["mu"])[0]), m["F"], places=12)
        mom = pr.moments(m["mu"])
        self._within(np.maximum(ST - K, 0.0), mom["C"][0], tag="C")
        self._within((ST > K).astype(float), mom["P"][0], tag="P")
        self._within(ST, m["F"])                              # E[S_T] = F^ex
        p = 2.4
        X = core.x_expiry(p, ST, K, m["T"], m["r"], cr1=pr.cr1[0])
        self._within(X, pr.expected_excess(p, m["mu"])[0][0], tag="EX")
        # R1-open：S_open = S_T·e^{ε}，E[e^ε] = e^κ
        rng = np.random.default_rng(SEED + 1)
        kap = 0.002
        eps = rng.normal(kap - 0.5 * 0.02 ** 2, 0.02, ST.size)
        Xo = core.x_expiry_open(p, ST, ST * np.exp(eps), K, m["T"], m["r"], cr1=pr.cr1[0])
        self._within(Xo, pr.expected_excess(p, m["mu"], variant="open", kappa=kap)[0][0])
        # P(X < 0)
        self._within((X < 0).astype(float), pr.prob_loss(p, m["mu"])[0])

    def test_cvar_closed_vs_mc(self):
        m = self.m
        ST, K, pr = m["ST"], m["K"], m["pr"]
        p = 2.4
        X = core.x_expiry(p, ST, K, m["T"], m["r"], cr1=pr.cr1[0])
        n5 = int(round(0.05 * X.size))
        worst = np.partition(X, n5)[:n5]
        closed = pr.cvar(p, m["mu"])[0]
        se = worst.std(ddof=1) / math.sqrt(n5)
        DIAG["mc_cvar5_z"] = float((worst.mean() - closed) / se)
        self.assertLessEqual(abs(worst.mean() - closed), 4 * se, (worst.mean(), closed, se))
        q95 = pr.quantile(m["mu"], 0.95)[0]
        self.assertLessEqual(abs(np.mean(ST > q95) - 0.05), 4 * math.sqrt(0.05 * 0.95 / ST.size))
        # c_R1 = 0 时与规格原式一致：p e^{rT} − f − E[(S_T−K)^+ 1{S_T>q95}]/0.05
        pr0 = core.Pricer(m["S"], K, m["T"], m["r"], pr.sigma, pr.vfac, cross=True, jumps=pr.jumps,
                          div_amt=[0.9], div_tau=[20 / 365.0], cr1=0.0)
        mo = pr0.moments(m["mu"])
        F = mo["F"][0]
        yq = pr0.y_quantile(0.95)[0]
        k = max(yq, math.log(K / F))
        t0, t1, _ = pr0._tails(np.array([k]), np.array([0]))
        spec = p * math.exp(m["r"] * m["T"]) - core.FEE - (F * t1[0] - K * t0[0]) / 0.05
        self.assertAlmostEqual(pr0.cvar(p, m["mu"])[0], spec, places=9)
        # v0.3 §7：CVaR5 含 c_R1，c_R1 = 0.005 + 0.0001·S（缺省 cr1 时按决策日 S）
        # CVaR5 = p e^{rT} − f − E[((S_T−K)^+ + c_R1·1{S_T>K})·1{S_T>q95}]/0.05
        self.assertAlmostEqual(float(pr.cr1[0]), 0.005 + 0.0001 * float(pr.S[0]), places=15)
        F1 = pr.moments(m["mu"])["F"][0]
        yq1 = pr.y_quantile(0.95)[0]
        k1 = max(yq1, math.log(K / F1))
        t0, t1, _ = pr._tails(np.array([k1]), np.array([0]))
        spec1 = (p * math.exp(m["r"] * m["T"]) - core.FEE
                 - (F1 * t1[0] - K * t0[0] + pr.cr1[0] * t0[0]) / 0.05)
        self.assertAlmostEqual(pr.cvar(p, m["mu"])[0], spec1, places=9)
        pr_nc = core.Pricer(m["S"], K, m["T"], m["r"], pr.sigma, pr.vfac, cross=True, jumps=pr.jumps,
                            jump_scale=pr.jscale, div_amt=None if pr.D is None else pr.D,
                            div_tau=None if pr.tau is None else pr.tau, cr1=0.0)
        self.assertLess(pr.cvar(p, m["mu"])[0], pr_nc.cvar(p, m["mu"])[0])


# ---------------------------------------------------------------------------- (3)、(4)、(6)
def _rand_pricer(rng, n=200, model_b=False, divs=True):
    S, K, T, sig, r, mu, p, dte = rand_inputs(rng, n)
    N = np.round(dte * 252 / 365).astype(int)
    cross = rng.random(n) < 0.5
    n_ex = np.where(cross, 2, 0)
    jd = core.JumpDist.from_sample(rand_jumps(rng))
    kw = dict(cross=cross, jumps=jd, jump_scale=rng.uniform(0.5, 1.5, n))
    if divs:
        kw.update(div_amt=np.column_stack([S * 0.004, S * 0.004]), div_tau=np.column_stack([T * 0.3, T * 1.5]))
    if model_b:
        u = (np.arange(200_000) + 0.5) / 200_000
        kw["xi"] = core.XiSample.from_values(ndtri(u) * 1.1 + 0.05 * (ndtri(u) ** 2 - 1))
    pr = core.Pricer(S, K, T, r, sig, core.var_factor(N=N, n_ex=n_ex), **kw)
    return pr, mu, p


class TestIdentities(unittest.TestCase):
    def test_decomposition_identity(self):
        rng = np.random.default_rng(3)
        pr, mu, p = _rand_pricer(rng)
        ask = p * rng.uniform(1.0, 1.3, pr.n)
        d = pr.decompose(p, ask, mu)
        ex = pr.expected_excess(p, mu)[0]
        scale = np.maximum(1.0, np.abs(p) + d["C_base"])
        self.assertLessEqual(float(np.max(np.abs(d["friction"] + d["vol_premium"] - d["drift_cost"] - ex) / scale)), 1e-13)
        DIAG["decomp_max_rel_residual"] = float(np.max(np.abs(d["residual"]) / scale))
        self.assertLessEqual(float(np.max(np.abs(d["residual"]) / scale)), 1e-13)
        # μ = r 时漂移成本恰为 0；μ < r 时为负
        d0 = pr.decompose(p, ask, pr.r)
        self.assertTrue(np.all(d0["drift_cost"] == 0))
        dn = pr.decompose(p, ask, pr.r - 0.5)
        self.assertTrue(np.all(dn["drift_cost"] <= 0))
        # σ_M：无跳空、无股息、calendar 口径时等于 σ
        pr2 = core.Pricer(pr.S, pr.K, pr.T, pr.r, pr.sigma, core.var_factor(T=pr.T, time_basis="calendar"))
        sm = pr2.model_vol()
        self.assertLessEqual(float(np.nanmax(np.abs(sm - pr.sigma))), 1e-8)

    def test_monotone_and_root(self):
        rng = np.random.default_rng(4)
        for model_b in (False, True):
            pr, mu, p = _rand_pricer(rng, n=60, model_b=model_b)
            grid = np.linspace(-2, 3, 41)
            ex = np.array([pr.expected_excess(p, g)[0] for g in grid])
            self.assertTrue(np.all(np.diff(ex, axis=0) <= 1e-12), model_b)
            ms = pr.mu_star(p)
            fin = np.isfinite(ms)
            e0 = pr.expected_excess(p, np.where(fin, ms, 0.0))[0]
            if not model_b:
                self.assertLessEqual(float(np.max(np.abs(e0[fin]))), 1e-9)
            else:
                # 模型 B 的 P 为阶梯，根可能在跳跃点：左右 1e-9 处变号
                lo = pr.expected_excess(p, np.where(fin, ms - 1e-9, 0.0))[0]
                hi = pr.expected_excess(p, np.where(fin, ms + 1e-9, 0.0))[0]
                self.assertTrue(np.all((lo[fin] >= -1e-12) & (hi[fin] <= 1e-12)))
        # σ 单调（模型 A）
        pr, mu, p = _rand_pricer(np.random.default_rng(5), n=60)
        sg = np.linspace(0.05, 2.0, 40)
        ex = np.array([pr.with_sigma(s).expected_excess(p, mu)[0] for s in sg])
        self.assertTrue(np.all(np.diff(ex, axis=0) <= 1e-12))
        ss = pr.sigma_star(p, mu)
        fin = np.isfinite(ss) & (ss > 0)
        e1 = pr.with_sigma(np.where(fin, ss, 0.5)).expected_excess(p, mu)[0]
        self.assertLessEqual(float(np.max(np.abs(e1[fin]))), 1e-9)

    def test_pmin_zero_and_delta(self):
        rng = np.random.default_rng(6)
        for model_b in (False, True):
            pr, mu, p = _rand_pricer(rng, n=50, model_b=model_b)
            mults, tab = pr.p_min_grid(mu)
            self.assertEqual(len(mults), 7)
            for j, m in enumerate(mults):
                prj = pr.with_spot(pr.S * m)
                self.assertTrue(np.allclose(prj.cr1, core.c_r1(pr.S * m)))
                e = prj.expected_excess(tab[:, j], mu)[0]
                self.assertLessEqual(float(np.max(np.abs(e))), 1e-12)
            if not model_b:
                h = 1e-4 * pr.S
                fd = (pr.with_spot(pr.S + h).p_min(mu) - pr.with_spot(pr.S - h).p_min(mu)) / (2 * h)
                dm = pr.p_min_delta(mu)
                self.assertLessEqual(float(np.max(np.abs(fd - dm))), 1e-6)
            # 表随 S' 递增
            self.assertTrue(np.all(np.diff(tab, axis=1) >= -1e-12))


# ---------------------------------------------------------------------------- (7)
class TestModelBConverges(unittest.TestCase):
    def test_normal_xi_equals_model_a(self):
        rng = np.random.default_rng(7)
        n = 120
        S, K, T, sig, r, mu, p, dte = rand_inputs(rng, n)
        N = np.round(dte * 252 / 365).astype(int)
        cross = rng.random(n) < 0.5
        jd = core.JumpDist.from_sample(rand_jumps(rng))
        vf = core.var_factor(N=N, n_ex=np.where(cross, 2, 0))
        kw = dict(cross=cross, jumps=jd, div_amt=[0.3], div_tau=[0.05])
        u = (np.arange(1_000_000) + 0.5) / 1_000_000
        xi = core.XiSample.from_values(ndtri(u))
        A = core.Pricer(S, K, T, r, sig, vf, **kw)
        B = core.Pricer(S, K, T, r, sig, vf, xi=xi, **kw)
        ma, mb = A.moments(mu), B.moments(mu)
        DIAG["modelB_vs_A"] = {"max_abs_dC_over_S": float(np.max(np.abs(ma["C"] - mb["C"]) / S)),
                               "max_abs_dP": float(np.max(np.abs(ma["P"] - mb["P"]))),
                               "max_abs_dmu_star": float(np.max(np.abs(A.mu_star(p) - B.mu_star(p))))}
        self.assertLessEqual(float(np.max(np.abs(ma["C"] - mb["C"]) / S)), 2e-6)
        self.assertLessEqual(float(np.max(np.abs(ma["P"] - mb["P"]))), 5e-6)
        self.assertLessEqual(float(np.max(np.abs(A.mu_star(p) - B.mu_star(p)))), 2e-3)
        self.assertLessEqual(float(np.max(np.abs(A.cvar(p, mu) - B.cvar(p, mu)) / S)), 1e-4)
        # M 归一：E[S_T] = F^ex（t1(−∞) = 1）
        t0, t1, _ = B._tails(np.full(n, -np.inf), np.arange(n))
        self.assertLessEqual(float(np.max(np.abs(t1 - 1))), 1e-12)

    def test_name_equal_weights(self):
        xs = core.XiSample.from_values([0.0, 1.0, 2.0, 3.0], names=["a", "a", "a", "b"])
        np.testing.assert_allclose(xs.w, [1 / 6, 1 / 6, 1 / 6, 1 / 2])

    def test_nearest_h(self):
        self.assertEqual(core.nearest_h(22), 20)
        self.assertEqual(core.nearest_h(23), 25)
        self.assertEqual(core.nearest_h(3), 10)
        self.assertEqual(core.nearest_h(70), 50)
        np.testing.assert_array_equal(core.nearest_h([12, 13, 48]), [10, 15, 50])


# ---------------------------------------------------------------------------- (8)
class TestManagement(unittest.TestCase):
    def test_bmax_table(self):
        tau = np.array([35, 28, 21, 14, 7]) / 365.0
        vf = np.array([25, 20, 15, 10, 5]) / 252.0
        cross = np.array([True, True, False, False, False])
        jd = core.JumpDist.normal(0.08)
        rows, tab = core.bmax_table(100.0, 110.0, 0.1, 0.04, 0.6, tau, vf, cross, jumps=jd, h=0.1)
        self.assertEqual(tab.shape, (13, 5))
        self.assertEqual(rows[0], 0.80)
        self.assertEqual(rows[-1], 1.40)
        # 随 S 递增；深度虚值格为 nan（B_max ≤ 0，不买回）
        col = tab[:, 0]
        fin = np.isfinite(col)
        self.assertTrue(np.all(np.diff(col[fin]) > 0))
        self.assertTrue(np.isnan(tab[0, -1]))
        # 与定价器直接计算一致
        pr = core.Pricer(120.0, 110.0, tau[2], 0.04, 0.6, vf[2])
        direct = pr.moments(0.1)["C"][0] * math.exp(-0.04 * tau[2]) - core.FEE - 0.1
        self.assertAlmostEqual(tab[list(rows).index(1.2), 2], direct, places=12)
        # 取整：向下到合法价位
        _, tr = core.bmax_table(100.0, 110.0, 0.1, 0.04, 0.6, tau, vf, cross, jumps=jd, h=0.1, tick_class="penny")
        fin = np.isfinite(tr) & np.isfinite(tab)
        self.assertTrue(np.all(tr[fin] <= tab[fin] + 1e-12))
        # 股息：除息日已过的列不计入
        _, td = core.bmax_table(100.0, 110.0, 0.1, 0.04, 0.6, tau, vf, cross, jumps=jd, h=0.1,
                                T_entry=tau[0], div_amt=[1.0], div_tau_entry=[10 / 365])
        self.assertTrue(np.all(td[np.isfinite(td[:, 0]), 0] < tab[np.isfinite(td[:, 0]), 0]))
        np.testing.assert_allclose(td[:, 2:], tab[:, 2:])
        # 回差
        self.assertAlmostEqual(float(core.hysteresis(0.10, 0.01)), 0.025)
        self.assertAlmostEqual(float(core.hysteresis(0.04, 0.05)), 0.10)

    def test_roll(self):
        # H − Q + E_new 恰等于 h：不换（严格大于）
        r = core.roll_decision(H_A=2.0, ask=1.49, E_new_A=0.0, h=0.5, H_B=2.0)
        self.assertAlmostEqual(r["gain_A"], 0.5)
        self.assertFalse(r["roll"])
        r = core.roll_decision(H_A=2.0, ask=1.40, E_new_A=0.0, h=0.5, H_B=2.0)
        self.assertTrue(r["roll"])
        # 模型 B 反号：不换
        r = core.roll_decision(H_A=2.0, ask=1.40, E_new_A=0.0, h=0.5, H_B=1.0)
        self.assertFalse(r["roll"])
        # E_new 可以让不划算的平仓变划算
        r = core.roll_decision(H_A=1.0, ask=1.40, E_new_A=1.0, h=0.2, H_B=1.0, E_new_B=0.8)
        self.assertTrue(r["roll"])
        # §11.3 要求 A、B 同号：缺模型 B 一律报错，除非显式 allow_model_a_only=True
        with self.assertRaises(ValueError):
            core.roll_decision(H_A=3.0, ask=1.40, E_new_A=None, h=0.2)
        with self.assertRaises(ValueError):
            core.roll_decision(H_A=1.0, ask=1.40, E_new_A=1.0, h=0.2, H_B=1.0)   # 有新合约但缺 E_new_B
        r = core.roll_decision(H_A=1.0, ask=1.40, E_new_A=None, h=0.2, allow_model_a_only=True)
        self.assertFalse(r["roll"])
        r = core.roll_decision(H_A=3.0, ask=1.40, E_new_A=None, h=0.2, allow_model_a_only=True)
        self.assertTrue(r["roll"])
        self.assertIn("仅按模型 A", r["note"])
        self.assertTrue(np.isnan(r["gain_B"]))
        r = core.roll_decision(H_A=1.0, ask=1.40, E_new_A=1.0, h=0.2, H_B=1.0, allow_model_a_only=True)
        self.assertAlmostEqual(r["gain_B"], r["gain_A"])
        self.assertIn("顶替", r["note"])
        # 没有新合约（E_new_A 为 None 或 0）时 E_new_B 缺省为 0，不需要放行
        r = core.roll_decision(H_A=3.0, ask=1.40, E_new_A=None, h=0.2, H_B=3.0)
        self.assertTrue(r["roll"])
        self.assertEqual(r["note"], "")
        # B_max 与换约一致：ask = B_max 时 H − Q = h
        H = 3.0
        bmax = H - core.FEE - 0.3
        r = core.roll_decision(H_A=H, ask=bmax, E_new_A=0.0, h=0.3, H_B=H)
        self.assertAlmostEqual(r["gain_A"], 0.3)

    def test_expiry_and_exercise(self):
        sub, lim = core.expiry_buyback(S=97.5, K=100, bid=0.4, ask=0.6, tick_class="penny")
        self.assertTrue(sub)
        self.assertAlmostEqual(lim, 0.11)
        sub, _ = core.expiry_buyback(S=96.9, K=100, bid=0.4, ask=0.6, tick_class="penny")
        self.assertFalse(sub)
        sub, lim = core.expiry_buyback(S=104.0, K=100, bid=3.9, ask=4.3, tick_class="nonpenny")
        self.assertAlmostEqual(lim, 4.30)       # 4 + 0.2 + 0.10 = 4.30，已是 0.10 的倍数
        self.assertAlmostEqual(core.r1_open_limit(100.0), 105.0)
        self.assertAlmostEqual(core.r1_open_limit(33.33), 35.0)
        self.assertTrue(core.early_exercise_expected(S=110, K=100, bid=10.1, D=0.2, ex_before_expiry=True))
        self.assertFalse(core.early_exercise_expected(S=110, K=100, bid=10.5, D=0.2, ex_before_expiry=True))
        self.assertFalse(core.early_exercise_expected(S=95, K=100, bid=0.1, D=0.2, ex_before_expiry=True))
        self.assertFalse(core.early_exercise_expected(S=110, K=100, bid=10.1, D=0.2, ex_before_expiry=False))

    def test_realized_variants(self):
        # 提前买回：a_τ = p 且 r = 0 时 X = −2f
        self.assertAlmostEqual(float(core.x_buyback(1.0, 1.0, 0.1, 0.05, 0.0)), -2 * core.FEE)
        # 提前行权
        x = core.x_early_exercise(2.0, 110.0, 100.0, 0.5, 0.1, 0.05, 0.0, cr1=0.02)
        self.assertAlmostEqual(float(x), 2.0 - 0.01 - 10 - 0.02 - 0.5)
        # 到期：未被行权 X = p e^{rT} − f
        self.assertAlmostEqual(float(core.x_expiry(1.0, 99.0, 100.0, 0.1, 0.05)), math.exp(0.005) - 0.01)
        self.assertAlmostEqual(float(core.x_expiry(1.0, 105.0, 100.0, 0.1, 0.0, cr1=0.02)), 1 - 0.01 - 5 - 0.02)
        self.assertAlmostEqual(float(core.x_expiry_open(1.0, 105.0, 107.0, 100.0, 0.1, 0.0, cr1=0.02)),
                               1 - 0.01 - 7 - 0.02)
        self.assertAlmostEqual(float(core.x_expiry_open(1.0, 99.0, 107.0, 100.0, 0.1, 0.0, cr1=0.02)), 0.99)


# ---------------------------------------------------------------------------- (9)
class TestTicks(unittest.TestCase):
    def test_round_sell_up(self):
        cases = [(1.234, "penny", 1.24), (2.991, "penny", 3.00), (2.994, "penny", 3.00), (3.00, "penny", 3.00),
                 (3.01, "penny", 3.05), (3.05, "penny", 3.05), (0.05, "penny", 0.05), (1.10, "penny", 1.10),
                 (1.21, "nonpenny", 1.25), (2.96, "nonpenny", 3.00), (3.01, "nonpenny", 3.10),
                 (3.10, "nonpenny", 3.10), (4.30, "nonpenny", 4.30), (0.35, "non-penny", 0.35),
                 (2.999999999, "penny", 3.00), (12.3400000001, "penny", 12.35)]
        for x, c, want in cases:
            self.assertAlmostEqual(float(core.round_sell_up(x, c)), want, places=10, msg=(x, c))
            self.assertGreaterEqual(float(core.round_sell_up(x, c)) + 1e-12, x)

    def test_round_buy_down(self):
        cases = [(1.239, "penny", 1.23), (3.04, "penny", 3.00), (3.01, "nonpenny", 3.00), (2.99, "nonpenny", 2.95),
                 (3.10, "nonpenny", 3.10), (0.049, "penny", 0.04)]
        for x, c, want in cases:
            self.assertAlmostEqual(float(core.round_buy_down(x, c)), want, places=10, msg=(x, c))

    def test_tick_size_and_infer(self):
        np.testing.assert_allclose(core.tick_size([2.99, 3.0, 5.0], "penny"), [0.01, 0.05, 0.05])
        np.testing.assert_allclose(core.tick_size([2.99, 3.0], "nonpenny"), [0.05, 0.10])
        self.assertEqual(core.infer_tick_class([0.05, 0.10, 1.25, 3.10, 4.00])[0], "nonpenny")
        self.assertEqual(core.infer_tick_class([0.05, 0.12, 3.10])[0], "penny")
        self.assertEqual(core.infer_tick_class([0.05, 3.15])[0], "penny")
        with self.assertRaises(ValueError):
            core.tick_size(1.0, "nickel")

    def test_order_ladder(self):
        lad = core.order_ladder(bid=1.00, ask=1.40, p_floor=1.07, tick_class="penny")
        prices = [p for _, p in lad]
        self.assertEqual(lad[0], ("10:00", 1.20))
        self.assertTrue(all(p >= 1.07 for p in prices))
        self.assertEqual(prices[-1], 1.07)
        self.assertTrue(all(a > b for a, b in zip(prices, prices[1:])))
        for p in prices:
            self.assertAlmostEqual(float(core.round_sell_up(p, "penny")), p)
        # p_floor 高于 mid：只挂一档 p_floor（向上取整）
        lad = core.order_ladder(bid=2.0, ask=2.2, p_floor=2.333, tick_class="nonpenny")
        self.assertEqual(lad, [("10:00", 2.35)])
        self.assertAlmostEqual(core.one_shot_price(1.0, 1.4, 1.07, "penny"), 1.10)
        self.assertAlmostEqual(core.one_shot_price(1.0, 1.4, 1.17, "penny"), 1.17)
        fp = core.fill_prices(3.10, 3.30, "penny")
        self.assertAlmostEqual(fp["bid_minus_tick"], 3.05)
        self.assertTrue(core.spot_in_band(106.0, 100.0))
        self.assertFalse(core.spot_in_band(106.1, 100.0))
        self.assertEqual(core.batch_plan(45, 30), [15, 15, 15])
        self.assertEqual(core.batch_plan(25, 4), [10, 10, 5])
        # v0.3：总张数 ≤ 10 必然不超过一日分批上限，拆分即不合规
        self.assertFalse(core.strike_split_ok([6, 4]))
        self.assertFalse(core.strike_split_ok([3, 3, 2, 2]))
        self.assertFalse(core.strike_split_ok([7, 3]))
        self.assertFalse(core.strike_split_ok([4, 4, 2]))
        # 未知成交量且总张数 > 10：无法判定，报错（不静默放行）
        for legs in ([12, 8], [6, 6, 4, 4], [13, 7], [8, 6], [11]):
            with self.assertRaises(ValueError, msg=str(legs)):
                core.strike_split_ok(legs)
        self.assertTrue(core.strike_split_ok([12, 8], prev_volume=0))
        self.assertFalse(core.strike_split_ok([6, 6, 4, 4], prev_volume=0))
        self.assertFalse(core.strike_split_ok([13, 7], prev_volume=0))
        self.assertFalse(core.strike_split_ok([]))
        self.assertFalse(core.strike_split_ok([0, 0]))

    def test_split_rule_v03(self):
        # §11.7 v0.3：一日分批上限 = max(10, 50% × 前一日成交量)
        self.assertEqual(core.batch_limit(0), 10)
        self.assertEqual(core.batch_limit(None), 10)
        self.assertEqual(core.batch_limit(float("nan")), 10)
        self.assertEqual(core.batch_limit(19), 10)
        self.assertEqual(core.batch_limit(31), 15)
        self.assertEqual(core.batch_limit(np.array([31.0])), 15)
        with self.assertRaises(ValueError):
            core.batch_limit([10, 20])
        self.assertFalse(core.split_required(15, 31))
        self.assertTrue(core.split_required(16, 31))
        self.assertFalse(core.split_required(10, 0))
        self.assertTrue(core.split_required(11, 0))
        # 成交量缺失：总张数 ≤ 10 可判定（不须拆）；> 10 报错
        self.assertFalse(core.split_required(10, None))
        self.assertFalse(core.split_required(3, float("nan")))
        for v in (None, float("nan"), np.array([np.nan])):
            with self.assertRaises(ValueError):
                core.split_required(14, v)
            with self.assertRaises(ValueError):
                core.strike_split_ok([8, 6], v)
            with self.assertRaises(ValueError):
                core.strike_split_ok([14], v)
            with self.assertRaises(ValueError):
                core.strike_split_ok([8, 6], v, limit=float("nan"))
        with self.assertRaises(ValueError):
            core.split_required(14, [1, 2])
        self.assertEqual(core.batch_plan(14, None), [10, 4])          # 排分批时缺失按每日 10 张（保守）
        # 单一行权价：总张数 ≤ 该行权价一日分批上限即合规（v0.2 字面要求 ≥ 2 个行权价，1–2 张永远无法下单）
        for n in (1, 2, 10):
            self.assertTrue(core.strike_split_ok([n]), n)
            self.assertTrue(core.strike_split_ok([n], prev_volume=0), n)
        with self.assertRaises(ValueError):                            # 不知成交量：上限只知 ≥ 10，无法判定
            core.strike_split_ok([11])
        self.assertTrue(core.strike_split_ok([11], prev_volume=22))
        self.assertFalse(core.strike_split_ok([12], prev_volume=22))
        self.assertTrue(core.strike_split_ok([12], limit=12))
        self.assertTrue(core.strike_split_ok([0, 12, 0], prev_volume=24))   # 零张数的腿不计
        # 超过上限就须拆：≤ 3 个行权价、单一 ≤ 60%
        self.assertTrue(core.strike_split_ok([12, 8], prev_volume=22))
        self.assertFalse(core.strike_split_ok([13, 7], prev_volume=22))
        self.assertFalse(core.strike_split_ok([5, 5, 5, 5], prev_volume=22))
        # 不需要拆分却拆了：不合规（核查员给出的 screen 输出实例）
        self.assertFalse(core.strike_split_ok([8, 6], prev_volume=228))   # AXTI：上限 114
        self.assertFalse(core.strike_split_ok([1, 1], prev_volume=100))   # LITE
        self.assertFalse(core.strike_split_ok([6, 4], prev_volume=0))     # MRVL：上限 10
        self.assertFalse(core.strike_split_ok([6, 4], limit=10))
        self.assertFalse(core.strike_split_ok([1, 1]))                     # 不给成交量，总张数 ≤ 10 也能判定
        self.assertTrue(core.strike_split_ok([30, 21], prev_volume=100))  # 上限 50 < 51
        self.assertTrue(core.strike_split_ok([6, 5], limit=10))
        self.assertTrue(core.strike_split_ok([6, 5], None, limit=10))    # limit 给了就不需要成交量
        self.assertFalse(core.strike_split_ok([8, 6], None, limit=114))  # AXTI 以 limit 给出
        # 与 split_required 一致：多个行权价合规 ⇒ 须拆分；单一行权价合规 ⇔ 不须拆分
        for n, v in [(14, 228), (2, 100), (10, 0), (11, 0), (51, 100), (50, 100), (16, 31)]:
            a = n // 2 + n % 2
            self.assertEqual(core.strike_split_ok([n], prev_volume=v), not core.split_required(n, v), (n, v))
            if n >= 2:
                self.assertEqual(core.strike_split_ok([a, n - a], prev_volume=v), core.split_required(n, v), (n, v))
        # batch_plan 与 batch_limit 一致
        for n, v in [(45, 30), (25, 4), (7, 1000), (101, 51)]:
            plan = core.batch_plan(n, v)
            self.assertEqual(sum(plan), n)
            self.assertLessEqual(max(plan), core.batch_limit(v))
            self.assertEqual(len(plan) == 1, not core.split_required(n, v))


# ---------------------------------------------------------------------------- (10)
class TestDrift(unittest.TestCase):
    def test_mu2_limit_and_gstar(self):
        m1 = 0.14
        inst = math.log(1.15) * math.log(2) / 1.0
        for T in [1e-6, 1e-8]:
            self.assertAlmostEqual(float(core.mu2(m1, T)), m1 - inst, places=6)
        self.assertAlmostEqual(float(core.mu2(m1, 0.0)), m1 - inst, places=15)
        # 与 select_calls.reversion_drift（瞬时）相同的极限
        self.assertAlmostEqual(float(core.reversion_avg(1e-9, 0.15, 2 / 12)), sc.reversion_drift(0.15, 2 / 12), places=6)
        # 与 strategy_support.reversion_avg_ratio 一致
        for T in [25 / 365, 70 / 365]:
            ratio = (1 - 2 ** (-T / 1.0)) / (T * math.log(2) / 1.0)
            self.assertAlmostEqual(float(core.reversion_avg(T)) / inst, ratio, places=12)
        # g* 反解 μ2
        for T in [25 / 365, 45 / 365, 70 / 365]:
            for g in [0.05, 0.15, 0.4]:
                for H in [1.0, 2 / 12]:
                    ms = float(core.mu2(m1, T, g, H))
                    self.assertAlmostEqual(float(core.g_star(m1, ms, T, H)), g, places=12)
        self.assertLess(float(core.g_star(0.14, 0.2, 0.1)), 0)
        self.assertEqual(float(core.g_star(0.14, -np.inf, 0.1)), np.inf)

    def test_mu_scenarios(self):
        d = core.mu_scenarios("INTC", 0.04, 2.5, 40 / 365, mu4=0.3)
        self.assertAlmostEqual(float(d["mu1"]), 0.04 + 2.0 * 0.05)
        self.assertEqual(d["base_key"], "mu2")
        self.assertAlmostEqual(float(d["mu_base"]), float(core.mu2(0.14, 40 / 365)))
        self.assertLess(float(d["mu3"]), float(d["mu2"]))
        d = core.mu_scenarios("MU", 0.04, 0.5, 40 / 365)
        self.assertAlmostEqual(float(d["mu1"]), 0.04 + 0.8 * 0.05)
        self.assertEqual(float(d["mu2"]), float(d["mu1"]))
        self.assertEqual(d["base_key"], "mu1")
        d = core.mu_scenarios("WDC", 0.04, 1.2, np.array([30, 60]) / 365)
        self.assertTrue(np.all(np.isnan(d["mu2"])))
        self.assertEqual(d["mu1"].shape, (2,))

    def test_mu4(self):
        rng = np.random.default_rng(8)
        lr = rng.normal(0.001, 0.03, 300)
        px = 50 * np.exp(np.concatenate([[0], np.cumsum(lr)]))
        m4, info = core.mu4_from_prices(px)
        w = lr[-252:]
        self.assertAlmostEqual(m4, w.sum() + 0.5 * 252 * np.mean(w ** 2), places=12)
        m4, info = core.mu4_from_prices(px[:200])
        self.assertTrue(np.isnan(m4))
        self.assertEqual(info["status"], "样本不足")


# ---------------------------------------------------------------------------- 其他
class TestMisc(unittest.TestCase):
    def test_constants_match_common(self):
        from cc14.model import common
        self.assertEqual(core.FEE, common.FEE)
        self.assertEqual(core.ERP, common.ERP)
        self.assertEqual(core.BETA_CLIP, common.BETA_CLIP)
        self.assertEqual(core.FUND_13F_TOTAL, common.FUND_13F_TOTAL)
        self.assertEqual(list(core.USER_OVERVALUED), common.USER_OVERVALUED)
        self.assertEqual(list(core.USER_FAIR), common.USER_FAIR)
        self.assertEqual(core.FEE, sc.FEE_PER_SHARE)

    def test_make_pricer(self):
        a = core.make_pricer(100, 110, 0.1, 0.03, 0.5, time_basis="calendar", cr1=0.0)
        self.assertAlmostEqual(float(a.V[0]), 0.25 * 0.1)
        b = core.make_pricer(100, 110, 0.1, 0.03, 0.5, N=25, n_ex=2)
        self.assertAlmostEqual(float(b.V[0]), 0.25 * 23 / 252)
        with self.assertRaises(ValueError):
            core.make_pricer(100, 110, 0.1, 0.03, 0.5, time_basis="calendar", div_amt=[1.0], div_tau=[0.05])

    def test_trading_vs_calendar(self):
        self.assertAlmostEqual(float(core.var_factor(N=28, n_ex=2)), 26 / 252)
        self.assertAlmostEqual(float(core.var_factor(T=0.1, time_basis="calendar")), 0.1)
        with self.assertRaises(ValueError):
            core.var_factor(T=0.1, time_basis="x")

    def test_forward_dividends(self):
        pr = core.Pricer([100, 100], [100, 100], [0.1, 0.1], 0.0, 0.5, 0.1,
                         div_amt=np.array([[1.0, 2.0], [np.nan, 1.0]]), div_tau=np.array([[0.05, 0.2], [np.nan, 0.1]]))
        F = pr.forward(0.2)
        self.assertAlmostEqual(F[0], 100 * math.exp(0.02) - 1.0 * math.exp(0.2 * 0.05))
        self.assertAlmostEqual(F[1], 100 * math.exp(0.02) - 1.0)
        # μ → −∞ 时 F^ex ≤ 0：赔付为 0
        m = pr.moments(-5000.0)
        self.assertTrue(np.all(m["C"] == 0) and np.all(m["P"] == 0))

    def test_jumps(self):
        jd = core.JumpDist.from_sample([-0.1, 0.0, 0.2])
        self.assertAlmostEqual(float(jd.weights @ np.exp(jd.normalized())), 1.0, places=14)
        np.testing.assert_allclose(jd.c_J(np.array([1.0, 2.0])), [jd.c_J(1.0), jd.c_J(2.0)])
        c = jd.convolve(jd)
        self.assertEqual(c.nodes.size, 9)
        self.assertAlmostEqual(float(c.weights.sum()), 1.0)
        # jump_scale：s·U 与直接给 s·U 的节点等价
        U = np.array([-1.2, -0.3, 0.1, 0.4, 1.0])
        a = core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1, cross=True, jumps=core.JumpDist.from_sample(U), jump_scale=0.07)
        b = core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1, cross=True, jumps=core.JumpDist.from_sample(0.07 * U))
        self.assertAlmostEqual(a.moments(0.1)["C"][0], b.moments(0.1)["C"][0], places=13)
        # 不跨财报的合约不受跳空影响
        c0 = core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1, cross=False, jumps=core.JumpDist.from_sample(U))
        d0 = core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1)
        self.assertEqual(c0.moments(0.1)["C"][0], d0.moments(0.1)["C"][0])

    def test_jumps_require_explicit_cross(self):
        # 给了 jumps 而 cross=None：报错，不静默按"不跨财报"定价
        jd = core.JumpDist.from_sample(np.array([-0.1, 0.0, 0.12]))
        with self.assertRaises(ValueError):
            core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1, jumps=jd)
        with self.assertRaises(ValueError):
            core.make_pricer(100, 105, 0.1, 0.03, 0.5, N=25, jumps=jd)
        with self.assertRaises(ValueError):
            core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1, jumps=jd, xi=core.XiSample.from_values(np.array([-1.0, 0.0, 1.0])))
        # 显式给 cross 时派生对象（with_spot、with_sigma、subset）照常工作并保留 cross
        pr = core.Pricer([100, 100], [105, 110], 0.1, 0.03, 0.5, 0.1, cross=[True, False], jumps=jd)
        self.assertEqual(pr.with_spot(101.0).cross.tolist(), [True, False])
        self.assertEqual(pr.with_sigma(0.6).cross.tolist(), [True, False])
        self.assertEqual(pr.subset([1]).cross.tolist(), [False])
        # 没有 jumps 时 cross 可省略（无跳空）
        self.assertFalse(core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1).cross.any())
        # bmax_table 显式传 cross，jumps 为 None 时也能用
        _, tab = core.bmax_table(100.0, 110.0, 0.1, 0.04, 0.6, [0.1], [0.1], [True], jumps=None)
        self.assertEqual(tab.shape, (len(core.BMAX_ROWS), 1))

    def test_filters_capacity(self):
        cap = core.capacity([100, 1000, 49, np.nan], [10, 2, 100, 5])
        np.testing.assert_array_equal(cap["cap_oi"], [20, 200, 9, 0])
        np.testing.assert_array_equal(cap["cap_vol"], [30, 6, 300, 15])
        np.testing.assert_array_equal(cap["cap_batch"], [50, 50, 250, 50])
        np.testing.assert_array_equal(cap["cap"], [20, 6, 9, 0])
        self.assertEqual(list(cap["binding"]), ["OI", "volume", "OI", "OI"])
        cap = core.capacity([150], [10])
        self.assertEqual(cap["binding"][0], "OI+volume")
        f = core.filters([0.05, 0.04, 1.0, 1.0], [0.055, 0.05, 1.2, 1.1], [100, 100, 100, 0], [10, 10, 10, 10], 20)
        np.testing.assert_array_equal(f["pass_bid"], [True, False, True, True])
        np.testing.assert_array_equal(f["pass_spread"], [True, False, False, True])
        np.testing.assert_array_equal(f["pass_oi"], [True, True, True, False])
        np.testing.assert_array_equal(f["pass_all"], [True, False, False, False])
        self.assertTrue(np.isnan(core.spread_ratio(1.0, 0.9)))

    def test_selection(self):
        ok = np.array([True, True, True, False, True])
        y = np.array([0.50004, 0.49996, 0.40, 0.9, 0.5])       # 前两者与最后一个按 0.01pp 并列
        pa = np.array([0.30, 0.20, 0.10, 0.0, 0.25])
        dte = np.array([30, 30, 30, 30, 30])
        k = np.array([10, 11, 12, 13, 14])
        order = core.rank_user_rule(ok, y, pa, dte, k)
        self.assertEqual(list(order), [1, 4, 0, 2])
        # 与 select_calls.pick_user_rule 一致
        df = pd.DataFrame({"ok": ok, "ann_bid_yield": y, "p_assign_s2": pa, "dte": dte, "strike": k})
        self.assertEqual(sc.pick_user_rule(df, "ok").name, order[0])
        o2 = core.rank_control_rule(ok, np.array([1.0, 3.0, 2.0, 9.0, 3.0]), np.array([30, 40, 30, 30, 30]), k)
        self.assertEqual(list(o2), [4, 1, 2, 0])
        self.assertEqual(len(core.rank_user_rule(np.zeros(3, bool), [1, 2, 3], [0, 0, 0], [1, 1, 1], [1, 2, 3])), 0)

    def test_stress_select(self):
        L = np.array([500.0, 300.0, 100.0, -50.0])
        s = core.select_with_stress([], L, 1000, 10, 10)
        self.assertEqual(s["status"], "no_sell")
        s = core.select_with_stress([0, 1, 2], L, 3000, 10, 10)
        self.assertEqual((s["status"], s["pick"], s["n"]), ("ok", 1, 10))
        self.assertEqual(s["n_tested"], [0, 1])
        s = core.select_with_stress([0, 1, 2], L, 950, 10, 10)
        self.assertEqual((s["status"], s["pick"], s["n"]), ("below_20pct", 2, 9))
        self.assertAlmostEqual(s["loss_20_usd"], 1000.0)
        s = core.select_with_stress([0, 1, 2], L, 950, 12, 9)
        self.assertEqual((s["status"], s["pick"], s["n"]), ("reduced", 2, 9))
        s = core.select_with_stress([0, 3], L, 0.0, 10, 10)
        self.assertEqual((s["status"], s["pick"]), ("ok", 3))
        # 压力损失与预算换算
        loss = core.stress_loss(100, 110, 2.0, 0.1, 0.0, math.log(1.3), 10)
        self.assertAlmostEqual(float(loss), (130 - 110 - 2.0 + 0.01) * 1000)
        b = core.name_budget(25, 5e6, 5e7)
        self.assertAlmostEqual(float(b), 25e-4 * core.FUND_13F_TOTAL * 0.1)
        self.assertAlmostEqual(float(core.d11_required(b, 5e6, 5e7)), 25.0)

    def test_coverage(self):
        cov, c = core.coverage_decision(True, 0.2, 0.3, True, True)
        self.assertEqual(cov, 0.30)
        for args in [(False, 0.2, 0.3, True, True), (True, np.nan, 0.3, True, True), (True, 0.3, 0.3, True, True),
                     (True, 0.2, 0.3, False, True), (True, 0.2, 0.3, True, False)]:
            self.assertEqual(core.coverage_decision(*args)[0], 0.20, args)
        np.testing.assert_array_equal(core.contracts_for([1360958, 499, 99], 0.20), [2721, 0, 0])
        self.assertEqual(int(core.contracts_for(1360958, 0.30)), sc.contracts_needed(1360958, 300))

    def test_stress_helpers(self):
        px = np.array([10, 11, 9, 12, 15, 14.0])
        self.assertAlmostEqual(core.max_n_day_log_gain(px, 2), math.log(15 / 9))
        self.assertTrue(np.isnan(core.max_n_day_log_gain(px, 6)))
        self.assertEqual(core.r_stress(np.nan, 0.4), 0.4)
        self.assertEqual(core.r_stress(0.5, 0.4), 0.5)
        P = np.array([[10, np.nan], [11, np.nan], [12, 20], [11, 22], [10, 21.0]])
        res = core.basket_worst_window(P, np.array([0.5, 0.5]), h=2)
        self.assertEqual(res["start"], 0)
        self.assertTrue(np.isnan(res["name_gain"][1]))
        # 模型 B 下 R_pool（μ = 0）
        u = (np.arange(100_000) + 0.5) / 100_000
        pr = core.Pricer(100, 100, 40 / 365, 0.04, 0.6, 26 / 252, xi=core.XiSample.from_values(ndtri(u)))
        q = pr.log_return_quantile(core.STRESS_Q, mu=0.0)[0]
        V = 0.36 * 26 / 252
        self.assertAlmostEqual(q, -0.5 * V + math.sqrt(V) * ndtri(0.995), places=3)   # 10 万点分层样本的离散误差

    def test_contract_metrics(self):
        rng = np.random.default_rng(9)
        pr, mu, p = _rand_pricer(rng, n=30)
        dte = np.round(pr.T * 365)
        mus = {"mu0": pr.r, "mu1": mu, "mu4": np.nan}
        df = core.contract_metrics(pr, p, p * 1.1, mus, mu, dte)
        self.assertEqual(len(df), 30)
        self.assertTrue(df["ex_mu4"].isna().all())
        np.testing.assert_allclose(df["ex_mu1"], df["ex_base"])
        self.assertLessEqual(float(df["decomp_residual"].abs().max()), 1e-12)
        self.assertTrue(((df["cvar5"] <= df["ex_base"] + 1e-12)).all())


class TestInputGuards(unittest.TestCase):
    """阶段二核查遗留：缺失或非法输入一律 ValueError，不静默当成确定的答案。"""

    def test_bmax_table_cross(self):
        jd = core.JumpDist.from_sample(np.array([-0.1, 0.0, 0.12]))
        args = (100.0, 110.0, 0.1, 0.04, 0.6, [0.1, 0.05], [0.1, 0.05])
        # 给了 jumps 而 cross=None：与 Pricer 一样报错（以前 np.asarray(None, bool) 静默变 False）
        with self.assertRaises(ValueError):
            core.bmax_table(*args, None, jumps=jd)
        for bad in ([True, None], [np.nan, 1.0], [True, 2], ["yes", False], [True, False, True]):
            with self.assertRaises(ValueError, msg=str(bad)):
                core.bmax_table(*args, bad, jumps=jd)
        # 合法形式：bool、0/1、单个值广播到每列；结果与 bool 写法相同
        _, t_bool = core.bmax_table(*args, [True, False], jumps=jd)
        _, t_int = core.bmax_table(*args, np.array([1, 0]), jumps=jd)
        _, t_obj = core.bmax_table(*args, np.array([True, 0.0], dtype=object), jumps=jd)
        np.testing.assert_array_equal(t_bool, t_int)
        np.testing.assert_array_equal(t_bool, t_obj)
        _, t_one = core.bmax_table(*args, [False], jumps=jd)
        _, t_ff = core.bmax_table(*args, [False, False], jumps=jd)
        np.testing.assert_array_equal(t_one, t_ff)
        # 跨财报确实改变结果（cross 没有被忽略）
        self.assertFalse(np.allclose(np.nan_to_num(t_bool[:, 0]), np.nan_to_num(t_ff[:, 0])))
        # 没有 jumps 时 cross 不起作用，可为 None
        _, t_none = core.bmax_table(*args, None, jumps=None)
        _, t_nj = core.bmax_table(*args, [True, True], jumps=None)
        np.testing.assert_array_equal(t_none, t_nj)

    def test_pricer_cross_values(self):
        jd = core.JumpDist.from_sample(np.array([-0.1, 0.0, 0.12]))
        for bad in ([None], [np.nan], np.array([np.nan, 1.0]), [True, None], [0.5]):
            with self.assertRaises(ValueError, msg=str(bad)):
                core.Pricer([100, 100], 105, 0.1, 0.03, 0.5, 0.1, cross=bad, jumps=jd)
        with self.assertRaises(ValueError):                            # 长度不符
            core.Pricer([100, 100, 100], 105, 0.1, 0.03, 0.5, 0.1, cross=[True, False], jumps=jd)
        pr = core.Pricer([100, 100], 105, 0.1, 0.03, 0.5, 0.1, cross=[1, 0], jumps=jd)
        self.assertEqual(pr.cross.tolist(), [True, False])
        self.assertEqual(core.Pricer(100, 105, 0.1, 0.03, 0.5, 0.1, cross=np.True_, jumps=jd).cross.tolist(), [True])

    def test_split_limit_validated(self):
        # 显式 limit 须为有限、≥ 10 的整数
        for bad in (float("nan"), float("inf"), 9, 0, -5, 12.5, "12"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                core.strike_split_ok([6, 5], limit=bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                core.strike_split_ok([3], limit=bad)                     # 总张数 ≤ 10 也校验
            with self.assertRaises(ValueError, msg=repr(bad)):
                core.strike_split_ok([8, 6], prev_volume=228, limit=bad)  # 不回退到 prev_volume
        self.assertTrue(core.strike_split_ok([12], limit=12.0))
        self.assertTrue(core.strike_split_ok([12], limit=np.int64(12)))
        self.assertTrue(core.strike_split_ok([6, 5], limit=10))
        # limit 与有效的 prev_volume 同时给出须一致
        self.assertFalse(core.strike_split_ok([8, 6], prev_volume=228, limit=114))
        with self.assertRaises(ValueError):
            core.strike_split_ok([8, 6], prev_volume=228, limit=10)
        self.assertTrue(core.strike_split_ok([6, 5], prev_volume=float("nan"), limit=10))   # 成交量缺失时只看 limit

    def test_leg_counts_validated(self):
        # NaN、负数、非整数的腿张数报错（以前 NaN、负数被 c > 0 静默丢掉）
        for bad in ([6, np.nan], [np.nan], [12, -2], [-1], [6, 5.5], [10.5], [None, 3], ["3"]):
            with self.assertRaises(ValueError, msg=str(bad)):
                core.strike_split_ok(bad, prev_volume=100)
            with self.assertRaises(ValueError, msg=str(bad)):
                core.strike_split_ok(bad, limit=10)
        # 整数值的浮点数照常（CSV 读出的 12.0）
        self.assertTrue(core.strike_split_ok(np.array([12.0, 8.0]), limit=10))
        self.assertTrue(core.strike_split_ok(np.array([0.0, 12.0]), limit=12))
        self.assertFalse(core.strike_split_ok([0, 0], limit=10))

    def test_split_required_totals(self):
        # 总张数须为有限、≥ 0 的整数：10.5 不能被 int() 截成 10 而判"不须拆"
        for bad in (10.5, 11.2, float("nan"), float("inf"), -1, None, "12"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                core.split_required(bad, 100)
            with self.assertRaises(ValueError, msg=repr(bad)):
                core.split_required(bad, None)
        self.assertFalse(core.split_required(10.0, None))
        self.assertTrue(core.split_required(np.int64(16), 31))
        self.assertTrue(core.split_required(16.0, 31))
        self.assertFalse(core.split_required(0, None))
        # 与 strike_split_ok 对同一类输入一致：非整数总张数两边都拒绝
        with self.assertRaises(ValueError):
            core.strike_split_ok([5.25, 5.25], prev_volume=0)
        with self.assertRaises(ValueError):
            core.split_required(10.5, 0)
        # 整数输入时两者仍互为补充
        for n, v in [(10, 0), (11, 0), (15, 31), (16, 31), (114, 228), (115, 228)]:
            self.assertEqual(core.strike_split_ok([float(n)], prev_volume=v), not core.split_required(float(n), v))

    def test_roll_reverse_asymmetry(self):
        # 模型 B 有新合约而模型 A 缺 E_new：报错；allow_model_a_only 也不放行
        with self.assertRaises(ValueError):
            core.roll_decision(H_A=1.0, ask=1.40, E_new_A=None, h=0.2, H_B=1.0, E_new_B=0.8)
        with self.assertRaises(ValueError):
            core.roll_decision(H_A=1.0, ask=1.40, E_new_A=None, h=0.2, H_B=1.0, E_new_B=0.8, allow_model_a_only=True)
        # E_new_B = 0 与 E_new_A = None 都表示没有新合约，照常
        r = core.roll_decision(H_A=3.0, ask=1.40, E_new_A=None, h=0.2, H_B=3.0, E_new_B=0.0)
        self.assertTrue(r["roll"])
        self.assertEqual(r["note"], "")
        # 两边都给：照常
        r = core.roll_decision(H_A=1.0, ask=1.40, E_new_A=1.0, h=0.2, H_B=1.0, E_new_B=0.8)
        self.assertTrue(r["roll"])
        # NaN 不当缺失，也不当"不换"
        for kw in (dict(H_A=np.nan), dict(ask=np.nan), dict(h=np.nan), dict(H_B=np.nan),
                   dict(E_new_A=np.nan), dict(E_new_B=np.nan), dict(H_A=None)):
            base = dict(H_A=3.0, ask=1.40, E_new_A=1.0, h=0.2, H_B=3.0, E_new_B=1.0)
            base.update(kw)
            with self.assertRaises(ValueError, msg=str(kw)):
                core.roll_decision(**base)


if __name__ == "__main__":
    unittest.main()
