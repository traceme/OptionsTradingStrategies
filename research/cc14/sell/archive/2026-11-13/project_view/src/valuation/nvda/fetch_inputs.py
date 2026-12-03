"""NVDA 估值（2026-09-28）输入抓取。

把一手与供应商数据存成快照，供 build_*.py 复算：
  inputs/sec    SEC 申报原文（htm + 转成的 txt）与 XBRL companyfacts
  inputs/yf     yfinance：一致预期、预期修正、目标价、评级、财报、行情（NVDA、同业、ETF）
  inputs/macro  FRED：美债收益率
每个文件的来源、取回时间（UTC）、字节数与 sha256 记入 inputs/MANIFEST.json。
已存在的文件不覆盖（加 --refresh 才重抓），复算时输入不漂移。

SEC 请求头用占位联系方式（SEC 要求声明 User-Agent，不使用任何个人邮箱）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/valuation/nvda/fetch_inputs.py [--refresh]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "research/valuation/nvda_2026-09-28/inputs"
UA = {"User-Agent": "nvda-valuation-research research@example.com"}
CIK = "0001045810"
EDGAR = "https://www.sec.gov/Archives/edgar/data/1045810"

# 财报 8-K（新闻稿 + CFO 解读）：Q3 FY25 … Q2 FY27，共 8 个季度
EARNINGS_8K = {
    "q3fy25": "000104581024000315",
    "q4fy25": "000104581025000021",
    "q1fy26": "000104581025000115",
    "q2fy26": "000104581025000207",
    "q3fy26": "000104581025000228",
    "q4fy26": "000104581026000019",
    "q1fy27": "000104581026000051",
    "q2fy27": "000104581026000073",
}
# 其他申报：(本地名, accession, 文件名；None = 主文件)
OTHER_FILINGS = [
    ("10q_q2fy27", "000104581026000075", "nvda-20260726.htm"),
    ("10q_q1fy27", "000104581026000052", "nvda-20260426.htm"),
    ("10k_fy26", "000104581026000021", "nvda-20260125.htm"),
    ("8k_20260902_huggingface", "000104581026000078", "nvda-20260902.htm"),
    ("8k_20260817", "000104581026000069", "nvda-20260817.htm"),
    ("8k_20260817_ex", "000104581026000069", "sbeoainvidia-portsrelease.htm"),
    ("8k_20260618_notes", "000119312526275783", "d48176d8k.htm"),
]
TICKERS_EQ = ["NVDA", "AMD", "AVGO", "TSM", "MU", "MRVL", "ARM", "ASML", "GOOGL", "MSFT"]
TICKERS_ETF = ["SOXX", "SMH", "SPY", "QQQ"]
HIST_TICKERS = ["NVDA", "SPY", "SOXX", "SMH", "QQQ", "^GSPC", "TWD=X", "EURUSD=X"]
FRED_SERIES = ["DGS10", "DGS30", "DFII10", "T10YIE"]

manifest: dict[str, dict] = {}


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def record(p: Path, source: str, note: str = "") -> None:
    manifest[str(p.relative_to(OUT))] = {
        "source": source,
        "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "bytes": p.stat().st_size,
        "sha256": sha256(p),
        "note": note,
    }


def keep(p: Path, refresh: bool) -> bool:
    """文件已存在且不刷新：沿用旧快照（manifest 条目保留旧取回时间）。"""
    return p.exists() and not refresh


def html_to_text(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        cells = [c for c in cells if c]
        tr.replace_with(soup.new_string("\n" + " | ".join(cells) + "\n"))
    txt = soup.get_text("\n")
    return re.sub(r"\n\s*\n+", "\n", txt)


def sec_get(url: str) -> requests.Response:
    r = requests.get(url, headers=UA, timeout=60)
    r.raise_for_status()
    time.sleep(0.2)  # SEC 限速 10 次/秒
    return r


def fetch_sec(refresh: bool) -> None:
    d = OUT / "sec"
    d.mkdir(parents=True, exist_ok=True)
    for name, url in [
        (f"companyfacts_CIK{CIK}.json", f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json"),
        (f"submissions_CIK{CIK}.json", f"https://data.sec.gov/submissions/CIK{CIK}.json"),
    ]:
        p = d / name
        if not keep(p, refresh):
            p.write_bytes(sec_get(url).content)
            record(p, url)

    def save_doc(local: str, acc: str, fname: str) -> None:
        url = f"{EDGAR}/{acc}/{fname}"
        ph, pt = d / f"{local}.htm", d / f"{local}.txt"
        if keep(ph, refresh) and pt.exists():
            return
        ph.write_bytes(sec_get(url).content)
        record(ph, url)
        pt.write_text(html_to_text(ph.read_text(encoding="utf-8", errors="ignore")))
        record(pt, url, "由同名 .htm 转成文本；表格行以 ' | ' 连接")

    for q, acc in EARNINGS_8K.items():
        idx = sec_get(f"{EDGAR}/{acc}/index.json").json()
        names = [it["name"] for it in idx["directory"]["item"] if it["name"].endswith(".htm")]
        # 新闻稿与 CFO 解读是 EX-99.1 / EX-99.2；主 8-K 文件名以 nvda- 开头，R*.htm 是 XBRL 视图
        ex = [n for n in names if not n.startswith(("nvda-", "R")) and "index" not in n]
        for n in ex:
            kind = "cfo" if "cfo" in n.lower() else ("pr" if re.search(r"pr\.htm$|press", n.lower()) else "ex")
            save_doc(f"{q}_{kind}", acc, n)
    for local, acc, fname in OTHER_FILINGS:
        save_doc(local, acc, fname)


def fetch_cashflow_sections(refresh: bool) -> None:
    """2015-11 至 2023-06 的 10-K/10-Q 只存现金流量表片段（资本开支在 XBRL 里有缺口：
    部分年报与 FY2023 Q1/Q2 用了公司自定义 tag，companyfacts 不收录）。全文只记 sha256，不落盘。"""
    d = OUT / "sec/cf"
    d.mkdir(parents=True, exist_ok=True)
    p1 = OUT / "sec/submissions_CIK0001045810-001.json"
    if not keep(p1, refresh):
        url = "https://data.sec.gov/submissions/CIK0001045810-submissions-001.json"
        p1.write_bytes(sec_get(url).content)
        record(p1, url)
    rows = []
    for p in (OUT / f"sec/submissions_CIK{CIK}.json", p1):
        s = json.loads(p.read_text())
        r = s["filings"]["recent"] if "filings" in s else s
        rows += [(r["form"][i], r["filingDate"][i], r["reportDate"][i], r["accessionNumber"][i],
                  r["primaryDocument"][i]) for i in range(len(r["form"]))
                 if r["form"][i] in ("10-K", "10-Q") and "2015-11-01" <= r["filingDate"][i] <= "2023-06-01"]
    for form, filed, rep, acc, doc in sorted(set(rows), key=lambda x: x[1]):
        out = d / f"{rep}_{form}.txt"
        if keep(out, refresh):
            continue
        url = f"{EDGAR}/{acc.replace('-', '')}/{doc}"
        raw = sec_get(url).content
        lines = html_to_text(raw.decode("utf-8", errors="ignore")).splitlines()
        start = next(i for i, ln in enumerate(lines)
                     if "STATEMENTS OF CASH FLOWS" in ln.upper()
                     and any("operating activities" in x.lower() for x in lines[i:i + 20]))
        end = next((j for j in range(start, min(start + 250, len(lines)))
                    if "cash equivalents at end of period" in lines[j].lower()), start + 150)
        out.write_text(f"# {url}\n# form={form} filed={filed} report_date={rep}\n" + "\n".join(lines[start:end + 1]))
        record(out, url, f"现金流量表片段；原文 sha256={hashlib.sha256(raw).hexdigest()}")


def df_to_obj(v):
    if isinstance(v, pd.DataFrame):
        v = v.copy()
        v.index = [str(i) for i in v.index]
        v.columns = [str(c) for c in v.columns]
        return {"__type__": "DataFrame", "index": list(v.index), "columns": list(v.columns),
                "data": json.loads(v.to_json(orient="values", double_precision=15))}
    if isinstance(v, pd.Series):
        return df_to_obj(v.to_frame())
    return v


def fetch_yf(refresh: bool) -> None:
    import yfinance as yf

    d = OUT / "yf"
    d.mkdir(parents=True, exist_ok=True)
    fields = ["info", "earnings_estimate", "revenue_estimate", "eps_trend", "eps_revisions",
              "growth_estimates", "analyst_price_targets", "recommendations", "upgrades_downgrades",
              "quarterly_income_stmt", "quarterly_cashflow", "quarterly_balance_sheet",
              "income_stmt", "cashflow", "balance_sheet", "calendar"]
    for tk in TICKERS_EQ + TICKERS_ETF:
        p = d / f"{tk}.json"
        if keep(p, refresh):
            continue
        t = yf.Ticker(tk)
        obj = {"ticker": tk, "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        for f in fields:
            if tk in TICKERS_ETF and f not in ("info",):
                continue
            try:
                obj[f] = df_to_obj(getattr(t, f))
            except Exception as e:  # 记录失败原因，不中断
                obj[f] = {"__error__": repr(e)}
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str))
        record(p, f"yfinance {yf.__version__} Ticker('{tk}')",
               "Yahoo Finance；一致预期数值与 stockanalysis.com（标注 S&P Global Market Intelligence）一致")
    for tk in HIST_TICKERS:
        p = d / f"hist_{tk.replace('^', 'IDX_').replace('=', '_')}.csv"
        if keep(p, refresh):
            continue
        h = yf.Ticker(tk).history(start="2014-01-01", end="2026-09-26", auto_adjust=False, actions=True)
        h.index = h.index.tz_localize(None).date
        h.index.name = "date"
        h.to_csv(p)
        record(p, f"yfinance history('{tk}', auto_adjust=False)",
               "Close = 仅拆股调整；Adj Close = 拆股 + 分红调整")


def fetch_fred(refresh: bool) -> None:
    d = OUT / "macro"
    d.mkdir(parents=True, exist_ok=True)
    for s in FRED_SERIES:
        p = d / f"FRED_{s}.csv"
        if keep(p, refresh):
            continue
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={s}&cosd=2014-01-01"
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        pd.read_csv(io.StringIO(r.text))  # 校验能解析
        p.write_text(r.text)
        record(p, url)
    # 美国财政部每日收益率曲线（FRED 的 DGS10 发布滞后一天，9/25 用财政部原表）
    p = d / "UST_daily_yield_curve_2026.csv"
    if not keep(p, refresh):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
               "2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv")
        r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        pd.read_csv(io.StringIO(r.text))
        p.write_text(r.text)
        record(p, url)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true", help="重抓并覆盖已有快照")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    mpath = OUT / "MANIFEST.json"
    if mpath.exists():
        manifest.update(json.loads(mpath.read_text()))
    fetch_sec(a.refresh)
    fetch_cashflow_sections(a.refresh)
    fetch_fred(a.refresh)
    fetch_yf(a.refresh)
    mpath.write_text(json.dumps(dict(sorted(manifest.items())), ensure_ascii=False, indent=1))
    print(f"MANIFEST: {len(manifest)} files -> {mpath.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
