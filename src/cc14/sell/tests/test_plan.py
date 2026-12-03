"""cc14-sell §3.2–§3.3 卖法计划的测试（unittest，可直接作为脚本运行；不联网）。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_plan.py
前半部分是不依赖输出文件的单元测试；后半部分核对 src/cc14/sell/plan.py 已写出的结果（缺文件时跳过）。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import core  # noqa: E402
from cc14.sell import plan as PL  # noqa: E402

OUT = PL.OUT
USER_BAND = 0.10          # 用户口径（CLAUDE.md 登记表 2026-10-04：现价相对合理价中点 ±10%）
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# 2026-10-02 那一期的具体读数（名单里有哪些名字、ENTG 推迟开仓、FORM 的分档、AXTI 的 V5 滚动日期等）只在该期核对；其余各期核对规则
WEEK_1002 = PL.ASOF == pd.Timestamp("2026-10-02")
STOP_AT = lambda fm: round(math.ceil(round(fm * (1 + USER_BAND) * 100, 6)) / 100 - 0.01, 2)  # noqa: E731  中点 × 1.1 以下的最高一分


def band_lab(o: float) -> str:
    return "偏贵" if o >= USER_BAND else ("偏便宜" if o <= -USER_BAND else "合理")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def leg(oi, rich, mid=1.0, bid=0.9, ask=1.1, vega=0.1, strike=100.0, contract="X"):
    return {"tier": "t", "row": pd.Series({"oi": oi, "rich_vp_mid": rich, "mid": mid, "bid": bid, "ask": ask,
                                           "vega_pt": vega, "strike": strike, "contract": contract}), "notes": []}


# ================================================================== 单元测试
class TestRules(unittest.TestCase):
    def test_independent_up_scan_boundary_and_exhaustion(self):
        """独立扫描覆盖 1.5–2 倍之间的翻转；范围耗尽不能伪造门槛。"""
        from cc14.sell import verify_sell_doc as VSD
        for flip in (16.0, 20.0, 20.01):
            def f(px):
                return ["中性"] * 4 + ["不成立"], "偏贵" if px >= flip else "合理"
            with self.subTest(flip=flip), patch.object(VSD, "_lens_fn", return_value=(f, 10.0)):
                r = VSD.spec_scan("TEST")
                if flip <= 20.0:
                    self.assertAlmostEqual(r["stop_px"], flip - .01)
                    self.assertNotEqual(f(r["stop_px"])[1], "偏贵")
                    self.assertEqual(f(round(r["stop_px"] + .01, 2))[1], "偏贵")
                else:
                    self.assertTrue(math.isnan(r["stop_px"]))
                    self.assertEqual(r["stop_verdict"], "合理")

    def test_tier_boundaries(self):
        d = np.array([0.36, 0.35, 0.30, 0.25, 0.20, 0.15, 0.10, 0.05, 0.049])
        self.assertEqual(list(PL.tier_of(d)), ["", "近档", "近档", "中档", "中档", "远档", "远档", "远档", ""])

    def test_composite_verdict(self):
        self.assertEqual(PL.composite_verdict(["贵", "贵", "贵", "中性"], "不成立"), "偏贵")
        self.assertEqual(PL.composite_verdict(["贵", "中性", "贵", "中性"], "成立"), "偏贵")
        self.assertEqual(PL.composite_verdict(["贵", "中性", "贵", "中性"], "不成立"), "合理")
        self.assertEqual(PL.composite_verdict(["便宜", "便宜", "中性", "中性"], "成立"), "偏便宜")
        self.assertEqual(PL.composite_verdict(["便宜", "便宜", "贵", "中性"], "成立"), "合理")
        self.assertEqual(PL.composite_verdict(["无", "无", "无", "贵"], "成立"), "数据不足")

    def test_allocate_equal_and_caps(self):
        legs = [leg(1000, 3.0), leg(1000, 2.0), leg(1000, 1.0)]
        a, gap = PL.allocate(legs, 10)
        self.assertEqual(sum(a), 10)
        self.assertEqual(a, [4, 3, 3])          # 余数给相对公允最高的
        self.assertEqual(gap, 0)
        legs = [leg(8, 3.0), leg(1000, 2.0), leg(1000, 1.0)]   # 第一档容量 ⌊0.25·8⌋ = 2
        a, gap = PL.allocate(legs, 12)
        self.assertEqual(a[0], 2)
        self.assertEqual(sum(a) + gap, 12)
        self.assertTrue(all(x <= math.floor(0.6 * 12) for x in a))
        legs = [leg(8, 3.0), leg(8, 2.0)]                       # 总容量 4 < 10：缺口 6
        a, gap = PL.allocate(legs, 10)
        self.assertEqual((sum(a), gap), (4, 6))

    def test_order_prices(self):
        r = pd.Series({"tick_class": "penny", "p_floor_spec_tick": 2.00, "mid": 2.50, "bid": 2.40, "ask": 2.60,
                       "rich_vp_mid": 3.0})
        o = PL.order_prices(r)
        self.assertEqual(o["limit_start"], 2.50)
        self.assertEqual(o["limit_lowest"], 2.40)
        self.assertEqual(o["fill_status"], "底价不高于 bid")
        r2 = r.copy()
        r2["p_floor_spec_tick"] = 3.10
        r2["rich_vp_mid"] = -4.0
        o2 = PL.order_prices(r2)
        self.assertEqual(o2["limit_start"], 3.10)
        self.assertEqual(o2["limit_lowest"], 3.10)
        self.assertTrue(o2["fill_status"].startswith("底价高于 ask"))
        self.assertAlmostEqual(o2["iv_gap_to_floor_vp"], 4.0)

    def test_order_ladder_tick_grid(self):
        """档距与每个降价后的价格都在所报价位的合法价位上（penny / 非 penny，3 美元上下），卖价向上取整。"""
        cases = [("penny", 4.00, 3.00, 5.00, 2.90, [4.00, 3.70, 3.40, 3.10, 3.00]),     # 旧算法档距 0.28，3.72 不在 0.05 网格上
                 ("nonpenny", 3.45, 2.20, 4.70, 2.30, [3.50, 3.20, 2.90, 2.60, 2.30]),
                 ("penny", 2.50, 2.40, 2.60, 2.00, [2.50, 2.40]),
                 ("nonpenny", 1.30, 1.00, 1.60, 0.90, [1.30, 1.20, 1.10, 1.00])]
        for tc, mid, bid, ask, floor, want in cases:
            o = PL.ladder(mid, bid, ask, floor, tc)
            self.assertEqual([round(x, 2) for x in o["ladder"]], want, (tc, mid))
            tick = float(core.tick_size(o["limit_start"], tc))
            self.assertAlmostEqual(round(o["step"] / tick) * tick, o["step"], places=9)
            for x in o["ladder"]:
                self.assertAlmostEqual(float(core.round_sell_up(x, tc)), x, places=9)
            self.assertEqual(o["n_steps"], len(o["ladder"]) - 1)
        # 全网格扫描：任意 mid、底价下序列中每个价格都合法、单调下降、止于最低价
        rng = np.random.default_rng(0)
        for _ in range(2000):
            tc = ("penny", "nonpenny")[rng.integers(2)]
            mid = float(rng.uniform(0.2, 12.0))
            half = float(rng.uniform(0.01, 1.5))
            floor = float(core.round_sell_up(rng.uniform(0.05, mid * 1.2), tc))
            o = PL.ladder(mid, max(mid - half, 0.0), mid + half, floor, tc)
            L = o["ladder"]
            self.assertTrue(all(abs(float(core.round_sell_up(x, tc)) - x) < 1e-9 for x in L), (tc, mid, floor, L))
            self.assertTrue(all(a > b - 1e-12 for a, b in zip(L, L[1:])))
            self.assertAlmostEqual(L[-1], o["limit_lowest"], places=9)
            self.assertGreaterEqual(o["limit_lowest"], floor - 1e-9)

    def test_ext_shocks(self):
        g = PL.ext_shocks(-0.0476)
        self.assertTrue(all(any(abs(x - y) < 1e-12 for x in g) for y in PL.SHOCKS))
        self.assertAlmostEqual(max(g), PL.EXT_TOP)
        self.assertTrue(all(x > -0.0476 for x in g if not any(abs(x - y) < 1e-12 for y in PL.SHOCKS)))
        self.assertIn(0.14, [round(x, 4) for x in g])
        self.assertEqual(sorted(g), g)
        # 停止价低于现价 20% 以下（±10% 口径多在 −40% 到 −50%）：表从 0.80 × 现价起，不延伸到停止价
        self.assertEqual(PL.EXT_FLOOR, -0.20)
        for sv in (-0.2436, -0.4307, -0.5134, -0.2030):
            g2 = [round(x, 4) for x in PL.ext_shocks(sv)]
            self.assertEqual(min(g2), -0.20, sv)
            self.assertNotIn(-0.22, g2)
            self.assertFalse(PL.stop_in_range(sv), sv)
        self.assertTrue(PL.stop_in_range(-0.0426))
        self.assertTrue(PL.stop_in_range(-0.20))
        self.assertFalse(PL.stop_in_range(float("nan")))
        g3 = [round(x, 4) for x in PL.ext_shocks(-0.0426)]                # 停止价在范围内：从停止价以上起（核心格照列）
        self.assertEqual(min(g3), -0.04)
        self.assertEqual(min(round(x, 4) for x in PL.ext_shocks(-0.13)), -0.12)
        self.assertEqual(min(round(x, 4) for x in PL.ext_shocks(float("nan"))), -0.04)   # 对照情景：没有停止价

    def test_cover_counts(self):
        # 用 positions.csv 的股数核对：下限向上取整、上限向下取整，二者都落在 20%–30%
        for sh, lo, hi in ((2800, 6, 8), (7364, 15, 22), (17398, 35, 52), (3805, 8, 11), (1360958, 2722, 4082)):
            c = PL.cover_counts(sh)
            self.assertEqual((c["n_lo"], c["n_hi"], c["fits"]), (lo, hi, True), sh)
            self.assertGreaterEqual(c["cov_lo"], 0.20)
            self.assertLessEqual(c["cov_hi"], 0.30)
        self.assertEqual(PL.cover_counts(1000)["n_lo"], 2)       # 恰好 20%：不多取
        c = PL.cover_counts(300)                                  # ⌈0.6⌉ = 1 张 = 33% > 30%：区间内无整数张数
        self.assertEqual((c["n_lo"], c["n_hi"], c["fits"]), (1, 0, False))
        self.assertFalse(PL.cover_counts(0)["fits"])

    def test_band_constant(self):
        """复核口径的常量与用户 2026-10-04 的决定一致，且在复核、计划、核对、用户口径表四处相同。"""
        from cc14.sell.recheck import synthesis as Y
        from cc14.sell import user_band as U
        from cc14.sell import verify_sell_doc as VSD
        for b in (PL.RC_BAND, Y.BAND, U.BAND, VSD.RC_BAND):
            self.assertEqual(b, USER_BAND)
        self.assertEqual(PL.rc_band(USER_BAND), "偏贵")
        self.assertEqual(PL.rc_band(USER_BAND - 1e-9), "合理")
        self.assertEqual(PL.rc_band(-USER_BAND), "偏便宜")

    def test_band_stop_closed_form(self):
        """用户 ±10% 口径的停止价：中点 × 1.1 以下的最高一分；停止价处不是偏贵、高一分偏贵；不受 0.5 倍现价的扫描下限限制；
        --pt、--ptmed 只替换分析师家族（两者折到估值口径后的中位数），合理中点 = 可得家族的中位数。"""
        VI = {"basis": "band", "ticker": "X", "rc": False, "S": 300.0, "S_quote": 300.0, "q2v": 1.0, "fair_mid": 120.0,
              "fams": {"peer": 140.0, "analyst": 290.0, "dcf": 60.0, "hist": 100.0}, "pt": 290.0, "pt_median": 290.0}
        self.assertAlmostEqual(PL.band_mid(VI), 120.0)
        st = PL.valuation_stop(VI)
        self.assertEqual(st["stop_lens"], PL.BAND_LENS)
        self.assertAlmostEqual(st["stop_px"], 131.99, places=9)              # 1.1 × 120 = 132.00 → 131.99
        self.assertLess(st["stop_px"], 0.5 * VI["S"])                           # 低于 0.5 倍现价也给出
        self.assertNotEqual(PL.verdict_at_price(VI, st["stop_px"]), "偏贵")
        self.assertEqual(PL.verdict_at_price(VI, 132.00), "偏贵")
        self.assertEqual(PL.rc_stop_at(120.0), 131.99)
        self.assertAlmostEqual(PL.rc_stop_at(100.004), 110.0, places=9)          # 110.0044 → 最高一分 110.00
        # --pt：分析师家族 = median(pt, ptmed)；降到 100 时家族 = 195，仍是最高的，中点不变；降到 0 时家族 = 145 → 中点 (100 + 140)/2
        self.assertAlmostEqual(PL.band_mid(VI, {"pt": 100.0}), 120.0)
        self.assertAlmostEqual(PL.band_fams(VI, {"pt": 0.0})["analyst"], 145.0)
        self.assertAlmostEqual(PL.band_mid(VI, {"pt": 0.0}), 120.0)
        self.assertAlmostEqual(PL.band_mid(VI, {"pt": 0.0, "ptmed": 80.0}), 80.0)      # 家族 40 → 40、60、100、140 → (60 + 100)/2
        d = PL.day_stop(VI, {"pt": 0.0, "ptmed": 80.0}, 110.0)
        self.assertAlmostEqual(d["fair_mid"], 80.0)
        self.assertAlmostEqual(d["stop_px"], 87.99, places=9)
        self.assertTrue(d["sell"])
        self.assertFalse(PL.day_stop(VI, {}, 131.99)["sell"])
        # 报价口径的目标价按 q2v 折到估值口径（TSM 的 ADR）
        VQ = {**VI, "q2v": 0.5}
        self.assertAlmostEqual(PL.band_fams(VQ, {"pt": 400.0, "ptmed": 400.0})["analyst"], 200.0)
        # 平均目标价使中点不变的区间
        lo, hi = PL.band_pt_fixed_range(VI)
        self.assertTrue(lo <= 0.0 and not np.isfinite(hi))

    def test_defer_open_rule(self):
        """规则 13：窗口内每个到期都被到期前（含）的已排定活动挡住，且活动后第一个交易日晚于该到期的顺延截止日 → 推迟开仓；
        任一到期仍有可下单日（活动早、活动在到期之后、或顺延截止日更晚）→ None，照常选约。"""
        # 合成日期都相对 PL.ASOF 推出（不依赖 ASOF 早于某个固定日历日）
        A = PL.ASOF
        ss = PL.SD.sessions()
        nxt = lambda d: ss[ss > d][0]  # noqa: E731
        e1, e2 = A + pd.Timedelta(days=42), A + pd.Timedelta(days=63)        # DTE 42、63：都在窗口内
        ed = A + pd.Timedelta(days=20)                                        # 财报在 e1 之前
        blk = A + pd.Timedelta(days=31)                                       # 已排定活动在 e1 之前、财报之后
        cu_want = lambda e, d: max(x for x in ss if x > A and (e - x).days >= PL.WIN_LO and (d is None or x < d))  # noqa: E731
        surf = lambda es: {"X": pd.DataFrame({"expiry": es, "dte": [(e - PL.ASOF).days for e in es], "quote_valid": [True] * len(es)})}  # noqa: E731
        ne = lambda d: pd.DataFrame({"next_date": [d], "confirmed": [True]}, index=["X"])  # noqa: E731
        ev = lambda d: pd.DataFrame({"ticker": ["X"], "type": ["investor_day"], "date": [pd.Timestamp(d)]})  # noqa: E731
        I = {"surf": surf([e1]), "ne": ne(PL.dstr(ed)), "evc": ev(blk)}
        self.assertGreater(nxt(blk), cu_want(e1, ed))                         # 前提：活动后第一个交易日晚于截止日
        d = PL.defer_open("X", I)
        self.assertIsNotNone(d)
        self.assertEqual(PL.dstr(d["block_through"]), PL.dstr(blk))
        self.assertEqual(PL.dstr(d["first_open"]), PL.dstr(nxt(blk)))
        self.assertEqual(PL.dstr(d["expiries"][0]["carry_until"]), PL.dstr(cu_want(e1, ed)))   # DTE ≥ 25 且早于财报
        early = nxt(A)                                                         # 活动后第一个交易日不晚于截止日：只暂停
        self.assertLessEqual(nxt(early), cu_want(e1, ed))
        self.assertIsNone(PL.defer_open("X", {**I, "evc": ev(early)}))
        self.assertIsNone(PL.defer_open("X", {**I, "evc": ev(e1 + pd.Timedelta(days=7))}))   # 活动在到期之后
        self.assertIsNone(PL.defer_open("X", {**I, "evc": ev(blk).iloc[:0]}))  # 没有活动
        # 两个到期：都跨财报时都在活动后第一个交易日之前截止 → 推迟；没有财报时 e2 的截止日晚于可开仓日 → 照常
        self.assertGreater(nxt(blk), cu_want(e2, ed))
        self.assertIsNotNone(PL.defer_open("X", {**I, "surf": surf([e1, e2])}))
        self.assertLessEqual(nxt(blk), cu_want(e2, None))
        self.assertIsNone(PL.defer_open("X", {**I, "surf": surf([e1, e2]), "ne": ne(float("nan"))}))
        # 推迟开仓的 recommendations.csv 行：状态、可开仓日与 P16 前提
        self.assertEqual(PL.DEFER_ST, "推迟开仓")
        self.assertEqual(PL.RCC_DEFER, f"推迟开仓参考（按 {PL.SD.d()} 推算）")

    def test_pick_strike_tiebreak(self):
        g = pd.DataFrame({"strike": [100.0, 110.0], "oi": [1000.0, 600.0], "spread_pct": [0.05, 0.05],
                          "rich_vp_mid": [1.0, 3.0], "halfspread_vp": [0.5, 0.5]})
        r, notes = PL.pick_strike(g, 1)
        self.assertEqual(r.strike, 110.0)       # 差 2.0 > 半价差 0.5，且 OI ≥ 一半
        g.loc[1, "rich_vp_mid"] = 1.3
        r, _ = PL.pick_strike(g, 1)
        self.assertEqual(r.strike, 100.0)       # 差 0.3 ≤ 0.5：保持 OI 最大
        g.loc[1, ["oi", "rich_vp_mid"]] = [400.0, 5.0]
        r, _ = PL.pick_strike(g, 1)
        self.assertEqual(r.strike, 100.0)       # OI 不到一半：不改选


# ================================================================== 输出核对
@unittest.skipUnless((OUT / "recommendations.csv").exists(), "plan 输出不存在")
class TestOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recs = pd.read_csv(OUT / "recommendations.csv", dtype={'ladder':str})
        cls.mg = pd.read_csv(OUT / "management.csv")
        cls.pr = pd.read_csv(OUT / "principles.csv")
        cls.sc = pd.read_csv(OUT / "schedule.csv")
        cls.pt = pd.read_csv(OUT / "price_table.csv")
        cls.man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        cls.md = (OUT / "PLAN.md").read_text(encoding="utf-8")
        cls.trig = pd.read_csv(OUT / "rerun_triggers.csv")
        cls.roll = pd.read_csv(OUT / "v5_rolling_stop.csv")
        cls.st = pd.read_csv(OUT / "stress.csv")
        cls.gt = pd.read_csv(OUT / "gates.csv")
        cls.I = PL.load_inputs()
        cls.comp = pd.read_csv(PL.VAL / "composite.csv").set_index("ticker")
        cls.pos = pd.read_csv(PL.SD.REFRESH / "positions.csv").set_index("ticker")
        cls.ub = pd.read_csv(PL.USER_BAND_CSV).set_index("ticker")
        cls.rex = pd.read_csv(OUT / "reprice_examples.csv")
        cls.main = cls.recs[cls.recs.scenario == PL.SCEN_MAIN]
        cls.legs = cls.recs[cls.recs.status == "推荐"]

    def test_all_18_names_everywhere(self):
        self.assertEqual(set(self.main.ticker), set(PL.TICKERS))
        self.assertEqual(sorted(self.mg.ticker), sorted(PL.TICKERS))
        for t in PL.TICKERS:
            self.assertIn(f"{t}", self.md)

    def rc_exp(self):
        """复核后偏贵：按 recheck.csv 四个家族合理价的中位数独立重算用户口径（USER_BAND）结论，本项综合不是偏贵、有持股。"""
        rc = pd.read_csv(PL.RECHECK).set_index("ticker")
        out = []
        for t in PL.TICKERS:
            if t not in rc.index:
                continue
            fm = float(np.median([rc.loc[t, c] for c in ("fam_peer_fair", "fam_analyst_fair", "fam_mktdcf_fair", "fam_hist_fair")]))
            if rc.loc[t, "price"] / fm - 1 >= USER_BAND and self.comp.loc[t, "verdict"] != "偏贵" and int(self.pos.loc[t, "shares_13f"]) > 0:
                out.append(t)
        return out

    def defer_exp(self, names):
        """规则 13 的独立重算：本期 ASOF 曲面窗口内（DTE、报价有效）的每个到期，到期前（含）最早的已排定活动之后第一个交易日
        都晚于该到期的顺延截止日（DTE 不低于窗口下限、且早于到期前的下一次财报的最后一个交易日）。"""
        ev = pd.read_csv(PL.SD.REFRESH / "event_calendar.csv", parse_dates=["date"])
        ne = pd.read_csv(PL.DAT / "next_earnings.csv").set_index("ticker")
        ss = list(PL.SD.sessions())
        out = {}
        for t in names:
            s = pd.read_csv(PL.OPT / f"surface_{t}.csv", parse_dates=["expiry"])
            exps = sorted(set(s[(s.dte >= PL.WIN_LO) & (s.dte <= PL.WIN_HI) & s.quote_valid.astype(bool)].expiry))
            ed = pd.Timestamp(ne.loc[t, "next_date"]) if pd.notna(ne.loc[t, "next_date"]) else None
            fos = []
            for e in exps:
                b = ev[(ev.ticker == t) & ev.type.isin(["investor_day", "lockup_release"]) & (ev.date > PL.ASOF) & (ev.date <= e)]
                if b.empty:
                    break
                fo = next(x for x in ss if x > b.date.min())
                ok = [x for x in ss if x > PL.ASOF and (e - x).days >= PL.WIN_LO and (ed is None or not (PL.ASOF < ed <= e) or x < ed)]
                if ok and fo <= ok[-1]:
                    break
                fos.append(fo)
            else:
                if exps:
                    out[t] = min(fos)
        return out

    def test_sell_list_matches_valuation(self):
        """卖出名单 = 用户 ±10% 口径偏贵且有持股（user_band.csv 独立重算）；结论来源：复核后偏贵（复核偏贵、规格综合不是偏贵）、
        本项估值（规格综合偏贵）、用户口径偏贵（其余）；推迟开仓按规则 13 独立重算。"""
        rcx = self.rc_exp()
        if WEEK_1002:
            self.assertEqual(rcx, ["FORM", "ENTG"])
        exp = [t for t in PL.TICKERS if band_lab(self.ub.loc[t, "price_val"] / self.ub.loc[t, "fair_mid"] - 1) == "偏贵"
               and int(self.pos.loc[t, "shares_13f"]) > 0]
        self.assertTrue(set(rcx) <= set(exp))
        dfr = self.defer_exp(exp)
        if WEEK_1002:
            self.assertEqual(sorted(dfr), ["ENTG"])
        reviewed=PL.SD.TRANSACTION_REVIEW
        gate=json.loads(reviewed.read_text()).get('execution_gate',{}) if reviewed.exists() else {}
        blocked={gate['ticker']} if gate.get('block_new_calls') else set()
        got = sorted(set(self.main[self.main.status == "推荐"].ticker))
        self.assertEqual(got, sorted(t for t in exp if t not in dfr and t not in blocked))
        self.assertEqual(self.man["sell_list"], exp)
        self.assertEqual(self.man["sell_with_legs"], [t for t in exp if t not in dfr and t not in blocked])
        self.assertTrue(self.legs[self.legs.ticker.isin(blocked)].empty)
        self.assertEqual(sorted(self.man["deferred_open"]), sorted(dfr))
        self.assertEqual({t: s for t, s in self.man["sell_src"].items() if s == PL.SRC_RC}, {t: PL.SRC_RC for t in rcx})
        src = lambda t: PL.SRC_RC if t in rcx else (PL.SRC_MAIN if self.comp.loc[t, "verdict"] == "偏贵" else PL.SRC_BAND)  # noqa: E731
        self.assertEqual(self.man["sell_src"], {t: src(t) for t in exp})
        m = self.main[self.main.status.isin(["推荐", PL.DEFER_ST, '交易事件未计价，暂停开仓'])]
        for t in exp:
            q = m[m.ticker == t]
            expected='交易事件未计价，暂停开仓' if t in blocked else PL.DEFER_ST if t in dfr else '推荐'
            self.assertEqual(set(q.status), {expected}, t)
            self.assertEqual(set(q.verdict_src), {src(t)}, t)
            self.assertEqual(set(q.verdict), {"偏贵"}, t)
        for t, fo in dfr.items():
            q = self.main[self.main.ticker == t].iloc[0]
            self.assertEqual(q.first_open, PL.dstr(fo))
            self.assertTrue(pd.isna(q.contract))
            for k in (q.first_open, "P16", "重跑数据、期权、估值、复核与本计划", "recheck_conditional.csv"):
                self.assertIn(k, q.reason)
        for t in PL.TICKERS:
            if t not in exp:
                r = self.main[self.main.ticker == t]
                self.assertEqual(list(r.status), ["本期不卖新 call"])
                self.assertTrue(isinstance(r.reason.iloc[0], str) and len(r.reason.iloc[0]) > 0)

    def test_sell_list_equals_band(self):
        """卖出名单（含推迟开仓的 ENTG）= 用户 ±10% 口径偏贵且有 13F 持股的名字（独立按 user_band.csv 的 fair_mid 重算）；
        不一致时 check_sell_list 报错，不悄悄改名单。"""
        band = [t for t in PL.TICKERS if self.ub.loc[t, "price_val"] / self.ub.loc[t, "fair_mid"] - 1 >= USER_BAND
                and int(self.pos.loc[t, "shares_13f"]) > 0]
        self.assertEqual(self.man["sell_list"], band)
        if WEEK_1002:
            self.assertIn("ENTG", band)
            self.assertNotIn("MXL", band)                                 # 偏贵但 13F 无持股
            self.assertEqual(self.ub.loc["MXL", "verdict"], "偏贵")
        for t in PL.TICKERS:                                              # 偏贵但 13F 无持股的不在名单里
            if self.ub.loc[t, "verdict"] == "偏贵" and int(self.pos.loc[t, "shares_13f"]) == 0:
                self.assertNotIn(t, band, t)
        self.assertEqual(self.man["user_band"]["band_sell_names"], band)
        PL.check_sell_list(self.I, band)                                  # 一致：不报错
        for t in band:                                                    # 少了任何一个名字（含推迟开仓的）→ 报错
            with self.assertRaises(ValueError):
                PL.check_sell_list(self.I, [x for x in band if x != t])
        extra = [t for t in PL.TICKERS if t not in band]
        if extra:
            with self.assertRaises(ValueError):
                PL.check_sell_list(self.I, band + extra[:1])
        held = [t for t in extra if int(self.pos.loc[t, "shares_13f"]) > 0]
        if held:
            ub2 = self.I["ub"].copy()
            ub2.loc[held[0], "verdict"] = "偏贵"                          # 口径表多出一个偏贵且有持股的名字 → 报错
            with self.assertRaises(ValueError):
                PL.check_sell_list({**self.I, "ub": ub2}, band)

    def test_leg_constraints(self):
        for _, x in self.legs.iterrows():
            self.assertGreaterEqual(x.strike, x.S - 1e-9, x.contract)
            self.assertGreaterEqual(x.strike + x.bid, x.anchor - 1e-6, x.contract)
            self.assertTrue(PL.WIN_LO <= x.dte <= PL.WIN_HI, x.contract)
            self.assertLessEqual(x.contracts_30, math.floor(PL.CAP_FRAC * x.oi), x.contract)
            self.assertLessEqual(x.spread_pct, PL.SPREAD_MAX_CAND + 1e-12)
            tier = [t for t in PL.TIERS if t[0] == x.tier][0]
            self.assertTrue((x.delta >= tier[2] if tier[4] else x.delta > tier[2]) and x.delta <= tier[3], x.contract)
            self.assertGreaterEqual(x.limit_lowest, x.floor - 1e-9)
            self.assertGreaterEqual(x.limit_start, x.limit_lowest - 1e-9)
            for p in (x.limit_start, x.limit_lowest, x.floor):
                self.assertAlmostEqual(float(core.round_sell_up(p, x.tick_class)), p, places=6)
            self.assertAlmostEqual(x.fair_A, x.fair_A_recomputed, places=8)

    def test_allocation_sums(self):
        for (sc, t), g in self.legs.groupby(["scenario", "ticker"]):
            self.assertEqual(int(g.contracts_20.sum()) + int(g.gap20_name.iloc[0]), int(g.n20_total.iloc[0]))
            self.assertEqual(int(g.contracts_30.sum()) + int(g.gap30_name.iloc[0]), int(g.n30_total.iloc[0]))
            sh = int(self.pos.loc[t, "shares_13f"])
            self.assertEqual(int(g.n20_total.iloc[0]), math.ceil(0.20 * sh / 100 - 1e-9))
            self.assertEqual(int(g.n30_total.iloc[0]), math.floor(0.30 * sh / 100 + 1e-9))
            self.assertGreaterEqual(int(g.n20_total.iloc[0]) * 100 / sh, 0.20 - 1e-12)     # 下限不低于 20%
            self.assertLessEqual(int(g.n30_total.iloc[0]) * 100 / sh, 0.30 + 1e-12)        # 上限不高于 30%
            self.assertAlmostEqual(float(g.cover20_actual.iloc[0]), int(g.n20_total.iloc[0]) * 100 / sh, places=12)
            self.assertLessEqual(len(g), len(PL.TIERS))
            self.assertEqual(g.contract.nunique(), len(g))
            if len(g) > 1:
                self.assertTrue((g.contracts_30 <= math.floor(PL.MAX_LEG_SHARE * g.n30_total.iloc[0])).all())

    def test_price_table(self):
        mg = self.mg.set_index("ticker")
        for _, x in self.legs.iterrows():
            g = self.pt[(self.pt.contract == x.contract) & (self.pt.scenario == x.scenario)]
            core_ = g[g.grid == "核心"]
            self.assertEqual(sorted(round(v, 4) for v in core_.shock), sorted(PL.SHOCKS), x.contract)
            self.assertEqual(g.shock.round(6).nunique(), len(g), x.contract)         # 每个冲击一行
            self.assertAlmostEqual(float(g.shock.max()), PL.EXT_TOP, places=9)
            z = g[np.isclose(g.shock, 0.0)].iloc[0]
            self.assertAlmostEqual(z.floor_tick, x.floor, places=6)
            self.assertAlmostEqual(z.mid_model, x.mid, delta=1e-6 * max(1.0, x.mid))
            gs = g.sort_values("shock")
            self.assertTrue(np.all(np.diff(gs.floor_calc.values) >= -1e-9))   # 底价随 S 单调不减
            self.assertTrue(np.all(np.diff(gs.fair_A.values) >= -1e-9))
            for _, y in g.iterrows():
                for col in ("floor_calc", "start_calc", "lowest_calc"):
                    self.assertAlmostEqual(float(core.round_sell_up(y[col], x.tick_class)), y[col], places=6)
            if x.scenario == PL.SCEN_MAIN:
                stop = float(mg.loc[x.ticker, "valuation_stop_px"])
                # 停止价在估值口径，表的现价在报价口径（TSM 的 ADR）：q2v = 估值口径 ÷ 报价口径
                q2v = float(self.ub.loc[x.ticker, "price_val"]) / float(self.ub.loc[x.ticker, "price_quote"])
                self.assertAlmostEqual(x.S * q2v, float(self.ub.loc[x.ticker, "price_val"]), delta=1e-6 * x.S)
                lo = max(stop / (x.S * q2v) - 1, PL.EXT_FLOOR)                  # 表的下端 = max(停止价, 0.80 × 现价)
                sc = g[g.is_stop_col.astype(bool)]
                inr = stop / x.S - 1 >= PL.EXT_FLOOR - 1e-12
                self.assertEqual(len(sc), 1 if inr else 0, x.contract)           # 停止价在范围内才列停止格
                self.assertTrue((g.stop_in_range.astype(bool) == inr).all())
                self.assertTrue(np.allclose(g.range_lo.astype(float), lo))
                if inr:
                    self.assertAlmostEqual(float(sc.S_shock.iloc[0]) * q2v, stop, places=6)
                    self.assertTrue(bool(sc.stop_triggered.iloc[0]))
                ext = g[g.grid == "扩展"]
                self.assertTrue((ext.shock >= lo - 1e-9).all(), x.contract)
                self.assertTrue((ext.S_shock * q2v > stop).all(), x.contract)
                self.assertAlmostEqual(float(g.shock.min()), min(math.ceil(round(lo / PL.EXT_STEP, 9)) * PL.EXT_STEP, min(PL.SHOCKS))
                                       if not inr else min(lo, min(PL.SHOCKS)), delta=1e-7, msg=x.contract)  # 链价到美分与日线浮点差
                steps = np.round((ext.S_shock / x.S - 1) / PL.EXT_STEP, 6)
                self.assertTrue(np.allclose(steps, np.round(steps)) or np.isclose(ext.shock, PL.EXT_TOP).any())
            live = g[~g.stop_triggered.astype(bool) & ~g.itm.astype(bool)]
            self.assertEqual(bool(x.floor_below_bid_ext), bool(len(live)) and bool((live.floor_calc <= live.bid_model + 1e-9).all()))
            self.assertAlmostEqual(float(x.iv_tol_min_vp), float(live.iv_tol_vp.min()), places=9)
            want = bool(x.floor_below_bid_ext) and x.iv_tol_min_vp >= PL.IV_TOL_BUF and (
                not np.isfinite(x.iv_tol_min_last_vp) or x.iv_tol_min_last_vp >= PL.IV_TOL_BUF)
            self.assertEqual(bool(x.price_exempt), bool(want), x.contract)
            # 免跑还要求停止价不随每天变的输入移动：用户 ±10% 口径下没有这类输入（规格综合的 V4、V5 只作参考）
            if x.scenario != PL.SCEN_MAIN:                                  # 对照情景不在 --reprice 范围内
                self.assertTrue(pd.isna(x.stop_moves), x.contract)
                self.assertEqual(bool(x.reprice_exempt), bool(want), x.contract)
                continue
            self.assertFalse(bool(x.stop_moves), x.contract)
            self.assertEqual(bool(x.reprice_exempt), bool(want), x.contract)

    def test_iv_tolerance(self):
        """IV 下降容忍度：把合约 IV 降低容忍度后，估计 bid（Black-76 − 本期 ASOF 半价差）正好等于底价；符号与"底价不高于 bid"一致。"""
        s_all = {t: self.I["surf"][t].set_index("contract") for t in set(self.legs.ticker)}
        n = 0
        for _, y in self.pt.iterrows():
            self.assertEqual(y.iv_tol_vp >= -1e-9, bool(y.floor_le_bid) or abs(y.floor_calc - y.bid_model) < 1e-9, (y.contract, y.shock))
            r_ = s_all[y.ticker].loc[y.contract]
            T = core.year_frac(PL.ASOF, pd.Timestamp(r_.expiry))
            iv = float(r_.iv_K) - y.iv_tol_vp / 100.0
            if iv <= 0.01:
                continue
            with PL.SD.use_refresh():
                rr = PL.SD.rate(PL.ASOF)
            half = 0.5 * (float(r_.ask) - float(r_.bid))
            b = float(core.black_price(float(r_.F) * y.S_shock / float(r_.S), float(r_.strike), T, rr, iv)) - half
            self.assertAlmostEqual(b, y.floor_calc, delta=1e-6 * max(1.0, y.floor_calc), msg=(y.contract, y.shock))
            n += 1
        self.assertGreater(n, 100)
        self.assertNotIn("不必为底价重算", self.md)
        self.assertIn(f"不沿用 {PL.SD.d()} 的底价", self.md)

    def test_price_table_respects_valuation_stop(self):
        # 主情景：五项逐价重算不再偏贵的格子不得标"可挂"，也不给起点与底价
        main = self.pt[self.pt.scenario == PL.SCEN_MAIN]
        self.assertTrue({"verdict_at_shock", "stop_triggered"} <= set(main.columns))
        mg = self.mg.set_index("ticker")
        VI = {t: PL.vbasis(self.I, t) for t in set(main.ticker)}
        for _, y in main.iterrows():
            q2v = float(VI[y.ticker].get("q2v", 1.0))                       # 表的现价是报价口径，判定在估值口径（TSM 的 ADR）
            v = PL.verdict_at_price(VI[y.ticker], float(y.S_shock) * q2v)
            self.assertEqual(y.verdict_at_shock, v, (y.contract, y.shock))
            self.assertEqual(bool(y.stop_triggered), v != "偏贵", (y.contract, y.shock))
            stop = float(mg.loc[y.ticker, "valuation_stop_px"])
            self.assertEqual(bool(y.stop_triggered), float(y.S_shock) * q2v <= stop + 1e-9, (y.contract, y.shock))
            if bool(y.stop_triggered):
                self.assertEqual(y.fill_status, PL.STOP_TXT)
                self.assertTrue(np.isnan(y.limit_start) and np.isnan(y.floor_tick))
        self.assertFalse(bool(main[np.isclose(main.shock, 0.0)].stop_triggered.any()))   # 现价本身是偏贵
        for _, x in self.legs[self.legs.scenario == PL.SCEN_MAIN].iterrows():
            for sh, key in ((-0.04, "m4"), (-0.02, "m2")):
                y = main[(main.contract == x.contract) & np.isclose(main.shock, sh)].iloc[0]
                self.assertEqual(bool(x[f"stop_{key}"]), bool(y.stop_triggered))
        self.assertIn("且高于该名字当天的估值停止价才下单", self.md)

    def test_user_scenario_anchor(self):
        # 用户口径合理区间 [0.85F, 1.15F]，锚 = 上沿 1.15F 的上界 = 09-25 价
        u = self.legs[self.legs.scenario == PL.SCEN_USER]
        for t, g in u.groupby("ticker"):
            px = float(self.comp.loc[t, "user_px_0925"])
            self.assertTrue(np.allclose(g.anchor.astype(float), px), t)
            self.assertTrue((g.anchor_src == PL.USER_ANCHOR_SRC).all(), t)
            self.assertTrue(((g.strike + g.bid) >= px - 1e-9).all(), t)
        self.assertIn("user_scenario_anchor", self.man)

    def test_schedule_lower_phase_reaches_20pct(self):
        # 每个名字"到下限"阶段完成后的累计覆盖不低于 20%（容量缺口为 0 时）
        lg = self.legs[self.legs.scenario == PL.SCEN_MAIN]
        for t, g in lg.groupby("ticker"):
            if int(g.gap20_name.iloc[0]) > 0:
                continue
            s = self.sc[(self.sc.ticker == t) & self.sc.phase.str.startswith("到下限")]
            if len(s) and int(s.qty.sum()) >= int(g.contracts_20.sum()):
                self.assertGreaterEqual(float(s.cum_cover_name.max()), 0.20 - 1e-12, t)

    def test_crossing_review(self):
        xr = self.man["expiry_review"]
        for t in self.man["sell_list"]:
            if t in self.man["deferred_open"]:
                self.assertEqual(xr[t]["choice"], PL.DEFER_ST)
                continue
            self.assertIn(t, xr)
            ex = xr[t]["expiries"]["all"]
            got = self.legs[(self.legs.scenario == PL.SCEN_MAIN) & (self.legs.ticker == t)]
            if xr[t]["choice"] == "主选" and xr[t].get("alt"):
                al, mn = xr[t]["alt"], xr[t]["main"]
                self.assertTrue(al.get("gap20", 1) > 0 or al["rich_w"] < mn["rich_w"], t)   # 不改用替代须有理由
            for _, x in got.iterrows():
                self.assertEqual(bool(x.cross_earnings), ex[x.expiry], x.contract)
                if not bool(x.cross_earnings):
                    self.assertEqual(float(x.floor_jump_usd), 0.0)
                else:
                    self.assertGreater(float(x.floor_jump_usd), 0.0, x.contract)
        p05 = self.pr.set_index("id").loc["P05"]
        for t in self.man["sell_with_legs"]:
            self.assertIn(t, p05.today_chain)
        self.assertIn("CC−LMT", p05.how_used)
        for t in self.man["sell_with_legs"]:
            if xr[t].get("alt"):
                self.assertIn(f"{t}（下限", p05.how_used)

    def test_schedule(self):
        days = [d.strftime("%Y-%m-%d") for d in PL.sessions_after(PL.ASOF, PL.N_DAYS)]
        self.assertTrue(set(self.sc.date) <= set(days))
        lg = self.legs[self.legs.scenario == PL.SCEN_MAIN].set_index("contract")
        for c, g in self.sc.groupby("contract"):
            g = g.sort_values("date")
            x = lg.loc[c]
            self.assertLessEqual(int(g.qty.sum()), int(x.contracts_30))
            self.assertTrue((g.qty <= x.daily_cap).all())
            # 逐腿规则独立重排：本阶段按本腿自己的累计
            done = 0
            for _, y in g.iterrows():
                if y.phase == "暂停":
                    self.assertEqual(int(y.qty), 0)
                    continue
                first = done < int(x.contracts_20)
                self.assertEqual(y.phase, "到下限" if first else "下限到上限", (c, y.date))
                q = max(0, min(int(x.daily_cap), (int(x.contracts_20) if first else int(x.contracts_30)) - done))
                self.assertEqual(int(y.qty), q, (c, y.date))
                done += q
                self.assertEqual(int(y.cum_qty), done)
            self.assertEqual(bool(g.conditional.iloc[0]), str(x.fill_status).startswith("底价高于 ask"))
        for (t, d), g in self.sc.groupby(["ticker", "date"]):
            sh = int(self.pos.loc[t, "shares_13f"])
            last = self.sc[(self.sc.ticker == t) & (self.sc.date <= d)].groupby("contract").cum_qty.max()
            cond = self.sc[self.sc.ticker == t].groupby("contract").conditional.first()
            self.assertAlmostEqual(float(g.cum_cover_name.iloc[0]), last.sum() * 100 / sh, places=9)
            self.assertAlmostEqual(float(g.cum_cover_fillable.iloc[0]), last[~cond.loc[last.index].astype(bool)].sum() * 100 / sh, places=9)
        ev = pd.read_csv(PL.SD.REFRESH / "event_calendar.csv", parse_dates=["date"])
        blk = ev[ev.type.isin(PL.BLOCK_EVENT_TYPES) & (ev.date > PL.ASOF)]
        for _, e in blk.iterrows():
            q = self.sc[(self.sc.ticker == e.ticker) & (pd.to_datetime(self.sc.date) <= e.date)]
            self.assertEqual(int(q.qty.sum()), 0, f"{e.ticker} {e.date}")
        for t, g in self.sc.groupby("ticker"):
            cu = pd.Timestamp(g.carry_until.iloc[0])
            e = pd.Timestamp(lg[lg.ticker == t].expiry.max())
            self.assertGreaterEqual((e - cu).days, PL.WIN_LO, t)

    def test_principles(self):
        self.assertGreaterEqual(len(self.pr), 12)
        for _, p in self.pr.iterrows():
            self.assertTrue(re.search(r"\d", str(p.evidence_number)), p.id)
            self.assertTrue(len(str(p.evidence_source)) > 0, p.id)

    def test_management_rules(self):
        m = self.mg.set_index("ticker")
        for t in self.man["sell_with_legs"]:
            self.assertEqual(m.loc[t, "action"], "卖备兑 call")
            self.assertTrue(isinstance(m.loc[t, "recycle_thr"], str) and "≤" in m.loc[t, "recycle_thr"])
        for t, d in self.man["deferred_open"].items():
            self.assertEqual(m.loc[t, "action"], f"{PL.DEFER_ST}（{d['first_open']} 起）")
            self.assertTrue(np.isfinite(float(m.loc[t, "valuation_stop_px"])))           # 停止价照常给出
            self.assertIn("P16", m.loc[t, "event_rule"])
        for _, x in self.legs.iterrows():
            self.assertLessEqual(x.recycle_thr, PL.RECYCLE_FRAC * x.limit_start + 1e-9)
            self.assertEqual(bool(x.recycle_ok), bool(x.recycle_cost < x.recycle_thr))
        self.assertIn("lockup", m.columns)
        for t in self.man["sell_list"]:
            rule = str(m.loc[t, "valuation_stop_rule"])
            self.assertNotIn("价格单独翻不动", rule)
            adr = abs(float(self.ub.loc[t, "price_quote"]) - float(self.ub.loc[t, "price_val"])) > 1e-9
            short = "估值口径现价" if adr else "现价"                                   # 有 ADR 溢价时按估值口径（TSM）
            self.assertTrue(rule.startswith(f"{short}不高于 {PL.num(float(m.loc[t, 'valuation_stop_px']), 2)} → 停止卖新的（你的 ±10% 口径：{short} ÷ 合理中点 "
                                            f"{PL.num(float(self.ub.loc[t, 'fair_mid']), 2)} − 1 降到 10% 以下"), t)
            if adr:
                self.assertIn("不能直接除合理中点", rule, t)
            for k in (f"--pt {t}=", f"--ptmed {t}=", "user_band.py", "申报"):
                self.assertIn(k, rule, (t, k))
            self.assertNotIn("1.4 × 200 日均线", rule)
            self.assertTrue(str(m.loc[t, "spec_stop_rule"]).startswith("参考"), t)
        ev = pd.read_csv(PL.SD.REFRESH / "event_calendar.csv", parse_dates=["date"])
        if ((ev.ticker == "CBRS") & (ev.type == "lockup_release") & (ev.date > PL.ASOF)).any():   # 期内还有 CBRS 解禁时
            self.assertTrue(isinstance(m.loc["CBRS", "lockup"], str) and len(m.loc["CBRS", "lockup"]) > 0)

    def test_nosell_rule_not_readable_as_sellable(self):
        """不卖名字的 valuation_stop_rule 与 rerun_triggers 价格行：写明用哪个现价（user_band.csv 的 price_val）；有 ADR 溢价时
        另给报价口径（与 S 列同口径）的等价门槛，且 S 列低于它。用户口径不是偏贵的名字，规则不能读成今天可卖。"""
        m = self.mg.set_index("ticker")
        sold = set(self.man["sell_list"])
        n_adr = 0
        for t in PL.TICKERS:
            if t in sold:
                continue
            u, x = self.ub.loc[t], m.loc[t]
            rule = str(x.valuation_stop_rule)
            Sv, Sq, fm = float(u.price_val), float(u.price_quote), float(u.fair_mid)
            q2v = Sv / Sq
            adr = abs(Sq - Sv) > 1e-9
            flip = round(PL.rc_stop_at(fm) + 0.01, 2)
            self.assertAlmostEqual(float(x.band_S_val), Sv, places=6, msg=t)
            self.assertAlmostEqual(float(x.band_flip_px), flip, places=6, msg=t)
            self.assertGreaterEqual(flip, fm * (1 + USER_BAND) - 1e-9, t)
            self.assertLess(flip - 0.01, fm * (1 + USER_BAND), t)
            fq = float(x.band_flip_px_quote)
            self.assertAlmostEqual(float(x.S), Sq, places=6, msg=t)       # S 列是报价口径
            self.assertTrue(rule.startswith(f"本期不卖：{PL.SD.d()} "), t)
            self.assertIn(f"不低于 {PL.num(flip, 2)}", rule, t)
            if adr:
                n_adr += 1
                self.assertEqual(x.band_px_basis, PL.BAND_PX_VAL, t)
                self.assertIn("不含 ADR 溢价", rule, t)
                self.assertIn(f"ADR 报价 ≥ {PL.num(fq, 2)}", rule, t)
                self.assertGreaterEqual(fq * q2v, flip - 1e-9, t)           # 报价 ≥ fq ⇒ 估值口径 ≥ flip
                self.assertLess((fq - 0.01) * q2v, flip, t)                  # 最低的一分
                tr = self.trig[(self.trig.ticker == t) & (self.trig.kind == "价格") & self.trig.governs.astype(bool)].iloc[0]
                self.assertIn("不含 ADR 溢价", tr.input, t)
                self.assertIn(f"ADR 报价 ≥ {PL.num(fq, 2)}", tr.note, t)
            else:
                self.assertEqual(x.band_px_basis, PL.BAND_PX_QUOTE, t)
                self.assertAlmostEqual(fq, flip, places=6, msg=t)
            if x.verdict_band != "偏贵":
                # 用 S 列（IB 报价）对报价口径门槛读，结论与 verdict_band 一致：不可卖
                self.assertLess(Sq, fq, t)
                self.assertLess(Sv, flip, t)
                self.assertIn(f"，{x.verdict_band}。", rule, t)
                self.assertIn("且有持股时才偏贵可卖", rule, t)
            else:
                self.assertEqual(int(self.pos.loc[t, "shares_13f"]), 0, t)
                self.assertIn("13F 无持股，不能卖备兑 call", rule, t)
        self.assertEqual(n_adr, sum(abs(float(self.ub.loc[t, "price_quote"]) - float(self.ub.loc[t, "price_val"])) > 1e-9
                                    for t in PL.TICKERS if t not in sold))      # 不卖的 ADR 名字（TSM 不卖时）都核对到
        # recommendations.csv 不卖行的理由同样写明口径与报价口径门槛
        nr = self.recs[(self.recs.scenario == PL.SCEN_MAIN) & (self.recs.status == "本期不卖新 call")].set_index("ticker")
        for t in nr.index:
            x = m.loc[t]
            self.assertIn(f"{x.band_px_basis} {PL.num(float(x.band_S_val), 2)} ÷ 合理中点", nr.loc[t, "reason"], t)
            if x.band_px_basis == PL.BAND_PX_VAL:
                self.assertIn(f"约合 ADR 报价不低于 {PL.num(float(x.band_flip_px_quote), 2)}", nr.loc[t, "reason"], t)

    def test_quote_px_rounding(self):
        VI = {"S": 80.0, "S_quote": 100.0, "q2v": 0.8, "fair_mid": 70.0}
        self.assertEqual(PL.quote_px(VI, 80.004, "≥"), 100.01)
        self.assertEqual(PL.quote_px(VI, 80.004, "≤"), 100.0)
        self.assertEqual(PL.quote_px(VI, 80.0, "≥"), 100.0)
        b = PL.band_px_basis(VI)
        self.assertTrue(b["adr"])
        self.assertEqual(b["flip"], 77.0)
        self.assertEqual(b["flip_quote"], 96.25)
        self.assertEqual(PL.band_quote_note({**VI, "S_quote": 80.0, "q2v": 1.0}, 77.0, "≥"), "")

    def test_valuation_stop_consistent(self):
        """规格五项（参考）：现价下复现估值阶段的五项与综合；参考停止价不偏贵、高一分偏贵，与核对脚本的独立逐分扫描一致。"""
        from cc14.sell import verify_sell_doc as VSD
        mg = self.mg.set_index("ticker")
        for t in PL.TICKERS:
            if abs(float(self.comp.loc[t, "quote_over_val"]) - 1) > 1e-12:
                continue
            VI = PL.val_inputs(self.I, t)
            L, c = PL.lenses_at(VI, VI["S"])
            self.assertEqual(c, self.comp.loc[t, "verdict"], t)
            self.assertEqual(L, [self.comp.loc[t, k] for k in ("V1", "V2", "V3", "V4", "V5")], t)
        for t in self.man["sell_list"]:
            if abs(float(self.comp.loc[t, "quote_over_val"]) - 1) > 1e-12:   # ADR（TSM）：规格五项逐价不适用，没有参考停止价
                self.assertTrue(np.isnan(float(mg.loc[t, "spec_stop_px"])), t)
                continue
            VI = PL.val_inputs(self.I, t)
            st = PL.valuation_stop(VI)
            if self.comp.loc[t, "verdict"] != "偏贵":                       # 规格综合不是偏贵（复核后偏贵、用户口径偏贵）：没有参考停止价
                self.assertTrue(np.isnan(float(mg.loc[t, "spec_stop_px"])), t)
                self.assertEqual(mg.loc[t, "spec_off_date"], PL.dstr(PL.ASOF))
                continue
            self.assertAlmostEqual(st["stop_px"], float(mg.loc[t, "spec_stop_px"]), places=6)
            self.assertEqual(st["stop_lens"], mg.loc[t, "spec_stop_lens"])
            self.assertNotEqual(PL.verdict_at_price(VI, st["stop_px"]), "偏贵")
            self.assertEqual(PL.verdict_at_price(VI, round(st["stop_px"] + 0.01, 2)), "偏贵")
            ind = VSD.spec_scan(t)                                          # 核对脚本的规格五项独立逐分扫描（vstop_scan 现为用户口径）
            self.assertAlmostEqual(ind["stop_px"], st["stop_px"], places=6, msg=t)

    def test_spec_start_price_independently_scanned(self):
        """当前规格未偏贵的名字：二分求得的上行首次偏贵价须与逐分核查一致。"""
        from cc14.sell import verify_sell_doc as VSD
        for t in PL.TICKERS:
            if abs(float(self.comp.loc[t, "quote_over_val"]) - 1) > 1e-12 or self.comp.loc[t, "verdict"] == "偏贵":
                continue
            VI = PL.val_inputs(self.I, t)
            up = PL.start_price_up(VI)
            r = VSD.spec_scan(t)
            with self.subTest(ticker=t):
                if np.isfinite(up):
                    self.assertAlmostEqual(up, r["stop_px"] + .01, places=6)
                    self.assertEqual(PL.lenses_at(VI, up)[1], "偏贵")
                    self.assertNotEqual(PL.lenses_at(VI, round(up - .01, 2))[1], "偏贵")
                else:
                    self.assertTrue(math.isnan(r["stop_px"]))

    def test_band_stops_govern_all_sold(self):
        """用户 2026-10-04：所有卖出名字（含推迟开仓的）的停止价 = user_band.csv 的 band_stop_px = rc_stop_at(fair_mid)，
        按 fair_mid 独立重算（现价 ÷ 中点 − 1 低于 10% 的最高一分）；决定项是用户口径；规格综合只在参考列。"""
        mg = self.mg.set_index("ticker")
        stop_at = STOP_AT
        over = [t for t in PL.TICKERS if self.ub.loc[t, "verdict"] == "偏贵"]
        self.assertEqual(over, [t for t in PL.TICKERS if band_lab(self.ub.loc[t, "price_val"] / self.ub.loc[t, "fair_mid"] - 1) == "偏贵"])
        if WEEK_1002:
            self.assertEqual(over, [t for t in PL.TICKERS if t in {"INTC", "LITE", "MRVL", "AXTI", "BE", "FORM", "ENTG", "MXL"}])
            w1002 = {"INTC": 67.94, "LITE": 595.40, "MRVL": 132.50, "AXTI": 68.44, "BE": 149.51, "FORM": 99.13, "ENTG": 159.38, "MXL": 54.60}
            for t in over:
                self.assertAlmostEqual(float(self.ub.loc[t, "band_stop_px"]), w1002[t], places=9, msg=t)
        want = {t: stop_at(float(self.ub.loc[t, "fair_mid"])) for t in over}   # 按 fair_mid 独立重算
        for t in over:
            self.assertAlmostEqual(float(self.ub.loc[t, "band_stop_px"]), want[t], places=9, msg=t)
            self.assertAlmostEqual(stop_at(float(self.ub.loc[t, "fair_mid"])), want[t], places=9, msg=t)
        for t in self.man["sell_list"]:
            fm = float(self.ub.loc[t, "fair_mid"])
            px = float(mg.loc[t, "valuation_stop_px"])
            self.assertAlmostEqual(px, want[t], places=9, msg=t)
            self.assertLess(px / fm - 1, USER_BAND)
            self.assertGreaterEqual(round(px + 0.01, 2) / fm - 1, USER_BAND)
            self.assertEqual(mg.loc[t, "valuation_stop_lens"], PL.BAND_LENS)
            self.assertEqual(PL.BAND_LENS, "用户 ±10% 口径")
            # 停止价相对现价按估值口径（user_band.csv 的 price_val；TSM 的 ADR 不含溢价，S 列是报价口径）
            self.assertAlmostEqual(float(mg.loc[t, "valuation_stop_vs_S"]), px / float(self.ub.loc[t, "price_val"]) - 1, places=9)
            self.assertAlmostEqual(float(mg.loc[t, "band_fair_mid"]), fm, places=9)
            self.assertAlmostEqual(self.man["valuation_stops"][t]["stop_px"], px, places=9)
            self.assertEqual(self.man["valuation_stops"][t]["stop_lens"], PL.BAND_LENS)
            # 合理中点 = 四类家族的中位数；家族与 user_band.csv 相同
            VI = PL.band_inputs(self.I, t)
            fams = [float(self.ub.loc[t, f"fam_{k}_fair"]) for k in ("peer", "analyst", "dcf", "hist")]
            self.assertAlmostEqual(float(np.nanmedian(fams)), fm, places=9)
            self.assertAlmostEqual(PL.band_mid(VI), fm, places=9)
            self.assertEqual(VI["rc"], self.ub.loc[t, "source"] == PL.UB_SRC_RC)
            # 价格表与 --reprice 的判定都按这一口径
            self.assertEqual(PL.vbasis(self.I, t)["basis"], "band")
        p14 = self.pr.set_index("id").loc["P14"]
        self.assertIn("你的 ±10% 口径", p14.rule)
        for t in self.man["sell_list"]:
            self.assertIn(f"{t} {PL.num(want[t], 2)}", p14.today_chain)
        self.assertIn("用户 ±10% 口径", self.man["params"]["valuation_stop_rule"])
        self.assertIn("你的 ±10% 口径", self.md)

    def test_rolling_sma_rule_no_longer_sets_stop(self):
        """1.4 × 200 日均线滚动规则（v5_rolling_stop.csv，规格停止价由 V5 决定的卖出名字；10-02 期为 INTC、AXTI）只作参考：
        不决定任何停止价，文件与 PLAN.md 都这样说；10-02 期 AXTI 若现价不变，规格综合 2026-10-07 起不再判偏贵，但按你的口径照卖。"""
        mg = self.mg.set_index("ticker")
        self.assertTrue(set(self.roll.ticker) <= set(self.man["sell_list"]))
        self.assertFalse(self.roll.governs_stop.astype(bool).any())
        for _, y in self.roll.iterrows():
            self.assertTrue(str(y.note).startswith("参考：不再决定停止价"), (y.ticker, y.date))
            self.assertAlmostEqual(float(y.band_stop_px), float(mg.loc[y.ticker, "valuation_stop_px"]), places=9)
            self.assertNotAlmostEqual(float(y.stop_px), float(mg.loc[y.ticker, "valuation_stop_px"]), places=2)
        for t in self.man["sell_list"]:
            self.assertNotIn("V5", str(mg.loc[t, "valuation_stop_lens"]))
            self.assertNotIn("V4", str(mg.loc[t, "valuation_stop_lens"]))
        self.assertIn("v5_rolling_stop.csv（参考）", self.md)
        self.assertNotIn("V5 决定停止价的名字按当天的滚动停止价", self.md)
        if len(self.roll):
            self.assertIn("不再决定停止价", self.md)
        if not WEEK_1002:
            return
        self.assertEqual(sorted(set(self.roll.ticker)), ["AXTI", "INTC"])
        self.assertEqual(mg.loc["AXTI", "spec_off_date"], "2026-10-07")
        self.assertEqual(self.man["spec_reference"]["off_dates"]["AXTI"]["date"], "2026-10-07")
        z = PL.reprice_rows({"AXTI": 85.87}, "2026-10-07")[0]
        self.assertTrue(z["sell"])                                          # 你的口径：85.87 > 68.44
        self.assertEqual(z["spec"]["verdict"], "合理")                      # 规格综合（参考）当天已不是偏贵

    def test_recheck_sold_name(self):
        """复核后偏贵且本期有腿的名字（10-02 期为 FORM）：锚 = 复核合理价区间上沿；停止价 = 用户口径（中点 = 复核主口径）不再偏贵的最高价
        （中点 × (1 + RC_BAND) 以下的最高一分）；--reprice 按该口径给停止价，--pt 只改分析师家族；--ntm 只进入规格综合参考行。"""
        rc = pd.read_csv(PL.RECHECK).set_index("ticker")
        names = [t for t in self.man["sell_with_legs"] if self.man["sell_src"][t] == PL.SRC_RC]
        if WEEK_1002:
            self.assertEqual(names, ["FORM"])
        if not names:
            self.skipTest("本期没有复核后偏贵且有腿的名字")
        d1, d2 = PL.sessions_after(PL.ASOF, 5)[0], PL.sessions_after(PL.ASOF, 5)[-1]
        for t in names:
            fm = float(rc.loc[t, "fair_mid"])
            q = self.legs[(self.legs.scenario == PL.SCEN_MAIN) & (self.legs.ticker == t)]
            self.assertGreaterEqual(len(q), 1)
            for _, x in q.iterrows():
                self.assertAlmostEqual(x.anchor, float(rc.loc[t, "fair_high"]), places=9)
                self.assertAlmostEqual(x.fair_hi, float(rc.loc[t, "fair_high"]), places=9)
                self.assertEqual(x.anchor_src, "复核合理价区间上沿")
                self.assertGreaterEqual(x.strike + x.bid, x.anchor - 1e-9)
            stop = float(self.mg.set_index("ticker").loc[t, "valuation_stop_px"])
            self.assertAlmostEqual(stop, STOP_AT(fm), places=9)
            self.assertLess(stop / fm - 1, PL.RC_BAND)
            self.assertGreaterEqual(round(stop + 0.01, 2) / fm - 1, PL.RC_BAND)
            self.assertEqual(self.mg.set_index("ticker").loc[t, "valuation_stop_lens"], PL.BAND_LENS)
            # 规格五项在本期收盘价下不是偏贵（复核后偏贵的定义）：五项停止价不适用
            self.assertNotEqual(PL.lenses_at(PL.val_inputs(self.I, t), float(rc.loc[t, "price"]))[1], "偏贵")
            spot = round(stop * 1.2, 2)                                     # 高于停止价：照卖
            z = PL.reprice_rows({t: spot}, PL.dstr(d1))[0]
            self.assertTrue(z["sell"])
            self.assertAlmostEqual(z["stop_px"], stop, places=6)
            self.assertEqual(len(z["legs"]), len(q))
            z2 = PL.reprice_rows({t: stop}, PL.dstr(d2))[0]
            self.assertFalse(z2["sell"])
            # 目标价改变时中点 = 四个家族（分析师家族换成 median(新平均目标价, 目标价中位数)）的中位数
            for p_ in (1000.0 * float(rc.loc[t, "pt_mean"]), 0.1 * float(rc.loc[t, "pt_mean"])):
                z3 = PL.reprice_rows({t: spot}, PL.dstr(d1), pt={t: p_})[0]
                fams = [rc.loc[t, "fam_peer_fair"], np.median([p_, rc.loc[t, "pt_median"]]), rc.loc[t, "fam_mktdcf_fair"], rc.loc[t, "fam_hist_fair"]]
                self.assertAlmostEqual(z3["fair_mid"], float(np.median(fams)), places=6, msg=(t, p_))
                self.assertAlmostEqual(z3["stop_px"], STOP_AT(float(np.median(fams))), places=9, msg=(t, p_))
            txt = PL.reprice({t: spot}, PL.dstr(d1), ntm={t: 0.5})
            self.assertIn(f"合理中点 {PL.num(fm, 2)}", txt)
            self.assertIn(PL.SPEC_REF_TXT, txt)
            self.assertIn("NTM 营收增速 50.0%（--ntm", txt)
            self.assertAlmostEqual(PL.reprice_rows({t: spot}, PL.dstr(d1), ntm={t: 0.5})[0]["stop_px"], stop, places=9)
            tr = self.trig[(self.trig.ticker == t) & (self.trig.kind == "目标价")].iloc[0]
            self.assertFalse(bool(tr.rerun_required))
            self.assertIn(f"--pt {t}=", tr.action)

    def test_recheck_names_and_rules(self):
        rn = pd.read_csv(OUT / "recheck_names.csv").set_index("ticker")
        self.assertEqual(sorted(rn.index), ["ENTG", "FORM"])                       # 复核对象（固定）
        rc = pd.read_csv(PL.RECHECK).set_index("ticker")
        for t in rn.index:
            sold = t in self.man["sell_list"]
            self.assertEqual(bool(rn.loc[t, "sold"]), sold, t)
            self.assertEqual(rn.loc[t, "verdict_rc"], rc.loc[t, "verdict"], t)
            if sold:
                self.assertEqual(rn.loc[t, "plan_status"], PL.DEFER_ST if t in self.man["deferred_open"] else "推荐", t)
                self.assertEqual(rn.loc[t, "verdict_src"], self.man["sell_src"][t], t)
            if t in self.man["deferred_open"]:
                d = self.man["deferred_open"][t]
                self.assertEqual((rn.loc[t, "block_through"], rn.loc[t, "first_open"]), (d["block_through"], d["first_open"]), t)
            self.assertEqual(int(rn.loc[t, "n_window"]), rn.loc[t, "window_expiries"].count("DTE"), t)
        if WEEK_1002:
            self.assertTrue(bool(rn.loc["FORM", "sold"]) and bool(rn.loc["ENTG", "sold"]))
            self.assertEqual(rn.loc["FORM", "plan_status"], "推荐")
            self.assertEqual(rn.loc["ENTG", "plan_status"], PL.DEFER_ST)
            self.assertEqual(rn.loc["ENTG", "verdict_rc"], "偏贵")
            self.assertEqual(rn.loc["FORM", "verdict_src"], PL.SRC_RC)
            self.assertEqual(int(rn.loc["FORM", "n_weekly"]), 0)                    # FORM 只有标准月度
            self.assertEqual(rn.loc["FORM", "window_expiries"].count("DTE"), 1)
            self.assertEqual(rn.loc["ENTG", "block_through"], "2026-11-09")
            self.assertEqual(rn.loc["ENTG", "first_open"], "2026-11-10")
            self.assertIn("2027-01-15（DTE 66", rn.loc["ENTG", "window_after_block"])
            self.assertEqual(rn.loc["ENTG", "next_earnings"], "2026-10-29")
        liq = pd.read_csv(PL.OPT / "liquidity.csv")
        for t in rn.index:
            w = liq[(liq.ticker == t) & (liq.dte >= PL.WIN_LO) & (liq.dte <= PL.WIN_HI)]
            self.assertAlmostEqual(float(rn.loc[t, "oi_window"]), float(w.oi_total.sum()), places=6, msg=t)
        rr = pd.read_csv(OUT / "recheck_rules.csv").set_index("key")
        var = pd.read_csv(PL.RC_VAR).set_index("ticker")
        for key in ("v1_avg", "v2_group_median", "v2_group_reg", "v1_either"):
            ch = sorted(t for t in PL.TICKERS if var.loc[t, key] != var.loc[t, "base"])
            self.assertEqual(int(rr.loc[key, "n_changed"]), len(ch), key)
            for t in ch:
                self.assertIn(t, rr.loc[key, "changes"])
        for key in ("v1_avg", "v2_group_median", "v2_group_reg", "v1_either"):
            if int(rr.loc[key, "n_changed"]) == 0:
                self.assertEqual(rr.loc[key, "changes"], "无", key)
        if WEEK_1002:
            self.assertEqual(rr.loc["v1_avg", "changes"], "FORM（合理→偏贵）")
        mix = pd.read_csv(PL.RC_MIX).set_index("ticker")
        lab = lambda o: "高估" if o >= USER_BAND else ("低估" if o <= -USER_BAND else "合理")  # noqa: E731
        ch = [t for t in PL.TICKERS if lab(self.comp.loc[t, "over_mid"]) != lab(mix.loc[t, "fam3"])]
        self.assertEqual(int(rr.loc["band_fam3", "n_changed"]), len(ch))
        self.assertIn(f"±{USER_BAND:.0%}", rr.loc["band_fam3", "label"])
        self.assertEqual(int(rr.loc["band_fam3", "n_orig_band_over"]), sum(lab(self.comp.loc[t, "over_mid"]) == "高估" for t in PL.TICKERS))
        # 规则改动只列影响：其余名字的结论不变
        self.assertEqual(sorted(set(self.main[self.main.status == "推荐"].ticker)), sorted(self.man["sell_with_legs"]))

    def test_recheck_conditional(self):
        """recheck_conditional.csv 的两类名字：复核仍判合理、有持股、本期不卖的（条件方案），与推迟开仓的卖出名字（参考腿）。
        可开仓日 = 已排定活动之后第一个交易日；delta 由本期 ASOF 曲面的剔除财报扩散 IV 按可开仓日起的交易日数折成总方差后独立重算；
        张数之和 + 缺口 = 下限 / 上限张数，每腿不超过 ⌊25%·OI⌋；条件方案的停止价 = recheck_grid.csv 只改一处、判高估的读法的
        中点 × (1 + USER_BAND) 以下的最高一分；推迟开仓的 stop_main = management.csv 的估值停止价，读法列为空。没有行时也有表头。"""
        cc = pd.read_csv(OUT / "recheck_conditional.csv")
        self.assertEqual(list(cc.columns), PL.RCC_COLS)
        rn = pd.read_csv(OUT / "recheck_names.csv").set_index("ticker")
        rc = pd.read_csv(PL.RECHECK).set_index("ticker")
        mg = self.mg.set_index("ticker")
        cond = sorted(t for t in rn.index if not bool(rn.loc[t, "sold"]) and rc.loc[t, "verdict"] != "偏贵" and int(rn.loc[t, "shares_13f"]) > 0)
        dfr = sorted(self.man["deferred_open"])
        self.assertEqual(sorted(set(cc.ticker)), sorted(cond + dfr))
        self.assertEqual(sorted(set(cc[cc.basis == "条件方案"].ticker)), cond)
        self.assertEqual(sorted(set(cc[cc.basis == "推迟开仓"].ticker)), dfr)
        ss = PL.SD.sessions()
        r = float(self.man["params"]["r"])
        N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))  # noqa: E731
        stop_at = lambda fm: round(math.ceil(round(fm * (1 + USER_BAND) * 100, 6)) / 100 - 0.01, 2)  # noqa: E731
        for t, g in cc.groupby("ticker"):
            deferred = t in dfr
            if set(g.status) in ({'无到期'}, {'等待最新报价'}):
                self.assertEqual(len(g), 1)
                self.assertTrue(g.contract.isna().all())
                self.assertTrue(g.contracts_20.isna().all())
                if g.status.iloc[0] == '等待最新报价':
                    surf = pd.read_csv(PL.OPT / f'surface_{t}.csv')
                    self.assertFalse(surf.quote_valid.any())
                continue
            self.assertEqual(list(g.tier), [x[0] for x in PL.TIERS])
            if set(g.status) == {PL.RCC_NOLEG}:
                self.assertTrue(g.contract.isna().all(), t)
                self.assertTrue(g.contracts_20.fillna(0).eq(0).all(), t)
                self.assertTrue(g.contracts_30.fillna(0).eq(0).all(), t)
                continue
            self.assertEqual(set(g.status) - {PL.RCC_NOLEG}, {PL.RCC_DEFER if deferred else PL.RCC_COND}, t)
            fo = pd.Timestamp(g.first_open.iloc[0])
            self.assertEqual(g.first_open.iloc[0], rn.loc[t, "first_open"])
            S = float(rc.loc[t, "price"])
            surf = pd.read_csv(PL.OPT / f"surface_{t}.csv", parse_dates=["expiry"]).set_index("contract")
            legs = g[g.status.isin([PL.RCC_COND, PL.RCC_DEFER])]
            self.assertGreaterEqual(len(legs), 1)
            for _, x in legs.iterrows():
                e = pd.Timestamp(x.expiry)
                self.assertIn(x.expiry, rn.loc[t, "window_after_block"])
                self.assertTrue(PL.WIN_LO <= (e - fo).days <= PL.WIN_HI)
                q = surf.loc[x.contract]
                n1 = int(((ss > fo) & (ss <= e)).sum())
                T1 = (e - fo).days / 365.0
                self.assertFalse(bool(x.cross_open))
                sd = float(q.iv_ex_trd) * math.sqrt(n1 / 252.0)
                F1 = S * math.exp(r * T1)                                   # 可开仓日到到期之间没有已知除息
                d1 = (math.log(F1 / x.strike) + 0.5 * sd * sd) / sd
                self.assertAlmostEqual(x.delta_open, N(d1), places=9, msg=x.contract)
                mid = math.exp(-r * T1) * (F1 * N(d1) - x.strike * N(d1 - sd))
                self.assertAlmostEqual(x.mid_open, mid, places=9, msg=x.contract)
                self.assertAlmostEqual(x.bid_open, max(0.0, mid - 0.5 * (float(q.ask) - float(q.bid))), places=9, msg=x.contract)
                lo, hi = x.tier_lo, x.tier_hi
                self.assertTrue((x.delta_open >= lo if x.tier == "远档" else x.delta_open > lo) and x.delta_open <= hi, x.contract)
                self.assertEqual(int(x.cap), math.floor(PL.CAP_FRAC * float(q.oi)))
                self.assertLessEqual(int(x.contracts_30), int(x.cap))
                self.assertGreaterEqual(x.strike + x.bid_open, float(rc.loc[t, "fair_high"]) - 1e-9)
                self.assertLessEqual(float(x.spread_pct_open), PL.SPREAD_MAX_CAND)
                self.assertGreaterEqual(x.bid_open, 0.05 - 1e-12)
            x0 = g.iloc[0]
            self.assertAlmostEqual(float(x0.anchor), float(rc.loc[t, "fair_high"]), places=9)
            self.assertEqual(int(legs.contracts_20.sum()) + int(x0.gap20_name), int(x0.n20_total))
            self.assertEqual(int(legs.contracts_30.sum()) + int(x0.gap30_name), int(x0.n30_total))
            self.assertEqual(PL.cover_counts(int(x0.shares_13f))["n_lo"], int(x0.n20_total))
            self.assertAlmostEqual(float(x0.cover20_name), int(legs.contracts_20.sum()) * 100 / int(x0.shares_13f), places=12)
            if deferred:
                # 推迟开仓：停止价 = 估值停止价（复核口径：中点 × (1 + USER_BAND) 以下的最高一分），读法列为空
                self.assertAlmostEqual(float(x0.stop_main), float(mg.loc[t, "valuation_stop_px"]), places=9)
                self.assertAlmostEqual(float(x0.stop_main), stop_at(float(rc.loc[t, "fair_mid"])), places=9)
                for col in ("n_readings", "n_readings_over", "stop_lo", "stop_hi", "stop_lo_vs_S", "stop_hi_vs_S"):
                    self.assertTrue(g[col].isna().all(), (t, col))
                self.assertLess(float(x0.stop_main), S)                    # 本期收盘偏贵：停止价低于现价
                continue
            grid = pd.read_csv(PL.RC_GRID)
            grid = grid[grid.ticker == t]
            m = grid[grid.is_main].iloc[0]
            one = grid[(grid.famset != m.famset) & (grid.mktdcf_path.isin([m.mktdcf_path, "不用"])) & (grid.mktdcf_cf.isin([m.mktdcf_cf, "不用"]))
                       | (grid.famset == m.famset) & ((grid.mktdcf_path != m.mktdcf_path) ^ (grid.mktdcf_cf != m.mktdcf_cf))]
            ov = one[one.band == "高估"]
            self.assertEqual(int(x0.n_readings), len(one))
            self.assertEqual(int(x0.n_readings_over), len(ov))
            stops = [stop_at(fm) for fm in ov.fair_mid]
            self.assertAlmostEqual(float(x0.stop_lo), min(stops), places=9)
            self.assertAlmostEqual(float(x0.stop_hi), max(stops), places=9)
            for st, fm in ((x0.stop_lo, min(ov.fair_mid)), (x0.stop_hi, max(ov.fair_mid))):
                self.assertLess(st / fm - 1, PL.RC_BAND)
                self.assertGreaterEqual(round(st + 0.01, 2) / fm - 1, PL.RC_BAND)
            # 主口径下本期收盘不是偏贵：主口径的停止价高于现价
            self.assertGreater(float(x0.stop_main), S)
        # 没有要推算的名字时只写表头（不写零字节文件）
        import io
        empty = PL.recheck_conditional({**self.I, "defer": {}}, list(self.I["rc"].index), r)
        self.assertTrue(empty.empty)
        buf = io.StringIO()
        empty.to_csv(buf, index=False)
        self.assertEqual(list(pd.read_csv(io.StringIO(buf.getvalue())).columns), PL.RCC_COLS)

    def test_deferred_excluded_from_execution(self):
        """推迟开仓的名字：留在卖出名单、停止价、重跑门槛与闸门里；不进入下单顺序、压力、价格表、分档复核与可成交覆盖。"""
        dfr = self.man["deferred_open"]
        if WEEK_1002:
            self.assertTrue(dfr)
        tv = pd.read_csv(OUT / "tier_review.csv")
        mg = self.mg.set_index("ticker")
        d1 = PL.dstr(PL.sessions_after(PL.ASOF, 1)[0])
        for t, d in dfr.items():
            self.assertIn(t, self.man["sell_list"])
            self.assertNotIn(t, self.man["sell_with_legs"])
            for df, name in ((self.sc, "schedule"), (self.st, "stress"), (self.pt, "price_table"), (tv, "tier_review")):
                self.assertFalse((df.ticker == t).any(), (t, name))
            self.assertTrue(self.gt[self.gt.ticker == t].in_sell_list.all())
            self.assertTrue(self.trig[self.trig.ticker == t].in_sell_list.all())
            self.assertIn(t, self.man["valuation_stops"])
            # 窗口内每个到期都在活动后第一个交易日之前截止
            for e, w in d["window"].items():
                self.assertLess(pd.Timestamp(w["carry_until"]), pd.Timestamp(d["first_open"]), (t, e))
                self.assertLessEqual(pd.Timestamp(w["block_event"][:10]), pd.Timestamp(e))
            self.assertEqual(PL.dstr(PL.sessions_after(d["block_through"], 1)[0]), d["first_open"])
            txt = PL.reprice({t: float(mg.loc[t, "S"])}, d1)
            self.assertIn("推迟开仓", txt)
            self.assertIn(d["first_open"], txt)
            for spot in (float(mg.loc[t, "S"]), float(mg.loc[t, "valuation_stop_px"])):   # 推迟开仓：只给当天停止价，不给腿
                z = PL.reprice_rows({t: spot}, d1)[0]
                self.assertFalse(z["in_plan"])
                self.assertEqual(z["legs"], [])
                self.assertEqual(z["deferred"], d["first_open"])
                self.assertAlmostEqual(z["stop_px"], float(mg.loc[t, "valuation_stop_px"]), places=9)
        if dfr:
            self.assertIn("推迟开仓", self.md)

    def test_tier_review(self):
        tv = pd.read_csv(OUT / "tier_review.csv")
        m = self.legs[self.legs.scenario == PL.SCEN_MAIN]
        self.assertEqual(sorted(set(tv.ticker)), sorted(self.man["sell_with_legs"]))
        for t in self.man["sell_with_legs"]:
            g = tv[tv.ticker == t]
            self.assertEqual(list(g.tier), [x[0] for x in PL.TIERS], t)
            used = g[g.contract.notna() & (g.contract.astype(str) != "")]
            self.assertEqual(sorted(used.contract), sorted(m[m.ticker == t].contract), t)
            for _, x in g[~g.index.isin(used.index)].iterrows():
                self.assertTrue(isinstance(x.reason, str) and len(x.reason) > 0, (t, x.tier))
        if WEEK_1002:
            f = tv[(tv.ticker == "FORM") & tv.contract.isna()]
            self.assertEqual(sorted(f.tier), ["中档", "远档"])

    def test_rerun_triggers(self):
        """翻转点。用户口径的行（governs）：现价门槛与平均目标价门槛移过后，按 fair_mid 与家族独立重算的判定等于表中所记；
        申报须重跑 user_band.py 及其上游。规格综合的行（参考）：把该输入移过门槛后重算的该项与规格综合等于表中所记，
        但不要求重跑（rerun_required 为否、sell_effect 留空）。"""
        tr = self.trig
        self.assertEqual(set(tr.ticker), set(PL.TICKERS))
        self.assertEqual(set(tr.basis), {PL.BASIS_BAND, PL.BASIS_SPEC})
        self.assertTrue((tr.governs.astype(bool) == (tr.basis == PL.BASIS_BAND)).all())
        mg = self.mg.set_index("ticker")
        lab = lambda o: "偏贵" if o >= USER_BAND else ("偏便宜" if o <= -USER_BAND else "合理")  # noqa: E731
        for t in PL.TICKERS:
            g = tr[(tr.ticker == t) & tr.governs.astype(bool)]
            self.assertEqual(list(g.kind[:2]), ["价格", "目标价"], t)
            u = self.ub.loc[t]
            S, fm = float(u.price_val), float(u.fair_mid)
            self.assertTrue((g.verdict_now == u.verdict).all())
            px = g[g.kind == "价格"].iloc[0]
            thr = float(px.threshold)
            if t in self.man["sell_list"]:
                self.assertAlmostEqual(thr, float(mg.loc[t, "valuation_stop_px"]), places=9)
                self.assertFalse(bool(px.rerun_required))
            if px.cross_when.startswith("≤"):
                self.assertEqual(lab(thr / fm - 1), px.verdict_after)
                self.assertEqual(lab(round(thr + 0.01, 2) / fm - 1), "偏贵")
            else:
                self.assertEqual(lab(thr / fm - 1), "偏贵", t)
                self.assertNotEqual(lab(round(thr - 0.01, 2) / fm - 1), "偏贵", t)
            # 平均目标价：分析师家族 = median(新平均目标价, 目标价中位数)（折到估值口径），其余家族不变
            ptr = g[g.kind == "目标价"].iloc[0]
            VI = PL.band_inputs(self.I, t)
            fam = lambda p: float(np.median([p * VI["q2v"], VI["pt_median"] * VI["q2v"]]))  # noqa: E731
            others = [float(u[f"fam_{k}_fair"]) for k in ("peer", "dcf", "hist") if np.isfinite(float(u[f"fam_{k}_fair"]))]
            mid_at = lambda p: float(np.median(others + [fam(p)]))  # noqa: E731
            if np.isfinite(float(ptr.threshold)):
                th = float(ptr.threshold)
                if ptr.cross_when.startswith("≥"):
                    self.assertNotEqual(lab(S / mid_at(th * (1 + 1e-6)) - 1), "偏贵", t)
                    self.assertEqual(lab(S / mid_at(th * (1 - 1e-6)) - 1), "偏贵", t)
                else:
                    self.assertEqual(lab(S / mid_at(th * (1 - 1e-6)) - 1), "偏贵", t)
                    self.assertNotEqual(lab(S / mid_at(th * (1 + 1e-6)) - 1), "偏贵", t)
            elif np.isfinite(float(ptr.value_now)):
                for p_ in (0.0, 1e6):                                            # 任何值都不翻转
                    self.assertEqual(lab(S / mid_at(p_) - 1) == "偏贵", u.verdict == "偏贵", t)
            if t in self.man["sell_list"]:
                self.assertFalse(bool(ptr.rerun_required))
                self.assertIn(f"--pt {t}=", ptr.action)
            f = g[g.kind == "申报"]
            items = PL.FILING_ITEMS_FOREIGN if t in PL.FD.FOREIGN else PL.FILING_ITEMS
            self.assertEqual(list(f.input), [i[0] for i in items])
            self.assertEqual(list(f.rerun_required.astype(bool)), [i[1] for i in items])
            for _, x in f[f.rerun_required.astype(bool)].iterrows():
                for k in ("src/cc14/sell/recheck/method.py", "src/cc14/sell/user_band.py", "本计划"):
                    self.assertIn(k, x.action, (t, k))
                if t in ("ENTG", "FORM"):
                    self.assertIn("synthesis.py", x.action)
        self.assertTrue(any("2.02" in i[0] and i[1] for i in PL.FILING_ITEMS))
        # 规格综合（参考）的行
        sp = tr[~tr.governs.astype(bool)]
        self.assertFalse(sp.rerun_required.astype(bool).any())
        self.assertTrue(sp.sell_effect.isna().all())
        self.assertTrue(sp.action.str.startswith(PL.SPEC_REF).all())
        for _, x in sp.iterrows():
            if x.kind in ("全部", "价格") or not np.isfinite(x.threshold):
                continue
            VI = PL.val_inputs(self.I, x.ticker)
            S = VI["S"]
            thr = float(x.threshold)
            k = {"V2": 1, "V3": 2, "V4": 3, "V5": 4}[x.lens]
            ov = None
            if x.lens == "V4":
                ov = {"pt": thr * (1 + 1e-9) if (x.cross_when.startswith(">") or x.cross_when.startswith("≥")) else thr * (1 - 1e-9)}
            elif x.lens == "V3":
                ov = {"gc": thr * (1 + 1e-6) if x.cross_when.startswith(">") else thr * (1 - 1e-6)}
            elif x.lens == "V5":
                ov = {"sma": thr * (1 + 1e-9) if x.cross_when.startswith(">") else thr * (1 - 1e-9)}
            elif x.lens == "V2":
                g0 = float(self.I["snap"].loc[x.ticker, "ntm_rev_growth"])
                b = PL.v2_growth_coef(self.I, x.ticker)
                eps = 1e-7 if (x.cross_when.startswith(">") or x.cross_when.startswith("≥")) else -1e-7
                ov = {"dres": -(1 + b) * (math.log1p(thr + eps) - math.log1p(g0))}
            L1, c1 = PL.lenses_at(VI, S, ov)
            self.assertEqual(L1[k], x.lens_after, (x.ticker, x.kind, x.cross_when))
            self.assertEqual(c1, x.verdict_after, (x.ticker, x.kind, x.cross_when))
            self.assertEqual(bool(x.spec_sell_effect), (c1 == "偏贵") != (x.verdict_spec == "偏贵"))
            L0, _ = PL.lenses_at(VI, S)
            self.assertEqual(L0[k], x.lens_now)

    def test_v5_rolling(self):
        """参考文件：规格停止价由 V5 决定的卖出名字，未来 5 个交易日的 1.4 × 200 日均线与规格停止价（不决定停止价）。"""
        mg = self.mg.set_index("ticker")
        v5n = [t for t in self.man["sell_list"] if mg.loc[t, "spec_stop_lens"] == "V5"]
        self.assertEqual(sorted(set(self.roll.ticker)), sorted(v5n))
        lens = pd.read_csv(PL.VAL / "lenses.csv").set_index("ticker")
        for t, g in self.roll.groupby("ticker"):
            g = g.sort_values("sessions_ahead")
            self.assertEqual(list(g.sessions_ahead), list(range(PL.N_DAYS + 1)))
            z = g.iloc[0]
            self.assertAlmostEqual(z.sma200_adj, float(lens.loc[t, "v5_sma200"]), places=6)
            self.assertAlmostEqual(z.stop_px, float(mg.loc[t, "spec_stop_px"]), places=6)
            VI = PL.val_inputs(self.I, t)
            conv = VI["p0"] / VI["pxa"]
            for _, y in g.iterrows():
                self.assertAlmostEqual(y.stop_rule_1p4_sma, 1.4 * y.sma200_adj * conv, places=6)
                if y.verdict_at_px == "偏贵":
                    if y.stop_lens == "V5":
                        self.assertLessEqual(y.stop_px, y.stop_rule_1p4_sma + 1e-9)
                        self.assertGreater(y.stop_px + 0.01, y.stop_rule_1p4_sma - 1e-9)
                else:
                    self.assertGreater(y.stop_rule_1p4_sma, y.assumed_px)
            self.assertTrue((np.diff(g.sma200_adj.values) != 0).all())
        # 现价不变时规格综合首次不再偏贵的日期 = 滚动表中第一个不是偏贵的日子
        for t, g in self.roll.groupby("ticker"):
            off = g[g.verdict_at_px != "偏贵"].date.min() if (g.verdict_at_px != "偏贵").any() else None
            if off:
                self.assertEqual(mg.loc[t, "spec_off_date"], off, t)

    def test_stress(self):
        st = self.st
        legs = st[st.contract != "名字合计"]
        main = self.legs[self.legs.scenario == PL.SCEN_MAIN].set_index("contract")
        self.assertEqual(sorted(set(legs.contract)), sorted(main.index))
        r = PL.SD.rate(PL.ASOF)
        for _, x in legs.iterrows():
            self.assertAlmostEqual(x.R_stress, max(x.R_own, x.R_pool), places=12)
            lc = (max(x.S * math.exp(x.R_stress) - x.K, 0) - x.p_used * math.exp(r * x["T"]) + 0.01) * 100
            self.assertAlmostEqual(x.loss_per_contract, lc, places=6)
            self.assertAlmostEqual(x.loss_usd, lc * x.n_contracts, places=4)
            want_n = main.loc[x.contract, "contracts_20" if x.level == "下限" else "contracts_30"]
            self.assertEqual(int(x.n_contracts), int(want_n))
            self.assertAlmostEqual(x.p_used, float(main.loc[x.contract, "limit_lowest"]), places=9)
            Ro, _ = PL.r_own(x.ticker, int(x.N))
            self.assertAlmostEqual(Ro, x.R_own, places=12)
        pos = self.pos
        mv_ab = float(pos.loc[pos.tier_prelim.isin(["A", "B"]), "value_asof_usd"].sum())
        for (t, lev), g in legs.groupby(["ticker", "level"]):
            tot = st[(st.ticker == t) & (st.level == lev) & (st.contract == "名字合计")].iloc[0]
            self.assertAlmostEqual(tot.loss_usd, g.loss_usd.sum(), places=4)
            bud = PL.D11_BP / 1e4 * core.FUND_13F_TOTAL * float(pos.loc[t, "value_asof_usd"]) / mv_ab
            self.assertAlmostEqual(tot.name_budget_usd, bud, places=4)
            self.assertAlmostEqual(tot.share_of_budget, tot.loss_usd / bud, places=9)
            self.assertAlmostEqual(tot.loss_bp, tot.loss_usd / core.FUND_13F_TOTAL * 1e4, places=9)
            self.assertAlmostEqual(PL.D11_BP * tot.share_of_budget, tot.d11_required_bp, places=6)

    def test_gates(self):
        gw = pd.read_csv(PL.GATES_SCREEN).set_index("ticker")
        gf = pd.read_csv(PL.GATES_FACTS)
        self.assertEqual(len(self.gt), 5 * len(PL.TICKERS))
        for _, x in self.gt.iterrows():
            if x.ticker in gw.index:
                self.assertEqual(x.status, gw.loc[x.ticker, x.gate])
            elif x.ticker in self.man["sell_list"]:        # cc14 闸门表之外的卖出名字（如 TSM）：按同一规则补
                self.assertEqual(x.status, PL.gate_fill(gf, x.ticker, x.gate, int(self.pos.loc[x.ticker, "shares_13f"]))[1], (x.ticker, x.gate))
                self.assertNotEqual(x.status, "无记录")
            else:
                self.assertEqual(x.status, "无记录")
        g1 = self.gt[(self.gt.gate == "G1") & self.gt.in_sell_list]
        self.assertEqual(sorted(g1.ticker), sorted(self.man["sell_list"]))
        for _, x in g1.iterrows():
            q = self.legs[(self.legs.scenario == PL.SCEN_MAIN) & (self.legs.ticker == x.ticker)]
            if x.ticker in self.man["deferred_open"]:
                self.assertTrue(pd.isna(x.need_shares_hi))                 # 推迟开仓：本期没有腿，所需股数按开仓日重跑后的张数
                continue
            self.assertEqual(int(x.need_shares_hi), int(q.contracts_30.sum()) * 100)

    def test_reprice_pricer_matches_table(self):
        """--reprice 的定价器在 asof = ASOF、现价 = ASOF 收盘时与挂单价格表 0 冲击格相同；之后的交易日同一现价的底价不高于表中底价。"""
        d1 = PL.sessions_after(PL.ASOF, 1)[0]
        with PL.SD.use_refresh():
            r = PL.SD.rate(PL.ASOF)
            for _, x in self.legs[self.legs.scenario == PL.SCEN_MAIN].iterrows():
                r_ = self.I["surf"][x.ticker].set_index("contract").loc[x.contract].copy()
                r_["contract"] = x.contract
                pr, T = PL.build_pricer(x.ticker, r_, r, asof=PL.ASOF)
                z = PL.quote_at(pr, r_, r, T, float(x.S))
                self.assertAlmostEqual(z["floor"], x.floor, places=6)
                self.assertAlmostEqual(z["limit_start"], x.limit_start, places=6)
                self.assertEqual(PL.ladder_text(z["ladder"]), x.ladder)
                pr1, T1 = PL.build_pricer(x.ticker, r_, r, asof=d1)
                self.assertLess(T1, T)
                self.assertLessEqual(PL.quote_at(pr1, r_, r, T1, float(x.S))["floor"], x.floor + 1e-9, x.contract)

    def test_reprice_uses_band_stop(self):
        """--reprice 的当天停止价按用户 ±10% 口径，不随 --asof 的均线变：有腿的卖出名字（10-02 期以 INTC 为例）略高于停止价时
        在之后第 1 与第 5 个交易日都可挂，等于停止价时停止；规格综合（均线、--sma）只在参考行。"""
        mg = self.mg.set_index("ticker")
        legs = self.legs[self.legs.scenario == PL.SCEN_MAIN]
        days = [PL.dstr(x) for x in PL.sessions_after(PL.ASOF, 5)]
        for t in self.man["sell_with_legs"]:
            stop = float(mg.loc[t, "valuation_stop_px"])
            spot = round(stop * 1.03, 2)
            for d in (days[0], days[-1]):
                z = PL.reprice_rows({t: spot}, d)[0]
                self.assertTrue(z["sell"], (t, d))
                self.assertAlmostEqual(z["stop_px"], stop, places=9)
                self.assertEqual(z["stop_lens"], PL.BAND_LENS)
                self.assertEqual(len(z["legs"]), int((legs.ticker == t).sum()))
            z = PL.reprice_rows({t: stop}, days[-1])[0]
            self.assertFalse(z["sell"])
            self.assertEqual(z["legs"], [])
            txt = PL.reprice({t: stop}, days[-1])
            self.assertIn("停止卖新的，不给挂单", txt)
            self.assertIn(PL.SPEC_REF_TXT, txt)
            self.assertFalse(any(l.startswith(f"| {t} 20") for l in txt.splitlines()))
            # --sma 只改参考行
            if abs(float(self.comp.loc[t, "quote_over_val"]) - 1) < 1e-12:
                hi = round(stop * 1.5, 2)
                zs = PL.reprice_rows({t: hi}, days[0], sma={t: round(hi * 0.7, 2)})[0]
                z0 = PL.reprice_rows({t: hi}, days[0])[0]
                self.assertAlmostEqual(zs["spec"]["sma_quote"], round(hi * 0.7, 2), places=9)
                self.assertTrue(zs["sell"])
                self.assertAlmostEqual(zs["stop_px"], z0["stop_px"], places=9)
        if WEEK_1002:
            for d in ("2026-10-05", "2026-10-09"):
                z = PL.reprice_rows({"INTC": 70.0}, d)[0]
                self.assertTrue(z["sell"], d)
                self.assertAlmostEqual(z["stop_px"], 67.94, places=9)
                self.assertFalse(z["spec"]["sell"])                            # 参考：规格综合在 70 已不是偏贵
            zs = PL.reprice_rows({"INTC": 115.5}, "2026-10-05", sma={"INTC": 85.0})[0]
            self.assertFalse(zs["spec"]["sell"])
            ze = PL.reprice_rows({"ENTG": 158.0}, "2026-10-05")[0]
            self.assertFalse(ze["in_plan"])
            self.assertFalse(ze["sell"])
            self.assertEqual(ze["legs"], [])
        # v5_rolling_stop.csv（参考）的每一行由 --reprice 的参考行复现
        for _, y in self.roll[self.roll.sessions_ahead >= 1].iterrows():
            q = PL.reprice_rows({y.ticker: float(y.assumed_px)}, y.date)[0]
            self.assertEqual(q["spec"]["verdict"], y.verdict_at_px, (y.ticker, y.date))
            self.assertAlmostEqual(q["spec"]["stop_px"], float(y.stop_px), places=6, msg=(y.ticker, y.date))
            self.assertTrue(q["sell"])                                         # 你的口径：现价不变照卖
            self.assertAlmostEqual(q["stop_px"], float(y.band_stop_px), places=9)
        # 下单日须晚于 ASOF，且是交易日
        t0 = self.man["sell_list"][0]
        with self.assertRaises(ValueError):
            PL.reprice_rows({t0: 100.0}, PL.dstr(PL.ASOF))
        with self.assertRaises(ValueError):
            PL.reprice_rows({t0: 100.0}, PL.dstr(PL.ASOF - pd.Timedelta(days=2)))
        nonsess = next(PL.ASOF + pd.Timedelta(days=k) for k in range(1, 10) if (PL.ASOF + pd.Timedelta(days=k)) not in set(PL.SD.sessions()))
        with self.assertRaises(ValueError):
            PL.reprice_rows({t0: 100.0}, PL.dstr(nonsess))

    def band_mid_indep(self, t, pt=None, ptmed=None):
        """按 user_band.csv 的家族与 F4、F5（ENTG、FORM 为 recheck.csv 的 pt_mean、pt_median）独立重算合理中点。"""
        u = self.ub.loc[t]
        if u.source == PL.UB_SRC_RC:
            rc = pd.read_csv(PL.RECHECK).set_index("ticker")
            m0, d0, q2v = float(rc.loc[t, "pt_mean"]), float(rc.loc[t, "pt_median"]), 1.0
        else:
            fv = pd.read_csv(PL.RC_FV)
            fv = fv[(fv.ticker == t) & fv.in_pool.astype(bool)].set_index("estimator")
            m0, d0 = float(fv.loc["F4_pt_mean", "fair"]), float(fv.loc["F5_pt_median", "fair"])
            q2v = float(u.price_val) / float(u.price_quote)
        a = float(np.median([(m0 if pt is None else pt) * q2v, (d0 if ptmed is None else ptmed) * q2v]))
        if pt is None and ptmed is None:
            self.assertAlmostEqual(a, float(u.fam_analyst_fair), places=6)
        return float(np.nanmedian([float(u.fam_peer_fair), a, float(u.fam_dcf_fair), float(u.fam_hist_fair)]))

    def test_reprice_pt_band(self):
        """--pt、--ptmed 替换分析师家族的平均目标价（F4）与目标价中位数（F5），重算合理中点与停止价。每个有腿的卖出名字、
        高于中点的新现价；目标价不变时中点 = user_band.csv；--ntm、--gcons 不改停止价。reprice_examples.csv 由 --reprice 复现。"""
        stop_at = STOP_AT
        d1 = PL.dstr(PL.sessions_after(PL.ASOF, 2)[-1])
        for t in self.man["sell_with_legs"]:
            VI = PL.band_inputs(self.I, t)
            fm0 = float(self.ub.loc[t, "fair_mid"])
            spot = round(fm0 * 1.3, 2)
            p0 = VI["pt"] if np.isfinite(VI["pt"]) else fm0
            pts = ((round(0.2 * p0, 2), None), (round(0.2 * p0, 2), round(0.3 * p0, 2)), (round(1.5 * p0, 2), None))
            base = PL.reprice_rows({t: spot}, d1)[0]
            self.assertAlmostEqual(base["fair_mid"], self.band_mid_indep(t), places=9)
            self.assertAlmostEqual(base["fair_mid"], fm0, places=9)
            self.assertAlmostEqual(base["stop_px"], float(self.ub.loc[t, "band_stop_px"]), places=9)
            for pt, pm in pts:
                z = PL.reprice_rows({t: spot}, d1, pt={t: pt}, ptmed=({t: pm} if pm is not None else None))[0]
                fm = self.band_mid_indep(t, pt, pm)
                self.assertAlmostEqual(z["fair_mid"], fm, places=9, msg=(t, pt, pm))
                self.assertAlmostEqual(z["stop_px"], stop_at(fm), places=9, msg=(t, pt, pm))
                self.assertEqual(z["sell"], spot / fm - 1 >= USER_BAND, (t, pt, pm))
                self.assertEqual(bool(z["legs"]), z["sell"])
            pt, pm = pts[1]
            self.assertIn(f"平均目标价 {PL.num(pt, 2)}（--pt", PL.reprice({t: spot}, d1, pt={t: pt}))
            self.assertIn(f"目标价中位数 {PL.num(pm, 2)}（--ptmed", PL.reprice({t: spot}, d1, pt={t: pt}, ptmed={t: pm}))
        if WEEK_1002:
            # INTC 平均目标价降到 20：分析师家族 (20 + 112)/2 = 66 进入中间两位，中点 (30.05 + 66)/2，停止价下降
            z = PL.reprice_rows({"INTC": 100.0}, "2026-10-06", pt={"INTC": 20.0})[0]
            self.assertLess(z["stop_px"], 67.94)
        # --ntm、--gcons 只进入规格综合参考行（ADR 名字没有规格逐价，跳过）
        for t in [x for x in self.man["sell_with_legs"] if abs(float(self.comp.loc[x, "quote_over_val"]) - 1) < 1e-12][:1]:
            spot = round(float(self.mg.set_index("ticker").loc[t, "S"]), 2)
            same = PL.reprice_rows({t: spot}, d1, ntm={t: 2.0}, gc={t: 0.9})[0]
            base = PL.reprice_rows({t: spot}, d1)[0]
            self.assertAlmostEqual(same["stop_px"], base["stop_px"], places=9)
            self.assertNotEqual(same["spec"]["lenses"], base["spec"]["lenses"])
        # reprice_examples.csv：每个卖出名字（含推迟开仓）、平均目标价 ±20%
        self.assertEqual(sorted(set(self.rex.ticker)), sorted(self.man["sell_list"]))
        for _, y in self.rex.iterrows():
            a = PL.reprice_rows({y.ticker: float(y.spot)}, y["asof"])[0]
            b = PL.reprice_rows({y.ticker: float(y.spot)}, y["asof"], pt={y.ticker: float(y.pt_new)})[0]
            self.assertAlmostEqual(float(y.pt_new), round(float(y.pt_plan) * (1 + float(y.pt_shift)), 2), places=9)
            self.assertEqual(a["sell"], bool(y.sell_without), y.ticker)
            self.assertAlmostEqual(a["stop_px"], float(y.stop_without), places=9)
            self.assertEqual(b["sell"], bool(y.sell_with), y.ticker)
            self.assertAlmostEqual(b["fair_mid"], float(y.fair_mid_with), places=9)
            self.assertAlmostEqual(b["stop_px"], float(y.stop_with), places=9)
            self.assertAlmostEqual(b["fair_mid"], self.band_mid_indep(y.ticker, float(y.pt_new)), places=9)
        # 命令行：现价低于停止价 → 停止卖新的
        import contextlib, io
        t = self.man["sell_with_legs"][0]
        stop = float(self.mg.set_index("ticker").loc[t, "valuation_stop_px"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            PL.main(["--reprice", f"{t}={round(stop * 0.99, 2)}", "--asof", d1, "--ptmed", f"{t}=115"])
        self.assertIn("停止卖新的", buf.getvalue())
        self.assertIn("目标价中位数 115.00（--ptmed", buf.getvalue())

    def test_manifest_hashes(self):
        for k, v in self.man["inputs"].items():
            self.assertEqual(sha(ROOT / k), v, k)
        for k, v in self.man["outputs"].items():
            self.assertEqual(sha(ROOT / k), v, k)
        for k, v in self.man["code"].items():
            self.assertEqual(sha(ROOT / k), v, k)

    def test_doc_numbers_match_csv(self):
        for _, x in self.legs[self.legs.scenario == PL.SCEN_MAIN].iterrows():
            self.assertIn(f"{x.contract}", self.md)
            self.assertIn(f"{PL.num(x.limit_start, 2)} → {PL.num(x.limit_lowest, 2)}（底价 {PL.num(x.floor, 2)}）", self.md)
            self.assertIn(f"{int(x.contracts_20)} / {int(x.contracts_30)}", self.md)

    def test_no_email_no_dash_punct(self):
        for p in OUT.iterdir():
            if p.suffix in (".md", ".csv", ".json"):
                self.assertIsNone(EMAIL_RE.search(p.read_text(encoding="utf-8")), p.name)
        self.assertNotIn("——", self.md)
        self.assertNotIn(" -- ", self.md)
        for p in OUT.iterdir():
            if p.suffix in (".md", ".csv"):
                self.assertNotIn("价格单独翻不动", p.read_text(encoding="utf-8"), p.name)
        self.assertIn(f"研究，不下单；报价为 {PL.ASOF_D} 收盘，下单前用 IB 实时报价按挂单价格表重核", self.md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
