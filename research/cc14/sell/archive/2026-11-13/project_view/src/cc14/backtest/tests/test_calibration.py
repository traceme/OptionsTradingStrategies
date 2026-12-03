"""cc14 §13.4 校准（src/cc14/backtest/calibration.py）的测试。

运行（项目根目录；本机没有 pytest，用 unittest）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/backtest/tests/test_calibration.py
脚本方式运行时另写运行清单 research/cc14/backtest/calibration/test_run_manifest.json。

覆盖
 (1) 自助机制：季度求和与点估计一致；抽样矩阵每行抽 Q 块；iid 数据上自助标准误接近理论值
 (2) 统计量：斜率、Spearman、REL、戳内 Spearman、戳内（固定效应）斜率、戳间斜率与 numpy / scipy / pandas 直接计算一致
 (3) φ：独立伯努利（P 正确）时 φ ≈ 1；共同冲击时 φ 明显 > 1
 (4) PIT：频数和为 1；均匀 u 的 χ² 不显著；面板列一致性：被行权 ⇔ u > 1 − P(被行权 | ĝ)；
     尺度与位置分离：纯位置偏移只动 mean Φ⁻¹(u) 与单侧尾部、两尾之和与 sd 不变；纯尺度偏差两尾同向、sd 偏离 1；
     ĝ_ex 重算的 ĝ 与 ghat.csv 一致；报告不在尺度不显著时写"σ_P 偏高/偏低"；
     不截断的 Φ⁻¹(u) 统计量与直接计算一致，u = 0/1 计为无穷、不进均值；loc_of 只在 mean Φ⁻¹(u) 显著时判位置偏移，
     单侧尾部判"不确定"；σ 口径的 PIT 比较是对称量本身的配对差（不再是"与目标的距离"），判定与 CI 一致；
     报告里没有写死的每戳候选倍数，剩余位移来源写作未检验的假设
 (5) 序列回放：本脚本回放的 U-δ0.20、M-μ1[sel]、M-μ1[F1] 相位 0 与 trades.parquet 逐笔一致
 (6) 输出：δ、φ、合并组偏差与十分组均值由面板独立重算一致；δ ≥ 0、φ ≥ 1；σ 判定与 sigma_compare.csv 一致；
     运行清单 sha256 与文件一致；报告含 delta.json / phi.json 的数字；Markdown 表格列数一致
 (7) 蒙特卡洛护栏：尾部比例与百分位 CI 的一侧一致；边缘判定只在 2.5% 附近触发
 (8) 戳等权与分段：戳等权偏差、δ、信号实现由面板独立重算一致；剔除 2025–26 的信号实现与 §12 z 由面板 / trades.parquet
     独立重算一致；报告"主要来自 2025–26 段"的句子与数据一致
 (9) 按虚值程度（第 10 节）：分桶边界（左闭右开、浮点噪声、NaN）；逐桶充分统计量与戳等权；季度块自助按整季度进出
     （与 W 矩阵直接计算一致）、空桶抽样记 NaN、季度不足不报 CI；配对差；太薄 / 判定 / δ 比较规则；
     输出由面板独立重算一致，“全部”行与 summary.csv、pos_ghat 与 delta_table.csv、fav_mu1 与 signal_quality.csv 一致；
     δ 未被改动；选中合约表与面板一致；报告含第 10 节与关键数字
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata, spearmanr

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "cc14" / "backtest"))
import calibration as cal  # noqa: E402
import panel as pnl  # noqa: E402
import strategies as stg  # noqa: E402

OUT = cal.OUT


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _panel():
    if not hasattr(_panel, "p"):
        _panel.p = pd.read_parquet(pnl.PANEL)
    return _panel.p


# ================================================================== (1) 自助
class TestBoot(unittest.TestCase):
    def test_sums_and_weights(self):
        rng = np.random.default_rng(1)
        q = rng.integers(0, 12, 500) + 8000
        v = rng.normal(size=500)
        b = cal.Boot(q, ("t", 1), n_boot=300)
        pt, bs = b.sums(q, v)
        self.assertAlmostEqual(pt, v.sum(), places=9)
        self.assertEqual(bs.shape, (300,))
        np.testing.assert_allclose(b.W.sum(1), b.Q)

    def test_se_iid(self):
        rng = np.random.default_rng(2)
        Q = 200
        q = np.arange(Q)
        v = rng.normal(size=Q)
        b = cal.Boot(q, ("t", 2), n_boot=4000)
        _, bs = b.sums(q, v)
        se = np.std(bs / Q)
        self.assertAlmostEqual(se / (v.std() / np.sqrt(Q)), 1.0, delta=0.1)


# ================================================================== (2) 统计量
class TestStats(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(3)
        n = 3000
        self.x = rng.normal(size=n) * 0.01
        self.y = 0.8 * self.x + rng.normal(size=n) * 0.01
        self.q = rng.integers(0, 20, n)

    def test_cand_stats(self):
        x, y = self.x, self.y
        a = cal.cand_arrays(x, y, np.full(len(x), 0.3), (y > 0).astype(float))
        d = {k: float(v.sum()) for k, v in a.items()}
        st = cal.cand_stats(d)
        self.assertAlmostEqual(st["slope"], np.polyfit(x, y, 1)[0], places=9)
        self.assertAlmostEqual(st["spearman"], spearmanr(x, y).statistic, places=9)
        self.assertAlmostEqual(st["bias"], (x - y).mean(), places=12)
        bins = pd.qcut(rankdata(x, method="ordinal"), 10, labels=False)
        df = pd.DataFrame({"b": bins, "x": x, "y": y})
        g = df.groupby("b").agg(n=("x", "size"), mx=("x", "mean"), my=("y", "mean"))
        rel = float((g.n * (g.mx - g.my) ** 2).sum() / len(x))
        self.assertAlmostEqual(st["rel"], rel, places=12)

    def test_equal_bins(self):
        b = cal.equal_bins(np.random.default_rng(4).normal(size=1003), 10)
        c = np.bincount(b)
        self.assertEqual(len(c), 10)
        self.assertLessEqual(c.max() - c.min(), 1)

    def test_within_between(self):
        rng = np.random.default_rng(5)
        rows = []
        for s in range(300):
            k = rng.integers(2, 9)
            base = rng.normal() * 0.02
            x = rng.normal(size=k) * 0.01 + base
            y = 0.5 * (x - x.mean()) - 0.3 * base + rng.normal(size=k) * 0.005
            for i in range(k):
                rows.append({"stamp_id": f"s{s}", "q": s % 17, "x": x[i], "y": y[i]})
        df = pd.DataFrame(rows)
        ws = cal.within_stamp(df, "x", "y")
        g = df.groupby("stamp_id")
        xd, yd = df.x - g.x.transform("mean"), df.y - g.y.transform("mean")
        fe = float((xd * yd).sum() / (xd * xd).sum())
        sm = g[["x", "y"]].mean()
        between = np.polyfit(sm.x.values, sm.y.values, 1)[0]
        b = cal.Boot(df.q.values, ("t", 5), n_boot=200)
        pt, _, _, _ = cal.within_stats(ws, b)
        self.assertAlmostEqual(pt["within_slope"], fe, places=9)
        self.assertAlmostEqual(pt["between_slope"], between, places=9)
        # 戳内 Spearman（≥ 5 个候选）
        exp = [spearmanr(gg.x, gg.y).statistic for _, gg in g if len(gg) >= cal.MIN_WITHIN]
        self.assertAlmostEqual(pt["within_spearman"], float(np.mean(exp)), places=9)
        # 最高者 − 平均
        tm = [gg.y.values[np.argmax(gg.x.values)] - gg.y.mean() for _, gg in g]
        self.assertAlmostEqual(pt["top_minus_mean"], float(np.mean(tm)), places=12)


# ================================================================== (3) φ
class TestPhi(unittest.TestCase):
    def _trades(self, shock: float, seed: int) -> pd.DataFrame:
        rng = np.random.default_rng(seed)
        rows = []
        for off in range(3):
            for q in range(60):
                z = rng.normal() * shock
                for i in range(25):
                    p = 0.3
                    pr = 1 / (1 + np.exp(-(np.log(p / (1 - p)) + z))) if shock else p
                    rows.append({"offset": off, "q": 8000 + q, "assigned": float(rng.random() < pr), "p": p})
        return pd.DataFrame(rows)

    def test_independent(self):
        t = self._trades(0.0, 6)
        b = cal.Boot(t.q.values, ("t", 6), n_boot=200)
        r = cal.phi_one(t, "p", b, range(3))
        self.assertGreater(r["phi_raw"], 0.6)
        self.assertLess(r["phi_raw"], 1.5)

    def test_clustered(self):
        t = self._trades(1.0, 7)
        b = cal.Boot(t.q.values, ("t", 7), n_boot=200)
        r = cal.phi_one(t, "p", b, range(3))
        self.assertGreater(r["phi_raw"], 2.0)


# ================================================================== (4) PIT
class TestPIT(unittest.TestCase):
    def test_uniform(self):
        u = np.random.default_rng(8).random(5000)
        a = cal.pit_arrays(u)
        st = cal.pit_stats({k: float(v.sum()) for k, v in a.items()})
        self.assertAlmostEqual(sum(st[f"freq_{j:02d}"] for j in range(1, 11)), 1.0, places=12)
        self.assertLess(st["chi2"], 30)
        self.assertAlmostEqual(st["p_gt90"], float((u > 0.9).mean()), places=12)

    def _st(self, u):
        a = cal.pit_arrays(u)
        return cal.pit_stats({k: float(v.sum()) for k, v in a.items()})

    def test_scale_vs_location(self):
        from scipy.stats import norm
        z = np.random.default_rng(9).standard_normal(200000)
        st0 = self._st(norm.cdf(z))
        self.assertAlmostEqual(st0["p_tail2"], 0.20, delta=0.005)
        self.assertAlmostEqual(st0["mean_z"], 0.0, delta=0.01)
        self.assertAlmostEqual(st0["sd_z"], 1.0, delta=0.01)
        # 位置偏移（实现比模型低 0.15 sd）：上尾变薄、下尾变厚，两尾之和与 sd 几乎不变
        sl = self._st(norm.cdf(z - 0.15))
        self.assertLess(sl["p_gt90"], 0.085)
        self.assertGreater(sl["p_lt10"], 0.115)
        self.assertAlmostEqual(sl["p_tail2"], 0.20, delta=0.01)
        self.assertAlmostEqual(sl["sd_z"], 1.0, delta=0.01)
        self.assertAlmostEqual(sl["mean_z"], -0.15, delta=0.01)
        # 模型偏宽（σ_P 偏高，实现分布只有模型的 0.8 倍宽）：两尾同时变薄，sd < 1，位置不变
        sw = self._st(norm.cdf(0.8 * z))
        self.assertLess(sw["p_gt90"], 0.085)
        self.assertLess(sw["p_lt10"], 0.085)
        self.assertLess(sw["p_tail2"], 0.17)
        self.assertAlmostEqual(sw["sd_z"], 0.8, delta=0.01)
        self.assertAlmostEqual(sw["mean_z"], 0.0, delta=0.01)

    def test_alloc_shift_sign(self):
        dd = pd.DataFrame({"T": [0.1, 0.1], "sigma_sel": [0.4, 0.4], "cross": [False, True], "n_events": [0, 1],
                           "event_c": [0.03, 0.03], "event_var": [0.004, 0.004], "ghat_ex": [0.10, 0.10],
                           "ghat": [0.25, 0.25]})
        zp = cal.alloc_shift(dd, "sel")
        # 不跨：应有增长 0.10·T < ĝ·T ⇒ 实现相对模型偏低
        self.assertAlmostEqual(zp[0], (0.10 - 0.25) * 0.1 / (0.4 * np.sqrt(0.1)), places=12)
        self.assertAlmostEqual(zp[1], ((0.10 - 0.25) * 0.1 + 0.03) / np.sqrt(0.16 * 0.1 + 0.004), places=12)

    def test_ghat_split_matches_panel(self):
        g = cal.ghat_event_split()
        ok = g.ghat.notna()
        self.assertTrue(np.allclose(g.ghat[ok], g.ghat_recomputed[ok], atol=1e-12))
        self.assertTrue((g.n_excluded_days >= 0).all())
        self.assertTrue(((g.n_events == 0) | (g.n_excluded_days >= g.n_events)).all())

    def test_report_scale_language(self):
        md = (cal.OUT / "CALIBRATION.md").read_text(encoding="utf-8")
        pit = pd.read_csv(cal.OUT / "pit_sel.csv")
        r = pit[(pit.sequence == "offset0") & (pit.level == "group") & (pit.subset == "nocross")]
        thick = ((r.p_tail2_lo > 0.20) & (r.sd_z_lo > 1)).any()
        thin = ((r.p_tail2_hi < 0.20) & (r.sd_z_hi < 1)).any()
        if not (thick or thin):
            self.assertIn("不能说 σ_P 偏高或偏低", md)
        for w in ("σ_P 偏高）", "σ_P 偏低）"):
            self.assertNotIn("上尾偏" + ("厚（" if "高" in w else "薄（") + w, md)
        cmp_ = pd.read_csv(cal.OUT / "sigma_compare.csv")
        self.assertFalse(cmp_.metric.str.endswith("_dev").any())
        for m, _ in cal.PIT_SCALE_METRICS:
            self.assertTrue((cmp_.metric == f"pit_{m}").any(), m)

    def test_noclip_stats(self):
        from scipy.stats import norm
        rng = np.random.default_rng(11)
        u = np.concatenate([rng.random(3000), [1e-6, 2e-5, 0.9999995, 0.0]])
        a = cal.pit_arrays(u)
        st = cal.pit_stats({k: float(v.sum()) for k, v in a.items()})
        fin = (u > 0) & (u < 1)
        z = norm.ppf(u[fin])
        self.assertEqual(st["n_z_infinite"], 1)
        self.assertEqual(st["n_clipped"], int(((u < cal.Z_CLIP) | (u > 1 - cal.Z_CLIP)).sum()))
        self.assertAlmostEqual(st["mean_z_noclip"], z.mean(), places=10)
        self.assertAlmostEqual(st["sd_z_noclip"], z.std(ddof=1), places=10)
        zc = norm.ppf(np.clip(u, cal.Z_CLIP, 1 - cal.Z_CLIP))
        self.assertAlmostEqual(st["sd_z"], zc.std(ddof=1), places=10)
        self.assertGreater(st["sd_z_noclip"], st["sd_z"])

    @staticmethod
    def _row(mz, up, lo, t2=(0.17, 0.23), sd=(0.9, 1.1)):
        """合成 PIT 行：给定 mean_z、上尾、下尾、两尾之和、sd 的 CI（mc 一律 False）。"""
        r = {}
        for k, (a, b) in {"mean_z": mz, "p_gt90": up, "p_lt10": lo, "p_tail2": t2, "sd_z": sd,
                          "mean_z_noclip": mz, "sd_z_noclip": sd}.items():
            r[f"{k}_lo"], r[f"{k}_hi"], r[f"{k}_mc"] = a, b, False
        return pd.Series(r)

    def test_loc_of_rules(self):
        ok_t = (0.07, 0.13)
        # mean 不显著、只有上尾显著偏薄 ⇒ 不确定（单侧尾部），不是"下移"
        self.assertEqual(cal.loc_of(self._row((-0.2, 0.05), (0.03, 0.08), ok_t)), "单尾")
        # mean 显著 < 0 ⇒ 下移（不论尾部）
        self.assertEqual(cal.loc_of(self._row((-0.3, -0.02), (0.03, 0.08), ok_t)), "下移")
        self.assertEqual(cal.loc_of(self._row((0.02, 0.3), ok_t, ok_t)), "上移")
        # 两尾同向显著是尺度，不是位置
        self.assertEqual(cal.loc_of(self._row((-0.1, 0.1), (0.03, 0.08), (0.03, 0.08))), "无")
        # 两尾反向显著但 mean 不显著 ⇒ 不确定（两尾反向）
        self.assertEqual(cal.loc_of(self._row((-0.2, 0.05), (0.03, 0.08), (0.12, 0.2))), "反向")
        self.assertEqual(cal.loc_of(self._row((-0.2, 0.05), ok_t, ok_t)), "无")

    def test_report_location_language(self):
        """报告只在 mean Φ⁻¹(u) 显著时写"位置上移/下移"；单侧尾部的格写"不确定"；剩余位移来源写作未检验。"""
        md = (cal.OUT / "CALIBRATION.md").read_text(encoding="utf-8")
        head = md.split("## 1. 样本与推断")[0]
        for s in cal.SIGMAS:
            pit = pd.read_csv(cal.OUT / f"pit_{s}.csv")
            r = pit[(pit.sequence == "offset0") & (pit.level == "group") & pit.who.isin(["pooled", "holding"])
                    & pit.subset.isin(["nocross", "cross"])]
            for x in r.itertuples():
                lab = f"{cal.SIGMA_SHORT[s]}·{cal.GROUP_SHORT[x.who]}·{cal.SUBSET_LABEL[x.subset]}"
                sig = x.mean_z_lo > 0 or x.mean_z_hi < 0
                got = cal.loc_of(pd.Series(x._asdict()))
                self.assertEqual(got in ("上移", "下移"), bool(sig and not x.mean_z_mc), lab)
                if got == "单尾":
                    self.assertIn(f"{lab}（单侧尾部）", head)
                if not sig:
                    self.assertNotIn(f"{lab}（上移）", head)
                    self.assertNotIn(f"{lab}（下移）", head)
        self.assertIn("没有检验", head)
        self.assertNotIn("其余来源是", md)
        self.assertNotIn("约为此前的两倍", md)
        dens = pd.read_csv(cal.OUT / "stamp_density.csv")
        self.assertIn(cal.density_note(dens, "pooled"), md)
        self.assertIn("截断与不截断", md)

    def test_pit_sigma_pair(self):
        """σ 口径的 PIT 比较：差 = 两个 pit_<σ>.csv 的值之差；判定与 CI 一侧一致。"""
        cmp_ = pd.read_csv(cal.OUT / "sigma_compare.csv")
        ps, pf = (pd.read_csv(cal.OUT / f"pit_{s}.csv") for s in ("sel", "F1"))
        n = 0
        for x in cmp_[cmp_.metric.str.startswith("pit_")].itertuples():
            m = x.metric[4:]
            key = lambda d: d[(d.sequence == "offset0") & (d.level == "group") & (d.who == x.group) & (d.subset == x.subset)]
            a, b = float(key(ps)[m].iloc[0]), float(key(pf)[m].iloc[0])
            self.assertAlmostEqual(x.sel, a, places=12)
            self.assertAlmostEqual(x.F1, b, places=12)
            self.assertAlmostEqual(x.diff_sel_minus_F1, a - b, places=12)
            exp = cal.scale_verdict(x.diff_sel_minus_F1_lo, x.diff_sel_minus_F1_hi, bool(x.diff_sel_minus_F1_mc))
            self.assertEqual(x.verdict, exp)
            n += 1
        self.assertEqual(n, len(cal.GROUPS) * len(cal.SUBSETS) * len(cal.PIT_SCALE_METRICS))
        md = (cal.OUT / "CALIBRATION.md").read_text(encoding="utf-8")
        r = cmp_[(cmp_.group == "pooled") & (cmp_.subset == "all") & (cmp_.metric == "pit_p_tail2")].iloc[0]
        self.assertIn(f"两尾之和差 {r.diff_sel_minus_F1 * 100:+.1f}%", md)
        self.assertIn(r.verdict, md)

    def test_panel_u_vs_assign(self):
        p = _panel()
        p = p[~p.span_split.astype(bool) & p.S_e.notna()]
        for s in cal.SIGMAS:
            thr = 1 - p[f"p_assign_ghat_{s}"].values
            u = p[f"u_ghat_{s}"].values
            asg = (p.S_e.values > p.strike.values)
            clear = np.abs(u - thr) > 1e-9
            agree = ((u > thr) == asg)[clear]
            self.assertGreater(clear.mean(), 0.99)
            self.assertTrue(agree.all(), f"{s}: {int((~agree).sum())} 行不一致")


# ================================================================== (5) 序列
class TestReplay(unittest.TestCase):
    def test_matches_trades(self):
        tr = pd.read_parquet(pnl.OUT_DATA / "trades.parquet")
        stamps = pd.read_parquet(pnl.STAMPS)
        sts = [cal.PIT_STRATEGY] + [cal.PHI_STRATEGY[s] for s in cal.SIGMAS]
        seq = cal.sequences(_panel(), stamps, sts, offsets=[0])
        for st in sts:
            a = seq[seq.strategy == st["name"]][["ticker", "t", "expiry", "strike"]]
            b = tr[(tr.strategy == st["name"]) & (tr.offset == 0) & tr.ticker.isin(cal.GROUPS["pooled"])][
                ["ticker", "t", "expiry", "strike"]]
            key = lambda d: sorted(zip(d.ticker, pd.to_datetime(d.t), pd.to_datetime(d.expiry), d.strike.round(6)))
            self.assertEqual(key(a), key(b), st["name"])


# ================================================================== (6) 输出
class TestOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.delta = json.loads((OUT / "delta.json").read_text(encoding="utf-8"))
        cls.phi = json.loads((OUT / "phi.json").read_text(encoding="utf-8"))
        cls.summary = pd.read_csv(OUT / "summary.csv")
        cls.md = (OUT / "CALIBRATION.md").read_text(encoding="utf-8")
        p = _panel()
        cls.d = p[p.ticker.isin(cal.GROUPS["pooled"]) & ~p.span_split.astype(bool) & p.x_pct.notna()]

    def test_delta_independent(self):
        for s in cal.SIGMAS:
            x = self.d[f"ex_pct_ghat_{s}"]
            m = x > 0
            raw = float((x[m] - self.d.x_pct[m]).mean())
            rec = self.delta["by_sigma"][s]
            self.assertAlmostEqual(rec["delta_raw"], raw, places=12)
            self.assertAlmostEqual(rec["delta"], max(0.0, raw), places=12)
            self.assertEqual(rec["n_cand"], int(m.sum()))
            self.assertEqual(rec["n_eff"], int((self.d.ticker[m] + self.d.expiry[m].astype(str)).nunique()))
            self.assertGreaterEqual(rec["delta"], 0.0)

    def test_phi_independent(self):
        tr = pd.read_parquet(pnl.OUT_DATA / "trades.parquet")
        p = _panel()
        for s in cal.SIGMAS:
            t = tr[(tr.strategy == f"M-μ1[{s}]") & tr.ticker.isin(cal.GROUPS[cal.PHI_PRIMARY]) & ~tr.excluded.astype(bool)]
            t = t.merge(p[["ticker", "t", "expiry", "strike", f"p_assign_mu1_{s}"]], on=["ticker", "t", "expiry", "strike"],
                        how="left", validate="many_to_one")
            self.assertFalse(t[f"p_assign_mu1_{s}"].isna().any())
            t["qq"] = pd.to_datetime(t.t).dt.to_period("Q").astype(str)
            vals = []
            for off, g in t.groupby("offset"):
                P = g[f"p_assign_mu1_{s}"]
                agg = pd.DataFrame({"A": g.assigned.astype(float), "E": P, "V": P * (1 - P), "qq": g.qq}).groupby("qq").sum()
                agg = agg[agg.V > 0]
                vals.append(float((agg.A - agg.E).var(ddof=1) / agg.V.mean()))
            rec = self.phi["by_sigma"][s]
            self.assertAlmostEqual(rec["phi_raw"], float(np.mean(vals)), places=9)
            self.assertGreaterEqual(rec["phi"], 1.0)
            self.assertAlmostEqual(rec["phi"], max(1.0, rec["phi_raw"]), places=12)

    def test_bias_and_deciles_independent(self):
        for s in cal.SIGMAS:
            for mu in cal.MUS:
                x = self.d[f"ex_pct_{mu}_{s}"].values
                y = self.d.x_pct.values
                r = self.summary[(self.summary.sigma == s) & (self.summary.mu == mu) & (self.summary.level == "group")
                                 & (self.summary.who == "pooled") & (self.summary.period == "all")
                                 & (self.summary.subset == "all")].iloc[0]
                self.assertAlmostEqual(r.bias, float((x - y).mean()), places=12)
                self.assertEqual(int(r.n_cand), len(x))
                dec = pd.read_csv(OUT / f"decile_{s}.csv")
                dd = dec[(dec.mu == mu) & (dec.group == "pooled")].sort_values("bin")
                # 等频十组：按秩（并列按出现次序）第 r 个（0 起）→ floor(10 r / n)
                b = ((rankdata(x, method="ordinal").astype(int) - 1) * 10) // len(x)
                g = pd.DataFrame({"b": b, "y": y}).groupby("b").y.mean().values
                np.testing.assert_allclose(dd.mean_real.values, g, rtol=0, atol=1e-12)

    def test_sigma_choice_consistent(self):
        cmp_ = pd.read_csv(OUT / "sigma_compare.csv")
        r = cmp_[(cmp_.group == "pooled") & (cmp_.period == "all") & (cmp_.mu == "ghat") & (cmp_.subset == "all")
                 & (cmp_.metric == "rel")].iloc[0]
        choice = self.delta["better_calibrated_sigma"]["choice"]
        exp = r.verdict if r.verdict in (cal.SIGMA_SHORT["sel"], "F1") else cal.SIGMA_SHORT["sel"]
        # 边缘判定与尾部比例一致
        for _, x in cmp_.iterrows():
            self.assertEqual(x.verdict == cal.MARGINAL, bool(x.diff_sel_minus_F1_mc), (x.group, x.period, x.metric))
        self.assertEqual(choice, exp)
        ck = self.delta["better_calibrated_sigma"]["choice_key"]
        self.assertEqual(self.delta["delta_for_decisions"]["delta"], self.delta["by_sigma"][ck]["delta"])
        self.assertEqual(self.phi["phi_for_decisions"]["phi"], self.phi["by_sigma"][ck]["phi"])

    def test_manifest(self):
        m = json.loads((OUT / "run_manifest_calibration.json").read_text(encoding="utf-8"))
        for k, v in m["outputs"].items():
            self.assertEqual(sha256(ROOT / k), v, k)
        for k, v in m["inputs_sha256"].items():
            self.assertEqual(sha256(ROOT / k), v, k)

    def test_report_numbers(self):
        for s in cal.SIGMAS:
            dv = self.delta["by_sigma"][s]["delta"]
            self.assertIn(f"δ = {dv * 100:.2f}%", self.md)
            pv = self.phi["by_sigma"][s]["phi"]
            self.assertIn(f"φ = {pv:.2f}", self.md)
        self.assertIn("事后诊断，不可实现", self.md)
        self.assertIn("决策用 **" + self.delta["better_calibrated_sigma"]["choice"] + "**", self.md)

    def test_markdown_tables(self):
        lines = self.md.splitlines()
        i = 0
        while i < len(lines):
            if lines[i].startswith("|"):
                n = lines[i].count("|")
                j = i
                while j < len(lines) and lines[j].startswith("|"):
                    self.assertEqual(lines[j].count("|"), n, f"第 {j + 1} 行列数不一致：{lines[j][:80]}")
                    j += 1
                i = j
            else:
                i += 1


# ================================================================== (7) 蒙特卡洛护栏
class TestMCGuard(unittest.TestCase):
    def test_tail_matches_ci_side(self):
        rng = np.random.default_rng(11)
        for mu in (-0.5, -0.2, 0.0, 1.5, 1.96, 2.1, 3.0):
            x = rng.normal(mu, 1.0, 10000)
            lo, hi = stg.ci(x)
            t, n = cal.tail_frac(x, 0.0)
            excl = lo > 0 or hi < 0
            # 百分位 CI 不含 0 ⇔ 尾部比例 < 2.5%（除正好落在分位点上的离散情形）
            if abs(t - 0.025) > 2 / n:
                self.assertEqual(excl, t < 0.025, mu)

    def test_marginal_band(self):
        n = 10000
        se = np.sqrt(0.025 * 0.975 / n)
        self.assertTrue(cal.mc_marginal(0.025, n))
        self.assertTrue(cal.mc_marginal(0.025 + 1.9 * se, n))
        self.assertFalse(cal.mc_marginal(0.025 + 2.1 * se, n))
        self.assertFalse(cal.mc_marginal(0.001, n))
        self.assertFalse(cal.mc_marginal(0.3, n))
        self.assertFalse(cal.mc_marginal(np.nan, n))

    def test_summary_flags(self):
        s = pd.read_csv(OUT / "summary.csv")
        s = s[s.bias_tail.notna()]
        for _, r in s.iterrows():
            self.assertEqual(bool(r.bias_mc), cal.mc_marginal(r.bias_tail, cal.N_BOOT))


# ================================================================== (8) 戳等权与分段
class TestStampWeightAndPeriods(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p = _panel()
        d = p[p.ticker.isin(cal.GROUPS["pooled"]) & ~p.span_split.astype(bool) & p.x_pct.notna()].copy()
        d["stamp"] = d.ticker + "|" + pd.to_datetime(d.t).dt.strftime("%Y-%m-%d")
        cls.d = d
        cls.summary = pd.read_csv(OUT / "summary.csv")
        cls.sig = pd.read_csv(OUT / "signal_quality.csv")
        cls.delta = json.loads((OUT / "delta.json").read_text(encoding="utf-8"))
        cls.md = (OUT / "CALIBRATION.md").read_text(encoding="utf-8")

    @staticmethod
    def stamp_mean(df, v):
        return float(df.assign(v=v).groupby("stamp").v.mean().mean())

    def test_bias_sw(self):
        for s in cal.SIGMAS:
            for mu in cal.MUS:
                for g in ("pooled", "holding"):
                    dd = self.d[self.d.ticker.isin(cal.GROUPS[g])]
                    exp = self.stamp_mean(dd, dd[f"ex_pct_{mu}_{s}"] - dd.x_pct)
                    r = self.summary[(self.summary.sigma == s) & (self.summary.mu == mu) & (self.summary.level == "group")
                                     & (self.summary.who == g) & (self.summary.period == "all")
                                     & (self.summary.subset == "all")].iloc[0]
                    self.assertAlmostEqual(r.bias_sw, exp, places=12)

    def test_delta_sw(self):
        for s in cal.SIGMAS:
            x = self.d[f"ex_pct_ghat_{s}"]
            dd = self.d[x > 0]
            exp = self.stamp_mean(dd, dd[f"ex_pct_ghat_{s}"] - dd.x_pct)
            self.assertAlmostEqual(self.delta["by_sigma"][s]["delta_raw_sw"], exp, places=12)

    def test_signal_by_period(self):
        t = pd.to_datetime(self.d.t)
        for per, m in (("all", np.ones(len(t), bool)), ("ex2526", (t <= "2024-12-31").values),
                       ("P3", (t >= "2025-01-01").values)):
            for g in ("pooled", "holding"):
                dd = self.d[m & self.d.ticker.isin(cal.GROUPS[g]).values]
                dd = dd[dd.ex_pct_mu1_sel > 0]
                r = self.sig[(self.sig.sigma == "sel") & (self.sig.mu == "mu1") & (self.sig.group == g)
                             & (self.sig.period == per) & (self.sig.signal == "pos")].iloc[0]
                self.assertEqual(int(r.n_cand), len(dd))
                self.assertAlmostEqual(r.mean_real, float(dd.x_pct.mean()), places=12)
                self.assertAlmostEqual(r.mean_real_sw, self.stamp_mean(dd, dd.x_pct), places=12)
                self.assertAlmostEqual(r.drift_part, float((dd.ex_pct_mu1_sel - dd.ex_pct_ghat_sel).mean()), places=12)

    def test_phi_z_by_period(self):
        tr = pd.read_parquet(pnl.OUT_DATA / "trades.parquet")
        p = _panel()
        pz = pd.read_csv(OUT / "phi_z_period.csv")
        ph = pd.read_csv(OUT / "phi_detail.csv")
        for s in cal.SIGMAS:
            st = f"M-μ1[{s}]"
            t = tr[(tr.strategy == st) & tr.ticker.isin(cal.GROUPS[cal.PHI_PRIMARY]) & ~tr.excluded.astype(bool)]
            t = t.merge(p[["ticker", "t", "expiry", "strike", f"p_assign_mu1_{s}"]], on=["ticker", "t", "expiry", "strike"],
                        how="left", validate="many_to_one")
            phi = float(ph[(ph.sigma == s) & (ph.strategy == st) & (ph.p_basis == "mu1") & (ph.group == cal.PHI_PRIMARY)].phi.iloc[0])
            for per in ("all", "ex2526", "P3"):
                a, b = stg.PERIOD_RANGE[per]
                tt = t[(pd.to_datetime(t.t) >= a) & (pd.to_datetime(t.t) <= b)]
                P = tt[f"p_assign_mu1_{s}"]
                agg = pd.DataFrame({"A": tt.assigned.astype(float), "E": P, "V": P * (1 - P), "o": tt.offset}).groupby("o").sum()
                A, E, V = agg.A.mean(), agg.E.mean(), agg.V.mean()
                r = pz[(pz.sigma == s) & (pz.strategy == st) & (pz.p_basis == "mu1") & (pz.group == cal.PHI_PRIMARY)
                       & (pz.period == per)].iloc[0]
                self.assertAlmostEqual(r.A_per_offset, A, places=9)
                self.assertAlmostEqual(r.sumP_per_offset, E, places=9)
                self.assertAlmostEqual(r.z_phi, (A - E) / np.sqrt(phi * V), places=9)
            full = ph[(ph.sigma == s) & (ph.strategy == st) & (ph.p_basis == "mu1") & (ph.group == cal.PHI_PRIMARY)].iloc[0]
            r = pz[(pz.sigma == s) & (pz.strategy == st) & (pz.p_basis == "mu1") & (pz.group == cal.PHI_PRIMARY)
                   & (pz.period == "all")].iloc[0]
            self.assertAlmostEqual(r.z_phi, full.z_phi, places=9)

    def test_period_sentences(self):
        """要点中"主要来自 2025–26 段"的出现与 delta.json 的 period_dependence 标记一致，且剔除后的数字写进了要点。"""
        head = self.md.split("## 1. 样本与推断")[0]
        flags = self.delta["period_dependence"]
        self.assertEqual(any(flags.values()), "主要来自 2025–26 段" in head)
        r = self.sig[(self.sig.sigma == "sel") & (self.sig.mu == "mu1") & (self.sig.group == "holding")
                     & (self.sig.period == "ex2526") & (self.sig.signal == "pos")].iloc[0]
        self.assertIn(f"实现 {r.mean_real * 100:+.2f}%", head)
        pz = pd.read_csv(OUT / "phi_z_period.csv")
        z = pz[(pz.sigma == "sel") & (pz.strategy == "M-μ1[sel]") & (pz.p_basis == "mu1") & (pz.group == cal.PHI_PRIMARY)
               & (pz.period == "ex2526")].iloc[0]
        self.assertIn(f"z = {z.z_phi:+.2f}", head)


# ================================================================== (9) 按虚值程度（第 10 节）
def _synthetic(n_q=12, per_q=40, seed=5):
    """合成候选：n_q 个季度，每季度若干戳，每戳若干候选；moneyness 均匀铺满五桶。"""
    rng = np.random.default_rng(seed)
    rows = []
    for qi in range(n_q):
        for k in range(per_q):
            st = f"S{qi}_{k // 4}"
            rows.append({"q": 8000 + qi, "stamp_id": st, "moneyness": rng.uniform(0, 0.35), "x": rng.normal(),
                         "y": rng.normal(), "ne_id": f"N{qi}_{k % 7}", "assigned": float(rng.random() < 0.3)})
    return pd.DataFrame(rows)


class TestMoneynessBuckets(unittest.TestCase):
    def test_bucket_index_edges(self):
        x = [0.0, 0.0499999, 0.05, 1.05 - 1, 1.10 - 1, 1.15 - 1, 0.2499999, 0.25, 0.3478, np.inf, np.nan, -0.01]
        exp = [0, 0, 1, 1, 2, 3, 3, 4, 4, 4, -1, -1]
        self.assertEqual(list(cal.bucket_index(x, cal.MNY_EDGES)), exp)
        # 1.15 − 1 在浮点下是 0.1499…9，四舍五入后应落在 [15%, 25%)
        self.assertLess(1.15 - 1, 0.15)
        d = [0.0, 0.049, 0.05, 0.1, 0.1999, 0.2, 0.35, 0.3499, 1.0]
        self.assertEqual(list(cal.bucket_index(d, cal.DLT_EDGES)), [0, 0, 1, 2, 2, 3, 4, 3, 4])
        self.assertEqual(list(cal.bucket_index([0.999, 1.0, 1.2, 5.0], cal.IVR_EDGES)), [0, 1, 2, 2])

    def test_panel_moneyness_buckets(self):
        """面板的 moneyness 列 = K/S − 1，且全部候选都落在某个桶里（K ≥ S）。"""
        d = cal.realised_rows(_panel())
        np.testing.assert_allclose(d.moneyness, d.strike / d.S - 1, atol=1e-12)
        idx = cal.bucket_index(d.moneyness, cal.MNY_EDGES)
        self.assertTrue((idx >= 0).all())
        self.assertEqual(int((idx == 4).sum()), int((np.round(d.moneyness, 10) >= 0.25).sum()))

    def test_bucket_arrays(self):
        df = _synthetic()
        idx = cal.bucket_index(df.moneyness, cal.MNY_EDGES)
        k = len(cal.MNY_LABELS)
        a = cal.bucket_arrays(df, idx, k, {"x": df.x.values, "y": df.y.values}, ("x", "y"))
        for j in range(k):
            m = idx == j
            self.assertEqual(a[f"n|{j}"].sum(), m.sum())
            self.assertAlmostEqual(a[f"x|{j}"].sum(), df.x[m].sum(), places=10)
            # 戳等权：每个在该桶有候选的戳合计权重 1
            self.assertAlmostEqual(a[f"wn|{j}"].sum(), df.stamp_id[m].nunique(), places=10)
            sw = pd.Series(a[f"wn|{j}"][m]).groupby(df.stamp_id[m].values).sum()
            np.testing.assert_allclose(sw.values, 1.0)
        np.testing.assert_allclose(sum(a[f"n|{j}"] for j in range(k)), a[f"n|{k}"])
        self.assertAlmostEqual(a[f"wn|{k}"].sum(), df.stamp_id.nunique(), places=10)

    def test_bootstrap_whole_quarters(self):
        """自助：每次抽样的桶均值 = Σ_q W[b,q]·(该季度该桶的和) / Σ_q W[b,q]·(该季度该桶的个数)，即整季度（整批戳）进出。"""
        df = _synthetic()
        idx = cal.bucket_index(df.moneyness, cal.MNY_EDGES)
        k = len(cal.MNY_LABELS)
        vals = {"x": df.x.values, "y": df.y.values, "p": np.zeros(len(df)), "a": df.assigned.values}
        boot = cal.Boot(df.q.values, ("test", "mny"), n_boot=500)
        pt, bs = boot.many(df.q.values, cal.bucket_arrays(df, idx, k, vals, ("x", "y")))
        P, B = cal.bucket_metrics(cal._f64(pt), 3), cal.bucket_metrics(bs, 3)
        m = idx == 3
        self.assertAlmostEqual(float(P["bias"]), float((df.x[m] - df.y[m]).mean()), places=12)
        qs = boot.quarters
        g = df[m].groupby("q")
        sx = g.apply(lambda z: (z.x - z.y).sum()).reindex(qs, fill_value=0.0).values
        sn = g.size().reindex(qs, fill_value=0).values.astype(float)
        exp = (boot.W @ sx) / (boot.W @ sn)
        np.testing.assert_allclose(B["bias"], exp, rtol=1e-10)
        # 戳等权版本：权重 1/戳内桶内个数，同样整季度进出
        w = 1.0 / df[m].groupby("stamp_id").stamp_id.transform("size").values
        gw = pd.DataFrame({"q": df.q[m].values, "w": w, "wd": w * (df.x[m] - df.y[m]).values}).groupby("q").sum() \
            .reindex(qs, fill_value=0.0)
        np.testing.assert_allclose(B["bias_sw"], (boot.W @ gw.wd.values) / (boot.W @ gw.w.values), rtol=1e-10)

    def test_empty_bucket_draws(self):
        """桶只出现在少数季度时，没抽到这些季度的抽样得 NaN，CI 只用有效抽样；季度 < BLOCKS_MIN 时不报 CI。"""
        df = _synthetic()
        df.loc[df.q >= 8003, "moneyness"] = 0.01          # [25%, ∞) 只留在前三个季度
        idx = cal.bucket_index(df.moneyness, cal.MNY_EDGES)
        vals = {"x": df.x.values, "y": df.y.values, "p": np.zeros(len(df)), "a": df.assigned.values}
        boot = cal.Boot(df.q.values, ("test", "empty"), n_boot=2000)
        _, bs = boot.many(df.q.values, cal.bucket_arrays(df, idx, 5, vals, ("x", "y")))
        b = cal.bucket_metrics(bs, 4)["bias"]
        miss = (boot.W[:, :3].sum(1) == 0)
        self.assertTrue(miss.any())
        self.assertTrue(np.isnan(b[miss]).all() and np.isfinite(b[~miss]).all())
        row = {}
        cal.add_ci(row, "bias", b, int(df[idx == 4].q.nunique()))
        self.assertTrue(np.isnan(row["bias_lo"]) and np.isnan(row["bias_hi"]))
        self.assertEqual(cal.bias_verdict(row), f"块数<{cal.BLOCKS_MIN}，不报 CI")

    def test_paired_diff(self):
        """两桶同季度、实现只差常数 c 时，配对差的所有自助抽样都等于 c（不配对时会有抽样噪声）。"""
        rng = np.random.default_rng(9)
        n = 600
        q = 8000 + rng.integers(0, 16, n)
        base = rng.normal(size=n)
        df = pd.DataFrame({"q": np.r_[q, q], "stamp_id": [f"s{i}" for i in range(2 * n)],
                           "x": np.r_[base, base + 0.3], "y": np.zeros(2 * n), "b": np.r_[np.zeros(n, int), np.ones(n, int)]})
        vals = {"x": df.x.values, "y": df.y.values, "p": np.zeros(2 * n), "a": np.zeros(2 * n)}
        boot = cal.Boot(df.q.values, ("test", "pair"), n_boot=300)
        _, bs = boot.many(df.q.values, cal.bucket_arrays(df, df.b.values, 2, vals, ("x", "y")))
        diff = cal.bucket_metrics(bs, 1)["bias"] - cal.bucket_metrics(bs, 0)["bias"]
        np.testing.assert_allclose(diff, 0.3, atol=1e-12)
        self.assertGreater(np.std(cal.bucket_metrics(bs, 1)["bias"]), 1e-3)

    def test_rules(self):
        base = {"n_eff_assigned": 50, "mean_bid_pct": 0.01}
        self.assertFalse(cal.thin_flag({**base, "bias_lo": -0.005, "bias_hi": 0.01}))
        self.assertTrue(cal.thin_flag({**base, "bias_lo": -0.01, "bias_hi": 0.01}))        # 半宽 = 权利金
        self.assertTrue(cal.thin_flag({**base, "bias_lo": np.nan, "bias_hi": np.nan}))
        self.assertTrue(cal.thin_flag({**base, "n_eff_assigned": cal.THIN_MIN_EFF_ASSIGNED - 1, "bias_lo": -0.001,
                                       "bias_hi": 0.001}))
        self.assertEqual(cal.bias_verdict({"bias_lo": 0.001, "bias_hi": 0.01, "bias_mc": False}), cal.DIR_HI)
        self.assertEqual(cal.bias_verdict({"bias_lo": -0.01, "bias_hi": -0.001, "bias_mc": False}), cal.DIR_LO)
        self.assertEqual(cal.bias_verdict({"bias_lo": -0.01, "bias_hi": 0.001, "bias_mc": False}), "无显著偏差")
        self.assertEqual(cal.bias_verdict({"bias_lo": 0.001, "bias_hi": 0.01, "bias_mc": True}), cal.MARGINAL)
        r = {"delta_decision": 0.0, "delta_vs_decision_mc": False}
        self.assertEqual(cal.delta_differs({**r, "delta_bucket_lo": 0.001, "delta_bucket_hi": 0.02}), "更大")
        self.assertEqual(cal.delta_differs({**r, "delta_bucket_lo": 0.0, "delta_bucket_hi": 0.02}), "无显著差别")
        self.assertEqual(cal.delta_differs({**r, "delta_decision": 0.01, "delta_bucket_lo": 0.0, "delta_bucket_hi": 0.005}), "更小")
        # ci_sign：边缘（MC）与不报 CI 都不算显著
        self.assertEqual(cal.ci_sign({"g_lo": 0.001, "g_hi": 0.01, "g_mc": False}, "g"), 1)
        self.assertEqual(cal.ci_sign({"g_lo": -0.01, "g_hi": -0.001, "g_mc": False}, "g"), -1)
        self.assertEqual(cal.ci_sign({"g_lo": -0.01, "g_hi": 0.01, "g_mc": False}, "g"), 0)
        self.assertEqual(cal.ci_sign({"g_lo": 0.0001, "g_hi": 0.01, "g_mc": True}, "g"), "mc")
        self.assertIsNone(cal.ci_sign({"g_lo": np.nan, "g_hi": np.nan}, "g"))


class TestMoneynessOutputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.M = pd.read_csv(OUT / "moneyness.csv")
        cls.F = pd.read_csv(OUT / "moneyness_favourable.csv")
        cls.PK = pd.read_csv(OUT / "moneyness_picks.csv")
        cls.delta = json.loads((OUT / "delta.json").read_text(encoding="utf-8"))
        cls.summary = pd.read_csv(OUT / "summary.csv")
        cls.md = (OUT / "CALIBRATION.md").read_text(encoding="utf-8")
        cls.d = cal.realised_rows(_panel())

    def _m(self, **kw):
        q = self.M
        for k, v in kw.items():
            q = q[q[k].astype(str) == str(v)]
        self.assertEqual(len(q), 1, kw)
        return q.iloc[0]

    def test_buckets_independent(self):
        """合并组全期：各 K/S 桶的个数、预测、实现、偏差、有效样本与被行权过的 (名字, 到期) 由面板独立重算一致。"""
        d = self.d
        for s in cal.SIGMAS:
            for mu in cal.MUS:
                for j, (a, b) in enumerate(zip(cal.MNY_EDGES[:-1], cal.MNY_EDGES[1:])):
                    mn = np.round(d.moneyness, 10)
                    m = (mn >= a) & (mn < b)
                    sub = d[m]
                    r = self._m(sigma=s, mu=mu, group="pooled", period="all", dim="moneyness", subset="all", bucket=j)
                    self.assertEqual(int(r.n_cand), len(sub))
                    self.assertAlmostEqual(r.mean_pred, sub[f"ex_pct_{mu}_{s}"].mean(), places=12)
                    self.assertAlmostEqual(r.mean_real, sub.x_pct.mean(), places=12)
                    self.assertAlmostEqual(r.bias, (sub[f"ex_pct_{mu}_{s}"] - sub.x_pct).mean(), places=12)
                    self.assertEqual(int(r.n_eff), sub.ne_id.nunique())
                    self.assertEqual(int(r.n_eff_assigned), sub[sub.assigned > 0].ne_id.nunique())
                    self.assertAlmostEqual(r.assign_rate, sub.assigned.mean(), places=12)

    def test_all_row_matches_summary(self):
        """“全部”行与第 2 节 summary.csv 的同格一致（点估计与 CI；同一批季度块抽样）。"""
        for s in cal.SIGMAS:
            for mu in cal.MUS:
                for per in cal.MNY_PERIODS:
                    r = self._m(sigma=s, mu=mu, group="pooled", period=per, dim="all", bucket="all")
                    x = self.summary[(self.summary.sigma == s) & (self.summary.mu == mu) & (self.summary.level == "group")
                                     & (self.summary.who == "pooled") & (self.summary.period == per)
                                     & (self.summary.subset == "all")].iloc[0]
                    self.assertAlmostEqual(r.bias, x.bias, places=12)
                    self.assertAlmostEqual(r.bias_lo, x.bias_lo, places=12)
                    self.assertAlmostEqual(r.bias_hi, x.bias_hi, places=12)
                    self.assertAlmostEqual(r.bias_sw, x.bias_sw, places=12)

    def test_ivr_diff_is_difference(self):
        q = self.M[(self.M.dim == "ivr") & (self.M.bucket.astype(str) == "diff")]
        self.assertGreater(len(q), 0)
        top, low = str(len(cal.IVR_LABELS) - 1), "0"
        for r in q.itertuples():
            k = dict(sigma=r.sigma, mu=r.mu, group=r.group, period=r.period, dim="ivr", subset=r.subset)
            a, b = self._m(**k, bucket=top), self._m(**k, bucket=low)
            self.assertAlmostEqual(r.bias, a.bias - b.bias, places=12)
            self.assertEqual(int(r.n_cand), int(a.n_cand + b.n_cand))
        # ivr 桶只含 K/S − 1 ≥ 15% 的候选；跨财报 + 不跨财报 = 全部
        r_all = self._m(sigma="sel", mu="ghat", group="pooled", period="all", dim="ivr", subset="all", bucket=0)
        r_c = self._m(sigma="sel", mu="ghat", group="pooled", period="all", dim="ivr", subset="cross", bucket=0)
        r_n = self._m(sigma="sel", mu="ghat", group="pooled", period="all", dim="ivr", subset="nocross", bucket=0)
        self.assertEqual(int(r_all.n_cand), int(r_c.n_cand + r_n.n_cand))
        self.assertGreaterEqual(r_all.mny_min, cal.IVR_MIN_MNY - 1e-12)

    def test_favourable_consistency(self):
        """pos_ghat 的“全部”行 = §13.4(e) 的 δ（点估计与 CI，同一批抽样）；fav_mu1 在 δ = 0 时 = signal_quality 的 pos 行。"""
        dt = pd.read_csv(OUT / "delta_table.csv")
        sq = pd.read_csv(OUT / "signal_quality.csv")
        for s in cal.SIGMAS:
            for g in cal.GROUPS:
                for per in cal.PERIODS:
                    q = self.F[(self.F.sigma == s) & (self.F.group == g) & (self.F.period == per)
                               & (self.F.bucket.astype(str) == "all")]
                    if q.empty:
                        continue
                    r = q[q.selection == "pos_ghat"].iloc[0]
                    x = dt[(dt.sigma == s) & (dt.mu == "ghat") & (dt.group == g) & (dt.period == per)].iloc[0]
                    self.assertAlmostEqual(r.gap, x.delta_raw, places=12)
                    self.assertEqual(int(r.n_cand), int(x.n_cand))
                    if np.isfinite(x.delta_raw_lo):
                        self.assertAlmostEqual(r.gap_lo, x.delta_raw_lo, places=12)
                        self.assertAlmostEqual(r.gap_hi, x.delta_raw_hi, places=12)
                    f = q[q.selection == "fav_mu1"].iloc[0]
                    self.assertAlmostEqual(f.threshold, self.delta["by_sigma"][s]["delta"], places=15)
                    if f.threshold == 0:
                        y = sq[(sq.sigma == s) & (sq.mu == "mu1") & (sq.group == g) & (sq.period == per)
                               & (sq.signal == "pos")].iloc[0]
                        self.assertAlmostEqual(f.mean_real, y.mean_real, places=12)
                        self.assertEqual(int(f.n_cand), int(y.n_cand))
                        if np.isfinite(y.mean_real_lo):
                            self.assertAlmostEqual(f.mean_real_lo, y.mean_real_lo, places=12)

    def test_favourable_independent(self):
        d = self.d
        s = "sel"
        thr = self.delta["by_sigma"][s]["delta"]
        mn = np.round(d.moneyness, 10)
        for j, (a, b) in ((4, (0.25, np.inf)), (3, (0.15, 0.25))):
            for per in ("all", "ex2526"):
                m = (mn >= a) & (mn < b) & (d[f"ex_pct_mu1_{s}"] > thr) & cal.period_mask(d.t, per)
                r = self.F[(self.F.sigma == s) & (self.F.group == "pooled") & (self.F.period == per)
                           & (self.F.selection == "fav_mu1") & (self.F.bucket.astype(str) == str(j))].iloc[0]
                self.assertEqual(int(r.n_cand), int(m.sum()))
                self.assertAlmostEqual(r.mean_real, d.x_pct[m].mean(), places=12)
                self.assertAlmostEqual(r.share_of_bucket, m.sum() / ((mn >= a) & (mn < b) & cal.period_mask(d.t, per)).sum(),
                                       places=12)

    def test_delta_not_changed(self):
        """本节不改 δ：delta.json 的决策 δ 与 by_sigma 一致，δ_bucket = max(0, 未截断)。"""
        ck = self.delta["better_calibrated_sigma"]["choice_key"]
        self.assertEqual(self.delta["delta_for_decisions"]["delta"], self.delta["by_sigma"][ck]["delta"])
        q = self.F[self.F.selection == "pos_ghat"]
        np.testing.assert_allclose(q.delta_bucket, np.maximum(0, q.gap), atol=0)
        np.testing.assert_allclose(q.delta_decision, [self.delta["by_sigma"][s]["delta"] for s in q.sigma], atol=0)

    def test_picks(self):
        if self.PK.empty:
            self.skipTest("没有选中合约")
        mn = np.round(self.d.moneyness, 10)
        for r in self.PK.itertuples():
            self.assertAlmostEqual(r.moneyness, r.strike / r.S - 1, places=12)
            m = self.d.ticker.isin(cal.GROUPS["pooled"]) & (mn >= round(r.moneyness, 10))
            self.assertEqual(int(r.bt_n_pooled), int(m.sum()))
            self.assertAlmostEqual(r.iv_over_sigma, r.iv / r.sigma_used, places=12)

    def test_report_section(self):
        self.assertIn("## 10. 按虚值程度的校准", self.md)
        self.assertIn("## 11. 口径选择与偏离", self.md)
        self.assertIn("远虚值合约的证据（第 10 节）", self.md.split("## 1. 样本与推断")[0])
        ck = self.delta["better_calibrated_sigma"]["choice_key"]
        for j in cal.FAR_BUCKETS:
            r = self._m(sigma=ck, mu="ghat", group="pooled", period="all", dim="moneyness", subset="all", bucket=j)
            self.assertIn(f"偏差 {cal.pct(r.bias)}（CI {cal.cis(r.bias_lo, r.bias_hi)}）", self.md)
        # 选中合约超出回测最大虚值的张数与文字一致
        if len(self.PK):
            n_beyond = int((np.round(self.PK.moneyness, 10) > round(float(self.d.moneyness.max()), 10)).sum())
            if n_beyond:
                self.assertIn(f"{n_beyond} 张选中合约的虚值程度超出回测样本", self.md)

    def test_ivr_diff_thin(self):
        """两桶之差：两端被行权过的 (名字, 到期) 数取自端桶行；任一端桶样本太薄 ⇔ 差样本太薄。"""
        q = self.M[(self.M.dim == "ivr") & (self.M.bucket.astype(str) == "diff")]
        top, low = str(len(cal.IVR_LABELS) - 1), "0"
        for r in q.itertuples():
            k = dict(sigma=r.sigma, mu=r.mu, group=r.group, period=r.period, dim="ivr", subset=r.subset)
            a, b = self._m(**k, bucket=top), self._m(**k, bucket=low)
            self.assertEqual(int(r.n_eff_assigned_hi), int(a.n_eff_assigned))
            self.assertEqual(int(r.n_eff_assigned_lo), int(b.n_eff_assigned))
            self.assertEqual(bool(r.thin), bool(a.thin) or bool(b.thin))

    def test_moneyness_text_rules(self):
        """第 10 节结论文字的三条规则：(a) 第 (2) 问的判定误差句与 F 表中显著且非边缘的格一致；
        (b) 两桶之差里显著但一端样本太薄的格不列为“两端都不算太薄”；(c) 远虚值 δ 桶样本太薄时写明。"""
        ck = self.delta["better_calibrated_sigma"]["choice_key"]
        sec = self.md.split("## 10. 按虚值程度的校准")[1].split("### 10.2")[0]
        key = self.md.split("## 1. 样本与推断")[0]
        fav = self.F[(self.F.sigma == ck) & (self.F.selection == "fav_mu1") & (self.F.period == "all")
                     & self.F.group.isin(["pooled", "holding"]) & self.F.bucket.astype(str).isin([str(j) for j in cal.FAR_BUCKETS])]
        sig = [r for _, r in fav.iterrows() if cal.ci_sign(r, "gap") in (1, -1)]
        for txt in (sec, key):
            self.assertIn("回答第 (2) 问：" if txt is key else "预测 − 实现（全期）", txt)
            if sig:
                self.assertIn("“更划算”判定本身在全期显著", txt)
                for r in sig:
                    self.assertIn(f"{cal.pct(r.gap)}（CI {cal.cis(r.gap_lo, r.gap_hi)}）", txt)
            else:
                self.assertIn("没有证据表明“更划算”判定偏乐观或偏保守", txt)
        # 边缘的格不列入“显著且不属边缘的格”
        for _, r in fav.iterrows():
            if cal.ci_sign(r, "gap") == "mc":
                m = sec.split("显著且不属边缘的格：")[1].split("）。")[0] if "显著且不属边缘的格：" in sec else ""
                self.assertNotIn(f"{cal.pct(r.gap)}（CI", m)
        # (b)
        d = self.M[(self.M.dim == "ivr") & (self.M.bucket.astype(str) == "diff") & (self.M.mu == "ghat")
                   & (self.M.group == "pooled")]
        if "显著且两端都不算太薄的格：" in key:
            listed = key.split("显著且两端都不算太薄的格：")[1].split("。")[0].split("；显著但一端样本太薄")[0]
            for _, r in d[d.thin.astype(bool)].iterrows():
                self.assertNotIn(f"差 {cal.pct(r.bias)}（CI {cal.cis(r.bias_lo, r.bias_hi)}", listed)
        # (c)
        for j in cal.FAR_BUCKETS:
            r = self.F[(self.F.sigma == ck) & (self.F.selection == "pos_ghat") & (self.F.group == "pooled")
                       & (self.F.period == "all") & (self.F.bucket.astype(str) == str(j))].iloc[0]
            if bool(r.thin):
                self.assertIn(f"{cal.MNY_LABELS[j]} 样本太薄，说不清", sec)
                self.assertNotIn("按虚值程度分设 δ 不会改变门槛", sec)

    def test_mc_marks_in_tables(self):
        """10.6 表中 CI 端点贴近 0 的（MC 边缘）加 †。"""
        ck = self.delta["better_calibrated_sigma"]["choice_key"]
        t = self.md.split("### 10.6")[1].split("### 10.7")[0]
        q = self.F[(self.F.sigma == ck) & (self.F.selection == "fav_mu1") & self.F.bucket.astype(str).isin(["4", "3", "all"])]
        self.assertGreater(len(q), 0)
        for _, r in q.iterrows():
            for nm in ("mean_real", "gap"):
                if bool(r[f"{nm}_mc"]) and np.isfinite(r[f"{nm}_lo"]):
                    self.assertIn(f"{cal.pct(r[nm])} {cal.cis(r[f'{nm}_lo'], r[f'{nm}_hi'])}†", t)

    def test_verdict_matches_ci(self):
        for r in self.M.itertuples():
            if str(r.bucket) == "diff":
                continue
            if not (np.isfinite(r.bias_lo) and np.isfinite(r.bias_hi)):
                self.assertIn("不报 CI", r.verdict)
            elif r.bias_mc:
                self.assertEqual(r.verdict, cal.MARGINAL)
            elif r.bias_lo > 0:
                self.assertEqual(r.verdict, cal.DIR_HI)
            elif r.bias_hi < 0:
                self.assertEqual(r.verdict, cal.DIR_LO)
            else:
                self.assertEqual(r.verdict, "无显著偏差")


if __name__ == "__main__":
    t0 = time.time()
    res = unittest.main(exit=False, verbosity=2).result
    man = {"script": "src/cc14/backtest/tests/test_calibration.py",
           "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "runtime_sec": round(time.time() - t0, 1), "tests_run": res.testsRun, "failures": len(res.failures),
           "errors": len(res.errors),
           "inputs_sha256": {pnl.rel(p): sha256(p) for p in [pnl.PANEL, pnl.STAMPS, pnl.OUT_DATA / "trades.parquet",
                                                             OUT / "delta.json", OUT / "phi.json", OUT / "summary.csv",
                                                             OUT / "signal_quality.csv", OUT / "phi_z_period.csv",
                                                             OUT / "CALIBRATION.md", OUT / "moneyness.csv",
                                                             OUT / "moneyness_favourable.csv", OUT / "moneyness_picks.csv"]}}
    (OUT / "test_run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if res.wasSuccessful() else 1)
