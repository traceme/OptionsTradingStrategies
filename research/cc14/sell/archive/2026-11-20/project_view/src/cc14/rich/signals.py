"""cc14-rich 规格 §1–§3：候选合约、"贵"的度量（T1–T4）与事前信号 G1–G11（时点一致）。

规格：research/cc14/rich/SPEC.md v0.2（下文 §号均指该文件）。本模块不读写结果文件，只提供函数，
历史面板（panel.py）与当期应用（§5）共用同一套函数。只读复用 cc14 的 common、vol、jumps、core 与
backtest/panel.py（expiry_inputs、raw_dividends、parity_spot、read_chain、split_events）。

一、候选（§2）
  call；7 ≤ DTE ≤ 52（日历日）；0 ≤ K/S_t − 1 ≤ 40%；bid ≥ 0.05；ask > bid；(a − b)/m ≤ 50%；
  vega_S ≥ 0.0001（不足的剔除并计数）。另存标准月度（第三个周五；该周五休市时为周四）/周度标记。
  σ_K = 链上 IV（0.01–5 之间视为有效），否则由 mid 反解（Black，远期 = (S − PV(股息)) e^{rT}）。
  vega_S、delta、反解都用"扣除股息现值"的 BS（无股息时即规格的 BS；见 panel 的偏离说明）。

二、度量（§1），全部每股美元，S 为未复权收盘
  T1(p) = p·e^{rT} − f − (S_e − K)^+ + Σ_k Δ_k (S_{k+1} − S_k e^{rΔt_k}) e^{r(T_e − t_{k+1})}
          + Σ_ex Δ_{ex−1} D e^{r(T_e − t_ex)}，Δ_k = BS delta(S_k, K, 剩余年期, σ_K, r)，k = t … e 前一交易日收盘。
  T2 = σ_K ÷ (t, e] 实现波动（adj_close 日对数收益，含财报日，RMS，×√252）。
  T3 = (CC 财富 − LMT 财富)/S_t（与 research/strategy/T_trim_execution.md 同口径：CC 按 bid 卖 call、到期收盘 ≥ K
       按 K 卖出；LMT 在 t+1…e 首个 high ≥ K 日按 max(K, 开盘) 成交；两者持股期间收除息 D；现金按 r 计到 e；
       T 研究不计期权费用，这里同样不计）。
  T4 = b/S_t × 365/DTE。

三、信号（§3），只用 t 及以前的数据
  G1 平值 IV30（vol.atm_term + 总方差插值，与 vol.chain_iv30 同法）；G1_ex 剔除下一次财报事件方差的 IV30
  G3 = G1_ex ÷ σ_P（vol 选定方法 F5，h = 21，date ≤ t 最近一行）；G3_inc = G1 ÷ σ_P（含事件版本）
  G4 = (m·e^{rT} − C(r)) / (vega_S·S_t)：模型 A（core.Pricer，σ_P 与跳空 J 取 backtest.panel.expiry_inputs）
  G5 = 最近到期（DTE ≥ 7）平值 IV − 最远到期平值 IV（链上 3–150 天的到期）
  G6 = 同一到期 K/S_t = 1.10 处 call 的 IV ÷ 该到期平值 IV（Black，远期取 atm_term 的逐到期远期）
  G7 三态（跨 / 不跨 / 不确定）、事件波动 σ_E（期限结构分离）÷ 跳空尺度 s、距下一次财报的交易日数
     G7_state 用数据文件里的实际公布日（历史事件都已公布，只有当期才有"不确定"）；G7_state_asof 是时点一致版：
     公布日距 t 超过 L 个日历日的事件在 t 时视为估计日，点估计 = 去年同季公布日 + 364 天（不足一年历史时 = 最近一次
     + 91 天，与 earnings_dates.csv 的当期估计法相同），区间 = 点估计 ± W。L 由当期快照现场推出（earn_lead_info）。
     G1_ex、G7_evratio（vol.iv30_ex_event）与 G4 的 cross_J、n_ex（jumps.cross_info）仍用实际公布日。
  G8 过去 5、21 个交易日收益（adj_close）、距 252 日高点的回撤；上市不足 252 个交易日置空
  G9 RV5 ÷ RV63（剔除财报窗 d、d+1 的扩散收益，RMS）；上市不足 252 个交易日置空
  G10 SPY 30 天 IV（cboe_indices_iv_daily.csv 中 ticker = SPY，即 VIX），date ≤ t 最近一行
  G11 DTE、K/S_t − 1、delta、月度/周度（原值）

四、名字内分位（§3，R4）
  参照集 = 该名字在 (t − 730 天, t) 内的全部合格链文件日（两端都不含）；至少 120 个不同的日子有有效值、
  且最早与最晚参照日相距 ≥ 365 天，否则 NaN。分位 = (严格小于的个数 + ½ 相等的个数)/参照值个数。
  合约层的 G4、到期层的 G6 以参照日内全部合约（到期）的值为参照值，观测数仍按日子计。
"""
from __future__ import annotations

import math
import re
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtr

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps, vol  # noqa: E402
from cc14.backtest import panel as bp  # noqa: E402

# ------------------------------------------------------------------ 常量（§1–§3）
FEE = common.FEE
DTE_MIN, DTE_MAX = 7, 52
OTM_MIN, OTM_MAX = 0.0, 0.40
MIN_BID = 0.05
MAX_SPREAD = 0.50
VEGA_S_MIN = 1e-4
IV_VALID = (0.01, 5.0)
OTM_BINS = ((0.00, 0.05, "[0,5%)"), (0.05, 0.10, "[5,10%)"), (0.10, 0.15, "[10,15%)"),
            (0.15, 0.25, "[15,25%)"), (0.25, 0.40, "[25,40%]"))
DTE_BINS = ((7, 20, "7–20"), (21, 35, "21–35"), (36, 52, "36–52"))
REF_WINDOW_DAYS = 730
REF_MIN_OBS = 120
REF_MIN_SPAN_DAYS = 365
SKEW_X = 0.10
SKEW_BRACKET = (0.05, 0.15)        # 插值两侧行权价须落在 K/S − 1 ∈ [5%, 15%]
SKEW_NEAR = 0.025                  # 只有一侧时，最近行权价须在 1.10 ± 2.5%
TERM_MIN_DTE = 7
SIGMA_P_H = 21
LISTING_MIN_ROWS = 252             # G8、G9：上市（first_valid）后不足 252 个交易日置空
RET_WINDOWS = (5, 21)
DD_WINDOW = 252
RV_SHORT, RV_LONG = 5, 63
SPY_IV_FILE = common.DATA / "options" / "iv_history" / "cboe_indices_iv_daily.csv"
EPS = 1e-12

EARN_CROSS, EARN_NONE, EARN_UNCERTAIN = "跨", "不跨", "不确定"
EARN_LEAD_FALLBACK = 28            # 当期快照推不出 L 时的公布提前量（日历日）
SAME_Q_DAYS, SAME_Q_TOL = 364, 45  # 时点一致估计：去年同季 = 公布日 − 364 天 ± 45 天内最近的一次
RECENT_Q_DAYS = 91                 # 没有去年同季时：最近一次 + 91 天
EVENTS_BUILD_RUN = common.DATA / "cc14" / "raw" / "events" / "_run_build_events.json"

