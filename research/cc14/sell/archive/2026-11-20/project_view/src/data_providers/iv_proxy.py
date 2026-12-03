"""
data_providers.iv_proxy
========================
Original code written for this project (OptionsTradingStrategies), 2026-09-27.

Purpose
-------
Build a DAILY 30-day implied-volatility PROXY (2018 -> today) for the
covered-call watchlist from data we can actually get for free, for use in
Phase B wherever a real IV history is missing:

    NVDA GOOGL TSM MU INTC CRWV NBIS LITE CBRS SOXX SMH QQQ

Inputs (all local / public, no key):
    data/prices_ohlcv.parquet                        adjusted OHLC, 2015 -> today
    data/earnings_dates.csv                          earnings dates + BMO/AMC
    data/options/iv_history/raw/cboe_indices/*.csv   Cboe VIX, VXN, VIX3M, VIXEQ,
                                                     VXGOG/VXAPL/VXAZN/VXIBM/VXGS,
                                                     VXSMH (see cboe_indices_provider.py)
    data/options/iv_summary_<today>.csv              today's chain-derived ATM IV
                                                     (calibration target)
    data/options/chains/<T>_<today>.parquet          listed expiries (to work out how
                                                     much earnings variance sits in
                                                     today's interpolated 30d number)
    data/options/iv_history/*_iv_daily.csv           OPTIONAL real IV histories from
                                                     other channels: if present for a
                                                     ticker, the proxy is calibrated on
                                                     the full history instead of on a
                                                     single day, and the fit error is
                                                     reported ("phase c").

Outputs
    data/options/iv_history/proxy_iv_daily.csv       standard layout, method="proxy"
    data/options/iv_history/proxy_iv_components.csv  every intermediate series
    data/options/iv_history/proxy_validation_metrics.csv
                                                     model-vs-real errors on the
                                                     tickers that HAVE a real IV index
    data/options/iv_history/proxy_calibration.csv    per-ticker k, method, fit error

Model
-----
For ticker i on day t, with market factor QQQ and market IV index VXN
(both Nasdaq-100 based, the natural anchor for this semis/AI universe):

  diffusive (ex-earnings) components, all annualised vol, decimals, using
  ONLY information up to t:
    rv21, rv63      std of log close-to-close returns, earnings-reaction
                    days removed, x sqrt(252)
    har             HAR-RV (Corsi 2009) forecast of the mean daily variance
                    over the next 21 trading days: log-linear regression of
                    forward ex-earnings RV on log daily range variance
                    (Parkinson + overnight gap), 5d and 22d mean squared
                    returns. Coefficients POOLED across all tickers (HAR
                    coefficients are close to universal; disclosed in the
                    calibration file). Fit is in-sample over the whole
                    history -- a mild look-ahead that only affects the RV
                    forecast quality, not the IV level, which is set by the
                    calibration below.
    beta            rolling 252d OLS beta to QQQ (min 60 obs)
    idio            rolling 63d std of residual returns x sqrt(252)
    vxn             VXN close / 100 (Cboe NASDAQ-100 Volatility Index)

  candidate ex-earnings proxies (each has ONE free parameter k_i):
    har     : k * har
    beta    : k * sqrt((beta*vxn)^2 + idio^2)         [market-implied + idio realised]
    relvol  : k * vxn * rv63_i / rv63_QQQ             [relative-vol scaling of VXN]
    blend   : k * sqrt(har * beta_base)               [geometric mean of har & beta]
  earnings overlay (applied to every candidate):
    iv30^2 = base^2 + 1[earnings reaction day in (t, t+30cd]] * E[r_e^2] * 365/30
    where E[r_e^2] is the mean squared log return on past earnings reaction
    days (expanding, >=4 events; else the in-sample mean, flagged). This
    reproduces the pre-earnings IV ramp / post-earnings crush with a
    per-ticker CONSTANT expected move -- it cannot know that the market
    prices a particular quarter as unusually risky.
  iv60: iv30_base scaled by HALF the SPX term-structure ratio implied by
    VIX3M/VIX (variance-interpolated to 60d) on the market share of variance
    (single-stock term structures are flatter than the index's), with the
    earnings term on a 60-day window. Not validated (no 60d single-stock
    index exists) and on the 2026-09-27 snapshot it sits 3-15% above the
    observed 60d ATM for most names -- treat as indicative of direction only;
    for levels prefer iv30_proxy x today's observed atm_iv_60d/atm_iv_30d.

Calibration of k_i
    (c) if a real IV history exists for the ticker (data/options/iv_history/
        *_iv_daily.csv, e.g. cboe_indices_iv_daily.csv for GOOGL/QQQ/SMH),
        k_i minimises the RMS log error over the overlap; that error is
        reported. Because those Cboe series are VIX-methodology (above ATM
        by ~2-4 vol pts for ETFs), the fitted series is then rescaled to
        today's ATM level by the ratio ATM/index observed today, so the
        proxy is in ATM-IV units like the rest of the project.
    (one-point, shrunk) otherwise a single-day k is computed so the proxy on
        the last trading day equals today's chain-derived ATM 30d IV *after
        removing the earnings variance that sits inside that number* (MU
        reports in 3 days, TSM in 18, INTC in 25, GOOGL's earnings are 57%
        inside the interpolated window; without this step MU's whole history
        would be inflated), and then shrunk in log space toward a POOLED PRIOR
        k = median full-fit k of the five Cboe single-stock VIX names
        (1.105 for `blend`, VIX-methodology units) x today's ATM/VIX-style
        ratio (0.98 stocks, 0.89 ETFs):
            log k_used = 0.5 log k_one_day + 0.5 log k_prior
        Why 0.5: in the 200-day bootstrap on GOOGL/AAPL/AMZN/IBM/GS a raw
        one-day calibration has median RMSE 4.43 vol pts (p90 7.6) vs 3.61
        for the pooled prior alone; but on the one out-of-family test (SMH vs
        VXSMH, an ETF whose fitted k is 1.22) prior-only is worst (5.95) and
        w=0.5 best (4.42). w=0.5 costs ~0.2 pt in-family and saves ~1.5 pts
        out-of-family, which is the situation of MU/INTC/LITE/CRWV/NBIS/CBRS.
    (short real history, 20-249 rows) k fitted on the real rows, shrunk with
        weight 0.6 toward the prior (e.g. alphaquery's 63 days of NVDA).

Which candidate is "the" proxy
    Chosen by validation (`--validate`): the candidates are scored against
    the real single-stock VIX indices Cboe publishes (VXGOG=GOOGL, VXAPL,
    VXAZN, VXIBM, VXGS; VXSMH for SMH; VXN/VIX for QQQ/SPY) over
    2018-01-02..2026-09-25 (2191 days), in several calibration modes:
    full-history fit, one-point on the LAST day, a 200-day bootstrap of
    one-point calibrations (raw, shrunk w=0.3/0.5, prior-only). Results ->
    proxy_validation_metrics.csv. Median over the 5 single stocks, RMSE in
    vol points vs the real index (full fit / one-day bootstrap / prior-only):
        blend   3.61 / 4.43 / 3.61   corr(level) 0.86-0.93, corr(21d dlog) 0.83-0.88
        beta    4.17 / 4.94 / 4.14
        har     4.80 / 5.68 / 4.80
        relvol  4.86 / 6.06 / 4.88
        benchmarks: flat-at-today's-IV 10.3, raw RV21 (no scaling) 9.6-12.7
    The earnings overlay is worth ~1 vol pt of RMSE and lifts the 21-day
    change correlation from ~0.6 to ~0.87 (mode full_fit_no_earn vs full_fit).
    Hence FINAL_MODEL = "blend".

Known limitations (read before using the proxy)
    * It is a proxy. Level is pinned by ONE day (or by a VIX-methodology
      index); the shape over time comes from realised vol and VXN.
    * Earnings ramp is a constant expected move per ticker; the variance
      risk premium is a constant multiplier; idiosyncratic news IV spikes
      (product launches, guidance leaks, M&A rumours, index inclusion) are
      only captured after they show up in realised vol -- i.e. late.
    * No skew / 25-delta information at all (iv_call_25d, iv_put_25d empty).
    * Young names (CRWV, NBIS, CBRS) have short beta/idio windows and few
      earnings events; their E[r_e^2] is essentially a guess from 2-7
      observations.
    * iv60 is indicative only.

Usage
    python3 -W ignore src/data_providers/iv_proxy.py --validate   # scores candidates
    python3 -W ignore src/data_providers/iv_proxy.py              # builds outputs
"""

