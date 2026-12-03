"""cc14-sell §1：数据刷新到 2026-10-02 收盘（只写新目录，不改已核对的文件）。

规格：research/cc14/sell/SPEC.md §1。文件格式同 src/cc14/model/common.py 文件头。

输出
  data/cc14/refresh/<ASOF>/
    prices_daily.csv        十八只 + cc14 同业池其余 11 只 + SPY，到 2026-10-02（口径同 data/cc14/prices_daily.csv）
    dtb3_daily.csv          ^IRX（13 周国库券贴现率），到 2026-10-02（口径同 data/aux/dtb3_daily.csv）
    trading_calendar.csv    原样复制 data/cc14/trading_calendar.csv（已覆盖到 2027-12-31），并核对 09-28..10-02
    ticker_meta.csv         原样复制 data/cc14/ticker_meta.csv（first_valid 不随刷新变）
    earnings_dates.csv      原文件 + 09-25 以来的更新（MU 已公布；其余下一次财报按 10-02 时点的确认状态）
    dividends.csv           原文件 + 09-25 以来的更新（已除息的改 paid，新宣告的改 declared）
    event_calendar.csv      十八只的事件（财报、除息、CBRS 解禁）按 10-02 时点重列
    名单：SPEC v0.2 起为十八只（十四只 + TSM NVDA GOOGL CRWV，data.TICKERS18）。
    positions.csv           13F 股数不变，S_asof = 2026-10-02 close_raw
    raw/yf/<UTC>/           yfinance 原始下载（每只 csv + meta.json + _manifest.json）
    raw/yf_events/          yfinance 财报日、日历、新闻列表（只作对照与线索）
    raw/sec/                SEC EDGAR 原文（经 src/cc_overvalued/options/sec_client.py，存档目录在运行时改指到这里）
    raw/web/                公司 IR 页面、新闻页面（诚实 UA；失败只登记，不绕过）
  research/cc14/sell/data/
    REFRESH.md、changes_since_0925.csv、chain_qc.csv、price_overlap_diffs.csv、events_since_0925.csv、
    next_earnings.csv、sec_filings_window.csv（受理时间取 EDGAR 头文件、窗口归属）、cbrs_lockup_schedule.csv（424B4 分批解禁表）、
    run_manifest.json

事件窗口：09-25 16:00 ET 之后到 10-02 16:00 ET（SEC 申报按 EDGAR 头文件 ACCEPTANCE-DATETIME，美东；新闻按发布时间），
10-02 收盘后受理的申报另列。

联网规则
  - yfinance：库默认会话（1.x 用 curl_cffi 以 Chrome 浏览器指纹访问 Yahoo），本项目没有另设 User-Agent，与既有用法相同；
  - SEC：User-Agent 邮箱只由 sec_client 从 config/sec_contact.local 读取，不写进任何输出；
  - 其他网站：UA 如实写明研究用途，不登录、不绕过；两次请求间隔 ≥ 3 秒；403/404 只登记。
  一次性研究抓取，不是每日脚本。不下单，不买数据。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py fetch-prices
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py fetch-events
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py build
抓取一律缓存优先（存档已存在不重取）；build 不联网，可重复运行（只写本任务自己的输出文件）。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from cc14.model import common as C  # noqa: E402
from cc14.sell import data as SD  # noqa: E402

ASOF = SD.ASOF                  # 本期收盘日（data.WEEKS 的最后一个）
PREV_ASOF = SD.PREV_ASOF        # 上一期
BASE = ROOT / "data" / "cc14" / "refresh" / ASOF.strftime("%Y-%m-%d")
RAW = BASE / "raw"
OUT = ROOT / "research" / "cc14" / "sell" / "data"
CHAIN_DIR = ROOT / "data" / "cc14" / "chains" / ASOF.strftime("%Y-%m-%d")
CHAIN_DIR_PREV = ROOT / "data" / "cc14" / "chains" / PREV_ASOF.strftime("%Y-%m-%d")
ORIG = ROOT / "data" / "cc14"
# 周度刷新（10-02 之后的各期）：“原文件”改为上一期的刷新目录；10-02 那一期专有的手工段（MU 09-30 财报、CBRS 09-30 解禁、
# 当周涨跌原因）只在 ASOF = 10-02 时运行，其后各期的涨跌原因写在 CAUSES_WEEK。
WEEKLY = SD.PREV_REFRESH is not None
PREV_BASE = SD.PREV_REFRESH if WEEKLY else ORIG
PREV_ARCH = ROOT / "research" / "cc14" / "sell" / "archive" / str(PREV_ASOF.date())   # 上一期研究输出的存档（周度刷新才有）
P, A = SD.dk(PREV_ASOF), SD.dk(ASOF)          # 列名后缀，如 iv30_raw_1002、iv30_raw_1009
PS, AS = SD.d(PREV_ASOF), SD.d(ASOF)          # 文字里的日期，如 10-02、10-09
PREV_LABEL = f"上一期（{PS}）" if WEEKLY else "cc14 09-25"

PRICE_START = "2016-01-01"
TARGETS = list(SD.TICKERS18)        # SPEC v0.2：十四只 + TSM NVDA GOOGL CRWV（用户 2026-10-03 把目标扩到 18 只）
ADDED = list(SD.ADDED4)
OUT_TICKERS = TARGETS + [t for t in C.PEERS if t not in TARGETS] + ["SPY"]
NAMES_ZH = f"{len(TARGETS)} 只"
RATE_TICKER = "^IRX"
WEB_UA = "OptionsTradingStrategies research (one-off archival of a public page; no login)"
WEB_MIN_INTERVAL = 3.0
YF_NOTE = ("yfinance 库默认会话：yfinance 1.x 用 curl_cffi 以 Chrome 浏览器指纹（impersonate='chrome'）访问 Yahoo 非官方接口，"
           "本项目没有另设 User-Agent，与 src/cc14/data/fetch_prices.py 的既有用法相同；是否符合数据源规定待法务确认")


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256(p: Path) -> str:
    return sha256_bytes(Path(p).read_bytes())


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


# ================================================================== 抓取：价格
def latest_yf_dir() -> Path | None:
    d0 = RAW / "yf"
    if not d0.exists():
        return None
    for d in sorted([p for p in d0.iterdir() if p.is_dir()], reverse=True):
        m = d / "_manifest.json"
        if m.exists() and json.loads(m.read_text(encoding="utf-8")).get("complete"):
            return d
    return None


def fetch_prices() -> Path:
    """yfinance 日线到新存档目录；已有完整存档时不再抓取；有未完成的存档时续抓。"""
    import yfinance as yf
    from cc14.data import fetch_prices as fp   # 只用其 _history（重试与退避）；该模块导入时不写文件
    done = latest_yf_dir()
    if done is not None:
        print(f"[fetch-prices] 已有完整存档 {rel(done)}，不再抓取")
        return done
    d0 = RAW / "yf"
    d0.mkdir(parents=True, exist_ok=True)
    part = sorted([p for p in d0.iterdir() if p.is_dir()], reverse=True)
    if part:
        d = part[0]
        man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    else:
        now = datetime.now(timezone.utc)
        d = d0 / now.strftime("%Y%m%dT%H%M%SZ")
        d.mkdir(parents=True, exist_ok=False)
        end = (now + timedelta(days=2)).strftime("%Y-%m-%d")
        man = {"schema": "cc14-sell-yf-raw/1", "source": "Yahoo Finance 非官方接口，经 yfinance 库",
               "yfinance_version": yf.__version__, "http_client_note": YF_NOTE,
               "request": {"start": PRICE_START, "end_exclusive": end, "auto_adjust": False, "actions": True,
                           "back_adjust": False, "repair": False, "interval": "1d"},
               "started_at_utc": now.isoformat(timespec="seconds"), "files": {}, "complete": False}
    end = man["request"]["end_exclusive"]
    for t in OUT_TICKERS + [RATE_TICKER]:
        fn = t.replace("^", "_")
        if t in man["files"] and (d / f"{fn}.csv").exists():
            continue
        h, meta = fp._history(t, PRICE_START, end)
        h = h.copy()
        h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
        h.index.name = "Date"
        p = d / f"{fn}.csv"
        h.to_csv(p, float_format="%.8f")
        fetched = now_utc()
        (d / f"{fn}.meta.json").write_text(json.dumps({**meta, "fetched_at_utc": fetched}, ensure_ascii=False, indent=1,
                                                       default=str), encoding="utf-8")
        man["files"][t] = {"csv": p.name, "rows": int(len(h)), "first": str(h.index.min().date()),
                           "last": str(h.index.max().date()), "fetched_at_utc": fetched, "sha256": sha256(p)}
        (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[fetch-prices] {t}: {len(h)} 行 {h.index.min().date()}..{h.index.max().date()}", flush=True)
        time.sleep(2.0)
    man["complete"] = True
    man["finished_at_utc"] = now_utc()
    (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


# ================================================================== 抓取：事件（SEC、新闻索引、公司 IR、yfinance 对照）
NY = "America/New_York"
WINDOW = (PREV_ASOF + pd.Timedelta(days=1), ASOF)   # 价格窗口：09-25 之后的交易日到 10-02（含）
# 事件窗口（SEC 申报、新闻）：09-25 收盘之后到 10-02 收盘，按美东时间。09-25 盘后受理的申报 filingDate 仍是 09-25，
# 所以不能按 filingDate 过滤；受理时间取 EDGAR 头文件的 ACCEPTANCE-DATETIME（美东时间）。
WIN_START_ET = SD.session_close(PREV_ASOF)
WIN_END_ET = SD.session_close(ASOF)
SESSION_OPEN = "09:30"
SEC_FORMS_DOCS = {"8-K", "8-K/A", "6-K", "S-4/A", "S-4", "425", "SC 13D", "SC 13G", "424B4", "424B3", "S-1", "S-1/A", "S-3", "S-3ASR"}
WEB_DIR = RAW / "web"
WEB_MANIFEST = WEB_DIR / "_manifest.json"
_last_web = [0.0]


def _sec():
    """sec_client 的存档目录在运行时改指到本任务的 raw/sec（不改 sec_client 文件；邮箱仍只由它从 config 读取）。"""
    from src.cc_overvalued.options import sec_client
    (RAW / "sec").mkdir(parents=True, exist_ok=True)
    sec_client.RAW = RAW / "sec"
    sec_client.MANIFEST = RAW / "sec" / "_manifest.json"
    return sec_client.SecClient()


def sec_ciks(c) -> dict[str, int]:
    j = json.loads(c.fetch("https://www.sec.gov/files/company_tickers.json", "company_tickers.json"))
    return {v["ticker"]: int(v["cik_str"]) for v in j.values()}


def sec_recent(c, t: str, cik: int) -> pd.DataFrame:
    (RAW / "sec" / "submissions").mkdir(parents=True, exist_ok=True)
    j = json.loads(c.fetch(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", f"submissions/{t}_CIK{cik:010d}.json"))
    df = pd.DataFrame(j["filings"]["recent"])
    df["ticker"], df["cik"] = t, cik
    return df


def sec_doc_name(t: str, acc: str, fn: str) -> str:
    return f"filings/{t}_{acc.replace('-', '')}_{fn.replace('/', '_')}"


def sec_subs(t: str) -> pd.DataFrame:
    """已存档的 submissions JSON（build 不联网时用）。"""
    p = next((RAW / "sec" / "submissions").glob(f"{t}_CIK*.json"))
    df = pd.DataFrame(json.loads(p.read_text(encoding="utf-8"))["filings"]["recent"])
    df["ticker"], df["cik"] = t, int(p.stem.split("_CIK")[1])
    return df


ACCEPT_RE = re.compile(rb"ACCEPTANCE-DATETIME(?:&gt;|>)\s*(\d{14})")


def sec_accept(df: pd.DataFrame, c=None) -> pd.DataFrame:
    """候选申报（filingDate ≥ 09-25：盘后受理的 filingDate 不早于受理日）逐份取 EDGAR 头文件的受理时间（美东），
    并按事件窗口分为 before / in / after。c 为 None 时只读存档（缺头文件即报错）。
    submissions JSON 的 acceptanceDateTime 虽带 Z 后缀，与头文件比对并非一致的 UTC（偏差见 run_manifest），不用于判断。"""
    df = df[pd.to_datetime(df.filingDate) >= PREV_ASOF].copy()
    acc_et = []
    for _, r in df.iterrows():
        name = sec_doc_name(r.ticker, r.accessionNumber, "index-headers.html")
        if c is not None:
            url = (f"https://www.sec.gov/Archives/edgar/data/{r.cik}/{r.accessionNumber.replace('-', '')}/"
                   f"{r.accessionNumber}-index-headers.html")
            b = c.fetch(url, name)
        else:
            b = (RAW / "sec" / name).read_bytes()
        m = ACCEPT_RE.search(b)
        if not m:
            raise ValueError(f"头文件里没有 ACCEPTANCE-DATETIME：{name}")
        acc_et.append(pd.Timestamp(datetime.strptime(m.group(1).decode(), "%Y%m%d%H%M%S")).tz_localize(NY))
    df["accepted_et"] = pd.Series(acc_et, index=df.index, dtype=f"datetime64[ns, {NY}]")
    df["json_minus_header_h"] = [(pd.Timestamp(j).tz_convert(None) - a.tz_localize(None)) / pd.Timedelta(hours=1)
                                 for j, a in zip(df.acceptanceDateTime, df.accepted_et)]
    df["part"] = np.where(df.accepted_et <= WIN_START_ET, "before", np.where(df.accepted_et <= WIN_END_ET, "in", "after"))
    df["header_file"] = [rel(RAW / "sec" / sec_doc_name(t, a, "index-headers.html")) for t, a in zip(df.ticker, df.accessionNumber)]
    return df


def sec_window(df: pd.DataFrame, c=None, part: str | tuple = "in") -> pd.DataFrame:
    d = sec_accept(df, c)
    parts = (part,) if isinstance(part, str) else part
    return d[d.part.isin(parts)].copy()


def fetch_sec() -> None:
    c = _sec()
    ciks = sec_ciks(c)
    (RAW / "sec" / "filings").mkdir(parents=True, exist_ok=True)
    for t in TARGETS:
        df = sec_window(sec_recent(c, t, ciks[t]), c, ("in", "after"))
        for _, r in df.iterrows():
            acc = r.accessionNumber.replace("-", "")
            base = f"https://www.sec.gov/Archives/edgar/data/{r.cik}/{acc}"
            if r.form in SEC_FORMS_DOCS:
                idx = json.loads(c.fetch(f"{base}/index.json", sec_doc_name(t, r.accessionNumber, "index.json")))
                for it in idx["directory"]["item"]:
                    n = it["name"]
                    if n == r.primaryDocument or re.search(r"(?i)ex(hibit)?-?99|dex99", n):
                        if n.lower().endswith((".htm", ".html", ".txt")):
                            c.fetch(f"{base}/{n}", sec_doc_name(t, r.accessionNumber, n))
            elif r.form == "144" and t == "CBRS":
                # 144 原始 XML（拟出售股数与日期）；primaryDocument 带 xsl 前缀，原始文件去掉前缀
                n = r.primaryDocument.split("/")[-1]
                c.fetch(f"{base}/{n}", sec_doc_name(t, r.accessionNumber, n))
    # TSMC 董事会决议 6-K（季度股息的新台币金额、普通股除息日）：2026-04-01 以来的全部
    tsm = sec_subs("TSM")
    for _, r in tsm[(tsm.form == "6-K") & (tsm.filingDate >= "2026-04-01") & (tsm.filingDate <= str(ASOF.date()))
                    & tsm.primaryDocument.str.contains("boardx")].iterrows():
        c.fetch(f"https://www.sec.gov/Archives/edgar/data/{r.cik}/{r.accessionNumber.replace('-', '')}/{r.primaryDocument}",
                sec_doc_name("TSM", r.accessionNumber, r.primaryDocument))
    c.save_manifest()
    print("[fetch-sec] 完成")


def _web_manifest() -> dict:
    if WEB_MANIFEST.exists():
        return json.loads(WEB_MANIFEST.read_text(encoding="utf-8"))
    return {"schema": "cc14-sell-web-raw/1", "user_agent": WEB_UA,
            "rate_limit": f">= {WEB_MIN_INTERVAL}s between requests", "files": {}, "failed_fetches": []}


def web_get(man: dict, url: str, relname: str) -> bytes | None:
    """取回公开页面存到 raw/web/relname；已存在则读存档。失败只登记（不绕过）。"""
    import requests
    p = WEB_DIR / relname
    if p.exists():
        return p.read_bytes()
    if str(man["files"].get(relname, {}).get("error", "")).startswith("HTTP"):
        return None          # 已登记的 HTTP 拒绝（403 等）：不重试、不绕过；超时等网络错误下次运行再试一次
    wait = WEB_MIN_INTERVAL - (time.monotonic() - _last_web[0])
    if wait > 0:
        time.sleep(wait)
    rec = {"url": url, "retrieved_at_utc": now_utc()}
    try:
        r = requests.get(url, headers={"User-Agent": WEB_UA}, timeout=40)
        _last_web[0] = time.monotonic()
        rec.update(http_status=r.status_code, final_url=r.url, content_type=r.headers.get("Content-Type", ""))
        if r.status_code != 200:
            rec["error"] = f"HTTP {r.status_code}"
    except Exception as e:  # 网络错误只登记
        _last_web[0] = time.monotonic()
        rec["error"] = f"{type(e).__name__}: {e}"
    if rec.get("error"):
        man["files"][relname] = rec
        man["failed_fetches"].append({"rel": relname, **rec})
        print(f"[web] 失败 {url}：{rec['error']}")
        return None
    b = r.content
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b)
    rec.update(bytes=len(b), sha256=sha256_bytes(b))
    man["files"][relname] = rec
    return b


# 公司 IR（与 src/cc14/data/fetch_events.py 同一批地址，另加 CBRS）；只用于"下一次财报日是否已公告"
TSM_CAL = "ir/ir_TSM_financial_calendar.html"
GOOGL_IR_STATIC = "ir/ir_GOOGL_investor_news.html"     # 已存档（abc.xyz/investor/news/），正文由脚本加载，不作新闻稿列表
IR_PAGES = {
    "ir/ir_WDC_events.xml": "https://investor.wdc.com/rss/events.xml",
    "ir/ir_WDC_news.xml": "https://investor.wdc.com/rss/news-releases.xml",
    "ir/ir_TEM_events.xml": "https://investors.tempus.com/rss/events.xml",
    "ir/ir_TEM_news.xml": "https://investors.tempus.com/rss/news-releases.xml",
    "ir/ir_FORM_events.xml": "https://investors.formfactor.com/rss/events.xml",
    "ir/ir_FORM_news.xml": "https://investors.formfactor.com/rss/news-releases.xml",
    "ir/ir_CBRS_events.xml": "https://investors.cerebras.ai/rss/events.xml",
    "ir/ir_CBRS_news.xml": "https://investors.cerebras.ai/rss/news-releases.xml",
    "ir/ir_MU_events_upcoming.json": "https://investors.micron.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir/ir_BE_events_upcoming.json": "https://investor.bloomenergy.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir/ir_LITE_events_upcoming.json": "https://investor.lumentum.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir/ir_HBM_events_upcoming.json": "https://www.hudbayminerals.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir/ir_NBIS_newsroom.html": "https://nebius.com/newsroom",
    # SPEC v0.2 加入的四只
    TSM_CAL: "https://investor.tsmc.com/english/financial-calendar",
    "ir/ir_NVDA_events_upcoming.json": "https://investor.nvidia.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir/ir_CRWV_events_upcoming.json": "https://investors.coreweave.com/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    "ir/ir_TSM_news.html": "https://pr.tsmc.com/english/latest-news",
    # abc.xyz 也是 Q4 平台：投资者新闻页的正文由脚本加载，静态 HTML 不可用，改取同站的 PressRelease、Event 接口
    "ir/ir_GOOGL_events_upcoming.json": "https://abc.xyz/feed/Event.svc/GetEventList?LanguageId=1&eventDateFilter=1&pageSize=10&pageNumber=0",
    # 公司新闻稿列表（列出窗口内全部公司新闻稿用；地址取自各 IR 首页 <link rel="alternate" type="application/rss+xml"> 或
    # 同站 Q4 平台的 PressRelease 接口，与上面的 Event 接口同一平台）
    "ir/ir_MXL_news.xml": "https://investors.maxlinear.com/rss",
    "ir/ir_INTC_news.xml": "https://www.intc.com/news-events/press-releases/rss",
    "ir/ir_MRVL_news.xml": "https://investor.marvell.com/news-events/press-releases/rss",
    **{f"ir/ir_{t}_news.json": f"https://{host}/feed/PressRelease.svc/GetPressReleaseList?LanguageId=1&bodyType=0&pressReleaseDateFilter=3"
                               "&categoryId=00000000-0000-0000-0000-000000000000&pageSize=20&pageNumber=0&tagList=&includeTags=true&year=-1"
                               "&excludeSelection=1"
       for t, host in [("MU", "investors.micron.com"), ("BE", "investor.bloomenergy.com"), ("LITE", "investor.lumentum.com"),
                       ("HBM", "www.hudbayminerals.com"), ("ENTG", "investor.entegris.com"), ("AXTI", "investors.axt.com"),
                       ("NVDA", "investor.nvidia.com"), ("CRWV", "investors.coreweave.com"), ("GOOGL", "abc.xyz")]},
    # CRWV 第一页（20 条）只到 2026-08-10，不含上一季的财报日公告；第二页用于"上一季公告提前天数"（announce_lead）
    "ir/ir_CRWV_p2_news.json": "https://investors.coreweave.com/feed/PressRelease.svc/GetPressReleaseList?LanguageId=1&bodyType=0"
                               "&pressReleaseDateFilter=3&categoryId=00000000-0000-0000-0000-000000000000&pageSize=20&pageNumber=1"
                               "&tagList=&includeTags=true&year=-1&excludeSelection=1",
}
GOOGL_IR_LIST = "ir/ir_GOOGL_news.json"


def feed_urls(t: str) -> dict[str, str]:
    """新闻索引：Yahoo Finance 与 Nasdaq 的公开 RSS（标题、时间、链接；只作线索与存档）。"""
    return {f"feeds/yahoo_{t}.xml": f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={t}&region=US&lang=en-US",
            f"feeds/nasdaq_{t}.xml": f"https://www.nasdaq.com/feed/rssoutbound?symbol={t}"}


def parse_rss(b: bytes, ticker: str, feed: str) -> list[dict]:
    import html as _h
    txt = b.decode("utf-8", "replace")
    out = []
    for it in re.findall(r"<item>(.*?)</item>", txt, re.S):
        def g(tag):
            m = re.search(rf"<{tag}>(.*?)</{tag}>", it, re.S)
            v = m.group(1).strip() if m else ""
            v = re.sub(r"^<!\[CDATA\[(.*)\]\]>$", r"\1", v, flags=re.S)
            return _h.unescape(v).strip()
        pub = pd.to_datetime(g("pubDate"), utc=True, errors="coerce")
        link = re.sub(r"\?\.tsrc=rss$", "", g("link"))
        out.append({"ticker": ticker, "feed": feed, "pub_utc": pub, "pub_raw": g("pubDate"), "title": g("title"), "link": link,
                    "description": re.sub(r"<[^>]+>", " ", g("description"))[:600]})
    return out


# 从新闻索引里挑要存档的原文（规则，不是挑结论）：
#   财报日公告：标题含"Schedules / to Report / Announces Conference Call / to Announce … Quarter … Results/Earnings"；
#   大幅涨跌与事件：按代码给出的标题关键词，发布时间在 09-25 16:00 ET（收盘）之后到 10-03 12:00 UTC
#   （10-02 收盘后到次日的报道也收，因为窗口末日的涨跌多在收盘后才有报道）。
# 公告写法：Schedules / to Report / to Announce / Conference Call / Release Date / to Release，以及
# "Announces Reporting Date for …"（LITE 2026-07-13）、"Announces Earnings Date for …"（AXTI 2026-01-08）这类"… Date"写法
ANNOUNCE_RE = re.compile(r"(?i)^(?=.*(schedul|to report|to announce|conference call|release date|to release|reporting date|"
                         r"report date|earnings date))"
                         r"(?=.*(quarter|fiscal|q[1-4]))(?=.*(results|earnings)).*$")
MOVE_RE = {
    "WDC": re.compile(r"(?i)toshiba|western digital.*(crash|sink|slide|fall|drop|tumble|retreat|lower)"),
    "MXL": re.compile(r"(?i)maxlinear.*(soar|gain|jump|surge|rall)"),
    "CBRS": re.compile(r"(?i)cerebras.*(fall|slide|slip|drop|sink|upgrade|lock|insider|ipo price|openai|nvidia)|research calls.*cerebras"),
    "BE": re.compile(r"(?i)bloom energy.*(jump|soar|sink|fall|climb|slide)|jefferies.*bloom"),
    "MU": re.compile(r"(?i)micron.*(q4|fourth quarter|earnings|results|record|rose|stock)"),
    "LITE": re.compile(r"(?i)lumentum.*(surge|soar|rise|jump|up \d)"),
    "FORM": re.compile(r"(?i)formfactor.*(jump|surge|buy)"),
    "TEM": re.compile(r"(?i)tempus.*(fall|drop|slide|sink|acqui|merger)"),
}
if ASOF != pd.Timestamp("2026-10-02"):
    # 10-02 那一期的关键词是按当周规格点名的事件手写的；其后各期一律用通用写法（公司名 + 涨跌、评级、并购字样）
    MOVE_RE = {}
GENERIC_MOVE = r"(soar|surge|jump|plunge|sink|tumble|slide|fall|drop|rall|climb|crash|downgrade|upgrade|acqui|merger|guidance|offering)"
MAX_ARTICLES_PER_TICKER = 6
NEWS_FROM = WIN_START_ET.tz_convert("UTC")                 # 09-25 16:00 ET（09-25 收盘之后），与 SEC 窗口同一起点
ANN_FROM = pd.Timestamp("2026-08-15 00:00", tz="UTC")      # 财报日公告往前多看一段（各家 Q2 财报之后），防止 09-25 之前已公告而 cc14 漏记
NEWS_TO = (ASOF + pd.Timedelta(days=1, hours=12)).tz_localize("UTC")   # 窗口末日收盘后到次日 12:00 UTC 的报道也收


def article_name(t: str, link: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", link.split("://", 1)[-1])[:120].strip("-")
    return f"articles/{t}_{slug}.html"


def select_articles(items: list[dict]) -> list[dict]:
    df = pd.DataFrame(items)
    if df.empty:
        return []
    df = df[(df.pub_utc >= ANN_FROM) & (df.pub_utc <= NEWS_TO)]
    # 同一标题在两个索引里都出现时只取一条；优先 Yahoo（Nasdaq 文章页对诚实 UA 常返回 403）
    df = df.sort_values(["feed"], ascending=False).drop_duplicates(["ticker", "title"])
    sel = []
    for t, g in df.groupby("ticker"):
        a = g[g.title.str.contains(ANNOUNCE_RE)]
        g = g[g.pub_utc >= NEWS_FROM]
        pat = MOVE_RE[t] if t in MOVE_RE else re.compile(rf"(?i)({COMPANY_ALIAS[t]}).*{GENERIC_MOVE}")
        m = g[g.title.str.contains(pat)]
        pick = pd.concat([a, m.sort_values("pub_utc").head(MAX_ARTICLES_PER_TICKER)]).drop_duplicates("link")
        for _, r in pick.iterrows():
            sel.append({**r.to_dict(), "kind": "announcement" if ANNOUNCE_RE.search(r.title) else "move"})
    return sel


def fetch_web() -> None:
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    man = _web_manifest()
    for name, url in IR_PAGES.items():
        web_get(man, url, name)
    items = []
    for t in TARGETS:
        for name, url in feed_urls(t).items():
            b = web_get(man, url, name)
            if b:
                items += parse_rss(b, t, name)
    WEB_MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    for a in select_articles(items):
        web_get(man, a["link"], article_name(a["ticker"], a["link"]))
        WEB_MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    fetch_release_bodies(man)
    print(f"[fetch-web] 完成；失败 {len(man['failed_fetches'])} 条（只登记）")


def fetch_yf_events() -> None:
    """yfinance 的财报日、日历、股息动作：只作对照（确认状态一律以公司公告为准）。"""
    import yfinance as yf
    d = RAW / "yf_events"
    d.mkdir(parents=True, exist_ok=True)
    mp = d / "_manifest.json"
    man = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {
        "schema": "cc14-sell-yf-events/1", "yfinance_version": yf.__version__, "http_client_note": YF_NOTE, "files": {}}
    for t in TARGETS:
        tk = yf.Ticker(t)
        jobs = {f"{t}_earnings_dates.csv": lambda: tk.get_earnings_dates(limit=12).to_csv().encode(),
                f"{t}_calendar.json": lambda: json.dumps(tk.calendar, default=str, ensure_ascii=False, indent=1).encode(),
                f"{t}_actions.csv": lambda: (lambda h: h.loc[(h["Dividends"] != 0) | (h["Stock Splits"] != 0),
                                                             ["Dividends", "Stock Splits"]])(
                    tk.history(start="2025-01-01", auto_adjust=False, actions=True)).to_csv().encode()}
        for name, job in jobs.items():
            p = d / name
            if p.exists():
                continue
            for k in range(4):
                try:
                    b = job()
                    break
                except Exception as e:  # yfinance 偶发限流
                    b, err = None, f"{type(e).__name__}: {e}"
                    time.sleep(5 * (k + 1))
            if b is None:
                man["files"][name] = {"error": err, "attempted_at_utc": now_utc()}
                continue
            p.write_bytes(b)
            man["files"][name] = {"source": f"yfinance Ticker('{t}')", "retrieved_at_utc": now_utc(),
                                  "sha256": sha256_bytes(b), "bytes": len(b)}
            time.sleep(0.5)
        mp.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print("[fetch-yf-events] 完成")


def fetch_events() -> None:
    fetch_sec()
    fetch_web()
    fetch_yf_events()


# ================================================================== 构建：共用
import html as _html  # noqa: E402

MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                          "september", "october", "november", "december"])}
MONTHS.update({"jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
               "oct": 10, "nov": 11, "dec": 12})
DATE_RE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
                     r"Jan\.|Feb\.|Mar\.|Apr\.|Jun\.|Jul\.|Aug\.|Sept?\.|Oct\.|Nov\.|Dec\.)\s+(\d{1,2}),\s+(\d{4})")
PRICE_TOL_ABS = 1.5e-6        # 两份 csv 都按 %.6f 写出：差 ≤ 舍入误差视为相同
PRICE_FIELDS = ["open", "high", "low", "close", "close_raw", "adj_close"]
MOVE_DAILY_MIN = 0.08         # 列出窗口内 |日收益| ≥ 8% 的单日涨跌（规格点名的 WDC、MXL 均在内）
MOVE_CUM_MIN = 0.15           # 列出 09-25 → 10-02 累计 |收益| ≥ 15% 的名字
CHAIN_S_TOL = 0.005           # 链文件 underlying_price 与 10-02 close_raw 之差（美元）
QC_DTE = (7, 110)             # 规格 §3.1 的候选期限
QC_CORE = {"dte": (25, 70), "delta": (0.10, 0.35)}   # 规格 §3.2 的主要选约区（约 25–70 天、近中远三档 delta）
MU_REPORT_DATE = pd.Timestamp("2026-09-30")          # 规格 §1：MU 已于该日公布


def html_text(b: bytes) -> str:
    t = b.decode("utf-8", "replace")
    t = re.sub(r"(?is)<script.*?</script>|<style.*?</style>", " ", t)
    t = re.sub(r"(?s)<!\[CDATA\[(.*?)\]\]>", r"\1", t)        # RSS 的 CDATA 段是正文，不当作标签删掉
    t = _html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t).strip()


def parse_date_str(s: str) -> pd.Timestamp:
    m = DATE_RE.search(s)
    mon = MONTHS[m.group(1).lower().rstrip(".")]
    return pd.Timestamp(int(m.group(3)), mon, int(m.group(2)))


def web_manifest() -> dict:
    return json.loads(WEB_MANIFEST.read_text(encoding="utf-8"))


def archived(relname: str) -> Path:
    return WEB_DIR / relname


def excerpt(text: str, pattern: str, maxlen: int = 420) -> str:
    m = re.search(pattern, text, re.S)
    if not m:
        return ""
    q = m.group(0)
    return q if len(q) <= maxlen else q[: maxlen - 1] + "…"


def redact_public_contacts(text: str) -> str:
    """只脱敏派生摘要中的公开联系邮箱；原始存档及其哈希保持不变。"""
    return re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", "[邮箱已脱敏]", text)


def news_index() -> pd.DataFrame:
    items = []
    for t in TARGETS:
        for name in feed_urls(t):
            p = WEB_DIR / name
            if p.exists():
                items += parse_rss(p.read_bytes(), t, name)
    df = pd.DataFrame(items).drop(columns="pub_raw", errors="ignore")     # pub_raw 只供活动日程用
    for col in ("title", "description"):
        if col in df:
            df[col] = df[col].map(redact_public_contacts)
    return df


# ================================================================== 构建：公司新闻稿（窗口内全部列出）
# 两类来源合并、按标题去重：
#   (1) 公司 IR 的新闻稿列表（raw/web/ir/ir_<T>_news.xml|json；NBIS 用 newsroom 页），列表里每条都是公司新闻稿；
#   (2) Yahoo/Nasdaq 新闻索引里正文以电头开头（"CITY, State., Month D, YYYY--"、"(GLOBE NEWSWIRE) --" 等）、
#       且电头之后紧接本公司名称或"交易所: 代码"的条目（即公司新闻稿的转载；电头后是别家名称的如律所公告，记为第三方，不计入）。
# 各来源最早一条的时间另列：最早一条晚于窗口起点的来源单独不能证明"窗口内没有"。
DATELINE_RE = re.compile(r"^\s*[A-Z][A-Za-z.'&\- ]+,\s*(?:[A-Za-z.' ]+,\s*)?"
                         r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},\s+\d{4}\s*(?:--|—|–|/[A-Za-z]+/|\([A-Z ]+\)\s*--)"
                         r"|(?:[A-Za-z.' ]+)?--\(BUSINESS WIRE\)--[A-Za-z.]+\s+\d{1,2},\s+\d{4}--)")
COMPANY_ALIAS = {"BE": "Bloom Energy", "TEM": "Tempus", "AXTI": "AXT", "FORM": "FormFactor", "WDC": r"Western Digital|WD\b",
                 "ENTG": "Entegris", "MRVL": "Marvell", "MXL": "MaxLinear", "MU": "Micron", "HBM": "Hudbay", "INTC": "Intel",
                 "NBIS": "Nebius", "LITE": "Lumentum", "CBRS": "Cerebras",
                 "TSM": r"Taiwan Semiconductor|TSMC", "NVDA": "NVIDIA", "GOOGL": r"Alphabet|Google", "CRWV": "CoreWeave"}


def _title_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())[:48]


def ir_release_items(t: str) -> list[dict]:
    """公司 IR 新闻稿列表 → [{ticker, pub_et, time_known, title, link, archive}]。"""
    out = []
    for n in sorted(IR_PAGES):
        p = WEB_DIR / n
        if f"_{t}_" not in n or not p.exists():
            continue
        if n.endswith("_news.xml"):
            for it in parse_rss(p.read_bytes(), t, n):
                out.append({"pub_et": it["pub_utc"].tz_convert(NY), "time_known": True, "title": it["title"], "link": it["link"],
                            "archive": rel(p)})
        elif n.endswith("_news.json"):          # Q4 平台：PressReleaseDate 为美东时间（与通讯社发布时间核对一致）
            for it in json.loads(p.read_text(encoding="utf-8"))["GetPressReleaseListResult"]:
                out.append({"pub_et": pd.Timestamp(pd.to_datetime(it["PressReleaseDate"], format="%m/%d/%Y %H:%M:%S")).tz_localize(NY),
                            "time_known": True, "title": it["Headline"], "link": it.get("LinkToDetailPage", ""), "archive": rel(p)})
        elif n.endswith("_news.html"):          # TSM：TSMC 新闻中心"YYYY/MM/DD 标题"，只有日期
            txt = html_text(p.read_bytes())
            seg = txt[txt.find("All Categories"):]
            for m in re.finditer(r"(\d{4}/\d{2}/\d{2}) (.+?)(?= \d{4}/\d{2}/\d{2} | Related Information)", seg):
                out.append({"pub_et": pd.Timestamp(m.group(1).replace("/", "-")).tz_localize(NY), "time_known": False,
                            "title": m.group(2).strip(), "link": "", "archive": rel(p)})
        elif n.endswith("_newsroom.html"):      # NBIS：标题后紧跟"Month D, YYYY"，只有日期
            txt = re.sub(r"<[^>]+>", "|", p.read_text(encoding="utf-8", errors="replace"))
            for m in re.finditer(r"\|{3,}([^|<>]{8,300}?)\|{3,}((?:January|February|March|April|May|June|July|August|September|October|"
                                 r"November|December) \d{1,2}, \d{4})\|", txt):
                out.append({"pub_et": parse_date_str(m.group(2)).tz_localize(NY), "time_known": False,
                            "title": _html.unescape(m.group(1)).strip(), "link": "", "archive": rel(p)})
    return out


def feed_release_items(t: str, news: pd.DataFrame) -> list[dict]:
    out = []
    g = news[news.ticker == t] if len(news) else news
    for r in g.itertuples():
        m = DATELINE_RE.match(str(r.description))
        if not m:
            continue
        rest = str(r.description)[m.end(): m.end() + 160]
        own = bool(re.match(rf"[\W_]*(?:{COMPANY_ALIAS[t]})", rest, re.I) or re.search(rf":\s*{t}\b", rest))
        out.append({"pub_et": pd.Timestamp(r.pub_utc).tz_convert(NY), "time_known": True, "title": r.title, "link": r.link,
                    "archive": rel(WEB_DIR / r.feed), "own": own, "dateline": str(r.description)[: m.end()].strip()})
    return out


def in_window(ts: pd.Timestamp, time_known: bool) -> bool:
    if time_known:
        return bool(WIN_START_ET < ts <= WIN_END_ET)
    return bool(PREV_ASOF < ts.tz_localize(None).normalize() <= ASOF)      # 只有日期：09-26 到 10-02（10-02 当日可能在收盘后）


def company_releases(news: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (新闻稿表, 来源覆盖表)。新闻稿表含 ANN_FROM 以来的全部条目（in_window 标出窗口内的）。"""
    rows, cov = [], []
    for t in TARGETS:
        ir = ir_release_items(t)
        fd = feed_release_items(t, news)
        allfeed = [{"archive": rel(WEB_DIR / r.feed), "pub_et": pd.Timestamp(r.pub_utc).tz_convert(NY)}
                   for r in (news[news.ticker == t].itertuples() if len(news) else [])]
        for src, items in [("IR", ir), ("feed", allfeed)]:      # 新闻索引的覆盖按索引全部条目算（不只电头条目）
            by = {}
            for it in items:
                by.setdefault(it["archive"], []).append(it["pub_et"])
            for a, ts in by.items():
                cov.append({"ticker": t, "source": src, "archive": a, "n_items": len(ts), "earliest_et": str(min(ts)), "latest_et": str(max(ts)),
                            "covers_window_start": bool(min(ts) <= WIN_START_ET)})
        if not ir:
            cov.append({"ticker": t, "source": "IR", "archive": "", "n_items": 0, "earliest_et": "", "latest_et": "", "covers_window_start": False})
        merged = {}
        for src, items in [("IR", ir), ("feed", fd)]:
            for it in items:
                if it["pub_et"].tz_convert("UTC") < ANN_FROM:
                    continue
                k = _title_key(it["title"])
                own = it.get("own", True)
                if k in merged:
                    m = merged[k]
                    m["archives"] = "；".join(sorted(set(m["archives"].split("；")) | {it["archive"]}))
                    if it["time_known"] and not m["time_known"]:
                        m.update(pub_et=it["pub_et"], time_known=True)
                    m["company_release"] = m["company_release"] or own
                    m["dateline"] = m["dateline"] or it.get("dateline", "")
                    continue
                merged[k] = {"ticker": t, "pub_et": it["pub_et"], "time_known": it["time_known"], "title": it["title"], "link": it["link"],
                             "archives": it["archive"], "company_release": own, "dateline": it.get("dateline", "")}
        rows += list(merged.values())
    df = pd.DataFrame(rows)
    df["in_window"] = [in_window(a, b) for a, b in zip(df.pub_et, df.time_known)]
    df["earnings_date_announcement"] = df.title.str.contains(ANNOUNCE_RE)
    df["date"] = [str(x.date()) for x in df.pub_et]
    df["pub_et"] = [str(x) if k else "" for x, k in zip(df.pub_et, df.time_known)]
    df = df.sort_values(["ticker", "date", "pub_et"]).reset_index(drop=True)
    return df[["ticker", "date", "pub_et", "time_known", "title", "company_release", "in_window", "earnings_date_announcement",
               "dateline", "link", "archives"]], pd.DataFrame(cov)