# 名字内分位的信号：列名 → 层级（day / contract / expiry）
PCT_SIGNALS = {
    "G1": "day", "G3": "day", "G3_inc": "day", "G5": "day", "G8_ret5": "day", "G8_ret21": "day",
    "G8_dd252": "day", "G9": "day", "G10": "day", "G4": "contract", "G6": "expiry",
}


# ================================================================== 基础
def otm_bin(m) -> np.ndarray:
    m = np.asarray(m, float)
    out = np.full(m.shape, "", dtype=object)
    for i, (lo, hi, lab) in enumerate(OTM_BINS):
        last = i == len(OTM_BINS) - 1
        sel = (m >= lo - 1e-12) & ((m <= hi + 1e-12) if last else (m < hi - 1e-12))
        out[sel & (out == "")] = lab
    return out


def dte_bin(d) -> np.ndarray:
    d = np.asarray(d, float)
    out = np.full(d.shape, "", dtype=object)
    for lo, hi, lab in DTE_BINS:
        out[(d >= lo) & (d <= hi)] = lab
    return out


def third_friday(y: int, m: int) -> pd.Timestamp:
    d = pd.Timestamp(year=y, month=m, day=1)
    return d + pd.Timedelta(days=(4 - d.weekday()) % 7 + 14)


def is_monthly(expiry) -> bool:
    """标准月度到期：当月第三个周五；该周五休市时到期挪到周四，也算月度。"""
    e = pd.Timestamp(expiry).normalize()
    tf = third_friday(e.year, e.month)
    if e == tf:
        return True
    if e == tf - pd.Timedelta(days=1):
        s = common.sessions()
        return tf not in s
    return False


@lru_cache(maxsize=None)
def price_table(ticker: str) -> pd.DataFrame:
    """单名日表（first_valid 起）：close_raw、open_raw、high_raw（= open/high × close_raw/close）、adj_close、close。"""
    p = common._prices_long()
    g = p[p.ticker == ticker].set_index("date").sort_index()
    g = g[g.index >= common.first_valid(ticker)]
    ratio = g.close_raw / g.close
    return pd.DataFrame({"close_raw": g.close_raw, "open_raw": g.open * ratio, "high_raw": g.high * ratio,
                         "adj_close": g.adj_close, "close": g.close})


@lru_cache(maxsize=None)
def spy_iv_series() -> pd.Series:
    d = pd.read_csv(SPY_IV_FILE, parse_dates=["date"])
    d = d[d.ticker == "SPY"].set_index("date")["iv30"].astype(float).dropna().sort_index()
    return d[~d.index.duplicated(keep="last")]


def raw_divs(ticker: str, t, e) -> tuple[np.ndarray, np.ndarray]:
    """(t, e] 内除息日与实际金额（按 t 日 close_raw/close 还原，backtest.panel.raw_dividends 同法）。"""
    d = bp.raw_dividends(ticker, t, e)
    if d.empty:
        return np.array([], dtype="datetime64[ns]"), np.array([], float)
    return d.ex_date.values.astype("datetime64[ns]"), d.amount_raw.values.astype(float)


def pv_divs(ex_dates, amounts, t, r: float, T_end_days=None) -> float:
    if len(amounts) == 0:
        return 0.0
    tau = (pd.DatetimeIndex(ex_dates) - pd.Timestamp(t)).days.values / 365.0
    ok = tau > 0
    if T_end_days is not None:
        ok &= tau <= T_end_days / 365.0 + EPS
    return float(np.sum(np.asarray(amounts)[ok] * np.exp(-r * tau[ok])))


# ================================================================== BS（扣股息现值）
def bs_d1(Sx, K, T, r, sig):
    Sx, K, T, sig = [np.asarray(a, float) for a in (Sx, K, T, sig)]
    sd = sig * np.sqrt(np.maximum(T, 1e-12))
    with np.errstate(divide="ignore", invalid="ignore"):
        return (np.log(Sx / K) + (r + 0.5 * sig * sig) * T) / sd


def bs_call(Sx, K, T, r, sig):
    d1 = bs_d1(Sx, K, T, r, sig)
    d2 = d1 - np.asarray(sig) * np.sqrt(np.asarray(T, float))
    return np.asarray(Sx) * ndtr(d1) - np.asarray(K) * np.exp(-r * np.asarray(T)) * ndtr(d2)


def bs_delta(Sx, K, T, r, sig):
    return ndtr(bs_d1(Sx, K, T, r, sig))


def bs_vega(Sx, K, T, r, sig):
    """∂C/∂σ（每 1.00 波动），扣股息现值的 BS。"""
    d1 = bs_d1(Sx, K, T, r, sig)
    return np.asarray(Sx) * np.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) * np.sqrt(np.asarray(T, float))


def bs_implied_vol(price, Sx, K, T, r):
    """BS 隐含波动（扣股息现值 = Black 远期 Sx·e^{rT}），core.black_implied_vol 求解。"""
    Sx, T = np.asarray(Sx, float), np.asarray(T, float)
    return core.black_implied_vol(price, Sx * np.exp(r * T), K, T, r)


# ================================================================== §2 候选
def candidates(chain: pd.DataFrame, t, S: float, r: float, ticker: str | None = None,
               dte_range=(DTE_MIN, DTE_MAX), div_fn=None) -> tuple[pd.DataFrame, dict]:
    """§2 候选与漏斗计数。chain 需含 expiry、strike、option_type、bid、ask（implied_volatility 可缺）。
    div_fn(e) → (ex_dates, amounts)：(t, e] 内实际股息；缺省用 raw_divs(ticker, t, e)。"""
    t = pd.Timestamp(t)
    c = chain.copy()
    c["expiry"] = pd.to_datetime(c["expiry"])
    c["option_type"] = c["option_type"].astype(str).str.upper().str[0]
    c = c[c.option_type.eq("C")]
    fun = {"n_calls": len(c)}
    c["dte"] = (c.expiry - t).dt.days
    c = c[(c.dte >= dte_range[0]) & (c.dte <= dte_range[1])]
    fun["n_dte"] = len(c)
    m = c.strike / S - 1.0
    c = c[(m >= OTM_MIN - 1e-9) & (m <= OTM_MAX + 1e-9)]
    fun["n_otm"] = len(c)
    c = c[c.bid >= MIN_BID]
    fun["n_bid"] = len(c)
    c = c[np.isfinite(c.ask) & (c.ask > c.bid)]
    fun["n_ask"] = len(c)
    c = c.assign(mid=0.5 * (c.bid + c.ask))
    c["spread"] = (c.ask - c.bid) / c.mid
    c = c[c.spread <= MAX_SPREAD + 1e-12]
    fun["n_spread"] = len(c)
    c = c.sort_values(["expiry", "strike"]).drop_duplicates(["expiry", "strike"], keep="first").reset_index(drop=True)
    fun["n_dedup"] = len(c)
    if c.empty:
        fun.update(n_no_iv=0, n_vega_drop=0, n_cand=0)
        return c, fun
    if div_fn is None:
        div_fn = (lambda e: raw_divs(ticker, t, e)) if ticker else (lambda e: (np.array([]), np.array([])))
    pv = {}
    for e in c.expiry.unique():
        exd, amt = div_fn(pd.Timestamp(e))
        pv[pd.Timestamp(e)] = pv_divs(exd, amt, t, r, (pd.Timestamp(e) - t).days)
    c["T"] = c.dte / 365.0
    c["div_pv"] = [pv[pd.Timestamp(e)] for e in c.expiry]
    Sx = S - c.div_pv.values
    K = c.strike.values.astype(float)
    T = c["T"].values
    iv_ch = pd.to_numeric(c["implied_volatility"], errors="coerce").values if "implied_volatility" in c else np.full(len(c), np.nan)
    ok_ch = np.isfinite(iv_ch) & (iv_ch >= IV_VALID[0]) & (iv_ch <= IV_VALID[1])
    iv_mid = bs_implied_vol(c.mid.values, Sx, K, T, r)
    c["iv_chain"] = iv_ch
    c["iv_mid"] = iv_mid
    c["sigma_K"] = np.where(ok_ch, iv_ch, iv_mid)
    c["sigma_src"] = np.where(ok_ch, "chain", np.where(np.isfinite(iv_mid), "mid", ""))
    bad = ~(np.isfinite(c.sigma_K.values) & (c.sigma_K.values > 0))
    fun["n_no_iv"] = int(bad.sum())
    c = c[~bad].reset_index(drop=True)
    Sx = S - c.div_pv.values
    K, T, sg = c.strike.values.astype(float), c["T"].values, c.sigma_K.values
    c["vega_S"] = bs_vega(Sx, K, T, r, sg) * 0.01 / S
    low = c.vega_S.values < VEGA_S_MIN
    fun["n_vega_drop"] = int(low.sum())
    c = c[~low].reset_index(drop=True)
    Sx = S - c.div_pv.values
    K, T, sg = c.strike.values.astype(float), c["T"].values, c.sigma_K.values
    c["delta_bs"] = bs_delta(Sx, K, T, r, sg)
    c["moneyness"] = c.strike / S - 1.0
    c["prem_S_mid"] = (c.mid - FEE) / S
    c["prem_S_bid"] = (c.bid - FEE) / S
    c["T4"] = c.bid / S * 365.0 / c.dte
    c["monthly"] = [is_monthly(e) for e in c.expiry]
    c["otm_bin"] = otm_bin(c.moneyness.values)
    c["dte_bin"] = dte_bin(c.dte.values)
    fun["n_cand"] = len(c)
    return c, fun


