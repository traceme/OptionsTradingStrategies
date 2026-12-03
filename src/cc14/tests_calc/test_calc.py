"""cc14 期权计算器 src/cc14/calc.py 的测试（unittest，可直接作为脚本运行）。

  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/tests_calc/test_calc.py

1. 模式 1 与筛选一致：对 research/cc14/screen/decisions.csv、selection.csv 里出现的每张合约，计算器输出与
   candidates_<T>.csv 同名列逐项相等（相对误差 1e-9，另设绝对下限 1e-12 以容纳接近 0 的量）；底价表、阈值表、
   预算、张数与筛选的 pmin_tables.csv、threshold_tables.csv、inputs.csv、decisions.csv 一致。
   期望值一律在测试时从当前 CSV 读取，筛选重跑后照样适用。
2. 模式 2 与 core.py 直接计算相等。
3. 参数校验。
作为脚本运行时另写运行清单 src/cc14/tests_calc/test_run_manifest.json（输入 sha256、结果、时间）。
"""
from __future__ import annotations

import io
import tempfile
import json
import math
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from cc14 import calc  # noqa: E402
from cc14.model import common, core  # noqa: E402

SCR = ROOT / "research" / "cc14" / "screen"
RTOL, ATOL = 1e-9, 1e-12


def close(a, b, rtol=RTOL, atol=ATOL) -> bool:
    a, b = float(a), float(b)
    if math.isnan(a) and math.isnan(b):
        return True
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= max(rtol * abs(b), atol)


def screen_contracts() -> list:
    """decisions.csv（name 行）与 selection.csv 里出现的全部 (ticker, contract)。"""
    out = set()
    d = pd.read_csv(SCR / "decisions.csv")
    d = d[(d.row_type == "name") & d.contract.notna()]
    out |= set(zip(d.ticker, d.contract))
    s = pd.read_csv(SCR / "selection.csv")
    s = s[s.contract.notna()]
    out |= set(zip(s.ticker, s.contract))
    return sorted(out)


def split_cid(cid: str):
    e, k = cid.split(" K")
    return e, float(k)


_CACHE: dict = {}


def mode1(t, cid):
    if (t, cid) not in _CACHE:
        e, k = split_cid(cid)
        _CACHE[(t, cid)] = calc.compute_mode1(t, e, k)
    return _CACHE[(t, cid)]


