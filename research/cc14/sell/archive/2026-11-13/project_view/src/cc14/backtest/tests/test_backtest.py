"""cc14 §13 回测（src/cc14/backtest/）的测试。

运行（项目根目录；本机没有 pytest，用 unittest）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/backtest/tests/test_backtest.py
脚本方式运行时另写运行清单 src/cc14/backtest/tests/test_run_manifest.json。

覆盖
 (1) 序列逻辑：非重叠、到期日之后的第一个戳、无选择时顺延、相位偏移、剔除交易扣年数；选约规则（U-δ、U-k、用户规则、对照规则）
 (2) 拆股剔除：识别出的拆股 / 分拆与 DATA_REPORT_prices.md §4 的 8 次一致；面板 span_split 与 (t, e] 含拆股日逐行一致、X 为空；
     策略层剔除的交易不计 X
 (3) 时点一致：把价格、利率、σ̂ 预测截断到 t（财报日与 (t, e] 股息按规格视为已知），重算 3 个决策戳的全部预测列，与面板一致
 (4) 独立重算：随机 5 行面板（含跨财报与有股息的行），用另一条代码路径（直接读 CSV、自写 β、μ4、N、n_ex、F1、闭式定价）
     重算 S、S_e、r、μ1、μ4、N、n_ex、σ̂、E[X | μ1]、P(被行权)、X
 (5) 输出：运行清单 sha256 与文件一致；报告含规格要求的原句；用语规则与 wording_checks.csv 一致
 (6) 决策戳（§13.1"第一个可用戳"）：每周至多一个决策戳且通过质检；同周排在它前面的戳都检查过且未通过；
     每笔交易之后的下一笔不早于到期日之后的第一个决策戳，其间检查过的戳都未通过；规则敏感性的数字可复算
 (7) 方向门槛：|点估计| < 0.05% 记为"≈0（符号不稳定）"，方向核对、用语判断、报告标记按同一规则
 (8) 平价失步按日期的度量与报告一致
"""
from __future__ import annotations

import csv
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
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "cc14" / "backtest"))
from cc14.model import common, core, jumps, vol  # noqa: E402
import panel as pnl  # noqa: E402
import strategies as stg  # noqa: E402

OUT = ROOT / "research" / "cc14" / "backtest"
SEED = 20260928
EPS = 0.0005                     # 0.05% of S（独立写出，与 strategies.SIGN_EPS 对照）


def _neg(v):
    if v is None or not np.isfinite(v):
        return False
    return None if abs(v) < EPS else bool(v < 0)


def _and3(*xs):
    if any(x is False for x in xs):
        return False
    return True if all(x is True for x in xs) else None


def _lab(x):
    return "是" if x is True else ("否" if x is False else "≈0（符号不稳定）")


def _panel():
    if not hasattr(_panel, "p"):
        _panel.p = pd.read_parquet(pnl.PANEL)
    return _panel.p


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ================================================================== (1) 序列
class TestSequence(unittest.TestCase):
    def setUp(self):
        self.dates = np.array(pd.date_range("2024-01-05", periods=30, freq="7D"), dtype="datetime64[ns]")

    def test_non_overlap_and_next_after_expiry(self):
        d = self.dates
        # 每戳都选一张 28 天后到期的合约：到期日恰好等于第 4 个戳，下一笔必须在其后
        choose = lambda i: {"expiry": pd.Timestamp(d[i]) + pd.Timedelta(days=28)}  # noqa: E731
        tr = stg.run_sequence(d, choose, 0)
        idx = [x["i"] for x in tr]
        self.assertEqual(idx[:3], [0, 5, 10])
        for a, b in zip(tr, tr[1:]):
            self.assertGreater(pd.Timestamp(d[b["i"]]), pd.Timestamp(a["expiry"]))

    def test_idle_when_no_pick_and_offset(self):
        d = self.dates
        choose = lambda i: None if i in (0, 1, 2, 7) else {"expiry": pd.Timestamp(d[i]) + pd.Timedelta(days=10)}  # noqa: E731
        tr = stg.run_sequence(d, choose, 0)
        self.assertEqual([x["i"] for x in tr][:4], [3, 5, 8, 10])
        tr2 = stg.run_sequence(d, choose, 4)
        self.assertEqual(tr2[0]["i"], 4)
        self.assertEqual(stg.run_sequence(d, choose, len(d)), [])

    def test_expiry_past_last_stamp_stops(self):
        d = self.dates
        choose = lambda i: {"expiry": pd.Timestamp(d[-1]) + pd.Timedelta(days=5)}  # noqa: E731
        self.assertEqual(len(stg.run_sequence(d, choose, 0)), 1)

    def test_excluded_trade_years(self):
        q = stg.quarter_code(pd.DatetimeIndex(["2024-01-15", "2024-04-15"]))
        qs = np.unique(q)
        span = {"t_start": pd.Timestamp("2024-01-01"), "t_end": pd.Timestamp("2024-07-01")}
        tr = [{"t": pd.Timestamp("2024-01-10"), "expiry": pd.Timestamp("2024-02-09"), "excluded": False,
               "x_pct": 0.01, "x_dn_pct": 0.02},
              {"t": pd.Timestamp("2024-03-15"), "expiry": pd.Timestamp("2024-04-14"), "excluded": True,
               "x_pct": np.nan, "x_dn_pct": np.nan}]
        a = stg.quarter_arrays(tr, span, qs)
        full = (pd.Timestamp("2024-07-01") - pd.Timestamp("2024-01-01")).days / stg.YEAR
        excl = (pd.Timestamp("2024-04-14") - pd.Timestamp("2024-03-15")).days / stg.YEAR
        self.assertAlmostEqual(float(a["yrs"].sum()), full - excl, places=12)
        self.assertEqual(float(a["cnt"].sum()), 1.0)
        self.assertAlmostEqual(float(a["sx"].sum()), 0.01)
        self.assertEqual(float(a["n_excl"].sum()), 1.0)

    def test_pick_rules(self):
        df = pd.DataFrame({"dte": [28, 35, 35, 42, 35], "delta": [0.20, 0.26, 0.17, 0.20, 0.10],
                           "moneyness": [0.05, 0.04, 0.12, 0.10, 0.20], "strike": [105, 104, 112, 110, 120],
                           "S": 100.0, "ann_bid_yield": [0.30, 0.40, 0.25, 0.20, 0.10],
                           "ex_mu1_sel": [0.1, -0.1, 0.2, 0.3, 0.05], "p_assign_mu1_sel": [0.3, 0.3, 0.2, 0.2, 0.1]})
        ud = next(s for s in stg.STRATEGIES if s["name"] == "U-δ0.20")
        self.assertEqual(stg.pick(df, ud), 2)        # DTE 35 中 |δ−0.2|：0.06（超容差）与 0.03 → 行 2
        uk = next(s for s in stg.STRATEGIES if s["name"] == "U-k10")
        self.assertEqual(stg.pick(df, uk), 2)        # DTE 35 中 moneyness 在 [7.5%, 12.5%]：行 2
        mu = next(s for s in stg.STRATEGIES if s["name"] == "M-μ1[sel]")
        self.assertEqual(stg.pick(df, mu), 0)        # E>0 中年化 bid 收益率最高：行 0（0.30）

    def test_pick_rules_exact(self):
        df = pd.DataFrame({"dte": [28, 35, 35, 42], "delta": [0.20, 0.26, 0.17, 0.20],
                           "moneyness": [0.05, 0.04, 0.12, 0.10], "strike": [105, 104, 112, 110], "S": 100.0,
                           "ann_bid_yield": [0.30, 0.40, 0.25, 0.20], "ex_mu1_sel": [0.1, -0.1, 0.2, 0.3],
                           "p_assign_mu1_sel": [0.3, 0.3, 0.2, 0.2]})
        mx = next(s for s in stg.STRATEGIES if s["name"] == "M-maxE[sel]")
        annE = df.ex_mu1_sel / df.S * 365 / df.dte
        self.assertEqual(stg.pick(df, mx), int(annE.where(df.ex_mu1_sel > 0).idxmax()))
        none = df.assign(ex_mu1_sel=-1.0)
        self.assertIsNone(stg.pick(none, next(s for s in stg.STRATEGIES if s["name"] == "M-μ1[sel]")))