# ================================================================== §1 T1、T3（单一到期、同一路径，向量化到行权价）
def hedge_pnl(closes, times, tau_exp, K, sigma, r: float, div_idx=(), div_amt=()) -> np.ndarray:
    """对冲腿终值 H（每股美元，计到 e）。
    closes: (L+1,) 收盘 S_0 = S_t … S_L = S_e；times: (L+1,) 距 t 的年；tau_exp: (L,) 第 k 个收盘距到期的年；
    K、sigma: (n,)；div_idx: 除息日在路径中的下标 j（1…L），div_amt 实际金额。
    Δ_k = BS delta(S_k − PV_k(剩余股息), K, τ_k, σ, r)；
    H = Σ_k Δ_k (S_{k+1} − S_k e^{rΔt_k}) e^{r(T_e − t_{k+1})} + Σ_j Δ_{j−1} D_j e^{r(T_e − t_j)}。"""
    closes = np.asarray(closes, float)
    times = np.asarray(times, float)
    tau = np.maximum(np.asarray(tau_exp, float), 1e-8)
    K = np.atleast_1d(np.asarray(K, float))
    sigma = np.broadcast_to(np.atleast_1d(np.asarray(sigma, float)), K.shape)
    L = len(closes) - 1
    Te = times[L]
    div_idx = np.asarray(div_idx, int)
    div_amt = np.asarray(div_amt, float)
    Sx = closes[:L].copy()
    for j, D in zip(div_idx, div_amt):
        ks = np.arange(L) < j                          # 该股息仍在前方
        Sx[ks] -= D * np.exp(-r * (times[j] - times[:L][ks]))
    delta = bs_delta(Sx[None, :], K[:, None], tau[None, :], r, sigma[:, None])   # (n, L)
    dt = np.diff(times)
    step = (closes[1:] - closes[:L] * np.exp(r * dt)) * np.exp(r * (Te - times[1:]))
    H = delta @ step
    for j, D in zip(div_idx, div_amt):
        H = H + delta[:, j - 1] * D * math.exp(r * (Te - times[j]))
    return H


def t1_value(p, payoff, H, r: float, T_e: float, fee: float = FEE):
    """T1(p) = p·e^{rT_e} − f − payoff + H（每股美元）。"""
    return np.asarray(p, float) * math.exp(r * T_e) - fee - np.asarray(payoff, float) + np.asarray(H, float)


def t3_trim(S_t: float, K, bid, opens, highs, closes, times, r: float, div_idx=(), div_amt=(), growth=None) -> dict:
    """T3 = (CC − LMT)/S_t，T_trim_execution.md 同口径（见模块说明）。路径下标 0 = t … L = e。
    growth：(L+1,) 现金自 t 起的增长因子，缺省 e^{r·times}（本研究口径）；T 研究用 ^IRX act/360 逐日复利，
    单元测试传入它的因子以核对两者定义相同。
    返回 T3、CC、LMT 财富（/S_t）、cc_assigned、lmt_filled、lmt_fill_idx、lmt_fill_px、state（a 一路上涨 / b 触及后回落 / c 都未成交）。"""
    K = np.atleast_1d(np.asarray(K, float))
    bid = np.broadcast_to(np.atleast_1d(np.asarray(bid, float)), K.shape)
    opens, highs, closes, times = [np.asarray(a, float) for a in (opens, highs, closes, times)]
    L = len(closes) - 1
    G = np.exp(r * times) if growth is None else np.asarray(growth, float)
    hit = highs[None, 1:] >= K[:, None]
    filled = hit.any(axis=1)
    j = np.where(filled, hit.argmax(axis=1) + 1, -1)
    jj = np.where(filled, j, L)
    fill = np.where(filled, np.maximum(K, opens[jj]), np.nan)
    Se = closes[L]
    assigned = Se >= K
    div_idx = np.asarray(div_idx, int)
    div_amt = np.asarray(div_amt, float)
    fv = div_amt * G[L] / G[div_idx] if len(div_idx) else np.zeros(0)
    div_all = float(fv.sum())
    div_lmt = (fv[None, :] * (div_idx[None, :] <= jj[:, None])).sum(axis=1) if len(div_idx) else np.zeros(K.shape)
    cc = bid * G[L] + np.where(assigned, K, Se) + div_all
    lmt = np.where(filled, fill * G[L] / G[jj] + div_lmt, Se + div_all)
    state = np.where(filled & assigned, "a", np.where(filled, "b", "c"))
    return {"T3": (cc - lmt) / S_t, "W_CC": cc / S_t, "W_LMT": lmt / S_t, "cc_assigned": assigned,
            "lmt_filled": filled, "lmt_fill_idx": j, "lmt_fill_px": fill, "state": state}


def realised_vol(adj_closes) -> float:
    """(t, e] 收盘到收盘对数收益的 RMS × √252（含财报日）。adj_closes 含 t 日。"""
    a = np.asarray(adj_closes, float)
    if len(a) < 2 or not np.isfinite(a).all():
        return float("nan")
    x = np.diff(np.log(a))
    return float(math.sqrt(np.mean(x * x) * 252.0))


