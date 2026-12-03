"""cc14-rich A3 / A6 / T3 决策矩阵的测试（可直接作为脚本运行）。

  python3 -W ignore src/cc14/rich/tests/test_model.py

必测三项（任务要求）：
  1. 任何训练行的到期 e 都早于打分年年初（且 t < 年初）。
  2. 把数据截断到打分年年初（此后的行删除，年初时尚未到期的行目标置空）重估，系数、截距、λ 完全相同。
  3. 规则组与无条件组选的是同一张合约（交易表逐笔对照选约表；规则组交易都满足触发条件）。
另测：Holm 用 B_HIGH 次的 p 与蒙特卡罗区间（近阈值单列）；§2 R7 持仓组版本；T3 关键格的薄名字与 Holm 句翻转；A6 季度块取两组较小者（规则组季度少于 8 不报 CI）、排序结论随前视重估翻转；A3 检验族只计 mid 行；同期行触发率对不限季度的无条件组；差异清单在 MODEL.md §6 与两个运行清单中一致；T3 基金经理摘要随数据翻转；选约并列规则、历史前 30% 判定、非重叠序列、岭回归、自助点估计、半价差恒等式、用语随输入翻转、报告随输入翻转。
运行清单写到 research/cc14/rich/model/test_run_manifest_model.json。
"""
from __future__ import annotations

import hashlib
import json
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
from cc14.rich import model as md  # noqa: E402
from cc14.rich import rule as rl  # noqa: E402

_DF = None


def panel():
    global _DF
    if _DF is None:
        _DF = md.load_panel()
    return _DF


class TestTrainingWindow(unittest.TestCase):
    def test_no_training_row_expires_in_scoring_year(self):
        df = panel()
        for model in md.MODELS:
            for Y in md.YEARS:
                tr = df[md.train_mask(df, Y, model)]
                self.assertGreater(len(tr), 0, (model, Y))
                ys = md.year_start(Y)
                self.assertTrue((pd.to_datetime(tr.expiry) < ys).all(), (model, Y))
                self.assertTrue((pd.to_datetime(tr.e_session) < ys).all(), (model, Y))
                self.assertTrue((tr.t < ys).all(), (model, Y))

    def test_saved_fits_respect_window(self):
        fits = md.load_fits()
        for model, fy in fits.items():
            for Y, f in fy.items():
                self.assertLess(pd.Timestamp(f["max_train_expiry"]), md.year_start(Y))
                self.assertLess(pd.Timestamp(f["max_train_t"]), md.year_start(Y))

    def test_truncated_refit_identical(self):
        df = panel()
        for model in md.MODELS:
            for Y in (2022, 2024, 2026):
                full = md.fit_year(df, Y, model)
                ys = md.year_start(Y)
                tr = df[df.t < ys].copy()
                unknown = pd.to_datetime(tr.e_session) >= ys
                for c in ("y", "y_bid", "T1_mid", "T1_bid", "T1_mid_vol", "T1_bid_vol", "T3"):
                    tr.loc[unknown, c] = np.nan
                tr.loc[unknown, "realised"] = False
                cut = md.fit_year(tr, Y, model)
                self.assertEqual(full["lambda"], cut["lambda"], (model, Y))
                self.assertEqual(full["n_train"], cut["n_train"], (model, Y))
                np.testing.assert_allclose(full["coef"], cut["coef"], rtol=0, atol=1e-12)
                self.assertAlmostEqual(full["intercept"], cut["intercept"], places=12)

    def test_saved_coefficients_reproduce(self):
        df = panel()
        fits = md.load_fits()
        for model in md.MODELS:
            Y = md.YEARS[-1]
            f = md.fit_year(df, Y, model)
            np.testing.assert_allclose(f["coef"], fits[model][Y]["coef"], rtol=0, atol=1e-10)


class TestA6Contracts(unittest.TestCase):
    def test_rule_and_uncond_pick_identical_contracts(self):
        sel = pd.read_parquet(rl.SEL)
        tr = pd.read_parquet(rl.TRADES)
        key = ["model", "x", "ticker", "t"]
        self.assertFalse(sel.duplicated(key).any())
        m = tr.merge(sel[key + ["expiry", "strike", "trigger"]], on=key, how="left", suffixes=("", "_sel"),
                     validate="many_to_one")
        self.assertTrue(m.expiry_sel.notna().all())
        self.assertTrue((m.expiry == m.expiry_sel).all())
        self.assertTrue((m.strike == m.strike_sel).all())
        self.assertTrue(m.loc[m.group == "rule", "trigger_sel"].astype(bool).all())
        # 同一戳两组都开仓时，合约相同
        r = tr[tr.group == "rule"].set_index(key + ["phase"])
        u = tr[tr.group == "uncond"].set_index(key + ["phase"])
        both = r.index.intersection(u.index)
        self.assertGreater(len(both), 0)
        self.assertTrue((r.loc[both, "strike"].to_numpy() == u.loc[both, "strike"].to_numpy()).all())
        self.assertTrue((r.loc[both, "expiry"].to_numpy() == u.loc[both, "expiry"].to_numpy()).all())

    def test_trades_non_overlapping(self):
        tr = pd.read_parquet(rl.TRADES)
        for (_, _, _, _, _), g in tr.groupby(["model", "x", "ticker", "group", "phase"]):
            g = g.sort_values("t")
            self.assertTrue((g.t.to_numpy()[1:] > g.e_session.to_numpy()[:-1]).all())

    def test_selection_rule(self):
        t = pd.Timestamp("2024-01-05")
        rows = [  # dte, moneyness, strike
            (30, 0.10, 110), (40, 0.10, 110),       # 距 35 同为 5 → 取较短 30
            (30, 0.09, 109), (30, 0.11, 111),       # 0.10 更近
            (35, 0.13, 113), (55, 0.10, 110), (35, 0.126, 112.6),
        ]
        p = pd.DataFrame([{"ticker": "A", "stamp": t, "t": t, "expiry": t + pd.Timedelta(days=int(d)), "dte": d,
                           "moneyness": m, "strike": k} for d, m, k in rows])
        s = rl.select_contracts(p, 0.10)
        self.assertEqual(len(s), 1)
        # DTE 35 的到期只有超出容差（0.13、0.126）的行权价 → 0.126 与 0.10 差 2.6% > 2.5% 被排除；0.13 也排除
        self.assertEqual(int(s.dte.iloc[0]), 30)
        self.assertAlmostEqual(float(s.moneyness.iloc[0]), 0.10)
        # 容差内、DTE 35 的合约存在时优先
        p2 = pd.concat([p, pd.DataFrame([{"ticker": "A", "stamp": t, "t": t, "expiry": t + pd.Timedelta(days=35), "dte": 35,
                                          "moneyness": 0.12, "strike": 112}])])
        s2 = rl.select_contracts(p2, 0.10)
        self.assertEqual(int(s2.dte.iloc[0]), 35)
        # 等距取较低 K（用二进制可精确表示的数，避免浮点并列被打破）
        p3 = pd.DataFrame([{"ticker": "A", "stamp": t, "t": t, "expiry": t + pd.Timedelta(days=35), "dte": 35,
                            "moneyness": m, "strike": k} for m, k in [(0.140625, 114), (0.109375, 111)]])
        self.assertEqual(float(rl.select_contracts(p3, 0.125).strike.iloc[0]), 111)

    def test_rule_flags_history(self):
        n = 40
        t = pd.date_range("2023-01-06", periods=n, freq="7D")
        v = np.linspace(-1, 1, n)          # 单调上升：每期都高于全部历史
        v[30] = -5.0                       # 低于历史 → 不触发
        v[5] = np.nan
        sel = pd.DataFrame({"ticker": "A", "t": t, "p": v})
        f = rl.rule_flags(sel, "p").reset_index(drop=True)
        # 历史不含当期、只计非缺失
        self.assertEqual(int(f.n_hist[0]), 0)
        self.assertEqual(int(f.n_hist[6]), 5)
        self.assertFalse(f.trigger[: 27].any())     # 历史 < 26 或 pred ≤ 0
        pos = f[(f.n_hist >= rl.HIST_MIN) & (f.pred > 0)]
        self.assertTrue(pos.drop(index=30, errors="ignore").trigger.all())
        self.assertFalse(bool(f.trigger[30]))
        # 翻转：全部为负 → 从不触发
        sel2 = sel.assign(p=-np.abs(np.nan_to_num(v, nan=1.0)) - 0.1)
        self.assertFalse(rl.rule_flags(sel2, "p").trigger.any())

    def test_run_sequence(self):
        st = list(pd.date_range("2024-01-05", periods=12, freq="7D"))
        by_t = {d: {"t": d, "e_session": d + pd.Timedelta(days=20), "trigger": i % 3 == 0} for i, d in enumerate(st)}
        u = rl.run_sequence(st, by_t, 0, False)
        r = rl.run_sequence(st, by_t, 0, True)
        self.assertEqual([x["t"] for x in u], [st[0], st[3], st[6], st[9]])
        self.assertTrue(all(x["trigger"] for x in r))
        self.assertTrue(set(x["t"] for x in r) <= set(st))
        for a, b in zip(r[:-1], r[1:]):
            self.assertGreater(b["t"], a["e_session"])


