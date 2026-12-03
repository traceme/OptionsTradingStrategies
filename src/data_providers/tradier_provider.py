"""
data_providers.tradier_provider
================================
Original code written for this project (OptionsTradingStrategies). No code
copied from OpenBB's `openbb_tradier` provider (AGPL-3.0) or any other
third-party client -- this module talks directly to Tradier's public
brokerage-API market-data endpoints, using knowledge of the endpoint shapes
gained from reading OpenBB's (AGPL) implementation and Tradier's own public
docs (https://documentation.tradier.com/brokerage-api/markets/get-options-chains)
purely as *reference for the wire format*, not as source to copy.

Source: Tradier Brokerage API (https://tradier.com), sandbox or live.
Auth: REQUIRES a free API token. Sign up at https://tradier.com (no credit
card for a sandbox/developer account), create an application at
https://dash.tradier.com/login?redirect=settings.api, request a sandbox
access token. Set env vars:
    TRADIER_API_KEY=<your token>
    TRADIER_ACCOUNT_TYPE=sandbox   # or "live" if you have a funded brokerage account
Rate limits are enforced per-minute (returned in X-Ratelimit-* response
headers); exact caps vary by endpoint category and account type -- check
those headers rather than hard-coding a number here.

Why this channel matters: Tradier is the only free-to-register source in
this package that returns EXCHANGE/vendor-COMPUTED greeks and IV (delta,
gamma, theta, vega, rho, mid/bid/ask IV) per contract -- computed by ORATS
and refreshed ~hourly -- rather than a value we'd have to back out with our
own Black-Scholes solver. It is still a CURRENT snapshot only.

Capabilities
------------
get_daily_prices        : yes. `/v1/markets/history` gives EOD OHLCV, several
                          years back, no separate key/paywall beyond having
                          any Tradier token. Good backup to yfinance.
get_option_chain        : yes. One call to list expirations
                          (`/v1/markets/options/expirations`), then one call
                          per expiration with `greeks=true`
                          (`/v1/markets/options/chains`). Real ORATS iv/greeks.
get_iv_history          : NO. Tradier's market-data API has no historical
                          greeks/IV endpoint -- greeks are only ever "as of
                          now" (updated hourly). Raises NotImplementedError.
get_earnings_dates      : NO. Tradier's "Corporate Calendar" / fundamentals
                          endpoints are a separate beta/add-on product, not
                          confirmed free-forever; not implemented here to
                          avoid silently depending on something that may
                          require extra fees. Raises NotImplementedError.
get_consensus_estimates : NO. Same reasoning as above. Raises
                          NotImplementedError.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd
import requests

from .base import (
    OPTION_CHAIN_COLUMNS, empty_daily_prices, empty_option_chain, now_utc_iso,
)

SANDBOX_URL = "https://sandbox.tradier.com/v1/markets/"
LIVE_URL = "https://api.tradier.com/v1/markets/"


class Provider:
    name = "tradier"

    def __init__(self):
        self._api_key = os.getenv("TRADIER_API_KEY", "")
        account_type = os.getenv("TRADIER_ACCOUNT_TYPE", "sandbox").strip().lower()
        self._base_url = LIVE_URL if account_type == "live" else SANDBOX_URL

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}

    def _require_key(self):
        if not self._api_key:
            raise RuntimeError(
                "TRADIER_API_KEY not set. Sign up (free) at https://tradier.com, "
                "create an app at https://dash.tradier.com/login?redirect=settings.api, "
                "request a sandbox token, then `export TRADIER_API_KEY=...`."
            )

    # ---------------------------------------------------------------- prices
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        self._require_key()
        frames = []
        for t in tickers:
            try:
                resp = requests.get(
                    f"{self._base_url}history",
                    params={"symbol": t, "interval": "daily", "start": start, "end": end},
                    headers=self._headers(), timeout=20,
                )
                resp.raise_for_status()
                payload = resp.json()
            except Exception as e:
                print(f"[tradier_provider] {t} history err: {e}", file=sys.stderr)
                continue
            history = (payload or {}).get("history")
            if not history or not isinstance(history.get("day"), list):
                continue
            df = pd.DataFrame(history["day"])
            if df.empty:
                continue
            df["ticker"] = t
            df = df.rename(columns={"date": "date"})
            frames.append(df[["date", "ticker", "open", "high", "low", "close", "volume"]])
        if not frames:
            return empty_daily_prices()
        long = pd.concat(frames, ignore_index=True)
        long["date"] = pd.to_datetime(long["date"])
        return long.sort_values(["ticker", "date"]).reset_index(drop=True)

    # ------------------------------------------------------------ option chain
    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        self._require_key()
        try:
            resp = requests.get(
                f"{self._base_url}options/expirations",
                params={"symbol": ticker, "includeAllRoots": "true", "strikes": "false"},
                headers=self._headers(), timeout=20,
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            print(f"[tradier_provider] {ticker} expirations err: {e}", file=sys.stderr)
            return empty_option_chain()

        exp_block = (payload or {}).get("expirations")
        expirations = exp_block.get("date") if exp_block else None
        if isinstance(expirations, str):
            expirations = [expirations]
        if not expirations:
            return empty_option_chain()
        if expiry is not None:
            expirations = [e for e in expirations if e == expiry]

        underlying_price = float("nan")
        try:
            q = requests.get(
                f"{self._base_url}quotes", params={"symbols": ticker},
                headers=self._headers(), timeout=20,
            )
            q.raise_for_status()
            quotes = q.json().get("quotes", {}).get("quote")
            if isinstance(quotes, list):
                quotes = quotes[0] if quotes else None
            if quotes:
                underlying_price = quotes.get("last", float("nan"))
        except Exception as e:
            print(f"[tradier_provider] {ticker} quote err: {e}", file=sys.stderr)

        quote_time = now_utc_iso()
        rows = []
        for exp in expirations:
            try:
                resp = requests.get(
                    f"{self._base_url}options/chains",
                    params={"symbol": ticker, "expiration": exp, "greeks": "true"},
                    headers=self._headers(), timeout=20,
                )
                resp.raise_for_status()
                chain = resp.json()
            except Exception as e:
                print(f"[tradier_provider] {ticker} {exp} chain err: {e}", file=sys.stderr)
                continue
            opt_block = (chain or {}).get("options")
            options = opt_block.get("option") if opt_block else None
            if not options:
                continue
            if isinstance(options, dict):
                options = [options]
            for o in options:
                greeks = o.get("greeks") or {}
                rows.append(dict(
                    ticker=ticker.upper(), expiry=exp, strike=o.get("strike", np.nan),
                    option_type="C" if o.get("option_type") == "call" else "P",
                    bid=o.get("bid", np.nan), ask=o.get("ask", np.nan), last=o.get("last", np.nan),
                    volume=o.get("volume", np.nan), open_interest=o.get("open_interest", np.nan),
                    implied_volatility=greeks.get("mid_iv", np.nan),
                    delta=greeks.get("delta", np.nan), gamma=greeks.get("gamma", np.nan),
                    vega=greeks.get("vega", np.nan), theta=greeks.get("theta", np.nan),
                    underlying_price=underlying_price, quote_time=quote_time, source="tradier",
                ))
        if not rows:
            return empty_option_chain()
        return pd.DataFrame(rows, columns=OPTION_CHAIN_COLUMNS)

    # ------------------------------------------------------------- iv history
    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError(
            "Tradier's market-data API has no historical greeks/IV endpoint -- "
            "greeks (delta/gamma/theta/vega/IV, computed by ORATS) are only "
            "available as a current snapshot, refreshed hourly, via get_option_chain()."
        )

    # ------------------------------------------------------------ earnings
    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError(
            "Not implemented: Tradier's corporate-calendar/fundamentals endpoints "
            "are a separate product from core market data and their free-tier "
            "status is not confirmed. Use yf_provider or sec_edgar_provider instead."
        )

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError(
            "Not implemented: Tradier does not expose analyst consensus estimates "
            "in its core (non-fundamentals-addon) market-data API."
        )