from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
IVH = DATA / "options" / "iv_history"
RAW_CBOE = IVH / "raw" / "cboe_indices"
RAW_VAL = IVH / "raw" / "yfinance_validation"

TARGETS = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "CRWV", "NBIS", "LITE", "CBRS", "SOXX", "SMH", "QQQ"]
MARKET_TICKER = "QQQ"
MARKET_IV_INDEX = "VXN"
START = "2018-01-01"
TRADING_DAYS = 252
FINAL_MODEL = "blend"          # set from validation results, see README
MODELS = ["har", "beta", "relvol", "blend"]
ETFS = {"QQQ", "SMH", "SOXX", "SPY"}
# ATM-IV / VIX-methodology-index ratio observed on the 2026-09-27 snapshot (GOOGL 0.980, QQQ 0.878, SMH 0.894)
ATM_OVER_VIXSTYLE = {"etf": 0.89, "stock": 0.98}
# Pooled prior for k (FINAL_MODEL, VIX-methodology units) = median full-fit k over the Cboe
# single-stock VIX validation names (GOOGL AAPL AMZN IBM GS) from `--validate`; re-run to refresh.
K_POOL_VIXSTYLE = {"har": 1.215, "beta": 0.991, "relvol": 0.945, "blend": 1.105}
W_ONE_POINT = 0.5      # weight on the single-day calibration vs the pooled prior (log space); chosen by --validate (see doc)
W_SHORT_REAL = 0.6     # weight when a real IV history exists but is shorter than MIN_REAL_ROWS_FULL_FIT
MIN_REAL_ROWS_FULL_FIT = 250
MIN_REAL_ROWS_SHORT = 20

IV_COLUMNS = ["date", "ticker", "iv30", "iv60", "iv_call_25d", "iv_put_25d", "hv30", "source", "method"]


