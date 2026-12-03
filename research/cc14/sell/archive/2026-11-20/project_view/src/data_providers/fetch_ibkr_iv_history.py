"""
data_providers.fetch_ibkr_iv_history
======================================
Original code written for this project. Runnable script to backfill
historical implied volatility (whatToShow="OPTION_IMPLIED_VOLATILITY") for
the covered-call watchlist + benchmarks from Interactive Brokers, going
back to 2018-01-01 -- the one channel in this survey that can plausibly do
this for free (a funded/paper IBKR account, no separate data fee for this
specific series in most cases -- verify in your own account).

THIS SCRIPT DOES NOT RUN ON ITS OWN. It requires:
  1. `pip install ib_insync` (see requirements.txt) in your venv.
  2. TWS or IB Gateway running LOCALLY and logged in (paper account is
     fine and free -- open one at https://www.interactivebrokers.com if
     you don't have one), with API access enabled:
       TWS: File > Global Configuration > API > Settings >
            check "Enable ActiveX and Socket Clients", note the port
            (7497 = TWS paper default, 7496 = TWS live default,
             4002 = IB Gateway paper default, 4001 = IB Gateway live default)
  3. Only then run:
       python3 src/data_providers/fetch_ibkr_iv_history.py --port 7497

No agent can start TWS for you (it's a GUI desktop app requiring 2FA
login) -- this script will simply fail fast with a clear connection-error
message if TWS isn't running, which is expected until you do step 2
yourself.

Output: data/options/iv_history/ibkr_<TICKER>.csv (date, ticker, iv_close),
one file per ticker, for ticker in the default watchlist (override with
--tickers).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from data_providers import ibkr_provider  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TICKERS = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "CRWV", "NBIS", "LITE", "CBRS",
                    "SOXX", "SMH", "QQQ"]
OUT_DIR = ROOT / "data" / "options" / "iv_history"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tickers", type=str, default=None)
    ap.add_argument("--host", type=str, default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7497, help="7497=TWS paper, 4002=IB Gateway paper")
    ap.add_argument("--client-id", type=int, default=7)
    ap.add_argument("--start", type=str, default="2018-01-01")
    ap.add_argument("--end", type=str, default=None)
    args = ap.parse_args()

    tickers = args.tickers.split(",") if args.tickers else DEFAULT_TICKERS
    tickers = [t.strip().upper() for t in tickers if t.strip()]

    try:
        provider = ibkr_provider.Provider(host=args.host, port=args.port, client_id=args.client_id)
    except ibkr_provider.IBNotAvailableError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        provider.connect()
    except Exception as e:
        print(
            f"ERROR: could not connect to TWS/IB Gateway at {args.host}:{args.port} -- {e}\n"
            "Start TWS or IB Gateway, log in, enable API access (see this script's "
            "docstring), and confirm the port matches your TWS/Gateway settings.",
            file=sys.stderr,
        )
        sys.exit(1)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    end = args.end or None
    for t in tickers:
        try:
            df = provider.get_iv_history(t, args.start, end)
        except Exception as e:
            print(f"[fetch_ibkr_iv_history] {t} err: {e}", file=sys.stderr)
            continue
        if df is None or df.empty:
            print(f"[fetch_ibkr_iv_history] {t}: no data returned")
            continue
        out_path = OUT_DIR / f"ibkr_{t}.csv"
        df.to_csv(out_path, index=False)
        print(f"[fetch_ibkr_iv_history] {t}: {len(df)} rows -> {out_path}")

    provider.disconnect()


if __name__ == "__main__":
    main()
