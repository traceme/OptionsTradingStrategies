"""SEC EDGAR 取数的最小客户端（本任务专用）。

规则（任务硬约束）：
- 只用 requests（自带 certifi 证书），User-Agent = "OptionsTradingStrategies research <邮箱>"；
  邮箱只从 config/sec_contact.local 读取，不写进任何输出、日志、清单或文档。
- 每秒不超过 5 个请求（本客户端两次请求间隔 >= 0.25 秒，即 <= 4 次/秒）。
- 已存在的文件不重取（缓存优先），清单里记为 cached；需要重取时手工删掉该文件。
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "data" / "cc_overvalued" / "raw" / "sec"
MANIFEST = RAW / "_manifest.json"
UA_REDACTED = "OptionsTradingStrategies research <email from config/sec_contact.local, redacted>"
MIN_INTERVAL = 0.25  # 秒；<= 4 次/秒，低于 SEC 的 10 次/秒和任务的 5 次/秒


def _contact() -> str:
    p = ROOT / "config" / "sec_contact.local"
    email = p.read_text(encoding="utf-8").strip()
    if "@" not in email:
        raise SystemExit("config/sec_contact.local 里没有邮箱，停止（不发请求）")
    return email


class SecClient:
    def __init__(self) -> None:
        self._s = requests.Session()
        self._s.headers.update({
            "User-Agent": f"OptionsTradingStrategies research {_contact()}",
            "Accept-Encoding": "gzip, deflate",
        })
        self._last = 0.0
        RAW.mkdir(parents=True, exist_ok=True)
        self.manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {
            "schema": "cc_overvalued-sec-raw/1",
            "user_agent": UA_REDACTED,
            "rate_limit": f"min interval {MIN_INTERVAL}s between requests (<= 4 req/s)",
            "files": {},
        }

    def fetch(self, url: str, name: str) -> bytes:
        """取回 url 存为 RAW/name；已存在则直接读，不发请求。"""
        path = RAW / name
        if path.exists():
            b = path.read_bytes()
            rec = self.manifest["files"].get(name, {})
            rec.setdefault("url", url)
            rec["last_used_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            rec["sha256"] = hashlib.sha256(b).hexdigest()
            rec["bytes"] = len(b)
            self.manifest["files"][name] = rec
            return b
        wait = MIN_INTERVAL - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        r = self._s.get(url, timeout=60)
        self._last = time.monotonic()
        rec = {
            "url": url,
            "http_status": r.status_code,
            "content_type": r.headers.get("Content-Type", ""),
            "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if r.status_code != 200:
            rec["error"] = f"HTTP {r.status_code}"
            self.manifest["files"][name] = rec
            self.save_manifest()
            raise RuntimeError(f"{url} -> HTTP {r.status_code}")
        b = r.content
        path.write_bytes(b)
        rec.update(bytes=len(b), sha256=hashlib.sha256(b).hexdigest())
        self.manifest["files"][name] = rec
        self.save_manifest()
        return b

    def record_derived(self, name: str, source: str, note: str) -> None:
        b = (RAW / name).read_bytes()
        self.manifest["files"][name] = {
            "derived_from": source, "note": note,
            "written_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest(),
        }

    def save_manifest(self) -> None:
        MANIFEST.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=1), encoding="utf-8")
