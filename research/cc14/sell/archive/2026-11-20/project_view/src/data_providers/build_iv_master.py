"""
build_iv_master.py — 合并各渠道历史 IV 标准化文件，生成主表 + 长表 + 交叉验证产物
==================================================================================
Original code written for this project (OptionsTradingStrategies), 2026-09-27.

输入：data/options/iv_history/<source>_iv_daily.csv（列 = iv_analytics.STANDARD_IV_COLUMNS
      = date, ticker, iv30, iv60, iv_call_25d, iv_put_25d, hv30, source, method，各源可带额外列）
输出：
  data/options/iv_history/iv30_daily_master.csv       每 (date, ticker) 一行，字段逐个按来源优先级取值；
                                                      另含 iv30_adj = iv30 × 常数水平因子（把指数代理/hf/proxy 拉到
                                                      该标的真实 ATM-30d 水平，见 level_adjust()），因子表在
                                                      research/phaseA/F_level_adj_factors.csv
  data/options/iv_history/iv30_daily_all_sources.csv  长表：同日多源时保留每个来源的值
  research/phaseA/F_coverage_matrix.csv               ticker × 年份 的可用天数与主来源
  research/phaseA/F_crossval_pairs.csv                任意两源重叠区间：n、相关、平均绝对差、中位比值
  research/phaseA/F_latest_vs_snapshot.csv            各源最新值 vs data/options/iv_summary_2026-09-27.csv
  research/phaseA/F_iv_rv_ratio.csv / F_iv_rv_outliers.csv   IV30 / RV63 比值分布与异常值
  research/phaseA/F_earnings_lift.csv / F_earnings_events.csv 财报日前后 IV 抬升检验
  research/phaseA/F_master_summary.json               上述全部数字的机器可读汇总

来源优先级（任务规定）：直接交易所/数据库真实 IV > 图表接口真实 IV > 从期权链计算 > 指数代理 > proxy 重建。
同一优先级内按 SOURCES 列表顺序。唯一偏离：hf_gauss314（非 30 天口径的全到期日 ATM IV）排在 CBOE 指数代理之后，
理由见 SOURCES 注释（实测与直接值的一致性明显差于 VXGOG/VXN）。被排除的重复文件（内容与保留文件相同或为其早期快照）：
  dolthub_iv_daily_v2.csv / dolthub_chain_iv_daily_v2.csv （与主文件逐行相同 / 早期快照）
  cboe_volindex_iv_daily.csv （与 cboe_indices_iv_daily.csv 的 GOOGL/QQQ 行数值相同，差 <1e-15）
  sks_options_iv_daily.csv （与 github_historic_options_dataset_iv_daily.csv 是同一 GitHub 数据集的两次独立处理，
                            iv30 最大差 0.004；保留带 hv30 的 github_historic_options_dataset 版本）
  marketdata_iv_daily.csv / eodhd_iv_daily.csv （仅 AAPL 演示行，非项目标的）
  atm_iv_daily.csv （项目自建快照，列结构不同，且 quote_date=2026-09-27 非交易日；用于 latest 对照而非并入）

核查修订（2026-09-27，verify_iv_master.py 发现后修复）：
  * sanitize：所有 IV/HV 字段中的供应商哨兵值（dolthub 25Δ 的 -1.0、GitHub 链的 9.99512）置 NaN，不再进入主表；
  * wayback_yahoo 的类别由 chain_computed 改为 chain_anchor：其 iv30 有 24/31 为单到期日外推的 Yahoo 模型 IV，
    只作锚点，不计入 "真实 30d IV"（REAL_CATEGORIES），但仍属非 proxy；
  * level_adjust 的参考源改为"与该源重叠天数最多的真实源"（≥20 日；并列按优先级），而不是"优先级最高的真实源"——
    否则 QQQ 的 VXN（2009→）会被只有 63 天重叠的 alphaquery 定标（0.886），而与 github_sks 有 1,996 天重叠（0.912）；
  * --exclude <src> ... 可从合并中剔除某个来源（例如 --exclude alphaquery，其抓取与该站 ToS 冲突，见 alphaquery_provider.py）。

OPT-04 修订（2026-09-28）：
  * 覆盖保护：目标文件已存在时拒绝（退出码 3，发生在读任何数据之前），加 --force 才覆盖；--out-dir 把主表、长表和
    全部 F_* 输出写到一个目录（相对路径按项目根目录解析）。v4 的主表已冻结在 research/manifests/inputs_2026-09-28.json。
  * 当日真实快照优先：--snapshot-file（iv_analytics.summarize_ticker 的汇总，只取 source=cboe 的行）作为来源
    cboe_snapshot（chain_computed，rank 3）并入，日期由 --snapshot-date 指定（快照代表的交易日）。按既有优先级，它排在
    dolthub 直接值（rank 1）之后、wayback_yahoo 锚点（4）/ 指数代理（5）/ hf（6）/ proxy（7）之前，所以只替换代理值：
    2026-09-25 的 NBIS 0.7925→0.754、TSM 0.3494→0.3191；DoltHub 五只的 iv30 不变。--no-snapshot 复现 v4 主表。
  * --forward-snapshots 另外并入每个 data/forward/<D>/cboe/iv_summary.csv（_COMPLETE.json 为 complete 的日子），
    这样 TSM 与三只新股的真实 IV 逐日累积进主表；
  * --source-file NAME=PATH 替换某个来源的文件（每日：dolthub=data/forward/<日期>/dolthub/dolthub_iv_daily.csv）；
    --prices 指定交易日历/RV 用的收盘价文件（快照日期必须在日历内，否则报错而不是静默丢弃）。

用法：
  python3 -W ignore src/data_providers/build_iv_master.py --exclude alphaquery --out-dir <目录>   # 默认含 9/25 Cboe 快照
  python3 -W ignore src/data_providers/build_iv_master.py --exclude alphaquery --no-snapshot --out-dir <目录>   # = v4 主表
  python3 -W ignore src/data_providers/build_iv_master.py --no-xval ...   # 只重建主表/长表
  每日（D = 交易日）：
  python3 -W ignore src/data_providers/build_iv_master.py --exclude alphaquery \
      --source-file dolthub=data/forward/D/dolthub/dolthub_iv_daily.csv \
      --forward-snapshots --prices data/forward/D/prices/prices_close.csv --out-dir data/forward/D/iv_master
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
IV_DIR = ROOT / "data" / "options" / "iv_history"
OUT_DIR = ROOT / "research" / "phaseA"
PRICES = ROOT / "data" / "prices_close.csv"
EARNINGS = ROOT / "data" / "earnings_dates.csv"
SNAPSHOT = ROOT / "data" / "options" / "iv_summary_2026-09-27.csv"   # 默认快照文件（v4 的 Cboe 快照）
SNAPSHOT_DATE = "2026-09-25"                                          # 它代表的交易日（周五收盘，周末抓取）
SNAPSHOT_SRC = "cboe_snapshot"

TICKERS = ["NVDA", "GOOGL", "TSM", "MU", "INTC", "CRWV", "NBIS", "LITE", "CBRS", "SOXX", "SMH", "QQQ"]
FIELDS = ["iv30", "iv60", "iv_call_25d", "iv_put_25d", "hv30"]

# (name, file, category, rank).  rank 越小优先级越高；同 rank 按列表顺序。
# category 用于报告分组：direct_db / chart_api / chain_computed / atm_nonconst_tenor / index_proxy / proxy_model
SOURCES = [
    ("dolthub", "dolthub_iv_daily.csv", "direct_db", 1),
    ("alphaquery", "alphaquery_iv_daily.csv", "chart_api", 2),
    ("wayback_cboe", "wayback_cboe_iv_daily.csv", "chain_computed", 3),
    ("github_sks", "github_historic_options_dataset_iv_daily.csv", "chain_computed", 3),
    ("dolthub_chain", "dolthub_chain_iv_daily.csv", "chain_computed", 3),
    # OPT-04：当日 Cboe 链快照（--snapshot-file/--snapshot-date），真实链计算的 ATM 30/60d 与 25Δ；排在同档既有来源之后
    (SNAPSHOT_SRC, None, "chain_computed", 3),
    ("wayback_yahoo", "wayback_yahoo_iv_daily.csv", "chain_anchor", 4),   # Yahoo 模型 IV 锚点，多为单到期日外推
    # 下面两档的先后是对任务规定层级的一处有据偏离：hf_gauss314 的 ATM_IV 是"全到期日汇总"，不是 30 天口径，
    # 与 dolthub 直接值的相关只有 0.86–0.92、逐日变化相关 0.4–0.58、财报前后 pre/post 仅 1.04（真实 1.2–1.3）；
    # 而 CBOE VIX 式指数（VXGOG/VXN）与直接值相关 0.984/0.986、变化相关 0.91/0.95、财报抬升完整保留。
    # 因此有指数的标的（GOOGL/QQQ/SMH/SOXX）优先用指数代理，其余标的 hf_gauss314 仍是 proxy 之上唯一的真实期权数据。
    ("cboe_indices", "cboe_indices_iv_daily.csv", "index_proxy", 5),
    ("hf_gauss314", "hf_gauss314_iv_daily.csv", "atm_nonconst_tenor", 6),
    ("proxy", "proxy_iv_daily.csv", "proxy_model", 7),
]
REAL_CATEGORIES = {"direct_db", "chart_api", "chain_computed"}  # "真实 30 天口径 IV"（不含 wayback_yahoo 锚点）
NONPROXY_CATEGORIES = REAL_CATEGORIES | {"chain_anchor", "atm_nonconst_tenor", "index_proxy"}
# 合理 IV/HV 取值范围（年化小数）。范围外视为供应商哨兵/占位值：dolthub 链 25Δ 的 -1.0、GitHub 链的 9.99512、Yahoo 0.0149。
IV_MIN, IV_MAX = 0.01, 3.0
SANITIZED: dict[str, dict[str, int]] = {}


def snapshot_frame(path: Path, trade_date: str) -> pd.DataFrame:
    """iv_summary（snapshot_option_chains / iv_analytics.summarize_ticker）-> 标准列。只取 Cboe 行；外推的 30/60d 置空。"""
    s = pd.read_csv(path)
    keep = s["source"].astype(str).eq("cboe")
    if (~keep).any():
        print(f"[info] {SNAPSHOT_SRC}: drop non-cboe rows {s.loc[~keep, 'ticker'].tolist()}", file=sys.stderr)
    s = s[keep]
    ext = lambda c: s[c].astype(str).str.lower().eq("true")  # noqa: E731
    return pd.DataFrame({
        "date": trade_date, "ticker": s["ticker"].values,
        "iv30": s["atm_iv_30d"].where(~ext("atm_iv_30d_extrapolated")).values,
        "iv60": s["atm_iv_60d"].where(~ext("atm_iv_60d_extrapolated")).values,
        "iv_call_25d": s["call_25delta_iv"].values, "iv_put_25d": s["put_25delta_iv"].values, "hv30": np.nan,
        "source": ("cboe_delayed_quotes@" + s["quote_time"].astype(str)).values,
        "method": "chain_computed(iv_analytics.summarize_ticker on Cboe chain snapshot)",
    })


def forward_snapshots() -> list[tuple[Path, str]]:
    """data/forward/<D>/cboe/iv_summary.csv（snapshot_option_chains 的每日输出），只取 _COMPLETE.json 为 complete 的日子。"""
    out = []
    for f in sorted((ROOT / "data" / "forward").glob("*/cboe/iv_summary.csv")):
        mk = f.parent / "_COMPLETE.json"
        status = json.loads(mk.read_text()).get("status") if mk.exists() else None
        if status != "complete":
            print(f"[warn] skip {f} (_COMPLETE.json status={status})", file=sys.stderr)
            continue
        out.append((f, f.parent.parent.name))
    return out


def load_sources(exclude: tuple[str, ...] = (), overrides: dict[str, str] | None = None,
                 snapshot: list[tuple[Path, str]] | None = None) -> pd.DataFrame:
    overrides = overrides or {}
    frames = []
    for prio, (name, fname, cat, rank) in enumerate(SOURCES):
        if name in exclude:
            print(f"[info] excluded source {name}", file=sys.stderr)
            continue
        if name == SNAPSHOT_SRC:
            if not snapshot:
                continue
            df = pd.concat([snapshot_frame(f, d) for f, d in snapshot], ignore_index=True)
        else:
            p = Path(overrides.get(name, IV_DIR / fname))
            if not p.exists():
                print(f"[warn] missing {p}", file=sys.stderr)
                continue
            if name in overrides:
                print(f"[info] source {name} <- {p}", file=sys.stderr)
            df = pd.read_csv(p)
        for c in FIELDS:
            if c not in df.columns:
                df[c] = np.nan
        df = df[df["ticker"].isin(TICKERS)].copy()
        # sanitize：范围外的值是供应商哨兵，不是波动率
        bad = {c: int(((df[c] <= IV_MIN) | (df[c] > IV_MAX)).sum()) for c in FIELDS}
        if any(bad.values()):
            SANITIZED[name] = {k: v for k, v in bad.items() if v}
            print(f"[info] {name}: sentinel values -> NaN {SANITIZED[name]}", file=sys.stderr)
            for c in FIELDS:
                df.loc[(df[c] <= IV_MIN) | (df[c] > IV_MAX), c] = np.nan
        df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
        df["src"] = name
        df["category"] = cat
        df["rank"] = rank
        df["priority"] = prio
        df["source_detail"] = df["source"].astype(str)
        df["method"] = df["method"].astype(str)
        keep = ["date", "ticker", "src", "category", "rank", "priority", "source_detail", "method"] + FIELDS
        df = df[keep]
        # 去掉全空行（例如 wayback_yahoo 只有 atm_iv_ref 的行）
        df = df[df[FIELDS].notna().any(axis=1)]
        # 同源同 (date,ticker) 只应有一行
        dup = df.duplicated(["date", "ticker"]).sum()
        if dup:
            print(f"[warn] {name}: {dup} duplicate (date,ticker) rows -> keep first", file=sys.stderr)
            df = df.drop_duplicates(["date", "ticker"], keep="first")
        frames.append(df)
    allsrc = pd.concat(frames, ignore_index=True)
    # 交易日历对齐：prices_close.csv 自 2015-01-02 起；该日期之后不在日历上的行丢弃
    # （实测只有 cboe_indices 的 2021-04-02 耶稣受难日、2021-12-24 两行——CBOE 指数在股市休市日也发布）。
    # 2015 之前（只有 cboe_indices 的 GOOGL 2011-14 / QQQ 2009-14）无日历可对，原样保留。
    cal = set(pd.read_csv(PRICES, usecols=["date"])["date"])
    cal_start = min(cal)
    for f, d in snapshot or []:
        if d not in cal:
            sys.exit(f"[error] snapshot date {d} ({f}) is not a trading day in {PRICES}; "
                     f"pass --prices with a calendar that covers it")
    off = (allsrc["date"] >= cal_start) & ~allsrc["date"].isin(cal)
    if off.any():
        print(f"[info] drop {int(off.sum())} rows not on trading calendar: "
              f"{allsrc.loc[off, ['src', 'date']].drop_duplicates().values.tolist()}", file=sys.stderr)
        allsrc = allsrc[~off]
    allsrc = allsrc.sort_values(["ticker", "date", "priority"]).reset_index(drop=True)
    return allsrc


def build_master(allsrc: pd.DataFrame) -> pd.DataFrame:
    """字段逐个按优先级取第一个非空值。source_used/method 记录 iv30 的来源；其它字段各有 *_source 列。"""
    keyed = allsrc.set_index(["date", "ticker"])
    out = {}
    for f in FIELDS:
        sub = allsrc.loc[allsrc[f].notna(), ["date", "ticker", "priority", f, "src", "method", "category", "rank"]]
        sub = sub.sort_values(["date", "ticker", "priority"]).drop_duplicates(["date", "ticker"], keep="first")
        sub = sub.set_index(["date", "ticker"])
        out[f] = sub
    # 主表行 = 有 iv30 的 (date,ticker)
    base = out["iv30"].rename(columns={"src": "source_used", "category": "source_category", "rank": "source_rank"})
    base = base.drop(columns=["priority"])
    for f in ["iv60", "iv_call_25d", "iv_put_25d", "hv30"]:
        s = out[f][[f, "src"]].rename(columns={"src": f"{f}_source"})
        base = base.join(s, how="left")
    # n_sources_available = 该 (date,ticker) 有非空 iv30 的来源数
    n_src = allsrc.loc[allsrc["iv30"].notna()].groupby(["date", "ticker"])["src"].nunique().rename("n_sources_available")
    n_real = (allsrc.loc[allsrc["iv30"].notna() & allsrc["category"].isin(REAL_CATEGORIES)]
              .groupby(["date", "ticker"])["src"].nunique().rename("n_real_sources"))
    base = base.join(n_src, how="left").join(n_real, how="left")
    base["n_real_sources"] = base["n_real_sources"].fillna(0).astype(int)
    base = base.reset_index()
    cols = ["date", "ticker", "iv30", "iv60", "iv_call_25d", "iv_put_25d", "hv30",
            "source_used", "method", "n_sources_available",
            "source_category", "source_rank", "n_real_sources",
            "iv60_source", "iv_call_25d_source", "iv_put_25d_source", "hv30_source"]
    base = base[cols].sort_values(["ticker", "date"]).reset_index(drop=True)
    return base


def level_adjust(master: pd.DataFrame, allsrc: pd.DataFrame, min_overlap: int = 20):
    """给每个 (ticker, source) 一个常数水平因子 = median(参考真实源 iv30 / 该源 iv30)（重叠 ≥ min_overlap 日），
    参考源 = 与该源重叠天数最多的真实 30 天口径来源（并列按优先级 dolthub > alphaquery > github_sks ...）。
    2026-09-27 核查前用的是"优先级最高的真实源"，使 QQQ 的 VXN/hf/proxy 被 63 天的 alphaquery 定标（VXN 0.886，
    hf 无重叠因子=1），而 github_sks 与 VXN 重叠 1,996 天（0.912）；改后只影响 QQQ。
    iv30_adj = iv30 × 因子，把 VIX 式指数（VXGOG/VXN ≈ ATM×1.07/1.10）、hf 全到期日 ATM、proxy 拉到同一 ATM-30d 水平，
    以减小主表在来源切换日的台阶。因子是常数，无法消除比值本身的时变（VXGOG/dolthub p05–p95 0.86–0.99）。
    真实来源因子恒为 1；无足够重叠时为 1 并在 level_adj_ref 标 'none'。"""
    piv = allsrc.loc[allsrc["iv30"].notna()].pivot_table(index=["ticker", "date"], columns="src", values="iv30")
    real_order = [s[0] for s in SOURCES if s[2] in REAL_CATEGORIES]
    factors = {}
    rows = []
    for t, g in piv.groupby(level="ticker"):
        srcs = [c for c in g.columns if g[c].notna().any()]
        reals = [r for r in real_order if r in srcs]
        for s_ in srcs:
            cat = next(x[2] for x in SOURCES if x[0] == s_)
            if cat in REAL_CATEGORIES or not reals:
                factors[(t, s_)] = (1.0, reals[0] if reals else "none", 0)
                continue
            # 参考源 = 重叠最多的真实源（并列按 real_order 顺序）
            overlaps = [(int(g[[r, s_]].dropna().shape[0]), -i, r) for i, r in enumerate(reals)]
            n_ov, _, ref = max(overlaps)
            if n_ov < min_overlap:
                factors[(t, s_)] = (1.0, "none", n_ov)
                continue
            d = g[[ref, s_]].dropna()
            f = float((d[ref] / d[s_]).median())
            factors[(t, s_)] = (round(f, 4), ref, len(d))
        for (tt, ss), (f, r, n) in factors.items():
            if tt == t:
                rows.append(dict(ticker=tt, src=ss, level_adj_factor=f, ref_source=r, n_overlap=n))
    master = master.copy()
    master["level_adj_factor"] = [factors.get((t, s), (1.0, "none", 0))[0] for t, s in zip(master["ticker"], master["source_used"])]
    master["level_adj_ref"] = [factors.get((t, s), (1.0, "none", 0))[1] for t, s in zip(master["ticker"], master["source_used"])]
    master["iv30_adj"] = master["iv30"] * master["level_adj_factor"]
    return master, pd.DataFrame(rows)


def coverage_matrix(master: pd.DataFrame) -> pd.DataFrame:
    m = master.copy()
    m["year"] = m["date"].str[:4].astype(int)
    rows = []
    for (t, y), g in m.groupby(["ticker", "year"]):
        vc = g["source_used"].value_counts()
        real = g[g["source_category"].isin(REAL_CATEGORIES)]
        nonproxy = g[g["source_category"] != "proxy_model"]
        rows.append(dict(
            ticker=t, year=y, n_days=len(g),
            n_days_real30=len(real), n_days_nonproxy=len(nonproxy),
            n_days_proxy_only=int((g["source_category"] == "proxy_model").sum()),
            primary_source=vc.index[0], primary_share=round(vc.iloc[0] / len(g), 3),
            sources=";".join(f"{k}:{v}" for k, v in vc.items()),
            n_iv60=int(g["iv60"].notna().sum()), n_25d=int(g["iv_call_25d"].notna().sum()),
            n_hv30=int(g["hv30"].notna().sum()),
        ))
    cov = pd.DataFrame(rows)
    order = {t: i for i, t in enumerate(TICKERS)}
    cov["_o"] = cov["ticker"].map(order)
    return cov.sort_values(["_o", "year"]).drop(columns="_o").reset_index(drop=True)


def crossval_pairs(allsrc: pd.DataFrame, min_n: int = 10) -> pd.DataFrame:
    """对每个 ticker，任意两源在重叠日期上的 iv30：n、相关、平均绝对差(vol pt)、中位比值(a/b)。"""
    rows = []
    piv = allsrc.loc[allsrc["iv30"].notna()].pivot_table(index=["ticker", "date"], columns="src", values="iv30")
    names = [s[0] for s in SOURCES if s[0] in piv.columns]
    for t, g in piv.groupby(level="ticker"):
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if a not in g or b not in g:
                    continue
                d = g[[a, b]].dropna()
                if len(d) < min_n:
                    continue
                diff = d[a] - d[b]
                ratio = d[a] / d[b]
                corr = d[a].corr(d[b]) if len(d) > 2 else np.nan
                # 变化相关（同一日期序列上的一阶差分），衡量动态一致性
                dd = d.diff().dropna()
                dcorr = dd[a].corr(dd[b]) if len(dd) > 5 else np.nan
                rows.append(dict(ticker=t, src_a=a, src_b=b, n=len(d),
                                 date_from=d.index.get_level_values("date").min(),
                                 date_to=d.index.get_level_values("date").max(),
                                 corr=round(corr, 4), corr_diff=round(dcorr, 4),
                                 mean_diff_pts=round(diff.mean() * 100, 2),
                                 mean_abs_diff_pts=round(diff.abs().mean() * 100, 2),
                                 median_ratio=round(ratio.median(), 4),
                                 p05_ratio=round(ratio.quantile(0.05), 4),
                                 p95_ratio=round(ratio.quantile(0.95), 4)))
    return pd.DataFrame(rows)


def latest_vs_snapshot(allsrc: pd.DataFrame) -> pd.DataFrame:
    snap = pd.read_csv(SNAPSHOT).set_index("ticker")
    rows = []
    for (t, s), g in allsrc.loc[allsrc["iv30"].notna() & (allsrc["src"] != SNAPSHOT_SRC)].groupby(["ticker", "src"]):
        last = g.sort_values("date").iloc[-1]
        ref = snap.loc[t, "atm_iv_30d"] if t in snap.index else np.nan
        rows.append(dict(ticker=t, src=s, last_date=last["date"], iv30_last=round(last["iv30"], 4),
                         snapshot_atm_iv_30d=round(ref, 4), diff_pts=round((last["iv30"] - ref) * 100, 2),
                         ratio=round(last["iv30"] / ref, 3), stale_days=(pd.Timestamp(SNAPSHOT_DATE) - pd.Timestamp(last["date"])).days))
    df = pd.DataFrame(rows)
    order = {t: i for i, t in enumerate(TICKERS)}
    df["_o"] = df["ticker"].map(order)
    return df.sort_values(["_o", "stale_days", "src"]).drop(columns="_o").reset_index(drop=True)


def realized_vol(window: int = 63) -> pd.DataFrame:
    px = pd.read_csv(PRICES, parse_dates=["date"]).set_index("date").sort_index()
    lr = np.log(px / px.shift(1))
    rv = lr.rolling(window).std() * np.sqrt(252)
    rv = rv.stack().rename(f"rv{window}").reset_index()
    rv.columns = ["date", "ticker", f"rv{window}"]
    rv["date"] = rv["date"].dt.strftime("%Y-%m-%d")
    return rv


def iv_rv_ratio(allsrc: pd.DataFrame):
    rv = realized_vol(63)
    d = allsrc.loc[allsrc["iv30"].notna()].merge(rv, on=["date", "ticker"], how="left")
    d = d[d["rv63"].notna() & (d["rv63"] > 0)].copy()
    d["iv_rv"] = d["iv30"] / d["rv63"]
    rows = []
    for (t, s), g in d.groupby(["ticker", "src"]):
        q = g["iv_rv"].quantile([0.05, 0.25, 0.5, 0.75, 0.95])
        rows.append(dict(ticker=t, src=s, category=g["category"].iloc[0], n=len(g),
                         p05=round(q[0.05], 3), p25=round(q[0.25], 3), median=round(q[0.5], 3),
                         p75=round(q[0.75], 3), p95=round(q[0.95], 3),
                         n_gt3=int((g["iv_rv"] > 3).sum()), n_lt03=int((g["iv_rv"] < 0.3).sum()),
                         share_outlier=round(((g["iv_rv"] > 3) | (g["iv_rv"] < 0.3)).mean(), 4)))
    stats = pd.DataFrame(rows)
    order = {t: i for i, t in enumerate(TICKERS)}
    stats["_o"] = stats["ticker"].map(order)
    stats = stats.sort_values(["_o", "src"]).drop(columns="_o").reset_index(drop=True)
    out = d[(d["iv_rv"] > 3) | (d["iv_rv"] < 0.3)][["date", "ticker", "src", "category", "method", "iv30", "rv63", "iv_rv"]]
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)
    return stats, out


def earnings_lift(allsrc: pd.DataFrame):
    """财报日前后 IV30 抬升：pre = 公布前最后一个观测（E-7..E-1；BMO 则 E-7..E-1 亦可），
    post = 反应日之后第一个观测（AMC: >E；BMO: >=E），base = E-45..E-25 中位数。
    期望：pre > post（财报方差挤出），pre > base（进入 30 日窗后抬升）。"""
    e = pd.read_csv(EARNINGS)
    e = e[(e["confirmed"].astype(str).str.lower() == "true") & (e["date"] <= "2026-09-25")]
    e["date"] = pd.to_datetime(e["date"])
    ev_rows = []
    d = allsrc.loc[allsrc["iv30"].notna(), ["date", "ticker", "src", "category", "iv30"]].copy()
    d["dt"] = pd.to_datetime(d["date"])
    for (t, s), g in d.groupby(["ticker", "src"]):
        g = g.sort_values("dt")
        ev = e[e["ticker"] == t]
        for _, r in ev.iterrows():
            E, timing = r["date"], str(r["timing"]).upper()
            pre = g[(g["dt"] >= E - pd.Timedelta(days=7)) & (g["dt"] <= E - pd.Timedelta(days=1))]
            if timing == "BMO":
                post = g[(g["dt"] >= E) & (g["dt"] <= E + pd.Timedelta(days=7))]
            else:
                post = g[(g["dt"] > E) & (g["dt"] <= E + pd.Timedelta(days=7))]
            base = g[(g["dt"] >= E - pd.Timedelta(days=45)) & (g["dt"] <= E - pd.Timedelta(days=25))]
            if pre.empty or post.empty:
                continue
            pre_v, post_v = pre.iloc[-1]["iv30"], post.iloc[0]["iv30"]
            base_v = base["iv30"].median() if len(base) else np.nan
            ev_rows.append(dict(ticker=t, src=s, category=pre.iloc[-1]["category"], earnings_date=E.strftime("%Y-%m-%d"),
                                timing=timing, pre_date=pre.iloc[-1]["date"], post_date=post.iloc[0]["date"],
                                iv30_pre=round(pre_v, 4), iv30_post=round(post_v, 4), iv30_base=round(base_v, 4) if base_v == base_v else np.nan,
                                pre_over_post=round(pre_v / post_v, 3), pre_over_base=round(pre_v / base_v, 3) if base_v == base_v else np.nan,
                                crush_pts=round((pre_v - post_v) * 100, 2)))
    events = pd.DataFrame(ev_rows)
    rows = []
    if not events.empty:
        for (t, s), g in events.groupby(["ticker", "src"]):
            rows.append(dict(ticker=t, src=s, category=g["category"].iloc[0], n_events=len(g),
                             share_pre_gt_post=round((g["pre_over_post"] > 1).mean(), 3),
                             median_pre_over_post=round(g["pre_over_post"].median(), 3),
                             median_crush_pts=round(g["crush_pts"].median(), 2),
                             median_pre_over_base=round(g["pre_over_base"].median(), 3),
                             share_pre_gt_base=round((g["pre_over_base"] > 1).mean(), 3),
                             n_with_base=int(g["pre_over_base"].notna().sum())))
    lift = pd.DataFrame(rows)
    if not lift.empty:
        order = {t: i for i, t in enumerate(TICKERS)}
        lift["_o"] = lift["ticker"].map(order)
        lift = lift.sort_values(["_o", "src"]).drop(columns="_o").reset_index(drop=True)
    return lift, events


def main():
    global PRICES, SNAPSHOT, SNAPSHOT_DATE, OUT_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-xval", action="store_true", help="只重建主表/长表，不做交叉验证")
    ap.add_argument("--exclude", nargs="*", default=[], metavar="SRC",
                    help="剔除来源（SOURCES 中的名字，如 alphaquery）")
    ap.add_argument("--snapshot-file", default=str(SNAPSHOT), help="当日链快照汇总 iv_summary（默认 v4 的 2026-09-27 Cboe 快照）")
    ap.add_argument("--snapshot-date", default=SNAPSHOT_DATE, help="快照代表的交易日（默认 2026-09-25）")
    ap.add_argument("--no-snapshot", action="store_true", help="不并入快照（复现 v4 主表）")
    ap.add_argument("--forward-snapshots", action="store_true",
                    help="另外并入每个 data/forward/<D>/cboe/iv_summary.csv（_COMPLETE.json 为 complete 的日子），日期 = D")
    ap.add_argument("--source-file", action="append", default=[], metavar="NAME=PATH", help="替换某来源的输入文件，可重复")
    ap.add_argument("--prices", default=None, help="交易日历与 RV 用的收盘价文件（默认 data/prices_close.csv）")
    ap.add_argument("--out-dir", default=None, help="全部输出写到这个目录（默认主表写 data/options/iv_history/、F_* 写 research/phaseA/，均已冻结）")
    ap.add_argument("--force", action="store_true", help="目标已存在时仍覆盖")
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT / "src"))
    from io_guard import guard_outputs, resolve
    if args.prices:
        PRICES = resolve(args.prices)
    SNAPSHOT, SNAPSHOT_DATE = resolve(args.snapshot_file), args.snapshot_date
    overrides = {}
    for kv in args.source_file:
        k, _, v = kv.partition("=")
        names = [s_[0] for s_ in SOURCES if s_[0] != SNAPSHOT_SRC]   # 快照用 --snapshot-file
        if k not in names or not v:
            sys.exit(f"[error] --source-file {kv!r}: expected NAME=PATH with NAME in {names}")
        overrides[k] = str(resolve(v))
    IV_OUT = resolve(args.out_dir) or IV_DIR
    OUT_DIR = resolve(args.out_dir) or OUT_DIR
    targets = [IV_OUT / "iv30_daily_all_sources.csv", IV_OUT / "iv30_daily_master.csv",
               OUT_DIR / "F_level_adj_factors.csv", OUT_DIR / "F_coverage_matrix.csv", OUT_DIR / "F_master_summary.json"]
    if not args.no_xval:
        targets += [OUT_DIR / f for f in ("F_crossval_pairs.csv", "F_latest_vs_snapshot.csv", "F_iv_rv_ratio.csv",
                                          "F_iv_rv_outliers.csv", "F_earnings_lift.csv", "F_earnings_events.csv")]
    guard_outputs(targets, args.force, __file__)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    IV_OUT.mkdir(parents=True, exist_ok=True)
    snapshot = [] if args.no_snapshot else [(SNAPSHOT, SNAPSHOT_DATE)]
    if args.forward_snapshots:  # 与 --snapshot-date 同一天的每日快照不重复并入（显式参数优先）
        snapshot += [x for x in forward_snapshots() if args.no_snapshot or x[1] != SNAPSHOT_DATE]

    allsrc = load_sources(tuple(args.exclude), overrides, snapshot)
    long_cols = ["date", "ticker", "src", "category", "rank", "priority", "source_detail", "method"] + FIELDS
    allsrc[long_cols].to_csv(IV_OUT / "iv30_daily_all_sources.csv", index=False)

    master = build_master(allsrc)
    master, factors = level_adjust(master, allsrc)
    master.to_csv(IV_OUT / "iv30_daily_master.csv", index=False)
    factors.to_csv(OUT_DIR / "F_level_adj_factors.csv", index=False)

    cov = coverage_matrix(master)
    cov.to_csv(OUT_DIR / "F_coverage_matrix.csv", index=False)

    def _rel(p) -> str:  # 项目内路径写成相对路径，汇总文件不带本机绝对路径
        try:
            return str(Path(p).resolve().relative_to(ROOT))
        except ValueError:
            return str(p)

    summary = {
        "as_of": SNAPSHOT_DATE,
        "snapshot": [{"file": _rel(f), "trade_date": d} for f, d in snapshot],
        "snapshot_rows": int((allsrc["src"] == SNAPSHOT_SRC).sum()),
        "source_file_overrides": {k: _rel(v) for k, v in overrides.items()},
        "prices": _rel(PRICES),
        "sources_used": [dict(src=s, file=_rel(overrides[s]) if s in overrides else f, category=c, rank=r,
                              n_rows=int((allsrc["src"] == s).sum()),
                              n_iv30=int(allsrc.loc[allsrc["src"] == s, "iv30"].notna().sum()),
                              tickers=sorted(allsrc.loc[allsrc["src"] == s, "ticker"].unique().tolist()))
                         for s, f, c, r in SOURCES if s not in args.exclude and (s != SNAPSHOT_SRC or snapshot)],
        "excluded_sources": list(args.exclude),
        "sanitized_sentinels": SANITIZED,
        "real_categories": sorted(REAL_CATEGORIES),
        "master_rows": int(len(master)),
        "all_sources_rows": int(len(allsrc)),
        "master_by_source": master["source_used"].value_counts().to_dict(),
        "master_by_category": master["source_category"].value_counts().to_dict(),
        "master_per_ticker": {},
    }
    for t, g in master.groupby("ticker"):
        real = g[g["source_category"].isin(REAL_CATEGORIES)]
        nonp = g[g["source_category"] != "proxy_model"]
        summary["master_per_ticker"][t] = dict(
            n_days=int(len(g)), date_from=g["date"].min(), date_to=g["date"].max(),
            n_real30=int(len(real)), real30_from=real["date"].min() if len(real) else None,
            real30_to=real["date"].max() if len(real) else None,
            n_nonproxy=int(len(nonp)), nonproxy_from=nonp["date"].min() if len(nonp) else None,
            n_proxy_only=int((g["source_category"] == "proxy_model").sum()),
            n_iv60=int(g["iv60"].notna().sum()), n_25d=int(g["iv_call_25d"].notna().sum()),
            n_hv30=int(g["hv30"].notna().sum()),
            sources=g["source_used"].value_counts().to_dict(),
        )

    if not args.no_xval:
        pairs = crossval_pairs(allsrc)
        pairs.to_csv(OUT_DIR / "F_crossval_pairs.csv", index=False)
        latest = latest_vs_snapshot(allsrc)
        latest.to_csv(OUT_DIR / "F_latest_vs_snapshot.csv", index=False)
        rv_stats, rv_out = iv_rv_ratio(allsrc)
        rv_stats.to_csv(OUT_DIR / "F_iv_rv_ratio.csv", index=False)
        rv_out.to_csv(OUT_DIR / "F_iv_rv_outliers.csv", index=False)
        lift, events = earnings_lift(allsrc)
        lift.to_csv(OUT_DIR / "F_earnings_lift.csv", index=False)
        events.to_csv(OUT_DIR / "F_earnings_events.csv", index=False)
        summary["crossval_pairs_n"] = int(len(pairs))
        summary["iv_rv_outliers_n"] = int(len(rv_out))
        summary["earnings_events_n"] = int(len(events))

    with open(OUT_DIR / "F_master_summary.json", "w") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1, default=str)

    print(f"master rows={len(master)}  all_sources rows={len(allsrc)}")
    print("master by source:", summary["master_by_source"])
    print(cov.to_string(index=False))


if __name__ == "__main__":
    main()