class TestNumerics(unittest.TestCase):
    def test_ridge(self):
        rng = np.random.default_rng(0)
        X = rng.normal(size=(4000, 3))
        beta = np.array([1.5, -2.0, 0.5])
        w = rng.uniform(0.5, 2, 4000)
        y = 0.7 + X @ beta + rng.normal(scale=0.1, size=4000)
        a, b = md.ridge(X, y, w, 1e-8)
        np.testing.assert_allclose(b, beta, atol=0.02)
        self.assertAlmostEqual(a, 0.7, delta=0.02)
        a2, b2 = md.ridge(X, y, w, 1e8)
        self.assertLess(np.abs(b2).max(), 1e-5)
        self.assertAlmostEqual(a2, float((w * y).sum() / w.sum()), delta=1e-3)

    def test_boot_point_equals_direct(self):
        df = panel()
        d = df[df.realised & df.ticker.isin(["MU", "INTC", "ADI"]) & (df.t.dt.year == 2023)].copy()
        d["num"] = d.T1_bid / d.S
        b = md.QBoot(d.quarter, B=50)
        r = md.ew_ratio(b, d, "num", "vega_S", ["MU", "INTC", "ADI"])
        direct = np.mean([g.num.sum() / g.vega_S.sum() for _, g in d.groupby("ticker")])
        self.assertAlmostEqual(r["est"], direct, places=10)
        self.assertTrue(np.isnan(md.summarize(1.0, np.array([1.0, 2.0]), md.MIN_BLOCKS - 1)["ci_lo"]))

    def test_halfspread_identity(self):
        df = panel()
        pred = pd.read_parquet(md.PRED)
        np.testing.assert_allclose((pred.yhat_own - pred.yhat_bid_own).dropna().to_numpy(),
                                   df.hs_vol.to_numpy()[pred.yhat_own.notna().to_numpy()], atol=1e-9)
        r = df[df.realised]
        np.testing.assert_allclose((r.y - r.y_bid).to_numpy(), r.hs_vol.to_numpy(), rtol=1e-6, atol=1e-6)

    def test_scoring_uses_own_year_fit(self):
        df = panel()
        pred = pd.read_parquet(md.PRED)
        fits = md.load_fits()
        for Y in (2021, 2025):
            m = (df.t.dt.year == Y) & pred.yhat_pooled.notna()
            sub = df[m].head(200)
            np.testing.assert_allclose(md.predict(sub, fits["pooled"][Y]), pred.loc[sub.index, "yhat_pooled"], atol=1e-10)
        self.assertTrue(pred.loc[(df.t.dt.year < md.YEARS[0]).to_numpy(), "yhat_own"].isna().all())


