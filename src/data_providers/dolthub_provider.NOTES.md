# dolthub_provider.py — coordination notes (2026-09-27)

Two research agents worked the DoltHub channel concurrently and both wrote
`dolthub_provider.py`, `data/options/iv_history/dolthub_iv_daily.csv` and
`data/options/iv_history/raw/dolthub/`. To stop the thrash:

* `dolthub_provider.py` as written by the sibling agent (module-level `_sql`,
  `to_trading_date`, `_spot_from_parity`, `Provider`, CLI `--vol-history /
  --chains / --summarize`) is the **canonical** file. Do not regenerate it
  wholesale. Two correctness fixes and one additive feature were applied on
  top; if you must rewrite, carry them over:

| id | where | what / why |
|---|---|---|
| FIX-1 | `_spot_from_parity`, `Provider.get_option_chain_asof`, `summarize_chains` | Spot for ATM selection = put-call-parity forward from the chain (median over the 3 strikes straddling the forward, nearest expiry), **first**; `data/prices_close.csv` only as fallback. Reason: `prices_close.csv` is split-adjusted, `option_chain.strike` is as-traded. NVDA 2019 strikes ≈ $150 vs adjusted close ≈ $3.9 (40× after the 2021 4:1 and 2024 10:1 splits) → adjusted close selects a nonsense ATM strike and corrupts ATM IV / 25Δ / skew for every date before the last split. |
| FIX-2 | `to_trading_date` (+ new `_trading_calendar`) | Map each DB stamp to the last trading day ≤ stamp using the trading calendar in `prices_close.csv`, not just weekend→Friday. The DB also stamps market holidays (2026-09-07, 2023-12-25, 2024-01-01, …) with a re-scrape whose iv_current/hv_current/iv_* and per-contract chain equal the prior session (only hv_week_ago/hv_month_ago shift with the calendar window); weekend-only logic leaves them as fake dates (e.g. NVDA 2026-09-07 vs 2026-09-04). Verified: `hv_current` on a Saturday stamp equals 30-trading-day realised vol through the preceding Friday to 4 dp; on a weekday stamp through that same day. |
| ADD | `Provider.get_earnings_dates`, `Provider.get_consensus_estimates`, `_sql(base_url=)`, `EARNINGS_URL` | Implemented against sister DB `post-no-preference/earnings` (tables `earnings_calendar`, `eps_estimate`). Covers all 12 project tickers incl. CRWV (6 dates), NBIS (7), CBRS (2). Does not touch the IV pipeline. |

* Raw chain cache layout is the sibling's:
  `data/options/iv_history/raw/dolthub/option_chain/<TICKER>/<db_date>.csv`
  (columns ticker, expiry, strike, option_type, bid, ask, implied_volatility,
  delta, gamma, vega, theta; `<db_date>` is the raw DB stamp, may be a
  Saturday). `backfill_chains` skips dates whose file exists → **resumable and
  dedup-safe**. Anything else fetched into this folder (e.g. the
  `option_chain_<year>.parquet` files from the other agent) should be
  *mirrored* into that layout, never re-requested.
* Standardised outputs: `dolthub_iv_daily.csv` (sibling; `method=direct`,
  weekend-only date fix, holiday dups present) and the corrected
  `dolthub_iv_daily_v2.csv` / `dolthub_chain_iv_daily_v2.csv` built by
  `build_dolthub_iv_daily_v2.py` (FIX-1 + FIX-2 applied; iv30/hv30 direct,
  iv60/25Δ from chains). Merge stage should prefer the `_v2` files.
* API etiquette: public DoltHub SQL API, no key; 1000 rows/response; ~55 s
  server deadline (aggregates over the whole table time out — always filter
  on the PK prefix `date [= …]` / `act_symbol`); keep ≤ 1 request/s/process.
* License: CC BY-SA 4.0 (LICENSE.md in the DB's `dolt_docs`). Attribute
  "post-no-preference/options on DoltHub"; redistributed derivatives must be
  share-alike.
