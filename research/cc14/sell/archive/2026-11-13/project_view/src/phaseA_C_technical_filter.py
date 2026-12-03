"""Phase A 任务 C：'短期涨幅过大'技术过滤器对未来 1–2 个月被行权概率有没有预测力。

- 只用 t 及之前数据计算过滤器；'贵' = 过滤器值在自身滚动 252 日窗口内的分位数 >= 80%（另报 90%）。
- 结果变量：未来 21/42 日收益；P(close[t+T] >= S_t*(1+x)), x∈{10,12,15%}；P(窗口内最大回撤 >= 10%)。
- 显著性：移动块 bootstrap（块长 max(63, 2T)，B=1000）给差值的 95% CI 与双侧 p；
  另用非重叠子样本（步长 T、遍历 T 个起点）Welch t 检验取中位 p 作为对照。
- 分 5 个 regime 看方向稳定性。
输出：research/phaseA/C_filters_daily.csv, C_conditional_stats.csv, C_pooled_stats.csv,
      C_regime_stats.csv, C_fixed_threshold_stats.csv, C_technical_filter.md
"""
from pathlib import Path
import sys, math
import numpy as np, pandas as pd
from scipy import stats

ROOT = str(Path(__file__).resolve().parents[1])
OUT = f"{ROOT}/research/phaseA"
TICKERS = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE", "CRWV", "NBIS", "CBRS", "SOXX"]
LONG_HIST = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE"]
NEW_ISSUES = ["CRWV", "NBIS", "CBRS"]
FILTERS = ["ret21", "ret63", "z50", "z200", "rsi14", "dist52w", "max21"]
FLABEL = {"ret21": "21日收益", "ret63": "63日收益", "z50": "偏离50日线z", "z200": "偏离200日线z",
          "rsi14": "RSI14", "dist52w": "距52周高点", "max21": "21日最大单日涨幅"}
HORIZONS = [21, 42]
STRIKES = [0.10, 0.12, 0.15]
THRS = [0.80, 0.90]
WIN = 252
B = 1000
MIN_BLOCKS = 8   # 块 bootstrap 至少 8 个块才报 CI/p（块长 max(63,2T)=63/84 → 需要 ≥504/672 个交易日）
SEED = 20260927
REGIMES = [  # 与任务 B 相同的五段
    ("2018-2019", "2018-01-01", "2019-12-31", "贸易战/2018Q4 急跌+2019 修复"),
    ("2020-2021", "2020-01-01", "2021-12-31", "疫情崩盘+流动性牛市"),
    ("2022", "2022-01-01", "2022-12-31", "加息熊市"),
    ("2023-2024", "2023-01-01", "2024-12-31", "AI capex 第一段"),
    ("2025-今", "2025-01-01", "2026-09-30", "AI capex 第二段"),
]
FIXED = {"rsi14": ("rsi14>=70", 70.0), "ret21": ("ret21>=+20%", 0.20),
         "dist52w": ("距52周高<=3%", -0.03), "max21": ("21日内单日涨幅>=8%", 0.08)}  # 全部为 值 >= 阈值

rng = np.random.default_rng(SEED)
close_all = pd.read_csv(f"{ROOT}/data/prices_close.csv", index_col=0, parse_dates=True)


def compute_filters(close, minp):
    close = close.dropna()
    df = pd.DataFrame(index=close.index)
    df["close"] = close
    df["ret21"] = close / close.shift(21) - 1
    df["ret63"] = close / close.shift(63) - 1
    dev50 = close / close.rolling(50).mean() - 1
    dev200 = close / close.rolling(200).mean() - 1
    df["z50"] = dev50 / dev50.rolling(WIN, min_periods=minp).std()
    df["z200"] = dev200 / dev200.rolling(WIN, min_periods=minp).std()
    d = close.diff()
    ag = d.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    al = (-d).clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    df["rsi14"] = 100 - 100 / (1 + ag / al.replace(0, np.nan))
    df.loc[(al == 0) & ag.notna(), "rsi14"] = 100.0
    df["dist52w"] = close / close.rolling(WIN, min_periods=minp).max() - 1
    df["max21"] = close.pct_change().rolling(21).max()
    for f in FILTERS:
        df[f"{f}_pct"] = df[f].rolling(WIN, min_periods=minp).rank(pct=True)
    return df


def compute_forward(close):
    out = pd.DataFrame(index=close.index)
    for T in HORIZONS:
        fwd = close.shift(-T) / close - 1
        out[f"fwd{T}"] = fwd
        runmax = close.copy()
        mdd = pd.Series(0.0, index=close.index)
        pathmax = close.shift(-1)
        for k in range(1, T + 1):
            ck = close.shift(-k)
            runmax = np.maximum(runmax, ck)
            mdd = np.minimum(mdd, ck / runmax - 1)
            pathmax = np.maximum(pathmax, ck)
        out[f"mdd{T}"] = mdd
        out[f"pathmax{T}"] = pathmax / close - 1
        for x in STRIKES:
            out[f"hit{int(x*100)}_{T}"] = (fwd >= x).astype(float).where(fwd.notna())
        out[f"touch12_{T}"] = (out[f"pathmax{T}"] >= 0.12).astype(float).where(pathmax.notna())
        out[f"dd10_{T}"] = (mdd <= -0.10).astype(float).where(mdd.notna())
    return out


def episodes(state):
    s = np.asarray(state, bool)
    return int(s[0]) + int((s[1:] & ~s[:-1]).sum()) if len(s) else 0


def block_boot(state, ys, L, B):
    """单序列移动块 bootstrap。state bool(n,), ys {name: float(n,)}。返回 {name:(lo,hi,p)}"""
    n = len(state)
    L = max(5, min(L, n // 3)) if n < 3 * L else L
    nb = math.ceil(n / L)
    if nb < MIN_BLOCKS:   # 新股（CRWV/NBIS 只有 3–5 个块）不给显著性
        return {name: (np.nan, np.nan, np.nan) for name in ys}
    starts = rng.integers(0, n - L + 1, size=(B, nb))
    idx = (starts[:, :, None] + np.arange(L)[None, None, :]).reshape(B, -1)[:, :n]
    S = state[idx]
    ne = S.sum(1); nn = n - ne
    ok = (ne > 0) & (nn > 0)
    res = {}
    for name, y in ys.items():
        Y = y[idx]
        me = (Y * S).sum(1) / np.where(ne > 0, ne, 1)
        mn = (Y * ~S).sum(1) / np.where(nn > 0, nn, 1)
        d = (me - mn)[ok]
        if len(d) < 50:
            res[name] = (np.nan, np.nan, np.nan); continue
        lo, hi = np.percentile(d, [2.5, 97.5])
        p = min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean()))
        res[name] = (lo, hi, p)
    return res


def pooled_block_boot(S, Ys, L, B):
    """面板按日期块 bootstrap。S (n,k) 1/0/NaN；Ys {name:(n,k)}。"""
    n = S.shape[0]
    nb = math.ceil(n / L)
    acc = {name: [] for name in Ys}
    for _ in range(B):
        starts = rng.integers(0, n - L + 1, size=nb)
        idx = (starts[:, None] + np.arange(L)[None, :]).ravel()[:n]
        s = S[idx].ravel(); valid = ~np.isnan(s); s = s[valid] > 0.5
        if s.sum() == 0 or (~s).sum() == 0:
            continue
        for name, Y in Ys.items():
            y = Y[idx].ravel()[valid]
            acc[name].append(y[s].mean() - y[~s].mean())
    res = {}
    for name, v in acc.items():
        v = np.array(v)
        if len(v) < 50:
            res[name] = (np.nan, np.nan, np.nan); continue
        res[name] = (np.percentile(v, 2.5), np.percentile(v, 97.5),
                     min(1.0, 2 * min((v <= 0).mean(), (v >= 0).mean())))
    return res


