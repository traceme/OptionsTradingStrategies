"""取回并存档 cc14 事实层的外部原文（一次性；已存档的不重取）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/facts/fetch_sources.py [--offline]
--offline：不联网，只核对已有存档并刷新清单的 sha256。
输出：data/cc14/raw/web/<子目录>/…，清单 data/cc14/raw/web/_manifest.json。
失败（403/404 等）只登记，不绕过：每次失败追加到清单的 failed_fetches（旧清单只记在 files 上的失败，运行时补登）；
build_facts.py 对缺失的原文标"未取回"，并从 failed_fetches 读取 URL、状态与时间。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import archive as A  # noqa: E402
from sources import FINRA_SI, SOURCES  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args()
    man = A.load_manifest()
    n_mig = A.migrate_failures(man)
    ok, bad = 0, []
    for sid, s in SOURCES.items():
        p = A.fetch(s["url"], s["rel"], man, offline=a.offline, sid=sid)
        man["files"].setdefault(s["rel"], {})["source_id"] = sid
        if p is None:
            bad.append((sid, man["files"].get(s["rel"], {}).get("error", "未存档")))
        else:
            ok += 1
    p = A.fetch_post_json(FINRA_SI["url"], FINRA_SI["body"], FINRA_SI["rel"], man, offline=a.offline, sid=FINRA_SI["id"])
    man["files"].setdefault(FINRA_SI["rel"], {})["source_id"] = FINRA_SI["id"]
    if p is None:
        bad.append((FINRA_SI["id"], man["files"].get(FINRA_SI["rel"], {}).get("error", "未存档")))
    else:
        ok += 1
    man["last_run_utc"] = A.now_utc()
    A.save_manifest(man)
    print(f"存档可用 {ok} 个；未取回 {len(bad)} 个；清单 failed_fetches 共 {len(man.get('failed_fetches', []))} 条（本次补登旧记录 {n_mig} 条）")
    for sid, err in bad:
        print(f"  未取回：{sid}：{err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
