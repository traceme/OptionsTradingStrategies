"""cc14-rich §5 手工评分脚本：对基金经理从 IB 抄下的 call 报价给出三选一判断与理由代码。

规格：research/cc14/rich/SPEC.md v0.3 §5（PR6）。它不是定时任务，不接入任何数据源，不下单：
只读本地文件（价格、财报、利率、cc14-rich 面板与模型、current.py 写出的 2026-09-25 快照状态）。

输入 CSV（列名不分大小写；括号内为可用的别名）
  ticker、expiry（到期日，YYYY-MM-DD）、strike、bid、ask、
  iv（IV；可写 0.62、62 或 62%）、oi（OI、open_interest，持仓量）、
  time（抄录时间，必须带完整日期：YYYY-MM-DD、YYYY/MM/DD、YYYYMMDD 或 MM/DD/YYYY，后接钟点；只有钟点的拒绝；
       不带时区的按美东时间，带 +08:00 之类偏移的按偏移换算）、underlying（标的价、underlying_price）
  可选：tz（该行 time 的 IANA 时区名，如 Asia/Singapore）、note。

拒绝整个文件（理由代码 F_*，不写输出，退出码 2）
  F_EMPTY  文件为零字节（或只有空白）
  F_NOROWS 只有表头，没有报价行
  F_COLS   表头缺少必需列（ticker、expiry、strike、bid、ask、time、underlying 及其别名）

拒绝评分（逐行，理由代码 R_*）
  R_TIME   抄录时间不在美东交易时段（交易日 09:30–16:00，半日市 09:30–13:00）
  R_SPOT   标的价与最近收盘偏离 > 2%。最近收盘 = 抄录时刻之前已经发生的最后一个收盘（data/cc14/prices_daily.csv 的
           close_raw；抄录日当天的收盘只在抄录时刻不早于当日收盘时刻 16:00 / 半日市 13:00 时才算）
  R_STALE  本地价格文件里没有这个"最近收盘"（最后一个收盘早于应有的交易日），无法检查偏离，也说明快照已过期
  R_BID0   bid 留空、为 0 或为负（填了但无法解析的记 R_PARSE，不记 R_BID0）
  R_OI_NEG 持仓量为负（留空允许，按“持仓量未知”处理，(c) 不满足）
  R_IV_RANGE 抄录的 IV 不在 1%–400%（留空允许，σ_K 由 mid 反解）
  R_IV_MID 抄录的 IV 与由 mid 反解的 IV 相差 > 5 个波动率点，或 mid 反解不出 IV（mid 低于内在价值或高于标的价）；
           反解用抄录的标的价、抄录日的 r、(t, e] 内实际股息现值，与 signals.candidates 同法；IV 留空、IV 已按
           R_IV_RANGE 拒绝、标的价已按 R_SPOT / R_STALE 拒绝、bid/ask 无效时不做这项比较
  R_PARSE  字段无法解析或必需字段缺失，理由文字逐项写明字段与原文，如“IV 无法解析：abc”。IV、OI、bid、ask 留空各有
           含义（见上），填了却无法解析（如 abc、nan）一律记 R_PARSE，不当作留空；strike、underlying、expiry 缺失或
           无法解析、time 缺失或不带完整日期也记 R_PARSE
  R_TICKER 不在十四只；R_DATE 抄录日早于快照日；R_DTE DTE 不在 25–70 天；R_OTM K/S − 1 不在 0–40%

评分（与 current.py 共用 score_contracts）
  t = 抄录日（美东），S = 抄录的标的价，r = common.rate(t)；σ_K = 抄录的 IV（无效时由 mid 反解）。
  合约层（G4、G4 分位、DTE、K/S − 1、月度/周度、财报三态、半价差）按抄录的报价现场计算；日层信号（G1、G3 及分位、
  G7 事件波动比）与到期层 G6 取 current.py 写出的快照（research/cc14/rich/current/day_signals.csv、expiry_signals.csv），
  快照中没有该到期时 G6 缺失、模型不打分。模型用 t 所在年（没有则最近一年）的拟合。

表头：打分年两个模型 ŷ 在特征盒上的上界（current.box_phrase）。两个上界都 ≤ 0 时，预测 T1_bid = ŷ − 半价差折算 ≤ ŷ < 0，
  (a) 对任何报价都不成立，本脚本对任何输入只会给出"不操作"（或拒绝评分 / 不下判断 / 不适用备兑）——表头会照数据写明。

输出：屏幕表格；--out（缺省 = 输入文件名加 _scored.csv）写 CSV，另写同名 _manifest.json 运行清单。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/score_quotes.py 报价.csv [--out 结果.csv]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common  # noqa: E402
from cc14.rich import current as cu  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402

ET = ZoneInfo("America/New_York")
OPEN = (9, 30)
CLOSE = (16, 0)
EARLY_CLOSE = (13, 0)
SPOT_TOL = 0.02
DAY_STATE = cu.OUT / "day_signals.csv"
EXP_STATE = cu.OUT / "expiry_signals.csv"
SNAP_DATE = cu.T0

ALIASES = {"ticker": ["ticker", "symbol", "代码"], "expiry": ["expiry", "expiration", "到期", "到期日"],
           "strike": ["strike", "行权价"], "bid": ["bid"], "ask": ["ask"],
           "iv": ["iv", "implied_volatility", "隐含波动"], "oi": ["oi", "open_interest", "持仓量"],
           "time": ["time", "抄录时间", "timestamp"], "underlying": ["underlying", "underlying_price", "标的价", "spot"],
           "tz": ["tz", "时区"], "note": ["note", "备注"]}
DATE_RE = re.compile(r"(?<!\d)(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}/\d{1,2}/\d{4}|\d{8})(?!\d)")
REFUSE = {"R_TIME": "抄录时间不在美东交易时段", "R_SPOT": f"标的价与最近收盘偏离 > {SPOT_TOL:.0%}",
          "R_STALE": "最近收盘不在本地数据中（prices_daily.csv 未更新到抄录时刻之前的最后一个交易日）",
          "R_BID0": "bid 留空、为 0 或为负", "R_TICKER": "不在十四只", "R_PARSE": "字段无法解析",
          "R_DATE": f"抄录日早于快照日 {SNAP_DATE.date()}", "R_DTE": "DTE 不在 25–70 天",
          "R_OTM": "K/S − 1 不在 0–40%", "R_OI_NEG": "持仓量为负",
          "R_IV_RANGE": f"IV 不在 {cu.IV_RANGE[0]:.0%}–{cu.IV_RANGE[1]:.0%}",
          "R_IV_MID": f"IV 与由 mid 反解的 IV 相差 > {cu.IV_MID_TOL * 100:.0f} 个波动率点，或 mid 反解不出 IV"}
FILE_REFUSE = {"F_EMPTY": "文件为零字节（或只有空白）", "F_NOROWS": "只有表头，没有报价行",
               "F_COLS": "表头缺少必需列"}
REQUIRED = ("ticker", "expiry", "strike", "bid", "ask", "time", "underlying")
DECISION_REFUSED = "拒绝评分"


class QuoteFileError(ValueError):
    """整个输入文件被拒绝：code 为 FILE_REFUSE 的键，detail 为补充说明。"""

    def __init__(self, code: str, detail: str = ""):
        self.code, self.detail = code, detail
        super().__init__(f"{FILE_REFUSE[code]}{('：' + detail) if detail else ''}（{code}）")


# ================================================================== 解析
def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    low = {str(c).strip().lower(): c for c in df.columns}
    out = pd.DataFrame(index=df.index)
    for k, al in ALIASES.items():
        src = next((low[a.lower()] for a in al if a.lower() in low), None)
        out[k] = df[src] if src is not None else np.nan
    return out


def parse_iv(x) -> float:
    """0.62、62、'62%'、'62.0 %' → 0.62；> 5 视为百分数。"""
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return float("nan")
    s = str(x).strip().replace(",", "")
    pct = s.endswith("%")
    s = s.rstrip("%").strip()
    try:
        v = float(s)
    except ValueError:
        return float("nan")
    if pct or v > 5:
        v /= 100.0
    return v


def parse_time(x, tz=None) -> pd.Timestamp | None:
    """返回美东时间的 Timestamp；不带时区的按 tz（缺省美东）解释。必须带完整日期（DATE_RE），
    只有钟点（如 '15:30'、'3:30 PM'）返回 None——否则 pandas 会补上运行当天的日期，结果随运行日变化。"""
    if x is None or (isinstance(x, float) and not np.isfinite(x)) or str(x).strip() == "":
        return None
    s = str(x).strip()
    if not DATE_RE.search(s):
        return None
    s = re.sub(r"\s*(ET|EST|EDT)$", "", s, flags=re.I)
    try:
        ts = pd.Timestamp(s)
    except (ValueError, TypeError):
        return None
    if ts.tzinfo is None:
        zone = ET
        if tz is not None and not (isinstance(tz, float) and np.isnan(tz)) and str(tz).strip():
            try:
                zone = ZoneInfo(str(tz).strip())
            except Exception:  # noqa: BLE001
                return None
        ts = ts.tz_localize(zone)
    return ts.tz_convert(ET)


def in_market_hours(ts_et: pd.Timestamp) -> bool:
    d = pd.Timestamp(ts_et.date())
    if d not in common.sessions():
        return False
    end = close_time(d)
    hm = (ts_et.hour, ts_et.minute + ts_et.second / 60.0)
    return (OPEN[0], OPEN[1]) <= hm <= (end[0], end[1])


def close_time(d: pd.Timestamp) -> tuple[int, int]:
    return EARLY_CLOSE if pd.Timestamp(d) in common.early_closes() else CLOSE


def expected_close_session(ts_et: pd.Timestamp) -> pd.Timestamp:
    """抄录时刻之前已经发生的最后一个收盘所在的交易日：抄录日是交易日且时刻不早于当日收盘 → 当日，否则前一交易日。"""
    d = pd.Timestamp(ts_et.date())
    s = common.sessions()
    if d in s and (ts_et.hour, ts_et.minute + ts_et.second / 60.0) >= close_time(d):
        return d
    i = int(s.searchsorted(d, side="left"))
    return s[i - 1]


def latest_close(ticker: str, ts) -> tuple[pd.Timestamp | None, float, bool]:
    """(最近收盘日, close_raw, 是否过期)。最近收盘 = 抄录时刻之前已经发生的最后一个收盘；本地数据里的最后一个收盘早于
    expected_close_session → 过期（stale = True），此时仍返回本地最后一个收盘，但调用方应拒绝。
    ts 为不带钟点的日期（Timestamp 在 00:00）时，等价于'该日开盘前'。"""
    ts = pd.Timestamp(ts)
    if ts.tzinfo is None:
        ts = ts.tz_localize(ET)
    ts = ts.tz_convert(ET)
    exp = expected_close_session(ts)
    pt = sg.price_table(ticker).close_raw.dropna()
    pt = pt[pt.index <= exp]
    if pt.empty:
        return None, float("nan"), True
    return pt.index[-1], float(pt.iloc[-1]), bool(pt.index[-1] < exp)


def refusal_codes(q: dict) -> list[str]:
    """逐行拒绝条件（任何一条成立即拒绝）；返回代码列表（空 = 接受）。"""
    codes = []
    if q["ticker"] not in cu.T14:
        codes.append("R_TICKER")
    if q.get("bad_fields"):
        codes.append("R_PARSE")
    for k in ("strike", "underlying", "expiry"):
        if q.get(k) is None or (isinstance(q.get(k), float) and not np.isfinite(q[k])):
            codes.append("R_PARSE")
            break
    ts = q.get("ts")
    if ts is None:
        codes += ["R_PARSE", "R_TIME"]
    elif not in_market_hours(ts):
        codes.append("R_TIME")
    if not (np.isfinite(q.get("bid", np.nan)) and q["bid"] > 0) and "bid" not in q.get("bad_fields", []):
        codes.append("R_BID0")
    if np.isfinite(q.get("oi", np.nan)) and q["oi"] < 0:
        codes.append("R_OI_NEG")
    iv = q.get("iv", np.nan)
    if np.isfinite(iv) and not (cu.IV_RANGE[0] - 1e-12 <= iv <= cu.IV_RANGE[1] + 1e-12):
        codes.append("R_IV_RANGE")
    if ts is not None and q["ticker"] in cu.T14:
        d = pd.Timestamp(ts.date())
        if d < SNAP_DATE:
            codes.append("R_DATE")
        _, c, stale = latest_close(q["ticker"], ts)
        S = q.get("underlying", np.nan)
        if stale:
            codes.append("R_STALE")
        elif not (np.isfinite(c) and np.isfinite(S) and abs(S / c - 1.0) <= SPOT_TOL + 1e-12):
            codes.append("R_SPOT")
        if q.get("expiry") is not None and np.isfinite(q.get("strike", np.nan)) and np.isfinite(S) and S > 0:
            dte = (pd.Timestamp(q["expiry"]) - d).days
            if not (cu.LIST_DTE[0] <= dte <= cu.LIST_DTE[1]):
                codes.append("R_DTE")
            m = q["strike"] / S - 1.0
            if not (cu.OTM_RANGE[0] - 1e-9 <= m <= cu.OTM_RANGE[1] + 1e-9):
                codes.append("R_OTM")
            ivm = mid_iv(q["ticker"], d, q["expiry"], q["strike"], q.get("bid", np.nan), q.get("ask", np.nan), S)
            q["iv_mid"] = ivm
            # 标的价已被拒（R_SPOT、R_STALE）时不再比较：反解用的正是这个标的价
            if np.isfinite(iv) and dte > 0 and not {"R_IV_RANGE", "R_SPOT", "R_STALE"} & set(codes):
                if np.isfinite(q.get("bid", np.nan)) and np.isfinite(q.get("ask", np.nan)) and q["ask"] > q["bid"] > 0:
                    if not (np.isfinite(ivm) and abs(iv - ivm) <= cu.IV_MID_TOL + 1e-12):
                        codes.append("R_IV_MID")
    return list(dict.fromkeys(codes))


def refusal_text(q: dict, codes: list[str]) -> str:
    """拒绝理由文字；R_PARSE 逐项写明字段与原文。"""
    def one(c):
        if c == "R_PARSE" and q.get("parse_issues"):
            return "；".join(q["parse_issues"])
        return REFUSE[c]
    return "；".join(one(c) for c in codes)


def mid_iv(ticker: str, t, expiry, strike: float, bid: float, ask: float, S: float) -> float:
    """由 mid 反解的 IV（与 signals.candidates 同法：扣 (t, e] 内实际股息现值的 BS，r = common.rate(t)，T = DTE/365）。
    bid、ask 无效（缺失或 ask ≤ bid）时返回 NaN；mid 超出无套利范围时 core.black_implied_vol 返回 NaN。"""
    if not (np.isfinite(bid) and np.isfinite(ask) and ask > bid and np.isfinite(S) and S > 0 and np.isfinite(strike)):
        return float("nan")
    t, e = pd.Timestamp(t), pd.Timestamp(expiry)
    dte = (e - t).days
    if dte <= 0:
        return float("nan")
    r = common.rate(t)
    exd, amt = sg.raw_divs(ticker, t, e)
    pv = sg.pv_divs(exd, amt, t, r, dte)
    v = sg.bs_implied_vol(np.array([0.5 * (bid + ask)]), np.array([S - pv]), np.array([float(strike)]),
                          np.array([dte / 365.0]), r)
    v = float(np.asarray(v, float).ravel()[0])
    return v if np.isfinite(v) and v > 0 else float("nan")


def read_quotes(path: Path) -> list[dict]:
    """读入报价 CSV。整个文件不可用时抛 QuoteFileError：零字节或只有空白（F_EMPTY）、只有表头（F_NOROWS）、
    缺少必需列（F_COLS）。"""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0 or not path.read_bytes().strip():
        raise QuoteFileError("F_EMPTY", cu.rel(path))
    try:
        raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError:
        raise QuoteFileError("F_EMPTY", cu.rel(path)) from None
    low = {str(c).strip().lower() for c in raw.columns}
    miss = [k for k in REQUIRED if not any(a.lower() in low for a in ALIASES[k])]
    if miss:
        raise QuoteFileError("F_COLS", "缺 " + "、".join(miss))
    raw = raw[[any(str(v).strip() for v in row) for row in raw.itertuples(index=False)]]
    if raw.empty:
        raise QuoteFileError("F_NOROWS", cu.rel(path))
    df = normalize_columns(raw)
    out = []
    for i, r in df.iterrows():
        raw = {k: raw_str(getattr(r, k)) for k in ("expiry", "strike", "bid", "ask", "iv", "oi", "time", "underlying")}
        try:
            e = pd.Timestamp(raw["expiry"]) if raw["expiry"] else None
        except (ValueError, TypeError):
            e = None
        q = {"row": int(i) + 1, "ticker": str(r.ticker).strip().upper(), "expiry": e, "strike": parse_num(raw["strike"]),
             "bid": parse_num(raw["bid"]), "ask": parse_num(raw["ask"]), "iv": parse_iv(raw["iv"]),
             "oi": parse_num(raw["oi"]), "time_raw": raw["time"], "ts": parse_time(raw["time"], r.tz if "tz" in r else None),
             "underlying": parse_num(raw["underlying"]), "note": "" if pd.isna(r.note) else str(r.note), "raw": raw}
        q["parse_issues"], q["bad_fields"] = parse_issues(q)
        out.append(q)
    return out


def raw_str(v) -> str:
    """单元格原文（去首尾空白）；缺失为空串。"""
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return ""
    return str(v).strip()


def parse_num(s: str) -> float:
    """数字字段：空串或无法解析返回 NaN（是留空还是填错由 parse_issues 依原文区分）。"""
    try:
        x = float(str(s).replace(",", ""))
        return x if np.isfinite(x) else float("nan")
    except (ValueError, TypeError):
        return float("nan")


FIELD_LABEL = {"iv": "IV", "oi": "OI", "bid": "bid", "ask": "ask", "strike": "strike", "underlying": "underlying",
               "expiry": "expiry", "time": "抄录时间"}
OPTIONAL_BLANK = ("iv", "oi", "bid", "ask")   # 留空有定义（IV 由 mid 反解、OI 未知、bid → R_BID0、ask → 只列不判）


def lab(k: str) -> str:
    """字段标签后接中文时的写法：英文标签后空一格，中文标签不空。"""
    x = FIELD_LABEL[k]
    return x + " " if x.isascii() else x


def parse_issues(q: dict) -> tuple[list[str], list[str]]:
    """逐字段比对原文与解析结果：填了却无法解析 → “<字段> 无法解析：<原文>”；必需字段留空 → “<字段> 缺失”。
    返回（问题文字列表, 无法解析的字段标签列表）。"""
    raw = q.get("raw", {})
    issues, bad = [], []
    for k in ("strike", "underlying", "expiry", "time", "bid", "ask", "iv", "oi"):
        s = raw.get(k, "")
        v = q.get("ts" if k == "time" else k)
        ok = v is not None and not (isinstance(v, float) and not np.isfinite(v))
        if s and not ok:
            tail = "（须带完整日期）" if k == "time" else ""
            issues.append(f"{lab(k)}无法解析{tail}：{s}")
            bad.append(FIELD_LABEL[k])
        elif not s and k not in OPTIONAL_BLANK:
            issues.append(f"{lab(k)}缺失")
    return issues, bad


# ================================================================== 状态
def load_state() -> tuple[pd.DataFrame, pd.DataFrame]:
    if not DAY_STATE.exists() or not EXP_STATE.exists():
        raise SystemExit(f"缺少快照状态文件 {cu.rel(DAY_STATE)} / {cu.rel(EXP_STATE)}：请先运行 src/cc14/rich/current.py。")
    ds = pd.read_csv(DAY_STATE, parse_dates=["t", "earn_next_d"])
    es = pd.read_csv(EXP_STATE, parse_dates=["expiry"])
    return ds, es


def day_for(ds: pd.DataFrame, ticker: str, S: float, r: float) -> dict:
    row = ds[ds.ticker == ticker]
    d = row.iloc[0].to_dict() if len(row) else {}
    d = {k: (v if not (isinstance(v, float) and np.isnan(v)) else np.nan) for k, v in d.items()}
    d["short_listing"] = bool(str(d.get("short_listing", "False")).lower() == "true" or d.get("short_listing") is True)
    d["S"] = S
    d["r"] = r
    return d


# ================================================================== 评分
OUT_COLS = ["row", "ticker", "expiry", "strike", "bid", "ask", "iv", "iv_mid", "oi", "time_et", "underlying", "note", "status",
            "decision", "action", "reason_codes", "reason_text", "dte", "moneyness", "sigma_K", "model_label",
            "pred_T1_bid_vol", "top30_n", "top30_frac_below", "sigma_star", "sigma_star_flag", "sigma_star30",
            "sigma_star30_flag", "sat_sigma", "pred_at_sat", "path_basis", "path_stratum", "path_stratum_point",
            "path_pnl_bid_S", "path_ci_lo", "path_ci_lo_point", "sigma_path_mean0",
            "sigma_path_ci0", "path_scaled_ci_lo", "sigma_path_scaled_mean0", "sigma_path_scaled_ci0", "yhat_box_max",
            "T4", "t3_flag", "t3_source", "t3_kind", "t3_cc_wording_ok", "t3_wording", "t3_earn", "t3_mean", "ratio_20",
            "cap_20", "earn_state",
            "snapshot_note", "bad_fields"]


def score_one(q: dict, refs: dict, engine: cu.PathEngine, ds: pd.DataFrame, es: pd.DataFrame) -> dict:
    tk = q["ticker"]
    ts = q["ts"]
    t = pd.Timestamp(ts.date())
    S = float(q["underlying"])
    r = common.rate(t)
    iv = q["iv"]
    chain = pd.DataFrame({"ticker": [tk], "expiry": [q["expiry"]], "strike": [q["strike"]], "option_type": ["C"],
                          "bid": [q["bid"]], "ask": [q["ask"]], "implied_volatility": [iv]})
    base = {"status": "已评分", "snapshot_note": f"日层信号与 G6 取自 {SNAP_DATE.date()} 快照；{cu.label_expired()}"}
    cand, fun = sg.candidates(chain, t, S, r, ticker=tk, dte_range=cu.LIST_DTE)
    appl = bool(tk in refs["pos"].index and float(refs["pos"].loc[tk, "shares_13f"]) > 0)
    if cand.empty:
        lr = pd.Series({"bid": q["bid"], "ask": q["ask"]})
        code = cu.list_reason(lr)
        dec, codes = cu.decide(applicable=appl, scope=cu.SCOPE_LIST, list_code=code)
        return {**base, "decision": dec, "action": cu.ACTION.get(dec, ""), "reason_codes": "|".join(codes),
                "reason_text": cu.reason_text(codes), "dte": (pd.Timestamp(q["expiry"]) - t).days,
                "moneyness": q["strike"] / S - 1.0}
    e = pd.Timestamp(q["expiry"])
    ex = es[(es.ticker == tk) & (es.expiry == e)]
    if "chain_source" in ex and len(ex) > 1:
        ex = ex.sort_values("chain_source", key=lambda c: c.astype(str).eq(cu.SRC_FILL)).iloc[:1]
    if "chain_source" in ex and len(ex) and str(ex.chain_source.iloc[0]) == cu.SRC_FILL:
        base["snapshot_note"] += "；该到期不在 DoltHub 快照，G6 取自 Cboe 链"
    skew = {e: (float(ex.iv110.iloc[0]), float(ex.atm_iv_e.iloc[0]), float(ex.G6.iloc[0]))} if len(ex) else {}
    cs = sg.contract_signals(tk, t, cand, S, r, skew)
    cand = pd.concat([cand, cs], axis=1)
    g4 = cu.G4Ref(refs["alldays"], tk, t)
    cand["G4_pct"] = g4.pct(cand.G4.to_numpy(float))
    cand["G6_pct"] = float(ex.G6_pct.iloc[0]) if len(ex) and np.isfinite(ex.G6_pct.iloc[0]) else np.nan
    if not len(ex):
        cand["G6"] = np.nan
    day = day_for(ds, tk, S, r)
    oi = pd.Series([q["oi"]], index=cand.index)
    sc, _ = cu.score_contracts(tk, t, cand, day, refs, engine, oi=oi)
    row = sc.iloc[0].to_dict()
    row["earn_state"] = row.get("G7_state", "")
    if not len(ex):
        row["reason_text"] = row.get("reason_text", "") + f"；该到期不在 {SNAP_DATE.date()} 快照，G6 缺失"
    return {**base, **{k: row.get(k) for k in OUT_COLS if k in row}}


def score_file(path: Path, refs: dict | None = None, engine: cu.PathEngine | None = None,
               quotes: list[dict] | None = None) -> pd.DataFrame:
    """逐行评分；整个文件不可用时 read_quotes 抛 QuoteFileError。"""
    quotes = read_quotes(path) if quotes is None else quotes
    ds, es = load_state()
    refs = refs or cu.load_refs()
    engine = engine or cu.PathEngine()
    rows = []
    for q in quotes:
        rec = {"row": q["row"], "ticker": q["ticker"], "expiry": q["expiry"].date() if q["expiry"] is not None else "",
               "strike": q["strike"], "bid": q["bid"], "ask": q["ask"], "iv": q["iv"], "oi": q["oi"],
               "time_et": q["ts"].strftime("%Y-%m-%d %H:%M") if q["ts"] is not None else q["time_raw"],
               "underlying": q["underlying"], "note": q["note"], "bad_fields": "|".join(q.get("bad_fields", []))}
        codes = refusal_codes(q)
        rec["iv_mid"] = q.get("iv_mid", np.nan)
        if codes:
            rec.update({"status": DECISION_REFUSED, "decision": DECISION_REFUSED, "action": "不评分",
                        "reason_codes": "|".join(codes), "reason_text": refusal_text(q, codes)})
        else:
            res = score_one(q, refs, engine, ds, es)
            rec.update({k: v for k, v in res.items() if k not in rec})
        rows.append(rec)
    out = pd.DataFrame(rows)
    for c in OUT_COLS:
        if c not in out:
            out[c] = np.nan
    return out[OUT_COLS]


def num(x) -> float:
    """转成有限浮点数；不能转或非有限返回 NaN。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return float("nan")
    return v if np.isfinite(v) else float("nan")


