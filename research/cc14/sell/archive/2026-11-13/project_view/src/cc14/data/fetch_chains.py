"""cc14：十四只备兑 call 研究的期权链一次性快照（Cboe 延迟报价）。

用户请求（2026-09-28 晚）：在 BE TEM AXTI FORM WDC ENTG MRVL MXL MU HBM INTC NBIS LITE CBRS 上研究备兑 call。
其中 MU INTC NBIS LITE CBRS 的 09-25 收盘链已在 data/options/chains/*_2026-09-27.parquet，
HBM 在 data/forward/2026-09-25/cboe/chains/HBM.parquet（两处都是冻结或既有输入，不改写）。
本脚本只补另外八只，写到 data/cc14/chains/<ASOF>/<T>.parquet，不碰 data/forward/ 与冻结文件。

一次性研究抓取，不是每日脚本；每日启用前须经法务确认（STRATEGY_OPTION_SELLING.md §11.5）。
Cboe 条款：个人、非商业使用，不再分发；署名 "Cboe Global Markets"。
抓取须在美东开盘（09:30）之前完成，这样延迟报价仍是上一交易日收盘；脚本核对 quote_time 与 ASOF。

现价口径（修订 2026-09-28）：Cboe 的 current_price 是最新成交（含盘前盘后），不是收盘。周一盘前抓取时，
BE AXTI MXL WDC MRVL 的 current_price 比 09-25 收盘低 3–5%，而期权 bid/ask 是 09-25 收盘报价，二者不同时点。
所以 underlying_price 取 JSON 的 close 字段（last_trade_time 落在 ASOF 当日时，它就是 ASOF 常规交易时段收盘），
current_price 另存为 underlying_current_price 只作参考。last_trade_time 不在 ASOF 当日时报错，不写文件。
--rebuild-from-raw 用存档的原始 JSON 重建 parquet（只重写本脚本自己生成的 parquet，原始 JSON 不动）。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/data/fetch_chains.py --asof 2026-09-25
目标文件已存在时退出码 3（不覆盖）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import gzip
import re

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
import io_guard  # noqa: E402
from data_providers.base import OPTION_CHAIN_COLUMNS  # noqa: E402
from data_providers.cboe_provider import BASE_URL, HEADERS  # noqa: E402

NEW_TICKERS = ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL"]
# OSI 代码：根 + YYMMDD + C/P + 8 位行权价（千分之一美元）。调整后合约的根带数字（如 WDC1，
# 分拆后交割物含 SNDK），交割物不是 100 股，不能用于备兑；只保留根 == 代码的标准合约。
OSI = re.compile(r"^([A-Z]+[0-9]?)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")


def fetch_raw(ticker: str) -> dict:
    r = requests.get(BASE_URL.format(symbol=ticker), headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def parse(ticker: str, payload: dict) -> tuple[pd.DataFrame, dict]:
    data = payload.get("data", {})
    rows, roots = [], {}
    for o in data.get("options", []):
        m = OSI.match(str(o.get("option", "")).replace(" ", ""))
        if not m:
            roots["<unparsed>"] = roots.get("<unparsed>", 0) + 1
            continue
        root, yy, mm, dd, cp, k = m.groups()
        roots[root] = roots.get(root, 0) + 1
        if root != ticker:
            continue
        rows.append(dict(ticker=ticker, expiry=f"20{yy}-{mm}-{dd}", strike=int(k) / 1000.0, option_type=cp,
                         bid=o.get("bid", np.nan), ask=o.get("ask", np.nan), last=o.get("last_trade_price", np.nan),
                         volume=o.get("volume", np.nan), open_interest=o.get("open_interest", np.nan),
                         implied_volatility=o.get("iv", np.nan), delta=o.get("delta", np.nan),
                         gamma=o.get("gamma", np.nan), vega=o.get("vega", np.nan), theta=o.get("theta", np.nan),
                         underlying_price=data.get("current_price", np.nan),
                         quote_time=payload.get("timestamp"), source="cboe"))
    und = {k: data.get(k) for k in ("current_price", "close", "prev_day_close", "open", "high", "low",
                                     "iv30", "last_trade_time") if k in data}
    df = pd.DataFrame(rows, columns=OPTION_CHAIN_COLUMNS)
    df["underlying_current_price"] = df["underlying_price"]
    df["underlying_last_trade_time"] = data.get("last_trade_time")
    return df, {"roots": roots, "underlying": und}


def set_session_close(df: pd.DataFrame, meta: dict, asof: str) -> pd.DataFrame:
    """underlying_price ← ASOF 常规时段收盘（JSON close 字段）；要求 last_trade_time 落在 ASOF 当日。"""
    u = meta["underlying"]
    ltt = str(u.get("last_trade_time", ""))
    if not ltt.startswith(asof):
        raise ValueError(f"last_trade_time {ltt!r} 不在 {asof}，close 字段不是 ASOF 收盘")
    df = df.copy()
    df["underlying_price"] = float(u["close"])
    return df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", required=True, help="报价代表的交易日（上一交易日收盘）")
    ap.add_argument("--tickers", default=",".join(NEW_TICKERS))
    ap.add_argument("--rebuild-from-raw", action="store_true", help="从存档原始 JSON 重建 parquet（修订现价口径）")
    a = ap.parse_args()
    tickers = a.tickers.split(",")
    out = ROOT / "data" / "cc14" / "chains" / a.asof
    if a.rebuild_from_raw:
        return rebuild(out, tickers, a.asof)
    # 只保护本次各代码自己的文件；同一交易日可分批补抓其他代码，运行日志按批追加（修订 2026-10-03）
    io_guard.guard_outputs([out / f"{t}.parquet" for t in tickers] + [out / f"raw/{t}.json.gz" for t in tickers],
                           False, __file__)
    now_et = datetime.now(ZoneInfo("America/New_York"))
    if now_et.weekday() < 5 and (now_et.hour, now_et.minute) >= (9, 30) and now_et.date().isoformat() != a.asof:
        print(f"美东现在 {now_et:%Y-%m-%d %H:%M}，已开盘，延迟报价不再是 {a.asof} 收盘；停止。", file=sys.stderr)
        return 4
    (out / "raw").mkdir(parents=True, exist_ok=True)
    log = {"asof": a.asof, "fetched_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "fetched_at_et": now_et.isoformat(timespec="seconds"), "source": "Cboe delayed quotes (cdn.cboe.com)",
           "tickers": {}}
    for t in tickers:
        try:
            payload = fetch_raw(t)
            (out / "raw" / f"{t}.json.gz").write_bytes(gzip.compress(json.dumps(payload).encode(), mtime=0))
            ch, meta = parse(t, payload)
            ch = set_session_close(ch, meta, a.asof)
        except Exception as e:  # noqa: BLE001
            log["tickers"][t] = {"status": "error", "error": repr(e)[:300]}
            print(f"{t}: 失败 {e!r}", file=sys.stderr)
            continue
        if ch.empty:
            log["tickers"][t] = {"status": "empty"}
            continue
        ch.to_parquet(out / f"{t}.parquet", index=False)
        qt = str(ch["quote_time"].iloc[0])
        log["tickers"][t] = {"status": "ok", "rows": int(len(ch)), "calls": int((ch["option_type"] == "C").sum()),
                             "roots_seen": meta["roots"], "underlying_fields": meta["underlying"],
                             "expiries": int(ch["expiry"].nunique()), "underlying_price": float(ch["underlying_price"].iloc[0]),
                             "quote_time": qt}
        print(f"{t}: {len(ch)} 行，{ch['expiry'].nunique()} 个到期，现价 {ch['underlying_price'].iloc[0]}，"
              f"根 {meta['roots']}，标的字段 {meta['underlying']}")
    log_p = out / "_fetch_log.json"
    if log_p.exists():
        prev = json.loads(log_p.read_text())
        prev.setdefault("tickers", {}).update(log["tickers"])
        prev.setdefault("later_batches", []).append({k: log[k] for k in ("fetched_at_utc", "fetched_at_et")}
                                                    | {"tickers": list(log["tickers"])})
        log = prev
    log_p.write_text(json.dumps(log, ensure_ascii=False, indent=1))
    bad = [t for t, v in log["tickers"].items() if v["status"] != "ok"]
    return 1 if bad else 0


def rebuild(out: Path, tickers: list[str], asof: str) -> int:
    log_p = out / "_fetch_log.json"
    log = json.loads(log_p.read_text())
    for t in tickers:
        payload = json.loads(gzip.decompress((out / "raw" / f"{t}.json.gz").read_bytes()))
        ch, meta = parse(t, payload)
        ch = set_session_close(ch, meta, asof)
        ch.to_parquet(out / f"{t}.parquet", index=False)
        log["tickers"][t]["underlying_price"] = float(ch["underlying_price"].iloc[0])
        log["tickers"][t]["underlying_current_price"] = float(ch["underlying_current_price"].iloc[0])
        print(f"{t}: underlying_price {ch['underlying_price'].iloc[0]}（close 字段），current_price {ch['underlying_current_price'].iloc[0]}")
    log["rebuilt_from_raw"] = {"at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "reason": "underlying_price 由 current_price（盘前/盘后最新成交）改为 ASOF 收盘（close 字段）"}
    log_p.write_text(json.dumps(log, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
