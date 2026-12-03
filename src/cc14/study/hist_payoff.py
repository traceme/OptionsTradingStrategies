"""cc14 §14：历史赔付对照（十四只 + 同业池，只用价格）。

规格：research/cc14/MODEL_SPEC.md v0.3 §14（下文 §号均指该文件）；数据口径用 common.py，σ̂_t 用 vol.py 与
research/cc14/vol/selection.json 选出的最佳纯价格方法（F5），预测期按 vol.xi_sigma_h 映射（h ≤ 30 → 21，h > 30 → 42）。

做法
- 起点 t：每个交易日；不早于 2018-01-01（财报日文件起点）且不早于 first_valid 之后第 63 个交易日；σ̂_t 有值；
  终点 t+h ≤ ASOF（2026-09-25）。WDC 剔除跨 2025-02-24（SanDisk 分拆）的窗口（同 §13.1）。
- h ∈ {21, 42} ∪ 当前候选合约（25–70 日历日到期）的交易日数 N = common.sessions_between(ASOF, e)。
- 行权价：z 网格 K = S_t·exp(z·σ̂_t·√(h/252))，z ∈ {0.25, 0.5, 1.0, 1.5}；固定价外 K = S_t·(1 + x)，x ∈ {5, 10, 15, 20}%。
  固定价外只逐名报告，不合并。
- 赔付（占 S_t）：原始 (S_{t+h} − K)^+/S_t，价格用 close（拆股调整、不含股息，即期权实际参照的价格）。
- 漂移中性（§14 第 4 条，与 §13.0 第 3 条同口径）：把该名字每个分段的日对数收益平移到年化均值 μ1_t：
    S_{t+h}^dn = S_{t+h}·exp(−Σ_{d∈(t,t+h]} ĝ_{p(d)}/252 + μ1_t·h/252)
  ĝ_p = 该名字分段 p 内 adj_close 日对数收益均值 ×252 + ½·年化方差（含财报日，总回报口径）；
  μ1_t = r_t + β_t·5%，r_t = common.rate(t)，β_t = common.weekly_beta 在 t 所在周之前最近一个周末交易日的值，
  截到 [0.8, 2.0]；不足 52 周时用同日同业池（其余 28 只中 ≥ 52 周者）β 的中位数再截断。
  平移后价格的总回报算术漂移 ≈ μ1_t（价格漂移 = μ1_t − 股息率）。事后诊断，不可实现。
- 分段：按起点日期归入 起点–2022-12 / 2023-01–2024-12 / 2025-01–2026-09，另给全期。
- 财报分层（§14 第 3 条，按 §5 两日窗 {d, d+1} 与窗口 (t, t+h] 的交集）：
    none  = 不含任何财报窗日（n_ex = 0）；
    earn2 = 至少含一次完整财报窗（d 与 d+1 都在窗内，整个跳空 J 在窗内）；
    earn1 = 含财报窗日，但没有一次完整的（只含某次的 d 或只含 d+1：起点恰为 d，或终点恰为 d）；
    earn  = earn2 ∪ earn1（n_ex > 0，旧口径，只作参考）；all = 全部。
  当前合约按同一规则分到 none / earn2 / earn1，只与同层的历史比较（不再与混合的 earn 比较）。
- 推断：起点所在日历季度为块，自助 2000 次，95% 百分位 CI。块数 < 8 不报 CI，标"样本不足"，并附同业池合并
  （29 只名字等权，z 网格）结果作参考；起点数为 0 标"无样本"。合并统计每次抽样对所有名字取同一批季度（§13.3）。
- 合并组：POOL29（十四只 + 同业 15 只，§14 第 2 条的参考）；HOLD14（十四只）；CTRL14（§13.0 第 2 条的对照组，
  非持仓选入）。都只做 z 网格、名字等权、名字内起点等权。另有 HOLD14_8Q、CTRL14_8Q：只含在该 h 上全样本（全期、全部层）
  季度块数 ≥ 8 的名字（逐 h 判定，同一 h 的各分段、各层用同一批名字）；要点用这两组，含全部名字的 HOLD14、CTRL14 并列。
  每个合并格记 n_names（该格有起点的名字数）与 members（这些名字）。
- 与市场对照（payoff_vs_market.csv）：十四只当前每个候选 call（25–70 日历日、K ≥ S、bid ≥ 0.05）：
    市场量 = (b·e^{rT} − f)/S，T = DTE/365，r = common.rate(ASOF)，f = 0.01；
    z = ln(K/S)/(σ_P·√(N/252))，σ_P = 2026-09-25 的 F5（预测期按 N 映射）；
    历史量 = 同名、h = N、同财报层、全期，在该 z 上逐起点**直接计算**的平均赔付（原始与漂移中性，带 CI）；
    另报 z 网格线性插值值（z ∈ [0.25, 1.5] 时）作核对、2025–26 段与"剔除 2025–26"（起点 ≤ 2024-12）的值、
    同业池 POOL29 在同一 z 的名字等权值（全期，及剔除 2025–26 子样本）。
    §13.0.1 方向核对（sign_flip_ex2526）在各行自己的基准上做：本名块数 ≥ 8 用本名，否则用 POOL29；
    剔除后子样本块数 < 8 时记"样本不足"、不判断方向。
  S 用 2026-09-25 未复权收盘（close_raw，§1 v0.3），链文件 underlying_price 只作核对（S_chain、S_chain_dev 列，
  偏离 > 2% 报警）。层级 tier 按 positions.csv 的 tier_prelim 映射为规格用语（A 层 / B 层 / C 层 / 不可执行）。
- 无样本清单：每个 (名字, h) 与 (名字, h, 分段, 财报层) 的空格都按起点漏斗（合格起点 → 终点 ≤ ASOF → σ̂ 有值 → μ1 有值
  → ĝ 有值 → WDC 分拆）计算原因，写进 no_sample.csv 与报告 §2。

输出（research/cc14/hist/）
  payoff_grid.csv        逐名与合并组 × 分段 × h × 行权价规则 × 财报层
  payoff_vs_market.csv   十四只当前候选 call 的市场量与历史量
  drift_by_period.csv    各名字各分段的 ĝ、年化波动、日数、μ1_t 与 β_t 的均值
  no_sample.csv          无样本的 (名字, h) 与 (名字, h, 分段, 财报层) 及原因
  HIST_PAYOFF.md         报告
  run_manifest.json      输入 sha256、代码 sha256（本脚本、vol.py、common.py）、参数、时间、输出 sha256

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/study/hist_payoff.py
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, vol  # noqa: E402

OUT = ROOT / "research" / "cc14" / "hist"

# ------------------------------------------------------------------ 参数
ASOF = common.ASOF
SAMPLE_START = pd.Timestamp("2018-01-01")       # 财报日文件从 2018 年开始，此前无法分层
ENTRY_LAG = 63                                  # 上市或复牌满 63 个交易日后才作起点（§4、任务约定）
H_BASE = (21, 42)
Z_GRID = (0.25, 0.5, 1.0, 1.5)
OTM_GRID = (0.05, 0.10, 0.15, 0.20)
N_BOOT = 2000
MIN_BLOCKS = 8
CI = (2.5, 97.5)
SEED = 20260928
DTE_MIN, DTE_MAX = 25, 70
MIN_BID = 0.05
S_CHAIN_WARN = 0.02                             # §1：平价远期 / 链内现价偏离 > 2% 报警
FEE = common.FEE
ERP = common.ERP
WDC_SPIN = pd.Timestamp("2025-02-24")
PERIODS = [("P1", pd.Timestamp("1900-01-01"), pd.Timestamp("2022-12-31")),
           ("P2", pd.Timestamp("2023-01-01"), pd.Timestamp("2024-12-31")),
           ("P3", pd.Timestamp("2025-01-01"), pd.Timestamp("2026-09-30"))]
PERIOD_LABEL = {"P1": "起点–2022-12", "P2": "2023-01–2024-12", "P3": "2025-01–2026-09", "all": "全期",
                "ex2526": "剔除 2025–26（起点 ≤ 2024-12）"}
STRATA = ("all", "none", "earn", "earn2", "earn1")
STRATUM_LABEL = {"all": "全部", "none": "不含财报（窗内无 d、d+1）",
                 "earn": "含财报任一日（earn2 ∪ earn1，旧口径）",
                 "earn2": "含完整财报窗（d 与 d+1 都在窗内）",
                 "earn1": "只含财报窗一日（d 或 d+1 之一）"}
STRATUM_SHORT = {"all": "全部", "none": "不含财报", "earn": "含财报（任一日）", "earn2": "含完整财报窗", "earn1": "只含一日"}
TIER_LABEL = {"A": "A 层", "B": "B 层", "C": "C 层", "none": "不可执行"}   # §0.1 用语；positions.csv 的 tier_prelim 代码
CTRL14 = ["ADI", "AMAT", "AMD", "AVGO", "KLAC", "LRCX", "MCHP", "NXPI", "ON", "QCOM", "TXN", "NVDA", "GOOGL", "TSM"]
GROUPS = {"POOL29": list(common.POOL), "HOLD14": list(common.TICKERS14), "CTRL14": CTRL14}
MIN8 = {"HOLD14_8Q": "HOLD14", "CTRL14_8Q": "CTRL14"}   # 只含全样本季度块数 ≥ MIN_BLOCKS 的名字（逐 h 判定）
GROUP_KEYS = list(GROUPS) + list(MIN8)
GROUP_LABEL = {"POOL29": f"同业池合并（{len(common.POOL)} 只，名字等权）", "HOLD14": "十四只合并（全部有样本的名字，名字等权）",
               "CTRL14": f"对照组（非持仓选入，{len(CTRL14)} 只，全部有样本的名字，名字等权）",
               "HOLD14_8Q": f"十四只合并（全样本季度块数 ≥ {MIN_BLOCKS} 的名字，名字等权）",
               "CTRL14_8Q": f"对照组（全样本季度块数 ≥ {MIN_BLOCKS} 的名字，名字等权）"}
CODE_FILES = [Path(__file__).resolve(), Path(vol.__file__).resolve(), Path(common.__file__).resolve()]
SELECTION_BIAS = "历史赔付来自事后入选的名字；原始口径高于漂移中性口径的部分，是这些名字过去的超常漂移。"

STRIKES = [("z", z) for z in Z_GRID] + [("otm", x) for x in OTM_GRID]
READ_FILES: dict[str, str] = {}


# ------------------------------------------------------------------ 小工具
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def note_read(p: Path):
    READ_FILES[rel(p)] = sha256(p)


def period_of(d) -> str:
    d = pd.Timestamp(d)
    for k, a, b in PERIODS:
        if a <= d <= b:
            return k
    return "out"


def quarter_code(dates) -> np.ndarray:
    d = pd.DatetimeIndex(dates)
    return (d.year * 4 + (d.month - 1) // 3).to_numpy()


def cell_rng(*key) -> np.random.Generator:
    return np.random.default_rng([SEED, zlib.crc32("|".join(map(str, key)).encode())])


def strike_rel(kind: str, param: float, sig, h: int):
    """K/S_t：z 网格用 exp(z·σ̂·√(h/252))，固定价外用 1 + x。"""
    if kind == "z":
        return np.exp(param * np.asarray(sig, float) * math.sqrt(h / 252.0))
    return np.full(np.shape(sig), 1.0 + param)


def call_payoff(R, k):
    """(S_T − K)^+/S_t，R = S_T/S_t，k = K/S_t。"""
    return np.maximum(np.asarray(R, float) - np.asarray(k, float), 0.0)


def window_nex(cnt: np.ndarray, i: np.ndarray, h: int) -> np.ndarray:
    """(t_i, t_{i+h}] 内的财报窗日数；cnt[j] = 截至第 j 个交易日（含）的财报窗日累计数。"""
    return cnt[i + h] - cnt[i]


def dn_shift(G: np.ndarray, i: np.ndarray, h: int, mu1: np.ndarray) -> np.ndarray:
    """漂移中性平移（对数）：−Σ_{(t,t+h]} ĝ_p/252 + μ1_t·h/252；G = 逐日 ĝ_{p(d)}/252 的累计和。"""
    return -(G[i + h] - G[i]) + mu1 * h / 252.0


def boot_weights(Q: int, B: int, rng: np.random.Generator) -> np.ndarray:
    """季度块自助：B 次有放回地抽 Q 个块，返回 (B, Q) 的抽中次数。"""
    idx = rng.integers(0, Q, size=(B, Q))
    W = np.zeros((B, Q))
    np.add.at(W, (np.repeat(np.arange(B), Q), idx.ravel()), 1.0)
    return W


def block_means(q: np.ndarray, X: np.ndarray, rng, B: int = N_BOOT):
    """单名格：点估计 (M,)、自助均值 (B, M)、块数。X 为 (n, M)。"""
    uq, qi = np.unique(q, return_inverse=True)
    Q = len(uq)
    sums = np.zeros((Q, X.shape[1]))
    np.add.at(sums, qi, X)
    cnt = np.bincount(qi, minlength=Q).astype(float)
    W = boot_weights(Q, B, rng)
    return X.mean(axis=0), (W @ sums) / (W @ cnt)[:, None], Q


def pooled_means(parts: list, rng, B: int = N_BOOT):
    """名字等权合并：parts = [(q, X)]，每次抽样对所有名字取同一批季度。
    返回点估计 (M,)（各名字均值的平均）、自助 (B, M)、块数、名字数。"""
    parts = [(q, X) for q, X in parts if len(q)]
    if not parts:
        return None
    uq = np.unique(np.concatenate([q for q, _ in parts]))
    Q = len(uq)
    W = boot_weights(Q, B, rng)
    M = parts[0][1].shape[1]
    acc = np.zeros((B, M))
    nn = np.zeros((B, 1))
    for q, X in parts:
        qi = np.searchsorted(uq, q)
        sums = np.zeros((Q, M))
        np.add.at(sums, qi, X)
        cnt = np.bincount(qi, minlength=Q).astype(float)
        den = (W @ cnt)[:, None]
        ok = den > 0
        acc += np.where(ok, (W @ sums) / np.where(ok, den, 1.0), 0.0)
        nn += ok
    boot = acc / np.where(nn > 0, nn, np.nan)
    point = np.mean([X.mean(axis=0) for _, X in parts], axis=0)
    return point, boot, Q, len(parts)


def ci_of(boot_col: np.ndarray):
    b = boot_col[np.isfinite(boot_col)]
    if not len(b):
        return (np.nan, np.nan)
    lo, hi = np.percentile(b, CI)
    return float(lo), float(hi)


def cell_flag(n: int, blocks: int) -> str:
    if n == 0:
        return "无样本"
    if blocks < MIN_BLOCKS:
        return "样本不足"
    return ""


# ------------------------------------------------------------------ 当前候选合约
def stratum_of(n_ex: int, n_full: int) -> str:
    """财报层：none（n_ex = 0）；earn2（至少一次 d 与 d+1 都在窗内）；earn1（有财报窗日但无完整的一次）。"""
    if n_ex <= 0:
        return "none"
    return "earn2" if n_full > 0 else "earn1"


def current_event(ticker: str, e) -> dict:
    """§5 未来合约规则：t < d+1 ≤ e → 计入 J；d ≤ e < d+1 → 不计 J、n_ex = 1。
    财报层按与历史窗口相同的规则（stratum_of）：d、d+1 都在 (t, e] 内为 earn2，二者之一在内为 earn1。"""
    w = common.event_windows(ticker)
    e = pd.Timestamp(e)
    n_ex, n_full, cross, ev_d, conf = 0, 0, False, None, None
    for _, r in w.iterrows():
        in_d, in_d1 = ASOF < r.d <= e, ASOF < r.d1 <= e
        k = int(in_d) + int(in_d1)
        if k:
            n_ex += k
            n_full += int(in_d and in_d1)
            cross = cross or in_d1
            ev_d, conf = (ev_d or r.d), (r.confirmed if conf is None else conf)
    return {"n_ex": n_ex, "n_full": n_full, "cross_J": cross, "stratum": stratum_of(n_ex, n_full),
            "event_d": ev_d, "event_confirmed": conf}


def candidate_calls() -> pd.DataFrame:
    close_raw = common.load_prices("close_raw", common.TICKERS14)
    r = common.rate(ASOF)
    pos = common.load_positions()
    rows = []
    for tk in common.TICKERS14:
        note_read(common.CHAIN_PATHS[tk])
        c = common.load_chain(tk)
        S = float(close_raw[tk].loc[:ASOF].dropna().iloc[-1])
        S_chain = float(pd.to_numeric(c["underlying_price"], errors="coerce").median())
        tcode = str(pos.loc[tk, "tier_prelim"]) if tk in pos.index else ""
        c = c[c.option_type.astype(str).str.upper().str.startswith("C")].copy()
        c["dte"] = (c.expiry - ASOF).dt.days
        c = c[(c.dte >= DTE_MIN) & (c.dte <= DTE_MAX) & (c.strike >= S) & (c.bid >= MIN_BID)]
        for e, g in c.groupby("expiry"):
            N = common.sessions_between(ASOF, e)
            ev = current_event(tk, e)
            hs = vol.xi_sigma_h(N)
            sigP = vol.sigma_hat(tk, ASOF, hs)
            for _, o in g.sort_values("strike").iterrows():
                T = o.dte / 365.0
                rows.append({
                    "ticker": tk, "tier_code": tcode, "tier": TIER_LABEL.get(tcode, tcode),
                    "expiry": e.date().isoformat(), "dte": int(o.dte), "N": N, **ev,
                    "strike": float(o.strike), "S": S, "S_chain": S_chain, "S_chain_dev": S_chain / S - 1,
                    "K_over_S": float(o.strike) / S, "bid": float(o.bid), "ask": float(o.ask),
                    "T": T, "r": r, "h_sigma": hs, "sigma_P": sigP,
                    "z": math.log(float(o.strike) / S) / (sigP * math.sqrt(N / 252.0)),
                    "mkt": (float(o.bid) * math.exp(r * T) - FEE) / S,
                })
    df = pd.DataFrame(rows)
    df["event_d"] = pd.to_datetime(df["event_d"]).dt.date
    return df


# ------------------------------------------------------------------ β、μ1、ĝ
def beta_table(sess: pd.DatetimeIndex) -> pd.DataFrame:
    """每周最后一个交易日计算 common.weekly_beta（只用该日及以前数据）；不足 52 周用同日同业中位数；再截断。
    返回 long 表：calc_date, ticker, beta_raw, n_weeks, beta_used, beta_src。"""
    s = pd.Series(sess, index=sess)
    s = s[(s >= SAMPLE_START - pd.Timedelta(days=14)) & (s <= ASOF)]
    calc = pd.DatetimeIndex(s.groupby(s.dt.to_period("W-FRI")).max().values)
    rows = []
    for d in calc:
        for tk in common.POOL:
            b = common.weekly_beta(tk, d)
            rows.append({"calc_date": d, "ticker": tk, "beta_raw": b["beta_raw"], "n_weeks": b["n_weeks"]})
    bt = pd.DataFrame(rows)
    lo, hi = common.BETA_CLIP
    out = []
    for d, g in bt.groupby("calc_date"):
        okm = g.n_weeks >= common.BETA_MIN_WEEKS
        for _, r in g.iterrows():
            if r.n_weeks >= common.BETA_MIN_WEEKS and np.isfinite(r.beta_raw):
                b, src = r.beta_raw, "own"
            else:
                peers = g[okm & (g.ticker != r.ticker)].beta_raw
                b, src = (float(peers.median()) if len(peers) else np.nan), "peer_median"
            out.append({**r.to_dict(), "beta_used": float(np.clip(b, lo, hi)), "beta_src": src})
    return pd.DataFrame(out)


def period_drift(adj: pd.DataFrame) -> pd.DataFrame:
    """ĝ_p = 年化对数收益均值 + ½σ²（adj_close，含财报日），逐名、逐分段；另给全期作参考。"""
    rows = []
    for tk in adj.columns:
        r = np.log(adj[tk]).diff().dropna()
        r = r[r.index >= SAMPLE_START]
        for k, a, b in PERIODS + [("all", pd.Timestamp("1900-01-01"), pd.Timestamp("2100-01-01"))]:
            x = r[(r.index >= a) & (r.index <= b)]
            n = len(x)
            m = float(x.mean()) * 252 if n else np.nan
            v = float(x.var(ddof=1)) * 252 if n > 1 else np.nan
            rows.append({"ticker": tk, "period": k, "n_days": n, "first_day": x.index.min() if n else pd.NaT,
                         "mean_log_ann": m, "sigma_ann": math.sqrt(v) if np.isfinite(v) else np.nan,
                         "ghat": m + 0.5 * v if n > 1 else np.nan})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ 逐名起点表
def window_nfull(cnt_d: np.ndarray, i: np.ndarray, h: int) -> np.ndarray:
    """(t_i, t_{i+h}] 内 d 与 d+1 都在窗内的财报次数：d 的下标 j 满足 i < j ≤ i+h−1（d+1 = j+1 ≤ i+h）。
    cnt_d[j] = 截至第 j 个交易日（含）的 d 日累计数。"""
    return cnt_d[i + h - 1] - cnt_d[i]


FUNNEL_STEPS = [("n_after_entry", "上市/复牌满 63 个交易日且 ≥ 2018-01-01 的起点"),
                ("n_end_le_asof", "终点 t+h ≤ ASOF"),
                ("n_price", "起点与终点都有价格"),
                ("n_sigma", "σ̂_t 有值"),
                ("n_mu1", "μ1_t 有值（r_t、β_t）"),
                ("n_ghat", "窗口内每日都有分段 ĝ"),
                ("n_wdc", "不跨 WDC 分拆日")]


def name_frames(tk: str, hs, sess, close, drift, beta_long, rates, funnel: dict | None = None) -> dict:
    """{h: DataFrame}，每行一个合格起点：date, q, period, n_ex, n_full, earn, earn2, earn1, stratum, R, lnshift, sig, mu1, beta。
    funnel 不为 None 时，写入 funnel[(tk, h)] = 起点漏斗各步的剩余起点数与关键日期（无样本原因用）。"""
    s = close[tk].to_numpy()
    fv = common.first_valid(tk)
    i_fv = int(sess.searchsorted(fv))
    i0 = max(i_fv + ENTRY_LAG, int(sess.searchsorted(SAMPLE_START)))
    evd = common.event_windows(tk)
    evdays = pd.DatetimeIndex(sorted(set(evd.d) | set(evd.d1)))
    cnt = np.cumsum(sess.isin(evdays)).astype(int)
    cnt_d = np.cumsum(sess.isin(pd.DatetimeIndex(sorted(set(evd.d))))).astype(int)
    dp = drift[drift.ticker == tk].set_index("period")["ghat"]
    gday = np.array([dp.get(period_of(d), np.nan) for d in sess]) / 252.0
    G = np.cumsum(np.nan_to_num(gday))
    gnan = np.cumsum(~np.isfinite(gday))                     # 窗口内若有无 ĝ 的日子则无漂移中性值
    bl = beta_long[beta_long.ticker == tk].set_index("calc_date")["beta_used"].sort_index()
    bpos = bl.index.searchsorted(sess, side="right") - 1
    beta = np.where(bpos >= 0, bl.to_numpy()[np.clip(bpos, 0, None)], np.nan)
    mu1_all = rates + ERP * beta
    out = {}
    n = len(sess)
    for h in hs:
        hsig = vol.xi_sigma_h(h)
        sig = vol.sigma_series(tk, hsig).reindex(sess, method="ffill").to_numpy()
        i = np.arange(i0, n - h)
        fn = {"first_valid": fv.date().isoformat() if pd.notna(fv) else "",
              "first_entry": sess[i0].date().isoformat() if i0 < n else "",
              "last_start": sess[n - 1 - h].date().isoformat() if n - 1 - h >= 0 else "",
              "sessions_entry_to_asof": int(max(n - 1 - i0, 0)),
              "n_after_entry": int(max(n - i0, 0)), "n_end_le_asof": int(len(i))}
        if len(i):
            steps = [np.isfinite(s[i + h] / s[i]),
                     np.isfinite(sig[i]) & (sig[i] > 0),
                     np.isfinite(mu1_all[i]),
                     (gnan[i + h] - gnan[i]) == 0,
                     ~((sess[i] < WDC_SPIN) & (sess[i + h] >= WDC_SPIN)) if tk == "WDC" else np.ones(len(i), bool)]
            ok = np.ones(len(i), bool)
            for (k, _), m in zip(FUNNEL_STEPS[2:], steps):
                ok &= m
                fn[k] = int(ok.sum())
            sv = pd.Series(sig, index=sess).dropna()
            fn["sigma_first"] = sv.index.min().date().isoformat() if len(sv) else ""
            i = i[ok]
        else:
            for k, _ in FUNNEL_STEPS[2:]:
                fn[k] = 0
        if funnel is not None:
            funnel[(tk, h)] = fn
        if not len(i):
            out[h] = pd.DataFrame()
            continue
        nex = window_nex(cnt, i, h)
        nfull = window_nfull(cnt_d, i, h)
        st = np.where(nex == 0, "none", np.where(nfull > 0, "earn2", "earn1"))
        df = pd.DataFrame({"date": sess[i], "end": sess[i + h], "q": quarter_code(sess[i]),
                           "period": [period_of(d) for d in sess[i]], "n_ex": nex, "n_full": nfull,
                           "earn": nex > 0, "earn2": st == "earn2", "earn1": st == "earn1", "stratum": st,
                           "R": s[i + h] / s[i], "lnshift": dn_shift(G, i, h, mu1_all[i]),
                           "sig": sig[i], "mu1": mu1_all[i], "beta": beta[i]})
        out[h] = df
    return out


def value_matrix(df: pd.DataFrame, h: int, strikes=STRIKES) -> tuple[np.ndarray, list]:
    """每个行权价规则 5 列：raw、dn、itm_raw、itm_dn、k。"""
    R = df.R.to_numpy()
    Rdn = R * np.exp(df.lnshift.to_numpy())
    cols, names = [], []
    for kind, p in strikes:
        k = strike_rel(kind, p, df.sig.to_numpy(), h)
        cols += [call_payoff(R, k), call_payoff(Rdn, k), (R > k).astype(float), (Rdn > k).astype(float), k]
        names += [(kind, p, c) for c in ("raw", "dn", "itm_raw", "itm_dn", "k")]
    return np.column_stack(cols), names


def select(df: pd.DataFrame, period: str, stratum: str) -> np.ndarray:
    m = np.ones(len(df), bool)
    if period == "ex2526":
        m &= df.period.isin(["P1", "P2"]).to_numpy()
    elif period != "all":
        m &= (df.period == period).to_numpy()
    if stratum in ("earn", "earn2", "earn1"):
        m &= df[stratum].to_numpy()
    elif stratum == "none":
        m &= ~df.earn.to_numpy()
    elif stratum != "all":
        raise ValueError(stratum)
    return m


# ------------------------------------------------------------------ 网格
def min8_members(frames: dict, names, h: int) -> tuple[list, dict]:
    """(名字, h) 全样本（全期、全部层）季度块数 ≥ MIN_BLOCKS 的名字，及被剔除名字的块数（0 = 该 h 无样本）。"""
    kept, dropped = [], {}
    for tk in names:
        df = frames[tk][h]
        nb = int(df.q.nunique()) if len(df) else 0
        if nb >= MIN_BLOCKS:
            kept.append(tk)
        else:
            dropped[tk] = nb
    return kept, dropped


def group_members(frames: dict, hs) -> dict:
    """{(组, h): (成员, 剔除的 {名字: 块数})}；GROUPS 不剔除，MIN8 组按 min8_members。"""
    out = {}
    for h in hs:
        for g, names in GROUPS.items():
            out[(g, h)] = (list(names), {})
        for g, base in MIN8.items():
            out[(g, h)] = min8_members(frames, GROUPS[base], h)
    return out


def build_grid(frames: dict, hs, h_cand, drift, members: dict) -> pd.DataFrame:
    rows = []
    periods = [p for p, _, _ in PERIODS] + ["all"]
    gd = drift.set_index(["ticker", "period"])["ghat"]
    zsel = [j for j, s in enumerate(STRIKES) if s[0] == "z"]
    pooled_parts = {}
    for tk in common.POOL:
        grp = "十四只" if tk in common.TICKERS14 else "同业"
        for h in hs:
            df = frames[tk][h]
            for per in periods:
                for st in STRATA:
                    base = {"ticker": tk, "group": grp, "period": per, "period_label": PERIOD_LABEL[per], "h": h,
                            "h_sigma": vol.xi_sigma_h(h), "h_role": role_of(h, h_cand), "stratum": st,
                            "stratum_label": STRATUM_LABEL[st]}
                    m = select(df, per, st) if len(df) else np.zeros(0, bool)
                    sub = df[m] if len(df) else df
                    n = int(m.sum())
                    if n:
                        X, _ = value_matrix(sub, h)
                        pt, bt, Q = block_means(sub.q.to_numpy(), X, cell_rng(tk, h, per, st))
                        pooled_parts[(tk, h, per, st)] = (sub.q.to_numpy(), X[:, [5 * j + c for j in zsel for c in range(5)]])
                    else:
                        Q = 0
                    for j, (kind, p) in enumerate(STRIKES):
                        row = dict(base, strike_type=kind, strike_param=p, n_starts=n, n_blocks=Q, n_names=1)
                        if n:
                            c0 = 5 * j
                            row.update(stat_cols(pt[c0:c0 + 5], bt[:, c0:c0 + 5], Q))
                            row["sigma_hat_mean"] = float(sub.sig.mean())
                            row["mu1_mean"] = float(sub.mu1.mean())
                        row["ghat"] = float(gd.get((tk, per), np.nan))
                        row["flag"] = cell_flag(n, Q)
                        rows.append(row)
    # 合并组（z 网格，名字等权）
    for g in GROUP_KEYS:
        for h in hs:
            names, dropped = members[(g, h)]
            for per in periods:
                for st in STRATA:
                    have = [tk for tk in names if (tk, h, per, st) in pooled_parts]
                    parts = [pooled_parts[(tk, h, per, st)] for tk in have]
                    # 子组在该格的名字与母组相同时用母组的随机数流，使同一批名字得到同一组 CI
                    key = g
                    if g in MIN8 and have == [tk for tk in GROUPS[MIN8[g]] if (tk, h, per, st) in pooled_parts]:
                        key = MIN8[g]
                    res = pooled_means(parts, cell_rng(key, h, per, st))
                    for jj, j in enumerate(zsel):
                        kind, p = STRIKES[j]
                        row = {"ticker": g, "group": GROUP_LABEL[g], "period": per, "period_label": PERIOD_LABEL[per],
                               "h": h, "h_sigma": vol.xi_sigma_h(h), "h_role": role_of(h, h_cand), "stratum": st,
                               "stratum_label": STRATUM_LABEL[st], "strike_type": kind, "strike_param": p,
                               "members": ";".join(have),
                               "excluded_lt8": ";".join(f"{k}:{v}" for k, v in dropped.items())}
                        if res is None:
                            row.update(n_starts=0, n_blocks=0, n_names=0, flag="无样本")
                        else:
                            pt, bt, Q, nn = res
                            c0 = 5 * jj
                            nst = int(sum(len(q) for q, _ in parts))
                            row.update(n_starts=nst, n_blocks=Q, n_names=nn)
                            row.update(stat_cols(pt[c0:c0 + 5], bt[:, c0:c0 + 5], Q))
                            row["flag"] = cell_flag(nst, Q)
                        rows.append(row)
    grid = pd.DataFrame(rows)
    # 块数不足的逐名格：附 POOL29 同格（z 网格）作参考
    ref = grid[grid.ticker == "POOL29"].set_index(["h", "period", "stratum", "strike_param"])
    need = (grid.flag != "") & (grid.strike_type == "z") & ~grid.ticker.isin(GROUP_KEYS)
    for c in ("raw_mean", "dn_mean", "flag"):
        grid.loc[need, f"ref_pool_{c.replace('_mean', '')}"] = [
            ref[c].get((r.h, r.period, r.stratum, r.strike_param), np.nan) for r in grid[need].itertuples()]
    return grid


def role_of(h: int, h_cand) -> str:
    tags = []
    if h in H_BASE:
        tags.append("基准")
    if h in h_cand:
        tags.append("候选")
    return "+".join(tags)


def stat_cols(pt, bt, Q) -> dict:
    """pt/bt 的 5 列：raw、dn、itm_raw、itm_dn、k。块数 < 8 不报 CI。"""
    d = {"raw_mean": float(pt[0]), "dn_mean": float(pt[1]), "drift_part": float(pt[0] - pt[1]),
         "p_itm_raw": float(pt[2]), "p_itm_dn": float(pt[3]), "k_over_s_mean": float(pt[4])}
    if Q >= MIN_BLOCKS:
        d["raw_ci_lo"], d["raw_ci_hi"] = ci_of(bt[:, 0])
        d["dn_ci_lo"], d["dn_ci_hi"] = ci_of(bt[:, 1])
        d["drift_ci_lo"], d["drift_ci_hi"] = ci_of(bt[:, 0] - bt[:, 1])
    return d


GRID_COLS = ["ticker", "group", "period", "period_label", "h", "h_sigma", "h_role", "strike_type", "strike_param",
             "stratum", "stratum_label", "n_starts", "n_blocks", "n_names", "raw_mean", "raw_ci_lo", "raw_ci_hi",
             "dn_mean", "dn_ci_lo", "dn_ci_hi", "drift_part", "drift_ci_lo", "drift_ci_hi", "p_itm_raw", "p_itm_dn",
             "k_over_s_mean", "sigma_hat_mean", "mu1_mean", "ghat", "flag", "ref_pool_raw", "ref_pool_dn",
             "ref_pool_flag", "members", "excluded_lt8"]


# ------------------------------------------------------------------ 与市场对照
def exact_z(df: pd.DataFrame, h: int, z: float) -> np.ndarray:
    """在给定 z 上逐起点直接计算 raw、dn、itm_raw、itm_dn、k。"""
    X, _ = value_matrix(df, h, strikes=[("z", z)])
    return X


def build_vs_market(cands: pd.DataFrame, frames: dict, grid: pd.DataFrame) -> pd.DataFrame:
    rows = []
    gi = grid[(grid.strike_type == "z") & (grid.period == "all")].set_index(["ticker", "h", "stratum"]).sort_index()
    for c in cands.itertuples():
        d = c._asdict()
        d.pop("Index")
        h, st, z = int(c.N), c.stratum, float(c.z)
        df = frames[c.ticker][h]
        # 本名：全期（带 CI）、P3、剔除 2025–26
        for per, tag in (("all", ""), ("P3", "_P3"), ("ex2526", "_ex2526")):
            m = select(df, per, st) if len(df) else np.zeros(0, bool)
            n = int(m.sum())
            d[f"n_starts{tag}"] = n
            if not n:
                d[f"n_blocks{tag}"] = 0
                d[f"hist_raw{tag}"] = d[f"hist_dn{tag}"] = np.nan
                continue
            sub = df[m]
            X = exact_z(sub, h, z)
            if per == "all":
                pt, bt, Q = block_means(sub.q.to_numpy(), X, cell_rng(c.ticker, h, st, "mkt", round(z, 6)))
                d.update({"n_blocks": Q, "hist_raw": pt[0], "hist_dn": pt[1], "p_itm_raw": pt[2], "p_itm_dn": pt[3]})
                if Q >= MIN_BLOCKS:
                    d["hist_raw_ci_lo"], d["hist_raw_ci_hi"] = ci_of(bt[:, 0])
                    d["hist_dn_ci_lo"], d["hist_dn_ci_hi"] = ci_of(bt[:, 1])
                    d["edge_dn_ci_lo"], d["edge_dn_ci_hi"] = [c.mkt - v for v in ci_of(bt[:, 1])[::-1]]
            else:
                d[f"n_blocks{tag}"] = int(len(np.unique(sub.q)))
                d[f"hist_raw{tag}"], d[f"hist_dn{tag}"] = float(X[:, 0].mean()), float(X[:, 1].mean())
        d["hist_flag"] = cell_flag(d["n_starts"], d.get("n_blocks", 0))
        # 参考：旧口径"含财报任一日"（earn = earn2 ∪ earn1）的本名全期值，只为显示分层修正的影响
        if st != "none" and len(df):
            m = select(df, "all", "earn")
            if m.sum():
                X = exact_z(df[m], h, z)
                d.update({"hist_raw_earn_any": float(X[:, 0].mean()), "hist_dn_earn_any": float(X[:, 1].mean()),
                          "n_starts_earn_any": int(m.sum())})
        # 同业池 POOL29：同 h、同层、同 z；全期（带 CI）与剔除 2025–26（§13.0.1 方向核对，名字等权）
        parts, parts_ex = [], []
        for tk in common.POOL:
            dfp = frames[tk][h]
            if not len(dfp):
                continue
            m = select(dfp, "all", st)
            if m.sum():
                parts.append((dfp.q.to_numpy()[m], exact_z(dfp[m], h, z)))
            m = select(dfp, "ex2526", st)
            if m.sum():
                parts_ex.append((dfp.q.to_numpy()[m], exact_z(dfp[m], h, z)))
        res = pooled_means(parts, cell_rng("POOL29", h, st, "mkt", round(z, 6)))
        if res is not None:
            pt, bt, Q, nn = res
            d.update({"pool_raw": pt[0], "pool_dn": pt[1], "pool_n_names": nn, "pool_n_blocks": Q,
                      "pool_n_starts": int(sum(len(q) for q, _ in parts))})
            d["pool_dn_ci_lo"], d["pool_dn_ci_hi"] = ci_of(bt[:, 1])
        res = pooled_means(parts_ex, cell_rng("POOL29", h, st, "mkt_ex2526", round(z, 6)))
        if res is not None:
            pt, _, Q, nn = res
            d.update({"pool_raw_ex2526": pt[0], "pool_dn_ex2526": pt[1], "pool_n_names_ex2526": nn,
                      "pool_n_blocks_ex2526": Q, "pool_n_starts_ex2526": int(sum(len(q) for q, _ in parts_ex))})
        else:
            d.update({"pool_n_names_ex2526": 0, "pool_n_blocks_ex2526": 0, "pool_n_starts_ex2526": 0})
        # z 网格插值（核对）
        if Z_GRID[0] <= z <= Z_GRID[-1] and (c.ticker, h, st) in gi.index:
            g = gi.loc[(c.ticker, h, st)].sort_values("strike_param")
            if g.raw_mean.notna().all():
                d["interp_raw"] = float(np.interp(z, g.strike_param, g.raw_mean))
                d["interp_dn"] = float(np.interp(z, g.strike_param, g.dn_mean))
        rows.append(d)
    out = pd.DataFrame(rows)
    out["stratum_label"] = out.stratum.map(STRATUM_LABEL)
    out["edge_raw"] = out.mkt - out.hist_raw
    out["edge_dn"] = out.mkt - out.hist_dn
    out["edge_pool_dn"] = out.mkt - out.pool_dn
    out["edge_dn_ex2526"] = out.mkt - out.hist_dn_ex2526
    out["edge_dn_P3"] = out.mkt - out.hist_dn_P3
    # 比较基准：本名块数 ≥ 8 用本名漂移中性；否则用同业池
    own = out.hist_flag == ""
    out["basis"] = np.where(own, "本名", "同业池")
    out["edge_basis_dn"] = np.where(own, out.edge_dn, out.edge_pool_dn)
    out["edge_basis_raw"] = np.where(own, out.edge_raw, out.mkt - out.pool_raw)
    out["edge_basis_dn_ci_lo"] = np.where(own, out.edge_dn_ci_lo, out.mkt - out.pool_dn_ci_hi)
    out["edge_basis_dn_ci_hi"] = np.where(own, out.edge_dn_ci_hi, out.mkt - out.pool_dn_ci_lo)
    # §13.0.1：全期与“剔除 2025–26”方向对照，在各行自己的比较基准上做（本名基准用本名，同业池基准用 POOL29）。
    # 剔除后子样本同样按 §14.2 判定：块数 < 8 → "样本不足"，不判断方向（sign_flip 记 NA）
    out["edge_pool_dn_ex2526"] = out.mkt - out.pool_dn_ex2526
    out["edge_basis_dn_ex2526"] = np.where(own, out.edge_dn_ex2526, out.edge_pool_dn_ex2526)
    ns_ex = np.where(own, out.n_starts_ex2526.fillna(0), out.pool_n_starts_ex2526.fillna(0))
    nb_ex = np.where(own, out.n_blocks_ex2526.fillna(0), out.pool_n_blocks_ex2526.fillna(0))
    out["ex2526_flag"] = [cell_flag(int(n), int(b)) for n, b in zip(ns_ex, nb_ex)]
    judgeable = (out.ex2526_flag == "") & out.edge_basis_dn.notna() & out.edge_basis_dn_ex2526.notna()
    flip = pd.array([pd.NA] * len(out), dtype="boolean")
    flip[judgeable.to_numpy()] = (np.sign(out.edge_basis_dn) != np.sign(out.edge_basis_dn_ex2526))[judgeable].to_numpy()
    out["sign_flip_ex2526"] = flip
    return out


VS_COLS = ["ticker", "tier", "tier_code", "expiry", "dte", "N", "n_ex", "n_full", "cross_J", "stratum", "stratum_label",
           "event_d", "event_confirmed",
           "strike", "S", "S_chain", "S_chain_dev", "K_over_S", "bid", "ask", "T", "r", "h_sigma", "sigma_P", "z",
           "mkt", "hist_raw", "hist_raw_ci_lo", "hist_raw_ci_hi", "hist_dn", "hist_dn_ci_lo", "hist_dn_ci_hi",
           "p_itm_raw", "p_itm_dn", "n_starts", "n_blocks", "hist_flag", "edge_raw", "edge_dn", "edge_dn_ci_lo",
           "edge_dn_ci_hi", "pool_raw", "pool_dn", "pool_dn_ci_lo", "pool_dn_ci_hi", "pool_n_names", "pool_n_starts", "pool_n_blocks",
           "edge_pool_dn", "basis", "edge_basis_dn", "edge_basis_dn_ci_lo", "edge_basis_dn_ci_hi", "edge_basis_raw", "hist_raw_P3", "hist_dn_P3", "n_starts_P3", "n_blocks_P3",
           "edge_dn_P3", "hist_raw_ex2526", "hist_dn_ex2526", "n_starts_ex2526", "n_blocks_ex2526", "edge_dn_ex2526",
           "pool_raw_ex2526", "pool_dn_ex2526", "pool_n_names_ex2526", "pool_n_starts_ex2526", "pool_n_blocks_ex2526",
           "edge_pool_dn_ex2526", "edge_basis_dn_ex2526", "ex2526_flag", "sign_flip_ex2526", "interp_raw", "interp_dn",
           "hist_raw_earn_any", "hist_dn_earn_any", "n_starts_earn_any"]


# ------------------------------------------------------------------ 报告
def pct(x, d=2):
    return "—" if x is None or not np.isfinite(x) else f"{100 * x:.{d}f}%"


def pct_ci(r, a="raw", d=2):
    m = r.get(f"{a}_mean", r.get(f"{a}_part"))
    if m is None or not np.isfinite(m):
        return "—"
    lo, hi = r.get(f"{a}_ci_lo"), r.get(f"{a}_ci_hi")
    if lo is not None and np.isfinite(lo):
        return f"{100 * m:.{d}f} [{100 * lo:.{d}f}, {100 * hi:.{d}f}]"
    return f"{100 * m:.{d}f}"


def ci_width_by_period(grid: pd.DataFrame) -> pd.DataFrame:
    """单名、z 网格、不含财报、报了 CI 的格：各分段中性赔付 CI 的相对宽度 (hi − lo) / 均值 的中位数。"""
    x = grid[(grid.strike_type == "z") & (grid.stratum == "none") & grid.dn_ci_lo.notna() & (grid.dn_mean > 0)
             & ~grid.ticker.isin(GROUP_KEYS)]
    x = x.assign(rw=(x.dn_ci_hi - x.dn_ci_lo) / x.dn_mean)
    return x.groupby("period").agg(cells=("rw", "size"), blocks=("n_blocks", "median"), rel_width=("rw", "median"))


def ci_width_note(grid: pd.DataFrame) -> str:
    w = ci_width_by_period(grid)
    if not len(w):
        return ""
    parts = [f"{PERIOD_LABEL[p]} {w.loc[p, 'rel_width']:.2f}（{int(w.loc[p, 'cells'])} 格，块数中位 {w.loc[p, 'blocks']:g}）"
             for p in ("P1", "P2", "P3", "all") if p in w.index]
    return "单名 z 网格、不含财报、报了 CI 的格，中性赔付 CI 相对宽度（(上限 − 下限) / 均值）的中位数：" + "；".join(parts) + "。"


# ------------------------------------------------------------------ 报告用句（数字与评价都由数据给出；测试用翻转的输入核对）
def _rng(x) -> str:
    x = pd.Series(x).dropna()
    if not len(x):
        return "0"
    a, b = int(x.min()), int(x.max())
    return f"{a}" if a == b else f"{a}–{b}"


def _flip(s) -> pd.Series:
    """sign_flip_ex2526 → bool（NA 记 False）；兼容内存中的 boolean 与 CSV 读回的字符串。"""
    return s.astype(str).str.lower().eq("true")


def blocks_txt(dropped: dict) -> str:
    """被剔除名字的全样本季度块数；0 块即该 h 无样本。"""
    some = [f"{k} {v} 块" for k, v in dropped.items() if v > 0]
    zero = [k for k, v in dropped.items() if v == 0]
    return "，".join(some + ([f"{'、'.join(zero)} 该 h 无样本"] if zero else []))


def pooled_text(label: str, r8, rall, dropped: dict) -> str:
    """一个合并格：先报只含全样本块数 ≥ MIN_BLOCKS 名字的值（名字数取该格的 n_names），有剔除时并列含全部名字的值。"""
    s = f"{label} {int(r8['n_names'])} 只"
    s += (f"（剔除全样本季度块数 < {MIN_BLOCKS} 的名字：{blocks_txt(dropped)}）" if dropped
          else f"（全样本季度块数都 ≥ {MIN_BLOCKS}，无剔除）")
    s += f"原始 {pct(r8['raw_mean'])}、中性 {pct(r8['dn_mean'])}（漂移部分 {pct(r8['drift_part'])}）"
    if any(v > 0 for v in dropped.values()):
        s += f"；含剔除名字共 {int(rall['n_names'])} 只时原始 {pct(rall['raw_mean'])}、中性 {pct(rall['dn_mean'])}"
    return s


def strata_pool_text(gz: pd.DataFrame, h: int, dropped: dict) -> str:
    """十四只合并的财报层对照（z = 1.0、全期、中性）；每层写出名字数与起点数。"""
    sts = ("earn2", "earn1", "earn")
    r8 = {st: gz.loc[("HOLD14_8Q", h, "all", st)] for st in sts}
    ra = {st: gz.loc[("HOLD14", h, "all", st)] for st in sts}

    def one(r):
        return f"{pct(r['dn_mean'])}（{int(r['n_names'])} 只、{int(r['n_starts'])} 个起点）"
    s = (f"十四只中全样本季度块数 ≥ {MIN_BLOCKS} 的名字合并" + (f"（剔除：{blocks_txt(dropped)}）" if dropped else "")
         + f"，含完整财报窗 {one(r8['earn2'])}，只含一日 {one(r8['earn1'])}，两者合并的旧“含财报” {one(r8['earn'])}。")
    if any(v > 0 for v in dropped.values()):
        s += "含剔除名字时依次为 " + "、".join(one(ra[st]) for st in sts) + "。"
    return s


def stratum_count_text(vs: pd.DataFrame) -> str:
    cnt = vs.groupby("stratum").size()
    cross = vs[vs.stratum != "none"]
    ea = cross[cross.hist_dn.notna() & cross.hist_dn_earn_any.notna()]
    chg = int((np.sign(ea.mkt - ea.hist_dn) != np.sign(ea.mkt - ea.hist_dn_earn_any)).sum())
    return (f"当前 {len(vs)} 张候选按财报层：" + "、".join(f"{STRATUM_SHORT[k]} {int(cnt.get(k, 0))} 张" for k in ("none", "earn2", "earn1"))
            + f"。跨财报的 {len(cross)} 张中，本名同层与旧“含财报任一日”层都有中性历史的 {len(ea)} 张。"
            + f"这 {len(ea)} 张改与同层比较后，(市场 − 本名中性历史) 的符号相对旧层改变 {chg} 张。")


def basis_count_text(vs: pd.DataFrame) -> str:
    T = len(vs)
    own = int((vs.basis == "本名").sum())
    pool_names = "、".join(sorted(vs[vs.basis != "本名"].ticker.unique()))
    s = f"当前 {T} 张候选中，{own} 张以本名历史为基准（本名块数 ≥ {MIN_BLOCKS}），{T - own} 张" + \
        (f"（{pool_names}）" if pool_names else "") + "以同业池 POOL29 为基准。"
    return s + (f"{T} 张各按自己的基准与中性历史比较：市场量更高 {int((vs.edge_basis_dn > 0).sum())} 张；"
                f"(市场 − 中性历史) 的 95% CI 整体在 0 以上 {int((vs.edge_basis_dn_ci_lo > 0).sum())} 张、"
                f"整体在 0 以下 {int((vs.edge_basis_dn_ci_hi < 0).sum())} 张。")


def raw_dn_text(own: pd.DataFrame) -> str:
    """本名基准合约：市场量相对原始与中性历史的计数，以及两种口径结论相反的张数（都按同一批合约为分母）。"""
    o = own.dropna(subset=["edge_dn", "edge_raw"])
    N = len(o)
    pd_, pr = o.edge_dn > 0, o.edge_raw > 0
    a, b = int(pd_.sum()), int(pr.sum())
    cmp_ = (f"，原始口径比中性口径少 {a - b} 张" if b < a else f"，原始口径比中性口径多 {b - a} 张" if b > a
            else "，两种口径张数相同")
    s = f"本名基准的 {N} 张中，市场量高于中性历史 {a} 张，高于原始历史（含这些名字过去的漂移）{b} 张{cmp_}。"
    up, dn = int((pd_ & ~pr).sum()), int((~pd_ & pr).sum())
    if up + dn:
        s += (f"同一批 {N} 张中，两种口径结论相反 {up + dn} 张（高于中性、不高于原始 {up} 张；不高于中性、高于原始 {dn} 张），"
              "这些合约的结论取决于过去的漂移是否延续。")
    else:
        s += f"同一批 {N} 张中，两种口径结论相反 0 张。"
    return s


def ex2526_own_text(vs: pd.DataFrame) -> str:
    own = vs[vs.basis == "本名"]
    oj, nj = own[own.ex2526_flag.fillna("") == ""], own[own.ex2526_flag.fillna("") != ""]
    fl = oj[_flip(oj.sign_flip_ex2526)]
    s = (f"本名基准的 {len(own)} 张中，剔除 2025–26（只取起点 ≤ 2024-12）后块数 ≥ {MIN_BLOCKS}、可判断方向 {len(oj)} 张，"
         f"块数 < {MIN_BLOCKS}、不判断方向 {len(nj)} 张"
         + ("（" + "、".join(f"{k} {len(g)} 张，剔除后 {_rng(g.n_blocks_ex2526)} 块" for k, g in nj.groupby("ticker")) + "）"
            if len(nj) else "") + "。")
    return s + (f"可判断的 {len(oj)} 张中，全期与剔除后方向相反 {len(fl)} 张"
                + ("（" + "、".join(f"{k} {len(g)} 张" for k, g in fl.groupby("ticker")) + "）" if len(fl) else "") + "。")


def ex2526_pool_text(vs: pd.DataFrame) -> str:
    pv = vs[vs.basis == "同业池"]
    pj = pv[pv.ex2526_flag.fillna("") == ""]
    flp = pj[_flip(pj.sign_flip_ex2526)]
    names = "、".join(sorted(pv.ticker.unique()))
    ref = pj if len(pj) else pv
    s = (f"同业池基准的 {len(pv)} 张（{names}）在 POOL29 上做同一核对（同 h、同层、同 z，只取起点 ≤ 2024-12，名字等权；"
         f"剔除后 {_rng(ref.pool_n_names_ex2526)} 个名字、{_rng(ref.pool_n_blocks_ex2526)} 块）：可判断方向 {len(pj)} 张，"
         f"块数 < {MIN_BLOCKS}、不判断方向 {len(pv) - len(pj)} 张。")
    s += (f"可判断的 {len(pj)} 张中，方向相反 {len(flp)} 张"
          + ("（" + "、".join(f"{k} {len(g)} 张" for k, g in flp.groupby("ticker")) + "）" if len(flp) else "") + "。")
    if len(flp):
        s += ("逐张：" + "；".join(
            f"{r.ticker} {r.expiry} K{r.strike:g}（市场 {pct(r.mkt, 3)}，池中性 全期 {pct(r.pool_dn, 3)}、剔除后 {pct(r.pool_dn_ex2526, 3)}）"
            for r in flp.sort_values(["ticker", "expiry", "strike"]).itertuples()) + "。"
            "按 §13.0.1，这些合约相对池中性历史的高低取决于样本是否含 2025–26，不能据全期结论判断方向。")
    return s


def undecidable_text(vs: pd.DataFrame) -> str:
    """本名基准下全部合约都无法做剔除 2025–26 核对的名字（由数据列出，不预设原因）。"""
    own = vs[vs.basis == "本名"]
    bad = [(k, g) for k, g in own.groupby("ticker") if (g.ex2526_flag.fillna("") != "").all()]
    if not bad:
        return ""
    return ("“无法判断”的名字（" + "、".join(f"{k} 剔除后 {_rng(g.n_blocks_ex2526)} 块" for k, g in bad)
            + f"，起点 ≤ 2024-12 的季度块数 < {MIN_BLOCKS}）不是“结论稳健”，而是无法用 2025 年前的数据检验。")


def jump_split(r_d, r_d1) -> dict:
    """J = r_d + r_{d+1}（§5 两日对数收益）；返回事件数与 Σr_d²/ΣJ²、Σr_{d+1}²/ΣJ²。"""
    r_d, r_d1 = np.asarray(r_d, float), np.asarray(r_d1, float)
    ok = np.isfinite(r_d) & np.isfinite(r_d1)
    r_d, r_d1 = r_d[ok], r_d1[ok]
    den = float(np.sum((r_d + r_d1) ** 2))
    if not len(r_d) or den <= 0:
        return {"n": int(len(r_d)), "share_d": np.nan, "share_d1": np.nan}
    return {"n": int(len(r_d)), "share_d": float(np.sum(r_d ** 2) / den), "share_d1": float(np.sum(r_d1 ** 2) / den)}


def jump_split_data(close: pd.DataFrame, tickers=None) -> dict:
    """已公布财报（d ≥ SAMPLE_START、d+1 ≤ ASOF）的 r_d = ln(C_d/C_{d−1})、r_{d+1} = ln(C_{d+1}/C_d)，close 口径。"""
    rd, rd1 = [], []
    for tk in (tickers or common.POOL):
        w = common.event_windows(tk)
        w = w[(w.d >= SAMPLE_START) & (w.d1 <= ASOF)]
        c = close[tk]
        cp, cd, c1 = (c.reindex(pd.DatetimeIndex(w[k])).to_numpy() for k in ("d_prev", "d", "d1"))
        rd += list(np.log(cd / cp))
        rd1 += list(np.log(c1 / cd))
    return jump_split(rd, rd1)


def jump_split_text(js: dict, n_names: int) -> str:
    return (f"{n_names} 只 {js['n']} 次已公布财报（d ≥ {SAMPLE_START.date()}、d+1 ≤ {ASOF.date()}，close）中，"
            f"d 日对数收益平方和占 J 平方和的 {pct(js['share_d'], 1)}，d+1 日占 {pct(js['share_d1'], 1)}"
            "（两者之和与 100% 的差是交叉项 2·r_d·r_{d+1}）。")


def write_report(grid, vs, drift, cov, nos, manifest):
    L = []
    A = L.append
    A("# cc14 §14 历史赔付对照（只用价格）")
    A("")
    A(f"由 `src/cc14/study/hist_payoff.py` 生成（{manifest['run_at_utc']} UTC）。规格见 `research/cc14/MODEL_SPEC.md` v0.3 §14。"
      "本文所有数字来自同目录的 `payoff_grid.csv`、`payoff_vs_market.csv`、`drift_by_period.csv`、`no_sample.csv`。")
    A("")
    A("## 0. 选择偏差声明（§14 第 5 条）")
    A("")
    A(f"**{SELECTION_BIAS}**")
    A("")
    ew = manifest["params"]["sigma_selection_eval_window"]
    A(f"另外：漂移中性口径是事后诊断，不可实现（ĝ 用了分段内的全部收益）；σ̂ 的方法选择用了 {ew[0]} 至 {ew[1]} 的数据"
      f"（`research/cc14/vol/selection.json` eval_window），与本对照期（起点 {manifest['params']['first_start']} 至终点 {ASOF.date()}）重叠，属选择前视。")
    A("")
    # ---- 要点（全部由下文表格的同一数据生成；评价用语由 *_text 函数按数据给出）
    A("## 要点")
    A("")
    gz = grid[(grid.strike_type == "z") & (grid.strike_param == 1.0)].set_index(["ticker", "h", "period", "stratum"])
    mem = manifest["pooled_members"]
    for h in H_BASE:
        dH, dC = mem[str(h)]["HOLD14_8Q"]["dropped"], mem[str(h)]["CTRL14_8Q"]["dropped"]
        for per in ("all", "P3"):
            a8, aa = gz.loc[("HOLD14_8Q", h, per, "none")], gz.loc[("HOLD14", h, per, "none")]
            b8, bb = gz.loc[("CTRL14_8Q", h, per, "none")], gz.loc[("CTRL14", h, per, "none")]
            blk = f"（{int(a8.n_blocks)} 块" + (f"，< {MIN_BLOCKS}，不报 CI" if a8.n_blocks < MIN_BLOCKS else "") + "）"
            A(f"- h = {h}、z = 1.0、不含财报、{PERIOD_LABEL[per]}{blk}、名字等权：" + pooled_text("十四只合并", a8, aa, dH) + "。"
              + pooled_text("对照组", b8, bb, dC) + "。")
    for h in H_BASE:
        dH = mem[str(h)]["HOLD14_8Q"]["dropped"]
        A(f"- 财报层（h = {h}、z = 1.0、全期、中性、名字等权）：" + strata_pool_text(gz, h, dH) + "当前合约只与同层比较。")
    A("- " + stratum_count_text(vs))
    ne = nos[nos.level == "name_h"] if len(nos) else nos
    if len(ne):
        A("- 无样本的 (名字, h)：" + "；".join(f"{tk} h = {', '.join(str(int(x)) for x in sorted(g.h))}"
                                             for tk, g in ne.groupby("ticker", sort=False)) + "（原因见 §2.1）。")
    A("- " + basis_count_text(vs))
    A("- " + raw_dn_text(vs[vs.basis == "本名"]))
    A("- " + ex2526_own_text(vs))
    pv = vs[vs.basis == "同业池"]
    if len(pv):
        A("- " + ex2526_pool_text(vs))
    A("")
    A("## 1. 口径")
    A("")
    A(f"- σ̂_t：`selection.json` 选出的最佳纯价格方法 **{manifest['params']['sigma_method']}**，h ≤ 30 用 21 日预测，h > 30 用 42 日预测；只用 t 及以前的数据。")
    A(f"- h：基准 {list(H_BASE)}，加当前候选合约的交易日数 {manifest['params']['h_candidates']}（25–70 日历日到期，`common.sessions_between`）。")
    A(f"- 行权价：z 网格 K = S·exp(z·σ̂_t·√(h/252))，z ∈ {{{', '.join(f'{z:g}' for z in Z_GRID)}}}；"
      f"固定价外 {'/'.join(f'{100 * x:g}' for x in OTM_GRID)}% 只逐名报告。")
    A("- 赔付 = (S_{t+h} − K)^+/S_t，价格为拆股调整、不含股息的收盘价（期权实际参照的价格）。每个交易日一个起点，窗口重叠。")
    A("- 漂移中性：S_{t+h} × exp(−Σ ĝ_p/252 + μ1_t·h/252)，ĝ_p 为该名字分段 p 的年化对数收益均值 + ½σ²（adj_close，含财报日），"
      f"μ1_t = r_t + β_t·{100 * ERP:g}%（β 为 {common.BETA_WEEKS} 周周 β，截到 [{common.BETA_CLIP[0]:g}, {common.BETA_CLIP[1]:g}]，"
      f"不足 {common.BETA_MIN_WEEKS} 周用同日同业中位数）。")
    fs = [x for x in cov.first_start if x != "—"]
    A(f"- 起点：{SAMPLE_START.date()} 之后、first_valid 之后满 {ENTRY_LAG} 个交易日、σ̂_t 有值（h = 21 的最早起点 {min(fs)}）；"
      f"WDC 剔除跨 {WDC_SPIN.date()} 分拆日的窗口。")
    A("- 财报分层（§5 两日窗 {d, d+1} 与窗口 (t, t+h] 的交集）：**不含财报** = 窗内无任何 d、d+1；"
      "**含完整财报窗** = 至少一次财报的 d 与 d+1 都在窗内（整个跳空 J = ln(C_{d+1}/C_{d−1}) 在窗内）；"
      "**只含一日** = 有财报窗日但没有完整的一次，即起点恰为 d（窗内含 d+1、不含 d）或终点恰为 d（窗内含 d、不含 d+1）；"
      "旧口径“含财报任一日” = 后两层之和，只作参考。当前合约按同一规则分层（(ASOF, e] 内 d 与 d+1 都在 → 含完整财报窗），只与同层历史比较。")
    A(f"- 推断：起点所在季度为块，自助 {N_BOOT} 次；块数 < {MIN_BLOCKS} 不报 CI，标“样本不足”，附同业池（POOL29，名字等权）同格值；无起点标“无样本”。")
    dev = vs.groupby("ticker").S_chain_dev.agg(lambda x: float(np.nanmax(np.abs(x))))
    big = dev[dev > S_CHAIN_WARN]
    A(f"- 市场量 = (b·e^{{rT}} − f)/S，S 取 {ASOF.date()} 未复权收盘 close_raw（§1 v0.3）。链文件 underlying_price 只作核对："
      f"十四只的最大偏离 {pct(float(dev.max()), 3)}（{dev.idxmax()}）" +
      (f"，超过 {pct(S_CHAIN_WARN, 0)} 报警线的：" + "、".join(f"{k} {pct(v, 2)}" for k, v in big.items()) if len(big)
       else f"，都在 {pct(S_CHAIN_WARN, 0)} 报警线内") + "。"
      f"z = ln(K/S)/(σ_P·√(N/252))，σ_P 为 {ASOF.date()} 的 {manifest['params']['sigma_method']}。历史量在该 z 上逐起点直接计算（不是网格插值；插值值另列在 `interp_*` 列作核对）。")
    A("- 历史赔付不含被行权后的买回成本 c_R1 与提前行权，也不含期权费用以外的摩擦；市场量已扣 f。")
    pb = manifest["period_blocks"]
    A(f"- {PERIOD_LABEL['P3']} 段共 {pb['P3']['n_blocks']} 个日历季度（{pb['P3']['first_q']}–{pb['P3']['last_q']}）"
      + (f"，< {MIN_BLOCKS}，按规则该段所有格都不报 CI、标“样本不足”，同业池参考也是 {pb['P3']['n_blocks']} 块"
         if pb['P3']['n_blocks'] < MIN_BLOCKS else "")
      + f"；{PERIOD_LABEL['P2']} 段 {pb['P2']['n_blocks']} 块"
      + (f"，报 CI 的下限是 {MIN_BLOCKS} 块，块数在下限附近时百分位块自助 CI 可能偏窄，只作参考"
         if pb['P2']['n_blocks'] <= MIN_BLOCKS + 1 else "")
      + "。" + ci_width_note(grid) + "分段结论只看点估计的方向。")
    A("")
    # ---- 样本覆盖
    A("## 2. 样本覆盖")
    A("")
    A("h = 21，全部起点：")
    A("")
    A("| 名字 | 首个起点 | 起点–2022-12 | 2023–24 | 2025–26 | 全期起点 / 季度块 | 含完整财报窗 | 只含一日 | 不含财报 |")
    A("|---|---|---|---|---|---|---|---|---|")
    for r in cov.itertuples():
        A(f"| {r.ticker} | {r.first_start} | {r.n_P1} | {r.n_P2} | {r.n_P3} | {r.n_all} / {r.q_all} | "
          f"{pct(r.earn2_share, 0)} | {pct(r.earn1_share, 0)} | {pct(r.none_share, 0)} |")
    A("")
    A("### 2.1 无样本的 (名字, h)")
    A("")
    ne = nos[nos.level == "name_h"] if len(nos) else nos
    if not len(ne):
        A("无：每个 (名字, h) 都至少有一个起点。")
    else:
        A(f"下列 (名字, h) 在全期、全部财报层都没有起点（逐格原因由起点漏斗计算，`no_sample.csv` level = name_h，共 {len(ne)} 格）。"
          f"h 集合为 {manifest['params']['h_all']}。")
        A("")
        A("| 名字 | h | 原因 |")
        A("|---|---|---|")
        for r in ne.sort_values(["group", "ticker", "h"]).itertuples():
            A(f"| {r.ticker} | {int(r.h)} | {r.reason} |")
    A("")
    sub = nos[nos.level == "sub"] if len(nos) else nos
    A("### 2.2 有起点、但某些分段 × 财报层为空的格")
    A("")
    if not len(sub):
        A("无。")
    else:
        A(f"共 {len(sub)} 格（`no_sample.csv` level = sub，逐格一行；上表的 (名字, h) 不重复列出）。下表把同一名字、分段、原因的格合并为一行：")
        A("")
        A("| 名字 | 分段 | 财报层 | h | 原因 |")
        A("|---|---|---|---|---|")
        order = {k: j for j, k in enumerate(STRATA)}
        for (tk, per, why), g in sub.groupby(["ticker", "period", "reason"], sort=False):
            hs_by = {st: tuple(sorted(int(x) for x in gg.h)) for st, gg in g.groupby("stratum")}
            if len(set(hs_by.values())) == 1:
                items = [(sorted(hs_by, key=order.get), next(iter(hs_by.values())))]
            else:
                items = [([st], hh) for st, hh in sorted(hs_by.items(), key=lambda x: order[x[0]])]
            for sts, hh in items:
                stl = "全部各层" if set(sts) == set(STRATA) else "、".join(STRATUM_SHORT[x] for x in sts)
                A(f"| {tk} | {PERIOD_LABEL[per]} | {stl} | {', '.join(map(str, hh))} | {why} |")
    A("")
    # ---- 主表
    for h in (21, 42):
        A(f"## {3 if h == 21 else 4}. 逐名：h = {h}，全期，z = 0.5 与 1.0（赔付占 S 的 %，[95% CI]）")
        A("")
        A("原始 = 实际赔付；中性 = 漂移中性赔付。标“不足”的格不报 CI，括号内为 POOL29 同格参考值。")
        A("")
        A("| 名字 | 层 | 起点/块 | z=0.5 原始 | z=0.5 中性 | z=1.0 原始 | z=1.0 中性 | P(行权) z=1.0 原始/中性 |")
        A("|---|---|---|---|---|---|---|---|")
        g = grid[(grid.h == h) & (grid.period == "all") & (grid.strike_type == "z")]
        for tk in list(common.TICKERS14) + GROUP_KEYS:
            for st in ("none", "earn2", "earn1"):
                a = g[(g.ticker == tk) & (g.stratum == st)].set_index("strike_param")
                if a.empty:
                    continue
                r5, r1 = a.loc[0.5].to_dict(), a.loc[1.0].to_dict()
                if r1["flag"] == "无样本":
                    A(f"| {tk} | {STRATUM_SHORT[st]} | 0/0 | 无样本 | | | | |")
                    continue
                tag = "（不足）" if r1["flag"] == "样本不足" else ""

                def cellv(r, a_):
                    s = pct_ci(r, a_)
                    if r["flag"] == "样本不足" and f"ref_pool_{a_}" in r and np.isfinite(r.get(f"ref_pool_{a_}", np.nan)):
                        s += f"（池 {100 * r[f'ref_pool_{a_}']:.2f}）"
                    return s
                A(f"| {tk} | {STRATUM_SHORT[st]} | {int(r1['n_starts'])}/{int(r1['n_blocks'])}{tag} | {cellv(r5, 'raw')} | {cellv(r5, 'dn')} | "
                  f"{cellv(r1, 'raw')} | {cellv(r1, 'dn')} | {pct(r1['p_itm_raw'], 0)}/{pct(r1['p_itm_dn'], 0)} |")
        A("")
    # ---- 固定价外（逐名，不合并）
    A("## 4b. 逐名固定价外：h = 42，全期（原始 / 中性，占 S 的 %）")
    A("")
    A("| 名字 | 层 | 起点/块 | 价外 5% | 价外 10% | 价外 15% | 价外 20% |")
    A("|---|---|---|---|---|---|---|")
    g = grid[(grid.h == 42) & (grid.period == "all") & (grid.strike_type == "otm")]
    for tk in common.TICKERS14:
        for st in ("none", "earn2", "earn1"):
            a = g[(g.ticker == tk) & (g.stratum == st)].set_index("strike_param")
            if a.empty or a.iloc[0]["flag"] == "无样本":
                A(f"| {tk} | {STRATUM_SHORT[st]} | 0/0 | 无样本 | | | |")
                continue
            r0 = a.iloc[0]
            tag = "（不足）" if r0["flag"] == "样本不足" else ""
            A(f"| {tk} | {STRATUM_SHORT[st]} | {int(r0['n_starts'])}/{int(r0['n_blocks'])}{tag} | " + " | ".join(
                f"{100 * a.loc[x, 'raw_mean']:.2f} / {100 * a.loc[x, 'dn_mean']:.2f}" for x in OTM_GRID) + " |")
    A("")
    A("CI 与 h = 21、候选期限的格见 `payoff_grid.csv`（strike_type = otm）。")
    A("")
    # ---- 分段：合并组
    A("## 5. 分段：合并组（名字等权），z = 1.0，不含财报层")
    A("")
    A(f"HOLD14、CTRL14 含全部有样本的名字；HOLD14_8Q、CTRL14_8Q 只含该 h 上全样本季度块数 ≥ {MIN_BLOCKS} 的名字（剔除的名字与块数见 `payoff_grid.csv` 的 excluded_lt8 列）。"
      "名字数 = 该格有起点的名字数。")
    A("")
    A("| 组 | h | 分段 | 名字数 | 块数 | 原始 | 中性 | 漂移部分 |")
    A("|---|---|---|---|---|---|---|---|")
    g = grid[(grid.ticker.isin(GROUP_KEYS)) & (grid.strike_param == 1.0) & (grid.stratum == "none") & grid.h.isin(H_BASE)]
    for gname in GROUP_KEYS:
        for h in H_BASE:
            for per in ("P1", "P2", "P3", "all"):
                r = g[(g.ticker == gname) & (g.h == h) & (g.period == per)]
                if r.empty:
                    continue
                r = r.iloc[0].to_dict()
                A(f"| {gname} | {h} | {PERIOD_LABEL[per]} | {int(r['n_names'])} | {int(r['n_blocks'])} | {pct_ci(r, 'raw')} | "
                  f"{pct_ci(r, 'dn')} | {pct_ci(r, 'drift')} |")
    A("")
    A("漂移部分 = 原始 − 中性；CI 同一批自助抽样。")
    A("")
    # ---- 与市场对照
    A("## 6. 当前候选合约：市场权利金 vs 历史赔付")
    A("")
    A("逐合约见 `payoff_vs_market.csv`。下表每只一行：候选数；以漂移中性历史赔付为比较基准（本名块数 ≥ 8 用本名，否则用 POOL29）时，"
      "市场量高于历史量的合约数；(市场 − 中性历史) 的 CI（同一基准）整体在 0 以上 / 以下的合约数；全期与“剔除 2025–26”结论方向相反的合约数（在各合约自己的基准上核对：本名基准用本名起点 ≤ 2024-12 的子样本，同业池基准用 POOL29 起点 ≤ 2024-12 的子样本、名字等权；剔除后块数 < 8 记“无法判断”）；"
      "最大 (市场 − 中性历史) 的合约。")
    A("")
    A("| 名字 | 层级 | 候选数 | 基准 | 市场 > 中性历史 | 差的 CI>0 / CI<0 | 市场 > 原始历史（同一基准） | 与剔除 2025–26 方向相反 | 最大差的合约（K, 到期, 市场 %, 中性历史 %, 原始历史 %） |")
    A("|---|---|---|---|---|---|---|---|---|")
    for tk in common.TICKERS14:
        v = vs[vs.ticker == tk]
        if v.empty:
            A(f"| {tk} | | 0 | | | | | | |")
            continue
        basis = "/".join(sorted(v.basis.unique()))
        n_pos = int((v.edge_basis_dn > 0).sum())
        ci_pos = int((v.edge_basis_dn_ci_lo > 0).sum())
        ci_neg = int((v.edge_basis_dn_ci_hi < 0).sum())
        raw_pos = int((v.edge_basis_raw > 0).sum())
        fparts = []
        for bs, vo in v.groupby("basis", sort=False):
            n_flip = int(vo.sign_flip_ex2526.fillna(False).astype(bool).sum())
            n_nj = int((vo.ex2526_flag != "").sum())
            nb_ex = vo.n_blocks_ex2526 if bs == "本名" else vo.pool_n_blocks_ex2526
            if n_nj == len(vo):
                f_ = f"无法判断（剔除后 {int(nb_ex.fillna(0).max())} 块）"
            else:
                f_ = f"{n_flip}" + (f"（另 {n_nj} 张样本不足）" if n_nj else "")
            fparts.append(f_ if bs == "本名" else f"{f_}（同业池基准核对）")
        flips = "；".join(fparts)
        b = v.loc[v.edge_basis_dn.idxmax()]
        hist_raw = b.hist_raw if b.basis == "本名" else b.pool_raw
        hist_dn = b.hist_dn if b.basis == "本名" else b.pool_dn
        A(f"| {tk} | {v.tier.iloc[0]} | {len(v)} | {basis} | {n_pos} | {ci_pos} / {ci_neg} | {raw_pos} | {flips} | "
          f"{b.strike:g}, {b.expiry}, {pct(b.mkt)}, {pct(hist_dn)}, {pct(hist_raw)} |")
    A("")
    tot = len(vs)
    A(f"合计 {tot} 张候选，各按自己的基准：市场量高于中性历史 {int((vs.edge_basis_dn > 0).sum())} 张；差的 CI 整体在 0 以上 "
      f"{int((vs.edge_basis_dn_ci_lo > 0).sum())} 张、整体在 0 以下 {int((vs.edge_basis_dn_ci_hi < 0).sum())} 张；"
      f"市场量高于原始历史 {int((vs.edge_basis_raw > 0).sum())} 张。")
    A("")
    A("按财报层与到期分组（本名全期中性口径可用的合约；中位数，占 S 的 %；各格名字构成不同，只作概览）：")
    A("")
    A("| 层 | 到期 | 张数 | 市场量中位数 | 中性历史中位数 | 原始历史中位数 | 市场 > 中性历史 |")
    A("|---|---|---|---|---|---|---|")
    vv = vs[vs.basis == "本名"]
    for (st, e), g in vv.groupby(["stratum", "expiry"]):
        A(f"| {STRATUM_SHORT[st]} | {e} | {len(g)} | {pct(g.mkt.median())} | {pct(g.hist_dn.median())} | "
          f"{pct(g.hist_raw.median())} | {int((g.edge_dn > 0).sum())} |")
    A("")
    A("跨财报合约：同层（按 (ASOF, e] 与财报窗的交集分层）与旧“含财报任一日”层的本名全期中性历史对照（中位数，占 S 的 %）：")
    A("")
    A("| 名字 | 层 | 张数 | 同层中性历史 | 旧“任一日”层中性历史 | 同层起点数 | 旧层起点数 | (市场 − 中性历史) 符号改变 |")
    A("|---|---|---|---|---|---|---|---|")
    ea = vs[(vs.stratum != "none") & vs.hist_dn.notna()]
    for (tk, st), g in ea.groupby(["ticker", "stratum"], sort=False):
        chg = int((np.sign(g.mkt - g.hist_dn) != np.sign(g.mkt - g.hist_dn_earn_any)).sum())
        A(f"| {tk} | {STRATUM_SHORT[st]} | {len(g)} | {pct(g.hist_dn.median())} | {pct(g.hist_dn_earn_any.median())} | "
          f"{int(g.n_starts.median())} | {int(g.n_starts_earn_any.median())} | {chg} |")
    if not len(ea):
        A("| — | | 0 | | | | | |")
    A("")
    A("读法：")
    A("- 这是“同一 z、同一期限、同一财报层下，过去的平均赔付”与“今天的权利金”的比较，不是完整的 E[X]：未含 c_R1、μ 观点、跳空尺度的时点差异。")
    A("- 本名中性历史低于市场量，只说明按 σ̂ 标准化后的历史波动与跳空不足以吃掉这份权利金；是否卖出仍按 §6 的 μ* 与 §9 判定。")
    A("- “与剔除 2025–26 方向相反”非零的名字，结论依赖 2025–26 段，按 §13.0 第 1 条须单独说明。" + undecidable_text(vs))
    A("")
    # ---- 漂移
    A("## 7. 各名字分段漂移 ĝ（年化，adj_close，含财报日）")
    A("")
    A("| 名字 | 起点–2022-12 | 2023–24 | 2025–26 | 全期 |")
    A("|---|---|---|---|---|")
    dp = drift.set_index(["ticker", "period"])
    for tk in common.POOL:
        vals = [dp["ghat"].get((tk, p), np.nan) for p in ("P1", "P2", "P3", "all")]
        A(f"| {tk} | " + " | ".join(pct(x, 0) for x in vals) + " |")
    A("")
    A("## 8. 与规格的偏离")
    A("")
    for x in manifest["deviations"]:
        A(f"- {x}")
    A("")
    A("## 9. 文件")
    A("")
    for k, v in manifest["outputs"].items():
        A(f"- `{k}`：{v.get('rows', '')} 行" if v.get("rows") is not None else f"- `{k}`")
    A("- `research/cc14/hist/run_manifest.json`：输入与代码 sha256、参数、合并组成员、时间")
    (OUT / "HIST_PAYOFF.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def _period_bounds(per: str):
    for k, a, b in PERIODS:
        if k == per:
            return a, b
    return pd.Timestamp("1900-01-01"), pd.Timestamp("2100-01-01")


def no_sample_table(grid: pd.DataFrame, frames: dict, funnel: dict) -> pd.DataFrame:
    """所有 n_starts = 0 的格及其原因（由起点漏斗与财报窗现场计算）。
    level = "name_h"：该 (名字, h) 全期、全部层都无起点；level = "sub"：(名字, h) 有起点，但某 (分段, 财报层) 为空。"""
    z = grid[(grid.strike_type == "z") & (grid.strike_param == Z_GRID[0])]
    rows = []
    full_empty = set()
    for r in z[(z.period == "all") & (z.stratum == "all") & (z.n_starts == 0)].itertuples():
        if r.ticker in GROUP_KEYS:
            rows.append({"level": "name_h", "ticker": r.ticker, "h": r.h, "period": "all", "stratum": "all",
                         "reason": "组内所有名字在该 h 上都无起点"})
            full_empty.add((r.ticker, r.h))
            continue
        fn = funnel[(r.ticker, r.h)]
        full_empty.add((r.ticker, r.h))
        steps = [k for k, _ in FUNNEL_STEPS]
        k0 = next((k for k in steps if fn.get(k, 0) == 0), None)
        if k0 in ("n_after_entry", "n_end_le_asof"):
            why = (f"首个合格起点 {fn['first_entry']}（上市/复牌 {fn['first_valid']} 后满 {ENTRY_LAG} 个交易日，且不早于 "
                   f"{SAMPLE_START.date()}）到 ASOF {ASOF.date()} 共 {fn['sessions_entry_to_asof']} 个交易日，< h = {r.h}，"
                   f"任何起点的终点都晚于 ASOF")
        elif k0 == "n_sigma":
            why = f"σ̂_t 首个有值日 {fn.get('sigma_first') or '无'} 晚于最后可用起点 {fn['last_start']}"
        else:
            why = f"起点漏斗在“{dict(FUNNEL_STEPS)[k0]}”一步降为 0"
        rows.append({"level": "name_h", "ticker": r.ticker, "h": r.h, "period": "all", "stratum": "all", "reason": why,
                     **{k: fn.get(k) for k in ["first_valid", "first_entry", "last_start", "sessions_entry_to_asof"] + steps}})
    for r in z[(z.n_starts == 0) & ~((z.period == "all") & (z.stratum == "all"))].itertuples():
        if (r.ticker, r.h) in full_empty:
            continue
        if r.ticker in GROUP_KEYS:
            why = "组内所有名字该格都无起点"
        else:
            df = frames[r.ticker][r.h]
            a, b = _period_bounds(r.period)
            dp = df[select(df, r.period, "all")]
            if not len(dp):
                first, last = df.date.min(), df.date.max()
                if first > b:
                    why = f"首个合格起点 {first.date()} 晚于本段末 {b.date()}（上市/复牌 {funnel[(r.ticker, r.h)]['first_valid']}）"
                elif last < a:
                    why = f"最后可用起点 {last.date()} 早于本段首日 {a.date()}"
                else:
                    why = f"起点 {first.date()}–{last.date()} 在本段内无一落入"
            else:
                n = len(dp)
                w = common.event_windows(r.ticker)
                lo, hi = dp.date.min(), dp.end.max()
                nev = int((((w.d > lo) & (w.d <= hi)) | ((w.d1 > lo) & (w.d1 <= hi))).sum())   # 与窗口区间相交的财报次数
                if r.stratum in ("earn", "earn2", "earn1") and nev == 0:
                    ev_past = w[w.d1 <= ASOF]
                    why = (f"窗口覆盖的 {lo.date()} 起至 ASOF 之间没有任何 §5 财报窗日"
                           + (f"（上市后尚未公布过财报，下一次 {w[w.d > ASOF].d.min().date()}）" if not len(ev_past) and (w.d > ASOF).any()
                              else "（上市后尚未公布过财报）" if not len(ev_past) else f"（最近一次 d = {ev_past.d.max().date()}）"))
                elif r.stratum == "none":
                    why = f"该段 {n} 个起点的窗口都含财报窗日"
                elif r.stratum == "earn2":
                    why = f"该段 {n} 个起点中没有窗口同时含某次财报的 d 与 d+1（{nev} 次财报窗与窗口只部分相交）"
                elif r.stratum == "earn1":
                    why = f"该段 {n} 个起点中没有起点恰为某次 d、也没有终点恰为某次 d（期内 {nev} 次财报窗都完整落在窗内或窗外）"
                else:
                    why = f"该段 {n} 个起点都不属于此层"
        rows.append({"level": "sub", "ticker": r.ticker, "h": r.h, "period": r.period, "stratum": r.stratum, "reason": why})
    out = pd.DataFrame(rows)
    if len(out):
        out["period_label"] = out.period.map(PERIOD_LABEL)
        out["stratum_label"] = out.stratum.map(STRATUM_LABEL)
        out["group"] = np.where(out.ticker.isin(common.TICKERS14), "十四只",
                                np.where(out.ticker.isin(GROUP_KEYS), "合并组", "同业"))
    return out


def coverage(frames) -> pd.DataFrame:
    rows = []
    for tk in common.POOL:
        df = frames[tk][21]
        if not len(df):
            rows.append({"ticker": tk, "first_start": "—", "n_P1": 0, "n_P2": 0, "n_P3": 0, "n_all": 0, "q_all": 0,
                         "earn_share": np.nan, "earn2_share": np.nan, "earn1_share": np.nan, "none_share": np.nan})
            continue
        rows.append({"ticker": tk, "first_start": df.date.min().date().isoformat(),
                     **{f"n_{p}": int((df.period == p).sum()) for p in ("P1", "P2", "P3")},
                     "n_all": len(df), "q_all": int(df.q.nunique()), "earn_share": float(df.earn.mean()),
                     "earn2_share": float(df.earn2.mean()), "earn1_share": float(df.earn1.mean()),
                     "none_share": float((~df.earn).mean())})
    return pd.DataFrame(rows)


def interp_note(vs: pd.DataFrame) -> str:
    """“逐起点直接计算而非网格插值”的偏离说明；全部数字取自与市场对照表，每句一个分母。"""
    lo, hi = Z_GRID[0], Z_GRID[-1]
    n = len(vs)
    n_hi, n_lo = int((vs.z > hi).sum()), int((vs.z < lo).sum())
    n_in = n - n_hi - n_lo
    n_ip = int(vs.interp_raw.notna().sum())
    both = vs.dropna(subset=["interp_raw", "hist_raw"])
    gap = float((both.interp_raw - both.hist_raw).abs().max()) if len(both) else float("nan")
    grid_txt = "{" + ", ".join(f"{x:g}" for x in Z_GRID) + "}"
    return (f"与市场对照时，历史量在候选合约的 z 上逐起点直接计算（K_t = S_t·exp(z·σ̂_t·√(N/252))），而不是在 z 网格 {grid_txt} 上插值。"
            f"{n} 张候选合约中，z > {hi:g} 的 {n_hi} 张、z < {lo:g} 的 {n_lo} 张，网格外共 {n_hi + n_lo} 张（{(n_hi + n_lo) / n:.1%}），网格内 {n_in} 张；"
            "网格外的合约插值只能外推。直接计算对网格内外同样适用，也没有插值误差。"
            f"网格插值值另列（interp_raw、interp_dn）作核对：z ∈ [{lo:g}, {hi:g}] 且同名、同 h、同层的 {len(Z_GRID)} 个网格节点都有值时给出，共 {n_ip} 张。"
            f"这 {n_ip} 张中与直接计算的原始赔付可比的 {len(both)} 张，两者最大相差 {gap:.4f}（占现价比例）。")


def strata_compare(grid: pd.DataFrame, vs: pd.DataFrame) -> dict:
    """含完整财报窗层（earn2）与旧混合层（earn）的中性赔付对照计数；strata_note 与测试共用。"""
    z = grid[(grid.strike_type == "z") & (grid.period == "all") & ~grid.ticker.isin(GROUP_KEYS)]
    pv = z.pivot_table(index=["ticker", "h", "strike_param"], columns="stratum", values="dn_mean").dropna(subset=["earn", "earn2"])
    ea = vs[(vs.stratum == "earn2") & vs.hist_dn.notna() & vs.hist_dn_earn_any.notna()]
    lo = ea[ea.hist_dn < ea.hist_dn_earn_any]

    def hold_of(g):
        x = grid[(grid.ticker == g) & (grid.strike_type == "z") & (grid.strike_param == 1.0) & (grid.period == "all")]
        x = x.set_index(["h", "stratum"])
        return {h: (float(x.dn_mean.get((h, "earn2"), np.nan)), float(x.dn_mean.get((h, "earn"), np.nan)),
                    int(x.n_names.get((h, "earn2"), 0)), int(x.n_names.get((h, "earn"), 0))) for h in H_BASE}
    return {"cells": len(pv), "cells_lo": int((pv.earn2 < pv.earn).sum()), "cells_hi": int((pv.earn2 > pv.earn).sum()),
            "cells_eq0": int(((pv.earn2 == pv.earn) & (pv.earn2 == 0)).sum()),
            "vs": len(ea), "vs_lo": len(lo), "vs_hi": int((ea.hist_dn > ea.hist_dn_earn_any).sum()),
            "vs_eq0": int(((ea.hist_dn == ea.hist_dn_earn_any) & (ea.hist_dn == 0)).sum()),
            "vs_lo_by": lo.groupby("ticker").size().sort_values(ascending=False),
            "hold": hold_of("HOLD14_8Q"), "hold_all": hold_of("HOLD14")}


def strata_note(grid: pd.DataFrame, vs: pd.DataFrame, js: dict) -> str:
    """财报分层偏离说明：理由取定义与 J 的两日拆分（数据）；混合层与同层孰高全部由数据给出（不作方向断言）。"""
    c = strata_compare(grid, vs)

    def hold_txt(d):
        return "；".join(f"h = {h} 为 {pct(a)}（{na} 只）对 {pct(b)}（{nb} 只）" for h, (a, b, na, nb) in d.items())
    by = "、".join(f"{k} {int(n)}" for k, n in c["vs_lo_by"].items())
    return ("财报分层比 §14 第 3 条更细：把“含财报”拆成“含完整财报窗”（某次 d 与 d+1 都在窗内，earn2）与“只含一日”（earn1：起点恰为 d 或终点恰为 d），"
            "当前合约按同一规则分层、只与同层比较；旧的混合层 earn 保留作参考。"
            "理由在定义上：§5 的 J = ln(C_{d+1}/C_{d−1}) 是 d 与 d+1 两日对数收益之和，只含一日的窗口含其中一日的收益，与含完整财报窗的窗口不是同一种暴露。"
            + jump_split_text(js, len(common.POOL))
            + f"混合层与同层孰高由数据给出。z 网格、全期、单名中两层都有值的 {c['cells']} 格里，含完整财报窗层的中性赔付低于混合层 {c['cells_lo']} 格、"
            f"高于 {c['cells_hi']} 格、相等 {c['cells'] - c['cells_lo'] - c['cells_hi']} 格（其中两层都为 0 的 {c['cells_eq0']} 格）。"
            f"十四只合并（z = 1.0、全期、名字等权）含完整财报窗层对混合层：全样本块数 ≥ {MIN_BLOCKS} 的名字 {hold_txt(c['hold'])}；"
            f"含全部有样本的名字 {hold_txt(c['hold_all'])}。"
            f"{c['vs']} 张跨财报的当前合约中，同层本名中性历史高于混合层 {c['vs_hi']} 张、低于 {c['vs_lo']} 张、相等 {c['vs'] - c['vs_lo'] - c['vs_hi']} 张（其中两层都为 0 的 {c['vs_eq0']} 张）"
            + (f"（低于的：{by}）" if c["vs_lo"] else "") + "。")


def min8_note(members: dict, hs) -> str:
    """合并组成员规则的偏离说明；剔除名单与块数由 group_members 的结果给出。"""
    parts = []
    for g, lab in (("HOLD14_8Q", "十四只"), ("CTRL14_8Q", "对照组")):
        by = {}
        for h in hs:
            d = members[(g, h)][1]
            by.setdefault(blocks_txt(d) if d else "无剔除", []).append(int(h))
        parts.append(lab + "：" + "；".join(f"h = {', '.join(map(str, v))} {k}" for k, v in by.items()))
    return (f"要点中的十四只合并与对照组合并只用全样本（全期、全部层）季度块数 ≥ {MIN_BLOCKS} 的名字（逐 h 判定，同一 h 的各分段、各层用同一批名字；"
            "payoff_grid.csv 的 HOLD14_8Q、CTRL14_8Q 行），并列含全部有样本名字的值（HOLD14、CTRL14 行）。剔除的名字与全样本块数："
            + "。".join(parts) + "。理由：合并按名字等权，块数少的名字与块数多的名字同权，其均值由少数几个季度决定；"
            f"§14 第 2 条对单格规定块数 < {MIN_BLOCKS} 不报 CI，未对合并组成员作规定。POOL29 作为 §14 第 2 条的参考仍含全部 {len(common.POOL)} 只。")


def year_basis_note(frames: dict, hs) -> str:
    """μ1_t 按 h/252 年与按日历日/365 年的对数平移之差，逐起点计算。"""
    d = np.concatenate([(frames[tk][h].mu1 * (h / 252.0 - (frames[tk][h].end - frames[tk][h].date).dt.days / 365.0)).to_numpy()
                        for tk in common.POOL for h in hs if len(frames[tk][h])])
    d = np.abs(d[np.isfinite(d)])
    return ("漂移中性平移按“每日所属分段的 ĝ”逐日累加（跨段窗口分别用两段的 ĝ），μ1_t 按 h/252 年计；§13.0 用日历年 T = 日历日/365。"
            f"两种年化下 μ1_t 项的对数平移之差 |μ1_t·(h/252 − 日历日/365)|，全部 {len(d)} 个（起点, h）的中位数 {pct(float(np.median(d)), 3)}、"
            f"最大 {pct(float(d.max()), 3)}。ĝ 用 adj_close（总回报），使平移后总回报漂移 = μ1_t，价格赔付仍按 close 计。")


DEVIATIONS = [
    "层级 tier 取 data/cc14/positions.csv 的 tier_prelim（按持仓 bp 初分），映射为 §0.1 用语（A 层 / B 层 / C 层 / 不可执行）；"
    "§0.1 另有“20% 覆盖年化毛权利金 < 1 bp 降为 C 层”的规则，终层以 research/cc14/screen/ 的输出为准，本文件不重算。",
    "β_t 取 t 之前（含）最近一个周末交易日的 common.weekly_beta（每周算一次），而不是逐日重算；仍只用 t 及以前的数据。",
    "除 §14 要求的 POOL29 参考外，另报 HOLD14（十四只合并）与 CTRL14（§13.0 对照组）两个名字等权合并组"
    f"及其全样本块数 ≥ {MIN_BLOCKS} 的子组（HOLD14_8Q、CTRL14_8Q），只作选择偏差的旁证。",
    "块数不足时附的 POOL29 参考只对 z 网格行给出；固定价外不合并（§14 第 1 条），故无参考值。",
]


# ------------------------------------------------------------------ 主程序
def main():
    t0 = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    for p in [common.CC / "prices_daily.csv", common.CC / "trading_calendar.csv", common.CC / "ticker_meta.csv",
              common.CC / "earnings_dates.csv", common.CC / "positions.csv", common.DATA / "aux" / "dtb3_daily.csv",
              vol.FORECAST_CACHE, vol.SELECTION]:
        note_read(p)
    sel = vol.selection()
    assert sel["sigma_p_method"] == vol.selected_method()

    cands = candidate_calls()
    h_cand = sorted(int(x) for x in cands.N.unique())
    hs = sorted(set(H_BASE) | set(h_cand))
    print("候选合约", len(cands), "h 集合", hs, flush=True)

    sess_all = common.sessions()
    sess = sess_all[(sess_all >= SAMPLE_START - pd.Timedelta(days=400)) & (sess_all <= ASOF)]
    close = common.load_prices("close", common.POOL).reindex(sess)
    adj = common.load_prices("adj_close", common.POOL).reindex(sess)
    r0 = common._dtb3().index.min()                    # ^IRX 从 2018-01-02 起；更早的日子无起点，记 nan
    rates = np.array([common.rate(d) if d >= r0 else np.nan for d in sess])
    drift = period_drift(adj)
    print("β 表……", flush=True)
    bl = beta_table(sess)
    funnel: dict = {}
    frames = {tk: name_frames(tk, hs, sess, close, drift, bl, rates, funnel=funnel) for tk in common.POOL}
    print("起点表完成", round(time.time() - t0), "s", flush=True)

    # 漂移表：加 μ1、β 的分段均值
    extra = []
    for tk in common.POOL:
        df = frames[tk][21]
        for per in ("P1", "P2", "P3", "all"):
            m = select(df, per, "all") if len(df) else np.zeros(0, bool)
            extra.append({"ticker": tk, "period": per, "mu1_mean_h21_starts": float(df.mu1[m].mean()) if m.sum() else np.nan,
                          "beta_mean_h21_starts": float(df.beta[m].mean()) if m.sum() else np.nan,
                          "beta_peer_median_share": float(
                              bl[(bl.ticker == tk)].set_index("calc_date").beta_src.reindex(df.date[m], method="ffill").eq("peer_median").mean())
                          if m.sum() else np.nan})
    drift_out = drift.merge(pd.DataFrame(extra), on=["ticker", "period"], how="left")
    drift_out["period_label"] = drift_out.period.map(PERIOD_LABEL)

    members = group_members(frames, hs)
    grid = build_grid(frames, hs, h_cand, drift, members)
    grid = grid.reindex(columns=GRID_COLS)
    print("网格完成", len(grid), round(time.time() - t0), "s", flush=True)
    vs = build_vs_market(cands, frames, grid).reindex(columns=VS_COLS)
    print("市场对照完成", len(vs), round(time.time() - t0), "s", flush=True)

    # 规格核对：§14 第 2 条写明 CBRS 在 h = 42 上无样本
    cb = grid[(grid.ticker == "CBRS") & (grid.h == 42)]
    assert (cb.flag == "无样本").all(), "CBRS h=42 应为无样本"
    nos = no_sample_table(grid, frames, funnel)
    cov = coverage(frames)
    assert set(map(tuple, grid.loc[grid.n_starts == 0, ["ticker", "h"]].drop_duplicates().to_numpy())) <= \
        set(map(tuple, nos[["ticker", "h"]].to_numpy())), "有空格未列入 no_sample"

    # 各分段的季度块数（POOL29，h = 21，全部起点的并集）
    qall = pd.concat([frames[tk][21][["q", "period"]] for tk in common.POOL if len(frames[tk][21])])
    def qlab(q):
        return f"{int(q) // 4}Q{int(q) % 4 + 1}"
    period_blocks = {per: {"n_blocks": int(g.q.nunique()), "first_q": qlab(g.q.min()), "last_q": qlab(g.q.max())}
                     for per, g in qall.groupby("period")}
    # earn2 中另含一次“只含一日”财报的窗口数（偏离说明用）
    def _mixed(df):
        return int((df.earn2 & ((df.n_ex - 2 * df.n_full) > 0)).sum())
    n_mixed = {int(h): sum(_mixed(frames[tk][h]) for tk in common.POOL if len(frames[tk][h])) for h in hs}
    n_earn2 = {int(h): int(sum(frames[tk][h].earn2.sum() for tk in common.POOL if len(frames[tk][h]))) for h in hs}
    first_start = min(x for x in cov.first_start if x != "—")
    wr = (common.load_prices("close_raw", ["WDC"])["WDC"] / common.load_prices("close", ["WDC"])["WDC"]).dropna()
    wdc_factor = float(wr[wr.index < WDC_SPIN].iloc[-1] / wr[wr.index >= WDC_SPIN].iloc[0])
    js = jump_split_data(close)
    deviations = [interp_note(vs), strata_note(grid, vs, js), min8_note(members, hs), year_basis_note(frames, hs)] + DEVIATIONS + [
        f"起点另限 {SAMPLE_START.date()} 之后（财报日文件起点，否则无法分层）；{vol.selected_method()} 最早在 {first_start} 有值"
        "（h = 21 的最早起点），实际起点从该日开始。",
        f"WDC 剔除跨 {WDC_SPIN.date()}（SanDisk 分拆）的窗口，沿用 §13.1；close 在该日把分拆当作 {wdc_factor:.3f} 拆股处理"
        "（close_raw / close 在分拆前后之比），期权实际按调整后交割物结算。",
        "“含完整财报窗”层按“至少一次 d 与 d+1 都在窗内”判定，不要求窗内没有另一次财报的单日；同时含另一次单日的窗口占该层起点："
        + "；".join(f"h = {h} {n_mixed[h]} / {n_earn2[h]}" for h in sorted(n_mixed)) + "（全部 29 只合计）。"]

    files = {"research/cc14/hist/payoff_grid.csv": grid, "research/cc14/hist/payoff_vs_market.csv": vs,
             "research/cc14/hist/drift_by_period.csv": drift_out, "research/cc14/hist/no_sample.csv": nos}
    for k, df in files.items():
        df.to_csv(ROOT / k, index=False, float_format="%.10g")
    manifest = {
        "script": "src/cc14/study/hist_payoff.py",
        "spec": "research/cc14/MODEL_SPEC.md v0.3 §14",
        "run_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "asof": ASOF.date().isoformat(),
        "inputs_sha256": READ_FILES,
        "code_sha256": {rel(p): sha256(p) for p in CODE_FILES},
        "params": {"sigma_method": vol.selected_method(), "sigma_h_map": "h<=30 -> 21, h>30 -> 42",
                   "h_base": list(H_BASE), "h_candidates": h_cand, "h_all": hs,
                   "strata": {k: STRATUM_LABEL[k] for k in STRATA}, "tier_label": TIER_LABEL, "z_grid": list(Z_GRID), "otm_grid": list(OTM_GRID),
                   "entry_lag_sessions": ENTRY_LAG, "sample_start": SAMPLE_START.date().isoformat(),
                   "n_boot": N_BOOT, "min_blocks": MIN_BLOCKS, "ci": list(CI), "seed": SEED,
                   "dte_window": [DTE_MIN, DTE_MAX], "min_bid": MIN_BID, "fee": FEE, "erp": ERP,
                   "beta_clip": list(common.BETA_CLIP), "beta_weeks": common.BETA_WEEKS,
                   "beta_min_weeks": common.BETA_MIN_WEEKS, "rate_asof": float(common.rate(ASOF)),
                   "periods": {k: [str(a.date()), str(b.date())] for k, a, b in PERIODS},
                   "groups": GROUPS, "min8_groups": MIN8, "wdc_excluded_spin": WDC_SPIN.date().isoformat(),
                   "sigma_selection_eval_window": list(sel.get("eval_window", [])), "first_start": first_start},
        "pooled_members": {str(h): {g: {"kept": members[(g, h)][0], "dropped": members[(g, h)][1]} for g in GROUP_KEYS}
                           for h in hs},
        "jump_split": js,
        "deviations": deviations,
        "period_blocks": period_blocks,
        "counts": {"candidates": int(len(vs)), "grid_rows": int(len(grid)),
                   "starts_h21_total": int(sum(len(frames[t][21]) for t in common.POOL)),
                   "vs_basis_own": int((vs.basis == "本名").sum()), "vs_basis_pool": int((vs.basis == "同业池").sum()),
                   "vs_sign_flip_ex2526": int(vs.sign_flip_ex2526.fillna(False).astype(bool).sum()),
                   "vs_sign_flip_ex2526_own": int((vs.sign_flip_ex2526.fillna(False).astype(bool) & (vs.basis == "本名")).sum()),
                   "vs_sign_flip_ex2526_pool": int((vs.sign_flip_ex2526.fillna(False).astype(bool) & (vs.basis == "同业池")).sum()),
                   "vs_sign_flip_ex2526_pool_by_ticker": {k: int(n) for k, n in vs[vs.sign_flip_ex2526.fillna(False).astype(bool)
                                                          & (vs.basis == "同业池")].groupby("ticker").size().items()},
                   "vs_own_ex2526_insufficient": int(((vs.basis == "本名") & (vs.ex2526_flag != "")).sum()),
                   "vs_pool_ex2526_insufficient": int(((vs.basis == "同业池") & (vs.ex2526_flag != "")).sum()),
                   "vs_by_stratum": {k: int(n) for k, n in vs.groupby("stratum").size().items()},
                   "no_sample_name_h": [[t, int(h)] for t, h in nos.loc[nos.level == "name_h", ["ticker", "h"]].to_numpy()],
                   "no_sample_sub_cells": int((nos.level == "sub").sum()),
                   "earn2_with_extra_single_day": n_mixed, "earn2_starts": n_earn2},
        "outputs": {k: {"rows": int(len(df))} for k, df in files.items()},
        "runtime_s": None,
    }
    write_report(grid, vs, drift_out, cov, nos, manifest)
    for k in list(manifest["outputs"]) + ["research/cc14/hist/HIST_PAYOFF.md"]:
        manifest["outputs"].setdefault(k, {})
        manifest["outputs"][k]["sha256"] = sha256(ROOT / k)
    manifest["runtime_s"] = round(time.time() - t0, 1)
    (OUT / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("完成", manifest["runtime_s"], "s")


if __name__ == "__main__":
    main()
