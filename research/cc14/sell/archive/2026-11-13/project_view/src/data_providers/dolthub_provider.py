"""
data_providers.dolthub_provider
================================
Original code written for this project (OptionsTradingStrategies).

COORDINATION NOTE (2026-09-27) -- see dolthub_provider.NOTES.md before editing
-----------------------------------------------------------------------------
Two agents worked this channel concurrently; this file is canonical. Fixes
that MUST survive any regeneration:
  FIX-1  spot for ATM selection = put-call-parity forward from the chain
         (_spot_from_parity, median over the 3 strikes straddling the forward,
         delta~0.5 single-strike as secondary), FIRST; data/prices_close.csv
         is split-ADJUSTED while strikes are as-traded (NVDA 2019: ~$150
         strikes vs ~$3.9 adjusted close), so it is only a gated fallback
         (close must lie inside the chain's strike range).
  FIX-2  to_trading_date(): stamp -> last trading day <= stamp via the
         prices_close.csv calendar (Saturday stamps in 2019 = Friday close;
         holiday stamps repeat the prior session's iv/hv values and chain).
  FIX-3  available_dates() reads the cached raw/dolthub/volatility_history_<T>.csv
         first; the API query `WHERE act_symbol=... ORDER BY date` is a full
         scan of 1.9M rows and hits the ~55 s server deadline under load
         (this killed two --chains runs on 2026-09-27).
  Validation with FIX-1 applied: chain-derived ATM 30d IV vs volatility_history
  .iv_current on 325 overlapping (date, ticker): MAD 0.0051, corr 0.9966.
  OPT-04 (2026-09-28) write protection, additive only:
         the canonical tree raw/dolthub/ is frozen (research/manifests/inputs_2026-09-28.json)
         and sealed by raw/dolthub/_COMPLETE.json. CLI write actions without
         --out-root refuse (exit 3) unless --force; --out-root DIR sends every
         write to DIR (raw -> DIR/raw, standardized CSVs -> DIR) and reads fall
         back to the canonical tree. Every run that writes a collection tree
         writes _IN_PROGRESS_dolthub_provider.json first and atomically writes
         _COMPLETE.json at the end (status=partial if any chain request failed
         or --max-requests stopped it).

Source
------
DoltHub public database `post-no-preference/options`
    https://www.dolthub.com/repositories/post-no-preference/options
    SQL read API (no account, no token):
    https://www.dolthub.com/api/v1alpha1/post-no-preference/options/master?q=<SQL>

    Tables (verified 2026-09-27 via `SHOW TABLES` / `DESCRIBE`):
      volatility_history(date, act_symbol, hv_current, hv_week_ago, hv_month_ago,
                         hv_year_high, hv_year_high_date, hv_year_low, hv_year_low_date,
                         iv_current, iv_week_ago, iv_month_ago, iv_year_high,
                         iv_year_high_date, iv_year_low, iv_year_low_date)
          -> one row per (date, symbol): a 30-day-style IV index and a
             30-day-style historical vol, as decimals (0.2999 = 29.99%).
      option_chain(date, act_symbol, expiration, strike, call_put, bid, ask,
                   vol, delta, gamma, theta, vega, rho)
          -> EOD per-contract quotes with the vendor's IV (`vol`) and greeks.
             No volume / open interest / underlying price columns.

    Coverage verified 2026-09-27 (volatility_history):
      NVDA/GOOGL/MU/INTC : 2019-02-09 -> 2026-09-25 (~1280 rows each)
      LITE               : 2019-05-25 -> 2026-09-25 (1267 rows)
      TSM                : 2019-05-10 -> 2020-12-02 only (176 rows; ADR dropped by the source)
      QQQ/SOXX/SMH       : 0 rows (ETFs are not in this database)
      CRWV/NBIS/CBRS     : 0 rows (2025-26 IPOs not in this database)
    Frequency: weekly (Saturday-dated = Friday close) in 2019, ~3/week 2020-23,
    daily trading days from 2024 onward. Early option_chain rows are sparse
    (e.g. NVDA 2020-01-04: 66 contracts / 3 expirations, all <= 48 DTE), so
    60-day IV is often not computable before ~2021.

Licence / terms
---------------
The database ships a LICENSE.md in its `dolt_docs` table (read 2026-09-27):
**Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)**.
Attribution: "post-no-preference/options on DoltHub". Derived data files
that are redistributed must carry the same licence. DoltHub's robots.txt
(2026-09-27) only disallows /graphql/ and compare/pull pages; the SQL API is
not disallowed. The API is unauthenticated for public databases, returns at
most 1000 rows per call, and aborts a query after ~30-50 s ("context
deadline exceeded"), so every query here is scoped to one (symbol, date) or
paginated with `date > last ORDER BY date LIMIT 1000`. We sleep
`THROTTLE_S` between calls.

Capabilities
------------
get_daily_prices        : NO (raise NotImplementedError). Sister database
                          post-no-preference/stocks has OHLCV but this module
                          is scoped to options.
get_option_chain        : YES (historical!). `get_option_chain_asof(ticker,
                          date)` returns one day's EOD chain; `get_option_chain`
                          returns the most recent available day. No volume /
                          OI / last; `underlying_price` = put-call-parity
                          implied spot from the chain (delta~0.5 strike);
                          data/prices_close.csv is split-ADJUSTED and is only
                          a last-resort fallback (adjusted closes do not match
                          as-traded historical strikes).
get_iv_history          : YES -- direct 30-day IV (iv_current) and 30-day
                          HV (hv_current) from volatility_history.
get_earnings_dates      : YES via sister DB post-no-preference/earnings
                          (earnings_calendar; covers all 12 tickers incl.
                          CRWV/NBIS/CBRS and future scheduled dates).
get_consensus_estimates : YES via post-no-preference/earnings.eps_estimate --
                          historical snapshots of consensus EPS per fiscal
                          period (estimate-revision time series).

Fetched for this project on 2026-09-27; see README.md "iv_history" section.
"""

