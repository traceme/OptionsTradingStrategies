"""cc14 §8：扩散波动 σ_P 的预测 F1–F7（时点一致），以及当前链的剔除财报 ATM IV30。

规格：research/cc14/MODEL_SPEC.md v0.3 §8（下文 §号均指该文件）；数据加载与财报两日窗用 common.py。

口径
- 样本：2018-01-01 起（财报日文件从 2018 年开始，此前的日收益无法剔除财报日），且不早于 first_valid_date。
- 日收益 r = ln(adj_close) 差分；扩散样本剔除 common.excluded_days（§5 的 d、d+1，WDC 分拆日）。
- 一律用 RMS（不去均值），年化 ×252；所有预测都以"年化方差"存储，σ = √方差。
- 起点 t 的预测只用 t 收盘及以前的数据：
    F1–F4 由截至 t 的最近 n 个扩散观测计算；
    F5–F7 在每月最后一个交易日 m 重估（扩展窗口，训练样本只含目标窗口终点 ≤ m 的行），
    t 日用 m ≤ t 的最近一次估计。
- 目标：y_{t,h} = 252 × (t, t+h] 内扩散日 r² 的均值（h 个交易日，剔除财报日），h ∈ {21, 42}。

方法（§8）
  F1 = [½(RV20 + RV63)]²（RV 为波动，旧口径先平均波动再平方）
  F2 = RV20²；F3 = RV63²
  F4 = EWMA(λ = 0.94) 的日方差 ×252（对各 h 相同）
  F5 = 对数 HAR（名字固定效应，面板）：ln y = a_i + b1·ln v1 + b2·ln v5 + b3·ln v22，
       v = 隔夜² + Garman–Klass（年化），预测 = exp(ŷ)·S_D
       S_D = mean(exp(e))（Duan 1983 smearing），e = 该次重估训练样本（目标窗口终点 ≤ m）的面板残差（v0.3）。
       v0.2 的 exp(ŷ + ½s²) 另存为 F5_lognorm（修订前口径，只作对照）。
       训练行 < 126 的新上市/复牌名字不进面板，其 a_i 用经验贝叶斯收缩（§8 未规定，仿 §5(b)）：
         a_i = w·ā_own + (1 − w)·a_prior，ā_own = 本名训练行残差 ln y − Xb 的均值（≥ 22 行才用，否则 w = 0），
         w = n_eff/(n_eff + k)，n_eff = 本名行数/h（重叠窗口折算为独立窗口），k = s²/τ²（τ² = 自有 FE 的截面方差）；
         a_prior：CBRS/NBIS/TEM/CRWV 取 max(NBIS/CRWV/TEM 中已有自有 FE 者的中位数, 全池中位数)，其余取全池中位数。
       旧规则（直接借全池中位数）的预测另存为 F5_fe_poolmed 作敏感性（同样用 S_D）。
  F6 = GARCH(1,1) 零均值，逐名 MLE（≥ 500 个扩散观测），不足时用同业池合并参数（逐名方差定标）
  F7 = ln y = a + b·ln IV30² + c·ln F1²（面板合并，无固定效应），只用未来 30 日无财报的起点拟合，预测 = exp(ŷ)·S_D；
       当前 ln IV30² 落在拟合样本 1–99 百分位之外时不给值。v0.2 口径另存为 F7_lognorm。

回测接口（时点一致；t 可为任意日期，取 date ≤ t 的最近一行，因此周末、节假日返回前一交易日的值）
  load_forecasts() -> DataFrame
      data/cc14/model/vol_forecasts.parquet（vol_study.py 生成）。一行一个 (ticker, date, h)，
      列 F1–F7、F5_lognorm、F7_lognorm（年化方差）、fit_date（F5–F7 所用重估日，≤ date）等。
  selected_method() -> str
      research/cc14/vol/selection.json 的最佳纯价格方法（当前为 F5；模型 B 的 ξ、§12 R_pool、回测一律用它）。
  xi_sigma_h(h) -> int
      模型 B / 回测的预测期映射：h ≤ 30 → 21，h > 30 → 42。forecast_var、sigma_hat、sigma_series 只接受 21 或 42。
  forecast_var(ticker, t, method, h) -> float
      t 日（含）及以前最近一行的年化方差；method ∈ {F1..F7, F5_lognorm, F7_lognorm}；t 早于首行时为 nan。
  sigma_hat(ticker, t, h, method=None) -> float
      √forecast_var（年化波动）。method=None → selected_method()；method="F1" → 旧口径 ½(RV20 + RV63)。
  sigma_series(ticker, h, method=None) -> Series
      整条日序列（index = date，值 = 年化波动；name = 方法名）。method=None 为所选方法，"F1" 为旧口径。
      序列第 t 行只用 t 及以前的数据，回测取值时仍须按 date ≤ 决策日（例如 .reindex(dates, method="ffill")）。
  pit_sigma_frame(ticker, h) -> DataFrame
      index = date，列 sigma_sel（所选方法）、sigma_F1、method_sel、fit_date；即上面两条序列并排，供回测批量取值。
"""
from __future__ import annotations

import json
import math
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import optimize, signal

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core  # noqa: E402