def welch_offsets(state, y, T):
    ps = []
    for o in range(T):
        s = state[o::T]; yy = y[o::T]
        if s.sum() >= 5 and (~s).sum() >= 5:
            ps.append(stats.ttest_ind(yy[s], yy[~s], equal_var=False).pvalue)
    return (float(np.median(ps)) if ps else np.nan), len(ps)


def describe(state, D, T, dates, do_boot=True, welch=True):
    """state bool 数组；D 是 DataFrame（已按 valid 过滤）。"""
    fwd = D[f"fwd{T}"].values
    rec = dict(n_exp=int(state.sum()), n_not=int((~state).sum()), episodes_exp=episodes(state),
               share_exp=float(state.mean()), first_date=str(dates[0].date()), last_date=str(dates[-1].date()))
    for tag, m in (("exp", state), ("not", ~state)):
        v = fwd[m]
        if len(v) == 0:
            for k in ("fwd_mean", "fwd_med", "fwd_q25", "fwd_q75"): rec[f"{k}_{tag}"] = np.nan
            for c in ("hit10", "hit12", "hit15", "touch12", "dd10"): rec[f"{c}_{tag}"] = np.nan
            continue
        rec[f"fwd_mean_{tag}"] = v.mean(); rec[f"fwd_med_{tag}"] = np.median(v)
        rec[f"fwd_q25_{tag}"] = np.percentile(v, 25); rec[f"fwd_q75_{tag}"] = np.percentile(v, 75)
        for c in ("hit10", "hit12", "hit15", "touch12", "dd10"):
            rec[f"{c}_{tag}"] = D[f"{c}_{T}"].values[m].mean()
    for c in ("fwd_mean", "hit10", "hit12", "hit15", "touch12", "dd10"):
        rec[f"d_{c}"] = rec[f"{c}_exp"] - rec[f"{c}_not"]
    if do_boot and rec["n_exp"] >= 10 and rec["n_not"] >= 10:
        ys = {"fwd_mean": fwd, "hit12": D[f"hit12_{T}"].values, "dd10": D[f"dd10_{T}"].values}
        bb = block_boot(state, ys, max(63, 2 * T), B)
        for name, (lo, hi, p) in bb.items():
            rec[f"d_{name}_lo"], rec[f"d_{name}_hi"], rec[f"d_{name}_p"] = lo, hi, p
    else:
        for name in ("fwd_mean", "hit12", "dd10"):
            rec[f"d_{name}_lo"] = rec[f"d_{name}_hi"] = rec[f"d_{name}_p"] = np.nan
    if welch:
        rec["welch_p_med"], rec["welch_n_off"] = welch_offsets(state, fwd, T)
    return rec


# ---------------------------------------------------------------- 1. 逐日过滤器 + 前瞻结果
daily = {}
for t in TICKERS:
    minp = 63 if t in NEW_ISSUES else WIN
    f = compute_filters(close_all[t], minp)
    fw = compute_forward(f["close"])
    d = pd.concat([f, fw], axis=1)
    d.insert(0, "ticker", t)
    d["minp"] = minp
    daily[t] = d
    print(t, len(d), "first valid ret21_pct:", d["ret21_pct"].first_valid_index(),
          "z200_pct:", d["z200_pct"].first_valid_index(), file=sys.stderr)
daily_df = pd.concat(daily.values()).reset_index().rename(columns={"index": "date"})
daily_df.to_csv(f"{OUT}/C_filters_daily.csv", index=False, float_format="%.6f")

# 复权连续性检查（NVDA 拆股）
nv = close_all["NVDA"]
print("NVDA 2024-06-07/10:", nv.loc["2024-06-07"], nv.loc["2024-06-10"], nv.loc["2024-06-10"] / nv.loc["2024-06-07"] - 1, file=sys.stderr)

# ---------------------------------------------------------------- 2. 单只条件统计
recs = []
for t in TICKERS:
    d = daily[t]
    group = "index" if t == "SOXX" else ("new" if t in NEW_ISSUES else "long")
    for f in FILTERS:
        for T in HORIZONS:
            valid = d[f"{f}_pct"].notna() & d[f"fwd{T}"].notna() & d[f"mdd{T}"].notna()
            D = d[valid]
            if len(D) < 30:
                continue
            for thr in THRS:
                state = (D[f"{f}_pct"].values >= thr)
                rec = dict(ticker=t, group=group, filter=f, thr=thr, T=T)
                rec.update(describe(state, D, T, D.index))
                recs.append(rec)
    print("stats done", t, file=sys.stderr)
cond = pd.DataFrame(recs)
cond.to_csv(f"{OUT}/C_conditional_stats.csv", index=False, float_format="%.6f")

# 无条件基准
base = []
for t in TICKERS:
    d = daily[t]
    for T in HORIZONS:
        v = d[f"fwd{T}"].dropna()
        d18 = d[d.index >= "2018-01-01"]
        base.append(dict(ticker=t, T=T, n=len(v), fwd_mean=v.mean(), fwd_med=v.median(),
                         hit10=d[f"hit10_{T}"].mean(), hit12=d[f"hit12_{T}"].mean(), hit15=d[f"hit15_{T}"].mean(),
                         touch12=d[f"touch12_{T}"].mean(), dd10=d[f"dd10_{T}"].mean(),
                         first_date=str(v.index[0].date()), n_2018=int(d18[f"fwd{T}"].notna().sum()),
                         hit12_2018=d18[f"hit12_{T}"].mean(), dd10_2018=d18[f"dd10_{T}"].mean()))
base = pd.DataFrame(base)
base.to_csv(f"{OUT}/C_unconditional_base.csv", index=False, float_format="%.6f")

# ---------------------------------------------------------------- 3. 合并 6 只长历史股（面板按日期块 bootstrap）
cal = close_all.index
def panel(tickers, col):
    return pd.DataFrame({t: daily[t][col].reindex(cal) for t in tickers})

pool_recs = []
for f in FILTERS:
    for T in HORIZONS:
        P = panel(LONG_HIST, f"{f}_pct"); FW = panel(LONG_HIST, f"fwd{T}")
        H12 = panel(LONG_HIST, f"hit12_{T}"); DD = panel(LONG_HIST, f"dd10_{T}")
        H10 = panel(LONG_HIST, f"hit10_{T}"); H15 = panel(LONG_HIST, f"hit15_{T}"); TC = panel(LONG_HIST, f"touch12_{T}")
        valid = P.notna() & FW.notna() & DD.notna()
        rows = valid.any(axis=1)
        for thr in THRS:
            S = np.where(valid, (P >= thr).astype(float), np.nan)[rows.values]
            Ys = {k: np.where(valid, v, np.nan)[rows.values] for k, v in
                  {"fwd_mean": FW, "hit12": H12, "dd10": DD, "hit10": H10, "hit15": H15, "touch12": TC}.items()}
            s = S.ravel(); m = ~np.isnan(s); s = s[m] > 0.5
            rec = dict(ticker="POOL6", group="long", filter=f, thr=thr, T=T, n_exp=int(s.sum()), n_not=int((~s).sum()),
                       share_exp=float(s.mean()), first_date=str(cal[rows.values][0].date()), last_date=str(cal[rows.values][-1].date()))
            fw = Ys["fwd_mean"].ravel()[m]
            for tag, mm in (("exp", s), ("not", ~s)):
                v = fw[mm]
                rec[f"fwd_mean_{tag}"] = v.mean(); rec[f"fwd_med_{tag}"] = np.median(v)
                rec[f"fwd_q25_{tag}"] = np.percentile(v, 25); rec[f"fwd_q75_{tag}"] = np.percentile(v, 75)
                for c in ("hit10", "hit12", "hit15", "touch12", "dd10"):
                    rec[f"{c}_{tag}"] = Ys[c].ravel()[m][mm].mean()
            for c in ("fwd_mean", "hit10", "hit12", "hit15", "touch12", "dd10"):
                rec[f"d_{c}"] = rec[f"{c}_exp"] - rec[f"{c}_not"]
            bb = pooled_block_boot(S, {k: Ys[k] for k in ("fwd_mean", "hit12", "dd10")}, max(63, 2 * T), B)
            for name, (lo, hi, p) in bb.items():
                rec[f"d_{name}_lo"], rec[f"d_{name}_hi"], rec[f"d_{name}_p"] = lo, hi, p
            pool_recs.append(rec)
    print("pool done", f, file=sys.stderr)
