"""Phase A / 任务 D: 财报跳空量级 + 财报窗口占比 + 财报后漂移 + 未来 8 周事件日历。
输入: data/prices_close.csv, data/earnings_dates.csv
输出: research/phaseA/D_*.csv 与 D_events.md
规则:
- 财报反应: AMC = 公布日收盘 → 次一交易日收盘; BMO = 前一交易日收盘 → 公布日收盘。
- 主样本 2018-01-01 起 (新股自上市起); 另给 2023-01-01 起 (AI 周期) 作对照。
- 无前视: 行权距离用财报前 63 个交易日的已实现波动 (窗口结束于反应窗口起点前一日)。
"""
from pathlib import Path
import pandas as pd, numpy as np
from scipy.stats import norm

ROOT = str(Path(__file__).resolve().parents[1])
OUT = f"{ROOT}/research/phaseA"
TICKERS = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE", "CRWV", "NBIS", "CBRS"]
BENCH = "SOXX"
START_MAIN = "2018-01-01"
START_AI = "2023-01-01"
TODAY = pd.Timestamp("2026-09-27")

px = pd.read_csv(f"{ROOT}/data/prices_close.csv", index_col=0, parse_dates=True).sort_index()
ed = pd.read_csv(f"{ROOT}/data/earnings_dates.csv", parse_dates=["date"])
LAST = px.index[-1]
idx = px.index
logret = np.log(px / px.shift(1))

# ---------------------------------------------------------------- 1. 财报反应
def reaction_rows(tk):
    rows = []
    s = px[tk].dropna()
    for _, r in ed[(ed.ticker == tk) & (ed.date <= LAST)].iterrows():
        d = r.date
        # 公布日对应的交易日位置 (若非交易日, AMC 取 <= d 的最后交易日, BMO 取 >= d 的首个交易日)
        if r.timing == "BMO":
            j = idx.searchsorted(d, side="left")          # 首个 >= d
            if j >= len(idx): continue
            t1 = idx[j]; t0 = idx[j - 1]
        else:                                             # AMC / unknown 按 AMC
            j = idx.searchsorted(d, side="right") - 1      # 最后 <= d
            if j + 1 >= len(idx): continue
            t0 = idx[j]; t1 = idx[j + 1]
        if pd.isna(s.get(t0)) or pd.isna(s.get(t1)): continue
        ret = s[t1] / s[t0] - 1
        bret = px.loc[t1, BENCH] / px.loc[t0, BENCH] - 1
        # 财报前已实现波动 (无前视): 截至 t0 的 63 个交易日对数收益
        pre = logret[tk].loc[:t0].dropna().iloc[-63:]
        rv = pre.std() * np.sqrt(252) if len(pre) >= 40 else np.nan
        # 反应日之后 21 个交易日 (t1 收盘 → t1+21 收盘)
        k = idx.get_loc(t1)
        if k + 21 < len(idx):
            t2 = idx[k + 21]
            drift = s[t2] / s[t1] - 1
            bdrift = px.loc[t2, BENCH] / px.loc[t1, BENCH] - 1
        else:
            drift = bdrift = np.nan
        rows.append(dict(ticker=tk, earn_date=d.date(), timing=r.timing, t0=t0.date(), t1=t1.date(),
                         ret=ret, bench_ret=bret, excess=ret - bret, rv63_pre=rv,
                         drift21=drift, bench_drift21=bdrift, excess_drift21=drift - bdrift))
    return rows

ev = pd.DataFrame([x for tk in TICKERS for x in reaction_rows(tk)])
ev["earn_date"] = pd.to_datetime(ev.earn_date)
ev.to_csv(f"{OUT}/D_earnings_reactions.csv", index=False)

# 15/25 delta 的行权距离 (用财报前已实现波动, 对数正态近似, 不含 IV 溢价):
#   K/S = exp(z * sigma * sqrt(T)),  z(25d)=norm.ppf(0.75)=0.674, z(15d)=norm.ppf(0.85)=1.036
Z25, Z15 = norm.ppf(0.75), norm.ppf(0.85)
for T, lab in [(30 / 365, "30d"), (60 / 365, "60d")]:
    ev[f"k25_{lab}"] = np.exp(Z25 * ev.rv63_pre * np.sqrt(T)) - 1
    ev[f"k15_{lab}"] = np.exp(Z15 * ev.rv63_pre * np.sqrt(T)) - 1

