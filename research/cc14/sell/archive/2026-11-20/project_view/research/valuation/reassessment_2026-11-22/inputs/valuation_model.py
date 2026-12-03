"""cc14-sell：估值判定（research/cc14/sell/SPEC.md §2）。

V1 本股历史、V2 同业回归、V3 反向 DCF、V4 一致预期目标价、V5 拉伸，与综合判定、合理价区间、对照。
对象：SPEC v0.2 的 18 只（十四只 + TSM NVDA GOOGL CRWV）；V2 的回归样本为 29 只（18 只 + 同业池其余 11 只）。
时点 2026-10-02 收盘。研究用途，不下单。

口径（research/cc14/sell/fund/FUND.md §4.3）：V1–V3 的倍数用主上市地价格口径（snapshot 的 _local 列）。只有 TSM 与主列不同：
TSM 用 2330.TW 台股价（不含 ADR 溢价），V1 历史全部用新台币（普通股数 × 台股收盘，财务数字为新台币）。V2、V3 的隐含价因此是
“台股价折成每 ADS 美元”的口径，与 price_val（= price_local_usd_per_unit）比较，记在 composite.csv 的 fair_*_val；
composite.csv 的 fair_low/fair_high/fair_mid 是报价口径（TSM 按 10-02 ADR 溢价换回 ADS，其余与 fair_*_val 相同），
供期权行权价比较。V4（目标价为 ADS 美元）与 V5（ADS 价格）仍用 ADS。

输入（只读）
  data/cc14/valuation/snapshot.csv、fundamentals_long.csv     src/cc14/sell/fundamentals.py 的产出（10-02 时点）
  data/cc14/refresh/<ASOF>/prices_daily.csv 等            src/cc14/sell/data.py 加载（刷新目录）
  data/cc14/valuation/tsm_local_daily.csv、splits.csv         TSM 台股价与汇率；拆股表（V1 的历史股数换算）
  research/valuation/<代码>_估值分析_<日期>.md 与 <代码小写>_<日期>/outputs/valuation_summary.json
                                                              另一会话的估值报告（只读对照；本期有 NBIS、NVDA）
  research/cc14/sell/valuation/raw/yf_TNX/<UTC>/              本脚本抓取的 ^TNX（10 年期美债收益率，V3 的 r）
  research/valuation/nbis_2026-09-28/inputs/macro/FRED_DGS10.csv   另一会话存档的 FRED 10 年期（只读，用于核对 ^TNX）

产出（research/cc14/sell/valuation/）
  lenses.csv            每只 V1–V5 的数值、阈值与判定
  composite.csv         综合判定、合理价区间、高估幅度、稳健性，与用户 09-28 结论、另一会话报告的对照
  peer_regression.csv   V2：29 只的回归变量、拟合、残差与诊断（主规格与备选规格）
  peer_regression_coef.csv  V2：各规格的系数、标准误（OLS 与 HC3）、R²
  reverse_dcf.csv       V3：每只的全部假设与结果
  reverse_dcf_sensitivity.csv  V3：WACC × 终值增长 × 稳态利润率的 g* 网格，及一致预期衰减半衰期的 DCF 价
  reverse_dcf_tornado.csv  V3：单因素敏感性（每次只改一个假设）的 g* 与一致预期 DCF 价，及每只区间最宽的假设
  near_threshold.csv    临界检查：距阈值小于容差的条件、翻转后的视角判定与综合结论（基准，及综合被某改法改变时该改法下）
  v3_vs_other_session.csv  与另一会话对照：单独替换 WACC、衰减半衰期、稳态利润率后的一致预期 DCF 价及方向
  v1_history.csv        V1：每只每周的时点一致 EV/Sales 与 P/E（审计用）
  VALUATION.md          报告（文字由数据生成）
  run_manifest.json     输入与代码 sha256、参数、时间

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/valuation.py [--fetch-rate]
  --fetch-rate：抓取 ^TNX 到新的存档目录（已有完整存档时不再抓）。不带参数：只用已有存档计算。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common  # noqa: E402
from cc14 import calc as cc14_calc  # noqa: E402
from cc14.sell import data as SD  # noqa: E402
from cc14.sell import fundamentals as F  # noqa: E402

ASOF = SD.ASOF
ASOF_D, ASOF_S = str(ASOF.date()), SD.d()
TARGETS = list(SD.TICKERS18)                      # SPEC v0.2：18 只研究对象
PEERS = list(F.PEERS)                             # 同业池其余 11 只（cc14 同业池去掉 TSM NVDA GOOGL CRWV）
POOL = TARGETS + PEERS                            # V2 的 29 只
VAL = ROOT / "data" / "cc14" / "valuation"
OUT = ROOT / "research" / "cc14" / "sell" / "valuation"
RAW_TNX = OUT / "raw" / "yf_TNX"
OTHER_DIR = ROOT / "research" / "valuation"
TSM_LOCAL = VAL / "tsm_local_daily.csv"
SPLITS = VAL / "splits.csv"
LOCAL_PRICE_TICKERS = {"TSM"}                     # V1 历史用主上市地价格（tsm_local_daily.csv）的名字
FRED_DGS10 = ROOT / "research" / "valuation" / "nbis_2026-09-28" / "inputs" / "macro" / "FRED_DGS10.csv"
YF_NOTE = ("yfinance 库默认会话：yfinance 1.x 用 curl_cffi 以 Chrome 浏览器指纹（impersonate='chrome'）访问 Yahoo 非官方接口，"
           "本项目没有另设 User-Agent，与 src/cc14/data/fetch_prices.py、src/cc14/sell/refresh.py 的既有用法相同；"
           "是否符合数据源规定待法务确认")

# 用户 2026-09-28 的估值结论（CLAUDE.md 用户决定登记表最后一行；research/STRATEGY_CC_OVERVALUED.md §2.1）。
# 口径：g = 现价（09-25）÷ 基准合理价 − 1；g ≥ 15% 高估，g ≤ −15% 低估，其余合理；用户没有给出合理价数值。覆盖最早的十只。
USER_0928 = {"INTC": "高估", "NBIS": "高估", "LITE": "高估", "CBRS": "高估",
             "TSM": "合理", "GOOGL": "合理", "MU": "合理", "HBM": "合理",
             "NVDA": "低估", "CRWV": "低估"}
USER_0928_PRICE_DATE = pd.Timestamp("2026-09-25")
USER_BAND = 0.15
USER_SOURCE = "CLAUDE.md 用户决定登记表（2026-09-28）；research/STRATEGY_CC_OVERVALUED.md §2.1"

# ------------------------------------------------------------------ 参数（SPEC §2；规格未写明的取值在 VALUATION.md 与清单里写明）
P = {
    # V1
    "v1_years": 5, "v1_pct_hi": 80.0, "v1_over_median": 0.50, "v1_freq": "W-FRI",
    "v1_min_points": 104,            # 至少约两年周度样本，不足记"无"（规格：数据不足的项记无）
    "v1_stale_q_days": 200,          # 季度 TTM 期末距取样日不超过 200 天
    "v1_stale_fy_days": 460,         # 只有全年数（HBM 2025 年前）时期末距取样日不超过 460 天
    "v1_pe_min_pos_share": 0.5,      # P/E 只在历史样本中至少一半为正盈利时参与
    # V2
    "v2_hi": 0.30, "v2_lo": -0.30,
    "v2_growth_transform": "ln(1+g)",
    "v2_margin_candidates": ["op_margin_ttm", "gross_margin_ttm"],   # 按调整 R² 取高者；相同取前者
    "v2_weak_adj_r2": 0.10,          # 调整 R² 低于此值时，报告注明回归解释力弱（V2 近似于与 29 只的平均水平比较）
    # 临界检查（只作说明，不改判定）：某一条件的数值距阈值小于下列容差时，把该条件翻转，重算该视角与综合结论
    "near_v1_pct": 2.0,              # V1 分位距 80 不足 2 个分位点
    "near_v1_vs": 0.05,              # V1 相对中位数距 +50% 不足 0.05
    "near_v2": 0.02,                 # V2 残差距 ±0.30 不足 0.02
    "near_v3_abs": 0.01,             # V3 g* 距 25% 不足 0.01
    "near_v3_mult": 0.05,            # V3 g* ÷ 一致预期增速距 1.5 不足 0.05
    "near_v4_rel": 0.03,             # V4 现价 ÷ 目标价距 1.0 或 0.85 的相对差不足 3%
    "near_v5_ratio": 0.03,           # V5 现价 ÷ 200 日均线距 1.40 不足 0.03
    "near_v5_ret": 0.10,             # V5 252 日涨幅距 100% 不足 0.10
    # V3
    "v3_years": 10, "v3_gT": 0.03, "v3_erp": 0.05, "v3_wacc_floor": 0.09,
    "v3_g_abs": 0.25, "v3_g_mult": 1.5, "v3_peer_pct": 75.0,
    "v3_fade_half_life": 1.0,        # 一致预期期限之后，超额增速（相对终值增长）每年减半
    "v3_fade_step": 1.0 / 52.0,
    "v3_g_bounds": (-0.5, 5.0),
    "v3_grid_wacc_pp": [-0.02, -0.01, 0.0, 0.01, 0.02],
    "v3_grid_gT": [0.02, 0.03, 0.04],
    "v3_grid_margin_mult": [0.75, 1.0, 1.25],
    "v3_grid_half_life": [0.5, 1.0, 2.0],
    # V4
    "v4_cheap": 0.85,
    # V5
    "v5_sma": 200, "v5_mult": 1.4, "v5_ret_sessions": 252, "v5_ret": 1.0,
    # β（与 cc14 同法）
    "beta_weeks": common.BETA_WEEKS, "beta_min_weeks": common.BETA_MIN_WEEKS, "beta_clip": list(common.BETA_CLIP),
    "beta_peers": list(cc14_calc.BETA_PEERS),
}

EXP, NEU, CHP, NA = "贵", "中性", "便宜", "无"


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


# ================================================================== r：10 年期美债（^TNX）
def fetch_rate() -> Path:
    """^TNX 日线到新存档目录（已有完整存档时不再抓）。"""
    have = latest_tnx_dir()
    if have is not None:
        print(f"已有存档 {rel(have)}，不再抓取")
        return have
    import yfinance as yf
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    d = RAW_TNX / stamp
    d.mkdir(parents=True, exist_ok=False)
    t0 = now_utc()
    h = yf.Ticker("^TNX").history(start=str((ASOF - pd.Timedelta(days=62)).date()), end=str((ASOF + pd.Timedelta(days=2)).date()),
                                  auto_adjust=False)
    h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
    h.index.name = "date"
    h.to_csv(d / "TNX.csv")
    man = {"schema": "cc14-sell-valuation-tnx/1", "source": "Yahoo Finance 非官方接口，经 yfinance 库，代码 ^TNX（CBOE 10 年期美债收益率指数，单位为百分比）",
           "yfinance_version": yf.__version__, "http_client_note": YF_NOTE, "retrieved_at_utc": t0, "finished_at_utc": now_utc(),
           "files": {"TNX.csv": sha256(d / "TNX.csv")}, "complete": True}
    (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已存档 {rel(d)}")
    return d


def latest_tnx_dir() -> Path | None:
    """最新的完整存档，且须覆盖 ASOF（末行日期 = ASOF）；10-02 那一期的存档不会被 10-09 那一期误用。"""
    if not RAW_TNX.exists():
        return None
    ds = sorted(p for p in RAW_TNX.iterdir() if p.is_dir() and (p / "_manifest.json").exists())
    for p in reversed(ds):
        try:
            if not json.loads((p / "_manifest.json").read_text(encoding="utf-8")).get("complete"):
                continue
            last = pd.read_csv(p / "TNX.csv", parse_dates=["date"]).dropna(subset=["Close"]).date.max()
            if last == ASOF:
                return p
        except Exception:
            continue
    return None


def rate10y(asof=ASOF) -> dict:
    """asof（含）之前最近一个 ^TNX 收盘（百分比 → 小数，按年复利口径直接使用）；附与 FRED DGS10 的核对。"""
    d = latest_tnx_dir()
    if d is None:
        raise SystemExit("没有 ^TNX 存档；先运行 --fetch-rate")
    h = pd.read_csv(d / "TNX.csv", parse_dates=["date"]).set_index("date")["Close"].dropna()
    h = h[h.index <= pd.Timestamp(asof)]
    out = {"r": float(h.iloc[-1]) / 100.0, "date": str(h.index[-1].date()), "source": f"yfinance ^TNX 收盘（{rel(d / 'TNX.csv')}）",
           "archive": rel(d)}
    # 核对：FRED DGS10（另一会话存档，只读）与 ^TNX 的重叠日
    try:
        f = pd.read_csv(FRED_DGS10)
        f.columns = ["date", "dgs10"]
        f["date"] = pd.to_datetime(f["date"])
        f["dgs10"] = pd.to_numeric(f["dgs10"], errors="coerce")
        m = f.dropna().merge(h.rename("tnx").reset_index(), on="date")
        if len(m):
            diff = (m["tnx"] - m["dgs10"]).abs()
            out.update(fred_overlap_days=int(len(m)), fred_max_abs_diff_pp=float(diff.max()),
                       fred_last_overlap=str(m["date"].max().date()))
    except FileNotFoundError:
        pass
    return out


# ================================================================== 输入
def load_snapshot() -> pd.DataFrame:
    s = pd.read_csv(VAL / "snapshot.csv", parse_dates=["ttm_end", "fy0_end", "bs_end"])
    if not (s["asof"].astype(str) == str(ASOF.date())).all():
        raise SystemExit(f"snapshot.csv 不是 {ASOF.date()} 时点；先重跑 fundamentals.py")
    return s.set_index("ticker")


def load_long() -> pd.DataFrame:
    return pd.read_csv(VAL / "fundamentals_long.csv", parse_dates=["start", "end", "filed"])


# ================================================================== V1：本股历史
def _latest_flow_val(sub: pd.DataFrame, item: str, d, periods=("Q", "FY")) -> tuple[float, str]:
    g = sub[(sub["item"] == item) & (sub["period"].isin(periods)) & (sub["filed"] <= d)]
    if g.empty:
        return np.nan, ""
    g = g.sort_values(["end", "filed"])
    r = g.iloc[-1]
    return float(r["val"]), f"{item}（{r['period']}，期末 {r['end'].date()}）"


def _latest_flow_row(sub: pd.DataFrame, item: str, d, periods=("Q", "FY")) -> pd.Series | None:
    g = sub[(sub["item"] == item) & (sub["period"].isin(periods)) & (sub["filed"] <= d)]
    if g.empty:
        return None
    return g.sort_values(["end", "filed"]).iloc[-1]


def shares_asof(sub: pd.DataFrame, d) -> tuple[float, str, object]:
    """d 时点可见的股数：封面流通股数（期末距 d ≤ 200 天）→ 最近一期加权稀释 → 基本。返回（股数、口径、申报日）。

    股数是申报当时的股本口径；乘价格前须按申报日之后、取样日之前的拆股换算（v1_history 里用 fundamentals.split_factor）。"""
    g = sub[(sub["item"] == "shares_outstanding_cover") & (sub["filed"] <= d)].sort_values(["end", "filed"])
    if not g.empty and (pd.Timestamp(d) - g.iloc[-1]["end"]).days <= 200:
        return float(g.iloc[-1]["val"]), "封面流通股数", g.iloc[-1]["filed"]
    for item, lab in (("diluted_shares", "加权稀释股数"), ("basic_shares", "加权基本股数")):
        r = _latest_flow_row(sub, item, d)
        if r is not None and pd.notna(r["val"]) and r["val"] > 0:
            return float(r["val"]), lab, r["filed"]
    return np.nan, "无", None


def fundamentals_asof(sub: pd.DataFrame, t: str, d, min_filed=None) -> dict:
    """d 时点可见（filed ≤ d）的 TTM 营收、TTM 净利润、股数与 EV 的非股权部分。"""
    rv = F.ttm_asof(sub, t, "revenue", d, min_filed=min_filed)
    ni = F.ttm_asof(sub, t, "net_income", d, min_filed=min_filed)
    out = {"rev": rv["val"], "rev_end": rv["end"], "rev_method": rv["method"], "rev_stale": rv["stale_days"],
           "ni": ni["val"] if ni["end"] == rv["end"] else np.nan}
    sh, ssrc, sfiled = shares_asof(sub, d)
    out.update(shares=sh, shares_src=ssrc, shares_filed=sfiled)
    g = sub[(sub["item"] == "cash") & (sub["period"] == "I") & (sub["filed"] <= d)]
    if min_filed is not None:
        g = g[g["filed"] >= pd.Timestamp(min_filed)]
    if g.empty:
        out.update(bs_end=None, debt=np.nan, cash=np.nan, sti=np.nan, nci=np.nan)
        return out
    e = g["end"].max()
    z = lambda x: 0.0 if pd.isna(x) else float(x)  # noqa: E731
    out.update(bs_end=e, debt=float(F.debt_asof(sub, t, d, e)["val"]),
               cash=z(F.instant_asof(sub, t, "cash", d, e)["val"]),
               sti=z(F.instant_asof(sub, t, "st_investments", d, e)["val"]),
               nci=z(F.instant_asof(sub, t, "nci", d, e)["val"]))
    return out


def v1_history(long: pd.DataFrame, t: str) -> pd.DataFrame:
    """每周（W-FRI，最后一个交易日收盘）一行：时点一致的 EV/Sales（TTM）与 P/E（TTM）。

    价格用当日实际成交价 close_raw；股数、营收、净利润、债务与现金只用 filed ≤ 当日的版本。
    股数按申报日之后、取样日（含）之前的拆股换算到取样日的股本口径（fundamentals.split_factor；NVDA 2024-06-10、
    GOOGL 2022-07-18 等）。TSM 用新台币：价格取 2330.TW 收盘（tsm_local_daily.csv），股数为普通股（FUND §4.2）。
    窗口：10-02 往前 5 年，且不早于上市（first_valid_date）与结构断点（fundamentals.BREAKS；断点后只用断点后申报的数据）。
    基本面只在申报日变化，故只在申报日（与窗口起点）计算一次，周度样本沿用最近一次。
    """
    cur = F.CURRENCY.get(t, "USD")
    sub = long[(long["ticker"] == t) & (long["currency"].isin([cur, f"{cur}/share", "shares"]))]
    px = local_close(t)
    start = ASOF - pd.DateOffset(years=P["v1_years"])
    brk = F.BREAKS.get(t, (None, ""))[0]
    if brk is not None:
        start = max(start, pd.Timestamp(brk))
    start = max(start, SD.load_meta().loc[t, "first_valid_date"])
    px = px[(px.index >= start) & (px.index <= ASOF)]
    if px.empty:
        return pd.DataFrame()
    wk = px.resample(P["v1_freq"]).last().dropna()
    wk.index = [px.index[px.index <= i].max() for i in wk.index]       # 标为实际交易日
    wk = wk[~wk.index.duplicated(keep="last")]
    filed = sorted({f for f in sub["filed"] if start < f <= ASOF})
    change = [start] + filed
    cache = {}
    rows = []
    for d, p in wk.items():
        cd = max(c for c in change if c <= d)
        if cd not in cache:
            cache[cd] = fundamentals_asof(sub, t, cd, min_filed=brk)
        f = cache[cd]
        ok_rev = pd.notna(f["rev"]) and f["rev"] > 0 and f["rev_end"] is not None
        stale = (pd.Timestamp(d) - f["rev_end"]).days if ok_rev else None
        lim = P["v1_stale_fy_days"] if ok_rev and f["rev_method"].startswith("fy") else P["v1_stale_q_days"]
        valid = bool(ok_rev and stale <= lim and pd.notna(f["shares"]) and f["bs_end"] is not None)
        sf = F.split_factor(t, f["shares_filed"], d) if valid else np.nan
        mc = p * f["shares"] * sf if valid else np.nan
        ev = mc + f["debt"] - f["cash"] - f["sti"] + f["nci"] if valid else np.nan
        rows.append({"ticker": t, "date": d, "currency": cur, "price": p, "shares": f["shares"], "shares_src": f["shares_src"],
                     "shares_filed": f["shares_filed"], "split_factor": sf,
                     "ttm_end": f["rev_end"], "ttm_method": f["rev_method"], "ttm_revenue": f["rev"], "ttm_net_income": f["ni"],
                     "bs_end": f["bs_end"], "debt": f["debt"], "cash": f["cash"], "st_investments": f["sti"], "nci": f["nci"],
                     "mktcap": mc, "ev": ev, "valid": valid,
                     "ev_sales": ev / f["rev"] if valid else np.nan,
                     "pe": mc / f["ni"] if valid and pd.notna(f["ni"]) and f["ni"] > 0 else np.nan})
    return pd.DataFrame(rows)


def local_close(t: str) -> pd.Series:
    """V1 历史用的每日实际成交价：TSM 为 2330.TW 收盘（新台币），其余为刷新日线 close_raw。"""
    if t in LOCAL_PRICE_TICKERS:
        d = pd.read_csv(TSM_LOCAL, parse_dates=["date"]).set_index("date")["tw_close_twd"].dropna()
        return d[~d.index.duplicated(keep="last")].sort_index()
    return SD.load_prices("close_raw", [t])[t].dropna()


def pct_rank(hist: np.ndarray, x: float) -> float:
    """x 在历史样本中的分位（0–100，≤ x 的比例）。"""
    hist = np.asarray(hist, float)
    hist = hist[np.isfinite(hist)]
    return float(np.mean(hist <= x) * 100.0) if len(hist) else np.nan


def v1_metric(hist: np.ndarray, cur: float) -> dict:
    hist = np.asarray(hist, float)
    hist = hist[np.isfinite(hist)]
    if not np.isfinite(cur) or len(hist) < P["v1_min_points"]:
        return {"n": int(len(hist)), "cur": cur, "pct": np.nan, "median": np.nan, "vs_median": np.nan, "verdict": NA}
    med = float(np.median(hist))
    pct = pct_rank(hist, cur)
    vs = cur / med - 1.0
    hit = pct >= P["v1_pct_hi"] and vs >= P["v1_over_median"]
    return {"n": int(len(hist)), "cur": cur, "pct": pct, "median": med, "vs_median": vs, "verdict": EXP if hit else NEU}


def v1_combine(subs: list[str], either: bool = False) -> str:
    """EV/Sales 与 P/E 两项判定合成 V1：可判定的两项都“贵”才“贵”（either=True：任一项“贵”即“贵”）。"""
    avail = [x for x in subs if x != NA]
    if not avail:
        return NA
    f = any if either else all
    return EXP if f(a == EXP for a in avail) else NEU


def v1_judge(h: pd.DataFrame, snap_row: pd.Series) -> dict:
    """当前点用 snapshot（含封面日后的备考股数与现金），历史用时点一致的周度样本（不含 10-02 当周）。"""
    hist = h[(h["valid"]) & (h["date"] < ASOF)] if len(h) else h
    span = (hist["date"].max() - hist["date"].min()).days / 365.25 if len(hist) else 0.0
    es = v1_metric(hist["ev_sales"].values if len(hist) else [], float(snap_row["ev_sales_ttm_local"]))
    pe_cur = float(snap_row["pe_ttm_local"]) if pd.notna(snap_row["pe_ttm_local"]) else np.nan
    pos_share = float(hist["pe"].notna().mean()) if len(hist) else 0.0
    if np.isfinite(pe_cur) and pos_share >= P["v1_pe_min_pos_share"]:
        pe = v1_metric(hist["pe"].values, pe_cur)
    else:
        pe = {"n": int(hist["pe"].notna().sum()) if len(hist) else 0, "cur": pe_cur, "pct": np.nan, "median": np.nan,
              "vs_median": np.nan, "verdict": NA}
        if not np.isfinite(pe_cur):
            pe["why"] = "TTM 净利润 ≤ 0"
        else:
            pe["why"] = f"历史样本中正盈利占 {pos_share:.0%} < {P['v1_pe_min_pos_share']:.0%}"
    # FUND §5：TTM 净利润 ≥ 1.25 × 营业利润（> 0）时，营业外收益压低 P/E
    ni, oi = snap_row.get("ttm_net_income", np.nan), snap_row.get("ttm_op_income", np.nan)
    nonop = bool(pd.notna(ni) and pd.notna(oi) and oi > 0 and ni >= F.NET_OVER_OP_MIN * oi)
    v = v1_combine([es["verdict"], pe["verdict"]])                     # 主规则：可判定的两项都满足
    v_either = v1_combine([es["verdict"], pe["verdict"]], either=True)  # 稳健性：任一项满足
    # 方法核对：时点一致法在 10-02 的 EV/Sales 与 snapshot 之差
    cur_row = h[(h["date"] == ASOF) & (h["valid"])] if len(h) else h
    hist_method_now = float(cur_row["ev_sales"].iloc[0]) if len(cur_row) else np.nan
    return {"v1_span_years": span, "v1_evs_n": es["n"], "v1_evs_cur": es["cur"], "v1_evs_pct": es["pct"],
            "v1_evs_median": es["median"], "v1_evs_vs_median": es["vs_median"], "v1_evs_verdict": es["verdict"],
            "v1_pe_n": pe["n"], "v1_pe_cur": pe["cur"], "v1_pe_pct": pe["pct"], "v1_pe_median": pe["median"],
            "v1_pe_vs_median": pe["vs_median"], "v1_pe_verdict": pe["verdict"], "v1_pe_note": pe.get("why", ""),
            "v1_pe_pos_share": pos_share, "v1_pe_nonop_flag": nonop,
            "v1_ni_over_op": float(ni / oi) if pd.notna(ni) and pd.notna(oi) and oi > 0 else np.nan,
            "v1_evs_histmethod_now": hist_method_now,
            "v1_evs_histmethod_vs_snapshot": hist_method_now / es["cur"] - 1.0 if np.isfinite(hist_method_now) else np.nan,
            "v1_verdict": v, "v1_verdict_either": v_either}


# ================================================================== V2：同业回归
def ols(X: np.ndarray, y: np.ndarray, names: list[str]) -> dict:
    """带截距的 OLS：系数、OLS 与 HC3 标准误、R²、调整 R²、残差、杠杆、Cook 距离、外部学生化残差、留一预测残差。"""
    n = len(y)
    Xc = np.column_stack([np.ones(n), X])
    k = Xc.shape[1]
    XtX_inv = np.linalg.inv(Xc.T @ Xc)
    b = XtX_inv @ Xc.T @ y
    fit = Xc @ b
    e = y - fit
    sse = float(e @ e)
    sst = float(((y - y.mean()) ** 2).sum())
    s2 = sse / (n - k)
    h = np.einsum("ij,jk,ik->i", Xc, XtX_inv, Xc)
    se = np.sqrt(np.diag(XtX_inv) * s2)
    meat = (Xc * (e / (1 - h))[:, None] ** 2).T @ Xc
    se_hc3 = np.sqrt(np.diag(XtX_inv @ meat @ XtX_inv))
    cook = (e ** 2 / (k * s2)) * h / (1 - h) ** 2
    s2_i = (sse - e ** 2 / (1 - h)) / (n - k - 1)
    stud = e / np.sqrt(s2_i * (1 - h))
    loo = e / (1 - h)
    tval = b / se
    pval = 2 * stats.t.sf(np.abs(tval), n - k)
    r2 = 1 - sse / sst
    adj = 1 - (1 - r2) * (n - 1) / (n - k)
    sw = stats.shapiro(e) if n >= 3 else (np.nan, np.nan)
    corr = float(np.corrcoef(X[:, 0], X[:, 1])[0, 1]) if X.shape[1] == 2 else np.nan
    return {"names": ["const"] + names, "b": b, "se": se, "se_hc3": se_hc3, "t": tval, "p": pval, "fit": fit, "resid": e,
            "lev": h, "cook": cook, "stud": stud, "loo": loo, "r2": r2, "adj_r2": adj, "n": n, "k": k,
            "resid_sd": math.sqrt(s2), "shapiro_W": float(sw[0]), "shapiro_p": float(sw[1]), "x_corr": corr}


def v2_design(s: pd.DataFrame, margin: str, growth: str = "log", ev_col: str = "ev_ifc_local") -> tuple:
    d = s.loc[POOL].copy()
    y = np.log(d[ev_col] / d["rev_ntm"])
    g = d["ntm_rev_growth"]
    gx = np.log1p(g) if growth == "log" else g
    X = np.column_stack([gx.values, d[margin].values])
    ok = np.isfinite(y.values) & np.all(np.isfinite(X), axis=1)
    return d.index[ok], X[ok], y.values[ok], gx, y


def v2_run(s: pd.DataFrame) -> dict:
    specs = {}
    for m in P["v2_margin_candidates"]:
        idx, X, y, _, _ = v2_design(s, m)
        specs[m] = {"idx": idx, "X": X, "y": y, "res": ols(X, y, ["ln1p_ntm_growth", m])}
    order = P["v2_margin_candidates"]
    primary = max(order, key=lambda m: (round(specs[m]["res"]["adj_r2"], 12), -order.index(m)))
    alt = [m for m in order if m != primary][0]
    # 稳健性：增速不取对数（规格字面）、EV 用基本口径
    rob = {}
    for lab, kw in {"raw_growth": {"growth": "raw"}, "ev_basic": {"ev_col": "ev_local"}, "ev_quote": {"ev_col": "ev_ifc"}}.items():
        idx, X, y, _, _ = v2_design(s, primary, **kw)
        rob[lab] = {"idx": idx, "res": ols(X, y, ["ntm_growth" if lab == "raw_growth" else "ln1p_ntm_growth", primary])}
    return {"specs": specs, "primary": primary, "alt": alt, "rob": rob}


def implied_price_from_ev(ev_implied: float, row: pd.Series) -> float:
    """隐含 EV → 每股价：减去 EV 中的非股权部分（ev_ifc − mktcap_ifc，与价格口径无关），除以转股口径股数。

    隐含 EV 来自 _local 口径的倍数，所以结果是主上市地口径的每股（TSM：台股价折成每 ADS 美元）价，与 price_val 比较。"""
    return (ev_implied - (row["ev_ifc"] - row["mktcap_ifc"])) / row["shares_ifc"]


def v2_tables(s: pd.DataFrame, v2: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = []
    prim, alt = v2["primary"], v2["alt"]
    R = {k: v["res"] for k, v in v2["specs"].items()}
    idx = v2["specs"][prim]["idx"]
    for i, t in enumerate(idx):
        r = s.loc[t]
        res = R[prim]
        fit = float(res["fit"][i])
        ev_imp = math.exp(fit) * r["rev_ntm"]
        row = {"ticker": t, "group": "18 只" if t in TARGETS else "同业", "price": r["price"], "price_val": price_val(r),
               "ev_ifc_local": r["ev_ifc_local"], "rev_ntm": r["rev_ntm"], "ev_ntm_sales_ifc": r["ev_ifc_local"] / r["rev_ntm"],
               "y_ln_ev_ntm_sales": float(v2["specs"][prim]["y"][i]),
               "ntm_rev_growth": r["ntm_rev_growth"], "x_ln1p_growth": float(v2["specs"][prim]["X"][i, 0]),
               "op_margin_ttm": r["op_margin_ttm"], "gross_margin_ttm": r["gross_margin_ttm"],
               "primary_spec": prim, "fit": fit, "resid": float(res["resid"][i]),
               "leverage": float(res["lev"][i]), "cooks_d": float(res["cook"][i]),
               "student_resid_ext": float(res["stud"][i]), "loo_resid": float(res["loo"][i]),
               "implied_ev": ev_imp, "implied_price": implied_price_from_ev(ev_imp, r)}
        ia = list(v2["specs"][alt]["idx"]).index(t) if t in list(v2["specs"][alt]["idx"]) else None
        row[f"resid_alt_{alt}"] = float(R[alt]["resid"][ia]) if ia is not None else np.nan
        for lab, rb in v2["rob"].items():
            ib = list(rb["idx"]).index(t) if t in list(rb["idx"]) else None
            row[f"resid_rob_{lab}"] = float(rb["res"]["resid"][ib]) if ib is not None else np.nan
        row["verdict"] = verdict_v2(row["resid"])
        row["verdict_alt"] = verdict_v2(row[f"resid_alt_{alt}"])
        rows.append(row)
    reg = pd.DataFrame(rows)
    coef = []
    allres = {f"主规格：{prim}": R[prim], f"备选：{alt}": R[alt]}
    allres.update({f"稳健性：{lab}（{prim}）": rb["res"] for lab, rb in v2["rob"].items()})
    for lab, res in allres.items():
        for j, nm in enumerate(res["names"]):
            coef.append({"spec": lab, "term": nm, "coef": res["b"][j], "se_ols": res["se"][j], "se_hc3": res["se_hc3"][j],
                         "t_ols": res["t"][j], "p_ols": res["p"][j], "n": res["n"], "r2": res["r2"], "adj_r2": res["adj_r2"],
                         "resid_sd": res["resid_sd"], "shapiro_W": res["shapiro_W"], "shapiro_p": res["shapiro_p"],
                         "x_corr": res["x_corr"]})
    return reg, pd.DataFrame(coef)


def verdict_v2(resid: float) -> str:
    if not np.isfinite(resid):
        return NA
    if resid >= P["v2_hi"]:
        return EXP
    if resid <= P["v2_lo"]:
        return CHP
    return NEU


# ================================================================== V3：反向 DCF
def path_const(g: float, n: int) -> np.ndarray:
    """第 1..n 年营收相对第 0 年（TTM）的倍数，年增速恒为 g。"""
    return (1.0 + g) ** np.arange(1, n + 1)


def path_consensus(g_c: float, tau: float, g_last: float, gT: float, half_life: float, n: int,
                   step: float = P["v3_fade_step"]) -> np.ndarray:
    """一致预期路径：0..tau 年按一致预期复合增速 g_c（tau 时恰到 FY1 一致预期营收）；
    tau 之后年增速 γ(s) = gT + (g_last − gT)·2^(−(s − tau)/half_life)（g_last = FY1/FY0 − 1），按连续时间积分 ln(1+γ)。"""
    out = []
    for k in range(1, n + 1):
        if k <= tau:
            out.append((1.0 + g_c) ** k)
            continue
        lnR = tau * math.log1p(g_c)
        s = np.arange(tau, k, step) + step / 2
        ds = np.minimum(step, k - (s - step / 2))
        gam = gT + (g_last - gT) * np.power(2.0, -(s - tau) / half_life)
        lnR += float(np.sum(np.log1p(gam) * ds))
        out.append(math.exp(lnR))
    return np.array(out)


def dcf_ev(rev0: float, mult: np.ndarray, m: float, wacc: float, gT: float) -> float:
    """EV = Σ_{t=1..n} rev0·mult_t·m / (1+W)^t + 终值；终值 = FCF_n·(1+gT)/(W − gT) 折现 n 年。"""
    n = len(mult)
    fcf = rev0 * mult * m
    disc = (1.0 + wacc) ** np.arange(1, n + 1)
    tv = fcf[-1] * (1.0 + gT) / (wacc - gT)
    return float(np.sum(fcf / disc) + tv / disc[-1])


def solve_gstar(ev: float, rev0: float, m: float, wacc: float, gT: float, n: int,
                lo: float = P["v3_g_bounds"][0], hi: float = P["v3_g_bounds"][1]) -> tuple[float, str]:
    """使 dcf_ev(恒定 g) = ev 的 g*（二分）。m ≤ 0 时无解。"""
    if not (m > 0 and rev0 > 0 and ev > 0 and wacc > gT):
        return np.nan, "稳态利润率或营收或 EV 非正，无解"
    f = lambda g: dcf_ev(rev0, path_const(g, n), m, wacc, gT) - ev  # noqa: E731
    flo, fhi = f(lo), f(hi)
    if flo > 0:
        return lo, f"≤ {lo:.0%}（下界）"
    if fhi < 0:
        return hi, f"≥ {hi:.0%}（上界）"
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-10:
            break
    return (lo + hi) / 2, "二分收敛"


def beta_asof(t: str) -> dict:
    """cc14 同法：104 周 W-FRI 对数收益对 SPY 的 OLS 斜率；不足 52 周用同业（calc.BETA_PEERS）中位数；截到 [0.8, 2.0]。"""
    with SD.use_refresh():
        b = common.weekly_beta(t, ASOF, P["beta_weeks"])
        if b["n_weeks"] >= P["beta_min_weeks"] and np.isfinite(b["beta_raw"]):
            raw, src = b["beta_raw"], f"本股 {b['n_weeks']} 周对 SPY"
        else:
            pb = {p: common.weekly_beta(p, ASOF, P["beta_weeks"]) for p in P["beta_peers"] if p != t}
            vals = [v["beta_raw"] for v in pb.values() if v["n_weeks"] >= P["beta_min_weeks"] and np.isfinite(v["beta_raw"])]
            raw = float(np.median(vals))
            src = f"本股仅 {b['n_weeks']} 周，用 " + "、".join(f"{k} {v['beta_raw']:.2f}" for k, v in pb.items()) + " 的中位数"
    return {"beta_raw": float(raw), "beta_weeks": int(b["n_weeks"]), "beta_source": src,
            "beta": float(np.clip(raw, *P["beta_clip"]))}


def consensus_growth(r: pd.Series) -> dict:
    """一致预期营收复合增速：TTM → FY1（FY1 末 = FY0 末 + 1 年），按年数开方；附 FY1/FY0 − 1。"""
    fy1_end = r["fy0_end"] + pd.DateOffset(years=1)
    tau = (fy1_end - r["ttm_end"]).days / 365.25
    ok = pd.notna(r["rev_fy1"]) and r["ttm_revenue"] > 0 and tau > 0
    g_c = (r["rev_fy1"] / r["ttm_revenue"]) ** (1.0 / tau) - 1.0 if ok else np.nan
    return {"fy1_end": fy1_end, "tau_years": tau, "g_cons": g_c, "g_fy1_over_fy0": r["fy1_rev_growth"]}


def v3_run(s: pd.DataFrame, rate: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    peers_peak = s.loc[PEERS, "fcf_margin_peak"].astype(float)   # 同业池其余 11 只
    peer_p = float(np.nanpercentile(peers_peak.values, P["v3_peer_pct"]))
    rows, grid = [], []
    n, gT = P["v3_years"], P["v3_gT"]
    for t in TARGETS:
        r = s.loc[t]
        b = beta_asof(t)
        w_raw = rate["r"] + b["beta"] * P["v3_erp"]
        wacc = max(P["v3_wacc_floor"], w_raw)
        own = float(r["fcf_margin_peak"]) if pd.notna(r["fcf_margin_peak"]) else np.nan
        if np.isfinite(own) and own > 0:
            m = min(own, peer_p)
            msrc = "本股峰值" if own <= peer_p else f"同业 {P['v3_peer_pct']:.0f} 分位"
        else:
            m, msrc = peer_p, f"同业 {P['v3_peer_pct']:.0f} 分位；本股 2019 年以来 TTM FCF 利润率峰值不为正"
        rev0, ev = float(r["ttm_revenue"]), float(r["ev_ifc_local"])
        gs, how = solve_gstar(ev, rev0, m, wacc, gT, n)
        cg = consensus_growth(r)
        hist = float(r["hist_rev_cagr_best"]) if pd.notna(r["hist_rev_cagr_best"]) else np.nan
        hl = P["v3_fade_half_life"]
        if np.isfinite(cg["g_cons"]):
            g_last = cg["g_fy1_over_fy0"] if pd.notna(cg["g_fy1_over_fy0"]) else cg["g_cons"]
            mult_c = path_consensus(cg["g_cons"], cg["tau_years"], g_last, gT, hl, n)
            ev_c = dcf_ev(rev0, mult_c, m, wacc, gT)
            px_c = implied_price_from_ev(ev_c, r)
            cagr10_c = mult_c[-1] ** (1 / n) - 1
        else:
            g_last, ev_c, px_c, cagr10_c = np.nan, np.nan, np.nan, np.nan
        verdict, why = verdict_v3(gs, cg["g_cons"], how)
        g_ads, how_ads = solve_gstar(float(r["ev_ifc"]), rev0, m, wacc, gT, n)    # ADS 报价口径（只有 TSM 不同）
        rows.append({"ticker": t, "price": r["price"], "price_val": price_val(r), "ev_ifc_local": ev, "ev_ifc_quote": r["ev_ifc"],
                     "mktcap_ifc": r["mktcap_ifc"], "shares_ifc": r["shares_ifc"],
                     "g_star_quote_basis": g_ads, "verdict_quote_basis": verdict_v3(g_ads, cg["g_cons"], how_ads)[0],
                     "rev0_ttm": rev0, "ttm_end": r["ttm_end"].date(), "r_10y": rate["r"], "r_date": rate["date"],
                     "r_source": rate["source"], "beta_raw": b["beta_raw"], "beta_weeks": b["beta_weeks"],
                     "beta_source": b["beta_source"], "beta_used": b["beta"], "erp": P["v3_erp"],
                     "wacc_raw": w_raw, "wacc_floor": P["v3_wacc_floor"], "wacc": wacc, "years": n, "g_terminal": gT,
                     "fcf_margin_own_peak": own, "fcf_margin_own_peak_end": r["fcf_margin_peak_end"],
                     "fcf_margin_peer_pctl": peer_p, "fcf_margin_ss": m, "fcf_margin_source": msrc,
                     "fcf_margin_ttm": r["fcf_margin_ttm"],
                     "g_star": gs, "g_star_solver": how,
                     "g_cons": cg["g_cons"], "g_cons_tau_years": cg["tau_years"], "fy1_end": cg["fy1_end"].date(),
                     "rev_fy1": r["rev_fy1"], "g_fy1_over_fy0": cg["g_fy1_over_fy0"],
                     "g_hist": hist, "g_hist_span_years": r["hist_rev_cagr_best_span"],
                     "g_star_over_g_cons": gs / cg["g_cons"] if np.isfinite(gs) and cg["g_cons"] and cg["g_cons"] > 0 else np.nan,
                     "g_star_minus_hist": gs - hist if np.isfinite(gs) and np.isfinite(hist) else np.nan,
                     "fade_half_life": hl, "g_last_fade": g_last, "cons_path_cagr10": cagr10_c,
                     "rev_year10_cons": rev0 * mult_c[-1] if np.isfinite(cg["g_cons"]) else np.nan,
                     "ev_at_cons": ev_c, "price_at_cons": px_c,
                     "verdict": verdict, "verdict_rule": why})
        # 敏感性网格
        for dw in P["v3_grid_wacc_pp"]:
            for g_t in P["v3_grid_gT"]:
                for mm in P["v3_grid_margin_mult"]:
                    w2 = wacc + dw
                    g2, how2 = solve_gstar(ev, rev0, m * mm, w2, g_t, n)
                    v2_, _ = verdict_v3(g2, cg["g_cons"], how2)
                    grid.append({"ticker": t, "kind": "g_star", "wacc": w2, "wacc_offset": dw, "g_terminal": g_t,
                                 "margin_mult": mm, "fcf_margin": m * mm, "half_life": np.nan, "g_star": g2,
                                 "solver": how2, "verdict": v2_, "price_at_cons": np.nan})
        if np.isfinite(cg["g_cons"]):
            for hl2 in P["v3_grid_half_life"]:
                for dw in P["v3_grid_wacc_pp"]:
                    w2 = wacc + dw
                    mult2 = path_consensus(cg["g_cons"], cg["tau_years"], g_last, gT, hl2, n)
                    grid.append({"ticker": t, "kind": "price_at_cons", "wacc": w2, "wacc_offset": dw, "g_terminal": gT,
                                 "margin_mult": 1.0, "fcf_margin": m, "half_life": hl2, "g_star": np.nan, "solver": "",
                                 "verdict": "", "price_at_cons": implied_price_from_ev(dcf_ev(rev0, mult2, m, w2, gT), r)})
    return pd.DataFrame(rows), pd.DataFrame(grid)


def v3_price_cons(r: pd.Series, d: pd.Series, wacc: float | None = None, hl: float | None = None,
                  m: float | None = None, gT: float | None = None) -> float:
    """V3 一致预期 DCF 价，可单独替换一个假设（其余取 reverse_dcf.csv 的基准值）；gT 同时是衰减的终点。"""
    if not np.isfinite(d["g_cons"]):
        return np.nan
    w = float(d["wacc"]) if wacc is None else wacc
    h = float(d["fade_half_life"]) if hl is None else hl
    mm = float(d["fcf_margin_ss"]) if m is None else m
    g_t = float(d["g_terminal"]) if gT is None else gT
    mult = path_consensus(float(d["g_cons"]), float(d["g_cons_tau_years"]), float(d["g_last_fade"]), g_t, h, int(d["years"]))
    return implied_price_from_ev(dcf_ev(float(d["rev0_ttm"]), mult, mm, w, g_t), r)


def v3_tornado(s: pd.DataFrame, dcf: pd.DataFrame) -> pd.DataFrame:
    """单因素敏感性：每次只改一个假设（其余为基准），g* 与一致预期 DCF 价的高低两端；range = |高端值 − 低端值|。"""
    rows = []
    n = P["v3_years"]
    for d in dcf.itertuples():
        d = pd.Series(d._asdict())
        r = s.loc[d["ticker"]]
        w, m, gT = float(d["wacc"]), float(d["fcf_margin_ss"]), float(d["g_terminal"])
        lo_w, hi_w = min(P["v3_grid_wacc_pp"]), max(P["v3_grid_wacc_pp"])
        lo_g, hi_g = min(P["v3_grid_gT"]), max(P["v3_grid_gT"])
        lo_m, hi_m = min(P["v3_grid_margin_mult"]), max(P["v3_grid_margin_mult"])
        lo_h, hi_h = min(P["v3_grid_half_life"]), max(P["v3_grid_half_life"])
        dims = [("WACC", f"{lo_w * 100:+.0f}pp", f"{hi_w * 100:+.0f}pp", {"wacc": w + lo_w}, {"wacc": w + hi_w}),
                ("终值增长", f"{lo_g:.0%}", f"{hi_g:.0%}", {"gT": lo_g}, {"gT": hi_g}),
                ("稳态利润率", f"{lo_m:g}×", f"{hi_m:g}×", {"m": m * lo_m}, {"m": m * hi_m}),
                ("衰减半衰期", f"{lo_h:g} 年", f"{hi_h:g} 年", {"hl": lo_h}, {"hl": hi_h})]
        ev, rev0 = float(r["ev_ifc_local"]), float(d["rev0_ttm"])
        for nm, s_lo, s_hi, k_lo, k_hi in dims:
            if nm != "衰减半衰期":
                gs = [solve_gstar(ev, rev0, k.get("m", m), k.get("wacc", w), k.get("gT", gT), n)[0] for k in (k_lo, k_hi)]
                rows.append({"ticker": d["ticker"], "target": "g_star", "assumption": nm, "setting_low": s_lo, "setting_high": s_hi,
                             "base": d["g_star"], "value_at_low": gs[0], "value_at_high": gs[1], "range": abs(gs[1] - gs[0])})
            px = [v3_price_cons(r, d, **k) for k in (k_lo, k_hi)]
            rows.append({"ticker": d["ticker"], "target": "price_at_cons", "assumption": nm, "setting_low": s_lo, "setting_high": s_hi,
                         "base": d["price_at_cons"], "value_at_low": px[0], "value_at_high": px[1], "range": abs(px[1] - px[0])})
    T = pd.DataFrame(rows)
    T["largest"] = False
    for (_, _), g in T.groupby(["ticker", "target"]):
        if g["range"].notna().any():
            T.loc[g["range"].idxmax(), "largest"] = True
    return T


def other_fcf_margin(o: dict) -> float:
    """另一会话基础情景终值隐含的 FCF 利润率 = 终值 × (WACC − g) ÷ (末年营收 × (1 + g))（终值 = 第 T+1 年 FCFF ÷ (WACC − g)）。"""
    try:
        return float(o["base_tv"]) * (float(o["base_wacc"]) - float(o["base_g"])) / (float(o["base_rev_T"]) * (1 + float(o["base_g"])))
    except (TypeError, KeyError, ValueError, ZeroDivisionError):
        return np.nan


def v3_attribution(s: pd.DataFrame, dcf: pd.DataFrame, oth: dict) -> pd.DataFrame:
    """与另一会话对照：每次只把本项 V3 一致预期 DCF 价的一个假设换掉，看价格变多少、离另一会话的 DCF 概率加权更近还是更远。"""
    rows = []
    Di = dcf.set_index("ticker")
    for t in oth.get("_tickers", []):
        if t not in TARGETS or t not in oth:
            continue
        o, d, r = oth[t], Di.loc[t].copy(), s.loc[t]
        d["ticker"] = t
        base = float(d["price_at_cons"])
        ref = float(o["dcf_pw"])
        cands = [("基准", "", {}, ""),
                 ("WACC 换成另一会话的值", f"{float(d['wacc']):.2%} → {float(o['wacc']):.2%}", {"wacc": float(o["wacc"])}, "")]
        for hl in P["v3_grid_half_life"]:
            if not np.isclose(hl, float(d["fade_half_life"])):
                cands.append((f"衰减半衰期 {hl:g} 年", f"{float(d['fade_half_life']):g} 年 → {hl:g} 年", {"hl": hl}, ""))
        mt = float(d["fcf_margin_ttm"]) if pd.notna(d["fcf_margin_ttm"]) else np.nan
        if np.isfinite(mt) and mt > 0:
            cands.append(("稳态利润率换成本股 TTM FCF 利润率", f"{float(d['fcf_margin_ss']):.1%} → {mt:.1%}", {"m": mt}, ""))
        else:
            cands.append(("稳态利润率换成本股 TTM FCF 利润率", f"本股 TTM {mt:.1%}", None, "本股 TTM FCF 利润率不为正，不适用"))
        mo = other_fcf_margin(o)
        if np.isfinite(mo) and mo > 0:
            cands.append(("稳态利润率换成另一会话基础情景终值隐含的 FCF 利润率", f"{float(d['fcf_margin_ss']):.1%} → {mo:.1%}", {"m": mo}, ""))
        for nm, setting, kw, note in cands:
            v = v3_price_cons(r, d, **kw) if kw is not None else np.nan
            row = {"ticker": t, "counterfactual": nm, "setting": setting, "price_at_cons": v, "base": base,
                   "delta": v - base, "delta_pct": v / base - 1 if base else np.nan, "other_dcf_pw": ref,
                   "other_asof": o["asof"], "note": note}
            if nm == "基准" or not np.isfinite(v):
                row["toward_other"] = ""
            else:
                row["toward_other"] = "更近" if abs(v - ref) < abs(base - ref) else ("更远" if abs(v - ref) > abs(base - ref) else "不变")
            rows.append(row)
    A = pd.DataFrame(rows)
    A["largest_mover"] = False            # |价格变化| 最大的单项替换
    A["largest_toward_other"] = False     # 离另一会话的值更近、且缩小差距最多的单项替换
    for _, g in A[A["counterfactual"] != "基准"].groupby("ticker"):
        if g["delta"].notna().any():
            A.loc[g["delta"].abs().idxmax(), "largest_mover"] = True
        tw = g[g["toward_other"] == "更近"]
        if len(tw):
            closed = (tw["base"] - tw["other_dcf_pw"]).abs() - (tw["price_at_cons"] - tw["other_dcf_pw"]).abs()
            A.loc[closed.idxmax(), "largest_toward_other"] = True
    return A


def verdict_v3(gs: float, g_c: float, how: str = "") -> tuple[str, str]:
    """g* ≥ 25%，或 g* ≥ 1.5 × 一致预期增速（一致预期增速为正时）→ 贵；规格未给便宜阈值，其余为中性。"""
    if not np.isfinite(gs) or how.startswith("稳态"):
        return NA, "g* 无解"
    if gs >= P["v3_g_abs"]:
        return EXP, f"g* ≥ {P['v3_g_abs']:.0%}"
    if np.isfinite(g_c) and g_c > 0 and gs >= P["v3_g_mult"] * g_c:
        return EXP, f"g* ≥ {P['v3_g_mult']:g} × 一致预期增速"
    return NEU, "两条都不满足"


# ================================================================== V4、V5
def verdict_v4(price: float, pt: float) -> str:
    if not (np.isfinite(price) and np.isfinite(pt) and pt > 0):
        return NA
    if price > pt:
        return EXP
    if price < P["v4_cheap"] * pt:
        return CHP
    return NEU


def price_val(r: pd.Series) -> float:
    """估值口径的现价：主上市地价格折成每股（TSM 每 ADS）美元；TSM 以外等于 price。"""
    v = r.get("price_local_usd_per_unit", np.nan)
    return float(v) if pd.notna(v) and v > 0 else float(r["price"])


def v5_calc(t: str) -> dict:
    a = SD.load_prices("adj_close", [t])[t].dropna()
    a = a[a.index <= ASOF]
    out = {"v5_px": float(a.iloc[-1]) if len(a) else np.nan, "v5_sma200": np.nan, "v5_px_over_sma": np.nan,
           "v5_ret252": np.nan, "v5_n_sessions": int(len(a))}
    if len(a) >= P["v5_sma"]:
        sma = float(a.iloc[-P["v5_sma"]:].mean())
        out.update(v5_sma200=sma, v5_px_over_sma=out["v5_px"] / sma)
    if len(a) > P["v5_ret_sessions"]:
        out["v5_ret252"] = out["v5_px"] / float(a.iloc[-1 - P["v5_ret_sessions"]]) - 1.0
    out["v5_flag"] = verdict_v5(out["v5_px_over_sma"], out["v5_ret252"])
    return out


def verdict_v5(ratio: float, ret: float) -> str:
    if not (np.isfinite(ratio) and np.isfinite(ret)):
        return NA
    return "成立" if (ratio >= P["v5_mult"] and ret >= P["v5_ret"]) else "不成立"


# ================================================================== 综合
def composite(v: list[str], v5: str) -> tuple[str, int, int, int]:
    """v = [V1, V2, V3, V4] 的判定。返回（结论、贵数、便宜数、可判定数）。"""
    avail = [x for x in v if x != NA]
    ne, nc = sum(x == EXP for x in avail), sum(x == CHP for x in avail)
    if len(avail) < 2:
        return "数据不足", ne, nc, len(avail)
    if ne >= 3 or (ne == 2 and v5 == "成立"):
        return "偏贵", ne, nc, len(avail)
    if nc >= 2 and ne == 0:
        return "偏便宜", ne, nc, len(avail)
    return "合理", ne, nc, len(avail)


SLOT = {"V1": 0, "V2": 1, "V3": 2, "V4": 3, "V5": "v5"}


def _fin(x) -> bool:
    try:
        return bool(np.isfinite(float(x)))
    except (TypeError, ValueError):
        return False


def near_hits(l: pd.Series) -> list[dict]:
    """临界检查：各视角每个阈值条件的数值若距阈值小于容差（P['near_*']），把该条件翻转、其余条件不变，重算该视角的判定。

    只返回视角判定会因此改变的条件（另一条件不满足时翻转无效，不列）。l 为 lenses.csv 的一行。"""
    out = []

    def add(lens, cond, value, thr, gap, tol, now, flip):
        if flip != now:
            out.append({"lens": lens, "condition": cond, "value": value, "threshold": thr, "gap": gap, "tol": tol,
                        "lens_now": now, "lens_flip": flip})

    # V1：每项 = 分位 ≥ 80 且 相对中位数 ≥ +50%；V1 = 可判定的两项都“贵”
    subs = {"evs": str(l["v1_evs_verdict"]), "pe": str(l["v1_pe_verdict"])}
    for k, nm in (("evs", "EV/Sales"), ("pe", "P/E")):
        if subs[k] == NA:
            continue
        pct, vs = float(l[f"v1_{k}_pct"]), float(l[f"v1_{k}_vs_median"])
        c = {"pct": pct >= P["v1_pct_hi"], "vs": vs >= P["v1_over_median"]}
        for key, val, thr, tol, lab in (("pct", pct, P["v1_pct_hi"], P["near_v1_pct"], f"V1 {nm} 分位"),
                                        ("vs", vs, P["v1_over_median"], P["near_v1_vs"], f"V1 {nm} 相对中位数")):
            if abs(val - thr) < tol:
                c2 = dict(c, **{key: not c[key]})
                sub2 = dict(subs, **{k: EXP if (c2["pct"] and c2["vs"]) else NEU})
                add("V1", lab, val, thr, abs(val - thr), tol, str(l["v1_verdict"]), v1_combine(list(sub2.values())))
    # V2：残差 ≥ +0.30 贵，≤ −0.30 便宜
    r = float(l["v2_resid"])
    if _fin(r):
        for thr, lab in ((P["v2_hi"], "V2 残差（贵的阈值）"), (P["v2_lo"], "V2 残差（便宜的阈值）")):
            if abs(r - thr) < P["near_v2"]:
                side = EXP if thr > 0 else CHP
                now = str(l["v2_verdict"])
                add("V2", lab, r, thr, abs(r - thr), P["near_v2"], now, NEU if now == side else side)
    # V3：g* ≥ 25% 或 g* ≥ 1.5 × 一致预期增速（一致预期为正时）→ 贵
    gs, gc = float(l["v3_g_star"]), float(l["v3_g_cons"])
    if _fin(gs) and str(l["v3_verdict"]) != NA:
        c = {"abs": gs >= P["v3_g_abs"], "mult": _fin(gc) and gc > 0 and gs >= P["v3_g_mult"] * gc}
        conds = [("abs", gs, P["v3_g_abs"], P["near_v3_abs"], "V3 g*")]
        if _fin(gc) and gc > 0:
            conds.append(("mult", gs / gc, P["v3_g_mult"], P["near_v3_mult"], "V3 g* ÷ 一致预期增速"))
        for key, val, thr, tol, lab in conds:
            if abs(val - thr) < tol:
                c2 = dict(c, **{key: not c[key]})
                add("V3", lab, val, thr, abs(val - thr), tol, str(l["v3_verdict"]), EXP if (c2["abs"] or c2["mult"]) else NEU)
    # V4：现价 ÷ 目标价 > 1 贵，< 0.85 便宜（相对差）
    q = 1.0 + float(l["v4_vs_pt"]) if _fin(l["v4_vs_pt"]) else np.nan
    if _fin(q):
        now = str(l["v4_verdict"])
        for thr, side, lab in ((1.0, EXP, "V4 现价 ÷ 目标价（贵的阈值）"), (P["v4_cheap"], CHP, "V4 现价 ÷ 目标价（便宜的阈值）")):
            if abs(q / thr - 1) < P["near_v4_rel"]:
                add("V4", lab, q, thr, abs(q / thr - 1), P["near_v4_rel"], now, NEU if now == side else side)
    # V5：现价 ÷ 200 日均线 ≥ 1.4 且 252 日涨幅 ≥ 100%
    ra, rt = float(l["v5_px_over_sma"]), float(l["v5_ret252"])
    if _fin(ra) and _fin(rt):
        c = {"ratio": ra >= P["v5_mult"], "ret": rt >= P["v5_ret"]}
        for key, val, thr, tol, lab in (("ratio", ra, P["v5_mult"], P["near_v5_ratio"], "V5 现价 ÷ 200 日均线"),
                                        ("ret", rt, P["v5_ret"], P["near_v5_ret"], "V5 252 日涨幅")):
            if abs(val - thr) < tol:
                c2 = dict(c, **{key: not c[key]})
                add("V5", lab, val, thr, abs(val - thr), tol, str(l["v5_flag"]), "成立" if (c2["ratio"] and c2["ret"]) else "不成立")
    return out


def apply_hit(lens: list[str], v5: str, hit: dict) -> str:
    """把一个临界条件翻转后的视角判定代入，重算综合结论。"""
    lens2, v52 = list(lens), v5
    if hit["lens"] == "V5":
        v52 = hit["lens_flip"]
    else:
        lens2[SLOT[hit["lens"]]] = hit["lens_flip"]
    return composite(lens2, v52)[0]


def fmt_hit_value(h: dict) -> str:
    """临界条件的数值、阈值与差，按条件类型格式化。"""
    c = h["condition"]
    if "分位" in c:
        return f"{h['value']:.1f}（阈值 {h['threshold']:.0f}，差 {h['gap']:.1f}，容差 {h['tol']:g}）"
    if "相对中位数" in c or "252 日涨幅" in c:
        return f"{h['value']:+.1%}（阈值 {h['threshold']:+.0%}，差 {h['gap'] * 100:.1f} 个百分点，容差 {h['tol'] * 100:g} 个百分点）"
    if c == "V3 g*":
        return f"{h['value']:.1%}（阈值 {h['threshold']:.0%}，差 {h['gap'] * 100:.1f} 个百分点，容差 {h['tol'] * 100:g} 个百分点）"
    if c.startswith("V2"):
        return f"{h['value']:+.3f}（阈值 {h['threshold']:+.2f}，差 {h['gap']:.3f}，容差 {h['tol']:g}）"
    if c.startswith("V4"):
        return f"{h['value']:.3f}（阈值 {h['threshold']:.2f}，相对差 {h['gap']:.1%}，容差 {h['tol']:.0%}）"
    return f"{h['value']:.3f}（阈值 {h['threshold']:.2f}，差 {h['gap']:.3f}，容差 {h['tol']:g}）"


def fair_range(p_v2: float, p_v3: float) -> tuple[float, float, float, str]:
    pts = [x for x in (p_v2, p_v3) if np.isfinite(x)]
    if not pts:
        return np.nan, np.nan, np.nan, "无"
    lo, hi = min(pts), max(pts)
    note = "V2 与 V3 两点" if len(pts) == 2 else ("只有 V2" if np.isfinite(p_v2) else "只有 V3")
    return lo, hi, (lo + hi) / 2, note


def user_label_band(over: float) -> str:
    """用户 09-28 的 ±15% 口径（STRATEGY_CC_OVERVALUED §2.1）：g = 现价 ÷ 合理价 − 1 ≥ 15% 高估，≤ −15% 低估，其余合理。"""
    if not np.isfinite(over):
        return NA
    return "高估" if over >= USER_BAND else ("低估" if over <= -USER_BAND else "合理")


def other_session() -> dict:
    """research/valuation/ 中另一会话的报告（只读）：<代码>_估值分析_<日期>.md 与 <代码小写>_<日期>/outputs/valuation_summary.json。

    本期有 NBIS、NVDA。各报告 JSON 的共同字段（asof、price、blend、methods、weights、wacc、beta、rf、erp、score）逐只读出；
    DCF 的分项（基础情景）两份报告字段不同，按有无读取。"""
    out = {}
    reports = sorted(OTHER_DIR.glob("*_估值分析_*.md"))
    out["_reports"] = [rel(p) for p in reports]
    out["_tickers"] = sorted({p.name.split("_")[0] for p in reports})
    for md_p in reports:
        t, date = md_p.name.split("_")[0], md_p.stem.split("_")[-1]
        js = OTHER_DIR / f"{t.lower()}_{date}" / "outputs" / "valuation_summary.json"
        if not js.exists():
            continue
        j = json.loads(js.read_text(encoding="utf-8"))
        md = md_p.read_text(encoding="utf-8")
        lab = re.search(r'判断为"([^"]+)"', md)
        base = j.get("scenarios", {}).get("基础", {})
        rv = j.get("reverse", {})
        out[t] = {"asof": j["asof"], "price": j["price"], "low": j["blend"]["low"], "mid": j["blend"]["mid"],
                  "high": j["blend"]["high"], "upside_mid": j["upside_mid"], "score": j.get("score"),
                  "label": lab.group(1) if lab else "", "wacc": j["wacc"], "beta": j["beta"], "rf": j["rf"], "erp": j["erp"],
                  "dcf_pw": j["methods"]["DCF"]["mid"], "dcf_low": j["methods"]["DCF"]["low"], "dcf_high": j["methods"]["DCF"]["high"],
                  "rel_mid": j["methods"]["相对估值"]["mid"], "pt_mid": j["methods"]["分析师目标价"]["mid"], "weights": j["weights"],
                  "base_per_share": base.get("per_share"), "base_tv_share": base.get("tv_share"),
                  "cum_fcff_2026_2029": base.get("cum_fcff_2026_2029"),
                  "base_terminal_ebit_margin": base.get("fy36_ebit_margin"),
                  "reverse_growth": rv.get("implied_uniform_growth_fy29_36", rv.get("implied_growth_2029_35")),
                  "reverse_growth_label": ("FY29–FY36 匀速增速" if "implied_uniform_growth_fy29_36" in rv else
                                           ("2029–2035 增速" if "implied_growth_2029_35" in rv else "")),
                  "reverse_margin": rv.get("implied_terminal_ebit_margin", rv.get("implied_lt_margin")),
                  "reverse_wacc": rv.get("implied_wacc"),
                  # 基础情景终值的组成（用于推出其终值隐含的 FCF 利润率；两份报告末年营收字段名不同）
                  "base_tv": base.get("tv"), "base_wacc": base.get("wacc", j["wacc"]),
                  "base_g": j.get("scenario_params", {}).get("基础", {}).get("g"),
                  "base_rev_T": base.get("rev_2035", base.get("fy36_revenue")),
                  "base_rev_T_label": "2035 年营收" if "rev_2035" in base else ("FY36 营收" if "fy36_revenue" in base else ""),
                  "json": js, "md": md_p,
                  "source": f"{rel(md_p)}；{rel(js)}"}
    return out


# ================================================================== 报告
def f_pct(x, nd=0, sign=False):
    if x is None or not np.isfinite(x):
        return "无"
    return f"{x * 100:+.{nd}f}%" if sign else f"{x * 100:.{nd}f}%"


def f_num(x, nd=2):
    if x is None or not np.isfinite(x):
        return "无"
    return f"{x:,.{nd}f}"


def f_usd_bn(x):
    return "无" if x is None or not np.isfinite(x) else f"{x / 1e9:,.1f} 十亿美元"


def cmp_word(a: float, b: float, hi: str = "高于", lo: str = "低于", eq: str = "等于") -> str:
    if not (np.isfinite(a) and np.isfinite(b)):
        return "无法比较"
    return hi if a > b else (lo if a < b else eq)


def name_paragraph(t: str, L: pd.Series, C: pd.Series, D: pd.Series, oth: dict, NR: pd.DataFrame, TOR: pd.DataFrame,
                   ATT: pd.DataFrame, vlabels: dict) -> str:
    s = []
    local = abs(C["price_val"] / C["price"] - 1) > 1e-9
    # 市场价格隐含了什么
    px_txt = f"现价 {f_num(L['price'])} 美元"
    if local:
        px_txt += (f"（ADS；按 2330.TW 台股价折成每 ADS {f_num(C['price_val'])} 美元，ADS 相对台股溢价 "
                   f"{f_pct(C['price'] / C['price_val'] - 1, 1)}；V1–V3 用台股口径）")
    if np.isfinite(D["g_star"]):
        s.append(f"{px_txt}，转股口径 EV {f_usd_bn(D['ev_ifc_local'])}。按稳态 FCF 利润率 {f_pct(D['fcf_margin_ss'], 1)}"
                 f"（{D['fcf_margin_source']}）、WACC {f_pct(D['wacc'], 1)}、终值增长 {f_pct(D['g_terminal'])}，"
                 f"市场价格要求 TTM 营收在今后 10 年以每年 {f_pct(D['g_star'], 1)} 复合增长；"
                 f"一致预期到 FY1 的年复合增速 {f_pct(D['g_cons'], 1)}，本股过去 {f_num(D['g_hist_span_years'], 1)} 年为 {f_pct(D['g_hist'], 1)}。")
    else:
        s.append(f"{px_txt}；反向 DCF 无解（{D['verdict_rule']}）。")
    # 哪些视角说贵
    lab = {"V1": L["v1_verdict"], "V2": L["v2_verdict"], "V3": L["v3_verdict"], "V4": L["v4_verdict"]}
    exp = [k for k, v in lab.items() if v == EXP]
    chp = [k for k, v in lab.items() if v == CHP]
    na = [k for k, v in lab.items() if v == NA]
    why = []
    if L["v1_verdict"] == EXP:
        why.append(f"V1 EV/Sales {f_num(L['v1_evs_cur'], 1)} 倍，处在本股历史 {f_num(L['v1_evs_pct'], 0)} 分位，比历史中位数高 {f_pct(L['v1_evs_vs_median'])}")
    elif L["v1_verdict_either"] == EXP:
        k = "EV/Sales" if L["v1_evs_verdict"] == EXP else "P/E"
        col = "evs" if k == "EV/Sales" else "pe"
        why.append(f"V1 只有 {k} 一项满足（{f_num(L[f'v1_{col}_pct'], 0)} 分位，相对中位数 {f_pct(L[f'v1_{col}_vs_median'], 0, sign=True)}），按两项都满足的规则记“{L['v1_verdict']}”")
    if L["v2_verdict"] in (EXP, CHP):
        why.append(f"V2 同业回归残差 {f_num(L['v2_resid'], 2)}（EV/NTM 营收比同等增速与利润率的同业{'高' if L['v2_resid'] > 0 else '低'}约 {f_pct(abs(math.expm1(L['v2_resid'])))}）")
    if L["v3_verdict"] == EXP:
        why.append(f"V3 {D['verdict_rule']}")
    if L["v4_verdict"] in (EXP, CHP):
        why.append(f"V4 现价相对一致预期平均目标价 {f_num(L['v4_pt_mean'])} 为 {f_pct(L['v4_vs_pt'], 1, sign=True)}")
    t2 = f"判定为“贵”的视角：{'、'.join(exp) if exp else '无'}"
    if chp:
        t2 += f"；判定为“便宜”的：{'、'.join(chp)}"
    if na:
        t2 += f"；数据不足记“无”的：{'、'.join(na)}"
    t2 += "。"
    if why:
        t2 += "依据：" + "；".join(why) + "。"
    if bool(L["v1_pe_nonop_flag"]):
        t2 += f"TTM 净利润是营业利润的 {f_num(L['v1_ni_over_op'], 2)} 倍（营业外收益），P/E 因此偏低，V1 应同时看 EV/Sales。"
    if L["v5_flag"] == NA:
        t2 += f"V5 拉伸记“无”（上市以来只有 {int(L['v5_n_sessions'])} 个交易日，不足 {P['v5_sma']} 日均线或 {P['v5_ret_sessions']} 日涨幅所需）。"
    else:
        t2 += f"V5 拉伸{L['v5_flag']}（现价 ÷ 200 日均线 {f_num(L['v5_px_over_sma'], 3)}，252 日涨幅 {f_pct(L['v5_ret252'], 0, sign=True)}）。"
    s.append(t2)
    # 临界：阈值附近的条件逐条翻转后的综合结论（near_threshold.csv）
    nb = NR[(NR["ticker"] == t) & (NR["under_variant"] == "")]
    if len(nb):
        parts = []
        for h in nb.to_dict("records"):
            eff = "综合不变" if h["composite_flip"] == h["composite_now"] else f"综合变为“{h['composite_flip']}”"
            parts.append(f"{h['condition']} {fmt_hit_value(h)}，若这一条件翻转，{h['lens']} 由“{h['lens_now']}”变为“{h['lens_flip']}”，{eff}")
        s.append("临界：" + "；".join(parts) + "。")
    nv = NR[(NR["ticker"] == t) & (NR["under_variant"] != "") & (NR["composite_flip"] != NR["composite_now"])]
    for col, g in nv.groupby("under_variant", sort=False):
        s.append(f"在“{vlabels[col]}”的改法下综合为“{g['composite_now'].iloc[0]}”；此时" + "；".join(
            f"若 {h['condition']} 翻转（{h['lens']} 变为“{h['lens_flip']}”），综合为“{h['composite_flip']}”" for h in g.to_dict("records")) + "。")
    # V3 假设与本股现状的关系（方向由数字比较得出）
    own = D["fcf_margin_own_peak"]
    if not (np.isfinite(own) and own > 0):
        s.append(f"本股 2019 年以来 TTM FCF 利润率峰值 {f_pct(own, 1)}，V3 改用同业分位 {f_pct(D['fcf_margin_ss'], 1)} 从第 1 年起适用、不扣增长期的再投资，"
                 "g* 与一致预期 DCF 价都按“利润率立即达到同业水平”计算。按规格字面取两者较小者时稳态利润率为负，g* 无解，V3 记“无”，"
                 f"综合为“{C['verdict_v3_nonpos_na']}”（{'与本表相同' if C['verdict_v3_nonpos_na'] == C['verdict'] else '与本表不同'}）。")
    elif np.isfinite(D["fcf_margin_ttm"]) and D["fcf_margin_ss"] < D["fcf_margin_ttm"]:
        s.append(f"V3 的稳态 FCF 利润率 {f_pct(D['fcf_margin_ss'], 1)}（{D['fcf_margin_source']}）低于本股 TTM {f_pct(D['fcf_margin_ttm'], 1)}，"
                 "按规格取较小者；若用本股现有利润率，g* 会更低、DCF 价会更高。")
    # V3 一致预期 DCF 价的单因素敏感性（reverse_dcf_tornado.csv）
    tp = TOR[(TOR["ticker"] == t) & (TOR["target"] == "price_at_cons")]
    if len(tp) and np.isfinite(D["price_at_cons"]):
        pos = cmp_word(C["price_v3_cons"], C["price_v2"], "上沿", "下沿", "两端")
        top = tp.loc[tp["range"].idxmax()]
        s.append(f"V3 一致预期 DCF 价 {f_num(D['price_at_cons'])}{'（台股口径）' if local else ''} 是合理价区间的{pos}；每次只改一个假设："
                 + "，".join(f"{r.assumption} {r.setting_low}/{r.setting_high} 时 {f_num(r.value_at_low)}/{f_num(r.value_at_high)}" for r in tp.itertuples())
                 + f"；区间最宽的是{top['assumption']}。")
    at = ATT[(ATT["ticker"] == t) & (ATT["counterfactual"] != "基准")] if len(ATT) else ATT
    if len(at):
        aw = at[at["counterfactual"].str.startswith("WACC")].iloc[0]
        big = at[at["largest_mover"]].iloc[0]
        s.append(f"与另一会话 DCF 概率加权 {f_num(aw['other_dcf_pw'])} 相比：单独换成其 WACC（{aw['setting']}）时本项一致预期 DCF 价为 {f_num(aw['price_at_cons'])}"
                 f"（{f_pct(aw['delta_pct'], 0, sign=True)}，离其值{aw['toward_other']}）；单独替换的各项中变动最大的是“{big['counterfactual']}”"
                 f"（{big['setting']}，价格 {f_num(big['price_at_cons'])}，离其值{big['toward_other']}）"
                 + ("" if not at["largest_toward_other"].any() else
                    "；缩小差距最多的是“{0}”（{1}，价格 {2}）".format(*at.loc[at["largest_toward_other"], ["counterfactual", "setting", "price_at_cons"]].iloc[0].pipe(
                        lambda r: (r["counterfactual"], r["setting"], f_num(r["price_at_cons"])))))
                 + "，见 §5。")
    # 合理价区间
    if np.isfinite(C["fair_mid"]):
        txt = (f"合理价区间{'（台股口径）' if local else ''} {f_num(C['fair_low_val'])}–{f_num(C['fair_high_val'])} 美元（V2 同业隐含 {f_num(C['price_v2'])}，"
               f"V3 一致预期 DCF {f_num(C['price_v3_cons'])}），{'估值口径' if local else ''}现价相对中点 {f_pct(C['over_mid'], 0, sign=True)}")
        if local:
            txt += (f"；按 {ASOF_S} 的 ADR 溢价换成 ADS 报价口径为 {f_num(C['fair_low'])}–{f_num(C['fair_high'])}（composite.csv 的 fair_low、fair_high，供行权价比较），"
                    f"若把 ADR 溢价也算作高估，ADS 现价相对台股口径中点 {f_pct(C['over_mid_incl_adr_premium'], 0, sign=True)}")
        s.append(txt + f"。综合结论：**{C['verdict']}**。")
    else:
        s.append(f"合理价区间无法给出。综合结论：**{C['verdict']}**。")
    # 与用户 09-28
    u = C["user_0928"]
    if u != NA:
        s.append(f"用户 09-28 判为“{u}”（09-25 收盘 {f_num(C['user_px_0925'])}，隐含 {C['user_implied_F']}；到 {ASOF_S} 股价 {f_pct(C['px_chg_since_0925'], 1, sign=True)}）；"
                 f"本项综合为“{C['verdict']}”，与用户{C['verdict_vs_user']}；只按用户的 ±15% 口径以区间中点衡量为“{C['band_label_mid']}”，"
                 f"{'一致' if C['band_label_mid'] == u else '不一致'}。")
    else:
        s.append("用户 09-28 的结论不含此名（只覆盖最早的十只）。")
    if t in oth:
        o = oth[t]
        s.append(f"另一会话（{o['asof']} 收盘 {f_num(o['price'])}）判为“{o['label']}”，综合中值 {f_num(o['mid'])}、区间 {f_num(o['low'])}–{f_num(o['high'])}；"
                 f"差别见 §5。")
    return "".join(s)


TO_USER = {"偏贵": "高估", "合理": "合理", "偏便宜": "低估"}     # 本项综合换成用户 09-28 的三档名称


VARIANTS = [("verdict_no_v4", "V4 的“贵（弱）”不计入"), ("verdict_v2_alt", None),
            ("verdict_v1_either", "V1 改为 EV/Sales 与 P/E 任一项满足即“贵”"),
            ("verdict_v3_wacc_m2", "V3 的 WACC 降 2 个百分点"),
            ("verdict_quote_basis", "TSM 改用 ADS 报价口径的 EV（V2 重新拟合，V3 重求 TSM 的 g*）"),
            ("verdict_v3_nonpos_na", "V3 按规格字面取 min（本股 FCF 利润率峰值 ≤ 0 的名字 V3 无解，记“无”）")]


def other_rows(t: str, o: dict, c: pd.Series, d: pd.Series, l: pd.Series, ATT: pd.DataFrame) -> list[str]:
    """与另一会话报告并列的表与差别原因（文字中的方向词由数字比较得出）。"""
    their_over = o["price"] / o["mid"] - 1 if o["mid"] else np.nan
    out = ["", f"**{t}**", "", "| 项 | 另一会话 | 本项 |", "|---|---|---|",
           f"| 价格日 / 价格 | {o['asof']} / {f_num(o['price'])} | {ASOF.date()} / {f_num(c['price'])} |",
           f"| 结论 | {o['label']}（打分 {o['score']}/10） | {c['verdict']} |",
           f"| 合理价 | 中值 {f_num(o['mid'])}，区间 {f_num(o['low'])}–{f_num(o['high'])} | 中点 {f_num(c['fair_mid'])}，区间 {f_num(c['fair_low'])}–{f_num(c['fair_high'])} |",
           f"| 现价相对中值 | {f_pct(their_over, 0, sign=True)}（按其 {o['asof']} 价；±15% 口径为“{user_label_band(their_over)}”） | "
           f"{f_pct(c['over_mid'], 0, sign=True)}（±15% 口径为“{c['band_label_mid']}”） |",
           f"| 无风险利率 / β / 风险溢价 / WACC | {f_pct(o['rf'], 2)} / {f_num(o['beta'], 2)} / {f_pct(o['erp'], 2)} / {f_pct(o['wacc'], 2)} | "
           f"{f_pct(d['r_10y'], 2)} / {f_num(d['beta_used'], 2)} / {f_pct(d['erp'], 0)} / {f_pct(d['wacc'], 2)} |",
           f"| DCF | 三情景概率加权 {f_num(o['dcf_pw'])}（情景范围 {f_num(o['dcf_low'])}–{f_num(o['dcf_high'])}） | "
           f"稳态 FCF 利润率 {f_pct(d['fcf_margin_ss'], 1)}（{d['fcf_margin_source']}）从第 1 年起适用，一致预期 DCF 价 {f_num(d['price_at_cons'])} |",
           f"| 反向 DCF | {o['reverse_growth_label']} {f_pct(o['reverse_growth'], 1)}"
           + (f"，隐含长期利润率 {f_pct(o['reverse_margin'], 1)}" if o.get("reverse_margin") is not None else "") + " | "
           f"10 年恒定 g* {f_pct(d['g_star'], 1)} |",
           f"| 相对估值 / 目标价 | {f_num(o['rel_mid'])} / {f_num(o['pt_mid'])}（权重 " + "、".join(f"{k} {v:.0%}" for k, v in o["weights"].items()) + "） | "
           f"V2 同业隐含 {f_num(c['price_v2'])} / 平均目标价 {f_num(l['v4_pt_mean'])}（只作 V4 一票） |", ""]
    out.append("差别的原因（由上表的数字读出）：")
    out.append(f"- 价格日不同：{o['asof']} 到 {ASOF.date()} 股价 {f_pct(c['price'] / o['price'] - 1, 1, sign=True)}。")
    dcf_txt = (f"- DCF 的结构不同：另一会话逐年建模利润率与再投资；本项 V3 按规格用稳态 FCF 利润率从第 1 年起适用。"
               f"本项一致预期 DCF 价 {f_num(d['price_at_cons'])} {cmp_word(d['price_at_cons'], o['dcf_pw'])}另一会话的 DCF 概率加权 {f_num(o['dcf_pw'])}。")
    if o.get("cum_fcff_2026_2029") is not None and np.isfinite(o["cum_fcff_2026_2029"]):
        dcf_txt += (f"另一会话基础情景 2026–2029 年累计 FCFF {f_num(o['cum_fcff_2026_2029'], 1)} 十亿美元"
                    f"（{'为负，增长期的资本开支吃掉现金流' if o['cum_fcff_2026_2029'] < 0 else '为正'}），本项不扣增长期的再投资。")
    if o.get("base_terminal_ebit_margin") is not None:
        dcf_txt += (f"另一会话基础情景末年营业利润率 {f_pct(o['base_terminal_ebit_margin'], 1)}；本项稳态 FCF 利润率 {f_pct(d['fcf_margin_ss'], 1)}，"
                    f"{cmp_word(d['fcf_margin_ss'], d['fcf_margin_ttm'])}本股 TTM FCF 利润率 {f_pct(d['fcf_margin_ttm'], 1)}。")
    out.append(dcf_txt)
    a = ATT[ATT["ticker"] == t]
    aw = a[a["counterfactual"].str.startswith("WACC")]
    w_txt = (f"- 折现率：另一会话 WACC {f_pct(o['wacc'], 2)}（无风险利率 {f_pct(o['rf'], 2)}，β {f_num(o['beta'], 2)}，风险溢价 {f_pct(o['erp'], 2)}），"
             f"本项 {f_pct(d['wacc'], 2)}（r + β × {P['v3_erp']:.0%}，β 为 cc14 同法、截到 [{P['beta_clip'][0]}, {P['beta_clip'][1]}] 的 {f_num(d['beta_used'], 2)}），"
             f"本项{cmp_word(d['wacc'], o['wacc'])}另一会话。")
    if len(aw):
        r = aw.iloc[0]
        w_txt += (f"单独换成另一会话的 WACC，本项一致预期 DCF 价由 {f_num(r['base'])} 变为 {f_num(r['price_at_cons'])}（{f_pct(r['delta_pct'], 0, sign=True)}），"
                  f"离另一会话 DCF 概率加权 {f_num(r['other_dcf_pw'])} {r['toward_other']}"
                  + ("：WACC 的差别解释了两者差距的方向。" if r["toward_other"] == "更近" else "：WACC 的差别与两者差距的方向相反，不是差距的来源。"))
    out.append(w_txt)
    tbl = []
    if len(a):
        ref = float(a["other_dcf_pw"].iloc[0])
        tbl += ["", f"单独替换一个假设时本项 V3 一致预期 DCF 价的变化（v3_vs_other_session.csv；另一会话 DCF 概率加权 {f_num(ref)}）：", "",
                "| 改法 | 设定 | 一致预期 DCF 价 | 相对基准 | 离另一会话的值 |", "|---|---|---|---|---|"]
        for r in a.to_dict("records"):
            if r["counterfactual"] == "基准":
                tbl.append(f"| 基准 | | {f_num(r['price_at_cons'])} | | 相差 {f_num(abs(r['price_at_cons'] - ref))} |")
            elif not np.isfinite(r["price_at_cons"]):
                tbl.append(f"| {r['counterfactual']} | {r['setting']} | 无 | {r['note']} | |")
            else:
                tbl.append(f"| {r['counterfactual']}{'（变动最大）' if r['largest_mover'] else ''} | {r['setting']} | {f_num(r['price_at_cons'])} | "
                           f"{f_pct(r['delta_pct'], 0, sign=True)} | {r['toward_other']}（相差 {f_num(abs(r['price_at_cons'] - ref))}） |")
        om = other_fcf_margin(o)
        if np.isfinite(om):
            tbl.append("")
            tbl.append(f"另一会话基础情景终值隐含的 FCF 利润率 {f_pct(om, 1)} = 终值 {f_num(float(o['base_tv']), 1)} 十亿美元 × (WACC {f_pct(float(o['base_wacc']), 2)} − g {f_pct(float(o['base_g']), 1)}) "
                       f"÷ ({o['base_rev_T_label']} {f_num(float(o['base_rev_T']), 1)} 十亿美元 × (1 + g))；本项一致预期路径第 10 年营收 {f_usd_bn(d['rev_year10_cons'])}。")
        big = a[a["largest_mover"]]
        if len(big):
            b = big.iloc[0]
            tbl.append("")
            tw = a[a["largest_toward_other"]]
            tbl.append(f"单独替换的各项中，对本项一致预期 DCF 价影响最大的是“{b['counterfactual']}”（{b['setting']}，{f_pct(b['delta_pct'], 0, sign=True)}，离另一会话的值{b['toward_other']}）"
                       + (f"；缩小与另一会话差距最多的是“{tw.iloc[0]['counterfactual']}”（{tw.iloc[0]['setting']}，{f_pct(tw.iloc[0]['delta_pct'], 0, sign=True)}）" if len(tw) else "；没有一项缩小差距")
                       + "。")
    out.append(f"- 合成方法：另一会话按 " + "、".join(f"{k} {v:.0%}" for k, v in o["weights"].items())
               + " 加权得综合中值，目标价按现值折算后进入合理价；本项合理价区间只取 V2 与 V3 两点，目标价只作 V4 一票。")
    return out + tbl


def render(L: pd.DataFrame, C: pd.DataFrame, D: pd.DataFrame, reg: pd.DataFrame, coef: pd.DataFrame, v2: dict,
           rate: dict, oth: dict, hist: pd.DataFrame, grid: pd.DataFrame, NR: pd.DataFrame, TOR: pd.DataFrame,
           ATT: pd.DataFrame) -> str:
    Li, Ci, Di = L.set_index("ticker"), C.set_index("ticker"), D.set_index("ticker")
    rich = list(C.loc[C["verdict"] == "偏贵", "ticker"])
    cnt = C["verdict"].value_counts()
    out = [f"# cc14-sell 估值判定（{ASOF_D} 收盘，18 只）", "",
           "由 `src/cc14/sell/valuation.py` 生成，数字全部来自脚本，规则见 `research/cc14/sell/SPEC.md`（v0.2）§2。研究用途，不下单。", ""]
    out += ["## 0. 结论", ""]
    out.append(f"- **偏贵：{'、'.join(rich) if rich else '无'}**（{len(rich)} 只）。")
    for lab in ["合理", "偏便宜", "数据不足"]:
        names = list(C.loc[C["verdict"] == lab, "ticker"])
        if names:
            out.append(f"- {lab}：{'、'.join(names)}。")
    out.append("- 18 只的分布：" + "，".join(f"{k} {v} 只" for k, v in cnt.items()) + "。")
    um = C[C["user_0928"] != NA]
    agree = um[um["band_label_mid"] == um["user_0928"]]
    ag2 = um[um["verdict_vs_user"] == "一致"]
    out.append(f"- 用户 09-28 评过的十只中，本项综合（偏贵/合理/偏便宜 对应 高估/合理/低估）与用户一致的 {len(ag2)} 只"
               f"（{'、'.join(ag2['ticker']) if len(ag2) else '无'}），不一致的 {len(um) - len(ag2)} 只"
               f"（{'、'.join(um.loc[um['verdict_vs_user'] != '一致', 'ticker']) or '无'}）。")
    out.append(f"- 同样十只，只用本项合理价区间中点套用户的 ±15% 阈值时，一致的 {len(agree)} 只"
               f"（{'、'.join(agree['ticker']) if len(agree) else '无'}），不一致的 {len(um) - len(agree)} 只"
               f"（{'、'.join(um.loc[um['band_label_mid'] != um['user_0928'], 'ticker']) or '无'}），见 §4。")
    out.append("")
    out.append("| 代码 | V1 本股历史 | V2 同业 | V3 反向 DCF | V4 目标价 | V5 拉伸 | 贵/便宜/可判定 | 综合 | 合理价区间 | 现价 | 现价 ÷ 中点 − 1 | 用户 09-28 | 另一会话 |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for t in TARGETS:
        l, c = Li.loc[t], Ci.loc[t]
        out.append(f"| {t} | {l['v1_verdict']} | {l['v2_verdict']} | {l['v3_verdict']} | {l['v4_verdict']} | {l['v5_flag']} | "
                   f"{c['n_exp']}/{c['n_cheap']}/{c['n_avail']} | **{c['verdict']}** | {f_num(c['fair_low'])}–{f_num(c['fair_high'])} | "
                   f"{f_num(c['price'])} | {f_pct(c['over_mid'], 0, sign=True)} | {c['user_0928']} | {c['other_session_label']} |")
    loc = [t for t in TARGETS if abs(Ci.loc[t, "price_val"] / Ci.loc[t, "price"] - 1) > 1e-9]
    out.append("")
    if loc:
        out.append("合理价区间与现价都是报价口径（与期权行权价同一单位）。" + "；".join(
            f"{t} 的 V1–V3 用台股口径：估值口径现价为 2330.TW 台股价折成每 ADS 美元 {f_num(Ci.loc[t, 'price_val'])}（ADS 收盘 {f_num(Ci.loc[t, 'price'])}），"
            f"台股口径合理价区间 {f_num(Ci.loc[t, 'fair_low_val'])}–{f_num(Ci.loc[t, 'fair_high_val'])}，表中区间按 {ASOF_S} 的 ADR 溢价换成 ADS 口径（假设溢价不变），"
            "两种口径下“现价 ÷ 中点 − 1”相同" for t in loc) + "。")
        out.append("")
    # 稳健性
    variants = [(col, lab if lab else f"V2 改用 {v2['alt']}") for col, lab in VARIANTS]
    vlabels = dict(variants)
    out.append(f"稳健性（{len(variants)} 种改法逐一单独改，只列综合结论会变的名字）：")
    any_chg = False
    for t in TARGETS:
        c = Ci.loc[t]
        parts = [f"{lab}时为“{c[col]}”" for col, lab in variants if c[col] != c["verdict"]]
        if parts:
            any_chg = True
            out.append(f"- {t}：本表为“{c['verdict']}”；" + "；".join(parts) + "。")
    unchanged = [lab for col, lab in variants if (C[col] == C["verdict"]).all()]
    if unchanged:
        out.append(f"- 以下改法不改变任何一只的结论：{'；'.join(unchanged)}。")
    if not any_chg:
        out.append("- 各种改法都不改变任何一只的结论。")
    out.append("")
    # 临界
    tol_txt = (f"V1 分位距 {P['v1_pct_hi']:.0f} 不足 {P['near_v1_pct']:g} 个分位点或相对中位数距 +{P['v1_over_median']:.0%} 不足 {P['near_v1_vs']:g}；"
               f"V2 残差距 ±{P['v2_hi']:.2f} 不足 {P['near_v2']:g}；V3 g* 距 {P['v3_g_abs']:.0%} 不足 {P['near_v3_abs']:g} 或 g* ÷ 一致预期增速距 {P['v3_g_mult']:g} 不足 {P['near_v3_mult']:g}；"
               f"V4 现价 ÷ 目标价与 1.0 或 {P['v4_cheap']:.2f} 的相对差不足 {P['near_v4_rel']:.0%}；"
               f"V5 现价 ÷ 200 日均线距 {P['v5_mult']:g} 不足 {P['near_v5_ratio']:g} 或 252 日涨幅距 {P['v5_ret']:.0%} 不足 {P['near_v5_ret']:g}")
    out.append(f"临界（near_threshold.csv）：某一条件的数值距阈值小于容差（{tol_txt}）时，只把这一条件翻转、其余不变，重算该视角与综合结论。只列视角判定会因此改变的条件。")
    nb = NR[NR["under_variant"] == ""]
    if not len(nb):
        out.append("- 18 只都没有处在阈值附近的条件。")
    for t in TARGETS:
        g = nb[nb["ticker"] == t]
        if not len(g):
            continue
        parts = [f"{h['condition']} {fmt_hit_value(h)}，{h['lens']} 变为“{h['lens_flip']}”时综合为“{h['composite_flip']}”" for h in g.to_dict("records")]
        chg = (g["composite_flip"] != g["composite_now"]).any()
        line = f"- {t}：本表为“{Ci.loc[t, 'verdict']}”{'，**综合会变**' if chg else '，综合不变'}；" + "；".join(parts) + "。"
        nv = NR[(NR["ticker"] == t) & (NR["under_variant"] != "") & (NR["composite_flip"] != NR["composite_now"])]
        for col, gv in nv.groupby("under_variant", sort=False):
            line += f"在“{vlabels[col]}”的改法下为“{gv['composite_now'].iloc[0]}”，此时" + "；".join(
                f"若 {h['condition']} 翻转，综合为“{h['composite_flip']}”" for h in gv.to_dict("records")) + "。"
        out.append(line)
    bl = C[C["borderline"]]
    out.append("")
    out.append("边界名单（某个临界条件翻转，或上面任一种改法，会改变综合结论的名字；后续行权价与期限设计应把它们当作边界情形处理）："
               + ("；".join(f"{r.ticker}（本表“{r.verdict}”；" + "，".join(
                   ([f"临界翻转可变为“{x}”" for x in sorted(set(nb.loc[(nb['ticker'] == r.ticker) & (nb['composite_flip'] != nb['composite_now']), 'composite_flip']))])
                   + ([f"改法 {'、'.join(vlabels[c] for c in r.variant_changes_verdict.split('、'))}"] if isinstance(r.variant_changes_verdict, str) and r.variant_changes_verdict else [])) + "）"
                   for r in bl.itertuples()) if len(bl) else "无") + "。")
    out.append("")
    # 规则
    out += ["## 1. 规则与口径", ""]
    out += [f"- **V1 本股历史**：EV/Sales（TTM）与 P/E（TTM，盈利为正时）在本股过去 {P['v1_years']} 年周度样本（{P['v1_freq']}，时点一致：只用申报日 ≤ 取样日的版本）中的分位。"
            f"分位 ≥ {P['v1_pct_hi']:.0f}% 且高于中位数 {P['v1_over_median']:.0%} 以上记“贵”。两项都可判定时，两项都满足才记“贵”；P/E 只在 TTM 净利润为正、且历史样本中至少 {P['v1_pe_min_pos_share']:.0%} 为正盈利时参与。"
            f"样本少于 {P['v1_min_points']} 周（约两年）记“无”。上市晚于窗口起点的从上市日起；结构断点（{'、'.join(f'{k} {v[1]}' for k, v in F.BREAKS.items())}）之后才算。规格没有给“便宜”阈值，V1 只判“贵/中性”。",
            "  - 历史各点：价格取当日实际成交价，股数取当时可见的封面流通股数（期末距取样日 ≤ 200 天），否则取最近一期加权稀释股数，"
            "并按申报日之后、取样日之前的拆股换算到取样日的股本口径（splits.csv：" + "；".join(
                f"{r.ticker} {r.ex_date} {r.kind}" for r in pd.read_csv(SPLITS).itertuples() if r.ticker in TARGETS and bool(r.is_split)) + "）；"
            "EV = 市值 + 债务 − 现金 − 短期投资 + 少数股东权益；TTM 只用 4 个连续季度或“全年 + 本年至今 − 上年同期”，只有全年数时期末距取样日 ≤ "
            f"{P['v1_stale_fy_days']} 天。当前点用 snapshot 的主上市地口径（_local 列，含封面日后的备考股数与现金）；两种算法在 {ASOF_S} 的差见 lenses.csv 的 v1_evs_histmethod_vs_snapshot。",
            "  - TSM：全部用新台币，历史市值 = 普通股数 × 2330.TW 收盘（tsm_local_daily.csv），不含 ADR 溢价（FUND §4.2、§4.3）。",
            f"- **V2 同业相对**：{len(POOL)} 只（18 只 + 同业 {len(PEERS)} 只：{'、'.join(PEERS)}）对 ln(EV/NTM 营收) 回归 ln(1 + NTM 营收增速) 与 TTM 利润率。"
            "EV 用转股口径（价内可转债与可转换优先股计为股权）的主上市地价格口径（ev_ifc_local；只有 TSM 与 ev_ifc 不同）。"
            f"利润率在营业利润率与毛利率中取调整 R² 较高者，本期为 **{v2['primary']}**。残差 ≥ +{P['v2_hi']:.2f} 记“贵”，≤ {P['v2_lo']:.2f} 记“便宜”。",
            f"- **V3 反向 DCF**：{P['v3_years']} 年，终值增长 {P['v3_gT']:.0%}，WACC = r + β × {P['v3_erp']:.0%}（下限 {P['v3_wacc_floor']:.0%}）。"
            f"r = 10 年期美债收益率 {f_pct(rate['r'], 2)}（{rate['date']}，{rate['source']}）。β 与 cc14 同法：{P['beta_weeks']} 周 W-FRI 对数收益对 SPY 的斜率，不足 {P['beta_min_weeks']} 周用 "
            f"{'、'.join(P['beta_peers'])} 的中位数，截到 [{P['beta_clip'][0]}, {P['beta_clip'][1]}]。"
            f"稳态 FCF 利润率 = min（本股 2019 年以来 TTM FCF 利润率峰值，同业 {len(PEERS)} 只峰值的 {P['v3_peer_pct']:.0f} 分位 {f_pct(Di['fcf_margin_peer_pctl'].iloc[0], 1)}），从第 1 年起适用；本股峰值不为正时用同业分位（偏离规格字面：字面的较小者为负，g* 无解，V3 只能记“无”；§0 稳健性列出按字面记“无”时的结论）。"
            "以 TTM 营收为第 0 年，FCF = 营收 × 稳态利润率，年末折现。g* 为使模型 EV 等于转股口径 EV（ev_ifc_local）的 10 年恒定复合增速。"
            f"g* ≥ {P['v3_g_abs']:.0%}，或 g* ≥ {P['v3_g_mult']:g} × 一致预期增速，记“贵”；规格没有给“便宜”阈值，V3 只判“贵/中性”。",
            "  - 一致预期增速 = (FY1 一致预期营收 ÷ TTM 营收)^(1/年数) − 1，年数为 TTM 期末到 FY1 期末。",
            f"  - V3 的“一致预期 DCF 价”：到 FY1 期末按一致预期增速，之后年增速从 FY1/FY0 − 1 向终值增长衰减，超额部分每 {P['v3_fade_half_life']:g} 年减半，其余假设同上。",
            f"- **V4 一致预期目标价**：现价 > 平均目标价记“贵”（规格注为弱）；现价 < {P['v4_cheap']:.2f} × 平均目标价记“便宜”。综合计数时 V4 的“贵”照计，稳健性一栏给出不计时的结论。TSM 的目标价与现价都是 ADS 美元。",
            f"- **V5 拉伸**（辅助）：现价 ≥ 200 日均线 × {P['v5_mult']:g} 且 252 个交易日涨幅 ≥ {P['v5_ret']:.0%}（总回报价格）。",
            "- **综合**：V1–V4 中 ≥ 3 项为“贵”，或 2 项为“贵”且 V5 成立，记偏贵；≥ 2 项为“便宜”且没有“贵”，记偏便宜；其余合理；可判定的项 < 2 记数据不足。",
            "- **合理价区间**：V2 同业回归隐含价与 V3 一致预期 DCF 价两点之间；高估幅度 = 估值口径现价 ÷ 区间中点 − 1。隐含 EV 换算每股时减去 EV 中的非股权部分，除以转股口径股数。"
            f"composite.csv 的 fair_low/fair_high/fair_mid 是报价口径（与现价、期权行权价同一单位）；TSM 的台股口径区间记在 fair_*_val，报价口径按 {ASOF_S} 的 ADR 溢价换算（假设溢价不变）。", ""]
    # V1 表
    out += ["## 2. 各视角的数字", "", "### 2.1 V1 本股历史", "",
            "| 代码 | 样本周数 | 跨度（年） | EV/Sales 现值 | 分位 | 历史中位数 | 相对中位数 | EV/Sales 判定 | P/E 现值 | P/E 分位 | P/E 相对中位数 | P/E 判定 | V1 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in TARGETS:
        l = Li.loc[t]
        pe_v = l["v1_pe_verdict"] + (f"（{l['v1_pe_note']}）" if l["v1_pe_note"] else "")
        out.append(f"| {t} | {int(l['v1_evs_n'])} | {f_num(l['v1_span_years'], 1)} | {f_num(l['v1_evs_cur'], 1)} | {f_num(l['v1_evs_pct'], 0)} | "
                   f"{f_num(l['v1_evs_median'], 1)} | {f_pct(l['v1_evs_vs_median'], 0, sign=True)} | {l['v1_evs_verdict']} | {f_num(l['v1_pe_cur'], 1)} | "
                   f"{f_num(l['v1_pe_pct'], 0)} | {f_pct(l['v1_pe_vs_median'], 0, sign=True)} | {pe_v} | {l['v1_verdict']} |")
    mx = L.loc[L["v1_evs_verdict"] != NA, "v1_evs_histmethod_vs_snapshot"].abs()
    if mx.notna().any():
        k = L.loc[mx.idxmax()]
        out.append("")
        out.append(f"时点一致算法在 {ASOF_S} 的 EV/Sales 与 snapshot 之差，绝对值最大的是 {k['ticker']}（{f_pct(k['v1_evs_histmethod_vs_snapshot'], 1, sign=True)}）"
                   "（只看 EV/Sales 可判定的名字）；差来自封面日后的股本变动（备考调整）与股数口径。")
    nonop = [t for t in TARGETS if bool(Li.loc[t, "v1_pe_nonop_flag"])]
    if nonop:
        out.append("")
        out.append("TTM 净利润不低于营业利润 1.25 倍、P/E 被营业外收益压低的：" + "、".join(
            f"{t}（{f_num(Li.loc[t, 'v1_ni_over_op'], 2)} 倍）" for t in nonop) + "。")
    sh = hist[(hist["valid"]) & (hist["split_factor"] > 1)] if len(hist) else hist
    if len(sh):
        out.append("")
        out.append("历史样本中按拆股换算股数的周：" + "；".join(
            f"{t} {len(g)} 周（{g['date'].min().date()} 至 {g['date'].max().date()}，倍数 {', '.join(f'{x:g}' for x in sorted(set(g['split_factor'])))}）"
            for t, g in sh.groupby("ticker")) + "。")
    out.append("")
    # V2
    res_p = v2["specs"][v2["primary"]]["res"]
    res_a = v2["specs"][v2["alt"]]["res"]
    cp = coef[coef["spec"].str.startswith("主规格")].set_index("term")
    out += ["### 2.2 V2 同业回归", "",
            f"主规格（{v2['primary']}）：n = {res_p['n']}，R² = {f_num(res_p['r2'], 3)}，调整 R² = {f_num(res_p['adj_r2'], 3)}，残差标准差 {f_num(res_p['resid_sd'], 3)}；"
            f"备选（{v2['alt']}）调整 R² = {f_num(res_a['adj_r2'], 3)}。两个解释变量的相关系数 {f_num(res_p['x_corr'], 2)}；残差 Shapiro–Wilk p = {f_num(res_p['shapiro_p'], 3)}。"
            + (f"主规格的调整 R² 低于 {P['v2_weak_adj_r2']:.2f}：增速与利润率几乎解释不了 29 只之间倍数的差异，V2 的残差近似于各股 ln(EV/NTM 营收) 相对 29 只平均水平的偏离，"
               "判定应按“相对同业平均贵或便宜”理解。" if res_p["adj_r2"] < P["v2_weak_adj_r2"] else ""), "",
            "| 项 | 系数 | OLS 标准误 | HC3 标准误 | t（OLS） | p |", "|---|---|---|---|---|---|"]
    for term, r in cp.iterrows():
        out.append(f"| {term} | {f_num(r['coef'], 3)} | {f_num(r['se_ols'], 3)} | {f_num(r['se_hc3'], 3)} | {f_num(r['t_ols'], 2)} | {f_num(r['p_ols'], 4)} |")
    out += ["", f"| 代码 | 组 | EV/NTM 营收 | NTM 增速 | {v2['primary']} | 拟合 | 残差 | 留一残差 | 杠杆 | Cook 距离 | 备选口径残差 | 判定 | 隐含价 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    alt_col = f"resid_alt_{v2['alt']}"
    for r in reg.sort_values("resid", ascending=False).itertuples():
        rr = r._asdict()
        out.append(f"| {r.ticker} | {r.group} | {f_num(r.ev_ntm_sales_ifc, 1)} | {f_pct(r.ntm_rev_growth, 0)} | {f_pct(rr[v2['primary']], 1)} | "
                   f"{f_num(r.fit, 2)} | {f_num(r.resid, 2)} | {f_num(r.loo_resid, 2)} | {f_num(r.leverage, 2)} | {f_num(r.cooks_d, 2)} | "
                   f"{f_num(rr[alt_col], 2)} | {r.verdict} | {f_num(r.implied_price)} |")
    big = reg[reg["cooks_d"] > 4 / len(reg)]
    out.append("")
    out.append(f"Cook 距离 > 4/n（{f_num(4 / len(reg), 3)}）的高影响点：{'、'.join(big['ticker']) if len(big) else '无'}。留一残差是该名字不参与拟合时的残差，高杠杆名字的样本内残差会偏向 0，两者并列供参考；判定按规格用样本内残差。")
    flip_loo = [t for t in TARGETS if t in set(reg["ticker"]) and
                verdict_v2(float(reg.set_index("ticker").loc[t, "loo_resid"])) != reg.set_index("ticker").loc[t, "verdict"]]
    out.append(f"18 只中按留一残差判定会不同的：{'、'.join(flip_loo) if flip_loo else '无'}。")
    out.append("")
    # V3
    out += ["### 2.3 V3 反向 DCF", "",
            "| 代码 | β（原始 → 采用） | β 来源 | WACC | 稳态 FCF 利润率 | 来源 | TTM FCF 利润率 | g* | 一致预期增速 | g* ÷ 一致预期 | 历史增速（年） | 一致预期路径 10 年复合 | 一致预期 DCF 价 | 判定 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in TARGETS:
        d = Di.loc[t]
        out.append(f"| {t} | {f_num(d['beta_raw'], 2)} → {f_num(d['beta_used'], 2)} | {d['beta_source']} | {f_pct(d['wacc'], 1)} | {f_pct(d['fcf_margin_ss'], 1)} | "
                   f"{d['fcf_margin_source']} | {f_pct(d['fcf_margin_ttm'], 1)} | {f_pct(d['g_star'], 1)} | {f_pct(d['g_cons'], 1)} | "
                   f"{f_num(d['g_star_over_g_cons'], 2)} | {f_pct(d['g_hist'], 1)}（{f_num(d['g_hist_span_years'], 1)}） | {f_pct(d['cons_path_cagr10'], 1)} | "
                   f"{f_num(d['price_at_cons'])} | {d['verdict']} |")
    capped = [t for t in TARGETS if Di.loc[t, "beta_raw"] > P["beta_clip"][1]]
    floored = [t for t in TARGETS if Di.loc[t, "wacc_raw"] < P["v3_wacc_floor"]]
    out.append("")
    out.append(f"18 只中 β 原始值高于上限 {P['beta_clip'][1]} 而被截断的：{'、'.join(capped) if capped else '无'}"
               f"（{len(capped)} 只，其 WACC = r + {P['beta_clip'][1] * P['v3_erp']:.0%}）；WACC 触及下限 {P['v3_wacc_floor']:.0%} 的：{'、'.join(floored) if floored else '无'}。")
    # 单因素敏感性：每只区间最宽的假设（reverse_dcf_tornado.csv）
    for tgt, nm in (("g_star", "g*"), ("price_at_cons", "一致预期 DCF 价")):
        tt = TOR[(TOR["target"] == tgt) & TOR["largest"]]
        cnt = tt.groupby("assumption")["ticker"].apply(list)
        out.append(f"每次只改一个假设（WACC {min(P['v3_grid_wacc_pp']) * 100:+.0f}/{max(P['v3_grid_wacc_pp']) * 100:+.0f}pp，终值增长 {min(P['v3_grid_gT']):.0%}/{max(P['v3_grid_gT']):.0%}，"
                   f"稳态利润率 {min(P['v3_grid_margin_mult']):g}×/{max(P['v3_grid_margin_mult']):g}×"
                   + (f"，衰减半衰期 {min(P['v3_grid_half_life']):g}/{max(P['v3_grid_half_life']):g} 年" if tgt == "price_at_cons" else "")
                   + f"）时，{nm}区间最宽的假设：" + "；".join(f"{a} {len(v)} 只（{'、'.join(v)}）" for a, v in cnt.sort_values(key=lambda x: -x.str.len()).items()) + "。")
    if loc:
        out.append("ADS 报价口径的 g*（只有 TSM 不同）：" + "；".join(
            f"{t} {f_pct(Di.loc[t, 'g_star_quote_basis'], 1)}（台股口径 {f_pct(Di.loc[t, 'g_star'], 1)}），判定“{Di.loc[t, 'verdict_quote_basis']}”" for t in loc) + "。")
    gg = grid[grid["kind"] == "g_star"]
    flip = []
    for t in TARGETS:
        g = gg[gg["ticker"] == t]
        base = Di.loc[t, "verdict"]
        share = float((g["verdict"] == base).mean()) if len(g) else np.nan
        flip.append((t, base, share, f_pct(g["g_star"].min(), 0), f_pct(g["g_star"].max(), 0)))
    out += ["", f"敏感性（reverse_dcf_sensitivity.csv）：WACC {', '.join(f'{x * 100:+.0f}pp' for x in P['v3_grid_wacc_pp'])} × 终值增长 "
            f"{', '.join(f_pct(x) for x in P['v3_grid_gT'])} × 稳态利润率 {', '.join(f'{x:g}×' for x in P['v3_grid_margin_mult'])}，共 "
            f"{len(P['v3_grid_wacc_pp']) * len(P['v3_grid_gT']) * len(P['v3_grid_margin_mult'])} 格。", "",
            "| 代码 | 基准判定 | 网格中与基准相同的比例 | g* 最小 | g* 最大 | g* 单因素区间最宽 | 一致预期 DCF 价（半衰期 × WACC 网格）最小 | 最大 | DCF 价单因素区间最宽 |",
            "|---|---|---|---|---|---|---|---|---|"]
    pc = grid[grid["kind"] == "price_at_cons"]
    lg = TOR[TOR["largest"]].set_index(["ticker", "target"])["assumption"]
    for t, base, share, lo, hi in flip:
        g = pc[pc["ticker"] == t]["price_at_cons"]
        out.append(f"| {t} | {base} | {f_pct(share, 0)} | {lo} | {hi} | {lg.get((t, 'g_star'), '无')} | {f_num(g.min()) if len(g) else '无'} | "
                   f"{f_num(g.max()) if len(g) else '无'} | {lg.get((t, 'price_at_cons'), '无')} |")
    out.append("")
    # V4、V5
    out += ["### 2.4 V4 目标价与 V5 拉伸", "",
            "| 代码 | 现价 | 平均目标价 | 分析师数 | 现价 ÷ 目标价 − 1 | V4 | 200 日均线倍数 | 252 日涨幅 | V5 |", "|---|---|---|---|---|---|---|---|---|"]
    for t in TARGETS:
        l = Li.loc[t]
        out.append(f"| {t} | {f_num(l['price'])} | {f_num(l['v4_pt_mean'])} | {int(l['v4_n_analysts'])} | {f_pct(l['v4_vs_pt'], 1, sign=True)} | {l['v4_verdict']} | "
                   f"{f_num(l['v5_px_over_sma'], 2)} | {f_pct(l['v5_ret252'], 0, sign=True)} | {l['v5_flag']} |")
    out.append("")
    # 逐名
    out += ["## 3. 逐名说明", ""]
    for t in TARGETS:
        out += [f"**{t}**　" + name_paragraph(t, Li.loc[t], Ci.loc[t], Di.loc[t], oth, NR, TOR, ATT, vlabels), ""]
    # 对照
    out += ["## 4. 与用户 2026-09-28 结论的对照", "",
            f"来源：{USER_SOURCE}。用户口径为 g = 09-25 现价 ÷ 基准合理价 − 1，g ≥ {USER_BAND:.0%} 高估，g ≤ −{USER_BAND:.0%} 低估，其余合理；用户没有给出合理价数值，"
            f"下表按用户的判定推出合理价 F 的范围（高估：F ≤ S/{1 + USER_BAND:.2f}；合理：S/{1 + USER_BAND:.2f} < F < S/{1 - USER_BAND:.2f}；低估：F ≥ S/{1 - USER_BAND:.2f}），"
            f"与本项的合理价区间并列。用户的结论覆盖最早的十只（{'、'.join(USER_0928)}）；其余八只不在其范围内。", "",
            f"| 代码 | 用户 09-28 | 09-25 收盘 | {ASOF_S} 收盘 | 期间涨跌 | 用户判定隐含的 F | 本项合理价区间 | 本项综合 | 综合与用户一致 | 按 ±15% 以中点衡量 | 中点口径一致 |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in TARGETS:
        c = Ci.loc[t]
        if c["user_0928"] == NA:
            continue
        out.append(f"| {t} | {c['user_0928']} | {f_num(c['user_px_0925'])} | {f_num(c['price'])} | {f_pct(c['px_chg_since_0925'], 1, sign=True)} | {c['user_implied_F']} | {f_num(c['fair_low'])}–{f_num(c['fair_high'])} | "
                   f"{c['verdict']} | {'是' if c['verdict_vs_user'] == '一致' else '否'} | {c['band_label_mid']} | {'是' if c['band_label_mid'] == c['user_0928'] else '否'} |")
    out.append("")
    um = C[C["user_0928"] != NA]
    out.append("说明：“按 ±15% 以中点衡量”只用本项合理价区间的中点套用户的阈值；本项的综合判定按 SPEC §2 的计票规则，两者可以不同。"
               f"用户判为高估的 {'、'.join(um.loc[um['user_0928'] == '高估', 'ticker'])} 中，本项综合为偏贵的："
               f"{'、'.join(um.loc[(um['user_0928'] == '高估') & (um['verdict'] == '偏贵'), 'ticker']) or '无'}；"
               f"用户判为合理或低估、本项综合为偏贵的：{'、'.join(um.loc[(um['user_0928'] != '高估') & (um['verdict'] == '偏贵'), 'ticker']) or '无'}。")
    if loc:
        out.append("TSM 的用户结论按 ADS 价格；本项按台股口径。" + "；".join(
            f"{t} 若把 ADR 溢价也算作高估，ADS 现价相对台股口径中点 {f_pct(Ci.loc[t, 'over_mid_incl_adr_premium'], 0, sign=True)}，±15% 口径为“{Ci.loc[t, 'band_label_mid_incl_adr_premium']}”" for t in loc if Ci.loc[t, 'user_0928'] != NA) + "。")
    out.append("")
    # 另一会话
    out += ["## 5. 与另一会话估值报告（research/valuation/，只读）的对照", ""]
    have = [t for t in oth["_tickers"] if t in TARGETS and t in oth]
    out.append(f"该目录的报告：{'、'.join(oth['_reports'])}。18 只中有报告的：{'、'.join(have) or '无'}"
               + (f"（{'、'.join(t for t in oth['_tickers'] if t not in TARGETS)} 不在 18 只内，不比较）" if any(t not in TARGETS for t in oth["_tickers"]) else "")
               + "。另一会话的价格日为 09-25，方法为 DCF、相对估值与目标价加权。")
    for t in have:
        out += other_rows(t, oth[t], Ci.loc[t], Di.loc[t], Li.loc[t], ATT)
    out.append("")
    # 局限
    out += ["## 6. 局限", "",
            f"- 一致预期与目标价只有 {ASOF_S} 后的一个 yfinance 快照，无法按历史时点检验 V4；EPS 预期多为非 GAAP。",
            "- V3 的稳态利润率从第 1 年起适用，对亏损或资本开支大的名字偏有利于现价（g* 偏低、DCF 价偏高）；本股峰值不为正的名字改用同业分位，见 reverse_dcf.csv 的 fcf_margin_source。"
            + ("本期本股峰值不为正的：" + "、".join(t for t in TARGETS if not (np.isfinite(Di.loc[t, 'fcf_margin_own_peak']) and Di.loc[t, 'fcf_margin_own_peak'] > 0)) + "。"
               if any(not (np.isfinite(Di.loc[t, 'fcf_margin_own_peak']) and Di.loc[t, 'fcf_margin_own_peak'] > 0) for t in TARGETS) else ""),
            f"- V3 的一致预期 DCF 价对衰减速度敏感：半衰期 {', '.join(f'{x:g}' for x in P['v3_grid_half_life'])} 年的结果见 reverse_dcf_sensitivity.csv（kind = price_at_cons）与 §2.3 末表。",
            f"- V2 只有 {len(POOL)} 个样本，增速极高的名字杠杆大；留一残差与 Cook 距离并列。",
            "- V1 对上市不满两年或有结构断点的名字记“无”；HBM 2025 年前只有全年数，TTM 滞后至多一年余。",
            f"- TSM 的台股口径与 ADS 口径相差 {ASOF_S} 的 ADR 溢价；ADR 溢价本身随时间变化（FUND §4.3），按 ADS 价格算的历史倍数会混入溢价的变化，所以 V1 只用台股口径。",
            f"- r 取自 yfinance ^TNX；与另一会话存档的 FRED DGS10 在 {rate.get('fred_overlap_days', 0)} 个重叠日的最大差 {f_num(rate.get('fred_max_abs_diff_pp', np.nan), 3)} 个百分点（最后重叠日 {rate.get('fred_last_overlap', '无')}）。",
            f"- yfinance：{YF_NOTE}。", ""]
    out += ["## 7. 文件", "",
            "- `research/cc14/sell/valuation/lenses.csv`、`composite.csv`、`peer_regression.csv`、`peer_regression_coef.csv`、`reverse_dcf.csv`、"
            "`reverse_dcf_sensitivity.csv`、`reverse_dcf_tornado.csv`（单因素敏感性）、`near_threshold.csv`（临界检查）、"
            "`v3_vs_other_session.csv`（与另一会话对照的单项替换）、`v1_history.csv`、`run_manifest.json`。",
            "- 复算：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/valuation.py`（不联网；^TNX 已存档）。",
            "- 测试：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_valuation.py`。", ""]
    return "\n".join(out)


# ================================================================== 主流程
def user_implied_F(u: str, s0925: float) -> str:
    if u == "高估":
        return f"F ≤ {s0925 / (1 + USER_BAND):,.2f}"
    if u == "合理":
        return f"{s0925 / (1 + USER_BAND):,.2f} < F < {s0925 / (1 - USER_BAND):,.2f}"
    if u == "低估":
        return f"F ≥ {s0925 / (1 - USER_BAND):,.2f}"
    return NA


def build() -> dict:
    started = now_utc()
    OUT.mkdir(parents=True, exist_ok=True)
    s = load_snapshot()
    long = load_long()
    rate = rate10y()
    # V1
    hists, v1 = [], {}
    for t in TARGETS:
        h = v1_history(long, t)
        hists.append(h)
        v1[t] = v1_judge(h, s.loc[t])
    hist = pd.concat(hists, ignore_index=True)
    # V2
    v2 = v2_run(s)
    reg, coef = v2_tables(s, v2)
    regi = reg.set_index("ticker")
    # V3
    dcf, grid = v3_run(s, rate)
    dcfi = dcf.set_index("ticker")
    oth = other_session()
    px0925 = SD.load_prices("close_raw", TARGETS).loc[:USER_0928_PRICE_DATE].iloc[-1]
    Lrows, Crows, near_rows = [], [], []
    for t in TARGETS:
        r = s.loc[t]
        v4 = verdict_v4(float(r["price"]), float(r["pt_mean"]))
        v5 = v5_calc(t)
        L = {"ticker": t, "price": r["price"], "price_val": price_val(r), **v1[t],
             "v2_spec": v2["primary"], "v2_resid": regi.loc[t, "resid"], "v2_loo_resid": regi.loc[t, "loo_resid"],
             "v2_resid_alt": regi.loc[t, f"resid_alt_{v2['alt']}"], "v2_hi": P["v2_hi"], "v2_lo": P["v2_lo"],
             "v2_verdict": regi.loc[t, "verdict"], "v2_verdict_alt": regi.loc[t, "verdict_alt"], "v2_implied_price": regi.loc[t, "implied_price"],
             "v2_verdict_loo": verdict_v2(float(regi.loc[t, "loo_resid"])),
             "v2_resid_quote_basis": regi.loc[t, "resid_rob_ev_quote"],
             "v3_g_star": dcfi.loc[t, "g_star"], "v3_g_cons": dcfi.loc[t, "g_cons"], "v3_g_hist": dcfi.loc[t, "g_hist"],
             "v3_wacc": dcfi.loc[t, "wacc"], "v3_fcf_margin_ss": dcfi.loc[t, "fcf_margin_ss"],
             "v3_g_abs": P["v3_g_abs"], "v3_g_mult": P["v3_g_mult"], "v3_verdict": dcfi.loc[t, "verdict"], "v3_rule": dcfi.loc[t, "verdict_rule"],
             "v4_pt_mean": r["pt_mean"], "v4_n_analysts": r["pt_n_analysts"], "v4_vs_pt": r["price"] / r["pt_mean"] - 1,
             "v4_cheap_mult": P["v4_cheap"], "v4_verdict": v4,
             **v5, "v5_mult": P["v5_mult"], "v5_ret_min": P["v5_ret"],
             "v1_pct_hi": P["v1_pct_hi"], "v1_over_median": P["v1_over_median"], "v1_min_points": P["v1_min_points"]}
        Lrows.append(L)
        lens = [L["v1_verdict"], L["v2_verdict"], L["v3_verdict"], L["v4_verdict"]]
        f5 = v5["v5_flag"]
        verdict, ne, nc, na = composite(lens, f5)
        gm2 = grid[(grid["ticker"] == t) & (grid["kind"] == "g_star") & np.isclose(grid["wacc_offset"], -0.02) &
                   np.isclose(grid["g_terminal"], P["v3_gT"]) & np.isclose(grid["margin_mult"], 1.0)]
        v3m2 = gm2["verdict"].iloc[0] if len(gm2) else NA
        # ADS 报价口径：V2 用 ev_ifc 重新拟合 29 只（TSM 的 y 改变，其余经系数间接改变），V3 用 ev_ifc 求 g*（只有 TSM 不同）
        v2q = verdict_v2(float(regi.loc[t, "resid_rob_ev_quote"]))
        own_pk = float(dcfi.loc[t, "fcf_margin_own_peak"])
        nonpos = not (np.isfinite(own_pk) and own_pk > 0)
        # 各稳健性改法下的四项判定（每种只改一处）
        var_lens = {"verdict_no_v4": lens[:3] + [NEU if lens[3] == EXP else lens[3]],
                    "verdict_v2_alt": [lens[0], L["v2_verdict_alt"], lens[2], lens[3]],
                    "verdict_v1_either": [L["v1_verdict_either"]] + lens[1:],
                    "verdict_v3_wacc_m2": [lens[0], lens[1], v3m2, lens[3]],
                    "verdict_quote_basis": [lens[0], v2q, dcfi.loc[t, "verdict_quote_basis"], lens[3]],
                    # 规格字面：稳态利润率 = min(本股峰值, 同业 75 分位)；本股峰值 ≤ 0 时为负，g* 无解，V3 记“无”
                    "verdict_v3_nonpos_na": [lens[0], lens[1], NA if nonpos else lens[2], lens[3]]}
        var_v = {k: composite(v, f5)[0] for k, v in var_lens.items()}
        # 临界检查：基准下逐条翻转；对综合结论被某改法改变的，再在该改法下逐条翻转
        hits = near_hits(pd.Series(L))
        for h in hits:
            near_rows.append({"ticker": t, "under_variant": "", **h, "composite_now": verdict, "composite_flip": apply_hit(lens, f5, h)})
        for col, vl in var_lens.items():
            if var_v[col] == verdict:
                continue
            for h in hits:
                if h["lens"] != "V5" and vl[SLOT[h["lens"]]] != lens[SLOT[h["lens"]]]:
                    continue      # 该改法本身改了这一项，基准下的翻转不适用
                near_rows.append({"ticker": t, "under_variant": col, **h, "composite_now": var_v[col], "composite_flip": apply_hit(vl, f5, h)})
        flips = [h for h in hits if apply_hit(lens, f5, h) != verdict]
        var_chg = [col for col in var_lens if var_v[col] != verdict]
        p2, p3 = float(regi.loc[t, "implied_price"]), float(dcfi.loc[t, "price_at_cons"])
        lo, hi, mid, note = fair_range(p2, p3)
        pv = price_val(r)
        q = float(r["price"]) / pv                                  # ADS 报价 ÷ 估值口径价（TSM 为 1 + ADR 溢价；其余为 1）
        over = pv / mid - 1 if np.isfinite(mid) and mid > 0 else np.nan
        over_q = float(r["price"]) / mid - 1 if np.isfinite(mid) and mid > 0 else np.nan   # ADS 价 ÷ 台股口径中点
        u = USER_0928.get(t, NA)
        s0925 = float(px0925[t])
        o = oth.get(t)
        o_over = o["price"] / o["mid"] - 1 if o else np.nan
        Crows.append({"ticker": t, "price": r["price"], "price_val": pv, "quote_over_val": q,
                      "V1": lens[0], "V2": lens[1], "V3": lens[2], "V4": lens[3], "V5": v5["v5_flag"],
                      "n_exp": ne, "n_cheap": nc, "n_avail": na, "verdict": verdict,
                      "verdict_no_v4": var_v["verdict_no_v4"], "verdict_v2_alt": var_v["verdict_v2_alt"],
                      "verdict_v1_either": var_v["verdict_v1_either"],
                      "v3_verdict_wacc_m2": v3m2, "verdict_v3_wacc_m2": var_v["verdict_v3_wacc_m2"],
                      "v2_verdict_quote_basis": v2q, "v3_verdict_quote_basis": dcfi.loc[t, "verdict_quote_basis"],
                      "verdict_quote_basis": var_v["verdict_quote_basis"],
                      "v3_own_peak_nonpos": nonpos, "verdict_v3_nonpos_na": var_v["verdict_v3_nonpos_na"],
                      "near_threshold": "；".join(f"{h['condition']} {fmt_hit_value(h)}：{h['lens']} {h['lens_now']}→{h['lens_flip']}，"
                                                 f"综合 {apply_hit(lens, f5, h)}" for h in hits),
                      "near_flip_changes_verdict": len(flips) > 0,
                      "variant_changes_verdict": "、".join(var_chg),
                      "borderline": bool(flips or var_chg),
                      "price_v2": p2, "price_v3_cons": p3, "fair_note": note,
                      # fair_low/high/mid：报价口径（与 price、期权行权价同一单位；TSM 按 10-02 的 ADR 溢价从台股口径换算，假设溢价不变）
                      "fair_low": lo * q, "fair_high": hi * q, "fair_mid": mid * q,
                      # fair_*_val：估值口径（V2、V3 隐含价所在的口径；TSM 为台股价折成每 ADS 美元）
                      "fair_low_val": lo, "fair_high_val": hi, "fair_mid_val": mid,
                      "fair_basis_val": "台股价折成每 ADS 美元" if abs(q - 1) > 1e-9 else f"{ASOF_S} 收盘",
                      "over_mid": over, "price_vs_fair_high": pv / hi - 1 if np.isfinite(hi) and hi > 0 else np.nan,
                      "over_mid_incl_adr_premium": over_q, "band_label_mid_incl_adr_premium": user_label_band(over_q),
                      "band_label_mid": user_label_band(over),
                      "user_0928": u, "user_px_0925": s0925, "user_implied_F": user_implied_F(u, s0925),
                      "px_chg_since_0925": r["price"] / s0925 - 1,
                      "user_match": (user_label_band(over) == u) if u != NA else np.nan,
                      "verdict_as_user_label": TO_USER.get(verdict, NA),
                      "verdict_vs_user": ("一致" if TO_USER.get(verdict) == u else "不一致") if u != NA else NA,
                      "other_session_label": o["label"] if o else NA, "other_session_asof": o["asof"] if o else "",
                      "other_session_price": o["price"] if o else np.nan, "other_session_mid": o["mid"] if o else np.nan,
                      "other_session_low": o["low"] if o else np.nan, "other_session_high": o["high"] if o else np.nan,
                      "other_session_over_mid": o_over, "other_session_band_label": user_label_band(o_over) if o else NA,
                      "other_session_wacc": o["wacc"] if o else np.nan, "other_session_dcf_pw": o["dcf_pw"] if o else np.nan,
                      "other_session_source": o["source"] if o else ""})
    L = pd.DataFrame(Lrows)
    C = pd.DataFrame(Crows)
    NR = pd.DataFrame(near_rows, columns=["ticker", "under_variant", "lens", "condition", "value", "threshold", "gap", "tol",
                                          "lens_now", "lens_flip", "composite_now", "composite_flip"])
    TOR = v3_tornado(s, dcf)
    ATT = v3_attribution(s, dcf, oth)
    paths = {"lenses": OUT / "lenses.csv", "composite": OUT / "composite.csv", "peer_regression": OUT / "peer_regression.csv",
             "peer_regression_coef": OUT / "peer_regression_coef.csv", "reverse_dcf": OUT / "reverse_dcf.csv",
             "reverse_dcf_sensitivity": OUT / "reverse_dcf_sensitivity.csv", "v1_history": OUT / "v1_history.csv",
             "near_threshold": OUT / "near_threshold.csv", "reverse_dcf_tornado": OUT / "reverse_dcf_tornado.csv",
             "v3_vs_other_session": OUT / "v3_vs_other_session.csv",
             "doc": OUT / "VALUATION.md"}
    NR.to_csv(paths["near_threshold"], index=False)
    TOR.to_csv(paths["reverse_dcf_tornado"], index=False)
    ATT.to_csv(paths["v3_vs_other_session"], index=False)
    L.to_csv(paths["lenses"], index=False)
    C.to_csv(paths["composite"], index=False)
    reg.to_csv(paths["peer_regression"], index=False)
    coef.to_csv(paths["peer_regression_coef"], index=False)
    dcf.to_csv(paths["reverse_dcf"], index=False)
    grid.to_csv(paths["reverse_dcf_sensitivity"], index=False)
    hist.to_csv(paths["v1_history"], index=False)
    paths["doc"].write_text(render(L, C, dcf, reg, coef, v2, rate, oth, hist, grid, NR, TOR, ATT), encoding="utf-8")
    write_manifest(paths, started, rate, v2, oth)
    return {"L": L, "C": C, "reg": reg, "dcf": dcf, "near": NR, "tornado": TOR, "attr": ATT}


def write_manifest(paths: dict, started: str, rate: dict, v2: dict, oth: dict) -> None:
    tnx = ROOT / rate["archive"]
    other = []
    for t in oth.get("_tickers", []):
        if t in oth:
            other += [oth[t]["json"], oth[t]["md"]]
    ins = ([VAL / "snapshot.csv", VAL / "fundamentals_long.csv", TSM_LOCAL, SPLITS, SD.REFRESH / "prices_daily.csv",
            SD.REFRESH / "ticker_meta.csv", SD.REFRESH / "trading_calendar.csv", FRED_DGS10] + other
           + sorted(p for p in tnx.iterdir() if p.is_file()))
    code = [Path(__file__).resolve(), ROOT / "src/cc14/sell/data.py", ROOT / "src/cc14/sell/fundamentals.py",
            ROOT / "src/cc14/model/common.py", ROOT / "src/cc14/calc.py"]
    pp = {k: (list(v) if isinstance(v, tuple) else v) for k, v in P.items()}
    m = {"schema": "cc14-sell-valuation-manifest/2", "script": "src/cc14/sell/valuation.py", "spec": "research/cc14/sell/SPEC.md v0.2 §2",
         "asof": str(ASOF.date()), "started_at_utc": started, "finished_at_utc": now_utc(),
         "python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
         "targets": TARGETS, "peers": PEERS, "pool_n": len(POOL),
         "parameters": pp, "rate": rate, "v2_primary": v2["primary"], "user_0928": USER_0928, "user_0928_source": USER_SOURCE,
         "user_band": USER_BAND, "local_price_tickers": sorted(LOCAL_PRICE_TICKERS),
         "code": {rel(p): sha256(p) for p in code},
         "inputs": {rel(p): sha256(p) for p in ins if Path(p).exists()},
         "outputs": {rel(p): sha256(p) for p in paths.values()},
         "yf_http_note": YF_NOTE}
    (OUT / "run_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch-rate", action="store_true", help="抓取 ^TNX 存档（已有完整存档时跳过）")
    a = ap.parse_args(argv)
    if a.fetch_rate:
        fetch_rate()
    r = build()
    C = r["C"]
    print(C[["ticker", "V1", "V2", "V3", "V4", "V5", "verdict", "fair_low", "fair_high", "over_mid", "user_0928", "other_session_label"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
