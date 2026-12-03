"""Multi-channel free/free-tier market-data providers for the covered-call
research project. See README.md in this directory for a channel comparison
table and honest capability/limitation notes (especially around historical
implied volatility, which is NOT freely available from any channel here
except by self-collecting daily snapshots going forward, IBKR TWS,
DoltHub's open post-no-preference/options database (dolthub_provider:
REAL daily 30d IV + 30d HV 2019-02-> for NVDA/GOOGL/MU/INTC/LITE, TSM to
2020-12, plus EOD chains with vendor IV/Greeks; CC BY-SA 4.0), or --
for the few underlyings that have one -- Cboe's free volatility-index
history CSVs: GOOGL/QQQ/SMH/SOXX via cboe_indices_provider).

Each sibling module (yf_provider, cboe_provider, tradier_provider,
fmp_provider, sec_edgar_provider, ibkr_provider, stooq_provider,
finnhub_provider, alpha_vantage_provider, dolthub_provider [DoltHub SQL API, no key],
alphaquery_provider [ToS-gated, ~3mo depth],
optioncharts_provider [stub: IV history paywalled],
cboe_indices_provider [free Cboe vol-index history CSVs, 2009/2011-> for VXN/VXGOG],
marketdata_provider / eodhd_provider / massive_provider / databento_provider
[free-tier option APIs surveyed 2026-09-27: none gives historical IV directly;
they give historical option PRICES from which IV is back-solved -- see README]) exposes a `Provider` class
implementing the common interface documented in base.py. iv_analytics.py,
snapshot_option_chains.py, fetch_ibkr_iv_history.py and iv_proxy.py
(rebuilds a validated 2018-> daily IV *proxy* from VXN + realised vol + HAR-RV
+ an earnings-jump term for names with no real IV history; see README) are
helper/runnable scripts, not providers. build_iv_master.py merges every
data/options/iv_history/*_iv_daily.csv into iv30_daily_master.csv (field-wise
source priority: direct DB > chart API > chain-computed > Cboe index proxy >
hf_gauss314 > proxy) plus the cross-validation tables under research/phaseA/F_*.
"""
