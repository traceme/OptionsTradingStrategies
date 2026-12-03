"""八只高估股票的备兑 call 行动卡，合成一张 PNG。

版式：2026-10-04 用户指定仿 ../OptionsTradingStrategies-codex/outputs/assets/七只偏贵股备兑Call行动卡-2026-10-03.png（只读参考，数字全部来自本项目）：
  3×3 网格（八只 + 一张"统一口径"），每张 = 标题状态 / 现价与合理价 / 代表合约（最近一档）/ 三行说明 / 行动框（全部档位、底线、停卖价）。
  更早的版本仿 4351/4352 图。

用户 2026-10-04 要求：卡片内容必须是最新数据、有实际参考价值。最新数据 = 2026-10-02 收盘（10-03、10-04 为周末）。
八只 = 方案判偏贵的 BE AXTI MRVL MXL INTC LITE + 复核后偏贵的 FORM + 用户认为偏贵、复核为合理上沿的 ENTG。

所有数字从方案输出读取（不手写）：
  research/cc14/sell/plan/recommendations.csv  推荐合约（档、Δ、bid/ask、起挂、底价、张数、OI、价差、K+p、财报）
  research/cc14/sell/plan/management.csv       估值停止价、财报日与确认状态、已排定事件
  research/cc14/sell/options/vol_forecast.csv  IV30、σ_P、β
  research/cc14/sell/valuation/composite.csv   合理价区间与高估幅度（FORM、ENTG 用复核结果）
  research/cc14/sell/recheck/recheck.csv       ENTG、FORM 复核
  research/cc14/sell/options/surface_<T>.csv   MXL、ENTG 的参考合约（无推荐腿时）
  data/cc14/refresh/<ASOF>/positions.csv   13F 股数

持仓更新：research/cc14/sell/cards/holdings_update.csv 记录用户在 13F 之后告知的持仓（如 2026-10-04 MXL 已有持股、股数未告知）。
  这类名字按方案同一规则在 10-02 链上选约（plan.py 的 TIERS、底价 = 模型 A 公允价 + 费用、ladder、valuation_stop，只读调用），
  股数已知时按覆盖 20% / 30% 算张数：期限内的腿先按 OI 25% 限额卖满，其余平分到下一个有合规分档的月度到期（标明超出期限）；
  每日张数 ≤ max(10, 前一日成交量 × 50%)。股数未知时按"每 1,000 股"给出。

卡片用词一律中文（2026-10-04 用户：图中字母看不懂）：IV30→期权隐含波动、σ_P→模型预测波动、β→大盘弹性、
  Δ→被行权概率（改用方案的现实口径 p_assign_real，模型 A、μ1；Δ 明显偏高，如 INTC C180 Δ 0.09、现实口径 3%）、
  OI→未平仓、DTE→距到期天数、bid/ask→买一价/卖一价、C180→行权价 180；挂单价 = limit_start→limit_lowest，底线 = floor。

评级（由数据判定，与参考图四档对应）：
  规避：13F 无持股，不能备兑。
  暂缓：没有采用口径下的推荐腿；或推荐腿全部"底价高于 ask"（按 10-02 报价不会成交）。
  谨慎：可成交，但估值停止价距现价不到 3%，或按容量做不到 20% 覆盖，或期限内只有超出近档 Δ 的行权价。
  首选：其余。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/cards.py
输出：research/cc14/sell/cards/cards.html、cards_2026-10-02.png、cards_data.csv、run_manifest.json
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import hashlib
import html
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import data as SD  # noqa: E402
ASOF_D, ASOF_S = str(SD.ASOF.date()), SD.d()   # 本期收盘日（cc14.sell.data.WEEKS 的最后一个）：YYYY-MM-DD 与 MM-DD
S = ROOT / "research" / "cc14" / "sell"
OUT = S / "cards"
ASOF = ASOF_D
NAMES: list[str] = []          # 卡片上的名字：main() 按数据现场确定（card_names）
ADOPT = "本项估值（采用）"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
RATING_ORDER = {"首选": 0, "谨慎": 1, "暂缓": 2, "规避": 3}
COLORS = {"首选": "#4cb872", "谨慎": "#e2a93b", "暂缓": "#f0784f", "规避": "#e5524a"}
NEAR_STOP = 0.03
NEAR_STOP_NOTE = 0.05      # 停卖价距现价不到 5% 时在说明里提示
THIN_OI = 100              # 推荐各档未平仓合计少于 100 张时提示期权很少

INPUTS = {
    "rec": S / "plan" / "recommendations.csv",
    "man": S / "plan" / "management.csv",
    "vol": S / "options" / "vol_forecast.csv",
    "cmp": S / "valuation" / "composite.csv",
    "rck": S / "recheck" / "recheck.csv",
    "pos": ROOT / "data" / "cc14" / "refresh" / ASOF / "positions.csv",
    "upd": ROOT / "research" / "cc14" / "sell" / "cards" / "holdings_update.csv",   # 用户口头更新的持仓（不改 13F 数据）
    "rcc": S / "plan" / "recheck_conditional.csv",   # 复核仍为合理、有持股的名字：认定偏贵时的条件方案（plan.py）
    "roll": S / "plan" / "v5_rolling_stop.csv",       # V5 决定停止价的名字：未来 5 个交易日的停止价（1.4 × 200 日均线逐日重算，现价不变）
    "band": S / "user_band" / "user_band.csv",        # 用户 ±10% 口径下 18 只的合理价中点与判定（user_band.py）
}
DEFER = f"推迟开仓参考（按 {ASOF_S} 推算）"               # plan.py：偏贵但已排定活动挡住窗口内所有到期的名字
COND = "条件方案（未采用）"


def band_tbl() -> pd.DataFrame:
    return pd.read_csv(INPUTS["band"]).set_index("ticker")


def card_names() -> list[str]:
    """卡片上的名字 = 用户 ±10% 口径偏贵的名字中，13F 有持股、或用户在 13F 之后告知已持有的（holdings_update.csv）；
    按偏离从高到低排（之后再按评级分组）。规格上 13F 无持股、也没有告知持有的偏贵名字不上卡片（在底部清单里说明）。"""
    B = band_tbl()
    pos = pd.read_csv(INPUTS["pos"]).set_index("ticker")
    upd = pd.read_csv(INPUTS["upd"]).set_index("ticker") if INPUTS["upd"].exists() else pd.DataFrame(columns=["held"])
    held = {t for t in upd.index if str(upd.loc[t, "held"]).lower() == "true"}
    over = B[B.verdict == "偏贵"].sort_values("over", ascending=False).index
    return [t for t in over if (t in pos.index and int(pos.loc[t, "shares_13f"]) > 0) or t in held]


def read_rcc() -> pd.DataFrame:
    """recheck_conditional.csv；没有行时可能只有表头（或旧版的零字节文件）。"""
    try:
        return pd.read_csv(INPUTS["rcc"])
    except (pd.errors.EmptyDataError, FileNotFoundError):
        return pd.DataFrame(columns=["ticker", "status"])


def rc_col(r, *names):
    for n in names:
        if n in r.index:
            return r[n]
    raise KeyError(names)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def md(d: str) -> str:
    t = pd.Timestamp(d)
    return f"{t.month}/{t.day}"


def exp_label(d: str) -> str:
    t = pd.Timestamp(d)
    return f"{['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][t.month-1]} {t.day}"


def fmt_px(x: float) -> str:
    return f"{x:,.2f}"


def fmt_k(k: float) -> str:
    return f"{k:g}"


def load():
    rec = pd.read_csv(INPUTS["rec"])
    man = pd.read_csv(INPUTS["man"]).set_index("ticker")
    vol = pd.read_csv(INPUTS["vol"]).set_index("ticker")
    cmp_ = pd.read_csv(INPUTS["cmp"]).set_index("ticker")
    rck = pd.read_csv(INPUTS["rck"]).set_index("ticker")
    pos = pd.read_csv(INPUTS["pos"]).set_index("ticker")
    upd = pd.read_csv(INPUTS["upd"]).set_index("ticker") if INPUTS["upd"].exists() else pd.DataFrame()
    return rec, man, vol, cmp_, rck, pos, upd


def valuation(t, cmp_, rck):
    """高估幅度与合理价：ENTG、FORM 用复核结果，其余用方案综合。"""
    if t in rck.index:
        r = rck.loc[t]
        return {"verdict": r.verdict, "src": "复核", "fair_mid": float(r.fair_mid), "fair_high": float(r.fair_high),
                "over": float(r.over_pct)}
    c = cmp_.loc[t]
    return {"verdict": c.verdict, "src": "方案", "fair_mid": float(c.fair_mid), "fair_high": float(c.fair_high),
            "over": float(c.over_mid)}


def first_expiry_after(t: str, start: pd.Timestamp, lo: int = 25, hi: int = 70):
    """start 之后第一个 DTE 落在 [lo, hi] 的上市到期（取自 10-02 链）。"""
    ch = pd.read_parquet(ROOT / "data" / "cc14" / "chains" / ASOF / f"{t}.parquet")
    for e in sorted(pd.to_datetime(ch.expiry.unique())):
        if lo <= (e - start).days <= hi:
            return e.strftime("%Y-%m-%d"), int((e - start).days)
    return None, None


def ref_legs(t: str, n_shares: int, expiry: str = "2026-11-20"):
    """没有推荐腿的名字：指定到期上 Δ 最接近 0.30 / 0.20 的价外 call 作参考（不是推荐；10-02 报价）。"""
    s = pd.read_csv(S / "options" / f"surface_{t}.csv")
    s = s[(s.expiry == expiry) & (s.bid > 0)]
    out = []
    seen = set()
    for target in (0.30, 0.20):
        if s.empty:
            break
        i = (s.delta - target).abs().idxmin()
        if s.loc[i, "strike"] in seen:
            continue
        seen.add(s.loc[i, "strike"])
        out.append(s.loc[i])
    return out


def held_update_plan(t: str, fair_high: float):
    """用户新告知持有、股数未知的名字：按方案规则在 10-02 链上选约（只读调用 plan.py 的函数）。"""
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from cc14.model import core
    from cc14.sell import plan as P
    I = P.load_inputs()
    stop = P.valuation_stop(P.val_inputs(I, t))
    tc = pd.read_csv(ROOT / "research" / "cc14" / "facts" / "tick_classes.csv").set_index("ticker").loc[t]
    tcls = "penny" if str(tc.in_penny_program).lower() in ("true", "1") else "non_penny"
    s = pd.read_csv(S / "options" / f"surface_{t}.csv")
    s = s[(s.bid >= 0.05) & (s.strike >= s.S) & (s.strike + s.bid >= fair_high)].copy()
    s["tier"] = P.tier_of(s.delta.values)

    def leg(r):
        floor = float(core.round_sell_up(r.fair_A + 0.01, tcls))
        L = P.ladder(r.mid, r.bid, r.ask, floor, tcls)
        cap = int(np.floor(r.oi * 0.25))
        return {"expiry": r.expiry, "dte": int(r.dte), "strike": float(r.strike), "delta": float(r.delta), "oi": int(r.oi),
                "start": L["limit_start"], "floor": floor, "kp": float(r.strike + r.bid), "kp_vs_S": float((r.strike + r.bid) / r.S - 1),
                "cap": cap, "cap_shares": int(cap * 100 / 0.20), "cross": str(r.cross_earnings).lower() == "true", "tier": r.tier,
                "lowest": L["limit_lowest"], "p": float(r.p_assign_real), "bid": float(r.bid), "ask": float(r.ask),
                "iv": float(r.iv_K), "ann": float(r.ann_prem_bid), "spr": float(r.spread_pct),
                "daily": int(max(10, np.floor(0.5 * (r.volume if pd.notna(r.volume) else 0))))}
    inwin = s[(s.dte >= 25) & (s.dte <= 70) & (s.is_monthly.astype(str).str.lower() == "true")]
    tiered = inwin[inwin.tier != ""]
    if len(tiered):
        primary = [leg(tiered[tiered.tier == k].sort_values("oi").iloc[-1]) for k in ("远档", "中档", "近档") if (tiered.tier == k).any()]
        note = "期限内有合规分档"
    else:
        primary = [leg(inwin.sort_values("strike").iloc[-1])] if len(inwin) else []
        note = "期限内只有超出近档 Δ 的行权价"
    later = s[(s.dte > 70) & (s.tier != "") & (s.is_monthly.astype(str).str.lower() == "true")]
    alt = []
    if len(later):
        e = sorted(later.expiry.unique())[0]
        g = later[later.expiry == e]
        alt = [leg(g[g.tier == k].sort_values("oi").iloc[-1]) for k in ("近档", "中档") if (g.tier == k).any()]
    return {"stop": stop, "primary": primary, "alt": alt, "note": note}


def allocate_known(hp: dict, shares: int) -> dict:
    """股数已知：期限内的腿按 OI 25% 限额先卖满，其余平分到下一个有合规分档的月度到期（各腿也受限额约束）。"""
    out = {}
    for cov in (20, 30):
        n = shares * cov // 10000
        rows, left = [], n
        for x in hp["primary"]:
            q = min(left, x["cap"])
            rows.append((x, q))
            left -= q
        alt = hp["alt"]
        if left > 0 and alt:
            base, extra = divmod(left, len(alt))
            for i, x in enumerate(alt):
                q = min(base + (1 if i < extra else 0), x["cap"])
                rows.append((x, q))
                left -= q
        out[cov] = {"n": n, "rows": rows, "gap": max(left, 0)}
    return out


def pct_p(x: float) -> str:
    return "<1%" if x < 0.005 else f"{x:.0%}"


STATUS = {"首选": "可以卖", "谨慎": "谨慎卖", "暂缓": "先等待", "规避": "不能卖"}


def short_event(ev: str) -> str:
    d, _, rest = ev.partition(" ")
    return f"{md(d)} " + rest.replace("公司主办的", "").replace("管理层出席", "")


def contract_lines(exp, dte, K, bid, ask, spr, iv, ann, p, quote_note=""):
    return [f"隐含波动 {iv:.0%} ｜ 年化权利金 {ann:.0%}",
            f"{md(exp)} 到期 · 行权价 {fmt_k(K)} · {dte} 天",
            f"买一 {bid:.2f} ／ 卖一 {ask:.2f} ｜ 价差 {spr:.0%}{quote_note}",
            f"买一参考：每张 ${bid * 100:,.0f} ｜ 被行权概率 {pct_p(p)}"]


def card(t, rec, man, vol, cmp_, rck, pos, upd):
    v = vol.loc[t]
    m = man.loc[t]
    val = valuation(t, cmp_, rck)
    shares = int(pos.loc[t, "shares_13f"]) if t in pos.index else 0
    held_new = (shares <= 0) and (t in upd.index) and str(upd.loc[t, "held"]).lower() == "true"
    upd_shares = int(upd.loc[t, "shares"]) if held_new and pd.notna(upd.loc[t, "shares"]) else 0
    hp = held_update_plan(t, val["fair_high"]) if held_new else None
    legs = rec[(rec.scenario == ADOPT) & (rec.ticker == t) & (rec.status == "推荐")].sort_values("strike")
    S_ = float(v.S)
    has_earn = isinstance(m.next_earnings, str)
    est = has_earn and m.earnings_status == "估计"
    earn = f"{md(m.next_earnings)}{'（估）' if est else ''}" if has_earn else "无"
    stop = float(m.valuation_stop_px) if pd.notna(m.valuation_stop_px) else np.nan
    stop_gap = float(m.valuation_stop_vs_S) if pd.notna(m.valuation_stop_vs_S) else np.nan
    events = m.scheduled_events if isinstance(m.scheduled_events, str) and m.scheduled_events != "无" else ""
    UB = band_tbl()
    if held_new and hp:                      # 用户 2026-10-04：停卖价一律按 ±10% 口径（user_band.csv band_stop_px）
        stop = float(UB.loc[t, "band_stop_px"])
        stop_gap = stop / S_ - 1
        hp["stop"] = {**hp["stop"], "stop_px": stop, "stop_vs_S": stop_gap}

    # ---- 评级（规则见文件头）
    no_fill = len(legs) > 0 and legs.fill_status.astype(str).str.contains("不会成交").all()
    cover20 = float(legs.contracts_20.sum()) * 100 / shares if (len(legs) and shares > 0) else np.nan   # 实际可达覆盖
    if held_new:
        if not hp["primary"]:
            rating, why = "暂缓", "期限内没有可卖合约"
        elif abs(hp["stop"]["stop_vs_S"]) < NEAR_STOP or hp["note"].startswith("期限内只有"):
            rating, why = "谨慎", hp["note"]
        elif upd_shares and sum(x["cap"] for x in hp["primary"]) * 100 < upd_shares * 0.20:
            rating, why = "谨慎", "期限内容量做不到 20% 覆盖"
        else:
            rating, why = "首选", ""
    elif shares <= 0:
        rating, why = "规避", "无持股"
    elif len(legs) == 0:
        rating, why = "暂缓", "无采用口径推荐腿"
    elif no_fill:
        rating, why = "暂缓", "底价高于 ask"
    elif pd.notna(stop_gap) and abs(stop_gap) < NEAR_STOP:
        rating, why = "谨慎", "估值停止价贴近现价"
    elif pd.notna(cover20) and cover20 < 0.20 - 1e-9:
        rating, why = "谨慎", "期权容量做不到 20% 覆盖"
    else:
        rating, why = "首选", ""

    ub = band_tbl().loc[t]
    band = float(ub.band)
    over = float(ub.over)
    adr = abs(float(ub.price_quote) / float(ub.price_val) - 1) > 1e-9      # TSM：存托凭证 报价与本地股折算价不同，估值按本地股（用户 10-04 决定）
    ov_txt = f"{abs(over):.1%}" if abs(abs(over) - band) < 0.06 else f"{abs(over):.0%}"   # 贴近口径线时多给一位
    if adr:
        q = float(ub.price_quote) / float(ub.price_val)
        box = [f"存托凭证 ${fmt_px(S_)}（本地股折算 ${fmt_px(ub.price_val)}）",
               f"{'高于' if over >= 0 else '低于'}合理中点 ${fmt_px(ub.fair_mid)} {ov_txt}（按本地股）"]
    else:
        box = [f"现价 ${fmt_px(S_)} ｜ {'高于' if over >= 0 else '低于'}合理中点 {ov_txt}",
               f"合理中点 ${fmt_px(ub.fair_mid)} ｜ 行权锚 ${fmt_px(val['fair_high'])}"]
    status_override = ""
    if adr and pd.notna(stop):              # 停卖价折成 存托凭证 报价（management.csv 的 band_flip_px_quote：本期比例下变为偏贵的最低 存托凭证 价）
        flip_q = float(m.band_flip_px_quote)
        stop_gap = flip_q / S_ - 1
        stop_txt = f"存托凭证 低于 ${flip_q:,.2f} 停卖（本地股折算 ≤${stop:,.2f}）"
    else:
        stop_txt = f"股价 ≤${stop:,.2f} 停卖" if pd.notna(stop) else ""
    roll_note = ""
    R = pd.read_csv(INPUTS["roll"]) if INPUTS["roll"].exists() else pd.DataFrame(columns=["ticker"])
    R = R[R.ticker == t].sort_values("sessions_ahead")
    lens = str(m.get("valuation_stop_lens", "")) if hasattr(m, "get") else ""
    if len(R) > 1 and not held_new and lens.strip() != "V5":   # 停卖价不由 200 日均线决定：只提示原规格综合何时不再算偏贵
        off = R[(R.sessions_ahead >= 1) & (R.verdict_at_px != "偏贵")]
        if len(off):
            roll_note = f"原规格综合在现价不变时 {md(off.date.iloc[0])} 起不算偏贵；按你的 ±{float(UB.loc[t, 'band']):.0%} 口径继续卖"
    elif len(R) > 1 and not held_new:       # 停止价随 200 日均线每天变：卡上写下一个交易日的值，并说明现价不变时何时停卖
        r1 = R[R.sessions_ahead == 1].iloc[0]
        inc = (float(R.stop_px.iloc[-1]) - float(R.stop_px.iloc[0])) / int(R.sessions_ahead.iloc[-1])
        stop_txt = f"股价 ≤${r1.stop_px:,.2f} 停卖（{md(r1.date)}，此后每天约上移 {inc:.2f}）"
        off = R[(R.sessions_ahead >= 1) & (R.verdict_at_px != "偏贵")]
        on = R[(R.sessions_ahead >= 1) & (R.verdict_at_px == "偏贵")]
        if len(off):
            roll_note = ("停卖价每天上移：" + "、".join(f"{md(x.date)} {x.stop_px:.2f}" for x in on.itertuples())
                         + f"；股价不涨的话 {md(off.date.iloc[0])} 起停卖")
    ev_txt = short_event(events) if events else ""
    notes, act, contract = [], [], []

    def split(q, d):
        return f"（分 {int(np.ceil(q / d))} 天）" if q > d else ""

    quote_missing = "quote_asof" in pd.read_parquet(ROOT / "data" / "cc14" / "chains" / ASOF / f"{t}.parquet").columns
    if quote_missing:
        rating, why, status_override = "暂缓", "缺本期有效期权报价", "等待最新报价"
        contract = ["未采用旧买卖价、权利金或隐含波动"]
        notes = ["估值已更新，报价不合格不是估值合理", f"财报 {earn}"]
        act = ["暂不卖，取得最新报价后重新选约", "不沿用上期合约或权利金", stop_txt]
    elif len(legs):                                 # 方案推荐腿：代表合约取最近的一档（权利金最多）
        r0 = legs.iloc[0]
        cross = bool(legs.cross_earnings.astype(str).str.lower().eq("true").any())
        contract = contract_lines(r0.expiry, int(r0.dte), r0.strike, r0.bid, r0.ask, r0.spread_pct, r0.iv_K, r0.ann_bid, r0.p_assign_real)
        notes.append(f"{'若按底线成交后' if no_fill else ''}被行权＝以 {fmt_px(r0.eff_K_plus_p)} 卖出（比现价高 {r0.eff_vs_S:.0%}）")
        if pd.notna(stop_gap) and abs(stop_gap) < NEAR_STOP_NOTE:
            notes.append(f"停卖价只比现价低 {abs(stop_gap):.1%}，再跌一点就停")
        elif no_fill:
            notes.append(f"底线 {r0.floor:.2f} 高于卖一 {r0.ask:.2f}，现在卖不出去")
        elif roll_note:
            notes.append(roll_note)
        elif int(legs.oi.sum()) < THIN_OI:
            notes.append(f"期权很少：未平仓共 {int(legs.oi.sum())} 张，最多覆盖 {cover20:.1%}")
        else:
            notes.append(f"这几档未平仓共 {int(legs.oi.sum()):,} 张，最宽价差 {legs.spread_pct.max():.0%}")
        notes.append(f"财报 {earn}{'' if earn.endswith('）') else ' '}{'在到期前' if cross else '在到期后'}" + (f"；{ev_txt}" if ev_txt else ""))
        n = int(legs.contracts_20.sum())
        if no_fill:
            act.append(f"等待报价达到底线；候选共 {n:,} 张")
            act += [f"{pd.Timestamp(r.expiry):%Y/%m/%d} · {fmt_k(r.strike)} 档 {int(r.contracts_20)} 张：底线 {r.floor:.2f}" for r in legs.itertuples()]
        else:
            act.append(f"卖 {md(r0.expiry)} 到期共 {n:,} 张（覆盖 {cover20:.0%}）" if cover20 >= 0.2 - 1e-9
                       else f"卖 {md(r0.expiry)} 到期 {n:,} 张（容量只够覆盖 {cover20:.1%}）")
            act += [f"{pd.Timestamp(r.expiry):%Y/%m/%d} · {fmt_k(r.strike)} 档 {int(r.contracts_20):,} 张{split(r.contracts_20, r.daily_cap)}："
                    f"{r.limit_start:.2f}→{r.limit_lowest:.2f}，底线 {r.floor:.2f}" for r in legs.itertuples()]
        act.append(stop_txt + (f"；{md(events.split(' ')[0])} 投资者日后再开仓" if (events and "投资者日" in events) else ""))
    elif held_new and hp["primary"]:                 # 13F 之后新持有（MXL）：按方案规则在 10-02 链上选约
        x0 = hp["primary"][0]
        contract = contract_lines(x0["expiry"], x0["dte"], x0["strike"], x0["bid"], x0["ask"], x0["spr"], x0["iv"], x0["ann"], x0["p"])
        notes.append(f"被行权＝以 {fmt_px(x0['kp'])} 卖出（比现价高 {x0['kp_vs_S']:.0%}）")
        if upd_shares:
            A = allocate_known(hp, upd_shares)
            notes.append(f"持仓 {upd_shares:,} 股；{md(x0['expiry'])} 未平仓仅 {x0['oi']} 张，最多卖 {x0['cap']} 张")
            notes.append(f"财报 {earn}{'' if earn.endswith('）') else ' '}{'在到期前' if x0['cross'] else '在到期后'}")
            act.append(f"按持仓 20% 共卖 {A[20]['n']} 张")
            act += [f"{md(x['expiry'])} {fmt_k(x['strike'])} 档 {q} 张{split(q, x['daily'])}：{x['start']:.2f}→{x['lowest']:.2f}，底线 {x['floor']:.2f}"
                    for x, q in A[20]["rows"] if q > 0]
            later = [x for x, q in A[20]["rows"] if q > 0 and x["dte"] > 70]
            if later:
                act.append(f"{md(later[0]['expiry'])} 距到期 {later[0]['dte']} 天，超出 2 个月（{md(x0['expiry'])} 容量不够）")
            d30 = "、".join(f"{fmt_k(x['strike'])} 档 {q} 张" + ("（不变）" if q == q2 else "")
                            for (x, q), (_, q2) in zip(A[30]["rows"], A[20]["rows"]) if q > 0)
            act.append(stop_txt)
            if d30:
                act.append(f"覆盖 30% 共 {A[30]['n']} 张：{d30}")
        else:
            notes.append("最新持仓已有，股数待告知")
            act.append("每 1,000 股卖 2 张（覆盖 20%）")
            act.append(stop_txt)
    elif shares > 0 and read_rcc().query("ticker == @t and status in [@COND, @DEFER]").shape[0] > 0:
        # 复核名字的条件方案或推迟开仓参考（recheck_conditional.csv，plan.py），不另行选约
        C = read_rcc()
        C = C[C.ticker == t]
        cl = C[C.status.isin([COND, DEFER])].sort_values("strike")
        deferred = bool((cl.status == DEFER).any())
        x0 = cl.iloc[0]
        fo = pd.Timestamp(x0.first_open)
        contract = [f"推算隐含波动 {x0.sigma_open:.0%} ｜ 年化权利金 {x0.ann_bid_open:.0%}",
                    f"{md(x0.expiry)} 到期 · 行权价 {fmt_k(x0.strike)} · {int(x0.dte_open)} 天（{md(str(fo.date()))} 起算）",
                    f"推算买一 {x0.bid_open:.2f} ／ 中间价 {x0.mid_open:.2f} ｜ 价差 {x0.spread_pct_open:.0%}",
                    f"每张收 ${x0.bid_open * 100:,.0f} ｜ 未平仓 {int(x0.oi):,} 张"]
        r = rck.loc[t]
        ev_date = pd.Timestamp(events.split(" ")[0]) if (events and "投资者日" in events) else None
        cov = float(x0.cover20_name)
        miss = C[C.status == "该档无腿"].tier.tolist()
        if deferred:                                  # 偏贵、已排定活动之后才可开仓
            n_o, n_a = int(rc_col(r, "band_n_overvalued", "user15_n_overvalued")), int(rc_col(r, "band_n_aggregations", "user15_n_aggregations"))
            notes.append(f"按你的 ±{band:.0%} 口径偏贵：比合理中点高 {r.over_pct:.1%}")
            notes.append(f"复核 {n_a} 种算法中 {n_o} 种 ≥ +{band:.0%}，结论不算稳健")
            notes.append(f"财报 {earn}、{ev_txt}都在开仓之前" if ev_txt else f"财报 {earn}")
            act.append(f"{md(str(ev_date.date()))} 投资者日之前不开新仓" if ev_date is not None else "已排定活动之前不开新仓")
            act += [f"{md(str(fo.date()))} 起卖 {md(x.expiry)} 到期 {fmt_k(x.strike)} 档 {int(x.contracts_20)} 张（覆盖 {cov:.0%}）" for x in cl.itertuples()]
            if miss:
                act.append(f"{'、'.join(miss)}按推算价差或买价不合格，不卖")
            act.append("财报与投资者日之后按实时数据重算价格与张数")
            act.append(stop_txt)
            rating, status_override = "谨慎", f"{md(str(fo.date()))} 起卖"
        else:
            gap_pp = (band - float(r.over_pct)) * 100
            notes.append(f"复核为{r.verdict}：比合理中点高 {r.over_pct:.1%}，离你定的 {band:.0%} 线只差 {gap_pp:.1f} 个百分点" if r.over_pct < band
                         else f"复核为{r.verdict}：比合理中点高 {r.over_pct:.1%}")
            notes.append(f"现价涨过 {x0.stop_main:,.2f} 即按主口径转为偏贵（{ASOF_S} 收盘 {fmt_px(S_)}）")
            notes.append(f"财报 {earn}、{ev_txt}都在开仓之前" if ev_txt else f"财报 {earn}")
            act.append(f"{md(str(ev_date.date()))} 投资者日之前不开新仓" if ev_date is not None else "估值转为偏贵之前不开新仓")
            act += [f"若你认定偏贵：{md(str(fo.date()))} 起卖 {md(x.expiry)} 到期 {fmt_k(x.strike)} 档 {int(x.contracts_20)} 张（覆盖 {cov:.0%}）"
                    for x in cl.itertuples()]
            if miss:
                act.append(f"{'、'.join(miss)}按推算价差或买价不合格，不卖")
            act.append(f"停卖价随读法 {x0.stop_lo:,.2f}–{x0.stop_hi:,.2f}；开仓前按实时报价重算")
    elif shares > 0:                                 # 无推荐腿不能绕过门禁再给参考卖单
        rating, why, status_override = "暂缓", "未找到通过全部门禁的合约", "暂无合格合约"
        contract = ["未给出可执行合约或参考权利金"]
        notes = ["估值偏贵不代表任何期权都值得卖", f"财报 {earn}" + (f"；{ev_txt}" if ev_txt else "")]
        act = ["暂不开新仓，待报价及门禁满足后重算", "不以任意参考行权价替代正式选约", stop_txt]
    else:
        notes.append("6/30 季报持仓里没有这只，不能卖备兑")
        act.append("暂不操作")

    return {"ticker": t, "rating": rating, "status": status_override or STATUS[rating], "why": why, "box": box, "contract": contract,
            "notes": notes, "act": act, "S": S_, "over": over, "stop": stop, "n_legs": int(len(legs)),
            "text": " / ".join(box + contract + notes + act)}


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0e1828;font-family:"PingFang SC","Hiragino Sans GB","Noto Sans SC",sans-serif;color:#e6edf7;width:1800px;padding:22px 24px 16px}
.top{display:flex;align-items:stretch;border:2px solid #2f4a6e;border-radius:12px;background:#132339;margin-bottom:18px}
.title{font-size:44px;font-weight:800;letter-spacing:1px;padding:16px 26px;white-space:nowrap;border-right:2px solid #2f4a6e}
.meta{font-size:18px;line-height:1.7;color:#c6d3e6;padding:14px 22px;display:flex;flex-direction:column;justify-content:center}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}
.card{border:2px solid #2b4466;border-radius:12px;background:#122036;padding:12px;display:flex;flex-direction:column;gap:10px}
.head{display:flex;align-items:center;gap:12px;border:2.5px solid var(--c);border-radius:9px;padding:8px 16px;font-size:28px;font-weight:800;background:#1b2f4b}
.dot{width:24px;height:24px;border-radius:50%;background:var(--c);flex:none}
.box{background:#0b1626;border-radius:8px;padding:10px 16px;font-size:20px;line-height:1.6;font-variant-numeric:tabular-nums}
.sec{padding:0 16px;font-size:19px;line-height:1.6;font-variant-numeric:tabular-nums}
.notes{padding:0 16px;font-size:18px;line-height:1.6;color:#d5deeb;flex:1}
.act{border:2.5px solid var(--c);border-radius:9px;padding:9px 14px;font-size:18px;line-height:1.6;background:#0b1626;font-variant-numeric:tabular-nums}
.act .h{font-weight:700}.act .h b{color:#e6edf7}
.legend{font-size:18px;line-height:1.95;color:#d5deeb;padding:4px 10px}
.legend.two{column-count:2;column-gap:36px}.legend.two div{break-inside:avoid}
.foot{text-align:center;margin-top:14px;font-size:16px;color:#9fb0c8}
.others{margin-top:16px;border:2px solid #2b4466;border-radius:12px;background:#122036;padding:14px 18px}
.others .ttl{font-size:24px;font-weight:800;margin-bottom:10px}
.others .cols{display:grid;grid-template-columns:1fr 1fr;gap:22px}
.others .grp{border:2.5px solid var(--c);border-radius:9px;background:#0b1626;padding:8px 14px}
.others .gh{font-size:20px;font-weight:700;color:#e6edf7;margin-bottom:4px}
.others table{width:100%;border-collapse:collapse;font-size:18px;font-variant-numeric:tabular-nums}
.others th{font-size:15px;font-weight:500;color:#9fb0c8;text-align:right;padding:3px 6px}
.others td{text-align:right;padding:5px 6px;border-top:1px solid #22344f}
.others th:first-child,.others td:first-child{text-align:left}
.others .fn{font-size:15.5px;line-height:1.6;color:#c6d3e6;margin-top:10px}
"""

