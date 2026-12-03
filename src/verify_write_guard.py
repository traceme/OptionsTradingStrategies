"""verify_write_guard — run_all_verify.sh 的只读守卫（OPT-05，2026-09-28）。

snapshot：记录 research/ 与 data/ 下每个文件的 (字节数, mtime_ns)。
compare：与快照比较；除核查脚本自己的记录文件（ALLOWED）外，任何新增、删除或改动都算违规，以退出码 1 报告。
核查脚本只重写各自的核查记录（spotchecks、V_*、F_verify_report 等），不应碰任何证据 CSV、报告或冻结输入。

用法：python3 src/verify_write_guard.py snapshot <快照.json>
      python3 src/verify_write_guard.py compare  <快照.json> [--json <结果.json>]
"""
from __future__ import annotations

import fnmatch
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ["research", "data"]
ALLOWED = [
    "research/*/V_status_*.json", "research/manifests/V_status_*.json", "data/sources/*/V_status_*.json",
    "research/phaseA/verify_spotchecks.csv", "research/phaseA/B2_verify_spotchecks.csv", "research/phaseA/F_verify_report.json",
    "research/phaseB/V_verify_phaseB1.csv", "research/phaseB/V_bootstrap_block_sensitivity.csv",
    "research/phaseB2/A_verify.csv", "research/phaseB2/A_verify_trace.csv", "research/phaseB2/A_verify_unassigned_trades.csv",
    "research/phaseB2/DE_verify.csv", "research/phaseB2/DE_verify_log.json", "research/phaseB2/DE_verify_placebo.csv",
    "research/strategy/V_verify_log.txt", "research/strategy/V_v5_doc_edits.json", "research/strategy/V_doc_numbers.csv",
    "research/cc14/V_current_week_checks.csv",
    "research/valuation/neocloud_2026-11-12/verification_checks.csv",
    "research/valuation/crwv_alt_2026-11-13/verification_checks.csv",
    "research/valuation/six_review_2026-11-14/verification_checks.csv",
    "research/cc14/sell/cards/revision_2026-11-15/verification_checks.csv",
    "research/cc14/sell/cards/classic_2026-11-15/verification_checks.csv",
    "research/cc14/sell/cards/methods_2026-11-15/verification_checks.csv",
    "research/valuation/six_weekly_2026-11-20/verification_checks.csv",
    "research/valuation/reassessment_2026-11-22/verification_checks.csv",
    "research/cc14/sell/cards/weekly_2026-11-20/verification_checks.csv",
    "research/cc14/sell/cards/reassessed_2026-11-22/verification_checks.csv",
    "research/valuation/six_weekly_2026-11-27/verification_checks.csv",
    "research/cc14/sell/cards/weekly_2026-11-27/verification_checks.csv",
    "research/logs/run_all_verify_*",
]
SKIP_NAMES = {".DS_Store"}


def snap() -> dict:
    out = {}
    for s in SCOPE:
        for dp, dn, fn in os.walk(ROOT / s):
            dn[:] = [d for d in dn if d != "__pycache__"]
            for f in fn:
                if f in SKIP_NAMES:
                    continue
                p = Path(dp) / f
                st = p.stat()
                out[p.relative_to(ROOT).as_posix()] = [st.st_size, st.st_mtime_ns]
    return out


def allowed(p: str) -> bool:
    return any(fnmatch.fnmatch(p, pat) for pat in ALLOWED)


def main():
    cmd, path = sys.argv[1], Path(sys.argv[2])
    if cmd == "snapshot":
        path.write_text(json.dumps(snap()))
        return 0
    before, after = json.loads(path.read_text()), snap()
    changed = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
    viol = [p for p in changed if not allowed(p)]
    res = {"status": "passed" if not viol else "failed", "n_files_before": len(before), "n_files_after": len(after),
           "changed_allowed": [p for p in changed if allowed(p)], "violations": viol}
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(f"[write_guard] {res['status']}: {len(before)} files watched; {len(res['changed_allowed'])} verify records rewritten; "
          f"{len(viol)} unexpected change(s)")
    for p in viol[:50]:
        print("  UNEXPECTED:", p)
    return 0 if not viol else 1


if __name__ == "__main__":
    sys.exit(main())