# ================================================================== 1. 模式 1 = 筛选
class TestMode1MatchesScreen(unittest.TestCase):
    KEY_COLS = ("A_ex_base", "A_ex_mu0", "A_ex_mu1", "A_ex_mu4", "B_ex_base", "A_mu_star", "B_mu_star", "A_sigma_star",
                "A_p_assign", "B_p_assign", "A_p_loss", "A_cvar5", "B_cvar5", "A_p_min", "A_friction", "A_vol_premium",
                "A_drift_cost", "A_sigma_M", "A_g_star_1y", "A_g_star_2m", "A_p_min_delta", "A_pmin_S094", "A_pmin_S106",
                "A_J_contrib", "A_ex_base_open", "A_q95", "B_R_pool", "R_own", "R_stress", "stress_loss_per_contract",
                "stress_loss_n20_usd", "budget_usd", "ann_bid_yield", "spread", "cap", "favorable_A", "favorable_B",
                "robust", "eligible", "pass_all", "sigma_used", "mu_base", "N", "n_ex", "T")

    @classmethod
    def setUpClass(cls):
        cls.contracts = screen_contracts()

    def test_have_contracts(self):
        self.assertGreater(len(self.contracts), 0, "筛选输出里没有任何合约")
        a = pd.read_csv(SCR / "decisions.csv")
        a = a[(a.row_type == "name") & (a.tier == "A") & a.contract.notna()]
        self.assertTrue(set(zip(a.ticker, a.contract)) <= set(self.contracts))

    def test_candidate_columns_equal(self):
        for t, cid in self.contracts:
            with self.subTest(ticker=t, contract=cid):
                res = mode1(t, cid)
                c = pd.read_csv(SCR / f"candidates_{t}.csv")
                row = c[c.contract == cid]
                self.assertEqual(len(row), 1, f"{t} {cid} 不在 candidates_{t}.csv")
                row = row.iloc[0]
                compared = set()
                for col, v in res["flat"].items():
                    if col not in row.index or col in ("expiry", "contract", "ticker"):
                        continue
                    w = row[col]
                    if isinstance(v, (bool, np.bool_)):
                        self.assertEqual(bool(v), bool(w), col)
                    elif isinstance(v, str) or isinstance(w, str):
                        self.assertEqual(str(v), str(w), col)
                    else:
                        self.assertTrue(close(v, w), f"{col}: 计算器 {v!r}，筛选 {w!r}")
                    compared.add(col)
                missing = [k for k in self.KEY_COLS if k not in compared]
                self.assertEqual(missing, [], f"关键列未比较：{missing}")
                self.assertGreaterEqual(len(compared), 100)

    def test_inputs_and_budget(self):
        inp = pd.read_csv(SCR / "inputs.csv").set_index("ticker")
        for t, cid in self.contracts:
            with self.subTest(ticker=t):
                res = mode1(t, cid)
                r = inp.loc[t]
                self.assertTrue(close(res["S"], r.S))
                self.assertTrue(close(res["r"], r.r))
                self.assertEqual(res["tier"], r.tier)
                self.assertTrue(close(res["stress"]["budget_usd"], r.budget_usd))
                self.assertTrue(all(c["ok"] for c in res["checks"]), res["checks"])

    def test_pmin_tables(self):
        pm = pd.read_csv(SCR / "pmin_tables.csv")
        n = 0
        for (t, cid), g in pm.groupby(["ticker", "contract"]):
            res = mode1(t, cid)
            mine = {round(x["S_mult"], 2): x for x in res["pmin"]}
            for r in g.itertuples():
                x = mine[round(r.S_mult, 2)]
                self.assertTrue(close(x["p_min"], r.p_min), (t, cid, r.S_mult))
                self.assertTrue(close(x["delta_M"], r.delta_M), (t, cid, r.S_mult))
                self.assertEqual(x["p_min_tick_up"], r.p_min_tick_up)
                n += 1
        self.assertGreater(n, 0)

    def test_threshold_tables(self):
        th = pd.read_csv(SCR / "threshold_tables.csv")
        n = 0
        for (t, cid), g in th.groupby(["ticker", "contract"]):
            res = mode1(t, cid)
            bm = res["bmax"]
            rows = [round(x, 2) for x in bm["rows"]]
            cols = bm["cols_remaining_sessions"]
            self.assertEqual(sorted(set(g.remaining_sessions)), sorted(cols))
            for r in g.itertuples():
                v = bm["table"][rows.index(round(r.S_ratio, 2))][cols.index(int(r.remaining_sessions))]
                self.assertTrue(close(v, r.B_max), (t, cid, r.S_ratio, r.remaining_sessions, v, r.B_max))
                n += 1
            self.assertTrue(close(bm["h_hysteresis"], g.h_hysteresis.iloc[0]))
        self.assertGreater(n, 0)

    def test_decision_counts_and_status(self):
        """筛选终选合约（A、B 层）的张数与状态 = 计算器单合约口径的张数与结论。"""
        d = pd.read_csv(SCR / "decisions.csv")
        d = d[(d.row_type == "name") & d.contract.notna() & d.tier.isin(["A", "B"]) & (d.contract_kind == "终选")]
        for z in d.itertuples():
            with self.subTest(ticker=z.ticker):
                res = mode1(z.ticker, z.contract)
                v = res["verdict"]
                if z.user_status in ("reduced", "below_20pct"):
                    self.assertEqual(v["n_allowed"], int(z.n_contracts))
                    self.assertTrue(v["model"].startswith(("限额", "容量")) if z.user_status == "below_20pct"
                                    else v["model"].startswith("卖（"), v["model"])
                    self.assertEqual(v["model"].startswith("限额"), str(z.model_conclusion).startswith("限额"))
                elif z.user_status == "ok":
                    self.assertIn(int(z.n_contracts), (int(core.contracts_for(res["shares"], 0.2)),
                                                       int(core.contracts_for(res["shares"], 0.3))))
                    self.assertEqual(v["model"], "卖")
                self.assertTrue(close(res["order"]["p_floor_tick_up"], z.p_min_tick_up))
                self.assertTrue(close(res["order"]["one_shot"], z.one_shot_price))
                self.assertEqual(bool(res["gate_blocked"]), bool(z.gate_blocks_execution))

    def test_decomposition_exact(self):
        for t, cid in self.contracts:
            d = mode1(t, cid)["decomp"]
            self.assertLess(abs(d["friction"] + d["vol_premium"] - d["drift_cost"] - d["ex"]), 1e-12)

    def test_bid_override_and_user_mu(self):
        t, cid = self.contracts[0]
        base = mode1(t, cid)
        e, k = split_cid(cid)
        same = calc.compute_mode1(t, e, k, bid=base["bid"], ask=base["ask"])
        self.assertEqual(same["flat"]["A_ex_base"], base["flat"]["A_ex_base"])
        up = calc.compute_mode1(t, e, k, bid=base["bid"] + 0.05, ask=base["ask"] + 0.05)
        self.assertTrue(close(up["flat"]["A_ex_base"] - base["flat"]["A_ex_base"], 0.05 * math.exp(base["r"] * base["T"]),
                              rtol=1e-9, atol=1e-12))
        u = calc.compute_mode1(t, e, k, mu_user=base["flat"]["mu0"])
        self.assertEqual(u["flat"]["A_ex_user"], u["flat"]["A_ex_mu0"])
        self.assertEqual(u["flat"]["B_ex_user"], u["flat"]["B_ex_mu0"])
        self.assertEqual(u["flat"]["A_ex_base"], base["flat"]["A_ex_base"])

    def test_sigma_method_switch(self):
        t, cid = self.contracts[0]
        e, k = split_cid(cid)
        base = mode1(t, cid)
        f1 = calc.compute_mode1(t, e, k, sigma_method="F1")
        st = calc.sigma_table().loc[t]
        h = "h21" if base["flat"]["h_xi"] <= 30 else "h42"
        self.assertEqual(f1["sigma"], float(st[f"sigma_F1_{h}"]))
        self.assertEqual(f1["flat"]["B_ex_base"], base["flat"]["B_ex_base"])      # 模型 B 一律用 sigma_P_pure
        alt = {a["method"]: a for a in base["sigma_alts"]}
        self.assertTrue(close(alt["F1"]["ex_base_A"], f1["flat"]["A_ex_base"]))

    def test_sigma_method_uses_own_delta(self):
        """§9.1 的 δ 是所用 σ 口径的门槛：结论与 σ 敏感性表同一行一致；模型 B 仍用决策 δ。"""
        dl = calc.delta_info()
        for t, cid in self.contracts:
            e, k = split_cid(cid)
            for m in ["P"] + [x for x in dl["by_method"] if x != dl["sigma_method"]] + ["F2"]:
                with self.subTest(ticker=t, method=m):
                    res = calc.compute_mode1(t, e, k, sigma_method=m)
                    alt = {a["method"]: a for a in res["sigma_alts"]}
                    self.assertEqual(res["verdict"]["favorable_A"], alt[m]["favorable_A"])
                    self.assertEqual(res["flat"]["favorable_A"], alt[m]["favorable_A"])
                    self.assertEqual(res["delta"], alt[m]["delta"])
                    exp = dl["by_method"][m]["delta"] if m in dl["by_method"] else dl["delta"]
                    self.assertEqual(res["delta"], exp)
                    self.assertEqual(res["flat"]["delta_wc_B"], dl["delta"])
                    self.assertEqual(res["flat"]["favorable_B"], res["flat"]["B_ex_base"] / res["S"] > dl["delta"])
                    if m not in dl["by_method"] and m != "P" and dl["status"] != "未校准":
                        self.assertIn("沿用决策 δ", res["delta_status"])

    def test_quote_rows_rendered(self):
        """§7"其他"：年化 bid 收益率、链上 delta、OI、成交量要在报告里逐项出现。"""
        t, cid = self.contracts[0]
        res = mode1(t, cid)
        syms = {p["sym"]: p for p in res["params"]}
        for s_ in ("y_b", "Δ_chain", "OI / vol"):
            self.assertIn(s_, syms)
        f = res["flat"]
        self.assertTrue(close(f["ann_bid_yield"], f["bid"] / res["S"] * 365 / f["dte"]))
        self.assertEqual(syms["y_b"]["value"], calc.pct(f["ann_bid_yield"]))
        self.assertEqual(syms["Δ_chain"]["value"], calc.num(f["delta"], 4))
        txt = calc.render(res)
        self.assertIn("年化 bid 收益率", txt)
        self.assertIn("链上 delta", txt)

    def test_render_param_rows(self):
        t, cid = self.contracts[0]
        res = mode1(t, cid)
        for p in res["params"]:
            for k in ("sym", "meaning", "value", "source", "effect"):
                self.assertTrue(str(p[k]).strip(), (p["sym"], k))
        txt = calc.render(res)
        self.assertIn("| 记号 | 含义 | 取值 | 来源/怎样得到 | 对结论的影响方向 |", txt)
        self.assertIn(res["verdict"]["final"], txt)


