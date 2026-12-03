"""
wayback_yahoo_build.py -- collapse parsed Wayback/Yahoo option-chain snapshots
(raw/wayback_yahoo/chains/<T>_contracts.parquet, produced by wayback_yahoo_fetch.py parse)
into standard daily-IV rows -> data/options/iv_history/wayback_yahoo_iv_daily.csv

Source: Internet Archive Wayback Machine snapshots of https://finance.yahoo.com/quote/<T>/options
        (downloaded by wayback_yahoo_fetch.py). Terms: https://archive.org/about/terms.php
        (non-commercial research); page IV is Yahoo's model IV. Built 2026-09-27.

Method "yahoo_contract_iv_interp": Yahoo's per-contract model IV (Yahoo computes it from the
last/mid price; quality is mediocre, especially for <7 DTE and illiquid strikes), our ATM
30d/60d total-variance interpolation (iv_analytics), 25-delta strikes located with a
Black-Scholes delta back-filled from Yahoo's IV (base.bs_delta).

Quality rules applied here (documented in README):
  * a snapshot's trading date = date of the quote's regularMarketTime (US/Eastern), not the
    Wayback capture time (captures are often at night / weekends);
  * contracts with IV <= 3% (Yahoo placeholders 1e-5 / 0.015625) or >= 500% are dropped, and per
    expiry any strike whose IV is outside 0.4x..1.6x of the +/-10%-moneyness median IV is dropped;
    bid==ask==0 is NOT a drop reason (after-hours captures show 0/0 with valid IV);
  * per expiry, ATM IV is the mean of call+put IV at the strike nearest spot; an expiry is
    used only if that strike is within 5% of spot and it has >= 6 valid contracts;
  * expiries with dte < 5 are ignored (weekly-expiry Yahoo IV is unreliable);
  * iv30 = total-variance interpolation when archived expiries bracket 30 days (method
    yahoo_contract_iv_interp); otherwise the single reference expiry's ATM IV is used as a proxy
    ONLY if its DTE is 14..60 (method yahoo_single_expiry_atm, iv30_extrapolated=True); else NaN.
    iv60 analogous (bracket 60, or nearest expiry 40..100 DTE). atm_iv_ref/ref_dte/dte_min/dte_max
    are always written so the user can apply stricter rules;
  * 25-delta IVs only from a 14..60 DTE reference expiry and only if within 0.5x..2x of ATM IV;
  * whole-expiry solver failures (most IVs = power-of-two + epsilon) are rejected, and a day whose ATM IV
    is outside 0.25x..3x of realised hv30 is voided (method="rejected_implausible", row kept).
Fetched 2026-09-27. archive.org Terms of Use (non-commercial research) + Yahoo Finance ToS.
"""
from __future__ import annotations
import sys, pathlib
import numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from data_providers.base import bs_delta, OPTION_CHAIN_COLUMNS
from data_providers.iv_analytics import summarize_ticker, STANDARD_IV_COLUMNS, load_spot_series

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHAINS = ROOT / "data/options/iv_history/raw/wayback_yahoo/chains"
OUT = ROOT / "data/options/iv_history/wayback_yahoo_iv_daily.csv"

