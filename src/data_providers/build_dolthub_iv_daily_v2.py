"""
build_dolthub_iv_daily_v2.py
============================
Standardised historical-IV files from the DoltHub cache, with FIX-1 (parity
spot) and FIX-2 (trading-calendar dates) applied -- see
dolthub_provider.NOTES.md. Written as a separate script / separate output
names because two agents were concurrently rewriting dolthub_provider.py and
dolthub_iv_daily.csv; the merge stage should prefer these `_v2` files.

Inputs  (data/options/iv_history/raw/dolthub/)
    volatility_history_<TICKER>.csv       (sibling layout, already trading-dated)
    volatility_history_12tickers.csv      (raw DB rows, fallback)
    option_chain/<TICKER>/<db_date>.csv   (sibling per-day chain cache)
    option_chain_*.parquet                (raw DB rows from the other downloader)
Outputs (data/options/iv_history/)
    dolthub_iv_daily_v2.csv        standard columns:
        date, ticker, iv30, iv60, iv_call_25d, iv_put_25d, hv30, source, method
    dolthub_chain_iv_daily_v2.csv  per (date, ticker) chain diagnostics

Column semantics
    iv30  = volatility_history.iv_current  -- DIRECT. A 30-day IV index
            (NVDA 2026-09-25 0.2999 vs Cboe iv30 0.3003; the chain-derived ATM
            30d agrees within ~0.5 vol-pt on overlap dates).
    hv30  = volatility_history.hv_current  -- DIRECT. 30 TRADING-day
            close-to-close realised vol, sqrt(252) (matches prices_close.csv
            to 4 dp). NB the project's snapshot pipeline uses 21 trading days.
    iv60  = ATM IV at 60 calendar days from the cached chain, total-variance
            interpolation (iv_analytics.summarize_ticker). The DB keeps only
            ~4 expirations per day and the longest is usually 48-56 DTE, so
            60d is often NOT bracketed. Rule: keep when bracketed, or when the
            nearest expiry is within +-IV60_TOL calendar days of 60 (then it
            is that expiry's ATM IV, flagged in the detail file); else NaN.
    iv_call_25d / iv_put_25d = vendor IV of the contract whose vendor delta is
            nearest +0.25 / -0.25 in the expiry closest to 30 DTE.
    method = "direct" (only iv30/hv30) or
             "direct(iv30,hv30)+vendor_contract_iv_interp(iv60,25d)".
Dates: every DB stamp -> last trading day <= stamp; holiday/weekend copies
collapse onto the real session (keep the later stamp, values identical).
Spot: parity-implied forward from the chain (never the adjusted close).
"""

from __future__ import annotations

import glob
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from data_providers.dolthub_provider import _spot_from_parity, to_trading_date  # noqa: E402
from data_providers.base import OPTION_CHAIN_COLUMNS  # noqa: E402
from data_providers.iv_analytics import STANDARD_IV_COLUMNS, summarize_ticker  # noqa: E402

ROOT = HERE.parents[1]
IVH = ROOT / "data" / "options" / "iv_history"
RAW = IVH / "raw" / "dolthub"
OUT_STD = IVH / "dolthub_iv_daily_v2.csv"
OUT_DETAIL = IVH / "dolthub_chain_iv_daily_v2.csv"
IV60_TOL = 10
TICKERS = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE"]


def load_direct() -> pd.DataFrame:
    """iv30/hv30 from volatility_history; dedup on trading date (keep later stamp)."""
    f12 = RAW / "volatility_history_12tickers.csv"
    if f12.exists():
        vh = pd.read_csv(f12, dtype=str)
        df = pd.DataFrame({"source_date": vh["date"], "ticker": vh["act_symbol"],
                           "iv30": pd.to_numeric(vh["iv_current"], errors="coerce"),
                           "hv30": pd.to_numeric(vh["hv_current"], errors="coerce")})
    else:
        frames = []
        for t in TICKERS:
            f = RAW / f"volatility_history_{t}.csv"
            if f.exists():
                x = pd.read_csv(f, dtype=str)
                frames.append(pd.DataFrame({"source_date": x["source_date"], "ticker": t,
                                            "iv30": pd.to_numeric(x["iv_30d"], errors="coerce"),
                                            "hv30": pd.to_numeric(x["hv_30d"], errors="coerce")}))
        df = pd.concat(frames, ignore_index=True)
    df["date"] = df["source_date"].map(to_trading_date)
    df = df.sort_values(["ticker", "date", "source_date"]).drop_duplicates(["ticker", "date"], keep="last")
    return df.reset_index(drop=True)


def _iter_chains():
    """Yield (ticker, db_date, chain_df in OPTION_CHAIN_COLUMNS shape) from both cache layouts."""
    seen = set()
    for t in TICKERS:
        d = RAW / "option_chain" / t
        if not d.exists():
            continue
        for f in sorted(d.glob("*.csv")):
            try:
                c = pd.read_csv(f)
            except pd.errors.EmptyDataError:
                continue
            if c.empty:
                continue
            seen.add((t, f.stem))
            yield t, f.stem, c
    pq = sorted(glob.glob(str(RAW / "option_chain_*.parquet")))
    if pq:
        raw = pd.concat([pd.read_parquet(p) for p in pq], ignore_index=True)
        raw = raw[raw["act_symbol"].isin(TICKERS)]
        for c in ["strike", "bid", "ask", "vol", "delta", "gamma", "theta", "vega"]:
            raw[c] = pd.to_numeric(raw[c], errors="coerce")
        for (t, d), g in raw.groupby(["act_symbol", "date"]):
            if (t, d) in seen:
                continue
            yield t, d, pd.DataFrame({
                "ticker": t, "expiry": g["expiration"].astype(str), "strike": g["strike"],
                "option_type": g["call_put"].str[0].str.upper(), "bid": g["bid"], "ask": g["ask"],
                "implied_volatility": g["vol"].replace(0, np.nan), "delta": g["delta"],
                "gamma": g["gamma"], "vega": g["vega"], "theta": g["theta"]})


