"""cc14 价格、日历、元数据、持仓的测试。
运行（项目根目录）：/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc14/data/tests
前半部分是纯函数测试；后半部分检查已生成的数据文件（文件不存在时跳过）。
"""
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(ROOT / "src"))
import build_calendar as bc  # noqa: E402
import build_positions as bp  # noqa: E402
import fetch_prices as fp  # noqa: E402
from cc14.model import common as C  # noqa: E402

CC = ROOT / "data" / "cc14"
FILES = ["prices_daily.csv", "trading_calendar.csv", "ticker_meta.csv", "positions.csv"]
HAVE = all((CC / f).exists() for f in FILES)


class TestCalendarRules(unittest.TestCase):
    def test_easter(self):
        for y, d in [(2016, date(2016, 3, 27)), (2019, date(2019, 4, 21)), (2024, date(2024, 3, 31)),
                     (2026, date(2026, 4, 5)), (2027, date(2027, 3, 28))]:
            self.assertEqual(bc.easter(y), d)

    def test_known_days(self):
        cal = bc.build_calendar().set_index("date")
        closed = [date(2018, 12, 5), date(2025, 1, 9), date(2022, 6, 20), date(2021, 12, 24), date(2017, 1, 2),
                  date(2020, 7, 3), date(2026, 7, 3), date(2027, 12, 24), date(2027, 7, 5), date(2016, 3, 25)]
        for d in closed:
            self.assertEqual(cal.loc[d, "is_session"], 0, d)
        opened = [date(2021, 12, 31), date(2022, 12, 30), date(2021, 6, 18), date(2026, 7, 2), date(2027, 7, 2),
                  date(2027, 12, 23), date(2026, 9, 25)]
        for d in opened:
            self.assertEqual(cal.loc[d, "is_session"], 1, d)
            self.assertEqual(cal.loc[d, "early_close"], 0, d)
        for d in [date(2018, 12, 24), date(2019, 7, 3), date(2025, 11, 28), date(2026, 11, 27), date(2026, 12, 24),
                  date(2027, 11, 26)]:
            self.assertEqual((cal.loc[d, "is_session"], cal.loc[d, "early_close"]), (1, 1), d)
        self.assertEqual(len(cal), (date(2027, 12, 31) - date(2016, 1, 1)).days + 1)

    def test_page_matches_rules(self):
        self.assertEqual(bc.page_compare(bc.build_calendar())["mismatch"], [])


class TestPriceTransforms(unittest.TestCase):
    def test_raw_factor(self):
        idx = pd.DatetimeIndex(["2024-06-06", "2024-06-07", "2024-06-10", "2024-06-11"])
        sp = pd.Series({pd.Timestamp("2024-06-10"): 10.0, pd.Timestamp("2030-01-02"): 2.0})
        np.testing.assert_allclose(fp.raw_factor(idx, sp), [20, 20, 2, 2])

    def test_build_one(self):
        idx = pd.DatetimeIndex(["2026-09-23", "2026-09-24", "2026-09-25", "2026-09-28"])
        h = pd.DataFrame({"Open": [1.0, 1.1, 5.0, 5.2], "High": [1.2, 1.2, 5.5, 5.5], "Low": [0.9, 1.0, 4.9, 5.0],
                          "Close": [1.0, 1.1, 5.2, 5.3], "Adj Close": [0.99, 1.09, 5.2, 5.3], "Volume": [10, 20, 3, 4],
                          "Dividends": 0.0, "Stock Splits": [0, 0, 0.2, 3.0]}, index=idx)
        out = fp.build_one(h, "X")
        self.assertEqual(list(out.columns), ["date", "ticker", "open", "high", "low", "close", "close_raw", "adj_close", "volume"])
        self.assertEqual(len(out), 3)                     # END 之后的行不输出
        # 09-25 的 1:5 合股当日生效（不计），09-28 的 3:1 拆股（END 之后）仍计入
        np.testing.assert_allclose(out.close_raw, [1.0 * 0.2 * 3, 1.1 * 0.2 * 3, 5.2 * 3])

    def test_tier(self):
        self.assertEqual([bp.tier(x, 1) for x in [100, 99.99, 10, 9.99]], ["A", "B", "B", "C"])
        self.assertEqual(bp.tier(500, 0), "none")