# --------------------------------------------------------------------------- loaders
def load_cboe_index(symbol: str) -> pd.Series:
    p = RAW_CBOE / f"{symbol}_History.csv"
    if not p.exists():
        raise FileNotFoundError(f"{p} missing -- run cboe_indices_provider.py first")
    df = pd.read_csv(p)
    df.columns = [c.lower() for c in df.columns]
    s = pd.Series(pd.to_numeric(df["close"], errors="coerce").values / 100.0,
                  index=pd.to_datetime(df["date"], format="%m/%d/%Y"), name=symbol)
    return s[~s.index.duplicated()].sort_index()


def load_project_prices() -> dict[str, pd.DataFrame]:
    df = pd.read_parquet(DATA / "prices_ohlcv.parquet")
    out = {}
    for t, g in df.groupby("ticker"):
        g = g.sort_values("date").set_index("date")[["open", "high", "low", "close"]]
        out[t] = g[~g.index.duplicated()]
    return out


def load_validation_prices(ticker: str) -> pd.DataFrame:
    df = pd.read_csv(RAW_VAL / f"{ticker}_ohlcv.csv", parse_dates=["date"]).set_index("date")
    return df[["open", "high", "low", "close"]]


def load_earnings(ticker: str, validation: bool = False) -> pd.DataFrame:
    if validation:
        df = pd.read_csv(RAW_VAL / "earnings_dates_validation.csv")
    else:
        df = pd.read_csv(DATA / "earnings_dates.csv")
    df = df[df["ticker"] == ticker].copy()
    df["date"] = pd.to_datetime(df["date"])
    if "timing" not in df:
        df["timing"] = "unknown"
    return df[["date", "timing"]].drop_duplicates("date").sort_values("date")


