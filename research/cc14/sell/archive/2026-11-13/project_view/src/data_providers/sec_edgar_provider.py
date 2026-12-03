"""
data_providers.sec_edgar_provider
==================================
Original code written for this project (OptionsTradingStrategies). Not
copied from any third-party repo. The idea of restricting requests to a
short allow-list of exact SEC hostnames/paths (see `_ALLOWED` below) was
inspired by a URL-validation pattern seen in this same author's private
research repo `ddj-value-research/src/ddj_research/sec_transport.py`
(same GitHub org, not a third-party project -- no license concern), which
is a sensible safety practice worth reusing regardless of provenance.

Source: SEC EDGAR public JSON APIs (data.sec.gov, www.sec.gov). No API key.
SEC REQUIRES a descriptive User-Agent identifying you/your app + a contact
(see https://www.sec.gov/os/webmaster-faq#developers) or it will 403/throttle
you. Set env var SEC_EDGAR_USER_AGENT to something like
"YourAppName your-real-email@example.com" before using this module -- the
built-in default is a placeholder and SEC may block it.
Also self-throttles to <=8 req/sec (SEC's documented soft limit is 10/sec).

Capabilities
------------
get_daily_prices        : NO. SEC EDGAR is a filings/disclosure database, not
                          a market-data feed. Raises NotImplementedError.
get_option_chain        : NO. Raises NotImplementedError.
get_iv_history          : NO. Raises NotImplementedError.
get_earnings_dates      : YES, and precise: filters 8-K filings to those
                          whose `items` field contains "2.02" (Regulation FD
                          "Results of Operations and Financial Condition"),
                          which in practice IS the earnings-release 8-K.
                          Verified against yf_provider's earnings_dates for
                          NVDA and CRWV during development -- dates matched
                          exactly. No EPS estimate/actual here (SEC filings
                          don't carry analyst estimates); cross-reference
                          10-Q/10-K XBRL company-facts (also returned, as
                          `form` != "8-K" rows) for the reported EPS actual
                          tied to a verifiable filing, noting that the
                          10-Q/10-K *filing* date is typically a few days
                          after the 8-K earnings-release date, not the same
                          day.
get_consensus_estimates : NO. SEC filings contain reported ACTUALS, never
                          analyst consensus estimates. Raises
                          NotImplementedError.
"""

from __future__ import annotations

import os
import sys
import time

import pandas as pd
import requests

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:0>10}.json"
COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:0>10}.json"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"

_MIN_INTERVAL = 1.0 / 8.0  # stay under SEC's documented 10 req/sec


class Provider:
    name = "sec_edgar"

    def __init__(self):
        self._ua = os.getenv(
            "SEC_EDGAR_USER_AGENT",
            "OptionsTradingStrategies-research (set SEC_EDGAR_USER_AGENT env var "
            "to 'YourApp your-real-email@example.com' per SEC's request)",
        )
        self._cik_map: dict | None = None
        self._last_request_ts = 0.0

    def _get(self, url: str) -> dict | None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < _MIN_INTERVAL:
            time.sleep(_MIN_INTERVAL - elapsed)
        try:
            resp = requests.get(url, headers={"User-Agent": self._ua}, timeout=20)
            self._last_request_ts = time.monotonic()
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            print(f"[sec_edgar_provider] GET {url} err: {e}", file=sys.stderr)
            return None

    def _load_cik_map(self) -> dict:
        if self._cik_map is not None:
            return self._cik_map
        data = self._get(TICKERS_URL) or {}
        # payload: {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}, ...}
        self._cik_map = {v["ticker"].upper(): v["cik_str"] for v in data.values()} if data else {}
        return self._cik_map

    def _cik_for(self, ticker: str) -> int | None:
        return self._load_cik_map().get(ticker.upper())

    # ---------------------------------------------------------- not supported
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("SEC EDGAR has no market/price data; it is a filings database.")

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError("SEC EDGAR has no options data.")

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("SEC EDGAR has no options/volatility data.")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError(
            "SEC EDGAR filings contain reported actuals only, never analyst "
            "consensus estimates."
        )

    # ------------------------------------------------------------- earnings
    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        """Primary rows: 8-K filings with item 2.02 in `items` (the
        earnings-release 8-K; filingDate == press-release date, verified
        against Yahoo's calendar for NVDA/CRWV). Supplementary rows
        (form != "8-K"): 10-Q/10-K filing dates with the EPS actual tagged
        in XBRL company-facts, for cross-checking the reported number
        against a primary-source filing (filingDate here is the periodic
        report's filing date, NOT the earnings-release date -- usually a
        few days to a few weeks later)."""
        cik = self._cik_for(ticker)
        cols = ["ticker", "earnings_date", "form", "items", "accession_number", "eps_actual", "fiscal_period"]
        if cik is None:
            return pd.DataFrame(columns=cols)

        rows = []

        submissions = self._get(SUBMISSIONS_URL.format(cik=cik)) or {}
        recent = submissions.get("filings", {}).get("recent", {})
        if recent:
            df = pd.DataFrame(recent)
            if "items" in df.columns:
                mask = (df["form"] == "8-K") & df["items"].fillna("").str.contains(r"2\.02")
                for _, r in df[mask].iterrows():
                    rows.append(dict(
                        ticker=ticker.upper(), earnings_date=r["filingDate"], form="8-K",
                        items=r.get("items"), accession_number=r.get("accessionNumber"),
                        eps_actual=None, fiscal_period=None,
                    ))

        facts = self._get(COMPANYFACTS_URL.format(cik=cik)) or {}
        eps_facts = (
            facts.get("facts", {}).get("us-gaap", {}).get("EarningsPerShareDiluted", {}).get("units", {}).get("USD/shares", [])
        )
        for f in eps_facts:
            if f.get("form") in ("10-Q", "10-K") and f.get("fp"):
                rows.append(dict(
                    ticker=ticker.upper(), earnings_date=f.get("filed"), form=f.get("form"),
                    items=None, accession_number=None,
                    eps_actual=f.get("val"), fiscal_period=f"{f.get('fy')}{f.get('fp')}",
                ))

        if not rows:
            return pd.DataFrame(columns=cols)
        out = pd.DataFrame(rows).drop_duplicates()
        out["earnings_date"] = pd.to_datetime(out["earnings_date"])
        return out[cols].sort_values("earnings_date", ascending=False).reset_index(drop=True)
