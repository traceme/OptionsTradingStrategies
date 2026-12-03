"""cc14 事实层用到的全部外部原文登记表（id → url、存档相对路径）。

存档根目录 data/cc14/raw/web/。以 'sec/' 开头的走 SEC EDGAR（经 sec_client，UA 邮箱不落盘）；其余为公开网页或公开接口。
取回：src/cc14/facts/fetch_sources.py；使用：src/cc14/facts/build_facts.py。
"""
from __future__ import annotations

CIK = dict(BE=1664703, TEM=1717115, AXTI=1051627, FORM=1039399, WDC=106040, ENTG=1101302, MRVL=1835632,
           MXL=1288469, MU=723125, HBM=1322422, INTC=50863, NBIS=1513845, LITE=1633978, CBRS=2021728)

EDGAR = "https://www.sec.gov/Archives/edgar/data"


def _sec(t: str, acc: str, fname: str, form: str, date: str) -> dict:
    return {"url": f"{EDGAR}/{CIK[t]}/{acc.replace('-', '')}/{fname}",
            "rel": f"sec/{t}_{form}_{date}_{fname}", "ticker": t, "form": form.replace("-A", "/A"),
            "filed": date, "accession": acc}


def _ex(t: str, acc: str, fname: str, form: str, date: str) -> dict:
    return {"url": f"{EDGAR}/{CIK[t]}/{acc.replace('-', '')}/{fname}",
            "rel": f"sec/{t}_{acc}_{fname}", "ticker": t, "form": f"{form} 附件", "filed": date, "accession": acc}


