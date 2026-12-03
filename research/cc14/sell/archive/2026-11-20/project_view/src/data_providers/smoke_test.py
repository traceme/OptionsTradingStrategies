"""
data_providers.smoke_test
===========================
Minimal smoke test for every provider in this package. No test framework
dependency (just prints PASS/FAIL/SKIP) so it can be run directly:

    python3 src/data_providers/smoke_test.py

Providers that need an API key SKIP with an explicit reason when the
relevant env var isn't set, rather than failing. Results of the actual run
performed during development are recorded in README.md.
"""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TEST_TICKER = "NVDA"
RESULTS = []


def check(name: str, fn):
    try:
        result = fn()
        RESULTS.append((name, "PASS", result))
        print(f"[PASS] {name}: {result}")
    except NotImplementedError as e:
        RESULTS.append((name, "SKIP (not implemented, by design)", str(e)[:120]))
        print(f"[SKIP] {name}: not implemented -- {str(e)[:120]}")
    except Exception as e:
        RESULTS.append((name, "FAIL", str(e)[:200]))
        print(f"[FAIL] {name}: {type(e).__name__}: {str(e)[:200]}")


def skip(name: str, reason: str):
    RESULTS.append((name, f"SKIP: {reason}", None))
    print(f"[SKIP] {name}: {reason}")


def run_iv_history_channel_checks():
    """Historical-IV channel (2026-09-27): open-source datasets + web archives. Offline
    checks read the standardized CSVs; the two live checks hit AlphaQuery (1 ticker,
    6 small requests) and Cboe's index CSV."""
    from data_providers import github_dataset_provider, cboe_volindex_provider, alphaquery_provider, wayback_provider
    gd = github_dataset_provider.Provider()
    check("github_dataset_provider.get_iv_history(QQQ, 2018..)", lambda: f"{len(gd.get_iv_history('QQQ', '2018-01-01', '2100-01-01'))} rows")
    check("github_dataset_provider.get_option_chain_asof(QQQ, 2024-08-05)", lambda: f"{len(gd.get_option_chain_asof('QQQ', '2024-08-05'))} contracts")
    check("github_dataset_provider.get_iv_history(NVDA) -> empty by design", lambda: f"{len(gd.get_iv_history('NVDA', '2018-01-01', '2100-01-01'))} rows")
    cv = cboe_volindex_provider.Provider()
    check("cboe_volindex_provider.get_iv_history(GOOGL=VXGOG, live CSV)", lambda: f"{len(cv.get_iv_history('GOOGL', '2011-01-01', '2100-01-01'))} rows")
    check("cboe_volindex_provider.get_iv_history(NVDA) -> empty by design", lambda: f"{len(cv.get_iv_history('NVDA', '2018-01-01', '2100-01-01'))} rows")
    aq = alphaquery_provider.Provider(save_raw=False)   # ToS-gated: no network without acknowledge_terms=True
    def _aq_gate():
        try:
            aq.get_iv_history('NVDA', '2000-01-01', '2100-01-01')
        except PermissionError:
            return "PermissionError as designed (AlphaQuery ToS gate; no request sent)"
        raise AssertionError("alphaquery gate missing: a live request would have been sent")
    check("alphaquery_provider.get_iv_history(NVDA) -> ToS gate", _aq_gate)
    check("alphaquery_provider.standardize_raw_dir (offline, no write)",
          lambda: f"{len(alphaquery_provider.standardize_raw_dir(out_path=None))} rows from cached raw JSON")
    wb = wayback_provider.Provider()
    check("wayback_provider.get_iv_history(NVDA, strict)", lambda: f"{len(wb.get_iv_history('NVDA', '2017-01-01', '2100-01-01', strict=True))} usable iv30 rows")
    check("wayback_provider.get_iv_history(NVDA, all rows)", lambda: f"{len(wb.get_iv_history('NVDA', '2017-01-01', '2100-01-01'))} rows")
    check("wayback_provider.get_option_chain (live) -> NotImplementedError", lambda: wb.get_option_chain('NVDA'))


