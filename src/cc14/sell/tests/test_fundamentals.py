"""src/cc14/sell/fundamentals.py 的测试。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_fundamentals.py
单元测试用合成数据；集成测试读 data/cc14/valuation/ 的产出（不存在时跳过），不发网络请求。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(HERE.parent))
import fundamentals as F  # noqa: E402

T = pd.Timestamp
HISTORY = ROOT / 'research/cc14/sell/archive/2026-10-14/fundamental_inputs'


def historical_snapshot(t):
    """固定数值是上期回归样本，不能把旧季股数/债务断言施加给本期。"""
    return pd.read_csv(HISTORY / 'snapshot.csv').set_index('ticker').loc[t]


def flows(rows):
    df = pd.DataFrame(rows, columns=["start", "end", "val", "filed"])
    for c in ["start", "end", "filed"]:
        df[c] = pd.to_datetime(df[c])
    df["days"] = (df["end"] - df["start"]).dt.days + 1
    df["form"], df["tag"], df["source"] = "10-Q", "Revenues", "SEC"
    df["accn"] = [f"a{i}" for i in range(len(df))]
    return df


def long_rows(t, item, rows, period="Q"):
    out = []
    for s, e, v, f in rows:
        out.append(dict(ticker=t, item=item, period=period, start=T(s) if s else pd.NaT, end=T(e), val=v,
                        currency="USD", filed=T(f), form="10-Q", accn="", tag="", source="SEC", derived="",
                        vintage="first"))
    return pd.DataFrame(out)


class TestQuarterize(unittest.TestCase):
    def test_q4_from_fy_minus_9m(self):
        v = flows([("2025-01-01", "2025-03-31", 10, "2025-05-01"), ("2025-04-01", "2025-06-30", 11, "2025-08-01"),
                   ("2025-01-01", "2025-06-30", 21, "2025-08-01"), ("2025-07-01", "2025-09-30", 12, "2025-11-01"),
                   ("2025-01-01", "2025-09-30", 33, "2025-11-01"), ("2025-01-01", "2025-12-31", 46, "2026-02-15")])
        q = F.quarterize(v)
        q4 = q[q["end"] == T("2025-12-31")]
        self.assertEqual(len(q4), 1)
        self.assertAlmostEqual(q4["val"].iloc[0], 13)
        self.assertEqual(q4["start"].iloc[0], T("2025-10-01"))
        self.assertEqual(q4["filed"].iloc[0], T("2026-02-15"))
        self.assertTrue(q4["derived"].iloc[0])

    def test_derived_first_when_direct_appears_later(self):
        # 10-K 只给全年（原口径），次年 10-K 才给单季直接值（重述口径）：推导值先可见，记 first
        v = flows([("2023-07-01", "2024-03-29", 92, "2024-04-30"), ("2023-07-01", "2024-06-28", 130, "2024-08-20"),
                   ("2024-03-30", "2024-06-28", 20, "2025-08-14")])
        q = F.quarterize(v)
        g = q[q["end"] == T("2024-06-28")].sort_values("filed")
        self.assertEqual(list(g["vintage"]), ["first", "restated"])
        self.assertAlmostEqual(g["val"].iloc[0], 38)
        self.assertAlmostEqual(g["val"].iloc[1], 20)

    def test_direct_preferred_when_earlier(self):
        v = flows([("2025-01-01", "2025-03-31", 10, "2025-05-01"), ("2025-04-01", "2025-06-30", 11, "2025-08-01"),
                   ("2025-01-01", "2025-06-30", 21, "2025-08-01")])
        q = F.quarterize(v)
        g = q[q["end"] == T("2025-06-30")]
        self.assertEqual(len(g), 1)
        self.assertEqual(g["derived"].iloc[0], "")

    def test_non_additive_not_derived(self):
        v = flows([("2025-01-01", "2025-03-31", 100, "2025-05-01"), ("2025-01-01", "2025-06-30", 101, "2025-08-01")])
        q = F.quarterize(v, additive=False)
        self.assertEqual(set(q["end"]), {T("2025-03-31")})


class TestAsof(unittest.TestCase):
    def setUp(self):
        q = [("2025-01-01", "2025-03-31", 10, "2025-05-01"), ("2025-04-01", "2025-06-30", 11, "2025-08-01"),
             ("2025-07-01", "2025-09-30", 12, "2025-11-01"), ("2025-10-01", "2025-12-31", 13, "2026-02-15"),
             ("2026-01-01", "2026-03-31", 14, "2026-05-01")]
        self.L = pd.concat([long_rows("X", "revenue", q),
                            long_rows("X", "revenue", [("2025-01-01", "2025-12-31", 46, "2026-02-15")], "FY")])

    def test_sum4q_point_in_time(self):
        r = F.ttm_asof(self.L, "X", "revenue", "2026-04-30")
        self.assertEqual(r["method"], "sum4q")
        self.assertAlmostEqual(r["val"], 46)
        r = F.ttm_asof(self.L, "X", "revenue", "2026-05-01")
        self.assertAlmostEqual(r["val"], 50)

    def test_restated_version_used_only_after_filed(self):
        L = pd.concat([self.L, long_rows("X", "revenue", [("2026-01-01", "2026-03-31", 4, "2026-08-01")])])
        self.assertAlmostEqual(F.ttm_asof(L, "X", "revenue", "2026-07-31")["val"], 50)
        self.assertAlmostEqual(F.ttm_asof(L, "X", "revenue", "2026-08-01")["val"], 40)

    def test_ltm_formula(self):
        L = pd.concat([
            long_rows("Y", "ocf", [("2025-01-01", "2025-12-31", 100, "2026-02-15")], "FY"),
            long_rows("Y", "ocf", [("2026-01-01", "2026-06-30", 60, "2026-08-01"),
                                   ("2025-01-01", "2025-06-30", 40, "2026-08-01")], "YTD"),
        ])
        r = F.ttm_asof(L, "Y", "ocf", "2026-09-01")
        self.assertEqual(r["method"], "ltm")
        self.assertAlmostEqual(r["val"], 120)

    def test_end_cap_and_min_filed(self):
        r = F.ttm_asof(self.L, "X", "revenue", "2026-06-01", end_cap="2025-12-31")
        self.assertAlmostEqual(r["val"], 46)
        r = F.ttm_asof(self.L, "X", "revenue", "2026-06-01", min_filed="2026-01-01")
        self.assertEqual(r["method"], "fy")

    def test_debt_decompositions(self):
        L = pd.concat([
            long_rows("Z", "debt_noncurrent", [(None, "2026-06-30", 100, "2026-08-01")], "I"),
            long_rows("Z", "debt_current", [(None, "2026-06-30", 10, "2026-08-01")], "I"),
            long_rows("Z", "commercial_paper", [(None, "2026-06-30", 5, "2026-08-01")], "I"),
        ])
        L["tag"] = np.where(L["item"] == "debt_current", "LongTermDebtCurrent", "")
        self.assertAlmostEqual(F.debt_asof(L, "Z", T("2026-09-01"), T("2026-06-30"))["val"], 115)
        L.loc[L["item"] == "debt_current", "tag"] = "DebtCurrent"   # DebtCurrent 已含商业票据
        self.assertAlmostEqual(F.debt_asof(L, "Z", T("2026-09-01"), T("2026-06-30"))["val"], 110)


class TestDebtDup(unittest.TestCase):
    def L(self, cur_tag, rows):
        L = pd.concat([long_rows("Z", k, [(None, "2026-06-30", v, "2026-08-01")], "I") for k, v in rows.items()])
        L["tag"] = np.where(L["item"] == "debt_current", cur_tag, "")
        return L

    def test_same_value_not_added_twice(self):
        # LITE 型：同一笔流动可转债同时标为 LongTermDebtCurrent 与 ShortTermBorrowings
        L = self.L("LongTermDebtCurrent", {"debt_noncurrent": 40.5, "debt_current": 1596.9, "st_borrowings": 1596.9})
        r = F.debt_asof(L, "Z", T("2026-09-01"), T("2026-06-30"))
        self.assertAlmostEqual(r["val"], 1637.4)
        self.assertIn("未重复相加", r["method"])

    def test_different_value_added(self):
        L = self.L("LongTermDebtCurrent", {"debt_noncurrent": 100, "debt_current": 10, "st_borrowings": 7})
        self.assertAlmostEqual(F.debt_asof(L, "Z", T("2026-09-01"), T("2026-06-30"))["val"], 117)

    def test_cap_at_combined(self):
        L = self.L("LongTermDebtCurrent", {"debt_noncurrent": 100, "debt_current": 10, "st_borrowings": 7,
                                           "debt_combined": 112})
        r = F.debt_asof(L, "Z", T("2026-09-01"), T("2026-06-30"))
        self.assertAlmostEqual(r["val"], 112)
        self.assertTrue(r["method"].startswith("c3"))


class TestDebtUnknown(unittest.TestCase):
    """该期末没有可见债务标签时记 NaN（不记 0），后续申报首次可见的值另给。"""
    E = "2025-06-30"

    def test_no_visible_tag_is_nan_with_late_value(self):
        L = pd.concat([long_rows("Z", "st_borrowings", [(None, self.E, 12.2, "2026-02-10")], "I"),
                       long_rows("Z", "debt_current", [(None, "2025-12-31", 30, "2026-02-10")], "I")])
        r = F.debt_asof(L, "Z", T("2025-08-10"), T(self.E))
        self.assertTrue(np.isnan(r["val"]))
        self.assertEqual(r["method"], F.NO_DEBT_TAG)
        self.assertNotIn("late_val", r)
        r = F.debt_asof(L, "Z", T("2025-08-10"), T(self.E), late_until=T("2026-10-02"))
        self.assertTrue(np.isnan(r["val"]))
        self.assertAlmostEqual(r["late_val"], 12.2)
        self.assertEqual(r["late_filed"], T("2026-02-10"))

    def test_never_tagged_issuer_is_zero(self):
        L = long_rows("Z", "cash", [(None, self.E, 50, "2025-08-10")], "I")
        r = F.debt_asof(L, "Z", T("2025-08-10"), T(self.E))
        self.assertEqual(r["val"], 0.0)
        self.assertEqual(r["method"], F.NEVER_DEBT_TAG)

    def test_explicit_zero_is_zero(self):
        L = long_rows("Z", "debt_current", [(None, self.E, 0.0, "2025-08-10")], "I")
        r = F.debt_asof(L, "Z", T("2025-08-10"), T(self.E))
        self.assertEqual(r["val"], 0.0)
        self.assertEqual(r["method"], "c1")

    def test_unsecured_tags_mapped(self):
        self.assertIn("UnsecuredLongTermDebt", F.STOCK_TAGS["us-gaap"]["debt_noncurrent"])
        self.assertIn("UnsecuredDebtCurrent", F.STOCK_TAGS["us-gaap"]["debt_current"])


class TestShareFixes(unittest.TestCase):
    def rows(self, item, rows, period="Q"):
        df = long_rows("X", item, rows, period)
        df["currency"] = "shares"
        return df

    def test_thousands_rescaled(self):
        q = [("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30")]
        L = pd.concat([
            self.rows("net_income", [(s, e, -68.037e6, "2025-05-06") for s, e in q]),
            self.rows("eps_diluted", [(s, e, -0.40, "2025-05-06") for s, e in q]),
            self.rows("diluted_shares", [(q[0][0], q[0][1], 170506, "2025-05-06"),
                                         (q[1][0], q[1][1], 170900, "2025-08-06")]),
            self.rows("basic_shares", [(q[0][0], q[0][1], 170506, "2025-05-06")]),
        ])
        out = F.fix_share_scale(L)
        d = out[out["item"] == "diluted_shares"].sort_values("end")
        self.assertEqual(list(d["val"]), [170506000.0, 170900000.0])
        self.assertTrue(all("×1000" in x for x in d["derived"]))
        self.assertEqual(out[out["item"] == "basic_shares"]["val"].iloc[0], 170506000.0)

    def test_eps_scale_fixed(self):
        q = [("2025-01-01", "2025-03-31", -0.10), ("2025-04-01", "2025-06-30", -0.18), ("2025-07-01", "2025-09-30", -100.0)]
        L = pd.concat([
            self.rows("net_income", [(s, e, -23e6, "2025-10-28") for s, e, _ in q]),
            self.rows("eps_diluted", [(s, e, v, "2025-10-28") for s, e, v in q]),
            self.rows("diluted_shares", [(s, e, 230e6 if v == -0.10 else 128e6 if v == -0.18 else 232e6, "2025-10-28")
                                         for s, e, v in q]),
        ])
        out = F.fix_share_scale(L)
        e = out[(out["item"] == "eps_diluted") & (out["end"] == T("2025-09-30"))]["val"].iloc[0]
        self.assertAlmostEqual(e, -0.1)

    def test_q4_fill_formula_and_loss(self):
        q = [("2025-01-01", "2025-03-31", 100), ("2025-04-01", "2025-06-30", 102), ("2025-07-01", "2025-09-30", 104)]
        L = pd.concat([
            self.rows("diluted_shares", [(s, e, v, "2025-11-01") for s, e, v in q]),
            self.rows("diluted_shares", [("2025-01-01", "2025-12-31", 103, "2026-02-15")], "FY"),
            self.rows("net_income", [("2025-10-01", "2025-12-31", 5.0, "2026-02-15")]),
        ])
        out = F.fill_q4_shares(L)
        q4 = out[(out["period"] == "Q") & (out["end"] == T("2025-12-31")) & (out["item"] == "diluted_shares")]
        self.assertEqual(len(q4), 1)
        d = [90, 91, 92, 92]
        self.assertAlmostEqual(q4["val"].iloc[0], (103 * 365 - (100 * 90 + 102 * 91 + 104 * 92)) / 92)
        self.assertEqual(q4["start"].iloc[0], T("2025-10-01"))
        self.assertEqual(q4["filed"].iloc[0], T("2026-02-15"))
        self.assertEqual(sum(d), 365)

    def test_q4_fill_split(self):
        # 10-K 的全年数已按 1 拆 10 追溯调整，前三季未调
        q = [("2025-07-01", "2025-09-30", 132e6), ("2025-10-01", "2025-12-31", 131.6e6), ("2026-01-01", "2026-03-31", 131.4e6)]
        L = pd.concat([
            self.rows("diluted_shares", [(s, e, v, "2026-04-30") for s, e, v in q]),
            self.rows("diluted_shares", [("2025-07-01", "2026-06-30", 1316e6, "2026-08-06")], "FY"),
        ])
        out = F.fill_q4_shares(L)
        q4 = out[(out["period"] == "Q") & (out["end"] == T("2026-06-30"))]
        self.assertEqual(len(q4), 1)
        self.assertAlmostEqual(q4["val"].iloc[0] / 1316e6, 1.0, places=2)
        self.assertIn("拆股", q4["derived"].iloc[0])


class TestParsing(unittest.TestCase):
    def test_row_numbers(self):
        self.assertEqual(F.row_numbers("| Net income | $ | 37,701 | $ | (28,243) | 12.5% | 3,201 |"),
                         [37701.0, -28243.0, 3201.0])

    def test_ntm_blend(self):
        est = pd.DataFrame({"avg": [100.0, 200.0], "numberOfAnalysts": [10, 9], "yearAgoRevenue": [80.0, 100.0]},
                           index=["0y", "+1y"])
        r = F.ntm_blend(est, T("2027-04-01"), T("2026-10-02"))
        w = (T("2027-04-01") - T("2026-10-02")).days / 365
        self.assertAlmostEqual(r["ntm"], w * 100 + (1 - w) * 200)


@unittest.skipUnless((F.VAL / "snapshot.csv").exists(), "产出不存在")
class TestConvRule(unittest.TestCase):
    def test_price_primary_tag_rejected(self):
        # BE 2030 票据形态：标签 19.554 百万是最大可发行股数，本金 ÷ 转股价 = 12.82 百万
        sh, cp, basis = F.conv_shares_rule(2.5e9, 194.97, 2.6926, 19.554e6)
        self.assertAlmostEqual(sh, 2.5e9 / 194.97)
        self.assertEqual(cp, 194.97)
        self.assertTrue(basis.startswith("本金 ÷ 转股价"))
        self.assertIn("未采用", basis)

    def test_tag_consistent(self):
        sh, _, basis = F.conv_shares_rule(1e9, 100.0, np.nan, 1.01e7)
        self.assertAlmostEqual(sh, 1e7)
        self.assertIn("一致", basis)

    def test_ratio_fallback(self):
        sh, cp, basis = F.conv_shares_rule(1e9, np.nan, 10.0, 5e7)
        self.assertAlmostEqual(sh, 1e7)
        self.assertAlmostEqual(cp, 100.0)
        self.assertIn("未采用", basis)

    def test_ratio_per_dollar(self):
        # LITE 2032 形态：比例按每 1 美元本金申报
        sh, _, basis = F.conv_shares_rule(1265e6, 187.77, 0.0053257, np.nan)
        self.assertEqual(basis, "本金 ÷ 转股价")
        sh2, cp2, b2 = F.conv_shares_rule(1265e6, np.nan, 0.0053257, np.nan)
        self.assertAlmostEqual(sh2 / sh, 1, places=4)
        self.assertAlmostEqual(cp2, 187.77, places=1)

    def test_tag_only(self):
        sh, cp, basis = F.conv_shares_rule(1e9, np.nan, np.nan, 8e6)
        self.assertEqual(sh, 8e6)
        self.assertIn("无法与本金核对", basis)

    def test_nothing(self):
        self.assertTrue(np.isnan(F.conv_shares_rule(1e9, np.nan, np.nan, np.nan)[0]))


class TestConv8K(unittest.TestCase):
    TXT = ("completed its previously announced upsized private offering of $4.2 billion aggregate principal amount of its "
           "2.875% Convertible Senior Notes due 2033 (the Notes) ... The conversion rate will initially be 10.2194 shares of "
           "CoreWeave's Class A common stock per $1,000 principal amount of Notes (equivalent to an initial conversion price of "
           "approximately $97.85 per share of CoreWeave's Class A common stock). The net proceeds from the offering were "
           "$4,137.0 million, after deducting ... The Capped Call Transactions cover, subject to anti-dilution adjustments, the "
           "number of shares of CoreWeave's Class A common stock that initially underlie the Notes. The cap price of the Capped "
           "Call Transactions is initially $199.70 per share ... The cost of the Capped Call Transactions was approximately $566.2 million.")

    def test_parse(self):
        c = F.parse_conv_8k(self.TXT)
        self.assertEqual((c["principal"], c["coupon"], c["due"]), (4.2e9, 0.02875, 2033))
        self.assertAlmostEqual(c["conv_shares"], 4.2e9 * 10.2194 / 1000)
        self.assertEqual((c["conv_price"], c["net_proceeds"], c["cc_cost"], c["cc_cap"], c["cc_strike"]),
                         (97.85, 4137.0e6, 566.2e6, 199.70, 97.85))

    def test_not_convertible(self):
        self.assertIsNone(F.parse_conv_8k("issued $1.0 billion aggregate principal amount of its 5.00% Senior Notes due 2030"))


class TestForeign6KParsing(unittest.TestCase):
    def test_cells_old_format(self):
        line = "| Property, plant and equipment | (319,258,103 | ) | $ | (192,294,786 | )"
        self.assertEqual(F._amounts(line, False), [-319258103.0, -192294786.0])

    def test_amount_and_pct_columns(self):
        line = "| Cash and cash equivalents (Note 6) | $ | 467,613,443 | 19 | $ | 455,399,336 | 20 | $ | 649,697,262 | 29 |"
        self.assertEqual(F._amounts(line, True), [467613443.0, 455399336.0, 649697262.0])

    def test_eps_footnote_letter(self):
        self.assertEqual(F._amounts("| EPS (NT$) | 4.51 b | 2.37 b | 90.6 | 4.47 b | 0.8", False)[0], 4.51)
        self.assertEqual(F._amounts("| EPS (NT$) | 27.25b | 15.36c | 77.4", False)[0], 27.25)

    def test_row_skips_heading(self):
        L = ["| EQUITY ATTRIBUTABLE TO SHAREHOLDERS OF THE PARENT |",
             "| Equity attributable to shareholders of the parent | 6,432,518,334 | 69 | 5,419,595,994 | 68"]
        self.assertEqual(F._row(L, r"Equity attributable to shareholders of the parent"), 1)

    def test_hbm_note_column_dropped(self):
        self.assertEqual(F._vals_note("| Cash and cash equivalents | 8 | $ | 890.9 | $ | 568.9 |", 2), [890.9, 568.9])
        self.assertEqual(F._vals_note("| Cash | $ | 310,564 | $ | 439,135 |", 2), [310564.0, 439135.0])


class TestImpliedAndSplits(unittest.TestCase):
    def test_implied_shares_added_only_when_missing(self):
        ni = long_rows("X", "net_income", [("2021-07-01", "2021-09-30", 18936e6, "2021-10-27"),
                                           ("2023-04-01", "2023-06-30", 18368e6, "2023-07-26")])
        eps = long_rows("X", "eps_diluted", [("2021-07-01", "2021-09-30", 27.99, "2021-10-27"),
                                             ("2023-04-01", "2023-06-30", 1.44, "2023-07-26")])
        sh = long_rows("X", "diluted_shares", [("2023-04-01", "2023-06-30", 12.764e9, "2023-07-26")])
        out = F.fill_implied_shares(pd.concat([ni, eps, sh], ignore_index=True))
        d = out[out["item"] == "diluted_shares"].sort_values("end")
        self.assertEqual(len(d), 2)
        self.assertAlmostEqual(d["val"].iloc[0], 18936e6 / 27.99)
        self.assertTrue(d["derived"].iloc[0].startswith("净利润 ÷ 稀释 EPS"))

    def test_implied_skips_small_eps_and_sign_mismatch(self):
        ni = long_rows("X", "net_income", [("2021-07-01", "2021-09-30", -5e6, "2021-10-27"),
                                           ("2021-10-01", "2021-12-31", 5e6, "2022-01-27")])
        eps = long_rows("X", "eps_diluted", [("2021-07-01", "2021-09-30", 0.6, "2021-10-27"),
                                             ("2021-10-01", "2021-12-31", 0.02, "2022-01-27")])
        out = F.fill_implied_shares(pd.concat([ni, eps], ignore_index=True))
        self.assertEqual((out["item"] == "diluted_shares").sum(), 0)

    def test_q4_split_per_quarter(self):
        """全年数已按 1 拆 20 追溯调整；一季度是拆股前首次申报的数，二三季度已是拆股后。"""
        rows = long_rows("G", "diluted_shares", [("2022-01-01", "2022-03-31", 667.6e6, "2022-04-27"),
                                                 ("2022-04-01", "2022-06-30", 13.22e9, "2022-07-27"),
                                                 ("2022-07-01", "2022-09-30", 13.12e9, "2022-10-26")])
        fy = long_rows("G", "diluted_shares", [("2022-01-01", "2022-12-31", 13.159e9, "2023-02-03")], period="FY")
        out = F.fill_q4_shares(pd.concat([rows, fy], ignore_index=True))
        q4 = out[(out["period"] == "Q") & (out["end"] == T("2022-12-31"))]
        self.assertEqual(len(q4), 1)
        self.assertAlmostEqual(q4["val"].iloc[0] / 12.94e9, 1.0, delta=0.02)
        self.assertIn("1 拆 20", q4["derived"].iloc[0])

    def test_split_factor(self):
        if not F.REFRESH_PRICES.exists():
            self.skipTest("无刷新日线")
        self.assertEqual(F.split_factor("NVDA", "2021-05-26"), 40.0)
        self.assertEqual(F.split_factor("NVDA", "2024-05-29"), 10.0)
        self.assertEqual(F.split_factor("NVDA", "2024-08-28"), 1.0)
        self.assertEqual(F.split_factor("WDC", "2024-08-01"), 1.0)   # 分拆的价格调整不改股数
        sp = F.stock_splits()
        w = sp[sp["ticker"] == "WDC"]
        self.assertFalse(w["is_split"].iloc[0])


class TestInstanceMatch(unittest.TestCase):
    def _f(self, rows):
        return pd.DataFrame([dict(tag=t, start=None, end=T(e), dims=d, val=v) for t, e, d, v in rows])

    def test_nondimensional(self):
        f = self._f([("nvda:Custom", "2026-01-25", {}, 39.0e9), ("Other", "2026-01-25", {}, 1.0)])
        self.assertEqual(F.instance_match(f, "2026-01-25", 39.0e9), "nvda:Custom")
        self.assertIsNone(F.instance_match(f, "2026-01-26", 39.0e9))

    def test_dimensional_sum_same_axes(self):
        bsl = "BalanceSheetLocationAxis"
        f = self._f([("MarketableSecurities", "2026-01-25", {bsl: "MS", "FinancialInstrumentAxis": "UST"}, 21.0),
                     ("MarketableSecurities", "2026-01-25", {bsl: "MS", "FinancialInstrumentAxis": "Corp"}, 15.0),
                     ("MarketableSecurities", "2026-01-25", {bsl: "MS", "FinancialInstrumentAxis": "Corp"}, 15.0),  # 重复事实
                     ("MarketableSecurities", "2026-01-25", {bsl: "Other", "FinancialInstrumentAxis": "Corp"}, 4.0)])
        self.assertIn("MarketableSecurities", F.instance_match(f, "2026-01-25", 36.0))
        self.assertIsNone(F.instance_match(f, "2026-01-25", 40.0))   # 不跨 BalanceSheetLocationAxis 成员相加


class TestOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = pd.read_csv(F.VAL / "snapshot.csv").set_index("ticker")
        cls.q = pd.read_csv(F.VAL / "fundamentals_quarterly.csv", parse_dates=["period_start", "period_end", "filed"])

    def test_pool_complete(self):
        self.assertEqual(sorted(self.s.index), sorted(F.POOL))
        self.assertEqual(self.s["ttm_revenue"].isna().sum(), 0)
        self.assertEqual(self.s["ev"].isna().sum(), 0)

    def test_ttm_matches_quarterly(self):
        for t in ["MU", "INTC", "LITE", "BE"]:
            g = self.q[self.q["ticker"] == t].sort_values("period_end")
            g = g[g["filed"] <= F.ASOF].tail(4)
            self.assertAlmostEqual(g["revenue"].sum() / self.s.loc[t, "ttm_revenue"], 1.0, places=6, msg=t)

    def test_adi_debt_not_zero(self):
        # ADI 10-K（2021-12-03）资产负债表：UnsecuredLongTermDebt 6,253,212,000 + UnsecuredDebtCurrent 516,663,000
        for e, lo in [("2021-10-30", 6.0e9), ("2022-10-29", 6.0e9)]:
            r = self.q[(self.q["ticker"] == "ADI") & (self.q["period_end"] == T(e))].iloc[0]
            self.assertGreater(r["debt"], lo, msg=e)
        r = self.q[(self.q["ticker"] == "ADI") & (self.q["period_end"] == T("2021-10-30"))].iloc[0]
        self.assertAlmostEqual(r["debt"], 6253212000 + 516663000, delta=1)

    def test_no_debt_recorded_as_zero_without_tag(self):
        # 债务为 0 的季末必须来自显式标签或从未打过债务标签的发行人；无可见标签的为空
        z = self.q[self.q["debt"] == 0]
        self.assertTrue(z["debt_method"].isin(["c1", "c2", "c3", "c0", F.NEVER_DEBT_TAG]).all() if len(z) else True)
        nv = self.q[self.q["debt_method"] == F.NO_DEBT_TAG]
        self.assertTrue(nv["debt"].isna().all())
        ax = self.q[(self.q["ticker"] == "AXTI") & (self.q["period_end"] == T("2021-12-31"))].iloc[0]
        self.assertTrue(np.isnan(ax["debt"]))
        self.assertAlmostEqual(ax["debt_late_visible"] / 1e6, 12.229, places=3)
        self.assertEqual(str(ax["debt_late_filed"]), "2022-11-10")

    def test_filed_not_before_period_end(self):
        self.assertTrue((self.q["filed"] >= self.q["period_end"]).all())

    def test_quarter_lengths(self):
        d = (self.q["period_end"] - self.q["period_start"]).dt.days + 1
        self.assertTrue(d.between(80, 105).all())

    def test_tsm_ads(self):
        r = self.s.loc["TSM"]
        self.assertAlmostEqual(r["mktcap"] / (r["price"] * r["shares_used"]), 1.0, places=9)
        self.assertLess(r["shares_used"], 6e9)   # ADS 当量（约 51.9 亿），不是普通股（约 259 亿）

    def test_mu_fq4_from_press_release(self):
        g = self.q[(self.q["ticker"] == "MU") & (self.q["period_end"] == "2026-09-03")]
        self.assertEqual(len(g), 1)
        self.assertEqual(str(g["filed"].iloc[0].date()), "2026-09-30")

    def test_multi_class_shares(self):
        for t in ["GOOGL", "CBRS"]:
            self.assertGreater(self.s.loc[t, "shares_sec_classes"], 1)
            r = self.s.loc[t]
            self.assertAlmostEqual(r.shares_used, r.shares_sec + r.proforma_shares_added)
            self.assertAlmostEqual(r.shares_diff_yf_vs_sec, r.shares_yf / r.shares_sec - 1)
            if abs(r.shares_diff_yf_vs_sec) >= 0.02:
                md = (F.OUT_DIR / 'FUND.md').read_text()
                line = next(x for x in md.splitlines() if x.startswith('采用股数与 yfinance'))
                self.assertIn(t + '（', line)  # 数据商不是股数真值；一手来源优先，差异必须披露

    def test_diluted_shares_vs_cover(self):
        """每只、每季 diluted_shares ÷ 同期封面股数在 0.2–5 之间（封面取 filed 最接近的 dei；
        无 dei 的多股类名字只查距 10-02 400 天内的季度、对现用股数）。拆股：同期封面与季度股数同一口径，
        无需另调；跨拆股的比较只出现在无 dei 的名字，该窗口内没有拆股。"""
        L = pd.read_csv(F.VAL / "fundamentals_long.csv", parse_dates=["start", "end", "filed"])
        cov = L[L["item"] == "shares_outstanding_cover"]
        bad = []
        for r in self.q[self.q["diluted_shares"].notna()].itertuples(index=False):
            c = cov[cov["ticker"] == r.ticker]
            ref = np.nan
            if len(c):
                dd = (c["filed"] - r.filed).dt.days.abs()
                if dd.min() <= 200:
                    ref = c.loc[dd.idxmin(), "val"]
            if pd.isna(ref) and (F.ASOF - r.period_end).days <= 400:
                ref = self.s.loc[r.ticker, "shares_used"] * (F.TSM_ADS_RATIO if r.ticker == "TSM" else 1)
            if pd.notna(ref) and not 0.2 <= r.diluted_shares / ref <= 5:
                bad.append((r.ticker, str(r.period_end.date()), r.diluted_shares, ref))
        self.assertEqual(bad, [])

    def test_implied_shares_consistent(self):
        """|EPS| ≥ 0.10 的季度：净利润 ÷ 稀释 EPS 与 diluted_shares 相差不超过 2 倍。"""
        q = self.q[(self.q["eps_diluted"].abs() >= 0.10) & self.q["diluted_shares"].notna() & self.q["net_income"].notna()]
        r = q["net_income"] / q["eps_diluted"] / q["diluted_shares"]
        r = r[np.sign(q["net_income"]) == np.sign(q["eps_diluted"])]
        self.assertTrue(r.between(0.5, 2).all(), q.loc[~r.between(0.5, 2), ["ticker", "period_end"]].to_string())

    def test_tem_thousands_fixed(self):
        g = self.q[(self.q["ticker"] == "TEM") & (self.q["period_end"] == "2026-06-30")]
        self.assertAlmostEqual(g["diluted_shares"].iloc[0], 182397000.0)
        self.assertIn("×1000", g["diluted_shares_basis"].iloc[0])

    def test_q4_rows_filled(self):
        for t, d in [("INTC", "2023-12-30"), ("INTC", "2024-12-28"), ("INTC", "2025-12-27"), ("MU", "2025-08-28"),
                     ("WDC", "2025-06-27"), ("LITE", "2025-06-28")]:
            g = self.q[(self.q["ticker"] == t) & (self.q["period_end"] == d)]
            self.assertTrue(g["diluted_shares"].notna().all() and len(g) == 1, (t, d))
            self.assertNotEqual(g["diluted_shares_basis"].iloc[0], "无")
        mu = self.q[(self.q["ticker"] == "MU") & (self.q["period_end"] == "2025-08-28")]["diluted_shares"].iloc[0]
        self.assertAlmostEqual(mu / 1.131e9, 1.0, delta=0.01)   # 8-K 新闻稿 FQ4-25 稀释股数 1,131 百万

    def test_nvda_short_term_investments(self):
        # NVDA 10-Q 0001045810-26-000075：DebtSecuritiesCurrent 2026-07-26 = 34,143,000,000；2026-01-25 = 39,065,000,000
        r = self.s.loc["NVDA"]
        if F.ASOF >= T('2026-11-17'):
            from cc14.sell.test_nvda_release import independent_rows, DIRECTORY, PREFIX, END
            self.assertEqual(str(r['bs_end']), str(END.date()))
            # 从独立附件的债券投资行取值，不能将权益证券算入现金管理余额。
            source = independent_rows(DIRECTORY / (PREFIX + 'supplementalfinancialinfor.htm'))
            values = [v for label, v in source if label == 'Marketable debt securities' and len(v) == 2]
            self.assertEqual(len(values), 1)
            expected = values[0][0] * 1e6
        else:
            self.assertEqual(str(r['bs_end']), '2026-07-26')
            expected = 34.143e9
        self.assertAlmostEqual(r['st_investments'], expected, delta=0.5)
        self.assertAlmostEqual(r['net_debt'], r['debt'] - r['cash'] - expected, delta=1.0)
        self.assertLess(r["net_debt"], 0)
        g = self.q[self.q["ticker"] == "NVDA"].set_index("period_end")
        self.assertAlmostEqual(g.loc["2026-07-26", "st_investments"], 34.143e9, delta=0.5)
        self.assertAlmostEqual(g.loc["2026-01-25", "st_investments"], 39.065e9, delta=0.5)   # 10-K 原申报日可见
        self.assertTrue(g.loc[g.index >= "2025-01-01", "st_investments"].notna().all())

    def test_klac_marketable_securities(self):
        # KLAC 10-K：AvailableForSaleSecuritiesDebtSecurities 2026-06-30 = 3,205,794,000，无非流动投资
        r = historical_snapshot('KLAC')
        self.assertAlmostEqual(r["st_investments"], 3205794000, delta=0.5)
        current = self.s.loc['KLAC']
        q = self.q[(self.q.ticker == 'KLAC') & (self.q.period_end == T(current.bs_end))].iloc[0]
        self.assertAlmostEqual(current.st_investments, q.st_investments, delta=.5)
        self.assertLess(abs(r["cash_sec_vs_yf"]), 0.02)
        g = self.q[(self.q["ticker"] == "KLAC") & (self.q["period_end"] >= "2021-01-01")]
        self.assertTrue(g["st_investments"].notna().all())

    def test_cash_crosscheck_rule(self):
        s = self.s
        flag = (s["cash_sec_vs_yf"].abs() > 0.10) & \
            ((s["cash_yf_total"] - (s["cash_reported"] + s["st_investments"])).abs() > 0.01 * s["mktcap"])
        for t in s.index[flag]:   # 超过阈值的都有处理说明
            self.assertRegex(s.loc[t, "cash_method"], "权益证券|改用 yfinance|须人工核对", t)
        self.assertEqual(s["cash_method"].isna().sum(), 0)
        tem = historical_snapshot('TEM')   # 上期差额为权益证券；本期规则由上面的动态阈值核查
        self.assertIn("权益证券", tem["cash_method"])
        self.assertAlmostEqual(tem["eq_securities_fvni"], 216377000, delta=0.5)

    def test_lite_debt_not_double_counted(self):
        cur = self.s.loc['LITE']
        q = self.q[(self.q.ticker == 'LITE') & (self.q.period_end == T(cur.bs_end))].iloc[0]
        self.assertAlmostEqual(cur.debt, q.debt, delta=.5)
        r = historical_snapshot('LITE')
        self.assertAlmostEqual(r["debt"] / 1e6, 1637.4, places=1)
        self.assertLess(r["net_debt"], 0)

    def test_intc_proforma_offering(self):
        cur = self.s.loc['INTC']
        if T(cur.bs_end) == T('2026-09-26'):
            self.assertEqual(cur.proforma_cash_added, 0)  # 已进新季报，不重复加六月之后的发行
            self.assertEqual(cur.proforma_shares_added, 0)
        self.assertAlmostEqual(cur.shares_used, cur.shares_sec + cur.proforma_shares_added)
        r = historical_snapshot('INTC')
        self.assertAlmostEqual(r["shares_used"], r["shares_sec"] + 210526315 + 31578947)
        self.assertAlmostEqual(r["proforma_cash_added"], 22.62e9)
        self.assertAlmostEqual(r["cash"], r["cash_reported"] + 22.62e9)
        self.assertAlmostEqual(r["ev"], r["mktcap"] + r["debt"] - r["cash"] - r["st_investments"] + r["nci"], delta=1)

    def test_hbm_interim_shares(self):
        self.assertEqual(historical_snapshot('HBM')['shares_used'], 444144760)
        self.assertIn('6-K', self.s.loc['HBM', 'shares_sec_source'])
        self.assertEqual(self.s.loc['HBM', 'shares_sec_date'], self.s.loc['HBM', 'bs_end'])
        self.assertEqual(self.s.loc['HBM', 'shares_used'], self.s.loc['HBM', 'shares_sec'])

    def test_ev_ifc_identity(self):
        s = self.s
        ev = s["price"] * s["shares_ifc"] + s["net_debt"] - s["conv_itm_carrying"] + s["nci"] + s["pref_claim_value"].fillna(0)
        self.assertTrue(np.allclose(ev, s["ev_ifc"], rtol=1e-9))
        self.assertAlmostEqual(s.loc["LITE", "pref_asconv_shares"], 2.9e6)
        c = pd.read_csv(F.VAL / "convertibles.csv")
        x = c[(c["ticker"] == "LITE") & c["instrument"].str.contains("2032")]
        self.assertAlmostEqual(x["conv_shares"].iloc[0], 1265e6 / 187.77, places=0)

    def test_conv_shares_times_price_equals_principal(self):
        c = pd.read_csv(F.VAL / "convertibles.csv")
        self.assertGreater(len(c), 0)
        u = c[c["conv_price"].isna()]          # 条款未识别的行：列出、按价外处理
        self.assertTrue(u["conv_basis"].str.startswith("转股价未识别").all())
        self.assertFalse(u["itm"].astype(bool).any())
        c = c[c["conv_price"].notna()]
        err = (c["conv_shares"] * c["conv_price"] / c["principal"] - 1).abs()
        self.assertTrue((err <= F.CONV_TOL).all(), c.loc[err > F.CONV_TOL, ["ticker", "instrument"]].to_string())
        be = c[(c["ticker"] == "BE") & c["instrument"].str.contains("2030")]
        self.assertAlmostEqual(be["conv_shares"].iloc[0], 2.5e9 / 194.97, places=0)

    def test_targets18(self):
        spec18 = {"BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL", "MU", "HBM", "INTC", "NBIS", "LITE", "CBRS",
                  "TSM", "NVDA", "GOOGL", "CRWV"}
        self.assertEqual(set(self.s.index[self.s["group"].astype(str) == "18"]), spec18)
        self.assertEqual(len(self.s) - len(spec18), 11)
        for t in spec18:
            cp = F.CHAINS / f"{t}.parquet"
            # 有本期链且不是临时占位链（占位链带 quote_asof 列，不作现价）→ 取链；否则取 yfinance 日线
            if cp.exists() and "quote_asof" not in pd.read_parquet(cp).columns:
                self.assertIn("期权链", self.s.loc[t, "price_source"], t)
            else:
                self.assertIn("yfinance", self.s.loc[t, "price_source"], t)

    def test_added4_core_fields(self):
        """SPEC v0.2 加入的四只：估值所需的核心字段都有值；TSM 为新台币申报、按 5 股 = 1 ADS；GOOGL 多股类相加。"""
        core = ["price", "shares_used", "mktcap", "ev", "ttm_revenue", "ttm_op_income", "ttm_net_income", "ttm_fcf",
                "rev_ntm", "ntm_rev_growth", "pt_mean", "fcf_margin_peak"]
        for t in ["TSM", "NVDA", "GOOGL", "CRWV"]:
            for c in core:
                self.assertTrue(pd.notna(self.s.loc[t, c]), f"{t} {c}")
        self.assertEqual(self.s.loc["TSM", "fin_currency"], "TWD")
        self.assertEqual(F.TSM_ADS_RATIO, 5)
        self.assertGreater(int(self.s.loc["GOOGL", "shares_sec_classes"]), 1)

    def test_net_over_op_note(self):
        """FUND §5 的"净利润 ≥ 1.25 × 营业利润"清单与 snapshot 一致（GOOGL 在内）。"""
        md = (F.OUT_DIR / "FUND.md").read_text(encoding="utf-8")
        line = next(x for x in md.splitlines() if x.startswith("- TTM 净利润不低于营业利润"))
        s = self.s
        hi = s[(s["ttm_op_income"] > 0) & (s["ttm_net_income"] >= F.NET_OVER_OP_MIN * s["ttm_op_income"])].index
        self.assertIn("GOOGL", hi)
        for t in s.index:
            self.assertEqual(f"{t}（营业利润" in line, t in hi, t)

    def test_targets_history_for_v1(self):
        """18 只研究对象：上市满五年的，2021-09-30 起每季都有营收、净利润与稀释股数（V1 的五年窗口）。"""
        short = {"TEM", "NBIS", "CBRS", "CRWV"}   # 上市不满五年或季度数来源不含股数（见 FUND.md）
        for t in set(F.TARGETS) - short:
            g = self.q[(self.q["ticker"] == t) & (self.q["period_end"] >= "2021-09-01")]
            self.assertGreaterEqual(len(g), 19, t)
            self.assertEqual(g["revenue"].isna().sum(), 0, t)
            self.assertEqual(g["net_income"].isna().sum(), 0, t)
            self.assertEqual(g["diluted_shares"].isna().sum(), 0, t)
            self.assertEqual(g["cash"].isna().sum(), 0, t)

    def test_tsm_6k_basis(self):
        L = pd.read_csv(F.VAL / "fundamentals_long.csv", parse_dates=["start", "end", "filed"])
        g = L[(L["ticker"] == "TSM") & (L["item"] == "net_income") & (L["period"] == "FY") & (L["end"] == "2024-12-31")]
        self.assertTrue((g["form"] == "6-K").all())                       # 不混入 20-F（IASB 版）
        self.assertAlmostEqual(g["val"].iloc[0] / 1e9, 1173.27, delta=0.1)
        r = L[(L["ticker"] == "TSM") & (L["item"] == "revenue") & (L["period"] == "Q") & (L["end"] == "2026-06-30")]
        self.assertEqual(str(r.sort_values("filed")["filed"].iloc[0].date()), "2026-07-16")   # 新闻稿日首次可见
        q = self.q[self.q["ticker"] == "TSM"].set_index("period_end")
        for y in range(2020, 2026):   # 四季之和 = 年报（6-K 年度财报，千新台币）
            fy = L[(L["ticker"] == "TSM") & (L["item"] == "revenue") & (L["period"] == "FY") &
                   (L["end"] == f"{y}-12-31")].sort_values("filed")["val"].iloc[-1]
            s4 = sum(q.loc[f"{y}-{m}", "revenue"] for m in ("03-31", "06-30", "09-30", "12-31"))
            self.assertAlmostEqual(s4 / fy, 1.0, delta=1e-4, msg=y)

    def test_tsm_local_basis(self):
        """ADR 溢价：_local 列按 2330.TW × 5 ÷ 汇率；独立重算本期 ASOF 的溢价与市值。"""
        r = self.s.loc["TSM"]
        d = F.yf_dir()
        tw = pd.read_csv(d / f"{F.TW_PRICE_KEY}.csv", index_col=0, parse_dates=True)["Close"].dropna()
        tw = tw.loc[:F.ASOF]                      # ASOF 当日或之前最近一个台股交易日（台股可能休市）
        self.assertEqual(pd.Timestamp(r["price_local_date"]), tw.index[-1])
        unit = F.TSM_ADS_RATIO * float(tw.iloc[-1]) / (1 / r["fx_usd_per_fin"])
        self.assertAlmostEqual(r["price_local_usd_per_unit"], unit, places=6)
        self.assertAlmostEqual(r["adr_premium"], r["price"] / unit - 1, places=9)
        self.assertAlmostEqual(r["mktcap_local"], r["shares_used"] * unit, delta=1)
        self.assertAlmostEqual(r["ev_local"] - r["mktcap_local"], r["ev"] - r["mktcap"], delta=1)
        self.assertAlmostEqual(r["ev_sales_ttm_local"], r["ev_local"] / r["ttm_revenue"], places=9)
        self.assertGreater(r["adr_premium"], 0)
        # 其余 28 只：_local 列等于主列
        o = self.s.drop(index="TSM")
        for a, b in [("mktcap_local", "mktcap"), ("ev_local", "ev"), ("ev_ntm_sales_local", "ev_ntm_sales")]:
            self.assertTrue(np.allclose(o[a], o[b], equal_nan=True), a)
        self.assertTrue(o["adr_premium"].isna().all())

    def test_tsm_local_daily_and_fx_cols(self):
        dd = pd.read_csv(F.VAL / "tsm_local_daily.csv", parse_dates=["date"]).set_index("date")
        self.assertLessEqual(dd.index.min(), pd.Timestamp("2019-01-02"))
        self.assertEqual(dd.index.max(), F.ASOF)
        last = dd.loc[F.ASOF]
        self.assertAlmostEqual(last["adr_premium"], self.s.loc["TSM", "adr_premium"], places=7)
        tq = self.q[self.q["ticker"] == "TSM"]
        self.assertFalse(tq["fx_fin_per_usd_filed"].isna().any())
        self.assertTrue(tq["fx_fin_per_usd_filed"].between(25, 36).all())
        self.assertTrue((self.q.loc[self.q["currency"] == "USD", "fx_fin_per_usd_end"] == 1.0).all())
        self.assertGreater(tq["fx_fin_per_usd_filed"].max() / tq["fx_fin_per_usd_filed"].min(), 1.05)   # 逐日，不是单一汇率

    def test_crwv_convertibles(self):
        current = pd.read_csv(F.VAL / 'convertibles.csv')
        cur = current[current.ticker == 'CRWV']
        if T(self.s.loc['CRWV', 'bs_end']) == T('2026-09-30'):
            self.assertFalse(cur.status.str.startswith('期后').any())
            self.assertEqual(self.s.loc['CRWV', 'postbs_conv_shares'], 0)
            self.assertAlmostEqual(cur.principal.sum(), 10.8e9, delta=1)  # 2031 / 2032 / 2033 三笔，最新季度 XBRL
        cv = pd.read_csv(HISTORY / 'convertibles.csv')
        c = cv[cv["ticker"] == "CRWV"].set_index("instrument")
        self.assertEqual(c.loc["A2031ConvertibleSeniorNotesMember", "conv_price"], 107.80)
        self.assertEqual(c.loc["A2031ConvertibleSeniorNotesMember", "principal"], 2.6e9)
        post = c[c["status"].str.startswith("期后")]
        self.assertEqual(len(post), 1)
        self.assertEqual((post["principal"].iloc[0], post["conv_price"].iloc[0]), (4.2e9, 97.85))
        r = historical_snapshot('CRWV')
        self.assertAlmostEqual(r["postbs_conv_shares"] / 1e6, 42.92, delta=0.01)
        self.assertAlmostEqual(r["net_debt_proforma_postbs"] - r["net_debt"], 4.2e9 - (4137.0e6 - 566.2e6), delta=1)
        # 同一债券的两个成员名不重复列出（WDC、LITE）
        for t, n in [("WDC", 1), ("LITE", 4)]:
            self.assertEqual(int((cv["ticker"] == t).sum()), n, t)

    def test_hbm_6k_sum_matches_40f(self):
        L = pd.read_csv(F.VAL / "fundamentals_long.csv", parse_dates=["start", "end", "filed"])
        q = self.q[self.q["ticker"] == "HBM"].set_index("period_end")
        for y in range(2020, 2026):
            fy = L[(L["ticker"] == "HBM") & (L["item"] == "revenue") & (L["period"] == "FY") &
                   (L["end"] == f"{y}-12-31") & L["source"].str.contains("companyfacts")]
            if fy.empty:
                continue
            s4 = sum(q.loc[f"{y}-{m}", "revenue"] for m in ("03-31", "06-30", "09-30", "12-31"))
            self.assertAlmostEqual(s4 / fy.sort_values("filed")["val"].iloc[-1], 1.0, delta=1e-3, msg=y)

    def test_googl_implied_and_split_basis(self):
        g = self.q[(self.q["ticker"] == "GOOGL") & (self.q["period_end"] == "2021-09-30")].iloc[0]
        self.assertAlmostEqual(g["diluted_shares"], 18936e6 / 27.99, delta=1)
        self.assertEqual(g["split_factor_to_asof"], 20.0)
        self.assertAlmostEqual(g["diluted_shares_asof_basis"] / 1e9, 13.53, delta=0.05)

    def test_no_contact_email_in_outputs(self):
        p = ROOT / "config" / "sec_contact.local"
        if not p.exists():
            self.skipTest("无联系邮箱文件")
        email = p.read_text(encoding="utf-8").strip().encode()
        files = [f for f in list(F.VAL.rglob("*")) + list(F.OUT_DIR.rglob("*")) if f.is_file()]
        hit = [str(f) for f in files if f.stat().st_size < 50_000_000 and email in f.read_bytes()]
        self.assertEqual(hit, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