# ================================================================== (2) 拆股
class TestSplits(unittest.TestCase):
    def test_split_list_matches_data_report(self):
        md = (ROOT / "research" / "cc14" / "data" / "DATA_REPORT_prices.md").read_text(encoding="utf-8")
        sec = md.split("## 4.")[1].split("\n\n残差")[0]
        rows = [l for l in sec.splitlines() if l.startswith("| ") and not l.startswith("| 代码") and "---" not in l]
        want = sorted((r.split("|")[1].strip(), r.split("|")[2].strip()[:10]) for r in rows)
        got = sorted((r.ticker, str(pd.Timestamp(r.date).date()))
                     for tk in pnl.NAMES for r in pnl.split_events(tk).itertuples())
        self.assertEqual(len(want), 8)
        self.assertEqual(got, want)

    def test_panel_span_flag(self):
        p = _panel()
        es = pd.to_datetime(p.e_session)
        exp = np.zeros(len(p), bool)
        for tk in p.ticker.unique():
            for d in pnl.split_events(tk).date:
                exp |= ((p.ticker == tk) & (p.t < d) & (es >= d)).values
        self.assertTrue(np.array_equal(exp, p.span_split.values.astype(bool)))
        self.assertTrue(p.loc[p.span_split, "X"].isna().all())
        self.assertTrue(p.loc[p.span_split, "X_dn"].isna().all())
        self.assertGreater(int(p.span_split.sum()), 0)

    def test_excluded_trades_not_counted(self):
        tr = pd.read_parquet(pnl.OUT_DATA / "trades.parquet")
        ex = tr[tr.excluded]
        self.assertGreater(len(ex), 0)
        self.assertTrue(ex.X.isna().all())
        # 单名指标里的每笔均值只用未剔除交易：以 M-μ1[sel]、NVDA、全期核对
        m = pd.read_csv(OUT / "metrics_by_name.csv")
        r = m[(m.strategy == "M-μ1[sel]") & (m.ticker == "NVDA") & (m.period == "all")].iloc[0]
        v = tr[(tr.strategy == "M-μ1[sel]") & (tr.ticker == "NVDA") & ~tr.excluded]
        self.assertAlmostEqual(r.n_trades_per_offset, len(v) / stg.N_OFFSETS, places=9)
        self.assertAlmostEqual(r.mean_x_pct, v.x_pct.sum() / len(v), places=9)


# ================================================================== (3) 时点一致
PIT_COLS = [f"{c}_{s}" for s in pnl.SIGMAS for c in ("ex_mu1", "ex_mu4", "ex_mu2", "mu_star", "p_assign_mu1",
                                                     "p_assign_mu4", "p_assign_mu2")] + \
    ["N", "n_ex", "cross", "n_events", "jump_scale", "h_sigma", "sigma_sel", "sigma_F1", "div_sum", "T", "mu2"]


class TestPointInTime(unittest.TestCase):
    def _truncated(self, t):
        full_px = common._prices_long()
        full_r = common._dtb3()
        full_fc = vol.load_forecasts()
        tpx = full_px[full_px.date <= t].reset_index(drop=True)
        tr = full_r[full_r.index <= t]
        tfc = full_fc[full_fc.date <= t].reset_index(drop=True)
        return (full_px, full_r, full_fc), (tpx, tr, tfc)

    def _clear(self):
        for f in (jumps.all_events, jumps._pool_state, jumps._jump_params, vol._fc_index, pnl.price_frame,
                  pnl.sigma_frame):
            f.cache_clear()
        pnl._BETA_CACHE.clear()

    def _pick_stamps(self):
        p = _panel()
        rng = np.random.default_rng(SEED)
        out = []
        for cond in (p.cross & (p.ticker == "INTC"), (p.div_sum > 0) & (p.ticker == "AVGO"),
                     (p.ticker == "MU") & (p.t < "2022-01-01")):
            keys = p[cond][["ticker", "t"]].drop_duplicates()
            out.append(tuple(keys.iloc[int(rng.integers(len(keys)))]))
        return out

    def test_predictions_unchanged_when_future_removed(self):
        p = _panel()
        orig_px, orig_r, orig_fc = common._prices_long, common._dtb3, vol.load_forecasts
        try:
            for tk, t in self._pick_stamps():
                t = pd.Timestamp(t)
                rows = p[(p.ticker == tk) & (p.t == t)].reset_index(drop=True)
                (fpx, fr, ffc), (tpx, tr, tfc) = self._truncated(t)
                common._prices_long = lambda tpx=tpx: tpx
                common._dtb3 = lambda tr=tr: tr
                vol.load_forecasts = lambda tfc=tfc: tfc
                self._clear()
                self.assertEqual(pnl.price_frame(tk).index.max(), t)
                inp = pnl.stamp_inputs(tk, t)
                inp["S"] = float(pnl.price_frame(tk).close_raw.loc[t])
                cand = rows[["expiry", "strike", "bid", "ask"]].copy()
                pred = pnl.predict(tk, t, cand, inp, None)
                for k in ("r", "mu1", "mu4", "beta_raw"):
                    self.assertAlmostEqual(inp[k], float(rows[k].iloc[0]), places=12, msg=f"{tk} {t.date()} {k}")
                self.assertAlmostEqual(inp["S"], float(rows.S.iloc[0]), places=12)
                for c in PIT_COLS:
                    a = pred[c].to_numpy(float)
                    b = rows[c].to_numpy(float)
                    self.assertTrue(np.allclose(a, b, rtol=1e-10, atol=1e-12, equal_nan=True), msg=f"{tk} {t.date()} {c}")
                common._prices_long, common._dtb3, vol.load_forecasts = orig_px, orig_r, orig_fc
                self._clear()
        finally:
            common._prices_long, common._dtb3, vol.load_forecasts = orig_px, orig_r, orig_fc
            self._clear()


