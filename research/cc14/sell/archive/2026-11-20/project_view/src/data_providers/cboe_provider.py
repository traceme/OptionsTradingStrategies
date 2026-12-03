"""
data_providers.cboe_provider
=============================
Original code written for this project (OptionsTradingStrategies). No code
copied from the OpenBB Platform's `openbb_cboe` provider or from
FinceptTerminal's `cboe_data.py` (both AGPL-3.0) -- this module talks
directly to CBOE's public "delayed quotes" JSON endpoint, which is
undocumented but widely known/used (same endpoint those AGPL projects call).
Endpoint discovered/verified independently against
https://cdn.cboe.com/api/global/delayed_quotes/options/{SYMBOL}.json
during development of this module (2026-09-27).

Source: CBOE public delayed-quotes API (15-minute delayed for most names).
Terms: cboe.com website terms -- personal, non-commercial use, no redistribution;
attribute "Cboe Global Markets". Fetched during development 2026-09-27.
Auth: none. Follow the 307 redirect (cdn.cboe.com -> cdn-api.cboe.com). A descriptive
research User-Agent is sufficient (verified 2026-09-27: HTTP 200 for
delayed_quotes/options/QQQ.json with "OptionsTradingStrategies-research/1.0";
the earlier browser-imitating UA was removed by verify_iv_master.py).

Capabilities
------------
get_daily_prices        : NO. This endpoint only returns the current
                          underlying quote (open/high/low/close/prev_close
                          for TODAY), not a historical daily series.
                          Raises NotImplementedError.
get_option_chain        : YES -- and uniquely among the free sources here,
                          CBOE's JSON already includes CBOE-computed
                          delta/gamma/vega/theta/rho/iv per contract (no
                          Black-Scholes backfill needed), plus a ready-made
                          `iv30` (30-day at-the-money-ish IV index) for the
                          underlying. Covers ALL listed expirations in one
                          HTTP call (much cheaper than yfinance's
                          one-call-per-expiry).
get_iv_history          : NO. The delayed-quotes endpoint is snapshot-only;
                          CBOE's actual historical IV / historical options
                          product is CBOE DataShop, which is paid. Raises
                          NotImplementedError.
get_earnings_dates      : NO. Not exposed by this endpoint. Raises
                          NotImplementedError.
get_consensus_estimates : NO. Not exposed by this endpoint. Raises
                          NotImplementedError.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd
import requests

from .base import OPTION_CHAIN_COLUMNS, empty_option_chain, now_utc_iso, parse_option_symbol_osi

BASE_URL = "https://cdn.cboe.com/api/global/delayed_quotes/options/{symbol}.json"
HEADERS = {"User-Agent": "OptionsTradingStrategies-research/1.0 (personal research; contact via GitHub)"}


class Provider:
    name = "cboe"

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError(
            "CBOE's free delayed-quotes endpoint only returns today's OHLC for "
            "the underlying, not a historical daily series. Use yf_provider or "
            "fmp_provider for daily prices."
        )

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        url = BASE_URL.format(symbol=ticker.upper())
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            print(f"[cboe_provider] {ticker} fetch err: {e}", file=sys.stderr)
            return empty_option_chain()

        data = payload.get("data", {})
        options = data.get("options", [])
        underlying_price = data.get("current_price", np.nan)
        quote_time = payload.get("timestamp", now_utc_iso())

        rows = []
        for opt in options:
            parsed = parse_option_symbol_osi(opt.get("option", ""))
            if not parsed.get("root"):
                continue
            if expiry is not None and parsed["expiry"] != expiry:
                continue
            rows.append(dict(
                ticker=ticker.upper(), expiry=parsed["expiry"], strike=parsed["strike"],
                option_type=parsed["option_type"],
                bid=opt.get("bid", np.nan), ask=opt.get("ask", np.nan),
                last=opt.get("last_trade_price", np.nan),
                volume=opt.get("volume", np.nan), open_interest=opt.get("open_interest", np.nan),
                implied_volatility=opt.get("iv", np.nan), delta=opt.get("delta", np.nan),
                gamma=opt.get("gamma", np.nan), vega=opt.get("vega", np.nan),
                theta=opt.get("theta", np.nan),
                underlying_price=underlying_price, quote_time=quote_time, source="cboe",
            ))
        if not rows:
            return empty_option_chain()
        return pd.DataFrame(rows, columns=OPTION_CHAIN_COLUMNS)

    def get_underlying_iv30(self, ticker: str) -> dict:
        """Extra (non-interface) helper: CBOE's own 30-day IV index for the
        underlying, straight from the JSON (`iv30`), with no calculation
        needed on our side. Returns {} on failure."""
        url = BASE_URL.format(symbol=ticker.upper())
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            data = resp.json().get("data", {})
        except Exception as e:
            print(f"[cboe_provider] {ticker} iv30 fetch err: {e}", file=sys.stderr)
            return {}
        return {
            "ticker": ticker.upper(),
            "current_price": data.get("current_price"),
            "iv30": data.get("iv30"),
            "iv30_change": data.get("iv30_change"),
        }

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError(
            "CBOE's free delayed-quotes API has no historical endpoint. "
            "Historical IV / historical options from CBOE requires the paid "
            "CBOE DataShop product."
        )

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("CBOE delayed-quotes endpoint does not expose earnings dates.")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("CBOE delayed-quotes endpoint does not expose analyst estimates.")
