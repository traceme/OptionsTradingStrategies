"""src/cc14/sell/recheck/intrinsic.py 的测试（unittest，离线，只读存档与产出）。

运行（项目根目录）：
    /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/tests/test_intrinsic.py
前半部分是不依赖输出文件的单元测试；后半部分核对 build 已写出的结果（缺文件时跳过）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import re
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import intrinsic as I  # noqa: E402

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
HAVE_OUT = (I.OUT / "REPORT.md").exists()


def base_inp(**kw):
    # 合成六月季末：生产模型按实际季末、财年边界与已披露 YTD 扣除过去现金流。
    inp = {"fy2025_rev": 100.0, "fy26": 103.0, "ytd_rev": 50.0,
           "bs_end": "2026-06-30", "fy26_start": "2026-01-01", "fy26_end": "2026-12-31", "fy27_end": "2027-12-31",
           "m_run": 0.25, "tax": 0.15, "dep_m": 0.04,
           "capex_m": 0.06, "capex_T": 0.06, "nwc_ratio": 0.2, "tau": 0.0, "net_claims": 0.0, "shares": 1.0, "ev_mkt": 1000.0}
    inp.update(kw)
    return inp


class TestIntrinsic(unittest.TestCase):
    def test_failed_search_is_not_zero_hits(self):
        self.assertEqual(I.search_count_text({'q':0},'q'),'命中 0 条')
        self.assertEqual(I.search_count_text({'q':12},'q'),'命中 12 条')
        for values in ({},{'q':np.nan}):
            self.assertEqual(I.search_count_text(values,'q'),'未取得结果（请求失败，不是零命中）')

    def test_v3_mechanics_reproduce_old_gstar(self):
        old = pd.read_csv(I.VOUT / "reverse_dcf.csv").set_index("ticker")
        for t in I.TICKERS:
            r = old.loc[t]
            g = I.v3_gstar(float(r["ev_ifc_local"]), float(r["rev0_ttm"]), float(r["fcf_margin_ss"]), float(r["wacc"]), float(r["g_terminal"]))
            assert abs(g - float(r["g_star"])) < 1e-5

    def test_growth_path_endpoints(self):
        g = I.growth_path(0.20, 0.09, None)
        assert abs(g[2030] - 0.09) < 1e-12 and abs(g[2035] - I.P["g_terminal"]) < 1e-12
        assert g[2028] > g[2029] > g[2030]
        d = I.growth_path(0.20, 0.07, -0.05)
        assert d[2028] == -0.05 and d[2029] == 0.07 and d[2030] == 0.07

    def test_value_monotone_in_wacc_margin_growth(self):
        inp = base_inp()
        sc = {"fy27": 110.0, "g_ind": 0.08, "m_ss": 0.25, "drawdown": None}
        v = [I.per_share(inp, sc, w) for w in (0.08, 0.10, 0.12)]
        assert v[0] > v[1] > v[2] > 0
        assert I.per_share(inp, dict(sc, m_ss=0.30), 0.10) > v[1]
        assert I.per_share(inp, dict(sc, g_ind=0.12), 0.10) > v[1]

    def test_steady_state_perpetuity_consistency(self):
        """营收全程按 g_T 增长、利润率不变、无营运资本、无滚动：价值应等于逐年现值之和加终值现值，且终值按 Gordon 公式。"""
        gT = I.P["g_terminal"]
        inp = base_inp(fy26=100.0 * (1 + gT), ytd_rev=50.0 * (1 + gT), nwc_ratio=0.0, m_run=0.25)
        sc = {"fy27": 100.0 * (1 + gT) ** 2, "g_ind": gT, "m_ss": 0.25, "drawdown": None}
        tab, res = I.project(inp, sc, 0.10)
        body = tab[tab.year != "终值"]
        assert np.allclose(body["growth"].astype(float), gT)
        term = tab[tab.year == "终值"].iloc[0]
        assert abs(term["tv"] - term["fcf"] / (0.10 - gT)) < 1e-9
        assert abs(res["ev_base_date"] - (body["pv"].sum() + term["pv"])) < 1e-6

    def test_projection_uses_remaining_fiscal_period(self):
        sc = {"fy27": 110.0, "g_ind": 0.08, "m_ss": 0.25, "drawdown": None}
        for bs_end, ytd, days_left in (("2026-06-30", 50.0, 184), ("2026-09-30", 75.0, 92),
                                      ("2026-12-31", 103.0, 0)):
            with self.subTest(bs_end=bs_end):
                tab, _ = I.project(base_inp(bs_end=bs_end, ytd_rev=ytd), sc, 0.10)
                body = tab[tab.year != "终值"].set_index("year")
                if days_left:
                    row = body.loc[2026]
                    self.assertAlmostEqual(row["span_years"], days_left / 365)
                    self.assertAlmostEqual(row["t_mid"], days_left / 2 / 365.25)
                    self.assertAlmostEqual(row["revenue"], 103.0 - ytd)
                    self.assertAlmostEqual(row["delta_nwc"], 0.2 * 3.0 * days_left / 365)
                    self.assertAlmostEqual(row["pv"], row["fcf"] / 1.10 ** (days_left / 2 / 365.25))
                else:
                    self.assertNotIn(2026, body.index)
                self.assertAlmostEqual(body.loc[2027, "t_mid"], (days_left + 365 / 2) / 365.25)
                self.assertEqual(body.loc[2027, "revenue"], 110.0)

    def test_projection_rejects_inconsistent_fiscal_inputs(self):
        sc = {"fy27": 110.0, "g_ind": 0.08, "m_ss": 0.25, "drawdown": None}
        for overrides, message in (({"bs_end": "2027-01-01"}, "超出 FY2026"),
                                   ({"bs_end": "2026-12-31", "ytd_rev": 100.0}, "完整 FY2026"),
                                   ({"ytd_rev": 103.0}, "不高于已披露 YTD")):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(ValueError, message):
                I.project(base_inp(**overrides), sc, 0.10)

    def test_implied_wacc_roundtrip(self):
        inp = base_inp()
        sc = {"fy27": 110.0, "g_ind": 0.08, "m_ss": 0.25, "drawdown": None}
        v = I.per_share(inp, sc, 0.095)
        assert abs(I.implied_wacc(inp, sc, v) - 0.095) < 1e-5

    def test_market_paths_and_overrides(self):
        """对齐路径：2028 至 2030 年为市场增速；原式在 2031 年起即为国债利率；g_path、g_T 覆盖生效；隐含回报可逆。"""
        mp = I.market_paths(0.14, 0.0475)
        assert set(mp) == {"仅 2028 至 2030 年增速对齐", *I.ALIGNED}
        for gp, gT, _ in mp.values():
            assert all(abs(gp[y] - 0.14) < 1e-12 for y in I.P["fade_to_ind_years"])
        gp, gT, _ = mp["Damodaran 原式（高增长后直接转永续）"]
        assert gT == 0.0475 and all(abs(gp[y] - 0.0475) < 1e-12 for y in I.P["fade_to_terminal_years"])
        gp, gT, _ = mp["增速与终值都对齐（五年收敛）"]
        assert abs(gp[I.P["last_year"]] - 0.0475) < 1e-12
        gp, gT, _ = mp["仅 2028 至 2030 年增速对齐"]
        assert gT == I.P["g_terminal"] and abs(gp[I.P["last_year"]] - I.P["g_terminal"]) < 1e-12
        inp = base_inp()
        sc = {"fy27": 110.0, "g_ind": 0.08, "m_ss": 0.25, "drawdown": None}
        al = dict(sc, g_path=mp["增速与终值都对齐（五年收敛）"][0], g_T=0.0475)
        tab, _ = I.project(inp, al, 0.10)
        body = tab[tab.year != "终值"].set_index("year")
        assert abs(float(body.loc[2029, "growth"]) - 0.14) < 1e-9
        assert abs(float(tab[tab.year == "终值"]["growth"].iloc[0]) - 0.0475) < 1e-12
        assert I.per_share(inp, al, 0.10) > I.per_share(inp, sc, 0.10)
        v = I.per_share(inp, al, 0.09)
        assert abs(I.implied_wacc(inp, al, v) - 0.09) < 1e-5

    def test_implied_ke_unlevers_correctly(self):
        inp = {"debt": 20.0, "mktcap": 80.0, "kd": 0.05, "tax": 0.2}
        ke = I.implied_ke(inp, 0.08)
        assert abs(0.8 * ke + 0.2 * 0.05 * 0.8 - 0.08) < 1e-12
        assert I.implied_ke(dict(inp, debt=0.0), 0.08) == 0.08

    def test_verdict_band(self):
        # 用户口径 ±10%（2026-10-04 起，取代 09-28 的 ±15%）
        assert I.P["user_band"] == 0.10
        assert I.verdict(111.0, 100.0) == "高估"
        assert I.verdict(109.0, 100.0) == "合理"
        assert I.verdict(91.0, 100.0) == "合理"
        assert I.verdict(89.0, 100.0) == "低估"

    @unittest.skipUnless(HAVE_OUT, "先运行 build")
    def test_outputs_consistent(self):
        fv = pd.read_csv(I.OUT / "fair_value.csv")
        for t in I.TICKERS:
            f = fv[fv.ticker == t].set_index("scenario")
            pw = sum(I.P["prob"][k] * float(f.loc[k, "per_share"]) for k in I.SCEN)
            assert abs(pw - float(f.loc["概率加权", "per_share"])) < 1e-9
            assert float(f.loc["熊", "per_share"]) <= float(f.loc["基准", "per_share"]) <= float(f.loc["牛", "per_share"])
        wg = pd.read_csv(I.OUT / "wacc_grid.csv")
        assert wg.groupby("ticker")["primary"].sum().eq(1).all()
        rv = pd.read_csv(I.OUT / "reverse_dcf.csv")
        chk = rv[rv.method == "旧 V3 机械复算核对"]
        old = pd.read_csv(I.VOUT / "reverse_dcf.csv").set_index("ticker")
        for _, r in chk.iterrows():
            assert abs(float(r["value"]) - float(old.loc[r["ticker"], "g_star"])) < 1e-5

    @unittest.skipUnless(HAVE_OUT, "先运行 build")
    def test_market_compare_consistent_with_report(self):
        """market_compare.csv：本模型口径基准情景 = fair_value 的隐含回报；报告的市场比较措辞与数据一致。"""
        mk = pd.read_csv(I.OUT / "market_compare.csv")
        fv = pd.read_csv(I.OUT / "fair_value.csv")
        txt = (I.OUT / "REPORT.md").read_text(encoding="utf-8")
        for t in I.TICKERS:
            own = mk[(mk.ticker == t) & (mk.growth_basis == "本模型主设定口径") & (mk.cashflow_basis == "基准情景")]
            base = fv[(fv.ticker == t) & (fv.scenario == "基准")]
            assert abs(float(own.implied_irr_firm.iloc[0]) - float(base.implied_irr.iloc[0])) < 1e-9
            ms = I.mkt_summary(mk, t)
            if ms["flag"] == "持平":
                assert ms["lo"] <= ms["mkt"] <= ms["hi"]
                assert f"{t} 按市场同口径与市场基本持平" in txt
        assert "说明两只相对市场整体也偏贵" not in txt

    @unittest.skipUnless(HAVE_OUT, "先运行 build")
    def test_no_contact_email_in_outputs(self):
        # 不读取私人配置；任意邮箱泄漏均失败。
        paths = [p for p in I.OUT.rglob("*") if p.is_file()] + [I.MANIFEST]
        for p in paths:
            self.assertIsNone(EMAIL_RE.search(p.read_text(encoding="utf-8", errors="ignore")), str(p))

    @unittest.skipUnless(HAVE_OUT, "先运行 build")
    def test_report_no_dash_punctuation(self):
        txt = (I.OUT / "REPORT.md").read_text(encoding="utf-8")
        assert "—" not in txt and "––" not in txt


    @unittest.skipUnless(HAVE_OUT, "先运行 build")
    def test_report_email_generic(self):
        for p in I.OUT.glob("*.*"):
            if p.suffix in (".csv", ".md", ".json"):
                self.assertIsNone(EMAIL_RE.search(p.read_text(encoding="utf-8")), p.name)


if __name__ == "__main__":
    unittest.main(verbosity=1)