def reaction_days(earn: pd.DataFrame, trading_index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Map (announcement date, BMO/AMC) to the trading day whose close-to-close
    return carries the reaction: BMO/unknown -> that day (or next trading
    day), AMC -> next trading day."""
    out = []
    idx = trading_index
    for d, timing in zip(earn["date"], earn["timing"]):
        if str(timing).upper() == "AMC":
            pos = idx.searchsorted(d, side="right")
        else:
            pos = idx.searchsorted(d, side="left")
        if pos < len(idx):
            out.append(idx[pos])
        else:  # future earnings beyond the price history: keep the calendar date
            out.append(pd.Timestamp(d) + pd.Timedelta(days=1 if str(timing).upper() == "AMC" else 0))
    return pd.DatetimeIndex(sorted(set(out)))


# --------------------------------------------------------------------------- components
def _rolling_beta(r: pd.Series, rm: pd.Series, window=252, min_periods=40) -> pd.Series:
    cov = r.rolling(window, min_periods=min_periods).cov(rm)
    var = rm.rolling(window, min_periods=min_periods).var()
    return cov / var


def compute_components(ohlc: pd.DataFrame, ohlc_mkt: pd.DataFrame, mkt_iv: pd.Series,
                       react: pd.DatetimeIndex, vixeq: pd.Series | None = None) -> pd.DataFrame:
    """All per-day features for one ticker (see module doc). Uses only
    information up to and including day t, except E[r_e^2] fallback for
    tickers with <4 past earnings events (flagged in column ev_insample)."""
    px = ohlc["close"]
    r = np.log(px).diff()
    rm = np.log(ohlc_mkt["close"]).diff().reindex(r.index)
    is_react = r.index.isin(react)

    # ex-earnings return series for diffusive vol
    r_ex = r.mask(is_react)
    rv21 = r_ex.rolling(21, min_periods=15).std() * np.sqrt(TRADING_DAYS)
    rv63 = r_ex.rolling(63, min_periods=30).std() * np.sqrt(TRADING_DAYS)
    rv21_all = r.rolling(21, min_periods=15).std() * np.sqrt(TRADING_DAYS)   # plain HV for hv30 column

    # daily variance estimators (annualised) for the HAR regressors
    pk = (np.log(ohlc["high"] / ohlc["low"]) ** 2) / (4 * np.log(2))
    gap = np.log(ohlc["open"] / px.shift(1)) ** 2
    dv = ((pk + gap) * TRADING_DAYS).mask(is_react)
    r2 = (r_ex ** 2) * TRADING_DAYS
    rv_w = r2.rolling(5, min_periods=3).mean()
    rv_m = r2.rolling(22, min_periods=15).mean()
    # forward realised variance (target for HAR fit only)
    fwd = r2.shift(-21).rolling(21, min_periods=15).mean()  # mean over t+1..t+21
    # HAR regressors, floored to avoid log(0)
    floor = 1e-6
    X = pd.DataFrame({
        "ld": np.log(dv.rolling(3, min_periods=1).mean().clip(lower=floor)),  # 3d smoothed daily range var
        "lw": np.log(rv_w.clip(lower=floor)),
        "lm": np.log(rv_m.clip(lower=floor)),
    })
    y = np.log(fwd.clip(lower=floor))

    beta = _rolling_beta(r, rm)
    resid = r - beta * rm
    idio = resid.mask(is_react).rolling(63, min_periods=21).std() * np.sqrt(TRADING_DAYS)

    # market pieces
    rm_ex = rm  # no earnings for the index
    rv63_mkt = rm_ex.rolling(63, min_periods=30).std() * np.sqrt(TRADING_DAYS)
    vxn = mkt_iv.reindex(r.index).ffill(limit=3)

    # earnings flags / expected move
    dates = r.index
    react_sorted = np.array(react.sort_values().values, dtype="datetime64[ns]")
    def has_react_within(days):
        lo = np.searchsorted(react_sorted, dates.values, side="right")           # first reaction > t
        hi = np.searchsorted(react_sorted, (dates + pd.Timedelta(days=days)).values, side="right")
        return (hi > lo).astype(int)
    e30 = pd.Series(has_react_within(30), index=dates)
    e60 = pd.Series(has_react_within(60), index=dates)
    r_e2 = (r[is_react] ** 2).dropna()
    ev_exp = r_e2.expanding(min_periods=4).mean().reindex(dates).ffill()   # uses past events only
    ev_all = float(r_e2.mean()) if len(r_e2) else 0.0      # no earnings (ETFs) -> no earnings term
    ev_insample = ev_exp.isna() & (len(r_e2) > 0)
    ev = ev_exp.fillna(ev_all)

    comp = pd.DataFrame({
        "close": px, "ret": r, "is_react": is_react.astype(int),
        "rv21": rv21, "rv63": rv63, "hv21_all": rv21_all,
        "ld": X["ld"], "lw": X["lw"], "lm": X["lm"], "y_fwd": y,
        "beta": beta, "idio": idio, "rv63_mkt": rv63_mkt, "vxn": vxn,
        "earn_in_30": e30, "earn_in_60": e60, "ev": ev, "ev_insample": ev_insample.astype(int),
    })
    if vixeq is not None:
        comp["vixeq"] = vixeq.reindex(dates).ffill(limit=3)
    return comp


def fit_har(comps: dict[str, pd.DataFrame], end: str | None = None) -> np.ndarray:
    """Pooled OLS of log forward RV on [1, ld, lw, lm]."""
    rows = []
    for t, c in comps.items():
        d = c[["ld", "lw", "lm", "y_fwd"]].dropna()
        if end:
            d = d[d.index <= end]
        rows.append(d)
    d = pd.concat(rows)
    A = np.column_stack([np.ones(len(d)), d["ld"], d["lw"], d["lm"]])
    coef, *_ = np.linalg.lstsq(A, d["y_fwd"].values, rcond=None)
    return coef


def add_har(comp: pd.DataFrame, coef: np.ndarray) -> pd.DataFrame:
    A = np.column_stack([np.ones(len(comp)), comp["ld"], comp["lw"], comp["lm"]])
    comp = comp.copy()
    comp["har"] = np.sqrt(np.exp(A @ coef))
    comp.loc[comp[["ld", "lw", "lm"]].isna().any(axis=1), "har"] = np.nan
    return comp


def base_series(comp: pd.DataFrame, model: str) -> pd.Series:
    if model == "har":
        return comp["har"]
    if model == "beta":
        return np.sqrt((comp["beta"] * comp["vxn"]) ** 2 + comp["idio"] ** 2)
    if model == "relvol":
        return comp["vxn"] * comp["rv63"] / comp["rv63_mkt"]
    if model == "blend":
        return np.sqrt(comp["har"] * base_series(comp, "beta"))
    raise ValueError(model)


def earn_var30(comp: pd.DataFrame, days=30) -> pd.Series:
    flag = comp["earn_in_30"] if days == 30 else comp["earn_in_60"]
    return flag * comp["ev"] * 365.0 / days


def proxy_iv(comp: pd.DataFrame, model: str, k: float, days=30) -> pd.Series:
    base = base_series(comp, model) * k
    return np.sqrt(base ** 2 + earn_var30(comp, days))


# --------------------------------------------------------------------------- calibration
def calibrate_one_point(comp: pd.DataFrame, model: str, date: pd.Timestamp, target_iv: float,
                        earn_weight: float) -> float:
    """k such that proxy(date) == target after removing earn_weight * E[r_e^2]*365/30
    from target^2 (earn_weight in [0,1] = share of the earnings variance
    that is inside the interpolated 30d number)."""
    row = comp.loc[date]
    ev_term = earn_weight * row["ev"] * 365.0 / 30.0 if pd.notna(row["ev"]) else 0.0
    ex2 = max(target_iv ** 2 - ev_term, (0.5 * target_iv) ** 2)  # never strip more than 75% of variance
    b = base_series(comp, model).loc[date]
    return float(np.sqrt(ex2) / b)


def shrink_k(k_obs: float, k_prior: float, w: float) -> float:
    """Geometric shrinkage of an observed k toward the pooled prior."""
    if not np.isfinite(k_obs) or k_obs <= 0:
        return k_prior
    return float(np.exp(w * np.log(k_obs) + (1 - w) * np.log(k_prior)))


def calibrate_full(comp: pd.DataFrame, model: str, real: pd.Series, start=START) -> tuple[float, dict]:
    """k minimising RMS log error of proxy vs real over the overlap (1-D search)."""
    from scipy.optimize import minimize_scalar
    real = real.reindex(comp.index).dropna()
    real = real[real.index >= start]
    base = base_series(comp, model).reindex(real.index)
    ev = earn_var30(comp).reindex(real.index)
    ok = base.notna() & real.notna() & (real > 0) & (base > 0)
    base, ev, real = base[ok], ev.fillna(0)[ok], real[ok]
    if len(real) < 60:
        return np.nan, {"n": int(len(real))}

    def loss(logk):
        p = np.sqrt((base * np.exp(logk)) ** 2 + ev)
        return float(np.mean((np.log(p) - np.log(real)) ** 2))
    res = minimize_scalar(loss, bounds=(-3, 3), method="bounded")
    k = float(np.exp(res.x))
    p = np.sqrt((base * k) ** 2 + ev)
    return k, metrics(p, real)


def metrics(p: pd.Series, real: pd.Series) -> dict:
    d = (p - real) * 100.0  # vol points
    out = {
        "n": int(len(d)),
        "rmse_volpts": float(np.sqrt(np.mean(d ** 2))),
        "mae_volpts": float(np.mean(np.abs(d))),
        "bias_volpts": float(np.mean(d)),
        "corr_level": float(np.corrcoef(p, real)[0, 1]),
        "corr_dlog21": float(np.corrcoef(np.log(p).diff(21).dropna(), np.log(real).diff(21).dropna())[0, 1])
        if len(d) > 60 else np.nan,
        "rel_rmse": float(np.sqrt(np.mean((np.log(p) - np.log(real)) ** 2))),
    }
    return out


# --------------------------------------------------------------------------- term structure
def term_ratio_60(vix: pd.Series, vix3m: pd.Series) -> pd.Series:
    """iv60/iv30 implied by SPX VIX (30d) and VIX3M (93d), variance-interpolated."""
    v30 = (vix ** 2) * 30 / 365.0
    v93 = (vix3m.reindex(vix.index).ffill(limit=3) ** 2) * 93 / 365.0
    v60 = v30 + (v93 - v30) * (30.0 / 63.0)
    return np.sqrt(v60 * 365.0 / 60.0) / vix


# --------------------------------------------------------------------------- snapshot helpers
def latest_snapshot() -> tuple[pd.DataFrame, str]:
    files = sorted(glob.glob(str(DATA / "options" / "iv_summary_*.csv")))
    if not files:
        raise FileNotFoundError("no data/options/iv_summary_*.csv")
    f = files[-1]
    return pd.read_csv(f), Path(f).stem.replace("iv_summary_", "")


def earnings_weight_in_30d(ticker: str, snap_date: str, react: pd.DatetimeIndex) -> float:
    """Share of the next earnings' variance that is inside the interpolated
    30d ATM IV of the snapshot: 1 if the reaction day is <= the lower
    bracketing expiry, (30-t1)/(t2-t1) if between the bracketing expiries,
    0 if beyond."""
    chain = DATA / "options" / "chains" / f"{ticker}_{snap_date}.parquet"
    if not chain.exists():
        return 1.0 if any((react > pd.Timestamp(snap_date)) & (react <= pd.Timestamp(snap_date) + pd.Timedelta(days=30))) else 0.0
    c = pd.read_parquet(chain, columns=["expiry", "quote_time"])
    q = pd.to_datetime(c["quote_time"].iloc[0]).normalize()
    dtes = sorted({(pd.Timestamp(e) - q).days for e in c["expiry"].unique() if (pd.Timestamp(e) - q).days > 0})
    nxt = [e for e in react if e > q]
    if not nxt:
        return 0.0
    e_dte = (nxt[0] - q).days
    below = [d for d in dtes if d <= 30]
    above = [d for d in dtes if d >= 30]
    t1 = below[-1] if below else None
    t2 = above[0] if above else None
    if t1 is not None and e_dte <= t1:
        return 1.0
    if t1 is not None and t2 is not None and t1 < e_dte <= t2:
        return (30.0 - t1) / (t2 - t1)
    if t1 is None and t2 is not None:
        return 1.0 if e_dte <= t2 else 0.0
    return 0.0


def real_iv_histories() -> dict[str, tuple[pd.Series, str]]:
    """ticker -> (iv30 series, source) from every *_iv_daily.csv except our own outputs."""
    out = {}
    for f in sorted(glob.glob(str(IVH / "*_iv_daily.csv"))):
        name = Path(f).name
        if name.startswith("proxy_") or name.startswith("atm_iv"):
            continue
        df = pd.read_csv(f)
        if not {"date", "ticker", "iv30"} <= set(df.columns):
            continue
        for t, g in df.groupby("ticker"):
            s = pd.Series(g["iv30"].values, index=pd.to_datetime(g["date"])).dropna().sort_index()
            s = s[~s.index.duplicated()]
            if t in out and len(out[t][0]) >= len(s):
                continue
            out[t] = (s, name)
    return out


# --------------------------------------------------------------------------- validation
VALIDATION_SET = {   # ticker: (cboe index, market factor, market iv index)
    "GOOGL": ("VXGOG", "QQQ", "VXN"),
    "AAPL":  ("VXAPL", "QQQ", "VXN"),
    "AMZN":  ("VXAZN", "QQQ", "VXN"),
    "IBM":   ("VXIBM", "SPY", "VIX"),
    "GS":    ("VXGS",  "SPY", "VIX"),
    "QQQ":   ("VXN",   "QQQ", "VXN"),
    "SPY":   ("VIX",   "SPY", "VIX"),
}


def run_validation(n_boot=200, seed=7, start=START) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = {s: load_cboe_index(s) for s in {"VIX", "VXN", "VXGOG", "VXAPL", "VXAZN", "VXIBM", "VXGS", "VXSMH"}}
    prices = {t: load_validation_prices(t) for t in ["AAPL", "AMZN", "IBM", "GS", "GOOGL", "QQQ", "SPY"]}
    proj = load_project_prices()
    comps = {}
    reals = {}
    for t, (sym, mkt, mkt_iv) in VALIDATION_SET.items():
        px = prices[t]
        react = reaction_days(load_earnings(t, validation=t in {"AAPL", "AMZN", "IBM", "GS"}), px.index) \
            if t not in {"QQQ", "SPY"} else pd.DatetimeIndex([])
        comps[t] = compute_components(px, prices[mkt], idx[mkt_iv], react)
        reals[t] = idx[sym]
    # SMH: 1 year of VXSMH, project prices
    react_smh = pd.DatetimeIndex([])
    comps["SMH"] = compute_components(proj["SMH"], proj["QQQ"], idx["VXN"], react_smh)
    reals["SMH"] = idx["VXSMH"]

    coef = fit_har(comps)
    coef_oos = fit_har(comps, end="2019-12-31")
    print(f"HAR pooled coef (const, ld, lw, lm): {np.round(coef, 3)}   fit<=2019: {np.round(coef_oos, 3)}")
    comps = {t: add_har(c, coef) for t, c in comps.items()}

    # leave-one-out pooled prior per model from full fits on the single-stock names
    single = ["GOOGL", "AAPL", "AMZN", "IBM", "GS"]
    kfull = {m: {} for m in MODELS}
    for t in single:
        for m in MODELS:
            kfull[m][t], _ = calibrate_full(comps[t], m, reals[t], start=start)

    rows = []
    for t, comp in comps.items():
        real = reals[t].reindex(comp.index).dropna()
        real = real[real.index >= start]
        last = real.index[-1]
        for model in MODELS + ["flat_today", "rv21_raw"]:
            if model == "flat_today":
                p = pd.Series(real.iloc[-1], index=real.index)
                rows.append(dict(ticker=t, model=model, mode="one_point_last", **metrics(p, real)))
                continue
            if model == "rv21_raw":
                p = comp["hv21_all"].reindex(real.index)
                ok = p.notna()
                rows.append(dict(ticker=t, model=model, mode="none", **metrics(p[ok], real[ok])))
                continue
            base = base_series(comp, model).reindex(real.index)
            ev = earn_var30(comp).reindex(real.index).fillna(0)
            ok = base.notna() & (base > 0)
            base_ok, ev_ok, real_ok = base[ok], ev[ok], real[ok]
            # (a) full fit
            k_full, m = calibrate_full(comp, model, reals[t], start=start)
            rows.append(dict(ticker=t, model=model, mode="full_fit", k=k_full, **m))
            # (a') full fit WITHOUT earnings overlay (to show what the overlay buys)
            if t not in {"QQQ", "SPY", "SMH"}:
                lk = np.log(real_ok).mean() - np.log(base_ok).mean()
                p0 = base_ok * np.exp(lk)
                rows.append(dict(ticker=t, model=model, mode="full_fit_no_earn", k=float(np.exp(lk)), **metrics(p0, real_ok)))
            # (b) one point on last day, earnings-aware
            w_last = 1.0 if comp.loc[last, "earn_in_30"] == 1 else 0.0
            k1 = calibrate_one_point(comp, model, last, float(real.loc[last]), w_last)
            p1 = np.sqrt((base_ok * k1) ** 2 + ev_ok)
            rows.append(dict(ticker=t, model=model, mode="one_point_last", k=k1, **metrics(p1, real_ok)))
            # (c) bootstrap random calibration days: raw one-point vs shrinkage toward LOO pooled prior
            k_prior = float(np.median([v for tt, v in kfull[model].items() if tt != t and np.isfinite(v)]))
            cal_days = rng.choice(real_ok.index.values, size=min(n_boot, len(real_ok)), replace=False)
            rm_ = {w_: [] for w_ in (1.0, 0.5, 0.3, 0.0)}
            logk_dev = []
            for d in cal_days:
                d = pd.Timestamp(d)
                w = 1.0 if comp.loc[d, "earn_in_30"] == 1 else 0.0
                kk = calibrate_one_point(comp, model, d, float(real_ok.loc[d]), w)
                logk_dev.append(np.log(kk / k_full) if k_full and np.isfinite(k_full) else np.nan)
                for w_ in rm_:
                    ks = shrink_k(kk, k_prior, w_)
                    pp = np.sqrt((base_ok * ks) ** 2 + ev_ok)
                    rm_[w_].append(np.sqrt(np.mean(((pp - real_ok) * 100) ** 2)))
            for w_, arr in rm_.items():
                arr = np.array(arr)
                mode = "one_point_bootstrap" if w_ == 1.0 else ("pooled_prior_only" if w_ == 0.0 else f"shrunk_w{w_}")
                rows.append(dict(ticker=t, model=model, mode=mode, n=len(real_ok), k=k_prior if w_ == 0.0 else np.nan,
                                 rmse_volpts=float(np.median(arr)), rmse_p90=float(np.percentile(arr, 90)),
                                 rmse_p10=float(np.percentile(arr, 10)),
                                 sd_log_k_one_point=float(np.nanstd(logk_dev))))
    out = pd.DataFrame(rows)
    out.insert(0, "validation_start", start)
    out["har_coef"] = json.dumps([round(float(x), 4) for x in coef])
    return out


# --------------------------------------------------------------------------- production
def build(model: str = FINAL_MODEL, start=START) -> None:
    proj = load_project_prices()
    vxn = load_cboe_index(MARKET_IV_INDEX)
    vix = load_cboe_index("VIX")
    vix3m = load_cboe_index("VIX3M")
    r60 = term_ratio_60(vix, vix3m)
    snap, snap_date = latest_snapshot()
    snap = snap.set_index("ticker")
    reals = real_iv_histories()

    comps = {}
    reacts = {}
    for t in TARGETS:
        react = reaction_days(load_earnings(t), proj[t].index) if t not in {"QQQ", "SOXX", "SMH"} else pd.DatetimeIndex([])
        reacts[t] = react
        comps[t] = compute_components(proj[t], proj[MARKET_TICKER], vxn, react)
    # pooled HAR on everything with enough history (also the validation names for stability)
    har_pool = dict(comps)
    for t in ["AAPL", "AMZN", "IBM", "GS"]:
        p = RAW_VAL / f"{t}_ohlcv.csv"
        if p.exists():
            px = load_validation_prices(t)
            mkt = load_validation_prices("QQQ")
            har_pool[f"_val_{t}"] = compute_components(px, mkt, vxn, reaction_days(load_earnings(t, True), px.index))
    coef = fit_har(har_pool)
    comps = {t: add_har(c, coef) for t, c in comps.items()}

    last_day = max(c.index.max() for c in comps.values())
    out_rows, comp_rows, calib_rows = [], [], []
    for t in TARGETS:
        comp = comps[t]
        base = base_series(comp, model)
        atm_today = float(snap.loc[t, "atm_iv_30d"])
        atm60_today = float(snap.loc[t, "atm_iv_60d"]) if "atm_iv_60d" in snap else np.nan
        w_today = earnings_weight_in_30d(t, snap_date, reacts[t]) if len(reacts[t]) else 0.0
        cal = dict(ticker=t, model=model, snapshot_date=snap_date, atm_iv_30d_today=atm_today,
                   earn_weight_in_today_iv=w_today, ev=float(comp["ev"].iloc[-1]),
                   ev_insample_flag=int(comp["ev_insample"].iloc[-1]),
                   beta_last=float(comp["beta"].iloc[-1]), idio_last=float(comp["idio"].iloc[-1]),
                   har_last=float(comp["har"].iloc[-1]), vxn_last=float(comp["vxn"].iloc[-1]))
        # one-point calibration is always computed (it is the ATM anchor)
        k_one = calibrate_one_point(comp, model, last_day, atm_today, w_today)
        k_prior = K_POOL_VIXSTYLE[model] * ATM_OVER_VIXSTYLE["etf" if t in ETFS else "stock"]
        cal.update(k_one_point=k_one, k_pool_prior_atm_units=k_prior)
        real = reals.get(t)
        n_real = int(real[0][real[0].index >= start].reindex(comp.index).dropna().shape[0]) if real else 0
        if real and n_real >= MIN_REAL_ROWS_SHORT:
            real_s, src = real
            k_full, m = calibrate_full(comp, model, real_s, start=start)
            # rescale the real series' level (VIX-methodology or vendor ATM) to today's ATM units --
            # only meaningful if the real series actually reaches today; a stale series (e.g. TSM on
            # dolthub ends 2020-12) is assumed to already be in ATM units (ratio 1, flagged)
            real_last_date = real_s.index.max()
            if real_last_date >= last_day - pd.Timedelta(days=7):
                real_last = float(real_s.reindex(comp.index).ffill().iloc[-1])
                atm_ratio = atm_today / real_last if real_last > 0 else 1.0
            else:
                atm_ratio = 1.0
            cal["real_last_date"] = real_last_date.strftime("%Y-%m-%d")
            k_obs = k_full * atm_ratio
            if n_real >= MIN_REAL_ROWS_FULL_FIT:
                k, w, how = k_obs, 1.0, "full_fit_on_real_history"
            else:
                k, w, how = shrink_k(k_obs, k_prior, W_SHORT_REAL), W_SHORT_REAL, "short_real_history_shrunk_to_prior"
            cal.update(dict(calibration=how, real_source=src, real_rows=n_real, k_full_fit=k_full,
                            atm_over_real_today=atm_ratio, k_obs=k_obs, w_obs=w, k_used=k,
                            **{f"fit_{a}": b for a, b in m.items()}))
        else:
            k = shrink_k(k_one, k_prior, W_ONE_POINT)
            cal.update(dict(calibration="one_point_today_atm_shrunk_to_prior", k_obs=k_one, w_obs=W_ONE_POINT, k_used=k))
        iv30 = proxy_iv(comp, model, k, 30)
        # iv60: market share of variance gets the SPX term ratio; idio flat; 60d earnings window
        b30 = base * k
        mkt_share = ((comp["beta"] * comp["vxn"]) ** 2 / base ** 2).clip(0, 1).fillna(0.5) if model != "har" else 0.5
        r60_t = r60.reindex(comp.index).ffill(limit=3).fillna(1.0)
        # single-stock term structures are flatter than SPX's: apply only half of the SPX 60/30 slope
        # to the market share of variance (indicative only; today's snapshot shows this still runs
        # ~5-15% above the observed 60d ATM for names with earnings inside 60d -- see README)
        b60 = b30 * (1 + 0.5 * (r60_t - 1) * mkt_share)
        iv60 = np.sqrt(b60 ** 2 + earn_var30(comp, 60))
        cal["iv30_proxy_last"] = float(iv30.iloc[-1])
        cal["iv60_proxy_last"] = float(iv60.iloc[-1])
        cal["atm_iv_60d_today"] = atm60_today
        calib_rows.append(cal)

        sel = comp.index >= start
        df = pd.DataFrame({
            "date": comp.index[sel].strftime("%Y-%m-%d"), "ticker": t,
            "iv30": iv30[sel].round(5), "iv60": iv60[sel].round(5),
            "iv_call_25d": np.nan, "iv_put_25d": np.nan,
            "hv30": comp["hv21_all"][sel].round(5),
            "source": f"iv_proxy:{model}(VXN,RV,HAR)+earn;calib={cal['calibration']}",
            "method": "proxy",
        }).dropna(subset=["iv30"])
        out_rows.append(df)
        cc = comp[sel].copy()
        cc.insert(0, "ticker", t)
        cc["base_ex_earn"] = (base * k)[sel]
        cc["iv30_proxy"] = iv30[sel]
        cc["iv60_proxy"] = iv60[sel]
        cc["k_used"] = k
        comp_rows.append(cc.reset_index().rename(columns={"index": "date"}))

    out = pd.concat(out_rows, ignore_index=True)[IV_COLUMNS]
    out.to_csv(IVH / "proxy_iv_daily.csv", index=False)
    comp_all = pd.concat(comp_rows, ignore_index=True)
    comp_all["date"] = pd.to_datetime(comp_all["date"]).dt.strftime("%Y-%m-%d")
    comp_all.round(6).to_csv(IVH / "proxy_iv_components.csv", index=False)
    cal_df = pd.DataFrame(calib_rows)
    cal_df["har_coef_const_ld_lw_lm"] = json.dumps([round(float(x), 4) for x in coef])
    cal_df.to_csv(IVH / "proxy_calibration.csv", index=False)
    print(f"wrote {IVH/'proxy_iv_daily.csv'} rows={len(out)}; components rows={len(comp_all)}")
    print(out.groupby("ticker")["date"].agg(["min", "max", "count"]).to_string())
    cols = ["ticker", "calibration", "k_one_point", "k_pool_prior_atm_units", "k_used", "atm_iv_30d_today",
            "iv30_proxy_last", "earn_weight_in_today_iv", "ev", "ev_insample_flag", "beta_last", "idio_last", "har_last"]
    cols += [c for c in ["real_source", "real_rows", "real_last_date", "fit_rmse_volpts", "fit_mae_volpts", "fit_corr_level",
                         "fit_corr_dlog21", "atm_over_real_today"] if c in cal_df]
    print(cal_df[cols].round(4).to_string(index=False))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--model", default=FINAL_MODEL, choices=MODELS)
    ap.add_argument("--n-boot", type=int, default=200)
    args = ap.parse_args(argv)
    if args.validate:
        res = run_validation(n_boot=args.n_boot)
        res.to_csv(IVH / "proxy_validation_metrics.csv", index=False)
        pd.set_option("display.width", 250)
        print(res[["ticker", "model", "mode", "n", "rmse_volpts", "mae_volpts", "bias_volpts", "corr_level",
                   "corr_dlog21", "rmse_p10", "rmse_p90", "sd_log_k_one_point", "k"]].round(3).to_string(index=False))
        boot = res[res["mode"].isin(["one_point_bootstrap", "shrunk_w0.5", "shrunk_w0.3", "pooled_prior_only", "full_fit"])
                   & res["ticker"].isin(["GOOGL", "AAPL", "AMZN", "IBM", "GS"])]
        print("\nmedian RMSE (vol pts) across single-stock validation names, by model x calibration mode:")
        print(boot.pivot_table(index="model", columns="mode", values="rmse_volpts", aggfunc="median").round(2).to_string())
        print("\nmedian p90 RMSE:")
        print(boot.pivot_table(index="model", columns="mode", values="rmse_p90", aggfunc="median").round(2).to_string())
    else:
        build(model=args.model)


if __name__ == "__main__":
    main()
