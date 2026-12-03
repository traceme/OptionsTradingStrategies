"""
verify_iv_master.py — 独立核查 iv30_daily_master.csv（build_iv_master.py 的产物）
=====================================================================================
Original code written for this project (OptionsTradingStrategies), 2026-09-27.

不改任何数据；只读主表、长表、各源标准化文件、raw 原始文件、今日快照与报告，输出核查结果：
  research/phaseA/F_verify_report.json   机器可读（每项 check/ok/detail + 抽查明细 + 合规扫描）
  stdout                                 人读摘要；任一 FAIL 时退出码 1

核查项（对应任务 (1)–(7)）：
  1 units      所有 IV/HV 字段为年化小数（0.01 < x ≤ 3），各源中位数在 0.1–1.2；raw 百分数源（hf、CBOE）与标准化文件比值 = 100
  2 dates      YYYY-MM-DD；无重复 (date,ticker)；无周末；无未来日期；2015 起全部在 prices_close.csv 交易日历上；
               dolthub raw 周六/假日戳→交易日的映射与标准化文件逐行一致；alphaquery 时间戳全为 T00:00:00Z
  3 priority   build_iv_master.SOURCES 与本文件记录的文档优先级一致；主表每行 source_used = 该 (date,ticker) 上优先级最高的
               有值来源；iv60/25Δ/hv30 同理；source_rank/category 一致；真实源 level_adj_factor==1；iv30_adj==iv30×factor
  4 spot       固定 5 个 + 随机 5 个 (ticker,date)：直接从 raw 文件重取/重算（dolthub raw CSV、CBOE 指数 CSV、hf CSV、
               alphaquery JSON、GitHub 期权链 parquet 重算、dolthub 链 CSV 重算），与主表比对；proxy 为模型值不可独立重算
  5 latest     各源最新值（2026-09-25）vs data/options/iv_summary_2026-09-27.csv 的 atm_iv_30d：非 proxy 源 |差| < 5 pt
  6 coverage   由主表重算覆盖矩阵，与 F_coverage_matrix.csv、F_master_summary.json、报告 §0/§2 表格逐格比对
  7 compliance 扫描 src/data_providers/*.py：硬编码 cookie / cf_clearance / 伪装浏览器 UA / Referer 伪造 / 明文密钥；
               各 *_provider.py 文件头是否含来源 URL、条款、抓取日期；AlphaQuery ToS 门控是否存在

用法：python3 -W ignore src/data_providers/verify_iv_master.py [--seed 20260927]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from data_providers import build_iv_master as B  # noqa: E402
from data_providers.iv_analytics import summarize_ticker  # noqa: E402

ROOT = B.ROOT
IV_DIR, OUT_DIR, PRICES, SNAPSHOT = B.IV_DIR, B.OUT_DIR, B.PRICES, B.SNAPSHOT
RAW = IV_DIR / "raw"
REPORT_MD = OUT_DIR / "F_iv_history_sources.md"
AS_OF_TRADING = "2026-09-25"
TODAY = "2026-09-27"
FIELDS = B.FIELDS

# 文档（F_iv_history_sources.md §1 表）规定的优先级：name -> (category, rank)
DOCUMENTED_PRIORITY = [
    ("dolthub", "direct_db", 1), ("alphaquery", "chart_api", 2),
    ("wayback_cboe", "chain_computed", 3), ("github_sks", "chain_computed", 3), ("dolthub_chain", "chain_computed", 3),
    ("cboe_snapshot", "chain_computed", 3),  # OPT-04 (2026-09-28): 当日 Cboe 链快照，--snapshot-file/--snapshot-date
    ("wayback_yahoo", "chain_anchor", 4), ("cboe_indices", "index_proxy", 5),
    ("hf_gauss314", "atm_nonconst_tenor", 6), ("proxy", "proxy_model", 7),
]
CBOE_IDX = {"GOOGL": "VXGOG", "QQQ": "VXN", "SMH": "VXSMH", "SOXX": "VXSMH"}
ABBREV = {"dolt": "dolthub", "hf": "hf_gauss314", "VXGOG": "cboe_indices", "VXN": "cboe_indices", "VXSMH": "cboe_indices",
          "sks": "github_sks", "proxy": "proxy", "alphaquery": "alphaquery"}

RESULTS: list[dict] = []


def add(check: str, ok: bool, detail: str, level: str = "FAIL"):
    RESULTS.append(dict(check=check, ok=bool(ok), result=detail, severity=("PASS" if ok else level)))
    print(f"[{'PASS' if ok else level}] {check}: {detail}")


def load():
    m = pd.read_csv(IV_DIR / "iv30_daily_master.csv", dtype={"date": str})
    a = pd.read_csv(IV_DIR / "iv30_daily_all_sources.csv", dtype={"date": str})
    cal = pd.read_csv(PRICES, usecols=["date"])["date"].tolist()
    return m, a, cal


# ----------------------------------------------------------------------------- 1 units
def check_units(m, a):
    bad = {}
    for f in FIELDS:
        for name, df in (("master", m), ("all_sources", a)):
            v = df[f].dropna()
            n = int(((v <= B.IV_MIN) | (v > B.IV_MAX)).sum())
            if n:
                bad[f"{name}.{f}"] = n
    add("1.units.range(0.01,3]", not bad, f"out-of-range values: {bad or 'none'}; master iv30 min/max = "
        f"{m.iv30.min():.4f}/{m.iv30.max():.4f}")
    med = a[a.iv30.notna()].groupby("src")["iv30"].median()
    ok = bool(((med > 0.1) & (med < 1.2)).all())
    add("1.units.per_source_median", ok, "median iv30 by source: " + ", ".join(f"{k}={v:.3f}" for k, v in med.items()))
    # raw 百分数源 → 小数
    hf_raw = pd.read_csv(RAW / "hf_gauss314/data_IV_USA_project_tickers.csv", usecols=["symbol", "date", "ATM_IV"])
    hf_std = pd.read_csv(IV_DIR / "hf_gauss314_iv_daily.csv")
    j = hf_raw.merge(hf_std, left_on=["symbol", "date"], right_on=["ticker", "date"])
    r_hf = (j["ATM_IV"] / j["iv30"]).describe()
    vx = pd.read_csv(RAW / "cboe_indices/VXN_History.csv")
    vx["date"] = pd.to_datetime(vx["DATE"], format="%m/%d/%Y").dt.strftime("%Y-%m-%d")
    cb = pd.read_csv(IV_DIR / "cboe_indices_iv_daily.csv")
    j2 = vx.merge(cb[cb.ticker == "QQQ"], on="date")
    r_cb = (j2["CLOSE"] / j2["iv30"]).describe()
    ok = abs(r_hf["min"] - 100) < 1e-6 and abs(r_hf["max"] - 100) < 1e-6 and abs(r_cb["min"] - 100) < 1e-6 and abs(r_cb["max"] - 100) < 1e-6
    add("1.units.raw_percent_to_decimal", ok, f"hf raw/std ratio min..max {r_hf['min']:.6f}..{r_hf['max']:.6f} (n={int(r_hf['count'])}); "
        f"VXN raw/std {r_cb['min']:.6f}..{r_cb['max']:.6f} (n={int(r_cb['count'])})")


# ----------------------------------------------------------------------------- 2 dates
def check_dates(m, a, cal):
    calset = set(cal)
    fmt_ok = bool(m.date.str.match(r"^\d{4}-\d{2}-\d{2}$").all() and a.date.str.match(r"^\d{4}-\d{2}-\d{2}$").all())
    dups = int(m.duplicated(["date", "ticker"]).sum())
    dups_a = int(a.duplicated(["date", "ticker", "src"]).sum())
    dt = pd.to_datetime(m.date)
    weekend = int((dt.dt.dayofweek >= 5).sum())
    future = int((m.date > TODAY).sum())
    after_asof = int((m.date > AS_OF_TRADING).sum())
    off = m[(m.date >= min(cal)) & ~m.date.isin(calset)]
    off_a = a[(a.date >= min(cal)) & ~a.date.isin(calset)]
    add("2.dates.format_dups_weekend_future", fmt_ok and dups == 0 and dups_a == 0 and weekend == 0 and future == 0 and after_asof == 0,
        f"format_ok={fmt_ok} dup(master)={dups} dup(long)={dups_a} weekend={weekend} >today={future} >{AS_OF_TRADING}={after_asof}; "
        f"range {m.date.min()}..{m.date.max()}")
    add("2.dates.on_trading_calendar", len(off) == 0 and len(off_a) == 0,
        f"rows off prices_close.csv calendar (>= {min(cal)}): master {len(off)}, long {len(off_a)}; "
        f"pre-calendar rows (cboe_indices only, kept as-is): {int((m.date < min(cal)).sum())}")
    # dolthub raw stamp -> trading date mapping, recomputed independently
    raw = pd.read_csv(RAW / "dolthub/volatility_history_12tickers.csv")
    calv = np.array(sorted(pd.to_datetime(cal).values))
    pos = np.searchsorted(calv, pd.to_datetime(raw.date).values, side="right") - 1
    raw["tdate"] = pd.to_datetime(calv[pos]).strftime("%Y-%m-%d")
    shift = (pd.to_datetime(raw.date) - pd.to_datetime(raw.tdate)).dt.days.value_counts().sort_index().to_dict()
    grp = raw.groupby(["tdate", "act_symbol"])
    differing = int((grp["iv_current"].nunique() > 1).sum())
    first = raw.sort_values("date").groupby(["tdate", "act_symbol"]).first().reset_index()
    std = pd.read_csv(IV_DIR / "dolthub_iv_daily.csv")
    j = first.merge(std, left_on=["tdate", "act_symbol"], right_on=["date", "ticker"], how="outer", indicator=True)
    unmatched = int((j["_merge"] != "both").sum())
    both = j[j["_merge"] == "both"]
    maxd = float(np.nanmax((both.iv30 - both.iv_current).abs())) if len(both) else np.nan
    maxh = float(np.nanmax((both.hv30 - both.hv_current).abs())) if len(both) else np.nan
    add("2.dates.dolthub_stamp_mapping", unmatched == 0 and differing == 0 and maxd < 1e-9 and maxh < 1e-9,
        f"raw rows {len(raw)} -> {len(first)} trading days (stamp-shift days: {shift}); collapsed groups with differing iv_current={differing}; "
        f"unmatched vs dolthub_iv_daily.csv={unmatched}; max|iv30-iv_current|={maxd:.1e}, max|hv30-hv_current|={maxh:.1e}")
    # alphaquery timestamps
    bad_ts = 0; n_ts = 0
    for f in (RAW / "alphaquery").glob("*_30-Day_iv-mean.json"):
        for p in json.loads(f.read_text()):
            n_ts += 1
            if not p["x"].endswith("T00:00:00Z") or p["x"][:10] not in calset:
                bad_ts += 1
    add("2.dates.alphaquery_timestamps", bad_ts == 0, f"{n_ts} points, {bad_ts} not midnight-UTC/on-calendar")
    # github parquet dates vs standardized (spot: 2020 file)
    gh = pd.read_parquet(RAW / "github_historic_options_dataset/options_2020.parquet", columns=["date"])
    gdates = set(gh.date.unique())
    gstd = set(pd.read_csv(IV_DIR / "github_historic_options_dataset_iv_daily.csv").date)
    add("2.dates.github_2020_dates_match", gdates <= gstd and gdates <= calset,
        f"2020 parquet {len(gdates)} quote dates, all in standardized file: {gdates <= gstd}, all on calendar: {gdates <= calset}")


# ----------------------------------------------------------------------------- 3 priority
def check_priority(m, a):
    code = [(s[0], s[2], s[3]) for s in B.SOURCES]
    add("3.priority.SOURCES_matches_documentation", code == DOCUMENTED_PRIORITY,
        "code order: " + " > ".join(f"{n}({r})" for n, _, r in code))
    prio = {s[0]: i for i, s in enumerate(B.SOURCES)}
    a = a.copy(); a["priority"] = a["src"].map(prio)
    mism = {}
    for f in FIELDS:
        best = a.loc[a[f].notna()].sort_values(["date", "ticker", "priority"]).drop_duplicates(["date", "ticker"])
        col = "source_used" if f == "iv30" else f"{f}_source"
        j = m[["date", "ticker", col]].merge(best[["date", "ticker", "src"]], on=["date", "ticker"], how="left")
        mism[f] = int((j[col].fillna("∅") != j["src"].fillna("∅")).sum())
    add("3.priority.first_nonnull_by_field", not any(mism.values()), f"rows where chosen source != highest-priority non-null source: {mism}")
    rank = {s[0]: s[3] for s in B.SOURCES}; cat = {s[0]: s[2] for s in B.SOURCES}
    r_ok = int((m.source_used.map(rank) != m.source_rank).sum()); c_ok = int((m.source_used.map(cat) != m.source_category).sum())
    add("3.priority.rank_category_columns", r_ok == 0 and c_ok == 0, f"rank mismatches={r_ok}, category mismatches={c_ok}")
    real = m[m.source_category.isin(B.REAL_CATEGORIES)]
    f1 = int((real.level_adj_factor != 1.0).sum())
    adj = float((m.iv30 * m.level_adj_factor - m.iv30_adj).abs().max())
    fac = pd.read_csv(OUT_DIR / "F_level_adj_factors.csv")
    small = fac[(fac.level_adj_factor != 1.0) & (fac.n_overlap < 20)]
    add("3.priority.level_adjust", f1 == 0 and adj < 1e-12 and small.empty,
        f"real-source rows with factor!=1: {f1}; max|iv30*f - iv30_adj|={adj:.1e}; factors with <20-day overlap: {len(small)}; "
        "QQQ refs: " + ", ".join(f"{r.src}->{r.ref_source}(n={r.n_overlap},f={r.level_adj_factor})" for r in fac[fac.ticker == 'QQQ'].itertuples() if r.level_adj_factor != 1.0))
    wy = m[m.source_used == "wayback_yahoo"]
    add("3.priority.wayback_yahoo_not_counted_as_real", bool((~wy.source_category.isin(B.REAL_CATEGORIES)).all()),
        f"{len(wy)} wayback_yahoo rows in master, category={sorted(wy.source_category.unique())}")


# ----------------------------------------------------------------------------- 4 spot checks
def _recompute(ticker: str, date: str, src: str) -> dict:
    """从 raw 重取/重算一个 (ticker,date) 的 iv30（及可得的 hv30/25Δ）。"""
    out = dict(iv30=np.nan, note="")
    if src == "dolthub":
        raw = pd.read_csv(RAW / "dolthub/volatility_history_12tickers.csv")
        cal = np.array(sorted(pd.to_datetime(pd.read_csv(PRICES, usecols=["date"])["date"]).values))
        pos = np.searchsorted(cal, pd.to_datetime(raw.date).values, side="right") - 1
        raw["tdate"] = pd.to_datetime(cal[pos]).strftime("%Y-%m-%d")
        r = raw[(raw.act_symbol == ticker) & (raw.tdate == date)].sort_values("date")
        if len(r):
            out.update(iv30=float(r.iloc[0].iv_current), hv30=float(r.iloc[0].hv_current),
                       note=f"raw stamp {r.iloc[0].date} -> {date}; iv_current")
            # independent hv30: 30-trading-day log-return std (annualised) from prices_close.csv through `date`
            px = pd.read_csv(PRICES, parse_dates=["date"]).set_index("date")[ticker].dropna()
            sub = px[px.index <= pd.Timestamp(date)].tail(31)
            if len(sub) == 31:
                out["hv30_recomputed_from_prices"] = float(np.log(sub).diff().dropna().std(ddof=1) * np.sqrt(252))
    elif src == "cboe_indices":
        idx = CBOE_IDX[ticker]
        vx = pd.read_csv(RAW / f"cboe_indices/{idx}_History.csv")
        vx["date"] = pd.to_datetime(vx["DATE"], format="%m/%d/%Y").dt.strftime("%Y-%m-%d")
        r = vx[vx.date == date]
        if len(r):
            out.update(iv30=float(r.iloc[0].CLOSE) / 100.0, note=f"{idx}_History.csv CLOSE={r.iloc[0].CLOSE}")
    elif src == "hf_gauss314":
        hf = pd.read_csv(RAW / "hf_gauss314/data_IV_USA_project_tickers.csv", usecols=["symbol", "date", "ATM_IV"])
        r = hf[(hf.symbol == ticker) & (hf.date == date)]
        if len(r):
            out.update(iv30=float(r.iloc[0].ATM_IV) / 100.0, note=f"ATM_IV={r.iloc[0].ATM_IV} (percent)")
    elif src == "alphaquery":
        f = RAW / f"alphaquery/{ticker}_30-Day_iv-mean.json"
        vals = {p["x"][:10]: p["value"] for p in json.loads(f.read_text())}
        if date in vals:
            out.update(iv30=float(vals[date]), note="raw JSON value")
        f60 = RAW / f"alphaquery/{ticker}_60-Day_iv-mean.json"
        if f60.exists():
            v60 = {p["x"][:10]: p["value"] for p in json.loads(f60.read_text())}
            if date in v60:
                out["iv60"] = float(v60[date])
    elif src == "github_sks":
        year = date[:4]
        df = pd.read_parquet(RAW / f"github_historic_options_dataset/options_{year}.parquet",
                             columns=["symbol", "expiration", "strike", "type", "last", "bid", "ask", "date", "implied_volatility", "delta"])
        g = df[df.date == date].rename(columns={"expiration": "expiry", "type": "option_type"}).copy()
        g["option_type"] = g.option_type.str[0].str.upper()
        px = pd.read_parquet(RAW / "github_historic_options_dataset/underlying_prices.parquet")
        px["date"] = pd.to_datetime(px["date"]).dt.strftime("%Y-%m-%d")
        close = px.set_index("date")["close"]
        spot = float(close.loc[date])
        g = g.assign(ticker="QQQ", underlying_price=spot, quote_time=date, source="verify", gamma=np.nan, vega=np.nan, theta=np.nan,
                     volume=np.nan, open_interest=np.nan)
        g = g[g.implied_volatility > 0.03]
        s = summarize_ticker("QQQ", g)
        hist = close.loc[:date].tail(31).astype(float)
        hv = float(np.log(hist).diff().dropna().std() * np.sqrt(252)) if len(hist) == 31 else np.nan
        out.update(iv30=s["atm_iv_30d"], iv60=s["atm_iv_60d"], iv_call_25d=s["call_25delta_iv"], iv_put_25d=s["put_25delta_iv"],
                   hv30=hv, note=f"recomputed from {len(g)} contracts, spot={spot}, ref_expiry={s['ref_expiry']} ({s['ref_dte']}d), "
                   f"extrapolated30={s['atm_iv_30d_extrapolated']}")
    elif src == "dolthub_chain":
        from data_providers import dolthub_provider as D
        d = RAW / "dolthub/option_chain" / ticker
        files = [f for f in d.glob("*.csv") if D.to_trading_date(f.stem) == date]
        if files:
            f = sorted(files)[-1]
            c = pd.read_csv(f)
            chain = pd.DataFrame(columns=D.OPTION_CHAIN_COLUMNS)
            for col in c.columns:
                chain[col] = c[col]
            chain["quote_time"] = date; chain["source"] = "verify"; chain["last"] = np.nan
            spot = D._spot_from_parity(chain)
            chain["underlying_price"] = spot
            s = summarize_ticker(ticker, chain)
            out.update(iv30=s["atm_iv_30d"] if s["atm_iv_30d_extrapolated"] is False else np.nan,
                       iv_call_25d=s["call_25delta_iv"], iv_put_25d=s["put_25delta_iv"],
                       note=f"raw chain {f.name} ({len(chain)} contracts), parity spot={spot:.2f}, ref_expiry={s['ref_expiry']}")
    else:
        out["note"] = "proxy is a model output (iv_proxy.py); not independently recomputable from raw"
    return out


def check_spot(m, seed: int):
    fixed = [("NVDA", "2019-02-08"), ("GOOGL", "2015-06-10"), ("QQQ", "2020-03-16"), ("TSM", "2022-05-10"), ("MU", "2026-09-25")]  # NBIS 2026-08-10 removed: alphaquery excluded from master, row is now proxy (not recomputable)
    recomputable = ["dolthub", "cboe_indices", "hf_gauss314", "alphaquery", "github_sks", "dolthub_chain"]
    pool = m[m.source_used.isin(recomputable)]
    # 随机 5 个：每个可重算来源至少覆盖一次
    rng = np.random.default_rng(seed)
    rand = []
    for s in ["dolthub_chain", "github_sks", "dolthub", "cboe_indices", "hf_gauss314"]:
        g = pool[pool.source_used == s]
        r = g.iloc[int(rng.integers(len(g)))]
        rand.append((r.ticker, r.date))
    details = []; n_ok = 0; n_tested = 0
    for t, d in fixed + rand:
        row = m[(m.ticker == t) & (m.date == d)]
        if row.empty:
            details.append(dict(ticker=t, date=d, ok=False, note="not in master")); continue
        row = row.iloc[0]
        rc = _recompute(t, d, row.source_used)
        diff = abs(rc["iv30"] - row.iv30) if rc["iv30"] == rc["iv30"] else np.nan
        ok = bool(diff == diff and diff < 1e-6)
        extra = {}
        for f in ["iv60", "iv_call_25d", "iv_put_25d", "hv30"]:
            if f in rc and rc[f] == rc[f] and row[f] == row[f]:
                extra[f] = round(abs(rc[f] - row[f]), 6)
        if "hv30_recomputed_from_prices" in rc and row.hv30 == row.hv30:
            extra["hv30_vs_prices_close_recompute"] = round(abs(rc["hv30_recomputed_from_prices"] - row.hv30), 4)
        n_tested += 1; n_ok += ok
        details.append(dict(ticker=t, date=d, source=row.source_used, master_iv30=round(float(row.iv30), 6),
                            recomputed_iv30=round(float(rc["iv30"]), 6) if rc["iv30"] == rc["iv30"] else None,
                            abs_diff=round(float(diff), 8) if diff == diff else None, other_field_abs_diffs=extra, ok=ok, note=rc["note"]))
    add("4.spot_checks", n_ok == n_tested, f"{n_ok}/{n_tested} (ticker,date) recomputed from raw match master iv30 within 1e-6; "
        + "; ".join(f"{x['ticker']} {x['date']} {x.get('source')} Δ={x.get('abs_diff')}" for x in details))
    return details


# ----------------------------------------------------------------------------- 5 latest vs snapshot
def check_latest(a):
    snap = pd.read_csv(SNAPSHOT).set_index("ticker")["atm_iv_30d"]
    last = a[a.iv30.notna()].sort_values("date").groupby(["ticker", "src"]).tail(1)
    cur = last[last.date == AS_OF_TRADING].copy()
    cur["snap"] = cur.ticker.map(snap)
    cur["diff_pts"] = (cur.iv30 - cur.snap) * 100
    nonproxy = cur[cur.src != "proxy"]
    worst_np = nonproxy.loc[nonproxy.diff_pts.abs().idxmax()]
    over = cur[cur.diff_pts.abs() >= 5]
    add("5.latest_vs_snapshot.nonproxy_within_5pt", bool((nonproxy.diff_pts.abs() < 5).all()),
        f"{len(nonproxy)} (ticker,src) current on {AS_OF_TRADING}; worst non-proxy {worst_np.ticker}/{worst_np.src} {worst_np.diff_pts:+.2f} pt; "
        f"sources ≥5 pt: {[(r.ticker, r.src, round(r.diff_pts, 2)) for r in over.itertuples()] or 'none'}")
    f = pd.read_csv(OUT_DIR / "F_latest_vs_snapshot.csv")
    j = cur.merge(f, on=["ticker", "src"])
    add("5.latest_vs_snapshot.file_matches", bool((j.diff_pts_x.round(2) == j.diff_pts_y).all()),
        f"F_latest_vs_snapshot.csv agrees on {len(j)} rows")
    return cur[["ticker", "src", "date", "iv30", "snap", "diff_pts"]].round(4).to_dict("records")


# ----------------------------------------------------------------------------- 6 coverage
def _parse_md_tables(md: str):
    """报告 §0 表（ticker | 2018起交易日 | 真实(占比) | 非proxy(占比) | ...）与 §2 覆盖矩阵（ticker | '251 proxy' ...）。"""
    t0, t2 = {}, {}
    sec = None
    for line in md.splitlines():
        if line.startswith("## 0."): sec = 0
        elif line.startswith("## 2."): sec = 2
        elif line.startswith("## "): sec = None
        if not line.startswith("|") or sec is None: continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0] not in B.TICKERS: continue
        if sec == 0:
            t0[cells[0]] = dict(n_days=int(cells[1].split("（")[0].split()[0]),
                                n_real=int(cells[2].split()[0]), n_nonproxy=int(cells[3].split()[0]))
        else:
            t2[cells[0]] = {}
            for y, c in zip(range(2018, 2027), cells[1:]):
                if c == "—": continue
                n, ab = c.split()
                t2[cells[0]][y] = (int(n), ABBREV[ab])
    return t0, t2


def check_coverage(m):
    cov = pd.read_csv(OUT_DIR / "F_coverage_matrix.csv")
    rec = B.coverage_matrix(m)
    j = cov.merge(rec, on=["ticker", "year"], how="outer", suffixes=("_f", "_r"), indicator=True)
    cols = ["n_days", "n_days_real30", "n_days_nonproxy", "n_days_proxy_only", "primary_source"]
    mism = {c: int((j[f"{c}_f"] != j[f"{c}_r"]).sum()) for c in cols}
    add("6.coverage.F_coverage_matrix_matches_master", (j["_merge"] == "both").all() and not any(mism.values()),
        f"{len(cov)} (ticker,year) cells; mismatches {mism}")
    summ = json.loads((OUT_DIR / "F_master_summary.json").read_text())
    per = {t: int(len(g)) for t, g in m.groupby("ticker")}
    ok = summ["master_rows"] == len(m) and all(summ["master_per_ticker"][t]["n_days"] == n for t, n in per.items()) \
        and summ["master_by_source"] == m.source_used.value_counts().to_dict()
    add("6.coverage.F_master_summary_matches_master", ok, f"master_rows {summ['master_rows']} vs {len(m)}; per-ticker and by-source counts {'match' if ok else 'DIFFER'}")
    if REPORT_MD.exists():
        t0, t2 = _parse_md_tables(REPORT_MD.read_text())
        m18 = m[m.date >= "2018-01-01"]
        bad0 = []
        for t, v in t0.items():
            g = m18[m18.ticker == t]
            got = dict(n_days=len(g), n_real=int(g.source_category.isin(B.REAL_CATEGORIES).sum()),
                       n_nonproxy=int((g.source_category != "proxy_model").sum()))
            if got != v: bad0.append((t, v, got))
        add("6.coverage.report_table0_matches_master", not bad0, f"{len(t0)} tickers checked (2018+); mismatches: {bad0 or 'none'}")
        bad2 = []
        for t, yrs in t2.items():
            for y, (n, src) in yrs.items():
                r = rec[(rec.ticker == t) & (rec.year == y)]
                if r.empty or int(r.iloc[0].n_days) != n or r.iloc[0].primary_source != src:
                    bad2.append((t, y, (n, src), None if r.empty else (int(r.iloc[0].n_days), r.iloc[0].primary_source)))
        add("6.coverage.report_table2_matches_master", not bad2, f"{sum(len(v) for v in t2.values())} cells checked; mismatches: {bad2 or 'none'}")


# ----------------------------------------------------------------------------- 7 compliance
IV_PROVIDERS = ["dolthub_provider.py", "alphaquery_provider.py", "cboe_indices_provider.py", "cboe_volindex_provider.py",
                "github_dataset_provider.py", "sks_options_provider.py", "hf_gauss314_provider.py", "wayback_provider.py",
                "wayback_yahoo_fetch.py", "wayback_yahoo_build.py", "wayback_cboe_build.py", "cboe_provider.py",
                "marketdata_provider.py", "eodhd_provider.py", "massive_provider.py", "databento_provider.py", "optioncharts_provider.py"]
PATTERNS = {
    "hardcoded_cookie": re.compile(r"""["']Cookie["']\s*:|cookies\s*=\s*\{|cf_clearance|__cf_bm|Set-Cookie""", re.I),
    "browser_ua_imitation": re.compile(r"Mozilla/\d"),
    "referer_spoof": re.compile(r"""["']Referer["']"""),
    "xhr_imitation": re.compile(r"X-Requested-With"),
    "hardcoded_secret": re.compile(r"""(api_?key|token|secret|password)\s*=\s*["'][A-Za-z0-9_\-]{20,}["']""", re.I),
    "antibot_tooling": re.compile(r"cloudscraper|undetected_chromedriver|2captcha|anticaptcha|capsolver|FlareSolverr|curl_cffi", re.I),
}


