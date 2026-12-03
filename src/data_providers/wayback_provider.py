"""
data_providers.wayback_provider
================================
Original code written for this project (OptionsTradingStrategies).

Source : Internet Archive Wayback Machine (https://web.archive.org) captures of
         (a) Yahoo Finance option-chain pages
             https://{finance,au.finance,hk.finance,de.finance,uk.finance,ca.finance,es.finance,
                      it.finance,nz.finance,sg.finance,fr.finance,in.finance}.yahoo.com/quote/<T>/options?date=<epoch>[&straddle=true]
             and https://br.financas.yahoo.com/... . The page HTML embeds the chain JSON for ONE
             expiry (per-contract Yahoo model IV, bid/ask/last, OI) plus the underlying quote.
         (b) Cboe delayed-quote JSON https://cdn.cboe.com/api/global/delayed_quotes/options/<T>.json
             (only 2 captures for our names: NVDA 2023-03-24, MU 2026-06-05; full chain + greeks + iv30).
         Discovery via CDX API: http://web.archive.org/cdx/search/cdx?url=<host>/quote/<T>/options*
         Raw replay: http://web.archive.org/web/<timestamp>id_/<original-url>
Terms  : archive.org Terms of Use (https://archive.org/about/terms.php): non-commercial research.
         Yahoo Finance ToS applies to the underlying content (personal use). Rate: ~1 req/s per
         process with exponential backoff on 429/5xx; CDX queries cached on disk.
Fetched: 2026-09-27.

Pipeline (all in this package):
    wayback_yahoo_fetch.py plan|fetch|parse <TICKERS>   -> raw/wayback_yahoo/{cdx,plans,pages,chains}
    wayback_yahoo_build.py <TICKERS>                    -> data/options/iv_history/wayback_yahoo_iv_daily.csv
    wayback_cboe_build.py                                -> data/options/iv_history/wayback_cboe_iv_daily.csv

What you get (honest summary): a SPARSE, IRREGULAR series -- one to a few captures per month for
NVDA/GOOGL/TSM/MU/INTC 2020-2025 (denser 2022-2024), a handful of points for LITE/CRWV/NBIS/CBRS,
nothing for SOXX/SMH/QQQ (QQQ is covered by github_dataset_provider instead). Most capture days
carry a single expiry, so:
    method = yahoo_contract_iv_interp   : >=2 expiries bracket 30d -> proper total-variance interpolation
    method = yahoo_single_expiry_atm    : one expiry with 14<=DTE<=60 -> its ATM IV used as iv30 proxy
    method = rejected_implausible       : Yahoo page-level IV failure (k/64 placeholders, or ATM IV
                                          outside 0.25x..3x realised hv30) -> IV fields NaN, row kept
Extra columns beyond STANDARD_IV_COLUMNS: iv30_extrapolated, iv60_extrapolated, atm_iv_ref,
ref_expiry, ref_dte, n_expiries, dte_min, dte_max, underlying_price -- use them to filter.

Capabilities
------------
get_iv_history          : YES (sparse; from the two CSVs above; pass strict=True to keep only
                          non-rejected rows with a filled iv30).
get_option_chain_asof   : BONUS -- parsed per-contract Yahoo chain rows for a capture day
                          (from raw/wayback_yahoo/chains/<T>_contracts.parquet).
get_daily_prices / get_option_chain (live) / get_earnings_dates / get_consensus_estimates : NO
"""
from __future__ import annotations

import pathlib, sys
import numpy as np
import pandas as pd

from .iv_analytics import STANDARD_IV_COLUMNS

ROOT = pathlib.Path(__file__).resolve().parents[2]
IVH = ROOT / "data/options/iv_history"
CHAINS = IVH / "raw/wayback_yahoo/chains"
EXTRA = ["iv30_extrapolated", "iv60_extrapolated", "atm_iv_ref", "ref_expiry", "ref_dte", "n_expiries", "dte_min", "dte_max", "underlying_price"]


class Provider:
    name = "wayback"

    def get_iv_history(self, ticker: str, start: str, end: str, strict: bool = False) -> pd.DataFrame:
        frames = []
        for f in (IVH / "wayback_yahoo_iv_daily.csv", IVH / "wayback_cboe_iv_daily.csv"):
            if f.exists():
                d = pd.read_csv(f)
                frames.append(d[d.ticker == ticker.upper()])
        if not frames:
            return pd.DataFrame(columns=STANDARD_IV_COLUMNS + EXTRA)
        df = pd.concat(frames, ignore_index=True)
        df = df[(df.date >= start) & (df.date <= end)]
        if strict:
            df = df[df.iv30.notna() & (df.method != "rejected_implausible")]
        for c in EXTRA:
            if c not in df.columns: df[c] = np.nan
        return df.sort_values("date")[STANDARD_IV_COLUMNS + EXTRA].reset_index(drop=True)

    def get_option_chain_asof(self, ticker: str, date: str) -> pd.DataFrame:
        f = CHAINS / f"{ticker.upper()}_contracts.parquet"
        if not f.exists():
            return pd.DataFrame()
        c = pd.read_parquet(f)
        td = pd.to_datetime(c.quote_epoch, unit="s", utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
        return c[td == date].reset_index(drop=True)

    def get_daily_prices(self, tickers, start, end):
        raise NotImplementedError("Wayback: not a price source; use yf_provider.")

    def get_option_chain(self, ticker, expiry=None):
        raise NotImplementedError("Wayback: historical captures only; use get_option_chain_asof(ticker, date).")

    def get_earnings_dates(self, ticker):
        raise NotImplementedError()

    def get_consensus_estimates(self, ticker):
        raise NotImplementedError()


if __name__ == "__main__":
    print(Provider().get_iv_history(sys.argv[1] if len(sys.argv) > 1 else "NVDA", "2018-01-01", "2100-01-01", strict=True).to_string())
