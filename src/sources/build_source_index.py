"""OPT-12：STRATEGY §12.4 中标"已确认"或"招股书"事件的原文存档与台账（2026-09-28）。

范围只取 §12.4 状态列含"已确认"或"招股书"的行：
  09-30 MU 财报（已确认）；09-30 / 10-14 / 10-28 / 11-10 CBRS 解禁（招股书 424B4，分母取 2026-08-05 10-Q 封面）；
  10-15 TSM 财报（已确认）；10-27~28 FOMC（已确认）；11-17 NVDA 财报（已确认）。
"IR 日历""yfinance 已列""估算""规则"的行不在范围内。

来源处理：
  * Codex 已存档的原文（同级目录 OptionsTradingStrategies-codex，只读）：只引用路径与 sha256，不重新抓取；
    sha256 与 Codex 自己的清单（source_index.json / transfer_manifest.json）核对。
  * 其余用 --fetch 取回一次，原始字节存入 data/sources/2026-09-28/，记 URL、取回时间（UTC）、HTTP 状态、sha256。
    User-Agent 如实声明为脚本，不伪装浏览器，也不发送任何个人邮箱；被拦截（403）的只登记，不绕过。
  * 每条记录写明原文里支持该事件的句子（逐字）与行号；找不到时 supports_event = false，并写明原因。

用法（项目根目录，Python 3.12）：
  python3 -W ignore src/sources/build_source_index.py --fetch    # 取回缺失的原文并写 index.json（已存在的文件不重取、不覆盖）
  python3 -W ignore src/sources/build_source_index.py            # 只核对：重算 sha256、重找证据句；不联网、不写原文
退出码：0 通过；1 有文件缺失、哈希不符或证据句找不到（supports_event 与台账不一致）；3 拒绝覆盖已有 index.json。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CX = ROOT.parent / "OptionsTradingStrategies-codex"  # 同级目录下的 Codex 研究（只读）
OUT = ROOT / "data" / "sources" / "2026-09-28"
INDEX = OUT / "index.json"
UA = "OptionsTradingStrategies-research-archive/1.0 (python-urllib; one-off archival of public event pages; no contact)"
sys.path.insert(0, str(ROOT / "src"))

SRC_STRATEGY = "research/STRATEGY_OPTION_SELLING.md §12.4"

# 每条来源：kind = codex（引用 Codex 存档）| fetch（本脚本取回）| blocked（取回被拦，只登记）
SOURCES = [
    dict(id="mu_fq4_fy26_call_date", kind="codex",
         events=["2026-09-30 MU 财报（盘后）— §12.4 状态：已确认"],
         path="work/raw/batch2_0.txt", codex_manifest=("work/migration/transfer_manifest.json", "work/raw/batch2_0.txt"),
         url="https://investors.micron.com/news/press-release/2026/Micron-Technology-to-Report-Fiscal-Fourth-Quarter-Results-on-September-30-2026/default.aspx",
         evidence=[r"announced today that it will hold its fiscal fourth quarter earnings conference call on Wednesday, Sep\. 30, 2026, at 2:30 p\.m\. Mountain time"],
         note="Codex 存的是网页检索结果中该新闻稿的正文摘录（发布日 2026-08-26），不是 IR 页面整页。2:30 p.m. MT = 美东 16:30，即盘后。"
              "本脚本直接取 IR 页面返回 403（Q4 平台的反自动化拦截），未重取。"),
    dict(id="cbrs_10q_2026q2", kind="codex",
         events=["CBRS 解禁比例的分母：2026-08-05 10-Q 封面 A、B、N 三类合计 237,564,041 股（§12.4 09-30 行）",
                 "锁定期定义：Q3 财报后第 2 个交易日与招股书日 + 180 天较早者；锁定期内提前解禁合计最多约 1.711 亿股（佐证 11-10 行）"],
         path="work/raw/2026-09-27-intc-followup/CBRS-10q.txt",
         codex_manifest=("work/data/2026-09-27-intc-followup/source_index.json", "work/raw/2026-09-27-intc-followup/CBRS-10q.txt"),
         url="https://www.sec.gov/Archives/edgar/data/2021728/000162828026056357/cbrs-20260630.htm",
         evidence=[r"112,247,109 shares of Class A common stock.{0,120}111,601,424 shares of Class B common stock.{0,120}13,715,508 shares of Class N",
                   r"for a period ending on the earlier of \(i\) 6:00 a\.m\. Eastern Time on the second trading day following our release of earnings for the quarter ending September 30, 2026 or \(ii\) 180 days after the date of the Prospectus",
                   r"we estimate an aggregate of up to approximately 171\.1 million shares will be released from lock-up agreements"],
         note="10-Q 不含 09-30、10-14、10-28 三批各约 1,940 万股的具体日期，这三批只见于 424B4（下一条）。"),
    dict(id="cbrs_424b4_prospectus", kind="blocked",
         events=["2026-09-30 / 10-14 / 10-28 CBRS 三批提前解禁（各约 1,940 万股）与 11-10 剩余锁定股解禁 — §12.4 状态：招股书"],
         url="https://www.sec.gov/Archives/edgar/data/2021728/000162828026035214/",
         accession="0001628280-26-035214（424B4，2026-05-14）",
         note="未存档。SEC EDGAR 要求 User-Agent 带联系邮箱，本脚本如实声明的 UA 返回 403（Undeclared Automated Tool）；"
              "没有使用用户邮箱，也没有伪装浏览器。Codex 未存档这份文件。批次日期目前只有 D_events.md（2026-09-27 WebFetch 读取）"
              "这一处二手记录。补救：由人工用浏览器下载 424B4 的 Shares Eligible for Future Sale 一节存入本目录，并补 sha256。"),
    dict(id="tsmc_financial_calendar", kind="blocked",
         events=["2026-10-15 TSM 财报（美东盘前）— §12.4 状态：已确认"],
         url="https://investor.tsmc.com/english/financial-calendar",
         webfetch_observation=("2026-09-28 用 WebFetch 读取（经模型转写，非逐字原文）：\"October 15, 2026 (Thursday) - "
                               "TSMC 3Q'26 Results - Earnings Conference and Conference Call at 14:00-15:30\"；同页另列 10-08、11-10 月营收。"),
         note="未存档原文：直接取回返回 403（Cloudflare 挑战页）。Codex 未存档该页（2026-09-28-tsm 目录中没有日历页）。"
              "14:00 台北 = 美东 02:00，即盘前。"),
    dict(id="fomc_calendars", kind="fetch",
         events=["2026-10-27~28 FOMC — §12.4 状态：已确认"],
         url="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", file="federalreserve_fomccalendars.htm",
         evidence=[r"2026 FOMC Meetings.{0,1500}?October\s+27-28"],
         also_found=[(r"2026 FOMC Meetings.{0,2000}?December\s+8-9\*", "同页列出 2026-12-08~09 会议；§12.4 该行状态写\"须核对\"，据此可改为已确认（本任务未改文档）")],
         note="美联储官网原页。"),
    dict(id="nvda_q2fy27_release", kind="fetch",
         events=["2026-11-17 NVDA 财报 — §12.4 状态：已确认；K_state_snapshot.csv 与 earnings_dates.csv 记出处为\"nvidianews.nvidia.com 8/26 公告电话会 11-17\""],
         url="https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-second-quarter-fiscal-2027",
         file="nvidianews_q2fy27_results_2026-08-26.html",
         evidence=[r"November\s+17,\s+2026|Nov\.\s+17,\s+2026|11/17/2026"],
         expect_support=False,
         context=[r"available for replay until NVIDIA.{1,3}s conference call to discuss its financial results for its third quarter of fiscal 2027"],
         note="8/26 新闻稿原文不含 11-17：只写\"replay until NVIDIA's conference call to discuss its financial results for its third quarter of fiscal 2027\"。"
              "investor.nvidia.com 活动页直接取回 403，WebFetch（2026-09-28）读到的页面没有活动列表（由脚本渲染）。"
              "因此\"11-17 已确认\"目前没有存档的一手依据，下单前须人工在 IR 活动页核对。"),
]


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def html_text(raw: bytes) -> str:
    t = raw.decode("utf-8", errors="replace")
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t))


def find_evidence(raw: bytes, patterns: list[str], is_html: bool) -> list[dict]:
    text = html_text(raw) if is_html else raw.decode("utf-8", errors="replace")
    flat = re.sub(r"\s+", " ", text)
    out = []
    for pat in patterns:
        m = re.search(pat, flat, flags=re.S)
        if not m:
            out.append(dict(pattern=pat, found=False))
            continue
        quote = m.group(0)
        if len(quote) > 400:
            quote = quote[:120] + " … " + quote[-200:]
        line = None
        if not is_html:  # 文本文件：给出原文件行号（取匹配结尾所在行）
            tail = re.escape(m.group(0)[-40:]).replace(r"\ ", r"\s+")
            mm = re.search(tail, text)
            if mm:
                line = text.count("\n", 0, mm.start()) + 1
        out.append(dict(pattern=pat, found=True, quote=quote, line=line))
    return out


def codex_manifest_sha(mpath: str, fpath: str) -> str | None:
    p = CX / mpath
    if not p.exists():
        return None
    d = json.loads(p.read_text())
    rows = d["files"] if isinstance(d, dict) and "files" in d else d
    for r in rows:
        if r.get("path") == fpath:
            return r.get("sha256")
    return None


def fetch(url: str) -> tuple[int, bytes, str]:
    import ssl
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type", "")


def build(do_fetch: bool) -> tuple[dict, list[str]]:
    problems = []
    entries = []
    old = json.loads(INDEX.read_text()) if INDEX.exists() else {}
    old_by_id = {e["id"]: e for e in old.get("sources", [])}
    for s in SOURCES:
        e = {k: v for k, v in s.items() if k not in ("evidence", "also_found", "codex_manifest", "context", "expect_support")}
        if s["kind"] == "codex":
            p = CX / s["path"]
            e["path"] = f"../OptionsTradingStrategies-codex/{s['path']}"
            if not p.exists():
                problems.append(f"{s['id']}: Codex 文件不存在 {p}")
                e["status"] = "missing"
                entries.append(e)
                continue
            raw = p.read_bytes()
            e["bytes"], e["sha256"] = len(raw), sha256(raw)
            want = codex_manifest_sha(*s["codex_manifest"])
            e["codex_recorded_sha256"] = want
            e["codex_manifest"] = s["codex_manifest"][0]
            e["sha256_matches_codex_manifest"] = (want == e["sha256"]) if want else None
            if want and want != e["sha256"]:
                problems.append(f"{s['id']}: sha256 与 Codex 清单不符")
            e["file_mtime"] = datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")
            e["evidence"] = find_evidence(raw, s["evidence"], is_html=False)
            e["status"] = "codex_archive"
        elif s["kind"] == "fetch":
            f = OUT / s["file"]
            e["path"] = f.relative_to(ROOT).as_posix()
            prev = old_by_id.get(s["id"], {})
            if not f.exists():
                if not do_fetch:
                    problems.append(f"{s['id']}: 原文 {e['path']} 不存在（先运行 --fetch）")
                    e["status"] = "missing"
                    entries.append(e)
                    continue
                code, raw, ctype = fetch(s["url"])
                e["http_status"], e["content_type"] = code, ctype
                e["retrieved_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                e["user_agent"] = UA
                if code != 200:
                    problems.append(f"{s['id']}: HTTP {code}，未存档")
                    e["status"] = f"blocked_http_{code}"
                    entries.append(e)
                    continue
                OUT.mkdir(parents=True, exist_ok=True)
                tmp = f.with_suffix(f.suffix + ".tmp")
                tmp.write_bytes(raw)
                os.replace(tmp, f)
            else:
                raw = f.read_bytes()
                for k in ("http_status", "content_type", "retrieved_at_utc", "user_agent"):
                    if k in prev:
                        e[k] = prev[k]
                if prev.get("sha256") and prev["sha256"] != sha256(raw):
                    problems.append(f"{s['id']}: 存档文件 sha256 与台账不符（{prev['sha256'][:12]}… → {sha256(raw)[:12]}…）")
            e["bytes"], e["sha256"] = len(raw), sha256(raw)
            e["evidence"] = find_evidence(raw, s["evidence"], is_html=True)
            if s.get("also_found"):
                e["also_found"] = [dict(ev, note=n) for ev, (pat, n) in zip(find_evidence(raw, [a[0] for a in s["also_found"]], True), s["also_found"])]
            if s.get("context"):
                e["context"] = find_evidence(raw, s["context"], is_html=True)
            e["status"] = "archived"
        else:
            e["status"] = "not_archived"
        if s["kind"] != "blocked":
            found = all(ev["found"] for ev in e.get("evidence", []))
            e["supports_event"] = found
            want_support = s.get("expect_support", True)
            if found != want_support:
                problems.append(f"{s['id']}: 证据句{'找到' if found else '找不到'}，与台账预期（supports_event={want_support}）不一致")
            if s.get("context") and not all(c["found"] for c in e.get("context", [])):
                problems.append(f"{s['id']}: 上下文句找不到")
        else:
            e["supports_event"] = None
        entries.append(e)
    idx = dict(
        schema="sources-index/1",
        created_by="src/sources/build_source_index.py",
        scope=f"{SRC_STRATEGY} 状态为\"已确认\"或\"招股书\"的事件；其余状态（IR 日历、估算、规则、yfinance 已列）不收",
        policy="Codex 已存档的原文只引用路径与 sha256，不重新抓取；其余如实声明 UA 取回一次，被拦截的只登记不绕过",
        sources=entries,
        summary=dict(n_sources=len(entries),
                     archived_here=sum(e["status"] == "archived" for e in entries),
                     codex_archive=sum(e["status"] == "codex_archive" for e in entries),
                     not_archived=sum(e["status"] == "not_archived" for e in entries),
                     events_without_archived_primary_support=[ev for e in entries if e.get("supports_event") is not True for ev in e["events"]]),
    )
    return idx, problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="取回缺失的原文并写 index.json")
    ap.add_argument("--force", action="store_true", help="允许改写已有 index.json（原文文件始终不覆盖）")
    a = ap.parse_args()
    idx, problems = build(a.fetch)
    if a.fetch:
        if INDEX.exists() and not a.force:
            old = json.loads(INDEX.read_text())
            if json.dumps(old.get("sources"), sort_keys=True) != json.dumps(idx["sources"], sort_keys=True):
                print(f"[sources] 拒绝覆盖已有 {INDEX.relative_to(ROOT)}（内容不同）；确认后加 --force", file=sys.stderr)
                sys.exit(3)
        idx["written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        OUT.mkdir(parents=True, exist_ok=True)
        tmp = INDEX.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, INDEX)
        print(f"[sources] wrote {INDEX.relative_to(ROOT)}")
    else:
        if not INDEX.exists():
            problems.append("index.json 不存在（先运行 --fetch）")
        else:
            old = json.loads(INDEX.read_text())
            if json.dumps(old.get("sources"), sort_keys=True) != json.dumps(idx["sources"], sort_keys=True):
                problems.append("index.json 与现场重算不一致（文件、哈希或证据句有变化）")
    for e in idx["sources"]:
        ev = "; ".join(f"{'✓' if x['found'] else '✗'} L{x.get('line')}" for x in e.get("evidence", []))
        print(f"  {e['id']:26s} {e['status']:14s} supports={e.get('supports_event')} {e.get('sha256', '')[:16]} {ev}")
    for p in problems:
        print("  PROBLEM:", p)
    import verify_status as VS
    code = VS.finish(OUT, "verify_sources", len(idx["sources"]), problems,
                     "范围：§12.4 已确认/招股书事件的原文存档是否在、哈希是否不变、原文里是否有支持该事件的句子；"
                     "被拦截未存档的来源（424B4、TSMC 日历）只登记，不计为失败。",
                     outputs=[INDEX], extra=dict(summary=idx["summary"]))
    sys.exit(code)


if __name__ == "__main__":
    main()
