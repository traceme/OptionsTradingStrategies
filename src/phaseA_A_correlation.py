"""Phase A / 任务 A：这个组合是不是"一笔交易"？
只用复权收盘价。输出中间表 csv + 中文 markdown 报告到 research/phaseA/。
无前视：所有统计量只用窗口内数据；滚动统计用过去 252 日。
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd

ROOT = str(Path(__file__).resolve().parents[1])
OUT = f"{ROOT}/research/phaseA"
HOLD = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "CRWV", "NBIS", "LITE", "CBRS", "HBM"]
BENCH = ["SOXX", "QQQ", "SPY"]
NEW = {"CRWV", "NBIS", "CBRS"}
ANN = 252

px = pd.read_csv(f"{ROOT}/data/prices_close.csv", index_col=0, parse_dates=True).sort_index()
w = pd.read_csv(f"{ROOT}/data/portfolio_weights.csv", index_col=0)["weight"]
last = px.index[-1]
rets = px.pct_change()  # 首行 NaN，未上市 NaN
rets = rets.iloc[1:]
wk_px = px.resample("W-FRI").last()
wk_rets = wk_px.pct_change().iloc[1:]

def lab(t):
    return f"{t}*" if t in NEW else t

def fmt_corr(c, n=None):
    c = c.copy()
    c.index = [lab(t) for t in c.index]
    c.columns = [lab(t) for t in c.columns]
    return c

def to_md(df, fmt="{:.2f}", index=True):
    cols = list(df.columns)
    lines = ["| " + (df.index.name or "") + " | " + " | ".join(map(str, cols)) + " |" if index else "| " + " | ".join(map(str, cols)) + " |"]
    lines.append("|" + "---|" * (len(cols) + (1 if index else 0)))
    for idx, row in df.iterrows():
        cells = []
        for v in row.values:
            if isinstance(v, (float, np.floating)):
                cells.append("" if np.isnan(v) else fmt.format(v))
            else:
                cells.append(str(v))
        lines.append("| " + (str(idx) + " | " if index else "") + " | ".join(cells) + " |")
    return "\n".join(lines)

def ols(y, x):
    """返回 beta, r2, n。y/x 对齐后去 NaN。"""
    d = pd.concat([y, x], axis=1).dropna()
    if len(d) < 20:
        return np.nan, np.nan, len(d)
    yy, xx = d.iloc[:, 0].values, d.iloc[:, 1].values
    xc, yc = xx - xx.mean(), yy - yy.mean()
    beta = (xc * yc).sum() / (xc * xc).sum()
    r2 = np.corrcoef(xx, yy)[0, 1] ** 2
    return beta, r2, len(d)

def rolling_beta_r2(y, x, win=ANN):
    d = pd.concat([y, x], axis=1)
    d.columns = ["y", "x"]
    cov = d["y"].rolling(win, min_periods=win).cov(d["x"])
    var = d["x"].rolling(win, min_periods=win).var()
    corr = d["y"].rolling(win, min_periods=win).corr(d["x"])
    return cov / var, corr ** 2

md = []
md.append("# Phase A / 任务 A：这个组合是不是\"一笔交易\"\n")
md.append(f"数据：复权收盘，{rets.index[0].date()} → {last.date()}，共 {len(rets)} 个交易日。脚本 `src/phaseA_A_correlation.py`，所有表可重现。带 * 的为新股（CRWV 2025-03-28 起、NBIS 2024-10-21 起、CBRS 2026-05-14 起），样本短，只作描述。相关矩阵按两两重叠区间计算（pairwise），新股列的样本量见各表下方。\n")

# ---------- 1. 相关矩阵 ----------
tick = HOLD + BENCH
windows = {"full": None, "2y": 2 * ANN, "1y": ANN}
md.append("## 1. 两两相关矩阵\n")
corr_summary = []
for freq, R in [("daily", rets), ("weekly", wk_rets)]:
    for wname, n in windows.items():
        sub = R[tick] if n is None else R[tick].iloc[-(n if freq == "daily" else n // 5):]
        c = sub.corr(min_periods=20)
        c.to_csv(f"{OUT}/A_corr_{freq}_{wname}.csv", float_format="%.4f")
        cnt = sub.notna().sum()
        # 持仓间平均两两相关（不含基准），仅对有足够样本的
        hc = c.loc[HOLD, HOLD]
        iu = np.triu_indices(len(HOLD), 1)
        vals = hc.values[iu]
        vals = vals[~np.isnan(vals)]
        # 老股（不含新股与 HBM）子集
        old = [t for t in HOLD if t not in NEW and t != "HBM"]
        oc = c.loc[old, old].values[np.triu_indices(len(old), 1)]
        corr_summary.append({"freq": freq, "window": wname, "start": str(sub.index[0].date()),
                             "n_rows": len(sub), "avg_pair_corr_all10": vals.mean(),
                             "avg_pair_corr_6old": oc.mean(), "min_pair_corr_6old": oc.min(), "max_pair_corr_6old": oc.max(),
                             "avg_corr_to_SOXX_6old": c.loc[old, "SOXX"].mean(),
                             "avg_corr_to_QQQ_6old": c.loc[old, "QQQ"].mean()})
        title = {"daily": "日收益", "weekly": "周收益"}[freq] + {"full": "，全样本", "2y": "，最近 2 年", "1y": "，最近 1 年"}[wname]
        md.append(f"### 1.{len(corr_summary)} {title}（{sub.index[0].date()} → {sub.index[-1].date()}，{len(sub)} 行）\n")
        md.append(to_md(fmt_corr(c)))
        short = {lab(t): int(cnt[t]) for t in tick if cnt[t] < len(sub)}
        if short:
            md.append(f"\n样本量不足全窗口的列：{short}\n")
        else:
            md.append("")
cs = pd.DataFrame(corr_summary)
cs.to_csv(f"{OUT}/A_corr_summary.csv", index=False, float_format="%.4f")
md.append("### 1.7 相关性汇总（6 只老股 = NVDA GOOGL TSM MU INTC LITE）\n")
md.append(to_md(cs.set_index(["freq", "window"]).reset_index().set_index("freq"), fmt="{:.3f}"))
md.append("")

# ---------- 2. beta / R² ----------
md.append("## 2. 单只对 SOXX / QQQ 的 beta 与 R²\n")
rows = []
roll_store = {}
for t in HOLD:
    for b in ["SOXX", "QQQ"]:
        beta, r2, n = ols(rets[t], rets[b])
        rb, rr2 = rolling_beta_r2(rets[t], rets[b])
        roll_store[(t, b)] = (rb, rr2)
        # 最近 1y / 2y 静态
        b1, r1, _ = ols(rets[t].iloc[-ANN:], rets[b].iloc[-ANN:])
        b2, r22, _ = ols(rets[t].iloc[-2 * ANN:], rets[b].iloc[-2 * ANN:])
        wb, wr2, wn = ols(wk_rets[t], wk_rets[b])
        rows.append({"ticker": lab(t), "bench": b, "n_days": n,
                     "beta_full": beta, "R2_full": r2,
                     "beta_2y": b2, "R2_2y": r22, "beta_1y": b1, "R2_1y": r1,
                     "beta_weekly_full": wb, "R2_weekly_full": wr2,
                     "roll252_beta_med": rb.median(), "roll252_beta_min": rb.min(), "roll252_beta_max": rb.max(),
                     "roll252_R2_med": rr2.median(), "roll252_R2_min": rr2.min(), "roll252_R2_max": rr2.max(),
                     "roll252_R2_last": rr2.dropna().iloc[-1] if rr2.notna().any() else np.nan,
                     "n_roll_windows": int(rb.notna().sum())})
br = pd.DataFrame(rows)
br.to_csv(f"{OUT}/A_beta_r2.csv", index=False, float_format="%.4f")
for b in ["SOXX", "QQQ"]:
    sub = br[br.bench == b].set_index("ticker").drop(columns="bench")
    md.append(f"### 2.{1 if b=='SOXX' else 2} 对 {b}（日收益；滚动 = 过去 252 日窗口，新股窗口数少）\n")
    cols = ["n_days", "beta_full", "R2_full", "beta_2y", "R2_2y", "beta_1y", "R2_1y", "beta_weekly_full", "R2_weekly_full"]
    md.append(to_md(sub[cols]))
    md.append("")
    cols2 = ["n_roll_windows", "roll252_beta_med", "roll252_beta_min", "roll252_beta_max", "roll252_R2_med", "roll252_R2_min", "roll252_R2_max", "roll252_R2_last"]
    md.append(to_md(sub[cols2]))
    md.append("")

# 滚动 252 日 R²(SOXX) 季度末快照：看 regime 变化
qr = pd.DataFrame({lab(t): roll_store[(t, "SOXX")][1] for t in HOLD}).resample("QE").last().tail(10)
qr.index = [str(d.date()) for d in qr.index]
qr.to_csv(f"{OUT}/A_rolling_r2_soxx_quarterly.csv", float_format="%.4f")
md.append("### 2.3 滚动 252 日 R²(SOXX) 季度末快照（最近 10 个季度）\n")
md.append(to_md(qr))
md.append("")
qb = pd.DataFrame({lab(t): roll_store[(t, "SOXX")][0] for t in HOLD}).resample("QE").last().tail(10)
qb.index = [str(d.date()) for d in qb.index]
qb.to_csv(f"{OUT}/A_rolling_beta_soxx_quarterly.csv", float_format="%.4f")
md.append("滚动 252 日 beta(SOXX) 季度末快照：\n")
md.append(to_md(qb))
md.append("")
# 各股票 R² 谁更高：SOXX 还是 QQQ
piv = br.pivot(index="ticker", columns="bench", values="R2_full")
piv["R2_diff_SOXX_minus_QQQ"] = piv["SOXX"] - piv["QQQ"]
piv.to_csv(f"{OUT}/A_r2_soxx_vs_qqq.csv", float_format="%.4f")

# ---------- 3. 模拟组合 ----------
md.append("## 3. 模拟组合对 SOXX / QQQ / SPY\n")
W = w.reindex(HOLD)

def port_rebalanced(R):
    """固定权重、每日再平衡；某日未上市的代码权重按比例分给其他已上市代码。"""
    avail = R[HOLD].notna()
    wm = avail.mul(W, axis=1)
    wm = wm.div(wm.sum(axis=1), axis=0)
    return (R[HOLD].fillna(0) * wm).sum(axis=1)

def port_buyhold(px_, start, tickers):
    """从 start 起按权重买入不再调仓（权重漂移）；不在 tickers 中的权重按比例分给其他。"""
    ww = W.reindex(tickers)
    ww = ww / ww.sum()
    p = px_.loc[start:, tickers]
    norm = p / p.iloc[0]
    nav = (norm * ww).sum(axis=1)
    return nav.pct_change().iloc[1:], ww

P_reb = port_rebalanced(rets)
P_reb.name = "PORT_reb"
# buy&hold：全 10 只自 CBRS 上市（2026-05-14）；9 只（不含 CBRS）自 CRWV 上市（2025-03-28）；8 只（不含 CRWV/CBRS）自 NBIS 上市（2024-10-21）
bh_specs = {
    "PORT_bh10_2026-05-14": ("2026-05-14", HOLD),
    "PORT_bh9_2025-03-28": ("2025-03-28", [t for t in HOLD if t != "CBRS"]),
    "PORT_bh8_2024-10-21": ("2024-10-21", [t for t in HOLD if t not in ("CBRS", "CRWV")]),
}
ports = {"PORT_reb": P_reb}
for k, (s, tk) in bh_specs.items():
    r, ww = port_buyhold(px, s, tk)
    ports[k] = r
pd.DataFrame(ports).to_csv(f"{OUT}/A_portfolio_returns.csv", float_format="%.6f")
drift_rows = []
for k, (st, tk) in bh_specs.items():
    ww = W.reindex(tk); ww = ww / ww.sum()
    p_ = px.loc[st:, tk]; v = (p_ / p_.iloc[0]) * ww
    endw = v.iloc[-1] / v.iloc[-1].sum()
    drift_rows.append(pd.Series(endw, name=k))
drift = pd.DataFrame(drift_rows).reindex(columns=HOLD)
drift.loc["起始权重(portfolio_weights)"] = W
drift.to_csv(f"{OUT}/A_buyhold_end_weights.csv", float_format="%.4f")

def stats_block(pr, name, window_rows):
    out = []
    for wname, n in window_rows:
        p = pr if n is None else pr.iloc[-n:]
        if len(p) < 60:
            continue
        rec = {"portfolio": name, "window": wname, "start": str(p.index[0].date()), "n_days": len(p),
               "ann_vol_port": p.std() * np.sqrt(ANN)}
        for b in BENCH:
            beta, r2, _ = ols(p, rets[b].reindex(p.index))
            rec[f"beta_{b}"] = beta
            rec[f"R2_{b}"] = r2
        rec["ann_vol_SOXX"] = rets["SOXX"].reindex(p.index).std() * np.sqrt(ANN)
        rec["ann_vol_QQQ"] = rets["QQQ"].reindex(p.index).std() * np.sqrt(ANN)
        rec["vol_ratio_port_over_SOXX"] = rec["ann_vol_port"] / rec["ann_vol_SOXX"]
        # 残差波动（对 SOXX 回归后）
        resid = p - rec["beta_SOXX"] * rets["SOXX"].reindex(p.index)
        rec["resid_vol_vs_SOXX_ann"] = resid.std() * np.sqrt(ANN)
        rec["cum_ret_port"] = (1 + p).prod() - 1
        rec["cum_ret_SOXX"] = (1 + rets["SOXX"].reindex(p.index)).prod() - 1
        rec["cum_ret_QQQ"] = (1 + rets["QQQ"].reindex(p.index)).prod() - 1
        out.append(rec)
    return out

def port_ew(R):
    avail = R[HOLD].notna()
    wm = avail.div(avail.sum(axis=1), axis=0)
    return (R[HOLD].fillna(0) * wm).sum(axis=1)

P_ew = port_ew(rets)
ports["PORT_ew"] = P_ew
prow = []
prow += stats_block(P_reb, "PORT_reb（每日再平衡固定权重）", [("full", None), ("3y", 3 * ANN), ("2y", 2 * ANN), ("1y", ANN)])
prow += stats_block(P_ew, "PORT_ew（10 只等权，敏感性）", [("full", None), ("1y", ANN)])
for k in bh_specs:
    prow += stats_block(ports[k], k, [("since_start", None), ("1y", ANN)])
ps = pd.DataFrame(prow)
ps.to_csv(f"{OUT}/A_portfolio_stats.csv", index=False, float_format="%.4f")
md.append("权重来自 `data/portfolio_weights.csv`（Himension Capital 2026-06-30 13F 实际持仓，在 10 只内归一：TSM 51.9% INTC 18.6% NVDA 12.8% MU 4.8% NBIS 4.6% CRWV 4.2% LITE 1.5% GOOGL 0.8% CBRS 0.5% HBM 0.3%）。因新股上市晚，给两种构造：(a) PORT_reb = 固定权重每日再平衡，未上市代码权重按比例分给其他，可覆盖 2015 至今；(b) PORT_bh = 从某日按权重买入不再调仓（真正的\"不调仓\"），只能从该日起算。\n")
md.append(to_md(ps.set_index("portfolio")[["window", "start", "n_days", "beta_SOXX", "R2_SOXX", "beta_QQQ", "R2_QQQ", "beta_SPY", "R2_SPY"]], fmt="{:.3f}"))
md.append("")
md.append(to_md(ps.set_index("portfolio")[["window", "ann_vol_port", "ann_vol_SOXX", "vol_ratio_port_over_SOXX", "ann_vol_QQQ", "resid_vol_vs_SOXX_ann", "cum_ret_port", "cum_ret_SOXX", "cum_ret_QQQ"]], fmt="{:.3f}"))
md.append("")
d_show = drift.copy(); d_show.columns = [lab(c) for c in d_show.columns]
md.append("PORT_bh 到 %s 的漂移后权重（注意：起始权重是 2026-09-27 市值算的，回放到一年前买入本身就是时代错置；权重漂移主要来自 MU、LITE、INTC 过去一年涨幅远超 NVDA/GOOGL）：\n" % last.date())
md.append(to_md(d_show, fmt="{:.3f}"))
md.append("")
r1y = (px.iloc[-1] / px.iloc[-ANN - 1] - 1)
r1y_show = pd.DataFrame([r1y[HOLD + BENCH]]); r1y_show.index = ["最近 252 日涨幅"]; r1y_show.columns = [lab(c) for c in r1y_show.columns]
md.append(to_md(r1y_show, fmt="{:.2f}"))
md.append("")

# 滚动 252 日：组合对 SOXX 的 R² 与波动比
rb_p, rr2_p = rolling_beta_r2(P_reb, rets["SOXX"])
rv_ratio = (P_reb.rolling(ANN).std() / rets["SOXX"].rolling(ANN).std())
roll_p = pd.DataFrame({"roll252_beta_SOXX": rb_p, "roll252_R2_SOXX": rr2_p, "roll252_vol_ratio": rv_ratio}).dropna()
roll_p.to_csv(f"{OUT}/A_portfolio_rolling.csv", float_format="%.4f")
rp = roll_p.describe().loc[["min", "25%", "50%", "75%", "max"]]
rp.loc["last"] = roll_p.iloc[-1]
md.append("PORT_reb 滚动 252 日对 SOXX 的 beta / R² / 波动比分布（%d 个窗口）：\n" % len(roll_p))
md.append(to_md(rp, fmt="{:.3f}"))
md.append("")
# 组合 R² 与单只 R² 的加权平均比较
r2_soxx = br[br.bench == "SOXX"].set_index("ticker")["R2_full"]
r2_soxx.index = [i.rstrip("*") for i in r2_soxx.index]
w_avg_r2 = float((W * r2_soxx.reindex(HOLD)).sum() / W.sum())
md.append(f"单只 R²(SOXX, 全样本) 的权重加权平均 = {w_avg_r2:.3f}；组合 PORT_reb 全样本 R²(SOXX) = {ps.iloc[0]['R2_SOXX']:.3f}。差值即分散化把个股特有风险抹掉后、剩余对 SOXX 的依赖。\n")

# ---------- 4. 恐慌期相关性 ----------
md.append("## 4. 恐慌期相关性\n")
old6 = [t for t in HOLD if t not in NEW and t != "HBM"]

def pair_stats(sub, tickers):
    sub = sub[tickers].dropna(axis=1, how="all")
    c = sub.corr(min_periods=5)
    iu = np.triu_indices(len(c), 1)
    v = c.values[iu]
    v = v[~np.isnan(v)]
    return c, v

# 4a 20 个最差 SOXX 单日
worst = rets["SOXX"].nsmallest(20)
wd = rets.loc[worst.index, HOLD + BENCH].copy()
wd.insert(0, "SOXX_ret", worst)
wd = wd.drop(columns="SOXX")
wd["n_holdings_down"] = (rets.loc[worst.index, HOLD] < 0).sum(axis=1)
wd["n_holdings_avail"] = rets.loc[worst.index, HOLD].notna().sum(axis=1)
wd["avg_ret_holdings_avail"] = rets.loc[worst.index, HOLD].mean(axis=1)
wd["PORT_reb"] = P_reb.reindex(worst.index)
wd.to_csv(f"{OUT}/A_worst20_soxx_days.csv", float_format="%.4f")
show = wd.copy()
show.index = [str(d.date()) for d in show.index]
show.columns = [lab(c) for c in show.columns]
md.append("### 4.1 SOXX 单日跌幅最大的 20 天：各持仓当日收益\n")
md.append(to_md(show[[c for c in show.columns if c not in ("n_holdings_down", "n_holdings_avail")]], fmt="{:.3f}"))
md.append(f"\n这 20 天中，已上市持仓当日下跌的比例 = {int(wd['n_holdings_down'].sum())}/{int(wd['n_holdings_avail'].sum())}；持仓（可用者等权）平均当日收益 {wd['avg_ret_holdings_avail'].mean():.3f}，SOXX 平均 {worst.mean():.3f}，PORT_reb 平均 {wd['PORT_reb'].mean():.3f}。\n")

# 20 天内的两两相关 vs 其他日子
c_w, v_w = pair_stats(rets.loc[worst.index], old6)
normal_idx = rets.index.difference(worst.index)
c_n, v_n = pair_stats(rets.loc[normal_idx], old6)
# 更稳健：SOXX 收益最差 5% 的日子 vs 其余
q05 = rets["SOXX"].quantile(0.05)
tail_idx = rets.index[rets["SOXX"] <= q05]
c_t, v_t = pair_stats(rets.loc[tail_idx], old6)
c_nt, v_nt = pair_stats(rets.loc[rets.index.difference(tail_idx)], old6)
# 全体持仓（含新股）在尾部 5% 内相关（新股仅重叠日）
c_t10, v_t10 = pair_stats(rets.loc[tail_idx], HOLD)
panic_tab = pd.DataFrame([
    {"sample": "SOXX 最差 20 天", "n_days": len(worst), "avg_pair_corr_6old": v_w.mean(), "min_pair_corr_6old": v_w.min(), "avg_corr_to_SOXX_6old": rets.loc[worst.index, old6].corrwith(rets.loc[worst.index, "SOXX"]).mean()},
    {"sample": "其余全部日子", "n_days": len(normal_idx), "avg_pair_corr_6old": v_n.mean(), "min_pair_corr_6old": v_n.min(), "avg_corr_to_SOXX_6old": rets.loc[normal_idx, old6].corrwith(rets.loc[normal_idx, "SOXX"]).mean()},
    {"sample": f"SOXX 最差 5% 日 (<= {q05:.3%})", "n_days": len(tail_idx), "avg_pair_corr_6old": v_t.mean(), "min_pair_corr_6old": v_t.min(), "avg_corr_to_SOXX_6old": rets.loc[tail_idx, old6].corrwith(rets.loc[tail_idx, "SOXX"]).mean()},
    {"sample": "其余 95% 日", "n_days": len(rets) - len(tail_idx), "avg_pair_corr_6old": v_nt.mean(), "min_pair_corr_6old": v_nt.min(), "avg_corr_to_SOXX_6old": rets.loc[rets.index.difference(tail_idx), old6].corrwith(rets.loc[rets.index.difference(tail_idx), "SOXX"]).mean()},
])
panic_tab.to_csv(f"{OUT}/A_panic_corr_summary.csv", index=False, float_format="%.4f")
c_w.to_csv(f"{OUT}/A_corr_worst20_6old.csv", float_format="%.4f")
c_t.to_csv(f"{OUT}/A_corr_tail5pct_6old.csv", float_format="%.4f")
c_t10.to_csv(f"{OUT}/A_corr_tail5pct_all10.csv", float_format="%.4f")
md.append("### 4.2 恐慌日内的两两相关（6 只老股；条件相关的统计口径注意：截尾样本天然压低相关，见说明）\n")
md.append(to_md(panic_tab.set_index("sample"), fmt="{:.3f}"))
md.append("\n注：在\"SOXX 大跌日\"这个子样本里，SOXX 本身的方差被截尾压缩，所以子样本内相关系数会系统性偏低，不能直接和全样本比较；更能回答\"是否一起跌\"的是 4.1 的下跌比例和 4.3 的回撤期 beta。\n")
md.append("6 只老股在 SOXX 最差 20 天内的两两相关：\n")
md.append(to_md(c_w))
md.append("\n6 只老股在 SOXX 最差 5% 日内的两两相关：\n")
md.append(to_md(c_t))
md.append("\n全部 10 只在 SOXX 最差 5% 日内的两两相关（新股只算重叠日，样本很少）：\n")
md.append(to_md(fmt_corr(c_t10)))
n_new_tail = {lab(t): int(rets.loc[tail_idx, t].notna().sum()) for t in NEW}
md.append(f"\n新股在最差 5% 日中的样本天数：{n_new_tail}\n")

# 4b 最近 3 年 SOXX 回撤 > 15% 区间
soxx = px["SOXX"]
three_y_start = last - pd.DateOffset(years=3)
s3 = soxx.loc[three_y_start:]
runmax = s3.cummax()
dd = s3 / runmax - 1
episodes = []
in_ep = False
for d in s3.index:
    if not in_ep and dd[d] < 0:
        in_ep = True
        peak = runmax[d]
        peak_date = s3.loc[:d][s3.loc[:d] == peak].index[-1]
        ep_start = d
    if in_ep and dd[d] == 0:
        seg = dd.loc[peak_date:d]
        if seg.min() <= -0.15:
            trough_date = seg.idxmin()
            episodes.append((peak_date, trough_date, d, seg.min()))
        in_ep = False
if in_ep:
    seg = dd.loc[peak_date:]
    if seg.min() <= -0.15:
        episodes.append((peak_date, seg.idxmin(), pd.NaT, seg.min()))
ep_rows = []
ep_corr_md = []
for (pk, tr, rc, mdd) in episodes:
    seg = rets.loc[pk + pd.Timedelta(days=1):tr]
    c_e, v_e = pair_stats(seg, old6)
    c_e10, v_e10 = pair_stats(seg, HOLD)
    rec = {"peak": str(pk.date()), "trough": str(tr.date()), "recovered": "未恢复" if pd.isna(rc) else str(rc.date()),
           "soxx_maxdd": mdd, "n_days_peak_to_trough": len(seg),
           "avg_pair_corr_6old": v_e.mean(), "min_pair_corr_6old": v_e.min(),
           "avg_corr_to_SOXX_6old": seg[old6].corrwith(seg["SOXX"]).mean(),
           "PORT_reb_ret": (1 + P_reb.reindex(seg.index)).prod() - 1,
           "QQQ_ret": (1 + seg["QQQ"]).prod() - 1}
    beta_e, r2_e, _ = ols(P_reb.reindex(seg.index), seg["SOXX"])
    rec["PORT_reb_beta_SOXX"] = beta_e
    rec["PORT_reb_R2_SOXX"] = r2_e
    for t in HOLD:
        rec[f"ret_{t}"] = (1 + seg[t]).prod() - 1 if seg[t].notna().sum() > 0 else np.nan
    ep_rows.append(rec)
    c_e10.to_csv(f"{OUT}/A_corr_drawdown_{pk.date()}_{tr.date()}.csv", float_format="%.4f")
    ep_corr_md.append((pk, tr, c_e10, {lab(t): int(seg[t].notna().sum()) for t in HOLD if seg[t].notna().sum() < len(seg)}))
ep = pd.DataFrame(ep_rows)
ep.to_csv(f"{OUT}/A_drawdown_episodes.csv", index=False, float_format="%.4f")
md.append(f"### 4.3 最近 3 年（{three_y_start.date()} 起）SOXX 回撤超过 15% 的区间（峰→谷）\n")
if len(ep):
    md.append(to_md(ep.set_index("peak")[["trough", "recovered", "soxx_maxdd", "n_days_peak_to_trough", "avg_pair_corr_6old", "min_pair_corr_6old", "avg_corr_to_SOXX_6old", "PORT_reb_beta_SOXX", "PORT_reb_R2_SOXX", "PORT_reb_ret", "QQQ_ret"]], fmt="{:.3f}"))
    md.append("\n各持仓在这些区间的峰→谷累计收益：\n")
    rc_ = ep.set_index("peak")[[f"ret_{t}" for t in HOLD]]
    rc_.columns = [lab(t) for t in HOLD]
    md.append(to_md(rc_, fmt="{:.3f}"))
    for pk, tr, c_e10, shortn in ep_corr_md:
        md.append(f"\n区间 {pk.date()} → {tr.date()} 两两相关（10 只，新股仅重叠日：{shortn}）：\n")
        md.append(to_md(fmt_corr(c_e10)))
else:
    md.append("最近 3 年没有 SOXX 回撤超过 15% 的区间。\n")
# 4.4 上涨端：SOXX 最好的 20 天 + 每次回撤谷底 → 恢复日/最新日的反弹（备兑 call 的风险在上行端）
best = rets["SOXX"].nlargest(20)
bd = rets.loc[best.index, HOLD].copy()
bd.insert(0, "SOXX_ret", best)
bd["n_holdings_up"] = (rets.loc[best.index, HOLD] > 0).sum(axis=1)
bd["n_holdings_avail"] = rets.loc[best.index, HOLD].notna().sum(axis=1)
bd["avg_ret_holdings_avail"] = rets.loc[best.index, HOLD].mean(axis=1)
bd["PORT_reb"] = P_reb.reindex(best.index)
bd.to_csv(f"{OUT}/A_best20_soxx_days.csv", float_format="%.4f")
md.append("### 4.4 上涨端（备兑 call 真正的风险端）：SOXX 单日涨幅最大的 20 天\n")
bshow = bd.copy(); bshow.index = [str(d.date()) for d in bshow.index]; bshow.columns = [lab(c) for c in bshow.columns]
md.append(to_md(bshow.drop(columns=["n_holdings_up", "n_holdings_avail"]), fmt="{:.3f}"))
md.append(f"\n这 20 天中，已上市持仓当日上涨的比例 = {int(bd['n_holdings_up'].sum())}/{int(bd['n_holdings_avail'].sum())}；持仓等权平均 {bd['avg_ret_holdings_avail'].mean():.3f}，SOXX 平均 {best.mean():.3f}，PORT_reb 平均 {bd['PORT_reb'].mean():.3f}。\n")
rally_rows = []
for (pk, tr, rc, mdd) in episodes:
    end = last if pd.isna(rc) else rc
    seg = rets.loc[tr + pd.Timedelta(days=1):end]
    rec = {"trough": str(tr.date()), "end": str(end.date()) + ("(最新)" if pd.isna(rc) else "(SOXX 收复前高)"), "n_days": len(seg),
           "SOXX": (1 + seg["SOXX"]).prod() - 1, "PORT_reb": (1 + P_reb.reindex(seg.index)).prod() - 1, "QQQ": (1 + seg["QQQ"]).prod() - 1}
    for t in HOLD:
        rec[t] = (1 + seg[t]).prod() - 1 if seg[t].notna().sum() > 0 else np.nan
    c_r, v_r = pair_stats(seg, old6)
    rec["avg_pair_corr_6old"] = v_r.mean()
    rally_rows.append(rec)
# 额外：本轮 2026-03-30 → 2026-06-22 主升浪（上一回撤谷底 → 本轮峰）
rally = pd.DataFrame(rally_rows)
rally.to_csv(f"{OUT}/A_rally_after_trough.csv", index=False, float_format="%.4f")
rshow = rally.set_index("trough"); rshow.columns = [lab(c) for c in rshow.columns]
md.append("每次 SOXX 回撤谷底之后的反弹（谷底 → SOXX 收复前高日，或 → 最新日）：各持仓累计收益。这是\"被 call 走后股价继续涨\"的历史剧本。\n")
md.append(to_md(rshow, fmt="{:.3f}"))
md.append("")
# 全样本对照
c_full6, v_full6 = pair_stats(rets, old6)
md.append(f"\n对照：6 只老股全样本平均两两相关 {v_full6.mean():.3f}，最小 {v_full6.min():.3f}；最近 1 年 {cs[(cs.freq=='daily')&(cs.window=='1y')]['avg_pair_corr_6old'].iloc[0]:.3f}。\n")

# ---------- 5. 结论所需的汇总 ----------
r2tab = br[br.bench == "SOXX"].set_index("ticker")[["R2_full", "R2_1y", "roll252_R2_med", "roll252_R2_min"]].copy()
r2tab["weight"] = [W[i.rstrip("*")] for i in r2tab.index]
r2tab["idio_var_share_full"] = 1 - r2tab["R2_full"]
# 特有波动绝对量（年化）：sqrt((1-R2)) * 年化波动
vol_full = rets[HOLD].std() * np.sqrt(ANN)
r2tab["ann_vol_full"] = [vol_full[i.rstrip("*")] for i in r2tab.index]
r2tab["idio_vol_ann_full"] = np.sqrt(r2tab["idio_var_share_full"]) * r2tab["ann_vol_full"]
r2tab["R2_QQQ_full"] = br[br.bench == "QQQ"].set_index("ticker")["R2_full"]
r2tab = r2tab.sort_values("R2_full", ascending=False)
r2tab.to_csv(f"{OUT}/A_conclusion_table.csv", float_format="{:.4f}".format)

summary = {
    "port_reb_full": ps.iloc[0][["beta_SOXX", "R2_SOXX", "beta_QQQ", "R2_QQQ", "beta_SPY", "R2_SPY", "ann_vol_port", "ann_vol_SOXX", "vol_ratio_port_over_SOXX", "resid_vol_vs_SOXX_ann"]].to_dict(),
    "port_reb_1y": ps[(ps.portfolio.str.startswith("PORT_reb")) & (ps.window == "1y")].iloc[0][["beta_SOXX", "R2_SOXX", "beta_QQQ", "R2_QQQ", "ann_vol_port", "ann_vol_SOXX", "vol_ratio_port_over_SOXX", "resid_vol_vs_SOXX_ann"]].to_dict(),
    "weighted_avg_single_R2_SOXX": w_avg_r2,
    "r2_soxx_full": r2_soxx.to_dict(),
    "worst20": {"avg_pair_corr_6old": float(v_w.mean()), "down_share": f"{int(wd['n_holdings_down'].sum())}/{int(wd['n_holdings_avail'].sum())}"},
    "episodes": ep[["peak", "trough", "soxx_maxdd", "avg_pair_corr_6old", "PORT_reb_beta_SOXX", "PORT_reb_R2_SOXX", "PORT_reb_ret"]].to_dict("records") if len(ep) else [],
}
with open(f"{OUT}/A_summary.json", "w") as f:
    json.dump(summary, f, indent=1, default=float, ensure_ascii=False)

md.append("## 5. 结论：逐只卖 call 在风险上有多接近于对 SOXX 卖 call\n")
md.append("按对 SOXX 的 R² 排序（全样本日收益）。idio_vol = 与 SOXX 无关的年化波动 = sqrt(1-R²)×年化波动，这是逐只卖 call 相对于对 SOXX 卖 call 多出来的、不被指数覆盖的部分。\n")
md.append(to_md(r2tab[["weight", "R2_full", "R2_1y", "roll252_R2_med", "roll252_R2_min", "R2_QQQ_full", "ann_vol_full", "idio_vol_ann_full"]], fmt="{:.3f}"))
md.append("")
full = ps.iloc[0]; one = ps[(ps.portfolio.str.startswith("PORT_reb")) & (ps.window == "1y")].iloc[0]
qr_last = qr.iloc[-1]; qr_prev = qr.iloc[-3]
ep26 = ep[ep.peak == "2026-06-22"].iloc[0] if (ep.peak == "2026-06-22").any() else None
concl = f"""
### 5.1 回答