class TestWording(unittest.TestCase):
    def test_phrases_flip(self):
        self.assertIn("在 0 之上", rl.ci_phrase(0.1, 0.5))
        self.assertIn("在 0 之下", rl.ci_phrase(-0.5, -0.1))
        self.assertIn("含 0", rl.ci_phrase(-0.1, 0.5))
        self.assertIn("不报 CI", rl.ci_phrase(np.nan, np.nan))
        self.assertEqual(rl.t3_flag(-0.2, -0.01), "LMT 显著")
        self.assertEqual(rl.t3_flag(0.01, 0.2), "CC 显著")
        self.assertEqual(rl.t3_flag(-0.01, 0.2), "≈")
        self.assertEqual(rl.t3_flag(np.nan, np.nan), "无 CI")
        self.assertIn("为正", rl.ranking_phrase(0.01, 0.1))
        self.assertIn("为负", rl.ranking_phrase(-0.1, -0.01))
        self.assertIn("不能认为", rl.ranking_phrase(-0.1, 0.1))
        self.assertIn("小于训练集", rl.r2_phrase(0.01))
        self.assertIn("不小于", rl.r2_phrase(-0.01))
        self.assertIn("更高", rl.diff_phrase(1.0, 0.1, 2.0, "差", ""))
        self.assertIn("更低", rl.diff_phrase(-1.0, -2.0, -0.1, "差", ""))
        self.assertIn("没有可靠差别", rl.diff_phrase(0.1, -1.0, 1.0, "差", ""))
        self.assertIn("不作判断", rl.diff_phrase(1.0, 0.1, 2.0, "差", "", insufficient=True))
        self.assertEqual(rl.sample_flag(0.05, 100), "样本不足")
        self.assertEqual(rl.sample_flag(0.5, 10), "样本不足")
        self.assertEqual(rl.sample_flag(0.5, 100), "")
        self.assertTrue(rl.cc_wording_ok("CC 显著", [0.1, 0.2, -0.1], 0.3))
        self.assertFalse(rl.cc_wording_ok("CC 显著", [0.1, -0.2, -0.1], 0.3))
        self.assertFalse(rl.cc_wording_ok("CC 显著", [0.1, 0.2, 0.1], -0.3))
        self.assertFalse(rl.cc_wording_ok("≈", [0.1, 0.2, 0.1], 0.3))

    def test_report_follows_data(self):
        o = md.OUT
        ctx = {"run_utc": "test", "train": pd.read_csv(o / "a3_train.csv"), "spearman": pd.read_csv(o / "a3_spearman.csv"),
               "spearman_q": pd.read_csv(o / "a3_spearman_quarterly.csv", dtype={"quarter": str}),
               "r2": pd.read_csv(o / "a3_r2.csv"), "qdiff": pd.read_csv(o / "a3_quintile_diff.csv"),
               "quint": pd.read_csv(o / "a3_quintiles.csv"), "a6": pd.read_csv(o / "a6_summary.csv"),
               "t3": pd.read_csv(o / "t3_matrix.csv"), "cmp": pd.read_csv(o / "t3_vs_T_trim.csv"),
               "lookup": pd.read_csv(o / "t3_lookup.csv"), "a6_year": pd.read_csv(o / "a6_by_year.csv"),
               "gate": pd.read_csv(o / "a6_gate_by_year.csv"), "lookahead": pd.read_csv(o / "a3_lookahead.csv"),
               "robust": pd.read_csv(o / "t3_robust.csv"), "name_ne": rl.name_expiry_counts(panel()),
               **rl.own_coverage(panel(), pd.read_parquet(md.PRED))}
        for c in ("flag",):
            ctx["a6"][c] = ctx["a6"][c].fillna("")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "M.md"
            sp = ctx["spearman"]
            m = (sp.model == "own") & (sp.subset == "全部") & (sp.scope == "合并") & (sp.target == "mid")
            ctx["spearman"] = sp.assign(ci_lo=np.where(m, 0.01, sp.ci_lo), ci_hi=np.where(m, 0.2, sp.ci_hi))
            rl.write_report(ctx, p)
            up = p.read_text(encoding="utf-8").split("## 1.")[0]
            ctx["spearman"] = sp.assign(ci_lo=np.where(m, -0.2, sp.ci_lo), ci_hi=np.where(m, -0.01, sp.ci_hi))
            rl.write_report(ctx, p)
            down = p.read_text(encoding="utf-8").split("## 1.")[0]
            self.assertIn("本股模型**", up)
            own_up = [l for l in up.splitlines() if "A3 本股模型" in l][0]
            own_down = [l for l in down.splitlines() if "A3 本股模型" in l][0]
            self.assertIn("秩相关为正", own_up)
            self.assertIn("秩相关为负", own_down)
            # A6 标记翻转：去掉样本不足标记后不再出现“不下结论”
            a6 = ctx["a6"].copy()
            a6["flag"] = ""
            ctx["a6"] = a6
            rl.write_report(ctx, p)
            txt = p.read_text(encoding="utf-8").split("## 1.")[0]
            own_lines = [l for l in txt.splitlines() if l.startswith("- **A6 x")]
            self.assertTrue(all("不下结论" not in l for l in own_lines))
            # A6 年份：实际数据中规则组年份与无条件组不同 → 写出"规则组已实现交易全部位于"；改成相同 → 写"相同年份"
            self.assertTrue(all("规则组已实现交易全部位于" in l for l in own_lines))
            a6["rule_years"] = a6["uncond_years"]
            ctx["a6"] = a6
            rl.write_report(ctx, p)
            txt = p.read_text(encoding="utf-8").split("## 1.")[0]
            own_lines = [l for l in txt.splitlines() if l.startswith("- **A6 x")]
            self.assertTrue(all("位于相同年份" in l and "全部位于" not in l for l in own_lines))
            self.assertNotIn("使两组覆盖同一时段", p.read_text(encoding="utf-8"))
            # bid 目标：把与基准之差的 CI 改到 0 之上 → 写"高于基准"；实际数据（本股模型含 0）→ "没有可靠差别"
            sp = ctx["spearman"]
            mb = (sp.model == "own") & (sp.subset == "全部") & (sp.scope == "合并") & (sp.target == "bid")
            ctx["spearman"] = sp.assign(minus_base_ci_lo=np.where(mb, 0.01, sp.minus_base_ci_lo),
                                        minus_base_ci_hi=np.where(mb, 0.05, sp.minus_base_ci_hi))
            rl.write_report(ctx, p)
            own = [l for l in p.read_text(encoding="utf-8").splitlines() if "A3 本股模型" in l][0]
            self.assertIn("高于基准", own)


