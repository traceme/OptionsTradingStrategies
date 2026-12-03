"""cc14-sell 复核 · 倍数与聚焦同业的测试（unittest，可直接作为脚本运行；不联网）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/tests/test_multiples.py
前半部分是不依赖输出文件的单元测试；后半部分核对 src/cc14/sell/recheck/multiples.py 已写出的结果（缺文件时跳过）。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "src" / "cc14" / "sell" / "recheck"))
import multiples as M  # noqa: E402

OUT = M.OUT
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def csv_rounding_error(value: float) -> float:
    """multiples.build 使用 %.10g：每个非零读数最多损失末位的半个单位。"""
    if value == 0:
        return 0.0
    return 0.5 * 10.0 ** (int(np.floor(np.log10(abs(value)))) - 9)


# ================================================================== 规则（不依赖输出）
class TestRules(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(M.TARGETS, ["ENTG", "FORM"])
        self.assertIn("TER", M.GROUPS["FORM"])
        self.assertIn("MKSI", M.GROUPS["ENTG"])
        self.assertFalse(set(M.TARGETS) & set(M.PEERS))
        for t, core in M.CORE.items():
            self.assertTrue(set(core) <= set(M.GROUPS[t]))
        self.assertEqual(set(M.PEER_INFO), set(M.PEERS))

    def test_split_factor(self):
        sp = pd.DataFrame({"ex_date": [pd.Timestamp("2024-10-03")], "ratio": [10.0], "is_integer": [True]})
        self.assertEqual(M.split_factor(sp, pd.Timestamp("2024-08-01"), pd.Timestamp("2024-12-31")), 10.0)
        self.assertEqual(M.split_factor(sp, pd.Timestamp("2024-11-01"), pd.Timestamp("2024-12-31")), 1.0)
        self.assertEqual(M.split_factor(sp, pd.Timestamp("2024-08-01"), pd.Timestamp("2024-10-02")), 1.0)
        self.assertEqual(M.split_factor(sp, None, pd.Timestamp("2024-12-31")), 1.0)

    def _earn(self):
        days = pd.to_datetime(["2025-02-10", "2025-05-08", "2025-08-07", "2025-11-06", "2026-02-10", "2026-05-07"])
        return pd.DataFrame({"day": days, "visible": days, "eps": [1.0, 1.1, 1.2, 1.3, 1.4, 1.5]})

    def test_adj_eps(self):
        e = self._earn()
        v, last = M.adj_eps_ttm(e, pd.Timestamp("2025-12-31"))
        self.assertAlmostEqual(v, 4.6)
        self.assertEqual(last, pd.Timestamp("2025-11-06"))
        self.assertTrue(np.isnan(M.adj_eps_ttm(e, pd.Timestamp("2025-06-30"))[0]))      # 不足四次
        self.assertAlmostEqual(M.adj_eps_next4(e, pd.Timestamp("2025-06-30"), last=pd.Timestamp("2026-10-02")), 5.4)
        self.assertTrue(np.isnan(M.adj_eps_next4(e, pd.Timestamp("2025-06-30"), last=pd.Timestamp("2026-01-31"))))
        gap = e.drop(index=[2]).reset_index(drop=True)       # 缺一季：首尾跨度超过 400 天
        self.assertTrue(np.isnan(M.adj_eps_ttm(gap, pd.Timestamp("2026-03-01"))[0]))

    def test_wstats(self):
        d = pd.Series(pd.date_range(M.ASOF - pd.DateOffset(years=5), periods=200, freq="W-FRI"))
        s = pd.Series(np.arange(200, dtype=float))
        w = M.wstats(s, d, 150.0, 5)
        self.assertEqual(w["n"], 200)
        self.assertAlmostEqual(w["pct"], 151 / 200 * 100)
        self.assertAlmostEqual(w["median"], 99.5)
        short = M.wstats(s.iloc[:50], d.iloc[:50], 10.0, 5)
        self.assertTrue(np.isnan(short["pct"]))           # 少于 104 周不判

    def test_ttm_pack_da_rule(self):
        rows = []
        q = [("2025-07-01", "2025-09-30"), ("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31"), ("2026-04-01", "2026-06-30")]
        for s_, e_ in q:
            for item, v in [("revenue", 100.0), ("op_income", 20.0), ("net_income", 10.0), ("da", 5.0), ("depreciation", 5.0),
                            ("amortization_intangibles", 4.0), ("gross_profit", 45.0), ("ocf", 25.0), ("capex", 6.0)]:
                rows.append(dict(ticker="X", item=item, period="Q", start=pd.Timestamp(s_), end=pd.Timestamp(e_), val=v,
                                 currency="USD", filed=pd.Timestamp(e_) + pd.Timedelta(days=30), form="10-Q", accn="", tag="",
                                 source="", derived="", vintage="first"))
        lg = pd.DataFrame(rows)
        f = M.ttm_pack(lg, "X", pd.Timestamp("2026-09-30"))
        self.assertEqual(f["rev"], 400.0)
        self.assertEqual(f["da_used"], 36.0)              # 折旧 + 摊销（20 + 16）高于 DDA 标签（20）
        self.assertEqual(f["ebitda"], 116.0)
        self.assertEqual(f["fcf"], 76.0)
        lg2 = lg[lg["item"] != "amortization_intangibles"]
        self.assertEqual(M.ttm_pack(lg2, "X", pd.Timestamp("2026-09-30"))["da_used"], 20.0)

    def test_v1_rule(self):
        self.assertEqual(M.v1_rule(80.0, 0.5), M.V.EXP)
        self.assertEqual(M.v1_rule(79.9, 2.0), M.V.NEU)
        self.assertEqual(M.v1_rule(95.0, 0.49), M.V.NEU)
        self.assertEqual(M.v1_rule(np.nan, 1.0), M.V.NA)

    def test_trough_peers(self):
        C = pd.DataFrame({"ticker": ["A", "B", "C"], "pe_adj": [20.0, 150.0, np.nan]})
        self.assertEqual(M.trough_peers(C, ["A", "B", "C"]), ["B", "C"])

    def test_trough_growth_rules(self):
        # D：P/E 正常但两年 EPS 增速 147%；E：基数只有此前最高的 25%；F：上一财年 EPS ≤ 0 且无此前最高；G：正常
        C = pd.DataFrame({"ticker": ["D", "E", "F", "G"], "pe_adj": [48.0, 30.0, 40.0, 30.0],
                          "eps_cagr_2y": [1.47, 0.6, np.nan, 0.35], "eps_prev_fy": [1.0, 1.0, -0.2, 2.75],
                          "eps_base_vs_peak": [0.8, 0.25, np.nan, 0.70]})
        self.assertEqual(M.trough_peers(C, ["D", "E", "F", "G"]), ["D", "E", "F"])
        self.assertEqual(M.trough_peers(C, ["G"]), [])

    def test_eps_prior_peak(self):
        days = pd.to_datetime(["2022-02-01", "2022-05-01", "2022-08-01", "2022-11-01", "2023-02-01", "2023-05-01",
                               "2026-02-01", "2026-05-01", "2026-08-01"])
        e = pd.DataFrame({"day": days, "visible": days, "eps": [1.0, 1.0, 1.0, 1.0, 0.2, 0.2, 2.0, 2.0, 2.0]})
        pk, v = M.eps_prior_peak(e, pd.Timestamp("2025-12-31"))
        self.assertAlmostEqual(pk, 4.0)                    # 2026 年的季度在截止日之后，不计入
        self.assertEqual(v, pd.Timestamp("2022-11-01"))
        self.assertTrue(np.isnan(M.eps_prior_peak(e, None)[0]))

    def test_verdict_and_labels(self):
        self.assertEqual(M._verdict(3, {"peg": -0.45, "ev_sales_ntm_per_g": 0.23}, True), "部分支持")
        self.assertEqual(M._verdict(3, {"peg": -0.29, "ev_sales_ntm_per_g": 0.34}, True), "支持偏贵")
        self.assertEqual(M._verdict(1, {"peg": 1.0, "ev_sales_ntm_per_g": 1.0}, True), "不支持偏贵")
        self.assertEqual(M._verdict(3, {"peg": -0.1, "ev_sales_ntm_per_g": -0.2}, True), "不支持偏贵")
        self.assertEqual(M._peer_label({"peg": 0.27, "ev_sales_ntm_per_g": 1.03}), "贵")
        self.assertEqual(M._peer_label({"peg": 0.13, "ev_sales_ntm_per_g": 0.68}), "不一致或持平")
        self.assertEqual(M._join("支持偏贵", "支持偏贵"), "支持偏贵")
        self.assertIn("去低谷", M._join("支持偏贵", "部分支持"))

    def test_onto_8k_facts(self):
        if not (M.RAW_SEC / "filings").exists():
            self.skipTest("无 8-K 存档")
        o = M.onto_8k_facts()
        self.assertEqual(o["cb_principal"], 1.5e9)
        self.assertEqual(o["cb_option_included"], 2.0e8)
        self.assertEqual(o["bb_shares"], 805325.0)
        self.assertEqual(o["rg_shares"], 61123436.0)


# ================================================================== 输出（缺文件时跳过）
FILES = ["peers.csv", "current_multiples.csv", "peer_compare.csv", "history_weekly.csv", "history_stats.csv",
         "relative_history.csv", "relative_stats.csv", "cycle_quarterly.csv", "cycle.csv", "spec_variants.csv",
         "peer_history_position.csv", "checks.csv", "peer_fundamentals_long.csv", "REPORT.md", "run_manifest.json"]


@unittest.skipUnless((OUT / "run_manifest.json").exists(), "尚未运行 multiples.py build")
class TestOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.C = pd.read_csv(OUT / "current_multiples.csv").set_index("ticker")
        cls.HS = pd.read_csv(OUT / "history_stats.csv")
        cls.PC = pd.read_csv(OUT / "peer_compare.csv")
        cls.CY = pd.read_csv(OUT / "cycle.csv")
        cls.CK = pd.read_csv(OUT / "checks.csv")
        cls.SV = pd.read_csv(OUT / "spec_variants.csv")
        cls.man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        cls.rep = (OUT / "REPORT.md").read_text(encoding="utf-8")

    def test_files_and_manifest(self):
        for f in FILES:
            self.assertTrue((OUT / f).exists(), f)
        for p, h in self.man["outputs"].items():
            self.assertEqual(sha(ROOT / p), h, p)
        for p, h in self.man["code"].items():
            self.assertEqual(sha(ROOT / p), h, p)

    def test_no_email_anywhere(self):
        for f in FILES:
            self.assertIsNone(EMAIL_RE.search((OUT / f).read_text(encoding="utf-8")), f)
        for m in [M.RAW_SEC / "_manifest.json"] + list(M.RAW_YF.glob("*/_manifest.json")):
            self.assertIsNone(EMAIL_RE.search(m.read_text(encoding="utf-8")), str(m))

    def test_no_dash_punctuation(self):
        body = "\n".join(l for l in self.rep.splitlines() if not set(l) <= set("|-"))
        self.assertNotIn("—", body)
        self.assertNotIn("–", body)
        self.assertNotIn("--", body.replace("|---", ""))

    def test_snapshot_reconciliation(self):
        x = self.CK[(self.CK["check"] == "对 snapshot.csv") & (self.CK["item"] != "ebitda")]
        self.assertGreater(len(x), 20)
        self.assertLess(x["rel_diff"].abs().max(), 1e-6)

    def test_v1_reproduction(self):
        x = self.CK[self.CK["check"].str.contains("lenses")]
        self.assertEqual(len(x), 8)
        self.assertLess(x["rel_diff"].abs().max(), 1e-9)

    def test_prices_match_refresh(self):
        x = self.CK[self.CK["check"] == "日线 close_raw 对刷新目录"]
        self.assertEqual(len(x), 5)
        self.assertLess(x["rel_diff"].max(), 1e-5)

    def assert_peer_arithmetic(self, t, peers, metric, variant):
        values = self.C.loc[peers, metric].astype(float)
        values = values[np.isfinite(values)]
        self.assertGreater(len(values), 0)
        med = float(values.median())
        errors = values.map(csv_rounding_error)
        # 中位数对每个输入单调：逐个放到舍入区间端点得到未舍入中位数的上下界。
        med_error = max(med - float((values - errors).median()), float((values + errors).median()) - med)
        rows = self.PC[(self.PC["target"] == t) & (self.PC["variant"] == variant) & (self.PC["metric"] == metric)]
        self.assertEqual(len(rows), 1)
        row = rows.iloc[0]
        self.assertTrue(np.isfinite([row["peer_median"], row["premium"]]).all())
        fp_error = 8 * np.finfo(float).eps * max(1.0, abs(med))
        self.assertAlmostEqual(row["peer_median"], med,
                               delta=med_error + csv_rounding_error(row["peer_median"]) + fp_error)
        value = float(self.C.loc[t, metric])
        self.assertTrue(np.isfinite(value))
        self.assertGreater(abs(med), med_error)
        premium = value / med - 1
        # 分子与分母的舍入误差传播，再加 premium 本身写 CSV 的舍入误差。
        ratio_error = (csv_rounding_error(value) + abs(value / med) * med_error) / (abs(med) - med_error)
        fp_error = 8 * np.finfo(float).eps * max(1.0, abs(premium))
        self.assertAlmostEqual(row["premium"], premium,
                               delta=ratio_error + csv_rounding_error(row["premium"]) + fp_error)

    def test_premium_arithmetic(self):
        for t, peers in M.GROUPS.items():
            for metric in ["ev_sales", "pe_ntm", "peg"]:
                with self.subTest(ticker=t, metric=metric):
                    self.assert_peer_arithmetic(t, peers, metric, "全组")

    def test_multiple_arithmetic(self):
        c = self.C
        for t in M.ALL:
            r = c.loc[t]
            self.assertAlmostEqual(r["ev"], r["mktcap"] + r["debt"] - r["cash"] - r["st_investments"] + r["nci"], delta=1.0)
            rel = lambda a, b: abs(a / b - 1)  # noqa: E731（CSV 保留 10 位有效数字）
            self.assertLess(rel(r["ev_sales"], r["ev"] / r["rev"]), 1e-8)
            if r["net_income"] > 0:
                self.assertLess(rel(r["pe_gaap"], r["mktcap"] / r["net_income"]), 1e-8)
            if np.isfinite(r["peg"]):
                self.assertLess(rel(r["peg"], r["pe_ntm"] / (100 * r["eps_cagr_2y"])), 1e-8)

    def test_readings_recomputed(self):
        HS, PC, CY = self.HS, self.PC, self.CY
        RS = pd.read_csv(OUT / "relative_stats.csv")
        for t in M.TARGETS:
            r = M.reading(t, HS, PC, CY, RS)
            self.assertEqual(r["rel_hist"], self.man["readings"][t]["rel_hist"])
            self.assertEqual(r["verdict_detrough"], self.man["readings"][t]["verdict_detrough"])
            self.assertEqual(r["verdict"], self.man["readings"][t]["verdict"])
            self.assertEqual(r["own"], self.man["readings"][t]["own"])
            self.assertEqual(r["peer"], self.man["readings"][t]["peer"])
            self.assertIn(f"**{t}：倍数视角{r['verdict']}**", self.rep)

    def test_report_anchors(self):
        hs = self.HS.set_index(["ticker", "metric"])
        for t in M.TARGETS:
            for m in ["ev_sales", "ev_ebitda", "pe_adj"]:
                x = hs.loc[(t, m)]
                s = f"{M.MLAB[m]} {M.fx(x['current'])}，10 年 {M.fx(x['pct_10y'], 0)} 分位、中位数 {M.fx(x['median_10y'])}"
                self.assertIn(s, self.rep, s)
            pc = self.PC[(self.PC["target"] == t) & (self.PC["variant"] == "全组")].set_index("metric")
            self.assertIn(f"NTM P/E {M.fp(pc.loc['pe_ntm', 'premium'])}", self.rep)

    def test_detrough_variant_and_conclusion_text(self):
        C = self.C.reset_index()
        for t in M.TARGETS:
            dt = M.variant_peers(C, t)["去低谷"]
            self.assert_peer_arithmetic(t, dt, "ev_sales_ntm_per_g", "去低谷")
        sec0 = self.rep.split("## 1.")[0]
        core = self.PC[(self.PC["target"] == "ENTG") & (self.PC["variant"] == "核心") & (self.PC["metric"] == "peg")].iloc[0]
        self.assertNotIn(f"PEG {M.fp(core['premium'])}", sec0)          # 未去低谷的核心组 PEG 不进结论
        for t in M.TARGETS:
            r = self.man["readings"][t]
            if r["verdict_full"] != r["verdict_detrough"]:
                self.assertIn(f"全组“{r['verdict_full']}”，去低谷“{r['verdict_detrough']}”", sec0)
        self.assertNotIn("17 亿", self.rep)
        self.assertIn("本金 15.0 亿美元", self.rep)

    def test_spec_variants_original_matches(self):
        comp = pd.read_csv(ROOT / "research/cc14/sell/valuation/composite.csv").set_index("ticker")
        for t in M.TARGETS:
            o = self.SV[(self.SV["ticker"] == t) & (self.SV["is_original"])]
            self.assertEqual(len(o), 1)
            self.assertEqual(o["verdict"].iloc[0], comp.loc[t, "verdict"])
            self.assertEqual(o["V1"].iloc[0], comp.loc[t, "V1"])

    def test_history_point_in_time(self):
        H = pd.read_csv(OUT / "history_weekly.csv", parse_dates=["date", "ttm_end"])
        self.assertTrue((H["ttm_end"].dropna() < H.loc[H["ttm_end"].notna(), "date"]).all())
        self.assertTrue((H["date"] <= M.ASOF).all())


if __name__ == "__main__":
    unittest.main(verbosity=2)
