"""cc14 事实层的原文存档（只取公开页面，一次性抓取，缓存优先）。

联网规则（任务硬约束）：
- 非 SEC 网站：UA 如实写明研究用途（沿用项目现有写法），不带邮箱，不登录、不绕过付费墙、不伪装浏览器；
  请求 403/404 只登记，不绕过。两次请求间隔 >= 3 秒（ibkrguides robots.txt 的 Crawl-Delay: 3，统一沿用）。
- SEC EDGAR：一律经 src/cc_overvalued/options/sec_client.py（UA 邮箱只从 config/sec_contact.local 读取，
  不写进任何输出）。只把它的存档目录改指到 data/cc14/raw/web/sec/，不改该文件本身。
- 已存在的文件不重取；要重取就手工删掉对应文件。
存档：data/cc14/raw/web/<子目录>/<文件名>；清单：data/cc14/raw/web/_manifest.json（url、取回时间 UTC、http 状态、sha256、字节数）。
每一次失败的取回（非 200 或异常）都追加到清单的 failed_fetches（url、http 状态、错误、尝试时间 UTC、存档相对路径、source_id），
不覆盖历史；报告里凡说"未取回"的地方都从这里读，不写死。
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "data" / "cc14" / "raw" / "web"
MANIFEST = WEB / "_manifest.json"
WEB_UA = "OptionsTradingStrategies research (one-off archival of a public page; no login)"
MIN_INTERVAL = 3.0

_last = [0.0]
_sec = [None]


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(Path(p).read_bytes())


def load_manifest() -> dict:
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    return {"schema": "cc14-web-raw/1", "user_agent_web": WEB_UA,
            "user_agent_sec": "OptionsTradingStrategies research <email from config/sec_contact.local, redacted>",
            "rate_limit": f"web: >= {MIN_INTERVAL}s between requests; SEC: sec_client (<= 4 req/s)",
            "files": {}}


def save_manifest(man: dict) -> None:
    WEB.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def record_failure(man: dict, rel: str, rec: dict, sid: str = "") -> None:
    """登记一次失败的取回：files[rel] 存最新状态，failed_fetches 追加一条（按 rel + 尝试时间去重，不覆盖历史）。"""
    if sid:
        rec["source_id"] = sid
    man["files"][rel] = rec
    ent = {"rel": rel, "source_id": rec.get("source_id", ""), "url": rec.get("url", ""),
           "final_url": rec.get("final_url", ""), "method": rec.get("method", "GET"),
           "http_status": rec.get("http_status"), "error": rec.get("error", ""),
           "attempted_at_utc": rec.get("retrieved_at_utc", "")}
    lst = man.setdefault("failed_fetches", [])
    if not any(e["rel"] == rel and e["attempted_at_utc"] == ent["attempted_at_utc"] for e in lst):
        lst.append(ent)


def migrate_failures(man: dict) -> int:
    """把旧清单里只记在 files[rel] 上的失败（有 error、存档文件不存在）补登到 failed_fetches。返回补登条数。"""
    n0 = len(man.get("failed_fetches", []))
    for rel, rec in sorted(man["files"].items()):
        if rec.get("error") and not (WEB / rel).exists():
            record_failure(man, rel, rec)
    return len(man["failed_fetches"]) - n0 if "failed_fetches" in man else 0


def failures(man: dict) -> list[dict]:
    """仍未取回的原文（存档文件不存在）的全部失败记录，按尝试时间排序。"""
    return sorted((e for e in man.get("failed_fetches", []) if not (WEB / e["rel"]).exists()),
                  key=lambda e: (e["attempted_at_utc"], e["rel"]))


def _sec_client():
    """经 sec_client 取 SEC 文件：只把模块级存档目录改指到本目录（不改 sec_client.py）。"""
    if _sec[0] is None:
        sys.path.insert(0, str(ROOT / "src" / "cc_overvalued" / "options"))
        import sec_client  # noqa: E402
        sec_client.RAW = WEB / "sec"
        sec_client.MANIFEST = WEB / "sec" / "_sec_manifest.json"
        _sec[0] = sec_client.SecClient()
    return _sec[0]


def fetch(url: str, rel: str, man: dict, offline: bool = False, sid: str = "") -> Path | None:
    """取回 url 存为 WEB/rel；已存在则不发请求。rel 以 'sec/' 开头的走 sec_client。
    返回本地路径；失败返回 None（清单登记错误，不绕过）。offline=True 时只用已有存档。"""
    path = WEB / rel
    rec = man["files"].get(rel, {})
    if path.exists():
        b = path.read_bytes()
        rec.update(url=url, sha256=sha256_bytes(b), bytes=len(b))
        rec.setdefault("retrieved_at_utc", datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"))
        man["files"][rel] = rec
        return path
    if offline:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    if rel.startswith("sec/"):
        try:
            b = _sec_client().fetch(url, rel[len("sec/"):])
            man["files"][rel] = {"url": url, "http_status": 200, "retrieved_at_utc": now_utc(),
                                 "sha256": sha256_bytes(b), "bytes": len(b), "via": "sec_client"}
            _sec[0].save_manifest()
            return path
        except Exception as e:  # noqa: BLE001
            record_failure(man, rel, {"url": url, "retrieved_at_utc": now_utc(), "error": str(e)[:200], "via": "sec_client"}, sid)
            return None
    wait = MIN_INTERVAL - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        r = requests.get(url, headers={"User-Agent": WEB_UA}, timeout=90)
    except Exception as e:  # noqa: BLE001
        _last[0] = time.monotonic()
        record_failure(man, rel, {"url": url, "retrieved_at_utc": now_utc(), "error": str(e)[:200]}, sid)
        return None
    _last[0] = time.monotonic()
    rec = {"url": url, "final_url": r.url, "http_status": r.status_code, "retrieved_at_utc": now_utc(),
           "content_type": r.headers.get("Content-Type", "")}
    if r.status_code != 200:
        rec["error"] = f"HTTP {r.status_code}（未绕过，只登记）"
        record_failure(man, rel, rec, sid)
        return None
    path.write_bytes(r.content)
    rec.update(sha256=sha256_bytes(r.content), bytes=len(r.content))
    man["files"][rel] = rec
    return path


def flat_text(b: bytes | str) -> str:
    """HTML → 单行纯文本（去 script/style 与标签，合并空白）。"""
    t = b.decode("utf-8", "ignore") if isinstance(b, bytes) else b
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<ix:header>.*?</ix:header>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t).replace("\xa0", " ").replace("​", " ")
    return re.sub(r"\s+", " ", t).strip()


def find_quote(text: str, pattern: str, before: int = 0, after: int = 0, maxlen: int = 700) -> str | None:
    """按正则在纯文本里找原文；返回匹配（前后各扩 before/after 字符，截到 maxlen）。找不到返回 None。"""
    m = re.search(pattern, text, flags=re.I | re.S)
    if not m:
        return None
    s = text[max(0, m.start() - before): m.end() + after]
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= maxlen else s[:maxlen] + " …"


def fetch_post_json(url: str, body: dict, rel: str, man: dict, offline: bool = False, sid: str = "") -> Path | None:
    """公开 JSON 接口的 POST 查询（FINRA 等），结果存为 WEB/rel；请求体记入清单。"""
    path = WEB / rel
    if path.exists():
        b = path.read_bytes()
        rec = man["files"].get(rel, {})
        rec.update(url=url, request_body=body, sha256=sha256_bytes(b), bytes=len(b))
        man["files"][rel] = rec
        return path
    if offline:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    wait = MIN_INTERVAL - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        r = requests.post(url, headers={"User-Agent": WEB_UA, "Accept": "application/json",
                                        "Content-Type": "application/json"}, data=json.dumps(body), timeout=90)
    except Exception as e:  # noqa: BLE001
        _last[0] = time.monotonic()
        record_failure(man, rel, {"url": url, "method": "POST", "request_body": body, "retrieved_at_utc": now_utc(),
                                  "error": str(e)[:200]}, sid)
        return None
    _last[0] = time.monotonic()
    rec = {"url": url, "method": "POST", "request_body": body, "http_status": r.status_code,
           "retrieved_at_utc": now_utc()}
    if r.status_code != 200:
        rec["error"] = f"HTTP {r.status_code}（未绕过，只登记）"
        record_failure(man, rel, rec, sid)
        return None
    path.write_bytes(r.content)
    rec.update(sha256=sha256_bytes(r.content), bytes=len(r.content))
    man["files"][rel] = rec
    return path
