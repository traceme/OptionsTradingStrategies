"""
data_providers.optioncharts_provider
=====================================
Original code written for this project (OptionsTradingStrategies).
Surveyed / verified: 2026-09-27.  STATUS: historical IV is PAYWALLED -> this
module is a documented stub; get_iv_history raises NotImplementedError.

Source
------
Site : https://optioncharts.io/options/{TICKER}   (Rails + htmx + Highcharts)
Tabs : /options/{T}/option-history  -> htmx partials under /async/:
         /async/option_history_table?columns=...&period=1m|6m|ytd|1y|max&ticker={T}
         /async/option_history_iv?ticker={T}          (IV history chart)
         /async/option_history_open_interest?ticker={T}
         /async/option_history_volume?ticker={T}
         /async/option_history_max_pain|gex|dex|chart_custom?ticker={T}
       /options/{T}/open-interest etc. -> /async/options_charts/{open_interest,
         volume, volatility_skew, greeks, gamma_exposure, delta_exposure,
         expected_move, max_pain, probability_distribution, unusual_options}
         (all CURRENT-chain charts, no history)

What anonymous users actually get (verified 2026-09-27, NVDA)
-------------------------------------------------------------
* /async/option_history_iv?ticker=NVDA  -> HTML partial containing only
  "Historical Implied Volatility (IV) for NVDA ... Upgrade to unlock this
  feature". Zero data points.
* /async/option_history_table?columns=timestamp,close_price,
  implied_volatility_30d,iv_rank,implied_volatility_60d&period=max&ticker=NVDA
  -> 561 daily rows 2024-06-28..2026-09-25, but the IV 30d / IV Rank /
  IV 60d cells are EMPTY in every row; the page text says "Showing limited
  results. Upgrade to unlock historical IV, Max pain, GEX, DEX ...".
  (Close price, total option volume, put/call ratios and total OI ARE
  populated for anonymous users -- but that is not IV.)
* Evidence saved: data/options/iv_history/raw/optioncharts/
    NVDA_option_history_iv_partial_2026-09-27.html
    NVDA_option_history_table_period-max_2026-09-27.html
* The paid tier lists IV 1d/3d/7d/14d/21d/30d/60d/90d/180d/365d + IV Rank
  columns and a CSV "Download" -- i.e. the data exists, behind a paywall.

robots.txt / Terms
------------------
robots.txt: `Disallow: /async/*.csv` (their CSV download endpoints) and
/users/*, /watchlists/. The htmx HTML partials are not disallowed.
Terms of Service (https://optioncharts.io/terms-of-service): no explicit
"no bots" clause, but 2.2(d): "no part of the Site may be copied,
reproduced, distributed, republished, downloaded, displayed, posted or
transmitted in any form or by any means" and 2.2(c) no use "to build a
similar or competitive ... product". Combined with the paywall this channel
is NOT usable for historical IV without paying -- and we do not bypass
paywalls or register accounts.

Capabilities
------------
get_daily_prices        : NO
get_option_chain        : NO (not implemented; CBOE is better and key-free)
get_iv_history          : NO -- paywalled (NotImplementedError)
get_earnings_dates      : NO
get_consensus_estimates : NO
"""

from __future__ import annotations

import pandas as pd

from .base import ProviderMeta

BASE = "https://optioncharts.io"
HISTORY_IV_PARTIAL = BASE + "/async/option_history_iv?ticker={ticker}"
HISTORY_TABLE_PARTIAL = (BASE + "/async/option_history_table?columns={columns}"
                         "&period={period}&sort=history%3Atimestamp%3Adesc&ticker={ticker}")

META = ProviderMeta(
    name="optioncharts",
    requires_api_key=False,
    free_tier_notes="Anonymous htmx partials return the IV-history table with EMPTY IV "
                    "columns and an 'Upgrade to unlock' chart; historical IV is paid-only.",
    has_option_chain=False,
    has_iv_history=False,
    source_paths=[HISTORY_IV_PARTIAL, HISTORY_TABLE_PARTIAL],
)

_REASON = (
    "optioncharts.io historical IV (IV 30d/60d/Rank, /async/option_history_iv and the IV "
    "columns of /async/option_history_table) is paywalled: verified 2026-09-27 that anonymous "
    "responses contain 'Upgrade to unlock' and empty IV cells for all 561 rows. We do not "
    "bypass paywalls or register accounts. See module docstring."
)


class Provider:
    name = "optioncharts"
    meta = META

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError("Not implemented; use yf_provider.")

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError("Not implemented; use cboe_provider (key-free, includes greeks).")

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        raise NotImplementedError(_REASON)

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Not available from optioncharts.io.")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Not available from optioncharts.io.")