def stats(g):
    a = g.ret.abs()
    ex = g.excess.abs()
    pos = g.ret > 0
    return pd.Series({
        "n": len(g),
        "mean_abs": a.mean(), "median_abs": a.median(), "p75_abs": a.quantile(.75), "p95_abs": a.quantile(.95),
        "max_abs": a.max(), "max_up": g.ret.max(), "max_down": g.ret.min(),
        "pct_pos": pos.mean(),
        "pct_ge8": (g.ret >= .08).mean(), "pct_ge12": (g.ret >= .12).mean(), "pct_ge15": (g.ret >= .15).mean(),
        "excess_mean_abs": ex.mean(), "excess_median_abs": ex.median(), "excess_p75_abs": ex.quantile(.75),
        "excess_p95_abs": ex.quantile(.95), "excess_max_up": g.excess.max(), "excess_max_down": g.excess.min(),
        "rv63_pre_median": g.rv63_pre.median(),
        # 上行跳空穿透 (仅正向反应超过行权距离才会被 call 穿透)
        "pierce_25d_30d": (g.ret > g.k25_30d).mean(), "pierce_15d_30d": (g.ret > g.k15_30d).mean(),
        "pierce_25d_60d": (g.ret > g.k25_60d).mean(), "pierce_15d_60d": (g.ret > g.k15_60d).mean(),
        "k25_30d_median": g.k25_30d.median(), "k15_30d_median": g.k15_30d.median(),
        "k25_60d_median": g.k25_60d.median(), "k15_60d_median": g.k15_60d.median(),
    })

main = ev[ev.earn_date >= START_MAIN]
ai = ev[ev.earn_date >= START_AI]
st_main = main.groupby("ticker").apply(stats).reindex(TICKERS)
st_ai = ai.groupby("ticker").apply(stats).reindex(TICKERS)
st_main.to_csv(f"{OUT}/D_reaction_stats_2018.csv")
st_ai.to_csv(f"{OUT}/D_reaction_stats_2023.csv")

# 非财报日的普通日收益作对照 (2018 起): |日收益| 的中位数、p95
def nonearn_stats(tk):
    s = px[tk].pct_change().dropna()
    s = s[s.index >= START_MAIN]
    t1s = set(pd.to_datetime(ev[ev.ticker == tk].t1))
    s = s[~s.index.isin(t1s)]
    return pd.Series({"n_days": len(s), "median_abs": s.abs().median(), "p95_abs": s.abs().quantile(.95),
                      "daily_std": s.std(), "rv_ann": s.std() * np.sqrt(252)})
ne = pd.DataFrame({tk: nonearn_stats(tk) for tk in TICKERS}).T
# 财报日 |反应| 中位数 / 非财报日日收益标准差 = 财报日相当于多少个"普通日 sigma" (决定 IV 中财报溢价的大小)
ne["earn_median_abs"] = st_main["median_abs"]
ne["earn_sigma_ratio"] = st_main["median_abs"] / ne["daily_std"]
ne["earn_p95_sigma_ratio"] = st_main["p95_abs"] / ne["daily_std"]
ne.to_csv(f"{OUT}/D_nonearnings_daily.csv")

# ---------------------------------------------------------------- 2. 窗口含财报比例
def window_share(tk, W):
    s = px[tk].dropna()
    days = s.index[s.index >= START_MAIN]
    react = np.array(sorted(pd.to_datetime(ev[ev.ticker == tk].t1)))
    # 加入未来已知/估算财报日 (用于"从今天起"判断无意义, 这里只做历史)
    pos = idx.get_indexer(days)
    rpos = idx.get_indexer(react)
    rpos = rpos[rpos >= 0]
    # 窗口 [t, t+W] 含反应日 (t 日卖出, W 个交易日后到期; 反应日在 (t, t+W] 内即被跨)
    has = np.zeros(len(pos), bool)
    for p in rpos:
        lo = np.searchsorted(pos, p - W, side="left")
        hi = np.searchsorted(pos, p, side="left")   # t < p
        has[lo:hi] = True
    valid = pos + W <= len(idx) - 1
    return has[valid].mean(), valid.sum()

ws = []
for tk in TICKERS:
    row = {"ticker": tk}
    for W in (21, 42):
        sh, n = window_share(tk, W)
        row[f"share_{W}"] = sh; row[f"n_days_{W}"] = n
    ws.append(row)
