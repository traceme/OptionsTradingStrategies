"""cc14-sell §1 数据刷新的测试（unittest，可直接作为脚本运行；不联网，只读 build 的输出与存档）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_refresh.py
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from cc14.model import common as C  # noqa: E402
from cc14.sell import data as SD  # noqa: E402
from cc14.sell import refresh as RF  # noqa: E402

BASE, OUT = RF.BASE, RF.OUT
P, A = SD.dk(SD.PREV_ASOF), SD.dk(SD.ASOF)       # 列名与文件名后缀（上一期、本期），如 1002、1009
EVENTS = OUT / f"events_since_{P}.csv"
# 2026-10-02 那一期的一次性事件（MU 09-30 财报与 8-K、CBRS 09-30 解禁、WDC/MXL 10-02 涨跌原因、MRVL 10-06 投资者日等）只在该期核对
WEEK_1002 = RF.ASOF == pd.Timestamp("2026-10-02")
ONLY_1002 = unittest.skipUnless(WEEK_1002, "只核对 2026-10-02 那一期的一次性事件")


def placeholder_chain(t: str) -> bool:
    """临时占位链（报价取自上一交易日或盘中，带 quote_asof 列）：underlying_price 不是本期收盘。"""
    return "quote_asof" in pd.read_parquet(RF.CHAIN_DIR / f"{t}.parquet").columns


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


class TestPrices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.px = pd.read_csv(BASE / "prices_daily.csv", parse_dates=["date"])
        cls.old = pd.read_csv(RF.ORIG / "prices_daily.csv", parse_dates=["date"])

    def test_schema_same_as_cc14(self):
        self.assertEqual(list(self.px.columns), list(self.old.columns))

    def test_all_tickers_end_at_asof(self):
        self.assertEqual(set(self.px.ticker), set(RF.OUT_TICKERS))
        last = self.px.groupby("ticker").date.max()
        self.assertTrue((last == RF.ASOF).all(), last[last != RF.ASOF])

    def test_close_raw_equals_chain_underlying(self):
        last = self.px[self.px.date == RF.ASOF].set_index("ticker").close_raw
        for t in RF.TARGETS:
            u = pd.read_parquet(RF.CHAIN_DIR / f"{t}.parquet", columns=["underlying_price"]).underlying_price.unique()
            self.assertEqual(len(u), 1, t)
            if not placeholder_chain(t):
                self.assertLessEqual(abs(u[0] - last[t]), RF.CHAIN_S_TOL, t)

    def test_overlap_close_raw_unchanged_except_listed(self):
        """重叠部分的 close_raw 与原文件一致；不一致的必须列在 price_overlap_diffs.csv。"""
        m = self.old.merge(self.px, on=["date", "ticker"], suffixes=("_o", "_n"))
        bad = m[(m.close_raw_o - m.close_raw_n).abs() > 1.5e-6]
        d = pd.read_csv(OUT / "price_overlap_diffs.csv")
        listed = set(zip(d[d.field == "close_raw"].ticker, d[d.field == "close_raw"].date))
        for r in bad.itertuples():
            self.assertIn((r.ticker, str(r.date.date())), listed)

    def test_no_missing_rows_vs_old(self):
        man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["checks"]["overlap"]["n_only_old"], 0)

    def test_rate_file(self):
        r = pd.read_csv(BASE / "dtb3_daily.csv", parse_dates=["date"])
        self.assertEqual(r.date.max(), RF.ASOF)
        self.assertEqual(list(r.columns), ["date", "rate_pct", "source"])


class TestEventsFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = pd.read_csv(BASE / "earnings_dates.csv", parse_dates=["date"])
        cls.e_old = pd.read_csv(RF.ORIG / "earnings_dates.csv", parse_dates=["date"])
        cls.d = pd.read_csv(BASE / "dividends.csv", parse_dates=["ex_date", "pay_date"])

    def test_earnings_schema(self):
        self.assertEqual(list(self.e.columns), list(self.e_old.columns))
        self.assertTrue(self.e.timing.isin(["BMO", "AMC", "UNK"]).all())
        self.assertTrue(self.e.status.isin(["reported", "scheduled", "estimated"]).all())

    def test_mu_reported(self):
        r = self.e[(self.e.ticker == "MU") & (self.e.date == RF.MU_REPORT_DATE)]
        self.assertEqual(len(r), 1)
        self.assertEqual(r.status.iloc[0], "reported")
        self.assertEqual(r.timing.iloc[0], "AMC")
        self.assertIn("8-K", r.source.iloc[0])

    def test_every_name_has_next_earnings(self):
        for t in RF.TARGETS:
            self.assertTrue(((self.e.ticker == t) & (self.e.date > RF.ASOF)).any(), t)

    def test_confirmed_only_from_archived_announcement(self):
        """未来日期的已确认行，来源里引用的存档文件必须存在，且原文含该日期。"""
        fut = self.e[self.e.ticker.isin(RF.TARGETS) & (self.e.date > RF.ASOF) & self.e.confirmed.astype(str).str.lower().eq("true")]
        self.assertGreater(len(fut), 0)
        for r in fut.itertuples():
            if r.ticker == "TSM":           # TSMC 用公司 IR 财务日历（不是通讯社新闻稿）
                cal = RF.tsm_calendar()
                self.assertIn(cal["archive"], r.source)
                self.assertTrue((ROOT / cal["archive"]).exists())
                self.assertIn(cal["quote"], RF.html_text((ROOT / cal["archive"]).read_bytes()))
                self.assertEqual((cal["date"], cal["timing"]), (r.date, r.timing))
                continue
            m = re.search(r"存档 (data/cc14/refresh/\S+?\.html)", r.source)
            self.assertIsNotNone(m, r.ticker)
            p = ROOT / m.group(1)
            self.assertTrue(p.exists(), p)
            res = RF.parse_announcement(RF.html_text(p.read_bytes()))
            if not res["ok"] and RF.WEEKLY:   # 周度刷新：公司 IR 正文与电头写法不同的转载按发布日宽松解析（与 refresh 相同）
                pub = re.search(r"发布 (\d{4}-\d{2}-\d{2})", r.source)
                self.assertIsNotNone(pub, r.ticker)
                res = RF.parse_announcement_lenient(RF.html_text(p.read_bytes()), pd.Timestamp(pub.group(1)))
            self.assertTrue(res["ok"], (r.ticker, res.get("why")))
            self.assertEqual(res["date"], str(r.date.date()))
            self.assertEqual(res["timing"], r.timing)

    def test_peers_unchanged(self):
        a = self.e[~self.e.ticker.isin(RF.TARGETS)].reset_index(drop=True)
        b = self.e_old[~self.e_old.ticker.isin(RF.TARGETS)].reset_index(drop=True)
        pd.testing.assert_frame_equal(a[["ticker", "date", "timing", "status"]], b[["ticker", "date", "timing", "status"]])

    def test_tsm_calendar_bmo(self):
        """IR 财务日历里 ASOF 之后的第一场法说会：台北时间换成美东，早于 09:30 记 BMO（2026-10-15 14:00 台北 = 02:00 美东）。"""
        cal = RF.tsm_calendar()
        if cal is None:
            self.skipTest("存档的 TSM 财务日历里没有 ASOF 之后的法说会")
        self.assertGreater(cal["date"], RF.ASOF)
        et = pd.Timestamp(cal["et"])
        want = "BMO" if et.strftime("%H:%M") < RF.SESSION_OPEN else ("AMC" if et.strftime("%H:%M") >= "16:00" else "UNK")
        self.assertEqual(cal["timing"], want)
        self.assertEqual(et.tz_localize(None).normalize(), cal["date"])
        if cal["date"] == pd.Timestamp("2026-10-15"):
            self.assertEqual(cal["timing"], "BMO")
            self.assertTrue(cal["et"].startswith("2026-10-15 02:00"))

    def test_added_next_dividends(self):
        """TSM 下一次除息取董事会 6-K 的普通股除息日（前一季核对 ADR 除息日相同）；NVDA、GOOGL 按 cc14 规则估计；CRWV 不派息。"""
        bd = RF.tsm_board_dividends()
        fut = [x for x in bd if x["ex"] > RF.ASOF]
        self.assertTrue(fut)
        r = self.d[(self.d.ticker == "TSM") & (self.d.ex_date > RF.ASOF)]
        self.assertEqual(len(r), 1)
        self.assertEqual((r.ex_date.iloc[0], r.status.iloc[0]), (fut[0]["ex"], "declared"))
        prior = [x for x in bd if x["ex"] <= RF.ASOF]
        self.assertTrue(any((self.d[(self.d.ticker == "TSM")].ex_date == x["ex"]).any() for x in prior))
        for t in ["NVDA", "GOOGL"]:
            r = self.d[(self.d.ticker == t) & (self.d.ex_date > RF.ASOF)]
            self.assertEqual(len(r), 1, t)
            self.assertEqual(r.status.iloc[0], "estimated", t)
        self.assertFalse(((self.d.ticker == "CRWV") & (self.d.ex_date > RF.ASOF)).any())
        # NVDA 的财报→除息滞后极差 ≤ 7 天：按下一次财报 + 滞后中位数
        nv = self.d[(self.d.ticker == "NVDA") & (self.d.ex_date > RF.ASOF)].iloc[0]
        self.assertIn("下一次财报", nv.source)

    def test_past_rows_of_14_unchanged(self):
        """PREV_ASOF 及以前的行与上一期一致（上一期为 09-25 时是 cc14 原文件；周度刷新时是上一期刷新目录）。"""
        prev = pd.read_csv(RF.PREV_BASE / "earnings_dates.csv", parse_dates=["date"])
        a = self.e[self.e.ticker.isin(RF.TARGETS) & (self.e.date <= RF.PREV_ASOF)].reset_index(drop=True)
        b = prev[prev.ticker.isin(RF.TARGETS) & (prev.date <= RF.PREV_ASOF)].reset_index(drop=True)
        pd.testing.assert_frame_equal(a, b)

    @ONLY_1002
    def test_mu_dividend_declared(self):
        r = self.d[(self.d.ticker == "MU") & (self.d.ex_date > RF.PREV_ASOF)]
        self.assertEqual(len(r), 1)
        self.assertEqual(r.status.iloc[0], "declared")
        mu = RF.mu_8k()
        self.assertEqual(str(r.ex_date.iloc[0].date()), mu["div_record"])
        self.assertAlmostEqual(float(r.amount.iloc[0]), mu["div_amount"])

    def test_dividend_schema(self):
        old = pd.read_csv(RF.ORIG / "dividends.csv")
        self.assertEqual(list(self.d.columns), list(old.columns))
        self.assertTrue(self.d.status.isin(["paid", "declared", "estimated"]).all())


class TestPositions(unittest.TestCase):
    def test_positions(self):
        p = pd.read_csv(BASE / "positions.csv")
        o = pd.read_csv(RF.ORIG / "positions.csv")
        self.assertEqual(list(p.columns), list(o.columns))
        self.assertEqual(list(p.ticker), RF.TARGETS)
        self.assertTrue((p.shares_13f.values[: len(o)] == o.shares_13f.values).all())
        f13 = pd.read_csv(RF.F13)
        for t in RF.ADDED:          # 四只直接取 13F 原表
            hit = f13[(f13.issuer == RF.ISSUER_ADDED[t]) & (f13.type == "SH") & f13.putcall.isna()]
            r = p[p.ticker == t].iloc[0]
            self.assertEqual((int(r.shares_13f), float(r.value_13f_usd)), (int(hit.shares.iloc[0]), float(hit.value.iloc[0])), t)
        px = pd.read_csv(BASE / "prices_daily.csv", parse_dates=["date"])
        last = px[px.date == RF.ASOF].set_index("ticker").close_raw
        for r in p.itertuples():
            self.assertAlmostEqual(r.S_asof, last[r.ticker], places=5)
            self.assertAlmostEqual(r.value_asof_usd, round(r.shares_13f * r.S_asof, 2), places=1)
            self.assertEqual(r.contracts_20pct, r.shares_13f * 20 // 10000)
            self.assertEqual(r.contracts_30pct, r.shares_13f * 30 // 10000)


class TestUseRefresh(unittest.TestCase):
    def test_context_switch_and_restore(self):
        before_cc = C.CC
        self.assertEqual(C.load_prices("close_raw", ["MU"]).index.max(), C.ASOF)
        old_asof = C.ASOF
        with SD.use_refresh():
            self.assertEqual(C.CC, SD.REFRESH)
            self.assertEqual(C.ASOF, SD.ASOF)
            self.assertEqual(C.load_prices("close_raw", ["MU"]).index.max(), SD.ASOF)
            self.assertEqual(C.CHAIN_PATHS["MU"], SD.CHAIN_PATHS["MU"])
            self.assertEqual(C.CHAIN_PATHS["TSM"], SD.CHAIN_PATHS["TSM"])
            self.assertAlmostEqual(C.rate(SD.ASOF), SD.rate(SD.ASOF))
            nx = C.event_windows("MU")
            self.assertTrue((nx.status == "reported").loc[nx.announce == RF.MU_REPORT_DATE].all())
        self.assertEqual(C.CC, before_cc)
        self.assertEqual(C.ASOF, old_asof)
        self.assertEqual(C.load_prices("close_raw", ["MU"]).index.max(), old_asof)

    def test_use_prev(self):
        """上一期为 09-25：common 仍读原文件，只补 ADDED4 的链；周度刷新：指到上一期的刷新目录与链。退出时恢复。"""
        before, cc, asof = dict(C.CHAIN_PATHS), C.CC, C.ASOF
        self.assertNotIn("TSM", before)
        with SD.use_prev():
            self.assertEqual(C.CC, SD.PREV_REFRESH if SD.PREV_REFRESH is not None else cc)
            self.assertEqual(C.CHAIN_PATHS, SD.PREV_CHAIN_PATHS)
            self.assertEqual(C.CHAIN_PATHS["TSM"], SD.PREV_CHAIN_PATHS["TSM"])
            if SD.PREV_REFRESH is None:
                self.assertEqual(C.CHAIN_PATHS["MU"], before["MU"])
            self.assertEqual(C.ASOF, SD.PREV_ASOF)
            self.assertEqual(C.load_prices("close_raw", ["MU"]).index.max(), SD.PREV_ASOF)
        self.assertEqual(C.CHAIN_PATHS, before)
        self.assertEqual((C.CC, C.ASOF), (cc, asof))

    def test_restore_on_exception(self):
        before = C.CC
        with self.assertRaises(RuntimeError):
            with SD.use_refresh():
                raise RuntimeError("x")
        self.assertEqual(C.CC, before)

    def test_direct_loaders(self):
        self.assertEqual(SD.load_prices("close_raw", ["INTC"]).index.max(), SD.ASOF)
        self.assertIsNotNone(SD.next_earnings("MXL"))
        self.assertLessEqual(abs(SD.load_chain("MU").underlying_price.iloc[0] - SD.close_raw("MU")), RF.CHAIN_S_TOL)


class TestParsers(unittest.TestCase):
    def test_parse_announcement_bmo(self):
        t = ("BILLERICA, Mass., October 01, 2026 --( BUSINESS WIRE )--Acme, Inc. (NASDAQ: ACME), will release its financial "
             "results for the third quarter of 2026, before the opening of the market on Thursday, October 29, 2026. A call follows.")
        r = RF.parse_announcement(t)
        self.assertTrue(r["ok"])
        self.assertEqual((r["date"], r["timing"], r["dateline"]), ("2026-10-29", "BMO", "2026-10-01"))

    def test_parse_announcement_amc_abbrev(self):
        t = ("CARLSBAD, Calif., October 01, 2026 --( BUSINESS WIRE )--Acme announced today that it will release its financial "
             "results for the third quarter 2026 after the close of market on Thursday, Oct. 22, 2026.")
        r = RF.parse_announcement(t)
        self.assertEqual((r["date"], r["timing"]), ("2026-10-22", "AMC"))

    def test_parse_announcement_rejects_no_dateline(self):
        self.assertFalse(RF.parse_announcement("Acme will report results on October 29, 2026.")["ok"])

    def test_conduct_call_confirms_date_not_earnings_clock(self):
        text = ('SANTA CLARA, Calif., Nov. 6, 2026 /PRNewswire/ -- Marvell today announced it will conduct '
                'a conference call following the release of its third quarter financial results on Tuesday, '
                'December 1, 2026, at 1:30 p.m. Pacific Time. Replay available until December 8, 2026.')
        found = RF.parse_announcement_lenient(text, pd.Timestamp('2026-11-06'))
        self.assertTrue(found['ok'])
        self.assertEqual(found['date'], '2026-12-01')
        self.assertEqual(found['timing'], 'UNK')
        self.assertIn('December 1, 2026', found['quote'])

    def test_public_email_redaction_preserves_dates(self):
        raw = 'Contact: research@example.org. Results on November 12, 2026.'
        cleaned = RF.redact_public_contacts(raw)
        self.assertNotRegex(cleaned, EMAIL_RE)
        self.assertIn('November 12, 2026', cleaned)
        self.assertIn('research@example.org', raw)

    def test_announce_title_regex(self):
        self.assertTrue(RF.ANNOUNCE_RE.search("Entegris to Report Results for Third Quarter of 2026 on Thursday, October 29, 2026"))
        self.assertTrue(RF.ANNOUNCE_RE.search("AXT, Inc. Schedules Third Quarter 2026 Earnings Release for October 29, 2026"))
        self.assertFalse(RF.ANNOUNCE_RE.search("FormFactor Announces Participation in 18th Annual CEO Investor Summit 2026"))
        self.assertTrue(RF.ANNOUNCE_RE.search("Lumentum Announces Reporting Date for Fourth Quarter and Fiscal Year 2026 Results"))


class TestOutputs(unittest.TestCase):
    def test_chain_qc_all_match(self):
        q = pd.read_csv(OUT / "chain_qc.csv")
        self.assertEqual(list(q.ticker), RF.TARGETS)
        for r in q.itertuples():          # 临时占位链不要求一致（本期正式链补抓后整条流水线重跑）
            if not placeholder_chain(r.ticker):
                self.assertTrue(r.S_match, r.ticker)

    def test_iv30_prev_reproduces_ref(self):
        """上一期 IV30 用本代码复算，须等于参照值（上一期为 09-25 时是 sigma_current.csv 的十四只；周度刷新时是上一期发布的十八只）。"""
        v = pd.read_csv(OUT / "iv30_compare.csv")
        self.assertEqual(list(v.ticker), RF.TARGETS)
        has = v.check_ref_iv30_raw.notna()
        self.assertTrue((v[has].check_prev_matches_ref.astype(str) == "True").all())
        self.assertTrue(v[~has].check_prev_matches_ref.isna().all())
        if RF.WEEKLY:
            reference = pd.read_csv(RF.PREV_ARCH / 'data/iv30_compare.csv').set_index('ticker')
            self.assertEqual(set(v[has].ticker), set(reference.index[reference[f'iv30_raw_{P}'].notna()]))
            for t in v[~has].ticker:
                previous = pd.read_parquet(RF.CHAIN_DIR_PREV / f'{t}.parquet')
                self.assertIn('quote_asof', previous.columns, t)
                self.assertFalse(previous.quote_current.fillna(False).any(), t)
                row = v.set_index('ticker').loc[t]
                self.assertTrue(pd.isna(row[f'iv30_raw_{P}']), t)
                self.assertEqual(row[f'iv_case_{P}'], 'missing_current_quote')
        else:
            self.assertEqual(set(v[has].ticker), set(C.TICKERS14))
        self.assertTrue(np.isfinite(v.loc[has, f"iv30_raw_{P}"]).all())
        for t in RF.TARGETS:
            chain = pd.read_parquet(RF.CHAIN_DIR / f"{t}.parquet")
            current = chain.get("quote_current", pd.Series(True, index=chain.index)).fillna(False).astype(bool)
            value = v.set_index("ticker").loc[t, f"iv30_raw_{A}"]
            if not current.any():
                self.assertTrue(pd.isna(value), t)  # 没有本期报价，绝不能借用旧链填 IV
                fields = [k for k in ("bid", "ask", "last", "implied_volatility", "delta", "gamma", "vega", "theta") if k in chain]
                self.assertTrue(chain[fields].isna().all().all(), t)
                self.assertTrue((chain.quote_status != "").all(), t)
            else:
                self.assertTrue(np.isfinite(value), t)
        for t in (RF.TARGETS if RF.WEEKLY else RF.ADDED):
            self.assertEqual(v.set_index("ticker").loc[t, f"chain_{P}"], str(SD.PREV_CHAIN_PATHS[t].relative_to(ROOT)))

    def test_event_quotes_in_archive(self):
        """每条带原文摘录的事件，摘录都能在存档原文里找到，sha256 与存档一致。"""
        ev = pd.read_csv(EVENTS, keep_default_na=False)
        n = 0
        for r in ev.itertuples():
            if not r.quote or not r.archive or not r.sha256 or r.type == "insider_filings":
                continue
            p = ROOT / r.archive
            self.assertTrue(p.exists(), r.archive)
            b = p.read_bytes()
            self.assertEqual(RF.sha256_bytes(b), r.sha256, r.archive)
            q = r.quote.rstrip("…")
            if q.startswith("…"):
                q = q[1:]
            source = EMAIL_RE.sub("[邮箱已脱敏]", RF.html_text(b))
            self.assertIn(q[:150], source, (r.ticker, r.type, r.archive))
            n += 1
        self.assertGreater(n, 5)

    def test_events_in_window(self):
        """单日涨跌事件都落在价格窗口（PREV_ASOF 之后到 ASOF）内。"""
        ev = pd.read_csv(EVENTS, keep_default_na=False)
        mv = ev[ev.type == "price_move_1d"]
        for r in mv.itertuples():
            self.assertTrue(RF.WINDOW[0] <= pd.Timestamp(r.date) <= RF.WINDOW[1], (r.ticker, r.date))

    @ONLY_1002
    def test_required_events_present(self):
        ev = pd.read_csv(EVENTS, keep_default_na=False)
        for t, d in [("WDC", "2026-10-02"), ("MXL", "2026-10-02"), ("CBRS", "2026-10-02")]:
            self.assertTrue(((ev.ticker == t) & (ev.date == d) & (ev.type == "price_move_1d")).any(), (t, d))
        self.assertTrue(((ev.ticker == "CBRS") & ev.type.str.startswith("lockup_release")).sum() >= 3)
        self.assertTrue(((ev.ticker == "MU") & (ev.type == "earnings_jump_J_2d")).any())

    def test_manifest_hashes(self):
        man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        for f, h in man["outputs"].items():
            self.assertEqual(RF.sha256(ROOT / f), h, f)
        for f, h in man["code"].items():
            self.assertEqual(RF.sha256(ROOT / f), h, f)

    def test_no_email_in_outputs(self):
        files = list(OUT.glob("*.csv")) + list(OUT.glob("*.md")) + list(OUT.glob("*.json")) + list(BASE.glob("*.csv"))
        files += [RF.RAW / "sec" / "_manifest.json", RF.WEB_MANIFEST]
        for p in files:
            if p.exists():
                self.assertIsNone(EMAIL_RE.search(p.read_text(encoding="utf-8", errors="replace")), p)

    def test_report_no_double_dash(self):
        txt = (OUT / "REFRESH.md").read_text(encoding="utf-8")
        self.assertNotIn("——", txt)
        self.assertIn("研究用，不下单", txt)


class TestEventWindow(unittest.TestCase):
    """事件窗口按 EDGAR 头文件的受理时间（美东）划分：09-25 收盘后受理、filingDate 仍为 09-25 的申报计入窗口；
    10-02 收盘后受理的不计入、另列。"""

    @classmethod
    def setUpClass(cls):
        cls.sa = pd.read_csv(OUT / "sec_filings_window.csv")
        cls.sa["accepted_et"] = pd.to_datetime(cls.sa.accepted_et, utc=True).dt.tz_convert(RF.NY)

    def test_partition_matches_times(self):
        s = self.sa
        self.assertTrue((s[s.part == "in"].accepted_et > RF.WIN_START_ET).all())
        self.assertTrue((s[s.part == "in"].accepted_et <= RF.WIN_END_ET).all())
        self.assertTrue((s[s.part == "after"].accepted_et > RF.WIN_END_ET).all())
        self.assertTrue((s[s.part == "before"].accepted_et <= RF.WIN_START_ET).all())

    def test_header_time_is_source(self):
        """受理时间与头文件逐份一致；filingDate 为 09-25 而受理在收盘后的申报计入窗口。"""
        for r in self.sa.itertuples():
            m = RF.ACCEPT_RE.search((ROOT / r.header_file).read_bytes())
            self.assertEqual(r.accepted_et.strftime("%Y%m%d%H%M%S"), m.group(1).decode(), r.accessionNumber)
        late = self.sa[(self.sa.filingDate == str(RF.PREV_ASOF.date())) & (self.sa.accepted_et > RF.WIN_START_ET)]
        if WEEK_1002:
            self.assertGreater(len(late), 0)
        self.assertTrue((late.part == "in").all())

    def test_cbrs_insider_totals_from_xml(self):
        ins = RF.cbrs_insider()
        s = self.sa[(self.sa.ticker == "CBRS") & (self.sa.part == "in")]
        self.assertEqual(ins["n_144"], int((s.form == "144").sum()))
        self.assertEqual(ins["n_form4"], int((s.form == "4").sum()))
        self.assertEqual(ins["n_144_parsed"], ins["n_144"])
        tot = sum(RF._f144("CBRS", a)["units"] for a in s[s.form == "144"].accessionNumber)
        self.assertEqual(ins["units_144"], tot)
        a = self.sa[(self.sa.ticker == "CBRS") & (self.sa.part == "after")]
        self.assertEqual(len(ins["after_close"]), len(a))

    def test_news_window_starts_at_close(self):
        self.assertEqual(RF.NEWS_FROM, RF.WIN_START_ET.tz_convert("UTC"))


class TestLockupSchedule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = pd.read_csv(OUT / "cbrs_lockup_schedule.csv", parse_dates=["date"])
        cls.ev = pd.read_csv(EVENTS, keep_default_na=False)

    def test_rows_ordered_and_quoted(self):
        s = self.s.dropna(subset=["date"])
        self.assertTrue(s.date.is_monotonic_increasing)
        txt = RF.html_text(RF.CBRS_424B4.read_bytes())
        for q in self.s.quote:
            self.assertIn(q[:120], txt)

    def test_final_lockup_uses_cover_date_and_actual_earnings(self):
        raw = RF.html_text(RF.CBRS_424B4.read_bytes())
        cover = re.search(r'Prospectus dated\s+([A-Za-z]+ \d{1,2}, \d{4})', raw)
        self.assertIsNotNone(cover)
        final = self.s[self.s.quote.str.startswith('The earlier of')].iloc[0]
        quarter = re.search(r'quarter ending ([A-Za-z]+ \d{1,2}, \d{4})', final.quote)
        earnings = pd.read_csv(BASE / 'earnings_dates.csv', parse_dates=['date'])
        actual = earnings[(earnings.ticker == 'CBRS') & (earnings.status == 'reported') &
                          (earnings.date > pd.Timestamp(quarter.group(1))) & (earnings.date <= RF.ASOF)].date.sort_values()
        if len(actual):
            cal = pd.read_csv(BASE / 'trading_calendar.csv', parse_dates=['date'])
            second = cal[(cal.is_session == 1) & (cal.date > actual.iloc[0])].date.iloc[1]
            expected = min(second, pd.Timestamp(cover.group(1)) + pd.Timedelta(days=180))
            self.assertEqual(final.date, expected)
            self.assertEqual(bool(final.occurred_by_asof), expected <= RF.ASOF)
            self.assertEqual(final.status, '条款已届满' if expected <= RF.ASOF else '未到')
            calendar = pd.read_csv(BASE / 'event_calendar.csv', parse_dates=['date'])
            locks = calendar[(calendar.ticker == 'CBRS') & (calendar.type == 'lockup_release')]
            self.assertEqual(set(locks.date), set(self.s.date.dropna()))
            self.assertTrue(locks[locks.date == expected].confirmed.all())
        else:
            self.assertTrue(pd.isna(final.date))
            self.assertEqual(final.status, '日期待核验')

    def test_0930_not_first_release(self):
        r = self.s[self.s.date == pd.Timestamp("2026-09-30")].iloc[0]
        prior = self.s[(self.s.row < r.row) & self.s.date.notna() & (self.s.shares_m > 0)]
        self.assertGreater(len(prior), 1)
        for d in ["2026-08-19", "2026-09-02", "2026-09-16"]:
            self.assertIn(pd.Timestamp(d), set(prior.date))
        if not WEEK_1002:                 # CBRS 09-30 的涨跌原因行只在 10-02 那一期的事件表里
            return
        m = self.ev[(self.ev.ticker == "CBRS") & (self.ev.date == "2026-09-30") & (self.ev.type == "price_move_1d")].iloc[0]
        self.assertNotIn("第一批", m.summary_zh)
        self.assertIn(f"第 {int(r.row)}/", m.summary_zh)


class TestMuNextEarnings(unittest.TestCase):
    def test_next_date_is_first_future_row(self):
        n = pd.read_csv(OUT / "next_earnings.csv", keep_default_na=False).set_index("ticker")
        e = pd.read_csv(BASE / "earnings_dates.csv")
        for t in RF.TARGETS:
            fut = e[(e.ticker == t) & (e.date > str(RF.ASOF.date()))].sort_values("date")
            self.assertEqual(fut.date.iloc[0], n.loc[t, "next_date"], t)

    @ONLY_1002
    def test_fiscal_quarter_method(self):
        n = pd.read_csv(OUT / "next_earnings.csv", keep_default_na=False).set_index("ticker").loc["MU"]
        mu = RF.mu_8k()
        old = pd.read_csv(RF.ORIG / "earnings_dates.csv", parse_dates=["date"])
        me = RF.mu_next_estimate(old, mu)
        self.assertEqual(n.next_date, str(me["date"].date()))
        self.assertEqual(n.alt_date, str(me["alt"].date()))
        self.assertEqual(n.status, "estimated")
        self.assertEqual(me["q1_end"], pd.Timestamp(mu["fy_end"]) + pd.Timedelta(weeks=13))
        # 53 周财年：季末推算比"去年同季 + 364 天"晚 7 天
        self.assertEqual(me["weeks"], 53)
        self.assertEqual((me["date"] - me["alt"]).days, 7)
        e = pd.read_csv(BASE / "earnings_dates.csv")
        fut = e[(e.ticker == "MU") & (e.date > str(RF.ASOF.date()))].sort_values("date")
        self.assertEqual(fut.date.iloc[0], n.next_date)


class TestAltEarnings(unittest.TestCase):
    """每个估计日：cc14 source 里写了不同的"另一估计法 X 为 …"的，alt_date 必须填上；跨财报结论不同的到期日必须列出。"""
    @classmethod
    def setUpClass(cls):
        cls.n = pd.read_csv(OUT / "next_earnings.csv", keep_default_na=False).set_index("ticker")
        cls.old = pd.read_csv(RF.ORIG / "earnings_dates.csv", parse_dates=["date"])

    def test_alt_date_from_cc14_source(self):
        if RF.WEEKLY:
            prior = pd.read_csv(RF.PREV_ARCH / "data/next_earnings.csv", keep_default_na=False).set_index("ticker")
            old = pd.read_csv(RF.PREV_BASE / "earnings_dates.csv", parse_dates=["date"])
            for t, r in self.n[self.n.status == "estimated"].iterrows():
                future = old[(old.ticker == t) & (old.date > RF.ASOF)].sort_values("date")
                alt = prior.loc[t, "alt_date"]
                valid = bool(len(future) and alt and pd.Timestamp(alt) > RF.ASOF and pd.Timestamp(alt) != future.iloc[0].date)
                self.assertEqual(r.alt_date, alt if valid else "", t)
                if r.alt_date:
                    self.assertGreater(pd.Timestamp(r.alt_date), RF.ASOF, t)
            return
        for t, r in self.n.iterrows():
            if r.status != "estimated" or t == "MU":
                continue
            o = self.old[(self.old.ticker == t) & (self.old.date > RF.PREV_ASOF)].sort_values("date").iloc[0]
            if t in RF.ADDED:          # 同业行：另一估计为 cc14 A 法现场计算
                d_a, _ = RF.method_a(self.old, t)
                self.assertEqual(r.alt_date, str(d_a.date()) if d_a != o.date else "", t)
                continue
            m = re.search(r"另一估计法\s*([AB])\s*为\s*(\d{4}-\d{2}-\d{2})", o.source)
            if m and pd.Timestamp(m.group(2)) != o.date:
                self.assertEqual(r.alt_date, m.group(2), t)
                self.assertIn(f"估计法 {m.group(1)}", r.alt_method, t)
            else:
                self.assertEqual(r.alt_date, "", t)

    @ONLY_1002
    def test_named_names_have_alt(self):
        for t in ["TEM", "WDC", "NBIS", "HBM", "MU"]:
            self.assertNotEqual(self.n.loc[t, "alt_date"], "", t)

    def test_confirmed_have_no_alt(self):
        c = self.n[self.n.status == "scheduled"]
        self.assertTrue((c.alt_date == "").all())

    def test_expiries_between(self):
        """独立重算：到期日 E 在两个日期下"是否跨财报"（d < E，或 d = E 且 BMO）结论不同，就必须在 expiries_between 里。"""
        for t, r in self.n[self.n.alt_date != ""].iterrows():
            ex = pd.read_parquet(RF.CHAIN_DIR / f"{t}.parquet", columns=["expiry"]).expiry
            ex = sorted({pd.Timestamp(x).normalize() for x in ex.unique()})
            cr = lambda e, d: d < e or (d == e and r.timing == "BMO")
            want = [str(e.date()) for e in ex if e > RF.ASOF and cr(e, pd.Timestamp(r.next_date)) != cr(e, pd.Timestamp(r.alt_date))]
            got = [x for x in r.expiries_between.split(";") if x]
            self.assertEqual(got, want, t)
            for e in want:
                self.assertIn(e, (OUT / "REFRESH.md").read_text(encoding="utf-8"), t)
        if not WEEK_1002:
            return
        self.assertEqual(self.n.loc["TEM", "expiries_between"], "2026-10-30")
        self.assertEqual(self.n.loc["WDC", "expiries_between"], "2026-10-30")
        self.assertEqual(self.n.loc["NBIS", "expiries_between"], "2026-11-13")
        self.assertEqual(self.n.loc["MU", "expiries_between"], "2026-12-18")


class TestCompanyReleases(unittest.TestCase):
    """窗口内的公司新闻稿：存档的 IR 列表与新闻索引里的每一条都要进表、进报告；涉及新闻稿的原因行必须逐条列出。"""
    @classmethod
    def setUpClass(cls):
        cls.r = pd.read_csv(OUT / "company_releases.csv", keep_default_na=False)
        cls.r["in_window"] = cls.r.in_window.astype(str) == "True"
        cls.r["company_release"] = cls.r.company_release.astype(str) == "True"
        cls.ev = pd.read_csv(EVENTS, keep_default_na=False)
        cls.rep = (OUT / "REFRESH.md").read_text(encoding="utf-8")
        cls.lo, cls.hi = RF.WIN_START_ET, RF.WIN_END_ET

    def _win(self, t):
        return self.r[(self.r.ticker == t) & self.r.in_window & self.r.company_release]

    def test_feed_dateline_items_listed(self):
        """独立规则：新闻索引里窗口内、正文前 80 字含"<月份> <日>, 2026"且前 160 字含公司名的条目，标题必须在表里。"""
        al = RF.COMPANY_ALIAS
        mon = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}, 2026"
        for t in RF.TARGETS:
            for f in ["yahoo", "nasdaq"]:
                p = RF.WEB_DIR / f"feeds/{f}_{t}.xml"
                if not p.exists():
                    continue
                for it in RF.parse_rss(p.read_bytes(), t, f):
                    if not (self.lo < it["pub_utc"] <= self.hi):
                        continue
                    d = it["description"]
                    dm = re.search(mon, d[:80])
                    # 必须是“城市[, 州], 日期”的电头；“AXT, Inc. announced that on 日期”不是电头。
                    city = bool(dm and re.fullmatch(r"[A-Z][A-Z ., '&-]+,(?:\s*[A-Za-z.' -]+,)?\s*", d[:dm.start()]))
                    if city and re.search(al[t], d[dm.end():dm.end() + 160], re.I):
                        self.assertIn(it["title"], set(self._win(t).title), (t, it["title"]))

    def test_ir_items_listed(self):
        for t in RF.TARGETS:
            got = set(self._win(t).title)
            for it in RF.ir_release_items(t):
                if RF.in_window(it["pub_et"], it["time_known"]):
                    self.assertIn(RF._title_key(it["title"]), {RF._title_key(x) for x in got}, (t, it["title"]))

    @ONLY_1002
    def test_mxl_puma9(self):
        w = self._win("MXL")
        self.assertTrue(((w.date == "2026-09-28") & w.title.str.contains("Puma")).any())
        self.assertTrue((w.earnings_date_announcement.astype(str) == "True").any())
        self.assertTrue((RF.WEB_DIR / "ir" / "ir_MXL_news.xml").exists())

    def test_causes_mention_every_release(self):
        """原因行里提到"新闻稿 N 条"的（10-02 期为 MXL、WDC 10-02），窗口内每条公司新闻稿的标题都要出现，条数要一致。"""
        mv = self.ev[self.ev.type == "price_move_1d"]
        hit = mv[mv.summary_zh.str.contains(r"新闻稿 \d+ 条")]
        if WEEK_1002:
            self.assertTrue({"MXL", "WDC"} <= set(hit[hit.date == "2026-10-02"].ticker))
        for row in hit.itertuples():
            t = row.ticker
            w = self._win(t)
            self.assertIn(f"新闻稿 {len(w)} 条", row.summary_zh, t)
            for title in w.title:
                self.assertIn(title, row.summary_zh, t)
            self.assertNotIn("唯一", row.summary_zh)

    def test_release_events_quoted(self):
        e = self.ev[self.ev.type == "company_release"]
        self.assertEqual(len(e), int((self.r.in_window & self.r.company_release).sum()))
        self.assertTrue((e.quote != "").all() and (e.sha256 != "").all(), e[e.quote == ""].to_string())

    def test_report_lists_every_release(self):
        sec = self.rep.split("### 4.7")[1].split("## 5.")[0]
        for x in self.r[self.r.in_window & self.r.company_release].itertuples():
            self.assertIn(x.title, sec, x.ticker)

    def test_estimated_names_have_no_announcement(self):
        """旧季度公告可已过期；但当前截止前确认的未来财报不能仍 estimated。独立扫描原文日期，防止解析失败蒙混过关。"""
        n = pd.read_csv(OUT / "next_earnings.csv", keep_default_na=False).set_index("ticker")
        announcements = pd.read_csv(OUT / "earnings_announcements.csv", keep_default_na=False)
        for r in announcements.itertuples():
            if not r.archive or pd.Timestamp(r.pub_utc).tz_convert(RF.NY) > RF.WIN_END_ET:
                continue
            text = RF.html_text((ROOT / r.archive).read_bytes())
            # 与生产解析独立：只查含结果公告/财报电话会动作的有年份日期，不取回放期限或侧栏。
            for m in re.finditer(r"\bwill\s+(?:announce|release|report|conduct|hold|host)\b.{0,300}?(?:financial results|earnings|conference call).{0,130}?"
                                 r"((?:January|February|March|April|May|June|July|August|September|October|November|December|Oct\.|Nov\.|Dec\.)\s+\d{1,2},\s+\d{4})", text, re.I):
                day = pd.Timestamp(m.group(1))
                if day > RF.ASOF:
                    self.assertEqual(n.loc[r.ticker, "status"], "scheduled", (r.ticker, m.group(0)))
                    self.assertEqual(n.loc[r.ticker, "next_date"], str(day.date()), r.ticker)
                    break
        # 输出中已成功解析的未来公告也必须一致；过去的公告不再阻止下一季滚动估计。
        for r in announcements.itertuples():
            if str(r.ok) == "True" and str(r.before_asof_close) == "True" and pd.Timestamp(r.date) > RF.ASOF:
                self.assertEqual(n.loc[r.ticker, "status"], "scheduled", r.ticker)
                self.assertEqual(n.loc[r.ticker, "next_date"], r.date, r.ticker)


class TestScheduledEvents(unittest.TestCase):
    """已排定的公司活动（投资者日、投资者会议）：IR 存档里期内的都要进 event_calendar.csv 与 REFRESH §4.8。"""
    @classmethod
    def setUpClass(cls):
        cls.ec = pd.read_csv(BASE / "event_calendar.csv", keep_default_na=False)
        cls.s = pd.read_csv(OUT / "scheduled_company_events.csv", keep_default_na=False)
        cls.rep = (OUT / "REFRESH.md").read_text(encoding="utf-8")

    def test_named_investor_days(self):
        """点名核对的投资者日（MRVL 10-06、ENTG 11-09）：在 ASOF 之后、排程期限之内的，必须在日历里且已确认。"""
        for t, d in [("MRVL", "2026-10-06"), ("ENTG", "2026-11-09")]:
            if not (RF.ASOF < pd.Timestamp(d) <= RF.SCHED_HORIZON):
                continue
            r = self.ec[(self.ec.ticker == t) & (self.ec.date == d) & (self.ec.type == "investor_day")]
            self.assertEqual(len(r), 1, (t, d))
            self.assertEqual(str(r.confirmed.iloc[0]), "True")

    def test_independent_scan_of_ir_archives(self):
        """独立规则：IR 新闻稿存档原文里"<Investor|Analyst> Day on|is|scheduled … <月份 日, 年>"的日期，落在期内的都要在日历里。"""
        mon = r"(January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4}"
        for p in sorted((RF.WEB_DIR / "ir").glob("ir_*_news*")):
            t = p.name.split("_")[1]
            txt = p.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(rf"(?:Investor|Analyst) Day (?:on|is|scheduled for) ({mon})", txt):
                d = pd.Timestamp(m.group(1))
                if RF.ASOF < d <= RF.SCHED_HORIZON:
                    hit = self.ec[(self.ec.ticker == t) & (self.ec.date == str(d.date())) & (self.ec.type == "investor_day")]
                    self.assertEqual(len(hit), 1, (t, m.group(0)))

    def test_in_window_rows_in_calendar_and_report(self):
        w = self.s[self.s.status == "在期内"]
        if WEEK_1002:
            self.assertGreaterEqual(len(w), 2)
        sec = self.rep.split("### 4.8")[1].split("## 5.")[0]
        for r in w.itertuples():
            self.assertEqual(len(self.ec[(self.ec.ticker == r.ticker) & (self.ec.date == r.event_date) & (self.ec.type == r.type)]), 1, r)
            self.assertIn(f"| {r.ticker} | {r.event_date} |", sec)
            self.assertTrue(RF.ASOF < pd.Timestamp(r.event_date) <= RF.SCHED_HORIZON)

    def test_quotes_in_archives(self):
        for r in self.s[self.s.event_date != ""].itertuples():
            p = RF.ROOT / r.archive
            self.assertEqual(RF.sha256(p), r.sha256, r.archive)
            self.assertIn(r.date_text, r.quote, r)
            if r.source_kind == "公司 IR 活动日程":
                quote = json.loads(r.quote)
                if p.suffix == ".json":
                    items = json.loads(p.read_text())["GetEventListResult"]
                    self.assertTrue(any(e.get("Title") == quote["Title"] and e.get("StartDate") == quote["StartDate"] for e in items), r.archive)
                    day = pd.to_datetime(quote["StartDate"], format="%m/%d/%Y %H:%M:%S")
                else:
                    import xml.etree.ElementTree as ET
                    items = ET.fromstring(p.read_bytes()).findall(".//item")
                    self.assertTrue(any(e.findtext("title") == quote["title"] and e.findtext("pubDate") == quote["pubDate"] for e in items), r.archive)
                    day = pd.Timestamp(quote["pubDate"])
                self.assertEqual(str(day.date()), r.event_date, r.archive)
            else:
                txt = EMAIL_RE.sub("[邮箱已脱敏]", RF.html_text(p.read_bytes()))
                self.assertIn(re.sub(r"\s+", " ", r.quote[:80]).strip(), txt, r.archive)

    def test_undated_rows_tried_body(self):
        """无日期条目要有正文、无地址，或有精确 URL 的真实失败记录；拒绝不绕过。"""
        manifest = json.loads(RF.WEB_MANIFEST.read_text())
        for r in self.s[self.s.status == "存档无日期"].itertuples():
            if r.source_kind == '公司 IR 新闻稿正文' or r.link == '':
                continue
            url = RF.release_link(r.archive, r.link, r.release_title)
            name = RF.release_body_name(r.ticker, url)
            attempt = manifest['files'].get(name, {})
            self.assertEqual(attempt.get('url'), url, r)
            self.assertTrue(attempt.get('error') and attempt.get('retrieved_at_utc'), r)
            self.assertFalse((RF.WEB_DIR / name).exists(), r)

    def test_same_title_different_releases_survive_before_body_fetch(self):
        before = RF.scheduled_events(with_bodies=False)
        for row in self.s[self.s.source_kind == '公司 IR 新闻稿列表'].itertuples():
            same = before[(before.ticker == row.ticker) & (before.release_date == row.release_date)
                          & (before.link == row.link)]
            self.assertFalse(same.empty, row)

    def test_expiry_columns(self):
        for r in self.s[self.s.status == "在期内"].itertuples():
            ex = sorted({str(pd.Timestamp(x).date()) for x in pd.read_parquet(RF.CHAIN_DIR / f"{r.ticker}.parquet", columns=["expiry"]).expiry
                         if pd.Timestamp(x) > RF.ASOF})
            self.assertEqual(r.expiries_before, ";".join(x for x in ex if x < r.event_date))
            self.assertEqual(r.first_expiry_on_or_after, next(x for x in ex if x >= r.event_date))

    def test_calendar_merges_same_event_evidence_not_distinct_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pd.DataFrame(columns=['date', 'ticker', 'type', 'confirmed', 'source', 'note']).to_csv(base / 'event_calendar.csv', index=False)
            day = str((RF.ASOF + pd.Timedelta(days=5)).date())
            common = {'ticker': 'MU', 'event_date': day, 'type': 'investor_conference', 'confirmed': True,
                      'status': '在期内', 'release_date': '', 'expiries_before': '', 'first_expiry_on_or_after': ''}
            schedule = pd.DataFrame([
                {**common, 'name': 'TomorrowX Summit', 'source_kind': '公司 IR 活动日程', 'archive': 'calendar.json', 'quote': 'TomorrowX Summit'},
                {**common, 'name': 'Participation in investor events', 'source_kind': '公司 IR 新闻稿正文', 'archive': 'release.htm', 'quote': 'TomorrowX Summit on ' + day},
                {**common, 'name': 'Other Summit', 'source_kind': '公司 IR 活动日程', 'archive': 'other.json', 'quote': 'Other Summit'},
            ])
            with patch.object(RF, 'BASE', base), patch.object(RF, 'PREV_BASE', base), \
                 patch.object(RF.SD, 'reviewed_execution_gates', return_value={}):
                calendar = RF.build_event_calendar(pd.DataFrame(), pd.DataFrame({'ticker': [], 'ex_date': pd.to_datetime([])}), schedule)
            self.assertEqual(len(calendar), 2)
            same = calendar[calendar.note.str.contains('TomorrowX')].iloc[0]
            self.assertIn('calendar.json', same.source)
            self.assertIn('release.htm', same.source)
            self.assertEqual(int(calendar.note.str.contains('Other Summit').sum()), 1)

    def test_future_dates_parser(self):
        f = RF.future_dates
        self.assertEqual([d for d, _ in f("Announces Investor Day on October 6, 2026", pd.Timestamp("2026-08-03"))], [pd.Timestamp("2026-10-06")])
        self.assertEqual([d for d, _ in f("LIVERMORE, Calif., Sept. 30, 2026 (GLOBE NEWSWIRE) -- held Tuesday, October 13th at",
                                          pd.Timestamp("2026-09-30"))], [pd.Timestamp("2026-10-13")])
        self.assertEqual([d for d, _ in f("on Jan. 12th", pd.Timestamp("2026-11-20"))], [pd.Timestamp("2027-01-12")])
        self.assertEqual(f("Aug 18, 2026 SANTA CLARA", pd.Timestamp("2026-08-18")), [])

    def test_rss_event_start_date_only(self):
        it = {"pub_raw": "Thu, 10 Sep 2026", "pub_utc": pd.Timestamp("2026-09-10", tz="UTC")}
        self.assertEqual(RF.rss_event_start(it), pd.Timestamp("2026-09-10"))
        it = {"pub_raw": "Wed, 09 Sep 2026 14:35:00 -0400", "pub_utc": pd.Timestamp("2026-09-09 18:35", tz="UTC")}
        self.assertEqual(RF.rss_event_start(it), pd.Timestamp("2026-09-09 14:35"))

    def test_body_segment_stops_at_about(self):
        html = (b"<p>Other news Aug 20, 2026</p><p>Aug 18, 2026 SANTA CLARA, Calif.--(BUSINESS WIRE)-- Intel Corporation will join "
                b"the conference on August 26.</p><p>About Intel Intel will host on December 1, 2026.</p>")
        seg = RF.release_body_segment("INTC", html, pd.Timestamp("2026-08-18"))
        self.assertIn("August 26", seg)
        self.assertNotIn("December 1", seg)
        self.assertNotIn("Aug 20", seg)


class TestAddedFour(unittest.TestCase):
    """SPEC v0.2 加入的 TSM NVDA GOOGL CRWV：财报日公告惯例、GOOGL 的 IR 列表、NVDA 的会议公告。"""

    @classmethod
    def setUpClass(cls):
        cls.n = pd.read_csv(OUT / "next_earnings.csv", dtype={"announce_due_by_asof": str}).set_index("ticker")
        cls.rc = pd.read_csv(OUT / "company_release_sources.csv")
        cls.sched = pd.read_csv(OUT / "scheduled_company_events.csv")
        cls.md = (OUT / "REFRESH.md").read_text(encoding="utf-8")

    def test_all_targets_in_outputs(self):
        for f in ["next_earnings.csv", "chain_qc.csv", "iv30_compare.csv", f"changes_since_{P}.csv"]:
            self.assertEqual(sorted(pd.read_csv(OUT / f).ticker), sorted(RF.TARGETS), f)
        self.assertEqual(sorted(pd.read_csv(BASE / "positions.csv").ticker), sorted(RF.TARGETS))
        self.assertEqual(len(RF.TARGETS), 18)

    def test_announce_lead_matches_ir_list(self):
        """提前天数 = 上一季公布日 − 公告日；公告标题在 IR 列表存档里，公布日在 earnings_dates.csv 为 reported。"""
        E = pd.read_csv(BASE / "earnings_dates.csv")
        for t, r in self.n[self.n.prev_lead_days.notna()].iterrows():
            self.assertEqual((pd.Timestamp(r.prev_report_date) - pd.Timestamp(r.prev_announce_date)).days, int(r.prev_lead_days), t)
            self.assertTrue(((E.ticker == t) & (E.date == r.prev_report_date) & (E.status == "reported")).any(), t)
            self.assertIn(r.prev_announce_title, [it["title"] for it in RF.ir_release_items(t)], t)
            self.assertTrue(RF.ANNOUNCE_RE.search(r.prev_announce_title), t)
            imp = pd.Timestamp(r.next_date) - pd.Timedelta(days=int(r.prev_lead_days))
            self.assertEqual(r.implied_announce_date, str(imp.date()), t)
            self.assertEqual(r.announce_due_by_asof == "True", bool(imp <= RF.ASOF), t)
        # "上一季"必须是 earnings_dates.csv 中 ≤ ASOF 的最近一次已公布日（不退回更早的季度）
        rep = E[(E.status == "reported") & (pd.to_datetime(E.date) <= RF.ASOF)].groupby("ticker").date.max()
        for t, r in self.n[self.n.prev_lead_days.notna()].iterrows():
            self.assertEqual(r.prev_report_date, rep[t], t)
        for t, r in self.n[self.n.prev_lead_days.isna()].iterrows():
            self.assertTrue(str(r.prev_announce_note).startswith("未找到"), t)
        # 独立核对（上一季仍是该季时）：LITE 2026-07-13 "Announces Reporting Date for Fourth Quarter" → 2026-08-11 公布（此前误取 04-06 → 05-05）；
        # NVDA 2026-07-29 "Sets Conference Call" → 2026-08-26 公布；GOOGL 2026-07-08 → 2026-07-22
        for t, ann, rpt in [("LITE", "2026-07-13", "2026-08-11"), ("NVDA", "2026-07-29", "2026-08-26"), ("GOOGL", "2026-07-08", "2026-07-22")]:
            if self.n.loc[t, "prev_report_date"] == rpt:
                self.assertEqual(self.n.loc[t, "prev_announce_date"], ann, t)
        if WEEK_1002:
            for t in ["NVDA", "GOOGL", "CRWV"]:
                self.assertEqual(self.n.loc[t, "status"], "estimated")
                self.assertEqual(self.n.loc[t, "announce_due_by_asof"], "False", t)    # 按其自身惯例，10-02 尚未到公告时点

    def test_googl_ir_list(self):
        g = self.rc[(self.rc.ticker == "GOOGL") & (self.rc.source == "IR")]
        self.assertEqual(len(g), 1)
        self.assertTrue(bool(g.covers_window_start.iloc[0]))
        self.assertNotIn("GOOGL 没有可解析的 IR 新闻稿列表", self.md)

    def test_nvda_financial_community_event(self):
        self.assertTrue(RF.CONFERENCE_RE.search("NVIDIA Announces Upcoming Event for Financial Community"))
        # 依据本期可见 IR 列表与公告日回看窗口，不强求旧期 09-10 的活动仍留在分页列表中。
        for it in RF.ir_release_items("NVDA"):
            if "Financial Community" not in it["title"] or it["pub_et"].tz_localize(None) < RF.SCHED_FROM:
                continue
            rows = self.sched[(self.sched.ticker == "NVDA") & (self.sched.release_title == it["title"])]
            self.assertGreater(len(rows), 0, it["title"])
            for row in rows.itertuples():
                self.assertTrue((ROOT / row.archive).exists())
                if pd.notna(row.event_date):
                    expected = "已过" if pd.Timestamp(row.event_date) <= RF.ASOF else ("在期内" if pd.Timestamp(row.event_date) <= RF.SCHED_HORIZON else "晚于期限")
                    self.assertEqual(row.status, expected)

    def test_tsm_confirmed_bmo(self):
        """TSM 下一次财报取 IR 财务日历（10-02、10-09 两期为 2026-10-15 BMO）。"""
        cal = RF.tsm_calendar()
        if cal is None:
            self.skipTest("存档的 TSM 财务日历里没有 ASOF 之后的法说会")
        self.assertEqual(self.n.loc["TSM", "next_date"], str(cal["date"].date()))
        self.assertEqual(self.n.loc["TSM", "timing"], cal["timing"])
        self.assertTrue(bool(self.n.loc["TSM", "confirmed"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