# ================================================================== (4) 独立重算
def _sessions_indep() -> pd.DatetimeIndex:
    rows = list(csv.DictReader(open(common.CC / "trading_calendar.csv", encoding="utf-8")))
    return pd.DatetimeIndex(sorted(pd.Timestamp(r["date"]) for r in rows if r["is_session"] == "1"))


def _prices_indep(tk: str) -> pd.DataFrame:
    df = pd.read_csv(common.CC / "prices_daily.csv", usecols=["date", "ticker", "close_raw", "adj_close"])
    df = df[df.ticker.isin([tk, "SPY"])]
    df["date"] = pd.to_datetime(df.date)
    return df.pivot(index="date", columns="ticker")


def _earn_windows_indep(tk: str, ses: pd.DatetimeIndex) -> list[tuple]:
    out = []
    for r in csv.DictReader(open(common.CC / "earnings_dates.csv", encoding="utf-8")):
        if r["ticker"] != tk:
            continue
        a = pd.Timestamp(r["date"])
        i = ses.searchsorted(a, side="left")
        if 0 < i < len(ses) - 1:
            out.append((ses[i], ses[i + 1]))
    return sorted(set(out))


class TestIndependentReproduction(unittest.TestCase):
    def _rows(self):
        p = _panel()
        p = p[p.X.notna()]
        rng = np.random.default_rng(SEED + 1)
        pick = [p.index[int(rng.integers(len(p)))] for _ in range(3)]
        cr = p[p.cross & (p.n_events == 1)]
        dv = p[p.div_sum > 0]
        pick.append(cr.index[int(rng.integers(len(cr)))])
        pick.append(dv.index[int(rng.integers(len(dv)))])
        return p.loc[pick]

    def test_five_rows(self):
        ses = _sessions_indep()
        dtb = pd.read_csv(common.DATA / "aux" / "dtb3_daily.csv", parse_dates=["date"]).set_index("date").rate_pct.sort_index()
        fc = pd.read_parquet(vol.FORECAST_CACHE)
        divs = pd.read_csv(common.CC / "dividends.csv", parse_dates=["ex_date"])
        for _, row in self._rows().iterrows():
            tk, t, e, K = row.ticker, pd.Timestamp(row.t), pd.Timestamp(row.expiry), float(row.strike)
            msg = f"{tk} {t.date()} {e.date()} K{K:g}"
            # 链文件：stamp → t（≤ 戳日的最后交易日）与报价
            stamp = pd.Timestamp(row.stamp)
            self.assertEqual(ses[ses.searchsorted(stamp, side="right") - 1], t, msg)
            tree = pnl.TREE_CC14 if tk in pnl.HOLD_CAL else pnl.TREE_CANON
            q = [r for r in csv.DictReader(open(tree / tk / f"{stamp.date()}.csv", encoding="utf-8"))
                 if r["option_type"].upper().startswith("C") and pd.Timestamp(r["expiry"]) == e
                 and abs(float(r["strike"]) - K) < 1e-9]
            self.assertEqual(len(q), 1, msg)
            bid, ask = float(q[0]["bid"]), float(q[0]["ask"])
            self.assertAlmostEqual(bid, row.bid, places=9, msg=msg)
            self.assertLessEqual((ask - bid) / ((ask + bid) / 2), 0.15 + 1e-12, msg)
            # 价格
            px = _prices_indep(tk)
            S = float(px[("close_raw", tk)].loc[t])
            e_ses = ses[ses.searchsorted(e, side="right") - 1]
            S_e = float(px[("close_raw", tk)].loc[e_ses])
            self.assertAlmostEqual(S, row.S, places=9, msg=msg)
            self.assertAlmostEqual(S_e, row.S_e, places=9, msg=msg)
            # r
            d = float(dtb[dtb.index <= t].iloc[-1])
            r = -math.log(1 - d / 100 * 91 / 360) * 365 / 91
            self.assertAlmostEqual(r, row.r, places=12, msg=msg)
            # β：W-FRI 最后价，104 周对数收益 OLS
            adj = px["adj_close"][[tk, "SPY"]]
            adj = adj[adj.index <= t].dropna()
            w = adj.resample("W-FRI").last().dropna()
            lr = np.log(w).diff().dropna().tail(104)
            beta = np.polyfit(lr["SPY"].values, lr[tk].values, 1)[0]
            self.assertAlmostEqual(beta, row.beta_raw, places=9, msg=msg)
            mu1 = r + 0.05 * min(max(beta, 0.8), 2.0)
            self.assertAlmostEqual(mu1, row.mu1, places=9, msg=msg)
            a = adj[tk].values[-253:]
            l = np.diff(np.log(a))
            mu4 = math.log(a[-1] / a[0]) * 252 / 252 + 0.5 * 252 * float(np.mean(l ** 2))
            self.assertAlmostEqual(mu4, row.mu4, places=9, msg=msg)
            # N、n_ex、cross（§5 两日窗）
            N = int(((ses > t) & (ses <= e)).sum())
            wins = _earn_windows_indep(tk, ses)
            n_ex = sum(int(t < d0 <= e) + int(t < d1 <= e) for d0, d1 in wins if d1 > t and d0 <= e)
            cross = any(t < d1 <= e for d0, d1 in wins)
            self.assertEqual((N, n_ex, cross), (int(row.N), int(row.n_ex), bool(row.cross)), msg)
            # σ̂：h 网格与 21/42 映射，vol_forecasts 中 date ≤ t 的最近一行
            n_eff = N - n_ex
            grid = np.arange(10, 55, 5)
            h = int(grid[np.argmin(np.abs(grid - n_eff))])
            hs = 21 if h <= 30 else 42
            f = fc[(fc.ticker == tk) & (fc.h == hs) & (fc.date <= t)].sort_values("date").iloc[-1]
            sig, sigF1 = math.sqrt(f[vol.selected_method()]), math.sqrt(f["F1"])
            self.assertAlmostEqual(sig, row.sigma_sel, places=12, msg=msg)
            self.assertAlmostEqual(sigF1, row.sigma_F1, places=12, msg=msg)
            # F1 自己从价格重算：扩散样本（剔除财报 d、d+1 与 WDC 分拆日）的最近 20、63 个 r² 均值
            adjf = pd.read_csv(common.CC / "prices_daily.csv", usecols=["date", "ticker", "adj_close"])
            adjf = adjf[adjf.ticker == tk].assign(date=lambda x: pd.to_datetime(x.date)).set_index("date").adj_close
            adjf = adjf[adjf.index >= common.first_valid(tk)]
            rr = np.log(adjf).diff()
            excl = {d for w_ in wins for d in w_} | set(common.EXTRA_EXCLUDED.get(tk, []))
            rr = rr[(rr.index >= pd.Timestamp("2018-01-01")) & (rr.index <= f.date) & ~rr.index.isin(excl)].dropna()
            rv20 = 252 * float(np.mean(rr.values[-20:] ** 2))
            rv63 = 252 * float(np.mean(rr.values[-63:] ** 2))
            self.assertAlmostEqual(0.5 * (math.sqrt(rv20) + math.sqrt(rv63)), sigF1, places=8, msg=msg)
            # 股息（实际金额）
            ratio = float(pd.read_csv(common.CC / "prices_daily.csv").query("ticker == @tk and date == @t.strftime('%Y-%m-%d')")
                          .eval("close_raw / close").iloc[0])
            dd = divs[(divs.ticker == tk) & (divs.ex_date > t) & (divs.ex_date <= e)]
            D = dd.amount.values * ratio
            tau = (dd.ex_date - t).dt.days.values / 365.0
            self.assertAlmostEqual(float(D.sum()), row.div_sum, places=10, msg=msg)
            # 闭式模型 A：E[X | μ1]、P(S_T > K)
            T = (e - t).days / 365.0
            V = sig ** 2 * (N - n_ex) / 252.0
            F = S * math.exp(mu1 * T) - float(np.sum(D * np.exp(mu1 * (T - tau))))
            if cross:
                jp = jumps.jump_params(tk, t)
                U, w8 = jp.shape.nodes, jp.shape.weights
                s = jp.s
                self.assertAlmostEqual(s, row.jump_scale, places=12, msg=msg)
                cJ = math.log(float(np.sum(w8 * np.exp(s * U))))
                Js = s * U - cJ
            else:
                Js, w8 = np.array([0.0]), np.array([1.0])
            Fj = F * np.exp(Js)
            d1 = (np.log(Fj / K) + 0.5 * V) / math.sqrt(V)
            d2 = d1 - math.sqrt(V)
            C = float(np.sum(w8 * (Fj * norm.cdf(d1) - K * norm.cdf(d2))))
            Pa = float(np.sum(w8 * norm.cdf(d2)))
            ex = bid * math.exp(r * T) - 0.01 - C - (0.005 + 0.0001 * S) * Pa
            self.assertAlmostEqual(ex, row.ex_mu1_sel, places=8, msg=msg)
            self.assertAlmostEqual(Pa, row.p_assign_mu1_sel, places=9, msg=msg)
            # 已实现 X（R1 收盘）
            X = bid * math.exp(r * T) - 0.01 - max(S_e - K, 0.0) - (0.005 + 0.0001 * S_e) * (S_e > K)
            self.assertAlmostEqual(X, row.X, places=10, msg=msg)