pool = pd.DataFrame(pool_recs)
pool.to_csv(f"{OUT}/C_pooled_stats.csv", index=False, float_format="%.6f")


# ---------------------------------------------------------------- 3b. 用 SOXX 的"贵"状态过滤个股（市场层面超买 → 个股未来）
mkt_recs = []
for f in FILTERS:
    for T in HORIZONS:
        soxx_pct = daily["SOXX"][f"{f}_pct"].reindex(cal)
        P = pd.DataFrame({t: soxx_pct for t in LONG_HIST}); FW = panel(LONG_HIST, f"fwd{T}")
        H12 = panel(LONG_HIST, f"hit12_{T}"); DD = panel(LONG_HIST, f"dd10_{T}")
        valid = P.notna() & FW.notna() & DD.notna()
        rows = valid.any(axis=1).values
        for thr in THRS:
            S = np.where(valid, (P >= thr).astype(float), np.nan)[rows]
            Ys = {"fwd_mean": np.where(valid, FW, np.nan)[rows], "hit12": np.where(valid, H12, np.nan)[rows], "dd10": np.where(valid, DD, np.nan)[rows]}
            s_ = S.ravel(); m = ~np.isnan(s_); s_ = s_[m] > 0.5
            fw = Ys["fwd_mean"].ravel()[m]; h = Ys["hit12"].ravel()[m]; dd = Ys["dd10"].ravel()[m]
            rec = dict(ticker="POOL6|SOXX-filter", filter=f, thr=thr, T=T, n_exp=int(s_.sum()), n_not=int((~s_).sum()), share_exp=float(s_.mean()),
                       fwd_mean_exp=fw[s_].mean(), fwd_mean_not=fw[~s_].mean(), hit12_exp=h[s_].mean(), hit12_not=h[~s_].mean(),
                       dd10_exp=dd[s_].mean(), dd10_not=dd[~s_].mean())
            rec["d_fwd_mean"] = rec["fwd_mean_exp"] - rec["fwd_mean_not"]; rec["d_hit12"] = rec["hit12_exp"] - rec["hit12_not"]; rec["d_dd10"] = rec["dd10_exp"] - rec["dd10_not"]
            bb = pooled_block_boot(S, Ys, max(63, 2 * T), B)
            for name, (lo, hi, p) in bb.items():
                rec[f"d_{name}_lo"], rec[f"d_{name}_hi"], rec[f"d_{name}_p"] = lo, hi, p
            mkt_recs.append(rec)
            # 单只
            for t in LONG_HIST:
                d = daily[t]
                st = soxx_pct.reindex(d.index)
                valid1 = st.notna() & d[f"fwd{T}"].notna() & d[f"mdd{T}"].notna()
                D = d[valid1]; state = (st[valid1].values >= thr)
                rec = dict(ticker=t, filter=f, thr=thr, T=T)
                rec.update(describe(state, D, T, D.index, do_boot=True, welch=False))
                mkt_recs.append(rec)
mkt = pd.DataFrame(mkt_recs)
mkt.to_csv(f"{OUT}/C_market_filter_stats.csv", index=False, float_format="%.6f")
print("market filter done", file=sys.stderr)

# ---------------------------------------------------------------- 4. 分 regime（80% 阈值；POOL6 + SOXX + 各单只）
reg_recs = []
for rname, r0, r1, rdesc in REGIMES:
    r0, r1 = pd.Timestamp(r0), pd.Timestamp(r1)
    for f in FILTERS:
        for T in HORIZONS:
            # POOL6
            P = panel(LONG_HIST, f"{f}_pct"); FW = panel(LONG_HIST, f"fwd{T}")
            H12 = panel(LONG_HIST, f"hit12_{T}"); DD = panel(LONG_HIST, f"dd10_{T}")
            valid = P.notna() & FW.notna() & DD.notna()
            inreg = (cal >= r0) & (cal <= r1)
            rows = valid.any(axis=1).values & inreg
            if rows.sum() >= 30:
                S = np.where(valid, (P >= 0.8).astype(float), np.nan)[rows]
                Ys = {"fwd_mean": np.where(valid, FW, np.nan)[rows], "hit12": np.where(valid, H12, np.nan)[rows],
                      "dd10": np.where(valid, DD, np.nan)[rows]}
                s = S.ravel(); m = ~np.isnan(s); s = s[m] > 0.5
                if s.sum() >= 10 and (~s).sum() >= 10:
                    fw = Ys["fwd_mean"].ravel()[m]; h = Ys["hit12"].ravel()[m]; dd = Ys["dd10"].ravel()[m]
                    rec = dict(regime=rname, regime_desc=rdesc, ticker="POOL6", filter=f, T=T, n_exp=int(s.sum()), n_not=int((~s).sum()),
                               fwd_mean_exp=fw[s].mean(), fwd_mean_not=fw[~s].mean(), hit12_exp=h[s].mean(), hit12_not=h[~s].mean(),
                               dd10_exp=dd[s].mean(), dd10_not=dd[~s].mean())
                    rec["d_fwd_mean"] = rec["fwd_mean_exp"] - rec["fwd_mean_not"]; rec["d_hit12"] = rec["hit12_exp"] - rec["hit12_not"]
                    rec["d_dd10"] = rec["dd10_exp"] - rec["dd10_not"]
                    bb = pooled_block_boot(S, Ys, max(63, 2 * T), 500)
                    for name, (lo, hi, p) in bb.items():
                        rec[f"d_{name}_lo"], rec[f"d_{name}_hi"], rec[f"d_{name}_p"] = lo, hi, p
                    reg_recs.append(rec)
            # 单只（含 SOXX），不做 bootstrap，只看方向
            for t in LONG_HIST + ["SOXX"]:
                d = daily[t]
                valid1 = d[f"{f}_pct"].notna() & d[f"fwd{T}"].notna() & d[f"mdd{T}"].notna() & (d.index >= r0) & (d.index <= r1)
                D = d[valid1]
                if len(D) < 30:
                    continue
                state = D[f"{f}_pct"].values >= 0.8
                if state.sum() < 10 or (~state).sum() < 10:
                    continue
                rec = dict(regime=rname, regime_desc=rdesc, ticker=t, filter=f, T=T)
                rec.update(describe(state, D, T, D.index, do_boot=(t == "SOXX"), welch=False))
                reg_recs.append(rec)
    print("regime done", rname, file=sys.stderr)
reg = pd.DataFrame(reg_recs)
reg.to_csv(f"{OUT}/C_regime_stats.csv", index=False, float_format="%.6f")