def path_for(ticker: str, t, e_session, prices: pd.DataFrame | None = None) -> dict | None:
    """t … e_session 的交易日路径（close_raw、open_raw、high_raw、adj_close、距 t 的年）；缺价返回 None。"""
    pt = price_table(ticker) if prices is None else prices
    t, es = pd.Timestamp(t), pd.Timestamp(e_session)
    s = common.sessions()
    days = s[(s >= t) & (s <= es)]
    if len(days) < 2 or days[0] != t:
        return None
    sub = pt.reindex(days)
    if not np.isfinite(sub[["close_raw", "open_raw", "high_raw", "adj_close"]].values).all():
        return None
    return {"days": days, "close": sub.close_raw.values, "open": sub.open_raw.values, "high": sub.high_raw.values,
            "adj": sub.adj_close.values, "times": (days - t).days.values / 365.0}


def realise_expiry(ticker: str, t, S: float, r: float, expiry, g: pd.DataFrame,
                   prices: pd.DataFrame | None = None) -> pd.DataFrame | None:
    """同一到期的一组候选 g（需 strike、bid、mid、sigma_K）：T1_mid、T1_bid、T2、T3 及状态。路径缺失返回 None。"""
    t, expiry = pd.Timestamp(t), pd.Timestamp(expiry)
    es = bp.last_session_le(expiry)
    P = path_for(ticker, t, es, prices)
    if P is None:
        return None
    days, times = P["days"], P["times"]
    exd, amt = raw_divs(ticker, t, es)
    idx = [int(days.searchsorted(pd.Timestamp(x), side="left")) for x in exd]
    keep = [(i, a) for i, a in zip(idx, amt) if 1 <= i < len(days)]
    div_idx = np.array([i for i, _ in keep], int)
    div_amt = np.array([a for _, a in keep], float)
    tau = (expiry - days[:-1]).days.values / 365.0
    K = g.strike.values.astype(float)
    H = hedge_pnl(P["close"], times, tau, K, g.sigma_K.values.astype(float), r, div_idx, div_amt)
    Se = P["close"][-1]
    payoff = np.maximum(Se - K, 0.0)
    Te = float(times[-1])
    out = pd.DataFrame(index=g.index)
    out["e_session"] = es
    out["S_e"] = Se
    out["T_e"] = Te
    out["hedge_H"] = H
    out["payoff"] = payoff
    out["T1_mid"] = t1_value(g.mid.values, payoff, H, r, Te)
    out["T1_bid"] = t1_value(g.bid.values, payoff, H, r, Te)
    rv = realised_vol(P["adj"])
    out["rv_te"] = rv
    out["T2"] = g.sigma_K.values / rv if rv > 0 else np.nan
    t3 = t3_trim(S, K, g.bid.values, P["open"], P["high"], P["close"], times, r, div_idx, div_amt)
    out["T3"] = t3["T3"]
    out["W_CC"] = t3["W_CC"]
    out["W_LMT"] = t3["W_LMT"]
    out["cc_assigned"] = t3["cc_assigned"]
    out["lmt_filled"] = t3["lmt_filled"]
    out["lmt_fill_date"] = [days[i] if i > 0 else pd.NaT for i in t3["lmt_fill_idx"]]
    out["lmt_fill_px"] = t3["lmt_fill_px"]
    out["trim_state"] = t3["state"]
    out["ret_te"] = P["adj"][-1] / P["adj"][0] - 1.0
    out["div_sum_te"] = float(div_amt.sum())
    return out


# ================================================================== G7 财报三态
_ALT_PAT = re.compile(r"(?:另一估计法\s*B\s*为|yfinance\s*对照)\s*(\d{4}-\d{2}-\d{2})")


def _alt_dates(src: str) -> list:
    return [pd.Timestamp(x) for x in _ALT_PAT.findall(str(src))]


@lru_cache(maxsize=None)
def est_pad_days() -> int:
    """估计日没有给出不同的另一估计时，区间半宽 W = 各估计行里"另一估计 − 点估计"非零差的绝对值中位数（日历日）。
    由 data/cc14/earnings_dates.csv 的 source 文本（"另一估计法 B 为 …""yfinance 对照 …"）现场计算。"""
    e = common.load_earnings()
    est = e[(e.status != "reported") & (~e.confirmed)]
    diffs = [abs((a - r.date).days) for r in est.itertuples() for a in _alt_dates(r.source)]
    diffs = [d for d in diffs if d > 0]
    return int(round(float(np.median(diffs)))) if diffs else 0


@lru_cache(maxsize=None)
def earnings_table(ticker: str) -> pd.DataFrame:
    """每次财报：announce、d（公布日或其后首个交易日）、d1、estimated、区间 [lo, hi]（公布日口径）与对应 d、d1。
    estimated = status ≠ reported 且 confirmed = False。区间 = 点估计与 source 中另一估计的包络；
    包络宽度为 0 时取点估计 ± est_pad_days()。已公布/已确认的事件区间退化为一点。"""
    e = common.load_earnings()
    e = e[e.ticker == ticker].drop_duplicates("date").sort_values("date")
    s = common.sessions()
    W = est_pad_days()
    rows = []

    def dd1(a):
        i = s.searchsorted(pd.Timestamp(a), side="left")
        if i + 1 >= len(s):
            return pd.NaT, pd.NaT
        return s[i], s[i + 1]

    for r in e.itertuples():
        est = (r.status != "reported") and (not bool(r.confirmed))
        lo = hi = r.date
        if est:
            ds = [r.date] + _alt_dates(r.source)
            lo, hi = min(ds), max(ds)
            if lo == hi:
                lo, hi = r.date - pd.Timedelta(days=W), r.date + pd.Timedelta(days=W)
        d, d1 = dd1(r.date)
        dlo, d1lo = dd1(lo)
        dhi, d1hi = dd1(hi)
        if pd.isna(d):
            continue
        # 时点一致估计（历史回放用）：只用本事件之前已公布的日子。当期估计行沿用文件里的点估计与区间。
        prev = e[e.date < r.date]
        if est:
            c, csrc, clo, chi = r.date, "文件估计", lo, hi
        else:
            tgt = r.date - pd.Timedelta(days=SAME_Q_DAYS)
            sq = prev[(prev.date - tgt).abs() <= pd.Timedelta(days=SAME_Q_TOL)]
            if len(sq):
                c = sq.date.iloc[int((sq.date - tgt).abs().values.argmin())] + pd.Timedelta(days=SAME_Q_DAYS)
                csrc = "去年同季+364"
            elif len(prev):
                c, csrc = prev.date.iloc[-1] + pd.Timedelta(days=RECENT_Q_DAYS), "最近一次+91"
            else:
                c, csrc = r.date, "实际日（无先前事件）"
            clo, chi = c - pd.Timedelta(days=W), c + pd.Timedelta(days=W)
        cd_, cd1 = dd1(c)
        _, cd1lo = dd1(clo)
        _, cd1hi = dd1(chi)
        _, rd1lo = dd1(lo if est else r.date - pd.Timedelta(days=W))
        _, rd1hi = dd1(hi if est else r.date + pd.Timedelta(days=W))
        rows.append({"announce": r.date, "d": d, "d1": d1, "status": r.status, "confirmed": bool(r.confirmed),
                     "estimated": est, "lo": lo, "hi": hi, "d_lo": dlo, "d1_lo": d1lo, "d_hi": dhi, "d1_hi": d1hi,
                     "c_announce": c, "c_src": csrc, "c_d": cd_, "c_d1": cd1, "c_d1_lo": cd1lo, "c_d1_hi": cd1hi,
                     "rc_d1_lo": rd1lo, "rc_d1_hi": rd1hi})
    return pd.DataFrame(rows).drop_duplicates("d").reset_index(drop=True)


