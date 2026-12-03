"""cc_overvalued 统一估值协议的共用库（纯计算，只读 raw 数据与项目已有 CSV）。

协议（十只一致；个股差异只能放在 configs/<T>.json 里并写理由）：
  视角 A 自身历史：主指标当前值在自身可得历史（配置窗口）中的分位；有效历史 < 3 年记 N/A。
      ≥80 分位 above，≤20 below；隐含合理价 = 把主指标拉回窗口 20/50/80 分位时的价格。
  视角 B 同业（成长调整）：远期倍数对远期增速的同业截面回归，或 PEG；
      溢价（对数）超过 max(残差标准差, ln1.2) 投 above，反向投 below；区间 = 公允倍数 × e^(±阈值)。
  视角 C 内在：反向 DCF（求现价隐含的 10 年营收或 FCF 年复合增速）+ 熊/基/牛三情景 FCFF DCF；
      现价 > 牛 above，< 熊 below；区间 = [熊, 牛]，中值 = 基准。
      WACC：rf = ^TNX 最新收盘（取不到用 4.2%），ERP 5%，beta = 2 年周收益对 SPY 回归并限制在 [0.8, 2.0]，
      债务按税后成本加权；永续增长 3%。
  合成：中值 = 各投票视角中值的中位数；区间 = 交集，交集为空取并集并降一级置信度。
  判定：高估 = 现价 > 区间上沿 且 ≥2 个视角 above 且 否决项全部已检查且都未触发；
        低估 = 现价 < 区间下沿 且 ≥2 个视角 below；其余合理；只有一个视角可投票时只能判合理（该视角 within）
        或数据不足（该视角 above/below）；没有视角可投票时数据不足。
  否决项：(a) 财报或重大公告后 7 个交易日内；(b) 近 90 日 NTM EPS 一致预期纯上修 > 10%。

入口：value_ticker(ticker) → 协议 JSON（dict）；write_result(result)。详细 API 见 src/cc_overvalued/README.md。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
PKG = Path(__file__).resolve().parent
RAW_YF = ROOT / "data" / "cc_overvalued" / "raw" / "yf"
CONFIG_DIR = PKG / "configs"
OUT_DIR = ROOT / "research" / "cc_overvalued" / "valuation"
PRICES_CLOSE = ROOT / "data" / "prices_close.csv"
EARNINGS_DATES = ROOT / "data" / "earnings_dates.csv"

PROTOCOL = {
    "version": "cc_overvalued-protocol v1 (2026-09-28)",
    "valuation_date": "2026-09-25",
    # A
    "lens_a_min_years": 3.0,
    "trading_days_per_year": 252,
    "lens_a_hi": 80.0,
    "lens_a_lo": 20.0,
    "lens_a_min_window_obs": 120,
    # B
    "lens_b_min_premium": math.log(1.2),
    "lens_b_min_regression": 5,
    "lens_b_min_peg": 3,
    # C
    "erp": 0.05,
    "rf_fallback": 0.042,
    "beta_weeks": 104,
    "beta_min_weeks": 52,
    "beta_bounds": (0.8, 2.0),
    "g_perp": 0.03,
    "dcf_years": 10,
    "kd_spread_bounds": (0.0, 0.06),
    "kd_default_spread": 0.02,
    # 否决项
    "veto_event_sessions": 7,
    "veto_revision_days": 90,
    "veto_revision_threshold": 0.10,
}
VOTES = ("above", "within", "below")
NA = "N/A"
FX_SYMBOL = {"TWD": "TWD=X", "CAD": "CAD=X", "KRW": "KRW=X", "JPY": "JPY=X", "EUR": "EUR=X"}

# 报表科目（yfinance 行名，按优先级）
K_REVENUE = ["Total Revenue", "Operating Revenue"]
K_OPINC = ["Operating Income", "Total Operating Income As Reported"]
K_DA = ["Reconciled Depreciation", "Depreciation And Amortization In Income Statement",
        "Depreciation Amortization Depletion"]
K_FCF = ["Free Cash Flow"]
K_OCF = ["Operating Cash Flow"]
K_CAPEX = ["Capital Expenditure"]
K_INTEREST = ["Interest Expense", "Interest Expense Non Operating"]
K_PRETAX = ["Pretax Income"]
K_SHARES = ["Ordinary Shares Number", "Share Issued"]
K_DEBT = ["Total Debt"]
K_CASH = ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"]
K_MINORITY = ["Minority Interest"]
K_PREFERRED = ["Preferred Stock"]


# ---------------------------------------------------------------- 通用小工具
def safe_dir(t: str) -> str:
    return t.replace("^", "_").replace("=", "_").replace("/", "_")


def rel(p: Path | str) -> str:
    p = Path(p)
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fnum(x) -> float | None:
    """转 float；NaN/None/非数 → None。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def ts(x) -> pd.Timestamp:
    return pd.Timestamp(x).tz_localize(None) if pd.Timestamp(x).tzinfo else pd.Timestamp(x)


def jsonable(o):
    if o is pd.NaT:
        return None
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (np.floating, float)):
        v = float(o)
        return v if math.isfinite(v) else None
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp, dt.date, dt.datetime)):
        return pd.Timestamp(o).strftime("%Y-%m-%d")
    return o


# ---------------------------------------------------------------- raw 读取
_MANIFEST_CACHE: dict = {}


def load_manifest(root: Path = RAW_YF) -> dict:
    key = str(root)
    if key not in _MANIFEST_CACHE:
        p = root / "_manifest.json"
        _MANIFEST_CACHE[key] = json.loads(p.read_text()) if p.exists() else {}
    return _MANIFEST_CACHE[key]


class Raw:
    """一个代码的 raw/yf 目录（只读）。缺文件返回 None，不抛错。"""

    def __init__(self, ticker: str, root: Path = RAW_YF):
        self.ticker = ticker
        self.root = root
        self.dir = root / safe_dir(ticker)
        self._cache: dict = {}
        self.used: set[str] = set()

    def exists(self) -> bool:
        return (self.dir / "info.json").exists()

    def _path(self, name: str) -> Path:
        return self.dir / name

    def retrieved_at(self, name: str) -> str | None:
        ent = load_manifest(self.root).get("tickers", {}).get(self.ticker, {})
        return ent.get("files", {}).get(name, {}).get("retrieved_at_utc")

    def info(self) -> dict:
        if "info" not in self._cache:
            p = self._path("info.json")
            self._cache["info"] = json.loads(p.read_text()) if p.exists() else {}
            if p.exists():
                self.used.add("info.json")
        return self._cache["info"]

    def table(self, name: str) -> pd.DataFrame | None:
        if name not in self._cache:
            p = self._path(name + ".csv")
            df = None
            if p.exists():
                df = pd.read_csv(p, index_col=0)
                self.used.add(name + ".csv")
            self._cache[name] = df
        return self._cache[name]

    def history(self) -> pd.DataFrame | None:
        if "history" not in self._cache:
            p = self._path("history.csv")
            df = None
            if p.exists():
                df = pd.read_csv(p, index_col=0, parse_dates=True)
                df.index = pd.DatetimeIndex(df.index)
                self.used.add("history.csv")
            self._cache["history"] = df
        return self._cache["history"]

    def price_targets(self) -> dict:
        p = self._path("analyst_price_targets.json")
        if p.exists():
            self.used.add("analyst_price_targets.json")
            return json.loads(p.read_text())
        return {}

    def earnings_dates(self) -> pd.DataFrame | None:
        return self.table("earnings_dates")

    def sources(self) -> list[dict]:
        return [{"what": f"yfinance {self.ticker} {n}", "url_or_file": rel(self._path(n)),
                 "retrieved_at": self.retrieved_at(n)} for n in sorted(self.used)]


def load_config(ticker: str, config_dir: Path = CONFIG_DIR) -> dict:
    p = config_dir / f"{ticker}.json"
    cfg = json.loads(p.read_text())
    cfg["_path"] = rel(p)
    cfg["_sha256"] = sha256_file(p)
    return cfg


_PRICES: dict = {}


def project_prices() -> pd.DataFrame:
    """data/prices_close.csv（复权收盘，含 SPY）。"""
    if "p" not in _PRICES:
        df = pd.read_csv(PRICES_CLOSE, index_col=0, parse_dates=True)
        df.index = pd.DatetimeIndex(df.index)
        _PRICES["p"] = df
    return _PRICES["p"]


def us_sessions(asof: str | pd.Timestamp | None = None) -> pd.DatetimeIndex:
    idx = project_prices()["SPY"].dropna().index
    return idx if asof is None else idx[idx <= ts(asof)]


def project_earnings(ticker: str) -> list[dict]:
    if not EARNINGS_DATES.exists():
        return []
    df = pd.read_csv(EARNINGS_DATES)
    df = df[df["ticker"] == ticker]
    return [{"date": r.date, "timing": r.timing, "what": "财报", "source": f"data/earnings_dates.csv（{r.source}）"}
            for r in df.itertuples()]


# ---------------------------------------------------------------- 报表工具
def stmt_series(df: pd.DataFrame | None, keys: Iterable[str]) -> pd.Series:
    """按优先级取第一个存在的科目，返回按期末日期升序、去 NaN 的序列。"""
    if df is None:
        return _ts_series({})
    for k in keys:
        if k in df.index:
            s = pd.to_numeric(df.loc[k], errors="coerce")
            if isinstance(s, pd.DataFrame):
                s = s.iloc[0]
            s.index = pd.DatetimeIndex(pd.to_datetime(s.index))
            s = s.dropna().sort_index()
            if len(s):
                return s
    return _ts_series({})


def _ts_series(d: dict) -> pd.Series:
    """{日期: 值} → 按日期升序的序列；空字典也返回 DatetimeIndex，避免与 Timestamp 比较出错。"""
    if not d:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    return pd.Series(d, dtype=float).sort_index()


def ttm_points(raw: Raw, keys: list[str], stmt: str) -> pd.Series:
    """TTM 流量点（期末 → 值）：年报每期一个点；季报连续 4 季（相邻间隔 70–110 天）求和。

    stmt ∈ {"income", "cashflow"}。季报点与年报点同一期末时用季报求和值。
    """
    out: dict = {}
    a = stmt_series(raw.table(f"{stmt}_annual"), keys)
    for d, v in a.items():
        out[d] = float(v)
    q = stmt_series(raw.table(f"{stmt}_quarterly"), keys)
    dates = list(q.index)
    for i in range(3, len(dates)):
        win = dates[i - 3:i + 1]
        gaps = [(win[j + 1] - win[j]).days for j in range(3)]
        if all(70 <= g <= 110 for g in gaps):
            out[dates[i]] = float(q.loc[win].sum())
    return _ts_series(out)


