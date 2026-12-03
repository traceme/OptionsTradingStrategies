"""cc14-rich §5 当期应用与手工评分脚本的测试（可直接作为脚本运行）。

  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/tests/test_current.py

必测三项（任务要求）：
  1. σ* 往返：把 σ* 代回，预测 T1_bid = 0（合成连续模型精确为 0；本股模型的分位特征是阶梯，σ* 两侧异号）。
  2. score_quotes.py 的拒绝条件：美东交易时段外、半日市收盘后、周末、只有钟点没有日期、标的价偏离 > 2%（参照 = 抄录时刻
     之前已发生的最后一个收盘）、本地没有该收盘（R_STALE）、bid = 0；时区换算后落在时段内的接受。
  3. 三选一在合成输入上的逻辑：每个条件单独翻转，判断随之翻转。
另测：前 30% 门槛与 rule.py 定义一致；G4 分位与 signals.pit_percentile 一致；历史窗口对冲损益与 signals.hedge_pnl 一致；
Illinois 求根；当前财报层与 hist_payoff.current_event 一致；报价平移在 σ_K 处复现报告的预测；报告用语随输入翻转、
T4 与 T3 同行；已生成输出（若存在）与 alldays、score_quotes 示例输出一致。
运行清单写到 research/cc14/rich/current/run_manifest_test_current.json。
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common  # noqa: E402
from cc14.study import hist_payoff as hp  # noqa: E402
from cc14.rich import current as cu  # noqa: E402
from cc14.rich import model as md  # noqa: E402
from cc14.rich import rule as rl  # noqa: E402
from cc14.rich import score_quotes as sq  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402

OUT = cu.OUT


# ================================================================== 合成对象
def synth_row(sigma_K=0.50, C_model_sigma=0.45, K=105.0, S=100.0, dte=30, r=0.04, spread=0.20):
    T = dte / 365.0
    mid = float(sg.bs_call(S, K, T, r, sigma_K))
    C_A = float(sg.bs_call(S, K, T, r, C_model_sigma))
    e = common.ASOF + pd.Timedelta(days=dte)
    vs = float(sg.bs_vega(S, K, T, r, sigma_K)) * 0.01 / S
    row = pd.Series({"S": S, "strike": K, "T": T, "r": r, "div_pv": 0.0, "sigma_K": sigma_K, "mid": mid,
                     "bid": mid - spread / 2, "ask": mid + spread / 2, "C_modelA_r": C_A, "T_e0": T, "vega_S": vs,
                     "G3": 1.0, "G6": 1.0, "H4_cross": 0.0, "evr_raw": np.nan, "dte": float(dte),
                     "moneyness": K / S - 1, "monthly": 1.0, "G3_pct": 0.5, "G1_pct": 0.5, "G6_pct": 0.5,
                     "G4": (mid * math.exp(r * T) - C_A) / (vs * S), "G4_pct": 0.5, "expiry": e})
    return row


def synth_fit(model="pooled", g4_coef=0.5, intercept=-1.0):
    feats = md.ALL_MODELS[model]["features"]
    prep = {"model": model, "evr_fill": 1.0, "clip": {}, "mean": {f: 0.0 for f in feats}, "std": {f: 1.0 for f in feats},
            "y_lo": -1e9, "y_hi": 1e9}
    coef = [g4_coef if f in ("G4", "G4_pct") else 0.0 for f in feats]
    return {"prep": prep, "intercept": intercept, "coef": coef, "features": feats}


class FakeRef:
    """阶梯分位：G4 映射到 0.01 的格点（模拟名字内分位的离散性）。"""
    ok = True

    def pct(self, x):
        x = np.atleast_1d(np.asarray(x, float))
        return np.clip(np.floor((x + 50.0)) / 100.0, 0, 1)


# ================================================================== 1. σ* 往返
class TestBreakeven(unittest.TestCase):
    def test_round_trip_continuous(self):
        row = synth_row()
        fit = synth_fit("pooled", g4_coef=0.5, intercept=-1.0)
        fn = lambda s: cu.pred_bid_at(row, s, fit, None)  # noqa: E731
        b = cu.breakeven_sigma(fn, 0.0)
        self.assertEqual(b["flag"], "有解")
        self.assertAlmostEqual(float(fn(np.array([b["sigma"]]))[0]), 0.0, places=6)
        # σ* 以下不满足、以上满足
        self.assertLess(float(fn(np.array([b["sigma"] - 1e-3]))[0]), 0.0)
        self.assertGreater(float(fn(np.array([b["sigma"] + 1e-3]))[0]), 0.0)

    def test_round_trip_target(self):
        row = synth_row()
        fit = synth_fit("pooled", g4_coef=0.3, intercept=0.0)
        fn = lambda s: cu.pred_bid_at(row, s, fit, None)  # noqa: E731
        tgt = 0.7
        b = cu.breakeven_sigma(fn, tgt)
        self.assertEqual(b["flag"], "有解")
        self.assertAlmostEqual(float(fn(np.array([b["sigma"]]))[0]), tgt, places=6)

    def test_step_feature_brackets(self):
        row = synth_row()
        fit = synth_fit("own", g4_coef=4.0, intercept=-1.5)
        ref = FakeRef()
        fn = lambda s: cu.pred_bid_at(row, s, fit, ref)  # noqa: E731
        b = cu.breakeven_sigma(fn, 0.0)
        self.assertEqual(b["flag"], "有解")
        hi = float(fn(np.array([b["sigma"]]))[0])
        lo = float(fn(np.array([b["sigma"] - 1e-9]))[0])
        self.assertGreaterEqual(hi, 0.0)
        self.assertLess(lo, 0.0)
        self.assertLess(hi, 4.0 * 0.01 + 1e-9)          # 一个分位台阶（0.01 × 系数）以内

    def test_no_solution_and_lower_bound(self):
        row = synth_row()
        fn_neg = lambda s: cu.pred_bid_at(row, s, synth_fit("pooled", 0.0, -5.0), None)  # noqa: E731
        b = cu.breakeven_sigma(fn_neg, 0.0)
        self.assertEqual(b["flag"], "无解")
        self.assertTrue(np.isnan(b["sigma"]))
        self.assertLess(b["fmax"], 0.0)
        fn_pos = lambda s: np.full(np.atleast_1d(s).shape, 1.0)  # noqa: E731
        self.assertEqual(cu.breakeven_sigma(fn_pos, 0.0)["flag"], "下界已满足")

    def test_saturation_flag(self):
        """G4 训练截断：G4 到达上界后 ŷ 不变，σ* 无解时标 SS_INSENSITIVE；上界放宽到网格外时不饱和，标记回到'无解'。"""
        row = synth_row()
        fit = synth_fit("pooled", g4_coef=0.5, intercept=-8.0)
        fit["prep"]["clip"] = {"G4": [-5.0, 3.0]}
        fn = lambda s: cu.pred_bid_at(row, s, fit, None)  # noqa: E731
        b = cu.breakeven_sigma(fn, 0.0)
        self.assertEqual(b["flag"], "无解")
        ch = cu.sigma_channel(row, fit, None, "pooled")
        self.assertTrue(np.isfinite(ch["sat_sigma"]))
        g4s, bound = cu.g4_feature_at(row, np.array([ch["sat_sigma"], ch["sat_sigma"] * 0.999]), "pooled", fit, None)
        self.assertAlmostEqual(g4s[0], bound, places=9)
        self.assertLess(g4s[1], bound)
        # 饱和后 ŷ 恒定：预测 T1_bid + 半价差折算 在饱和点与网格上端相同
        sig = np.array([ch["sat_sigma"], 2.0, cu.SIGMA_HI])
        yh, hs = cu.yhat_hs_at(row, sig, fit, None)
        np.testing.assert_allclose(yh, yh[0], atol=1e-12)
        np.testing.assert_allclose(fn(sig), yh - hs, atol=0)
        # G4 通道幅度 = 系数 × (上界 − 网格最小 σ 处的 G4)（标准化 std = 1）
        g_lo, _ = cu.g4_feature_at(row, cu.SIGMA_GRID[:1], "pooled", fit, None)
        self.assertAlmostEqual(ch["yhat_span"], 0.5 * (3.0 - g_lo[0]), places=9)
        self.assertEqual(cu.ss_flag(b["flag"], ch["sat_sigma"]), cu.SS_INSENSITIVE)
        fit2 = synth_fit("pooled", g4_coef=0.5, intercept=-8.0)
        fit2["prep"]["clip"] = {"G4": [-1e9, 1e9]}
        ch2 = cu.sigma_channel(row, fit2, None, "pooled")
        self.assertTrue(np.isnan(ch2["sat_sigma"]))
        self.assertEqual(cu.ss_flag("无解", ch2["sat_sigma"]), "无解")
        # 未饱和：通道幅度小于缺口 → 不敏感；大于缺口（而仍无解，如半价差抵消）→ 无解
        self.assertEqual(cu.ss_flag("无解", np.nan, 0.01, 5.0), cu.SS_INSENSITIVE)
        self.assertEqual(cu.ss_flag("无解", np.nan, 6.0, 5.0), "无解")
        self.assertEqual(cu.ss_flag("有解", ch["sat_sigma"]), "有解")
        # 特征盒上界 ≤ 目标时优先标 SS_BOX（与饱和无关）；上界 > 目标时回到饱和 / 幅度判断
        self.assertEqual(cu.ss_flag("无解", ch["sat_sigma"], box_max=-0.5, target=0.0), cu.SS_BOX)
        self.assertEqual(cu.ss_flag("无解", np.nan, 6.0, 5.0, box_max=0.3, target=0.5), cu.SS_BOX)
        self.assertEqual(cu.ss_flag("无解", ch["sat_sigma"], box_max=0.5, target=0.0), cu.SS_INSENSITIVE)
        self.assertEqual(cu.ss_flag("有解", np.nan, box_max=-0.5), "有解")

    def test_saturation_own_pct(self):
        """本股模型：G4 分位到 1 后饱和。"""
        row = synth_row()
        fit = synth_fit("own", g4_coef=0.01, intercept=-5.0)
        ref = FakeRef()
        ch = cu.sigma_channel(row, fit, ref, "own")
        self.assertTrue(np.isfinite(ch["sat_sigma"]))
        f, bound = cu.g4_feature_at(row, np.array([ch["sat_sigma"], cu.SIGMA_HI]), "own", fit, ref)
        np.testing.assert_allclose(f, [bound, bound])

    def test_quote_shift_identity(self):
        row = synth_row()
        mid, bid, vs = cu.quote_at(row, np.array([row.sigma_K, row.sigma_K + 0.1]))
        self.assertAlmostEqual(mid[0], row.mid, places=12)
        self.assertAlmostEqual(bid[0], row.bid, places=12)
        self.assertAlmostEqual(mid[1] - bid[1], row.mid - row.bid, places=12)
        self.assertGreater(mid[1], mid[0])


# ================================================================== 2. score_quotes 拒绝
def q_of(**kw):
    """合成报价行；标的价缺省 = 抄录时刻的'最近收盘'（R_SPOT 的参照），因此缺省行只因被测条件被拒。"""
    tk = kw.pop("ticker", "MU")
    ts = sq.parse_time(kw.pop("time", "2026-09-25 15:30"), kw.pop("tz", None))
    _, c, _ = sq.latest_close(tk, ts if ts is not None else common.ASOF)
    S = kw.pop("underlying", c)
    base = {"ticker": tk, "expiry": pd.Timestamp("2026-10-30"), "strike": round(S * 1.05, 2), "bid": 5.0, "ask": 5.5,
            "iv": np.nan, "oi": 1000.0, "underlying": S, "ts": ts}
    # 缺省 IV = 由缺省报价的 mid 反解（与 R_IV_MID 同口径），因此缺省行不因 IV 被拒
    if tk in cu.T14 and ts is not None and np.isfinite(S):
        base["iv"] = sq.mid_iv(tk, pd.Timestamp(ts.date()), base["expiry"], base["strike"], base["bid"], base["ask"], S)
    base.update(kw)
    return base


class TestRefusal(unittest.TestCase):
    def test_accept_baseline(self):
        self.assertEqual(sq.refusal_codes(q_of()), [])

    def test_time(self):
        self.assertIn("R_TIME", sq.refusal_codes(q_of(time="2026-09-25 17:05")))
        self.assertIn("R_TIME", sq.refusal_codes(q_of(time="2026-09-25 09:29")))
        self.assertIn("R_TIME", sq.refusal_codes(q_of(time="2026-09-26 11:00")))       # 周六
        self.assertEqual(sq.refusal_codes(q_of(time="2026-09-25 09:30")), [])
        self.assertEqual(sq.refusal_codes(q_of(time="2026-09-25 16:00")), [])
        # 新加坡时间 2026-09-26 03:30 = 美东 2026-09-25 15:30
        self.assertEqual(sq.refusal_codes(q_of(time="2026-09-26 03:30+08:00")), [])
        self.assertEqual(sq.refusal_codes(q_of(time="2026-09-26 03:30", tz="Asia/Singapore")), [])
        self.assertIn("R_TIME", sq.refusal_codes(q_of(time="2026-09-25 15:30+08:00")))
        self.assertIn("R_TIME", sq.refusal_codes(q_of(time="不是时间")))

    def test_time_without_date(self):
        """只有钟点的抄录时间不能补上运行当天的日期：parse_time → None，行按 R_PARSE、R_TIME 拒绝。"""
        for x in ("15:30", "3:30 PM", "15:30:00", "Sep 25 15:30"):
            self.assertIsNone(sq.parse_time(x), x)
            codes = sq.refusal_codes(q_of(time=x, underlying=100.0))
            self.assertIn("R_PARSE", codes)
            self.assertIn("R_TIME", codes)
        for x in ("2026-09-25 15:30", "2026/09/25 15:30", "09/25/2026 15:30", "20260925 15:30:00"):
            self.assertEqual(sq.parse_time(x), pd.Timestamp("2026-09-25 15:30", tz="America/New_York"), x)

    def test_spot_reference(self):
        """'最近收盘'= 抄录时刻之前已发生的最后一个收盘：盘中用前一交易日收盘，16:00 起用当日收盘；本地数据缺该收盘 → R_STALE。"""
        s = common.sessions()
        prev = s[s.searchsorted(common.ASOF) - 1]
        d, c, st = sq.latest_close("MU", sq.parse_time("2026-09-25 15:30"))
        self.assertEqual((d, st), (prev, False))
        self.assertEqual(c, float(sg.price_table("MU").close_raw.loc[prev]))
        d, c, st = sq.latest_close("MU", sq.parse_time("2026-09-25 16:00"))
        self.assertEqual((d, st), (common.ASOF, False))
        # 下一交易日盘中：参照 = 快照日收盘，不过期
        nxt = s[s.searchsorted(common.ASOF) + 1]
        self.assertEqual(sq.latest_close("MU", sq.parse_time(f"{nxt.date()} 10:00"))[2], False)
        # 当日收盘不能作盘中抄录的参照：盘中标的价 = 当日收盘、偏离前收 > 2% 时应拒
        c_prev = float(sg.price_table("MU").close_raw.loc[prev])
        self.assertIn("R_SPOT", sq.refusal_codes(q_of(time="2026-09-25 15:30", underlying=c_prev * 1.03)))
        self.assertNotIn("R_SPOT", sq.refusal_codes(q_of(time="2026-09-25 16:00",
                                                          underlying=float(sg.price_table("MU").close_raw.loc[common.ASOF]))))
        # 评审样例：10-07、11-20 的抄录，本地最后一个收盘是 09-25 → 过期，拒绝
        _, c25, _ = sq.latest_close("MU", sq.parse_time("2026-09-25 16:00"))
        for tm, ex in (("2026-10-07 10:00", "2026-11-13"), ("2026-11-20 10:00", "2026-12-24")):
            d, _, st = sq.latest_close("MU", sq.parse_time(tm))
            self.assertTrue(st, tm)
            codes = sq.refusal_codes(q_of(time=tm, underlying=c25, expiry=pd.Timestamp(ex)))
            self.assertIn("R_STALE", codes)
            self.assertNotIn("R_SPOT", codes)

    def test_early_close(self):
        ec = [d for d in common.early_closes() if d >= common.ASOF]
        self.assertTrue(len(ec) > 0)
        d = ec[0].date()
        q_in = q_of(time=f"{d} 12:30")
        q_out = q_of(time=f"{d} 13:30")
        self.assertNotIn("R_TIME", sq.refusal_codes(q_in))
        self.assertIn("R_TIME", sq.refusal_codes(q_out))

    def test_spot(self):
        _, c, _ = sq.latest_close("MU", sq.parse_time("2026-09-25 15:30"))
        self.assertIn("R_SPOT", sq.refusal_codes(q_of(underlying=c * 1.021)))
        self.assertIn("R_SPOT", sq.refusal_codes(q_of(underlying=c * 0.979)))
        self.assertNotIn("R_SPOT", sq.refusal_codes(q_of(underlying=c * 1.019)))

    def test_bid_zero(self):
        self.assertIn("R_BID0", sq.refusal_codes(q_of(bid=0.0)))
        self.assertIn("R_BID0", sq.refusal_codes(q_of(bid=float("nan"))))
        self.assertNotIn("R_BID0", sq.refusal_codes(q_of(bid=0.05)))

    def test_other(self):
        self.assertIn("R_TICKER", sq.refusal_codes(q_of(ticker="AAPL", underlying=100.0)))
        self.assertIn("R_DTE", sq.refusal_codes(q_of(expiry=pd.Timestamp("2026-10-09"))))
        self.assertIn("R_OTM", sq.refusal_codes(q_of(strike=500.0)))
        self.assertIn("R_DATE", sq.refusal_codes(q_of(time="2026-09-24 15:30")))

    def test_parse(self):
        self.assertAlmostEqual(sq.parse_iv("62%"), 0.62)
        self.assertAlmostEqual(sq.parse_iv("62"), 0.62)
        self.assertAlmostEqual(sq.parse_iv(0.62), 0.62)
        self.assertTrue(np.isnan(sq.parse_iv("abc")))

    def test_oi_negative(self):
        self.assertIn("R_OI_NEG", sq.refusal_codes(q_of(oi=-1.0)))
        self.assertNotIn("R_OI_NEG", sq.refusal_codes(q_of(oi=0.0)))
        self.assertNotIn("R_OI_NEG", sq.refusal_codes(q_of(oi=float("nan"))))    # 留空允许
        self.assertEqual(sq.refusal_codes(q_of(oi=0.0)), [])

    def test_iv_range(self):
        for v in (0.009, 4.01, 4.5):
            self.assertIn("R_IV_RANGE", sq.refusal_codes(q_of(iv=v)), v)
            self.assertNotIn("R_IV_MID", sq.refusal_codes(q_of(iv=v)), v)   # 超出范围时不再比较 mid
        self.assertEqual(sq.refusal_codes(q_of(iv=float("nan"))), [])      # 留空允许：σ_K 由 mid 反解
        self.assertAlmostEqual(sq.parse_iv("450%"), 4.5)
        self.assertIn("R_IV_RANGE", sq.refusal_codes(q_of(iv=sq.parse_iv("450"))))

    def test_iv_mid(self):
        """抄录 IV 与由 mid 反解的 IV 相差 5 个波动率点处翻转；反解与 signals.candidates 同法。"""
        q0 = q_of()
        ivm = q0["iv"]
        self.assertTrue(np.isfinite(ivm))
        for dv, bad in ((0.049, False), (-0.049, False), (0.051, True), (-0.051, True)):
            codes = sq.refusal_codes(q_of(iv=ivm + dv))
            self.assertEqual("R_IV_MID" in codes, bad, (dv, codes))
        # 与 candidates 的 iv_mid 一致
        t, S = common.ASOF, q0["underlying"]
        ch = pd.DataFrame({"expiry": [q0["expiry"]], "strike": [q0["strike"]], "option_type": ["C"], "bid": [q0["bid"]],
                           "ask": [q0["ask"]], "implied_volatility": [np.nan]})
        c, _ = sg.candidates(ch, t, S, common.rate(t), ticker="MU", dte_range=cu.LIST_DTE)
        self.assertAlmostEqual(float(c.iv_mid.iloc[0]), ivm, places=10)
        # mid 反解不出 IV（mid 高于标的价）→ 拒绝
        S0 = q0["underlying"]
        self.assertIn("R_IV_MID", sq.refusal_codes(q_of(bid=S0 * 1.05, ask=S0 * 1.10, iv=0.6)))
        # bid/ask 无效时不做 mid 比较（交给 R_BID0 / 只列不判）
        self.assertNotIn("R_IV_MID", sq.refusal_codes(q_of(bid=6.0, ask=5.0, iv=0.6)))

    def test_file_level(self):
        """整个文件：零字节、只有空白、只有表头、表头加空行、缺必需列 → QuoteFileError；main 退出码 2，不写输出。"""
        hdr = "ticker,expiry,strike,bid,ask,IV,OI,time,underlying\n"
        cases = [("", "F_EMPTY"), ("  \n\n", "F_EMPTY"), (hdr, "F_NOROWS"), (hdr + ",,,,,,,,\n\n", "F_NOROWS"),
                 ("ticker,expiry,strike,bid,ask\nMU,2026-10-30,1170,52.9,57\n", "F_COLS")]
        with tempfile.TemporaryDirectory() as d:
            for i, (body, code) in enumerate(cases):
                p = Path(d) / f"q{i}.csv"
                p.write_text(body, encoding="utf-8")
                with self.assertRaises(sq.QuoteFileError) as cm:
                    sq.read_quotes(p)
                self.assertEqual(cm.exception.code, code, body)
                self.assertIn(code, str(cm.exception))
                outp = Path(d) / f"q{i}_out.csv"
                with self.assertRaises(SystemExit) as ex:
                    sq.main([str(p), "--out", str(outp)])
                self.assertEqual(ex.exception.code, 2)
                self.assertFalse(outp.exists())

    def test_file_refusals(self):
        """整份文件：拒绝行不评分；接受行给出三选一之一或不判断标签。"""
        _, c, _ = sq.latest_close("MU", sq.parse_time("2026-09-25 16:00"))
        rows = [
            {"ticker": "MU", "expiry": "2026-10-30", "strike": 1170, "bid": 52.9, "ask": 57.0, "IV": "63%", "OI": 300,
             "time": "2026-09-25 17:05", "underlying": c},
            {"ticker": "MU", "expiry": "2026-10-30", "strike": 1170, "bid": 52.9, "ask": 57.0, "IV": "63%", "OI": 300,
             "time": "2026-09-25 16:00", "underlying": round(c * 0.97, 2)},
            {"ticker": "MU", "expiry": "2026-10-30", "strike": 1170, "bid": 0, "ask": 57.0, "IV": "63%", "OI": 300,
             "time": "2026-09-25 16:00", "underlying": c},
            {"ticker": "MU", "expiry": "2026-10-30", "strike": 1170, "bid": 52.9, "ask": 57.0, "IV": "63%", "OI": 300,
             "time": "15:30", "underlying": c},
        ]
        # IV 取各行自身报价由 mid 反解的值，使每行只因被测条件被拒
        for x in rows:
            ts = sq.parse_time(x["time"])
            d0 = pd.Timestamp(ts.date()) if ts is not None else common.ASOF
            v = sq.mid_iv("MU", d0, x["expiry"], x["strike"], 52.9, 57.0, x["underlying"])
            x["IV"] = f"{v * 100:.4f}%"
        base = dict(rows[0], time="2026-09-25 16:00")
        rows += [dict(base, OI=-5), dict(base, IV=f"{float(base['IV'].rstrip('%')) + 10:.4f}%"), dict(base, IV="450%")]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "q.csv"
            pd.DataFrame(rows).to_csv(p, index=False)
            out = sq.score_file(p, refs=_refs(), engine=_engine())
        self.assertEqual(list(out.decision), [sq.DECISION_REFUSED] * 7)
        self.assertEqual(list(out.reason_codes), ["R_TIME", "R_SPOT", "R_BID0", "R_PARSE|R_TIME", "R_OI_NEG", "R_IV_MID",
                                                  "R_IV_RANGE"])

    def test_unparseable_fields(self):
        """IV、OI、bid、ask 填了却无法解析：记 R_PARSE 并写明字段与原文，不当作留空（IV 不改由 mid 反解、OI 不当未知、
        bid 不记 R_BID0）；屏幕写“<字段> 无法解析”，不写“IV 未填”。留空的 IV、OI 仍照常评分（翻转对照）。"""
        _, c, _ = sq.latest_close("MU", sq.parse_time("2026-09-25 16:00"))
        good = {"ticker": "MU", "expiry": "2026-10-30", "strike": 1170, "bid": 52.9, "ask": 57.0, "IV": "", "OI": 300,
                "time": "2026-09-25 16:00", "underlying": c}
        cases = [("IV", "abc", "IV 无法解析：abc"), ("IV", "nan", "IV 无法解析：nan"), ("OI", "abc", "OI 无法解析：abc"),
                 ("bid", "x", "bid 无法解析：x"), ("ask", "5,5x", "ask 无法解析：5,5x")]
        rows = [dict(good, **{f: v}) for f, v, _ in cases] + [dict(good), dict(good, OI="")]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "q.csv"
            pd.DataFrame(rows).to_csv(p, index=False)
            qs = sq.read_quotes(p)
            out = sq.score_file(p, refs=_refs(), engine=_engine(), quotes=qs)
        for i, (f, v, msg) in enumerate(cases):
            r = out.iloc[i]
            self.assertEqual(r.decision, sq.DECISION_REFUSED, (f, v))
            self.assertIn("R_PARSE", r.reason_codes.split("|"), (f, v))
            self.assertNotIn("R_BID0", r.reason_codes, (f, v))
            self.assertIn(msg, r.reason_text, (f, v))
            scr = "\n".join(sq.screen_lines(next(out.iloc[[i]].itertuples())))
            self.assertIn(f"{f} 无法解析", scr, scr)
            self.assertNotIn("IV 未填", scr) if f == "IV" else None
            for bad in FORBIDDEN:
                self.assertNotIn(bad, scr.replace(msg, ""), scr)
        for i in (len(cases), len(cases) + 1):          # 留空：不记 R_PARSE，照常评分
            r = out.iloc[i]
            self.assertNotEqual(r.decision, sq.DECISION_REFUSED, r.reason_text)
            self.assertNotIn("R_PARSE", str(r.reason_codes))
        scr = "\n".join(sq.screen_lines(next(out.iloc[[len(cases)]].itertuples())))
        self.assertIn("IV 未填（由 mid 反解）", scr)
        self.assertNotIn("无法解析", scr)
        # bid 留空（不是填错）仍记 R_BID0，不记 R_PARSE
        q = [x for x in qs if x["row"] == 1][0]
        q2 = dict(q, bid=float("nan"), bad_fields=[], parse_issues=[])
        self.assertEqual(sq.refusal_codes(q2).count("R_BID0"), 1)
        self.assertNotIn("R_PARSE", sq.refusal_codes(q2))


# ================================================================== 3. 三选一
BASE = dict(applicable=True, scope=cu.SCOPE_SCORE, model="own", pred_bid=0.5,
            top30={"ok": True, "n": 100, "thr": 0.2, "frac_below": 0.8}, path_ci_lo=np.nan, path_has_ci=False,
            t3_flag="≈", t3_borrowed=False, cross=False, ticker="MU", cap_ratio20=0.1)


def dec(**kw):
    a = dict(BASE)
    a.update(kw)
    return cu.decide(**a)


class TestDecide(unittest.TestCase):
    def test_sell(self):
        d, c = dec()
        self.assertEqual(d, cu.DEC_SELL)
        self.assertEqual(c, [])

    def test_flip_each_condition(self):
        self.assertEqual(dec(pred_bid=-0.1)[0], cu.DEC_NONE)
        self.assertIn("A_PRED", dec(pred_bid=-0.1)[1])
        self.assertEqual(dec(top30={"ok": True, "n": 100, "thr": 0.9, "frac_below": 0.5})[0], cu.DEC_NONE)
        self.assertIn("A_TOP30", dec(top30={"ok": True, "n": 100, "thr": 0.9, "frac_below": 0.5})[1])
        self.assertIn("A_HIST", dec(top30={"ok": False, "n": 10, "thr": np.nan, "frac_below": 0.9})[1])
        d, c = dec(t3_flag="LMT 显著", ticker="INTC", cross=True)
        self.assertEqual(d, cu.DEC_LMT)
        for k in ("B_LMT", "X_INTC", "X_EARN"):
            self.assertIn(k, c)
        d, c = dec(cap_ratio20=0.30)
        self.assertEqual(d, cu.DEC_NONE)
        self.assertIn("C_CAP", c)
        self.assertIn("C_CAP", dec(cap_ratio20=np.inf)[1])
        self.assertIn("C_OI_NA", dec(cap_ratio20=np.nan)[1])
        self.assertEqual(dec(cap_ratio20=0.25)[0], cu.DEC_SELL)            # 边界：≤ 25%
        # (a) 与 (b) 都不满足 → 不操作（不是挂限价单）
        self.assertEqual(dec(pred_bid=-1.0, t3_flag="LMT 显著")[0], cu.DEC_NONE)
        # (a) 满足、(b) 不满足、(c) 不满足 → 挂限价单
        self.assertEqual(dec(t3_flag="LMT 显著", cap_ratio20=5.0)[0], cu.DEC_LMT)
        self.assertEqual(dec(t3_flag="CC 显著")[0], cu.DEC_SELL)
        self.assertIn("B_NA", dec(t3_flag="")[1])

    def test_pooled_path(self):
        base = dict(model="pooled", top30=None)
        self.assertEqual(dec(**base, path_ci_lo=0.01, path_has_ci=True)[0], cu.DEC_SELL)
        d, c = dec(**base, path_ci_lo=-0.01, path_has_ci=True)
        self.assertEqual(d, cu.DEC_NONE)
        self.assertIn("A_PATH", c)
        self.assertIn("A_PATH_NA", dec(**base, path_ci_lo=np.nan, path_has_ci=False)[1])
        self.assertIn("X_BORROW_MODEL", dec(**base, path_ci_lo=0.01, path_has_ci=True)[1])
        self.assertIn("A_NOPRED", dec(model="")[1])

    def test_scopes(self):
        self.assertEqual(dec(applicable=False)[0], cu.DEC_NA)
        self.assertEqual(dec(applicable=False, scope=cu.SCOPE_LONG)[1], ["N_NOPOS", "S_LONG"])
        self.assertEqual(dec(scope=cu.SCOPE_LONG)[0], cu.SCOPE_LONG)
        self.assertEqual(dec(scope=cu.SCOPE_LIST, list_code="L_SPREAD"), (cu.SCOPE_LIST, ["L_SPREAD"]))

    def test_reason_text(self):
        self.assertIn("LMT 显著", cu.reason_text(["B_LMT"]))
        self.assertEqual(cu.reason_text([]), "")


# ================================================================== 门槛、分位、路径、求根
class TestPieces(unittest.TestCase):
    def test_top30_matches_rule(self):
        rng = np.random.default_rng(1)
        for n in (26, 27, 50, 101):
            h = rng.normal(size=n)
            tp = cu.top30_threshold(h)
            self.assertTrue(tp["ok"])
            thr = tp["thr"]
            self.assertGreaterEqual(cu.frac_below(h, thr + 1e-12), 1 - rl.TOP_SHARE)
            self.assertLess(cu.frac_below(h, thr), 1 - rl.TOP_SHARE)
            # 与 rule.rule_flags 同一定义
            sel = pd.DataFrame({"ticker": "X", "t": pd.date_range("2020-01-01", periods=n + 1, freq="W"),
                                "p": np.r_[h, thr + 1e-9]})
            f = rl.rule_flags(sel, "p").iloc[-1]
            self.assertTrue(bool(f.trigger) == bool(thr + 1e-9 > 0))
        self.assertFalse(cu.top30_threshold(np.arange(25.0))["ok"])

    def test_g4ref_matches_pit(self):
        refs = _refs()
        ad = refs["alldays"]
        t = common.ASOF
        ref = cu.G4Ref(ad, "MU", t)
        ra = ad[(ad.ticker == "MU") & (ad.t < t)]
        x = np.array([-20.0, 0.0, 5.0, 12.8, 40.0])
        p, _, _ = sg.pit_percentile(ra.t.values, ra.G4.values, np.full(len(x), np.datetime64(t)), x)
        np.testing.assert_allclose(ref.pct(x), p, rtol=0, atol=1e-15)

    def test_hedged_pnl_matches_signals(self):
        rng = np.random.default_rng(7)
        L = 20
        S0 = 100.0
        path = S0 * np.exp(np.cumsum(np.r_[0.0, rng.normal(0, 0.03, L)]))
        days = common.sessions()[common.sessions() >= common.ASOF][:L + 1]
        times = (days - days[0]).days.values / 365.0
        e = days[-1]
        tau = (e - days[:-1]).days.values / 365.0
        K = np.array([100.0, 110.0])
        sig = np.array([0.5, 0.6])
        r = 0.04
        prem = np.array([4.0, 1.5])
        H = sg.hedge_pnl(path, times, tau, K, sig, r)
        ref = sg.t1_value(prem, np.maximum(path[-1] - K, 0), H, r, times[-1]) / S0
        R = (path / S0)[None, :]
        TR = (path[1:] / path[:-1])[None, :]
        got = cu.hedged_pnl(R, TR, times, tau, K / S0, sig, r, prem / S0, common.FEE / S0)[0]
        np.testing.assert_allclose(got, ref, rtol=0, atol=1e-12)

    def test_solve_path_sigma(self):
        tgt = np.array([0.3, 0.8, 1e-3, 9.0])
        fn = lambda s: (s - tgt) * (1 + s)  # noqa: E731
        root, flag = cu.solve_path_sigma(fn, len(tgt))
        self.assertEqual(list(flag), ["有解", "有解", "下界已满足", "无解"])
        np.testing.assert_allclose(root[:2], tgt[:2], atol=1e-4)
        self.assertEqual(root[2], cu.SIGMA_LO)
        self.assertTrue(np.isnan(root[3]))

    def test_stratum_now_matches_hist_payoff(self):
        for tk in ("MU", "INTC", "LITE", "MRVL", "CBRS"):
            for e in ("2026-10-02", "2026-10-23", "2026-11-20", "2026-12-18"):
                a = cu.stratum_now(tk, common.ASOF, pd.Timestamp(e))
                b = hp.current_event(tk, pd.Timestamp(e))
                self.assertEqual(a["stratum"], b["stratum"], (tk, e))
                self.assertEqual(a["n_ex"], b["n_ex"])

    def test_decision_stratum_uncertain(self):
        """G7'不确定'按跨：点估计层为'不含财报'的到期，决策层改为含财报的层；'跨'/'不跨'时就是点估计层。"""
        et = {tk: sg.earnings_table(tk) for tk in ("BE", "TEM")}
        n_changed = 0
        for tk in ("BE", "TEM"):
            for e in pd.date_range("2026-10-16", "2026-11-13", freq="W-FRI"):
                st = sg.earnings_state(tk, common.ASOF, e, et[tk])["state"]
                ds = cu.decision_stratum(tk, common.ASOF, e, st)
                pt = cu.stratum_now(tk, common.ASOF, e)["stratum"]
                self.assertEqual(ds["point"], pt)
                if st == sg.EARN_UNCERTAIN:
                    self.assertNotEqual(ds["decision"], "none", (tk, e))
                    self.assertGreaterEqual(cu.EXPOSURE[ds["decision"]], cu.EXPOSURE[pt])
                    n_changed += int(ds["decision"] != pt)
                else:
                    self.assertEqual(ds["decision"], pt)
                    self.assertEqual(cu.decision_stratum(tk, common.ASOF, e, None)["decision"], pt)
        self.assertGreater(n_changed, 0)                  # 评审指出的 BE 10-23、TEM 10-30
        self.assertEqual(cu.decision_stratum("BE", common.ASOF, pd.Timestamp("2026-10-23"), sg.EARN_UNCERTAIN)["decision"],
                         "earn2")
        self.assertEqual(cu.decision_stratum("BE", common.ASOF, pd.Timestamp("2026-10-23"), sg.EARN_NONE)["decision"],
                         "none")

    def test_pool_scaling(self):
        eng = _engine()
        f = eng.frame("AVGO", 20)
        g = eng.paths("AVGO", 20, 0.8)
        ok = np.isfinite(f["sig0"]) & (f["sig0"] > 0)
        self.assertEqual(len(g["i"]), int(ok.sum()))
        rv_raw = np.sqrt(np.mean(f["X"][ok] ** 2, axis=1))
        rv_s = np.sqrt(np.mean(np.diff(np.log(g["R"]), axis=1) ** 2, axis=1))
        np.testing.assert_allclose(rv_s, rv_raw * g["scale"], rtol=1e-10)

    def test_capacity(self):
        pos = pd.DataFrame({"contracts_20pct": [100], "contracts_30pct": [150], "shares_13f": [1]}, index=["X"])
        self.assertEqual(cu.capacity(pos, "X", 400)["cap_20"], "够")
        self.assertEqual(cu.capacity(pos, "X", 399)["cap_20"], "容量不足")
        self.assertEqual(cu.capacity(pos, "X", 500)["cap_30"], "容量不足")
        self.assertEqual(cu.capacity(pos, "X", 0)["cap_20"], "容量不足")
        self.assertEqual(cu.capacity(pos, "X", np.nan)["cap_20"], "持仓量未知")


# ================================================================== 模型在特征盒上的上界
class TestBox(unittest.TestCase):
    def test_bound_is_max_over_corners(self):
        """yhat_box 的上界等于特征盒顶点上的最大 ŷ（线性模型，逐特征取端点），且随机内点都不超过它。"""
        rng = np.random.default_rng(3)
        for m in ("own", "pooled"):
            feats = md.ALL_MODELS[m]["features"]
            fit = synth_fit(m, g4_coef=0.3, intercept=-0.5)
            fit["coef"] = list(rng.normal(0, 1, len(feats)))
            fit["prep"]["mean"] = {f: float(rng.normal()) for f in feats}
            fit["prep"]["std"] = {f: float(rng.uniform(0.5, 2)) for f in feats}
            if m == "pooled":
                fit["prep"]["clip"] = {"G3": [0.7, 1.3], "G4": [-20.0, 15.0], "G6": [0.8, 1.3], "H4_evr": [0.0, 1.6]}
            box = cu.feature_box(fit, 3.0)
            b = cu.yhat_box(fit, box)
            X = np.array([[box[f][0] if rng.random() < 0.5 else box[f][1] for f in feats] for _ in range(4000)])
            U = np.array([[rng.uniform(box[f][0], box[f][1]) for f in feats] for _ in range(4000)])
            mu = np.array([fit["prep"]["mean"][f] for f in feats])
            sd = np.array([fit["prep"]["std"][f] for f in feats])
            c = np.asarray(fit["coef"])
            yx = fit["intercept"] + ((X - mu) / sd) @ c
            yu = fit["intercept"] + ((U - mu) / sd) @ c
            self.assertLessEqual(yx.max(), b["max"] + 1e-12)
            self.assertLessEqual(yu.max(), b["max"] + 1e-12)
            self.assertGreaterEqual(yu.min(), b["min"] - 1e-12)
            best = np.array([box[f][1] if cc > 0 else box[f][0] for f, cc in zip(feats, c)])
            self.assertAlmostEqual(fit["intercept"] + ((best - mu) / sd) @ c, b["max"], places=10)

    def test_phrase_flips_with_bound(self):
        """合成拟合：上界 ≤ 0 → “不可达”；上界 > 0 → “可以成立”；一正一负 → 分别写。"""
        lo = {m: synth_fit(m, g4_coef=0.01, intercept=-5.0) for m in ("own", "pooled")}
        hi = {m: synth_fit(m, g4_coef=0.01, intercept=5.0) for m in ("own", "pooled")}

        def bounds(fits):
            out = {}
            for m, f in fits.items():
                if m == "pooled":
                    f["prep"]["clip"] = {"G3": [0.7, 1.3], "G4": [-20.0, 15.0], "G6": [0.8, 1.3], "H4_evr": [0.0, 1.6]}
                b = cu.yhat_box(f, cu.feature_box(f, 3.0))
                b["Y"] = 2026
                out[m] = b
            return out
        a = cu.box_phrase(bounds(lo))
        b = cu.box_phrase(bounds(hi))
        c = cu.box_phrase(bounds({"own": lo["own"], "pooled": hi["pooled"]}))
        self.assertIn("不可达", a)
        self.assertIn("都 ≤ 0", a)
        self.assertNotIn("不可达", b)
        self.assertIn("都 > 0", b)
        self.assertIn("本股模型的 ŷ 上界 ≤ 0", c)
        self.assertIn("借用同业模型的上界 > 0", c)
        for x in (a, b, c):
            self.assertNotIn("不表示任何 IV", x)
            self.assertNotIn("—", x)

    def test_real_fits_bound_predictions(self):
        """真实拟合：已生成的每张打分合约的 ŷ 与预测 T1_bid 都不超过所用模型的特征盒上界。"""
        p = OUT / "decisions.csv"
        if not p.exists():
            self.skipTest("decisions.csv 尚未生成")
        d = pd.concat([pd.read_csv(x) for x in OUT.glob("breakeven_iv_*.csv")], ignore_index=True)
        s = d[d.model_label.isin(["本股模型", "借用同业模型"])]
        self.assertGreater(len(s), 0)
        self.assertTrue((s.pred_T1_bid_vol <= s.yhat_box_max + 1e-12).all())
        self.assertTrue((s.pred_bid_max <= s.yhat_box_max + 1e-12).all())
        bd = cu.model_bounds(_refs(), common.ASOF)
        for m, lab in (("own", "本股模型"), ("pooled", "借用同业模型")):
            g = s[s.model_label == lab]
            if len(g):
                np.testing.assert_allclose(g.yhat_box_max, bd[m]["max"], rtol=0, atol=1e-12)
        # 上界 ≤ 0 时，判断里不会出现卖 call / 挂限价单
        if all(b["max"] <= 0 for b in bd.values()):
            self.assertFalse(d.decision.isin([cu.DEC_SELL, cu.DEC_LMT]).any())
            self.assertTrue((s.sigma_star_flag == cu.SS_BOX).all())


# ================================================================== 报告用语
def tab_of(flags=("≈", "LMT 显著"), t4=(0.3, 0.5), sstar=("无解", "无解"), pmax=(-1.0, -2.0), sat=(np.nan, np.nan),
           kind=("组", "组"), cc_ok=(False, False), span=(0.01, 0.01), box=(np.nan, np.nan)):
    n = len(flags)
    return pd.DataFrame({"T4": list(t4), "t3_flag": list(flags), "t3_kind": list(kind), "t3_cc_wording_ok": list(cc_ok),
                         "model_label": ["本股模型"] * n, "yhat_box_max": list(box), "sigma_K": [0.65] * n,
                         "path_basis": ["本名"] * n, "sigma_path_scaled_mean0": [0.8] * n,
                         "sigma_path_scaled_mean0_flag": ["有解"] * n, "sigma_path_scaled_ci0": [0.9] * n,
                         "sigma_path_scaled_ci0_flag": ["有解"] * n,
                         "sigma_star_flag": list(sstar), "sigma_star": [0.5 if s == "有解" else np.nan for s in sstar],
                         "pred_bid_max": list(pmax), "sat_sigma": list(sat), "pred_beyond_lo": list(pmax),
                         "pred_beyond_hi": list(pmax), "pred_at_sat": list(pmax), "yhat_span": list(span),
                         "pred_T1_bid_vol": list(pmax), "sat_feature": ["G4_pct"] * n, "sat_bound": [1.0] * n,
                         "sigma_path_mean0": [0.6] * n, "sigma_path_mean0_flag": ["有解"] * n,
                         "sigma_path_ci0": [0.7] * n, "sigma_path_ci0_flag": ["有解", "无解"][:n]})


class TestWording(unittest.TestCase):
    def test_t4_with_t3(self):
        s = cu.t4_t3_phrase(tab_of())
        self.assertIn("T4", s)
        self.assertIn("T3", s)
        self.assertIn("LMT 显著 1 张", s)
        s2 = cu.t4_t3_phrase(tab_of(flags=("", "")))
        self.assertIn("无 T3 格 2 张", s2)

    def test_t3_wording_flips(self):
        """§6：名字层面一律“探索”；CC 显著随 cc_wording_ok 翻转；LMT 显著与 ≈ 不受 cc_wording_ok 影响。"""
        self.assertEqual(cu.t3_wording("CC 显著", "组", True), "CC 显著")
        self.assertEqual(cu.t3_wording("CC 显著", "组", False), "CI 下限 > 0（未满足 §6 措辞条件）")
        self.assertEqual(cu.t3_wording("CC 显著", "名字", True), "探索：CC 显著")
        self.assertEqual(cu.t3_wording("CC 显著", "名字", False), "探索：CI 下限 > 0（未满足 §6 措辞条件）")
        self.assertEqual(cu.t3_wording("LMT 显著", "名字", False), "探索：LMT 显著")
        self.assertEqual(cu.t3_wording("LMT 显著", "组", True), "LMT 显著")
        self.assertEqual(cu.t3_wording("", "名字", True), "无 T3 格")
        a = cu.t4_t3_phrase(tab_of(flags=("CC 显著", "CC 显著"), cc_ok=(True, True)))
        b = cu.t4_t3_phrase(tab_of(flags=("CC 显著", "CC 显著"), cc_ok=(False, False)))
        c = cu.t4_t3_phrase(tab_of(flags=("CC 显著", "CC 显著"), cc_ok=(True, True), kind=("名字", "名字")))
        self.assertIn("CC 显著 2 张", a)
        self.assertNotIn("CC 显著", b)
        self.assertIn("未满足 §6 措辞条件", b)
        self.assertIn("探索：CC 显著 2 张", c)
        # 真实 t3_matrix：t3_cell 带出的层级与措辞条件和矩阵同格一致
        refs = _refs()
        lk, m = refs["t3"], refs["t3m"]
        for tk, dte, x, cross in (("INTC", 30, 0.20, True), ("LITE", 30, 0.10, False), ("BE", 40, 0.05, True),
                                  ("MU", 45, 0.30, False)):
            c3 = cu.t3_cell(lk, tk, dte, x, cross, m)
            if not c3["t3_flag"]:
                continue
            row = m.loc[(c3["t3_level"], c3["t3_dte_bin"], c3["t3_otm_bin"], c3["t3_earn"])]
            self.assertEqual(c3["t3_kind"], str(row.kind))
            self.assertEqual(c3["t3_cc_wording_ok"], bool(row.cc_wording_ok))
            self.assertEqual(c3["t3_wording"], cu.t3_wording(c3["t3_flag"], str(row.kind), bool(row.cc_wording_ok)))
            self.assertEqual(c3["t3_kind"] == "名字", c3["t3_wording"].startswith("探索："))

    def test_sigma_star_flips(self):
        a = cu.sigma_star_phrase(tab_of())
        self.assertIn("有解 0 张", a)
        self.assertIn("其余无解 2 张", a)
        self.assertNotIn("模型结构", a)
        self.assertNotIn("不表示任何 IV", a)
        b = cu.sigma_star_phrase(tab_of(sstar=("有解", "无解"), pmax=(1.0, -1.0)))
        self.assertIn("有解 1 张", b)
        c = cu.sigma_star_phrase(tab_of(sstar=(cu.SS_INSENSITIVE, cu.SS_INSENSITIVE), sat=(0.7, 1.8)))
        self.assertIn(f"“{cu.SS_INSENSITIVE}” 2 张", c)
        self.assertIn("2 张 G4 特征在 σ 中位数", c)
        d = cu.sigma_star_phrase(tab_of(sstar=(cu.SS_BOX, cu.SS_BOX), box=(-0.3, -1.2)))
        self.assertIn(f"“{cu.SS_BOX}” 2 张", d)
        self.assertIn("ŷ 上界 -1.200 到 -0.300", d)
        self.assertIn("ŷ 上界 -0.300 个波动率点", cu.sigma_star_phrase(tab_of(sstar=(cu.SS_BOX, cu.SS_BOX), box=(-0.3, -0.3))))

    def test_unsaturated_no_dash(self):
        """只有未饱和的无解行：不出现饱和句，也不出现“—”；幅度与缺口的比较号随数据翻转。"""
        t = tab_of(sstar=(cu.SS_INSENSITIVE, cu.SS_INSENSITIVE), pmax=(-8.0, -9.0), span=(0.0101, 0.0101))
        s = cu.sigma_star_phrase(t)
        self.assertNotIn("—", s)
        self.assertNotIn("处到达上界", s)
        self.assertIn("2 张 G4 未到达上界，G4 通道幅度 0.010 < 缺口 8.50", s)
        t2 = tab_of(sstar=("无解", "无解"), pmax=(-0.5, -0.5), span=(3.0, 3.0))
        self.assertIn("G4 通道幅度 3.000 ≥ 缺口 0.50", cu.sigma_star_phrase(t2))
        # 一张饱和、一张未饱和：两句都出现
        t3 = tab_of(sstar=(cu.SS_INSENSITIVE, cu.SS_INSENSITIVE), sat=(0.7, np.nan))
        s3 = cu.sigma_star_phrase(t3)
        self.assertIn("1 张 G4 特征在 σ 中位数 70.0% 处到达上界", s3)
        self.assertIn("1 张 G4 未到达上界", s3)
        self.assertNotIn("—", s3)

    def test_model_free_labels(self):
        """价格路径 σ 按窗口口径分开标注：原始本名窗口 = 按 2018 年以来本股实现波动；σ̂ 标准化本名窗口另列。"""
        t = tab_of()
        s = cu.model_free_phrase(t)
        self.assertIn(f"按 {hp.SAMPLE_START.year} 年以来本股实现波动的盈亏平衡 σ", s)
        self.assertIn("按当前 σ̂ 标准化本名窗口的盈亏平衡 σ", s)
        self.assertNotIn("不依赖模型的盈亏平衡 IV", s)
        t["path_basis"] = "同业池"
        self.assertIn("按同业池窗口", cu.model_free_phrase(t))
        self.assertNotIn("本股实现波动", cu.model_free_phrase(t))
        # 通道说明：饱和 / 未饱和两种写法
        t = tab_of(sat=(0.7, np.nan))
        self.assertIn("G4 分位到达 1", cu.channel_phrase(t, "本股模型"))
        self.assertIn("未到达上界", cu.channel_phrase(tab_of(), "本股模型"))

    def test_report_t4_lines(self):
        p = OUT / "CURRENT.md"
        if not p.exists():
            self.skipTest("CURRENT.md 尚未生成")
        txt = p.read_text(encoding="utf-8")
        self.assertIn("示例，已过期（2026-09-25 收盘报价）", txt)
        for line in txt.splitlines():
            if "T4" in line:
                self.assertIn("T3", line, line)
        for bad in ("增厚收益", "额外收益"):
            self.assertNotIn(bad, txt)



# ================================================================== §0 结论（由数据生成，随输入翻转）
def bounds_of(own_max=-1.0, pooled_max=-0.3):
    def b(mx, a):
        return {"max": mx, "min": mx - 5, "intercept": a, "Y": 2026, "g4_feature": "G4", "g4_coef_std": 0.01,
                "g4_range": 0.02, "g4_need": np.nan, "g4_box_hi": 15.0, "contrib_max": {}}
    return {"own": b(own_max, own_max - 0.05), "pooled": b(pooled_max, pooled_max - 1.5)}


def sc_of(decisions=(cu.DEC_NONE, cu.DEC_NONE), flags=("≈", "LMT 显著"), ratio=(0.1, 0.5)):
    n = len(decisions)
    return pd.DataFrame({"decision": list(decisions), "model_label": ["本股模型", "借用同业模型"][:n] * (n // 2 or 1),
                         "yhat_mid_vol": [-1.0] * n, "pred_T1_bid_vol": [-3.0] * n, "t3_flag": list(flags),
                         "ratio_20": list(ratio), "top30_n": [30] * n, "path_ci_lo": [0.01, -0.01][:n]})


class TestVerdict(unittest.TestCase):
    def test_unreachable(self):
        L = cu.verdict_lines(bounds_of(), sc_of(), _refs()["fits"])
        txt = "\n".join(L)
        self.assertTrue(L[0].startswith("- **结论：用 2026 年的拟合，任何报价都满足不了条件 (a)"))
        self.assertIn(f"判断全部是“{cu.DEC_NONE}”", txt)
        self.assertIn("照交易系统在 K 挂限价单", L[0])
        self.assertIn("要让结论不同", txt)
        self.assertIn("至少提高 1.000 个波动率点", txt)
        self.assertIn("至少提高 0.300 个波动率点", txt)
        # bounds_of：本股特征合计 0.05（门槛约为零），借用同业特征合计 1.5（门槛 -1.5，不必转为正）
        self.assertIn("本股模型的特征合计最多加 0.050，截距须高于 -0.050", txt)
        self.assertIn("借用同业模型的特征合计最多加 1.500，截距须高于 -1.500", txt)
        self.assertIn("收窄到约 -1.50，仍可为负，不必转为正", txt)
        self.assertNotIn("整体转为正，(a) 才可能成立", txt)
        self.assertIn(str(md.first_session(2027).date()), txt)
        # (b)(c) 的假设分布：≈ 且容量够 → 1 张卖 call；LMT 显著 → 1 张挂限价单
        self.assertIn("容量够的 1 张", txt)
        self.assertIn("没有格的 1 张会是“挂限价单”", txt)
        for bad in ("nan", "—", "（）"):
            self.assertNotIn(bad, txt)

    def test_threshold_phrase(self):
        """截距门槛 = −(max − intercept)，逐模型由数据定措辞：特征合计超过 |截距| 以内时门槛为负（不必转为正）；
        约为零；为正；截距已高于门槛。"""
        def b(mx, a):
            return {"max": mx, "intercept": a}
        fits = {"pooled": {2026: {"ybar_train_w": -2.17}}}
        t = cu.threshold_phrase("pooled", b(-0.306, -2.083), fits)       # 合并模型：特征合计 +1.777
        self.assertAlmostEqual(cu.intercept_threshold(b(-0.306, -2.083)), -1.777, places=9)
        self.assertIn("截距须高于 -1.777", t)
        self.assertIn("从现在的 -2.17 收窄到约 -1.78", t)
        self.assertIn("不必转为正", t)
        t = cu.threshold_phrase("own", b(-1.175, -1.219))                 # 特征合计 +0.044：约为零
        self.assertIn("截距须高于 -0.044", t)
        self.assertIn("升到约 0，即大体转为正", t)
        self.assertNotIn("不必转为正", t)
        t = cu.threshold_phrase("own", b(-2.0, -1.5))                     # 特征合计为负：须转为正并高于门槛
        self.assertIn("转为正，并高于约 0.50", t)
        t = cu.threshold_phrase("pooled", b(0.5, -1.0))                   # 特征合计 1.5 > |截距| 1.0
        self.assertIn("截距已高于门槛", t)
        self.assertNotIn("转为正", t)
        for x in (t,):
            for bad in ("nan", "—", "（）"):
                self.assertNotIn(bad, x)

    def test_flip_reachable(self):
        for own, pooled, has_no in ((0.2, -0.3, True), (0.2, 0.1, False), (-0.2, 0.1, True)):
            L = cu.verdict_lines(bounds_of(own, pooled), sc_of())
            self.assertEqual(len(L), 1)
            self.assertIn("(a) 在特征取值足够有利时可以成立", L[0])
            self.assertNotIn("任何报价都满足不了", L[0])
            self.assertEqual("用它打分的合约都满足不了 (a)" in L[0], has_no)

    def test_contradiction_raises(self):
        with self.assertRaises(RuntimeError):
            cu.verdict_lines(bounds_of(), sc_of(decisions=(cu.DEC_SELL, cu.DEC_NONE)))

    def test_report_section0(self):
        p = OUT / "CURRENT.md"
        if not p.exists():
            self.skipTest("CURRENT.md 尚未生成")
        txt = p.read_text(encoding="utf-8")
        sec0 = txt.split("## 0. 要点", 1)[1].split("## 1.", 1)[0]
        first = [x for x in sec0.splitlines() if x.startswith("- ")][0]
        bd = cu.model_bounds(_refs(), common.ASOF)
        d = pd.read_csv(OUT / "decisions.csv")
        sc = d[d.scope == cu.SCOPE_SCORE]
        if all(b["max"] <= 0 for b in bd.values()):
            self.assertIn("任何报价都满足不了条件 (a)", first)
            self.assertTrue(set(sc.decision) <= {cu.DEC_NONE, cu.DEC_NA})
            self.assertIn(f"可判合约 {len(sc)} 张", first)
            self.assertIn("要让结论不同", sec0)
            for m, b in bd.items():
                self.assertIn(cu.threshold_phrase(m, b, _refs()["fits"]), sec0)
        else:
            self.assertIn("可以成立", first)


# ================================================================== 屏幕输出没有占位符
FORBIDDEN = ("nan", "NaN", "None", "NaT", "—", "（）", "()")


class TestScreen(unittest.TestCase):
    def test_all_missing_row(self):
        """所有字段缺失的行：只打平实标签，没有 nan、占位符或空括号。"""
        cols = sq.OUT_COLS
        for status, dec in ((sq.DECISION_REFUSED, sq.DECISION_REFUSED), ("已评分", cu.SCOPE_LIST),
                            ("已评分", cu.SCOPE_LONG), ("已评分", cu.DEC_NONE), ("已评分", cu.DEC_NA)):
            r = pd.DataFrame([{c: np.nan for c in cols}])
            r["row"], r["status"], r["decision"] = 1, status, dec
            for ln in sq.screen_lines(next(r.itertuples())):
                for bad in FORBIDDEN:
                    self.assertNotIn(bad, ln, (dec, ln))

    def test_scored_file_screen(self):
        """真实评分（可判、只列不判、53–70 天、IV 留空、无持仓、不在快照的到期、拒绝）的屏幕输出。"""
        t = common.ASOF
        S = float(sg.price_table("MU").close_raw.loc[t])
        tab = pd.read_csv(OUT / "breakeven_iv_MU.csv", parse_dates=["expiry"]) if (OUT / "breakeven_iv_MU.csv").exists() \
            else None
        if tab is None:
            self.skipTest("breakeven_iv_MU.csv 尚未生成")
        prim = tab[tab.quote_source == "DoltHub"]
        a = prim[prim.scope == cu.SCOPE_SCORE].iloc[0]
        lg = tab[tab.scope == cu.SCOPE_LONG].iloc[0]
        rows = []
        def row(x, **kw):
            d = {"ticker": "MU", "expiry": str(pd.Timestamp(x.expiry).date()), "strike": x.strike, "bid": x.bid,
                 "ask": x.ask, "IV": f"{x.sigma_K * 100:.4f}%", "OI": x.open_interest if np.isfinite(x.open_interest) else "",
                 "time": f"{t.date()} 16:00", "underlying": S}
            d.update(kw)
            return d
        rows.append(row(a))
        rows.append(row(a, IV=""))
        rows.append(row(a, bid=1.0, ask=5.0, IV=""))                 # 价差 > 50% → 只列不判
        rows.append(row(lg))
        rows.append(row(a, bid=0))
        mxl = pd.read_csv(OUT / "breakeven_iv_MXL.csv", parse_dates=["expiry"]).iloc[0]
        S_m = float(sg.price_table("MXL").close_raw.loc[t])
        rows.append({**row(mxl), "ticker": "MXL", "underlying": S_m})
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "q.csv"
            pd.DataFrame(rows).to_csv(p, index=False)
            out = sq.score_file(p, refs=_refs(), engine=_engine())
        self.assertEqual(list(out.status), ["已评分"] * 4 + [sq.DECISION_REFUSED, "已评分"])
        self.assertEqual(out.decision.iloc[2], cu.SCOPE_LIST)
        for r in out.itertuples():
            lines = sq.screen_lines(r)
            for ln in lines:
                for bad in FORBIDDEN:
                    self.assertNotIn(bad, ln, ln)
        lst = sq.screen_lines(next(out.iloc[[2]].itertuples()))
        self.assertEqual(len(lst), 2)
        self.assertTrue(lst[1].strip().startswith("只列不判，不下判断"))
        for ln in sq.header_lines(out, _refs()):
            for bad in FORBIDDEN:
                self.assertNotIn(bad, ln)


# ================================================================== 输出一致性（需先运行 current.py 与 score_quotes.py）
class TestOutputs(unittest.TestCase):
    def test_features_match_alldays(self):
        p = OUT / "breakeven_iv_MU.csv"
        if not p.exists():
            self.skipTest("breakeven_iv_MU.csv 尚未生成")
        b = pd.read_csv(p, parse_dates=["expiry"])
        b = b[b.quote_source == "DoltHub"]
        ad = _refs()["alldays"]
        a = pd.read_parquet(cu.rp.ALLDAYS, columns=["ticker", "t", "expiry", "strike", "G4", "G4_pct", "G6_pct"])
        a = a[(a.ticker == "MU") & (a.t == common.ASOF)]
        m = b.merge(a, on=["expiry", "strike"], suffixes=("", "_ad"))
        self.assertGreater(len(m), 0)
        np.testing.assert_allclose(m.G4, m.G4_ad, rtol=1e-9)
        np.testing.assert_allclose(m.G4_pct, m.G4_pct_ad, rtol=1e-12)
        np.testing.assert_allclose(m.G6_pct, m.G6_pct_ad, rtol=1e-12)
        del ad

    def test_pred_reproduced_by_quote_shift(self):
        """报告的预测 T1_bid 与 pred_bid_at(σ_K) 相同（盈亏平衡 IV 的平移在 σ_K 处恒等）。"""
        refs = _refs()
        eng = _engine()
        t = common.ASOF
        S = float(sg.price_table("MU").close_raw.loc[t])
        r = common.rate(t)
        ch = cu.choose_chain("MU", t, S, r)
        day, cand = cu.day_context("MU", t, ch["chain"], S, r, refs)
        cand = cand[(cand.dte >= 25) & (cand.dte <= 52)].head(4)
        sc, _ = cu.score_contracts("MU", t, cand, day, refs, eng, sigma_star=False, path_roots=False)
        Y, fit = cu.fit_for(refs["fits"], "own", t)
        ref = cu.G4Ref(refs["alldays"], "MU", t)
        for _, row in sc.iterrows():
            self.assertEqual(row.model, "own")
            v = float(cu.pred_bid_at(row, np.array([row.sigma_K]), fit, ref)[0])
            self.assertAlmostEqual(v, row.pred_T1_bid_vol, places=9)

    def test_no_solution_consistent(self):
        p = OUT / "decisions.csv"
        if not p.exists():
            self.skipTest("decisions.csv 尚未生成")
        d = pd.concat([pd.read_csv(x) for x in OUT.glob("breakeven_iv_*.csv")], ignore_index=True)
        ns = d[d.sigma_star_flag.isin(cu.NOSOL)]
        self.assertTrue((ns.pred_bid_max < 0).all())
        box = d[d.sigma_star_flag == cu.SS_BOX]
        self.assertTrue((box.yhat_box_max <= 0).all())
        ins = d[d.sigma_star_flag == cu.SS_INSENSITIVE]
        self.assertTrue((np.isfinite(ins.sat_sigma) | (ins.yhat_span < -ins.pred_T1_bid_vol)).all())
        self.assertTrue((ins.yhat_box_max > 0).all())
        sat = ns[np.isfinite(ns.sat_sigma)]
        self.assertTrue((sat.pred_beyond_hi < 0).all())
        self.assertTrue(np.isnan(d.loc[d.sigma_star_flag == "无解", "sat_sigma"]).all())
        # 标准化本名窗口的 σ 根：有本名窗口的行都有标记；CBRS（上市不足 1 年）没有
        sc_all = d[d.scope.isin([cu.SCOPE_SCORE, cu.SCOPE_LONG])]
        self.assertTrue(sc_all.sigma_path_scaled_mean0_flag.notna().all())
        self.assertTrue((d.loc[d.ticker == "CBRS", "sigma_path_scaled_mean0_flag"].dropna() == "无本名窗口").all())
        # 决策层：G7'不确定'不再落在'不含财报'
        sc = d[d.scope == cu.SCOPE_SCORE]
        self.assertFalse(((sc.earn_state == sg.EARN_UNCERTAIN) & (sc.path_stratum == hp.STRATUM_SHORT["none"])).any())
        self.assertTrue((sc.loc[sc.earn_state != sg.EARN_UNCERTAIN, "path_stratum"].astype(str)
                         == sc.loc[sc.earn_state != sg.EARN_UNCERTAIN, "path_stratum_point"].astype(str)).all())
        sol = d[d.sigma_star_flag == "有解"]
        self.assertTrue((sol.sigma_star.between(cu.SIGMA_LO, cu.SIGMA_HI)).all())
        # 判断只在 25–52 天
        self.assertTrue(set(d.loc[d.dte > 52, "decision"]) <= {cu.SCOPE_LONG, cu.DEC_NA, cu.SCOPE_LIST})
        self.assertTrue(set(d.loc[d.ticker == "MXL", "decision"]) <= {cu.DEC_NA})
        self.assertTrue((d.label == cu.label_expired()).all())

    def test_coverage_cboe(self):
        """DoltHub 为主链时，表内仍覆盖 CHAIN_PATHS 链上每个（到期, 行权价）（DTE 25–70、K/S − 1 在 0–40%）；
        补充行标 Cboe 补充与 X_CBOE_FILL，信号来自 Cboe 链（G1 = Cboe 链平值 IV30），主链行的 G1 = 主链 IV30。"""
        p = OUT / "chain_compare.csv"
        if not p.exists():
            self.skipTest("chain_compare.csv 尚未生成")
        cmp_ = pd.read_csv(p)
        self.assertTrue((cmp_.n_cboe_covered == cmp_.n_cboe).all())
        self.assertTrue((cmp_.n_cboe_missing == 0).all())
        refs = _refs()
        t = common.ASOF
        for c in cmp_.itertuples():
            b = pd.read_csv(OUT / f"breakeven_iv_{c.ticker}.csv", parse_dates=["expiry"])
            S = float(sg.price_table(c.ticker).close_raw.loc[t])
            cp = cu.normalize_chain(pd.read_parquet(common.CHAIN_PATHS[c.ticker]))
            lst = cu.listing(cp, cp, t, S)
            self.assertTrue(cu.keys_of(lst) <= cu.keys_of(b), c.ticker)
            fill = b[b.quote_source == cu.SRC_FILL]
            self.assertEqual(len(fill), int(c.n_cboe_fill), c.ticker)
            if c.primary != cu.SRC_DOLT:
                self.assertEqual(len(fill), 0)
                self.assertTrue((b.quote_source == c.primary).all())
                continue
            self.assertEqual(len(b), int(c.n_primary) + int(c.n_cboe_fill))
            self.assertTrue(fill.reason_codes.astype(str).str.contains("X_CBOE_FILL").all())
            prim = b[b.quote_source == cu.SRC_DOLT]
            self.assertFalse(prim.reason_codes.astype(str).str.contains("X_CBOE_FILL").any())
            fs = fill[fill.scope != cu.SCOPE_LIST]
            np.testing.assert_allclose(fs.G1.astype(float), c.iv30_cboe, rtol=1e-12)
            ps = prim[prim.scope != cu.SCOPE_LIST]
            if len(ps):
                np.testing.assert_allclose(ps.G1.astype(float), c.iv30_dolthub, rtol=1e-12)
            self.assertFalse(cu.keys_of(fill) & cu.keys_of(prim))
        d = pd.read_csv(OUT / "decisions.csv")
        self.assertEqual(int((d.quote_source == cu.SRC_FILL).sum()), int(cmp_.n_cboe_fill.sum()))
        del refs

    def test_score_quotes_matches_current(self):
        a_p, d_p = OUT / "quotes_example_scored.csv", OUT / "decisions.csv"
        if not (a_p.exists() and d_p.exists()):
            self.skipTest("示例输出尚未生成")
        a = pd.read_csv(a_p, parse_dates=["expiry"])
        d = pd.read_csv(d_p, parse_dates=["expiry"])
        m = a[a.status == "已评分"].merge(d, on=["ticker", "expiry", "strike"], suffixes=("_q", "_d"))
        self.assertGreater(len(m), 0)
        self.assertTrue((m.decision_q == m.decision_d).all())
        self.assertTrue((m.reason_codes_q == m.reason_codes_d).all())
        np.testing.assert_allclose(m.pred_T1_bid_vol_q, m.pred_T1_bid_vol_d, atol=1e-9, equal_nan=True)
        self.assertEqual(int((a.status == sq.DECISION_REFUSED).sum()), 6)
        self.assertEqual(sorted(a.loc[a.status == sq.DECISION_REFUSED, "reason_codes"]),
                         ["R_BID0", "R_IV_MID", "R_IV_RANGE", "R_OI_NEG", "R_SPOT", "R_TIME"])
        # 接受的示例行：抄录 IV 与 mid 反解的 IV 相差不超过 5 个波动率点
        ok = a[a.status == "已评分"]
        self.assertTrue(((ok.iv - ok.iv_mid).abs() <= cu.IV_MID_TOL).all())
        # 表头照数据写出模型上界；上界都 ≤ 0 时写明“不可达”
        hl = sq.header_lines(a, _refs())
        self.assertTrue(any("ŷ 上界" in x for x in hl))
        bd = cu.model_bounds(_refs(), common.ASOF)
        self.assertEqual(any("不可达" in x for x in hl), all(b["max"] <= 0 for b in bd.values()))


# ================================================================== 共享对象
_R = {}


def _refs():
    if "refs" not in _R:
        _R["refs"] = cu.load_refs()
    return _R["refs"]


def _engine():
    if "eng" not in _R:
        _R["eng"] = cu.PathEngine()
    return _R["eng"]


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


if __name__ == "__main__":
    t0 = datetime.now(timezone.utc)
    prog = unittest.main(exit=False, verbosity=2)
    res = prog.result
    OUT.mkdir(parents=True, exist_ok=True)
    man = {"script": str(Path(__file__).resolve().relative_to(ROOT)), "run_utc": t0.isoformat(timespec="seconds"),
           "tests_run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
           "skipped": len(res.skipped), "ok": res.wasSuccessful(),
           "code_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in
                           [Path(__file__).resolve(), Path(cu.__file__).resolve(), Path(sq.__file__).resolve()]},
           "inputs_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in sorted(OUT.glob("*.csv"))}}
    (OUT / "run_manifest_test_current.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if res.wasSuccessful() else 1)
