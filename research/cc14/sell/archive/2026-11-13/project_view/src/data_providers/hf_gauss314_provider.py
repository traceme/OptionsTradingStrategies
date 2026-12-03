"""
data_providers.hf_gauss314_provider
====================================
Original code written for this project (OptionsTradingStrategies).

Source
------
Hugging Face dataset `gauss314/options-IV-SP500`
    https://huggingface.co/datasets/gauss314/options-IV-SP500
    File: data_IV_USA.csv (523 MB, 3.16 M rows, anonymous download via
    https://huggingface.co/datasets/gauss314/options-IV-SP500/resolve/main/data_IV_USA.csv)
    Licence: Apache-2.0 (dataset card). Published for the UCEMA "Applied
    Artificial Intelligence" course; the author does not document the
    upstream option-quote vendor.

Content (verified 2026-09-27): one row per (symbol, trading date) for ~3,900
US optionable symbols (far more than the S&P 500 despite the name),
2019-10-14 -> 2023-07-28, daily. Columns: strikes_spread,
calls/puts_contracts_traded, calls/puts_open_interest, expirations_number,
DITM_IV, ITM_IV, sITM_IV, ATM_IV, sOTM_IV, OTM_IV, DOTM_IV (percent, e.g.
48.17), contracts_number, hv_20/40/60/75/90/120/180/200 (percent), VIX.
Project tickers present: NVDA GOOGL GOOG TSM MU INTC LITE QQQ SMH SOXX
(~935 rows each). Absent: CRWV NBIS CBRS (not listed in that period).

IMPORTANT caveat: `ATM_IV` is an at-the-money IV aggregated across ALL
listed expirations for the day (the card does not state a tenor or the
aggregation), NOT a constant-30-day IV. Its level therefore differs from a
30-day ATM IV (it mixes near-term and LEAPS vol). We still standardise it
into the iv30 column so it can be compared/regressed against the DoltHub
30-day series over the 2019-10 -> 2023-07 overlap, but the `method` column
says 'atm_iv_all_expiries' so nobody mistakes it for a true 30-day number.
hv30 is left empty (only hv_20 / hv_40 exist).

Capabilities
------------
get_daily_prices        : NO
get_option_chain        : NO (aggregates only, no per-contract rows)
get_iv_history          : YES (2019-10-14 -> 2023-07-28, from the local raw copy)
get_earnings_dates      : NO
get_consensus_estimates : NO

Fetched 2026-09-27.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
IV_HISTORY_DIR = PROJECT_ROOT / "data" / "options" / "iv_history"
RAW_DIR = IV_HISTORY_DIR / "raw" / "hf_gauss314"
RAW_FULL = RAW_DIR / "data_IV_USA.csv"
RAW_SUBSET = RAW_DIR / "data_IV_USA_project_tickers.csv"
DOWNLOAD_URL = "https://huggingface.co/datasets/gauss314/options-IV-SP500/resolve/main/data_IV_USA.csv"
PROJECT_TICKERS = ["NVDA", "GOOGL", "GOOG", "TSM", "MU", "INTC", "CRWV", "NBIS", "LITE", "CBRS", "SOXX", "SMH", "QQQ"]


def ensure_raw() -> Path:
    """Return the path of the per-ticker subset, building it from the full
    CSV (downloading the full CSV first if neither is present)."""
    if RAW_SUBSET.exists():
        return RAW_SUBSET
    if not RAW_FULL.exists():
        import requests
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        with requests.get(DOWNLOAD_URL, stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(RAW_FULL, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
    parts = [ch[ch["symbol"].isin(PROJECT_TICKERS)]
             for ch in pd.read_csv(RAW_FULL, chunksize=500_000, index_col=0)]
    pd.concat(parts).to_csv(RAW_SUBSET, index=False)
    return RAW_SUBSET


class Provider:
    name = "hf_gauss314"

    def get_daily_prices(self, tickers, start, end):
        raise NotImplementedError("Dataset has no prices.")

    def get_option_chain(self, ticker, expiry=None):
        raise NotImplementedError("Dataset holds daily aggregates, not per-contract chains.")

    def get_iv_history(self, ticker: str, start: str = "2000-01-01", end: str = "2100-01-01") -> pd.DataFrame:
        """Columns: date, ticker, atm_iv (decimal, all-expiry ATM), sotm_iv,
        otm_iv, sitm_iv, itm_iv, hv_20, hv_40, hv_60, expirations_number,
        contracts_number, source."""
        df = pd.read_csv(ensure_raw())
        df = df[(df["symbol"] == ticker.upper()) & (df["date"] >= start) & (df["date"] <= end)].sort_values("date")
        cols = ["date", "ticker", "atm_iv", "sotm_iv", "otm_iv", "sitm_iv", "itm_iv", "hv_20", "hv_40", "hv_60",
                "expirations_number", "contracts_number", "source"]
        if df.empty:
            return pd.DataFrame(columns=cols)
        return pd.DataFrame({
            "date": df["date"], "ticker": ticker.upper(),
            "atm_iv": df["ATM_IV"] / 100.0, "sotm_iv": df["sOTM_IV"] / 100.0, "otm_iv": df["OTM_IV"] / 100.0,
            "sitm_iv": df["sITM_IV"] / 100.0, "itm_iv": df["ITM_IV"] / 100.0,
            "hv_20": df["hv_20"] / 100.0, "hv_40": df["hv_40"] / 100.0, "hv_60": df["hv_60"] / 100.0,
            "expirations_number": df["expirations_number"], "contracts_number": df["contracts_number"],
            "source": "hf_gauss314",
        }).reset_index(drop=True)

    def get_earnings_dates(self, ticker):
        raise NotImplementedError

    def get_consensus_estimates(self, ticker):
        raise NotImplementedError


def build_standard_file() -> pd.DataFrame:
    p = Provider()
    frames = []
    for t in PROJECT_TICKERS:
        h = p.get_iv_history(t)
        if h.empty:
            continue
        print(f"[hf_gauss314] {t}: {len(h)} rows {h['date'].min()} -> {h['date'].max()}")
        frames.append(pd.DataFrame({
            "date": h["date"], "ticker": t, "iv30": h["atm_iv"], "iv60": np.nan,
            "iv_call_25d": np.nan, "iv_put_25d": np.nan, "hv30": np.nan,
            "source": "hf_gauss314", "method": "atm_iv_all_expiries (NOT constant-30d; see provider docstring)",
        }))
    out = pd.concat(frames, ignore_index=True).sort_values(["ticker", "date"]).reset_index(drop=True)
    out.to_csv(IV_HISTORY_DIR / "hf_gauss314_iv_daily.csv", index=False)
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    build_standard_file()
