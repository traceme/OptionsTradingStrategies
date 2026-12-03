"""cc14：由存档构建事件数据（财报日、股息、股息政策、事件日历、指数成分）与数据报告。

规格：research/cc14/MODEL_SPEC.md（v0.2）§5（两日财报窗）、§11.6（除息）、§12、§16 第 4.6 条（事件日历）。
只读输入：data/earnings_dates.csv、data/earnings_dates_peers.csv（冻结，保留其 source 字符串）、
          data/cc14/raw/events/**（fetch_events.py 的存档）、data/cc_overvalued/raw/sec/（CBRS 424B4 解禁摘录、
          INTC/NBIS/LITE/CBRS 股息原文）、research/cc_overvalued/FACTS.md（CBRS 解禁表）、data/cc14/trading_calendar.csv。
输出（格式见 src/cc14/model/common.py 的文档串）：
  data/cc14/earnings_dates.csv     ticker,date,timing,source,confirmed,status
  data/cc14/dividends.csv          ticker,ex_date,pay_date,amount,currency,status,source
  data/cc14/dividend_policy.csv    十四只的派息政策
  data/cc14/event_calendar.csv     date,ticker,type,confirmed,source,note（ticker = ALL 为全市场事件）
  data/cc14/index_membership.csv   十四只的指数成分
  research/cc14/data/DATA_REPORT_events.md
  data/cc14/raw/events/_run_build_events.json   运行清单（输入 sha256、参数、时间）

财报日合并规则（每条都写进 source，报告里逐条列出）
  1. 冻结文件里 2018-01-01 起的历史行原样保留（source 不改）；status = reported。
  2. 冻结文件未覆盖的名字（BE TEM AXTI FORM WDC ENTG MXL HBM）：
     - 美国申报人以 SEC 8-K 第 2.02 项（业绩公告）的申报日为公布日，时段由 EDGAR acceptanceDateTime（UTC → 美东）判定：
       < 09:30 为 BMO，≥ 16:00 为 AMC，其间为 UNK。若 09:30 前申报、且 yfinance 日期正好是前一交易日，
       则取 yfinance 日期并记 AMC（前一晚公布、次晨补申报）。两种取法在 §5 两日窗下覆盖同一反应日。
     - 同一名字 40 天内有多份 2.02 时，只保留与 yfinance 日期吻合（±3 天）的那份，没有吻合的取最后一份；
       其余视为预告或其他 2.02 公告，不作财报日，列入报告。
     - HBM（40-F 申报人，6-K 无条目号）：以 6-K 附件中业绩新闻稿的电头日期（"Toronto, Ontario, <日期>"）为公布日，
       时段由新闻稿里的电话会日期定（次日上午开会 → AMC，同日开会 → BMO）；yfinance 只作对照，分歧逐条记录。
       （2026-09-28 更正：旧做法"yfinance 日期 + 0–3 天内有 6-K 佐证"漏掉了 yfinance 早一天的 4 次，
       因为 HBM 的 6-K 常在发稿后 1–3 天才申报。）
  3. 所有名字补缺：若另一来源（美国申报人用 8-K 2.02，外国申报人用 yfinance）有某次公告而现有行 40 天内都没有，
     视为缺季补入，source 注明；1–5 天的日期分歧只报告不改（保留冻结值）；6–40 天的额外公告只报告。
  4. 下一次财报：十四只一律自行判定。只有存档的公司公告（IR 事件 JSON / 财务日历）才记 confirmed=True、status=scheduled；
     否则按"去年同季公告日 + 364 天"（保持星期）估计，confirmed=False、status=estimated，yfinance 的日期只作对照。
     同业池沿用冻结文件的下一行，但 confirmed 一律按是否有存档公告重判（NVDA 11-17 无公告存档，降为 estimated；
     TSM 10-15 有 investor.tsmc.com 财务日历存档，记 scheduled）。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/data/build_events.py
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src.cc14.model import common  # noqa: E402

RAW = ROOT / "data" / "cc14" / "raw" / "events"
OUT = ROOT / "data" / "cc14"
REPORT = ROOT / "research" / "cc14" / "data" / "DATA_REPORT_events.md"
FROZEN = [ROOT / "data" / "earnings_dates.csv", ROOT / "data" / "earnings_dates_peers.csv"]
CCO_SEC = ROOT / "data" / "cc_overvalued" / "raw" / "sec"
FACTS = ROOT / "research" / "cc_overvalued" / "FACTS.md"

START = pd.Timestamp("2018-01-01")
TODAY = pd.Timestamp("2026-09-28")          # 构建日；公布日 ≤ TODAY 且已发生的记 reported
CAL_START, CAL_END = pd.Timestamp("2026-09-25"), pd.Timestamp("2027-01-31")
FOREIGN = {"TSM", "NBIS", "HBM"}
NEW_NAMES = ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MXL", "HBM"]   # 冻结文件未覆盖
PAYERS = ["MU", "WDC", "ENTG", "MRVL", "HBM"]
CLUSTER_DAYS = 40
MATCH_DAYS = 3

INPUTS: dict[str, str] = {}   # 运行清单：相对路径 → sha256


def rel(p: Path) -> str:
    return str(p.resolve().relative_to(ROOT))


def sha(p: Path) -> str:
    h = hashlib.sha256(p.read_bytes()).hexdigest()
    INPUTS[rel(p)] = h
    return h


def read_text(p: Path) -> str:
    sha(p)
    return p.read_text(encoding="utf-8", errors="ignore")


def flat(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s))


# ================================================================== 读取存档
def sec_filings(ticker: str) -> pd.DataFrame:
    frames = []
    for f in sorted((RAW / "sec" / "submissions").glob(f"{ticker}_*.json")):
        j = json.loads(read_text(f))
        frames.append(pd.DataFrame(j["filings"]["recent"] if "filings" in j else j))
    if not frames:
        return pd.DataFrame()
    d = pd.concat(frames, ignore_index=True).drop_duplicates("accessionNumber")
    d["filingDate"] = pd.to_datetime(d["filingDate"])
    acc = pd.to_datetime(d["acceptanceDateTime"], utc=True, errors="coerce")
    d["accepted_et"] = acc.dt.tz_convert("America/New_York")
    return d


def sec_202(ticker: str) -> pd.DataFrame:
    d = sec_filings(ticker)
    if d.empty:
        return pd.DataFrame(columns=["filed", "accepted_et", "timing", "acc"])
    k = d[d.form.isin(["8-K", "8-K/A"]) & d["items"].astype(str).str.contains(r"2\.02") & (d.form == "8-K")].copy()
    k = k[k.filingDate >= START - pd.Timedelta(days=60)]
    hm = k.accepted_et.dt.hour * 60 + k.accepted_et.dt.minute
    k["timing"] = np.where(hm < 9 * 60 + 30, "BMO", np.where(hm >= 16 * 60, "AMC", "UNK"))
    # 以美东日期为准（UTC 次日凌晨的申报在美东仍是当日晚间）
    k["filed"] = pd.to_datetime(k.accepted_et.dt.strftime("%Y-%m-%d"))
    k = k.rename(columns={"accessionNumber": "acc"})
    return k[["filed", "accepted_et", "timing", "acc"]].sort_values("filed").reset_index(drop=True)


MON = "January|February|March|April|May|June|July|August|September|October|November|December"
HBM_RELEASE = re.compile(r"Hudbay(?:[’']s)? (?:Minerals Inc\.? )?[^.]{0,160}?Results")
HBM_DATELINE = re.compile(rf"Toronto, Ontario,? ((?:{MON}) \d{{1,2}},? 20\d\d)")
HBM_CALL = re.compile(rf"(?:Date|Day)\s*:?\s*\w+day,? ((?:{MON}) \d{{1,2}},? 20\d\d)\s*Time\s*:?\s*([\d:]+ ?[ap]\.? ?m)", re.I)


def hbm_releases() -> pd.DataFrame:
    """HBM 业绩新闻稿（fetch_events.py 存档的 6-K 附件）。公布日 = 新闻稿开头的 "Toronto, Ontario, <日期>"；
    时段由电话会日期定：电话会在公布日之后的交易日（次日上午）→ AMC（前一晚发稿）；与公布日同一天 → BMO。"""
    out = []
    for f in sorted((RAW / "sec" / "filings").glob("HBM_*_*.htm")):
        if not re.match(r"(?:exhibit|ex)[-_]?99", f.name.split("_", 3)[-1], re.I):
            continue
        txt = flat(read_text(f))
        head = txt[:3000]
        m, h = HBM_DATELINE.search(head), HBM_RELEASE.search(head)
        if not (m and h):
            continue
        q = re.search(r"(first|second|third|fourth) quarter|full year|year.end", txt[m.end():m.end() + 600], re.I)
        if not q:            # 标题含 Results 但不是季度 / 年度业绩（如储量、钻探结果）
            continue
        day = pd.Timestamp(m.group(1).replace(",", "").replace("  ", " "))
        c = HBM_CALL.search(txt)
        call = pd.Timestamp(c.group(1).replace(",", "")) if c else pd.NaT
        if pd.isna(call):
            timing = "UNK"
        elif call == day:
            timing = "BMO"
        elif call > day:
            timing = "AMC"
        else:
            timing = "UNK"
        _, fd, acc, _ = f.name.split("_", 3)
        out.append({"date": day, "timing": timing, "call": call, "call_time": c.group(2) if c else "",
                    "dateline": m.group(0), "headline": h.group(0)[:120], "acc": acc, "filed": pd.Timestamp(fd), "file": rel(f)})
    d = pd.DataFrame(out, columns=["date", "timing", "call", "call_time", "dateline", "headline", "acc", "filed", "file"])
    return d.sort_values(["date", "filed"]).drop_duplicates("date").reset_index(drop=True)


def yf_earnings(ticker: str) -> pd.DataFrame:
    p = RAW / "yf" / f"{ticker}_earnings_dates.csv"
    if not p.exists():
        return pd.DataFrame(columns=["date", "timing", "reported"])
    sha(p)
    e = pd.read_csv(p)
    ts = pd.to_datetime(e["Earnings Date"], utc=True).dt.tz_convert("America/New_York")
    hm = ts.dt.hour * 60 + ts.dt.minute
    out = pd.DataFrame({
        "date": pd.to_datetime(ts.dt.strftime("%Y-%m-%d")),
        "timing": np.where(hm < 9 * 60 + 30, "BMO", np.where(hm >= 16 * 60, "AMC", "UNK")),
        "reported": e["Reported EPS"].notna() | (pd.to_datetime(ts.dt.strftime("%Y-%m-%d")) <= TODAY - pd.Timedelta(days=1)),
    })
    return out.sort_values("date").drop_duplicates("date").reset_index(drop=True)


def frozen() -> pd.DataFrame:
    fr = []
    for p in FROZEN:
        sha(p)
        f = pd.read_csv(p, parse_dates=["date"])
        f["frozen_file"] = rel(p)
        fr.append(f)
    f = pd.concat(fr, ignore_index=True)
    f["confirmed"] = f["confirmed"].astype(str).str.lower().isin(["true", "1"])
    return f


# ================================================================== 日历工具
SESS = common.sessions()


def to_session(d: pd.Timestamp) -> pd.Timestamp:
    return common.next_session(d)


def prev_session(d: pd.Timestamp) -> pd.Timestamp:
    i = SESS.searchsorted(pd.Timestamp(d), side="left")
    return SESS[i - 1]


# ================================================================== 财报日
def build_new_name(t: str, log: list) -> pd.DataFrame:
    """冻结文件未覆盖的名字：美国申报人用 8-K 2.02，HBM 用 6-K 附件里的业绩新闻稿。只返回已公布（≤ TODAY）的行。"""
    y = yf_earnings(t)
    ypast = y[y.date <= TODAY]
    rows = []
    if t == "HBM":
        # 以 6-K 附件中的业绩新闻稿为准（电头日期 + 电话会定时段）；yfinance 只作对照。
        # 旧做法"yfinance 日期 + 0–3 天内有 6-K"抓不出 yfinance 早一天的错：HBM 的 6-K 常在发稿后 1–3 天才申报。
        rel_ = hbm_releases()
        rel_ = rel_[(rel_.date >= START) & (rel_.date <= TODAY)]
        for _, r in rel_.iterrows():
            call = f"电话会 {r.call.date()} {r.call_time}" if pd.notna(r.call) else "未找到电话会时间"
            yn = ypast[(ypast.date - r.date).dt.days.abs() <= MATCH_DAYS]
            src = (f"SEC 6-K {r.acc} 业绩新闻稿（{r.file}）电头 \"{r.dateline}\"；{call} → {r.timing}")
            if len(yn):
                yd, yt = yn.date.iloc[0], yn.timing.iloc[0]
                if yd != r.date:
                    src += f"；yfinance 记 {yd.date()} {yt}（不同，取新闻稿）"
                    log.append({"ticker": t, "kind": "日期分歧", "date": r.date.date(),
                                "detail": f"新闻稿 {r.date.date()} {r.timing} vs yfinance {yd.date()} {yt}，取新闻稿（{r.acc}）"})
                elif yt != r.timing:
                    src += f"；yfinance 同日、时段记 {yt}"
                    log.append({"ticker": t, "kind": "时段分歧", "date": r.date.date(),
                                "detail": f"新闻稿 + 电话会定为 {r.timing}，yfinance 记 {yt}，取新闻稿（{r.acc}）"})
                else:
                    src += "；yfinance 同日同时段"
            else:
                src += "；yfinance 在 ±3 天内无日期"
                log.append({"ticker": t, "kind": "仅SEC", "date": r.date.date(), "detail": f"新闻稿 {r.acc}，yfinance ±3 天内无日期"})
            rows.append({"ticker": t, "date": r.date, "timing": r.timing, "source": src})
        have = pd.DatetimeIndex([r["date"] for r in rows])
        for _, r in ypast[ypast.date >= START].iterrows():   # yfinance 有、新闻稿存档缺的季度：保留 yfinance 并记录
            if len(have) == 0 or np.min(np.abs((have - r.date).days)) > CLUSTER_DAYS:
                rows.append({"ticker": t, "date": r.date, "timing": r.timing,
                             "source": f"yfinance get_earnings_dates（{r.timing} 按 yfinance 时刻）；6-K 新闻稿存档缺该季"})
                log.append({"ticker": t, "kind": "yfinance补缺", "date": r.date.date(), "detail": "40 天内无存档的 6-K 业绩新闻稿"})
        return pd.DataFrame(rows)
    k = sec_202(t)
    k = k[(k.filed >= START) & (k.filed <= TODAY)].reset_index(drop=True)
    # 40 天聚类：每簇只留一份
    k["cluster"] = (k.filed.diff().dt.days.fillna(999) > CLUSTER_DAYS).cumsum()
    for _, g in k.groupby("cluster"):
        g = g.copy()
        g["ymatch"] = [next((d for d in ypast.date if -MATCH_DAYS <= (f - d).days <= MATCH_DAYS), pd.NaT) for f in g.filed]
        keep = g[g.ymatch.notna()].tail(1) if g.ymatch.notna().any() else g.tail(1)
        for _, r in g.iterrows():
            if r.acc not in set(keep.acc):
                log.append({"ticker": t, "kind": "额外2.02（未作财报日）", "date": r.filed.date(),
                            "detail": f"8-K 2.02 {r.acc}，40 天内另有 2.02（保留 {keep.filed.iloc[0].date()}）"})
        r = keep.iloc[0]
        acc_s = r.accepted_et.strftime("%Y-%m-%d %H:%M ET")
        date, timing = r.filed, r.timing
        src = f"SEC 8-K 2.02 {r.acc}（accepted {acc_s}）"
        if pd.notna(r.ymatch):
            ym = r.ymatch
            if r.timing == "BMO" and ym == prev_session(r.filed):
                date, timing = ym, "AMC"
                src += f"；yfinance {ym.date()} 为前一交易日 → 取前一晚公布（AMC）"
            elif ym != r.filed:
                src += f"；yfinance 记 {ym.date()}（不同，取 SEC）"
                log.append({"ticker": t, "kind": "日期分歧", "date": r.filed.date(), "detail": f"SEC {r.filed.date()} vs yfinance {ym.date()}，取 SEC"})
            else:
                src += "；yfinance 同日"
        else:
            near = [d for d in ypast.date if 0 < abs((d - r.filed).days) <= 50]
            if near:   # yfinance 在 50 天内另有公布日：这份 2.02 多为业绩预告（如 1 月的初步业绩），不作财报日
                log.append({"ticker": t, "kind": "额外2.02（未作财报日）", "date": r.filed.date(),
                            "detail": f"8-K 2.02 {r.acc}，yfinance 无对应日期、50 天内有 {near[0].date()}，按预告处理"})
                continue
            src += "；yfinance 无对应日期"
            log.append({"ticker": t, "kind": "仅SEC", "date": r.filed.date(), "detail": "yfinance 在 ±3 天内无日期"})
        rows.append({"ticker": t, "date": date, "timing": timing, "source": src})
    # yfinance 有而 SEC 缺的季度（40 天内无 SEC 行）→ 补入
    have = pd.DatetimeIndex([r["date"] for r in rows])
    for _, r in ypast[ypast.date >= START].iterrows():
        if len(have) == 0 or np.min(np.abs((have - r.date).days)) > CLUSTER_DAYS:
            rows.append({"ticker": t, "date": r.date, "timing": r.timing, "source": "yfinance get_earnings_dates（SEC 8-K 2.02 缺该季）"})
            log.append({"ticker": t, "kind": "yfinance补缺", "date": r.date.date(), "detail": "SEC 8-K 2.02 在 40 天内无对应申报"})
    return pd.DataFrame(rows)


def reaction_covered(frozen_d: pd.Timestamp, filed: pd.Timestamp, timing: str) -> bool:
    """冻结日期的两日窗 {d, d+1} 是否覆盖 SEC 申报所对应的反应交易日（AMC → 下一交易日，否则当日）。"""
    d = to_session(frozen_d)
    d1 = next_after(d)
    r = next_after(filed) if timing == "AMC" else to_session(filed)
    return r in (d, d1)


def gap_fill(t: str, cur: pd.DataFrame, log: list, lo: pd.Timestamp) -> pd.DataFrame:
    """冻结名字的补缺与核对（规则 3）。"""
    have = pd.DatetimeIndex(cur.date)
    add = []
    if t in FOREIGN:
        cand = yf_earnings(t)
        cand = cand[(cand.date >= lo) & (cand.date <= TODAY)]
        cand = pd.DataFrame({"d": cand.date, "timing": cand.timing, "src": "yfinance get_earnings_dates（冻结文件缺该季，cc14 补）"})
    else:
        k = sec_202(t)
        k = k[(k.filed >= lo) & (k.filed <= TODAY)]
        cand = pd.DataFrame({"d": k.filed, "timing": k.timing,
                             "src": [f"SEC 8-K 2.02 {a}（accepted {x.strftime('%Y-%m-%d %H:%M ET')}；冻结文件缺该季，cc14 补）"
                                     for a, x in zip(k.acc, k.accepted_et)]})
    exact = set(cand.d) & set(have)       # 与冻结行同日的来源记录：该冻结行已被印证
    for _, r in cand.iterrows():
        dist = np.abs((have - r.d).days) if len(have) else np.array([999])
        m = int(dist.min())
        if m == 0:
            continue
        nearest = have[int(np.argmin(dist))]
        if m <= 5 and nearest not in exact:
            cov = reaction_covered(nearest, r.d, r.timing) if t not in FOREIGN else None
            log.append({"ticker": t, "kind": "日期分歧（保留冻结值）", "date": r.d.date(),
                        "detail": f"{r.src.split('（')[0]} {r.d.date()} {r.timing} vs 冻结 {nearest.date()}" +
                                  ("" if cov is None else f"；冻结日两日窗{'覆盖' if cov else '未覆盖'}该申报的反应日")})
        elif m <= CLUSTER_DAYS:
            log.append({"ticker": t, "kind": "额外公告（未作财报日）", "date": r.d.date(), "detail": f"{r.src.split('（')[0]}，距最近财报行 {m} 天"})
        else:
            add.append({"ticker": t, "date": r.d, "timing": r.timing, "source": r.src})
            have = have.append(pd.DatetimeIndex([r.d]))
            log.append({"ticker": t, "kind": "补缺", "date": r.d.date(), "detail": r.src})
    return pd.DataFrame(add)


def sec_6k_results(t: str, have: pd.DatetimeIndex, log: list) -> pd.DataFrame:
    """已存档 6-K 中的业绩公告（正文写明 "results for the ... quarter"），若现有行 40 天内没有就补入。"""
    d = sec_filings(t)
    add = []
    for f in sorted((RAW / "sec" / "filings").glob(f"{t}_*_6k.htm")):
        txt = flat(read_text(f))
        m = re.search(r"announcing the Company.s results for the (\w+) quarter ended (\w+ \d+, \d{4})", txt)
        if not m:
            continue
        acc = f.name.split("_")[2]
        r = d[d.accessionNumber.str.replace("-", "") == acc].iloc[0]
        day = pd.Timestamp(r.accepted_et.strftime("%Y-%m-%d"))
        hm = r.accepted_et.hour * 60 + r.accepted_et.minute
        timing = "BMO" if hm < 570 else ("AMC" if hm >= 960 else "UNK")
        if len(have) and np.min(np.abs((have - day).days)) <= CLUSTER_DAYS:
            continue
        add.append({"ticker": t, "date": day, "timing": timing,
                    "source": f"SEC 6-K {r.accessionNumber}（accepted {r.accepted_et.strftime('%Y-%m-%d %H:%M ET')}；{rel(f)}：{m.group(0)}；冻结文件与 yfinance 均缺，cc14 补）"})
        log.append({"ticker": t, "kind": "补缺", "date": day.date(), "detail": f"SEC 6-K 业绩公告（{m.group(1)} quarter ended {m.group(2)}）"})
    return pd.DataFrame(add)


def ir_confirmations() -> dict[str, dict]:
    """存档的公司公告（下一次财报）。只认已存档文件里的明确日期。"""
    out = {}
    p = RAW / "web" / "ir_MU_events_upcoming.json"
    if p.exists():
        for e in json.loads(read_text(p)).get("GetEventListResult", []):
            if "Fourth Quarter 2026 Financial Call" in e.get("Title", ""):
                ts = pd.to_datetime(e["StartDate"], format="%m/%d/%Y %H:%M:%S")
                out["MU"] = {"date": ts.normalize(), "timing": "AMC" if ts.hour >= 16 else "UNK",
                             "source": f"investors.micron.com 事件 JSON（{rel(p)}）：\"{e['Title']}\" {e['StartDate']} {e.get('TimeZone','')}"}
    p = RAW / "web" / "ir_TSM_financial_calendar.html"
    if p.exists():
        t = flat(read_text(p))
        m = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}):00\s+[\d\-: ]+?\s+TSMC (3Q[’']26) Results - Earnings Conference", t)
        if m:
            out["TSM"] = {"date": pd.Timestamp(m.group(1)), "timing": "BMO",
                          "source": f"investor.tsmc.com 财务日历（{rel(p)}）：TSMC {m.group(3)} Results 法说会 {m.group(1)} {m.group(2)} 台北时间（美东同日凌晨，美股开盘前）"}
    return out


def ir_not_announced() -> dict[str, str]:
    """存档的 IR 页里尚无下一季公告的名字（作为 estimated 的证据）。"""
    notes = {}
    for t, f in [("WDC", "ir_WDC_events.xml"), ("TEM", "ir_TEM_events.xml"), ("FORM", "ir_FORM_events.xml")]:
        p = RAW / "web" / f
        if p.exists():
            titles = re.findall(r"<title>([^<]+)</title>", read_text(p))
            notes[t] = f"{rel(p)} 最新事件：{titles[1] if len(titles) > 1 else '无'}（尚无下一季）"
    for t, f in [("BE", "ir_BE_events_upcoming.json"), ("LITE", "ir_LITE_events_upcoming.json"),
                 ("HBM", "ir_HBM_events_upcoming.json"), ("NVDA", "ir_NVDA_events_upcoming.json")]:
        p = RAW / "web" / f
        if p.exists() and json.loads(read_text(p)).get("GetEventListResult") == []:
            notes[t] = f"{rel(p)} 即将举行的事件为空"
    p = RAW / "web" / "ir_NBIS_newsroom.html"
    if p.exists():
        t = read_text(p)
        if "announces date of third quarter 2026" not in t.lower():
            notes["NBIS"] = f"{rel(p)} 最新日期公告为 Q2 2026，尚无 Q3 日期公告"
    return notes


def _analog(hist: pd.DatetimeIndex, last: pd.Timestamp):
    """去年同季：与 last − 364 天最近（±30 天）的一次公布，以及它的下一次公布。"""
    ref = last - pd.Timedelta(days=364)
    c = [d for d in hist if abs((d - ref).days) <= 30]
    if not c:
        return None, None
    a = min(c, key=lambda d: abs((d - ref).days))
    after = [d for d in hist if d > a]
    return a, (min(after) if after else None)


def estimate_methods(hist: pd.DatetimeIndex) -> dict:
    """两种估计（都只用 hist 本身）：
    A = 去年同季的下一次公布 + 364 天（保持星期）；
    B = 最近一次 + 去年同季两次公布之间的间隔（跟随今年的整体提前或推后）。
    不足一年历史时两者都退化为 最近一次 + 91 天。"""
    hist = pd.DatetimeIndex(sorted(hist))
    last = hist.max()
    a, a_next = _analog(hist, last)
    if a is None or a_next is None:
        e = last + pd.Timedelta(days=91)
        return {"A": e, "B": e, "how_A": f"最近一次 {last.date()} + 91 天（不足一年历史）", "how_B": f"最近一次 {last.date()} + 91 天（不足一年历史）"}
    gap = (a_next - a).days
    return {"A": a_next + pd.Timedelta(days=364), "B": last + pd.Timedelta(days=gap),
            "how_A": f"去年同季 {a_next.date()} + 364 天", "how_B": f"最近一次 {last.date()} + 去年同季间隔 {gap} 天（{a.date()}→{a_next.date()}）"}


def backtest_estimators(e_rep: pd.DataFrame) -> pd.DataFrame:
    """对 2020 年起每次已公布财报，只用此前的公布日做两种估计，统计误差（交易日口径前的日历天）。"""
    rows = []
    for t, g in e_rep.groupby("ticker"):
        d = pd.DatetimeIndex(sorted(g.date))
        for i in range(len(d)):
            if d[i] < pd.Timestamp("2020-01-01"):
                continue
            h = d[:i]
            if len(h) < 5:
                continue
            m = estimate_methods(h)
            if (m["A"] - h.max()).days < 45:      # 估计落在上一次之后不足 45 天，说明历史不规则，跳过
                continue
            rows.append({"ticker": t, "actual": d[i], "err_A": (to_session(m["A"]) - d[i]).days, "err_B": (to_session(m["B"]) - d[i]).days})
    return pd.DataFrame(rows)


def estimator_summary(bt: pd.DataFrame) -> pd.DataFrame:
    out = []
    for scope, g in [("十四只", bt[bt.ticker.isin(common.TICKERS14)]), ("全池 29 只", bt)]:
        for k in ["A", "B"]:
            x = g[f"err_{k}"].abs()
            out.append({"范围": scope, "方法": k, "次数": len(x), "平均绝对误差(天)": round(float(x.mean()), 2),
                        "中位绝对误差(天)": float(x.median()), "误差=0 比例": round(float((x == 0).mean()), 3),
                        "|误差|≤3 比例": round(float((x <= 3).mean()), 3), "|误差|>7 比例": round(float((x > 7).mean()), 3)})
    return pd.DataFrame(out)


def estimate_next(hist: pd.DatetimeIndex, method: str) -> tuple[pd.Timestamp, str, dict]:
    m = estimate_methods(hist)
    est, how = m[method], m[f"how_{method}"]
    if est <= TODAY:
        est, how = hist.max() + pd.Timedelta(days=91), how + f"；估计值已过，改用最近一次 + 91 天"
    s = to_session(est)
    if s != est:
        how += f"；{est.date()} 非交易日，取其后首个交易日"
    return s, how, m


def build_earnings(log: list) -> tuple[pd.DataFrame, pd.DataFrame]:
    fz = frozen()
    conf = ir_confirmations()
    noann = ir_not_announced()
    pasts, futs = {}, {}
    for t in common.POOL:
        lo = max(START, common.first_valid(t) - pd.Timedelta(days=5))   # 复牌 / 上市前的公告（如 Yandex 时期）不收
        f = fz[(fz.ticker == t) & (fz.date >= lo)]
        if len(f):
            past = f[f.date <= TODAY][["ticker", "date", "timing", "source"]].copy()
            past = pd.concat([past, gap_fill(t, past, log, lo)], ignore_index=True)
            if t in FOREIGN:
                past = pd.concat([past, sec_6k_results(t, pd.DatetimeIndex(past.date), log)], ignore_index=True)
            fut = f[f.date > TODAY]
        else:
            past = build_new_name(t, log)
            past = past[past.date >= lo]
            fut = pd.DataFrame(columns=f.columns)
        past["confirmed"], past["status"] = True, "reported"
        pasts[t], futs[t] = past, fut
    bt = backtest_estimators(pd.concat(pasts.values()))
    summ = estimator_summary(bt)
    s14 = summ[summ["范围"] == "全池 29 只"].set_index("方法")["平均绝对误差(天)"]
    method = "A" if s14["A"] <= s14["B"] else "B"
    parts, nxt = [], []
    for t in common.POOL:
        past, fut = pasts[t], futs[t]
        parts.append(past)
        # ---- 下一次
        y = yf_earnings(t)
        yfut = y[y.date > TODAY].date
        yf_next = yfut.min() if len(yfut) else pd.NaT
        hist = pd.DatetimeIndex(past.date)
        est, how, meth = estimate_next(hist, method)
        fz_row = fut.iloc[0] if len(fut) else None
        if t in conf:
            c = conf[t]
            src = c["source"]
            if fz_row is not None:
                src = f"{fz_row.source}；cc14 核对：{src}"
            row = {"date": c["date"], "timing": c["timing"], "source": src, "confirmed": True, "status": "scheduled"}
        elif t in common.TICKERS14 or fz_row is None:
            src = f"cc14 估计：{how}"
            if t in noann:
                src += f"；公司 IR 未见公告（{noann[t]}）"
            other = "B" if method == "A" else "A"
            gap_ab = (to_session(meth[other]) - est).days
            if abs(gap_ab) > 3:
                src += f"；另一估计法 {other} 为 {to_session(meth[other]).date()}（差 {gap_ab:+d} 天，估计不稳）"
            if pd.notna(yf_next):
                src += f"；yfinance 对照 {yf_next.date()}"
            timing = pd.Series(past.sort_values("date").timing.tail(4)).mode().iloc[0]
            row = {"date": est, "timing": timing, "source": src, "confirmed": False, "status": "estimated"}
        else:   # 同业池：沿用冻结行，确认状态重判
            src = str(fz_row.source)
            if bool(fz_row.confirmed):
                src += "；cc14：无存档公司公告，降为 estimated" + (f"（{noann[t]}）" if t in noann else "")
            row = {"date": fz_row.date, "timing": fz_row.timing, "source": src, "confirmed": False, "status": "estimated"}
        row["ticker"] = t
        parts.append(pd.DataFrame([row]))
        nxt.append({"ticker": t, "next_date": row["date"].date(), "timing": row["timing"], "status": row["status"],
                    "confirmed": row["confirmed"], "est_A": to_session(meth["A"]).date(), "est_B": to_session(meth["B"]).date(),
                    "yf_next": yf_next.date() if pd.notna(yf_next) else None,
                    "frozen_next": fz_row.date.date() if fz_row is not None else None})
    e = pd.concat(parts, ignore_index=True)[["ticker", "date", "timing", "source", "confirmed", "status"]]
    e["date"] = pd.to_datetime(e["date"])
    e = e.sort_values(["ticker", "date"]).drop_duplicates(["ticker", "date"]).reset_index(drop=True)
    return e, pd.DataFrame(nxt), summ, method


def coverage(e: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rep = e[e.status == "reported"]
    rows, gaps = [], []
    for t in common.POOL:
        d = rep[rep.ticker == t].date.sort_values()
        fv = max(common.first_valid(t), START)
        yrs = {y: int((d.dt.year == y).sum()) for y in range(2018, 2027)}
        full = [y for y in range(2018, 2026) if pd.Timestamp(f"{y}-01-01") >= fv]
        bad = [f"{y}:{yrs[y]}" for y in full if yrs[y] != 4]
        g = d.diff().dt.days
        big = [(d.iloc[i - 1].date(), d.iloc[i].date(), int(g.iloc[i])) for i in range(1, len(d)) if g.iloc[i] > 120]
        for a, b, n in big:
            gaps.append({"ticker": t, "from": a, "to": b, "days": n})
        rows.append({"ticker": t, "n_reported_2018+": len(d), "first": d.min().date() if len(d) else None,
                     "last": d.max().date() if len(d) else None, "first_valid": common.first_valid(t).date(),
                     "years_not_4": "；".join(bad) if bad else "", "gaps_gt120d": len(big)})
    return pd.DataFrame(rows), pd.DataFrame(gaps, columns=["ticker", "from", "to", "days"])


# ================================================================== 股息
def yf_divs(t: str) -> pd.DataFrame:
    p = RAW / "yf" / f"{t}_actions.csv"
    if not p.exists():
        return pd.DataFrame(columns=["ex_date", "amount"])
    sha(p)
    a = pd.read_csv(p)
    a["ex_date"] = pd.to_datetime(pd.to_datetime(a["Date"], utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d"))
    a = a[(a["Dividends"] > 0) & (a.ex_date >= START)]
    return pd.DataFrame({"ex_date": a.ex_date, "amount": a["Dividends"].astype(float)})


def sec_declarations() -> list[dict]:
    """存档 SEC 文件里的股息宣告原文：财报新闻稿 / 10-Q（MU WDC HBM ENTG）与 8-K 第 8.01 项（MRVL、ENTG 单独宣告）。
    返回 ticker, amount_decl, pay, record, ccy, quote, file, filed（文件申报日 = 宣告最晚日期）。"""
    out = []
    pats = [
        (r"declared a quarterly dividend of \$([\d.]+) per share, payable in cash on (\w+ \d+, \d{4}), to shareholders of record as of the close of business on (\w+ \d+, \d{4})", "pay_first", "USD"),
        (r"declared a cash dividend of \$([\d.]+) per share of the company.s common stock, which will be paid on (\w+ \d+, \d{4}) to stockholders of record as of the close of business on (\w+ \d+, \d{4})", "pay_first", "USD"),
        (r"declared a quarterly cash dividend of \$ ?([\d.]+) per share to be paid on (\w+ \d+, \d{4}),? to shareholders of record on the close of business on (\w+ \d+, \d{4})", "pay_first", "USD"),
        (r"(?:quarterly|semi-annual) dividend of C\$([\d.]+) per share was declared on \w+ \d+, \d{4}\. The dividend will be paid out on (\w+ \d+, \d{4}) to shareholders of record as of close of business on (\w+ \d+, \d{4})", "pay_first", "CAD"),
        # MRVL 8-K 8.01："declared the payment of its quarterly dividend of $0.06 per share to be paid on October 29, 2026 to
        # stockholders of common stock, including preferred stock on an as converted to common stock basis, of record as of October 9, 2026"
        (r"declared the payment of its quarterly dividend of \$([\d.]+) per share to be paid on (\w+ \d+, \d{4}) to (?:all )?stockholders[^.]{0,120}?of record as of (\w+ \d+, \d{4})", "pay_first", "USD"),
    ]
    for f in sorted((RAW / "sec" / "filings").glob("*.htm*")):
        t = f.name.split("_")[0]
        if t not in PAYERS:
            continue
        txt = flat(read_text(f))
        for pat, _, ccy in pats:
            for m in re.finditer(pat, txt):
                fd = re.search(r"_(\d{4}-\d{2}-\d{2})_", f.name)
                out.append({"ticker": t, "amount_decl": float(m.group(1)), "pay": pd.Timestamp(m.group(2)),
                            "record": pd.Timestamp(m.group(3)), "ccy": ccy, "quote": m.group(0)[:300], "file": rel(f),
                            "filed": pd.Timestamp(fd.group(1)) if fd else pd.NaT})
    d = pd.DataFrame(out) if out else pd.DataFrame()
    if len(d):
        d = d[d.filed.isna() | (d.filed <= TODAY)]      # 只认构建日及以前已公开的宣告
        d = d.sort_values(["ticker", "record", "filed", "file"]).drop_duplicates(["ticker", "record", "pay"])
    # 更正公告：同一名字两条宣告的登记日与支付日互换（HBM 07-29 新闻稿写反，07-31 发 6-K 更正），保留较晚文件那条
    if len(d):
        d = d.sort_values("file").reset_index(drop=True)
        drop = []
        for i, x in d.iterrows():
            for j, y in d.iterrows():
                if j > i and x.ticker == y.ticker and x.record == y.pay and x.pay == y.record:
                    drop.append(i)
                    d.at[j, "quote"] = y.quote + f" ‖ 更正了 {x.file} 中互换的登记日与支付日"
        d = d.drop(index=drop)
    return d.to_dict("records")


def build_dividends(log: list) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    rows = []
    for t in common.POOL:
        for _, r in yf_divs(t).iterrows():
            rows.append({"ticker": t, "ex_date": r.ex_date, "pay_date": pd.NaT, "amount": r.amount, "currency": "USD",
                         "status": "paid" if r.ex_date <= TODAY else "declared",
                         "source": f"yfinance history(actions)（{rel(RAW / 'yf' / (t + '_actions.csv'))}）；拆股调整后金额"})
    d = pd.DataFrame(rows)
    decl = sec_declarations()
    # 用 SEC 原文补 pay_date、核对金额；美国自 2024-05-28 起 T+1 结算，除息日 = 登记日
    for x in decl:
        m = (d.ticker == x["ticker"]) & ((d.ex_date - x["record"]).dt.days.abs() <= 3)
        if m.any():
            i = d.index[m][0]
            d.at[i, "pay_date"] = x["pay"]
            ok = x["ccy"] == "USD" and abs(d.at[i, "amount"] - x["amount_decl"]) < 1e-6
            d.at[i, "source"] += f"；SEC 原文核对（{x['file']}）：登记日 {x['record'].date()}、支付日 {x['pay'].date()}、" + (
                f"{x['ccy']} {x['amount_decl']}" + ("，金额一致" if ok else ("（公告为加元，yfinance 为美元换算）" if x["ccy"] == "CAD" else "，金额不一致")))
            if x["ccy"] == "USD" and not ok:
                log.append({"ticker": x["ticker"], "kind": "股息金额不一致", "date": x["record"].date(), "detail": f"yfinance {d.at[i,'amount']} vs SEC {x['amount_decl']}"})
        elif x["record"] >= START:
            # yfinance 缺这一次：按 SEC 原文补（HBM 2025-09-02 那次即如此）；或者是已宣告、尚未除息的下一次（MRVL 2026-10-09）。
            # 加元按同名最近一次 yfinance 美元金额近似；除息日 = 登记日（T+1），登记日非交易日取其前一交易日
            hbm_usd = d[(d.ticker == x["ticker"])].amount
            amt = x["amount_decl"] if x["ccy"] == "USD" else float(hbm_usd.iloc[-1]) if len(hbm_usd) else np.nan
            ex = x["record"] if x["record"] in set(SESS) else prev_session(x["record"])
            future = ex > TODAY
            d = pd.concat([d, pd.DataFrame([{
                "ticker": x["ticker"], "ex_date": ex, "pay_date": x["pay"], "amount": amt, "currency": "USD",
                "status": "declared" if future else "paid",
                "source": f"SEC 原文（{x['file']}，申报 {x['filed'].date() if pd.notna(x['filed']) else '?'}）：\"{x['quote'][:220]}\"；"
                          f"{x['ccy']} {x['amount_decl']}，登记日 {x['record'].date()}、支付日 {x['pay'].date()}；除息日 = 登记日（T+1）"
                          + ("；已宣告、尚未除息" if future else "；yfinance 缺此次")
                          + ("；美元金额取该名 yfinance 同额加元股息的换算值" if x["ccy"] == "CAD" else "")}])], ignore_index=True)
            log.append({"ticker": x["ticker"], "kind": "股息已宣告（未除息）" if future else "股息补缺", "date": ex.date(),
                        "detail": f"{'公司已宣告' if future else 'yfinance 缺'}，按 SEC 原文{'记 declared' if future else '补'}（{x['file']}）"})
    # ---- 下一次除息（十四只派息者；全部为 estimated，除非已有宣告且除息日在未来）
    policy_extra, nxt_rows = {}, []
    ern = pd.read_csv(OUT / "earnings_dates.csv", parse_dates=["date"])
    for t in PAYERS:
        h = d[d.ticker == t].sort_values("ex_date")
        fut = h[h.ex_date > TODAY]
        if len(fut):
            continue
        last4 = h.tail(4)
        last = last4.ex_date.iloc[-1]
        # 除息日相对"宣告所在财报日"的滞后（MU、WDC、HBM 随财报宣告）；ENTG、MRVL 按日历间隔
        e_rep = ern[(ern.ticker == t) & (ern.status == "reported")].date
        e_nxt = ern[(ern.ticker == t) & (ern.status != "reported")].date
        lags = []
        for x in last4.ex_date:
            prior = e_rep[e_rep < x]
            if len(prior):
                lags.append((x - prior.max()).days)
        if t in ("MU", "WDC", "HBM") and len(e_nxt) and lags:
            lag = int(np.median(lags))
            est = e_nxt.iloc[0] + pd.Timedelta(days=lag)
            how = f"下一次财报 {e_nxt.iloc[0].date()} + 近 4 次'财报→除息'滞后中位数 {lag} 天（{lags}）"
        else:
            est = last + pd.Timedelta(days=364) - pd.Timedelta(days=273)   # = last + 91 天
            ya = h[(h.ex_date - (last - pd.Timedelta(days=273))).dt.days.abs() <= 20]
            if len(ya):
                est = ya.ex_date.iloc[-1] + pd.Timedelta(days=364)
                how = f"去年同季除息 {ya.ex_date.iloc[-1].date()} + 364 天"
            else:
                how = f"最近一次除息 {last.date()} + 91 天"
        est = to_session(est)
        amt = float(last4.amount.iloc[-1])
        nxt_rows.append({"ticker": t, "ex_date": est, "pay_date": pd.NaT, "amount": amt, "currency": "USD", "status": "estimated",
                         "source": f"cc14 估计：{how}；金额 = 最近一次 {amt}（{'加元 C$0.01 的美元换算' if t == 'HBM' else '美元'}）；未见公司宣告"})
        policy_extra[t] = {"next_ex_est": est.date(), "next_how": how}
    d = pd.concat([d, pd.DataFrame(nxt_rows)], ignore_index=True)
    d = d.sort_values(["ticker", "ex_date"]).reset_index(drop=True)
    for c in ["ex_date", "pay_date"]:
        d[c] = pd.to_datetime(d[c]).dt.strftime("%Y-%m-%d")
    return d, pd.DataFrame(decl), pd.DataFrame([{"ticker": k, **v} for k, v in policy_extra.items()])


def build_policy(div: pd.DataFrame, nxt: pd.DataFrame) -> pd.DataFrame:
    ev = (CCO_SEC / "dividends_evidence.txt")
    ev_txt = read_text(ev)
    no_div = {
        "BE": ("BE_10-K", r"We have never declared or paid any cash dividends on our capital stock[^.]*\."),
        "TEM": ("TEM_10-K", r"we do not intend to pay any cash dividends in the foreseeable future\."),
        "AXTI": ("AXTI_10-K", r"We have never declared or paid any cash dividends on our shares of common stock\."),
        "FORM": ("FORM_10-K", r"No cash dividends have been declared on shares of our common stock, and the Company currently does not intend to pay dividends in the future\."),
        "MXL": ("MXL_10-K", r"We have never declared or paid any cash dividends on our common stock and do not intend to pay any cash dividends in the foreseeable future\."),
    }
    rows = []
    for t, (pre, pat) in no_div.items():
        f = next((RAW / "sec" / "filings").glob(pre + "_*"))
        m = re.search(pat, flat(read_text(f)), re.I)
        rows.append({"ticker": t, "pays_dividend": False, "frequency": "none", "last_amount": np.nan, "currency": "",
                     "last_ex_date": "", "next_ex_date": "", "next_status": "",
                     "source": f"不派息：{f.name.split('_')[1]} 原文（{rel(f)}）：\"{m.group(0) if m else '未匹配到原文，需人工核对'}\""})
    quotes = {
        "INTC": r"Suspending dividend starting in the fourth quarter of 2024\.",
        "LITE": r"We do not expect to pay cash dividends on our common stock in the foreseeable future\.",
        "NBIS": r"We do not have any present plan to pay cash dividends on our shares in the near term\.",
        "CBRS": r"We have never declared or paid any cash dividends on our capital stock\.",
    }
    for t, pat in quotes.items():
        m = re.search(pat, ev_txt)
        extra = ""
        if t == "INTC":
            last = div[(div.ticker == "INTC")].ex_date.max()
            extra = f"；yfinance 最后一次除息 {last}"
        rows.append({"ticker": t, "pays_dividend": False, "frequency": "suspended" if t == "INTC" else "none",
                     "last_amount": 0.125 if t == "INTC" else np.nan, "currency": "USD" if t == "INTC" else "",
                     "last_ex_date": div[(div.ticker == t)].ex_date.max() if t == "INTC" else "", "next_ex_date": "", "next_status": "",
                     "source": f"{'暂停派息（2024Q4 起）' if t == 'INTC' else '不派息'}：{rel(ev)} 摘录 SEC 原文：\"{m.group(0) if m else '未匹配'}\"{extra}"})
    freq = {"MU": "quarterly", "WDC": "quarterly", "ENTG": "quarterly", "MRVL": "quarterly", "HBM": "quarterly（2026 年起；此前半年）"}
    for t in PAYERS:
        h = div[(div.ticker == t) & (div.status == "paid")]
        last = h.iloc[-1]
        cur = "CAD" if t == "HBM" else "USD"
        amt = 0.01 if t == "HBM" else float(last.amount)
        src = {
            "MU": "财报新闻稿（8-K EX-99.1）每季宣告",
            "WDC": "财报新闻稿（8-K EX-99.1）每季宣告；2025 年恢复派息",
            "ENTG": "8-K 第 8.01 项单独宣告（2026-07-15：0.10 美元/股，登记日 07-29，支付 08-19；10-Q 2026Q2 期后事项同）",
            "MRVL": "8-K 第 8.01 项单独宣告（不随财报新闻稿）；每季 0.06 美元/股（10-Q 2026-08-28 权益变动表）",
            "HBM": "6-K 2026-07-29 新闻稿与 07-31 更正：季度 C$0.01/股（2026 年 2 月起由半年改季度）；dividends.csv 金额为 yfinance 美元换算值",
        }[t]
        # 下一次：dividends.csv 里第一个未来除息行（declared = 公司已宣告；estimated = cc14 估计）
        fut = div[(div.ticker == t) & (pd.to_datetime(div.ex_date) > TODAY)].sort_values("ex_date")
        nx = fut.iloc[0] if len(fut) else None
        if nx is not None and nx.status == "declared":
            src += f"；下一次已宣告：除息 {nx.ex_date}、支付 {nx.pay_date}（{nx.source.split('：')[0]}）"
        rows.append({"ticker": t, "pays_dividend": True, "frequency": freq[t], "last_amount": amt, "currency": cur,
                     "last_ex_date": last.ex_date, "next_ex_date": nx.ex_date if nx is not None else "",
                     "next_status": nx.status if nx is not None else "", "source": src})
    p = pd.DataFrame(rows).set_index("ticker").loc[common.TICKERS14].reset_index()
    return p


# ================================================================== 事件日历
def third_friday(y: int, m: int) -> pd.Timestamp:
    d = pd.Timestamp(y, m, 15)
    return d + pd.Timedelta(days=(4 - d.weekday()) % 7)


def build_calendar(earn: pd.DataFrame, div: pd.DataFrame) -> pd.DataFrame:
    ev = []

    def add(date, ticker, typ, confirmed, source, note=""):
        date = pd.Timestamp(date)
        if CAL_START <= date <= CAL_END:
            ev.append({"date": date.date(), "ticker": ticker, "type": typ, "confirmed": bool(confirmed), "source": source, "note": note})

    # 财报（十四只的下一次）
    for _, r in earn[(earn.ticker.isin(common.TICKERS14)) & (earn.status != "reported")].iterrows():
        w = common.event_windows(r.ticker)
        w = w[w.announce == r.date]
        note = f"时段 {r.timing}；§5 两日窗 d={w.d.iloc[0].date()}、d+1={w.d1.iloc[0].date()}" if len(w) else f"时段 {r.timing}"
        add(r.date, r.ticker, "earnings", r.confirmed, r.source, f"{r.status}；{note}")
    # 除息（十四只）
    for _, r in div[(div.ticker.isin(common.TICKERS14))].iterrows():
        add(r.ex_date, r.ticker, "ex_dividend", r.status in ("paid", "declared"), r.source,
            f"{r.status}；{r.amount} {r.currency}/股")
    # CBRS 解禁（FACTS.md §3.2 与 424B4 摘录）
    facts = read_text(FACTS)
    sha(CCO_SEC / "CBRS_424B4_lockup.txt")
    for m in re.finditer(r"^\| (2026-\d{2}-\d{2}) \| CBRS \| ([^|]*解禁[^|]*) \| ([^|]*) \| ([^|]*) \|", facts, re.M):
        dd, what, status, src = m.groups()
        add(dd, "CBRS", "lockup_release", "推算" not in status,
            f"research/cc_overvalued/FACTS.md §3.2；{src.strip()}；data/cc_overvalued/raw/sec/CBRS_424B4_lockup.txt",
            f"{what.strip()}（{status.strip()}）；合规未确认本基金股份是否受锁定（§9.0 G2）")
    # FOMC
    p = RAW / "web" / "federalreserve_fomccalendars.htm"
    t = read_text(p)
    mon = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                       "September", "October", "November", "December"], 1)}
    for y in (2026, 2027):
        i = t.find(f"{y} FOMC Meetings")
        seg = t[i:i + 12000]
        for mm in re.finditer(r"fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<", seg, re.S):
            month, days = mm.group(1).strip().split("/")[-1], mm.group(2).strip()
            sep = days.endswith("*")
            d2 = int(re.findall(r"\d+", days)[-1])
            if month not in mon:
                continue
            dd = pd.Timestamp(y, mon[month], d2)
            add(dd, "ALL", "fomc", True, f"federalreserve.gov FOMC 日程（{rel(p)}）",
                f"会议 {month} {days.rstrip('*')}，第二天 14:00 ET 声明" + ("；含经济预测摘要（SEP）" if sep else ""))
    # NYSE 休市与半日
    p = RAW / "web" / "nyse_hours-calendars.html"
    nyse = flat(read_text(p))
    cal = pd.read_csv(OUT / "trading_calendar.csv", parse_dates=["date"])
    sha(OUT / "trading_calendar.csv")
    for _, r in cal[(cal.date >= CAL_START) & (cal.date <= CAL_END)].iterrows():
        if r.is_session == 0 and "周末" not in str(r.note):
            name = str(r.note).split("：")[-1]
            on_page = r.date.strftime("%B ").replace(" 0", " ") + str(r.date.day) in nyse
            add(r.date, "ALL", "market_holiday", on_page, f"nyse.com hours-calendars（{rel(p)}）；data/cc14/trading_calendar.csv", name)
        if r.is_session == 1 and r.early_close == 1:
            on_page = f"{r.date.strftime('%B')} {r.date.day}, {r.date.year}" in nyse
            add(r.date, "ALL", "early_close", on_page, f"nyse.com hours-calendars（{rel(p)}）；data/cc14/trading_calendar.csv",
                "股票 13:00 ET 收盘，合格期权 13:15 ET")
    # 月度标准期权到期（第三个周五；遇休市提前到前一交易日）
    chain_exp = set()
    for t, cp in common.CHAIN_PATHS.items():
        if cp.exists():
            sha(cp)
            chain_exp |= set(pd.to_datetime(pd.read_parquet(cp, columns=["expiry"])["expiry"]).dt.normalize())
    for y, m in [(2026, 10), (2026, 11), (2026, 12), (2027, 1)]:
        f3 = third_friday(y, m)
        exp = f3 if f3 in SESS else prev_session(f3)
        inchain = exp in chain_exp
        add(exp, "ALL", "monthly_opex", inchain, "OCC/Cboe 规则：标准月度期权在第三个周五到期（遇休市提前）"
            + ("；09-25 期权链（common.CHAIN_PATHS）含此到期日" if inchain else "；链文件未见此到期日"),
            "规则推得并与链文件核对" if inchain else "规则推得")
    # S&P 500 季度再平衡（2026 年 12 月）
    f3 = third_friday(2026, 12)
    ann = f3 - pd.Timedelta(days=14)
    add(ann, "ALL", "sp500_rebalance_announce", False,
        "S&P DJI 惯例：季度再平衡的成分调整通常在生效前约两周的周五盘后公布（methodology PDF 对诚实 UA 返回 403，未存档）",
        "估计日期；以 S&P DJI 公告为准")
    add(f3, "ALL", "sp500_rebalance_effective", False,
        "S&P U.S. Indices Methodology：季度再平衡在 3、6、9、12 月第三个周五收盘后生效（未存档，见上）",
        f"{f3.date()} 收盘后生效，即 {next_after(f3).date()} 开盘前；当日收盘集合竞价量大")
    # Nasdaq-100 年度重构（2026 年 12 月）
    p = RAW / "web" / "nasdaq_Methodology_NDX_schedule_excerpt.txt"
    exc = read_text(p) if p.exists() else ""
    sha(RAW / "web" / "nasdaq_Methodology_NDX.pdf")
    eff = next_after(f3)
    i = SESS.searchsorted(eff, side="left")
    ann = SESS[i - 6]
    ok = "sixth trading day prior to the Reconstitution Effective Date" in exc and "first trading day following the third Friday in December" in exc
    add(ann, "ALL", "ndx_reconstitution_announce", False,
        f"Nasdaq-100 方法论（{rel(RAW / 'web' / 'nasdaq_Methodology_NDX.pdf')}）：生效日前第六个交易日盘后公布" + ("" if ok else "（摘录未匹配，需人工核对）"),
        "按规则推得；参考日 = 11 月最后一个交易日")
    add(f3, "ALL", "ndx_reconstitution_effective", False,
        f"Nasdaq-100 方法论：12 月第三个周五之后首个交易日开盘生效（{rel(p)}）",
        f"指数基金在 {f3.date()} 收盘调仓；{eff.date()} 开盘生效；同日也是 NDX 季度再平衡")
    # 夏令时结束（新加坡执行人时差）
    add("2026-11-01", "ALL", "dst_end", True, "美国联邦规则：11 月第一个周日夏令时结束", "新加坡时间 = 美东 + 13 小时（至 2027-03-14）")
    c = pd.DataFrame(ev).sort_values(["date", "ticker", "type"]).reset_index(drop=True)
    return c


def next_after(d: pd.Timestamp) -> pd.Timestamp:
    i = SESS.searchsorted(pd.Timestamp(d), side="right")
    return SESS[i]


# ================================================================== 指数成分
def build_membership() -> pd.DataFrame:
    w = RAW / "web"
    man = json.loads(read_text(RAW / "_manifest_web.json"))["files"]

    def ssga(name):
        p = w / name
        sha(p)
        raw = pd.read_excel(p, header=None)
        asof = str(raw.iloc[2, 1]).replace("As of ", "")
        hr = raw.index[raw.apply(lambda r: r.astype(str).str.fullmatch("Ticker").any(), axis=1)][0]
        dd = pd.read_excel(p, header=hr)
        return set(dd["Ticker"].dropna().astype(str)), asof

    def wiki(name):
        p = w / name
        t = read_text(p)
        i = t.find('id="constituents"')
        seg = t[i:] if i >= 0 else t
        seg = seg[:seg.find("</table>")]
        return set(re.findall(r"<td[^>]*>\s*(?:<a[^>]*>)?([A-Z][A-Z.]{0,5})(?:</a>)?\s*\n?</td>", seg))

    spx, spx_d = ssga("ssga_SPY_holdings.xlsx")
    mid, mid_d = ssga("ssga_MDY_holdings.xlsx")
    sml, sml_d = ssga("ssga_SPSM_holdings.xlsx")
    j = json.loads(read_text(w / "nasdaq_api_nasdaq100.json"))
    ndx = {r["symbol"] for r in j["data"]["data"]["rows"]}
    ndx_d = j["data"].get("date", "")
    wk = {"sp500": wiki("wikipedia_sp500.html"), "sp400": wiki("wikipedia_sp400.html"), "sp600": wiki("wikipedia_sp600.html")}
    rows = []
    for t in common.TICKERS14:
        for idx, members, asof, src, wkey in [
            ("S&P 500", spx, spx_d, "ssga_SPY_holdings.xlsx", "sp500"),
            ("Nasdaq-100", ndx, ndx_d, "nasdaq_api_nasdaq100.json", None),
            ("S&P MidCap 400", mid, mid_d, "ssga_MDY_holdings.xlsx", "sp400"),
            ("S&P SmallCap 600", sml, sml_d, "ssga_SPSM_holdings.xlsx", "sp600"),
        ]:
            mem = t in members
            wk_mem = (t in wk[wkey]) if wkey else None
            agree = "" if wk_mem is None else ("Wikipedia 一致" if wk_mem == mem else f"Wikipedia 不一致（Wikipedia {'有' if wk_mem else '无'}）")
            proxy = {"S&P 500": "SPY（跟踪 S&P 500 的 ETF）持仓", "S&P MidCap 400": "MDY 持仓", "S&P SmallCap 600": "SPSM 持仓",
                     "Nasdaq-100": "api.nasdaq.com Nasdaq-100 成分列表"}[idx]
            rows.append({"ticker": t, "index": idx, "member": mem, "as_of": pd.Timestamp(asof).strftime("%Y-%m-%d"),
                         "source": f"{proxy}（{man[src]['url']}，存档 data/cc14/raw/events/web/{src}）", "cross_check": agree,
                         "check_date": man[src]["retrieved_at_utc"][:10]})
    return pd.DataFrame(rows)


# ================================================================== 报告
def md_table(df: pd.DataFrame) -> str:
    if df is None or len(df) == 0:
        return "（无）\n"
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join("" if (isinstance(v, float) and np.isnan(v)) else str(v).replace("|", "/") for v in r.values) + " |")
    return "\n".join(lines) + "\n"


def next_div_sentence(div: pd.DataFrame) -> str:
    """由 dividends.csv 生成“下一次除息”的说明（不写死）。"""
    parts, dec, est = [], [], []
    for t in PAYERS:
        f = div[(div.ticker == t) & (pd.to_datetime(div.ex_date) > TODAY)].sort_values("ex_date")
        if not len(f):
            parts.append(f"{t} 无未来除息行")
            continue
        r = f.iloc[0]
        (dec if r.status == "declared" else est).append(t)
        parts.append(f"{t} {r.ex_date} {r.status}" + (f"（支付 {r.pay_date}）" if r.status == "declared" else ""))
    s = f"- 下一次除息（十四只中的派息者 {' '.join(PAYERS)}）：" + "；".join(parts) + "。"
    s += f"已宣告 {len(dec)} 只（{'、'.join(dec) if dec else '无'}），估计 {len(est)} 只（{'、'.join(est) if est else '无'}）。"
    if est:
        s += ("估计法：MU、WDC、HBM 随财报宣告，按“下一次财报日 + 近 4 次财报到除息的滞后中位数”；"
              "ENTG、MRVL 按去年同季除息日 + 364 天（仅对尚未宣告者使用）。")
    return s


def write_report(earn, nxt, cov, gaps, log, div, decl, pol, cal, mem, chk, est_summ, est_method):
    L = []
    L.append("# cc14 事件数据报告（财报日、股息、事件日历、指数成分）\n")
    L.append(f"由 `src/cc14/data/build_events.py` 生成（{datetime.now(timezone.utc).isoformat(timespec='seconds')} UTC）。"
             "本文所有数字来自该脚本的输出文件；原始存档在 `data/cc14/raw/events/`，清单见同目录 `_manifest_*.json` 与 `sec/_manifest.json`。"
             "规格：`research/cc14/MODEL_SPEC.md` v0.2 §5、§11.6、§12、§16 第 4.6 条。\n")
    L.append("## 1. 输出文件\n")
    L.append(md_table(pd.DataFrame([
        {"文件": "data/cc14/earnings_dates.csv", "行数": len(earn), "说明": "29 只（十四只 + 同业池），2018-01-01 起，含下一次"},
        {"文件": "data/cc14/dividends.csv", "行数": len(div), "说明": "29 只 2018 起的除息记录 + 十四只派息者的下一次（已宣告或估计）"},
        {"文件": "data/cc14/dividend_policy.csv", "行数": len(pol), "说明": "十四只"},
        {"文件": "data/cc14/event_calendar.csv", "行数": len(cal), "说明": f"{CAL_START.date()}..{CAL_END.date()}"},
        {"文件": "data/cc14/index_membership.csv", "行数": len(mem), "说明": "十四只 × 4 个指数"},
    ])))
    L.append("\n## 2. 财报日\n")
    L.append("### 2.1 来源与合并规则\n")
    L.append("- 冻结文件 `data/earnings_dates.csv`、`data/earnings_dates_peers.csv` 覆盖 21 只（含 MRVL），2018 年起的历史行原样保留，source 不改。\n"
             "- 冻结文件未覆盖的 8 只（BE TEM AXTI FORM WDC ENTG MXL HBM）：美国申报人用 SEC 8-K 第 2.02 项申报日，时段由 EDGAR 接收时刻（换算美东）判定；"
             "HBM 以 6-K 附件中业绩新闻稿的电头日期（Toronto, Ontario, <日期>）为公布日，时段由电话会日期定（次日上午开会 → AMC，同日 → BMO），yfinance 只作对照"
             "（旧版以 yfinance 日期为准、以 0–3 天内的 6-K 佐证，漏掉了 yfinance 早一天的情形；已修订 2026-09-28，更正明细见 2.5 的“日期分歧”与“时段分歧”）。\n"
             "- 补缺：另一来源有、而现有行 40 天内没有的季度补入；1–5 天的日期分歧只列出、不改冻结值；6–40 天的额外 2.02 公告（多为业绩预告）不作财报日。\n"
             "- §5 用两日窗 J = ln(C_{d+1}/C_{d−1})，d 取公布日（非交易日取其后首个交易日）。以 8-K 申报日为 d 时，无论前一晚还是当天盘前公布，反应日都落在 {d, d+1} 内，所以时段标签只作参考。\n")
    src_kind = earn.assign(k=np.select([earn.source.str.startswith("SEC 8-K"), earn.source.str.startswith("SEC 6-K"),
                                        earn.source.str.startswith("yfinance get_earnings_dates"), earn.source.str.startswith("cc14 估计")],
                                       ["SEC 8-K 2.02", "SEC 6-K 新闻稿（cc14 取）", "yfinance（cc14 取）", "cc14 估计"], "冻结文件"))
    L.append("\n### 2.2 覆盖统计（已公布，2018-01-01 起）\n")
    L.append(md_table(cov))
    L.append("\n来源分布：\n")
    L.append(md_table(src_kind.groupby(["k", "status"]).size().rename("行数").reset_index().rename(columns={"k": "来源"})))
    L.append("\n### 2.3 间隔 > 120 天的缺口\n")
    L.append("正常季度间隔约 91 天；> 120 天说明中间可能缺一季（或公司改变财季）。\n\n")
    L.append(md_table(gaps))
    L.append("\n### 2.4 下一次财报\n")
    L.append("十四只一律自行判定；同业池沿用冻结文件的下一行，但 confirmed 按是否有存档公司公告重判。"
             "未公告的日期用两种估计之一：A = 去年同季的下一次公布 + 364 天；B = 最近一次公布 + 去年同季两次公布的间隔。"
             "选法事先定为“全池回测平均绝对误差较小者”，回测对 2020 年起每次公布只用此前的日期做估计：\n\n")
    L.append(md_table(est_summ))
    L.append(f"\n采用方法 **{est_method}**。est_A、est_B 为两种估计（已顺延到交易日）；yf_next = yfinance 的日期（只作对照）；frozen_next = 冻结文件的下一行。\n\n")
    L.append(md_table(nxt))
    L.append("\n### 2.5 核对记录（日期分歧、额外公告、补缺）\n")
    lg = pd.DataFrame(log)
    if len(lg):
        L.append(md_table(lg.groupby(["kind"]).size().rename("条数").reset_index()))
        L.append("\n明细（十四只）：\n\n")
        L.append(md_table(lg[lg.ticker.isin(common.TICKERS14)].sort_values(["ticker", "date"])))
        L.append("\n同业池明细见 `data/cc14/raw/events/_run_build_events.json` 的 `log`。\n")
    L.append("\n## 3. 股息\n")
    L.append("- 历史：yfinance history(actions)，拆股调整后金额（与 prices_daily 的 close 同口径），币种为交易币种美元。\n"
             "- 美国自 2024-05-28 起 T+1 结算，除息日 = 登记日；SEC 原文的登记日与 yfinance 除息日在 3 天内即视为同一次，用原文补 pay_date。\n"
             f"- 宣告来源：MU、WDC 随财报新闻稿（8-K EX-99.1），HBM 随业绩新闻稿（6-K），MRVL、ENTG 以 8-K 第 8.01 项单独宣告；"
             f"本脚本从存档的这些文件里摘录宣告原文（3.2 节），构建日 {TODAY.date()} 及以前申报、除息日在其后的宣告记 declared。\n"
             + next_div_sentence(div) + "\n")
    L.append("\n### 3.0 覆盖统计（2018 年起，29 只）\n")
    dc = div.assign(y=pd.to_datetime(div.ex_date)).groupby("ticker").agg(
        已派次数=("status", lambda x: int((x == "paid").sum())), 首次=("ex_date", "min"), 最近=("ex_date", "max"),
        估计行=("status", lambda x: int((x == "estimated").sum()))).reindex(common.POOL).fillna({"已派次数": 0, "估计行": 0})
    dc["已派次数"] = dc["已派次数"].astype(int)
    dc["估计行"] = dc["估计行"].astype(int)
    L.append(md_table(dc.reset_index().fillna("")))
    L.append("\n### 3.1 股息政策（十四只）\n")
    L.append(md_table(pol))
    L.append("\n### 3.2 SEC 原文里的股息宣告（核对用）\n")
    if len(decl):
        L.append(md_table(decl[["ticker", "amount_decl", "ccy", "record", "pay", "file"]].assign(
            record=lambda x: x.record.dt.date, pay=lambda x: x.pay.dt.date)))
    L.append("\n### 3.3 十四只派息者的最近与下一次除息\n")
    dd = div[div.ticker.isin(PAYERS)].groupby("ticker").tail(3)
    L.append(md_table(dd[["ticker", "ex_date", "pay_date", "amount", "currency", "status"]]))
    L.append("\n## 4. 事件日历（2026-09-25..2027-01-31）\n")
    L.append(md_table(cal[["date", "ticker", "type", "confirmed", "note"]]))
    L.append("\n来源逐行见 `data/cc14/event_calendar.csv` 的 source 列。\n")
    L.append("\n## 5. 指数成分（十四只）\n")
    piv = mem.pivot(index="ticker", columns="index", values="member").loc[common.TICKERS14]
    L.append(md_table(piv.reset_index()))
    L.append("\n截至日期与核对：\n\n")
    L.append(md_table(mem.groupby("index").agg(as_of=("as_of", "first"), check_date=("check_date", "first")).reset_index()))
    dis = mem[mem.cross_check.str.contains("不一致")]
    L.append("\n与 Wikipedia 成分表不一致的：\n\n")
    L.append(md_table(dis[["ticker", "index", "member", "cross_check"]]))
    L.append("\n## 6. common.py 加载器自检\n")
    L.append(md_table(chk))
    L.append("\n## 7. 不确定性（逐条）\n")
    unc = [
        "下一次财报日：除 MU（09-30 盘后，IR 事件 JSON）外，十四只都是估计值（status=estimated，confirmed=False）。估计法是去年同季 + 364 天，常见误差为 ±1 周；"
        "若实际日期落在合约到期日前后，n_ex 与 J 的计入会变。下单前须在公司公告后重跑本脚本。",
        "CBRS 只有 2 次公布记录（2026-06-23、08-12），下一次按 08-12 + 91 天估计；它与锁定期结束（招股书推算 11-10 起可卖）接近，招股书规定“Q3 财报后第 2 个交易日”若更早则提前解禁。",
        "NBIS 冻结文件与 yfinance 都从 2025-02-20 开始；2024-10-21 复牌后的 2024Q3 业绩（2024-10-31）按已存档 6-K 原文补入（见 2.5）。复牌前 Yandex 时期的公告不收（早于 first_valid）。",
        "8-K 2.02 的 40 天聚类会把业绩预告当作“额外公告”剔除；若某次预告本身是主要跳空，§5 的 J 样本会漏掉它，扩散样本也不剔除那天。明细见 2.5。",
        "时段（BMO/AMC）来自 EDGAR 接收时刻或 yfinance 时刻，公司实际发稿时间可能与之不同；§5 两日窗对此不敏感。"
        "HBM 的时段由新闻稿里的电话会日期推断：次日上午开会 → 前一晚发稿（AMC）；同日开会（2024 年起为 11:00）记 BMO，"
        "但新闻稿未写发稿时刻，若实为当日盘中发稿，反应日仍是 d，两日窗照样覆盖。",
        "冻结文件与 SEC 的 1–5 天分歧保留冻结值；若冻结值错一天且方向不利（真实 AMC 在 d，冻结记为 d−1），两日窗会漏掉反应日。分歧明细见 2.5，建议抽查。",
        "股息金额为 yfinance 拆股调整值（与 prices_daily 的 close 同口径）：WDC 2025-02-24 之前的金额被 Yahoo 按 SanDisk 分拆因子 1.323 下调（如 0.50 → 0.377929），"
        "其余四只派息者 2018 年来无拆股；未来除息金额不受影响。HBM 以加元宣告（C$0.01），dividends.csv 里是 yfinance 的美元换算（约 0.007），汇率变动影响可忽略。",
        "HBM 2026-07-29 新闻稿把登记日与支付日写反，07-31 更正为登记日 09-08、支付日 09-25；本表以更正为准。yfinance 缺 HBM 2025-09-02 那次（C$0.01），已按 6-K 原文补入。",
        "MRVL、ENTG 的股息宣告不在财报新闻稿里，而以 8-K 第 8.01 项单独发布（已存档 2025-06 起的 8.01 申报，见 3.2）。"
        + next_div_sentence(div).lstrip("- ")
        + "ENTG 往年在 10 月中旬宣告（2025-10-15），下一次宣告前须重跑 fetch_events.py --only sec,sec2 与本脚本。",
        "S&P 500 季度再平衡：S&P DJI 方法论 PDF 对诚实 UA 返回 403，未存档；公布日与生效日按惯例推得，confirmed=False。Nasdaq-100 年度重构日期按已存档方法论的规则推得，也记 confirmed=False（尚无当年公告）。",
        "指数成分用 ETF 持仓（SPY、MDY、SPSM）代表 S&P 指数成分，存在 1–2 个交易日滞后与 ETF 抽样的可能（SPY、MDY 为完全复制）；Nasdaq-100 用 api.nasdaq.com 列表。截至日期见第 5 节。",
        "月度期权到期按规则推得（第三个周五），并与 common.CHAIN_PATHS 的 09-25 期权链到期日核对（在链中的记 confirmed=True）；未与 OCC 到期日历逐一核对。",
        "指数成分：AXTI 在 SPSM（S&P SmallCap 600）持仓中，但 Wikipedia 的 S&P 600 表里没有，可能是近期加入或 Wikipedia 未更新；以 SSGA 持仓为准。"
        "HBM 只查了美国指数（均不在），其多伦多上市线所属的 S&P/TSX 指数未查；CBRS、TEM 不在任何所查指数中。",
        "未宣告的下一次除息日是估计：MU、WDC、HBM 用“下一次财报日（本身也是估计，MU 除外）+ 财报到除息滞后中位数”，误差会叠加；"
        "HBM 的滞后样本混有 2025 年半年派息期（18–20 天）与 2026 年季度派息期（39–41 天），估计 12 月的除息日可能偏早。"
        "MU 10-12 的估计落在 1–2 个月合约期内，按 §11.6 核对提前行权时须以 09-30 财报稿里的宣告为准。",
    ]
    n14 = nxt[nxt.ticker.isin(common.TICKERS14) & (nxt.status == "estimated")].copy()
    n14["ab"] = [(pd.Timestamp(a) - pd.Timestamp(b)).days for a, b in zip(n14.est_A, n14.est_B)]
    uns = n14[n14.ab.abs() > 3]
    unc.insert(1, "两种估计法相差 > 3 天的（估计不稳，下一次财报可能比表中日期早或晚一周以上）："
               + "；".join(f"{r.ticker} A={r.est_A}、B={r.est_B}、yfinance={r.yf_next}" for _, r in uns.iterrows())
               + "。其中 HBM 今年 Q1、Q2 都比去年同季提前约两周，A 法可能偏晚。")
    mu = nxt[nxt.ticker == "MU"].iloc[0]
    unc.insert(2, f"估计法的实例检验：MU 已公告 {mu.next_date}，A 法估计 {mu.est_A}，相差 "
               f"{(pd.Timestamp(mu.next_date) - pd.Timestamp(mu.est_A)).days} 天，说明单次误差可达一周以上（回测 |误差|>7 天的比例见 2.4）。")
    for i, u in enumerate(unc, 1):
        L.append(f"{i}. {u}\n")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("".join(x if x.endswith("\n") else x + "\n" for x in L), encoding="utf-8")


# ================================================================== 自检
def loader_checks() -> pd.DataFrame:
    for f in [common.load_earnings, common.load_dividends]:
        f.cache_clear()
    rows = []
    e = common.load_earnings()
    rows.append({"检查": "load_earnings 读入", "结果": f"{len(e)} 行，{e.ticker.nunique()} 只；confirmed 为 bool：{e.confirmed.dtype == bool}"})
    bad = []
    for t in common.TICKERS14:
        w = common.event_windows(t)
        x = common.excluded_days(t)
        if len(w) == 0 or len(x) < 2 * len(w[w.status == "reported"]) * 0.9:
            bad.append(t)
        rows.append({"检查": f"event_windows/excluded_days {t}", "结果": f"窗口 {len(w)} 个（未来 {int((w.status != 'reported').sum())}）；剔除日 {len(x)} 天；下一窗 d={w[w.status != 'reported'].d.min().date() if (w.status != 'reported').any() else '无'}"})
    d = common.load_dividends()
    rows.append({"检查": "load_dividends 读入", "结果": f"{len(d)} 行；ex_date 类型 {d.ex_date.dtype}"})
    x = common.dividends_between("MU", common.ASOF, pd.Timestamp("2026-11-20"))
    rows.append({"检查": "dividends_between(MU, ASOF, 2026-11-20)", "结果": f"{len(x)} 行：" + "；".join(f"{r.ex_date.date()} {r.amount} {r.status}" for _, r in x.iterrows())})
    rows.append({"检查": "异常名字", "结果": "无" if not bad else "、".join(bad)})
    return pd.DataFrame(rows)


def main() -> None:
    log: list = []
    earn, nxt, est_summ, est_method = build_earnings(log)
    earn_out = earn.copy()
    earn_out["date"] = earn_out.date.dt.strftime("%Y-%m-%d")
    earn_out.to_csv(OUT / "earnings_dates.csv", index=False)
    cov, gaps = coverage(earn)
    div, decl, nxt_div = build_dividends(log)
    div.to_csv(OUT / "dividends.csv", index=False)
    pol = build_policy(div, nxt_div)
    pol.to_csv(OUT / "dividend_policy.csv", index=False)
    common.load_earnings.cache_clear()
    common.load_dividends.cache_clear()
    div_l = common.load_dividends()
    div_l["ex_date"] = div_l.ex_date.dt.strftime("%Y-%m-%d")
    cal = build_calendar(common.load_earnings(), div)
    cal.to_csv(OUT / "event_calendar.csv", index=False)
    mem = build_membership()
    mem.to_csv(OUT / "index_membership.csv", index=False)
    chk = loader_checks()
    write_report(earn, nxt, cov, gaps, log, div, decl, pol, cal, mem, chk, est_summ, est_method)
    outs = ["earnings_dates.csv", "dividends.csv", "dividend_policy.csv", "event_calendar.csv", "index_membership.csv"]
    run = {
        "script": rel(Path(__file__)),
        "run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parameters": {"START": str(START.date()), "TODAY": str(TODAY.date()), "CAL_WINDOW": [str(CAL_START.date()), str(CAL_END.date())],
                       "CLUSTER_DAYS": CLUSTER_DAYS, "MATCH_DAYS": MATCH_DAYS},
        "inputs_sha256": dict(sorted(INPUTS.items())),
        "outputs_sha256": {f"data/cc14/{o}": hashlib.sha256((OUT / o).read_bytes()).hexdigest() for o in outs}
        | {rel(REPORT): hashlib.sha256(REPORT.read_bytes()).hexdigest()},
        "log": [{k: str(v) for k, v in x.items()} for x in log],
    }
    (RAW / "_run_build_events.json").write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"earnings {len(earn)} 行；dividends {len(div)} 行；calendar {len(cal)} 行；membership {len(mem)} 行；log {len(log)} 条")


if __name__ == "__main__":
    main()
