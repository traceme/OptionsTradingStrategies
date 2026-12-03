"""
wayback_cboe_build.py -- turn Wayback-archived copies of CBOE's delayed-quotes JSON
(https://cdn.cboe.com/api/global/delayed_quotes/options/<SYMBOL>.json) into standard daily-IV rows.

Source: Internet Archive Wayback Machine (archive.org Terms of Use: non-commercial research).
Only two archived captures exist for our tickers (checked via CDX 2026-09-27):
  NVDA  20230326110128  (quotes as of Fri 2023-03-24 close)
  MU    20260606184747  (quotes as of Fri 2026-06-05 close)
CBOE data terms: delayed quotes for personal, non-commercial use. Fetched 2026-09-27.
Method: "vendor_contract_iv_interp" (CBOE per-contract IV + greeks; our ATM interpolation).
The CBOE-supplied `iv30` index value is kept as an extra column for cross-checking.
"""
from __future__ import annotations
import gzip, json, sys, pathlib
import numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from data_providers.base import parse_option_symbol_osi, OPTION_CHAIN_COLUMNS
from data_providers.iv_analytics import standard_iv_row, STANDARD_IV_COLUMNS

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "data/options/iv_history/raw/wayback_cboe"
OUT = ROOT / "data/options/iv_history/wayback_cboe_iv_daily.csv"

def chain_from_json(path: pathlib.Path):
    b = path.read_bytes()
    if b[:2] == b"\x1f\x8b": b = gzip.decompress(b)
    payload = json.loads(b)
    data = payload.get("data", {})
    ticker = data["symbol"]
    quote_ts = pd.Timestamp(payload.get("timestamp"))
    # CBOE payload timestamps are capture-time; the quotes are from the last session before it
    last_trade = pd.to_datetime([o.get("last_trade_time") for o in data.get("options", []) if o.get("last_trade_time")]).max()
    trade_date = last_trade.normalize()
    rows = []
    for opt in data.get("options", []):
        p = parse_option_symbol_osi(opt.get("option", ""))
        if not p.get("root"): continue
        rows.append(dict(ticker=ticker, expiry=p["expiry"], strike=p["strike"], option_type=p["option_type"],
                         bid=opt.get("bid", np.nan), ask=opt.get("ask", np.nan), last=opt.get("last_trade_price", np.nan),
                         volume=opt.get("volume", np.nan), open_interest=opt.get("open_interest", np.nan),
                         implied_volatility=opt.get("iv", np.nan), delta=opt.get("delta", np.nan), gamma=opt.get("gamma", np.nan),
                         vega=opt.get("vega", np.nan), theta=opt.get("theta", np.nan),
                         underlying_price=data.get("current_price", np.nan), quote_time=trade_date.strftime("%Y-%m-%d"), source="cboe"))
    chain = pd.DataFrame(rows, columns=OPTION_CHAIN_COLUMNS)
    chain = chain[chain.implied_volatility > 0.01]
    return ticker, trade_date, chain, data.get("iv30")

if __name__ == "__main__":
    out = []
    for f in sorted(RAW.glob("*.json")):
        ticker, d, chain, iv30_cboe = chain_from_json(f)
        row = standard_iv_row(d.strftime("%Y-%m-%d"), ticker, chain, "wayback_cboe", "vendor_contract_iv_interp")
        row["iv30_cboe_index"] = iv30_cboe / 100.0 if iv30_cboe is not None else np.nan
        out.append(row)
        print(f"{f.name}: {ticker} {d.date()} n={len(chain)} iv30={row['iv30']:.4f} iv60={row['iv60']:.4f} "
              f"c25={row['iv_call_25d']} p25={row['iv_put_25d']} cboe_iv30={row['iv30_cboe_index']:.4f}")
    df = pd.DataFrame(out)[STANDARD_IV_COLUMNS + ["iv30_cboe_index"]]
    df.to_csv(OUT, index=False); print("wrote", OUT)
