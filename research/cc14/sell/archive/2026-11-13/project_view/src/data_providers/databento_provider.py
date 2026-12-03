"""
data_providers.databento_provider
==================================
Original code written for this project (OptionsTradingStrategies); talks to
the Databento Historical REST API directly with `requests` (no `databento`
SDK dependency).

Source   : Databento Historical API, dataset OPRA.PILLAR (consolidated US
           options feed, all 18 exchanges)
           https://hist.databento.com/v0/
Docs     : https://databento.com/docs/api-reference-historical
           https://databento.com/docs/venues-and-publishers/opra
Pricing  : https://databento.com/pricing  (verified 2026-09-27)
Terms    : https://databento.com/terms -- usage-based licence; historical
           data may be stored/used internally, not redistributed.
Fetched  : 2026-09-27 (pricing/docs only; the API answers HTTP 401
           "Not authenticated" to every unauthenticated call, so no data
           was pulled and nothing below is verified against real output)

"Free tier" reality (verified on the pricing page 2026-09-27)
    - No free plan. New accounts get **US$125 in free credits**, valid 6
      months, one set per team, spendable on any historical dataset incl.
      OPRA.PILLAR. Everything is usage-priced per GB of uncompressed data.
    - OPRA has NO implied volatility or greeks -- it is the raw exchange
      feed (trades, quotes/CBBO, OHLCV bars, OI/statistics, definitions).
      So this channel, like Polygon/Massive, can only give prices from which
      we back-solve IV (method "computed_from_chain_close").
    - History depth: the catalog page's rendered text says data is
      available from 2013-04-01; we could not confirm this from the raw
      HTML (JS-rendered) and the metadata endpoint needs a key, so treat
      the start date as UNVERIFIED until `metadata.get_dataset_range` is
      called with a real key (done automatically by `dataset_range()`).
    - Cost sanity: `ohlcv-1d` for one parent symbol (e.g. NVDA.OPT = every
      NVDA option) is a few thousand rows/day x ~60 bytes -> ~0.1-0.3 MB/day,
      so a multi-year daily pull per ticker is likely in the low single-digit
      dollars and fits in the $125 credit. `get_iv_history` calls
      `metadata.get_cost` first and refuses if the estimate exceeds
      `max_cost_usd` (default $5), so nothing surprises the credit balance.
    - Registration required (email + team). **Not done by the agent.** Set
      DATABENTO_API_KEY (HTTP basic auth, key as username, empty password).

Symbology: OPRA raw symbols are 21-char OSI strings ("NVDA  260918C00120000");
`stype_in=parent` with symbol "NVDA.OPT" selects all NVDA options, and
`map_symbols=true` puts the OSI string in a `symbol` column that
base.parse_option_symbol_osi decodes into expiry/strike/type.

Capabilities
------------
get_daily_prices        : not implemented (use yfinance; XNAS.ITCH costs credits)
get_option_chain        : yes, OHLCV-1d chain as of a date (close only)
get_iv_history          : yes -- one bulk ohlcv-1d pull per ticker, then
                          per-day ATM/25-delta summary from closes
get_earnings_dates      : no (NotImplementedError)
get_consensus_estimates : no (NotImplementedError)
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .base import (
    OPTION_CHAIN_COLUMNS, bs_delta, bs_implied_vol, empty_option_chain, parse_option_symbol_osi,
)
from .iv_analytics import (
    STANDARD_IV_COLUMNS, load_spot_series, realized_vol_30d, spot_on, standard_iv_row,
)

BASE_URL = "https://hist.databento.com/v0/"
DATASET = "OPRA.PILLAR"
RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "options" / "iv_history" / "raw" / "databento"
RISK_FREE = 0.045


class Provider:
    name = "databento"

    def __init__(self, api_key: str | None = None):
        self._api_key = api_key if api_key is not None else os.getenv("DATABENTO_API_KEY", "")
        self.session = requests.Session()

    def _auth(self):
        if not self._api_key:
            raise PermissionError("Databento: set DATABENTO_API_KEY ($125 sign-up credit at "
                                  "https://databento.com; registration not done by the agent)")
        return (self._api_key, "")

    def _request(self, method: str, path: str, **kw) -> requests.Response:
        r = self.session.request(method, BASE_URL + path, auth=self._auth(), timeout=300, **kw)
        if r.status_code in (401, 403):
            raise PermissionError(f"Databento: HTTP {r.status_code}: {r.text[:200]}")
        r.raise_for_status()
        return r

    # ------------------------------------------------------------ metadata
    def dataset_range(self, dataset: str = DATASET) -> dict:
        """{'start': ..., 'end': ...} -- the authoritative history depth."""
        return self._request("GET", "metadata.get_dataset_range", params={"dataset": dataset}).json()

    def get_cost(self, symbols: str, start: str, end: str, schema: str = "ohlcv-1d",
                 stype_in: str = "parent", dataset: str = DATASET) -> float:
        """USD estimate from metadata.get_cost for the given query."""
        r = self._request("GET", "metadata.get_cost", params={
            "dataset": dataset, "symbols": symbols, "schema": schema,
            "start": start, "end": end, "stype_in": stype_in})
        return float(r.json())

    # ------------------------------------------------------------ timeseries
    def get_range_csv(self, symbols: str, start: str, end: str, schema: str = "ohlcv-1d",
                      stype_in: str = "parent", dataset: str = DATASET) -> pd.DataFrame:
        """timeseries.get_range as CSV with pretty prices/timestamps and mapped
        symbols. Cached under raw/databento/ so a range is never bought twice."""
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        f = RAW_DIR / f"{symbols.replace('.', '_')}_{schema}_{start}_{end}.csv"
        if f.exists():
            return pd.read_csv(f)
        r = self._request("POST", "timeseries.get_range", data={
            "dataset": dataset, "symbols": symbols, "schema": schema, "start": start, "end": end,
            "stype_in": stype_in, "encoding": "csv", "compression": "none",
            "pretty_px": "true", "pretty_ts": "true", "map_symbols": "true"})
        f.write_bytes(r.content)
        return pd.read_csv(io.BytesIO(r.content))

    # --------------------------------------------------------------- shaping
    @staticmethod
    def _bars_to_chain(ticker: str, bars: pd.DataFrame, date: str, spot: float,
                       dte_lo: int = 20, dte_hi: int = 75, strike_band: float = 0.12) -> pd.DataFrame:
        """Pure function (unit-tested offline): ohlcv-1d rows for one date ->
        OPTION_CHAIN_COLUMNS with IV/delta back-solved from `close`."""
        if bars is None or bars.empty or not (spot == spot):
            return empty_option_chain()
        b = bars.copy()
        # ohlcv-1d ts_event is the bar OPEN at 00:00:00 UTC of the trading day -> take the UTC date
        b["date"] = pd.to_datetime(b["ts_event"], utc=True).dt.strftime("%Y-%m-%d")
        b = b[b["date"] == date]
        if b.empty:
            return empty_option_chain()
        rows = []
        for _, r in b.iterrows():
            sym = str(r.get("symbol", ""))
            if not sym or sym == "nan":
                continue
            try:
                p = parse_option_symbol_osi(sym)
            except (ValueError, IndexError):
                continue
            dte = (pd.Timestamp(p["expiry"]) - pd.Timestamp(date)).days
            if dte < dte_lo or dte > dte_hi or abs(p["strike"] / spot - 1) > strike_band:
                continue
            price = float(r["close"])
            is_call = p["option_type"] == "C"
            iv = bs_implied_vol(price, spot, p["strike"], dte / 365.0, is_call, r=RISK_FREE)
            rows.append(dict(ticker=ticker, expiry=p["expiry"], strike=p["strike"], option_type=p["option_type"],
                             bid=np.nan, ask=np.nan, last=price, volume=float(r.get("volume", np.nan)),
                             open_interest=np.nan, implied_volatility=iv,
                             delta=bs_delta(spot, p["strike"], dte / 365.0, iv, is_call, r=RISK_FREE) if iv == iv else np.nan,
                             gamma=np.nan, vega=np.nan, theta=np.nan, underlying_price=spot,
                             quote_time=date, source="databento"))
        return pd.DataFrame(rows, columns=OPTION_CHAIN_COLUMNS) if rows else empty_option_chain()

    # --------------------------------------------------------------- public
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("Databento equities data costs credits; use yf_provider for daily prices")

    def get_option_chain(self, ticker: str, expiry: str | None = None, date: str | None = None,
                         spot: float = np.nan) -> pd.DataFrame:
        if date is None:
            date = (pd.Timestamp.today().normalize() - pd.offsets.BDay(1)).strftime("%Y-%m-%d")
        if not (spot == spot):
            spot = spot_on(load_spot_series(ticker, date, date), date)
        end = (pd.Timestamp(date) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        bars = self.get_range_csv(f"{ticker}.OPT", date, end)
        chain = self._bars_to_chain(ticker, bars, date, spot, dte_lo=0, dte_hi=100000, strike_band=10.0)
        return chain[chain["expiry"] == expiry] if expiry else chain

    def get_iv_history(self, ticker: str, start: str, end: str, spot: pd.Series | None = None,
                       max_cost_usd: float = 5.0) -> pd.DataFrame:
        """Bulk ohlcv-1d pull for `{ticker}.OPT` over [start, end] (one
        request, cached), guarded by a metadata.get_cost preflight, then one
        standard row per trading day (method computed_from_chain_close)."""
        if spot is None:
            spot = load_spot_series(ticker, start, end)
        end_excl = (pd.Timestamp(end) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        cost = self.get_cost(f"{ticker}.OPT", start, end_excl)
        if cost > max_cost_usd:
            raise RuntimeError(f"Databento: estimated cost ${cost:.2f} > max_cost_usd ${max_cost_usd:.2f} "
                               f"for {ticker} {start}..{end}; raise max_cost_usd to proceed")
        bars = self.get_range_csv(f"{ticker}.OPT", start, end_excl)
        rows = []
        for d in pd.bdate_range(start, end):
            ds, s = d.strftime("%Y-%m-%d"), spot_on(spot, d)
            chain = self._bars_to_chain(ticker, bars, ds, s)
            if chain.empty:
                continue
            rows.append(standard_iv_row(ds, ticker, chain, self.name, "computed_from_chain_close",
                                        hv30=realized_vol_30d(spot, ds)))
        return pd.DataFrame(rows, columns=STANDARD_IV_COLUMNS)

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Databento has no earnings calendar")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Databento has no consensus estimates")