# ================================================================== (5) 输出
class TestOutputs(unittest.TestCase):
    def test_manifests(self):
        for f in ("run_manifest_panel.json", "run_manifest_strategies.json", "run_manifest_report.json"):
            m = json.loads((OUT / f).read_text(encoding="utf-8"))
            for k, v in m["outputs"].items():
                self.assertEqual(sha256(ROOT / k), v, msg=f"{f}: {k}")
            self.assertTrue(m.get("inputs_sha256"), msg=f)

    def test_input_listing(self):
        lst = pd.read_csv(pnl.OUT_DATA / "input_files.csv")
        rng = np.random.default_rng(SEED)
        for i in rng.integers(0, len(lst), 5):
            self.assertEqual(sha256(ROOT / lst.path.iloc[int(i)]), lst.sha256.iloc[int(i)])

    def test_report_required_sentences(self):
        import report as rp
        md = (OUT / "BACKTEST.md").read_text(encoding="utf-8")
        for s in (rp.CAVEAT_53_70, stg.STRATEGY_NOTE["M-μ2g15"], "事后诊断，不可实现", "未检验容量", rp.SELECTION_LOOKAHEAD,
                  "ENTG 只从", "MRVL 只列出", "无历史期权数据"):
            self.assertIn(s, md)

    def test_wording_rules_literal(self):
        import report as rp
        md = (OUT / "BACKTEST.md").read_text(encoding="utf-8")
        wd = pd.read_csv(OUT / "wording_checks.csv")
        pl = pd.read_csv(OUT / "metrics_pooled.csv").set_index(["strategy", "group", "period"])
        self.assertEqual(set(wd.period), set(stg.PERIOD_KEYS))
        for r in wd.itertuples():
            h = pl.loc[(r.strategy, "持仓组", r.period)]
            c = pl.loc[(r.strategy, "对照组", r.period)] if (r.strategy, "对照组", r.period) in pl.index else None
            self.assertAlmostEqual(r.hold_xbar_dn, h.mean_x_dn_pct, places=12)
            cx = c.mean_x_pct if c is not None else np.nan
            e1 = _and3(_neg(h.mean_x_dn_pct), _neg(cx))
            e2 = _and3(_neg(h.mean_x_pct), _and3(_neg(h.drift_part), bool(abs(h.drift_part) > abs(h.mean_x_dn_pct))))
            self.assertEqual(bool(r.may_write_insufficient_compensation), e1 is True, r.strategy)
            self.assertEqual(r.may_write_insufficient_compensation_label, _lab(e1), r.strategy)
            self.assertEqual(bool(r.may_write_drift_sentence), e2 is True, r.strategy)
            self.assertEqual(r.may_write_drift_sentence_label, _lab(e2), r.strategy)
            self.assertEqual(bool(r.hold_xbar_negative), _neg(h.mean_x_pct) is True)
        # 全期与剔除 2025–26 的比较列：两端都是确定结论且不同才算相反
        for rule in stg.WORDING_RULES:
            piv = wd.pivot(index="strategy", columns="period", values=f"{rule}_label")
            for r in wd.itertuples():
                a, b = piv.loc[r.strategy, "all"], piv.loc[r.strategy, "ex2526"]
                exp = a in ("是", "否") and b in ("是", "否") and a != b
                self.assertEqual(bool(getattr(r, f"{rule}_differs_ex2526")), exp, (r.strategy, rule))
        wa = wd[wd.period == "all"].set_index("strategy")
        wx = wd[wd.period == "ex2526"].set_index("strategy")
        # 报告中写出这两句的行，必须来自允许的策略与分段
        seen = 0
        for line in md.splitlines():
            if not line.startswith("- ") or "：全期，" not in line:
                continue
            s = line[2:].split("：")[0].replace(f"[{vol.selected_method()}]", "[sel]")
            if s not in wa.index:
                continue
            seen += 1
            body = line.split("：全期，", 1)[1]
            full, _, ex = body.partition("剔除 2025–26：")
            self.assertTrue(ex, line)
            for part, r in ((full, wa.loc[s]), (ex, wx.loc[s])):
                self.assertEqual(f"可以写“{rp.PHRASE_INSUFFICIENT}”" in part, bool(r.may_write_insufficient_compensation), line)
                self.assertEqual(part.startswith(rp.PHRASE_DRIFT), bool(r.may_write_drift_sentence), line)
            differs = bool(wa.loc[s, "may_write_insufficient_compensation_differs_ex2526"]
                           or wa.loc[s, "may_write_drift_sentence_differs_ex2526"])
            self.assertEqual("判断与全期相反" in ex, differs, line)
        self.assertEqual(seen, len(wa))
        # 要点与 §6 合计中的剔除后计数
        n1x, n2x = int(wx.may_write_insufficient_compensation.sum()), int(wx.may_write_drift_sentence.sum())
        n1, n2 = int(wa.may_write_insufficient_compensation.sum()), int(wa.may_write_drift_sentence.sum())
        self.assertIn(f"剔除 2025–26 后，前者{rp.count_phrase(n1x, n1)} {n1x} / {len(wx)} 个", md)
        self.assertIn(f"后者{rp.count_phrase(n2x, n2)} {n2x} / {len(wx)} 个", md)

    def test_direction_flags(self):
        """方向每格判断一次，依据每笔均值 X̄（metric = mean_x_pct 行的 full / ex2526），两个 metric 行结论相同。"""
        d = pd.read_csv(OUT / "direction_checks.csv")
        key = ["level", "strategy", "who"]
        x = d[d.metric == "mean_x_pct"].set_index(key)[["full", "ex2526"]].rename(columns={"full": "xf", "ex2526": "xe"})
        d = d.join(x, on=key)
        self.assertTrue((d.sign_basis == "mean_x_pct").all())
        np.testing.assert_allclose(d.ref_full.values, d.xf.values, equal_nan=True)
        np.testing.assert_allclose(d.ref_ex2526.values, d.xe.values, equal_nan=True)
        fin = d.xf.notna() & d.xe.notna()
        small = (d.xf.abs() < EPS) | (d.xe.abs() < EPS)
        exp = fin & ~small & (np.sign(d.xf) != np.sign(d.xe))
        self.assertTrue((exp.values == d.opposite.values).all())
        self.assertTrue(((fin & small).values == d.unstable.values).all())
        # 年化超额与 X̄ 同号（同一分子 Σ X/S，分母为正）
        a = d[d.metric == "ann_excess"]
        nz = a.full.notna() & a.xf.notna() & (a.xf != 0)
        self.assertTrue((np.sign(a.full[nz]) == np.sign(a.xf[nz])).all())
        nz = a.ex2526.notna() & a.xe.notna() & (a.xe != 0)
        self.assertTrue((np.sign(a.ex2526[nz]) == np.sign(a.xe[nz])).all())
        # 两个 metric 行的结论一致
        v = d.pivot_table(index=key, columns="metric", values="verdict", aggfunc="first")
        self.assertTrue((v["ann_excess"].fillna("") == v["mean_x_pct"].fillna("")).all())
        # 没有"年化判相反而 X̄ 记为 ≈0"的格
        ev = pd.read_csv(OUT / "evidence.csv")
        self.assertFalse((ev.flip_ex2526.fillna(False).astype(bool) & ev.dir_ex2526.eq(stg.UNSTABLE)).any())
        self.assertTrue((d.verdict.fillna("")[d.unstable] == stg.UNSTABLE).all())
        self.assertGreater(int(d.unstable.sum()), 0)
        md = (OUT / "BACKTEST.md").read_text(encoding="utf-8")
        n = int((d.opposite & (d.level == "合并组") & (d.metric == "ann_excess")).sum())
        self.assertIn(f"合并组 {n} 个", md)


