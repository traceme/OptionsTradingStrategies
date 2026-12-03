"""
data_providers.stooq_provider
==============================
Original code written for this project (OptionsTradingStrategies). The idea
of using Stooq's plain CSV endpoint as a key-free US-equity backup was
noticed in `opensource-projects/daily_stock_analysis` (MIT license, by
ZhuLinsen, https://github.com/ZhuLinsen/daily_stock_analysis) where it is
used for a single-day realtime-quote fallback; this module is an independent
implementation (different endpoint: the *historical* CSV, not the
single-line quote CSV that project uses) written for full daily-history
backfill rather than a single quote.

Source: Stooq.com public CSV export (no auth, no registration).
Auth: none.

Capabilities
------------
get_daily_prices        : DEGRADED as of 2026-09-27 -- verified by smoke
                          test. `https://stooq.com/q/d/l/?s={ticker}.us&i=d`
                          is documented/designed to return full daily OHLCV
                          history as plain CSV, no key. As tested during
                          this project's smoke test, Stooq now serves a
                          JavaScript proof-of-work bot challenge page
                          (`/__verify`, a SHA-256 grinding puzzle) instead of
                          CSV to plain `requests` calls -- i.e. this endpoint
                          is currently NOT usable without a real browser/JS
                          engine. Code is left in place (the challenge could
                          be geography/IP-dependent or later removed), but
                          treat this provider as broken until you've
                          re-verified it returns CSV for you.
get_option_chain        : NO. Stooq has no options data. Raises
                          NotImplementedError.
get_iv_history          : NO. Raises NotImplementedError.
get_earnings_dates      : NO. Raises NotImplementedError.
get_consensus_estimates : NO. Raises NotImplementedError.
"""

from __future__ import annotations

import sys
import time
from io import StringIO

import pandas as pd
import requests

from .base import empty_daily_prices

URL = "https://stooq.com/q/d/l/?s={symbol}.us&i=d"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}


class Provider:
    name = "stooq"

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        frames = []
        for t in tickers:
            try:
                resp = requests.get(URL.format(symbol=t.lower()), headers=HEADERS, timeout=20)
                resp.raise_for_status()
                text = resp.text.strip()
                if not text or text.upper().startswith("NO DATA") or "Date,Open" not in text:
                    print(f"[stooq_provider] {t}: no data / rate-limited", file=sys.stderr)
                    continue
                df = pd.read_csv(StringIO(text))
                df.columns = [c.lower() for c in df.columns]
                df["date"] = pd.to_datetime(df["date"])
                df = df[(df["date"] >= start) & (df["date"] <= end)]
                df["ticker"] = t.upper()
                frames.append(df[["date", "ticker", "open", "high", "low", "close", "volume"]])
            except Exception as e:
                print(f"[stooq_provider] {t} err: {e}", file=sys.stderr)
            time.sleep(0.3)
        if not frames:
            return empty_daily_prices()
        long = pd.concat(frames, ignore_index=True)
        return long.sort_values(["ticker", "date"]).reset_index(drop=True)

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError("Stooq has no options data.")

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("Stooq has no options/volatility data.")

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Stooq has no earnings-calendar data.")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Stooq has no analyst-estimates data.")