@lru_cache(maxsize=None)
def earn_lead_info() -> dict:
    """公布提前量 L（日历日）：t 时公布日距 t 超过 L 的事件视为尚未确认（估计日）。
    历史数据没有逐事件的确认日期，L 由当期快照推出：快照日 = 构建 earnings_dates.csv 的运行日
    （data/cc14/raw/events/_run_build_events.json 的 TODAY，缺失时取 common.ASOF）；快照中未公布的事件里，
    已确认的最大提前量 a 与未确认的最小提前量 b；a < b 时取 L = b − 1（能复现快照分类的最大 L），否则取 EARN_LEAD_FALLBACK。"""
    import json
    snap, src = common.ASOF, "common.ASOF"
    try:
        snap = pd.Timestamp(json.loads(EVENTS_BUILD_RUN.read_text(encoding="utf-8"))["parameters"]["TODAY"])
        src = "_run_build_events.json TODAY"
    except Exception:  # noqa: BLE001
        pass
    e = common.load_earnings()
    f = e[(e.status != "reported") & (e.date > snap)].copy()
    f["lead"] = (f.date - snap).dt.days
    conf = f[f.confirmed].lead
    unc = f[~f.confirmed].lead
    a = int(conf.max()) if len(conf) else None
    b = int(unc.min()) if len(unc) else None
    if a is not None and b is not None and a < b - 1:
        L, rule = b - 1, "快照：未确认最小提前量 − 1"
    elif a is None and b is not None and b > 1:
        L, rule = b - 1, "快照：未确认最小提前量 − 1（无已确认事件）"
    else:
        L, rule = EARN_LEAD_FALLBACK, "默认值"
    return {"L": int(L), "rule": rule, "snapshot": str(snap.date()), "snapshot_src": src,
            "max_confirmed_lead": a, "min_unconfirmed_lead": b, "n_confirmed": int(len(conf)), "n_unconfirmed": int(len(unc))}


def earn_lead_days() -> int:
    return earn_lead_info()["L"]


def _asof_view(w: pd.DataFrame, t, lead: int, center: str = "prior") -> pd.DataFrame:
    """t 时可知的财报表：已公布或公布日距 t 不超过 lead 个日历日的事件取实际日；其余为估计日，
    点估计与区间取 c_*（center = "prior"，去年同季 + 364）或实际日 ± W（center = "realised"，敏感性）。
    估计区间整段不晚于 t 而事件尚未发生时（t 时已知"还没公布"），把点估计挪到 t + lead + 1 天、区间 ± W，记 late。"""
    t = pd.Timestamp(t)
    est = w.estimated.values | ((w.announce - t).dt.days.values > lead)
    if center == "prior":
        p, pd_, lo, hi = w.c_d1.values, w.c_d.values, w.c_d1_lo.values, w.c_d1_hi.values
    elif center == "realised":
        p, pd_, lo, hi = w.d1.values, w.d.values, w.rc_d1_lo.values, w.rc_d1_hi.values
    else:
        raise ValueError(center)
    tt = np.datetime64(t)
    late = est & (hi <= tt) & (w.d1.values > tt)
    p, pd_, lo, hi = p.copy(), pd_.copy(), lo.copy(), hi.copy()
    if late.any():
        s = common.sessions()
        W = est_pad_days()
        a = t + pd.Timedelta(days=lead + 1)

        def dd1(x):
            i = s.searchsorted(pd.Timestamp(x), side="left")
            return s[i], s[min(i + 1, len(s) - 1)]
        (ad, ad1), (_, alo), (_, ahi) = dd1(a), dd1(a - pd.Timedelta(days=W)), dd1(a + pd.Timedelta(days=W))
        p[late], pd_[late], lo[late], hi[late] = np.datetime64(ad1), np.datetime64(ad), np.datetime64(alo), np.datetime64(ahi)
    v = pd.DataFrame({"announce": w.announce.values,
                      "d": np.where(est, pd_, w.d.values), "d1": np.where(est, p, w.d1.values),
                      "d1_lo": np.where(est, lo, w.d1.values), "d1_hi": np.where(est, hi, w.d1.values),
                      "estimated": est, "late": late})
    for c in ("d", "d1", "d1_lo", "d1_hi"):
        v[c] = pd.to_datetime(v[c])
    return v


def earnings_state_asof(ticker: str, t, e, table: pd.DataFrame | None = None, lead: int | None = None,
                        center: str = "prior") -> dict:
    """时点一致的 G7 三态：在 _asof_view 上套用 earnings_state 的同一规则。当期（事件都未公布）与 earnings_state 相同。"""
    w = earnings_table(ticker) if table is None else table
    if w is None or w.empty:
        return {"state": EARN_NONE, "n_cross": 0, "any_estimated": False, "late": False}
    v = _asof_view(w, t, earn_lead_days() if lead is None else lead, center)
    out = earnings_state(ticker, t, e, v)
    te, ee = np.datetime64(pd.Timestamp(t)), np.datetime64(pd.Timestamp(e))
    out["late"] = bool((v.late & (v.d1_lo.values <= ee) & (v.d1_hi.values > te)).any())
    return out


def earnings_distance_asof(ticker: str, t, table: pd.DataFrame | None = None, lead: int | None = None) -> dict:
    """时点一致的距下一次财报：下一次（实际 d1 > t）若在 t 时仍是估计日，用去年同季点估计（_asof_view）。"""
    t = pd.Timestamp(t)
    w = earnings_table(ticker) if table is None else table
    out = {"earn_next_d_asof": pd.NaT, "earn_next_est_asof": np.nan, "earn_days_to_asof": np.nan}
    if w is None or w.empty:
        return out
    v = _asof_view(w, t, earn_lead_days() if lead is None else lead, "prior")
    nx = np.flatnonzero(w.d1.values > np.datetime64(t))
    if len(nx):
        r = v.iloc[nx[0]]
        out.update(earn_next_d_asof=r.d, earn_next_est_asof=bool(r.estimated),
                   earn_days_to_asof=common.sessions_between(t, r.d) if r.d > t else 0)
    return out


def earnings_state(ticker: str, t, e, table: pd.DataFrame | None = None) -> dict:
    """(t, e] 的财报三态：跨 = 存在 t < d1 ≤ e；不确定 = 估计日区间两端（及点估计）给出的跨/不跨不一致；
    两者都没有 = 不跨。另给 n_cross（确定跨的次数）与 any_estimated。跨的判定与 jumps.cross_info 相同。"""
    t, e = pd.Timestamp(t), pd.Timestamp(e)
    w = earnings_table(ticker) if table is None else table
    if w is None or w.empty:
        return {"state": EARN_NONE, "n_cross": 0, "any_estimated": False}
    c_pt = (w.d1 > t) & (w.d1 <= e)
    c_lo = (w.d1_lo > t) & (w.d1_lo <= e)
    c_hi = (w.d1_hi > t) & (w.d1_hi <= e)
    # 区间内部：d1 在 [d1_lo, d1_hi]；跨与否只在端点改变，区间覆盖 (t, e] 的边界即不确定
    unsure = w.estimated & ((c_pt != c_lo) | (c_pt != c_hi) | ((w.d1_lo <= t) & (w.d1_hi > t)) |
                            ((w.d1_lo <= e) & (w.d1_hi > e)))
    sure_cross = c_pt & ~unsure
    if sure_cross.any():
        st = EARN_CROSS
    elif unsure.any():
        st = EARN_UNCERTAIN
    else:
        st = EARN_NONE
    return {"state": st, "n_cross": int(sure_cross.sum()), "any_estimated": bool((w.estimated & (c_pt | unsure)).any())}


