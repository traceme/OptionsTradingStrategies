"""compare_iv_master — 比较两版 iv30_daily_master.csv，列出所有有变化的 (date, ticker) 行（OPT-04，2026-09-28）。

用途：切换主表之前确认改动范围。OPT-04 的"当日 Cboe 快照优先"应当只改快照那一天。
退出码：0 = 只有 --expect-date 那一天有变化（或未指定）；1 = 其它日期也变了或行集不同。
用法：
  python3 -W ignore src/data_providers/compare_iv_master.py --new <新主表> [--old data/options/iv_history/iv30_daily_master.csv]
      [--expect-date 2026-09-25] [--out research/phaseA/F_cboe_snapshot_preference_diff.csv]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
KEY = ["date", "ticker"]
SHOW = ["iv30", "source_used", "iv30_adj", "iv60", "iv60_source", "iv_call_25d", "iv_call_25d_source",
        "iv_put_25d", "iv_put_25d_source", "n_sources_available", "n_real_sources"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", default=str(ROOT / "data/options/iv_history/iv30_daily_master.csv"))
    ap.add_argument("--new", required=True)
    ap.add_argument("--expect-date", default=None)
    ap.add_argument("--out", default=None, help="write changed rows (old/new side by side) to this CSV; must not exist")
    a = ap.parse_args()
    old = pd.read_csv(a.old, dtype={"date": str})
    new = pd.read_csv(a.new, dtype={"date": str})
    m = old.merge(new, on=KEY, how="outer", suffixes=("_old", "_new"), indicator=True)
    only = m["_merge"].value_counts().to_dict()
    cols = [c for c in old.columns if c not in KEY and c in new.columns]
    chg = np.zeros(len(m), bool)
    for c in cols:
        x, y = m[c + "_old"], m[c + "_new"]
        chg |= (~((x == y) | (x.isna() & y.isna()))).to_numpy()
    d = m[chg | (m["_merge"] != "both")].sort_values(KEY)
    dates = sorted(d["date"].unique())
    print(f"[compare] rows old={len(old)} new={len(new)} merge={only}; changed rows={len(d)} on dates {dates}")
    out = d[KEY + [f"{c}_{s}" for c in SHOW if c in cols for s in ("old", "new")]]
    print(out.to_string(index=False))
    if a.out:
        p = Path(a.out)
        p = p if p.is_absolute() else ROOT / p
        if p.exists():
            sys.exit(f"[compare] refusing to overwrite {p}")
        out.to_csv(p, index=False)
        print(f"[compare] wrote {p}")
    ok = (only.get("left_only", 0) == 0 and only.get("right_only", 0) == 0
          and (a.expect_date is None or dates in ([], [a.expect_date])))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
