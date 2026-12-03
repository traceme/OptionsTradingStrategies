"""step 3b: 清洗 yfinance 财报日期 + WebSearch 核实的修正，输出 data/earnings_dates.csv。
规则:
- TSM: 台湾时间下午公布 = 美东盘前, 全部 BMO；yfinance 时间戳 hour>=20 的实为次日(美东)公布, 日期+1。
- NBIS: 2024-10-21 之前的记录属 Yandex(YNDX), 剔除。
- 已公布(reported_eps 非空) confirmed=True；未来日期仅在公司 IR 已公告时 confirmed=True。

OPT-04（2026-09-28）：目标已存在时拒绝覆盖（退出码 3），加 --force 才覆盖；--out-dir 把两个输出写到别处，
--raw 指定 02 的原始输出（默认 research/phaseA/earnings_yf_raw.csv）。相对路径按项目根目录解析。
"""
import sys, argparse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from io_guard import guard_outputs, resolve
ROOT = str(Path(__file__).resolve().parents[1])
_ap = argparse.ArgumentParser()
_ap.add_argument("--out-dir", default=None, help="输出目录（默认 data/ 与 research/phaseA/，已冻结）")
_ap.add_argument("--raw", default=None, help="02 的输出 earnings_yf_raw.csv")
_ap.add_argument("--force", action="store_true", help="目标已存在时仍覆盖")
_args = _ap.parse_args()
OUT_DATA = resolve(_args.out_dir) or Path(ROOT) / "data"
OUT_RES = resolve(_args.out_dir) or Path(ROOT) / "research" / "phaseA"
guard_outputs([OUT_DATA / "earnings_dates.csv", OUT_RES / "earnings_coverage.csv"], _args.force, __file__)
OUT_DATA.mkdir(parents=True, exist_ok=True)
import pandas as pd, numpy as np
raw = pd.read_csv(resolve(_args.raw) or f"{ROOT}/research/phaseA/earnings_yf_raw.csv", parse_dates=["datetime_et"])
raw["source"] = "yfinance"

# TSM
m = raw.ticker == "TSM"
shift = m & (raw.datetime_et.dt.hour >= 20)
raw.loc[shift, "date"] = (raw.loc[shift, "datetime_et"] + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")
raw.loc[m, "timing"] = "BMO"
raw.loc[shift, "source"] = "yfinance(+1d, TW afternoon = US pre-market)"

# NBIS: drop Yandex era
raw = raw[~((raw.ticker == "NBIS") & (raw.date < "2024-10-21"))].copy()

# 手工核实的 timing 修正 (WebSearch)
fix_timing = {
    ("INTC", "2024-08-01"): ("AMC", "intc.com press release 2024-08-01 (after close)"),
    ("NBIS", "2025-05-20"): ("BMO", "nebius.com newsroom: call 8:00am ET 2025-05-20"),
}
for (t, d), (tm, src) in fix_timing.items():
    i = (raw.ticker == t) & (raw.date == d)
    raw.loc[i, ["timing", "source"]] = [tm, src]

raw["confirmed"] = raw.reported_eps.notna()
# 未来日期: 公司已公告的
future_confirmed = {
    ("MU",   "2026-09-30"): ("AMC", "investors.micron.com PR 2026-08-26: call 2:30pm MT"),
    ("TSM",  "2026-10-15"): ("BMO", "investor.tsmc.com financial-calendar: 3Q26 conf 2026-10-15 14:00 TW"),
    ("NVDA", "2026-11-17"): ("AMC", "nvidianews.nvidia.com: Q3 FY27 call set for 2026-11-17 (time TBA, hist. AMC)"),
}
for (t, d), (tm, src) in future_confirmed.items():
    i = (raw.ticker == t) & (raw.date == d)
    assert i.any(), (t, d)
    raw.loc[i, ["timing", "source", "confirmed"]] = [tm, src, True]
# 未确认的未来日期: 标注为 yfinance 预估
fut = raw.reported_eps.isna() & ~raw.confirmed
raw.loc[fut, "source"] = "yfinance(estimate, unconfirmed)"

out = raw[["ticker", "date", "timing", "source", "confirmed"]].sort_values(["ticker", "date"]).reset_index(drop=True)
out.to_csv(OUT_DATA / "earnings_dates.csv", index=False)

# 覆盖统计（2018 至今 + 未来）
hist = out[out.date <= "2026-09-27"]
summ = out.groupby("ticker").agg(n_total=("date", "size"), first=("date", "min"), last_reported=("date", lambda s: s[s <= "2026-09-27"].max()),
                                 next_date=("date", lambda s: s[s > "2026-09-27"].min()))
summ["n_since_2018"] = hist[hist.date >= "2018-01-01"].groupby("ticker").size()
summ["next_confirmed"] = out[out.date > "2026-09-27"].groupby("ticker").confirmed.first()
summ["timing_unknown"] = out.groupby("ticker").apply(lambda g: (g.timing == "unknown").sum())
summ.to_csv(OUT_RES / "earnings_coverage.csv")
print(summ.to_markdown())
print("\nTSM shifted rows:", int(shift.sum()))
print(out[out.timing == "unknown"])
