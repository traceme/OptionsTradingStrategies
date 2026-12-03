"""
data_providers.alphaquery_provider
===================================
Original code written for this project (OptionsTradingStrategies).

Source : AlphaQuery (https://www.alphaquery.com) -- the public chart-data endpoint that
         its "Volatility & Option Statistics" pages call client-side:
             GET https://www.alphaquery.com/data/option-statistic-chart
                 ?ticker=NVDA&perType=30-Day&identifier=iv-mean
         Returns JSON [{"x":"2026-06-29T00:00:00Z","value":0.376}, ...] -- daily, most recent
         ~3 months (63 trading days) only for anonymous users; longer history is a paid feature.
         perType   : 10-Day 20-Day 30-Day 60-Day 90-Day 120-Day 150-Day 180-Day
         identifier: iv-mean, iv-call, iv-put, iv-mean-skew, put-call-iv-ratio,
                     historical-volatility, parkinson-historical-volatility,
                     put-call-ratio-volume, put-call-ratio-oi
Auth   : none (no login, no key).
robots : robots.txt (checked 2026-09-27) disallows only /landing/, /login, /forgot-password,
         /contact, /terms, /privacy, /demo -- /data/ is not disallowed.
Terms  : https://www.alphaquery.com/terms -- personal, non-commercial use, no redistribution, AND
         clause (d) prohibits access by any scraper / robot / bot / crawler / "computer code" or
         other automated tool. A programmatic call to this endpoint therefore conflicts with the
         site's Terms of Use even though robots.txt permits the path. This module does NOT make
         any network request unless the caller passes `acknowledge_terms=True` (or the CLI flag
         `--i-accept-alphaquery-terms`); the code never accepts the terms on the user's behalf.
Fetched: 2026-09-27 -- one research line fetched all 12 project tickers x 6 series (72 requests,
         1.5 s apart) BEFORE this gate existed; that is the content of
         data/options/iv_history/raw/alphaquery/*.json and alphaquery_iv_daily.csv (756 rows,
         2026-06-29..2026-09-25). The verification pass of 2026-09-27 (verify_iv_master.py)
         flagged the fetch as a ToS conflict, replaced the browser-imitating request headers
         (Mozilla UA + Referer + X-Requested-With) with an honest research User-Agent, added the
         gate, and recommends NO further automated fetching. The cached rows are kept in the
         master table (source_used="alphaquery", source_category="chart_api") because deleting
         them does not undo the fetch; `build_iv_master.py --exclude alphaquery` drops them.
Validation: 2026-09-25 iv-mean(30-Day) vs project CBOE-chain atm_iv_30d of 2026-09-27:
         within +/-0.5 vol-pt for 11/12 tickers (GOOGL -2.1 pt). So "iv-mean" == ATM 30d IV.

Capabilities
------------
get_iv_history          : YES (rolling ~3 months) -- gated, see above. Columns = STANDARD_IV_COLUMNS
                          + iv90, iv30_call_atm, iv30_put_atm. method="direct". iv-call / iv-put
                          are ATM-tenor call/put IVs, not 25-delta, so the 25d columns stay empty.
standardize_raw_dir     : offline; rebuilds alphaquery_iv_daily.csv from the cached raw JSON
                          (no network).
get_daily_prices        : NO  (NotImplementedError)
get_option_chain        : NO
get_earnings_dates      : NO
get_consensus_estimates : NO
"""
from __future__ import annotations

import json
import re
import sys
import time
import pathlib

import numpy as np
import pandas as pd
import requests

from .iv_analytics import STANDARD_IV_COLUMNS

URL = "https://www.alphaquery.com/data/option-statistic-chart"
# Honest identification: no browser imitation, no Referer / XHR headers.
HEADERS = {"User-Agent": "OptionsTradingStrategies-research/1.0 (personal research; polite: <=1 req / 3 s)",
           "Accept": "application/json"}
COMBOS = [("30-Day", "iv-mean"), ("60-Day", "iv-mean"), ("90-Day", "iv-mean"),
          ("30-Day", "iv-call"), ("30-Day", "iv-put"), ("30-Day", "historical-volatility")]
ROOT = pathlib.Path(__file__).resolve().parents[2]
CACHE = ROOT / "data/options/iv_history/alphaquery_iv_daily.csv"
RAW = ROOT / "data/options/iv_history/raw/alphaquery"
EXTRA_COLUMNS = ["iv90", "iv30_call_atm", "iv30_put_atm"]

TERMS_MESSAGE = (
    "AlphaQuery Terms of Use (https://www.alphaquery.com/terms, clause d) prohibit automated access. "
    "This provider makes no request unless you construct it with Provider(acknowledge_terms=True) "
    "(CLI: --i-accept-alphaquery-terms). Offline use of the already-cached raw JSON is available via "
    "standardize_raw_dir()."
)


def _frame_from_series(ticker: str, cols: dict) -> pd.DataFrame:
    idx = sorted(set().union(*[set(s.index) for s in cols.values()]))
    if not idx:
        return pd.DataFrame(columns=STANDARD_IV_COLUMNS + EXTRA_COLUMNS)
    g = lambda k: cols.get(k, pd.Series(dtype=float)).reindex(idx)
    df = pd.DataFrame(dict(date=idx, ticker=ticker.upper(),
                           iv30=g(("30-Day", "iv-mean")).values, iv60=g(("60-Day", "iv-mean")).values,
                           iv_call_25d=np.nan, iv_put_25d=np.nan,
                           hv30=g(("30-Day", "historical-volatility")).values,
                           source="alphaquery", method="direct",
                           iv90=g(("90-Day", "iv-mean")).values,
                           iv30_call_atm=g(("30-Day", "iv-call")).values, iv30_put_atm=g(("30-Day", "iv-put")).values))
    return df[STANDARD_IV_COLUMNS + EXTRA_COLUMNS].reset_index(drop=True)