LEGEND = ["覆盖持仓 20%（30% 时张数约 ×1.5）；1 张 = 100 股",
          "MXL 为机构持仓申报之后新持有，按你告知的 2 万股计算",
          "其余张数按历史机构申报测算，不代表执行账户；开仓前核对实时持仓",
          "期限约一至两个月；每档分别标注完整到期日，跨年度不省略年份",
          "隐含波动：期权价格里含的年化波动，越高权利金越多",
          "年化权利金：买一价 ÷ 现价，按距到期天数折成一年",
          "被行权概率：模型估计到期时股价高于行权价的概率",
          "箭头：从买卖中间价起挂，逐步降到买一价（不低于底线）",
          "底线：模型公允价＋费用，报价变动时也不低于它",
          "合理中点：同业、分析师目标价、现金流折现、本股历史倍数四类取中位数（ENTG、FORM 为深度复核）",
          "例外：NBIS 采用资本与融资专项现金流估值；CRWV 采用营业利润倍数与未来融资桥，两者均为有条件估值，不与通用模型平均",
          "行权锚：方案的合理价上沿，行权价＋权利金都高于它",
          "停卖价：股价 ≤ 合理中点 × 1.1 时不再偏贵（你的 ±10% 口径），停止新卖",
          "行权价须经交易系统认可；下单前用 盈透证券实时报价重算"]


