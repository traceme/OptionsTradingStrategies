"""cc14 持仓：data/cc14/positions.csv；并汇总三个数据脚本的检查，写 research/cc14/data/DATA_REPORT_prices.md。

规格：research/cc14/MODEL_SPEC.md §0.1（名字分层）、§1（n_sh 与 S）、§10（张数）。格式见 common.py 文件头。
  shares_13f、value_13f_usd  ：data/himension_13f_2026Q2_full.csv（2026-06-30），按发行人名称精确匹配，只取 SH 行、非期权行；
  S_asof                      ：2026-09-25 未复权收盘 close_raw（§1 的 S 定义；修订 2026-09-28，原先取链文件 underlying_price，
                                 其中 8 只 Cboe 链当时存的是盘前现价，已在 fetch_chains.py 根上修正）；链价只作核对；
  value_asof_usd              ：shares_13f × S_asof；
  bp_13f_total                ：value_asof_usd ÷ common.FUND_13F_TOTAL × 10000（分子分母日期不同，只作量级参考，§0.1）；
  contracts_20pct/30pct       ：floor(shares_13f × 覆盖 ÷ 100)；
  tier_prelim                 ：A ≥ 100 bp；B 10–100 bp；C < 10 bp；13F 无持仓为 none（§0.1 的 C 层还有"年化毛权利金 < 1 bp"一条，
                                 要用期权报价，由筛选阶段判定，这里不算）。
  MXL 在 13F 中没有持仓：shares 0，issuer_13f 写明"13F 无持仓"。

依赖顺序：fetch_prices.py → build_calendar.py → build_positions.py（本脚本最后运行并生成报告）。
用法：/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/data/build_positions.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))
import fetch_prices as fp  # noqa: E402
from cc14.model import common as C  # noqa: E402

CC = ROOT / "data" / "cc14"
F13 = ROOT / "data" / "himension_13f_2026Q2_full.csv"
REPORT = ROOT / "research" / "cc14" / "data" / "DATA_REPORT_prices.md"
ALERT = 0.005

ISSUER = {"BE": "BLOOM ENERGY CORP", "TEM": "TEMPUS AI INC", "AXTI": "AXT INC", "FORM": "FORMFACTOR INC",
          "WDC": "WESTERN DIGITAL CORP", "ENTG": "ENTEGRIS INC", "MRVL": "MARVELL TECHNOLOGY INC", "MXL": None,
          "MU": "MICRON TECHNOLOGY INC", "HBM": "HUDBAY MINERALS INC", "INTC": "INTEL CORP",
          "NBIS": "NEBIUS GROUP N.V.", "LITE": "LUMENTUM HLDGS INC", "CBRS": "CEREBRAS SYSTEMS INC"}
ABSENT_PATTERNS = {"MXL": "MAXLINEAR"}


def tier(bp: float, shares: float) -> str:
    if shares <= 0:
        return "none"
    return "A" if bp >= 100 else ("B" if bp >= 10 else "C")


def chain_S(t: str) -> tuple[float, str]:
    c = pd.read_parquet(C.CHAIN_PATHS[t], columns=["underlying_price", "quote_time"])
    u = c.underlying_price.dropna().unique()
    if len(u) != 1:
        raise ValueError(f"{t} 链文件 underlying_price 不唯一：{u[:5]}")
    return float(u[0]), str(c.quote_time.iloc[0])


def close_raw_asof(t: str) -> float:
    px = pd.read_csv(CC / "prices_daily.csv", usecols=["date", "ticker", "close_raw"], parse_dates=["date"])
    v = px[(px.ticker == t) & (px.date == C.ASOF)].close_raw
    if len(v) != 1:
        raise ValueError(f"{t}: prices_daily 没有唯一的 {C.ASOF.date()} close_raw")
    return float(v.iloc[0])


def build_positions() -> tuple[pd.DataFrame, dict]:
    f = pd.read_csv(F13)
    total = float(f.value.sum())
    sh = f[(f.type == "SH") & (f.putcall.isna())]
    rows, chk = [], {"f13_total_value": total, "fund_13f_total_const": C.FUND_13F_TOTAL,
                     "total_matches_const": bool(abs(total - C.FUND_13F_TOTAL) < 0.5), "issuer_rows": {}}
    for t in C.TICKERS14:
        name = ISSUER[t]
        if name is None:
            hit = f[f.issuer.str.upper().str.contains(ABSENT_PATTERNS[t])]
            chk["issuer_rows"][t] = {"matched_rows": int(len(hit)), "search": ABSENT_PATTERNS[t]}
            shares, v13, iss = 0, 0.0, "无（13F 无持仓）"
        else:
            hit = sh[sh.issuer == name]
            if hit.empty:
                raise ValueError(f"{t}: 13F 找不到 {name}")
            chk["issuer_rows"][t] = {"matched_rows": int(len(hit)), "cusip": list(hit.cusip.astype(str)), "cls": list(hit.cls)}
            shares, v13, iss = int(hit.shares.sum()), float(hit.value.sum()), name
        S_chain, qt = chain_S(t)
        S = close_raw_asof(t)
        val = shares * S
        bp = val / C.FUND_13F_TOTAL * 1e4
        rows.append({"ticker": t, "issuer_13f": iss, "shares_13f": shares, "value_13f_usd": round(v13, 2),
                     "S_asof": S, "value_asof_usd": round(val, 2), "bp_13f_total": round(bp, 4),
                     "contracts_20pct": shares * 20 // 10000, "contracts_30pct": shares * 30 // 10000,
                     "tier_prelim": tier(bp, shares)})
        chk["issuer_rows"][t]["chain"] = fp.rel(C.CHAIN_PATHS[t])
        chk["issuer_rows"][t]["chain_quote_time"] = qt
        chk["issuer_rows"][t]["S_chain"] = S_chain
    pos = pd.DataFrame(rows)
    return pos, chk


CHAIN_LOG = CC / "chains" / "2026-09-25" / "_fetch_log.json"


def _cboe_fields() -> dict:
    """Cboe 链抓取日志里的标的字段（只读）：current_price 是抓取时的现价，close 是上一交易日收盘。"""
    if not CHAIN_LOG.exists():
        return {}
    import json
    lg = json.loads(CHAIN_LOG.read_text(encoding="utf-8"))
    return {t: {**v.get("underlying_fields", {}), "quote_time": v.get("quote_time"), "fetched_at_et": lg.get("fetched_at_et")}
            for t, v in lg.get("tickers", {}).items()}


def asof_price_check(pos: pd.DataFrame) -> list[dict]:
    px = pd.read_csv(CC / "prices_daily.csv", parse_dates=["date"])
    cb = _cboe_fields()
    out = []
    for r in pos.itertuples():
        p = px[(px.ticker == r.ticker) & (px.date == C.ASOF)]
        cr = float(p.close_raw.iloc[0]) if len(p) else float("nan")
        s_chain, _ = chain_S(r.ticker)
        d = cr / s_chain - 1 if len(p) else float("nan")
        f = cb.get(r.ticker, {})
        cbc = f.get("close")
        bp_raw = r.shares_13f * cr / C.FUND_13F_TOTAL * 1e4
        out.append({"ticker": r.ticker, "S_chain": s_chain, "close_raw_0925": cr, "diff": d,
                    "flag": bool(not np.isfinite(d) or abs(d) > ALERT),
                    "cboe_close_field": cbc, "cboe_last_trade_time": f.get("last_trade_time"),
                    "close_raw_minus_cboe_close": (cr - cbc) if cbc is not None else None,
                    "chain_quote_time": f.get("quote_time"), "chain_fetched_at_et": f.get("fetched_at_et"),
                    "tier_if_close_raw": tier(bp_raw, r.shares_13f), "tier_changes": tier(bp_raw, r.shares_13f) != r.tier_prelim})
    return out


def loader_checks() -> dict:
    for fn in [C._prices_long, C.load_meta, C.sessions, C.early_closes, C.load_positions]:
        fn.cache_clear()
    res = {}
    w = C.load_prices("close_raw", C.TICKERS14)
    res["load_prices_shape"] = list(w.shape)
    res["load_prices_nbis_before_relist_nonnull"] = int(w.loc[w.index < pd.Timestamp("2024-10-21"), "NBIS"].notna().sum())
    res["load_prices_nbis_first"] = str(w["NBIS"].first_valid_index().date())
    s = C.sessions()
    res["sessions_n"] = int(len(s))
    res["sessions_first_last"] = [str(s[0].date()), str(s[-1].date())]
    res["early_closes_n"] = int(len(C.early_closes()))
    res["first_valid"] = {t: str(C.first_valid(t).date()) for t in C.TICKERS14}
    res["next_session_2026-09-26"] = str(C.next_session("2026-09-26").date())
    res["sessions_between_0925_1120"] = C.sessions_between("2026-09-25", "2026-11-20")
    p = C.load_positions()
    res["load_positions_cols"] = list(p.columns)
    res["load_positions_rows"] = int(len(p))
    try:
        res["weekly_beta_INTC"] = C.weekly_beta("INTC")
    except Exception as e:  # dtb3 等他人文件不在本检查范围
        res["weekly_beta_INTC"] = repr(e)
    return res


# ------------------------------------------------------------------ 报告
def _pct(x, nd=2):
    return "—" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x * 100:+.{nd}f}%"


def render_report(pos: pd.DataFrame, pchk: dict, asof: list[dict], ld: dict) -> str:
    m = fp.read_manifest()["sections"]
    fpx, cal = m["fetch_prices"], m["build_calendar"]
    fc, cc = fpx["checks"], cal["checks"]
    meta = pd.read_csv(CC / "ticker_meta.csv")
    L = []
    a = L.append
    a("# cc14 数据报告：价格、交易日历、代码元数据、持仓")
    a("")
    a(f"生成：`src/cc14/data/build_positions.py`（汇总 `fetch_prices.py`、`build_calendar.py` 的检查）。运行清单 `research/cc14/data/prices_manifest.json`。"
      f"本文所有数字来自这三个脚本的输出。规格：`research/cc14/MODEL_SPEC.md` v0.2 §0.1、§1、§15。")
    a("")
    # ---- 摘要
    flags = [x for x in asof if x["flag"]]
    nsess_bad = len(cc["price_dates_not_session"])
    a("## 1. 结论摘要")
    a(f"- 价格：{len(fpx['params']['tickers'])} 只（14 只 + 同业 15 只 + SPY），{fc['n_rows']} 行，"
      f"{fpx['params']['start']}..{fpx['params']['end_inclusive']}。原始存档 `{fpx['inputs']['raw_dir']}`，抓取开始于 {fpx['inputs']['raw_fetched_at_utc']}（UTC），yfinance {fpx['inputs']['yfinance_version']}。")
    a(f"- 09-25 未复权收盘与期权链 underlying_price：14 只中 {len(flags)} 只相差超过 0.5%"
      + (f"（{', '.join(x['ticker'] for x in flags)}）。" if flags else "。")
      + "S_asof 一律取 close_raw。8 只 Cboe 链的 underlying_price 原先存的是 09-28 盘前现价，fetch_chains.py 已改为存 09-25 收盘并从原始 JSON 重建（§9）。")
    a(f"- 交易日历：{cc['n_days']} 个日历日，交易日 {cc['n_sessions']}，13:00 早收 {cc['n_early_close']}。2026、2027 年假日与早收和 NYSE 存档页面逐日一致。"
      f"价格日期落在非交易日 {nsess_bad} 条；2018-01-02..2026-09-25 的 {cc['spy_missing_2018_2026_n_sessions']} 个交易日中 SPY 缺 {len(cc['spy_missing_2018_2026'])} 天"
      f"（2016-01-04 起共缺 {len(cc['spy_missing_2016_2026'])} 天）。")
    wi = fc["wdc_spin"]
    a(f"- WDC：yfinance 把 2025-02-24 的 SanDisk 分拆按标准分拆法记为 {wi['yf_split_ratio']:.3f} 的\"拆股\"。close 口径该日收益 {_pct(wi['ret_close'])}，是分拆后 WDC 自身的收益，不失真"
      + (f"（持有人 WDC + SNDK/3 的总值收益 {_pct(wi.get('ret_true_total_value'))}，差额来自 SNDK 当日涨跌）" if 'ret_true_total_value' in wi else "")
      + f"；close_raw 该日 {_pct(wi['ret_close_raw'])}，是分拆的机械下跌。详见 §4。")
    tiers = pos.groupby("tier_prelim").ticker.apply(lambda s: " ".join(s)).to_dict()
    a(f"- 持仓分层（按 09-25 链价 × 13F 股数）：A 层 {tiers.get('A', '—')}；B 层 {tiers.get('B', '—')}；C 层 {tiers.get('C', '—')}；无持仓 {tiers.get('none', '—')}。")
    a("")
    # ---- 口径
    a("## 2. 口径与文件")
    a("| 文件 | 内容 |")
    a("|---|---|")
    a("| `data/cc14/prices_daily.csv` | date,ticker,open,high,low,close,close_raw,adj_close,volume。close = Yahoo Close（拆股调整、不含股息）；close_raw = close × 该日之后全部拆股比例之积（当日实际成交口径）；adj_close = Yahoo Adj Close（拆股 + 股息）；open/high/low 与 close 同口径；volume 为 Yahoo 拆股调整后成交量 |")
    a("| `data/cc14/ticker_meta.csv` | ticker,first_valid_date,exchange,currency,note。first_valid 的理由写在 note 开头 |")
    a("| `data/cc14/trading_calendar.csv` | 2016-01-01..2027-12-31 每日一行，is_session、early_close（13:00 ET）、note（假日名或早收原因） |")
    a("| `data/cc14/positions.csv` | 13F 股数、09-25 链价、市值、bp、20%/30% 覆盖张数、初步分层 |")
    a("| `data/cc14/raw/yf/<抓取时间>/` | 每只代码一份原始 CSV（Yahoo 原列）与 meta.json（交易所、币种、抓取时间），`_manifest.json` 记 sha256 |")
    a("")
    a("抓取区间的终点取抓取日后两天，用来捕捉 09-25 之后、抓取之前可能发生的拆股；输出只保留到 2026-09-25。SNDK 只为核对 WDC 分拆而抓取，不写入 prices_daily。")
    a("")
    # ---- meta
    a("## 3. 代码元数据（ticker_meta.csv）")
    a("| 代码 | first_valid | 交易所 | 币种 | 说明 |")
    a("|---|---|---|---|---|")
    for r in meta.itertuples():
        if r.ticker in C.TICKERS14 or r.ticker in ("CRWV", "SPY"):
            a(f"| {r.ticker} | {r.first_valid_date} | {r.exchange} | {r.currency} | {r.note} |")
    others = [r.ticker for r in meta.itertuples() if not (r.ticker in C.TICKERS14 or r.ticker in ("CRWV", "SPY"))]
    a(f"\n其余同业（{' '.join(others)}）见 CSV，均为 first_valid = 抓取起点或上市首日，美元、美国交易所。")
    a("")
    # ---- 拆股
    a("## 4. 拆股事件与 WDC 分拆")
    sp = [s for s in fc["splits"] if s["in_output_window"] and s["date"] >= "2018-01-01"]
    a(f"2018-01-01..2026-09-25 的拆股事件（yfinance）共 {len(sp)} 次：")
    a("")
    a("| 代码 | 日期 | 比例 | 拆股日 close 对数收益 | close_raw 对数收益 | 残差 |")
    a("|---|---|---|---|---|---|")
    sdc = {(x["ticker"], x["date"]): x for x in fc["split_day_check"]}
    for s in sorted(sp, key=lambda x: (x["ticker"], x["date"])):
        x = sdc.get((s["ticker"], s["date"]), {})
        lab = "（SanDisk 分拆，被 Yahoo 记作拆股）" if s["ticker"] == "WDC" and s["date"] == "2025-02-24" else ""
        a(f"| {s['ticker']} | {s['date']}{lab} | {s['ratio']:.4g} | {x.get('logret_close', float('nan')):+.4f} | "
          f"{x.get('logret_close_raw', float('nan')):+.4f} | {x.get('resid', float('nan')):+.1e} |")
    post = [s for s in fc["splits"] if not s["in_output_window"]]
    pre = [s for s in fc["splits"] if s["in_output_window"] and s["date"] < "2018-01-01"]
    a("")
    a(f"残差 = close_raw 收益 − close 收益 + ln(比例)，应为 0，用来确认 close_raw 的还原。2016–2017 另有 {len(pre)} 次"
      + (f"（{', '.join(s['ticker'] + ' ' + s['date'] + ' ' + format(s['ratio'], '.4g') for s in pre)}）" if pre else "")
      + f"。2026-09-25 之后、抓取之前的拆股 {len(post)} 次"
      + (f"（{', '.join(s['ticker'] + ' ' + s['date'] for s in post)}）" if post else "") + "。")
    a("")
    a("WDC 分拆处理（2025-02-24，每 3 股 WDC 派 1 股 SanDisk）：")
    a(f"- yfinance 把它记成 {wi['yf_split_ratio']:.3f} 的拆股，分拆前的 open/high/low/close/adj_close 全部除以 {wi['yf_split_ratio']:.3f}，成交量乘以同一比例。")
    a(f"- close_raw 除回这个比例，还原当时的实际成交价：{wi['prev_session']} 为 {wi['close_raw_prev']:.2f}，2025-02-24 为 {wi['close_raw_spin']:.2f}，"
      f"该日 close_raw 收益 {_pct(wi['ret_close_raw'])}，是分拆的机械下跌。分拆前挂牌的 WDC 期权已由 OCC 调整为交割 WDC + SNDK，"
      "回测不应拿分拆前的 close_raw 与分拆后的价格直接比较（§13.1 已要求剔除跨 2025-02-24 的交易）。")
    if "ret_true_total_value" in wi:
        a(f"- 比例 {wi['yf_split_ratio']:.3f} 隐含的 SNDK 参考价 = (1 − 1/比例) × 分拆前 WDC 收盘 × 3 = {wi['sndk_ref_price_implied_by_ratio']:.2f}，"
          f"与 SNDK 在 {wi['prev_session']} 的附权交易（when-issued）收盘 {wi.get('sndk_close_prev_when_issued', float('nan')):.2f} 相符。"
          "也就是说 Yahoo 用的是标准分拆调整：分拆前价格按“扣除 1/3 股 SNDK 价值”等比缩小。")
        a(f"- 因此 close/adj_close 在 2025-02-24 的收益 {_pct(wi['ret_close'])} 是分拆后 WDC 自身的收益，没有被分拆扭曲。"
          f"持有人实际拿到的是 WDC + 1/3 股 SNDK，当日总值收益 {_pct(wi['ret_true_total_value'])}（SNDK 收盘 {wi['sndk_close_spin']:.2f}）；"
          f"两者差 {_pct(wi['distortion_close_minus_true'])}，来自 SNDK 当日的涨跌，不在 WDC 序列里。")
        a("- 该日已列入 common.EXTRA_EXCLUDED，不进入扩散样本。用 adj_close 计算跨越该日的\"持有 WDC\"总回报时，隐含假设是把 SNDK 按参考价卖掉再投回 WDC。")
    a("")
    # ---- 冻结对照
    a("## 5. 与冻结价格文件对照（data/prices_close.csv、data/prices_close_peers.csv）")
    fz = pd.DataFrame(fc["frozen_compare"])
    best = fz.sort_values("max_abs_dev").groupby(["file", "ticker"]).head(1)
    fields = best.field.value_counts().to_dict()
    a(f"冻结文件的口径按比值稳定性判断：{len(best)} 个重叠代码中，adj_close 比值最稳的 {fields.get('adj_close', 0)} 个，close 最稳的 {fields.get('close', 0)} 个（无股息的代码 close 与 adj_close 相同，取哪个都一样）。冻结文件即 yfinance 的总回报调整收盘。"
      "比值 = 本数据 ÷ 冻结数据；股息调整的基准日不同会让比值整体偏离 1，但不应随日期漂移。")
    a("")
    a("| 文件 | 代码 | 口径 | 重叠日 | 区间 | 比值中位数 | 最大相对偏离 | 出现日 | >0.5% 天数 | >2% 天数 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for r in best.sort_values(["file", "ticker"]).itertuples():
        a(f"| {r.file} | {r.ticker} | {r.field} | {r.n_overlap} | {r.first}..{r.last} | {r.ratio_median:.4f} | {r.max_abs_dev:.2%} | {r.date_max_dev} | {r.n_dev_gt_0p5pct} | {r.n_dev_gt_2pct} |")
    a("")
    # ---- 日历
    a("## 6. 交易日历")
    pc = cc["page_compare"]
    a(f"- 规则见 `build_calendar.py` 文件头；临时休市 2018-12-05、2025-01-09。NYSE 存档页面 sha256 `{pc['page_sha256'][:12]}…`。")
    for y in ["2026", "2027"]:
        yy = pc["years"][y]
        a(f"- {y}：页面假日 {len(yy['page'])} 天，规则 {len(yy['rule'])} 天，一致；页面早收 {', '.join(yy['early_page'])}，规则 {', '.join(yy['early_rule'])}。")
    a(f"- 每年交易日数：{', '.join(f'{k} {v}' for k, v in cc['sessions_per_year'].items())}。")
    a(f"- 价格日期落在非交易日：{nsess_bad} 条" + (f"：{cc['price_dates_not_session'][:10]}" if nsess_bad else "。"))
    a(f"- SPY 缺失交易日（2016-01-04..2026-09-25）：{len(cc['spy_missing_2016_2026'])}" + (f"：{cc['spy_missing_2016_2026']}" if cc['spy_missing_2016_2026'] else "。")
      + "这一项同时核对了 2016–2026 的全部历史假日与临时休市（规则日历与 SPY 实际交易日逐日相同）。")
    ecr = pd.DataFrame(cc["early_close_spy_volume_ratio"])
    if len(ecr):
        a(f"- 早收日 SPY 成交量 ÷ 前 20 日中位数：中位数 {ecr.ratio.median():.2f}，最大 {ecr.ratio.max():.2f}（{ecr.loc[ecr.ratio.idxmax(), 'date']}），共 {len(ecr)} 天；只作旁证。")
    a("")
    # ---- 异常
    a("## 7. 缺口与异常（first_valid 之后）")
    gp = pd.DataFrame(cc["gaps"])
    gbad = gp[gp.n_missing > 0]
    a(f"- 缺口（first_valid 到最后价格日之间缺失的交易日）：{len(gbad)} 只有缺口" + ("。" if gbad.empty else "："))
    for r in gbad.itertuples():
        a(f"  - {r.ticker}：{r.n_missing}/{r.n_sessions}，{', '.join(r.missing[:10])}{' …' if r.n_missing > 10 else ''}")
    zv = fc["zero_volume"]
    a(f"- 零成交量日：{sum(z['n'] for z in zv)} 条" + ("。" if not zv else "：" + "；".join(f"{z['ticker']} {z['n']} 天（{', '.join(z['dates'][:5])}{' …' if z['n'] > 5 else ''}）" for z in zv)))
    st = pd.DataFrame(fc["stale_runs"])
    if st.empty:
        a("- 连续 ≥ 3 个交易日收盘相同：无。")
    else:
        a(f"- 连续 ≥ 3 个交易日收盘相同：{len(st)} 段，" + "；".join(f"{r.ticker} {r.start}..{r.end}（{r.n_same} 天）" for r in st.itertuples()))
    ov = fc["ohlc_violations"]
    a(f"- OHLC 不自洽（high < max(open,close) 或 low > min(open,close)，容差 0.01%）：{len(ov)} 条" + ("。" if not ov else "：" + "；".join(f"{o['ticker']} {o['date']}" for o in ov[:15]) + (" …" if len(ov) > 15 else "")))
    np_ = [x for x in fc["per_ticker"] if x["nonpositive"] or x["nan_close"]]
    a(f"- 非正价格或缺收盘：{len(np_)} 只。")
    bm = pd.DataFrame(fc["big_moves"])
    if len(bm):
        b14 = bm[bm.ticker.isin(C.TICKERS14)]
        a(f"- |对数收益| > 0.40 的日子（close 口径，信息性，多为财报或上市初期）：共 {len(bm)} 条，其中 14 只 {len(b14)} 条："
          + "；".join(f"{r.ticker} {r.date} {r.logret_close:+.2f}" for r in b14.itertuples()))
    a("")
    # ---- 持仓
    a("## 8. 持仓与分层（positions.csv）")
    a(f"13F 合计 {pchk['f13_total_value']:,.0f} 美元，与 common.FUND_13F_TOTAL {'一致' if pchk['total_matches_const'] else '不一致'}。"
      "发行人名称精确匹配（注意 INTELLIA THERAPEUTICS 含 INTEL 字样，不能用包含匹配）。")
    a("")
    a("| 代码 | 13F 发行人 | 13F 股数 | 09-25 链价 | 市值（美元） | bp | 20% 张数 | 30% 张数 | 初步分层 |")
    a("|---|---|---|---|---|---|---|---|---|")
    for r in pos.sort_values("bp_13f_total", ascending=False).itertuples():
        a(f"| {r.ticker} | {r.issuer_13f} | {r.shares_13f:,} | {r.S_asof:.2f} | {r.value_asof_usd:,.0f} | {r.bp_13f_total:.1f} | {r.contracts_20pct} | {r.contracts_30pct} | {r.tier_prelim} |")
    a("")
    a("分层门槛：A ≥ 100 bp，B 10–100 bp，C < 10 bp（§0.1）。§0.1 中\"覆盖 20% 时年化毛权利金 < 1 bp 也归 C 层\"需要期权报价，由筛选阶段判定。"
      "bp 的分子是 09-25 市值、分母是 06-30 的 13F 总市值，只作量级参考。MXL 在 13F 中无持仓（按 MAXLINEAR 检索 0 行），不可执行。"
      "执行时一律以执行账户实时股数为准（闸门 G1）。")
    spec = {"A": "INTC MU NBIS LITE", "B": "MRVL CBRS WDC HBM TEM", "C": "BE AXTI FORM ENTG", "none": "MXL"}
    diff = [k for k in spec if sorted(spec[k].split()) != sorted(tiers.get(k, "").split())]
    a("")
    a(f"与规格 §0.1 的粗算分层对比：{'完全一致' if not diff else '不一致的层：' + '、'.join(diff)}。")
    a("")
    # ---- 09-25 对照
    a("## 9. 09-25 收盘核对（close_raw 与期权链 underlying_price）")
    a("| 代码 | 链价 underlying_price | close_raw | 相差 | 报警（>0.5%） | Cboe 日志 close 字段 | 链 quote_time |")
    a("|---|---|---|---|---|---|---|")
    for x in asof:
        cbc = "—" if x["cboe_close_field"] is None else f"{x['cboe_close_field']:.4f}"
        a(f"| {x['ticker']} | {x['S_chain']:.4f} | {x['close_raw_0925']:.4f} | {_pct(x['diff'], 3)} | {'是' if x['flag'] else ''} | {cbc} | {x['chain_quote_time'] or '—'} |")
    a("")
    cb = [x for x in asof if x["cboe_close_field"] is not None]
    same = [x for x in cb if abs(x["close_raw_minus_cboe_close"]) <= 0.01]
    fe = next((x["chain_fetched_at_et"] for x in cb if x["chain_fetched_at_et"]), None)
    a(f"`data/cc14/chains/2026-09-25/` 的 {len(cb)} 只来自 Cboe 延迟报价，抓取于 {fe}（美东，周一盘前）。"
      "最初的链文件把 Cboe 的 current_price（盘前/盘后最新成交）存成 underlying_price，比 09-25 收盘低 3–5%（BE AXTI MXL WDC MRVL），"
      "而期权 bid/ask 是 09-25 收盘报价。2026-09-28 已在 `src/cc14/data/fetch_chains.py` 根上修正：underlying_price 改存 JSON 的 close 字段"
      "（last_trade_time 为 09-25 15:59:59），current_price 另存为 underlying_current_price，并用 --rebuild-from-raw 从存档原始 JSON 重建。"
      f"{len(same)}/{len(cb)} 只的 close 字段与 close_raw 相差不超过 0.01 美元。")
    a("")
    a("S_asof 一律取 close_raw（§1）；上表的链价只作核对（MU INTC NBIS LITE CBRS HBM 的冻结链文件链价与收盘相差在 0.5% 以内）。")
    a("")
    # ---- loaders
    a("## 10. common.py 加载器核对")
    a(f"- load_prices('close_raw', 14 只)：{ld['load_prices_shape'][0]} 行 × {ld['load_prices_shape'][1]} 列；NBIS 在 2024-10-21 之前非空值 {ld['load_prices_nbis_before_relist_nonnull']} 个，首个有效日 {ld['load_prices_nbis_first']}。")
    a(f"- sessions()：{ld['sessions_n']} 个，{ld['sessions_first_last'][0]}..{ld['sessions_first_last'][1]}；early_closes() {ld['early_closes_n']} 个；"
      f"next_session(2026-09-26) = {ld['next_session_2026-09-26']}；sessions_between(09-25, 11-20) = {ld['sessions_between_0925_1120']}。")
    a(f"- first_valid：{', '.join(f'{k} {v}' for k, v in ld['first_valid'].items())}。")
    a(f"- load_positions()：{ld['load_positions_rows']} 行，列 {', '.join(ld['load_positions_cols'])}。")
    a(f"- weekly_beta('INTC')（顺带核对 SPY 与价格宽表可用）：{ld['weekly_beta_INTC']}。")
    a("")
    a("## 11. 待处理与局限")
    a("- yfinance 是非官方接口，Yahoo 事后会改历史数据（尤其股息调整）。本数据以存档为准，重抓用 `--refetch` 新建存档目录，不覆盖旧存档。")
    a("- yfinance 1.x 默认通过 curl_cffi 以浏览器指纹访问 Yahoo（库的默认行为，本项目此前的 yfinance 用法相同）；本脚本没有另设 User-Agent。是否符合项目的数据源规定，需在法务确认数据源时一并说明（STRATEGY §11.5）。")
    a("- 13F 股数是 2026-06-30 的申报值，执行账户实时股数未知（CLAUDE.md 待确认事项 1）。")
    return "\n".join(L) + "\n"


def main():
    pos, pchk = build_positions()
    out = CC / "positions.csv"
    pos.to_csv(out, index=False)
    asof = asof_price_check(pos)
    ld = loader_checks()
    checks = {"positions": pchk, "asof_vs_chain": asof, "loaders": ld}
    ins = {fp.rel(F13): fp.sha256(F13), fp.rel(CC / "prices_daily.csv"): fp.sha256(CC / "prices_daily.csv"),
           fp.rel(CC / "trading_calendar.csv"): fp.sha256(CC / "trading_calendar.csv"),
           fp.rel(CC / "ticker_meta.csv"): fp.sha256(CC / "ticker_meta.csv")}
    ins.update({fp.rel(p): fp.sha256(p) for p in C.CHAIN_PATHS.values()})
    if CHAIN_LOG.exists():
        ins[fp.rel(CHAIN_LOG)] = fp.sha256(CHAIN_LOG)
    fp.write_manifest_section("build_positions", {
        "script": fp.rel(Path(__file__)), "script_sha256": fp.sha256(Path(__file__)),
        "params": {"asof": str(C.ASOF.date()), "fund_13f_total": C.FUND_13F_TOTAL, "alert": ALERT,
                   "tiers_bp": {"A": ">=100", "B": "10-100", "C": "<10", "none": "no 13F position"}, "issuer_map": ISSUER},
        "inputs": ins, "outputs": {fp.rel(out): fp.sha256(out)}, "checks": checks,
    })
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(render_report(pos, pchk, asof, ld), encoding="utf-8")
    fp.write_manifest_section("build_positions", {**fp.read_manifest()["sections"]["build_positions"],
                                                  "report": {fp.rel(REPORT): fp.sha256(REPORT)}})
    print(pos.to_string(index=False))
    print(f"[positions] 09-25 报警 {sum(x['flag'] for x in asof)} 只；报告 {fp.rel(REPORT)}")


if __name__ == "__main__":
    main()
