"""
data_providers.alpha_vantage_provider
======================================
Adapted from TradingAgents (Apache License 2.0), specifically
`tradingagents/dataflows/alpha_vantage_stock.py` and
`alpha_vantage_common.py`, https://github.com/TauricResearch/TradingAgents
Copyright (c) TauricResearch contributors. Licensed under the Apache
License, Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0).
This file re-implements (does not verbatim-copy) the `TIME_SERIES_DAILY_
ADJUSTED` request/CSV-filter pattern from that project, dropping its
`.errors` module dependency and LLM-agent framework coupling so it runs
standalone; adds EARNINGS / EARNINGS_CALENDAR calls (not present upstream)
and the HISTORICAL_OPTIONS capability note below.

Source: Alpha Vantage REST API (https://www.alphavantage.co).
Auth: REQUIRES a free API key (https://www.alphavantage.co/support/#api-key,
no credit card). Set env var ALPHA_VANTAGE_API_KEY.
Free tier rate limit (as of 2026): 25 requests/DAY (Alpha Vantage cut this
down from a much higher historical limit) -- with 12 tickers this is not
enough for daily-refresh use; treat as an occasional cross-check channel,
not a primary daily-batch source.

IMPORTANT -- historical options / historical IV:
Alpha Vantage DOES document a `HISTORICAL_OPTIONS` function
(function=HISTORICAL_OPTIONS&symbol=...&date=...) that returns a full
option chain with implied volatility and greeks (delta/gamma/theta/vega/rho)
for a specific historical date, going back 15+ years -- this would be
exactly what this project needs. However, per Alpha Vantage's own
documentation (verified 2026-09-27): "this is a premium API function.
Subscribe to any of the premium membership plans to unlock historical
options data." It is NOT available on the free tier. get_option_chain and
get_iv_history below both raise NotImplementedError for this reason --
do not enable them without a paid Alpha Vantage plan.

Capabilities
------------
get_daily_prices        : yes. TIME_SERIES_DAILY_ADJUSTED, CSV datatype,
                          filtered to [start, end]. Burns 1 of your 25
                          daily requests per ticker.
get_option_chain        : NO (premium-only, see above). Raises NotImplementedError.
get_iv_history          : NO (premium-only, see above). Raises NotImplementedError.
get_earnings_dates      : yes. Combines EARNINGS (historical reported
                          quarters: reportedEPS/estimatedEPS/surprisePercentage)
                          with EARNINGS_CALENDAR (upcoming confirmed date,
                          if any, for this symbol).
get_consensus_estimates : NO. Alpha Vantage's free tier has no forward-
                          looking EPS/revenue consensus-by-period endpoint
                          (OVERVIEW has a couple of single-point figures
                          like AnalystTargetPrice, not a real estimates
                          time series). Raises NotImplementedError.
"""

from __future__ import annotations

import os
import sys
from io import StringIO

import pandas as pd
import requests

from .base import empty_daily_prices

API_URL = "https://www.alphavantage.co/query"


class Provider:
    name = "alpha_vantage"

    def __init__(self):
        self._api_key = os.getenv("ALPHA_VANTAGE_API_KEY", "")

    def _require_key(self):
        if not self._api_key:
            raise RuntimeError(
                "ALPHA_VANTAGE_API_KEY not set. Get a free key at "
                "https://www.alphavantage.co/support/#api-key then "
                "`export ALPHA_VANTAGE_API_KEY=...`."
            )

    def _request(self, function: str, params: dict) -> requests.Response:
        self._require_key()
        query = {"function": function, "apikey": self._api_key, **params}
        resp = requests.get(API_URL, params=query, timeout=30)
        resp.raise_for_status()
        return resp

    # ---------------------------------------------------------------- prices
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        frames = []
        for t in tickers:
            try:
                resp = self._request("TIME_SERIES_DAILY_ADJUSTED", {
                    "symbol": t, "outputsize": "full", "datatype": "csv",
                })
                text = resp.text
                if text.lstrip().startswith("{"):
                    print(f"[alpha_vantage_provider] {t}: {text[:200]}", file=sys.stderr)
                    continue
                df = pd.read_csv(StringIO(text))
            except Exception as e:
                print(f"[alpha_vantage_provider] {t} daily err: {e}", file=sys.stderr)
                continue
            if df.empty:
                continue
            df.columns = [c.lower() for c in df.columns]
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            df = df[(df["timestamp"] >= start) & (df["timestamp"] <= end)]
            df["ticker"] = t.upper()
            df = df.rename(columns={"timestamp": "date", "adjusted_close": "close"})
            frames.append(df[["date", "ticker", "open", "high", "low", "close", "volume"]])
        if not frames:
            return empty_daily_prices()
        long = pd.concat(frames, ignore_index=True)
        return long.sort_values(["ticker", "date"]).reset_index(drop=True)

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError(
            "Alpha Vantage's HISTORICAL_OPTIONS function (full chain + IV + "
            "greeks, 15+ years back) is a PREMIUM-only feature -- confirmed "
            "in AV's own docs ('Subscribe to any of the premium membership "
            "plans to unlock historical options data'). Not usable on the "
            "free tier this project targets."
        )

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError(
            "Same as get_option_chain: HISTORICAL_OPTIONS (the only AV "
            "endpoint with IV/greeks) requires a paid Alpha Vantage plan."
        )

    # ------------------------------------------------------------ earnings
    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        rows = []
        try:
            resp = self._request("EARNINGS", {"symbol": ticker})
            data = resp.json()
        except Exception as e:
            print(f"[alpha_vantage_provider] {ticker} EARNINGS err: {e}", file=sys.stderr)
            data = {}
        for q in data.get("quarterlyEarnings", []):
            rows.append(dict(
                ticker=ticker.upper(),
                earnings_date=q.get("reportedDate"),
                eps_estimate=q.get("estimatedEPS"),
                eps_actual=q.get("reportedEPS"),
                surprise_pct=q.get("surprisePercentage"),
            ))

        try:
            resp = self._request("EARNINGS_CALENDAR", {"symbol": ticker, "horizon": "3month"})
            df_cal = pd.read_csv(StringIO(resp.text))
            for _, r in df_cal.iterrows():
                rows.append(dict(
                    ticker=ticker.upper(), earnings_date=r.get("reportDate"),
                    eps_estimate=r.get("estimate"), eps_actual=None, surprise_pct=None,
                ))
        except Exception as e:
            print(f"[alpha_vantage_provider] {ticker} EARNINGS_CALENDAR err: {e}", file=sys.stderr)

        if not rows:
            return pd.DataFrame(columns=["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"])
        out = pd.DataFrame(rows).drop_duplicates(subset=["ticker", "earnings_date"])
        out["earnings_date"] = pd.to_datetime(out["earnings_date"], errors="coerce")
        return out.dropna(subset=["earnings_date"]).sort_values("earnings_date").reset_index(drop=True)

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError(
            "Alpha Vantage's free tier has no forward EPS/revenue "
            "consensus-by-period endpoint (only trailing OVERVIEW fields "
            "and the retrospective EARNINGS estimate-vs-actual used by "
            "get_earnings_dates)."
        )