class TestReportDerived(unittest.TestCase):
    """报告中与数据有关的措辞来自数据：漏斗列与策略全集一致；分段覆盖由首末决策戳推出。"""

    def test_funnel_flags_match_universe(self):
        st_ = pd.read_parquet(pnl.STAMPS)
        pan = pd.read_parquet(pnl.PANEL)
        ok = st_[st_.qc.isin(["ok", "parity_na"]) & (st_.t <= stg.CUTOFF) & st_.ticker.isin(pnl.HOLD_A)]
        pan = pan[(pan.t <= stg.CUTOFF) & pan.ticker.isin(pnl.HOLD_A)]
        for st in [x for x in stg.STRATEGIES if x["kind"] in ("udelta", "uk")]:
            self.assertIn(st["name"], pnl.U_NAMES)
            u = {k: bool(stg.universe(g, st).any()) for k, g in pan.groupby(["ticker", "t"])}
            col = ok[f"fu_{st['name']}_spread"].astype(bool)
            for (tk, t), got in zip(zip(ok.ticker, ok.t), col):
                self.assertEqual(bool(got), u.get((tk, t), False), (st["name"], tk, t))
            for a, b in zip(pnl.FUNNEL_STEPS, pnl.FUNNEL_STEPS[1:]):   # 漏斗单调
                self.assertTrue((ok[f"fu_{st['name']}_{a}"].astype(bool) >= ok[f"fu_{st['name']}_{b}"].astype(bool)).all())

    def test_periods_covered(self):
        import report as rp
        self.assertEqual(rp.periods_covered("2025-04-04", "2026-08-03"), ["P3"])
        self.assertEqual(rp.periods_covered("2019-05-10", "2020-11-30"), ["P1"])
        self.assertEqual(rp.periods_covered("2022-07-01", "2026-08-03"), ["P1", "P2", "P3"])
        self.assertEqual(rp.count_phrase(3, 14), "只有")
        self.assertEqual(rp.count_phrase(14, 14), "仍为")

    def test_no_hardcoded_period_claims(self):
        src = (HERE.parent / "report.py").read_text(encoding="utf-8")
        for bad in ("只覆盖 2025–26 段", "只贡献 2019–2020", "2026 年明显偏高", "（7 个季度）",
                    "主要是价差 ≤ 15% 与 bid ≥ 0.05 的过滤", "TSM 链只到 2020-11", "FORM、MXL、ENTG 的交易很少"):
            self.assertNotIn(bad, src)