def _strip_docstrings_comments(src: str) -> str:
    src = re.sub(r'"""[\s\S]*?"""', "", src)
    src = re.sub(r"'''[\s\S]*?'''", "", src)
    return "\n".join(l.split("#", 1)[0] for l in src.splitlines())


def check_compliance():
    findings = []
    for f in sorted(HERE.glob("*.py")):
        if f.name in ("verify_iv_master.py",):
            continue
        code = _strip_docstrings_comments(f.read_text())
        hits = {k: len(p.findall(code)) for k, p in PATTERNS.items() if p.search(code)}
        if hits:
            findings.append(dict(file=f.name, hits=hits, in_iv_pipeline=f.name in IV_PROVIDERS))
    severe = [x for x in findings if x["in_iv_pipeline"]]
    add("7.compliance.no_cookie_ua_referer_secret_in_iv_providers", not severe,
        f"IV-pipeline files with cookie/UA-imitation/Referer/XHR/secret patterns: {severe or 'none'}; "
        f"other files: {[(x['file'], x['hits']) for x in findings if not x['in_iv_pipeline']] or 'none'}")
    # 文件头：来源 URL、条款、日期
    missing = []
    for name in IV_PROVIDERS:
        p = HERE / name
        if not p.exists():
            missing.append((name, "file missing")); continue
        head = "\n".join(p.read_text().splitlines()[:90])
        has_url = "http" in head
        has_terms = bool(re.search(r"Terms|License|Licence|terms|条款|许可|ToS|CC BY|MIT|Apache", head))
        has_date = "2026-" in head
        if not (has_url and has_terms and has_date):
            missing.append((name, dict(url=has_url, terms=has_terms, date=has_date)))
    add("7.compliance.provider_headers_source_terms_date", not missing, f"{len(IV_PROVIDERS)} files checked; incomplete headers: {missing or 'none'}")
    from data_providers import alphaquery_provider as AQ
    try:
        AQ.Provider(save_raw=False).get_iv_history("NVDA", "2000-01-01", "2100-01-01")
        gated = False
    except PermissionError:
        gated = True
    ua_ok = "Mozilla" not in AQ.HEADERS.get("User-Agent", "") and "Referer" not in AQ.HEADERS
    add("7.compliance.alphaquery_tos_gate", gated and ua_ok,
        f"Provider() without acknowledge_terms raises PermissionError: {gated}; honest UA / no Referer: {ua_ok}. "
        "NOTE: the 756 cached rows were fetched 2026-09-27 by an earlier research line despite ToS clause (d) — kept in master, "
        "flagged; `build_iv_master.py --exclude alphaquery` removes them")
    return findings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20260927)
    args = ap.parse_args()
    m, a, cal = load()
    check_units(m, a)
    check_dates(m, a, cal)
    check_priority(m, a)
    spots = check_spot(m, args.seed)
    latest = check_latest(a)
    check_coverage(m)
    findings = check_compliance()
    n_fail = sum(1 for r in RESULTS if not r["ok"])
    out = dict(as_of=TODAY, master_rows=int(len(m)), n_checks=len(RESULTS), n_fail=n_fail, checks=RESULTS,
               spot_checks=spots, latest_vs_snapshot=latest, compliance_findings=findings)
    (OUT_DIR / "F_verify_report.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print(f"\n{len(RESULTS) - n_fail}/{len(RESULTS)} checks passed -> {OUT_DIR / 'F_verify_report.json'}")
    # 状态（OPT-05）：与 F_verify_report.json 同一组结果；任一 FAIL 退出码 1
    import verify_status as VS  # src/ 已在 sys.path
    fails = [f"{r['check']}: {str(r.get('result', ''))[:300]}" for r in RESULTS if not r["ok"]]
    sys.exit(VS.finish(OUT_DIR, "verify_iv_master", len(RESULTS), fails,
                       "范围：iv30_daily_master.csv 的单位、日期、来源优先级、原始文件抽查、最新值对快照、覆盖矩阵与合规扫描；"
                       "proxy 为模型值，只核对优先级与标注，不能独立重算。",
                       outputs=[OUT_DIR / "F_verify_report.json"]))


if __name__ == "__main__":
    main()