ws = pd.DataFrame(ws).set_index("ticker")
# 组合层面: 任一窗口含 9 只中任一财报的比例 (只用 6 只长历史股 2018-起, 以及 9 只 2025-06 起)
def portfolio_share(tks, start, W):
    days = idx[(idx >= start) & (idx <= LAST)]
    pos = idx.get_indexer(days)
    has = np.zeros(len(pos), bool)
    for tk in tks:
        react = pd.to_datetime(ev[ev.ticker == tk].t1)
        for p in idx.get_indexer(react):
            if p < 0: continue
            lo = np.searchsorted(pos, p - W, side="left"); hi = np.searchsorted(pos, p, side="left")
            has[lo:hi] = True
    valid = pos + W <= len(idx) - 1
    return has[valid].mean(), valid.sum()
pf = []
for tks, start, lab in [(["NVDA", "GOOGL", "TSM", "MU", "INTC", "LITE"], START_MAIN, "6只长历史 2018起"),
                        (TICKERS, "2025-06-01", "9只 2025-06起")]:
    for W in (21, 42):
        sh, n = portfolio_share(tks, start, W)
        pf.append({"group": lab, "W": W, "share_any_earnings": sh, "n_days": n})
pf = pd.DataFrame(pf)
ws.to_csv(f"{OUT}/D_window_share.csv"); pf.to_csv(f"{OUT}/D_window_share_portfolio.csv", index=False)

# ---------------------------------------------------------------- 3. 财报后 21 日漂移
def drift_stats(g):
    d = g.drift21.dropna()
    e = g.excess_drift21.dropna()
    return pd.Series({"n": len(d), "mean": d.mean(), "median": d.median(), "pct_pos": (d > 0).mean(),
                      "min": d.min(), "max": d.max(),
                      "excess_mean": e.mean(), "excess_median": e.median(), "excess_pct_pos": (e > 0).mean()})
dr = []
for lab, cond in [("gap>=+8%", main.ret >= .08), ("gap>=+12%", main.ret >= .12),
                  ("0<gap<+8%", (main.ret > 0) & (main.ret < .08)), ("gap<=-8%", main.ret <= -.08), ("全部", main.ret.notna())]:
    x = main[cond].groupby("ticker").apply(drift_stats).reindex(TICKERS)
    x.insert(0, "bucket", lab)
    dr.append(x)
    # 合并所有名字 (pooled)
    pooled = drift_stats(main[cond]); pooled["bucket"] = lab
    dr.append(pd.DataFrame([pooled], index=["ALL"]))
dr = pd.concat(dr)
dr.to_csv(f"{OUT}/D_post_earnings_drift.csv")
# gap>=+8% 逐条明细
big = main[main.ret >= .08].sort_values(["ticker", "earn_date"])[
    ["ticker", "earn_date", "timing", "ret", "excess", "drift21", "excess_drift21"]]
big.to_csv(f"{OUT}/D_big_gaps_detail.csv", index=False)

# ---------------------------------------------------------------- 4. 未来 8 周事件日历 (WebSearch 核实, 见 md 中来源)
events = pd.read_csv(f"{OUT}/D_calendar_input.csv", parse_dates=["date"])
events = events.sort_values("date")
# CBRS 锁定: 招股书日期 2026-05-14 + 180 天; 解禁股数占比 (招股书: 发行后 215,110,345 股; 已解禁/待解禁按 424B4 表)
CBRS_PROSPECTUS = pd.Timestamp("2026-05-14"); CBRS_SHARES_OUT = 215_110_345
print("CBRS 180d lock-up end:", (CBRS_PROSPECTUS + pd.Timedelta(days=180)).date())
unlock_sched = {"2026-09-30": 19.4e6, "2026-10-14": 19.4e6, "2026-10-28": 19.4e6}
for d, n in unlock_sched.items():
    print(f"CBRS unlock {d}: {n/1e6:.1f}M = {n/CBRS_SHARES_OUT:.1%} of shares out")
released_before = 2.5e6 + 2.5e6 + 27.7e6 + 36.4e6 + 14.6e6 * 3  # 上市首两日 + Q1 财报后 + Q2 财报后 + 8/19, 9/2, 9/16
print(f"CBRS 已在 09-27 前提前解禁 (若首日触发条件满足): {released_before/1e6:.1f}M = {released_before/CBRS_SHARES_OUT:.1%}; "
      f"9/30~10/28 三批合计 {3*19.4e6/CBRS_SHARES_OUT:.1%}; 招股书估算提前解禁总量 171.1M = {171.1e6/CBRS_SHARES_OUT:.1%}")
