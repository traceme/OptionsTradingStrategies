"""
data_providers.cboe_volindex_provider
======================================
Original code written for this project (OptionsTradingStrategies).

Source : Cboe's free daily history of its volatility INDICES (not per-stock option chains):
             https://cdn.cboe.com/api/global/us_indices/daily_prices/<INDEX>_History.csv
         (307-redirects to cdn-api.cboe.com; CSV columns DATE,OPEN,HIGH,LOW,CLOSE; updated daily).
         Relevant to this project (checked 2026-09-27, all still updating, last row 2026-09-25):
             VXN   Cboe Nasdaq-100 Volatility Index   2009-09-14 ->   proxy for QQQ 30d IV
             VXGOG Cboe Equity VIX on Google          2011-01-07 ->   proxy for GOOGL/GOOG 30d IV
         (VXAPL/VXAZN/VXGS/VXIBM also exist; no Cboe single-stock vol index for NVDA/TSM/MU/INTC
          or the newer names.)
Auth   : none. Descriptive research User-Agent (verified 2026-09-27: HTTP 200; no browser imitation needed).
Terms  : Cboe website terms -- index data for personal/non-commercial use; attribution
         "Cboe Global Markets". https://www.cboe.com/us/indices/dashboard/
Method : "index_proxy_<IDX>". These are VIX-methodology (variance-swap, OTM-wing-weighted) 30-day
         indices, so they run ABOVE the ATM 30d IV: measured on the 2026-06-29..2026-09-25 overlap
         with AlphaQuery iv-mean, VXGOG/GOOGL_ATM = 1.05x (corr 0.995), VXN/QQQ_ATM = 1.13x
         (corr 0.994); vs the GitHub QQQ chain dataset 2018-2025, VXN/ATM = 1.10-1.12x (corr 0.984).
         Divide by ~1.1 to approximate ATM IV, or use the ratio as-is for relative/percentile work.

Capabilities
------------
get_iv_history          : YES for QQQ, GOOGL, GOOG only (iv30 = index close / 100). Others -> empty.
get_daily_prices        : NO ; get_option_chain : NO ; get_earnings_dates : NO ; get_consensus_estimates : NO
"""
from __future__ import annotations

import io, sys, pathlib
import numpy as np
import pandas as pd
import requests

from .iv_analytics import STANDARD_IV_COLUMNS

URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{idx}_History.csv"
HEADERS = {"User-Agent": "OptionsTradingStrategies-research/1.0 (personal research; contact via GitHub)"}
TICKER_TO_INDEX = {"QQQ": "VXN", "GOOGL": "VXGOG", "GOOG": "VXGOG"}
ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "data/options/iv_history/raw/cboe_vol_indices"


class Provider:
    name = "cboe_volindex"

    def fetch_index(self, idx: str, save_raw: bool = True) -> pd.DataFrame:
        r = requests.get(URL.format(idx=idx), headers=HEADERS, timeout=60, allow_redirects=True)
        r.raise_for_status()
        if save_raw:
            RAW.mkdir(parents=True, exist_ok=True)
            (RAW / f"{idx}_History.csv").write_text(r.text)
        df = pd.read_csv(io.StringIO(r.text))
        df["date"] = pd.to_datetime(df["DATE"], format="%m/%d/%Y").dt.strftime("%Y-%m-%d")
        return df

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        idx = TICKER_TO_INDEX.get(ticker.upper())
        if idx is None:
            return pd.DataFrame(columns=STANDARD_IV_COLUMNS)
        d = self.fetch_index(idx)
        d = d[(d.date >= start) & (d.date <= end)]
        return pd.DataFrame(dict(date=d.date.values, ticker=ticker.upper(), iv30=d.CLOSE.values / 100.0,
                                 iv60=np.nan, iv_call_25d=np.nan, iv_put_25d=np.nan, hv30=np.nan,
                                 source="cboe_vol_index", method=f"index_proxy_{idx}"))[STANDARD_IV_COLUMNS]

    def get_daily_prices(self, tickers, start, end):
        raise NotImplementedError("Use cboe_provider / yf_provider.")

    def get_option_chain(self, ticker, expiry=None):
        raise NotImplementedError("Use cboe_provider for the live chain.")

    def get_earnings_dates(self, ticker):
        raise NotImplementedError()

    def get_consensus_estimates(self, ticker):
        raise NotImplementedError()


if __name__ == "__main__":
    print(Provider().get_iv_history(sys.argv[1] if len(sys.argv) > 1 else "QQQ", "2018-01-01", "2100-01-01").tail())
