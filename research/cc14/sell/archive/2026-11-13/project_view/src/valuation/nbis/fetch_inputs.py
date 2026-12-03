"""NBIS 估值（2026-09-28）输入抓取。

Nebius 是外国私人发行人：年报 20-F，季度业绩与重大事项走 6-K（附件 99.x）。XBRL 只有年度数据。
存成快照：
  inputs/sec    SEC 申报原文（htm + 转成的 txt）：2024-10 以来全部 6-K 的 99.x 附件（契约类 4.x 附件只记 sha256 不落盘）、
                20-F（FY2024、FY2025）主文件、XBRL companyfacts、submissions
  inputs/yf     yfinance：NBIS、可比公司、ETF 的一致预期、财报、行情
  inputs/macro  美国财政部收益率曲线、FRED 盈亏平衡通胀
每个文件的来源、取回时间（UTC）、字节数与 sha256 记入 inputs/MANIFEST.json；已存在的文件不覆盖（--refresh 才重抓）。
SEC 请求头用占位联系方式。

用法（项目根目录）：python3 -W ignore src/valuation/nbis/fetch_inputs.py [--refresh]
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
OUT = ROOT / "research/valuation/nbis_2026-09-28/inputs"
UA = {"User-Agent": "nbis-valuation-research research@example.com"}
CIK = "0001513845"
EDGAR = "https://www.sec.gov/Archives/edgar/data/1513845"
SINCE = "2024-10-01"
ANNUALS = [("20f_fy2025", "000110465926052948", "nbis-20251231x20f.htm"),
           ("20f_fy2024", "000155837025005991", "nbis-20241231x20f.htm")]
TICKERS_EQ = ["NBIS", "CRWV", "IREN", "APLD", "WULF", "CIFR", "ORCL", "DOCN", "MSFT", "AMZN", "GOOGL"]
TICKERS_ETF = ["SMH", "BOTZ", "QQQ", "SPY"]
HIST_TICKERS = ["NBIS", "CRWV", "SPY", "QQQ", "SMH", "BOTZ"]

manifest: dict[str, dict] = {}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def record(p: Path, source: str, note: str = "") -> None:
    manifest[str(p.relative_to(OUT))] = {
        "source": source, "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "bytes": p.stat().st_size, "sha256": sha(p.read_bytes()), "note": note}


def keep(p: Path, refresh: bool) -> bool:
    return p.exists() and not refresh


def html_to_text(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    for tr in soup.find_all("tr"):
        # 单元格内部的换行/多空格归一为单个空格（Nebius 表格的标签常在单元格内断行）
        cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)).strip() for c in tr.find_all(["td", "th"])]
        cells = [c for c in cells if c and c != "\u200b"]
        tr.replace_with(soup.new_string("\n" + " | ".join(cells) + "\n"))
    return re.sub(r"\n\s*\n+", "\n", soup.get_text("\n"))


def sec_get(url: str) -> requests.Response:
    r = requests.get(url, headers=UA, timeout=90)
    r.raise_for_status()
    time.sleep(0.2)
    return r


def save_doc(local: str, acc: str, fname: str, refresh: bool) -> None:
    d = OUT / "sec"
    url = f"{EDGAR}/{acc}/{fname}"
    ph, pt = d / f"{local}.htm", d / f"{local}.txt"
    if keep(ph, refresh) and pt.exists():
        return
    ph.write_bytes(sec_get(url).content)
    record(ph, url)
    pt.write_text(html_to_text(ph.read_text(encoding="utf-8", errors="ignore")))
    record(pt, url, "由同名 .htm 转成文本；表格行以 ' | ' 连接")


def fetch_sec(refresh: bool) -> None:
    d = OUT / "sec"
    d.mkdir(parents=True, exist_ok=True)
    for name, url in [(f"companyfacts_CIK{CIK}.json", f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json"),
                      (f"submissions_CIK{CIK}.json", f"https://data.sec.gov/submissions/CIK{CIK}.json")]:
        p = d / name
        if not keep(p, refresh):
            p.write_bytes(sec_get(url).content)
            record(p, url)
    for local, acc, fname in ANNUALS:
        save_doc(local, acc, fname, refresh)
    s = json.loads((d / f"submissions_CIK{CIK}.json").read_text())
    r = s["filings"]["recent"]
    rows = [(r["filingDate"][i], r["accessionNumber"][i]) for i in range(len(r["form"]))
            if r["form"][i] in ("6-K", "6-K/A") and r["filingDate"][i] >= SINCE]
    index = []
    for filed, acc in sorted(rows):
        a = acc.replace("-", "")
        items = sec_get(f"{EDGAR}/{a}/index.json").json()["directory"]["item"]
        for it in items:
            n = it["name"]
            if not n.endswith(".htm") or n.startswith("R") or "index" in n:
                continue
            m = re.search(r"ex(99|16)[-_d]?(\d+)", n)
            if m:  # 99.x 新闻稿、股东信、中期报表；16.1 审计师变更
                local = f"6k_{filed}_{a[-6:]}_ex{m.group(1)}-{m.group(2)}"
                save_doc(local, a, n, refresh)
                index.append({"filed": filed, "accession": acc, "doc": n, "local": local})
            elif re.search(r"ex4", n):  # 契约类附件只记 sha256
                index.append({"filed": filed, "accession": acc, "doc": n, "local": None,
                              "note": "indenture/exhibit 4.x，未落盘"})
            else:  # 6-K 封面
                local = f"6k_{filed}_{a[-6:]}_cover"
                save_doc(local, a, n, refresh)
                index.append({"filed": filed, "accession": acc, "doc": n, "local": local})
    p = d / "6k_index.json"
    p.write_text(json.dumps(index, ensure_ascii=False, indent=1))
    record(p, "由 submissions 与各 6-K index.json 整理")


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
    fields = ["info", "earnings_estimate", "revenue_estimate", "eps_trend", "eps_revisions", "growth_estimates",
              "analyst_price_targets", "recommendations", "upgrades_downgrades", "quarterly_income_stmt",
              "quarterly_cashflow", "quarterly_balance_sheet", "income_stmt", "cashflow", "balance_sheet", "calendar"]
    for tk in TICKERS_EQ + TICKERS_ETF:
        p = d / f"{tk}.json"
        if keep(p, refresh):
            continue
        t = yf.Ticker(tk)
        obj = {"ticker": tk, "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        for f in fields:
            if tk in TICKERS_ETF and f != "info":
                continue
            try:
                obj[f] = df_to_obj(getattr(t, f))
            except Exception as e:
                obj[f] = {"__error__": repr(e)}
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str))
        record(p, f"yfinance {yf.__version__} Ticker('{tk}')")
    for tk in HIST_TICKERS:
        p = d / f"hist_{tk}.csv"
        if keep(p, refresh):
            continue
        h = yf.Ticker(tk).history(start="2014-01-01", end="2026-09-26", auto_adjust=False, actions=True)
        h.index = h.index.tz_localize(None).date
        h.index.name = "date"
        h.to_csv(p)
        record(p, f"yfinance history('{tk}', auto_adjust=False)", "Close = 仅拆股调整；Adj Close = 拆股 + 分红调整")


def fetch_macro(refresh: bool) -> None:
    d = OUT / "macro"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "UST_daily_yield_curve_2026.csv"
    if not keep(p, refresh):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
               "2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv")
        r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        pd.read_csv(io.StringIO(r.text))
        p.write_text(r.text)
        record(p, url)
    for s in ["T10YIE", "DGS10"]:
        p = d / f"FRED_{s}.csv"
        if keep(p, refresh):
            continue
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={s}&cosd=2020-01-01"
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        pd.read_csv(io.StringIO(r.text))
        p.write_text(r.text)
        record(p, url)


def retext() -> None:
    """只用已落盘的 .htm 重新生成 .txt（文本转换规则改动后使用），不重新下载。"""
    for ph in sorted((OUT / "sec").glob("*.htm")):
        pt = ph.with_suffix(".txt")
        pt.write_text(html_to_text(ph.read_text(encoding="utf-8", errors="ignore")))
        src = manifest.get(str(ph.relative_to(OUT)), {}).get("source", "")
        record(pt, src, "由同名 .htm 转成文本；表格行以 ' | ' 连接；单元格内空白归一")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--retext", action="store_true", help="只按当前规则由 .htm 重新生成 .txt")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    mpath = OUT / "MANIFEST.json"
    if mpath.exists():
        manifest.update(json.loads(mpath.read_text()))
    if a.retext:
        retext()
        mpath.write_text(json.dumps(dict(sorted(manifest.items())), ensure_ascii=False, indent=1))
        print(f"retext done; MANIFEST {len(manifest)}")
        return
    fetch_sec(a.refresh)
    fetch_macro(a.refresh)
    fetch_yf(a.refresh)
    mpath.write_text(json.dumps(dict(sorted(manifest.items())), ensure_ascii=False, indent=1))
    print(f"MANIFEST: {len(manifest)} files -> {mpath.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