# ================================================================== 1b. 第二轮核查的修正
class TestVerificationFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contracts = screen_contracts()

    def test_sigma_table_delta_source_per_row(self):
        """σ 敏感性表逐行写明 δ 是本口径校准值还是"未校准，沿用决策 δ"；sens_hi/sens_lo 用来源口径的 δ。"""
        dl = calc.delta_info()
        calibrated = set(dl["by_method"]) | ({dl["sigma_method"], "P"} if dl["status"] != "未校准" else set())
        for t, cid in self.contracts:
            res = mode1(t, cid)
            txt = calc.render(res)
            self.assertIn("| δ 来源 |", txt)
            # sens_hi/sens_lo 只在候选 σ 中取极值，不能写成"各口径中的最高、最低"
            self.assertNotIn("各口径中的最高", txt)
            shown = {a["method"] for a in res["sigma_alts"] if a["used"] or a["method"] in calc.SIGMA_SHOW}
            # 只解释表中出现的 sens_* 行
            if "sens_hi" in shown:
                self.assertIn("sens_hi", txt.split("δ 来源：")[-1])
            if "sens_lo" not in shown:
                self.assertNotIn("sens_lo", txt)
            # "不是本表各行的最高"必须与本表 σ 一致
            rows = [a for a in res["sigma_alts"] if a["used"] or a["method"] in calc.SIGMA_SHOW]
            sh = [a["sigma"] for a in rows if a["method"] == "sens_hi"]
            if sh:
                self.assertEqual("sens_hi 不是本表各行的最高" in txt, sh[0] < max(a["sigma"] for a in rows))
            st = calc.sigma_table().loc[t]
            h = "h21" if res["flat"]["h_xi"] <= 30 else "h42"
            for a in res["sigma_alts"]:
                with self.subTest(ticker=t, method=a["method"]):
                    src = calc.sigma_source(st, a["method"], h)
                    self.assertEqual(a["delta_method"], src)
                    self.assertEqual(a["delta_calibrated"], src in calibrated)
                    exp = dl["by_method"][src]["delta"] if (src in dl["by_method"] and src != dl["sigma_method"]) else dl["delta"]
                    self.assertEqual(a["delta"], exp)
                    if not a["delta_calibrated"] and dl["status"] != "未校准":
                        self.assertIn("未校准，沿用决策 δ", a["delta_label"])
                    else:
                        self.assertNotIn("沿用决策 δ", a["delta_label"])
                    if a["used"] or a["method"] in calc.SIGMA_SHOW:
                        self.assertIn(a["delta_label"], txt)

    def test_model_B_reads_sigma_P_pure(self):
        """§8：模型 B 与 R_pool 用 sigma_P_pure_<h>；只改 sigma_P_<h> 时模型 B 与 R_pool 不变，只改 pure 时模型 A 不变。"""
        t, cid = self.contracts[0]
        e, k = split_cid(cid)
        base = mode1(t, cid)
        tb = calc.sigma_table()
        for col, keepA in (("sigma_P", False), ("sigma_P_pure", True)):
            mod = tb.copy()
            for h in ("h21", "h42"):
                mod[f"{col}_{h}"] = mod[f"{col}_{h}"] * 1.2
            with self.subTest(changed=col), mock.patch.object(calc, "sigma_table", lambda m=mod: m):
                res = calc.compute_mode1(t, e, k)
                if keepA:
                    self.assertEqual(res["flat"]["A_ex_base"], base["flat"]["A_ex_base"])
                    self.assertNotEqual(res["flat"]["B_ex_base"], base["flat"]["B_ex_base"])
                    self.assertNotEqual(res["flat"]["B_R_pool"], base["flat"]["B_R_pool"])
                else:
                    self.assertNotEqual(res["flat"]["A_ex_base"], base["flat"]["A_ex_base"])
                    self.assertEqual(res["flat"]["B_ex_base"], base["flat"]["B_ex_base"])
                    self.assertEqual(res["flat"]["B_R_pool"], base["flat"]["B_R_pool"])

    def test_g_star_only_when_mu_star_below_mu1(self):
        na = "不适用：μ* ≥ μ1，不需要高估也划算"
        seen = set()
        for t, cid in self.contracts:
            res = mode1(t, cid)
            b = res["breakeven"]
            txt = calc.render(res)
            row1 = next(x for x in txt.splitlines() if x.startswith("| g*，H = 1 年"))
            cells = [c.strip() for c in row1.strip("|").split("|")][1:]
            for m, cell in zip("AB", cells):
                with self.subTest(ticker=t, contract=cid, model=m):
                    below = b[f"{m}_mu_star"] < b["mu1"]
                    self.assertEqual(b[f"{m}_g_applicable"], below)
                    seen.add(below)
                    if below:
                        self.assertEqual(cell, calc.pct(b[f"{m}_g_star_1y"]))
                        self.assertGreater(b[f"{m}_g_star_1y"], 0)
                    else:
                        self.assertEqual(cell, na)
            if not b["A_g_applicable"]:
                self.assertNotIn("高估 " + calc.pct(b["A_g_star_1y"]), "\n".join(calc.plain_reading(res)))
        # 模式 2：μ* ≥ μ1 → 不适用
        r2 = calc.compute_mode2(S=100.0, K=130.0, dte=35, bid=0.5, ask=0.6, sigma=0.5, mu=0.05, r=0.04, beta=1.0)
        b2 = r2["breakeven"]
        self.assertEqual(b2["A_g_applicable"], b2["A_mu_star"] < b2["mu1"])
        if not b2["A_g_applicable"]:
            self.assertIn(na, calc.render(r2))
        # 模式 2 未给 --beta：没有 μ1，g* 不计算（不拿 μ 自己当基准）
        r3 = calc.compute_mode2(S=100.0, K=110.0, dte=35, bid=1.2, ask=1.3, sigma=0.5, mu=0.10, r=0.04)
        self.assertTrue(math.isnan(r3["flat"]["A_g_star_1y"]))
        self.assertIsNone(r3["breakeven"]["A_g_applicable"])
        self.assertIn("未给 --beta：没有 μ1，g* 不计算", calc.render(r3))

    def test_malformed_asof_exit_2(self):
        M1 = ["--ticker", self.contracts[0][0], "--expiry", split_cid(self.contracts[0][1])[0],
              "--strike", f"{split_cid(self.contracts[0][1])[1]:g}"]
        for bad in ("garbage", "2026/09/25", "2026", "09-25-2026", "2026-13-01"):
            with self.subTest(asof=bad):
                with self.assertRaises(calc.CalcError) as cm:
                    calc.run(M1 + ["--asof", bad])
                self.assertIn("YYYY-MM-DD", str(cm.exception))
                err = io.StringIO()
                with redirect_stderr(err), redirect_stdout(io.StringIO()):
                    self.assertEqual(calc.main(M1 + ["--asof", bad]), 2)
                self.assertIn("参数错误", err.getvalue())
        with self.assertRaises(calc.CalcError):
            calc.run(M1[:3] + ["2026-10"] + M1[4:])                    # --expiry 同样严格

    def test_mu_bound_both_modes(self):
        M1 = ["--ticker", self.contracts[0][0], "--expiry", split_cid(self.contracts[0][1])[0],
              "--strike", f"{split_cid(self.contracts[0][1])[1]:g}"]
        for v in ("5.01", "-6", "50"):
            with self.subTest(mu=v):
                with self.assertRaises(calc.CalcError) as cm:
                    calc.run(M1 + ["--mu", v])
                self.assertIn("|μ| ≤ 5", str(cm.exception))
                with self.assertRaises(calc.CalcError) as cm:
                    calc.run([x if x != "0.1" else v for x in M2])
                self.assertIn("|μ| ≤ 5", str(cm.exception))
        e, k = split_cid(self.contracts[0][1])
        with self.assertRaises(calc.CalcError):
            calc.compute_mode1(self.contracts[0][0], e, k, mu_user=7.0)

    def test_manual_reading_no_stress_budget(self):
        r2 = calc.run(M2 + ["--shares", "5000", "--oi", "1000", "--volume", "500", "--stress-R", "0.4"])
        txt = "\n".join(calc.plain_reading(r2))
        self.assertNotIn("预算", txt)
        self.assertNotIn("压力与容量允许", txt)

    def test_manual_verdict_no_d11(self):
        """手动模式没有压力预算：容量约束下的选项不能提 D11 或预算。"""
        r2 = calc.run(["--S", "100", "--K", "110", "--dte", "35", "--bid", "2.5", "--ask", "2.6", "--sigma", "0.4",
                       "--mu", "0.05", "--r", "0.04", "--shares", "500000", "--oi", "50", "--volume", "20", "--stress-R", "0.4"])
        self.assertTrue(r2["verdict"]["model"].startswith("容量下达不到"))
        txt = "\n".join([r2["verdict"]["final"]] + r2["verdict"]["lines"])
        self.assertNotIn("D11", txt)
        self.assertNotIn("预算", txt)
        self.assertIn("(b) 降低覆盖到 10 张", txt)

    def test_delta_source_ci_pairs(self):
        """δ 来源：原始值旁放原始 CI，下限 0 后的值旁放下限 0 后的 CI（数值现场取自 delta.json）。"""
        if not calc.DELTA_JSON.exists():
            self.skipTest("delta.json 不存在")
        d = json.loads(calc.DELTA_JSON.read_text(encoding="utf-8"))
        dfd = d["delta_for_decisions"]
        v = next(x for x in d["by_sigma"].values() if x["sigma_method"] == dfd["sigma_method"])
        src = calc.delta_info()["source"]
        self.assertIn(f"原始值 {v['delta_raw']:.5f}（95% CI [{v['delta_raw_lo']:.5f}, {v['delta_raw_hi']:.5f}]）", src)
        self.assertIn(f"下限 0 后 δ = {dfd['delta']:.5f}（95% CI [{v['delta_lo']:.5f}, {v['delta_hi']:.5f}]）", src)
        for x in d["by_sigma"].values():
            if x["sigma_method"] == dfd["sigma_method"]:
                continue
            s2 = calc.delta_for_method(calc.delta_info(), x["sigma_method"])["source"]
            with self.subTest(method=x["sigma_method"]):
                self.assertIn(f"原始值 {x['delta_raw']:.5f}（95% CI [{x['delta_raw_lo']:.5f}, {x['delta_raw_hi']:.5f}]）", s2)
                self.assertIn(f"下限 0 后 δ = {x['delta']:.5f}（95% CI [{x['delta_lo']:.5f}, {x['delta_hi']:.5f}]）", s2)

    def test_sens_lo_note_only_when_shown(self):
        mk = lambda m: {"method": m, "delta_method": "F1"}
        self.assertEqual(calc.sens_note([mk("P")]), "")
        t = calc.sens_note([mk("P"), mk("sens_hi")])
        self.assertIn("sens_hi 按定义是候选 σ", t)
        self.assertNotIn("sens_lo", t)
        self.assertNotIn("最低", t)
        self.assertIn("sens_lo", calc.sens_note([mk("sens_hi"), mk("sens_lo")]))

    def test_sens_note_table_comparison_matches_table(self):
        """"不是本表各行的最高/最低"只在表中确有更高/更低的 σ 时出现（INTC 例：sens_hi 取自 F6，也是表中最高）。"""
        mk = lambda m, s, src="F1": {"method": m, "delta_method": src, "sigma": s}
        t = calc.sens_note([mk("P", 0.60), mk("F6", 0.7525), mk("sens_hi", 0.7525, "F6")])
        self.assertNotIn("不是本表", t)
        t = calc.sens_note([mk("P", 0.60), mk("F7", 0.80), mk("sens_hi", 0.7525, "F6")])
        self.assertIn("sens_hi 不是本表各行的最高", t)
        t = calc.sens_note([mk("P", 0.60), mk("F7", 0.80), mk("sens_hi", 0.80), mk("sens_lo", 0.50)])
        self.assertNotIn("不是本表", t)
        t = calc.sens_note([mk("P", 0.40), mk("sens_hi", 0.80), mk("sens_lo", 0.50)])
        self.assertIn("sens_lo 不是本表各行的最低", t)
        self.assertNotIn("sens_hi 不是", t)

    def test_examples_header_uses_asof(self):
        f = calc.OUT / "CALC_EXAMPLES.md"
        if not f.exists():
            self.skipTest("CALC_EXAMPLES.md 尚未生成")
        head = f.read_text(encoding="utf-8").splitlines()[:8]
        line = next(x for x in head if x.startswith("**研究性质**"))
        self.assertIn(f"（{common.ASOF.date()} 收盘）", line)


