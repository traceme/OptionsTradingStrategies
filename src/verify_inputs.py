"""verify_inputs — 与冻结清单逐文件比对，发现漂移以非零码退出（OPT-04，2026-09-28）。

漂移 = 清单内文件缺失、字节数或 sha256 不同；或清单所列目录（scope_trees）里多出文件。
只有 mtime 变了、内容相同，记为 warning，不算漂移。清单本身的哈希与旁边的 .sha256 不一致也算失败。

退出码：0 通过；1 有漂移；2 清单缺失或无法读取。
默认清单：research/manifests/CURRENT 第一列写的文件名（现行冻结版本由它指定，不靠文件名排序）；CURRENT 不存在时取
文件名最新的 inputs_*.json。
--expect-drift：核对旧清单时用。列出的文件必须内容不同（证明旧清单记录的是切换前的字节），其余文件必须一致；
两条都满足才算通过。用于证明一次有意的输入切换只改了预期的文件（2026-09-28 IV 主表切换为"真实快照优先"）。
用法：
  python3 -W ignore src/verify_inputs.py                                   # CURRENT 指定的清单
  python3 -W ignore src/verify_inputs.py --manifest research/manifests/inputs_2026-09-28.json
  python3 -W ignore src/verify_inputs.py --root <副本根目录> --manifest <清单>   # 核对副本
  python3 -W ignore src/verify_inputs.py --json <输出路径>                  # 另写机器可读结果
  python3 -W ignore src/verify_inputs.py --manifest research/manifests/inputs_2026-09-28.json \
      --expect-drift data/options/iv_history/iv30_daily_master.csv data/options/iv_history/iv30_daily_all_sources.csv
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import io_guard as g  # noqa: E402
from freeze_inputs import sha256_rows  # noqa: E402

CAVEAT = "只证明输入字节与冻结时一致；不证明数据正确，也不证明策略结论成立。"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--root", default=str(g.ROOT))
    ap.add_argument("--json", default=None, help="also write the result as JSON to this path")
    ap.add_argument("--expect-drift", nargs="+", default=[], metavar="PATH",
                    help="files that must differ from this manifest (intended switch); everything else must match")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    if a.manifest:
        mp = Path(a.manifest)
        if not mp.is_absolute() and not mp.exists():
            mp = g.ROOT / mp
    else:
        mdir = g.ROOT / "research" / "manifests"
        cur = mdir / "CURRENT"
        if cur.exists():
            mp = mdir / cur.read_text(encoding="utf-8").split()[0]
        else:
            cands = sorted(mdir.glob("inputs_*.json"))
            if not cands:
                print("[verify_inputs] no manifest under research/manifests/", file=sys.stderr)
                sys.exit(2)
            mp = cands[-1]
    try:
        raw = mp.read_bytes()
        man = json.loads(raw)
    except Exception as e:
        print(f"[verify_inputs] cannot read manifest {mp}: {e}", file=sys.stderr)
        sys.exit(2)
    msha = hashlib.sha256(raw).hexdigest()

    failures, warnings = [], []
    side = mp.with_suffix(".sha256")
    if side.exists():
        want = side.read_text().split()[0]
        if want != msha:
            failures.append({"path": g.rel(mp), "kind": "manifest_hash", "expected": want, "actual": msha})
    else:
        warnings.append({"path": g.rel(mp), "kind": "no_sidecar_sha256"})

    listed = set()
    for e in man["files"]:
        listed.add(e["path"])
        p = root / e["path"]
        if not p.is_file():
            failures.append({"path": e["path"], "kind": "missing"})
            continue
        st = p.stat()
        digest, _ = sha256_rows(p)
        if st.st_size != e["bytes"] or digest != e["sha256"]:
            failures.append({"path": e["path"], "kind": "content", "expected_bytes": e["bytes"], "actual_bytes": st.st_size,
                             "expected_sha256": e["sha256"], "actual_sha256": digest})
        elif g.iso(st.st_mtime) != e["mtime"]:
            warnings.append({"path": e["path"], "kind": "mtime_only", "expected": e["mtime"], "actual": g.iso(st.st_mtime)})
    for t in man.get("scope_trees", []):
        d = root / t["path"]
        for dirpath, dirnames, filenames in os.walk(d):
            for fn in filenames:
                if fn == ".DS_Store" or (g.is_transient(fn) and fn != g.MARKER):
                    continue
                rp = g.rel(Path(dirpath) / fn, root)
                if rp not in listed:
                    failures.append({"path": rp, "kind": "extra_file_in_frozen_tree"})

    expected, drifted = set(a.expect_drift), []
    if expected:
        drifted = [f for f in failures if f["path"] in expected and f["kind"] == "content"]
        failures = [f for f in failures if not (f["path"] in expected and f["kind"] == "content")]
        for p in sorted(expected - {f["path"] for f in drifted}):
            failures.append({"path": p, "kind": "expected_drift_absent"})
    res = {"status": "passed" if not failures else "failed", "manifest": g.rel(mp), "manifest_sha256": msha,
           "root": str(root), "n_checked": len(man["files"]), "n_failures": len(failures), "n_warnings": len(warnings),
           "expected_drift": sorted(expected), "n_expected_drift_seen": len(drifted),
           "failures": failures[:200], "warnings": warnings[:50], "caveat": CAVEAT}
    if a.json:
        g.atomic_write_json(Path(a.json), res)
    print(f"[verify_inputs] {res['status']}: {res['n_checked']} files checked against {res['manifest']} "
          f"(sha256 {msha[:16]}…), {len(failures)} failure(s), {len(warnings)} warning(s)"
          + (f", expected drift {len(drifted)}/{len(expected)}" if expected else ""))
    for f in failures[:20]:
        print(f"  FAIL {f['kind']}: {f['path']}")
    for w in warnings[:5]:
        print(f"  warn {w['kind']}: {w['path']}")
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()