# ---------------------------------------------------------------- 5. 固定阈值（不依赖自身历史分位，可用于新股）
fx_recs = []
for t in TICKERS:
    d = daily[t]
    for f, (lab, th) in FIXED.items():
        for T in HORIZONS:
            valid = d[f].notna() & d[f"fwd{T}"].notna() & d[f"mdd{T}"].notna()
            D = d[valid]
            if len(D) < 30:
                continue
            state = (D[f] >= th).values
            if state.sum() < 5 or (~state).sum() < 5:
                continue
            rec = dict(ticker=t, filter=f, rule=lab, T=T)
            rec.update(describe(state, D, T, D.index, do_boot=True, welch=False))
            fx_recs.append(rec)
# POOL6 固定阈值
for f, (lab, th) in FIXED.items():
    for T in HORIZONS:
        raw = panel(LONG_HIST, f); FW = panel(LONG_HIST, f"fwd{T}"); H12 = panel(LONG_HIST, f"hit12_{T}"); DD = panel(LONG_HIST, f"dd10_{T}")
        valid = raw.notna() & FW.notna() & DD.notna()
        rows = valid.any(axis=1).values
        S = np.where(valid, (raw >= th).astype(float), np.nan)[rows]
        Ys = {"fwd_mean": np.where(valid, FW, np.nan)[rows], "hit12": np.where(valid, H12, np.nan)[rows], "dd10": np.where(valid, DD, np.nan)[rows]}
        s = S.ravel(); m = ~np.isnan(s); s = s[m] > 0.5
        fw = Ys["fwd_mean"].ravel()[m]; h = Ys["hit12"].ravel()[m]; dd = Ys["dd10"].ravel()[m]
        rec = dict(ticker="POOL6", filter=f, rule=lab, T=T, n_exp=int(s.sum()), n_not=int((~s).sum()), share_exp=float(s.mean()),
                   fwd_mean_exp=fw[s].mean(), fwd_mean_not=fw[~s].mean(), hit12_exp=h[s].mean(), hit12_not=h[~s].mean(),
                   dd10_exp=dd[s].mean(), dd10_not=dd[~s].mean())
        rec["d_fwd_mean"] = rec["fwd_mean_exp"] - rec["fwd_mean_not"]; rec["d_hit12"] = rec["hit12_exp"] - rec["hit12_not"]; rec["d_dd10"] = rec["dd10_exp"] - rec["dd10_not"]
        bb = pooled_block_boot(S, Ys, max(63, 2 * T), B)
        for name, (lo, hi, p) in bb.items():
            rec[f"d_{name}_lo"], rec[f"d_{name}_hi"], rec[f"d_{name}_p"] = lo, hi, p
        fx_recs.append(rec)
fx = pd.DataFrame(fx_recs)
fx.to_csv(f"{OUT}/C_fixed_threshold_stats.csv", index=False, float_format="%.6f")
print("fixed done", file=sys.stderr)

# ---------------------------------------------------------------- 6. 报告
def md_table(headers, rows):
    s = "| " + " | ".join(headers) + " |\n|" + "---|" * len(headers) + "\n"
    for r in rows:
        s += "| " + " | ".join(str(c) for c in r) + " |\n"
    return s

def star(p):
    return "" if (p is None or np.isnan(p)) else ("**" if p < 0.05 else ("*" if p < 0.10 else ""))

def pp(x, p=np.nan, sign=True):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "–"
    s = f"{x*100:+.1f}" if sign else f"{x*100:.1f}"
    return s + star(p)

def cell_diff(df, tk, f, thr, T, col):
    r = df[(df.ticker == tk) & (df["filter"] == f) & (df.thr == thr) & (df["T"] == T)]
    if r.empty or np.isnan(r.iloc[0][f"d_{col}"]):
        return "–"
    r = r.iloc[0]
    p = r.get(f"d_{col}_p", np.nan)
    return pp(r[f"d_{col}"], p) + f" ({r['n_exp']})"

allst = pd.concat([cond, pool], ignore_index=True)
cols_order = ["POOL6"] + LONG_HIST + ["SOXX"]

L = []
L.append("# Phase A 任务 C：\"短期涨幅过大\"作为卖 call 过滤器，有没有预测力\n")
L.append(f"脚本：`src/phaseA_C_technical_filter.py`；数据：复权收盘 2015-01-02 → {str(cal[-1].date())}。所有表格由脚本重现。明细：`C_filters_daily.csv`（逐日过滤器+前瞻结果）、`C_conditional_stats.csv`（单只）、`C_pooled_stats.csv`（POOL6）、`C_regime_stats.csv`、`C_market_filter_stats.csv`（SOXX 状态过滤个股）、`C_fixed_threshold_stats.csv`、`C_unconditional_base.csv`。\n")
L.append("## 0. 方法（只写影响解读的部分）\n")
L.append("- 过滤器在 t 日只用 t 及之前数据：21 日收益、63 日收益、价格/50 日线−1 与价格/200 日线−1（各除以自身滚动 252 日标准差得 z）、RSI14（Wilder 平滑）、价格/52 周最高−1（越接近 0 越\"贵\"）、过去 21 日最大单日涨幅。\n"
         "- \"贵\" = 该过滤器值在**自身滚动 252 日窗口**中的分位数 ≥ 80%（另报 ≥ 90%），窗口必须满 252 日（新股 CRWV/NBIS/CBRS 放宽到 ≥63 日，单独列出）。不用全样本分位，无前视。\n"
         "- 结果变量：T=21/42 个交易日后的收益；P(close[t+T] ≥ S_t×1.10/1.12/1.15)（到期被行权的代理）；P(路径内曾收于 ≥ S_t×1.12)（提前被行权风险的代理，记为 touch12）；P(窗口内峰谷最大回撤 ≥ 10%)。\n"
         "- 显著性：前瞻窗口重叠、\"贵\"状态成串出现，样本高度自相关，因此用**移动块 bootstrap**（块长 max(63, 2T)，B=1000）给\"贵 − 非贵\"差值的 95% CI 与双侧 p；合并 6 只长历史股（POOL6）时按日期块重抽以保留横截面相关。对照方法：步长 T 的非重叠子样本 Welch t 检验取 T 个起点的中位 p（在 csv 中）。表中 `**` = p<0.05，`*` = p<0.10；括号内为\"贵\"状态样本日数。\n"
         "- 五个 regime 与任务 B 相同：" + "；".join(f"{r[0]}（{r[3]}）" for r in REGIMES) + "。2016-02→2017-12 的信号只进全样本，不进 regime 表。\n")

# 样本覆盖
L.append("## 1. 样本覆盖（首个可用信号日，T=42）\n")
rows = []
for t in TICKERS:
    r = [t]
    for f in FILTERS:
        q = cond[(cond.ticker == t) & (cond["filter"] == f) & (cond.thr == 0.8) & (cond["T"] == 42)]
        r.append(q.iloc[0]["first_date"][:7] + f" (n={q.iloc[0]['n_exp']+q.iloc[0]['n_not']})" if len(q) else "不可用")
    rows.append(r)
L.append(md_table(["代码"] + [FLABEL[f] for f in FILTERS], rows))
L.append("z200 需要 200+252+252 个交易日预热，长历史股从 2017-10 起才有信号，R1 段对 z200 覆盖不足。CBRS（93 个交易日）所有过滤器都不可用；CRWV 只有 21/63 日收益、RSI、MAX 可用且样本极少。\n")

# 无条件基准
L.append("## 2. 无条件基准：不加任何过滤时的被行权概率\n")
L.append("样本自 2015-01（长历史股）或上市首日起，与任务 B 的 2018-01 起点不同；最后两列给 2018-01 之后的 P(≥+12%) 供与任务 B 的 P(行权, x=12%) 对照。"
         "本节以下的条件统计样本从各过滤器首个可用信号日开始（21/63 日收益 2016-02，z200 2017-10）。\n")