class TestCISuppression(unittest.TestCase):
    """块数 < BLOCKS_MIN 不报 CI：CSV 中 *_lo / *_hi 必须为空，证据等级不得据此判“CI 不含 0”。"""

    def test_suppress_ci_unit(self):
        row = {"ann_excess": 0.1, "ann_excess_lo": -0.2, "ann_excess_hi": 0.3, "fund_bp_lo": 1.0, "fund_bp_hi": 2.0,
               "fund_bp_sum_lo": 1.0, "fund_bp_sum_hi": 2.0}
        r = stg.suppress_ci(dict(row), stg.BLOCKS_MIN)
        self.assertEqual(r["ci_flag"], "")
        self.assertEqual(r["ann_excess_lo"], -0.2)
        r = stg.suppress_ci(dict(row), stg.BLOCKS_MIN - 1)
        self.assertTrue(r["ci_flag"])
        self.assertEqual(r["ann_excess"], 0.1)
        for k in row:
            if k.endswith("_lo") or k.endswith("_hi"):
                self.assertTrue(np.isnan(r[k]), k)

    def test_no_ci_below_min_blocks_in_csv(self):
        for f in ("metrics_by_name.csv", "metrics_pooled.csv"):
            m = pd.read_csv(OUT / f, keep_default_na=True)
            self.assertIn("ci_flag", m.columns, f)
            self.assertIn("sample_flag", m.columns, f)
            ci_cols = [c for c in m.columns if c.endswith("_lo") or c.endswith("_hi")]
            self.assertTrue(ci_cols)
            low = m.n_blocks < stg.BLOCKS_MIN
            self.assertTrue(low.any(), f)                         # 2025–26 段必然 < 8 块
            self.assertTrue(m.loc[low, ci_cols].isna().all().all(), f)
            self.assertTrue(m.loc[low, "ci_flag"].fillna("").astype(str).str.len().gt(0).all(), f)
            self.assertTrue(m.loc[~low, "ci_flag"].fillna("").eq("").all(), f)

    def test_evidence_requires_ci(self):
        ev = pd.read_csv(OUT / "evidence.csv")
        by = pd.read_csv(OUT / "metrics_by_name.csv").set_index(["strategy", "ticker", "period"])
        for r in ev[ev.grade.astype(str).str.contains("CI 不含 0")].itertuples():
            b = by.loc[(r.strategy, r.ticker, "all")]
            self.assertTrue(pd.isna(b.ci_flag) or b.ci_flag == "", (r.ticker, r.strategy))
            self.assertGreaterEqual(b.n_blocks, stg.BLOCKS_MIN)


class TestFlipMarkers(unittest.TestCase):
    """§13.0.1：报告表中显示的每个全期年化超额格，方向与剔除 2025–26 相反时必须带 ‡，不相反的不得带。"""

    @classmethod
    def setUpClass(cls):
        import report as rp
        cls.rp = rp
        cls.md = (OUT / "BACKTEST.md").read_text(encoding="utf-8")
        cls.flips = rp.flip_set(pd.read_csv(OUT / "direction_checks.csv"))
        cls.sel = vol.selected_method()

    def section(self, head):
        lines = self.md.splitlines()
        i = next(k for k, l in enumerate(lines) if l.startswith(head))
        out = []
        for l in lines[i + 1:]:
            if l.startswith("#"):
                break
            out.append(l)
        return out

    def rows(self, head):
        """该节第一张表的数据行（§4.1 之后还有一张分段表，不含全期格）。"""
        tab, started = [], False
        for l in self.section(head):
            if l.startswith("|"):
                started = True
                if not l.startswith("|---"):
                    tab.append([c.strip() for c in l.strip("|").split("|")])
            elif started:
                break
        return tab[1:]

    def unsel(self, s):
        return s.replace("†", "").replace(f"[{self.sel}]", "[sel]")

    def block(self, head, stop):
        lines = self.md.splitlines()
        i = next(k for k, l in enumerate(lines) if l.startswith(head))
        j = next(k for k in range(i + 1, len(lines)) if lines[k].startswith(stop))
        return lines[i + 1:j]

    def test_section_6_xbar(self):
        """§6 中 ‡ 恰好出现在 mean_x_pct 方向相反的 X̄ 格（持仓组、对照组全期），其余位置只有图例一行。"""
        fx = self.rp.flip_set(pd.read_csv(OUT / "direction_checks.csv"), "mean_x_pct")
        sec = self.block("## 6.", "## 7.")
        tab = [l for l in sec if l.startswith("| ") and not l.startswith("| 策略")]
        n_rows, n_marks = 0, 0
        for l in tab:
            r = [c.strip() for c in l.strip("|").split("|")]
            s = self.unsel(r[0])
            if len(r) != 13:          # §6.2 的分段表
                self.assertNotIn(self.rp.FLIP, l)
                continue
            n_rows += 1
            self.assertEqual(self.rp.FLIP in r[1], ("合并组", s, "持仓组") in fx, (s, r[1]))
            self.assertEqual(self.rp.FLIP in r[8], ("合并组", s, "对照组") in fx, (s, r[8]))
            for k, c in enumerate(r):
                if k not in (1, 8):
                    self.assertNotIn(self.rp.FLIP, c, (s, k))
            n_marks += (self.rp.FLIP in r[1]) + (self.rp.FLIP in r[8])
        self.assertGreater(n_rows, 0)
        exp = sum(1 for (lv, _, who) in fx if lv == "合并组" and who in ("持仓组", "对照组"))
        self.assertEqual(n_marks, exp)
        outside = [l for l in sec if self.rp.FLIP in l and not l.startswith("|")]
        self.assertEqual(len(outside), 1)
        self.assertTrue(outside[0].startswith(self.rp.FLIP + " ="))

    def test_section_8_evidence(self):
        """§8 的 ‡ 恰好等于 evidence.csv 的 flip_ex2526，且与 direction_checks（名字、ann_excess）一致。"""
        ev = pd.read_csv(OUT / "evidence.csv")
        for c in ("flip_ex2526", "ann_full", "ann_ex2526"):
            self.assertIn(c, ev.columns)
        for r in ev[ev.strategy.notna()].itertuples():
            self.assertEqual(bool(r.flip_ex2526), ("名字", r.strategy, r.ticker) in self.flips, (r.ticker, r.strategy))
        sec = self.block("## 8.", "## 9.")
        head = [c.strip() for c in next(l for l in sec if l.startswith("| 名字")).strip("|").split("|")]
        strs = [self.unsel(h) for h in head[1:-1]]
        marks = set()
        for l in sec:
            if not l.startswith("| ") or l.startswith("| 名字"):
                continue
            r = [c.strip() for c in l.strip("|").split("|")]
            for s, cell in zip(strs, r[1:-1]):
                if self.rp.FLIP in cell:
                    marks.add((r[0], s))
        exp = {(r.ticker, r.strategy) for r in ev.itertuples() if bool(r.flip_ex2526)}
        self.assertEqual(marks, exp)
        self.assertGreater(len(exp), 0)

    def test_section_4_3(self):
        head = [c.strip() for c in next(l for l in self.section("### 4.3") if l.startswith("| 名字")).strip("|").split("|")]
        strs = [self.unsel(h) for h in head[1:]]
        n = 0
        for r in self.rows("### 4.3"):
            tk = r[0]
            for s, cell in zip(strs, r[1:]):
                self.assertEqual(self.rp.FLIP in cell, ("名字", s, tk) in self.flips, (tk, s, cell))
                n += ("名字", s, tk) in self.flips
        self.assertGreater(n, 0)

    def test_section_4_2_and_4_1(self):
        for head, col in (("### 4.2", 2), ("### 4.1", 2)):
            k = 0
            for r in self.rows(head):
                if len(r) < 4 or r[0] not in pnl.NAMES:
                    continue
                tk, s = r[0], self.unsel(r[1])
                self.assertEqual(self.rp.FLIP in r[col], ("名字", s, tk) in self.flips, (head, tk, s, r[col]))
                k += 1
            self.assertGreater(k, 0, head)

    def test_section_3_pooled(self):
        for sub in ("### 3.1", "### 3.2", "### 3.3"):
            g = {"### 3.1": "A层", "### 3.2": "持仓组", "### 3.3": "对照组"}[sub]
            for r in self.rows(sub):
                s = self.unsel(r[0])
                self.assertEqual(self.rp.FLIP in r[4], ("合并组", s, g) in self.flips, (g, s, r[4]))
                for c in r[1:4]:
                    self.assertNotIn(self.rp.FLIP, c)


