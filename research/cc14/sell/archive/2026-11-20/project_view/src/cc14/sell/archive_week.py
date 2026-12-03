"""Archive a completed sell week; replay sealed historical checks in a private copy.

No downloads, in-place replay, symlinks to current inputs, or archive overwrites.
Usage: archive_week.py create --asof YYYY-MM-DD
       archive_week.py verify --asof YYYY-MM-DD [--check NAME]
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
SELL = Path("research/cc14/sell")
REVIEW = Path("research/valuation/six_review_2026-11-14")
CHECKS = {
    "six_review": ["src/valuation/six_review/verify.py"],
    "revision_card": ["src/cc14/sell/verify_revision_card.py"],
    "classic_card": ["src/cc14/sell/classic_card.py", "--verify"],
    "card_methods": ["src/cc14/sell/card_methods.py", "--verify"],
}
HISTORICAL_ASOF = "2026-11-13"
WEEKLY_ASOF = "2026-11-20"
WEEKLY_REVIEW = Path(f"research/valuation/six_weekly_{WEEKLY_ASOF}")
REASSESSMENT = Path("research/valuation/reassessment_2026-11-22")
WEEKLY_CHECKS = {
    "six_weekly": ["src/valuation/six_weekly/verify.py", "--asof", WEEKLY_ASOF],
    "weekly_card": ["src/cc14/sell/verify_weekly_card.py"],
    "reassessment": ["src/valuation/reassessment/verify.py"],
    "reassessed_card": ["src/cc14/sell/verify_reassessed_card.py"],
}
CHECKS_BY_ASOF = {HISTORICAL_ASOF: CHECKS, WEEKLY_ASOF: WEEKLY_CHECKS}
WEEKLY_MANIFESTS = (
    WEEKLY_REVIEW / "manifest.json",
    REASSESSMENT / "manifest.json",
    SELL / f"cards/weekly_{WEEKLY_ASOF}/run_manifest.json",
    SELL / "cards/reassessed_2026-11-22/run_manifest.json",
)
EXTERNAL = "../OptionsTradingStrategies-codex/"
INDEX = "archive_manifest.json"


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_path(root: Path, rel: str) -> Path:
    """Only the known read-only sibling source may leave the project root."""
    if rel.startswith(EXTERNAL):
        suffix = Path(rel.removeprefix(EXTERNAL))
        if suffix.is_absolute() or ".." in suffix.parts:
            raise ValueError(f"Invalid external path: {rel}")
        return root.parent / "OptionsTradingStrategies-codex" / suffix
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise ValueError(f"Invalid project path: {rel}")
    return root / p


def stored_path(archive: Path, rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise ValueError(f"Invalid archive path: {rel}")
    return archive / p


def regular_files(path: Path):
    if not path.exists():
        raise FileNotFoundError(path)
    candidates = [path] if path.is_file() else sorted(path.rglob("*"))
    for p in candidates:
        if "__pycache__" in p.parts or p.name == ".DS_Store" or p.suffix == ".pyc":
            continue
        if p.is_symlink():
            raise ValueError(f"Refuse symlink: {p}")
        if p.is_file():
            yield p


def manifest_references(root: Path, paths) -> dict[str, str]:
    """Follow active input manifests, not prior archives' current-path claims.

    Preserved baseline manifests are evidence, not a request to replay the old
    stage against this week's inputs. Raw SEC manifests are also evidence; the
    report manifests enumerate the actual raw files needed by their verifiers.
    Only explicit research/data/code paths are eligible, never private config.
    """
    refs, visited = {}, set()
    pending = [str(path) for path in paths]
    groups = ("sha256", "sources", "inputs", "code", "outputs", "inputs_sha256",
              "code_sha256", "outputs_sha256", "preserved_baseline_sha256")

    def record(rel, digest=None):
        if not rel.startswith(("research/", "data/", "src/", EXTERNAL)):
            raise ValueError(f"Out-of-scope manifest dependency: {rel}")
        path = source_path(root, rel)
        if any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(root.parent)):
            raise ValueError(f"Refuse symlink: {path}")
        actual = sha(path)
        if digest is not None and actual != digest:
            raise ValueError(f"Historical dependency already drifted: {rel}")
        if rel in refs and refs[rel] != actual:
            raise ValueError(f"Conflicting sealed hashes: {rel}")
        refs[rel] = actual

    while pending:
        rel = pending.pop()
        if rel in visited:
            continue
        visited.add(rel)
        record(rel)
        obj = json.loads(source_path(root, rel).read_text())
        for group in groups:
            for dep, digest in obj.get(group, {}).items():
                record(dep, digest)
                if (group in ("inputs", "inputs_sha256", "sources")
                        and Path(dep).name in {"manifest.json", "run_manifest.json", "_manifest.json"}
                        and not Path(dep).is_relative_to(SELL / "archive")
                        and not Path(dep).is_relative_to(REVIEW)):
                    pending.append(dep)
        for entry in obj.get("provenance", {}).values():
            record(entry["source"], entry["sha256"])
    return refs


def historical_references(root: Path, asof: str = HISTORICAL_ASOF) -> dict[str, str]:
    if asof == WEEKLY_ASOF:
        return manifest_references(root, WEEKLY_MANIFESTS)
    if asof != HISTORICAL_ASOF:
        return {}
    refs = {}
    paths = [REVIEW / "manifest.json", REVIEW / "facts.json"]
    paths += [SELL / "cards" / name / "run_manifest.json" for name in
              ("revision_2026-11-15", "classic_2026-11-15", "methods_2026-11-15")]
    for path in paths:
        obj = json.loads((root / path).read_text())
        for section in ("sha256", "sources", "inputs", "code", "outputs"):
            for rel, digest in obj.get(section, {}).items():
                if rel in refs and refs[rel] != digest:
                    raise ValueError(f"Conflicting sealed hashes: {rel}")
                if sha(source_path(root, rel)) != digest:
                    raise ValueError(f"Historical dependency already drifted: {rel}")
                refs[rel] = digest
    return refs


def archive_sources(root: Path, asof: str) -> tuple[dict[str, str], dict[str, str]]:
    """Preflight the copy inventory and sealed dependencies without writing."""
    for stage in ("data", "options"):
        obj = json.loads((root / SELL / stage / "run_manifest.json").read_text())
        if obj["params"]["asof"] != asof:
            raise ValueError(f"{stage} is not the requested completed week {asof}")
    mapping = {}

    def add(path: Path, destination: Path):
        for src in regular_files(path):
            dest = destination if path.is_file() else destination / src.relative_to(path)
            rel = str(src.relative_to(root))
            mapping.setdefault(rel, str(dest))

    # Same human-readable layout as archive/2026-10-14, without nested archives.
    for path in sorted((root / SELL).iterdir()):
        if path.name not in {"archive", ".DS_Store"}:
            add(path, Path(path.name))
    add(root / "research/CC14_SELL_PLAN.md", Path("CC14_SELL_PLAN.md"))
    # All mutable derived fundamentals (raw dated evidence is handled below).
    for path in sorted((root / "data/cc14/valuation").iterdir()):
        if path.name != "raw":
            add(path, Path("fundamental_inputs") / path.name)
    raw_index = root / "data/cc14/valuation/raw/sec_files_sha256.csv"
    if raw_index.exists():
        add(raw_index, Path("fundamental_inputs/raw/sec_files_sha256.csv"))
    # Capture code before WEEKS, pricing, or rendering implementations roll.
    add(root / "src", Path("project_view/src"))
    for path in sorted((root / f"data/cc14/refresh/{asof}").iterdir()):
        if path.is_file():
            add(path, Path("project_view") / path.relative_to(root))
    add(root / f"data/cc14/chains/{asof}", Path(f"project_view/data/cc14/chains/{asof}"))
    reports = {HISTORICAL_ASOF: (REVIEW,), WEEKLY_ASOF: (WEEKLY_REVIEW, REASSESSMENT)}
    for report in reports.get(asof, ()):
        add(root / report, Path("project_view") / report)
    refs = historical_references(root, asof)
    for rel in refs:
        dest = ("external/OptionsTradingStrategies-codex/" + rel.removeprefix(EXTERNAL)
                if rel.startswith(EXTERNAL) else "project_view/" + rel)
        mapping.setdefault(rel, dest)
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Archive destination collision")
    # Preflight and hash everything before creating a new archive directory.
    expected = {rel: sha(source_path(root, rel)) for rel in mapping}
    for rel, digest in refs.items():
        if expected[rel] != digest:
            raise ValueError(f"Historical dependency changed during preflight: {rel}")
    return mapping, expected


def create(root: Path, asof: str) -> Path:
    archive = root / SELL / "archive" / asof
    if archive.exists():
        raise FileExistsError(f"Refuse to overwrite existing archive: {archive}")
    mapping, expected = archive_sources(root, asof)
    archive.mkdir()  # Parent exists; no exist_ok and no deletion on failure.
    files = {}
    for rel, dest in sorted(mapping.items()):
        source, target = source_path(root, rel), stored_path(archive, dest)
        if not target.parent.exists():
            target.parent.mkdir(parents=True)
        shutil.copy2(source, target)
        if sha(target) != expected[rel] or sha(source) != expected[rel]:
            raise ValueError(f"Source changed during archive creation: {rel}")
        files[rel] = {"path": dest, "sha256": expected[rel]}
    # Preserve the prior archive's convenient snapshot location, byte for byte.
    snapshot = archive / "valuation/snapshot.csv"
    if snapshot.exists():
        raise FileExistsError(snapshot)
    shutil.copy2(archive / "fundamental_inputs/snapshot.csv", snapshot)
    readme = archive / "README.md"
    if readme.exists():
        raise FileExistsError(readme)
    readme.write_text(
        f"# {asof} 那一期存档\n\n"
        "刷新前复制完整周度输出、方案、数字登记、规格、全部版本行动卡，以及可变基本面输入。\n"
        "`valuation/snapshot.csv` 与 `fundamental_inputs/snapshot.csv` 都是本期原快照。\n"
        "`project_view/` 保存当期源码、日期输入与专项历史报告的依赖；原历史代码、报告和清单没有改写。\n"
        "`archive_manifest.json` 登记原路径、存档路径和逐文件 SHA-256；已有存档禁止覆盖。\n"
        "历史核查只在临时项目副本运行存档中的原核查脚本，不读取 current 快照/曲面/源码，"
        "也不把核查产物写回历史目录。\n\n"
        f"复核：`python3 -I -W ignore src/cc14/sell/archive_week.py verify --asof {asof}`。\n",
        encoding="utf-8")
    manifest = dict(schema="cc14-sell-archive/1", asof=asof,
                    created_utc=datetime.now(timezone.utc).isoformat(), files=files,
                    checks=CHECKS_BY_ASOF.get(asof, {}),
                    extras={str(p.relative_to(archive)): sha(p) for p in (snapshot, readme)})
    (archive / INDEX).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    seal_runtime(root, archive, asof)
    validate(archive, asof)
    print(f"archive created: {asof}; {len(files)} protected files; {archive}")
    return archive


def seal_runtime(root: Path, archive: Path, asof: str) -> None:
    """Append a separately sealed runtime bundle; never rewrite the base seal.

    Original verifiers may use common's original data directory, even with a
    dated sell ASOF. Preserve those inputs rather than patching sealed code.
    """
    bundle = archive / "runtime_inputs"
    if bundle.exists():
        raise FileExistsError(f"Refuse to overwrite runtime bundle: {bundle}")
    sources = sorted((root / "data/cc14").glob("*.csv"))
    if not sources:
        raise FileNotFoundError("Original cc14 runtime inputs are missing")
    base = json.loads((archive / INDEX).read_text())["files"]
    # A recursively referenced runtime CSV may already be in the base seal.
    expected = {str(p.relative_to(root)): sha(p) for p in sources
                if str(p.relative_to(root)) not in base}
    bundle.mkdir()
    files = {}
    for rel, digest in expected.items():
        target = bundle / rel
        if not target.parent.exists():
            target.parent.mkdir(parents=True)
        shutil.copy2(root / rel, target)
        if sha(target) != digest or sha(root / rel) != digest:
            raise ValueError(f"Runtime input changed while copying: {rel}")
        files[rel] = {"path": str(target.relative_to(archive)), "sha256": digest}
    manifest = dict(schema="cc14-sell-runtime/1", asof=asof,
                    base_manifest_sha256=sha(archive / INDEX), files=files)
    (bundle / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


def validate(archive: Path, asof: str) -> dict:
    obj = json.loads((archive / INDEX).read_text())
    if obj.get("schema") != "cc14-sell-archive/1" or obj.get("asof") != asof:
        raise ValueError("Archive schema/date mismatch")
    runtime = json.loads((archive / "runtime_inputs/manifest.json").read_text())
    if (runtime.get("schema") != "cc14-sell-runtime/1" or runtime.get("asof") != asof
            or runtime.get("base_manifest_sha256") != sha(archive / INDEX)):
        raise ValueError("Runtime bundle schema/date/base-seal mismatch")
    if set(runtime["files"]) & set(obj["files"]):
        raise ValueError("Runtime inputs overlap the base archive")
    obj["files"].update(runtime["files"])
    expected = {v["path"]: v["sha256"] for v in obj["files"].values()}
    if len(expected) != len(obj["files"]):
        raise ValueError("Duplicate archive file mapping")
    expected.update(obj["extras"])
    actual = {str(p.relative_to(archive)) for p in regular_files(archive)} - {INDEX, "runtime_inputs/manifest.json"}
    if actual != set(expected):
        raise ValueError(f"Archive inventory mismatch: {sorted(actual ^ set(expected))[:10]}")
    for rel, digest in expected.items():
        if sha(stored_path(archive, rel)) != digest:
            raise ValueError(f"Archive hash mismatch: {rel}")
    for rel in obj["files"]:
        source_path(archive, rel)  # Validate original paths before building the view.
    return obj


def verify(root: Path, asof: str, check: str | None = None) -> int:
    archive = root / SELL / "archive" / asof
    obj = validate(archive, asof)
    expected_checks = CHECKS_BY_ASOF.get(asof, {})
    if obj["checks"] != expected_checks:
        raise ValueError("Unexpected historical check configuration")
    names = [check] if check else list(expected_checks)
    if any(name not in expected_checks for name in names):
        raise ValueError(f"No historical check {check} registered for {asof}")
    failures = 0
    # All files are real copies, including code. Path.resolve() cannot escape back
    # into the working tree, and verifier writes only touch this disposable view.
    with tempfile.TemporaryDirectory(prefix="cc14-history-") as temp:
        view = Path(temp) / "project"
        for rel, entry in obj["files"].items():
            target = source_path(view, rel)
            if not target.parent.exists():
                target.parent.mkdir(parents=True)
            shutil.copy2(stored_path(archive, entry["path"]), target)
        env = dict(os.environ, CC14_SELL_ASOF=asof, PYTHONDONTWRITEBYTECODE="1")
        for name in names:
            cmd = [sys.executable, "-I", "-B", "-W", "ignore", *expected_checks[name]]
            result = subprocess.run(cmd, cwd=view, env=env, capture_output=True, text=True)
            print(result.stdout, end="")
            if result.stderr:
                print(result.stderr, end="", file=sys.stderr)
            failures += result.returncode != 0
            print(f"historical {asof} {name}: rc={result.returncode}")
    print(f"archive {asof} {'failed' if failures else 'passed'}: {len(obj['files'])} hashes, {len(names)} historical checks")
    return int(bool(failures))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("create", "verify"))
    parser.add_argument("--asof", required=True, type=lambda x: date.fromisoformat(x).isoformat())
    parser.add_argument("--check", choices=tuple(dict.fromkeys(
        name for checks in CHECKS_BY_ASOF.values() for name in checks)))
    args = parser.parse_args(argv)
    if args.command == "create" and args.check:
        parser.error("--check is only valid with verify")
    try:
        if args.command == "create":
            create(ROOT, args.asof)
            return 0
        return verify(ROOT, args.asof, args.check)
    except (OSError, ValueError, KeyError) as exc:
        print(f"archive failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