rows = []
for t in TICKERS:
    r = [t]
    for T in HORIZONS:
        b = base[(base.ticker == t) & (base["T"] == T)].iloc[0]
        r += [pp(b.fwd_mean), pp(b.hit10, sign=False), pp(b.hit12, sign=False), pp(b.hit15, sign=False), pp(b.touch12, sign=False), pp(b.dd10, sign=False)]
    r += [pp(base[(base.ticker == t) & (base["T"] == T)].iloc[0].hit12_2018, sign=False) for T in HORIZONS]
    rows.append(r)
L.append(md_table(["代码", "T21均值%", "T21 P(≥+10%)", "P(≥+12%)", "P(≥+15%)", "touch12", "P(回撤≥10%)",
                   "T42均值%", "T42 P(≥+10%)", "P(≥+12%)", "P(≥+15%)", "touch12", "P(回撤≥10%)", "2018+ T21 P(≥+12%)", "2018+ T42 P(≥+12%)"], rows))

# 核心：ΔP(hit12)
for T in HORIZONS:
    L.append(f"## 3.{HORIZONS.index(T)+1} 核心结果：\"贵\"(≥80%分位) 状态下 P(T{T} 收益 ≥ +12%) 减 非\"贵\"状态，单位 pp\n")
    L.append("正数 = 涨幅过大之后**更容易**被行权（过滤器是反向指标）；负数 = 更不容易（过滤器有用）。\n")
    rows = []
    for f in FILTERS:
        rows.append([FLABEL[f]] + [cell_diff(allst, tk, f, 0.8, T, "hit12") for tk in cols_order])
    L.append(md_table(["过滤器"] + cols_order, rows))
    # base rate in exp state, for absolute level
    rows = []
    for f in FILTERS:
        r = [FLABEL[f]]
        for tk in cols_order:
            q = allst[(allst.ticker == tk) & (allst["filter"] == f) & (allst.thr == 0.8) & (allst["T"] == T)]
            r.append("–" if q.empty else f"{q.iloc[0]['hit12_exp']*100:.1f} / {q.iloc[0]['hit12_not']*100:.1f}")
        rows.append(r)
    L.append(f"绝对水平 P(≥+12%, T{T})：贵 / 非贵，%\n")
    L.append(md_table(["过滤器"] + cols_order, rows))

# 平均收益差
L.append("## 4. \"贵\" 减 非\"贵\" 的未来平均收益差（pp，≥80% 分位）\n")
for T in HORIZONS:
    rows = []
    for f in FILTERS:
        rows.append([FLABEL[f]] + [cell_diff(allst, tk, f, 0.8, T, "fwd_mean") for tk in cols_order])
    L.append(f"T={T}：\n" + md_table(["过滤器"] + cols_order, rows))
# 分布（POOL6, T42）
L.append("POOL6 T=42 收益分布（%）：贵 vs 非贵 的 中位数 [Q25, Q75]\n")
rows = []
for f in FILTERS:
    for thr in THRS:
        q = pool[(pool["filter"] == f) & (pool.thr == thr) & (pool["T"] == 42)].iloc[0]
        rows.append([FLABEL[f], f"≥{int(thr*100)}%", f"{q.fwd_med_exp*100:+.1f} [{q.fwd_q25_exp*100:+.1f}, {q.fwd_q75_exp*100:+.1f}]",
                     f"{q.fwd_med_not*100:+.1f} [{q.fwd_q25_not*100:+.1f}, {q.fwd_q75_not*100:+.1f}]",
                     f"{q.fwd_mean_exp*100:+.1f} vs {q.fwd_mean_not*100:+.1f}", pp(q.d_fwd_mean, q.d_fwd_mean_p),
                     f"[{q.d_fwd_mean_lo*100:+.1f}, {q.d_fwd_mean_hi*100:+.1f}]", q.n_exp])
L.append(md_table(["过滤器", "阈值", "贵：中位 [Q25,Q75]", "非贵：中位 [Q25,Q75]", "均值 贵 vs 非贵", "均值差", "95% CI", "n_贵"], rows))

# 方向一致性汇总 80 vs 90
L.append("## 5. 汇总：各过滤器在 6 只长历史股上的方向一致性 + POOL6 合并估计\n")
for T in HORIZONS:
    rows = []
    for f in FILTERS:
        for thr in THRS:
            q = cond[(cond.group == "long") & (cond["filter"] == f) & (cond.thr == thr) & (cond["T"] == T)]
            pos = int((q.d_hit12 > 0).sum()); sigpos = int(((q.d_hit12 > 0) & (q.d_hit12_p < 0.05)).sum()); signeg = int(((q.d_hit12 < 0) & (q.d_hit12_p < 0.05)).sum())
            pr = pool[(pool["filter"] == f) & (pool.thr == thr) & (pool["T"] == T)].iloc[0]
            rows.append([FLABEL[f], f"≥{int(thr*100)}%", f"{pos}/{len(q)}", sigpos, signeg,
                         pp(pr.d_hit12, pr.d_hit12_p), f"[{pr.d_hit12_lo*100:+.1f}, {pr.d_hit12_hi*100:+.1f}]",
                         pp(pr.d_fwd_mean, pr.d_fwd_mean_p), pp(pr.d_touch12), pp(pr.d_dd10, pr.d_dd10_p), pr.n_exp, f"{pr.share_exp*100:.0f}%"])
    L.append(f"T={T}：\n" + md_table(["过滤器", "阈值", "ΔP(hit12)>0 的股票数", "显著为正", "显著为负", "POOL6 ΔP(hit12) pp", "95% CI", "POOL6 Δ均值收益 pp", "Δtouch12 pp", "ΔP(回撤≥10%) pp", "n_贵", "贵占比"], rows))

# 其它行权价
L.append("POOL6：不同行权价下的 ΔP（≥80%，pp）\n")
rows = []
for f in FILTERS:
    r = [FLABEL[f]]
    for T in HORIZONS:
        pr = pool[(pool["filter"] == f) & (pool.thr == 0.8) & (pool["T"] == T)].iloc[0]
        r += [pp(pr.d_hit10), pp(pr.d_hit12, pr.d_hit12_p), pp(pr.d_hit15)]
    rows.append(r)
L.append(md_table(["过滤器", "T21 Δ+10%", "Δ+12%", "Δ+15%", "T42 Δ+10%", "Δ+12%", "Δ+15%"], rows))


L.append("## 5b. 换成用 SOXX（市场层面）的\"贵\"状态来过滤个股：ΔP(hit12) / Δ均值 (n_贵)，≥80%\n")
for T in HORIZONS:
    rows = []
    for f in FILTERS:
        r = [FLABEL[f]]
        for tk in ["POOL6|SOXX-filter"] + LONG_HIST:
            q = mkt[(mkt.ticker == tk) & (mkt["filter"] == f) & (mkt.thr == 0.8) & (mkt["T"] == T)]
            q = q.iloc[0]
            r.append(f"{pp(q.d_hit12, q.d_hit12_p)} / {pp(q.d_fwd_mean, q.d_fwd_mean_p)} ({q.n_exp})")
        rows.append(r)
    L.append(f"T={T}：\n" + md_table(["SOXX 过滤器"] + ["POOL6"] + LONG_HIST, rows))

