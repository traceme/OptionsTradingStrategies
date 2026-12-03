"""cc14 §14 历史赔付对照（src/cc14/study/hist_payoff.py）的测试。

运行（项目根目录；本机没有 pytest，用 unittest）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore -m unittest discover -s src/cc14/study/tests -p "test_hist_payoff.py" -v

覆盖：
 (1) 纯函数：行权价规则、赔付、窗口财报日计数、漂移中性平移、季度块自助、名字等权合并
 (2) 独立重算：MU、h = 21、2023–24、不含财报、z = 1.0 的原始赔付均值与起点数（直接读价格、财报窗、σ̂）
 (3) 漂移中性：抽查若干起点，按 ĝ（adj_close 分段）与 μ1_t = r_t + 5%·clip(β) 手算
 (4) 规格要求：CBRS h = 42 无样本；块数 < 8 不报 CI；z 行附 POOL29 参考；2025–26 段 7 块
 (5) 市场对照：候选过滤、市场量公式、z 与 sigma_current.csv 一致、财报层与 §5 规则一致、插值核对
 (6) 报告与清单：选择偏差原句；输出 sha256 与文件一致；财报分层偏离说明与分段 CI 宽度说明的数字与 CSV 一致（不作方向断言）
 (7) §13.0.1 方向核对：本名与同业池两种基准都判断；同业池基准的剔除 2025–26 值独立重算，方向相反的合约写进报告与清单
 (8) v0.3 修正：财报层拆成 earn2（d 与 d+1 都在窗内）/ earn1（只含一日），逐起点暴力核对；当前合约与同层历史比较；
     每个无样本的 (名字, h) 都列进 no_sample.csv 与报告并附原因（CBRS 由上市日独立推出）；层级代码映射为规格用语
 (9) stage-2 核查修正：合并组 HOLD14_8Q / CTRL14_8Q 只含全样本块数 ≥ 8 的名字，点估计由单名格独立重算，要点写出每格名字数
     并列含全部名字的值；要点与偏离说明的评价用语由函数按数据给出，用翻转的输入核对；J 的两日拆分由数据计算；
     清单记录代码 sha256；报告不含硬写的评价词
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "cc14" / "study"))
from cc14.model import common, vol  # noqa: E402
import hist_payoff as hp  # noqa: E402

OUT = ROOT / "research" / "cc14" / "hist"
ASOF = common.ASOF


def _grid():
    return pd.read_csv(OUT / "payoff_grid.csv")


def _vs():
    return pd.read_csv(OUT / "payoff_vs_market.csv")


class TestPure(unittest.TestCase):
    def test_strike_and_payoff(self):
        k = hp.strike_rel("z", 1.0, np.array([0.5]), 21)
        self.assertAlmostEqual(float(k[0]), math.exp(0.5 * math.sqrt(21 / 252)), places=12)
        self.assertAlmostEqual(float(hp.strike_rel("otm", 0.10, np.array([0.7]), 42)[0]), 1.10)
        np.testing.assert_allclose(hp.call_payoff([1.2, 0.9], [1.1, 1.1]), [0.1, 0.0])

    def test_window_nex(self):
        # 交易日 0..9，财报窗日在 3、4
        flags = np.zeros(10, bool)
        flags[[3, 4]] = True
        cnt = np.cumsum(flags)
        i = np.array([0, 2, 3, 4, 5])
        # (t, t+2]：0→{1,2}=0；2→{3,4}=2；3→{4,5}=1；4→{5,6}=0；5→0
        np.testing.assert_array_equal(hp.window_nex(cnt, i, 2), [0, 2, 1, 0, 0])

    def test_window_nfull_and_stratum(self):
        # 交易日 0..9；一次财报 d = 3、d+1 = 4
        cnt_d = np.cumsum(np.isin(np.arange(10), [3]))
        cnt = np.cumsum(np.isin(np.arange(10), [3, 4]))
        i = np.array([0, 1, 2, 3, 4])
        # h = 3：(0,3]={1,2,3} 只含 d；(1,4] 含 d、d+1；(2,5] 含两者；(3,6] 只含 d+1；(4,7] 都不含
        np.testing.assert_array_equal(hp.window_nfull(cnt_d, i, 3), [0, 1, 1, 0, 0])
        np.testing.assert_array_equal(hp.window_nex(cnt, i, 3), [1, 2, 2, 1, 0])
        self.assertEqual([hp.stratum_of(a, b) for a, b in [(0, 0), (2, 1), (1, 0), (3, 1)]], ["none", "earn2", "earn1", "earn2"])

    def test_dn_shift(self):
        g = np.full(300, 0.40 / 252)          # 每日 ĝ/252
        G = np.cumsum(g)
        sh = hp.dn_shift(G, np.array([10]), 21, np.array([0.12]))
        self.assertAlmostEqual(float(sh[0]), (-0.40 + 0.12) * 21 / 252, places=12)

    def test_block_means(self):
        q = np.array([1, 1, 2, 2, 2, 3])
        X = np.column_stack([np.arange(6.0), np.ones(6)])
        pt, bt, Q = hp.block_means(q, X, np.random.default_rng(0), B=500)
        self.assertEqual(Q, 3)
        np.testing.assert_allclose(pt, X.mean(0))
        np.testing.assert_allclose(bt[:, 1], 1.0)
        self.assertTrue(np.all(bt[:, 0] >= 0) and np.all(bt[:, 0] <= 5))

    def test_pooled_equal_name(self):
        qa = np.repeat(np.arange(10), 10)
        qb = np.arange(10)
        res = hp.pooled_means([(qa, np.ones((100, 1))), (qb, np.full((10, 1), 3.0))], np.random.default_rng(1), B=300)
        pt, bt, Q, nn = res
        self.assertAlmostEqual(float(pt[0]), 2.0)          # 名字等权，而不是观测等权（≈ 1.18）
        self.assertEqual((Q, nn), (10, 2))
        np.testing.assert_allclose(bt[:, 0], 2.0)          # 同一批季度对两名字同时抽，两名字每季都有值

    def test_cell_flag(self):
        self.assertEqual(hp.cell_flag(0, 0), "无样本")
        self.assertEqual(hp.cell_flag(50, 7), "样本不足")
        self.assertEqual(hp.cell_flag(50, 8), "")


class TestIndependent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid = _grid()
        sess = common.sessions()
        cls.sess = sess[sess <= ASOF]
        cls.close = common.load_prices("close", ["MU"])["MU"].reindex(cls.sess)
        w = common.event_windows("MU")
        cls.evdays = set(w.d) | set(w.d1)

    def _starts(self, a, b, h):
        s = self.sess
        idx = [i for i in range(len(s) - h) if a <= s[i] <= b]
        return idx

    def test_mu_h21_p2_none_z1(self):
        h, s = 21, self.sess
        vals = []
        for i in self._starts(pd.Timestamp("2023-01-01"), pd.Timestamp("2024-12-31"), h):
            if any(d in self.evdays for d in s[i + 1:i + h + 1]):
                continue
            sig = vol.sigma_hat("MU", s[i], 21)
            K = self.close.iloc[i] * math.exp(sig * math.sqrt(h / 252))
            vals.append(max(self.close.iloc[i + h] - K, 0.0) / self.close.iloc[i])
        r = self.grid[(self.grid.ticker == "MU") & (self.grid.h == 21) & (self.grid.period == "P2")
                      & (self.grid.stratum == "none") & (self.grid.strike_type == "z") & (self.grid.strike_param == 1.0)].iloc[0]
        self.assertEqual(int(r.n_starts), len(vals))
        self.assertAlmostEqual(float(r.raw_mean), float(np.mean(vals)), places=7)
        self.assertEqual(int(r.n_blocks), 8)

    def test_dn_spot_check(self):
        """抽查：用 name_frames 的 lnshift 与手算一致（ĝ 分段、μ1_t 与 β 截断、周末 β）。"""
        sess = self.sess[self.sess >= hp.SAMPLE_START - pd.Timedelta(days=400)]
        adj = common.load_prices("adj_close", ["MU", "INTC"]).reindex(sess)
        drift = hp.period_drift(adj)
        close = common.load_prices("close", ["MU"]).reindex(sess)
        r0 = common._dtb3().index.min()
        rates = np.array([common.rate(d) if d >= r0 else np.nan for d in sess])
        # 只为 MU 建 β 表（同业中位数不会被用到：MU 历史足够长）
        bl = []
        s_ = pd.Series(sess, index=sess)
        s_ = s_[(s_ >= pd.Timestamp("2022-12-01")) & (s_ <= pd.Timestamp("2023-03-31"))]
        for d in pd.DatetimeIndex(s_.groupby(s_.dt.to_period("W-FRI")).max().values):
            b = common.weekly_beta("MU", d)
            bl.append({"calc_date": d, "ticker": "MU", "beta_raw": b["beta_raw"], "n_weeks": b["n_weeks"],
                       "beta_used": float(np.clip(b["beta_raw"], *common.BETA_CLIP)), "beta_src": "own"})
        bl = pd.DataFrame(bl)
        fr = hp.name_frames("MU", [21], sess, close, drift, bl, rates)[21]
        fr = fr[(fr.date >= pd.Timestamp("2023-01-03")) & (fr.date <= pd.Timestamp("2023-02-28"))]
        g = drift.set_index(["ticker", "period"]).ghat
        for _, row in fr.sample(5, random_state=3).iterrows():
            t = row.date
            i = sess.get_loc(t)
            days = sess[i + 1:i + 22]
            gsum = sum(g[("MU", hp.period_of(d))] for d in days) / 252
            # 周末 β：t 之前（含）最近一个周末交易日
            cd = bl[bl.calc_date <= t].calc_date.max()
            beta = float(np.clip(common.weekly_beta("MU", cd)["beta_raw"], *common.BETA_CLIP))
            mu1 = common.rate(t) + 0.05 * beta
            self.assertAlmostEqual(row.mu1, mu1, places=10)
            self.assertAlmostEqual(row.lnshift, -gsum + mu1 * 21 / 252, places=10)

    def test_strata_bruteforce(self):
        """MU、h = 25：逐起点按事件集合判断 d、d+1 是否在 (t, t+h] 内，核对 name_frames 的分层与网格起点数。"""
        h = 25
        sess = self.sess[self.sess >= hp.SAMPLE_START - pd.Timedelta(days=400)]
        close = common.load_prices("close", ["MU"]).reindex(sess)
        adj = common.load_prices("adj_close", ["MU"]).reindex(sess)
        drift = hp.period_drift(adj)
        bl = pd.DataFrame({"calc_date": [sess[0]], "ticker": ["MU"], "beta_used": [1.0]})
        fr = hp.name_frames("MU", [h], sess, close, drift, bl, np.zeros(len(sess)))[h]
        w = common.event_windows("MU")
        pos = {d: k for k, d in enumerate(sess)}
        exp = []
        for t in fr.date:
            i = pos[t]
            win = set(sess[i + 1:i + h + 1])
            full = any((r.d in win) and (r.d1 in win) for r in w.itertuples())
            anyd = any((r.d in win) or (r.d1 in win) for r in w.itertuples())
            exp.append("none" if not anyd else ("earn2" if full else "earn1"))
        self.assertEqual(list(fr.stratum), exp)
        # earn1 只能是起点恰为 d（窗内只有 d+1）或终点恰为 d（窗内只有 d）
        dset = set(w.d)
        e1 = fr[fr.stratum == "earn1"]
        self.assertGreater(len(e1), 0)
        self.assertTrue(all((t in dset) or (e in dset) for t, e in zip(e1.date, e1.end)))
        grid = _grid()
        for st in ("none", "earn2", "earn1", "earn"):
            n = int(grid[(grid.ticker == "MU") & (grid.h == h) & (grid.period == "all") & (grid.stratum == st)
                         & (grid.strike_type == "z") & (grid.strike_param == 1.0)].n_starts.iloc[0])
            k = int(sum(x != "none" for x in exp)) if st == "earn" else exp.count(st)
            self.assertEqual(n, k, st)

    def test_ghat_formula(self):
        adj = common.load_prices("adj_close", ["INTC"])
        r = np.log(adj["INTC"]).diff().dropna()
        x = r[(r.index >= pd.Timestamp("2023-01-01")) & (r.index <= pd.Timestamp("2024-12-31"))]
        exp = x.mean() * 252 + 0.5 * x.var(ddof=1) * 252
        d = pd.read_csv(OUT / "drift_by_period.csv")
        got = d[(d.ticker == "INTC") & (d.period == "P2")].ghat.iloc[0]
        self.assertAlmostEqual(float(got), float(exp), places=6)


class TestSpecRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid = _grid()

    def test_cbrs_h42_no_sample(self):
        cb = self.grid[(self.grid.ticker == "CBRS") & (self.grid.h == 42)]
        self.assertGreater(len(cb), 0)
        self.assertTrue((cb.flag == "无样本").all())
        self.assertTrue((cb.n_starts == 0).all())

    def test_no_sample_listed_with_reason(self):
        """每个 n_starts = 0 的格都在 no_sample.csv；全空的 (名字, h) 都写进报告 §2.1。"""
        nos = pd.read_csv(OUT / "no_sample.csv")
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        self.assertTrue(nos.reason.notna().all() and (nos.reason.str.len() > 0).all())
        z = self.grid[(self.grid.strike_type == "z") & (self.grid.strike_param == hp.Z_GRID[0])]
        empty = z[z.n_starts == 0]
        full = set(map(tuple, nos[nos.level == "name_h"][["ticker", "h"]].to_numpy()))
        cells = set(map(tuple, nos[nos.level == "sub"][["ticker", "h", "period", "stratum"]].to_numpy()))
        for r in empty.itertuples():
            self.assertTrue((r.ticker, r.h) in full or (r.ticker, r.h, r.period, r.stratum) in cells, r)
        # name_h 恰为 全期 × 全部层 为空的 (名字, h)
        fe = set(map(tuple, empty[(empty.period == "all") & (empty.stratum == "all")][["ticker", "h"]].to_numpy()))
        self.assertEqual(full, fe)
        for tk, h in full:
            self.assertIn(f"| {tk} | {int(h)} |", md)

    def test_cbrs_no_sample_h_from_listing(self):
        """独立推出 CBRS 无样本的 h：首个合格起点（first_valid 后第 63 个交易日）到 ASOF 的交易日数 < h。"""
        sess = common.sessions()
        sess = sess[sess <= ASOF]
        i0 = int(sess.searchsorted(common.first_valid("CBRS"))) + hp.ENTRY_LAG
        room = len(sess) - 1 - i0
        hs = sorted(set(self.grid.h))
        exp = {h for h in hs if h > room}
        nos = pd.read_csv(OUT / "no_sample.csv")
        got = set(int(h) for h in nos[(nos.level == "name_h") & (nos.ticker == "CBRS")].h)
        self.assertEqual(got, exp)
        self.assertIn(30, got)          # stage-1 漏报的一格
        self.assertIn(42, got)

    def test_insufficient_has_no_ci_and_pool_ref(self):
        g = self.grid
        few = g[(g.n_blocks < 8) & (g.n_starts > 0)]
        self.assertTrue((few.flag == "样本不足").all())
        self.assertTrue(few.raw_ci_lo.isna().all() and few.dn_ci_lo.isna().all())
        ok = g[g.n_blocks >= 8]
        self.assertTrue(ok.raw_ci_lo.notna().all())
        names = few[(few.strike_type == "z") & ~few.ticker.isin(hp.GROUP_KEYS)]
        self.assertTrue(names.ref_pool_raw.notna().all())
        self.assertTrue(few[few.strike_type == "otm"].ref_pool_raw.isna().all())

    def test_p3_seven_blocks(self):
        g = self.grid[(self.grid.period == "P3") & (self.grid.n_starts > 0)]
        self.assertLessEqual(int(g.n_blocks.max()), 7)

    def test_otm_not_pooled(self):
        g = self.grid
        self.assertFalse(((g.strike_type == "otm") & g.ticker.isin(hp.GROUP_KEYS)).any())

    def test_raw_minus_dn_is_drift(self):
        g = self.grid.dropna(subset=["raw_mean", "dn_mean"])
        np.testing.assert_allclose(g.raw_mean - g.dn_mean, g.drift_part, atol=1e-7)

    def test_h_set(self):
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        hs = sorted(set(self.grid.h))
        self.assertEqual(hs, sorted(set(hp.H_BASE) | set(m["params"]["h_candidates"])))


class TestVsMarket(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vs = _vs()

    def test_filters_and_formula(self):
        v = self.vs
        self.assertTrue(((v.dte >= 25) & (v.dte <= 70)).all())
        self.assertTrue((v.strike >= v.S - 1e-9).all())
        self.assertTrue((v.bid >= 0.05).all())
        np.testing.assert_allclose(v.mkt, (v.bid * np.exp(v.r * v.dte / 365) - 0.01) / v.S, rtol=1e-6)
        self.assertEqual(set(v.ticker), set(common.TICKERS14))

    def test_candidate_count_matches_chains(self):
        n = 0
        cr = common.load_prices("close_raw", common.TICKERS14)
        for tk in common.TICKERS14:
            c = common.load_chain(tk)
            S = float(cr[tk].loc[:ASOF].dropna().iloc[-1])
            d = (c.expiry - ASOF).dt.days
            n += int(((c.option_type == "C") & (d >= 25) & (d <= 70) & (c.strike >= S) & (c.bid >= 0.05)).sum())
        self.assertEqual(n, len(self.vs))

    def test_z_uses_sigma_current(self):
        sc = pd.read_csv(common.RESEARCH / "vol" / "sigma_current.csv").set_index("ticker")
        v = self.vs
        sig = np.where(v.h_sigma == 21, sc.loc[v.ticker, "sigma_P_pure_h21"].to_numpy(), sc.loc[v.ticker, "sigma_P_pure_h42"].to_numpy())
        np.testing.assert_allclose(v.sigma_P, sig, rtol=1e-8)
        np.testing.assert_allclose(v.z, np.log(v.strike / v.S) / (v.sigma_P * np.sqrt(v.N / 252)), rtol=1e-8, atol=1e-9)
        np.testing.assert_allclose(v.S, sc.loc[v.ticker, "S_close_raw"].to_numpy(), rtol=1e-8)

    def test_stratum_rule(self):
        for (tk, e), g in self.vs.groupby(["ticker", "expiry"]):
            w = common.event_windows(tk)
            e = pd.Timestamp(e)
            n = sum(int(ASOF < r.d <= e) + int(ASOF < r.d1 <= e) for r in w.itertuples())
            full = sum(int(ASOF < r.d <= e and ASOF < r.d1 <= e) for r in w.itertuples())
            exp = "none" if n == 0 else ("earn2" if full else "earn1")
            self.assertTrue((g.n_ex == n).all(), (tk, e))
            self.assertTrue((g.n_full == full).all(), (tk, e))
            self.assertTrue((g.stratum == exp).all(), (tk, e))
            self.assertTrue((g.N == common.sessions_between(ASOF, e)).all())

    def test_matched_stratum_sample(self):
        """本名历史用同层起点：起点数等于网格同 (名字, h, 全期, 层) 的起点数；跨财报合约另列旧混合层。"""
        grid = _grid()
        gi = grid[(grid.strike_type == "z") & (grid.strike_param == 1.0) & (grid.period == "all")].set_index(["ticker", "h", "stratum"])
        for r in self.vs.drop_duplicates(["ticker", "N", "stratum"]).itertuples():
            n = int(gi.loc[(r.ticker, int(r.N), r.stratum), "n_starts"])
            self.assertEqual(int(r.n_starts), n, (r.ticker, r.N, r.stratum))
            if r.stratum != "none" and n:
                self.assertEqual(int(r.n_starts_earn_any), int(gi.loc[(r.ticker, int(r.N), "earn"), "n_starts"]))
                self.assertLess(n, int(r.n_starts_earn_any) + 1)

    def test_tier_labels(self):
        v = self.vs
        pos = common.load_positions()
        self.assertTrue(set(v.tier) <= set(hp.TIER_LABEL.values()))
        for tk, g in v.groupby("ticker"):
            self.assertTrue((g.tier == hp.TIER_LABEL[str(pos.loc[tk, "tier_prelim"])]).all())
        if "MXL" in set(v.ticker):
            self.assertTrue((v[v.ticker == "MXL"].tier == "不可执行").all())

    def test_interp_close_to_exact(self):
        v = self.vs.dropna(subset=["interp_raw", "hist_raw"])
        self.assertGreater(len(v), 0)
        self.assertLess(float((v.interp_raw - v.hist_raw).abs().max()), 0.01)

    def test_exact_equals_grid_at_node(self):
        """在网格节点 z = 1.0 上，逐起点直接计算应与 payoff_grid 完全相同。"""
        grid = _grid()
        r = grid[(grid.ticker == "LITE") & (grid.h == 25) & (grid.period == "all") & (grid.stratum == "none")
                 & (grid.strike_type == "z") & (grid.strike_param == 1.0)].iloc[0]
        sess = common.sessions()
        sess = sess[(sess >= hp.SAMPLE_START - pd.Timedelta(days=400)) & (sess <= ASOF)]
        close = common.load_prices("close", ["LITE"]).reindex(sess)
        adj = common.load_prices("adj_close", ["LITE"]).reindex(sess)
        drift = hp.period_drift(adj)
        bl = pd.DataFrame({"calc_date": [sess[0]], "ticker": ["LITE"], "beta_used": [1.0]})   # 只核对原始赔付，β 无关
        rates = np.zeros(len(sess))
        fr = hp.name_frames("LITE", [25], sess, close, drift, bl, rates)[25]
        sub = fr[~fr.earn]
        X = hp.exact_z(sub, 25, 1.0)
        self.assertEqual(len(sub), int(r.n_starts))
        self.assertAlmostEqual(float(X[:, 0].mean()), float(r.raw_mean), places=7)

    def test_basis(self):
        v = self.vs
        self.assertTrue(((v.basis == "本名") == (v.hist_flag.fillna("") == "")).all())
        own = v[v.basis == "本名"]
        np.testing.assert_allclose(own.edge_basis_dn, own.mkt - own.hist_dn, atol=1e-8)
        self.assertTrue((v[v.ticker.isin(["NBIS", "CBRS"])].basis == "同业池").all())

    def test_sign_flip_ex2526_needs_8_blocks(self):
        """§13.0.1 方向核对在各行自己的基准上做（本名 / POOL29）；剔除后块数 < 8 → "样本不足"、NA。"""
        v = self.vs
        own = (v.basis == "本名").to_numpy()
        nb = np.where(own, v.n_blocks_ex2526.fillna(0), v.pool_n_blocks_ex2526.fillna(0))
        ns = np.where(own, v.n_starts_ex2526.fillna(0), v.pool_n_starts_ex2526.fillna(0))
        exp_flag = [hp.cell_flag(int(a), int(b)) for a, b in zip(ns, nb)]
        self.assertEqual(list(v.ex2526_flag.fillna("")), exp_flag)
        ex_basis = np.where(own, v.mkt - v.hist_dn_ex2526, v.mkt - v.pool_dn_ex2526)
        np.testing.assert_allclose(v.edge_basis_dn_ex2526, ex_basis, atol=1e-9)
        judge = (v.ex2526_flag.fillna("") == "").to_numpy()
        self.assertTrue(v.sign_flip_ex2526[~judge].isna().all())
        self.assertTrue(v.sign_flip_ex2526[judge].notna().all())
        fl = v.sign_flip_ex2526[judge].astype(str).str.lower() == "true"
        exp = np.sign(v.edge_basis_dn[judge]) != np.sign(v.edge_basis_dn_ex2526[judge])
        self.assertTrue((fl.to_numpy() == exp.to_numpy()).all())
        # 被判断方向的行，剔除后块数都 ≥ 8
        self.assertTrue((nb[judge] >= hp.MIN_BLOCKS).all())
        # 同业池基准的行（NBIS、CBRS）也必须被判断，不能留空
        pool = v[v.basis == "同业池"]
        self.assertGreater(len(pool), 0)
        self.assertTrue(pool.sign_flip_ex2526.notna().all())
        # TEM 2025 年前不足 8 个季度：不应计入“方向相反”
        tem = v[(v.ticker == "TEM") & (v.basis == "本名")]
        if len(tem):
            self.assertTrue((tem.ex2526_flag == "样本不足").all())
            self.assertTrue(tem.sign_flip_ex2526.isna().all())

    def test_pool_flips_reported(self):
        """同业池基准的方向相反合约写进报告要点与 §6，并记入清单。"""
        v = self.vs
        fl = v[(v.basis == "同业池") & (v.sign_flip_ex2526.astype(str).str.lower() == "true")]
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["counts"]["vs_sign_flip_ex2526_pool"], len(fl))
        self.assertEqual(m["counts"]["vs_sign_flip_ex2526_pool_by_ticker"],
                         {k: int(n) for k, n in fl.groupby("ticker").size().items()})
        for r in fl.itertuples():
            self.assertIn(f"{r.ticker} {r.expiry} K{r.strike:g}", md)
        for tk, g in fl.groupby("ticker"):
            self.assertIn(f"{len(g)}（同业池基准核对）", md)


class TestPoolEx2526Independent(unittest.TestCase):
    """独立重算：同业池基准的若干合约，在 POOL29 起点 ≤ 2024-12 的子样本上的名字等权漂移中性均值与块数。
    起点表沿用 hp.name_frames（已由上面的 MU/LITE 核对覆盖），行权价、赔付、分段、分层与名字等权在此直接手写。"""

    @classmethod
    def setUpClass(cls):
        v = _vs()
        pool = v[v.basis == "同业池"]
        flips = pool[pool.sign_flip_ex2526.astype(str).str.lower() == "true"]
        cls.rows = pd.concat([flips, pool[~pool.index.isin(flips.index)].head(2)])
        hs = sorted(set(int(x) for x in cls.rows.N))
        sess_all = common.sessions()
        sess = sess_all[(sess_all >= hp.SAMPLE_START - pd.Timedelta(days=400)) & (sess_all <= ASOF)]
        close = common.load_prices("close", common.POOL).reindex(sess)
        adj = common.load_prices("adj_close", common.POOL).reindex(sess)
        r0 = common._dtb3().index.min()
        rates = np.array([common.rate(d) if d >= r0 else np.nan for d in sess])
        bl = hp.beta_table(sess)
        drift = hp.period_drift(adj)
        cls.frames = {tk: hp.name_frames(tk, hs, sess, close, drift, bl, rates) for tk in common.POOL}

    def test_pool_dn_ex2526(self):
        self.assertGreater(len(self.rows), 0)
        for r in self.rows.itertuples():
            h, z = int(r.N), float(r.z)
            means_dn, means_raw, quarters = [], [], set()
            for tk in common.POOL:
                df = self.frames[tk][h]
                if not len(df):
                    continue
                sm = ~df.earn if r.stratum == "none" else df[r.stratum]
                d = df[(df.date <= pd.Timestamp("2024-12-31")) & sm]
                if not len(d):
                    continue
                k = np.exp(z * d.sig * math.sqrt(h / 252.0))
                raw = np.maximum(d.R - k, 0.0)
                dn = np.maximum(d.R * np.exp(d.lnshift) - k, 0.0)
                means_raw.append(raw.mean())
                means_dn.append(dn.mean())
                quarters |= set(zip(d.date.dt.year, d.date.dt.quarter))
            self.assertAlmostEqual(float(np.mean(means_dn)), float(r.pool_dn_ex2526), places=9)
            self.assertAlmostEqual(float(np.mean(means_raw)), float(r.pool_raw_ex2526), places=9)
            self.assertEqual(len(means_dn), int(r.pool_n_names_ex2526))
            self.assertEqual(len(quarters), int(r.pool_n_blocks_ex2526))
            self.assertAlmostEqual(float(r.edge_basis_dn_ex2526), float(r.mkt - np.mean(means_dn)), places=9)
            flip = np.sign(r.mkt - r.pool_dn) != np.sign(r.mkt - np.mean(means_dn))
            self.assertEqual(str(r.sign_flip_ex2526).lower() == "true", bool(flip))


class TestReport(unittest.TestCase):
    def test_selection_bias_sentence(self):
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        self.assertIn(hp.SELECTION_BIAS, md)
        self.assertIn("无样本", md)

    def test_interp_note_matches_csv(self):
        """直接计算的偏离说明：句中的计数须与 payoff_vs_market.csv 一致，并写入报告与 manifest。"""
        v = _vs()
        lo, hi = hp.Z_GRID[0], hp.Z_GRID[-1]
        n_hi, n_lo = int((v.z > hi).sum()), int((v.z < lo).sum())
        note = hp.interp_note(v)
        self.assertIn(f"{len(v)} 张候选合约中，z > {hi:g} 的 {n_hi} 张、z < {lo:g} 的 {n_lo} 张，网格外共 {n_hi + n_lo} 张", note)
        self.assertIn(f"网格内 {len(v) - n_hi - n_lo} 张", note)
        n_ip = int(v.interp_raw.notna().sum())
        self.assertIn(f"共 {n_ip} 张。这 {n_ip} 张中与直接计算的原始赔付可比的 {len(v.dropna(subset=['interp_raw', 'hist_raw']))} 张", note)
        self.assertNotIn("多数", note)
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        self.assertIn(note, md)
        self.assertNotIn("多数候选合约的 z 超出", md)
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertIn(note, m["deviations"])

    def test_strata_note_matches_csv(self):
        """财报分层偏离说明：不作方向断言，计数独立从两个 CSV 重算后须出现在句中，并写入报告与 manifest。"""
        g, v = _grid(), _vs()
        z = g[(g.strike_type == "z") & (g.period == "all") & ~g.ticker.isin(hp.GROUP_KEYS)]
        e2 = z[z.stratum == "earn2"].set_index(["ticker", "h", "strike_param"]).dn_mean
        e0 = z[z.stratum == "earn"].set_index(["ticker", "h", "strike_param"]).dn_mean
        j = pd.concat([e2.rename("a"), e0.rename("b")], axis=1).dropna()
        ea = v[(v.stratum == "earn2") & v.hist_dn.notna() & v.hist_dn_earn_any.notna()]
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        note = hp.strata_note(g, v, m["jump_split"])
        self.assertIn(f"两层都有值的 {len(j)} 格里，含完整财报窗层的中性赔付低于混合层 {int((j.a < j.b).sum())} 格、"
                      f"高于 {int((j.a > j.b).sum())} 格、相等 {int((j.a == j.b).sum())} 格"
                      f"（其中两层都为 0 的 {int(((j.a == j.b) & (j.a == 0)).sum())} 格）", note)
        self.assertIn(f"{len(ea)} 张跨财报的当前合约中，同层本名中性历史高于混合层 {int((ea.hist_dn > ea.hist_dn_earn_any).sum())} 张、"
                      f"低于 {int((ea.hist_dn < ea.hist_dn_earn_any).sum())} 张、相等 {int((ea.hist_dn == ea.hist_dn_earn_any).sum())} 张"
                      f"（其中两层都为 0 的 {int(((ea.hist_dn == ea.hist_dn_earn_any) & (ea.hist_dn == 0)).sum())} 张）", note)
        for tk, n in ea[ea.hist_dn < ea.hist_dn_earn_any].groupby("ticker").size().items():
            self.assertIn(f"{tk} {n}", note)
        for grp in ("HOLD14_8Q", "HOLD14"):
            for h in hp.H_BASE:
                hh = g[(g.ticker == grp) & (g.strike_type == "z") & (g.strike_param == 1.0) & (g.period == "all") & (g.h == h)]
                a, b = (hh[hh.stratum == s].iloc[0] for s in ("earn2", "earn"))
                self.assertIn(f"h = {h} 为 {hp.pct(a.dn_mean)}（{int(a.n_names)} 只）对 {hp.pct(b.dn_mean)}（{int(b.n_names)} 只）", note)
        self.assertNotIn("半个跳空", note)
        self.assertIn(hp.jump_split_text(m["jump_split"], len(common.POOL)), note)
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        self.assertIn(note, md)
        self.assertNotIn("低估跨财报合约", md)
        self.assertIn(note, m["deviations"])
        self.assertFalse(any("低估跨财报合约" in d for d in m["deviations"]))

    def test_ci_width_note_matches_csv(self):
        """分段 CI 宽度说明由数据给出，不再按块数断言“CI 很宽”。"""
        g = _grid()
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        self.assertNotIn("CI 很宽", md)
        x = g[(g.strike_type == "z") & (g.stratum == "none") & g.dn_ci_lo.notna() & (g.dn_mean > 0)
              & ~g.ticker.isin(hp.GROUP_KEYS)]
        for per in ("P1", "P2", "all"):
            y = x[x.period == per]
            rw = float(((y.dn_ci_hi - y.dn_ci_lo) / y.dn_mean).median())
            self.assertIn(f"{hp.PERIOD_LABEL[per]} {rw:.2f}（{len(y)} 格", md)
        self.assertIn(hp.ci_width_note(g), md)

    def test_manifest(self):
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        for k, v in m["outputs"].items():
            h = hashlib.sha256((ROOT / k).read_bytes()).hexdigest()
            self.assertEqual(h, v["sha256"], k)
        self.assertIn("data/cc14/prices_daily.csv", m["inputs_sha256"])
        self.assertEqual(m["params"]["sigma_method"], vol.selected_method())
        txt = (OUT / "run_manifest.json").read_text(encoding="utf-8")
        self.assertNotIn("@", txt)          # 不写任何邮箱

    def test_manifest_code_hashes(self):
        """清单记录产出这些数字的代码（本脚本、vol.py、common.py）的 sha256，且与当前文件一致。"""
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        code = m["code_sha256"]
        exp = {"src/cc14/study/hist_payoff.py", "src/cc14/model/vol.py", "src/cc14/model/common.py"}
        self.assertEqual(set(code), exp)
        for k, v in code.items():
            self.assertEqual(hashlib.sha256((ROOT / k).read_bytes()).hexdigest(), v, k)

    def test_no_hardcoded_evaluative_words(self):
        """报告与偏离说明不含硬写的评价词；需要比较的地方由 *_text 函数按数据给出。"""
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        for w in ("只有", "方向不同", "半个跳空", "可忽略", "轻度", "显著", "完全取决于", "剔除后仅"):
            self.assertNotIn(w, md, w)
            self.assertFalse(any(w in d for d in m["deviations"]), w)


class TestPooledMin8(unittest.TestCase):
    """合并组成员：HOLD14_8Q / CTRL14_8Q 只含该 h 上全样本季度块数 ≥ 8 的名字；点估计 = 成员单名格均值的等权平均。"""

    @classmethod
    def setUpClass(cls):
        cls.g = _grid()
        cls.m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        s = cls.g[(cls.g.strike_type == "z") & (cls.g.strike_param == 1.0)]
        cls.single = s[~s.ticker.isin(hp.GROUP_KEYS)].set_index(["ticker", "h", "period", "stratum"])
        cls.pooled = s[s.ticker.isin(hp.GROUP_KEYS)].set_index(["ticker", "h", "period", "stratum"])

    def _eligible(self, names, h):
        nb = {tk: int(self.single.loc[(tk, h, "all", "all"), "n_blocks"]) for tk in names}
        return [tk for tk in names if nb[tk] >= hp.MIN_BLOCKS], {tk: b for tk, b in nb.items() if b < hp.MIN_BLOCKS}

    def test_members_and_point_estimates(self):
        for sub, base in hp.MIN8.items():
            names = hp.GROUPS[base]
            for h in sorted(set(self.g.h)):
                kept, dropped = self._eligible(names, h)
                mm = self.m["pooled_members"][str(h)][sub]
                self.assertEqual(mm["kept"], kept, (sub, h))
                self.assertEqual({k: int(v) for k, v in mm["dropped"].items()}, dropped, (sub, h))
                for per in ("P1", "P2", "P3", "all"):
                    for st in hp.STRATA:
                        for grp, mem in ((sub, kept), (base, list(names))):
                            r = self.pooled.loc[(grp, h, per, st)]
                            have = [tk for tk in mem if int(self.single.loc[(tk, h, per, st), "n_starts"]) > 0]
                            self.assertEqual(int(r.n_names), len(have), (grp, h, per, st))
                            self.assertEqual(str(r.members) if len(have) else "", ";".join(have) if have else "")
                            if have:
                                exp = float(np.mean([self.single.loc[(tk, h, per, st), "raw_mean"] for tk in have]))
                                self.assertAlmostEqual(float(r.raw_mean), exp, places=9)
                                exp = float(np.mean([self.single.loc[(tk, h, per, st), "dn_mean"] for tk in have]))
                                self.assertAlmostEqual(float(r.dn_mean), exp, places=9)

    def test_same_members_same_ci(self):
        """子组与母组在同一格的名字相同时，CI 完全相同（同一随机数流）。"""
        for sub, base in hp.MIN8.items():
            a = self.pooled.loc[sub]
            b = self.pooled.loc[base].reindex(a.index)
            same = a.members.fillna("") == b.members.fillna("")
            self.assertGreater(int(same.sum()), 0)
            for c in ("raw_ci_lo", "raw_ci_hi", "dn_ci_lo", "dn_ci_hi"):
                np.testing.assert_array_equal(a[same][c].to_numpy(), b[same][c].to_numpy())

    def test_headline_states_n_names(self):
        """要点逐 h、逐分段写出块数 ≥ 8 子组与全部名字两组的名字数与值。"""
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        head = md.split("## 要点")[1].split("## 1.")[0]
        for h in hp.H_BASE:
            dH = self.m["pooled_members"][str(h)]["HOLD14_8Q"]["dropped"]
            dC = self.m["pooled_members"][str(h)]["CTRL14_8Q"]["dropped"]
            for per in ("all", "P3"):
                a8, aa = self.pooled.loc[("HOLD14_8Q", h, per, "none")], self.pooled.loc[("HOLD14", h, per, "none")]
                b8, bb = self.pooled.loc[("CTRL14_8Q", h, per, "none")], self.pooled.loc[("CTRL14", h, per, "none")]
                self.assertIn(hp.pooled_text("十四只合并", a8, aa, dH), head)
                self.assertIn(hp.pooled_text("对照组", b8, bb, dC), head)
                self.assertIn(f"十四只合并 {int(a8.n_names)} 只", head)
                if dH:
                    self.assertIn(f"含剔除名字共 {int(aa.n_names)} 只时原始 {hp.pct(aa.raw_mean)}、中性 {hp.pct(aa.dn_mean)}", head)
            # 块数 < 8 的持仓名字（NBIS、CBRS）确实被剔除
            self.assertIn("NBIS", dH)
            self.assertIn("CBRS", dH)

    def test_min8_deviation_recorded(self):
        m = self.m
        hs = sorted(set(self.g.h))
        mem = {(g, h): (m["pooled_members"][str(h)][g]["kept"], {k: int(v) for k, v in m["pooled_members"][str(h)][g]["dropped"].items()})
               for g in hp.GROUP_KEYS for h in hs}
        note = hp.min8_note(mem, hs)
        self.assertIn(note, m["deviations"])
        self.assertIn(note, (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8"))


def _vs_syn(edge_dn, edge_raw, **kw):
    n = len(edge_dn)
    d = {"ticker": ["AAA"] * n, "basis": ["本名"] * n, "edge_dn": edge_dn, "edge_raw": edge_raw}
    d.update(kw)
    return pd.DataFrame(d)


class TestWordingFlips(unittest.TestCase):
    """评价用语由数据决定：翻转输入，句子随之改变；每句一个分母并写明。"""

    def test_raw_dn_text_flip(self):
        a = hp.raw_dn_text(_vs_syn([0.1, 0.1, 0.1, -0.1], [0.1, -0.1, -0.1, -0.1]))
        self.assertIn("本名基准的 4 张中，市场量高于中性历史 3 张，高于原始历史（含这些名字过去的漂移）1 张，原始口径比中性口径少 2 张。", a)
        self.assertIn("同一批 4 张中，两种口径结论相反 2 张（高于中性、不高于原始 2 张；不高于中性、高于原始 0 张）", a)
        b = hp.raw_dn_text(_vs_syn([0.1, -0.1, -0.1, -0.1], [0.1, 0.1, 0.1, -0.1]))       # 翻转：原始口径更多
        self.assertIn("原始口径比中性口径多 2 张", b)
        self.assertIn("高于中性、不高于原始 0 张；不高于中性、高于原始 2 张", b)
        c = hp.raw_dn_text(_vs_syn([0.1, -0.1], [0.2, -0.3]))                              # 两种口径一致
        self.assertIn("两种口径张数相同", c)
        self.assertIn("两种口径结论相反 0 张。", c)
        self.assertNotIn("取决于", c)
        for s in (a, b, c):
            self.assertNotIn("只有", s)
            self.assertNotIn("方向不同", s)

    def test_pooled_text_flip(self):
        r8 = {"n_names": 12, "raw_mean": 0.02, "dn_mean": 0.01, "drift_part": 0.01}
        ra = {"n_names": 14, "raw_mean": 0.03, "dn_mean": 0.015, "drift_part": 0.015}
        a = hp.pooled_text("十四只合并", r8, ra, {"NBIS": 7, "CBRS": 1})
        self.assertIn("十四只合并 12 只（剔除全样本季度块数 < 8 的名字：NBIS 7 块，CBRS 1 块）原始 2.00%、中性 1.00%", a)
        self.assertIn("含剔除名字共 14 只时原始 3.00%、中性 1.50%", a)
        b = hp.pooled_text("对照组", r8, r8, {})
        self.assertIn("无剔除", b)
        self.assertNotIn("含剔除名字", b)
        c = hp.pooled_text("十四只合并", r8, r8, {"CBRS": 0})                               # 只剔除无样本的名字
        self.assertIn("CBRS 该 h 无样本", c)
        self.assertNotIn("含剔除名字", c)

    def test_ex2526_own_text_flip(self):
        base = dict(ticker=["AAA", "AAA", "BBB", "CCC"], basis=["本名"] * 4, ex2526_flag=["", "", "", "样本不足"],
                    n_blocks_ex2526=[20, 20, 20, 2])
        v = pd.DataFrame(dict(base, sign_flip_ex2526=pd.array([True, False, True, pd.NA], dtype="boolean")))
        a = hp.ex2526_own_text(v)
        self.assertIn("本名基准的 4 张中，", a)
        self.assertIn("可判断方向 3 张，块数 < 8、不判断方向 1 张（CCC 1 张，剔除后 2 块）", a)
        self.assertIn("可判断的 3 张中，全期与剔除后方向相反 2 张（AAA 1 张、BBB 1 张）", a)
        v2 = pd.DataFrame(dict(base, sign_flip_ex2526=pd.array([False, False, False, pd.NA], dtype="boolean")))
        self.assertIn("方向相反 0 张。", hp.ex2526_own_text(v2))
        self.assertNotIn("仅", a)

    def test_undecidable_text_flip(self):
        v = pd.DataFrame({"ticker": ["AAA", "AAA", "BBB"], "basis": ["本名"] * 3, "ex2526_flag": ["样本不足", "样本不足", ""],
                          "n_blocks_ex2526": [2, 2, 20]})
        self.assertIn("AAA 剔除后 2 块", hp.undecidable_text(v))
        self.assertNotIn("BBB", hp.undecidable_text(v))
        v["ex2526_flag"] = ""
        self.assertEqual(hp.undecidable_text(v), "")

    def test_jump_split_flip(self):
        a = hp.jump_split([0.0, 0.0], [0.1, -0.2])
        self.assertEqual(a["n"], 2)
        self.assertAlmostEqual(a["share_d"], 0.0)
        self.assertAlmostEqual(a["share_d1"], 1.0)
        b = hp.jump_split([0.1, -0.2], [0.0, 0.0])                                         # 翻转：跳空全在 d
        self.assertAlmostEqual(b["share_d"], 1.0)
        self.assertAlmostEqual(b["share_d1"], 0.0)
        c = hp.jump_split([0.05], [0.05])                                                  # 两日各半：各 25%，交叉项 50%
        self.assertAlmostEqual(c["share_d"], 0.25)
        self.assertAlmostEqual(c["share_d1"], 0.25)
        t = hp.jump_split_text(b, 29)
        self.assertIn("d 日对数收益平方和占 J 平方和的 100.0%，d+1 日占 0.0%", t)
        self.assertNotIn("半个", t)

    def test_jump_split_matches_prices(self):
        """清单里的 J 两日拆分与价格独立重算一致（HOLD14 之外也含同业，29 只）。"""
        m = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
        close = common.load_prices("close", common.POOL)
        num_d = num_d1 = den = 0.0
        n = 0
        for tk in common.POOL:
            c = close[tk]
            for r in common.event_windows(tk).itertuples():
                if r.d < hp.SAMPLE_START or r.d1 > ASOF:
                    continue
                cp, cd, c1 = (c.get(x, np.nan) for x in (r.d_prev, r.d, r.d1))
                a, b = math.log(cd / cp), math.log(c1 / cd)
                if not (np.isfinite(a) and np.isfinite(b)):
                    continue
                num_d += a * a
                num_d1 += b * b
                den += (a + b) ** 2
                n += 1
        self.assertEqual(m["jump_split"]["n"], n)
        self.assertAlmostEqual(m["jump_split"]["share_d"], num_d / den, places=9)
        self.assertAlmostEqual(m["jump_split"]["share_d1"], num_d1 / den, places=9)

    def test_headline_sentences_name_denominator(self):
        """要点中计数句的分母写在句首，与 CSV 一致。"""
        v = _vs()
        md = (OUT / "HIST_PAYOFF.md").read_text(encoding="utf-8")
        own = v[v.basis == "本名"]
        self.assertIn(hp.raw_dn_text(own), md)
        self.assertIn(hp.basis_count_text(v), md)
        self.assertIn(hp.stratum_count_text(v), md)
        self.assertIn(hp.ex2526_own_text(v), md)
        self.assertIn(hp.ex2526_pool_text(v), md)
        self.assertIn(f"本名基准的 {len(own)} 张中，市场量高于中性历史 {int((own.edge_dn > 0).sum())} 张，"
                      f"高于原始历史（含这些名字过去的漂移）{int((own.edge_raw > 0).sum())} 张", md)
        self.assertIn(f"{len(v)} 张各按自己的基准与中性历史比较：市场量更高 {int((v.edge_basis_dn > 0).sum())} 张；"
                      f"(市场 − 中性历史) 的 95% CI 整体在 0 以上 {int((v.edge_basis_dn_ci_lo > 0).sum())} 张、"
                      f"整体在 0 以下 {int((v.edge_basis_dn_ci_hi < 0).sum())} 张。", md)


if __name__ == "__main__":
    unittest.main()
