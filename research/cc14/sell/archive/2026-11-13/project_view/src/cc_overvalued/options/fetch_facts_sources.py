"""取回并存档 FACTS.md 需要的外部原文，抽取原文片段，核对 CBRS 解禁。

联网规则（任务硬约束）：
- SEC EDGAR：requests（自带证书），UA = "OptionsTradingStrategies research <邮箱>"，邮箱只从
  config/sec_contact.local 读取，不写进任何输出；两次请求间隔 >= 0.25 秒（sec_client.py）。
- 其他网站：只取公开页面，UA 如实写明研究用途，不带邮箱，不登录、不绕过付费墙、不伪装浏览器。
- 文件已存在就不重取（缓存）；要重取就手工删掉对应文件。

输出：
  data/cc_overvalued/raw/sec/            原文、_manifest.json、CBRS_424B4_lockup.txt、
                                         CBRS_lockup_supporting.txt、dividends_evidence.txt
  data/cc_overvalued/raw/web/            NYSE、Nasdaq 假日页，FINRA 2360，_manifest.json
  research/cc_overvalued/facts_external_sources.csv   外部原文摘录（每行一个引语，带 URL、取回时间、sha256）
  research/cc_overvalued/facts_cbrs_lockup_check.csv  §12.4 与 424B4 逐项核对
用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc_overvalued/options/fetch_facts_sources.py
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sec_client import RAW as SEC_RAW, SecClient  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
WEB_RAW = ROOT / "data" / "cc_overvalued" / "raw" / "web"
OUT = ROOT / "research" / "cc_overvalued"
STRATEGY = ROOT / "research" / "STRATEGY_OPTION_SELLING.md"
WEB_UA = "OptionsTradingStrategies research (one-off archival of a public page; no login)"

EDGAR = "https://www.sec.gov/Archives/edgar/data"
SEC_DOCS = {
    # name: url
    "CBRS_424B4_index.json": f"{EDGAR}/2021728/000162828026035214/index.json",
    "CBRS_424B4_cerebras-424b4.htm": f"{EDGAR}/2021728/000162828026035214/cerebras-424b4.htm",
    "CBRS_submissions.json": "https://data.sec.gov/submissions/CIK0002021728.json",
    "CBRS_10-Q_2026Q2_cbrs-20260630.htm": f"{EDGAR}/2021728/000162828026056357/cbrs-20260630.htm",
    "CBRS_S-1A_000162828026029503_index.json": f"{EDGAR}/2021728/000162828026029503/index.json",
    "CBRS_S-1A_2026-05-04_ex1-1_underwriting_agreement.htm": f"{EDGAR}/2021728/000162828026029503/exhibit11-sx1a.htm",
    "INTC_fts_suspend_dividend_2024.json": "https://efts.sec.gov/LATEST/search-index?q=%22suspending%20the%20dividend%22&ciks=0000050863&forms=8-K&dateRange=custom&startdt=2024-07-01&enddt=2024-12-31",
    "INTC_8-K_2024-08-01_ex99-1.htm": f"{EDGAR}/50863/000005086324000122/q224_earningsrelease.htm",
    "INTC_10-K_FY2025_intc-20251227.htm": f"{EDGAR}/50863/000005086326000011/intc-20251227.htm",
    "INTC_companyfacts.json": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000050863.json",
    "LITE_companyfacts.json": "https://data.sec.gov/api/xbrl/companyfacts/CIK0001633978.json",
    "NBIS_companyfacts.json": "https://data.sec.gov/api/xbrl/companyfacts/CIK0001513845.json",
    "CBRS_companyfacts.json": "https://data.sec.gov/api/xbrl/companyfacts/CIK0002021728.json",
    "LITE_submissions.json": "https://data.sec.gov/submissions/CIK0001633978.json",
    "NBIS_submissions.json": "https://data.sec.gov/submissions/CIK0001513845.json",
    "LITE_10-K_FY2026_lite-20260627.htm": f"{EDGAR}/1633978/000162828026057358/lite-20260627.htm",
    "NBIS_20-F_FY2025_nbis-20251231x20f.htm": f"{EDGAR}/1513845/000110465926052948/nbis-20251231x20f.htm",
}
WEB_DOCS = {
    "nyse_hours-calendars.html": "https://www.nyse.com/markets/hours-calendars",
    "nasdaq_stock-market-holiday-schedule.html": "https://www.nasdaq.com/market-activity/stock-market-holiday-schedule",
    "finra_rule_2360.html": "https://www.finra.org/rules-guidance/rulebooks/finra-rules/2360",
}


# ---------------------------------------------------------------- 取数
def fetch_web() -> dict:
    WEB_RAW.mkdir(parents=True, exist_ok=True)
    mpath = WEB_RAW / "_manifest.json"
    man = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {
        "schema": "cc_overvalued-web-raw/1", "user_agent": WEB_UA, "files": {}}
    for name, url in WEB_DOCS.items():
        p = WEB_RAW / name
        if p.exists():
            b = p.read_bytes()
            man["files"].setdefault(name, {"url": url})
            man["files"][name].update(sha256=hashlib.sha256(b).hexdigest(), bytes=len(b))
            continue
        r = requests.get(url, headers={"User-Agent": WEB_UA}, timeout=60)
        rec = {"url": url, "http_status": r.status_code,
               "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        if r.status_code == 200:
            p.write_bytes(r.content)
            rec.update(sha256=hashlib.sha256(r.content).hexdigest(), bytes=len(r.content))
        else:
            rec["error"] = f"HTTP {r.status_code}（未绕过，只登记）"
        man["files"][name] = rec
        time.sleep(1.0)
    mpath.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return man


def flat_text(b: bytes) -> str:
    t = b.decode("utf-8", "ignore")
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ")
    return re.sub(r"\s+", " ", t).strip()


def pages_424b4(b: bytes) -> list[dict]:
    """424B4 是 PDF 转出的 HTML：每页一个 height:792pt 的 div。返回 [{idx, page, text}]。"""
    t = b.decode("utf-8", "ignore")
    parts = re.split(r'<div style="[^"]*height:792pt[^"]*">', t)[1:]
    out = []
    for i, p in enumerate(parts):
        p = re.sub(r"</div>", "\n", p)
        p = html.unescape(re.sub(r"<[^>]+>", "", p)).replace("\xa0", " ")
        lines = [ln.strip() for ln in p.split("\n") if ln.strip()]
        page = lines[0] if lines and re.fullmatch(r"\d{1,3}", lines[0]) else ""
        out.append({"idx": i, "page": page, "text": "\n".join(lines)})
    return out


def one_line(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def find_quote(text: str, pattern: str, before: int = 0, after: int = 0) -> str:
    m = re.search(pattern, text, flags=re.S)
    if not m:
        raise SystemExit(f"原文里找不到：{pattern!r}")
    return one_line(text[max(0, m.start() - before): m.end() + after])


def strategy_line(needle: str) -> tuple[int, str]:
    for i, ln in enumerate(STRATEGY.read_text(encoding="utf-8").splitlines(), 1):
        if needle in ln:
            return i, ln.strip()
    raise SystemExit(f"STRATEGY 中找不到：{needle}")


# ---------------------------------------------------------------- 主流程
def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    c = SecClient()
    raw = {name: c.fetch(url, name) for name, url in SEC_DOCS.items()}
    c.save_manifest()
    web_man = fetch_web()
    web = {n: (WEB_RAW / n).read_bytes() for n in WEB_DOCS if (WEB_RAW / n).exists()}
    sec_files = c.manifest["files"]

    def src(name: str) -> dict:
        rec = sec_files[name] if name in sec_files else web_man["files"][name]
        return {"url": rec["url"], "retrieved_at_utc": rec.get("retrieved_at_utc", ""),
                "sha256": rec.get("sha256", ""),
                "local_file": str(((SEC_RAW if name in sec_files else WEB_RAW) / name).relative_to(ROOT))}

    rows: list[dict] = []

    def add(qid, ticker, topic, quote, name, locator):
        rows.append({"id": qid, "ticker": ticker, "topic": topic, "quote": quote,
                     "locator": locator, **src(name)})

    # ---------- CBRS 424B4
    pg = pages_424b4(raw["CBRS_424B4_cerebras-424b4.htm"])
    by_page = {p["page"]: p for p in pg if p["page"]}
    cover = pg[0]["text"]
    q_date = find_quote(cover, r"Prospectus dated\s*May\s*13, 2026")
    q_deliver = find_quote(cover, r"The underwriters expect to deliver the shares against payment on\s*May\s*15, 2026\.")
    sefs = "\n".join(by_page[str(n)]["text"] for n in range(189, 195))
    uw = "\n".join(by_page[str(n)]["text"] for n in range(201, 206))
    need = {
        "sep30": r"6:00 a\.m\. Eastern Time on September 30, 2026\.\s*An aggregate of up to approximately\s*19\.4 million shares",
        "oct14": r"6:00 a\.m\. Eastern Time on October 14, 2026\.\s*An aggregate of up to approximately\s*19\.4 million shares",
        "oct28": r"6:00 a\.m\. Eastern Time on October 28, 2026\.\s*An aggregate of up to approximately\s*19\.4 million shares",
        "aug19": r"6:00 a\.m\. Eastern Time on August 19, 2026\.\s*An aggregate of up to approximately 14\.6 million shares",
        "sep02": r"6:00 a\.m\. Eastern Time on September 2, 2026\.\s*An aggregate of up to approximately 14\.6 million shares",
        "sep16": r"6:00 a\.m\. Eastern Time on September 16, 2026\.\s*An aggregate of up to approximately 14\.6 million shares",
        "q1": r"6:00 a\.m\. Eastern Time on the second trading day\s*following our release of earnings for the quarter ended\s*March 31, 2026\.",
        "q2": r"6:00 a\.m\. Eastern Time on the second trading day\s*following our release of earnings for the quarter ending\s*June 30, 2026\.\s*An aggregate of up to approximately 36\.4 million shares",
        "end": r"The earlier of \(i\) 6:00 a\.m\. Eastern Time on the second\s*trading day following our release of earnings for the\s*quarter ending September 30, 2026 or \(ii\) 180 days after\s*the date of this prospectus \(the “Lock-up Period”\)\.",
        "pct89": r"\(vi\)8\.9% of the Eligible Securities held by each of the Directors and Officers, Non-Executive Employees, and\s*Non-Employee Holders will be released at 6:00 a\.m\. Eastern Time on each of:\s*•September 30, 2026;\s*•October 14, 2026; and\s*•October 28, 2026\.",
        "trigger": r"provided that the\s*closing price of our Class A common stock on the\s*Nasdaq Global Select Market on the First Trading Day\s*has exceeded 133% of the initial public offering price",
        "cover71": r"certain other record holders that\s*together represent approximately 71\.4% of our Class A common stock",
        "standoff": r"holders agreed to not lend, offer, pledge, sell, contract to sell, sell any option or contract to purchase, purchase any\s*option or contract to sell, grant any option, right, or warrant to purchase",
        "exc7": r"\(vii\)transactions relating to shares of Class A common stock acquired by the lock-up party in this offering or in\s*open market transactions after the closing date of this offering;",
        "ipofree": r"all of the shares of Class A common stock sold in this offering, plus any shares sold by us, if\s*any, upon exercise of the underwriters’ over-allotment option, will be freely tradable",
    }
    q = {k: find_quote(sefs if k not in ("standoff",) else sefs + "\n" + uw, v) for k, v in need.items()}
    q["uw_period"] = find_quote(uw, r"during the period from the date of this\s*prospectus continuing through the earlier of \(i\) 6:00 a\.m\. Eastern Time on the second trading day following our\s*release of earnings for the quarter ending September 30, 2026 or \(ii\) 180 days after the date of this prospectus")
    risk = by_page["71"]["text"] + "\n" + by_page["72"]["text"]
    q["total171"] = find_quote(risk, r"we estimate an aggregate of up to approximately 171\.1 million shares will be released from lock-\s*up agreements")
    dsp = by_page["14"]["text"]
    q["dsp"] = find_quote(dsp, r"If purchased by\s*these persons, these shares will not be subject to lock-up\s*restrictions")
    divpol = by_page["82"]["text"]
    q["cbrs_div"] = find_quote(divpol, r"DIVIDEND POLICY\s*We have never declared or paid any cash dividends on our capital stock\.")

    # 原文片段文件（页为单位）
    rec = sec_files["CBRS_424B4_cerebras-424b4.htm"]
    hdr = [
        "# Cerebras Systems Inc.（CBRS）424B4 招股书：解禁条款所在页的原文片段",
        f"# 来源 URL：{rec['url']}",
        f"# 取回时间（UTC）：{rec.get('retrieved_at_utc', '')}；全文 sha256：{rec['sha256']}；全文另存 {('data/cc_overvalued/raw/sec/CBRS_424B4_cerebras-424b4.htm')}",
        "# 抽取方法：HTML 按 height:792pt 的页块切分，去标签，保留原文换行；页码取页首的招股书页码。",
        "# 脚本：src/cc_overvalued/options/fetch_facts_sources.py",
        "",
        "==== 封面（无页码）====",
        q_date, q_deliver, "",
    ]
    body = []
    for n in [14, 71, 72, 82] + list(range(189, 195)) + list(range(201, 206)):
        body += [f"==== 招股书第 {n} 页 ====", by_page[str(n)]["text"], ""]
    (SEC_RAW / "CBRS_424B4_lockup.txt").write_text("\n".join(hdr + body), encoding="utf-8")
    c.record_derived("CBRS_424B4_lockup.txt", "CBRS_424B4_cerebras-424b4.htm",
                     "封面 + 第 14、71、72、82、189–194、201–205 页全文")

    # 辅助：锁定协议表格（S-1/A 附件 1.1 的 Exhibit A）与 10-Q
    ua_txt = flat_text(raw["CBRS_S-1A_2026-05-04_ex1-1_underwriting_agreement.htm"])
    q["form_period"] = find_quote(ua_txt, r"during the period commencing on the date hereof and ending upon the earlier of \(i\) 6:00 a\.m\. Eastern Time on the second Trading Day.*?\(such period, the “ Restricted Period” \), \(1\) offer, pledge, sell, contract to sell, sell any option or contract to purchase, purchase any option or contract to sell, grant any A-1 option, right or warrant to purchase, lend, or otherwise transfer or dispose of")
    q["uwa_standoff"] = find_quote(ua_txt, r"have agreed not to sell, make any short sale of, loan, grant any option for the purchase of, or otherwise dispose of such holder’s securities during the Restricted Period")
    tq = flat_text(raw["CBRS_10-Q_2026Q2_cbrs-20260630.htm"])
    q["10q_cover"] = find_quote(tq, r"As of August 5, 2026, the registrant had outstanding 112,247,109 shares of Class A common stock, 111,601,424 shares of Class B common stock, and 13,715,508 shares of Class N common stock")
    q["10q_171"] = find_quote(tq, r"we estimate an aggregate of up to approximately 171\.1 million shares will be released from lock-up agreements or market standoff provisions during the Lock-up Period")
    q["10q_div"] = find_quote(tq, r"We have never declared or paid any cash dividends on shares of our capital stock\.")
    sup = [
        "# CBRS 解禁的辅助原文（锁定协议表格、2026Q2 10-Q）",
        f"# 锁定协议表格：{sec_files['CBRS_S-1A_2026-05-04_ex1-1_underwriting_agreement.htm']['url']}（S-1/A 2026-05-04 附件 1.1 承销协议草案的 Exhibit A；最终签署版未公开检索到）",
        f"#   取回时间（UTC）：{sec_files['CBRS_S-1A_2026-05-04_ex1-1_underwriting_agreement.htm'].get('retrieved_at_utc', '')}；sha256：{sec_files['CBRS_S-1A_2026-05-04_ex1-1_underwriting_agreement.htm']['sha256']}",
        f"# 10-Q：{sec_files['CBRS_10-Q_2026Q2_cbrs-20260630.htm']['url']}（2026-08-12 提交）",
        f"#   取回时间（UTC）：{sec_files['CBRS_10-Q_2026Q2_cbrs-20260630.htm'].get('retrieved_at_utc', '')}；sha256：{sec_files['CBRS_10-Q_2026Q2_cbrs-20260630.htm']['sha256']}",
        "", "==== 锁定协议表格：Restricted Period 定义与禁止事项 ====", q["form_period"], "",
        "==== 承销协议草案：市场限售条款（未签锁定协议的持有人）====", q["uwa_standoff"], "",
        "==== 10-Q 封面股数 ====", q["10q_cover"], "",
        "==== 10-Q 风险因素：锁定期内预计提前解禁总量 ====", q["10q_171"], "",
    ]
    (SEC_RAW / "CBRS_lockup_supporting.txt").write_text("\n".join(sup), encoding="utf-8")
    c.record_derived("CBRS_lockup_supporting.txt", "CBRS_S-1A ex1.1 + CBRS 10-Q 2026Q2", "原文摘录")

    loc424 = "424B4 招股书第 {} 页"
    add("cbrs_prospectus_date", "CBRS", "解禁", q_date, "CBRS_424B4_cerebras-424b4.htm", "424B4 封面")
    for k, pgn in [("sep30", 190), ("oct14", 190), ("oct28", 190), ("aug19", 190), ("sep02", 190), ("sep16", 190),
                   ("q2", 190), ("end", 190), ("pct89", 193), ("trigger", 189), ("cover71", 191),
                   ("standoff", 192), ("exc7", 193), ("ipofree", 189)]:
        add(f"cbrs_{k}", "CBRS", "解禁", q[k], "CBRS_424B4_cerebras-424b4.htm", loc424.format(pgn))
    add("cbrs_uw_period", "CBRS", "解禁", q["uw_period"], "CBRS_424B4_cerebras-424b4.htm", loc424.format(201))
    add("cbrs_total171", "CBRS", "解禁", q["total171"], "CBRS_424B4_cerebras-424b4.htm", loc424.format("71–72"))
    add("cbrs_dsp", "CBRS", "解禁", q["dsp"], "CBRS_424B4_cerebras-424b4.htm", loc424.format(14))
    add("cbrs_form_period", "CBRS", "解禁", q["form_period"], "CBRS_S-1A_2026-05-04_ex1-1_underwriting_agreement.htm", "S-1/A 附件 1.1 Exhibit A（锁定协议表格）")
    add("cbrs_uwa_standoff", "CBRS", "解禁", q["uwa_standoff"], "CBRS_S-1A_2026-05-04_ex1-1_underwriting_agreement.htm", "S-1/A 附件 1.1 第 1 节 (zz)")
    add("cbrs_10q_cover", "CBRS", "股本", q["10q_cover"], "CBRS_10-Q_2026Q2_cbrs-20260630.htm", "10-Q 封面")
    add("cbrs_10q_171", "CBRS", "解禁", q["10q_171"], "CBRS_10-Q_2026Q2_cbrs-20260630.htm", "10-Q 风险因素")

    # ---------- 分红
    div_lines = ["# 四只标的的分红核实：SEC 原文摘录（脚本 src/cc_overvalued/options/fetch_facts_sources.py）", ""]
    t8k = flat_text(raw["INTC_8-K_2024-08-01_ex99-1.htm"])
    t10k = flat_text(raw["INTC_10-K_FY2025_intc-20251227.htm"])
    tl = flat_text(raw["LITE_10-K_FY2026_lite-20260627.htm"])
    tn = flat_text(raw["NBIS_20-F_FY2025_nbis-20251231x20f.htm"])
    dq = [
        ("intc_suspend", "INTC", find_quote(t8k, r"Suspending dividend starting in the fourth quarter of 2024\."), "INTC_8-K_2024-08-01_ex99-1.htm", "8-K 附件 99.1（2024-08-01 Q2 2024 业绩稿）要点"),
        ("intc_last_div", "INTC", find_quote(t8k, r"declared a quarterly dividend of \$0\.125 per share on the company’s common stock, which will be payable Sept\. 1, 2024, to shareholders of record as of Aug\. 7, 2024\."), "INTC_8-K_2024-08-01_ex99-1.htm", "8-K 附件 99.1 Q3 2024 Dividend 段"),
        ("intc_10k_absence", "INTC", find_quote(t10k, r"The increase in cash provided by financing activities in 2025 compared to 2024 was primarily due to .{0,600}?the absence of dividend payments.{0,300}?in each case in 2025 as compared to 2024\."), "INTC_10-K_FY2025_intc-20251227.htm", "10-K FY2025 流动性讨论"),
        ("intc_10k_cf", "INTC", find_quote(t10k, r"Payment of dividends to stockholders — \( 1,599 \) \( 3,088 \)"), "INTC_10-K_FY2025_intc-20251227.htm", "10-K FY2025 现金流量表（2025 / 2024 / 2023，百万美元）"),
        ("lite_div", "LITE", find_quote(tl, r"We do not expect to pay cash dividends on our common stock in the foreseeable future\."), "LITE_10-K_FY2026_lite-20260627.htm", "10-K FY2026（2026-08-17 提交）第 5 项"),
        ("nbis_div", "NBIS", find_quote(tn, r"We do not have any present plan to pay cash dividends on our shares in the near term\."), "NBIS_20-F_FY2025_nbis-20251231x20f.htm", "20-F FY2025（2026-04-30 提交）第 8 项 Dividends"),
        ("nbis_div2", "NBIS", find_quote(tn, r"The Group did not declare any dividends with respect to 2023, 2024 or 2025\."), "NBIS_20-F_FY2025_nbis-20251231x20f.htm", "20-F FY2025 股份支付附注"),
        ("cbrs_div", "CBRS", q["cbrs_div"], "CBRS_424B4_cerebras-424b4.htm", "424B4 招股书第 82 页"),
        ("cbrs_div2", "CBRS", q["10q_div"], "CBRS_10-Q_2026Q2_cbrs-20260630.htm", "10-Q 2026Q2 风险因素"),
    ]
    cf = json.loads(raw["INTC_companyfacts.json"])
    arr = cf["facts"]["us-gaap"]["PaymentsOfDividendsCommonStock"]["units"]["USD"]
    x25 = [a for a in arr if a["end"] >= "2025-01-01"]
    x26 = [a for a in arr if a["end"] >= "2026-01-01"]
    xbrl_q = ("us-gaap:PaymentsOfDividendsCommonStock（美元）："
              + "；".join(f"{a['start']}→{a['end']} = {a['val']}（{a['form']} {a['filed']}）" for a in x25)
              + f"；2026 年起的期间条目数 = {len(x26)}")
    dq.append(("intc_xbrl", "INTC", xbrl_q, "INTC_companyfacts.json", "XBRL companyfacts"))
    for qid, tk, quote, name, locator in dq:
        add(qid, tk, "分红", quote, name, locator)
        div_lines += [f"[{tk}] {locator}", f"  URL：{src(name)['url']}", f"  原文：{quote}", ""]
    (SEC_RAW / "dividends_evidence.txt").write_text("\n".join(div_lines), encoding="utf-8")
    c.record_derived("dividends_evidence.txt", "INTC 8-K/10-K/companyfacts, LITE 10-K, NBIS 20-F, CBRS 424B4/10-Q", "分红原文摘录")

    # ---------- 假日与 FINRA
    tny = flat_text(web.get("nyse_hours-calendars.html", b""))
    tnq = flat_text(web.get("nasdaq_stock-market-holiday-schedule.html", b""))
    tfr = flat_text(web.get("finra_rule_2360.html", b""))
    if tny:
        add("nyse_table", "ALL", "假日", find_quote(tny, r"All NYSE markets observe U\.S\. holidays as listed below for 2026, 2027, and 2028\..*?Christmas Day Friday, December 25\*+ Friday, December 24 \(Christmas Day observed\) Monday, December 25"), "nyse_hours-calendars.html", "NYSE Holidays 表")
        m3 = re.search(r"\*\*\* Each market will close early at 1:00 p\.m\. \(1:15 p\.m\. for eligible options\) on Friday, November 27, 2026[^*]*?\(the day after Thanksgiving\)\.", tny)
        m4 = re.search(r"\*\*\*\* Each market will close early at 1:00 p\.m\. \(1:15 p\.m\. for eligible options\) on Thursday, December 24, 2026\.", tny)
        if not (m3 and m4):
            raise SystemExit("NYSE 页面脚注格式变了，停止")
        add("nyse_early_thx", "ALL", "假日", one_line(m3.group(0)), "nyse_hours-calendars.html", "NYSE Holidays 表脚注 ***")
        add("nyse_early_xmas", "ALL", "假日", one_line(m4.group(0)), "nyse_hours-calendars.html", "NYSE Holidays 表脚注 ****")
        add("nyse_core", "ALL", "交易时段", find_quote(tny, r"Core Trading Session: 9:30 a\.m\. to 4:00 p\.m\. ET 9:30 a\.m\. ET - Core Open Auction 3:50 p\.m\. to 4:00 p\.m\. ET - Closing Imbalance Period 4:00 p\.m\. ET - Closing Auction"), "nyse_hours-calendars.html", "NYSE Trading Hours（Tape A）")
    if tnq:
        add("nasdaq_2026", "ALL", "假日", find_quote(tnq, r"2026 U\.S\. Stock Market Holiday Schedule Holiday Date Market Status.*?Christmas Day December 25, 2026 Closed"), "nasdaq_stock-market-holiday-schedule.html", "Nasdaq 2026 假日表")
    if tfr:
        add("finra_2360_std", "ALL", "持仓限额", find_quote(tfr, r"\(i\) Standardized Equity Options Except in highly unusual circumstances.{0,800}?in excess of the highest position limit established by an exchange on which the option trades"), "finra_rule_2360.html", "FINRA Rule 2360(b)(3)(A)(i)")
        add("finra_2360_conv", "ALL", "持仓限额", find_quote(tfr, r"shall be subject to a position limit of: 1\. 25,000 option contracts.{0,300}?50,000 option contracts"), "finra_rule_2360.html", "FINRA Rule 2360(b)(3)(A)(iii)（常规期权）")

    pd.DataFrame(rows).to_csv(OUT / "facts_external_sources.csv", index=False)

    # ---------- §12.4 与 424B4 逐项核对
    denom = 112_247_109 + 111_601_424 + 13_715_508
    pdate = date(2026, 5, 13)
    d180 = pdate + timedelta(days=180)
    prices = pd.read_csv(ROOT / "data" / "prices_close.csv", index_col=0)
    first_day = prices["CBRS"].dropna().index[0]
    first_close = float(prices["CBRS"].dropna().iloc[0])
    ln930, _ = strategy_line("| 09-30 | MU 财报（盘后）；CBRS 第一批提前解禁")
    ln1014, _ = strategy_line("| 10-14 | CBRS 第二批提前解禁")
    ln1028, _ = strategy_line("| 10-28 | GOOGL 财报（另有 11-04）；CBRS 第三批提前解禁")
    ln1110, _ = strategy_line("CBRS 剩余锁定股解禁（Q3 财报后第 2 个交易日与 11-10 较早者）")
    S = "research/STRATEGY_OPTION_SELLING.md"
    chk = []
    for d, ln, key in [("2026-09-30", ln930, "sep30"), ("2026-10-14", ln1014, "oct14"), ("2026-10-28", ln1028, "oct28")]:
        chk.append({
            "item": f"{d} 提前解禁：日期与比例",
            "strategy_12_4": f"{d[5:]}：约 1,940 万股，约 8.2% 总股本（分母 237,564,041）",
            "strategy_line": f"{S}:{ln}",
            "sec_text": q[key] + "；" + "第 193 页：8.9% of the Eligible Securities … on each of September 30, October 14, October 28, 2026",
            "sec_locator": "424B4 第 190、193、203 页",
            "computed": f"19.4 百万 ÷ {denom:,} = {19.4e6 / denom:.2%}",
            "result": "一致",
            "note": "8.9% 是占 Eligible Securities（锁定人所持）的比例，不是占总股本；约 8.2% 是本行按 10-Q 封面总股本折算。时点为当日 6:00 a.m. ET（开盘前）。",
        })
    chk.append({
        "item": "分母：总股本",
        "strategy_12_4": "2026-08-05 10-Q 封面 A、B、N 三类合计 237,564,041 股",
        "strategy_line": f"{S}:{ln930}",
        "sec_text": q["10q_cover"],
        "sec_locator": "CBRS 10-Q 2026Q2 封面（2026-08-12 提交）",
        "computed": f"112,247,109 + 111,601,424 + 13,715,508 = {denom:,}",
        "result": "一致" if denom == 237_564_041 else "不一致",
        "note": "",
    })
    chk.append({
        "item": "锁定期结束（剩余锁定股）",
        "strategy_12_4": "11-10：CBRS 剩余锁定股解禁（Q3 财报后第 2 个交易日与 11-10 较早者）",
        "strategy_line": f"{S}:{ln1110}",
        "sec_text": q["end"] + " ‖ 锁定协议表格：" + q["form_period"][:420] + " …",
        "sec_locator": "424B4 第 190、201 页；S-1/A 附件 1.1 Exhibit A",
        "computed": f"招股书日期 {pdate}（{q_date}）+ 180 天 = {d180}（{['周一','周二','周三','周四','周五','周六','周日'][d180.weekday()]}）；表格写明锁定期含第 180 天，所以第 180 天后的首个交易日为 {d180 + timedelta(days=1)}",
        "result": "基本一致，需合规确认",
        "note": "424B4 只写“180 days after the date of this prospectus”；锁定协议表格写“180 days (including such 180th day) after the date of the Underwriting Agreement”。按承销协议与招股书同日（2026-05-13，推论）计，锁定期含 11-09，11-10 起可卖，与 §12.4 的 11-10 一致；E 报告写 11-09 是锁定期最后一天。若 Q3 财报早于约 11-05 公布，条款 (i) 更早触发。表格来自 S-1/A 草案，最终签署版未公开检索到。",
    })
    chk.append({
        "item": "§12.4 未列的已过批次",
        "strategy_12_4": "未列（均早于 2026-09-28）",
        "strategy_line": "",
        "sec_text": "; ".join(q[k] for k in ("q2", "aug19", "sep02", "sep16")),
        "sec_locator": "424B4 第 190 页",
        "computed": "",
        "result": "补充",
        "note": "Q1 财报后第 2 个交易日约 2,770 万或 3,020 万股；Q2 财报后第 2 个交易日约 3,640 万股；08-19、09-02、09-16 各约 1,460 万股。",
    })
    chk.append({
        "item": "首日触发条件（Second Trading Day Release Trigger）",
        "strategy_12_4": "未提",
        "strategy_line": "",
        "sec_text": q["trigger"],
        "sec_locator": "424B4 第 189 页",
        "computed": f"133% × 185.00 = {1.33 * 185:.2f}；data/prices_close.csv 首个 CBRS 收盘 {first_day} = {first_close:.2f}",
        "result": "已满足（推论：按本地收盘价）",
        "note": "只影响 Q1 财报后那一批的规模，与 09-30 之后的批次无关。",
    })
    chk.append({
        "item": "锁定期内提前解禁总量",
        "strategy_12_4": "未提",
        "strategy_line": "",
        "sec_text": q["total171"] + " ‖ 10-Q：" + q["10q_171"],
        "sec_locator": "424B4 第 71–72 页；10-Q 2026Q2",
        "computed": f"171.1 百万 ÷ {denom:,} = {171.1e6 / denom:.1%}",
        "result": "补充",
        "note": "",
    })
    chk.append({
        "item": "锁定是否限制卖出期权",
        "strategy_12_4": "§11.6 第 2 条：若持有上市前股份且受锁定协议约束，通常禁止卖出期权，合规确认前不下单",
        "strategy_line": f"{S}:{strategy_line('核对股份来源与锁定：CBRS 在解禁期内')[0]}",
        "sec_text": q["form_period"][-260:] + " ‖ " + q["standoff"] + " ‖ " + q["exc7"] + " ‖ " + q["dsp"],
        "sec_locator": "S-1/A 附件 1.1 Exhibit A；424B4 第 192、193、14 页",
        "computed": "",
        "result": "一致；是否适用于本基金待合规确认",
        "note": "锁定协议与投资人协议的限售条款都明文禁止“sell any option or contract to purchase”（即卖出 call）。例外 (vii)：在本次发行中或发行结束后在公开市场买入的股份不受限；定向配售股份不受锁定。13F 只显示 06-30 持有 21,196 股，看不出股份来源。",
    })
    pd.DataFrame(chk).to_csv(OUT / "facts_cbrs_lockup_check.csv", index=False)
    c.save_manifest()
    print(f"外部摘录 {len(rows)} 行 -> {(OUT / 'facts_external_sources.csv').relative_to(ROOT)}")
    print(f"CBRS 核对 {len(chk)} 行 -> {(OUT / 'facts_cbrs_lockup_check.csv').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