# regime
L.append("## 6. 分 regime：POOL6 的 ΔP(hit12) 与 Δ均值收益（≥80%，pp）\n")
for T in HORIZONS:
    rows = []
    for f in FILTERS:
        r = [FLABEL[f]]
        for rname, *_ in REGIMES:
            q = reg[(reg.ticker == "POOL6") & (reg["filter"] == f) & (reg["T"] == T) & (reg.regime == rname)]
            if q.empty:
                r.append("–")
            else:
                q = q.iloc[0]
                r.append(f"{pp(q.d_hit12, q.d_hit12_p)} / {pp(q.d_fwd_mean, q.d_fwd_mean_p)} ({q.n_exp})")
        rows.append(r)
    L.append(f"T={T}，单元格 = ΔP(hit12) / Δ均值收益 (n_贵)：\n" + md_table(["过滤器"] + [f"{r[0]} {r[3]}" for r in REGIMES], rows))
# regime 单只方向一致性
L.append("各 regime 内 6 只股票中 ΔP(hit12, T42) > 0 的只数（反向指标一致性）：\n")
rows = []
for f in FILTERS:
    r = [FLABEL[f]]
    for rname, *_ in REGIMES:
        q = reg[(reg.ticker.isin(LONG_HIST)) & (reg["filter"] == f) & (reg["T"] == 42) & (reg.regime == rname)]
        r.append("–" if q.empty else f"{int((q.d_hit12 > 0).sum())}/{len(q)}")
    rows.append(r)
L.append(md_table(["过滤器"] + [r[0] for r in REGIMES], rows))
# SOXX regime
rows = []
for f in FILTERS:
    r = [FLABEL[f]]
    for rname, *_ in REGIMES:
        q = reg[(reg.ticker == "SOXX") & (reg["filter"] == f) & (reg["T"] == 42) & (reg.regime == rname)]
        r.append("–" if q.empty else f"{pp(q.iloc[0].d_hit12, q.iloc[0].d_hit12_p)} ({q.iloc[0].n_exp})")
    rows.append(r)
L.append("SOXX 分 regime ΔP(hit12, T42)：\n" + md_table(["过滤器"] + [r[0] for r in REGIMES], rows))
rows = []
for f in FILTERS:
    r = [FLABEL[f]]
    for t in LONG_HIST:
        cells = []
        for rn in ("2023-2024", "2025-今"):
            q = reg[(reg.ticker == t) & (reg["filter"] == f) & (reg["T"] == 42) & (reg.regime == rn)]
            cells.append("–" if q.empty else f"{q.iloc[0].d_hit12*100:+.0f} ({q.iloc[0].n_exp})")
        r.append(" / ".join(cells))
    rows.append(r)
L.append("单只在两个 AI capex 段的 ΔP(hit12, T42)，pp：2023-2024 / 2025-今 (n_贵)。无 bootstrap，只看方向：\n" + md_table(["过滤器"] + LONG_HIST, rows))

# 新股
L.append("## 7. 新股 CRWV / NBIS / CBRS（分位窗口放宽到 ≥63 日，仅描述性）\n")
L.append(f"样本不足 {MIN_BLOCKS} 个 bootstrap 块（CRWV ~4 块、NBIS ~5 块），不报 CI/p，表中不出现显著性标记；\"贵段数\" 才是有效样本量。\n")
rows = []
for t in NEW_ISSUES:
    for f in FILTERS:
        for T in HORIZONS:
            q = cond[(cond.ticker == t) & (cond["filter"] == f) & (cond.thr == 0.8) & (cond["T"] == T)]
            if q.empty:
                continue
            q = q.iloc[0]
            rows.append([t, FLABEL[f], T, q.n_exp, q.episodes_exp, q.n_not, pp(q.hit12_exp, sign=False), pp(q.hit12_not, sign=False), pp(q.d_hit12, q.d_hit12_p),
                         pp(q.fwd_mean_exp), pp(q.fwd_mean_not), pp(q.d_fwd_mean, q.d_fwd_mean_p), pp(q.dd10_exp, sign=False), pp(q.dd10_not, sign=False)])
L.append(md_table(["代码", "过滤器", "T", "n_贵", "贵段数", "n_非贵", "P(hit12)贵", "非贵", "Δ", "均值贵", "均值非贵", "Δ", "P(dd10)贵", "非贵"], rows) if rows else "无可用样本。\n")
L.append("CBRS 没有任何一行：93 个交易日不足以形成 63 日分位窗口 + 21 日前瞻。\n")

# 固定阈值
L.append("## 8. 稳健性：固定阈值（不依赖自身分位，新股也能算）ΔP(hit12) / Δ均值 (n_贵)\n")
for T in HORIZONS:
    rows = []
    for f, (lab, _th) in FIXED.items():
        r = [lab]
        for tk in ["POOL6"] + LONG_HIST + ["SOXX"] + NEW_ISSUES:
            q = fx[(fx.ticker == tk) & (fx["filter"] == f) & (fx["T"] == T)]
            if q.empty:
                r.append("–")
            else:
                q = q.iloc[0]
                r.append(f"{pp(q.d_hit12, q.d_hit12_p)} / {pp(q.d_fwd_mean, q.d_fwd_mean_p)} ({q.n_exp})")
        rows.append(r)
    L.append(f"T={T}：\n" + md_table(["规则"] + ["POOL6"] + LONG_HIST + ["SOXX"] + NEW_ISSUES, rows))

# 回撤
L.append("## 9. 回撤：\"贵\"之后 P(窗口内最大回撤 ≥ 10%)，贵 / 非贵（%，≥80%）\n")
for T in HORIZONS:
    rows = []
    for f in FILTERS:
        r = [FLABEL[f]]
        for tk in cols_order:
            q = allst[(allst.ticker == tk) & (allst["filter"] == f) & (allst.thr == 0.8) & (allst["T"] == T)]
            r.append("–" if q.empty else f"{q.iloc[0].dd10_exp*100:.0f} / {q.iloc[0].dd10_not*100:.0f}{star(q.iloc[0].d_dd10_p)}")
        rows.append(r)
    L.append(f"T={T}：\n" + md_table(["过滤器"] + cols_order, rows))

# 结论：程序化生成关键数字
def g(tk, f, thr, T):
    return allst[(allst.ticker == tk) & (allst["filter"] == f) & (allst.thr == thr) & (allst["T"] == T)].iloc[0]

L.append("## 10. 结论（只回答任务问题）\n")
_b = {t: base[(base.ticker == t) & (base["T"] == 42)].iloc[0] for t in TICKERS}
L.append("0. **无条件基准（T42 P(收益≥+12%)，2015 起 / 2018 起）**：" + "；".join(f"{t} {_b[t].hit12*100:.1f}/{_b[t].hit12_2018*100:.1f}%" for t in TICKERS)
         + "。任务 B 的 P(行权) 用 2018 起样本，与本表第二个数字一致；两份报告的绝对水平差异来自样本起点，不是定义差异。\n")
p42 = {f: g("POOL6", f, 0.8, 42) for f in FILTERS}
p21 = {f: g("POOL6", f, 0.8, 21) for f in FILTERS}
sig_pos42 = [f for f in FILTERS if p42[f].d_hit12 > 0 and p42[f].d_hit12_p < 0.05]
sig_neg42 = [f for f in FILTERS if p42[f].d_hit12 < 0 and p42[f].d_hit12_p < 0.05]
sig_pos21 = [f for f in FILTERS if p21[f].d_hit12 > 0 and p21[f].d_hit12_p < 0.05]
sig_neg21 = [f for f in FILTERS if p21[f].d_hit12 < 0 and p21[f].d_hit12_p < 0.05]
best = min(FILTERS, key=lambda f: p42[f].d_hit12)   # 最有用 = ΔP 最负
worst = max(FILTERS, key=lambda f: p42[f].d_hit12)  # 最差 = ΔP 最正
L.append(f"1. **被行权概率方向（POOL6，≥80% 分位）**：T=42 时 7 个过滤器的 ΔP(≥+12%) 为 "
         + "；".join(f"{FLABEL[f]} {pp(p42[f].d_hit12, p42[f].d_hit12_p)}" for f in FILTERS)
         + f"。显著为正（反向指标）的：{[FLABEL[f] for f in sig_pos42] or '无'}；显著为负（有用）的：{[FLABEL[f] for f in sig_neg42] or '无'}。"
         + f" T=21 时显著为正：{[FLABEL[f] for f in sig_pos21] or '无'}；显著为负：{[FLABEL[f] for f in sig_neg21] or '无'}。\n")