from __future__ import annotations

import math
import sys
import time
from datetime import date as _date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import requests

from .base import OPTION_CHAIN_COLUMNS, empty_option_chain

OWNER, REPO, BRANCH = "post-no-preference", "options", "master"
EARNINGS_REPO = "post-no-preference/earnings"   # sister DB: earnings_calendar, eps_estimate, eps_history, ...
BASE_URL = f"https://www.dolthub.com/api/v1alpha1/{OWNER}/{REPO}/{BRANCH}"
HEADERS = {"User-Agent": "OptionsTradingStrategies-research/1.0 (personal research; contact via GitHub)"}
THROTTLE_S = 1.0           # polite gap between API calls (<= 1 request/s/process)
MAX_ROWS_PER_CALL = 1000   # hard cap observed on the v1alpha1 API
PROJECT_ROOT = Path(__file__).resolve().parents[2]
PRICES_CSV = PROJECT_ROOT / "data" / "prices_close.csv"

_last_call_ts = 0.0


def _sql(query: str, timeout: int = 90, retries: int = 2, repo: str | None = None) -> list[dict]:
    """Run one read-only SQL query against the public DoltHub API.
    `repo` = "owner/name" overrides the default options database (used for
    the sister earnings DB). Raises RuntimeError on API-side query errors
    (after retries)."""
    global _last_call_ts
    url = BASE_URL if repo is None else f"https://www.dolthub.com/api/v1alpha1/{repo}/{BRANCH}"
    for attempt in range(retries + 1):
        gap = THROTTLE_S - (time.time() - _last_call_ts)
        if gap > 0:
            time.sleep(gap)
        _last_call_ts = time.time()
        try:
            resp = requests.get(f"{url}?q={quote(query, safe='')}", headers=HEADERS, timeout=timeout)
        except requests.RequestException as e:
            if attempt == retries:
                raise
            time.sleep(2 * (attempt + 1))
            continue
        if resp.status_code == 429:
            wait = float(resp.headers.get("Retry-After", 30) or 30)
            print(f"[dolthub] 429 rate limited, sleeping {wait:.0f}s", file=sys.stderr)
            time.sleep(min(wait, 120))
            continue
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("query_execution_status") != "Success":
            msg = payload.get("query_execution_message", "")
            if attempt < retries and "deadline" in msg:
                time.sleep(3)
                continue
            raise RuntimeError(f"dolthub query failed: {msg} :: {query[:120]}")
        return payload.get("rows", [])
    raise RuntimeError("dolthub: retries exhausted")


_CAL: pd.DatetimeIndex | None = None


def _trading_calendar() -> pd.DatetimeIndex | None:
    """US trading days from data/prices_close.csv (cached). None if missing."""
    global _CAL
    if _CAL is None and PRICES_CSV.exists():
        _CAL = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(PRICES_CSV, usecols=[0]).iloc[:, 0])).sort_values()
    return _CAL


def to_trading_date(d) -> str:
    """Scrape dates in this DB are Saturdays in 2019 (row = Friday close,
    verified: hv_current equals 30-day realised vol through Friday to 4 dp)
    and include US market holidays whose rows repeat the previous session
    verbatim (e.g. 2026-09-07 == 2026-09-04, 2024-01-01, 2023-12-25).
    Map any stamp to the LAST TRADING DAY <= stamp using the project's price
    calendar; callers then de-duplicate on the mapped date. Falls back to
    weekend-only logic if prices_close.csv is absent."""
    dt = pd.Timestamp(d)
    cal = _trading_calendar()
    if cal is not None and len(cal) and dt >= cal[0]:
        pos = cal.searchsorted(dt, side="right") - 1
        return cal[pos].strftime("%Y-%m-%d")
    if dt.weekday() == 5:
        dt -= timedelta(days=1)
    elif dt.weekday() == 6:
        dt -= timedelta(days=2)
    return dt.strftime("%Y-%m-%d")