class TestExamplesProvenance(unittest.TestCase):
    """已发布示例的运行清单必须与磁盘上的当前输入一致：上游（筛选等）重跑后若没重新生成示例，这里失败。"""

    def _manifests(self):
        f = calc.OUT / "run_manifest.json"
        if not f.exists():
            self.skipTest("run_manifest.json 尚未生成")
        man = json.loads(f.read_text(encoding="utf-8"))
        out = [("run_manifest.json", man)]
        for r in man["runs"]:
            out.append((r["json"], json.loads((ROOT / r["json"]).read_text(encoding="utf-8"))["manifest"]))
        return man, out

    def test_inputs_sha256_match_disk(self):
        _, mans = self._manifests()
        for name, m in mans:
            for path, h in m["inputs_sha256"].items():
                with self.subTest(manifest=name, input=path):
                    now = calc.sha256(ROOT / path) if (ROOT / path).exists() else None
                    self.assertEqual(h, now, f"{name} 记的 {path} 与磁盘不一致：重跑 calc.py --examples")

    def test_outputs_sha256_match_disk(self):
        man, _ = self._manifests()
        for path, h in man["outputs"].items():
            with self.subTest(output=path):
                self.assertEqual(h, calc.sha256(ROOT / path))

    def test_screen_finished(self):
        self.assertEqual(calc.screen_unfinished(), [])

    def test_examples_refuse_while_screen_running(self):
        with mock.patch.object(calc, "screen_unfinished", return_value=["research/cc14/screen/decisions.csv"]):
            with self.assertRaises(calc.CalcError):
                calc.examples()

    def test_examples_atomic_on_failure(self):
        """示例生成中途失败（这里让手动示例出错）时，example_*.json、CALC_EXAMPLES.md、run_manifest.json 都不被改动。"""
        before = {p.name: calc.sha256(p) for p in calc.OUT.glob("*") if p.is_file()}
        real = calc.run

        def boom(argv):
            if "--S" in argv:
                raise calc.CalcError("测试：模拟手动示例失败")
            return real(argv)
        with mock.patch.object(calc, "screen_unfinished", return_value=[]), mock.patch.object(calc, "run", side_effect=boom):
            with self.assertRaises(calc.CalcError):
                calc.examples()
        after = {p.name: calc.sha256(p) for p in calc.OUT.glob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_write_atomic_leaves_no_partial_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.json"
            f.write_text("old", encoding="utf-8")
            with mock.patch.object(calc.os, "replace", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    calc.write_atomic(f, "new")
            self.assertEqual(f.read_text(encoding="utf-8"), "old")
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()), ["x.json"])

    def test_examples_text_has_no_dash_punctuation(self):
        f = calc.OUT / "CALC_EXAMPLES.md"
        if not f.exists():
            self.skipTest("CALC_EXAMPLES.md 尚未生成")
        self.assertNotIn("——", f.read_text(encoding="utf-8"))


