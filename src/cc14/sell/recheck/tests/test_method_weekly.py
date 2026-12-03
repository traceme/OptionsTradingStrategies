"""方法复核的周更契约：继承封存历史测试，仅替换旧期事实断言。

同目录 test_method.py 已被 method/run_manifest.json 及六只封存清单间接签名，
必须保留原字节；其中“只有 ENTG 补摊销”只描述历史期，不是跨周规则。
本类实际继承并执行其他全部原测试，不跳过它们。
当前回归请用 run_weekly_tests.py，不对本目录直接 unittest discover。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_method as historical  # noqa: E402

M = historical.M


class TestMethodWeekly(historical.TestMethod):
    def test_ebitda_fix_only_entg(self):
        """覆盖历史硬编码：按本期同一 TTM 期间的输入决定是否补计摊销。"""
        out = historical.get_out()
        eb, inputs = out["eb"], out["inputs"]
        self.assertEqual(set(eb.index), set(M.POOL))
        for t, row in eb.iterrows():
            with self.subTest(ticker=t):
                snap = inputs["s"].loc[t]
                dep = M.F.ttm_asof(inputs["long"], t, "depreciation", M.ASOF)
                amort = M.F.ttm_asof(inputs["long"], t, "amortization_intangibles", M.ASOF)
                same_period = all(x["end"] is not None and pd.Timestamp(x["end"]) == pd.Timestamp(snap["ttm_end"])
                                  for x in (dep, amort))
                da = snap["ttm_da"]
                omitted_amort = (same_period and np.isfinite([da, dep["val"], amort["val"]]).all()
                                 and amort["val"] > 0 and abs(da - dep["val"]) <= abs(da) * 0.01)
                expected = snap["ttm_op_income"] + dep["val"] + amort["val"] if omitted_amort else snap["ttm_ebitda"]
                np.testing.assert_allclose(row["ttm_ebitda_used"], expected, rtol=1e-12, atol=0, equal_nan=True)
                self.assertEqual("摊销" in row["ebitda_note"], bool(omitted_amort))
                expected_multiple = snap["ev_ifc_local"] / expected if np.isfinite(expected) and expected > 0 else np.nan
                np.testing.assert_allclose(row["ev_ebitda"], expected_multiple, rtol=1e-12, atol=0, equal_nan=True)

    def test_ebitda_fix_rule_without_ticker_or_date_assumptions(self):
        # 固定小样本覆盖需要补摊销、已包含、异期、缺项及 1% 边界，不依赖本周恰好有几个名字被调整。
        end = pd.Timestamp("2026-06-30")
        cases = [
            ("omitted", 10.0, 10.0, 4.0, end, 34.0),
            ("included", 14.0, 10.0, 4.0, end, 34.0),
            ("within_tolerance", 10.0, 9.9, 4.0, end, 33.9),
            ("outside_tolerance", 10.0, 9.89, 4.0, end, 30.0),
            ("old_amort", 10.0, 10.0, 4.0, pd.Timestamp("2026-03-31"), 30.0),
            ("missing_amort", 10.0, 10.0, np.nan, None, 30.0),
            ("zero_amort", 10.0, 10.0, 0.0, end, 30.0),
            ("missing_da", np.nan, 10.0, 4.0, end, np.nan),
        ]
        for ticker, da, dep, amort, amort_end, expected in cases:
            with self.subTest(case=ticker):
                snap = pd.DataFrame([{"ticker": ticker, "ttm_end": end, "ttm_op_income": 20.0,
                                      "ttm_da": da, "ttm_ebitda": 20.0 + da, "ev_ifc_local": 340.0}]).set_index("ticker")
                facts = {"depreciation": {"val": dep, "end": end},
                         "amortization_intangibles": {"val": amort, "end": amort_end}}
                with patch.object(M, "POOL", [ticker]), patch.object(M.F, "ttm_asof", side_effect=lambda _, t, item, at: facts[item]):
                    row = M.ebitda_ttm(snap, pd.DataFrame()).loc[ticker]
                np.testing.assert_allclose(row["ttm_ebitda_used"], expected, rtol=1e-12, atol=0, equal_nan=True)
                self.assertEqual("摊销" in row["ebitda_note"], ticker in {"omitted", "within_tolerance"})
