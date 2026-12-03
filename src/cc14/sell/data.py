"""cc14-sell：刷新数据（2026-10-02）的加载器，以及让 cc14 函数临时读取刷新目录的帮手。

文件格式与 src/cc14/model/common.py 文件头相同（刷新目录 data/cc14/refresh/<ASOF>/）：
  prices_daily.csv     date,ticker,open,high,low,close,close_raw,adj_close,volume
  trading_calendar.csv date,is_session,early_close,note
  ticker_meta.csv      ticker,first_valid_date,exchange,currency,note
  earnings_dates.csv   ticker,date,timing,source,confirmed,status
  dividends.csv        ticker,ex_date,pay_date,amount,currency,status,source
  positions.csv        ticker,issuer_13f,shares_13f,value_13f_usd,S_asof,value_asof_usd,bp_13f_total,contracts_20pct,contracts_30pct,tier_prelim
  event_calendar.csv   date,ticker,type,confirmed,source,note
  dtb3_daily.csv       date,rate_pct,source            （^IRX，口径同 data/aux/dtb3_daily.csv）
期权链：data/cc14/chains/<ASOF>/<T>.parquet（十八只；underlying_price = 10-02 收盘）。
名单（SPEC v0.2，用户 2026-10-03 把目标扩到 18 只）：TICKERS18 = common.TICKERS14 + ADDED4（TSM NVDA GOOGL CRWV）。
09-25 的链：十四只用 common.CHAIN_PATHS（cc14 原路径）；ADDED4 用 data/options/chains/<T>_2026-09-27.parquet
（09-25 收盘后的快照，与 cc14 对 MU、INTC、NBIS、LITE、CBRS 的取法相同），合在 PREV_CHAIN_PATHS 里。

复用 cc14 函数（不改 cc14 文件）：

    from cc14.sell import data as SD
    with SD.use_refresh():
        v = vol.chain_iv30("MU", SD.ASOF)      # asof 必须显式传入（chain_iv30 的缺省值在导入时已定为 09-25）
    with SD.use_prev():
        v0 = vol.chain_iv30("TSM", SD.PREV_ASOF)   # 09-25 口径（原文件），CHAIN_PATHS 补上 ADDED4 的 09-25 链

`use_refresh()` 在进入时把 common 的 CC、ASOF、CHAIN_PATHS、_dtb3 指到刷新目录并清空 common、vol、jumps 里全部
lru_cache；退出时恢复原值并再清一次缓存，所以 with 块外的调用仍读原文件。只改本进程内的模块属性，不写任何文件。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import contextlib
import os
import sys
from functools import lru_cache
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common  # noqa: E402

# 周度刷新的收盘日（用户 2026-10-10 /goal：每周按最新数据更新估值与卖出方案）。09-25 是 cc14 原文件的时点；
# 其后每个日期都有自己的刷新目录 data/cc14/refresh/<日期>/ 与链目录 data/cc14/chains/<日期>/。
# 本期 = 最后一个；环境变量 CC14_SELL_ASOF 可指定更早的一期（复算用；输出路径不随它变，复算须在项目副本里做）。
WEEKS = ["2026-09-25", "2026-10-02", "2026-10-09", "2026-10-14", "2026-11-13", "2026-11-20", "2026-11-27"]
ASOF = pd.Timestamp(os.environ.get("CC14_SELL_ASOF", WEEKS[-1]))
if str(ASOF.date()) not in WEEKS[1:]:
    raise ValueError(f"CC14_SELL_ASOF={ASOF.date()} 不在 WEEKS[1:]：{WEEKS[1:]}")
PREV_ASOF = pd.Timestamp(WEEKS[WEEKS.index(str(ASOF.date())) - 1])
ORIG_ASOF = pd.Timestamp(WEEKS[0])               # cc14 原文件（data/cc14/*.csv、common.CHAIN_PATHS）的时点
REFRESH = ROOT / "data" / "cc14" / "refresh" / ASOF.strftime("%Y-%m-%d")
CHAIN_DIR = ROOT / "data" / "cc14" / "chains" / ASOF.strftime("%Y-%m-%d")
ADDED4 = ["TSM", "NVDA", "GOOGL", "CRWV"]
TICKERS18 = list(common.TICKERS14) + ADDED4
CHAIN_PATHS = {t: CHAIN_DIR / f"{t}.parquet" for t in TICKERS18}
if PREV_ASOF == ORIG_ASOF:
    PREV_REFRESH = None                               # 上一期 = cc14 原文件
    PREV_CHAIN_PATHS = dict(common.CHAIN_PATHS)       # 09-25 链（cc14 所用的原路径）
    PREV_CHAIN_PATHS.update({t: ROOT / "data" / "options" / "chains" / f"{t}_2026-09-27.parquet" for t in ADDED4})
else:
    PREV_REFRESH = ROOT / "data" / "cc14" / "refresh" / PREV_ASOF.strftime("%Y-%m-%d")
    PREV_CHAIN_PATHS = {t: ROOT / "data" / "cc14" / "chains" / PREV_ASOF.strftime("%Y-%m-%d") / f"{t}.parquet" for t in TICKERS18}


def d(ts=None) -> str:
    """日期的短写（MM-DD），用于文字与列名；缺省为本期 ASOF。"""
    return pd.Timestamp(ASOF if ts is None else ts).strftime("%m-%d")


def dk(ts=None) -> str:
    """日期的列名后缀（MMDD），如 iv30_raw_1009；缺省为本期 ASOF。"""
    return pd.Timestamp(ASOF if ts is None else ts).strftime("%m%d")


# ------------------------------------------------------------------ 直接加载（不经 common）
@lru_cache(maxsize=None)
def _prices_long() -> pd.DataFrame:
    df = pd.read_csv(REFRESH / "prices_daily.csv", parse_dates=["date"])
    return df.sort_values(["ticker", "date"]).reset_index(drop=True)


@lru_cache(maxsize=None)
def load_meta() -> pd.DataFrame:
    return pd.read_csv(REFRESH / "ticker_meta.csv", parse_dates=["first_valid_date"]).set_index("ticker")


def load_prices(field: str = "adj_close", tickers=None) -> pd.DataFrame:
    """宽表（index = date），first_valid_date 之前置 NaN（与 common.load_prices 同口径）。"""
    df = _prices_long()
    if tickers is not None:
        df = df[df.ticker.isin(list(tickers))]
    w = df.pivot(index="date", columns="ticker", values=field).sort_index()
    m = load_meta()
    for t in w.columns:
        if t in m.index:
            w.loc[w.index < m.loc[t, "first_valid_date"], t] = float("nan")
    return w


def close_raw(ticker: str, d=ASOF) -> float:
    s = load_prices("close_raw", [ticker])[ticker].loc[: pd.Timestamp(d)].dropna()
    return float(s.iloc[-1])


@lru_cache(maxsize=None)
def sessions() -> pd.DatetimeIndex:
    c = pd.read_csv(REFRESH / "trading_calendar.csv", parse_dates=["date"])
    return pd.DatetimeIndex(c.loc[c.is_session == 1, "date"]).sort_values()


@lru_cache(maxsize=None)
def load_earnings() -> pd.DataFrame:
    e = pd.read_csv(REFRESH / "earnings_dates.csv", parse_dates=["date"])
    e["confirmed"] = e["confirmed"].astype(str).str.lower().isin(["true", "1"])
    return e.sort_values(["ticker", "date"]).reset_index(drop=True)


def next_earnings(ticker: str, asof=ASOF) -> pd.Series | None:
    """asof 之后（date > asof）的第一次财报；没有则 None。"""
    e = load_earnings()
    e = e[(e.ticker == ticker) & (e.date > pd.Timestamp(asof))]
    return None if e.empty else e.iloc[0]


@lru_cache(maxsize=None)
def load_dividends() -> pd.DataFrame:
    return pd.read_csv(REFRESH / "dividends.csv", parse_dates=["ex_date", "pay_date"])


@lru_cache(maxsize=None)
def load_positions() -> pd.DataFrame:
    return pd.read_csv(REFRESH / "positions.csv").set_index("ticker")


@lru_cache(maxsize=None)
def load_event_calendar() -> pd.DataFrame:
    return pd.read_csv(REFRESH / "event_calendar.csv", parse_dates=["date"])


@lru_cache(maxsize=None)
def _dtb3_refresh() -> pd.Series:
    d = pd.read_csv(REFRESH / "dtb3_daily.csv", parse_dates=["date"]).set_index("date")["rate_pct"]
    return d.sort_index()


def rate(t=ASOF) -> float:
    """t 日（含）之前最近一个 ^IRX 贴现率的连续复利（同 common.rate，读刷新文件）。"""
    s = _dtb3_refresh()
    s = s[s.index <= pd.Timestamp(t)]
    return common.tbill_cont_rate(float(s.iloc[-1]))


def load_chain(ticker: str, asof=ASOF) -> pd.DataFrame:
    p = CHAIN_PATHS[ticker] if pd.Timestamp(asof) == ASOF else PREV_CHAIN_PATHS[ticker]
    c = pd.read_parquet(p)
    c["expiry"] = pd.to_datetime(c["expiry"])
    return c


def clear_caches() -> None:
    for f in (_prices_long, load_meta, sessions, load_earnings, load_dividends, load_positions,
              load_event_calendar, _dtb3_refresh):
        f.cache_clear()


# ------------------------------------------------------------------ 让 cc14 函数临时读刷新目录
def _common_modules() -> list:
    """本进程里所有 cc14.model.common 的模块对象（经 cc14.model 与 src.cc14.model 两种导入路径会得到两个对象）。"""
    return [m for n, m in list(sys.modules.items()) if m is not None and n.endswith("cc14.model.common")]


def _cached_funcs() -> list:
    out = []
    for n, m in list(sys.modules.items()):
        if m is None or not (n.endswith("cc14.model.common") or n.endswith("cc14.model.vol") or n.endswith("cc14.model.jumps")):
            continue
        for v in vars(m).values():
            if callable(v) and hasattr(v, "cache_clear"):
                out.append(v)
    return out


def _clear_cc14_caches() -> None:
    for f in _cached_funcs():
        f.cache_clear()


@contextlib.contextmanager
def use_prev():
    """上一期口径。上一期是 09-25 时：common 仍读原文件，只把 CHAIN_PATHS 换成 PREV_CHAIN_PATHS（补上 ADDED4 的 09-25 链）；
    上一期是周度刷新时：同 use_refresh，指到上一期的刷新目录与链。退出时恢复。"""
    mods = _common_modules()
    saved = [(m, m.CC, m.ASOF, m.CHAIN_PATHS, m._dtb3) for m in mods]
    try:
        for m in mods:
            m.CHAIN_PATHS = dict(PREV_CHAIN_PATHS)
            if PREV_REFRESH is not None:
                m.CC = PREV_REFRESH
                m.ASOF = PREV_ASOF
                m._dtb3 = _dtb3_prev
        _clear_cc14_caches()
        yield
    finally:
        for m, cc, asof, cp, dt in saved:
            m.CC, m.ASOF, m.CHAIN_PATHS, m._dtb3 = cc, asof, cp, dt
        _clear_cc14_caches()


@lru_cache(maxsize=None)
def _dtb3_prev() -> pd.Series:
    return pd.read_csv(PREV_REFRESH / "dtb3_daily.csv", parse_dates=["date"]).set_index("date")["rate_pct"].sort_index()


@contextlib.contextmanager
def use_refresh():
    """临时把 common 指到刷新目录（CC、ASOF、CHAIN_PATHS、_dtb3），退出时恢复。"""
    mods = _common_modules()
    saved = [(m, m.CC, m.ASOF, m.CHAIN_PATHS, m._dtb3) for m in mods]
    try:
        for m in mods:
            m.CC = REFRESH
            m.ASOF = ASOF
            m.CHAIN_PATHS = dict(CHAIN_PATHS)
            m._dtb3 = _dtb3_refresh
        _clear_cc14_caches()
        yield
    finally:
        for m, cc, asof, cp, dt in saved:
            m.CC, m.ASOF, m.CHAIN_PATHS, m._dtb3 = cc, asof, cp, dt
        _clear_cc14_caches()


# ------------------------------------------------------------------ 各期的存档目录（周度刷新时不误用上一期的缓存）
@lru_cache(maxsize=1)
def _session_calendar() -> pd.DataFrame:
    # 已与交易所公告核对的不可变日历；抓取阶段尚没有本期 refresh 日历。
    return pd.read_csv(ROOT / 'data/cc14/trading_calendar.csv').set_index('date')


def session_close(day) -> pd.Timestamp:
    """常规交易实际收盘（美东）：普通交易日16点，半日市13点；休市日拒绝。"""
    day = pd.Timestamp(day).date().isoformat()
    row = _session_calendar().loc[day]
    if int(row.is_session) != 1:
        raise ValueError(f'{day} 不是交易日')
    hour = 13 if int(row.early_close) == 1 else 16
    return pd.Timestamp(f'{day} {hour}:00', tz='America/New_York')


TRANSACTION_REVIEW = ROOT / f'research/valuation/six_weekly_{ASOF.date()}/transaction_disclosure_review.json'


def reviewed_execution_gates() -> dict:
    """已审阅但未完整计价的交易：不把预计交割日当作自动恢复开仓日。"""
    import json
    if not TRANSACTION_REVIEW.exists():
        return {}
    obj = json.loads(TRANSACTION_REVIEW.read_text())
    if obj['asof'] != str(ASOF.date()):
        raise ValueError('交易审阅并非本期')
    gate = obj.get('execution_gate', {})
    if not gate.get('block_new_calls'):
        return {}
    if gate.get('ticker') not in TICKERS18 or not gate.get('reason'):
        raise ValueError('交易开仓门控缺少公司或原因')
    return {gate['ticker']: gate}


def stamp_ok(name: str) -> bool:
    """存档时间晚于本期美东收盘，按 America/New_York 自动处理夏／冬令时。

    只有日期的旧文件名仅作目录筛选，真实抓取时点还须由来源清单核对。
    """
    import re
    m = re.search(r"(\d{8})(?:T(\d{6})Z)?", name)
    if not m:
        return False
    ts = pd.Timestamp(m.group(1) + ("T" + m.group(2) if m.group(2) else "T235959"), tz="UTC")
    close = session_close(ASOF).tz_convert("UTC")
    return bool(ts > close)


def project_yf_dir() -> Path | None:
    """fundamentals.py 本期的 yfinance 存档（清单 asof = ASOF；10-02 那一期的清单没有 asof 键，视为 2026-10-02）。"""
    import json
    base = ROOT / "data" / "cc14" / "valuation" / "raw" / "yf"
    for d in sorted([p for p in base.iterdir() if p.is_dir()], reverse=True) if base.exists() else []:
        m = d / "_manifest.json"
        if m.exists():
            j = json.loads(m.read_text(encoding="utf-8"))
            if j.get("asof", "2026-10-02") == str(ASOF.date()) and j.get("complete"):
                return d
    return None


# SEC companyfacts、submissions 的本期快照目录（同 fundamentals.SEC_SNAP）
SEC_SNAP = ROOT / "data" / "cc14" / "valuation" / "raw" / "sec" / ("" if ASOF == pd.Timestamp("2026-10-02") else f"snap/{ASOF.date()}")