# ================================================================== 2. 模式 2 = core.py
class TestMode2MatchesCore(unittest.TestCase):
    CASES = [
        dict(S=100.0, K=110.0, dte=35, bid=1.2, ask=1.3, sigma=0.5, mu=0.10, r=0.04),
        dict(S=57.3, K=60.0, dte=42, N=28, bid=2.05, ask=2.25, sigma=0.72, mu=0.02, r=0.041, jump_sd=0.09,
             earnings_in_window=True, n_ex=2, earn_days=20, dividend=0.25, ex_days=12, beta=1.4),
        dict(S=250.0, K=265.0, dte=63, N=43, bid=6.1, ask=6.5, sigma=0.45, mu=0.30, r=0.04, jump_sd=0.12,
             earnings_in_window=True, n_ex=1),
    ]

    def direct(self, c):
        N = c.get("N", round(c["dte"] * 252 / 365))
        cross = bool(c.get("earnings_in_window"))
        n_ex = c.get("n_ex", 2 if cross else 0)
        kw = dict(cross=np.array([cross]))
        if cross:
            kw.update(jumps=core.JumpDist.normal(1.0), jump_scale=c["jump_sd"])
        if c.get("dividend") is not None:
            kw.update(div_amt=np.array([c["dividend"]]), div_tau=np.array([c["ex_days"] / 365.0]))
        T = c["dte"] / 365.0
        return core.Pricer(c["S"], np.array([c["K"]]), T, c["r"], c["sigma"], core.var_factor(N=N, n_ex=n_ex), **kw), T

    def test_equals_core(self):
        for c in self.CASES:
            with self.subTest(case=c):
                res = calc.compute_mode2(**c)
                fl = res["flat"]
                pr, T = self.direct(c)
                b, a = np.array([c["bid"]]), np.array([c["ask"]])
                ex, pa = pr.expected_excess(b, c["mu"])
                self.assertEqual(fl["A_ex_base"], float(ex[0]))
                self.assertEqual(fl["A_ex_user"], float(ex[0]))
                self.assertEqual(fl["A_p_assign"], float(pa[0]))
                self.assertEqual(fl["A_ex_mu0"], float(pr.expected_excess(b, c["r"])[0][0]))
                self.assertTrue(close(fl["A_mu_star"], pr.mu_star(b)[0]))
                self.assertTrue(close(fl["A_sigma_star"], pr.sigma_star(b, c["mu"])[0]))
                self.assertEqual(fl["A_p_loss"], float(pr.prob_loss(b, c["mu"])[0]))
                self.assertEqual(fl["A_cvar5"], float(pr.cvar(b, c["mu"])[0]))
                self.assertEqual(fl["A_p_min"], float(pr.p_min(c["mu"])[0]))
                self.assertEqual(fl["A_p_min_delta"], float(pr.p_min_delta(c["mu"])[0]))
                self.assertEqual(fl["A_q95"], float(pr.quantile(c["mu"], 0.95)[0]))
                d = pr.decompose(b, a, c["mu"])
                for k in ("friction", "vol_premium", "drift_cost"):
                    self.assertEqual(fl[f"A_{k}"], float(d[k][0]))
                    self.assertEqual(res["decomp"][k], float(d[k][0]))
                mults, tab = pr.p_min_grid(c["mu"], core.PMIN_GRID)
                for j, m in enumerate(mults):
                    self.assertEqual(fl[f"A_pmin_S{int(round(m * 100)):03d}"], float(tab[0, j]))
                if c.get("beta") is not None:
                    self.assertEqual(fl["A_ex_mu1"], float(pr.expected_excess(b, float(core.mu1(c["r"], c["beta"])))[0][0]))
                    self.assertTrue(close(fl["A_g_star_1y"], core.g_star(core.mu1(c["r"], c["beta"]), fl["A_mu_star"], T)))
                self.assertEqual(res["flat"]["N"], c.get("N", round(c["dte"] * 252 / 365)))

    def test_bmax_first_column_is_entry(self):
        """阈值表第一列（剩余全部 N 日）在 S/S_entry = 1 处 = C(μ)·e^{−rT} − f − h 向下取整。"""
        c = self.CASES[0]
        res = calc.compute_mode2(**c)
        pr, T = self.direct(c)
        bm = res["bmax"]
        i = [round(x, 2) for x in bm["rows"]].index(1.0)
        C = float(pr.moments(c["mu"])["C"][0])
        want = float(core.round_buy_down(C * math.exp(-c["r"] * T) - core.FEE - bm["h_hysteresis"], "nonpenny"))
        got = bm["table"][i][0]
        self.assertTrue((math.isnan(got) and want <= 0) or close(got, want))

    def test_stress(self):
        c = dict(self.CASES[0], stress_R=0.4, shares=10_000)
        res = calc.compute_mode2(**c)
        want = float(core.stress_loss(c["S"], c["K"], c["bid"], c["dte"] / 365.0, c["r"], 0.4, 1))
        self.assertEqual(res["stress"]["loss_per_contract"], want)
        self.assertEqual(res["n_contracts"], int(core.contracts_for(10_000, 0.2)))