def balance_points(raw: Raw, keys: list[str]) -> pd.Series:
    out: dict = {}
    for name in ("balance_annual", "balance_quarterly"):
        s = stmt_series(raw.table(name), keys)
        for d, v in s.items():
            out[d] = float(v)
    return _ts_series(out)


def latest_point(s: pd.Series, asof=None) -> tuple[float | None, pd.Timestamp | None]:
    if asof is not None:
        s = s[s.index <= ts(asof)]
    if not len(s):
        return None, None
    return float(s.iloc[-1]), s.index[-1]


def report_events(raw: Raw, ticker: str) -> list[dict]:
    """财报事件：raw earnings_dates（yfinance，含时间）+ 项目 data/earnings_dates.csv。"""
    ev = []
    ed = raw.earnings_dates()
    if ed is not None and "date_local" in ed.columns:
        for _, r in ed.iterrows():
            hh = int(str(r.get("time_local", "00:00"))[:2] or 0)
            timing = "BMO" if hh < 12 else "AMC"
            ev.append({"date": r["date_local"], "timing": timing, "what": "财报",
                       "source": rel(raw._path("earnings_dates.csv")),
                       "reported": fnum(r.get("Reported EPS")) is not None})
    seen = {e["date"] for e in ev}
    for e in project_earnings(ticker):
        if e["date"] not in seen:
            ev.append(e)
    return ev


def effective_dates(period_ends: Iterable[pd.Timestamp], events: list[dict], sessions: pd.DatetimeIndex,
                    fallback_days: int = 60) -> dict:
    """报表期末 → 生效交易日：期末后 120 天内第一次财报的反应交易日；否则期末 + fallback_days。"""
    evd = sorted({(ts(e["date"]), e.get("timing", "BMO")) for e in events})
    out = {}
    for pe in period_ends:
        eff = None
        for d, timing in evd:
            if pe < d <= pe + pd.Timedelta(days=120):
                eff = reaction_session(d, timing, sessions)
                break
        if eff is None:
            cand = sessions[sessions >= pe + pd.Timedelta(days=fallback_days)]
            eff = cand[0] if len(cand) else None
        out[pe] = eff
    return out


def reaction_session(date, timing: str, sessions: pd.DatetimeIndex) -> pd.Timestamp | None:
    """财报/公告的第一个反应交易日：盘前或盘中 = 当日（或其后第一个交易日）；盘后 = 下一个交易日。"""
    d = ts(date)
    if str(timing).upper() == "AMC":
        c = sessions[sessions > d]
    else:
        c = sessions[sessions >= d]
    return c[0] if len(c) else None


def step_on_sessions(points: dict, sessions: pd.DatetimeIndex) -> pd.Series:
    """{生效日: 值} → 交易日上的阶梯序列（生效日之前为 NaN）。"""
    s = pd.Series(np.nan, index=sessions, dtype=float)
    for d, v in sorted((k, v) for k, v in points.items() if k is not None):
        s.loc[s.index >= d] = v
    return s


def split_events(raw: Raw) -> list[tuple[pd.Timestamp, float]]:
    h = raw.history()
    if h is None or "Stock Splits" not in h.columns:
        return []
    s = h["Stock Splits"]
    return [(d, float(v)) for d, v in s[s > 0].items()]


def split_adjust_shares(shares: pd.Series, splits: list[tuple[pd.Timestamp, float]]) -> tuple[pd.Series, list[str]]:
    """把报表股数调到最新拆股口径。报表是否已按拆股重述不确定，用启发式：
    对期末之后的每次拆股，若"股数 × 比例"比"股数"更接近最新一期股数（对数距离），就乘上比例。"""
    if not len(shares):
        return shares, []
    latest = float(shares.iloc[-1])
    out = shares.copy()
    notes = []
    for d, v in shares.items():
        adj = float(v)
        for sd, ratio in splits:
            if sd > d and ratio > 0:
                if abs(math.log(adj * ratio / latest)) < abs(math.log(adj / latest)):
                    adj *= ratio
                    notes.append(f"{d.date()} 股数按 {sd.date()} 拆股 ×{ratio:g}")
        out.loc[d] = adj
    return out, notes


# ---------------------------------------------------------------- 汇率
def fx_series(ccy: str, root: Path = RAW_YF) -> pd.Series | None:
    """每 1 美元兑多少 ccy 的日序列（USD 返回 None 表示恒为 1）。"""
    if ccy in (None, "", "USD"):
        return None
    sym = FX_SYMBOL.get(ccy)
    if sym is None:
        raise ValueError(f"没有 {ccy} 的汇率代码")
    h = Raw(sym, root).history()
    if h is None:
        raise ValueError(f"缺汇率 raw：{sym}")
    return h["Close"].dropna()


def fx_rate(from_ccy: str, to_ccy: str, asof, root: Path = RAW_YF) -> float:
    """1 单位 from_ccy 折多少 to_ccy（取 asof 当日或之前最近收盘）。"""
    if from_ccy == to_ccy:
        return 1.0

    def per_usd(c):
        s = fx_series(c, root)
        if s is None:
            return 1.0
        s = s[s.index <= ts(asof)]
        return float(s.iloc[-1])

    return per_usd(to_ccy) / per_usd(from_ccy)


# ---------------------------------------------------------------- 基础数学
def percentile_rank(values: Iterable[float], x: float) -> float:
    """x 在 values 中的分位（0–100）：(小于的个数 + 0.5 × 相等的个数) / n × 100。"""
    v = np.asarray([a for a in values if a is not None and math.isfinite(a)], dtype=float)
    if not len(v):
        return float("nan")
    return float((np.sum(v < x) + 0.5 * np.sum(v == x)) / len(v) * 100.0)


def ntm_weight(fy1_end, asof) -> float:
    """NTM 日历化权重 w = FY1 剩余天数 / 365，限制在 [0, 1]；FY1 已结束（未公布）时为 0。"""
    d = (ts(fy1_end) - ts(asof)).days
    return float(min(max(d / 365.0, 0.0), 1.0))


def calendarize(v_fy1: float | None, v_fy2: float | None, w: float) -> float | None:
    if v_fy2 is None or (w > 0 and v_fy1 is None):
        return None
    return (w * v_fy1 if w > 0 else 0.0) + (1 - w) * v_fy2


def weekly_beta(stock: pd.Series, market: pd.Series, end, weeks: int = 104) -> dict:
    """周收益（周五收盘）OLS 斜率，取 end 之前最近 `weeks` 周。"""
    s = stock.dropna()
    m = market.dropna()
    s = s[s.index <= ts(end)].resample("W-FRI").last()
    m = m[m.index <= ts(end)].resample("W-FRI").last()
    r = pd.concat([s.pct_change(fill_method=None), m.pct_change(fill_method=None)], axis=1).dropna()
    r = r.iloc[-weeks:]
    n = len(r)
    if n < 3:
        return {"beta_raw": None, "n_weeks": n, "start": None, "end": None}
    x = r.iloc[:, 1].values
    y = r.iloc[:, 0].values
    b = float(np.cov(y, x, ddof=1)[0, 1] / np.var(x, ddof=1))
    return {"beta_raw": b, "n_weeks": n, "start": r.index[0], "end": r.index[-1]}


def clip(x: float, lo: float, hi: float) -> float:
    return float(min(max(x, lo), hi))


def wacc_calc(rf: float, beta: float, erp: float, equity_value: float, debt_value: float,
              kd_pre: float, tax_rate: float) -> dict:
    """WACC = E/(D+E)·(rf + β·ERP) + D/(D+E)·kd·(1−t)。"""
    ke = rf + beta * erp
    kd_after = kd_pre * (1 - tax_rate)
    tot = equity_value + max(debt_value, 0.0)
    we = equity_value / tot if tot > 0 else 1.0
    wd = 1 - we
    return {"rf": rf, "beta": beta, "erp": erp, "ke": ke, "kd_pre": kd_pre, "tax_rate_debt": tax_rate,
            "kd_after": kd_after, "equity_value": equity_value, "debt_value": debt_value,
            "we": we, "wd": wd, "wacc": we * ke + wd * kd_after}


# ---------------------------------------------------------------- DCF（FCFF，按财年）
def revenue_path(fy1_rev: float, consensus_growth: list[float], scenario: dict, years: int, g_perp: float) -> tuple[list, list]:
    """营收路径 FY1..FY{years}。

    consensus_growth：FY2、（可选）FY3 的一致预期增速。scenario：
      fy1_scale（默认 1）；growth_scale（对一致预期增速乘数，默认 1）；
      growth_override（显式增速列表，从 FY2 起，替代一致预期）；
      decay_to_perp_by_year（显式期之后线性衰减到永续增速的年份，默认 = years）。
    返回 (营收列表, 增速列表)，增速列表第 k 项是 FY(k+1) 的增速，FY1 为 None。
    """
    s = scenario or {}
    g_exp = s.get("growth_override")
    if g_exp is None:
        g_exp = [g * s.get("growth_scale", 1.0) for g in consensus_growth]
    g_exp = [float(g) for g in g_exp]
    by = int(s.get("decay_to_perp_by_year", years))
    by = max(min(by, years), len(g_exp) + 1)
    growth: list = [None]
    last = g_exp[-1] if g_exp else g_perp
    k_last = len(g_exp) + 1  # 最后一个显式增速所在的财年序号
    for k in range(2, years + 1):
        if k - 2 < len(g_exp):
            g = g_exp[k - 2]
        elif k <= by:
            g = last + (g_perp - last) * (k - k_last) / (by - k_last) if by > k_last else g_perp
        else:
            g = g_perp
        growth.append(g)
    rev = [fy1_rev * s.get("fy1_scale", 1.0)]
    for g in growth[1:]:
        rev.append(rev[-1] * (1 + g))
    return rev, growth


def margin_path(m0: float, m_target: float, ramp_years: int, years: int) -> list[float]:
    """FCF 率从起点线性走到目标（第 ramp_years 年到达），之后持平。第 1 年 = 起点向目标走 1 步。"""
    ramp = max(int(ramp_years), 1)
    return [m0 + (m_target - m0) * min(k / ramp, 1.0) for k in range(1, years + 1)]


