"""src/cc14/sell/recheck/synthesis.py 输出的核对（只读输出与输入；不写文件、不重跑模型）。

用户 2026-10-04 把口径由 09-28 的 ±15% 改为 ±10%（CLAUDE.md 登记表）：复核结论、网格判定、家族基准率与报告里的口径写法都须按 BAND，
recheck.csv 的口径列以 band_ 开头；新旧口径会改变判定时才出现历史说明，数字取自估值运行清单与 recheck.csv。

运行（项目根目录；unittest，可直接作为脚本运行；不联网）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/tests/test_synthesis.py
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "src"))
from cc14.sell.recheck import synthesis as Y  # noqa: E402

RC = ROOT / "research" / "cc14" / "sell" / "recheck"
USER_BAND = 0.10          # CLAUDE.md 登记表 2026-10-04


def lab(o, b=USER_BAND):
    return "高估" if o >= b else ("低估" if o <= -b else "合理")


class TestSynthesisBand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rc = pd.read_csv(RC / "recheck.csv").set_index("ticker")
        cls.grid = pd.read_csv(RC / "recheck_grid.csv")
        cls.md = (RC / "RECHECK.md").read_text(encoding="utf-8")
        cls.prev = float(json.loads((ROOT / "research/cc14/sell/valuation/run_manifest.json").read_text(encoding="utf-8"))["user_band"])

    def test_band_constant(self):
        self.assertEqual(Y.BAND, USER_BAND)
        self.assertEqual((Y.BT, Y.LT), ("±10%", "+10%"))
        self.assertEqual(Y.band(USER_BAND), "高估")
        self.assertEqual(Y.band(USER_BAND - 1e-9), "合理")

    def test_columns_renamed(self):
        self.assertFalse([c for c in self.rc.columns if c.startswith("user15")])
        for c in ("band_verdict", "band_n_aggregations", "band_n_overvalued", "band_robust", "band_over_min", "band_over_max",
                  "band_min_without_capm_dcf", "band_max_without_capm_dcf", "band_overvalued_all_include_capm_dcf"):
            self.assertIn(c, self.rc.columns)

    def test_verdicts_and_grid_follow_band(self):
        self.assertEqual(set(self.rc.index), {"ENTG", "FORM"})
        self.assertEqual(set(self.grid.ticker), set(self.rc.index))
        for t, r in self.rc.iterrows():
            self.assertGreater(r.fair_mid, 0)
            self.assertAlmostEqual(r.over_pct, r.price / r.fair_mid - 1, places=9, msg=t)
            self.assertEqual(r.band_verdict, lab(r.over_pct), t)
            self.assertEqual(r.verdict, {"高估": "偏贵", "低估": "偏便宜", "合理": "合理"}[lab(r.over_pct)], t)
            g = self.grid[self.grid.ticker == t]
            self.assertTrue((g.band == g.over.map(lab)).all(), t)
            self.assertEqual(int(r.band_n_overvalued), int((g.over >= USER_BAND).sum()), t)
            self.assertEqual(int(r.band_n_aggregations), len(g), t)
            self.assertAlmostEqual(float(r.dist_to_band_pp), abs(float(r.over_pct) - USER_BAND) * 100, places=9)
            # 报告必须跟随本期独立重算的标签，而不是固定为十月的 ENTG 偏贵。
            self.assertEqual(self.md.count(f"- **{t}：{r.verdict}（"), 1)

    def test_base_rates_at_band(self):
        """§1 的家族基准率按用户口径从高估幅度中位数重算（方法检讨自带的 *_band 列按 09-28 口径，不用）。"""
        ff = pd.read_csv(RC / "method" / "fair_value_families.csv")
        sec = self.md.split("## 1. ", 1)[1].split("## 2. ", 1)[0]
        for fam, key in (("同业相对", "同业相对"), ("分析师目标价", "分析师目标价"), ("本股历史倍数", "本股历史倍数"), ("CAPM 绝对 DCF", "绝对 DCF")):
            o = ff[f"{key}_over_median"].dropna()
            row = f"| {fam} | {int((o >= USER_BAND).sum())} | {int((o <= -USER_BAND).sum())} | {len(o)} |"
            self.assertIn(row, sec, fam)

    def test_report_band_text(self):
        self.assertNotIn("+15% 线", self.md)
        self.assertNotIn("15% 线", self.md)
        self.assertIn("用户 ±10% 口径", self.md)
        self.assertIn("## 3. 用户 ±10% 口径：对两只相同的稳健性网格", self.md)
        # 只有新旧阈值改变本期判定时才解释历史；可为零、一或两只，不固定方向。
        labels = {"高估": "偏贵", "低估": "偏便宜", "合理": "合理"}
        expected = []
        for t, row in self.rc.iterrows():
            o = float(row.over_pct)
            old, current = labels[lab(o, self.prev)], labels[lab(o)]
            if old != current:
                expected.append(f"按此前的 ±{self.prev:.0%} 口径，{t} 为{old}"
                                f"（{o * 100:+.1f}%，{'低于' if o < self.prev else '高于'} {self.prev:.0%}）；"
                                f"用户 2026-10-04 把口径改为 ±10%，{t} 现为{current}。")
        actual = re.findall(r"按此前的 ±[^。\n]+。", self.md)
        self.assertCountEqual(actual, expected)
        remainder = self.md
        for hist in expected:
            self.assertEqual(self.md.count(hist), 1)
            remainder = remainder.replace(hist, "", 1)
        self.assertNotIn("±15%", remainder)


if __name__ == "__main__":
    unittest.main(verbosity=1)