def txt(x) -> str:
    """字符串字段：缺失（None、NaN、'nan'、'—'）返回空串。"""
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return ""
    s = str(x).strip()
    return "" if s.lower() in ("nan", "none", "nat", "—") else s


def fmt(x, d=2, pct=False) -> str:
    """数字格式化；缺失返回空串（调用方据此整段省略，屏幕上不出现 nan 或占位符）。"""
    v = num(x)
    if not np.isfinite(v):
        return ""
    return f"{v:.{d}%}" if pct else f"{v:.{d}f}"


def paren(s: str) -> str:
    """非空时加中文括号，空串不加（屏幕上不出现空括号）。"""
    return f"（{s}）" if s else ""


def join(parts, sep="，") -> str:
    return sep.join(p for p in parts if p)


def screen_lines(r) -> list[str]:
    """一行评分结果的屏幕文字。缺失的数字整段省略；拒绝评分、只列不判与不下判断的行只打一个平实的标签。"""
    bad = set(txt(getattr(r, "bad_fields", "")).split("|")) - {""}

    def fld(lab, val, blank):
        return val if val else (f"{lab} 无法解析" if lab in bad else blank)
    head = join([f"[{r.row}] {txt(r.ticker) or '代码缺失'}",
                 fld("expiry", txt(r.expiry), "到期缺失"),
                 fld("strike", f"K={fmt(r.strike)}" if fmt(r.strike) else "", "K 缺失"),
                 fld("bid", f"bid={fmt(r.bid)}" if fmt(r.bid) else "", "bid 未填"),
                 fld("ask", f"ask={fmt(r.ask)}" if fmt(r.ask) else "", "ask 未填"),
                 fld("IV", f"IV={fmt(r.iv, 1, True)}" if fmt(r.iv) else "", "IV 未填（由 mid 反解）"),
                 "OI 无法解析" if "OI" in bad else ""], " ")
    out = [head]
    codes = txt(r.reason_codes)
    why = (txt(r.reason_text) + paren(codes)) if txt(r.reason_text) else codes
    if r.status == DECISION_REFUSED:
        return out + [f"    {DECISION_REFUSED}" + (f"：{why}" if why else "")]
    dec = txt(r.decision)
    if dec in (cu.SCOPE_LIST, cu.SCOPE_LONG) or (dec == cu.DEC_NA and "L_" in codes):
        lab = {cu.SCOPE_LIST: "只列不判", cu.SCOPE_LONG: cu.SCOPE_LONG}.get(dec, cu.DEC_NA)
        out.append(f"    {lab}，不下判断" + (f"：{why}" if why else ""))
        if dec != cu.SCOPE_LONG:
            return out
    else:
        act = txt(r.action)
        out.append(f"    判断：{act if act.startswith(dec) else join([dec, act])}")
        if why:
            out.append(f"    理由：{why}")
    lab = txt(r.model_label)
    if lab in (cu.MODEL_LABEL["own"], cu.MODEL_LABEL["pooled"]):
        pb, bx = fmt(r.pred_T1_bid_vol), fmt(r.yhat_box_max, 3)
        ss = fmt(r.sigma_star, 1, True)
        sflag = txt(r.sigma_star_flag)
        out.append(f"    {lab}：" + join([f"预测 T1_bid {pb} 个波动率点" if pb else "无预测",
                                          f"模型 ŷ 上界 {bx}" if bx else "",
                                          (f"σ* {ss}" + paren(sflag)) if ss else (f"σ* {sflag}" if sflag else "")], "；"))
    basis = txt(r.path_basis)
    if basis:
        lo, mean = fmt(r.path_ci_lo, 2, True), fmt(r.path_pnl_bid_S, 2, True)
        s0 = fmt(r.sigma_path_mean0, 1, True)
        lab_s = cu.PATH_ROOT_LABEL.get(basis, basis)
        out.append(f"    价格路径{paren(join([basis, txt(r.path_stratum)]))}：" + join([
            f"对冲损益均值 {mean}" if mean else "", f"CI 下限 {lo}" if lo else "无 CI（季度块不足）",
            f"{lab_s}：均值 = 0 处 {s0}" if s0 else f"{lab_s}：无解"], "；"))
        slo, s0s = fmt(r.path_scaled_ci_lo, 2, True), fmt(r.sigma_path_scaled_mean0, 1, True)
        if slo or s0s:
            out.append("    本名窗口按当前 σ̂ 标准化：" + join([f"CI 下限 {slo}" if slo else "",
                                                           f"{cu.PATH_ROOT_LABEL[cu.SCALED_OWN]}：均值 = 0 处 {s0s}" if s0s else ""], "；"))
        pt = txt(r.path_stratum_point)
        if pt and pt != txt(r.path_stratum):
            lp = fmt(r.path_ci_lo_point, 2, True)
            out.append(f"    G7“{txt(r.earn_state)}”按跨取上面的层；点估计层“{pt}”" + (f"CI 下限 {lp}，" if lp else "") + "只作对照")
    t4 = fmt(r.T4, 1, True)
    if t4:
        cc = r.t3_cc_wording_ok
        t3 = cu.t3_wording(txt(r.t3_flag), txt(r.t3_kind), bool(cc) if isinstance(cc, (bool, np.bool_)) else False)
        m3 = fmt(r.t3_mean, 2, True)
        out.append(f"    T4 {t4}，同时 T3 格{paren(txt(r.t3_earn))}：{t3}" + (f"，均值 {m3}" if m3 else ""))
    return out