def earnings_distance(ticker: str, t, table: pd.DataFrame | None = None) -> dict:
    """距下一次财报（d1 > t）的交易日数 = (t, d] 内交易日数（t = d 时为 0）；
    距上一次财报（d1 ≤ t）的交易日数 = (d, t] 内交易日数（t = d1 时为 1）。"""
    t = pd.Timestamp(t)
    w = earnings_table(ticker) if table is None else table
    out = {"earn_next_d": pd.NaT, "earn_next_estimated": np.nan, "earn_days_to": np.nan,
           "earn_prev_d": pd.NaT, "earn_days_since": np.nan}
    if w is None or w.empty:
        return out
    nx = w[w.d1 > t]
    if len(nx):
        r = nx.iloc[0]
        out.update(earn_next_d=r.d, earn_next_estimated=bool(r.estimated),
                   earn_days_to=common.sessions_between(t, r.d) if r.d > t else 0)
    pv = w[w.d1 <= t]
    if len(pv):
        r = pv.iloc[-1]
        out.update(earn_prev_d=r.d, earn_days_since=common.sessions_between(r.d, t))
    return out


# ================================================================== 价格类信号 G8、G9、G10（时点一致）
def g8_price(adj: pd.Series, t, n_listing_rows: int | None = None) -> dict:
    """adj: 该名字 adj_close（first_valid 起）；只用 date ≤ t。上市不足 LISTING_MIN_ROWS 个交易日全部置空。"""
    a = adj[adj.index <= pd.Timestamp(t)].dropna()
    n = len(a) if n_listing_rows is None else n_listing_rows
    out = {"G8_ret5": np.nan, "G8_ret21": np.nan, "G8_dd252": np.nan}
    if n < LISTING_MIN_ROWS or len(a) == 0 or a.index[-1] != pd.Timestamp(t):
        return out
    v = a.values
    for w in RET_WINDOWS:
        if len(v) > w:
            out[f"G8_ret{w}"] = float(v[-1] / v[-1 - w] - 1.0)
    if len(v) >= DD_WINDOW:
        out["G8_dd252"] = float(v[-1] / v[-DD_WINDOW:].max() - 1.0)
    return out


def g9_rv_ratio(diff_ret: pd.Series, t, n_listing_rows: int) -> float:
    """RV5 ÷ RV63：t 及以前最近 5、63 个扩散日收益（common.diffusion_returns，剔除财报窗）的 RMS 之比。"""
    if n_listing_rows < LISTING_MIN_ROWS:
        return float("nan")
    x = diff_ret[diff_ret.index <= pd.Timestamp(t)].dropna().values
    if len(x) < RV_LONG:
        return float("nan")
    a = math.sqrt(np.mean(x[-RV_SHORT:] ** 2))
    b = math.sqrt(np.mean(x[-RV_LONG:] ** 2))
    return float(a / b) if b > 0 else float("nan")


def g10_spy(spy: pd.Series, t) -> float:
    s = spy[spy.index <= pd.Timestamp(t)]
    return float(s.iloc[-1]) if len(s) else float("nan")


@lru_cache(maxsize=None)
def diffusion_returns(ticker: str) -> pd.Series:
    return common.diffusion_returns(ticker)


def listing_rows(ticker: str, t) -> int:
    pt = price_table(ticker)
    return int((pt.index <= pd.Timestamp(t)).sum())


# ================================================================== 链上信号 G1、G3、G5、G6、G7（日层）
def term_structure(chain: pd.DataFrame, ticker: str, t, S: float, r: float) -> pd.DataFrame:
    """vol.atm_term（平价远期、mid 反解、k = 0 插值）；股息用实际金额（t 日 close_raw/close 还原）。"""
    t = pd.Timestamp(t)
    d = bp.raw_dividends(ticker, t, t + pd.Timedelta(days=vol.IV_MAX_DTE))
    divs = pd.DataFrame({"ex_date": d.ex_date, "amount": d.amount_raw}) if len(d) else None
    c = chain.copy()
    c["expiry"] = pd.to_datetime(c["expiry"])
    return vol.atm_term(c, t, r, S, divs)


def expiry_skew(chain: pd.DataFrame, term: pd.DataFrame, S: float, r: float) -> dict:
    """G6：每个到期 K/S = 1.10 处 call 的 IV ÷ 平值 IV。IV 用 Black（远期取 term 的 F）由 mid 反解；
    在 K/S 上线性插值，两侧行权价须在 [1.05, 1.15]；只有一侧时须在 1.10 ± 2.5%。返回 {expiry: (iv110, atm, G6)}。"""
    out = {}
    if term.empty:
        return out
    c = chain.copy()
    c["expiry"] = pd.to_datetime(c["expiry"])
    c = c[c.option_type.astype(str).str.upper().str[0].eq("C") & (c.bid > 0) & (c.ask >= c.bid)]
    for row in term.itertuples():
        g = c[c.expiry == row.expiry]
        if g.empty:
            continue
        kS = g.strike.values / S - 1.0          # 虚值度 K/S − 1
        sel = (kS >= SKEW_BRACKET[0] - 1e-9) & (kS <= SKEW_BRACKET[1] + 1e-9)
        if not sel.any():
            continue
        g = g[sel]
        kS = kS[sel]
        iv = core.black_implied_vol(0.5 * (g.bid.values + g.ask.values), row.F, g.strike.values, row.T, r)
        ok = np.isfinite(iv)
        kS, iv = kS[ok], iv[ok]
        if len(kS) == 0:
            continue
        x = SKEW_X
        lo, hi = kS <= x + 1e-12, kS >= x - 1e-12
        if lo.any() and hi.any():
            i0 = np.flatnonzero(lo)[np.argmax(kS[lo])]
            i1 = np.flatnonzero(hi)[np.argmin(kS[hi])]
            if kS[i1] - kS[i0] < 1e-12:
                v = iv[i0]
            else:
                a = (x - kS[i0]) / (kS[i1] - kS[i0])
                v = (1 - a) * iv[i0] + a * iv[i1]
        else:
            i = int(np.argmin(np.abs(kS - x)))
            if abs(kS[i] - x) > SKEW_NEAR + 1e-12:
                continue
            v = iv[i]
        out[pd.Timestamp(row.expiry)] = (float(v), float(row.atm_iv), float(v / row.atm_iv) if row.atm_iv > 0 else np.nan)
    return out


def sigma_p(ticker: str, t) -> float:
    return vol.sigma_hat(ticker, t, SIGMA_P_H)


def jump_scale(ticker: str, t) -> float:
    try:
        return float(jumps.jump_params(ticker, t).s)
    except Exception:  # noqa: BLE001  2019 年前池内事件不足
        return float("nan")