L.append(f"2. **最好/最差定义（按 T=42 ΔP(hit12) 排）**：最有用（ΔP 最负）= {FLABEL[best]} {pp(p42[best].d_hit12, p42[best].d_hit12_p)}，CI [{p42[best].d_hit12_lo*100:+.1f}, {p42[best].d_hit12_hi*100:+.1f}]；"
         f"最差（ΔP 最正）= {FLABEL[worst]} {pp(p42[worst].d_hit12, p42[worst].d_hit12_p)}，CI [{p42[worst].d_hit12_lo*100:+.1f}, {p42[worst].d_hit12_hi*100:+.1f}]。\n")
# 显著性总览：单只 84 个检验中显著个数 vs 随机预期
x = cond[(cond.thr == 0.8) & (cond.group == "long")]
n_tests = len(x); n_sig_hit = int((x.d_hit12_p < 0.05).sum()); n_sig_fwd = int((x.d_fwd_mean_p < 0.05).sum()); n_sig_welch = int((x.welch_p_med < 0.05).sum())
L.append(f"3. **显著性总览**：6 只长历史股 × 7 过滤器 × 2 期限 = {n_tests} 个单只检验（≥80%），ΔP(hit12) 的 bootstrap p<0.05 有 {n_sig_hit} 个，Δ均值收益 p<0.05 有 {n_sig_fwd} 个（随机预期各约 {n_tests*0.05:.1f} 个）；非重叠 Welch 对照 p<0.05 有 {n_sig_welch} 个。"
         f"POOL6 合并估计的 95% CI 半宽约 {np.median([(p42[f].d_hit12_hi - p42[f].d_hit12_lo) / 2 for f in FILTERS])*100:.0f} pp（T42），即数据能排除 |ΔP| > 8–10 pp 的效应，排除不了 ±5 pp 以内的效应；但 7 个过滤器中 {sum(abs(p42[f].d_hit12) < 0.05 for f in FILTERS)} 个的点估计本身就在 ±5 pp 内，相对 {pool[(pool.thr==0.8)&(pool['T']==42)].hit12_not.mean()*100:.0f}% 左右的基准被行权概率，经济上可忽略。\n")

# regime 方向
def rg(f, T, rn):
    q = reg[(reg.ticker == "POOL6") & (reg["filter"] == f) & (reg["T"] == T) & (reg.regime == rn)]
    return q.iloc[0] if len(q) else None
parts = []
for rn, _a, _b, rdesc in REGIMES:
    rs = [rg(f, 42, rn) for f in FILTERS]; rs = [r for r in rs if r is not None]
    rs21 = [rg(f, 21, rn) for f in FILTERS]; rs21 = [r for r in rs21 if r is not None]
    neg = sum(r.d_hit12 < 0 for r in rs); sneg = sum((r.d_hit12 < 0) & (r.d_hit12_p < 0.05) for r in rs); spos = sum((r.d_hit12 > 0) & (r.d_hit12_p < 0.05) for r in rs)
    med = np.median([r.d_hit12 for r in rs]) * 100; med21 = np.median([r.d_hit12 for r in rs21]) * 100
    sneg21 = sum((r.d_hit12 < 0) & (r.d_hit12_p < 0.05) for r in rs21)
    parts.append(f"{rn}（{rdesc}）T42 {neg}/{len(rs)} 为负、显著负 {sneg}、显著正 {spos}、中位 ΔP {med:+.1f} pp；T21 中位 {med21:+.1f} pp、显著负 {sneg21}")
r5 = {f: rg(f, 42, "2025-今") for f in FILTERS}
r4 = {f: rg(f, 42, "2023-2024") for f in FILTERS}
neg_regs = [rn for rn, *_ in REGIMES if np.median([rg(f, 42, rn).d_hit12 for f in FILTERS if rg(f, 42, rn) is not None]) < 0]
pos_regs = [rn for rn, *_ in REGIMES if rn not in neg_regs]
L.append("4. **方向随 regime 翻转，不是稳定的股票特性**（POOL6，T42，ΔP(hit12)）：" + "；".join(parts) + "。"
         f"2023-2024 段 7 个过滤器为 " + "；".join(f"{FLABEL[f]} {pp(r4[f].d_hit12, r4[f].d_hit12_p)}" for f in FILTERS) + f"；2025-今 段为 " + "；".join(f"{FLABEL[f]} {pp(r5[f].d_hit12, r5[f].d_hit12_p)}" for f in FILTERS) + "。"
         f"T42 中位 ΔP 为负（过滤器\"有用\"）的段：{'、'.join(neg_regs)}；为正（反向）的段：{'、'.join(pos_regs)}（2022 段 T21 为一致负、T42 因 n_贵 只有 39–231 而混杂）。同一个 AI capex 周期里相邻两段符号相反：2023-2024 六只股票中多数为负且 POOL6 4 个过滤器显著，2025-今 多数为正、无一显著。全样本 ≈0 是相反符号的分段互相抵消，不是\"处处无效\"；而在 t 日无法知道自己处于哪一种子段。\n")
both_neg = {}
for t in LONG_HIST:
    a = reg[(reg.ticker == t) & (reg["T"] == 42) & (reg.regime == "2023-2024")].set_index("filter").d_hit12
    b = reg[(reg.ticker == t) & (reg["T"] == 42) & (reg.regime == "2025-今")].set_index("filter").d_hit12
    both_neg[t] = int(((a < 0) & (b.reindex(a.index) < 0)).sum())
L.append(f"   单只层面两个 AI 段都为负（过滤器持续\"有用\"）的过滤器个数（共 7）：" + "，".join(f"{t} {n}" for t, n in both_neg.items()) + "。"
         "TSM、INTC 在两段里几乎所有过滤器都为负（涨多了就歇）；GOOGL、LITE 在 2025-今 段多数过滤器翻成 +18 到 +50 pp（涨多了继续涨），NVDA 两段都混杂。若 Phase B 保留技术过滤器，它在 TSM/INTC 上的历史表现与在 GOOGL/LITE 上是两回事。\n")

