"""verify_status — 各 verify 脚本统一的机器可读核查状态（OPT-05，2026-09-28）。

每个 verify 结束时调用 finish()，写 research/<阶段>/V_status_<脚本名>.json，并返回退出码（0 通过，1 有失败）。
一个阶段目录下可能有多个 verify（例如 phaseA 有三个），所以文件名带脚本名。

字段：status、script、n_checks、n_failures、failures（最多 200 条）、caveat、inputs_manifest、inputs_manifest_sha256、
generated_at，以及调用方给的 outputs / extra。
inputs_manifest 取 research/manifests/ 下最新的 inputs_*.json，sha256 是清单文件本身的哈希（与 .sha256 旁注同口径）。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_DIR = ROOT / "research" / "manifests"
CAVEAT_BASE = "只证明所列核查项与当前输入、输出文件一致（算术、口径、独立复算）；不证明策略有效，也不预测未来收益。"


def manifest_info() -> tuple[str | None, str | None]:
    cands = sorted(MANIFEST_DIR.glob("inputs_*.json"))
    if not cands:
        return None, None
    mp = cands[-1]
    return mp.relative_to(ROOT).as_posix(), hashlib.sha256(mp.read_bytes()).hexdigest()


def _rel(p) -> str:
    p = Path(p)
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def finish(stage_dir, script: str, n_checks: int, failures: list, caveat: str,
           outputs: list | None = None, extra: dict | None = None) -> int:
    """写 V_status_<script>.json；返回退出码。failures 为空且 n_checks > 0 才算通过。"""
    stage_dir = Path(stage_dir)
    mrel, msha = manifest_info()
    ok = (len(failures) == 0) and n_checks > 0
    status = {
        "status": "passed" if ok else "failed",
        "script": script,
        "n_checks": int(n_checks),
        "n_failures": len(failures),
        "failures": [f if isinstance(f, (str, dict)) else str(f) for f in failures[:200]],
        "caveat": f"{CAVEAT_BASE}{caveat}",
        "inputs_manifest": mrel,
        "inputs_manifest_sha256": msha,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "outputs": [_rel(o) for o in (outputs or [])],
    }
    if extra:
        status["extra"] = extra
    out = stage_dir / f"V_status_{script}.json"
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, out)
    print(f"[V_status] {status['status']}: {script} {n_checks - len(failures)}/{n_checks} checks -> {_rel(out)}")
    return 0 if ok else 1