def _load_close_prices() -> pd.DataFrame | None:
    if not PRICES_CSV.exists():
        return None
    px = pd.read_csv(PRICES_CSV, parse_dates=["date"]).set_index("date").sort_index()
    return px


def _spot_from_parity(chain: pd.DataFrame) -> float:
    """FIX-1: parity-implied underlying from a chain in base.OPTION_CHAIN_COLUMNS
    shape, nearest expiration. Primary: for every strike with two-sided call
    AND put quotes F_k = K + C_mid - P_mid; return the median F_k over the 3
    strikes with the smallest |C_mid - P_mid| (those straddling the forward).
    Secondary (if <1 usable pair): single strike whose call delta is nearest
    0.5. Carry over <60 DTE ignored (bias <0.5%, at most one strike of ATM
    error). NaN if nothing usable."""
    if chain is None or chain.empty:
        return float("nan")
    exp0 = sorted(chain["expiry"].astype(str).unique())[0]
    g = chain[chain["expiry"].astype(str) == exp0]
    two_sided = g[(g["bid"] > 0) & (g["ask"] > 0)].assign(mid=lambda x: (x["bid"] + x["ask"]) / 2.0)
    piv = two_sided.pivot_table(index="strike", columns="option_type", values="mid", aggfunc="first")
    if {"C", "P"}.issubset(piv.columns):
        piv = piv.dropna(subset=["C", "P"])
        if not piv.empty:
            fwd = piv.index.to_series() + piv["C"] - piv["P"]
            gap = (piv["C"] - piv["P"]).abs()
            return float(fwd[gap.nsmallest(3).index].median())
    calls = g[g["option_type"] == "C"].dropna(subset=["delta"])
    if calls.empty:
        return float("nan")
    k = calls.loc[(calls["delta"] - 0.5).abs().idxmin(), "strike"]
    c = g[(g["option_type"] == "C") & (g["strike"] == k)]
    p = g[(g["option_type"] == "P") & (g["strike"] == k)]
    if c.empty or p.empty:
        return float("nan")
    cm = (c["bid"].iloc[0] + c["ask"].iloc[0]) / 2
    pm = (p["bid"].iloc[0] + p["ask"].iloc[0]) / 2
    return float(cm - pm + k)


def _close_fallback_ok(chain: pd.DataFrame, close: float) -> bool:
    """FIX-1 guard: a (split-adjusted) close may stand in for spot only if it
    lies inside the strike range of the nearest expiry -- otherwise the
    adjusted series and as-traded strikes are on different scales."""
    if not close or math.isnan(close) or chain.empty:
        return False
    exp0 = sorted(chain["expiry"].astype(str).unique())[0]
    k = chain.loc[chain["expiry"].astype(str) == exp0, "strike"]
    return bool(k.min() <= close <= k.max())


