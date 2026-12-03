"""
data_providers.cboe_indices_provider
=====================================
Original code written for this project (OptionsTradingStrategies). Two
parallel research lines each drafted this module on 2026-09-27; this file is
the merged version (standard-column `get_iv_history`, raw `get_index_history`,
`build_standard_csv`, `--extra/--offline/--refresh` CLI, SOXX/SPY proxies).

Source
------
Cboe public index history CSVs (no account, no key; follow one 307 redirect to
cdn-api.cboe.com. A descriptive research User-Agent is sufficient -- verified
2026-09-27 by verify_iv_master.py: HTTP 200 with "OptionsTradingStrategies-research/1.0"
and even with the default python-requests UA; the earlier browser-imitating UA was removed):
    https://cdn.cboe.com/api/global/us_indices/daily_prices/{SYMBOL}_History.csv
    -> columns DATE (MM/DD/YYYY), OPEN, HIGH, LOW, CLOSE (a few single-value
       indices are DATE,<SYMBOL>), values in vol points (33.62 == 33.62%).
Index catalogue used to discover the symbols (2,464 entries, 133 vol-related):
    https://cdn.cboe.com/api/global/us_indices/definitions/all_indices.json
Methodology (v9.0, 2026-03-30):
    https://cdn-api.cboe.com/api/global/us_indices/governance/Volatility_Index_Methodology_Selected_Broad_Based_Index_Equity_and_ETF_Volatility_Indices.pdf

Index -> project ticker mapping (methodology PDF section 2.1 checked):

    VXGOG  Cboe Google VIX Index (GOOG Class-C PM-settled weeklys, 30-day
           bracket)                       2011-01-07 -> present  -> GOOGL (proxy:
           same issuer, Class A; live iv30 GOOG 31.245 vs GOOGL 31.362 on
           2026-09-25, 0.1 pt apart)
    VXN    Cboe NASDAQ-100 Volatility Index (NDX/NDXP options)
                                          2009-09-14 -> present  -> QQQ (proxy: QQQ tracks NDX)
    VXSMH  Cboe Semiconductor ETF Volatility Index (SMH monthlies, >=7 DTE)
                                          2025-09-16 -> present  -> SMH (exact)
                                                                 -> SOXX (proxy: no SOXX
           index exists; SOXX iv30 runs systematically above SMH: 37.6 vs 32.8
           live on 2026-09-25)
    VIX    Cboe Volatility Index (SPX)    1990-01-02 -> present  -> SPY (proxy, market level)

    Not available: no Cboe VIX-style index exists for NVDA, TSM, MU, INTC,
    LITE, CRWV, NBIS, CBRS (VXNVDA/VXTSM/VXMU/VXINTC/VXQQQ/VXSOX/VXSOXX etc.
    all 403 and absent from the catalogue). VXAPL/VXAZN/VXGS/VXIBM exist and
    are cached as extras (they have NOT been discontinued: 248-252 rows per
    year 2011-2026, no gaps).

Methodology caveat (matters when mixing with ATM-IV sources): a VIX-style
index is a variance-swap-like weighted strip of OTM puts and calls
interpolated to 30 calendar days, so it sits ABOVE the at-the-money 30-day IV
by roughly the skew premium. 2026-09-25: GOOGL 33.62 (VXGOG) vs 32.96 (our
chain ATM-30d) vs 31.36 (Cboe live iv30); QQQ 20.87 / 18.32 / 18.05; SMH
37.22 / 33.26 / 32.85. Over 2018-2025 VXN averages 2.2 vol-pts above the
QQQ ATM-30d IV computed from the sks_options chains (corr 0.98). Use levels
for percentiles/regime, changes directly; subtract 2-4 pts (or use the
day's chain) when pricing covered calls.

Terms
-----
cboe.com/terms: "view, print and download one copy of the Materials for your
personal non-commercial use ... may not otherwise copy, reproduce ... or
distribute"; cboe.com/global-disclaimers: index values "may not be ...
reproduced, or distributed in any form ... without the prior written
permission of Cboe". -> personal research OK; do NOT republish the CSVs or
derived datasets. www.cboe.com robots.txt only disallows /book/ and volume
reports; both cdn hosts return S3 AccessDenied for /robots.txt.

Capabilities
------------
get_daily_prices        : NO (NotImplementedError)
get_option_chain        : NO (NotImplementedError; cboe_provider has the chain)
get_iv_history          : YES for GOOGL, QQQ, SMH, SOXX, SPY -- returns the
                          project's standard 9 columns; iv30 = index close/100.
get_index_history       : (extra) raw OHLC history of ANY Cboe index symbol.
get_earnings_dates      : NO
get_consensus_estimates : NO

Fetched 2026-09-27.
"""

