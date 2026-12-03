"""
data_providers.github_dataset_provider
=======================================
Original code written for this project (OptionsTradingStrategies).

Source : GitHub, MIT-licensed data repository
         "Historic Options Dataset: SPY, IWM, and QQQ Options 2008-2025" (author Philipp Dubach;
         the original philippdubach/historic-options-dataset now returns 404 -- mirror used:)
             https://github.com/waterscep/sks-options-dataset-hist
         Files are Git-LFS parquet, one per year, anonymous download works via
             https://media.githubusercontent.com/media/waterscep/sks-options-dataset-hist/main/data/parquet_qqq/options_<YYYY>.parquet
         (25-86 MB each; 2018-2025 + underlying_prices.parquet downloaded 2026-09-27 into
          data/options/iv_history/raw/github_historic_options_dataset/).
         Content: EVERY listed QQQ contract, EVERY trading day (2011-01 .. 2025-12-15), with
         bid/ask/mark/last, volume, OI, implied_volatility, delta/gamma/theta/vega/rho.
         Only QQQ is relevant to this project (SPY/IWM also available, not downloaded).
License: MIT (repo). Upstream provenance is not stated; the schema is identical to Alpha
         Vantage's paid HISTORICAL_OPTIONS payload, so treat as vendor data re-published by a
         third party -- fine for personal research, do not redistribute commercially.
Quality: per-contract IVs are quantised (many exact repeats such as 0.19048/0.21000) and a
         handful of days carry a ~0.0149 placeholder IV (filtered, floor 3%). Daily ATM IV30
         from this data vs Cboe VXN: ratio 1.10-1.12 stable, corr 0.984 (2018-2025).

Capabilities
------------
get_iv_history          : YES, QQQ only, 2018-01-02..2025-12-15 daily (1996 rows), read from
                          data/options/iv_history/github_historic_options_dataset_iv_daily.csv
                          (built by github_historic_options_dataset_build.py; method
                          "vendor_contract_iv_interp": ATM 30d/60d variance interpolation + 25-delta IVs).
get_option_chain_asof   : BONUS -- full historical QQQ chain for any date in the downloaded years,
                          in base.OPTION_CHAIN_COLUMNS shape (real vendor greeks).
get_daily_prices        : QQQ only, from underlying_prices.parquet.
get_option_chain (live) : NO ; get_earnings_dates : NO ; get_consensus_estimates : NO
"""
from __future__ import annotations

import pathlib, sys
import numpy as np
import pandas as pd

from .base import OPTION_CHAIN_COLUMNS, DAILY_PRICE_COLUMNS, empty_option_chain, empty_daily_prices
from .iv_analytics import STANDARD_IV_COLUMNS

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "data/options/iv_history/raw/github_historic_options_dataset"
CSV = ROOT / "data/options/iv_history/github_historic_options_dataset_iv_daily.csv"
LFS = "https://media.githubusercontent.com/media/waterscep/sks-options-dataset-hist/main/data/parquet_qqq/options_{year}.parquet"


class Provider:
    name = "github_historic_options_dataset"
    tickers = ("QQQ",)

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        if ticker.upper() not in self.tickers or not CSV.exists():
            return pd.DataFrame(columns=STANDARD_IV_COLUMNS)
        df = pd.read_csv(CSV)
        df = df[(df.ticker == ticker.upper()) & (df.date >= start) & (df.date <= end)]
        return df[STANDARD_IV_COLUMNS].reset_index(drop=True)

    def get_option_chain_asof(self, ticker: str, date: str) -> pd.DataFrame:
        if ticker.upper() not in self.tickers:
            return empty_option_chain()
        f = RAW / f"options_{date[:4]}.parquet"
        if not f.exists():
            raise FileNotFoundError(f"{f} not downloaded; curl -L -o {f} {LFS.format(year=date[:4])}")
        d = pd.read_parquet(f)
        d = d[d.date == date]
        if d.empty:
            return empty_option_chain()
        px = self._close_on(date)
        out = pd.DataFrame(dict(ticker=ticker.upper(), expiry=d.expiration.values, strike=d.strike.values,
                                option_type=d["type"].str[0].str.upper().values, bid=d.bid.values, ask=d.ask.values,
                                last=d["last"].values, volume=d.volume.values, open_interest=d.open_interest.values,
                                implied_volatility=d.implied_volatility.values, delta=d.delta.values, gamma=d.gamma.values,
                                vega=d.vega.values, theta=d.theta.values, underlying_price=px, quote_time=date,
                                source=self.name))
        return out[OPTION_CHAIN_COLUMNS]

    def _close_on(self, date: str) -> float:
        f = RAW / "underlying_prices.parquet"
        if not f.exists():
            return float("nan")
        p = pd.read_parquet(f)
        p["date"] = pd.to_datetime(p["date"]).dt.strftime("%Y-%m-%d")
        r = p[p.date == date]
        return float(r["close"].iloc[0]) if len(r) and "close" in r else float("nan")

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        f = RAW / "underlying_prices.parquet"
        if not f.exists() or "QQQ" not in [t.upper() for t in tickers]:
            return empty_daily_prices()
        p = pd.read_parquet(f)
        p["date"] = pd.to_datetime(p["date"])
        p = p[(p.date >= start) & (p.date <= end)]
        p["ticker"] = "QQQ"
        cols = {c: c for c in ["open", "high", "low", "close", "volume"] if c in p.columns}
        return p.rename(columns=cols)[[c for c in DAILY_PRICE_COLUMNS if c in p.columns]].reset_index(drop=True)

    def get_option_chain(self, ticker, expiry=None):
        raise NotImplementedError("Historical dataset only; use get_option_chain_asof(ticker, date).")

    def get_earnings_dates(self, ticker):
        raise NotImplementedError()

    def get_consensus_estimates(self, ticker):
        raise NotImplementedError()


if __name__ == "__main__":
    p = Provider()
    print(p.get_iv_history("QQQ", "2018-01-01", "2100-01-01").describe())
    print(p.get_option_chain_asof("QQQ", "2024-08-05").head())