# ================================================================== 2b. 张数、分批与拆分、r 扰动（核查意见的回归测试）
class TestOrderAndCount(unittest.TestCase):
    def test_split_required_follows_screen(self):
        """§11.7 v0.3：总张数 > 本行权价一日上限时不给单一行权价的多日计划，列出筛选 split_plan.csv 的腿。"""
        sp = pd.read_csv(SCR / "split_plan.csv")
        sp = sp[(sp.rule == "user") & sp.contract.notna()]
        checked = 0
        for (t, sel), g in sp.groupby(["ticker", "select_contract"]):
            with self.subTest(ticker=t, contract=sel):
                res = mode1(t, sel)
                o, v = res["order"], res["verdict"]
                if not v["model"].startswith(calc.TRADEABLE) or v["n_allowed"] != int(g.split_n_target.iloc[0]):
                    continue
                self.assertEqual(o["split_required"], bool(g.split_required.iloc[0]))
                if o["split_required"]:
                    self.assertEqual(o["batch_plan"], [])
                    self.assertIn("§11.7 要求拆到 2–3 个行权价", o["plan_text"])
                    if int(g.split_n_total.iloc[0]) == v["n_allowed"]:
                        self.assertEqual([(x["contract"], x["n_contracts"]) for x in o["split_legs"]],
                                         [(x.contract, int(x.n_contracts)) for x in g.sort_values("leg").itertuples()])
                else:
                    self.assertEqual(o["batch_plan"], [v["n_allowed"]])
                checked += 1
        self.assertGreater(checked, 0)

    def test_intc_k170_split(self):
        d = pd.read_csv(SCR / "decisions.csv")
        z = d[(d.row_type == "name") & (d.ticker == "INTC") & d.contract.notna()]
        if z.empty or z.contract.iloc[0] != "2026-10-23 K170":
            self.skipTest("筛选对 INTC 的选约已不是 2026-10-23 K170")
        res = mode1("INTC", "2026-10-23 K170")
        n, vol = res["verdict"]["n_allowed"], res["flat"]["volume"]
        self.assertEqual(res["order"]["split_required"], bool(core.split_required(n, vol)))
        self.assertTrue(res["order"]["split_required"])
        self.assertEqual(res["order"]["batch_plan"], [])

    def test_no_plan_when_not_selling(self):
        for t, cid in screen_contracts():
            with self.subTest(ticker=t, contract=cid):
                res = mode1(t, cid)
                if not res["verdict"]["model"].startswith(calc.TRADEABLE):
                    self.assertEqual(res["order"]["batch_plan"], [])
                    self.assertEqual(res["order"]["batch_n"], 0)
                    self.assertEqual(res["order"]["split_legs"], [])

    def test_coverage_30_capped_when_conditions_fail(self):
        """WDC，D11 = 5000 bp（预算不约束），--coverage 0.3：§10 条件不满足时张数按 20%。"""
        res = calc.compute_mode1("WDC", "2026-11-20", 700, coverage=0.3, d11=5000)
        sh = res["shares"]
        n20, n30 = int(core.contracts_for(sh, 0.2)), int(core.contracts_for(sh, 0.3))
        want = n30 if res["cov30"]["coverage"] == 0.30 else n20
        self.assertEqual(res["n_contracts"], want)
        self.assertLessEqual(res["verdict"]["n_allowed"], want)
        if res["cov30"]["coverage"] != 0.30:
            self.assertEqual(res["coverage_used"], 0.2)
            if res["verdict"]["model"] == "卖":
                self.assertEqual(res["verdict"]["n_allowed"], n20)
            self.assertLessEqual(res["order"]["batch_n"], n20)
        m2 = calc.compute_mode2(S=100.0, K=110.0, dte=35, bid=1.2, ask=1.3, sigma=0.5, mu=0.1, r=0.04,
                                shares=10_000, coverage=0.3)
        self.assertEqual(m2["n_contracts"], int(core.contracts_for(10_000, 0.2)))

    def test_fewer_than_one_contract(self):
        base = ["--S", "100", "--K", "110", "--dte", "35", "--bid", "1.2", "--ask", "1.3", "--sigma", "0.0001",
                "--mu", "0.1", "--r", "0.04"]
        for sh in ("100", "0"):
            with self.subTest(shares=sh):
                r = calc.run(base + ["--shares", sh])
                self.assertEqual(r["n_contracts"], 0)
                self.assertTrue(r["verdict"]["model"].startswith("不可做"), r["verdict"]["model"])
                self.assertEqual(r["verdict"]["n_allowed"], 0)
                self.assertEqual(r["order"]["batch_plan"], [])
        t, cid = screen_contracts()[0]
        e, k = split_cid(cid)
        r0 = calc.compute_mode1(t, e, k, shares=0)
        self.assertTrue(r0["verdict"]["model"].startswith("不可做"))
        self.assertIn("执行账户无持仓", r0["verdict"]["final"])
        self.assertNotIn("13F 无持仓", r0["verdict"]["final"])

    def test_r_bump_moves_mu(self):
        """模式 1 的 r 扰动：μ0、μ1、μ2 随 r 同幅移动（§6）；联动效应 ≈ μ 固定效应 + μ_base 位移 × ∂E[X]/∂μ。"""
        for t, cid in screen_contracts():
            with self.subTest(ticker=t, contract=cid):
                res = mode1(t, cid)
                sn = res["sensitivities"]
                self.assertIn("r_mu_fixed", sn)
                mus = core.mu_scenarios(t, res["r"] + 0.0025, calc.beta_info(t)["beta_raw"], res["T"], res["flat"]["mu4"])
                dmu = float(mus["mu_base"]) - res["mu_base"]
                self.assertTrue(close(dmu, 0.0025, rtol=1e-9, atol=1e-12))
                approx = sn["r_mu_fixed"]["d_ex"] + dmu / 0.01 * sn["mu"]["d_ex"]
                self.assertLess(abs(sn["r"]["d_ex"] - approx), 0.05 * abs(dmu / 0.01 * sn["mu"]["d_ex"]) + 1e-7)
                self.assertLess(sn["r"]["d_ex"], sn["r_mu_fixed"]["d_ex"])


