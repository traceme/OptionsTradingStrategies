"""
data_providers.iv_analytics
=============================
Original code written for this project. Pure functions that turn a
single-ticker option-chain snapshot (the DataFrame shape produced by
cboe_provider / yf_provider / tradier_provider -- see base.OPTION_CHAIN_COLUMNS)
into the daily IV-summary row used by snapshot_option_chains.py.

Methodology
-----------
ATM IV at a target tenor (30d / 60d)
    For each listed expiration, take calendar days-to-expiry (dte) from the
    chain's quote_time. The "ATM IV" for that expiration is the average of
    the call IV and put IV at the strike closest to the underlying price
    (falls back to whichever side is present if only one side has a quote
    at that strike).
    To get IV at an exact target tenor (30 or 60 calendar days) we
    interpolate on TOTAL VARIANCE, not IV directly -- var(t) = iv(t)^2 * t
    is approximately linear in t for a lognormal term structure, which is
    the standard convention (this is what CBOE/VIX-style term-structure
    calculations do). Given two bracketing expirations t1 <= target <= t2,
        var(target) = var(t1) + (var(t2) - var(t1)) * (target - t1) / (t2 - t1)
        iv(target) = sqrt(var(target) / target)
    If the target tenor is outside the range of listed expirations (e.g.
    the nearest listed expiry is already 45 days out), we do NOT
    extrapolate silently -- we return the nearest available expiration's
    IV and set the `*_extrapolated` flag column to True, so downstream
    analysis can decide whether to trust it.

Reference expiration for OTM strikes / skew
    The 10%/15% OTM call metrics and the 25-delta skew are computed off a
    single SINGLE reference expiration: whichever listed expiration has
    dte closest to 30 calendar days (typical monthly covered-call tenor).
    ref_expiry / ref_dte in the output tell you exactly which expiration
    was used, since real listed expiries rarely land exactly on 30 days.

25-delta skew
    call_25d = call whose |delta - 0.25| is smallest among calls in the
    reference expiration; put_25d = put whose |delta + 0.25| is smallest.
    skew_25delta = put_25d_iv - call_25d_iv (positive = normal downside
    skew, i.e. puts more expensive in vol terms than calls -- the usual
    equity pattern).

Premium % of spot
    For the OTM call strikes we report `last` (or mid of bid/ask if last is
    0/NaN) divided by underlying_price * 100 -- i.e. what % of the stock
    price you'd collect writing that strike today, a quick covered-call
    yield sanity check.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd


def _mid_or_last(row: pd.Series) -> float:
    last = row.get("last", np.nan)
    if pd.notna(last) and last > 0:
        return float(last)
    bid, ask = row.get("bid", np.nan), row.get("ask", np.nan)
    if pd.notna(bid) and pd.notna(ask) and (bid > 0 or ask > 0):
        return float((bid + ask) / 2.0)
    return float("nan")


def _dte_calendar(expiry: str, quote_time) -> int:
    exp_date = datetime.strptime(expiry, "%Y-%m-%d").date()
    if isinstance(quote_time, str):
        qd = pd.to_datetime(quote_time).date()
    else:
        qd = pd.to_datetime(quote_time).date()
    return max((exp_date - qd).days, 0)


def _atm_iv_by_expiry(chain: pd.DataFrame, spot: float) -> pd.DataFrame:
    """One row per expiry: [expiry, dte, atm_iv]."""
    out = []
    for expiry, grp in chain.groupby("expiry"):
        idx = (grp["strike"] - spot).abs().idxmin()
        atm_strike = grp.loc[idx, "strike"]
        near = grp[(grp["strike"] - atm_strike).abs() < 1e-6]
        ivs = near["implied_volatility"].replace(0, np.nan).dropna()
        if ivs.empty:
            continue
        atm_iv = float(ivs.mean())
        dte = _dte_calendar(expiry, grp["quote_time"].iloc[0])
        out.append(dict(expiry=expiry, dte=dte, atm_iv=atm_iv))
    df = pd.DataFrame(out)
    return df.sort_values("dte").reset_index(drop=True) if not df.empty else df


def _interp_variance(term: pd.DataFrame, target_days: int) -> tuple[float, bool]:
    """Returns (iv_at_target, extrapolated_flag)."""
    if term.empty:
        return float("nan"), True
    term = term[term["dte"] > 0]
    if term.empty:
        return float("nan"), True
    if target_days <= term["dte"].min():
        return float(term.iloc[0]["atm_iv"]), target_days < term["dte"].min()
    if target_days >= term["dte"].max():
        return float(term.iloc[-1]["atm_iv"]), target_days > term["dte"].max()
    below = term[term["dte"] <= target_days].iloc[-1]
    above = term[term["dte"] >= target_days].iloc[0]
    t1, t2 = float(below["dte"]), float(above["dte"])
    if t1 == t2:
        return float(below["atm_iv"]), False
    v1, v2 = below["atm_iv"] ** 2 * t1, above["atm_iv"] ** 2 * t2
    v_t = v1 + (v2 - v1) * (target_days - t1) / (t2 - t1)
    iv_t = np.sqrt(max(v_t, 0.0) / target_days)
    return float(iv_t), False


def summarize_ticker(ticker: str, chain: pd.DataFrame) -> dict:
    """chain: full multi-expiry option chain for one ticker (base.OPTION_CHAIN_COLUMNS)."""
    empty = dict(
        ticker=ticker, underlying_price=np.nan, atm_iv_30d=np.nan, atm_iv_60d=np.nan,
        atm_iv_30d_extrapolated=None, atm_iv_60d_extrapolated=None,
        term_slope_60_minus_30=np.nan, ref_expiry=None, ref_dte=np.nan,
        call_10pct_otm_strike=np.nan, call_10pct_otm_iv=np.nan, call_10pct_otm_premium_pct=np.nan,
        call_15pct_otm_strike=np.nan, call_15pct_otm_iv=np.nan, call_15pct_otm_premium_pct=np.nan,
        call_25delta_strike=np.nan, call_25delta_iv=np.nan,
        put_25delta_strike=np.nan, put_25delta_iv=np.nan, skew_25delta=np.nan,
        source=None, quote_time=None,
    )
    if chain is None or chain.empty:
        return empty

    spot = chain["underlying_price"].dropna().iloc[0] if chain["underlying_price"].notna().any() else np.nan
    quote_time = chain["quote_time"].iloc[0]
    source = chain["source"].iloc[0]
    if not spot or np.isnan(spot):
        return {**empty, "quote_time": quote_time, "source": source}

    term = _atm_iv_by_expiry(chain, spot)
    iv30, ex30 = _interp_variance(term, 30)
    iv60, ex60 = _interp_variance(term, 60)

    result = {**empty, "ticker": ticker, "underlying_price": float(spot),
              "atm_iv_30d": iv30, "atm_iv_60d": iv60,
              "atm_iv_30d_extrapolated": ex30, "atm_iv_60d_extrapolated": ex60,
              "term_slope_60_minus_30": (iv60 - iv30) if pd.notna(iv60) and pd.notna(iv30) else np.nan,
              "source": source, "quote_time": quote_time}

    if term.empty:
        return result

    ref_row = term.iloc[(term["dte"] - 30).abs().argsort().iloc[0]]
    ref_expiry, ref_dte = ref_row["expiry"], int(ref_row["dte"])
    result["ref_expiry"] = ref_expiry
    result["ref_dte"] = ref_dte

    ref_chain = chain[chain["expiry"] == ref_expiry]
    calls = ref_chain[ref_chain["option_type"] == "C"].copy()
    puts = ref_chain[ref_chain["option_type"] == "P"].copy()

    for pct, key in ((0.10, "10pct"), (0.15, "15pct")):
        target_strike = spot * (1 + pct)
        if calls.empty:
            continue
        idx = (calls["strike"] - target_strike).abs().idxmin()
        row = calls.loc[idx]
        prem = _mid_or_last(row)
        result[f"call_{key}_otm_strike"] = float(row["strike"])
        result[f"call_{key}_otm_iv"] = float(row["implied_volatility"]) if pd.notna(row["implied_volatility"]) else np.nan
        result[f"call_{key}_otm_premium_pct"] = (prem / spot * 100.0) if pd.notna(prem) else np.nan

    if not calls.empty and calls["delta"].notna().any():
        c = calls.dropna(subset=["delta"])
        idx = (c["delta"] - 0.25).abs().idxmin()
        row = c.loc[idx]
        result["call_25delta_strike"] = float(row["strike"])
        result["call_25delta_iv"] = float(row["implied_volatility"]) if pd.notna(row["implied_volatility"]) else np.nan

    if not puts.empty and puts["delta"].notna().any():
        p = puts.dropna(subset=["delta"])
        idx = (p["delta"] + 0.25).abs().idxmin()
        row = p.loc[idx]
        result["put_25delta_strike"] = float(row["strike"])
        result["put_25delta_iv"] = float(row["implied_volatility"]) if pd.notna(row["implied_volatility"]) else np.nan

    if pd.notna(result["call_25delta_iv"]) and pd.notna(result["put_25delta_iv"]):
        result["skew_25delta"] = result["put_25delta_iv"] - result["call_25delta_iv"]

    return result


# ---------------------------------------------------------------------------
# Standardised historical-IV row (added 2026-09-27 for the free-tier-API
# providers: marketdata_provider, eodhd_provider, massive_provider,
# databento_provider). Column contract shared by every
# data/options/iv_history/<source>_iv_daily.csv file.
# ---------------------------------------------------------------------------

STANDARD_IV_COLUMNS = ["date", "ticker", "iv30", "iv60", "iv_call_25d", "iv_put_25d",
                       "hv30", "source", "method"]


def standard_iv_row(date: str, ticker: str, chain: pd.DataFrame, source: str, method: str,
                    hv30: float = np.nan) -> dict:
    """Collapse one historical-date option chain (base.OPTION_CHAIN_COLUMNS,
    with implied_volatility/delta already populated -- either vendor-given or
    back-solved with base.bs_implied_vol) into the standard CSV row.
    `method` documents how IV was obtained: "direct" (vendor time-series),
    "vendor_contract_iv_interp" (vendor per-contract IV, our ATM/variance
    interpolation), "computed_from_chain" (IV back-solved from bid/ask mid),
    "computed_from_chain_close" (back-solved from daily close/last -- noisier)."""
    s = summarize_ticker(ticker, chain)
    return dict(
        date=date, ticker=ticker,
        iv30=s["atm_iv_30d"], iv60=s["atm_iv_60d"],
        iv_call_25d=s["call_25delta_iv"], iv_put_25d=s["put_25delta_iv"],
        hv30=hv30, source=source, method=method,
    )


def _project_root() -> "Path":
    from pathlib import Path
    return Path(__file__).resolve().parents[2]


def load_spot_series(ticker: str, start: str, end: str, prices_csv=None) -> pd.Series:
    """Daily close series (pd.Series indexed by Timestamp) for `ticker`.
    First tries the project's data/prices_close.csv (wide, date + one column
    per ticker), then falls back to yfinance (unofficial, may fail). Used to
    (a) pick ATM strikes on historical dates and (b) supply the spot to the
    Black-Scholes inversion for sources that don't return underlyingPrice.
    Pads 60 trading days before `start` so hv30 is defined from day one."""
    from pathlib import Path
    csv = Path(prices_csv) if prices_csv else _project_root() / "data" / "prices_close.csv"
    start_ts, end_ts = pd.Timestamp(start) - pd.Timedelta(days=90), pd.Timestamp(end)
    if csv.exists():
        wide = pd.read_csv(csv, parse_dates=["date"])
        if ticker in wide.columns:
            ser = wide.set_index("date")[ticker].dropna().astype(float)
            ser = ser[(ser.index >= start_ts) & (ser.index <= end_ts)]
            if not ser.empty:
                return ser
    import yfinance as yf  # only reached when the ticker isn't in prices_close.csv
    hist = yf.Ticker(ticker).history(start=start_ts.strftime("%Y-%m-%d"),
                                     end=(end_ts + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
                                     auto_adjust=False)
    if hist is None or hist.empty:
        return pd.Series(dtype=float)
    ser = hist["Close"].astype(float)
    ser.index = pd.to_datetime(ser.index).tz_localize(None).normalize()
    return ser


def spot_on(series: pd.Series, date) -> float:
    """Close on `date`, or the last close strictly before it if `date` is
    not a trading day in the series. NaN if nothing available."""
    if series is None or series.empty:
        return float("nan")
    ts = pd.Timestamp(date)
    sub = series[series.index <= ts]
    return float(sub.iloc[-1]) if not sub.empty else float("nan")


def realized_vol_30d(series: pd.Series, date, window: int = 21) -> float:
    """Annualised close-to-close realised vol over the `window` trading days
    ending on `date` (21 trading days ~ 30 calendar days). NaN if fewer than
    `window` returns available. This is the hv30 column of the standard row."""
    if series is None or series.empty:
        return float("nan")
    sub = series[series.index <= pd.Timestamp(date)].tail(window + 1)
    if len(sub) < window + 1:
        return float("nan")
    rets = np.log(sub / sub.shift(1)).dropna()
    return float(rets.std(ddof=1) * np.sqrt(252))
