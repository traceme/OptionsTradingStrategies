"""整理 INTC、NBIS、LITE、CBRS 四只的执行事实与已有证据，写 FACTS.md 与 facts_*.csv。

只读输入（冻结或已有研究输出），不改任何已有文件；外部原文由 fetch_facts_sources.py 先取回。
新算的只有：覆盖股数与名义金额、期权链按到期日的汇总与价差、日历推算。其余全部转引，逐条写出处。

输出（research/cc_overvalued/）：
  facts_holdings.csv        持股、覆盖 20% 与 30% 的股数、张数、名义金额
  facts_option_expiries.csv 每个到期日的 OI、成交量、ATM IV、ATM call 价差
  facts_option_spreads.csv  指定到期 × 目标虚值的 call 报价与价差，另含 0–20% 虚值汇总
  facts_calendar.csv        财报、解禁、除息、假日、标准到期、FOMC
  facts_prior_evidence.csv  已有研究的转引（逐条出处）
  facts_rules.csv           IB 与 OCC 规则的转引（逐条出处）
  FACTS.md
用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc_overvalued/options/build_facts.py
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "research" / "cc_overvalued"
TICKERS = ["INTC", "NBIS", "LITE", "CBRS"]
PRICE_DATE = "2026-09-25"          # 收盘价与期权链对应的交易日
QUOTE_DATE = date(2026, 9, 27)     # Cboe 快照抓取日（iv_analytics 的 DTE 起点）
TRADE_DATE = date(2026, 9, 28)     # 下单日口径（同 K_capacity_state）
COVERS = [0.20, 0.30]
X_TARGETS = [0.00, 0.05, 0.10, 0.15, 0.20]
PRICE_D = date(2026, 9, 25)
WINDOW_1_2M = (25, 70)             # 候选到期窗口：距 09-25 的日历日（含两端），与任务统一定义及 select_calls.DTE_MIN/DTE_MAX 一致

P = {  # 相对路径，出处里原样写出
    "weights": "data/portfolio_weights.csv",
    "13f": "data/himension_13f_2026Q2_full.csv",
    "close": "data/prices_close.csv",
    "earn": "data/earnings_dates.csv",
    "div": "data/aux/dividends.csv",
    "ivsum": "data/options/iv_summary_2026-09-27.csv",
    "panel": "data/options/premium_panel_dolthub.csv",
    "fomc": "data/sources/2026-09-28/federalreserve_fomccalendars.htm",
    "strategy": "research/STRATEGY_OPTION_SELLING.md",
    "rf": "research/RESEARCH_FINDINGS.md",
    "cens_md": "research/phaseA/B_censoring.md",
    "cens_csv": "research/phaseA/B_breach_reentry_censor.csv",
    "devents": "research/phaseA/D_events.md",
    "evm": "research/phaseA/E_valuation_methods.md",
    "b1": "research/phaseB/PHASE_B1_SUMMARY.md",
    "b2status": "research/phaseB2/F_intc_status.json",
    "b2prereg": "research/phaseB2/PREREGISTRATION.sha256",
    "trim": "research/strategy/T_trim_execution.md",
    "kcap": "research/strategy/K_capacity_state.md",
    "kstate": "research/strategy/K_state_snapshot.csv",
    "ext": "research/cc_overvalued/facts_external_sources.csv",
    "lock": "research/cc_overvalued/facts_cbrs_lockup_check.csv",
    "secman": "data/cc_overvalued/raw/sec/_manifest.json",
    "webman": "data/cc_overvalued/raw/web/_manifest.json",
}
_LINES: dict[str, list[str]] = {}


def lines(key: str) -> list[str]:
    if key not in _LINES:
        _LINES[key] = (ROOT / P[key]).read_text(encoding="utf-8").splitlines()
    return _LINES[key]


def line_no(key: str, anchor: str, *must: str, start: bool = False) -> int:
    """返回首个含 anchor（start=True 时为以 anchor 开头）且含全部 must 的行号（1 起）。找不到就停。"""
    for i, ln in enumerate(lines(key), 1):
        hit = ln.startswith(anchor) if start else anchor in ln
        if hit and all(m in ln for m in must):
            return i
    raise SystemExit(f"{P[key]} 中找不到行：{anchor!r} + {must!r}")


def ref(key: str, anchor: str, *must: str, start: bool = False) -> str:
    return f"{P[key]}:{line_no(key, anchor, *must, start=start)}"


def row_cells(key: str, anchor: str, *must: str) -> tuple[str, list[str]]:
    n = line_no(key, anchor, *must, start=True)
    cells = [c.strip() for c in lines(key)[n - 1].strip().strip("|").split("|")]
    return f"{P[key]}:{n}", cells


def pct(x: float, d: int = 2) -> str:
    return "无" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x * 100:.{d}f}%"


def fmt_int(x) -> str:
    return "无" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{int(round(x)):,}"


def md_table(header: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def third_friday(y: int, m: int) -> date:
    d = date(y, m, 15)
    return d + timedelta(days=(4 - d.weekday()) % 7)


WD = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


# ====================================================================== 假日（NYSE 页面）
def nyse_holidays(ext: pd.DataFrame) -> tuple[dict, str]:
    q = ext.loc[ext.id == "nyse_table"].iloc[0]
    txt = q.quote
    names = ["New Year’s Day", "Martin Luther King, Jr. Day", "Washington's Birthday", "Good Friday",
             "Memorial Day", "Juneteenth National Independence Day", "Independence Day", "Labor Day",
             "Thanksgiving Day", "Christmas Day"]
    months = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July",
                                          "August", "September", "October", "November", "December"], 1)}
    starts = []
    for nm in names:
        m = re.search(r"(?<![A-Za-z] )" + re.escape(nm) + r" (?:Monday|Tuesday|Wednesday|Thursday|Friday)", txt)
        if not m:
            raise SystemExit(f"NYSE 表里找不到 {nm}")
        starts.append((m.start(), nm))
    starts.sort()
    hol = {}
    for k, (s, nm) in enumerate(starts):
        seg = txt[s: starts[k + 1][0] if k + 1 < len(starts) else len(txt)]
        ds = re.findall(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday), (" + "|".join(months) + r") (\d{1,2})", seg)
        for yr, (mo, dd) in zip((2026, 2027), ds[:2]):
            hol[date(yr, months[mo], int(dd))] = nm
    return hol, f"{q.url}（取回 {q.retrieved_at_utc}，本地 {q.local_file}）"


def trading_days(a: date, b: date, hol: dict) -> int:
    """[a, b) 之间的 NYSE 交易日数。"""
    return int(np.busday_count(a, b, holidays=list(hol.keys())))


def next_trading_day(d: date, hol: dict) -> date:
    d = d + timedelta(days=1)
    while d.weekday() >= 5 or d in hol:
        d += timedelta(days=1)
    return d


# ====================================================================== §1 持仓
def build_holdings() -> tuple[pd.DataFrame, dict]:
    w = pd.read_csv(ROOT / P["weights"])
    f13 = pd.read_csv(ROOT / P["13f"])
    close = pd.read_csv(ROOT / P["close"], index_col=0)
    total = float(f13["value"].sum())
    close_line = line_no("close", PRICE_DATE + ",", start=True)
    rows = []
    for t in TICKERS:
        r = w.loc[w.ticker == t].iloc[0]
        wl = line_no("weights", t + ",", start=True)
        px = float(close.loc[PRICE_DATE, t])
        for cp in COVERS:
            tgt = math.floor(r.shares_13f * cp)
            k = tgt // 100
            cov = k * 100
            rows.append({
                "ticker": t, "shares_13f": int(r.shares_13f), "value_13f_usd_0630": int(r.value_13f_usd),
                "pct_of_13f_total_0630": float(r.pct_of_fund), "close_2026-09-25": px,
                "cover_pct": cp, "shares_target": tgt, "contracts": k, "shares_covered": cov,
                "odd_lot_shares": tgt - cov, "notional_covered_usd_0925": cov * px,
                "notional_pct_of_13f_total_0630": cov * px / total,
                "src_shares": f"{P['weights']}:{wl}", "src_close": f"{P['close']}:{close_line}（列 {t}）",
                "src_total": f"{P['13f']}（value 列合计，{len(f13)} 行）",
            })
    df = pd.DataFrame(rows)
    meta = {"total_13f": total, "n13f": len(f13),
            "pct_check": {t: float(w.loc[w.ticker == t, "value_13f_usd"].iloc[0]) / total for t in TICKERS}}
    return df, meta


# ====================================================================== §2 期权链
def load_chain(t: str) -> pd.DataFrame:
    d = pd.read_parquet(ROOT / "data" / "options" / "chains" / f"{t}_2026-09-27.parquet")
    d["expiry"] = d["expiry"].astype(str)
    return d


def exp_type(e: date, hol: dict) -> str:
    tf = third_friday(e.year, e.month)
    if e == tf or (tf in hol and e == tf - timedelta(days=1)):
        return "标准月度"
    return "周度（周五）" if e.weekday() == 4 else f"其他（{WD[e.weekday()]}）"


def build_options(hol: dict, spot_close: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    exp_rows, spr_rows, sum_rows, meta = [], [], [], {}
    for t in TICKERS:
        ch = load_chain(t)
        spot_q = float(ch["underlying_price"].iloc[0])
        qt = str(ch["quote_time"].iloc[0])
        S = spot_close[t]
        meta[t] = {"spot_quote": spot_q, "quote_time": qt, "rows": len(ch),
                   "sha256": hashlib.sha256((ROOT / "data/options/chains" / f"{t}_2026-09-27.parquet").read_bytes()).hexdigest()}
        calls = ch[ch.option_type == "C"]
        for e, g in ch.groupby("expiry"):
            ed = date.fromisoformat(e)
            c, p = g[g.option_type == "C"], g[g.option_type == "P"]
            # ATM：与 iv_analytics._atm_iv_by_expiry 同口径（离快照现价最近的行权价，call、put IV>0 取均值）
            idx = (g["strike"] - spot_q).abs().idxmin()
            ks = g.loc[idx, "strike"]
            near = g[(g["strike"] - ks).abs() < 1e-9]
            ivs = near["implied_volatility"].replace(0, np.nan).dropna()
            atm_c = c[(c["strike"] - ks).abs() < 1e-9]
            if len(atm_c):
                b_, a_ = float(atm_c.bid.iloc[0]), float(atm_c.ask.iloc[0])
                atm_spr = (a_ - b_) / ((a_ + b_) / 2) if (a_ + b_) > 0 else np.nan
            else:
                atm_spr = np.nan
            exp_rows.append({
                "ticker": t, "expiry": e, "weekday": WD[ed.weekday()], "type": exp_type(ed, hol),
                "dte_cal_from_quote_0927": (ed - QUOTE_DATE).days, "dte_cal_from_0928": (ed - TRADE_DATE).days,
                "trading_days_from_0928": trading_days(TRADE_DATE, ed, hol),
                "dte_cal_from_0925": (ed - PRICE_D).days,
                "in_1_2m_window": WINDOW_1_2M[0] <= (ed - PRICE_D).days <= WINDOW_1_2M[1],
                "n_strikes": int(g["strike"].nunique()),
                "call_oi": float(c.open_interest.sum()), "put_oi": float(p.open_interest.sum()),
                "total_oi": float(g.open_interest.sum()),
                "call_volume": float(c.volume.sum()), "put_volume": float(p.volume.sum()),
                "total_volume": float(g.volume.sum()),
                "atm_strike": float(ks), "atm_iv": float(ivs.mean()) if len(ivs) else np.nan,
                "atm_call_spread_pct_mid": atm_spr,
                "source": f"data/options/chains/{t}_2026-09-27.parquet（Cboe 延迟报价，quote_time {qt}）",
            })
        # 价差：近月、次月与 1–2 个月窗口内的到期
        focus = sorted({e for e in calls.expiry.unique() if 18 <= (date.fromisoformat(e) - TRADE_DATE).days <= 81})
        for e in focus:
            g = calls[calls.expiry == e].copy()
            ed = date.fromisoformat(e)
            lab = exp_type(ed, hol)
            if e == "2026-10-16":
                lab += "（近月）"
            elif e == "2026-11-20":
                lab += "（次月）"
            g["mny"] = g["strike"] / S - 1
            for x in X_TARGETS:
                r = g.iloc[(g["mny"] - x).abs().argmin()]
                b_, a_ = float(r.bid), float(r.ask)
                mid = (a_ + b_) / 2
                spr_rows.append({
                    "ticker": t, "expiry": e, "label": lab, "dte_cal_from_0928": (ed - TRADE_DATE).days,
                    "x_target": x, "strike": float(r.strike), "x_actual": float(r.mny), "bid": b_, "ask": a_,
                    "mid": mid, "spread_pct_mid": (a_ - b_) / mid if mid > 0 else np.nan,
                    "bid_pct_spot": b_ / S, "open_interest": float(r.open_interest), "volume": float(r.volume),
                    "iv": float(r.implied_volatility), "delta": float(r.delta),
                    "spot_used": S, "source": f"data/options/chains/{t}_2026-09-27.parquet",
                })
            band = g[(g.mny >= 0) & (g.mny <= 0.20) & (g.bid > 0)]
            sp = (band.ask - band.bid) / ((band.ask + band.bid) / 2)
            sum_rows.append({
                "ticker": t, "expiry": e, "label": lab, "dte_cal_from_0928": (ed - TRADE_DATE).days,
                "n_calls_0_20pct_bid_gt0": int(len(band)),
                "median_spread_pct_mid_0_20": float(sp.median()) if len(sp) else np.nan,
                "oi_weighted_spread_pct_mid_0_20": float((sp * band.open_interest).sum() / band.open_interest.sum()) if band.open_interest.sum() > 0 else np.nan,
                "call_oi_0_20": float(band.open_interest.sum()), "call_volume_0_20": float(band.volume.sum()),
            })
    return pd.DataFrame(exp_rows), pd.DataFrame(spr_rows), pd.DataFrame(sum_rows), meta


# ====================================================================== §3 日历
def build_calendar(hol: dict, hol_src: str, ext: pd.DataFrame, lock: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    rows = []
    earn = pd.read_csv(ROOT / P["earn"])
    einfo = {}
    for t in TICKERS:
        e = earn[earn.ticker == t].copy()
        e["d"] = pd.to_datetime(e.date).dt.date
        nxt = e[e.d >= TRADE_DATE].iloc[0]
        nd = nxt.d
        ln = line_no("earn", f"{t},{nd.isoformat()},", start=True)
        prev = e[(e.d < TRADE_DATE)]
        py = prev[(prev.d >= nd - timedelta(days=400)) & (prev.d <= nd - timedelta(days=330))]
        prior = py.iloc[-1].d if len(py) else None
        same_season = [r.d for r in prev.itertuples() if any(abs((r.d - date(y, nd.month, nd.day)).days) <= 35 for y in range(2018, nd.year))]
        react = nd if nxt.timing == "BMO" else next_trading_day(nd, hol)
        einfo[t] = {"date": nd, "timing": nxt.timing, "source": nxt.source, "line": ln, "react": react,
                    "prior": prior, "prior364": prior + timedelta(days=364) if prior else None,
                    "same_season": same_season[-3:], "n_hist": len(prev)}
        basis = [f"{P['earn']}:{ln} 标注 “{nxt.source}”，confirmed={nxt.confirmed}"]
        if prior:
            basis.append(f"去年同季 {prior} + 364 天 = {prior + timedelta(days=364)}（STRATEGY 附录 F.2 第 4 条的第五个来源）")
        else:
            basis.append(f"无去年同季（上市后只有 {len(prev)} 次财报：{', '.join(str(r.d) for r in prev.itertuples())}）")
        if same_season:
            basis.append("此前同季公布日：" + "、".join(str(d) for d in same_season[-3:]))
        rows.append({"date": nd.isoformat(), "ticker": t, "event": f"下一次财报（{nxt.timing}；反应日 {react}）",
                     "status": "估算", "basis": "；".join(basis), "source": f"{P['earn']}:{ln}"})
    # 解禁
    for r in lock.itertuples():
        if r.item.endswith("提前解禁：日期与比例"):
            d = r.item[:10]
            rows.append({"date": d, "ticker": "CBRS", "event": "提前解禁约 1,940 万股（6:00 a.m. ET）",
                         "status": "招股书", "basis": r.computed, "source": f"{r.sec_locator}；{r.strategy_line}"})
    lk = lock[lock.item.str.startswith("锁定期结束")].iloc[0]
    rows.append({"date": "2026-11-10", "ticker": "CBRS",
                 "event": "剩余锁定股解禁（锁定期结束；Q3 财报后第 2 个交易日 6:00 a.m. ET 若更早则提前）",
                 "status": "招股书（日期为推算）", "basis": lk.computed, "source": f"{lk.sec_locator}；{lk.strategy_line}"})
    # 除息
    div = pd.read_csv(ROOT / P["div"])
    last = div[div.ticker == "INTC"].iloc[-1]
    dl = line_no("div", f"INTC,{last.ex_date},", start=True)
    rows.append({"date": "", "ticker": "INTC", "event": "除息：无（2024 年第四季度起暂停）", "status": "事实",
                 "basis": f"最后一次除息 {last.ex_date}，每股 {last.div_raw}；8-K 2024-08-01：Suspending dividend starting in the fourth quarter of 2024；FY2025 现金流量表股息支付为 0",
                 "source": f"{P['div']}:{dl}；facts_external_sources.csv id=intc_suspend、intc_last_div、intc_10k_cf、intc_xbrl"})
    for t, ids in [("NBIS", "nbis_div、nbis_div2"), ("LITE", "lite_div"), ("CBRS", "cbrs_div、cbrs_div2")]:
        rows.append({"date": "", "ticker": t, "event": "除息：无（从未派息或无派息计划）", "status": "事实",
                     "basis": "公司最新年报或季报原文，见 facts_external_sources.csv；data/aux/dividends.csv 无该代码",
                     "source": f"facts_external_sources.csv id={ids}"})
    # 假日
    for d, nm in sorted(hol.items()):
        if d >= TRADE_DATE:
            rows.append({"date": d.isoformat(), "ticker": "ALL", "event": f"美股休市：{nm}", "status": "交易所公布",
                         "basis": "NYSE Holidays 表", "source": hol_src})
    for qid, d in [("nyse_early_thx", "2026-11-27"), ("nyse_early_xmas", "2026-12-24"), ("nyse_early_thx", "2027-11-26")]:
        q = ext.loc[ext.id == qid].iloc[0]
        rows.append({"date": d, "ticker": "ALL", "event": "美股半日交易：股票 13:00 ET 收盘，合格期权 13:15 ET",
                     "status": "交易所公布", "basis": q.quote[:160], "source": f"{q.url}（取回 {q.retrieved_at_utc}）"})
    # 标准月度到期
    for y, m in [(2026, 10), (2026, 11), (2026, 12)] + [(2027, k) for k in range(1, 13)]:
        tf = third_friday(y, m)
        d = tf - timedelta(days=1) if tf in hol else tf
        present = []
        for t in TICKERS:
            ch = load_chain(t)
            if d.isoformat() in set(ch.expiry.astype(str)):
                present.append(t)
        ev = "标准月度期权到期（第三个周五）" if d == tf else f"标准月度期权到期（第三个周五 {tf.isoformat()} 为假日 {hol[tf]}，提前到周四）"
        rows.append({"date": d.isoformat(), "ticker": "ALL", "event": ev,
                     "status": "规则", "basis": f"第三个周五规则；09-25 链中列出该到期的代码：{'、'.join(present) if present else '无'}",
                     "source": f"{ref('strategy', '| 标准月度到期为当月第三个周五')}；data/options/chains/<T>_2026-09-27.parquet"})
    # FOMC
    t = (ROOT / P["fomc"]).read_text(encoding="utf-8", errors="ignore")
    s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
              "October", "November", "December"]
    for yr in (2026, 2027):
        i = s.find(f"{yr} FOMC Meetings")
        ends = [k for k in (s.find("FOMC Meetings", i + 20), s.find("* Meeting associated", i), s.find("Note:", i)) if k > 0]
        seg = s[i: min(ends) if ends else i + 3000]
        tentative = yr >= 2027
        for mo, d1, d2 in re.findall(r"(" + "|".join(months) + r")(?:/\w+)? (\d{1,2})-(\d{1,2})\*?", seg):
            dd = date(yr, months.index(mo) + 1, int(d2))
            if dd >= TRADE_DATE:
                rows.append({"date": dd.isoformat(), "ticker": "ALL",
                             "event": f"FOMC 会议 {mo} {d1}-{d2}（第二天为声明日）",
                             "status": "美联储公布（暂定）" if tentative else "美联储公布",
                             "basis": "美联储 FOMC 日历页存档" + ("；页面注明 Each meeting date is tentative until confirmed at the meeting immediately preceding it" if tentative else ""),
                             "source": P["fomc"]})
    rows.append({"date": "2026-11-01", "ticker": "ALL", "event": "美国夏令时结束（新加坡时间 = 美东 + 13 小时，至 2027-03-13）",
                 "status": "规则", "basis": "转引", "source": ref("strategy", "| 11-01 | 美国夏令时结束")})
    cal = pd.DataFrame(rows)
    cal["sort"] = cal["date"].replace("", "0000")
    cal = cal.sort_values(["sort", "ticker"]).drop(columns="sort").reset_index(drop=True)
    return cal, einfo


# ====================================================================== §4 已有研究（转引）
def build_prior() -> tuple[pd.DataFrame, dict]:
    ev = []

    def add(ticker, study, metric, value, basis, source, kind="转引"):
        ev.append({"ticker": ticker, "study": study, "metric": metric, "value": value, "basis": basis,
                   "source": source, "kind": kind})

    # Phase A：CSV 逐格
    cz = pd.read_csv(ROOT / P["cens_csv"])
    for t in ["INTC", "NBIS", "LITE", "CBRS"]:
        for T in (21, 42):
            r = cz[(cz.ticker == t) & (np.isclose(cz.x, 0.10)) & (cz["T"] == T)]
            if not len(r):
                continue
            i = r.index[0]
            r = r.iloc[0]
            src = f"{P['cens_csv']}:{i + 2}（x=0.10，T={T}）"
            basis = "Phase A 无条件卖 call，x=10%，BE 为月化盈亏平衡权利金（占股价）；R0 等回落买回，R1 到期立即买回；cc = complete-case，删失 = 计入未满一年起点并按 2026-09-25 盯市"
            if r.n_start == 0 or pd.isna(r.be_R0_cc):
                # complete-case 无样本：RF §4.2.2 明确“事件太少，不分级”，这里只转引样本量，不转引 CSV 里的删失 BE 与分级
                add(t, "Phase A 盈亏平衡", f"T={T} 起点数", f"{int(r.n_start)}（complete-case 无样本）", basis, src)
                if r.n_start > 0:
                    add(t, "Phase A 盈亏平衡", f"T={T} 行权事件", f"{int(r.n_assigned)}", basis, src)
                continue
            for col, lab in [("n_start", "起点数"), ("P_assigned", "被行权概率"),
                             ("be_R0_cc_nonoverlap", "R0 BE（cc，非重叠）"), ("be_R0_cens_nonoverlap", "R0 BE（删失，非重叠）"),
                             ("be_R1_cc", "R1 BE（cc）"), ("be_R1_cens", "R1 BE（删失）"),
                             ("bs_rv_premium_monthly", "BS(RV63) 参考权利金"),
                             ("P_re252_cc", "一年内回到 K（cc）"), ("P_re252_km", "一年内回到 K（KM）"),
                             ("grade_cc", "可达性（cc）"), ("grade_cens", "可达性（删失）")]:
                v = r[col]
                if isinstance(v, str):
                    val = v
                elif col == "n_start":
                    val = f"{int(v)}"
                else:
                    val = pct(float(v)) if not pd.isna(v) else "无"
                add(t, "Phase A 盈亏平衡", f"T={T} {lab}", val, basis, src)
    add("CBRS", "Phase A 盈亏平衡", "分级", "删失口径下 CBRS 有少量起点，事件太少，不分级",
        "上市 2026-05-14，complete-case 无样本", ref("rf", "删失口径下 CBRS 有少量起点"))
    add("NBIS", "Phase A 盈亏平衡", "样本性质", "CRWV/NBIS/CBRS 为单一路径（CBRS 无样本），不可外推",
        "Phase A 口径说明", ref("rf", "CRWV/NBIS/CBRS 为单一路径"))

    # B-1
    b1h = ["n（起点）", "P(行权)", "E[权 bid]", "R0 E[tot]", "R0 95% CI", "R0 删失", "R1 E[tot]", "R1 95% CI", "R1 删失"]
    for t, anc30, anc60 in [("INTC", "| INTC | 950 (1185) |", "| INTC | 692 (867) |"),
                            ("LITE", "| LITE | 876 (1088) |", "| LITE | 582 (728) |")]:
        s30, c30 = row_cells("b1", anc30)
        s60, c60 = row_cells("b1", anc60)
        v30 = [c30[1], c30[2], c30[3], c30[4], c30[5], c30[6], c30[8], c30[9], c30[10]]
        v60 = c60[1:10]
        for lab, v, s in [("约 30 天", v30, s30), ("约 60 天", v60, s60)]:
            add(t, "B-1 真实 bid 无条件", lab, "；".join(f"{h} {x.replace('**', '')}" for h, x in zip(b1h, v)),
                "x=10%，DoltHub 真实 bid，相对持有的每期总超额（含权利金），终点为到期后 252 个交易日；删失列计入 2025-08 之后未满一年的起点", s)
    s, c = row_cells("rf", "| IV30 / RV63 ≥ 1.2 |")
    add("INTC", "B-1 事前“期权贵”定义", "IV30/RV63 ≥ 1.2（R0 / R1）", c[4].replace("**", ""), "x=10%，30 天，bid", s)
    add("LITE", "B-1 事前“期权贵”定义", "IV30/RV63 ≥ 1.2（R0 / R1）", c[5], "x=10%，30 天，bid", s)
    s, c = row_cells("rf", "| IV30 百分位 ≥ 80（252 观测） |")
    add("INTC", "B-1 事前“期权贵”定义", "IV 百分位 ≥ 80（R0 / R1）", c[4].replace("**", ""), "x=10%，30 天，bid", s)
    add("LITE", "B-1 事前“期权贵”定义", "IV 百分位 ≥ 80（R0 / R1）", c[5], "x=10%，30 天，bid", s)
    s, c = row_cells("rf", "| 同上，60 天 |")
    add("INTC", "B-1 事前“期权贵”定义", "IV 百分位 ≥ 80，60 天（R0）", c[4].replace("**", ""), "x=10%，60 天，bid", s)
    for t, anc in [("INTC", "| INTC | **有条件通过"), ("LITE", "| LITE | 不通过，无可执行触发")]:
        s, c = row_cells("rf", anc)
        add(t, "B-1 逐只判定", "R0 / R1 / 说明", " / ".join(x.replace("**", "") for x in c[1:4]), "用户标准：slice 总回报 ≥ 持有不动", s)
    add("INTC", "B-1 稳健层", "稳健层通过数", "INTC R0 35/200", "n≥100、≥12 个季度、含 2025–26 截尾均值 ≥0", ref("rf", "加严到 n≥100", "INTC R0 35/200"))
    add("LITE", "B-1 稳健层", "稳健层通过数", "LITE 0/169", "同上", ref("rf", "加严到 n≥100", "LITE 0/169"))
    add("INTC", "B-1 样本外", "≤2022 选最优、2023 起测", "只有 INTC R0 通过（+6.92% [3.9, 9.3]，截尾 −1.31%）", "样本外", ref("rf", "样本外（≤2022 选最优"))
    add("LITE", "B-1 样本外", "≤2022 选最优、2023 起测", "LITE −391%/−155%", "样本外，R0/R1", ref("rf", "样本外（≤2022 选最优", "LITE −391%/−155%"))
    add("INTC", "B-1 财报分层", "跨财报 / 不跨（R0）", "INTC 跨财报起点 R0 +2.4%、不跨 −9.0%", "x=10%，30 天", ref("rf", "INTC 跨财报起点 R0 +2.4%"))
    add("LITE", "B-1 财报分层", "跨财报 / 不跨（R0）", "LITE 跨财报 −140%（不跨 −67%）", "x=10%，30 天", ref("rf", "LITE 跨财报 −140%"))
    add("INTC、LITE", "B-1 权利金水平", "中间价 ÷ BS(RV63) 中位", "INTC 0.81、LITE 1.05", "同日同合约", ref("rf", "同日同合约中间价 / Phase A 的 BS(RV63) 参考"))
    add("INTC、LITE", "B-1 信号层", "30 天 IV 减未来 21 日 RV 均值（NVDA/GOOGL/MU/INTC/LITE）", "+0.0/+0.4/−1.8/−3.6/+0.3", "2019–26，波动率点", ref("rf", "30 天 IV 减未来 21 日已实现波动的均值为"))
    add("INTC、LITE", "定价项", "财报窗口外事后溢价", "INTC −3.8、LITE −1.2 个点", "ATM 30 天 IV 与随后已实现波动", ref("strategy", "**财报窗口外**的事后溢价为负"))

    # B-2
    add("INTC", "B-2 预注册", "判定", "不通过（0/4）", "预注册写定后未改；SHA-256 见 PREREGISTRATION.sha256", ref("rf", "### 10.1 判定：不通过（0/4）"))
    for cc in ["C1", "C2", "C3", "C4"]:
        s, c = row_cells("rf", f"| {cc} |")
        add("INTC", "B-2 预注册", f"{cc}：{c[1]}", c[2], f"通过：{c[3]}", s)
    s, c = row_cells("rf", "| H1（主） |")
    add("INTC", "B-2 预注册", "H1 规格与结果", f"{c[1]}；笔数 {c[2]}；被行权 {c[3]}；累计超额 {c[4].replace('**', '')} % V0；年化 {c[5]} pp；P(>0) {c[6]}；2025-04-08 后段 {c[7]}",
        "2020-02-05 → 2026-09-25，顺序执行，按 bid，计成本利息股息，末日盯市", s)
    s, c = row_cells("rf", "| H1-R1 |")
    add("INTC", "B-2 预注册", "H1-R1（立即买回）", f"累计超额 {c[4]} % V0；年化 {c[5]} pp", "同上", s)
    add("INTC", "B-2 预注册", "最大单笔", "第 22 笔 2026-03-06 在股价 43.42 时卖出 K=49 的 call（bid 0.83），04-24 在 82.54 被行权",
        "H1 逐笔", ref("rf", "第 22 笔 2026-03-06 在股价 43.42"))
    st = json.loads((ROOT / P["b2status"]).read_text())
    add("INTC", "B-2 当前状态", "信号日 2026-09-25", f"IV30 {st['iv30']:.4f}；252 观测百分位 {st['iv30_pct_252obs']:.1f}；H1 触发 {st['H1_trigger']}；次日需 IV30 > {st['iv30_needed_next_day_for_pct80']:.4f} 才到 80 分位",
        "F_intc_status.json 字段 iv30、iv30_pct_252obs、H1_trigger、iv30_needed_next_day_for_pct80", P["b2status"])
    add("INTC", "B-2 组合层", "按当前 13F 股数 25% 回测", "全期少赚约 785 万美元，约为 13F 申报总市值（06-30）的 0.5%",
        "H1，2020-02 至 2026-09", ref("strategy", "全期少赚约 785 万美元"))

    # 删失
    add("ALL", "删失口径", "定义", "删失盯市 BE：终点截到 2026-09-25；到那天仍未回补的，现金按 K 计，与持有的差额按当天收盘盯市",
        "B_censoring.md §2", ref("cens_md", "**删失盯市 BE**"), kind="转引（意译）")
    add("ALL", "删失口径", "方向", "所以不能写“删失口径一律更负”。风险表述按格子取最不利值：BE 取两者较大，回补概率取两者较小。",
        "B_censoring.md §4", ref("cens_md", "所以不能写"))
    add("INTC", "删失口径", "KM 尾部样本", "252 日时仍在风险集的事件很少（INTC T21 21 个、T42 17 个）", "局限", ref("cens_md", "INTC T21 21 个"))
    for t, per, anc in [("INTC", "30d", "| INTC | 30d |"), ("INTC", "60d", "| INTC | 60d |"),
                        ("LITE", "30d", "| LITE | 30d |"), ("LITE", "60d", "| LITE | 60d |")]:
        s, c = row_cells("cens_md", anc)
        add(t, "删失口径（B-1 真实 bid）", f"{per}：P(回K) cc / KM；未回补/行权；R0 cc→删失；R1 cc→删失",
            f"{c[2]} / {c[3].replace('**', '')}；{c[4]}；{c[5]}；{c[6]}", "x=10%，按 bid", s)

    # 执行研究
    add("INTC", "执行研究", "INTC 结论", "INTC 一律 LMT：6 个组合 CC−LMT 全为负（-0.59% ~ -1.56%），非重叠多相位 6/6 为负",
        "CC = 备兑 call，LMT = GTD 限价单（期内触及 K 即卖）；到期时点；x ∈ {8,10,15}%，30/60 天", ref("trim", "6. **INTC 一律 LMT**"))
    th = ["期限", "x", "n", "实际虚值", "bid 权利金", "P(LMT)", "P(CC)", "回落占比"]
    for t in ["INTC", "LITE"]:
        for T in ("30", "60"):
            s, c = row_cells("trim", f"| {t} | {T} | 10% | ", "%")
            if len(c) >= 9 and c[3].isdigit():
                add(t, "执行研究（执行概率）", f"{T} 天 x=10%", "；".join(f"{h} {v}" for h, v in zip(th[2:], c[3:9])), "T_trim_execution.md §1", s)
    for t, T, lo in [("INTC", "30", "-0.65% [-1.35, -0.01]"), ("INTC", "60", "-1.56% [-2.69, -0.48]"),
                     ("LITE", "30", "+0.08% [-1.12, +1.15]"), ("LITE", "60", "+0.64% [-1.31, +2.47]")]:
        add(t, "执行研究（CC − LMT，到期时点）", f"{T} 天 x=10% 全样本", lo, "每 1 元初始持仓的差，季度块 bootstrap 95% CI",
            ref("trim", f"| {t} | {T} | 10% | ", lo, start=True))
    add("INTC", "执行研究（分 regime）", "INTC 60 天", "INTC 60 天三档×五个 regime 共 15 格中 15 格为负", "到期时点 CC−LMT", ref("trim", "INTC 60 天三档×五个 regime 共 15 格中 15 格为负"))
    add("LITE", "执行研究（合格区）", "60 天 x=8–10% 不跨财报", "NVDA/MU/LITE（+1.11% ~ +1.51%，CI 下限 -1.35% ~ -0.12%），MU/LITE 的正值集中在 2025–26",
        "CC − LMT", ref("trim", "MU/LITE 的正值集中在 2025–26"))
    s, c = row_cells("strategy", "| INTC | 11.66% |")
    add("INTC", "策略文档 §4.2", "备兑 call 替代资格", f"{c[2]}；{c[3]}", "仅当保留 call 替代", s)
    for t, anc in [("NBIS", "| NBIS | 2.89% |"), ("LITE", "| LITE | 0.92% |"), ("CBRS", "| CBRS | 0.29% |")]:
        s, c = row_cells("strategy", anc)
        add(t, "策略文档 §4.2", "备兑 call 替代资格", "；".join(x for x in c[2:4] if x), "仅当保留 call 替代", s)

    # 容量
    kh = ["需要合约 20/25/30%", "30d 周度 10-30 单行权价 OI/量/上限/天数", "60d 月度 11-20 单行权价 OI/量/spread/上限/天数",
          "30–60d ±5% 区间 OI/量/上限/天数", "25% 占区间 OI", "25% 股数 ÷ 63 日股票量中位"]
    for t, anc in [("INTC", "| INTC | 1,360,958 |"), ("NBIS", "| NBIS | 170,681 |"), ("LITE", "| LITE | 17,398 |"), ("CBRS", "| CBRS | 21,196 |")]:
        s, c = row_cells("kcap", anc)
        add(t, "容量研究 T1（x=10%）", "汇总", "；".join(f"{h}：{v}" for h, v in zip(kh, c[2:8])), "单日上限 = floor(min(20% × 当日量, 10% × OI))；成交量只有 09-25 一天", s)
    for t, anc in [("INTC", "| INTC | 0.97 |"), ("NBIS", "| NBIS | 0.63 |"), ("LITE", "| LITE | 0.91 |"), ("CBRS", "| CBRS | 1.06 |")]:
        s, c = row_cells("kcap", anc)
        add(t, "容量研究 T4", "09-25 股票量 ÷ 63 日中位；全链 call 当日量；全链 call OI", " / ".join(c[1:4]), "快照当日活跃度代理", s)
    add("NBIS、LITE、CBRS", "容量研究结论", "10-30 周度 10% 虚值 OI", "TSM 131、MU 121、NBIS 157、CRWV 62、LITE 2、CBRS 0", "OI < 200", ref("kcap", "NBIS 157、CRWV 62、LITE 2、CBRS 0"))
    add("CBRS", "容量研究结论", "11-20 月度 10% 虚值价差", "9 只里有 8 只 spread/mid 在 2%–10%（CBRS 为 17%）", "", ref("kcap", "（CBRS 为 17%）"))
    add("CBRS", "容量研究结论", "半价差占现价", "0.02%（NVDA）到 0.70%（CBRS）", "60 天、10% 价外、按 bid", ref("kcap", "半价差占现价 0.02%（NVDA）到 0.70%（CBRS）"))
    for t, anc in [("LITE", "| LITE | 1020、1040 |"), ("NBIS", "| NBIS | +8% 时有 K260 |")]:
        s, c = row_cells("strategy", anc)
        add(t, "策略文档 §6.5 按合规行权价的容量", "P*=+8% 合规行权价；单日上限；减 10%；减 20%；P*=+10%", "；".join(c[1:6]), "11-20 到期，按 13F 股数", s)

    # E 报告
    add("INTC、NBIS、CBRS", "E 报告", "估值过滤器", "四只名字的估值过滤器没有统计意义：CBRS、CRWV、NBIS、INTC。", "E_valuation_methods.md §0 第 2 条", ref("evm", "**四只名字的估值过滤器没有统计意义"))
    add("CBRS", "E 报告", "进入正式回测的前提", "CBRS 在 2026-11-09 解禁完成且一致预期历史 ≥120 个交易日之前不进正式回测。", "同上", ref("evm", "CBRS 在 2026-11-09 解禁完成"))
    for t, anc in [("INTC", "| INTC | EV / NTM Sales（自建 EV） |"), ("NBIS", "| NBIS | EV / NTM Sales |"),
                   ("LITE", "| LITE | P / NTM 非 GAAP EPS |"), ("CBRS", "| CBRS | EV / NTM Sales |")]:
        s, c = row_cells("rf", anc)
        add(t, "E 报告（RF §5 摘要）", "主指标；窗口；同业；陷阱；可行性", "；".join(c[1:6]), "RF §5 表", s)
    add("INTC、NBIS、CBRS", "E 报告", "为何不做分位回测", "权重不小，但分位法对它们没有统计意义，所以 Phase B 不在它们上面做分位回测",
        "E_valuation_methods.md", ref("evm", "权重不小，但分位法对它们没有统计意义"))

    # 当前状态（STRATEGY §12.1、§12.2）
    h121 = ["IV30", "RV63", "IV/RV63", "RV20", "IV/RV20", "IV30 含财报", "IV 自身百分位", "25Δ put−call"]
    h122 = ["现价", "下一次财报", "下一次除息", "11-20 最接近 10% 虚值 call bid/现价", "现在能否用 call（现行草案口径）"]
    for t, a1, a2 in [("INTC", "| INTC | 73.3% |", "| INTC | 123.00 |"), ("NBIS", "| NBIS | 75.4% |", "| NBIS | 237.33 |"),
                      ("LITE", "| LITE | 68.4% |", "| LITE | 941.65 |"), ("CBRS", "| CBRS | 70.9% |", "| CBRS | 206.75 |")]:
        s, c = row_cells("strategy", a1)
        add(t, "策略文档 §12.1（09-25 快照）", "期权贵不贵", "；".join(f"{h} {v}" for h, v in zip(h121, c[1:9])), "单日快照", s)
        s, c = row_cells("strategy", a2)
        add(t, "策略文档 §12.2（09-25 快照）", "事件与可卖性", "；".join(f"{h} {v}" for h, v in zip(h122, c[1:6])), "单日快照", s)

    # DoltHub 面板覆盖（数据事实）
    pan = pd.read_csv(ROOT / P["panel"], usecols=["ticker", "date", "x", "target_dte"])
    for t in ["INTC", "LITE"]:
        g = pan[pan.ticker == t]
        add(t, "DoltHub 报价面板", "覆盖", f"{len(g):,} 行；{g.date.min()} → {g.date.max()}；{g.date.nunique():,} 个报价日；x ∈ {{{'、'.join(f'{v:.0%}' for v in sorted(g.x.unique()))}}}；目标期限 {'、'.join(str(int(v)) for v in sorted(g.target_dte.unique()))} 天",
            "按 x 与目标期限每日挑一张 call；只读", P["panel"], kind="计算（计数）")
    for t in ["NBIS", "CBRS"]:
        add(t, "DoltHub 报价面板", "覆盖", "无（面板不含该代码）", "", P["panel"], kind="计算（计数）")
    return pd.DataFrame(ev), st


# ====================================================================== §5 规则（转引）
RULES = [
    # (主题, key, anchor, 状态)
    ("保证金", "strategy", "8. 保证金：股票已全额持有时，IB 现金账户对备兑 call 不需额外保证金", "已核实（IB 页面，经容量研究）"),
    ("保证金", "kcap", "| IB 备兑 call 的保证金 | **已核实** |", "已核实"),
    ("期权权限", "strategy", "| IB Level 1 期权权限允许备兑 call | 已核实 | IB |", "已核实"),
    ("持股要求", "strategy", "专用 IB 子账户，只开 Level 1 期权权限，无裸卖权限", "设计值；IB 书面确认待取得"),
    ("持股要求", "strategy", "1. 股票在专用 IB 子账户，call 分配账户与持股账户相同。", "设计值"),
    ("持股要求", "strategy", "2. 股票未出借、未质押；在证券借出计划", "设计值；IB 处理方式须确认"),
    ("持股要求", "strategy", "3. 第二人签字核对库存公式：", "设计值"),
    ("持股要求", "strategy", "| 未覆盖的空头 call | 0 | 硬限额 |", "设计值（零容忍）"),
    ("合约", "strategy", "| 美股个股期权为美式行权，1 张 = 100 股 | 已核实 |", "已核实"),
    ("合约", "strategy", "| 标准月度到期为当月第三个周五，遇假日提前到周四 | 已核实 |", "已核实"),
    ("提前指派", "strategy", "| 卖出 call 的被指派风险在除息日前上升 |", "已核实（机制）"),
    ("提前指派", "strategy", "| 除息前一交易日、call 价内且时间价值小于股息 |", "设计值"),
    ("提前指派", "strategy", "6. 部分指派：已指派部分交付，其余继续锁定。提前指派：当日按同一流程处理。", "设计值"),
    ("提前指派", "rf", "P(盘中触及 K) 比 P(到期行权) 高 1.5–1.9 倍", "研究结论（价格统计）"),
    ("自动行权", "strategy", "7. OCC 对到期价内 ≥ 0.01 美元的股票期权自动行权", "已核实（IBKR 页面）"),
    ("自动行权", "strategy", "| 到期价内 ≥ $0.01 的股票期权由 OCC 自动行权", "已核实（IBKR 页面，2026-09-27 取回）"),
    ("交割", "strategy", "3. 下一交易日开盘前，按 IB 的行权、指派与到期报表核对", "设计值"),
    ("订单类型", "strategy", "1. 单腿 SELL TO OPEN 限价单，TIF = DAY", "设计值"),
    ("订单类型", "strategy", "2. 起始价 = OPRA 全国最优买卖价的中间价", "设计值"),
    ("订单类型", "strategy", "3. 每 2 分钟下调 max(1 个最小报价单位", "设计值（须确认）"),
    ("订单类型", "strategy", "| 最低成交价 | bid |", "设计值"),
    ("订单类型", "strategy", "6. 不挂无截止日的 GTC 卖单。", "设计值"),
    ("订单类型", "strategy", "- 路由 SMART；不勾选 Outside RTH", "设计值"),
    ("订单类型", "strategy", "- 提交时点：交易所收盘竞价截止前（NYSE 约 15:50、Nasdaq 约 15:55 ET", "待交易台向 IB 确认"),
    ("交易时段", "strategy", "所有时点为美东时间（ET）。新加坡时间 = ET + 12 小时", "规则"),
    ("交易时段", "strategy", "5. 避开开盘后 15 分钟与收盘前 5 分钟。", "设计值"),
    ("行情", "strategy", "研究所用 Cboe 免费快照有约 15 分钟延迟", "事实 + 设计值"),
    ("公司行为", "strategy", "- 拆股：按 OCC 规则调整", "已核实（OIC）"),
    ("公司行为", "strategy", "- 特别现金股息：OCC 仅在达到一定阈值时调整合约", "未核实"),
    ("未核实清单", "strategy", "| LOC 截止时间与撤单规则、特别股息调整阈值", "未核实"),
    ("容量闸门", "strategy", "1. 所选合约 bid > 0，且（ask − bid）/ 中间价 ≤ 10%。", "设计值（未优化）"),
    ("容量闸门", "strategy", "2. 单日可卖张数 = floor(min(Σ前一交易日成交量 × 20%", "设计值（未优化）"),
    ("容量闸门", "strategy", "3. 单一合约累计卖出 ≤ 前一日未平仓量", "设计值（未优化）"),
    ("合规", "strategy", "2. 核对股份来源与锁定：CBRS 在解禁期内", "待合规确认"),
    ("合规", "strategy", "| 解禁 | CBRS 在解禁期内；下单前须合规核对锁定协议", "待合规确认"),
    ("合规", "strategy", "3. 期权持仓未接近交易所限额；单一标的 ≥ 200 张时确认 IB 已做大额持仓申报。", "待确认"),
    ("合规", "strategy", "4. 交易所期权持仓限额与多账户合并计算；券商大额期权持仓申报。", "待合规书面确认"),
    ("合规", "strategy", "5. 基金文件（募集说明书、投资管理协议）是否授权卖出期权", "待合规书面确认"),
    ("税务", "strategy", "8. 税务：权利金与被行权的美国预扣税处理", "待税务顾问确认"),
]

CONFLICTS = [
    ("§0.1 默认不卖 call", "strategy", "**默认不卖 call。减仓用股票订单"),
    ("§0.3 第 1 条", "strategy", "1. 不以增厚收益为目的卖 call（模式 2 晋级之前）。"),
    ("§6.2 覆盖比例", "strategy", "不再使用\"每只 20–30%\"的固定比例"),
    ("§6.4 条件③", "strategy", "| ③ 不是 INTC | INTC 一律用股票订单"),
    ("§6.4 条件⑤", "strategy", "| ⑤ 名字 | NVDA；MU"),
    ("§8 禁止（名字）", "strategy", "| 对 TSM、LITE、CRWV、NBIS、CBRS、HBM 用 call |"),
    ("§8 禁止（期限）", "strategy", "| 用约 30 天或周度到期的 call |"),
    ("§8 禁止（买回）", "strategy", "| 挂任何以卖出价或 K 为参照的自动买回单"),
]


def build_rules() -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = []
    for topic, key, anc, status in RULES:
        n = line_no(key, anc)
        txt = lines(key)[n - 1].strip()
        if txt.startswith("|"):
            txt = "；".join(c.strip() for c in txt.strip("|").split("|") if c.strip() and c.strip() != "—")
        rows.append({"topic": topic, "quote": txt, "status": status, "source": f"{P[key]}:{n}"})
    conf = []
    for lab, key, anc in CONFLICTS:
        n = line_no(key, anc)
        txt = lines(key)[n - 1].strip()
        if txt.startswith("|"):
            txt = "；".join(c.strip() for c in txt.strip("|").split("|") if c.strip())
        conf.append({"clause": lab, "quote": txt, "source": f"{P[key]}:{n}"})
    return pd.DataFrame(rows), pd.DataFrame(conf)


# ====================================================================== FACTS.md
def short(s: str, n: int = 150, tail: int = 0) -> str:
    s = re.sub(r"\s+", " ", str(s)).replace("|", "/")
    if len(s) <= n:
        return s
    if tail:
        return s[: n - tail - 1] + "…" + s[-tail:]
    return s[: n - 1] + "…"


def cbrs_tranches() -> list[tuple[str, str, float]]:
    """从 424B4 解禁表（第 189–190 页摘录）读出各批“up to (approximately) X million shares”。

    返回 [(past|future, 标签, 百万股)]；Q1 批次取首日触发已满足的数（未满足时的 30.2 百万股不计入）。
    """
    txt = (ROOT / "data/cc_overvalued/raw/sec/CBRS_424B4_lockup.txt").read_text(encoding="utf-8")
    i = txt.find("Earliest Date Available for Sale in the Public Market")
    j = txt.find("The earlier of (i) 6:00 a.m. Eastern Time on the second", i)
    seg = re.sub(r"\s+", " ", txt[i:j])
    labels = [("First Trading Day”)", "past", "首个交易日（05-14）"),
              ("(the “Second Trading Day Release Trigger”)", "past", "第二个交易日（首日收盘超过发行价 133% 时）"),
              ("quarter ended March 31, 2026. If the Second Trading Day Release Trigger was satisfied", "past", "Q1 财报后第 2 个交易日（触发已满足）"),
              ("quarter ending June 30, 2026", "past", "Q2 财报后第 2 个交易日"),
              ("August 19, 2026", "past", "08-19"), ("September 2, 2026", "past", "09-02"),
              ("September 16, 2026", "past", "09-16"), ("September 30, 2026", "future", "09-30"),
              ("October 14, 2026", "future", "10-14"), ("October 28, 2026", "future", "10-28")]
    out = []
    for anc, kind, lab in labels:
        k = seg.find(anc)
        assert k >= 0, anc
        m = re.search(r"(?i)aggregate of up to (?:approximately )?([\d.]+) million shares", seg[k:])
        assert m, anc
        out.append((kind, lab, float(m.group(1))))
    return out


def write_md(hold, hmeta, exps, sprs, ssum, ometa, cal, einfo, prior, st, rules, conf, ext, lock, hol_src):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    secman = json.loads((ROOT / P["secman"]).read_text(encoding="utf-8"))
    L = []
    a = L.append
    a("# 四只高估名字（INTC、NBIS、LITE、CBRS）备兑 call 执行事实")
    a("")
    a(f"生成：`src/cc_overvalued/options/build_facts.py`（{now}）。外部原文由 `src/cc_overvalued/options/fetch_facts_sources.py` 取回。")
    a("本文件只整理事实与已有证据，供策略文档引用。它不判断该不该卖，也不选合约。")
    a("")
    a("## 0. 口径与标注")
    a("")
    a("- 标注：【事实】来自数据文件、公司申报或交易所页面；【转引】原样摘自已有研究；【计算】本脚本从事实算出；【推论】由事实推出，需要人复核；【假设】口径选择。")
    a(f"- 价格日：{PRICE_DATE} 收盘（`{P['close']}`）。期权链：Cboe 延迟报价，2026-09-27 抓取，对应 09-25 收盘（`data/options/chains/<T>_2026-09-27.parquet`，冻结输入，只读）。")
    a(f"- 天数：到期天数从 {TRADE_DATE}（下单日口径，同容量研究）算日历日；ATM IV 的期限口径同 `iv_analytics`（从 {QUOTE_DATE} 算）。")
    a(f"- 【假设】候选到期窗口按任务的统一定义：到期日距 {PRICE_D} 为 {WINDOW_1_2M[0]}–{WINDOW_1_2M[1]} 个日历日（含两端），与 `select_calls.py` 的 DTE_MIN、DTE_MAX 一致。表中“距 09-28”的天数只用于下单日口径。")
    a("- 出处写法：`文件:行号`。CSV 行号含表头（表头为第 1 行）。外部原文写 URL 与取回时间（UTC），原文存档在 `data/cc_overvalued/raw/`。")
    a("- 持股是 13F 季末（06-30）数字。执行时一律取执行账户实时持仓（STRATEGY §6.1“执行口径”）。13F 申报主体是否就是执行账户，仍待用户确认（CLAUDE.md §2 第 1 条）。")
    a("")

    # §1
    a("## 1. 持股与覆盖")
    a("")
    a(f"【事实】13F 申报总市值（06-30）= {hmeta['total_13f']:,.0f} 美元（`{P['13f']}` value 列 {hmeta['n13f']} 行合计）。")
    a("【计算】股数 = floor(13F 股数 × 覆盖比例)；张数 = floor(股数 ÷ 100)；名义金额 = 张数 × 100 × 09-25 收盘。零头股不卖 call。")
    a("")
    rows = []
    for t in TICKERS:
        g = hold[hold.ticker == t]
        r20, r30 = g[g.cover_pct == 0.2].iloc[0], g[g.cover_pct == 0.3].iloc[0]
        rows.append([t, fmt_int(r20.shares_13f), pct(r20.pct_of_13f_total_0630), f"{r20['close_2026-09-25']:.2f}",
                     f"{fmt_int(r20.shares_target)} / {fmt_int(r20.contracts)} / {r20.notional_covered_usd_0925:,.0f} / {pct(r20.notional_pct_of_13f_total_0630, 3)}",
                     f"{fmt_int(r30.shares_target)} / {fmt_int(r30.contracts)} / {r30.notional_covered_usd_0925:,.0f} / {pct(r30.notional_pct_of_13f_total_0630, 3)}",
                     f"{r20.src_shares}；{r20.src_close}"])
    for cp, lab in [(0.2, "20%"), (0.3, "30%")]:
        g = hold[hold.cover_pct == cp]
        if cp == 0.2:
            s20 = g
        else:
            s30 = g
    rows.append(["四只合计", fmt_int(s20.shares_13f.sum()), pct(s20.pct_of_13f_total_0630.sum()), "",
                 f"{fmt_int(s20.shares_target.sum())} / {fmt_int(s20.contracts.sum())} / {s20.notional_covered_usd_0925.sum():,.0f} / {pct(s20.notional_pct_of_13f_total_0630.sum(), 3)}",
                 f"{fmt_int(s30.shares_target.sum())} / {fmt_int(s30.contracts.sum())} / {s30.notional_covered_usd_0925.sum():,.0f} / {pct(s30.notional_pct_of_13f_total_0630.sum(), 3)}", "【计算】"])
    a(md_table(["名字", "13F 股数", "占 13F 申报总市值（06-30）", "09-25 收盘", "覆盖 20%：股数 / 张数 / 名义金额（美元）/ 占 13F 总市值", "覆盖 30%：同左", "出处"], rows))
    a("")
    a("- 【事实】“占 13F 申报总市值”列是 `portfolio_weights.csv` 的 pct_of_fund，与 value ÷ 合计一致："
      + "、".join(f"{t} {hmeta['pct_check'][t]:.4%}" for t in TICKERS) + "。")
    chk = []
    for t in TICKERS:
        src, c = row_cells("kcap", f"| {t} | {fmt_int(hold[hold.ticker == t].shares_13f.iloc[0])} |")
        k = [x.strip() for x in c[2].split("/")]
        mine = [fmt_int(hold[(hold.ticker == t) & (hold.cover_pct == cp)].contracts.iloc[0]) for cp in COVERS]
        chk.append(f"{t} {k[0]} / {k[2]}（{src}）" + ("" if [k[0], k[2]] == mine else "【不一致】"))
    a("- 【计算】核对：张数与容量研究 T1 的“需要合约 20% / 30%”一致：" + "；".join(chk) + "。")
    a("- 【假设】名义金额的分子用 09-25 价格，分母用 06-30 的 13F 总市值，两个日期不同，只作量级。")
    a("- 明细：`research/cc_overvalued/facts_holdings.csv`。")
    a("")

    # §2
    a("## 2. 期权市场（09-25 收盘链）")
    a("")
    wk = [t for t in TICKERS if (exps[(exps.ticker == t)].type == "周度（周五）").any()]
    nf = {t: sorted(set(exps[(exps.ticker == t) & exps.type.str.startswith("其他")].weekday)) for t in TICKERS}
    nf_txt = "；".join(f"{t} 另有{'、'.join(v)}到期" for t, v in nf.items() if v) or "没有非周五到期"
    a(f"【事实】四只都有上市期权。有周五周度到期的：{'、'.join(wk)}。{nf_txt}。各链行数与快照现价如下。")
    a("")
    rr = []
    for t in TICKERS:
        e = exps[exps.ticker == t]
        near = e[(e.dte_cal_from_0928 >= 0) & (e.dte_cal_from_0925 <= WINDOW_1_2M[1])]
        win = e[e.in_1_2m_window]
        f = lambda m: "、".join(x[5:] for x in near[m].expiry) or "无"
        rr.append([t, f"{ometa[t]['rows']:,}", f"{ometa[t]['spot_quote']:.2f}", ometa[t]["quote_time"], ometa[t]["sha256"][:16],
                   str(len(e)), f(near.type == "标准月度"), f(near.type == "周度（周五）"),
                   f(~near.type.isin(["标准月度", "周度（周五）"])),
                   "、".join(f"{x[5:]}（{'月度' if y == '标准月度' else '周度'}）" for x, y in zip(win.expiry, win.type))])
    a(md_table(["名字", "链行数", "快照现价", "quote_time", "链文件 sha256 前 16 位", "到期日总数", f"距 09-25 {WINDOW_1_2M[1]} 天内：标准月度", f"距 09-25 {WINDOW_1_2M[1]} 天内：周五周度",
                f"距 09-25 {WINDOW_1_2M[1]} 天内：非周五", f"候选窗口（距 09-25 {WINDOW_1_2M[0]}–{WINDOW_1_2M[1]} 天）"], rr))
    a("")
    a("来源：`data/options/chains/<T>_2026-09-27.parquet`，本节表格都由该文件按 ticker、expiry 汇总。")
    a("")
    a("### 2.1 各到期日的总未平仓量与成交量（到 2026-12-18）")
    a("")
    t4 = prior[prior.study == "容量研究 T4"]
    a("【事实】单位：张。格式“OI / 当日成交量”，call 与 put 合计。当日成交量只有 09-25 一天。容量研究记录该日股票量与 63 日中位之比："
      + "、".join(f"{r.ticker} {r.value.split(' / ')[0]}" for r in t4.itertuples()) + f"（{t4.source.iloc[0].rsplit(':', 1)[0]}，第 {'、'.join(x.rsplit(':', 1)[1] for x in t4.source)} 行）。")
    a("")
    sub = exps[exps.expiry <= "2026-12-18"]
    allx = sorted(sub.expiry.unique())
    rr = []
    for e in allx:
        ed = date.fromisoformat(e)
        row = [f"{e}（{WD[ed.weekday()]}，{(ed - TRADE_DATE).days} 天）", exp_type(ed, {})
               if exp_type(ed, {}) != "标准月度" else "标准月度"]
        for t in TICKERS:
            g = sub[(sub.ticker == t) & (sub.expiry == e)]
            row.append(f"{fmt_int(g.total_oi.iloc[0])} / {fmt_int(g.total_volume.iloc[0])}" if len(g) else "未上市")
        rr.append(row)
    a(md_table(["到期（距 09-28）", "类型"] + TICKERS, rr))
    a("")
    a("### 2.2 ATM IV（按到期日）")
    a("")
    a("【计算】与 `src/data_providers/iv_analytics.py` 同口径：取离快照现价最近的行权价，call 与 put 的 Cboe IV（>0）取均值。30、60 天常数期限值转引 `data/options/iv_summary_2026-09-27.csv`。")
    a("")
    ivs = pd.read_csv(ROOT / P["ivsum"])
    rr = []
    for t in TICKERS:
        e = exps[(exps.ticker == t) & (exps.expiry <= "2026-12-18")]
        pick = {x: v for x, v in zip(e.expiry, e.atm_iv)}
        r = ivs[ivs.ticker == t].iloc[0]
        rr.append([t] + [pct(pick.get(x, np.nan), 1) if x in pick else "未上市" for x in ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06", "2026-11-20", "2026-12-18"]]
                  + [pct(r.atm_iv_30d, 1), pct(r.atm_iv_60d, 1), f"{P['ivsum']}:{line_no('ivsum', t + ',', start=True)}"])
    a(md_table(["名字", "10-16", "10-23", "10-30", "11-06", "11-20", "12-18", "30 天（转引）", "60 天（转引）", "30/60 天出处"], rr))
    a("")
    a("### 2.3 价差水平（近月 10-16、次月 11-20，以及窗口内周度）")
    a("")
    a("【计算】价差 = (ask − bid) ÷ 中间价。目标虚值 x 按 09-25 收盘取最近的挂牌行权价（与容量研究同口径）。“0–20% 中位”是 K/S 在 [1.00, 1.20] 且 bid > 0 的全部 call 的中位。")
    a("")
    rr = []
    for t in TICKERS:
        for e in ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06", "2026-11-20", "2026-12-18"]:
            g = sprs[(sprs.ticker == t) & (sprs.expiry == e)]
            s = ssum[(ssum.ticker == t) & (ssum.expiry == e)]
            if not len(g):
                continue
            cells = []
            for x in X_TARGETS:
                r = g[np.isclose(g.x_target, x)].iloc[0]
                cells.append(f"{pct(r.spread_pct_mid, 0)}（K{r.strike:g}）")
            rr.append([t, f"{e[5:]} {s.label.iloc[0]}"] + cells +
                      [pct(s.median_spread_pct_mid_0_20.iloc[0], 1), fmt_int(s.call_oi_0_20.iloc[0]), fmt_int(s.call_volume_0_20.iloc[0])])
    a(md_table(["名字", "到期", "x≈0%", "x≈5%", "x≈10%", "x≈15%", "x≈20%", "0–20% 中位价差", "0–20% call OI", "0–20% call 量"], rr))
    a("")
    a("- 【转引】现行草案的价差闸门是 (ask − bid) ÷ 中间价 ≤ 10%（" + ref("strategy", "1. 所选合约 bid > 0，且（ask − bid）/ 中间价 ≤ 10%。") + "）。")
    a("- 明细（含 bid、ask、OI、量、IV、delta）：`facts_option_spreads.csv`；每个到期的汇总：`facts_option_expiries.csv`。")
    a("")
    a("### 2.4 覆盖张数相对未平仓量")
    a("")
    a("【计算】覆盖张数 ÷ 该到期 0–20% 虚值 call 的合计 OI。只是量级；闸门按签字行权价单独计算。")
    a("")
    rr = []
    for t in TICKERS:
        k20 = int(hold[(hold.ticker == t) & (hold.cover_pct == 0.2)].contracts.iloc[0])
        k30 = int(hold[(hold.ticker == t) & (hold.cover_pct == 0.3)].contracts.iloc[0])
        row = [t, f"{k20:,} / {k30:,}"]
        for e in ["2026-10-23", "2026-10-30", "2026-11-06", "2026-11-20"]:
            s = ssum[(ssum.ticker == t) & (ssum.expiry == e)]
            oi = float(s.call_oi_0_20.iloc[0]) if len(s) else np.nan
            row.append(f"{fmt_int(oi)}；{pct(k20 / oi, 1)} / {pct(k30 / oi, 1)}" if oi and oi > 0 else "无 OI")
        rr.append(row)
    a(md_table(["名字", "张数 20% / 30%", "10-23：OI；20% / 30%", "10-30：同左", "11-06：同左", "11-20：同左"], rr))
    a("")

    # §3
    a("## 3. 日历")
    a("")
    a("### 3.1 下一次财报（四只均为估算）")
    a("")
    rr = []
    for t in TICKERS:
        ei = einfo[t]
        rr.append([t, f"{ei['date']}（{WD[ei['date'].weekday()]}）{ei['timing']}", str(ei["react"]),
                   ei["source"], f"{ei['prior']} + 364 = {ei['prior364']}" if ei["prior"] else f"无（上市后 {ei['n_hist']} 次）",
                   "、".join(str(d) for d in ei["same_season"]) or "无", f"{P['earn']}:{ei['line']}"])
    a(md_table(["名字", "估算日与时段", "反应日", "CSV 标注", "去年同季 + 364 天", "此前同季公布日", "出处"], rr))
    a("")
    for t, anc in [("LITE", "| LITE | 941.65 |"), ("CBRS", "| CBRS | 206.75 |")]:
        s, c = row_cells("strategy", anc)
        a(f"- 【转引】{t} 备选日期：“{c[2]}”（{s}）。")
    a(f"- 【转引】CBRS 财报日在 D 报告中标为“11-10 估算（疑与解禁日混淆）”（{ref('rf', '| CBRS | 2 | 15.7% |')}）。")
    a(f"- 【转引】STRATEGY 要求 10 月第一周按公司公告复核估算日（{ref('strategy', '估算的财报日期须在 10 月第一周按公司公告复核')}）。本任务没有检索公司 IR 页面，截至 09-28 未核到任何一家公告。")
    a("")
    a("【计算】到期窗口是否含下一次财报反应日（按估算日；AMC 的反应日为次一交易日）。括号内是反应日到到期日的日历天数，负数表示财报在到期后。STRATEGY §6.4 条件②把“估计日期落在到期日前后 7 天内”也算跨财报。")
    a("")
    hol = {}
    rr = []
    for t in TICKERS:
        row = [t]
        for e in ["2026-10-16", "2026-10-23", "2026-10-30", "2026-11-06", "2026-11-20", "2026-12-18"]:
            ed = date.fromisoformat(e)
            gap = (ed - einfo[t]["react"]).days
            row.append(f"{'含' if gap >= 0 else '不含'}（{gap:+d}）")
        rr.append(row)
    a(md_table(["名字", "10-16", "10-23", "10-30", "11-06", "11-20", "12-18"], rr))
    a("")
    a("### 3.2 其他事件（2026-09-28 至 2026-12-31）")
    a("")
    c2 = cal[(cal.date >= "2026-09-28") & (cal.date <= "2026-12-31") & ~cal.event.str.startswith("下一次财报")]
    a(md_table(["日期", "对象", "事件", "状态", "出处"], [[r.date, r.ticker, r.event, r.status, short(r.source, 120)] for r in c2.itertuples()]))
    a("")
    a("- 【事实】除息：四只都没有派息安排，期权窗口内没有除息日。原文（SEC EDGAR）：")
    for r in ext[ext.topic == "分红"].itertuples():
        a(f"  - {r.ticker}，{r.locator}：“{short(r.quote, 400, 190)}”（{r.url}，取回 {r.retrieved_at_utc}）")
    a(f"  - 本地数据：`{P['div']}` 只有 INTC 的历史除息，没有 NBIS、LITE、CBRS。")
    f1 = ref("strategy", "| 10-27~28 | FOMC |")
    f2 = ref("strategy", "| 12-08~09 | FOMC |")
    a(f"- 【计算】核对：2026 年两次 FOMC 与 STRATEGY §12.4 一致（{f1}；{f2}）。")
    a(f"- 【事实】半日交易日合格期权 13:15 ET 收盘（NYSE 页面脚注）。STRATEGY 附录 F 的期权单撤单时点 12:55 是设计值（{ref('strategy', '半日交易日（2026-11-27、2026-12-24）13:00 ET 收盘：期权单撤单时点改为 12:55')}）。")
    dv = pd.read_csv(ROOT / P["div"])
    lastd = dv[dv.ticker == "INTC"].iloc[-1]
    q8k = ext.loc[ext.id == "intc_last_div"].iloc[0].quote
    assert "Aug. 7, 2024" in q8k and "Sept. 1, 2024" in q8k and "$0.125" in q8k
    a(f"- 【事实】INTC 核实结果：8-K 写的是“Suspending dividend starting in the fourth quarter of 2024”。最后一次除息日 {lastd.ex_date}，每股 {lastd.div_raw:g} 美元（{P['div']}:{line_no('div', 'INTC,' + lastd.ex_date + ',', start=True)}；8-K 原文：{q8k}）。")
    a("- 【推论】任务文字“自 2024 年底暂停”方向对；准确说法是 2024 年第四季度起不再派息，最后一次派息在 2024 年 9 月。")
    a(f"- 2027 年的休市、半日交易、FOMC 与标准到期见 `facts_calendar.csv`。假日来源：{hol_src}。")
    a("")

    # §4
    a("## 4. 已有研究中与四只相关的结论（只转引）")
    a("")
    a("【转引】数字原样摘自已有文件，口径写在“口径”列。没有新算。Phase A 表从 CSV 逐格读取。")
    a("")
    a("### 4.1 覆盖范围")
    a("")
    a(md_table(["研究", "INTC", "NBIS", "LITE", "CBRS"], [
        ["Phase A 价格统计（2015 起）", "有", "有（2024-10 上市，单一路径）", "有", "无可用样本（2026-05 上市）"],
        ["B-1 真实 bid 回测（DoltHub）", "有", "无", "有", "无"],
        ["B-2 预注册检验", "有（0/4）", "无", "无", "无"],
        ["执行研究（CC 对 GTD）", "有", "无", "有", "无"],
        ["容量研究（09-25 快照）", "有", "有", "有", "有"],
        ["E 估值报告", "分位法无统计意义", "分位法无统计意义", "可做（有效样本约 15 个月）", "分位法无统计意义"],
    ]))
    a("")
    a(f"出处：{ref('rf', '| 标的 | NVDA、GOOGL、TSM、MU、INTC')}；{ref('strategy', 'TSM 2021 年后、三只新股与 HBM 没有历史期权数据')}；{ref('evm', '**四只名字的估值过滤器没有统计意义')}；LITE“有效样本约 15 个月”见 {ref('evm', '- **LITE**：有效样本约 15 个月')}；执行研究覆盖 INTC、LITE 见 {ref('trim', '| INTC | 30 | 10% | 1185 |')}、{ref('trim', '| LITE | 30 | 10% | 1088 |')}。")
    a("")
    pa = prior[prior.study == "Phase A 盈亏平衡"]
    a("### 4.2 Phase A 盈亏平衡（x=10%）")
    a("")
    a("【转引】口径：" + pa.basis.iloc[0] + "。BE/BS 判据：≤1.0 可达，1.0–1.5 待检验，>1.5 不可达。")
    a("")
    cols = ["起点数", "被行权概率", "R0 BE（cc，非重叠）", "R0 BE（删失，非重叠）", "R1 BE（cc）", "R1 BE（删失）",
            "BS(RV63) 参考权利金", "一年内回到 K（cc）", "一年内回到 K（KM）", "可达性（cc）", "可达性（删失）"]
    rr = []
    for t in ["INTC", "NBIS", "LITE"]:
        for T in (21, 42):
            g = pa[(pa.ticker == t) & pa.metric.str.startswith(f"T={T} ")]
            v = {m.split(" ", 1)[1]: x for m, x in zip(g.metric, g.value)}
            rr.append([t, T] + [v.get(c, "无") for c in cols] + [g.source.iloc[0]])
    a(md_table(["名字", "T"] + cols + ["出处"], rr))
    a("")
    for r in pa[(pa.ticker == "CBRS") & ~pa.metric.isin(["分级"])].itertuples():
        a(f"- 【转引】CBRS {r.metric}：{r.value}（{r.source}）。")
    for r in pa[pa.metric.isin(["分级", "样本性质"])].itertuples():
        a(f"- 【转引】{r.ticker}：{r.value}（{r.source}）。")
    a("")
    for k, study in enumerate([x for x in prior.study.unique() if x != "Phase A 盈亏平衡"], 3):
        g = prior[prior.study == study]
        a(f"### 4.{k} {study}")
        a("")
        same = g.basis.nunique() == 1 and g.basis.iloc[0] not in ("", "同上")
        if same:
            a(f"口径：{g.basis.iloc[0]}。")
            a("")
            a(md_table(["名字", "指标", "数值", "出处"],
                       [[r.ticker, short(r.metric, 60), short(r.value, 300), r.source] for r in g.itertuples()]))
        else:
            a(md_table(["名字", "指标", "数值", "口径", "出处"],
                       [[r.ticker, short(r.metric, 60), short(r.value, 300), short(r.basis, 120), r.source] for r in g.itertuples()]))
        a("")

    # §5
    a("## 5. IB 与 OCC 相关规则（转引 STRATEGY v5.1 与容量研究）")
    a("")
    a("【转引】原文整行摘出。“状态”列沿用原文的核实标注。现行草案的规则是为“减仓执行”写的；用于本任务前要逐条再确认。")
    a("")
    a(md_table(["主题", "原文", "状态", "出处"], [[r.topic, short(r.quote, 260), r.status, r.source] for r in rules.itertuples()]))
    a("")
    a("补充的外部原文：")
    a("")
    for qid in ["nyse_early_thx", "nyse_early_xmas", "nyse_core", "finra_2360_std", "finra_2360_conv"]:
        q = ext.loc[ext.id == qid].iloc[0]
        a(f"- 【事实】{q.locator}：“{short(q.quote, 300, 130)}”（{q.url}，取回 {q.retrieved_at_utc}）")
    full = "、".join(f"{t} {int(hold[hold.ticker == t].shares_13f.iloc[0]) // 100:,}" for t in TICKERS)
    assert "25,000 option contracts" in ext.loc[ext.id == "finra_2360_conv"].iloc[0].quote
    a(f"- 【推论】四只全部持股能覆盖的张数（{full}，即 13F 股数 ÷ 100 取整）远低于 FINRA 常规期权的最低一档 25,000 张。FINRA 对标准期权引用交易所限额；交易所对这四只的具体档位本任务未核实。")
    a("")
    a("### 5.1 CBRS 的期权交易限制")
    a("")
    a("- 【事实】锁定协议表格明文禁止锁定人“sell any option or contract to purchase”，即卖出 call（见 §6）。")
    a("- 【事实】例外 (vii)：在本次发行中买入、或发行结束后在公开市场买入的股份不受锁定。定向配售股份也不受锁定。")
    first_cbrs = pd.read_csv(ROOT / P["close"], index_col=0)["CBRS"].dropna().index[0]
    a(f"- 【事实】13F 只显示 06-30 持有 {fmt_int(hold[hold.ticker == 'CBRS'].shares_13f.iloc[0])} 股。CBRS 首个收盘日是 {first_cbrs}（`{P['close']}`）。")
    a("- 【推论】03-31 季末 CBRS 尚未上市，那一季的 13F 不会列出上市前股份，所以用 13F 前后对比也分不出股份来源。")
    a("- 【推论】若这些股份是 IPO 配售或二级市场买入，锁定协议不限制卖 call；若是上市前股份，锁定期内（到 11-09 或 Q3 财报后第 2 个交易日，取较早者）不能卖 call。须合规按股份来源确认（STRATEGY §11.6 第 2 条）。")
    a(f"- 【事实】09-25 链显示 CBRS 期权已上市，最远到期 {exps[exps.ticker == 'CBRS'].expiry.max()}。本任务没有找到交易所对 CBRS 期权的其他限制公告（未系统检索）。")
    a("")

    # §6
    a("## 6. CBRS 424B4 解禁条款核对")
    a("")
    rec = secman["files"]["CBRS_424B4_cerebras-424b4.htm"]
    a(f"【事实】原文：{rec['url']}，取回 {rec.get('retrieved_at_utc', '')}（UTC），sha256 `{rec['sha256'][:16]}…`。解禁条款所在页（第 14、71、72、82、189–194、201–205 页）存为 `data/cc_overvalued/raw/sec/CBRS_424B4_lockup.txt`。锁定协议表格与 10-Q 摘录存为 `CBRS_lockup_supporting.txt`。")
    a("")
    a(md_table(["核对项", "§12.4 写法", "SEC 原文位置", "计算", "结果"],
               [[r.item, short(r.strategy_12_4, 90) + (f"（{r.strategy_line}）" if isinstance(r.strategy_line, str) and r.strategy_line else ""),
                 r.sec_locator, short(r.computed if isinstance(r.computed, str) else "", 160), r.result] for r in lock.itertuples()]))
    a("")
    qq = dict(zip(ext.id, ext.quote))
    for sub, qid in [("8.9% of the Eligible Securities", "cbrs_pct89"), ("19.4 million", "cbrs_sep30"), ("19.4 million", "cbrs_oct14"),
                     ("19.4 million", "cbrs_oct28"), ("36.4 million", "cbrs_q2"), ("14.6 million", "cbrs_aug19"),
                     ("14.6 million", "cbrs_sep02"), ("14.6 million", "cbrs_sep16"), ("171.1 million", "cbrs_total171"),
                     ("171.1 million", "cbrs_10q_171"), ("May 13, 2026", "cbrs_prospectus_date"),
                     ("180 days (including such 180th day)", "cbrs_form_period"), ("180 days after the date of this prospectus", "cbrs_end")]:
        assert sub in qq[qid], (sub, qid)
    a("要点：")
    a("- 【事实】09-30、10-14、10-28 三批日期与“各约 1,940 万股”与招股书一致。约 8.2% 是按 10-Q 封面总股本 237,564,041 折算，招股书本身写的是“8.9% of the Eligible Securities”，分母不同。")
    a("- 【事实】锁定期结束：招股书写“180 days after the date of this prospectus”，招股书日期 2026-05-13；锁定协议表格写“180 days (including such 180th day)”。")
    a("- 【推论】第 180 天是 2026-11-09（周一），锁定期含这一天，11-10 起可卖。§12.4 的 11-10 与此一致；E 报告写的 11-09 是锁定期最后一天。承销协议日期按与招股书同日推算，表格来自 S-1/A 草案，均需合规确认。")
    tr = cbrs_tranches()
    past = [x for x in tr if x[0] != "future"]
    fut = [x for x in tr if x[0] == "future"]
    s_past, s_fut = sum(x[2] for x in past), sum(x[2] for x in fut)
    assert abs(s_past + s_fut - 171.1) < 0.05, (s_past, s_fut)
    a("- 【事实】§12.4 没有列已过去的批次（424B4 第 189–190 页，`data/cc_overvalued/raw/sec/CBRS_424B4_lockup.txt`）："
      + "；".join(f"{lab}：约 {v * 100:,.0f} 万股" for _, lab, v in past)
      + "。Q1 那一批在首日触发条件未满足时为约 3,020 万股（含非高管员工）；本地收盘显示触发已满足（见上表）。")
    a(f"- 【计算】已过批次合计约 {s_past:.1f} 百万股，加上 09-30、10-14、10-28 三批约 {s_fut:.1f} 百万股，共约 {s_past + s_fut:.1f} 百万股，"
      "与招股书和 10-Q 的“up to approximately 171.1 million shares”一致。")
    a("")

    # §7
    a("## 7. 与现行策略草案冲突的条款（事实，不裁决）")
    a("")
    a("【事实】用户 2026-09-28 决定对四只卖备兑 call。STRATEGY v5.1 是未签字草案，下列条款与该决定直接冲突。改不改由策略文档作者按用户决定处理。")
    a("")
    a(md_table(["条款", "原文", "出处"], [[r.clause, short(r.quote, 220), r.source] for r in conf.itertuples()]))
    a("")

    # §8
    a("## 8. 未核实与待确认")
    a("")
    a("1. 四只下一次财报日都是估算。10 月第一周须按公司公告复核（STRATEGY §0.2）。")
    a("2. CBRS 股份来源：决定锁定期内能否卖 call。须合规确认。")
    a("3. CBRS 锁定期结束日：按招股书日期推算为锁定期含 11-09、11-10 起可卖；承销协议签署日与最终版锁定协议未公开检索到。")
    a("4. 交易所对四只标准期权的持仓限额档位；IB 大额持仓申报门槛（STRATEGY §11.6 第 3 条写 ≥ 200 张确认）。")
    a("5. STRATEGY 附录 F.9 列为未核实的项目：LOC 截止时间与撤单规则、特别股息调整阈值、IB 是否拒绝造成 call 失去覆盖的股票卖单。")
    a("6. 13F 申报主体是否就是执行账户；13F 权重与用户“最大 30%”描述的冲突（CLAUDE.md §2）。")
    a("7. 期权成交量只有 09-25 一天，没有历史中位（容量研究局限）。")
    a("")
    a("## 9. 复算")
    a("")
    a("```")
    a("PY=\"/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore\"")
    a("$PY src/cc_overvalued/options/fetch_facts_sources.py   # 外部原文；已存档的文件不重取")
    a("$PY src/cc_overvalued/options/build_facts.py           # 本文件与 facts_*.csv")
    a("```")
    a("")
    a("SEC 请求的 User-Agent 含联系邮箱，邮箱只从 `config/sec_contact.local` 读取，不写入任何输出；清单里记为 redacted。")
    (OUT / "FACTS.md").write_text("\n".join(L) + "\n", encoding="utf-8")


# ====================================================================== main
def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ext = pd.read_csv(ROOT / P["ext"])
    lock = pd.read_csv(ROOT / P["lock"])
    hol, hol_src = nyse_holidays(ext)
    hold, hmeta = build_holdings()
    spot_close = {t: float(hold[hold.ticker == t]["close_2026-09-25"].iloc[0]) for t in TICKERS}
    exps, sprs, ssum, ometa = build_options(hol, spot_close)
    cal, einfo = build_calendar(hol, hol_src, ext, lock)
    prior, st = build_prior()
    rules, conf = build_rules()
    hold.to_csv(OUT / "facts_holdings.csv", index=False)
    exps.to_csv(OUT / "facts_option_expiries.csv", index=False)
    sprs.merge(ssum, on=["ticker", "expiry", "label", "dte_cal_from_0928"], how="left").to_csv(OUT / "facts_option_spreads.csv", index=False)
    cal.to_csv(OUT / "facts_calendar.csv", index=False)
    prior.to_csv(OUT / "facts_prior_evidence.csv", index=False)
    pd.concat([rules.assign(kind="rule"), conf.rename(columns={"clause": "topic"}).assign(kind="conflict", status="与用户决定冲突")]).to_csv(OUT / "facts_rules.csv", index=False)
    write_md(hold, hmeta, exps, sprs, ssum, ometa, cal, einfo, prior, st, rules, conf, ext, lock, hol_src)
    print("写出：", ", ".join(p.name for p in sorted(OUT.glob("facts_*.csv"))), "FACTS.md")


if __name__ == "__main__":
    main()