def fy_times(fy1_end, asof, years: int) -> tuple[list[float], list[float]]:
    """各财年末距 asof 的年数与该财年计入的比例（FY1 只计剩余部分；已结束则为 0）。"""
    t1 = (ts(fy1_end) - ts(asof)).days / 365.25
    frac1 = clip(t1, 0.0, 1.0)
    t_end = [t1 + k for k in range(years)]
    fracs = [frac1] + [1.0] * (years - 1)
    return t_end, fracs


def dcf_fcff(revenues: list[float], margins: list[float], t_end: list[float], fracs: list[float],
             wacc: float, g_perp: float) -> dict:
    """FCFF = 营收 × FCF 率 × 计入比例；期中折现；终值 = FY_N 营收 ×(1+g)× FY_N FCF 率 /(WACC−g)。"""
    if wacc <= g_perp:
        raise ValueError(f"WACC {wacc:.4f} ≤ 永续增长 {g_perp:.4f}")
    rows = []
    pv = 0.0
    for r, m, te, f in zip(revenues, margins, t_end, fracs):
        fcff = r * m * f
        tm = max(te - f / 2.0, 0.0)
        d = (1 + wacc) ** (-tm)
        pv += fcff * d
        rows.append({"revenue": r, "fcf_margin": m, "fraction": f, "fcff": fcff, "t_mid": tm, "pv": fcff * d})
    tv = revenues[-1] * (1 + g_perp) * margins[-1] / (wacc - g_perp)
    pv_tv = tv * (1 + wacc) ** (-max(t_end[-1], 0.0))
    ev = pv + pv_tv
    return {"ev": ev, "pv_explicit": pv, "tv": tv, "pv_tv": pv_tv,
            "tv_share": pv_tv / ev if ev > 0 else None, "rows": rows}


def equity_per_share(ev: float, bridge_net: float, shares: float) -> float:
    """每股价值 = (EV − 净调整项) / 股数；净调整项 = Σ(ev_sign × 金额)，即 EV − 股权价值。"""
    return (ev - bridge_net) / shares


def ev_from_price(price: float, shares: float, bridge_net: float) -> float:
    return price * shares + bridge_net


def price_from_ev(ev: float, shares: float, bridge_net: float) -> float:
    return (ev - bridge_net) / shares


def dcf_scenario_value(inp: dict, scenario: dict) -> dict:
    """inp：fy1_rev, consensus_growth, fcf_margin_start, fy1_end, asof, wacc, g_perp, years,
    bridge_net, shares, margin_ramp_years。scenario：见 revenue_path，另含 fcf_margin_target、margin_ramp_years。"""
    years = inp.get("years", PROTOCOL["dcf_years"])
    rev, growth = revenue_path(inp["fy1_rev"], inp["consensus_growth"], scenario, years, inp["g_perp"])
    ramp = scenario.get("margin_ramp_years", inp.get("margin_ramp_years", 5))
    m = margin_path(inp["fcf_margin_start"], scenario["fcf_margin_target"], ramp, years)
    t_end, fracs = fy_times(inp["fy1_end"], inp["asof"], years)
    d = dcf_fcff(rev, m, t_end, fracs, inp["wacc"], inp["g_perp"])
    d["per_share"] = equity_per_share(d["ev"], inp["bridge_net"], inp["shares"])
    d["growth"] = growth
    d["revenue_cagr_10y"] = (rev[-1] / rev[0]) ** (1 / (years - 1)) - 1 if rev[0] > 0 else None
    return d


def solve_monotone(f: Callable[[float], float], lo: float, hi: float, tol: float = 1e-7, it: int = 200) -> float | None:
    """二分法求 f(x)=0（要求 f(lo)、f(hi) 异号）。无解返回 None。"""
    flo, fhi = f(lo), f(hi)
    if not (math.isfinite(flo) and math.isfinite(fhi)) or flo * fhi > 0:
        return None
    for _ in range(it):
        mid = (lo + hi) / 2
        fm = f(mid)
        if abs(fm) < tol or (hi - lo) < tol:
            return mid
        if flo * fm <= 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def reverse_dcf_revenue(price: float, inp: dict, base_scenario: dict, lo: float = -0.5, hi: float = 3.0) -> dict:
    """反向 DCF（营收驱动）：FY1 用一致预期，FY2..FY10 用同一个年增速 g（其后永续 3%），FCF 率按基准情景；
    求使每股价值 = 现价的 g。返回 g 与对应的 FY1→FY10 营收年复合增速（与 g 相同）。"""
    years = inp.get("years", PROTOCOL["dcf_years"])

    def f(g):
        sc = dict(base_scenario)
        sc["growth_override"] = [g] * (years - 1)
        return dcf_scenario_value(inp, sc)["per_share"] - price

    g = solve_monotone(f, lo, hi)
    return {"driver": "revenue", "implied_cagr": g, "bounds": [lo, hi],
            "note": None if g is not None else f"在 [{lo}, {hi}] 内无解（现价高于/低于该区间两端的价值）"}


def reverse_dcf_fcf(price: float, fcf0: float, inp: dict, lo: float = -0.5, hi: float = 3.0) -> dict:
    """反向 DCF（FCF 驱动）：FCF 从 fcf0（TTM）起按年增速 g 走 10 年，其后永续 3%；
    第 k 年现金流在 k−0.5 年折现，终值在第 10 年末。求使每股价值 = 现价的 g。"""
    years = inp.get("years", PROTOCOL["dcf_years"])
    w, gp = inp["wacc"], inp["g_perp"]
    if fcf0 is None or fcf0 <= 0:
        return {"driver": "fcf", "implied_cagr": None, "bounds": [lo, hi],
                "note": "TTM FCF ≤ 0，FCF 驱动的反向 DCF 无意义"}

    def value(g):
        pv = sum(fcf0 * (1 + g) ** k * (1 + w) ** (-(k - 0.5)) for k in range(1, years + 1))
        tv = fcf0 * (1 + g) ** years * (1 + gp) / (w - gp)
        return pv + tv * (1 + w) ** (-years)

    target_ev = ev_from_price(price, inp["shares"], inp["bridge_net"])
    g = solve_monotone(lambda g: value(g) - target_ev, lo, hi)
    return {"driver": "fcf", "implied_cagr": g, "bounds": [lo, hi], "fcf0": fcf0,
            "note": None if g is not None else f"在 [{lo}, {hi}] 内无解"}


# ---------------------------------------------------------------- 同业回归 / PEG
def peer_regression(mults: list[float], growths: list[float], g_target: float) -> dict:
    """ln(倍数) = a + b·ln(1+g) 的 OLS；b ≤ 0 时置 0（同业不给增长溢价，公允倍数 = 同业几何均值）。
    残差标准差按 n−2 自由度。"""
    y = np.log(np.asarray(mults, float))
    x = np.log1p(np.asarray(growths, float))
    n = len(y)
    b = float(np.cov(x, y, ddof=1)[0, 1] / np.var(x, ddof=1)) if np.var(x) > 0 else 0.0
    clamped = b <= 0
    if clamped:
        b = 0.0
    a = float(y.mean() - b * x.mean())
    resid = y - (a + b * x)
    dof = max(n - (1 if clamped else 2), 1)
    sd = float(math.sqrt(np.sum(resid ** 2) / dof))
    fair = math.exp(a + b * math.log1p(g_target))
    return {"method": "regression", "a": a, "b": b, "b_clamped_to_zero": clamped, "n": n,
            "resid_sd": sd, "fair_multiple": fair}


def peer_peg(mults: list[float], growths: list[float], g_target: float) -> dict:
    """PEG = 倍数 /(100·g)；公允倍数 = 同业 PEG 中位数 × 100·g_target；离散度 = ln(PEG) 标准差（n−1）。"""
    peg = np.asarray(mults, float) / (100 * np.asarray(growths, float))
    med = float(np.median(peg))
    sd = float(np.std(np.log(peg), ddof=1)) if len(peg) > 1 else float("nan")
    return {"method": "peg", "median_peg": med, "n": len(peg), "resid_sd": sd,
            "fair_multiple": med * 100 * g_target}


def lens_b_vote(actual_mult: float, fair_mult: float, resid_sd: float) -> dict:
    thr = max(resid_sd if resid_sd is not None and math.isfinite(resid_sd) else 0.0, PROTOCOL["lens_b_min_premium"])
    prem = math.log(actual_mult / fair_mult)
    vote = "above" if prem > thr else ("below" if prem < -thr else "within")
    return {"premium_log": prem, "premium_pct": math.exp(prem) - 1, "threshold_log": thr,
            "threshold_pct": math.exp(thr) - 1, "vote": vote}


# ---------------------------------------------------------------- 否决项
def event_window_check(events: list[dict], sessions: pd.DatetimeIndex, asof, n: int | None = None) -> dict:
    """(a) 财报/重大公告后 n 个交易日内：反应交易日（盘后公告为下一交易日）到估值日（含两端）的交易日数 k，
    1 ≤ k ≤ n 即触发。同时报下一次已知事件。"""
    n = n or PROTOCOL["veto_event_sessions"]
    asof = ts(asof)
    sess = sessions[sessions <= asof]
    hits, last, nxt = [], None, None
    for e in sorted(events, key=lambda e: ts(e["date"])):
        d = ts(e["date"])
        if d <= asof:
            rs = reaction_session(d, e.get("timing", "BMO"), sessions)
            if rs is None or rs > asof:
                k = 0
            else:
                k = int(np.sum((sess >= rs) & (sess <= asof)))
            rec = {**e, "reaction_session": rs, "sessions_since": k}
            last = rec
            if 1 <= k <= n:
                hits.append(rec)
        elif nxt is None:
            fut = sessions[(sessions > asof) & (sessions <= d)]
            if len(sessions) and d <= sessions[-1]:
                nxt = {**e, "sessions_until": int(len(fut))}
            else:  # 日历只到估值日：按工作日估算（未剔除假日）
                nxt = {**e, "sessions_until": int(np.busday_count((asof + pd.Timedelta(days=1)).date(),
                                                                  (d + pd.Timedelta(days=1)).date())),
                       "sessions_until_note": "按工作日估算，未剔除假日"}
    return {"triggered": bool(hits), "window_sessions": n, "hits": hits, "last_event": last, "next_event": nxt}