@unittest.skipUnless(HAVE, "数据文件未生成")
class TestDataFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.px = pd.read_csv(CC / "prices_daily.csv", parse_dates=["date"])
        cls.cal = pd.read_csv(CC / "trading_calendar.csv", parse_dates=["date"])
        cls.meta = pd.read_csv(CC / "ticker_meta.csv")
        cls.pos = pd.read_csv(CC / "positions.csv")

    def test_formats(self):
        self.assertEqual(list(self.px.columns), "date,ticker,open,high,low,close,close_raw,adj_close,volume".split(","))
        self.assertEqual(list(self.cal.columns), "date,is_session,early_close,note".split(","))
        self.assertEqual(list(self.meta.columns), "ticker,first_valid_date,exchange,currency,note".split(","))
        self.assertEqual(list(self.pos.columns), ("ticker,issuer_13f,shares_13f,value_13f_usd,S_asof,value_asof_usd,"
                                                  "bp_13f_total,contracts_20pct,contracts_30pct,tier_prelim").split(","))
        self.assertEqual(sorted(self.px.ticker.unique()), sorted(C.POOL + ["SPY"]))
        self.assertEqual(sorted(self.pos.ticker), sorted(C.TICKERS14))
        self.assertFalse(self.px.duplicated(["ticker", "date"]).any())
        self.assertEqual(self.px.date.max(), C.ASOF)

    def test_price_dates_are_sessions(self):
        s = set(self.cal.loc[self.cal.is_session == 1, "date"])
        self.assertTrue(self.px.date.isin(s).all())
        spy = set(self.px.loc[self.px.ticker == "SPY", "date"])
        w = [d for d in s if pd.Timestamp("2018-01-02") <= d <= C.ASOF]
        self.assertEqual([d for d in w if d not in spy], [])

    def test_nvda_split_raw(self):
        # NVDA 2024-06-10 10:1 拆股：06-07 的 close_raw 是 close 的 10 倍（之后无别的拆股），06-10 相同
        n = self.px[self.px.ticker == "NVDA"].set_index("date")
        self.assertAlmostEqual(n.loc["2024-06-07", "close_raw"] / n.loc["2024-06-07", "close"], 10.0, places=6)
        self.assertAlmostEqual(n.loc["2024-06-10", "close_raw"] / n.loc["2024-06-10", "close"], 1.0, places=6)
        self.assertGreater(n.loc["2024-06-07", "close_raw"], 1000)

    def test_asof_vs_chain(self):
        # Cboe 链（09-28 盘前抓取）的 underlying_price 是盘前现价；与 09-25 收盘比对用同一日志的 close 字段，
        # 其余链（09-26/27 抓取）直接比 underlying_price，容差 0.5%
        p = self.px[self.px.date == C.ASOF].set_index("ticker")
        cb = bp._cboe_fields()
        for r in self.pos.itertuples():
            if r.ticker in cb:
                self.assertAlmostEqual(p.loc[r.ticker, "close_raw"], cb[r.ticker]["close"], delta=0.01, msg=r.ticker)
            else:
                self.assertLess(abs(p.loc[r.ticker, "close_raw"] / r.S_asof - 1), 0.005, r.ticker)

    def test_positions_arith(self):
        for r in self.pos.itertuples():
            self.assertAlmostEqual(r.value_asof_usd, r.shares_13f * r.S_asof, delta=0.01)
            self.assertAlmostEqual(r.bp_13f_total, r.value_asof_usd / C.FUND_13F_TOTAL * 1e4, delta=1e-3)
            self.assertEqual(r.contracts_20pct, int(r.shares_13f * 0.2 // 100))
            self.assertEqual(r.contracts_30pct, int(r.shares_13f * 0.3 // 100))
        self.assertEqual(self.pos.set_index("ticker").loc["MXL", "tier_prelim"], "none")
        self.assertEqual(self.pos.set_index("ticker").loc["INTC", "shares_13f"], 1360958)

    def test_common_loaders(self):
        for fn in [C._prices_long, C.load_meta, C.sessions, C.early_closes, C.load_positions]:
            fn.cache_clear()
        w = C.load_prices("close", ["NBIS", "WDC"])
        self.assertTrue(w.loc[w.index < pd.Timestamp("2024-10-21"), "NBIS"].isna().all())
        self.assertEqual(w["NBIS"].first_valid_index(), pd.Timestamp("2024-10-21"))
        self.assertEqual(C.first_valid("NBIS"), pd.Timestamp("2024-10-21"))
        self.assertEqual(C.next_session("2026-09-26"), pd.Timestamp("2026-09-28"))
        self.assertEqual(C.sessions_between("2026-09-25", "2026-10-02"), 5)
        self.assertEqual(C.sessions_between("2026-11-20", "2026-11-27"), 4)     # 感恩节休市
        self.assertIn(pd.Timestamp("2026-11-27"), C.early_closes())
        self.assertEqual(len(C.load_positions()), 14)
        for t in ["CBRS", "TEM", "CRWV"]:
            self.assertEqual(C.first_valid(t), self.px.loc[self.px.ticker == t, "date"].min())


if __name__ == "__main__":
    unittest.main()