def release_phrase(rel_df: pd.DataFrame, t: str) -> dict:
    """事件原因模板里的 {n_pr}、{pr_list}、{n_8k}：由新闻稿表与 SEC 窗口现场生成。"""
    w = rel_df[(rel_df.ticker == t) & rel_df.in_window & rel_df.company_release]
    items = [f"{r.date}{' ' + r.pub_et[11:16] + ' ET' if r.time_known else ''} \"{r.title}\""
             + ("（财报日公告）" if r.earnings_date_announcement else "") for r in w.itertuples()]
    n8k = int(sec_window(sec_subs(t), None, "in").form.astype(str).str.startswith("8-K").sum())
    return {"n_pr": len(w), "pr_list": ("：" + "；".join(items)) if items else "", "n_8k": n8k}


# ================================================================== 构建：价格、利率、日历、元数据
def build_prices(yfd: Path) -> tuple[pd.DataFrame, dict]:
    from cc14.data import fetch_prices as fp
    saved = fp.END
    fp.END = ASOF                    # 运行时改 fp 的输出末日（不改 fp 文件）；build_one 只取 END 及以前
    try:
        frames = [fp.build_one(fp.load_raw(yfd, t), t) for t in OUT_TICKERS]
        splits = {t: {str(k.date()): float(v) for k, v in fp.split_events(fp.load_raw(yfd, t)).items()} for t in OUT_TICKERS}
    finally:
        fp.END = saved
    px = pd.concat(frames, ignore_index=True).sort_values(["ticker", "date"]).reset_index(drop=True)
    BASE.mkdir(parents=True, exist_ok=True)
    px.to_csv(BASE / "prices_daily.csv", index=False, float_format="%.6f")
    px = pd.read_csv(BASE / "prices_daily.csv", parse_dates=["date"])     # 按写出的精度比较
    last = px.groupby("ticker").date.max()
    chk = {"n_rows": int(len(px)), "n_tickers": int(px.ticker.nunique()),
           "tickers_not_ending_asof": sorted(last[last != ASOF].index.tolist()),
           "splits_in_archive": {t: s for t, s in splits.items() if s}}
    return px, chk