def revision_check(eps_trend: pd.DataFrame | None, w: float, threshold: float | None = None,
                   basis: str = "ntm") -> dict:
    """(b) 近 90 日一致预期 EPS 纯上修：用当前 NTM 权重 w 同时组合"现在"和"90 天前"的 FY1/FY2 预期，
    NTM_now / NTM_90d − 1 > 阈值 即触发（剔除时间滚动带来的机械上移）。
    NTM 不可算（任一值 ≤ 0 或缺失）时退到 FY2，再退到 FY1；都不可算记 None（未能检查）。"""
    threshold = threshold if threshold is not None else PROTOCOL["veto_revision_threshold"]
    if eps_trend is None or "90daysAgo" not in eps_trend.columns:
        return {"triggered": None, "basis": None, "note": "缺 eps_trend"}

    def g(period, col):
        return fnum(eps_trend.loc[period, col]) if period in eps_trend.index else None

    c1, p1 = g("0y", "current"), g("0y", "90daysAgo")
    c2, p2 = g("+1y", "current"), g("+1y", "90daysAgo")
    out = {"fy1_now": c1, "fy1_90d": p1, "fy2_now": c2, "fy2_90d": p2, "w": w, "threshold": threshold,
           "fy1_rev": (c1 / p1 - 1) if c1 and p1 and p1 > 0 and c1 > 0 else None,
           "fy2_rev": (c2 / p2 - 1) if c2 and p2 and p2 > 0 and c2 > 0 else None}
    ntm_now = calendarize(c1, c2, w)
    ntm_90 = calendarize(p1, p2, w)
    out["ntm_now"], out["ntm_90d"] = ntm_now, ntm_90
    out["basis_requested"] = basis
    if basis in ("fy2", "fy1"):
        val = out[f"{basis}_rev"]
        out["basis"], out["revision"] = basis.upper(), val
        out["triggered"] = None if val is None else bool(val > threshold)
        if val is None:
            out["note"] = f"配置要求 {basis.upper()} 口径，但该期 EPS 为负或缺失"
        return out
    if ntm_now and ntm_90 and ntm_now > 0 and ntm_90 > 0 and (w == 0 or (c1 > 0 and p1 > 0)) and c2 > 0 and p2 > 0:
        out["basis"], out["revision"] = "NTM", ntm_now / ntm_90 - 1
    elif out["fy2_rev"] is not None:
        out["basis"], out["revision"] = "FY2", out["fy2_rev"]
    elif out["fy1_rev"] is not None:
        out["basis"], out["revision"] = "FY1", out["fy1_rev"]
    else:
        out["basis"], out["revision"] = None, None
        out["triggered"] = None
        out["note"] = "EPS 为负或缺失，EPS 上修无法计算；可在配置 vetoes.revision_manual 里补分母上修数据"
        return out
    out["triggered"] = bool(out["revision"] > threshold)
    return out


# ---------------------------------------------------------------- 合成与判定
def _downgrade(c: str) -> str:
    return {"高": "中", "中": "低", "低": "低"}[c]


def synthesize(price: float, lenses: list[dict], vetoes: list[dict]) -> dict:
    """协议合成与判定（纯函数，测试覆盖）。lenses 每项需含 vote、implied_fair_low/mid/high。"""
    voting = [l for l in lenses if l.get("vote") in VOTES and l.get("implied_fair_mid") is not None]
    votes = [l["vote"] for l in voting]
    n = len(voting)
    res = {"n_votes": n, "votes": {l["name"]: l.get("vote") for l in lenses}}
    if n == 0:
        return {**res, "verdict": "数据不足", "confidence": "低", "fair_low": None, "fair_mid": None,
                "fair_high": None, "gap_mid_pct": None, "range_method": None,
                "reason": "没有可投票的视角"}
    mid = float(np.median([l["implied_fair_mid"] for l in voting]))
    lows = [l["implied_fair_low"] for l in voting]
    highs = [l["implied_fair_high"] for l in voting]
    lo, hi = max(lows), min(highs)
    method = "intersection"
    if lo > hi:
        lo, hi, method = min(lows), max(highs), "union"
    cnt = {v: votes.count(v) for v in VOTES}
    top = max(cnt.values())
    conf = "高" if (n == 3 and top == 3) else ("中" if top >= 2 else "低")
    if method == "union":
        conf = _downgrade(conf)
    triggered = [v["name"] for v in vetoes if v.get("triggered") is True]
    unchecked = [v["name"] for v in vetoes if v.get("triggered") is None]

    if n == 1:
        v = votes[0]
        verdict = "合理" if v == "within" else "数据不足"
        reason = f"只有一个视角可投票（{voting[0]['name']} = {v}），协议不允许判高估"
        conf = "低"
    elif cnt["above"] >= 2 and price > hi:
        if triggered:
            verdict, reason = "合理", f"{cnt['above']} 个视角 above 且现价高于区间上沿，但否决项触发：{', '.join(triggered)}"
        elif unchecked:
            verdict, reason = "合理", f"{cnt['above']} 个视角 above 且现价高于区间上沿，但否决项未能检查：{', '.join(unchecked)}"
        else:
            verdict, reason = "高估", f"{cnt['above']} 个视角 above，现价高于区间上沿，否决项均未触发"
    elif cnt["below"] >= 2 and price < lo:
        verdict, reason = "低估", f"{cnt['below']} 个视角 below，现价低于区间下沿"
    else:
        verdict = "合理"
        reason = (f"投票 above {cnt['above']} / within {cnt['within']} / below {cnt['below']}；"
                  f"现价 {'高于上沿' if price > hi else ('低于下沿' if price < lo else '在区间内')}")
    in_range = bool(lo <= mid <= hi)
    if not in_range:
        reason += "；注意：中值（各视角中值的中位数）落在合成区间外，视角之间分歧大"
    return {**res, "verdict": verdict, "confidence": conf, "fair_low": lo, "fair_mid": mid, "fair_high": hi,
            "gap_mid_pct": price / mid - 1 if mid else None, "range_method": method, "reason": reason,
            "mid_in_range": in_range, "vetoes_triggered": triggered, "vetoes_unchecked": unchecked}


# ---------------------------------------------------------------- 个股上下文
class Ctx:
    """一只股票的计算上下文：配置、raw、价格、股本、EV 桥、一致预期。"""

    def __init__(self, ticker: str, cfg: dict | None = None, raw_root: Path = RAW_YF, asof: str | None = None):
        self.ticker = ticker
        self.cfg = cfg or load_config(ticker)
        self.asof = ts(asof or self.cfg.get("valuation_date") or PROTOCOL["valuation_date"])
        self.raw_root = raw_root
        self.raw = Raw(ticker, raw_root)
        if not self.raw.exists():
            raise FileNotFoundError(f"缺 raw：{self.raw.dir}")
        self.info = self.raw.info()
        self.price_ccy = self.info.get("currency") or "USD"
        self.fin_ccy = self.info.get("financialCurrency") or self.price_ccy
        self.notes: list[str] = []
        self.assumptions: list[str] = []
        self.sources: list[dict] = []
        self._price()
        self._shares()
        self._bridge()
        self.fwd = forward_snapshot(self.raw, self.asof, raw_root, target_ctx=self)

    # 价格：项目 data/prices_close.csv（与既有研究一致）；缺时用 raw history Close
    def _price(self):
        p = None
        src = self.cfg.get("price_source", "data/prices_close.csv")
        if src == "data/prices_close.csv" and self.ticker in project_prices().columns:
            s = project_prices()[self.ticker].dropna()
            s = s[s.index <= self.asof]
            p, d = float(s.iloc[-1]), s.index[-1]
            self.sources.append({"what": "估值基准日收盘价", "url_or_file": "data/prices_close.csv",
                                 "retrieved_at": "2026-09-27（data/README.md）"})
        if p is None:
            h = self.raw.history()["Close"].dropna()
            h = h[h.index <= self.asof]
            p, d = float(h.iloc[-1]), h.index[-1]
        self.price, self.price_date = p, d
        if d != self.asof:
            self.notes.append(f"价格日期 {d.date()} ≠ 估值日 {self.asof.date()}")

    def _shares(self):
        sc = self.cfg.get("shares", {}) or {}
        basic = sc.get("basic", "yf_implied")
        if basic == "yf_implied":
            mc, rp = fnum(self.info.get("marketCap")), fnum(self.info.get("regularMarketPrice"))
            basic_n = mc / rp
            self.share_basis = f"yfinance marketCap / regularMarketPrice = {mc:,.0f} / {rp} （全部股类合计，价格单位口径）"
        else:
            basic_n = float(basic)
            self.share_basis = f"配置 shares.basic = {basic_n:,.0f}（{sc.get('basic_source', '')}）"
        items = []
        econ = basic_n
        for it in sc.get("items", []) or []:
            inc = bool(it.get("include", False))
            n = float(it.get("shares", 0) or 0)
            items.append({**it, "included": inc})
            if inc:
                econ += n
        self.shares_basic, self.shares_econ, self.share_items = basic_n, econ, items

    def _bridge(self):
        """EV 桥：EV = 市值 + Σ(ev_sign × 金额)。自动项取最新一期资产负债表（yfinance），配置项可覆盖或排除。"""
        bc = self.cfg.get("bridge", {}) or {}
        items: list[dict] = []
        excl = set(bc.get("exclude_auto", []) or [])
        manual_names = {i["name"] for i in bc.get("items", []) or []}
        if bc.get("auto_from_yf", True):
            items += [i for i in auto_bridge(self.raw, self.asof) if i["name"] not in excl and i["name"] not in manual_names]
        for it in bc.get("items", []) or []:
            it = dict(it)
            it.setdefault("currency", self.price_ccy)
            it.setdefault("include", True)
            it["source_kind"] = "config"
            items.append(it)
        net = 0.0
        debt_like = 0.0
        for it in items:
            fx = fx_rate(it.get("currency") or self.fin_ccy, self.price_ccy, self.asof, self.raw_root)
            it["value_price_ccy"] = float(it["value"]) * fx
            if it.get("include", True):
                net += it["ev_sign"] * it["value_price_ccy"]
                if it.get("kind") in ("debt", "lease"):
                    debt_like += it["value_price_ccy"]
        self.bridge_items, self.bridge_net, self.debt_value = items, net, debt_like
        self.mcap = self.price * self.shares_econ
        self.ev = self.mcap + net


