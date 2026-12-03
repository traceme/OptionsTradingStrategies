"""freeze_inputs — 冻结 v4 结论依赖的输入，写哈希清单（OPT-04，2026-09-28）。

输出 research/manifests/inputs_<日期>.json：逐文件记 path（项目内相对路径）、bytes、sha256、mtime、rows
（CSV = 行数减表头；parquet = 元数据行数），并在旁边写 inputs_<日期>.sha256（清单本身的哈希）。

拒绝冻结（退出码 3，不写任何文件）的情形：
  * 范围内的文件或目录缺失；
  * 需要完成标记的采集树（DoltHub 链）没有 _COMPLETE.json、有未结束的采集（_IN_PROGRESS_*）、标记状态不是 complete、
    文件数与标记对不上、或标记之后还有写入（io_guard.check_complete）；
  * 范围内任一文件在最近 10 分钟内被修改（标记与临时文件除外）；
  * 目标清单已存在（加 --force 才覆盖）。

用法：
  python3 -W ignore src/freeze_inputs.py                      # 清单日期 = 今天
  python3 -W ignore src/freeze_inputs.py --date 2026-09-28
  python3 -W ignore src/freeze_inputs.py --root <副本根目录> --out <路径>   # 在副本上演练
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import io_guard as g  # noqa: E402

# (相对路径, 用途)。范围 = PLAN OPT-04 所列 + 按 src/ 中结论脚本实际读取的文件补齐（grep read_csv/read_parquet）。
SCOPE_FILES = [
    ("data/prices_close.csv", "A/B-1/B-2/T/K 收盘价与交易日历"),
    ("data/prices_high.csv", "A-B 触及、B-1 premium panel"),
    ("data/prices_low.csv", "B-1 premium panel"),
    ("data/prices_ohlcv.parquet", "T、K、R2 复盘、verify_strategy_evidence"),
    ("data/prices_close_peers.csv", "B-2 同业"),
    ("data/prices_close_peers_unadj.csv", "B-2 同业"),
    ("data/dividends_peers.csv", "B-2 同业"),
    ("data/splits_peers.csv", "B-2 同业"),
    ("data/earnings_dates.csv", "A/B-1/B-2/T 财报日"),
    ("data/earnings_dates_peers.csv", "B-2 同业财报日"),
    ("data/portfolio_weights.csv", "13F 权重（A-B3、B-1、B-2、K、strategy）"),
    ("data/portfolio_weights_mcap.csv", "旧市值权重（E 报告）"),
    ("data/himension_13f_2026Q2_full.csv", "13F 原始持仓（权重来源）"),
    ("data/market_caps.csv", "E 报告市值"),
    ("data/options/premium_panel_dolthub.csv", "B-1/B-2/T 权利金面板"),
    ("data/options/premium_panel_peers.csv", "B-2 C4 同业面板"),
    ("data/options/iv_summary_2026-09-27.csv", "§12、K、verify_strategy_evidence 的 Cboe 快照（代表 2026-09-25 收盘）"),
    ("data/options/iv_history/iv30_daily_master.csv", "B-1 信号、B-2、K 的 IV30 主表"),
    ("data/options/iv_history/iv30_daily_all_sources.csv", "主表的逐来源长表"),
    ("data/options/iv_history/dolthub_chain_iv_daily_v2.csv", "B-1 iv60"),
    ("data/options/iv_history/atm_iv_daily.csv", "自建快照 ATM IV 历史（§7.3 纸面脚本）"),
    # build_iv_master 的上游来源（重建主表时用；OPT-04 的 Cboe 优先改动靠它们不变来证明只改了 9/25）
    ("data/options/iv_history/dolthub_iv_daily.csv", "主表上游"),
    ("data/options/iv_history/alphaquery_iv_daily.csv", "主表上游（v4 以 --exclude alphaquery 排除，仍冻结以便复核）"),
    ("data/options/iv_history/wayback_cboe_iv_daily.csv", "主表上游"),
    ("data/options/iv_history/github_historic_options_dataset_iv_daily.csv", "主表上游"),
    ("data/options/iv_history/dolthub_chain_iv_daily.csv", "主表上游"),
    ("data/options/iv_history/wayback_yahoo_iv_daily.csv", "主表上游"),
    ("data/options/iv_history/cboe_indices_iv_daily.csv", "主表上游"),
    ("data/options/iv_history/hf_gauss314_iv_daily.csv", "主表上游"),
    ("data/options/iv_history/proxy_iv_daily.csv", "主表上游"),
]
# (相对路径, 用途, 是否要求 _COMPLETE.json)。目录内全部文件逐个入清单；verify 时多出或缺少文件都算漂移。
SCOPE_TREES = [
    ("data/options/iv_history/raw/dolthub", "DoltHub 链与 volatility_history（B-1 面板、B-2 顺序模拟、同业）", True),
    ("data/aux", "B-2/T：未复权价格、股息、拆股、^IRX、链缓存", False),
    ("data/options/chains", "K 快照所用链（Cboe，2026-09-27 抓取，代表 9/25 收盘）", False),
    ("research/strategy/K_yf_cache", "K 的 HBM 链与股息日历缓存（yfinance）", False),
]
QUIET_SECONDS = 600
CHUNK = 1 << 20


def sha256_rows(p: Path) -> tuple[str, int | None]:
    h = hashlib.sha256()
    nl, last = 0, b""
    with open(p, "rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            h.update(b)
            nl += b.count(b"\n")
            last = b[-1:]
    rows = None
    if p.suffix.lower() == ".csv":
        lines = nl + (1 if last not in (b"", b"\n") else 0)
        rows = max(lines - 1, 0)
    elif p.suffix.lower() == ".parquet":
        import pyarrow.parquet as pq
        rows = pq.ParquetFile(p).metadata.num_rows
    return h.hexdigest(), rows


def list_scope(root: Path) -> tuple[list[Path], list[str]]:
    files, missing = [], []
    for rp, _ in SCOPE_FILES:
        p = root / rp
        (files if p.is_file() else missing).append(p if p.is_file() else rp)
    for rp, _, _ in SCOPE_TREES:
        d = root / rp
        if not d.is_dir():
            missing.append(rp + "/")
            continue
        for dirpath, dirnames, filenames in os.walk(d):
            dirnames.sort()
            for fn in sorted(filenames):
                if fn == ".DS_Store" or (g.is_transient(fn) and fn != g.MARKER):
                    continue
                files.append(Path(dirpath) / fn)
    return files, missing


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--root", default=str(g.ROOT), help="project root to freeze (default: this project)")
    ap.add_argument("--out", default=None, help="manifest path (default: <root>/research/manifests/inputs_<date>.json)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing manifest")
    ap.add_argument("--purpose", default="v4 结论（STRATEGY_OPTION_SELLING.md v4、RESEARCH_FINDINGS、phaseA/B/B2/strategy 报告）依赖的输入字节",
                    help="写进清单的用途说明")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    out = Path(a.out) if a.out else root / "research" / "manifests" / f"inputs_{a.date}.json"

    problems = []
    if out.exists() and not a.force:
        problems.append(f"manifest already exists: {out}")
    files, missing = list_scope(root)
    problems += [f"missing: {m}" for m in missing]
    for rp, _, need in SCOPE_TREES:
        if need and (root / rp).is_dir():
            problems += g.check_complete(root / rp)
    now = time.time()
    fresh = [p for p in files if not g.is_transient(p.name) and now - p.stat().st_mtime < QUIET_SECONDS]
    if fresh:
        problems.append(f"{len(fresh)} file(s) modified within the last {QUIET_SECONDS // 60} min, e.g. "
                        + ", ".join(g.rel(p, root) for p in fresh[:5]))
    if problems:
        print("[freeze] REFUSED, nothing written:\n  " + "\n  ".join(problems), file=sys.stderr)
        sys.exit(g.REFUSE_EXIT)

    t0 = time.time()
    entries = []
    for p in files:
        st = p.stat()
        digest, rows = sha256_rows(p)
        e = {"path": g.rel(p, root), "bytes": st.st_size, "sha256": digest, "mtime": g.iso(st.st_mtime)}
        if rows is not None:
            e["rows"] = rows
        entries.append(e)
    entries.sort(key=lambda e: e["path"])
    trees = []
    for rp, why, need in SCOPE_TREES:
        sub = [e for e in entries if e["path"].startswith(rp + "/")]
        t = {"path": rp, "purpose": why, "requires_complete_marker": need, "n_files": len(sub),
             "bytes": sum(e["bytes"] for e in sub)}
        if need:
            mk = json.loads((root / rp / g.MARKER).read_text())
            t["marker"] = {k: mk.get(k) for k in ("status", "backfilled", "written_at", "last_write", "n_files", "collector")}
        trees.append(t)
    manifest = {
        "schema": "inputs_manifest/v1",
        "name": out.stem,
        "created_at": g.iso(time.time()),
        "created_by": "src/freeze_inputs.py",
        "purpose": a.purpose,
        "paths": "relative to project root",
        "rows_definition": "csv: 行数减表头（按换行符计）；parquet: 元数据行数",
        "n_files": len(entries),
        "total_bytes": sum(e["bytes"] for e in entries),
        "scope_files": [{"path": rp, "purpose": why} for rp, why in SCOPE_FILES],
        "scope_trees": trees,
        "files": entries,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    g.atomic_write_json(out, manifest)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (out.with_suffix(".sha256")).write_text(f"{digest}  {out.name}\n")
    print(f"[freeze] {g.rel(out, root)}: {len(entries)} files, {manifest['total_bytes'] / 1e6:.1f} MB, "
          f"{time.time() - t0:.1f}s")
    for t in trees:
        print(f"  tree {t['path']}: {t['n_files']} files, {t['bytes'] / 1e6:.1f} MB")
    print(f"  manifest sha256 {digest}")


if __name__ == "__main__":
    main()
