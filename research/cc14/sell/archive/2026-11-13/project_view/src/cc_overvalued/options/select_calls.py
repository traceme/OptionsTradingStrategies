"""备兑 call 第二步：高估四只（INTC、NBIS、LITE、CBRS）的合约筛选。

用户决定（2026-09-28）：坚持执行备兑 call；只对用户判定为高估的四只实施；
卖 call 更划算时，选权利金收益最高的合约。本脚本按任务给出的"更划算"统一定义逐合约计算。

统一定义（摘要，完整说明见 research/cc_overvalued/options/SCREEN.md 第 2 节）
- 到期超额（每股）= p·e^{rT} − 费用 − (S_T − K)^+；p 取 bid；费用 0.01 美元/股。
- S_T = S·e^{J}·exp((μ − σ_P²/2)T + σ_P√T·Z)。J 只在合约跨下一次财报反应日时出现，
  取该股历史财报反应日对数收益的经验分布（2018 年起），平移到 E[e^J] = 1，
  这样 E[S_T] = S·e^{μT}，μ 就是到期前的年化预期收益（〔模型假设〕）。
- σ_P = 剔除财报反应日后 RV20 与 RV63 的平均。
- μ* 使期望超额 = 0；μ 情景 (1)–(4) 见 mu_scenarios()。
- "更划算"（基准）= μ* > μ(2) 且通过 bid、价差、容量三项过滤。

输入（只读）
  data/options/chains/<T>_2026-09-27.parquet  Cboe 延迟报价（对应 2026-09-25 收盘）
  data/prices_close.csv                        复权收盘；四只 09-25 前一年内均无分红，09-25 值即实际收盘
  data/earnings_dates.csv                      财报日与 BMO/AMC
  data/aux/dtb3_daily.csv                      ^IRX 13 周国库券贴现率（%）
  data/portfolio_weights.csv                   13F 股数
输出（只写 research/cc_overvalued/options/）
  candidates_<T>.csv、selection.csv、inputs.csv、screen_sensitivity.csv、
  screen_run_manifest.json、SCREEN.md

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc_overvalued/options/select_calls.py
不下任何订单；不改任何输入文件。
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
OUT = ROOT / "research" / "cc_overvalued" / "options"

# ------------------------------------------------------------------ 常量（任务统一定义）
ASOF = pd.Timestamp("2026-09-25")          # 估值与报价日（09-25 收盘）
CHAIN_TAG = "2026-09-27"                   # 快照文件名里的抓取日
TICKERS = ["INTC", "NBIS", "LITE", "CBRS"]
FEE_PER_SHARE = 0.01                       # IB 0.65 美元/张 + 监管与交易所费用，折合每股
DTE_MIN, DTE_MAX = 25, 70                  # 到期日距 09-25 的日历日（含两端）
MIN_BID = 0.05
MAX_SPREAD = 0.15                          # (ask − bid) / mid
CAP_OI = Fraction(1, 5)                    # 覆盖 20% 所需张数 ≤ 该合约 OI 的 20%
COVER_BASE_PERMILLE, COVER_HIGH_PERMILLE = 200, 300   # 覆盖 20%、30%（千分比，整数运算）
ERP = 0.05
BETA_CLIP = (0.8, 2.0)
BETA_WEEKS = 104
BETA_MIN_WEEKS = 52
BETA_PEERS = {"CBRS": ["NBIS", "CRWV"]}    # 自身不足 52 周时用这些同业的 β 中位数（〔假设〕）
G_BASE = 0.15                              # 用户只说"高于合理价 15% 以上"，取下限
H_BASE = 1.0                               # 情景 (2)：12 个月
H_BELIEF = 2.0 / 12.0                      # 情景 (3)：2 个月
MOM_DAYS = 252
JUMP_START = pd.Timestamp("2018-01-01")    # 与 phaseA D 主样本一致
MIN_JUMPS = 4
JUMP_PEERS = {"CBRS": ["NBIS", "CRWV"]}    # CBRS 同业池（只作敏感性）
IV_PRE_MIN_DTE = 7                         # 取"财报前到期"的 ATM IV 时，该到期至少 7 天
ATM_MAX_DEV = 0.05                         # ATM 行权价与现价的最大偏离
TIE_DECIMALS = 4                           # 年化 bid 收益率按 0.01 个百分点判并列
EPS = 1e-12
GH_NODES = 41                              # 正态跳空的 Gauss-Hermite 节点数

# CBRS 提前解禁与剩余锁定股（STRATEGY §12.4，依据招股书 424B4）
LOCKUPS = {"CBRS": [("2026-09-30", "第一批提前解禁约 8.2%"),
                    ("2026-10-14", "第二批提前解禁约 8.2%"),
                    ("2026-10-28", "第三批提前解禁约 8.2%"),
                    ("2026-11-10", "剩余锁定股解禁")]}
# 备选财报日（K_state_snapshot.csv 的 earnings_source 字段），只用于标注
ALT_EARNINGS = {"LITE": [("2026-11-03", "AMC", "stockanalysis 估算")],
                "CBRS": [("2026-12-02", "AMC", "investing.com")]}


# ------------------------------------------------------------------ 纯函数
def call_moments(S, K, mu, sigma, T, jumps=None, weights=None):
    """E_P[(S_T − K)^+] 与 P_P(S_T > K)。

    S_T = S·e^{J}·exp((μ − σ²/2)T + σ√T·Z)，J 取离散分布 (jumps, weights)；jumps=None 表示无跳空。
    对每个 J 用带漂移 μ 的 Black-Scholes 闭式（不贴现），再按权重平均。
    """
    J = np.zeros(1) if jumps is None or len(jumps) == 0 else np.asarray(jumps, float)
    w = np.full(len(J), 1.0 / len(J)) if weights is None else np.asarray(weights, float) / float(np.sum(weights))
    Sj = S * np.exp(J)
    if T <= 0:
        return float(w @ np.maximum(Sj - K, 0.0)), float(w @ (Sj > K).astype(float))
    with np.errstate(over="ignore"):
        fwd = Sj * math.exp(min(mu * T, 700.0))
    sd = sigma * math.sqrt(T)
    if sd < 1e-12:
        return float(w @ np.maximum(fwd - K, 0.0)), float(w @ (fwd > K).astype(float))
    d1 = (np.log(fwd / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    return float(w @ (fwd * norm.cdf(d1) - K * norm.cdf(d2))), float(w @ norm.cdf(d2))


def expected_excess(p, S, K, mu, sigma, T, r, fee=FEE_PER_SHARE, jumps=None, weights=None):
    """(期望超额每股, 被行权概率)。期望超额 = p·e^{rT} − fee − E_P[(S_T − K)^+]。"""
    e, prob = call_moments(S, K, mu, sigma, T, jumps, weights)
    return p * math.exp(r * T) - fee - e, prob


def solve_mu_star(p, S, K, sigma, T, r, fee=FEE_PER_SHARE, jumps=None, weights=None, xtol=1e-12):
    """盈亏平衡漂移 μ*：期望超额 = 0。期望超额对 μ 严格递减，二分（Brent）求解。

    p·e^{rT} ≤ fee 时任何 μ 下都不划算，返回 −inf。
    """
    if T <= 0:
        return float("nan")
    if p * math.exp(r * T) - fee <= 0:
        return float("-inf")

    def f(m):
        return expected_excess(p, S, K, m, sigma, T, r, fee, jumps, weights)[0]

    lim = 600.0 / T                       # 保证 μT ≤ 600，不溢出
    lo, hi = -1.0, 1.0
    while f(lo) <= 0 and lo > -lim:
        lo *= 2.0
    while f(hi) >= 0 and hi < lim:
        hi *= 2.0
    if f(lo) <= 0:
        return float("-inf")
    if f(hi) >= 0:
        return float("inf")
    return float(brentq(f, lo, hi, xtol=xtol, maxiter=500))


def solve_sigma_star(p, S, K, mu, T, r, fee=FEE_PER_SHARE, jumps=None, weights=None, xtol=1e-10):
    """盈亏平衡扩散波动 σ*：给定 μ 与跳空，期望超额 = 0。期望超额对 σ 严格递减。

    σ→0 时仍不划算返回 0（没有任何波动能让它划算）；σ = 10 仍划算返回 inf。
    """
    if T <= 0 or p * math.exp(r * T) - fee <= 0:
        return 0.0

    def f(sg):
        return expected_excess(p, S, K, mu, sg, T, r, fee, jumps, weights)[0]

    lo, hi = 1e-6, 0.5
    if f(lo) <= 0:
        return 0.0
    while f(hi) >= 0 and hi < 10.0:
        hi *= 2.0
    if f(hi) >= 0:
        return float("inf")
    return float(brentq(f, lo, hi, xtol=xtol, maxiter=500))


def normalize_jumps(jumps, weights=None):
    """平移对数跳空，使 E[e^J] = 1（形状不变，均值交给 μ）。返回 (平移后跳空, 平移量)。"""
    J = np.asarray(jumps, float)
    w = np.full(len(J), 1.0 / len(J)) if weights is None else np.asarray(weights, float) / float(np.sum(weights))
    shift = float(np.log(w @ np.exp(J)))
    return J - shift, shift


def normal_jump_nodes(sd, n=GH_NODES):
    """正态跳空 N(0, sd²) 的 Gauss-Hermite 节点与权重（概率论 Hermite，权重和为 1）。"""
    x, w = np.polynomial.hermite_e.hermegauss(n)
    return sd * x, w / w.sum()


def contracts_needed(shares, cover_permille):
    """floor(股数 × 覆盖比例 / 100)，整数运算，避免浮点边界误差。"""
    return (int(shares) * int(cover_permille)) // 100_000


def spread_ratio(bid, ask):
    """(ask − bid) / mid；报价无效（ask ≤ 0、ask < bid、bid < 0）返回 nan。"""
    if not (np.isfinite(bid) and np.isfinite(ask)) or ask <= 0 or bid < 0 or ask < bid:
        return float("nan")
    mid = 0.5 * (bid + ask)
    return float((ask - bid) / mid)


def pass_bid(bid, min_bid=MIN_BID):
    return bool(np.isfinite(bid) and bid >= min_bid - EPS)


def pass_spread(sr, max_spread=MAX_SPREAD):
    return bool(np.isfinite(sr) and sr <= max_spread + EPS)


def pass_capacity(n_contracts, oi, cap=CAP_OI):
    """n ≤ cap × OI（精确有理数比较）；OI 缺失或为 0 不通过。"""
    if not np.isfinite(oi) or oi <= 0:
        return False
    return Fraction(int(n_contracts)) <= cap * Fraction(int(round(oi)))


def in_dte_window(dte, lo=DTE_MIN, hi=DTE_MAX):
    return bool(lo <= dte <= hi)


def tbill_cont_rate(discount_pct, days=91):
    """13 周国库券贴现率（%）→ 连续复利年化（act/365）。"""
    price = 1.0 - discount_pct / 100.0 * days / 360.0
    return -math.log(price) * 365.0 / days


def reversion_drift(g, h_years):
    """估值回归对漂移的扣减：偏离 ln(1+g) 以半衰期 H 指数回归时的初始速度。"""
    return math.log(1.0 + g) * math.log(2.0) / h_years


def mu_scenarios(r, beta, mom, g=G_BASE, h_base=H_BASE, h_belief=H_BELIEF, erp=ERP):
    m1 = r + beta * erp
    return {"s1": m1,
            "s2": m1 - reversion_drift(g, h_base),
            "s3": m1 - reversion_drift(g, h_belief),
            "s4": mom}


def weekly_beta(stock: pd.Series, market: pd.Series, end, weeks=BETA_WEEKS):
    """周五收盘（W-FRI 最后一个交易日）对数收益，最近 weeks 周，OLS 斜率。"""
    df = pd.concat([stock.rename("s"), market.rename("m")], axis=1).dropna()
    df = df[df.index <= end]
    w = df.resample("W-FRI").last().dropna()
    r = np.log(w).diff().dropna().tail(weeks)
    if len(r) < 3:
        return {"beta_raw": float("nan"), "n_weeks": int(len(r))}
    b = float(np.cov(r["s"], r["m"], ddof=1)[0, 1] / r["m"].var(ddof=1))
    return {"beta_raw": b, "n_weeks": int(len(r)),
            "start": str(r.index[0].date()), "end": str(r.index[-1].date())}


def reaction_table(close: pd.Series, events: pd.DataFrame, idx: pd.DatetimeIndex, asof=ASOF):
    """财报反应日对数收益（与 src/phaseA_D_events.py 同口径）：
    AMC（及未知）= 公布日收盘 → 次一交易日收盘；BMO = 前一交易日收盘 → 公布日收盘。"""
    rows = []
    for _, ev in events.iterrows():
        d = pd.Timestamp(ev.date)
        if d > asof:
            continue
        if ev.timing == "BMO":
            j = idx.searchsorted(d, side="left")
            if j <= 0 or j >= len(idx):
                continue
            t0, t1 = idx[j - 1], idx[j]
        else:
            j = idx.searchsorted(d, side="right") - 1
            if j < 0 or j + 1 >= len(idx):
                continue
            t0, t1 = idx[j], idx[j + 1]
        if t1 > asof:
            continue
        a, b = close.get(t0), close.get(t1)
        if a is None or b is None or not (np.isfinite(a) and np.isfinite(b)):
            continue
        rows.append({"earn_date": d, "timing": ev.timing, "t0": t0, "t1": t1, "J": float(np.log(b / a))})
    return pd.DataFrame(rows, columns=["earn_date", "timing", "t0", "t1", "J"])


def rv_ex_earnings(close: pd.Series, reaction_days, n, asof=ASOF, return_excluded=False):
    """最近 n 个非财报反应日的日对数收益，ddof=1，年化 √252。
    return_excluded=True 时同时返回窗口跨度内被剔除的反应日个数。"""
    s = close.dropna()
    s = s[s.index <= asof]
    r_all = np.log(s).diff().dropna()
    rd = pd.DatetimeIndex(reaction_days)
    r = r_all[~r_all.index.isin(rd)].tail(n)
    v = float(r.std(ddof=1) * math.sqrt(252)) if len(r) >= n else float("nan")
    if return_excluded:
        n_ex = int(((rd >= r.index[0]) & (rd <= r.index[-1])).sum()) if len(r) else 0
        return v, n_ex
    return v


def future_reaction_day(d: pd.Timestamp, timing: str) -> pd.Timestamp:
    """BMO 当日；AMC 与未知按下一个工作日（候选区间内没有交易所假日）。"""
    d = pd.Timestamp(d)
    return d if timing == "BMO" else d + pd.offsets.BDay(1)


def atm_term(chain: pd.DataFrame, spot: float, asof=ASOF, max_dev=ATM_MAX_DEV) -> pd.DataFrame:
    """每个到期取最接近现价的行权价，call 与 put 的 IV（非零）平均（与 snapshot_windows.py 同法）。
    最接近的行权价偏离现价超过 max_dev 的到期跳过（例：INTC 10-19 到期最近的行权价是 190）。"""
    out = []
    for e, g in chain.groupby("expiry"):
        k = g.loc[(g.strike - spot).abs().idxmin(), "strike"]
        if abs(k / spot - 1) > max_dev:
            continue
        ivs = g[(g.strike - k).abs() < 1e-9].implied_volatility.replace(0, np.nan).dropna()
        if ivs.empty:
            continue
        dte = (pd.Timestamp(e) - asof).days
        if dte <= 0:
            continue
        out.append({"expiry": pd.Timestamp(e), "dte": int(dte), "atm_strike": float(k), "atm_iv": float(ivs.mean())})
    return pd.DataFrame(out).sort_values("dte").reset_index(drop=True)


def pre_event_iv(term: pd.DataFrame, react: pd.Timestamp, min_dte=IV_PRE_MIN_DTE):
    """早于财报反应日的最后一个到期（DTE ≥ min_dte）的 ATM IV。"""
    pre = term[(term.expiry < react) & (term.dte >= min_dte)]
    if pre.empty:
        return None
    row = pre.iloc[-1]
    return {"expiry": row.expiry, "dte": int(row.dte), "atm_iv": float(row.atm_iv)}


def implied_event_sd(term: pd.DataFrame, react: pd.Timestamp, min_dte=IV_PRE_MIN_DTE):
    """IV 期限结构隐含的财报日对数跳空标准差：σ_E² = T_after·(IV_after² − IV_pre²)。
    假设财报前后的扩散波动相同（= 财报前到期的 ATM IV）。"""
    pre = pre_event_iv(term, react, min_dte)
    post = term[term.expiry >= react]
    if pre is None or post.empty:
        return None
    a = post.iloc[0]
    T = a.dte / 365.0
    var = T * (a.atm_iv ** 2 - pre["atm_iv"] ** 2)
    return {"pre_expiry": pre["expiry"], "pre_iv": pre["atm_iv"], "post_expiry": a.expiry,
            "post_iv": float(a.atm_iv), "event_var": float(var),
            "event_sd": float(math.sqrt(var)) if var > 0 else float("nan")}


def pick_user_rule(df: pd.DataFrame, ok_col: str, yield_col="ann_bid_yield", prob_col="p_assign_s2"):
    """用户规则：通过判定与过滤的合约中，年化 bid 收益率最高；并列（0.01 个百分点）取被行权概率低的。"""
    sub = df[df[ok_col]].copy()
    if sub.empty:
        return None
    sub["__yr"] = sub[yield_col].round(TIE_DECIMALS)
    sub = sub.sort_values(["__yr", prob_col, "dte", "strike"], ascending=[False, True, True, False])
    return sub.drop(columns="__yr").iloc[0]


def pick_max_excess(df: pd.DataFrame, ok_col: str, excess_col="excess_pct_s2"):
    sub = df[df[ok_col]]
    if sub.empty:
        return None
    return sub.sort_values([excess_col, "dte"], ascending=[False, True]).iloc[0]


# ------------------------------------------------------------------ 数据
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_inputs():
    px = pd.read_csv(DATA / "prices_close.csv", index_col=0, parse_dates=True).sort_index()
    ed = pd.read_csv(DATA / "earnings_dates.csv", parse_dates=["date"])
    rt = pd.read_csv(DATA / "aux" / "dtb3_daily.csv", parse_dates=["date"]).set_index("date")["rate_pct"]
    pw = pd.read_csv(DATA / "portfolio_weights.csv").set_index("ticker")
    return px, ed, rt, pw


def ticker_inputs(tk, px, ed, rt, pw):
    """每只的 S、r、β、σ_P、μ 情景、跳空分布与下一次财报。"""
    idx = px.index[px.index <= ASOF]
    close = px[tk]
    S = float(close.loc[ASOF])
    d_rate = float(rt[rt.index <= ASOF].iloc[-1])
    r = tbill_cont_rate(d_rate)

    # β
    b = weekly_beta(close, px["SPY"], ASOF)
    beta_src = "自身 104 周"
    beta_raw = b["beta_raw"]
    peer_betas = {}
    if b["n_weeks"] < BETA_MIN_WEEKS:
        for p in BETA_PEERS.get(tk, []):
            peer_betas[p] = weekly_beta(px[p], px["SPY"], ASOF)["beta_raw"]
        beta_raw_used = float(np.median(list(peer_betas.values())))
        beta_src = f"自身仅 {b['n_weeks']} 周，改用同业 {'/'.join(peer_betas)} 中位数"
    else:
        beta_raw_used = beta_raw
        if b["n_weeks"] < BETA_WEEKS:
            beta_src = f"自身 {b['n_weeks']} 周（上市不足 2 年）"
    beta = float(np.clip(beta_raw_used, *BETA_CLIP))

    # 财报反应（历史）
    ev = ed[ed.ticker == tk].sort_values("date")
    react_all = reaction_table(close, ev, idx)
    react_days = list(react_all.t1)
    react_s = react_all[react_all.t1 >= JUMP_START]

    # σ_P
    rv20, rv20_nx = rv_ex_earnings(close, react_days, 20, return_excluded=True)
    rv63, rv63_nx = rv_ex_earnings(close, react_days, 63, return_excluded=True)
    sigma_p = 0.5 * (rv20 + rv63)
    rv20_raw = rv_ex_earnings(close, [], 20)
    rv63_raw = rv_ex_earnings(close, [], 63)

    # 动量（情景 4）
    s = close.dropna()
    s = s[s.index <= ASOF]
    if len(s) > MOM_DAYS:
        mom = float(np.log(s.iloc[-1] / s.iloc[-1 - MOM_DAYS]))
        mom_note = "过去 252 个交易日对数收益"
        mom_days = MOM_DAYS
    else:
        mom_days = len(s) - 1
        mom = float(np.log(s.iloc[-1] / s.iloc[0]) * 252.0 / mom_days)
        mom_note = f"上市仅 {mom_days} 个交易日，按上市以来对数收益 × 252/{mom_days} 年化"

    mus = mu_scenarios(r, beta, mom)

    # 下一次财报
    nxt = ev[ev.date > ASOF].sort_values("date").iloc[0]
    react_next = future_reaction_day(nxt.date, nxt.timing)

    return {
        "ticker": tk, "S": S, "tbill_discount_pct": d_rate, "r": r,
        "beta_raw_own": beta_raw, "beta_n_weeks": b["n_weeks"], "beta_raw_used": beta_raw_used,
        "beta_peers": peer_betas, "beta": beta, "beta_source": beta_src,
        "rv20_ex": rv20, "rv63_ex": rv63, "rv20_n_excluded": rv20_nx, "rv63_n_excluded": rv63_nx, "rv20_raw": rv20_raw, "rv63_raw": rv63_raw, "sigma_p": sigma_p,
        "mom": mom, "mom_days": mom_days, "mom_note": mom_note, "mus": mus,
        "react_all": react_all, "react_sample": react_s,
        "next_earn": pd.Timestamp(nxt.date), "next_timing": nxt.timing, "next_confirmed": bool(nxt.confirmed),
        "next_source": str(nxt.source), "react_next": react_next,
        "shares": int(round(float(pw.loc[tk, "shares_13f"]))),
    }


def jump_model(tk, info, term, px, ed):
    """基准跳空分布。历史 ≥ 4 次：自身经验分布；否则 IV 隐含（正态），失败再退到同业池。"""
    idx = px.index[px.index <= ASOF]
    J_own = info["react_sample"].J.values
    ies = implied_event_sd(term, info["react_next"])
    # 同业池（CBRS 敏感性用；其他只报告）
    pool = []
    for p in JUMP_PEERS.get(tk, []):
        t = reaction_table(px[p], ed[ed.ticker == p].sort_values("date"), idx)
        pool.extend(t[t.t1 >= JUMP_START].J.values.tolist())
    pool = np.array(pool + J_own.tolist()) if JUMP_PEERS.get(tk) else np.array([])

    if len(J_own) >= MIN_JUMPS:
        J, shift = normalize_jumps(J_own)
        base = {"jumps": J, "weights": None, "shift": shift, "source": f"自身历史 {len(J_own)} 次（{JUMP_START.year} 年起）",
                "raw": J_own}
    elif ies is not None and np.isfinite(ies["event_sd"]):
        x, w = normal_jump_nodes(ies["event_sd"])
        J, shift = normalize_jumps(x, w)
        base = {"jumps": J, "weights": w, "shift": shift, "raw": None,
                "source": (f"自身历史仅 {len(J_own)} 次，改用 IV 隐含正态跳空："
                           f"{ies['pre_expiry'].date()} ATM IV {ies['pre_iv']:.1%} → {ies['post_expiry'].date()} "
                           f"ATM IV {ies['post_iv']:.1%}，σ_E = {ies['event_sd']:.1%}")}
    else:
        J, shift = normalize_jumps(pool)
        base = {"jumps": J, "weights": None, "shift": shift, "raw": pool,
                "source": f"自身历史仅 {len(J_own)} 次，IV 隐含不可用，改用同业池 {len(pool)} 次"}
    peer = None
    if len(pool) >= MIN_JUMPS:
        Jp, sp = normalize_jumps(pool)
        peer = {"jumps": Jp, "weights": None, "shift": sp, "raw": pool,
                "source": f"同业池 {'/'.join(JUMP_PEERS[tk])} + 自身，共 {len(pool)} 次"}
    return base, peer, ies


def jump_stats(jm):
    """跳空分布的样本数与分位（平移前的原始对数收益；IV 隐含正态按节点权重计）。"""
    if jm["raw"] is not None:
        J = np.asarray(jm["raw"], float)
        q = np.quantile(J, [0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0])
        return {"n": int(len(J)), "mean": float(J.mean()), "sd": float(J.std(ddof=1)),
                "mean_abs": float(np.abs(J).mean()),
                "q": dict(zip(["min", "p10", "p25", "p50", "p75", "p90", "max"], map(float, q)))}
    w = np.asarray(jm["weights"], float)
    J = np.asarray(jm["jumps"], float) + jm["shift"]
    m = float(w @ J)
    sd = float(math.sqrt(w @ (J - m) ** 2))
    q = {k: float(norm.ppf(v) * sd) for k, v in
         zip(["p10", "p25", "p50", "p75", "p90"], [0.1, 0.25, 0.5, 0.75, 0.9])}
    q.update({"min": float("nan"), "max": float("nan")})
    return {"n": 0, "mean": m, "sd": sd, "mean_abs": sd * math.sqrt(2 / math.pi), "q": q}


def build_candidates(tk, info, chain, term, jm_base, jm_peer):
    S, r, mus, sig = info["S"], info["r"], info["mus"], info["sigma_p"]
    n20 = contracts_needed(info["shares"], COVER_BASE_PERMILLE)
    n30 = contracts_needed(info["shares"], COVER_HIGH_PERMILLE)
    react = info["react_next"]
    alts = [(pd.Timestamp(d), future_reaction_day(pd.Timestamp(d), tm), src) for d, tm, src in ALT_EARNINGS.get(tk, [])]
    locks = [(pd.Timestamp(d), what) for d, what in LOCKUPS.get(tk, [])]

    c = chain[chain.option_type == "C"].copy()
    c["expiry"] = pd.to_datetime(c["expiry"])
    c["dte"] = (c.expiry - ASOF).dt.days
    c = c[c.dte.between(DTE_MIN, DTE_MAX) & (c.strike >= S - EPS)].sort_values(["expiry", "strike"])

    alt_mus = {"g30_s2": mu_scenarios(r, info["beta"], info["mom"], g=0.30)["s2"],
               "h6_s2": mu_scenarios(r, info["beta"], info["mom"], h_base=0.5)["s2"]}
    atm = term.set_index("expiry")
    rows = []
    for _, o in c.iterrows():
        T = o.dte / 365.0
        K = float(o.strike)
        bid, ask = float(o.bid), float(o.ask)
        sr = spread_ratio(bid, ask)
        mid = 0.5 * (bid + ask) if np.isfinite(sr) else float("nan")
        cross = bool(react <= o.expiry)
        J, W = (jm_base["jumps"], jm_base["weights"]) if cross else (None, None)
        oi = float(o.open_interest) if np.isfinite(o.open_interest) else 0.0
        vol = float(o.volume) if np.isfinite(o.volume) else 0.0
        row = {
            "ticker": tk, "expiry": o.expiry.date(), "dte": int(o.dte), "T_years": T, "strike": K,
            "S": S, "k_over_s": K / S, "otm_pct": (K / S - 1) * 100,
            "bid": bid, "ask": ask, "mid": mid, "spread_over_mid": sr,
            "volume_0925": vol, "open_interest": oi,
            "iv_chain": float(o.implied_volatility), "delta_chain": float(o.delta),
            "bid_over_s_pct": bid / S * 100, "ann_bid_yield": bid / S * 365.0 / o.dte,
            "sigma_p": sig,
            "crosses_earnings": cross, "earnings_reaction_day": react.date(),
            "earnings_estimated": not info["next_confirmed"],
        }
        for i, (d, rd, src) in enumerate(alts):
            row["crosses_earnings_alt"] = bool(rd <= o.expiry)
            row["earnings_alt"] = f"{d.date()}（{src}）"
        crossed = [f"{d.date()} {w}" for d, w in locks if d <= o.expiry]
        row["lockups_crossed"] = "；".join(crossed) if locks else ""
        row["n_lockups_crossed"] = len(crossed) if locks else 0
        row["jump_source"] = jm_base["source"] if cross else "不跨财报，无跳空"

        # 基准 σ_P、p = bid
        ms = solve_mu_star(bid, S, K, sig, T, r, jumps=J, weights=W)
        row["mu_star"] = ms
        for k in ["s1", "s2", "s3", "s4"]:
            row[f"mu_{k}"] = mus[k]
            ex, pa = expected_excess(bid, S, K, mus[k], sig, T, r, jumps=J, weights=W)
            row[f"excess_pct_{k}"] = ex / S * 100
            row[f"p_assign_{k}"] = pa
        row["margin_s2"] = ms - mus["s2"]
        row["sigma_star_s2"] = solve_sigma_star(bid, S, K, mus["s2"], T, r, jumps=J, weights=W)
        ex2 = row["excess_pct_s2"] / 100 * S
        row["excess_usd_per_contract_s2"] = ex2 * 100
        row["n_contracts_20"] = n20
        row["n_contracts_30"] = n30
        row["n20_over_oi"] = n20 / oi if oi > 0 else float("inf")
        row["n30_over_oi"] = n30 / oi if oi > 0 else float("inf")
        row["excess_bp_holding_20_s2"] = ex2 * n20 * 100 / (info["shares"] * S) * 1e4
        row["excess_bp_holding_30_s2"] = ex2 * n30 * 100 / (info["shares"] * S) * 1e4
        row["pass_bid"] = pass_bid(bid)
        row["pass_spread"] = pass_spread(sr)
        row["pass_capacity"] = pass_capacity(n20, oi)
        row["pass_capacity_30"] = pass_capacity(n30, oi)
        row["pass_filters"] = row["pass_bid"] and row["pass_spread"] and row["pass_capacity"]
        row["pass_s1"] = bool(ms > mus["s1"])
        row["pass_s2"] = bool(ms > mus["s2"])
        row["pass_s3"] = bool(ms > mus["s3"])
        row["pass_s4"] = bool(ms > mus["s4"])
        row["better_base"] = row["pass_s2"] and row["pass_filters"]
        row["better_belief_s3"] = row["pass_s3"] and row["pass_filters"]
        if row["pass_s1"]:
            tag = "定价本身有利"
        elif row["pass_s2"]:
            tag = "靠估值回归"
        elif row["pass_s3"]:
            tag = "只靠信念"
        else:
            tag = "各情景都不利"
        row["tag"] = tag
        fails = []
        if not row["pass_s2"]:
            fails.append("μ*≤μ(2)")
        if not row["pass_bid"]:
            fails.append("bid<0.05")
        if not row["pass_spread"]:
            fails.append("价差>15%")
        if not row["pass_capacity"]:
            fails.append("20%张数>OI的20%")
        row["fail_reasons"] = "；".join(fails)
        row["n_fail"] = len(fails)

        # v5 容量与价差闸门（STRATEGY §6.5，仅作对照）
        cap_day = math.floor(min(0.2 * vol, 0.1 * oi))
        row["v5_spread_ok"] = bool(bid > 0 and np.isfinite(sr) and sr <= 0.10 + EPS)
        row["v5_daily_cap"] = cap_day
        row["v5_days_20"] = math.ceil(n20 / cap_day) if cap_day > 0 else float("inf")
        row["v5_cum_ok_20"] = bool(oi > 0 and Fraction(n20) <= Fraction(15, 100) * Fraction(int(round(oi))))
        row["v5_pass_20"] = row["v5_spread_ok"] and row["v5_cum_ok_20"] and row["v5_days_20"] <= 3

        # 敏感性：σ 改用 ATM IV（跨财报的到期用财报前到期的 ATM IV 作扩散，跳空照旧）
        if cross:
            pre = pre_event_iv(term, react)
            s_iv = pre["atm_iv"] if pre else float("nan")
            s_iv_src = f"{pre['expiry'].date()} ATM IV（财报前）" if pre else "无"
        else:
            s_iv = float(atm.loc[o.expiry, "atm_iv"]) if o.expiry in atm.index else float("nan")
            s_iv_src = f"{o.expiry.date()} ATM IV"
        row["sigma_iv"] = s_iv
        row["sigma_iv_source"] = s_iv_src
        row["mu_star_sigma_iv"] = solve_mu_star(bid, S, K, s_iv, T, r, jumps=J, weights=W) if np.isfinite(s_iv) else float("nan")
        row["excess_pct_s2_sigma_iv"] = (expected_excess(bid, S, K, mus["s2"], s_iv, T, r, jumps=J, weights=W)[0] / S * 100
                                         if np.isfinite(s_iv) else float("nan"))
        row["p_assign_s2_sigma_iv"] = (expected_excess(bid, S, K, mus["s2"], s_iv, T, r, jumps=J, weights=W)[1]
                                       if np.isfinite(s_iv) else float("nan"))
        row["better_sigma_iv"] = bool(row["mu_star_sigma_iv"] > mus["s2"]) and row["pass_filters"]
        # 敏感性：p 取 mid
        if np.isfinite(mid):
            row["mu_star_mid"] = solve_mu_star(mid, S, K, sig, T, r, jumps=J, weights=W)
            row["excess_pct_s2_mid"] = expected_excess(mid, S, K, mus["s2"], sig, T, r, jumps=J, weights=W)[0] / S * 100
            row["ann_mid_yield"] = mid / S * 365.0 / o.dte
        else:
            row["mu_star_mid"] = row["excess_pct_s2_mid"] = row["ann_mid_yield"] = float("nan")
        # 敏感性：g = 30%、H = 6 个月（只改门槛 μ(2)）
        for k, m in alt_mus.items():
            row[f"mu_{k}"] = m
            ex_k, pa_k = expected_excess(bid, S, K, m, sig, T, r, jumps=J, weights=W)
            row[f"excess_pct_{k}"] = ex_k / S * 100
            row[f"p_assign_{k}"] = pa_k
        # CBRS：跳空改用同业池
        if jm_peer is not None and tk in JUMP_PEERS:
            Jp, Wp = (jm_peer["jumps"], jm_peer["weights"]) if cross else (None, None)
            row["mu_star_jump_peer"] = solve_mu_star(bid, S, K, sig, T, r, jumps=Jp, weights=Wp)
            ex_p, pa_p = expected_excess(bid, S, K, mus["s2"], sig, T, r, jumps=Jp, weights=Wp)
            row["excess_pct_s2_jump_peer"] = ex_p / S * 100
            row["p_assign_s2_jump_peer"] = pa_p
        rows.append(row)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 敏感性与选择
VARIANTS = {
    # name: (说明, μ* 列, 门槛列, 超额列, 收益率列, 被行权概率列)
    "base": ("基准：σ_P、p=bid、g=15%、H=12 个月", "mu_star", "mu_s2", "excess_pct_s2", "ann_bid_yield", "p_assign_s2"),
    "sigma_iv": ("σ_P 改用 ATM IV", "mu_star_sigma_iv", "mu_s2", "excess_pct_s2_sigma_iv", "ann_bid_yield", "p_assign_s2_sigma_iv"),
    "g30": ("g 取 30%", "mu_star", "mu_g30_s2", "excess_pct_g30_s2", "ann_bid_yield", "p_assign_g30_s2"),
    "h6": ("H 取 6 个月", "mu_star", "mu_h6_s2", "excess_pct_h6_s2", "ann_bid_yield", "p_assign_h6_s2"),
    "p_mid": ("p 取 mid", "mu_star_mid", "mu_s2", "excess_pct_s2_mid", "ann_mid_yield", "p_assign_s2"),
    "crit_s1": ("判定改用情景 (1) 无观点", "mu_star", "mu_s1", "excess_pct_s1", "ann_bid_yield", "p_assign_s1"),
    "crit_s3": ("判定改用情景 (3) 用户信念 H=2 个月", "mu_star", "mu_s3", "excess_pct_s3", "ann_bid_yield", "p_assign_s3"),
    "jump_peer": ("CBRS 跳空改用同业池", "mu_star_jump_peer", "mu_s2", "excess_pct_s2_jump_peer", "ann_bid_yield", "p_assign_s2_jump_peer"),
}


def variant_frame(df, name):
    _, ms, thr, ex, y, pa = VARIANTS[name]
    if ms not in df.columns:
        return None
    d = df.copy()
    d["_ok"] = (d[ms] > d[thr]) & d["pass_filters"]
    d["_margin"] = d[ms] - d[thr]
    d["_ex"] = d[ex]
    d["_y"] = d[y]
    d["_pa"] = d[pa]
    return d


def summarize_variant(df, name):
    d = variant_frame(df, name)
    if d is None:
        return None
    out = {"variant": name, "desc": VARIANTS[name][0], "n_candidates": len(d),
           "n_pass_filters": int(d.pass_filters.sum()), "n_pass_verdict_any": int((d._margin > 0).sum()),
           "n_better": int(d._ok.sum())}
    f = d[d.pass_filters]
    out["best_margin_filtered"] = float(f._margin.max()) if len(f) else float("nan")
    if len(f):
        bm = f.sort_values("_margin", ascending=False).iloc[0]
        out["best_margin_contract"] = f"{bm.expiry} K{bm.strike:g}"
    u = pick_user_rule(d, "_ok", yield_col="_y", prob_col="_pa")
    m = pick_max_excess(d, "_ok", excess_col="_ex")
    for lab, row in [("user", u), ("maxex", m)]:
        if row is None:
            out[f"{lab}_contract"] = "无"
            for k in ["ann_yield", "mu_star", "mu_thr", "excess_pct", "p_assign", "otm_pct"]:
                out[f"{lab}_{k}"] = float("nan")
            out[f"{lab}_pass_s1"] = False
        else:
            out[f"{lab}_contract"] = f"{row.expiry} K{row.strike:g}"
            out[f"{lab}_ann_yield"] = float(row._y)
            out[f"{lab}_mu_star"] = float(row[VARIANTS[name][1]])
            out[f"{lab}_mu_thr"] = float(row[VARIANTS[name][2]])
            out[f"{lab}_excess_pct"] = float(row._ex)
            out[f"{lab}_p_assign"] = float(row._pa)
            out[f"{lab}_pass_s1"] = bool(row[VARIANTS[name][1]] > row.mu_s1)
            out[f"{lab}_otm_pct"] = float(row.otm_pct)
    return out


def selection_rows(df, tk, criterion, ok_col, excess_col, thr_col, ms_col="mu_star", prob_col="p_assign_s2"):
    """每只一个判定口径的选择。ok_col 为判定与过滤同时通过的布尔列。"""
    rows = []
    u = pick_user_rule(df, ok_col, prob_col=prob_col)
    m = pick_max_excess(df, ok_col, excess_col=excess_col)
    if u is not None:
        note_u = "用户规则：通过判定与过滤的合约中年化 bid 收益率最高"
        note_m = ("与用户规则选中相同" if (u.expiry == m.expiry and u.strike == m.strike)
                  else "期望超额最高（对照）")
        rows.append({"criterion": criterion, "pick": "user_rule", "status": "通过", "note": note_u, **u.to_dict()})
        rows.append({"criterion": criterion, "pick": "max_excess", "status": "通过", "note": note_m, **m.to_dict()})
        return rows
    # 没有合约通过：原因与最接近的三张（先比失败项数，再比 μ* 与门槛的差）
    thr_label = {"mu_s2": "μ(2)", "mu_s3": "μ(3)"}[thr_col]
    d = df.copy()
    pass_v = d[ms_col] > d[thr_col]
    d["_n_fail"] = ((~pass_v).astype(int) + (~d.pass_bid).astype(int)
                    + (~d.pass_spread).astype(int) + (~d.pass_capacity).astype(int))
    d["_margin"] = d[ms_col] - d[thr_col]
    # 先列通过流动性与容量过滤的（市场约束改不了，判定取决于 μ 观点），按 μ* 与门槛之差排序；
    # 不足三张时再按失败项数、差值补足。
    d["_nf"] = ~d.pass_filters
    close3 = d.sort_values(["_nf", "_n_fail", "_margin"], ascending=[True, True, False]).head(3)
    n_f = int(df.pass_filters.sum())
    n_v = int(pass_v.sum())
    reason = (f"{len(df)} 张候选中，{n_f} 张通过流动性与容量过滤，{n_v} 张满足 μ* > {thr_label}，"
              f"两者同时满足的为 0 张")
    for i, (_, r) in enumerate(close3.iterrows(), 1):
        fr = []
        if not (r[ms_col] > r[thr_col]):
            fr.append(f"μ*≤{thr_label}")
        if not r.pass_bid:
            fr.append("bid<0.05")
        if not r.pass_spread:
            fr.append("价差>15%")
        if not r.pass_capacity:
            fr.append("20%张数>OI的20%")
        rr = r.drop(labels=["_n_fail", "_margin", "_nf"]).to_dict()
        rows.append({"criterion": criterion, "pick": f"closest_{i}", "status": "无合约通过",
                     "note": reason + "；本张未通过：" + "、".join(fr), **rr})
    return rows


# ------------------------------------------------------------------ 波动率预测检验（σ_P 与 IV 哪个更准）
VOL_CHECK_TICKERS = ["INTC", "LITE"]       # DoltHub 面板里有真实 IV 的两只
VOL_CHECK_GAP = 0.05                       # "σ_P 比 IV 高 5 个点以上"的条件样本（当前四只都在此区间）


def vol_forecast_check(px, ed):
    """面板日期上（30 天目标、x=10%、窗口不含财报），比较两个扩散波动预测与随后实际波动：
    A = 剔除财报日的 RV20 与 RV63 平均（本筛选的 σ_P）；B = 所选到期的 ATM IV（面板 iv_atm）。
    实际 = 报价日之后到到期日（含）的日对数收益，剔除财报反应日，ddof=1，年化 √252。"""
    pan = pd.read_csv(DATA / "options" / "premium_panel_dolthub.csv", parse_dates=["date", "expiry"],
                      usecols=["ticker", "date", "target_dte", "x", "expiry", "dte", "iv_atm", "earnings_in_window"])
    rows, detail = [], []
    for tk in VOL_CHECK_TICKERS:
        close = px[tk].dropna()
        idx = close.index
        react = reaction_table(close, ed[ed.ticker == tk].sort_values("date"), idx, asof=idx[-1])
        rdays = pd.DatetimeIndex(react.t1)
        lr = np.log(close).diff().dropna()
        lr_ex = lr[~lr.index.isin(rdays)]
        q = pan[(pan.ticker == tk) & (pan.target_dte == 30) & (np.isclose(pan.x, 0.10))
                & (~pan.earnings_in_window.astype(bool)) & pan.iv_atm.notna()]
        for _, o in q.iterrows():
            hist = lr_ex[lr_ex.index <= o.date]
            if len(hist) < 63:
                continue
            fa = 0.5 * (hist.tail(20).std(ddof=1) + hist.tail(63).std(ddof=1)) * math.sqrt(252)
            fut = lr_ex[(lr_ex.index > o.date) & (lr_ex.index <= o.expiry)]
            if len(fut) < 10 or o.expiry > ASOF:
                continue
            real = fut.std(ddof=1) * math.sqrt(252)
            detail.append({"ticker": tk, "date": o.date, "expiry": o.expiry, "n_ret": len(fut),
                           "sigma_p": fa, "iv_atm": float(o.iv_atm), "realized": real})
    d = pd.DataFrame(detail)
    for tk, g in d.groupby("ticker"):
        for cond, sub in [("全部", g), (f"σ_P − IV ≥ {VOL_CHECK_GAP * 100:.0f} 个点", g[g.sigma_p - g.iv_atm >= VOL_CHECK_GAP])]:
            if len(sub) == 0:
                continue
            ea, eb = sub.sigma_p - sub.realized, sub.iv_atm - sub.realized
            rows.append({"ticker": tk, "sample": cond, "n_dates": len(sub),
                         "first": str(sub.date.min().date()), "last": str(sub.date.max().date()),
                         "mean_sigma_p": sub.sigma_p.mean(), "mean_iv": sub.iv_atm.mean(), "mean_realized": sub.realized.mean(),
                         "bias_sigma_p": ea.mean(), "bias_iv": eb.mean(),
                         "rmse_sigma_p": float(np.sqrt((ea ** 2).mean())), "rmse_iv": float(np.sqrt((eb ** 2).mean())),
                         "share_iv_closer": float((eb.abs() < ea.abs()).mean())})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 主流程
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    px, ed, rt, pw = load_inputs()
    all_inputs, all_cands, sel_rows, sens_rows, terms = [], {}, [], [], {}
    for tk in TICKERS:
        chain_path = DATA / "options" / "chains" / f"{tk}_{CHAIN_TAG}.parquet"
        chain = pd.read_parquet(chain_path)
        info = ticker_inputs(tk, px, ed, rt, pw)
        term = atm_term(chain, info["S"])
        terms[tk] = term
        jm_base, jm_peer, ies = jump_model(tk, info, term, px, ed)
        js = jump_stats(jm_base)
        pre = pre_event_iv(term, info["react_next"])
        own = info["react_sample"].J.values
        inp = {
            "ticker": tk, "asof": str(ASOF.date()), "S_close_0925": info["S"],
            "S_chain_underlying": float(chain.underlying_price.dropna().iloc[0]),
            "shares_13f": info["shares"],
            "n_contracts_20": contracts_needed(info["shares"], COVER_BASE_PERMILLE),
            "n_contracts_30": contracts_needed(info["shares"], COVER_HIGH_PERMILLE),
            "tbill_discount_pct": info["tbill_discount_pct"], "r_cont": info["r"],
            "beta_raw_own": info["beta_raw_own"], "beta_n_weeks": info["beta_n_weeks"],
            "beta_raw_used": info["beta_raw_used"], "beta_clipped": info["beta"], "beta_source": info["beta_source"],
            "beta_peers": json.dumps({k: round(v, 4) for k, v in info["beta_peers"].items()}, ensure_ascii=False),
            "rv20_raw": info["rv20_raw"], "rv63_raw": info["rv63_raw"],
            "rv20_ex_earn": info["rv20_ex"], "rv63_ex_earn": info["rv63_ex"], "sigma_p": info["sigma_p"],
            "rv20_n_excluded": info["rv20_n_excluded"], "rv63_n_excluded": info["rv63_n_excluded"],
            "mu_s1_no_view": info["mus"]["s1"], "mu_s2_reversion_H12": info["mus"]["s2"],
            "mu_s3_belief_H2": info["mus"]["s3"], "mu_s4_momentum": info["mus"]["s4"],
            "mom_note": info["mom_note"],
            "mu_g30_s2": mu_scenarios(info["r"], info["beta"], info["mom"], g=0.30)["s2"],
            "mu_h6_s2": mu_scenarios(info["r"], info["beta"], info["mom"], h_base=0.5)["s2"],
            "next_earnings": str(info["next_earn"].date()), "next_timing": info["next_timing"],
            "next_confirmed": info["next_confirmed"], "next_source": info["next_source"],
            "next_reaction_day": str(info["react_next"].date()),
            "earnings_alt": "；".join(f"{d}（{s}）" for d, _, s in ALT_EARNINGS.get(tk, [])),
            "jump_source": jm_base["source"], "jump_n_own_since2018": int(len(own)),
            "jump_n_own_all": int(len(info["react_all"])),
            "jump_n_used": js["n"], "jump_mean": js["mean"], "jump_sd": js["sd"], "jump_mean_abs": js["mean_abs"],
            **{f"jump_{k}": v for k, v in js["q"].items()},
            "jump_shift_to_unit_mean": jm_base["shift"],
            "iv_pre_event_expiry": str(pre["expiry"].date()) if pre else "",
            "iv_pre_event_atm": pre["atm_iv"] if pre else float("nan"),
            "iv_implied_event_post_expiry": str(ies["post_expiry"].date()) if ies else "",
            "iv_implied_event_post_atm": ies["post_iv"] if ies else float("nan"),
            "iv_implied_event_sd": ies["event_sd"] if ies else float("nan"),
            "jump_peer_source": jm_peer["source"] if jm_peer else "",
            "jump_peer_sd": float(np.std(jm_peer["raw"], ddof=1)) if jm_peer else float("nan"),
            "chain_file": str(chain_path.relative_to(ROOT)), "chain_quote_time": str(chain.quote_time.iloc[0]),
        }
        all_inputs.append(inp)
        df = build_candidates(tk, info, chain, term, jm_base, jm_peer)
        all_cands[tk] = df
        df.to_csv(OUT / f"candidates_{tk}.csv", index=False, float_format="%.6g")
        sel_rows += selection_rows(df, tk, "base_s2", "better_base", "excess_pct_s2", "mu_s2")
        sel_rows += selection_rows(df, tk, "belief_s3", "better_belief_s3", "excess_pct_s3", "mu_s3")
        sel_rows += selection_rows(df, tk, "sigma_iv_s2", "better_sigma_iv", "excess_pct_s2_sigma_iv", "mu_s2",
                                   ms_col="mu_star_sigma_iv", prob_col="p_assign_s2_sigma_iv")
        for v in VARIANTS:
            if v == "jump_peer" and tk not in JUMP_PEERS:
                continue
            s = summarize_variant(df, v)
            if s is not None:
                sens_rows.append({"ticker": tk, **s})

    inputs = pd.DataFrame(all_inputs)
    inputs.to_csv(OUT / "inputs.csv", index=False, float_format="%.6g")
    sel = pd.DataFrame(sel_rows)
    lead = ["ticker", "criterion", "pick", "status", "note"]
    sel = sel[lead + [c for c in sel.columns if c not in lead]]
    sel.to_csv(OUT / "selection.csv", index=False, float_format="%.6g")
    sens = pd.DataFrame(sens_rows)
    sens.to_csv(OUT / "screen_sensitivity.csv", index=False, float_format="%.6g")

    vchk = vol_forecast_check(px, ed)
    vchk.to_csv(OUT / "screen_vol_forecast_check.csv", index=False, float_format="%.6g")

    write_screen(inputs, all_cands, sel, sens, terms, vchk)

    files_in = [DATA / "prices_close.csv", DATA / "earnings_dates.csv", DATA / "aux" / "dtb3_daily.csv",
                DATA / "portfolio_weights.csv", DATA / "options" / "premium_panel_dolthub.csv"] + [DATA / "options" / "chains" / f"{t}_{CHAIN_TAG}.parquet" for t in TICKERS]
    manifest = {"script": str(Path(__file__).resolve().relative_to(ROOT)), "script_sha256": sha256(Path(__file__)),
                "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "inputs": {str(p.relative_to(ROOT)): sha256(p) for p in files_in},
                "outputs": sorted(p.name for p in OUT.glob("*") if p.is_file() and p.name != "screen_run_manifest.json")}
    (OUT / "screen_run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(inputs.T.to_string())
    print(sens.to_string())


def write_screen(inputs, cands, sel, sens, terms, vchk):
    """SCREEN.md 由本函数生成，文中数字全部来自上面的计算。"""
    try:
        from screen_report import render  # 同目录
    except ImportError:
        print("screen_report.py 不存在，跳过 SCREEN.md")
        return
    (OUT / "SCREEN.md").write_text(render(inputs, cands, sel, sens, terms, vchk, globals()), encoding="utf-8")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
