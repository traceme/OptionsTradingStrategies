"""cc14：FORM WDC MXL ENTG 的 DoltHub 历史期权链（post-no-preference/options，CC BY-SA 4.0）。

复用 src/phaseB2/fetch_peers_dolthub.py 的抓取逻辑（节流、退避、断点续传、按 ISO 周取决策日），只把代码表与
输出目录换成 data/cc14/raw/dolthub/，不写冻结的 data/options/iv_history/raw/dolthub/（不需要也不使用 --force）。
MU INTC LITE（核心六只）和 MRVL（同业，2026-07 起才有）的链已在冻结树里，直接读取，不重抓。
BE TEM AXTI HBM NBIS CBRS 在 DoltHub 没有记录（2026-09-28 查询 volatility_history 计数为 0）。

决策日：不先抓 volatility_history（每 10 日一页，约 40 分钟），而是用冻结树里 INTC 链文件的日期戳作为候选戳
（DoltHub 各代码共用同一批交易日戳），按 ISO 周取首个（first）和最后一个（last）交易日；
某戳上某代码没有记录时写仅表头文件，避免重复请求。随后再抓 volatility_history（--volhist）。

用法（项目根目录，后台运行约 1–2 小时）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/data/fetch_dolthub.py --chains --volhist
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "phaseB2"))
import fetch_peers_dolthub as fp  # noqa: E402
import io_guard  # noqa: E402
from data_providers import dolthub_provider as dp  # noqa: E402

TICKERS = ["FORM", "WDC", "MXL", "ENTG"]
CANON_INTC = ROOT / "data" / "options" / "iv_history" / "raw" / "dolthub" / "option_chain" / "INTC"
RAW = ROOT / "data" / "cc14" / "raw" / "dolthub"

fp.PEERS = TICKERS
fp.RAW = RAW
fp.CHAIN_DIR = RAW / "option_chain"
fp.PROGRESS = RAW / "cc14_progress.json"
fp.LOCK = RAW / "cc14_fetch.lock"
fp.DECISION_START = "2019-01-01"


def decision_stamps(t: str, which: str = "first") -> list[str]:
    """候选戳 = 冻结树 INTC 链文件名（原始戳）；按交易日去重（同日多戳取最早），再按 ISO 周取 first / last。"""
    st = sorted(p.stem for p in CANON_INTC.glob("*.csv"))
    d = pd.DataFrame({"stamp": st})
    d["tdate"] = pd.to_datetime(d["stamp"].map(dp.to_trading_date))
    d = d[d["tdate"] >= pd.Timestamp(fp.DECISION_START)].sort_values(["tdate", "stamp"]).drop_duplicates("tdate")
    iso = d["tdate"].dt.isocalendar()
    d["wk"] = iso["year"].astype(str) + "-" + iso["week"].astype(str).str.zfill(2)
    first = d.drop_duplicates("wk", keep="first")["stamp"].tolist()
    if which == "first":
        return first
    return [x for x in d.drop_duplicates("wk", keep="last")["stamp"].tolist() if x not in set(first)]


fp.decision_stamps = decision_stamps

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--chains", action="store_true")
    ap.add_argument("--volhist", action="store_true")
    ap.add_argument("--max-requests", type=int, default=None)
    a = ap.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    io_guard.refuse_if_sealed(RAW, False, __file__)
    fp.acquire_lock()
    io_guard.begin_collection(RAW, "cc14_fetch_dolthub")
    status = "complete"
    try:
        if a.chains:
            for which in ("first", "last"):
                if not fp.chains(a.max_requests, which):
                    status = "partial"
        if a.volhist:
            fp.volhist()
        io_guard.finish_collection(RAW, "cc14_fetch_dolthub", status,
                                   extra={"tickers": TICKERS, "run": {"chains": a.chains, "volhist": a.volhist}})
    finally:
        fp.LOCK.unlink(missing_ok=True)
    print(json.dumps({"status": status}))