# 52 周高点 / max21 / 固定阈值
d52 = p42["dist52w"]; dmx = p42["max21"]
fx_r21 = fx[(fx.ticker == "POOL6") & (fx["filter"] == "ret21") & (fx["T"] == 42)].iloc[0]
fx_mx = fx[(fx.ticker == "POOL6") & (fx["filter"] == "max21") & (fx["T"] == 42)].iloc[0]
fx_r21_pos = int((fx[(fx.ticker.isin(LONG_HIST)) & (fx["filter"] == "ret21") & (fx["T"] == 42)].d_hit12 > 0).sum())
fx_mx_pos = int((fx[(fx.ticker.isin(LONG_HIST)) & (fx["filter"] == "max21") & (fx["T"] == 42)].d_hit12 > 0).sum())
d52_pos = int((cond[(cond.group == "long") & (cond["filter"] == "dist52w") & (cond.thr == 0.8) & (cond["T"] == 42)].d_hit12 > 0).sum())
L.append(f"5. **最差定义是\"接近 52 周高点\"，最强的反向证据来自绝对阈值**：距 52 周高点 ≥80% 分位时，POOL6 T42 ΔP(hit12) = {pp(d52.d_hit12, d52.d_hit12_p)} pp、Δ均值 {pp(d52.d_fwd_mean, d52.d_fwd_mean_p)} pp、ΔP(回撤≥10%) = {pp(d52.d_dd10, d52.d_dd10_p)} pp，6 只中 {d52_pos} 只 ΔP>0——处于新高附近的股票更少回撤、更多上涨，是卖 call 最差的时点。"
         f"用绝对阈值（不随自身历史漂移）时更清楚：21 日收益 ≥ +20% 后 POOL6 T42 ΔP(hit12) = {pp(fx_r21.d_hit12, fx_r21.d_hit12_p)} pp、Δ均值 {pp(fx_r21.d_fwd_mean, fx_r21.d_fwd_mean_p)} pp（6 只中 {fx_r21_pos} 只 ΔP>0，n_贵={fx_r21.n_exp}）；21 日内出现 ≥8% 单日涨幅后 ΔP(hit12) = {pp(fx_mx.d_hit12, fx_mx.d_hit12_p)} pp、Δ均值 {pp(fx_mx.d_fwd_mean, fx_mx.d_fwd_mean_p)} pp（{fx_mx_pos}/6 为正）。"
         "注意合并样本里高波动股（NVDA/MU/LITE）触发绝对阈值更频繁、自身基准被行权率也更高，存在成分偏差，但单只内部方向一致，结论不变：大涨之后 1–2 个月是继续涨（漂移），不是回落。\n")
L.append(f"6. **\"21 日最大单日涨幅\"是波动率信号而非方向信号**：≥80% 分位时 POOL6 ΔP(hit12,T42) = {pp(dmx.d_hit12, dmx.d_hit12_p)} pp（唯一点估计明显为负的过滤器），但 ΔP(回撤≥10%) = {pp(dmx.d_dd10, dmx.d_dd10_p)} pp（T21 {pp(p21['max21'].d_dd10, p21['max21'].d_dd10_p)} pp），两头都变宽。它对应的是 Phase B 里的 IV 高，不应放进\"股票贵\"这一侧。\n")

# SOXX 自身 vs 用 SOXX 过滤个股
sx42 = {f: g("SOXX", f, 0.8, 42) for f in FILTERS}
neg_sx = sum(1 for f in FILTERS if sx42[f].d_hit12 < 0)
mk42 = {f: mkt[(mkt.ticker == "POOL6|SOXX-filter") & (mkt["filter"] == f) & (mkt.thr == 0.8) & (mkt["T"] == 42)].iloc[0] for f in FILTERS}
mk21 = {f: mkt[(mkt.ticker == "POOL6|SOXX-filter") & (mkt["filter"] == f) & (mkt.thr == 0.8) & (mkt["T"] == 21)].iloc[0] for f in FILTERS}
L.append(f"7. **指数层面与个股层面系统性不同**：SOXX 自身\"贵\"之后 T42 ΔP(hit12) 7 个过滤器中 {neg_sx} 个为负（" + "；".join(f"{FLABEL[f]} {pp(sx42[f].d_hit12, sx42[f].d_hit12_p)}" for f in FILTERS) + "），指数超买后 1–2 个月有均值回归。"
         f"但把 SOXX 的\"贵\"状态拿来过滤个股，POOL6 T42 ΔP(hit12) 为 " + "；".join(f"{FLABEL[f]} {pp(mk42[f].d_hit12, mk42[f].d_hit12_p)}" for f in FILTERS) + f"；T21 为 " + "；".join(f"{pp(mk21[f].d_hit12, mk21[f].d_hit12_p)}" for f in FILTERS) + "。"
         "个股被行权与否由个股特有动量主导，指数超买信号传导不到个股层面。\n")

# 新股
cr = cond[(cond.ticker == "CRWV") & (cond.thr == 0.8) & (cond["T"] == 42) & cond.d_hit12.notna()]
nb = cond[(cond.ticker == "NBIS") & (cond.thr == 0.8) & (cond["T"] == 42) & cond.d_hit12.notna()]
L.append(f"8. **大盘股 vs 新股**：长历史 6 只上没有一个过滤器有预测力（见 1–5）；新股相反：CRWV 所有可算过滤器 T42 ΔP(hit12) 在 {cr.d_hit12.min()*100:+.0f} 到 {cr.d_hit12.max()*100:+.0f} pp（\"贵\"状态下 P(hit12) 最高 {cr.hit12_exp.max()*100:.0f}%，均值收益 {cr.fwd_mean_exp.min()*100:+.1f}% 到 {cr.fwd_mean_exp.max()*100:+.1f}%），"
         f"NBIS T42 在 {nb.d_hit12.min()*100:+.0f} 到 {nb.d_hit12.max()*100:+.0f} pp。方向与用户\"情绪推高后一两个月回落\"的直觉一致，但 CRWV 的\"贵\"只有 {int(cr.episodes_exp.min())}–{int(cr.episodes_exp.max())} 段、全部落在 2025-06-20 峰值 183.58 前后的一轮 IPO 暴涨暴跌上（现价 87.59），NBIS 只有 {int(nb.episodes_exp.min())}–{int(nb.episodes_exp.max())} 段；这是 1–2 条价格路径的描述，不是可外推的统计规律。CBRS 93 个交易日，什么都算不了。\n")

L.append("## 11. 对 Phase B 的直接含义\n")
L.append("- \"股票短期涨幅过大\"在 6 只长历史股上对 1–2 个月被行权概率没有可用的预测力：相对分位定义下 7 个过滤器都不显著、点估计多数在 ±5 pp 内；绝对阈值定义下方向反而是**更容易**被行权（动量/漂移）。Phase B 不应把技术性\"贵\"当作独立的开仓条件；如果用户坚持双条件（估值贵 且 期权贵），\"股票贵\"这一侧应只留远期估值倍数，技术过滤器要么删掉，要么只作为回撤/波动的辅助标签。\n"
         f"- 若一定要用一个技术定义，避开\"距 52 周高点\"（反向最强）；方向类过滤器中只有\"偏离 50 日线 z\"在 T21/T42 全样本点估计都为负（{pp(p21['z50'].d_hit12)} / {pp(p42['z50'].d_hit12)} pp），但不显著、幅度 ≤ 5 pp，分段为 2020-2021 {pp(rg('z50', 42, '2020-2021').d_hit12, rg('z50', 42, '2020-2021').d_hit12_p)}、2023-2024 {pp(rg('z50', 42, '2023-2024').d_hit12, rg('z50', 42, '2023-2024').d_hit12_p)}、2025-今 {pp(rg('z50', 42, '2025-今').d_hit12, rg('z50', 42, '2025-今').d_hit12_p)} pp，符号不稳定。\n"
         f"- 过滤器方向按段翻转：T42 中位 ΔP 为负的段 {'、'.join(neg_regs)}，为正的段 {'、'.join(pos_regs)}；与用户\"AI capex 加速\"判断最接近的 2025-今 段是反向（不显著）。Phase B 若保留技术过滤器，回测必须分段报告，任何\"有效\"结论都要说明它依赖哪一段。\n"
         "- 21 日最大单日涨幅（跳空）标记的是高波动期，两侧尾部都变宽，应交给期权 IV 那一侧（任务 B/Phase B）处理，不放在股票估值侧。\n"
         "- CRWV/NBIS/CBRS 的任何技术规则都无法用自身历史校准，Phase B 对它们只能用绝对阈值或不做技术过滤；结论要等至少 2–3 年数据。\n")
md_body = "".join(L)
with open(f"{OUT}/C_technical_filter.md", "w") as fh:
    fh.write(md_body)
print("report written", file=sys.stderr)
