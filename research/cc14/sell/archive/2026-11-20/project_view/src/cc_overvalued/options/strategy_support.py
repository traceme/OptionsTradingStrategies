"""策略文档 research/STRATEGY_CC_OVERVALUED.md 的支撑计算（不改任何已有输出）。

只读：select_calls.py 的函数与常量、research/cc_overvalued/options/candidates_<T>.csv、
      data/prices_close.csv、data/options/chains/<T>_2026-09-27.parquet、data/himension_13f_2026Q2_full.csv。
只写：research/cc_overvalued/options/strat_*.csv 与 strat_run_manifest.json。

计算内容
1. strat_contracts.csv   通过流动性与容量过滤的合约（14 张）在三种扩散波动口径下的 μ*、期望超额、
                          被行权概率与最低可接受权利金 p_min；另报跳空不平移（任务字面定义）的敏感性，
                          以及按 ask 计的 μ*（持有剩余空头 = 以 ask 卖出这张合约，用于买回规则）。
   扩散波动口径：
     P   σ_P（RV20、RV63 剔除财报后平均；任务基准）
     IVa 财报前最后一个到期的 ATM IV（SCREEN 的 σ=IV 敏感性）
     IVc 合约自身到期的 ATM IV，扣掉 IV 期限结构隐含的财报方差：σ² = IV_exp² − σ_E²/T
     IVb 同 IVc，但扣掉历史跳空方差（CBRS 无足够历史，与 IVc 相同）
     IVd IVc 加上 IV 的历史预测偏差（screen_vol_forecast_check.csv，σ_P − IV ≥ 5 个点的样本，取 −bias_iv）；
         NBIS、CBRS 没有 IV 历史，取 INTC、LITE 中较大的修正量（〔假设〕，偏保守）
     IVk 行权价自身的链上 IV，按 IVc 的同一公式扣财报方差：σ² = IV_K² − σ_E²/T（偏度敏感性，v0.2 新增）
     IVkd IVk 加上与 IVd 相同的偏差修正
   另报：执行边际（bid − p_min 与半价差、最小报价单位的比较）、p_min 对 S 与 σ 的斜率、20% 覆盖的 vega、
   5 个交易日可建张数与对应美元、各口径的标签（定价本身有利 / 靠估值回归 / 只靠信念 / 各情景都不利）。
2. strat_picks.csv       每种口径下的用户规则选中与期望超额最高（基准门槛 μ(2)，g=15%，H=12 个月）。
3. strat_g_grid.csv      合理价未知：高估幅度 g 取不同值时，μ(2) 与通过张数、选中。
4. strat_cycle_dist.csv  单个到期周期的超额分布（蒙特卡洛），用于停止条件与评估功效。
5. strat_stop_sim.csv    连续 6、12 个周期的累计超额与连续被行权（蒙特卡洛），用于停止阈值。
6. strat_stress.csv      历史 40 个交易日涨幅（09-25 至 11-20 为 40 个交易日）套到代表合约上的压力损失。
7. strat_gate_bounds.csv 用户"高估 ≥15%"推出的合理价上限 S/1.15。
8. strat_calib_power.csv 被行权次数的校准检验：原假设为情景 (2) 的被行权概率，单侧 10% 的临界次数与功效。
9. strat_monitor_power.csv 实现波动与 σ* 对照的精度：n 个日收益估计波动的相对标准误 ≈ 1/√(2n)；
                          另报按 screen_vol_forecast_check.csv 的 IV RMSE 估的单周期相对误差。
10. strat_joint_stress.csv 四只（或各口径选中的几只）同时统一大涨时的合计到期超额（20% 覆盖与 5 日可建张数）。
11. strat_sigE_windows.csv σ_E（IV 隐含财报波动）没有定义的日期区间；IVc 与 IVa 是否按构造相同。
12. strat_exec_schedule.csv 执行时点的美东时间与新加坡时间（11-01 前后）。
13. strat_doc_extras.csv  其余派生数字（μ(2) − r、回归平均速度、偏差修正的有效样本标准误、最小报价单位等），键值表。
v0.2（2026-09-28）按审阅意见新增 10–13 与 IVk、IVkd、执行边际等列；新增部分用独立随机数流，原有输出逐位不变。
v0.3（2026-09-28）按第三份审阅意见新增（原有输出逐位不变，只增列、增行）：
  - strat_contracts.csv：pmin_minus_mid_IVk、pmin_minus_ask_IVkd、pmin_gt_ask_IVkd、g_star_<口径>
    （使 μ(2)(g) = μ* 的高估幅度 g；g 高于它时该口径通过）、exec_start_limit（中间价按最小报价单位向上取整）、
    S_hi_offset_start_<口径>（按起始限价算的 S_hi − S）。
  - strat_picks.csv：新增 sigma_method = "IVd+IVkd"（IVd 与 IVkd 同时通过，D1 的推荐口径）。
  - 执行边际后的用户规则选中（user_rule_exec）若不在代表合约里（NBIS 11-20 K300），补进单周期分布、
    停止条件模拟与压力；用独立随机数流 SEED_V03。
  - strat_joint_stress.csv：新增 "IVc 用户规则（执行边际）" 一组。
14. strat_vol_discrim.csv  σ_P 与 IVa 两个口径哪个更接近实际：以两者差距的一半（相对 IVa）对照
                          按表 3.5 RMSE 估的单周期误差，报 6、12 个周期后的标准误倍数与达到 2 个标准误所需周期。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc_overvalued/options/strategy_support.py
不下任何订单；不改任何输入文件。
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import select_calls as sc  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
OPT = ROOT / "research" / "cc_overvalued" / "options"
OUT = OPT
SEED = 20260928
N_MC = 400_000           # 单周期蒙特卡洛路径数
N_SEQ = 200_000          # 多周期序列数
CYCLES = (6, 12)         # 约 1 年、2 年（每周期约 56 天）
LOSS_GRID = [0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50]   # 累计落后阈值（占被覆盖市值）
RUN_GRID = [2, 3, 4]     # 连续被行权次数
G_GRID = [0.15, 0.30, 0.50, 1.00, 2.00]
STRESS_DAYS = 40         # 2026-09-25 至 2026-11-20 的交易日数
STRESS_START = pd.Timestamp("2018-01-01")
SIGMAS = ["P", "IVa", "IVb", "IVc", "IVd", "IVk", "IVkd"]
VOL_CHECK_SAMPLE = "σ_P − IV ≥ 5 个点"   # screen_vol_forecast_check.csv 中与当前状态相同的样本
UNIFORM_STRESS = [0.20, 0.50, 1.00]   # 统一压力：40 个交易日简单涨幅
ALPHA = 0.10          # 校准检验的单侧显著性
N_RET_CYCLE = 39      # 一个 56 天周期约 40 个交易日，剔除 1 个财报反应日
# ---- v0.2 新增（审阅意见）
SIGMAS_EXTRA = ["IVk", "IVkd"]   # 行权价自身 IV 口径（偏度敏感性）
BUILD_DAYS = 5        # 建仓期上限（交易日，设计值，与策略文档 §4.4 一致）
EXEC_TICKS = 2        # 执行边际下限：2 个最小报价单位（设计值）
EXEC_HALF_SPREAD = 0.5   # 执行边际下限：0.5 × (ask − bid)（设计值）
ST2_L = 0.20          # ST-2 的 L（设计值）
COVER_BASE = 0.20     # 起步覆盖比例
MIN_PER_DAY = 390     # 常规交易时段分钟数（09:30–16:00 ET）
CORR_DAYS = 252       # 校准检验联合模拟：日收益相关矩阵的窗口（剔除财报反应日）
N_CALIB = 200_000     # 校准检验联合模拟的序列数
SEED_V02 = SEED + 2   # 新增蒙特卡洛的独立随机数流，不影响原有输出
SEED_V03 = SEED + 3   # v0.3 补充合约（执行边际后的选中）的独立随机数流
REP_SET = {"INTC": "11-20 K140", "NBIS": "11-20 K380", "LITE": "11-20 K1200", "CBRS": "11-20 K250"}  # 各只代表合约
# 执行时点（美东时间）。开盘、收盘为交易所规则；MOC 截止为 NYSE 收盘竞价规则（Nasdaq 为 15:55），须向 IB 确认。
ET_EVENTS = [("开盘", "09:30"), ("下单窗口开始（开盘后 15 分钟）", "09:45"), ("到期日：记录现价距 K", "15:00"),
             ("到期日：R1 取现价", "15:45"), ("到期日：MOC 截止（须向 IB 确认）", "15:50"),
             ("下单窗口结束；撤销当日未成交；持有检验取价", "15:55"), ("收盘", "16:00")]
SGT_OFFSETS = {"11-01 前（美东夏令时）": 12, "11-01 起（美东标准时）": 13}


def jumps_for(row, jm):
    if not bool(row.crosses_earnings):
        return None, None
    return jm["jumps"], jm["weights"]


def jump_var(jm):
    J = np.asarray(jm["jumps"], float)
    w = np.full(len(J), 1.0 / len(J)) if jm["weights"] is None else np.asarray(jm["weights"], float) / np.sum(jm["weights"])
    m = float(w @ J)
    return float(w @ (J - m) ** 2)


def p_min(S, K, mu, sigma, T, r, jumps, weights):
    """使期望超额 = 0 的权利金（每股）：e^{−rT}(E_P[(S_T − K)^+] + 费用)。"""
    e, _ = sc.call_moments(S, K, mu, sigma, T, jumps, weights)
    return math.exp(-r * T) * (e + sc.FEE_PER_SHARE)


def sample_ST(rng, n, S, mu, sigma, T, jumps, weights):
    z = rng.standard_normal(n)
    if jumps is None:
        J = np.zeros(n)
    else:
        Jv = np.asarray(jumps, float)
        w = np.full(len(Jv), 1.0 / len(Jv)) if weights is None else np.asarray(weights, float) / np.sum(weights)
        J = Jv[rng.choice(len(Jv), size=n, p=w)]
    return S * np.exp(J + (mu - 0.5 * sigma ** 2) * T + sigma * math.sqrt(T) * z)


def excess_pct(bid, S, K, T, r, ST):
    return (bid * math.exp(r * T) - sc.FEE_PER_SHARE - np.maximum(ST - K, 0.0)) / S


def max_run(flags):
    """每行（序列）最长连续 True 的长度。flags: (n_seq, n_cyc) bool。"""
    best = np.zeros(flags.shape[0], int)
    cur = np.zeros(flags.shape[0], int)
    for j in range(flags.shape[1]):
        cur = np.where(flags[:, j], cur + 1, 0)
        best = np.maximum(best, cur)
    return best


def pbinom_tail(ps):
    """Poisson-binomial：返回 P(X ≥ c) 的数组（c = 0..n）。"""
    dist = np.array([1.0])
    for q in ps:
        dist = np.convolve(dist, [1 - q, q])
    return dist[::-1].cumsum()[::-1]


def iv_bias_correction():
    """IV 预测偏差修正量（波动率，正数表示 IV 偏低）。"""
    v = pd.read_csv(OPT / "screen_vol_forecast_check.csv")
    v = v[v["sample"] == VOL_CHECK_SAMPLE].set_index("ticker")
    own = {tk: float(max(0.0, -v.loc[tk, "bias_iv"])) for tk in v.index}
    fallback = max(own.values())
    return {tk: own.get(tk, fallback) for tk in sc.TICKERS}, {tk: ("自身" if tk in own else "取 INTC、LITE 较大者") for tk in sc.TICKERS}


def infer_ticks(chain):
    """由链上报价推断最小报价单位：分 3 美元以下与以上两档；全部是 0.10 的倍数取 0.10，否则全部是 0.05 的倍数取 0.05，否则 0.01。"""
    out = {}
    v = pd.concat([chain.bid, chain.ask]).dropna()
    for name, sub in [("lo", v[(v > 0) & (v < 3)]), ("hi", v[v >= 3])]:
        cents = np.round(sub.values * 100).astype(int)
        out[name] = 0.10 if len(cents) and (cents % 10 == 0).all() else (0.05 if len(cents) and (cents % 5 == 0).all() else 0.01)
    return out


def bs_vega_pt(S, K, sigma, T, r):
    """Black-Scholes vega（每股、每 1 个波动率点），无股息。"""
    sd = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / sd
    return S * math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) * math.sqrt(T) * 0.01


def tag_of(ms, mus):
    if ms > mus["s1"]:
        return "定价本身有利"
    if ms > mus["s2"]:
        return "靠估值回归"
    if ms > mus["s3"]:
        return "只靠信念"
    return "各情景都不利"


def reversion_avg_ratio(T, h):
    """指数回归（半衰期 h 年）在 [0, T] 内的平均速度与初始速度之比：(1 − 2^{−T/h}) / (T·ln2 / h)。"""
    return (1.0 - 2.0 ** (-T / h)) / (T * math.log(2.0) / h)


def vol_check_detail(px, ed):
    """复现 select_calls.vol_forecast_check 的逐日明细（同一口径），用于偏差修正的有效样本与标准误。"""
    pan = pd.read_csv(DATA / "options" / "premium_panel_dolthub.csv", parse_dates=["date", "expiry"],
                      usecols=["ticker", "date", "target_dte", "x", "expiry", "dte", "iv_atm", "earnings_in_window"])
    detail = []
    for tk in sc.VOL_CHECK_TICKERS:
        close = px[tk].dropna()
        idx = close.index
        react = sc.reaction_table(close, ed[ed.ticker == tk].sort_values("date"), idx, asof=idx[-1])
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
            if len(fut) < 10 or o.expiry > sc.ASOF:
                continue
            detail.append({"ticker": tk, "date": o.date, "expiry": o.expiry, "sigma_p": fa, "iv_atm": float(o.iv_atm),
                           "realized": fut.std(ddof=1) * math.sqrt(252)})
    return pd.DataFrame(detail)


def nonoverlap_count(sub):
    """按日期贪心取互不重叠的窗口（下一个报价日须晚于上一个所取窗口的到期日）。"""
    n, last = 0, pd.Timestamp.min
    for _, o in sub.sort_values("date").iterrows():
        if o.date > last:
            n += 1
            last = o.expiry
    return n


def main():
    rng = np.random.default_rng(SEED)
    px, ed, rt, pw = sc.load_inputs()
    bias_adj, bias_src = iv_bias_correction()
    total_13f = float(pd.read_csv(DATA / "himension_13f_2026Q2_full.csv")["value"].sum())

    contract_rows, pick_rows, grid_rows, dist_rows, stop_rows, stress_rows, bound_rows = [], [], [], [], [], [], []
    ctx = {}
    for tk in sc.TICKERS:
        chain = pd.read_parquet(DATA / "options" / "chains" / f"{tk}_{sc.CHAIN_TAG}.parquet")
        info = sc.ticker_inputs(tk, px, ed, rt, pw)
        term = sc.atm_term(chain, info["S"])
        jm_base, _, ies = sc.jump_model(tk, info, term, px, ed)
        S, r, mus = info["S"], info["r"], info["mus"]
        cand = pd.read_csv(OPT / f"candidates_{tk}.csv", parse_dates=["expiry"])
        f = cand[cand.pass_filters].copy()
        ticks = infer_ticks(chain)
        S_chain = float(chain.underlying_price.dropna().iloc[0])
        tatm = term.set_index("expiry")["atm_iv"]
        # 跳空不平移（任务字面：J 取原始经验分布）
        if jm_base["raw"] is not None:
            raw_J, raw_W = np.asarray(jm_base["raw"], float), None
        else:
            raw_J, raw_W = sc.normal_jump_nodes(ies["event_sd"])
        var_hist = jump_var(jm_base)
        sd_impl = ies["event_sd"] if ies and np.isfinite(ies["event_sd"]) else float("nan")
        bound_rows.append({"ticker": tk, "S": S, "fair_upper_bound": S / 1.15,
                           "note": "用户：现价高于合理价 15% 以上 ⇒ 合理价 < S/1.15"})
        rows = []
        for _, o in f.iterrows():
            T = float(o.T_years)
            K, bid, ask = float(o.strike), float(o.bid), float(o.ask)
            J, W = jumps_for(o, jm_base)
            iv_own = float(tatm.get(pd.Timestamp(o.expiry), float("nan")))
            sig = {"P": info["sigma_p"], "IVa": float(o.sigma_iv)}
            if bool(o.crosses_earnings):
                sig["IVb"] = math.sqrt(max(iv_own ** 2 - var_hist / T, 1e-8))
                sig["IVc"] = math.sqrt(max(iv_own ** 2 - sd_impl ** 2 / T, 1e-8)) if np.isfinite(sd_impl) else float("nan")
            else:
                sig["IVb"] = sig["IVc"] = iv_own
            sig["IVd"] = sig["IVc"] + bias_adj[tk]
            ivk = float(o.iv_chain)
            if bool(o.crosses_earnings):
                sig["IVk"] = math.sqrt(max(ivk ** 2 - sd_impl ** 2 / T, 1e-8)) if np.isfinite(sd_impl) else float("nan")
            else:
                sig["IVk"] = ivk
            sig["IVkd"] = sig["IVk"] + bias_adj[tk]
            row = {"ticker": tk, "contract": f"{pd.Timestamp(o.expiry):%m-%d} K{K:g}", "expiry": str(pd.Timestamp(o.expiry).date()),
                   "dte": int(o.dte), "T_years": T, "strike": K, "S": S, "otm_pct": float(o.otm_pct), "bid": bid, "ask": ask,
                   "mid": float(o.mid), "spread_over_mid": float(o.spread_over_mid), "open_interest": float(o.open_interest),
                   "ann_bid_yield": float(o.ann_bid_yield), "crosses_earnings": bool(o.crosses_earnings),
                   "iv_chain": float(o.iv_chain), "iv_atm_own_expiry": iv_own, "jump_var_hist": var_hist,
                   "event_sd_implied": sd_impl, "sigma_star_s2": float(o.sigma_star_s2),
                   "iv_bias_adj": bias_adj[tk], "iv_bias_src": bias_src[tk],
                   "n_contracts_20": int(o.n_contracts_20), "n_contracts_30": int(o.n_contracts_30),
                   "mu_s1": mus["s1"], "mu_s2": mus["s2"], "mu_s3": mus["s3"], "mu_s4": mus["s4"]}
            # v0.2：容量、执行与量级
            n20 = int(o.n_contracts_20)
            cap = int(o.v5_daily_cap)
            n_build = min(n20, BUILD_DAYS * cap)
            tick = ticks["hi"] if bid >= 3 else ticks["lo"]
            start_limit = round(math.ceil(float(o.mid) / tick - 1e-9) * tick, 4)   # 起始限价：中间价向上取整到最小报价单位
            vega_pt = bs_vega_pt(S, K, float(o.iv_chain), T, r)
            row.update({"delta_chain": float(o.delta_chain), "volume_0925": int(o.volume_0925), "v5_daily_cap": cap,
                        "tag_task": o.tag, "S_chain": S_chain, "tick": tick,
                        "exec_need": max(EXEC_TICKS * tick, EXEC_HALF_SPREAD * (ask - bid)),
                        "half_spread": 0.5 * (ask - bid),
                        "n_build_5d": n_build, "cover_build_pct": n_build * 100 / info["shares"],
                        "build_share_of_target": n_build / n20,
                        "premium_usd_build": bid * 100 * n_build, "premium_usd_20": bid * 100 * n20,
                        "bs_vega_chain_pt": vega_pt, "vega_usd_20": vega_pt * 100 * n20,
                        "move_2min_usd": abs(float(o.delta_chain)) * S * float(o.iv_chain) * math.sqrt(2 / (252 * MIN_PER_DAY)),
                        "async_impact": float(o.delta_chain) * (S_chain - S),
                        "moc_shares_20": n20 * 100, "moc_usd_20": n20 * 100 * K, "exec_start_limit": start_limit})
            for m in SIGMAS:
                s_m = sig[m]
                row[f"sigma_{m}"] = s_m
                ms = sc.solve_mu_star(bid, S, K, s_m, T, r, jumps=J, weights=W)
                row[f"mu_star_{m}"] = ms
                row[f"mu_star_ask_{m}"] = sc.solve_mu_star(ask, S, K, s_m, T, r, jumps=J, weights=W)
                for k in ["s1", "s2", "s3", "s4"]:
                    ex, pa = sc.expected_excess(bid, S, K, mus[k], s_m, T, r, jumps=J, weights=W)
                    row[f"excess_pct_{k}_{m}"] = ex / S * 100
                    row[f"p_assign_{k}_{m}"] = pa
                row[f"p_min_s2_{m}"] = p_min(S, K, mus["s2"], s_m, T, r, J, W)
                # μ* 的价格含义：到期日股价的期望低于 S·e^{μ*T} 时，卖出优于持有
                row[f"breakeven_exp_return_{m}"] = math.expm1(ms * T) if np.isfinite(ms) else float("nan")
                row[f"breakeven_exp_price_{m}"] = S * math.exp(ms * T) if np.isfinite(ms) else float("nan")
                ex2_usd = row[f"excess_pct_s2_{m}"] / 100 * S * 100
                row[f"excess_usd_20_s2_{m}"] = ex2_usd * int(o.n_contracts_20)
                row[f"excess_bp13f_20_s2_{m}"] = ex2_usd * int(o.n_contracts_20) / total_13f * 1e4
                row[f"excess_bp_position_20_s2_{m}"] = ex2_usd * int(o.n_contracts_20) / (info["shares"] * S) * 1e4
                row[f"margin_s2_{m}"] = ms - mus["s2"]
                row[f"pass_s2_{m}"] = bool(ms > mus["s2"])
                row[f"pass_s1_{m}"] = bool(ms > mus["s1"])
                row[f"pass_s3_{m}"] = bool(ms > mus["s3"])
                row[f"tag_{m}"] = tag_of(ms, mus) if np.isfinite(s_m) else "无"
                row[f"excess_usd_build_s2_{m}"] = ex2_usd * n_build
                pm = row[f"p_min_s2_{m}"]
                row[f"exec_margin_{m}"] = bid - pm
                row[f"exec_ok_{m}"] = bool(bid - pm >= row["exec_need"] - 1e-9)
                if np.isfinite(s_m):
                    hS, hv = S * 1e-4, 1e-3
                    dS = (p_min(S + hS, K, mus["s2"], s_m, T, r, J, W) - p_min(S - hS, K, mus["s2"], s_m, T, r, J, W)) / (2 * hS)
                    dv = (p_min(S, K, mus["s2"], s_m + hv, T, r, J, W) - p_min(S, K, mus["s2"], s_m - hv, T, r, J, W)) / (2 * hv) * 0.01
                else:
                    dS = dv = float("nan")
                row[f"dpmin_dS_{m}"] = dS
                row[f"dpmin_dvolpt_{m}"] = dv
                row[f"margin_volpts_{m}"] = (bid - pm) / dv if dv and np.isfinite(dv) else float("nan")
                row[f"S_hi_offset_{m}"] = (bid - pm) / dS if dS and np.isfinite(dS) and bid > pm else float("nan")
                # v0.3：按起始限价算的 S_hi − S；使 μ(2)(g) = μ* 的高估幅度 g*（H 取基准 12 个月）
                row[f"S_hi_offset_start_{m}"] = ((start_limit - pm) / dS if dS and np.isfinite(dS) and start_limit > pm
                                                 else float("nan"))
                row[f"g_star_{m}"] = (math.expm1((mus["s1"] - ms) * sc.H_BASE / math.log(2.0)) if np.isfinite(ms)
                                      else float("inf"))
            # v0.3：IVk 的 p_min 与中间价之差；IVkd 的 p_min 与 ask 之差
            row["pmin_minus_mid_IVk"] = row["p_min_s2_IVk"] - float(o.mid)
            row["pmin_minus_ask_IVkd"] = row["p_min_s2_IVkd"] - ask
            row["pmin_gt_ask_IVkd"] = bool(row["p_min_s2_IVkd"] > ask)
            # 跳空不平移（σ_P 与 IVa）
            Jr, Wr = (raw_J, raw_W) if bool(o.crosses_earnings) else (None, None)
            for m in ["P", "IVa"]:
                ms_r = sc.solve_mu_star(bid, S, K, sig[m], T, r, jumps=Jr, weights=Wr)
                row[f"mu_star_rawjump_{m}"] = ms_r
                row[f"pass_s2_rawjump_{m}"] = bool(ms_r > mus["s2"])
                row[f"pass_s1_rawjump_{m}"] = bool(ms_r > mus["s1"])
                ex_r, pa_r = sc.expected_excess(bid, S, K, mus["s2"], sig[m], T, r, jumps=Jr, weights=Wr)
                row[f"excess_pct_s2_rawjump_{m}"] = ex_r / S * 100
            rows.append(row)
        dfc = pd.DataFrame(rows)
        contract_rows.append(dfc)
        ctx[tk] = {"info": info, "jm": jm_base, "df": dfc, "term": term, "ies": ies, "ticks": ticks}

        # 每种口径的选中
        for m in SIGMAS:
            ok = dfc[dfc[f"pass_s2_{m}"]].copy()
            base = {"ticker": tk, "sigma_method": m, "n_pass": int(len(ok)),
                    "best_margin_pp": float((dfc[f"mu_star_{m}"] - mus["s2"]).max() * 100) if len(dfc) else float("nan")}
            if ok.empty:
                pick_rows.append({**base, "user_rule": "无", "max_excess": "无", "n_pass_exec": 0, "user_rule_exec": "无",
                                  "n_pass_s1": int(dfc[f"pass_s1_{m}"].sum())})
                continue
            ok["__y"] = ok.ann_bid_yield.round(sc.TIE_DECIMALS)
            u = ok.sort_values(["__y", f"p_assign_s2_{m}", "dte", "strike"], ascending=[False, True, True, False]).iloc[0]
            x = ok.sort_values([f"excess_pct_s2_{m}", "dte"], ascending=[False, True]).iloc[0]
            okx = ok[ok[f"exec_ok_{m}"]]
            base["n_pass_exec"] = int(len(okx))
            if okx.empty:
                base["user_rule_exec"] = "无"
            else:
                base["user_rule_exec"] = okx.sort_values(["__y", f"p_assign_s2_{m}", "dte", "strike"],
                                                         ascending=[False, True, True, False]).iloc[0].contract
            base["n_pass_s1"] = int(dfc[f"pass_s1_{m}"].sum())
            pick_rows.append({**base, "user_rule": u.contract, "user_ann_yield": u.ann_bid_yield,
                              "user_mu_star": u[f"mu_star_{m}"], "user_excess_pct_s2": u[f"excess_pct_s2_{m}"],
                              "user_p_assign_s2": u[f"p_assign_s2_{m}"], "user_p_assign_s4": u[f"p_assign_s4_{m}"],
                              "user_p_min": u[f"p_min_s2_{m}"], "user_bid": u.bid,
                              "max_excess": x.contract, "maxex_ann_yield": x.ann_bid_yield,
                              "maxex_mu_star": x[f"mu_star_{m}"], "maxex_excess_pct_s2": x[f"excess_pct_s2_{m}"],
                              "maxex_p_assign_s2": x[f"p_assign_s2_{m}"], "maxex_p_min": x[f"p_min_s2_{m}"], "maxex_bid": x.bid})

        # 跳空不平移（研究口径字面，σ_P）的用户规则选中（v0.2）
        okr = dfc[dfc["pass_s2_rawjump_P"]].copy()
        if okr.empty:
            pick_rows.append({"ticker": tk, "sigma_method": "P_rawjump", "n_pass": 0, "user_rule": "无", "max_excess": "无",
                              "n_pass_s1": int(dfc["pass_s1_rawjump_P"].sum())})
        else:
            okr["__y"] = okr.ann_bid_yield.round(sc.TIE_DECIMALS)
            ur = okr.sort_values(["__y", "strike"], ascending=[False, False]).iloc[0]
            pick_rows.append({"ticker": tk, "sigma_method": "P_rawjump", "n_pass": int(len(okr)), "user_rule": ur.contract,
                              "max_excess": okr.sort_values("excess_pct_s2_rawjump_P", ascending=False).iloc[0].contract,
                              "n_pass_s1": int(dfc["pass_s1_rawjump_P"].sum())})

        # D1 推荐：IVd 与 IVkd 同时通过（v0.3）
        okj = dfc[dfc["pass_s2_IVd"] & dfc["pass_s2_IVkd"]].copy()
        recj = {"ticker": tk, "sigma_method": "IVd+IVkd", "n_pass": int(len(okj)),
                "n_pass_s1": int((dfc["pass_s1_IVd"] & dfc["pass_s1_IVkd"]).sum())}
        if okj.empty:
            recj.update({"user_rule": "无", "max_excess": "无", "n_pass_exec": 0, "user_rule_exec": "无"})
        else:
            okj["__y"] = okj.ann_bid_yield.round(sc.TIE_DECIMALS)
            order = (["__y", "p_assign_s2_IVd", "dte", "strike"], [False, True, True, False])
            okjx = okj[okj["exec_ok_IVd"] & okj["exec_ok_IVkd"]]
            recj.update({"user_rule": okj.sort_values(order[0], ascending=order[1]).iloc[0].contract,
                         "max_excess": okj.sort_values(["excess_pct_s2_IVd", "dte"], ascending=[False, True]).iloc[0].contract,
                         "n_pass_exec": int(len(okjx)),
                         "user_rule_exec": okjx.sort_values(order[0], ascending=order[1]).iloc[0].contract if len(okjx) else "无"})
        pick_rows.append(recj)

        # g 网格（H = 12 个月）
        for g in G_GRID:
            mu2g = mus["s1"] - sc.reversion_drift(g, 1.0)
            for m in ["P", "IVa", "IVc", "IVd"]:
                ok = dfc[dfc[f"mu_star_{m}"] > mu2g]
                if ok.empty:
                    grid_rows.append({"ticker": tk, "g": g, "mu2": mu2g, "sigma_method": m, "n_pass": 0, "user_rule": "无"})
                    continue
                exs = []
                for _, o in ok.iterrows():
                    J, W = (ctx[tk]["jm"]["jumps"], ctx[tk]["jm"]["weights"]) if o.crosses_earnings else (None, None)
                    exs.append(sc.expected_excess(o.bid, S, o.strike, mu2g, o[f"sigma_{m}"], o.T_years, r, jumps=J, weights=W)[0] / S * 100)
                ok = ok.assign(__ex=exs, __y=ok.ann_bid_yield.round(sc.TIE_DECIMALS))
                u = ok.sort_values(["__y", "strike"], ascending=[False, False]).iloc[0]
                x = ok.sort_values("__ex", ascending=False).iloc[0]
                grid_rows.append({"ticker": tk, "g": g, "mu2": mu2g, "sigma_method": m, "n_pass": int(len(ok)),
                                  "user_rule": u.contract, "user_excess_pct": u["__ex"],
                                  "max_excess": x.contract, "maxex_excess_pct": x["__ex"]})

    contracts = pd.concat(contract_rows, ignore_index=True)
    picks = pd.DataFrame(pick_rows)

    # ---------------------------------------------------------------- 周期分布与停止模拟
    # 代表合约：每只在 IVa 与 IVc 口径下的用户规则选中与期望超额最高；信念情景选中（selection.csv）。
    sel = pd.read_csv(OPT / "selection.csv")
    reps = []
    for tk in sc.TICKERS:
        pk = picks[picks.ticker == tk].set_index("sigma_method")
        for m in ["IVd", "IVc", "IVa"]:          # 去重时保留靠前的口径：推荐口径优先
            for col, role in [("user_rule", "用户规则"), ("max_excess", "期望超额最高")]:
                c = pk.loc[m, col]
                if isinstance(c, str) and c != "无":
                    reps.append((tk, c, f"{m} {role}", m))
        b = sel[(sel.ticker == tk) & (sel.criterion == "belief_s3") & (sel.pick == "user_rule")]
        if len(b):
            c = f"{pd.Timestamp(b.iloc[0].expiry):%m-%d} K{float(b.iloc[0].strike):g}"
            reps.append((tk, c, "信念情景 (3) 用户规则", "P"))
    seen = set()
    rep_rows = []
    for tk, c, role, m in reps:
        key = (tk, c)
        if key in seen:
            continue
        seen.add(key)
        rep_rows.append((tk, c, role, m))
    # v0.3：执行边际后的用户规则选中（user_rule_exec）若不在代表合约里，补在最后，用独立随机数流，原有行逐位不变
    extra_rows = []
    for tk in sc.TICKERS:
        pk = picks[picks.ticker == tk].set_index("sigma_method")
        for m in ["IVd", "IVc", "IVa"]:
            c = pk.loc[m, "user_rule_exec"]
            if isinstance(c, str) and c != "无" and (tk, c) not in seen:
                seen.add((tk, c))
                extra_rows.append((tk, c, f"{m} 用户规则（执行边际）", m))
    all_reps = rep_rows + extra_rows
    rng3 = np.random.default_rng(SEED_V03)

    for i_rep, (tk, c, role, m_role) in enumerate(all_reps):
        rng_ = rng if i_rep < len(rep_rows) else rng3
        info, jm = ctx[tk]["info"], ctx[tk]["jm"]
        o = ctx[tk]["df"].set_index("contract").loc[c]
        S, r, mus, T, K, bid = info["S"], info["r"], info["mus"], o.T_years, o.strike, o.bid
        J, W = (jm["jumps"], jm["weights"]) if o.crosses_earnings else (None, None)
        roles = [x[2] for x in all_reps if x[0] == tk and x[1] == c]
        for m in ["P", "IVa", "IVc", "IVd"]:
            for sname in ["s1", "s2", "s4"]:
                ST = sample_ST(rng_, N_MC, S, mus[sname], o[f"sigma_{m}"], T, J, W)
                ex = excess_pct(bid, S, K, T, r, ST) * 100
                mean, sd = float(ex.mean()), float(ex.std(ddof=1))
                mean_an = float(o[f"excess_pct_{sname}_{m}"])
                dist_rows.append({"ticker": tk, "contract": c, "role": "；".join(roles), "sigma_method": m, "scenario": sname,
                                  "mu": mus[sname], "sigma": o[f"sigma_{m}"], "mean_pct_analytic": mean_an,
                                  "p_assign_analytic": float(o[f"p_assign_{sname}_{m}"]), "mean_pct_mc": mean, "sd_pct": sd,
                                  "se_mean_pct": sd / math.sqrt(N_MC),
                                  "p01_pct": float(np.quantile(ex, 0.01)), "p05_pct": float(np.quantile(ex, 0.05)),
                                  "p50_pct": float(np.quantile(ex, 0.50)), "p95_pct": float(np.quantile(ex, 0.95)),
                                  "max_pct": float(bid * math.exp(r * T) - sc.FEE_PER_SHARE) / S * 100,
                                  "p_assign": float((ST > K).mean()),
                                  "p_loss_gt5": float((ex < -5).mean()), "p_loss_gt10": float((ex < -10).mean()),
                                  "cycles_for_t2": float((2 * sd / mean_an) ** 2) if mean_an > 0 else float("inf")})
        # 多周期（i.i.d. 重复同一合约，超额按占当期现价的百分比相加）
        m_null = m_role if m_role != "P" else "IVa"
        for label, m, sname in [("原假设：该口径 + 情景(2)", m_null, "s2"), ("情景(1)", m_null, "s1"),
                                ("动量情景(4)", m_null, "s4"), ("σ_P + 情景(2)", "P", "s2")]:
            n_cyc = max(CYCLES)
            ST = sample_ST(rng_, N_SEQ * n_cyc, S, mus[sname], o[f"sigma_{m}"], T, J, W).reshape(N_SEQ, n_cyc)
            ex = excess_pct(bid, S, K, T, r, ST)
            cum = np.cumsum(ex, axis=1)
            assign = ST > K
            for nc in CYCLES:
                runmin = cum[:, :nc].min(axis=1)
                mr = max_run(assign[:, :nc])
                mean_an = float(o[f"excess_pct_{sname}_{m}"])
                rec = {"ticker": tk, "contract": c, "key": f"{tk}|{c}", "null_world": label.startswith("原假设"),
                       "role": "；".join(roles), "world": label, "sigma_method": m,
                       "scenario": sname, "cycles": nc, "mean_cycle_analytic_pct": mean_an,
                       "mean_cum_pct": float(cum[:, nc - 1].mean() * 100),
                       "p10_cum_pct": float(np.quantile(cum[:, nc - 1], 0.10) * 100),
                       "runmin_q10_pct": float(np.quantile(runmin, 0.10) * 100),
                       "runmin_q05_pct": float(np.quantile(runmin, 0.05) * 100),
                       "exp_assignments": float(assign[:, :nc].sum(axis=1).mean())}
                for L in LOSS_GRID:
                    rec[f"p_hit_L{int(round(L * 100))}"] = float((runmin <= -L).mean())
                    rec[f"recover_cycles_L{int(round(L * 100))}"] = (L * 100 / mean_an) if mean_an > 0 else float("inf")
                for k in RUN_GRID:
                    rec[f"p_run_ge{k}"] = float((mr >= k).mean())
                stop_rows.append(rec)

    # ---------------------------------------------------------------- 压力：历史 40 个交易日涨幅
    for tk in sc.TICKERS:
        info = ctx[tk]["info"]
        s = px[tk].dropna()
        s = s[(s.index <= sc.ASOF)]
        lr = np.log(s.shift(-STRESS_DAYS) / s).dropna()
        full = lr[lr.index >= STRESS_START]
        last = lr[lr.index >= s.index[-1 - 252]] if len(s) > 253 else lr
        stats = {}
        for nm, ser in [("since2018", full), ("last252", last)]:
            if len(ser) == 0:
                continue
            stats[nm] = {"n": int(len(ser)), "p90": float(np.quantile(ser, 0.90)), "p95": float(np.quantile(ser, 0.95)),
                         "p99": float(np.quantile(ser, 0.99)), "max": float(ser.max()),
                         "max_start": str(ser.idxmax().date())}
        S, r = info["S"], info["r"]
        shares = info["shares"]
        for tk2, c, role, _ in all_reps:
            if tk2 != tk:
                continue
            o = ctx[tk]["df"].set_index("contract").loc[c]
            roles = [x[2] for x in all_reps if x[0] == tk and x[1] == c]
            items = [(nm, st, q, st[q]) for nm, st in stats.items() for q in ["p90", "p95", "p99", "max"]]
            items += [("uniform", {"n": 0, "max_start": ""}, f"+{int(u * 100)}%", math.log1p(u)) for u in UNIFORM_STRESS]
            for nm, st, q, R in items:
                ST = S * math.exp(R)
                ex_sh = o.bid * math.exp(r * o.T_years) - sc.FEE_PER_SHARE - max(ST - o.strike, 0.0)
                usd20 = ex_sh * 100 * o.n_contracts_20
                stress_rows.append({"ticker": tk, "contract": c, "role": "；".join(roles), "window": nm,
                                    "n_windows": st["n"], "quantile": q, "log_return_40d": R,
                                    "simple_return_40d": math.exp(R) - 1, "max_start": st["max_start"] if q == "max" else "",
                                    "S_T": ST, "excess_pct_of_S": ex_sh / S * 100, "excess_usd_20pct": usd20,
                                    "excess_pct_of_name_position": usd20 / (shares * S) * 100,
                                    "excess_bp_of_13f_total": usd20 / total_13f * 1e4, "n_contracts_20": int(o.n_contracts_20)})

    # ---------------------------------------------------------------- 校准检验（被行权次数）与波动监控
    calib_rows = []
    for m in ["IVa", "IVc", "IVd"]:
        pk = picks[picks.sigma_method == m].set_index("ticker")
        groups = {tk: [tk] for tk in sc.TICKERS}
        n_sel = int((pk["user_rule"] != "无").sum())
        if n_sel >= 2:
            groups[f"{'零一二三四'[n_sel]}只合计"] = sc.TICKERS
        for gname, tks in groups.items():
            for nc in CYCLES:
                p0, p1, p4b = [], [], []
                used = []
                for tk in tks:
                    c = pk.loc[tk, "user_rule"] if tk in pk.index else "无"
                    if not isinstance(c, str) or c == "无":
                        continue
                    o = ctx[tk]["df"].set_index("contract").loc[c]
                    p0 += [float(o[f"p_assign_s2_{m}"])] * nc
                    p1 += [float(o[f"p_assign_s4_{m}"])] * nc
                    p4b += [float(o["p_assign_s2_P"])] * nc
                    used.append(f"{tk} {c}")
                if not p0:
                    continue
                t0, t1, tP = pbinom_tail(p0), pbinom_tail(p1), pbinom_tail(p4b)
                crit = int(np.argmax(t0 <= ALPHA)) if (t0 <= ALPHA).any() else len(p0) + 1
                calib_rows.append({"sigma_method": m, "group": gname, "contracts": "；".join(used), "cycles": nc,
                                   "n_contracts": len(p0), "exp_null_s2": float(sum(p0)), "exp_alt_s4": float(sum(p1)),
                                   "exp_alt_sigmaP_s2": float(sum(p4b)), "critical_count": crit,
                                   "size_at_crit": float(t0[crit]) if crit < len(t0) else 0.0,
                                   "power_s4": float(t1[crit]) if crit < len(t1) else 0.0,
                                   "power_sigmaP_s2": float(tP[crit]) if crit < len(tP) else 0.0})
    vck = pd.read_csv(OPT / "screen_vol_forecast_check.csv")
    vck = vck[vck["sample"] == VOL_CHECK_SAMPLE].set_index("ticker")
    rel_rmse_own = {tk: float(vck.loc[tk, "rmse_iv"] / vck.loc[tk, "mean_realized"]) for tk in vck.index}
    rel_rmse = {tk: rel_rmse_own.get(tk, max(rel_rmse_own.values())) for tk in sc.TICKERS}
    mon_rows = []
    for m in ["IVa", "IVc", "IVd"]:
        pk = picks[picks.sigma_method == m].set_index("ticker")
        for tk in sc.TICKERS:
            c = pk.loc[tk, "user_rule"]
            if not isinstance(c, str) or c == "无":
                continue
            o = ctx[tk]["df"].set_index("contract").loc[c]
            for nc in (1,) + CYCLES:
                n = N_RET_CYCLE * nc
                mon_rows.append({"sigma_method": m, "ticker": tk, "contract": c, "cycles": nc, "n_returns": n,
                                 "rel_se_realized_vol": 1 / math.sqrt(2 * n), "sigma_open": float(o[f"sigma_{m}"]),
                                 "sigma_star_s2": float(o.sigma_star_s2),
                                 "rel_margin": float(o.sigma_star_s2 / o[f"sigma_{m}"] - 1),
                                 "rel_err_rmse_1cycle": rel_rmse[tk],
                                 "rel_err_rmse_src": "自身" if tk in rel_rmse_own else "取 INTC、LITE 较大者"})

    # ---------------------------------------------------------------- v0.3：σ_P 与 IVa 哪个更接近实际，需要多少周期
    # 判断"实际波动更接近哪一个"时，比较的是两者差距的一半；单周期误差取表 3.5 条件样本的 IV RMSE / 实际波动均值。
    disc_rows = []
    for tk in sc.TICKERS:
        o = ctx[tk]["df"].iloc[0]
        sp, sa = float(o.sigma_P), float(o.sigma_IVa)
        half = (sp - sa) / 2.0 / sa
        rr = rel_rmse[tk]
        rec = {"ticker": tk, "sigma_P": sp, "sigma_IVa": sa, "gap_volpts": (sp - sa) * 100, "half_gap_rel_IVa": half,
               "rel_err_rmse_1cycle": rr, "rel_err_rmse_src": "自身" if tk in rel_rmse_own else "无数据，取 INTC、LITE 较大者"}
        for nc in CYCLES:
            rec[f"se_{nc}c"] = rr / math.sqrt(nc)
            rec[f"z_{nc}c"] = half / (rr / math.sqrt(nc))
        rec["cycles_for_2se"] = (2.0 * rr / half) ** 2
        disc_rows.append(rec)

    # ---------------------------------------------------------------- v0.2：校准检验的联合模拟（相关）
    rng2 = np.random.default_rng(SEED_V02)
    lr_all = {}
    for tk in sc.TICKERS:
        s = px[tk].dropna()
        s = s[s.index <= sc.ASOF]
        lr = np.log(s).diff().dropna().tail(CORR_DAYS)
        lr = lr[~lr.index.isin(pd.DatetimeIndex(ctx[tk]["info"]["react_all"].t1))]
        lr_all[tk] = lr
    corr = pd.DataFrame(lr_all).corr(min_periods=20).loc[sc.TICKERS, sc.TICKERS]
    ev, evec = np.linalg.eigh(corr.values)
    C = evec @ np.diag(np.clip(ev, 1e-8, None)) @ evec.T
    d = np.sqrt(np.diag(C))
    C = C / np.outer(d, d)
    chol = np.linalg.cholesky(C)
    tix = {tk: i for i, tk in enumerate(sc.TICKERS)}
    calib = pd.DataFrame(calib_rows)
    corr_cols = {"critical_count_corr": [], "size_corr": [], "power_s4_corr": [], "size_corr_at_indep_crit": []}
    for _, cr in calib.iterrows():
        used = cr.contracts.split("；")
        nc = int(cr.cycles)
        cnt0 = np.zeros(N_CALIB, int)
        cnt4 = np.zeros(N_CALIB, int)
        for _ in range(nc):
            Z = rng2.standard_normal((N_CALIB, len(sc.TICKERS))) @ chol.T
            for u in used:
                tk, c = u.split(" ", 1)
                o = ctx[tk]["df"].set_index("contract").loc[c]
                info, jm = ctx[tk]["info"], ctx[tk]["jm"]
                m = cr.sigma_method
                sg, T, K, S = float(o[f"sigma_{m}"]), float(o.T_years), float(o.strike), info["S"]
                if bool(o.crosses_earnings):
                    Jv = np.asarray(jm["jumps"], float)
                    w = np.full(len(Jv), 1 / len(Jv)) if jm["weights"] is None else np.asarray(jm["weights"], float) / np.sum(jm["weights"])
                    Jd = Jv[rng2.choice(len(Jv), size=N_CALIB, p=w)]
                else:
                    Jd = np.zeros(N_CALIB)
                z = Z[:, tix[tk]]
                for mu_key, cnt in (("s2", cnt0), ("s4", cnt4)):
                    ST = S * np.exp(Jd + (info["mus"][mu_key] - 0.5 * sg ** 2) * T + sg * math.sqrt(T) * z)
                    cnt += (ST > K)
        n = int(cr.n_contracts)
        t0 = np.array([(cnt0 >= c).mean() for c in range(n + 2)])
        t4 = np.array([(cnt4 >= c).mean() for c in range(n + 2)])
        crit = int(np.argmax(t0 <= ALPHA)) if (t0 <= ALPHA).any() else n + 1
        corr_cols["critical_count_corr"].append(crit)
        corr_cols["size_corr"].append(float(t0[crit]) if crit < len(t0) else 0.0)
        corr_cols["power_s4_corr"].append(float(t4[crit]) if crit < len(t4) else 0.0)
        ci = int(cr.critical_count)
        corr_cols["size_corr_at_indep_crit"].append(float(t0[ci]) if ci < len(t0) else 0.0)
    for k, v in corr_cols.items():
        calib[k] = v
    iu = np.triu_indices(len(sc.TICKERS), 1)

    # ---------------------------------------------------------------- v0.2：四只同时大涨（统一涨幅）
    picks_all = picks.copy()
    joint_rows = []
    sets = {f"{m} 用户规则": {tk: c for tk, c in picks_all[picks_all.sigma_method == m][["ticker", "user_rule"]].values if c != "无"}
            for m in ["IVd", "IVc", "IVa"]}
    sets["四只代表合约"] = REP_SET
    sets["IVc 用户规则（执行边际）"] = {tk: c for tk, c in picks_all[picks_all.sigma_method == "IVc"][["ticker", "user_rule_exec"]].values
                                   if isinstance(c, str) and c != "无"}
    for sname, members in sets.items():
        for u in UNIFORM_STRESS:
            tot20 = totb = 0.0
            for tk, c in members.items():
                o = ctx[tk]["df"].set_index("contract").loc[c]
                info = ctx[tk]["info"]
                ST = info["S"] * (1 + u)
                ex_sh = o.bid * math.exp(info["r"] * o.T_years) - sc.FEE_PER_SHARE - max(ST - o.strike, 0.0)
                tot20 += ex_sh * 100 * o.n_contracts_20
                totb += ex_sh * 100 * o.n_build_5d
            joint_rows.append({"set": sname, "contracts": "；".join(f"{tk} {c}" for tk, c in members.items()),
                               "n_names": len(members), "scenario": f"+{int(u * 100)}%", "excess_usd_20pct": tot20,
                               "excess_bp_13f_20pct": tot20 / total_13f * 1e4, "excess_usd_build": totb,
                               "excess_bp_13f_build": totb / total_13f * 1e4})

    # ---------------------------------------------------------------- v0.2：σ_E 未定义的区间；IVc 是否等于 IVa
    win_rows = []
    for tk in sc.TICKERS:
        term, info, ies = ctx[tk]["term"], ctx[tk]["info"], ctx[tk]["ies"]
        react = pd.Timestamp(info["react_next"])
        days = pd.bdate_range(sc.ASOF + pd.offsets.BDay(1), react - pd.offsets.BDay(1))
        undef = [dd for dd in days if term[(term.expiry < react) & ((term.expiry - dd).dt.days >= sc.IV_PRE_MIN_DTE)].empty]
        post = ies["post_expiry"] if ies else pd.NaT
        win_rows.append({"ticker": tk, "reaction_day": str(react.date()), "next_earnings": str(info["next_earn"].date()),
                         "last_pre_expiry": str(ies["pre_expiry"].date()) if ies else "",
                         "undefined_from": str(undef[0].date()) if undef else "", "undefined_to": str(undef[-1].date()) if undef else "",
                         "n_undefined_bdays": len(undef), "post_expiry": str(pd.Timestamp(post).date()) if ies else "",
                         "ivc_equals_iva_1120": bool(ies and pd.Timestamp(post) == pd.Timestamp("2026-11-20")),
                         "atm_pre_expiry": float(ies["pre_iv"]) if ies else float("nan"),
                         "atm_post_expiry": float(ies["post_iv"]) if ies else float("nan")})

    # ---------------------------------------------------------------- v0.2：执行时点（美东 → 新加坡）
    sched_rows = []
    for ev_name, et in ET_EVENTS:
        h, mnt = map(int, et.split(":"))
        rec = {"event": ev_name, "et": et}
        for lab, off in SGT_OFFSETS.items():
            hh = (h + off) % 24
            rec[f"sgt {lab}"] = f"{hh:02d}:{mnt:02d}"
            rec[f"sgt_next_day {lab}"] = bool(h + off >= 24)
        sched_rows.append(rec)

    # ---------------------------------------------------------------- v0.2：派生数字（键值表）
    extras = []

    def X(key, value, note):
        extras.append({"key": key, "value": float(value), "note": note})

    T1120 = float(ctx["INTC"]["df"].set_index("contract").loc["11-20 K140"].T_years)
    rH12, rH2 = reversion_avg_ratio(T1120, sc.H_BASE), reversion_avg_ratio(T1120, sc.H_BELIEF)
    X("avg_ratio_H12", rH12, "11-20 到期内指数回归平均速度 / 初始速度，H = 12 个月")
    X("avg_ratio_H2", rH2, "同上，H = 2 个月")
    for tk in sc.TICKERS:
        info = ctx[tk]["info"]
        X(f"mu2_minus_r.{tk}", info["mus"]["s2"] - info["r"], "μ(2) − r（年化）")
        X(f"mu2_avg.{tk}", info["mus"]["s1"] - sc.reversion_drift(sc.G_BASE, sc.H_BASE) * rH12, "按 11-20 期内平均速度算的 μ(2)")
        X(f"mu3_avg.{tk}", info["mus"]["s1"] - sc.reversion_drift(sc.G_BASE, sc.H_BELIEF) * rH2, "按 11-20 期内平均速度算的 μ(3)")
        X(f"tick_hi.{tk}", ctx[tk]["ticks"]["hi"], "链上报价推断的最小报价单位（3 美元及以上）")
        X(f"tick_lo.{tk}", ctx[tk]["ticks"]["lo"], "链上报价推断的最小报价单位（3 美元以下）")
    o290 = ctx["NBIS"]["df"].set_index("contract").loc["11-20 K290"]
    X("margin_avg.IVc.NBIS.K290", o290.mu_star_IVc - (ctx["NBIS"]["info"]["mus"]["s1"] - sc.reversion_drift(sc.G_BASE, sc.H_BASE) * rH12),
      "NBIS 11-20 K290 在 IVc 下 μ* 减平均速度 μ(2)")
    X("mu2_avg_minus_mu2", (ctx["NBIS"]["info"]["mus"]["s1"] - sc.reversion_drift(sc.G_BASE, sc.H_BASE) * rH12)
      - ctx["NBIS"]["info"]["mus"]["s2"], "平均速度 μ(2) 与初始速度 μ(2) 之差（四只相同）")
    sdf = pd.DataFrame(stop_rows)
    for tk, c in [("NBIS", "11-20 K380"), ("INTC", "11-20 K140")]:
        q = sdf[(sdf.ticker == tk) & (sdf.contract == c) & (sdf.cycles == 6)]
        p_null = float(q[q.null_world].p_hit_L20.iloc[0])
        p_mom = float(q[q.world == "动量情景(4)"].p_hit_L20.iloc[0])
        X(f"st2_lr.{tk}.{c.split()[-1]}", p_mom / p_null, "ST-2（L = 20%，6 个周期）触发概率：动量情景 / 模型成立")
    X("stop_L_pct_position", ST2_L * COVER_BASE, "ST-2：累计落后被覆盖市值的 L，折合该只持仓的比例（L × 20%）")
    X("dte_1120_from_0928", (pd.Timestamp("2026-11-20") - pd.Timestamp("2026-09-28")).days, "11-20 到期距最早执行日 09-28 的日历日")
    X("corr_min", float(corr.values[iu].min()), f"四只日对数收益相关系数最小值（最近 {CORR_DAYS} 个交易日，剔除财报反应日，两两重叠样本）")
    X("corr_max", float(corr.values[iu].max()), "同上，最大值")
    vd = vol_check_detail(px, ed)
    for tk, g in vd.groupby("ticker"):
        sub = g[g.sigma_p - g.iv_atm >= sc.VOL_CHECK_GAP]
        eb = sub.iv_atm - sub.realized
        ref = vck.loc[tk, "bias_iv"]
        if abs(eb.mean() - ref) > 5e-6:          # CSV 按 6 位有效数字写出
            raise SystemExit(f"vol_check_detail 与 screen_vol_forecast_check.csv 不一致：{tk} {eb.mean()} vs {ref}")
        nn = nonoverlap_count(sub)
        X(f"vc.n_nonovl.{tk}", nn, "条件样本中互不重叠的窗口数（贪心）")
        X(f"vc.err_sd.{tk}", float(eb.std(ddof=1)), "条件样本 IV 预测误差的标准差")
        X(f"vc.se_eff.{tk}", float(eb.std(ddof=1) / math.sqrt(nn)), "偏差修正的标准误（按不重叠窗口数）")

    # ---------------------------------------------------------------- 输出
    OUT.mkdir(parents=True, exist_ok=True)
    calib_rows = calib.to_dict("records")
    pd.DataFrame(joint_rows).to_csv(OUT / "strat_joint_stress.csv", index=False, float_format="%.6g")
    pd.DataFrame(disc_rows).to_csv(OUT / "strat_vol_discrim.csv", index=False, float_format="%.6g")
    pd.DataFrame(win_rows).to_csv(OUT / "strat_sigE_windows.csv", index=False, float_format="%.6g")
    pd.DataFrame(sched_rows).to_csv(OUT / "strat_exec_schedule.csv", index=False)
    pd.DataFrame(extras).to_csv(OUT / "strat_doc_extras.csv", index=False, float_format="%.6g")
    contracts.to_csv(OUT / "strat_contracts.csv", index=False, float_format="%.6g")
    picks.to_csv(OUT / "strat_picks.csv", index=False, float_format="%.6g")
    pd.DataFrame(grid_rows).to_csv(OUT / "strat_g_grid.csv", index=False, float_format="%.6g")
    pd.DataFrame(dist_rows).to_csv(OUT / "strat_cycle_dist.csv", index=False, float_format="%.6g")
    pd.DataFrame(stop_rows).to_csv(OUT / "strat_stop_sim.csv", index=False, float_format="%.6g")
    pd.DataFrame(stress_rows).to_csv(OUT / "strat_stress.csv", index=False, float_format="%.6g")
    pd.DataFrame(bound_rows).to_csv(OUT / "strat_gate_bounds.csv", index=False, float_format="%.6g")
    pd.DataFrame(calib_rows).to_csv(OUT / "strat_calib_power.csv", index=False, float_format="%.6g")
    pd.DataFrame(mon_rows).to_csv(OUT / "strat_monitor_power.csv", index=False, float_format="%.6g")
    files_in = [DATA / "prices_close.csv", DATA / "earnings_dates.csv", DATA / "aux" / "dtb3_daily.csv",
                DATA / "portfolio_weights.csv", DATA / "himension_13f_2026Q2_full.csv"] + \
               [DATA / "options" / "chains" / f"{t}_{sc.CHAIN_TAG}.parquet" for t in sc.TICKERS] + \
               [OPT / f"candidates_{t}.csv" for t in sc.TICKERS] + [OPT / "selection.csv"] + \
               [OPT / "screen_vol_forecast_check.csv", DATA / "options" / "premium_panel_dolthub.csv"]
    manifest = {"script": str(Path(__file__).resolve().relative_to(ROOT)), "script_sha256": sc.sha256(Path(__file__)),
                "select_calls_sha256": sc.sha256(HERE / "select_calls.py"),
                "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "seed": SEED, "seed_v02": SEED_V02, "seed_v03": SEED_V03, "n_mc": N_MC, "n_seq": N_SEQ, "total_13f_value": total_13f,
                "inputs": {str(p.relative_to(ROOT)): sc.sha256(p) for p in files_in},
                "outputs": sorted(p.name for p in OUT.glob("strat_*.csv"))}
    (OUT / "strat_run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)
    print(picks.to_string())


if __name__ == "__main__":
    main()