# ------------------------------------------------------------------ 常量
SAMPLE_START = pd.Timestamp("2018-01-01")
HORIZONS = (21, 42)
PRICE_METHODS = ("F1", "F2", "F3", "F4", "F5", "F6")
ALL_METHODS = PRICE_METHODS + ("F7",)
LOGNORM_VARIANT = {"F5": "F5_lognorm", "F7": "F7_lognorm"}   # v0.2 的 exp(½s²) 修正（v0.3 改为 Duan smearing）
LOGNORM_METHODS = tuple(LOGNORM_VARIANT.values())
EWMA_LAMBDA = 0.94
EWMA_INIT = 20                  # EWMA 用前 20 个观测的均值初始化
GARCH_MIN_OBS = 500             # §8：逐名 GARCH 至少 500 个非财报日
GARCH_POOL_MIN_OBS = 63         # 进入合并 GARCH 的名字至少 63 个观测
GARCH_INIT = 20
F5_FE_MIN_ROWS = 126            # 名字至少 126 个训练行（约半年）才进入面板、估计自有固定效应
F5_FE_OWN_MIN = 22              # 不足 126 行的名字：本名训练行 ≥ 22 时，本名残差均值按经验贝叶斯向先验收缩
F5_ANALOG_SET = ("NBIS", "CRWV", "TEM")            # 仿 §5(b) 的类比组
F5_ANALOG_TARGETS = ("CBRS", "NBIS", "TEM", "CRWV")  # 先验取 max(类比组 FE 中位数, 全池 FE 中位数) 的名字
F5_MIN_ROWS = 500               # 面板训练行不足时不估计
F7_MIN_ROWS = 250
F7_PCT = (1.0, 99.0)
EVENT_LOOKAHEAD_DAYS = 30       # §8 F7：未来 30 个日历日内无财报（d 或 d+1）
TARGET_MIN_FRAC = 0.75          # 目标窗口内扩散日至少占 h 的 75%
OGK_FLOOR = 1e-8                # 日方差下限（避免 ln 0）
IV_PRE_MIN_DTE = 7              # 剔除财报时"财报前到期"至少 7 天（与 select_calls 相同）
IV_MAX_DTE = 150
IV30_DAYS = 30
PAR_BAND = 0.10                 # 平价远期只用 |K/S_ref − 1| < 10% 的行权价（近平值，美式提前行权溢价小）
PAR_MAX_DEV = 0.02              # 平价远期与收盘价远期偏离 > 2% 时弃用平价、改用收盘价远期（同 §13.1 的质检阈值）
S_DEV_WARN = 0.005              # §1：链文件 underlying_price 与未复权收盘相差 > 0.5% 时报警

MODEL_DIR = common.DATA / "cc14" / "model"
FORECAST_CACHE = MODEL_DIR / "vol_forecasts.parquet"
FIT_PARAMS = MODEL_DIR / "vol_fit_params.csv"
SELECTION = common.RESEARCH / "vol" / "selection.json"
IV_DIR = common.DATA / "options" / "iv_history" / "raw" / "dolthub"
IV_DIR_CC14 = common.DATA / "cc14" / "raw" / "dolthub"
IV_CC14_TICKERS = ("FORM", "WDC", "MXL", "ENTG")


# ================================================================== 输入
def load_name(ticker: str, start=SAMPLE_START) -> pd.DataFrame:
    """单名日表（index = 该名字有价格的交易日，≥ max(start, first_valid)）。
    列：r（对数收益，adj_close）、ogk（隔夜² + GK，日方差）、excl（True = 不属扩散样本）。"""
    p = common._prices_long()
    g = p[p.ticker == ticker].set_index("date").sort_index()
    g = g[g.index >= common.first_valid(ticker)]
    r = np.log(g["adj_close"]).diff()
    ov = np.log(g["open"] / g["close"].shift())
    gk = 0.5 * np.log(g["high"] / g["low"]) ** 2 - (2 * math.log(2) - 1) * np.log(g["close"] / g["open"]) ** 2
    ogk = (ov ** 2 + gk.clip(lower=0.0)).clip(lower=OGK_FLOOR)
    df = pd.DataFrame({"r": r, "ogk": ogk})
    df["excl"] = df.index.isin(common.excluded_days(ticker)) | df.r.isna() | df.ogk.isna()
    return df[df.index >= pd.Timestamp(start)]


def event_days(ticker: str) -> pd.DatetimeIndex:
    """全部财报窗日（d、d+1，含未来）与额外剔除日，用于"未来 30 日无财报"判定。"""
    return common.excluded_days(ticker)


def iv_sources() -> dict:
    """可用的 DoltHub IV 历史文件 {ticker: path}。cc14 下载树只有 _COMPLETE.json 存在时才用。"""
    out = {}
    for t in common.POOL:
        f = IV_DIR / f"volatility_history_{t}.csv"
        if f.exists():
            out[t] = f
    if (IV_DIR_CC14 / "_COMPLETE.json").exists():
        for t in IV_CC14_TICKERS:
            f = IV_DIR_CC14 / f"volatility_history_{t}.csv"
            if f.exists() and t not in out:
                out[t] = f
    return out


def load_iv(ticker: str, path=None) -> pd.Series:
    """DoltHub iv_30d（date 已映射到交易日；小数）。"""
    path = path or iv_sources().get(ticker)
    if path is None:
        return pd.Series(dtype=float)
    d = pd.read_csv(path, parse_dates=["date"])
    s = pd.to_numeric(d.set_index("date")["iv_30d"], errors="coerce")
    s = s[(s > 0) & np.isfinite(s)]
    return s[~s.index.duplicated(keep="last")].sort_index()


def load_inputs(tickers=None):
    """(panel, iv, evdays)：{ticker: load_name}、{ticker: IV30 序列}、{ticker: 财报窗日}。"""
    tickers = list(tickers or common.POOL)
    panel = {t: load_name(t) for t in tickers}
    src = iv_sources()
    iv = {t: load_iv(t, src[t]) for t in tickers if t in src}
    evd = {t: event_days(t) for t in tickers}
    return panel, iv, evd


def month_end_fit_dates(dates: pd.DatetimeIndex, start=SAMPLE_START, end=common.ASOF) -> pd.DatetimeIndex:
    """每月最后一个交易日（≤ end）。当月未结束（最后交易日 > end）的不算。"""
    s = common.sessions()
    s = s[(s >= pd.Timestamp(start)) & (s <= pd.Timestamp(dates.max() if len(dates) else end))]
    last = pd.Series(s, index=s).groupby([s.year, s.month]).max()
    cal_all = common.sessions()
    out = []
    for d in last.values:
        d = pd.Timestamp(d)
        month_last = cal_all[(cal_all.year == d.year) & (cal_all.month == d.month)].max()
        if month_last == d and d <= pd.Timestamp(end):
            out.append(d)
    return pd.DatetimeIndex(out)


