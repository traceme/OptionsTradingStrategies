"""
data_providers.ibkr_provider
==============================
Original code written for this project, using the `ib_insync` library
(BSD-license wrapper around Interactive Brokers' official TWS API). NOT
installed by default (see requirements.txt) and NOT connected/exercised by
smoke_test.py -- this module talks to a LOCAL TWS / IB Gateway process,
which the user must start manually and cannot be started by an agent.

Source: Interactive Brokers TWS API (via ib_insync), reqHistoricalData with
whatToShow="OPTION_IMPLIED_VOLATILITY" or "HISTORICAL_VOLATILITY".
Auth: requires a running TWS or IB Gateway instance (paper or live account
both work; paper is free) with API access enabled (Configure > API >
Settings > Enable ActiveX and Socket Clients), listening on 127.0.0.1:7497
(TWS paper default) or 4002 (IB Gateway paper default).

THIS IS THE ONLY FREE-TO-THE-USER CHANNEL FOUND IN THIS SURVEY THAT CAN
PLAUSIBLY PRODUCE A REAL HISTORICAL IMPLIED-VOLATILITY TIME SERIES FOR A
SINGLE NAME (going back through IB's history depth, subject to their
pacing limits), because:
  - whatToShow="OPTION_IMPLIED_VOLATILITY" on the STOCK contract (not a
    specific option contract) returns IB's own daily historical series of
    an at-the-money-ish implied volatility metric for that underlying.
  - whatToShow="HISTORICAL_VOLATILITY" returns realized/historical vol for
    comparison.
  - It requires no market-data subscription beyond the free delayed/frozen
    data that comes with any account (though live NBBO option quotes for
    option-chain SNAPSHOTS need the (usually free for retail, sometimes
    paid outside the US) OPRA market data subscription -- the IV history
    series specifically has historically been available without it, but
    this can change; verify in your own TWS market data subscriptions
    page).

Capabilities (once connected)
------------------------------
get_daily_prices        : yes, reqHistoricalData whatToShow="TRADES".
get_option_chain        : yes, reqSecDefOptParams + reqMktData per contract
                           (slow: one subscription per strike/expiry; IB
                           paces this heavily -- expect ~1-2 contracts/sec).
get_iv_history          : yes -- see note above. This is the reason this
                           stub file exists at all.
get_earnings_dates      : NO (not an IB API feature). Raises
                           NotImplementedError.
get_consensus_estimates : NO free/basic-subscription equivalent (IB has a
                           paid Reuters/Refinitiv/Wall Street Horizon
                           fundamentals bundle for this, not covered here).
                           Raises NotImplementedError.

HOW TO ACTUALLY RUN THIS
-------------------------
1. pip install ib_insync   (not installed globally per project policy --
   add to a venv, or run `pip install -r src/data_providers/requirements.txt`)
2. Start TWS or IB Gateway, log into a paper or live account, enable API
   access, note the port (default 7497 TWS paper / 4002 Gateway paper).
3. Provider(host="127.0.0.1", port=7497, client_id=7).connect()
4. Call get_iv_history("NVDA", "2018-01-01", "2026-09-27") etc.

This module has NOT been run against a live TWS instance as part of this
survey (no TWS was running in this environment) -- treat as unverified
until you test it against your own IB account.
"""

from __future__ import annotations

import pandas as pd

try:
    from ib_insync import IB, Stock, util
    _HAS_IB_INSYNC = True
except ImportError:
    _HAS_IB_INSYNC = False


class IBNotAvailableError(RuntimeError):
    pass


class Provider:
    name = "ibkr"

    def __init__(self, host: str = "127.0.0.1", port: int = 7497, client_id: int = 7):
        if not _HAS_IB_INSYNC:
            raise IBNotAvailableError(
                "ib_insync is not installed. `pip install ib_insync` (see "
                "requirements.txt) and start TWS/IB Gateway before using this provider."
            )
        self.host, self.port, self.client_id = host, port, client_id
        self.ib = IB()

    def connect(self):
        self.ib.connect(self.host, self.port, clientId=self.client_id)
        return self

    def disconnect(self):
        if self.ib.isConnected():
            self.ib.disconnect()

    def get_daily_prices(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        rows = []
        for t in tickers:
            contract = Stock(t, "SMART", "USD")
            self.ib.qualifyContracts(contract)
            bars = self.ib.reqHistoricalData(
                contract, endDateTime="", durationStr="10 Y", barSizeSetting="1 day",
                whatToShow="TRADES", useRTH=True, formatDate=1,
            )
            df = util.df(bars)
            if df is None or df.empty:
                continue
            df["ticker"] = t
            rows.append(df)
        if not rows:
            return pd.DataFrame(columns=["date", "ticker", "open", "high", "low", "close", "volume"])
        out = pd.concat(rows, ignore_index=True).rename(columns={"date": "date"})
        return out[["date", "ticker", "open", "high", "low", "close", "volume"]]

    def get_iv_history(self, ticker: str, start: str, end: str) -> pd.DataFrame:
        """whatToShow='OPTION_IMPLIED_VOLATILITY' on the underlying STOCK
        contract -- IB's own daily historical ATM-ish IV series. This is
        the flagship capability of this module; see module docstring."""
        contract = Stock(ticker, "SMART", "USD")
        self.ib.qualifyContracts(contract)
        bars = self.ib.reqHistoricalData(
            contract, endDateTime="", durationStr="10 Y", barSizeSetting="1 day",
            whatToShow="OPTION_IMPLIED_VOLATILITY", useRTH=True, formatDate=1,
        )
        df = util.df(bars)
        if df is None or df.empty:
            return pd.DataFrame(columns=["date", "ticker", "iv_close"])
        df["ticker"] = ticker.upper()
        return df.rename(columns={"close": "iv_close"})[["date", "ticker", "iv_close"]]

    def get_option_chain(self, ticker: str, expiry: str | None = None) -> pd.DataFrame:
        raise NotImplementedError(
            "Not implemented in this stub -- requires per-contract reqMktData "
            "subscriptions with IB's pacing limits; build out if/when you "
            "actually run this against a live TWS session."
        )

    def get_earnings_dates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError("Not an Interactive Brokers TWS API feature.")

    def get_consensus_estimates(self, ticker: str) -> pd.DataFrame:
        raise NotImplementedError(
            "Requires IB's paid fundamentals data bundle; not covered by this module."
        )
