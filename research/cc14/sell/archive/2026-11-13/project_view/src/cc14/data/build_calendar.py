"""cc14 交易日历：data/cc14/trading_calendar.csv（2016-01-01..2027-12-31 每个日历日一行）。

格式（common.py）：date,is_session,early_close,note
  is_session  = NYSE 正常开市（1/0）；early_close = 13:00 ET 提前收市（1/0，只在 is_session=1 时可能为 1）。

规则（NYSE Rule 7.2 的常规假日与历年惯例）：
  新年（1/1；周日顺延周一；周六不补休）、马丁·路德·金纪念日（1 月第三个周一）、华盛顿诞辰（2 月第三个周一）、
  耶稣受难日（复活节前的周五）、阵亡将士纪念日（5 月最后一个周一）、六月节（2022 年起，6/19，周六提前、周日顺延）、
  独立日（7/4，周六提前、周日顺延）、劳动节（9 月第一个周一）、感恩节（11 月第四个周四）、圣诞（12/25，周六提前、周日顺延）。
  临时休市：2018-12-05（老布什国葬）、2025-01-09（卡特国葬）。
  13:00 早收：感恩节次日；7/3（当日为周一至周四，且 7/4 不休市补在 7/3）；12/24（当日为周一至周四）。
2026–2027 年的假日与早收逐日对照存档页面 data/cc_overvalued/raw/web/nyse_hours-calendars.html，不一致则报错退出。
历史部分（2016-01-04..2026-09-25）用 SPY 价格日期逐日核对。

用法：/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/data/build_calendar.py
"""
from __future__ import annotations

import html
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(HERE))
import fetch_prices as fp  # noqa: E402  （运行清单、sha256 共用）

CC = ROOT / "data" / "cc14"
NYSE_PAGE = ROOT / "data" / "cc_overvalued" / "raw" / "web" / "nyse_hours-calendars.html"
CAL_START, CAL_END = date(2016, 1, 1), date(2027, 12, 31)
SPECIAL_CLOSED = {date(2018, 12, 5): "临时休市：George H. W. Bush 国葬日", date(2025, 1, 9): "临时休市：Jimmy Carter 国葬日"}
CHECK_FROM, CHECK_TO = pd.Timestamp("2016-01-04"), pd.Timestamp("2026-09-25")


# ------------------------------------------------------------------ 规则
def easter(y: int) -> date:
    """格里历复活节（Anonymous Gregorian algorithm）。"""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return date(y, month, day)


def nth_weekday(y: int, m: int, wd: int, n: int) -> date:
    d = date(y, m, 1)
    d += timedelta(days=(wd - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def last_weekday(y: int, m: int, wd: int) -> date:
    d = date(y, m + 1, 1) - timedelta(days=1) if m < 12 else date(y, 12, 31)
    return d - timedelta(days=(d.weekday() - wd) % 7)


def observed(d: date, sat_to_fri: bool = True) -> date | None:
    if d.weekday() == 5:
        return d - timedelta(days=1) if sat_to_fri else None
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def holidays(y: int) -> dict[date, str]:
    h: dict[date, str] = {}
    ny = observed(date(y, 1, 1), sat_to_fri=False)      # 周六的新年不补休（前一年 12/31 照常开市）
    if ny:
        h[ny] = "休市：新年 New Year's Day"
    h[nth_weekday(y, 1, 0, 3)] = "休市：马丁·路德·金纪念日 MLK Day"
    h[nth_weekday(y, 2, 0, 3)] = "休市：华盛顿诞辰 Washington's Birthday"
    h[easter(y) - timedelta(days=2)] = "休市：耶稣受难日 Good Friday"
    h[last_weekday(y, 5, 0)] = "休市：阵亡将士纪念日 Memorial Day"
    if y >= 2022:
        h[observed(date(y, 6, 19))] = "休市：六月节 Juneteenth"
    h[observed(date(y, 7, 4))] = "休市：独立日 Independence Day"
    h[nth_weekday(y, 9, 0, 1)] = "休市：劳动节 Labor Day"
    h[nth_weekday(y, 11, 3, 4)] = "休市：感恩节 Thanksgiving"
    h[observed(date(y, 12, 25))] = "休市：圣诞 Christmas"
    for d, s in SPECIAL_CLOSED.items():
        if d.year == y:
            h[d] = s
    return h


def early_closes(y: int, hol: dict[date, str]) -> dict[date, str]:
    e = {nth_weekday(y, 11, 3, 4) + timedelta(days=1): "13:00 早收：感恩节次日"}
    for d, s in [(date(y, 7, 3), "13:00 早收：独立日前一日"), (date(y, 12, 24), "13:00 早收：平安夜")]:
        if d.weekday() <= 3 and d not in hol:
            e[d] = s
    return e


def build_calendar() -> pd.DataFrame:
    hol, ec = {}, {}
    for y in range(CAL_START.year, CAL_END.year + 1):
        hy = holidays(y)
        hol.update(hy)
        ec.update(early_closes(y, hy))
    rows = []
    d = CAL_START
    while d <= CAL_END:
        if d.weekday() >= 5:
            rows.append((d, 0, 0, "周末"))
        elif d in hol:
            rows.append((d, 0, 0, hol[d]))
        elif d in ec:
            rows.append((d, 1, 1, ec[d]))
        else:
            rows.append((d, 1, 0, ""))
        d += timedelta(days=1)
    return pd.DataFrame(rows, columns=["date", "is_session", "early_close", "note"])


# ------------------------------------------------------------------ NYSE 页面对照
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                      "September", "October", "November", "December"], 1)}
DATE_RE = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2})"


