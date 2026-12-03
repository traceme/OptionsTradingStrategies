"""cc14 事件数据（财报日、股息、股息政策、事件日历、指数成分）的测试。
运行（项目根目录）：/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc14/data/tests -p "test_events.py"
前半部分是纯函数测试；后半部分检查 build_events.py 生成的文件（文件不存在时跳过）。
"""
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from src.cc14.data import build_events as be  # noqa: E402
from src.cc14.model import common as C  # noqa: E402

CC = ROOT / "data" / "cc14"
OUTS = ["earnings_dates.csv", "dividends.csv", "dividend_policy.csv", "event_calendar.csv", "index_membership.csv"]
HAVE = all((CC / f).exists() for f in OUTS)


class TestPure(unittest.TestCase):
    def test_third_friday(self):
        self.assertEqual(be.third_friday(2026, 10), pd.Timestamp("2026-10-16"))
        self.assertEqual(be.third_friday(2026, 12), pd.Timestamp("2026-12-18"))
        self.assertEqual(be.third_friday(2027, 1), pd.Timestamp("2027-01-15"))

    def test_estimate_methods_regular(self):
        # 规则季度：每年同一星期几公布，A 与 B 都应命中
        h = pd.DatetimeIndex(["2025-01-28", "2025-04-29", "2025-07-29", "2025-10-28", "2026-01-27", "2026-04-28", "2026-07-28"])
        m = be.estimate_methods(h)
        self.assertEqual(m["A"], pd.Timestamp("2026-10-27"))
        self.assertEqual(m["B"], pd.Timestamp("2026-10-27"))

    def test_estimate_methods_short_history(self):
        h = pd.DatetimeIndex(["2026-06-23", "2026-08-12"])
        m = be.estimate_methods(h)
        self.assertEqual(m["A"], pd.Timestamp("2026-08-12") + pd.Timedelta(days=91))

    def test_reaction_covered(self):
        # 冻结日为周一 AMC，8-K 周二盘前申报：反应日周二在 {周一, 周二} 内
        self.assertTrue(be.reaction_covered(pd.Timestamp("2025-02-03"), pd.Timestamp("2025-02-04"), "BMO"))
        # 冻结日比实际 AMC 公布早两个交易日：反应日不在窗内
        self.assertFalse(be.reaction_covered(pd.Timestamp("2025-02-03"), pd.Timestamp("2025-02-05"), "AMC"))


@unittest.skipUnless(HAVE, "事件文件未生成")
class TestEarnings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = pd.read_csv(CC / "earnings_dates.csv", parse_dates=["date"])

    def test_columns(self):
        self.assertEqual(list(self.e.columns), ["ticker", "date", "timing", "source", "confirmed", "status"])

    def test_values(self):
        self.assertTrue(set(self.e.timing) <= {"BMO", "AMC", "UNK"})
        self.assertTrue(set(self.e.status) <= {"reported", "scheduled", "estimated"})
        self.assertFalse(self.e.duplicated(["ticker", "date"]).any())
        self.assertFalse(self.e.source.isna().any())

    def test_all_pool_one_next(self):
        self.assertEqual(set(self.e.ticker), set(C.POOL))
        fut = self.e[self.e.status != "reported"]
        self.assertEqual(sorted(fut.ticker), sorted(C.POOL))          # 每只恰好一行下一次
        self.assertTrue((fut.date > be.TODAY).all())
        self.assertTrue((self.e[self.e.status == "reported"].date <= be.TODAY).all())

    def test_start_and_first_valid(self):
        self.assertTrue((self.e.date >= be.START).all())
        for t in C.POOL:
            d = self.e[self.e.ticker == t].date
            self.assertTrue((d >= C.first_valid(t) - pd.Timedelta(days=5)).all(), t)

    def test_confirmed_only_with_archive(self):
        fut = self.e[self.e.status != "reported"]
        conf = fut[fut.confirmed.astype(str).str.lower() == "true"]
        self.assertTrue((conf.status == "scheduled").all())
        for _, r in conf.iterrows():
            self.assertIn("data/cc14/raw/events/web/", r.source, r.ticker)
        self.assertIn("MU", set(conf.ticker))
        nv = fut[fut.ticker == "NVDA"].iloc[0]
        self.assertEqual(nv.status, "estimated")                     # NVDA 11-17 无公告存档

    def test_quarterly_density(self):
        # 2019–2025 每个完整年份（上市后）应有 3–5 次
        for t in C.POOL:
            d = self.e[(self.e.ticker == t) & (self.e.status == "reported")].date
            for y in range(2019, 2026):
                if pd.Timestamp(f"{y}-01-01") >= max(C.first_valid(t), be.START):
                    n = int((d.dt.year == y).sum())
                    self.assertTrue(3 <= n <= 5, f"{t} {y}: {n}")

    def test_common_loaders(self):
        C.load_earnings.cache_clear()
        e = C.load_earnings()
        self.assertEqual(e.confirmed.dtype, bool)
        for t in C.TICKERS14:
            w = C.event_windows(t)
            self.assertGreater(len(w), 0, t)
            self.assertTrue(((w.d1 > w.d) & (w.d > w.d_prev)).all(), t)
            x = C.excluded_days(t)
            self.assertTrue(set(w.d) <= set(x) and set(w.d1) <= set(x), t)
        self.assertIn(pd.Timestamp("2025-02-24"), C.excluded_days("WDC"))
        mu = C.event_windows("MU")
        nxt = mu[mu.status != "reported"].iloc[0]
        self.assertEqual((nxt.d, nxt.d1), (pd.Timestamp("2026-09-30"), pd.Timestamp("2026-10-01")))

    def test_hbm_rows_equal_press_release_dateline(self):
        # HBM 每个已公布行都等于存档 6-K 业绩新闻稿的电头日期，时段由电话会日期定（次日 → AMC，同日 → BMO）
        rel = be.hbm_releases()
        rel = rel[(rel.date >= be.START) & (rel.date <= be.TODAY)].set_index("date")
        h = self.e[(self.e.ticker == "HBM") & (self.e.status == "reported")]
        self.assertGreaterEqual(len(rel), 35)
        self.assertEqual(sorted(h.date), sorted(rel.index))
        for _, r in h.iterrows():
            x = rel.loc[r.date]
            exp = "BMO" if x.call == r.date else ("AMC" if x.call > r.date else "UNK")
            self.assertEqual(r.timing, exp, r.date)
            self.assertIn(x.dateline, r.source)
        # 核查发现的四处 yfinance 早 / 晚一天
        got = h.set_index("date").timing
        for d in ["2020-05-14", "2020-11-03", "2021-02-18", "2023-11-08"]:
            self.assertEqual(got.get(pd.Timestamp(d)), "AMC", d)
        for d in ["2020-05-13", "2020-11-02", "2021-02-17", "2023-11-09"]:
            self.assertNotIn(pd.Timestamp(d), set(h.date), d)