def load_chain_metrics() -> pd.DataFrame:
    out = []
    for t, db_date, c in _iter_chains():
        chain = pd.DataFrame(columns=OPTION_CHAIN_COLUMNS)
        for col in c.columns:
            chain[col] = c[col].values
        tdate = to_trading_date(db_date)
        chain["quote_time"] = tdate
        chain["source"] = "dolthub"
        chain["last"] = np.nan
        spot = _spot_from_parity(chain)
        if not spot or np.isnan(spot):
            continue
        chain["underlying_price"] = spot
        s = summarize_ticker(t, chain)
        dte = (pd.to_datetime(chain["expiry"]) - pd.Timestamp(tdate)).dt.days
        out.append(dict(date=tdate, source_date=db_date, ticker=t, spot=spot, n_contracts=len(chain),
                        n_expiries=chain["expiry"].nunique(), min_dte=int(dte.min()), max_dte=int(dte.max()),
                        iv30_chain=s["atm_iv_30d"], iv30_chain_extrapolated=bool(s["atm_iv_30d_extrapolated"]),
                        iv60_chain=s["atm_iv_60d"], iv60_chain_extrapolated=bool(s["atm_iv_60d_extrapolated"]),
                        ref_expiry=s["ref_expiry"], ref_dte=s["ref_dte"],
                        call_25d_strike=s["call_25delta_strike"], iv_call_25d=s["call_25delta_iv"],
                        put_25d_strike=s["put_25delta_strike"], iv_put_25d=s["put_25delta_iv"],
                        skew_25d=s["skew_25delta"]))
    if not out:
        return pd.DataFrame()
    d = pd.DataFrame(out).sort_values(["ticker", "date", "source_date"]).drop_duplicates(["ticker", "date"], keep="last")
    near60 = ((d["max_dte"] - 60).abs() <= IV60_TOL) | ((d["min_dte"] - 60).abs() <= IV60_TOL)
    d["iv60_kept"] = d["iv60_chain"].where(~d["iv60_chain_extrapolated"] | near60)
    d["iv60_is_nearest_expiry"] = d["iv60_chain_extrapolated"] & near60
    return d.reset_index(drop=True)


def main() -> None:
    direct = load_direct()
    detail = load_chain_metrics()
    std = direct[["date", "ticker", "iv30", "hv30"]].copy()
    for c in ["iv60", "iv_call_25d", "iv_put_25d"]:
        std[c] = np.nan
    if not detail.empty:
        k = detail.set_index(["ticker", "date"])
        std = std.set_index(["ticker", "date"])
        std["iv60"] = k["iv60_kept"].reindex(std.index).values
        std["iv_call_25d"] = k["iv_call_25d"].reindex(std.index).values
        std["iv_put_25d"] = k["iv_put_25d"].reindex(std.index).values
        std = std.reset_index()
        detail.to_csv(OUT_DETAIL, index=False)
    std["source"] = "dolthub:post-no-preference/options"
    has_chain = std[["iv60", "iv_call_25d", "iv_put_25d"]].notna().any(axis=1)
    std["method"] = np.where(has_chain, "direct(iv30,hv30)+vendor_contract_iv_interp(iv60,25d)", "direct")
    std = std.sort_values(["ticker", "date"]).reset_index(drop=True)[STANDARD_IV_COLUMNS]
    std.to_csv(OUT_STD, index=False)
    print(f"wrote {OUT_STD} rows={len(std)}")
    print(std.groupby("ticker").agg(n=("date", "size"), first=("date", "min"), last=("date", "max"),
                                    iv30=("iv30", "count"), iv60=("iv60", "count"),
                                    c25=("iv_call_25d", "count"), hv30=("hv30", "count")).to_string())
    if not detail.empty:
        print(f"wrote {OUT_DETAIL} rows={len(detail)}")
        print("iv60 bracketed share:", round((~detail["iv60_chain_extrapolated"]).mean(), 3),
              "| kept share:", round(detail["iv60_kept"].notna().mean(), 3),
              "| max_dte quantiles:", detail["max_dte"].quantile([0, .25, .5, .75, 1]).round(0).tolist())
        m = detail.merge(direct[["ticker", "date", "iv30"]], on=["ticker", "date"], how="inner")
        m = m[~m["iv30_chain_extrapolated"]]
        diff = m["iv30_chain"] - m["iv30"]
        print(f"iv30 direct vs chain-derived (bracketed only): n={len(m)} mean_diff={diff.mean():.4f} "
              f"MAD={diff.abs().mean():.4f} corr={m[['iv30_chain', 'iv30']].corr().iloc[0, 1]:.4f}")
        print(m.groupby("ticker").apply(lambda g: pd.Series(dict(n=len(g), mad=(g.iv30_chain - g.iv30).abs().mean(),
                                                                corr=g[["iv30_chain", "iv30"]].corr().iloc[0, 1]))).round(4).to_string())


if __name__ == "__main__":
    main()
