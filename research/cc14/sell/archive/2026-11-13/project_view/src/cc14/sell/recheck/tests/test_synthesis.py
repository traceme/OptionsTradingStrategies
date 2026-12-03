"""src/cc14/sell/recheck/synthesis.py 输出的核对（只读输出与输入；不写文件、不重跑模型）。

用户 2026-10-04 把口径由 09-28 的 ±15% 改为 ±10%（CLAUDE.md 登记表）：复核结论、网格判定、家族基准率与报告里的口径写法都须按 BAND，
recheck.csv 的口径列以 band_ 开头；报告中旧口径只出现在一句历史说明里，数字取自估值运行清单与 recheck.csv。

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
        for t, r in self.rc.iterrows():
            self.assertEqual(r.band_verdict, lab(r.over_pct), t)
            self.assertEqual(r.verdict, {"高估": "偏贵", "低估": "偏便宜", "合理": "合理"}[lab(r.over_pct)], t)
            g = self.grid[self.grid.ticker == t]
            self.assertTrue((g.band == g.over.map(lab)).all(), t)
            self.assertEqual(int(r.band_n_overvalued), int((g.over >= USER_BAND).sum()), t)
            self.assertEqual(int(r.band_n_aggregations), len(g), t)
            self.assertAlmostEqual(float(r.dist_to_band_pp), abs(float(r.over_pct) - USER_BAND) * 100, places=9)
        self.assertEqual(self.rc.loc["ENTG", "verdict"], "偏贵")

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
        # 旧口径只在一句历史说明里出现，数字取自估值运行清单（09-28 口径）与 recheck.csv
        o = float(self.rc.loc["ENTG", "over_pct"])
        hist = (f"按此前的 ±{self.prev:.0%} 口径，ENTG 为{ {'高估': '偏贵', '低估': '偏便宜', '合理': '合理'}[lab(o, self.prev)] }"
                f"（{o * 100:+.1f}%，低于 {self.prev:.0%}）；用户 2026-10-04 把口径改为 ±10%，ENTG 现为偏贵。")
        self.assertEqual(self.md.count(hist), 1)
        self.assertEqual(len(re.findall(r"±15%", self.md)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
