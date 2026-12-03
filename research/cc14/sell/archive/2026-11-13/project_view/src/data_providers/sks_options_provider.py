"""
data_providers.sks_options_provider
====================================
Original code written for this project (OptionsTradingStrategies).

Source
------
GitHub repository `waterscep/sks-options-dataset-hist` (MIT licence)
    https://github.com/waterscep/sks-options-dataset-hist
    "Historic Stock Options Dataset": EOD option chains for SPY (2008-2025),
    IWM (2008-2025) and QQQ (2011-03-23 -> 2025-12) with bid/ask/mark/last,
    volume, open interest, Black-Scholes IV and greeks; ~53 M rows in total.
    Files are Git-LFS parquet, downloadable anonymously via
    https://media.githubusercontent.com/media/waterscep/sks-options-dataset-hist/main/data/parquet_qqq/options_<YEAR>.parquet
    (QQQ 2018-2025: 8 files, ~380 MB). A second MIT mirror exists:
    https://github.com/anahatsingh-ui/options-dataset-hist .

Provenance caveat: the README cites "Dubach, Philipp -- Historic Options
Dataset: SPY, IWM, and QQQ Options 2008-2025" and points to
github.com/philippdubach/historic-options-dataset, which no longer exists
(404 on 2026-09-27; static.philippdubach.com/data/options/ also 404). Per
lambdaclass/options_portfolio_backtester/data/DATA_NOTICE.md the upstream
"did not document its own sourcing". So: MIT-licensed *repository*, but the
underlying quotes' original vendor/terms are unknown -- fine for personal
research, do not redistribute commercially. Only QQQ is a project ticker;
SPY/IWM were not downloaded.

Schema (parquet): id, contract_id, symbol, expiration, strike, type
('call'/'put'), last, mark, bid, bid_size, ask, ask_size, volume,
open_interest, date, implied_volatility (decimal), delta, gamma, theta,
vega, rho, in_the_money, created_at. ~2,900 contracts / 17 expirations per
QQQ day in 2018. `underlying_prices.parquet` has daily OHLC for the ETF.

Method for the standard file (`sks_options_iv_daily.csv`): per day, build a
base.OPTION_CHAIN_COLUMNS frame (underlying = that day's close from
underlying_prices.parquet, else data/prices_close.csv) and run
iv_analytics.summarize_ticker: ATM IV per expiry = mean(call IV, put IV) at
the strike nearest spot; 30d/60d by total-variance interpolation between
bracketing expirations (never extrapolated -> NaN); 25-delta call/put IV
from the vendor deltas at the expiry nearest 30 DTE. Contracts with
IV <= 0.01 or missing are ignored. method = 'computed_from_chain'.

Capabilities
------------
get_daily_prices        : YES for QQQ (from underlying_prices.parquet)
get_option_chain        : YES, historical, via get_option_chain_asof(ticker, date)
get_iv_history          : YES for QQQ (computed from chains, 2018 -> 2025)
get_earnings_dates      : NO
get_consensus_estimates : NO

Fetched 2026-09-27.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .base import DAILY_PRICE_COLUMNS, OPTION_CHAIN_COLUMNS, empty_option_chain

PROJECT_ROOT = Path(__file__).resolve().parents[2]
IV_HISTORY_DIR = PROJECT_ROOT / "data" / "options" / "iv_history"
RAW_DIR = IV_HISTORY_DIR / "raw" / "github_sks_options"
LFS_BASE = "https://media.githubusercontent.com/media/waterscep/sks-options-dataset-hist/main/data"
SYMBOL_DIRS = {"QQQ": "parquet_qqq", "SPY": "parquet_spy", "IWM": "parquet_iwm"}


def _year_file(symbol: str, year: int) -> Path:
    return RAW_DIR / SYMBOL_DIRS[symbol] / f"options_{year}.parquet"


def _load_underlying(symbol: str) -> pd.DataFrame | None:
    f = RAW_DIR / SYMBOL_DIRS[symbol] / "underlying_prices.parquet"
    if not f.exists():
        return None
    u = pd.read_parquet(f)
    u.columns = [c.lower() for c in u.columns]
    u["date"] = pd.to_datetime(u["date"]).dt.strftime("%Y-%m-%d")
    return u.set_index("date")


def _to_chain(df: pd.DataFrame, symbol: str, spot: float, date: str) -> pd.DataFrame:
    iv = pd.to_numeric(df["implied_volatility"], errors="coerce")
    # the vendor uses sentinel-like values (0.01488 / 9.99512) where its solver
    # failed; 5 of 1,996 QQQ days leaked them into ATM/25d picks before this filter
    iv = iv.where((iv > 0.02) & (iv < 5.0))
    return pd.DataFrame({
        "ticker": symbol, "expiry": df["expiration"].astype(str).str[:10], "strike": df["strike"].astype(float),
        "option_type": df["type"].str[0].str.upper(),
        "bid": df["bid"], "ask": df["ask"], "last": df["last"],
        "volume": df["volume"], "open_interest": df["open_interest"],
        "implied_volatility": iv, "delta": df["delta"], "gamma": df["gamma"], "vega": df["vega"], "theta": df["theta"],
        "underlying_price": spot, "quote_time": date, "source": "sks_options",
    }, columns=OPTION_CHAIN_COLUMNS)


class Provider:
    name = "sks_options"

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        frames = []
        for t in tickers:
            t = t.upper()
            if t not in SYMBOL_DIRS:
                continue
            u = _load_underlying(t)
            if u is None:
                continue
            u = u[(u.index >= start) & (u.index <= end)]
            frames.append(pd.DataFrame({
                "date": u.index, "ticker": t, "open": u.get("open"), "high": u.get("high"),
                "low": u.get("low"), "close": u.get("close"), "volume": u.get("volume"),
            }))
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=DAILY_PRICE_COLUMNS)

    def get_option_chain_asof(self, ticker: str, date: str) -> pd.DataFrame:
        sym = ticker.upper()
        if sym not in SYMBOL_DIRS:
            return empty_option_chain()
        f = _year_file(sym, int(date[:4]))
        if not f.exists():
            return empty_option_chain()
        df = pd.read_parquet(f, filters=[("date", "==", date)])
        if df.empty:
            return empty_option_chain()
        u = _load_underlying(sym)
        spot = float(u.at[date, "close"]) if u is not None and date in u.index else float("nan")
        return _to_chain(df, sym, spot, date)

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        sym = ticker.upper()
        years = sorted(p.stem.split("_")[1] for p in (RAW_DIR / SYMBOL_DIRS.get(sym, "x")).glob("options_*.parquet")) \
            if sym in SYMBOL_DIRS else []
        if not years:
            return empty_option_chain()
        last = pd.read_parquet(_year_file(sym, int(years[-1])), columns=["date"])["date"].max()
        chain = self.get_option_chain_asof(sym, str(last)[:10])
        return chain[chain["expiry"] == expiry] if expiry else chain

    def get_iv_history(self, ticker: str, start: str = "2018-01-01", end: str = "2100-01-01") -> pd.DataFrame:
        """Computed 30d/60d ATM IV + 25-delta IVs per trading day from the
        local parquet chains. Columns: date, ticker, iv_30d, iv_60d,
        call_25d_iv, put_25d_iv, ref_expiry, ref_dte, underlying_price,
        n_contracts, source."""
        from .iv_analytics import summarize_ticker
        sym = ticker.upper()
        cols = ["date", "ticker", "iv_30d", "iv_60d", "call_25d_iv", "put_25d_iv", "ref_expiry", "ref_dte",
                "underlying_price", "n_contracts", "source"]
        if sym not in SYMBOL_DIRS:
            return pd.DataFrame(columns=cols)
        u = _load_underlying(sym)
        px = None
        pc = PROJECT_ROOT / "data" / "prices_close.csv"
        if pc.exists():
            px = pd.read_csv(pc, parse_dates=["date"]).set_index("date")
        recs = []
        for year in range(int(start[:4]), int(end[:4]) + 1):
            f = _year_file(sym, year)
            if not f.exists():
                continue
            df = pd.read_parquet(f, columns=["expiration", "strike", "type", "last", "bid", "ask", "volume",
                                             "open_interest", "date", "implied_volatility", "delta", "gamma",
                                             "theta", "vega"])
            df["date"] = df["date"].astype(str).str[:10]
            df = df[(df["date"] >= start) & (df["date"] <= end)]
            for d, g in df.groupby("date", sort=True):
                spot = float("nan")
                if u is not None and d in u.index:
                    spot = float(u.at[d, "close"])
                if (not spot or np.isnan(spot)) and px is not None and sym in px.columns and pd.Timestamp(d) in px.index:
                    spot = float(px.at[pd.Timestamp(d), sym])
                if not spot or np.isnan(spot):
                    continue
                s = summarize_ticker(sym, _to_chain(g, sym, spot, d))
                recs.append(dict(
                    date=d, ticker=sym,
                    iv_30d=s["atm_iv_30d"] if s["atm_iv_30d_extrapolated"] is False else np.nan,
                    iv_60d=s["atm_iv_60d"] if s["atm_iv_60d_extrapolated"] is False else np.nan,
                    call_25d_iv=s["call_25delta_iv"], put_25d_iv=s["put_25delta_iv"],
                    ref_expiry=s["ref_expiry"], ref_dte=s["ref_dte"], underlying_price=spot,
                    n_contracts=len(g), source="sks_options"))
            print(f"[sks_options] {sym} {year}: {len(df['date'].unique())} days", flush=True)
        return pd.DataFrame(recs, columns=cols)

    def get_earnings_dates(self, ticker):
        raise NotImplementedError

    def get_consensus_estimates(self, ticker):
        raise NotImplementedError


def build_standard_file(tickers=("QQQ",)) -> pd.DataFrame:
    p = Provider()
    frames = []
    for t in tickers:
        h = p.get_iv_history(t)
        if h.empty:
            continue
        h.to_csv(RAW_DIR / f"{t}_chain_summary_daily.csv", index=False)
        frames.append(pd.DataFrame({
            "date": h["date"], "ticker": t, "iv30": h["iv_30d"], "iv60": h["iv_60d"],
            "iv_call_25d": h["call_25d_iv"], "iv_put_25d": h["put_25d_iv"], "hv30": np.nan,
            "source": "sks_options", "method": "computed_from_chain",
        }))
        print(f"[sks_options] {t}: {len(h)} days {h['date'].min()} -> {h['date'].max()}; "
              f"iv30 ok {h['iv_30d'].notna().sum()}, iv60 ok {h['iv_60d'].notna().sum()}")
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    out.to_csv(IV_HISTORY_DIR / "sks_options_iv_daily.csv", index=False)
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    build_standard_file()