def score_years(out: pd.DataFrame) -> list[pd.Timestamp]:
    """表头用的打分日：已评分行的抄录日（去重），没有已评分行时用快照日。"""
    ts = pd.to_datetime(out.loc[out.status != DECISION_REFUSED, "time_et"], errors="coerce").dropna()
    ys = sorted({pd.Timestamp(f"{x.year}-12-31") for x in ts}) or [SNAP_DATE]
    return ys


def header_lines(out: pd.DataFrame, refs: dict) -> list[str]:
    lines = [f"cc14-rich 手工评分（{SNAP_DATE.date()} 快照的日层信号；不是定时任务，不接入数据源，不下单）"]
    for t in score_years(out):
        lines.append("模型上界：" + cu.box_phrase(cu.model_bounds(refs, t)))
    return lines


def print_table(out: pd.DataFrame, refs: dict | None = None):
    refs = refs or cu.load_refs()
    for ln in header_lines(out, refs):
        print(ln)
    for r in out.itertuples():
        for ln in screen_lines(r):
            print(ln)


def write_manifest(inp: Path, out_path: Path, args, t0: datetime, out: pd.DataFrame):
    inputs = {cu.rel(inp): cu.sha256(inp)}
    for p in (DAY_STATE, EXP_STATE, cu.OUT / "run_manifest_current.json", common.CC / "prices_daily.csv",
              common.CC / "earnings_dates.csv", common.CC / "dividends.csv", common.CC / "trading_calendar.csv",
              common.CC / "positions.csv", common.DATA / "aux" / "dtb3_daily.csv"):
        if p.exists():
            inputs[cu.rel(p)] = cu.sha256(p)
    inputs.update(cu.READ)
    code = [Path(__file__).resolve(), Path(cu.__file__).resolve(), Path(sg.__file__).resolve(),
            Path(common.__file__).resolve()]
    man = {"script": cu.rel(Path(__file__)), "spec": f"research/cc14/rich/SPEC.md {cu.SPEC_VER} §5（PR6）",
           "run_utc": t0.isoformat(timespec="seconds"), "argv": sys.argv[1:],
           "parameters": {"open": OPEN, "close": CLOSE, "early_close": EARLY_CLOSE, "spot_tol": SPOT_TOL,
                          "snapshot": str(SNAP_DATE.date()), "list_dte": cu.LIST_DTE, "score_dte": cu.SCORE_DTE},
           "inputs_sha256": dict(sorted(inputs.items())),
           "code_sha256": {cu.rel(p): cu.sha256(p) for p in code},
           "counts": {"rows": int(len(out)), "by_decision": {k: int(v) for k, v in out.decision.value_counts().items()}},
           "outputs": {cu.rel(out_path): cu.sha256(out_path)}}
    mp = out_path.with_name(out_path.stem + "_manifest.json")
    mp.write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return mp


def main(argv=None):
    ap = argparse.ArgumentParser(description="cc14-rich 手工评分：IB 抄录的 call 报价 → 三选一判断与理由代码")
    ap.add_argument("csv", type=Path)
    ap.add_argument("--out", type=Path, default=None, help="输出 CSV（缺省：输入文件名加 _scored.csv）")
    args = ap.parse_args(argv)
    t0 = datetime.now(timezone.utc)
    inp = args.csv.resolve()
    try:
        quotes = read_quotes(inp)
    except QuoteFileError as e:
        print(f"{DECISION_REFUSED}（整个文件）：{e}")
        raise SystemExit(2)
    refs = cu.load_refs()
    out = score_file(inp, refs=refs, quotes=quotes)
    print_table(out, refs)
    op = (args.out or inp.with_name(inp.stem + "_scored.csv")).resolve()
    out.to_csv(op, index=False)
    mp = write_manifest(inp, op, args, t0, out)
    print(f"写出 {cu.rel(op)}、{cu.rel(mp)}")
    return out


if __name__ == "__main__":
    main()