from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

BASE_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{symbol}_History.csv"
CATALOG_URL = "https://cdn.cboe.com/api/global/us_indices/definitions/all_indices.json"
HEADERS = {"User-Agent": "OptionsTradingStrategies-research/1.0 (personal research; contact via GitHub)"}
THROTTLE_S = 0.5

# project ticker -> (Cboe index symbol, method label, relationship note)
INDEX_MAP = {
    "GOOGL": ("VXGOG", "direct_vix_methodology(GOOG_classC_options)",
              "proxy: Cboe Google VIX is built from GOOG (Class C) options"),
    "QQQ": ("VXN", "index_vix_methodology(NDX_options)", "proxy: NDX options; QQQ tracks NDX"),
    "SMH": ("VXSMH", "direct_vix_methodology", "exact: Cboe Semiconductor ETF (SMH) Volatility Index"),
    "SOXX": ("VXSMH", "proxy_vix_methodology(SMH_index_VXSMH)", "proxy: no SOXX index; SMH index used"),
    "SPY": ("VIX", "index_vix_methodology(SPX_options)", "proxy: SPX options; market-level reference"),
}
EXTRA_INDICES = ["VIX3M", "VIX9D", "VIXEQ", "VXAPL", "VXAZN", "VXIBM", "VXGS"]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
IV_HISTORY_DIR = PROJECT_ROOT / "data" / "options" / "iv_history"
RAW_DIR = IV_HISTORY_DIR / "raw" / "cboe_indices"
STANDARD_COLUMNS = ["date", "ticker", "iv30", "iv60", "iv_call_25d", "iv_put_25d", "hv30", "source", "method"]


def _parse_history_csv(raw: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw))
    df.columns = [c.strip().lower() for c in df.columns]
    if "close" not in df.columns and len(df.columns) == 2:      # DATE,<SYMBOL> layout
        df = df.rename(columns={df.columns[1]: "close"})
        for c in ("open", "high", "low"):
            df[c] = df["close"]
    df["date"] = pd.to_datetime(df["date"], format="%m/%d/%Y")
    return df.sort_values("date").reset_index(drop=True)


def fetch_index_history(symbol: str, save_raw: bool = True) -> pd.DataFrame:
    """Download {symbol}_History.csv -> DataFrame [date, open, high, low, close] (vol points)."""
    url = BASE_URL.format(symbol=symbol.upper())
    resp = requests.get(url, headers=HEADERS, timeout=30, allow_redirects=True)
    resp.raise_for_status()
    if save_raw:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        (RAW_DIR / f"{symbol.upper()}_History.csv").write_bytes(resp.content)
    time.sleep(THROTTLE_S)
    return _parse_history_csv(resp.content)


def get_index_history(symbol: str, offline: bool = False, refresh: bool = False) -> pd.DataFrame:
    """Raw OHLC history for any Cboe index symbol, from the local cache in
    RAW_DIR when present (unless refresh=True), else downloaded."""
    f = RAW_DIR / f"{symbol.upper()}_History.csv"
    if f.exists() and not refresh:
        return _parse_history_csv(f.read_bytes())
    if offline:
        raise FileNotFoundError(f"{f} not cached and offline=True")
    return fetch_index_history(symbol)


