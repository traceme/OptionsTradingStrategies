"""
data_providers.base
====================
Original code written for this project (OptionsTradingStrategies).

Common interface every provider module in this package implements, plus a
few small shared helpers (Black-Scholes delta, since several free option
data sources give IV but not delta).

Every provider exposes a module-level class named `Provider` with these
methods (all take/return plain pandas DataFrames so callers don't need to
import provider-specific types):

    get_daily_prices(tickers: list[str], start: str, end: str) -> pd.DataFrame
        Long-format OHLCV: columns [date, ticker, open, high, low, close, volume].

    get_option_chain(ticker: str, expiry: str | None = None) -> pd.DataFrame
        One row per contract: columns
        [ticker, expiry, strike, option_type, bid, ask, last, volume,
         open_interest, implied_volatility, delta, gamma, vega, theta,
         underlying_price, quote_time, source].
        If expiry is None, return ALL available expirations.

    get_iv_history(ticker: str, start: str, end: str) -> pd.DataFrame
        Historical implied-volatility time series (e.g. 30d/60d ATM IV).
        Columns: [date, ticker, iv_30d, iv_60d, ...] (provider-specific).
        MUST raise NotImplementedError with a docstring-documented reason
        if the provider cannot supply this for free.

    get_earnings_dates(ticker: str) -> pd.DataFrame
        Columns: [ticker, earnings_date, eps_estimate, eps_actual, surprise_pct].

    get_consensus_estimates(ticker: str) -> pd.DataFrame
        Forward EPS/revenue consensus. Columns vary; document in each
        provider's docstring. Raise NotImplementedError if unavailable free.

None of these methods should raise on "no data for this symbol" — return an
empty DataFrame with the right columns. They SHOULD raise on network/auth
failure (caller decides fallback / retry).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

try:
    from scipy.stats import norm
except ImportError:  # pragma: no cover - scipy is in the approved package list
    norm = None


OPTION_CHAIN_COLUMNS = [
    "ticker", "expiry", "strike", "option_type", "bid", "ask", "last",
    "volume", "open_interest", "implied_volatility", "delta", "gamma",
    "vega", "theta", "underlying_price", "quote_time", "source",
]

DAILY_PRICE_COLUMNS = ["date", "ticker", "open", "high", "low", "close", "volume"]

EARNINGS_COLUMNS = ["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"]


def empty_option_chain() -> pd.DataFrame:
    return pd.DataFrame(columns=OPTION_CHAIN_COLUMNS)


def empty_daily_prices() -> pd.DataFrame:
    return pd.DataFrame(columns=DAILY_PRICE_COLUMNS)


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def bs_delta(spot: float, strike: float, t_years: float, iv: float, is_call: bool,
             r: float = 0.045, q: float = 0.0) -> float:
    """Black-Scholes delta. Used to backfill delta for sources (e.g. yfinance)
    that give implied_volatility but not greeks. r=risk-free rate (approx
    current T-bill yield), q=dividend yield (0 by default; good enough for
    a delta estimate used only for skew bucketing, not for hedging)."""
    if norm is None or t_years <= 0 or iv <= 0 or spot <= 0 or strike <= 0:
        return float("nan")
    d1 = (math.log(spot / strike) + (r - q + 0.5 * iv * iv) * t_years) / (iv * math.sqrt(t_years))
    if is_call:
        return math.exp(-q * t_years) * norm.cdf(d1)
    return math.exp(-q * t_years) * (norm.cdf(d1) - 1.0)


def bs_price(spot: float, strike: float, t_years: float, iv: float, is_call: bool,
             r: float = 0.045, q: float = 0.0) -> float:
    """Black-Scholes(-Merton) European option price. Companion to bs_delta();
    used by bs_implied_vol() to back IV out of a historical option price for
    sources that store prices but not IV (marketdata.app historical chains,
    Polygon/Massive option aggregates, Databento OPRA ohlcv)."""
    if norm is None or t_years <= 0 or iv <= 0 or spot <= 0 or strike <= 0:
        return float("nan")
    sq = iv * math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * iv * iv) * t_years) / sq
    d2 = d1 - sq
    if is_call:
        return spot * math.exp(-q * t_years) * norm.cdf(d1) - strike * math.exp(-r * t_years) * norm.cdf(d2)
    return strike * math.exp(-r * t_years) * norm.cdf(-d2) - spot * math.exp(-q * t_years) * norm.cdf(-d1)


def bs_implied_vol(price: float, spot: float, strike: float, t_years: float, is_call: bool,
                   r: float = 0.045, q: float = 0.0, lo: float = 1e-4, hi: float = 5.0) -> float:
    """Invert bs_price() for IV with a bracketing root-finder (scipy brentq).
    Returns NaN when the price is outside the no-arbitrage band (below
    intrinsic / above spot), when t<=0, or when no root exists in
    [lo, hi] -- callers should drop NaNs rather than treat them as zero IV.
    Same r/q conventions as bs_delta() (r ~ T-bill, q=0 unless caller knows
    the dividend yield)."""
    if norm is None or t_years <= 0 or spot <= 0 or strike <= 0 or price is None:
        return float("nan")
    if not (price == price) or price <= 0:  # NaN or non-positive
        return float("nan")
    try:
        from scipy.optimize import brentq
    except ImportError:  # pragma: no cover
        return float("nan")
    f = lambda sig: bs_price(spot, strike, t_years, sig, is_call, r, q) - price
    try:
        f_lo, f_hi = f(lo), f(hi)
    except (ValueError, ZeroDivisionError, OverflowError):
        return float("nan")
    if f_lo > 0 or f_hi < 0 or not (f_lo == f_lo and f_hi == f_hi):
        return float("nan")
    try:
        return float(brentq(f, lo, hi, xtol=1e-6, maxiter=200))
    except (ValueError, RuntimeError):
        return float("nan")


def parse_option_symbol_osi(symbol: str) -> dict:
    """Parse an OCC/OSI-style option symbol, e.g. 'NVDA260928C00120000' or
    'NVDA  260928C00120000' -> dict(root, expiry='2026-09-28', option_type='C',
    strike=120.0). Used by cboe_provider (CBOE's 'option' field uses this
    format without the space-padding)."""
    s = symbol.strip().replace(" ", "")
    # find first digit that starts the 6-digit date
    i = 0
    while i < len(s) and not s[i].isdigit():
        i += 1
    root = s[:i]
    rest = s[i:]
    yy, mm, dd = rest[0:2], rest[2:4], rest[4:6]
    cp = rest[6]
    strike_raw = rest[7:]
    strike = int(strike_raw) / 1000.0 if strike_raw else float("nan")
    year = 2000 + int(yy)
    expiry = f"{year:04d}-{mm}-{dd}"
    return dict(root=root, expiry=expiry, option_type=cp, strike=strike)


@dataclass
class ProviderMeta:
    name: str
    requires_api_key: bool
    free_tier_notes: str
    has_option_chain: bool
    has_iv_history: bool
    source_paths: list = field(default_factory=list)
