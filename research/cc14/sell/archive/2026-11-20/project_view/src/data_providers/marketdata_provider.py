"""
data_providers.marketdata_provider
===================================
Original code written for this project (OptionsTradingStrategies); no
third-party client code used.

Source   : Market Data (https://www.marketdata.app), REST API v1
           https://api.marketdata.app/v1/options/chain/{TICKER}/
Docs     : https://www.marketdata.app/docs/api/options/chain
           https://www.marketdata.app/docs/api/rate-limits
Pricing  : https://www.marketdata.app/pricing/   (verified 2026-09-27)
Terms    : https://www.marketdata.app/terms/  -- personal / non-redistribution
           use on the Free Forever plan; commercial redistribution needs the
           Commercial plan. Data is 24h delayed on the free plan.
Fetched  : 2026-09-27 (live, no token, AAPL trial symbol)

Free tier ("Free Forever", verified on the pricing page 2026-09-27)
    - 100 API credits / day, counter resets 09:30 America/New_York
    - option chains + quotes, 24-hour delayed
    - 1 YEAR of historical option chains (Starter $12-30/mo: 5 years;
      Trader $30-75/mo: unlimited)
    - credits: current chains cost 1 credit PER OPTION SYMBOL returned;
      historical chains (any request with `date`) cost 1 credit per 1000
      option symbols returned -- so a filtered historical chain
      (strikeLimit + from/to expiration window, ~20-60 symbols) is 1 credit.
    - AAPL stock, AAPL options and VFINX are "free trial symbols" that work
      WITHOUT any token and consume no credits (verified live: NVDA without
      token -> HTTP 401; AAPL -> 200).
    - Registration required for anything else: https://www.marketdata.app
      (email sign-up; 30-day free trial of a paid plan, then falls back to
      Free Forever). **Not registered by the agent**; set
          MARKETDATA_API_KEY=<token>
      and the provider sends it as `Authorization: Bearer`.

The catch (verified live 2026-09-27 on AAPL, date=2025-06-02 and
date=2025-09-25): on ANY historical request the `iv`, `delta`, `gamma`,
`theta`, `vega` arrays come back as null -- the docs state this applies "on
every plan". So marketdata.app can NOT give historical IV directly. What it
does give for free is 1 year of historical bid/ask/mid/underlyingPrice per
contract, from which this provider back-solves IV with Black-Scholes
(base.bs_implied_vol) and then runs the project's standard ATM / 25-delta
summary (iv_analytics.standard_iv_row). method = "computed_from_chain".

Throughput on the free plan: 1 credit per ticker-day -> ~100 ticker-days
per day -> the 12 project tickers x ~250 trading days (1 year) takes ~30
calendar days of daily runs. `get_iv_history(..., max_credits=...)` lets you
budget that; rows already present in the output CSV are skipped by the
caller (see fetch_free_tier_iv_history.py).

Capabilities
------------
get_daily_prices        : yes (free plan: 1 year, 24h delayed) via
                          /v1/stocks/candles/D/{T}/
get_option_chain        : yes, current or historical (`date=`); IV/greeks
                          filled by Black-Scholes when the API returns null
get_iv_history          : yes -- computed_from_chain, 1 year back on free plan
get_earnings_dates      : no (endpoint exists but is not on the free plan;
                          NotImplementedError)
get_consensus_estimates : no (NotImplementedError)
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .base import (
    OPTION_CHAIN_COLUMNS, DAILY_PRICE_COLUMNS, bs_delta, bs_implied_vol,
    empty_daily_prices, empty_option_chain,
)
from .iv_analytics import (
    STANDARD_IV_COLUMNS, load_spot_series, realized_vol_30d, spot_on, standard_iv_row,
)

BASE_URL = "https://api.marketdata.app/v1/"
RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "options" / "iv_history" / "raw" / "marketdata"
RISK_FREE = 0.045


class Provider:
    name = "marketdata"

    def __init__(self, api_key: str | None = None, min_interval_s: float = 0.6, save_raw: bool = True):
        self._api_key = api_key if api_key is not None else os.getenv("MARKETDATA_API_KEY", "")
        self._min_interval = min_interval_s
        self._last_call = 0.0
        self._save_raw = save_raw
        self.credits_consumed = 0
        self.session = requests.Session()

    # ------------------------------------------------------------------ http
    def _headers(self) -> dict:
        h = {"Accept": "application/json", "User-Agent": "OptionsTradingStrategies-research/1.0"}
        if self._api_key:
            h["Authorization"] = f"Bearer {self._api_key}"
        return h

    def _get(self, path: str, params: dict) -> dict:
        wait = self._min_interval - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):
            r = self.session.get(BASE_URL + path, params=params, headers=self._headers(), timeout=60)
            self._last_call = time.time()
            if r.status_code == 429:
                time.sleep(30 * (attempt + 1))
                continue
            if r.status_code == 401:
                raise PermissionError(
                    "marketdata.app: 401 -- set MARKETDATA_API_KEY (free registration at "
                    "https://www.marketdata.app; only AAPL/VFINX work without a token)")
            if r.status_code == 203:  # 'no data' variants come back as 203/200 with s=no_data
                pass
            r.raise_for_status() if r.status_code >= 400 else None
            consumed = r.headers.get("x-api-ratelimit-consumed")
            if consumed and consumed.isdigit():
                self.credits_consumed += int(consumed)
            try:
                return r.json()
            except ValueError:
                return {"s": "error", "errmsg": r.text[:200]}
        raise RuntimeError("marketdata.app: rate limited three times in a row")

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _unix_to_date(ts) -> str:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")

    def _chain_from_payload(self, ticker: str, payload: dict, as_of: str | None) -> pd.DataFrame:
        if not payload or payload.get("s") != "ok":
            return empty_option_chain()
        n = len(payload.get("optionSymbol", []))
        if n == 0:
            return empty_option_chain()

        def col(k, default=np.nan):
            v = payload.get(k)
            if v is None:
                return [default] * n
            return [default if x is None else x for x in v]

        df = pd.DataFrame({
            "ticker": ticker,
            "expiry": [self._unix_to_date(x) for x in col("expiration", 0)],
            "strike": pd.to_numeric(col("strike"), errors="coerce"),
            "option_type": ["C" if str(s).lower().startswith("c") else "P" for s in col("side", "")],
            "bid": pd.to_numeric(col("bid"), errors="coerce"),
            "ask": pd.to_numeric(col("ask"), errors="coerce"),
            "last": pd.to_numeric(col("last"), errors="coerce"),
            "volume": pd.to_numeric(col("volume"), errors="coerce"),
            "open_interest": pd.to_numeric(col("openInterest"), errors="coerce"),
            "implied_volatility": pd.to_numeric(col("iv"), errors="coerce"),
            "delta": pd.to_numeric(col("delta"), errors="coerce"),
            "gamma": pd.to_numeric(col("gamma"), errors="coerce"),
            "vega": pd.to_numeric(col("vega"), errors="coerce"),
            "theta": pd.to_numeric(col("theta"), errors="coerce"),
            "underlying_price": pd.to_numeric(col("underlyingPrice"), errors="coerce"),
            "dte": pd.to_numeric(col("dte"), errors="coerce"),
            "mid": pd.to_numeric(col("mid"), errors="coerce"),
        })
        updated = col("updated", 0)
        df["quote_time"] = as_of or self._unix_to_date(updated[0])
        df["source"] = self.name

        # Historical requests: iv/greeks are null on every plan -> back-solve.
        need = df["implied_volatility"].isna()
        if need.any():
            iv, dl = [], []
            for _, row in df[need].iterrows():
                price = row["mid"]
                if not (price == price) or price <= 0:
                    b, a = row["bid"], row["ask"]
                    price = (b + a) / 2 if (b == b and a == a and (b > 0 or a > 0)) else row["last"]
                t = float(row["dte"]) / 365.0 if row["dte"] == row["dte"] else np.nan
                s = row["underlying_price"]
                is_call = row["option_type"] == "C"
                v = bs_implied_vol(price, s, row["strike"], t, is_call, r=RISK_FREE) if t == t else np.nan
                iv.append(v)
                dl.append(bs_delta(s, row["strike"], t, v, is_call, r=RISK_FREE) if v == v else np.nan)
            df.loc[need, "implied_volatility"] = iv
            df.loc[need, "delta"] = dl
        return df[OPTION_CHAIN_COLUMNS]

    # --------------------------------------------------------------- public
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        frames = []
        for t in tickers:
            p = self._get(f"stocks/candles/D/{t}/", {"from": start, "to": end, "dateformat": "timestamp"})
            if not p or p.get("s") != "ok":
                continue
            frames.append(pd.DataFrame({
                "date": [str(x)[:10] for x in p["t"]], "ticker": t,
                "open": p["o"], "high": p["h"], "low": p["l"], "close": p["c"], "volume": p["v"],
            }))
        return pd.concat(frames, ignore_index=True)[DAILY_PRICE_COLUMNS] if frames else empty_daily_prices()

    def get_option_chain(self, ticker: str, expiry: str | None = None, date: str | None = None,
                         exp_from: str | None = None, exp_to: str | None = None,
                         strike_limit: int | None = None, side: str | None = None) -> pd.DataFrame:
        """Current chain (date=None) or the EOD chain as of `date` (YYYY-MM-DD,
        free plan: last 1 year). `exp_from`/`exp_to` restrict expirations,
        `strike_limit` keeps the N strikes nearest ATM (both reduce credits)."""
        params = {"dateformat": "unix"}
        if expiry:
            params["expiration"] = expiry
        if date:
            params["date"] = date
        if exp_from:
            params["from"] = exp_from
        if exp_to:
            params["to"] = exp_to
        if strike_limit:
            params["strikeLimit"] = int(strike_limit)
        if side:
            params["side"] = side
        payload = self._get(f"options/chain/{ticker}/", params)
        if self._save_raw and date:
            RAW_DIR.mkdir(parents=True, exist_ok=True)
            (RAW_DIR / f"{ticker}_{date}.json").write_text(json.dumps(payload))
        return self._chain_from_payload(ticker, payload, as_of=date)

    def get_iv_history(self, ticker: str, start: str, end: str, spot: pd.Series | None = None,
                       max_credits: int | None = None, skip_dates: set | None = None,
                       strike_limit: int = 6) -> pd.DataFrame:
        """One standard row per trading day in [start, end]: 30d/60d ATM IV
        (variance-interpolated) and 25-delta call/put IV, all back-solved from
        historical bid/ask mids (method="computed_from_chain"), plus hv30 from
        the spot series. One API request (=1 credit on the free plan) per day:
        expirations 20..75 calendar days out, `strike_limit` strikes around ATM.
        `max_credits` stops early so a daily cron can stay inside 100/day."""
        if spot is None:
            spot = load_spot_series(ticker, start, end)
        rows, used = [], 0
        for d in pd.bdate_range(start, end):
            ds = d.strftime("%Y-%m-%d")
            if skip_dates and ds in skip_dates:
                continue
            if max_credits is not None and used >= max_credits:
                break
            chain = self.get_option_chain(
                ticker, date=ds,
                exp_from=(d + pd.Timedelta(days=20)).strftime("%Y-%m-%d"),
                exp_to=(d + pd.Timedelta(days=75)).strftime("%Y-%m-%d"),
                strike_limit=strike_limit)
            used += 1
            if chain.empty:
                continue  # holiday / no data for that date
            rows.append(standard_iv_row(ds, ticker, chain, self.name, "computed_from_chain",
                                        hv30=realized_vol_30d(spot, ds)))
        return pd.DataFrame(rows, columns=STANDARD_IV_COLUMNS)

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("marketdata.app earnings endpoint is not on the Free Forever plan")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("marketdata.app has no consensus-estimate endpoint")
