"""cc14-sell 复核 · 数据审计（src/cc14/sell/recheck/data.py）的测试（unittest，可直接作为脚本运行；不联网）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/tests/test_data.py
前半部分是不依赖输出文件的单元测试；后半部分核对 build 已写出的结果与存档（缺文件时跳过）。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[5]
_spec = importlib.util.spec_from_file_location("recheck_data", ROOT / "src" / "cc14" / "sell" / "recheck" / "data.py")
D = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(D)
OUT = D.OUT
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class TestUnits(unittest.TestCase):
    def test_parse_num(self):
        self.assertEqual(D.parse_num("$1,695.1"), 1695.1)
        self.assertEqual(D.parse_num("(11.0)"), -11.0)
        self.assertEqual(D.parse_num("(66,256)"), -66256.0)
        self.assertEqual(D.parse_num("—"), 0.0)
        self.assertTrue(np.isnan(D.parse_num("n/a")))

    def test_pct_threshold(self):
        h = np.arange(1, 11, dtype=float)
        x = D.pct_threshold(h, 80.0)
        self.assertEqual(x, 8.0)
        self.assertGreaterEqual(np.mean(h <= x) * 100, 80.0)
        self.assertLess(np.mean(h <= x - 1e-9) * 100, 80.0)

    def test_pick_flow_longest_and_quarter(self):
        F = pd.DataFrame([
            {"prefix": "us-gaap", "concept": "Revenues", "start": pd.Timestamp("2026-01-01"), "end": pd.Timestamp("2026-06-27"), "value": 10.0},
            {"prefix": "us-gaap", "concept": "Revenues", "start": pd.Timestamp("2026-03-29"), "end": pd.Timestamp("2026-06-27"), "value": 6.0},
        ])
        F["days"] = (F["end"] - F["start"]).dt.days
        self.assertEqual(D.pick_flow(F, ["X", "Revenues"], "2026-06-27", 80, 380)[0], 10.0)
        self.assertEqual(D.pick_flow(F, ["Revenues"], "2026-06-27", 80, 100)[0], 6.0)
        self.assertTrue(np.isnan(D.pick_flow(F, ["Revenues"], "2026-03-28", 80, 380)[0]))

    def test_release_value_specs(self):
        rows = [(1, "Net income", ["5"]), (3, "GAAP net income", ["56,207"]), (3, "Restructuring charges", ["4,493"]),
                (3, "Non-GAAP net income per share:", []), (3, "Diluted", ["0.82", "0.56"]), (0, "Revenue", ["$270 million +/- $10 million"])]
        self.assertEqual(D.release_value(rows, "GAAP net income")[0], 56207.0)
        self.assertEqual(D.release_value(rows, ("Restructuring charges", "GAAP net income"))[0], 4493.0)
        self.assertEqual(D.release_value(rows, ("Diluted", "Non-GAAP net income per share:"))[0], 0.82)
        lo, hi, _ = D.release_guidance(rows, "FORM")
        self.assertEqual((lo, hi), (260e6, 280e6))
        lo, hi, _ = D.release_guidance([(12, "Net sales", ["$905 - $935"])], "ENTG")
        self.assertEqual((lo, hi), (905e6, 935e6))


@unittest.skipUnless((OUT / "comparison.csv").exists(), "build 尚未运行")
class TestOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cmp = pd.read_csv(OUT / "comparison.csv")
        cls.rel = pd.read_csv(OUT / "releases.csv")
        cls.xc = pd.read_csv(OUT / "ttm_crosscheck.csv")
        cls.bs = pd.read_csv(OUT / "balance_ev.csv").set_index("ticker")
        cls.eff = pd.read_csv(OUT / "lens_effects.csv")
        cls.man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))

    def test_core_inputs_consistent(self):
        core = ["TTM 营收", "TTM 毛利", "TTM 净利润（GAAP）", "现金及等价物", "短期投资", "债务（账面）", "封面流通股数",
                f"{D.ASOF_S} 收盘价", "EV（封面股数）", "EV（转股口径）", "平均目标价", "FY1 营收一致预期"]
        c = self.cmp[self.cmp["item"].isin(core)]
        self.assertEqual(len(c), 2 * len(core))
        self.assertTrue((c["status"] == "一致").all(), c[c["status"] != "一致"][["ticker", "item"]])

    def test_release_gaap_matches_xbrl(self):
        r = self.rel[self.rel["gaap_revenue_xbrl"].notna()]
        self.assertGreaterEqual(len(r), 8)
        for k in ("gaap_revenue_match", "gaap_op_income_match", "gaap_net_income_match"):
            self.assertTrue(r[k].astype(bool).all(), k)

    def test_ttm_two_ways(self):
        x = self.xc[self.xc["item"].isin(["revenue", "gross_profit", "op_income", "net_income", "ocf", "capex"])]
        self.assertTrue((x["rel_diff"].abs() < 1e-9).all())

    def test_ev_identity_and_prices(self):
        for t, r in self.bs.iterrows():
            self.assertAlmostEqual(r["ev"], r["mktcap"] + r["debt"] - r["cash"] - r["st_investments"] + r["nci"], delta=1.0)
            # 临时占位链（带 quote_asof 列，报价取自上一交易日）的 underlying_price 不是本期收盘，不比
            if "quote_asof" not in pd.read_parquet(D.CHAINS / f"{t}.parquet").columns:
                self.assertAlmostEqual(r["price"], r["price_chain"], places=4, msg=t)
            self.assertAlmostEqual(r["price"], r["price_yf_refetch"], places=4)

    def test_lens_rows_complete(self):
        for t in D.TICKERS:
            self.assertEqual(set(self.eff[self.eff["ticker"] == t]["lens"]), {"V1", "V2", "V3", "V4", "V5"})

    def test_manifest_hashes(self):
        for k, v in self.man["outputs"].items():
            self.assertEqual(sha(ROOT / k), v["sha256"], k)

    def test_raw_manifest_covers_archive(self):
        # 抓取清单按收盘日隔离，不应要求它收录旧周缓存。
        # 本期动态来源须完整登记；跨期复用的申报附件由 build 的输入哈希核验。
        m = json.loads(D.MANIFEST.read_text(encoding="utf-8"))["files"]
        self.assertEqual(self.man["asof"], D.ASOF_D)
        self.assertTrue(m, "本期抓取清单为空")
        yfd = D.yf_latest_dir()
        self.assertTrue(yfd.is_relative_to(D.YF_DIR))
        marker = yfd / "_complete.json"
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8"))["asof"], D.ASOF_D)
        current = []
        for directory in (D.SEC_SNAP, yfd):
            self.assertTrue(directory.is_dir(), str(directory))
            files = [p for p in directory.rglob("*") if p.is_file() and p != marker]
            self.assertTrue(files, str(directory))
            current.extend(files)
        for p in current:
            k = D.rel(p)
            self.assertTrue(k in m, f"本期来源未登记：{k}")
        for k, meta in m.items():
            with self.subTest(raw=k):
                p = ROOT / k
                self.assertTrue(p.resolve().is_relative_to(D.RAW.resolve()), k)
                self.assertTrue(p.is_file(), k)
                self.assertEqual(sha(p), meta["sha256"], k)
                self.assertEqual(p.stat().st_size, meta["bytes"], k)
        inputs = {k: v for k, v in self.man["inputs"].items()
                  if (ROOT / k).resolve().is_relative_to(D.RAW.resolve())}
        self.assertTrue(D.rel(D.MANIFEST) in inputs, "运行清单未冻结本期抓取清单")
        for k, meta in inputs.items():
            with self.subTest(input=k):
                self.assertEqual(sha(ROOT / k), meta["sha256"], k)
                self.assertEqual((ROOT / k).stat().st_size, meta["bytes"], k)

    def test_no_email_and_no_dash(self):
        # 不读取私人配置；对任何邮箱地址都报错，而非只匹配执行者的邮箱。
        for p in list(OUT.rglob("*")) + [D.MANIFEST, ROOT / "src" / "cc14" / "sell" / "recheck" / "data.py"]:
            if p.is_file() and p.suffix in (".md", ".csv", ".json", ".py"):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                self.assertIsNone(EMAIL_RE.search(txt), str(p))
        rep = (OUT / "REPORT.md").read_text(encoding="utf-8")
        self.assertNotIn("—", rep)
        self.assertNotIn("–", rep)
        self.assertEqual(EMAIL_RE.findall(rep), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