def overlap_compare(px: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """与 data/cc14/prices_daily.csv 的重叠部分逐格比较。adj_close 整段等比的差（Yahoo 因新除息重算复权）单列，不计为修订。"""
    old = pd.read_csv(PREV_BASE / "prices_daily.csv", parse_dates=["date"])
    m = old.merge(px, on=["date", "ticker"], how="outer", suffixes=("_old", "_new"), indicator=True)
    m = m[m.date <= PREV_ASOF]
    only_old = m[m._merge == "left_only"][["ticker", "date"]]
    only_new = m[m._merge == "right_only"][["ticker", "date"]]
    b = m[m._merge == "both"].copy()
    summ, det = [], []
    for t, g in b.groupby("ticker"):
        for f in PRICE_FIELDS + ["volume"]:
            o, n = g[f + "_old"].astype(float), g[f + "_new"].astype(float)
            if f == "volume":
                diff = (o - n).abs() > 0.5
            else:
                diff = (o - n).abs() > np.maximum(PRICE_TOL_ABS, 1e-7 * o.abs())
            ratio = (n / o)[diff]
            uniform = bool(f == "adj_close" and diff.sum() >= 20 and (ratio.max() / ratio.min() - 1) < 2e-5)
            summ.append({"ticker": t, "field": f, "n_overlap": int(len(g)), "n_diff": int(diff.sum()),
                         "max_abs_rel_diff": float(((n - o).abs() / o.abs().replace(0, np.nan))[diff].max()) if diff.any() else 0.0,
                         "first_diff": str(g.date[diff].min().date()) if diff.any() else "",
                         "last_diff": str(g.date[diff].max().date()) if diff.any() else "",
                         "uniform_rescale": uniform, "rescale_ratio": float(ratio.median()) if uniform else np.nan})
            if diff.any() and not uniform:
                for i in g.index[diff]:
                    det.append({"ticker": t, "date": str(g.date[i].date()), "field": f, "old": float(o[i]), "new": float(n[i]),
                                "rel_diff": float(n[i] / o[i] - 1) if o[i] else np.nan})
    S = pd.DataFrame(summ)
    D = pd.DataFrame(det, columns=["ticker", "date", "field", "old", "new", "rel_diff"])
    info = {"n_overlap_rows": int(len(b)), "n_only_old": int(len(only_old)), "n_only_new": int(len(only_new)),
            "only_old": only_old.astype(str).to_dict("records")[:50], "only_new": only_new.astype(str).to_dict("records")[:50],
            "n_revised_cells": int(len(D)), "n_revised_tickers": int(D.ticker.nunique()) if len(D) else 0,
            "uniform_rescale_tickers": sorted(S[S.uniform_rescale].ticker.unique().tolist())}
    return S, D, info


def build_rate(yfd: Path) -> dict:
    h = pd.read_csv(yfd / "_IRX.csv", parse_dates=["Date"])
    h = h[h.Close.notna() & (h.Date <= ASOF)]
    out = pd.DataFrame({"date": h.Date.dt.strftime("%Y-%m-%d"), "rate_pct": h.Close.values,
                        "source": "yfinance ^IRX (13w T-bill discount yield)"})
    out.to_csv(BASE / "dtb3_daily.csv", index=False)
    old = pd.read_csv(ROOT / "data" / "aux" / "dtb3_daily.csv")
    j = old.merge(out, on="date", suffixes=("_old", "_new"))
    d = (j.rate_pct_old - j.rate_pct_new).abs()
    return {"rows": int(len(out)), "last": str(out.date.iloc[-1]), "rate_pct_asof": float(out.rate_pct.iloc[-1]),
            "overlap_rows": int(len(j)), "overlap_n_diff_gt_1e-6": int((d > 1e-6).sum()), "overlap_max_abs_diff": float(d.max())}


def build_calendar_meta(px: pd.DataFrame) -> dict:
    shutil.copyfile(PREV_BASE / "trading_calendar.csv", BASE / "trading_calendar.csv")
    shutil.copyfile(PREV_BASE / "ticker_meta.csv", BASE / "ticker_meta.csv")
    cal = pd.read_csv(BASE / "trading_calendar.csv", parse_dates=["date"])
    ses = cal[(cal.is_session == 1) & (cal.date > PREV_ASOF) & (cal.date <= ASOF)].date
    win = px[(px.date > PREV_ASOF) & (px.date <= ASOF)]
    missing = []
    for t in OUT_TICKERS:
        have = set(win[win.ticker == t].date)
        miss = [str(d.date()) for d in ses if d not in have]
        extra = [str(d.date()) for d in have if d not in set(ses)]
        if miss or extra:
            missing.append({"ticker": t, "missing_sessions": miss, "extra_dates": extra})
    return {"sessions_in_window": [str(d.date()) for d in ses], "calendar_last": str(cal.date.max().date()),
            "price_session_mismatch": missing}


# ================================================================== 构建：财报日
WIRE_RE = re.compile(r"((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})"
                     r"\s*--\s*\(\s*(BUSINESS WIRE|GLOBE NEWSWIRE|PR NEWSWIRE|ACCESSWIRE)\s*\)\s*--")
BMO_RE = re.compile(r"(?i)before the (opening of the )?market|before (the )?market open|prior to (the )?market open")
AMC_RE = re.compile(r"(?i)after (the )?(close of (the )?market|market close|markets? close)|following the close of (the )?market|"
                    r"after the market closes")


def parse_announcement(txt: str) -> dict:
    """从新闻稿正文解析公布日与时段：电头（通讯社）之后第一句"will/to announce|release|report"，取其后 300 字内
    第一个不早于电头日期的日期；时段看同一段里的 before the opening / after the close 等措辞。"""
    m = WIRE_RE.search(txt)
    if not m:
        return {"ok": False, "why": "未找到通讯社电头"}
    dl = parse_date_str(m.group(1))
    body = txt[m.end(): m.end() + 2000]
    k = re.search(r"(?i)\b(will|to)\s+(announce|release|report)\b", body)
    if not k:
        return {"ok": False, "why": "未找到公布句"}
    w = body[k.start(): k.start() + 300]
    dm = [x for x in DATE_RE.finditer(w) if parse_date_str(x.group(0)) >= dl]
    if not dm:
        return {"ok": False, "why": "公布句中无日期"}
    d = parse_date_str(dm[0].group(0))
    seg = w[: dm[0].end()]
    timing = "BMO" if BMO_RE.search(seg) else ("AMC" if AMC_RE.search(seg) else "UNK")
    quote = (body[: k.start()] if k.start() <= 300 else "…" + body[k.start() - 200: k.start()]) + seg
    return {"ok": True, "why": "", "wire": m.group(2), "dateline": str(dl.date()), "date": str(d.date()), "timing": timing, "quote": quote}


VERB_RE = re.compile(r"(?i)\b(will|to)\s+(announce|release|report|hold|host|conduct)\b")
CLOCK_RE = re.compile(r"(?i)(\d{1,2}):(\d{2})\s*(a\.?m\.?|p\.?m\.?)\s*\(?\s*(Pacific|Eastern|Mountain|Central|PT|ET|PDT|EDT|PST|EST|MT|CT)")
TZ_OFF = {"pacific": 3, "pt": 3, "pdt": 3, "pst": 3, "mountain": 2, "mt": 2, "central": 1, "ct": 1, "eastern": 0, "et": 0, "edt": 0, "est": 0}
AMC2_RE = re.compile(r"(?i)after (the )?close of (the )?market|after (the )?market'?s? close")


def parse_announcement_lenient(txt: str, pub: pd.Timestamp) -> dict:
    """公司 IR 正文或电头写法不同的转载（如 "Oct. 07, 2026 (GLOBE NEWSWIRE) --"、"(October 6, 2026) –"、"November 5 th , 2026"）：
    有通讯社电头时取电头后第一个"will/to announce|release|report|hold"句，否则取最后一个（标题在前、正文在后），其后 300 字内第一个晚于发布日的日期为公布日
    （没写年份的取发布日之后最近的一个）；时段看同段的 before/after market 措辞，或"h:mm a.m./p.m. 时区"换成美东（≥ 16:00 为盘后，< 9:30 为盘前）。"""
    norm = lambda x: re.sub(r"(\d)\s+(st|nd|rd|th)\b\s*,?", r"\1\2,", x)  # noqa: E731  只用于找日期；摘录取原文
    t = txt
    cands = []
    for k in VERB_RE.finditer(t):
        w = t[k.start(): k.start() + 300]
        ds = future_dates(norm(w), pub)
        if ds:
            cands.append((k, w, ds[0]))
    if not cands:
        return {"ok": False, "why": "宽松解析：未找到带日期的公布句"}
    wm = re.search(r"\((BUSINESS WIRE|GLOBE NEWSWIRE|PR NEWSWIRE|ACCESSWIRE)\)", t)
    body = [c for c in cands if wm and c[0].start() > wm.start()]
    # 有电头时取电头后第一个公布句（正文）；转载页正文之后的"相关新闻"栏是别家公司的公布句（10-14 FORM 页的 "on Aug. 26"）
    k, w, (d, dtxt) = body[0] if body else cands[-1]
    mm = MD_RE.match(dtxt)
    loc = re.search(re.escape(mm.group(1)) + r"\s+" + mm.group(2) + r"(?:\s*(?:st|nd|rd|th))?(?:\s*,?\s*\d{4})?", w)
    seg = w[: (loc.end() if loc else len(w)) + 160]
    timing = "BMO" if BMO_RE.search(seg) else ("AMC" if (AMC_RE.search(seg) or AMC2_RE.search(seg)) else "UNK")
    if timing == "UNK":
        m = CLOCK_RE.search(seg)
        if m:
            h = int(m.group(1)) % 12 + (12 if m.group(3).lower().startswith("p") else 0) + TZ_OFF[m.group(4).lower()]
            hm = f"{h:02d}:{m.group(2)}"
            timing = "AMC" if hm >= "16:00" else ("BMO" if hm < SESSION_OPEN else "UNK")
    if k.group(2).lower() in ("hold", "host", "conduct"):
        timing = "UNK"                  # 电话会时间不等于业绩公布时间；不据此猜盘前/盘后
    return {"ok": True, "why": "", "wire": wm.group(1) if wm else "公司 IR 正文", "dateline": str(pub.date()), "date": str(d.date()),
            "timing": timing, "quote": redact_public_contacts(seg.strip())}


def ir_announcements() -> list[dict]:
    """公司 IR 新闻稿列表里标题为财报日公告、发布在 ANN_FROM 到窗口末的条目：读存档的正文页（fetch_release_bodies 取回）宽松解析。"""
    rows = []
    for t in TARGETS:
        for it in ir_release_items(t):
            if not ANNOUNCE_RE.search(it["title"]) or it["pub_et"].tz_convert("UTC") < ANN_FROM or it["pub_et"] > WIN_END_ET:
                continue
            url = release_link(it["archive"].split("raw/web/", 1)[-1] if "raw/web/" in it["archive"] else it["archive"], it["link"], it["title"])
            bp = WEB_DIR / release_body_name(t, url) if url else None
            rec = {"ticker": t, "title": it["title"], "url": url, "archive": rel(bp) if bp is not None and bp.exists() else "",
                   "pub_utc": str(it["pub_et"].tz_convert("UTC")), "source_kind": "公司 IR 新闻稿正文"}
            if bp is None or not bp.exists():
                rows.append({**rec, "ok": False, "why": "正文未取回"})
                continue
            b = bp.read_bytes()
            res = parse_announcement_lenient(html_text(b), it["pub_et"].tz_localize(None).normalize())
            rows.append({**rec, **res, "pub_et": str(it["pub_et"]), "sha256": sha256_bytes(b),
                         "before_asof_close": bool(it["pub_et"] <= WIN_END_ET)})
    return rows


def announcements(news: pd.DataFrame) -> pd.DataFrame:
    """公司财报日公告（新闻稿经通讯社发布、由 Yahoo Finance 转载的原文页）。只认 10-02 收盘前发布的。"""
    rows = []
    for a in select_articles(news.to_dict("records")):
        if a["kind"] != "announcement":
            continue
        rn = article_name(a["ticker"], a["link"])
        p = archived(rn)
        rec = {"ticker": a["ticker"], "title": a["title"], "url": a["link"], "archive": rel(p) if p.exists() else "",
               "pub_utc": str(a["pub_utc"])}
        if not p.exists():
            rows.append({**rec, "ok": False, "why": "原文未取回"})
            continue
        b = p.read_bytes()
        pub_et = pd.Timestamp(a["pub_utc"]).tz_convert("America/New_York")
        res = parse_announcement(html_text(b))
        if not res["ok"] and WEEKLY:          # 周度刷新：电头写法不同的转载改用宽松解析（10-02 那一期保持原规则）
            res = parse_announcement_lenient(html_text(b), pub_et.tz_localize(None).normalize())
        if not res["ok"]:
            rows.append({**rec, **res})
            continue
        rows.append({**rec, **res, "pub_et": str(pub_et), "sha256": sha256_bytes(b),
                     "before_asof_close": bool(pub_et <= WIN_END_ET)})
    if WEEKLY:
        rows += ir_announcements()
    return pd.DataFrame(rows)


def yf_events_date() -> str:
    """yfinance 事件存档的取回日（UTC 日期，取最早一份）。"""
    m = RAW / "yf_events" / "_manifest.json"
    if not m.exists():
        return ""
    ds = [v.get("retrieved_at_utc", "")[:10] for v in json.loads(m.read_text(encoding="utf-8"))["files"].values() if v.get("retrieved_at_utc")]
    return min(ds)[5:] if ds else ""


def yf_calendar_date(t: str) -> str:
    p = RAW / "yf_events" / f"{t}_calendar.json"
    if not p.exists():
        return ""
    j = json.loads(p.read_text(encoding="utf-8"))
    v = j.get("Earnings Date") or []
    return ",".join(str(x)[:10] for x in v)


def ir_files(t: str) -> list[str]:
    return [rel(WEB_DIR / n) for n in IR_PAGES if f"_{t}_" in n and (WEB_DIR / n).exists()]


def mu_8k() -> dict:
    """MU 2026-09-30 的 8-K（2.02）：受理时间、EX-99.1 电头、电话会时间、股息宣告。"""
    r = sec_accept(sec_subs("MU"))
    r = r[(r.form == "8-K") & r["items"].astype(str).str.contains("2.02") & (r.filingDate == "2026-09-30")].iloc[0]
    ex = [p for p in (RAW / "sec" / "filings").glob(f"MU_{r.accessionNumber.replace('-', '')}_*ex991*")][0]
    txt = html_text(ex.read_bytes())
    acc_utc = r.accepted_et                     # EDGAR 头文件的受理时间（美东）
    call = excerpt(txt, r"Micron will host a conference call on [^.]*?\d{1,2}:\d{2} [ap]\.m\. Mountain Time")
    div = excerpt(txt, r"Micron.s Board of Directors declared a quarterly dividend of \$[\d.]+ per share, payable in cash on [A-Za-z]+ \d{1,2}, \d{4}, "
                       r"to shareholders of record as of the close of business on [A-Za-z]+ \d{1,2}, \d{4}\.")
    dm = re.search(r"\$([\d.]+) per share, payable in cash on ([A-Za-z]+ \d{1,2}, \d{4}), to shareholders of record as of the close of business on "
                   r"([A-Za-z]+ \d{1,2}, \d{4})", div)
    head = excerpt(txt, r"BOISE, Idaho, [A-Za-z]+ \d{1,2}, \d{4} . Micron Technology, Inc\. \(Nasdaq: MU\) today announced results[^.]*\.")
    # 财年与季度末（资产负债表表头"As of <本财年末> <上季末> <上财年末>"），用于估计下一次财报日
    bs = re.search(r"CONSOLIDATED BALANCE SHEETS \(In millions\) \(Unaudited\) As of ([A-Za-z]+ \d{1,2}, \d{4}) ([A-Za-z]+ \d{1,2}, \d{4}) "
                   r"([A-Za-z]+ \d{1,2}, \d{4})", txt)
    return {"accession": r.accessionNumber, "accepted_et": str(acc_utc), "header_file": r.header_file,
            "fy_end": str(parse_date_str(bs.group(1)).date()), "q3_end": str(parse_date_str(bs.group(2)).date()),
            "prev_fy_end": str(parse_date_str(bs.group(3)).date()), "bs_quote": bs.group(0),
            "items": r["items"], "archive": rel(ex), "sha256": sha256(ex),
            "url": f"https://www.sec.gov/Archives/edgar/data/723125/{r.accessionNumber.replace('-', '')}/{ex.name.split('_', 2)[2]}",
            "headline_quote": head, "call_quote": call, "div_quote": div,
            "div_amount": float(dm.group(1)), "div_pay": str(parse_date_str(dm.group(2)).date()),
            "div_record": str(parse_date_str(dm.group(3)).date())}


def mu_next_estimate(old: pd.DataFrame, mu: dict) -> dict:
    """MU FY2027 Q1 财报日估计：本财年末 + 13 周 = 下一季末；加上去年同季（FY2026 Q1）季末到公布的天数。
    财年末与上财年末取自 9-30 新闻稿的资产负债表表头；去年公布日取自 earnings_dates.csv 的 reported 行。"""
    fy, fy_ly = pd.Timestamp(mu["fy_end"]), pd.Timestamp(mu["prev_fy_end"])
    weeks = (fy - fy_ly).days // 7
    q1, q1_ly = fy + pd.Timedelta(weeks=13), fy_ly + pd.Timedelta(weeks=13)
    hist = old[(old.ticker == "MU") & (old.status == "reported")].sort_values("date")
    rep_ly = hist[hist.date > q1_ly].date.iloc[0]
    lag = (rep_ly - q1_ly).days
    est = q1 + pd.Timedelta(days=lag)
    sess = pd.read_csv(BASE / "trading_calendar.csv", parse_dates=["date"])
    sess = set(sess[sess.is_session == 1].date)
    shifted = ""
    while est not in sess:
        est += pd.Timedelta(days=1)
        shifted = "（顺延到下一个交易日）"
    alt = rep_ly + pd.Timedelta(days=364)
    src = (f"cc14-sell 估计：FY2027 Q1 季末 {q1.date()}（FY2026 财年末 {fy.date()} + 13 周）+ 去年同季季末到公布 {lag} 天"
           f"（FY2026 Q1 季末 {q1_ly.date()} = FY2025 财年末 {fy_ly.date()} + 13 周，公布 {rep_ly.date()}）= {est.date()}{shifted}；"
           f"FY2026 共 {weeks} 周（{fy_ly.date()} 到 {fy.date()}）。季末日期来源：MU 8-K EX-99.1（{mu['archive']}）资产负债表表头"
           f"\"{mu['bs_quote']}\"。另一口径：去年同季 {rep_ly.date()} + 364 天 = {alt.date()}（cc14 原估计法，未计入 53 周财年）")
    return {"date": est, "alt": alt, "source": src, "q1_end": q1, "lag": lag, "weeks": weeks}


# cc14 的两种估计法（src/cc14/data/build_events.estimate_methods）；source 文本里写作"另一估计法 X 为 YYYY-MM-DD"
EST_HOW = {"A": "去年同季的公布日 + 364 天", "B": "最近一次公布日 + 去年同季两次公布的间隔"}
ALT_SRC_RE = re.compile(r"另一估计法\s*([AB])\s*为\s*(\d{4}-\d{2}-\d{2})")


def est_method_label(src: str) -> str:
    """cc14 估计行 source 开头的"cc14 估计：…"→ 方法标签。"""
    if re.search(r"cc14 估计：去年同季 \S+ \+ 364 天", src):
        return f"cc14 估计法 A（{EST_HOW['A']}）"
    if re.search(r"cc14 估计：最近一次 \S+ \+ 91 天", src):
        return "最近一次公布日 + 91 天（不足一年历史，A、B 两法相同）"
    if re.search(r"cc14 估计：最近一次 \S+ \+ 去年同季间隔", src):
        return f"cc14 估计法 B（{EST_HOW['B']}）"
    return "未识别"


TSM_CAL_RE = re.compile(r"((?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4}) \(\w{3}\) "
                        r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}):\d{2} \S+ \S+ (TSMC (\dQ'\d{2}) Results - Earnings Conference and Conference Call) Asia/Taipei")


def tsm_calendar() -> dict | None:
    """TSMC IR 财务日历（公司页面，10-03 取）里 ASOF 之后的第一场业绩法说会：台北时间换成美东，美东开盘前即 BMO。"""
    p = WEB_DIR / TSM_CAL
    if not p.exists():
        return None
    b = p.read_bytes()
    for m in TSM_CAL_RE.finditer(html_text(b)):
        tw = pd.Timestamp(m.group(2), tz="Asia/Taipei")
        et = tw.tz_convert(NY)
        if et.tz_localize(None).normalize() <= ASOF:
            continue
        timing = "BMO" if et.strftime("%H:%M") < SESSION_OPEN else ("AMC" if et.strftime("%H:%M") >= "16:00" else "UNK")
        man = web_manifest()["files"].get(TSM_CAL, {})
        return {"date": et.tz_localize(None).normalize(), "timing": timing, "quarter": m.group(4), "tw": str(tw), "et": str(et),
                "quote": m.group(0), "archive": rel(p), "sha256": sha256_bytes(b), "url": man.get("url", ""),
                "retrieved_at_utc": man.get("retrieved_at_utc", "")}
    return None


def method_a(old: pd.DataFrame, t: str) -> tuple[pd.Timestamp | None, str]:
    """cc14 估计法 A（src/cc14/data/build_events.estimate_methods，只读复用）：用 earnings_dates.csv 的 reported 行现场计算。"""
    from src.cc14.data.build_events import estimate_methods
    hist = pd.DatetimeIndex(old[(old.ticker == t) & (old.status == "reported")].date)
    if len(hist) < 2:
        return None, ""
    m = estimate_methods(hist)
    return pd.Timestamp(m["A"]), m["how_A"]


def crosses(expiry: pd.Timestamp, d: pd.Timestamp, timing: str) -> bool:
    """到期日之前（含当日盘前）公布即算跨财报；当日盘后公布不算。"""
    return bool(d < expiry or (d == expiry and timing == "BMO"))


def expiries_between(t: str, d1: str, d2: str, timing: str) -> list[str]:
    """两个候选财报日下"是否跨财报"结论不同的 10-02 链到期日。"""
    if not d1 or not d2:
        return []
    a, b = pd.Timestamp(d1), pd.Timestamp(d2)
    ex = sorted({pd.Timestamp(x).normalize() for x in pd.read_parquet(CHAIN_DIR / f"{t}.parquet", columns=["expiry"]).expiry.unique()})
    return [str(x.date()) for x in ex if x > ASOF and crosses(x, a, timing) != crosses(x, b, timing)]


RESULTS_RELEASE_RE = re.compile(r"(?i)\b(reports?|announces?|releases?|delivers?)\b.*\b(results|earnings|revenue)\b")


def actual_release_evidence(t: str, text: str, form: str, exhibit: bool = False) -> list[tuple[pd.Timestamp, str]]:
    """只认实际公布动作旁的原文日期；不使用封面/签字/受理日期，也不推断公布时段。"""
    # PDF 转 HTML 偶有日数拆成两个文本节点，如 TSM 的 October 1 5 , 2026。
    text = re.sub(r"\b(\d)\s+(\d)\s*,\s*(\d{4})", r"\1\2, \3", text)
    text = re.sub(r"(?<=\d)\s+,\s*(?=\d{4})", ", ", text)
    found = []
    for m in DATE_RE.finditer(text):
        before, after = text[max(0, m.start() - 100):m.start()], text[m.end():m.end() + 650]
        quote = ""
        if form.startswith("8-K") and re.search(r"\bOn\s*$", before, re.I):
            action = re.search(r"\b(?:issued|announced|reported|released)\b.{0,180}?\b(?:financial|operating)\s+results\b", after, re.I)
            if action and re.search(COMPANY_ALIAS[t], after[:action.start()], re.I):
                clause = after[:action.end() + 160]
                if (re.search(r"\b(?:quarter|fiscal year|year ended)\b", clause, re.I)
                        and not re.search(r"\b(?:will|plans? to|expects? to|preliminary)\b", clause, re.I)):
                    quote = "On " + m.group() + clause
        elif exhibit and m.start() < 2500:
            action = re.search(r"\btoday\s+(?:announced|reported|released)\b.{0,130}?\b(?:financial|operating)\s+results\b", after[:400], re.I)
            if action and re.search(COMPANY_ALIAS[t], after[:action.start()], re.I):
                clause = after[:action.end() + 160]
                if (re.search(r"\b(?:quarter|fiscal year|year ended)\b", clause, re.I)
                        and not re.search(r"\b(?:will|plans? to|expects? to|preliminary)\b", clause, re.I)):
                    quote = m.group() + clause
        elif t == "TSM" and form == "6-K":
            # 官方 6-K 同时明确给出新闻稿实际 issued 日期和季度业绩附件；月营收/董事会稿不适用。
            if (re.search(r"Press release issued by TSMC on\s*$", before, re.I)
                    and re.search(r"\bQuarter Earnings Conference Presentation", text, re.I)):
                quote = "Press release issued by TSMC on " + m.group() + after[:180]
        if quote:
            found.append((parse_date_str(m.group()), quote.strip()))
    return found


def sec_reported_releases(t: str) -> list[dict]:
    """本期归档 SEC 原文后备；submission 日期仅作信息截止门禁，绝不当实际公布日。"""
    rows = {}
    snapshots = sorted((RAW / "sec" / "submissions").glob(f"{t}_CIK*.json"))
    if not snapshots:
        return []
    sub = json.loads(snapshots[-1].read_text(encoding="utf-8"))["filings"]["recent"]
    for i, form in enumerate(sub["form"]):
        filed = pd.Timestamp(sub["filingDate"][i])
        if not PREV_ASOF < filed <= ASOF:
            continue
        if not ((form.startswith("8-K") and "2.02" in sub["items"][i]) or (t == "TSM" and form == "6-K")):
            continue
        acc = sub["accessionNumber"][i]
        prefix = f"{t}_{acc.replace('-', '')}_"
        evidence = []
        for path in sorted((RAW / "sec" / "filings").glob(prefix + "*")):
            if path.suffix.lower() not in (".htm", ".html") or "index-headers" in path.name:
                continue
            name = path.name.removeprefix(prefix)
            is_exhibit = name != sub["primaryDocument"][i]
            for day, quote in actual_release_evidence(t, html_text(path.read_bytes()), form, is_exhibit):
                if PREV_ASOF < day <= min(ASOF, filed):
                    evidence.append((day, quote, path))
        days = {x[0] for x in evidence}
        if len(days) > 1:
            raise ValueError(f"{t} {acc} 实际公布日期原文冲突：{sorted(str(x.date()) for x in days)}")
        for day, quote, path in evidence:
            source = f"公司实际业绩公告：SEC {form} {acc} 原文“{quote}”；存档 {rel(path)}；原文未确认公布时段"
            if day in rows:
                rows[day]["source"] += "；" + source
            else:
                rows[day] = {"ticker": t, "date": day, "timing": "UNK", "confirmed": True, "status": "reported", "source": source}
    return [rows[d] for d in sorted(rows)]


def reported_releases(t: str) -> list[dict]:
    """公司实际结果公告，IR 时间优先、SEC 日期后备；不将到期预测自动转为 reported。"""
    rows = {r["date"]: r for r in sec_reported_releases(t)}
    for it in ir_release_items(t):
        day = it["pub_et"].tz_localize(None).normalize()
        if not (PREV_ASOF < day <= ASOF):
            continue
        if (not RESULTS_RELEASE_RE.search(it["title"]) or ANNOUNCE_RE.search(it["title"])
                or not re.search(r"\b(?:quarter|quarterly|fiscal|q[1-4]|full.year|annual)\b", it["title"], re.I)):
            continue
        clock = it["pub_et"].strftime("%H:%M")
        timing = ("BMO" if clock < SESSION_OPEN else "AMC" if clock >= "16:00" else "UNK") if it["time_known"] else "UNK"
        prior_source = rows[day]["source"] if day in rows else ""
        rows[day] = {"ticker": t, "date": day, "timing": timing, "confirmed": True, "status": "reported",
                     "source": f"公司实际业绩公告：{it['title']}；发布 {it['pub_et']}；公司 IR 列表存档 {it['archive']}；{it['link']}"
                               + ("；" + prior_source if prior_source else "")}
    if not rows:
        print(f"{t}：窗口内实际季度财报公布日缺失（IR/SEC 原文无可核验日期）；不转为 reported")
    return [rows[d] for d in sorted(rows)]


def roll_earnings_estimate(t: str, prior: pd.DataFrame, reported: list[dict], calendar: str) -> dict:
    """无已确认的下一期日期时，先取最新日历线索，否则以最新已知一季为锚滚动；始终标未确认。"""
    candidates = [pd.to_datetime(x, errors="coerce") for x in calendar.split(",") if x]
    candidates = sorted(d for d in candidates if pd.notna(d) and d > ASOF)
    timing = prior.iloc[-1].timing if len(prior) else "UNK"
    if candidates:
        day = candidates[0]
        source = f"yfinance 最新日历线索（{yf_events_date()} 取）；公司尚未确认下一期日期"
    else:
        anchor = max(r["date"] for r in reported) if reported else prior.date.max()
        if pd.isna(anchor):
            raise ValueError(f"{t} 缺少滚动财报日期所需的历史锚点")
        day = pd.Timestamp(anchor) + pd.Timedelta(weeks=13)
        while day <= ASOF:
            day += pd.Timedelta(weeks=13)
        source = f"以最近已知季度日期 {pd.Timestamp(anchor).date()} 加十三周滚动估计；未取得下一期公司确认，不是公告日期"
    return {"ticker": t, "date": day, "timing": timing, "confirmed": False, "status": "estimated", "source": source}


def build_earnings(ann: pd.DataFrame, mu: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """原文件 + 更新：十八只在 09-25 之后的行按 10-02 时点重定；同业行原样保留。返回 (表, 下一次财报汇总)。"""
    old = pd.read_csv(PREV_BASE / "earnings_dates.csv", parse_dates=["date"])
    pn = pd.read_csv(PREV_ARCH / "data" / "next_earnings.csv").set_index("ticker") if WEEKLY else None
    keep = old[~(old.ticker.isin(TARGETS) & (old.date > PREV_ASOF))].copy()
    new_rows, nxt, alt, alt_m, est_m = [], [], {}, {}, {}
    for t in TARGETS:
        o = old[(old.ticker == t) & (old.date > PREV_ASOF)].sort_values("date")
        yfc = yf_calendar_date(t)
        prior_row = o.iloc[0] if len(o) else None
        rolled = False
        if WEEKLY:
            actual = reported_releases(t)
            new_rows.extend(actual)
            passed = o[o.date <= ASOF]
            if not actual:
                # 未取得业绩原文时保留历史预测，但不把“日期已过”当作确认公布的证据。
                for _, stale in passed.iterrows():
                    row_past = stale.to_dict()
                    row_past.update(confirmed=False, status="estimated", source=str(stale.source) + "；原预计日已过，尚未取得实际业绩公告，不宣称已公布")
                    new_rows.append(row_past)
            o = o[o.date > ASOF]
            if o.empty:
                forecast = roll_earnings_estimate(t, old[old.ticker == t].sort_values("date"), actual, yfc)
                o = pd.DataFrame([forecast])
                rolled = True
                est_m[t] = forecast["source"]
        if t == "MU" and not WEEKLY:
            r0 = o[o.date == MU_REPORT_DATE].iloc[0]
            new_rows.append({"ticker": t, "date": r0.date, "timing": "AMC", "confirmed": True, "status": "reported",
                             "source": f"SEC 8-K 2.02 {mu['accession']}（accepted {mu['accepted_et'][:16]} ET）；EX-99.1（{mu['archive']}）："
                                       f"\"{mu['headline_quote'][:160]}\"；\"{mu['call_quote']}\"；cc14 原记录：{r0.source}"})
            # 下一次：财季末 + 去年同季"季末到公布"的天数。MU 用 52/53 周财年，本财年若为 53 周，
            # cc14 的"去年同季 + 364 天"会早一周，所以改用季末推算，364 天口径只作另一口径列出。
            me = mu_next_estimate(old, mu)
            o = pd.DataFrame([{"ticker": t, "date": me["date"], "timing": "AMC", "confirmed": False, "status": "estimated",
                               "source": me["source"]}])
            alt[t] = me["alt"]
            alt_m[t] = f"cc14 估计法 A（{EST_HOW['A']}；未计入 53 周财年）"
            est_m[t] = "季末推算（本财年末 + 13 周 + 去年同季季末到公布的天数）"
        a = ann[(ann.ticker == t) & ann.ok.astype(bool) & ann.before_asof_close.fillna(False).astype(bool)] if len(ann) else ann
        if len(a):
            a = a[pd.to_datetime(a.date) > ASOF] if len(a) else a
        cal = tsm_calendar() if t == "TSM" else None
        if not len(a) and cal is not None:
            prev = o.iloc[0] if len(o) else None
            row = {"ticker": t, "date": cal["date"], "timing": cal["timing"], "confirmed": True, "status": "scheduled",
                   "source": f"公司 IR 财务日历（{cal['url']}，{cal['retrieved_at_utc']} 取，存档 {cal['archive']}）：\"{cal['quote']}\"；"
                             f"{cal['quarter']} 法说会台北时间 {cal['tw'][:16]} = 美东 {cal['et'][:16]}，早于美股开盘；"
                             f"{PREV_LABEL} 记录：{prev.date.date() if prev is not None else '无'}（{prev.status if prev is not None else ''}）；yfinance 对照 {yfc}"}
        elif len(a):
            a = a.sort_values("pub_et").iloc[-1]
            row = {"ticker": t, "date": pd.Timestamp(a.date), "timing": a.timing, "confirmed": True, "status": "scheduled",
                   "source": f"公司公告（{a.wire} 新闻稿，电头 {a.dateline}，发布 {a.pub_et[:16]} ET；"
                             f"{'公司 IR 正文存档' if str(a.get('source_kind', '')) == '公司 IR 新闻稿正文' else 'Yahoo Finance 转载原文存档'} {a.archive}）："
                             f"\"{a.quote.strip()}\"；yfinance 对照 {yfc}"}
            prev = o.iloc[0] if len(o) else None
        elif WEEKLY and len(o) and bool(o.iloc[0].confirmed) and o.iloc[0].status == "scheduled":
            prev = o.iloc[0]                     # 上一期已由公司公告确认：原样沿用
            row = {k: prev[k] for k in ["ticker", "date", "timing", "confirmed", "status", "source"]}
        else:
            prev = o.iloc[0] if len(o) else None
            if prev is None:
                continue
            srcs = "、".join(ir_files(t)) or "无可用的公司 IR 存档"
            if WEEKLY and rolled:
                pass                            # 跨季已按最新线索滚动，不能再沿用上一季度的估计法与候选日
            elif WEEKLY:                        # 尚未跨季的估计沿用上一期，并清除已经过去的备选日
                q = pn.loc[t]
                est_m[t] = q.est_method
                if isinstance(q.alt_date, str) and q.alt_date and pd.Timestamp(q.alt_date) > ASOF and pd.Timestamp(q.alt_date) != prev.date:
                    alt[t], alt_m[t] = pd.Timestamp(q.alt_date), q.alt_method
            elif t in ADDED:          # cc14 同业行：原记录来自 yfinance 等，不是 cc14 的 A、B 法；另一估计用 A 法现场计算
                est_m[t] = "cc14 同业行原记录（未经存档的公司公告确认，原文见 source 列）"
                d_a, how_a = method_a(old, t)
                if d_a is not None and d_a != prev.date:
                    alt[t] = d_a
                    alt_m[t] = f"cc14 估计法 A（{EST_HOW['A']}；本任务按 cc14 函数现场计算：{how_a}）"
            elif t != "MU":
                est_m[t] = est_method_label(prev.source)
                m_alt = ALT_SRC_RE.search(str(prev.source))
                if m_alt and pd.Timestamp(m_alt.group(2)) != prev.date:
                    alt[t] = pd.Timestamp(m_alt.group(2))
                    alt_m[t] = f"cc14 估计法 {m_alt.group(1)}（{EST_HOW[m_alt.group(1)]}）"
            row = {"ticker": t, "date": prev.date, "timing": prev.timing, "confirmed": False, "status": "estimated",
                   "source": f"{str(prev.source).split('｜截至')[0]}｜截至 {ASOF.date()} 未见公司公告（核对：{srcs}；Yahoo/Nasdaq 新闻索引 raw/web/feeds/）；"
                             f"yfinance 对照（{yf_events_date()} 取）{yfc}"}
        if WEEKLY:
            prev = prior_row
        new_rows.append(row)
        nxt.append({"ticker": t, "next_date": str(row["date"].date()), "timing": row["timing"], "confirmed": row["confirmed"],
                    "status": row["status"],
                    "prev_cc14_date": (str(prev.date.date()) if prev is not None else "") if (WEEKLY or t != "MU") else str(r0.date.date()),
                    "prev_cc14_status": (prev.status if prev is not None else "") if (WEEKLY or t != "MU") else "scheduled，已于该日公布",
                    "date_changed": bool(prev is not None and (WEEKLY or t != "MU") and prev.date != row["date"]),
                    "est_method": est_m.get(t, "公司公告") if not row["confirmed"] else "公司公告",
                    "alt_date": str(alt[t].date()) if t in alt and not row["confirmed"] else "",
                    "alt_method": alt_m[t] if t in alt and not row["confirmed"] else "",
                    "expiries_between": ";".join(expiries_between(t, str(row["date"].date()), str(alt[t].date()), row["timing"]))
                    if t in alt and not row["confirmed"] else "",
                    "yf_calendar": yfc, "source": row["source"]})
    for t in TARGETS:          # 未来行里第一次之后的（若有）原样保留
        o = old[(old.ticker == t) & (old.date > PREV_ASOF)].sort_values("date")
        used = {r["date"] for r in new_rows if r["ticker"] == t}
        for _, r in o.iloc[1:].iterrows():
            if r.date > ASOF and r.date not in used:
                new_rows.append(r.to_dict())
    E = pd.concat([keep, pd.DataFrame(new_rows)], ignore_index=True)
    E = E.sort_values(["ticker", "date"]).reset_index(drop=True)
    E["date"] = E.date.dt.strftime("%Y-%m-%d")
    E[["ticker", "date", "timing", "source", "confirmed", "status"]].to_csv(BASE / "earnings_dates.csv", index=False)
    return E, pd.DataFrame(nxt)


# ================================================================== 构建：股息
ANN_LEAD_MAX_DAYS = 120        # 公告到公布超过约一季的不算"上一季的财报日公告"


def announce_lead(E: pd.DataFrame, nxt: pd.DataFrame) -> pd.DataFrame:
    """上一季的财报日公告提前几天（公司 IR 新闻稿列表）：标题符合 ANNOUNCE_RE、发布不晚于 10-02 收盘、其后
    ANN_LEAD_MAX_DAYS 天内有已公布（reported）财报的最近一条。按同样的提前天数，下一次公告约在 next_date − 提前天数；
    这只用来判断"截至 10-02 未见公告"是否合乎该公司自己的惯例，不改财报日本身。"""
    rep = E[E.status == "reported"].assign(d=lambda x: pd.to_datetime(x.date))
    out = []
    for r in nxt.itertuples():
        last = rep[(rep.ticker == r.ticker) & (rep.d <= ASOF)].d
        last = last.max() if len(last) else None        # "上一季" = earnings_dates.csv 中 ≤ 10-02 的最近一次已公布日
        cand = []
        items = ir_release_items(r.ticker)
        for it in items:
            pub = it["pub_et"].tz_localize(None)
            if not ANNOUNCE_RE.search(it["title"]) or it["pub_et"] > WIN_END_ET:
                continue
            after = rep[(rep.ticker == r.ticker) & (rep.d >= pub.normalize()) & (rep.d <= ASOF)].d
            if len(after) and (after.min() - pub.normalize()).days <= ANN_LEAD_MAX_DAYS:
                cand.append((pub, after.min(), it))
        rec = {"ticker": r.ticker, "prev_announce_date": "", "prev_announce_title": "", "prev_announce_archive": "",
               "prev_report_date": "", "prev_lead_days": np.nan, "implied_announce_date": "", "announce_due_by_asof": "",
               "last_reported_date": str(last.date()) if last is not None else "", "prev_announce_note": "",
               "ir_latest_item": str(max(it["pub_et"] for it in items).date()) if items else ""}
        best = max(cand, key=lambda x: x[0]) if cand else None
        if best is not None and best[1] != last:         # 最近一条公告对应的不是最近一次公布：不退回更早的季度
            rec["prev_announce_note"] = (f"未找到：IR 列表中最近一条财报日公告（{best[0].date()}）对应 {best[1].date()} 的公布，"
                                         f"不是最近一次公布 {last.date()}")
            best = None
        elif best is None:
            rec["prev_announce_note"] = "未找到：IR 列表中没有对应最近一次公布的财报日公告"
        if best is not None:
            pub, d, it = best
            lead = (d - pub.normalize()).days
            imp = pd.Timestamp(r.next_date) - pd.Timedelta(days=lead)
            rec.update(prev_announce_date=str(pub.date()), prev_announce_title=it["title"], prev_announce_archive=it["archive"],
                       prev_report_date=str(d.date()), prev_lead_days=lead, implied_announce_date=str(imp.date()),
                       announce_due_by_asof=bool(imp <= ASOF))
        out.append(rec)
    return nxt.merge(pd.DataFrame(out), on="ticker", how="left")


def yf_divs(yfd: Path, t: str) -> pd.Series:
    h = pd.read_csv(yfd / f"{t}.csv", parse_dates=["Date"]).set_index("Date")
    s = h["Dividends"].fillna(0.0)
    return s[s > 0]


TSM_BOARD_RE = re.compile(r"Approved the distribution of a NT\$([\d.]+) per share cash dividend for the (\w+) quarter of (\d{4}), and set "
                          r"([A-Za-z]+ \d{1,2}, \d{4}) as the record date for common stock shareholders[^.]*?, and the ex-dividend date for the "
                          r"common shares shall be ([A-Za-z]+ \d{1,2}, \d{4})\.")
DIV_LAG_SPREAD_MAX = 7     # 近 4 次"财报→除息"滞后的极差 ≤ 7 天，视为随财报宣告，按财报滞后估计（cc14 对 MU、WDC、HBM 的规则）


def tsm_board_dividends() -> list[dict]:
    """TSMC 董事会决议 6-K（SEC 存档）里的季度股息：新台币金额、普通股登记日与除息日。"""
    out = []
    for f in sorted((RAW / "sec" / "filings").glob("TSM_*_tsm-boardx*.htm")):
        b = f.read_bytes()
        m = TSM_BOARD_RE.search(html_text(b))
        if m:
            out.append({"nt": float(m.group(1)), "quarter": f"{m.group(2)} quarter of {m.group(3)}", "record": parse_date_str(m.group(4)),
                        "ex": parse_date_str(m.group(5)), "quote": m.group(0), "file": rel(f), "sha256": sha256_bytes(b)})
    return sorted(out, key=lambda x: x["ex"])


def added_next_dividends(d: pd.DataFrame, E: pd.DataFrame) -> tuple[list[dict], list[dict]]:
    """ADDED 四只：cc14 只有历史股息行，没有下一次除息。按 cc14 的规则补一行（TSM 用董事会 6-K 原文）。返回 (新行, 变化记录)。"""
    sess = pd.read_csv(BASE / "trading_calendar.csv", parse_dates=["date"])
    sess = pd.DatetimeIndex(sess[sess.is_session == 1].date).sort_values()
    rows, changes = [], []
    for t in ADDED:
        h = d[d.ticker == t].sort_values("ex_date")
        if not len(h) or (h.ex_date > ASOF).any():
            continue
        last = h.iloc[-1]
        if t == "TSM":
            bd = tsm_board_dividends()
            fut = [x for x in bd if x["ex"] > ASOF]
            if fut:
                x = fut[0]
                prior = [y for y in bd if y["ex"] <= ASOF]
                chk = [f"{y['quarter']} 普通股除息日 {y['ex'].date()}，ADR 除息日（yfinance）"
                       + ("相同" if (h.ex_date == y["ex"]).any() else "不同或缺") for y in prior]
                ref = next((y for y in reversed(prior) if (h.ex_date == y["ex"]).any()), None)
                usd_ref = float(h[h.ex_date == ref["ex"]].amount.iloc[0]) if ref else float(last.amount)
                amt = usd_ref * x["nt"] / ref["nt"] if ref else float(last.amount)
                rows.append({"ticker": t, "ex_date": x["ex"], "pay_date": pd.NaT, "amount": amt, "currency": "USD", "status": "declared",
                             "source": f"SEC 6-K 董事会决议（{x['file']}）：\"{x['quote']}\"；ADR 除息日取普通股除息日（核对：{'；'.join(chk) or '无前例'}）；"
                                       f"美元金额为估计 = 上次 ADR 股息 {usd_ref} × 新台币 {x['nt']} / {ref['nt'] if ref else '?'}（实际随汇率与 ADR 换算），"
                                       "ADR 支付日未公布"})
                changes.append({"ticker": t, "change": "新增 declared（董事会 6-K）", "old_ex_date": "", "new_ex_date": str(x["ex"].date()), "amount": amt})
                continue
        rep_d = E[(E.ticker == t) & (E.status == "reported")].date
        nxt_e = E[(E.ticker == t) & (E.status != "reported") & (E.date > ASOF)].date.sort_values()
        last4 = h.tail(4)
        lags = [int((x - rep_d[rep_d < x].max()).days) for x in last4.ex_date if (rep_d < x).any()]
        if len(nxt_e) and len(lags) == 4 and max(lags) - min(lags) <= DIV_LAG_SPREAD_MAX:
            lag = int(np.median(lags))
            est = nxt_e.iloc[0] + pd.Timedelta(days=lag)
            how = f"下一次财报 {nxt_e.iloc[0].date()} + 近 4 次'财报→除息'滞后中位数 {lag} 天（{lags}，极差 ≤ {DIV_LAG_SPREAD_MAX} 天）"
        else:
            ya = h[(h.ex_date - (last.ex_date - pd.Timedelta(days=273))).dt.days.abs() <= 20]
            if len(ya):
                est = ya.ex_date.iloc[-1] + pd.Timedelta(days=364)
                how = f"去年同季除息 {ya.ex_date.iloc[-1].date()} + 364 天（近 4 次'财报→除息'滞后 {lags}，极差 > {DIV_LAG_SPREAD_MAX} 天）"
            else:
                est = last.ex_date + pd.Timedelta(days=91)
                how = f"最近一次除息 {last.ex_date.date()} + 91 天"
        est = sess[sess.searchsorted(est, side="left")]
        amt = float(last.amount)
        rows.append({"ticker": t, "ex_date": est, "pay_date": pd.NaT, "amount": amt, "currency": "USD", "status": "estimated",
                     "source": f"cc14-sell 估计（cc14 规则）：{how}；金额 = 最近一次 {amt}（美元）；未见公司宣告"})
        changes.append({"ticker": t, "change": "新增 estimated", "old_ex_date": "", "new_ex_date": str(est.date()), "amount": amt})
    return rows, changes


def build_dividends(yfd: Path, mu: dict, E: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    d = pd.read_csv(PREV_BASE / "dividends.csv", parse_dates=["ex_date", "pay_date"])
    changes = []
    # MU：09-30 新闻稿宣告；除息日 = 登记日（T+1 结算，与 cc14 对 MRVL 的口径相同）。只在 10-02 那一期
    est = d[(d.ticker == "MU") & (d.ex_date > PREV_ASOF) & (d.status == "estimated")] if not WEEKLY else d.iloc[0:0]
    for i, r in est.iterrows():
        changes.append({"ticker": "MU", "change": "estimated→declared", "old_ex_date": str(r.ex_date.date()),
                        "new_ex_date": mu["div_record"], "amount": mu["div_amount"]})
    d = d.drop(est.index)
    d = d if WEEKLY else pd.concat([d, pd.DataFrame([{"ticker": "MU", "ex_date": pd.Timestamp(mu["div_record"]), "pay_date": pd.Timestamp(mu["div_pay"]),
                                     "amount": mu["div_amount"], "currency": "USD", "status": "declared",
                                     "source": f"SEC 8-K {mu['accession']} EX-99.1（{mu['archive']}）：\"{mu['div_quote']}\"；"
                                               f"除息日 = 登记日（T+1）；已宣告、尚未除息"}])], ignore_index=True)
    # 窗口内（09-26..10-02）除息的：按 yfinance 存档核对，改 paid；文件里没有的补行
    for t in OUT_TICKERS:
        yd = yf_divs(yfd, t)
        yd = yd[(yd.index > PREV_ASOF) & (yd.index <= ASOF)]
        for dt, amt in yd.items():
            hit = d[(d.ticker == t) & (d.ex_date == dt)]
            src = f"yfinance history(actions)（{rel(yfd / (t + '.csv'))}）"
            if len(hit):
                for i in hit.index:
                    if d.at[i, "status"] != "paid":
                        changes.append({"ticker": t, "change": f"{d.at[i, 'status']}→paid", "old_ex_date": str(dt.date()),
                                        "new_ex_date": str(dt.date()), "amount": float(amt)})
                        d.at[i, "status"] = "paid"
                        d.at[i, "source"] = f"{d.at[i, 'source']}｜已除息，核对 {src}：{amt}"
            else:
                d = pd.concat([d, pd.DataFrame([{"ticker": t, "ex_date": dt, "pay_date": pd.NaT, "amount": float(amt), "currency": "USD",
                                                 "status": "paid", "source": f"{src}；拆股调整后金额"}])], ignore_index=True)
                changes.append({"ticker": t, "change": "新增 paid", "old_ex_date": "", "new_ex_date": str(dt.date()), "amount": float(amt)})
    # ADDED 四只的下一次除息
    E2 = E.copy()
    E2["date"] = pd.to_datetime(E2.date)
    add_rows, add_ch = added_next_dividends(d, E2)
    if add_rows:
        d = pd.concat([d, pd.DataFrame(add_rows)], ignore_index=True)
    changes += add_ch
    # 窗口内本应除息、但 yfinance 没有的：只登记
    stale = d[(d.ex_date > PREV_ASOF) & (d.ex_date <= ASOF) & (d.status != "paid")]
    for _, r in stale.iterrows():
        changes.append({"ticker": r.ticker, "change": "窗口内应除息但未见（保留原状态）", "old_ex_date": str(r.ex_date.date()),
                        "new_ex_date": "", "amount": float(r.amount)})
    d = d.sort_values(["ticker", "ex_date"]).reset_index(drop=True)
    out = d.copy()
    out["ex_date"] = out.ex_date.dt.strftime("%Y-%m-%d")
    out["pay_date"] = out.pay_date.dt.strftime("%Y-%m-%d")
    out.to_csv(BASE / "dividends.csv", index=False)
    return d, changes


# ================================================================== 构建：持仓
def tier(bp: float, shares: float) -> str:          # 同 src/cc14/data/build_positions.tier
    if shares <= 0:
        return "none"
    return "A" if bp >= 100 else ("B" if bp >= 10 else "C")


F13 = ROOT / "data" / "himension_13f_2026Q2_full.csv"
# ADDED 四只的 13F 行（同 src/cc14/data/build_positions.py：按发行人名称精确匹配，只取 SH、非期权行）
ISSUER_ADDED = {"TSM": "TAIWAN SEMICONDUCTOR MANUFAC", "NVDA": "NVIDIA CORPORATION", "GOOGL": "ALPHABET INC", "CRWV": "COREWEAVE INC"}


def added_positions() -> pd.DataFrame:
    f = pd.read_csv(F13)
    sh = f[(f.type == "SH") & f.putcall.isna()]
    rows = []
    for t in ADDED:
        hit = sh[sh.issuer == ISSUER_ADDED[t]]
        if len(hit) != 1:
            raise ValueError(f"{t}: 13F 里 {ISSUER_ADDED[t]} 的 SH 行不是唯一一行（{len(hit)}）")
        rows.append({"ticker": t, "issuer_13f": ISSUER_ADDED[t], "shares_13f": int(hit.shares.iloc[0]),
                     "value_13f_usd": float(hit.value.iloc[0]), "S_asof": np.nan, "tier_prelim": "无（09-25 未列入）",
                     "cls_13f": str(hit.cls.iloc[0])})
    return pd.DataFrame(rows)


def build_positions(px: pd.DataFrame) -> pd.DataFrame:
    """十四只取 data/cc14/positions.csv 的 13F 股数；ADDED 四只从 13F 原表取（cc14 没有为它们建持仓行）。"""
    p = pd.read_csv(PREV_BASE / "positions.csv")
    if not WEEKLY:
        p = pd.concat([p, added_positions()], ignore_index=True)
    last = px[px.date == ASOF].set_index("ticker").close_raw
    prev = px[px.date == PREV_ASOF].set_index("ticker").close_raw
    p["S_prev"] = p.S_asof.where(p.S_asof.notna(), p.ticker.map(prev))
    p["tier_prev"] = p.tier_prelim
    p["S_asof"] = p.ticker.map(last).astype(float)
    p["value_asof_usd"] = (p.shares_13f * p.S_asof).round(2)
    p["bp_13f_total"] = (p.value_asof_usd / C.FUND_13F_TOTAL * 10000).round(4)
    p["contracts_20pct"] = p.shares_13f * 20 // 10000
    p["contracts_30pct"] = p.shares_13f * 30 // 10000
    p["tier_prelim"] = [tier(b, s) for b, s in zip(p.bp_13f_total, p.shares_13f)]
    cols = ["ticker", "issuer_13f", "shares_13f", "value_13f_usd", "S_asof", "value_asof_usd", "bp_13f_total",
            "contracts_20pct", "contracts_30pct", "tier_prelim"]
    p["S_asof"] = p.S_asof.round(6)
    p[cols].to_csv(BASE / "positions.csv", index=False)
    return p


# ================================================================== 构建：期权链质检与 IV30
def fetch_log(d: Path) -> dict:
    p = d / "_fetch_log.json"
    out = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"tickers": {}}
    alternate = d / "_yahoo_fetch_log.json"
    if alternate.exists():
        alt = json.loads(alternate.read_text(encoding="utf-8"))
        # 仅成功的备用快照替代本期失败记录；原始失败清单仍保留，来源不冒充 Cboe。
        for ticker, record in alt["tickers"].items():
            if record.get("status") == "ok":
                out["tickers"][ticker] = {**record, "source": alt["source"]}
    return out


def chain_qc(px: pd.DataFrame) -> pd.DataFrame:
    from cc14.rich.signals import is_monthly
    log = fetch_log(CHAIN_DIR)
    last = px[px.date == ASOF].set_index("ticker").close_raw
    rows = []
    for t in TARGETS:
        c = pd.read_parquet(CHAIN_DIR / f"{t}.parquet")
        c["expiry"] = pd.to_datetime(c.expiry)
        lg = log["tickers"].get(t, {})
        uf = lg.get("underlying_fields", {})
        u = c.underlying_price.dropna().unique()
        S = float(last[t])
        calls = c[c.option_type.astype(str).str.upper().str.startswith("C")].copy()
        calls["dte"] = (calls.expiry - ASOF).dt.days
        cand = calls[(calls.strike >= S) & calls.dte.between(*QC_DTE)]
        bp = cand[cand.bid > 0]
        mid = 0.5 * (bp.bid + bp.ask)
        exps = sorted(cand.expiry.unique())
        core = bp[bp.dte.between(*QC_CORE["dte"]) & bp.delta.between(*QC_CORE["delta"])]
        win_c = calls[calls.dte.between(*QC_CORE["dte"]) & (calls.bid > 0)]
        cmid = 0.5 * (core.bid + core.ask)
        rows.append({
            "ticker": t, "file": rel(CHAIN_DIR / f"{t}.parquet"), "sha256": sha256(CHAIN_DIR / f"{t}.parquet"),
            "status": lg.get("status", ""), "rows": int(len(c)), "calls": int(len(calls)), "puts": int(len(c) - len(calls)),
            "n_expiries": int(c.expiry.nunique()), "expiry_min": str(c.expiry.min().date()), "expiry_max": str(c.expiry.max().date()),
            "n_rows_expiry_le_asof": int((c.expiry <= ASOF).sum()),
            "quote_time_min": str(c.quote_time.min()), "quote_time_max": str(c.quote_time.max()),
            "n_underlying_values": int(len(u)), "underlying_price": float(u[0]) if len(u) else np.nan,
            "close_raw_asof": S, "S_diff": float(u[0] - S) if len(u) else np.nan,
            "S_match": bool(len(u) == 1 and abs(u[0] - S) <= CHAIN_S_TOL),
            "quote_source": ";".join(sorted(c.source.dropna().astype(str).unique())),
            "snapshot_time_max": str(c.snapshot_time.max()) if "snapshot_time" in c else "",
            "bbo_timestamp_available": bool(c.option_bbo_timestamp_available.all()) if "option_bbo_timestamp_available" in c else True,
            "cboe_close": uf.get("close", np.nan) if c.source.eq("cboe").all() else np.nan,
            "cboe_current_price": uf.get("current_price", np.nan) if c.source.eq("cboe").all() else np.nan,
            "cboe_last_trade_time": uf.get("last_trade_time", "") if c.source.eq("cboe").all() else "",
            "cboe_iv30": uf.get("iv30", np.nan) if c.source.eq("cboe").all() else np.nan,
            "roots_seen": json.dumps(lg.get("roots_seen", {})),
            "cand_calls_otm_dte7_110": int(len(cand)), "cand_bid_pos": int(len(bp)),
            "cand_zero_bid": int((cand.bid <= 0).sum()), "cand_crossed": int((cand.ask < cand.bid).sum()),
            "cand_locked": int(((cand.ask == cand.bid) & (cand.bid > 0)).sum()),
            "cand_iv0_bidpos": int(((bp.implied_volatility <= 0) | bp.implied_volatility.isna()).sum()),
            "cand_spread_pct_median": float(((bp.ask - bp.bid) / mid).median()) if len(bp) else np.nan,
            "cand_oi_sum": float(cand.open_interest.fillna(0).sum()),
            "core_n": int(len(core)), "core_spread_pct_median": float(((core.ask - core.bid) / cmid).median()) if len(core) else np.nan,
            "core_oi_median": float(core.open_interest.fillna(0).median()) if len(core) else np.nan,
            "dte25_70_max_K_over_S": float(win_c.strike.max() / S) if len(win_c) else np.nan,
            "dte25_70_min_delta": float(win_c.delta.min()) if len(win_c) else np.nan,
            "cand_n_expiries": int(len(exps)), "cand_n_monthly_expiries": int(sum(is_monthly(e) for e in exps)),
            "cand_monthly_expiries": ";".join(str(pd.Timestamp(e).date()) for e in exps if is_monthly(e)),
        })
    return pd.DataFrame(rows)


def iv30_both() -> pd.DataFrame:
    """上一期（原文件或上一期刷新目录、上一期的链）与本期各算一次 vol.chain_iv30（同一函数、同一口径）。
    上一期为 09-25 时：ADDED 四只的链取 data/options/chains/<T>_2026-09-27.parquet，十四只与 sigma_current.csv 核对；
    上一期为周度刷新时：与上一期发布的 iv30_compare.csv（存档）核对，验证上一期的数能用本代码复现。"""
    from cc14.model import vol
    def one(t, date):
        # 缺报价隔离必须对前后两期对称；上一期清空过的链不能进入空期限结构计算。
        if "quote_asof" in C.load_chain(t).columns:
            return dict(iv30_raw=np.nan, iv30_ex=np.nan, sigma_E=np.nan, event_d=pd.NaT,
                        iv_case="missing_current_quote", iv_note="缺对应期有效报价；未计算隐含波动率",
                        chain=rel(C.CHAIN_PATHS[t]), S_dev=np.nan, n_fwd_fallback=0, r=C.rate(date))
        return vol.chain_iv30(t, date)
    with SD.use_prev():
        prev = {t: one(t, PREV_ASOF) for t in TARGETS}
    with SD.use_refresh():
        cur = {t: one(t, ASOF) for t in TARGETS}
    if WEEKLY:
        pub = pd.read_csv(PREV_ARCH / "data" / "iv30_compare.csv").set_index("ticker").reindex(TARGETS)
        ref_raw, ref_ex = pub[f"iv30_raw_{P}"], pub[f"iv30_ex_{P}"]
    else:
        sc = pd.read_csv(C.RESEARCH / "vol" / "sigma_current.csv").set_index("ticker").reindex(TARGETS)
        ref_raw, ref_ex = sc["iv30_raw"], sc["iv30_ex"]
    log0 = fetch_log(CHAIN_DIR_PREV)["tickers"]
    log1 = fetch_log(CHAIN_DIR)["tickers"]
    rows = []
    for t in TARGETS:
        a, b = prev[t], cur[t]
        rows.append({"ticker": t,
                     f"iv30_raw_{P}": a["iv30_raw"], f"iv30_ex_{P}": a["iv30_ex"], f"sigma_E_{P}": a["sigma_E"],
                     f"event_d_{P}": str(pd.Timestamp(a["event_d"]).date()) if pd.notna(a["event_d"]) else "",
                     f"iv_case_{P}": a["iv_case"],
                     f"iv30_raw_{A}": b["iv30_raw"], f"iv30_ex_{A}": b["iv30_ex"], f"sigma_E_{A}": b["sigma_E"],
                     f"event_d_{A}": str(pd.Timestamp(b["event_d"]).date()) if pd.notna(b["event_d"]) else "",
                     f"chain_{P}": a["chain"], f"S_dev_{P}": a["S_dev"],
                     f"iv_case_{A}": b["iv_case"], f"iv_note_{A}": b["iv_note"], f"S_dev_{A}": b["S_dev"],
                     f"n_fwd_fallback_{A}": b["n_fwd_fallback"], f"r_{A}": b["r"],
                     "check_ref_iv30_raw": float(ref_raw[t]), "check_ref_iv30_ex": float(ref_ex[t]),
                     f"cboe_iv30_{P}": (log0.get(t, {}).get("underlying_fields", {}).get("iv30", np.nan) or np.nan) / 100.0,
                     f"cboe_iv30_{A}": (log1.get(t, {}).get("underlying_fields", {}).get("iv30", np.nan) or np.nan) / 100.0})
    df = pd.DataFrame(rows)
    df["d_iv30_raw_pts"] = 100 * (df[f"iv30_raw_{A}"] - df[f"iv30_raw_{P}"])
    df["d_iv30_ex_pts"] = 100 * (df[f"iv30_ex_{A}"] - df[f"iv30_ex_{P}"])
    chk = ((df[f"iv30_raw_{P}"] - df.check_ref_iv30_raw).abs() < 1e-9) & \
          (((df[f"iv30_ex_{P}"] - df.check_ref_iv30_ex).abs() < 1e-9) |
           (df[f"iv30_ex_{P}"].isna() & df.check_ref_iv30_ex.isna()))
    has_ref = df.check_ref_iv30_raw.notna()          # sigma_current.csv 只有十四只；上一期发布表有十八只
    df["check_prev_matches_ref"] = pd.Series([bool(c) if h else None for c, h in zip(chk, has_ref)], dtype=object)
    df["check_ref"] = rel(PREV_ARCH / "data" / "iv30_compare.csv") if WEEKLY else "research/cc14/vol/sigma_current.csv"
    return df


# ================================================================== 构建：09-25 以来的事件
# 涨跌原因：只写来源原文支持的事实；每条来源给出原文摘录的正则（摘录必须能在存档里找到，否则报错）。
# 查不到原因的写"未找到"，不推测。
CAUSES = {
    ("WDC", "2026-10-02"): {
        "cause_zh": "日经报道东芝计划大幅扩充硬盘产能以满足 AI 数据中心需求，同业希捷同日下跌；公司在窗口内 8-K {n_8k} 份，新闻稿 {n_pr} 条{pr_list}",
        "sources": [("articles/WDC_finance-yahoo-com-markets-stocks-articles-seagate-western-digital-shares-fall-121819634-html.html",
                     r"Investing\.com -- Seagate Technology.*?AI data centers\."),
                    ("articles/WDC_finance-yahoo-com-markets-article-seagate-western-digital-stocks-sink-as-rival-toshibas-expansion-plans-hit-storage-high.html",
                     r"What.s behind the move: Toshiba plans.*?Nikkei reported \.")]},
    ("MXL", "2026-10-02"): {
        "cause_zh": "未找到公司层面的直接原因：窗口内 8-K {n_8k} 份，公司新闻稿 {n_pr} 条{pr_list}；"
                    "可见的报道只说投资者在三季报前布局",
        "sources": [("articles/MXL_finance-yahoo-com-markets-stocks-articles-maxlinear-mxl-soars-15-ahead-053125899-html.html",
                     r"Maxlinear Inc\. \(NASDAQ:MXL\) climbed.*?third quarter of the year\."),
                    ("articles/MXL_www-fool-com-investing-2026-10-02-why-maxlinear-stock-gained-50-7-last-month.html",
                     r"Three things drove last month.s surge\..*?rebound from summer lows around \$\d+\.")]},
    ("CBRS", "2026-09-30"): {
        "cause_zh": "当日 6:00 a.m. ET 为招股书分批解禁表第 {row}/{n} 行，至多约 {shares} 百万股可售；此前各行已在 {prior} 解禁，"
                    "合计至多约 {prior_cum} 百万股（见 4.3 的分批表）；同日有报道称 OpenAI 的高速档位用英伟达硬件，公司未回应；收盘跌破 IPO 价。"
                    "247wallst 的报道写\"The post-IPO lockup ended\"，与招股书不符：09-30 只是分批解禁中的一批，剩余锁定股要到"
                    "三季报后第 2 个交易日或招股书日期后 180 天（取较早者）才解禁",
        "sources": [("articles/CBRS_finance-yahoo-com-technology-ai-articles-cerebras-stock-slides-nvidia-reportedly-142404033-html.html",
                     r"Shares of Cerebras Systems tumbled.*?Ultrafast\."),
                    ("articles/CBRS_finance-yahoo-com-technology-ai-articles-cerebras-stock-slides-nvidia-reportedly-142404033-html.html",
                     r"Cerebras has yet to issue a public statement[^.]*\."),
                    ("articles/CBRS_247wallst-com-investing-2026-10-01-cerebras-slipped-below-its-ipo-price-just-as-insiders-filed-to-sell.html",
                     r"CBRS fell below its \$\d+ IPO price.*?in stock\."),
                    ("articles/CBRS_247wallst-com-investing-2026-10-01-cerebras-slipped-below-its-ipo-price-just-as-insiders-filed-to-sell.html",
                     r"Three separate events landed on September 30, 2026\. The post-IPO lockup ended[^.]*\.")]},
    ("CBRS", "2026-10-01"): {"cause_zh": "未找到当日的直接原因", "sources": []},
    ("CBRS", "2026-10-02"): {
        "cause_zh": "未找到当日下跌的直接原因；同日 Freedom Capital 把评级上调为买入",
        "sources": [("articles/CBRS_247wallst-com-investing-2026-10-02-here-are-fridays-top-wall-street-analyst-research-calls-abbott-laboratories-airbnb-ce.html",
                     r"Cerebras Systems \( NASDAQ: CBRS \) was upgraded.*?shares\.")]},
    ("CBRS", "2026-09-28"): {"cause_zh": "未找到当日的直接原因", "sources": []},
    ("CBRS", "2026-09-29"): {"cause_zh": "未找到当日的直接原因", "sources": []},
    ("BE", "2026-09-29"): {
        "cause_zh": "Jefferies 上调目标价（维持持有评级）",
        "sources": [("articles/BE_finance-yahoo-com-markets-stocks-articles-jefferies-just-raised-bloom-energy-123026496-html.html",
                     r"Bloom Energy \( BE \) climbed nearly \d+% Tuesday after Jefferies.*?Hold rating\.")]},
    ("BE", "2026-09-28"): {"cause_zh": "未找到当日的直接原因（不在规格点名的范围，只查了新闻索引）", "sources": []},
    ("FORM", "2026-09-30"): {
        "cause_zh": "德意志银行给出买入评级",
        "sources": [("articles/FORM_finance-yahoo-com-m-2194b39d-9079-3c7f-ba2e-9cc8df4ffd60-nvidia-supplier-formfactor-E2-80-99s-html.html",
                     r"Nvidia Supplier FormFactor.s Stock Surges After Deutsche Bank Says It.s a Buy")]},
    ("LITE", "cum"): {
        "cause_zh": "当日有卖方看多报告带动光模块股上涨",
        "sources": [("articles/LITE_finance-yahoo-com-markets-stocks-article-coherent-lumentum-and-ciena-stocks-surge-on-bullish-wall-street-call-182906439.html",
                     r"Coherent, Lumentum, and Ciena stocks surge on bullish Wall Street call")]},
    ("FORM", "cum"): {"cause_zh": "见该日的单日行", "sources": []},
    ("CBRS", "cum"): {"cause_zh": "见逐日各行：分批解禁中的一批、内部人 144、客户集中度相关报道、跌破 IPO 价", "sources": []},
}
# 新闻稿以外的报道与公司公告不一致的（只登记，以公司公告为准）
CONFLICTS = [("MXL", "articles/MXL_www-fool-com-investing-2026-10-02-why-maxlinear-stock-gained-50-7-last-month.html",
              r"MaxLinear.s Q3 report on Oct\. \d+")]


def _src(relname: str, pattern: str) -> dict:
    p = archived(relname)
    if not p.exists():
        raise FileNotFoundError(f"来源存档不存在：{relname}")
    b = p.read_bytes()
    q = excerpt(html_text(b), pattern)
    if not q:
        raise ValueError(f"来源存档里找不到摘录：{relname} / {pattern}")
    man = web_manifest()["files"].get(relname, {})
    return {"archive": rel(p), "sha256": sha256_bytes(b), "url": man.get("url", ""), "quote": q}


def _f144(t: str, acc: str) -> dict:
    p = RAW / "sec" / sec_doc_name(t, acc, "primary_doc.xml")
    x = p.read_text(encoding="utf-8")
    g = lambda tag: (re.search(rf"<{tag}>(.*?)</{tag}>", x, re.S) or [None, ""])[1]  # noqa: E731
    return {"accession": acc, "file": rel(p), "sha256": sha256(p), "person": g("nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold"),
            "units": float(g("noOfUnitsSold") or 0), "value": float(g("aggregateMarketValue") or 0), "sale_date": g("approxSaleDate"),
            "relationship": g("relationshipToIssuer"), "outstanding": float(g("noOfUnitsOutstanding") or 0)}


def insider_counts() -> pd.DataFrame:
    """十八只在事件窗口内（与窗口后）受理的 Form 144 与 Form 4 份数（受理时间取 EDGAR 头文件）。"""
    rows = []
    for t in TARGETS:
        d = sec_accept(sec_subs(t))
        for part in ("in", "after"):
            x = d[d.part == part]
            rows.append({"ticker": t, "part": part, "n_144": int((x.form == "144").sum()), "n_form4": int((x.form == "4").sum())})
    return pd.DataFrame(rows)


def cbrs_insider() -> dict:
    d = sec_accept(sec_subs("CBRS"))
    r, aft = d[d.part == "in"], d[d.part == "after"]
    f144 = []
    for x in r[r.form == "144"].sort_values("accepted_et").itertuples():
        f144.append({**_f144("CBRS", x.accessionNumber), "accepted_et": str(x.accepted_et), "header_file": x.header_file})
    return {"n_form4": int((r.form == "4").sum()), "n_144": int((r.form == "144").sum()), "n_144_parsed": len(f144),
            "units_144": float(sum(f["units"] for f in f144)), "value_144": float(sum(f["value"] for f in f144)),
            "outstanding_144": max([f["outstanding"] for f in f144] or [np.nan]), "filings_144": f144,
            "form4": [{"accession": x.accessionNumber, "accepted_et": str(x.accepted_et)} for x in r[r.form == "4"].sort_values("accepted_et").itertuples()],
            "after_close": [{"form": x.form, "accession": x.accessionNumber, "accepted_et": str(x.accepted_et)} for x in aft.itertuples()],
            "submissions_file": rel(next((RAW / "sec" / "submissions").glob("CBRS_CIK*.json")))}


CBRS_424B4 = ROOT / "data" / "cc14" / "raw" / "web" / "sec" / "CBRS_424B4_2026-05-14_cerebras-424b4.htm"
CBRS_424B4_URL = "https://www.sec.gov/Archives/edgar/data/2021728/000162828026035214/cerebras-424b4.htm"


def lockup_schedule(px: pd.DataFrame) -> pd.DataFrame:
    """CBRS 招股书（424B4，cc14 事实层存档）"Earliest Date Available for Sale"表逐行解析。
    相对日期按数据换算：首个交易日 = 价格文件里 CBRS 的第一行；第二交易日条件 = 首日收盘 > 133% × IPO 价；
    "某季财报公布后第 2 个交易日" = earnings_dates.csv 里该季之后第一次 reported 日之后的第 2 个交易日。"""
    b = CBRS_424B4.read_bytes()
    t = html_text(b)
    i0 = t.index("Earliest Date Available for Sale in the Public Market")
    t = t[i0: t.index("As used herein", i0)]
    t = re.sub(r"\s*\d+ Table o ?f Contents Earliest Date Available for Sale in the Public Market Number of Shares of Class A Common Stock\s*", " ", t)
    t = re.sub(r"^Earliest Date Available for Sale in the Public Market Number of Shares of Class A Common Stock\s*", "", t)
    chunks = [c.strip() for c in re.split(r"(?=(?<!\(i\) )6:00 a\.m\. Eastern Time on |The earlier of \(i\))", t) if c.strip()]
    ipo = float(re.search(r"initial public offering price per share of our Class A common stock is \$([\d.]+)", html_text(b)).group(1))
    cb = px[px.ticker == "CBRS"].sort_values("date")
    first_day, first_close = cb.date.iloc[0], float(cb.close_raw.iloc[0])
    trig = first_close > 1.33 * ipo
    cal = pd.read_csv(BASE / "trading_calendar.csv", parse_dates=["date"])
    sess = cal[cal.is_session == 1].date.reset_index(drop=True)
    E = pd.read_csv(BASE / "earnings_dates.csv", parse_dates=["date"])
    rep_dates = E[(E.ticker == "CBRS") & (E.status == "reported") & (E.date <= ASOF)].date.sort_values()
    cover = re.search(r"Prospectus dated\s+(.{0,40}?\d{4})", html_text(b))
    prospectus_date = parse_date_str(cover.group(1)) if cover else pd.NaT

    def nth_session_after(d, n):
        return sess[sess > d].iloc[n - 1]
    rows = []
    for k, c in enumerate(chunks, 1):
        m = re.search(r"\. (An aggregate|If the Second|All remaining)", c)
        when, what = (c[: m.start() + 1], c[m.start() + 2:]) if m else (c, "")
        dm = DATE_RE.search(when)
        q = re.search(r"quarter (?:ended|ending) ([A-Za-z]+ \d{1,2}, \d{4})", when)
        cond = ""
        if "earlier of" in when:
            date, basis = pd.NaT, "Q3 财报公布后第 2 个交易日与招股书封面日期后 180 天取较早者；缺原文日期时不沿用旧估计"
            actual = rep_dates[rep_dates > parse_date_str(q.group(1))] if q else pd.Series(dtype="datetime64[ns]")
            if pd.notna(prospectus_date) and len(actual):
                release_day = actual.iloc[0]
                earnings_day = nth_session_after(release_day, 2)
                cap_day = prospectus_date + pd.Timedelta(days=180)
                date = min(earnings_day, cap_day)
                basis = (f"封面 {cover.group(0)} 后 180 天为 {cap_day.date()}；Q3 实际公布 {release_day.date()} "
                         f"后第 2 个交易日为 {earnings_day.date()}；按条款取较早的 {date.date()}（不代表实际卖出）")
        elif dm and not q:
            date, basis = parse_date_str(dm.group(0)), "招股书写明日期"
        elif "first trading day following the effectiveness" in when:
            date, basis = first_day, "首个交易日（价格文件 CBRS 第一行）"
        elif "second trading day following the effectiveness" in when:
            date, basis = cb.date.iloc[1], "第二个交易日"
            cond = f"条件：首日收盘 {first_close:.2f} > 133% × IPO 价 {ipo:.2f} = {1.33 * ipo:.2f}，{'满足' if trig else '未满足'}"
        elif q:
            qe = parse_date_str(q.group(1))
            rd = rep_dates[rep_dates > qe].iloc[0]
            date, basis = nth_session_after(rd, 2), f"该季财报公布日 {rd.date()}（earnings_dates.csv）之后第 2 个交易日"
        else:
            date, basis = pd.NaT, "未能解析"
        nums = [float(x) for x in re.findall(r"([\d.]+) million shares", what)]
        if "If the Second Trading Day Release Trigger was satisfied" in what:
            mm = nums[0] if trig else nums[1]
            cond = f"第二交易日条件{'满足' if trig else '未满足'}，取 {mm} 百万股"
        else:
            mm = nums[0] if nums else np.nan
        if "second trading day following the effectiveness" in when and not trig:
            mm = 0.0
        rows.append({"row": k, "date": date, "shares_m": mm, "basis": basis, "condition": cond,
                     "quote": (when + " " + what).strip()[:420]})
    df = pd.DataFrame(rows)
    df["cum_shares_m"] = df.shares_m.cumsum().round(3)
    df["occurred_by_asof"] = df.date.notna() & (df.date <= ASOF)
    df["status"] = np.where(df.date.isna(), "日期待核验", np.where(df.occurred_by_asof, "条款已届满", "未到"))
    df["archive"], df["sha256"], df["url"], df["ipo_price"] = rel(CBRS_424B4), sha256_bytes(b), CBRS_424B4_URL, ipo
    return df


def lockups() -> pd.DataFrame:
    """CBRS 解禁日程（09-25 时点的 cc14 事件日历里登记的几行）：日期取 data/cc14/event_calendar.csv，原文摘录取
    research/cc14/facts/event_risks.csv（424B4 存档）。完整分批表见 lockup_schedule。"""
    ev = pd.read_csv(PREV_BASE / "event_calendar.csv", parse_dates=["date"])
    lk = ev[(ev.ticker == "CBRS") & (ev.type == "lockup_release")].copy().reset_index(drop=True)
    lk["note"] = lk.note.astype(str).str.split("｜已于该日发生").str[0]
    fr = pd.read_csv(C.RESEARCH / "facts" / "event_risks.csv")
    fr = fr[(fr.ticker == "CBRS") & (fr.category == "lockup")]
    q, url, arc, sh = [], [], [], []
    for _, r in lk.iterrows():
        ds = r.date.strftime("%Y-%m-%d")
        hit = fr[fr.key_date.astype(str).str.contains(ds)]
        if len(hit):
            h = hit.iloc[0]
            mname = r.date.strftime("%B") + " " + str(r.date.day) + ", " + str(r.date.year)
            parts = [x.strip() for x in str(h.quote).split("…")]
            q.append(next((x for x in parts if mname in x), parts[0])[:300])
            url.append(str(h.source_url).split(";")[0]); arc.append(str(h.archived_file).split(";")[0])
            sh.append(str(h.archived_sha256).split(";")[0])
        else:
            q.append(""); url.append(""); arc.append(str(r.source)); sh.append("")
    lk["quote"], lk["url"], lk["archive"], lk["sha256"] = q, url, arc, sh
    lk["occurred_by_asof"] = lk.date <= ASOF
    return lk


def sec_notable(part: str = "in") -> list[dict]:
    """事件窗口内（part="in"）或 10-02 收盘后（part="after"）受理的 8-K、6-K、S-4/A 等（非 4、144）。"""
    out = []
    for t in TARGETS:
        r = sec_window(sec_subs(t), None, part)
        r = r[r.form.isin(SEC_FORMS_DOCS)]
        for _, x in r.iterrows():
            acc = x.accessionNumber.replace("-", "")
            docs = sorted((RAW / "sec" / "filings").glob(f"{t}_{acc}_*.htm"))
            docs = [d for d in docs if not d.name.endswith("index-headers.html")]
            ex = [d for d in docs if re.search(r"(?i)ex(hibit)?-?99|dex99", d.name)] or docs
            q, quote_path = "", None
            main = [d for d in docs if d.name.endswith("_" + str(x.primaryDocument).split("/")[-1])]
            if x.form.startswith("8-K") and main:
                q = excerpt(html_text(main[0].read_bytes()), r"Item [1-8]\.\d\d [A-Z][A-Za-z ,]{0,80}?\. .*?\d{4}.*?\.(?= [A-Z]|$)", 600)
                if q:
                    quote_path = main[0]
            if ex and not q:
                quote_path = ex[0]
                tx = html_text(quote_path.read_bytes())
                if x.form.startswith("S-4"):
                    q = excerpt(tx, r"The board of directors of .{0,300}? have approved an Agreement and Plan of Merger.{0,400}?(?=\(the .First Merger.\))", 700)
                else:
                    m = re.search(r"News Release\s+(.{20,240})", tx) or re.search(r"Exhibit 99\.1\s+(.{20,240})", tx)
                    q = re.split(r"\s+(?:·|•|TORONTO|Toronto, Ontario)", m.group(1))[0] if m else tx[:200]
            out.append({"ticker": t, "date": str(x.accepted_et.date()), "accepted_et": str(x.accepted_et), "form": x.form,
                        "items": x["items"], "accession": x.accessionNumber,
                        "archive": rel(quote_path) if quote_path else "", "sha256": sha256(quote_path) if quote_path else "",
                        "quote": redact_public_contacts(q.strip())})
    return out


def build_events(px: pd.DataFrame, ann: pd.DataFrame, mu: dict, ivs: pd.DataFrame, div_changes: list,
                 rel_df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    rows = []
    w = px[px.ticker.isin(TARGETS)].pivot(index="date", columns="ticker", values="close_raw").sort_index()
    ses = w.index
    if WEEKLY:
        return build_events_week(px, ann, ivs, div_changes, rel_df, rows, w, ses)
    # MU 财报：§5 两日窗 J = ln(C_{d1}/C_{d_prev})
    d = MU_REPORT_DATE
    i = ses.get_loc(d)
    d_prev, d1 = ses[i - 1], ses[i + 1]
    J = float(np.log(w.loc[d1, "MU"] / w.loc[d_prev, "MU"]))
    r1 = float(w.loc[d1, "MU"] / w.loc[d, "MU"] - 1)
    sE = float(ivs.set_index("ticker").loc["MU", "sigma_E_0925"])
    base = {"source_kind": "SEC", "url": mu["url"], "archive": mu["archive"], "sha256": mu["sha256"]}
    rows += [
        {"ticker": "MU", "date": str(d.date()), "type": "earnings_reported", "value": np.nan, "unit": "",
         "summary_zh": f"FQ4 2026 业绩公布，时段 AMC（8-K 受理 {mu['accepted_et'][:16]} ET）", "quote": mu["headline_quote"], **base},
        {"ticker": "MU", "date": str(d1.date()), "type": "earnings_jump_J_2d", "value": J, "unit": "ln",
         "summary_zh": f"§5 两日窗 J = ln(C[{d1.date()}] / C[{d_prev.date()}])", "quote": "", **base},
        {"ticker": "MU", "date": str(d1.date()), "type": "earnings_reaction_1d", "value": r1, "unit": "ret",
         "summary_zh": f"公布后首个交易日收益 C[{d1.date()}] / C[{d.date()}] − 1", "quote": "", **base},
        {"ticker": "MU", "date": "2026-09-25", "type": "earnings_implied_sigma_E_0925", "value": sE, "unit": "ln_sd",
         "summary_zh": "09-25 链经 vol.chain_iv30 分解出的财报事件隐含 σ_E（作对照）", "quote": "", **base},
        {"ticker": "MU", "date": str(MU_REPORT_DATE.date()), "type": "dividend_declared", "value": mu["div_amount"], "unit": "USD",
         "summary_zh": f"宣告季度股息：登记日 {mu['div_record']}（即除息日），支付日 {mu['div_pay']}", "quote": mu["div_quote"], **base},
    ]
    for _, a in ann[ann.ok].iterrows() if len(ann) else []:
        rows.append({"ticker": a.ticker, "date": a.dateline, "type": "earnings_date_announced", "value": np.nan, "unit": "",
                     "summary_zh": f"公司公告下一次财报日 {a.date}，时段 {a.timing}（{a.wire}）", "quote": a.quote.strip(),
                     "source_kind": "公司新闻稿（Yahoo Finance 转载原文）", "url": a.url, "archive": a.archive, "sha256": a.sha256})
    for t, path, pat in CONFLICTS:
        s = _src(path.replace("articles/", "articles/"), pat)
        rows.append({"ticker": t, "date": "2026-10-02", "type": "news_date_conflict", "value": np.nan, "unit": "",
                     "summary_zh": "报道所写财报日与公司公告不同，以公司公告为准", "quote": s["quote"], "source_kind": "新闻",
                     "url": s["url"], "archive": s["archive"], "sha256": s["sha256"]})
    # CBRS 解禁与内部人申报
    lk = lockups()
    sch = lockup_schedule(px)
    sch_dates = set(sch.date.dropna())
    for _, s in sch.iterrows():
        d0 = s.date
        extra_note = ""
        if pd.isna(d0):       # "取较早者"一行：日期用 cc14 事件日历的推算
            x = lk[~lk.date.isin(sch_dates)]
            d0 = x.date.iloc[0] if len(x) else pd.NaT
            extra_note = f"；cc14 推算日 {d0.date()}（确认={bool(x.confirmed.iloc[0])}）" if len(x) else ""
        else:
            x = lk[lk.date == d0]
            extra_note = f"；cc14 记录：{x.note.iloc[0]}" if len(x) else ""
        if pd.isna(d0):
            continue
        prev_cum = float(sch.shares_m[sch.row < s.row].sum())
        amt = f"至多约 {s.shares_m:g} 百万股" if np.isfinite(s.shares_m) else "剩余全部锁定股"
        rows.append({"ticker": "CBRS", "date": str(d0.date()), "type": "lockup_release" + ("_occurred" if d0 <= ASOF else "_upcoming"),
                     "value": s.shares_m, "unit": "million_shares",
                     "summary_zh": f"招股书分批解禁表第 {s.row}/{len(sch)} 行，{amt}（{s.basis}{'；' + s.condition if s.condition else ''}）；"
                                   f"此前各行合计至多约 {prev_cum:g} 百万股{extra_note}",
                     "quote": s.quote, "source_kind": "SEC 424B4（cc14 事实层存档）", "url": s.url, "archive": s.archive, "sha256": s.sha256})
    ins = cbrs_insider()
    rows.append({"ticker": "CBRS", "date": f"{WIN_START_ET:%Y-%m-%d %H:%M} ET..{WIN_END_ET:%Y-%m-%d %H:%M} ET", "type": "insider_filings",
                 "value": ins["units_144"],
                 "unit": "shares(144)", "summary_zh": f"窗口内（按 EDGAR 受理时间）Form 144 {ins['n_144']} 份（拟售合计 {ins['units_144']:,.0f} 股、"
                 f"市值 {ins['value_144']:,.0f} 美元），Form 4 {ins['n_form4']} 份；10-02 收盘后受理的另列 {len(ins['after_close'])} 份",
                 "quote": "；".join(f"{f['person']}（{f['relationship']}）{f['units']:,.0f} 股、{f['value']:,.0f} 美元、拟售约 {f['sale_date']}、"
                                   f"受理 {f['accepted_et'][:16]} ET" for f in ins["filings_144"]),
                 "source_kind": "SEC", "url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0002021728",
                 "archive": ins["submissions_file"], "sha256": sha256(ROOT / ins["submissions_file"])})
    # 大幅涨跌
    r = w.pct_change()
    win = r[(r.index > PREV_ASOF) & (r.index <= ASOF)]
    cum = w.loc[ASOF] / w.loc[PREV_ASOF] - 1
    moves = []
    for t in TARGETS:
        for dt, v in win[t].items():
            if abs(v) >= MOVE_DAILY_MIN or t == "CBRS":
                moves.append((t, str(dt.date()), float(v), "price_move_1d"))
        if abs(cum[t]) >= MOVE_CUM_MIN:
            moves.append((t, "cum", float(cum[t]), "price_move_cum"))
    s930 = sch[sch.date == pd.Timestamp("2026-09-30")]
    fmt = {}
    if len(s930):
        s0 = s930.iloc[0]
        prior = sch[(sch.row < s0.row) & sch.date.notna()]
        fmt = {"row": int(s0.row), "n": len(sch), "shares": f"{s0.shares_m:g}", "prior_cum": f"{s0.cum_shares_m - s0.shares_m:g}",
               "prior": "、".join(f"{d.date()}（{m:g} 百万股）" for d, m in zip(prior.date, prior.shares_m) if m > 0)}
    sess_list = list(ses)

    def presession_144(dt: str) -> str:
        """CBRS：前一交易日收盘之后到当日开盘之前受理的 Form 144（盘前已公开的信息，不据此认定为当日涨跌的原因）。"""
        d = pd.Timestamp(dt)
        if d not in ses:
            return ""
        p = sess_list[sess_list.index(d) - 1]
        lo, hi = SD.session_close(p), pd.Timestamp(f"{d.date()} {SESSION_OPEN}", tz=NY)
        f = [x for x in ins["filings_144"] if lo < pd.Timestamp(x["accepted_et"]) <= hi]
        if not f:
            return ""
        return ("；开盘前已公开：" + "；".join(f"Form 144（{x['accession']}，受理 {x['accepted_et'][:16]} ET）{x['person']}（{x['relationship']}）"
                                          f"拟售 {x['units']:,.0f} 股、市值 {x['value']:,.0f} 美元、拟售日约 {x['sale_date']}" for x in f)
                + "（只列事实，不据此认定为当日涨跌的原因）")
    for t, dt, v, typ in moves:
        c = CAUSES.get((t, dt), {"cause_zh": "未查找原因（不在规格点名的范围）", "sources": []})
        if "{" in c["cause_zh"]:
            c = {**c, "cause_zh": c["cause_zh"].format(**fmt, **release_phrase(rel_df, t))}
        if t == "CBRS" and typ == "price_move_1d":
            c = {**c, "cause_zh": c["cause_zh"] + presession_144(dt)}
        srcs = [_src(p, q) for p, q in c["sources"]]
        label = f"{PREV_ASOF.date()}..{ASOF.date()}" if dt == "cum" else dt
        if dt == "cum":
            big = win[t].abs().idxmax()
            c = {**c, "cause_zh": f"窗口内绝对值最大的单日涨跌在 {big.date()}（{win[t][big]:+.2%}）；{c['cause_zh']}"}
        if not srcs:
            rows.append({"ticker": t, "date": label, "type": typ, "value": v, "unit": "ret", "summary_zh": c["cause_zh"], "quote": "",
                         "source_kind": "", "url": "", "archive": "", "sha256": ""})
        for k, s in enumerate(srcs):
            rows.append({"ticker": t, "date": label, "type": typ, "value": v if k == 0 else np.nan, "unit": "ret" if k == 0 else "",
                         "summary_zh": c["cause_zh"] if k == 0 else "（同上，另一来源）", "quote": s["quote"],
                         "source_kind": "新闻（公开页面存档）", "url": s["url"], "archive": s["archive"], "sha256": s["sha256"]})
    for t in TARGETS:
        for x in sec_window(sec_subs(t), None, "after").sort_values("accepted_et").itertuples():
            rows.append({"ticker": t, "date": str(x.accepted_et.date()), "type": "sec_after_close", "value": np.nan, "unit": "",
                         "summary_zh": f"{x.form}（{x.accessionNumber}）受理 {str(x.accepted_et)[:16]} ET，晚于 {ASOF.date()} 收盘，不计入窗口",
                         "quote": "", "source_kind": "SEC", "url": "", "archive": x.header_file, "sha256": sha256(ROOT / x.header_file)})
    for s in sec_notable():
        if s["ticker"] == "MU" and s["form"] == "8-K":
            continue
        rows.append({"ticker": s["ticker"], "date": s["date"], "type": f"sec_{s['form']}", "value": np.nan, "unit": "",
                     "summary_zh": f"{s['form']} 事项 {s['items'] or '无'}（{s['accession']}）", "quote": s["quote"], "source_kind": "SEC",
                     "url": "", "archive": s["archive"], "sha256": s["sha256"]})
    for r in rel_df[rel_df.in_window & rel_df.company_release].itertuples():
        # 摘录所在的存档：IR 列表优先，取标题原文能在其中找到的第一份（其余来源在 company_releases.csv 的 archives 列）
        arcs = sorted(r.archives.split("；"), key=lambda a: "/ir/" not in a)
        a0 = next((a for a in arcs if r.title[:150] in html_text((ROOT / a).read_bytes())), "")
        rows.append({"ticker": r.ticker, "date": r.date, "type": "company_release", "value": np.nan, "unit": "",
                     "summary_zh": f"公司新闻稿{'（' + r.pub_et[11:16] + ' ET）' if r.time_known else '（只有日期）'}"
                                   + ("，财报日公告" if r.earnings_date_announcement else ""),
                     "quote": r.title if a0 else "", "source_kind": "公司新闻稿（IR 列表或新闻索引里的电头原文）", "url": r.link,
                     "archive": a0 or r.archives, "sha256": sha256(ROOT / a0) if a0 else ""})
    for ch in div_changes:
        rows.append({"ticker": ch["ticker"], "date": ch["new_ex_date"] or ch["old_ex_date"], "type": "dividend_record_change",
                     "value": ch["amount"], "unit": "USD", "summary_zh": f"{ch['change']}（原除息日 {ch['old_ex_date'] or '无'}）",
                     "quote": "", "source_kind": "", "url": "", "archive": rel(BASE / "dividends.csv"), "sha256": ""})
    E = pd.DataFrame(rows)
    return E, {"cbrs_insider": ins, "lockup_schedule": sch, "insider_counts": insider_counts(), "mu": {"J_2d": J, "r_1d": r1, "sigma_E_0925": sE, "d_prev": str(d_prev.date()), "d1": str(d1.date())}}


# 周度刷新各期的涨跌原因（同 CAUSES 的规则：只写来源原文支持的事实，每条来源给出摘录正则；查不到的写"未找到"）
CAUSES_WEEK: dict[str, dict] = {
    "2026-10-09": {
        "TEM 2026-10-05": {
            "cause_zh": "报道称公司当日获 FDA 510(k) 许可（Tempus ECG-MR，AI 二尖瓣反流早筛工具）；公司窗口内新闻稿 {n_pr} 条{pr_list}",
            "sources": [("articles/TEM_finance-yahoo-com-healthcare-articles-tempus-ai-tem-shares-just-050717020-html.html",
                         r"Tempus AI \(TEM\) has moved back into focus after receiving 510\(k\) clearance.*?mitral regurgitation detection\.")]},
        "TEM 2026-10-06": {"cause_zh": "未找到当日下跌的直接原因（新闻索引与公司新闻稿里没有当日的公司层面消息；前一日刚涨 9%）", "sources": []},
        "AXTI 2026-10-08": {
            "cause_zh": "光通信板块普遍下跌（同日 Coherent 跌 9.63%），报道称没有 AXT 自身的消息；连续第三个交易日收低",
            "sources": [("articles/AXTI_www-tikr-com-blog-axt-stock-fell-10-in-a-day-even-as-analysts-more-than-doubled-their-2027-revenue-estimates-heres-where.html",
                         r"AXT \( AXTI \) fell 10\.19% to \$71\.66 on October 8.*?No AXT-specific news came with the move\.")]},
        "AXTI cum": {"cause_zh": "见 10-08 的单日行", "sources": []},
        "MXL 2026-10-08": {"cause_zh": "未找到公司层面的直接原因：公司窗口内新闻稿 {n_pr} 条{pr_list}；同日光通信与芯片股普遍下跌（见 AXTI 同日行）",
                           "sources": []},
        "CBRS 2026-10-05": {
            "cause_zh": "OpenAI CEO 在 X 上称 Cerebras 是“紧密合作伙伴”，回应此前关于双方合作的传言；股价从前一周的大跌中反弹",
            "sources": [("articles/CBRS_www-ibtimes-com-openai-ceo-sam-altman-called-cerebras-close-partner-its-stock-surged-3808237.html",
                         r"The stock rose as much as 9\.5% during Monday trading, rebounding from a sharp selloff last week\."),
                        ("articles/CBRS_www-ibtimes-com-openai-ceo-sam-altman-called-cerebras-close-partner-its-stock-surged-3808237.html",
                         r"\"Cerebras is a close partner, and we have a deep engagement pushing on the frontiers of speed\.\"")]},
    },
}.get(str(ASOF.date()), {})


def build_events_week(px, ann, ivs, div_changes, rel_df, rows, w, ses) -> tuple[pd.DataFrame, dict]:
    """周度刷新（ASOF ≠ 10-02）的事件表：财报日公告、CBRS 分批解禁与内部人申报、大幅涨跌（原因见 CAUSES_WEEK）、
    窗口内的 SEC 申报与公司新闻稿、股息记录变化。不含 10-02 那一期专有的 MU 财报段与报道冲突段。"""
    seen = set()
    for _, a in ann[ann.ok].iterrows() if len(ann) else []:
        if not (PREV_ASOF < pd.Timestamp(a.dateline) <= ASOF) or (a.ticker, a.date) in seen:
            continue                       # 只列窗口内发布的公告（更早的已在上一期登记）；同一公告的两份来源只列一次
        seen.add((a.ticker, a.date))
        ir = str(a.get("source_kind", "")) == "公司 IR 新闻稿正文"
        rows.append({"ticker": a.ticker, "date": a.dateline, "type": "earnings_date_announced", "value": np.nan, "unit": "",
                     "summary_zh": f"公司公告下一次财报日 {a.date}，时段 {a.timing}（{a.wire}）", "quote": a.quote.strip(),
                     "source_kind": "公司 IR 新闻稿正文" if ir else "公司新闻稿（Yahoo Finance 转载原文）", "url": a.url, "archive": a.archive,
                     "sha256": a.sha256})
    lk = lockups()
    sch = lockup_schedule(px)
    sch_dates = set(sch.date.dropna())
    for _, s_ in sch.iterrows():
        d0 = s_.date
        extra_note = ""
        if pd.isna(d0):
            continue                       # 原文日期未核验的只留在日程表，不把上一季估计冒充新事件
        else:
            x = lk[lk.date == d0]
            extra_note = f"；cc14 记录：{x.note.iloc[0]}" if len(x) else ""
        if pd.isna(d0) or d0 <= PREV_ASOF:
            continue                       # 上一期之前已发生的批次不再列
        prev_cum = float(sch.shares_m[sch.row < s_.row].sum())
        amt = f"至多约 {s_.shares_m:g} 百万股" if np.isfinite(s_.shares_m) else "剩余全部锁定股"
        rows.append({"ticker": "CBRS", "date": str(d0.date()), "type": "lockup_release" + ("_occurred" if d0 <= ASOF else "_upcoming"),
                     "value": s_.shares_m, "unit": "million_shares",
                     "summary_zh": f"招股书分批解禁表第 {s_.row}/{len(sch)} 行，{amt}（{s_.basis}{'；' + s_.condition if s_.condition else ''}）；"
                                   f"此前各行合计至多约 {prev_cum:g} 百万股{extra_note}",
                     "quote": s_.quote, "source_kind": "SEC 424B4（cc14 事实层存档）", "url": s_.url, "archive": s_.archive, "sha256": s_.sha256})
    ins = cbrs_insider()
    rows.append({"ticker": "CBRS", "date": f"{WIN_START_ET:%Y-%m-%d %H:%M} ET..{WIN_END_ET:%Y-%m-%d %H:%M} ET", "type": "insider_filings",
                 "value": ins["units_144"],
                 "unit": "shares(144)", "summary_zh": f"窗口内（按 EDGAR 受理时间）Form 144 {ins['n_144']} 份（拟售合计 {ins['units_144']:,.0f} 股、"
                 f"市值 {ins['value_144']:,.0f} 美元），Form 4 {ins['n_form4']} 份；{AS} 收盘后受理的另列 {len(ins['after_close'])} 份",
                 "quote": "；".join(f"{f['person']}（{f['relationship']}）{f['units']:,.0f} 股、{f['value']:,.0f} 美元、拟售约 {f['sale_date']}、"
                                   f"受理 {f['accepted_et'][:16]} ET" for f in ins["filings_144"]),
                 "source_kind": "SEC", "url": "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0002021728",
                 "archive": ins["submissions_file"], "sha256": sha256(ROOT / ins["submissions_file"])})
    r = w.pct_change()
    win = r[(r.index > PREV_ASOF) & (r.index <= ASOF)]
    cum = w.loc[ASOF] / w.loc[PREV_ASOF] - 1
    moves = []
    for t in TARGETS:
        for dt, v in win[t].items():
            if abs(v) >= MOVE_DAILY_MIN:
                moves.append((t, str(dt.date()), float(v), "price_move_1d"))
        if abs(cum[t]) >= MOVE_CUM_MIN:
            moves.append((t, "cum", float(cum[t]), "price_move_cum"))
    for t, dt, v, typ in moves:
        c = CAUSES_WEEK.get(f"{t} {dt}", {"cause_zh": "未找到当日的直接原因（只查了新闻索引与公司新闻稿）", "sources": []})
        if "{" in c["cause_zh"]:
            c = {**c, "cause_zh": c["cause_zh"].format(**release_phrase(rel_df, t))}
        srcs = [_src(p_, q_) for p_, q_ in c["sources"]]
        label = f"{PREV_ASOF.date()}..{ASOF.date()}" if dt == "cum" else dt
        if dt == "cum":
            big = win[t].abs().idxmax()
            c = {**c, "cause_zh": f"窗口内绝对值最大的单日涨跌在 {big.date()}（{win[t][big]:+.2%}）；{c['cause_zh']}"}
        if not srcs:
            rows.append({"ticker": t, "date": label, "type": typ, "value": v, "unit": "ret", "summary_zh": c["cause_zh"], "quote": "",
                         "source_kind": "", "url": "", "archive": "", "sha256": ""})
        for k, s2 in enumerate(srcs):
            rows.append({"ticker": t, "date": label, "type": typ, "value": v if k == 0 else np.nan, "unit": "ret" if k == 0 else "",
                         "summary_zh": c["cause_zh"] if k == 0 else "（同上，另一来源）", "quote": s2["quote"],
                         "source_kind": "新闻（公开页面存档）", "url": s2["url"], "archive": s2["archive"], "sha256": s2["sha256"]})
    for t in TARGETS:
        for x in sec_window(sec_subs(t), None, "after").sort_values("accepted_et").itertuples():
            rows.append({"ticker": t, "date": str(x.accepted_et.date()), "type": "sec_after_close", "value": np.nan, "unit": "",
                         "summary_zh": f"{x.form}（{x.accessionNumber}）受理 {str(x.accepted_et)[:16]} ET，晚于 {ASOF.date()} 收盘，不计入窗口",
                         "quote": "", "source_kind": "SEC", "url": "", "archive": x.header_file, "sha256": sha256(ROOT / x.header_file)})
    for s3 in sec_notable():
        rows.append({"ticker": s3["ticker"], "date": s3["date"], "type": f"sec_{s3['form']}", "value": np.nan, "unit": "",
                     "summary_zh": f"{s3['form']} 事项 {s3['items'] or '无'}（{s3['accession']}）", "quote": s3["quote"], "source_kind": "SEC",
                     "url": "", "archive": s3["archive"], "sha256": s3["sha256"]})
    for r2 in rel_df[rel_df.in_window & rel_df.company_release].itertuples():
        arcs = sorted(r2.archives.split("；"), key=lambda a_: "/ir/" not in a_)
        a0 = next((a_ for a_ in arcs if r2.title[:150] in html_text((ROOT / a_).read_bytes())), "")
        rows.append({"ticker": r2.ticker, "date": r2.date, "type": "company_release", "value": np.nan, "unit": "",
                     "summary_zh": f"公司新闻稿{'（' + r2.pub_et[11:16] + ' ET）' if r2.time_known else '（只有日期）'}"
                                   + ("，财报日公告" if r2.earnings_date_announcement else ""),
                     "quote": r2.title if a0 else "", "source_kind": "公司新闻稿（IR 列表或新闻索引里的电头原文）", "url": r2.link,
                     "archive": a0 or r2.archives, "sha256": sha256(ROOT / a0) if a0 else ""})
    for ch in div_changes:
        rows.append({"ticker": ch["ticker"], "date": ch["new_ex_date"] or ch["old_ex_date"], "type": "dividend_record_change",
                     "value": ch["amount"], "unit": "USD", "summary_zh": f"{ch['change']}（原除息日 {ch['old_ex_date'] or '无'}）",
                     "quote": "", "source_kind": "", "url": "", "archive": rel(BASE / "dividends.csv"), "sha256": ""})
    E = pd.DataFrame(rows)
    return E, {"cbrs_insider": ins, "lockup_schedule": sch, "insider_counts": insider_counts(), "mu": None}


# ================================================================== 构建：已排定的公司活动（投资者日、投资者会议）
# 只认公司自己的存档：IR 新闻稿列表（标题；RSS 另有正文摘要）与 IR 活动日程（events.xml、Event.svc）。
# 新闻稿不按 ANN_FROM 截止：活动常在一到三个月前公告（MRVL 08-03 公告 10-06 投资者日，早于 ANN_FROM），
# 改看 SCHED_FROM 之后发布的；活动日只取晚于发布日的日期（电头日期即发布日，不算）。
SCHED_FROM = ASOF - pd.Timedelta(days=120)
SCHED_HORIZON = pd.Timestamp("2027-01-15")      # 规格 §3.1 候选期限最长约 110 天，取到 10-02 链覆盖的 1 月月度到期
INVESTOR_DAY_RE = re.compile(r"(?i)\b(?:investor|analyst|financial analyst|capital markets|strategy|innovation|technology)\s+days?\b")
CONFERENCE_RE = re.compile(r"(?i)participat\w*\b.*\b(?:conference|summit|event|forum)s?\b|conference participation|"
                           r"upcoming investor (?:events?|conferences?)|upcoming events? for (?:the )?financial community|"
                           r"\bto present at\b|fireside chat")
EARNINGS_EVENT_RE = re.compile(r"(?i)earnings|financial results|results conference call")
MD_RE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
                   r"(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?)\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(\d{4}))?")
WIRE_MARK_RE = re.compile(r"--\(BUSINESS WIRE\)--|\((?:GLOBE NEWSWIRE|PR NEWSWIRE|ACCESSWIRE)\)|/PRNewswire/")
SCHED_NEWS_RE = re.compile(r"(?i)\b(?:investor|analyst|capital markets)\s+days?\b")
SCHED_TYPES = {"investor_day": "公司主办的投资者日", "investor_conference": "管理层出席投资者会议", "company_event": "公司活动"}


def future_dates(text: str, pub: pd.Timestamp) -> list[tuple[pd.Timestamp, str]]:
    """text 里晚于发布日的"月 日[, 年]"→ [(日期, 原文)]。没写年份的取发布日之后最近的一个。"""
    out = []
    pub = pub.normalize()
    for m in MD_RE.finditer(text):
        mon = MONTHS[m.group(1).lower().rstrip(".")]
        try:
            d = pd.Timestamp(int(m.group(3)) if m.group(3) else pub.year, mon, int(m.group(2)))
        except ValueError:
            continue
        if not m.group(3) and d <= pub:
            d = d + pd.DateOffset(years=1)
        if d > pub:
            out.append((d, m.group(0)))
    return out


def _chain_expiries(t: str) -> list[pd.Timestamp]:
    p = CHAIN_DIR / f"{t}.parquet"
    if not p.exists():
        return []
    return sorted({pd.Timestamp(x).normalize() for x in pd.read_parquet(p, columns=["expiry"]).expiry.unique() if pd.Timestamp(x) > ASOF})


def _sched_status(d) -> str:
    if d is None or pd.isna(d):
        return "存档无日期"
    if d <= ASOF:
        return "已过"
    return "在期内" if d <= SCHED_HORIZON else "晚于期限"


def release_body_segment(t: str, b: bytes, pub: pd.Timestamp) -> str:
    """正文页 → 新闻稿正文段：从"发布日 + 本公司名称"的电头起，到 About 本公司 / 前瞻性声明 / 联系人为止（至多 3000 字）。
    找不到电头返回空串（页面其他位置的日期属于侧栏、页脚等，不用）。"""
    txt = html_text(b)
    starts = [m.start() for m in WIRE_MARK_RE.finditer(txt)]          # 通讯社电头（BUSINESS WIRE 等不一定带日期）
    for m in MD_RE.finditer(txt):                               # 或"发布日（带年份）"电头
        if not m.group(3):
            continue
        try:
            d = pd.Timestamp(int(m.group(3)), MONTHS[m.group(1).lower().rstrip(".")], int(m.group(2)))
        except ValueError:
            continue
        if d == pub.normalize():
            starts.append(m.start())
    for i in sorted(starts):
        if not re.search(rf"(?:{COMPANY_ALIAS[t]})", txt[i: i + 250], re.I):
            continue
        seg = txt[i: i + 3000]
        e = re.search(rf"(?i)\bAbout (?:{COMPANY_ALIAS[t]})|forward-looking statements|safe harbor|\bcontacts?\s*:", seg)
        return seg[: e.start()] if e else seg
    return ""


def scheduled_events(with_bodies: bool = True) -> pd.DataFrame:
    """十八只已排定的公司活动（不含财报，财报另见 next_earnings.csv）。每个"发布 × 活动日"一行；无日期的也列出。"""
    rows = []
    for t in TARGETS:
        # (1) IR 新闻稿列表
        for n in sorted(IR_PAGES):
            p = WEB_DIR / n
            if f"_{t}_" not in n or not p.exists() or not (n.endswith("_news.xml") or n.endswith("_news.json") or n.endswith("_news.html")
                                                          or n.endswith("_newsroom.html")):
                continue
            if n.endswith("_news.xml"):
                items = [{"pub": it["pub_utc"].tz_convert(NY), "title": it["title"], "body": it["description"], "link": it["link"]}
                         for it in parse_rss(p.read_bytes(), t, n)]
            else:
                items = [{"pub": it["pub_et"], "title": it["title"], "body": "", "link": it["link"]}
                         for it in ir_release_items(t) if it["archive"] == rel(p)]
            for it in items:
                if pd.isna(it["pub"]) or it["pub"].tz_localize(None) < SCHED_FROM:
                    continue
                if INVESTOR_DAY_RE.search(it["title"]):
                    typ = "investor_day"
                elif CONFERENCE_RE.search(it["title"]):
                    typ = "investor_conference"
                else:
                    continue
                pub = it["pub"].tz_localize(None)
                ds = future_dates(it["title"], pub) or future_dates(it["body"], pub)
                base = {"ticker": t, "type": typ, "name": it["title"], "release_date": str(pub.date()), "release_title": it["title"],
                        "source_kind": "公司 IR 新闻稿列表", "archive": rel(p), "sha256": sha256(p), "link": it["link"]}
                if not ds and with_bodies:          # 标题与摘要都没有日期：用 fetch_release_bodies 存档的正文页
                    url = release_link(rel(p), it["link"], it["title"])
                    bp = WEB_DIR / release_body_name(t, url) if url else None
                    if bp is not None and bp.exists():
                        seg = release_body_segment(t, bp.read_bytes(), pub)
                        base.update(source_kind="公司 IR 新闻稿正文", archive=rel(bp), sha256=sha256(bp), link=url)
                        it = {**it, "body": seg}
                        ds = future_dates(seg, pub)
                if not ds:
                    rows.append({**base, "event_date": None, "date_text": "", "quote": it["title"]})
                for d, txt in ds:
                    src = it["title"] if txt in it["title"] else it["body"]
                    i = src.find(txt)
                    rows.append({**base, "event_date": d, "date_text": txt,
                                 "quote": src if len(src) <= 300 else src[max(0, i - 200): i + len(txt) + 60]})
        # (2) IR 活动日程：events.xml 的 pubDate 即活动开始时间；Event.svc 的 StartDate 为美东时间
        for n in sorted(IR_PAGES):
            p = WEB_DIR / n
            if f"_{t}_" not in n or not p.exists() or "_events" not in n:
                continue
            if n.endswith(".xml"):
                evs = [(rss_event_start(it), it["title"], it["link"], it["pub_raw"],
                        json.dumps({"title": it["title"], "pubDate": it["pub_raw"]}, ensure_ascii=False))
                       for it in parse_rss(p.read_bytes(), t, n)]
            else:
                evs = [(pd.to_datetime(e["StartDate"], format="%m/%d/%Y %H:%M:%S"), e.get("Title", ""), e.get("LinkToDetailPage", ""),
                        e["StartDate"], json.dumps({"Title": e.get("Title", ""), "StartDate": e["StartDate"]}, ensure_ascii=False))
                       for e in json.loads(p.read_text(encoding="utf-8")).get("GetEventListResult", [])]
            for start, title, link, date_text, quote in evs:
                if pd.isna(start) or start.normalize() <= ASOF or EARNINGS_EVENT_RE.search(title):
                    continue
                typ = "investor_day" if INVESTOR_DAY_RE.search(title) else (
                    "investor_conference" if re.search(r"(?i)conference|summit|forum", title) else "company_event")
                rows.append({"ticker": t, "type": typ, "name": title, "release_date": "", "release_title": "", "source_kind": "公司 IR 活动日程",
                             "archive": rel(p), "sha256": sha256(p), "link": link, "event_date": start.normalize(),
                             "date_text": date_text, "quote": quote})
    cols = ["ticker", "event_date", "type", "status", "confirmed", "name", "date_text", "release_date", "release_title", "source_kind",
            "quote", "link", "archive", "sha256", "expiries_before", "first_expiry_on_or_after"]
    if not rows:
        return pd.DataFrame(columns=cols)
    S = pd.DataFrame(rows)
    S["status"] = [_sched_status(d) for d in S.event_date]
    S["confirmed"] = S.event_date.notna()             # 日期出自公司自己的存档原文
    exp = {t: _chain_expiries(t) for t in S.ticker.unique()}
    S["expiries_before"] = [";".join(str(x.date()) for x in exp[t] if x < d) if s == "在期内" else ""
                            for t, d, s in zip(S.ticker, S.event_date, S.status)]
    S["first_expiry_on_or_after"] = [next((str(x.date()) for x in exp[t] if x >= d), "") if s == "在期内" else ""
                                     for t, d, s in zip(S.ticker, S.event_date, S.status)]
    # 同标题的不同发布日期不是同一新闻稿；正文抓取前均无活动日时也不能合并。
    S = S.drop_duplicates(subset=["ticker", "event_date", "type", "release_title", "name", "release_date", "link"])
    S["_d"] = S.event_date
    S = S.sort_values(["_d", "ticker"], na_position="last").drop(columns="_d").reset_index(drop=True)
    S["event_date"] = [str(pd.Timestamp(d).date()) if d is not None and pd.notna(d) else "" for d in S.event_date]
    return S[cols]


def release_body_name(t: str, link: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", link.split("://", 1)[-1])[:120].strip("-")
    return f"ir/release_{t}_{slug}.html"


def release_link(archive_rel: str, link: str, title: str) -> str:
    """新闻稿列表条目 → 正文页地址。Q4 平台给的是站内相对地址，补上列表所在站点；NBIS newsroom 页从页内结构化数据按标题取地址。"""
    if link.startswith("http"):
        return link
    name = archive_rel.split("raw/web/", 1)[-1]
    src = IR_PAGES.get(name, "")
    if link and src:
        return re.match(r"https?://[^/]+", src).group(0) + link
    if name.endswith("_newsroom.html"):
        txt = (WEB_DIR / name).read_text(encoding="utf-8", errors="replace")
        m = re.search(r'"name":"' + re.escape(title) + r'","url":"(https://[^"]+)"', txt)
        return m.group(1) if m else ""
    return ""


def fetch_release_bodies(man: dict) -> None:
    """已排定活动的扫描里"标题与摘要都没有日期"的新闻稿，以及（周度刷新）IR 列表里的财报日公告：取回正文页存档（只取这些，缓存优先）。"""
    if WEEKLY:
        for t in TARGETS:
            for it in ir_release_items(t):
                if ANNOUNCE_RE.search(it["title"]) and it["pub_et"].tz_convert("UTC") >= ANN_FROM and it["pub_et"] <= WIN_END_ET:
                    url = release_link(it["archive"].split("raw/web/", 1)[-1], it["link"], it["title"])
                    if url:
                        web_get(man, url, release_body_name(t, url))
    for r in scheduled_events(with_bodies=False).itertuples():
        if r.status != "存档无日期":
            continue
        url = release_link(r.archive, r.link, r.release_title)
        if url:
            web_get(man, url, release_body_name(r.ticker, url))
            WEB_MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def build_event_calendar(nxt: pd.DataFrame, divs: pd.DataFrame, sched: pd.DataFrame, lockup: pd.DataFrame | None = None) -> pd.DataFrame:
    ev = pd.read_csv(PREV_BASE / "event_calendar.csv", parse_dates=["date"])
    keep = ev[((ev.ticker == "ALL") & (ev.date > ASOF)) | ((ev.ticker == "CBRS") & (ev.type == "lockup_release"))].copy()
    keep["note"] = keep.note.astype(str).str.split("｜已于该日发生").str[0]
    keep.loc[(keep.type == "lockup_release") & (keep.date <= ASOF), "note"] = keep.note + f"｜已于该日发生（{AS} 时点）"
    rows = []
    if lockup is not None:
        keep = keep[~((keep.ticker == "CBRS") & (keep.type == "lockup_release"))]
        for r in lockup[lockup.date.notna()].itertuples():
            amount = f"至多约 {r.shares_m:g} 百万股" if np.isfinite(r.shares_m) else "剩余全部锁定股"
            rows.append({"date": r.date, "ticker": "CBRS", "type": "lockup_release", "confirmed": True,
                         "source": f"招股书分批条款（{r.archive}）：\"{r.quote}\"；{r.basis}",
                         "note": f"{r.status}；分批表第 {r.row} 行，{amount}；按条款计算不代表实际卖出；合规未确认本基金股份是否受锁定"})
    for _, r in nxt.iterrows():
        rows.append({"date": pd.Timestamp(r.next_date), "ticker": r.ticker, "type": "earnings", "confirmed": bool(r.confirmed),
                     "source": r.source, "note": f"{r.status}；时段 {r.timing}"})
    dv = divs[divs.ticker.isin(TARGETS) & (divs.ex_date > ASOF)]
    for _, r in dv.iterrows():
        rows.append({"date": r.ex_date, "ticker": r.ticker, "type": "ex_dividend", "confirmed": r.status == "declared",
                     "source": r.source, "note": f"{r.status}；{r.amount} {r.currency}/股"})
    current_sched = sched[sched.status == "在期内"]
    named = current_sched[current_sched.source_kind == "公司 IR 活动日程"]
    scheduled_rows = {}
    for r in current_sched.itertuples():     # 证据表可多源；日历只合并确认为同一活动的记录，不按同日同类型盲目去重
        matches = named[(named.ticker == r.ticker) & (named.event_date == r.event_date) & (named.type == r.type)]
        names = {x for x in matches.name if x and x.casefold() in r.quote.casefold()}
        name = next(iter(names)) if len(names) == 1 else r.name
        key = (r.ticker, r.event_date, r.type, name.casefold().strip())
        source = f"公司 IR（{r.source_kind}，发布 {r.release_date or '活动日程'}，存档 {r.archive}）：\"{r.quote}\""
        if key in scheduled_rows:
            if source not in scheduled_rows[key]["source"]:
                scheduled_rows[key]["source"] += "；" + source
            continue
        scheduled_rows[key] = {"date": pd.Timestamp(r.event_date), "ticker": r.ticker, "type": r.type, "confirmed": bool(r.confirmed),
                               "source": source,
                               "note": f"{SCHED_TYPES[r.type]}：{name}；{ASOF.date()} 链中早于该日的到期：{r.expiries_before or '无'}；"
                                       f"该日当天或之后的第一个到期：{r.first_expiry_on_or_after or '无'}"}
    rows.extend(scheduled_rows.values())
    for t, gate in SD.reviewed_execution_gates().items():
        for field, kind in [('vote_date', 'merger_vote'), ('expected_close_end', 'merger_closing_window')]:
            rows.append(dict(date=pd.Timestamp(gate[field]), ticker=t, type=kind,
                confirmed=kind == 'merger_vote', source=rel(SD.TRANSACTION_REVIEW),
                note=gate['reason']+'；预计交割窗口不是完成确认，须重审后才可恢复开仓'))
    E = pd.concat([keep, pd.DataFrame(rows)], ignore_index=True).sort_values(["date", "ticker", "type"]).reset_index(drop=True)
    out = E.copy()
    out["date"] = out.date.dt.strftime("%Y-%m-%d")
    out[["date", "ticker", "type", "confirmed", "source", "note"]].to_csv(BASE / "event_calendar.csv", index=False)
    return E


def build_changes(px, ivs, nxt, divs, pos, events) -> pd.DataFrame:
    """逐名变化（上一期 → 本期）。列名带日期后缀（如 S_1002、S_1009），后缀由 data.dk 生成。"""
    w = px[px.ticker.isin(TARGETS + ["SPY"])]
    cr = w.pivot(index="date", columns="ticker", values="close_raw").sort_index()
    ac = w.pivot(index="date", columns="ticker", values="adj_close").sort_index()
    r = cr.pct_change()
    win = r[(r.index > PREV_ASOF) & (r.index <= ASOF)]
    old_e = pd.read_csv(PREV_BASE / "earnings_dates.csv", parse_dates=["date"])
    I = ivs.set_index("ticker")
    N = nxt.set_index("ticker")
    Pp = pos.set_index("ticker")
    rows = []
    for t in TARGETS:
        oe = old_e[(old_e.ticker == t) & (old_e.date > PREV_ASOF)].sort_values("date").iloc[0]
        dv = divs[(divs.ticker == t) & (divs.ex_date > ASOF)].sort_values("ex_date")
        ev = events[(events.ticker == t) & ~events.type.isin(["dividend_record_change"])]
        rows.append({
            "ticker": t, f"S_{P}": float(cr.loc[PREV_ASOF, t]), f"S_{A}": float(cr.loc[ASOF, t]),
            "ret_close_raw": float(cr.loc[ASOF, t] / cr.loc[PREV_ASOF, t] - 1),
            "ret_adj_close": float(ac.loc[ASOF, t] / ac.loc[PREV_ASOF, t] - 1),
            "ret_spy": float(cr.loc[ASOF, "SPY"] / cr.loc[PREV_ASOF, "SPY"] - 1),
            "max_up": float(win[t].max()), "max_up_date": str(win[t].idxmax().date()),
            "max_down": float(win[t].min()), "max_down_date": str(win[t].idxmin().date()),
            f"iv30_raw_{P}": I.loc[t, f"iv30_raw_{P}"], f"iv30_raw_{A}": I.loc[t, f"iv30_raw_{A}"], "d_iv30_raw_pts": I.loc[t, "d_iv30_raw_pts"],
            f"iv30_ex_{P}": I.loc[t, f"iv30_ex_{P}"], f"iv30_ex_{A}": I.loc[t, f"iv30_ex_{A}"], "d_iv30_ex_pts": I.loc[t, "d_iv30_ex_pts"],
            f"sigma_E_{P}": I.loc[t, f"sigma_E_{P}"], f"sigma_E_{A}": I.loc[t, f"sigma_E_{A}"],
            f"cboe_iv30_{P}": I.loc[t, f"cboe_iv30_{P}"], f"cboe_iv30_{A}": I.loc[t, f"cboe_iv30_{A}"],
            f"next_earn_{P}": str(oe.date.date()), f"status_{P}": oe.status,
            f"next_earn_{A}": N.loc[t, "next_date"], f"status_{A}": N.loc[t, "status"], f"timing_{A}": N.loc[t, "timing"],
            "earn_date_changed": str(oe.date.date()) != N.loc[t, "next_date"], "earn_status_changed": oe.status != N.loc[t, "status"],
            f"next_exdiv_{A}": str(dv.ex_date.iloc[0].date()) if len(dv) else "",
            "next_exdiv_status": dv.status.iloc[0] if len(dv) else "", "next_exdiv_amount": float(dv.amount.iloc[0]) if len(dv) else np.nan,
            "shares_13f": int(Pp.loc[t, "shares_13f"]), f"value_{A}_usd": float(Pp.loc[t, "value_asof_usd"]),
            f"tier_{P}": Pp.loc[t, "tier_prev"], f"tier_{A}": Pp.loc[t, "tier_prelim"],
            "events": "；".join(sorted(set(f"{x.date} {x.type}" for x in ev.itertuples()))),
        })
    return pd.DataFrame(rows)


# ================================================================== 报告
def _p(x, nd=2) -> str:
    return "无" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:+.{nd}%}"


def _v(x, nd=2) -> str:
    return "无" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{100 * x:.{nd}f}%"


def _n(x, nd=2) -> str:
    return "无" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:,.{nd}f}"


def md_table(df: pd.DataFrame, cols: dict) -> list[str]:
    L = ["| " + " | ".join(cols.values()) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        L.append("| " + " | ".join(str(r[c]).replace("|", "｜").replace("\n", " ") for c in cols) + " |")
    return L


EV_LABEL = {"earnings_reported": "财报公布", "earnings_jump_J_2d": "财报跳空", "earnings_reaction_1d": "财报次日反应",
            "earnings_implied_sigma_E_0925": "隐含财报波动（09-25 链，作对照）", "dividend_declared": "宣告股息", "earnings_date_announced": "公告财报日",
            "news_date_conflict": "报道日期与公告不符", "lockup_release": "解禁", "insider_filings": "内部人 144 与 Form 4",
            "price_move_1d": "单日大幅涨跌", "price_move_cum": "累计大幅涨跌", "sec_6-K": "6-K", "sec_8-K": "8-K", "sec_S-4/A": "S-4/A",
            "sec_after_close": "收盘后受理的 SEC 申报", "company_release": "公司新闻稿"}


def rss_event_start(it: dict) -> pd.Timestamp:
    """IR 活动日程 RSS 的 pubDate 即活动开始时间；只有日期（如 "Thu, 10 Sep 2026"）的按当地日期，不经 UTC 换算（否则会退到前一天）。"""
    if ":" not in it["pub_raw"]:
        d = pd.to_datetime(it["pub_raw"], errors="coerce")
        return d.tz_localize(None) if pd.notna(d) and d.tzinfo is not None else d
    return it["pub_utc"].tz_convert(NY).tz_localize(None)


def events_feed_counts(n: str) -> tuple[int, int, str]:
    """IR 活动日程存档 → (条数, 晚于 ASOF 的非财报条数, 最晚一条的日期)。"""
    p = WEB_DIR / n
    if n.endswith(".xml"):
        evs = [(rss_event_start(it), it["title"]) for it in parse_rss(p.read_bytes(), "", n)]
    else:
        evs = [(pd.to_datetime(e["StartDate"], format="%m/%d/%Y %H:%M:%S"), e.get("Title", ""))
               for e in json.loads(p.read_text(encoding="utf-8")).get("GetEventListResult", [])]
    fut = [1 for d, ttl in evs if pd.notna(d) and d.normalize() > ASOF and not EARNINGS_EVENT_RE.search(ttl)]
    last = max((d for d, _ in evs if pd.notna(d)), default=None)
    return len(evs), len(fut), (str(last.date()) if last is not None else "")


def sched_section(sched: pd.DataFrame, rc: pd.DataFrame, news: pd.DataFrame) -> list[str]:
    """REFRESH §4.8：已排定的公司活动。"""
    w = sched[sched.status == "在期内"]
    cnt = sched.status.value_counts()
    L = ["### 4.8 已排定的公司活动（投资者日、投资者会议；不含财报）", "",
         f"来源只认公司自己的存档：IR 新闻稿列表（{SCHED_FROM.date()} 之后发布的，不受 4.7 的 {ANN_FROM.date()} 起点限制），"
         "标题含\"Investor / Analyst / Capital Markets / Strategy / Innovation / Technology Day\"的记为公司主办的投资者日（investor_day），"
         "标题为出席会议、出席投资者活动的记为管理层出席投资者会议（investor_conference）；活动日取标题、RSS 摘要或正文页（`raw/web/ir/release_*.html`，"
         "只取电头到\"About 本公司\"之间）里晚于发布日的日期。另查 IR 活动日程（`ir_<代码>_events*`）里晚于 "
         f"{ASOF.date()} 的非财报活动。期限：{ASOF.date()} 之后到 {SCHED_HORIZON.date()}。",
         f"共扫描到 {len(sched)} 行：在期内 {int(cnt.get('在期内', 0))}，已过 {int(cnt.get('已过', 0))}，晚于期限 {int(cnt.get('晚于期限', 0))}，"
         f"存档无日期 {int(cnt.get('存档无日期', 0))}；全表在 `scheduled_company_events.csv`。在期内的各行已写入 `event_calendar.csv`"
         "（type = investor_day 或 investor_conference，confirmed = True），供期权任务按到期日检查是否跨过。", ""]
    if len(w):
        w2 = w.assign(tz=w.type.map(SCHED_TYPES), eb=w.expiries_before.replace("", "无"))
        L += md_table(w2, {"ticker": "名字", "event_date": "日期", "tz": "类型", "release_date": "公告日", "eb": f"{ASOF.date()} 链中早于该日的到期",
                           "first_expiry_on_or_after": "当天或之后第一个到期"})
        L += ["", "原文："]
        L += [f"- {r.ticker} {r.event_date}（{r.source_kind}，存档 `{r.archive}`，sha256 {r.sha256[:12]}…）：\"{r.quote}\"" for r in w.itertuples()]
    else:
        L += ["期内没有扫描到已排定的公司活动。"]
    nd = sched[sched.status == "存档无日期"]
    if len(nd):
        L += ["", "标题像活动公告、但存档里找不到活动日的："]
        L += [f"- {r.ticker} {r.release_date} \"{r.release_title}\"（`{r.archive}`）" for r in nd.itertuples()]
    L += ["", "各名字的来源覆盖："]
    for t in TARGETS:
        ci = rc[(rc.ticker == t) & (rc.source == "IR") & (rc.earliest_et.fillna("") != "")]
        evf = [n for n in IR_PAGES if f"_{t}_" in n and "_events" in n and (WEB_DIR / n).exists()]
        if len(ci):
            e = min(pd.Timestamp(x) for x in ci.earliest_et)
            cov = (f"IR 新闻稿列表最早一条 {e.date()}，" + ("覆盖扫描起点" if e.tz_localize(None) <= SCHED_FROM
                                                          else f"晚于扫描起点 {SCHED_FROM.date()}，此前公告的活动可能遗漏"))
        else:
            cov = "没有可解析的 IR 新闻稿列表，公司活动可能遗漏"
        parts = []
        for n in evf:
            k, kf, last = events_feed_counts(n)
            parts.append(f"`{n.split('/')[-1]}` 共 {k} 条" + (f"（最晚 {last}）" if last else "") + f"，晚于 {ASOF.date()} 的非财报活动 {kf} 条")
        cov += "；IR 活动日程：" + ("、".join(parts) if parts else "无")
        L.append(f"- {t}：{cov}。")
    g = news[news.title.fillna("").str.contains(SCHED_NEWS_RE) | news.description.fillna("").str.contains(SCHED_NEWS_RE)] if len(news) else news
    L += ["", f"对照：Yahoo、Nasdaq 新闻索引（`raw/web/feeds/`）里标题或摘要提到投资者日、分析师日的条目 {len(g)} 条"
          + ("：" + "；".join(f"{r.ticker} {str(r.pub_utc)[:10]} \"{r.title}\"（{r.feed}）" for r in g.itertuples()) if len(g) else "")
          + "。新闻索引只作对照，不作确认来源。", ""]
    return L


def write_report(ctx: dict) -> str:
    px_chk, ov_S, ov_D, ov_info, rate_chk, cal_chk = ctx["px_chk"], ctx["ov_S"], ctx["ov_D"], ctx["ov_info"], ctx["rate"], ctx["cal"]
    qc, ivs, nxt, ch, ev, pos, ann, divc, extra = (ctx[k] for k in ["qc", "ivs", "nxt", "changes", "events", "pos", "ann", "div_changes", "extra"])
    wm = web_manifest()
    L = [f"# cc14-sell 数据刷新：{ASOF.date()} 收盘", "",
         f"规格：`research/cc14/sell/SPEC.md` §1。生成：`src/cc14/sell/refresh.py build`（{ctx['run_at']} UTC）。本文全部数字由脚本从下列文件读出。",
         f"研究用，不下单；股票价格基准为 {ASOF.date()} 常规交易收盘。期权来源、采集时间及是否提供逐档报时见链质量表与最终行动卡，不以标的收盘时间冒充期权报价时间。", ""]
    if qc.quote_source.eq('yfinance').any():
        L += ['本期使用雅虎财经周末期权快照，缺逐档买卖报价时刻；原来源访问失败已保留。与上期源不同，波动率和价差变动不能全部归因于市场，开盘后须实时复核。', '']
    # ---- 0
    n_ok = int(qc.S_match.sum())
    conf = nxt[nxt.status == "scheduled"].ticker.tolist()
    est = nxt[nxt.status == "estimated"].ticker.tolist()
    big = ev[ev.type == "price_move_1d"].dropna(subset=["value"])
    big = big[big.value.abs() >= MOVE_DAILY_MIN]
    L += ["## 0. 摘要", "",
          f"- 价格：{px_chk['n_tickers']} 只（目标 {NAMES_ZH}、同业池其余 {len([t for t in C.PEERS if t not in TARGETS])} 只、SPY）到 {ASOF.date()}，共 {px_chk['n_rows']:,} 行；"
          f"末日不是 {ASOF.date()} 的代码：{('、'.join(px_chk['tickers_not_ending_asof']) or '无')}。",
          f"- 期权链现价：{NAMES_ZH}链文件的 underlying_price 与 {ASOF.date()} close_raw 相差不超过 {CHAIN_S_TOL} 美元的有 {n_ok}/{len(qc)} 只。",
          f"- 与 `{rel(PREV_BASE / 'prices_daily.csv')}` 的重叠（到 {PREV_ASOF.date()}，{ov_info['n_overlap_rows']:,} 行）：逐格修订 {ov_info['n_revised_cells']} 格，"
          f"涉及 {ov_info['n_revised_tickers']} 只；adj_close 整段等比重算的：{('、'.join(ov_info['uniform_rescale_tickers']) or '无')}；"
          f"只在旧文件有的行 {ov_info['n_only_old']}，只在新文件有的行 {ov_info['n_only_new']}。",
          (f"- 财报：MU 已于 {ev[(ev.ticker == 'MU') & (ev.type == 'earnings_reported')].date.iloc[0]} 盘后公布；" if not WEEKLY else
           f"- 财报：窗口内{NAMES_ZH}都没有公布财报；")
          + f"下一次财报日已由公司公告确认的：{('、'.join(conf) or '无')}；"
          f"其余 {len(est)} 只仍为估计（截至 {ASOF.date()} 未见公司公告）。",
          f"- 单日 |收益| ≥ {MOVE_DAILY_MIN:.0%} 的：" + ("；".join(f"{r.ticker} {r.date} {_p(r.value)}" for r in big.itertuples()) or "无") + "。",
          f"- 已排定的公司活动（{ASOF.date()} 之后到 {SCHED_HORIZON.date()}，不含财报）：" + ("；".join(
              f"{r.ticker} {r.event_date} {SCHED_TYPES[r.type]}" for r in ctx["sched"][ctx["sched"].status == "在期内"].itertuples()) or "无")
          + "（见 4.8）。",
          ""]
    # ---- 1
    L += ["## 1. 文件", "", "| 文件 | 内容 |", "|---|---|",
          f"| `{rel(BASE / 'prices_daily.csv')}` | 日价格，格式同 `data/cc14/prices_daily.csv` |",
          f"| `{rel(BASE / 'dtb3_daily.csv')}` | ^IRX 贴现率，格式同 `data/aux/dtb3_daily.csv` |",
          f"| `{rel(BASE / 'trading_calendar.csv')}`、`{rel(BASE / 'ticker_meta.csv')}` | 上一期文件复制（日历已覆盖到 {cal_chk['calendar_last']}） |",
          f"| `{rel(BASE / 'earnings_dates.csv')}` | 财报日，{NAMES_ZH}在 {PREV_ASOF.date()} 之后的行按 {ASOF.date()} 时点重定 |",
          f"| `{rel(BASE / 'dividends.csv')}` | 股息，{'MU 新宣告；' if not WEEKLY else ''}窗口内除息的按 yfinance 核对 |",
          f"| `{rel(BASE / 'event_calendar.csv')}` | {NAMES_ZH}的财报、除息、CBRS 解禁、已排定的公司活动（投资者日、投资者会议）与市场日程 |",
          f"| `{rel(BASE / 'positions.csv')}` | 13F 股数不变，S_asof = {ASOF.date()} close_raw |",
          f"| `{rel(OUT / f'changes_since_{P}.csv')}` | 逐名变化 |",
          f"| `{rel(OUT / f'events_since_{P}.csv')}` | 事件与来源摘录 |",
          f"| `{rel(OUT / 'next_earnings.csv')}` | 下一次财报日与确认状态 |",
          f"| `{rel(OUT / 'chain_qc.csv')}` | 期权链质检 |",
          f"| `{rel(OUT / 'company_releases.csv')}`、`{rel(OUT / 'company_release_sources.csv')}` | 公司新闻稿（{ANN_FROM.date()} 起，标出窗口内的）与各来源覆盖的时间段 |",
          f"| `{rel(OUT / 'scheduled_company_events.csv')}` | 已排定的公司活动扫描（{SCHED_FROM.date()} 起发布的公司新闻稿与 IR 活动日程，含已过与无日期的） |",
          f"| `{rel(OUT / 'sec_filings_window.csv')}` | {NAMES_ZH} {PS} 起的 SEC 申报与受理时间（EDGAR 头文件，美东）及窗口归属 |",
          f"| `{rel(OUT / 'cbrs_lockup_schedule.csv')}` | CBRS 招股书分批解禁表逐行解析 |",
          f"| `{rel(OUT / 'iv30_compare.csv')}` | {PS} 与 {AS} 的 ATM IV30（同一函数 vol.chain_iv30） |",
          f"| `{rel(OUT / 'price_overlap_summary.csv')}`、`{rel(OUT / 'price_overlap_diffs.csv')}` | 与 {PS} 价格文件的重叠比较 |",
          f"| `{rel(RAW)}/` | 原始存档：yf、yf_events、sec、web（各自带清单） |",
          f"| `{rel(OUT / 'run_manifest.json')}` | 运行清单（输入与代码 sha256、参数、时间） |", ""]
    # ---- 2
    L += ["## 2. 核对", "", "### 2.1 期权链现价与收盘价", ""]
    q2 = qc.assign(S_diff_s=qc.S_diff.map(lambda x: f"{x:+.4f}"), ok=qc.S_match.map({True: "一致", False: "不一致"}))
    L += md_table(q2, {"ticker": "名字", "underlying_price": "链 underlying_price", "close_raw_asof": f"{ASOF.date()} close_raw",
                       "S_diff_s": "差（美元）", "ok": "核对", "cboe_last_trade_time": "Cboe 最后成交时间", "quote_time_max": "报价时间（最晚）"})
    L += ["", f"### 2.2 与 {PS} 价格文件的重叠", ""]
    if len(ov_D):
        agg = ov_D.groupby(["ticker", "field"]).agg(n=("date", "size"), first=("date", "min"), last=("date", "max"),
                                                    max_rel=("rel_diff", lambda x: float(np.nanmax(np.abs(x))))).reset_index()
        agg["max_rel"] = agg.max_rel.map(lambda x: f"{x:.2e}")
        L += ["逐格修订（不含 adj_close 整段等比重算）：", ""] + md_table(agg, {"ticker": "代码", "field": "字段", "n": "格数", "first": "最早",
                                                                          "last": "最晚", "max_rel": "最大相对差"})
    else:
        L += ["逐格修订：无。"]
    un = ov_S[ov_S.uniform_rescale]
    if len(un):
        L += ["", "adj_close 整段等比重算（Yahoo 在新除息后重算复权，比例 = 新/旧）：" +
              "；".join(f"{r.ticker} {r.n_diff} 格（比例 − 1 = {r.rescale_ratio - 1:+.1e}）" for r in un.itertuples()) +
              "。这些差在 1e-6 量级以下，不影响收益计算。"]
    L += ["", f"### 2.3 日历与利率", "",
          f"- 窗口内交易日：{'、'.join(cal_chk['sessions_in_window'])}；价格与日历不一致的代码：" +
          ("；".join(f"{m['ticker']} 缺 {m['missing_sessions']} 多 {m['extra_dates']}" for m in cal_chk["price_session_mismatch"]) or "无") + "。",
          f"- ^IRX：{rate_chk['rows']} 行，末日 {rate_chk['last']}，贴现率 {rate_chk['rate_pct_asof']:.3f}%；与 `data/aux/dtb3_daily.csv`（cc14 原文件，到 09-25）重叠 "
          f"{rate_chk['overlap_rows']} 行，差 > 1e-6 的 {rate_chk['overlap_n_diff_gt_1e-6']} 行（最大差 {rate_chk['overlap_max_abs_diff']:.2e}）。", ""]
    # ---- 3
    nref = int(ivs.check_prev_matches_ref.notna().sum())
    nok = int((ivs.check_prev_matches_ref == True).sum())  # noqa: E712
    L += [f"## 3. 逐名变化（{PS} → {AS}）", "",
          "IV30 为平值隐含波动按总方差插值到 30 天（`vol.chain_iv30`，与 `research/cc14/vol/sigma_current.csv` 同一函数）；"
          f"剔除财报 IV30 去掉下一次财报的事件方差。{PS} 一列由同一函数在上一期的文件与链上重算，与 `{ivs.check_ref.iloc[0]}` 一致的 "
          f"{nok}/{nref} 只"
          + ("（sigma_current.csv 只有十四只）；" + "、".join(ADDED) + " 的 09-25 链为 "
             + "、".join(f"`{x}`" for x in ivs[ivs.ticker.isin(ADDED)][f"chain_{P}"])
             + "（09-25 收盘后的快照，cc14 对 MU、INTC、NBIS、LITE、CBRS 也用同一目录的 09-27 文件），链 underlying_price 相对 09-25 close_raw 偏离 "
             + "、".join(f"{r.ticker} {getattr(r, f'S_dev_{P}'):+.2%}" for r in ivs[ivs.ticker.isin(ADDED)].itertuples())
             + "（chain_iv30 用 close_raw 定远期，偏离只作核对）。" if not WEEKLY else "（上一期发布表，存档于上一期的 archive 目录）。"), ""]
    c3 = ch.assign(S0=ch[f"S_{P}"].map(lambda x: _n(x)), S1=ch[f"S_{A}"].map(lambda x: _n(x)), r=ch.ret_close_raw.map(_p),
                   iv0=ch[f"iv30_raw_{P}"].map(_v), iv1=ch[f"iv30_raw_{A}"].map(_v), div=ch.d_iv30_raw_pts.map(lambda x: f"{x:+.2f}"),
                   ex=[f"{_v(a)} → {_v(b)}" for a, b in zip(ch[f"iv30_ex_{P}"], ch[f"iv30_ex_{A}"])],
                   earn=[f"{a}（{s0}）→ {b}（{s1}，{tm}）" for a, s0, b, s1, tm in zip(ch[f"next_earn_{P}"], ch[f"status_{P}"], ch[f"next_earn_{A}"],
                                                                                     ch[f"status_{A}"], ch[f"timing_{A}"])],
                   dv=[f"{d}（{s}）" if d else "无" for d, s in zip(ch[f"next_exdiv_{A}"], ch.next_exdiv_status)])
    L += md_table(c3, {"ticker": "名字", "S0": f"S {PS}", "S1": f"S {AS}", "r": "收益", "iv0": f"IV30 {PS}", "iv1": f"IV30 {AS}",
                       "div": "变化（点）", "ex": "剔除财报 IV30", "earn": f"下一次财报：{PS} 记录 → {AS}", "dv": "下一次除息"})
    L += ["", f"同期 SPY 收益 {_p(float(ch.ret_spy.iloc[0]))}。Cboe 自带的 iv30 字段另列在 `iv30_compare.csv`，只作对照。", "",
          "逐名事件（详见第 4 节）：", ""]
    for t in TARGETS:
        e = ev[(ev.ticker == t) & (ev.type != "dividend_record_change")]
        e = e[~(e.type.str.startswith("lockup_release") & (pd.to_datetime(e.date, format="%Y-%m-%d", errors="coerce") < PREV_ASOF))]
        items = sorted(set(f"{d} {EV_LABEL.get(ty.split('_occurred')[0].split('_upcoming')[0], ty)}"
                           + ("（已发生）" if ty.endswith("_occurred") else "（未到）" if ty.endswith("_upcoming") else "")
                           for d, ty in zip(e.date, e.type)))
        L.append(f"- {t}：" + ("；".join(items) if items else "窗口内没有登记的事件") + "。")
    L += [""]
    # ---- 4
    L += ["## 4. 事件", ""]
    if not WEEKLY:
        mu = extra["mu"]
        mrow = ev[(ev.ticker == "MU") & (ev.type == "earnings_reported")].iloc[0]
        drow = ev[(ev.ticker == "MU") & (ev.type == "dividend_declared")].iloc[0]
        L += ["### 4.1 MU 财报", "",
              f"- {mrow.summary_zh}。来源：`{mrow.archive}`（sha256 {mrow.sha256[:12]}…），原文：\"{mrow.quote}\"",
              f"- 反应：§5 两日窗 J = ln(C[{mu['d1']}] / C[{mu['d_prev']}]) = {mu['J_2d']:+.4f}；公布后首日收益 {_p(mu['r_1d'])}。"
              f"09-25 链隐含的事件 σ_E = {mu['sigma_E_0925']:.4f}，|J| / σ_E = {abs(mu['J_2d']) / mu['sigma_E_0925']:.2f}。",
              f"- {drow.summary_zh}，每股 {drow.value} 美元。原文：\"{drow.quote}\"", ""]
    else:
        L += ["### 4.1 窗口内公布的财报", "", f"窗口内（{PS} 收盘后到 {AS} 收盘）{NAMES_ZH}都没有公布财报。", ""]
    L += [f"### 4.2 下一次财报日（{AS} 时点）", "",
          "确认只认公司公告（通讯社新闻稿原文或公司 IR 页面的存档）；没有公司公告的保留"
          + ("上一期的记录" if WEEKLY else " cc14 的估计") + f"并注明核对过的来源。yfinance 日历只作对照（{yf_events_date()} 取）。", ""]
    n2 = nxt.assign(conf=nxt.confirmed.map({True: "是", False: "否"}),
                    prev=[f"{a}（{b}）" if a else "无" for a, b in zip(nxt.prev_cc14_date, nxt.prev_cc14_status)])
    L += md_table(n2, {"ticker": "名字", "next_date": "日期", "timing": "时段", "conf": "已确认", "status": "状态", "prev": f"{PREV_LABEL} 记录",
                       "alt_date": "另一估计", "yf_calendar": "yfinance 对照"})
    ok = ann[ann.ok] if len(ann) else ann
    if WEEKLY and len(ok):
        ok = ok[pd.to_datetime(ok.date) > ASOF].drop_duplicates("ticker", keep="last")
    if len(ok):
        L += ["", "公司公告原文："]
        for a in ok.itertuples():
            d_yf = nxt.set_index("ticker").loc[a.ticker, "yf_calendar"]
            L.append(f"- {a.ticker}（{a.wire}，电头 {a.dateline}，发布 {a.pub_et[:16]} ET，存档 `{a.archive}`）：\"{a.quote.strip()}\"；"
                     f"yfinance 日历为 {d_yf}，" + ("与公告相同。" if d_yf == a.date else
                     f"比公告晚 {(pd.Timestamp(d_yf.split(',')[0]) - pd.Timestamp(a.date)).days} 天。"))
    ok_t = set(ok.ticker) if len(ok) else set()
    for r in nxt[(nxt.status == "scheduled") & ~nxt.ticker.isin(ok_t)].itertuples():
        L.append(f"- {r.ticker}：{r.source}")
    na = nxt[nxt.alt_date.fillna("").astype(str) != ""]
    if len(na):
        L += ["", f"估计日有两种估计且不同的（`next_earnings.csv` 的 alt_date、alt_method；"
                  f"\"两者之间的到期日\"指在两个日期下是否跨财报结论不同的 {AS} 链到期日，列在 expiries_between）：", ""]
    for r in na.itertuples():
        exps = [x for x in str(r.expiries_between if isinstance(r.expiries_between, str) else "").split(";") if x]
        L.append(f"- {r.ticker} 下一次财报日估计 {r.next_date}，方法为{r.est_method}；另一估计 {r.alt_date}，方法为{r.alt_method}；"
                 f"相差 {(pd.Timestamp(r.alt_date) - pd.Timestamp(r.next_date)).days:+d} 天，时段 {r.timing}。"
                 + (f"{AS} 链里落在两者之间的到期日：{'、'.join(exps)}；这些到期的合约是否跨财报取决于公司公告的日期，公告前两种情形都要算。"
                    if exps else f"两者之间没有 {AS} 链里的到期日。")
                 + (f"推算明细：{r.source}" if r.ticker == "MU" else ""))
    lead = nxt[nxt.prev_lead_days.notna()]
    L += ["", "上一季的财报日公告提前几天（公司 IR 新闻稿列表里标题为财报日公告、其后 "
              f"{ANN_LEAD_MAX_DAYS} 天内有已公布财报的最近一条；`next_earnings.csv` 的 prev_announce_*、prev_lead_days、implied_announce_date）。"
              f"按同样的提前天数推下一次公告日，用来判断\"截至 {AS} 未见公告\"是否合乎该公司自己的惯例：", ""]
    l2 = lead.assign(ld=[f"{int(x)}" for x in lead.prev_lead_days],
                     due=[("已确认" if c else ("是，但未见公告" if d is True else "否")) for c, d in zip(lead.confirmed, lead.announce_due_by_asof)])
    L += md_table(l2, {"ticker": "名字", "prev_announce_date": "上一季公告日", "prev_report_date": "上一季公布日", "ld": "提前（天）",
                       "next_date": "下一次财报日", "implied_announce_date": "按此推算的公告日", "due": f"{AS} 前应已公告"})
    nol = nxt[nxt.prev_lead_days.isna()]
    L += ["", f"\"上一季\"指 `earnings_dates.csv` 中 {AS} 及之前最近一次已公布的财报；只接受对应这一次公布的公告，"
              "对应更早季度的不采用（记为未找到）。",
          "", f"IR 新闻稿列表不含上一季财报日公告的：{'；'.join(f'{r.ticker}（最近一次公布 {r.last_reported_date}；{r.prev_announce_note}）' for r in nol.itertuples()) if len(nol) else '无'}"
              "（列表条数有限，或公司不单独发公告；TSM 用 IR 财务日历）。"
          "\"是，但未见公告\"的："
          + ("；".join(f"{r.ticker}（IR 新闻稿列表最新一条 {r.ir_latest_item}，此后发布的公告可能不在 IR 列表存档里，只靠新闻索引核对；下单前查公司公告）"
                      for r in lead[(~lead.confirmed.astype(bool)) & (lead.announce_due_by_asof == True)].itertuples()) or "无") + "。"]
    cf = ev[ev.type == "news_date_conflict"]
    for r in cf.itertuples():
        L.append(f"- {r.ticker}：{r.summary_zh}。报道原文：\"{r.quote}\"（`{r.archive}`）。")
    sch = extra["lockup_schedule"]
    L += ["", "### 4.3 CBRS 解禁与内部人申报", "",
          f"招股书（424B4，`{sch.archive.iloc[0]}`，sha256 {sch.sha256.iloc[0][:12]}…）的\"Earliest Date Available for Sale in the Public Market\"表"
          f"共 {len(sch)} 行，逐行解析如下（IPO 价 {sch.ipo_price.iloc[0]:.2f} 美元；股数为\"至多约\"，实际可售与实际卖出都可能更少）：", ""]
    s4 = sch.assign(d=[str(x.date()) if pd.notna(x) else "见下方事件行" for x in sch.date],
                    m=[f"{x:g}" if np.isfinite(x) else "剩余全部" for x in sch.shares_m],
                    cm=[f"{x:g}" if np.isfinite(x) else "" for x in sch.cum_shares_m],
                    st=["已发生" if o else "未到" for o in sch.occurred_by_asof])
    L += md_table(s4, {"row": "行", "d": "日期（6:00 a.m. ET）", "m": "至多（百万股）", "cm": "累计（百万股）", "basis": "日期依据",
                       "condition": "条件", "st": f"{AS} 时点"})
    L += ["", f"{PS} 之后的各行（含原文）："]
    for r in ev[ev.type.str.startswith("lockup_release")].itertuples():
        if pd.Timestamp(r.date) < PREV_ASOF:
            continue
        L.append(f"- {r.date}（{'已发生' if r.type.endswith('occurred') else '未到'}）：{r.summary_zh}。招股书原文：\"{r.quote}\"（`{r.archive}`）")
    ins = ev[ev.type == "insider_filings"].iloc[0]
    ci = extra["cbrs_insider"]
    L += [f"- {ins.date}：{ins.summary_zh}。Form 144 明细：{ins.quote}。窗口按 EDGAR 头文件的受理时间（美东）划分，{PS} 收盘后受理的申报 filingDate 仍为 {PS}，"
          f"所以不按 filingDate 划分。来源：SEC 申报列表（`{ins.archive}`）、各份头文件（`{rel(RAW / 'sec' / 'filings')}/CBRS_*_index-headers.html`）"
          f"与 144 原始 XML（`{rel(RAW / 'sec' / 'filings')}/CBRS_*_primary_doc.xml`）。",
          "- 窗口内 Form 4：" + ("；".join(f"{f['accession']}（受理 {f['accepted_et'][:16]} ET）" for f in ci["form4"]) or "无") + "。",
          f"- {ASOF.date()} 收盘后受理、不计入窗口：" + ("；".join(f"{f['form']} {f['accession']}（受理 {f['accepted_et'][:16]} ET）" for f in ci["after_close"]) or "无") + "。",
          f"- {AS} 收盘 {_n(float(ch.set_index('ticker').loc['CBRS', f'S_{A}']))}，{PS} 以来 {_p(float(ch.set_index('ticker').loc['CBRS', 'ret_close_raw']))}。"
          "涨跌原因见 4.4。", ""]
    L += ["### 4.4 大幅涨跌与原因", "",
          f"列出窗口内单日 |收益| ≥ {MOVE_DAILY_MIN:.0%} 的、{'CBRS 每一日、' if not WEEKLY else ''}以及累计 |收益| ≥ {MOVE_CUM_MIN:.0%} 的。原因只写来源原文支持的事实，"
          "查不到的写\"未找到\"。新闻来源是公开页面，存档在 `raw/web/articles/`。", ""]
    mv = ev[ev.type.isin(["price_move_1d", "price_move_cum"])]
    for (t, d), g in mv.groupby(["ticker", "date"], sort=False):
        r0 = g.iloc[0]
        L.append(f"- **{t} {d}** {_p(float(r0.value))}：{r0.summary_zh}。")
        for r in g.itertuples():
            if r.quote:
                L.append(f"  - 原文：\"{r.quote}\"（`{r.archive}`）")
    L += ["", "### 4.5 窗口内的其他 SEC 申报（8-K、6-K、S-4/A 等）", "",
          f"窗口为 {WIN_START_ET:%Y-%m-%d %H:%M} ET 之后到 {WIN_END_ET:%Y-%m-%d %H:%M} ET，按 EDGAR 头文件的受理时间。", ""]
    for r in ev[ev.type.str.startswith("sec_") & (ev.type != "sec_after_close")].itertuples():
        L.append(f"- {r.ticker} {r.date} {r.summary_zh}：\"{r.quote[:600]}\"（`{r.archive}`）")
    ic = extra["insider_counts"]
    icw = ic[ic.part == "in"].merge(ic[ic.part == "after"], on="ticker", suffixes=("", "_after"))
    icw = icw[(icw[["n_144", "n_form4", "n_144_after", "n_form4_after"]].sum(axis=1)) > 0]
    L += ["", f"{NAMES_ZH}的 Form 144 与 Form 4 份数（窗口内；另列 {AS} 收盘后受理的）：", ""]
    L += md_table(icw, {"ticker": "名字", "n_144": "144（窗口内）", "n_form4": "Form 4（窗口内）", "n_144_after": "144（收盘后）",
                        "n_form4_after": "Form 4（收盘后）"})
    L += ["", f"{ASOF.date()} 收盘后受理、不计入窗口的申报："]
    L += [f"- {r.ticker} {r.summary_zh}（`{r.archive}`）" for r in ev[ev.type == "sec_after_close"].itertuples()] or ["- 无。"]
    L += ["", "### 4.6 股息记录的变化", ""]
    L += [f"- {c['ticker']}：{c['change']}，原除息日 {c['old_ex_date'] or '无'}，新除息日 {c['new_ex_date'] or '无'}，金额 {c['amount']}。" for c in divc] or ["- 无。"]
    rd, rc = ctx["rel_df"], ctx["rel_cov"]
    L += ["", "### 4.7 窗口内的公司新闻稿", "",
          f"来源：公司 IR 的新闻稿列表（`raw/web/ir/ir_<代码>_news.*`，NBIS 为 newsroom 页，只有日期），以及 Yahoo、Nasdaq 新闻索引里以电头开头、"
          f"电头后紧接本公司名称或代码的条目；两者按标题合并。窗口同 4.5（{WIN_START_ET:%Y-%m-%d %H:%M} ET 之后到 {WIN_END_ET:%Y-%m-%d %H:%M} ET；"
          f"只有日期的按 {SD.d(PREV_ASOF + pd.Timedelta(days=1))} 到 {AS}）。全表（含窗口外与第三方电头条目）在 `company_releases.csv`。", ""]
    for t in TARGETS:
        w = rd[(rd.ticker == t) & rd.in_window & rd.company_release]
        ci = rc[(rc.ticker == t) & (rc.source == "IR")]
        ci_ok = bool(ci.covers_window_start.any())
        cf = rc[(rc.ticker == t) & (rc.source == "feed")]
        cov = ("IR 列表覆盖窗口起点" if ci_ok else ("IR 列表最早一条 " + ci.earliest_et.iloc[0][:16] + " ET，晚于窗口起点" if len(ci) and ci.earliest_et.iloc[0]
                                                  else "没有 IR 列表"))
        if not ci_ok:
            fe = [x[:16] for x in cf.earliest_et if x]
            cov += ("；新闻索引覆盖窗口起点" if cf.covers_window_start.any() else
                    ("；新闻索引最早一条 " + min(fe) + " ET，此前的窗口段可能有遗漏" if fe else "；没有新闻索引，窗口内可能有遗漏"))
        items = [f"{r.date}{' ' + r.pub_et[11:16] + ' ET' if r.time_known else ''} \"{r.title}\"" + ("（财报日公告）" if r.earnings_date_announcement else "")
                 for r in w.itertuples()]
        L.append(f"- {t}（{cov}）：" + ("；".join(items) if items else "无") + "。")
    third = rd[rd.in_window & ~rd.company_release]
    L += [f"- 第三方电头条目（不计入）：" + ("；".join(f"{r.ticker} {r.date} \"{r.title}\"" for r in third.itertuples()) or "无") + "。"]
    L += [""]
    L += sched_section(ctx["sched"], rc, ctx["news"])
    # ---- 5
    L += [f"## 5. 持仓（13F 股数，S = {AS} close_raw）", ""]
    p5 = pos.assign(S=pos.S_asof.map(lambda x: _n(x)), val=pos.value_asof_usd.map(lambda x: _n(x, 0)), bp=pos.bp_13f_total.map(lambda x: _n(x, 1)),
                    tr=[f"{a} → {b}" for a, b in zip(pos.tier_prev, pos.tier_prelim)])
    L += md_table(p5, {"ticker": "名字", "shares_13f": "13F 股数", "S": "S", "val": "市值（美元）", "bp": "占 13F 总额（bp）",
                       "contracts_20pct": "20% 张数", "contracts_30pct": "30% 张数", "tr": f"分层 {PS} → {AS}"})
    L += ["", f"bp 的分子是 {AS} 市值、分母是 13F（2026-06-30）申报总额，两者日期不同，只作量级参考（同 cc14 §0.1）。", ""]
    # ---- 6
    L += [f"## 6. 期权链质检（{AS}，call，K ≥ S，DTE 7 到 110）", ""]
    q6 = qc.assign(sp=qc.cand_spread_pct_median.map(_v), oi=qc.cand_oi_sum.map(lambda x: _n(x, 0)),
                   csp=qc.core_spread_pct_median.map(_v), coi=qc.core_oi_median.map(lambda x: _n(x, 0)))
    L += md_table(q6, {"ticker": "名字", "rows": "行数", "n_expiries": "到期数", "n_rows_expiry_le_asof": "当日到期行", "cand_calls_otm_dte7_110": "候选",
                       "cand_bid_pos": "bid>0", "cand_crossed": "倒挂", "cand_iv0_bidpos": "bid>0 而 IV 为 0", "sp": "价差中位（占 mid）",
                       "oi": "OI 合计", "cand_n_monthly_expiries": "标准月度到期数", "core_n": "主区合约数", "csp": "主区价差中位",
                       "coi": "主区 OI 中位"})
    L += ["", f"\"当日到期行\"是 {ASOF.date()} 当天到期的合约（链里仍有报价），不进入候选。主区 = DTE {QC_CORE['dte'][0]} 到 {QC_CORE['dte'][1]}、"
          f"delta {QC_CORE['delta'][0]:.2f} 到 {QC_CORE['delta'][1]:.2f} 且 bid > 0 的 call。"]
    for r in qc[qc.core_n == 0].itertuples():
        L.append(f"{r.ticker} 在 DTE {QC_CORE['dte'][0]} 到 {QC_CORE['dte'][1]} 内有报价的 call 最高行权价只到现价的 {r.dte25_70_max_K_over_S:.3f} 倍，"
                 f"最低 delta {r.dte25_70_min_delta:.3f}，主区没有合约（链在现价上方的行权价不全）。")
    for r in qc.itertuples():
        roots = json.loads(r.roots_seen)
        other = {k: v for k, v in roots.items() if k != r.ticker}
        if other:
            L.append(f"{r.ticker} 的原始 JSON 里另有根代码 {other}（调整后合约，交割物不是 100 股），抓取时已剔除，链文件只含 {r.ticker}。")
    L += [""]
    # ---- 7
    fails = wm.get("failed_fetches", [])
    seen = {}
    for f in fails:
        if wm["files"].get(f["rel"], {}).get("error"):      # 后来重试取回的不算
            seen[f["rel"]] = f
    L += ["## 7. 未取回与局限", ""]
    L += [f"- 未取回（只登记，不绕过）：{len(seen)} 个页面。" + "；".join(f"`{f['url']}` {f.get('error', '')}" for f in seen.values())]
    L += [f"- yfinance：{YF_NOTE}。",
          "- SEC：User-Agent 邮箱只由 `src/cc_overvalued/options/sec_client.py` 从 `config/sec_contact.local` 读取，存档目录在运行时改指到本任务的 `raw/sec/`，输出里不含邮箱。",
          f"- SEC 受理时间：submissions JSON 的 acceptanceDateTime 带 Z 后缀，与 EDGAR 头文件的 ACCEPTANCE-DATETIME（美东）相比，"
          + "；".join(f"差 {h:+g} 小时 {n} 份" for h, n in ctx["sec_offsets"].items())
          + "，不是一致的 UTC，所以窗口一律按头文件划分。",
          f"- 其他网站：UA 为 \"{WEB_UA}\"，两次请求间隔 ≥ {WEB_MIN_INTERVAL:.0f} 秒；Yahoo Finance、Nasdaq 的 RSS 只作新闻索引，原因只从存档原文摘录。",
          *[f"- GOOGL 没有可解析的 IR 新闻稿列表：abc.xyz 投资者新闻页的正文由脚本加载，静态 HTML（`{rel(WEB_DIR / GOOGL_IR_STATIC)}`）"
            f"里只有 {len(g)} 个日期，最新 {max(g).date()}；GOOGL 窗口内的公司新闻稿与财报日公告只靠 Yahoo、Nasdaq 新闻索引核对。"
            for g in ([[parse_date_str(x.group(0)) for x in DATE_RE.finditer(html_text((WEB_DIR / GOOGL_IR_STATIC).read_bytes()))]]
                      if (WEB_DIR / GOOGL_IR_STATIC).exists() else [])
            if (WEB_DIR / GOOGL_IR_STATIC).exists() and not (WEB_DIR / GOOGL_IR_LIST).exists() and g],
          "- 财报日为\"估计\"的名字，下单前须再查公司公告；CBRS 锁定期结束日依赖其三季报日，三季报日公布后须重算。",
          "- 期权链为 Cboe 延迟报价的收盘快照，下单前用 IB 实时报价重核。", ""]
    L += ["## 8. 复算", "", "```",
          "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py fetch-prices   # 已有完整存档则不抓",
          "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py fetch-events   # 缓存优先",
          "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py build          # 不联网",
          "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_refresh.py",
          "```", ""]
    return "\n".join(L)


# ================================================================== 运行清单与总流程
CODE_FILES = ["src/cc14/sell/refresh.py", "src/cc14/sell/data.py", "src/cc14/data/fetch_prices.py", "src/cc14/model/common.py",
              "src/cc14/model/vol.py", "src/cc14/model/core.py", "src/cc14/rich/signals.py", "src/cc_overvalued/options/sec_client.py",
              "src/cc14/data/build_events.py"]


def build() -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    BASE.mkdir(parents=True, exist_ok=True)
    yfd = latest_yf_dir()
    if yfd is None:
        raise SystemExit("没有完整的 yfinance 存档；先运行 fetch-prices")
    run_at = now_utc()
    px, px_chk = build_prices(yfd)
    ov_S, ov_D, ov_info = overlap_compare(px)
    rate_chk = build_rate(yfd)
    cal_chk = build_calendar_meta(px)
    news = news_index()
    ann = announcements(news)
    mu = mu_8k() if not WEEKLY else None
    E, nxt = build_earnings(ann, mu)
    nxt = announce_lead(E, nxt)
    divs, div_changes = build_dividends(yfd, mu, E)
    pos = build_positions(px)
    qc = chain_qc(px)
    ivs = iv30_both()
    rel_df, rel_cov = company_releases(news)
    events, extra = build_events(px, ann, mu, ivs, div_changes, rel_df)
    sched = scheduled_events()
    evcal = build_event_calendar(nxt, divs, sched, extra["lockup_schedule"])
    changes = build_changes(px, ivs, nxt, divs, pos, events)
    # 写出
    ov_S.to_csv(OUT / "price_overlap_summary.csv", index=False)
    ov_D.to_csv(OUT / "price_overlap_diffs.csv", index=False)
    qc.to_csv(OUT / "chain_qc.csv", index=False)
    ivs.to_csv(OUT / "iv30_compare.csv", index=False)
    nxt.to_csv(OUT / "next_earnings.csv", index=False)
    events.to_csv(OUT / f"events_since_{P}.csv", index=False)
    changes.to_csv(OUT / f"changes_since_{P}.csv", index=False)
    news.to_csv(OUT / "news_index.csv", index=False)
    rel_df.to_csv(OUT / "company_releases.csv", index=False)
    rel_cov.to_csv(OUT / "company_release_sources.csv", index=False)
    sched.to_csv(OUT / "scheduled_company_events.csv", index=False)
    (ann if len(ann) else pd.DataFrame()).to_csv(OUT / "earnings_announcements.csv", index=False)
    sa = pd.concat([sec_accept(sec_subs(t)) for t in TARGETS], ignore_index=True)
    sec_offsets = {float(k): int(v) for k, v in sa.json_minus_header_h.round(2).value_counts().sort_index().items()}
    sa[["ticker", "form", "accessionNumber", "filingDate", "acceptanceDateTime", "accepted_et", "json_minus_header_h", "part",
        "header_file"]].to_csv(OUT / "sec_filings_window.csv", index=False)
    extra["lockup_schedule"].to_csv(OUT / "cbrs_lockup_schedule.csv", index=False)
    ctx = dict(sec_offsets=sec_offsets, px_chk=px_chk, ov_S=ov_S, ov_D=ov_D, ov_info=ov_info, rate=rate_chk, cal=cal_chk, qc=qc, ivs=ivs, nxt=nxt,
               changes=changes, events=events, pos=pos, ann=ann, div_changes=div_changes, extra=extra, run_at=run_at,
               rel_df=rel_df, rel_cov=rel_cov, sched=sched, news=news)
    (OUT / "REFRESH.md").write_text(write_report(ctx), encoding="utf-8")
    # 清单
    raw_mans = {rel(p): sha256(p) for p in [yfd / "_manifest.json", RAW / "yf_events" / "_manifest.json", RAW / "sec" / "_manifest.json",
                                           WEB_MANIFEST] if p.exists()}
    ref = [PREV_ARCH / "data" / "iv30_compare.csv", PREV_ARCH / "data" / "next_earnings.csv"] if WEEKLY else \
        [C.RESEARCH / "vol" / "sigma_current.csv"]
    inputs = {rel(p): sha256(p) for p in [PREV_BASE / "prices_daily.csv", PREV_BASE / "earnings_dates.csv", PREV_BASE / "dividends.csv",
                                          PREV_BASE / "positions.csv", PREV_BASE / "event_calendar.csv", PREV_BASE / "trading_calendar.csv",
                                          PREV_BASE / "ticker_meta.csv", ROOT / "data" / "aux" / "dtb3_daily.csv",
                                          *ref, C.RESEARCH / "facts" / "event_risks.csv",
                                          CHAIN_DIR / "_fetch_log.json", CHAIN_DIR_PREV / "_fetch_log.json"]}
    inputs.update({rel(CHAIN_DIR / f"{t}.parquet"): sha256(CHAIN_DIR / f"{t}.parquet") for t in TARGETS})
    inputs.update({rel(p): sha256(p) for p in sorted(set(SD.PREV_CHAIN_PATHS.values()))})
    inputs[rel(F13)] = sha256(F13)
    if SD.TRANSACTION_REVIEW.exists():
        inputs[rel(SD.TRANSACTION_REVIEW)] = sha256(SD.TRANSACTION_REVIEW)
    outs = sorted([p for p in BASE.glob("*.csv")] + [p for p in OUT.glob("*.csv")] + [OUT / "REFRESH.md"])
    man = {"schema": "cc14-sell-refresh-manifest/1", "run_at_utc": run_at, "finished_at_utc": now_utc(),
           "spec": {"path": "research/cc14/sell/SPEC.md", "sha256": sha256(ROOT / "research/cc14/sell/SPEC.md"), "section": "§1"},
           "python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
           "params": {"asof": str(ASOF.date()), "prev_asof": str(PREV_ASOF.date()), "window": [str(WINDOW[0].date()), str(WINDOW[1].date())],
                      "event_window_et": [str(WIN_START_ET), str(WIN_END_ET)], "sec_time_source": "EDGAR index-headers ACCEPTANCE-DATETIME (ET)",
                      "price_start": PRICE_START, "targets": TARGETS, "added_v02": ADDED, "out_tickers": OUT_TICKERS,
                      "div_lag_spread_max": DIV_LAG_SPREAD_MAX, "rate_ticker": RATE_TICKER,
                      "price_tol_abs": PRICE_TOL_ABS, "chain_s_tol": CHAIN_S_TOL, "move_daily_min": MOVE_DAILY_MIN,
                      "move_cum_min": MOVE_CUM_MIN, "qc_dte": list(QC_DTE),
                      "sched_from": str(SCHED_FROM.date()), "sched_horizon": str(SCHED_HORIZON.date()), "web_ua": WEB_UA, "yf_note": YF_NOTE},
           "code": {f: sha256(ROOT / f) for f in CODE_FILES},
           "inputs": inputs, "raw_archives": {"yf_dir": rel(yfd), "manifests": raw_mans},
           "outputs": {rel(p): sha256(p) for p in outs},
           "checks": {"prices": px_chk, "overlap": ov_info, "rate": rate_chk, "calendar": cal_chk,
                      "chain_S_match": {r.ticker: bool(r.S_match) for r in qc.itertuples()},
                      "iv30_prev_matches_ref": {r.ticker: r.check_prev_matches_ref for r in ivs.itertuples()},
                      "sec_json_minus_header_hours": sec_offsets,
                      "cbrs_insider": {k: v for k, v in extra["cbrs_insider"].items() if k != "filings_144"},
                      "announcements_ok": ann[ann.ok].ticker.tolist() if len(ann) else [],
                      "announcements_failed": ann[~ann.ok][["ticker", "why"]].to_dict("records") if len(ann) else []}}
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"[build] 完成：{rel(OUT / 'REFRESH.md')}")
    return man


# ================================================================== CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch-prices", "fetch-events", "fetch-releases", "build", "all"])
    a = ap.parse_args(argv)
    if a.cmd == "fetch-releases":           # 只补取已排定活动扫描所需的新闻稿正文页（fetch-events 也会做）
        man = _web_manifest()
        fetch_release_bodies(man)
        WEB_MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if a.cmd in ("fetch-prices", "all"):
        fetch_prices()
    if a.cmd in ("fetch-events", "all"):
        fetch_events()
    if a.cmd in ("build", "all"):
        build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
