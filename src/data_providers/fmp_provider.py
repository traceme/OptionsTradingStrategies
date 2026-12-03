"""
data_providers.fmp_provider
=============================
Original code written for this project. Written directly against Financial
Modeling Prep's public REST API docs (https://site.financialmodelingprep.com/
developer/docs), not copied from OpenBB's `openbb_fmp` provider (AGPL-3.0).

Source: financialmodelingprep.com REST API.
Auth: REQUIRED. Set env var FMP_API_KEY. Free signup gives a key with a
small daily quota (FMP's free-tier limits and endpoint gating have changed
several times; as of this writing the free key is heavily restricted --
many endpoints, including analyst estimates and options, are paid-tier
only. VERIFY CURRENT LIMITS IN YOUR OWN FMP DASHBOARD before relying on
this for anything beyond spot checks.) Use this as a BACKUP daily-price
source, not primary.

Capabilities
------------
get_daily_prices        : yes (free tier, at least for the tickers/date
                           ranges tested during development), via
                           /stable/historical-price-eod/full.
get_option_chain        : NO on the free tier -- FMP's options endpoints
                           are gated to paid plans. Raises
                           NotImplementedError.
get_iv_history          : NO. Raises NotImplementedError.
get_earnings_dates      : PARTIALLY -- /stable/earnings (historical +
                           upcoming earnings calendar) has worked on some
                           free keys historically but FMP has moved this
                           behind paid tiers before; treat as
                           best-effort and confirm with your own key.
get_consensus_estimates : NO on the free tier -- /stable/analyst-estimates
                           is paid-tier gated as of FMP's current pricing.
                           Raises NotImplementedError.
"""

from __future__ import annotations

import os
import sys

import pandas as pd
import requests

from .base import empty_daily_prices

API_BASE = "https://financialmodelingprep.com/stable"


class FMPAuthError(RuntimeError):
    pass


class Provider:
    name = "fmp"

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.environ.get("FMP_API_KEY")

    def _require_key(self) -> str:
        if not self.api_key:
            raise FMPAuthError(
                "FMP_API_KEY not set. Free signup at "
                "https://site.financialmodelingprep.com/register -- note many "
                "endpoints are paid-tier only, verify in your dashboard."
            )
        return self.api_key

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        key = self._require_key()
        frames = []
        for t in tickers:
            try:
                resp = requests.get(
                    f"{API_BASE}/historical-price-eod/full",
                    params={"symbol": t, "from": start, "to": end, "apikey": key},
                    timeout=20,
                )
                resp.raise_for_status()
                payload = resp.json()
            except Exception as e:
                print(f"[fmp_provider] {t} history err: {e}", file=sys.stderr)
                continue
            if not payload:
                continue
            df = pd.DataFrame(payload)
            if df.empty:
                continue
            df["ticker"] = t
            frames.append(df)
        if not frames:
            return empty_daily_prices()
        out = pd.concat(frames, ignore_index=True)
        out = out.rename(columns={"date": "date", "open": "open", "high": "high",
                                   "low": "low", "close": "close", "volume": "volume"})
        return out[["date", "ticker", "open", "high", "low", "close", "volume"]].sort_values(
            ["ticker", "date"]).reset_index(drop=True)

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError(
            "FMP's options-chain endpoints are gated to paid plans; not "
            "available on the free tier."
        )

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("FMP does not offer a historical implied-volatility endpoint.")

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        key = self._require_key()
        try:
            resp = requests.get(
                f"{API_BASE}/earnings", params={"symbol": ticker, "apikey": key}, timeout=20,
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            print(f"[fmp_provider] {ticker} earnings err: {e}", file=sys.stderr)
            return pd.DataFrame(columns=["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"])
        if not payload:
            return pd.DataFrame(columns=["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"])
        df = pd.DataFrame(payload)
        df["ticker"] = ticker.upper()
        df = df.rename(columns={"date": "earnings_date", "epsEstimated": "eps_estimate", "eps": "eps_actual"})
        if "eps_estimate" in df.columns and "eps_actual" in df.columns:
            df["surprise_pct"] = (df["eps_actual"] - df["eps_estimate"]) / df["eps_estimate"].abs() * 100
        else:
            df["surprise_pct"] = float("nan")
        keep = [c for c in ["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct"] if c in df.columns]
        return df[keep]

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError(
            "FMP's /stable/analyst-estimates endpoint is paid-tier gated as of "
            "current FMP pricing; not available on the free key."
        )
