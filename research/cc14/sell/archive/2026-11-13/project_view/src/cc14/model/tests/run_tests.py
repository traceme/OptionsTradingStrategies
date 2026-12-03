"""运行 core.py 的全部测试与计时基准，写运行清单 src/cc14/model/tests/test_run_manifest.json。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/model/tests/run_tests.py
清单内容：输入文件 sha256、参数（蒙特卡洛路径数、种子）、各测试结果、关键偏差（DIAG）、10k 合约计时、时间戳。
测试全部通过时退出码 0，否则 1。
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import scipy

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(HERE))
import bench_core  # noqa: E402
import test_core  # noqa: E402


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_core)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    bench = bench_core.run()
    inputs = [ROOT / "src" / "cc14" / "model" / "core.py", HERE / "test_core.py", HERE / "bench_core.py",
              ROOT / "src" / "cc14" / "model" / "common.py",
              ROOT / "src" / "cc_overvalued" / "options" / "select_calls.py",
              ROOT / "data" / "prices_close.csv", ROOT / "data" / "earnings_dates.csv",
              ROOT / "data" / "aux" / "dtb3_daily.csv", ROOT / "data" / "portfolio_weights.csv"]
    inputs += sorted((ROOT / "research" / "cc_overvalued" / "options").glob("candidates_*.csv"))
    inputs += [ROOT / "data" / "options" / "chains" / f"{t}_2026-09-27.parquet" for t in ["INTC", "NBIS", "LITE", "CBRS"]]
    man = {
        "script": "src/cc14/model/tests/run_tests.py",
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
        "parameters": {"N_MC": test_core.N_MC, "SEED": test_core.SEED},
        "inputs": {str(p.relative_to(ROOT)): sha256(p) for p in inputs if p.exists()},
        "tests_run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
        "failed": [str(t) for t, _ in res.failures + res.errors],
        "diagnostics": test_core.DIAG,
        "benchmark_10k": bench,
    }
    out = HERE / "test_run_manifest.json"
    out.write_text(json.dumps(man, indent=1, ensure_ascii=False, default=float) + "\n", encoding="utf-8")
    print(json.dumps({k: man[k] for k in ["tests_run", "failures", "errors", "diagnostics", "benchmark_10k"]},
                     indent=1, ensure_ascii=False, default=float))
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
