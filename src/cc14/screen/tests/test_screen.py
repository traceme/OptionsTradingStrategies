"""cc14 筛选输出的一致性测试（读 research/cc14/screen/ 的输出；先运行 screen.py 与 portfolio.py）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core  # noqa: E402
from cc14.screen import screen  # noqa: E402

OUT = screen.OUT


def cand(t):
    return pd.read_csv(OUT / f"candidates_{t}.csv", parse_dates=["expiry"])


class TestInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")

    def test_spot_is_close_raw(self):
        px = common.load_prices("close_raw")
        for t, r in self.inp.iterrows():
            self.assertAlmostEqual(r.S, float(px.loc[common.ASOF, t]), places=6)

    def test_contract_counts(self):
        for t, r in self.inp.iterrows():
            self.assertEqual(r.n20, (int(r.shares_13f) * 20) // 10000)
            self.assertEqual(r.n30, (int(r.shares_13f) * 30) // 10000)

    def test_tiers(self):
        for t, r in self.inp.iterrows():
            if r.shares_13f == 0:
                self.assertEqual(r.tier, "none")
            elif r.bp_13f < 10:
                self.assertEqual(r.tier, "C")
            elif np.isfinite(r.prem20_ann_bp) and r.prem20_ann_bp < 1:
                self.assertEqual(r.tier, "C")
            else:
                self.assertEqual(r.tier, "A" if r.bp_13f >= 100 else "B")

    def test_budgets_sum_to_d11(self):
        ab = self.inp[self.inp.tier.isin(["A", "B"])]
        self.assertAlmostEqual(ab.budget_usd.sum(), screen.D11_BP / 1e4 * common.FUND_13F_TOTAL, delta=1e-3)

    def test_mu_rules(self):
        for t, r in self.inp.iterrows():
            self.assertAlmostEqual(r.mu1, r.r + np.clip(r.beta_raw, 0.8, 2.0) * 0.05, places=12)
            self.assertEqual(r.mu_base_key, "mu2" if t in core.USER_OVERVALUED else "mu1")
            if t == "CBRS":
                self.assertTrue(np.isnan(r.mu4))


class TestCandidates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        cls.c = {t: cand(t) for t in common.TICKERS14}

    def test_universe(self):
        for t, d in self.c.items():
            S = self.inp.loc[t, "S"]
            ch = common.load_chain(t)
            ch = ch[ch.option_type.str.lower().str.startswith("c")]
            dte = (ch.expiry - common.ASOF).dt.days
            n = int(((dte >= 25) & (dte <= 70) & (ch.strike >= S - 1e-9)).sum())
            self.assertEqual(len(d), n, t)
            self.assertTrue(((d.dte >= 25) & (d.dte <= 70) & (d.strike >= S - 1e-9)).all())

    def test_decomposition_exact(self):
        for t, d in self.c.items():
            self.assertLess(np.nanmax(np.abs(d.A_decomp_residual)), 1e-8, t)
            lhs = d.A_friction + d.A_vol_premium - d.A_drift_cost
            np.testing.assert_allclose(lhs, d.A_ex_base, atol=1e-8)

    def test_eligible_and_robust(self):
        dl = screen.DELTA_WC
        for t, d in self.c.items():
            S = self.inp.loc[t, "S"]
            np.testing.assert_array_equal(d.eligible, d.pass_all & (d.A_ex_base / S > dl))
            np.testing.assert_array_equal(d.robust, (d.A_ex_base / S > dl) & (d.B_ex_base / S > dl))
            self.assertTrue((d.delta_status == screen.DELTA_STATUS).all())
            np.testing.assert_allclose(d.delta_wc, dl)

    def test_user_rank_order(self):
        for t, d in self.c.items():
            e = d[d.user_rank.notna()].sort_values("user_rank")
            y = np.round(e.ann_bid_yield.values, 4)
            self.assertTrue(np.all(np.diff(y) <= 1e-12), t)
            self.assertTrue(e.eligible.all())

    def test_pmin_breakeven(self):
        # p = p_min 时 E[X|μ_base] = 0（抽每只的前 5 个合约）
        for t, d in self.c.items():
            inp = self.inp.loc[t].copy()
            inp["ticker"] = t
            for _, row in d.head(5).iterrows():
                pr, mu = screen.pricer_for(row, inp)
                ex = pr.expected_excess(row.A_p_min, mu)[0][0]
                self.assertAlmostEqual(ex, 0.0, places=8)

    def test_pmin_grid_columns(self):
        for t, d in self.c.items():
            np.testing.assert_allclose(d.A_pmin_S100, d.A_p_min, rtol=1e-10)
            g = d[[c for c in d.columns if c.startswith("A_pmin_S")]].values
            self.assertEqual(g.shape[1], len(core.PMIN_GRID))
            self.assertTrue(np.all(np.diff(g, axis=1) > 0), t)

    def test_stress_loss_formula(self):
        for t, d in self.c.items():
            S, r = self.inp.loc[t, "S"], self.inp.loc[t, "r"]
            L = (np.maximum(S * np.exp(d.R_stress) - d.strike, 0) - d.bid * np.exp(r * d["T"]) + 0.01) * 100
            np.testing.assert_allclose(L, d.stress_loss_per_contract, rtol=1e-10, atol=1e-8)
            self.assertTrue((d.R_stress >= d.R_pool - 1e-12).all())

    def test_mu_star_sign(self):
        # μ* > μ_base ⇔ E[X|μ_base] > 0（E[X] 对 μ 递减）
        for t, d in self.c.items():
            ok = np.isfinite(d.A_mu_star) & (d.A_ex_base.abs() > 1e-6)
            np.testing.assert_array_equal((d.A_mu_star > d.mu_base)[ok], (d.A_ex_base > 0)[ok])


class TestSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        cls.sel = pd.read_csv(OUT / "selection.csv")
        cls.dec = pd.read_csv(OUT / "decisions.csv")

    def test_status_consistency(self):
        for _, s in self.sel.iterrows():
            inp = self.inp.loc[s.ticker]
            n20 = max(int(inp.n20), 1)
            d = cand(s.ticker).set_index("contract")
            pool = d[d.favorable_A & d.pass_bid & d.pass_spread & d.pass_oi & (d["cap"] >= 1)]
            if s.status == "no_sell":
                self.assertEqual(s.n_eligible, 0)
                self.assertEqual(len(pool), 0, s.ticker)
                continue
            row = d.loc[s.contract]
            self.assertLessEqual(s.stress_loss_usd, s.budget_usd + 1e-6)
            if s.status == "ok":
                self.assertTrue(row.eligible)
                self.assertIn(s.n_contracts, (n20, int(inp.n30)))
            else:
                self.assertEqual(s.status, "below_20pct")
                self.assertLess(s.n_contracts, n20)
                self.assertIn(s.contract, pool.index)
                self.assertLessEqual(s.n_contracts, row["cap"])            # 容量按降后张数重检
                # 张数 = 池中压力与容量共同允许的最大张数
                L = pool.stress_loss_per_contract.values
                nb = np.where(L > 0, np.floor(s.budget_usd / L + 1e-9), np.inf)
                n_i = np.minimum(np.minimum(nb, pool["cap"].values), n20)
                self.assertEqual(s.n_contracts, int(n_i.max()), s.ticker)
                # 并列时取每张压力损失最小者
                self.assertAlmostEqual(row.stress_loss_per_contract, L[n_i == n_i.max()].min(), places=6)

    def test_limited_beats_literal(self):
        # 容量重检后的张数不少于字面口径
        for _, s in self.sel.dropna(subset=["literal_contract"]).iterrows():
            self.assertGreaterEqual(s.n_contracts, s.literal_n, s.ticker)

    def test_short_history_stress_is_max(self):
        for t in self.inp.index[self.inp.hist_short.astype(bool)]:
            d = cand(t)
            np.testing.assert_allclose(d.R_stress, np.maximum(d.R_own, d.R_pool), rtol=0, atol=1e-12)

    def test_d11_required(self):
        for _, s in self.sel.dropna(subset=["d11_required_20_bp"]).iterrows():
            inp = self.inp.loc[s.ticker]
            b = core.name_budget(s.d11_required_20_bp, inp.mv_usd, inp.mv_ab_total)
            self.assertAlmostEqual(float(b), s.stress_loss_20_usd, delta=1e-3)

    def test_decisions_cover_all(self):
        names = self.dec[self.dec.row_type == "name"]
        self.assertEqual(sorted(names.ticker), sorted(common.TICKERS14))
        self.assertTrue(names.gate_status.str.contains("G1").all())

    def test_gate_sentence_from_csv(self):
        md = (OUT / "SCREEN.md").read_text(encoding="utf-8")
        self.assertNotIn("数据源法务确认）全部 pending", md)
        g = pd.read_csv(OUT / "gates_long.csv")
        for gate in ("G1", "G5"):
            desc = g[g.gate == gate].gate_desc.iloc[0]
            self.assertIn(f"{gate}（{desc}）", md)
        self.assertIn("fail 1 只（MXL）", md)


def with_orders(t):
    """由 candidates CSV 重建 select() 需要的 DataFrame（attrs 的规则排序取自 user_rank/control_rank）。"""
    d = cand(t)
    d.attrs["user_order"] = d.user_rank.dropna().sort_values().index.values.astype(int)
    d.attrs["control_order"] = d.control_rank.dropna().sort_values().index.values.astype(int)
    return d


class TestOptionA(unittest.TestCase):
    """选项 (a)：D11 = d11_min_20_bp 时 select() 在 20% 张数下返回 ok，且是最小值。"""

    @classmethod
    def setUpClass(cls):
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        cls.sel = pd.read_csv(OUT / "selection.csv")
        cls.sl = pd.read_csv(OUT / "stress_limits.csv").set_index("ticker")

    def test_select_ok_at_d11_min(self):
        rows = self.sel[self.sel.d11_min_20_bp.notna()]
        self.assertGreater(len(rows), 0)
        for _, s in rows.iterrows():
            inp = self.inp.loc[s.ticker].copy()
            inp["ticker"] = s.ticker
            d = with_orders(s.ticker)
            b = float(core.name_budget(s.d11_min_20_bp, inp.mv_usd, inp.mv_ab_total))
            r = screen.select(d, inp, b, s.rule)
            self.assertEqual(r["status"], "ok", (s.ticker, s.rule))
            self.assertEqual(d.contract.iloc[r["pick"]], s.d11_min_20_contract, s.ticker)
            self.assertTrue(bool(d.pass_capacity.iloc[r["pick"]]))
            # 最小性：略低于该值就不再 ok
            b2 = float(core.name_budget(s.d11_min_20_bp * (1 - 1e-6), inp.mv_usd, inp.mv_ab_total))
            self.assertNotEqual(screen.select(d, inp, b2, s.rule)["status"], "ok", s.ticker)

    def test_d11_min_le_user_top(self):
        for t, r in self.sl[self.sl.d11_min_20_bp.notna()].iterrows():
            self.assertLessEqual(r.d11_min_20_bp, r.d11_required_20_top_bp + 1e-9, t)

    def test_pick_d11_only_if_reachable(self):
        for t, r in self.sl.iterrows():
            if r.pick_reachable_20 is False or r.pick_reachable_20 == "False":
                self.assertTrue(np.isnan(r.d11_required_20_pick_bp), t)

    def test_option_a_all(self):
        d_all = self.sl.opt_a_all_D11_bp.dropna().unique()
        self.assertEqual(len(d_all), 1)
        self.assertAlmostEqual(d_all[0], self.sl.d11_min_20_bp.max(), places=9)
        for t, r in self.sl[self.sl.opt_a_all_contract.notna()].iterrows():
            self.assertEqual(r.opt_a_all_status, "ok", t)
            self.assertEqual(int(r.opt_a_all_n), int(self.inp.loc[t, "n20"]))


class TestStrikeSplit(unittest.TestCase):
    """§11.7：每只张数 > 1 的名字，要么拆分满足 strike_split_ok 与 §9，要么带明确标记。"""

    @classmethod
    def setUpClass(cls):
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        dec = pd.read_csv(OUT / "decisions.csv")
        cls.dec = dec[dec.row_type == "name"].set_index("ticker")
        cls.sp = pd.read_csv(OUT / "split_plan.csv")

    def test_every_sold_name_split_or_flagged(self):
        """v0.3：张数 ≤ 所选行权价一日上限 → 单一行权价（所选合约）；超过才拆。合规性一律由 core.strike_split_ok 判定。"""
        sel = pd.read_csv(OUT / "selection.csv")
        c = {t: cand(t).set_index("contract") for t in sel.ticker.unique()}
        for _, s in sel[(sel.rule == "user") & (sel.n_contracts > 0)].iterrows():
            d = self.dec.loc[s.ticker]
            self.assertEqual(int(d.split_n_target), int(s.n_contracts))
            vol = c[s.ticker].loc[s.contract, "volume"]
            lim = core.batch_limit(vol)
            self.assertEqual(int(d.split_limit), lim, s.ticker)
            legs = self.sp[(self.sp.ticker == s.ticker) & self.sp.contract.notna()]
            self.assertIn(d.split_status, ("single_strike", "ok_same_n", "reduced_n"), s.ticker)
            self.assertTrue(core.strike_split_ok(legs.n_contracts.values, limit=lim), s.ticker)
            self.assertTrue(bool(d.split_rule_ok))
            self.assertEqual(int(legs.n_contracts.sum()), int(d.split_n_total))
            if int(s.n_contracts) <= lim:
                self.assertEqual(d.split_status, "single_strike", s.ticker)
                self.assertEqual(len(legs), 1)
                self.assertEqual(legs.contract.iloc[0], s.contract)
                self.assertEqual(int(legs.n_contracts.iloc[0]), int(s.n_contracts))
            else:
                self.assertTrue(core.split_required(int(s.n_contracts), vol))
                if d.split_status == "ok_same_n":
                    self.assertEqual(int(d.split_n_total), int(s.n_contracts))
                    self.assertGreater(len(legs), 1)
                else:
                    self.assertLess(int(d.split_n_total), int(s.n_contracts))
                    self.assertTrue(isinstance(d.split_note, str) and d.split_note)

    def test_legs_pass_section9(self):
        legs = self.sp[self.sp.contract.notna()]
        for (t, _), g in legs.groupby(["ticker", "rule"]):
            c = cand(t).set_index("contract")
            self.assertLessEqual(len(g), 3)
            self.assertEqual(g.strike.nunique(), len(g), t)                   # 不同行权价
            if len(g) > 1:                                                    # 拆分时单一行权价 ≤ 60%
                self.assertTrue((g.n_contracts <= np.floor(0.6 * g.split_n_total.iloc[0] + 1e-9)).all(), t)
            for x in g.itertuples():
                r = c.loc[x.contract]
                self.assertTrue(r.favorable_A and r.pass_bid and r.pass_spread and r.pass_oi, (t, x.contract))
                self.assertLessEqual(x.n_contracts, r["cap"])                  # 容量按自己的张数
            tot = float((g.stress_loss_per_contract * g.n_contracts).sum())
            b = float(self.inp.loc[t, "budget_usd"])
            self.assertLessEqual(tot, b + 1e-6, t)

    def test_small_orders_single_strike(self):
        """v0.2 字面规则下 1–2 张的订单（如 WDC 2 张）被判"拆不开"；v0.3 下 ≤ 10 张的订单一律单一行权价、可下单。"""
        for t, d in self.dec.iterrows():
            if 1 <= d.split_n_target <= 10:
                self.assertEqual(d.split_status, "single_strike", t)
                self.assertTrue(bool(d.split_rule_ok), t)
        self.assertNotIn("infeasible", set(self.dec.split_status.dropna()))


class TestReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        md = (OUT / "SCREEN.md").read_text(encoding="utf-8")
        cls.md = md
        cls.s0 = md.split("## 0.")[1].split("## 1.")[0]

    def test_no_fixed_sigma_phrase(self):
        self.assertNotIn("F5 明显低于 F1、F6", self.md)
        self.assertNotIn("完全依赖 σ_P", self.md)

    def test_portfolio_line_in_s0(self):
        ps = pd.read_csv(OUT / "portfolio_stress.csv")
        fl = ps[(ps.scope == "portfolio") & (ps.set == "final_limited")].iloc[0]
        self.assertIn(f"D11 的 {fl.loss_pct_D11:,.0f}%", self.s0)
        self.assertIn(f"{fl.loss_usd:,.0f} 美元", self.s0)
        self.assertIn("仅在各名字预算内", self.s0)

    def test_option_a_uses_min(self):
        self.assertNotIn("要做到 20% 覆盖须把 D11 从", self.md)
        dec = pd.read_csv(OUT / "decisions.csv")
        for r in dec[dec.model_conclusion.fillna("").str.startswith("限额")].itertuples():
            self.assertIn(f"{r.ticker}：选项 (a)：D11 从 25 bp 提高到 **{r.d11_min_20_bp:,.1f} bp**", self.s0)
            self.assertIn(r.d11_min_20_contract, self.s0)

    def test_sigma_names_from_csv(self):
        sens = pd.read_csv(OUT / "sensitivity.csv")
        inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        ab = inp.index[inp.tier.isin(["A", "B"])]
        base = sens[sens.variant == "base"].set_index("ticker").n_limited_pool
        for t in ab:
            if base[t] > 0:
                z = sens[(sens.ticker == t) & sens.variant.str.startswith("sigma_") & (sens.n_limited_pool == 0)]
                if len(z) == 0:
                    self.assertRegex(self.s0, rf"对 σ 口径稳健[^\n]*{t}")
                self.assertIn(f"{t}：σ_P {inp.loc[t, 'sigma_P_h21']:.3f}", self.s0)


class TestTables(unittest.TestCase):
    def test_pmin_matches_decisions(self):
        pm = pd.read_csv(OUT / "pmin_tables.csv")
        dec = pd.read_csv(OUT / "decisions.csv").set_index("ticker")
        for (t, rule, _c), g in pm.groupby(["ticker", "rule", "contract"]):
            self.assertEqual(len(g), len(core.PMIN_GRID))
            self.assertTrue(np.all(np.diff(g.sort_values("S_mult").p_min) > 0))
            if rule in ("user", "reference_max_yield") and dec.loc[t, "contract"] == g.contract.iloc[0]:
                self.assertAlmostEqual(g[np.isclose(g.S_mult, 1.0)].p_min.iloc[0], dec.loc[t, "p_min"], places=8)

    def test_threshold_monotone(self):
        th = pd.read_csv(OUT / "threshold_tables.csv")
        for (t, rule, _c), g in th.groupby(["ticker", "rule", "contract"]):
            w = g.pivot(index="S_ratio", columns="remaining_sessions", values="B_max")
            self.assertEqual(len(w), len(core.BMAX_ROWS))
            a = w.values
            # 同一剩余期，S 越高 B_max 越高（NaN 视为 0）
            self.assertTrue(np.all(np.diff(np.nan_to_num(a, nan=0.0), axis=0) >= -1e-9), (t, rule))

    def test_gates_copy(self):
        g0 = pd.read_csv(screen.FACTS / "gates.csv")
        g1 = pd.read_csv(OUT / "gates_long.csv")
        self.assertEqual(len(g0), len(g1))
        pd.testing.assert_series_equal(g0.status, g1.status)
        self.assertIn("screen_status", g1)

    def test_gates_wide(self):
        """§9.0 宽表：每只一行，列 = 名字、G1–G5、证据、确认人、日期；状态与长表一致。"""
        g0 = pd.read_csv(screen.FACTS / "gates.csv")
        gw = pd.read_csv(OUT / "gates.csv").set_index("ticker")
        self.assertEqual(sorted(gw.index), sorted(common.TICKERS14))
        for col in ("G1", "G2", "G3", "G4", "G5", "evidence", "confirm_by", "date"):
            self.assertIn(col, gw.columns)
        for x in g0.itertuples():
            self.assertEqual(gw.loc[x.ticker, x.gate], x.status, (x.ticker, x.gate))
            if x.status != "not_applicable":
                self.assertIn(f"{x.gate}：", gw.loc[x.ticker, "evidence"])
        blk = g0[(g0.status != "not_applicable") & (g0.status != "pass") & g0.blocks_execution.astype(bool)]
        for t in gw.index:
            self.assertEqual(bool(gw.loc[t, "blocks_execution"]), t in set(blk.ticker), t)

    def test_portfolio_outputs(self):
        sim = pd.read_csv(OUT / "portfolio_sim.csv")
        p = sim[sim.scope == "portfolio"].dropna(subset=["p_gt0"])
        self.assertTrue(((p.p_gt0 >= 0) & (p.p_gt0 <= 1)).all())
        self.assertTrue((p.worst_usd <= p.q05_usd + 1e-6).all() and (p.q05_usd <= p.median_usd + 1e-6).all())
        self.assertEqual(set(p.horizon), {"1y", "3y"})
        st = pd.read_csv(OUT / "portfolio_stress.csv")
        for s, g in st[st.scope == "name"].groupby("set"):
            tot = st[(st.set == s) & (st.scope == "portfolio")].loss_usd.iloc[0]
            self.assertAlmostEqual(g.loss_usd.sum(), tot, delta=1e-3)


class TestCalibrationAndEvidence(unittest.TestCase):
    """δ 取 §13.4 校准值；回测证据等级取与筛选规则对应的回测策略；σ 偏差比列来自 vol 研究。"""

    @classmethod
    def setUpClass(cls):
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        dec = pd.read_csv(OUT / "decisions.csv")
        cls.dec = dec[dec.row_type == "name"].set_index("ticker")
        cls.dj = json.loads((screen.CAL / "delta.json").read_text(encoding="utf-8"))
        cls.meth = json.loads((screen.VOL / "selection.json").read_text(encoding="utf-8"))["current_screening_method"]

    def test_delta_from_calibration(self):
        k = [k for k, v in self.dj["by_sigma"].items() if v["sigma_method"] == self.meth]
        self.assertEqual(len(k), 1)
        v = self.dj["by_sigma"][k[0]]
        self.assertEqual(self.dj["delta_for_decisions"]["sigma_method"], self.meth)
        self.assertAlmostEqual(screen.DELTA_WC, v["delta"], places=15)
        self.assertEqual(screen.DELTA_STATUS, self.dj["status"])      # 状态取 delta.json 的 status 原文
        np.testing.assert_allclose(self.inp.delta_wc, v["delta"])
        np.testing.assert_allclose(self.inp.delta_raw_lo, v["delta_raw_lo"])
        np.testing.assert_allclose(self.inp.delta_raw_hi, v["delta_raw_hi"])
        self.assertTrue((self.inp.delta_status == self.dj["status"]).all())
        cal = pd.read_csv(OUT / "calibration_used.csv")
        d = cal[(cal.item == "delta") & cal.chosen.astype(bool)]
        self.assertEqual(len(d), 1)
        self.assertAlmostEqual(float(d.value.iloc[0]), v["delta"], places=15)

    def test_delta_json_consistency_enforced(self):
        """决策 δ 取自 delta_for_decisions.delta；它与 by_sigma/by_group 不一致、σ 键不符或 primary.mu 不是 ghat 时须报错。"""
        import copy
        import tempfile
        k = [k for k, v in self.dj["by_sigma"].items() if v["sigma_method"] == self.meth][0]
        pg, pp = self.dj["primary"]["group"], self.dj["primary"]["period"]
        other = next((float(v[pp]["delta"]) for g, v in self.dj["by_group"][k].items()
                      if g != pg and pp in v and float(v[pp]["delta"]) != float(self.dj["by_sigma"][k]["delta"])),
                     float(self.dj["by_sigma"][k]["delta"]) + 0.004)

        def run(mut):
            d = copy.deepcopy(self.dj)
            mut(d)
            with tempfile.TemporaryDirectory() as td:
                fp = Path(td) / "delta.json"
                fp.write_text(json.dumps(d), encoding="utf-8")
                return screen.load_delta(fp, self.meth)

        # 原样复制：与模块加载的 δ 相同，且等于 delta_for_decisions.delta
        out = run(lambda d: None)
        self.assertEqual(out["delta"], screen.DELTA_WC)
        self.assertEqual(out["status"], self.dj["status"])

        def other_status(d):      # 状态文字随 delta.json 走，不被脚本改写成固定的"已校准"
            d["status"] = "暂定（测试）"
        self.assertEqual(run(other_status)["status"], "暂定（测试）")
        self.assertAlmostEqual(out["delta"], float(self.dj["delta_for_decisions"]["delta"]), places=15)

        def only_dfd(d):          # 只改 delta_for_decisions（验证者复现的情形）
            d["delta_for_decisions"]["delta"] = other

        def dfd_and_primary(d):   # 同时改 delta_for_decisions 与 primary.group，by_sigma 未跟着改
            d["delta_for_decisions"]["delta"] = other
            d["primary"]["group"] = next(g for g in d["by_group"][k] if g != pg)

        def mu_not_ghat(d):
            d["primary"]["mu"] = "mu1"

        def wrong_sigma_key(d):
            d["delta_for_decisions"]["sigma"] = k + "_x"

        def wrong_method(d):
            d["delta_for_decisions"]["sigma_method"] = self.meth + "_x"

        def no_sigma_key(d):      # delta_for_decisions.sigma 缺失须报错，不得默认取筛选方法的键
            del d["delta_for_decisions"]["sigma"]

        def bc_other(d):          # 校准阶段判定另一 σ 更可靠
            d["better_calibrated_sigma"]["choice"] = self.meth + "_x"

        def bc_missing(d):
            del d["better_calibrated_sigma"]

        def bc_key_other(d):
            d["better_calibrated_sigma"]["choice_key"] = k + "_x"

        def no_status(d):
            del d["status"]

        for mut in (only_dfd, dfd_and_primary, mu_not_ghat, wrong_sigma_key, wrong_method, no_sigma_key,
                    bc_other, bc_missing, bc_key_other, no_status):
            with self.subTest(mut=mut.__name__), self.assertRaises(ValueError):
                run(mut)

    def test_delta_variants(self):
        sens = pd.read_csv(OUT / "sensitivity.csv")
        # δ = 0 只在基准 δ ≠ 0 时单列
        self.assertEqual((sens.variant == "delta_zero").any(), screen.DELTA_WC != 0)
        np.testing.assert_allclose(sens[sens.variant == "delta_zero"].delta_wc, 0.0)
        # 同一 σ 下各组的 δ：取 delta.json by_group，与基准不同的都要单列，相同的不列
        k = [k for k, v in self.dj["by_sigma"].items() if v["sigma_method"] == self.meth][0]
        prim = self.dj["primary"]
        self.assertAlmostEqual(self.dj["by_group"][k][prim["group"]][prim["period"]]["delta"], screen.DELTA_WC, places=15)
        for g, v in self.dj["by_group"][k].items():
            if g == prim["group"]:
                continue
            dg = v[prim["period"]]["delta"]
            self.assertAlmostEqual(screen.DELTA_GROUP[g], dg, places=15)
            s_ = sens[sens.variant == f"delta_{g}"]
            if dg != screen.DELTA_WC:
                self.assertEqual(len(s_), sens.ticker.nunique(), g)
                np.testing.assert_allclose(s_.delta_wc, dg)
                # δ 不低于 bid/价差/OI/容量通过合约的最大 E[X]/S 时，降张数候选池必须为空；否则非空
                for r in s_.itertuples():
                    b = sens[(sens.variant == "base") & (sens.ticker == r.ticker)].iloc[0]
                    if np.isfinite(b.max_ex_pct_base_bso):
                        self.assertEqual(r.n_limited_pool > 0, b.max_ex_pct_base_bso / 100 > dg, (g, r.ticker))
            else:
                self.assertTrue(s_.empty, g)
        cal = pd.read_csv(OUT / "calibration_used.csv")
        cg = cal[cal.item == "delta_group"].set_index("group")
        for g, v in self.dj["by_group"][k].items():
            self.assertAlmostEqual(float(cg.loc[g, "value"]), v[prim["period"]]["delta"], places=15)
            self.assertEqual(bool(cg.loc[g, "chosen"]), g == prim["group"])
        for kk, v in self.dj["by_sigma"].items():
            if v["sigma_method"] != self.meth:
                m = v["sigma_method"]
                np.testing.assert_allclose(sens[sens.variant == f"delta_{m}"].delta_wc, v["delta"])
                np.testing.assert_allclose(sens[sens.variant == f"sigma_{m}_delta"].delta_wc, v["delta"])
        # δ 与基准相同的变体，选约必须与基准相同
        base = sens[sens.variant == "base"].set_index("ticker")
        same = sens[sens.variant.str.startswith("delta_") & np.isclose(sens.delta_wc, screen.DELTA_WC)]
        for r in same.itertuples():
            self.assertEqual(r.select_status, base.loc[r.ticker, "select_status"], (r.ticker, r.variant))
            self.assertEqual(r.n_eligible, base.loc[r.ticker, "n_eligible"], (r.ticker, r.variant))

    def test_evidence_grade(self):
        ev = pd.read_csv(screen.BT / "evidence.csv")
        self.assertEqual(screen.BT_STRATEGY, f"M-μ1[{screen.DELTA['key']}]")
        for t, r in self.inp.iterrows():
            self.assertIn(r.bt_level, screen.EVIDENCE_LEVELS, t)
            e = ev[(ev.ticker == t) & (ev.strategy == screen.BT_STRATEGY)]
            self.assertEqual(r.bt_grade, e.grade.iloc[0] if len(e) else "无", t)
            self.assertEqual(r.bt_level, screen.grade_level(r.bt_grade), t)
            self.assertEqual(self.dec.loc[t, "backtest_evidence"], r.bt_level, t)
            if r.bt_level == "有且 CI 不含 0":
                self.assertTrue(r.bt_all_ann_excess_hi < 0 or r.bt_all_ann_excess_lo > 0, t)
            if r.bt_level == "有但 CI 跨 0":
                self.assertTrue(r.bt_all_ann_excess_lo <= 0 <= r.bt_all_ann_excess_hi, t)

    def test_grade_rule_reproduces_backtest(self):
        """screen.grade_from_metrics 与回测阶段对 evidence.csv 全部行的判级一致。"""
        ev = pd.read_csv(screen.BT / "evidence.csv")
        for r in ev[ev.strategy.notna() & (ev.strategy != "")].itertuples():
            m = screen._bt_row(r.ticker, r.strategy, "all")
            self.assertEqual(screen.grade_from_metrics(m), r.grade, (r.ticker, r.strategy))

    def test_sigma_bias_columns(self):
        sc = pd.read_csv(screen.VOL / "sigma_current.csv").set_index("ticker")
        for t, r in self.inp.iterrows():
            for c in screen.SIGMA_BIAS_COLS + ("sigma_P_lognorm_h21", "sigma_P_lognorm_h42", "sigma_P_h21", "sigma_P_h42"):
                a, b = r[c], sc.loc[t, c]
                self.assertTrue((np.isnan(a) and np.isnan(b)) or abs(a - b) < 1e-12, (t, c))


class TestProvenance(unittest.TestCase):
    """运行清单与"文字由数据生成"。"""

    def test_report_manifest(self):
        m = json.loads((OUT / "run_manifest_report.json").read_text(encoding="utf-8"))
        for k in ("inputs", "code", "outputs", "upstream_runs", "started_utc"):
            self.assertIn(k, m)
        self.assertIn("research/cc14/screen/decisions.csv", m["inputs"])
        for rel_, v in m["inputs"].items():
            self.assertEqual(screen.sha256(ROOT / rel_), v["sha256"], rel_)
        self.assertEqual(screen.sha256(OUT / "SCREEN.md"), m["outputs"]["SCREEN.md"])
        ms = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["upstream_runs"]["screen.py"]["started_utc"], ms["started_utc"])

    def test_screen_manifest_inputs(self):
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        for k in ("research/cc14/backtest/calibration/delta.json", "research/cc14/backtest/evidence.csv",
                  "research/cc14/vol/sigma_current.csv", "research/cc14/backtest/calibration/run_manifest_calibration.json"):
            self.assertIn(k, m["inputs"])
        self.assertEqual(m["parameters"]["better_calibrated_sigma"], m["parameters"]["sigma_method"])

    def test_report_manifest_calibration(self):
        """报告清单含 delta.json 与校准运行清单，且与 screen.py 运行时读到的是同一份。"""
        mr = json.loads((OUT / "run_manifest_report.json").read_text(encoding="utf-8"))
        ms = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        for k in ("research/cc14/backtest/calibration/delta.json",
                  "research/cc14/backtest/calibration/run_manifest_calibration.json"):
            self.assertIn(k, mr["inputs"])
            self.assertEqual(mr["inputs"][k]["sha256"], ms["inputs"][k])
        from cc14.screen import report
        mp = json.loads((OUT / "run_manifest_portfolio.json").read_text(encoding="utf-8"))
        report.check_upstream_same(ms, mp)
        for k in ("research/cc14/backtest/calibration/delta.json", "research/cc14/backtest/evidence.csv"):
            bad = json.loads(json.dumps(ms))
            bad["inputs"][k] = "0" * 64
            with self.subTest(k=k), self.assertRaises(RuntimeError):
                report.check_upstream_same(bad, mp)
        bad = json.loads(json.dumps(ms))
        del bad["inputs"]["research/cc14/backtest/calibration/run_manifest_calibration.json"]
        with self.assertRaises(RuntimeError):
            report.check_upstream_same(bad, mp)
        badp = json.loads(json.dumps(mp))
        badp["inputs"]["research/cc14/screen/inputs.csv"] = "0" * 64
        with self.assertRaises(RuntimeError):
            report.check_upstream_same(ms, badp)

    def test_short_contract_text_from_data(self):
        md = (OUT / "SCREEN.md").read_text(encoding="utf-8")
        self.assertNotIn("MU 的 19 个交易日合约", md)
        self.assertIn(f"MODEL_SPEC.md` v", md)
        sel = pd.read_csv(OUT / "selection.csv")
        h = json.loads((OUT / "run_manifest_portfolio.json").read_text(encoding="utf-8"))["parameters"]["basket_h"]
        fl = sel[(sel.rule == "user") & sel.contract.notna() & sel.tier.isin(["A", "B"]) & (sel.N < h)]
        for r in fl.itertuples():
            self.assertIn(f"{r.ticker} 的 {int(r.N)} 个交易日合约", md)

    def test_decision_changes(self):
        """decisions_prev_v02.csv 存在，decision_changes.csv 的每一行都确实是前后不同的值。"""
        prev = pd.read_csv(OUT / "decisions_prev_v02.csv")
        cur = pd.read_csv(OUT / "decisions.csv")
        ch = pd.read_csv(OUT / "decision_changes.csv")
        p = prev[prev.row_type == "name"].set_index("ticker")
        c = cur[cur.row_type == "name"].set_index("ticker")
        for r in ch[ch.kind == "decision"].itertuples():
            a = p.loc[r.ticker, r.field] if r.field in p.columns else None
            b = c.loc[r.ticker, r.field]
            same = (pd.isna(a) and pd.isna(b)) or (str(a) == str(b))
            if not same and isinstance(a, (float, int, np.floating)) and isinstance(b, (float, int, np.floating)):
                same = np.isclose(float(a), float(b), rtol=1e-6)
            self.assertFalse(same, (r.ticker, r.field))
        # WDC 在 v0.2 下"拆不开"，v0.3 下单一行权价
        w = ch[(ch.ticker == "WDC") & (ch.field == "split_status")]
        if len(w):
            self.assertEqual(w.cur.iloc[0], "single_strike")


class TestQuoteUse(unittest.TestCase):
    """G5 说明与"研究性质"写的快照用途须与代码一致：p_min 不含快照报价；B_max 只经回差 h 依赖快照价差；
    E[X] 与压力损失按 p = bid。"""

    @classmethod
    def setUpClass(cls):
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        dec = pd.read_csv(OUT / "decisions.csv")
        dec = dec[(dec.row_type == "name") & dec.contract.notna()].set_index("ticker")
        cls.t = dec.index[0]
        c = cand(cls.t)
        cls.row = c[c.contract == dec.loc[cls.t, "contract"]].iloc[0]
        cls.ii = cls.inp.loc[cls.t].copy()
        cls.ii["ticker"] = cls.t

    def _shift(self, db, da):
        r = self.row.copy()
        r["bid"], r["ask"] = r.bid + db, r.ask + da
        return r

    def test_pmin_ignores_quotes(self):
        a = screen.pmin_table(self.row, self.ii, "t")
        b = screen.pmin_table(self._shift(0.37, 0.91), self.ii, "t")
        np.testing.assert_array_equal(a.p_min.values, b.p_min.values)

    def test_bmax_depends_on_quotes_only_through_h(self):
        # 同一价差、bid 在同一最小变动价位档内平移：B_max 不变；价差放大：h 变，B_max 变
        tick = float(core.tick_size(self.row.bid, self.ii.tick_class))
        same = self._shift(tick, tick)
        if float(core.tick_size(same.bid, self.ii.tick_class)) != tick:
            self.skipTest("平移跨了最小变动价位档")
        a = screen.threshold_table(self.row, self.ii, "t")
        b = screen.threshold_table(same, self.ii, "t")
        np.testing.assert_array_equal(np.nan_to_num(a.B_max.values, nan=-1), np.nan_to_num(b.B_max.values, nan=-1))
        wide = self._shift(0.0, 40 * tick + 4 * float(self.row.ask - self.row.bid))
        c = screen.threshold_table(wide, self.ii, "t")
        self.assertGreater(c.h_hysteresis.iloc[0], a.h_hysteresis.iloc[0])
        self.assertFalse(np.array_equal(np.nan_to_num(a.B_max.values, nan=-1), np.nan_to_num(c.B_max.values, nan=-1)))

    def test_ex_at_bid(self):
        c = cand(self.t)
        np.testing.assert_allclose(c.p.values, c.bid.values)
        self.assertEqual(set(c.price_variant), {"bid"})

    def test_g5_note(self):
        g = pd.read_csv(OUT / "gates_long.csv")
        n = g[g.gate == "G5"].screen_note
        self.assertTrue(len(n) > 0)
        for x in n:
            for k in ("snapshot", "order_time", "consequence"):
                self.assertIn(screen.QUOTE_USE[k], x)
            self.assertNotIn("只用于底价表", x)
        md = (OUT / "SCREEN.md").read_text(encoding="utf-8")
        self.assertIn(screen.QUOTE_USE["snapshot"], md)
        self.assertNotIn("只用于底价表", md)


class TestConclusionText(unittest.TestCase):
    """§0 的结论句只在数据支持时出现。"""

    @classmethod
    def setUpClass(cls):
        md = (OUT / "SCREEN.md").read_text(encoding="utf-8")
        cls.s0 = md.split("## 0.")[1].split("## 1.")[0]
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        cls.ab = list(cls.inp.index[cls.inp.tier.isin(["A", "B"])])
        cls.bt = pd.read_csv(OUT / "backtest_evidence.csv").set_index("ticker")
        cls.sens = pd.read_csv(OUT / "sensitivity.csv")

    def test_no_unconditional_claims(self):
        self.assertNotIn("不推翻上述任何一条", self.s0)
        self.assertNotIn("差别主要来自 σ_P", self.s0)
        pos = self.bt.loc[self.ab].bt_grade.str.contains("为正", na=False).any()
        self.assertEqual("没有推翻" in self.s0, not pos)
        self.assertEqual("回测没有给出支持按它卖出的已实现证据" in self.s0, not pos)

    def test_status_from_delta_json(self):
        dj = json.loads((screen.CAL / "delta.json").read_text(encoding="utf-8"))
        self.assertIn(f"状态\"{dj['status']}\"", self.s0)

    def test_f1_comparison_from_csv(self):
        from cc14.screen import report
        b = self.sens[self.sens.variant == "base"].set_index("ticker")
        f1 = self.sens[self.sens.variant == "sigma_F1"].set_index("ticker")
        self.assertIn(f"下 {int(b.loc[self.ab, 'n_favorable_A'].sum())} 个、F1", self.s0)
        self.assertIn(f"F1（规格 §8 所称旧口径）下 {int(f1.loc[self.ab, 'n_favorable_A'].sum())} 个", self.s0)
        cco = next(it for it in report.prior_items() if it["key"] == "cc_overvalued")
        nz = [t for t in cco["tickers"] if int(f1.loc[t, "n_limited_pool"]) > 0]
        for t in cco["tickers"]:
            self.assertIn(f"{t} {int(f1.loc[t, 'n_limited_pool'])} 个", self.s0)
        self.assertEqual("不能全部归于 σ 口径" in self.s0, bool(nz))
        diff = [t for t in cco["tickers"] if int(b.loc[t, "n_limited_pool"]) > 0]
        self.assertEqual("上与它不同" in self.s0, bool(diff))


class TestFinalRound(unittest.TestCase):
    """σ 低估单侧敏感性、短历史压力标注、持仓组 δ 全部变化、拆分腿 μ*（B）。"""

    @classmethod
    def setUpClass(cls):
        md = (OUT / "SCREEN.md").read_text(encoding="utf-8")
        cls.s0 = md.split("## 0.")[1].split("## 1.")[0]
        cls.inp = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
        cls.ab = list(cls.inp.sort_values("bp_13f", ascending=False).index[
            cls.inp.sort_values("bp_13f", ascending=False).tier.isin(["A", "B"])])
        cls.sens = pd.read_csv(OUT / "sensitivity.csv")

    def test_sigma_adj_up_formula(self):
        sc = pd.read_csv(screen.VOL / "sigma_current.csv").set_index("ticker")
        for t, r in self.inp.iterrows():
            for h in ("h21", "h42"):
                b, sp = sc.loc[t, f"bias_P_{h}_P3"], sc.loc[t, f"sigma_P_{h}"]
                up = r[f"sigma_P_adjP3up_{h}"]
                if not np.isfinite(b):
                    self.assertTrue(np.isnan(up), (t, h))
                    continue
                self.assertAlmostEqual(up, sp * np.sqrt(max(1.0, b)), places=12, msg=(t, h))
                self.assertGreaterEqual(up, sp - 1e-15, (t, h))            # 单侧：从不调低 σ
                if b >= 1:
                    self.assertAlmostEqual(up, r[f"sigma_P_adjP3_{h}"], places=12, msg=(t, h))
        # 单元：偏差比 < 1 时不变，> 1 时放大，NaN 保持 NaN
        np.testing.assert_allclose(screen.sigma_adj_up([0.5, 0.5], [0.64, 1.44]), [0.5, 0.6])
        self.assertTrue(np.isnan(screen.sigma_adj_up([0.5], [np.nan])[0]))

    def test_sigma_adj_up_variant_rows(self):
        up = self.sens[self.sens.variant == "sigma_P_adjP3up"].set_index("ticker")
        two = self.sens[self.sens.variant == "sigma_P_adjP3"].set_index("ticker")
        has = self.inp.index[np.isfinite(self.inp.sigma_P_adjP3up_h21) & np.isfinite(self.inp.sigma_P_adjP3up_h42)]
        self.assertEqual(set(up.index), set(has))
        self.assertEqual(set(two.index), set(has))
        for t in has:
            self.assertAlmostEqual(up.loc[t, "sigma_h21"], self.inp.loc[t, "sigma_P_adjP3up_h21"], places=12)
            bmin = min(self.inp.loc[t, "bias_P_h21_P3"], self.inp.loc[t, "bias_P_h42_P3"])
            if bmin >= 1:   # 两种口径一致时结果必须一致
                for c in ("n_favorable_A", "n_limited_pool", "n_eligible", "select_status", "select_n"):
                    self.assertEqual(up.loc[t, c], two.loc[t, c], (t, c))
            base = self.sens[(self.sens.variant == "base") & (self.sens.ticker == t)].iloc[0]
            # σ 只升不降：模型 A 的更划算合约数不增
            self.assertLessEqual(up.loc[t, "n_favorable_A"], base.n_favorable_A, t)

    def test_underfc_text_from_csv(self):
        from cc14.screen import report
        up = self.sens[self.sens.variant == "sigma_P_adjP3up"].set_index("ticker")
        two = self.sens[self.sens.variant == "sigma_P_adjP3"].set_index("ticker")
        b = self.sens[self.sens.variant == "base"].set_index("ticker")
        has = [t for t in self.ab if t in up.index]
        self.assertIn("\"σ 低估\"敏感性（单侧，主口径）", self.s0)
        for col in ("n_favorable_A", "n_limited_pool", "n_eligible"):
            self.assertIn(f"基准 {int(b.loc[has, col].sum())} 个 → 单侧 {int(up.loc[has, col].sum())} 个"
                          f"（双侧对照 {int(two.loc[has, col].sum())} 个）", self.s0)
        ch, _ = report.variant_changes(self.sens, has, "sigma_P_adjP3up")
        for c in ch:
            self.assertIn(c, self.s0)
        ch2, _ = report.variant_changes(self.sens, has, "sigma_P_adjP3", ref="sigma_P_adjP3up")
        for c in ch2:
            self.assertIn(c, self.s0)

    def test_short_history_source_text(self):
        for t in self.inp.index:
            d = cand(t)
            own = d.R_own >= d.R_pool
            if bool(self.inp.loc[t, "hist_short"]):
                exp = np.where(own, "R_own（历史不足 756 日，已取 max(R_own, R_pool)）", "R_pool（历史不足 756 日，用池化压力）")
            else:
                exp = np.where(own, "R_own", "R_pool")
            self.assertEqual(list(d.R_stress_source), list(exp), t)
            self.assertFalse(d.R_stress_source.str.startswith("R_own").__and__(d.R_stress_source.str.contains("用池化压力")).any(), t)

    def test_holding_delta_lists_all_changes(self):
        from cc14.screen import report
        for g in screen.DELTA_GROUP:
            v = f"delta_{g}"
            if not (self.sens.variant == v).any():
                continue
            ch, _ = report.variant_changes(self.sens, self.ab, v)
            para = [ln for ln in self.s0.splitlines() if ln.strip().startswith(f"δ 取同一 σ") and report.GRP[g] in ln]
            if not ch:
                self.assertFalse(para, g)
                continue
            self.assertEqual(len(para), 1, g)
            for c in ch:
                self.assertIn(c, para[0], (g, c))

    def test_split_mu_star_B(self):
        sp = pd.read_csv(OUT / "split_plan.csv")
        self.assertIn("mu_star_B", sp.columns)
        legs = sp[sp.contract.notna()]
        self.assertTrue(len(legs) > 0)
        for r in legs.itertuples():
            c = cand(r.ticker).set_index("contract")
            self.assertAlmostEqual(r.mu_star_A, c.loc[r.contract, "A_mu_star"], places=12)
            a, b = r.mu_star_B, c.loc[r.contract, "B_mu_star"]
            self.assertTrue((np.isnan(a) and np.isnan(b)) or abs(a - b) < 1e-12, (r.ticker, r.contract))

    def test_card_sigma_same_horizon(self):
        """决策卡：σ_P、偏差比、单侧、双侧取同一期限（本合约 h_xi），单侧值 ≥ 并列的 σ_P。"""
        import re
        md = (OUT / "SCREEN.md").read_text(encoding="utf-8")
        s8 = md.split("## 8.")[1].split("## 9.")[0]
        dec = pd.read_csv(OUT / "decisions.csv")
        dec = dec[(dec.row_type == "name") & dec.contract.notna()].set_index("ticker")
        cards = {c.split("（")[0].strip(): c for c in s8.split("\n### ")[1:]}
        self.assertEqual(set(cards), set(dec.index) | set(cards))
        n = 0
        for t, d in dec.iterrows():
            h = int(cand(t).set_index("contract").loc[d.contract, "h_xi"])
            hk = "h21" if h <= 30 else "h42"
            m = re.search(r"σ_P ([0-9.]+)（本合约 ξ 网格 h = (\d+)，用 (\d+) 日预测；(.*?)）", cards[t])
            self.assertIsNotNone(m, t)
            self.assertEqual(int(m.group(2)), h, t)
            self.assertEqual(m.group(3), hk[1:], t)
            sp = float(m.group(1))
            self.assertAlmostEqual(sp, round(float(self.inp.loc[t, f"sigma_P_{hk}"]), 3), places=9, msg=t)
            b = self.inp.loc[t, f"bias_P_{hk}_P3"]
            if not np.isfinite(b):
                self.assertIn("没有 2025–26 偏差比", m.group(4), t)
                continue
            mu = re.search(r"单侧 σ_P × √max\(1, 偏差比\) = ([0-9.]+)", m.group(4))
            mt = re.search(r"双侧对照 σ_P × √偏差比 = ([0-9.]+)", m.group(4))
            self.assertIsNotNone(mu, t)
            self.assertIsNotNone(mt, t)
            up = float(mu.group(1))
            self.assertGreaterEqual(up, sp, t)
            self.assertAlmostEqual(up, round(float(self.inp.loc[t, f"sigma_P_adjP3up_{hk}"]), 3), places=9, msg=t)
            self.assertAlmostEqual(float(mt.group(1)), round(float(self.inp.loc[t, f"sigma_P_adjP3_{hk}"]), 3), places=9, msg=t)
            n += 1
        self.assertGreater(n, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
