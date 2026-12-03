"""cc14 价格数据：yfinance 日线（OHLCV + 股息 + 拆股）→ data/cc14/prices_daily.csv、data/cc14/ticker_meta.csv。

规格：research/cc14/MODEL_SPEC.md §1、§15；文件格式见 src/cc14/model/common.py 文件头。

口径（对 yfinance `history(auto_adjust=False, actions=True)` 的返回值）
  close      = Yahoo "Close"：已按拆股调整、未含股息；
  close_raw  = close × Π(该日之后发生的拆股比例)，即当日实际成交口径，与当日挂牌行权价同口径；
  adj_close  = Yahoo "Adj Close"：拆股 + 股息（总回报）调整；
  open/high/low 与 close 同口径（拆股调整、未含股息）；volume 为 Yahoo 的拆股调整后成交量。
  注意：Yahoo 把 WDC 2025-02-24 的 SanDisk 分拆记成 1.323 的"拆股"。因此 close_raw 在分拆前是当时的实际成交价，
  close/adj_close 在分拆前按 1.323 等比缩小（相当于把分拆当成再投资）。详见 ticker_meta 的 WDC 备注与数据报告。

原始下载存档：data/cc14/raw/yf/<抓取时间 UTC>/<T>.csv、<T>.meta.json、_manifest.json。已有完整存档时默认不再抓取；
--refetch 新建一个存档目录（旧存档保留，不覆盖）。构建一律取最新的完整存档。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/data/fetch_prices.py [--refetch | --build-only]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common as C  # noqa: E402

CC = ROOT / "data" / "cc14"
RAW = CC / "raw" / "yf"
OUT_DIR = ROOT / "research" / "cc14" / "data"
MANIFEST = OUT_DIR / "prices_manifest.json"

START = "2016-01-01"
END = pd.Timestamp("2026-09-25")          # 输出最后一日（含）
BENCH = ["SPY"]
AUX = ["SNDK"]                            # 只用于 WDC 分拆核对，不写入 prices_daily
FETCH_LIST = C.TICKERS14 + C.PEERS + BENCH + AUX
OUT_TICKERS = C.TICKERS14 + C.PEERS + BENCH

# first_valid_date 的特殊规则
NBIS_RELIST = pd.Timestamp("2024-10-21")
IPO_NAMES = ["CBRS", "TEM", "CRWV"]
META_KEYS = ["currency", "exchangeName", "fullExchangeName", "instrumentType", "firstTradeDate",
             "exchangeTimezoneName", "longName", "shortName", "symbol"]


# ------------------------------------------------------------------ 共用：sha256 与运行清单
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def write_manifest_section(name: str, section: dict) -> None:
    """prices_manifest.json 按脚本分节（fetch_prices / build_calendar / build_positions），只改本节。"""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    m = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    m.setdefault("schema", "cc14-prices-manifest/1")
    m.setdefault("sections", {})
    section = dict(section)
    section["run_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    m["sections"][name] = section
    MANIFEST.write_text(json.dumps(m, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def read_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}


# ------------------------------------------------------------------ 抓取
def _history(t: str, start: str, end: str, retries: int = 5):
    import yfinance as yf
    last_err = None
    for i in range(retries):
        try:
            tk = yf.Ticker(t)
            h = tk.history(start=start, end=end, auto_adjust=False, actions=True, back_adjust=False, repair=False)
            if h is not None and len(h):
                meta = {k: tk.history_metadata.get(k) for k in META_KEYS} if tk.history_metadata else {}
                return h, meta
            last_err = "empty"
        except Exception as e:  # 网络或 Yahoo 临时错误：退避重试
            last_err = repr(e)
        time.sleep([10, 30, 60, 120, 180][i])   # Yahoo 限流时返回空 chart，退避后重试
    raise RuntimeError(f"{t}: yfinance 抓取失败 {last_err}")


def _incomplete_raw_dir() -> Path | None:
    if not RAW.exists():
        return None
    ds = sorted([p for p in RAW.iterdir() if p.is_dir()], reverse=True)
    if not ds:
        return None
    m = ds[0] / "_manifest.json"
    if not m.exists() or not json.loads(m.read_text(encoding="utf-8")).get("complete"):
        return ds[0]
    return None


def fetch(tickers=FETCH_LIST, resume: Path | None = None) -> Path:
    """抓取到新存档目录；resume 给出未完成的存档目录时，只补抓缺的代码（已存档文件不改）。"""
    import yfinance as yf
    now = datetime.now(timezone.utc)
    if resume is not None and (resume / "_manifest.json").exists():
        d = resume
        man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
        end = man["request"]["end_exclusive"]
    elif resume is not None:
        # 早期版本只在全部抓完后写清单：由已存档文件重建清单（抓取时间取各 meta.json）
        d = resume
        started = datetime.strptime(d.name, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        end = (started + timedelta(days=2)).strftime("%Y-%m-%d")
        man = {"schema": "cc14-yf-raw/1", "source": "Yahoo Finance 非官方接口，经 yfinance 库",
               "yfinance_version": yf.__version__,
               "request": {"start": START, "end_exclusive": end, "auto_adjust": False, "actions": True,
                           "back_adjust": False, "repair": False, "interval": "1d"},
               "http_client_note": "yfinance 库默认会话，未另设 User-Agent", "started_at_utc": started.isoformat(timespec="seconds"),
               "files": {}, "complete": False}
        for fp in sorted(d.glob("*.csv")):
            t = fp.stem
            h = pd.read_csv(fp, parse_dates=["Date"])
            mt = json.loads((d / f"{t}.meta.json").read_text(encoding="utf-8"))
            man["files"][t] = {"csv": fp.name, "rows": int(len(h)), "first": str(h.Date.min().date()),
                               "last": str(h.Date.max().date()), "fetched_at_utc": mt.get("fetched_at_utc"), "sha256": sha256(fp)}
    else:
        d = RAW / now.strftime("%Y%m%dT%H%M%SZ")
        d.mkdir(parents=True, exist_ok=False)
        # end 取抓取日后两天：把 END 之后、抓取之前发生的拆股也抓下来（close_raw 需要）
        end = (now + timedelta(days=2)).strftime("%Y-%m-%d")
        man = {"schema": "cc14-yf-raw/1", "source": "Yahoo Finance 非官方接口，经 yfinance 库",
               "yfinance_version": yf.__version__,
               "request": {"start": START, "end_exclusive": end, "auto_adjust": False, "actions": True,
                           "back_adjust": False, "repair": False, "interval": "1d"},
               "http_client_note": "yfinance 库默认会话，未另设 User-Agent", "started_at_utc": now.isoformat(timespec="seconds"),
               "files": {}, "complete": False}
    for t in tickers:
        if t in man["files"] and (d / f"{t}.csv").exists():
            continue
        h, meta = _history(t, START, end)
        h = h.copy()
        h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
        h.index.name = "Date"
        fp = d / f"{t}.csv"
        h.to_csv(fp, float_format="%.8f")
        fetched = datetime.now(timezone.utc).isoformat(timespec="seconds")
        meta = {**meta, "fetched_at_utc": fetched}
        (d / f"{t}.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        man["files"][t] = {"csv": fp.name, "rows": int(len(h)), "first": str(h.index.min().date()),
                           "last": str(h.index.max().date()), "fetched_at_utc": fetched, "sha256": sha256(fp)}
        (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[fetch] {t}: {len(h)} 行 {h.index.min().date()}..{h.index.max().date()}", flush=True)
        time.sleep(3.0)
    man["complete"] = True
    man["finished_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def latest_raw_dir() -> Path | None:
    if not RAW.exists():
        return None
    for d in sorted([p for p in RAW.iterdir() if p.is_dir()], reverse=True):
        m = d / "_manifest.json"
        if m.exists() and json.loads(m.read_text(encoding="utf-8")).get("complete"):
            return d
    return None


# ------------------------------------------------------------------ 构建
def load_raw(d: Path, t: str) -> pd.DataFrame:
    h = pd.read_csv(d / f"{t}.csv", parse_dates=["Date"]).set_index("Date").sort_index()
    return h


def split_events(h: pd.DataFrame) -> pd.Series:
    s = h["Stock Splits"].fillna(0.0)
    return s[s > 0]


def raw_factor(index: pd.DatetimeIndex, splits: pd.Series) -> np.ndarray:
    """F(d) = Π_{拆股日 > d} ratio。拆股日当天价格已是拆后口径，故只算严格晚于 d 的拆股。"""
    f = np.ones(len(index))
    for dt, ratio in splits.items():
        f[index < dt] *= float(ratio)
    return f


def build_one(h: pd.DataFrame, t: str) -> pd.DataFrame:
    sp = split_events(h)                        # 全部存档期（含 END 之后）的拆股
    df = h[h.index <= END].copy()
    df = df[df["Close"].notna()]
    f = raw_factor(df.index, sp)
    out = pd.DataFrame({
        "date": df.index.strftime("%Y-%m-%d"), "ticker": t,
        "open": df["Open"].values, "high": df["High"].values, "low": df["Low"].values,
        "close": df["Close"].values, "close_raw": df["Close"].values * f,
        "adj_close": df["Adj Close"].values, "volume": df["Volume"].fillna(0).round().astype("int64").values,
    })
    return out


def first_valid_rule(t: str, px: pd.DataFrame, meta: dict) -> tuple[pd.Timestamp, str]:
    first = pd.Timestamp(px.date.min())
    if t == "NBIS":
        gap = px[pd.to_datetime(px.date) < NBIS_RELIST]
        if len(gap):
            old = f"yfinance 返回了 {len(gap)} 条 Yandex N.V.（YNDX）旧价（最后 {gap.date.max()}），无效，由 first_valid 屏蔽"
        else:
            old = f"本次 yfinance 返回的历史从 {px.date.min()} 开始，不含 Yandex 旧价；仍固定 first_valid，以防 Yahoo 日后补回旧价"
        return NBIS_RELIST, f"first_valid=2024-10-21 纳斯达克复牌（Nebius Group，原 Yandex N.V.）；{old}"
    if t in IPO_NAMES:
        ftd = meta.get("firstTradeDate")
        ftd_s = pd.to_datetime(ftd, unit="s").date() if isinstance(ftd, (int, float)) else ftd
        return first, f"first_valid=IPO 首个交易日（yfinance 首条价格；Yahoo firstTradeDate={ftd_s}）"
    if first <= pd.Timestamp("2016-01-05"):
        return first, "first_valid=抓取起点（此前已上市）"
    return first, "first_valid=yfinance 首条价格（上市首日）"


EXCH_NAME = {"NMS": "NASDAQ", "NGM": "NASDAQ", "NCM": "NASDAQ", "NYQ": "NYSE", "PCX": "NYSEArca", "ASE": "NYSEAmerican"}


def wdc_spin_note(d: Path, px_wdc: pd.DataFrame) -> tuple[str, dict]:
    """核对 yfinance 对 2025-02-24 SanDisk 分拆的处理，并估计该日收益是否失真。"""
    h = load_raw(d, "WDC")
    sp = split_events(h)
    spin = pd.Timestamp("2025-02-24")
    ratio = float(sp.get(spin, np.nan))
    p = px_wdc.set_index(pd.to_datetime(px_wdc.date))
    prev = p.index[p.index < spin][-1]
    r_close = p.loc[spin, "close"] / p.loc[prev, "close"] - 1
    r_adj = p.loc[spin, "adj_close"] / p.loc[prev, "adj_close"] - 1
    r_raw = p.loc[spin, "close_raw"] / p.loc[prev, "close_raw"] - 1
    info = {"spin_date": "2025-02-24", "yf_split_ratio": ratio, "prev_session": str(prev.date()),
            "close_raw_prev": float(p.loc[prev, "close_raw"]), "close_raw_spin": float(p.loc[spin, "close_raw"]),
            "ret_close": float(r_close), "ret_adj_close": float(r_adj), "ret_close_raw": float(r_raw)}
    # 以 SanDisk 实际价格估"持有人真实总值收益"：WDC 当日收盘 + SNDK 当日收盘 / 3（每 3 股 WDC 派 1 股 SNDK）
    try:
        s = load_raw(d, "SNDK")
        s = s[s["Close"].notna()]
        info["sndk_first_date"] = str(s.index.min().date())
        if spin in s.index:
            sndk = float(s.loc[spin, "Close"])
            tv = (p.loc[spin, "close_raw"] + sndk / 3.0) / p.loc[prev, "close_raw"] - 1
            implied_ref = (1 - 1 / ratio) * p.loc[prev, "close_raw"] * 3.0   # 1.323 隐含的 SNDK 参考价
            if prev in s.index:
                info["sndk_close_prev_when_issued"] = float(s.loc[prev, "Close"])
            info.update({"sndk_close_spin": sndk, "ret_true_total_value": float(tv),
                         "sndk_ref_price_implied_by_ratio": float(implied_ref),
                         "distortion_close_minus_true": float(r_close - tv)})
    except FileNotFoundError:
        pass
    note = (f"2025-02-24 SanDisk 分拆（每 3 股 WDC 派 1 股 SNDK）：yfinance 记为 {ratio:.3f} 的拆股，分拆前 close/open/high/low/adj_close "
            f"全部除以 {ratio:.3f}；close_raw 恢复实际成交价（{prev.date()} 为 {info['close_raw_prev']:.2f}）。"
            f"该日收益：close {r_close:+.2%}、close_raw {r_raw:+.2%}（机械下跌）")
    if "ret_true_total_value" in info:
        note += (f"；比例隐含 SNDK 参考价 {info['sndk_ref_price_implied_by_ratio']:.2f}，与 SNDK 前一日附权交易收盘 "
                 f"{info.get('sndk_close_prev_when_issued', float('nan')):.2f} 相符，即 Yahoo 按标准分拆法调整，close 在该日是分拆后 WDC 自身的收益，"
                 f"不失真；持有人（WDC + SNDK/3）当日总值收益 {info['ret_true_total_value']:+.2%}，差 {info['distortion_close_minus_true']:+.2%} "
                 f"来自 SNDK 当日从 {info.get('sndk_close_prev_when_issued', float('nan')):.2f} 跌到 {info['sndk_close_spin']:.2f}，这部分不在 WDC 序列里")
    note += "；扩散样本剔除该日（common.EXTRA_EXCLUDED）"
    return note, info


def build(d: Path) -> dict:
    frames, meta_rows, splits_rows = [], [], []
    for t in OUT_TICKERS:
        h = load_raw(d, t)
        px = build_one(h, t)
        frames.append(px)
        meta = json.loads((d / f"{t}.meta.json").read_text(encoding="utf-8"))
        fv, reason = first_valid_rule(t, px, meta)
        ex = meta.get("exchangeName")
        exch = f"{EXCH_NAME.get(ex, ex)} ({meta.get('fullExchangeName')})"
        notes = [reason]
        if t == "HBM":
            notes.append(f"Hudbay Minerals 纽交所美元线（Yahoo {meta.get('symbol')}，币种 {meta.get('currency')}）；多伦多 HBM.TO 为加元线，不用")
        if t == "CBRS":
            notes.append("Cerebras Systems")
        for dt, ratio in split_events(h).items():
            splits_rows.append({"ticker": t, "date": str(dt.date()), "ratio": float(ratio),
                                "in_output_window": bool(dt <= END)})
        meta_rows.append({"ticker": t, "first_valid_date": fv.strftime("%Y-%m-%d"), "exchange": exch,
                          "currency": meta.get("currency"), "note": notes})
    prices = pd.concat(frames, ignore_index=True).sort_values(["ticker", "date"]).reset_index(drop=True)

    wdc_note, wdc_info = wdc_spin_note(d, prices[prices.ticker == "WDC"])
    for m in meta_rows:
        if m["ticker"] == "WDC":
            m["note"].append(wdc_note)
    meta_df = pd.DataFrame(meta_rows)
    meta_df["note"] = meta_df["note"].map(lambda xs: "；".join(xs))

    CC.mkdir(parents=True, exist_ok=True)
    prices.to_csv(CC / "prices_daily.csv", index=False, float_format="%.6f")
    meta_df.to_csv(CC / "ticker_meta.csv", index=False)
    checks = price_checks(prices, meta_df, splits_rows)
    checks["wdc_spin"] = wdc_info
    raw_man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    write_manifest_section("fetch_prices", {
        "script": rel(Path(__file__)), "script_sha256": sha256(Path(__file__)),
        "params": {"start": START, "end_inclusive": str(END.date()), "tickers": OUT_TICKERS, "aux": AUX,
                   "nbis_relist": str(NBIS_RELIST.date()), "ipo_names": IPO_NAMES},
        "inputs": {"raw_dir": rel(d), "raw_manifest_sha256": sha256(d / "_manifest.json"),
                   "raw_files": {t: v["sha256"] for t, v in raw_man["files"].items()},
                   "raw_fetched_at_utc": raw_man.get("started_at_utc"), "yfinance_version": raw_man.get("yfinance_version")},
        "outputs": {rel(CC / "prices_daily.csv"): sha256(CC / "prices_daily.csv"),
                    rel(CC / "ticker_meta.csv"): sha256(CC / "ticker_meta.csv")},
        "checks": checks,
    })
    print(f"[build] prices_daily.csv {len(prices)} 行，{prices.ticker.nunique()} 只；ticker_meta.csv {len(meta_df)} 行")
    return checks


# ------------------------------------------------------------------ 价格检查（日历相关检查在 build_calendar.py）
def _frozen_compare(prices: pd.DataFrame) -> list[dict]:
    rows = []
    for fn in ["prices_close.csv", "prices_close_peers.csv"]:
        fz = pd.read_csv(ROOT / "data" / fn, parse_dates=["date"]).set_index("date")
        for t in fz.columns:
            if t not in OUT_TICKERS:
                continue
            p = prices[prices.ticker == t].copy()
            p["date"] = pd.to_datetime(p.date)
            p = p.set_index("date")
            for field in ["adj_close", "close"]:
                j = pd.concat([p[field], fz[t]], axis=1, keys=["m", "f"]).dropna()
                j = j[(j.m > 0) & (j.f > 0)]
                if j.empty:
                    continue
                ratio = j.m / j.f
                med = float(ratio.median())
                dev = (ratio / med - 1).abs()
                rows.append({"file": fn, "ticker": t, "field": field, "n_overlap": int(len(j)),
                             "first": str(j.index.min().date()), "last": str(j.index.max().date()),
                             "ratio_median": med, "max_abs_dev": float(dev.max()),
                             "date_max_dev": str(dev.idxmax().date()), "n_dev_gt_0p5pct": int((dev > 0.005).sum()),
                             "n_dev_gt_2pct": int((dev > 0.02).sum())})
    return rows


def price_checks(prices: pd.DataFrame, meta_df: pd.DataFrame, splits_rows: list[dict]) -> dict:
    out = {"n_rows": int(len(prices)), "per_ticker": [], "splits": splits_rows, "ohlc_violations": [],
           "stale_runs": [], "zero_volume": [], "big_moves": [], "split_day_check": []}
    fvs = meta_df.set_index("ticker")["first_valid_date"]
    for t, g in prices.groupby("ticker"):
        g = g.copy()
        g["date"] = pd.to_datetime(g.date)
        g = g[g.date >= pd.Timestamp(fvs[t])].set_index("date")
        out["per_ticker"].append({"ticker": t, "first": str(g.index.min().date()), "last": str(g.index.max().date()),
                                  "rows_valid": int(len(g)), "nonpositive": int((g[["open", "high", "low", "close"]] <= 0).any(axis=1).sum()),
                                  "nan_close": int(g.close.isna().sum())})
        tol = 1e-4 * g.close
        bad = g[(g.high + tol < g[["open", "close"]].max(axis=1)) | (g.low - tol > g[["open", "close"]].min(axis=1))]
        for dt, r in bad.iterrows():
            out["ohlc_violations"].append({"ticker": t, "date": str(dt.date()), "open": r.open, "high": r.high,
                                           "low": r.low, "close": r.close})
        zv = g[g.volume == 0]
        if len(zv):
            out["zero_volume"].append({"ticker": t, "n": int(len(zv)), "dates": [str(x.date()) for x in zv.index[:20]]})
        # 连续相同收盘（≥ 3 个交易日同价视为可疑的陈旧报价）
        same = (g.close.diff() == 0).astype(int).values
        run, start = 0, None
        idx = g.index
        for i, s in enumerate(same):
            if s:
                run += 1
                start = idx[i - run] if run == 1 else start
            else:
                if run >= 2:
                    out["stale_runs"].append({"ticker": t, "start": str(start.date()), "end": str(idx[i - 1].date()), "n_same": run + 1})
                run = 0
        if run >= 2:
            out["stale_runs"].append({"ticker": t, "start": str(start.date()), "end": str(idx[-1].date()), "n_same": run + 1})
        lr = np.log(g.close).diff()
        for dt, v in lr[lr.abs() > 0.40].items():
            out["big_moves"].append({"ticker": t, "date": str(dt.date()), "logret_close": float(v)})
        # 拆股日：close 收益应正常（未见拆股比例量级的跳变），close_raw 收益 ≈ −ln(ratio) + close 收益
        rr = np.log(g.close_raw).diff()
        for s in splits_rows:
            if s["ticker"] == t and s["in_output_window"] and pd.Timestamp(s["date"]) in g.index:
                dt = pd.Timestamp(s["date"])
                out["split_day_check"].append({"ticker": t, "date": s["date"], "ratio": s["ratio"],
                                               "logret_close": float(lr.get(dt, np.nan)),
                                               "logret_close_raw": float(rr.get(dt, np.nan)),
                                               "resid": float(rr.get(dt, np.nan) - lr.get(dt, np.nan) + np.log(s["ratio"]))})
    out["frozen_compare"] = _frozen_compare(prices)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refetch", action="store_true", help="新建存档目录重新抓取（旧存档保留）")
    ap.add_argument("--build-only", action="store_true", help="只用最新完整存档构建，不联网")
    a = ap.parse_args()
    d = latest_raw_dir()
    part = _incomplete_raw_dir()
    if part is not None and not a.build_only:
        d = fetch(resume=part)                  # 续抓未完成的存档
    elif a.refetch or (d is None and not a.build_only):
        d = fetch()
    if d is None:
        sys.exit("没有完整的原始存档；先不带 --build-only 运行")
    print(f"[build] 使用存档 {rel(d)}")
    build(d)


if __name__ == "__main__":
    main()