def _series_from_json(data) -> pd.Series:
    if not data:
        return pd.Series(dtype=float)
    return pd.Series({p["x"][:10]: p.get("value") for p in data}, dtype=float)


def standardize_raw_dir(raw_dir: pathlib.Path = RAW, out_path: pathlib.Path | None = CACHE) -> pd.DataFrame:
    """Offline: raw/alphaquery/<TICKER>_<perType>_<identifier>[_<fetchdate>].json -> standard rows.
    No network. Writes `out_path` when given and returns the DataFrame."""
    pat = re.compile(r"^(?P<t>[A-Z.]+)_(?P<per>\d+-Day)_(?P<ident>[a-z-]+?)(?:_\d{4}-\d{2}-\d{2})?\.json$")
    per_ticker: dict[str, dict] = {}
    for f in sorted(pathlib.Path(raw_dir).glob("*.json")):
        m = pat.match(f.name)
        if not m:
            continue
        key = (m["per"], m["ident"])
        if key not in dict(COMBOS).items() and key not in COMBOS:
            continue
        try:
            data = json.loads(f.read_text())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and "body" in data:          # a saved response wrapper {headers, body}
            data = data["body"]
        if isinstance(data, str):
            data = json.loads(data)
        per_ticker.setdefault(m["t"], {})[key] = _series_from_json(data)
    frames = [_frame_from_series(t, cols) for t, cols in sorted(per_ticker.items())]
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=STANDARD_IV_COLUMNS + EXTRA_COLUMNS)
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)
    if out_path is not None:
        out.to_csv(out_path, index=False)
    return out


class Provider:
    name = "alphaquery"

    def __init__(self, delay: float = 3.0, save_raw: bool = True, acknowledge_terms: bool = False):
        self.delay = delay
        self.save_raw = save_raw
        self.acknowledge_terms = bool(acknowledge_terms)
        self.s = requests.Session()
        self.s.headers.update(HEADERS)

    def _ensure_ack(self):
        if not self.acknowledge_terms:
            raise PermissionError(TERMS_MESSAGE)

    def _series(self, ticker: str, per: str, ident: str) -> pd.Series:
        self._ensure_ack()
        r = self.s.get(URL, params=dict(ticker=ticker, perType=per, identifier=ident), timeout=60)
        r.raise_for_status()
        data = r.json()
        if self.save_raw:
            RAW.mkdir(parents=True, exist_ok=True)
            (RAW / f"{ticker}_{per}_{ident}.json").write_text(r.text)
        return _series_from_json(data)

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        self._ensure_ack()
        cols = {}
        for per, ident in COMBOS:
            try:
                cols[(per, ident)] = self._series(ticker.upper(), per, ident)
            except PermissionError:
                raise
            except Exception as e:
                print(f"[alphaquery_provider] {ticker} {per} {ident}: {e}", file=sys.stderr)
                cols[(per, ident)] = pd.Series(dtype=float)
            time.sleep(self.delay)
        df = _frame_from_series(ticker, cols)
        return df[(df.date >= start) & (df.date <= end)].reset_index(drop=True)

    def update_cache(self, tickers: list[str]) -> pd.DataFrame:
        """Fetch the rolling window for each ticker and merge into the on-disk CSV (dedupe on date+ticker).
        Gated by acknowledge_terms like every network call here."""
        self._ensure_ack()
        frames = [self.get_iv_history(t, "1900-01-01", "2100-01-01") for t in tickers]
        new = pd.concat(frames, ignore_index=True)
        old = pd.read_csv(CACHE) if CACHE.exists() else pd.DataFrame(columns=new.columns)
        allr = pd.concat([old, new], ignore_index=True).drop_duplicates(["date", "ticker"], keep="last")
        allr = allr.sort_values(["ticker", "date"])
        allr.to_csv(CACHE, index=False)
        return allr

    def get_daily_prices(self, tickers, start, end):
        raise NotImplementedError("AlphaQuery: no price download endpoint used here; use yf_provider.")

    def get_option_chain(self, ticker, expiry=None):
        raise NotImplementedError("AlphaQuery: no option-chain endpoint.")

    def get_earnings_dates(self, ticker):
        raise NotImplementedError("AlphaQuery: earnings pages exist but are not parsed here; use yf/sec_edgar.")

    def get_consensus_estimates(self, ticker):
        raise NotImplementedError("AlphaQuery: not available.")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--standardize", action="store_true", help="offline: rebuild alphaquery_iv_daily.csv from raw JSON")
    ap.add_argument("--i-accept-alphaquery-terms", action="store_true",
                    help="required for any live request (see Terms in the module docstring)")
    ap.add_argument("tickers", nargs="*", default=["NVDA"])
    a = ap.parse_args()
    if a.standardize:
        out = standardize_raw_dir()
        print(f"standardized {len(out)} rows -> {CACHE}")
    else:
        p = Provider(acknowledge_terms=a.i_accept_alphaquery_terms)
        for t in a.tickers:
            print(p.get_iv_history(t, "2000-01-01", "2100-01-01").tail())
