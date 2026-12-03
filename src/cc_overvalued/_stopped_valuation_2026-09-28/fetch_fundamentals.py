"""cc_overvalued 第一步的原始数据抓取：yfinance → data/cc_overvalued/raw/yf/<T>/。

抓什么（每个代码一套，失败项记入清单后继续）：
  info.json、income/balance/cashflow 的 annual 与 quarterly、earnings_estimate、revenue_estimate、
  growth_estimates、eps_trend、eps_revisions、analyst_price_targets.json、earnings_dates.csv
  （含历史 Reported EPS，供自身历史视角的 TTM EPS）、history.csv（日线，auto_adjust=False：
  Close 为拆股调整、未做分红调整；Adj Close 为全复权；含 Dividends / Stock Splits 列）。
  利率与汇率（^TNX、TWD=X 等）只抓 info 与 history。

代码清单 = 十只持仓 + E 报告 §2 的同业（HBM、CBRS 按任务书补）+ configs/*.json 里出现的 peers。
已成功抓过的代码默认跳过（可续跑）；--refresh 重抓指定代码或全部。
取回时间、每个文件的 sha256、失败项写进 _manifest.json。

用法（项目根目录）：
  python3 -W ignore src/cc_overvalued/fetch_fundamentals.py              # 抓全部缺失的
  python3 -W ignore src/cc_overvalued/fetch_fundamentals.py --tickers LITE COHR
  python3 -W ignore src/cc_overvalued/fetch_fundamentals.py --refresh --tickers ^TNX
  python3 -W ignore src/cc_overvalued/fetch_fundamentals.py --list       # 只打印清单

说明：yfinance 1.2.0 默认用 curl_cffi 的浏览器 TLS 指纹访问 Yahoo（库的默认行为，本脚本不另设
User-Agent）；不带该默认会话的请求会被 Yahoo 直接限流（2026-09-28 实测）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "cc_overvalued" / "raw" / "yf"
CONFIGS = Path(__file__).resolve().parent / "configs"
MANIFEST = RAW / "_manifest.json"

VALUATION_DATE = "2026-09-25"          # 估值基准日（收盘）
HISTORY_START = "2015-01-01"
HISTORY_END = "2026-09-26"             # yfinance end 为开区间，取到 09-25

MAIN = ["TSM", "NVDA", "GOOGL", "MU", "INTC", "CRWV", "NBIS", "LITE", "HBM", "CBRS"]

# E 报告 §2 的同业组（research/phaseA/E_valuation_methods.md）；HBM、CBRS 按任务书补充。
# "ref" 是只作参考/锚、不进回归的代码，也抓下来，分析师可以改配置启用。
PEERS = {
    "NVDA": {"core": ["AVGO", "AMD", "TSM", "MRVL", "ARM"], "ref": []},
    "GOOGL": {"core": ["META", "MSFT", "AMZN", "AAPL"], "ref": []},
    # E 报告主判据是 SOX NTM P/E（yfinance 取不到指数的一致预期），用 SOX 主要成分股截面代替；
    # 辅助组 NVDA / AVGO / ASML 保留。
    "TSM": {"core": ["NVDA", "AVGO", "ASML", "AMD", "QCOM", "TXN", "AMAT", "LRCX", "KLAC", "ADI", "MRVL"],
            "ref": ["NXPI", "MCHP", "ON"]},
    "MU": {"core": ["000660.KS", "005930.KS", "SNDK", "285A.T"], "ref": ["WDC", "STX"]},
    "INTC": {"core": ["TSM", "AMD", "QCOM", "TXN", "MU", "GFS"], "ref": []},
    "CRWV": {"core": ["NBIS", "IREN", "APLD", "WULF", "CIFR"], "ref": ["EQIX", "DLR"]},
    "NBIS": {"core": ["CRWV", "IREN"], "ref": ["APLD", "CIFR", "WULF", "GLXY"]},
    "LITE": {"core": ["COHR", "FN", "CIEN", "CRDO"], "ref": ["AAOI", "MRVL"]},
    "CBRS": {"core": ["NVDA", "AMD", "AVGO", "MRVL", "ALAB", "CRDO", "CRWV", "NBIS"], "ref": []},
    "HBM": {"core": ["FCX", "SCCO", "TECK", "ERO", "LUN.TO", "FM.TO"], "ref": []},
}
RATES_FX = ["^TNX", "TWD=X", "CAD=X", "KRW=X", "JPY=X", "EUR=X"]

TABLES = {  # 文件名 → Ticker 属性
    "income_annual": "income_stmt",
    "income_quarterly": "quarterly_income_stmt",
    "balance_annual": "balance_sheet",
    "balance_quarterly": "quarterly_balance_sheet",
    "cashflow_annual": "cashflow",
    "cashflow_quarterly": "quarterly_cashflow",
    "earnings_estimate": "earnings_estimate",
    "revenue_estimate": "revenue_estimate",
    "growth_estimates": "growth_estimates",
    "eps_trend": "eps_trend",
    "eps_revisions": "eps_revisions",
}


def safe_dir(t: str) -> str:
    return t.replace("^", "_").replace("=", "_").replace("/", "_")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def universe_from_configs() -> dict[str, set]:
    extra: dict[str, set] = {}
    for p in sorted(CONFIGS.glob("*.json")):
        try:
            cfg = json.loads(p.read_text())
        except Exception:
            continue
        owner = cfg.get("ticker", p.stem)
        for key in ("peers", "peers_reference"):
            for t in cfg.get("lens_b", {}).get(key, []) or cfg.get(key, []) or []:
                extra.setdefault(t, set()).add(owner)
    return extra


def build_universe() -> dict[str, dict]:
    u: dict[str, dict] = {}
    for t in MAIN:
        u.setdefault(t, {"role": "main", "peer_of": set()})
    for owner, grp in PEERS.items():
        for t in grp["core"] + grp["ref"]:
            u.setdefault(t, {"role": "peer", "peer_of": set()})["peer_of"].add(owner)
    for t, owners in universe_from_configs().items():
        u.setdefault(t, {"role": "peer", "peer_of": set()})["peer_of"].update(owners)
    for t in RATES_FX:
        u.setdefault(t, {"role": "rate_fx", "peer_of": set()})
    return u


def call_with_retry(fn, what: str, tries: int = 4, base_sleep: float = 4.0):
    """返回 (结果, 错误字符串或 None)。限流或异常时指数退避。"""
    last = None
    for i in range(tries):
        try:
            return fn(), None
        except Exception as e:  # noqa: BLE001 — yfinance 抛各种异常
            last = f"{type(e).__name__}: {str(e)[:200]}"
            wait = base_sleep * (3 ** i)
            if "RateLimit" in last or "Too Many" in last:
                wait *= 2
            print(f"    {what} 第 {i + 1} 次失败：{last}；{wait:.0f}s 后重试", file=sys.stderr)
            time.sleep(wait)
    return None, last


def is_empty(obj) -> bool:
    if obj is None:
        return True
    if hasattr(obj, "empty"):
        return bool(obj.empty)
    if isinstance(obj, dict):
        return len(obj) == 0
    return False


def fetch_one(t: str, meta: dict, pause: float) -> dict:
    import pandas as pd
    import yfinance as yf

    out = RAW / safe_dir(t)
    out.mkdir(parents=True, exist_ok=True)
    tk = yf.Ticker(t)
    rec = {"ticker": t, "dir": str(out.relative_to(ROOT)), "role": meta["role"],
           "peer_of": sorted(meta["peer_of"]), "started_at_utc": now_utc(),
           "source": f"Yahoo Finance via yfinance {yf.__version__}", "files": {}, "failed": {}, "empty": []}

    def write(name: str, obj, kind: str):
        p = out / name
        if kind == "json":
            p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str, sort_keys=True))
            rows = len(obj) if isinstance(obj, dict) else None
        else:
            obj.to_csv(p)
            rows = int(obj.shape[0])
        rec["files"][name] = {"sha256": sha256(p), "rows": rows, "retrieved_at_utc": now_utc()}

    # info
    info, err = call_with_retry(lambda: tk.info, f"{t} info")
    if err:
        rec["failed"]["info.json"] = err
    elif is_empty(info):
        rec["empty"].append("info.json")
    else:
        write("info.json", info, "json")
    time.sleep(pause)

    # history（日线；auto_adjust=False 同时给 Close 与 Adj Close）
    hist, err = call_with_retry(lambda: tk.history(start=HISTORY_START, end=HISTORY_END, auto_adjust=False,
                                                   actions=True), f"{t} history")
    if err:
        rec["failed"]["history.csv"] = err
    elif is_empty(hist):
        rec["empty"].append("history.csv")
    else:
        hist = hist.copy()
        hist.index = pd.DatetimeIndex(hist.index).strftime("%Y-%m-%d")
        hist.index.name = "date"
        write("history.csv", hist, "csv")
    time.sleep(pause)

    if meta["role"] == "rate_fx":
        rec["finished_at_utc"] = now_utc()
        return rec

    for fname, attr in TABLES.items():
        df, err = call_with_retry(lambda a=attr: getattr(tk, a), f"{t} {attr}")
        if err:
            rec["failed"][fname + ".csv"] = err
        elif is_empty(df):
            rec["empty"].append(fname + ".csv")
        else:
            df = df.copy()
            if fname.startswith(("income", "balance", "cashflow")):
                df.columns = [pd.Timestamp(c).strftime("%Y-%m-%d") for c in df.columns]
            write(fname + ".csv", df, "csv")
        time.sleep(pause)

    apt, err = call_with_retry(lambda: tk.analyst_price_targets, f"{t} analyst_price_targets")
    if err:
        rec["failed"]["analyst_price_targets.json"] = err
    elif is_empty(apt):
        rec["empty"].append("analyst_price_targets.json")
    else:
        write("analyst_price_targets.json", dict(apt), "json")
    time.sleep(pause)

    ed, err = call_with_retry(lambda: tk.get_earnings_dates(limit=100), f"{t} earnings_dates")
    if err:
        rec["failed"]["earnings_dates.csv"] = err
    elif is_empty(ed):
        rec["empty"].append("earnings_dates.csv")
    else:
        ed = ed.copy()
        idx = pd.DatetimeIndex(ed.index)
        ed.insert(0, "date_local", idx.strftime("%Y-%m-%d"))
        ed.insert(1, "time_local", idx.strftime("%H:%M"))
        ed.insert(2, "tz", str(idx.tz) if idx.tz is not None else "")
        ed.index = idx.strftime("%Y-%m-%dT%H:%M:%S%z")
        ed.index.name = "earnings_datetime"
        write("earnings_dates.csv", ed, "csv")
    time.sleep(pause)

    rec["finished_at_utc"] = now_utc()
    return rec


def load_manifest() -> dict:
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text())
    return {}


def save_manifest(man: dict) -> None:
    MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tickers", nargs="*", help="只抓这些代码（默认全部清单）")
    ap.add_argument("--refresh", action="store_true", help="已抓过的也重抓（只影响 raw/yf 下对应代码目录）")
    ap.add_argument("--pause", type=float, default=1.2, help="请求间隔秒数")
    ap.add_argument("--list", action="store_true", help="只打印清单")
    args = ap.parse_args()

    uni = build_universe()
    if args.tickers:
        for t in args.tickers:
            uni.setdefault(t, {"role": "peer", "peer_of": set()})
        todo = list(dict.fromkeys(args.tickers))
    else:
        todo = list(uni)
    if args.list:
        for t in todo:
            print(t, uni[t]["role"], ",".join(sorted(uni[t]["peer_of"])))
        return 0

    import yfinance as yf
    RAW.mkdir(parents=True, exist_ok=True)
    man = load_manifest()
    man.setdefault("tickers", {})
    man.update({
        "valuation_date": VALUATION_DATE,
        "history_window": [HISTORY_START, HISTORY_END + "（开区间）"],
        "yfinance_version": yf.__version__,
        "script": str(Path(__file__).resolve().relative_to(ROOT)),
        "session_note": "yfinance 默认 curl_cffi 会话（库默认浏览器 TLS 指纹）；本脚本未另设 User-Agent",
        "peer_groups": {k: v for k, v in PEERS.items()},
    })
    for i, t in enumerate(todo, 1):
        prev = man["tickers"].get(t)
        if prev and not args.refresh and not prev.get("failed") and "info.json" in prev.get("files", {}):
            print(f"[{i}/{len(todo)}] {t} 已有，跳过")
            continue
        print(f"[{i}/{len(todo)}] {t} …", flush=True)
        rec = fetch_one(t, uni[t], args.pause)
        man["tickers"][t] = rec
        man["updated_at_utc"] = now_utc()
        save_manifest(man)
        print(f"    文件 {len(rec['files'])}，空 {rec['empty']}，失败 {list(rec['failed'])}", flush=True)
        time.sleep(args.pause)

    fails = {t: r["failed"] for t, r in man["tickers"].items() if r.get("failed")}
    man["failures"] = fails
    man["updated_at_utc"] = now_utc()
    save_manifest(man)
    print("完成。失败：", json.dumps(fails, ensure_ascii=False) if fails else "无")
    return 0


if __name__ == "__main__":
    sys.exit(main())