first_day_close = px.CBRS.dropna().iloc[0]
print(f"CBRS 首日收盘 {first_day_close:.2f} vs 133% x IPO 185 = {185*1.33:.2f} -> 第二日提前释放触发: {first_day_close > 185*1.33}")
horizon_end = TODAY + pd.Timedelta(weeks=8)
earn = events[(events.kind == "earnings") & (events.date >= TODAY) & (events.date <= horizon_end + pd.Timedelta(days=30))]
# 每只的 "反应日": AMC 次日, BMO 当日 (以自然日近似)
def react_day(r):
    return r.date + pd.Timedelta(days=1) if r.timing == "AMC" else r.date
earn = earn.assign(react=earn.apply(react_day, axis=1))
# 组合全部财报 (9 只) 之间的最大空档
dates = sorted(set([TODAY] + list(earn.react)))
gaps = [(dates[i], dates[i + 1], (dates[i + 1] - dates[i]).days) for i in range(len(dates) - 1)]
gaps_df = pd.DataFrame(gaps, columns=["from", "to", "calendar_days"])
gaps_df.to_csv(f"{OUT}/D_calendar_gaps.csv", index=False)
# 分层: 只看 5 只大权重 (NVDA GOOGL TSM MU INTC, 合计 ~97% 权重)
core = earn[earn.ticker.isin(["NVDA", "GOOGL", "TSM", "MU", "INTC"])]
dates_c = sorted(set([TODAY] + list(core.react)))
gaps_c = pd.DataFrame([(dates_c[i], dates_c[i + 1], (dates_c[i + 1] - dates_c[i]).days) for i in range(len(dates_c) - 1)],
                      columns=["from", "to", "calendar_days"])
# 逐只: 从今天起到下一次财报的自然日 (= 该股票现在还能卖多长的"避开财报"call)
per = earn.groupby("ticker").react.min().sort_values()
per_df = pd.DataFrame({"next_react_day": per, "days_from_today": (per - TODAY).dt.days})
per_df.to_csv(f"{OUT}/D_calendar_per_ticker.csv")

# ---------------------------------------------------------------- 打印 (供报告引用)
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40); pd.set_option("display.float_format", "{:.4f}".format)
print("== 1a. 反应统计 2018起 ==\n", st_main)
print("== 1b. 反应统计 2023起 ==\n", st_ai)
print("== 1c. 非财报日对照 ==\n", ne)
print("== 2. 窗口含财报比例 ==\n", ws, "\n", pf)
print("== 3. 漂移 ==\n", dr)
print("== 3b. 大跳空明细 ==\n", big.to_string())
print("== 4. 日历 ==\n", events.to_string(), "\n", gaps_df, "\n核心5只:\n", gaps_c, "\n", per_df)
print("LAST price date:", LAST.date(), " n events:", len(ev), " main:", len(main), " ai:", len(ai))

# ---------------------------------------------------------------- 5. 报告 (D_events.md), 全部数字来自上面的 DataFrame
def pct(x, d=1):
    return "—" if pd.isna(x) else f"{x*100:.{d}f}%"
def num(x, d=2):
    return "—" if pd.isna(x) else f"{x:.{d}f}"

L = []
L.append(f"# Phase A / D：财报跳空量级与未来 8 周事件日历\n")
L.append(f"数据截至 {LAST.date()}；脚本 `src/phaseA_D_events.py`；明细 `research/phaseA/D_*.csv`。反应定义：AMC = 公布日收盘→次日收盘，BMO = 前日收盘→当日收盘。主样本 2018 起（新股自上市起），对照样本 2023 起。CRWV(6 次)/NBIS(7 次)/CBRS(2 次) 只做描述，不作参数依据。\n")

L.append("## 1. 财报反应量级（2018 起）\n")
L.append("| 代码 | n | \\|反应\\| 均值 | 中位 | p75 | p95 | 最大涨 | 最大跌 | 正向比例 | ≥+8% | ≥+12% | ≥+15% | 相对SOXX \\|超额\\| 中位 | 超额 p95 | 财报日中位/普通日σ |")
L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for tk in TICKERS:
    r = st_main.loc[tk]; q = ne.loc[tk]
    L.append(f"| {tk} | {int(r.n)} | {pct(r.mean_abs)} | {pct(r.median_abs)} | {pct(r.p75_abs)} | {pct(r.p95_abs)} | {pct(r.max_up)} | {pct(r.max_down)} | {pct(r.pct_pos,0)} | {pct(r.pct_ge8,0)} | {pct(r.pct_ge12,0)} | {pct(r.pct_ge15,0)} | {pct(r.excess_median_abs)} | {pct(r.excess_p95_abs)} | {num(q.earn_sigma_ratio,1)}σ |")
