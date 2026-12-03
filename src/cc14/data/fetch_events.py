"""cc14：事件数据的一次性抓取与存档（财报日、股息、FOMC、交易所假日、指数成分、公司 IR 日程）。

规格：research/cc14/MODEL_SPEC.md（v0.2）§5、§11.6、§12、§16 第 4.6 条。
一次性研究抓取，不是每日脚本；每日启用前须经法务确认（STRATEGY_OPTION_SELLING.md §11.5）。

存档位置（全部在 data/cc14/raw/events/ 下，缓存优先：文件已存在就不再请求）
  yf/<T>_earnings_dates.csv   yfinance get_earnings_dates(limit=100)
  yf/<T>_actions.csv          yfinance history(period='max', actions=True) 中的 Dividends、Stock Splits 非零行
  yf/<T>_calendar.json        yfinance calendar（下一次财报、除息日，仅作对照）
  yf/<T>_info.json            yfinance info 中与股息、交易所、币种有关的字段
  sec/...                     SEC EDGAR：company_tickers.json、submissions JSON（含 2018 年以来的分页）、
                              股息核实所用的最新财报 8-K / 6-K 附件；经 src/cc_overvalued/options/sec_client.py 发出，
                              User-Agent 邮箱只在内存中，不写进任何文件
  web/...                     美联储 FOMC 日程、NYSE 假日、Nasdaq-100 方法论与成分、iShares IVV/IJH/IJR 持仓、
                              Wikipedia 成分表（对照）、公司 IR 的 RSS / 事件 JSON
  _manifest_yf.json、_manifest_web.json、sec/_manifest.json   每个文件的 URL、取回时间、sha256、字节数

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/data/fetch_events.py [--only yf,sec,web,sec2]
  sec2（在 sec、yf 之后）：HBM 业绩新闻稿（6-K 附件，定公布日与时段）、MRVL/ENTG 的 8-K 第 8.01 项股息宣告
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.cc14.model import common  # noqa: E402
from src.cc_overvalued.options import sec_client  # noqa: E402

RAW = ROOT / "data" / "cc14" / "raw" / "events"
WEB_UA = "OptionsTradingStrategies research (one-off archival of a public page; no login)"   # 与 fetch_facts_sources.py 相同
START = "2018-01-01"
FOREIGN = {"TSM", "NBIS", "HBM"}          # 20-F / 40-F 申报人，财报走 6-K
DIV_VERIFY = ["MU", "WDC", "ENTG", "MRVL", "HBM"]   # 十四只中的派息者：从最新财报公告核实股息
# 最新定期报告（主文件）：ENTG、MRVL 的股息宣告不在财报新闻稿里，看 10-Q；不派息者看 10-K 第 5 项的股息政策
# 需要单独核对内容的 6-K（冻结文件与 yfinance 都缺的季度）：NBIS 复牌后 2024-10-31 的 6-K
EXTRA_6K = [("NBIS", "2024-10-31")]
PERIODIC = {"ENTG": "10-Q", "MRVL": "10-Q", "BE": "10-K", "TEM": "10-K", "AXTI": "10-K", "FORM": "10-K", "MXL": "10-K"}

# 公开网页（诚实 UA、无登录）。键 = 存档文件名。
WEB = {
    "federalreserve_fomccalendars.htm": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
    "nyse_hours-calendars.html": "https://www.nyse.com/markets/hours-calendars",
    "nasdaq_Methodology_NDX.pdf": "https://indexes.nasdaqomx.com/docs/Methodology_NDX.pdf",
    "nasdaq_api_nasdaq100.json": "https://api.nasdaq.com/api/quote/list-type/nasdaq100",
    # 指数成分：SSGA 每日持仓（SPY = S&P 500，MDY = S&P MidCap 400，SPSM = S&P SmallCap 600）。
    # iShares 的 CSV 链接对诚实 UA 返回 HTML 同意页（2026-09-28 试过），不用。
    "ssga_SPY_holdings.xlsx": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx",
    "ssga_MDY_holdings.xlsx": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-mdy.xlsx",
    "ssga_SPSM_holdings.xlsx": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spsm.xlsx",
    "wikipedia_sp500.html": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
    "wikipedia_sp400.html": "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies",
    "wikipedia_sp600.html": "https://en.wikipedia.org/wiki/List_of_S%26P_600_companies",
    "wikipedia_nasdaq100.html": "https://en.wikipedia.org/wiki/Nasdaq-100",
    # 公司 IR：下一次财报日是否已公告（Notified RSS / Q4 事件 JSON）
    "ir_WDC_events.xml": "https://investor.wdc.com/rss/events.xml",
    "ir_WDC_news.xml": "https://investor.wdc.com/rss/news-releases.xml",
    "ir_TEM_events.xml": "https://investors.tempus.com/rss/events.xml",
    "ir_TEM_news.xml": "https://investors.tempus.com/rss/news-releases.xml",
    "ir_FORM_events.xml": "https://investors.formfactor.com/rss/events.xml",
    "ir_FORM_news.xml": "https://investors.formfactor.com/rss/news-releases.xml",
    "ir_MU_events_upcoming.json": "https://investors.micron.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir_BE_events_upcoming.json": "https://investor.bloomenergy.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir_LITE_events_upcoming.json": "https://investor.lumentum.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir_NBIS_newsroom.html": "https://nebius.com/newsroom",
    "ir_HBM_events_upcoming.json": "https://www.hudbayminerals.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir_NVDA_events_upcoming.json": "https://investor.nvidia.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir_TSM_financial_calendar.html": "https://investor.tsmc.com/english/financial-calendar",
}


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class Manifest:
    def __init__(self, path: Path, schema: str, ua: str) -> None:
        self.path = path
        self.m = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema": schema, "user_agent": ua, "files": {}}

    def rec(self, name: str, **kw) -> None:
        r = self.m["files"].get(name, {})
        r.update(kw)
        self.m["files"][name] = r

    def save(self) -> None:
        self.path.write_text(json.dumps(self.m, ensure_ascii=False, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ yfinance
def _retry(fn, tries: int = 5, wait: float = 4.0):
    last = None
    for k in range(tries):
        try:
            return fn()
        except Exception as e:  # yfinance 在并发抓取时偶发 chart=None / 429
            last = e
            time.sleep(wait * (k + 1))
    raise last


def fetch_yf(tickers: list[str]) -> None:
    import yfinance as yf
    d = RAW / "yf"
    d.mkdir(parents=True, exist_ok=True)
    man = Manifest(RAW / "_manifest_yf.json", "cc14-events-yf/1", f"yfinance {yf.__version__}")
    for t in tickers:
        tk = yf.Ticker(t)
        jobs = {
            f"{t}_earnings_dates.csv": lambda: tk.get_earnings_dates(limit=100).to_csv().encode(),
            f"{t}_actions.csv": lambda: (lambda h: h.loc[(h["Dividends"] != 0) | (h["Stock Splits"] != 0), ["Dividends", "Stock Splits"]])(
                tk.history(period="max", auto_adjust=False, actions=True)).to_csv().encode(),
            f"{t}_calendar.json": lambda: json.dumps(tk.calendar, default=str, ensure_ascii=False, indent=1).encode(),
            f"{t}_info.json": lambda: json.dumps({k: tk.info.get(k) for k in [
                "symbol", "longName", "exchange", "fullExchangeName", "currency", "financialCurrency", "quoteType",
                "dividendRate", "dividendYield", "lastDividendValue", "lastDividendDate", "exDividendDate",
                "trailingAnnualDividendRate", "payoutRatio"]}, default=str, ensure_ascii=False, indent=1).encode(),
        }
        for name, job in jobs.items():
            p = d / name
            if p.exists():
                continue
            try:
                b = _retry(job)
            except Exception as e:
                man.rec(name, error=f"{type(e).__name__}: {e}", attempted_at_utc=now_utc())
                print(f"[yf] {name} 失败：{e}")
                continue
            p.write_bytes(b)
            man.rec(name, source=f"yfinance Ticker('{t}')", retrieved_at_utc=now_utc(), sha256=sha256(b), bytes=len(b))
            time.sleep(0.4)
        man.save()
        print(f"[yf] {t} 完成")


# ------------------------------------------------------------------ SEC EDGAR
def sec() -> sec_client.SecClient:
    """把 sec_client 的存档目录改到 data/cc14/raw/events/sec/（邮箱仍只由 sec_client 从 config 读取）。"""
    sec_client.RAW = RAW / "sec"
    sec_client.MANIFEST = RAW / "sec" / "_manifest.json"
    return sec_client.SecClient()


def cik_map(c: sec_client.SecClient) -> dict[str, int]:
    j = json.loads(c.fetch("https://www.sec.gov/files/company_tickers.json", "company_tickers.json"))
    return {v["ticker"]: int(v["cik_str"]) for v in j.values()}


def submissions(c: sec_client.SecClient, ticker: str, cik: int) -> pd.DataFrame:
    """recent + 覆盖 2018 年以来的历史分页，合并为一张表。"""
    name = f"submissions/{ticker}_CIK{cik:010d}.json"
    (RAW / "sec" / "submissions").mkdir(parents=True, exist_ok=True)
    j = json.loads(c.fetch(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", name))
    frames = [pd.DataFrame(j["filings"]["recent"])]
    for f in j["filings"].get("files", []):
        if f.get("filingTo", "9999") < START:
            continue
        jj = json.loads(c.fetch(f"https://data.sec.gov/submissions/{f['name']}", f"submissions/{ticker}_{f['name']}"))
        frames.append(pd.DataFrame(jj))
    df = pd.concat(frames, ignore_index=True)
    df["ticker"], df["cik"] = ticker, cik
    return df


def filing_docs(c: sec_client.SecClient, ticker: str, cik: int, acc: str) -> list[dict]:
    a = acc.replace("-", "")
    j = json.loads(c.fetch(f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/index.json", f"filings/{ticker}_{a}_index.json"))
    return j["directory"]["item"]


def fetch_div_releases(c: sec_client.SecClient, subs: dict[str, pd.DataFrame], ciks: dict[str, int]) -> None:
    """十四只中的派息者：取最近 3 份财报公告（8-K 2.02 的 EX-99.1；外国申报人取 6-K 的 EX-99）存档，供 build_events 摘录股息原文。"""
    (RAW / "sec" / "filings").mkdir(parents=True, exist_ok=True)
    for t in DIV_VERIFY:
        s = subs[t]
        if t in FOREIGN:
            cand = s[(s.form == "6-K") & (s.filingDate >= "2025-06-01")].sort_values("filingDate", ascending=False)
            # 另取 2025 年 Q2 业绩前后的 6-K（核对 yfinance 缺的 2025-09 那次派息）
            cand = pd.concat([cand.head(8), s[(s.form == "6-K") & s.filingDate.between("2025-07-25", "2025-08-20")]])
        else:
            cand = s[(s.form == "8-K") & s["items"].astype(str).str.contains("2.02")].sort_values("filingDate", ascending=False).head(3)
        got = 0
        for _, r in cand.iterrows():
            try:
                items = filing_docs(c, t, ciks[t], r.accessionNumber)
            except Exception as e:
                print(f"[sec] {t} {r.accessionNumber} index 失败：{e}")
                continue
            for it in items:
                nm = it["name"]
                if not nm.lower().endswith((".htm", ".html")) or "index" in nm.lower():
                    continue
                if t not in FOREIGN and "99" not in nm:     # 8-K：只取 EX-99.x 附件（新闻稿）
                    continue
                a = r.accessionNumber.replace("-", "")
                try:
                    c.fetch(f"https://www.sec.gov/Archives/edgar/data/{ciks[t]}/{a}/{nm}", f"filings/{t}_{r.filingDate}_{a}_{nm}")
                except Exception as e:
                    print(f"[sec] {t} {nm} 失败：{e}")
            got += 1
        print(f"[sec] {t} 财报公告存档 {got} 份")


def fetch_periodic(c: sec_client.SecClient, subs: dict[str, pd.DataFrame], ciks: dict[str, int]) -> None:
    for t, form in PERIODIC.items():
        s = subs[t]
        r = s[s.form == form].sort_values("filingDate").iloc[-1]
        a = r.accessionNumber.replace("-", "")
        c.fetch(f"https://www.sec.gov/Archives/edgar/data/{ciks[t]}/{a}/{r.primaryDocument}",
                f"filings/{t}_{form}_{r.filingDate}_{a}_{r.primaryDocument}")
        print(f"[sec] {t} {form} {r.filingDate} 已存档")


def fetch_extra_6k(c: sec_client.SecClient, subs: dict[str, pd.DataFrame], ciks: dict[str, int]) -> None:
    for t, day in EXTRA_6K:
        s = subs[t]
        for _, r in s[(s.form == "6-K") & (s.filingDate == day)].iterrows():
            a = r.accessionNumber.replace("-", "")
            for it in filing_docs(c, t, ciks[t], r.accessionNumber):
                nm = it["name"]
                if nm.lower().endswith((".htm", ".html")) and "index" not in nm.lower():
                    c.fetch(f"https://www.sec.gov/Archives/edgar/data/{ciks[t]}/{a}/{nm}", f"filings/{t}_{day}_{a}_{nm}")
            print(f"[sec] {t} 6-K {day} 已存档")


HBM_WIN = (-3, 7)                          # HBM 业绩新闻稿：yfinance 日期前 3 天至后 7 天内申报的 6-K 为候选
MON = "January|February|March|April|May|June|July|August|September|October|November|December"
# 标题形如 "Hudbay Reports/Announces/Delivers … Results"、"Hudbay's Third Quarter 2025 Results Demonstrate …"
HBM_RELEASE = re.compile(r"Hudbay(?:[’']s)? (?:Minerals Inc\.? )?[^.]{0,160}?Results")
DECL_801 = ["MRVL", "ENTG"]                 # 股息宣告不在财报新闻稿里、而以 8-K 第 8.01 项单独发布的派息者
DECL_801_FROM = "2025-06-01"


def _flat(b: bytes) -> str:
    s = re.sub(r"<[^>]+>", " ", b.decode("utf-8", errors="ignore"))
    return re.sub(r"\s+", " ", html.unescape(s))


def _subs_local(ticker: str) -> pd.DataFrame:
    """读已存档的 submissions（recent + 分页），不发请求。"""
    fr = []
    for f in sorted((RAW / "sec" / "submissions").glob(f"{ticker}_*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        fr.append(pd.DataFrame(j["filings"]["recent"] if "filings" in j else j))
    return pd.concat(fr, ignore_index=True).drop_duplicates("accessionNumber") if fr else pd.DataFrame()


def fetch_hbm_releases(c: sec_client.SecClient, ciks: dict[str, int]) -> None:
    """HBM 业绩新闻稿（6-K 附件）：每个 yfinance 财报日附近的 6-K 先取封面（小文件），封面列出 "News Release dated …" 的附件
    就只取该附件；封面没写的逐个取 EX-99 附件，直到命中 "Hudbay … Results" 新闻稿。build_events 以新闻稿开头的
    "Toronto, Ontario, <日期>" 为公布日、以电话会日期定 BMO/AMC。"""
    t, cik = "HBM", ciks["HBM"]
    s = _subs_local(t)
    s = s[s.form == "6-K"].copy()
    s["fd"] = pd.to_datetime(s.filingDate)
    y = pd.read_csv(RAW / "yf" / "HBM_earnings_dates.csv")
    yd = pd.to_datetime(pd.to_datetime(y["Earnings Date"], utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d"))
    yd = sorted(set(yd[(yd >= START) & (yd <= pd.Timestamp(datetime.now(timezone.utc).date()))]))
    got = 0
    for d0 in yd:
        cand = s[((s.fd - d0).dt.days >= HBM_WIN[0]) & ((s.fd - d0).dt.days <= HBM_WIN[1])].sort_values("fd")
        found = False
        for _, r in cand.iterrows():
            a = r.accessionNumber.replace("-", "")
            pre = f"filings/{t}_{r.filingDate}_{a}_"
            cover = _flat(c.fetch(f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/{r.primaryDocument}", pre + r.primaryDocument))
            m = re.search(r"Exhibit\s*99\.(\d+)\s*[—–-]*\s*(?:Press|News)\s+Release", cover, re.I)
            items = [it["name"] for it in filing_docs(c, t, cik, r.accessionNumber)]
            exh = [n for n in items if re.match(r"(?:exhibit|ex)[-_]?99[-_.]?\d+\.htm", n, re.I)]
            if m:
                exh = [n for n in exh if re.search(rf"99[-_.]?{m.group(1)}\.htm", n)] or exh
            for n in exh:
                txt = _flat(c.fetch(f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/{n}", pre + n))
                if HBM_RELEASE.search(txt[:3000]) and re.search(rf"Toronto, Ontario,? (?:{MON}) \d{{1,2}}, 20\d\d", txt[:3000]):
                    found = True
                    break
            if found:
                break
        got += found
        if not found:
            print(f"[sec] HBM {d0.date()} 附近 6-K 中未找到业绩新闻稿")
    c.save_manifest()
    print(f"[sec] HBM 业绩新闻稿：{got}/{len(yd)} 个 yfinance 财报日找到")


def fetch_801_declarations(c: sec_client.SecClient, ciks: dict[str, int]) -> None:
    """MRVL、ENTG：8-K 第 8.01 项（其股息宣告以单独 8-K 发布）的主文件与 EX-99 附件，供 build_events 摘录股息宣告原文。"""
    for t in DECL_801:
        s = _subs_local(t)
        k = s[(s.form == "8-K") & s["items"].astype(str).str.contains(r"8\.01") & (s.filingDate >= DECL_801_FROM)]
        for _, r in k.sort_values("filingDate").iterrows():
            a = r.accessionNumber.replace("-", "")
            pre = f"filings/{t}_801_{r.filingDate}_{a}_"
            c.fetch(f"https://www.sec.gov/Archives/edgar/data/{ciks[t]}/{a}/{r.primaryDocument}", pre + r.primaryDocument)
            for it in filing_docs(c, t, ciks[t], r.accessionNumber):
                n = it["name"]
                # 新闻稿附件：多数名为 *ex99*，也有 a20260925dividendpressrele.htm 这类
                if n.lower().endswith((".htm", ".html")) and re.search(r"99|press|release|dividend", n, re.I) and "index" not in n.lower():
                    c.fetch(f"https://www.sec.gov/Archives/edgar/data/{ciks[t]}/{a}/{n}", pre + n)
        print(f"[sec] {t} 8-K 8.01 存档 {len(k)} 份")
    c.save_manifest()


def fetch_sec2() -> None:
    """依赖 yfinance 与 submissions 存档的第二轮 SEC 抓取（HBM 新闻稿、8.01 股息宣告）。"""
    c = sec()
    ciks = cik_map(c)
    fetch_hbm_releases(c, ciks)
    fetch_801_declarations(c, ciks)


def fetch_sec(tickers: list[str]) -> None:
    c = sec()
    ciks = cik_map(c)
    subs = {}
    for t in tickers:
        if t not in ciks:
            print(f"[sec] {t} 不在 company_tickers.json")
            continue
        subs[t] = submissions(c, t, ciks[t])
        print(f"[sec] {t} CIK {ciks[t]} 申报 {len(subs[t])} 份")
    c.save_manifest()
    fetch_div_releases(c, subs, ciks)
    fetch_periodic(c, subs, ciks)
    fetch_extra_6k(c, subs, ciks)
    c.save_manifest()


# ------------------------------------------------------------------ 网页
def fetch_web() -> None:
    d = RAW / "web"
    d.mkdir(parents=True, exist_ok=True)
    man = Manifest(RAW / "_manifest_web.json", "cc14-events-web/1", WEB_UA)
    for name, url in WEB.items():
        p = d / name
        if p.exists():
            continue
        try:
            r = requests.get(url, headers={"User-Agent": WEB_UA}, timeout=60)
        except Exception as e:
            man.rec(name, url=url, error=f"{type(e).__name__}", attempted_at_utc=now_utc())
            print(f"[web] {name} 失败：{type(e).__name__}")
            continue
        if r.status_code != 200:
            man.rec(name, url=url, http_status=r.status_code, error=f"HTTP {r.status_code}", attempted_at_utc=now_utc())
            print(f"[web] {name} HTTP {r.status_code}")
            continue
        head = r.content[:200].lstrip().lower()
        if name.endswith((".csv", ".xlsx", ".json", ".xml", ".pdf")) and head.startswith((b"<!doctype html", b"<html")):
            man.rec(name, url=url, http_status=200, error="返回的是 HTML 页面而不是所需格式，未存档", attempted_at_utc=now_utc())
            print(f"[web] {name} 返回 HTML，未存档")
            continue
        p.write_bytes(r.content)
        man.rec(name, url=url, http_status=200, content_type=r.headers.get("Content-Type", ""),
                retrieved_at_utc=now_utc(), sha256=sha256(r.content), bytes=len(r.content))
        print(f"[web] {name} {len(r.content)} 字节")
        time.sleep(0.5)
    man.save()
    ndx_excerpt(man)


def ndx_excerpt(man: Manifest) -> None:
    """从 Nasdaq-100 方法论 PDF 摘出年度重构与季度再平衡的日程条款，存为文本（需 pypdf；环境已装，未另行安装）。"""
    src, out = RAW / "web" / "nasdaq_Methodology_NDX.pdf", RAW / "web" / "nasdaq_Methodology_NDX_schedule_excerpt.txt"
    if out.exists() or not src.exists():
        return
    try:
        import pypdf
    except ImportError:
        print("[web] 无 pypdf，跳过 NDX 摘录")
        return
    txt = re.sub(r"\s+", " ", " ".join(pg.extract_text() or "" for pg in pypdf.PdfReader(str(src)).pages))
    keep = []
    for kw in ["Reconstitution Reference Date", "Reconstitution Announcement Date", "Reconstitution Effective Date",
               "Rebalance Announcement Date", "Rebalance Effective Date", "Annual Reconstitution & Rebalance is conducted in December"]:
        for m in re.finditer(re.escape(kw), txt):
            keep.append(txt[max(0, m.start() - 100): m.start() + 300])
            break
    b = ("# 摘自 nasdaq_Methodology_NDX.pdf（sha256 " + sha256(src.read_bytes()) + "）\n\n" + "\n\n".join(keep) + "\n").encode()
    out.write_bytes(b)
    man.rec(out.name, derived_from=src.name, note="pypdf 文本抽取；日程条款摘录", written_at_utc=now_utc(), sha256=sha256(b), bytes=len(b))
    man.save()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="yf,sec,web,sec2")
    a = ap.parse_args()
    parts = set(a.only.split(","))
    RAW.mkdir(parents=True, exist_ok=True)
    if "web" in parts:
        fetch_web()
    if "sec" in parts:
        fetch_sec(common.POOL)
    if "yf" in parts:
        fetch_yf(common.POOL)
    if "sec2" in parts:
        fetch_sec2()
    run_p = RAW / "_run_fetch_events.json"
    runs = json.loads(run_p.read_text(encoding="utf-8")) if run_p.exists() else {"script": "src/cc14/data/fetch_events.py", "runs": []}
    files = {}
    for f in sorted(RAW.rglob("*")):
        if f.is_file() and not f.name.startswith("_run_"):
            files[str(f.relative_to(RAW))] = sha256(f.read_bytes())
    runs["runs"].append({"run_at_utc": now_utc(), "parts": sorted(parts), "tickers": common.POOL, "start": START,
                         "web_user_agent": WEB_UA, "sec_user_agent": sec_client.UA_REDACTED, "n_files": len(files)})
    runs["files_sha256_after_last_run"] = files
    run_p.write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
