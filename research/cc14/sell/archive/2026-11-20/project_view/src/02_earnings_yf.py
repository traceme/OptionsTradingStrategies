"""step 3a: yfinance get_earnings_dates(limit=40) 带重试，输出原始结果供人工/WebSearch 补齐。

OPT-04（2026-09-28）：目标已存在时拒绝覆盖（退出码 3，发生在任何请求之前），加 --force 才覆盖；
--out-dir 把输出写到别处（相对路径按项目根目录解析），例如 data/forward/<日期>/earnings。
"""
import time, sys, argparse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from io_guard import guard_outputs, resolve
ROOT = str(Path(__file__).resolve().parents[1])
_ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
_ap.add_argument("--out-dir", default=None, help="输出目录（默认 research/phaseA/，已冻结）")
_ap.add_argument("--force", action="store_true", help="目标已存在时仍覆盖")
_args = _ap.parse_args()
OUT = resolve(_args.out_dir) or Path(ROOT) / "research" / "phaseA"
guard_outputs([OUT / "earnings_yf_raw.csv"], _args.force, __file__)
OUT.mkdir(parents=True, exist_ok=True)
import pandas as pd, yfinance as yf  # 在保护之后导入
TICKERS = ["NVDA","GOOGL","TSM","MU","INTC","CRWV","NBIS","LITE","CBRS"]
rows = []
for t in TICKERS:
    df = None
    for i in range(3):
        try:
            df = yf.Ticker(t).get_earnings_dates(limit=40)
            if df is not None and len(df): break
        except Exception as e:
            print(t, "attempt", i, "err", repr(e)[:150], file=sys.stderr)
        time.sleep(5)
    if df is None or not len(df):
        print(t, "FAILED"); continue
    df = df.reset_index()
    dcol = df.columns[0]
    for _, r in df.iterrows():
        ts = pd.Timestamp(r[dcol])
        # yfinance 返回美东时间戳；小时<12 视为 BMO，>=16 视为 AMC
        hr = ts.hour
        timing = "BMO" if hr < 12 else ("AMC" if hr >= 15 else "unknown")
        rows.append(dict(ticker=t, datetime_et=ts.strftime("%Y-%m-%d %H:%M"), date=ts.strftime("%Y-%m-%d"),
                         timing=timing, eps_estimate=r.get("EPS Estimate"), reported_eps=r.get("Reported EPS")))
out = pd.DataFrame(rows).sort_values(["ticker","date"])
out.to_csv(OUT / "earnings_yf_raw.csv", index=False)
print(out.groupby("ticker").agg(n=("date","size"), first=("date","min"), last=("date","max")).to_markdown())
print(out.to_string())
