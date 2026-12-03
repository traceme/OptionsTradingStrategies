"""step 4: 市值 + 市值代理权重（线性于市值、单只上限30%、超出部分按市值比例分给未封顶者、合计100%）。

2026-09-28 修订（OPT-08，见 research/phaseA/E_valuation_methods.md 修订记录）：
- 股数列 shares_outstanding 改名 shares_primary_class：yfinance sharesOutstanding 对多类股名字只给主类
  （2026-09-27 抓取：GOOGL 只含 A 类、CBRS 只含 A 类，CRWV/NBIS 同类问题），不是总股本。
- 新增 implied_shares = market_cap_usd / price（与市值同源，= 全部股类合计），偏差 > 5% 打印警告。
- 市值代理权重改写到 data/portfolio_weights_mcap.csv。data/portfolio_weights.csv 现在是 13F 权重
  （用户 2026-09-27 决定），不由本脚本生成；旧版会把它覆盖回市值权重。
- 检查现有 CSV 用 src/check_market_caps.py。

OPT-04（2026-09-28）：目标已存在时拒绝覆盖（退出码 3，发生在任何请求之前），加 --force 才覆盖；
--out-dir 把两个输出写到别处（相对路径按项目根目录解析），例如 data/forward/<日期>/market_caps。
"""
import time, sys, argparse, datetime as dt
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from io_guard import guard_outputs, resolve
_ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
_ap.add_argument("--out-dir", default=None, help="输出目录（默认 data/，已冻结）")
_ap.add_argument("--force", action="store_true", help="目标已存在时仍覆盖")
_args = _ap.parse_args()
OUT = resolve(_args.out_dir) or ROOT / "data"
guard_outputs([OUT / "market_caps.csv", OUT / "portfolio_weights_mcap.csv"], _args.force, __file__)
OUT.mkdir(parents=True, exist_ok=True)
import pandas as pd, yfinance as yf  # 在保护之后导入：被拒绝的运行不发任何请求
HOLDINGS = ["NVDA","GOOGL","TSM","MU","INTC","CRWV","NBIS","LITE","CBRS","HBM"]
SHARES_WARN = 0.05
rows = []
for t in HOLDINGS:
    mc = px = sh = None; src = "yfinance.info"
    for i in range(3):
        try:
            info = yf.Ticker(t).info
            mc, px, sh = info.get("marketCap"), info.get("regularMarketPrice") or info.get("currentPrice"), info.get("sharesOutstanding")
            if mc: break
        except Exception as e:
            print(t, "info err", repr(e)[:120], file=sys.stderr)
        time.sleep(3)
    implied = mc / px if (mc and px) else None
    if implied and sh and abs(implied / sh - 1) > SHARES_WARN:
        print(f"WARN {t}: implied_shares {implied:,.0f} = shares_primary_class {sh:,.0f} ×{implied/sh:.2f}"
              f"（多类股或股数口径不一致；估值用 implied_shares 或一手资料股本桥）", file=sys.stderr)
    rows.append(dict(ticker=t, market_cap_usd=mc, price=px, shares_primary_class=sh,
                     implied_shares=round(implied) if implied else None, source=src,
                     as_of=dt.date.today().isoformat()))
mc = pd.DataFrame(rows)
mc.to_csv(OUT / "market_caps.csv", index=False)
print(mc.to_markdown(index=False))

def cap_weights(caps: pd.Series, cap=0.30):
    w = caps / caps.sum()
    capped = pd.Series(False, index=w.index)
    while True:
        over = (w > cap + 1e-12) & ~capped
        if not over.any(): break
        capped |= over
        w[capped] = cap
        free = ~capped
        w[free] = caps[free] / caps[free].sum() * (1 - cap * capped.sum())
    return w
caps = mc.set_index("ticker")["market_cap_usd"].astype(float)
w = cap_weights(caps)
out = pd.DataFrame({"ticker": w.index, "market_cap_usd": caps.values, "raw_weight": (caps/caps.sum()).values,
                    "weight": w.values, "capped_at_30pct": (w.values >= 0.30 - 1e-9)})
out.to_csv(OUT / "portfolio_weights_mcap.csv", index=False)  # 不写 portfolio_weights.csv（13F）
print(out.to_markdown(index=False, floatfmt=".4f"))
print("sum:", out.weight.sum())
