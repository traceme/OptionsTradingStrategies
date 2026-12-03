"""
data_providers.massive_provider  (Polygon.io, rebranded "Massive" in 2025)
==========================================================================
Original code written for this project (OptionsTradingStrategies); no
third-party client code used (no `polygon-api-client`).

Source   : Polygon.io / Massive REST API. Both hosts answer (verified
           2026-09-27, HTTP 401 "API Key was not provided" without a key):
           https://api.polygon.io  and  https://api.massive.com
Docs     : https://massive.com/docs/rest/options/aggregates/custom-bars
           https://massive.com/docs/rest/options/contracts/all-contracts
Pricing  : https://massive.com/options  (polygon.io/pricing 301-redirects here;
           verified 2026-09-27)
Terms    : https://massive.com/terms -- personal, non-commercial use on the
           free plan; no redistribution.
Fetched  : 2026-09-27 (docs/pricing only; no key -> no data pulled)

Free tier ("Options Basic", verified 2026-09-27)
    - $0, 5 API calls / minute, END-OF-DAY data only
    - 2 YEARS of history (Starter $29: 2y + 15-min delayed + "Real-time
      Greeks and IV" snapshot; Developer $79: 4y; Advanced $199: 5+y / all
      history back to 2014-06-02 for aggregates)
    - included endpoints: Reference Data (contracts list, incl. expired
      contracts with `as_of`), Corporate Actions, Technical Indicators,
      Aggregates (daily/minute bars per option contract)
    - NOT included: Snapshot (the only endpoint with greeks/IV), Trades,
      Quotes, WebSockets, Flat Files
    - aggregates carry o/h/l/c/v/vw/n/t only -- no IV anywhere on Basic,
      and no historical IV on ANY plan (snapshot greeks are "as of now").
    - Registration required (email): https://massive.com  **Not done by the
      agent.** Set POLYGON_API_KEY (or MASSIVE_API_KEY). MASSIVE_BASE_URL
      overrides the host (default https://api.polygon.io).

What this provider therefore does: for each historical date pick the
expirations 20..75 calendar days out and a few strikes around ATM (spot from
the project's prices_close.csv / yfinance), pull each contract's DAILY
CLOSE series ONCE (one aggregates call covers the whole 2-year window and
is cached to data/options/iv_history/raw/massive/), back-solve IV from the
close with Black-Scholes and run the standard ATM/25-delta summary.
method = "computed_from_chain_close" -- daily closes are last-trade prices,
noisier than bid/ask mids (stale on illiquid strikes), so expect more
day-to-day noise than the CBOE/ORATS-style numbers.

Throughput: 5 calls/min. For a weekly-expiry name over 2 years, ~100
expirations x (2*strikes_each_side+1) strikes x 2 sides ~ 1000-1500
aggregates calls -> ~4-5 hours at 5/min, once (cached). Contract listing:
one paginated call per (month, expiration window).

Capabilities
------------
get_daily_prices        : yes, stock daily aggregates (Stocks Basic is also
                          free, 5/min, 2 years)
get_option_chain        : yes, as of a historical date, restricted to a
                          strike band (each contract = 1 call, slow)
get_iv_history          : yes -- computed_from_chain_close, 2 years back
get_earnings_dates      : no (NotImplementedError)
get_consensus_estimates : no (NotImplementedError)
"""

from __future__ import annotations

import json
import os
import time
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

RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "options" / "iv_history" / "raw" / "massive"
RISK_FREE = 0.045