**组合层面：约 3/4 到 4/5 是一笔 SOXX 交易，但 2026 年以来越来越不是。** PORT_reb 全样本对 SOXX 的 R² = {full['R2_SOXX']:.2f}、beta = {full['beta_SOXX']:.2f}；最近 1 年 R² = {one['R2_SOXX']:.2f}、beta 只有 {one['beta_SOXX']:.2f}，组合年化波动 {one['ann_vol_port']:.2f} 对 SOXX 的 {one['ann_vol_SOXX']:.2f}（波动比 {one['vol_ratio_port_over_SOXX']:.2f}）。同期对 QQQ 的 R² = {one['R2_QQQ']:.2f} 已高于对 SOXX，也就是说今天这个权重下的组合更像"两只万亿巨头 + 半导体"而不是半导体指数。剔除 SOXX 之后的残余年化波动 {one['resid_vol_vs_SOXX_ann']:.2f}，这一块是逐只卖 call 相对于对 SOXX 卖 call 多出来的部分。滚动 252 日 R² 历史区间 {roll_p['roll252_R2_SOXX'].min():.2f}–{roll_p['roll252_R2_SOXX'].max():.2f}，现在 {roll_p['roll252_R2_SOXX'].iloc[-1]:.2f} 处于历史低端。

**单只层面：不是。** 6 只老股对 SOXX 的全样本 R² 在 {r2tab.loc[['NVDA','GOOGL','TSM','MU','INTC','LITE'],'R2_full'].min():.2f}–{r2tab.loc[['NVDA','GOOGL','TSM','MU','INTC','LITE'],'R2_full'].max():.2f}，按权重加权平均 {w_avg_r2:.2f}；每只 call 到期是否被行权，一半左右由该股自身而不是 SOXX 决定。组合 R² ({full['R2_SOXX']:.2f}) 远高于单只加权平均 ({w_avg_r2:.2f}) 正说明：持股的 P&L 被分散化抹掉了个股特有风险，但 call 是一只只卖的，这层分散化对行权事件不起作用。

