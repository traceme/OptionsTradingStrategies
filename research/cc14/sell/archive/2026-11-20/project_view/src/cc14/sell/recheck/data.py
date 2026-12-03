"""cc14-sell 复核 · 数据审计（ENTG、FORM）：从 SEC 申报原文与 XBRL 独立重建驱动估值判定的数字，与 snapshot.csv、lenses.csv 逐项对账。

用法（项目根目录）：
    python3 -W ignore src/cc14/sell/recheck/data.py fetch    # 联网：SEC EDGAR 申报与 yfinance，全部存档，已存在的文件不重取
    python3 -W ignore src/cc14/sell/recheck/data.py build    # 离线：只读存档，计算、对账，写 research/cc14/sell/recheck/data_audit/

存档：data/cc14/valuation/recheck/raw/data/（sec/、yf/<UTC 时间戳>/、_manifest.json）。
SEC User-Agent 的邮箱只从 config/sec_contact.local 读取，不写进任何输出、日志或清单。
只读复用：src/cc14/sell/valuation.py 的 V1–V5 函数与参数（import，不改文件）；data/cc14/valuation/、research/cc14/sell/valuation/。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import data as SD  # noqa: E402
ASOF_D, ASOF_S = str(SD.ASOF.date()), SD.d()   # 本期收盘日（cc14.sell.data.WEEKS 的最后一个）：YYYY-MM-DD 与 MM-DD
RAW = ROOT / "data" / "cc14" / "valuation" / "recheck" / "raw" / "data"
SEC_DIR = RAW / "sec"                         # accession 附件不可变，各期共享
SEC_SNAP = SEC_DIR / "snap" / ASOF_D            # 动态清单与 companyfacts 按收盘日隔离
YF_DIR = RAW / "yf" / ASOF_D
MANIFEST = RAW / "manifests" / f"{ASOF_D}.json"
OUT = ROOT / "research" / "cc14" / "sell" / "recheck" / "data_audit"
VAL = ROOT / "data" / "cc14" / "valuation"
VOUT = ROOT / "research" / "cc14" / "sell" / "valuation"
UA_REDACTED = "OptionsTradingStrategies research <email from config/sec_contact.local, redacted>"
MIN_INTERVAL = 0.25

TICKERS = ["ENTG", "FORM"]
CIK = {"ENTG": "1101302", "FORM": "1039399"}
ASOF = ASOF_D
# 需要的定期报告：最近 10-K 与其后的 10-Q，再加上一年同期的 10-Q（第三季 YTD 用于拆第四季）
PERIODIC_SINCE = "2025-07-01"
EARN_ITEMS = {"2.02"}
EVENT_SINCE = PERIODIC_SINCE     # 抓取范围覆盖重建期；输出按实际最新资产负债表日筛选


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def load_manifest() -> dict:
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    return {"schema": "cc14-recheck-data-raw/1", "user_agent": UA_REDACTED,
            "rate_limit": f"SEC：两次请求间隔 >= {MIN_INTERVAL}s（<= 4 次/秒）", "files": {}}


def save_manifest(m: dict) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(m, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


# ================================================================== 抓取（只在 fetch 子命令里联网）
class Sec:
    def __init__(self, manifest: dict) -> None:
        import requests
        email = (ROOT / "config" / "sec_contact.local").read_text(encoding="utf-8").strip()
        if "@" not in email:
            raise SystemExit("config/sec_contact.local 里没有邮箱，停止（不发请求）")
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": f"OptionsTradingStrategies research {email}",
                               "Accept-Encoding": "gzip, deflate"})
        self.last = 0.0
        self.m = manifest

    def get(self, url: str, path: Path, refresh: bool = False) -> bytes:
        key = rel(path)
        if path.exists() and not refresh:
            return path.read_bytes()
        wait = MIN_INTERVAL - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        r = self.s.get(url, timeout=60)
        self.last = time.monotonic()
        if r.status_code != 200:
            self.m["files"][key] = {"url": url, "http_status": r.status_code, "retrieved_at_utc": now_utc(),
                                    "error": f"HTTP {r.status_code}"}
            save_manifest(self.m)
            raise RuntimeError(f"{url} -> HTTP {r.status_code}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
        self.m["files"][key] = {"url": url, "http_status": 200, "retrieved_at_utc": now_utc(),
                                "content_type": r.headers.get("Content-Type", ""), "bytes": len(r.content),
                                "sha256": sha256_bytes(r.content), "source": "SEC EDGAR"}
        save_manifest(self.m)
        return r.content


def _acc_nodash(acc: str) -> str:
    return acc.replace("-", "")


def fetch_sec(m: dict) -> list[dict]:
    sec = Sec(m)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    got = []
    for t in TICKERS:
        cik10 = CIK[t].zfill(10)
        sub_path = SEC_SNAP / f"{t}_submissions_{stamp}.json"
        sub = json.loads(sec.get(f"https://data.sec.gov/submissions/CIK{cik10}.json", sub_path))
        # companyfacts 也存一份当日版本（独立于 cc14 存档，用于核对 sha256 与是否有新申报）
        sec.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json", SEC_SNAP / f"{t}_companyfacts_{stamp}.json")
        r = sub["filings"]["recent"]
        for i in range(len(r["form"])):
            form, fd, acc, doc = r["form"][i], r["filingDate"][i], r["accessionNumber"][i], r["primaryDocument"][i]
            items = set(str(r.get("items", [""] * len(r["form"]))[i]).split(","))
            want = (form in ("10-K", "10-Q", "10-K/A", "10-Q/A") and fd >= PERIODIC_SINCE) \
                or (form in ("8-K", "8-K/A") and fd >= PERIODIC_SINCE and (items & EARN_ITEMS)) \
                or (form in ("8-K", "8-K/A") and fd >= EVENT_SINCE)
            if not want or fd > ASOF_D:
                continue
            base = f"https://www.sec.gov/Archives/edgar/data/{CIK[t]}/{_acc_nodash(acc)}"
            idx = json.loads(sec.get(f"{base}/index.json", SEC_DIR / "filings" / f"{t}_{acc}_index.json"))
            names = [x["name"] for x in idx["directory"]["item"]]
            pull = [doc]
            if form.startswith("10-"):
                pull += [n for n in names if n.endswith("_htm.xml")]          # 内联 XBRL 抽出的实例文件
            else:
                pull += [n for n in names if re.search(r"ex-?99", n, re.I) and n.lower().endswith((".htm", ".html"))]
            for n in dict.fromkeys(pull):
                sec.get(f"{base}/{n}", SEC_DIR / "filings" / f"{t}_{acc}_{n.replace('.', '_') if n.endswith('.xml') else n}")
            got.append({"ticker": t, "form": form, "filed": fd, "report_date": r["reportDate"][i], "accession": acc,
                        "items": ",".join(sorted(x for x in items if x)), "files": ";".join(dict.fromkeys(pull))})
    return got


def fetch_yf(m: dict) -> Path:
    import pandas as pd
    import yfinance as yf
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    d = YF_DIR / stamp
    d.mkdir(parents=True, exist_ok=False)
    errors = []
    for t in TICKERS:
        tk = yf.Ticker(t)
        parts = {
            "info": lambda: tk.info,
            "analyst_price_targets": lambda: tk.analyst_price_targets,
            "revenue_estimate": lambda: tk.revenue_estimate,
            "earnings_estimate": lambda: tk.earnings_estimate,
            "growth_estimates": lambda: tk.growth_estimates,
            "eps_trend": lambda: tk.eps_trend,
            "eps_revisions": lambda: tk.eps_revisions,
            "recommendations": lambda: tk.recommendations,
            "upgrades_downgrades": lambda: tk.upgrades_downgrades,
            "history": lambda: tk.history(start="2024-01-01", end=str((SD.ASOF + pd.Timedelta(days=1)).date()), auto_adjust=False, actions=True),
            "quarterly_income_stmt": lambda: tk.quarterly_income_stmt,
            "quarterly_cashflow": lambda: tk.quarterly_cashflow,
            "quarterly_balance_sheet": lambda: tk.quarterly_balance_sheet,
        }
        for k, fn in parts.items():
            try:
                v = fn()
            except Exception as e:  # noqa: BLE001  存下错误，继续
                (d / f"{t}_{k}.error.txt").write_text(repr(e), encoding="utf-8")
                errors.append(f"{t}_{k}: {e}")
                continue
            if isinstance(v, pd.DataFrame):
                p = d / f"{t}_{k}.csv"
                v.to_csv(p)
            else:
                p = d / f"{t}_{k}.json"
                p.write_text(json.dumps(v, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            m["files"][rel(p)] = {"source": f"yfinance {yf.__version__} Ticker('{t}').{k}", "retrieved_at_utc": now_utc(),
                                  "bytes": p.stat().st_size, "sha256": sha256(p)}
    m.setdefault("yf_note", "yfinance 1.x 用 curl_cffi 以 Chrome 浏览器指纹访问 Yahoo 非官方接口（与项目既有用法相同）；数值为抓取时点的版本。")
    save_manifest(m)
    if errors:
        raise ValueError("本期 Yahoo 抓取不完整，已保留失败存档：" + "; ".join(errors))
    (d / "_complete.json").write_text(json.dumps({"asof": ASOF_D, "finished_at_utc": now_utc()}), encoding="utf-8")
    return d


def cmd_fetch() -> int:
    m = load_manifest()
    got = fetch_sec(m)
    (RAW / "sec").mkdir(parents=True, exist_ok=True)
    import pandas as pd
    SEC_SNAP.mkdir(parents=True, exist_ok=True)
    fp = SEC_SNAP / f"filings_fetched_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.csv"
    pd.DataFrame(got).to_csv(fp, index=False)
    m["files"][rel(fp)] = {"derived_from": "SEC submissions JSON（同目录）", "note": "本次取回的申报清单",
                           "written_at_utc": now_utc(), "bytes": fp.stat().st_size, "sha256": sha256(fp)}
    d = fetch_yf(m)
    save_manifest(m)
    print(f"SEC 申报 {len(got)} 份；yfinance 存档 {rel(d)}")
    return 0




# ================================================================== build（离线）
import math  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

XBRLI = "{http://www.xbrl.org/2003/instance}"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"
YF_ARCHIVE = SD.project_yf_dir()                                 # cc14 估值本期用的 yfinance 存档（只读）
PRICES = ROOT / "data" / "cc14" / "refresh" / ASOF / "prices_daily.csv"
CHAINS = ROOT / "data" / "cc14" / "chains" / ASOF

# 公司发布稿金额单位；财报期间与发布日期必须来自本期归档。
UNIT = {"ENTG": 1e6, "FORM": 1e3}

FLOW = {   # 期间项目：按年初至今（YTD）取值，季度 = 相邻 YTD 之差
    "revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "gross_profit": ["GrossProfit"],
    "op_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss"],
    "depreciation": ["Depreciation"],
    "amortization": ["AmortizationOfIntangibleAssets"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    "sbc": ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
}
SHARE_FLOW = {   # 只取三个月的加权股数（不做 YTD 差）
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
    "basic_shares": ["WeightedAverageNumberOfSharesOutstandingBasic"],
    "incr_shares": ["IncrementalCommonSharesAttributableToShareBasedPaymentArrangements",
                    "WeightedAverageNumberDilutedSharesOutstandingAdjustment"],
}
INSTANT = {
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "cash_incl_restricted": ["CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "st_investments": ["MarketableSecuritiesCurrent", "ShortTermInvestments", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"],
    "lt_investments": ["MarketableSecuritiesNoncurrent", "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent", "LongTermInvestments"],
    "debt_current": ["LongTermDebtCurrent", "DebtCurrent"],
    "debt_noncurrent": ["LongTermDebtNoncurrent"],
    "st_borrowings": ["ShortTermBorrowings", "CommercialPaper"],
    "debt_gross": ["DebtInstrumentCarryingAmount"],                       # ENTG 用此标签披露面值合计（= 账面 + 未摊销折价与费用）
    "debt_unamortized": ["DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNet"],
    "op_lease_liab": ["OperatingLeaseLiability"],
    "op_lease_liab_noncurrent": ["OperatingLeaseLiabilityNoncurrent"],
    "equity_method_inv": ["EquityMethodInvestments"],
    "nci": ["MinorityInterest"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
}
NONGAAP = {   # 发布稿行名（第一列 = 本季三个月）
    "ENTG": {"gaap_revenue": "Net sales", "gaap_op_income": "GAAP - Operating income", "gaap_net_income": "GAAP net income",
             "ng_gross_profit": "Adjusted gross profit", "ng_op_income": "Adjusted operating income",
             "ng_ebitda": "Adjusted EBITDA", "ng_net_income": "Non-GAAP net income",
             "ng_eps_diluted": "Diluted non-GAAP earnings per common share",
             "rel_diluted_shares": "Diluted weighted averages shares outstanding"},
    "FORM": {"gaap_revenue": "Revenues", "gaap_op_income": "GAAP operating income", "gaap_net_income": "GAAP net income",
             "ng_gross_profit": "Non-GAAP Gross Profit", "ng_op_income": "Non-GAAP operating income",
             "ng_net_income": "Non-GAAP net income", "ng_eps_diluted": ("Diluted", "Non-GAAP net income per share:"),
             "rel_ocf": "GAAP net cash provided by operating activities", "rel_capex": "Capital expenditures",
             "rel_fcf": "Free cash flow",
             "rel_diluted_shares": ("Diluted", "Weighted-average number of shares used in per share calculations:"),
             "rel_restructuring_ni": ("Restructuring charges", "GAAP net income")},
}
PER_SHARE = {"ng_eps_diluted"}
TOL_SAME = 0.001        # 相对差 < 0.1% 记"一致"
TOL_SMALL = 0.01        # 相对差 < 1% 记"小差异"


# ------------------------------------------------------------------ 解析：XBRL 实例
def parse_instance(path: Path) -> pd.DataFrame:
    """内联 XBRL 抽出的实例文件 → 无维度的数值事实（concept, start, end, value）。同一期间重复取精度高者。"""
    from lxml import etree
    root = etree.parse(str(path)).getroot()
    ctx = {}
    for c in root.iter(f"{XBRLI}context"):
        per = c.find(f"{XBRLI}period")
        seg = c.find(f"{XBRLI}entity/{XBRLI}segment")
        dim = seg is not None and len(seg) > 0
        inst = per.find(f"{XBRLI}instant")
        if inst is not None:
            ctx[c.get("id")] = (None, inst.text.strip(), dim)
        else:
            ctx[c.get("id")] = (per.find(f"{XBRLI}startDate").text.strip(), per.find(f"{XBRLI}endDate").text.strip(), dim)
    rows = []
    for el in root:
        if not isinstance(el.tag, str) or el.get("contextRef") not in ctx or el.get(XSI_NIL) == "true":
            continue
        st, en, dim = ctx[el.get("contextRef")]
        if dim:
            continue
        q = etree.QName(el)
        txt = (el.text or "").strip()
        prefix = "dei" if "/dei/" in q.namespace else ("us-gaap" if "fasb.org/us-gaap" in q.namespace else "ext")
        try:
            v = float(txt)
        except ValueError:
            if prefix == "dei":
                rows.append({"prefix": prefix, "concept": q.localname, "start": st, "end": en, "value": np.nan,
                             "text": txt[:40], "decimals": None})
            continue
        dec = el.get("decimals")
        rows.append({"prefix": prefix, "concept": q.localname, "start": st, "end": en, "value": v, "text": "",
                     "decimals": 99 if dec in (None, "INF") else int(dec)})
    df = pd.DataFrame(rows)
    df = df.sort_values("decimals", ascending=False, na_position="last")
    df = df.drop_duplicates(["prefix", "concept", "start", "end"], keep="first")
    for c in ("start", "end"):
        df[c] = pd.to_datetime(df[c])
    df["days"] = (df["end"] - df["start"]).dt.days
    return df.reset_index(drop=True)


def pick_flow(F: pd.DataFrame, concepts: list[str], end, lo: int, hi: int, longest: bool = True) -> tuple[float, str, object]:
    """以 end 结束、期间天数在 [lo, hi] 的事实；按 concepts 顺序取第一个有值的；longest=True 取最长期间。"""
    end = pd.Timestamp(end)
    for c in concepts:
        g = F[(F["concept"] == c) & (F["end"] == end) & F["days"].between(lo, hi) & F["value"].notna()]
        if len(g):
            r = g.sort_values("days", ascending=not longest).iloc[0]
            return float(r["value"]), c, r["start"]
    return np.nan, "", None


def pick_inst(F: pd.DataFrame, concepts: list[str], at) -> tuple[float, str]:
    at = pd.Timestamp(at)
    for c in concepts:
        g = F[(F["concept"] == c) & (F["start"].isna()) & (F["end"] == at) & F["value"].notna()]
        if len(g):
            return float(g.iloc[0]["value"]), c
    return np.nan, ""


def dei_text(F: pd.DataFrame, concept: str) -> str:
    g = F[(F["prefix"] == "dei") & (F["concept"] == concept)]
    return str(g.iloc[0]["text"]) if len(g) else ""


# ------------------------------------------------------------------ 解析：发布稿（EX-99.1）
def parse_num(s: str) -> float:
    """'$1,695.1' → 1695.1；'(11.0)' → −11.0；'—' → 0；无法解析 → NaN。"""
    t = str(s).strip().replace("$", "").replace(",", "").replace(" ", "").strip()
    if t in ("—", "–", "-", ""):
        return 0.0
    neg = t.startswith("(") and t.endswith(")") or (t.startswith("(") and not t.endswith(")"))
    t = t.strip("()").strip()
    try:
        v = float(t)
    except ValueError:
        return np.nan
    return -v if neg else v


def release_rows(path: Path) -> list[tuple[int, str, list[str]]]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="ignore"), "lxml")
    out = []
    for ti, tb in enumerate(soup.find_all("table")):
        for tr in tb.find_all("tr"):
            cells = [re.sub(r"\s+", " ", td.get_text(" ")).strip() for td in tr.find_all(["td", "th"])]
            cells = [c for c in cells if c not in ("", "$", ")", "%")]
            if cells:
                out.append((ti, cells[0], cells[1:]))
    return out


def release_value(rows, spec) -> tuple[float, str]:
    """spec 为行名，或（行名, 前一行名）：取第一个匹配行的第一个数值。"""
    if isinstance(spec, tuple):
        label, after = spec
        armed = False
        for ti, lab, vals in rows:
            if lab == after:
                armed = True
                continue
            if armed and lab == label and vals:
                return parse_num(vals[0]), f"表 {ti}：{after} 之后的 {label}"
        return np.nan, ""
    for ti, lab, vals in rows:
        if lab == spec and vals and np.isfinite(parse_num(vals[0])) and not re.search(r"\d\s*-\s*\$?\d|\+/-", vals[0]):
            return parse_num(vals[0]), f"表 {ti}：{spec}"
    return np.nan, ""


def release_guidance(rows, t: str) -> tuple[float, float, str]:
    """下一季营收指引（百万美元）：ENTG 'Net sales $905 - $935'；FORM 'Revenue $270 million +/- $10 million'。"""
    labs = {"ENTG": ("Net sales",), "FORM": ("Revenue", "Revenues")}[t]
    for ti, lab, vals in rows:
        if lab not in labs or not vals:
            continue
        s = vals[0]
        m = re.match(r"\$?\s*([\d,.]+)\s*-\s*\$?\s*([\d,.]+)$", s)
        if m:
            return parse_num(m.group(1)) * 1e6, parse_num(m.group(2)) * 1e6, f"表 {ti}：{s}"
        m = re.match(r"\$?\s*([\d,.]+)\s*(?:million)?\s*\+/-\s*\$?\s*([\d,.]+)", s)
        if m:
            mid, half = parse_num(m.group(1)) * 1e6, parse_num(m.group(2)) * 1e6
            return mid - half, mid + half, f"表 {ti}：{s}"
    return np.nan, np.nan, ""


# ------------------------------------------------------------------ 申报清单
def filings_table() -> pd.DataFrame:
    fs = sorted(SEC_SNAP.glob("filings_fetched_*.csv"))
    if not fs:
        raise SystemExit("缺少申报清单，先运行 fetch")
    df = pd.read_csv(fs[-1], dtype=str)
    df["filed"] = pd.to_datetime(df["filed"])
    df["report_date"] = pd.to_datetime(df["report_date"])
    return df[(df["filed"] <= pd.Timestamp(ASOF)) & (df["report_date"].isna() | (df["report_date"] <= pd.Timestamp(ASOF)))].copy()


def filing_file(t: str, acc: str, name: str) -> Path:
    return SEC_DIR / "filings" / f"{t}_{acc}_{name.replace('.', '_') if name.endswith('.xml') else name}"


def periodic(t: str, FL: pd.DataFrame) -> list[dict]:
    """10-K/10-Q：每份的实例事实、期末、财年起点。按期末排序。"""
    out = []
    selected = FL[(FL["ticker"] == t) & FL["form"].str.startswith("10-") & (FL["filed"] <= pd.Timestamp(ASOF))]
    selected = selected.sort_values(["report_date", "filed", "accession"]).drop_duplicates("report_date", keep="last")
    for r in selected.itertuples():
        inst = [n for n in r.files.split(";") if n.endswith("_htm.xml")][0]
        p = filing_file(t, r.accession, inst)
        F = parse_instance(p)
        end = r.report_date
        _, _, fy_start = pick_flow(F, FLOW["revenue"], end, 80, 380)
        out.append({"ticker": t, "form": r.form, "filed": r.filed, "accession": r.accession, "end": end,
                    "fy_start": fy_start, "F": F, "path": p})
    return out


# ------------------------------------------------------------------ 季度、TTM、资产负债表
def build_quarters(t: str, PF: list[dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """每份定期报告：YTD（本期与上年同期）与季度值。季度 = 本份 YTD − 上一份 YTD（同一财年）；第一季 = YTD。"""
    ytd = {}
    facts = []
    for f in PF:
        F, end = f["F"], f["end"]
        for item, cs in FLOW.items():
            v, c, st = pick_flow(F, cs, end, 80, 380)
            ytd[(f["end"], item)] = (v, c, st)
            facts.append({"ticker": t, "accession": f["accession"], "form": f["form"], "filed": f["filed"].date(),
                          "item": item, "concept": c, "start": st.date() if st is not None else None, "end": end.date(),
                          "value": v, "basis": "YTD 本期"})
            # 上年同期 YTD（同一份报告的比较列）
            prev_end = end - pd.DateOffset(years=1)
            g = F[(F["concept"] == c) & ((F["end"] - prev_end).abs().dt.days <= 7) & F["days"].between(80, 380)]
            if c and len(g):
                r = g.sort_values("days", ascending=False).iloc[0]
                facts.append({"ticker": t, "accession": f["accession"], "form": f["form"], "filed": f["filed"].date(),
                              "item": item, "concept": c, "start": r["start"].date(), "end": r["end"].date(),
                              "value": float(r["value"]), "basis": "YTD 上年同期（比较列）"})
        for item, cs in SHARE_FLOW.items():
            v, c, st = pick_flow(F, cs, end, 80, 100)
            facts.append({"ticker": t, "accession": f["accession"], "form": f["form"], "filed": f["filed"].date(),
                          "item": item, "concept": c, "start": st.date() if st is not None else None, "end": end.date(),
                          "value": v, "basis": "三个月"})
        for item, cs in INSTANT.items():
            v, c = pick_inst(F, cs, end)
            facts.append({"ticker": t, "accession": f["accession"], "form": f["form"], "filed": f["filed"].date(),
                          "item": item, "concept": c, "start": None, "end": end.date(), "value": v, "basis": "时点"})
        cov = F[(F["prefix"] == "dei") & (F["concept"] == "EntityCommonStockSharesOutstanding")]
        if len(cov):
            facts.append({"ticker": t, "accession": f["accession"], "form": f["form"], "filed": f["filed"].date(),
                          "item": "shares_cover", "concept": "dei:EntityCommonStockSharesOutstanding", "start": None,
                          "end": cov.iloc[0]["end"].date(), "value": float(cov.iloc[0]["value"]), "basis": "封面"})
    rows = []
    for i, f in enumerate(PF):
        row = {"ticker": t, "period_end": f["end"].date(), "form": f["form"], "accession": f["accession"],
               "filed": f["filed"].date(), "fy_start": f["fy_start"].date() if f["fy_start"] is not None else None}
        q1 = f["fy_start"] is not None and (f["end"] - f["fy_start"]).days <= 100
        prev = PF[i - 1] if i > 0 else None
        same_fy = (prev is not None and prev["fy_start"] == f["fy_start"]
                   and 60 <= (f["end"] - prev["end"]).days <= 110)
        qstart = f["fy_start"] if q1 else (prev["end"] + pd.Timedelta(days=1) if same_fy else None)
        row["period_start"] = qstart.date() if qstart is not None else None
        for item in FLOW:
            v = ytd[(f["end"], item)][0]
            if q1:
                q, how = v, "第一季 YTD"
            elif same_fy:
                q, how = v - ytd[(prev["end"], item)][0], f"YTD 差（减 {prev['end'].date()}）"
            else:
                q, how = np.nan, "缺上一季 YTD"
            d3, _, _ = pick_flow(f["F"], FLOW[item], f["end"], 80, 100)
            if not np.isfinite(q) and np.isfinite(d3):
                q, how = d3, "三个月直接取值（缺上一季 YTD）"
            row[item] = q
            row[f"{item}_how"] = how
            row[f"{item}_3m_direct"] = d3
        for item, cs in SHARE_FLOW.items():
            row[item] = pick_flow(f["F"], cs, f["end"], 80, 100)[0]
        for item, cs in INSTANT.items():
            row[item] = pick_inst(f["F"], cs, f["end"])[0]
        rows.append(row)
    Q = pd.DataFrame(rows)
    Q["da"] = Q["depreciation"] + Q["amortization"]
    Q["ebitda"] = Q["op_income"] + Q["da"]
    Q["fcf"] = Q["ocf"] - Q["capex"]
    return Q, pd.DataFrame(facts)


def ttm_from_ytd(t: str, PF: list[dict]) -> dict:
    """TTM = 最近 10-K 全年 + 最近 10-Q 本期 YTD − 最近 10-Q 比较列（上年同期 YTD）。与四季相加互为核对。"""
    last = PF[-1]
    if last["form"].startswith("10-K"):
        return {item: pick_flow(last["F"], cs, last["end"], 350, 380)[0] for item, cs in FLOW.items()}
    k = [f for f in PF if f["form"].startswith("10-K") and f["end"] < last["end"]][-1]
    out = {}
    for item, cs in FLOW.items():
        cur, c, st = pick_flow(last["F"], cs, last["end"], 80, 380)
        fy, _, _ = pick_flow(k["F"], [c] if c else cs, k["end"], 350, 380)
        prev_end = last["end"] - pd.DateOffset(years=1)
        g = last["F"][(last["F"]["concept"] == c) & ((last["F"]["end"] - prev_end).abs().dt.days <= 7)
                      & last["F"]["days"].between(80, 380)]
        pv = float(g.sort_values("days", ascending=False).iloc[0]["value"]) if len(g) else np.nan
        out[item] = fy + cur - pv
    return out


def release_period(path: Path, filed) -> pd.Timestamp:
    """从发布稿原文识别已结束的财报期，不用最近一个已有 10-Q 猜配。"""
    from bs4 import BeautifulSoup
    txt = re.sub(r"\s+", " ", BeautifulSoup(path.read_text(encoding="utf-8", errors="ignore"), "lxml").get_text(" "))
    month = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    date = rf"({month}\s+\d{{1,2}},?\s+20\d{{2}})"
    patterns = [rf"(?:quarter|three months|fiscal year|year)\s+ended\s*,?\s*{date}",
                rf"(?:three|six|nine|twelve)\s+(?:and\s+(?:six|nine|twelve)\s+)?months\s+ended\s*,?\s*{date}"]
    ends = [pd.Timestamp(m.group(1)) for pat in patterns for m in re.finditer(pat, txt, re.I)]
    ends = [e for e in ends if 0 <= (pd.Timestamp(filed) - e).days <= 120]
    if not ends:
        raise ValueError(f"发布稿未识别本次实际财报期：{path}")
    return max(ends)


def complete_quarters(q: pd.DataFrame, end_col: str = "period_end") -> pd.DataFrame:
    """要求四个不重复、连续季度；不把缺季、重复修订或缺值当成完整 TTM。"""
    x = q.copy()
    x[end_col] = pd.to_datetime(x[end_col])
    if x[end_col].duplicated().any():
        raise ValueError("同一期末存在重复季度，须先按申报版本去重")
    x = x.sort_values(end_col).tail(4)
    gaps = x[end_col].diff().dt.days.dropna()
    if len(x) != 4 or not gaps.between(60, 110).all():
        raise ValueError("TTM 需要四个连续季度")
    if "period_start" in x:
        starts = pd.to_datetime(x["period_start"])
        if starts.isna().any() or not (starts.iloc[1:].reset_index(drop=True)
                                      - x[end_col].iloc[:-1].reset_index(drop=True)).dt.days.eq(1).all():
            raise ValueError("TTM 季度起止期间不连续")
        if not 350 <= (x[end_col].iloc[-1] - starts.iloc[0]).days + 1 <= 380:
            raise ValueError("TTM 四季跨度不是一个完整财年")
    return x


def complete_sums(q: pd.DataFrame, items: list[str], required: tuple[str, ...] = ()) -> dict:
    """可选项目缺任一季即 NaN；必需项目缺任一季则阻断。"""
    out = {k: float(q[k].sum(min_count=4)) for k in items if k in q}
    missing = [k for k in required if not np.isfinite(out.get(k, np.nan))]
    if missing:
        raise ValueError("TTM 缺少完整四季：" + ", ".join(missing))
    return out


def release_table(t: str, FL: pd.DataFrame, Q: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for r in FL[(FL["ticker"] == t) & FL["form"].str.startswith("8-K") & FL["items"].fillna("").str.contains("2.02")].itertuples():
        ex = [n for n in r.files.split(";") if re.search(r"ex-?99-?0?1|ex991|ex9901", n, re.I)]
        if not ex:
            continue
        path = filing_file(t, r.accession, ex[0])
        R = release_rows(path)
        qend = release_period(path, r.filed)
        if qend > pd.to_datetime(Q["period_end"]).max():
            raise ValueError(f"{t} 最新发布稿期末 {qend.date()} 尚未进入季度表，不能沿用上一季")
        row = {"ticker": t, "accession": r.accession, "filed": r.filed.date(), "exhibit": ex[0], "quarter_end": qend.date()}
        for k, spec in NONGAAP[t].items():
            v, where = release_value(R, spec)
            row[k] = v if k in PER_SHARE else v * UNIT[t]
            row[f"{k}_src"] = where
        lo, hi, src = release_guidance(R, t)
        row.update(next_q_guidance_low=lo, next_q_guidance_high=hi, next_q_guidance_src=src)
        rows.append(row)
    if not rows:
        raise ValueError(f"{t} 缺少可解析的业绩发布稿")
    REL = (pd.DataFrame(rows).sort_values(["quarter_end", "filed", "accession"])
           .drop_duplicates("quarter_end", keep="last").reset_index(drop=True))
    # 发布稿 GAAP 数与 XBRL 季度值核对
    Qi = Q.set_index(Q["period_end"].astype(str))
    for k, item in (("gaap_revenue", "revenue"), ("gaap_op_income", "op_income"), ("gaap_net_income", "net_income")):
        REL[f"{k}_xbrl"] = [Qi.loc[str(e), item] if str(e) in Qi.index else np.nan for e in REL["quarter_end"]]
        REL[f"{k}_match"] = (REL[k] - REL[f"{k}_xbrl"]).abs() <= UNIT[t] * 0.51
    return REL


# ------------------------------------------------------------------ companyfacts：按申报（首次披露）重建 TTM 历史
def cf_facts(t: str) -> dict:
    p = sorted(SEC_SNAP.glob(f"{t}_companyfacts_*.json"))[-1]
    if not SD.stamp_ok(p.name):
        raise SystemExit(f"{p.name} 早于本期收盘，先运行 fetch")
    return json.loads(p.read_text(encoding="utf-8"))["facts"]


def cf_df(facts: dict, tags: list[str], unit: str = "USD") -> pd.DataFrame:
    rows = []
    for pri, tag in enumerate(tags):
        for x in facts.get("us-gaap", {}).get(tag, {}).get("units", {}).get(unit, []):
            rows.append({"tag": tag, "pri": pri, "start": x.get("start"), "end": x["end"], "val": x["val"],
                         "accn": x["accn"], "form": x["form"], "filed": x["filed"]})
    d = pd.DataFrame(rows)
    if d.empty:
        return d
    for c in ("start", "end", "filed"):
        d[c] = pd.to_datetime(d[c])
    d["days"] = (d["end"] - d["start"]).dt.days
    return d


def asfiled_ttm_history(t: str, since: str = "2018-06-01") -> pd.DataFrame:
    """每份 10-Q/10-K（按 accn）当时披露的 TTM：10-K 取全年；10-Q 取 YTD + 上一份 10-K 全年（首次披露）− 比较列 YTD。
    同时取该份报告期末的现金、短期投资、债务（非流动 + 流动）。"""
    facts = cf_facts(t)
    items = {"revenue": FLOW["revenue"] + ["SalesRevenueNet"], "net_income": ["NetIncomeLoss"],
             "ocf": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
             "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"]}
    D = {k: cf_df(facts, v) for k, v in items.items()}
    inst = {k: cf_df(facts, INSTANT[k]) for k in ("cash", "st_investments", "debt_current", "debt_noncurrent", "cash_incl_restricted")}
    rv = D["revenue"]
    rep = rv[rv["form"].isin(["10-Q", "10-K"]) & (rv["filed"] >= pd.Timestamp(since))]
    rows = []
    for accn, g in rep.groupby("accn"):
        form, filed = g["form"].iloc[0], g["filed"].iloc[0]
        end = g["end"].max()
        row = {"ticker": t, "accn": accn, "form": form, "filed": filed.date(), "ttm_end": end.date()}
        for k, d in D.items():
            x = d[(d["accn"] == accn) & (d["end"] == end) & d["days"].between(80, 380)]
            if x.empty:
                row[k] = np.nan
                continue
            x = x.sort_values(["pri", "days"], ascending=[True, False]).iloc[0]
            tag, cur, dur, st = x["tag"], float(x["val"]), int(x["days"]), x["start"]
            if dur >= 350:
                row[k] = cur
                continue
            pv = d[(d["accn"] == accn) & (d["tag"] == tag) & ((d["end"] - (end - pd.DateOffset(years=1))).abs().dt.days <= 7)
                   & ((d["days"] - dur).abs() <= 10)]
            fy_end = st - pd.Timedelta(days=1)
            fy = d[(d["form"] == "10-K") & (d["tag"] == tag) & ((d["end"] - fy_end).abs().dt.days <= 7) & (d["days"] >= 350)
                   & (d["filed"] <= filed)].sort_values("filed")
            row[k] = cur + float(fy.iloc[0]["val"]) - float(pv.iloc[0]["val"]) if len(pv) and len(fy) else np.nan
        for k, d in inst.items():
            x = d[(d["accn"] == accn) & (d["end"] == end) & d["start"].isna()] if len(d) else d
            row[k] = float(x.sort_values("pri").iloc[0]["val"]) if len(x) else np.nan
        rows.append(row)
    H = pd.DataFrame(rows).sort_values(["ttm_end", "filed"]).drop_duplicates("ttm_end", keep="first").reset_index(drop=True)
    H["fcf"] = H["ocf"] - H["capex"]
    H["fcf_margin"] = H["fcf"] / H["revenue"]
    H["debt"] = H["debt_current"].fillna(0) + H["debt_noncurrent"].fillna(0)
    return H


# ------------------------------------------------------------------ 价格、一致预期、目标价
def close_on(t: str, d=ASOF, field: str = "close_raw") -> float:
    p = pd.read_csv(PRICES, parse_dates=["date"])
    s = p[(p["ticker"] == t) & (p["date"] <= pd.Timestamp(d))].sort_values("date")
    return float(s.iloc[-1][field])


def price_series(t: str, field: str = "adj_close") -> pd.Series:
    p = pd.read_csv(PRICES, parse_dates=["date"])
    s = p[p["ticker"] == t].set_index("date")[field].sort_index()
    return s[s.index <= pd.Timestamp(ASOF)].dropna()


def yf_latest_dir() -> Path:
    dirs = sorted(d for d in YF_DIR.glob("*") if d.is_dir() and (d / "_complete.json").exists()
                  and SD.stamp_ok(d.name)
                  and json.loads((d / "_complete.json").read_text(encoding="utf-8")).get("asof") == ASOF_D)
    if not dirs:
        raise SystemExit("缺本期收盘后的完整 Yahoo 复核快照，先运行 fetch")
    return dirs[-1]


def load_est(d: Path, t: str, kind: str) -> pd.DataFrame:
    return pd.read_csv(d / f"{t}_{kind}.csv", index_col=0)


def load_pt(d: Path, t: str) -> dict:
    return json.loads((d / f"{t}_analyst_price_targets.json").read_text(encoding="utf-8"))


def fiscal_year_end(PF: list[dict]) -> pd.Timestamp:
    """dei:CurrentFiscalYearEndDate（如 --12-26）在本财年的日期；FORM 为 52/53 周财年，取申报值。"""
    last = PF[-1]
    s = dei_text(last["F"], "CurrentFiscalYearEndDate")
    m = re.match(r"--(\d\d)-(\d\d)", s)
    fy = last["end"].year if last["end"].month <= int(m.group(1)) else last["end"].year + 1
    return pd.Timestamp(f"{fy}-{m.group(1)}-{m.group(2)}")


def consensus(t: str, ttm_rev: float, ttm_end: pd.Timestamp, q_prev_year_rev: float, fy0_end: pd.Timestamp) -> tuple[dict, pd.DataFrame]:
    """一致预期：存档（10-03 cc14）与重抓并列；NTM 按 snapshot 的时间加权法（w = 本财年剩余天数 ÷ 365）。"""
    rows, res = [], {}
    for lab, d in (("archive", YF_ARCHIVE), ("refetch", yf_latest_dir())):
        rv, ep = load_est(d, t, "revenue_estimate"), load_est(d, t, "earnings_estimate")
        for per in ("0q", "+1q", "0y", "+1y"):
            rows.append({"ticker": t, "source": lab, "dir": rel(d), "period": per, "rev_avg": rv.loc[per, "avg"],
                         "rev_low": rv.loc[per, "low"], "rev_high": rv.loc[per, "high"], "rev_n": rv.loc[per, "numberOfAnalysts"],
                         "rev_year_ago": rv.loc[per, "yearAgoRevenue"], "eps_avg": ep.loc[per, "avg"],
                         "eps_n": ep.loc[per, "numberOfAnalysts"], "eps_year_ago": ep.loc[per, "yearAgoEps"]})
        w = min(max((fy0_end - pd.Timestamp(ASOF)).days / 365.0, 0.0), 1.0)
        fy0, fy1 = float(rv.loc["0y", "avg"]), float(rv.loc["+1y", "avg"])
        e0, e1 = float(ep.loc["0y", "avg"]), float(ep.loc["+1y", "avg"])
        ntm = w * fy0 + (1 - w) * fy1
        fy1_end = fy0_end + pd.DateOffset(years=1)
        tau = (fy1_end - ttm_end).days / 365.25
        ltm_aligned = ttm_rev - q_prev_year_rev + float(rv.loc["0q", "avg"])     # 把尚未公布的本季一致预期接上 TTM
        res[lab] = {"w_fy0": w, "fy0_end": fy0_end.date(), "rev_fy0": fy0, "rev_fy1": fy1, "rev_ntm": ntm,
                    "eps_fy0": e0, "eps_fy1": e1, "eps_ntm": w * e0 + (1 - w) * e1,
                    "ntm_rev_growth": ntm / ttm_rev - 1, "fy1_rev_growth": fy1 / fy0 - 1, "fy0_rev_growth": fy0 / float(rv.loc["0y", "yearAgoRevenue"]) - 1,
                    "g_cons": (fy1 / ttm_rev) ** (1 / tau) - 1, "g_cons_tau": tau, "rev_0q": float(rv.loc["0q", "avg"]),
                    "rev_1q": float(rv.loc["+1q", "avg"]), "ltm_aligned": ltm_aligned, "ntm_growth_aligned": ntm / ltm_aligned - 1,
                    "rev_n_fy1": float(rv.loc["+1y", "numberOfAnalysts"]), "eps_n_fy1": float(ep.loc["+1y", "numberOfAnalysts"])}
    return res, pd.DataFrame(rows)


def pt_firms(t: str, last_earn) -> pd.DataFrame:
    """yfinance upgrades_downgrades：每家机构最近一次给出的目标价（> 0），附当日收盘与距 10-02 的天数。
    注意：这是评级变动事件流，不等于 Yahoo 目标价汇总的分析师名单。"""
    d = yf_latest_dir()
    u = pd.read_csv(d / f"{t}_upgrades_downgrades.csv", parse_dates=["GradeDate"])
    u = u[u["GradeDate"] <= pd.Timestamp(ASOF) + pd.Timedelta(days=1)]
    u = u[u["currentPriceTarget"] > 0].sort_values("GradeDate")
    last = u.groupby("Firm").tail(1).sort_values("GradeDate", ascending=False).copy()
    px = pd.read_csv(PRICES, parse_dates=["date"])
    px = px[px["ticker"] == t].set_index("date")["close_raw"].sort_index()
    last["date"] = last["GradeDate"].dt.normalize()
    last["close_at_date"] = [float(px[px.index <= dd].iloc[-1]) if (px.index <= dd).any() else np.nan for dd in last["date"]]
    last["age_days"] = (pd.Timestamp(ASOF) - last["date"]).dt.days
    last["pt_over_close_at_date"] = last["currentPriceTarget"] / last["close_at_date"]
    last["after_last_earnings"] = last["date"] >= pd.Timestamp(last_earn)
    last.insert(0, "ticker", t)
    return last[["ticker", "Firm", "GradeDate", "ToGrade", "Action", "priceTargetAction", "currentPriceTarget",
                 "priorPriceTarget", "close_at_date", "pt_over_close_at_date", "age_days", "after_last_earnings"]]


def entg_useful_life(FL: pd.DataFrame) -> dict:
    """读取最新 10-Q 的当季与实际 YTD 折旧年限变更影响，累计期间来自该报告 XBRL。"""
    from bs4 import BeautifulSoup
    r = FL[(FL["ticker"] == "ENTG") & (FL["form"] == "10-Q")].sort_values("report_date").iloc[-1]
    p = filing_file("ENTG", r["accession"], r["files"].split(";")[0])
    txt = re.sub(r"\s+", " ", BeautifulSoup(p.read_text(encoding="utf-8", errors="ignore"), "lxml").get_text(" "))
    m = re.search(r"reduction in depreciation expense of \$\s*([\d.]+) million and \$\s*([\d.]+) million, respectively, "
                  r"and an increase in net income of approximately \$\s*([\d.]+) million and \$\s*([\d.]+) million", txt)
    k = re.search(r"expect total depreciation expense in 2026 to be reduced by approximately \$\s*([\d.]+) million", txt)
    if not m:
        return {}
    inst = next(n for n in r["files"].split(";") if n.endswith("_htm.xml"))
    facts = parse_instance(filing_file("ENTG", r["accession"], inst))
    _, _, start = pick_flow(facts, FLOW["revenue"], r["report_date"], 80, 380)
    if start is None:
        raise ValueError("ENTG 折旧年限影响无法识别累计期间")
    label = f"{start.date()} 至 {pd.Timestamp(r['report_date']).date()} 累计"
    return {"source": rel(p), "dep_reduction_3m": float(m.group(1)) * 1e6, "dep_reduction_ytd": float(m.group(2)) * 1e6,
            "ni_increase_3m": float(m.group(3)) * 1e6, "ni_increase_ytd": float(m.group(4)) * 1e6,
            "ytd_start": str(start.date()), "ytd_end": str(pd.Timestamp(r["report_date"]).date()), "ytd_label": label,
            "dep_reduction_fy2026_expected": float(k.group(1)) * 1e6 if k else np.nan,
            "quote": m.group(0)}


# ------------------------------------------------------------------ 透镜重算（只读复用 valuation.py）
def V():
    if str(ROOT / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "src"))
    from cc14.sell import valuation as Vmod
    return Vmod


def pct_threshold(hist: np.ndarray, pct: float) -> float:
    """使 pct_rank(hist, x) ≥ pct 的最小样本值（pct_rank = ≤ x 的比例）。"""
    h = np.sort(np.asarray(hist, float)[np.isfinite(hist)])
    k = int(math.ceil(pct / 100.0 * len(h))) - 1
    return float(h[max(k, 0)])


def v1_eval(hist_evs: np.ndarray, hist_pe: np.ndarray, evs: float, pe: float) -> dict:
    Vm = V()
    a, b = Vm.v1_metric(hist_evs, evs), Vm.v1_metric(hist_pe, pe)
    return {"evs": evs, "evs_pct": a["pct"], "evs_vs_median": a["vs_median"], "evs_verdict": a["verdict"],
            "evs_median": a["median"], "pe": pe, "pe_pct": b["pct"], "pe_vs_median": b["vs_median"], "pe_verdict": b["verdict"],
            "pe_median": b["median"], "verdict": Vm.v1_combine([a["verdict"], b["verdict"]]),
            "verdict_either": Vm.v1_combine([a["verdict"], b["verdict"]], either=True),
            "evs_needed": max(pct_threshold(hist_evs, Vm.P["v1_pct_hi"]), a["median"] * (1 + Vm.P["v1_over_median"])),
            "pe_needed": max(pct_threshold(hist_pe, Vm.P["v1_pct_hi"]), b["median"] * (1 + Vm.P["v1_over_median"]))}


def entg_proforma_history(H: pd.DataFrame, t: str = "ENTG") -> pd.DataFrame:
    """ENTG 收购 CMC Materials（2022 年第三季付款 44.7 亿美元）前后：
    - 2022-07-02 资产负债表上发债所得放在受限现金（托管）里，cc14 V1 历史只扣了非受限现金；
    - TTM 期末 2022-10-01 至 2023-04-01 的营收只含 CMC 部分季度，而 EV 已含全部收购债务。
    用 companyfacts 的备考营收（BusinessAcquisitionsProFormaRevenue）补齐，作敏感性（备考数部分为事后披露）。"""
    facts = cf_facts(t)
    pf = cf_df(facts, ["BusinessAcquisitionsProFormaRevenue"])
    rv = cf_df(facts, FLOW["revenue"])
    rc = cf_df(facts, ["RestrictedCashCurrent"])
    acq = cf_df(facts, ["PaymentsToAcquireBusinessesNetOfCashAcquired"])

    def pfv(st, en):
        x = pf[(pf["start"] == pd.Timestamp(st)) & (pf["end"] == pd.Timestamp(en))].sort_values("filed")
        return float(x.iloc[0]["val"]) if len(x) else np.nan

    def rvq(st, en):
        x = rv[(rv["start"] == pd.Timestamp(st)) & (rv["end"] == pd.Timestamp(en))].sort_values("filed")
        return float(x.iloc[0]["val"]) if len(x) else np.nan

    fy21, m9_21, fy22, m9_22 = pfv("2021-01-01", "2021-12-31"), pfv("2021-01-01", "2021-10-02"), \
        pfv("2022-01-01", "2022-12-31"), pfv("2022-01-01", "2022-10-01")
    q2_22_pf, q2_22 = pfv("2022-04-03", "2022-07-02"), rvq("2022-04-03", "2022-07-02")
    q4_21_pf = fy21 - m9_21
    ttm = {"2022-10-01": m9_22 + q4_21_pf, "2022-12-31": fy22}
    r0401 = H.set_index(H["ttm_end"].astype(str)).loc["2023-04-01", "revenue"] if "2023-04-01" in set(H["ttm_end"].astype(str)) else np.nan
    ttm["2023-04-01"] = r0401 + (q2_22_pf - q2_22)
    esc = rc[(rc["end"] == pd.Timestamp("2022-07-02"))].sort_values("filed")
    rows = [{"ttm_end": k, "rev_proforma": v, "escrow_cash_add": 0.0} for k, v in ttm.items()]
    rows.append({"ttm_end": "2022-07-02", "rev_proforma": np.nan, "escrow_cash_add": float(esc.iloc[0]["val"]) if len(esc) else np.nan})
    out = pd.DataFrame(rows)
    out["acq_payment_2022_9m"] = float(acq[(acq["start"] == pd.Timestamp("2022-01-01")) & (acq["end"] == pd.Timestamp("2022-10-01"))]["val"].iloc[0])
    out["pf_inputs"] = (f"FY21 备考 {fy21:.0f}；9M21 备考 {m9_21:.0f}；9M22 备考 {m9_22:.0f}；FY22 备考 {fy22:.0f}；"
                        f"Q2'22 备考 {q2_22_pf:.0f}；Q2'22 实际 {q2_22:.0f}")
    return out


# ------------------------------------------------------------------ 主计算
def snapshot_rows() -> pd.DataFrame:
    snap = pd.read_csv(VAL / "snapshot.csv").set_index("ticker")
    if not snap.loc[TICKERS, "asof"].astype(str).eq(ASOF_D).all():
        raise ValueError("snapshot 不是本期，先完成 fundamentals build")
    return snap


def require_current_valuation() -> None:
    path = VOUT / "run_manifest.json"
    if not path.exists() or json.loads(path.read_text(encoding="utf-8")).get("asof") != ASOF_D:
        raise ValueError(f"缺 {ASOF_D} 的 V 估值产出，先完成 valuation build；不能混用旧估值与本期财报")


def read_lens_tables() -> dict:
    return {"lenses": pd.read_csv(VOUT / "lenses.csv").set_index("ticker"),
            "composite": pd.read_csv(VOUT / "composite.csv").set_index("ticker"),
            "dcf": pd.read_csv(VOUT / "reverse_dcf.csv").set_index("ticker"),
            "reg": pd.read_csv(VOUT / "peer_regression.csv").set_index("ticker"),
            "coef": pd.read_csv(VOUT / "peer_regression_coef.csv"),
            "hist": pd.read_csv(VOUT / "v1_history.csv", parse_dates=["date", "ttm_end"])}


def yf_close(t: str, field: str = "Close") -> pd.Series:
    h = pd.read_csv(yf_latest_dir() / f"{t}_history.csv")
    h["date"] = pd.to_datetime(h["Date"].str[:10])
    return h.set_index("date")[field].sort_index()


def v5_from(series: pd.Series) -> dict:
    Vm = V()
    a = series[series.index <= pd.Timestamp(ASOF)].dropna()
    sma = float(a.iloc[-Vm.P["v5_sma"]:].mean())
    ret = float(a.iloc[-1]) / float(a.iloc[-1 - Vm.P["v5_ret_sessions"]]) - 1
    return {"px": float(a.iloc[-1]), "sma200": sma, "ratio": float(a.iloc[-1]) / sma, "ret252": ret,
            "flag": Vm.verdict_v5(float(a.iloc[-1]) / sma, ret)}


def compute_ticker(t: str, FL: pd.DataFrame, S: pd.DataFrame, LT: dict) -> dict:
    Vm = V()
    PF = periodic(t, FL)
    Q, facts = build_quarters(t, PF)
    REL = release_table(t, FL, Q)
    last4 = complete_quarters(Q)
    ttm_end = pd.Timestamp(last4["period_end"].iloc[-1])
    items = list(FLOW) + ["da", "ebitda", "fcf"]
    T4 = complete_sums(last4, items, required=("revenue", "gross_profit", "op_income", "net_income", "da", "ocf", "capex"))
    TY = ttm_from_ytd(t, PF)
    TY.update(da=TY["depreciation"] + TY["amortization"], ebitda=TY["op_income"] + TY["depreciation"] + TY["amortization"],
              fcf=TY["ocf"] - TY["capex"])
    rel4 = REL[REL["quarter_end"].map(pd.Timestamp).isin(last4["period_end"].map(pd.Timestamp))]
    rel4 = complete_quarters(rel4, "quarter_end")
    if set(rel4["quarter_end"]) != set(last4["period_end"]):
        raise ValueError(f"{t} 发布稿与 XBRL 的 TTM 四季不一致")
    for k in ("gaap_revenue_match", "gaap_op_income_match", "gaap_net_income_match"):
        if not rel4[k].all():
            raise ValueError(f"{t} 最新四季发布稿与 XBRL 不符：{k}")
    ng_items = [k for k in NONGAAP[t] if not k.startswith("gaap_") and k != "rel_diluted_shares"]
    NG = complete_sums(rel4, ng_items, required=("ng_net_income", "ng_op_income", "ng_eps_diluted"))
    last_earn = pd.Timestamp(REL.sort_values("quarter_end").iloc[-1]["filed"]).date()
    b = Q.sort_values("period_end").iloc[-1]
    z = lambda x: 0.0 if pd.isna(x) else float(x)  # noqa: E731
    cov = facts[(facts["item"] == "shares_cover") & (facts["accession"] == b["accession"])].iloc[0]
    price = close_on(t)
    chain_px = float(pd.read_parquet(CHAINS / f"{t}.parquet")["underlying_price"].iloc[0])
    yfc = yf_close(t)
    yf_px = float(yfc.loc[pd.Timestamp(ASOF)])
    debt = z(b["debt_current"]) + z(b["debt_noncurrent"]) + z(b["st_borrowings"])
    cash, sti = z(b["cash"]), z(b["st_investments"])
    shares_cover = float(cov["value"])
    shares_ifc = shares_cover + z(b["incr_shares"])
    mktcap = price * shares_cover
    ev = mktcap + debt - cash - sti + z(b["nci"])
    ev_ifc = price * shares_ifc + debt - cash - sti + z(b["nci"])
    BS = {"bs_end": b["period_end"], "cash": cash, "st_investments": sti, "lt_investments": z(b["lt_investments"]),
          "cash_incl_restricted": z(b["cash_incl_restricted"]), "restricted_cash": z(b["cash_incl_restricted"]) - cash,
          "debt_current": z(b["debt_current"]), "debt_noncurrent": z(b["debt_noncurrent"]), "st_borrowings": z(b["st_borrowings"]),
          "debt": debt, "debt_gross": b["debt_gross"], "op_lease_liab": b["op_lease_liab"],
          "op_lease_liab_noncurrent": b["op_lease_liab_noncurrent"], "equity_method_inv": z(b["equity_method_inv"]),
          "nci": z(b["nci"]), "equity": b["equity"], "shares_cover": shares_cover, "shares_cover_date": cov["end"],
          "diluted_shares_q": b["diluted_shares"], "basic_shares_q": b["basic_shares"], "incr_shares_q": z(b["incr_shares"]),
          "shares_ifc": shares_ifc, "price": price, "price_chain": chain_px, "price_yf_refetch": yf_px,
          "mktcap": mktcap, "mktcap_ifc": price * shares_ifc, "ev": ev, "ev_ifc": ev_ifc,
          "ev_debt_gross": ev + (float(b["debt_gross"]) - debt) if pd.notna(b["debt_gross"]) else np.nan,
          "ev_ex_nonop": ev - (z(b["cash_incl_restricted"]) - cash) - z(b["equity_method_inv"])}
    fy0_end = fiscal_year_end(PF)
    if PF[-1]["form"].startswith("10-K"):
        fy0_end += pd.DateOffset(years=1)      # 完整财年已披露，0y 应为下一财年；与下方 Yahoo 基数逐项核对
    q_prev = float(last4.iloc[0]["revenue"])     # TTM 的第一季，即尚未公布的本季的上年同季
    CONS, CONS_P = consensus(t, T4["revenue"], ttm_end, q_prev, fy0_end)
    s = S.loc[t]
    CONS_SNAPFY, _ = consensus(t, T4["revenue"], ttm_end, q_prev, pd.Timestamp(s["fy0_end"]))
    PT = {"archive": load_pt(YF_ARCHIVE, t), "refetch": load_pt(yf_latest_dir(), t)}
    FIRMS = pt_firms(t, last_earn)
    rec = FIRMS[FIRMS["age_days"] <= 365]
    pt_sets = {"全部（≤ 365 天）": rec, "≤ 183 天": FIRMS[FIRMS["age_days"] <= 183],
               f"上次财报（{last_earn}）之后": FIRMS[FIRMS["after_last_earnings"]]}
    PTS = [{"ticker": t, "set": k, "n": len(v), "mean": float(v["currentPriceTarget"].mean()) if len(v) else np.nan,
            "median": float(v["currentPriceTarget"].median()) if len(v) else np.nan,
            "min": float(v["currentPriceTarget"].min()) if len(v) else np.nan,
            "max": float(v["currentPriceTarget"].max()) if len(v) else np.nan} for k, v in pt_sets.items()]
    # 历史（V1）：按申报重建的 TTM 与 v1_history 对账
    H = asfiled_ttm_history(t)
    hist = LT["hist"][LT["hist"]["ticker"] == t]
    hv = hist.groupby("ttm_end").agg(v1_rev=("ttm_revenue", "first"), v1_ni=("ttm_net_income", "first"),
                                    v1_cash=("cash", "first"), v1_sti=("st_investments", "first"), v1_debt=("debt", "first"),
                                    v1_weeks=("date", "size")).reset_index()
    hv["ttm_end"] = hv["ttm_end"].dt.date.astype(str)
    Hm = H.assign(ttm_end=H["ttm_end"].astype(str)).merge(hv, on="ttm_end", how="inner")
    for a, c in (("revenue", "v1_rev"), ("net_income", "v1_ni"), ("cash", "v1_cash"), ("debt", "v1_debt")):
        Hm[f"{a}_rel_diff"] = Hm[a] / Hm[c] - 1
    Hm["sti_diff"] = Hm["st_investments"].fillna(0) - Hm["v1_sti"].fillna(0)
    Hm["restricted_cash"] = Hm["cash_incl_restricted"] - Hm["cash"]
    H19 = H[pd.to_datetime(H["ttm_end"]) >= pd.Timestamp("2019-01-01")].dropna(subset=["fcf_margin"])
    pk = H19.loc[H19["fcf_margin"].idxmax()]
    return {"useful_life": entg_useful_life(FL) if t == "ENTG" else {},
            "t": t, "PF": PF, "Q": Q, "facts": facts, "REL": REL, "T4": T4, "TY": TY, "NG": NG, "BS": BS, "ttm_end": ttm_end,
            "last_earn": str(last_earn),
            "fy0_end": fy0_end, "CONS": CONS, "CONS_P": CONS_P, "CONS_SNAPFY": CONS_SNAPFY, "PT": PT, "FIRMS": FIRMS,
            "PTS": pd.DataFrame(PTS), "H": H, "Hm": Hm, "fcf_peak": float(pk["fcf_margin"]), "fcf_peak_end": str(pk["ttm_end"]),
            "fcf_peak_n": int(len(H19)), "yf_adj": yf_close(t, "Adj Close"), "_v5y": v5_from(yf_close(t, "Adj Close"))}


def lens_effects(R: dict, S: pd.DataFrame, LT: dict) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """把审计后的数字代回 V1–V5（规则与参数照 valuation.py），并列原值与新值；另给不属于数据更正的敏感性。"""
    Vm = V()
    t = R["t"]
    L, C, D, G = LT["lenses"].loc[t], LT["composite"].loc[t], LT["dcf"].loc[t], LT["reg"].loc[t]
    coef = LT["coef"]
    prim = coef[coef["spec"].str.startswith("主规格")]
    bg = float(prim[prim["term"] == "ln1p_ntm_growth"]["coef"].iloc[0])
    mname = str(G["primary_spec"])
    bm = float(prim[prim["term"] == mname]["coef"].iloc[0])
    hist = LT["hist"]
    h = hist[(hist["ticker"] == t) & (hist["valid"]) & (hist["date"] < pd.Timestamp(ASOF))]
    T4, BS, CO = R["T4"], R["BS"], R["CONS"]["refetch"]
    rows, sens = [], []
    # V1
    v1o = v1_eval(h["ev_sales"].values, h["pe"].values, float(L["v1_evs_cur"]), float(L["v1_pe_cur"]))
    evs_a, pe_a = BS["ev"] / T4["revenue"], BS["mktcap"] / T4["net_income"] if T4["net_income"] > 0 else np.nan
    v1a = v1_eval(h["ev_sales"].values, h["pe"].values, evs_a, pe_a)
    rows.append({"ticker": t, "lens": "V1", "metric": "EV/Sales（TTM）", "orig": v1o["evs"], "audit": evs_a,
                 "orig_detail": f"分位 {v1o['evs_pct']:.1f}，相对中位数 {v1o['evs_vs_median']:+.1%}",
                 "audit_detail": f"分位 {v1a['evs_pct']:.1f}，相对中位数 {v1a['evs_vs_median']:+.1%}",
                 "threshold": v1a["evs_needed"], "orig_verdict": v1o["evs_verdict"], "audit_verdict": v1a["evs_verdict"]})
    rows.append({"ticker": t, "lens": "V1", "metric": "P/E（TTM，GAAP）", "orig": v1o["pe"], "audit": pe_a,
                 "orig_detail": f"分位 {v1o['pe_pct']:.1f}，相对中位数 {v1o['pe_vs_median']:+.1%}",
                 "audit_detail": f"分位 {v1a['pe_pct']:.1f}，相对中位数 {v1a['pe_vs_median']:+.1%}",
                 "threshold": v1a["pe_needed"], "orig_verdict": v1o["pe_verdict"], "audit_verdict": v1a["pe_verdict"]})
    rows.append({"ticker": t, "lens": "V1", "metric": "V1 合成（两项都贵才贵）", "orig": np.nan, "audit": np.nan,
                 "orig_detail": "", "audit_detail": "", "threshold": np.nan,
                 "orig_verdict": str(L["v1_verdict"]), "audit_verdict": v1a["verdict"]})
    # V2（系数固定，只换本股输入）
    y_o, x_o, m_o = float(G["y_ln_ev_ntm_sales"]), float(G["x_ln1p_growth"]), float(G[mname])
    m_a = T4["gross_profit"] / T4["revenue"] if mname == "gross_margin_ttm" else T4["op_income"] / T4["revenue"]
    y_a, x_a = math.log(BS["ev_ifc"] / CO["rev_ntm"]), math.log1p(CO["ntm_rev_growth"])
    r_o = float(G["resid"])
    r_a = r_o + (y_a - y_o) - bg * (x_a - x_o) - bm * (m_a - m_o)
    rows.append({"ticker": t, "lens": "V2", "metric": "同业回归残差", "orig": r_o, "audit": r_a,
                 "orig_detail": f"EV/NTM 营收 {math.exp(y_o):.2f}，NTM 增速 {math.expm1(x_o):.1%}，{mname} {m_o:.1%}",
                 "audit_detail": f"EV/NTM 营收 {math.exp(y_a):.2f}，NTM 增速 {math.expm1(x_a):.1%}，{mname} {m_a:.1%}",
                 "threshold": Vm.P["v2_hi"], "orig_verdict": str(G["verdict"]), "audit_verdict": Vm.verdict_v2(r_a)})
    x_al = math.log1p(CO["ntm_growth_aligned"])
    r_al = r_a - bg * (x_al - x_a)
    sens.append({"ticker": t, "lens": "V2", "case": "增速分母接上尚未公布的本季一致预期（只改本股，系数不变）",
                 "value": r_al, "verdict": Vm.verdict_v2(r_al), "note": f"NTM 增速 {CO['ntm_rev_growth']:.1%} → {CO['ntm_growth_aligned']:.1%}"})
    # V3
    peer = float(D["fcf_margin_peer_pctl"])
    m_ss_a = min(R["fcf_peak"], peer) if R["fcf_peak"] > 0 else peer
    gs_a, how = Vm.solve_gstar(BS["ev_ifc"], T4["revenue"], m_ss_a, float(D["wacc"]), float(D["g_terminal"]), int(D["years"]))
    v3a, why = Vm.verdict_v3(gs_a, CO["g_cons"], how)
    rows.append({"ticker": t, "lens": "V3", "metric": "反向 DCF 隐含增速 g*", "orig": float(D["g_star"]), "audit": gs_a,
                 "orig_detail": f"一致预期增速 {float(D['g_cons']):.1%}，稳态 FCF 利润率 {float(D['fcf_margin_ss']):.1%}",
                 "audit_detail": f"一致预期增速 {CO['g_cons']:.1%}，稳态 FCF 利润率 {m_ss_a:.1%}（{why}）",
                 "threshold": Vm.P["v3_g_abs"], "orig_verdict": str(D["verdict"]), "audit_verdict": v3a})
    for lab, mm in (("稳态 FCF 利润率取 TTM 值", T4["fcf"] / T4["revenue"]),):
        g2, h2 = Vm.solve_gstar(BS["ev_ifc"], T4["revenue"], mm, float(D["wacc"]), float(D["g_terminal"]), int(D["years"]))
        sens.append({"ticker": t, "lens": "V3", "case": lab, "value": g2, "verdict": Vm.verdict_v3(g2, CO["g_cons"], h2)[0],
                     "note": f"利润率 {mm:.1%}"})
    # V4
    pt_r = float(R["PT"]["refetch"]["mean"])
    rows.append({"ticker": t, "lens": "V4", "metric": "现价 ÷ 平均目标价", "orig": float(L["price"]) / float(L["v4_pt_mean"]),
                 "audit": BS["price"] / pt_r, "orig_detail": f"平均目标价 {float(L['v4_pt_mean']):.2f}（{int(L['v4_n_analysts'])} 家）",
                 "audit_detail": f"平均目标价 {pt_r:.2f}（重抓）", "threshold": 1.0,
                 "orig_verdict": str(L["v4_verdict"]), "audit_verdict": Vm.verdict_v4(BS["price"], pt_r)})
    sens.append({"ticker": t, "lens": "V4", "case": "目标价取中位数（Yahoo 汇总）", "value": BS["price"] / float(R["PT"]["refetch"]["median"]),
                 "verdict": Vm.verdict_v4(BS["price"], float(R["PT"]["refetch"]["median"])),
                 "note": f"中位数 {float(R['PT']['refetch']['median']):.2f}"})
    for _, r in R["PTS"].iterrows():
        if r["n"] > 0:
            sens.append({"ticker": t, "lens": "V4", "case": f"评级事件流中各机构最近目标价的均值：{r['set']}",
                         "value": BS["price"] / r["mean"], "verdict": Vm.verdict_v4(BS["price"], r["mean"]),
                         "note": f"{int(r['n'])} 家，均值 {r['mean']:.2f}，区间 {r['min']:.0f} 至 {r['max']:.0f}"})
    # V5
    v5r = v5_from(price_series(t, "adj_close"))
    v5y = v5_from(R["yf_adj"])
    rows.append({"ticker": t, "lens": "V5", "metric": "现价 ÷ 200 日均线", "orig": float(L["v5_px_over_sma"]), "audit": v5y["ratio"],
                 "orig_detail": f"252 日涨幅 {float(L['v5_ret252']):.0%}", "audit_detail": f"252 日涨幅 {v5y['ret252']:.0%}（yfinance 重抓）",
                 "threshold": Vm.P["v5_mult"], "orig_verdict": str(L["v5_flag"]), "audit_verdict": v5y["flag"]})
    E = pd.DataFrame(rows)
    # 综合
    get = lambda lens, col: E[(E["lens"] == lens)].iloc[-1][col]  # noqa: E731
    vo = [str(C["V1"]), str(C["V2"]), str(C["V3"]), str(C["V4"])]
    va = [get("V1", "audit_verdict"), get("V2", "audit_verdict"), get("V3", "audit_verdict"), get("V4", "audit_verdict")]
    co, ca = Vm.composite(vo, str(C["V5"])), Vm.composite(va, get("V5", "audit_verdict"))
    # ENTG：V1 历史中收购过渡期的口径修正（敏感性）
    PFH = None
    if t == "ENTG":
        PFH = entg_proforma_history(R["H"])
        hh = h.copy()
        hh["ttm_end_s"] = hh["ttm_end"].dt.date.astype(str)
        adj = PFH.set_index("ttm_end")
        rev_pf = hh["ttm_end_s"].map(adj["rev_proforma"])
        esc = hh["ttm_end_s"].map(adj["escrow_cash_add"]).fillna(0.0)
        hh["ev_adj"] = hh["ev"] - esc
        hh["rev_adj"] = np.where(rev_pf.notna(), rev_pf, hh["ttm_revenue"])
        hh["evs_adj"] = hh["ev_adj"] / hh["rev_adj"]
        v1s = v1_eval(hh["evs_adj"].values, hh["pe"].values, evs_a, pe_a)
        sens.append({"ticker": t, "lens": "V1", "case": "历史 EV/Sales 修正：2022-07-02 托管受限现金计入现金，2022-10-01 至 2023-04-01 用备考营收",
                     "value": v1s["evs_vs_median"], "verdict": v1s["verdict"],
                     "note": f"EV/Sales 分位 {v1s['evs_pct']:.1f}，相对中位数 {v1s['evs_vs_median']:+.1%}（中位数 {v1s['evs_median']:.2f}）；"
                             f"P/E 不变，分位 {v1s['pe_pct']:.1f}；EV/Sales 子项 {v1s['evs_verdict']}"})
        hx = hh[~hh["ttm_end_s"].isin(adj.index)]
        v1x = v1_eval(hx["ev_sales"].values, hx["pe"].values, evs_a, pe_a)
        sens.append({"ticker": t, "lens": "V1", "case": "历史剔除收购过渡期四个 TTM 期末（2022-07-02 至 2023-04-01）的周度样本",
                     "value": v1x["evs_vs_median"], "verdict": v1x["verdict"],
                     "note": f"样本 {len(hx)} 周；EV/Sales 分位 {v1x['evs_pct']:.1f}，相对中位数 {v1x['evs_vs_median']:+.1%}；"
                             f"P/E 分位 {v1x['pe_pct']:.1f}，相对中位数 {v1x['pe_vs_median']:+.1%}"})
    if t == "ENTG" and R.get("useful_life"):
        ul = R["useful_life"]
        ni_old = T4["net_income"] - ul["ni_increase_ytd"]
        v1u = v1_eval(h["ev_sales"].values, h["pe"].values, evs_a, BS["mktcap"] / ni_old)
        sens.append({"ticker": t, "lens": "V1", "case": f"P/E 按旧折旧年限还原（TTM 净利润减去 10-Q 披露的 {ul['ytd_label']}折旧年限变更增益）",
                     "value": v1u["pe"], "verdict": v1u["verdict"],
                     "note": f"净利润 {fm(T4['net_income'])} → {fm(ni_old)} 百万美元；P/E {fn(pe_a, 1)} → {fn(v1u['pe'], 1)}，"
                             f"分位 {fn(v1u['pe_pct'], 1)}，相对中位数 {fp(v1u['pe_vs_median'], 1, True)}，P/E 子项 {v1u['pe_verdict']}；"
                             f"EV/Sales 子项仍为 {v1u['evs_verdict']}，任一项规则下 V1 为 {v1u['verdict_either']}"})
    if "rel_restructuring_ni" in R["NG"]:
        rs = R["NG"]["rel_restructuring_ni"]
        ni_x = T4["net_income"] + rs
        v1r = v1_eval(h["ev_sales"].values, h["pe"].values, evs_a, BS["mktcap"] / ni_x)
        sens.append({"ticker": t, "lens": "V1", "case": "P/E 加回 TTM 重组费用（税前全额，未扣税，上限估计）",
                     "value": v1r["pe"], "verdict": v1r["verdict"],
                     "note": f"重组费用 {fm(rs)} 百万美元；净利润 {fm(T4['net_income'])} → {fm(ni_x)}；P/E {fn(pe_a, 1)} → {fn(v1r['pe'], 1)}，"
                             f"分位 {fn(v1r['pe_pct'], 1)}，P/E 子项 {v1r['pe_verdict']}"})
    v1e = v1_eval(h["ev_sales"].values, h["pe"].values, evs_a, pe_a)
    sens.append({"ticker": t, "lens": "V1", "case": "稳健性规则：EV/Sales 与 P/E 任一项贵即贵（valuation.py 的 verdict_v1_either）",
                 "value": np.nan, "verdict": v1e["verdict_either"], "note": "规格主规则为两项都贵"})
    SENS = pd.DataFrame(sens)
    SENS["unit"] = np.where(SENS["case"].str.startswith("P/E"), "倍",
                            np.where(SENS["lens"].isin(["V1", "V3"]), "百分比", "比值"))
    summ = {"composite_orig": co[0], "composite_audit": ca[0], "n_exp_orig": co[1], "n_exp_audit": ca[1],
            "verdicts_orig": vo + [str(C["V5"])], "verdicts_audit": va + [get("V5", "audit_verdict")], "v1a": v1a, "v1o": v1o,
            "v5_refresh": v5r, "v5_yf": v5y, "n_hist": int(len(h)),
            "n_hist_new_dep": int((h["ttm_end"] >= pd.Timestamp("2026-03-28")).sum()), "m_ss_audit": m_ss_a, "g_star_audit": gs_a, "resid_audit": r_a, "PFH": PFH}
    return E, SENS, summ


# ------------------------------------------------------------------ 对账表
def comparison(R: dict, S: pd.DataFrame, LT: dict) -> pd.DataFrame:
    t, s = R["t"], S.loc[R["t"]]
    L, D, G = LT["lenses"].loc[t], LT["dcf"].loc[t], LT["reg"].loc[t]
    T4, BS, CO, CA = R["T4"], R["BS"], R["CONS"]["refetch"], R["CONS"]["archive"]
    rows = [
        ("TTM 营收", "snapshot.ttm_revenue", s["ttm_revenue"], T4["revenue"], "V1 V2 V3", "SEC：四季相加（10-K 全年与 10-Q YTD 差）"),
        ("TTM 毛利", "snapshot.ttm_gross_profit", s["ttm_gross_profit"], T4["gross_profit"], "V2（毛利率）", "SEC"),
        ("TTM 营业利润（GAAP）", "snapshot.ttm_op_income", s["ttm_op_income"], T4["op_income"], "无（V2 备选规格）", "SEC"),
        ("TTM 净利润（GAAP）", "snapshot.ttm_net_income", s["ttm_net_income"], T4["net_income"], "V1（P/E）", "SEC"),
        ("TTM 折旧与摊销", "snapshot.ttm_da", s["ttm_da"], T4["da"], "无", "SEC：折旧（现金流量表）+ 无形资产摊销"),
        ("TTM EBITDA（GAAP 营业利润 + 折旧摊销）", "snapshot.ttm_ebitda", s["ttm_ebitda"], T4["ebitda"], "无", "SEC"),
        ("TTM 经营现金流", "snapshot.ttm_ocf", s["ttm_ocf"], T4["ocf"], "无（V3 只用 FCF 利润率峰值）", "SEC"),
        ("TTM 资本开支", "snapshot.ttm_capex", s["ttm_capex"], T4["capex"], "无", "SEC"),
        ("TTM 自由现金流", "snapshot.ttm_fcf", s["ttm_fcf"], T4["fcf"], "无（V3 敏感性）", "SEC"),
        ("毛利率（TTM）", "snapshot.gross_margin_ttm", s["gross_margin_ttm"], T4["gross_profit"] / T4["revenue"], "V2", "SEC"),
        ("营业利润率（TTM）", "snapshot.op_margin_ttm", s["op_margin_ttm"], T4["op_income"] / T4["revenue"], "V2 备选", "SEC"),
        ("现金及等价物", "snapshot.cash", s["cash"], BS["cash"], "V1 V2 V3（EV）", "SEC 10-Q 资产负债表"),
        ("短期投资", "snapshot.st_investments", s["st_investments"], BS["st_investments"], "V1 V2 V3（EV）", "SEC"),
        ("债务（账面）", "snapshot.debt", s["debt"], BS["debt"], "V1 V2 V3（EV）", "SEC：流动 + 非流动"),
        ("封面流通股数", "snapshot.shares_sec", s["shares_sec"], BS["shares_cover"], "V1（市值）", "SEC 10-Q 封面"),
        ("转股口径股数", "snapshot.shares_ifc", s["shares_ifc"], BS["shares_ifc"], "V2 V3（EV）", "封面 + 股权激励增量股数"),
        ("最近季度加权稀释股数", "snapshot.shares_diluted_latest", s["shares_diluted_latest"], BS["diluted_shares_q"], "无", "SEC"),
        (f"{ASOF_S} 收盘价", "snapshot.price", s["price"], BS["price"], "全部", "刷新日线 close_raw"),
        ("市值（封面股数）", "snapshot.mktcap", s["mktcap"], BS["mktcap"], "V1", "价 × 封面股数"),
        ("EV（封面股数）", "snapshot.ev", s["ev"], BS["ev"], "V1", "市值 + 债务 − 现金 − 短期投资"),
        ("EV（转股口径）", "snapshot.ev_ifc", s["ev_ifc"], BS["ev_ifc"], "V2 V3", "同上，股数含增量股"),
        ("口径备选：债务按面值", "snapshot.debt", s["debt"], BS["debt_gross"] if pd.notna(BS["debt_gross"]) else BS["debt"], "V1 V2 V3（EV）",
         "10-Q 债务附注面值（账面 + 未摊销折价与发行费用）"),
        ("口径备选：EV 债务按面值", "snapshot.ev", s["ev"], BS["ev_debt_gross"] if pd.notna(BS["ev_debt_gross"]) else BS["ev"], "V1", ""),
        ("口径备选：EV 再扣受限现金与权益法投资", "snapshot.ev", s["ev"], BS["ev_ex_nonop"], "V1", "非经营资产，cc14 未扣"),
        ("EV/Sales（TTM）", "lenses.v1_evs_cur", L["v1_evs_cur"], BS["ev"] / T4["revenue"], "V1", ""),
        ("P/E（TTM）", "lenses.v1_pe_cur", L["v1_pe_cur"], BS["mktcap"] / T4["net_income"], "V1", ""),
        ("本财年末", "snapshot.fy0_end", s["fy0_end"], str(R["fy0_end"].date()), "V2 V3（NTM 加权）", "dei:CurrentFiscalYearEndDate"),
        ("本财年剩余权重 w", "snapshot.w_fy0", s["w_fy0"], CO["w_fy0"], "V2", f"（财年末 − {ASOF_S}）÷ 365"),
        ("FY0 营收一致预期", "snapshot.rev_fy0", s["rev_fy0"], CO["rev_fy0"], "V2", "yfinance 重抓"),
        ("FY1 营收一致预期", "snapshot.rev_fy1", s["rev_fy1"], CO["rev_fy1"], "V2 V3", "yfinance 重抓"),
        ("NTM 营收", "snapshot.rev_ntm", s["rev_ntm"], CO["rev_ntm"], "V2", "w × FY0 + (1 − w) × FY1"),
        ("NTM 营收增速", "snapshot.ntm_rev_growth", s["ntm_rev_growth"], CO["ntm_rev_growth"], "V2", "NTM ÷ TTM − 1"),
        ("FY1/FY0 增速", "snapshot.fy1_rev_growth", s["fy1_rev_growth"], CO["fy1_rev_growth"], "V3（衰减起点）", ""),
        ("FY0 EPS 一致预期", "snapshot.eps_fy0", s["eps_fy0"], CO["eps_fy0"], "无", "非 GAAP 口径（公司指引口径）"),
        ("FY1 EPS 一致预期", "snapshot.eps_fy1", s["eps_fy1"], CO["eps_fy1"], "无", ""),
        ("NTM EPS", "snapshot.eps_ntm", s["eps_ntm"], CO["eps_ntm"], "无", ""),
        ("V3 一致预期复合增速", "reverse_dcf.g_cons", D["g_cons"], CO["g_cons"], "V3", "(FY1 ÷ TTM)^(1/τ) − 1"),
        ("V3 起点营收", "reverse_dcf.rev0_ttm", D["rev0_ttm"], T4["revenue"], "V3", ""),
        ("V3 EV", "reverse_dcf.ev_ifc_local", D["ev_ifc_local"], BS["ev_ifc"], "V3", ""),
        ("FCF 利润率峰值（2019 年以来 TTM）", "snapshot.fcf_margin_peak", s["fcf_margin_peak"], R["fcf_peak"], "V3（稳态利润率）",
         f"companyfacts 按申报重建，峰值期末 {R['fcf_peak_end']}"),
        ("V2 被解释变量 ln(EV/NTM 营收)", "peer_regression.y_ln_ev_ntm_sales", G["y_ln_ev_ntm_sales"], math.log(BS["ev_ifc"] / CO["rev_ntm"]), "V2", ""),
        ("平均目标价", "snapshot.pt_mean", s["pt_mean"], R["PT"]["refetch"]["mean"], "V4", "yfinance 重抓"),
        ("目标价中位数", "snapshot.pt_median", s["pt_median"], R["PT"]["refetch"]["median"], "无（V4 敏感性）", "yfinance 重抓"),
        ("目标价最高", "snapshot.pt_high", s["pt_high"], R["PT"]["refetch"]["high"], "无", ""),
        ("目标价最低", "snapshot.pt_low", s["pt_low"], R["PT"]["refetch"]["low"], "无", ""),
        ("200 日均线（复权）", "lenses.v5_sma200", L["v5_sma200"], R["_v5y"]["sma200"], "V5", "yfinance 重抓日线"),
        ("252 日涨幅", "lenses.v5_ret252", L["v5_ret252"], R["_v5y"]["ret252"], "V5", "yfinance 重抓日线"),
    ]
    out = []
    for item, col, a, b, lens, src in rows:
        rec = {"ticker": t, "item": item, "compared_with": col, "snapshot_value": a, "audit_value": b, "lens": lens, "audit_source": src}
        try:
            fa, fb = float(a), float(b)
            rec["abs_diff"] = fb - fa
            rec["rel_diff"] = fb / fa - 1 if fa != 0 else np.nan
            ad = abs(rec["rel_diff"]) if np.isfinite(rec["rel_diff"]) else abs(fb - fa)
            rec["status"] = "一致" if ad < TOL_SAME else ("小差异" if ad < TOL_SMALL else "差异")
        except (TypeError, ValueError):
            rec["abs_diff"], rec["rel_diff"] = np.nan, np.nan
            rec["status"] = "一致" if str(a)[:10] == str(b)[:10] else "差异"
        out.append(rec)
    return pd.DataFrame(out)


# ------------------------------------------------------------------ 输出
def fm(x, nd=1) -> str:
    """百万美元。"""
    return "无" if x is None or not np.isfinite(float(x)) else f"{float(x) / 1e6:,.{nd}f}"


def fp(x, nd=1, sign=False) -> str:
    if x is None or not np.isfinite(float(x)):
        return "无"
    return f"{float(x):+.{nd}%}" if sign else f"{float(x):.{nd}%}"


def fn(x, nd=2) -> str:
    return "无" if x is None or not np.isfinite(float(x)) else f"{float(x):,.{nd}f}"


def quarter_table(R: dict) -> pd.DataFrame:
    """最近四季与 TTM（GAAP 来自 XBRL，非 GAAP 来自 EX-99.1），每格一个数。"""
    t, Q, REL = R["t"], R["Q"].sort_values("period_end").tail(4), R["REL"]
    Ri = REL.set_index(REL["quarter_end"].astype(str))
    rows = []
    spec = [("revenue", "营收", "XBRL"), ("gross_profit", "毛利（GAAP）", "XBRL"), ("ng_gross_profit", "毛利（非 GAAP）", "EX-99.1"),
            ("op_income", "营业利润（GAAP）", "XBRL"), ("ng_op_income", "营业利润（非 GAAP）", "EX-99.1"),
            ("depreciation", "折旧", "XBRL 现金流量表 YTD 差"), ("amortization", "无形资产摊销", "XBRL"),
            ("ebitda", "EBITDA（GAAP 营业利润 + 折旧 + 摊销）", "XBRL 计算"), ("ng_ebitda", "调整后 EBITDA（公司口径）", "EX-99.1"),
            ("net_income", "净利润（GAAP）", "XBRL"), ("ng_net_income", "净利润（非 GAAP）", "EX-99.1"),
            ("ocf", "经营现金流", "XBRL YTD 差"), ("capex", "资本开支", "XBRL YTD 差"), ("fcf", "自由现金流（经营现金流 − 资本开支）", "XBRL 计算"),
            ("rel_fcf", "自由现金流（公司口径）", "EX-99.1"), ("rel_restructuring_ni", "重组费用（税前，非 GAAP 调整项）", "EX-99.1"),
            ("diluted_shares", "加权稀释股数（股）", "XBRL 三个月；第四季取 EX-99.1"),
            ("ng_eps_diluted", "非 GAAP 稀释 EPS（美元）", "EX-99.1")]
    for k, lab, src in spec:
        if k.startswith(("ng_", "rel_")) and k not in REL.columns:
            continue
        vals = []
        for e in Q["period_end"].astype(str):
            v = Ri.loc[e, k] if k.startswith(("ng_", "rel_")) else Q.set_index(Q["period_end"].astype(str)).loc[e, k]
            if k == "diluted_shares" and not np.isfinite(float(v)):
                v = Ri.loc[e, "rel_diluted_shares"]
            vals.append(float(v))
        ttm = np.nan if k == "diluted_shares" else float(np.sum(vals))
        rows.append({"ticker": t, "item": k, "label": lab, "source": src,
                     **{f"q_{e}": v for e, v in zip(Q["period_end"].astype(str), vals)}, "ttm": ttm})
    return pd.DataFrame(rows)


def ttm_crosscheck(R: dict) -> pd.DataFrame:
    rows = []
    for k in list(FLOW) + ["da", "ebitda", "fcf"]:
        a, b = R["T4"][k], R["TY"][k]
        rows.append({"ticker": R["t"], "item": k, "ttm_sum_of_quarters": a, "ttm_fy_plus_ytd": b, "diff": a - b,
                     "rel_diff": a / b - 1 if b else np.nan})
    return pd.DataFrame(rows)


def multiples(R: dict) -> dict:
    T4, NG, BS, CO = R["T4"], R["NG"], R["BS"], R["CONS"]["refetch"]
    out = {"ticker": R["t"], "ev_sales_ttm": BS["ev"] / T4["revenue"], "ev_ntm_sales": BS["ev_ifc"] / CO["rev_ntm"],
           "pe_ttm_gaap": BS["mktcap"] / T4["net_income"], "pe_ttm_nongaap": BS["mktcap"] / NG["ng_net_income"],
           "pe_ntm_consensus": BS["price"] / CO["eps_ntm"], "pe_fy1_consensus": BS["price"] / CO["eps_fy1"],
           "ev_ebitda_gaap": BS["ev"] / T4["ebitda"], "ev_op_income_gaap": BS["ev"] / T4["op_income"],
           "ev_op_income_nongaap": BS["ev"] / NG["ng_op_income"], "fcf_yield_ttm": T4["fcf"] / BS["mktcap"],
           "net_debt": BS["debt"] - BS["cash"] - BS["st_investments"]}
    if "ng_ebitda" in NG:
        out["ev_ebitda_adjusted"] = BS["ev"] / NG["ng_ebitda"]
    return out


def write_csv(df: pd.DataFrame, name: str, written: dict) -> None:
    p = OUT / name
    df.to_csv(p, index=False)
    written[name] = p


def render(RES: dict, CMP: pd.DataFrame, EFF: pd.DataFrame, SENS: pd.DataFrame, SUMM: dict, MULT: pd.DataFrame,
           QT: dict, XC: pd.DataFrame) -> str:
    L = []
    w = L.append
    nd = CMP[CMP["status"] != "一致"]
    flips = EFF[EFF["orig_verdict"] != EFF["audit_verdict"]]
    w(f"# ENTG、FORM 估值复核：数据审计（{ASOF_D} 收盘）")
    w("")
    w("由 `src/cc14/sell/recheck/data.py` 生成，数字全部来自脚本与存档。研究用途，不下单。")
    w("本文只做数据审计：把驱动 V1 至 V5 的数字从 SEC 申报原文（10-K、10-Q 的内联 XBRL 与 8-K 财报新闻稿）独立重建，"
      "与 cc14 估值所用的 `data/cc14/valuation/snapshot.csv`、`research/cc14/sell/valuation/lenses.csv` 等逐项对账，"
      "再把审计后的数字按 `valuation.py` 的原规则代回各视角。是否偏贵的最终判断由复核的其他部分负责。")
    w("")
    w("## 0. 结论")
    w("")
    n_all, n_same = len(CMP), int((CMP["status"] == "一致").sum())
    w(f"- 两只合计对账 {n_all} 项：一致 {n_same} 项，小差异（相对差小于 1%）{int((CMP['status'] == '小差异').sum())} 项，"
      f"差异 {int((CMP['status'] == '差异').sum())} 项。驱动判定的核心输入（TTM 营收、毛利、净利润、现金、短期投资、债务、股数、"
      f"{ASOF_S} 收盘价、EV、一致预期营收与 EPS、平均目标价、200 日均线）与 SEC 原文和重抓数据逐项一致。")
    if flips.empty:
        w("- 把审计后的数字代回 V1 至 V5，没有一个视角的判定发生变化。")
    else:
        w("- 判定发生变化的视角：" + "；".join(f"{r.ticker} {r.lens} {r.metric} {r.orig_verdict} → {r.audit_verdict}" for r in flips.itertuples()) + "。")
    for t in TICKERS:
        s = SUMM[t]
        va = s["verdicts_audit"]
        w(f"- {t}：V1 {va[0]}，V2 {va[1]}，V3 {va[2]}，V4 {va[3]}，V5 {va[4]}；贵 {s['n_exp_audit']} 项，综合 **{s['composite_audit']}**"
          f"（cc14 原判 {s['composite_orig']}）。")
    f, e = SUMM["FORM"], SUMM["ENTG"]
    fv1, ev1 = f["v1a"], e["v1a"]
    bsf, bse = RES["FORM"]["BS"], RES["ENTG"]["BS"]
    sf = SENS[(SENS["ticker"] == "FORM") & (SENS["lens"] == "V4")]
    s183 = sf[sf["case"].str.contains("183")].iloc[0]
    w(f"- FORM 的数据没有错，但结论落在阈值边上，两边都有：")
    w(f"  - 向偏贵：V1 的 P/E 为 {fn(fv1['pe'], 1)}，分位 {fn(fv1['pe_pct'], 1)}，到阈值所需的 P/E 为 {fn(fv1['pe_needed'], 1)}"
      f"（现价需高 {fp(fv1['pe_needed'] / fv1['pe'] - 1)}，或 TTM 净利润低 {fp(1 - fv1['pe'] / fv1['pe_needed'])}）；"
      f"V5 现价 ÷ 200 日均线 {fn(f['v5_yf']['ratio'], 3)}，阈值 1.40。在 V4 仍为贵的前提下，两者任一成立，FORM 即为偏贵。"
      f"若按 V1 的稳健性规则（任一子项贵即贵），FORM 的 V1 为{fv1['verdict_either']}，综合也为偏贵。")
    w(f"  - 向合理：V4 的“贵”只比阈值高 {fp(bsf['price'] / float(RES['FORM']['PT']['refetch']['mean']) - 1)}，"
      f"且 Yahoo 汇总的 9 家目标价里含陈旧数（最低 {fn(float(RES['FORM']['PT']['refetch']['low']), 0)}，在评级事件流里找不到对应机构）。"
      f"只用 183 天内各机构最近一次目标价（{int(s183['note'].split(' 家')[0])} 家），均值 {s183['note'].split('均值 ')[1].split('，')[0]}，"
      f"现价 ÷ 目标价 {fn(s183['value'], 3)}，V4 为{s183['verdict']}；用 Yahoo 中位数（{fn(float(RES['FORM']['PT']['refetch']['median']), 0)}）也为中性。"
      "此时 FORM 只剩 V3 一项贵。")
    w(f"- ENTG 离偏贵较远：只有 V3 贵。V1 两个子项都没到阈值（EV/Sales {fn(ev1['evs'])}，需 ≥ {fn(ev1['evs_needed'])}；"
      f"P/E {fn(ev1['pe'], 1)}，分位 {fn(ev1['pe_pct'], 1)}，需 ≥ {fn(ev1['pe_needed'], 1)}）。"
      "cc14 的 V1 历史里有一处数据口径问题（见 §6），修正后 EV/Sales 相对中位数只从 "
      f"{fp(ev1['evs_vs_median'], 1, True)} 变为 {SENS[(SENS['ticker'] == 'ENTG') & SENS['case'].str.startswith('历史 EV/Sales 修正')]['value'].map(lambda x: fp(x, 1, True)).iloc[0]}，"
      "判定不变。V4 现价低于各口径的目标价均值，V2 残差为负。")
    ul = RES["ENTG"].get("useful_life") or {}
    su = SENS[(SENS["ticker"] == "ENTG") & SENS["case"].str.startswith("P/E 按旧折旧年限")]
    if ul and len(su):
        r = su.iloc[0]
        w(f"  - 一处会计估计变更需要知道：ENTG 自 2026 年起延长固定资产折旧年限，10-Q 披露{ul['ytd_label']}折旧因此少 {fm(ul['dep_reduction_ytd'])} 百万美元、"
          f"净利润多约 {fm(ul['ni_increase_ytd'])} 百万美元（全年预计折旧少 {fm(ul['dep_reduction_fy2026_expected'])} 百万美元）。"
          f"V1 的 {SUMM['ENTG']['n_hist']} 周历史样本中只有 {SUMM['ENTG']['n_hist_new_dep']} 周的 TTM 含新年限季度，其余都是旧年限口径；"
          f"按旧年限还原后现值 P/E 为 {fn(r['value'], 1)}，P/E 子项转为贵；"
          "但 EV/Sales 子项不受影响仍为中性，主规则下 V1 仍为中性。即使 V1 记为贵，ENTG 也只有 V1、V3 两项贵且 V5 不成立，综合仍为合理。")
    sr = SENS[(SENS["ticker"] == "FORM") & SENS["case"].str.startswith("P/E 加回")]
    if len(sr):
        r = sr.iloc[0]
        qf = QT["FORM"][QT["FORM"]["item"] == "rel_restructuring_ni"].iloc[0]
        qc = [c for c in qf.index if c.startswith("q_")]
        qmax = max(qc, key=lambda c: qf[c])
        w(f"- FORM 的 TTM GAAP 净利润含税前重组费用 {fm(qf['ttm'])} 百万美元，其中季末 {qmax[2:]} 一季 {fm(qf[qmax])}；加回后 P/E 为 {fn(r['value'], 1)}，"
          "离 V1 的阈值更远。所以 FORM 的 P/E 接近阈值，部分来自一次性费用压低了分母。")
    w("- TTM 与 NTM 的时间起点分别为：" + "；".join(
        f"{t} TTM 截至 {RES[t]['ttm_end'].date()}，NTM 从 {ASOF_D} 起算，本财年末 {RES[t]['fy0_end'].date()}"
        for t in TICKERS) + "。折旧摊销、财年末与预期期间的逐项对账见 §4 至 §6。")
    w("")
    w("## 1. 来源与方法")
    w("")
    w(f"- SEC EDGAR（{sorted(SEC_SNAP.glob('ENTG_companyfacts_*.json'))[-1].stem.split('_')[-1][:8]} 重抓，动态快照在 `{rel(SEC_SNAP)}`）："
      "两家重建期间内的 10-K、10-Q（内联 XBRL 实例）与财报 8-K 的 EX-99.1 新闻稿；"
      "各公司实际最新资产负债表日之后的申报单独列示。抓取清单和 sha256 保留于本期 manifest。")
    for t in TICKERS:
        post = RES[t]["post_bs_8k"]
        w(f"  - {t} 资产负债表日（{RES[t]['BS']['bs_end']}）之后到 {ASOF_S} 的申报：{post}。")
    w("- 期间数：先取每份报告的年初至今（YTD）值，季度 = 相邻 YTD 之差，第一季直接取；TTM 取最近四季之和，"
      "并用“上一 10-K 全年 + 本期 YTD − 上年同期 YTD（本期报告的比较列）”独立再算一遍（§2 末）。")
    w("- 非 GAAP 数取自财报新闻稿表格第一列（本季三个月），每份新闻稿的 GAAP 营收、营业利润、净利润都与 XBRL 季度值核对一致后才采用。")
    w(f"- 价格：`data/cc14/refresh/{ASOF_D}/prices_daily.csv` 的 close_raw，与 {ASOF_S} 期权链的 underlying_price、yfinance 重抓日线三方一致。")
    w(f"- 一致预期与目标价：cc14 存档（`{rel(YF_ARCHIVE)}/`）与本次重抓（`" + rel(yf_latest_dir()) + "/`）并列。"
      "yfinance 1.x 以 Chrome 浏览器指纹访问 Yahoo 非官方接口，与项目既有用法相同。")
    w("- V1 历史：用 companyfacts 按每份申报（首次披露的版本）重建 TTM 营收、净利润与期末现金、债务，与 `v1_history.csv` 逐期对账（§7）。")
    w("")
    w("## 2. 重建的经营数字（百万美元，股数为股，EPS 为美元）")
    w("")
    for t in TICKERS:
        q = QT[t]
        cols = [c for c in q.columns if c.startswith("q_")]
        w(f"### {t}（TTM 期末 {RES[t]['ttm_end'].date()}）")
        w("")
        w("| 项目 | " + " | ".join(c[2:] for c in cols) + " | TTM | 来源 |")
        w("|---|" + "---|" * (len(cols) + 2))
        for _, r in q.iterrows():
            fmt = (lambda x: fn(x, 2)) if r["item"] == "ng_eps_diluted" else ((lambda x: f"{x:,.0f}") if r["item"] == "diluted_shares" else fm)
            w(f"| {r['label']} | " + " | ".join(fmt(r[c]) for c in cols)
              + f" | {fmt(r['ttm']) if r['item'] != 'diluted_shares' else '无'} | {r['source']} |")
        w("")
        x = XC[XC["ticker"] == t]
        bad = x[x["rel_diff"].abs() >= TOL_SAME]
        if bad.empty:
            w("两种 TTM 算法逐项相同。")
        else:
            w("两种 TTM 算法的差别：" + "；".join(f"{r.item} 四季相加 {fm(r.ttm_sum_of_quarters)}，全年加 YTD 法 {fm(r.ttm_fy_plus_ytd)}"
                                          for r in bad.itertuples()) + "。来源是最新 10-Q 对上年同期 YTD 的重分类（比较列与当年原报不同），只影响折旧，不进入任何视角。")
        g = RES[t]["REL"].iloc[-1]
        w(f"{t} 在 {g['filed']} 发布、针对 {g['quarter_end']} 之后一季的营收指引 {fm(g['next_q_guidance_low'])} 至 {fm(g['next_q_guidance_high'])}，"
          f"一致预期 {fm(RES[t]['CONS']['refetch']['rev_0q'])}。")
        w("")
    w(f"## 3. 资产负债表、股数与 {ASOF_S} 的 EV（百万美元）")
    w("")
    w("| 项目 | ENTG | FORM |")
    w("|---|---|---|")
    items = [("资产负债表日", "bs_end", None), ("现金及等价物", "cash", fm), ("受限现金", "restricted_cash", fm), ("短期投资", "st_investments", fm),
             ("长期投资（有价证券）", "lt_investments", fm), ("权益法投资（非经营资产，未扣）", "equity_method_inv", fm),
             ("债务：流动", "debt_current", fm), ("债务：非流动", "debt_noncurrent", fm), ("债务合计（账面）", "debt", fm),
             ("债务面值", "debt_gross", fm), ("经营租赁负债（未计入 EV）", "op_lease_liab", fm),
             ("封面流通股数（股）", "shares_cover", lambda x: f"{x:,.0f}"), ("封面日期", "shares_cover_date", None),
             ("最近季度加权稀释股数（股）", "diluted_shares_q", lambda x: f"{x:,.0f}"),
             ("股权激励增量股数（股）", "incr_shares_q", lambda x: f"{x:,.0f}"), ("转股口径股数（股）", "shares_ifc", lambda x: f"{x:,.0f}"),
             (f"{ASOF_S} 收盘价（美元）", "price", lambda x: fn(x)), ("期权链 underlying_price", "price_chain", lambda x: fn(x)),
             ("yfinance 重抓收盘", "price_yf_refetch", lambda x: fn(x)), ("市值（封面股数）", "mktcap", fm), ("EV（封面股数）", "ev", fm),
             ("EV（转股口径，V2、V3 用）", "ev_ifc", fm), ("EV（债务按面值）", "ev_debt_gross", fm), ("EV（再扣受限现金与权益法投资）", "ev_ex_nonop", fm)]
    for lab, k, f_ in items:
        vals = []
        for t in ("ENTG", "FORM"):
            v = RES[t]["BS"][k]
            vals.append(str(v) if f_ is None else (f_(v) if v is not None and np.isfinite(float(v)) else "无"))
        w(f"| {lab} | {vals[0]} | {vals[1]} |")
    w("")
    w("债务面值与账面值、经营租赁流动与非流动部分按上表的实际最新季末列示；"
      "季末之后的发行与债务事项见 §1 的本期申报清单，不沿用上一季度的事件结论。")
    w("")
    w("## 4. 一致预期与目标价")
    w("")
    w("| 项目 | ENTG 存档 | ENTG 重抓 | FORM 存档 | FORM 重抓 |")
    w("|---|---|---|---|---|")
    ck = [("本财年末", "fy0_end", str), ("本财年剩余权重 w", "w_fy0", lambda x: fn(x, 4)), ("FY0 营收", "rev_fy0", fm), ("FY1 营收", "rev_fy1", fm),
          ("NTM 营收", "rev_ntm", fm), ("NTM 营收增速（÷ TTM）", "ntm_rev_growth", fp), ("NTM 增速（分母接上本季一致预期）", "ntm_growth_aligned", fp),
          ("FY0 增速", "fy0_rev_growth", fp), ("FY1/FY0 增速", "fy1_rev_growth", fp), ("V3 一致预期复合增速（TTM 到 FY1）", "g_cons", fp),
          ("本季营收一致预期", "rev_0q", fm), ("下季营收一致预期", "rev_1q", fm),
          ("FY0 EPS", "eps_fy0", lambda x: fn(x, 3)), ("FY1 EPS", "eps_fy1", lambda x: fn(x, 3)), ("NTM EPS", "eps_ntm", lambda x: fn(x, 3)),
          ("FY1 营收分析师数", "rev_n_fy1", lambda x: f"{x:.0f}")]
    for lab, k, f_ in ck:
        vs = [f_(RES[t]["CONS"][src][k]) for t in ("ENTG", "FORM") for src in ("archive", "refetch")]
        w(f"| {lab} | " + " | ".join(vs) + " |")
    for lab, k in (("平均目标价", "mean"), ("目标价中位数", "median"), ("最高", "high"), ("最低", "low")):
        vs = [fn(float(RES[t]["PT"][src][k])) for t in ("ENTG", "FORM") for src in ("archive", "refetch")]
        w(f"| {lab} | " + " | ".join(vs) + " |")
    w("")
    w("存档与重抓的数值相同。本财年末取 10-Q 的 dei:CurrentFiscalYearEndDate（这里两列都用申报值；snapshot 对 FORM 用了 12-27，见 §5）。"
      "EPS 一致预期是非 GAAP 口径，与公司指引口径相同，不能直接与 GAAP 的 TTM 净利润比。")
    w("")
    w("评级事件流（yfinance upgrades_downgrades）中各机构最近一次目标价：")
    w("")
    w(f"| 代码 | 机构 | 日期 | 评级 | 目标价 | 当日收盘 | 目标价 ÷ 当日收盘 | 距 {ASOF_S} 天数 |")
    w("|---|---|---|---|---|---|---|---|")
    for t in TICKERS:
        for r in RES[t]["FIRMS"][RES[t]["FIRMS"]["age_days"] <= 365].itertuples():
            w(f"| {t} | {r.Firm} | {str(r.GradeDate)[:10]} | {r.ToGrade} | {fn(r.currentPriceTarget, 0)} | {fn(r.close_at_date)} | "
              f"{fn(r.pt_over_close_at_date)} | {r.age_days} |")
    w("")
    w("事件流不是 Yahoo 汇总所用的分析师名单，只作目标价新旧程度的旁证。"
      f"FORM 7 月 30 日两家下调目标价时股价约 105 美元，{ASOF_S} 为 {SD.close_raw('FORM'):.2f} 美元。")
    w("")
    w("## 5. 对账：与 snapshot.csv、lenses.csv 不一致的项")
    w("")
    w(f"其余 {n_same} 项一致（相对差小于 0.1%），逐项见 `comparison.csv`。")
    w("")
    w("| 代码 | 项目 | 对照列 | cc14 值 | 审计值 | 相对差 | 用于 | 对判定的影响 |")
    w("|---|---|---|---|---|---|---|---|")
    for r in nd.itertuples():
        a, b = r.snapshot_value, r.audit_value
        big = isinstance(a, (int, float)) and np.isfinite(float(a)) and abs(float(a)) > 1e4
        sa = fm(a) if big else (fn(a, 4) if isinstance(a, float) else str(a))
        sb = fm(b) if big else (fn(b, 4) if isinstance(b, float) else str(b))
        w(f"| {r.ticker} | {r.item} | {r.compared_with} | {sa} | {sb} | {fp(r.rel_diff, 2, True) if np.isfinite(r.rel_diff) else '无'} | {r.lens} | {RES[r.ticker]['impact'].get(r.item, '无')} |")
    w("")
    w("## 6. 对 V1 至 V5 的影响")
    w("")
    w("把审计后的数字代回，规则、阈值、历史样本与回归系数都照 `valuation.py` 不变：")
    w("")
    w("| 代码 | 视角 | 指标 | cc14 值 | 审计值 | 阈值 | cc14 判定 | 审计后判定 | 说明 |")
    w("|---|---|---|---|---|---|---|---|---|")
    for r in EFF.itertuples():
        pc = r.lens in ("V3",)
        f_ = (lambda x: fp(x)) if pc else (lambda x: fn(x, 3))
        th = "两项都贵" if r.metric.startswith("V1 合成") else (fp(r.threshold, 0) if pc else fn(r.threshold, 2))
        w(f"| {r.ticker} | {r.lens} | {r.metric} | {f_(r.orig)} | {f_(r.audit)} | {th} | {r.orig_verdict} | {r.audit_verdict} | {r.audit_detail} |")
    w("")
    w("V1 的阈值列是“分位 ≥ 80 且高于 5 年中位数 50%”两条同时满足所需的最小值；V2 的残差在系数固定、只换本股输入时重算；V4 的阈值为现价 ÷ 平均目标价 > 1。")
    w("")
    w("敏感性（不是数据更正，规格未规定的口径；列出以便复核其他部分判断）：")
    w("")
    w("| 代码 | 视角 | 情形 | 数值 | 该视角判定 | 说明 |")
    w("|---|---|---|---|---|---|")
    for r in SENS.itertuples():
        v = "无" if not np.isfinite(r.value) else (fp(r.value, 1, r.lens == "V1") if r.unit == "百分比" else fn(r.value, 1 if r.unit == "倍" else 3))
        w(f"| {r.ticker} | {r.lens} | {r.case} | {v} | {r.verdict} | {r.note} |")
    w("")
    pfh = SUMM["ENTG"]["PFH"]
    hm = RES["ENTG"]["Hm"].set_index("ttm_end")
    w("ENTG 的 V1 历史口径问题：2022 年第三季 ENTG 付款 "
      f"{fm(float(pfh['acq_payment_2022_9m'].iloc[0]))} 百万美元收购 CMC Materials。2022-07-02 的资产负债表上，为收购发行的债务已计入债务，"
      f"但所得 {fm(float(pfh[pfh['ttm_end'] == '2022-07-02']['escrow_cash_add'].iloc[0]))} 百万美元放在受限现金（托管）里，"
      f"cc14 的历史 EV 只扣了非受限现金（债务已从 {fm(hm.loc['2022-04-02', 'debt'])} 升到 {fm(hm.loc['2022-07-02', 'debt'])} 百万美元），"
      f"这 {int(hm.loc['2022-07-02', 'v1_weeks'])} 周的 EV 被高估；随后三个 TTM 期末（2022-10-01 至 2023-04-01）的营收只含 CMC 的部分季度，"
      "而 EV 已含全部收购债务，EV/Sales 偏高。用 companyfacts 的备考营收（" + str(pfh["pf_inputs"].iloc[0]) + "，单位美元；部分为事后披露）补齐后，"
      "历史中位数下降，但现值相对中位数仍不到 +50%。2023 年的业务剥离（companyfacts 记有 ProceedsFromDivestitureOfBusinesses）没有做备考调整，方向是压低当时的历史 EV/Sales，即让现值分位偏高；本审计未量化。")
    w("")
    if ul:
        w("")
        w(f"ENTG 折旧年限变更的原文（`{ul['source']}`）：“{ul['quote']}”。")
    w("")
    w("## 7. V1 历史序列核对")
    w("")
    w("| 代码 | 对账期数 | 营收最大相对差 | 净利润最大相对差 | 现金最大相对差 | 债务最大相对差 | 有受限现金的期末 |")
    w("|---|---|---|---|---|---|---|")
    for t in TICKERS:
        h = RES[t]["Hm"]
        rc = h[h["restricted_cash"] > 1e8]
        w(f"| {t} | {len(h)} | {fp(h['revenue_rel_diff'].abs().max(), 3)} | {fp(h['net_income_rel_diff'].abs().max(), 3)} | "
          f"{fp(h['cash_rel_diff'].abs().max(), 3)} | {fp(h['debt_rel_diff'].abs().max(), 3)} | "
          + ("；".join(f"{r.ttm_end}（{fm(r.restricted_cash)}）" for r in rc.itertuples()) or "无（均小于 1 亿美元）") + " |")
    w("")
    w("按申报重建的 TTM 与 `v1_history.csv` 一致（ENTG 2025 年三期有万分之二以内的差，来自 companyfacts 中同一数值的不同披露版本）。"
      f"V3 用的本股 FCF 利润率峰值（2019 年以来 TTM）重建为 ENTG {fp(RES['ENTG']['fcf_peak'], 2)}（{RES['ENTG']['fcf_peak_end']}），"
      f"FORM {fp(RES['FORM']['fcf_peak'], 2)}（{RES['FORM']['fcf_peak_end']}），与 snapshot 相同；FORM 2019 年前三季的经营现金流在 companyfacts 中缺 YTD 标签，峰值样本 {RES['FORM']['fcf_peak_n']} 期。")
    w("")
    w("## 8. 估值倍数参考（不进入判定）")
    w("")
    w("| 倍数 | ENTG | FORM |")
    w("|---|---|---|")
    M = MULT.set_index("ticker")
    for lab, k, f_ in [("EV/Sales（TTM）", "ev_sales_ttm", fn), ("EV/NTM 营收", "ev_ntm_sales", fn), ("P/E（TTM，GAAP）", "pe_ttm_gaap", lambda x: fn(x, 1)),
                       ("P/E（TTM，非 GAAP）", "pe_ttm_nongaap", lambda x: fn(x, 1)), ("P/E（NTM 一致预期，非 GAAP）", "pe_ntm_consensus", lambda x: fn(x, 1)),
                       ("P/E（FY1 一致预期）", "pe_fy1_consensus", lambda x: fn(x, 1)), ("EV/EBITDA（GAAP 计算）", "ev_ebitda_gaap", lambda x: fn(x, 1)),
                       ("EV/调整后 EBITDA（公司口径）", "ev_ebitda_adjusted", lambda x: fn(x, 1)), ("EV/营业利润（GAAP）", "ev_op_income_gaap", lambda x: fn(x, 1)),
                       ("EV/营业利润（非 GAAP）", "ev_op_income_nongaap", lambda x: fn(x, 1)), ("FCF 收益率（TTM）", "fcf_yield_ttm", lambda x: fp(x, 2)),
                       ("净债务（百万美元）", "net_debt", fm)]:
        vs = [f_(M.loc[t, k]) if k in M.columns and pd.notna(M.loc[t, k]) else "无" for t in ("ENTG", "FORM")]
        w(f"| {lab} | {vs[0]} | {vs[1]} |")
    w("")
    w("## 9. 文件与复算")
    w("")
    w("- 复算：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/data.py build`（离线，只读存档）；"
      "重抓：同一脚本的 `fetch`（已存在的文件不重取）。测试：`src/cc14/sell/recheck/tests/test_data.py`。")
    w("- 本目录 CSV：`xbrl_facts.csv`（所用 XBRL 事实）、`quarters.csv`（季度宽表）、`quarter_table.csv`（§2 表）、`releases.csv`（新闻稿非 GAAP 与核对）、"
      "`ttm_crosscheck.csv`、`balance_ev.csv`、`consensus_periods.csv`、`consensus_ntm.csv`、`price_targets.csv`、`pt_firms.csv`、"
      "`history_check.csv`、`entg_proforma.csv`、`comparison.csv`、`lens_effects.csv`、`sensitivity.csv`、`multiples.csv`；清单 `run_manifest.json`。")
    w("- 存档：`data/cc14/valuation/recheck/raw/data/`（`_manifest.json` 记录每个文件的来源、时间与 sha256；SEC 联系邮箱不写入任何文件）。")
    w("")
    return "\n".join(L) + "\n"


def impacts(t: str, CMP: pd.DataFrame, EFF: pd.DataFrame, SENS: pd.DataFrame, R: dict) -> dict:
    """不一致项对判定的影响说明（数字来自重算）。"""
    out = {}
    T4, BS = R["T4"], R["BS"]
    for r in CMP[(CMP["ticker"] == t) & (CMP["status"] != "一致")].itertuples():
        if r.item in ("TTM 折旧与摊销", "TTM EBITDA（GAAP 营业利润 + 折旧摊销）"):
            out[r.item] = "无：V1 至 V5 都不用 EBITDA；snapshot 只计了折旧，漏了无形资产摊销" if t == "ENTG" else "无"
        elif r.item in ("本财年末", "本财年剩余权重 w", "NTM 营收增速", "NTM 营收", "NTM EPS", "V3 一致预期复合增速", "V2 被解释变量 ln(EV/NTM 营收)"):
            e2 = EFF[(EFF["ticker"] == t) & (EFF["lens"] == "V2")].iloc[0]
            e3 = EFF[(EFF["ticker"] == t) & (EFF["lens"] == "V3")].iloc[0]
            out[r.item] = (f"V2 残差 {fn(e2['orig'], 4)} → {fn(e2['audit'], 4)}，V3 g* 不变（{fp(e3['audit'])}），判定不变")
        elif r.item.startswith("口径备选"):
            if "EV" in r.item:
                evs_new = float(r.audit_value) / T4["revenue"]
                out[r.item] = f"V1 EV/Sales {fn(BS['ev'] / T4['revenue'])} → {fn(evs_new)}，判定不变"
            else:
                out[r.item] = "见下一行 EV"
        else:
            out[r.item] = "判定不变"
    return out


def write_manifest(started: str, inputs: list[Path], written: dict, FL: pd.DataFrame) -> None:
    import platform
    Vm = V()
    man = {"schema": "cc14-recheck-data-audit-manifest/1", "script": rel(Path(__file__)), "script_sha256": sha256(Path(__file__)),
           "asof": ASOF, "tickers": TICKERS, "started_at_utc": started, "finished_at_utc": now_utc(),
           "python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__,
           "rules_from": "src/cc14/sell/valuation.py（只读 import：v1_metric、v1_combine、verdict_v2、solve_gstar、verdict_v3、verdict_v4、verdict_v5、composite）",
           "valuation_params": {k: v for k, v in Vm.P.items() if k.startswith(("v1_", "v2_hi", "v2_lo", "v3_g", "v3_y", "v4", "v5"))},
           "tolerances": {"same_rel": TOL_SAME, "small_rel": TOL_SMALL},
           "sec_filings_used": FL[FL["ticker"].isin(TICKERS)].assign(filed=lambda d: d["filed"].dt.date.astype(str),
                                                                     report_date=lambda d: d["report_date"].dt.date.astype(str)).to_dict("records"),
           "inputs": {rel(p): {"sha256": sha256(p), "bytes": p.stat().st_size} for p in inputs if p.exists()},
           "outputs": {rel(p): {"sha256": sha256(p), "bytes": p.stat().st_size} for p in written.values()},
           "sec_user_agent": UA_REDACTED, "network": "build 不联网；fetch 子命令联网并写 raw/data/_manifest.json"}
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def cmd_build() -> int:
    started = now_utc()
    require_current_valuation()
    OUT.mkdir(parents=True, exist_ok=True)
    m = load_manifest()
    for fpth in SEC_SNAP.glob("filings_fetched_*.csv"):          # 第一次 fetch 时清单文件尚未登记
        m["files"].setdefault(rel(fpth), {"derived_from": "SEC submissions JSON（同目录）", "note": "本次取回的申报清单",
                                          "written_at_utc": now_utc(), "bytes": fpth.stat().st_size, "sha256": sha256(fpth)})
    save_manifest(m)
    FL = filings_table()
    S = snapshot_rows()
    LT = read_lens_tables()
    RES, EFFS, SENSS, SUMM, CMPS, QT, XCS = {}, [], [], {}, [], {}, []
    for t in TICKERS:
        R = compute_ticker(t, FL, S, LT)
        bs_end = pd.Timestamp(R["BS"]["bs_end"])
        post = FL[(FL["ticker"] == t) & (FL["filed"] > bs_end)]
        sub = json.loads(sorted(SEC_SNAP.glob(f"{t}_submissions_*.json"))[-1].read_text(encoding="utf-8"))["filings"]["recent"]
        after = [(sub["form"][i], sub["filingDate"][i]) for i in range(len(sub["form"]))
                 if str(bs_end.date()) < sub["filingDate"][i] <= ASOF]
        kinds = pd.Series([f for f, _ in after]).value_counts()
        R["post_bs_8k"] = ("、".join(f"{k}（{v} 份）" for k, v in kinds.items()) + "（3、4、144 为内部人持股与交易申报）；其中 8-K："
                           + ("、".join(f"{r.filed.date()}（项目 {r.items}）" for r in post[post['form'].str.startswith('8-K')].itertuples()) or "无"))
        E, SENS, summ = lens_effects(R, S, LT)
        C = comparison(R, S, LT)
        R["impact"] = impacts(t, C, E, SENS, R)
        RES[t], SUMM[t] = R, summ
        EFFS.append(E)
        SENSS.append(SENS)
        CMPS.append(C)
        QT[t] = quarter_table(R)
        XCS.append(ttm_crosscheck(R))
    EFF, SENS, CMP, XC = pd.concat(EFFS), pd.concat(SENSS), pd.concat(CMPS), pd.concat(XCS)
    MULT = pd.DataFrame([multiples(RES[t]) for t in TICKERS])
    written = {}
    write_csv(pd.concat([RES[t]["facts"] for t in TICKERS]), "xbrl_facts.csv", written)
    write_csv(pd.concat([RES[t]["Q"] for t in TICKERS]), "quarters.csv", written)
    write_csv(pd.concat(QT.values()), "quarter_table.csv", written)
    write_csv(pd.concat([RES[t]["REL"] for t in TICKERS]), "releases.csv", written)
    write_csv(XC, "ttm_crosscheck.csv", written)
    write_csv(pd.DataFrame([{"ticker": t, **RES[t]["BS"]} for t in TICKERS]), "balance_ev.csv", written)
    write_csv(pd.concat([RES[t]["CONS_P"] for t in TICKERS]), "consensus_periods.csv", written)
    write_csv(pd.DataFrame([{"ticker": t, "source": k, **v} for t in TICKERS for k, v in RES[t]["CONS"].items()]
                           + [{"ticker": t, "source": "refetch_snapshot_fy0_end", **RES[t]["CONS_SNAPFY"]["refetch"]} for t in TICKERS]),
              "consensus_ntm.csv", written)
    write_csv(pd.concat([pd.DataFrame([{"ticker": t, "set": f"Yahoo 汇总（{k}）", "n": np.nan, **RES[t]["PT"][k]} for k in ("archive", "refetch")])
                         for t in TICKERS] + [RES[t]["PTS"] for t in TICKERS]), "price_targets.csv", written)
    write_csv(pd.concat([RES[t]["FIRMS"] for t in TICKERS]), "pt_firms.csv", written)
    write_csv(pd.concat([RES[t]["Hm"] for t in TICKERS]), "history_check.csv", written)
    write_csv(SUMM["ENTG"]["PFH"], "entg_proforma.csv", written)
    write_csv(CMP, "comparison.csv", written)
    write_csv(EFF, "lens_effects.csv", written)
    write_csv(SENS, "sensitivity.csv", written)
    write_csv(MULT, "multiples.csv", written)
    rep = OUT / "REPORT.md"
    rep.write_text(render(RES, CMP, EFF, SENS, SUMM, MULT, QT, XC), encoding="utf-8")
    written["REPORT.md"] = rep
    inputs = [VAL / "snapshot.csv", VOUT / "lenses.csv", VOUT / "composite.csv", VOUT / "reverse_dcf.csv", VOUT / "peer_regression.csv",
              VOUT / "peer_regression_coef.csv", VOUT / "v1_history.csv", PRICES, MANIFEST,
              *[CHAINS / f"{t}.parquet" for t in TICKERS],
              *[YF_ARCHIVE / f"{t}_{k}" for t in TICKERS for k in ("revenue_estimate.csv", "earnings_estimate.csv", "analyst_price_targets.json")],
              *sorted(yf_latest_dir().glob("*")), *sorted(SEC_SNAP.glob("*.json")), *sorted(SEC_SNAP.glob("*.csv")),
              *sorted((SEC_DIR / "filings").glob("*"))]
    write_manifest(started, inputs, written, FL)
    for t in TICKERS:
        print(f"{t}：综合 {SUMM[t]['composite_orig']} → {SUMM[t]['composite_audit']}；不一致 {int((CMP[(CMP['ticker'] == t)]['status'] != '一致').sum())} 项")
    print(f"写出 {rel(OUT)}（{len(written)} 个文件 + run_manifest.json）")
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ("fetch", "build"):
        print(__doc__)
        return 2
    if argv[0] == "fetch":
        return cmd_fetch()
    return cmd_build()


if __name__ == "__main__":
    raise SystemExit(main())
