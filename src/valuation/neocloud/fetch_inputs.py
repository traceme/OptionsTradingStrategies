"""NBIS/CRWV 专项估值：一次性取回公开资料，不覆盖既有快照，不下单。

公司原始披露优先；每个外部来源独立目录，脚本与下载目录隔离。
运行：python3 -I -W ignore src/valuation/neocloud/fetch_inputs.py
"""
from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/neocloud_2026-11-12"
RAW = BASE / "raw"
SOURCES = {
    "crwv_2031_terms": "https://www.sec.gov/Archives/edgar/data/1769628/000176962825000105/crwv-20251208.htm",
    "nbis_results": "https://assets.nebius.com/assets/508584f1-b73d-484f-b64f-f96a5bc3b515/Nebius%20Q3%202026%20Financial%20Results%20Press%20Release.pdf",
    "nbis_letter": "https://assets.nebius.com/assets/65994da2-e220-40cd-bb5d-72e9654a237d/SHL.pdf",
    "crwv_results": "https://investors.coreweave.com/news/news-details/2026/CoreWeave-Reports-Strong-Third-Quarter-2026-Results/default.aspx",
    "crwv_10q": "https://www.sec.gov/Archives/edgar/data/1769628/000176962826000465/crwv-20260930.htm",
    "nbis_sec_letter": "https://www.sec.gov/Archives/edgar/data/1513845/000110465926126008/tm2629571d1_ex99-2.htm",
    "nbis_sec_results": "https://www.sec.gov/Archives/edgar/data/1513845/000110465926126008/tm2629571d1_ex99-1.htm",
    "nbis_filing_index": "https://www.sec.gov/Archives/edgar/data/1513845/000110465926126008/0001104659-26-126008-index.html",
    "nbis_history": "https://stockanalysis.com/stocks/nbis/history/",
    "crwv_history": "https://stockanalysis.com/stocks/crwv/history/",
}


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    manifest_path = BASE / "source_manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    for key, url in SOURCES.items():
        directory = RAW / key
        directory.mkdir(exist_ok=True)
        binary = directory / ("source.pdf" if url.endswith(".pdf") else "source.html")
        text = directory / "source.txt"
        if key in manifest and binary.exists() and text.exists():
            if sha(binary) != manifest[key]["sha256"] or sha(text) != manifest[key]["text_sha256"]:
                raise ValueError(f"存档漂移：{key}")
            print("cached", key, flush=True)
            continue
        try:
            if not binary.exists():
                r = requests.get(url, timeout=90, headers={"User-Agent": "OptionsValuationResearch research@example.com"})
                r.raise_for_status()
                if len(r.content) < 1000:
                    raise ValueError("响应过短")
                binary.write_bytes(r.content)
            if binary.suffix == ".pdf":
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(binary.read_bytes()))
                content = "\n\n".join(f"--- PAGE {i+1} ---\n" + (page.extract_text(extraction_mode="layout") or "") for i, page in enumerate(reader.pages))
            else:
                soup = BeautifulSoup(binary.read_bytes(), "html.parser")
                for tag in soup(["script", "style"]):
                    tag.decompose()
                for tr in soup.find_all("tr"):
                    cells = [" ".join(c.get_text(" ", strip=True).split()) for c in tr.find_all(["td", "th"], recursive=False)]
                    tr.replace_with(soup.new_string("\n" + " | ".join(cells) + "\n"))
                content = soup.get_text("\n", strip=True)
            text.write_text(content, encoding="utf-8")
            manifest[key] = {"url": url, "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                             "path": str(binary.relative_to(ROOT)), "sha256": sha(binary),
                             "text_path": str(text.relative_to(ROOT)), "text_sha256": sha(text)}
            print("ok", key, len(content), flush=True)
        except Exception as exc:
            print("FAILED", key, repr(exc), flush=True)
            manifest[key] = {"url": url, "error": str(exc)}
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")

    import yfinance as yf
    for ticker in ("NBIS", "CRWV"):
        directory = RAW / f"yf_{ticker}"
        directory.mkdir(exist_ok=True)
        p = directory / "history.csv"
        if not p.exists():
            h = yf.Ticker(ticker).history(start="2026-11-02", end="2026-11-13", auto_adjust=False)
            if h.empty or str(h.index[-1].date()) != "2026-11-12":
                raise ValueError(f"{ticker} 未拿到本期收盘")
            h.to_csv(p)
            manifest[f"yf_{ticker}"] = {"url": f"https://finance.yahoo.com/quote/{ticker}/history/", "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                                         "path": str(p.relative_to(ROOT)), "sha256": sha(p)}
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        if f"yf_{ticker}" not in manifest or sha(p) != manifest[f"yf_{ticker}"]["sha256"]:
            raise ValueError(f"行情存档缺少清单或漂移：{ticker}")
        print(ticker, p.relative_to(ROOT), flush=True)
    return int(any("error" in v for v in manifest.values()))


if __name__ == "__main__":
    raise SystemExit(main())