SOURCES: dict[str, dict] = {
    # ---------------------------------------------------------------- Penny Interval Program（Cboe 官方）
    "cboe_penny_page": {"url": "https://www.cboe.com/us/options/market_statistics/penny_tick_type/",
                        "rel": "cboe/penny_tick_type_page.html"},
    "cboe_penny_20260928": {"url": "https://cdn.cboe.com/resources/us/options/market-statistics/penny-tick-type/cone/cone_options_rpt_penny_tick_type_20260928.csv",
                            "rel": "cboe/cone_options_rpt_penny_tick_type_20260928.csv"},
    "cboe_penny_20260925": {"url": "https://cdn.cboe.com/resources/us/options/market-statistics/penny-tick-type/cone/cone_options_rpt_penny_tick_type_20260925.csv",
                            "rel": "cboe/cone_options_rpt_penny_tick_type_20260925.csv"},
    "cboe_penny_20260901": {"url": "https://cdn.cboe.com/resources/us/options/market-statistics/penny-tick-type/cone/cone_options_rpt_penny_tick_type_20260901.csv",
                            "rel": "cboe/cone_options_rpt_penny_tick_type_20260901.csv"},
    "cboe_c1_rulebook": {"url": "https://cdn.cboe.com/resources/regulation/rule_book/C1_Exchange_Rule_Book.pdf",
                         "rel": "cboe/C1_Exchange_Rule_Book.pdf"},
    # ---------------------------------------------------------------- 交易时段
    "cboe_options_hours": {"url": "https://www.cboe.com/about/hours/us-options/", "rel": "cboe/hours_us_options.html"},
    "nyse_hours": {"url": "https://www.nyse.com/markets/hours-calendars", "rel": "nyse/hours-calendars.html"},
    # ---------------------------------------------------------------- IBKR
    "ib_ordertypes_adaptive": {"url": "https://www.interactivebrokers.com/en/trading/orders/adaptive-algo.php",
                               "rel": "ib/orders_adaptive-algo.html"},
    "ib_ordertypes_loo": {"url": "https://www.interactivebrokers.com/en/trading/orders/loo.php",
                          "rel": "ib/orders_loo.html"},
    "ib_ordertypes_limit": {"url": "https://www.interactivebrokers.com/en/trading/orders/limit.php",
                            "rel": "ib/orders_limit.html"},
    "ib_cp_order_ticket": {"url": "https://www.ibkrguides.com/clientportal/trade/trade-button.htm",
                           "rel": "ib/ibkrguides_clientportal_trade-button.htm"},
    "ib_desktop_algos": {"url": "https://www.ibkrguides.com/ibkrdesktop/algorithmic-trading.htm",
                         "rel": "ib/ibkrguides_ibkrdesktop_algorithmic-trading.htm"},
    "ib_desktop_ticket": {"url": "https://www.ibkrguides.com/ibkrdesktop/parameters-order-ticket.htm",
                          "rel": "ib/ibkrguides_ibkrdesktop_parameters-order-ticket.htm"},
    "ib_delivery_exercise": {"url": "https://www.interactivebrokers.com/en/trading/delivery-exercise-actions.php",
                             "rel": "ib/delivery-exercise-actions.html"},
    "ib_campus_exercise": {"url": "https://www.interactivebrokers.com/campus/trading-lessons/exercise-and-assignment/",
                           "rel": "ib/campus_exercise-and-assignment.html"},
    "ib_cp_fyi": {"url": "https://www.ibkrguides.com/clientportal/ibfyi.htm", "rel": "ib/ibkrguides_clientportal_ibfyi.htm"},
    "ib_cp_alerts": {"url": "https://www.ibkrguides.com/clientportal/usersettings/alertnotification.htm",
                     "rel": "ib/ibkrguides_clientportal_alertnotification.htm"},
    "ib_cp_notifications": {"url": "https://www.ibkrguides.com/clientportal/messagecenter/notifications.htm",
                            "rel": "ib/ibkrguides_clientportal_notifications.htm"},
    # ---------------------------------------------------------------- 指数成分（ETF 官方持仓）与 Nasdaq-100 规则
    "spy_holdings": {"url": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx",
                     "rel": "index/holdings-daily-us-en-spy.xlsx"},
    "mdy_holdings": {"url": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-mdy.xlsx",
                     "rel": "index/holdings-daily-us-en-mdy.xlsx"},
    "spsm_holdings": {"url": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spsm.xlsx",
                      "rel": "index/holdings-daily-us-en-spsm.xlsx"},
    "qqq_holdings": {"url": "https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/QQQ/holdings/fund?idType=ticker&interval=monthly&productType=ETF",
                     "rel": "index/invesco_qqq_holdings.json"},
    "ndx_methodology": {"url": "https://indexes.nasdaqomx.com/docs/Methodology_NDX.pdf", "rel": "index/Methodology_NDX.pdf"},
    "spx_methodology": {"url": "https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-us-indices.pdf",
                        "rel": "index/methodology-sp-us-indices.pdf"},
    # ---------------------------------------------------------------- SEC：定期报告与重大事项
    "BE_10Q": _sec("BE", "0001628280-26-050247", "be-20260630.htm", "10-Q", "2026-07-28"),
    "BE_8K_warrant": _sec("BE", "0001628280-26-024896", "be-20260413.htm", "8-K", "2026-04-13"),
    "TEM_10Q": _sec("TEM", "0001193125-26-326090", "tem-20260630.htm", "10-Q", "2026-07-30"),
    "TEM_8K_merger": _sec("TEM", "0001193125-26-309073", "d128960d8k.htm", "8-K", "2026-07-20"),
    "TEM_8K_converts": _sec("TEM", "0001193125-26-220115", "d117982d8k.htm", "8-K", "2026-05-13"),
    "AXTI_10Q": _sec("AXTI", "0001437749-26-027677", "axti20260630_10q.htm", "10-Q", "2026-08-13"),
    "AXTI_8K_star_withdraw": _sec("AXTI", "0001437749-26-022984", "axti20260629_8k.htm", "8-K", "2026-07-08"),
    "AXTI_8K_offering": _sec("AXTI", "0001213900-26-045867", "ea0286957-8k_axt.htm", "8-K", "2026-04-21"),
    "FORM_10Q": _sec("FORM", "0001039399-26-000033", "form-20260627.htm", "10-Q", "2026-08-04"),
    "WDC_10K": _sec("WDC", "0001628280-26-057139", "wdc-20260703.htm", "10-K", "2026-08-14"),
    "WDC_8K_redeem": _sec("WDC", "0001193125-26-389859", "d23939d8k.htm", "8-K", "2026-09-14"),
    "ENTG_10Q": _sec("ENTG", "0001101302-26-000150", "entg-20260627.htm", "10-Q", "2026-08-04"),
    "MRVL_10Q": _sec("MRVL", "0001835632-26-000025", "mrvl-20260801.htm", "10-Q", "2026-08-28"),
    "MRVL_8K_google": _sec("MRVL", "0001193125-26-356217", "d412696d8k.htm", "8-K", "2026-08-19"),
    "MXL_10Q": _sec("MXL", "0001288469-26-000051", "mxl-20260630.htm", "10-Q", "2026-07-23"),
    "MU_10Q": _sec("MU", "0000723125-26-000015", "mu-20260528.htm", "10-Q", "2026-06-25"),
    "HBM_6K_ascu": _ex("HBM", "0001062993-26-003325", "exhibit99-1.htm", "6-K", "2026-06-24"),
    "HBM_6K_ascu_mcr": _ex("HBM", "0001062993-26-003425", "exhibit99-1.htm", "6-K", "2026-06-30"),
    "HBM_6K_q2_mda": _ex("HBM", "0001062993-26-003907", "exhibit99-2.htm", "6-K", "2026-07-29"),
    "INTC_10Q": _sec("INTC", "0000050863-26-000157", "intc-20260627.htm", "10-Q", "2026-07-24"),
    "INTC_424B5": _sec("INTC", "0001193125-26-345221", "d98483d424b5.htm", "424B5", "2026-08-12"),
    "INTC_8K_offering": _sec("INTC", "0001193125-26-346806", "d117670d8k.htm", "8-K", "2026-08-12"),
    "NBIS_6K_converts": _ex("NBIS", "0001104659-26-098924", "tm2623617d1_ex99-1.htm", "6-K", "2026-08-20"),
    "LITE_10K": _sec("LITE", "0001628280-26-057358", "lite-20260627.htm", "10-K", "2026-08-17"),
    "LITE_8K_exchange": _sec("LITE", "0001193125-26-249535", "d112771d8k.htm", "8-K", "2026-06-01"),
    "LITE_8K_exchange_apr": _sec("LITE", "0001193125-26-146256", "d13152d8k.htm", "8-K", "2026-04-08"),
    "CBRS_10Q": _sec("CBRS", "0001628280-26-056357", "cbrs-20260630.htm", "10-Q", "2026-08-12"),
    "CBRS_424B4": _sec("CBRS", "0001628280-26-035214", "cerebras-424b4.htm", "424B4", "2026-05-14"),
}
for _t, _c in CIK.items():
    SOURCES[f"{_t}_submissions"] = {"url": f"https://data.sec.gov/submissions/CIK{_c:010d}.json",
                                   "rel": f"sec/{_t}_submissions.json", "ticker": _t}

# FINRA 合并卖空量（公开接口，POST 查询；结算日 2026-09-15 为 09-28 前最近一次已公布）
FINRA_SI = {"id": "finra_si_20260915",
            "url": "https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest",
            "rel": "finra/consolidatedShortInterest_2026-09-15.json",
            "body": {"limit": 100,
                     "compareFilters": [{"compareType": "EQUAL", "fieldName": "settlementDate", "fieldValue": "2026-09-15"}],
                     "domainFilters": [{"fieldName": "symbolCode",
                                        "values": ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL", "MU",
                                                   "HBM", "INTC", "NBIS", "LITE", "CBRS"]}]}}