def auto_bridge(raw: Raw, asof) -> list[dict]:
    info = raw.info()
    fin = info.get("financialCurrency") or info.get("currency") or "USD"
    out = []
    for name, keys, sign, kind in (("total_debt", K_DEBT, +1, "debt"),
                                   ("cash_and_st_investments", K_CASH, -1, "cash"),
                                   ("minority_interest", K_MINORITY, +1, "minority"),
                                   ("preferred_stock_book", K_PREFERRED, +1, "preferred")):
        s = balance_points(raw, keys)
        v, d = latest_point(s, asof)
        if v is None or v == 0:
            continue
        out.append({"name": name, "value": v, "currency": fin, "ev_sign": sign, "kind": kind, "include": True,
                    "category": "事实", "source": f"yfinance {raw.ticker} balance sheet（{'/'.join(keys[:1])}）期末 {d.date()}",
                    "source_kind": "auto_yf", "period_end": d})
    return out


def detect_revenue_estimate_ccy(raw: Raw, asof) -> tuple[str, str]:
    """revenue_estimate 的币种：yearAgoRevenue(0y) 与最近年报营收之比 ≈1 → 财报币种；≈汇率 → 交易币种。"""
    info = raw.info()
    fin = info.get("financialCurrency") or info.get("currency") or "USD"
    px = info.get("currency") or "USD"
    if fin == px:
        return fin, "财报币种 = 交易币种"
    re = raw.table("revenue_estimate")
    ya = fnum(re.loc["0y", "yearAgoRevenue"]) if re is not None and "0y" in re.index and "yearAgoRevenue" in re.columns else None
    ann = stmt_series(raw.table("income_annual"), K_REVENUE)
    if ya is None or not len(ann):
        return fin, "无法核对，按财报币种"
    r = ya / float(ann.iloc[-1])
    if 0.8 <= r <= 1.25:
        return fin, f"yearAgoRevenue / 年报营收 = {r:.3f} → 财报币种 {fin}"
    fx = fx_rate(fin, px, asof, raw.root)
    if 0.8 <= r / fx <= 1.25:
        return px, f"yearAgoRevenue / 年报营收 = {r:.3f} ≈ 汇率 {fx:.4f} → 交易币种 {px}"
    return fin, f"比值 {r:.3f} 无法判别，按财报币种 {fin}"


def fy1_end_date(raw: Raw) -> tuple[pd.Timestamp | None, str]:
    """FY1（yfinance '0y'）截止日 = 最近一期年报期末 + 1 年（与 info.nextFiscalYearEnd 交叉核对）。"""
    ann = stmt_series(raw.table("income_annual"), K_REVENUE)
    info = raw.info()
    nfy = info.get("nextFiscalYearEnd")
    nfy_d = pd.Timestamp(dt.datetime.fromtimestamp(nfy, dt.timezone.utc).date()) if nfy else None
    if len(ann):
        d = ann.index[-1] + pd.DateOffset(years=1)
        note = f"最近年报期末 {ann.index[-1].date()} + 1 年"
        if nfy_d is not None and abs((nfy_d - d).days) > 20:
            note += f"；info.nextFiscalYearEnd = {nfy_d.date()}，不一致，以年报推算为准"
        return d, note
    if nfy_d is not None:
        return nfy_d, "info.nextFiscalYearEnd"
    return None, "无法确定"


def forward_snapshot(raw: Raw, asof, raw_root: Path = RAW_YF, target_ctx: Ctx | None = None) -> dict:
    """远期口径快照：价格、市值、EV、FY1/FY2 EPS 与营收、NTM、增速。

    目标股（target_ctx）用配置的股本与 EV 桥；同业用 yfinance 隐含股数与自动 EV 桥（统一规则）。"""
    info = raw.info()
    px_ccy = info.get("currency") or "USD"
    out = {"ticker": raw.ticker, "price_ccy": px_ccy, "fin_ccy": info.get("financialCurrency") or px_ccy}
    h = raw.history()
    if target_ctx is not None:
        price, pdate = target_ctx.price, target_ctx.price_date
        shares, bridge_net = target_ctx.shares_econ, target_ctx.bridge_net
        out["bridge_basis"] = "配置"
    else:
        if h is None:
            raise ValueError("缺 history")
        c = h["Close"].dropna()
        c = c[c.index <= ts(asof)]
        price, pdate = float(c.iloc[-1]), c.index[-1]
        mc, rp = fnum(info.get("marketCap")), fnum(info.get("regularMarketPrice"))
        if not mc or not rp:
            raise ValueError("info 缺 marketCap/regularMarketPrice")
        shares = mc / rp
        bridge_net = 0.0
        for it in auto_bridge(raw, asof):
            bridge_net += it["ev_sign"] * it["value"] * fx_rate(it["currency"], px_ccy, asof, raw_root)
        out["bridge_basis"] = "yfinance 自动（总债务 + 少数股东权益 + 优先股账面 − 现金及短投）"
    out.update(price=price, price_date=pdate, shares=shares, mcap=price * shares, bridge_net=bridge_net,
               ev=price * shares + bridge_net)
    fy1_end, fy_note = fy1_end_date(raw)
    w = ntm_weight(fy1_end, asof) if fy1_end is not None else None
    out.update(fy1_end=fy1_end, fy1_end_note=fy_note, w=w)
    ee, re = raw.table("earnings_estimate"), raw.table("revenue_estimate")

    def gv(df, per, col):
        return fnum(df.loc[per, col]) if df is not None and per in df.index and col in df.columns else None

    out.update(eps_fy1=gv(ee, "0y", "avg"), eps_fy2=gv(ee, "+1y", "avg"), eps_fy0=gv(ee, "0y", "yearAgoEps"),
               eps_n_analysts=gv(ee, "+1y", "numberOfAnalysts"))
    rccy, rnote = detect_revenue_estimate_ccy(raw, asof)
    rfx = fx_rate(rccy, px_ccy, asof, raw_root)
    r1, r2, r0 = gv(re, "0y", "avg"), gv(re, "+1y", "avg"), gv(re, "0y", "yearAgoRevenue")
    out.update(rev_ccy=rccy, rev_ccy_note=rnote, rev_fx_to_price=rfx,
               rev_fy1=r1 * rfx if r1 else None, rev_fy2=r2 * rfx if r2 else None, rev_fy0=r0 * rfx if r0 else None)
    out["eps_ntm"] = calendarize(out["eps_fy1"], out["eps_fy2"], w) if w is not None else None
    out["rev_ntm"] = calendarize(out["rev_fy1"], out["rev_fy2"], w) if w is not None else None
    return out


def growth_of(snap: dict, source: str, kind: str) -> float | None:
    """远期增速。source ∈ {eps, revenue}；kind ∈ {fy2_over_fy1, cagr_fy0_fy2}。"""
    a0, a1, a2 = (snap["eps_fy0"], snap["eps_fy1"], snap["eps_fy2"]) if source == "eps" else \
        (snap["rev_fy0"], snap["rev_fy1"], snap["rev_fy2"])
    if kind == "fy2_over_fy1":
        return a2 / a1 - 1 if a1 and a2 and a1 > 0 and a2 > 0 else None
    if kind == "cagr_fy0_fy2":
        return math.sqrt(a2 / a0) - 1 if a0 and a2 and a0 > 0 and a2 > 0 else None
    raise ValueError(kind)


def multiple_of(snap: dict, metric: str, period: str) -> float | None:
    """metric ∈ {pe_fwd, ev_sales_fwd, ps_fwd}；period ∈ {ntm, fy1, fy2}。"""
    if metric == "pe_fwd":
        d = {"ntm": snap["eps_ntm"], "fy1": snap["eps_fy1"], "fy2": snap["eps_fy2"]}[period]
        return snap["price"] / d if d and d > 0 else None
    d = {"ntm": snap["rev_ntm"], "fy1": snap["rev_fy1"], "fy2": snap["rev_fy2"]}[period]
    if not d or d <= 0:
        return None
    if metric == "ev_sales_fwd":
        return snap["ev"] / d if snap["ev"] > 0 else None
    if metric == "ps_fwd":
        return snap["mcap"] / d
    raise ValueError(metric)


def price_from_multiple(snap: dict, metric: str, period: str, m: float) -> float:
    if metric == "pe_fwd":
        d = {"ntm": snap["eps_ntm"], "fy1": snap["eps_fy1"], "fy2": snap["eps_fy2"]}[period]
        return m * d
    d = {"ntm": snap["rev_ntm"], "fy1": snap["rev_fy1"], "fy2": snap["rev_fy2"]}[period]
    if metric == "ev_sales_fwd":
        return price_from_ev(m * d, snap["shares"], snap["bridge_net"])
    return m * d / snap["shares"]