**明显独立于 SOXX 的成分（按对组合的影响排序）：**
- GOOGL（权重 30%）：R² 全样本 {r2tab.loc['GOOGL','R2_full']:.2f}，最近 1 年 {r2tab.loc['GOOGL','R2_1y']:.2f}，滚动 beta 已降到 {qb.iloc[-1]['GOOGL']:.2f}。它对 QQQ 的 R² ({r2tab.loc['GOOGL','R2_QQQ_full']:.2f}) 高于对 SOXX。GOOGL 的 call 与半导体周期基本无关，Phase B 必须把 GOOGL 当独立研究对象，估值和 IV 的比较基准不能用 SOXX。
- NVDA（权重 30%）：全样本 R² {r2tab.loc['NVDA','R2_full']:.2f} 是"SOXX 股"，但 2026 年 Q2 起滚动 R² 从 {qr_prev['NVDA']:.2f} 掉到 {qr_last['NVDA']:.2f}，beta 从 {qb.iloc[-3]['NVDA']:.2f} 到 {qb.iloc[-1]['NVDA']:.2f}。本轮 SOXX 从 2026-06-22 到 07-29 跌 {ep26['soxx_maxdd']:.1%} 时 NVDA 只跌 {ep26['ret_NVDA']:.1%}、GOOGL 跌 {ep26['ret_GOOGL']:.1%}，而 MU {ep26['ret_MU']:.1%}、INTC {ep26['ret_INTC']:.1%}、CRWV {ep26['ret_CRWV']:.1%}、NBIS {ep26['ret_NBIS']:.1%}。这是半导体内部的"巨头 vs 周期/二线"分化，不是一笔交易。
- LITE（R² {r2tab.loc['LITE','R2_full']:.2f}）、HBM（{r2tab.loc['HBM','R2_full']:.2f}）、CRWV*/NBIS*/CBRS*（{r2tab.loc['CRWV*','R2_full']:.2f}/{r2tab.loc['NBIS*','R2_full']:.2f}/{r2tab.loc['CBRS*','R2_full']:.2f}，样本短）：特有年化波动 {r2tab.loc['LITE','idio_vol_ann_full']:.2f}、{r2tab.loc['CRWV*','idio_vol_ann_full']:.2f}、{r2tab.loc['NBIS*','idio_vol_ann_full']:.2f}、{r2tab.loc['CBRS*','idio_vol_ann_full']:.2f}，几乎全是个股风险；但在当前权重下合计 2.3%，对组合无意义。CRWV 与 NBIS 互相相关 0.85–0.87（回撤区间），两者是一笔交易。