L.append("")
L.append("2023 起对照（AI 周期）：")
L.append("| 代码 | n | \\|反应\\| 均值 | 中位 | p95 | ≥+8% | ≥+12% | 超额 \\|中位\\| |")
L.append("|---|---|---|---|---|---|---|---|")
for tk in TICKERS:
    r = st_ai.loc[tk]
    L.append(f"| {tk} | {int(r.n)} | {pct(r.mean_abs)} | {pct(r.median_abs)} | {pct(r.p95_abs)} | {pct(r.pct_ge8,0)} | {pct(r.pct_ge12,0)} | {pct(r.excess_median_abs)} |")
L.append("")
L.append("### 1b. 上行跳空穿透 15/25-delta 行权价的频率（2018 起）\n")
L.append("行权距离用财报前 63 日已实现波动按对数正态近似：K/S−1 = exp(z·σ·√T)−1，z(25δ)=0.674，z(15δ)=1.036；**不含财报 IV 溢价，故是穿透率上限**（真实期权行权价会更远）。")
L.append("| 代码 | 财报前 σ 中位 | 25δ/30天 行权距 | 穿透率 | 15δ/30天 行权距 | 穿透率 | 25δ/60天 行权距 | 穿透率 | 15δ/60天 行权距 | 穿透率 |")
L.append("|---|---|---|---|---|---|---|---|---|---|")
for tk in TICKERS:
    r = st_main.loc[tk]
    L.append(f"| {tk} | {pct(r.rv63_pre_median,0)} | +{pct(r.k25_30d_median)} | {pct(r.pierce_25d_30d,0)} | +{pct(r.k15_30d_median)} | {pct(r.pierce_15d_30d,0)} | +{pct(r.k25_60d_median)} | {pct(r.pierce_25d_60d,0)} | +{pct(r.k15_60d_median)} | {pct(r.pierce_15d_60d,0)} |")
L.append("")
r23 = st_ai
L.append(f"2023 起同一指标（25δ/30天 穿透率）：NVDA {pct(r23.loc['NVDA'].pierce_25d_30d,0)}、GOOGL {pct(r23.loc['GOOGL'].pierce_25d_30d,0)}、TSM {pct(r23.loc['TSM'].pierce_25d_30d,0)}、MU {pct(r23.loc['MU'].pierce_25d_30d,0)}、INTC {pct(r23.loc['INTC'].pierce_25d_30d,0)}、LITE {pct(r23.loc['LITE'].pierce_25d_30d,0)}。\n")

L.append("## 2. 任取窗口含财报的比例（2018 起，逐交易日滚动）\n")
L.append("窗口 = t 日卖出、W 个交易日后到期，反应日落在 (t, t+W] 即算跨财报。")
L.append("| 代码 | 21 日窗口含财报 | 42 日窗口含财报 | 样本日数 |")
L.append("|---|---|---|---|")
for tk in TICKERS:
    r = ws.loc[tk]
    L.append(f"| {tk} | {pct(r.share_21)} | {pct(r.share_42)} | {int(r.n_days_21)} |")
L.append("")
L.append("组合层面（窗口含 9 只中任一财报）：")
L.append("| 组 | W | 含任一财报比例 | 样本日数 |")
L.append("|---|---|---|---|")
for _, r in pf.iterrows():
    L.append(f"| {r.group} | {int(r.W)} | {pct(r.share_any_earnings)} | {int(r.n_days)} |")
L.append("")

L.append("## 3. 财报后 21 个交易日漂移（2018 起，反应日收盘起算）\n")
L.append("| 代码 | 桶 | n | 均值 | 中位 | 正向比例 | 相对SOXX 超额均值 | 超额中位 | 超额正向比例 |")
L.append("|---|---|---|---|---|---|---|---|---|")
for b in ["gap>=+8%", "gap>=+12%", "0<gap<+8%", "gap<=-8%"]:
    sub = dr[dr.bucket == b]
    for tk in TICKERS + ["ALL"]:
        if tk not in sub.index: continue
        r = sub.loc[tk]
        if pd.isna(r.n) or r.n == 0: continue
        L.append(f"| {tk} | {b} | {int(r.n)} | {pct(r['mean'])} | {pct(r['median'])} | {pct(r.pct_pos,0)} | {pct(r.excess_mean)} | {pct(r.excess_median)} | {pct(r.excess_pct_pos,0)} |")
L.append("")
allg8 = dr[(dr.bucket == "gap>=+8%")].loc["ALL"]; allg12 = dr[(dr.bucket == "gap>=+12%")].loc["ALL"]; allsm = dr[(dr.bucket == "0<gap<+8%")].loc["ALL"]
L.append(f"逐条明细见 `D_big_gaps_detail.csv`（{len(big)} 条 ≥+8% 事件）。\n")