def fetch_catalog(refresh: bool = False) -> list[dict]:
    f = RAW_DIR / "all_indices.json"
    if f.exists() and not refresh:
        return json.loads(f.read_text())
    resp = requests.get(CATALOG_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    f.write_bytes(resp.content)
    return resp.json()


class Provider:
    name = "cboe_indices"

    def __init__(self, offline: bool = False, refresh: bool = False):
        self.offline, self.refresh = offline, refresh

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("Cboe index CSVs are vol indices, not stock prices.")

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError("Use cboe_provider for the delayed-quotes option chain.")

    def get_index_history(self, symbol: str) -> pd.DataFrame:
        return get_index_history(symbol, self.offline, self.refresh)

    def get_iv_history(self, ticker: str, start: str = "1900-01-01", end: str = "2100-01-01") -> pd.DataFrame:
        """Standard 9 columns (date, ticker, iv30, iv60, iv_call_25d,
        iv_put_25d, hv30, source, method). iv30 = index CLOSE / 100 rounded to
        4 dp; the other IV columns are empty (an index is one number).
        Empty frame for tickers with no mapped Cboe index."""
        sym = ticker.upper()
        if sym not in INDEX_MAP:
            return pd.DataFrame(columns=STANDARD_COLUMNS)
        idx, method, _rel = INDEX_MAP[sym]
        try:
            df = self.get_index_history(idx)
        except Exception as e:
            print(f"[cboe_indices] {idx} fetch err: {e}", file=sys.stderr)
            return pd.DataFrame(columns=STANDARD_COLUMNS)
        df = df[(df["date"] >= pd.Timestamp(start)) & (df["date"] <= pd.Timestamp(end))]
        df = df[df["close"].notna() & (df["close"] > 0)]
        return pd.DataFrame({
            "date": df["date"].dt.strftime("%Y-%m-%d"), "ticker": sym,
            "iv30": (df["close"] / 100.0).round(4), "iv60": np.nan,
            "iv_call_25d": np.nan, "iv_put_25d": np.nan, "hv30": np.nan,
            "source": f"cboe_indices:{idx}", "method": method,
        }, columns=STANDARD_COLUMNS).reset_index(drop=True)

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Not an earnings source.")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Not an estimates source.")


def build_standard_csv(offline: bool = False, refresh: bool = False, extra: bool = True) -> pd.DataFrame:
    """Write <IV_HISTORY_DIR>/cboe_indices_iv_daily.csv (GOOGL, QQQ, SMH, SOXX,
    SPY) and, with extra=True, also cache EXTRA_INDICES raw CSVs for
    iv_proxy.py / reference."""
    p = Provider(offline=offline, refresh=refresh)
    frames = []
    for t in INDEX_MAP:
        h = p.get_iv_history(t)
        if h.empty:
            continue
        frames.append(h)
        print(f"[cboe_indices] {t} <- {INDEX_MAP[t][0]}: {len(h)} rows {h['date'].min()} -> {h['date'].max()}")
    if extra:
        for s in EXTRA_INDICES:
            try:
                d = get_index_history(s, offline, refresh)
                print(f"[cboe_indices] extra {s}: {len(d)} rows {d['date'].min().date()} -> {d['date'].max().date()}")
            except Exception as e:
                print(f"[cboe_indices] extra {s} skipped: {e}", file=sys.stderr)
    out = pd.concat(frames, ignore_index=True).sort_values(["ticker", "date"]).reset_index(drop=True)
    IV_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(IV_HISTORY_DIR / "cboe_indices_iv_daily.csv", index=False)
    print(f"[cboe_indices] wrote {IV_HISTORY_DIR / 'cboe_indices_iv_daily.csv'}: {len(out)} rows")
    return out


build_standard_file = build_standard_csv   # backwards-compatible alias


if __name__ == "__main__":
    import argparse
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    ap = argparse.ArgumentParser(description="Cboe volatility-index history -> standard iv_history CSV")
    ap.add_argument("--offline", action="store_true", help="only use cached raw CSVs")
    ap.add_argument("--refresh", action="store_true", help="re-download even if cached")
    ap.add_argument("--no-extra", dest="extra", action="store_false", help="skip caching EXTRA_INDICES")
    a = ap.parse_args()
    build_standard_csv(offline=a.offline, refresh=a.refresh, extra=a.extra)