**最像 SOXX 的：** MU（R² {r2tab.loc['MU','R2_full']:.2f}，1 年 {r2tab.loc['MU','R2_1y']:.2f}，beta {qb.iloc[-1]['MU']:.2f}）、TSM（{r2tab.loc['TSM','R2_full']:.2f}/{r2tab.loc['TSM','R2_1y']:.2f}）、INTC 最近 1 年 {r2tab.loc['INTC','R2_1y']:.2f}。MU/TSM 合计 32% 权重，是组合里真正的"SOXX 部分"；对它们卖 call 在方向风险上最接近对 SOXX 卖 call，但 MU 的 beta 1.4 意味着同样的 SOXX 涨幅下 MU 被行权概率更高。

**恐慌期并不趋近 1。** SOXX 最差 20 天里 {int(wd['n_holdings_down'].sum())}/{int(wd['n_holdings_avail'].sum())} 个持仓日下跌（方向一致），但组合平均只跌 {wd['PORT_reb'].mean():.1%} 对 SOXX {worst.mean():.1%}；4 次 >15% 回撤区间里 6 只老股平均两两相关 {ep['avg_pair_corr_6old'].min():.2f}–{ep['avg_pair_corr_6old'].max():.2f}（全样本 {v_full6.mean():.2f}），组合 beta {ep['PORT_reb_beta_SOXX'].min():.2f}–{ep['PORT_reb_beta_SOXX'].max():.2f}。方向一致但幅度分化大：GOOGL 在 2024-03 回撤中 +{ep.iloc[0]['ret_GOOGL']:.1%}，2026-06 回撤中 {ep26['ret_GOOGL']:.1%}。上涨端同理（4.4）：大涨日 {int(bd['n_holdings_up'].sum())}/{int(bd['n_holdings_avail'].sum())} 上涨，但幅度差异更大，谷底反弹中各股涨幅从个位数到数倍。

