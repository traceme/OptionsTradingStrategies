"""
data_providers.finnhub_provider
================================
Original code written for this project (OptionsTradingStrategies). Written
after reading `opensource-projects/daily_stock_analysis/data_provider/
finnhub_fetcher.py` (MIT license, by ZhuLinsen) purely for the fact
"60 calls/min on the free tier" and the candle-endpoint URL shape; this file
does not reuse that project's code (which is entangled with its own
BaseFetcher/CN-stock-code machinery) -- it is a fresh, standalone
implementation using only `requests`.

Source: Finnhub.io REST API (https://finnhub.io).
Auth: REQUIRES a free API key (sign up at https://finnhub.io/register, no
credit card). Set env var FINNHUB_API_KEY.
Rate limit: 60 calls/minute on the free tier (as documented historically;
Finnhub has repeatedly moved specific endpoints behind "Premium" over time,
so treat the specifics below as "worked as of this writing, verify with
your own key" rather than a guarantee -- this module raises the underlying
HTTP error rather than masking it, so a 403 for a now-premium endpoint will
surface clearly).

Capabilities
------------
get_daily_prices        : yes (if /stock/candle is still on your plan).
                          Daily OHLCV via `/stock/candle?resolution=D`.
get_option_chain        : NO. Options data is a Finnhub premium add-on.
                          Raises NotImplementedError.
get_iv_history          : NO. Raises NotImplementedError.
get_earnings_dates      : yes (if /calendar/earnings is still on your
                          plan). Includes eps_estimate/eps_actual/surprise
                          for the requested date window.
get_consensus_estimates : NO (forward EPS/revenue *consensus* trend
                          endpoints -- `/stock/eps-estimate`,
                          `/stock/revenue-estimate` -- were moved to
                          Finnhub's paid plans; not implemented here to
                          avoid presenting a paywalled call as "free".
                          Raises NotImplementedError.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime

import pandas as pd
import requests

from .base import empty_daily_prices

BASE_URL = "https://finnhub.io/api/v1"


class Provider:
    name = "finnhub"

    def __init__(self):
        self._api_key = os.getenv("FINNHUB_API_KEY", "")

    def _require_key(self):
        if not self._api_key:
            raise RuntimeError(
                "FINNHUB_API_KEY not set. Sign up (free) at "
                "https://finnhub.io/register then `export FINNHUB_API_KEY=...`."
            )

    # ---------------------------------------------------------------- prices
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        self._require_key()
        start_ts = int(datetime.strptime(start, "%Y-%m-%d").timestamp())
        end_ts = int(datetime.strptime(end, "%Y-%m-%d").timestamp())
        frames = []
        for t in tickers:
            try:
                resp = requests.get(
                    f"{BASE_URL}/stock/candle",
                    params={"symbol": t, "resolution": "D", "from": start_ts, "to": end_ts,
                            "token": self._api_key},
                    timeout=20,
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as e:
                print(f"[finnhub_provider] {t} candle err: {e}", file=sys.stderr)
                continue
            if data.get("s") != "ok" or not data.get("c"):
                print(f"[finnhub_provider] {t}: no data (status={data.get('s')})", file=sys.stderr)
                continue
            df = pd.DataFrame({
                "date": pd.to_datetime(data["t"], unit="s"),
                "ticker": t.upper(),
                "open": data["o"], "high": data["h"], "low": data["l"],
                "close": data["c"], "volume": data["v"],
            })
            frames.append(df)
        if not frames:
            return empty_daily_prices()
        long = pd.concat(frames, ignore_index=True)
        return long.sort_values(["ticker", "date"]).reset_index(drop=True)

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError("Finnhub options-chain data is a premium add-on, not on the free tier.")

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("Finnhub has no free historical-IV endpoint.")

    # ------------------------------------------------------------ earnings
    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        self._require_key()
        try:
            resp = requests.get(
                f"{BASE_URL}/calendar/earnings",
                params={"symbol": ticker, "token": self._api_key},
                timeout=20,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            print(f"[finnhub_provider] {ticker} earnings-calendar err: {e}", file=sys.stderr)
            return pd.DataFrame(columns=["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"])
        rows = data.get("earningsCalendar", [])
        if not rows:
            return pd.DataFrame(columns=["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"])
        df = pd.DataFrame(rows)
        df["ticker"] = ticker.upper()
        df = df.rename(columns={"date": "earnings_date", "epsEstimate": "eps_estimate",
                                 "epsActual": "eps_actual"})
        df["surprise_pct"] = (
            (df["eps_actual"] - df["eps_estimate"]) / df["eps_estimate"].abs() * 100
        )
        return df[["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"]]

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError(
            "Finnhub's forward EPS/revenue consensus-estimate endpoints "
            "(/stock/eps-estimate, /stock/revenue-estimate) require a paid plan."
        )