@unittest.skipUnless(HAVE, "事件文件未生成")
class TestDividends(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = pd.read_csv(CC / "dividends.csv", parse_dates=["ex_date", "pay_date"])
        cls.p = pd.read_csv(CC / "dividend_policy.csv")

    def test_columns(self):
        self.assertEqual(list(self.d.columns), ["ticker", "ex_date", "pay_date", "amount", "currency", "status", "source"])
        self.assertTrue(set(self.d.status) <= {"paid", "declared", "estimated"})
        self.assertTrue((self.d.amount > 0).all())
        self.assertTrue((self.d.currency == "USD").all())
        self.assertFalse(self.d.duplicated(["ticker", "ex_date"]).any())

    def test_payers_have_next(self):
        for t in be.PAYERS:
            fut = self.d[(self.d.ticker == t) & (self.d.ex_date > be.TODAY)]
            self.assertEqual(len(fut), 1, t)
        non = set(C.TICKERS14) - set(be.PAYERS)
        self.assertTrue(self.d[self.d.ticker.isin(non) & (self.d.ex_date > be.TODAY)].empty)

    def test_hbm_correction(self):
        h = self.d[(self.d.ticker == "HBM") & (self.d.ex_date >= "2026-09-01") & (self.d.ex_date <= "2026-09-30")]
        self.assertEqual(list(h.ex_date), [pd.Timestamp("2026-09-08")])
        self.assertEqual(h.pay_date.iloc[0], pd.Timestamp("2026-09-25"))

    def test_archived_declarations_become_declared(self):
        # 存档里构建日及以前申报、除息日在构建日之后的宣告，必须是 declared（带支付日与原文），不能是 estimated
        decl = pd.DataFrame(be.sec_declarations())
        self.assertFalse(decl.empty)
        self.assertTrue((decl.filed.isna() | (decl.filed <= be.TODAY)).all())
        fut = decl[decl.record > be.TODAY]
        self.assertIn("MRVL", set(fut.ticker))
        for _, x in fut.iterrows():
            ex = x.record if x.record in set(be.SESS) else be.prev_session(x.record)
            r = self.d[(self.d.ticker == x.ticker) & (self.d.ex_date == ex)]
            self.assertEqual(len(r), 1, (x.ticker, ex))
            self.assertEqual(r.status.iloc[0], "declared", x.ticker)
            self.assertEqual(r.pay_date.iloc[0], x.pay, x.ticker)
            self.assertAlmostEqual(float(r.amount.iloc[0]), x.amount_decl if x.ccy == "USD" else r.amount.iloc[0])
        m = self.d[(self.d.ticker == "MRVL") & (self.d.ex_date == "2026-10-09")].iloc[0]
        self.assertEqual((m.status, m.pay_date, m.amount), ("declared", pd.Timestamp("2026-10-29"), 0.06))
        self.assertIn("MRVL_801_2026-09-25_000162828026063592", m.source)
        pol = self.p.set_index("ticker")
        self.assertEqual(pol.loc["MRVL", "next_status"], "declared")
        cal = pd.read_csv(CC / "event_calendar.csv", parse_dates=["date"])
        c = cal[(cal.ticker == "MRVL") & (cal.type == "ex_dividend")]
        self.assertEqual(list(c.date), [pd.Timestamp("2026-10-09")])
        self.assertTrue(str(c.confirmed.iloc[0]).lower() == "true")
        # 政策表与股息表的下一次状态一致；报告里的句子由数据生成
        for t in be.PAYERS:
            f = self.d[(self.d.ticker == t) & (self.d.ex_date > be.TODAY)]
            self.assertEqual(pol.loc[t, "next_status"], f.status.iloc[0], t)
        rep = (ROOT / "research" / "cc14" / "data" / "DATA_REPORT_events.md").read_text(encoding="utf-8")
        self.assertNotIn("都还没有宣告", rep)
        self.assertIn("MRVL 2026-10-09 declared", rep)

    def test_policy(self):
        self.assertEqual(list(self.p.ticker), C.TICKERS14)
        payers = set(self.p[self.p.pays_dividend.astype(str).str.lower() == "true"].ticker)
        self.assertEqual(payers, set(be.PAYERS))
        self.assertEqual(self.p.set_index("ticker").loc["HBM", "currency"], "CAD")
        self.assertEqual(self.p.set_index("ticker").loc["INTC", "frequency"], "suspended")
        self.assertFalse(self.p.source.str.contains("未匹配").any())

    def test_common_loader(self):
        C.load_dividends.cache_clear()
        x = C.dividends_between("MU", C.ASOF, pd.Timestamp("2026-12-31"))
        self.assertEqual(len(x), 1)


@unittest.skipUnless(HAVE, "事件文件未生成")
class TestCalendarAndIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = pd.read_csv(CC / "event_calendar.csv", parse_dates=["date"])
        cls.m = pd.read_csv(CC / "index_membership.csv")

    def test_calendar(self):
        self.assertEqual(list(self.c.columns), ["date", "ticker", "type", "confirmed", "source", "note"])
        self.assertTrue(((self.c.date >= be.CAL_START) & (self.c.date <= be.CAL_END)).all())
        by = self.c.groupby("type").size()
        self.assertEqual(by["fomc"], 3)
        self.assertEqual(by["monthly_opex"], 4)
        self.assertEqual(sorted(self.c[self.c.type == "market_holiday"].date.dt.strftime("%Y-%m-%d")),
                         ["2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18"])
        self.assertEqual(sorted(self.c[self.c.type == "early_close"].date.dt.strftime("%Y-%m-%d")), ["2026-11-27", "2026-12-24"])
        self.assertEqual(int((self.c.type == "lockup_release").sum()), 4)
        e = self.c[self.c.type == "earnings"]
        self.assertEqual(set(e.ticker), set(C.TICKERS14))
        for t in ["ndx_reconstitution_announce", "ndx_reconstitution_effective", "sp500_rebalance_announce", "sp500_rebalance_effective"]:
            self.assertIn(t, set(self.c.type))

    def test_membership(self):
        self.assertEqual(len(self.m), 14 * 4)
        sp = self.m[self.m["index"].str.startswith("S&P")]
        mem = sp[sp.member.astype(str).str.lower() == "true"]
        self.assertFalse(mem.ticker.duplicated().any())                 # 同一时间只属于一个 S&P 规模指数
        self.assertTrue(self.m.check_date.notna().all() and self.m.source.notna().all())


class TestNoEmailLeak(unittest.TestCase):
    def test_contact_email_not_written(self):
        p = ROOT / "config" / "sec_contact.local"
        if not p.exists():
            self.skipTest("无 config/sec_contact.local")
        email = p.read_text(encoding="utf-8").strip().encode()
        files = [CC / f for f in OUTS if (CC / f).exists()] + [ROOT / "research" / "cc14" / "data" / "DATA_REPORT_events.md"]
        files += [f for f in (CC / "raw" / "events").rglob("*") if f.is_file() and f.suffix in (".json", ".csv", ".txt", ".md")]
        for f in files:
            if f.exists():
                self.assertNotIn(email, f.read_bytes(), str(f.relative_to(ROOT)))


if __name__ == "__main__":
    unittest.main()
