"""
data_providers.yf_provider
==========================
Original code written for this project (OptionsTradingStrategies), using the
`yfinance` package (Apache-2.0 licensed, https://github.com/ranaroussi/yfinance).
No code was copied from any third-party repo for this file — it is a thin,
purpose-built wrapper around the yfinance public API, informed by earlier
usage in this same project (src/01_download_prices.py, src/02_earnings_yf.py).

Source: unofficial Yahoo Finance endpoints via the yfinance library.
Auth: none (no API key). Free, but undocumented/unofficial -> can break or
rate-limit without notice; do not hammer it (this module adds no retry loop
beyond yfinance's own, callers should add delay between tickers for bulk runs).

Capabilities
------------
get_daily_prices          : yes (adjusted OHLCV, full history back to IPO)
get_option_chain          : yes (ALL expirations, one HTTP call per expiry).
                            IV is Yahoo's own model output. No delta/gamma/
                            theta/vega from Yahoo directly -> we backfill
                            delta via Black-Scholes (base.bs_delta) using
                            Yahoo's IV, so the column is present but is a
                            *derived* delta, not exchange-quoted.
get_iv_history            : NO. Yahoo only ever exposes the CURRENT option
                            chain; there is no historical option chain or
                            historical IV endpoint in yfinance / Yahoo's
                            unofficial API. Raises NotImplementedError.
get_earnings_dates        : yes, via Ticker.get_earnings_dates() (includes
                            trailing surprise history + up to 1 upcoming date).
get_consensus_estimates   : yes, via Ticker.earnings_estimate /
                            Ticker.revenue_estimate / Ticker.eps_trend
                            (current analyst consensus + 7/30/60/90-day-ago
                            trend columns; NOT a full historical time series).
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import yfinance as yf

from .base import (
    OPTION_CHAIN_COLUMNS, bs_delta, empty_daily_prices, empty_option_chain,
    now_utc_iso,
)

RISK_FREE_RATE = 0.045  # approx short-term T-bill yield; only used for derived delta


class Provider:
    name = "yfinance"

    # ---------------------------------------------------------------- prices
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        frames = []
        for t in tickers:
            df = self._fetch_one(t, start, end)
            if df is None or df.empty:
                continue
            df = df.copy()
            df.index = pd.to_datetime(df.index).tz_localize(None) if df.index.tz is not None else pd.to_datetime(df.index)
            df["ticker"] = t
            df.index.name = "date"
            frames.append(df.reset_index())
        if not frames:
            return empty_daily_prices()
        long = pd.concat(frames, ignore_index=True)
        long["date"] = pd.to_datetime(long["date"]).dt.tz_localize(None)
        long = long.rename(columns=str.lower)
        return long[["date", "ticker", "open", "high", "low", "close", "volume"]].sort_values(
            ["ticker", "date"]).reset_index(drop=True)

    @staticmethod
    def _fetch_one(t: str, start: str, end: str, retries: int = 3) -> pd.DataFrame | None:
        for i in range(retries):
            try:
                df = yf.download(t, start=start, end=end, auto_adjust=True, progress=False)
                if len(df):
                    df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
                    return df
            except Exception as e:
                print(f"[yf_provider] {t} download err: {e}", file=sys.stderr)
            try:
                df = yf.Ticker(t).history(start=start, end=end, auto_adjust=True)
                if len(df):
                    return df
            except Exception as e:
                print(f"[yf_provider] {t} history err: {e}", file=sys.stderr)
            time.sleep(2)
        return None

    # ------------------------------------------------------------ option chain
    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        tk = yf.Ticker(ticker)
        try:
            expiries = tk.options
        except Exception as e:
            print(f"[yf_provider] {ticker} options list err: {e}", file=sys.stderr)
            return empty_option_chain()
        if expiry is not None:
            expiries = [e for e in expiries if e == expiry]
        if not expiries:
            return empty_option_chain()

        try:
            underlying_price = tk.fast_info.get("lastPrice") or tk.fast_info.get("last_price")
        except Exception:
            underlying_price = None
        if underlying_price is None:
            try:
                underlying_price = tk.history(period="1d")["Close"].iloc[-1]
            except Exception:
                underlying_price = float("nan")

        quote_time = now_utc_iso()
        rows = []
        for exp in expiries:
            try:
                chain = tk.option_chain(exp)
            except Exception as e:
                print(f"[yf_provider] {ticker} {exp} chain err: {e}", file=sys.stderr)
                continue
            t_years = max((datetime.strptime(exp, "%Y-%m-%d") - datetime.now()).days, 0) / 365.0
            for df, is_call, label in ((chain.calls, True, "C"), (chain.puts, False, "P")):
                if df is None or df.empty:
                    continue
                for _, r in df.iterrows():
                    iv = float(r.get("impliedVolatility", np.nan))
                    strike = float(r.get("strike", np.nan))
                    delta = bs_delta(underlying_price, strike, t_years, iv, is_call, r=RISK_FREE_RATE) \
                        if underlying_price and iv and iv > 0 else float("nan")
                    rows.append(dict(
                        ticker=ticker, expiry=exp, strike=strike, option_type=label,
                        bid=float(r.get("bid", np.nan)), ask=float(r.get("ask", np.nan)),
                        last=float(r.get("lastPrice", np.nan)),
                        volume=r.get("volume", np.nan), open_interest=r.get("openInterest", np.nan),
                        implied_volatility=iv, delta=delta, gamma=np.nan, vega=np.nan, theta=np.nan,
                        underlying_price=underlying_price, quote_time=quote_time, source="yfinance",
                    ))
        if not rows:
            return empty_option_chain()
        return pd.DataFrame(rows, columns=OPTION_CHAIN_COLUMNS)

    # ------------------------------------------------------------- iv history
    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        """Yahoo/yfinance exposes only the current option chain snapshot.
        There is no endpoint (official or unofficial) for historical option
        chains or historical implied volatility. Always raises."""
        raise NotImplementedError(
            "yfinance/Yahoo has no historical option chain or IV endpoint; "
            "only the current chain is available (see get_option_chain)."
        )

    # ------------------------------------------------------------ earnings
    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        tk = yf.Ticker(ticker)
        try:
            ed = tk.get_earnings_dates(limit=40)
        except Exception as e:
            print(f"[yf_provider] {ticker} earnings_dates err: {e}", file=sys.stderr)
            return pd.DataFrame(columns=["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"])
        if ed is None or ed.empty:
            return pd.DataFrame(columns=["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"])
        ed = ed.reset_index().rename(columns={
            "Earnings Date": "earnings_date", "EPS Estimate": "eps_estimate",
            "Reported EPS": "eps_actual", "Surprise(%)": "surprise_pct",
        })
        ed["ticker"] = ticker
        return ed[["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"]]

    # --------------------------------------------------------- consensus est.
    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        """Current analyst consensus (yfinance `earnings_estimate` +
        `revenue_estimate`, joined on period). Columns:
        period (e.g. '0q','+1q','0y','+1y'), eps_avg, eps_low, eps_high,
        eps_num_analysts, eps_growth, revenue_avg, revenue_low, revenue_high,
        revenue_growth. This is a CURRENT snapshot only -- yfinance also
        exposes `eps_trend` (7/30/60/90 days ago) if you need a crude
        estimate-revision signal, but not a true historical time series."""
        tk = yf.Ticker(ticker)
        try:
            eps = tk.earnings_estimate
            rev = tk.revenue_estimate
        except Exception as e:
            print(f"[yf_provider] {ticker} consensus err: {e}", file=sys.stderr)
            return pd.DataFrame()
        if eps is None or rev is None or eps.empty or rev.empty:
            return pd.DataFrame()
        eps = eps.rename(columns={"avg": "eps_avg", "low": "eps_low", "high": "eps_high",
                                   "numberOfAnalysts": "eps_num_analysts", "growth": "eps_growth"})
        rev = rev.rename(columns={"avg": "revenue_avg", "low": "revenue_low", "high": "revenue_high",
                                   "growth": "revenue_growth"})
        out = eps.join(rev[["revenue_avg", "revenue_low", "revenue_high", "revenue_growth"]], how="outer")
        out = out.reset_index().rename(columns={"index": "period", "period": "period"})
        out.insert(0, "ticker", ticker)
        return out
