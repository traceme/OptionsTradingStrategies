"""一次性：给现有 DoltHub 采集树事后补写 _COMPLETE.json（OPT-04，2026-09-28）。

树：data/options/iv_history/raw/dolthub/
  核心六只（dolthub_provider --chains，2026-09-27 晚结束）与同业十二只（src/phaseB2/fetch_peers_dolthub.py，
  2026-09-27 23:24:59 结束）。当时的采集器不写完成标记——Codex 正是在 18:35:54、采集结束前冻结了这棵树。

补写前核对（任一不满足则不写、退出码 3）：
  1. 没有 _COMPLETE.json、没有 _IN_PROGRESS_*（除非 --force）。
  2. 核心六只链文件数 = PLAN OPT-04 的期望值：INTC 1238、NVDA 1238、GOOGL 1236、MU 1233、LITE 1224、TSM 176。
  3. 同业十二只链文件数 = peers_progress.json 的 chain_files_present（first）+ chain_files_present_last，
     且 phase = chains_last_done、chain_stamps_done = chain_stamps_total。
  4. 核心六只目录最后写入 ≤ 2026-09-27 18:43:59；整棵树最后写入 ≤ 2026-09-27 23:25:00（此后没有写入）。
用法：python3 -W ignore src/backfill_dolthub_marker.py [--force]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import io_guard as g  # noqa: E402

TREE = g.ROOT / "data" / "options" / "iv_history" / "raw" / "dolthub"
CORE_EXPECTED = {"INTC": 1238, "NVDA": 1238, "GOOGL": 1236, "MU": 1233, "LITE": 1224, "TSM": 176}
CORE_LAST_MAX = "2026-09-27 18:43:59"
TREE_LAST_MAX = "2026-09-27 23:25:00"


def ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="marker already present: overwrite it")
    a = ap.parse_args()
    if (TREE / g.MARKER).exists() and not a.force:
        print(f"[backfill] REFUSED: {g.rel(TREE)}/{g.MARKER} already exists", file=sys.stderr)
        sys.exit(g.REFUSE_EXIT)
    inprog = sorted(p.name for p in TREE.glob(f"{g.INPROG_PREFIX}*.json"))
    problems = [f"collection in progress: {inprog}"] if inprog else []

    scan = g.scan_tree(TREE)
    grp = scan["groups"]
    check = {}
    for t, exp in CORE_EXPECTED.items():
        act = grp.get(f"option_chain/{t}", {}).get("n_files", 0)
        check[t] = {"expected": exp, "actual": act, "source": "PLAN.md OPT-04", "ok": act == exp}
    prog = json.loads((TREE / "peers_progress.json").read_text())
    first, last = prog.get("chain_files_present", {}), prog.get("chain_files_present_last", {})
    for t in sorted(set(first) | set(last)):
        exp = int(first.get(t, 0)) + int(last.get(t, 0))
        act = grp.get(f"option_chain/{t}", {}).get("n_files", 0)
        check[t] = {"expected": exp, "actual": act, "ok": act == exp,
                    "source": "peers_progress.json chain_files_present + chain_files_present_last"}
    listed = {f"option_chain/{t}" for t in check}
    unlisted = sorted(k for k in grp if k.startswith("option_chain/") and k not in listed)
    if unlisted:
        problems.append(f"chain dirs without an expected count: {unlisted}")
    problems += [f"{t}: {c['actual']} files != expected {c['expected']} ({c['source']})" for t, c in check.items() if not c["ok"]]
    if prog.get("phase") != "chains_last_done" or prog.get("chain_stamps_done") != prog.get("chain_stamps_total"):
        problems.append(f"peers_progress.json not finished: phase={prog.get('phase')} "
                        f"{prog.get('chain_stamps_done')}/{prog.get('chain_stamps_total')}")

    core_mt = max(datetime.fromisoformat(grp[f"option_chain/{t}"]["last_write"]).timestamp() for t in CORE_EXPECTED)
    if core_mt > ts(CORE_LAST_MAX):
        problems.append(f"core chain dirs written after {CORE_LAST_MAX}: {g.iso(core_mt)}")
    if scan["last_write_epoch"] > ts(TREE_LAST_MAX):
        problems.append(f"tree written after {TREE_LAST_MAX}: {scan['last_write']}")
    if time.time() - scan["last_write_epoch"] < 600:
        problems.append("tree written within the last 10 minutes")
    if problems:
        print("[backfill] REFUSED, nothing written:\n  " + "\n  ".join(problems), file=sys.stderr)
        sys.exit(g.REFUSE_EXIT)

    marker = {
        "schema": "collection_complete/v1", "tree": g.rel(TREE), "status": "complete",
        "collector": "dolthub_provider (core 6: INTC NVDA GOOGL MU LITE TSM) + phaseB2/fetch_peers_dolthub (peers 12)",
        "backfilled": True,
        "note": ("事后补写（2026-09-28，OPT-04，src/backfill_dolthub_marker.py），不是采集器结束时写的。依据：核心六只链目录"
                 f"最后一次写入为 {g.iso(core_mt)}（GOOGL/2026-09-25.csv），此后这六个目录没有写入；同业十二只由 "
                 f"fetch_peers_dolthub.py 写入，整棵树最后一次写入为 {scan['last_write']}（peers_progress.json "
                 f"phase={prog.get('phase')}，stamps {prog.get('chain_stamps_done')}/{prog.get('chain_stamps_total')}），"
                 "此后没有写入。文件数按 PLAN OPT-04 期望值（核心）与 peers_progress.json（同业）逐只核对一致。"),
        "core_last_write": g.iso(core_mt),
        "written_at": g.iso(time.time()),
        "expected_check": check,
        "evidence": {"peers_progress.updated": prog.get("updated"), "peers_progress.phase": prog.get("phase"),
                     "option_chain_progress.json.mtime": g.iso((TREE / "option_chain_progress.json").stat().st_mtime)},
        "other_collectors_in_progress": [],
        **scan,
    }
    g.atomic_write_json(TREE / g.MARKER, marker)
    print(f"[backfill] wrote {g.rel(TREE)}/{g.MARKER}: n_files={scan['n_files']} core_last_write={g.iso(core_mt)} "
          f"tree_last_write={scan['last_write']}")
    for t, c in check.items():
        print(f"  {t:5s} {c['actual']:5d} / expected {c['expected']:5d}  ok={c['ok']}")


if __name__ == "__main__":
    main()