def others_panel(B: pd.DataFrame, cmp_: pd.DataFrame) -> str:
    """不在卡片上的名字：按用户口径的合理与偏便宜两组（user_band.csv），附口径说明与分歧提示。"""
    e = html.escape
    rest = B[~B.index.isin(NAMES)]
    band = float(B.band.iloc[0])
    groups = [("合理", f"估值合理（偏离在 ±{band:.0%} 内）", "#4cb872"), ("偏便宜", f"估值低估（偏离 ≤ −{band:.0%}）", "#4a90d9")]
    if (rest.verdict == "偏贵").any():
        groups.append(("偏贵", "估值偏贵但未确认有覆盖持仓", "#e2a93b"))
    cols = []
    for v, title, col in groups:
        g = rest[rest.verdict == v].sort_values("over", ascending=False)
        trs = "".join(f"<tr><td>{e(t)}</td><td>{fmt_px(r.price_val)}</td><td>{fmt_px(r.fair_mid)}</td><td>{r.over:+.1%}</td>"
                      f"<td>{e(r.spec_verdict)}</td></tr>" for t, r in g.iterrows())
        cols.append(f"<div class='grp' style='--c:{col}'><div class='gh'>{e(title)} · {len(g)} 只</div><table>"
                    "<tr><th>代码</th><th>现价</th><th>合理中点</th><th>偏离</th><th>通用对照</th></tr>" + trs + "</table></div>")
    fn = []
    for t, r in rest.iterrows():
        if r.adr_prem > 0.05:
            fn.append(f"{t} 现价为本地股折算价；存托凭证 收盘 {fmt_px(r.price_quote)} 含 {r.adr_prem:.0%} 溢价，按你的决定不计（计入则偏离 {r.over_quote:+.0%}）")
        c = cmp_.loc[t]
        if str(r.get("special", False)).lower() == "true":
            fn.append(f"{t}：采用{r.dcf_basis}，上述合理中点为有条件主值；不采用旧通用估值")
        elif pd.notna(c.other_session_mid):
            o = r.price_quote / c.other_session_mid - 1
            ov = "偏贵" if o >= band else ("偏便宜" if o <= -band else "合理")
            if ov != r.verdict:
                fn.append(f"{t}：另一会话的专项估值中点 {fmt_px(c.other_session_mid)}（{c.other_session_asof}），按它偏离 {o:+.0%}，为{ov}，两种估值分歧大")
    return (f"<div class='others'><div class='ttl'>其余 {len(rest)} 只：本期不新卖备兑（估值或持仓门禁）</div><div class='cols'>{''.join(cols)}</div>"
            + "".join(f"<div class='fn'>{e(x)}</div>" for x in fn) + "</div>")