# ================================================================== (6) 决策戳规则
class TestDecisionRule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.st = pd.read_parquet(pnl.STAMPS)
        cls.tr = pd.read_parquet(pnl.OUT_DATA / "trades.parquet")

    def test_one_decision_per_week_and_passes_qc(self):
        st = self.st
        dec = st[st.decision]
        self.assertTrue(dec.qc.isin(["ok", "parity_na"]).all())
        self.assertEqual(int(dec.duplicated(["ticker", "week"]).sum()), 0)
        self.assertTrue(st[~st.decision].qc.isin(["parity_fail", "no_price"]).all())
        # 同周：决策戳之前的戳都检查过（week_rank 连续从 0 起）且未通过；之后没有检查
        for (tk, wk), g in st.groupby(["ticker", "week"]):
            g = g.sort_values("week_rank")
            self.assertEqual(list(g.week_rank), list(range(len(g))), (tk, wk))
            if g.decision.any():
                self.assertTrue(bool(g.decision.iloc[-1]), (tk, wk))
                self.assertEqual(int(g.decision.sum()), 1, (tk, wk))

    def test_all_usable_stamps_checked_when_week_has_no_decision(self):
        st = self.st
        nod = st.groupby(["ticker", "week"]).decision.any()
        nod = nod[~nod]
        self.assertGreater(len(nod), 0)
        for tk in nod.index.get_level_values(0).unique()[:6]:
            cs = pnl.candidate_stamps(tk)
            for wk in nod.loc[tk].index:
                n_usable = int((cs.week == wk).sum())
                n_checked = int(((st.ticker == tk) & (st.week == wk)).sum())
                self.assertEqual(n_checked, n_usable, (tk, wk))

    def test_fallback_is_first_passing_stamp_in_week(self):
        """独立重算：对若干周首戳不合格的周，用 candidate_stamps 逐个重做平价质检，第一个通过者 = 决策戳。"""
        st = self.st
        fb = st[st.decision & (st.week_rank > 0)]
        self.assertGreater(len(fb), 0)
        rng = np.random.default_rng(SEED)
        for i in rng.choice(len(fb), size=min(4, len(fb)), replace=False):
            r = fb.iloc[int(i)]
            cs = pnl.candidate_stamps(r.ticker)
            cs = cs[cs.week == r.week].sort_values("week_rank")
            pf = pnl.price_frame(r.ticker)
            first_ok = None
            for s in cs.itertuples():
                S = float(pf.close_raw.get(s.tdate, np.nan))
                if not np.isfinite(S):
                    continue
                Sp, _ = pnl.parity_spot(pnl.read_chain(s.path), r.ticker, s.tdate, S, common.rate(s.tdate))
                if not (np.isfinite(Sp) and abs(Sp / S - 1) > pnl.PARITY_MAX_DEV):
                    first_ok = s
                    break
            self.assertIsNotNone(first_ok)
            self.assertEqual(pd.Timestamp(first_ok.tdate), pd.Timestamp(r.t), (r.ticker, r.week))

    def test_next_trade_is_first_available_after_expiry(self):
        st, tr = self.st, self.tr
        dec = {tk: np.sort(g[g.decision & (g.t <= stg.CUTOFF)].t.values) for tk, g in st.groupby("ticker")}
        failed = {tk: np.sort(g[~g.decision].t.values) for tk, g in st.groupby("ticker")}
        sub = tr[tr.strategy.isin(["U-δ0.20", "M-μ1[sel]"])].sort_values(["strategy", "ticker", "offset", "t"])
        n = 0
        for (_, tk, _), g in sub.groupby(["strategy", "ticker", "offset"]):
            t, e = g.t.values, g.expiry.values
            for k in range(len(g) - 1):
                d = dec[tk]
                j = np.searchsorted(d, e[k], side="right")
                self.assertLess(j, len(d))
                self.assertGreaterEqual(t[k + 1], d[j])
                # 到期日与该决策戳之间的日期上没有通过质检的戳（检查过的都是未通过者）
                self.assertFalse(((d > e[k]) & (d < d[j])).any())
                n += 1
        self.assertGreater(n, 100)

    def test_trade_fallback_flag(self):
        st, tr = self.st, self.tr
        fbset = set(zip(st[st.decision & (st.week_rank > 0)].ticker, pd.to_datetime(st[st.decision & (st.week_rank > 0)].t)))
        got = [(tk, pd.Timestamp(t)) in fbset for tk, t in zip(tr.ticker, tr.t)]
        self.assertTrue((np.array(got) == tr.fallback.values).all())
        self.assertGreater(int(tr.fallback.sum()), 0)

    def test_rule_sensitivity_new_matches_pooled(self):
        sens = pd.read_csv(OUT / "rule_sensitivity.csv")
        pl = pd.read_csv(OUT / "metrics_pooled.csv").set_index(["strategy", "group", "period"])
        # 覆盖报告显示的全部分段，且与 metrics_pooled 一一对应
        self.assertEqual(set(sens.period), set(stg.PERIOD_KEYS))
        self.assertEqual(len(sens), len(pl))
        # 方向按每笔 X̄ 判断；反转 = 两端都确定且符号不同
        dn = np.where(sens.mean_x_pct_new.abs() < EPS, 0, np.sign(sens.mean_x_pct_new))
        do = np.where(sens.mean_x_pct_old.abs() < EPS, 0, np.sign(sens.mean_x_pct_old))
        self.assertTrue(((dn != 0) & (do != 0) & (dn != do) == sens.sign_changed.values).all())
        import report as rp
        md = (OUT / "BACKTEST.md").read_text(encoding="utf-8")
        self.assertIn(f"{len(sens)} 格）中方向（按每笔 X̄ 判断）因规则改变而确定反转的 {int(sens.sign_changed.sum())} 格", md)
        self.assertNotIn("方向反转 0 格", md)
        for r in sens.itertuples():
            self.assertAlmostEqual(r.ann_excess_new, float(pl.loc[(r.strategy, r.group, r.period), "ann_excess"]), places=12)
            self.assertAlmostEqual(r.n_trades_per_offset_new,
                                   float(pl.loc[(r.strategy, r.group, r.period), "n_trades_per_offset"]), places=9)
        # 旧规则回放：只用周首戳的决策日集合 = 新集合去掉后补戳
        panel = _panel()
        st = self.st
        for tk in ("LITE", "MXL"):
            a = stg.NameData(tk, panel, st, rule="week_first").dates
            b = stg.NameData(tk, panel, st).dates
            fb = st[(st.ticker == tk) & st.decision & (st.week_rank > 0) & (st.t <= stg.CUTOFF)].t.values
            self.assertEqual(set(b) - set(a), set(np.array(fb, dtype="datetime64[ns]")))
            self.assertTrue(set(a) <= set(b))