# ---------------------------------------------------------------- 视角 A
def lens_a(ctx: Ctx) -> dict:
    c = ctx.cfg.get("lens_a", {}) or {}
    metric = c.get("metric", "pe")
    window = int(c.get("window_days", 756))
    min_den = float(c.get("min_denominator", 0.0))
    hstart = c.get("history_start")
    name = "A 自身历史"
    base = {"name": name, "metric": None, "current": None, "reference": None, "implied_fair_low": None,
            "implied_fair_mid": None, "implied_fair_high": None, "vote": NA, "data_depth": None, "notes": ""}
    h = ctx.raw.history()
    px = h["Close"].dropna()
    px = px[px.index <= ctx.asof]
    sessions = px.index
    events = report_events(ctx.raw, ctx.ticker)
    notes = list(filter(None, [c.get("notes")]))
    if metric == "pe":
        ttm = ttm_eps_from_reports(ctx.raw, sessions)
        denom = ttm
        series = px / denom.where(denom > min_den)
        label = "P / TTM 调整后 EPS（Yahoo 历史 Reported EPS 四季滚动和；价格为拆股调整、未做分红调整的收盘价）"
        den_now = fnum(denom.iloc[-1])

        def to_price(m):
            return m * den_now
    elif metric in ("ev_sales", "ev_ebit", "ev_ebitda"):
        keys = {"ev_sales": K_REVENUE, "ev_ebit": K_OPINC, "ev_ebitda": None}[metric]
        if metric == "ev_ebitda":
            op = ttm_points(ctx.raw, K_OPINC, "income")
            da = ttm_points(ctx.raw, K_DA, "income")
            flow = (op + da).dropna()
        else:
            flow = ttm_points(ctx.raw, keys, "income")
        eff = effective_dates(flow.index, events, sessions)
        denom = step_on_sessions({eff[d]: v for d, v in flow.items()}, sessions)
        evh = ev_history(ctx, px, events)
        series = evh["ev_fin"] / denom.where(denom > min_den)
        label = {"ev_sales": "EV / TTM 营收", "ev_ebit": "EV / TTM 经营利润（Operating Income，不含非经营损益）",
                 "ev_ebitda": "EV / TTM EBITDA（经营利润 + 折旧摊销）"}[metric] + \
            "（EV = 拆股调整收盘价 × 报表股数 + 总债务 + 少数股东权益 + 优先股 − 现金及短投，报表项按财报日生效）"
        den_now = fnum(denom.iloc[-1])
        nd_now, sh_now, fx_now = (fnum(evh[k].iloc[-1]) for k in ("netdebt_fin", "shares_adj", "fx"))
        adr = float(ctx.cfg.get("adr_ratio", 1) or 1)
        notes += evh.attrs.get("notes", [])

        def to_price(m):
            return (m * den_now - nd_now) / (sh_now / adr) / fx_now
    else:
        raise ValueError(f"lens_a.metric 不支持：{metric}")
    base["metric"] = label
    if hstart:
        series = series[series.index >= ts(hstart)]
        notes.append(f"历史起点按配置截到 {hstart}")
    valid = series.dropna()
    ntd = PROTOCOL["trading_days_per_year"]
    years = len(valid) / ntd
    depth = (f"有效观测 {len(valid)} 个交易日（约 {years:.1f} 年），"
             f"{valid.index[0].date() if len(valid) else '—'} 至 {valid.index[-1].date() if len(valid) else '—'}；"
             f"口径 TTM；窗口 {window} 个交易日")
    base["data_depth"] = depth
    if years < PROTOCOL["lens_a_min_years"]:
        base["notes"] = "；".join(notes + [f"有效历史不足 {PROTOCOL['lens_a_min_years']:.0f} 年，按协议 N/A"])
        base["current"] = fnum(series.iloc[-1]) if len(series) else None
        return base
    cur = fnum(series.iloc[-1]) if len(series) and series.index[-1] == sessions[-1] else None
    if cur is None:
        base["notes"] = "；".join(notes + ["估值日主指标无效（分母 ≤ 门槛或缺数据），N/A"])
        return base
    win = series.iloc[:-1].iloc[-window:].dropna()
    if len(win) < PROTOCOL["lens_a_min_window_obs"]:
        base["notes"] = "；".join(notes + [f"窗口内有效观测 {len(win)} < {PROTOCOL['lens_a_min_window_obs']}，N/A"])
        base["current"] = cur
        return base
    pct = percentile_rank(win.values, cur)
    p20, p50, p80 = (float(np.percentile(win.values, q)) for q in (20, 50, 80))
    vote = "above" if pct >= PROTOCOL["lens_a_hi"] else ("below" if pct <= PROTOCOL["lens_a_lo"] else "within")
    base.update(current=cur, reference=p50, implied_fair_low=to_price(p20), implied_fair_mid=to_price(p50),
                implied_fair_high=to_price(p80), vote=vote,
                notes="；".join(notes + [f"当前分位 {pct:.1f}（窗口 {win.index[0].date()}–{win.index[-1].date()}，"
                                         f"有效 {len(win)}）；窗口 20/50/80 分位倍数 {p20:.2f} / {p50:.2f} / {p80:.2f}"]))
    base["details"] = {"percentile": pct, "p20": p20, "p50": p50, "p80": p80, "window_obs": len(win),
                       "denominator_now": den_now, "valid_obs": len(valid)}
    return base


def ttm_eps_from_reports(raw: Raw, sessions: pd.DatetimeIndex) -> pd.Series:
    """Yahoo earnings history 的 Reported EPS（调整后口径、按拆股调整）四季滚动和，按反应交易日生效。
    相邻两次报告间隔 > 140 天视为断档，断档后重新累计 4 季。"""
    ed = raw.earnings_dates()
    if ed is None or "Reported EPS" not in ed.columns:
        return pd.Series(np.nan, index=sessions)
    rows = []
    for _, r in ed.iterrows():
        v = fnum(r.get("Reported EPS"))
        if v is None:
            continue
        hh = int(str(r.get("time_local", "00:00"))[:2] or 0)
        rows.append((ts(r["date_local"]), "BMO" if hh < 12 else "AMC", v))
    rows = sorted({r[0]: r for r in rows}.values())
    pts = {}
    for i in range(3, len(rows)):
        win = rows[i - 3:i + 1]
        if all(20 <= (win[j + 1][0] - win[j][0]).days <= 140 for j in range(3)):
            rs = reaction_session(rows[i][0], rows[i][1], sessions)
            if rs is not None:
                pts[rs] = sum(x[2] for x in win)
    return step_on_sessions(pts, sessions)


def ev_history(ctx: Ctx, px: pd.Series, events: list[dict]) -> pd.DataFrame:
    """EV 历史（财报币种）：拆股调整收盘价 × 汇率 × 报表股数（拆股口径）/ ADR 比例 + 净债务。"""
    sessions = px.index
    shares = balance_points(ctx.raw, K_SHARES)
    shares, snotes = split_adjust_shares(shares, split_events(ctx.raw))
    parts = {}
    for key, keys, sign in (("debt", K_DEBT, 1), ("cash", K_CASH, -1), ("minority", K_MINORITY, 1),
                            ("preferred", K_PREFERRED, 1)):
        s = balance_points(ctx.raw, keys)
        eff = effective_dates(s.index, events, sessions)
        parts[key] = sign * step_on_sessions({eff[d]: v for d, v in s.items()}, sessions).fillna(0.0) \
            if len(s) else pd.Series(0.0, index=sessions)
    eff = effective_dates(shares.index, events, sessions)
    sh = step_on_sessions({eff[d]: v for d, v in shares.items()}, sessions)
    fxs = fx_series(ctx.fin_ccy, ctx.raw_root) if ctx.fin_ccy != "USD" else None
    fxp = fx_series(ctx.price_ccy, ctx.raw_root) if ctx.price_ccy != "USD" else None
    fx = pd.Series(1.0, index=sessions)
    if fxs is not None:
        fx = fx * fxs.reindex(sessions, method="ffill")
    if fxp is not None:
        fx = fx / fxp.reindex(sessions, method="ffill")
    adr = float(ctx.cfg.get("adr_ratio", 1) or 1)
    nd = parts["debt"] + parts["cash"] + parts["minority"] + parts["preferred"]
    ev = px * fx * sh / adr + nd
    df = pd.DataFrame({"ev_fin": ev, "netdebt_fin": nd, "shares_adj": sh, "fx": fx})
    df.attrs["notes"] = snotes
    return df


# ---------------------------------------------------------------- 视角 B
def lens_b(ctx: Ctx) -> dict:
    c = ctx.cfg.get("lens_b", {}) or {}
    metric = c.get("metric", "pe_fwd")
    period = c.get("period", "ntm")
    gsrc = c.get("growth_source", "eps" if metric == "pe_fwd" else "revenue")
    gkind = c.get("growth", "fy2_over_fy1")
    method = c.get("method", "regression")
    peers = c.get("peers", []) or []
    lab = {"pe_fwd": "P/E", "ev_sales_fwd": "EV/Sales", "ps_fwd": "P/S"}[metric]
    base = {"name": "B 同业（成长调整）", "metric": f"{lab}（{period.upper()} 一致预期）对 {gsrc} 增速（{gkind}）",
            "current": None, "reference": None, "implied_fair_low": None, "implied_fair_mid": None,
            "implied_fair_high": None, "vote": NA, "data_depth": None, "notes": c.get("notes", "")}
    tsnap = ctx.fwd
    t_mult = multiple_of(tsnap, metric, period)
    t_g = growth_of(tsnap, gsrc, gkind)
    base["current"] = t_mult
    rows, skipped = [], []
    for p in peers:
        r = Raw(p, ctx.raw_root)
        if not r.exists():
            skipped.append(f"{p}：无 raw")
            continue
        try:
            s = forward_snapshot(r, ctx.asof, ctx.raw_root)
        except Exception as e:  # noqa: BLE001
            skipped.append(f"{p}：{type(e).__name__} {e}")
            continue
        m, g = multiple_of(s, metric, period), growth_of(s, gsrc, gkind)
        ctx.sources += r.sources()
        row = {"ticker": p, "multiple": m, "growth": g, "price": s["price"], "price_date": s["price_date"],
               "ev": s["ev"], "mcap": s["mcap"], "eps_ntm": s["eps_ntm"], "rev_ntm": s["rev_ntm"],
               "n_analysts": s["eps_n_analysts"], "rev_ccy_note": s["rev_ccy_note"]}
        ok = m is not None and m > 0 and g is not None and (method != "peg" or g > 0)
        row["used"] = bool(ok)
        rows.append(row)
        if not ok:
            skipped.append(f"{p}：倍数或增速不可用（倍数 {m}，增速 {g}）")
    used = [r for r in rows if r["used"]]
    base["details"] = {"target": {"multiple": t_mult, "growth": t_g, "eps_ntm": tsnap["eps_ntm"],
                                  "rev_ntm": tsnap["rev_ntm"], "ev": tsnap["ev"], "w": tsnap["w"]},
                       "peers": rows, "skipped": skipped}
    if t_mult is None or t_g is None:
        base["notes"] = "；".join(filter(None, [base["notes"], f"目标股倍数或增速不可用（倍数 {t_mult}，增速 {t_g}），N/A"]))
        return base
    used_method = method
    if method == "regression" and len(used) < PROTOCOL["lens_b_min_regression"]:
        used_method = "peg"
    if used_method == "peg":
        used = [r for r in used if r["growth"] > 0]
        if t_g <= 0 or len(used) < PROTOCOL["lens_b_min_peg"]:
            base["data_depth"] = f"可用同业 {len(used)} 家"
            base["notes"] = "；".join(filter(None, [base["notes"],
                                                    f"PEG 需目标增速 > 0 且可用同业 ≥ {PROTOCOL['lens_b_min_peg']}，N/A"]))
            return base
        fit = peer_peg([r["multiple"] for r in used], [r["growth"] for r in used], t_g)
    else:
        fit = peer_regression([r["multiple"] for r in used], [r["growth"] for r in used], t_g)
    v = lens_b_vote(t_mult, fit["fair_multiple"], fit["resid_sd"])
    thr = v["threshold_log"]
    fm = fit["fair_multiple"]
    lo_m, hi_m = fm * math.exp(-thr), fm * math.exp(thr)
    base.update(reference=fm, implied_fair_low=price_from_multiple(tsnap, metric, period, lo_m),
                implied_fair_mid=price_from_multiple(tsnap, metric, period, fm),
                implied_fair_high=price_from_multiple(tsnap, metric, period, hi_m), vote=v["vote"],
                data_depth=f"同业 {len(used)} 家（{', '.join(r['ticker'] for r in used)}）；方法 {used_method}"
                           + ("（回归样本不足，退到 PEG）" if used_method != method else ""))
    base["notes"] = "；".join(filter(None, [base["notes"],
                                            f"溢价 {v['premium_pct']:+.1%}，阈值 ±{v['threshold_pct']:.1%}（max(残差 sd, 20%)）"]))
    base["details"]["fit"] = fit
    base["details"]["vote"] = v
    return base