def spot_from_chain(raw: pd.DataFrame) -> float:
    """Parity-implied underlying from ONE date's raw DoltHub chain (columns
    expiration/strike/call_put/bid/ask). Needed because the table has no
    underlying price and split-adjusted close series (prices_close.csv) do
    not match as-traded historical strikes (NVDA 2019: ~$150 strikes vs
    ~$3.9 adjusted close). Uses the nearest expiration: for every strike with
    two-sided call AND put quotes, F_k = K + C_mid - P_mid; returns the
    median F_k over the three strikes where |C_mid - P_mid| is smallest
    (i.e. the strikes straddling the forward). Carry over <60 days is
    ignored (bias < 0.5% for typical rates), which moves ATM selection by
    at most one strike. NaN if no usable pair."""
    df = raw.copy()
    for c in ("strike", "bid", "ask"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[(df["bid"] > 0) & (df["ask"] > 0)]
    if df.empty:
        return float("nan")
    exp = sorted(df["expiration"].astype(str).unique())[0]
    e = df[df["expiration"].astype(str) == exp]
    e = e.assign(mid=(e["bid"] + e["ask"]) / 2.0, cp=e["call_put"].str[0].str.upper())
    piv = e.pivot_table(index="strike", columns="cp", values="mid", aggfunc="first").dropna()
    if piv.empty or not {"C", "P"}.issubset(piv.columns):
        return float("nan")
    piv["F"] = piv.index + piv["C"] - piv["P"]
    piv["gap"] = (piv["C"] - piv["P"]).abs()
    return float(piv.nsmallest(3, "gap")["F"].median())


class Provider:
    name = "dolthub"

    # ------------------------------------------------------------------ prices
    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError(
            "post-no-preference/options has no price table. (Sister DB "
            "post-no-preference/stocks has OHLCV; not wrapped here.)"
        )

    # ------------------------------------------------------------ iv history
    def get_iv_history(self, ticker: str, start: str = "2018-01-01", end: str = "2100-01-01") -> pd.DataFrame:
        """Direct 30-day IV / HV series from `volatility_history`.
        Columns: date (trading date), ticker, iv_30d, hv_30d, iv_week_ago,
        iv_month_ago, iv_year_high, iv_year_low, hv_week_ago, hv_month_ago,
        source_date (raw DB date, may be a Saturday), source."""
        sym = ticker.upper()
        rows: list[dict] = []
        last = (pd.Timestamp(start) - timedelta(days=1)).strftime("%Y-%m-%d")
        while True:
            q = (f"SELECT * FROM volatility_history WHERE act_symbol='{sym}' "
                 f"AND date > '{last}' AND date <= '{end}' ORDER BY date LIMIT {MAX_ROWS_PER_CALL}")
            batch = _sql(q)
            rows.extend(batch)
            if len(batch) < MAX_ROWS_PER_CALL:
                break
            last = batch[-1]["date"]
        if not rows:
            return pd.DataFrame(columns=["date", "ticker", "iv_30d", "hv_30d", "source_date", "source"])
        df = pd.DataFrame(rows)
        num = ["hv_current", "hv_week_ago", "hv_month_ago", "hv_year_high", "hv_year_low",
               "iv_current", "iv_week_ago", "iv_month_ago", "iv_year_high", "iv_year_low"]
        for c in num:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        out = pd.DataFrame({
            "date": df["date"].map(to_trading_date),
            "ticker": sym,
            "iv_30d": df["iv_current"],
            "hv_30d": df["hv_current"],
            "iv_week_ago": df["iv_week_ago"],
            "iv_month_ago": df["iv_month_ago"],
            "iv_year_high": df["iv_year_high"],
            "iv_year_low": df["iv_year_low"],
            "hv_week_ago": df["hv_week_ago"],
            "hv_month_ago": df["hv_month_ago"],
            "source_date": df["date"],
            "source": "dolthub",
        })
        # if a Saturday row and a Friday row map to the same trading date keep the later scrape
        out = out.sort_values(["date", "source_date"]).drop_duplicates("date", keep="last").reset_index(drop=True)
        return out

    def available_dates(self, ticker: str, start: str = "2018-01-01", end: str = "2100-01-01") -> list[str]:
        """Raw DB dates (may include Saturdays) on which the symbol has rows in
        volatility_history -- these are the scrape dates on which option_chain
        rows also exist. FIX-3: served from the cached
        raw/dolthub/volatility_history_<T>.csv when present (the live query is
        a full table scan that times out under load); API fallback otherwise."""
        sym = ticker.upper()
        cached = _read_fallback(RAW_DIR / f"volatility_history_{sym}.csv", CANON_RAW_DIR / f"volatility_history_{sym}.csv")
        if cached.exists():
            sd = pd.read_csv(cached, usecols=["source_date"], dtype=str)["source_date"]
            sd = sd[(sd >= start) & (sd <= end)]
            return sorted(sd.unique().tolist())
        hist = self.get_iv_history(ticker, start, end)
        return hist["source_date"].tolist()

    # ---------------------------------------------------------------- chains
    def get_option_chain_asof(self, ticker: str, date: str, close_px: pd.DataFrame | None = None) -> pd.DataFrame:
        """One day's EOD chain from `option_chain` (all expirations) in the
        base.OPTION_CHAIN_COLUMNS shape. `date` is the raw DB date. quote_time
        is set to the *trading* date (weekend -> Friday) so DTE math works."""
        sym = ticker.upper()
        q = (f"SELECT expiration,strike,call_put,bid,ask,vol,delta,gamma,theta,vega FROM option_chain "
             f"WHERE act_symbol='{sym}' AND date='{date}'")
        rows = _sql(q)
        if not rows:
            return empty_option_chain()
        df = pd.DataFrame(rows)
        for c in ["strike", "bid", "ask", "vol", "delta", "gamma", "theta", "vega"]:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        tdate = to_trading_date(date)
        chain = pd.DataFrame({
            "ticker": sym,
            "expiry": df["expiration"],
            "strike": df["strike"],
            "option_type": df["call_put"].map({"Call": "C", "Put": "P"}),
            "bid": df["bid"], "ask": df["ask"], "last": np.nan,
            "volume": np.nan, "open_interest": np.nan,
            "implied_volatility": df["vol"].replace(0, np.nan),
            "delta": df["delta"], "gamma": df["gamma"], "vega": df["vega"], "theta": df["theta"],
            "underlying_price": np.nan, "quote_time": tdate, "source": "dolthub",
        }, columns=OPTION_CHAIN_COLUMNS)
        # Parity-implied spot FIRST: prices_close.csv is split-ADJUSTED, so it
        # cannot be matched to as-traded historical strikes (NVDA 2019 close
        # ~$3.9 adjusted vs ~$150 strikes -> ATM lands on the far wing).
        spot = _spot_from_parity(chain)
        if (not spot or math.isnan(spot)) and close_px is not None and sym in close_px.columns:
            ts = pd.Timestamp(tdate)
            if ts in close_px.index and pd.notna(close_px.at[ts, sym]):
                close = float(close_px.at[ts, sym])
                if _close_fallback_ok(chain, close):  # FIX-1 guard
                    spot = close
        chain["underlying_price"] = spot
        return chain

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        sym = ticker.upper()
        rows = _sql(f"SELECT MAX(date) d FROM volatility_history WHERE act_symbol='{sym}'")
        d = rows[0]["d"] if rows else None
        if not d:
            return empty_option_chain()
        chain = self.get_option_chain_asof(sym, d, _load_close_prices())
        if expiry is not None:
            chain = chain[chain["expiry"] == expiry]
        return chain.reset_index(drop=True)

    # --------------------------------------------------------------- others
    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        """From the sister public DB post-no-preference/earnings, table
        earnings_calendar(act_symbol, date, when) -- verified 2026-09-27 to
        cover all 12 project tickers incl. CRWV (2025-05-14 ->), NBIS
        (2024-10-25 ->), CBRS (2026-06-23 ->), plus FUTURE scheduled dates
        (e.g. GOOGL 2026-11-04). No EPS numbers here (see eps_history table);
        eps_* columns are NaN. Extra column `when` = 'Before market open' /
        'After market close'."""
        sym = ticker.upper()
        rows = _sql(f"SELECT act_symbol, date, `when` FROM earnings_calendar "
                    f"WHERE act_symbol='{sym}' ORDER BY date", repo=EARNINGS_REPO)
        cols = ["ticker", "earnings_date", "eps_estimate", "eps_actual", "surprise_pct", "when"]
        if not rows:
            return pd.DataFrame(columns=cols)
        df = pd.DataFrame(rows)
        return pd.DataFrame({"ticker": sym, "earnings_date": pd.to_datetime(df["date"]),
                             "eps_estimate": np.nan, "eps_actual": np.nan, "surprise_pct": np.nan,
                             "when": df["when"]})[cols]

    def get_consensus_estimates(self, ticker: str, start: str = "2018-01-01",
                                end: str = "2100-01-01") -> pd.DataFrame:
        """HISTORICAL consensus-EPS snapshots from post-no-preference/earnings
        .eps_estimate(date, act_symbol, period, period_end_date, consensus,
        recent, count, high, low, year_ago) -- one row per (snapshot date,
        fiscal period). This is the estimate-revision time series no other
        free channel in this project offered (see README). Paginated on
        date like get_iv_history."""
        sym = ticker.upper()
        rows: list[dict] = []
        last = (pd.Timestamp(start) - timedelta(days=1)).strftime("%Y-%m-%d")
        while True:
            batch = _sql(f"SELECT * FROM eps_estimate WHERE act_symbol='{sym}' AND date > '{last}' "
                         f"AND date <= '{end}' ORDER BY date, period LIMIT {MAX_ROWS_PER_CALL}", repo=EARNINGS_REPO)
            rows.extend(batch)
            if len(batch) < MAX_ROWS_PER_CALL:
                break
            last = batch[-1]["date"]
        cols = ["date", "ticker", "period", "period_end_date", "consensus", "recent", "count", "high", "low", "year_ago"]
        if not rows:
            return pd.DataFrame(columns=cols)
        df = pd.DataFrame(rows).rename(columns={"act_symbol": "ticker"})
        for c in ["consensus", "recent", "count", "high", "low", "year_ago"]:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df["date"] = pd.to_datetime(df["date"])
        return df[cols]


# =============================================================== backfill CLI
IV_HISTORY_DIR = PROJECT_ROOT / "data" / "options" / "iv_history"
RAW_DIR = IV_HISTORY_DIR / "raw" / "dolthub"
STD_COLUMNS = ["date", "ticker", "iv30", "iv60", "iv_call_25d", "iv_put_25d", "hv30", "source", "method"]
CANON_IV_HISTORY_DIR, CANON_RAW_DIR = IV_HISTORY_DIR, RAW_DIR   # frozen v4 tree (OPT-04)
OUT_ROOT: Path | None = None


def set_out_root(path) -> None:
    """OPT-04: send every write under `path` (raw -> path/raw, standardized CSVs -> path).
    Reads that need prior state fall back to the canonical tree via _read_fallback()."""
    global IV_HISTORY_DIR, RAW_DIR, OUT_ROOT
    OUT_ROOT = Path(path)
    IV_HISTORY_DIR, RAW_DIR = OUT_ROOT, OUT_ROOT / "raw"


def _read_fallback(p: Path, canon: Path) -> Path:
    return p if p.exists() else canon


def _iv_history_from_local_raw(ticker: str) -> pd.DataFrame | None:
    """Same frame as Provider.get_iv_history but built from the bulk raw
    download RAW_DIR/volatility_history_12tickers.csv (raw DB rows, fetched
    2026-09-27) -- lets the standard CSV be rebuilt offline / while the
    public API is returning 'context deadline exceeded'."""
    fp = _read_fallback(RAW_DIR / "volatility_history_12tickers.csv", CANON_RAW_DIR / "volatility_history_12tickers.csv")
    if not fp.exists():
        return None
    df = pd.read_csv(fp)
    df = df[df["act_symbol"] == ticker.upper()]
    if df.empty:
        return None
    num = ["hv_current", "hv_week_ago", "hv_month_ago", "hv_year_high", "hv_year_low",
           "iv_current", "iv_week_ago", "iv_month_ago", "iv_year_high", "iv_year_low"]
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    out = pd.DataFrame({
        "date": df["date"].map(to_trading_date), "ticker": ticker.upper(),
        "iv_30d": df["iv_current"], "hv_30d": df["hv_current"],
        "iv_week_ago": df["iv_week_ago"], "iv_month_ago": df["iv_month_ago"],
        "iv_year_high": df["iv_year_high"], "iv_year_low": df["iv_year_low"],
        "hv_week_ago": df["hv_week_ago"], "hv_month_ago": df["hv_month_ago"],
        "source_date": df["date"], "source": "dolthub",
    })
    return out.sort_values(["date", "source_date"]).drop_duplicates("date", keep="last").reset_index(drop=True)


def backfill_volatility_history(tickers: list[str], prefer_local: bool = False) -> pd.DataFrame:
    """Pull volatility_history for each ticker -> raw CSVs + standardized
    <IV_HISTORY_DIR>/dolthub_iv_daily.csv (iv30/hv30 direct, merged with any
    chain-derived columns via write_standard_csv). prefer_local=True (CLI
    --local) rebuilds from the bulk raw CSV instead of calling the API; the
    API is also used as fallback only when the local raw lacks the ticker."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    p = Provider()
    frames = []
    for t in tickers:
        hist = _iv_history_from_local_raw(t) if prefer_local else None
        if hist is None:
            try:
                hist = p.get_iv_history(t)
            except RuntimeError as e:  # API deadline -> local raw if we have it
                print(f"[dolthub] API failed for {t} ({str(e)[:60]}); trying local raw", file=sys.stderr)
                hist = _iv_history_from_local_raw(t)
                if hist is None:
                    raise
        hist.to_csv(RAW_DIR / f"volatility_history_{t}.csv", index=False)
        print(f"[dolthub] volatility_history {t}: {len(hist)} rows "
              f"{hist['date'].min() if len(hist) else '-'} -> {hist['date'].max() if len(hist) else '-'}")
        if hist.empty:
            continue
        frames.append(pd.DataFrame({
            "date": hist["date"], "ticker": t, "iv30": hist["iv_30d"], "iv60": np.nan,
            "iv_call_25d": np.nan, "iv_put_25d": np.nan, "hv30": hist["hv_30d"],
            "source": "dolthub:volatility_history", "method": "direct",
        }))
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=STD_COLUMNS)
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)
    IV_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(RAW_DIR / "volatility_history_direct_std.csv", index=False)
    return write_standard_csv()


def write_standard_csv() -> pd.DataFrame:
    """Compose <IV_HISTORY_DIR>/dolthub_iv_daily.csv:
    iv30/hv30 DIRECT from volatility_history (raw/dolthub/volatility_history_direct_std.csv)
    + iv60 / iv_call_25d / iv_put_25d from the chain summary
    (dolthub_chain_iv_daily.csv) when present for that (ticker, date).
    method = "direct" or "direct(iv30,hv30)+vendor_contract_iv_interp(iv60,25d)".
    Idempotent; safe to call after either backfill so the file never regresses
    to direct-only."""
    direct_p = RAW_DIR / "volatility_history_direct_std.csv"
    if not direct_p.exists():
        return pd.DataFrame(columns=STD_COLUMNS)
    out = pd.read_csv(direct_p)
    chain_p = _read_fallback(IV_HISTORY_DIR / "dolthub_chain_iv_daily.csv", CANON_IV_HISTORY_DIR / "dolthub_chain_iv_daily.csv")
    if chain_p.exists():
        ch = pd.read_csv(chain_p)[["date", "ticker", "iv60", "iv_call_25d", "iv_put_25d"]]
        out = out.drop(columns=["iv60", "iv_call_25d", "iv_put_25d"]).merge(ch, on=["date", "ticker"], how="left")
    has_chain = out[["iv60", "iv_call_25d", "iv_put_25d"]].notna().any(axis=1)
    out["source"] = "dolthub:post-no-preference/options"
    out["method"] = np.where(has_chain, "direct(iv30,hv30)+vendor_contract_iv_interp(iv60,25d)", "direct")
    out = out[STD_COLUMNS].sort_values(["ticker", "date"]).reset_index(drop=True)
    out.to_csv(IV_HISTORY_DIR / "dolthub_iv_daily.csv", index=False)
    return out


def import_parquet_chains() -> int:
    """Mirror RAW_DIR/option_chain_<year|TSM>.parquet (bulk download by the
    3-worker per-(date,symbol) fetcher; raw DoltHub columns) into the
    per-day CSV cache RAW_DIR/option_chain/<T>/<raw_date>.csv that
    backfill_chains/summarize_chains use. Existing CSVs are left alone.
    Returns number of CSVs written."""
    files = sorted(RAW_DIR.glob("option_chain_*.parquet"))
    if not files:
        return 0
    raw = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    raw = raw.drop_duplicates(subset=["date", "act_symbol", "expiration", "strike", "call_put"])
    n = 0
    for (sym, d), g in raw.groupby(["act_symbol", "date"]):
        out_dir = RAW_DIR / "option_chain" / sym
        out_dir.mkdir(parents=True, exist_ok=True)
        fp = out_dir / f"{d}.csv"
        if fp.exists():
            continue
        pd.DataFrame({
            "ticker": sym, "expiry": g["expiration"].astype(str),
            "strike": pd.to_numeric(g["strike"]), "option_type": g["call_put"].map({"Call": "C", "Put": "P"}),
            "bid": pd.to_numeric(g["bid"]), "ask": pd.to_numeric(g["ask"]),
            "implied_volatility": pd.to_numeric(g["vol"]).replace(0, np.nan),
            "delta": pd.to_numeric(g["delta"]), "gamma": pd.to_numeric(g["gamma"]),
            "vega": pd.to_numeric(g["vega"]), "theta": pd.to_numeric(g["theta"]),
        }).to_csv(fp, index=False)
        n += 1
    return n


def backfill_chains(tickers: list[str], start: str = "2018-01-01", end: str = "2100-01-01",
                    max_requests: int | None = None) -> dict:
    """Fetch one option_chain per (ticker, scrape date) into
    RAW_DIR/option_chain/<T>/<date>.csv. Resumable: existing files skipped
    (in --out-root mode also those already in the canonical tree).
    ~1 s per request on the public API -- thousands of dates take hours, so
    this is meant to be run in the background / over several sessions.
    Returns {"complete": bool, "n_written", "n_failed", "stopped"} (OPT-04: a
    run with failures or a --max-requests stop is marked partial)."""
    p = Provider()
    n = 0
    n_failed = 0
    for t in tickers:
        dates = p.available_dates(t, start, end)
        out_dir = RAW_DIR / "option_chain" / t
        out_dir.mkdir(parents=True, exist_ok=True)
        todo = [d for d in dates if not (out_dir / f"{d}.csv").exists()
                and not (CANON_RAW_DIR / "option_chain" / t / f"{d}.csv").exists()]
        print(f"[dolthub] chains {t}: {len(dates)} dates, {len(todo)} to fetch", flush=True)
        t0 = time.time()
        for i, d in enumerate(todo):
            if max_requests is not None and n >= max_requests:
                print("[dolthub] max_requests reached, stopping (resumable)", flush=True)
                return {"complete": False, "n_written": n, "n_failed": n_failed, "stopped": True}
            try:
                chain = p.get_option_chain_asof(t, d)
            except Exception as e:  # keep going; the date is retried next run
                print(f"[dolthub] {t} {d} failed: {e}", file=sys.stderr, flush=True)
                n_failed += 1
                continue
            # write even if empty so we don't re-request a genuinely empty day
            chain.drop(columns=["underlying_price", "quote_time", "source", "last", "volume", "open_interest"]) \
                 .to_csv(out_dir / f"{d}.csv", index=False)
            n += 1
            if (i + 1) % 50 == 0:
                rate = (time.time() - t0) / (i + 1)
                print(f"[dolthub] {t}: {i+1}/{len(todo)} ({rate:.2f}s/req)", flush=True)
    return {"complete": n_failed == 0, "n_written": n, "n_failed": n_failed, "stopped": False}


def summarize_chains(tickers: list[str]) -> pd.DataFrame:
    """Turn the cached per-day chains into <IV_HISTORY_DIR>/dolthub_chain_iv_daily.csv
    using iv_analytics.summarize_ticker (ATM = strike nearest spot, call/put IV
    mean; 30d/60d by total-variance interpolation; 25-delta from vendor
    deltas at the expiry nearest 30 DTE). Values whose tenor lies outside the
    listed expirations are dropped (NaN), never extrapolated."""
    from .iv_analytics import summarize_ticker
    px = _load_close_prices()
    recs = []
    for t in tickers:
        d = RAW_DIR / "option_chain" / t
        if not d.exists():
            continue
        for f in sorted(d.glob("*.csv")):
            raw_date = f.stem
            try:
                c = pd.read_csv(f)
            except pd.errors.EmptyDataError:
                continue
            if c.empty:
                continue
            tdate = to_trading_date(raw_date)
            chain = pd.DataFrame(columns=OPTION_CHAIN_COLUMNS)
            for col in c.columns:
                chain[col] = c[col]
            chain["quote_time"] = tdate
            chain["source"] = "dolthub"
            chain["last"] = np.nan
            spot = _spot_from_parity(chain)  # parity first: adjusted closes mismatch as-traded strikes
            if (not spot or math.isnan(spot)) and px is not None and t in px.columns \
                    and pd.Timestamp(tdate) in px.index:
                close = float(px.at[pd.Timestamp(tdate), t])
                if _close_fallback_ok(chain, close):  # FIX-1 guard
                    spot = close
            chain["underlying_price"] = spot
            s = summarize_ticker(t, chain)
            iv30 = s["atm_iv_30d"] if s["atm_iv_30d_extrapolated"] is False else np.nan
            iv60 = s["atm_iv_60d"] if s["atm_iv_60d_extrapolated"] is False else np.nan
            recs.append(dict(date=tdate, ticker=t, iv30=iv30, iv60=iv60,
                             iv_call_25d=s["call_25delta_iv"], iv_put_25d=s["put_25delta_iv"], hv30=np.nan,
                             source="dolthub:option_chain", method="computed_from_chain",
                             ref_expiry=s["ref_expiry"], ref_dte=s["ref_dte"], underlying_price=spot,
                             n_contracts=len(chain), source_date=raw_date))
    out = pd.DataFrame(recs)
    if not out.empty:
        out = out.sort_values(["ticker", "date", "source_date"]).drop_duplicates(["ticker", "date"], keep="last")
    out.to_csv(IV_HISTORY_DIR / "dolthub_chain_iv_daily.csv", index=False)
    write_standard_csv()
    return out


if __name__ == "__main__":
    import argparse
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    ap = argparse.ArgumentParser(description="Backfill historical IV from DoltHub post-no-preference/options")
    ap.add_argument("--tickers", default="NVDA,GOOGL,TSM,MU,INTC,LITE")
    ap.add_argument("--vol-history", action="store_true", help="pull volatility_history -> dolthub_iv_daily.csv")
    ap.add_argument("--chains", action="store_true", help="pull per-day option chains (slow, resumable)")
    ap.add_argument("--summarize", action="store_true", help="cached chains -> dolthub_chain_iv_daily.csv (+ merges into dolthub_iv_daily.csv)")
    ap.add_argument("--import-parquet", action="store_true", help="mirror raw/dolthub/option_chain_*.parquet into the per-day CSV cache")
    ap.add_argument("--start", default="2018-01-01")
    ap.add_argument("--end", default="2100-01-01")
    ap.add_argument("--max-requests", type=int, default=None)
    ap.add_argument("--local", action="store_true", help="with --vol-history: rebuild from raw/dolthub/volatility_history_12tickers.csv, no API calls")
    ap.add_argument("--out-root", default=None,
                    help="OPT-04: write everything under this dir (e.g. data/forward/<date>/dolthub); relative = project root")
    ap.add_argument("--force", action="store_true", help="OPT-04: allow writing into the frozen canonical tree")
    a = ap.parse_args()
    tks = [x.strip().upper() for x in a.tickers.split(",") if x.strip()]
    # ---- OPT-04 write protection + completion marker (before any API call)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # src/ for io_guard
    import io_guard
    marker_tree = None
    if a.out_root:
        set_out_root(io_guard.resolve(a.out_root))
        io_guard.refuse_if_sealed(OUT_ROOT, a.force, __file__, hint="use a new --out-root")
        if a.vol_history or a.import_parquet or a.chains or a.summarize:
            marker_tree = OUT_ROOT
    else:
        targets = []
        if a.vol_history:
            targets += [RAW_DIR / f"volatility_history_{t}.csv" for t in tks]
            targets += [RAW_DIR / "volatility_history_direct_std.csv", IV_HISTORY_DIR / "dolthub_iv_daily.csv"]
        if a.summarize:
            targets += [IV_HISTORY_DIR / "dolthub_chain_iv_daily.csv", IV_HISTORY_DIR / "dolthub_iv_daily.csv"]
        io_guard.guard_outputs(targets, a.force, __file__,
                               hint="Daily: --out-root data/forward/<date>/dolthub")
        if a.chains or a.import_parquet:
            io_guard.refuse_if_sealed(RAW_DIR, a.force, __file__, hint="--out-root data/forward/<date>/dolthub")
        if a.vol_history or a.chains or a.import_parquet:
            marker_tree = RAW_DIR
    if marker_tree is not None:
        io_guard.begin_collection(marker_tree, "dolthub_provider")
    status, run_info = "complete", {"actions": [k for k in ("vol_history", "import_parquet", "chains", "summarize")
                                                 if getattr(a, k)], "tickers": tks}
    if a.vol_history:
        backfill_volatility_history(tks, prefer_local=a.local)
    if a.import_parquet:
        print(f"[dolthub] imported {import_parquet_chains()} per-day CSVs from parquet")
    if a.chains:
        r = backfill_chains(tks, a.start, a.end, a.max_requests)
        run_info["chains"] = r
        if not r["complete"]:
            status = "partial"
    if a.summarize:
        df = summarize_chains(tks)
        print(df.groupby("ticker").agg(n=("date", "size"), first=("date", "min"), last=("date", "max"),
                                       iv30_ok=("iv30", "count"), iv60_ok=("iv60", "count")))
    if marker_tree is not None:
        io_guard.finish_collection(marker_tree, "dolthub_provider", status, extra={"run": run_info})