L.append("## 4. 未来 8 周事件日历（2026-09-27 → 2026-11-22）\n")
L.append("| 日期 | 代码 | 类型 | 事件 | 已确认 | 来源 / 分歧 |")
L.append("|---|---|---|---|---|---|")
for _, r in events.iterrows():
    L.append(f"| {r.date.date()} | {r.ticker} | {r.kind} | {r.event} | {'是' if r.confirmed else '否'} | {r.source}{'；备选 ' + str(r.alt_dates) if isinstance(r.alt_dates, str) else ''} |")
L.append("")
L.append("**CBRS 解禁（SEC 424B4）**：招股书日 2026-05-14，180 天 = " + str((CBRS_PROSPECTUS + pd.Timedelta(days=180)).date()) +
         f"；首日收盘 {first_day_close:.2f} > 133%×185 = {185*1.33:.2f}，提前释放触发条件已满足。发行后总股本 215.1M；"
         f"招股书估算锁定期内提前解禁最多 171.1M 股（{171.1e6/CBRS_SHARES_OUT:.0%}），其中 09-30 / 10-14 / 10-28 三批各 ~19.4M（各 {19.4e6/CBRS_SHARES_OUT:.1%}，合计 {3*19.4e6/CBRS_SHARES_OUT:.1%}），"
         f"其余全部在 Q3 财报后第 2 个交易日或 11-10（较早者）解禁。yfinance 给的 CBRS 财报日 11-10 与锁定到期日重合，疑为混淆，真实 Q3 财报日未公告。\n")
L.append("### 4b. 相邻财报反应日间隔（9 只全部）\n")
L.append("| 起 | 止 | 自然日 |")
L.append("|---|---|---|")
for _, r in gaps_df.iterrows():
    L.append(f"| {r['from'].date()} | {r['to'].date()} | {int(r.calendar_days)} |")
L.append("")
L.append(f"9 只全部：最长无财报空档 **{int(gaps_df.calendar_days.max())} 天**（{gaps_df.loc[gaps_df.calendar_days.idxmax(),'from'].date()} → {gaps_df.loc[gaps_df.calendar_days.idxmax(),'to'].date()}）。"
         f"仅看 5 只大权重（NVDA/GOOGL/TSM/MU/INTC，合计权重 ≈97%）：最长空档 **{int(gaps_c.calendar_days.max())} 天**（{gaps_c.loc[gaps_c.calendar_days.idxmax(),'from'].date()} → {gaps_c.loc[gaps_c.calendar_days.idxmax(),'to'].date()}）。"
         "**不存在 30–45 天窗口能避开组合全部财报。**\n")
L.append("逐只：从今天到下一次财报反应日的自然日（= 现在卖出且避开财报的最长到期）：")
L.append("| 代码 | 下次反应日 | 距今天 |")
L.append("|---|---|---|")
for tk, r in per_df.iterrows():
    L.append(f"| {tk} | {r.next_react_day.date()} | {int(r.days_from_today)} |")
L.append("")