def day_signals(ticker: str, t, chain: pd.DataFrame, S: float, r: float, *, spy: pd.Series | None = None,
                adj: pd.Series | None = None, diff_ret: pd.Series | None = None, n_listing: int | None = None,
                sig_p: float | None = None) -> tuple[dict, pd.DataFrame, dict]:
    """日层信号（原值）。返回 (dict, 期限结构 term, 到期偏度 {expiry: (iv110, atm, G6)})。
    spy、adj、diff_ret、sig_p 可显式传入（测试用截断数据核对时点一致）。"""
    t = pd.Timestamp(t)
    term = term_structure(chain, ticker, t, S, r)
    if term.empty:
        iv = {"iv30_raw": np.nan, "iv30_ex": np.nan, "sigma_E": np.nan, "iv_case": "no_term", "iv_note": ""}
    else:
        iv = vol.iv30_ex_event(term, common.event_windows(ticker), t)
    sp = sigma_p(ticker, t) if sig_p is None else sig_p
    out = {"G1": iv["iv30_raw"], "G1_ex": iv["iv30_ex"], "sigma_E": iv["sigma_E"], "iv_case": iv["iv_case"],
           "iv_note": iv["iv_note"], "n_term": int(len(term)), "sigma_P21": sp}
    out["G3"] = iv["iv30_ex"] / sp if sp and np.isfinite(sp) and sp > 0 else np.nan
    out["G3_inc"] = iv["iv30_raw"] / sp if sp and np.isfinite(sp) and sp > 0 else np.nan
    tt = term[term.dte >= TERM_MIN_DTE]
    out["G5"] = float(tt.atm_iv.iloc[0] - tt.atm_iv.iloc[-1]) if len(tt) >= 2 else np.nan
    out["G5_dte_near"] = int(tt.dte.iloc[0]) if len(tt) else np.nan
    out["G5_dte_far"] = int(tt.dte.iloc[-1]) if len(tt) else np.nan
    s = jump_scale(ticker, t)
    out["jump_s"] = s
    ev_ok = iv["iv_case"] in ("pre_post", "post_regression") and np.isfinite(iv["sigma_E"])
    out["G7_evratio"] = iv["sigma_E"] / s if ev_ok and np.isfinite(s) and s > 0 else np.nan
    out.update(earnings_distance(ticker, t))
    out.update(earnings_distance_asof(ticker, t))
    nl = listing_rows(ticker, t) if n_listing is None else n_listing
    out["listing_rows"] = nl
    a = price_table(ticker).adj_close if adj is None else adj
    out.update(g8_price(a, t, nl))
    dr = diffusion_returns(ticker) if diff_ret is None else diff_ret
    out["G9"] = g9_rv_ratio(dr, t, nl)
    out["G10"] = g10_spy(spy_iv_series() if spy is None else spy, t)
    skew = expiry_skew(chain, term, S, r)
    return out, term, skew


# ================================================================== 合约层信号 G4、G6、G7、G11
def contract_signals(ticker: str, t, cand: pd.DataFrame, S: float, r: float, skew: dict) -> pd.DataFrame:
    """G4（模型 A 溢价，波动率点）、G6（按到期）、G7 三态、σ_P（G4 所用）等。与 cand 同序。"""
    t = pd.Timestamp(t)
    n = len(cand)
    out = pd.DataFrame(index=cand.index)
    if n == 0:
        return out
    g4 = np.full(n, np.nan)
    C_r = np.full(n, np.nan)
    sP = np.full(n, np.nan)
    cross = np.zeros(n, bool)
    n_ex = np.zeros(n, int)
    N = np.zeros(n, int)
    st = np.empty(n, dtype=object)
    est = np.zeros(n, bool)
    st_a = np.empty(n, dtype=object)
    est_a = np.zeros(n, bool)
    late_a = np.zeros(n, bool)
    st_rc = np.empty(n, dtype=object)
    g6 = np.full(n, np.nan)
    iv110 = np.full(n, np.nan)
    atm_e = np.full(n, np.nan)
    et = earnings_table(ticker)
    for e in cand.expiry.unique():
        e = pd.Timestamp(e)
        ii = np.flatnonzero(cand.expiry.values == np.datetime64(e))
        es = earnings_state(ticker, t, e, et)
        st[ii] = es["state"]
        est[ii] = es["any_estimated"]
        ea = earnings_state_asof(ticker, t, e, et)
        st_a[ii], est_a[ii], late_a[ii] = ea["state"], ea["any_estimated"], ea["late"]
        st_rc[ii] = earnings_state_asof(ticker, t, e, et, center="realised")["state"]
        if e in skew:
            iv110[ii], atm_e[ii], g6[ii] = skew[e]
        try:
            x = bp.expiry_inputs(ticker, t, e)
        except Exception:  # noqa: BLE001  早期无跳空尺度等
            continue
        cross[ii], n_ex[ii], N[ii] = x["cross"], x["n_ex"], x["N"]
        sig = x["sigma_sel"]
        sP[ii] = sig
        if not (np.isfinite(sig) and sig > 0):
            continue
        g = cand.iloc[ii]
        T = g["T"].values
        vf = core.var_factor(N=x["N"], n_ex=x["n_ex"])
        kw = dict(cross=x["cross"] if x["jd"] is not None else None, jumps=x["jd"], jump_scale=x["jump_scale"])
        if x["div_amt"] is not None:
            kw.update(div_amt=x["div_amt"], div_tau=x["div_tau"])
        pr = core.Pricer(S, g.strike.values.astype(float), T, r, sig, vf, **kw)
        C = pr.moments(r)["C"]
        C_r[ii] = C
        g4[ii] = (g.mid.values * np.exp(r * T) - C) / (g.vega_S.values * S)
    out["G4"] = g4
    out["C_modelA_r"] = C_r
    out["sigma_P_G4"] = sP
    out["cross_J"] = cross
    out["n_ex"] = n_ex
    out["N_sess"] = N
    out["G7_state"] = st
    out["G7_cross_eff"] = np.isin(st, [EARN_CROSS, EARN_UNCERTAIN])
    out["G7_estimated"] = est
    out["G7_state_asof"] = st_a
    out["G7_cross_eff_asof"] = np.isin(st_a, [EARN_CROSS, EARN_UNCERTAIN])
    out["G7_estimated_asof"] = est_a
    out["G7_late_asof"] = late_a
    out["G7_state_asof_rc"] = st_rc
    out["G6"] = g6
    out["iv110"] = iv110
    out["atm_iv_e"] = atm_e
    return out