# ---------------------------------------------------------------- 视角 C
def risk_free(raw_root: Path = RAW_YF, asof=None) -> dict:
    r = Raw("^TNX", raw_root)
    h = r.history()
    if h is None:
        return {"rf": PROTOCOL["rf_fallback"], "date": None, "source": "取不到 ^TNX，按协议用 4.2%"}
    s = h["Close"].dropna()
    if asof is not None:
        s = s[s.index <= ts(asof)]
    return {"rf": float(s.iloc[-1]) / 100.0, "date": s.index[-1], "source": rel(r._path("history.csv")),
            "retrieved_at": r.retrieved_at("history.csv")}


def beta_for(ctx: Ctx) -> dict:
    """协议 beta：data/prices_close.csv 的复权收盘，2 年周收益对 SPY；不足 52 周用同业中位数（同一规则），再限制在 [0.8, 2.0]。"""
    pp = project_prices()
    spy = pp["SPY"]
    lo, hi = PROTOCOL["beta_bounds"]
    if ctx.ticker in pp.columns:
        s = pp[ctx.ticker]
        src = "data/prices_close.csv"
    else:
        s = ctx.raw.history()["Adj Close"]
        src = rel(ctx.raw._path("history.csv"))
    b = weekly_beta(s, spy, ctx.asof, PROTOCOL["beta_weeks"])
    out = {"own": b, "source": src}
    if b["beta_raw"] is not None and b["n_weeks"] >= PROTOCOL["beta_min_weeks"]:
        out.update(beta_used_raw=b["beta_raw"], basis=f"自身 {b['n_weeks']} 周")
    else:
        peers = (ctx.cfg.get("lens_b", {}) or {}).get("peers", []) or []
        vals = []
        for p in peers:
            if p in pp.columns:
                ps = pp[p]
            else:
                ph = Raw(p, ctx.raw_root).history()
                if ph is None or "Adj Close" not in ph.columns:
                    continue
                ps = ph["Adj Close"]
            pb = weekly_beta(ps, spy, ctx.asof, PROTOCOL["beta_weeks"])
            if pb["beta_raw"] is not None and pb["n_weeks"] >= PROTOCOL["beta_min_weeks"]:
                vals.append((p, pb["beta_raw"]))
        if vals:
            out.update(beta_used_raw=float(np.median([v for _, v in vals])),
                       basis=f"自身仅 {b['n_weeks']} 周 < {PROTOCOL['beta_min_weeks']}，用同业中位数（{', '.join(f'{p} {v:.2f}' for p, v in vals)}）")
        else:
            out.update(beta_used_raw=hi, basis="自身与同业都不足，用上限 2.0")
    out["beta"] = clip(out["beta_used_raw"], lo, hi)
    return out


def wacc_for(ctx: Ctx) -> dict:
    c = ctx.cfg.get("lens_c", {}) or {}
    rf = risk_free(ctx.raw_root, ctx.asof)
    b = beta_for(ctx)
    tax = float(c.get("tax_rate", 0.21))
    # 债务成本：TTM 利息费用 / 最新总债务，限制在 [rf, rf+6%]；缺数据用 rf+2%
    intr, _ = latest_point(ttm_points(ctx.raw, K_INTEREST, "income"), ctx.asof)
    debt, _ = latest_point(balance_points(ctx.raw, K_DEBT), ctx.asof)
    lo_s, hi_s = PROTOCOL["kd_spread_bounds"]
    if c.get("cost_of_debt") is not None:
        kd, kd_basis = float(c["cost_of_debt"]), f"配置 lens_c.cost_of_debt（{c.get('cost_of_debt_source', '')}）"
    elif intr and debt and debt > 0:
        raw_kd = abs(intr) / debt
        kd = clip(raw_kd, rf["rf"] + lo_s, rf["rf"] + hi_s)
        kd_basis = f"TTM 利息 {abs(intr):,.0f} / 总债务 {debt:,.0f} = {raw_kd:.2%}，限制在 [rf, rf+6%]"
    else:
        kd = rf["rf"] + PROTOCOL["kd_default_spread"]
        kd_basis = "无利息或债务数据，用 rf + 2%"
    pretax, _ = latest_point(ttm_points(ctx.raw, K_PRETAX, "income"), ctx.asof)
    t_debt = tax if (pretax is not None and pretax > 0) else 0.0
    w = wacc_calc(rf["rf"], b["beta"], PROTOCOL["erp"], ctx.mcap, ctx.debt_value, kd, t_debt)
    w.update(rf_source=rf, beta_detail=b, kd_basis=kd_basis,
             tax_note="TTM 税前利润 ≤ 0 时债务税盾记 0" if t_debt == 0 else f"税率 {tax:.0%}（配置）")
    return w


def lens_c(ctx: Ctx) -> dict:
    c = ctx.cfg.get("lens_c", {}) or {}
    base = {"name": "C 内在（DCF）", "metric": "FCFF DCF 每股价值（熊/基/牛），附反向 DCF 隐含增速",
            "current": ctx.price, "reference": None, "implied_fair_low": None, "implied_fair_mid": None,
            "implied_fair_high": None, "vote": NA, "data_depth": None, "notes": c.get("notes", "")}
    f = ctx.fwd
    if not f.get("rev_fy1") or not f.get("rev_fy2"):
        base["notes"] = "；".join(filter(None, [base["notes"], "缺 FY1/FY2 营收一致预期，N/A"]))
        return base
    w = wacc_for(ctx)
    g2 = f["rev_fy2"] / f["rev_fy1"] - 1
    cons_g = [g2]
    if c.get("fy3_growth") is not None:
        fy3 = c["fy3_growth"]
        cons_g.append(float(fy3["value"] if isinstance(fy3, dict) else fy3))
    # FCF 率起点：TTM FCF / TTM 营收（同币种，比值与币种无关）
    rev_ttm, rev_d = latest_point(ttm_points(ctx.raw, K_REVENUE, "income"), ctx.asof)
    fcf_ttm, fcf_d = latest_point(ttm_points(ctx.raw, K_FCF, "cashflow"), ctx.asof)
    if fcf_ttm is None:
        ocf, _ = latest_point(ttm_points(ctx.raw, K_OCF, "cashflow"), ctx.asof)
        cap, _ = latest_point(ttm_points(ctx.raw, K_CAPEX, "cashflow"), ctx.asof)
        fcf_ttm = (ocf + cap) if ocf is not None and cap is not None else None
    ms = c.get("fcf_margin_start", "ttm")
    if ms == "ttm":
        if fcf_ttm is None or not rev_ttm:
            base["notes"] = "；".join(filter(None, [base["notes"], "缺 TTM FCF 或营收，且未配置 fcf_margin_start，N/A"]))
            return base
        m0, m0_basis = fcf_ttm / rev_ttm, f"TTM FCF / TTM 营收（期末 {fcf_d.date()}）= {fcf_ttm / rev_ttm:.1%}"
    else:
        m0, m0_basis = float(ms), f"配置 fcf_margin_start = {float(ms):.1%}"
    inp = {"fy1_rev": f["rev_fy1"], "consensus_growth": cons_g, "fcf_margin_start": m0, "fy1_end": f["fy1_end"],
           "asof": ctx.asof, "wacc": w["wacc"], "g_perp": PROTOCOL["g_perp"], "years": PROTOCOL["dcf_years"],
           "bridge_net": ctx.bridge_net, "shares": ctx.shares_econ,
           "margin_ramp_years": int(c.get("margin_ramp_years", 5))}
    scen = c.get("scenarios") or {}
    if not all(k in scen for k in ("bear", "base", "bull")):
        base["notes"] = "；".join(filter(None, [base["notes"], "配置缺 bear/base/bull 情景，N/A"]))
        return base
    vals = {k: dcf_scenario_value(inp, scen[k]) for k in ("bear", "base", "bull")}
    ps = {k: max(v["per_share"], 0.0) for k, v in vals.items()}  # 有限责任：每股价值下限 0
    floored = [k for k, v in vals.items() if v["per_share"] < 0]
    lo, mid, hi = sorted([ps["bear"], ps["bull"]])[0], ps["base"], sorted([ps["bear"], ps["bull"]])[1]
    vote = "above" if ctx.price > hi else ("below" if ctx.price < lo else "within")
    # 反向 DCF
    drv = c.get("reverse_driver", "revenue")
    if drv == "fcf":
        fcf0 = fcf_ttm * fx_rate(ctx.fin_ccy, ctx.price_ccy, ctx.asof, ctx.raw_root) if fcf_ttm is not None else None
        rv = reverse_dcf_fcf(ctx.price, fcf0, inp)
    else:
        rv = reverse_dcf_revenue(ctx.price, inp, scen["base"])
    cons_cagr = growth_of(f, "revenue", "cagr_fy0_fy2")
    ind = c.get("industry_max_growth")
    compare = None
    if rv.get("implied_cagr") is not None:
        what = "营收（FY2→FY10 恒定年增速）" if rv["driver"] == "revenue" else "FCF（10 年恒定年增速）"
        compare = f"现价隐含{what} {rv['implied_cagr']:.1%}"
        if cons_cagr is not None:
            compare += f"；一致预期 FY0→FY2 营收年复合 {cons_cagr:.1%}"
        if isinstance(ind, dict) and ind.get("value") is not None:
            compare += f"；行业可达 {float(ind['value']):.1%}（{ind.get('source', '')}）"
    rv.update(consensus_rev_cagr_fy0_fy2=cons_cagr, industry_max_growth=ind, compare=compare)
    tvs = vals["base"]["tv_share"]
    rows_b = vals["base"]["rows"]
    fy10_rev, fy2_rev = rows_b[-1]["revenue"], rows_b[1]["revenue"]
    scale_note = (f"基准 FY10 营收 {fy10_rev / 1e9:,.1f} 十亿{ctx.price_ccy}，为 FY2 的 {fy10_rev / fy2_rev:.1f} 倍"
                  f"（显式期后衰减到永续的年份 = {scen['base'].get('decay_to_perp_by_year', PROTOCOL['dcf_years'])}）")
    base.update(reference=mid, implied_fair_low=lo, implied_fair_mid=mid, implied_fair_high=hi, vote=vote,
                data_depth=f"一致预期 FY1/FY2 营收（{f['rev_ccy_note']}）；FCF 率起点 {m0_basis}；WACC {w['wacc']:.2%}")
    base["notes"] = "；".join(filter(None, [
        base["notes"],
        f"每股 熊 {ps['bear']:.2f} / 基 {ps['base']:.2f} / 牛 {ps['bull']:.2f}；WACC {w['wacc']:.2%}（β {w['beta']:.2f}，rf {w['rf']:.2%}）",
        (f"{'/'.join(floored)} 情景 EV 低于净债务，每股价值按有限责任取 0（原值 "
         + "、".join(f"{vals[k]['per_share']:.2f}" for k in floored) + "）") if floored else None,
        f"基准终值占 EV {tvs:.0%}" + ("，区间主要由终值假设决定" if tvs and tvs > 0.8 else "") if tvs else None,
        scale_note,
        rv.get("compare") or rv.get("note")]))
    base["details"] = {"wacc": w, "inputs": {k: v for k, v in inp.items() if k not in ("asof",)},
                       "fcf_margin_start_basis": m0_basis, "ttm_revenue_fin": rev_ttm, "ttm_fcf_fin": fcf_ttm,
                       "base_fy10_revenue": fy10_rev, "base_fy10_over_fy2": fy10_rev / fy2_rev,
                       "scenarios": {k: {"per_share": v["per_share"], "ev": v["ev"], "tv_share": v["tv_share"],
                                         "revenue_cagr_10y": v["revenue_cagr_10y"], "growth": v["growth"],
                                         "params": scen[k], "rows": v["rows"]} for k, v in vals.items()},
                       "reverse_dcf": rv}
    return base