def _clean(df: pd.DataFrame) -> pd.DataFrame:
    # NOTE: do NOT drop bid==ask==0 contracts -- after-hours Wayback captures show 0/0 for whole
    # chains while Yahoo's IV (from last price) is still populated.
    # Yahoo placeholder IVs: 1e-5 and 0.015625 (=1/64) mean "could not solve" -> drop (< 3%)
    df = df[(df.implied_volatility > 0.03) & (df.implied_volatility < 5.0)].copy()
    # per (trade_date, expiry): drop strikes whose IV deviates > 60% from the median IV of the
    # +/-10% moneyness neighbourhood (isolated stale/bogus Yahoo IVs)
    def _f(g):
        # whole-expiry solver failure: Yahoo leaves IVs at powers of two plus epsilon
        # (0.500005, 0.250007, 0.125009, 0.062509, 0.031260, 0.015635 ...) -> reject the expiry
        # if more than half of its IVs sit within 0.05% of a power of two
        iv = g.implied_volatility.values
        p2 = np.exp2(np.round(np.log2(iv)))
        if (np.abs(iv / p2 - 1) < 5e-4).mean() > 0.5: return g.iloc[0:0]
        spot = g.underlying_price.median()
        near = g[(g.strike - spot).abs() <= 0.10 * spot]
        if len(near) < 4: return g
        med = near.implied_volatility.median()
        return g[(g.implied_volatility >= 0.4 * med) & (g.implied_volatility <= 1.6 * med)]
    return df.groupby(["trade_date", "expiry_str"], group_keys=False).apply(_f)