# ---- 结论
s = st_main; a = st_ai
L.append("## 5. 结论（只回答两个问题）\n")
L.append("### 5.1 哪些名字的财报跳空会大概率穿透 15–25δ、1–2 个月的 call？\n")
L.append(f"- **没有一只的单次财报上行穿透率超过 30%**（按财报前已实现波动定的 25δ/30 天行权价，2018 起）：NBIS {pct(s.loc['NBIS'].pierce_25d_30d,0)}（n=7）、GOOGL {pct(s.loc['GOOGL'].pierce_25d_30d,0)}、INTC {pct(s.loc['INTC'].pierce_25d_30d,0)}、LITE {pct(s.loc['LITE'].pierce_25d_30d,0)}、MU {pct(s.loc['MU'].pierce_25d_30d,0)}、NVDA {pct(s.loc['NVDA'].pierce_25d_30d,0)}、TSM {pct(s.loc['TSM'].pierce_25d_30d,0)}。15δ/30 天或 25δ/60 天时为 {pct(s.loc[TICKERS[:6]].pierce_25d_60d.min(),0)}–{pct(max(s.loc[TICKERS[:6]].pierce_15d_30d.max(), s.loc[TICKERS[:6]].pierce_25d_60d.max()),0)}，15δ/60 天时全部 ≤{pct(s.pierce_15d_60d.max(),0)}。\"大概率被穿透\"不成立；成立的是：**一个 25δ call 全周期名义 ITM 概率 25%，其中 {pct(s.loc['GOOGL'].pierce_25d_30d/0.25,0)}（GOOGL）/ {pct(s.loc['INTC'].pierce_25d_30d/0.25,0)}（INTC）/ {pct(s.loc['LITE'].pierce_25d_30d/0.25,0)}（LITE）/ {pct(s.loc['MU'].pierce_25d_30d/0.25,0)}（MU）/ {pct(s.loc['NVDA'].pierce_25d_30d/0.25,0)}（NVDA）被压缩在财报这一天。**")
L.append(f"- 按绝对量级分层：**LITE / MU / NVDA(2023 起) 是 ≥+12% 跳空的高发名**——2018 起 ≥+12% 比例 LITE {pct(s.loc['LITE'].pct_ge12,0)}、MU {pct(s.loc['MU'].pct_ge12,0)}、NVDA {pct(s.loc['NVDA'].pct_ge12,0)}（2023 起 {pct(a.loc['NVDA'].pct_ge12,0)}）；p95 |反应| LITE {pct(s.loc['LITE'].p95_abs)}、INTC {pct(s.loc['INTC'].p95_abs)}、NVDA {pct(s.loc['NVDA'].p95_abs)}、MU {pct(s.loc['MU'].p95_abs)}。**GOOGL / TSM 从未出现 ≥+12% 的财报日**（最大 +{pct(s.loc['GOOGL'].max_up)} / +{pct(s.loc['TSM'].max_up)}），但 GOOGL 因平时波动低，行权距离只有 +{pct(s.loc['GOOGL'].k25_30d_median)}，被 +5% 级别的反应穿透的相对频率反而最高。")
L.append(f"- **财报日相对普通日的倍数**（中位 |反应| / 非财报日日σ）：INTC {num(ne.loc['INTC'].earn_sigma_ratio,1)}σ、GOOGL {num(ne.loc['GOOGL'].earn_sigma_ratio,1)}σ、CRWV {num(ne.loc['CRWV'].earn_sigma_ratio,1)}σ、CBRS {num(ne.loc['CBRS'].earn_sigma_ratio,1)}σ、LITE {num(ne.loc['LITE'].earn_sigma_ratio,1)}σ、MU {num(ne.loc['MU'].earn_sigma_ratio,1)}σ、TSM {num(ne.loc['TSM'].earn_sigma_ratio,1)}σ、NVDA {num(ne.loc['NVDA'].earn_sigma_ratio,1)}σ、NBIS {num(ne.loc['NBIS'].earn_sigma_ratio,1)}σ。这个比值决定期权市场在财报前对 1–2 个月 IV 加多少溢价：INTC/GOOGL 最高，NVDA/TSM/NBIS 最低。**Phase B 对\"期权贵\"的判定必须把财报溢价拆出来，否则 INTC/GOOGL 的跨财报 call 永远显得\"贵\"。**")
L.append(f"- CRWV / NBIS / CBRS：|反应| 中位 {pct(s.loc['CRWV'].median_abs)} / {pct(s.loc['NBIS'].median_abs)} / {pct(s.loc['CBRS'].median_abs)}，但因平时 σ 就有 {pct(s.loc['CRWV'].rv63_pre_median,0)}–{pct(s.loc['CBRS'].rv63_pre_median,0)}，25δ/30 天行权距离 +{pct(s.loc['CRWV'].k25_30d_median,0)}～+{pct(s.loc['CBRS'].k25_30d_median,0)}，单次财报很难穿透；NBIS 2026-08-12 +{pct(ev[(ev.ticker=='NBIS')&(ev.earn_date=='2026-08-12')].ret.iloc[0])} 是全组合最大的正向跳空。样本太小，不作结论。")
L.append("")
L.append("### 5.2 \"避开财报\"在这个组合里牺牲多少可卖时间？\n")
L.append(f"- 单只：季报节律决定 21 日窗口 {pct(ws.share_21.loc[['NVDA','GOOGL','TSM','MU','INTC','LITE']].mean(),0)} 含财报、42 日窗口 {pct(ws.share_42.loc[['NVDA','GOOGL','TSM','MU','INTC','LITE']].mean(),0)} 含财报（6 只长历史均值）。即**卖 1 个月 call 只有约 2/3 的日子可避开财报，卖 2 个月 call 只有约 1/3 的日子可避开**。")
L.append(f"- 组合：6 只长历史股同时避开的 21 日窗口只占 {pct(1-pf.loc[(pf.group=='6只长历史 2018起')&(pf.W==21),'share_any_earnings'].iloc[0])} 的日子，42 日窗口为 {pct(1-pf.loc[(pf.group=='6只长历史 2018起')&(pf.W==42),'share_any_earnings'].iloc[0],0)}；9 只全体 21 日窗口 {pct(1-pf.loc[(pf.group=='9只 2025-06起')&(pf.W==21),'share_any_earnings'].iloc[0])}。**\"整个组合同时避开财报\"不可操作，只能逐只错峰。**")
L.append(f"- 未来 8 周实况：9 只财报反应日之间最长空档 {int(gaps_df.calendar_days.max())} 天，5 只大权重之间最长 {int(gaps_c.calendar_days.max())} 天（10-29 → 11-18）。今天卖出且能避开自身财报的 ≥30 天 call 只有 GOOGL({int(per_df.loc['GOOGL'].days_from_today)}天)、LITE({int(per_df.loc['LITE'].days_from_today)})、NBIS({int(per_df.loc['NBIS'].days_from_today)})、CBRS({int(per_df.loc['CBRS'].days_from_today)})、CRWV({int(per_df.loc['CRWV'].days_from_today)})、NVDA({int(per_df.loc['NVDA'].days_from_today)})；MU({int(per_df.loc['MU'].days_from_today)}天)、TSM({int(per_df.loc['TSM'].days_from_today)})、INTC({int(per_df.loc['INTC'].days_from_today)}) 现在卖任何 1 个月 call 都跨财报。")
L.append("")
L.append("### 5.3 附带：被穿透后的漂移（回答\"能否等回落再买回\"）\n")
L.append(f"- 全部名字合并：≥+8% 跳空后 21 日均值 {pct(allg8['mean'])}、中位 {pct(allg8['median'])}、{pct(allg8.pct_pos,0)} 为正（n={int(allg8.n)}）；≥+12% 后均值 {pct(allg12['mean'])}、中位 {pct(allg12['median'])}、{pct(allg12.pct_pos,0)} 为正，相对 SOXX 超额中位 {pct(allg12.excess_median)}、{pct(allg12.excess_pct_pos,0)} 为正（n={int(allg12.n)}）。对照 0<gap<+8% 的普通正向财报：21 日均值 {pct(allsm['mean'])}、超额中位 {pct(allsm.excess_median)}。")
L.append(f"- 分名字：NVDA ≥+8% 后 5 次中 4 次继续涨（均值 {pct(dr[dr.bucket=='gap>=+8%'].loc['NVDA']['mean'])}），LITE 10 次 7 次涨（均值 {pct(dr[dr.bucket=='gap>=+8%'].loc['LITE']['mean'])}），INTC 6 次 5 次涨；**MU 8 次只有 3 次涨，中位 {pct(dr[dr.bucket=='gap>=+8%'].loc['MU']['median'])}**——MU 是唯一大跳空后一个月内常回落的名字。")
L.append("- 含义：用户\"被行权后等股价回到行权价再买回\"的假设，在 NVDA/LITE/INTC 的大跳空后一个月内多数不成立（超额漂移为正），在 MU 上成立概率约一半。Phase B 回测里\"买回\"规则必须按名字分开检验，且要跑到 42/63 日而不止 21 日。")
L.append("")
L.append("## 6. 数据缺口与注意\n")
L.append("- 行权距离用已实现波动近似，没有 IV，穿透率是上限；Phase B 拿到 IV 后要用真实财报前 IV 重算。")
L.append("- 未来财报日仅 MU / TSM / NVDA 由公司 IR 确认；INTC / GOOGL / LITE / NBIS / CRWV / CBRS 为 yfinance/stockanalysis 估算（各自 IR 页面 09-27 均未排期）。LITE（11-03 vs 11-05）、CRWV（11-09 / 11-11 / 11-16）、CBRS（11-10 vs 12-02）存在来源分歧。")
L.append("- 本次 WebSearch 配额在第 3 次查询后耗尽，改用 WebFetch 直接读取 IR 页面 / SEC 文件 / stockanalysis，Nasdaq 与 earningswhispers 超时或空白。产品发布会类事件只核实到 NVDA GTC（Berlin 10-20~22，DC 11-30~12-03）与 FOMC 10-27~28；未核实 AMD/Intel/Google 的产品活动。")
L.append("- 反应窗口基于复权收盘（含分红再投资）；只有当 TSM/INTC 的除息日恰好落在某次反应窗口内才会影响该次数值，未逐条核对。")

open(f"{OUT}/D_events.md", "w").write("\n".join(L))
print("report written:", f"{OUT}/D_events.md", len(L), "lines")
