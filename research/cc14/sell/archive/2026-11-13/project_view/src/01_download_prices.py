"""Phase A 数据层 step 1: 下载复权日线，输出宽表 CSV + 长表 parquet + 质量检查。

OPT-04（2026-09-28）：目标文件已存在时拒绝覆盖（退出码 3，发生在任何下载之前），加 --force 才覆盖。
v4 用的价格文件已冻结（research/manifests/inputs_2026-09-28.json）；auto_adjust=True 每次除息都会改写整段复权历史，
所以日常更新写到 data/forward/<日期>/prices/，不要覆盖 data/。相对路径按项目根目录解析。
用法：python3 -W ignore src/01_download_prices.py --out-dir data/forward/<日期>/prices [--end YYYY-MM-DD]
"""
import sys, json, argparse, datetime as _dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from io_guard import guard_outputs, resolve, last_session_date

ROOT = str(Path(__file__).resolve().parents[1])
_ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
_ap.add_argument("--out-dir", default=None, help="所有输出写到这里（默认 data/ 与 research/phaseA/，已冻结）")
_ap.add_argument("--end", default=None, help="yfinance end（不含）；默认 = 最近已收盘交易日 + 1 天，不取盘中未完成的日线")
_ap.add_argument("--force", action="store_true", help="目标已存在时仍覆盖")
_args = _ap.parse_args()
OUT_DATA = resolve(_args.out_dir) or Path(ROOT) / "data"
OUT_QC = resolve(_args.out_dir) or Path(ROOT) / "research" / "phaseA"
guard_outputs([OUT_DATA / "prices_ohlcv.parquet", *(OUT_DATA / f"prices_{c}.csv" for c in ("close", "high", "low")),
               OUT_QC / "price_data_qc.csv"], _args.force, __file__)
OUT_DATA.mkdir(parents=True, exist_ok=True)
OUT_QC.mkdir(parents=True, exist_ok=True)

import pandas as pd, numpy as np, yfinance as yf  # 在保护之后导入：被拒绝的运行不发任何请求

TICKERS = ["NVDA","GOOGL","TSM","MU","INTC","CRWV","NBIS","LITE","CBRS","HBM","SOXX","SMH","QQQ","SPY"]
START, END = "2015-01-01", (_args.end or (_dt.date.fromisoformat(last_session_date()) + _dt.timedelta(days=1)).isoformat())
print(f"[01] {START} -> {END} (exclusive) into {OUT_DATA}", file=sys.stderr)

import time
def fetch(t):
    """先 download()，失败则 Ticker.history(start,end)（SOXX 在 download()/period=max 下报 NoneType，仅 start+end 可用）。"""
    for i in range(3):
        try:
            df = yf.download(t, start=START, end=END, auto_adjust=True, progress=False)
            if len(df):
                df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
                return df
        except Exception as e:
            print(t, "download err", e, file=sys.stderr)
        try:
            df = yf.Ticker(t).history(start=START, end=END, auto_adjust=True)
            if len(df):
                return df
        except Exception as e:
            print(t, "history err", e, file=sys.stderr)
        time.sleep(3)
    raise RuntimeError(f"{t} download failed")

frames = []
for t in TICKERS:
    df = fetch(t).copy()
    df.index = pd.to_datetime(df.index).tz_localize(None) if df.index.tz is not None else pd.to_datetime(df.index)
    df = df.dropna(how="all")
    df["ticker"] = t
    df.index.name = "date"
    frames.append(df.reset_index())
long = pd.concat(frames, ignore_index=True)
long["date"] = pd.to_datetime(long["date"]).dt.tz_localize(None)
long = long[["date","ticker","Open","High","Low","Close","Volume"]].rename(columns=str.lower)
long = long.sort_values(["ticker","date"]).reset_index(drop=True)
long.to_parquet(OUT_DATA / "prices_ohlcv.parquet", index=False)

for col in ["close","high","low"]:
    wide = long.pivot(index="date", columns="ticker", values=col)[TICKERS]
    wide.index = wide.index.strftime("%Y-%m-%d")
    wide.to_csv(OUT_DATA / f"prices_{col}.csv", float_format="%.6f")

# ---- 质量检查 ----
close = long.pivot(index="date", columns="ticker", values="close")[TICKERS]
spy_days = close["SPY"].dropna().index
rows = []
for t in TICKERS:
    s = close[t].dropna()
    first, last = s.index.min(), s.index.max()
    expected = spy_days[(spy_days>=first)&(spy_days<=last)]
    missing = expected.difference(s.index)
    r = s.pct_change().dropna()
    big = r[r.abs()>0.5]
    rows.append(dict(ticker=t, first_date=first.date().isoformat(), last_date=last.date().isoformat(),
                     rows=len(s), missing_vs_spy=len(missing),
                     missing_dates=";".join(d.date().isoformat() for d in missing[:10]),
                     zero_volume_days=int((long[(long.ticker==t)].volume==0).sum()),
                     abs_ret_gt50pct=";".join(f"{d.date()}:{v:+.2f}" for d,v in big.items())))
qc = pd.DataFrame(rows)
qc.to_csv(OUT_QC / "price_data_qc.csv", index=False)
print(qc.to_markdown(index=False))

# NVDA 拆股连续性: 2024-06-07 vs 2024-06-10 复权收盘
n = close["NVDA"]
w = n.loc["2024-06-05":"2024-06-12"]
print("\nNVDA around 2024-06-10 split (adjusted close):")
print(w.to_string())
print("NVDA 06-07 -> 06-10 return: %.4f" % (n.loc["2024-06-10"]/n.loc["2024-06-07"]-1))

# NBIS 起点 & 停牌区间
nb = close["NBIS"].dropna()
print("\nNBIS first:", nb.index.min().date(), "rows:", len(nb))
gaps = nb.index.to_series().diff().dt.days
print("NBIS largest gaps (days):")
print(gaps.sort_values(ascending=False).head(3).to_string())
print("NBIS 2024-10-18..2024-10-23:")
print(nb.loc["2024-10-15":"2024-10-25"].to_string())
