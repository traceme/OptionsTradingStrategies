"""io_guard — 写入保护与采集完成标记（OPT-04，2026-09-28）。

两件事：
1. guard_outputs()：目标文件已存在时拒绝覆盖（退出码 3），除非调用方传 --force。
   01–04、build_iv_master、snapshot_option_chains、dolthub_provider 在做任何网络请求或重计算之前调用它。
2. 采集完成标记：采集器开始时写 `_IN_PROGRESS_<采集器>.json`，正常结束时原子写 `_COMPLETE.json`
   （先写 .tmp 再 os.replace），记录整棵树的文件数、按目录与年份的文件数、最后写入时间。
   freeze_inputs.py 用 check_complete() 核对：没有标记、有未结束的采集、标记状态不是 complete、
   文件数对不上、标记之后还有写入，都拒绝冻结。

标记与临时文件（`_COMPLETE*`、`_IN_PROGRESS_*`、`*.tmp`、`*.lock`、`.DS_Store`）不计入文件数。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFUSE_EXIT = 3
MARKER = "_COMPLETE.json"
INPROG_PREFIX = "_IN_PROGRESS_"
MANIFEST_DIR = ROOT / "research" / "manifests"
_YEAR = re.compile(r"^(\d{4})-\d{2}-\d{2}")


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def rel(p: Path | str, root: Path = ROOT) -> str:
    p = Path(p).resolve()
    try:
        return p.relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(p)


def resolve(p: str | Path | None) -> Path | None:
    """命令行给的输出路径：相对路径按项目根目录解析（与脚本里其它路径一致，不依赖当前目录）。"""
    if p is None:
        return None
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def is_transient(name: str) -> bool:
    return (name.startswith("_COMPLETE") or name.startswith(INPROG_PREFIX) or name.endswith(".tmp")
            or name.endswith(".lock") or name == ".DS_Store")


# ------------------------------------------------------------------ 覆盖保护
def _frozen_manifests(paths: list[Path]) -> dict[str, list[str]]:
    """返回 {相对路径: [收录它的清单文件名]}，仅用于提示。"""
    hits: dict[str, list[str]] = {}
    if not MANIFEST_DIR.exists():
        return hits
    want = {rel(p) for p in paths}
    for m in sorted(MANIFEST_DIR.glob("inputs_*.json")):
        try:
            files = {f["path"] for f in json.loads(m.read_text())["files"]}
        except Exception:
            continue
        for w in want & files:
            hits.setdefault(w, []).append(m.name)
    return hits


def guard_outputs(paths, force: bool, script: str, hint: str = "") -> None:
    """任何目标已存在且未加 --force：打印清单并以退出码 3 退出（在任何下载或写入之前调用）。"""
    paths = [Path(p) for p in paths]
    existing = [p for p in paths if p.exists()]
    if not existing:
        return
    frozen = _frozen_manifests(existing)
    name = Path(script).name
    if not force:
        print(f"[io_guard] REFUSED {name}: {len(existing)} target(s) already exist; nothing was downloaded or written.",
              file=sys.stderr)
        for p in existing:
            tag = f"  (frozen in {', '.join(frozen[rel(p)])})" if rel(p) in frozen else ""
            print(f"  exists: {rel(p)}{tag}", file=sys.stderr)
        print("  Re-run with --out-dir data/forward/<YYYY-MM-DD>/... to write elsewhere, "
              "or --force to overwrite (breaks the frozen v4 evidence if listed above)." + (f"\n  {hint}" if hint else ""),
              file=sys.stderr)
        sys.exit(REFUSE_EXIT)
    for p in existing:
        if rel(p) in frozen:
            print(f"[io_guard] WARNING --force overwrites frozen input {rel(p)} ({', '.join(frozen[rel(p)])}); "
                  f"verify_inputs.py will report drift until a new manifest is frozen.", file=sys.stderr)


def refuse_if_sealed(tree: Path, force: bool, script: str, hint: str = "") -> None:
    """采集树已有 _COMPLETE.json（已封存、可能已冻结）时，未加 --force 拒绝再往里写。"""
    if (Path(tree) / MARKER).exists() and not force:
        print(f"[io_guard] REFUSED {Path(script).name}: {rel(tree)} is sealed ({MARKER} present); nothing was "
              f"requested or written. Pass --force to write into it{(', or ' + hint) if hint else ''}.", file=sys.stderr)
        sys.exit(REFUSE_EXIT)


# ------------------------------------------------------------------ 原子写
def atomic_write_json(path: Path, obj) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, default=str)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ------------------------------------------------------------------ 完成标记
def scan_tree(tree: Path) -> dict:
    """整棵树（不含标记与临时文件）：总文件数、最后写入时间；按所在目录分组的文件数、按文件名年份的文件数、
    首末文件名（去扩展名）与组内最后写入时间。"""
    tree = Path(tree)
    groups: dict[str, dict] = {}
    n, last = 0, 0.0
    for dirpath, dirnames, filenames in os.walk(tree):
        dirnames.sort()
        d = Path(dirpath)
        key = d.relative_to(tree).as_posix()
        for fn in sorted(filenames):
            if is_transient(fn):
                continue
            st = (d / fn).stat()
            n += 1
            last = max(last, st.st_mtime)
            g = groups.setdefault(key, {"n_files": 0, "per_year": {}, "first": None, "last": None, "_mt": 0.0})
            g["n_files"] += 1
            g["_mt"] = max(g["_mt"], st.st_mtime)
            stem = fn.rsplit(".", 1)[0]
            m = _YEAR.match(stem)
            if m:
                g["per_year"][m.group(1)] = g["per_year"].get(m.group(1), 0) + 1
                g["first"] = stem if g["first"] is None or stem < g["first"] else g["first"]
                g["last"] = stem if g["last"] is None or stem > g["last"] else g["last"]
    for g in groups.values():
        g["last_write"] = iso(g.pop("_mt")) if g["n_files"] else None
        g["per_year"] = dict(sorted(g["per_year"].items()))
        if not g["per_year"]:
            del g["per_year"], g["first"], g["last"]
    return {"n_files": n, "last_write": iso(last) if n else None, "last_write_epoch": last,
            "groups": dict(sorted(groups.items()))}


def begin_collection(tree: Path, collector: str) -> Path:
    tree = Path(tree)
    tree.mkdir(parents=True, exist_ok=True)
    p = tree / f"{INPROG_PREFIX}{collector}.json"
    atomic_write_json(p, {"collector": collector, "pid": os.getpid(), "started": iso(time.time()),
                          "argv": sys.argv})
    return p


def finish_collection(tree: Path, collector: str, status: str = "complete", extra: dict | None = None) -> dict:
    """采集器正常结束时调用：扫描整棵树，原子写 _COMPLETE.json，再删除本采集器的 _IN_PROGRESS 文件。
    status 取 'complete' 或 'partial'（有失败或被 --max-requests 截断）；freeze 只接受 complete。"""
    tree = Path(tree)
    scan = scan_tree(tree)
    others = sorted(p.name for p in tree.glob(f"{INPROG_PREFIX}*.json") if p.name != f"{INPROG_PREFIX}{collector}.json")
    prev = None
    if (tree / MARKER).exists():  # 保留上一版标记的来历（例如事后补写的说明）
        try:
            old = json.loads((tree / MARKER).read_text())
            prev = {k: old.get(k) for k in ("written_at", "collector", "status", "backfilled", "n_files", "last_write", "note")}
        except Exception:
            prev = {"unreadable": True}
    marker = {"schema": "collection_complete/v1", "tree": rel(tree), "status": status, "collector": collector,
              "backfilled": False, "written_at": iso(time.time()), "other_collectors_in_progress": others,
              **scan, **(extra or {}), "previous_marker": prev}
    atomic_write_json(tree / MARKER, marker)
    (tree / f"{INPROG_PREFIX}{collector}.json").unlink(missing_ok=True)
    print(f"[io_guard] {rel(tree)}/{MARKER}: status={status} n_files={scan['n_files']} last_write={scan['last_write']}",
          file=sys.stderr)
    return marker


def check_complete(tree: Path) -> list[str]:
    """freeze 前的完整性检查；返回问题清单（空 = 通过）。"""
    tree = Path(tree)
    probs = []
    mp = tree / MARKER
    if not mp.exists():
        return [f"{rel(tree)}: no {MARKER}"]
    inprog = sorted(p.name for p in tree.glob(f"{INPROG_PREFIX}*.json"))
    if inprog:
        probs.append(f"{rel(tree)}: collection in progress {inprog}")
    try:
        mk = json.loads(mp.read_text())
    except Exception as e:
        return probs + [f"{rel(tree)}: unreadable {MARKER}: {e}"]
    if mk.get("status") != "complete":
        probs.append(f"{rel(tree)}: marker status={mk.get('status')!r} (need 'complete')")
    now = scan_tree(tree)
    if now["n_files"] != mk.get("n_files"):
        probs.append(f"{rel(tree)}: file count {now['n_files']} != marker {mk.get('n_files')}")
    mg = mk.get("groups", {})
    for k in sorted(set(mg) | set(now["groups"])):
        a = now["groups"].get(k, {}).get("n_files", 0)
        b = mg.get(k, {}).get("n_files", 0)
        if a != b:
            probs.append(f"{rel(tree)}/{k}: {a} files != marker {b}")
    if now["last_write_epoch"] > float(mk.get("last_write_epoch", 0)) + 1:
        probs.append(f"{rel(tree)}: written after marker (last write {now['last_write']} > {mk.get('last_write')})")
    return probs


# ------------------------------------------------------------------ 日期
def last_session_date(now: datetime | None = None) -> str:
    """最近一个已收盘的美股交易日（美东 16:15 之后算当日；周末回到周五；不识别节假日——节假日请显式传 --date）。"""
    from zoneinfo import ZoneInfo
    et = (now or datetime.now(ZoneInfo("America/New_York"))).astimezone(ZoneInfo("America/New_York"))
    d = et.date()
    if et.weekday() < 5 and (et.hour, et.minute) < (16, 15):
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()
