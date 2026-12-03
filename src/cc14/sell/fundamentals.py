"""cc14-sell：估值用的基本面与一致预期（SPEC §2 的输入）。

规格：research/cc14/sell/SPEC.md §2（V1 本股历史、V2 同业相对、V3 反向 DCF、V4 目标价所需的输入）。
覆盖：SPEC v0.2 的 18 只（十四只 + TSM NVDA GOOGL CRWV，用户 2026-10-03 扩围）+ cc14 同业池其余 11 只，共 29 只（集合同 common.POOL）。

来源（全部存档，缓存优先：文件已存在就不再请求）
  data/cc14/valuation/raw/sec/   SEC EDGAR：company_tickers.json、<T>_companyfacts.json、<T>_submissions.json、
                                 补缺用的业绩新闻稿附件。经 src/cc_overvalued/options/sec_client.py 发出（运行时把它的
                                 RAW 指向本目录，不改该文件）；User-Agent 邮箱只从 config/sec_contact.local 读入内存。
  data/cc14/valuation/raw/yf/<UTC 时间戳>/   yfinance：info、revenue_estimate、earnings_estimate、analyst_price_targets、
                                 growth_estimates、eps_trend、季度与年度三表、10-02 前后日线；_manifest.json 记每个文件的取回时间。
                                 yfinance 1.x 默认通过 curl_cffi 以浏览器指纹访问 Yahoo（库的默认行为，与项目既有用法相同），
                                 本脚本没有另设 User-Agent；是否符合数据源规定须在法务确认时一并说明。
  research/valuation/nbis_2026-09-28/outputs/fin_quarterly.csv（另一会话，只读）：NBIS 2024Q3 起的季度数（6-K 新闻稿）。
  data/cc14/valuation/raw/sec/filings/TSM_*、HBM_*：两家外国申报人的 6-K 原文（TSM 业绩新闻稿与季度合并财报，
                                 HBM 季度与年度财务报表），解析成季度数（见 tsm_6k、hbm_6k）。
  data/cc14/refresh/<ASOF>/prices_daily.csv（只读）：识别拆股（close_raw ÷ close 的跳变）。

产出
  data/cc14/valuation/fundamentals_long.csv       每个数值一行：代码、项目、期间起止、数值、申报日、表格、来源、是否推导。
                                                  同一期间的每个申报版本都保留（时点一致：按申报日取当时可见的版本）。
  data/cc14/valuation/fundamentals_quarterly.csv  每季一行（2019 年起），取最早申报的版本；filed = 该季数字全部可见的日期。
  data/cc14/valuation/snapshot.csv                2026-10-02 时点：TTM、NTM、EV、净债务、一致预期、目标价、增速。
  data/cc14/valuation/splits.csv                  拆股表（除权日、比例），供历史市值换算股本口径。
  data/cc14/valuation/convertibles.csv、post_cover_events.csv   可转债明细；封面日后的发行类申报。
  research/cc14/sell/fund/crosscheck_yf_*.csv     营收、营业利润与 yfinance 的逐季核对。
  research/cc14/sell/fund/FUND.md                 覆盖与注意事项（由数据生成）。
  research/cc14/sell/fund/run_manifest.json       输入与代码 sha256、参数、时间。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/fundamentals.py [--fetch] [--build]
  不带参数 = 先抓（缓存优先）再建。--fetch 只抓；--build 只用已有存档。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import math
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
NET_OVER_OP_MIN = 1.25      # FUND §5：TTM 净利润 ≥ 1.25 × 营业利润（营业利润 > 0）时提示营业外收益抬高净利润
sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from src.cc14.model import common  # noqa: E402
from cc14.sell import data as SD  # noqa: E402

TICKERS14 = list(common.TICKERS14)
ADDED4 = ["TSM", "NVDA", "GOOGL", "CRWV"]   # SPEC v0.2 §0：用户 2026-10-03 把目标扩到 18 只
TARGETS = TICKERS14 + ADDED4                    # 18 只研究对象
PEERS = [t for t in common.PEERS if t not in TARGETS]   # 同业池其余 11 只（只作 V2 同业）
POOL = TARGETS + PEERS
ASOF = SD.ASOF                     # 本期收盘日（cc14.sell.data.WEEKS 的最后一个）
ASOF_S = ASOF.strftime("%m-%d")
ASOF_D = str(ASOF.date())
HIST_START = pd.Timestamp("2019-01-01")

VAL = ROOT / "data" / "cc14" / "valuation"
RAW_SEC = VAL / "raw" / "sec"
RAW_YF = VAL / "raw" / "yf"
OUT_DIR = ROOT / "research" / "cc14" / "sell" / "fund"
CHAINS = SD.CHAIN_DIR
NBIS_HISTORY = ROOT / "research" / "valuation" / "nbis_2026-09-28" / "outputs" / "fin_quarterly.csv"
NBIS_CURRENT = SD.REFRESH / "nbis_quarterly.csv"
NBIS_CURRENT_META = SD.REFRESH / "nbis_latest.json"
NBIS_OTHER = NBIS_CURRENT if NBIS_CURRENT.exists() else NBIS_HISTORY
EARN = ROOT / "data" / "cc14" / "earnings_dates.csv"
REFRESH_EARN = SD.REFRESH / "earnings_dates.csv"
REFRESH_PRICES = SD.REFRESH / "prices_daily.csv"
# SEC companyfacts、submissions、company_tickers 按期存档（10-02 那一期在 raw/sec 根目录；其后各期在 raw/sec/snap/<日期>/）；
# 申报原文 filings/ 按 accession 命名、不会变，各期共用。
SEC_SNAP_REL = "" if ASOF == pd.Timestamp("2026-10-02") else f"snap/{ASOF.date()}/"   # 10-02 那一期在根目录
SEC_SNAP = RAW_SEC / SEC_SNAP_REL if SEC_SNAP_REL else RAW_SEC
YF_WIN = (str((ASOF - pd.Timedelta(days=11)).date()), str((ASOF + pd.Timedelta(days=1)).date()))   # 现价前后的 yfinance 日线窗口

TSM_ADS_RATIO = 5          # 1 股 TSM ADS = 5 股普通股（20-F 封面与存托协议）
FOREIGN = {"TSM": "20-F", "NBIS": "20-F", "HBM": "40-F"}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------------------------- 抓取：SEC
def sec_client():
    """把 sec_client 的存档目录在本进程内指向 data/cc14/valuation/raw/sec（不改原文件）。"""
    from src.cc_overvalued.options import sec_client as sc
    SEC_SNAP.mkdir(parents=True, exist_ok=True)
    sc.RAW = RAW_SEC
    sc.MANIFEST = SEC_SNAP / "_manifest.json"
    return sc, sc.SecClient()


def cik_map() -> dict[str, int]:
    p = SEC_SNAP / "company_tickers.json"
    if not p.exists():
        _, c = sec_client()
        SEC_SNAP.mkdir(parents=True, exist_ok=True)
        c.fetch("https://www.sec.gov/files/company_tickers.json", SEC_SNAP_REL + "company_tickers.json")
        c.save_manifest()
    ct = json.loads(p.read_text(encoding="utf-8"))
    return {v["ticker"]: int(v["cik_str"]) for v in ct.values()}


def fetch_sec(tickers=POOL) -> None:
    sc, c = sec_client()
    SEC_SNAP.mkdir(parents=True, exist_ok=True)
    c.fetch("https://www.sec.gov/files/company_tickers.json", SEC_SNAP_REL + "company_tickers.json")
    ciks = cik_map()
    for t in tickers:
        cik = ciks[t]
        for kind, url in [("companyfacts", f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"),
                          ("submissions", f"https://data.sec.gov/submissions/CIK{cik:010d}.json")]:
            name = f"{SEC_SNAP_REL}{t}_{kind}.json"
            try:
                c.fetch(url, name)
            except RuntimeError as e:   # CBRS 等新上市公司可能还没有 companyfacts
                print(f"[sec] {t} {kind}: {e}")
    c.save_manifest()


def fetch_sec_doc(t: str, accn: str, doc: str) -> Path:
    """取一份申报原文（如 8-K/6-K 附件）。"""
    sc, c = sec_client()
    cik = cik_map()[t]
    name = f"filings/{t}_{accn}_{doc}"
    (RAW_SEC / "filings").mkdir(parents=True, exist_ok=True)
    url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/{doc}"
    c.fetch(url, name)
    c.save_manifest()
    return RAW_SEC / name


def fetch_sec_index(t: str, accn: str) -> dict:
    sc, c = sec_client()
    cik = cik_map()[t]
    (RAW_SEC / "filings").mkdir(parents=True, exist_ok=True)
    name = f"filings/{t}_{accn}_index.json"
    url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/index.json"
    b = c.fetch(url, name)
    c.save_manifest()
    return json.loads(b)


# --------------------------------------------------------------------------------------------- 抓取：yfinance
YF_ITEMS = ["info", "revenue_estimate", "earnings_estimate", "analyst_price_targets", "growth_estimates", "eps_trend",
            "quarterly_income_stmt", "quarterly_cashflow", "quarterly_balance_sheet", "income_stmt", "cashflow",
            "balance_sheet", "history"]


def yf_dir(complete_only: bool = True) -> Path | None:
    """本期（ASOF）的存档目录：清单的 asof 等于 ASOF；没有 asof 键的（10-02 那一期、复核各阶段的存档）要求目录时间戳晚于本期收盘。"""
    if not RAW_YF.exists():
        return None
    for d in sorted([p for p in RAW_YF.iterdir() if p.is_dir()], reverse=True):
        m = d / "_manifest.json"
        if not m.exists():
            continue
        j = json.loads(m.read_text(encoding="utf-8"))
        ok = (j.get("asof", str(ASOF.date())) == str(ASOF.date())) and SD.stamp_ok(d.name)
        if not ok:
            continue
        if j.get("complete") or not complete_only:
            return d
    return None


def yf_item_ok(directory: Path, manifest: dict, key: str) -> bool:
    rec = manifest.get("files", {}).get(key, {})
    name = rec.get("file", "")
    return bool(name and not name.endswith(".err.json") and (directory / name).is_file())


def fetch_yf(tickers=POOL) -> Path:
    """建一个新的存档目录并抓全；已有完整存档时不再抓（缓存优先）。未完成的存档目录续抓缺的代码。"""
    import yfinance as yf
    done = yf_dir(True)
    if done is not None:
        print(f"[yf] 已有完整存档 {done.relative_to(ROOT)}，不再抓")
        fetch_yf_fx(done)
        fetch_yf_tw(done)
        return done
    part = yf_dir(False)
    if part is not None:
        d = part
        man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    else:
        d = RAW_YF / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        d.mkdir(parents=True, exist_ok=False)
        man = {"schema": "cc14-sell-yf/1", "source": "Yahoo Finance 非官方接口，经 yfinance 库",
               "yfinance_version": yf.__version__,
               "http_client_note": "yfinance 1.x 默认会话（curl_cffi 浏览器指纹），本脚本未另设 User-Agent",
               "asof": str(ASOF.date()), "started_at_utc": now_utc(), "files": {}, "complete": False}
    for t in tickers:
        if all(yf_item_ok(d, man, f"{t}_{it}") for it in YF_ITEMS):
            continue
        tk = yf.Ticker(t)
        for it in YF_ITEMS:
            key = f"{t}_{it}"
            if yf_item_ok(d, man, key):
                continue
            if key in man["files"]:
                man.setdefault("previous_attempts", {}).setdefault(key, []).append(man["files"][key])
            for attempt in range(3):
                try:
                    if it == "info":
                        obj = tk.info
                        b = json.dumps(obj, default=str, ensure_ascii=False, indent=1).encode()
                        ext = "json"
                    elif it == "analyst_price_targets":
                        b = json.dumps(tk.analyst_price_targets, default=str, indent=1).encode()
                        ext = "json"
                    elif it == "history":
                        h = tk.history(start=YF_WIN[0], end=YF_WIN[1], auto_adjust=False, actions=True)
                        h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
                        b = h.to_csv(float_format="%.6f").encode()
                        ext = "csv"
                    else:
                        df = getattr(tk, it)
                        b = (df.to_csv() if isinstance(df, pd.DataFrame) else json.dumps(df, default=str)).encode()
                        ext = "csv"
                    break
                except Exception as e:  # noqa: BLE001
                    err = f"{type(e).__name__}: {e}"
                    time.sleep(2 + 3 * attempt)
            else:
                b, ext = json.dumps({"error": err}).encode(), "err.json"
            fp = d / f"{key}.{ext}"
            if fp.exists():
                fp = d / f"{key}.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.{ext}"
            fp.write_bytes(b)
            man["files"][key] = {"file": fp.name, "fetched_at_utc": now_utc(), "bytes": len(b), "sha256": sha256_bytes(b)}
            (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(0.3)
        print(f"[yf] {t} 完成")
    man["complete"] = all(yf_item_ok(d, man, f"{t}_{it}") for t in tickers for it in YF_ITEMS)
    man["finished_at_utc"] = now_utc()
    (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    fetch_yf_fx(d)
    fetch_yf_tw(d)
    return d


FX_KEY = "FX_TWDX_history"   # Yahoo 代码 TWD=X：1 美元兑新台币


def fetch_yf_fx(d: Path) -> None:
    """TSM 的新台币数字换算美元用的汇率（存进同一存档目录，清单单独记取回时间）。"""
    import yfinance as yf
    man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    if FX_KEY in man["files"]:
        return
    h = yf.Ticker("TWD=X").history(start=YF_WIN[0], end=YF_WIN[1], auto_adjust=False)
    h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
    b = h.to_csv(float_format="%.6f").encode()
    fp = d / f"{FX_KEY}.csv"
    fp.write_bytes(b)
    man["files"][FX_KEY] = {"file": fp.name, "fetched_at_utc": now_utc(), "bytes": len(b), "sha256": sha256_bytes(b),
                            "note": "Yahoo TWD=X 日线（USD/TWD），收盘价"}
    (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")


# TSM 本地口径（台股 2330.TW 价格与逐日汇率）：ADS 价格含相对台股的溢价，V1–V3 的 TSM 市值以台股价为主口径（FUND §4.2、§4.3）
TW_START, TW_END = "2018-01-01", YF_WIN[1]
TW_KEYS = {"FX_TWDX_daily_long": ("TWD=X", "Yahoo TWD=X 日线（USD/TWD，1 美元兑新台币），2018 年起，收盘价"),
           "TW_2330_history": ("2330.TW", "Yahoo 2330.TW 日线（台积电台股，新台币），2018 年起；Close 为未经股息调整的收盘价")}
TW_PRICE_KEY, TW_FX_KEY = "TW_2330_history", "FX_TWDX_daily_long"


def fetch_yf_tw(d: Path) -> None:
    """2330.TW 与 TWD=X 的长日线（存进同一存档目录；清单单独记取回时间）。缓存优先：已存档则不抓。"""
    import yfinance as yf
    man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    for key, (sym, note) in TW_KEYS.items():
        if key in man["files"]:
            continue
        h = yf.Ticker(sym).history(start=TW_START, end=TW_END, auto_adjust=False, actions=True)
        h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
        b = h.to_csv(float_format="%.6f").encode()
        fp = d / f"{key}.csv"
        fp.write_bytes(b)
        man["files"][key] = {"file": fp.name, "fetched_at_utc": now_utc(), "bytes": len(b), "sha256": sha256_bytes(b),
                             "symbol": sym, "start": TW_START, "end_exclusive": TW_END, "note": note}
        (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
        time.sleep(1.0)


# --------------------------------------------------------------------------------------------- SEC companyfacts → 长表
# 每个项目的候选标签，按优先级。流量项（duration）与存量项（instant）分开。
FLOW_TAGS = {
    "us-gaap": {
        "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                    "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet"],
        "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold",
                            "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization"],
        "gross_profit": ["GrossProfit"],
        "op_income": ["OperatingIncomeLoss"],
        "net_income": ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"],
        "da": ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
               "DepreciationAndAmortization"],
        "depreciation": ["Depreciation"],
        "amortization_intangibles": ["AmortizationOfIntangibleAssets"],
        # 有终止经营时优先持续经营口径（与营收口径一致，如 NBIS、WDC 分拆后）
        "ocf": ["NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
                "NetCashProvidedByUsedInOperatingActivities"],
        "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
                  "PaymentsToAcquirePropertyPlantAndEquipmentAndIntangibleAssets"],
        "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
        "basic_shares": ["WeightedAverageNumberOfSharesOutstandingBasic"],
        "eps_diluted": ["EarningsPerShareDiluted"],
        "incr_shares_sbc": ["IncrementalCommonSharesAttributableToShareBasedPaymentArrangements"],
        "incr_shares_debt": ["IncrementalCommonSharesAttributableToConversionOfDebtSecurities"],
        "incr_shares_pref": ["IncrementalCommonSharesAttributableToConversionOfPreferredStock"],
    },
    "ifrs-full": {
        "revenue": ["Revenue", "RevenueFromContractsWithCustomers"],
        "cost_of_revenue": ["CostOfSales"],
        "gross_profit": ["GrossProfit"],
        "op_income": ["ProfitLossFromOperatingActivities"],
        "net_income": ["ProfitLossAttributableToOwnersOfParent", "ProfitLoss"],
        "da": ["DepreciationAndAmortisationExpense", "AdjustmentsForDepreciationAndAmortisationExpense"],
        "ocf": ["CashFlowsFromUsedInOperatingActivities"],
        "capex": ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
                  "PurchaseOfPropertyPlantAndEquipment"],
        "diluted_shares": ["AdjustedWeightedAverageShares"],
        "basic_shares": ["WeightedAverageShares"],
        "eps_diluted": ["DilutedEarningsLossPerShare"],
    },
}
STOCK_TAGS = {
    "us-gaap": {
        "cash": ["CashAndCashEquivalentsAtCarryingValue",
                 "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
        # 资产负债表“短期投资 / 有价证券（流动）”一行。DebtSecuritiesCurrent：NVDA 自 FY2026 10-K（2026-01-25）起改用此标签。
        # 只取债务类（现金管理）投资；以公允价值计量的权益证券（战略持股）另列 eq_securities_fvni，不计入现金类。
        "st_investments": ["ShortTermInvestments", "MarketableSecuritiesCurrent",
                           "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "DebtSecuritiesCurrent"],
        "eq_securities_fvni": ["EquitySecuritiesFvNiCurrent", "EquitySecuritiesFvNi"],
        "debt_lt_total": ["LongTermDebt"],
        "debt_combined": ["DebtLongtermAndShorttermCombinedAmount"],
        # UnsecuredLongTermDebt（标准标签名 Unsecured Long-term Debt, Noncurrent）与 UnsecuredDebtCurrent：ADI 在
        # FY2019–FY2022 的资产负债表“Long-term debt”“Debt, current”两行用这两个标签（如 10-K 0000006281-21-000294
        # 2021-10-30：6,253,212,000 + 516,663,000），优先级最低。
        "debt_noncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations",
                            "ConvertibleDebtNoncurrent", "ConvertibleNotesPayable", "LongTermNotesPayable",
                            "UnsecuredLongTermDebt"],
        "debt_current": ["DebtCurrent", "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent",
                         "ConvertibleNotesPayableCurrent", "ConvertibleDebtCurrent", "UnsecuredDebtCurrent"],
        "st_borrowings": ["ShortTermBorrowings"],
        "commercial_paper": ["CommercialPaper"],
        "nci": ["MinorityInterest"],
        "equity": ["StockholdersEquity"],
    },
    "ifrs-full": {
        "cash": ["CashAndCashEquivalents"],
        "st_investments": ["CurrentInvestments"],
        "debt_combined": ["Borrowings"],
        "debt_noncurrent": ["LongtermBorrowings", "NoncurrentPortionOfNoncurrentBorrowings"],
        "debt_current": ["CurrentPortionOfLongtermBorrowings", "ShorttermBorrowings"],
        "nci": ["NoncontrollingInterests"],
        "equity": ["EquityAttributableToOwnersOfParent"],
    },
}
# 个别公司的报表行用自定义标签（companyfacts 不收录），在通用标签之后追加最接近的标准标签（优先级最低）。
# KLAC：资产负债表“Marketable securities”为 klac:DebtSecuritiesAvailableForSaleAndEquitySecuritiesFairValue
# （10-K 0000319201-26-000027：3,252,566,000），其中债务证券 = us-gaap:AvailableForSaleSecuritiesDebtSecurities
# （3,205,794,000），另有约 0.05 十亿权益证券未能取到；KLAC 没有非流动投资标签，故该合计即流动部分。
STOCK_TAG_EXTRA = {"KLAC": {"st_investments": ["AvailableForSaleSecuritiesDebtSecurities"]}}
CURRENCY = {"TSM": "TWD"}   # 其余 USD；HBM 的 ifrs-full 单位核实为 USD（见 FUND.md）


def load_cf(t: str) -> dict | None:
    p = SEC_SNAP / f"{t}_companyfacts.json"
    if not p.exists():                      # 新上市公司可能没有 companyfacts；其余名字缺文件多半是存档目录指错，打出来，不静默
        print(f"[warn] {t}：{p} 不存在，companyfacts 按空处理", file=sys.stderr)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _facts(cf: dict, tax: str, tag: str, unit: str) -> pd.DataFrame:
    try:
        rows = cf["facts"][tax][tag]["units"][unit]
    except KeyError:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    for c in ["start", "end", "filed"]:
        if c in df:
            df[c] = pd.to_datetime(df[c])
    df["tag"] = tag
    return df


SHARE_ITEMS = ("diluted_shares", "basic_shares", "incr_shares_sbc", "incr_shares_debt", "incr_shares_pref")


def _unit(item: str, cur: str) -> str:
    if item in SHARE_ITEMS:
        return "shares"
    if item == "eps_diluted":
        return f"{cur}/shares"
    return cur


def flow_versions(cf: dict, tax: str, item: str, cur: str) -> pd.DataFrame:
    """某流量项全部的（start, end, filed）版本；同一期间多标签时取优先级最高的标签（营收取最大值）。"""
    frames = []
    for pr, tag in enumerate(FLOW_TAGS[tax].get(item, [])):
        f = _facts(cf, tax, tag, _unit(item, cur))
        if f.empty or "start" not in f:
            continue
        f = f.dropna(subset=["start"]).copy()
        f["prio"] = pr
        frames.append(f)
    if not frames:
        return pd.DataFrame()
    f = pd.concat(frames, ignore_index=True)
    f["days"] = (f["end"] - f["start"]).dt.days + 1
    f = f[f["days"] >= 60]
    # 同一期间、同一申报：营收取各标签最大值（分项标签小于合计）；其余取优先级最高的标签
    if item == "revenue":
        f = f.sort_values(["start", "end", "filed", "val"], ascending=[True, True, True, False])
    else:
        f = f.sort_values(["start", "end", "filed", "prio"])
    f = f.drop_duplicates(["start", "end", "accn"], keep="first")
    f["source"] = f"SEC companyfacts ({tax})"
    return f[["start", "end", "days", "val", "filed", "form", "accn", "tag", "source"]].reset_index(drop=True)


def stock_versions(cf: dict, tax: str, item: str, cur: str, t: str | None = None) -> pd.DataFrame:
    frames = []
    tags = STOCK_TAGS[tax].get(item, []) + STOCK_TAG_EXTRA.get(t, {}).get(item, [])
    for pr, tag in enumerate(tags):
        f = _facts(cf, tax, tag, cur)
        if f.empty:
            continue
        if "start" in f:
            f = f[f["start"].isna()]
        f = f.copy()
        f["prio"] = pr
        frames.append(f)
    if not frames:
        return pd.DataFrame()
    f = pd.concat(frames, ignore_index=True).sort_values(["end", "filed", "prio"])
    f = f.drop_duplicates(["end", "accn"], keep="first")
    f["source"] = f"SEC companyfacts ({tax})"
    return f[["end", "val", "filed", "form", "accn", "tag", "source"]].reset_index(drop=True)


def _asof_value(v: pd.DataFrame, start, end, at) -> tuple | None:
    """(start, end) 期间在 at 时点可见的最新版本：(值, 申报日, 表格, 标签, accn, 来源)。"""
    m = v[(v["start"] == start) & (v["end"] == end) & (v["filed"] <= at)]
    if m.empty:
        return None
    r = m.sort_values("filed").iloc[-1]
    return float(r["val"]), r["filed"], r["form"], r["tag"], r["accn"], r["source"]


def quarterize(v: pd.DataFrame, additive: bool = True) -> pd.DataFrame:
    """把 10-Q/10-K 的 3 个月、年初至今、全年数据拆成单季。

    直接值：天数 60–120 的期间。推导值：同一起点的两个累计期间之差（如 全年 − 九个月），
    仅对可加项（additive=True），filed = 两个分量首次申报日的较晚者。直接值比推导值更早可见时只用直接值；
    推导值更早可见时（如 10-K 只给全年、次年才给单季），推导值记 first，之后的直接值记 restated。
    同一期末的版本按可见先后排列，数值相同的后续版本不重复记录。
    """
    if v.empty:
        return pd.DataFrame()
    out = []
    direct = v[(v["days"] >= 60) & (v["days"] <= 120)]
    for (s, e), g in direct.groupby(["start", "end"]):
        g = g.sort_values("filed")
        seen = set()
        for r in g.itertuples(index=False):
            if r.val in seen:
                continue
            seen.add(r.val)
            out.append(dict(start=s, end=e, val=float(r.val), filed=r.filed, form=r.form, tag=r.tag, accn=r.accn,
                            source=r.source, derived="", vintage="first" if len(seen) == 1 else "restated"))
    if additive:
        # 直接值最早可见日（按期末对齐，起点容差 3 天）
        direct_first = {}
        for o in out:
            k = o["end"]
            direct_first[k] = min(direct_first.get(k, o["filed"]), o["filed"])
        for s, g in v.groupby("start"):
            ends = sorted(g["end"].unique())
            for e1, e2 in zip(ends[:-1], ends[1:]):
                gap = (pd.Timestamp(e2) - pd.Timestamp(e1)).days
                if not 60 <= gap <= 120:
                    continue
                qs, qe = pd.Timestamp(e1) + pd.Timedelta(days=1), pd.Timestamp(e2)
                f1 = g[g["end"] == e1]["filed"].min()
                f2 = g[g["end"] == e2]["filed"].min()
                at0 = max(f1, f2)
                if qe in direct_first and direct_first[qe] <= at0:
                    continue   # 直接值不晚于推导值可见：只用直接值
                a = _asof_value(v, s, e2, at0)
                b = _asof_value(v, s, e1, at0)
                if a is None or b is None:
                    continue
                desc = f"{pd.Timestamp(s).date()}→{qe.date()} 减 {pd.Timestamp(s).date()}→{pd.Timestamp(e1).date()}"
                out.append(dict(start=qs, end=qe, val=a[0] - b[0], filed=at0, form=a[2], tag=a[3],
                                accn=a[4], source=a[5] if a[5] == b[5] else f"{a[5]}；{b[5]}", derived=desc,
                                vintage="first"))
                if qe not in direct_first:   # 没有直接值时，另记由最新版本推导的重述
                    atl = g["filed"].max()
                    al = _asof_value(v, s, e2, atl)
                    bl = _asof_value(v, s, e1, atl)
                    if al and bl and abs((al[0] - bl[0]) - (a[0] - b[0])) > 0.5:
                        out.append(dict(start=qs, end=qe, val=al[0] - bl[0], filed=max(al[1], bl[1]),
                                        form=al[2], tag=al[3], accn=al[4],
                                        source=al[5] if al[5] == bl[5] else f"{al[5]}；{bl[5]}",
                                        derived=desc, vintage="restated"))
    if not out:
        return pd.DataFrame()
    df = pd.DataFrame(out).sort_values(["end", "filed"])
    # 同一期末（起点容差内）按可见先后重排版本：最早 = first，其后值不同者 = restated
    rows = []
    for e, g in df.groupby("end"):
        seen = []
        for r in g.to_dict("records"):
            if any(abs(r["val"] - x) <= 0.5 for x in seen):
                continue
            r["vintage"] = "first" if not seen else "restated"
            seen.append(r["val"])
            rows.append(r)
    return pd.DataFrame(rows)


GAP_NOTES: dict[str, list[str]] = {}   # 运行中记录的补缺说明（写进 FUND.md）
LONG_COLS = ["ticker", "item", "period", "start", "end", "val", "currency", "filed", "form", "accn", "tag", "source",
             "derived", "vintage"]


def build_long(t: str, extra_flow: pd.DataFrame | None = None, extra_stock: pd.DataFrame | None = None,
               cf_cut: pd.Timestamp | None = None) -> pd.DataFrame:
    """一只股票的长表：季度流量（Q）、年初至今（YTD）、全年（FY）、存量（I）。

    cf_cut：companyfacts 的流量与存量只用期末早于该日的（TSM：此后改用口径不同的 6-K，见 tsm_6k）。

    extra_flow / extra_stock：SEC companyfacts 以外的补缺数据（8-K 新闻稿、招股书、6-K 新闻稿、yfinance），
    列为 item、start、end、val、filed、form、accn、source；与 companyfacts 合并后再拆季。
    """
    cf = load_cf(t) or {"facts": {}}
    if cf["facts"]:
        cf, note = merge_missing_periodic(t, cf)
        if note:
            GAP_NOTES.setdefault(t, []).append(note)
    tax = "ifrs-full" if len(cf["facts"].get("ifrs-full", {})) > 20 else "us-gaap"
    cur = CURRENCY.get(t, "USD")
    rows = []
    items = list(FLOW_TAGS[tax]) + [i for i in FLOW_TAGS["us-gaap"] if i not in FLOW_TAGS[tax]]
    for item in items:
        v = flow_versions(cf, tax, item, cur) if cf["facts"] else pd.DataFrame()
        if cf_cut is not None and not v.empty:
            v = v[v["end"] < cf_cut].reset_index(drop=True)
        if extra_flow is not None and not extra_flow.empty:
            x = extra_flow[extra_flow["item"] == item].copy()
            if not x.empty:
                x["days"] = (x["end"] - x["start"]).dt.days + 1
                x["tag"] = x.get("tag", pd.Series("", index=x.index)).fillna("")
                v = pd.concat([v, x[["start", "end", "days", "val", "filed", "form", "accn", "tag", "source"]]],
                              ignore_index=True) if not v.empty else x[["start", "end", "days", "val", "filed", "form",
                                                                         "accn", "tag", "source"]].reset_index(drop=True)
        if v.empty:
            continue
        q = quarterize(v, additive=item not in SHARE_ITEMS + ("eps_diluted",))
        if not q.empty:
            q["period"] = "Q"
            q["item"] = item
            rows.append(q)
        for per, lo, hi in [("YTD", 150, 300), ("FY", 330, 400)]:
            g = v[(v["days"] >= lo) & (v["days"] <= hi)].sort_values("filed")
            if g.empty:
                continue
            g = g.drop_duplicates(["start", "end", "val"], keep="first").copy()
            g["vintage"] = np.where(g.duplicated(["start", "end"], keep="first"), "restated", "first")
            g["derived"] = ""
            g["period"] = per
            g["item"] = item
            rows.append(g[["start", "end", "val", "filed", "form", "accn", "tag", "source", "derived", "vintage", "period",
                           "item"]])
    stock_items = list(STOCK_TAGS[tax]) + [i for i in STOCK_TAGS["us-gaap"] if i not in STOCK_TAGS[tax]]
    for item in stock_items:
        v = stock_versions(cf, tax, item, cur, t) if cf["facts"] else pd.DataFrame()
        if cf_cut is not None and not v.empty:
            v = v[v["end"] < cf_cut].reset_index(drop=True)
        if extra_stock is not None and not extra_stock.empty:
            x = extra_stock[extra_stock["item"] == item].copy()
            if not x.empty:
                x["tag"] = x.get("tag", pd.Series("", index=x.index)).fillna("")
                v = pd.concat([v, x[["end", "val", "filed", "form", "accn", "tag", "source"]]], ignore_index=True)
        if v.empty:
            continue
        v = v.sort_values("filed").drop_duplicates(["end", "val"], keep="first").copy()
        v["vintage"] = np.where(v.duplicated(["end"], keep="first"), "restated", "first")
        v["start"] = pd.NaT
        v["derived"] = ""
        v["period"] = "I"
        v["item"] = item
        rows.append(v[["start", "end", "val", "filed", "form", "accn", "tag", "source", "derived", "vintage", "period",
                       "item"]])
    dei = cf["facts"].get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    if dei:
        d = pd.DataFrame(dei)
        d["end"] = pd.to_datetime(d["end"])
        d["filed"] = pd.to_datetime(d["filed"])
        d = d.groupby(["accn", "end", "filed", "form"], as_index=False)["val"].sum()
        d["start"] = pd.NaT
        d["tag"] = "dei:EntityCommonStockSharesOutstanding"
        d["source"] = "SEC companyfacts (dei)"
        d["derived"] = ""
        d["vintage"] = "first"
        d["period"] = "I"
        d["item"] = "shares_outstanding_cover"
        rows.append(d[["start", "end", "val", "filed", "form", "accn", "tag", "source", "derived", "vintage", "period",
                       "item"]])
    if not rows:
        return pd.DataFrame(columns=LONG_COLS)
    df = pd.concat(rows, ignore_index=True)
    df["ticker"] = t
    df["currency"] = np.where(df["item"].isin(list(SHARE_ITEMS) + ["shares_outstanding_cover", "shares_outstanding_bs"]),
                              "shares", np.where(df["item"] == "eps_diluted", f"{cur}/share", cur))
    return df[LONG_COLS].sort_values(["item", "period", "end", "filed"]).reset_index(drop=True)


# --------------------------------------------------------------------------------------------- 补缺：申报原文
def submissions(t: str) -> pd.DataFrame:
    s = pd.DataFrame(json.loads((SEC_SNAP / f"{t}_submissions.json").read_text(encoding="utf-8"))["filings"]["recent"])
    s["filingDate"] = pd.to_datetime(s["filingDate"])
    return s


def latest_periodic(t: str, asof=ASOF) -> pd.Series:
    s = submissions(t)
    s = s[s["form"].isin(["10-Q", "10-K", "20-F", "40-F"]) & (s["filingDate"] <= asof)]
    return s.sort_values("filingDate").iloc[-1]


def flatten_html(p: Path) -> list[str]:
    import html as _html
    t = p.read_text(encoding="utf-8", errors="ignore")
    t = re.sub(r"[\r\n]+", " ", t)
    t = re.sub(r"<br\s*/?>", " ", t, flags=re.I)
    t = re.sub(r"<(td|th)[^>]*>", " | ", t)
    t = re.sub(r"</tr>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = _html.unescape(t)
    t = re.sub(r"[ \t\xa0​]+", " ", t)
    t = re.sub(r"(\| *)+", "| ", t)
    return [ln.strip() for ln in t.split("\n") if ln.strip()]


def row_numbers(line: str) -> list[float]:
    """表格行 → 数值（括号为负；跳过百分比与 $ 记号）。"""
    out = []
    for cell in line.split("|")[2:]:
        c = cell.strip().replace(",", "").replace("$", "").strip()
        if not c or c.endswith("%") or c in ("—", "-", "–"):
            continue
        m = re.fullmatch(r"\(?(-?\d+(?:\.\d+)?)\)?", c)
        if m:
            v = float(m.group(1))
            out.append(-v if c.startswith("(") else v)
    return out


def find_row(lines: list[str], label: str, start: int = 0, nth: int = 0) -> tuple[int, list[float]]:
    k = 0
    for i in range(start, len(lines)):
        if re.match(r"^\| ?" + label, lines[i]):
            if k == nth:
                return i, row_numbers(lines[i])
            k += 1
    raise KeyError(label)


def cover_shares(t: str, asof=ASOF) -> dict:
    """最新定期报告封面的流通股数（各股类相加）。优先 companyfacts 的 dei；缺时取该申报的 R1.htm（封面页 XBRL 渲染）。"""
    per = latest_periodic(t, asof)
    accn = per["accessionNumber"]
    cf = load_cf(t) or {"facts": {}}
    dei = cf["facts"].get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    hit = [f for f in dei if f["accn"] == accn]
    if hit:
        return {"shares": float(sum(f["val"] for f in hit)), "date": hit[0]["end"], "form": per["form"], "accn": accn,
                "filed": str(per["filingDate"].date()), "source": "companyfacts dei:EntityCommonStockSharesOutstanding",
                "classes": len(hit)}
    p = fetch_sec_doc(t, accn, "R1.htm")
    lines = flatten_html(p)
    head = " ".join(lines[:6])
    scale = 1e6 if re.search(r"shares in Millions", head, re.I) else 1e3 if re.search(r"shares in Thousands", head, re.I) else 1.0
    dates = re.findall(r"(\w{3}\. \d{1,2}, \d{4})", head)
    vals = []
    for ln in lines:
        if re.match(r"^\| ?Entity Common Stock, Shares Outstanding", ln):
            vals += [v * scale for v in row_numbers(ln) if v > 0]
    if not vals:
        return {"shares": np.nan, "date": None, "form": per["form"], "accn": accn, "filed": str(per["filingDate"].date()),
                "source": "R1.htm 未找到股数", "classes": 0}
    # 封面股数的日期：表头各列日期的最大值（10-Q/10-K 为封面日，20-F 为财年末）
    d = max(pd.Timestamp(x.replace(".", "")) for x in dates).date().isoformat() if dates else None
    return {"shares": float(sum(vals)), "date": d, "form": per["form"], "accn": accn, "filed": str(per["filingDate"].date()),
            "source": f"filings/{t}_{accn}_R1.htm（封面页各股类相加）", "classes": len(vals)}


def post_cover_filings(t: str, after: str, asof=ASOF) -> list[str]:
    """封面日之后、asof 之前可能改变股数的申报（发行、注册、8-K 8.01/3.02），供解释股数差异。"""
    s = submissions(t)
    s = s[(s["filingDate"] > pd.Timestamp(after)) & (s["filingDate"] <= asof)]
    m = s["form"].str.match(r"^(424B\d|S-3ASR|S-3|F-10|F-3|F-3ASR)$") | (
        (s["form"] == "8-K") & s["items"].str.contains(r"3\.02|8\.01", regex=True))
    return [f"{r.filingDate.date()} {r.form}{(' ' + r.items) if r.items else ''} {r.accessionNumber}" for r in s[m].itertuples()]


# 补缺数据：只收有原文存档的。单位：MU 百万美元，CBRS 千美元。
MU_8K = ("0000723125-26-000018", "a2026q4ex991-pressrelease.htm")
CBRS_424B4 = ("0001628280-26-035214", "cerebras-424b4.htm")


def mu_press_release() -> pd.DataFrame:
    """MU FQ4-26（2026-05-29 至 2026-09-03，14 周）与 FY26：10-K 在 10-02 前未申报，取 2026-09-30 的 8-K 附件 99.1。"""
    p = fetch_sec_doc("MU", *MU_8K)
    L = flatten_html(p)
    i0 = next(i for i, ln in enumerate(L) if "CONSOLIDATED STATEMENTS OF OPERATIONS" in ln)
    filed, accn, form = pd.Timestamp("2026-09-30"), MU_8K[0], "8-K ex99.1"
    q0, q1, f0, f1 = pd.Timestamp("2026-05-29"), pd.Timestamp("2026-09-03"), pd.Timestamp("2025-08-29"), pd.Timestamp("2026-09-03")
    rows = []

    def add(item, label, col_q=0, col_fy=3, start=i0, scale=1e6, nth=0, period="both"):
        i, v = find_row(L, label, start, nth)
        if period in ("both", "Q"):
            rows.append(dict(item=item, start=q0, end=q1, val=v[col_q] * scale, period="Q"))
        if period in ("both", "FY"):
            rows.append(dict(item=item, start=f0, end=f1, val=v[col_fy] * scale, period="FY"))
        return i
    add("revenue", r"Revenue \|")
    add("gross_profit", r"Gross margin \|")
    add("op_income", r"Operating income \|")
    add("net_income", r"Net income \|")
    ii = add("eps_diluted", r"Diluted \|", scale=1.0)
    add("diluted_shares", r"Diluted \|", start=ii + 1, scale=1e6)
    i_bs = next(i for i, ln in enumerate(L) if ln.startswith("| As of"))
    for item, lab in [("cash", r"Cash and equivalents \|"), ("st_investments", r"Short-term investments \|"),
                      ("debt_current", r"Current debt \|"), ("debt_noncurrent", r"Long-term debt \|"),
                      ("equity", r"Total equity \|")]:
        _, v = find_row(L, lab, i_bs)
        rows.append(dict(item=item, start=pd.NaT, end=q1, val=v[0] * 1e6, period="I"))
    i_cf = next(i for i, ln in enumerate(L) if "CONSOLIDATED STATEMENTS OF CASH FLOWS" in ln)
    _, v = find_row(L, r"Depreciation expense and amortization of intangible assets \|", i_cf)
    rows.append(dict(item="da", start=f0, end=f1, val=v[0] * 1e6, period="FY"))
    i_nf = next(i for i, ln in enumerate(L) if ln.startswith("| GAAP net cash provided by operating activities"))
    add("ocf", r"GAAP net cash provided by operating activities \|", col_q=0, col_fy=3, start=i_nf)
    add("capex", r"Expenditures for property, plant, and equipment \|", col_q=0, col_fy=3, start=i_nf)
    df = pd.DataFrame(rows)
    df.loc[df["item"] == "capex", "val"] = -df.loc[df["item"] == "capex", "val"]   # 现金流出记为正的资本开支
    df["filed"], df["form"], df["accn"] = filed, form, accn
    df["source"] = f"SEC 8-K 附件 99.1（filings/MU_{MU_8K[0]}_{MU_8K[1]}）"
    return df


def cbrs_prospectus() -> pd.DataFrame:
    """CBRS 上市前季度（2024Q1–2025Q4）与 FY2025 现金流：companyfacts 不含 424B4，取招股书原文。"""
    p = fetch_sec_doc("CBRS", *CBRS_424B4)
    L = flatten_html(p)
    i0 = next(i for i, ln in enumerate(L) if ln.startswith("| March 31,2024 | June 30,2024"))
    ends = pd.to_datetime(["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
                           "2025-09-30", "2025-12-31"])
    rows = []
    for item, lab in [("revenue", r"Total revenue \.+ \|"), ("cost_of_revenue", r"Total cost of revenue \.+ \|"),
                      ("gross_profit", r"Gross profit \.+ \|"), ("op_income", r"Loss from operations \.+ \|"),
                      ("net_income", r"Net income \(loss\) \.+ \|")]:
        _, v = find_row(L, lab, i0)
        assert len(v) == 8, (item, v)
        for e, x in zip(ends, v):
            rows.append(dict(item=item, start=(e - pd.offsets.QuarterEnd(1)) + pd.Timedelta(days=1), end=e, val=x * 1e3,
                             period="Q"))
    i_cf = next(i for i, ln in enumerate(L) if "CONSOLIDATED STATEMENTS OF CASH FLOWS" in ln.upper() and i > i0)
    f0, f1 = pd.Timestamp("2025-01-01"), pd.Timestamp("2025-12-31")
    for item, lab, sign in [("da", r"Depreciation and amortization \.+ \|", 1),
                            ("ocf", r"Net cash flows provided by \(used in\) operating activities \.+ \|", 1),
                            ("capex", r"Purchases of property and equipment \.+ \|", -1)]:
        _, v = find_row(L, lab, i_cf)
        rows.append(dict(item=item, start=f0, end=f1, val=sign * v[0] * 1e3, period="FY"))
    for item, lab in [("revenue", r"Total revenue \.+ \|"), ("gross_profit", r"Gross profit \.+ \|"),
                      ("op_income", r"Loss from operations \.+ \|"), ("net_income", r"Net income \(loss\) \.+ \|")]:
        _, v = find_row(L, lab, 0)
        rows.append(dict(item=item, start=f0, end=f1, val=v[0] * 1e3, period="FY"))
    df = pd.DataFrame(rows)
    df["filed"], df["form"], df["accn"] = pd.Timestamp("2026-05-14"), "424B4", CBRS_424B4[0]
    df["source"] = f"SEC 424B4 招股书（filings/CBRS_{CBRS_424B4[0]}_{CBRS_424B4[1]}）"
    return df


def nbis_other_session() -> tuple[pd.DataFrame, pd.DataFrame]:
    """NBIS 2024Q3–2026Q2：另一会话由 6-K 新闻稿逐行解析的季度数（百万美元，持续经营口径，只读复用）。

    时点：数值来自 flow_source 那份新闻稿（2024Q3–2025Q2 为次年同季新闻稿里的重述值），
    所以 filed 取该新闻稿日期（保守）；首次公布日另记在 form 列。
    """
    q = pd.read_csv(NBIS_OTHER, parse_dates=["period_end", "filed"])
    flows, stocks = [], []
    src = f"{NBIS_OTHER.relative_to(ROOT)}（另一会话历史表＋本期官方6-K补充；百万美元）"
    for r in q.itertuples(index=False):
        sd = pd.Timestamp(re.search(r"6k_(\d{4}-\d{2}-\d{2})", r.flow_source).group(1))
        e = r.period_end
        st = (e - pd.offsets.QuarterEnd(1)) + pd.Timedelta(days=1)
        form = f"6-K（首次公布 {r.filed.date()}）"
        for item, col, sign in [("revenue", "revenue", 1), ("cost_of_revenue", "cost_of_revenue", 1), ("da", "da", 1),
                                ("op_income", "op_income", 1), ("net_income", "ni_cont", 1), ("ocf", "ocf_cont", 1),
                                ("capex", "capex", -1)]:
            v = getattr(r, col)
            if pd.notna(v):
                flows.append(dict(item=item, start=st, end=e, val=sign * float(v) * 1e6, filed=sd, form=form,
                                  accn=r.flow_source, source=src))
        if pd.notna(r.revenue) and pd.notna(r.cost_of_revenue):
            flows.append(dict(item="gross_profit", start=st, end=e, val=(r.revenue - r.cost_of_revenue) * 1e6, filed=sd,
                              form=form, accn=r.flow_source, source=src + "；营收 − 营业成本（成本不含折旧摊销）"))
        bs_filed = r.filed   # 资产负债表取当季新闻稿期末列
        for item, col in [("cash", "cash"), ("debt_current", "debt_current"), ("debt_noncurrent", "debt_noncurrent"),
                          ("equity", "equity")]:
            v = getattr(r, col)
            if pd.notna(v):
                stocks.append(dict(item=item, end=e, val=float(v) * 1e6, filed=bs_filed, form="6-K", accn="",
                                   source=src))
    return pd.DataFrame(flows), pd.DataFrame(stocks)


# --------------------------------------------------------------------------------------------- 补缺：TSM 6-K（台湾 IFRS）
MONTHS_RE = "January|February|March|April|May|June|July|August|September|October|November|December"
TSM_6K_START = pd.Timestamp("2019-07-01")   # 此后各季用 6-K；companyfacts（20-F，IASB 版 IFRS）只用于此前的期间
TSM_NOTES: list[str] = []


def _cells(line: str) -> list[str]:
    """表格行 → 标签之后的单元格（合并“(123 | )”，去掉单独的“$”“)”）。"""
    line = re.sub(r"\(\s*([\d,.]+)\s*\|\s*\)", r"(\1)", line)
    parts = [c.strip() for c in line.split("|")]
    parts = [c for c in parts if c not in ("", "$", ")")]
    return parts[1:]


def _num(c: str):
    c = re.sub(r"\s*[a-z]$", "", c.replace("$", "").replace(",", "").strip())   # 新闻稿 EPS 后的脚注字母
    if c in ("-", "—", "–"):
        return 0.0
    m = re.fullmatch(r"\((-?\d+(?:\.\d+)?)\)|(-?\d+(?:\.\d+)?)", c)
    if not m:
        return None
    return -float(m.group(1)) if m.group(1) else float(m.group(2))


def _amounts(line: str, pct: bool) -> list[float]:
    """数值单元格；pct=True 表示金额与百分比列交替（台积电资产负债表、损益表），只取金额列。"""
    v = [x for x in (_num(c) for c in _cells(line)) if x is not None]
    return v[0::2] if pct else v


def _row(L: list[str], pat: str, lo: int = 0, hi: int | None = None) -> int | None:
    """lo–hi 之间第一个以 pat 开头、且带数值的表格行（区分大小写，避开同名的标题行）。"""
    for i in range(lo, len(L) if hi is None else hi):
        if re.match(r"^\| ?(?:" + pat + r")(?!\w)", L[i]) and _amounts(L[i], False):
            return i
    return None


def _first_line(L: list[str], pat: str, lo: int = 0) -> int | None:
    return next((i for i in range(lo, len(L)) if re.search(pat, L[i])), None)


def tsm_fs_exhibit(accn: str) -> tuple[str, list[str]]:
    """季度/年度财报 6-K 的合并报表附件（跳过母公司个体报表）。"""
    ix = fetch_sec_index("TSM", accn)
    hs = [(i["name"], int(i.get("size") or 0)) for i in ix["directory"]["item"]
          if i["name"].endswith(".htm") and "index" not in i["name"]]
    for name, size in sorted(hs, key=lambda x: -x[1]):
        if size < 1_000_000 or "standalone" in name.lower():
            continue
        L = flatten_html(fetch_sec_doc("TSM", accn, name))
        if any("CONSOLIDATED BALANCE SHEETS" in x for x in L[:400]):
            return name, L
    raise ValueError(f"TSM {accn}：没有合并报表附件")


def parse_tsm_fs(L: list[str]) -> dict:
    """台积电季度（或年度）合并财报：资产负债表（期末列）、损益（三个月或全年列）、现金流（年初至今）。单位千新台币。"""
    i_bs = _first_line(L, r"CONSOLIDATED BALANCE SHEETS")
    i_is = _first_line(L, r"CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME", i_bs + 1)
    i_cf = _first_line(L, r"CONSOLIDATED STATEMENTS OF CASH FLOWS", i_is)
    i_c = _row(L, r"Cash and cash equivalents", i_bs)
    head = " ".join(L[i_bs:i_c])
    head = head[head.find("CONSOLIDATED BALANCE SHEETS"):]
    m = re.search(rf"({MONTHS_RE}) (\d{{1,2}}), (\d{{4}})", head)
    end = pd.Timestamp(f"{m.group(1)} {m.group(2)}, {m.group(3)}")
    i_tca = _row(L, r"Total current assets", i_bs)
    i_tcl = _row(L, r"Total current liabilities", i_tca)
    first = lambda k: _amounts(L[k], True)[0] if k is not None else 0.0  # noqa: E731
    bs = {"cash": first(i_c)}
    bs["st_investments"] = sum(first(_row(L, p, i_bs, i_tca)) for p in (
        r"Financial assets at fair value through profit or loss", r"Financial assets at fair value through other comprehensive income",
        r"Financial assets at amortized cost", r"Hedging financial assets"))
    bs["debt_current"] = sum(first(_row(L, p, i_tca, i_tcl)) for p in (
        r"Short-term loans", r"Long-term liabilities - current portion", r"Current portion of"))
    bs["debt_noncurrent"] = sum(first(_row(L, p, i_tcl, i_is)) for p in (r"Bonds payable", r"Long-term bank loans"))
    k = _row(L, r"NON ?- ?CONTROLLING INTERESTS|Non-controlling interests", i_tcl, i_is)
    bs["nci"] = first(k) if k is not None else np.nan
    bs["equity"] = first(_row(L, r"Equity attributable to shareholders of the parent", i_tcl, i_is))
    inc = {"revenue": first(_row(L, r"NET REVENUE", i_is)),
           "gross_profit": first(_row(L, r"GROSS PROFIT(?= \|)", i_is)),
           "op_income": first(_row(L, r"INCOME FROM OPERATIONS", i_is)),
           "net_income": first(_row(L, r"Shareholders of the parent", i_is))}
    eps = _amounts(L[_row(L, r"Diluted earnings per share", i_is)], False)[0]
    k = _first_line(L, r"used in the computation of diluted EPS")
    dil = _amounts(L[k], False)[0] * 1000 if k is not None and _amounts(L[k], False) else np.nan
    k = _first_line(L, r"used in the computation of basic EPS")
    bas = _amounts(L[k], False)[0] * 1000 if k is not None and _amounts(L[k], False) else np.nan
    i_inv = _first_line(L, r"INVESTING ACTIVITIES", i_cf)
    one = lambda k: _amounts(L[k], False)[0] if k is not None else 0.0  # noqa: E731
    cf = {"ocf": one(_row(L, r"Net cash generated by operating activities", i_cf)),
          "da": one(_row(L, r"Depreciation expense", i_cf)) + one(_row(L, r"Amortization expense", i_cf)),
          "capex": -one(_row(L, r"Property, plant and equipment", i_inv))}
    return {"end": end, "bs": {k: v * 1000 for k, v in bs.items()}, "is": {k: v * 1000 for k, v in inc.items()},
            "eps": eps, "diluted_shares": dil, "basic_shares": bas, "cf": {k: v * 1000 for k, v in cf.items()}}


def parse_tsm_pr(accn: str) -> dict | None:
    """业绩新闻稿（附件 99.1）：本季营收、毛利、营业利润、归母净利润（百万新台币）与稀释 EPS。"""
    ix = fetch_sec_index("TSM", accn)
    hs = [(i["name"], int(i.get("size") or 0)) for i in ix["directory"]["item"]
          if i["name"].endswith(".htm") and "index" not in i["name"] and int(i.get("size") or 0) < 400_000]
    for name, _ in sorted(hs, key=lambda x: x[1]):
        L = flatten_html(fetch_sec_doc("TSM", accn, name))
        m = re.search(rf"quarter ended ({MONTHS_RE}) (\d{{1,2}}), ?(\d{{4}})", " ".join(L))
        if not m or _row(L, r"Net sales|Net revenue") is None:
            continue
        out = {"end": pd.Timestamp(f"{m.group(1)} {m.group(2)}, {m.group(3)}"), "doc": name}
        for item, p in [("revenue", r"Net sales|Net revenue"), ("gross_profit", r"Gross profit"),
                        ("op_income", r"Income from operations"), ("net_income", r"Net income"), ("eps", r"EPS \(NT\$\)")]:
            j = _row(L, p)
            out[item] = _amounts(L[j], False)[0] if j is not None else np.nan
        return out
    return None


def tsm_6k() -> tuple[pd.DataFrame, pd.DataFrame]:
    """TSM 2019 下半年起的季度数：业绩新闻稿 6-K（首次可见，百万新台币）与季度合并财报 6-K（千新台币，约一个月后）。

    台积电的 6-K 财报按台湾金管会认可的 IFRS 编制，20-F（companyfacts）按 IASB 版 IFRS，两者净利润有差异
    （如 2024 年 1,173.3 与 1,157.5 十亿新台币）。为口径一致，TSM_6K_START 之后的期间只用 6-K；yfinance 的季度数与
    6-K 口径相同，只补 6-K 缺的格。
    """
    TSM_NOTES.clear()
    s = submissions("TSM")
    s6 = s[(s["form"] == "6-K") & (s["filingDate"] >= TSM_6K_START) & (s["filingDate"] <= ASOF)]
    flows, stocks = [], []
    qstart = lambda e: (e - pd.offsets.QuarterEnd(1)) + pd.Timedelta(days=1)  # noqa: E731
    pr = s6[s6["filingDate"].dt.month.isin([1, 4, 7, 10]) & s6["filingDate"].dt.day.between(8, 24) & (s6["size"] >= 500_000)]
    seen = set()
    for r in pr.sort_values("filingDate").itertuples(index=False):
        o = parse_tsm_pr(r.accessionNumber)
        if o is None or o["end"] in seen:
            continue
        seen.add(o["end"])
        src = f"SEC 6-K 业绩新闻稿（filings/TSM_{r.accessionNumber}_{o['doc']}，百万新台币）"
        for item in ("revenue", "gross_profit", "op_income", "net_income"):
            if pd.isna(o[item]):
                continue
            flows.append(dict(item=item, start=qstart(o["end"]), end=o["end"], val=o[item] * 1e6, filed=r.filingDate,
                              form="6-K", accn=r.accessionNumber, source=src))
        if pd.notna(o["eps"]):
            flows.append(dict(item="eps_diluted", start=qstart(o["end"]), end=o["end"], val=o["eps"], filed=r.filingDate,
                              form="6-K", accn=r.accessionNumber, source=src))
    fs = s6[s6["filingDate"].dt.month.isin([2, 3, 5, 8, 11]) & (s6["size"] >= 2_500_000)]
    n_fs, bad = 0, []
    for r in fs.sort_values("filingDate").itertuples(index=False):
        try:
            name, L = tsm_fs_exhibit(r.accessionNumber)
            o = parse_tsm_fs(L)
        except (ValueError, TypeError, IndexError, AttributeError) as e:
            bad.append(f"{r.filingDate.date()} {r.accessionNumber}（{type(e).__name__}）")
            continue
        n_fs += 1
        e = o["end"]
        annual = e.month == 12
        src = f"SEC 6-K 合并财报（filings/TSM_{r.accessionNumber}_{name}，千新台币）"
        ystart = pd.Timestamp(e.year, 1, 1)
        is_start = ystart if annual else qstart(e)
        for item, v in o["is"].items():
            flows.append(dict(item=item, start=is_start, end=e, val=v, filed=r.filingDate, form="6-K",
                              accn=r.accessionNumber, source=src))
        flows.append(dict(item="eps_diluted", start=is_start, end=e, val=o["eps"], filed=r.filingDate, form="6-K",
                          accn=r.accessionNumber, source=src))
        for it in ("diluted_shares", "basic_shares"):
            if pd.notna(o[it]):
                flows.append(dict(item=it, start=is_start, end=e, val=o[it], filed=r.filingDate, form="6-K",
                                  accn=r.accessionNumber, source=src))
        for item, v in o["cf"].items():   # 现金流量表只有年初至今
            flows.append(dict(item=item, start=ystart, end=e, val=v, filed=r.filingDate, form="6-K",
                              accn=r.accessionNumber, source=src + "；年初至今"))
        for item, v in o["bs"].items():
            if pd.notna(v):
                stocks.append(dict(item=item, end=e, val=v, filed=r.filingDate, form="6-K", accn=r.accessionNumber,
                                   source=src))
    TSM_NOTES.append(f"业绩新闻稿 {len(seen)} 份（季末 {min(seen).date()} 至 {max(seen).date()}），合并财报 {n_fs} 份"
                     + (f"；未能解析的财报 6-K：{'、'.join(bad)}" if bad else ""))
    return pd.DataFrame(flows), pd.DataFrame(stocks)


# --------------------------------------------------------------------------------------------- 补缺：HBM 6-K（季度财报附件）
HBM_6K_START = pd.Timestamp("2019-01-01")
HBM_NOTES: list[str] = []


def hbm_fs_exhibit(accn: str) -> tuple[str | None, list[str] | None]:
    """Hudbay 业绩 6-K 中的财务报表附件（季度为简明合并中期报表，二月为经审计的年度报表；跳过 MD&A）。"""
    ix = fetch_sec_index("HBM", accn)
    hs = [(i["name"], int(i.get("size") or 0)) for i in ix["directory"]["item"]
          if i["name"].endswith(".htm") and "index" not in i["name"] and int(i.get("size") or 0) > 300_000]
    for name, _ in sorted(hs):
        L = flatten_html(fetch_sec_doc("HBM", accn, name))
        h = L[0][:600]
        if re.search(r"Financial Statements\s*\(In US dollars\)", h, re.I):
            return name, L
    return None, None


def _vals_note(line: str, n: int) -> list[float]:
    """Hudbay 表格行的数值；比期望列数多一个时，第一个是附注编号，去掉。"""
    v = [x for x in (_num(c) for c in _cells(line)) if x is not None]
    return v[1:] if len(v) == n + 1 else v


def _hrow(L: list[str], pat: str, lo: int, hi: int | None, n: int, pred=None) -> list[float] | None:
    for i in range(lo, len(L) if hi is None else hi):
        if re.match(r"^\| ?(?:" + pat + r")(?!\w)", L[i]):
            v = _vals_note(L[i], n)
            if len(v) >= min(n, 2) and (pred is None or pred(v)):
                return v
    return None


def parse_hbm_fs(L: list[str]) -> dict:
    """Hudbay 合并财报：资产负债表（期末列）、损益与现金流（三个月或全年列在前）。2025 年起百万美元，此前千美元。"""
    txt = " ".join(L[:60])
    m = re.search(rf"(three months|three and six months|three and nine months|[Yy]ears) ended,? ({MONTHS_RE}) (\d{{1,2}}), (\d{{4}})",
                  txt)
    end = pd.Timestamp(f"{m.group(2)} {m.group(3)}, {m.group(4)}")
    annual = m.group(1).lower() == "years"
    ncol = 2 if (annual or m.group(1) == "three months") else 4
    scale = 1e6 if re.search(r"in millions of US dollars", " ".join(L[:400])) else 1e3
    i_bs = _row(L, r"Cash and cash equivalents|Cash(?= \|)")
    i_is = _row(L, r"Revenue", i_bs + 1)
    i_cf = _first_line(L, r"(?i)not affecting cash", i_bs)   # 现金流量表在损益表之前或之后都有（2020Q1 在前）
    i_eps = _first_line(L, r"(?i)per share", i_is)
    i_w = _first_line(L, r"(?i)Weighted average number", i_is)
    bs = {}
    for item, pat in [("cash", r"Cash and cash equivalents|Cash(?= \|)"), ("st_investments", r"Short-term investments"),
                      ("debt_current", r"Current portion of long-term debt"), ("debt_noncurrent", r"Long-term debt"),
                      ("nci", r"Non-controlling interests?"),
                      ("equity", r"Equity attributable to owners of the Company|Total equity")]:
        v = _hrow(L, pat, i_bs, i_is, 2)
        bs[item] = v[0] * scale if v else (0.0 if item in ("st_investments", "debt_current", "nci") else np.nan)
    inc = {}
    for item, pat in [("revenue", r"Revenue"),
                      ("gross_profit", r"Gross profit \(loss\)|Gross \(loss\) profit|Gross profit|Gross loss"),
                      ("op_income", r"Results from operating activities"),
                      ("net_income", r"Owners of the Company")]:
        inc[item] = _hrow(L, pat, i_is, i_eps, ncol)
    if inc["net_income"] is None:   # 没有少数股东权益的年份：损益表只有一行本期损益
        inc["net_income"] = _hrow(L, r"(?:Net )?(?:\(?[Ll]oss\)?|[Pp]rofit|[Ii]ncome|[Ee]arnings)[^|]{0,30}for the (?:period|year)",
                                  i_is, i_eps, ncol)
    v = _hrow(L, r"Basic and [Dd]iluted|Diluted", i_eps, i_w, ncol, pred=lambda v: abs(v[0]) < 100)
    eps = v[0] if v else np.nan
    v = _hrow(L, r"Diluted|Basic and [Dd]iluted", i_w, i_w + 6, ncol, pred=lambda v: v[0] > 1e6) if i_w is not None else None
    dil = v[0] if v else np.nan
    v = _hrow(L, r"Basic(?: and [Dd]iluted)?", i_w, i_w + 6, ncol, pred=lambda v: v[0] > 1e6) if i_w is not None else None
    bas = v[0] if v else np.nan
    cf = {"da": _hrow(L, r"Depreciation and amortization", i_cf, i_cf + 80, ncol)}
    v = _hrow(L, r"Acquisition of property, plant and equipment|Additions to property, plant and equipment", i_cf, i_cf + 80, ncol)
    cf["capex"] = [-x for x in v] if v else None
    cf["ocf"] = None
    j = _row(L, r"Change in non-cash working capital", i_cf)
    for t in range(j + 1, j + 4) if j is not None else []:
        if re.match(r"^\| ?[\d($\-]", L[t]):   # 经营活动现金流合计行没有标签
            vv = [x for x in (_num(c) for c in _cells("| x " + L[t])) if x is not None]
            if len(vv) >= ncol:
                cf["ocf"] = vv
                break
    # 每项 (本期, 年初至今)：三个月列在前；四列表（二、三季度）的第三列为年初至今；一季度与年报二者相同
    pick = lambda v: (np.nan, np.nan) if not v else (v[0] * scale, (v[2] if ncol == 4 and len(v) >= 3 else v[0]) * scale)  # noqa: E731
    return {"end": end, "annual": annual, "ncol": ncol, "scale": scale, "bs": bs,
            "is": {k: pick(v) for k, v in inc.items()}, "eps": eps, "diluted_shares": dil, "basic_shares": bas,
            "cf": {k: pick(v) for k, v in cf.items()}}


def hbm_6k() -> tuple[pd.DataFrame, pd.DataFrame]:
    """HBM 2019 年起各季：业绩 6-K 所附财务报表（季度为三个月列，二月的年度报表为全年列）。filed = 6-K 申报日。

    与 40-F（companyfacts ifrs-full）同为 IASB 版 IFRS、美元，不需要换口径；年度数在二月的 6-K 已可见，早于 40-F。
    """
    HBM_NOTES.clear()
    s = submissions("HBM")
    s = s[(s["form"] == "6-K") & (s["filingDate"] >= HBM_6K_START) & (s["filingDate"] <= ASOF) & (s["size"] > 1_000_000)]
    flows, stocks, ok, bad = [], [], [], []
    qstart = lambda e: (e - pd.offsets.QuarterEnd(1)) + pd.Timedelta(days=1)  # noqa: E731
    for r in s.sort_values("filingDate").itertuples(index=False):
        name, L = hbm_fs_exhibit(r.accessionNumber)
        if L is None:
            continue
        try:
            o = parse_hbm_fs(L)
        except (ValueError, TypeError, IndexError, AttributeError) as e:
            bad.append(f"{r.filingDate.date()} {r.accessionNumber}（{type(e).__name__}）")
            continue
        e = o["end"]
        if any(x["end"] == e for x in ok):
            continue
        ok.append({"end": e})
        st = pd.Timestamp(e.year, 1, 1) if o["annual"] else qstart(e)
        src = f"SEC 6-K 财务报表附件（filings/HBM_{r.accessionNumber}_{name}，{'百万' if o['scale'] == 1e6 else '千'}美元）"
        rec = dict(start=st, end=e, filed=r.filingDate, form="6-K", accn=r.accessionNumber, source=src)
        ytd = dict(rec, start=pd.Timestamp(e.year, 1, 1), source=src + "；年初至今")
        for item, (v, vy) in list(o["is"].items()) + list(o["cf"].items()):
            if pd.notna(v):
                flows.append(dict(item=item, val=v, **rec))
            if o["ncol"] == 4 and pd.notna(vy):   # 二、三季度的年初至今列：供 全年 − 九个月 推出第四季
                flows.append(dict(item=item, val=vy, **ytd))
        if pd.notna(o["eps"]):
            flows.append(dict(item="eps_diluted", val=o["eps"], **rec))
        for it in ("diluted_shares", "basic_shares"):
            if pd.notna(o[it]):
                flows.append(dict(item=it, val=o[it], **rec))
        for item, v in o["bs"].items():
            if pd.notna(v):
                stocks.append(dict(item=item, end=e, val=v, filed=r.filingDate, form="6-K", accn=r.accessionNumber,
                                   source=src))
    ends = [x["end"] for x in ok]
    HBM_NOTES.append(f"财务报表 6-K {len(ok)} 份（期末 {min(ends).date()} 至 {max(ends).date()}）"
                     + (f"；未能解析：{'、'.join(bad)}" if bad else ""))
    return pd.DataFrame(flows), pd.DataFrame(stocks)


def earnings_after(t: str, end: pd.Timestamp) -> pd.Timestamp | None:
    paths = [p for p in (REFRESH_EARN, EARN) if p.exists()]
    for p in paths:
        e = pd.read_csv(p, parse_dates=["date"])
        e = e[(e["ticker"] == t) & (e["date"] > end) & (e["date"] <= end + pd.Timedelta(days=80))]
        if not e.empty:
            return e["date"].min()
    return None


YF_MAP_IS = {"Total Revenue": "revenue", "Cost Of Revenue": "cost_of_revenue", "Gross Profit": "gross_profit",
             "Operating Income": "op_income", "Net Income Common Stockholders": "net_income",
             "Diluted Average Shares": "diluted_shares", "Diluted EPS": "eps_diluted"}
YF_MAP_CF = {"Operating Cash Flow": "ocf", "Capital Expenditure": "capex", "Depreciation And Amortization": "da"}
YF_MAP_BS = {"Cash And Cash Equivalents": "cash", "Other Short Term Investments": "st_investments",
             "Long Term Debt": "debt_noncurrent", "Current Debt": "debt_current", "Minority Interest": "nci",
             "Stockholders Equity": "equity", "Ordinary Shares Number": "shares_outstanding_bs"}


def yf_quarterly(t: str, d: Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """yfinance 季度三表 → 补缺格式。filed = 期末后第一个财报日（data/cc14 财报日表）；找不到则期末 + 60 天并注明。"""
    d = d or yf_dir()
    man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    flows, stocks = [], []
    for kind, mp in [("quarterly_income_stmt", YF_MAP_IS), ("quarterly_cashflow", YF_MAP_CF),
                     ("quarterly_balance_sheet", YF_MAP_BS)]:
        fp = d / f"{t}_{kind}.csv"
        if not fp.exists():
            continue
        df = pd.read_csv(fp, index_col=0)
        fetched = man["files"].get(f"{t}_{kind}", {}).get("fetched_at_utc", "")
        for lab, item in mp.items():
            if lab not in df.index:
                continue
            for col, v in df.loc[lab].items():
                if pd.isna(v):
                    continue
                e = pd.Timestamp(col)
                ed = earnings_after(t, e)
                filed = ed if ed is not None else e + pd.Timedelta(days=60)
                src = f"yfinance {kind}（{d.name}/{fp.name}，取回 {fetched}）；filed=" + (
                    "期末后首个财报日" if ed is not None else "期末+60 天（无财报日）")
                if item == "capex":
                    v = -v
                rec = dict(item=item, end=e, val=float(v), filed=filed, form="yfinance", accn="", source=src)
                if kind == "quarterly_balance_sheet":
                    stocks.append(rec)
                else:
                    rec["start"] = (e - pd.offsets.QuarterEnd(1)) + pd.Timedelta(days=1) if e.is_quarter_end else \
                        e - pd.Timedelta(days=90)
                    flows.append(rec)
    return pd.DataFrame(flows), pd.DataFrame(stocks)


def assemble_long(t: str) -> pd.DataFrame:
    xf, xs = [], []
    if t in ("AMAT", "CRWV", "NVDA"):
        from cc14.sell import release_inputs
        if t in ("AMAT", "NVDA"):
            parser = release_inputs.amat if t == "AMAT" else release_inputs.nvda
            rf, rs = parser(sys.modules[__name__])
            xf.append(rf)
            xs.append(rs)
        else:
            xs.append(release_inputs.crwv_debt(sys.modules[__name__]))
    if t == "MU":
        m = mu_press_release()
        xf.append(m[m["period"] != "I"])
        xs.append(m[m["period"] == "I"])
    if t == "CBRS":
        xf.append(cbrs_prospectus())
    if t == "NBIS":
        f, s = nbis_other_session()
        xf.append(f)
        xs.append(s)
    if t in ("HBM", "TSM"):
        f6, s6 = tsm_6k() if t == "TSM" else hbm_6k()
        f, s = yf_quarterly(t)
        # yfinance 的 TSM 稀释股数与 EPS 为 ADS 当量，与普通股口径不同，不用；其余只补 6-K 没有的（项目, 期末）
        if t == "TSM":
            f = f[~f["item"].isin(["diluted_shares", "eps_diluted"])]
        have_f = set(zip(f6["item"], f6["end"]))
        have_s = set(zip(s6["item"], s6["end"]))
        f = f[[(i, e) not in have_f for i, e in zip(f["item"], f["end"])]]
        s = s[[(i, e) not in have_s for i, e in zip(s["item"], s["end"])]]
        xf += [f6, f]
        xs += [s6, s]
    ef = pd.concat(xf, ignore_index=True) if xf else None
    es = pd.concat(xs, ignore_index=True) if xs else None
    return build_long(t, ef, es, cf_cut=TSM_6K_START if t == "TSM" else None)


# --------------------------------------------------------------------------------------------- 时点取数
def _latest_versions(g: pd.DataFrame, at: pd.Timestamp, keys: list[str]) -> pd.DataFrame:
    g = g[g["filed"] <= at]
    if g.empty:
        return g
    return g.sort_values("filed").drop_duplicates(keys, keep="last").sort_values("end")


def ttm_asof(long: pd.DataFrame, t: str, item: str, at, max_stale_days: int = 200, end_cap=None,
             min_filed=None) -> dict:
    """at 时点可见的 TTM（只用 filed ≤ at 的版本）。

    方法依次：sum4q（最近四个连续季度相加）→ ltm（最近全年 + 本年至今 − 上年同期）→ fy（最近全年，可能滞后）。
    返回 {val, end, method, filed, stale_days}；没有数据时 val = NaN。
    """
    at = pd.Timestamp(at)
    g = long[(long["ticker"] == t) & (long["item"] == item)]
    if end_cap is not None:      # 只用期末不晚于 end_cap 的期间（取过去某时点结束的 TTM）
        g = g[g["end"] <= pd.Timestamp(end_cap)]
    if min_filed is not None:    # 只用某日之后申报的版本（结构断点后的新口径）
        g = g[g["filed"] >= pd.Timestamp(min_filed)]
    q = _latest_versions(g[g["period"] == "Q"], at, ["start", "end"])
    fy = _latest_versions(g[g["period"] == "FY"], at, ["start", "end"])
    ytd = _latest_versions(g[g["period"].isin(["YTD", "Q"])], at, ["start", "end"])
    res = {"val": np.nan, "end": None, "method": "无", "filed": None, "stale_days": None}
    if not q.empty:
        q = q.drop_duplicates("end", keep="last")
        last4 = q.iloc[-4:]
        if len(last4) == 4:
            gaps = (last4["start"].values[1:] - last4["end"].values[:-1]) / np.timedelta64(1, "D")
            span = (last4["end"].iloc[-1] - last4["start"].iloc[0]).days + 1
            if np.all(np.abs(gaps - 1) <= 7) and 350 <= span <= 380:
                res = {"val": float(last4["val"].sum()), "end": last4["end"].iloc[-1], "method": "sum4q",
                       "filed": last4["filed"].max()}
    if not fy.empty:
        f = fy.iloc[-1]
        cand = None
        if res["end"] is None or f["end"] > res["end"]:
            cand = {"val": float(f["val"]), "end": f["end"], "method": "fy", "filed": f["filed"]}
        # LTM：同一财年起点（FY 末 + 1 天）的最新累计期间，减去上年同期
        cur = ytd[(ytd["start"] - f["end"]).dt.days.between(1, 7)]
        if not cur.empty:
            c = cur.iloc[-1]
            prior = ytd[(ytd["start"] == f["start"]) &
                        ((ytd["end"] - (c["end"] - pd.DateOffset(years=1))).dt.days.abs() <= 7)]
            if not prior.empty and (res["end"] is None or c["end"] > res["end"]):
                pv = prior.iloc[-1]
                cand = {"val": float(f["val"] + c["val"] - pv["val"]), "end": c["end"], "method": "ltm",
                        "filed": max(f["filed"], c["filed"], pv["filed"])}
        if cand is not None:
            res = cand
    if res["end"] is not None:
        res["stale_days"] = int(((pd.Timestamp(end_cap) if end_cap is not None else at) - res["end"]).days)
        if res["stale_days"] > max_stale_days and res["method"] != "fy":
            res["method"] += "（过旧）"
    return res


def instant_asof(long: pd.DataFrame, t: str, item: str, at, end=None) -> dict:
    at = pd.Timestamp(at)
    g = long[(long["ticker"] == t) & (long["item"] == item) & (long["period"] == "I")]
    if end is not None:
        g = g[g["end"] == pd.Timestamp(end)]
    g = _latest_versions(g, at, ["end"])
    if g.empty:
        return {"val": np.nan, "end": None, "filed": None, "source": ""}
    r = g.iloc[-1]
    return {"val": float(r["val"]), "end": r["end"], "filed": r["filed"], "source": r["source"], "tag": r["tag"]}


DEBT_ITEMS = ("debt_noncurrent", "debt_current", "debt_lt_total", "debt_combined", "st_borrowings", "commercial_paper")
NO_DEBT_TAG = "无可见债务标签"
NEVER_DEBT_TAG = "发行人在任何申报中都没有债务标签（记 0）"


def debt_asof(long: pd.DataFrame, t: str, at, end, late_until=None) -> dict:
    """总债务（不含经营租赁），同一期末日的几种拆分：

    c1 = 非流动 + 流动（流动用 DebtCurrent 时已含短期借款与商业票据，否则另加）；
    c2 = LongTermDebt（含一年内到期）+ 短期借款 + 商业票据；c3 = 长短期合计标签。
    短期借款、商业票据与流动债务数值相同（相差 ≤ 0.5%）时视为同一笔重复打标签，不另加（如 LITE、BE 把同一笔
    流动可转债同时标为 LongTermDebtCurrent 与 ShortTermBorrowings）。取 c0–c2 的最大者以免漏项；有 c3 时以 c3 封顶。
    at 时点该期末没有任何可见的债务标签时：发行人在全部申报（至 10-02）中从未打过债务标签的记 0；否则记 NaN
    （method = 无可见债务标签），不把未知当作零。显式申报为 0 的标签照常计入（结果为 0）。
    late_until 给定时，另找该期末在 at 之后、late_until 之前首次可见的债务（同一规则计算），
    记入 late_val、late_filed、late_method，供使用者自行选择是否采用。
    返回 {val, method, comps[, late_val, late_filed, late_method]}。
    """
    v = {k: instant_asof(long, t, k, at, end)["val"] for k in DEBT_ITEMS}
    cur_tag = instant_asof(long, t, "debt_current", at, end).get("tag", "")
    z = lambda x: 0.0 if pd.isna(x) else x  # noqa: E731
    same = lambda x, y: pd.notna(x) and pd.notna(y) and abs(x - y) <= 0.005 * max(abs(x), abs(y), 1.0)  # noqa: E731
    extra, dup = 0.0, []
    for k in ("st_borrowings", "commercial_paper"):
        if same(v[k], v["debt_current"]) and v[k] > 0:
            dup.append(k)
        else:
            extra += z(v[k])
    comps = {}
    if pd.notna(v["debt_noncurrent"]) or pd.notna(v["debt_current"]):
        comps["c1"] = z(v["debt_noncurrent"]) + z(v["debt_current"]) + (0.0 if cur_tag == "DebtCurrent" else extra)
    if pd.notna(v["debt_lt_total"]):
        comps["c2"] = v["debt_lt_total"] + extra
    if not comps and extra > 0:
        comps["c0"] = extra
    if pd.notna(v["debt_combined"]):
        comps["c3"] = v["debt_combined"]
    if not comps:
        g = long[(long["ticker"] == t) & (long["item"].isin(DEBT_ITEMS)) & (long["period"] == "I")]
        if g.empty:
            return {"val": 0.0, "method": NEVER_DEBT_TAG, "comps": {}}
        res = {"val": np.nan, "method": NO_DEBT_TAG, "comps": {}}
        if late_until is not None:
            at_, lu = pd.Timestamp(at), pd.Timestamp(late_until)
            later = g[(g["end"] == pd.Timestamp(end)) & (g["filed"] > at_) & (g["filed"] <= lu)]
            for f in sorted(set(later["filed"])):
                r2 = debt_asof(long, t, f, end)
                if pd.notna(r2["val"]):
                    res.update(late_val=r2["val"], late_filed=pd.Timestamp(f), late_method=r2["method"])
                    break
        return res
    sub = {k: x for k, x in comps.items() if k != "c3"}
    if sub:
        k = max(sub, key=sub.get)
        val, method = sub[k], k
        if "c3" in comps and val > comps["c3"]:
            val, method = comps["c3"], f"c3（{k} 高于合计标签，以 c3 封顶）"
    else:
        val, method = comps["c3"], "c3"
    if dup:
        method += "；" + "、".join(dup) + " 与流动债务相同，未重复相加"
    return {"val": val, "method": method, "comps": comps}


def fill_da(long: pd.DataFrame) -> pd.DataFrame:
    """同期间、同可见时点对账：DA 标签与折旧＋无形摊销取较大者；缺项再补。"""
    long = long.copy()
    # 有些公司把只含折旧的金额也贴为 DA；仅在拆项已同时可见时修复，不能借用后续公布数据。
    parts = long[long["item"].isin(["depreciation", "amortization_intangibles"])]
    groups = {k: g for k, g in parts.groupby(["ticker", "period", "start", "end"])}
    for r in long[long["item"] == "da"].itertuples():
        g = groups.get((r.ticker, r.period, r.start, r.end))
        if g is None:
            continue
        visible = g[g.filed <= r.filed].sort_values("filed").drop_duplicates("item", keep="last").set_index("item")
        if not {"depreciation", "amortization_intangibles"}.issubset(visible.index):
            continue
        alt = float(visible.loc["depreciation", "val"] + visible.loc["amortization_intangibles", "val"])
        if alt > r.val * 1.005:
            long.loc[r.Index, "val"] = alt
            long.loc[r.Index, "tag"] = "Depreciation+AmortizationOfIntangibleAssets"
            long.loc[r.Index, "derived"] = f"同期间拆项之和高于原DA标签；原值 {r.val:g}（原始申报保留）"
    out = [long]
    for (t, per), g in long[long["item"].isin(["da", "depreciation", "amortization_intangibles"])].groupby(
            ["ticker", "period"]):
        if per == "I":
            continue
        first = g.sort_values("filed").drop_duplicates(["item", "start", "end"], keep="first")
        have = set(zip(first[first["item"] == "da"]["start"], first[first["item"] == "da"]["end"]))
        dep = first[first["item"] == "depreciation"]
        am = first[first["item"] == "amortization_intangibles"].set_index(["start", "end"])
        add = []
        for r in dep.itertuples(index=False):
            if (r.start, r.end) in have:
                continue
            a = am["val"].get((r.start, r.end)) if (r.start, r.end) in am.index else None
            a = float(a.iloc[0]) if isinstance(a, pd.Series) else a
            add.append(dict(ticker=t, item="da", period=per, start=r.start, end=r.end,
                            val=r.val + (a if a is not None else 0.0), currency=r.currency, filed=r.filed, form=r.form,
                            accn=r.accn, tag="Depreciation" + ("+AmortizationOfIntangibleAssets" if a is not None else ""),
                            source=r.source, derived=("折旧 + 无形资产摊销" if a is not None else "仅折旧（无摊销标签）")
                            + (f"；{r.derived}" if r.derived else ""), vintage=r.vintage))
        if add:
            out.append(pd.DataFrame(add))
    return pd.concat(out, ignore_index=True)


def fill_gp(long: pd.DataFrame) -> pd.DataFrame:
    """gross_profit 缺失的期间用 营收 − 营业成本（同一期间、同一时点可见的版本）补上。"""
    out = [long]
    sub = long[long["item"].isin(["revenue", "cost_of_revenue", "gross_profit"]) & (long["period"] != "I")]
    for (t, per), g in sub.groupby(["ticker", "period"]):
        first = g.sort_values("filed").drop_duplicates(["item", "start", "end"], keep="first")
        have = set(zip(first[first["item"] == "gross_profit"]["start"], first[first["item"] == "gross_profit"]["end"]))
        cost = first[first["item"] == "cost_of_revenue"].set_index(["start", "end"])
        add = []
        for r in first[first["item"] == "revenue"].itertuples(index=False):
            if (r.start, r.end) in have or (r.start, r.end) not in cost.index:
                continue
            c = cost.loc[(r.start, r.end)]
            c = c.iloc[0] if isinstance(c, pd.DataFrame) else c
            add.append(dict(ticker=t, item="gross_profit", period=per, start=r.start, end=r.end, val=r.val - c["val"],
                            currency=r.currency, filed=max(r.filed, c["filed"]), form=r.form, accn=r.accn,
                            tag=f"{r.tag}−{c['tag']}", source=r.source, derived="营收 − 营业成本", vintage="first"))
        if add:
            out.append(pd.DataFrame(add))
    return pd.concat(out, ignore_index=True)


# --------------------------------------------------------------------------------------------- 股数核查与第四季补齐
SCALE_NOTES: dict[str, list[str]] = {}   # 股数、EPS 单位更正的记录（写进 FUND.md）
Q4_NOTES: dict[str, list[str]] = {}      # 第四季股数补齐的记录


def _first(g: pd.DataFrame) -> pd.DataFrame:
    return g.sort_values("filed").drop_duplicates(["start", "end"], keep="first")


def implied_ratio(ni: float, eps: float, sh: float) -> float:
    """(净利润 ÷ 稀释 EPS) ÷ 申报的稀释股数。EPS 太小（四舍五入误差大）或符号不一致时返回 NaN。"""
    if any(pd.isna(x) for x in (ni, eps, sh)) or sh == 0 or abs(eps) < 0.05 or ni == 0 or np.sign(ni) != np.sign(eps):
        return np.nan
    return (ni / eps) / sh


def fix_share_scale(long: pd.DataFrame) -> pd.DataFrame:
    """稀释股数与稀释 EPS 的单位核查（申报人的 XBRL 漏了 scale 属性时，companyfacts 原样收录错误的数量级）。

    每个 diluted_shares 行算 r = (同期净利润 ÷ 同期稀释 EPS) ÷ 申报股数：
      300 ≤ r ≤ 3000      → 股数以千股申报，×1000；
      1/3000 ≤ r ≤ 1/300  → 且股数与同公司 r≈1 的期间相符（0.5–2 倍）→ EPS 数量级错误，×0.001；
      无法算 r 的行（EPS 太小或缺失）→ 若同公司已有以千股申报的行，且该行与那些行的原值在 0.2–5 倍之内、
                           又远小于（< 1%）同公司 r≈1 的行，也 ×1000。
    basic_shares 同一期间的值与更正前的稀释股数相近（0.5–2 倍）时同样 ×1000。
    """
    SCALE_NOTES.clear()
    out = long.reset_index(drop=True).copy()
    for t in out["ticker"].unique():
        mt = out["ticker"] == t
        ni = _first(out[mt & (out["item"] == "net_income") & (out["period"] != "I")]).set_index(["start", "end"])["val"]
        eps = _first(out[mt & (out["item"] == "eps_diluted")]).set_index(["start", "end"])["val"]
        sh = out[mt & (out["item"] == "diluted_shares")]
        if sh.empty:
            continue
        cls = {}
        for i, r in sh.iterrows():
            k = (r["start"], r["end"])
            q = implied_ratio(ni.get(k, np.nan), eps.get(k, np.nan), r["val"])
            cls[i] = ("thousand" if 300 <= q <= 3000 else "eps" if 1 / 3000 <= q <= 1 / 300
                      else "ok" if 0.5 <= q <= 2 else "none") if pd.notna(q) else "none"
        ok_vals = sh.loc[[i for i, c in cls.items() if c == "ok"], "val"]
        th_vals = sh.loc[[i for i, c in cls.items() if c == "thousand"], "val"]
        for i, c in list(cls.items()):
            v = sh.at[i, "val"]
            if c == "eps":
                near = sh.loc[[j for j, cc in cls.items() if cc == "ok" and
                               abs((sh.at[j, "end"] - sh.at[i, "end"]).days) <= 400], "val"]
                if len(near) and 0.5 <= v / near.median() <= 2:
                    k = (sh.at[i, "start"], sh.at[i, "end"])
                    me = mt & (out["item"] == "eps_diluted") & (out["start"] == k[0]) & (out["end"] == k[1]) & \
                        (out["val"].abs() >= 5)
                    for j in out.index[me]:
                        old = out.at[j, "val"]
                        out.at[j, "val"] = old / 1000
                        out.at[j, "derived"] = (out.at[j, "derived"] + "；" if out.at[j, "derived"] else "") + \
                            "XBRL 的 EPS 数量级错误（净利润 ÷ EPS 与稀释股数差约千倍），×0.001"
                        SCALE_NOTES.setdefault(t, []).append(
                            f"EPS {pd.Timestamp(k[0]).date()}→{pd.Timestamp(k[1]).date()}：{old:g} → {old / 1000:g}")
                continue
            if c == "none" and len(th_vals) and 0.2 <= v / th_vals.median() <= 5 and \
                    (ok_vals.empty or v < 0.01 * ok_vals.median()):
                cls[i] = "thousand_by_peer"
        fixed = [i for i, c in cls.items() if c.startswith("thousand")]
        for i in fixed:
            k = (out.at[i, "start"], out.at[i, "end"])
            raw = out.at[i, "val"]
            out.at[i, "val"] = raw * 1000
            how = "（同期 净利润 ÷ EPS 核实）" if cls[i] == "thousand" else "（同公司其他期间核实）"
            out.at[i, "derived"] = (out.at[i, "derived"] + "；" if out.at[i, "derived"] else "") + \
                "XBRL 以千股申报，×1000" + how
            mb = mt & (out["item"] == "basic_shares") & (out["start"] == k[0]) & (out["end"] == k[1])
            for j in out.index[mb]:
                if 0.5 <= out.at[j, "val"] / raw <= 2:
                    out.at[j, "val"] *= 1000
                    out.at[j, "derived"] = (out.at[j, "derived"] + "；" if out.at[j, "derived"] else "") + \
                        "XBRL 以千股申报，×1000（与同期稀释股数一并更正）"
        if fixed:
            SCALE_NOTES.setdefault(t, []).append(
                f"稀释股数 {len(fixed)} 行以千股申报（{min(out.loc[fixed, 'end']).date()} 至 {max(out.loc[fixed, 'end']).date()}），已 ×1000")
    return out


IMPLIED_NOTES: dict[str, list[str]] = {}  # 由 净利润 ÷ 稀释 EPS 推算股数的记录
IMPLIED_MIN_EPS = 0.50                     # |EPS| 下限：EPS 四舍五入到分，误差 ≤ 0.005 / 0.50 = 1%


def fill_implied_shares(long: pd.DataFrame) -> pd.DataFrame:
    """没有加权稀释股数、但有净利润与稀释 EPS 的期间（单季与全年），补一行 净利润 ÷ 稀释 EPS。

    典型情形：GOOGL 2023Q2 以前只按股类维度申报加权股数（companyfacts 不收维度数据，A/B/C 三类 EPS 相同）；
    TSM 2022 年以前的 6-K 财报只在附注里给股数。条件：|EPS| ≥ IMPLIED_MIN_EPS、净利润与 EPS 同号；
    filed 取两者首次申报日的较晚者；口径与申报当时一致（拆股前的期间是拆股前股数）。
    """
    IMPLIED_NOTES.clear()
    add = []
    for t, g in long.groupby("ticker"):
        have = set(zip(g.loc[g["item"] == "diluted_shares", "start"], g.loc[g["item"] == "diluted_shares", "end"]))
        ni = g[(g["item"] == "net_income") & g["period"].isin(["Q", "FY"])].sort_values("filed") \
            .drop_duplicates(["start", "end"], keep="first").set_index(["start", "end"])
        eps = g[(g["item"] == "eps_diluted") & g["period"].isin(["Q", "FY"])].sort_values("filed") \
            .drop_duplicates(["start", "end"], keep="first")
        n = 0
        for r in eps.itertuples(index=False):
            k = (r.start, r.end)
            if k in have or k not in ni.index or r.end < HIST_START - pd.Timedelta(days=366):
                continue
            x = ni.loc[k]
            if abs(r.val) < IMPLIED_MIN_EPS or x["val"] == 0 or np.sign(x["val"]) != np.sign(r.val):
                continue
            add.append(dict(ticker=t, item="diluted_shares", period=r.period, start=r.start, end=r.end,
                            val=float(x["val"]) / r.val, currency="shares", filed=max(r.filed, x["filed"]), form=r.form,
                            accn=r.accn, tag=f"{x['tag']} ÷ {r.tag}".strip(" ÷"), source=r.source,
                            derived="净利润 ÷ 稀释 EPS（该期没有加权稀释股数）", vintage="first"))
            n += 1
        if n:
            ends = [a["end"] for a in add if a["ticker"] == t]
            IMPLIED_NOTES[t] = [f"{n} 期（{min(ends).date()} 至 {max(ends).date()}）"]
    return pd.concat([long, pd.DataFrame(add)], ignore_index=True) if add else long


def fill_q4_shares(long: pd.DataFrame) -> pd.DataFrame:
    """10-K 只给全年加权股数，第四季没有单季数。按以下顺序补一行 period=Q（derived 注明）：

    1. 推导：(全年加权 × 全年天数 − Σ 前三季加权 × 各季天数) ÷ 第四季天数。加权平均按天数可加，基本股数精确成立；
       稀释股数在全年与各季的稀释判断（亏损季不计稀释）一致时成立。结果与第三季相差不超过 10% 才采用。
    2. 否则（缺季或差超过 10%）：同一份 10-K 的封面流通股数（基本股数，封面日在期末之后），与第三季相差不超过 25% 才采用。
    filed = 10-K 申报日（与该季其余数字同时可见）。
    """
    Q4_NOTES.clear()
    add = []
    for (t, item), g in long[long["item"].isin(["diluted_shares", "basic_shares"])].groupby(["ticker", "item"]):
        fy = _first(g[g["period"] == "FY"])
        q = _first(g[g["period"] == "Q"]).sort_values("end")
        cover = long[(long["ticker"] == t) & (long["item"] == "shares_outstanding_cover")]
        for r in fy.itertuples(index=False):
            if (abs((q["end"] - r.end).dt.days) <= 3).any():
                continue
            qs = q[(q["start"] >= r.start - pd.Timedelta(days=3)) & (q["end"] < r.end - pd.Timedelta(days=60))]
            three = qs.iloc[-3:] if len(qs) >= 3 else qs.iloc[0:0]
            contiguous = len(three) == 3 and abs((three["start"].iloc[0] - r.start).days) <= 3 and \
                all(abs((three["start"].iloc[k + 1] - three["end"].iloc[k]).days - 1) <= 3 for k in range(2))
            q4s = (three["end"].iloc[-1] + pd.Timedelta(days=1)) if contiguous else None
            row = None
            if contiguous:
                d_fy = (r.end - r.start).days + 1
                d_q = ((three["end"] - three["start"]).dt.days + 1).values
                d4 = (r.end - q4s).days + 1
                qv = three["val"].values.astype(float)
                # 拆股：10-K 的全年数已按拆股追溯调整，前三季中拆股前首次申报的仍是旧股数 → 逐季看 全年 ÷ 该季
                # 是否接近整数 k ≥ 2，是则该季 ×k（GOOGL 2022：一季度拆股前、二三季度拆股后）
                kq = [next((kk for kk in (2, 3, 4, 5, 8, 10, 15, 20) if v > 0 and abs(r.val / v / kk - 1) <= 0.05), 1)
                      for v in qv]
                ks = max(kq)
                qv = qv * np.array(kq, dtype=float)
                v4 = (r.val * d_fy - float((qv * d_q).sum())) / d4
                v3 = float(qv[-1])
                if v3 > 0 and 0.9 <= v4 / v3 <= 1.1:
                    row = dict(val=v4, derived=f"推导：全年加权 × {d_fy} 天 − 前三季加权 × 天数，÷ {d4} 天（年报不给第四季）"
                               + (f"；前三季中 {sum(k > 1 for k in kq)} 季按拆股 1 拆 {ks} 调整" if ks > 1 else ""), tag=r.tag, source=r.source,
                               filed=max(r.filed, three["filed"].max()))
            if row is None and item == "diluted_shares":
                cv = cover[cover["accn"] == r.accn]
                ref = float(qs["val"].iloc[-1]) if len(qs) else np.nan
                if len(cv) and pd.notna(ref) and 0.8 <= float(cv["val"].iloc[0]) / ref <= 1.25:
                    if q4s is None:
                        prev = q[q["end"] < r.end]
                        q4s = prev["end"].iloc[-1] + pd.Timedelta(days=1) if len(prev) and \
                            60 <= (r.end - prev["end"].iloc[-1]).days <= 120 else None
                    if q4s is not None:
                        row = dict(val=float(cv["val"].iloc[0]),
                                   derived=f"10-K 封面流通股数（基本，封面日 {pd.Timestamp(cv['end'].iloc[0]).date()}）代替；"
                                           "全年减前三季的推导不可用或与第三季相差超过 10%",
                                   tag="dei:EntityCommonStockSharesOutstanding", source="SEC companyfacts (dei)")
            if row is None or q4s is None:
                if item == "diluted_shares" and r.end >= HIST_START:
                    Q4_NOTES.setdefault(t, []).append(f"{r.end.date()} 未补（缺前三季或封面股数）")
                continue
            row.setdefault("filed", r.filed)
            add.append(dict(ticker=t, item=item, period="Q", start=q4s, end=r.end, currency="shares",
                            form=r.form, accn=r.accn, vintage="first", **row))
    if not add:
        return long
    # 稀释不应低于基本：亏损季按会计规则稀释 = 基本；推导的稀释低于推导的基本（全年与该季盈亏方向不同）时也取基本
    basic = {(x["ticker"], x["end"]): x["val"] for x in add if x["item"] == "basic_shares"}
    ni = long[(long["item"] == "net_income") & (long["period"] == "Q")].sort_values("filed") \
        .drop_duplicates(["ticker", "end"], keep="first").set_index(["ticker", "end"])["val"]
    for x in add:
        if x["item"] != "diluted_shares" or not x["derived"].startswith("推导") or (x["ticker"], x["end"]) not in basic:
            continue
        b = basic[(x["ticker"], x["end"])]
        loss = ni.get((x["ticker"], x["end"]), np.nan) < 0
        if loss or x["val"] < b:
            x["val"] = b
            x["derived"] += "；" + ("该季亏损，稀释 = 基本" if loss else "推导稀释低于推导基本（全年与该季盈亏方向不同），取基本")
    return pd.concat([long, pd.DataFrame(add)], ignore_index=True)


# --------------------------------------------------------------------------------------------- 拆股
_SPLITS: pd.DataFrame | None = None


def stock_splits() -> pd.DataFrame:
    """拆股表：由刷新日线 close_raw ÷ close（close 只做拆股调整）的跳变识别。

    相邻两日该比值之比偏离 1 超过 25% 记为一次调整；接近整数 k ≥ 2（±2%）为 1 拆 k，接近 1/k 为 k 合 1，
    其余（如 WDC 2025-02-24 分拆 SanDisk 的价格调整）不改变股数，is_split = False。ex_date 为按新股本交易的第一天。
    """
    global _SPLITS
    if _SPLITS is not None:
        return _SPLITS
    d = pd.read_csv(REFRESH_PRICES, parse_dates=["date"], usecols=["date", "ticker", "close", "close_raw"])
    d = d[d["ticker"].isin(POOL)].sort_values(["ticker", "date"])
    d["f"] = d["close_raw"] / d["close"]
    d["r"] = d.groupby("ticker")["f"].shift(1) / d["f"]
    x = d[np.log(d["r"]).abs() > np.log(1.25)]
    rows = []
    for r in x.itertuples(index=False):
        k = next((kk for kk in range(2, 51) if abs(r.r / kk - 1) <= 0.02), None)
        kr = next((kk for kk in range(2, 51) if abs(r.r * kk - 1) <= 0.02), None)
        ratio = float(k) if k else (1.0 / kr if kr else float(r.r))
        rows.append(dict(ticker=r.ticker, ex_date=r.date.date(), ratio=ratio, raw_ratio=round(float(r.r), 6),
                         is_split=bool(k or kr),
                         kind=f"1 拆 {k}" if k else (f"{kr} 合 1" if kr else "非拆股的价格调整（不改股数）"),
                         source=f"{REFRESH_PRICES.relative_to(ROOT)}：close_raw ÷ close 的跳变"))
    _SPLITS = pd.DataFrame(rows, columns=["ticker", "ex_date", "ratio", "raw_ratio", "is_split", "kind", "source"])
    return _SPLITS


def split_factor(t: str, filed, asof=ASOF) -> float:
    """申报日 filed 时的股数换算到 asof 股本口径的倍数：Π ratio（filed < ex_date ≤ asof 的拆股）。"""
    sp = stock_splits()
    sp = sp[(sp["ticker"] == t) & sp["is_split"]]
    if sp.empty or pd.isna(filed):
        return 1.0
    ex = pd.to_datetime(sp["ex_date"])
    m = (ex > pd.Timestamp(filed)) & (ex <= pd.Timestamp(asof))
    return float(np.prod(sp.loc[m.values, "ratio"])) if m.any() else 1.0


# --------------------------------------------------------------------------------------------- 季度宽表
Q_ITEMS = ["revenue", "cost_of_revenue", "gross_profit", "op_income", "net_income", "da", "ocf", "capex",
           "diluted_shares", "basic_shares", "eps_diluted"]


def share_basis(x) -> str:
    """季度宽表 diluted_shares 的口径说明（由长表行的 derived、source 推出）。"""
    if x is None:
        return "无"
    d, src = str(x["derived"] or ""), str(x["source"] or "")
    if "×1000" in d:
        return "季度加权稀释（XBRL 以千股申报，已 ×1000）"
    if d.startswith("推导：全年"):
        return "第四季推导（全年加权 − 前三季加权，按天数）"
    if d.startswith("10-K 封面"):
        return "10-K 封面流通股数（基本，期后封面日）"
    if d.startswith("净利润 ÷ 稀释 EPS"):
        return "净利润 ÷ 稀释 EPS 推算（无加权股数标签）"
    if "8-K" in src:
        return "季度加权稀释（8-K 新闻稿）"
    if "6-K" in src and "另一会话" not in src:
        return "季度加权稀释（6-K 财报原文）"
    if "yfinance" in src:
        return "季度加权稀释（yfinance 季度表）"
    return "季度加权稀释（10-Q/10-K XBRL）"
I_ITEMS = ["cash", "st_investments", "nci", "equity"]


def quarterly_wide(long: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for t, g in long.groupby("ticker"):
        q = g[(g["period"] == "Q")].sort_values("filed").drop_duplicates(["item", "start", "end"], keep="first")
        core = q[q["item"].isin(["revenue", "op_income", "net_income"])]
        periods = core.drop_duplicates("end")[["start", "end"]]
        periods = periods[periods["end"] >= HIST_START]
        for p in periods.itertuples(index=False):
            qq = q[(q["end"] == p.end) & ((q["start"] - p.start).dt.days.abs() <= 7)]
            r = {"ticker": t, "period_start": p.start.date(), "period_end": p.end.date()}
            filed, srcs, der = [], set(), []
            for it in Q_ITEMS:
                x = qq[qq["item"] == it]
                if x.empty:
                    r[it] = np.nan
                    if it == "diluted_shares":
                        r["diluted_shares_basis"] = "无"
                        r["split_factor_to_asof"] = np.nan
                        r["diluted_shares_asof_basis"] = np.nan
                    continue
                x = x.iloc[0]
                r[it] = x["val"]
                if it == "diluted_shares":
                    r["diluted_shares_basis"] = share_basis(x)
                    r["split_factor_to_asof"] = split_factor(t, x["filed"])
                    r["diluted_shares_asof_basis"] = x["val"] * r["split_factor_to_asof"]
                if it in ("revenue", "op_income", "net_income", "ocf"):
                    filed.append(x["filed"])
                srcs.add(x["source"].split("（")[0])
                if x["derived"]:
                    der.append(it)
            if pd.isna(r["gross_profit"]) and pd.notna(r["revenue"]) and pd.notna(r["cost_of_revenue"]):
                r["gross_profit"] = r["revenue"] - r["cost_of_revenue"]
                der.append("gross_profit(营收−成本)")
            r["ebitda"] = r["op_income"] + r["da"] if pd.notna(r["op_income"]) and pd.notna(r["da"]) else np.nan
            r["fcf"] = r["ocf"] - r["capex"] if pd.notna(r["ocf"]) and pd.notna(r["capex"]) else np.nan
            at = max(filed) if filed else pd.Timestamp("2100-01-01")
            for it in I_ITEMS:   # 存量取该季数字全部可见时（filed）的版本
                r[it] = instant_asof(long, t, it, at, p.end)["val"]
            if pd.notna(r["cash"]):
                db = debt_asof(long, t, at, p.end, late_until=ASOF)
                r["debt"], r["debt_method"] = db["val"], db["method"]
                r["debt_late_visible"] = db.get("late_val", np.nan)
                r["debt_late_filed"] = db["late_filed"].date() if "late_filed" in db else None
            else:
                r["debt"], r["debt_method"], r["debt_late_visible"], r["debt_late_filed"] = np.nan, "无现金（资产负债表未披露）", np.nan, None
            r["filed"] = at.date() if filed else None
            r["currency"] = CURRENCY.get(t, "USD")
            r["sources"] = "；".join(sorted(srcs))
            r["derived_items"] = ",".join(der)
            rows.append(r)
    cols = ["ticker", "period_start", "period_end", "filed", "currency"] + ["revenue", "cost_of_revenue", "gross_profit",
            "op_income", "net_income", "da", "ebitda", "ocf", "capex", "fcf", "diluted_shares", "diluted_shares_basis",
            "split_factor_to_asof", "diluted_shares_asof_basis", "basic_shares", "eps_diluted", "cash",
            "st_investments", "debt", "debt_method", "debt_late_visible", "debt_late_filed", "nci", "equity",
            "derived_items", "sources"]
    return pd.DataFrame(rows)[cols].sort_values(["ticker", "period_end"]).reset_index(drop=True)


# --------------------------------------------------------------------------------------------- 快照（2026-10-02）
def yf_load(d: Path, t: str, it: str):
    if d is None:
        return None
    manifest = d / "_manifest.json"
    if manifest.exists():
        man = json.loads(manifest.read_text(encoding="utf-8"))
        key = f"{t}_{it}"
        if not yf_item_ok(d, man, key):
            return None
        fp = d / man["files"][key]["file"]
        return json.loads(fp.read_text(encoding="utf-8")) if fp.suffix == ".json" else pd.read_csv(fp, index_col=0)
    # 兼容没有 manifest 的历史研究目录；本期抓取均必须有 manifest。
    fp = d / f"{t}_{it}.json"
    if fp.exists():
        return json.loads(fp.read_text(encoding="utf-8"))
    fp = d / f"{t}_{it}.csv"
    if fp.exists():
        return pd.read_csv(fp, index_col=0)
    return None


def price_asof(t: str, d: Path) -> dict:
    """2026-10-02 收盘：有 10-02 期权链的（18 只）取链的 underlying_price（与链同源），其余取 yfinance 日线；两者都有时互相核对。"""
    h = yf_load(d, t, "history")
    k = str(ASOF.date())
    yf_close = float(h.loc[k, "Close"]) if h is not None and k in h.index else np.nan
    cp = CHAINS / f"{t}.parquet"
    stale = cp.exists() and "quote_asof" in pd.read_parquet(cp).columns    # 临时用上一交易日报价的链（见链目录 stale_* 的说明）不作现价
    if cp.exists() and not stale:
        ch = pd.read_parquet(cp, columns=["underlying_price"])
        px = float(ch["underlying_price"].iloc[0])
        return {"price": px, "price_source": f"{ASOF_S} 期权链 underlying_price", "price_yf": yf_close}
    return {"price": yf_close, "price_source": f"yfinance 日线 {ASOF.date()} Close", "price_yf": yf_close}


def yf_debt(d: Path, t: str, end) -> float:
    """yfinance 季度资产负债表同一期末（±3 天）的 Long Term Debt + Current Debt（不含租赁）。"""
    b = yf_load(d, t, "quarterly_balance_sheet")
    if b is None or end is None:
        return np.nan
    cols = [c for c in b.columns if abs((pd.Timestamp(c) - pd.Timestamp(end)).days) <= 3]
    if not cols:
        return np.nan
    c = cols[0]
    v = [b.loc[k, c] for k in ("Long Term Debt", "Current Debt") if k in b.index and pd.notna(b.loc[k, c])]
    return float(sum(v)) if v else np.nan


STI_GAPS: list[dict] = []   # 快照：短期投资缺失按 0 计、而上一期有值的（写入 FUND.md）
FX_FLAGS: list[dict] = []   # TWD=X 日线坏点（写入 FUND.md）
FX_SPIKE = 0.01             # 单日尖刺：前后两日的变动都超过 1%、方向相反，且前后两日之间相差 < 0.5%
FX_SPIKE_REVERT = 0.005
FX_OOR = 0.0025             # 收盘价落在当日 [Low, High] 之外超过 0.25%


def tw_fx_clean(d: Path) -> pd.Series:
    """TSM 历史换算用的日汇率（Yahoo TWD=X 收盘，新台币/美元）。单一来源，按两条规则剔除坏点并用前一有效收盘代替：
    单日尖刺（当日对前后两日都跳 FX_SPIKE 以上、方向相反、前后两日几乎相同），或收盘落在当日高低区间之外超过 FX_OOR。
    Yahoo 外汇日线的高低区间与收盘不是同一时段的报价，小幅越界常见，所以越界规则留了容差。"""
    h = pd.read_csv(d / f"{TW_FX_KEY}.csv", index_col=0, parse_dates=True).dropna(subset=["Close"])
    c, pv, nx = h["Close"], h["Close"].shift(1), h["Close"].shift(-1)
    rp, rn = c / pv - 1, nx / c - 1
    spike = (rp.abs() > FX_SPIKE) & (rn.abs() > FX_SPIKE) & (np.sign(rp) != np.sign(rn)) & ((nx / pv - 1).abs() < FX_SPIKE_REVERT)
    oor = (np.maximum(h["Low"] - c, c - h["High"]).clip(lower=0) / c) > FX_OOR
    bad = spike | oor
    FX_FLAGS.clear()
    for dt in h.index[bad]:
        FX_FLAGS.append({"date": dt.date(), "close": float(c[dt]), "prev": float(pv[dt]), "next": float(nx[dt]),
                         "low": float(h.loc[dt, "Low"]), "high": float(h.loc[dt, "High"]),
                         "rule": "、".join(x for x, f in (("单日尖刺", spike[dt]), ("越出高低区间", oor[dt])) if f)})
    return c.where(~bad).ffill().dropna()


def tw_close(d: Path) -> pd.Series:
    """2330.TW 日线收盘（新台币，未经股息调整）。"""
    h = pd.read_csv(d / f"{TW_PRICE_KEY}.csv", index_col=0, parse_dates=True)
    return h["Close"].dropna()


def ads_close_tsm() -> pd.Series:
    px = pd.read_csv(REFRESH_PRICES, usecols=["date", "ticker", "close_raw"], parse_dates=["date"])
    return px[px["ticker"] == "TSM"].set_index("date")["close_raw"].dropna()


def asof_value(sr: pd.Series, dt) -> tuple[float, object]:
    x = sr.loc[:pd.Timestamp(dt)]
    return (float(x.iloc[-1]), x.index[-1].date()) if len(x) else (np.nan, None)


def tsm_local_daily(d: Path, at: pd.Timestamp = ASOF) -> pd.DataFrame:
    """TSM 本地口径日表：每个日历日（台股、美股或汇率任一有值的日子）按"该日及之前最近一个值"取 2330.TW 收盘、
    TWD=X 收盘、ADS 收盘；ADS 当量的台股价 = ADS 比例 × 2330.TW ÷ 汇率；ADR 溢价 = ADS ÷ 该当量 − 1。
    same_day 标出三者都是当日值的日子（台股收盘在美股开盘之前约 8 小时，两者不是同一时刻）。"""
    fx, tw, ads = tw_fx_clean(d), tw_close(d), ads_close_tsm()
    idx = tw.index.union(ads.index).union(fx.index)
    idx = idx[(idx >= pd.Timestamp(TW_START)) & (idx <= at)]
    df = pd.DataFrame(index=idx)
    for name, sr in (("tw_close_twd", tw), ("twd_per_usd", fx), ("ads_close_raw", ads)):
        x = sr.reindex(idx.union(sr.index)).sort_index()
        dates = pd.Series(sr.index, index=sr.index).reindex(x.index)
        df[name] = x.ffill().reindex(idx)
        df[name.split("_")[0] + "_date"] = dates.ffill().reindex(idx).dt.date
    df["ads_equiv_local_usd"] = TSM_ADS_RATIO * df["tw_close_twd"] / df["twd_per_usd"]
    df["adr_premium"] = df["ads_close_raw"] / df["ads_equiv_local_usd"] - 1
    df["ln_adr_premium"] = np.log(df["ads_close_raw"] / df["ads_equiv_local_usd"])
    dd = pd.Series(idx.date, index=idx)
    df["same_day"] = (df["tw_date"] == dd) & (df["ads_date"] == dd) & (df["twd_date"] == dd)
    df.index.name = "date"
    df = df.rename(columns={"twd_date": "fx_date"}).reset_index()
    df["date"] = df["date"].dt.date
    return df[["date", "tw_close_twd", "tw_date", "twd_per_usd", "fx_date", "ads_close_raw", "ads_date", "ads_equiv_local_usd",
               "adr_premium", "ln_adr_premium", "same_day"]].dropna(subset=["tw_close_twd", "twd_per_usd"])


def add_fx_cols(qw: pd.DataFrame, d: Path) -> pd.DataFrame:
    """季度宽表加逐日汇率：报告币种/美元 在期末与 filed 日（该日及之前最近的有效收盘）；美元报告的记 1。"""
    fx = tw_fx_clean(d)
    q = qw.copy()
    for col, src in (("fx_fin_per_usd_end", "period_end"), ("fx_fin_per_usd_filed", "filed")):
        q[col] = [1.0 if c == "USD" else (asof_value(fx, dt)[0] if c == "TWD" and pd.notna(dt) else np.nan)
                  for c, dt in zip(q["currency"], q[src])]
    cols = list(qw.columns)
    i = cols.index("currency") + 1
    return q[cols[:i] + ["fx_fin_per_usd_end", "fx_fin_per_usd_filed"] + cols[i:]]


LOCAL_COLS = ["price_local", "price_local_ccy", "price_local_date", "fx_local_per_usd", "price_local_usd_per_unit", "adr_premium",
              "ln_adr_premium", "adr_premium_prev_us", "mktcap_local", "ev_local", "ev_ifc_local", "ev_sales_ttm_local",
              "ev_ntm_sales_local", "pe_ttm_local", "pe_ntm_local", "local_basis"]


def local_basis(r: dict, d: Path, at: pd.Timestamp) -> dict:
    """主上市地价格口径（_local 列）。TSM：台股 2330.TW 收盘 × 普通股数 ÷ 汇率（不含 ADR 溢价）；其余：等于同名主列。"""
    if r["ticker"] != "TSM":
        return {"price_local": r["price"], "price_local_ccy": "USD", "price_local_date": at.date(), "fx_local_per_usd": 1.0,
                "price_local_usd_per_unit": r["price"], "adr_premium": np.nan, "ln_adr_premium": np.nan,
                "adr_premium_prev_us": np.nan, "mktcap_local": r["mktcap"], "ev_local": r["ev"], "ev_ifc_local": r["ev_ifc"],
                "ev_sales_ttm_local": r["ev_sales_ttm"], "ev_ntm_sales_local": r["ev_ntm_sales"], "pe_ttm_local": r["pe_ttm"],
                "pe_ntm_local": r["pe_ntm"], "local_basis": "美国主上市，等于主列"}
    tw, ads = tw_close(d), ads_close_tsm()
    p, pdate = asof_value(tw, at)
    f = 1.0 / r["fx_usd_per_fin"]                     # 与 snapshot 换算 TSM 财务数字的汇率相同（Yahoo TWD=X 10-02 收盘）
    unit = TSM_ADS_RATIO * p / f                      # 每 ADS 当量的台股价（美元）
    prev_ads, prev_date = asof_value(ads, at - pd.Timedelta(days=1))
    mk = r["shares_used"] * unit
    rev = r["ttm_revenue"]
    o = {"price_local": p, "price_local_ccy": "TWD", "price_local_date": pdate, "fx_local_per_usd": f,
         "price_local_usd_per_unit": unit, "adr_premium": r["price"] / unit - 1, "ln_adr_premium": float(np.log(r["price"] / unit)),
         "adr_premium_prev_us": prev_ads / unit - 1, "mktcap_local": mk, "ev_local": r["ev"] - r["mktcap"] + mk,
         "ev_ifc_local": r["ev_ifc"] - r["mktcap_ifc"] + r["shares_ifc"] * unit}
    o["ev_sales_ttm_local"] = o["ev_local"] / rev if rev and rev > 0 else np.nan
    o["ev_ntm_sales_local"] = o["ev_local"] / r["rev_ntm"] if r["rev_ntm"] and r["rev_ntm"] > 0 else np.nan
    o["pe_ttm_local"] = mk / r["ttm_net_income"] if r["ttm_net_income"] > 0 else np.nan
    o["pe_ntm_local"] = unit / r["eps_ntm"] if r["eps_ntm"] and r["eps_ntm"] > 0 else np.nan
    o["local_basis"] = (f"2330.TW {pdate} 收盘 {p:,.2f} 新台币 × {TSM_ADS_RATIO} ÷ TWD=X {f:.4f} = 每 ADS 当量 {unit:.2f} 美元；"
                        f"ADR 溢价按同日 ADS 收盘；adr_premium_prev_us 用前一美股交易日 {prev_date} 的 ADS 收盘 {prev_ads:.2f}")
    return o


def yf_bs_value(d: Path, t: str, end, row: str, kind: str = "quarterly_balance_sheet") -> float:
    """yfinance 资产负债表（季度表或年度表 balance_sheet）同一期末（±3 天）某行的值；没有则 NaN。"""
    b = yf_load(d, t, kind)
    if b is None or end is None or row not in b.index:
        return np.nan
    cols = [c for c in b.columns if abs((pd.Timestamp(c) - pd.Timestamp(end)).days) <= 3]
    if not cols or pd.isna(b.loc[row, cols[0]]):
        return np.nan
    return float(b.loc[row, cols[0]])


def cash_check(long: pd.DataFrame, d: Path, t: str, at, bs_end, cash_fin: float, mktcap: float, conv: float,
               info: dict) -> dict:
    """短期投资取值与现金类核对（财报币种）。

    1. SEC 短期投资（债务类）在 bs_end 缺失时按 0 计；若此前 400 天内有值，记入 STI_GAPS 并在 cash_method 说明。
    2. 现金 + 短期投资与 yfinance 同一期末的 Cash Cash Equivalents And Short Term Investments 核对
       （季度表没有该期末时，用 info.totalCash，条件是 info.mostRecentQuarter 与 bs_end 相差 ≤ 3 天）。
       相差 10% 以上且差额超过市值 1% 时：yfinance 较高，若差额与以公允价值计量的权益证券相符（±10%），按口径不计入并注明；
       否则用 yfinance 的 Other Short Term Investments 替代 SEC 短期投资并注明；SEC 较高则保留 SEC 并标注。
    """
    out = {"st_investments_sec": np.nan, "eq_securities_fvni": np.nan, "cash_yf_total": np.nan,
           "cash_sec_vs_yf": np.nan, "cash_method": "无资产负债表", "st_investments": 0.0}
    if bs_end is None:
        return out
    sti = instant_asof(long, t, "st_investments", at, bs_end)
    eq = instant_asof(long, t, "eq_securities_fvni", at, bs_end)["val"]
    out["st_investments_sec"], out["eq_securities_fvni"] = sti["val"], eq
    notes = []
    if pd.isna(sti["val"]):
        g = long[(long["ticker"] == t) & (long["item"] == "st_investments") & (long["period"] == "I") &
                 (long["end"] < pd.Timestamp(bs_end)) & (long["filed"] <= at)].sort_values("end")
        if not g.empty and (pd.Timestamp(bs_end) - g["end"].iloc[-1]).days <= 400:
            prev = g.iloc[-1]
            notes.append(f"SEC 本期无短期投资标签（上一期 {prev['end'].date()} 为 {prev['val'] / 1e9:.3f} 十亿），按 0 计")
            STI_GAPS.append({"ticker": t, "bs_end": pd.Timestamp(bs_end).date(), "prev_end": prev["end"].date(),
                             "prev_val": prev["val"] * conv})
        else:
            notes.append("SEC 无短期投资标签，按 0 计")
        sti_v = 0.0
    else:
        sti_v = sti["val"]
        notes.append("短期投资取自 " + (f"SEC {sti['tag']}" if sti.get("tag") else sti["source"].split("（")[0]))
    yfc = yf_bs_value(d, t, bs_end, "Cash Cash Equivalents And Short Term Investments")
    yfc_src = "yfinance 季度表"
    if pd.isna(yfc) and info.get("totalCash") and info.get("mostRecentQuarter"):
        mrq = pd.Timestamp(datetime.fromtimestamp(info["mostRecentQuarter"], tz=timezone.utc).date())
        if abs((mrq - pd.Timestamp(bs_end)).days) <= 3:
            yfc, yfc_src = float(info["totalCash"]), "yfinance info.totalCash"
    sec_total = cash_fin + sti_v
    out["cash_yf_total"] = yfc
    if pd.isna(yfc) or yfc <= 0:
        notes.append("yfinance 无同一期末现金类合计，未核对")
    else:
        out["cash_sec_vs_yf"] = sec_total / yfc - 1
        gap = yfc - sec_total
        if abs(gap) > 0.1 * max(yfc, sec_total) and abs(gap) * conv > 0.01 * mktcap:
            if gap > 0 and pd.notna(eq) and eq > 0 and abs(gap - eq) <= 0.1 * gap:
                notes.append(f"低于 {yfc_src} 10% 以上，差额与以公允价值计量的权益证券相符，按口径不计入现金类")
            elif gap > 0:
                osti = yf_bs_value(d, t, bs_end, "Other Short Term Investments")
                if pd.notna(osti) and osti > sti_v:
                    notes.append(f"低于 {yfc_src} 10% 以上，短期投资改用 yfinance Other Short Term Investments")
                    sti_v = osti
                else:
                    notes.append(f"低于 {yfc_src} 10% 以上，yfinance 无可替代的短期投资行，保留 SEC，须人工核对")
            else:
                notes.append(f"高于 {yfc_src} 10% 以上，保留 SEC，须人工核对")
    out["st_investments"] = sti_v
    out["cash_method"] = "；".join(notes)
    return out


def ntm_blend(est: pd.DataFrame | None, fy0_end: pd.Timestamp | None, at: pd.Timestamp) -> dict:
    """NTM = w·FY0 + (1 − w)·FY1，w = (FY0 末 − at) / 365（与 E 快照同法）；FY0 为 yfinance 的 '0y'（当前未报财年）。"""
    if est is None or fy0_end is None or "0y" not in est.index or "+1y" not in est.index:
        return {"fy0": np.nan, "fy1": np.nan, "ntm": np.nan, "w": np.nan, "n_fy0": np.nan, "n_fy1": np.nan,
                "year_ago": np.nan}
    w = min(max((fy0_end - at).days / 365.0, 0.0), 1.0)
    a, b = float(est.loc["0y", "avg"]), float(est.loc["+1y", "avg"])
    ya = est.loc["0y"].get("yearAgoRevenue", est.loc["0y"].get("yearAgoEps", np.nan))
    return {"fy0": a, "fy1": b, "ntm": w * a + (1 - w) * b, "w": w, "n_fy0": est.loc["0y", "numberOfAnalysts"],
            "n_fy1": est.loc["+1y", "numberOfAnalysts"], "year_ago": float(ya) if pd.notna(ya) else np.nan}


def ttm_series(long: pd.DataFrame, t: str, item: str, dates) -> list[dict]:
    return [ttm_asof(long, t, item, d) for d in dates]


# 结构断点：此前的报表是另一个业务组合，增速与利润率峰值只用断点之后申报的数据（新口径，含重述的比较期）
BREAKS = {"NBIS": ("2024-07-15", "Yandex 俄罗斯业务剥离完成（此前为 Yandex N.V. 合并报表）"),
          "WDC": ("2025-02-24", "SanDisk 分拆（此前含闪存业务）")}


def margin_peak(long: pd.DataFrame, t: str, num: str, at: pd.Timestamp) -> dict:
    """2019 年以来各季末结束的 TTM 利润率的最大值（用 at 时点可见的最新版本；有结构断点的只用断点后申报的数据）。"""
    mf = BREAKS.get(t, (None,))[0]
    g = long[(long["ticker"] == t) & (long["period"].isin(["Q", "FY"])) & (long["item"] == "revenue")]
    ends = sorted({e for e in g["end"] if HIST_START <= e <= at})
    best = {"val": np.nan, "end": None, "n": 0}
    for e in ends:
        rv = ttm_asof(long, t, "revenue", at, end_cap=e, min_filed=mf)
        if rv["end"] != e or not (rv["val"] > 0):
            continue
        if num == "fcf":
            o = ttm_asof(long, t, "ocf", at, end_cap=e, min_filed=mf)
            c = ttm_asof(long, t, "capex", at, end_cap=e, min_filed=mf)
            nv = o["val"] - c["val"] if o["end"] == c["end"] == e else np.nan
        else:
            x = ttm_asof(long, t, num, at, end_cap=e, min_filed=mf)
            nv = x["val"] if x["end"] == e else np.nan
        if pd.isna(nv):
            continue
        m = nv / rv["val"]
        best["n"] += 1
        if pd.isna(best["val"]) or m > best["val"]:
            best.update(val=m, end=e)
    return best


def hist_cagr(long: pd.DataFrame, t: str, at: pd.Timestamp, years: float) -> dict:
    """现 TTM 营收相对 years 年前结束的 TTM 的年复合增速（at 时点可见的最新版本；断点后口径）。"""
    mf = BREAKS.get(t, (None,))[0]
    now = ttm_asof(long, t, "revenue", at, min_filed=mf)
    then = ttm_asof(long, t, "revenue", at, end_cap=at - pd.DateOffset(days=int(round(years * 365.25))),
                    min_filed=mf)
    if pd.isna(now["val"]) or pd.isna(then["val"]) or then["val"] <= 0 or now["end"] is None or then["end"] is None:
        return {"val": np.nan, "span": np.nan}
    span = (now["end"] - then["end"]).days / 365.25
    if span < years - 0.5 or span < 1.0:
        return {"val": np.nan, "span": span}
    return {"val": (now["val"] / then["val"]) ** (1 / span) - 1, "span": span}


def earliest_cagr(long: pd.DataFrame, t: str, at: pd.Timestamp) -> dict:
    """5 年不够时（新股、断点），按季度步长缩短到最长可得的区间（不少于 1 年）。"""
    for y in np.arange(5.0, 0.99, -0.25):
        c = hist_cagr(long, t, at, float(y))
        if pd.notna(c["val"]):
            return c
    return {"val": np.nan, "span": np.nan}


# --------------------------------------------------------------------------------------------- 封面日之后的股本变动、可转债、优先股
_INST_CACHE: dict = {}
EVENTS: list[dict] = []          # 封面日之后的申报（build_snapshot 运行时收集，写进 post_cover_events.csv）
CONVS: list[pd.DataFrame] = []   # 可转债明细（写进 convertibles.csv）


def instance_dim_facts(t: str, accn: str) -> pd.DataFrame:
    """申报附带的 XBRL 实例的全部事实（含维度）：tag、start、end、dims（dict）、val（数值，非数值记 NaN）。"""
    import xml.etree.ElementTree as ET
    if (t, accn) in _INST_CACHE:
        return _INST_CACHE[(t, accn)]
    ix = fetch_sec_index(t, accn)
    names = [i["name"] for i in ix["directory"]["item"]]
    inst = next((n for n in names if n.endswith("_htm.xml")), None)
    if inst is None:
        _INST_CACHE[(t, accn)] = pd.DataFrame(columns=["tag", "start", "end", "dims", "val"])
        return _INST_CACHE[(t, accn)]
    root = ET.parse(fetch_sec_doc(t, accn, inst)).getroot()
    X, XD = "{http://www.xbrl.org/2003/instance}", "{http://xbrl.org/2006/xbrldi}"
    ctx = {}
    for c in root.iter(X + "context"):
        seg = c.find(f"{X}entity/{X}segment")
        dims = {}
        if seg is not None:
            for m in seg.iter(XD + "explicitMember"):
                dims[m.get("dimension").split(":")[-1]] = m.text.split(":")[-1]
        pr = c.find(X + "period")
        if pr.find(X + "instant") is not None:
            ctx[c.get("id")] = (None, pr.find(X + "instant").text, dims)
        else:
            ctx[c.get("id")] = (pr.find(X + "startDate").text, pr.find(X + "endDate").text, dims)
    rows = []
    for el in root:
        if not isinstance(el.tag, str) or "}" not in el.tag or el.get("contextRef") not in ctx or el.text is None:
            continue
        try:
            val = float(el.text.strip())
        except ValueError:
            continue
        st, en, dims = ctx[el.get("contextRef")]
        rows.append(dict(tag=el.tag.split("}")[1], start=st, end=pd.Timestamp(en), dims=dims, val=val))
    df = pd.DataFrame(rows)
    _INST_CACHE[(t, accn)] = df
    return df


CONV_OK_AXES = {"DebtInstrumentAxis", "LongtermDebtTypeAxis", "ShortTermDebtTypeAxis", "FairValueByFairValueHierarchyLevelAxis",
                "FairValueByMeasurementBasisAxis", "RecourseStatusAxis"}
CONV_PLAIN_AXES = {"DebtInstrumentAxis", "LongtermDebtTypeAxis", "ShortTermDebtTypeAxis", "RecourseStatusAxis"}
CONV_LOOKBACK_FILINGS = 8      # 最新定期报告缺转股条款时，往前查的定期报告份数（同一 DebtInstrumentAxis 成员）
CONV_ALIAS_TOL = 0.0005        # 无条款成员与有条款成员本金相差 ≤ 0.05% 视为同一债券的两个成员名（LITE 2026、2029 两笔本金只差 0.18%）
CONV_FACE_MATCH = 0.05         # 早先申报的面值与本期账面值相差 ≤ 5%（且账面值不高于面值）时，视为本金未变、采用该面值


def periodic_filings(t: str, asof=ASOF) -> pd.DataFrame:
    s = submissions(t)
    s = s[s["form"].isin(["10-Q", "10-K"]) & (s["filingDate"] <= asof)]
    return s.sort_values("filingDate", ascending=False)


def conv_terms_lookback(t: str, member: str, need_terms: bool, need_face: bool, asof=ASOF) -> dict:
    """同一可转债成员在定期报告 XBRL 实例中的条款：转股价、转换比例、面值、capped call 行权价与上限价（各取最近一份有值的）。

    从最新一份定期报告往前查；条款与面值都不缺时只看最新一份（只为 capped call），缺时最多查 CONV_LOOKBACK_FILINGS 份。"""
    out = {"conv_price": np.nan, "ratio": np.nan, "face": np.nan, "cc_strike": np.nan, "cc_cap": np.nan,
           "terms_accn": "", "terms_end": None, "face_accn": "", "cc_accn": ""}
    tags = {"conv_price": "DebtInstrumentConvertibleConversionPrice1", "ratio": "DebtInstrumentConvertibleConversionRatio1",
            "face": "DebtInstrumentFaceAmount", "cc_strike": "OptionIndexedToIssuersEquityStrikePrice1",
            "cc_cap": "OptionIndexedToIssuersEquityInitialCapPrice"}
    for r in periodic_filings(t, asof).head(CONV_LOOKBACK_FILINGS).itertuples(index=False):
        f = instance_dim_facts(t, r.accessionNumber)
        if f.empty:
            continue
        g = f[f["dims"].map(lambda d: d.get("DebtInstrumentAxis") == member and set(d) <= CONV_PLAIN_AXES)]
        for k, tag in tags.items():
            if pd.notna(out[k]):
                continue
            x = g[g["tag"] == tag].sort_values("end")
            if len(x):
                out[k] = float(x["val"].iloc[-1])
                if k in ("conv_price", "ratio") and not out["terms_accn"]:
                    out["terms_accn"], out["terms_end"] = f"{r.form} {r.accessionNumber}", x["end"].iloc[-1].date()
                if k == "face":
                    out["face_accn"] = f"{r.form} {r.accessionNumber}，{x['end'].iloc[-1].date()}"
                if k in ("cc_strike", "cc_cap") and not out["cc_accn"]:
                    out["cc_accn"] = f"{r.form} {r.accessionNumber}"
        terms_ok = not need_terms or pd.notna(out["conv_price"]) or pd.notna(out["ratio"])
        if terms_ok and (not need_face or pd.notna(out["face"])):
            break
    return out


CONV_TOL = 0.05  # 可转股数 × 转股价 与本金的容差


def conv_ratio_unit(ratio: float) -> float:
    """转换比例对应的本金单位：比例 < 1 视为每 1 美元本金（转股价 > 1 美元时必然 < 1），否则每 1000 美元本金。"""
    return 1.0 if ratio < 1 else 1000.0


def conv_shares_rule(principal: float, conv_price: float, ratio: float, tag_sh: float) -> tuple:
    """返回 (可转股数, 转股价, 依据)。

    可转股数的经济含义是 本金 ÷ 转股价（= 本金 × 转换比例 ÷ 比例的本金单位）。转换比例标签的本金单位各公司不同：
    BE 等按每千美元本金申报（比例 > 1），LITE、CRWV、ON 按每 1 美元本金申报（比例 < 1），按 conv_ratio_unit 判定。依次：
    1. 有转股价：本金 ÷ 转股价；
    2. 无转股价、有转换比例：本金 × 比例 ÷ 单位，转股价 = 单位 ÷ 比例；
    3. 两者都缺：可转股数标签，转股价 = 本金 ÷ 标签股数，依据注明“无法与本金核对”。
    转换比例、可转股数标签与第 1 步相差超过 CONV_TOL 时不采用，并把差写进依据。
    """
    ok = lambda x: pd.notna(x) and x > 0  # noqa: E731
    if ok(conv_price):
        sh, cp, basis = principal / conv_price, conv_price, "本金 ÷ 转股价"
    elif ok(ratio):
        u = conv_ratio_unit(ratio)
        sh, cp, basis = principal * ratio / u, u / ratio, f"本金 × 转换比例 ÷ {u:g}"
    elif ok(tag_sh):
        return tag_sh, principal / tag_sh, "可转股数标签（无转股价与转换比例，无法与本金核对）"
    else:
        return np.nan, np.nan, ""
    notes = []
    if ok(ratio) and ok(conv_price):
        d = principal * ratio / conv_ratio_unit(ratio) / sh - 1
        if abs(d) > CONV_TOL:
            notes.append(f"转换比例标签 {ratio:g} 折算股数与之相差 {d:+.1%}，未采用")
    if ok(tag_sh):
        d = tag_sh / sh - 1
        if abs(d) > CONV_TOL:
            notes.append(f"可转股数标签 {tag_sh / 1e6:.3f} 百万与之相差 {d:+.1%}，未采用"
                         "（该标签可能是含整体补偿调整的最大可发行股数）")
        else:
            notes.append(f"可转股数标签 {tag_sh / 1e6:.3f} 百万与之相差 {d:+.1%}，一致")
    return sh, cp, basis + ("；" + "；".join(notes) if notes else "")


def convertibles(t: str, bs_end, price: float, asof=ASOF) -> pd.DataFrame:
    """最新定期报告 XBRL 实例中、资产负债表日仍未偿还的可转债（按 DebtInstrumentAxis 成员）。

    转股价：DebtInstrumentConvertibleConversionPrice1（不带其他条件轴的那一个）；可转股数按 conv_shares_rule：
    本金 ÷ 转股价为主，缺转股价时 本金 × 转换比例 ÷ 1000；DebtInstrumentConvertibleNumberOfSharesAvailableForConversion
    只作核对（有的公司用它申报含整体补偿调整的最大可发行股数，如 BE），两者都缺时才用并标注。
    本金：DebtInstrumentFaceAmount（期末），缺时用账面值。账面值：DebtInstrumentCarryingAmount、
    ConvertibleDebtFairValueDisclosures 的账面列、LongTermDebt，依次取。价内 = 10-02 收盘价 > 转股价。
    """
    cols = ["ticker", "instrument", "status", "principal", "carrying", "conv_price", "conv_shares", "conv_basis", "itm",
            "conv_value", "cc_strike", "cc_cap", "accn", "bs_end"]
    if t in FOREIGN or bs_end is None:
        return pd.DataFrame(columns=cols)
    per = latest_periodic(t, asof)
    f = instance_dim_facts(t, per["accessionNumber"])
    if f.empty:
        return pd.DataFrame(columns=cols)
    be = pd.Timestamp(bs_end)

    def member(d):
        if "DebtInstrumentAxis" in d:
            return d["DebtInstrumentAxis"]
        x = d.get("LongtermDebtTypeAxis", "")
        return x if re.search("convertible", x, re.I) and x != "ConvertibleDebtMember" else None
    f = f[f["dims"].map(lambda d: set(d) <= CONV_OK_AXES and member(d) is not None)].copy()
    f["member"] = f["dims"].map(member)
    f["conv_type"] = f["dims"].map(lambda d: d.get("LongtermDebtTypeAxis", "") == "ConvertibleDebtMember")
    rows = []
    for m, g in f.groupby("member"):
        if not (re.search("convertible", m, re.I) or g["conv_type"].any()):
            continue
        plain = g[g["dims"].map(lambda d: set(d) <= CONV_PLAIN_AXES)]
        at_be = plain[plain["end"] == be]

        def pick(tag):
            x = at_be[at_be["tag"] == tag]
            return float(x["val"].max()) if len(x) else np.nan

        def latest(tag):
            x = plain[(plain["tag"] == tag) & (plain["end"] <= be)].sort_values("end")
            return float(x["val"].iloc[-1]) if len(x) else np.nan
        conv_price, ratio = latest("DebtInstrumentConvertibleConversionPrice1"), latest("DebtInstrumentConvertibleConversionRatio1")
        face = pick("DebtInstrumentFaceAmount")
        carry = pick("DebtInstrumentCarryingAmount")
        if pd.isna(carry):
            fv = g[(g["tag"].isin(["ConvertibleDebtFairValueDisclosures", "LongTermDebtFairValue"])) & (g["end"] == be) &
                   g["dims"].map(lambda d: d.get("FairValueByMeasurementBasisAxis") == "CarryingReportedAmountFairValueDisclosureMember")]
            carry = float(fv["val"].iloc[0]) if len(fv) else pick("LongTermDebt")
        # 最新定期报告缺转股条款或面值（如 CRWV 2031 年可转债的条款只在 10-K 里）：按同一成员往前查定期报告
        lb = conv_terms_lookback(t, m, pd.isna(conv_price) and pd.isna(ratio), pd.isna(face), asof)
        notes = []
        if pd.isna(conv_price) and pd.isna(ratio) and (pd.notna(lb["conv_price"]) or pd.notna(lb["ratio"])):
            conv_price, ratio = lb["conv_price"], lb["ratio"]
            notes.append(f"转股条款取自 {lb['terms_accn']}（{lb['terms_end']}）")
        if pd.isna(face) and pd.notna(lb["face"]) and pd.notna(carry) and \
                carry <= lb["face"] * (1 + 1e-9) and carry >= lb["face"] * (1 - CONV_FACE_MATCH):
            face = lb["face"]
            notes.append(f"面值取自 {lb['face_accn']}（本期账面值与之相差 ≤ {CONV_FACE_MATCH:.0%}）")
        principal = face if pd.notna(face) else carry
        if pd.isna(principal) or principal <= 0:
            continue
        sh = pick("DebtInstrumentConvertibleNumberOfSharesAvailableForConversion")
        rows.append(dict(ticker=t, instrument=m, principal=principal, carrying=carry if pd.notna(carry) else principal,
                         conv_price=conv_price, ratio=ratio, sh=sh, accn=per["accessionNumber"], bs_end=be.date(),
                         cc_strike=lb["cc_strike"], cc_cap=lb["cc_cap"], lb_note="；".join(notes)))
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows)
    # 单位核查：成员账面值合计 × 1000 等于某个无维度的债务合计（相差 ≤ 0.2%）→ 成员金额以千美元申报
    tot = df["carrying"].sum()
    nd = f.iloc[0:0]
    allf = instance_dim_facts(t, per["accessionNumber"])
    nd = allf[(allf["dims"].map(len) == 0) & (allf["end"] == be) & (allf["val"] > 0)]
    scale_note = ""
    if tot > 0 and ((nd["val"] / (tot * 1000) - 1).abs() <= 0.002).any() and not ((nd["val"] / tot - 1).abs() <= 0.002).any():
        df[["principal", "carrying"]] *= 1000
        scale_note = "（成员金额以千美元申报，已 ×1000）"
    out = []
    for r in df.itertuples(index=False):
        sh, cp, basis = conv_shares_rule(r.principal, r.conv_price, r.ratio, r.sh)
        lbn = ("；" + r.lb_note) if r.lb_note else ""
        if pd.isna(sh):         # 条款在最近几份定期报告里都找不到：仍列出（按价外处理，账面值留在债务里），不静默丢掉
            out.append(dict(ticker=t, instrument=r.instrument, status="资产负债表日未偿还", principal=r.principal,
                            carrying=r.carrying, conv_price=np.nan, conv_shares=np.nan,
                            conv_basis="转股价未识别（按价外处理，账面值留在债务里）" + scale_note + lbn, itm=False,
                            conv_value=np.nan, cc_strike=r.cc_strike, cc_cap=r.cc_cap, accn=r.accn, bs_end=r.bs_end))
            continue
        out.append(dict(ticker=t, instrument=r.instrument, status="资产负债表日未偿还", principal=r.principal,
                        carrying=r.carrying, conv_price=cp, conv_shares=sh, conv_basis=basis + scale_note + lbn,
                        itm=bool(price > cp), conv_value=sh * price, cc_strike=r.cc_strike, cc_cap=r.cc_cap,
                        accn=r.accn, bs_end=r.bs_end))
    # 同一债券在实例里用了两个成员名（一个带条款、一个只有金额，如 WDC、LITE）：本金相同（±CONV_ALIAS_TOL）的无条款行视为别名，
    # 并入本金最接近的有条款行
    ok = [o for o in out if pd.notna(o["conv_price"])]
    keep = []
    for o in out:
        if pd.isna(o["conv_price"]):
            cand = [k for k in ok if abs(k["principal"] / o["principal"] - 1) <= CONV_ALIAS_TOL]
            twin = min(cand, key=lambda k: abs(k["principal"] / o["principal"] - 1)) if cand else None
            if twin is not None:
                twin["conv_basis"] += f"；同一实例另有成员 {o['instrument']}（本金相同、无转股条款），视为同一债券"
                continue
        keep.append(o)
    return pd.DataFrame(keep, columns=cols)


def preferred_asconv(t: str, bs_end, asof=ASOF) -> dict:
    """资产负债表日流通的可转换优先股及其转换后的普通股数。

    转换股数：PreferredStockConvertibleSharesIssuable；缺时若定期报告正文写明“one-for-one basis”，= 优先股股数 × 1。
    条款未识别时 as_converted 记 NaN（FUND.md 列出）。
    """
    out = {"pref_shares": 0.0, "pref_asconv_shares": 0.0, "pref_basis": "无优先股", "pref_claim_value": 0.0}
    if t in FOREIGN or bs_end is None:
        return out
    per = latest_periodic(t, asof)
    f = instance_dim_facts(t, per["accessionNumber"])
    if f.empty:
        return out
    nd = f[f["dims"].map(len) == 0]
    be = pd.Timestamp(bs_end)
    x = nd[(nd["tag"].isin(["PreferredStockSharesOutstanding", "TemporaryEquitySharesOutstanding"])) & (nd["end"] == be)]
    n = float(x["val"].max()) if len(x) else 0.0
    if n <= 0:
        return out
    out["pref_shares"] = n
    iss = nd[(nd["tag"] == "PreferredStockConvertibleSharesIssuable") & (nd["end"] <= be)]
    if len(iss):
        out["pref_asconv_shares"] = float(iss.sort_values("end")["val"].iloc[-1])
        out["pref_basis"] = f"XBRL PreferredStockConvertibleSharesIssuable（{per['form']} {per['accessionNumber']}）"
        return out
    doc = fetch_sec_doc(t, per["accessionNumber"], per["primaryDocument"])
    txt = " ".join(flatten_html(doc))
    if re.search(r"convert on a one-for-one basis into shares of our common stock", txt):
        out["pref_asconv_shares"] = n
        out["pref_basis"] = f"{per['form']} 正文：一比一转换为普通股（{per['accessionNumber']}）"
    else:
        out["pref_asconv_shares"] = np.nan
        lp = nd[(nd["tag"] == "PreferredStockLiquidationPreferenceValue") & (nd["end"] == be)]
        lps = nd[(nd["tag"] == "PreferredStockLiquidationPreference") & (nd["end"] == be)]
        cv = nd[(nd["tag"].isin(["ConvertiblePreferredStockNonredeemableOrRedeemableIssuerOptionValue",
                                 "PreferredStockValue"])) & (nd["end"] == be) & (nd["val"] > 0)]
        if len(lp):
            out["pref_claim_value"], how = float(lp["val"].iloc[0]), "清算优先额（PreferredStockLiquidationPreferenceValue）"
        elif len(lps):
            out["pref_claim_value"], how = n * float(lps["val"].iloc[0]), "股数 × 每股清算优先额"
        elif len(cv):
            out["pref_claim_value"], how = float(cv["val"].max()), f"账面值（{cv.sort_values('val')['tag'].iloc[-1]}）"
        else:
            out["pref_claim_value"], how = np.nan, "无金额"
        out["pref_basis"] = (f"有优先股 {n:,.0f} 股，转换股数未识别，按{how}计入 EV 变体"
                             f"（{per['form']} {per['accessionNumber']}）")
    return out


def latest_dilution(long: pd.DataFrame, t: str, at, need_basic: bool = False, max_age_days: int | None = None) -> dict:
    """filed ≤ at、净利润为正的最近一个季度的稀释与基本加权股数，以及同期股权激励的增量股数。

    第四季用全年减前三季的推导值（不用封面股数代替的行）。股权激励增量取同一期间（季度，缺时取期末相同的年初至今或全年）
    的 IncrementalCommonSharesAttributableToShareBasedPaymentArrangements。
    """
    at = pd.Timestamp(at)
    g = long[(long["ticker"] == t) & (long["filed"] <= at)]
    q = g[g["period"] == "Q"]
    dil = q[(q["item"] == "diluted_shares") & ~q["derived"].fillna("").str.startswith("10-K 封面")]
    dil = dil.sort_values("filed").drop_duplicates(["start", "end"], keep="last")
    ni = q[q["item"] == "net_income"].sort_values("filed").drop_duplicates(["start", "end"], keep="last")
    m = dil.merge(ni[["start", "end", "val"]], on=["start", "end"], suffixes=("", "_ni"))
    m = m[m["val_ni"] > 0].sort_values("end")
    if max_age_days is not None:
        m = m[(at - m["end"]).dt.days <= max_age_days]
    if need_basic:
        b = q[q["item"] == "basic_shares"][["start", "end"]].drop_duplicates()
        m = m.merge(b, on=["start", "end"])
    res = {"end": None, "diluted": np.nan, "basic": np.nan, "sbc": np.nan, "debt": np.nan, "pref": np.nan,
           "derived": ""}
    if m.empty:
        return res
    r = m.iloc[-1]
    res |= {"end": r["end"], "diluted": float(r["val"]), "derived": r["derived"] or ""}

    def same(item):
        x = g[(g["item"] == item) & (g["end"] == r["end"])]
        if x.empty:
            return np.nan
        xq = x[(x["period"] == "Q") & ((x["start"] - r["start"]).dt.days.abs() <= 7)]
        x = xq if len(xq) else x[x["period"].isin(["YTD", "FY"])]
        return float(x.sort_values("filed")["val"].iloc[-1]) if len(x) else np.nan
    for k, item in [("basic", "basic_shares"), ("sbc", "incr_shares_sbc"), ("debt", "incr_shares_debt"),
                    ("pref", "incr_shares_pref")]:
        res[k] = same(item)
    return res


def _money(num: str, unit: str) -> float:
    return float(num.replace(",", "")) * {"billion": 1e9, "million": 1e6}[unit.lower()]


CONV8K_RE = {
    "principal": r"\$([\d.,]+) (billion|million) aggregate principal amount of (?:its|our|the Company.s)? ?([\d.]+)% Convertible Senior Notes due (\d{4})",
    "ratio": r"conversion rate will initially be ([\d.]+) shares[^.]{0,120}?per \$1,000 principal amount",
    "conv_price": r"initial conversion price of approximately \$([\d.,]+) per share",
    "net": r"net proceeds from the offering were (?:approximately )?\$([\d.,]+) (billion|million)",
    "cc_cost": r"cost of the (?:Base )?Capped Call Transactions was (?:approximately )?\$([\d.,]+) (billion|million)",
    "cc_cap": r"cap price of the Capped Call Transactions is initially \$([\d.,]+) per share",
    "cc_cover": r"Capped Call Transactions cover, subject to anti-dilution adjustments, the number of shares[^.]{0,80}?initially underlie the Notes",
}


def parse_conv_8k(txt: str) -> dict | None:
    """8-K 原文中已完成的可转债发行条款（本金、利率、到期年、转换比例、转股价、净募资、capped call 成本与上限价）。
    本金与转换比例（或转股价）都解析到才返回；其余缺失记 NaN。"""
    m = {k: re.search(v, txt) for k, v in CONV8K_RE.items()}
    if not m["principal"] or not (m["ratio"] or m["conv_price"]):
        return None
    num = lambda x: float(x.replace(",", ""))  # noqa: E731
    out = {"principal": _money(m["principal"].group(1), m["principal"].group(2)), "coupon": num(m["principal"].group(3)) / 100,
           "due": int(m["principal"].group(4)), "ratio_per_1000": num(m["ratio"].group(1)) if m["ratio"] else np.nan,
           "conv_price": num(m["conv_price"].group(1)) if m["conv_price"] else np.nan,
           "net_proceeds": _money(m["net"].group(1), m["net"].group(2)) if m["net"] else np.nan,
           "cc_cost": _money(m["cc_cost"].group(1), m["cc_cost"].group(2)) if m["cc_cost"] else np.nan,
           "cc_cap": num(m["cc_cap"].group(1)) if m["cc_cap"] else np.nan}
    # capped call 覆盖"初始转股对应的全部股数"时，其行权价即初始转股价（原文不另列行权价）
    out["cc_strike"] = np.nan
    out["conv_shares"] = out["principal"] * out["ratio_per_1000"] / 1000 if pd.notna(out["ratio_per_1000"]) \
        else out["principal"] / out["conv_price"]
    if pd.isna(out["conv_price"]):
        out["conv_price"] = 1000 / out["ratio_per_1000"]
    if m["cc_cover"]:
        out["cc_strike"] = out["conv_price"]
    out["excerpts"] = " … ".join(x.group(0) for x in m.values() if x)
    return out


def post_cover_events(t: str, after: str, asof=ASOF) -> list[dict]:
    """封面日之后、asof 之前可能改变股数或净债务的申报，逐份取回原文并分类（规则见 FUND.md §4.3）。

    只有“包销发行普通股、原文给出股数与净募资”一类做备考调整（股数加发行股数，现金加净募资）；
    超额配售权是否全额行使以其后 10 天内的 8-K 原文为准。其余类别只列出，不调整。
    """
    s = submissions(t)
    s = s[(s["filingDate"] > pd.Timestamp(after)) & (s["filingDate"] <= asof)].sort_values("filingDate")
    m = s["form"].str.match(r"^(424B\d|S-3ASR|S-3|F-10|F-3|F-3ASR)$") | (
        (s["form"] == "8-K") & s["items"].str.contains(r"3\.02|8\.01", regex=True))
    out = []
    for r in s[m].itertuples(index=False):
        ev = dict(ticker=t, date=r.filingDate.date(), form=r.form, accn=r.accessionNumber, items=r.items or "",
                  kind="", shares=np.nan, net_proceeds=np.nan, adjust=False, note="")
        if r.form in ("S-3ASR", "S-3", "F-10", "F-3", "F-3ASR"):
            ev["kind"] = "储架注册（本身不发行）"
            out.append(ev)
            continue
        txt = " ".join(flatten_html(fetch_sec_doc(t, r.accessionNumber, r.primaryDocument)))
        head = txt[:6000]
        if r.form.startswith("424B"):
            off = re.search(r"We are offering ([\d,]{6,}) shares of (?:our )?(?:Class A )?common stock", head, re.I)
            if re.search(r"Subject to Completion|Preliminary Prospectus Supplement", head, re.I) or \
                    re.search(r"We are offering\s+(?:shares|\$\s)", head):
                ev["kind"] = "初步招股书（条款空白，以最终 424B 为准）"
            elif re.search(r"Equity Distribution Agreement|at[- ]the[- ]market|sales agreement", head, re.I):
                ev["kind"] = "按市价发行计划（已售数量在下一份定期报告才可知，不调整）"
            elif off:
                ev["shares"] = float(off.group(1).replace(",", ""))
                opt = re.search(r"additional ([\d,]{6,}) shares", txt[:20000])
                npx = re.search(r"net proceeds of approximately \$([\d.,]+) (billion|million)(?:[^(]{0,160}\(or approximately "
                                r"\$([\d.,]+) (billion|million) if the underwriters exercise in full)?", txt)
                full = False
                k8 = s[(s["form"] == "8-K") & (s["filingDate"] >= r.filingDate - pd.Timedelta(days=3)) &
                       (s["filingDate"] <= r.filingDate + pd.Timedelta(days=10))]
                for k in k8.itertuples(index=False):
                    kt = " ".join(flatten_html(fetch_sec_doc(t, k.accessionNumber, k.primaryDocument)))
                    if re.search(r"exercised the option in full", kt):
                        full = True
                        ev["note"] = f"超额配售权全额行使（8-K {k.accessionNumber}）"
                if npx:
                    if full and opt and npx.group(3):
                        ev["shares"] += float(opt.group(1).replace(",", ""))
                        ev["net_proceeds"] = _money(npx.group(3), npx.group(4))
                    else:
                        ev["net_proceeds"] = _money(npx.group(1), npx.group(2))
                        ev["note"] = ev["note"] or "未见超额配售权行使的 8-K，只计基础发行"
                    ev["kind"] = "包销发行普通股（备考调整）"
                    ev["adjust"] = True
                else:
                    ev["kind"] = "发行普通股，原文未解析出净募资（不调整，须人工核对）"
            elif re.search(r"resale|selling (?:stock|security)holders", head, re.I):
                ev["kind"] = "转售登记（公司不收款，不调整）"
            elif re.search(r"Notes due|Senior Notes|aggregate principal amount", head, re.I):
                ev["kind"] = "债券发行（现金与债务同增，净债务近似不变，不调整）"
            else:
                ev["kind"] = "未分类招股书（不调整，须人工核对）"
        else:
            if re.search(r"Equity Distribution Agreement", txt):
                ev["kind"] = "8-K：按市价发行计划（不调整）"
            elif re.search(r"exchange agreements", txt, re.I) and re.search(r"Convertible", txt):
                ev["kind"] = "8-K：可转债交换（规模见原文，不调整）"
            elif re.search(r"issued such ([\d,]+) Shares as consideration|to be paid in shares", txt):
                ev["kind"] = "8-K：收购对价发行股份（标的不在 TTM 内，不调整）"
            elif re.search(r"[Ww]arrant", txt) and "3.02" in (r.items or ""):
                ev["kind"] = "8-K：发行认股权证（未行权，不调整）"
            elif re.search(r"Notes", txt) and "3.02" in (r.items or ""):
                cv8 = parse_conv_8k(txt)
                if cv8 is not None:   # 期后可转债：股数与 EV 不调整，条款与备考净债务单列（convertibles.csv、FUND §4.6）
                    ev["kind"] = "8-K：可转债发行（期后；不调整股数，条款与备考净债务见 convertibles.csv、FUND §4.6）"
                    ev["net_proceeds"] = cv8["net_proceeds"]
                    ev["conv"] = cv8
                    ev["note"] = (f"本金 {cv8['principal'] / 1e9:.3f} 十亿，票息 {cv8['coupon']:.3%}，{cv8['due']} 年到期，"
                                  f"转股价 {cv8['conv_price']:.2f}，可转股数 {cv8['conv_shares'] / 1e6:.3f} 百万；"
                                  f"净募资 {cv8['net_proceeds'] / 1e6:,.1f} 百万，capped call 成本 {cv8['cc_cost'] / 1e6:,.1f} 百万，"
                                  f"上限价 {cv8['cc_cap']:.2f}")
                else:
                    ev["kind"] = "8-K：可转债或票据发行（条款未解析，不调整）"
            elif re.search(r"exercised the option in full", txt):
                ev["kind"] = "8-K：发行结果（见对应 424B）"
            else:
                ev["kind"] = "8-K：其他（股息、并购协议、票据发行等，不改变已发行股数）"
        out.append(ev)
    return out


def postbs_conv_events(t: str, bs_end, cover_date, asof=ASOF) -> list[dict]:
    """资产负债表日之后、封面日之前（含）的可转债发行 8-K（3.02 项）；封面日之后的已由 post_cover_events 处理。"""
    if bs_end is None or not cover_date:
        return []
    s = submissions(t)
    s = s[(s["filingDate"] > pd.Timestamp(bs_end)) & (s["filingDate"] <= min(pd.Timestamp(cover_date), asof)) &
          (s["form"] == "8-K") & s["items"].str.contains(r"3\.02", regex=True)]
    out = []
    for r in s.itertuples(index=False):
        txt = " ".join(flatten_html(fetch_sec_doc(t, r.accessionNumber, r.primaryDocument)))
        cv8 = parse_conv_8k(txt) if re.search(r"Notes", txt) else None
        if cv8 is not None:
            out.append(dict(ticker=t, date=r.filingDate.date(), form=r.form, accn=r.accessionNumber, conv=cv8))
    return out


def postbs_conv_rows(t: str, evs: list[dict], price: float) -> pd.DataFrame:
    rows = []
    for e in evs:
        c = e["conv"]
        rows.append(dict(ticker=t, instrument=f"{c['coupon']:.3%} Convertible Senior Notes due {c['due']}",
                         status=f"期后发行（{e['date']} {e['form']} {e['accn']}）", principal=c["principal"], carrying=c["principal"],
                         conv_price=c["conv_price"], conv_shares=c["conv_shares"],
                         conv_basis=("本金 × 转换比例 ÷ 1000（8-K 原文）" if pd.notna(c["ratio_per_1000"]) else "本金 ÷ 转股价（8-K 原文）")
                         + f"；净募资 {c['net_proceeds'] / 1e6:,.1f} 百万；capped call 成本 {c['cc_cost'] / 1e6:,.1f} 百万"
                         + ("；capped call 覆盖初始转股对应的全部股数，行权价按初始转股价" if pd.notna(c["cc_strike"]) else ""),
                         itm=bool(price > c["conv_price"]), conv_value=c["conv_shares"] * price, cc_strike=c["cc_strike"],
                         cc_cap=c["cc_cap"], accn=e["accn"], bs_end=None, net_proceeds=c["net_proceeds"], cc_cost=c["cc_cost"]))
    return pd.DataFrame(rows)


def foreign_interim_shares(t: str, after, asof=ASOF) -> dict | None:
    """外国申报人：年报封面之后最近一份 6-K 中期财务报表的股本附注“Balance, end of the period”的普通股数。"""
    if t == "NBIS" and NBIS_CURRENT_META.exists():
        m = json.loads(NBIS_CURRENT_META.read_text())
        if pd.Timestamp(m["filed"]) <= asof and pd.Timestamp(m["shares_date"]) > pd.Timestamp(after):
            return {"shares": m["shares"], "date": m["shares_date"], "accn": "0001104659-26-126008",
                    "doc": m["source"], "filed": m["filed"]}
    s = submissions(t)
    s = s[(s["form"] == "6-K") & (s["filingDate"] > pd.Timestamp(after)) & (s["filingDate"] <= asof)]
    for r in s.sort_values("filingDate", ascending=False).itertuples(index=False):
        ix = fetch_sec_index(t, r.accessionNumber)
        big = [i["name"] for i in ix["directory"]["item"] if i["name"].endswith(".htm") and
               int(i.get("size") or 0) > 300_000]
        for name in big:
            lines = flatten_html(fetch_sec_doc(t, r.accessionNumber, name))
            txt = " ".join(lines[:40])
            per = re.search(r"months ended (\w+ \d{1,2}, \d{4})", txt)
            for i, ln in enumerate(lines):
                if re.search(r"Common shares", ln) and i + 12 < len(lines):
                    for ln2 in lines[i:i + 12]:
                        mm = re.match(r"^\| ?Balance, end of (?:the )?period \| ([\d,]{6,})", ln2)
                        if mm:
                            return {"shares": float(mm.group(1).replace(",", "")),
                                    "date": str(pd.Timestamp(per.group(1)).date()) if per else None,
                                    "accn": r.accessionNumber, "doc": name, "filed": str(r.filingDate.date())}
    return None


def build_snapshot(long: pd.DataFrame, d: Path, at: pd.Timestamp = ASOF) -> pd.DataFrame:
    EVENTS.clear()
    CONVS.clear()
    STI_GAPS.clear()
    man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    fx = pd.read_csv(d / f"{FX_KEY}.csv", index_col=0)
    fx.index = pd.to_datetime(fx.index)
    twd = float(fx.loc[fx.index <= at, "Close"].dropna().iloc[-1])
    rows = []
    for t in POOL:
        info = yf_load(d, t, "info") or {}
        r = {"ticker": t, "group": "18" if t in TARGETS else "peer", "asof": at.date()}
        r |= price_asof(t, d)
        cur = CURRENCY.get(t, "USD")
        conv = 1.0 / twd if cur == "TWD" else 1.0
        r["fin_currency"] = cur
        r["fx_usd_per_fin"] = conv
        # 股数：一手申报为准（封面股数 + 封面日之后的包销发行），yfinance 只作核对，不再替代
        cs = cover_shares(t, at)
        r["shares_sec"], r["shares_sec_date"], r["shares_sec_source"] = cs["shares"], cs["date"], cs["source"]
        r["shares_sec_classes"] = cs["classes"]
        if t in FOREIGN and cs["date"] and (at - pd.Timestamp(cs["date"])).days > 120:
            fi = foreign_interim_shares(t, cs["filed"], at)
            if fi is not None and pd.Timestamp(fi["date"] or fi["filed"]) > pd.Timestamp(cs["date"]):
                r["shares_sec"], r["shares_sec_date"] = fi["shares"], fi["date"]
                r["shares_sec_source"] = (f"6-K {fi['accn']} {fi['doc']}（{fi['filed']}）中期报表股本附注期末股数；"
                                          f"年报封面 {cs['shares']:,.0f}（{cs['date']}）")
        if t == "TSM":
            r["shares_sec"] = r["shares_sec"] / TSM_ADS_RATIO
            r["shares_sec_source"] += f"；普通股 ÷ {TSM_ADS_RATIO} = ADS 当量"
        evs = post_cover_events(t, r["shares_sec_date"] or cs["filed"], at)
        EVENTS.extend(evs)
        adj = [e for e in evs if e["adjust"]]
        add_sh = float(sum(e["shares"] for e in adj)) / (TSM_ADS_RATIO if t == "TSM" else 1)
        add_cash = float(sum(e["net_proceeds"] for e in adj))
        r["post_cover_filings"] = " / ".join(f"{e['date']} {e['form']} {e['accn']}：{e['kind']}" for e in evs)
        r["proforma_shares_added"], r["proforma_cash_added"] = add_sh, add_cash
        r["shares_used"] = r["shares_sec"] + add_sh
        r["shares_basis"] = "SEC 封面" if not adj else \
            "SEC 封面 + 封面日后包销发行（" + "、".join(f"{e['date']} {e['form']} {e['accn']}" for e in adj) + "；现金加净募资，备考）"
        if r["shares_sec_source"].startswith("6-K"):
            r["shares_basis"] = r["shares_basis"].replace("SEC 封面", "SEC 6-K 中期报表", 1)
        # yfinance 核对：sharesOutstanding 与 impliedSharesOutstanding 对单一股类名字是同一来源，只算一个
        r["shares_yf"] = float(info.get("impliedSharesOutstanding") or info.get("sharesOutstanding") or np.nan)
        r["shares_yf_primary"] = float(info.get("sharesOutstanding") or np.nan)
        r["shares_diff_yf_vs_sec"] = r["shares_yf"] / r["shares_sec"] - 1 if r["shares_sec"] else np.nan
        r["shares_diff_yf_vs_used"] = r["shares_yf"] / r["shares_used"] - 1 if r["shares_used"] else np.nan
        r["mktcap"] = r["price"] * r["shares_used"]
        # TTM
        tt = {it: ttm_asof(long, t, it, at) for it in ["revenue", "gross_profit", "op_income", "net_income", "da", "ocf",
                                                        "capex", "cost_of_revenue"]}
        if pd.isna(tt["gross_profit"]["val"]) and pd.notna(tt["cost_of_revenue"]["val"]) and \
                tt["cost_of_revenue"]["end"] == tt["revenue"]["end"]:
            tt["gross_profit"] = dict(tt["revenue"]) | {"val": tt["revenue"]["val"] - tt["cost_of_revenue"]["val"]}
        end = tt["revenue"]["end"]
        r["ttm_end"] = end.date() if end is not None else None
        r["ttm_method"] = tt["revenue"]["method"]
        r["ttm_filed"] = tt["revenue"]["filed"].date() if tt["revenue"]["filed"] is not None else None
        bad = []
        for it in ["revenue", "gross_profit", "op_income", "net_income", "da", "ocf", "capex"]:
            x = tt[it]
            ok = x["end"] == end and pd.notna(x["val"])
            r[f"ttm_{it}"] = x["val"] * conv if ok else np.nan
            if not ok:
                bad.append(it)
        r["ttm_ebitda"] = r["ttm_op_income"] + r["ttm_da"]
        r["ttm_fcf"] = r["ttm_ocf"] - r["ttm_capex"]
        r["ttm_missing"] = ",".join(bad)
        rev = r["ttm_revenue"]
        for k, num in [("gross_margin", "ttm_gross_profit"), ("op_margin", "ttm_op_income"),
                       ("net_margin", "ttm_net_income"), ("fcf_margin", "ttm_fcf"), ("ebitda_margin", "ttm_ebitda")]:
            r[f"{k}_ttm"] = r[num] / rev if rev and rev > 0 else np.nan
        # 资产负债表（与 TTM 同一期末）
        c = instant_asof(long, t, "cash", at, end)
        bs_end = c["end"]
        r["bs_end"] = bs_end.date() if bs_end is not None else None
        r["cash_reported"] = c["val"] * conv
        r["cash"] = r["cash_reported"] + r["proforma_cash_added"]
        cm = cash_check(long, d, t, at, bs_end, r["cash_reported"] / conv if conv else np.nan, r["price"] * r["shares_used"],
                        conv, info)
        r |= {k: cm[k] for k in ("st_investments_sec", "eq_securities_fvni", "cash_yf_total", "cash_sec_vs_yf",
                                 "cash_method")}
        r["st_investments"] = cm["st_investments"] * conv
        r["st_investments_sec"] = r["st_investments_sec"] * conv
        r["eq_securities_fvni"] = r["eq_securities_fvni"] * conv
        r["cash_yf_total"] = r["cash_yf_total"] * conv
        db = debt_asof(long, t, at, bs_end) if bs_end is not None else {"val": np.nan, "method": "无"}
        r["debt_sec"], r["debt_method"] = db["val"] * conv, db["method"]
        r["debt_yf_ex_lease"] = yf_debt(d, t, bs_end) * conv if bs_end is not None else np.nan
        r["debt"] = r["debt_sec"]
        yfd = r["debt_yf_ex_lease"]
        r["debt_sec_vs_yf"] = r["debt_sec"] / yfd - 1 if pd.notna(yfd) and yfd > 0 else np.nan
        # 与 yfinance（长期债务 + 流动债务，不含租赁）核对，两个方向都看：相差 10% 以上且超过市值 1% 时按规则取舍
        if pd.isna(r["debt_sec"]):    # 该期末没有可见债务标签：有 yfinance 同期数则用之，否则债务与 EV 留空
            if pd.notna(yfd):
                r["debt"], r["debt_method"] = yfd, f"{db['method']}→yfinance"
        elif pd.notna(yfd) and abs(yfd - r["debt_sec"]) > 0.1 * max(r["debt_sec"], yfd) and \
                abs(yfd - r["debt_sec"]) > 0.01 * r["mktcap"]:
            if yfd > r["debt_sec"]:   # SEC 标签漏掉部分债务（如自定义标签）
                r["debt"], r["debt_method"] = yfd, f"{db['method']}→yfinance（SEC 标准标签不全）"
            else:                     # SEC 高于 yfinance：取与 yfinance 相差 ≤ 2% 的 SEC 拆分；没有则保留 SEC 并标注
                near = {k: x * conv for k, x in db.get("comps", {}).items() if abs(x * conv / yfd - 1) <= 0.02}
                if near:
                    k = min(near, key=lambda kk: abs(near[kk] / yfd - 1))
                    r["debt"], r["debt_method"] = near[k], f"{k}（SEC 最大拆分高于 yfinance 10% 以上，取与之相符的 SEC 拆分）"
                else:
                    r["debt_method"] = f"{db['method']}（高于 yfinance 10% 以上，无相符拆分，保留 SEC，须人工核对）"
        nci = instant_asof(long, t, "nci", at, bs_end)["val"] if bs_end is not None else np.nan
        r["nci"] = (0.0 if pd.isna(nci) else nci) * conv
        r["net_debt"] = r["debt"] - r["cash"] - r["st_investments"]
        r["ev"] = r["mktcap"] + r["net_debt"] + r["nci"]
        r["ev_yf"] = float(info.get("enterpriseValue") or np.nan) if cur == "USD" else np.nan
        # 稀释口径与转股口径（if-converted）的 EV 变体
        ld = latest_dilution(long, t, at)
        div = TSM_ADS_RATIO if t == "TSM" else 1

        def split_k(x):
            """季度股数与现用股数之比接近整数 k ≥ 2（季度在拆股前）时返回 k，否则 1。"""
            if pd.isna(x) or x <= 0:
                return 1
            q = r["shares_used"] / (x / div)
            return next((kk for kk in (2, 3, 4, 5, 8, 10, 15, 20) if abs(q / kk - 1) <= 0.1), 1)
        k1 = split_k(ld["diluted"])
        r["shares_diluted_latest"] = ld["diluted"] / div * k1
        r["shares_diluted_latest_end"] = ld["end"].date() if ld["end"] is not None else None
        r["shares_diluted_latest_basis"] = (("第四季推导" if ld["derived"].startswith("推导") else "季度申报值")
                                            + ("（已 ×1000 更正）" if "×1000" in ld["derived"] else "")
                                            + (f"（按拆股 ×{k1}）" if k1 > 1 else "")
                                            + (f"（距 {ASOF_S} 超过 400 天，与现股本不可比）" if (at - ld["end"]).days > 400 else "")) \
            if ld["end"] is not None else "无正盈利季度"
        # 股权激励增量：最近 400 天内、有基本股数的正盈利季度
        la = latest_dilution(long, t, at, need_basic=True, max_age_days=400)
        k2 = split_k(la["diluted"])
        r["shares_basic_latest"] = la["basic"] / div * k2
        r["dilution_quarter_end"] = la["end"].date() if la["end"] is not None else None
        r["dilution_latest"] = la["diluted"] / la["basic"] - 1 if pd.notna(la["basic"]) and la["basic"] else np.nan
        cv = convertibles(t, bs_end, r["price"], at)
        # 资产负债表日之后发行的可转债：单列，不计入 ev、ev_ifc 与股数（与"债券发行不调整"一致），另给备考净债务与 EV
        pe = [e for e in evs if e.get("conv")] + postbs_conv_events(t, bs_end, r["shares_sec_date"] or cs["filed"], at)
        pcv = postbs_conv_rows(t, pe, r["price"])
        CONVS.append(pd.concat([cv, pcv], ignore_index=True) if len(pcv) else cv)
        if len(pcv):
            net_cash = float((pcv["net_proceeds"] - pcv["cc_cost"].fillna(0.0)).sum())
            r["postbs_conv_n"] = len(pcv)
            r["postbs_conv_principal"] = float(pcv["principal"].sum())
            r["postbs_conv_shares"] = float(pcv["conv_shares"].sum())
            r["postbs_conv_min_price"] = float(pcv["conv_price"].min())
            r["postbs_conv_itm_shares"] = float(pcv.loc[pcv["itm"], "conv_shares"].sum())
            r["postbs_conv_net_cash"] = net_cash
            r["net_debt_proforma_postbs"] = r["net_debt"] + r["postbs_conv_principal"] - net_cash
            r["ev_proforma_postbs"] = r["ev"] + r["postbs_conv_principal"] - net_cash
        else:
            r["postbs_conv_n"], r["postbs_conv_principal"], r["postbs_conv_shares"] = 0, 0.0, 0.0
            r["postbs_conv_min_price"], r["postbs_conv_itm_shares"], r["postbs_conv_net_cash"] = np.nan, 0.0, 0.0
            r["net_debt_proforma_postbs"], r["ev_proforma_postbs"] = r["net_debt"], r["ev"]
        itm = cv[cv["itm"]] if len(cv) else cv
        r["conv_n"], r["conv_itm_n"] = len(cv), len(itm)
        r["conv_itm_shares"] = float(itm["conv_shares"].sum()) if len(itm) else 0.0
        r["conv_itm_carrying"] = float(itm["carrying"].sum()) if len(itm) else 0.0
        r["conv_itm_value"] = float(itm["conv_value"].sum()) if len(itm) else 0.0
        r["conv_otm_principal"] = float(cv[~cv["itm"]]["principal"].sum()) if len(cv) else 0.0
        pf = preferred_asconv(t, bs_end, at)
        r["pref_shares"], r["pref_asconv_shares"], r["pref_basis"] = pf["pref_shares"], pf["pref_asconv_shares"], pf["pref_basis"]
        r["pref_claim_value"] = pf["pref_claim_value"] if pd.isna(pf["pref_asconv_shares"]) else 0.0
        # 股权激励增量：申报的股权激励增量股数可信的条件：本股没有可转债与优先股，或同期另有可转债、优先股的增量标签（未混报）
        has_conv, has_pref = len(cv) > 0 or pd.notna(la["debt"]), pf["pref_shares"] > 0

        def tagged_dim(tag):
            """最新定期报告实例中，同一期末有该增量标签（含带维度的事实）→ 申报人单列了这一项。"""
            if t in FOREIGN or la["end"] is None:
                return False
            f = instance_dim_facts(t, latest_periodic(t, at)["accessionNumber"])
            return bool(len(f)) and bool(((f["tag"] == tag) & (f["end"] == la["end"]) & (f["val"] > 0)).any())
        sep_debt = pd.notna(la["debt"]) or tagged_dim("IncrementalCommonSharesAttributableToConversionOfDebtSecurities")
        sep_pref = pd.notna(la["pref"]) or tagged_dim("IncrementalCommonSharesAttributableToConversionOfPreferredStock")
        separate = (not has_conv or sep_debt) and (not has_pref or sep_pref)
        if la["end"] is None:
            r["incr_awards_shares"], r["incr_awards_basis"] = 0.0, "未计入：最近 400 天内没有正盈利且有基本股数的季度"
        elif pd.notna(la["sbc"]) and separate:
            r["incr_awards_shares"], r["incr_awards_basis"] = la["sbc"] / div * k2, "股权激励增量股数（XBRL，同期）"
        elif pd.isna(la["sbc"]) and not has_conv and not has_pref:
            r["incr_awards_shares"], r["incr_awards_basis"] = (la["diluted"] - la["basic"]) / div * k2, \
                "稀释 − 基本（无可转债、优先股）"
        elif t in FOREIGN:
            r["incr_awards_shares"], r["incr_awards_basis"] = (la["diluted"] - la["basic"]) / div * k2, \
                "稀释 − 基本（外国申报人，可转债未逐只识别，可能含可转债增量）"
        else:
            r["incr_awards_shares"], r["incr_awards_basis"] = 0.0, "未计入：股权激励增量与可转债或优先股合并申报"
        if k2 > 1:
            r["incr_awards_basis"] += f"（按拆股 ×{k2}）"
        pref_sh = 0.0 if pd.isna(r["pref_asconv_shares"]) else r["pref_asconv_shares"]
        r["shares_ifc"] = r["shares_used"] + r["incr_awards_shares"] + r["conv_itm_shares"] + pref_sh
        r["mktcap_ifc"] = r["price"] * r["shares_ifc"]
        r["ev_ifc"] = r["mktcap_ifc"] + r["net_debt"] - r["conv_itm_carrying"] + r["nci"] + \
            (0.0 if pd.isna(r["pref_claim_value"]) else r["pref_claim_value"])
        r["ev_ifc_vs_ev"] = r["ev_ifc"] / r["ev"] - 1
        r["ev_sales_ttm_ifc"] = r["ev_ifc"] / rev if rev and rev > 0 else np.nan
        r["mktcap_yf"] = float(info.get("marketCap") or np.nan)
        r["ev_sales_ttm"] = r["ev"] / rev if rev and rev > 0 else np.nan
        r["pe_ttm"] = r["mktcap"] / r["ttm_net_income"] if r["ttm_net_income"] > 0 else np.nan
        # 一致预期（yfinance）
        fy0_end = pd.Timestamp(datetime.fromtimestamp(info["nextFiscalYearEnd"], tz=timezone.utc).date()) \
            if info.get("nextFiscalYearEnd") else None
        r["fy0_end"] = fy0_end.date() if fy0_end is not None else None
        rv = ntm_blend(yf_load(d, t, "revenue_estimate"), fy0_end, at)
        ep = ntm_blend(yf_load(d, t, "earnings_estimate"), fy0_end, at)
        rconv = conv   # TSM 的营收预期为新台币，EPS 预期为每 ADS 美元（见 FUND.md）
        r["w_fy0"] = rv["w"]
        r["rev_fy0"], r["rev_fy1"], r["rev_ntm"] = rv["fy0"] * rconv, rv["fy1"] * rconv, rv["ntm"] * rconv
        r["rev_n_fy0"], r["rev_n_fy1"] = rv["n_fy0"], rv["n_fy1"]
        r["rev_fy0_year_ago"] = rv["year_ago"] * rconv
        last_fy = long[(long["ticker"] == t) & (long["item"] == "revenue") & (long["period"] == "FY") &
                       (long["filed"] <= at)].sort_values("end")
        if fy0_end is not None:   # 只与 FY0 的上一财年比（期末相差 ≤ 10 天）
            last_fy = last_fy[(last_fy["end"] - (fy0_end - pd.DateOffset(years=1))).dt.days.abs() <= 10]
        r["sec_last_fy_revenue"] = float(last_fy["val"].iloc[-1]) * conv if not last_fy.empty else np.nan
        r["sec_last_fy_end"] = last_fy["end"].iloc[-1].date() if not last_fy.empty else None
        r["fy0_year_ago_check"] = r["rev_fy0_year_ago"] / r["sec_last_fy_revenue"] - 1 \
            if r["sec_last_fy_revenue"] else np.nan
        r["eps_fy0"], r["eps_fy1"], r["eps_ntm"] = ep["fy0"], ep["fy1"], ep["ntm"]
        r["eps_n_fy0"], r["eps_n_fy1"] = ep["n_fy0"], ep["n_fy1"]
        r["ntm_rev_growth"] = r["rev_ntm"] / rev - 1 if rev and rev > 0 else np.nan
        r["fy1_rev_growth"] = r["rev_fy1"] / r["rev_fy0"] - 1 if r["rev_fy0"] else np.nan
        r["ev_ntm_sales"] = r["ev"] / r["rev_ntm"] if r["rev_ntm"] and r["rev_ntm"] > 0 else np.nan
        r["ev_ntm_sales_ifc"] = r["ev_ifc"] / r["rev_ntm"] if r["rev_ntm"] and r["rev_ntm"] > 0 else np.nan
        r["pe_ntm"] = r["price"] / r["eps_ntm"] if r["eps_ntm"] and r["eps_ntm"] > 0 else np.nan
        r |= local_basis(r, d, at)
        ge = yf_load(d, t, "growth_estimates")
        r["yf_ltg"] = float(ge.loc["LTG", "stockTrend"]) if ge is not None and "LTG" in ge.index and \
            pd.notna(ge.loc["LTG", "stockTrend"]) else np.nan
        # 历史
        r["break_date"] = BREAKS.get(t, (None,))[0]
        c5 = hist_cagr(long, t, at, 5)
        r["hist_rev_cagr_5y"], r["hist_rev_cagr_5y_span"] = c5["val"], c5["span"]
        ce = earliest_cagr(long, t, at)
        r["hist_rev_cagr_best"], r["hist_rev_cagr_best_span"] = ce["val"], ce["span"]
        for k, num in [("fcf", "fcf"), ("op", "op_income")]:
            pk = margin_peak(long, t, num, at)
            r[f"{k}_margin_peak"], r[f"{k}_margin_peak_end"], r[f"{k}_margin_peak_n"] = \
                pk["val"], (pk["end"].date() if pk["end"] is not None else None), pk["n"]
        # 目标价
        pt = yf_load(d, t, "analyst_price_targets") or {}
        r["pt_mean"], r["pt_median"] = pt.get("mean", np.nan), pt.get("median", np.nan)
        r["pt_high"], r["pt_low"] = pt.get("high", np.nan), pt.get("low", np.nan)
        r["pt_n_analysts"] = info.get("numberOfAnalystOpinions", np.nan)
        r["price_vs_pt_mean"] = r["price"] / r["pt_mean"] - 1 if r["pt_mean"] else np.nan
        r["yf_price_at_fetch"] = pt.get("current", np.nan)
        r["yf_fetched_at_utc"] = man["files"].get(f"{t}_info", {}).get("fetched_at_utc")
        r["yf_estimates_fetched_at_utc"] = man["files"].get(f"{t}_revenue_estimate", {}).get("fetched_at_utc")
        rows.append(r)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------------------------- 补缺：companyfacts 尚未收录的定期报告
def instance_facts(t: str, accn: str, form: str, filed: pd.Timestamp) -> dict:
    """解析申报附带的 XBRL 实例（*_htm.xml），只取无维度的 us-gaap / ifrs-full / dei 事实，返回 companyfacts 同构的字典。"""
    import xml.etree.ElementTree as ET
    ix = fetch_sec_index(t, accn)
    names = [i["name"] for i in ix["directory"]["item"]]
    inst = next((n for n in names if n.endswith("_htm.xml")), None)
    if inst is None:
        return {}
    p = fetch_sec_doc(t, accn, inst)
    root = ET.parse(p).getroot()
    X = "{http://www.xbrl.org/2003/instance}"
    ctx = {}
    for c in root.iter(X + "context"):
        if c.find(f"{X}entity/{X}segment") is not None:
            continue
        per = c.find(X + "period")
        if per.find(X + "instant") is not None:
            ctx[c.get("id")] = (None, per.find(X + "instant").text)
        else:
            ctx[c.get("id")] = (per.find(X + "startDate").text, per.find(X + "endDate").text)
    units = {}
    for u in root.iter(X + "unit"):
        meas = [m.text.split(":")[-1] for m in u.iter(X + "measure")]
        units[u.get("id")] = "/".join(meas) if len(meas) <= 2 else meas[0]
    out: dict = {}
    for el in root:
        if not isinstance(el.tag, str) or "}" not in el.tag:
            continue
        ns, tag = el.tag[1:].split("}")
        tax = "us-gaap" if "us-gaap" in ns else "ifrs-full" if "ifrs" in ns else "dei" if "/dei/" in ns else None
        cr = el.get("contextRef")
        if tax is None or cr not in ctx or el.text is None:
            continue
        try:
            val = float(el.text.strip())
        except ValueError:
            continue
        unit = units.get(el.get("unitRef"), "")
        unit = {"pure": "pure"}.get(unit, unit)
        s, e = ctx[cr]
        rec = {"end": e, "val": val, "accn": accn, "form": form, "filed": str(filed.date())}
        if s:
            rec["start"] = s
        lst = out.setdefault(tax, {}).setdefault(tag, {"units": {}})["units"].setdefault(unit, [])
        if rec not in lst:
            lst.append(rec)
    return out


def merge_missing_periodic(t: str, cf: dict, asof=ASOF) -> tuple[dict, str | None]:
    per = latest_periodic(t, asof)
    accns = {f["accn"] for tx in cf["facts"].values() for v in tx.values() for u in v["units"].values() for f in u}
    if per["accessionNumber"] in accns:
        return cf, None
    add = instance_facts(t, per["accessionNumber"], per["form"], per["filingDate"])
    for tax, tags in add.items():
        for tag, v in tags.items():
            for unit, lst in v["units"].items():
                cf["facts"].setdefault(tax, {}).setdefault(tag, {"units": {}})["units"].setdefault(unit, []).extend(lst)
    return cf, f"{per['form']} {per['filingDate'].date()} {per['accessionNumber']}（companyfacts 未收录，解析 XBRL 实例）"


def yf_fill(long: pd.DataFrame, t: str) -> tuple[pd.DataFrame, list[str]]:
    """美国申报人：SEC 某季缺 gross_profit / op_income / da（或该期末没有任何债务标签）时，用 yfinance 同一期末的数补上。

    只补 SEC 有营收的季度；filed 取 SEC 该季营收的首次申报日（yfinance 的数取自同一份申报）。
    """
    if t in ("HBM", "TSM", "NBIS"):
        return long, []
    f, s = yf_quarterly(t)
    if f.empty:
        return long, []
    g = long[long["ticker"] == t]
    rq = g[(g["item"] == "revenue") & (g["period"] == "Q")].sort_values("filed").drop_duplicates("end")
    add, notes = [], []
    for item in ["gross_profit", "op_income", "da"]:
        have = set(g[(g["item"] == item) & (g["period"] == "Q")]["end"])
        for r in f[f["item"] == item].itertuples(index=False):
            m = rq[(rq["end"] - r.end).dt.days.abs() <= 3]
            if m.empty or any(abs((h - r.end).days) <= 3 for h in have):
                continue
            q = m.iloc[0]
            add.append(dict(ticker=t, item=item, period="Q", start=q["start"], end=q["end"], val=r.val,
                            currency=q["currency"], filed=q["filed"], form="yfinance", accn="", tag="",
                            source=r.source.split("；filed=")[0] + "；filed=SEC 同季营收申报日", derived="yfinance 补缺",
                            vintage="first"))
            notes.append(f"{item}@{q['end'].date()}")
    debt_items = ["debt_noncurrent", "debt_current", "debt_lt_total", "debt_combined", "st_borrowings", "commercial_paper"]
    for e in sorted(set(s[s["item"].isin(["debt_noncurrent", "debt_current"])]["end"])):
        m = rq[(rq["end"] - e).dt.days.abs() <= 3]
        if m.empty:
            continue
        q = m.iloc[0]
        if not g[(g["item"].isin(debt_items)) & (g["end"] == q["end"])].empty:
            continue
        for r in s[(s["end"] == e) & s["item"].isin(["debt_noncurrent", "debt_current"])].itertuples(index=False):
            add.append(dict(ticker=t, item=r.item, period="I", start=pd.NaT, end=q["end"], val=r.val,
                            currency=q["currency"], filed=q["filed"], form="yfinance", accn="", tag="",
                            source=r.source.split("；filed=")[0] + "；filed=SEC 同季营收申报日", derived="yfinance 补缺",
                            vintage="first"))
        notes.append(f"debt@{q['end'].date()}")
    if not add:
        return long, []
    return pd.concat([long, pd.DataFrame(add)], ignore_index=True), notes


# --------------------------------------------------------------------------------------------- 组装与输出
CUSTOM_BACKFILL: list[dict] = []   # 原申报用自定义标签、经后续申报比较期同值确认后补上的存量


def instance_match(f: pd.DataFrame, end, val: float) -> str | None:
    """实例中与 val 相等（±0.5）的时点事实：先找无维度事实；再找同一标签、同一组维度轴、同一 BalanceSheetLocationAxis 成员的
    维度事实之和（如 NVDA FY2026 10-K 报表行为“有价证券与以公允价值计量的权益证券”合计，债务证券部分只以维度明细出现）。"""
    x = f[(f["end"] == pd.Timestamp(end)) & f["start"].isna()]
    nd = x[(x["dims"].map(len) == 0) & ((x["val"] - val).abs() <= 0.5)]
    if not nd.empty:
        return str(nd["tag"].iloc[0])
    d = x[x["dims"].map(len) > 0].copy()
    if d.empty:
        return None
    d["axes"] = d["dims"].map(lambda m: "+".join(sorted(m)))
    d["bsl"] = d["dims"].map(lambda m: m.get("BalanceSheetLocationAxis", ""))
    d["dims_s"] = d["dims"].map(lambda m: json.dumps(m, sort_keys=True))
    d = d.drop_duplicates(["tag", "dims_s", "val"])   # 同一事实在实例中重复出现只算一次
    for (tag, axes, bsl), g in d.groupby(["tag", "axes", "bsl"]):
        if abs(g["val"].sum() - val) <= 0.5:
            return f"{tag}（{axes} 维度求和" + (f"，BalanceSheetLocationAxis={bsl}" if bsl else "") + "）"
    return None


def custom_tag_backfill(long: pd.DataFrame, items=("st_investments",)) -> pd.DataFrame:
    """存量项在原定期报告中用了自定义标签（companyfacts 不收录），后续申报的比较期才出现标准标签时：

    取该季营收首次申报的定期报告（10-Q / 10-K）XBRL 实例，查找同一期末、数值与后续标准标签值相等（±0.5）的事实（instance_match）；
    找到则按原申报日补一个版本（tag 记原申报的标签），找不到则不补（季度表仍为空并在 FUND.md 列出）。
    """
    CUSTOM_BACKFILL.clear()
    add = []
    yfd = yf_dir()
    for t in POOL:
        if t in FOREIGN:
            continue
        g = long[long["ticker"] == t]
        rq = g[(g["item"] == "revenue") & (g["period"] == "Q") & g["form"].isin(["10-Q", "10-K"])]
        rq = rq.sort_values("filed").drop_duplicates("end")
        for item in items:
            s = g[(g["item"] == item) & (g["period"] == "I")].sort_values("filed").drop_duplicates("end")
            for r in s.itertuples(index=False):
                m = rq[rq["end"] == r.end]
                if m.empty or r.filed <= m["filed"].iloc[0] or not r.val:
                    continue
                q = m.iloc[0]
                f = instance_dim_facts(t, q["accn"])
                if f.empty:
                    continue
                tag = instance_match(f, r.end, r.val)
                if tag is None:
                    continue
                add.append(dict(ticker=t, item=item, period="I", start=pd.NaT, end=r.end, val=r.val, currency=r.currency,
                                filed=q["filed"], form=q["form"], accn=q["accn"], tag=tag,
                                source=f"SEC XBRL 实例（{q['form']} {q['accn']}，自定义标签）", vintage="first",
                                derived=f"原申报自定义标签 {tag}；数值经 {r.form} {r.accn}（{r.filed.date()}）比较期 {r.tag} 同值确认"))
                CUSTOM_BACKFILL.append({"ticker": t, "item": item, "end": r.end.date(), "val": r.val, "tag": tag,
                                        "accn": q["accn"], "filed": q["filed"].date(), "confirm_accn": r.accn})
            # 上一季有值、本季没有任何版本：以 yfinance 同一期末（季度表或年度表）的 Other Short Term Investments 为线索，
            # 在原申报实例中找相同数值；找到才补（数值来自 SEC 原申报，yfinance 只用来定位）
            if item != "st_investments":
                continue
            have = set(s["end"])
            ends = sorted(e for e in rq["end"] if e >= HIST_START)
            for i in range(1, len(ends)):
                e, pe = ends[i], ends[i - 1]
                if e in have or pe not in have:
                    continue
                cands = [v for v in (yf_bs_value(yfd, t, e, "Other Short Term Investments", kind)
                                     for kind in ("quarterly_balance_sheet", "balance_sheet")) if pd.notna(v) and v > 0] \
                    if yfd is not None else []
                q = rq[rq["end"] == e].iloc[0]
                for v in cands:
                    tag = instance_match(instance_dim_facts(t, q["accn"]), e, v)
                    if tag is None:
                        continue
                    add.append(dict(ticker=t, item=item, period="I", start=pd.NaT, end=e, val=v, currency=q["currency"],
                                    filed=q["filed"], form=q["form"], accn=q["accn"], tag=tag,
                                    source=f"SEC XBRL 实例（{q['form']} {q['accn']}，自定义标签）", vintage="first",
                                    derived=f"原申报标签 {tag}；以 yfinance 同期 Other Short Term Investments 定位，数值相同"))
                    CUSTOM_BACKFILL.append({"ticker": t, "item": item, "end": e.date(), "val": v, "tag": tag,
                                            "accn": q["accn"], "filed": q["filed"].date(), "confirm_accn": "yfinance"})
                    break
    if not add:
        return long
    return pd.concat([long, pd.DataFrame(add)], ignore_index=True)


def build_all_long() -> tuple[pd.DataFrame, dict]:
    GAP_NOTES.clear()
    long = fill_gp(fill_da(pd.concat([assemble_long(t) for t in POOL], ignore_index=True)))
    fills = {}
    for t in POOL:
        long, n = yf_fill(long, t)
        if n:
            fills[t] = n
    long = fill_q4_shares(fill_implied_shares(fix_share_scale(long)))
    long = custom_tag_backfill(long)
    long = long.sort_values(["ticker", "item", "period", "end", "filed"]).reset_index(drop=True)
    return long, fills


def crosscheck_yf(long: pd.DataFrame, item: str = "revenue") -> pd.DataFrame:
    """申报原文（SEC companyfacts 或 6-K）的季度数与 yfinance 同一期末（±3 天）的差。

    rel_diff = yfinance ÷ 申报 − 1；diff_vs_rev = (yfinance − 申报) ÷ 同季营收（营业利润的口径差用它衡量）。
    只比较长表中来自申报原文的行（yfinance 补缺的行不算）。
    """
    rows = []
    for t in POOL:
        f, _ = yf_quarterly(t)
        if f.empty:
            continue
        g = long[(long["ticker"] == t) & (long["period"] == "Q") & (long["form"] != "yfinance")]
        q = g[g["item"] == item].sort_values("filed").drop_duplicates("end", keep="last")
        rv = g[g["item"] == "revenue"].sort_values("filed").drop_duplicates("end", keep="last").set_index("end")["val"]
        for r in f[f["item"] == item].itertuples(index=False):
            m = q[(q["end"] - r.end).dt.days.abs() <= 3]
            if m.empty:
                continue
            v, e = m["val"].iloc[0], m["end"].iloc[0]
            rows.append({"ticker": t, "item": item, "period_end": e.date(), "sec": v, "yf": r.val,
                         "rel_diff": r.val / v - 1 if v else np.nan,
                         "diff_vs_rev": (r.val - v) / rv[e] if e in rv.index and rv[e] else np.nan})
    return pd.DataFrame(rows)


def sti_history_gaps(qw: pd.DataFrame) -> pd.DataFrame:
    """季度表：上一季短期投资 > 0、本季缺失的（ticker, period_end）。"""
    out = []
    for t, g in qw.sort_values(["ticker", "period_end"]).groupby("ticker"):
        x = g["st_investments"].values
        for i in range(1, len(g)):
            if pd.notna(x[i - 1]) and x[i - 1] > 0 and pd.isna(x[i]):
                out.append({"ticker": t, "period_end": g["period_end"].iloc[i], "prev_val": g["st_investments"].iloc[i - 1],
                            "next_val": g["st_investments"].iloc[i + 1] if i + 1 < len(g) else np.nan})
    return pd.DataFrame(out, columns=["ticker", "period_end", "prev_val", "next_val"])


def fmt(x, nd=2, pct=False, big=False):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "无"
    if pct:
        return f"{x * 100:.{nd}f}%"
    if big:
        return f"{x / 1e9:,.{nd}f}"
    return f"{x:,.{nd}f}" if isinstance(x, (float, np.floating)) else str(x)


def render_fund(long, qw, snap, xc, fills, d: Path, cf_units: dict, xo: pd.DataFrame | None = None,
                tld: pd.DataFrame | None = None) -> str:
    man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    secm = json.loads((SEC_SNAP / "_manifest.json").read_text(encoding="utf-8"))
    A = []
    a = A.append
    a("# cc14-sell 估值输入：基本面与一致预期（覆盖与注意事项）")
    a("")
    a(f"由 `src/cc14/sell/fundamentals.py` 生成，时点 {ASOF.date()} 收盘。本文件的数字全部由脚本从存档数据算出。研究用途，不下单。")
    a("")
    a("## 1. 范围与产出")
    a("")
    a(f"- 名单：研究对象 {len(TARGETS)} 只（十四只 {' '.join(TICKERS14)}，加 SPEC v0.2 扩入的 {' '.join(ADDED4)}），"
      f"与 cc14 同业池其余 {len(PEERS)} 只（{' '.join(PEERS)}），共 {len(POOL)} 只。snapshot 的 group 列：18 = 研究对象，peer = 同业。")
    a("- `data/cc14/valuation/fundamentals_long.csv`：每个数值一行，含期间起止、申报日 filed、表格、来源、是否推导、版本"
      "（first = 首次可见，restated = 之后的重述）。按 filed ≤ 某日筛选即得该日可见的历史。")
    a(f"- `data/cc14/valuation/fundamentals_quarterly.csv`：每季一行（{HIST_START.date()} 起），取首次可见的版本；"
      "filed = 营收、营业利润、净利润、经营现金流四项都可见的日期；存量取该日可见版本。debt_method 为债务取法，"
      "该日没有可见债务标签时 debt 为空，debt_late_visible、debt_late_filed 给出同一期末在后续申报中首次可见的债务与申报日（§4.5）。")
    a(f"- `data/cc14/valuation/snapshot.csv`：{ASOF_D} 时点的 TTM、资产负债、EV、一致预期、目标价、历史增速与利润率峰值。")
    a("- `data/cc14/valuation/tsm_local_daily.csv`：TSM 本地口径日表（2330.TW 收盘、TWD=X 汇率、ADS 收盘、ADS 当量台股价、"
      "ADR 溢价），供 V1 按日期取 TSM 的台股价与汇率（§4.2、§4.3）。")
    pd_ = (snap["price"] / snap["price_yf"] - 1).abs()
    ch_ = snap["price_source"].str.contains("期权链")
    a(f"- {ASOF_S} 收盘：有期权链的 {int(ch_.sum())} 只（{' '.join(snap.loc[ch_, 'ticker'])}）取链的 underlying_price，"
      f"其余 {int((~ch_).sum())} 只取 yfinance 日线；前者与 yfinance 日线的最大相对差 {fmt(pd_[ch_].max(), 4, pct=True)}。")
    a("- 历史市值所需股数：`fundamentals_long.csv` 与季度宽表的 diluted_shares（季度加权稀释股数）、basic_shares（基本），"
      "以及 shares_outstanding_cover（封面股数，多股类名字在 companyfacts 中缺失），均带 filed。季度宽表的 "
      "diluted_shares_basis 列逐行写明口径。")
    qq14 = qw[qw["ticker"].isin(TARGETS) & (pd.to_datetime(qw["period_end"]) >= pd.Timestamp("2021-07-01"))]
    vc = qq14["diluted_shares_basis"].value_counts()
    a(f"- diluted_shares 的口径（{len(TARGETS)} 只研究对象、2021-07 以来 {len(qq14)} 个季度）："
      + "；".join(f"{k} {v} 季" for k, v in vc.items()) + "。")
    a("- 第四季补齐规则（10-K 只给全年加权股数）：先用 (全年加权 × 全年天数 − Σ 前三季加权 × 各季天数) ÷ 第四季天数，"
      "与第三季相差不超过 10% 才采用（10-K 的全年数已按拆股追溯调整而前三季未调时，先按整数拆股比例调整前三季）；"
      "该季亏损、或推导稀释低于推导基本时取推导基本（亏损季稀释 = 基本）；推导不可用时用同一份 10-K 的封面流通股数"
      "（基本，封面日在期末之后），与第三季相差不超过 25% 才采用；filed 取 10-K 与所用各季申报日的较晚者。")
    mrows = qq14[qq14["diluted_shares_basis"] == "无"]
    first_px = pd.read_csv(REFRESH_PRICES, usecols=["date", "ticker"], parse_dates=["date"]).groupby("ticker")["date"].min()
    parts = []
    for t, g in mrows.groupby("ticker"):
        why = []
        pre = g[pd.to_datetime(g["period_end"]) < first_px.get(t, pd.Timestamp("1900-01-01"))]
        if len(pre):
            why.append("上市前 " + "、".join(map(str, pre["period_end"])))
        rest = g.drop(pre.index)
        if len(rest):
            src = "；".join(sorted({x for v in rest["sources"].dropna() for x in str(v).split("；")}))
            why.append("、".join(map(str, rest["period_end"])) + f"（该季来源：{src}，不含稀释股数或 EPS）")
        parts.append(f"{t}：" + "；".join(why))
    a(f"- {len(TARGETS)} 只研究对象 2021-07 以来仍没有 diluted_shares 的季度：" + ("；".join(parts) if parts else "无")
      + "。V1 用股数算历史市值时，这些季度应按相邻季度或封面股数处理并注明。")
    a("- 推算股数（加权稀释股数缺失、净利润与稀释 EPS 都有的期间补 净利润 ÷ 稀释 EPS，"
      f"|EPS| ≥ {IMPLIED_MIN_EPS}，四舍五入误差 ≤ 1%）：" + ("；".join(f"{t}：{'；'.join(n)}" for t, n in IMPLIED_NOTES.items()) or "无") + "。")
    sp = stock_splits()
    a(f"- 拆股（`data/cc14/valuation/splits.csv`，由 `{REFRESH_PRICES.relative_to(ROOT)}` 的 close_raw ÷ close 跳变识别）："
      + "；".join(f"{r.ticker} {r.ex_date} {r.kind}" for r in sp.itertuples()) + "。"
      "每份申报里的股数是申报当时的股本口径（拆股后申报的会追溯调整，拆股前申报的不会）。按日期 d 算历史市值时，"
      f"股数 × Π（filed < 除权日 ≤ d 的拆股比例）再乘当日实际成交价 close_raw；或把股数换到 {ASOF_S} 口径"
      "（季度宽表 split_factor_to_asof、diluted_shares_asof_basis 两列）再乘只做拆股调整的 close。"
      "不处理时，从除权日到下一份申报之间的市值会按拆股比例被低估。")
    a("- 单位核查：每个稀释股数行与同期“净利润 ÷ 稀释 EPS”比较，相差约千倍的按申报人漏写 scale 处理："
      + ("；".join(f"{t}：{'；'.join(n)}" for t, n in SCALE_NOTES.items()) or "无") + "。")
    a("- 供 V1–V3 直接调用的函数：`ttm_asof(long, 代码, 项目, 日期)`、`instant_asof(...)`、`debt_asof(...)`，"
      "只用 filed ≤ 日期的版本。")
    a("")
    a("## 2. 来源与访问方式")
    a("")
    nsec = len([k for k in secm["files"] if k != "company_tickers.json"])
    a(f"- SEC EDGAR：companyfacts、submissions 与补缺原文共 {nsec} 个文件，存于 `data/cc14/valuation/raw/sec/`，"
      f"清单 `_manifest.json` 记 URL、取回时间、sha256。请求经 `src/cc_overvalued/options/sec_client.py`（运行时把存档目录指向本目录），"
      f"User-Agent 为 `{secm.get('user_agent', '')}`，邮箱只在内存中，不写进任何输出。")
    a(f"- yfinance {man.get('yfinance_version', '')}：info、revenue_estimate、earnings_estimate、analyst_price_targets、"
      f"growth_estimates、eps_trend、季度与年度三表、日线，存于 `{d.relative_to(ROOT)}/`，"
      f"取回时间 {man.get('started_at_utc')} 至 {man.get('finished_at_utc')}（UTC），逐文件时间见该目录 `_manifest.json`。"
      "yfinance 1.x 默认通过 curl_cffi 以浏览器指纹访问 Yahoo（库的默认行为，与项目既有用法相同），本脚本没有另设 User-Agent；"
      "是否符合数据源规定须在法务确认时一并说明。")
    a(f"- NBIS 季度数：`{NBIS_OTHER.relative_to(ROOT)}`；历史季度只读继承，最新季度取官方业绩稿，见本期 `nbis_latest.json` 的来源和校验。")
    a("- TSM 季度数：" + "；".join(TSM_NOTES) + f"。{TSM_6K_START.date()} 之后的期间只用 6-K（台湾金管会认可的 IFRS），"
      "不用 20-F 的 companyfacts（IASB 版 IFRS，净利润与 6-K 不同）；yfinance 只补 6-K 缺的格。损益首次可见日为业绩新闻稿日，"
      "现金流与资产负债表为季度财报 6-K 日（约晚一个月）。")
    a("- HBM 季度数：" + "；".join(HBM_NOTES) + "。与 40-F 同为 IASB 版 IFRS、美元；yfinance 只补 6-K 缺的格。")
    a("")
    a("## 3. 覆盖")
    a("")
    a("| 代码 | 组 | 季度行数 | 最早季末 | 最近季末 | TTM 方法 | TTM 缺项 | 营收预期分析师数（FY0/FY1） | 目标价分析师数 | 季度主要来源 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for r in snap.itertuples(index=False):
        g = qw[qw["ticker"] == r.ticker]
        srcs = sorted({s for x in g["sources"].dropna() for s in x.split("；")})
        a(f"| {r.ticker} | {'研究对象' if r.group == '18' else '同业'} | {len(g)} | "
          f"{g['period_end'].min() if len(g) else '无'} | {g['period_end'].max() if len(g) else '无'} | {r.ttm_method} | "
          f"{r.ttm_missing or '无'} | {fmt(r.rev_n_fy0, 0)}/{fmt(r.rev_n_fy1, 0)} | {fmt(r.pt_n_analysts, 0)} | "
          f"{'；'.join(srcs)} |")
    a("")
    short = [f"{r.ticker}（{len(qw[qw['ticker'] == r.ticker])} 季）" for r in snap.itertuples()
             if len(qw[qw["ticker"] == r.ticker]) < 20]
    a(f"- 2019 年以来季度不足 20 个（V1 的五年窗口不满）：{'、'.join(short) if short else '无'}。")
    a("")
    a("## 4. 特殊处理（逐条由数据生成）")
    a("")
    a("### 4.1 财年")
    a("")
    odd = snap[snap["fy0_end"].astype(str).str[5:7] != "12"]
    a(f"财年不在 12 月结束的名字（yfinance 的 FY0 = 当前未报财年；NTM = w·FY0 + (1 − w)·FY1，w = (FY0 末 − {ASOF_S})/365）：")
    a("")
    a("| 代码 | FY0 结束 | w | FY0 营收的上年实际（yfinance） | SEC 最近全年营收 | 差 |")
    a("|---|---|---|---|---|---|")
    for r in odd.itertuples(index=False):
        a(f"| {r.ticker} | {r.fy0_end} | {fmt(r.w_fy0, 3)} | {fmt(r.rev_fy0_year_ago, 3, big=True)} 十亿 | "
          f"{fmt(r.sec_last_fy_revenue, 3, big=True)} 十亿（{r.sec_last_fy_end}） | {fmt(r.fy0_year_ago_check, 2, pct=True)} |")
    a("")
    nofy = snap[snap["sec_last_fy_revenue"].isna()]
    a("SEC companyfacts 没有 FY0 上一财年全年营收（无法核对）：" + ("、".join(nofy["ticker"]) if len(nofy) else "无") + "。")
    a("")
    chk = snap[snap["fy0_year_ago_check"].abs() > 0.02]
    a("全部 29 只中，yfinance FY0 的“上年实际”与 SEC 最近全年营收相差超过 2% 的："
      + ("、".join(f"{r.ticker}（{fmt(r.fy0_year_ago_check, 2, pct=True)}）" for r in chk.itertuples()) if len(chk) else "无")
      + "。差异来自 FY0 是否已滚动、或口径（如持续经营重述）不同，使用 NTM 前应逐只核对。")
    a("")
    a("### 4.2 币种")
    a("")
    for t, u in cf_units.items():
        a(f"- {t}：companyfacts 营收标签的单位为 {', '.join(u)}。")
    tsm = snap[snap["ticker"] == "TSM"].iloc[0]
    a(f"- TSM 的财务数字为新台币，按 {ASOF_D} 的 Yahoo TWD=X 收盘 {fmt(1 / tsm.fx_usd_per_fin, 4)} 新台币/美元 换算为美元"
      "（snapshot 中 TSM 的 TTM、现金、债务、营收预期都已换算）；TSM 的 EPS 预期为每 ADS 美元口径（yfinance），与 ADS 价格直接相除。")
    a("- HBM 按 companyfacts 单位与 yfinance financialCurrency 核实为美元。")
    fxl = pd.read_csv(d / f"{TW_FX_KEY}.csv", index_col=0, parse_dates=True)
    twl = pd.read_csv(d / f"{TW_PRICE_KEY}.csv", index_col=0, parse_dates=True)
    fx_c = tw_fx_clean(d)
    qt = qw[qw["currency"] == "TWD"]
    a(f"- 逐日汇率：存档 Yahoo TWD=X 日线 {fxl.index.min().date()} 至 {fxl.index.max().date()}（{len(fxl)} 行）与 2330.TW 日线 "
      f"{twl.index.min().date()} 至 {twl.index.max().date()}（{len(twl)} 行），都在 `{d.relative_to(ROOT)}`。"
      f"汇率区间 {fmt(fx_c.min(), 2)} 至 {fmt(fx_c.max(), 2)} 新台币/美元，按单一时点汇率换算历史数字会产生这一幅度内的偏差。"
      "汇率只有 Yahoo 一个来源，没有与第二来源逐日核对。")
    a(f"- 汇率坏点（单日尖刺：对前后两日都跳 {FX_SPIKE:.0%} 以上、方向相反、前后两日相差不到 {FX_SPIKE_REVERT:.1%}；"
      f"或收盘越出当日高低区间 {FX_OOR:.2%} 以上），改用前一有效收盘："
      + ("、".join(f"{x['date']}（{x['rule']}；收盘 {fmt(x['close'], 3)}，前一日 {fmt(x['prev'], 3)}，后一日 {fmt(x['next'], 3)}，"
                   f"区间 {fmt(x['low'], 3)} 至 {fmt(x['high'], 3)}）" for x in FX_FLAGS) if FX_FLAGS else "无") + "。")
    a(f"- 季度宽表加了 fx_fin_per_usd_end、fx_fin_per_usd_filed 两列（报告币种/美元，取期末与 filed 日及之前最近的有效收盘；美元报告记 1）。"
      f"TSM 共 {len(qt)} 季，filed 日汇率区间 {fmt(qt['fx_fin_per_usd_filed'].min(), 2)} 至 {fmt(qt['fx_fin_per_usd_filed'].max(), 2)}。")
    a("- V1 对 TSM 的口径：全部用新台币。历史市值 = 普通股数（季度宽表 diluted_shares，普通股口径，不是 ADS）× 2330.TW 收盘（"
      "`tsm_local_daily.csv` 的 tw_close_twd，按日期取），财务数字保持新台币，比率不需要汇率，也不含 ADR 溢价。"
      "若要用 ADS 价格对照，须用同一日期的汇率（tsm_local_daily.csv 的 twd_per_usd，或季度宽表的 fx_fin_per_usd_filed）把新台币换成美元，"
      f"不能全部按 {ASOF_S} 的汇率换算。")
    a("")
    a("### 4.3 股数与股类")
    a("")
    a(f"- TSM：1 ADS = {TSM_ADS_RATIO} 股普通股；SEC 封面普通股数 ÷ {TSM_ADS_RATIO} 得 ADS 当量，与 ADS 价格相乘得市值（`mktcap`、`ev` 等主列）。")
    a(f"- TSM 的 ADR 溢价：ADS 价格高于按台股折算的价格。{ASOF_S}：2330.TW 收盘 {fmt(tsm.price_local, 2)} 新台币 × {TSM_ADS_RATIO} ÷ "
      f"{fmt(tsm.fx_local_per_usd, 4)} = 每 ADS 当量 {fmt(tsm.price_local_usd_per_unit, 2)} 美元，ADS 收盘 {fmt(tsm.price, 2)}，"
      f"溢价 {fmt(tsm.adr_premium, 1, pct=True)}（对数 {fmt(tsm.ln_adr_premium, 3)}）。台股收盘早于美股开盘，"
      f"改用前一美股交易日的 ADS 收盘，溢价为 {fmt(tsm.adr_premium_prev_us, 1, pct=True)}。")
    if tld is not None and len(tld):
        sd = tld[tld["same_day"]].copy()
        sd["y"] = pd.to_datetime(sd["date"]).dt.year
        yr = sd.groupby("y")["adr_premium"].agg(["min", "median", "max"])
        a("- 同日（三者都是当日值）ADR 溢价的年度分布（`tsm_local_daily.csv`）：" + "；".join(
            f"{y} 年 {fmt(r['min'], 1, pct=True)} / {fmt(r['median'], 1, pct=True)} / {fmt(r['max'], 1, pct=True)}"
            for y, r in yr.iterrows()) + "（最小 / 中位 / 最大）。溢价随时间变化，按 ADS 价格算的历史倍数会混入溢价的变化。")
    a(f"- 按台股价算：市值 {fmt(tsm.mktcap_local, 1, big=True)} 十亿美元（ADS 口径 {fmt(tsm.mktcap, 1, big=True)}），"
      f"EV {fmt(tsm.ev_local, 1, big=True)} 十亿（ADS 口径 {fmt(tsm.ev, 1, big=True)}），EV/TTM 营收 {fmt(tsm.ev_sales_ttm_local, 2)}"
      f"（{fmt(tsm.ev_sales_ttm, 2)}），EV/NTM 营收 {fmt(tsm.ev_ntm_sales_local, 2)}（{fmt(tsm.ev_ntm_sales, 2)}），"
      f"TTM P/E {fmt(tsm.pe_ttm_local, 1)}（{fmt(tsm.pe_ttm, 1)}），NTM P/E {fmt(tsm.pe_ntm_local, 1)}（{fmt(tsm.pe_ntm, 1)}）。")
    a("- 口径：snapshot 的 `_local` 列（price_local、mktcap_local、ev_local、ev_ifc_local、ev_sales_ttm_local、ev_ntm_sales_local、"
      "pe_ttm_local、pe_ntm_local）是主上市地价格口径。TSM 用台股价（不含 ADR 溢价），其余 28 只与同名主列相同。"
      "V1–V3 的估值倍数用 `_local` 列；TSM 的 ADS 口径主列只作对照。期权的行权价、权利金与现价比较仍用 ADS 价格（price）。")
    multi = snap[snap["shares_sec_classes"] > 1]
    a("- 多股类（companyfacts 不含按股类的封面股数，取该申报 R1.htm 封面页各股类相加）："
      + "、".join(f"{r.ticker}（{int(r.shares_sec_classes)} 类，合计 {fmt(r.shares_sec / 1e6, 1)} 百万股，{r.shares_sec_date}）"
                 for r in multi.itertuples()) + "。")
    a("- 规则：股数以一手申报为准。基数 = 最近定期报告封面股数（外国申报人的年报封面超过 120 天时，改用其后最近一份 6-K "
      "中期财务报表股本附注的期末股数）；封面日之后的申报逐份取回原文分类，只有“包销发行普通股、原文给出股数与净募资”的一类"
      "做备考调整：股数加发行股数（超额配售权以 8-K 原文确认全额行使时一并计入），现金加净募资。其余类别（储架注册、"
      "按市价发行计划、债券发行、转售登记、收购对价、认股权证、可转债交换）只列出，不调整。")
    a("- yfinance 只作核对：单一股类名字的 sharesOutstanding 与 impliedSharesOutstanding 是同一来源，算一个。")
    fi = snap[snap["shares_sec_source"].astype(str).str.startswith("6-K")]
    for r in fi.itertuples(index=False):
        a(f"- {r.ticker}：{r.shares_sec_source}。")
    adj = snap[snap["proforma_shares_added"] > 0]
    for r in adj.itertuples(index=False):
        a(f"- {r.ticker} 备考调整：股数 {fmt(r.shares_sec / 1e6, 1)} 百万 + {fmt(r.proforma_shares_added / 1e6, 1)} 百万 = "
          f"{fmt(r.shares_used / 1e6, 1)} 百万；现金 {fmt(r.cash_reported, 2, big=True)} 十亿 + 净募资 "
          f"{fmt(r.proforma_cash_added, 2, big=True)} 十亿（{r.shares_basis}）。与 yfinance 股数之差 "
          f"{fmt(r.shares_diff_yf_vs_used, 2, pct=True)}。")
    a("")
    a("封面日之后的申报（全部 29 只；明细 `data/cc14/valuation/post_cover_events.csv`）：")
    a("")
    a("| 代码 | 日期 | 表格 | accession | 分类 | 是否调整 |")
    a("|---|---|---|---|---|---|")
    for e in EVENTS:
        a(f"| {e['ticker']} | {e['date']} | {e['form']} | {e['accn']} | {e['kind']}{('；' + e['note']) if e['note'] else ''} | "
          f"{'是' if e['adjust'] else '否'} |")
    a("")
    dd = snap[snap["shares_diff_yf_vs_used"].abs() > 0.02]
    a("采用股数与 yfinance 隐含股数相差超过 2% 的：" + ("、".join(
        f"{r.ticker}（{fmt(r.shares_diff_yf_vs_used, 2, pct=True)}；yfinance {fmt(r.shares_yf / 1e6, 1)} 百万，"
        f"采用 {fmt(r.shares_used / 1e6, 1)} 百万）" for r in dd.itertuples()) if len(dd) else "无") + "。"
        + "差异的可能来源见 §4.6（yfinance 的隐含股数可能含可转换优先股）。")
    a("")
    a("### 4.4 SEC companyfacts 以外的补缺")
    a("")
    for t, ns in GAP_NOTES.items():
        a(f"- {t}：{'；'.join(ns)}。")
    mu = long[(long["ticker"] == "MU") & long["source"].str.contains("8-K", na=False) & (long["period"] == "Q")]
    if len(mu):
        a(f"- MU：FQ4-26（{mu['start'].min().date()} 至 {mu['end'].max().date()}）的 10-K 在 {ASOF_S} 前未申报，"
          f"取 2026-09-30 的 8-K 附件 99.1（新闻稿）的季度列；该季 D&A 由新闻稿全年数减 10-Q 九个月数推出。")
    cb = long[(long["ticker"] == "CBRS") & long["source"].str.contains("424B4", na=False)]
    if len(cb):
        a(f"- CBRS：上市前季度（{cb['end'].min().date()} 至 {cb[cb['period'] == 'Q']['end'].max().date()}）"
          "的营收、成本、毛利、营业亏损、净利润与 FY2025 的现金流取 424B4 招股书；filed 记为 424B4 日期。")
    nb = long[(long["ticker"] == "NBIS") & long["source"].str.contains("另一会话", na=False)]
    if len(nb):
        a(f"- NBIS：{nb['end'].min().date()} 至 {nb['end'].max().date()} 的季度数取另一会话从 6-K 新闻稿解析的结果（持续经营口径）。"
          "其中较早几季是次年新闻稿里的重述值，filed 取该新闻稿日期（比首次公布晚），首次公布日记在 form 列。"
          "毛利 = 营收 − 营业成本（NBIS 的营业成本不含折旧摊销）。20-F 只有全年 XBRL。")
    for t in ("HBM", "TSM"):
        h = long[(long["ticker"] == t) & (long["form"] == "6-K") & (long["period"] == "Q") & (long["item"] == "revenue")]
        y = long[(long["ticker"] == t) & (long["form"] == "yfinance")]
        if len(h):
            a(f"- {t}：季度数（{h['end'].min().date()} 至 {h['end'].max().date()}）取 6-K 原文（见 §2）；"
              + (f"yfinance 只补了 {len(y)} 个格（{'、'.join(sorted(set(y['item'])))}）。" if len(y) else "没有用 yfinance 补格。"))
    if fills:
        a("- yfinance 补 SEC 缺项（SEC 某季没有该标签）：" + "；".join(f"{t}：{', '.join(n)}" for t, n in fills.items()) + "。")
    a("")
    a("### 4.5 债务、现金与 EV")
    a("")
    a("- 债务不含经营租赁。同一期末的几种拆分：c1 = 非流动 + 流动（+ 短期借款、商业票据），c2 = LongTermDebt + 短期借款 + 商业票据，"
      "c3 = 长短期合计标签。短期借款或商业票据与流动债务数值相同（相差 ≤ 0.5%）时视为同一笔重复打标签，不另加；取 c1、c2 的较大者，"
      "有 c3 时以 c3 封顶。现金含短期投资，不含长期有价证券。EV = 市值 + 债务 − 现金 − 短期投资 + 少数股东权益。")
    a("- 短期投资只取债务类（现金管理）投资，标签依次为 " + "、".join(STOCK_TAGS["us-gaap"]["st_investments"])
      + "（ifrs-full：" + "、".join(STOCK_TAGS["ifrs-full"]["st_investments"]) + "）；个别公司追加："
      + "；".join(f"{k} {'、'.join(v['st_investments'])}" for k, v in STOCK_TAG_EXTRA.items())
      + "（KLAC 报表行为自定义标签，companyfacts 不收录，取其中的债务证券合计）。以公允价值计量的权益证券（多为战略持股）"
      "列为 eq_securities_fvni，不计入现金类与净债务。")
    eqs = snap[snap["eq_securities_fvni"].fillna(0) > 0]
    a("- eq_securities_fvni 大于 0 的（未计入净债务；若计入，EV 相应减少）：" + ("、".join(
        f"{r.ticker}（{fmt(r.eq_securities_fvni, 3, big=True)} 十亿，占市值 {fmt(r.eq_securities_fvni / r.mktcap, 1, pct=True)}）"
        for r in eqs.itertuples()) if len(eqs) else "无") + "。")
    a("- 现金 + 短期投资与 yfinance 同一期末的现金类合计（Cash Cash Equivalents And Short Term Investments；季度表没有该期末时用"
      " info.totalCash）核对：相差 10% 以上且差额超过市值 1% 时，yfinance 较高而差额与 eq_securities_fvni 相符（±10%）的按口径不计入；"
      "其余 yfinance 较高的改用 yfinance 的 Other Short Term Investments；SEC 较高的保留 SEC 并标注。")
    cf_ = snap[snap["cash_sec_vs_yf"].abs() > 0.10]
    a("- 与 yfinance 相差超过 10% 的（不论金额大小）：" + ("、".join(
        f"{r.ticker}（SEC 现金 + 短期投资 {fmt((r.cash_reported + r.st_investments_sec if pd.notna(r.st_investments_sec) else r.cash_reported) / 1e6, 1)} 百万，"
        f"yfinance {fmt(r.cash_yf_total / 1e6, 1)} 百万，{fmt(r.cash_sec_vs_yf, 1, pct=True)}；{r.cash_method}）"
        for r in cf_.itertuples()) if len(cf_) else "无") + "。yfinance 无同一期末现金类合计的："
      + ("、".join(snap[snap["cash_yf_total"].isna()]["ticker"]) or "无") + "。")
    chg = snap[snap["cash_method"].str.contains("改用 yfinance", na=False)]
    a("- 按此规则改用 yfinance 短期投资的：" + ("、".join(
        f"{r.ticker}（SEC {fmt(0.0 if pd.isna(r.st_investments_sec) else r.st_investments_sec, 3, big=True)} 十亿，"
        f"采用 {fmt(r.st_investments, 3, big=True)} 十亿）" for r in chg.itertuples()) if len(chg) else "无") + "。")
    a("- 快照中短期投资缺失按 0 计、而此前 400 天内有值的：" + ("、".join(
        f"{g['ticker']}（{g['bs_end']}，上一期 {g['prev_end']} 为 {fmt(g['prev_val'], 3, big=True)} 十亿）" for g in STI_GAPS)
        if STI_GAPS else "无") + "。")
    hg = sti_history_gaps(qw)
    a("- 季度表中短期投资由有值变为缺失（上一季大于 0、本季缺失）的季末（括号内为上一季、下一季的值，百万）：" + ("；".join(
        f"{r.ticker} {r.period_end}（{fmt(r.prev_val / 1e6, 1)}、{fmt(r.next_val / 1e6, 1) if pd.notna(r.next_val) else '空'}）"
        for r in hg.itertuples()) if len(hg) else "无")
      + "。未能确认数值（yfinance 没有同期数可作线索，或原申报实例中找不到同值），可能是该季已无短期投资（报表不再列该行），也可能是未能识别的自定义标签；"
      "这些季末在 fundamentals_quarterly.csv 中为空，用于 EV 序列时须按 0 计或剔除，并在结果中注明。")
    a("- 原定期报告用自定义标签、后续申报比较期才出现标准标签的短期投资：在原申报的 XBRL 实例中找到同一期末、数值相同的事实后，"
      "按原申报日补上（数值相同的事实：无维度事实，或同一标签、同一组维度轴的明细之和；上一季有值而本季没有任何版本的，"
      "以 yfinance 同期 Other Short Term Investments 为线索在原申报实例中找同值；fundamentals_long.csv 的 derived 列注明）：" + ("、".join(
        f"{b['ticker']} {b['end']}（{fmt(b['val'], 3, big=True)} 十亿，{b['tag']}，{b['accn']}，{b['filed']}）" for b in CUSTOM_BACKFILL)
        if CUSTOM_BACKFILL else "无") + "。")
    dup = snap[snap["debt_method"].str.contains("未重复相加", na=False)]
    a("- 重复标签被识别、未重复相加的：" + ("、".join(f"{r.ticker}（债务 {fmt(r.debt / 1e6, 1)} 百万）" for r in dup.itertuples())
                                   if len(dup) else "无") + "。")
    cap = snap[snap["debt_method"].str.startswith("c3（", na=False)]
    a("- 以 c3 封顶的：" + ("、".join(r.ticker for r in cap.itertuples()) if len(cap) else "无") + "。")
    a(f"- 某期末在当时（季度表取该季数字全部可见之日，快照取 {ASOF_S}）可见的申报中没有任何债务标签时，债务记为空（"
      + NO_DEBT_TAG + f"），不记 0；只有发行人在至 {ASOF_S} 的全部申报中从未打过债务标签时才记 0，显式申报为 0 的照常计 0。"
      "非流动债务标签另含 UnsecuredLongTermDebt，流动债务另含 UnsecuredDebtCurrent（优先级最低；ADI 在 FY2019 至 FY2022 的报表行用这两个标签）。")
    nev = sorted(set(qw.loc[qw["debt_method"] == NEVER_DEBT_TAG, "ticker"]) | set(snap.loc[snap["debt_method"] == NEVER_DEBT_TAG, "ticker"]))
    a("- 从未打过债务标签、按 0 计的：" + ("、".join(nev) if nev else "无") + "。")
    nq = qw[qw["debt_method"] == NO_DEBT_TAG]
    def _late(r):
        return (f"{pd.Timestamp(r.period_end).date()}（后续申报 {r.debt_late_filed} 首次可见 {fmt(r.debt_late_visible / 1e6, 1)} 百万）"
                if pd.notna(r.debt_late_visible) else f"{pd.Timestamp(r.period_end).date()}（至 {ASOF_S} 的申报中仍无）")
    a("- fundamentals_quarterly.csv 中债务因此为空的季末（括号内为同一期末在后续申报中首次可见的债务，列 debt_late_visible、debt_late_filed；"
      "季度表没有现金的季末本来就不算债务，不在此列）：" + ("；".join(
          f"{t}：" + "、".join(_late(r) for r in g.itertuples()) for t, g in nq.groupby("ticker")) if len(nq) else "无") + "。"
      "valuation.py 的 V1 历史序列直接调用 debt_asof，这些期末的 EV 为空，是否剔除或改用后续可见值由估值阶段决定。")
    ns = snap[snap["debt_method"].str.startswith(NO_DEBT_TAG, na=False)]
    a(f"- 快照（{ASOF_S}）中债务没有可见标签的：" + ("、".join(f"{r.ticker}（{r.debt_method}）" for r in ns.itertuples()) if len(ns) else "无") + "。")
    a("- 与 yfinance（长期债务 + 流动债务，不含租赁）两个方向都核对：相差 10% 以上且超过市值 1% 时，yfinance 较高则改用 yfinance"
      "（SEC 标准标签不全），SEC 较高则取与 yfinance 相差 ≤ 2% 的 SEC 拆分，没有则保留 SEC 并标注。")
    fl = snap[snap["debt_sec_vs_yf"].abs() > 0.10]
    a("- SEC 标签合计与 yfinance 相差超过 10% 的（不论金额大小）：" + ("、".join(
        f"{r.ticker}（SEC {fmt(r.debt_sec / 1e6, 1)} 百万，yfinance {fmt(r.debt_yf_ex_lease / 1e6, 1)} 百万，"
        f"{fmt(r.debt_sec_vs_yf, 1, pct=True)}；采用 {fmt(r.debt / 1e6, 1)} 百万）" for r in fl.itertuples()) if len(fl) else "无")
      + "。yfinance 缺该期末数的：" + ("、".join(snap[snap["debt_yf_ex_lease"].isna()]["ticker"]) or "无") + "。")
    sw = snap[snap["debt_method"].str.contains("yfinance", na=False)]
    a("- 按此规则改动的：" + ("、".join(f"{r.ticker}（SEC 标签合计 {fmt(r.debt_sec, 3, big=True)} 十亿，yfinance "
                                  f"{fmt(r.debt_yf_ex_lease, 3, big=True)} 十亿，采用 {fmt(r.debt, 3, big=True)} 十亿；{r.debt_method}）"
                                  for r in sw.itertuples()) if len(sw) else "无") + "。")
    big = snap[(snap["ev_yf"].notna()) & ((snap["ev"] / snap["ev_yf"] - 1).abs() > 0.03)]
    a("- 与 yfinance enterpriseValue 相差超过 3% 的："
      + ("、".join(f"{r.ticker}（本表 {fmt(r.ev, 1, big=True)} 十亿，yfinance {fmt(r.ev_yf, 1, big=True)} 十亿，"
                  f"少数股东权益 {fmt(r.nci, 1, big=True)} 十亿，债务 {fmt(r.debt, 1, big=True)} 十亿）" for r in big.itertuples())
         if len(big) else "无") + "。yfinance 的债务含租赁负债、EV 不加少数股东权益。")
    a("")
    a("### 4.6 稀释股数与转股口径（if-converted）的 EV 变体")
    a("")
    a("- snapshot 的 `ev` 用基本股数（封面）× 价格，可转债按账面值留在债务里，可转换优先股不计。价内的可转债与可转换优先股"
      "在经济上是股权，`ev_ifc` 把它们按转换后计入：")
    a("  - shares_ifc = 采用股数 + 股权激励增量 + 价内可转债的可转股数 + 可转换优先股的转换股数；mktcap_ifc = 价格 × shares_ifc；")
    a("  - ev_ifc = mktcap_ifc + 净债务 − 价内可转债账面值 + 少数股东权益 + 转换条款未识别的优先股（按清算优先额或账面值）。")
    a(f"  - 价内 = {ASOF_S} 收盘价高于转股价。转股价、本金、可转股数、账面值取自最新定期报告 XBRL 实例的 DebtInstrumentAxis 维度事实；"
      "净股结算（本金付现金、超出部分给股票）与全额转股在 EV 上相同（本金 + 价差股数 × 价格 = 可转股数 × 价格）。")
    a(f"  - 可转股数 = 本金 ÷ 转股价；缺转股价时 = 本金 × 转换比例 ÷ 比例的本金单位（比例 < 1 按每 1 美元，否则按每 1000 美元）。"
      "转换比例标签与 XBRL 的可转股数标签"
      f"（DebtInstrumentConvertibleNumberOfSharesAvailableForConversion）在有转股价时只作核对：与之相差超过 {CONV_TOL:.0%} 时不采用，"
      "差额写在明细表的“依据”列（有的公司用该标签申报含整体补偿调整的最大可发行股数）。")
    a("  - 股权激励增量：最近 400 天内、净利润为正且有基本股数的季度申报的 IncrementalCommonSharesAttributableToShareBasedPaymentArrangements；"
      "本股有可转债或优先股、而同期没有单列它们的增量标签时，该标签可能混入可转债（如 WDC 的 EPS 附注写明“RSUs、PSUs、ESPP 与可转债”合计），"
      "此时不计入并标注；无可转债与优先股、又没有该标签时用 稀释 − 基本。")
    a(f"- shares_diluted_latest：filed ≤ {ASOF_S}、净利润为正的最近一个季度的加权稀释股数（季度在拆股前时按整数拆股比例换算），"
      "附期末日与口径。")
    a("")
    a("| 代码 | 采用股数（百万） | 最近正盈利季稀释（百万，季末） | 股权激励增量（百万） | 价内可转股数（百万） | 价内可转债账面值（十亿） | "
      "优先股转换股数（百万） | 优先股按金额计入（十亿） | ev（十亿） | ev_ifc（十亿） | 差 | EV/NTM 营收：ev → ev_ifc |")
    a("|---|---|---|---|---|---|---|---|---|---|---|---|")
    show = snap[(snap["group"] == "18") | (snap["ev_ifc_vs_ev"].abs() > 0.02)]
    for r in show.itertuples(index=False):
        a(f"| {r.ticker} | {fmt(r.shares_used / 1e6, 1)} | "
          f"{fmt(r.shares_diluted_latest / 1e6, 1) + '（' + str(r.shares_diluted_latest_end) + '）' if pd.notna(r.shares_diluted_latest) else '无正盈利季度'} | "
          f"{fmt(r.incr_awards_shares / 1e6, 1)} | {fmt(r.conv_itm_shares / 1e6, 2)} | {fmt(r.conv_itm_carrying, 3, big=True)} | "
          f"{fmt(r.pref_asconv_shares / 1e6, 2) if pd.notna(r.pref_asconv_shares) else '未识别'} | {fmt(r.pref_claim_value, 3, big=True)} | "
          f"{fmt(r.ev, 2, big=True)} | {fmt(r.ev_ifc, 2, big=True)} | {fmt(r.ev_ifc_vs_ev, 2, pct=True)} | "
          f"{fmt(r.ev_ntm_sales, 2)} → {fmt(r.ev_ntm_sales_ifc, 2)} |")
    a("")
    a("（表中列出 18 只研究对象，以及同业中 ev_ifc 与 ev 相差超过 2% 的名字。）")
    a("")
    conv = pd.concat(CONVS, ignore_index=True) if CONVS else pd.DataFrame()
    if len(conv):
        a("可转债明细（`data/cc14/valuation/convertibles.csv`）：")
        a("")
        a("| 代码 | 债券 | 状态 | 本金（百万） | 账面值（百万） | 转股价 | 可转股数（百万） | capped call 行权价 / 上限价 | 依据 | 价内 |")
        a("|---|---|---|---|---|---|---|---|---|---|")
        for r in conv.itertuples(index=False):
            cc = f"{fmt(r.cc_strike, 2)} / {fmt(r.cc_cap, 2)}" if pd.notna(r.cc_strike) or pd.notna(r.cc_cap) else "无"
            a(f"| {r.ticker} | {r.instrument} | {r.status} | {fmt(r.principal / 1e6, 1)} | {fmt(r.carrying / 1e6, 1)} | "
              f"{fmt(r.conv_price, 2) if pd.notna(r.conv_price) else '未识别'} | "
              f"{fmt(r.conv_shares / 1e6, 3) if pd.notna(r.conv_shares) else '未识别'} | {cc} | {r.conv_basis} | "
              f"{('是' if r.itm else '否') if pd.notna(r.conv_price) else '未识别'} |")
        a("")
        a("“资产负债表日未偿还”的取自最新定期报告 XBRL 实例；该实例缺转股条款或面值时，按同一成员往前查最多 "
          f"{CONV_LOOKBACK_FILINGS} 份定期报告（依据列注明出处），仍找不到的列为“未识别”，按价外处理、账面值留在债务里。"
          "capped call（公司买入的上限看涨期权）在股价介于行权价与上限价之间时，经济上抵消转股带来的稀释；ev_ifc 不计这一抵消。")
        a("")
        post = conv[conv["status"].str.startswith("期后")]
        sn = snap.set_index("ticker")
        for r in post.itertuples(index=False):
            s_ = sn.loc[r.ticker]
            prem = r.conv_price / s_.price - 1
            a(f"- {r.ticker} 期后发行（{r.status[5:-1]}）：{r.instrument}，本金 {fmt(r.principal, 3, big=True)} 十亿，"
              f"转股价 {fmt(r.conv_price, 2)}，比 {ASOF_S} 收盘 {fmt(s_.price, 2)} 高 {fmt(prem, 1, pct=True)}；"
              f"{r.conv_basis}；capped call 上限价 {fmt(r.cc_cap, 2)}。"
              f"股价高于 {fmt(r.conv_price, 2)} 时全额转股的可转股数 {fmt(r.conv_shares / 1e6, 2)} 百万股，"
              f"占采用股数 {fmt(s_.shares_used / 1e6, 1)} 百万的 {fmt(r.conv_shares / s_.shares_used, 1, pct=True)}；"
              f"股价在 {fmt(r.cc_strike if pd.notna(r.cc_strike) else r.conv_price, 2)} 至 {fmt(r.cc_cap, 2)} 之间时 capped call 抵消这部分稀释，"
              f"高于 {fmt(r.cc_cap, 2)} 的部分不再抵消。")
        for t, g in post.groupby("ticker"):
            s_ = sn.loc[t]
            a(f"- {t} 备考（期后可转债，不含发行费用）：债务 +{fmt(s_.postbs_conv_principal, 3, big=True)} 十亿，"
              f"现金 +{fmt(s_.postbs_conv_net_cash, 3, big=True)} 十亿（净募资减 capped call 成本），"
              f"净债务 {fmt(s_.net_debt, 3, big=True)} → {fmt(s_.net_debt_proforma_postbs, 3, big=True)} 十亿，"
              f"EV {fmt(s_.ev, 2, big=True)} → {fmt(s_.ev_proforma_postbs, 2, big=True)} 十亿"
              f"（snapshot 的 net_debt_proforma_postbs、ev_proforma_postbs；`ev`、`ev_ifc` 仍按资产负债表日，不含这笔）。")
        if len(post):
            a("")
        a(f"期后可转债的识别范围：资产负债表日之后到 {ASOF_S} 的 8-K（3.02 项）原文；封面日之后的申报另见 §4.3 的表。")
        a("")
    pf = snap[snap["pref_shares"] > 0]
    a("优先股：" + ("；".join(f"{r.ticker}：{r.pref_basis}" for r in pf.itertuples()) if len(pf) else "无") + "。")
    a("")
    na = snap[snap["incr_awards_basis"].str.startswith("未计入", na=False) & (snap["group"] == "18")]
    a("18 只研究对象中股权激励增量未计入的：" + ("、".join(f"{r.ticker}（{r.incr_awards_basis}）" for r in na.itertuples())
                                 if len(na) else "无") + "。这些名字的 ev_ifc 偏低，偏低幅度约为该股稀释与基本之差中股权激励所占部分。")
    fr = [t for t in TARGETS if t in FOREIGN]
    a("外国申报人（" + "、".join(fr) + "）的可转债未逐只识别（20-F/40-F/6-K 没有可用的维度化 XBRL），ev_ifc 中按账面值留在债务里："
      + "、".join(f"{r.ticker} 债务 {fmt(r.debt, 2, big=True)} 十亿" for r in snap[snap["ticker"].isin(fr)].itertuples()) + "。")
    a("")
    a("V2、V3 用哪个口径由其负责人决定。两者的差别：`ev` 与 V1 的历史口径一致（历史各季无法逐期重建转股口径）；"
      "`ev_ifc` 把价内可转债与可转换优先股计为股权，与“现价下全部股权索取权”一致。差超过 2% 的名字见上表。")
    a("")
    a("## 5. 注意事项")
    a("")
    a(f"- 一致预期与目标价只有 {ASOF_D} 后的一个快照（yfinance 不提供历史），V4 不能按历史时点回测。EPS 预期多为非 GAAP 口径，"
      "与 TTM 的 GAAP 净利润不可直接比较。")
    neg = snap[(snap["ttm_net_income"] < 0) & (snap["ttm_op_income"] > 0)]
    a("- TTM 营业利润为正而净利润为负（P/E 不可算，多为营业外项目）："
      + ("、".join(f"{r.ticker}（营业利润 {fmt(r.ttm_op_income / 1e6, 1)} 百万，净利润 {fmt(r.ttm_net_income / 1e6, 1)} 百万）"
                  for r in neg.itertuples()) if len(neg) else "无") + "。")
    hi = snap[(snap["ttm_op_income"] > 0) & (snap["ttm_net_income"] >= NET_OVER_OP_MIN * snap["ttm_op_income"])]
    a(f"- TTM 净利润不低于营业利润 {NET_OVER_OP_MIN:g} 倍（正常情况下税后净利润低于营业利润，高出的部分来自营业外收益，"
      "如所持权益投资的公允价值变动、出售业务的收益；这类收益使 TTM P/E 偏低，V1 的 P/E 分位对这些名字应与 EV/Sales 一并看）："
      + ("、".join(f"{r.ticker}（营业利润 {fmt(r.ttm_op_income / 1e9, 1)} 十亿，净利润 {fmt(r.ttm_net_income / 1e9, 1)} 十亿，"
                  f"净利润 ÷ 营业利润 {fmt(r.ttm_net_income / r.ttm_op_income, 2)}，P/E {fmt(r.pe_ttm, 1)} 倍）"
                  for r in hi.itertuples()) if len(hi) else "无") + "。")
    lowe = snap[(snap["pe_ttm"] > 200)]
    a("- TTM P/E 超过 200 倍（净利润接近零）：" + ("、".join(f"{r.ticker}（{fmt(r.pe_ttm, 0)} 倍）" for r in lowe.itertuples())
                                          if len(lowe) else "无") + "。")
    nopt = snap[snap["pt_n_analysts"].fillna(0) < 5]
    a("- 目标价分析师少于 5 家：" + ("、".join(f"{r.ticker}（{fmt(r.pt_n_analysts, 0)}）" for r in nopt.itertuples())
                              if len(nopt) else "无") + "。")
    qq = qw.copy()
    qq["lag"] = (pd.to_datetime(qq["filed"]) - pd.to_datetime(qq["period_end"])).dt.days
    lag = qq[qq["lag"] > 120].groupby("ticker").agg(n=("lag", "size"), q0=("period_end", "min"),
                                                   q1=("period_end", "max"))
    a("- 季度数首次可见日比期末晚 120 天以上（上市前季度在招股书或次年比较列中才出现、申报主体变更、或首份报告只给全年）："
      + ("、".join(f"{t}（{r.n} 季，{r.q0} 至 {r.q1}）" for t, r in lag.iterrows()) if len(lag) else "无")
      + "。按时点取数时这些季度在 filed 之前不可见，V1 的历史分位应按 filed 取，不按期末取。")
    a(f"- 历史营收增速与利润率峰值描述“过去实际发生了什么”，用 {ASOF_S} 可见的最新版本（含重述），不是按当时时点；"
      "V1 的历史倍数分位才需要按 filed 取。不足五年的名字给最长可得区间（hist_rev_cagr_best 与 _span）。")
    for t, (bd, why) in BREAKS.items():
        r = snap[snap["ticker"] == t].iloc[0]
        a(f"- 结构断点 {t}：{bd}，{why}。增速与利润率峰值只用断点之后申报的数据（含新口径重述的比较期），"
          f"可得区间 {fmt(r.hist_rev_cagr_best_span, 2)} 年；V1 的本股历史分位跨越断点，须另行处理。")
    if len(xc):
        g = xc.groupby("ticker")["rel_diff"].apply(lambda s: s.abs().max())
        over = g[g > 0.005]
        a(f"- SEC 季度营收与 yfinance 的核对：{len(g)} 只、{len(xc)} 个季度，最大绝对相对差 {fmt(g.max(), 3, pct=True)}；"
          "超过 0.5% 的：" + ("、".join(f"{t}（{fmt(v, 2, pct=True)}）" for t, v in over.items()) if len(over) else "无")
          + "（明细 `research/cc14/sell/fund/crosscheck_yf_revenue.csv`）。")
    if xo is not None and len(xo):
        big = xo[(xo["diff_vs_rev"].abs() > 0.05) & xo["ticker"].isin(TARGETS)]
        a(f"- 营业利润与 yfinance 的核对（{xo['ticker'].nunique()} 只、{len(xo)} 个季度；明细 "
          "`research/cc14/sell/fund/crosscheck_yf_op_income.csv`）：yfinance 的 Operating Income 常剔除减值、减值转回、"
          "重估等项目，与申报的营业利润行口径不同。18 只研究对象中两者之差超过同季营收 5% 的："
          + ("；".join(f"{r.ticker} {r.period_end}（申报 {fmt(r.sec / 1e6, 1)}，yfinance {fmt(r.yf / 1e6, 1)}，百万报告币种）"
                       for r in big.itertuples()) if len(big) else "无")
          + "。V2 用营业利润率时，这些季度的一次性项目会抬高或压低 TTM 利润率。")
    a("")
    a("## 6. snapshot.csv 列说明")
    a("")
    for k, v in SNAP_DOC.items():
        a(f"- `{k}`：{v}")
    a("")
    return "\n".join(A) + "\n"


SNAP_DOC = {
    "price / price_source / price_yf": f"{ASOF_S} 收盘；有 {ASOF_S} 期权链的 18 只取链的 underlying_price，同业 11 只取 yfinance 日线",
    "shares_sec / shares_yf / shares_used / shares_basis": "SEC 封面股数（各股类相加）、yfinance 隐含股数、采用值与依据",
    "mktcap / ev / net_debt / debt / cash / st_investments / nci": "市值、企业价值与组成（美元）；bs_end 为资产负债表日",
    "ttm_*": "截至 ttm_end 的四季合计（美元）；ttm_method：sum4q / ltm / fy",
    "*_margin_ttm": "TTM 利润率（毛利、营业、净、FCF、EBITDA）",
    "ev_sales_ttm / pe_ttm": "EV/TTM 营收；市值/TTM 净利润（净利润 ≤ 0 记空）",
    "fy0_end / w_fy0 / rev_fy0 / rev_fy1 / rev_ntm": "yfinance 一致预期：当前未报财年末、权重、两年营收预期与 NTM 混合",
    "eps_fy0 / eps_fy1 / eps_ntm / pe_ntm": "EPS 一致预期（多为非 GAAP）与 NTM P/E",
    "ntm_rev_growth": "NTM 营收 ÷ TTM 营收 − 1",
    "fy1_rev_growth / yf_ltg": "FY1 ÷ FY0 − 1；yfinance 长期增速（LTG，常为空）",
    "hist_rev_cagr_5y / hist_rev_cagr_best": f"历史营收年复合增速：现 TTM 对五年前结束的 TTM（{ASOF_S} 可见的最新版本）；"
    "不足五年时按季度步长缩短，_span 为实际年数；break_date 非空的只用断点后申报的数据",
    "fcf_margin_peak / op_margin_peak": "2019 年以来各季末 TTM 利润率的峰值、所在季末、参与比较的季末数（同上口径）",
    "pt_mean / pt_median / pt_high / pt_low / pt_n_analysts": "yfinance 分析师目标价与家数；price_vs_pt_mean = 现价 ÷ 平均目标价 − 1",
    "yf_fetched_at_utc / yf_estimates_fetched_at_utc": "yfinance info 与预期的取回时间",
    "proforma_shares_added / proforma_cash_added / cash_reported": "封面日后包销发行的备考调整（股数、净募资）与调整前现金",
    "shares_diff_yf_vs_sec / shares_diff_yf_vs_used": "yfinance 隐含股数相对 SEC 封面、相对采用股数之差（只作核对）",
    "post_cover_filings": "封面日之后可能改变股数的申报及其分类（明细 post_cover_events.csv）",
    "debt_sec / debt_method / debt_yf_ex_lease / debt_sec_vs_yf": "SEC 债务、拆分方法与核对说明、yfinance 不含租赁的债务、两者之差",
    "st_investments_sec / eq_securities_fvni / cash_yf_total / cash_sec_vs_yf / cash_method":
    "SEC 短期投资（债务类，缺失为空）、以公允价值计量的权益证券（不计入净债务）、yfinance 同期现金类合计、"
    "（SEC 现金 + 短期投资）÷ yfinance − 1、短期投资取值与核对说明（§4.5）",
    "shares_diluted_latest / _end / _basis": "最近正盈利季度的加权稀释股数、季末、口径",
    "shares_basic_latest / dilution_quarter_end / dilution_latest": "最近 400 天内有基本股数的正盈利季度的基本股数、季末、稀释 ÷ 基本 − 1",
    "incr_awards_shares / incr_awards_basis": "计入 ev_ifc 的股权激励增量股数与依据",
    "conv_n / conv_itm_n / conv_itm_shares / conv_itm_carrying / conv_itm_value / conv_otm_principal":
    "可转债只数、价内只数、价内可转股数、价内账面值、价内转换价值、价外本金（明细 convertibles.csv）",
    "pref_shares / pref_asconv_shares / pref_claim_value / pref_basis": "优先股股数、转换后普通股数、条款未识别时按金额计入的值、依据",
    "shares_ifc / mktcap_ifc / ev_ifc / ev_ifc_vs_ev": "转股口径的股数、市值、EV 与相对 ev 之差（§4.6）",
    "ev_sales_ttm_ifc / ev_ntm_sales_ifc": "转股口径的 EV/TTM 营收、EV/NTM 营收",
    "price_local / price_local_ccy / price_local_date / fx_local_per_usd / price_local_usd_per_unit":
    "主上市地收盘价、币种、日期、汇率（当地币/美元）、折成每 ADS（或每股）美元；TSM 为 2330.TW，其余等于 price",
    "adr_premium / ln_adr_premium / adr_premium_prev_us": "TSM 的 ADR 溢价：ADS 收盘 ÷ 每 ADS 当量台股价 − 1、其对数、用前一美股交易日 ADS 收盘的同一比值；其余为空",
    "mktcap_local / ev_local / ev_ifc_local": "主上市地价格口径的市值、EV、转股口径 EV（TSM 不含 ADR 溢价；其余等于主列）",
    "ev_sales_ttm_local / ev_ntm_sales_local / pe_ttm_local / pe_ntm_local / local_basis": "主上市地价格口径的估值倍数与取值说明（V1–V3 用这一组）",
    "postbs_conv_n / postbs_conv_principal / postbs_conv_shares / postbs_conv_min_price / postbs_conv_itm_shares / postbs_conv_net_cash":
    "资产负债表日之后发行的可转债：只数、本金、可转股数、最低转股价、其中价内的可转股数、现金增加（净募资 − capped call 成本）",
    "net_debt_proforma_postbs / ev_proforma_postbs": "计入期后可转债的备考净债务与 EV（债务加本金，现金加净募资减 capped call 成本）",
}


def cf_revenue_units() -> dict:
    out = {}
    for t in ("HBM", "TSM", "NBIS"):
        cf = load_cf(t)
        units = set()
        for tax in ("ifrs-full", "us-gaap"):
            for tag in FLOW_TAGS.get(tax, {}).get("revenue", []):
                units |= set(cf["facts"].get(tax, {}).get(tag, {}).get("units", {}).keys())
        out[t] = sorted(units)
    return out


def write_outputs(long, fills, d: Path) -> dict:
    VAL.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    qw = add_fx_cols(quarterly_wide(long), d)
    snap = build_snapshot(long, d)
    tld = tsm_local_daily(d)
    xc = crosscheck_yf(long)
    xo = crosscheck_yf(long, "op_income")
    paths = {
        "long": VAL / "fundamentals_long.csv",
        "quarterly": VAL / "fundamentals_quarterly.csv",
        "snapshot": VAL / "snapshot.csv",
        "crosscheck": OUT_DIR / "crosscheck_yf_revenue.csv",
        "crosscheck_op": OUT_DIR / "crosscheck_yf_op_income.csv",
        "fund_md": OUT_DIR / "FUND.md",
    }
    lo = long.copy()
    for c in ["start", "end", "filed"]:
        lo[c] = pd.to_datetime(lo[c]).dt.date
    lo.to_csv(paths["long"], index=False, float_format="%.15g")
    qw.to_csv(paths["quarterly"], index=False, float_format="%.15g")
    snap.to_csv(paths["snapshot"], index=False, float_format="%.15g")
    xc.to_csv(paths["crosscheck"], index=False, float_format="%.15g")
    xo.to_csv(paths["crosscheck_op"], index=False, float_format="%.15g")
    paths["tsm_local_daily"] = VAL / "tsm_local_daily.csv"
    tld.to_csv(paths["tsm_local_daily"], index=False, float_format="%.10g")
    paths["splits"] = VAL / "splits.csv"
    stock_splits().to_csv(paths["splits"], index=False, float_format="%.15g")
    paths["events"] = VAL / "post_cover_events.csv"
    paths["convertibles"] = VAL / "convertibles.csv"
    pd.DataFrame(EVENTS).drop(columns=["conv"], errors="ignore").to_csv(paths["events"], index=False, float_format="%.15g")
    (pd.concat(CONVS, ignore_index=True) if CONVS else pd.DataFrame()).to_csv(paths["convertibles"], index=False,
                                                                              float_format="%.15g")
    paths["fund_md"].write_text(render_fund(long, qw, snap, xc, fills, d, cf_revenue_units(), xo, tld), encoding="utf-8")
    return {"paths": paths, "snap": snap, "qw": qw}


def manifest(paths: dict, d: Path, started: str) -> None:
    ins = [p for p in sorted(RAW_SEC.rglob("*")) if p.is_file()] + [p for p in sorted(d.iterdir()) if p.is_file()] + \
        [NBIS_OTHER, EARN] + sorted(CHAINS.glob("*.parquet"))
    if NBIS_CURRENT_META.exists():
        ins.extend([NBIS_CURRENT_META, NBIS_HISTORY, ROOT / "src/cc14/sell/nbis_inputs.py"])
    if REFRESH_EARN.exists():
        ins.append(REFRESH_EARN)
    if REFRESH_PRICES.exists():
        ins.append(REFRESH_PRICES)
    if ASOF >= pd.Timestamp("2026-11-17"):
        # NVDA's interim GAAP statements live with the dated weekly 8-K cache,
        # not RAW_SEC. Include the index and both independent cross-check exhibits.
        # 同一不可变accession允许跨周引用原缓存；来源路径保留实际首次抓取期。
        for dated in sorted(SD.REFRESH.parent.iterdir()):
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',dated.name) or pd.Timestamp(dated.name)>ASOF:
                continue
            release_dir = dated / "raw/sec/filings"
            for name in ("index.json", "q*fy*pr.htm", "q*fy*cfocommentary.htm", "supplementalfinancialinfor.htm"):
                ins.extend(sorted(release_dir.glob(f"NVDA_*_{name}")))
    code = [Path(__file__).resolve(), ROOT / "src" / "cc_overvalued" / "options" / "sec_client.py",
            ROOT / "src" / "cc14" / "model" / "common.py", Path(__file__).with_name("release_inputs.py")]
    m = {
        "schema": "cc14-sell-fund-manifest/1",
        "script": "src/cc14/sell/fundamentals.py",
        "started_at_utc": started, "finished_at_utc": now_utc(),
        "python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
        "parameters": {"asof": str(ASOF.date()), "hist_start": str(HIST_START.date()), "tsm_ads_ratio": TSM_ADS_RATIO, "conv_tol": CONV_TOL,
                       "shares_switch_threshold": 0.02, "ntm_weighting": "w = (FY0 end − asof)/365",
                       "ttm_order": "sum4q → ltm → fy", "pool": POOL,
                       "share_scale_check": "r = (净利润 ÷ 稀释 EPS) ÷ 稀释股数；300–3000 → ×1000；1/3000–1/300 → EPS ×0.001；|EPS| ≥ 0.05",
                       "q4_shares_fill": "全年 − 前三季（按天数），与第三季差 ≤ 10%；否则 10-K 封面股数，差 ≤ 25%",
                       "debt_dup_tolerance": 0.005,
                       "debt_no_visible_tag": "该期末无可见债务标签记 NaN；发行人从未打过债务标签记 0；显式 0 照常；"
                                              "季度表另给后续申报首次可见值（debt_late_visible、debt_late_filed）", "st_investments_tags": STOCK_TAGS["us-gaap"]["st_investments"],
                       "st_investments_tag_extra": STOCK_TAG_EXTRA,
                       "cash_yf_crosscheck": "（现金 + 短期投资）与 yfinance 现金类合计相差 > 10% 且 > 市值 1%；差额与权益证券相符（±10%）不计入，"
                                             "否则 yfinance 较高时改用 Other Short Term Investments",
                       "sti_gap_lookback_days": 400, "debt_yf_crosscheck": "相差 > 10% 且 > 市值 1%；SEC 较高时取相差 ≤ 2% 的拆分",
                       "foreign_cover_stale_days": 120, "dilution_quarter_max_age_days": 400,
                       "itm_test": f"{ASOF_S} 收盘价 > 转股价",
                       "targets": TARGETS, "peers": PEERS,
                       "tsm_6k_start": str(TSM_6K_START.date()),
                       "implied_shares": f"净利润 ÷ 稀释 EPS，|EPS| ≥ {IMPLIED_MIN_EPS}，同号",
                       "split_detect": "close_raw ÷ close 相邻日之比偏离 1 超过 25%；整数 k（±2%）为拆股",
                       "net_over_op_min": NET_OVER_OP_MIN,
                       "tw_series": {"symbols": {k: v[0] for k, v in TW_KEYS.items()}, "start": TW_START, "end_exclusive": TW_END,
                                     "fx_bad_print": {"spike": FX_SPIKE, "spike_revert": FX_SPIKE_REVERT, "out_of_range": FX_OOR,
                                                      "replace": "前一有效收盘"}},
                       "conv_lookback_filings": CONV_LOOKBACK_FILINGS, "conv_face_match": CONV_FACE_MATCH, "conv_alias_tol": CONV_ALIAS_TOL,
                       "postbs_conv_scan": "资产负债表日之后至封面日的 8-K（3.02 项）+ 封面日之后的 post_cover_events，解析可转债条款"},
        "code": {str(p.relative_to(ROOT)): sha256(p) for p in code},
        "inputs": {str(p.relative_to(ROOT)): sha256(p) for p in ins},
        "outputs": {str(p.relative_to(ROOT)): sha256(p) for p in paths.values()},
        "sec_user_agent": "OptionsTradingStrategies research <email from config/sec_contact.local, redacted>",
        "yf_http_note": "yfinance 1.x 默认会话（curl_cffi 浏览器指纹），未另设 User-Agent",
    }
    (OUT_DIR / "run_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true", help="只抓（缓存优先）")
    ap.add_argument("--build", action="store_true", help="只用已有存档建表")
    a = ap.parse_args(argv)
    started = now_utc()
    if not a.build:
        fetch_sec()
        fetch_yf()
    if a.fetch:
        return 0
    d = yf_dir()
    if d is None:
        raise SystemExit("没有完整的 yfinance 存档，先运行 --fetch")
    long, fills = build_all_long()
    res = write_outputs(long, fills, d)
    manifest(res["paths"], d, started)
    s = res["snap"]
    print(f"[fund] long {len(long)} 行，quarterly {len(res['qw'])} 行，snapshot {len(s)} 行")
    print(s[["ticker", "ttm_end", "ttm_method", "ttm_missing", "ev_sales_ttm", "ev_ntm_sales", "ntm_rev_growth",
             "price_vs_pt_mean"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