# ================================================================== (7) 方向门槛
class TestSignThreshold(unittest.TestCase):
    def test_unit(self):
        self.assertEqual(stg.SIGN_EPS, EPS)
        self.assertEqual(stg.sign3(0.0004), 0.0)
        self.assertEqual(stg.sign3(-0.0006), -1.0)
        self.assertTrue(np.isnan(stg.sign3(np.nan)))
        # 年化值确定而每笔 X̄ 记为 ≈0 的格：整格记为 ≈0
        v = stg.direction_verdict(-0.004, 0.0032, -0.001, 0.00039)
        self.assertEqual(v["verdict"], stg.UNSTABLE)
        self.assertEqual(v["ex2526_sign"], stg.UNSTABLE)
        v = stg.direction_verdict(-0.10, 0.0003)
        self.assertEqual(v["verdict"], stg.UNSTABLE)
        self.assertFalse(v["opposite"])
        self.assertTrue(stg.direction_verdict(-0.10, 0.002)["opposite"])
        self.assertEqual(stg.direction_verdict(-0.10, -0.002)["verdict"], "相同")
        w = stg.wording_row(xbar=-0.01, xdn=0.0001, drift=-0.0101, cx=-0.01)
        self.assertEqual(w["may_write_insufficient_compensation_label"], stg.UNSTABLE)
        self.assertFalse(w["may_write_insufficient_compensation"])
        self.assertEqual(w["may_write_drift_sentence_label"], "是")
        w = stg.wording_row(xbar=0.0002, xdn=0.003, drift=-0.0028, cx=0.01)
        self.assertEqual(w["may_write_drift_sentence_label"], "否")       # 漂移不是主要来源 → 确定为否
        self.assertEqual(w["may_write_insufficient_compensation_label"], "否")
        w = stg.wording_row(xbar=0.0002, xdn=-0.0001, drift=0.0003, cx=-0.01)
        self.assertEqual(w["may_write_drift_sentence_label"], stg.UNSTABLE)

    def test_report_marks_unstable_pooled_cells(self):
        import report as rp
        md = (OUT / "BACKTEST.md").read_text(encoding="utf-8")
        d = pd.read_csv(OUT / "direction_checks.csv")
        us = rp.unstable_set(d)
        fl = rp.flip_set(d)
        self.assertFalse(us & fl)
        lines = md.splitlines()
        sel = vol.selected_method()
        for sub, g in (("### 3.1", "A层"), ("### 3.2", "持仓组"), ("### 3.3", "对照组")):
            i = lines.index(next(l for l in lines if l.startswith(sub)))
            for l in lines[i + 1:]:
                if l.startswith("#"):
                    break
                if not l.startswith("| ") or l.startswith("| 策略"):
                    continue
                r = [c.strip() for c in l.strip("|").split("|")]
                s = r[0].replace(f"[{sel}]", "[sel]")
                self.assertEqual(rp.UMARK in r[4], ("合并组", s, g) in us, (g, s, r[4]))
        for r in d[d.unstable & (d.level == "合并组") & (d.metric == "ann_excess")].itertuples():
            self.assertIn(f"（{rp.pct(r.full)} → {rp.pct(r.ex2526)}；X̄ {rp.pct(r.ref_full, 3)} → {rp.pct(r.ref_ex2526, 3)}）", md)


# ================================================================== (8) 平价失步
class TestParityDesync(unittest.TestCase):
    def test_by_date_matches_stamps_and_report(self):
        import report as rp
        st = pd.read_parquet(pnl.STAMPS)
        dd = pd.read_csv(OUT / "parity_desync_by_date.csv", parse_dates=["t"])
        w = st[(st.week_rank == 0) & st.parity_dev.notna()]
        g = w.groupby("t").agg(n=("ticker", "size"), k=("parity_dev", lambda x: int((x.abs() > rp.DESYNC_DEV).sum())))
        m = dd.set_index("t").join(g)
        self.assertTrue((m.n_names == m.n).all())
        self.assertTrue((m.n_desync == m.k).all())
        self.assertEqual(int(dd.n_names.sum()), len(w))
        wide = (dd.n_desync / dd.n_names >= rp.WIDE_SHARE) & (dd.n_names >= rp.WIDE_MIN_NAMES)
        self.assertTrue((wide == dd.wide).all())
        md = (OUT / "BACKTEST.md").read_text(encoding="utf-8")
        self.assertIn(f"同时失步的日期 {int(wide.sum())} 个", md)
        share = dd.n_desync[wide].sum() / dd.n_desync.sum()
        self.assertIn(f"占全部失步的 {share:.1%}", md)
        _, s = rp.desync_by_date(st)
        head = "失步按日期集中" if s["concentrated"] and s["share_on_wide"] >= 0.5 else "失步"
        self.assertIn(head, md)
        self.assertNotIn("没有集中在少数日期", md)
        # 阈值是 share >= WIDE_SHARE（= 0.5，含恰好一半），标签须写"半数及以上"，不能写"过半"
        self.assertEqual(rp.WIDE_SHARE, 0.5)
        self.assertNotIn("过半", md)
        self.assertIn(f"{s['n_wide']} 个半数及以上名字同时失步的日期", md)


if __name__ == "__main__":
    t0 = time.time()
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    man = {"script": str(Path(__file__).resolve().relative_to(ROOT)),
           "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "runtime_sec": round(time.time() - t0, 1),
           "tests_run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
           "inputs_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in
                             [pnl.PANEL, pnl.STAMPS, pnl.OUT_DATA / "trades.parquet", OUT / "BACKTEST.md",
                              OUT / "metrics_by_name.csv", OUT / "metrics_pooled.csv"]}}
    (HERE / "test_run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if res.wasSuccessful() else 1)