RUN_DATE = datetime.now().strftime("%Y-%m-%d")      # 生成日（本地时间）


def render(cards: list[dict], verdict_line: str, title: str, panel: str) -> str:
    e = html.escape
    out = [f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>",
           f"<div class='top'><div class='title'>{e(title)} · 备兑看涨期权行动卡</div>"
           f"<div class='meta'><div>研究：{RUN_DATE} ｜ 行情：{pd.Timestamp(ASOF).month} 月 {pd.Timestamp(ASOF).day} 日美股收盘 ｜ 金额：美元</div>"
           f"<div>{html.escape(verdict_line)}开仓按实时报价，不低于底线</div></div></div><div class='grid'>"]
    for c in cards:
        col = COLORS[c["rating"]]
        lines = lambda xs: "".join(f"<div>{e(x)}</div>" for x in xs)
        act = c["act"]
        out.append(f"<div class='card' style='--c:{col}'><div class='head'><span class='dot'></span>"
                   f"<span>{e(c['ticker'])} – {c['status']}</span></div>"
                   f"<div class='box'>{lines(c['box'])}</div><div class='sec'>{lines(c['contract'])}</div>"
                   f"<div class='notes'>{lines(c['notes'])}</div>"
                   f"<div class='act'><div class='h'><b>行动：</b>{e(act[0])}</div>{lines(act[1:])}</div></div>")
    span = (3 - len(cards) % 3) if len(cards) % 3 else 3          # 说明卡占满最后一行余下的格
    lcls = "legend two" if span >= 2 else "legend"
    out.append(f"<div class='card' style='--c:#4a90d9;grid-column:span {span}'><div class='head'><span class='dot'></span><span>统一口径与使用条件</span></div>"
               f"<div class='{lcls}'>{''.join(f'<div>{e(x)}</div>' for x in LEGEND)}</div></div>")
    out.append("</div>" + panel + "<div class='foot'>来源：芝加哥期权交易所延迟报价、美国证监会申报、雅虎财经一致预期；估值、底线、被行权概率为本项目模型。报价非实时，未下单。</div>")
    out.append("</body></html>")
    return "".join(out)


