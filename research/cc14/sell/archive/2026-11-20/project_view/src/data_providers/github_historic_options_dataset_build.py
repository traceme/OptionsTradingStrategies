"""
github_historic_options_dataset_build.py -- collapse the MIT-licensed GitHub dataset
"Historic Options Dataset: SPY, IWM, and QQQ Options 2008-2025" (Philipp Dubach;
original repo philippdubach/historic-options-dataset is now 404, mirror used:
https://github.com/waterscep/sks-options-dataset-hist , files via Git LFS
https://media.githubusercontent.com/media/waterscep/sks-options-dataset-hist/main/data/parquet_qqq/options_<YYYY>.parquet)
into the project's standard daily-IV rows for QQQ.

License: MIT (repo LICENSE). Upstream data provenance is not stated in the README; the
column set (contract_id, mark, bid_size, ask_size, implied_volatility, delta..rho, date)
is identical to Alpha Vantage's HISTORICAL_OPTIONS payload, so it is most likely a bulk
pull of that (paid) endpoint re-published under MIT -- fine for personal research, do not
redistribute commercially. Fetched 2026-09-27.

Output: data/options/iv_history/github_historic_options_dataset_iv_daily.csv
Method: "vendor_contract_iv_interp" -- vendor per-contract IV; ATM 30d/60d via total-variance
interpolation and 25-delta IVs from the ~30-DTE expiry (iv_analytics.summarize_ticker).
"""
from __future__ import annotations
import sys, glob, pathlib
import numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from data_providers.iv_analytics import standard_iv_row, STANDARD_IV_COLUMNS

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "data/options/iv_history/raw/github_historic_options_dataset"
OUT = ROOT / "data/options/iv_history/github_historic_options_dataset_iv_daily.csv"

def build(years=None) -> pd.DataFrame:
    files = sorted(RAW.glob("options_*.parquet"))
    if years: files = [f for f in files if int(f.stem.split("_")[1]) in years]
    px = pd.read_parquet(RAW / "underlying_prices.parquet") if (RAW / "underlying_prices.parquet").exists() else None
    if px is not None:
        px["date"] = pd.to_datetime(px["date"]).dt.strftime("%Y-%m-%d")
        close = px.set_index("date")["close"] if "close" in px.columns else None
    else:
        close = None
    rows = []
    for f in files:
        df = pd.read_parquet(f, columns=["symbol","expiration","strike","type","last","mark","bid","ask","volume","open_interest","date","implied_volatility","delta","gamma","theta","vega"])
        df = df.rename(columns={"expiration":"expiry","type":"option_type"})
        df["option_type"] = df.option_type.str[0].str.upper()
        df["ticker"] = df.symbol
        df["source"] = "github_historic_options_dataset"
        # hv30 from underlying closes (log-return std, annualised)
        for date, g in df.groupby("date", sort=True):
            spot = float(close.loc[date]) if close is not None and date in close.index else np.nan
            if not np.isfinite(spot):
                # fallback: strike where |delta| closest to 0.5 for the front month
                g0 = g[g.expiry == g.expiry.min()]
                spot = float(g0.loc[(g0.delta.abs() - 0.5).abs().idxmin(), "strike"]) if len(g0) else np.nan
            g = g.assign(underlying_price=spot, quote_time=date)
            g = g[g.implied_volatility > 0.03]   # vendor placeholder IVs (~0.0149) on a few days -> drop
            hv = np.nan
            if close is not None and date in close.index:
                s = close.loc[:date].tail(31).astype(float)
                if len(s) == 31: hv = float(np.log(s).diff().dropna().std() * np.sqrt(252))
            rows.append(standard_iv_row(date, "QQQ", g, "github_historic_options_dataset", "vendor_contract_iv_interp", hv30=hv))
        print(f"{f.name}: {df.date.nunique()} days -> cumulative {len(rows)} rows", flush=True)
    out = pd.DataFrame(rows)[STANDARD_IV_COLUMNS].sort_values("date")
    return out

if __name__ == "__main__":
    years = [int(a) for a in sys.argv[1:]] or None
    out = build(years)
    if years is None:
        out.to_csv(OUT, index=False); print("wrote", OUT, len(out))
    else:
        print(out.head(3).to_string()); print(out.tail(3).to_string()); print(out.describe().T.to_string())