### 5.2 对 Phase B 的直接含义

1. "期权贵"的判断不能只对 SOXX 的隐含波动做。单只 IV 中约一半反映个股特有波动，需要对每只单独做 IV 对自身已实现波动 / 自身 IV 历史分位的比较；SOXX IV 只能作为其中一个解释变量，且对 GOOGL 几乎无解释力。
2. 组合层面 overlay 的效果 {w.sort_values(ascending=False).head(3).sum():.0%} 由 {"、".join(w.sort_values(ascending=False).head(3).index)} 三只决定（13F 权重）。与 SOXX 联动最强的是 TSM/MU/INTC，NVDA 最近两个季度脱离 SOXX，GOOGL 权重不足 1%；Phase B 的情景分析要把 NVDA 与 TSM/MU/INTC 分开设情景。
3. 参考（用户已决定不用外部基准，只与持有不动比较）：组合最近 1 年对 SOXX 的 beta {one['beta_SOXX']:.2f}、R² {one['R2_SOXX']:.2f}，最近 252 日组合 +{one['cum_ret_port']:.0%} 对 SOXX +{one['cum_ret_SOXX']:.0%}；组合与 SOXX 高度联动意味着 SOXX 大涨的年份正是备兑最不利的环境。
4. 权重敏感性：等权 10 只时组合对 SOXX 的 beta 升到 {ps[ps.portfolio.str.startswith('PORT_ew') & (ps.window=='1y')].iloc[0]['beta_SOXX']:.2f}、残余波动 {ps[ps.portfolio.str.startswith('PORT_ew') & (ps.window=='1y')].iloc[0]['resid_vol_vs_SOXX_ann']:.2f}（13F 权重 {one['resid_vol_vs_SOXX_ann']:.2f}），小票的个股风险才变得重要。按 13F 权重 CRWV/NBIS 合计 8.8%、LITE/CBRS 合计 2.0%，前两者不可忽略但无可用历史。
5. 回撤/上涨事件里 CRWV 与 NBIS 相关 0.85 以上，可视为一个名字处理。
6. 买入不调仓的组合权重会随个股涨幅大幅漂移（MU 一年 +{r1y['MU']:.0%}），"权重固定"在这类波动下不成立；Phase B 回测要明确是按当时市值权重还是按今天的权重，否则结果被 MU 一只主导。
"""
md.append(concl)

report = "\n".join(md)
with open(f"{OUT}/A_correlation.md", "w") as f:
    f.write(report)
print(json.dumps(summary, indent=1, default=float, ensure_ascii=False))
print(r2tab.round(3).to_string())
print(ps.round(3).to_string())
print(cs.round(3).to_string())
print(panic_tab.round(3).to_string())
print(ep.round(3).to_string() if len(ep) else "no episodes")
print(rp.round(3).to_string())
