"""当前周更复核测试的唯一整组入口（离线、只读，不重建或更新清单）。

运行：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -I -B -W ignore src/cc14/sell/recheck/tests/run_weekly_tests.py

不要对本目录直接 unittest discover：test_method.py 是已签名的封存历史契约，
其中旧期 ENTG 硬编码不适用于当前周；test_method_weekly.TestMethodWeekly 继承并
实际执行其余全部测试，仅把该历史断言替换成逐期规则核验，并增加合成规则案例。
本入口明确执行另外四个测试模块与周更方法测试，不修改任何生产文件或研究产物。
"""
from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
HISTORICAL_METHOD_SHA256 = "58e6caa869d17d12a9ae757d8931aebc2449c817fbf942233e88bea28e83b599"
MODULES = ("test_data", "test_intrinsic", "test_method_weekly", "test_multiples", "test_synthesis")


def main() -> int:
    actual = hashlib.sha256((HERE / "test_method.py").read_bytes()).hexdigest()
    if actual != HISTORICAL_METHOD_SHA256:
        raise SystemExit("test_method.py 已偏离封存历史字节；不得通过更新清单消除此错误")
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(loader.loadTestsFromName(name) for name in MODULES)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