def build_ticker(ticker: str) -> pd.DataFrame:
    p = CHAINS / f"{ticker}_contracts.parquet"
    if not p.exists(): return pd.DataFrame()
    c = pd.read_parquet(p)
    c = c[c.quote_epoch.notna()].copy()
    c["trade_date"] = pd.to_datetime(c.quote_epoch, unit="s", utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    c["expiry_str"] = c.expiry.dt.strftime("%Y-%m-%d")
    c["dte"] = (pd.to_datetime(c.expiry_str) - pd.to_datetime(c.trade_date)).dt.days
    c = _clean(c)
    c = c[c.dte >= 5]
    rows = []
    for d, g in c.groupby("trade_date"):
        spot = float(g.underlying_price.median())
        if not np.isfinite(spot) or spot <= 0: continue
        # keep only expiries with a real ATM strike and enough contracts
        keep = []
        for e, ge in g.groupby("expiry_str"):
            k = ge.loc[(ge.strike - spot).abs().idxmin(), "strike"]
            if abs(k - spot) / spot <= 0.05 and len(ge) >= 6: keep.append(e)
        g = g[g.expiry_str.isin(keep)]
        if g.empty: continue
        g = g.drop_duplicates(["expiry_str", "strike", "option_type"])   # same contract from several hosts
        t = g.dte / 365.0
        delta = [bs_delta(spot, k, tt, iv, ot == "C") for k, tt, iv, ot in zip(g.strike, t, g.implied_volatility, g.option_type)]
        chain = pd.DataFrame(dict(ticker=ticker, expiry=g.expiry_str.values, strike=g.strike.values, option_type=g.option_type.values,
                                  bid=g.bid.values, ask=g.ask.values, last=g["last"].values, volume=g.volume.values,
                                  open_interest=g.open_interest.values, implied_volatility=g.implied_volatility.values,
                                  delta=delta, gamma=np.nan, vega=np.nan, theta=np.nan,
                                  underlying_price=spot, quote_time=d, source="wayback_yahoo"), columns=OPTION_CHAIN_COLUMNS)
        s = summarize_ticker(ticker, chain)
        dtes = sorted(g.dte.unique()); dmin, dmax = int(dtes[0]), int(dtes[-1])
        ref_dte = int(s["ref_dte"]) if pd.notna(s["ref_dte"]) else None
        # ATM IV of the reference (closest-to-30d) expiry itself, always kept
        ref_chain = chain[chain.expiry == s["ref_expiry"]]
        k = ref_chain.loc[(ref_chain.strike - spot).abs().idxmin(), "strike"]
        atm_ref = float(ref_chain[ref_chain.strike == k].implied_volatility.mean())
        # iv30: interpolated when bracketed (dmin<=30<=dmax); else single-expiry proxy only if 14<=ref_dte<=60
        br30 = dmin <= 30 <= dmax
        iv30 = s["atm_iv_30d"] if br30 else (atm_ref if ref_dte is not None and 14 <= ref_dte <= 60 else np.nan)
        br60 = dmin <= 60 <= dmax
        near60 = min(dtes, key=lambda x: abs(x - 60))
        iv60 = s["atm_iv_60d"] if br60 else (s["atm_iv_60d"] if 40 <= near60 <= 100 else np.nan)
        # 25-delta IVs only from a 14..60 DTE reference expiry, and within [0.5x, 2x] of ATM (Yahoo OTM IV is noisy)
        c25, p25 = s["call_25delta_iv"], s["put_25delta_iv"]
        if ref_dte is None or not (14 <= ref_dte <= 60): c25 = p25 = np.nan
        if pd.notna(c25) and not (0.5 * atm_ref <= c25 <= 2.0 * atm_ref): c25 = np.nan
        if pd.notna(p25) and not (0.5 * atm_ref <= p25 <= 2.0 * atm_ref): p25 = np.nan
        rows.append(dict(date=d, ticker=ticker, iv30=iv30, iv60=iv60, iv_call_25d=c25, iv_put_25d=p25, hv30=np.nan,
                         source="wayback_yahoo", method="yahoo_contract_iv_interp" if br30 else "yahoo_single_expiry_atm",
                         iv30_extrapolated=not br30, iv60_extrapolated=not br60,
                         atm_iv_ref=atm_ref, ref_expiry=s["ref_expiry"], ref_dte=ref_dte,
                         n_expiries=g.expiry_str.nunique(), dte_min=dmin, dte_max=dmax, underlying_price=spot))
    out = pd.DataFrame(rows)
    if out.empty: return out
    # hv30 from project close series
    try:
        ser = load_spot_series(ticker, out.date.min(), out.date.max())
        lr = np.log(ser).diff()
        hv = lr.rolling(30).std() * np.sqrt(252)
        out["hv30"] = out.date.map(lambda d: float(hv[hv.index <= pd.Timestamp(d)].iloc[-1]) if (hv.index <= pd.Timestamp(d)).any() else np.nan)
    except Exception as e:
        print(f"  hv30 unavailable for {ticker}: {e}")
    # page-level plausibility gate: ATM IV must be within 0.25x..3x of realised 30d vol (or 8%..250%
    # absolute when hv30 is unavailable); otherwise the whole day's IV fields are voided but the row
    # is kept with method="rejected_implausible" for transparency.
    lo = np.where(out.hv30.notna(), 0.25 * out.hv30, 0.08); hi = np.where(out.hv30.notna(), 3.0 * out.hv30, 2.5)
    bad = ~((out.atm_iv_ref >= lo) & (out.atm_iv_ref <= hi))
    out.loc[bad, ["iv30", "iv60", "iv_call_25d", "iv_put_25d"]] = np.nan
    out.loc[bad, "method"] = "rejected_implausible"
    return out.sort_values("date")

if __name__ == "__main__":
    tickers = sys.argv[1:] or [p.name.split("_")[0] for p in CHAINS.glob("*_contracts.parquet")]
    frames = [build_ticker(t) for t in tickers]
    frames = [f for f in frames if not f.empty]
    if not frames: print("nothing built"); sys.exit()
    df = pd.concat(frames, ignore_index=True)
    cols = STANDARD_IV_COLUMNS + ["iv30_extrapolated", "iv60_extrapolated", "atm_iv_ref", "ref_expiry", "ref_dte", "n_expiries", "dte_min", "dte_max", "underlying_price"]
    df[cols].to_csv(OUT, index=False)
    for t, g in df.groupby("ticker"):
        print(f"{t}: {len(g)} days {g.date.min()}..{g.date.max()}  iv30 filled={int(g.iv30.notna().sum())} (interpolated={int((~g.iv30_extrapolated).sum())})  "
              f"iv60 filled={int(g.iv60.notna().sum())}  25d filled={int(g.iv_call_25d.notna().sum())}  iv30 median={g.iv30.median():.3f}  "
              f"by year={g[g.iv30.notna()].date.str[:4].value_counts().sort_index().to_dict()}")
    print("wrote", OUT, len(df))
