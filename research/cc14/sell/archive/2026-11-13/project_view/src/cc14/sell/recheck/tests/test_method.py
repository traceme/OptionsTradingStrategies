"""src/cc14/sell/recheck/method.py 的测试（只读输入；不写文件）。

运行（项目根目录；unittest，可直接作为脚本运行；不联网）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/tests/test_method.py
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import numpy as np
import pandas as pd
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("recheck_method", HERE.parent / "method.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)


_OUT = None
# 2026-10-02 那一期的具体读数（ENTG、FORM 的分项判定、样本剔除名单等）只在该期复算时核对；其余各期只核对规则与恒等式
WEEK_1002 = pd.Timestamp(M.ASOF) == pd.Timestamp("2026-10-02")


def get_out():
    global _OUT
    if _OUT is None:
        _OUT = M.build()
    return _OUT


class TestMethod(unittest.TestCase):
    def test_band_thresholds(self):
        assert M.band(0.15) == M.OVER
        assert M.band(0.1499) == M.FAIR
        assert M.band(-0.15) == M.UNDER
        assert M.band(-0.1499) == M.FAIR
        assert M.band(np.nan) == M.NA


    def test_composite_rules(self):
        r = pd.Series({"V1": M.EXP, "V2": M.NEU, "V3": M.EXP, "V4": M.NEU, "V5": "不成立"})
        assert M.comp(r, "spec") == "合理"
        assert M.comp(r, "two_exp") == "偏贵"
        r["V5"] = "成立"
        assert M.comp(r, "spec") == "偏贵"
        r2 = pd.Series({"V1": M.NA, "V2": M.CHP, "V3": M.NA, "V4": M.NA, "V5": M.NA})
        assert M.comp(r2, "spec") == "数据不足"


    def test_base_reproduced(self):
        out = get_out()
        b = out["base"]
        assert (b["verdict_recomputed"] == b["verdict_orig"]).all()
        if WEEK_1002:
            assert b.loc["ENTG", "verdict_orig"] == "合理" and b.loc["FORM", "verdict_orig"] == "合理"


    def test_v1_readings(self):
        out = get_out()
        v = out["V1R"].set_index("ticker")
        assert (v["v1_both"] == v["orig_v1"]).all()
        if WEEK_1002:
            # 10-02 期 FORM：EV/Sales 满足、P/E 79.3 分位不满足
            assert v.loc["FORM", "evs_verdict"] == M.EXP and v.loc["FORM", "pe_verdict"] == M.NEU
            assert v.loc["FORM", "v1_either"] == M.EXP and v.loc["FORM", "v1_both"] == M.NEU
            # 10-02 期 ENTG：两项都不满足，任何读法都是中性
            assert set(v.loc["ENTG", ["v1_both", "v1_either", "v1_evs_only", "v1_avg", "v1_pe_first"]]) == {M.NEU}
        # 两项平均的算术（两项都有值的名字逐只核对）
        for t, r in v.iterrows():
            if np.isfinite([r["evs_pct"], r["pe_pct"]]).all():
                assert math.isclose(r["avg_pct"], (r["evs_pct"] + r["pe_pct"]) / 2), t
            if np.isfinite([r["evs_vs_median"], r["pe_vs_median"]]).all():
                assert math.isclose(1 + r["avg_vs_median_geo"], math.sqrt((1 + r["evs_vs_median"]) * (1 + r["pe_vs_median"]))), t


    def test_v2_base_fit_matches_original(self):
        out = get_out()
        R = out["inputs"]["R"]
        f = out["fits"]["base_gm"]
        assert np.allclose(f["resid"].reindex(R.index).values, R["resid"].values, atol=1e-9)
        # 调整 R² 与估值阶段写出的主规格一致（不写死某一期的数值）
        pc = pd.read_csv(M.V.OUT / "peer_regression_coef.csv")
        orig = pc[pc["spec"].str.startswith("主规格")]["adj_r2"].iloc[0]
        assert math.isclose(out["v2_info"].set_index("spec").loc["base_gm", "adj_r2"], orig, rel_tol=1e-9, abs_tol=1e-12)


    def test_ebitda_fix_only_entg(self):
        out = get_out()
        eb = out["eb"]
        fixed = eb[eb["ebitda_note"].str.contains("摊销", na=False)].index.tolist()
        assert fixed == ["ENTG"]
        e = eb.loc["ENTG"]
        assert math.isclose(e["ttm_ebitda_used"], e["ttm_op_income"] + e["ttm_dep"] + e["ttm_amort"])
        assert e["ttm_ebitda_used"] > e["ttm_ebitda_snapshot"]


    def test_group_excludes_self(self):
        out = get_out()
        G, grp = out["G"], out["grp"]
        for t in ["ENTG", "FORM"]:
            ind = grp.loc[t, "industry"]
            others = G[(G["industry"] == ind) & (G.index != t)]
            assert t not in grp.loc[t, "peers"].split()
            assert math.isclose(grp.loc[t, "grp_evs_median"], float(others["ev_ntm_sales"].median()))
            assert grp.loc[t, "n_others"] >= M.GROUP_RULE["min_group_n"]


    def test_extras_screen(self):
        out = get_out()
        scr = out["screen"]
        if len(scr):
            inc = scr[scr["included"]]
            ext = out["ext"].set_index("ticker")
            for t in inc["ticker"]:
                assert ext.loc[t, "industry"] == "Semiconductor Equipment & Materials"
            # 非美元财报不纳入
            assert not scr[(scr["currency"] != "USD") & scr["included"]].shape[0]


    def test_v3_clip_reproduces_and_direction(self):
        out = get_out()
        v = out["v3b"]
        assert v["check_clip_equals_orig"].all()
        # 截断只会降低 WACC：原始 β > 2 时原始 WACC 更高、g* 更高
        hi = v[v["beta_raw"] > 2.0]
        assert (hi["wacc_raw"] > hi["wacc_clip"]).all()
        assert (hi["gstar_raw"] > hi["gstar_clip"]).all()


    def test_v4_v5(self):
        out = get_out()
        x = out["V45"]
        if WEEK_1002:
            assert x.loc["FORM", "v4_mean"] == M.EXP and x.loc["FORM", "v4_median"] == M.NEU
            assert x.loc["FORM", "v5_base"] == "不成立" and x.loc["FORM", "v5_1.35"] == "成立"
        assert x["check_v4_mean_equals_orig"].all()
        # 规则逐只重算：V4 按估值阶段的 verdict_v4；“贵（弱）”不计入时记中性；V5 备选阈值
        for t, r in x.iterrows():
            if np.isfinite(r["pt_mean"]):
                assert r["v4_mean"] == M.V.verdict_v4(r["price"], float(r["pt_mean"])), t
            if np.isfinite(r["pt_median"]):
                assert r["v4_median"] == M.V.verdict_v4(r["price"], float(r["pt_median"])), t
            assert r["v4_no_exp"] == (M.NEU if r["v4_mean"] == M.EXP else r["v4_mean"]), t
            for a in M.P["v5_alt"]:
                if np.isfinite([r["v5_ratio"], r["v5_ret252"]]).all():
                    want = "成立" if r["v5_ratio"] >= a and r["v5_ret252"] >= M.V.P["v5_ret"] else "不成立"
                    assert r[f"v5_{a:.2f}"] == want, (t, a)


    def test_factorial(self):
        out = get_out()
        FA = out["FA"]
        n = len(FA[["V1", "V2", "V3", "V4", "V5"]].drop_duplicates())
        assert n == 3 * 6 * 4 * 3 * 2
        assert len(FA) == n * len(M.TARGETS)
        s = out["FAS"]
        assert (s["n_combos"] == n).all()
        # 原规则的组合一定给出原判定
        b = FA[(FA["V1"] == "both") & (FA["V2"] == "base") & (FA["V3"] == "clip") & (FA["V4"] == "mean") & (FA["V5"] == "1.40")]
        assert (b.set_index("ticker")["verdict"].reindex(M.TARGETS) == out["base"]["verdict_orig"]).all()


    def test_fair_values(self):
        out = get_out()
        FV = out["FV"]
        ok = FV[FV["over"].notna()]
        assert np.allclose(ok["over"], ok["price_cmp"] / ok["fair"] - 1)
        UB = out["UB"]
        assert (UB["n_est"] == UB[["n_over", "n_fair", "n_under"]].sum(axis=1)).all()


    def test_ebitda_sweep_leverage(self):
        out = get_out()
        sw = out["sweep"].set_index("sample")
        full = sw.loc["EBITDA > 0"]
        m15 = sw.loc[f"EBITDA 利润率 ≥ {M.P['ebitda_margin_main']:.0%}"]
        if WEEK_1002:
            # 10-02 期：收紧到 15% 正好去掉 EBITDA 接近 0 的三只，增速的解释力随之消失
            assert set(m15["dropped_vs_ebitda_pos"].split()) == {"NBIS", "AXTI", "BE"}
            assert full["adj_r2"] > 0.4 and m15["adj_r2"] < 0.05
            # FORM 在每个可判定样本都判贵；ENTG 只在含杠杆点的全样本判贵
            v = sw[sw["FORM_verdict"] != M.NA]["FORM_verdict"]
            assert (v == M.EXP).all()
            assert full["ENTG_verdict"] == M.EXP and m15["ENTG_verdict"] == M.NEU
        # 收紧样本只会去掉名字：15% 样本是全样本的子集
        assert int(m15["n"]) <= int(full["n"])
        cat = out["catalog"].set_index("key")
        assert cat.loc["v2_ebitda", "defensible"].startswith("否") and cat.loc["v2_ebitda_m15", "defensible"] == "是"


    def test_f8_uses_clean_sample(self):
        out = get_out()
        FV, v2e, eb = out["FV"], out["v2e"], out["eb"]
        f8 = FV[(FV["estimator"] == "F8_ebitda_reg") & FV["fair"].notna()]
        assert set(f8["ticker"]) <= set(v2e[v2e["in_m15"]].index)
        assert not FV[FV["estimator"] == "F8x_ebitda_reg_all"]["in_pool"].any()
        assert out["UB"]["n_est"].le(len(M.POOLED)).all()


    def test_mix_sensitivity(self):
        out = get_out()
        MIX, UB = out["MIX"], out["UB"]
        assert np.allclose(MIX["all10"].astype(float), UB["over_median"].astype(float), equal_nan=True)
        for t in M.TARGETS:
            bands = {MIX.loc[t, f"{k}_band"] for k, _ in M.MIXES} - {M.NA}
            assert MIX.loc[t, "robust"] == (len(bands) == 1)
            if MIX.loc[t, "robust"]:
                assert MIX.loc[t, "robust_band"] == next(iter(bands)), t
        if WEEK_1002:   # 10-02 期：FORM 各种汇总都判高估；ENTG 随汇总方式换档
            assert MIX.loc["FORM", "robust"] and MIX.loc["FORM", "robust_band"] == M.OVER
            assert not MIX.loc["ENTG", "robust"]


    def test_report_text_style(self):
        out = get_out()
        txt = M.render(out)
        assert "—" not in txt and "–" not in txt


if __name__ == "__main__":
    unittest.main(verbosity=1)
