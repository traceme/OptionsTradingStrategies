"""
data_providers.fetch_free_tier_iv_history
==========================================
Original code written for this project. Runnable backfill script for the
free-tier option APIs surveyed 2026-09-27 (marketdata.app, Polygon/Massive,
Databento, EODHD). None of them serves historical IV directly; the providers
back-solve IV from historical option prices (or, for EODHD, aggregate the
vendor's per-contract IV). This script just drives `get_iv_history` under a
daily budget and appends to data/options/iv_history/<source>_iv_daily.csv,
skipping (ticker, date) pairs already present -- so it can run from cron
every day until the window is filled.

    python3 src/data_providers/fetch_free_tier_iv_history.py --source marketdata \
        --tickers NVDA GOOGL TSM MU INTC CRWV NBIS LITE CBRS SOXX SMH QQQ \
        --start 2025-09-29 --end 2026-09-26 --budget 95

Keys come from env vars (see each provider's docstring). Nothing here
registers an account.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data_providers.iv_analytics import STANDARD_IV_COLUMNS  # noqa: E402

OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "options" / "iv_history"


def load_provider(source: str):
    if source == "marketdata":
        from data_providers.marketdata_provider import Provider
    elif source == "massive":
        from data_providers.massive_provider import Provider
    elif source == "databento":
        from data_providers.databento_provider import Provider
    elif source == "eodhd":
        from data_providers.eodhd_provider import Provider
    else:
        raise SystemExit(f"unknown source {source}")
    return Provider()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, choices=["marketdata", "massive", "databento", "eodhd"])
    ap.add_argument("--tickers", nargs="+", required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--budget", type=int, default=None,
                    help="marketdata: credits (=ticker-days); massive: API calls; eodhd: requests. "
                         "databento ignores it (uses --max-cost-usd).")
    ap.add_argument("--max-cost-usd", type=float, default=5.0, help="databento only")
    args = ap.parse_args()

    out = OUT_DIR / f"{args.source}_iv_daily.csv"
    existing = pd.read_csv(out) if out.exists() else pd.DataFrame(columns=STANDARD_IV_COLUMNS)
    done = {(r.ticker, r.date) for r in existing.itertuples()}
    prov = load_provider(args.source)
    remaining = args.budget
    new_frames = []
    for t in args.tickers:
        if remaining is not None and remaining <= 0:
            break
        skip = {d for (tk, d) in done if tk == t}
        kw = {}
        if args.source == "marketdata":
            kw = dict(max_credits=remaining, skip_dates=skip)
        elif args.source == "eodhd":
            kw = dict(max_requests=(prov.requests_made + remaining) if remaining is not None else None, skip_dates=skip)
        elif args.source == "massive":
            kw = dict(max_calls=(prov.calls_made + remaining) if remaining is not None else None)
        elif args.source == "databento":
            kw = dict(max_cost_usd=args.max_cost_usd)
        try:
            df = prov.get_iv_history(t, args.start, args.end, **kw)
        except Exception as e:  # keep going with the next ticker, but say so
            print(f"[{args.source}] {t}: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
            continue
        if args.source == "marketdata" and remaining is not None:
            remaining = args.budget - prov.credits_consumed if prov.credits_consumed else remaining - len(df)
        elif args.source == "eodhd" and remaining is not None:
            remaining = args.budget - prov.requests_made
        elif args.source == "massive" and remaining is not None:
            remaining = args.budget - prov.calls_made
        df = df[~df.apply(lambda r: (r["ticker"], r["date"]) in done, axis=1)] if not df.empty else df
        new_frames.append(df)
        print(f"[{args.source}] {t}: +{len(df)} rows")
    if new_frames:
        allrows = pd.concat([existing] + new_frames, ignore_index=True)
        allrows = allrows.drop_duplicates(["ticker", "date"], keep="last").sort_values(["ticker", "date"])
        out.parent.mkdir(parents=True, exist_ok=True)
        allrows[STANDARD_IV_COLUMNS].to_csv(out, index=False)
        print(f"wrote {out} ({len(allrows)} rows total)")


if __name__ == "__main__":
    main()