def parse_nyse_page(p: Path = NYSE_PAGE) -> dict:
    """解析存档页面的假日表（2026、2027、2028 三列）与早收脚注。返回 {'holidays': {年: [date]}, 'early': [date]}。"""
    t = re.sub(r"<[^>]+>", " ", p.read_text(encoding="utf-8"))
    t = re.sub(r"\s+", " ", html.unescape(t))
    i = t.index("All NYSE markets observe U.S. holidays")
    j = t.index("* Because the holiday falls", i)
    table = t[i:j]
    years = [int(x) for x in re.search(r"Holiday (\d{4}) (\d{4}) (\d{4})", table).groups()]
    body = table[re.search(r"Holiday \d{4} \d{4} \d{4}", table).end():]
    body = re.sub(r"\([^)]*\)", " ", body)          # 去掉 "(... observed)"：其中含假日名与日期，会干扰分列
    names = ["New Year’s Day", "Martin Luther King, Jr. Day", "Washington's Birthday", "Good Friday", "Memorial Day",
             "Juneteenth National Independence Day", "Independence Day", "Labor Day", "Thanksgiving Day", "Christmas Day"]
    out = {y: [] for y in years}
    pos, k0 = [], 0
    for n in names:                                    # 顺序查找（"Independence Day" 也是六月节全称的一部分）
        k0 = body.index(n, k0)
        pos.append(k0)
        k0 += len(n)
    for k, n in enumerate(names):
        seg = body[pos[k] + len(n): pos[k + 1] if k + 1 < len(names) else len(body)]
        cells = re.findall(DATE_RE + r"|—", seg)
        ds = [None if c[0] == "" else (c[0], int(c[1])) for c in cells]
        # "—" 在 findall 里表现为空元组成员
        if len(ds) != 3:
            raise ValueError(f"NYSE 页面解析失败：{n} 得到 {len(ds)} 列：{seg[:120]}")
        for y, c in zip(years, ds):
            if c is not None:
                out[y].append(date(y, MONTHS[c[0]], c[1]))
    foot = t[j: j + 2500]
    early = []
    for mo, dd, yy in re.findall(r"(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), (\d{4})", foot):
        early.append(date(int(yy), MONTHS[mo], int(dd)))
    early = sorted(set(d for d in early if not (d.month == 1 and d.day == 1)))   # 去掉脚注 * 中的 "January 1, 2028"
    return {"holidays": out, "early": early}


def page_compare(cal: pd.DataFrame) -> dict:
    pg = parse_nyse_page()
    c = cal.set_index("date")
    res = {"page_sha256": fp.sha256(NYSE_PAGE), "years": {}, "early_page": [str(d) for d in pg["early"]], "mismatch": []}
    for y, ds in pg["holidays"].items():
        if y > CAL_END.year:
            continue
        rule = sorted(d for d, r in c.iterrows() if d.year == y and r.is_session == 0 and r.note != "周末")
        res["years"][y] = {"page": [str(d) for d in sorted(ds)], "rule": [str(d) for d in rule]}
        if sorted(ds) != rule:
            res["mismatch"].append(f"{y} 假日不一致")
    for y in [2026, 2027]:
        pe = sorted(d for d in pg["early"] if d.year == y)
        re_ = sorted(d for d, r in c.iterrows() if d.year == y and r.early_close == 1)
        res["years"].setdefault(y, {})["early_page"] = [str(d) for d in pe]
        res["years"][y]["early_rule"] = [str(d) for d in re_]
        if pe != re_:
            res["mismatch"].append(f"{y} 早收不一致")
    return res