def main():
    from data_providers import (
        yf_provider, cboe_provider, tradier_provider, fmp_provider,
        sec_edgar_provider, alpha_vantage_provider, finnhub_provider,
        stooq_provider, ibkr_provider, marketdata_provider, eodhd_provider,
        massive_provider, databento_provider,
    )

    # ---- free-tier option APIs surveyed 2026-09-27 ------------------------
    # marketdata.app: AAPL is a no-token trial symbol, so a live check runs
    # without registering. Historical iv is null on every plan -> the
    # provider back-solves it with Black-Scholes; we report how many.
    md = marketdata_provider.Provider(save_raw=False)
    check("marketdata.get_option_chain(AAPL, current, no token)",
          lambda: f"{len(md.get_option_chain('AAPL', strike_limit=2, exp_from='2026-10-10', exp_to='2026-11-30'))} rows")
    def _md_hist():
        ch = md.get_option_chain("AAPL", date="2025-09-25", exp_from="2025-10-15", exp_to="2025-11-30", strike_limit=2)
        return f"{len(ch)} rows, {int(ch['implied_volatility'].notna().sum())} IV back-solved"
    check("marketdata.get_option_chain(AAPL, date=2025-09-25) -> BS IV", _md_hist)
    if os.getenv("MARKETDATA_API_KEY"):
        check(f"marketdata.get_iv_history({TEST_TICKER}, 1 day)",
              lambda: f"{len(md.get_iv_history(TEST_TICKER, '2026-09-24', '2026-09-24', max_credits=1))} rows")
    else:
        skip(f"marketdata.get_iv_history({TEST_TICKER})",
             "MARKETDATA_API_KEY not set (free tier needs registration; only AAPL works without a token)")

    eo = eodhd_provider.Provider(save_raw=False)  # default token 'demo' -> AAPL only
    check("eodhd.get_option_chain(AAPL, date=2025-09-25, demo token)",
          lambda: f"{len(eo.get_option_chain('AAPL', date='2025-09-25', spot=256.87, exp_from='2025-10-15', exp_to='2025-11-30'))} rows")
    if os.getenv("EODHD_API_KEY"):
        check(f"eodhd.get_iv_history({TEST_TICKER}, 1 day)",
              lambda: f"{len(eo.get_iv_history(TEST_TICKER, '2026-09-24', '2026-09-24'))} rows")
    else:
        skip(f"eodhd.get_iv_history({TEST_TICKER})",
             "EODHD_API_KEY not set (options add-on is paid, $29.99/mo; demo token covers AAPL only)")

    if os.getenv("POLYGON_API_KEY") or os.getenv("MASSIVE_API_KEY"):
        check(f"massive.list_contracts({TEST_TICKER})",
              lambda: f"{len(massive_provider.Provider().list_contracts(TEST_TICKER, '2026-09-01', '2026-09-20', '2026-11-30'))} contracts")
    else:
        skip("massive (Polygon.io) provider", "POLYGON_API_KEY not set (free 'Options Basic' needs registration)")
    if os.getenv("DATABENTO_API_KEY"):
        check("databento.dataset_range(OPRA.PILLAR)", lambda: databento_provider.Provider().dataset_range())
    else:
        skip("databento provider", "DATABENTO_API_KEY not set ($125 sign-up credit needs registration)")

    # ---- yfinance (no key) ----
    yf = yf_provider.Provider()
    check("yf_provider.get_daily_prices", lambda: len(yf.get_daily_prices([TEST_TICKER], "2026-01-01", "2026-01-15")))
    check("yf_provider.get_option_chain", lambda: len(yf.get_option_chain(TEST_TICKER, expiry=yf_provider.yf.Ticker(TEST_TICKER).options[0])))
    check("yf_provider.get_earnings_dates", lambda: len(yf.get_earnings_dates(TEST_TICKER)))
    check("yf_provider.get_consensus_estimates", lambda: len(yf.get_consensus_estimates(TEST_TICKER)))
    check("yf_provider.get_iv_history (expect SKIP)", lambda: yf.get_iv_history(TEST_TICKER, "2018-01-01", "2026-01-01"))

    # ---- CBOE (no key) ----
    cboe = cboe_provider.Provider()
    check("cboe_provider.get_option_chain", lambda: len(cboe.get_option_chain(TEST_TICKER)))
    check("cboe_provider.get_underlying_iv30", lambda: cboe.get_underlying_iv30(TEST_TICKER))
    check("cboe_provider.get_daily_prices (expect SKIP)", lambda: cboe.get_daily_prices([TEST_TICKER], "2026-01-01", "2026-01-15"))
    check("cboe_provider.get_iv_history (expect SKIP)", lambda: cboe.get_iv_history(TEST_TICKER, "2018-01-01", "2026-01-01"))

    # ---- SEC EDGAR (no key) ----
    sec = sec_edgar_provider.Provider()
    check("sec_edgar_provider.get_earnings_dates", lambda: len(sec.get_earnings_dates(TEST_TICKER)))

    # ---- Stooq (no key, but currently blocked by bot-protection JS challenge) ----
    stooq = stooq_provider.Provider()
    check("stooq_provider.get_daily_prices (known broken, see README)",
          lambda: len(stooq.get_daily_prices([TEST_TICKER], "2026-08-01", "2026-09-01")))

    # ---- Tradier (needs free sandbox key) ----
    if os.environ.get("TRADIER_API_KEY") or os.environ.get("TRADIER_API_TOKEN"):
        tr = tradier_provider.Provider()
        check("tradier_provider.get_option_chain", lambda: len(tr.get_option_chain(TEST_TICKER)))
    else:
        skip("tradier_provider.*", "TRADIER_API_KEY not set -- get a free sandbox token at "
                                    "https://developer.tradier.com to exercise this")

    # ---- FMP (needs free key) ----
    if os.environ.get("FMP_API_KEY"):
        fmp = fmp_provider.Provider()
        check("fmp_provider.get_daily_prices", lambda: len(fmp.get_daily_prices([TEST_TICKER], "2026-01-01", "2026-01-15")))
    else:
        skip("fmp_provider.*", "FMP_API_KEY not set -- free signup at "
                                "https://site.financialmodelingprep.com/register to exercise this")

    # ---- Alpha Vantage (needs free key, 25 req/day) ----
    if os.environ.get("ALPHA_VANTAGE_API_KEY"):
        av = alpha_vantage_provider.Provider()
        check("alpha_vantage_provider.get_earnings_dates", lambda: len(av.get_earnings_dates(TEST_TICKER)))
    else:
        skip("alpha_vantage_provider.*", "ALPHA_VANTAGE_API_KEY not set -- free key at "
                                          "https://www.alphavantage.co/support/#api-key "
                                          "(25 req/day limit, spend carefully if you set this)")

    # ---- Finnhub (needs free key) ----
    if os.environ.get("FINNHUB_API_KEY"):
        fh = finnhub_provider.Provider()
        check("finnhub_provider.get_daily_prices", lambda: len(fh.get_daily_prices([TEST_TICKER], "2026-01-01", "2026-01-15")))
    else:
        skip("finnhub_provider.*", "FINNHUB_API_KEY not set -- free signup at https://finnhub.io/register")

    # ---- IBKR (needs local TWS/Gateway running) ----
    skip("ibkr_provider.*", "requires a locally running TWS/IB Gateway session with a real "
                             "(paper is fine) account -- cannot be started by an agent; "
                             "start TWS yourself and test manually, see ibkr_provider.py docstring")

    # ---- historical-IV channel: GitHub dataset / Cboe indices / AlphaQuery / Wayback ----
    run_iv_history_channel_checks()

    print("\n=== summary ===")
    n_pass = sum(1 for _, s, _ in RESULTS if s == "PASS")
    n_fail = sum(1 for _, s, _ in RESULTS if s == "FAIL")
    n_skip = len(RESULTS) - n_pass - n_fail
    print(f"{n_pass} PASS, {n_fail} FAIL, {n_skip} SKIP (of {len(RESULTS)} checks)")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
