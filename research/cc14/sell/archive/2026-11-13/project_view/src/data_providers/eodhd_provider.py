"""
data_providers.eodhd_provider
==============================
Original code written for this project (OptionsTradingStrategies); no
third-party client code used.

Source   : EODHD (EOD Historical Data) -- "US Stock Options Data API",
           a Marketplace product operated with UnicornBay:
           https://eodhd.com/api/mp/unicornbay/options/eod
Docs     : https://eodhd.com/financial-apis/options-data-api-us-stocks
           https://eodhd.com/marketplace/unicornbay/options/docs
Pricing  : https://eodhd.com/pricing   (verified 2026-09-27)
Terms    : https://eodhd.com/financial-apis/terms-conditions -- personal
           use; redistribution prohibited; the `demo` token is for evaluation.
Fetched  : 2026-09-27 (live, api_token=demo, AAPL)

Free tier reality (verified 2026-09-27)
    - EODHD's Free plan (20 API calls/day) does NOT include options.
    - The options API is a separate add-on: US$29.99/month ("$39.99 for the
      first 3 months" promo text on the product page), "two-year history",
      "6 000 top traded symbols", 40+ fields incl. vendor-computed
      `volatility` (IV), delta/gamma/theta/vega/rho, bid/ask, OI, volume.
    - EODHD publishes a public `demo` token for evaluation. Verified live:
      it works on this endpoint for AAPL (rows back to 2024-10 returned;
      2023-06 returned empty -> ~2-year rolling window), and returns HTTP
      403 for NVDA. So: with `demo` you can evaluate the data shape on
      AAPL only; the project tickers need a paid key.
    - Registration/payment required for real use. **Not done by the agent.**
      Set EODHD_API_KEY=<key>; default is "demo".

Wire format notes (learned by probing the live endpoint, 2026-09-27)
    - JSON:API style. `page[limit]` max 1000, `links.next` for paging,
      `sort=-exp_date` default. `fields[options-eod]=a,b,c` trims columns.
    - Filters that WORK: filter[underlying_symbol], filter[exp_date_from],
      filter[exp_date_to], filter[strike_from], filter[strike_to],
      filter[tradetime_from], filter[tradetime_to], filter[type].
    - Filters that are silently ignored: filter[date], filter[date_from/to],
      filter[dte_*], filter[moneyness_*]. There is NO snapshot-date filter.
      The snapshot date is only visible as the suffix of each row `id`
      ("AAPL251121C00255000-2025-09-25"). `tradetime` is the LAST TRADE
      time; for ATM near-dated contracts it equals the snapshot date, so
      the provider filters by tradetime == date and then keeps only rows
      whose id suffix == date. Illiquid strikes that did not trade that
      day are therefore missed -- acceptable for ATM/25-delta metrics.
    - No underlying price field. `moneyness` is rounded to 0.01 so
      strike/(1+moneyness) is only a ~0.5% spot estimate; the provider
      prefers an external spot series (project prices_close.csv / yfinance).

Capabilities
------------
get_daily_prices        : not implemented here (EODHD EOD prices need a
                          paid plan too; use yfinance / FMP providers)
get_option_chain        : yes, as of a historical date (2-year window),
                          with vendor IV + greeks
get_iv_history          : yes -- method "vendor_contract_iv_interp":
                          vendor per-contract IV, our ATM/variance
                          interpolation to 30d/60d and 25-delta selection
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

from .base import OPTION_CHAIN_COLUMNS, empty_option_chain
from .iv_analytics import (
    STANDARD_IV_COLUMNS, load_spot_series, realized_vol_30d, spot_on, standard_iv_row,
)

BASE_URL = "https://eodhd.com/api/mp/unicornbay/options/eod"
RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "options" / "iv_history" / "raw" / "eodhd"
FIELDS = ("contract,underlying_symbol,exp_date,type,strike,bid,ask,last,volume,open_interest,"
          "volatility,delta,gamma,theta,vega,moneyness,dte,tradetime")


class Provider:
    name = "eodhd"

    def __init__(self, api_key: str | None = None, min_interval_s: float = 1.0, save_raw: bool = True):
        self._api_key = api_key if api_key is not None else os.getenv("EODHD_API_KEY", "demo")
        self._min_interval = min_interval_s
        self._last_call = 0.0
        self._save_raw = save_raw
        self.requests_made = 0
        self.session = requests.Session()

    def _get(self, params: dict, url: str = BASE_URL) -> dict:
        wait = self._min_interval - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):
            r = self.session.get(url, params=params, timeout=90,
                                 headers={"User-Agent": "OptionsTradingStrategies-research/1.0"})
            self._last_call = time.time()
            self.requests_made += 1
            if r.status_code == 429:
                time.sleep(30 * (attempt + 1))
                continue
            if r.status_code in (401, 402, 403):
                raise PermissionError(
                    f"EODHD options API: HTTP {r.status_code} for {params.get('filter[underlying_symbol]')} -- "
                    "the `demo` token only covers AAPL; the options add-on ($29.99/mo) needs a paid EODHD_API_KEY")
            r.raise_for_status()
            return r.json()
        raise RuntimeError("EODHD: rate limited three times in a row")

    def _fetch_rows(self, ticker: str, date: str, exp_from: str, exp_to: str,
                    strike_from: float | None, strike_to: float | None) -> list[dict]:
        params = {
            "api_token": self._api_key,
            "filter[underlying_symbol]": ticker,
            "filter[tradetime_from]": date, "filter[tradetime_to]": date,
            "filter[exp_date_from]": exp_from, "filter[exp_date_to]": exp_to,
            "fields[options-eod]": FIELDS,
            "page[limit]": 1000, "page[offset]": 0,
        }
        if strike_from is not None:
            params["filter[strike_from]"] = strike_from
        if strike_to is not None:
            params["filter[strike_to]"] = strike_to
        rows, pages = [], 0
        while True:
            payload = self._get(params)
            data = payload.get("data", [])
            rows.extend(r for r in data if str(r.get("id", "")).endswith(date))
            pages += 1
            nxt = (payload.get("links") or {}).get("next")
            if not nxt or not data or pages >= 10:
                break
            params["page[offset]"] = params["page[offset]"] + params["page[limit]"]
        if self._save_raw:
            RAW_DIR.mkdir(parents=True, exist_ok=True)
            (RAW_DIR / f"{ticker}_{date}.json").write_text(json.dumps(rows))
        return rows

    @staticmethod
    def _rows_to_chain(ticker: str, rows: list[dict], date: str, spot: float) -> pd.DataFrame:
        if not rows:
            return empty_option_chain()
        a = pd.DataFrame([r["attributes"] for r in rows])
        num = lambda c: pd.to_numeric(a.get(c), errors="coerce") if c in a else np.nan
        if not (spot == spot):
            # fallback: back out spot from the (0.01-rounded) moneyness field
            m = num("moneyness")
            est = (num("strike") / (1.0 + m)).replace([np.inf, -np.inf], np.nan).dropna()
            spot = float(est.median()) if not est.empty else np.nan
        df = pd.DataFrame({
            "ticker": ticker,
            "expiry": a["exp_date"].astype(str).str[:10],
            "strike": num("strike"),
            "option_type": a["type"].astype(str).str[:1].str.upper(),
            "bid": num("bid"), "ask": num("ask"), "last": num("last"),
            "volume": num("volume"), "open_interest": num("open_interest"),
            "implied_volatility": num("volatility").replace(0, np.nan),
            "delta": num("delta"), "gamma": num("gamma"), "vega": num("vega"), "theta": num("theta"),
            "underlying_price": spot,
            "quote_time": date, "source": "eodhd",
        })
        return df[OPTION_CHAIN_COLUMNS]

    # --------------------------------------------------------------- public
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("EODHD EOD prices are not on the free plan for arbitrary tickers; "
                                  "use yf_provider / fmp_provider")

    def get_option_chain(self, ticker: str, expiry: str | None = None, date: str | None = None,
                         spot: float = np.nan, exp_from: str | None = None, exp_to: str | None = None,
                         strike_pct_band: float | None = 0.15) -> pd.DataFrame:
        """EOD chain as of `date` (default: last trading day) with vendor IV
        and greeks. `strike_pct_band` (fraction of spot) limits strikes to keep
        requests small; None = all strikes (several pages for big names)."""
        if date is None:
            date = (pd.Timestamp.today().normalize() - pd.offsets.BDay(1)).strftime("%Y-%m-%d")
        if expiry:
            exp_from = exp_to = expiry
        exp_from = exp_from or date
        exp_to = exp_to or (pd.Timestamp(date) + pd.Timedelta(days=400)).strftime("%Y-%m-%d")
        lo = hi = None
        if strike_pct_band is not None and spot == spot:
            lo, hi = round(spot * (1 - strike_pct_band), 2), round(spot * (1 + strike_pct_band), 2)
        rows = self._fetch_rows(ticker, date, exp_from, exp_to, lo, hi)
        return self._rows_to_chain(ticker, rows, date, spot)

    def get_iv_history(self, ticker: str, start: str, end: str, spot: pd.Series | None = None,
                       max_requests: int | None = None, skip_dates: set | None = None) -> pd.DataFrame:
        """One standard row per trading day: vendor per-contract IV ->
        ATM 30d/60d (variance interpolation) + 25-delta call/put IV.
        One request per day (expirations 20..75d out, strikes within +-12%)."""
        if spot is None:
            spot = load_spot_series(ticker, start, end)
        rows = []
        for d in pd.bdate_range(start, end):
            ds = d.strftime("%Y-%m-%d")
            if skip_dates and ds in skip_dates:
                continue
            if max_requests is not None and self.requests_made >= max_requests:
                break
            s = spot_on(spot, ds)
            chain = self.get_option_chain(
                ticker, date=ds, spot=s,
                exp_from=(d + pd.Timedelta(days=20)).strftime("%Y-%m-%d"),
                exp_to=(d + pd.Timedelta(days=75)).strftime("%Y-%m-%d"),
                strike_pct_band=0.12 if s == s else None)
            if chain.empty:
                continue
            rows.append(standard_iv_row(ds, ticker, chain, self.name, "vendor_contract_iv_interp",
                                        hv30=realized_vol_30d(spot, ds)))
        return pd.DataFrame(rows, columns=STANDARD_IV_COLUMNS)

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("EODHD calendar endpoints need a paid plan")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("EODHD fundamentals need a paid plan")