# ---------------------------------------------------------------- 否决项汇总
def check_vetoes(ctx: Ctx) -> list[dict]:
    vc = ctx.cfg.get("vetoes", {}) or {}
    sessions = us_sessions()
    h = ctx.raw.history()
    if h is not None and ctx.ticker not in project_prices().columns:
        sessions = h.index
    events = [e for e in report_events(ctx.raw, ctx.ticker)]
    for e in vc.get("events", []) or []:
        events.append({**e, "what": e.get("what", "重大公告")})
    a = event_window_check(events, sessions, ctx.asof)
    a_data = {"window_sessions": a["window_sessions"], "hits": a["hits"], "last_event": a["last_event"],
              "next_event": a["next_event"],
              "rule": "反应交易日（盘后公告为下一交易日）到估值日含两端的交易日数 k，1 ≤ k ≤ 7 触发"}
    rv = revision_check(ctx.raw.table("eps_trend"), ctx.fwd["w"] if ctx.fwd["w"] is not None else 0.0,
                        basis=vc.get("revision_basis", "ntm"))
    if vc.get("revision_basis_reason"):
        rv["basis_reason"] = vc["revision_basis_reason"]
    man = vc.get("revision_manual")
    if man:
        rv_m = {"manual": man, "auto": rv}
        val = fnum(man.get("value"))
        rv = {**rv_m, "basis": man.get("basis", "manual"), "revision": val,
              "triggered": None if val is None else bool(val > PROTOCOL["veto_revision_threshold"])}
    er = ctx.raw.table("eps_revisions")
    if er is not None:
        rv["eps_revisions_counts"] = {p: {k: fnum(er.loc[p, k]) for k in er.columns} for p in er.index}
    return [{"name": "(a) 财报/重大公告后 7 个交易日", "triggered": a["triggered"], "data": a_data},
            {"name": "(b) 近 90 日 EPS 一致预期上修 > 10%", "triggered": rv.get("triggered"), "data": rv}]


# ---------------------------------------------------------------- 主入口
def _script_list() -> list[dict]:
    out = []
    for p in (PKG / "val_lib.py", PKG / "run_valuation.py", PKG / "fetch_fundamentals.py"):
        if p.exists():
            out.append({"path": rel(p), "sha256": sha256_file(p)})
    return out


def _safe(fn, ctx, name):
    try:
        return fn(ctx)
    except Exception as e:  # noqa: BLE001 — 单个视角失败不拖垮整只
        return {"name": name, "metric": None, "current": None, "reference": None, "implied_fair_low": None,
                "implied_fair_mid": None, "implied_fair_high": None, "vote": NA, "data_depth": None,
                "notes": f"计算失败：{type(e).__name__}: {e}"}


def value_ticker(ticker: str, cfg: dict | None = None, raw_root: Path = RAW_YF, asof: str | None = None) -> dict:
    """按协议估一只股票，返回协议 JSON（dict，未写盘）。"""
    ctx = Ctx(ticker, cfg, raw_root, asof)
    lenses = [_safe(lens_a, ctx, "A 自身历史"), _safe(lens_b, ctx, "B 同业（成长调整）"),
              _safe(lens_c, ctx, "C 内在（DCF）")]
    try:
        vetoes = check_vetoes(ctx)
    except Exception as e:  # noqa: BLE001
        vetoes = [{"name": "否决项检查", "triggered": None, "data": {"error": f"{type(e).__name__}: {e}"}}]
    syn = synthesize(ctx.price, lenses, vetoes)
    pt = ctx.raw.price_targets()
    pt_mean = fnum(pt.get("mean"))
    cfg = ctx.cfg
    key_assumptions = list(cfg.get("key_assumptions", []) or [])
    c = cfg.get("lens_c", {}) or {}
    for k in ("bear", "base", "bull"):
        s = (c.get("scenarios") or {}).get(k)
        if s:
            key_assumptions.append(f"〔假设〕C {k}：" + json.dumps(s, ensure_ascii=False))
    key_assumptions.append("〔协议〕ERP 5%，永续增长 3%，beta 2 年周收益对 SPY、限制 [0.8, 2.0]，rf = ^TNX 最新收盘")
    sources = [{"what": "个股配置", "url_or_file": cfg["_path"], "retrieved_at": None, "sha256": cfg["_sha256"]},
               *ctx.sources, *ctx.raw.sources()]
    for e in cfg.get("sources", []) or []:
        sources.append(e)
    rf = risk_free(raw_root, ctx.asof)
    sources.append({"what": "10 年美债收益率 ^TNX", "url_or_file": rf.get("source"), "retrieved_at": rf.get("retrieved_at")})
    if EARNINGS_DATES.exists():
        sources.append({"what": "财报日历（9 只）", "url_or_file": rel(EARNINGS_DATES), "retrieved_at": "见 data/README.md"})
    seen, uniq = set(), []
    for s in sources:
        k = (s.get("what"), s.get("url_or_file"))
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    res = {
        "ticker": ticker, "valuation_date": ctx.asof, "price": ctx.price, "price_date": ctx.price_date,
        "price_currency": ctx.price_ccy,
        "verdict": syn["verdict"], "confidence": syn["confidence"],
        "fair_low": syn["fair_low"], "fair_mid": syn["fair_mid"], "fair_high": syn["fair_high"],
        "gap_mid_pct": syn["gap_mid_pct"], "range_method": syn["range_method"],
        "mid_in_range": syn.get("mid_in_range"), "verdict_reason": syn["reason"],
        "n_votes": syn["n_votes"],
        "lenses": lenses, "vetoes": vetoes,
        "analyst_pt_mean": pt_mean,
        "analyst_pt_vs_price": (pt_mean / ctx.price - 1) if pt_mean else None,
        "analyst_pt_n": fnum(ctx.info.get("numberOfAnalystOpinions")),
        "key_assumptions": key_assumptions,
        "inputs": {"shares_basic": ctx.shares_basic, "shares_econ": ctx.shares_econ, "share_basis": ctx.share_basis,
                   "share_items": ctx.share_items, "bridge_items": ctx.bridge_items, "bridge_net": ctx.bridge_net,
                   "market_cap": ctx.mcap, "ev": ctx.ev, "forward": ctx.fwd, "notes": ctx.notes},
        "sources": uniq,
        "scripts": _script_list(),
        "protocol": {k: (list(v) if isinstance(v, tuple) else v) for k, v in PROTOCOL.items()},
        "config": {"path": cfg["_path"], "sha256": cfg["_sha256"], "version": cfg.get("config_version")},
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return jsonable(res)


def write_result(res: dict, out_dir: Path = OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{res['ticker']}.json"
    p.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return p


SUMMARY_COLS = ["ticker", "price", "verdict", "confidence", "fair_low", "fair_mid", "fair_high", "gap_mid_pct",
                "range_method", "mid_in_range", "n_votes", "vote_A", "vote_B", "vote_C", "mid_A", "mid_B", "mid_C",
                "veto_a", "veto_b", "analyst_pt_mean", "analyst_pt_vs_price", "wacc", "reverse_dcf_implied_cagr",
                "verdict_reason", "config_sha256", "generated_at_utc"]


def summary_row(res: dict) -> dict:
    L = {l["name"][0]: l for l in res["lenses"]}
    V = res["vetoes"]
    cdet = (L.get("C", {}).get("details") or {})
    return {"ticker": res["ticker"], "price": res["price"], "verdict": res["verdict"],
            "confidence": res["confidence"], "fair_low": res["fair_low"], "fair_mid": res["fair_mid"],
            "fair_high": res["fair_high"], "gap_mid_pct": res["gap_mid_pct"], "range_method": res["range_method"],
            "mid_in_range": res.get("mid_in_range"),
            "n_votes": res["n_votes"],
            "vote_A": L.get("A", {}).get("vote"), "vote_B": L.get("B", {}).get("vote"), "vote_C": L.get("C", {}).get("vote"),
            "mid_A": L.get("A", {}).get("implied_fair_mid"), "mid_B": L.get("B", {}).get("implied_fair_mid"),
            "mid_C": L.get("C", {}).get("implied_fair_mid"),
            "veto_a": V[0].get("triggered") if len(V) > 0 else None,
            "veto_b": V[1].get("triggered") if len(V) > 1 else None,
            "analyst_pt_mean": res["analyst_pt_mean"], "analyst_pt_vs_price": res["analyst_pt_vs_price"],
            "wacc": (cdet.get("wacc") or {}).get("wacc"),
            "reverse_dcf_implied_cagr": (cdet.get("reverse_dcf") or {}).get("implied_cagr"),
            "verdict_reason": res["verdict_reason"], "config_sha256": res["config"]["sha256"],
            "generated_at_utc": res["generated_at_utc"]}