# ================================================================== §3 名字内分位
def pit_percentile(ref_days, ref_vals, query_days, query_vals, window_days: int = REF_WINDOW_DAYS,
                   min_obs: int = REF_MIN_OBS, min_span_days: int = REF_MIN_SPAN_DAYS) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """时点一致分位。参照 = ref_days ∈ (q − window, q) 且值有效的观测（不含 q 当日）；
    观测数 = 其中不同日子的个数，跨度 = 最晚 − 最早参照日（天）。观测数 < min_obs 或跨度 < min_span_days 时 NaN。
    分位 = (#{ref < x} + ½#{ref = x}) / #ref。返回 (pct, n_obs, span) 三个与 query 同长的数组。"""
    rd = pd.DatetimeIndex(ref_days).values.astype("datetime64[D]")
    rv = np.asarray(ref_vals, float)
    ok = np.isfinite(rv)
    rd, rv = rd[ok], rv[ok]
    o = np.argsort(rd, kind="stable")
    rd, rv = rd[o], rv[o]
    new_day = np.r_[True, rd[1:] != rd[:-1]] if len(rd) else np.zeros(0, bool)
    day_rank = np.cumsum(new_day) - 1 if len(rd) else np.zeros(0, int)
    qd = pd.DatetimeIndex(query_days).values.astype("datetime64[D]")
    qv = np.asarray(query_vals, float)
    pct = np.full(len(qd), np.nan)
    nobs = np.zeros(len(qd), int)
    span = np.zeros(len(qd), int)
    for q in np.unique(qd):
        sel = np.flatnonzero(qd == q)
        lo = np.searchsorted(rd, q - np.timedelta64(window_days, "D"), side="right")
        hi = np.searchsorted(rd, q, side="left")
        if hi <= lo:
            continue
        n_days = int(day_rank[hi - 1] - day_rank[lo] + 1)
        sp = int((rd[hi - 1] - rd[lo]).astype(int))
        nobs[sel] = n_days
        span[sel] = sp
        if n_days < min_obs or sp < min_span_days:
            continue
        ref = np.sort(rv[lo:hi])
        x = qv[sel]
        fin = np.isfinite(x)
        a = np.searchsorted(ref, x[fin], side="left")
        b = np.searchsorted(ref, x[fin], side="right")
        p = np.full(len(sel), np.nan)
        p[fin] = (a + 0.5 * (b - a)) / len(ref)
        pct[sel] = p
    return pct, nobs, span


# ================================================================== §3 有本股期权历史（PR3）
OWN_MIN_WEEKS = 52


def own_history_flag(ticker: str, year: int, panel: pd.DataFrame, chainday: pd.DataFrame) -> dict:
    """打分年 Y 的"有本股期权历史"（§3，PR3），三个条件同时满足：
    (a) 周首决策面板中，t < Y-01-01 的不同 ISO 周里至少 52 个有候选；
    (b) 在打分年之前至少 1 年进入 A3 训练：存在 t < (Y−1)-01-01、到期 e ≤ (Y−1) 年前最后一个交易日、
        T1 已实现的候选（即 Y−1 年初重估时已在训练集）；
    (c) Y 年第一个交易日的分位条件：合格链文件日 (t0 − 730 天, t0) 内 G1 有效的日子 ≥ 120 且跨度 ≥ 365 天。
    panel：该名字（或全体）周首候选行（需 ticker、t、week、e_session、T1_mid）；chainday：需 ticker、t、qualifying、G1。"""
    s = common.sessions()
    y0 = pd.Timestamp(year=year, month=1, day=1)
    y1 = pd.Timestamp(year=year - 1, month=1, day=1)
    t0 = s[s.searchsorted(y0, side="left")] if y0 <= s[-1] else y0
    last_before_y1 = s[s.searchsorted(y1, side="left") - 1]
    p = panel[panel.ticker == ticker]
    weeks = int(p[p.t < y0].week.nunique())
    trained = bool(((p.t < y1) & (pd.to_datetime(p.e_session) <= last_before_y1) & p.T1_mid.notna()).any())
    c = chainday[(chainday.ticker == ticker) & chainday.qualifying & np.isfinite(chainday.G1)]
    _, nobs, span = pit_percentile(c.t.values, c.G1.values, [t0], [0.0])
    pct_ok = bool(nobs[0] >= REF_MIN_OBS and span[0] >= REF_MIN_SPAN_DAYS)
    return {"ticker": ticker, "year": year, "weeks_with_cand": weeks, "cond_weeks": weeks >= OWN_MIN_WEEKS,
            "cond_trained_prior_year": trained, "ref_obs_at_year_start": int(nobs[0]),
            "ref_span_days_at_year_start": int(span[0]), "cond_percentile": pct_ok,
            "own_history": bool(weeks >= OWN_MIN_WEEKS and trained and pct_ok)}


# ================================================================== §5 复用：对任意一张链快照计算全部信号与分位
DAY_PCT = [k for k, lvl in PCT_SIGNALS.items() if lvl == "day"]


def score_snapshot(ticker: str, t, chain: pd.DataFrame, S: float | None = None, r: float | None = None,
                   dte_range=(DTE_MIN, DTE_MAX), ref_chainday: pd.DataFrame | None = None,
                   ref_alldays: pd.DataFrame | None = None) -> tuple[dict, pd.DataFrame]:
    """对一张链快照（DoltHub CSV 或 common.CHAIN_PATHS 的 Cboe parquet 格式）计算 §2 候选、日层与合约层信号，
    并以历史参照（data/cc14/rich/chainday.parquet、alldays.parquet 中 t' < t 的行）给出名字内分位。
    S 缺省取 t 日 close_raw；r 缺省 common.rate(t)。dte_range 可放宽到 (25, 70) 供 §5 列出 53–70 天合约（这些合约
    的 G4 等原值照算，是否打分由调用方按 §5 决定）。返回 (日层 dict（含 qc 与分位）, 候选 DataFrame)。"""
    t = pd.Timestamp(t)
    if S is None:
        S = float(price_table(ticker).close_raw.loc[:t].iloc[-1])
    r = common.rate(t) if r is None else r
    ch = chain.copy()
    ch["expiry"] = pd.to_datetime(ch["expiry"])
    ch["option_type"] = ch["option_type"].astype(str).str.upper().str[0]
    for k in ("strike", "bid", "ask"):
        ch[k] = pd.to_numeric(ch[k], errors="coerce")
    Sp, npar = bp.parity_spot(ch, ticker, t, S, r)
    day = {"ticker": ticker, "t": t, "S": S, "r": r, "S_parity": Sp, "n_parity_exp": npar,
           "parity_dev": Sp / S - 1 if np.isfinite(Sp) else np.nan}
    day["qc"] = ("parity_fail" if np.isfinite(Sp) and abs(Sp / S - 1) > bp.PARITY_MAX_DEV
                 else ("ok" if np.isfinite(Sp) else "parity_na"))
    cand, fun = candidates(ch, t, S, r, ticker=ticker, dte_range=dte_range)
    day.update(fun)
    ds, term, skew = day_signals(ticker, t, ch, S, r)
    day.update(ds)
    if len(cand):
        cand = pd.concat([cand, contract_signals(ticker, t, cand, S, r, skew)], axis=1)
    if ref_chainday is not None:
        ref = ref_chainday[(ref_chainday.ticker == ticker) & ref_chainday.qualifying & (ref_chainday.t < t)]
        for k in DAY_PCT:
            p, n, _ = pit_percentile(ref.t.values, ref[k].values.astype(float), [t], [float(day[k])])
            day[f"{k}_pct"], day[f"{k}_nobs"] = p[0], int(n[0])
    if ref_alldays is not None and len(cand):
        ra = ref_alldays[(ref_alldays.ticker == ticker) & (ref_alldays.t < t)]
        p, n, _ = pit_percentile(ra.t.values, ra.G4.values, np.full(len(cand), np.datetime64(t)), cand.G4.values)
        cand["G4_pct"], cand["G4_nobs"] = p, n
        ex = ra.drop_duplicates(["t", "expiry"])
        p, n, _ = pit_percentile(ex.t.values, ex.G6.values, np.full(len(cand), np.datetime64(t)), cand.G6.values)
        cand["G6_pct"], cand["G6_nobs"] = p, n
    return day, cand