# ================================================================== 3. 参数校验
M2 = ["--S", "100", "--K", "110", "--dte", "35", "--bid", "1.2", "--ask", "1.3", "--sigma", "0.5", "--mu", "0.1", "--r", "0.04"]


class TestValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t, cid = screen_contracts()[0]
        e, k = split_cid(cid)
        cls.M1 = ["--ticker", t, "--expiry", e, "--strike", f"{k:g}"]

    def bad(self, argv, frag=None):
        with self.assertRaises(calc.CalcError) as cm:
            calc.run(argv)
        if frag:
            self.assertIn(frag, str(cm.exception))

    def test_mode_selection(self):
        self.bad([], "--ticker")
        self.bad(self.M1 + ["--S", "100"], "不能混用")
        self.bad(["--ticker", "INTC"], "缺少必填参数")
        self.bad(["--examples", "--ticker", "INTC"], "--examples")

    def test_mode1_args(self):
        self.bad(["--ticker", "AAPL", "--expiry", "2026-10-23", "--strike", "100"], "十四只")
        self.bad(self.M1[:3] + ["2030-01-17"] + self.M1[4:], "没有")
        self.bad(self.M1[:5] + ["0.123"], "没有行权价")
        self.bad(self.M1[:3] + ["2026-09-01"] + self.M1[4:], "不晚于决策日")
        self.bad(self.M1[:3] + ["not-a-date"] + self.M1[4:], "YYYY-MM-DD")
        self.bad(self.M1 + ["--bid", "1.0"], "同时给出")
        self.bad(self.M1 + ["--bid", "2.0", "--ask", "1.0"], "报价不合法")
        self.bad(self.M1 + ["--coverage", "0.25"], "0.2 或 0.3")
        self.bad(self.M1 + ["--asof", "2026-09-24"], "--asof")
        self.bad(self.M1 + ["--sigma-method", "F9"], "不可用")
        self.bad(self.M1 + ["--shares", "-5"], "非负整数")
        self.bad(self.M1 + ["--shares", "10.5"], "非负整数")
        for v in ("inf", "nan", "-inf"):
            self.bad(self.M1 + [f"--shares={v}"], "有限数")
        self.bad(self.M1 + ["--d11", "nan"], "有限数")
        self.bad(self.M1 + ["--mu", "inf"], "有限数")
        e, k = self.M1[3], float(self.M1[5])
        with self.assertRaises(calc.CalcError):                         # 直接调用也挡 inf/nan
            calc.compute_mode1(self.M1[1], e, k, shares=float("inf"))
        with self.assertRaises(calc.CalcError):
            calc.compute_mode1(self.M1[1], e, k, shares=float("nan"))
        self.bad(self.M1 + ["--d11", "0"], "--d11")
        self.bad(self.M1 + ["--tick-class", "penny"], "模式 2")
        self.bad(self.M1 + ["--strike", "abc"])                          # argparse 类型错误也走 CalcError

    def test_mode2_args(self):
        self.bad(M2[:-2], "--r")
        self.bad(M2 + ["--jump-sd", "0.1"], "同时给出")
        self.bad(M2 + ["--earnings-in-window"], "同时给出")
        self.bad(M2 + ["--dividend", "0.5"], "同时给出")
        self.bad(M2 + ["--dividend", "0.5", "--ex-days", "40"], "--ex-days")
        self.bad(M2 + ["--N", "40"], "--N")
        self.bad(M2 + ["--oi", "100"], "同时给出")
        self.bad([x if x != "0.5" else "-0.5" for x in M2], "--sigma")
        self.bad([x if x != "35" else "0" for x in M2], "--dte")
        self.bad(M2 + ["--tick-class", "dime"], "--tick-class")
        self.bad(M2 + ["--n-ex", "2"], "--n-ex")
        self.bad(M2 + ["--jump-sd", "0.1", "--earnings-in-window", "--earn-days", "50"], "--earn-days")
        self.bad(M2 + ["--sigma-method", "F1"], "只用于模式 1")
        self.bad(M2 + ["--coverage", "0.5"], "0.2 或 0.3")
        for v in ("inf", "nan"):
            self.bad(M2 + ["--shares", v], "有限数")
            self.bad(M2 + ["--N", v], "有限数")
            self.bad(M2 + ["--oi", v, "--volume", "10"], "有限数")
            self.bad(M2 + ["--oi", "100", "--volume", v], "有限数")
            self.bad(M2 + ["--delta", v], "有限数")
        self.bad(M2 + ["--oi", "-5", "--volume", "10"], "--oi")
        self.bad(M2 + ["--oi", "100", "--volume", "-1"], "--volume")
        self.bad(M2 + ["--oi", "10.5", "--volume", "10"], "--oi")
        self.bad(M2 + ["--delta", "-0.5"], "--delta")
        self.bad(M2 + ["--delta", "1"], "--delta")
        kw = dict(S=100.0, K=110.0, dte=35, bid=1.2, ask=1.3, sigma=0.5, mu=0.10, r=0.04)
        for extra in (dict(shares=float("inf")), dict(shares=float("nan")), dict(oi=float("nan"), volume=10.0),
                      dict(oi=100.0, volume=float("nan")), dict(oi=-1.0, volume=10.0), dict(delta=float("nan")),
                      dict(delta=-0.5), dict(N=float("nan")), dict(n_ex=float("nan"))):
            with self.subTest(**{k_: str(v_) for k_, v_ in extra.items()}):
                with self.assertRaises(calc.CalcError):                 # 直接调用 compute_mode2 也拒绝
                    calc.compute_mode2(**kw, **extra)
        ok = calc.run(M2 + ["--oi", "100", "--volume", "0", "--delta", "0"])   # 边界值合法
        self.assertEqual(ok["delta"], 0.0)
        self.assertEqual(ok["flat"]["cap_vol"], 0)

    def test_main_exit_codes_and_json(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(calc.main(["--S", "100"]), 2)
        self.assertIn("参数错误", err.getvalue())
        jp = Path(tmp.name) / "m2.json"
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(calc.main(M2 + ["--json", str(jp)]), 0)
        self.assertIn("对结论的影响方向", out.getvalue())

        def no_const(x):
            raise ValueError(f"JSON 含非标准常量 {x}")
        j = json.loads(jp.read_text(encoding="utf-8"), parse_constant=no_const)
        self.assertEqual(j["mode"], 2)
        self.assertIn("inputs_sha256", j["manifest"])
        self.assertIn("timestamp_utc", j["manifest"])
        self.assertEqual(j["manifest"]["argv"], M2 + ["--json", str(jp)])


def _write_manifest(result: unittest.TestResult, started: datetime):
    files = calc.input_files() + [SCR / "candidates_INTC.csv", SCR / "selection.csv", SCR / "pmin_tables.csv",
                                  SCR / "threshold_tables.csv", Path(__file__).resolve()]
    man = calc.manifest(sys.argv, files)
    man.update({"started_utc": started.isoformat(timespec="seconds"), "tests_run": result.testsRun,
                "failures": len(result.failures), "errors": len(result.errors),
                "contracts_compared": [f"{t} {c}" for t, c in screen_contracts()],
                "tolerance": {"rtol": RTOL, "atol": ATOL}})
    (Path(__file__).resolve().parent / "test_run_manifest.json").write_text(
        json.dumps(calc.jsonable(man), ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    t0 = datetime.now(timezone.utc)
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    _write_manifest(res, t0)
    sys.exit(0 if res.wasSuccessful() else 1)
