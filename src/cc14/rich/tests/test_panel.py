"""cc14-rich panel.py 输出的测试（需先运行 src/cc14/rich/panel.py）。

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/tests/test_panel.py
脚本方式运行时另写运行清单 src/cc14/rich/tests/test_run_manifest.json。

覆盖
 (1) 输出完整：运行清单 sha256 与文件一致；panel = alldays 中 decision 行；每个（名字, 周）至多一个决策日，
     且是该周第一个合格链文件日；决策日与 cc14 回测 stamps.parquet 一致
 (2) 候选过滤（§2）逐行成立；(t, e] 跨拆股 / 分拆的合约不在输出中
 (3) T3 复现 T_trim_execution.md 的 5 行（与本面板重叠的样本，MU INTC LITE NVDA GOOGL 各 1 行）：
     (a) 用 T 研究自己的输入（复权价、strike_adj、bid×adj_factor、^IRX act/360）经 signals.t3_trim 得到 D_CC-LMT_e，误差 < 1e-6（CSV 存 6 位有效数字）；
     (b) 本面板的 T3（未复权价 + 显式股息 + 连续复利）与 T 研究同状态，差值 < 0.3 个百分点（仅这 5 行；
         全部重叠样本的差异见 (8) 与 research/cc14/rich/panel/qc_vs_T_trim.csv）
 (4) T1 独立重算：随机 3 行已实现合约，用逐日循环（直接读 prices_daily.csv 与 dividends.csv）重算 T1_mid、T1_bid
 (5) 时点一致：3 个日层信号（G1、G3、G9）各 3 个决策日、G4 合约层 3 行，用截断到 t 之前的参照集重算分位，与输出相同
 (6) §5 复用：signals.score_snapshot 对历史决策日重算信号与分位，与面板一致
 (7) PANEL.md 的无条件 T1_vol 与 t1_sanity.csv 由 panel.parquet 重算一致（名字等权 = 各名比值的算术平均；
     mid − bid = 半价差项）；合成两名（一名每格合约数是另一名 10 倍）核对名字等权；有本股期权历史逐项复算
 (9) G7 时点一致版：逐行重算；PANEL.md §9 计数由 panel.parquet 重算一致，输入对调时文字随之改变
 (8) qc_vs_T_trim.csv：匹配数与 T_trim_detail.csv × alldays 重算一致；重算列与 D_CC-LMT_e 一致；PANEL.md §6 数字与 CSV 一致
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common  # noqa: E402
from cc14.backtest import panel as bp  # noqa: E402
from cc14.rich import panel as rp  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402

RNG = np.random.default_rng(20260929)


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


_CACHE = {}


def load(name):
    if name not in _CACHE:
        _CACHE[name] = pd.read_parquet(rp.OUT_DATA / f"{name}.parquet")
    return _CACHE[name]


class TestOutputs(unittest.TestCase):
    def test_manifest(self):
        m = json.loads((rp.OUT / "run_manifest_panel.json").read_text(encoding="utf-8"))
        self.assertFalse(m["debug_run"])
        for p, h in m["outputs"].items():
            self.assertEqual(sha(ROOT / p), h, p)
        for p, h in m["inputs_sha256"].items():
            self.assertEqual(sha(ROOT / p), h, p)

    def test_panel_is_decision_subset(self):
        a, p, cd = load("alldays"), load("panel"), load("chainday")
        self.assertEqual(len(p), int(a.decision.sum()))
        self.assertTrue(p.decision.all())
        dec = cd[cd.decision]
        self.assertFalse(dec.duplicated(["ticker", "week"]).any())
        first = cd[cd.qualifying].sort_values("t").groupby(["ticker", "week"]).stamp.first().reset_index()
        m = dec.merge(first, on=["ticker", "week"], suffixes=("", "_first"))
        self.assertEqual(len(m), len(dec))
        self.assertTrue((m.stamp == m.stamp_first).all())
        bt = pd.read_parquet(rp.BACKTEST_STAMPS)
        bt = bt[bt.decision]
        mm = bt[["ticker", "week", "t"]].merge(dec[["ticker", "week", "t"]], on=["ticker", "week"], how="outer",
                                               indicator=True)
        self.assertTrue((mm._merge == "both").all())
        self.assertTrue((mm.t_x == mm.t_y).all())

    def test_filters_hold(self):
        a = load("alldays")
        self.assertTrue(((a.dte >= sg.DTE_MIN) & (a.dte <= sg.DTE_MAX)).all())
        self.assertTrue(((a.moneyness >= -1e-9) & (a.moneyness <= 0.40 + 1e-9)).all())
        self.assertTrue((a.bid >= sg.MIN_BID).all())
        self.assertTrue((a.ask > a.bid).all())
        self.assertTrue((a.spread <= sg.MAX_SPREAD + 1e-12).all())
        self.assertTrue((a.vega_S >= sg.VEGA_S_MIN).all())
        self.assertFalse(a.duplicated(["ticker", "t", "expiry", "strike"]).any())
        self.assertTrue(a.otm_bin.ne("").all() and a.dte_bin.ne("").all())

    def test_no_split_span(self):
        a = load("alldays")
        n = 0
        for tk in a.ticker.unique():
            sp = bp.split_events(tk)
            g = a[a.ticker == tk]
            for d in sp.date:
                n += int(((g.t < d) & (pd.to_datetime(g.e_session) >= d)).sum())
        self.assertEqual(n, 0)
        qc = pd.read_csv(rp.OUT / "qc_by_name.csv")
        self.assertEqual(int(qc.n_span_split.sum()), int(load("chainday").n_span_split.sum()))


class TestT3Reproduction(unittest.TestCase):
    """T 研究（src/strategy/trim_execution.py）口径复现。"""

    @classmethod
    def setUpClass(cls):
        d = pd.read_csv(ROOT / "research" / "strategy" / "T_trim_detail.csv", parse_dates=["date", "expiry", "e_date"])
        p = load("panel")
        m = d.merge(p, left_on=["ticker", "date", "expiry", "strike"], right_on=["ticker", "t", "expiry", "strike"],
                    suffixes=("_tt", ""))
        m = m[m.realised & np.isclose(m.bid_tt, m.bid)]
        rows = []
        for tk in ["MU", "INTC", "LITE", "NVDA", "GOOGL"]:
            g = m[(m.ticker == tk) & (m.state == m.trim_state)].sort_values(["date", "strike"])
            rows.append(g.iloc[len(g) // 2])
        cls.rows = pd.DataFrame(rows).rename(columns={"D_CC-LMT_e": "D_tt"})
        o = pd.read_parquet(ROOT / "data" / "prices_ohlcv.parquet")
        cls.px = {f: o.pivot(index="date", columns="ticker", values=f).sort_index() for f in ("open", "high", "close")}
        cal = cls.px["close"].index
        rt = pd.read_csv(ROOT / "data" / "aux" / "dtb3_daily.csv", parse_dates=["date"]).set_index("date")["rate_pct"]
        r = (rt.reindex(cal.union(rt.index)).ffill().reindex(cal) / 100.0).bfill().values
        days = np.r_[0, np.diff(cal.values).astype("timedelta64[D]").astype(int)]
        G = np.ones(len(cal))
        for k in range(1, len(cal)):
            G[k] = G[k - 1] * (1.0 + r[k - 1] * days[k] / 360.0)
        cls.cal, cls.G = cal, G

    def test_identity_with_trim_inputs(self):
        self.assertEqual(len(self.rows), 5)
        for r in self.rows.itertuples():
            cal = self.cal
            i = cal.get_loc(r.date)
            e = int(np.searchsorted(cal.values, np.datetime64(r.expiry), side="right") - 1)
            sl = slice(i, e + 1)
            o = self.px["open"][r.ticker].values[sl]
            h = self.px["high"][r.ticker].values[sl]
            c = self.px["close"][r.ticker].values[sl]
            G = self.G[sl] / self.G[i]
            res = sg.t3_trim(c[0], [r.strike_adj], [r.bid_tt * r.adj_factor], o, h, c, np.zeros(len(c)), 0.0,
                             growth=G)
            self.assertAlmostEqual(float(res["T3"][0]), float(r.D_tt), delta=1e-6)   # CSV 存 6 位有效数字
            self.assertEqual(res["state"][0], r.state)

    def test_panel_t3_close_to_trim(self):
        for r in self.rows.itertuples():
            d_tt = r.D_tt
            self.assertLess(abs(r.T3 - d_tt), 0.003, f"{r.ticker} {r.date.date()} {r.strike}: {r.T3} vs {d_tt}")
            self.assertEqual(r.trim_state, r.state)


class TestIndependentT1(unittest.TestCase):
    def test_three_rows(self):
        a = load("panel")
        a = a[a.realised]
        # 至少 1 行在 (t, e] 内有除息
        with_div = a[a.div_sum_te > 0]
        pick = pd.concat([with_div.sample(1, random_state=1), a.sample(2, random_state=2)])
        px = pd.read_csv(common.CC / "prices_daily.csv", parse_dates=["date"])
        dv = pd.read_csv(common.CC / "dividends.csv", parse_dates=["ex_date"])
        sess = common.sessions()
        for r in pick.itertuples():
            g = px[px.ticker == r.ticker].set_index("date").sort_index()
            days = sess[(sess >= r.t) & (sess <= pd.Timestamp(r.e_session))]
            S = g.close_raw.reindex(days).values
            ratio_t = g.close_raw.loc[r.t] / g.close.loc[r.t]
            dd = dv[(dv.ticker == r.ticker) & (dv.ex_date > r.t) & (dv.ex_date <= pd.Timestamp(r.e_session))]
            divs = {pd.Timestamp(x): amt * ratio_t for x, amt in zip(dd.ex_date, dd.amount)}
            rr = common.rate(r.t)
            yrs = [(d - r.t).days / 365.0 for d in days]
            Te = yrs[-1]
            H = 0.0
            for k in range(len(days) - 1):
                pv = sum(D * math.exp(-rr * ((x - r.t).days / 365.0 - yrs[k])) for x, D in divs.items() if x > days[k])
                Sx = S[k] - pv
                tau = (pd.Timestamp(r.expiry) - days[k]).days / 365.0
                d1 = (math.log(Sx / r.strike) + (rr + 0.5 * r.sigma_K ** 2) * tau) / (r.sigma_K * math.sqrt(tau))
                delta = 0.5 * math.erfc(-d1 / math.sqrt(2))
                H += delta * (S[k + 1] - S[k] * math.exp(rr * (yrs[k + 1] - yrs[k]))) * math.exp(rr * (Te - yrs[k + 1]))
                if days[k + 1] in divs:
                    H += delta * divs[days[k + 1]] * math.exp(rr * (Te - yrs[k + 1]))
            pay = max(S[-1] - r.strike, 0.0)
            for p, col in ((r.mid, r.T1_mid), (r.bid, r.T1_bid)):
                t1 = p * math.exp(rr * Te) - sg.FEE - pay + H
                self.assertAlmostEqual(t1, col, places=8, msg=f"{r.ticker} {r.t.date()} {r.expiry.date()} {r.strike}")


class TestPercentilePIT(unittest.TestCase):
    def test_day_signals_truncated(self):
        cd = load("chainday")
        for k in ("G1", "G3", "G9"):
            cand = cd[cd.decision & cd[f"{k}_pct"].notna()]
            for r in cand.sample(3, random_state=7).itertuples():
                ref = cd[(cd.ticker == r.ticker) & cd.qualifying & (cd.t < r.t)]     # 截断：只留 t 之前
                p, n, _ = sg.pit_percentile(ref.t.values, ref[k].values, [r.t], [getattr(r, k)])
                self.assertAlmostEqual(p[0], getattr(r, f"{k}_pct"), places=12)
                self.assertEqual(n[0], getattr(r, f"{k}_nobs"))
                # 改动 t 之后的参照值不改变分位
                fut = cd[(cd.ticker == r.ticker) & cd.qualifying & (cd.t > r.t)]
                both = pd.concat([ref, fut.assign(**{k: 1e9})])
                p2, _, _ = sg.pit_percentile(both.t.values, both[k].values, [r.t], [getattr(r, k)])
                self.assertAlmostEqual(p2[0], p[0], places=12)

    def test_g4_truncated(self):
        a = load("alldays")
        rows = a[a.decision & a.G4_pct.notna()].sample(3, random_state=9)
        for r in rows.itertuples():
            ref = a[(a.ticker == r.ticker) & (a.t < r.t)]
            p, _, _ = sg.pit_percentile(ref.t.values, ref.G4.values, [r.t], [r.G4])
            self.assertAlmostEqual(p[0], r.G4_pct, places=12)


class TestSnapshotReuse(unittest.TestCase):
    """§5 复用：signals.score_snapshot 对一个历史决策日重算，与面板逐列一致（同一套函数、同一参照规则）。"""

    def test_snapshot_equals_panel(self):
        cd, a = load("chainday"), load("alldays")
        for tk in ("MU", "WDC"):
            r = cd[(cd.ticker == tk) & cd.decision & cd.G1_pct.notna()].iloc[-1]
            chain = bp.read_chain(ROOT / r.path)
            day, cand = sg.score_snapshot(tk, r.t, chain, ref_chainday=cd, ref_alldays=a)
            for k in ("G1", "G3", "G5", "G8_ret21", "G9", "G10", "G1_pct", "G3_pct", "G9_pct"):
                self.assertAlmostEqual(float(day[k]), float(getattr(r, k)), places=10, msg=f"{tk} {k}")
            pr = a[(a.ticker == tk) & (a.stamp == r.stamp)].set_index(["expiry", "strike"])
            cs = cand.set_index(["expiry", "strike"]).loc[pr.index]
            for k in ("sigma_K", "vega_S", "G4", "G6", "G4_pct", "G6_pct", "T4"):
                np.testing.assert_allclose(cs[k].values.astype(float), pr[k].values.astype(float), rtol=1e-10,
                                           atol=1e-12, err_msg=f"{tk} {k}")
            self.assertTrue((cs.G7_state.values == pr.G7_state.values).all())
            self.assertTrue((cs.G7_state_asof.values == pr.G7_state_asof.values).all())
            for k in ("earn_days_to_asof", "earn_next_est_asof"):
                self.assertEqual(float(day[k]), float(getattr(r, k)), msg=f"{tk} {k}")


class TestReportNumbers(unittest.TestCase):
    def test_t1_sanity(self):
        p = load("panel")
        s = pd.read_csv(rp.OUT / "t1_sanity.csv")
        md = (rp.OUT / "PANEL.md").read_text(encoding="utf-8")
        members = [t for t in rp.NAMES if t not in rp.LIST_ONLY]
        d = p[p.ticker.isin(members) & p.realised].copy()
        d["num_m"] = d.T1_mid / d.S
        d["num_b"] = d.T1_bid / d.S
        d["num_h"] = (d.mid - d.bid) * np.exp(d.r * d.T_e) / d.S
        per = d.groupby("ticker")[["num_m", "num_b", "num_h", "vega_S"]].sum()      # 名字内比值之和
        mid = (per.num_m / per.vega_S).mean()
        bid = (per.num_b / per.vega_S).mean()
        hs = (per.num_h / per.vega_S).mean()
        row = s[(s.scope == "合并") & (s.period == "all")].iloc[0]
        self.assertAlmostEqual(row.mid_ew, mid, places=10)
        self.assertAlmostEqual(row.bid_ew, bid, places=10)
        self.assertAlmostEqual(row.hs_ew, hs, places=10)
        self.assertAlmostEqual(row.mid_cw, d.num_m.sum() / d.vega_S.sum(), places=10)
        # T1_mid − T1_bid = (m − b)·e^{rT_e}（费用 f 两边都扣），逐张与汇总都成立
        np.testing.assert_allclose((d.T1_mid - d.T1_bid).values, ((d.mid - d.bid) * np.exp(d.r * d.T_e)).values,
                                   rtol=0, atol=1e-10)
        np.testing.assert_allclose((s.mid_ew - s.bid_ew).values, s.hs_ew.values, rtol=0, atol=1e-9)
        self.assertIn(f"mid 口径 {mid:+.2f} 个波动率点（{rp.signed_word(mid)}）", md)
        self.assertIn(f"bid 口径 {bid:+.2f} 个波动率点（{rp.signed_word(bid)}）", md)
        self.assertIn(f"两者之差 {mid - bid:+.2f} 个波动率点", md)
        self.assertIn(f"（名字等权）为 {hs:+.2f} 个波动率点", md)
        self.assertNotIn("来自半价差与费用", md)

    def test_name_equal_weight_synthetic(self):
        """两名：B 每格合约数是 A 的 10 倍、vega 相同；名字等权 = 两名比值的简单平均，与合约数无关。"""
        rows = []
        for tk, n_per_cell, t1 in (("A", 1, 0.02), ("B", 10, -0.01)):
            for st in range(4):
                for c in ("x", "y"):
                    for _ in range(n_per_cell):
                        rows.append({"ticker": tk, "stamp": st, "expiry": st, "otm_bin": c, "dte_bin": "21–35", "monthly": True,
                                     "realised": True, "S": 50.0, "vega_S": 0.001, "T1_bid": t1 * 50.0})
        d = pd.DataFrame(rows)
        r = rp.t1_vol_pooled(d, "T1_bid")
        rA, rB = 0.02 / 0.001, -0.01 / 0.001
        self.assertAlmostEqual(r["T1_vol_ew"], (rA + rB) / 2, places=10)
        self.assertAlmostEqual(r["T1_vol_cw"], (rA * 8 + rB * 80) / 88, places=10)
        per = rp.t1_vol_by_name(d, "T1_bid")
        self.assertAlmostEqual(per.loc["A", "T1_vol"], rA, places=10)
        self.assertAlmostEqual(per.loc["B", "T1_vol"], rB, places=10)
        # 把 B 的合约数再放大不改变名字等权值
        d2 = pd.concat([d, d[d.ticker == "B"]], ignore_index=True)
        self.assertAlmostEqual(rp.t1_vol_pooled(d2, "T1_bid")["T1_vol_ew"], (rA + rB) / 2, places=10)

    def test_signed_word_flips(self):
        self.assertEqual(rp.signed_word(0.3), "大于 0")
        self.assertEqual(rp.signed_word(-0.3), "小于 0")
        self.assertEqual(rp.signed_word(0.0), "等于 0")
        self.assertEqual(rp.signed_word(float("nan")), "无值")

    def test_own_history(self):
        own = pd.read_csv(rp.OUT_DATA / "own_history.csv")
        p, cd = load("panel"), load("chainday")
        for tk, y in (("MU", 2026), ("ENTG", 2026), ("FORM", 2021), ("NBIS", 2026)):
            f = sg.own_history_flag(tk, y, p, cd)
            r = own[(own.ticker == tk) & (own.year == y)].iloc[0]
            self.assertEqual(bool(r.own_history), f["own_history"])
            self.assertEqual(int(r.weeks_with_cand), f["weeks_with_cand"])


class TestEarnAsof(unittest.TestCase):
    """G7 时点一致版：逐行重算一致；PANEL.md §9 与运行清单的计数由 panel.parquet 重算一致。"""

    def test_rows_recomputed(self):
        a = load("alldays")
        rows = a[a.realised].sample(40, random_state=11)
        for r in rows.itertuples():
            x = sg.earnings_state_asof(r.ticker, r.t, r.expiry)
            self.assertEqual(x["state"], r.G7_state_asof)
            self.assertEqual(sg.earnings_state_asof(r.ticker, r.t, r.expiry, center="realised")["state"], r.G7_state_asof_rc)
            self.assertEqual(bool(r.G7_cross_eff_asof), r.G7_state_asof in (sg.EARN_CROSS, sg.EARN_UNCERTAIN))

    def test_section_numbers(self):
        p = load("panel")
        pr = p[p.realised]
        man = json.loads((rp.OUT / "run_manifest_panel.json").read_text(encoding="utf-8"))
        es = man["counts"]["earn_asof"]
        xt = pd.crosstab(pr.G7_state, pr.G7_state_asof)
        for a_ in rp.STATES:
            for b_ in rp.STATES:
                v = int(xt.loc[a_, b_]) if a_ in xt.index and b_ in xt.columns else 0
                self.assertEqual(es["crosstab"][a_][b_], v, (a_, b_))
        ne = rp.near_expiry_count(pr, es["lead"]["L"], es["W"])
        self.assertEqual(es["near_e_L"]["n"], ne["n"])
        md = (rp.OUT / "PANEL.md").read_text(encoding="utf-8")
        self.assertIn(f"{ne['n']:,} 张（{ne['share']:.1%}）", md)
        diag = sum(int(xt.loc[k, k]) for k in rp.STATES if k in xt.index and k in xt.columns)
        self.assertIn(f"两版一致 {diag:,} 张", md)
        self.assertTrue(any(f"{ne['n']:,} 张" in d for d in man["deviations"]))

    def test_section_flips_with_inputs(self):
        """文字由数据生成：把一致与不一致对调，报告里的计数随之改变。"""
        es = json.loads((rp.OUT / "run_manifest_panel.json").read_text(encoding="utf-8"))["counts"]["earn_asof"]
        es2 = json.loads(json.dumps(es))
        es2["crosstab"][sg.EARN_CROSS][sg.EARN_CROSS], es2["crosstab"][sg.EARN_CROSS][sg.EARN_UNCERTAIN] = \
            es["crosstab"][sg.EARN_CROSS][sg.EARN_UNCERTAIN], es["crosstab"][sg.EARN_CROSS][sg.EARN_CROSS]
        a_, b_ = "\n".join(rp.earn_asof_section(es)), "\n".join(rp.earn_asof_section(es2))
        self.assertNotEqual(a_, b_)
        n = es["n_rows"]
        d2 = sum(es2["crosstab"][k][k] for k in rp.STATES)
        self.assertIn(f"两版一致 {d2:,} 张（{d2 / n:.1%}）", b_)


class TestQcVsTrim(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q = pd.read_csv(rp.QC_TRIM, parse_dates=["date", "expiry"])
        cls.md = (rp.OUT / "PANEL.md").read_text(encoding="utf-8")

    def test_matched_count(self):
        d = pd.read_csv(rp.TRIM_DETAIL, parse_dates=["date", "expiry"]).drop_duplicates(
            ["ticker", "date", "expiry", "strike"])
        a = load("alldays")
        m = d.merge(a[a.realised], left_on=["ticker", "date", "expiry", "strike"],
                    right_on=["ticker", "t", "expiry", "strike"])
        self.assertEqual(len(m), len(self.q))
        self.assertEqual(int(m.decision.sum()), int(self.q.decision.sum()))

    def test_reproduction_and_deltas(self):
        q = self.q
        # D_CC-LMT_e 与 adj_factor 在 CSV 中都只存 6 位有效数字，重算误差 ~1e-6；状态必须全部相同
        self.assertLess(float((q.T3_tt_re - q.T3_tt).abs().max()), 1e-5)
        self.assertTrue((q.state_tt_re == q.state_tt).all())
        np.testing.assert_allclose(q.dT3.values, (q.T3_rich - q.T3_tt).values, atol=1e-12)
        np.testing.assert_allclose(q.f_px.values, (q.close_adj / q.S).values, rtol=1e-9)

    def test_md_numbers(self):
        s = rp.qc_trim_summary(self.q)
        self.assertIn(f"共 {s['n']:,} 张（其中周首决策日 {s['n_decision']:,} 张）", self.md)
        self.assertIn(f"状态不同 {s['state_diff']:,} 张", self.md)
        self.assertIn(f"超过 {100 * s['tol']:.0f} 个百分点的 {s['n_big']:,} 张", self.md)
        self.assertIn(f"状态不同由 {s['state_diff']:,} 张变为 {s['state_diff_fix']:,} 张", self.md)
        self.assertIn(f"由 {s['n_big']:,} 张变为 {s['n_big_fix']:,} 张", self.md)
        self.assertEqual(int(s["resid"].values.sum()), s["n_big_fix"])

    def test_known_case_mu(self):
        """MU 2024-03-06 K = 102：T 研究在 2024-03-08 成交，但当日未复权 high 低于 K；换因子后与本面板一致。"""
        r = self.q[(self.q.ticker == "MU") & (self.q.date == "2024-03-06") & (self.q.strike == 102)]
        if r.empty:
            self.skipTest("MU 2024-03-06 K=102 不在重叠样本")
        r = r.iloc[0]
        px = sg.price_table("MU")
        self.assertLess(float(px.high_raw.loc[pd.Timestamp("2024-03-08")]), 102.0)
        self.assertGreater(abs(r.dT3), rp.QC_TRIM_TOL)
        self.assertLess(abs(r.dT3_fix), rp.QC_TRIM_TOL)
        self.assertLess(r.strike * r.adj_factor, float(pd.read_parquet(rp.TRIM_PRICES).query(
            "ticker == 'MU' and date == '2024-03-08'").high.iloc[0]))     # T 研究尺度下触价


def write_manifest(result):
    files = [Path(__file__).resolve(), Path(sg.__file__).resolve(), Path(rp.__file__).resolve()]
    m = {"script": str(Path(__file__).resolve().relative_to(ROOT)),
         "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "code_sha256": {str(p.relative_to(ROOT)): sha(p) for p in files},
         "inputs_sha256": {str(p.relative_to(ROOT)): sha(p) for p in
                           [rp.PANEL, rp.ALLDAYS, rp.CHAINDAY, rp.OUT / "run_manifest_panel.json",
                            ROOT / "research" / "strategy" / "T_trim_detail.csv", rp.QC_TRIM]},
         "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
         "passed": result.wasSuccessful()}
    (HERE / "test_run_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    t0 = time.time()
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    write_manifest(res)
    print(f"{time.time() - t0:.0f} 秒")
    sys.exit(0 if res.wasSuccessful() else 1)