# ================================================================== F1–F4 与 HAR 特征
def _trail_mean(x: np.ndarray, w: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= w:
        cs = np.concatenate([[0.0], np.cumsum(x)])
        out[w - 1:] = (cs[w:] - cs[:-w]) / w
    return out


def ewma_var(r2: np.ndarray, lam: float = EWMA_LAMBDA, n_init: int = EWMA_INIT) -> np.ndarray:
    """s_k = λ s_{k−1} + (1−λ) r²_k；s_{n_init−1} = 前 n_init 个 r² 的均值；之前为 nan。"""
    out = np.full(len(r2), np.nan)
    if len(r2) < n_init:
        return out
    s0 = float(np.mean(r2[:n_init]))
    out[n_init - 1] = s0
    if len(r2) > n_init:
        out[n_init:] = signal.lfilter([1 - lam], [1, -lam], r2[n_init:], zi=[lam * s0])[0]
    return out


def price_features(nd: pd.DataFrame) -> pd.DataFrame:
    """每个交易日 t 的纯价格特征（只用 t 及以前的扩散观测）。方差均已年化。"""
    d = nd[~nd.excl]
    r2 = d.r.values ** 2
    og = d.ogk.values
    f = pd.DataFrame(index=d.index)
    f["n_diff"] = np.arange(1, len(d) + 1, dtype=float)
    f["rv20"] = 252 * _trail_mean(r2, 20)
    f["rv63"] = 252 * _trail_mean(r2, 63)
    f["F4"] = 252 * ewma_var(r2)
    f["lv1"] = np.log(252 * og)
    f["lv5"] = np.log(252 * _trail_mean(og, 5))
    f["lv22"] = np.log(252 * _trail_mean(og, 22))
    f = f.reindex(nd.index).ffill()
    f["n_diff"] = f["n_diff"].fillna(0.0)
    f["F1"] = (0.5 * (np.sqrt(f.rv20) + np.sqrt(f.rv63))) ** 2
    f["F2"] = f.rv20
    f["F3"] = f.rv63
    return f


def targets(nd: pd.DataFrame, h: int) -> pd.DataFrame:
    """起点 t 的目标：(t, t+h] 内扩散日 r² 均值 ×252；h_eff = 扩散日个数；t_end = 窗口终点。"""
    n = len(nd)
    x = np.where(nd.excl.values, 0.0, np.nan_to_num(nd.r.values) ** 2)
    c = (~nd.excl.values).astype(float)
    csx = np.concatenate([[0.0], np.cumsum(x)])
    csc = np.concatenate([[0.0], np.cumsum(c)])
    j = np.arange(n)
    end = j + h
    ok = end <= n - 1
    ee = np.minimum(end, n - 1)
    s = csx[ee + 1] - csx[j + 1]
    k = csc[ee + 1] - csc[j + 1]
    ok &= k >= TARGET_MIN_FRAC * h
    with np.errstate(divide="ignore", invalid="ignore"):
        y = np.where(ok, 252 * s / k, np.nan)
    t_end = np.where(ok, nd.index.values[ee], np.datetime64("NaT"))
    return pd.DataFrame({"y": y, "h_eff": np.where(ok, k, np.nan), "t_end": pd.to_datetime(t_end)}, index=nd.index)


def no_event_ahead(dates: pd.DatetimeIndex, evdays: pd.DatetimeIndex, days: int = EVENT_LOOKAHEAD_DAYS) -> np.ndarray:
    """(t, t+days] 内没有财报窗日。"""
    ev = np.sort(pd.DatetimeIndex(evdays).values)
    lo = np.searchsorted(ev, dates.values, side="right")
    hi = np.searchsorted(ev, (dates + pd.Timedelta(days=days)).values, side="right")
    return hi == lo


# ================================================================== GARCH(1,1)
def garch_filter(r2: np.ndarray, omega: float, alpha: float, beta: float, s0: float) -> np.ndarray:
    """条件方差 σ²_0 = s0，σ²_k = ω + α r²_{k−1} + β σ²_{k−1}；返回长度 n+1（末项为最后一个观测后的一步预测）。"""
    out = np.empty(len(r2) + 1)
    out[0] = s0
    if len(r2):
        out[1:] = signal.lfilter([1.0], [1.0, -beta], omega + alpha * r2, zi=[beta * s0])[0]
    return out


def _unpack(theta):
    om, phi, a = theta
    return om, a * phi, (1 - a) * phi


def _garch_nll(theta, x, s0):
    om, al, be = _unpack(theta)
    sig = garch_filter(x, om, al, be, s0)[:-1]
    if not np.all(sig > 0):
        return 1e12
    return 0.5 * float(np.sum(np.log(sig[1:]) + x[1:] / sig[1:]))


def garch_fit(r2: np.ndarray, start=None) -> dict:
    """零均值 GARCH(1,1) 的 MLE。参数化 (ω̃, φ = α+β, a = α/φ)，数据先按 mean(r²) 标准化。"""
    scale = float(np.mean(r2))
    x = r2 / scale
    s0 = float(np.mean(x[:GARCH_INIT]))
    x0 = start if start is not None else (0.05, 0.95, 0.1)
    bounds = [(1e-6, 5.0), (0.0, 0.9999), (0.0, 1.0)]
    res = optimize.minimize(_garch_nll, x0, args=(x, s0), method="L-BFGS-B", bounds=bounds)
    if start is not None:     # 热启动失败时从默认点再试一次，取较优
        r2b = optimize.minimize(_garch_nll, (0.05, 0.95, 0.1), args=(x, s0), method="L-BFGS-B", bounds=bounds)
        if r2b.fun < res.fun - 1e-9:
            res = r2b
    om, al, be = _unpack(res.x)
    return {"omega": om * scale, "alpha": al, "beta": be, "theta": tuple(res.x), "nll": float(res.fun),
            "converged": bool(res.success), "n": int(len(r2)), "pooled": False}


def _pooled_nll(theta2, xs, s0s):
    phi, a = theta2
    om = 1.0 - phi
    tot = 0.0
    for x, s0 in zip(xs, s0s):
        tot += _garch_nll((om, phi, a), x, s0)
    return tot


def garch_fit_pooled(r2_list, start=None) -> dict:
    """同业合并：各名字按自身 mean(r²) 标准化（方差定标 ω̃ = 1 − φ），共用 φ、a。"""
    xs = [r2 / np.mean(r2) for r2 in r2_list]
    s0s = [float(np.mean(x[:GARCH_INIT])) for x in xs]
    x0 = start if start is not None else (0.95, 0.1)
    res = optimize.minimize(_pooled_nll, x0, args=(xs, s0s), method="L-BFGS-B", bounds=[(0.0, 0.9999), (0.0, 1.0)])
    phi, a = res.x
    return {"phi": float(phi), "alpha": float(a * phi), "beta": float((1 - a) * phi), "theta": tuple(res.x),
            "n_names": len(xs), "n": int(sum(len(x) for x in xs)), "converged": bool(res.success)}


def garch_h_avg(s1: np.ndarray, omega, alpha, beta, h: int) -> np.ndarray:
    """未来 h 天条件方差的平均：σ̄² + (σ²_1 − σ̄²)(1 − φ^h)/((1 − φ)h)。"""
    phi = alpha + beta
    if phi >= 0.99999:
        return s1
    sbar = omega / (1 - phi)
    return sbar + (s1 - sbar) * (1 - phi ** h) / ((1 - phi) * h)


# ================================================================== F5 固定效应先验
def f5_fe_prior(ticker: str, fe: pd.Series, fe_med: float):
    """训练行 < 126 的名字的 a_i 先验。仿 §5(b)：CBRS/NBIS/TEM/CRWV 取
    max(NBIS/CRWV/TEM 中已有自有 FE 者（不含本名）的中位数, 全池中位数)，其余取全池中位数。
    返回 (先验值, 'analog' | 'pool')。"""
    if ticker in F5_ANALOG_TARGETS:
        an = [float(fe[x]) for x in F5_ANALOG_SET if x != ticker and x in fe.index]
        if an and float(np.median(an)) > fe_med:
            return float(np.median(an)), "analog"
    return float(fe_med), "pool"


# ================================================================== 线性回归与对数偏差修正
def duan_smear(res: np.ndarray) -> float:
    """Duan (1983) smearing 因子 S_D = mean(exp(e))：对数回归预测还原到水平时的偏差修正，不假设残差分布。
    e 只能来自当次重估的训练残差（目标窗口终点 ≤ 重估日），因此时点一致。"""
    e = np.asarray(res, float)
    e = e[np.isfinite(e)]
    return float(np.mean(np.exp(e))) if len(e) else float("nan")


def _ols(X: np.ndarray, y: np.ndarray):
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    return b, y - X @ b


# ================================================================== 主构建
def build_forecasts(panel: dict, iv: dict, evdays: dict, fit_dates=None, horizons=HORIZONS, verbose=False):
    """返回 (fc, params)。
    fc：一行一个 (ticker, date, h)，列 F1–F7（年化方差；F5、F7 用 Duan smearing）、
        F5_lognorm、F7_lognorm（v0.2 的 exp(½s²) 修正，对照）、n_diff、iv30、no_event_30、
        F5_fe_poolmed（旧规则：不足 126 行直接借全池 FE 中位数，敏感性）、f5_fe_borrowed（无自有 FE）、
        f5_fe_w（a_i 中本名数据的权重，自有 FE = 1）、f5_fe_prior（own / pool / analog）、
        f6_pooled、f7_in_range、f7_pct、fit_date。
    params：每次月度重估的系数（method, fit_date, h, ticker, param, value）。"""
    tickers = list(panel)
    all_dates = pd.DatetimeIndex(sorted(set().union(*[set(panel[t].index) for t in tickers])))
    if fit_dates is None:
        fit_dates = month_end_fit_dates(all_dates)
    fit_dates = pd.DatetimeIndex(fit_dates)
    feats = {t: price_features(panel[t]) for t in tickers}
    tg = {h: {t: targets(panel[t], h) for t in tickers} for h in horizons}
    prm = []

    # ---------- 基础表
    base = []
    for t in tickers:
        f = feats[t]
        df = pd.DataFrame({"ticker": t, "date": f.index, "n_diff": f.n_diff.values,
                           "F1": f.F1.values, "F2": f.F2.values, "F3": f.F3.values, "F4": f.F4.values,
                           "lv1": f.lv1.values, "lv5": f.lv5.values, "lv22": f.lv22.values})
        ivs = iv.get(t, pd.Series(dtype=float))
        df["iv30"] = ivs.reindex(f.index).values if len(ivs) else np.nan
        df["no_event_30"] = no_event_ahead(f.index, evdays.get(t, pd.DatetimeIndex([])))
        base.append(df)
    base = pd.concat(base, ignore_index=True)
    base["fi"] = np.searchsorted(fit_dates.values, base.date.values, side="right") - 1
    base["fit_date"] = pd.to_datetime(np.where(base.fi >= 0, fit_dates.values[np.maximum(base.fi, 0)], np.datetime64("NaT")))

    out = []
    for h in horizons:
        B = base.copy()
        B["h"] = h
        T = pd.concat([tg[h][t].assign(ticker=t, date=tg[h][t].index) for t in tickers], ignore_index=True)
        B = B.merge(T[["ticker", "date", "y", "t_end"]], on=["ticker", "date"], how="left")
        B["ly"] = np.log(B.y)

        # ---------- F5：对数 HAR，名字固定效应
        X_cols = ["lv1", "lv5", "lv22"]
        tr = B[np.isfinite(B[X_cols]).all(axis=1) & np.isfinite(B.ly)].sort_values("t_end")
        te = tr.t_end.values
        B["F5"] = np.nan
        B["F5_lognorm"] = np.nan
        B["F5_fe_poolmed"] = np.nan
        B["f5_fe_borrowed"] = False
        B["f5_fe_w"] = np.nan
        B["f5_fe_prior"] = ""
        for fi, m in enumerate(fit_dates):
            n_ok = np.searchsorted(te, np.datetime64(m), side="right")
            sub_all = tr.iloc[:n_ok]
            cnt = sub_all.groupby("ticker").size()
            own = cnt[cnt >= F5_FE_MIN_ROWS].index
            sub = sub_all[sub_all.ticker.isin(own)]
            if len(sub) < F5_MIN_ROWS or len(own) == 0:
                continue
            g = sub.groupby("ticker")
            Xd = (sub[X_cols] - g[X_cols].transform("mean")).values
            yd = (sub.ly - g.ly.transform("mean")).values
            b, res = _ols(Xd, yd)
            dof = len(sub) - len(X_cols) - len(own)
            s2 = float(res @ res / dof)
            sD = duan_smear(res)
            mx = g[X_cols].mean()
            fe = g.ly.mean() - mx.values @ b
            fe_med = float(np.median(fe.values))
            for k, c in enumerate(X_cols):
                prm.append(("F5", m, h, "", f"b_{c}", float(b[k])))
            prm.append(("F5", m, h, "", "s2", s2))
            prm.append(("F5", m, h, "", "smear", sD))
            prm.append(("F5", m, h, "", "n_rows", float(len(sub))))
            prm.append(("F5", m, h, "", "fe_median", fe_med))
            for tk, v in fe.items():
                prm.append(("F5", m, h, tk, "fe", float(v)))
            # 训练行 < 126 的名字：本名残差均值向先验收缩（只用 t_end ≤ m 的行）
            tau2 = float(np.var(fe.values, ddof=1)) if len(fe) > 1 else float("nan")
            k_shr = s2 / tau2 if np.isfinite(tau2) and tau2 > 0 else float("inf")
            prm += [("F5", m, h, "", "fe_tau2", tau2), ("F5", m, h, "", "fe_k", k_shr)]
            rest = sub_all[~sub_all.ticker.isin(own)]
            res_o = rest.ly.values - rest[X_cols].values @ b
            fe_raw = pd.Series(res_o).groupby(rest.ticker.values).mean()
            n_raw = rest.groupby("ticker").size()
            sel = (B.fi == fi).values
            if not sel.any():
                continue
            names = B.loc[sel, "ticker"]
            a = names.map(fe).astype(float)
            a_old = a.fillna(fe_med)
            w_own = pd.Series(np.where(a.notna(), 1.0, np.nan), index=a.index)
            src = pd.Series(np.where(a.notna(), "own", ""), index=a.index, dtype=object)
            for tk in names[a.isna()].unique():
                prior, lab = f5_fe_prior(tk, fe, fe_med)
                n_i = int(n_raw.get(tk, 0))
                ne = n_i / h
                w = ne / (ne + k_shr) if n_i >= F5_FE_OWN_MIN and np.isfinite(k_shr) else 0.0
                val = w * float(fe_raw[tk]) + (1 - w) * prior if w > 0 else prior
                q = (names == tk).values
                a[q] = val
                w_own[q] = w
                src[q] = lab
                prm += [("F5", m, h, tk, "fe_prior", prior), ("F5", m, h, tk, "fe_own_rows", float(n_i)),
                        ("F5", m, h, tk, "fe_own_raw", float(fe_raw.get(tk, np.nan))),
                        ("F5", m, h, tk, "fe_w", w), ("F5", m, h, tk, "fe_used", val)]
            xb = B.loc[sel, X_cols].values @ b
            B.loc[sel, "F5"] = np.exp(a.values + xb) * sD
            B.loc[sel, "F5_lognorm"] = np.exp(a.values + xb + 0.5 * s2)
            B.loc[sel, "F5_fe_poolmed"] = np.exp(a_old.values + xb) * sD
            B.loc[sel, "f5_fe_borrowed"] = (src != "own").values
            B.loc[sel, "f5_fe_w"] = w_own.values
            B.loc[sel, "f5_fe_prior"] = src.values
        # ---------- F7：IV 组合（面板合并，无固定效应）
        B["F7"] = np.nan
        B["F7_lognorm"] = np.nan
        B["f7_in_range"] = False
        B["f7_pct"] = np.nan
        B["lx_iv"] = np.log(B.iv30 ** 2)
        B["lx_f1"] = np.log(B.F1)
        okx = np.isfinite(B.lx_iv) & np.isfinite(B.lx_f1)
        tr7 = B[okx & B.no_event_30 & np.isfinite(B.ly)].sort_values("t_end")
        te7 = tr7.t_end.values
        for fi, m in enumerate(fit_dates):
            n_ok = np.searchsorted(te7, np.datetime64(m), side="right")
            sub = tr7.iloc[:n_ok]
            if len(sub) < F7_MIN_ROWS:
                continue
            X = np.column_stack([np.ones(len(sub)), sub.lx_iv.values, sub.lx_f1.values])
            b, res = _ols(X, sub.ly.values)
            s2 = float(res @ res / (len(sub) - 3))
            sD = duan_smear(res)
            lo, hi = np.percentile(sub.lx_iv.values, F7_PCT)
            for nm, v in zip(["a", "b_ln_iv2", "c_ln_f1"], b):
                prm.append(("F7", m, h, "", nm, float(v)))
            prm += [("F7", m, h, "", "s2", s2), ("F7", m, h, "", "smear", sD), ("F7", m, h, "", "n_rows", float(len(sub))),
                    ("F7", m, h, "", "n_names", float(sub.ticker.nunique())),
                    ("F7", m, h, "", "lx_iv_p01", float(lo)), ("F7", m, h, "", "lx_iv_p99", float(hi))]
            sel = ((B.fi == fi) & okx).values
            if not sel.any():
                continue
            xiv = B.loc[sel, "lx_iv"].values
            core_ = np.exp(b[0] + b[1] * xiv + b[2] * B.loc[sel, "lx_f1"].values)
            inr = (xiv >= lo) & (xiv <= hi)
            srt = np.sort(sub.lx_iv.values)
            B.loc[sel, "f7_pct"] = 100.0 * np.searchsorted(srt, xiv, side="right") / len(srt)
            B.loc[sel, "f7_in_range"] = inr
            B.loc[sel, "F7"] = np.where(inr, core_ * sD, np.nan)
            B.loc[sel, "F7_lognorm"] = np.where(inr, core_ * math.exp(0.5 * s2), np.nan)
        out.append(B)
        if verbose:
            print(f"[vol] h={h}: F5/F7 done", flush=True)

    fc = pd.concat(out, ignore_index=True)

    # ---------- F6：GARCH（与 h 无关的参数；预测按 h 平均）
    fc["F6"] = np.nan
    fc["f6_pooled"] = False
    dr = {t: panel[t][~panel[t].excl] for t in tickers}
    r2s = {t: dr[t].r.values ** 2 for t in tickers}
    warm_name, warm_pool = {}, None
    g_params = {t: [None] * len(fit_dates) for t in tickers}
    for fi, m in enumerate(fit_dates):
        nm = {t: int(np.searchsorted(dr[t].index.values, np.datetime64(m), side="right")) for t in tickers}
        pool_names = [t for t in tickers if nm[t] >= GARCH_POOL_MIN_OBS]
        pooled = None
        if any(nm[t] < GARCH_MIN_OBS and nm[t] >= GARCH_INIT for t in tickers) and pool_names:
            pooled = garch_fit_pooled([r2s[t][:nm[t]] for t in pool_names], start=warm_pool)
            warm_pool = pooled["theta"]
            prm += [("F6", m, 0, "POOLED", "alpha", pooled["alpha"]), ("F6", m, 0, "POOLED", "beta", pooled["beta"]),
                    ("F6", m, 0, "POOLED", "n_names", float(pooled["n_names"]))]
        for t in tickers:
            n = nm[t]
            if n >= GARCH_MIN_OBS:
                p = garch_fit(r2s[t][:n], start=warm_name.get(t))
                warm_name[t] = p["theta"]
            elif n >= GARCH_INIT and pooled is not None:
                p = {"omega": float(np.mean(r2s[t][:n])) * (1 - pooled["phi"]), "alpha": pooled["alpha"],
                     "beta": pooled["beta"], "pooled": True, "n": n}
            else:
                continue
            g_params[t][fi] = p
            prm += [("F6", m, 0, t, "omega", p["omega"]), ("F6", m, 0, t, "alpha", p["alpha"]),
                    ("F6", m, 0, t, "beta", p["beta"]), ("F6", m, 0, t, "pooled", float(p["pooled"]))]
        if verbose and fi % 12 == 0:
            print(f"[vol] GARCH fit {m.date()}", flush=True)
    for t in tickers:
        r2 = r2s[t]
        if len(r2) < GARCH_INIT:
            continue
        s0 = float(np.mean(r2[:GARCH_INIT]))
        rows = np.flatnonzero((fc.ticker == t).values)
        sub = fc.iloc[rows]
        k = sub.n_diff.values.astype(int)
        fis = sub.fi.values
        vals = np.full(len(rows), np.nan)
        pooled_flag = np.zeros(len(rows), bool)
        for fi in np.unique(fis[fis >= 0]):
            p = g_params[t][fi]
            if p is None:
                continue
            sig = garch_filter(r2, p["omega"], p["alpha"], p["beta"], s0)
            sel = (fis == fi) & (k >= GARCH_INIT)
            s1 = sig[k[sel]]
            # 按行的 h 分别求 h 日平均
            hh = sub.h.values[sel]
            v = np.empty(sel.sum())
            for h in np.unique(hh):
                q = hh == h
                v[q] = 252 * garch_h_avg(s1[q], p["omega"], p["alpha"], p["beta"], int(h))
            vals[sel] = v
            pooled_flag[sel] = p["pooled"]
        fc.loc[fc.index[rows], "F6"] = vals
        fc.loc[fc.index[rows], "f6_pooled"] = pooled_flag

    keep = ["ticker", "date", "h", "n_diff", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F5_lognorm", "F7_lognorm",
            "iv30", "no_event_30",
            "F5_fe_poolmed", "f5_fe_borrowed", "f5_fe_w", "f5_fe_prior", "f6_pooled", "f7_in_range", "f7_pct", "fit_date"]
    fc = fc[keep].sort_values(["ticker", "h", "date"]).reset_index(drop=True)
    params = pd.DataFrame(prm, columns=["method", "fit_date", "h", "ticker", "param", "value"])
    return fc, params


def all_targets(panel: dict, horizons=HORIZONS) -> pd.DataFrame:
    """(ticker, date, h) → y、h_eff、t_end（研究用；回测不得使用）。"""
    out = []
    for h in horizons:
        for t, nd in panel.items():
            d = targets(nd, h)
            out.append(d.assign(ticker=t, date=d.index, h=h))
    return pd.concat(out, ignore_index=True)[["ticker", "date", "h", "y", "h_eff", "t_end"]]


# ================================================================== 当前链：剔除财报的 ATM IV30
def parity_forward(g: pd.DataFrame, T: float, r: float, S_ref: float, band: float = PAR_BAND):
    """单个到期的平价远期：近平值（|K/S_ref − 1| < band）且 call、put 都有有效 mid 的行权价上，
    取 K + e^{rT}(C − P) 的中位数。返回 (F, 所用行权价个数)；没有成对报价时返回 (nan, 0)。
    g 需已含 mid 列与 is_call 列。"""
    c = g[g.is_call].groupby("strike").mid.first()
    p = g[~g.is_call].groupby("strike").mid.first()
    both = c.index.intersection(p.index)
    both = both[np.abs(both / S_ref - 1) < band]
    if len(both) == 0:
        return float("nan"), 0
    f = both.values + math.exp(r * T) * (c.loc[both].values - p.loc[both].values)
    return float(np.median(f)), int(len(both))


def atm_term(chain: pd.DataFrame, asof, r: float, S: float, divs=None, forward: str = "parity") -> pd.DataFrame:
    """每个到期的 ATM 隐含波动：用 mid 价（虚值 call 与虚值 put，put 按平价换算为 call）反解 Black IV，
    在 k = ln(K/F) = 0 处按两侧最近行权价线性插值；只有一侧时要求 |k| < 0.05。
    S：参考现价（chain_iv30 传入 ASOF 的未复权收盘，不用链文件 underlying_price——后者对部分名字是陈旧值）。
    远期 F（逐到期）：
      forward="parity"（缺省）：F = 近平值 K + e^{rT}(C − P) 的中位数（报价自身隐含的远期，已含股息与借券成本）；
        没有成对报价，或与收盘价远期 (S − PV(div))e^{rT} 偏离 > 2% 时，退回收盘价远期并在 F_src 列注明。
      forward="spot"：一律 F = (S − PV(div))e^{rT}。
    divs：DataFrame(ex_date, amount)，按 r 贴现从 S 中扣除（只用于收盘价远期）。"""
    asof = pd.Timestamp(asof)
    rows = []
    for e, g in chain.groupby("expiry"):
        dte = (pd.Timestamp(e) - asof).days
        if dte < 3 or dte > IV_MAX_DTE:
            continue
        T = dte / 365.0
        pv = 0.0
        if divs is not None and len(divs):
            dd = divs[(divs.ex_date > asof) & (divs.ex_date <= pd.Timestamp(e))]
            pv = float(np.sum(dd.amount.values * np.exp(-r * (dd.ex_date - asof).dt.days.values / 365.0)))
        F_spot = (S - pv) * math.exp(r * T)
        g = g[(g.bid > 0) & (g.ask >= g.bid)].copy()
        g["mid"] = 0.5 * (g.bid + g.ask)
        g["is_call"] = g.option_type.astype(str).str.lower().str.startswith("c")
        F, F_src, F_par, n_par = F_spot, "spot", float("nan"), 0
        if forward == "parity":
            F_par, n_par = parity_forward(g, T, r, S)
            if n_par == 0:
                F_src = "spot(无成对报价)"
            elif abs(F_par / F_spot - 1) > PAR_MAX_DEV:
                F_src = f"spot(平价偏离 {F_par / F_spot - 1:+.1%})"
            else:
                F, F_src = F_par, "parity"
        is_call = g.is_call
        otm = (is_call & (g.strike >= F)) | (~is_call & (g.strike < F))
        g = g[otm]
        if g.empty:
            continue
        price = np.where(is_call[g.index], g.mid, g.mid + math.exp(-r * T) * (F - g.strike))
        iv = core.black_implied_vol(price, F, g.strike.values, T, r)
        k = np.log(g.strike.values / F)
        ok = np.isfinite(iv)
        k, iv = k[ok], iv[ok]
        if len(k) == 0:
            continue
        lo, hi = k[k <= 0], k[k > 0]
        if len(lo) and len(hi):
            i0, i1 = np.argmax(np.where(k <= 0, k, -np.inf)), np.argmin(np.where(k > 0, k, np.inf))
            k0, k1 = k[i0], k[i1]
            a = (0 - k0) / (k1 - k0)
            atm = (1 - a) * iv[i0] + a * iv[i1]
            spread_k = k1 - k0
        else:
            i = np.argmin(np.abs(k))
            if abs(k[i]) >= 0.05:
                continue
            atm = iv[i]
            spread_k = abs(k[i])
        rows.append({"expiry": pd.Timestamp(e), "dte": dte, "T": T, "F": F, "F_spot": F_spot, "F_parity": F_par,
                     "S_parity": (F_par * math.exp(-r * T) + pv) if n_par else float("nan"), "n_parity": n_par,
                     "F_src": F_src, "atm_iv": float(atm), "w": float(atm) ** 2 * T, "k_gap": float(spread_k)})
    cols = ["expiry", "dte", "T", "F", "F_spot", "F_parity", "S_parity", "n_parity", "F_src", "atm_iv", "w", "k_gap"]
    return pd.DataFrame(rows, columns=cols).sort_values("dte").reset_index(drop=True)


def _interp_iv(term: pd.DataFrame, col: str, days: int = IV30_DAYS) -> float:
    """在 T = days/365 处对总方差线性插值；超出范围时按最近端的波动平推。"""
    tt = term[np.isfinite(term[col]) & (term[col] > 0)]
    if tt.empty:
        return float("nan")
    T30 = days / 365.0
    T, w = tt["T"].values, tt[col].values
    if T30 <= T[0]:
        return float(math.sqrt(w[0] / T[0]))
    if T30 >= T[-1]:
        return float(math.sqrt(w[-1] / T[-1]))
    return float(math.sqrt(np.interp(T30, T, w) / T30))


def iv30_ex_event(term: pd.DataFrame, ev: pd.DataFrame, asof) -> dict:
    """由 ATM 期限结构剔除下一次财报的事件方差，得到 30 日扩散 IV。
    w(e) = σ_d²·T + σ_E²·1{e ≥ d+1}（日历年口径）。
    - 有财报前到期（DTE ≥ 7）与财报后到期：σ_d² = 最后一个财报前到期的 w/T；σ_E² = 第一个财报后到期的 w − σ_d²T。
    - 只有财报后到期（≥ 2 个）：对 (T, w) 做带截距 OLS，截距为 σ_E²。
    - 其余情形无法分离，返回 nan。
    到期落在 [d, d+1) 的剔除；第二次财报（未知时按 d + 91 天）之后的到期不用。σ_E² < 0 时置 0 并标注。"""
    asof = pd.Timestamp(asof)
    res = {"iv30_raw": _interp_iv(term, "w"), "iv30_ex": float("nan"), "sigma_E": float("nan"),
           "event_d": pd.NaT, "iv_case": "", "iv_note": "", "n_exp": int(len(term))}
    if term.empty:
        res["iv_case"] = "no_term"
        return res
    fut = ev[ev.d1 > asof].sort_values("d")
    if fut.empty or fut.d.iloc[0] > term.expiry.max():
        res.update(iv30_ex=res["iv30_raw"], iv_case="no_event_in_term", sigma_E=0.0)
        return res
    d, d1 = fut.d.iloc[0], fut.d1.iloc[0]
    res["event_d"] = d
    if d <= asof:
        res["iv_note"] += "ASOF 已在财报窗内；"
    d2 = fut.d.iloc[1] if len(fut) > 1 else d + pd.Timedelta(days=91)
    if len(fut) <= 1 and (term.expiry >= d2).any():
        res["iv_note"] += "第二次财报日未知，按 d+91 天截断期限结构；"
    pre = term[(term.expiry < d) & (term.dte >= IV_PRE_MIN_DTE)]
    post = term[(term.expiry >= d1) & (term.expiry < d2)]
    t2 = term.copy()
    if len(pre) and len(post):
        sd2 = pre.w.iloc[-1] / pre["T"].iloc[-1]
        se2 = post.w.iloc[0] - sd2 * post["T"].iloc[0]
        res["iv_case"] = "pre_post"
    elif len(post) >= 2:
        p = post.iloc[:4]
        X = np.column_stack([np.ones(len(p)), p["T"].values])
        b, _ = _ols(X, p.w.values)
        se2, sd2 = b[0], b[1]
        res["iv_case"] = "post_regression"
        if sd2 <= 0:
            res["iv_note"] += "期限结构回归斜率 ≤ 0，无法剔除；"
            return res
    else:
        res["iv_case"] = "insufficient"
        res["iv_note"] += "财报前后到期不足，无法剔除事件方差；"
        return res
    if se2 < 0:
        res["iv_note"] += f"事件方差为负（{se2:.4g}），置 0；"
        se2 = 0.0
    keep = (t2.expiry < d) | ((t2.expiry >= d1) & (t2.expiry < d2))
    t2 = t2[keep].copy()
    t2["w_ex"] = np.where(t2.expiry >= d1, t2.w - se2, t2.w)
    t2 = t2[t2.dte >= IV_PRE_MIN_DTE] if (t2.dte >= IV_PRE_MIN_DTE).any() else t2
    res["iv30_ex"] = _interp_iv(t2, "w_ex")
    res["sigma_E"] = float(math.sqrt(se2))
    return res


def chain_iv30(ticker: str, asof=common.ASOF) -> dict:
    """14 只之一在 ASOF 的剔除财报 ATM IV30（链文件见 common.CHAIN_PATHS）。
    参考现价用 ASOF 的未复权收盘（§1、§13.1 口径）；链文件 underlying_price 只作核对，偏离 > 0.5% 报警
    （v0.2 构建时 8 只 Cboe 链存的是盘前现价；fetch_chains.py 修正并重建后 underlying_price 即收盘，报警只作防回归核对）。
    逐到期远期取平价远期（见 atm_term）；S_parity = 各到期平价现价 F·e^{-rT} + PV(div) 的中位数，只作核对。"""
    asof = pd.Timestamp(asof)
    c = common.load_chain(ticker)
    S_chain = float(c.underlying_price.median())
    S_close = float(common.load_prices("close_raw", [ticker])[ticker].loc[:asof].dropna().iloc[-1])
    r = common.rate(asof)
    dv = common.load_dividends()
    dv = dv[dv.ticker == ticker][["ex_date", "amount"]]
    term = atm_term(c, asof, r, S_close, dv)
    out = iv30_ex_event(term, common.event_windows(ticker), asof)
    s_par = float(np.nanmedian(term.S_parity)) if term.S_parity.notna().any() else float("nan")
    n_fb = int((term.F_src != "parity").sum())
    out.update(S_chain=S_chain, S_close_raw=S_close, S_parity=s_par,
               S_dev=S_chain / S_close - 1, S_dev_warn=bool(abs(S_chain / S_close - 1) > S_DEV_WARN),
               S_parity_dev=s_par / S_close - 1, n_fwd_fallback=n_fb, r=r,
               chain=str(common.CHAIN_PATHS[ticker].relative_to(ROOT)))
    # 核对：按链文件 underlying_price 定远期（旧做法）得到的剔除财报 IV30，只用于量化陈旧现价的影响
    old_t = atm_term(c, asof, r, S_chain, dv, forward="spot")
    out["iv30_ex_chainS"] = iv30_ex_event(old_t, common.event_windows(ticker), asof)["iv30_ex"]
    if n_fb:
        out["iv_note"] += f"{n_fb} 个到期无可用平价远期，改用收盘价远期；"
    return out


# ================================================================== 回测接口
@lru_cache(maxsize=None)
def load_forecasts() -> pd.DataFrame:
    """预先算好的时点一致预测（vol_study.py 生成）。"""
    return pd.read_parquet(FORECAST_CACHE)


@lru_cache(maxsize=None)
def _fc_index(ticker: str, h: int) -> pd.DataFrame:
    fc = load_forecasts()
    return fc[(fc.ticker == ticker) & (fc.h == h)].set_index("date").sort_index()


@lru_cache(maxsize=None)
def selection() -> dict:
    return json.loads(SELECTION.read_text(encoding="utf-8"))


def selected_method() -> str:
    """最佳纯价格方法（模型 B、R_pool 与回测用）。"""
    return selection()["sigma_p_method"]


def xi_sigma_h(h: int) -> int:
    """§4：ξ 标准化所用预测期。"""
    return 21 if h <= 30 else 42


def forecast_var(ticker: str, t, method: str, h: int) -> float:
    """t 日（含）及以前最近一行的年化方差预测；无值为 nan。"""
    d = _fc_index(ticker, int(h))
    i = d.index.searchsorted(pd.Timestamp(t), side="right") - 1
    if i < 0:
        return float("nan")
    return float(d[method].iloc[i])


def sigma_hat(ticker: str, t, h: int, method: str | None = None) -> float:
    """σ̂（年化波动）；h 取 21 或 42（其他 h 请先经 xi_sigma_h 映射）。"""
    v = forecast_var(ticker, t, method or selected_method(), h)
    return float(math.sqrt(v)) if np.isfinite(v) and v > 0 else float("nan")


def sigma_series(ticker: str, h: int, method: str | None = None) -> pd.Series:
    """整条 σ̂ 日序列（index = date，name = 方法名），方便回测批量取值（仍须按 date ≤ t 使用）。
    method=None 为 selected_method()，"F1" 为旧口径。"""
    m = method or selected_method()
    d = _fc_index(ticker, int(h))
    return np.sqrt(d[m]).rename(m)


def pit_sigma_frame(ticker: str, h: int) -> pd.DataFrame:
    """所选方法与 F1 的 σ̂ 日序列并排：index = date，列 sigma_sel、sigma_F1、method_sel、fit_date。"""
    m = selected_method()
    d = _fc_index(ticker, int(h))
    return pd.DataFrame({"sigma_sel": np.sqrt(d[m]), "sigma_F1": np.sqrt(d["F1"]), "method_sel": m,
                         "fit_date": d["fit_date"]}, index=d.index)