class Provider:
    name = "massive"

    def __init__(self, api_key: str | None = None, calls_per_minute: float | None = None,
                 base_url: str | None = None):
        self._api_key = api_key if api_key is not None else (
            os.getenv("POLYGON_API_KEY") or os.getenv("MASSIVE_API_KEY") or "")
        self._base = (base_url or os.getenv("MASSIVE_BASE_URL") or "https://api.polygon.io").rstrip("/")
        rpm = calls_per_minute or float(os.getenv("MASSIVE_RPM", "5"))
        self._min_interval = 60.0 / rpm + 0.2
        self._last_call = 0.0
        self.calls_made = 0
        self.session = requests.Session()
        self._bar_cache: dict[str, pd.DataFrame] = {}

    # ------------------------------------------------------------------ http
    def _require_key(self):
        if not self._api_key:
            raise PermissionError("Polygon/Massive: set POLYGON_API_KEY (free 'Options Basic' plan, "
                                  "register at https://massive.com; not done by the agent)")

    def _get(self, path_or_url: str, params: dict | None = None) -> dict:
        self._require_key()
        params = dict(params or {})
        params["apiKey"] = self._api_key
        url = path_or_url if path_or_url.startswith("http") else self._base + path_or_url
        for attempt in range(4):
            wait = self._min_interval - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            r = self.session.get(url, params=params, timeout=60)
            self._last_call = time.time()
            self.calls_made += 1
            if r.status_code == 429:
                time.sleep(65)
                continue
            if r.status_code in (401, 403):
                raise PermissionError(f"Polygon/Massive: HTTP {r.status_code}: {r.text[:200]}")
            r.raise_for_status()
            return r.json()
        raise RuntimeError("Polygon/Massive: rate limited four times in a row")

    # ------------------------------------------------------------- reference
    def list_contracts(self, ticker: str, as_of: str, exp_from: str, exp_to: str,
                       strike_from: float | None = None, strike_to: float | None = None) -> pd.DataFrame:
        """All contracts (incl. since-expired) listed for `ticker` as of `as_of`
        with expiration in [exp_from, exp_to]. Columns: option_ticker,
        expiry, strike, option_type."""
        params = {"underlying_ticker": ticker, "as_of": as_of, "expired": "true", "limit": 1000,
                  "expiration_date.gte": exp_from, "expiration_date.lte": exp_to}
        if strike_from is not None:
            params["strike_price.gte"] = strike_from
        if strike_to is not None:
            params["strike_price.lte"] = strike_to
        out, url, pages = [], "/v3/reference/options/contracts", 0
        while url and pages < 20:
            payload = self._get(url, params if pages == 0 else None)
            for c in payload.get("results", []):
                out.append(dict(option_ticker=c["ticker"], expiry=c["expiration_date"],
                                strike=float(c["strike_price"]),
                                option_type="C" if c["contract_type"] == "call" else "P"))
            url = payload.get("next_url")
            pages += 1
        return pd.DataFrame(out, columns=["option_ticker", "expiry", "strike", "option_type"])

    def contract_daily_bars(self, option_ticker: str, start: str, end: str) -> pd.DataFrame:
        """Daily bars for one option contract (columns date, close, volume),
        one API call for the whole range; cached in memory and on disk."""
        if option_ticker in self._bar_cache:
            return self._bar_cache[option_ticker]
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        f = RAW_DIR / f"aggs_{option_ticker.replace(':', '_')}.json"
        if f.exists():
            payload = json.loads(f.read_text())
        else:
            payload = self._get(f"/v2/aggs/ticker/{option_ticker}/range/1/day/{start}/{end}",
                                {"adjusted": "true", "sort": "asc", "limit": 50000})
            f.write_text(json.dumps(payload))
        res = payload.get("results") or []
        df = pd.DataFrame({
            "date": [pd.Timestamp(x["t"], unit="ms", tz="UTC").tz_convert("America/New_York").strftime("%Y-%m-%d") for x in res],
            "close": [x.get("c") for x in res], "volume": [x.get("v") for x in res],
        })
        self._bar_cache[option_ticker] = df
        return df

    # --------------------------------------------------------------- public
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        frames = []
        for t in tickers:
            p = self._get(f"/v2/aggs/ticker/{t}/range/1/day/{start}/{end}",
                          {"adjusted": "true", "sort": "asc", "limit": 50000})
            res = p.get("results") or []
            if not res:
                continue
            frames.append(pd.DataFrame({
                "date": [pd.Timestamp(x["t"], unit="ms", tz="UTC").tz_convert("America/New_York").strftime("%Y-%m-%d") for x in res],
                "ticker": t, "open": [x["o"] for x in res], "high": [x["h"] for x in res],
                "low": [x["l"] for x in res], "close": [x["c"] for x in res], "volume": [x["v"] for x in res],
            }))
        return pd.concat(frames, ignore_index=True)[DAILY_PRICE_COLUMNS] if frames else empty_daily_prices()

    @staticmethod
    def _select_contracts(contracts: pd.DataFrame, date: pd.Timestamp, spot: float,
                          strikes_each_side: int, dte_lo: int = 20, dte_hi: int = 75) -> pd.DataFrame:
        """Pure function (unit-tested offline): expirations dte_lo..dte_hi
        days after `date`, and for each the 2k+1 strikes nearest `spot`."""
        if contracts.empty or not (spot == spot):
            return contracts.iloc[0:0]
        c = contracts.copy()
        c["dte"] = (pd.to_datetime(c["expiry"]) - date).dt.days
        c = c[(c["dte"] >= dte_lo) & (c["dte"] <= dte_hi)]
        keep = []
        for _, grp in c.groupby("expiry"):
            strikes = np.sort(grp["strike"].unique())
            if len(strikes) == 0:
                continue
            i = int(np.argmin(np.abs(strikes - spot)))
            sel = strikes[max(0, i - strikes_each_side): i + strikes_each_side + 1]
            keep.append(grp[grp["strike"].isin(sel)])
        return pd.concat(keep) if keep else c.iloc[0:0]

    def _chain_for_date(self, ticker: str, date: str, contracts: pd.DataFrame, spot: float,
                        bars_start: str, bars_end: str) -> pd.DataFrame:
        rows = []
        for _, c in contracts.iterrows():
            bars = self.contract_daily_bars(c["option_ticker"], bars_start, bars_end)
            hit = bars[bars["date"] == date]
            if hit.empty:
                continue
            price = float(hit["close"].iloc[0])
            t = (pd.Timestamp(c["expiry"]) - pd.Timestamp(date)).days / 365.0
            is_call = c["option_type"] == "C"
            iv = bs_implied_vol(price, spot, c["strike"], t, is_call, r=RISK_FREE)
            rows.append(dict(ticker=ticker, expiry=c["expiry"], strike=c["strike"], option_type=c["option_type"],
                             bid=np.nan, ask=np.nan, last=price, volume=float(hit["volume"].iloc[0] or 0),
                             open_interest=np.nan, implied_volatility=iv,
                             delta=bs_delta(spot, c["strike"], t, iv, is_call, r=RISK_FREE) if iv == iv else np.nan,
                             gamma=np.nan, vega=np.nan, theta=np.nan, underlying_price=spot,
                             quote_time=date, source=self.name))
        return pd.DataFrame(rows, columns=OPTION_CHAIN_COLUMNS) if rows else empty_option_chain()

    def get_option_chain(self, ticker: str, expiry: str | None = None, date: str | None = None,
                         spot: float = np.nan, strikes_each_side: int = 3) -> pd.DataFrame:
        """Chain as of `date` (default: last business day) built from per-contract
        daily closes; expirations 20..75d out unless `expiry` is given. Each
        contract costs one aggregates call (5/min on the free plan)."""
        if date is None:
            date = (pd.Timestamp.today().normalize() - pd.offsets.BDay(1)).strftime("%Y-%m-%d")
        d = pd.Timestamp(date)
        if not (spot == spot):
            spot = spot_on(load_spot_series(ticker, date, date), date)
        exp_from, exp_to = ((expiry, expiry) if expiry else
                            ((d + pd.Timedelta(days=20)).strftime("%Y-%m-%d"), (d + pd.Timedelta(days=75)).strftime("%Y-%m-%d")))
        contracts = self.list_contracts(ticker, date, exp_from, exp_to,
                                        strike_from=spot * 0.85 if spot == spot else None,
                                        strike_to=spot * 1.15 if spot == spot else None)
        sel = self._select_contracts(contracts, d, spot, strikes_each_side, 0 if expiry else 20, 100000 if expiry else 75)
        return self._chain_for_date(ticker, date, sel, spot, date, date)

    def get_iv_history(self, ticker: str, start: str, end: str, spot: pd.Series | None = None,
                       strikes_each_side: int = 2, max_calls: int | None = None) -> pd.DataFrame:
        """Standard rows for every trading day in [start, end] (free plan: last
        2 years). Contract lists are fetched once per calendar month; each
        selected contract's daily closes are fetched once for the whole window
        and cached, so re-runs are cheap. Stops when `max_calls` is reached."""
        if spot is None:
            spot = load_spot_series(ticker, start, end)
        bars_start, bars_end = start, (pd.Timestamp(end) + pd.Timedelta(days=80)).strftime("%Y-%m-%d")
        rows, contracts_by_month = [], {}
        for d in pd.bdate_range(start, end):
            if max_calls is not None and self.calls_made >= max_calls:
                break
            ds, s = d.strftime("%Y-%m-%d"), spot_on(spot, d)
            if not (s == s):
                continue
            mkey = ds[:7]
            if mkey not in contracts_by_month:
                m0 = d.replace(day=1)
                contracts_by_month[mkey] = self.list_contracts(
                    ticker, m0.strftime("%Y-%m-%d"),
                    (m0 + pd.Timedelta(days=20)).strftime("%Y-%m-%d"),
                    (m0 + pd.Timedelta(days=31 + 75)).strftime("%Y-%m-%d"))
            sel = self._select_contracts(contracts_by_month[mkey], d, s, strikes_each_side)
            chain = self._chain_for_date(ticker, ds, sel, s, bars_start, bars_end)
            if chain.empty:
                continue
            rows.append(standard_iv_row(ds, ticker, chain, self.name, "computed_from_chain_close",
                                        hv30=realized_vol_30d(spot, ds)))
        return pd.DataFrame(rows, columns=STANDARD_IV_COLUMNS)

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Polygon/Massive has no earnings-date endpoint on the free plan")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Polygon/Massive has no consensus-estimate endpoint")