# ------------------------------------------------------------------ 与价格核对
def price_calendar_checks(cal: pd.DataFrame) -> dict:
    px = pd.read_csv(CC / "prices_daily.csv", parse_dates=["date"])
    meta = pd.read_csv(CC / "ticker_meta.csv", parse_dates=["first_valid_date"]).set_index("ticker")
    sess = pd.DatetimeIndex(pd.to_datetime(cal.loc[cal.is_session == 1, "date"]))
    sset = set(sess)
    out = {}
    nonsess = px[~px.date.isin(sset)]
    out["price_dates_not_session"] = [{"ticker": r.ticker, "date": str(r.date.date()), "volume": int(r.volume)}
                                      for r in nonsess.itertuples()]
    spy = set(px.loc[px.ticker == "SPY", "date"])
    for a, b, key in [(pd.Timestamp("2018-01-02"), CHECK_TO, "spy_missing_2018_2026"), (CHECK_FROM, CHECK_TO, "spy_missing_2016_2026")]:
        w = sess[(sess >= a) & (sess <= b)]
        out[key] = [str(d.date()) for d in w if d not in spy]
        out[key + "_n_sessions"] = int(len(w))
    # 各代码缺口：first_valid..最后价格日之间缺失的交易日
    gaps = []
    for t, g in px.groupby("ticker"):
        fv = meta.loc[t, "first_valid_date"]
        have = set(g.date)
        w = sess[(sess >= fv) & (sess <= g.date.max())]
        miss = [d for d in w if d not in have]
        gaps.append({"ticker": t, "first_valid": str(fv.date()), "n_sessions": int(len(w)), "n_missing": len(miss),
                     "missing": [str(d.date()) for d in miss[:30]]})
    out["gaps"] = gaps
    # 早收日 SPY 成交量 / 前 20 个交易日中位数（早收应明显偏低；只作参考）
    s = px[px.ticker == "SPY"].set_index("date")["volume"]
    med = s.rolling(20).median().shift(1)
    ecd = pd.to_datetime(cal.loc[(cal.early_close == 1), "date"])
    ecd = ecd[(ecd >= CHECK_FROM) & (ecd <= CHECK_TO)]
    out["early_close_spy_volume_ratio"] = [{"date": str(d.date()), "ratio": float(s[d] / med[d])} for d in ecd if d in s.index]
    return out


def main():
    cal = build_calendar()
    pc = page_compare(cal)
    if pc["mismatch"]:
        sys.exit(f"日历规则与 NYSE 页面不一致：{pc['mismatch']}")
    out = CC / "trading_calendar.csv"
    c2 = cal.copy()
    c2["date"] = c2["date"].map(lambda d: d.isoformat())
    c2.to_csv(out, index=False)
    checks = {"page_compare": pc, "n_days": int(len(cal)), "n_sessions": int(cal.is_session.sum()),
              "n_early_close": int(cal.early_close.sum()),
              "sessions_per_year": {int(y): int(v) for y, v in cal.groupby(pd.to_datetime(cal.date).dt.year).is_session.sum().items()}}
    checks.update(price_calendar_checks(cal))
    fp.write_manifest_section("build_calendar", {
        "script": fp.rel(Path(__file__)), "script_sha256": fp.sha256(Path(__file__)),
        "params": {"start": str(CAL_START), "end": str(CAL_END), "special_closed": {str(k): v for k, v in SPECIAL_CLOSED.items()}},
        "inputs": {fp.rel(NYSE_PAGE): fp.sha256(NYSE_PAGE), fp.rel(CC / "prices_daily.csv"): fp.sha256(CC / "prices_daily.csv"),
                   fp.rel(CC / "ticker_meta.csv"): fp.sha256(CC / "ticker_meta.csv")},
        "outputs": {fp.rel(out): fp.sha256(out)},
        "checks": checks,
    })
    print(f"[calendar] {len(cal)} 天，交易日 {checks['n_sessions']}，早收 {checks['n_early_close']}；"
          f"非交易日价格 {len(checks['price_dates_not_session'])} 条；SPY 缺 {len(checks['spy_missing_2016_2026'])} 个交易日")


if __name__ == "__main__":
    main()