def crop_to_content(png: Path, bg=(14, 24, 40), pad: int = 30):
    """截图窗口取高，再裁到最后一行非背景像素 + pad（内容高度随文字变化，不手调窗口高度）。"""
    from PIL import Image
    im = Image.open(png).convert("RGB")
    a = np.asarray(im).astype(int)
    rows = np.where((np.abs(a - np.array(bg)).sum(axis=2) > 12).any(axis=1))[0]
    im.crop((0, 0, im.width, min(im.height, int(rows.max()) + pad))).save(png)


def main():
    NAMES[:] = card_names()
    rec, man, vol, cmp_, rck, pos, upd = load()
    cards = [card(t, rec, man, vol, cmp_, rck, pos, upd) for t in NAMES]
    cards.sort(key=lambda c: (RATING_ORDER[c["rating"]], NAMES.index(c["ticker"])))
    OUT.mkdir(parents=True, exist_ok=True)
    B = band_tbl()
    band = float(B.band.iloc[0])
    over = [t for t in NAMES if B.loc[t, "verdict"] == "偏贵"]
    cn = "零一二三四五六七八九十"
    n_cn = cn[len(over)] if len(over) < len(cn) else str(len(over))
    names_cn = cn[len(NAMES)] if len(NAMES) < len(cn) else str(len(NAMES))
    title = f"{names_cn}只偏贵股" if len(over) == len(NAMES) else f"{names_cn}只股票"
    flips = [t for t in over if t in rck.index and float(B.loc[t, "over"]) < 0.15] if ASOF == "2026-10-02" else []   # 10-02：按旧 ±15% 不算、按 ±10% 才偏贵
    rest = [f"{t} 为{B.loc[t, 'verdict']}" for t in NAMES if t not in over]
    verdict_line = (f"按你的 ±{band:.0%} 口径{n_cn}只偏贵" + (f"（{'、'.join(flips)} 由此转为偏贵）" if flips else "")
                    + ("；" + "、".join(rest) if rest else "") + "。")
    if any(abs(float(B.loc[t, "price_quote"]) / float(B.loc[t, "price_val"]) - 1) > 1e-9 for t in NAMES):
        LEGEND.insert(1, "TSM 按台股折算价估值，不计 存托凭证 溢价（你 10-04 的决定）；停卖价已折成 存托凭证 报价")
    stale = [t for t in B.index if "quote_asof" in pd.read_parquet(ROOT / "data" / "cc14" / "chains" / ASOF / f"{t}.parquet").columns]
    if stale:
        LEGEND.insert(1, f"{'、'.join(stale)} 缺 {md(ASOF)} 有效期权报价：已清空旧行情，不选约；取得最新报价后重算")
    (OUT / "cards.html").write_text(render(cards, verdict_line, title, others_panel(B, cmp_)), encoding="utf-8")
    pd.DataFrame(cards).drop(columns=["box", "contract", "notes", "act"]).to_csv(OUT / "cards_data.csv", index=False)
    png = OUT / f"cards_{ASOF}.png"
    subprocess.run([str(CHROME), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                    "--window-size=1800,3400", f"--screenshot={png}", (OUT / "cards.html").as_uri()],
                   check=True, capture_output=True, timeout=120)
    crop_to_content(png)
    man_ = {"script": "src/cc14/sell/cards.py", "script_sha256": sha(Path(__file__)), "asof": ASOF, "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "inputs": {k: {"path": str(p.relative_to(ROOT)), "sha256": sha(p)} for k, p in INPUTS.items()},
            "outputs": [str((OUT / x).relative_to(ROOT)) for x in ("cards.html", "cards_data.csv", png.name)]}
    (OUT / "run_manifest.json").write_text(json.dumps(man_, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in cards:
        print(c["ticker"], c["status"], "|", c["text"])
    print("written", png.relative_to(ROOT))


if __name__ == "__main__":
    main()
