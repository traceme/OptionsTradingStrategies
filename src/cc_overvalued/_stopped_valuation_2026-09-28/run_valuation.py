"""按统一估值协议估值并写 JSON / 汇总 CSV。

用法（项目根目录）：
  python3 -W ignore src/cc_overvalued/run_valuation.py --ticker NVDA        # → research/cc_overvalued/valuation/NVDA.json
  python3 -W ignore src/cc_overvalued/run_valuation.py --all                 # 十只全部
  python3 -W ignore src/cc_overvalued/run_valuation.py --summary             # 汇总已有 JSON → valuation_summary.csv
  python3 -W ignore src/cc_overvalued/run_valuation.py --ticker NVDA --dry-run   # 只打印，不写盘

读：src/cc_overvalued/configs/<T>.json、data/cc_overvalued/raw/yf/、data/prices_close.csv、data/earnings_dates.csv。
写：research/cc_overvalued/valuation/<T>.json、research/cc_overvalued/valuation_summary.csv。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import val_lib as V  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SUMMARY = ROOT / "research" / "cc_overvalued" / "valuation_summary.csv"
TEN = ["TSM", "NVDA", "GOOGL", "MU", "INTC", "CRWV", "NBIS", "LITE", "HBM", "CBRS"]


def fmt(x, pct=False):
    if x is None:
        return "—"
    return f"{x:+.1%}" if pct else f"{x:,.2f}"


def brief(res: dict) -> str:
    votes = " ".join(f"{l['name'][0]}={l['vote']}" for l in res["lenses"])
    vet = " ".join(f"{v['name'][:3]}={v['triggered']}" for v in res["vetoes"])
    return (f"{res['ticker']:5s} 价 {fmt(res['price'])}  判定 {res['verdict']}（{res['confidence']}）  "
            f"区间 {fmt(res['fair_low'])}–{fmt(res['fair_high'])} 中 {fmt(res['fair_mid'])} 偏离 {fmt(res['gap_mid_pct'], True)}  "
            f"{votes}  否决 {vet}")


def run_one(t: str, dry: bool) -> dict:
    res = V.value_ticker(t)
    if not dry:
        p = V.write_result(res)
        print(brief(res), "→", V.rel(p))
    else:
        print(brief(res))
        for l in res["lenses"]:
            print("   ", l["name"], "|", l.get("vote"), "|", l.get("notes"))
    return res


def summary() -> Path:
    rows = []
    for p in sorted(V.OUT_DIR.glob("*.json")):
        res = json.loads(p.read_text())
        rows.append(V.summary_row(res))
    df = pd.DataFrame(rows, columns=V.SUMMARY_COLS)
    order = {t: i for i, t in enumerate(TEN)}
    df = df.sort_values("ticker", key=lambda s: s.map(lambda x: order.get(x, 99)))
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(SUMMARY, index=False)
    print(f"汇总 {len(df)} 只 → {V.rel(SUMMARY)}")
    return SUMMARY


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--ticker", nargs="+")
    g.add_argument("--all", action="store_true")
    g.add_argument("--summary", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写盘")
    a = ap.parse_args()
    if a.summary:
        summary()
        return 0
    tickers = TEN if a.all else a.ticker
    failed = []
    for t in tickers:
        try:
            run_one(t, a.dry_run)
        except Exception as e:  # noqa: BLE001
            failed.append(t)
            print(f"{t} 失败：{type(e).__name__}: {e}", file=sys.stderr)
    if a.all and not a.dry_run:
        summary()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
