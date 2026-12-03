"""cc14 定价与决策引擎（规格 research/cc14/MODEL_SPEC.md v0.3）。

覆盖规格：§2 目标量 X 的各变体；§3 模型 A（扩散 + 财报跳空，闭式，含股息远期 F^ex）；
§4 模型 B（给定 ξ 样本定价，M 归一）；§6 漂移情景 μ0–μ4、μ*、g*；§7 合约指标（E[X]、μ*、σ*、
P(被行权)、P(X<0)、CVaR5、精确三项分解、σ_M(K)、底价函数 p_min 与 Δ_M、容量三项）；
§9.1–9.2 过滤、选约与压力限额排序；§10 覆盖比例；§11 阈值表 B_max、换约判据、到期与下单数值；
§12 压力损失数值。

约定
- 纯函数与纯对象：不读写任何文件，不联网；输入全部由调用方给出（数据加载见 common.py）。
- 单位：价格、权利金、费用一律"美元/股"；T、τ、t_ex 为日历年（天数/365）；σ 为年化；
  μ、r 为年化连续复利；V 为 ln S_T 的扩散方差（无量纲）；概率在 [0, 1]。
- 向量化：Pricer 对一批合约（数组）同时计算，根求解也是向量化的（Illinois 割线法 + 定期二分）。
- 模型 A 与 B 统一写成 S_T = F·e^Y，E[e^Y] = 1：
    A：Y = −½V + √V·Z + (J − c_J)·1{跨财报}
    B：Y = √V·ξ − ln M + (J − c_J)·1{跨财报}，M = E_ξ[e^{√V·ξ}]
  所有量都由两个尾函数得到：t0(k) = P(Y > k)，t1(k) = E[e^Y·1{Y > k}]，k = ln(K/F)。
  C = F·t1(k) − K·t0(k)；P(被行权) = t0(k)。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.special import ndtr

# ------------------------------------------------------------------ 常量（与 common.py 一致，测试核对）
FEE = 0.01                      # 期权费用，美元/股（§1）
CR1_FIXED = 0.005               # c_R1 固定部分，美元/股（§1）
CR1_HALF_SPREAD = 0.0001        # c_R1 的半个股票价差，按 0.01%·S 计（§1）
TRADING_DAYS = 252
DAYS_PER_YEAR = 365.0
ERP = 0.05
BETA_CLIP = (0.8, 2.0)
G_BASE = 0.15                   # §6 μ2 的 g
H_BASE = 1.0                    # §6 μ2 的半衰期（年）
H_BELIEF = 2.0 / 12.0           # §6 μ3 的半衰期（年）
MU4_DAYS = 252
USER_OVERVALUED = ("INTC", "NBIS", "LITE", "CBRS")
USER_FAIR = ("MU", "HBM")
FUND_13F_TOTAL = 1_630_355_272.0
DTE_MIN, DTE_MAX = 25, 70       # §7 合约范围（日历日，含两端）
MIN_BID = 0.05                  # §9.1
MAX_SPREAD = 0.15               # §9.1，(a − b)/m
TIE_DECIMALS = 4                # §9.2：年化 bid 收益率（小数）按 0.0001 = 0.01 个百分点判并列
CVAR_ALPHA = 0.05
STRESS_Q = 0.995                # §12 R_pool 分位
D11_DEFAULT_BP = 25.0           # §12 默认建议
XI_H_GRID = (10, 15, 20, 25, 30, 35, 40, 45, 50)
PMIN_GRID = tuple(np.round(np.arange(0.94, 1.0601, 0.02), 2))     # §7 底价表 S'/S
BMAX_ROWS = tuple(np.round(np.arange(0.80, 1.4001, 0.05), 2))     # §11.2 阈值表 S/S_entry
PENNY_BREAK = 3.00              # §11.7 最小变动价位分界（≥ 3 美元用高档）
TICKS = {"penny": (0.01, 0.05), "nonpenny": (0.05, 0.10)}
EPS = 1e-12
_CHUNK = 2_000_000              # 跳空矩阵分块的元素上限
_EXP_CAP = 700.0                # 与 select_calls 相同：μT 截到 700，防止溢出


# ================================================================== 基础换算
def year_frac(t, e) -> float:
    """日历年期 (e − t).days / 365（§1 的 T）。t、e 为可转为 pandas.Timestamp 的日期。"""
    import pandas as pd
    return (pd.Timestamp(e) - pd.Timestamp(t)).days / DAYS_PER_YEAR


def c_r1(S):
    """被行权后买回股票的成本（美元/股）：0.005 + 0.01%·S（§1）。"""
    return CR1_FIXED + CR1_HALF_SPREAD * np.asarray(S, float)


def var_factor(T=None, N=None, n_ex=0, time_basis="trading"):
    """扩散方差系数 v，使 V = σ²·v（§3）。

    time_basis='trading'（基准）：v = (N − n_ex)/252，N 为 (t, e] 内交易时段数，n_ex 为被剔除的财报日数；
    time_basis='calendar'（兼容开关，只用于对 select_calls 的回归）：v = T（日历年）。
    """
    if time_basis == "trading":
        return (np.asarray(N, float) - np.asarray(n_ex, float)) / TRADING_DAYS
    if time_basis == "calendar":
        return np.asarray(T, float)
    raise ValueError(f"未知 time_basis: {time_basis}")


def nearest_h(n_eff, grid=XI_H_GRID):
    """模型 B：取网格中最接近 N − n_ex 的 h（§4）。网格间距 5，整数输入不会出现等距。"""
    g = np.asarray(grid)
    n = np.atleast_1d(np.asarray(n_eff, float))
    out = g[np.abs(n[:, None] - g[None, :]).argmin(axis=1)]
    return out if np.ndim(n_eff) else int(out[0])


# ================================================================== 跳空与 ξ 样本
@dataclass(frozen=True)
class JumpDist:
    """离散跳空分布（§5）。nodes = U（未归一的节点，可以是原始 J，也可以是标准化形状 U），weights 和为 1。

    每个合约的实际节点 J = s·U（s = jump_scale，默认 1），再减去 c_J(s) = ln Σ w·e^{s·U}，使 E[e^{J − c_J}] = 1。
    """
    nodes: np.ndarray
    weights: np.ndarray

    @staticmethod
    def from_sample(values, weights=None) -> "JumpDist":
        x = np.asarray(values, float).ravel()
        if x.size == 0:
            raise ValueError("跳空样本为空")
        w = np.full(x.size, 1.0 / x.size) if weights is None else np.asarray(weights, float).ravel() / float(np.sum(weights))
        return JumpDist(x, w)

    @staticmethod
    def normal(sd: float, n: int = 41) -> "JumpDist":
        """N(0, sd²) 的 Gauss–Hermite 节点（与 select_calls.normal_jump_nodes 相同）。"""
        x, w = np.polynomial.hermite_e.hermegauss(n)
        return JumpDist(sd * x, w / w.sum())

    def c_J(self, scale=1.0):
        """c_J(s) = ln Σ w·e^{s·U}（log-sum-exp，数值稳定）。scale 可为数组。"""
        s = np.atleast_1d(np.asarray(scale, float))
        a = s[:, None] * self.nodes[None, :]
        m = a.max(axis=1)
        out = m + np.log(np.exp(a - m[:, None]) @ self.weights)
        return out if np.ndim(scale) else float(out[0])

    def normalized(self, scale: float = 1.0) -> np.ndarray:
        """归一后的节点 s·U − c_J(s)。"""
        return scale * self.nodes - self.c_J(scale)

    def convolve(self, other: "JumpDist") -> "JumpDist":
        """两次独立跳空之和的分布（窗口内含两次财报时用）。"""
        x = (self.nodes[:, None] + other.nodes[None, :]).ravel()
        w = (self.weights[:, None] * other.weights[None, :]).ravel()
        return JumpDist(x, w)

    def mean_sd(self, scale: float = 1.0):
        J = scale * self.nodes
        m = float(self.weights @ J)
        return m, float(math.sqrt(self.weights @ (J - m) ** 2))


class XiSample:
    """模型 B 的标准化经验分布 ξ（§4），按值排序并带权重（和为 1）。

    from_values(xi, weights=None, names=None)：
      - weights 给定时直接用；
      - names 给定而 weights 为空时，按"名字等权、名字内观测等权"（§4 基准权重）；
      - 两者都空时观测等权。
    对给定 V 预计算尾部累积和（按 V 缓存），之后每次定价只做 searchsorted。
    """

    def __init__(self, xi, weights):
        x = np.asarray(xi, float).ravel()
        w = np.asarray(weights, float).ravel()
        ok = np.isfinite(x) & np.isfinite(w) & (w > 0)
        x, w = x[ok], w[ok]
        o = np.argsort(x, kind="mergesort")
        self.xi = x[o]
        self.w = w[o] / w.sum()
        # T0[i] = Σ_{l ≥ i} w_l（反向累加，末尾补 0）
        self._T0 = np.concatenate([np.cumsum(self.w[::-1])[::-1], [0.0]])
        self._cache: dict = {}

    @staticmethod
    def from_values(xi, weights=None, names=None) -> "XiSample":
        xi = np.asarray(xi, float).ravel()
        if weights is not None:
            return XiSample(xi, weights)
        if names is not None:
            names = np.asarray(names).ravel()
            u, inv, cnt = np.unique(names, return_inverse=True, return_counts=True)
            return XiSample(xi, 1.0 / (len(u) * cnt[inv]))
        return XiSample(xi, np.full(xi.size, 1.0 / xi.size))

    def prep(self, V: float):
        """返回 (a, T0, T1, lnM)：a = √V，T1[i] = Σ_{l≥i} w_l·e^{a·ξ_l}/M，lnM = ln Σ w·e^{aξ}。"""
        key = float(V)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        a = math.sqrt(max(key, 0.0))
        z = a * (self.xi - self.xi[-1])            # 以最大值为基准，避免溢出
        e = self.w * np.exp(z)
        Mp = e.sum()
        T1 = np.concatenate([np.cumsum(e[::-1])[::-1] / Mp, [0.0]])
        out = (a, self._T0, T1, math.log(Mp) + a * self.xi[-1])
        if len(self._cache) > 512:
            self._cache.clear()
        self._cache[key] = out
        return out

    def moments(self):
        m = float(self.w @ self.xi)
        return {"mean": m, "var": float(self.w @ (self.xi - m) ** 2), "n": int(self.xi.size)}


# ================================================================== 向量化求根
def _illinois(fun, lo, hi, flo, fhi, xtol, maxiter=400):
    """向量化 Illinois 割线法（每 4 步强制二分一次，保证对不连续函数也收敛）。

    fun(x, sel) 返回 sel（本地下标）对应合约在 x 处的函数值。要求 flo、fhi 异号且非零。
    返回根（区间宽度 ≤ xtol 时取中点；函数值恰为 0 时取该点）。
    """
    lo, hi = np.array(lo, float), np.array(hi, float)
    flo, fhi = np.array(flo, float), np.array(fhi, float)
    n = lo.size
    root = np.full(n, np.nan)
    last = np.zeros(n, np.int8)
    act = np.arange(n)
    for it in range(maxiter):
        if act.size == 0:
            break
        l, h, fl, fh = lo[act], hi[act], flo[act], fhi[act]
        with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
            x = h - fh * (h - l) / (fh - fl)
        bis = (it % 4 == 3) | ~np.isfinite(x) | (x <= l) | (x >= h)
        x = np.where(bis, 0.5 * (l + h), x)
        f = np.asarray(fun(x, act), float)
        zero = f == 0
        same_lo = np.sign(f) == np.sign(fl)
        la = last[act]
        nl = np.where(same_lo, x, l)
        nfl = np.where(same_lo, f, fl)
        nh = np.where(same_lo, h, x)
        nfh = np.where(same_lo, fh, f)
        nfh = np.where(same_lo & (la == -1) & ~bis, 0.5 * nfh, nfh)
        nfl = np.where(~same_lo & (la == 1) & ~bis, 0.5 * nfl, nfl)
        last[act] = np.where(bis, 0, np.where(same_lo, -1, 1))
        lo[act], hi[act], flo[act], fhi[act] = nl, nh, nfl, nfh
        conv = zero | (nh - nl <= xtol)
        root[act[conv]] = np.where(zero, x, 0.5 * (nl + nh))[conv]
        act = act[~conv]
    if act.size:
        root[act] = 0.5 * (lo[act] + hi[act])
    return root


def _gauss_tails(k, V, Jp, need_dens):
    """模型 A 的尾函数（逐节点，未加权）：t0 = Φ(d2)，t1 = e^{J'}Φ(d1)，dens = φ(d2)/√V。
    d2 = (J' − k − ½V)/√V。V = 0 时退化为示性函数。"""
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        sd = np.sqrt(np.maximum(V, 0.0))
        pos = sd > 0
        sds = np.where(pos, sd, 1.0)
        d2 = (Jp - k - 0.5 * V) / sds
        d1 = d2 + sds
        eJ = np.exp(Jp)
        ind = (Jp > k).astype(float)
        t0 = np.where(pos, ndtr(d2), ind)
        t1 = np.where(pos, eJ * ndtr(d1), eJ * ind)
        dens = np.where(pos, np.exp(-0.5 * d2 * d2) / (math.sqrt(2 * math.pi) * sds), 0.0) if need_dens else None
    t0 = np.where(np.isnan(t0), 0.0, t0)
    t1 = np.where(np.isnan(t1), 0.0, t1)
    return t0, t1, dens


def _div_matrix(div_amt, div_tau, n):
    if div_amt is None:
        return None, None
    D = np.asarray(div_amt, float)
    tau = np.asarray(div_tau, float)
    if D.ndim == 1:
        D = np.broadcast_to(D, (n, D.size))
        tau = np.broadcast_to(tau, (n, tau.size))
    if D.shape != (n, D.shape[1]) or tau.shape != D.shape:
        raise ValueError("div_amt/div_tau 须为 (k,) 共用或 (n, k) 逐合约")
    return np.array(D), np.array(tau)


def _cross_flags(cross, n, fn):
    """逐合约"是否跨财报"标志 → 长度 n 的 bool 数组。给了 jumps 才调用。

    只接受 bool 或 0/1（含 0.0/1.0）；cross 为 None、含 None/NaN 或其他值时报 ValueError。
    np.asarray(x, bool) 会把 None 变 False、NaN 变 True，缺失会被静默当成确定的答案，所以不用它。"""
    if cross is None:
        raise ValueError(f"{fn}：给了 jumps 必须显式给 cross（是否跨财报，逐合约 bool）；"
                         "不跨财报的合约传 cross=False，不能省略")
    a0 = np.atleast_1d(np.asarray(cross)).ravel()
    if a0.dtype.kind == "b":
        out = a0.astype(bool)
    elif a0.dtype.kind in "iuf":
        bad = ~np.isin(a0, (0, 1))            # NaN 也不在 {0, 1} 里
        if bad.any():
            i = int(np.flatnonzero(bad)[0])
            raise ValueError(f"{fn}：cross 第 {i} 个值 {a0[i]!r} 不是 bool 或 0/1（缺失不能当作不跨财报或跨财报）")
        out = a0 == 1
    else:                                     # object 等：逐个检查（None 在这里被拒绝）
        a = np.atleast_1d(np.asarray(cross, dtype=object)).ravel()
        out = np.empty(a.size, bool)
        for i, x in enumerate(a):
            if isinstance(x, (bool, np.bool_)):
                out[i] = bool(x)
            elif isinstance(x, (int, float, np.integer, np.floating)) and float(x) in (0.0, 1.0):
                out[i] = float(x) == 1.0
            else:
                raise ValueError(f"{fn}：cross 第 {i} 个值 {x!r} 不是 bool 或 0/1（缺失不能当作不跨财报或跨财报）")
    if out.size not in (1, n):
        raise ValueError(f"{fn}：cross 长度 {out.size} 与合约数 {n} 不符")
    return np.broadcast_to(out, (n,)).copy()


# ================================================================== 定价器
class Pricer:
    """一批合约的定价器（模型 A；给 xi 时为模型 B）。

    参数（均可为标量或长度 n 的数组，自动广播）
      S          标的现价（未复权，美元）
      K          行权价（美元）
      T          日历年期 (e − t).days/365
      r          连续复利无风险利率（年化）
      sigma      扩散波动 σ_P（年化）
      vfac       方差系数 v（V = σ²·v），由 var_factor() 得到
      cross      是否跨财报（bool 或 0/1；True 的合约才乘 e^{J − c_J}）。给了 jumps 就必须显式给 cross，
                 None 或含 None/NaN 时 ValueError（不静默按"不跨财报"或"跨财报"定价）；jumps 为 None 时忽略
      jumps      JumpDist 或 None
      jump_scale 每合约跳空尺度 s（J = s·U），默认 1
      div_amt, div_tau  股息金额（美元/股）与除息日距 t 的日历年；(k,) 为共用日程，(n, k) 为逐合约，
                 NaN 表示空位；只计入 0 < t_ex ≤ T 的股息（§3 F^ex）
      xi         XiSample → 模型 B；None → 模型 A
      fee        期权费用 f（美元/股）
      cr1        被行权回补成本（美元/股）；None 时按 c_r1(S)
    """

    def __init__(self, S, K, T, r, sigma, vfac, *, cross=None, jumps=None, jump_scale=None,
                 div_amt=None, div_tau=None, xi=None, fee=FEE, cr1=None):
        arrs = np.broadcast_arrays(*[np.atleast_1d(np.asarray(a, float)) for a in (S, K, T, r, sigma, vfac)])
        self.S, self.K, self.T, self.r, self.sigma, self.vfac = [np.array(a) for a in arrs]
        n = self.S.size
        self.n = n
        self.cross = np.zeros(n, bool) if jumps is None else _cross_flags(cross, n, "Pricer")
        self.jumps = jumps
        self.jscale = np.broadcast_to(np.atleast_1d(np.asarray(1.0 if jump_scale is None else jump_scale, float)), (n,)).copy()
        self.D, self.tau = _div_matrix(div_amt, div_tau, n)
        if self.D is not None:
            live = np.isfinite(self.D) & np.isfinite(self.tau) & (self.tau > 0) & (self.tau <= self.T[:, None] + EPS)
            self.D = np.where(live, self.D, 0.0)
            self.tau = np.where(live, self.tau, 0.0)
            if not live.any():
                self.D = self.tau = None
        self.xi = xi
        self.fee = np.broadcast_to(np.atleast_1d(np.asarray(fee, float)), (n,)).copy()
        self._cr1_default = cr1 is None
        self.cr1 = c_r1(self.S) if cr1 is None else np.broadcast_to(np.atleast_1d(np.asarray(cr1, float)), (n,)).copy()
        self.V = self.sigma ** 2 * self.vfac
        self._init_kw = dict(cross=self.cross if jumps is not None else None, jumps=jumps, jump_scale=self.jscale,
                             xi=xi)

    @property
    def model(self) -> str:
        return "A" if self.xi is None else "B"

    # ---------------------------------------------------------------- 派生
    def _clone(self, **over):
        kw = dict(S=self.S, K=self.K, T=self.T, r=self.r, sigma=self.sigma, vfac=self.vfac,
                  div_amt=None if self.D is None else self.D, div_tau=None if self.tau is None else self.tau,
                  fee=self.fee, cr1=None if self._cr1_default else self.cr1, **self._init_kw)
        kw.update(over)
        if "S" in over and self._cr1_default:
            kw["cr1"] = None
        return Pricer(kw.pop("S"), kw.pop("K"), kw.pop("T"), kw.pop("r"), kw.pop("sigma"), kw.pop("vfac"), **kw)

    def with_spot(self, S_new):
        """同一决策日参数（σ、J、μ、T 不变），只换现价 S'（§7 底价表）。股息金额不变。"""
        return self._clone(S=np.broadcast_to(np.asarray(S_new, float), self.S.shape).copy())

    def with_sigma(self, sigma_new):
        return self._clone(sigma=np.broadcast_to(np.asarray(sigma_new, float), self.S.shape).copy())

    def subset(self, idx):
        idx = np.asarray(idx)
        kw = dict(S=self.S[idx], K=self.K[idx], T=self.T[idx], r=self.r[idx], sigma=self.sigma[idx],
                  vfac=self.vfac[idx], fee=self.fee[idx], cr1=None if self._cr1_default else self.cr1[idx],
                  cross=self.cross[idx] if self.jumps is not None else None, jumps=self.jumps,
                  jump_scale=self.jscale[idx], xi=self.xi,
                  div_amt=None if self.D is None else self.D[idx], div_tau=None if self.tau is None else self.tau[idx])
        return Pricer(kw.pop("S"), kw.pop("K"), kw.pop("T"), kw.pop("r"), kw.pop("sigma"), kw.pop("vfac"), **kw)

    # ---------------------------------------------------------------- 远期
    def forward(self, mu, ii=None):
        """F^ex = S·e^{μT} − Σ_{0<t_ex≤T} D·e^{μ(T − t_ex)}（§3）。μ 标量或与 ii 同长。"""
        ii = slice(None) if ii is None else ii
        S, T = self.S[ii], self.T[ii]
        mu = np.asarray(mu, float)
        with np.errstate(over="ignore"):
            F = S * np.exp(np.minimum(mu * T, _EXP_CAP))
            if self.D is not None:
                D, tau = self.D[ii], self.tau[ii]
                mu2 = mu[:, None] if mu.ndim else mu
                F = F - (D * np.exp(np.minimum(mu2 * (T[:, None] - tau), _EXP_CAP))).sum(axis=1)
        return F

    # ---------------------------------------------------------------- 尾函数
    def _jnodes(self, ii):
        """归一后的跳空节点 s·U − c_J(s)，(len(ii), m)。c_J 按唯一尺度计算一次并缓存。"""
        U, w = self.jumps.nodes, self.jumps.weights
        if getattr(self, "_cJ", None) is None:
            su, inv = np.unique(self.jscale, return_inverse=True)
            self._cJ = np.asarray(self.jumps.c_J(su), float)[inv]
        s = self.jscale[ii]
        return s[:, None] * U[None, :] - self._cJ[ii][:, None], w

    def _tails(self, k, ii, need_dens=False, V=None):
        """t0(k) = P(Y > k)、t1(k) = E[e^Y 1{Y > k}]、dens(k)（仅模型 A）。k、ii 同长。"""
        ii = np.asarray(ii)
        k = np.asarray(k, float)
        V = self.V[ii] if V is None else np.asarray(V, float)
        n = ii.size
        t0, t1 = np.zeros(n), np.zeros(n)
        dens = np.zeros(n) if need_dens else None
        cr = self.cross[ii]
        nc = np.flatnonzero(~cr)
        cc = np.flatnonzero(cr)
        if self.xi is None:
            if nc.size:
                a, b, c = _gauss_tails(k[nc], V[nc], 0.0, need_dens)
                t0[nc], t1[nc] = a, b
                if need_dens:
                    dens[nc] = c
            if cc.size:
                m = self.jumps.nodes.size
                step = max(1, _CHUNK // m)
                for s in range(0, cc.size, step):
                    ch = cc[s:s + step]
                    Jp, w = self._jnodes(ii[ch])
                    a, b, c = _gauss_tails(k[ch, None], V[ch, None], Jp, need_dens)
                    t0[ch], t1[ch] = a @ w, b @ w
                    if need_dens:
                        dens[ch] = c @ w
            return t0, t1, dens
        # 模型 B：按 V 分组，组内对 ξ 排序数组做 searchsorted
        Vu, inv = np.unique(V, return_inverse=True)
        for g, Vg in enumerate(Vu):
            mem = np.flatnonzero(inv == g)
            a, T0, T1, lnM = self.xi.prep(Vg)
            for part, has_j in ((mem[~cr[mem]], False), (mem[cr[mem]], True)):
                if part.size == 0:
                    continue
                m = self.jumps.nodes.size if has_j else 1
                step = max(1, _CHUNK // m)
                for s in range(0, part.size, step):
                    ch = part[s:s + step]
                    if has_j:
                        Jp, w = self._jnodes(ii[ch])
                    else:
                        Jp, w = np.zeros((ch.size, 1)), np.ones(1)
                    kk = k[ch, None]
                    if a > 0:
                        with np.errstate(invalid="ignore"):
                            thr = (kk - Jp + lnM) / a
                        thr = np.where(np.isnan(thr), np.inf, thr)
                        idx = np.searchsorted(self.xi.xi, thr, side="right")
                        t0[ch] = T0[idx] @ w
                        t1[ch] = (np.exp(Jp) * T1[idx]) @ w
                    else:
                        ind = (Jp > kk).astype(float)
                        t0[ch] = ind @ w
                        t1[ch] = (np.exp(Jp) * ind) @ w
        return t0, t1, dens

    def _k(self, F, K):
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(F > 0, np.log(K / np.where(F > 0, F, 1.0)), np.inf)

    # ---------------------------------------------------------------- 期望赔付
    def moments(self, mu, ii=None):
        """C(μ) = E_P[(S_T − K)^+]、P(S_T > K)、EST = E[S_T·1{S_T > K}]、F^ex、dens（模型 A 的 ln 密度）。"""
        ii = np.arange(self.n) if ii is None else np.asarray(ii)
        F = self.forward(mu, ii)
        K = self.K[ii]
        k = self._k(F, K)
        t0, t1, dens = self._tails(k, ii, need_dens=self.xi is None)
        Fp = np.maximum(F, 0.0)
        EST = Fp * t1
        C = EST - K * t0
        C = np.maximum(C, 0.0)
        return {"C": C, "P": t0, "EST": EST, "F": F, "dens": dens, "t1": t1}

    def expected_excess(self, p, mu, variant="close", kappa=0.0, ii=None):
        """E[X | μ]（美元/股）与 P(被行权)（§2）。

        variant='close'：到期被行权，按到期收盘 R1 买回：X = p·e^{rT} − f − (S_T − K)^+ − c_R1·1{S_T>K}；
        variant='open'：次日开盘买回（R1-open）：S_open = S_T·e^{ε}，仅被行权情形替换；κ = ln E[e^ε]（默认 0，
                        此时期望与 close 相同，差别只在分布）。
        """
        ii = np.arange(self.n) if ii is None else np.asarray(ii)
        m = self.moments(mu, ii)
        pe = np.asarray(p, float) * np.exp(self.r[ii] * self.T[ii]) - self.fee[ii]
        if variant == "close":
            pay = m["C"]
        elif variant == "open":
            pay = math.exp(kappa) * m["EST"] - self.K[ii] * m["P"]
        else:
            raise ValueError(variant)
        return pe - pay - self.cr1[ii] * m["P"], m["P"]

    # ---------------------------------------------------------------- μ* 与 σ*
    def mu_star(self, p, xtol=1e-12):
        """盈亏平衡漂移 μ*：E[X | μ] = 0（§6.1）。E[X] 对 μ 单调不增。

        边界：p·e^{rT} ≤ f → −inf（任何 μ 都不划算）；括号扩展到 |μT| ≈ 600 仍不变号时返回 ±inf；T ≤ 0 → nan。
        括号扩展与 select_calls.solve_mu_star 相同（从 [−1, 1] 起倍增）。
        """
        p = np.broadcast_to(np.asarray(p, float), (self.n,))
        out = np.full(self.n, np.nan)
        pe = p * np.exp(self.r * self.T) - self.fee
        okT = self.T > 0
        neg = okT & (pe <= 0)
        out[neg] = -np.inf
        act = np.flatnonzero(okT & ~neg & np.isfinite(p))
        if act.size == 0:
            return out

        def f(mu, sel):
            ii = act[sel]
            return self.expected_excess(p[ii], mu, ii=ii)[0]

        lim = 600.0 / self.T[act]
        lo, hi = -np.ones(act.size), np.ones(act.size)
        allsel = np.arange(act.size)
        flo, fhi = f(lo, allsel), f(hi, allsel)
        while True:
            m = (flo <= 0) & (lo > -lim)
            if not m.any():
                break
            s = np.flatnonzero(m)
            lo[s] *= 2.0
            flo[s] = f(lo[s], s)
        while True:
            m = (fhi >= 0) & (hi < lim)
            if not m.any():
                break
            s = np.flatnonzero(m)
            hi[s] *= 2.0
            fhi[s] = f(hi[s], s)
        res = np.full(act.size, np.nan)
        res[flo <= 0] = -np.inf
        res[(flo > 0) & (fhi >= 0)] = np.inf
        s = np.flatnonzero((flo > 0) & (fhi < 0))
        if s.size:
            res[s] = _illinois(lambda x, sel: f(x, s[sel]), lo[s], hi[s], flo[s], fhi[s], xtol)
        out[act] = res
        return out

    def sigma_star(self, p, mu, xtol=1e-12):
        """盈亏平衡扩散波动 σ*：给定 μ（与跳空），E[X] = 0（§7）。仅模型 A。

        括号与 select_calls.solve_sigma_star 相同：下端 1e-6，上端 0.5 起倍增到 ≥ 10；
        下端仍不划算 → 0；上端仍划算 → inf；p·e^{rT} ≤ f 或 T ≤ 0 → 0。
        """
        if self.xi is not None:
            raise NotImplementedError("σ* 只对模型 A 定义（§7）")
        p = np.broadcast_to(np.asarray(p, float), (self.n,))
        mu = np.broadcast_to(np.asarray(mu, float), (self.n,))
        out = np.zeros(self.n)
        pe = p * np.exp(self.r * self.T) - self.fee
        act = np.flatnonzero((self.T > 0) & (pe > 0))
        if act.size == 0:
            return out
        F = self.forward(mu[act], act)
        k = self._k(F, self.K[act])
        Fp = np.maximum(F, 0.0)

        def f(sg, sel):
            ii = act[sel]
            t0, t1, _ = self._tails(k[sel], ii, V=np.asarray(sg) ** 2 * self.vfac[ii])
            C = np.maximum(Fp[sel] * t1 - self.K[ii] * t0, 0.0)
            return pe[ii] - C - self.cr1[ii] * t0

        allsel = np.arange(act.size)
        lo = np.full(act.size, 1e-6)
        hi = np.full(act.size, 0.5)
        flo, fhi = f(lo, allsel), f(hi, allsel)
        while True:
            m = (fhi >= 0) & (hi < 10.0)
            if not m.any():
                break
            s = np.flatnonzero(m)
            hi[s] *= 2.0
            fhi[s] = f(hi[s], s)
        res = np.full(act.size, np.nan)
        res[flo <= 0] = 0.0
        res[(flo > 0) & (fhi >= 0)] = np.inf
        s = np.flatnonzero((flo > 0) & (fhi < 0))
        if s.size:
            res[s] = _illinois(lambda x, sel: f(x, s[sel]), lo[s], hi[s], flo[s], fhi[s], xtol)
        out[act] = res
        return out

    # ---------------------------------------------------------------- 分布、尾部风险
    def _y_bounds(self, ii):
        V = self.V[ii]
        if self.jumps is not None:
            Jp, _ = self._jnodes(ii)
            jl = np.where(self.cross[ii], Jp.min(axis=1), 0.0)
            jh = np.where(self.cross[ii], Jp.max(axis=1), 0.0)
        else:
            jl = jh = np.zeros(ii.size)
        if self.xi is None:
            sd = np.sqrt(V)
            return -0.5 * V - 40 * sd + jl - 1.0, -0.5 * V + 40 * sd + jh + 1.0
        a = np.sqrt(V)
        lnM = np.array([self.xi.prep(v)[3] for v in V])
        return a * self.xi.xi[0] - lnM + jl - 1.0, a * self.xi.xi[-1] - lnM + jh + 1.0

    def y_quantile(self, q, ii=None, xtol=1e-12):
        """Y（ln(S_T/F)）的 q 分位：最小的 y 使 P(Y > y) ≤ 1 − q。"""
        ii = np.arange(self.n) if ii is None else np.asarray(ii)
        alpha = 1.0 - q
        lo, hi = self._y_bounds(ii)

        def f(y, sel):
            return self._tails(y, ii[sel])[0] - alpha

        allsel = np.arange(ii.size)
        return _illinois(f, lo, hi, f(lo, allsel), f(hi, allsel), xtol)

    def quantile(self, mu, q=0.95, ii=None):
        """S_T 的 q 分位（美元），如 q95（§3）。"""
        ii = np.arange(self.n) if ii is None else np.asarray(ii)
        F = self.forward(mu, ii)
        return np.maximum(F, 0.0) * np.exp(self.y_quantile(q, ii))

    def log_return_quantile(self, q, mu=0.0, ii=None):
        """ln(S_T/S) 的 q 分位 = ln(F^ex/S) + y_q。§12 R_pool：模型 B、μ = 0、q = 0.995（含 J）。"""
        ii = np.arange(self.n) if ii is None else np.asarray(ii)
        F = self.forward(mu, ii)
        return np.log(F / self.S[ii]) + self.y_quantile(q, ii)

    def prob_loss(self, p, mu):
        """P(X < 0 | μ)（到期收盘口径）。X < 0 ⇔ S_T > K + max(0, p·e^{rT} − f − c_R1)；p·e^{rT} − f < 0 时恒为 1。"""
        p = np.broadcast_to(np.asarray(p, float), (self.n,))
        ii = np.arange(self.n)
        pe = p * np.exp(self.r * self.T) - self.fee
        Kx = self.K + np.maximum(0.0, pe - self.cr1)
        F = self.forward(mu, ii)
        t0, _, _ = self._tails(self._k(F, Kx), ii)
        return np.where(pe < 0, 1.0, t0)

    def cvar(self, p, mu, alpha=CVAR_ALPHA):
        """CVaR_α = 最差 α 情形的平均 X（§7）。X 随 S_T 不增，所以最差 α 就是 S_T 最高的 α。

        CVaR = p·e^{rT} − f − {E[((S_T−K)^+ + c_R1·1{S_T>K})·1{S_T>q}] + (α − P(S_T>q))·g(q)}/α，
        q 为 S_T 的 1−α 分位，g(q) 为 q 处的赔付；连续分布时修正项为 0，c_R1 = 0 时即规格原式。
        """
        p = np.broadcast_to(np.asarray(p, float), (self.n,))
        ii = np.arange(self.n)
        F = self.forward(mu, ii)
        Fp = np.maximum(F, 0.0)
        yq = self.y_quantile(1.0 - alpha, ii)
        k = self._k(F, self.K)
        yt = np.maximum(yq, k)
        t0, t1, _ = self._tails(yt, ii)
        tail = Fp * t1 - self.K * t0 + self.cr1 * t0
        p_gt, _, _ = self._tails(yq, ii)
        sq = Fp * np.exp(yq)
        gq = np.maximum(sq - self.K, 0.0) + self.cr1 * (sq > self.K)
        tail = tail + (alpha - p_gt) * gq
        pe = p * np.exp(self.r * self.T) - self.fee
        return pe - tail / alpha

    # ---------------------------------------------------------------- 分解、σ_M、底价
    def decompose(self, bid, ask, mu_base):
        """精确三项分解（§7，p = bid）：E[X] = 摩擦 + 波动溢价 − 漂移成本。

        摩擦 = (b − m)·e^{rT} − f − c_R1·P(被行权 | μ_base)
        波动溢价 = m·e^{rT} − C(r)
        漂移成本 = C(μ_base) − C(r)
        返回 dict：friction, vol_premium, drift_cost, ex（直接计算的 E[X]）, residual（三项和 − ex）,
        C_r, C_base, P_base, sigma_M。
        """
        b = np.broadcast_to(np.asarray(bid, float), (self.n,))
        a = np.broadcast_to(np.asarray(ask, float), (self.n,))
        m = 0.5 * (a + b)
        g = np.exp(self.r * self.T)
        mb = self.moments(mu_base)
        mr = self.moments(self.r)
        ex, _ = self.expected_excess(b, mu_base)
        fr = (b - m) * g - self.fee - self.cr1 * mb["P"]
        vp = m * g - mr["C"]
        dc = mb["C"] - mr["C"]
        return {"friction": fr, "vol_premium": vp, "drift_cost": dc, "ex": ex,
                "residual": fr + vp - dc - ex, "C_r": mr["C"], "C_base": mb["C"], "P_base": mb["P"],
                "sigma_M": black_implied_vol(np.exp(-self.r * self.T) * mr["C"], mr["F"], self.K, self.T, self.r)}

    def model_vol(self):
        """σ_M(K) = Black 隐含波动（远期 F^ex(r)，年期 T）of e^{−rT}·C(r)（§7）。"""
        mr = self.moments(self.r)
        return black_implied_vol(np.exp(-self.r * self.T) * mr["C"], mr["F"], self.K, self.T, self.r)

    def hold_value(self, mu):
        """持有短 call 的预期负债现值 H = C(μ)·e^{−rT}（§11.3；T 此时为剩余期 τ）。"""
        return self.moments(mu)["C"] * np.exp(-self.r * self.T)

    def p_min(self, mu):
        """底价 p_min = (C(μ) + f + c_R1·P(被行权))·e^{−rT}（§7），即 E[X] = 0 的卖价。"""
        m = self.moments(mu)
        return (m["C"] + self.fee + self.cr1 * m["P"]) * np.exp(-self.r * self.T)

    def p_min_delta(self, mu):
        """Δ_M = ∂p_min/∂S（解析；模型 B 的 P 为阶梯函数，取几乎处处导数，即不含 P 的跳跃）。
        ∂F/∂S = e^{μT}（股息金额固定）；∂C/∂S = e^{μT}·t1；∂P/∂S = e^{μT}·dens/F；c_R1 默认口径另加 0.0001·P。"""
        m = self.moments(mu)
        dF = np.exp(np.minimum(np.asarray(mu, float) * self.T, _EXP_CAP))
        dC = dF * m["t1"]
        dP = dF * m["dens"] / np.maximum(m["F"], EPS) if m["dens"] is not None else 0.0
        dcr = CR1_HALF_SPREAD if self._cr1_default else 0.0
        return (dC + dcr * m["P"] + self.cr1 * dP) * np.exp(-self.r * self.T)

    def p_min_grid(self, mu, mults=PMIN_GRID):
        """底价表：返回 (mults, 表 (n, len(mults)))，表[i, j] = p_min(S_i × mults_j)。μ 与其余参数固定。"""
        mults = np.asarray(mults, float)
        tab = np.column_stack([self.with_spot(self.S * m).p_min(mu) for m in mults])
        return mults, tab


def make_pricer(S, K, T, r, sigma, *, N=None, n_ex=0, time_basis="trading", **kw):
    """按 time_basis 构造 Pricer（§3）。'trading'：V = σ²(N − n_ex)/252；'calendar'（兼容开关）：V = σ²T，
    此时不允许股息（规格：无股息）。与 select_calls 回归时还须传 cr1=0（旧脚本的 X 不含 c_R1）。"""
    if time_basis == "calendar" and kw.get("div_amt") is not None:
        raise ValueError("time_basis='calendar' 是回归兼容口径，不允许股息")
    return Pricer(S, K, T, r, sigma, var_factor(T=T, N=N, n_ex=n_ex, time_basis=time_basis), **kw)


# ================================================================== Black 隐含波动
def black_price(F, K, T, r, sigma):
    """Black-76 call：e^{−rT}[F·Φ(d1) − K·Φ(d2)]。"""
    F, K, T, sigma = np.broadcast_arrays(*[np.asarray(a, float) for a in (F, K, T, sigma)])
    r = np.asarray(r, float)
    sd = sigma * np.sqrt(T)
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(F / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    return np.exp(-r * T) * (F * ndtr(d1) - K * ndtr(d2))


def black_implied_vol(price, F, K, T, r, xtol=1e-12):
    """Black-76 隐含波动（向量化）。价格不在 (内在价值, e^{−rT}F) 内时返回 nan。"""
    price, F, K, T, r = np.broadcast_arrays(*[np.atleast_1d(np.asarray(a, float)) for a in (price, F, K, T, r)])
    out = np.full(price.shape, np.nan)
    disc = np.exp(-r * T)
    intr = disc * np.maximum(F - K, 0.0)
    ok = np.isfinite(price) & (F > 0) & (T > 0) & (price > intr + 1e-14) & (price < disc * F)
    s = np.flatnonzero(ok)
    if s.size == 0:
        return out

    def f(sg, sel):
        j = s[sel]
        return black_price(F[j], K[j], T[j], r[j], sg) - price[j]

    lo, hi = np.full(s.size, 1e-8), np.full(s.size, 20.0)
    allsel = np.arange(s.size)
    flo, fhi = f(lo, allsel), f(hi, allsel)
    good = (flo < 0) & (fhi > 0)
    res = np.full(s.size, np.nan)
    g = np.flatnonzero(good)
    if g.size:
        res[g] = _illinois(lambda x, sel: f(x, g[sel]), lo[g], hi[g], flo[g], fhi[g], xtol)
    out[s] = res
    return out


# ================================================================== §2 已实现 X（逐笔，美元/股）
def x_expiry(p, S_T, K, T, r, fee=FEE, cr1=None):
    """到期、按到期收盘 R1 买回：X = p·e^{rT} − f − (S_T − K)^+ − c_R1·1{S_T > K}。cr1 默认 c_r1(S_T)。"""
    S_T = np.asarray(S_T, float)
    cr1 = c_r1(S_T) if cr1 is None else cr1
    return np.asarray(p) * np.exp(np.asarray(r) * np.asarray(T)) - fee - np.maximum(S_T - K, 0.0) - cr1 * (S_T > K)


def x_expiry_open(p, S_T, S_open, K, T, r, fee=FEE, cr1=None):
    """到期、次日开盘买回（R1-open）：仅被行权（S_T > K）时把 S_T 换成 S_open。"""
    S_T, S_open = np.asarray(S_T, float), np.asarray(S_open, float)
    cr1 = c_r1(S_open) if cr1 is None else cr1
    asg = S_T > K
    return (np.asarray(p) * np.exp(np.asarray(r) * np.asarray(T)) - fee
            - np.where(asg, S_open - K, 0.0) - cr1 * asg)


def x_buyback(p, a_tau, T, tau, r, fee=FEE):
    """τ 日提前买回（价格 a_τ）：X = p·e^{rT} − f − (a_τ + f)·e^{r(T − τ)}。τ 为自 t 起的日历年。"""
    return (np.asarray(p) * np.exp(np.asarray(r) * np.asarray(T)) - fee
            - (np.asarray(a_tau) + fee) * np.exp(np.asarray(r) * (np.asarray(T) - np.asarray(tau))))


def x_early_exercise(p, S_tau, K, D, T, tau, r, fee=FEE, cr1=None):
    """除息前被提前行权：X = p·e^{rT} − f − (S_τ − K)·e^{r(T − τ)} − c_R1 − D。"""
    S_tau = np.asarray(S_tau, float)
    cr1 = c_r1(S_tau) if cr1 is None else cr1
    return (np.asarray(p) * np.exp(np.asarray(r) * np.asarray(T)) - fee
            - (S_tau - K) * np.exp(np.asarray(r) * (np.asarray(T) - np.asarray(tau))) - cr1 - np.asarray(D))


# ================================================================== §6 漂移情景
def mu1(r, beta, erp=ERP, clip=BETA_CLIP):
    """μ1 = r + β·ERP，β 截到 [0.8, 2.0]。"""
    return np.asarray(r, float) + np.clip(np.asarray(beta, float), *clip) * erp


def reversion_avg(T, g=G_BASE, H=H_BASE):
    """期内平均回归速度 ln(1+g)·(1 − 2^{−T/H})/T；T → 0 的极限为瞬时速度 ln(1+g)·ln2/H。"""
    T = np.asarray(T, float)
    lam = math.log(2.0) / H
    with np.errstate(invalid="ignore", divide="ignore"):
        v = math.log1p(g) * (-np.expm1(-lam * T)) / T
    return np.where(T > 0, v, math.log1p(g) * lam)


def mu2(mu_1, T, g=G_BASE, H=H_BASE):
    """μ2(T) = μ1 − ln(1+g)·(1 − 2^{−T/H})/T（§6.2）。"""
    return np.asarray(mu_1, float) - reversion_avg(T, g, H)


def mu3(mu_1, T, g=G_BASE):
    """μ3(T)：同 μ2，H = 2/12 年。"""
    return mu2(mu_1, T, g, H_BELIEF)


def g_star(mu_1, mu_s, T, H=H_BASE):
    """要求的高估幅度 g* = exp((μ1 − μ*)·T/(1 − 2^{−T/H})) − 1（§6.4）。μ2 的反函数：g_star(μ1, μ2(μ1,T,g), T) = g。
    结果 ≤ 0 表示不需要任何高估（μ* ≥ μ1）；μ* = −inf → inf。"""
    T = np.asarray(T, float)
    lam = math.log(2.0) / H
    with np.errstate(over="ignore", invalid="ignore"):
        return np.expm1((np.asarray(mu_1, float) - np.asarray(mu_s, float)) * T / (-np.expm1(-lam * T)))


def mu4_from_prices(prices, n=MU4_DAYS):
    """μ4 = 过去 n 个交易日的年化对数收益 + ½σ̂²（§6.2）；σ̂² = 252·mean(r²)（含财报日的 RMS）。

    prices：按时间升序、截至决策日（含）的收盘序列（调用方决定用复权收盘）。需要 ≥ n+1 个有效价格；
    否则返回 (nan, 信息) 并标"样本不足"。返回 (mu4, dict)。
    """
    x = np.asarray(prices, float)
    x = x[np.isfinite(x)]
    if x.size < n + 1:
        return float("nan"), {"status": "样本不足", "n_prices": int(x.size)}
    w = x[-(n + 1):]
    lr = np.diff(np.log(w))
    ann_log = float(np.log(w[-1] / w[0]) * TRADING_DAYS / n)
    s2 = float(TRADING_DAYS * np.mean(lr ** 2))
    return ann_log + 0.5 * s2, {"status": "ok", "ann_log_return": ann_log, "sigma_rms": math.sqrt(s2), "n": n}


def mu_scenarios(ticker, r, beta, T, mu4=float("nan"), g=G_BASE):
    """§6 各情景与决策基准。返回 dict：mu0, mu1, mu2, mu3, mu4, mu_base, base_key。

    μ2、μ3 只给用户判定高估的 INTC NBIS LITE CBRS；MU HBM 的 μ2 = μ3 = μ1；其余名字为 nan。
    μ_base：高估四只用 μ2，其余用 μ1。T 可为数组（逐合约）。
    """
    T = np.asarray(T, float)
    m1 = mu1(r, beta) + 0.0 * T
    if ticker in USER_OVERVALUED:
        m2, m3 = mu2(m1, T, g), mu3(m1, T, g)
    elif ticker in USER_FAIR:
        m2 = m3 = m1
    else:
        m2 = m3 = np.full(np.shape(m1), np.nan)
    base_key = "mu2" if ticker in USER_OVERVALUED else "mu1"
    out = {"mu0": np.asarray(r, float) + 0.0 * T, "mu1": m1, "mu2": m2, "mu3": m3,
           "mu4": np.asarray(mu4, float) + 0.0 * T}
    out["mu_base"] = out[base_key]
    out["base_key"] = base_key
    return out


# ================================================================== §7、§9.1 过滤、容量、最小变动价位
def spread_ratio(bid, ask):
    """(a − b)/m；ask ≤ 0、ask < bid、bid < 0 或非有限值 → nan。"""
    b, a = np.broadcast_arrays(np.asarray(bid, float), np.asarray(ask, float))
    ok = np.isfinite(b) & np.isfinite(a) & (a > 0) & (b >= 0) & (a >= b)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(ok, (a - b) / (0.5 * (a + b)), np.nan)


def capacity(oi, volume):
    """容量三项（§7，张）：cap_oi = floor(20%·OI)；cap_vol = 3 × 当日成交量；
    cap_batch = 5 个交易日 × 每日上限 max(10, floor(50% × 成交量))（§11.7 分批规则，按决策日成交量）。
    返回 dict：cap_oi, cap_vol, cap_batch, cap（三者最小）, binding（约束项名，并列用 '+' 连接）。"""
    oi = np.nan_to_num(np.asarray(oi, float), nan=0.0)
    vol = np.nan_to_num(np.asarray(volume, float), nan=0.0)
    oi_i = np.floor(oi + 1e-9).astype(np.int64)
    vol_i = np.floor(vol + 1e-9).astype(np.int64)
    c_oi = oi_i // 5
    c_vol = 3 * vol_i
    c_b = 5 * np.maximum(10, vol_i // 2)
    cap = np.minimum(np.minimum(c_oi, c_vol), c_b)
    names = np.array(["OI", "volume", "batch"])
    stack = np.stack(np.broadcast_arrays(c_oi, c_vol, c_b), axis=-1)
    bind = stack == cap[..., None]
    binding = np.array(["+".join(names[row]) for row in bind.reshape(-1, 3)]).reshape(np.shape(cap))
    return {"cap_oi": c_oi, "cap_vol": c_vol, "cap_batch": c_b, "cap": cap, "binding": binding}


def filters(bid, ask, oi, volume, n_contracts, min_bid=MIN_BID, max_spread=MAX_SPREAD):
    """§9.1 过滤：bid ≥ 0.05；价差 ≤ 15%；OI > 0；张数 ≤ 容量。返回 dict（各项 bool 数组、价差、容量三项）。"""
    b = np.asarray(bid, float)
    sr = spread_ratio(bid, ask)
    cap = capacity(oi, volume)
    oi_ = np.nan_to_num(np.asarray(oi, float), nan=0.0)
    n = np.asarray(n_contracts)
    pb = np.isfinite(b) & (b >= min_bid - EPS)
    ps = np.isfinite(sr) & (sr <= max_spread + EPS)
    po = oi_ > 0
    pc = n <= cap["cap"]
    return {"spread": sr, "pass_bid": pb, "pass_spread": ps, "pass_oi": po, "pass_capacity": pc,
            "pass_all": pb & ps & po & pc, **cap}


def tick_size(price, tick_class):
    """最小变动价位（§11.7）：penny 类 < 3 美元 0.01、≥ 3 美元 0.05；非 penny 类 0.05、0.10。"""
    lo, hi = TICKS[_tc(tick_class)]
    return np.where(np.asarray(price, float) < PENNY_BREAK - 1e-9, lo, hi)


def _tc(tick_class):
    t = str(tick_class).lower().replace("-", "").replace("_", "").replace(" ", "")
    if t in ("penny",):
        return "penny"
    if t in ("nonpenny",):
        return "nonpenny"
    raise ValueError(f"未知最小变动价位类别: {tick_class}")


def round_sell_up(price, tick_class):
    """卖价向上取整到合法价位（§7、§11.7）。按整数美分计算；跨过 3 美元时改用高档价位。"""
    lo, hi = TICKS[_tc(tick_class)]
    c = np.round(np.asarray(price, float) * 100.0, 6)
    l_, h_ = round(lo * 100), round(hi * 100)
    up_lo = np.ceil(c / l_ - 1e-9) * l_
    up_hi = np.ceil(c / h_ - 1e-9) * h_
    out = np.where(up_lo < PENNY_BREAK * 100 - 1e-9, up_lo, up_hi)
    return np.round(out / 100.0, 2)


def round_buy_down(price, tick_class):
    """买价向下取整到合法价位（阈值表 B_max 等买回限价）。"""
    lo, hi = TICKS[_tc(tick_class)]
    c = np.round(np.asarray(price, float) * 100.0, 6)
    l_, h_ = round(lo * 100), round(hi * 100)
    dn_lo = np.floor(c / l_ + 1e-9) * l_
    dn_hi = np.floor(c / h_ + 1e-9) * h_
    out = np.where(c < PENNY_BREAK * 100 - 1e-9, dn_lo, dn_hi)
    return np.round(out / 100.0, 2)


def infer_tick_class(quotes):
    """由链上报价推断类别：< 3 美元的报价有非 0.05 倍数，或 ≥ 3 美元的报价有非 0.10 倍数 → penny；
    否则 nonpenny（其价位在两类中都合法，是保守取法）。返回 (类别, 证据 dict)。"""
    q = np.asarray(quotes, float)
    q = q[np.isfinite(q) & (q > 0)]
    cents = np.round(q * 100).astype(np.int64)
    lo_bad = int(((q < PENNY_BREAK) & (cents % 5 != 0)).sum())
    hi_bad = int(((q >= PENNY_BREAK) & (cents % 10 != 0)).sum())
    cls = "penny" if (lo_bad or hi_bad) else "nonpenny"
    return cls, {"n_quotes": int(q.size), "n_lo_not_005": lo_bad, "n_hi_not_010": hi_bad}


# ================================================================== §9.2 选约与压力限额
def rank_user_rule(ok, ann_yield, p_assign, dte, strike):
    """用户规则排序（通过判定的合约下标）：年化 bid 收益率（小数）按 4 位小数（0.01 个百分点）降序，
    并列取 P(被行权) 低者，再按 DTE 短、行权价高（与 select_calls.pick_user_rule 相同）。"""
    ok = np.asarray(ok, bool)
    idx = np.flatnonzero(ok)
    y = np.round(np.asarray(ann_yield, float)[idx], TIE_DECIMALS)
    keys = (-np.asarray(strike, float)[idx], np.asarray(dte, float)[idx], np.asarray(p_assign, float)[idx], -y)
    return idx[np.lexsort(keys)]


def rank_control_rule(ok, ann_ex, dte, strike):
    """对照规则排序：年化 E[X | μ_base] 降序，并列 DTE 短、行权价高。"""
    ok = np.asarray(ok, bool)
    idx = np.flatnonzero(ok)
    keys = (-np.asarray(strike, float)[idx], np.asarray(dte, float)[idx], -np.asarray(ann_ex, float)[idx])
    return idx[np.lexsort(keys)]


def stress_loss(S, K, p, T, r, R_stress, n_contracts=1, fee=FEE):
    """单名压力损失（美元，§12）= [(S·e^{R} − K)^+ − p·e^{rT} + f] × 100 × 张数。可为负（权利金大于压力赔付）。"""
    per_sh = (np.maximum(np.asarray(S, float) * np.exp(np.asarray(R_stress, float)) - K, 0.0)
              - np.asarray(p, float) * np.exp(np.asarray(r, float) * np.asarray(T, float)) + fee)
    return per_sh * 100.0 * np.asarray(n_contracts, float)


def usd_to_bp(usd, total=FUND_13F_TOTAL):
    return np.asarray(usd, float) / total * 1e4


def name_budget(d11_bp, mv_name, mv_ab_total, total=FUND_13F_TOTAL):
    """分配到名字的压力预算（美元）= D11 × 13F 总市值 × 该名字持仓市值 ÷ A、B 层持仓市值合计（§12）。"""
    return d11_bp / 1e4 * total * np.asarray(mv_name, float) / mv_ab_total


def d11_required(loss_usd, mv_name, mv_ab_total, total=FUND_13F_TOTAL):
    """使该名字预算恰好覆盖给定压力损失（美元）所需的 D11（bp）。"""
    return np.asarray(loss_usd, float) * mv_ab_total / np.asarray(mv_name, float) / total * 1e4


def select_with_stress(order, loss_per_contract, budget_usd, n_target, n_20pct):
    """§9.2 压力限额检验。

    order：按用户规则（或对照规则）排好的候选下标；loss_per_contract：每张压力损失（美元，全体候选）；
    budget_usd：该名字预算；n_target：目标张数；n_20pct：20% 覆盖张数。
    返回 dict：
      status ∈ {'no_sell'（没有更划算的合约，本期不卖）, 'ok', 'reduced'（降张数后仍 ≥ 20% 覆盖）,
               'below_20pct'（限额下达不到 20% 覆盖，不得自动执行，交用户在 (a)(b)(c) 中决定）}
      pick（下标或 None）、n（张数）、n_tested（依次检验过的下标）、loss_usd（所取合约在 n 张下的损失）、
      loss_20_usd（所取合约在 20% 覆盖下的损失，用于 d11_required）。
    """
    order = np.asarray(order, int)
    L = np.asarray(loss_per_contract, float)
    out = {"status": "no_sell", "pick": None, "n": 0, "n_tested": [], "loss_usd": 0.0, "loss_20_usd": float("nan")}
    if order.size == 0:
        return out
    for i in order:
        out["n_tested"].append(int(i))
        if L[i] * n_target <= budget_usd + 1e-9:
            out.update(status="ok", pick=int(i), n=int(n_target), loss_usd=float(L[i] * n_target),
                       loss_20_usd=float(L[i] * n_20pct))
            return out
    i = int(order[np.argmin(L[order])])        # argmin 取排序中靠前者
    n = int(n_target) if L[i] <= 0 else int(min(n_target, math.floor(budget_usd / L[i] + 1e-9)))
    n = max(n, 0)
    out.update(pick=i, n=n, loss_usd=float(L[i] * n), loss_20_usd=float(L[i] * n_20pct),
               status="reduced" if n >= n_20pct else "below_20pct")
    return out


# ================================================================== §10 覆盖比例与张数
def contracts_for(shares, coverage):
    """张数 = floor(股数 × 覆盖 / 100)，按千分比整数运算。"""
    permille = int(round(coverage * 1000))
    return (np.asarray(shares, np.int64) * permille) // 100_000


def coverage_decision(pass_B, mu4, mu_star, stress_ok_30, capacity_ok_30):
    """§10：四条同时满足时 30%，否则 20%。mu4 为 nan 视为不满足。返回 (覆盖, 条件 dict)。"""
    mu4 = float(mu4)
    cond = {"model_B_pass": bool(pass_B), "has_mu4": bool(np.isfinite(mu4)),
            "mu_star_gt_mu4": bool(np.isfinite(mu4) and float(mu_star) > mu4),
            "stress_ok_30": bool(stress_ok_30), "capacity_ok_30": bool(capacity_ok_30)}
    ok = cond["model_B_pass"] and cond["mu_star_gt_mu4"] and cond["stress_ok_30"] and cond["capacity_ok_30"]
    return (0.30 if ok else 0.20), cond


# ================================================================== §11 持仓管理
def hysteresis(entry_spread, tick):
    """回差 h = max(2 个最小变动价位, 0.25 × 入场价差 (a − b))。"""
    return np.maximum(2.0 * np.asarray(tick, float), 0.25 * np.asarray(entry_spread, float))


def weekly_remaining(N_total, step=5):
    """阈值表列：剩余交易日，每周一档 [N, N−5, …]（> 0）。"""
    return list(range(int(N_total), 0, -step))


def bmax_table(S_entry, K, mu_base, r, sigma, tau, vfac, cross, *, T_entry=None, jumps=None, jump_scale=1.0,
               div_amt=None, div_tau_entry=None, fee=FEE, h=0.0, rows=BMAX_ROWS, tick_class=None):
    """阈值表（§11.2）：B_max = C(μ_base | S, τ)·e^{−rτ} − f − h（模型 A，入场冻结 σ、J、μ_base、r）。

    tau、vfac、cross：每列（剩余期）的日历年期、方差系数（剩余 (N − n_ex)/252）与是否仍跨财报（数组，长度 c）。
    给了 jumps 就必须给 cross（bool 或 0/1，长度 1 或 c）；cross 为 None 或含 None/NaN 时 ValueError，与 Pricer 相同。
    jumps 为 None 时 cross 不起作用，可为 None。
    div_tau_entry：除息日距入场日的日历年；列日期距入场 T_entry − τ，只计仍在 (列日期, e] 内的股息。
    tick_class 给定时 B_max 向下取整到合法价位（买回限价）；B_max ≤ 0 表示该格不买回，置 nan。
    返回 (rows, 表 (len(rows), c))。
    """
    rows = np.asarray(rows, float)
    tau = np.atleast_1d(np.asarray(tau, float))
    vfac = np.atleast_1d(np.asarray(vfac, float))
    R, Cn = rows.size, tau.size
    S = np.repeat(S_entry * rows, Cn)
    TT = np.tile(tau, R)
    VF = np.tile(vfac, R)
    CR = None if jumps is None else np.tile(_cross_flags(cross, Cn, "bmax_table"), R)
    Dm = Tm = None
    if div_amt is not None:
        T_entry = float(T_entry)
        D = np.atleast_1d(np.asarray(div_amt, float))
        te = np.atleast_1d(np.asarray(div_tau_entry, float))
        el = T_entry - TT
        Tm = te[None, :] - el[:, None]
        Dm = np.broadcast_to(D, Tm.shape).copy()
    pr = Pricer(S, K, TT, r, sigma, VF, cross=CR, jumps=jumps, jump_scale=jump_scale, div_amt=Dm, div_tau=Tm, fee=fee)
    C = pr.moments(mu_base)["C"]
    b = C * np.exp(-r * TT) - fee - h
    if tick_class is not None:
        b = round_buy_down(b, tick_class)
    b = np.where(b > 0, b, np.nan)
    return rows, b.reshape(R, Cn)


def roll_decision(H_A, ask, E_new_A, h, H_B=None, E_new_B=None, fee=FEE, *, allow_model_a_only=False):
    """§11.3 换约判据。H = C_τ(μ_base)·e^{−rτ}（持有的预期负债现值），Q = a + f，E_new = 新合约 bid 下 E[X]（无则 0）。

    平仓换约 ⇔ (H_A − Q + E_new_A > h) 且 模型 B 的 H_B − Q + E_new_B 与模型 A 的同号（即 > 0）。
    §11.3 要求 A、B 同号，因此模型 B 的输入缺失时一律 ValueError：
      - H_B 为 None；
      - 或有新合约（E_new_A 非 None 且 ≠ 0）而 E_new_B 为 None（不静默拿模型 A 的 E_new 顶替）。
    只有显式 allow_model_a_only=True 时才放行：H_B 缺失 → 只按模型 A；E_new_B 缺失 → 用 E_new_A。两种情形都写进 note。
    反向不对称一律 ValueError，allow_model_a_only 也不放行：E_new_B 非 None 且 ≠ 0 而 E_new_A 为 None
    （模型 B 有新合约、模型 A 却按没有新合约算，两边比较的不是同一笔交易）。
    给出的数值（H_A、ask、h、fee 及非 None 的 H_B、E_new_A、E_new_B）须有限，NaN 报 ValueError（缺失用 None 表示）。
    返回 dict：roll, gain_A, gain_B, Q, note。
    """
    for nm, v in (("H_A", H_A), ("ask", ask), ("h", h), ("fee", fee),
                  ("H_B", H_B), ("E_new_A", E_new_A), ("E_new_B", E_new_B)):
        if v is not None and not np.isfinite(float(v)):
            raise ValueError(f"roll_decision：{nm} = {v!r} 不是有限数（缺失请传 None）")
        if v is None and nm in ("H_A", "ask", "h", "fee"):
            raise ValueError(f"roll_decision：{nm} 不能为 None")
    if E_new_A is None and E_new_B is not None and E_new_B != 0:
        raise ValueError("roll_decision 模型 B 有新合约（E_new_B ≠ 0）但缺模型 A 的 E_new_A；"
                         "模型 A 与 B 须按同一笔换约比较，请传 E_new_A")
    Q = ask + fee
    eA = 0.0 if E_new_A is None else E_new_A
    gA = H_A - Q + eA
    notes = []
    if H_B is None:
        if not allow_model_a_only:
            raise ValueError("roll_decision 缺模型 B 的 H_B：§11.3 要求模型 A 与 B 同号；"
                             "确需只按模型 A 时显式传 allow_model_a_only=True")
        gB = float("nan")
        same = True
        notes.append("模型 B 缺失，仅按模型 A")
    else:
        if E_new_B is None and eA != 0:
            if not allow_model_a_only:
                raise ValueError("roll_decision 有新合约（E_new_A ≠ 0）但缺模型 B 的 E_new_B；"
                                 "确需用模型 A 的 E_new 顶替时显式传 allow_model_a_only=True")
            notes.append("模型 B 的 E_new 缺失，用模型 A 的 E_new 顶替")
        eB = (eA if E_new_B is None else E_new_B)
        gB = H_B - Q + eB
        same = bool(np.sign(gB) == np.sign(gA) and gA != 0)
    return {"roll": bool(gA > h and same), "gain_A": float(gA), "gain_B": float(gB), "Q": float(Q),
            "note": "；".join(notes)}


def expiry_buyback(S, K, bid, ask, tick_class, trigger=0.97):
    """§11.5 到期处理：前一交易日收盘 S ≥ 0.97K 时提交 DAY 限价买回，
    限价 = max(0, S − K) + 0.5 × 价差 + 1 个最小变动价位（向上取整到合法价位）。返回 (是否提交, 限价)。"""
    lim = max(0.0, S - K) + 0.5 * (ask - bid)
    lim = lim + float(tick_size(lim, tick_class))
    return bool(S >= trigger * K - EPS), float(round_sell_up(lim, tick_class))


def r1_open_limit(prev_close):
    """被行权后次日开盘回补的股票限价 = 前一日收盘 × 1.05（股票价位 0.01，向上取整）。"""
    return float(np.ceil(np.round(prev_close * 1.05 * 100, 6) - 1e-9) / 100)


def early_exercise_expected(S, K, bid, D, ex_before_expiry):
    """§11.6：短 call 价内，且 b − (S − K) < D，除息日在到期前 ⇒ 预期被提前行权。"""
    return bool(ex_before_expiry and S > K and (bid - (S - K)) < D)


def order_ladder(bid, ask, p_floor, tick_class):
    """§11.7 手动改价时间表（美东）：10:00 挂 mid 向上取整，之后每 30 分钟降一档，
    档距 = max(1 个最小变动价位, (mid − p_floor)/4)，最低 max(bid, p_floor)（向上取整），15:45 撤单。
    返回 [(时间, 限价)]。任何价位都不低于 p_floor。"""
    mid = 0.5 * (bid + ask)
    floor_ = float(round_sell_up(max(bid, p_floor), tick_class))
    start = max(float(round_sell_up(mid, tick_class)), floor_)
    step = max(float(tick_size(mid, tick_class)), (mid - p_floor) / 4.0)
    times = ["10:00", "10:30", "11:00", "11:30", "12:00", "12:30", "13:00", "13:30", "14:00", "14:30", "15:00", "15:30"]
    out = []
    for i, tm in enumerate(times):
        px = max(float(round_sell_up(start - i * step, tick_class)), floor_)
        if out and px == out[-1][1]:
            if px == floor_:
                break
            continue
        out.append((tm, px))
        if px == floor_:
            break
    return out


def one_shot_price(bid, ask, p_floor, tick_class):
    """无法盘中值守时的单次 DAY 限价：max(mid − ¼ 价差, p_floor)，向上取整。"""
    mid = 0.5 * (bid + ask)
    return float(round_sell_up(max(mid - 0.25 * (ask - bid), p_floor), tick_class))


def fill_prices(bid, ask, tick_class):
    """成交价敏感性三档（§11.7）：bid、mid、bid − 1 个最小变动价位。"""
    return {"bid": float(bid), "mid": 0.5 * (bid + ask), "bid_minus_tick": float(bid - tick_size(bid, tick_class))}


def _scalar_volume(prev_volume, fn):
    """单个行权价的前一日成交量 → float；None/NaN/负数（缺失）→ None。非标量报错。"""
    if prev_volume is None:
        return None
    a = np.asarray(prev_volume, float).ravel()
    if a.size != 1:
        raise ValueError(f"{fn} 只接受单个行权价的前一日成交量（标量）")
    v = float(a[0])
    return v if np.isfinite(v) and v >= 0 else None


def batch_limit(prev_volume):
    """§11.7 某个行权价一日的分批上限 = max(10, floor(前一日成交量 × 50%))（张）。
    张数是整数，n ≤ 0.5·vol 与 n ≤ floor(0.5·vol) 等价。
    成交量缺失（None/NaN）时返回下限 10——只用于排分批（每日张数取小是保守的）；
    判断"要不要拆分"不能用这个下限，见 split_required / strike_split_ok。"""
    v = _scalar_volume(prev_volume, "batch_limit")
    return max(10, int((v or 0.0) // 2))


def _whole_contracts(x, what, fn):
    """张数 → int。须为有限、≥ 0 的整数值（12 与 12.0 都可以）；None、NaN、负数、非整数（如 10.5）报 ValueError。
    不用 int() 截断：int(10.5) = 10 会把"超过 10 张"静默改成"不超过"。"""
    if x is None:
        raise ValueError(f"{fn}：{what}缺失（None）")
    if isinstance(x, (str, bytes)):
        raise ValueError(f"{fn}：{what} {x!r} 是字符串，须为数")
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise ValueError(f"{fn}：{what} {x!r} 不是数") from None
    if not np.isfinite(v) or v < 0 or v != np.floor(v):
        raise ValueError(f"{fn}：{what} {x!r} 须为有限、≥ 0 的整数张数")
    return int(v)


def _split_limit(limit, fn):
    """显式给出的一日分批上限（张）→ int。§11.7 上限 = max(10, floor(50% × 成交量))，
    所以须为有限、≥ 10 的整数；NaN、< 10、非整数报 ValueError（不回退到 prev_volume，也不截断）。"""
    lim = _whole_contracts(limit, "limit（一日分批上限）", fn)
    if lim < 10:
        raise ValueError(f"{fn}：limit = {limit!r} < 10；§11.7 一日分批上限下限是 10 张")
    return lim


def split_required(n_total, prev_volume):
    """§11.7（v0.3）：总张数超过所选行权价一日的分批上限时才需要拆到多个行权价。
    总张数须为有限、≥ 0 的整数（None、NaN、负数、10.5 之类报 ValueError）。
    总张数 ≤ 10 不看成交量，恒为 False；> 10 时成交量缺失（None/NaN）无法判定，报 ValueError。"""
    n = _whole_contracts(n_total, "总张数", "split_required")
    if n <= 10:
        return False
    if _scalar_volume(prev_volume, "split_required") is None:
        raise ValueError(f"split_required：总张数 {n} > 10，须给所选行权价的前一日成交量（缺失时无法判定是否须拆分）")
    return bool(n > batch_limit(prev_volume))


def batch_plan(n_total, prev_volume, days_max=None):
    """分批：每日张数 ≤ batch_limit(前一日成交量) = max(10, floor(成交量 × 50%))。
    返回逐日张数列表（成交量按不变假定；缺失时按每日 10 张）。"""
    per = batch_limit(prev_volume)
    n = int(n_total)
    out = []
    while n > 0 and (days_max is None or len(out) < days_max):
        out.append(min(per, n))
        n -= out[-1]
    return out


def strike_split_ok(counts, prev_volume=None, *, limit=None):
    """§11.7（v0.3）行权价拆分规则。counts：各行权价的张数（零张数的腿不计）。

    prev_volume 是**所选（首选）行权价**的前一日成交量；limit（张）直接给出该行权价一日的分批上限，
    给了 limit 就不看 prev_volume。上限 = batch_limit(prev_volume) = max(10, 50% × 前一日成交量)。

    - 总张数 ≤ 上限：只能用一个行权价。一个行权价 → 合规；多个行权价 → 不合规（不必要的拆分）。
    - 总张数 > 上限：必须拆分。一个行权价 → 不合规；多个行权价须 ≤ 3 个且单一行权价 ≤ 总张数的 60%。
    - 两者都缺失（None/NaN）：总张数 ≤ 10 必然 ≤ 上限，照上判定；总张数 > 10 时答案取决于未知的上限，
      **报 ValueError**（不静默放行，也不静默拒绝）。
    - 每个行权价是否通过 §9 由调用方检验。没有正张数：不合规。
    - 输入校验（ValueError）：每条腿的张数须为有限、≥ 0 的整数（NaN、负数、非整数报错，与 split_required 一致）；
      显式给的 limit 须为有限、≥ 10 的整数；limit 与有效的 prev_volume 同时给出而 limit ≠ batch_limit(prev_volume) 时报错。
    """
    legs = [_whole_contracts(x, f"第 {i} 条腿的张数", "strike_split_ok")
            for i, x in enumerate(np.asarray(counts, dtype=object).ravel())]
    c = np.array([x for x in legs if x > 0], dtype=np.int64)
    vol_ok = _scalar_volume(prev_volume, "strike_split_ok") is not None
    lim = None
    if limit is not None:
        lim = _split_limit(limit, "strike_split_ok")
        if vol_ok and batch_limit(prev_volume) != lim:
            raise ValueError(f"strike_split_ok：limit = {lim} 与 batch_limit(prev_volume) = {batch_limit(prev_volume)} 不一致")
    elif vol_ok:
        lim = batch_limit(prev_volume)
    if c.size == 0:
        return False
    total = int(c.sum())
    if lim is None:
        if total > 10:
            raise ValueError(f"strike_split_ok：总张数 {total} > 10，须传所选行权价的 prev_volume 或 limit"
                             "（缺失时无法判定单一行权价是否足够、拆分是否必要）")
        lim = 10
    within = total <= lim                 # 即 not split_required
    if c.size == 1:
        return bool(within)
    if within:
        return False                      # 不需要拆分却拆了
    return bool(c.size <= 3 and 5 * int(c.max()) <= 3 * total)   # 单一行权价 ≤ 60%，整数比较


def spot_in_band(S_live, S_decision, band=0.06):
    """实时 S 超出底价表 ±6% 时当天不下单。"""
    return bool(abs(S_live / S_decision - 1.0) <= band + 1e-12)


# ================================================================== §12 压力
def max_n_day_log_gain(close, N):
    """最大 N 日对数涨幅 max_i ln(P_{i+N}/P_i)（含财报日）。样本不足 N+1 返回 nan。"""
    x = np.asarray(close, float)
    x = x[np.isfinite(x)]
    if x.size < N + 1:
        return float("nan")
    lp = np.log(x)
    return float((lp[N:] - lp[:-N]).max())


def r_stress(R_own, R_pool):
    """R_stress = max(R_own, R_pool)；R_own 为 nan（历史不足）时取 R_pool。"""
    return float(R_pool) if not np.isfinite(R_own) else float(max(R_own, R_pool))


def basket_worst_window(prices, weights, h=42):
    """组合压力窗口（§12）：按持仓市值加权、每日再平衡的篮子（当日有价格的名字按权重重新归一），
    取篮子 h 日对数涨幅最大的窗口。prices：(日期, 名字) 数组（NaN = 无历史）；weights：(名字,)。
    返回 dict：start, end（行下标）, basket_gain（对数）, name_gain（各名字该窗口对数涨幅，无完整历史为 nan）。"""
    P = np.asarray(prices, float)
    w = np.asarray(weights, float)
    with np.errstate(invalid="ignore", divide="ignore"):
        gr = P[1:] / P[:-1]
    avail = np.isfinite(gr)
    ww = np.where(avail, w[None, :], 0.0)
    den = ww.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        day = np.log(np.where(den > 0, (np.where(avail, gr, 0.0) * ww).sum(axis=1) / den, 1.0))
    cs = np.concatenate([[0.0], np.cumsum(day)])
    if cs.size <= h:
        return {"start": None, "end": None, "basket_gain": float("nan"), "name_gain": np.full(w.size, np.nan)}
    g = cs[h:] - cs[:-h]
    s = int(np.argmax(g))
    with np.errstate(invalid="ignore", divide="ignore"):
        ng = np.log(P[s + h] / P[s])
    return {"start": s, "end": s + h, "basket_gain": float(g[s]), "name_gain": ng}


# ================================================================== §7 汇总
def contract_metrics(pr: Pricer, bid, ask, mus: dict, mu_base, dte, with_sigma_star=True, alpha=CVAR_ALPHA):
    """对一批合约算 §7 全部模型指标（p = bid），返回 pandas.DataFrame（每行一个合约）。

    mus：{名字: μ（标量或逐合约数组）}，如 mu_scenarios() 的 mu0–mu4；nan 的情景输出 nan。
    列：ex_<名>（美元/股）、ex_pct_<名>（占 S 的 %）、ex_ann_<名>（按 365/DTE 年化 %）；mu_star；sigma_star（仅 A）；
    p_assign、p_loss、cvar5（μ_base）；分解 friction/vol_premium/drift_cost/decomp_residual；sigma_M；
    ann_bid_yield（小数）；spread；p_min。模型 B 的定价器不给 σ*、分解与 σ_M。
    """
    import pandas as pd
    bid = np.broadcast_to(np.asarray(bid, float), (pr.n,))
    ask = np.broadcast_to(np.asarray(ask, float), (pr.n,))
    dte = np.broadcast_to(np.asarray(dte, float), (pr.n,))
    mub = np.broadcast_to(np.asarray(mu_base, float), (pr.n,))
    out = {}
    for name, mu in mus.items():
        mu = np.broadcast_to(np.asarray(mu, float), (pr.n,))
        ex = np.full(pr.n, np.nan)
        ok = np.isfinite(mu)
        if ok.any():
            ii = np.flatnonzero(ok)
            ex[ii] = pr.expected_excess(bid[ii], mu[ii], ii=ii)[0]
        out[f"ex_{name}"] = ex
        out[f"ex_pct_{name}"] = ex / pr.S * 100
        out[f"ex_ann_{name}"] = ex / pr.S * 100 * 365.0 / dte
    exb, pa = pr.expected_excess(bid, mub)
    out["ex_base"] = exb
    out["ex_pct_base"] = exb / pr.S * 100
    out["ex_ann_base"] = exb / pr.S * 100 * 365.0 / dte
    out["mu_star"] = pr.mu_star(bid)
    out["p_assign"] = pa
    out["p_loss"] = pr.prob_loss(bid, mub)
    out["cvar5"] = pr.cvar(bid, mub, alpha)
    out["p_min"] = pr.p_min(mub)
    if pr.model == "A":
        if with_sigma_star:
            out["sigma_star"] = pr.sigma_star(bid, mub)
        d = pr.decompose(bid, ask, mub)
        out.update(friction=d["friction"], vol_premium=d["vol_premium"], drift_cost=d["drift_cost"],
                   decomp_residual=d["residual"], sigma_M=d["sigma_M"])
    out["ann_bid_yield"] = bid / pr.S * 365.0 / dte
    out["spread"] = spread_ratio(bid, ask)
    return pd.DataFrame(out)
