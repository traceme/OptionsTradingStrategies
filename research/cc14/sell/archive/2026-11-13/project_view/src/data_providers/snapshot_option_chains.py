"""
data_providers.snapshot_option_chains
=======================================
Original code written for this project. Fetches a full option-chain
snapshot (ALL listed expirations) for the covered-call watchlist +
benchmarks, saves one parquet per ticker, then derives a daily IV-summary
CSV (see iv_analytics.py for the methodology), and appends the ATM 30d/60d
IV to a running history file.

Why "history" only starts accumulating from whenever you first run this:
no free channel surveyed in this project (yfinance, CBOE delayed quotes,
Tradier, FMP, Alpha Vantage, Finnhub) offers a HISTORICAL option chain or
historical IV endpoint -- see README.md "历史 IV 能否免费获得" section for
the full account. IBKR TWS is the one documented exception (ibkr_provider.py)
but requires a running local TWS/Gateway session with a real account, so it
is not exercised by this script. Running this script daily (e.g. via cron)
is the only free way to build a forward-looking IV history for these names.

Provider order: CBOE (one HTTP call per ticker, gets ALL expirations with
exchange-computed delta/gamma/vega/theta/iv in one shot) is primary. If
CBOE fails for a ticker (network hiccup, symbol not found), falls back to
yfinance (one HTTP call PER expiration, ~15-25 calls for these names, with
delta derived via Black-Scholes since Yahoo doesn't supply it).

Usage
-----
    python3 -W ignore src/data_providers/snapshot_option_chains.py                  # date = last closed US session
    python3 -W ignore src/data_providers/snapshot_option_chains.py --date 2026-09-29
    python3 -W ignore src/data_providers/snapshot_option_chains.py --tickers NVDA,MU --force   # re-fetch some names into an existing day
    python3 -W ignore src/data_providers/snapshot_option_chains.py --provider yfinance

OPT-04 (2026-09-28): daily output moved to data/forward/<date>/cboe/ (one directory per
trade date; nothing is appended in place any more). <date> defaults to the last closed US
session (after 16:15 ET = today; weekend -> Friday; holidays are not detected -- pass --date).
Existing targets are never overwritten unless --force. The run writes
_IN_PROGRESS_snapshot_option_chains.json first and atomically writes _COMPLETE.json at the end
(status=partial if any ticker returned no data). The pre-OPT-04 files
data/options/chains/*_2026-09-27.parquet, data/options/iv_summary_2026-09-27.csv and
data/options/iv_history/atm_iv_daily.csv are frozen v4 inputs and are no longer written.

Outputs (relative to the project root; <day> = data/forward/<date>/cboe)
--------------------------------------------------------------------------
    <day>/chains/<TICKER>.parquet
        One row per contract. Columns: see base.OPTION_CHAIN_COLUMNS
        (ticker, expiry, strike, option_type, bid, ask, last, volume,
        open_interest, implied_volatility, delta, gamma, vega, theta,
        underlying_price, quote_time, source).

    <day>/iv_summary.csv
        One row per ticker. Columns: see iv_analytics.summarize_ticker's
        docstring (atm_iv_30d, atm_iv_60d, term_slope_60_minus_30,
        ref_expiry/ref_dte, call_10pct_otm_*, call_15pct_otm_*,
        call_25delta_iv, put_25delta_iv, skew_25delta, ...).
        build_iv_master.py --forward-snapshots (every complete day) or
        --snapshot-file <day>/iv_summary.csv --snapshot-date <date> puts these
        values into the master table (source cboe_snapshot, above proxies).

    <day>/atm_iv.csv
        The day's rows of the project's own forward IV history. Columns:
        quote_date, ticker, underlying_price, atm_iv_30d, atm_iv_60d,
        term_slope_60_minus_30, source. load_atm_history() concatenates the
        frozen atm_iv_daily.csv and every <day>/atm_iv.csv.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from data_providers import cboe_provider, yf_provider  # noqa: E402
from data_providers import iv_analytics  # noqa: E402
import io_guard  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TICKERS = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "CRWV", "NBIS", "LITE", "CBRS",
                    "SOXX", "SMH", "QQQ"]

FORWARD_ROOT = ROOT / "data" / "forward"
FROZEN_HISTORY_FILE = ROOT / "data" / "options" / "iv_history" / "atm_iv_daily.csv"   # v4, read-only


def day_dir(date_str: str) -> Path:
    return FORWARD_ROOT / date_str / "cboe"


def load_atm_history() -> pd.DataFrame:
    """Frozen atm_iv_daily.csv (the 2026-09-27 run) + every data/forward/<date>/cboe/atm_iv.csv."""
    parts = [pd.read_csv(FROZEN_HISTORY_FILE)] if FROZEN_HISTORY_FILE.exists() else []
    parts += [pd.read_csv(p) for p in sorted(FORWARD_ROOT.glob("*/cboe/atm_iv.csv"))]
    if not parts:
        return pd.DataFrame()
    h = pd.concat(parts, ignore_index=True).drop_duplicates(subset=["ticker", "quote_date"], keep="last")
    return h.sort_values(["ticker", "quote_date"]).reset_index(drop=True)


def fetch_chain_for_ticker(ticker: str, force_provider: str | None = None) -> pd.DataFrame:
    cboe = cboe_provider.Provider()
    yf = yf_provider.Provider()

    if force_provider == "yfinance":
        return yf.get_option_chain(ticker)
    if force_provider == "cboe":
        return cboe.get_option_chain(ticker)

    df = cboe.get_option_chain(ticker)
    if df is not None and not df.empty:
        return df
    print(f"[snapshot] {ticker}: CBOE returned nothing, falling back to yfinance", file=sys.stderr)
    return yf.get_option_chain(ticker)


def run(tickers: list[str], force_provider: str | None, run_date: str | None, force: bool = False) -> dict:
    date_str = run_date or io_guard.last_session_date()
    day = day_dir(date_str)
    chains_dir = day / "chains"
    summary_path = day / "iv_summary.csv"
    history_path = day / "atm_iv.csv"
    # OPT-04: refuse before any network call if this day's targets already exist
    io_guard.guard_outputs([chains_dir / f"{t}.parquet" for t in tickers] + [summary_path, history_path], force, __file__)
    chains_dir.mkdir(parents=True, exist_ok=True)
    io_guard.begin_collection(day, "snapshot_option_chains")
    print(f"[snapshot] trade date {date_str} -> {day}", file=sys.stderr)

    summary_rows = []
    history_rows = []
    report = {}

    for t in tickers:
        chain = fetch_chain_for_ticker(t, force_provider)
        if chain is None or chain.empty:
            print(f"[snapshot] {t}: NO DATA from any provider", file=sys.stderr)
            report[t] = dict(rows=0, expiries=0, source=None)
            continue

        out_path = chains_dir / f"{t}.parquet"
        chain.to_parquet(out_path, index=False)

        n_expiries = chain["expiry"].nunique()
        source = chain["source"].iloc[0]
        report[t] = dict(rows=len(chain), expiries=n_expiries, source=source,
                          min_expiry=chain["expiry"].min(), max_expiry=chain["expiry"].max(),
                          path=str(out_path))

        summary = iv_analytics.summarize_ticker(t, chain)
        summary_rows.append(summary)
        history_rows.append(dict(
            quote_date=date_str, ticker=t, underlying_price=summary["underlying_price"],
            atm_iv_30d=summary["atm_iv_30d"], atm_iv_60d=summary["atm_iv_60d"],
            term_slope_60_minus_30=summary["term_slope_60_minus_30"], source=source,
        ))

    if summary_rows:
        summary_df = pd.DataFrame(summary_rows)
        # with --force: merge into the day's existing summary so a partial --tickers run does not drop other names
        if summary_path.exists():
            prev = pd.read_csv(summary_path)
            summary_df = (pd.concat([prev[~prev["ticker"].isin(summary_df["ticker"])], summary_df], ignore_index=True)
                          .sort_values("ticker").reset_index(drop=True))
        summary_df.to_csv(summary_path, index=False)
        print(f"[snapshot] wrote {summary_path}")

    if history_rows:
        hist = pd.DataFrame(history_rows)
        if history_path.exists():
            hist = pd.concat([pd.read_csv(history_path), hist], ignore_index=True)
        hist = hist.drop_duplicates(subset=["ticker", "quote_date"], keep="last")
        hist = hist.sort_values(["ticker", "quote_date"]).reset_index(drop=True)
        hist.to_csv(history_path, index=False)
        print(f"[snapshot] wrote {history_path} ({len(hist)} rows)")

    missing = [t for t, r in report.items() if r["rows"] == 0]
    io_guard.finish_collection(day, "snapshot_option_chains", "partial" if missing else "complete",
                               extra={"trade_date": date_str, "tickers": tickers, "missing": missing,
                                      "quote_time": {row["ticker"]: str(row.get("quote_time")) for row in summary_rows}})
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tickers", type=str, default=None, help="comma-separated, default: project watchlist + benchmarks")
    ap.add_argument("--provider", type=str, default=None, choices=["cboe", "yfinance"],
                     help="force a single provider instead of CBOE-primary/yfinance-fallback")
    ap.add_argument("--date", type=str, default=None,
                    help="trade date the snapshot represents -> data/forward/<date>/cboe (default: last closed US session)")
    ap.add_argument("--force", action="store_true", help="OPT-04: overwrite/merge into an existing day directory")
    args = ap.parse_args()

    tickers = args.tickers.split(",") if args.tickers else DEFAULT_TICKERS
    tickers = [t.strip().upper() for t in tickers if t.strip()]

    report = run(tickers, args.provider, args.date, args.force)

    print("\n=== snapshot report ===")
    for t, r in report.items():
        if r["rows"] == 0:
            print(f"{t}: NO DATA")
        else:
            print(f"{t}: {r['rows']} contract-rows, {r['expiries']} expiries "
                  f"({r['min_expiry']} .. {r['max_expiry']}), source={r['source']}")


if __name__ == "__main__":
    main()