class TestReviewFixes(unittest.TestCase):
    def test_period_phrase_flips(self):
        self.assertIn("全部位于 2021、2022 年", rl.period_phrase([2021, 2022], range(2021, 2027)))
        self.assertIn("2021–2026 年", rl.period_phrase([2021, 2022], range(2021, 2027)))
        self.assertIn("相同年份", rl.period_phrase([2023, 2024], [2024, 2023]))
        self.assertIn("没有已实现交易", rl.period_phrase([], [2021]))
        self.assertEqual(rl.parse_years("2021 2022"), [2021, 2022])
        self.assertEqual(rl.parse_years(2022.0), [2022])
        self.assertEqual(rl.parse_years(np.nan), [])

    def test_summary_years_match_trades(self):
        """a6_summary 的规则组年份、季度数与交易表一致（改变交易年份即会改变报告）。"""
        a6 = pd.read_csv(md.OUT / "a6_summary.csv")
        tr = pd.read_parquet(rl.TRADES)
        tr = tr[tr.realised.astype(bool)]
        for r in a6[(a6.period == rl.PERIOD_ALL) & (a6.scope == "合并")].itertuples():
            d = tr[(tr.model == r.model) & (tr.x == r.x) & (tr.group == "rule") & tr.ticker.isin(md.POOL21)]
            self.assertEqual(rl.parse_years(r.rule_years), sorted(int(y) for y in d.t.dt.year.unique()))
            self.assertEqual(int(r.n_rule_quarters), int(md.quarter_label(d.t).nunique()))
        by = pd.read_csv(md.OUT / "a6_by_year.csv")
        for (m, x), g in by[(by.scope == "合并") & (by.group == "rule")].groupby(["model", "x"]):
            d = tr[(tr.model == m) & (tr.x == x) & (tr.group == "rule") & tr.ticker.isin(md.POOL21)]
            np.testing.assert_allclose(g.n_trades_phase_mean.sum() * len(rl.PHASES), len(d))

    def test_a6_by_year_and_same_period_synthetic(self):
        t = pd.to_datetime(["2021-02-01", "2021-08-02", "2023-03-01", "2023-03-08"])
        tr = pd.DataFrame({"x": 0.1, "ticker": "MU", "t": t, "realised": True, "group": ["rule", "uncond", "uncond", "rule"],
                           "phase": 0})
        by = rl.a6_by_year(tr, "own", {"合并": ["MU"]})
        self.assertEqual(sorted(by[by.group == "rule"].year), [2021, 2023])
        tr2 = tr.assign(t=pd.to_datetime(["2021-02-01", "2021-08-02", "2023-03-01", "2021-03-08"]))
        by2 = rl.a6_by_year(tr2, "own", {"合并": ["MU"]})
        r2 = by2[by2.group == "rule"]
        self.assertEqual(list(r2.year), [2021])
        self.assertAlmostEqual(float(r2.n_trades_phase_mean.iloc[0]), 2 / len(rl.PHASES))
        self.assertEqual(int(r2.n_quarters.iloc[0]), 1)
        sel = pd.DataFrame({"x": 0.1, "ticker": "MU", "t": pd.to_datetime(["2021-02-08", "2021-08-09"]), "trigger": [True, False]})
        kept = rl.restrict_same_period(tr, rl.trigger_quarters(sel))
        self.assertEqual(list(kept.t), [pd.Timestamp("2021-02-01")])

    def test_same_period_restriction_on_data(self):
        sel = pd.read_parquet(rl.SEL)
        tr = pd.read_parquet(rl.TRADES)
        for model in md.MODELS:
            tq = rl.trigger_quarters(sel[sel.model == model])
            t_ = tr[tr.model == model]
            kept = rl.restrict_same_period(t_, tq)
            # 规则组交易全部落在可触发季度里；无条件组被限制后年份不超出规则可触发的年份
            r = t_[t_.group == "rule"]
            self.assertEqual(len(rl.restrict_same_period(r, tq)), len(r))
            yrs = {q[2][:4] for q in tq}
            self.assertTrue(set(kept.t.dt.year.astype(str)) <= yrs)

    def test_bid_rank_phrase_flips_on_baseline(self):
        self.assertIn("没有可靠差别", rl.bid_rank_phrase(0.07, 0.05, -0.01, 0.05))
        self.assertIn("高于基准", rl.bid_rank_phrase(0.07, 0.02, 0.01, 0.09))
        self.assertIn("低于基准", rl.bid_rank_phrase(0.05, 0.07, -0.04, -0.01))

    def test_bid_baseline_columns(self):
        sp = pd.read_csv(md.OUT / "a3_spearman.csv")
        b = sp[(sp.target == "bid") & (sp.n_rows > 0)]
        # 没有行的只有本股模型的“仅 FORM ENTG”（FORM、ENTG 没有本股模型预测）
        self.assertEqual(set(sp[sp.n_rows == 0].scope), {"仅 FORM ENTG"} if (sp.n_rows == 0).any() else set())
        self.assertTrue(b.rho_hs_base.notna().all())
        # 差值的点估计 = 逐季度差的均值，与两均值之差在共同季度相同时一致；这里只查符号一致性与有限性
        self.assertTrue(np.isfinite(b.rho_minus_hs_base).all())

    def test_gate_phrase_flips(self):
        g = pd.DataFrame({"Y": [2021, 2022, 2023], "intercept": [2.0, 1.0, -1.0], "share": [0.6, 0.7, 0.0],
                          "yhat_sd": [0.1, 0.1, 0.1], "hs_vol_median": [0.9, 0.9, 0.9]})
        txt = rl.gate_phrase(g, "share")
        self.assertIn("一一对应", txt)
        self.assertIn("水平闸门", txt)
        txt2 = rl.gate_phrase(g.assign(share=[0.0, 0.7, 0.5]), "share")
        self.assertIn("并不一一对应", txt2)
        self.assertIn("不能只由截距解释", txt2)
        txt3 = rl.gate_phrase(g.assign(yhat_sd=[3.0, 3.0, 3.0]), "share")
        self.assertIn("不能只由截距解释", txt3)
        self.assertIn("都不为正", rl.gate_phrase(g.assign(intercept=[-1.0, -2.0, -1.0], share=[0.0, 0.01, 0.0]), "share"))

    def test_gate_table_matches_fits(self):
        g = pd.read_csv(md.OUT / "a6_gate_by_year.csv")
        fits = md.load_fits()
        for r in g.itertuples():
            self.assertAlmostEqual(r.intercept, fits[r.model][int(r.Y)]["intercept"], places=10)

    def test_family_line_counts_finite_only(self):
        lo = np.array([0.1, -0.5, -0.3, np.nan, np.nan])
        hi = np.array([0.5, -0.1, 0.3, np.nan, 1.0])
        txt = rl.family_line("族", lo, hi, "未校正")
        self.assertIn("有 CI 的检验 3 个", txt)
        self.assertIn("另有 2 个无 CI", txt)
        self.assertIn("在 0 之上 1 个、在 0 之下 1 个", txt)
        self.assertIn("预期约 0.1 个", txt)
        txt2 = rl.family_line("族", lo, hi, "未校正", rl.holm_hib(np.array([0.0, 1.0, 0.4, np.nan, np.nan])))
        self.assertIn("Holm", txt2)
        self.assertIn("仍在 0 之上 1 个", txt2)
        self.assertIn("在 0 之下 1 个", txt2)

    def test_holm(self):
        self.assertEqual(list(rl.holm(np.array([0.001, 0.02, 0.04]))), [True, True, True])
        self.assertEqual(list(rl.holm(np.array([0.001, 0.03, 0.04]))), [True, False, False])
        np.testing.assert_allclose(rl.two_sided_p([0.0, 0.3, 0.9]), [0.0, 0.6, 0.2])

    def test_t3_family_on_matrix(self):
        m = pd.read_csv(md.OUT / "t3_matrix.csv")
        nm = m[m.family == "名字层面"]
        ok = np.isfinite(nm.ci_lo) & np.isfinite(nm.ci_hi)
        self.assertEqual(len(nm), (m.kind == "名字").sum() * 2 // 3)
        self.assertTrue((nm.loc[~ok, "holm_sig"] == False).all())  # noqa: E712
        # Holm 显著的格一定是未校正 CI 不含 0 的格
        hs = m[m.holm_sig.astype(bool)]
        self.assertTrue(((hs.ci_lo > 0) | (hs.ci_hi < 0)).all())

    def test_lookahead_table(self):
        la = pd.read_csv(md.OUT / "a3_lookahead.csv")
        self.assertEqual(set(la.model), set(md.MODELS))
        for m, g in la.groupby("model"):
            self.assertEqual(len(g), 3)
            dropped = str(g.dropped_features.iloc[0]).split()
            self.assertTrue(set(dropped) <= set(md.LOOKAHEAD_FEATURES))
            self.assertTrue(set(dropped).isdisjoint(md.SENS_MODELS[f"{m}_nola"]["features"]))
            sp = pd.read_csv(md.OUT / "a3_spearman.csv")
            ref = sp[(sp.model == m) & (sp.subset == "全部") & (sp.scope == "合并") & (sp.target == "mid")].rho_mean.iloc[0]
            self.assertAlmostEqual(float(g[g.variant == "原模型 · 全部评估行"].rho_mid.iloc[0]), float(ref), places=10)

    def test_nola_training_window(self):
        df = panel()
        for m in md.SENS_MODELS:
            for Y in (2022, 2025):
                tr = df[md.train_mask(df, Y, m)]
                self.assertTrue((pd.to_datetime(tr.e_session) < md.year_start(Y)).all())
                base = md.SENS_MODELS[m]["base"]
                self.assertEqual(int(md.train_mask(df, Y, base).sum()), len(tr))


class TestReviewFixes2(unittest.TestCase):
    """第二轮复核：A6 季度块取两组较小者；排序结论与前视重估并读。"""

    @staticmethod
    def _synthetic_trades(rule_quarters: int, uncond_quarters: int = 21) -> pd.DataFrame:
        rng = np.random.default_rng(0)
        qs = pd.date_range("2021-01-04", periods=uncond_quarters, freq="QS") + pd.Timedelta(days=10)
        rows = []
        for tk in ("MU", "INTC", "LITE"):
            for i, t in enumerate(qs):
                for k in rl.PHASES:
                    for grp in ("uncond", "rule"):
                        if grp == "rule" and i >= rule_quarters:
                            continue
                        rows.append({"x": 0.10, "ticker": tk, "t": t + pd.Timedelta(days=k), "realised": True,
                                     "group": grp, "phase": k, "S": 100.0, "T1_mid": rng.normal(0.2, 1),
                                     "T1_bid": rng.normal(0.1, 1), "vega_S": 0.1, "T3": rng.normal(0.001, 0.01),
                                     "T4": 0.1, "dte": 35})
        return pd.DataFrame(rows)

    def test_pair_blocks_is_min(self):
        a = pd.DataFrame({"quarter": ["2021Q1", "2021Q2", "2021Q2"]})
        b = pd.DataFrame({"quarter": [f"20{y}Q{q}" for y in (21, 22, 23) for q in (1, 2, 3, 4)]})
        self.assertEqual(md.pair_blocks(a, b), 2)
        self.assertEqual(md.pair_blocks(b, a), 2)
        self.assertEqual(md.pair_blocks(a.iloc[:0], b), 0)

    def test_a6_no_ci_when_rule_group_has_few_quarters(self):
        s4, _ = rl.a6_stats(self._synthetic_trades(4), "own", {"合并": ["MU", "INTC", "LITE"]})
        r = s4.iloc[0]
        self.assertEqual(int(r.n_rule_quarters), 4)
        self.assertEqual(int(r.n_uncond_quarters), 21)
        self.assertEqual(int(r.n_blocks), 4)
        for k in ("T1_vol_bid", "T1_vol_mid", "T3_ann"):
            self.assertTrue(np.isnan(r[f"{k}_diff_lo"]) and np.isnan(r[f"{k}_diff_hi"]))
            self.assertTrue(np.isfinite(r[f"{k}_diff"]))
        # 翻转：规则组覆盖 ≥ MIN_BLOCKS 个季度 → 报 CI
        s12, _ = rl.a6_stats(self._synthetic_trades(12), "own", {"合并": ["MU", "INTC", "LITE"]})
        r = s12.iloc[0]
        self.assertEqual(int(r.n_blocks), 12)
        self.assertTrue(np.isfinite(r.T1_vol_bid_diff_lo) and np.isfinite(r.T1_vol_bid_diff_hi))

    def test_a6_output_blocks_are_min_of_groups(self):
        a6 = pd.read_csv(md.OUT / "a6_summary.csv")
        self.assertTrue((a6.n_blocks == np.minimum(a6.n_rule_quarters, a6.n_uncond_quarters)).all())
        few = a6[a6.n_blocks < md.MIN_BLOCKS]
        for k in ("T1_vol_bid", "T1_vol_mid", "T3_ann"):
            self.assertTrue(few[f"{k}_diff_lo"].isna().all())

    def test_ranking_verdict_flips_on_nola(self):
        la = pd.DataFrame({"rho_mid": [0.03], "rho_ci_lo": [-0.02], "rho_ci_hi": [0.08]}, index=[rl.NOLA_KEY])
        v = rl.ranking_verdict(0.02, 0.12, la)
        self.assertIn("秩相关为正", v)
        self.assertIn("不能与前视分开", v)
        la2 = la.assign(rho_ci_lo=0.01)
        v2 = rl.ranking_verdict(0.02, 0.12, la2)
        self.assertIn("可作为排序证据", v2)
        self.assertNotIn("不能与前视分开", v2)
        v3 = rl.ranking_verdict(-0.02, 0.12, la2)
        self.assertIn("只作探索", v3)
        self.assertNotIn("可作为排序证据", v3)
        self.assertIn("未作前视检查", rl.ranking_verdict(0.02, 0.12, None))

    def test_section1_row_follows_nola(self):
        o = md.OUT
        ctx = {"run_utc": "test", "train": pd.read_csv(o / "a3_train.csv"), "spearman": pd.read_csv(o / "a3_spearman.csv"),
               "spearman_q": pd.read_csv(o / "a3_spearman_quarterly.csv", dtype={"quarter": str}),
               "r2": pd.read_csv(o / "a3_r2.csv"), "qdiff": pd.read_csv(o / "a3_quintile_diff.csv"),
               "quint": pd.read_csv(o / "a3_quintiles.csv"), "a6": pd.read_csv(o / "a6_summary.csv"),
               "t3": pd.read_csv(o / "t3_matrix.csv"), "cmp": pd.read_csv(o / "t3_vs_T_trim.csv"),
               "lookup": pd.read_csv(o / "t3_lookup.csv"), "a6_year": pd.read_csv(o / "a6_by_year.csv"),
               "gate": pd.read_csv(o / "a6_gate_by_year.csv"), "lookahead": pd.read_csv(o / "a3_lookahead.csv"),
               "robust": pd.read_csv(o / "t3_robust.csv"), "name_ne": rl.name_expiry_counts(panel()),
               **rl.own_coverage(panel(), pd.read_parquet(md.PRED))}
        ctx["a6"]["flag"] = ctx["a6"]["flag"].fillna("")
        sp = ctx["spearman"]
        m = (sp.model == "own") & (sp.subset == "全部") & (sp.scope == "合并") & (sp.target == "mid")
        ctx["spearman"] = sp.assign(ci_lo=np.where(m, 0.02, sp.ci_lo), ci_hi=np.where(m, 0.12, sp.ci_hi))
        la = ctx["lookahead"]
        k = (la.model == "own") & (la.variant == rl.NOLA_KEY)

        def rows(lo, hi):
            ctx["lookahead"] = la.assign(rho_ci_lo=np.where(k, lo, la.rho_ci_lo), rho_ci_hi=np.where(k, hi, la.rho_ci_hi))
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "M.md"
                rl.write_report(ctx, p)
                txt = p.read_text(encoding="utf-8")
            sec1 = [l for l in txt.split("## 1.")[1].split("## 2.")[0].splitlines() if "第 10 条" in l][0]
            head = [l for l in txt.splitlines() if "A3 本股模型" in l][0]
            return sec1, head
        s_in, h_in = rows(-0.02, 0.08)
        s_up, h_up = rows(0.01, 0.08)
        self.assertNotEqual(s_in, s_up)
        for t in (s_in, h_in):
            self.assertIn("不能与前视分开", t)
        for t in (s_up, h_up):
            self.assertNotIn("不能与前视分开", t)
            self.assertIn("可作为排序证据", t)


class TestReviewFixes3(unittest.TestCase):
    """第三轮：A3 族只计 mid 行；同期行触发率对不限季度的无条件组；差异清单写全；T3 基金经理摘要随数据翻转。"""

    @staticmethod
    def _sp(mid_lo, bid_lo, base_lo, diff_lo):
        rows = []
        for i, (ml, bl, bsl, dl) in enumerate(zip(mid_lo, bid_lo, base_lo, diff_lo)):
            rows.append({"target": "mid", "ci_lo": ml, "ci_hi": ml + 0.1, "p_le0": 0.0 if ml > 0 else 0.5,
                         "hs_base_ci_lo": np.nan, "hs_base_ci_hi": np.nan, "minus_base_ci_lo": np.nan, "minus_base_ci_hi": np.nan})
            rows.append({"target": "bid", "ci_lo": bl, "ci_hi": bl + 0.1, "p_le0": 0.0,
                         "hs_base_ci_lo": bsl, "hs_base_ci_hi": bsl + 0.1, "minus_base_ci_lo": dl, "minus_base_ci_hi": dl + 0.02})
        return pd.DataFrame(rows)

    def test_a3_family_counts_mid_only(self):
        qd = pd.DataFrame({"ci_lo": [-0.1], "ci_hi": [0.1]})
        sp = self._sp([-0.05, -0.05, -0.05], [0.01, 0.02, 0.03], [0.01, 0.01, 0.01], [-0.05, -0.05, -0.05])
        txt = rl.a3_family_text(sp, qd)
        head = txt.split("bid 目标")[0]
        self.assertIn("共 3 行", head)
        self.assertIn("有 CI 的检验 3 个", head)
        self.assertIn("CI 在 0 之上 0 个", head)          # bid 行的 3 个“在 0 之上”不进排序族
        self.assertIn("bid 目标 3 行不计入排序检验", txt)
        self.assertIn("3 行 CI 在 0 之上，−半价差 本身就带来正的秩相关", txt)
        self.assertIn("在 0 之上 0 个、在 0 之下 3 个", txt.split("与基准之差")[1])
        # 翻转：mid 行 CI 在 0 之上 → 排序族计数随之变化；基准不在 0 之上 → 换一种说法
        sp2 = self._sp([0.05, 0.05, -0.05], [0.01, 0.02, 0.03], [-0.05, -0.05, -0.05], [0.01, -0.05, -0.05])
        txt2 = rl.a3_family_text(sp2, qd)
        self.assertIn("CI 在 0 之上 2 个", txt2.split("bid 目标")[0])
        self.assertIn("都不在 0 之上，但原假设仍不以 0 为中心", txt2)
        self.assertIn("在 0 之上 1 个、在 0 之下 2 个", txt2.split("与基准之差")[1])

    def test_a3_family_on_data(self):
        sp = pd.read_csv(md.OUT / "a3_spearman.csv")
        qd = pd.read_csv(md.OUT / "a3_quintile_diff.csv")
        mid = sp[(sp.target == "mid") & sp.scope.isin(md.MAIN_SCOPES)]
        self.assertEqual(list(sp[sp.in_family].index), list(mid.index))      # 族 = 主范围的 mid 行
        ok = np.isfinite(mid.ci_lo) & np.isfinite(mid.ci_hi)
        head = rl.a3_family_text(sp, qd).split("bid 目标")[0]
        self.assertIn(f"共 {len(mid)} 行", head)
        self.assertIn(f"有 CI 的检验 {int(ok.sum())} 个", head)
        self.assertIn(f"CI 在 0 之上 {int((mid.ci_lo[ok] > 0).sum())} 个", head)
        # Holm 个数来自 B_HIGH 次的 p（p_le0_hiB），近阈值单独计数
        h = rl.holm_hib(mid.p_le0_hiB.to_numpy())
        up = int(((h.holm_status == rl.HOLM_OK) & (h.holm_dir > 0)).sum())
        near = int((h.holm_status == rl.HOLM_NEAR).sum())
        self.assertIn(f"仍在 0 之上 {up} 个", head)
        if near:
            self.assertIn(f"近阈值 {near} 个", head)
        # R7 版本行不进族
        self.assertIn(f"另有 mid 行 {int(((sp.target == 'mid') & ~sp.scope.isin(md.MAIN_SCOPES)).sum())} 行", head)

    def test_same_period_trigger_rate_uses_unrestricted_uncond(self):
        tr = TestReviewFixes2._synthetic_trades(21)
        # 规则组只保留 2 个季度的交易 → 触发率低
        q2 = sorted(tr.t.unique())[:2 * len(rl.PHASES)]     # 前两个季度（每季度 5 个相位日）
        tr = tr[(tr.group == "uncond") | tr.t.isin(q2)]
        self.assertEqual(md.quarter_label(tr[tr.group == "rule"].t).nunique(), 2)
        sel = pd.DataFrame({"x": 0.10, "ticker": ["MU", "INTC", "LITE"] * 2,
                            "t": [q2[0]] * 3 + [q2[-1]] * 3, "trigger": True})
        same = rl.restrict_same_period(tr, rl.trigger_quarters(sel))
        scope = {"合并": ["MU", "INTC", "LITE"]}
        s_ref, _ = rl.a6_stats(same, "own", scope, rl.PERIOD_SAME, uncond_ref=tr)
        s_old, _ = rl.a6_stats(same, "own", scope, rl.PERIOD_SAME)
        s_all, _ = rl.a6_stats(tr, "own", scope, rl.PERIOD_ALL)
        r, o, a = s_ref.iloc[0], s_old.iloc[0], s_all.iloc[0]
        self.assertAlmostEqual(r.trigger_rate, a.trigger_rate)
        self.assertAlmostEqual(r.trigger_rate, 2 / 21)
        self.assertAlmostEqual(o.trigger_rate, 1.0)          # 限制后的分母会把触发率抬到 100%
        self.assertEqual(r.flag, "样本不足")
        self.assertEqual(float(r.n_uncond_ref_mean), float(a.n_uncond_mean))
        self.assertLess(float(r.n_uncond_mean), float(r.n_uncond_ref_mean))

    def test_same_period_rows_on_data(self):
        a6 = pd.read_csv(md.OUT / "a6_summary.csv")
        a6["flag"] = a6.flag.fillna("")
        full = a6[a6.period == rl.PERIOD_ALL].set_index(["model", "x", "scope"])
        for r in a6[a6.period == rl.PERIOD_SAME].itertuples():
            f = full.loc[(r.model, r.x, r.scope)]
            self.assertAlmostEqual(r.trigger_rate, f.trigger_rate, places=12)
            self.assertAlmostEqual(r.n_uncond_ref_mean, f.n_uncond_mean, places=12)
            self.assertEqual(r.flag, rl.sample_flag(r.trigger_rate, r.n_rule_mean))
            if r.trigger_rate < rl.MIN_TRIGGER:
                self.assertEqual(r.flag, "样本不足")

    def test_deviations_listed_everywhere(self):
        key = ["季度块数取两组各自季度数的较小者", "排序证据的附加条件", "“同期”行的触发率分母", "不计入排序检验族",
               "v0.2 的汇总公式", "没有名字格用合并组", "§2（R7）", "薄名字", "B_HIGH", "近阈值"]
        for k in key:
            self.assertTrue(any(k in d for d in md.ALL_DEVIATIONS), k)
        self.assertEqual(len(set(md.ALL_DEVIATIONS)), len(md.ALL_DEVIATIONS))
        for f in ("run_manifest_model.json", "run_manifest_rule.json"):
            man = json.loads((md.OUT / f).read_text(encoding="utf-8"))
            self.assertEqual(man["deviations"], md.ALL_DEVIATIONS, f)
            self.assertIn("v0.3", man["spec"])
        txt = (md.OUT / "MODEL.md").read_text(encoding="utf-8")
        sec6 = txt.split("## 6. 与规格的差异")[1]
        for d in md.ALL_DEVIATIONS:
            self.assertIn(f"- {d}", sec6)
        self.assertNotIn("——", txt)

    def test_tenor_fit_flips(self):
        self.assertIn("短于 DTE 25", rl.tenor_fit("7–20"))
        self.assertIn("一部分", rl.tenor_fit("21–35"))
        self.assertIn("之内", rl.tenor_fit("36–52"))
        self.assertNotIn("一部分", rl.tenor_fit("36–52"))
        self.assertIn("长于", rl.tenor_fit("53–70"))

    def test_t3_pm_lines_follow_data(self):
        m = pd.read_csv(md.OUT / "t3_matrix.csv")
        m["holm_status"] = m.holm_status.fillna("")
        rob = pd.read_csv(md.OUT / "t3_robust.csv")
        gate = pd.read_csv(md.OUT / "a6_gate_by_year.csv")
        g_own = gate[gate.model == "own"]
        grp = m[(m.kind == "组") & (m.earn != "全部")]
        ok = grp[grp.cc_wording_ok.astype(bool)]
        ok_h = ok[ok.holm_status == rl.HOLM_OK]
        txt = "\n".join(rl.t3_pm_lines(m, g_own, rob))
        self.assertIn(f"的 {len(ok)} 格：", txt)
        for r in ok.itertuples():
            self.assertIn(rl.cell_desc(r), txt)
        self.assertIn(rl.count_phrase(len(ok_h), "在 Holm 校正后仍在 0 之上"), txt)
        for r in ok_h.itertuples():
            self.assertIn(f"{rl.cell_desc(r)}（{int(r.n_names)} 只", txt)
        # 翻转 1：去掉全部 Holm 通过 → “没有格”
        m0 = m.assign(holm_status=np.where(m.holm_status == rl.HOLM_OK, rl.HOLM_NO, m.holm_status))
        t0 = "\n".join(rl.t3_pm_lines(m0, g_own, rob))
        self.assertIn("没有格在 Holm 校正后仍在 0 之上", t0)
        self.assertIn("没有格在 Holm 校正后仍在 0 之下", t0)
        # 翻转 2：把所有 §6 格都设为 Holm 通过 → “有 N 格”
        m2 = m.assign(holm_status=np.where(m.cc_wording_ok.astype(bool), rl.HOLM_OK, m.holm_status))
        t2 = "\n".join(rl.t3_pm_lines(m2, g_own, rob))
        self.assertIn(f"有 {len(ok)} 格在 Holm 校正后仍在 0 之上", t2)
        self.assertNotIn("不能排除偶然", t2)
        # 翻转 2b：近阈值单独列出
        m3 = m.assign(holm_status=np.where(m.cc_wording_ok.astype(bool), rl.HOLM_NEAR, m.holm_status))
        t3n = "\n".join(rl.t3_pm_lines(m3, g_own, rob))
        self.assertIn(f"近阈值（区间跨过 {rl.st.ALPHA}）{len(ok)} 格", t3n)
        # 翻转 3：没有 §6 格
        t3 = "\n".join(rl.t3_pm_lines(m.assign(cc_wording_ok=False), g_own, rob))
        self.assertIn("没有格满足 §6", t3)
        # 条件 (a) 的年份说法随数据翻转
        self.assertIn("没有一张预测 T1_bid > 0", txt)
        t4 = "\n".join(rl.t3_pm_lines(m, g_own.assign(share_pred_bid_pos=0.2), rob))
        self.assertNotIn("没有一张", t4)
        self.assertIn("各打分年预测 T1_bid > 0 的占比 20.0%–20.0%", t4)
        # 表格行 = 满足 §6、CI 不含 0 或 Holm 未判为不通过的组层面格
        tab = rl.t3_pm_table(m, rob)
        want = grp.cc_wording_ok.astype(bool) | grp.flag.isin(["LMT 显著", "CC 显著"]) | \
            grp.holm_status.isin([rl.HOLM_OK, rl.HOLM_NEAR])
        self.assertEqual(len(tab), int(want.sum()))
        self.assertTrue(all(v.split("（")[0] in {"通过", "近阈值", "不通过"} for v in tab["Holm 后"]))


class TestReviewFixes4(unittest.TestCase):
    """第四轮：Holm 用 B_HIGH 次的 p 与蒙特卡罗区间；§2 R7 的持仓组版本；T3 关键格的名字构成（薄名字）。"""

    def test_holm_hib_flips(self):
        m = 8
        # 1 个原始 p = 0（B_HIGH 次中无一次越过）→ 通过；其余 0.5 → 不通过
        h = rl.holm_hib(np.array([0.0] + [0.5] * (m - 1)))
        self.assertEqual(h.holm_status.iloc[0], rl.HOLM_OK)
        self.assertEqual(h.holm_dir.iloc[0], 1)
        self.assertTrue((h.holm_status.iloc[1:] == rl.HOLM_NO).all())
        # 另一侧（p_le0 = 1）→ 通过、方向为负
        h = rl.holm_hib(np.array([1.0] + [0.5] * (m - 1)))
        self.assertEqual((h.holm_status.iloc[0], h.holm_dir.iloc[0]), (rl.HOLM_OK, -1))
        # 双侧 p 恰在 0.05/8 附近（单侧 0.05/16）→ 近阈值
        h = rl.holm_hib(np.array([0.05 / 16] + [0.5] * (m - 1)))
        self.assertEqual(h.holm_status.iloc[0], rl.HOLM_NEAR)
        self.assertLess(h.p_holm_lo.iloc[0], 0.05)
        self.assertGreater(h.p_holm_hi.iloc[0], 0.05)
        # 远离阈值 → 不通过；NaN 不进族
        h = rl.holm_hib(np.array([0.2, np.nan, 0.5]))
        self.assertEqual(h.holm_status.iloc[0], rl.HOLM_NO)
        self.assertEqual(h.holm_status.iloc[1], "")
        # 族大小变化：同一原始 p 在 2 个检验的族里通过、在 500 个检验的族里不通过
        p = 0.05 / 16
        self.assertEqual(rl.holm_hib(np.array([p, 0.5])).holm_status.iloc[0], rl.HOLM_OK)
        self.assertEqual(rl.holm_hib(np.array([p] + [0.5] * 499)).holm_status.iloc[0], rl.HOLM_NO)

    def test_constants_match_study(self):
        self.assertEqual(md.THIN_CELL_EXP, rl.st.MIN_NE_CELL)
        self.assertEqual(md.Z_MC, rl.st.Z_MC)
        self.assertEqual(md.MIN_NE_NAME, rl.st.MIN_NE_NAME)
        for k, v in md.SUB_SCOPES.items():
            self.assertEqual(sorted(v), sorted(rl.st.SCOPES[k]))
        self.assertGreaterEqual(md.B_HIGH, 100_000)

    def test_qboot_counts_match_loop(self):
        qs = [f"20{y}Q{q}" for y in range(20, 25) for q in range(1, 5)]
        b = md.QBoot(qs, B=300, seed=7)
        rng = np.random.default_rng(7)
        idx = rng.integers(0, len(qs), size=(300, len(qs)))
        C = np.vstack([np.bincount(idx[i], minlength=len(qs)) for i in range(300)])
        np.testing.assert_array_equal(b.C, C)

    def test_r7_levels_on_matrix(self):
        m = pd.read_csv(md.OUT / "t3_matrix.csv")
        ne = rl.name_expiry_counts(panel())
        self.assertLess(ne["ENTG"], md.MIN_NE_NAME)
        fe = m[m.level == "仅 FORM ENTG"]
        self.assertEqual(len(fe), len(rl.DTE_BINS) * len(rl.OTM_BINS) * 3)
        self.assertTrue((fe.r7_tag == "只列数字").all())
        self.assertFalse(fe.cc_wording_ok.astype(bool).any())
        self.assertTrue((m.loc[m.level == "持仓组去掉 INTC", "r7_tag"] == "探索").all())
        # R7 版本与 EW5 不进检验族
        self.assertTrue((m[m.kind.isin(["持仓组版本", "对照用"])].family.fillna("") == "").all())
        self.assertEqual(rl.r7_tag("仅 FORM ENTG", {**ne, "ENTG": 60, "FORM": 60}), "探索")   # 翻转：都 ≥ 60
        self.assertEqual(rl.r7_tag("合并", ne), "")

    def test_robust_consistent_with_matrix(self):
        m = pd.read_csv(md.OUT / "t3_matrix.csv")
        rob = pd.read_csv(md.OUT / "t3_robust.csv")
        mi = m.set_index(["level", "dte_bin", "otm_bin", "earn"])
        ne = rl.name_expiry_counts(panel())
        d = rl.t3_data(panel())
        for q in rob.itertuples():
            # 持仓组格的“去掉 INTC”= 矩阵中“持仓组去掉 INTC”同格
            if q.level == "持仓组" and q.ex_intc_applies:
                x = mi.loc[("持仓组去掉 INTC", q.dte_bin, q.otm_bin, q.earn)]
                self.assertAlmostEqual(q.ex_intc_mean, x.T3_mean, places=12)
                self.assertAlmostEqual(q.ex_intc_lo, x.ci_lo, places=12)
            # 薄名字按定义
            g = rl.cell_rows(d, rl.LEVEL_MEMBERS[q.level], q.dte_bin, q.otm_bin, q.earn)
            nexp = g.groupby("ticker").expiry.nunique()
            want = sorted(t for t in nexp.index if ne[t] < md.MIN_NE_NAME or nexp[t] < md.THIN_CELL_EXP)
            got = sorted(str(q.thin_names).split()) if isinstance(q.thin_names, str) else []
            self.assertEqual(got, want)
            # 依赖标记 = 去掉薄名字后 CI 方向改变
            if want:
                s0 = rl.ci_side(q.ci_lo, q.ci_hi)
                s1 = rl.ci_side(q.ex_thin_lo, q.ex_thin_hi)
                self.assertEqual(bool(q.depends_thin), s0 != 0 and s1 != s0)

    def test_holm_sentence_flips_on_robustness(self):
        m = pd.read_csv(md.OUT / "t3_matrix.csv")
        m["holm_status"] = m.holm_status.fillna("")
        rob = pd.read_csv(md.OUT / "t3_robust.csv")
        grp = m[(m.kind == "组") & (m.earn != "全部") & m.cc_wording_ok.astype(bool) & (m.holm_status == rl.HOLM_OK)]
        if grp.empty:
            self.skipTest("没有 Holm 通过的 §6 格")
        r = next(grp.itertuples())
        key = (rob.level == r.level) & (rob.dte_bin == r.dte_bin) & (rob.otm_bin == r.otm_bin) & (rob.earn == r.earn)
        # 实际数据：去掉 FORM ENTG 后是否仍通过，由 t3_robust 决定，句子随之
        q = rob[key].iloc[0]
        line = [l for l in rl.t3_pm_lines(m, None, rob) if l.startswith("把 ")][0]
        if rl.variant_fails(q, "ex_fe") or rl.variant_fails(q, "ex_thin"):
            self.assertIn("不能作为结论", line)
        # 翻转：把变体改成 CI 在 0 之上且重做 Holm 仍通过 → 不再写“不能作为结论”
        rob2 = rob.copy()
        for k in ("ex_fe", "ex_thin"):
            if f"{k}_lo" in rob2:
                rob2.loc[key, [f"{k}_lo", f"{k}_hi", f"{k}_holm_status"]] = [0.001, 0.02, rl.HOLM_OK]
        rob2.loc[key, "depends_thin"] = False
        line2 = [l for l in rl.t3_pm_lines(m, None, rob2) if l.startswith("把 ")][0]
        self.assertNotIn("不能作为结论", line2)
        self.assertIn("仍通过 Holm", line2)
        # 反向翻转：变体 CI 含 0 → “在 Holm 下不成立”
        rob3 = rob.copy()
        rob3.loc[key, ["ex_fe_applies", "ex_fe_lo", "ex_fe_hi", "ex_fe_mean"]] = [True, -0.01, 0.02, 0.005]
        rob3.loc[key, "ex_fe_dropped"] = "ENTG FORM"
        line3 = [l for l in rl.t3_pm_lines(m, None, rob3) if l.startswith("把 ")][0]
        self.assertIn("在 Holm 下不成立", line3)
        self.assertIn("依赖 FORM、ENTG", line3)
        # 名字构成句随 depends_thin 翻转
        ok = m[(m.kind == "组") & (m.earn != "全部") & m.cc_wording_ok.astype(bool)]
        allk = "\n".join(rl.t3_pm_lines(m, None, rob.assign(depends_thin=False)))
        self.assertIn("没有格的 CI 结论依赖薄名字", allk)
        allt = "\n".join(rl.t3_pm_lines(m, None, rob.assign(depends_thin=True)))
        self.assertIn(f"{len(ok)} 格的 CI 结论依赖薄名字", allt)

    def test_model_md_mentions_r7_and_holm(self):
        txt = (md.OUT / "MODEL.md").read_text(encoding="utf-8")
        sec0 = txt.split("## 1.")[0]
        self.assertIn(f"{md.B_HIGH:,} 次自助重算", sec0)
        self.assertIn("仅 FORM ENTG", sec0)
        self.assertIn("持仓组去掉 INTC", sec0)
        self.assertIn("**持仓组去掉 INTC**", txt)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    out = md.OUT / "test_run_manifest_model.json"
    code = [Path(__file__).resolve(), Path(md.__file__).resolve(), Path(rl.__file__).resolve()]
    inputs = [md.PANEL, md.PRED, rl.SEL, rl.TRADES] + [md.OUT_DATA / f"fit_{m}.json" for m in md.MODELS]
    man = {"script": md.rel(Path(__file__)), "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "code_sha256": {md.rel(p): _sha(p) for p in code}, "inputs_sha256": {md.rel(p): _sha(p) for p in inputs},
           "tests_run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
           "passed": res.wasSuccessful()}
    out.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if res.wasSuccessful() else 1)
