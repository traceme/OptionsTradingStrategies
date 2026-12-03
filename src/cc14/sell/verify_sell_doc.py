"""verify_sell_doc：cc14-sell 最终文档的数字对账（规格 research/cc14/sell/SPEC.md v0.2 §4）。

对象：research/CC14_SELL_PLAN.md；登记表 research/cc14/sell/doc_numbers.md（两者由 src/cc14/sell/doc/build_doc.py 从模板生成）。
本脚本不 import 生成脚本，只按登记表的“机读条件”与源文件独立复核：

1. 来源复核：每一条登记从来源现场重算。
   csv：按筛选条件（等值、列表、比较运算、包含、非空）取行，按聚合取值，按格式键重写，须与登记的“文档中的写法”逐字相同；
   json：按键路径取值后同样重写；calc：两个取值做运算后重写（可嵌套）；
   vstop：逐价估值停止价，本脚本逐分向下扫描独立重算（V1 分位用排序后二分计数，V3 用阈值增速下的 DCF 值与 EV(P) 比较，不解 g*）；
   sched：逐腿下单顺序，本脚本按 §5 第 3 条的规则从 recommendations.csv、schedule.csv 等独立重排；
   text：来源文件中须有一行同时含原文与定位字样，写法中的每个数字都须在该行出现（百分数按 ×100、÷100 也算）。
1b. 独立重算：来源是 plan 输出、且本脚本有独立实现的列，逐行重算后按同一聚合与格式键重写，须与文档写法逐字相同：
   management.csv 的估值停止价、相对现价、决定项与改变的项（逐分扫描五项；V1 分位用排序后二分计数，V3 用阈值增速下的 DCF 值与 EV(P) 比较，不解 g*）；
   schedule.csv 的逐腿张数、阶段、目标、累计、覆盖与顺延截止日（交易日、暂停日按日历与事件表、§5 第 3 条的规则重排）；
   stress.csv 的 R_own（日价格重算）、R_stress、压力现价、每张与合计损失、bp、名字预算与倍数、所需 D11、覆盖（R_pool 与 T 取 plan 输出）；
   gates.csv 的状态、内容、确认人、证据与 G1 所需股数（直接读 cc14 筛选与核实阶段的闸门表，股数按推荐张数重算）；
   v5_rolling_stop.csv 的均线、一年前价、均线 × 倍数、当天综合与停止价（复权日价格按日重算后逐分扫描）；
   rerun_triggers.csv 的现值、翻转门槛（须出现在翻转条件里）、翻转前后的项与综合、是否须重跑（卖出名字的非申报行一律否：目标价、
   一致预期与均线变化由 --reprice 按当日输入重算停止价）；
   reprice_examples.csv 的目标价算例（第一个下单日、中点目标价与中点现价、加与不加 --pt 的综合与停止价，逐分扫描重算）；
   price_table.csv 的格点、冲击后现价、停止格与 K < S′；recommendations.csv 的 IV 下降容忍度最小值、定价免跑条件、
   停止价是否随 V4 或 V5 移动（10-02 与滚动日的决定项）与免跑 --reprice 标记。
   估值复核（research/cc14/sell/recheck/recheck.csv）：合理价中点、区间与结论按四个家族合理价重算（中位数、最低、最高，用户口径 RC_BAND）；
   复核后偏贵的名字（复核偏贵、本项综合不是偏贵、有持股）的停止价逐分扫描复核口径重算，目标价门槛按分析师家族重算；
   plan 的 recheck_names.csv（结论、停止价、不开新仓截止日与其后第一个交易日、到期个数与月度周度、窗口内到期与 OI）、
   recheck_rules.csv（规则改动改变的名字，从方法检讨的变体判定、组合与用户口径下的中点独立比较；中点判定按 RC_BAND 从高估幅度重算）逐行重算；
   recheck_conditional.csv（复核仍判合理的名字认定偏贵时的条件方案，与推迟开仓名字的参考腿）：可开仓日、到期与 DTE、交易日数、推算 IV、远期、
   delta、mid、bid、档、⌊25%·OI⌋、K + bid 相对锚，给定所选腿后的张数分配、缺口与覆盖，只改一处、判高估读法的停止价（从 recheck_grid.csv 逐分重算），
   以及主口径的停止价（中点 × (1 + RC_BAND) 以下的最高一分）。
   推迟开仓（plan.py 规则 13）：卖出名字在 10-02 曲面窗口内的每个到期，到期前（含）最早的已排定活动之后第一个交易日都晚于该到期的顺延截止日，
   从曲面、事件表、财报表与交易日历独立重算；recommendations.csv 推迟开仓行的可开仓日、活动截止日、窗口到期与顺延截止日按此重算。
   用户口径表（research/cc14/sell/user_band/user_band.csv）：从方法复核的估计（fair_values.csv，只用 in_pool）按四个家族分组（家族内中位数、
   再取中位数）、估值复核的主口径（recheck.csv 的四个家族）与估值的报价（composite.csv）独立重算现价、家族合理价、中点、偏离、判定、
   不含 DCF 的三家族中位数与偏离、报价口径的偏离与 ADR 溢价。
   模型价（底价、mid、IV 下降容忍度的每格值、R_pool）不重算。
2. 位置查找：表格条目到“表号 + 行名 + 列名”的单元格里查找；行内条目到登记的每个章节里查找（章节取到下一个同级或更高级标题为止，
   章节内的表格先置空）。查找的是“左侧语境 + 写法 + 右侧语境”逐字相连，写法后面不能紧接其他数字。
3. 未登记数字：文档每一行去掉该位置登记过的写法与允许清单（章节号、表号、标签、日期、反引号内容等）后，不得再有阿拉伯数字。
4. 结构：没有残留的 {{占位符}}；没有破折号（— 与不在两个字母数字之间的 –）；标题不重复；登记表条目数与表头声明一致；
   文首有规格 §4 要求的标注；二级标题依次为 §0 到 §7 且含规格 §4 的章节名；不出现“值不值得”的讨论（只允许“不再讨论值不值得卖”一类的声明）。
5. 反引号里的路径都存在（相对项目根；含 <T>、* 的按通配查找）。
6. 覆盖：规格 §0 列出的 18 只，在表 0.3、表 1.1、表 2.1、表 2.2、表 5.1 各占一行，§2.3 各有一段，§4 各有一张卡片或一行“本期不卖新 call”。
7. 名单一致：§4 的卡片名字 = 估值综合为“偏贵”、或估值复核重算为偏贵，且 13F 股数大于 0 的名字（从 composite.csv、recheck.csv 与 positions.csv 独立重算）；
   表 0.1 与各卡片 a 表的合约 = recommendations.csv 中本项估值、状态“推荐”的合约；表 0.2 的有量单数 = schedule.csv 中张数大于 0 的行数；
   价格表的列名 = plan 运行清单 params.shocks；表 0.2 的有量单数 = 独立重排的逐腿顺序中张数大于 0 的单数，暂停行 = schedule.csv 的名字 × 暂停日；
   §0.1 写有每只卖出名字的逐价停止价；schedule.csv 的（日期, 合约）与独立重排一致；price_table.csv 每个合约的格点 = 由停止价重排的格点。
8. 上游一致：data、fund、options、valuation、plan 五个阶段的运行清单记录的输入、代码与输出 sha256 与现场文件一致
   （options 记录的 composite.csv 若与现场不同，须 plan 运行清单 fair_range_check 记有同一 sha256 且 fair_hi_match 为“是”，记为说明）；
   登记表运行清单记录的输入 sha256 与现场一致（文档由现行输入生成）。

输出：research/cc14/V_status_verify_sell_doc.json（status、各类检查计数、失败明细、说明、输入 sha256）。
退出码：0 全部通过；1 有失败。只读：除上述状态文件外不写任何文件。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/verify_sell_doc.py
  可选 --doc --registry --out（测试用）。
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import data as SD  # noqa: E402
ASOF_D, ASOF_S = str(SD.ASOF.date()), SD.d()   # 本期收盘日（cc14.sell.data.WEEKS 的最后一个）：YYYY-MM-DD 与 MM-DD
DOC = ROOT / "research" / "CC14_SELL_PLAN.md"
REG = ROOT / "research" / "cc14" / "sell" / "doc_numbers.md"
OUT = ROOT / "research" / "cc14" / "V_status_verify_sell_doc.json"
MINUS = "−"
PATH_EXT = (".md", ".csv", ".py", ".json", ".parquet", ".sh", ".txt")
MARK = f"研究，不下单；股票价格基准为 {ASOF_D} 收盘，期权来源与报时限制见本周最终行动卡；下单前用 IB 实时报价按挂单价格表重核。"
SECTIONS = ["结论", "数据刷新", "估值判定", "怎么卖最好", "逐名方案", "下单与持仓管理规程", "风险与局限", "文件与复算"]
STAGES = ["data", "fund", "options", "valuation", "plan"]


# ============================================================== 格式（与生成脚本同义，独立实现）
def fnum(v, nd, scale=1.0, sign=False, suffix="", comma=True):
    x = float(v) * scale
    if not math.isfinite(x):
        raise ValueError("非有限值")
    if sign and x != 0:
        k = nd
        while round(abs(x), k) == 0 and k < nd + 4:
            k += 1
        body = f"{abs(x):,.{k}f}" if comma else f"{abs(x):.{k}f}"
        return ("+" if x > 0 else MINUS) + body + suffix
    body = f"{abs(x):,.{nd}f}" if comma else f"{abs(x):.{nd}f}"
    if x < 0 and re.search(r"[1-9]", body):
        return MINUS + body + suffix
    return body + suffix


def truth(v):
    return str(v) in ("True", "true", "1", "1.0")


WORDS = {
    "yn": lambda v: "是" if truth(v) else "否",
    "cross": lambda v: "跨" if truth(v) else "不跨",
    "mo": lambda v: "标准月度" if truth(v) else "周度",
    "est": lambda v: {"estimated": "估计", "scheduled": "已确认", "declared": "已宣告"}[str(v)],
    "evt": lambda v: {"investor_day": "公司主办的投资者日", "investor_conference": "管理层出席投资者会议"}[str(v)],
}


def fmt(key, v):
    m = re.fullmatch(r"(s?)([fp])(\d)", key)
    if m:
        sign, kind, nd = m.group(1) == "s", m.group(2), int(m.group(3))
        return fnum(v, nd, 100 if kind == "p" else 1, sign, "%" if kind == "p" else "")
    if key == "mf1":
        return fnum(v, 1, 1e-6)
    if key == "i":
        return fnum(round(float(v)), 0)
    if key == "raw":
        return str(v)
    if key == "date":
        return str(v)[:10]
    if key == "join":
        return "、".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v).replace(" ", "、")
    if key == "n":
        return str(len(v))
    if key in WORDS:
        return WORDS[key](v)
    raise KeyError(f"未知格式键 {key}")


# ============================================================== 取值（独立实现）
_CSV, _JSON, _TXT = {}, {}, {}
SOURCES: set[str] = set()


def load_csv(rel):
    if rel not in _CSV:
        _CSV[rel] = pd.read_csv(ROOT / rel, low_memory=False)
        SOURCES.add(rel)
    return _CSV[rel]


def load_json(rel):
    if rel not in _JSON:
        _JSON[rel] = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        SOURCES.add(rel)
    return _JSON[rel]


def load_txt(rel):
    if rel not in _TXT:
        _TXT[rel] = (ROOT / rel).read_text(encoding="utf-8").splitlines()
        SOURCES.add(rel)
    return _TXT[rel]


def select(df, where):
    keep = [True] * len(df)
    for k, cond in where.items():
        col = df[k].tolist()
        for i, x in enumerate(col):
            if not keep[i]:
                continue
            isna = missing(x)
            if isinstance(cond, dict):
                for op, y in cond.items():
                    if op in ("gt", "ge", "lt", "le"):
                        try:
                            xv = float(x)
                        except (TypeError, ValueError):
                            keep[i] = False
                            break
                        if math.isnan(xv) or not {"gt": xv > y, "ge": xv >= y, "lt": xv < y, "le": xv <= y}[op]:
                            keep[i] = False
                    elif op == "ne":
                        keep[i] = keep[i] and str(x) != str(y)
                    elif op == "notna":
                        keep[i] = keep[i] and ((not isna) if y else isna)
                    elif op == "contains":
                        keep[i] = keep[i] and (str(y) in str(x))
                    else:
                        raise ValueError(f"未知运算 {op}")
            elif isinstance(cond, list):
                keep[i] = str(x) in {str(y) for y in cond}
            elif isinstance(cond, bool):
                keep[i] = str(x) == str(cond)
            elif isinstance(cond, (int, float)):
                try:
                    keep[i] = abs(float(x) - cond) < 1e-9
                except (TypeError, ValueError):
                    keep[i] = False
            else:
                keep[i] = str(x) == str(cond)
    return df[keep]


def missing(x):
    return x is None or (isinstance(x, float) and math.isnan(x)) or (not isinstance(x, str) and bool(pd.isna(x)))


def finite(x):
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def value_of(spec):
    kind = spec["kind"]
    if kind == "csv":
        sub = select(load_csv(spec["file"]), spec.get("where", {}))
        col, agg = spec["col"], spec.get("agg")
        if agg is None:
            if len(sub) != 1:
                raise KeyError(f"匹配 {len(sub)} 行")
            v = sub.iloc[0][col]
            if not isinstance(v, str) and pd.isna(v):
                raise ValueError("值为空")
            return v.item() if hasattr(v, "item") else v
        if agg == "count":
            return len(sub)
        if len(sub) == 0:
            raise KeyError("0 行")
        xs = sub[col].tolist()
        if agg == "list":
            out = []
            for x in xs:
                if missing(x):
                    continue
                if str(x) not in out:
                    out.append(str(x))
            return "、".join(out)
        if agg == "nunique":
            return len({x for x in xs if not missing(x)})
        if agg in ("maxstr", "minstr"):
            ss = [str(x) for x in xs if not missing(x)]
            return max(ss) if agg == "maxstr" else min(ss)
        nums = [float(x) for x in xs if finite(x)]
        if not nums:
            raise ValueError("没有数值")
        if agg == "max":
            return max(nums)
        if agg == "min":
            return min(nums)
        if agg == "sum":
            return sum(nums)
        if agg == "mean":
            return sum(nums) / len(nums)
        raise ValueError(f"未知聚合 {agg}")
    if kind == "json":
        o = load_json(spec["file"])
        for p in spec["path"]:
            o = o[p]
        return o
    if kind == "calc":
        a, b = float(value_of(spec["a"])), float(value_of(spec["b"]))
        op = spec["op"]
        return {"div": lambda: a / b, "sub": lambda: a - b, "add": lambda: a + b, "mul": lambda: a * b,
                "absdiv": lambda: abs(a) / b, "max": lambda: max(a, b), "min": lambda: min(a, b),
                "avg": lambda: (a + b) / 2, "divm1": lambda: a / b - 1, "mulexp": lambda: a * math.exp(b),
                "div1p": lambda: a / (1 + b), "div1m": lambda: a / (1 - b)}[op]()
    if kind == "_const":
        return spec["v"]
    if kind == "vstop":
        return vstop_field(spec["ticker"], spec["field"])
    if kind == "sched":
        return sched_field(spec)
    raise ValueError(kind)


# ============================================================== 逐价估值（独立实现：逐分扫描；V3 用阈值增速下的 DCF 值与 EV(P) 比较）
VSTOP_SRC = ["data/cc14/valuation/snapshot.csv", "research/cc14/sell/valuation/lenses.csv", "research/cc14/sell/valuation/reverse_dcf.csv",
             "research/cc14/sell/valuation/v1_history.csv", "research/cc14/sell/valuation/run_manifest.json",
             "research/cc14/sell/valuation/composite.csv"]
LABS = ("V1", "V2", "V3", "V4", "V5")
_VS = {}

# ============================================================== 估值复核（独立实现：四个家族合理价的中位数，用户口径 RC_BAND）
RC_F = "research/cc14/sell/recheck/recheck.csv"
RC_FAMS = ("fam_peer_fair", "fam_analyst_fair", "fam_mktdcf_fair", "fam_hist_fair")
RC_BAND = 0.10          # 用户口径：现价相对合理价中点 ±RC_BAND（CLAUDE.md 登记表 2026-10-04，取代 09-28 的口径）
RC_LAB = "复核"


def _med(xs):
    xs = sorted(float(x) for x in xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def rc_band(over):
    return "偏贵" if over >= RC_BAND else ("偏便宜" if over <= -RC_BAND else "合理")


BAND_LENS = f"用户 ±{RC_BAND * 100:g}% 口径"      # management.csv 的 valuation_stop_lens、rerun_triggers.csv 的 basis（用户 2026-10-04 决定）
SPEC_BASIS = "规格综合（参考）"


def _pt_pair(t):
    """用户口径分析师家族的两个输入（报价口径）与折算系数 q2v：复核主口径的名字取 recheck.csv 的 pt_mean、pt_median（q2v = 1）；
    其余取方法复核 fair_values.csv（in_pool）的 F4_pt_mean、F5_pt_median，q2v = 估值口径现价 ÷ 报价口径现价。"""
    u = ub_name(t)
    if t in ("NBIS", "CRWV"):
        return float("nan"), float("nan"), 1.0
    if u["source"] == "估值复核主口径":
        r = _row(RC_F, t)
        return float(r["pt_mean"]), float(r["pt_median"]), 1.0
    fv = load_csv("research/cc14/sell/recheck/method/fair_values.csv")
    g = fv[(fv["ticker"] == t) & fv["in_pool"].map(truth)]
    get = lambda k: float(g[g["estimator"] == k].iloc[0]["fair"]) if (g["estimator"] == k).any() and not missing(g[g["estimator"] == k].iloc[0]["fair"]) else float("nan")  # noqa: E731
    return get("F4_pt_mean"), get("F5_pt_median"), u["price_val"] / u["price_quote"]


def band_fams(t, ov=None):
    u = ub_name(t)
    fam = {k: u[f"fam_{k}_fair"] for k in ("peer", "analyst", "dcf", "hist")}
    ov = ov or {}
    if "pt" in ov or "ptmed" in ov:
        pm, pmed, q = _pt_pair(t)
        xs = [float(ov.get("pt", pm)) * q, float(ov.get("ptmed", pmed)) * q]
        xs = [x for x in xs if finite(x)]
        fam["analyst"] = _med(xs) if xs else float("nan")
    return fam


def band_mid(t, ov=None):
    """用户 ±RC_BAND 口径的合理中点：可得家族合理价的中位数（家族取 ub_name 的独立重算；ov 的 pt、ptmed 替换分析师家族）。"""
    return _med([v for v in band_fams(t, ov).values() if finite(v)])


def band_scan(t, ov=None, spot=None):
    """用户口径的结论与停止价（估值口径现价）：停止价 = 合理中点 × (1 + RC_BAND) 以下的最高一分（逐分向下核对，_stop_below）。"""
    u = ub_name(t)
    S = u["price_val"] if spot is None else float(spot)
    mid = band_mid(t, ov)
    v0 = rc_band(S / mid - 1)
    px = _stop_below(mid)
    vs = rc_band(px / mid - 1)
    return {"lens_S": [v0], "verdict_S": v0, "flips": {BAND_LENS: px}, "stop_px": px, "p0": u["price_val"], "S": S, "labs": (BAND_LENS,),
            "stop_verdict": vs, "lens_stop": [vs], "stop_lens": BAND_LENS, "stop_vs_S": px / S - 1, "fair_mid": mid}


def rc_mid(t, pt=None):
    r = _row(RC_F, t)
    fam = [float(r[c]) for c in RC_FAMS]
    if pt is not None:
        fam[1] = _med([float(pt), float(r["pt_median"])])
    return _med(fam)


def rc_names():
    """复核后偏贵：复核重算为偏贵、本项综合不是偏贵、13F 股数大于 0。"""
    sh = {r["ticker"]: float(r["shares_13f"]) for _, r in load_csv(POS_F).iterrows()}
    cmp_ = {r["ticker"]: r["verdict"] for _, r in load_csv("research/cc14/sell/valuation/composite.csv").iterrows()}
    out = []
    for _, r in load_csv(RC_F).iterrows():
        t = r["ticker"]
        if rc_band(float(r["price"]) / rc_mid(t) - 1) == "偏贵" and cmp_.get(t) != "偏贵" and sh.get(t, 0) > 0:
            out.append(t)
    return out


def rc_row(row, col):
    t = row["ticker"]
    fam = [float(row[c]) for c in RC_FAMS]
    mid = _med(fam)
    v = {"fair_mid": mid, "fair_low": min(fam), "fair_high": max(fam), "over_pct": float(row["price"]) / mid - 1,
         "verdict": rc_band(float(row["price"]) / mid - 1), "ticker": t}
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


def rc_day_scan(t, pt=None, spot=None):
    """复核口径的停止价：偏贵时从现价逐分向下找第一个不再偏贵的价；否则向上找第一个偏贵价的前一分。"""
    S0 = float(_row(RC_F, t)["price"])
    S = S0 if spot is None else float(spot)
    m = rc_mid(t, pt)
    f = lambda px: rc_band(px / m - 1)  # noqa: E731
    c0 = f(S)
    out = {"lens_S": [c0], "verdict_S": c0, "flips": {}, "stop_px": float("nan"), "p0": S0, "S": S, "labs": (RC_LAB,)}
    if c0 == "偏贵":
        c = int(round(S * 100)) - 1
        while c >= math.ceil(0.5 * S * 100):
            if f(c / 100) != "偏贵":
                out.update(stop_px=c / 100, stop_verdict=f(c / 100), lens_stop=[f(c / 100)], stop_lens=RC_LAB)
                out["flips"][RC_LAB] = c / 100
                break
            c -= 1
    else:
        c = int(round(S * 100))
        while c < math.ceil(1.5 * max(S0, S) * 100) and f((c + 1) / 100) != "偏贵":
            c += 1
        out.update(stop_px=c / 100, stop_verdict=f(c / 100), lens_stop=[f(c / 100)], stop_lens=RC_LAB if f((c + 1) / 100) != f(c / 100) else "")
    if finite(out["stop_px"]):
        out["stop_vs_S"] = out["stop_px"] / S - 1
    return out


def verdict_fn(t):
    """估值口径价格 → 用户口径结论（卖出名字的停卖与价格表一律按此，用户 2026-10-04 决定）。"""
    m = band_mid(t)
    return lambda px: rc_band(px / m - 1)


def _row(rel, t):
    df = load_csv(rel)
    sub = df[df["ticker"] == t]
    if len(sub) != 1:
        raise KeyError(f"{rel} {t}：{len(sub)} 行")
    return sub.iloc[0]


def _v1(par, sorted_hist, med, cur):
    if not finite(cur) or len(sorted_hist) < par["v1_min_points"]:
        return "无"
    import bisect
    pct = bisect.bisect_right(sorted_hist, cur) / len(sorted_hist) * 100.0
    return "贵" if (pct >= par["v1_pct_hi"] and cur / med - 1.0 >= par["v1_over_median"]) else "中性"


def _dcf(rev0, g, m, w, gT, n):
    tot, fcf = 0.0, 0.0
    for k in range(1, n + 1):
        fcf = rev0 * (1.0 + g) ** k * m
        tot += fcf / (1.0 + w) ** k
    return tot + fcf * (1.0 + gT) / (w - gT) / (1.0 + w) ** n


def _comp(vs, v5):
    avl = [x for x in vs if x != "无"]
    ne, nc = avl.count("贵"), avl.count("便宜")
    return ("数据不足" if len(avl) < 2 else "偏贵" if (ne >= 3 or (ne == 2 and v5 == "成立"))
            else "偏便宜" if (nc >= 2 and ne == 0) else "合理")


def _inputs(t):
    """逐价估值的输入（只读估值阶段的输出与快照）。"""
    man = load_json("research/cc14/sell/valuation/run_manifest.json")
    par, asof = man["parameters"], man["asof"]
    if abs(float(_row("research/cc14/sell/valuation/composite.csv", t)["quote_over_val"]) - 1) > 1e-12:
        raise ValueError("报价口径与估值口径不同")
    sn, ln, rd = (_row(f, t) for f in VSTOP_SRC[:3])
    h = load_csv("research/cc14/sell/valuation/v1_history.csv")
    h = h[(h["ticker"] == t) & (h["valid"].astype(str) == "True") & (h["date"].astype(str).str[:10] < str(asof)[:10])]
    es = sorted(float(x) for x in h["ev_sales"] if finite(x))
    pe = sorted(float(x) for x in h["pe"] if finite(x))
    med = lambda xs: (xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2) if xs else float("nan")  # noqa: E731
    ret, pxa = float(ln["v5_ret252"]), float(ln["v5_px"])
    return {"par": par, "es": es, "pe": pe, "es_med": med(es), "pe_med": med(pe), "pos_share": len(pe) / len(h) if len(h) else 0.0,
            "p0": float(sn["price_local"]), "ev1_0": float(sn["ev_local"]), "sh1": float(sn["shares_used"]),
            "evs0": float(sn["ev_sales_ttm_local"]), "pe0": float(sn["pe_ttm_local"]) if finite(sn["pe_ttm_local"]) else float("nan"),
            "ev0": float(rd["ev_ifc_local"]), "shi": float(rd["shares_ifc"]), "rev0": float(rd["rev0_ttm"]), "m": float(rd["fcf_margin_ss"]),
            "w": float(rd["wacc"]), "gT": float(rd["g_terminal"]), "n": int(rd["years"]), "gc": float(rd["g_cons"]),
            "res0": float(ln["v2_resid"]), "pt": float(ln["v4_pt_mean"]), "sma": float(ln["v5_sma200"]), "pxa": pxa,
            "p252": pxa / (1 + ret) if finite(ret) else float("nan")}


def _lens_fn(t, ov=None):
    """价格 px → (V1–V5, 综合)。ov 覆盖价格以外的输入：pt、gc、sma、p252、dres（V2 残差平移）。"""
    o = dict(_inputs(t))
    o.update(ov or {})
    par = o["par"]
    ok3 = o["m"] > 0 and o["rev0"] > 0 and o["w"] > o["gT"]
    thr = [_dcf(o["rev0"], par["v3_g_abs"], o["m"], o["w"], o["gT"], o["n"])] if ok3 else []
    if ok3 and finite(o["gc"]) and o["gc"] > 0:
        thr.append(_dcf(o["rev0"], par["v3_g_mult"] * o["gc"], o["m"], o["w"], o["gT"], o["n"]))
    p0 = o["p0"]

    def f(px):
        a = _v1(par, o["es"], o["es_med"], o["evs0"] * (o["ev1_0"] + (px - p0) * o["sh1"]) / o["ev1_0"])
        b = _v1(par, o["pe"], o["pe_med"], o["pe0"] * px / p0) if (finite(o["pe0"]) and o["pos_share"] >= par["v1_pe_min_pos_share"]) else "无"
        av = [x for x in (a, b) if x != "无"]
        v1 = "无" if not av else ("贵" if all(x == "贵" for x in av) else "中性")
        ev = o["ev0"] + (px - p0) * o["shi"]
        r = o["res0"] + o.get("dres", 0.0) + math.log(ev / o["ev0"])
        v2 = "贵" if r >= par["v2_hi"] else ("便宜" if r <= par["v2_lo"] else "中性")
        v3 = "无" if not (ok3 and ev > 0) else ("贵" if any(ev >= x for x in thr) else "中性")
        ptm = o["pt"]
        v4 = "无" if not (finite(ptm) and ptm > 0) else ("贵" if px > ptm else ("便宜" if px < par["v4_cheap"] * ptm else "中性"))
        if finite(o["sma"]) and finite(o["p252"]):
            q = o["pxa"] * px / p0
            v5 = "成立" if (q / o["sma"] >= par["v5_mult"] and q / o["p252"] - 1 >= par["v5_ret"]) else "不成立"
        else:
            v5 = "无"
        vs = [v1, v2, v3, v4]
        return vs + [v5], _comp(vs, v5)
    return f, p0


def spec_scan(t, ov=None, spot=None):
    """给定输入（ov）与现价（默认 10-02 收盘）：综合与停止价。偏贵时从现价逐分向下找第一个不再偏贵的价（最低到一半现价）；
    不是偏贵时从现价逐分向上找第一个偏贵的价，停止价为其低一分（最高到 2 × max(本期收盘, 现价)）；未找到则记 NaN。
    决定项 = 停止价与其上一分之间改变的项；flips = 向下扫描时每项首次改变的价。"""
    f, p0 = _lens_fn(t, ov)
    S = p0 if spot is None else float(spot)
    L0, c0 = f(S)
    out = {"lens_S": L0, "verdict_S": c0, "flips": {}, "stop_px": float("nan"), "p0": p0, "S": S}
    if c0 == "偏贵":
        c, lo = int(round(S * 100)) - 1, math.ceil(0.5 * S * 100)
        prev = f(round(S * 100) / 100)[0]
        while c >= lo:
            L, v = f(c / 100)
            for k, lab in enumerate(LABS):
                if L[k] != L0[k] and lab not in out["flips"]:
                    out["flips"][lab] = c / 100
            if v != "偏贵":
                out.update(stop_px=c / 100, stop_verdict=v, lens_stop=L, stop_lens="、".join(lab for lab, a, b in zip(LABS, L, prev) if a != b))
                break
            prev = L
            c -= 1
    else:
        c, hi = int(round(S * 100)), int(round(2 * max(p0, S) * 100))
        L, v = f(c / 100)
        while c < hi:
            L2, v2 = f((c + 1) / 100)
            if v2 == "偏贵":
                out.update(stop_px=c / 100, stop_verdict=v, lens_stop=L,
                           stop_lens="、".join(lab for lab, a, b in zip(LABS, L, L2) if a != b))
                break
            L, v, c = L2, v2, c + 1
        # 扫描耗尽不是翻转；保留 NaN，禁止把上限当成门槛。
        if not finite(out["stop_px"]):
            out.update(stop_verdict=c0, lens_stop=L0, stop_lens="")
    if finite(out["stop_px"]):
        out["stop_vs_S"] = out["stop_px"] / S - 1
    return out


def vstop_scan(t):
    """卖出名字的估值停止价（用户口径，band_scan）。规格五项的逐价停止价只作参考，见 spec_scan。"""
    if t not in _VS:
        _VS[t] = band_scan(t)
    return _VS[t]


def vstop_field(t, field):
    r = vstop_scan(t)
    if field in ("stop_px", "stop_vs_S", "stop_verdict", "stop_lens"):
        return r[field]
    if field == "changes":
        return "、".join(f"{lab} {a}→{b}" for lab, a, b in zip(r.get("labs", LABS), r["lens_S"], r["lens_stop"]) if a != b)
    if field == "lens_S":
        return "、".join(r["lens_S"])
    if field.startswith("flip."):
        return r["flips"][field[5:]]
    raise ValueError(field)


# ============================================================== 逐腿下单顺序（独立实现：交易日、暂停日都从日历与事件表重排）
PLAN_MAN = "research/cc14/sell/plan/run_manifest.json"
REC_F = "research/cc14/sell/plan/recommendations.csv"
POS_F = f"data/cc14/refresh/{ASOF_D}/positions.csv"
CAL_F = f"data/cc14/refresh/{ASOF_D}/trading_calendar.csv"
EVC_F = f"data/cc14/refresh/{ASOF_D}/event_calendar.csv"
NXE_F = "research/cc14/sell/data/next_earnings.csv"
ADOPT = "本项估值（采用）"
_SCH = {}


def sessions():
    cal = load_csv(CAL_F)
    return sorted(str(d)[:10] for d, f in zip(cal["date"], cal["is_session"]) if int(f) == 1)


def rec_main():
    rec = load_csv(REC_F)
    return rec[(rec["scenario"] == ADOPT) & (rec["status"] == "推荐")]


def sched_build():
    if _SCH:
        return _SCH
    rec = rec_main()
    man = load_json(PLAN_MAN)
    asof = str(man["params"]["asof"])[:10]
    days = [x for x in sessions() if x > asof][: int(man["params"]["n_days"])]
    pos = {r["ticker"]: float(r["shares_13f"]) for _, r in load_csv(POS_F).iterrows()}
    evc = load_csv(EVC_F)
    btypes = set(man["params"]["block_event_types"])
    legs, cover, ends = {}, {}, {}
    for t in rec["ticker"].unique():
        g = rec[rec["ticker"] == t].sort_values("order_rank")
        e = str(g["expiry"].max())[:10]
        bl = sorted(str(d)[:10] for d, tk, ty in zip(evc["date"], evc["ticker"], evc["type"]) if tk == t and ty in btypes and asof < str(d)[:10] <= e)
        blk = bl[0] if bl else None
        rows = [dict(contract=r["contract"], lo=int(r["contracts_20"]), hi=int(r["contracts_30"]), cap=int(r["daily_cap"]),
                     rank=int(r["order_rank"]), fill="高于 ask" not in str(r["fill_status"])) for _, r in g.iterrows()]
        got = {x["contract"]: 0 for x in rows}
        for d in days:
            for x in rows:
                c = x["contract"]
                if blk is not None and d <= blk:
                    legs[(d, c)] = {"date": d, "contract": c, "ticker": t, "rank": x["rank"], "stage": "暂停", "target": float("nan"),
                                    "qty": 0, "cum": got[c], "cond": not x["fill"]}
                    continue
                first = got[c] < x["lo"]
                tgt = x["lo"] if first else x["hi"]
                q = max(0, min(x["cap"], tgt - got[c]))
                got[c] += q
                legs[(d, c)] = {"date": d, "contract": c, "ticker": t, "rank": x["rank"], "stage": "到下限" if first else "下限到上限",
                                "target": tgt, "qty": q, "cum": got[c], "cond": not x["fill"]}
            cover[(t, d)] = (sum(got.values()) * 100 / pos[t], sum(got[x["contract"]] for x in rows if x["fill"]) * 100 / pos[t])
        ends[t] = dict(got)
    lo_days = int(man["params"]["window"][0])
    ne = {r["ticker"]: (str(r["next_date"])[:10] if not missing(r["next_date"]) else None) for _, r in load_csv(NXE_F).iterrows()}
    carry = {}
    from datetime import date as _d
    for t in rec["ticker"].unique():
        e = str(rec[rec["ticker"] == t]["expiry"].max())[:10]
        ed = ne.get(t)
        cand = [x for x in sessions() if x > asof and (_d.fromisoformat(e) - _d.fromisoformat(x)).days >= lo_days
                and (ed is None or not (asof < ed <= e) or x < ed)]
        carry[t] = cand[-1] if cand else "无"      # 下一个交易日就是财报日时没有顺延截止日（plan 记"无"）
    _SCH.update(legs=legs, cover=cover, ends=ends, carry=carry, days=days)
    return _SCH


def sched_field(spec):
    S_ = sched_build()
    f = spec["field"]
    if f == "carry_end":
        return S_["carry"][spec["ticker"]]
    if f in ("cover_plan", "cover_fill"):
        return S_["cover"][(spec["ticker"], spec["date"])][0 if f == "cover_plan" else 1]
    if f == "end_cum":
        return S_["ends"][spec["ticker"]][spec["contract"]]
    if f == "n_orders":
        return sum(1 for x in S_["legs"].values() if x["qty"] > 0)
    if f == "pauses":
        return {(x["ticker"], x["date"]) for x in S_["legs"].values() if x["stage"] == "暂停"}
    return S_["legs"][(spec["date"], spec["contract"])][f]


# ============================================================== 压力（独立实现：R_own 从日价格重算，损失与预算按公式重算；R_pool 取 plan 输出）
STR_F = "research/cc14/sell/plan/stress.csv"
PX_F = f"data/cc14/refresh/{ASOF_D}/prices_daily.csv"
_PX = {}


def closes(t, col):
    key = (t, col)
    if key not in _PX:
        df = load_csv(PX_F)
        d = df[df["ticker"] == t].sort_values("date")
        _PX[key] = [(str(a)[:10], float(b)) for a, b in zip(d["date"], d[col]) if finite(b)]
    return _PX[key]


def r_own_indep(t, N):
    st = load_json(PLAN_MAN)["params"]["stress"]
    asof = str(load_json(PLAN_MAN)["params"]["asof"])[:10]
    xs = [v for d, v in closes(t, "close") if st["r_own_start"] <= d <= asof]
    if len(xs) < N + 1:
        return float("nan")
    lp = [math.log(x) for x in xs]
    return max(lp[i + N] - lp[i] for i in range(len(lp) - N))


def fourteen():
    for ln in (ROOT / "research/cc14/sell/SPEC.md").read_text(encoding="utf-8").splitlines():
        m = re.search(r"十四只（([A-Z ]+)）", ln)
        if m:
            return m.group(1).split()
    raise SystemExit("规格中找不到十四只名单")


def _pos():
    return {r["ticker"]: r for _, r in load_csv(POS_F).iterrows()}


def stress_leg(row):
    """一腿（stress.csv 的一行，非“名字合计”）各列的独立值。"""
    par = load_json(PLAN_MAN)["params"]
    st = par["stress"]
    rec = rec_main().set_index("contract")
    x = rec.loc[row["contract"]]
    n = int(x["contracts_20"] if row["level"] == "下限" else x["contracts_30"])
    S, K, p = float(x["S"]), float(x["strike"]), float(x["limit_lowest"])
    Ro = r_own_indep(row["ticker"], int(row["N"]))
    Rp = float(row["R_pool"])
    R = Rp if not finite(Ro) else max(Ro, Rp)
    per = (max(S * math.exp(R) - K, 0.0) - p * math.exp(par["r"] * float(row["T"])) + par["fee"]) * 100.0
    return {"n_contracts": n, "S": S, "K": K, "p_used": p, "R_own": Ro, "R_stress": R, "R_source": "R_own" if (finite(Ro) and Ro >= Rp) else "R_pool",
            "S_stress": S * math.exp(R), "loss_per_contract": per, "loss_usd": per * n}


def stress_row(row, col):
    par = load_json(PLAN_MAN)["params"]
    st = par["stress"]
    t = row["ticker"]
    P = _pos()
    mv = float(P[t]["value_asof_usd"])
    mv_ab = sum(float(r["value_asof_usd"]) for r in P.values() if r["tier_prelim"] in ("A", "B"))
    f14 = fourteen()
    mv_ab14 = sum(float(r["value_asof_usd"]) for k, r in P.items() if k in f14 and r["tier_prelim"] in ("A", "B"))
    tot = st["fund_13f_total"]
    bud = st["d11_bp"] / 1e4 * tot * mv / mv_ab
    bud14 = st["d11_bp"] / 1e4 * tot * mv / mv_ab14
    if row["contract"] == "名字合计":
        sel = rec_main()
        sel = sel[sel["ticker"] == t]
        lv = load_csv(STR_F)
        legs_ = lv[(lv["ticker"] == t) & (lv["level"] == row["level"]) & (lv["contract"] != "名字合计")]
        if sorted(legs_["contract"]) != sorted(sel["contract"]):
            raise ValueError(f"{t} stress.csv 的腿与推荐合约不同")
        loss = sum(stress_leg(r)["loss_usd"] for _, r in legs_.iterrows())
        n = int(sel["contracts_20" if row["level"] == "下限" else "contracts_30"].sum())
        v = {"n_contracts": n, "loss_usd": loss, "cover": n * 100 / float(P[t]["shares_13f"]),
             "d11_required_bp": loss * mv_ab / mv / tot * 1e4}
    else:
        v = stress_leg(row)
        loss = v["loss_usd"]
    v.update({"loss_bp": loss / tot * 1e4, "layer": str(P[t]["tier_prelim"]), "mv_name": mv, "mv_ab_total": mv_ab, "d11_bp": st["d11_bp"],
              "name_budget_usd": bud, "share_of_budget": loss / bud, "name_budget_usd_14": bud14, "share_of_budget_14": loss / bud14,
              "ticker": t, "level": row["level"], "contract": row["contract"]})
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


# ============================================================== 闸门（独立实现：直接读 cc14 筛选与核实阶段的闸门表）
GTS_F = "research/cc14/sell/plan/gates.csv"
GATE_ZH = {"pending": "待确认", "fail": "未过", "pass": "已过", "not_applicable": "不适用"}


def sell_set():
    """卖出名单：用户 ±RC_BAND 口径（从 fair_values.csv 与 recheck.csv 独立重算）偏贵且 13F 股数大于 0（用户 2026-10-04 决定）。"""
    cmp_ = load_csv("research/cc14/sell/valuation/composite.csv")
    sh = {r["ticker"]: float(r["shares_13f"]) for _, r in load_csv(POS_F).iterrows()}
    return {t for t in cmp_["ticker"] if ub_name(t)["verdict"] == "偏贵" and sh.get(t, 0) > 0}


def gate_row(row, col):
    t, g = row["ticker"], row["gate"]
    scr = load_csv("research/cc14/screen/gates.csv")
    fac = load_csv("research/cc14/facts/gates.csv")
    s = scr[scr["ticker"] == t]
    st = str(s.iloc[0][g]) if len(s) else "无记录"
    f = fac[(fac["ticker"] == t) & (fac["gate"] == g)]
    d0 = fac[fac["gate"] == g]
    if not len(s) and t in sell_set():         # cc14 闸门表之外的卖出名字：G1、G5 对所有名字适用（待确认），G2–G4 只针对各自的名字（不适用）
        st = "pending" if g in ("G1", "G5") else "not_applicable"
    rec = rec_main()
    q = rec[rec["ticker"] == t]
    v = {"ticker": t, "gate": g, "status": st, "status_zh": GATE_ZH.get(st, st), "in_sell_list": t in sell_set(),
         "gate_desc": str(d0.iloc[0]["gate_desc"]) if len(d0) else ""}
    if len(f):
        v.update(confirm_by=f.iloc[0]["confirm_by"], evidence=f.iloc[0]["evidence"], date_checked=f.iloc[0]["date_checked"],
                 blocks_execution=bool(truth(f.iloc[0]["blocks_execution"])))
    if g == "G1" and len(q):
        v.update(need_shares_lo=int(q["contracts_20"].sum()) * 100, need_shares_hi=int(q["contracts_30"].sum()) * 100)
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


# ============================================================== V5 每日停止价（独立实现：从复权日价格重算均线与一年前价，再逐分扫描）
ROLL_F = "research/cc14/sell/plan/v5_rolling_stop.csv"
_ROLL = {}


def v5_window(t, d):
    asof = str(load_json(PLAN_MAN)["params"]["asof"])[:10]
    par = load_json("research/cc14/sell/valuation/run_manifest.json")["parameters"]
    a = closes(t, "adj_close")
    known = [v for x, v in a if (x <= asof if d <= asof else x < d)]
    last = [x for x, v in a if (x <= asof if d <= asof else x < d)][-1]
    n_fill = sum(1 for x in sessions() if last < x <= d)
    ext = known + [known[-1]] * n_fill
    return {"sma": sum(ext[-par["v5_sma"]:]) / par["v5_sma"], "p252": ext[-1 - par["v5_ret_sessions"]]}


def roll_row(row, col):
    t, d = row["ticker"], str(row["date"])[:10]
    key = (t, d)
    if key not in _ROLL:
        w = v5_window(t, d)
        I = _inputs(t)
        par = I["par"]
        conv = I["p0"] / I["pxa"]
        r = spec_scan(t, {"sma": w["sma"], "p252": w["p252"]})
        _ROLL[key] = {"ticker": t, "date": d, "assumed_px": I["p0"], "sma200_adj": w["sma"], "stop_rule_1p4_sma": par["v5_mult"] * w["sma"] * conv,
                      "ret_cond_px": (1 + par["v5_ret"]) * w["p252"] * conv, "verdict_at_px": r["verdict_S"], "stop_px": r["stop_px"],
                      "stop_lens": r["stop_lens"], "stop_vs_S": r["stop_px"] / I["p0"] - 1}
    v = _ROLL[key]
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


# ============================================================== 重跑门槛（独立实现：逐项把一个输入移过翻转点，重算五项与综合）
TRG_F = "research/cc14/sell/plan/rerun_triggers.csv"
_TRG = {}


def _num2(x):
    return f"{x:,.2f}".replace("-", MINUS)


def _pct(x, d):
    return f"{100 * x:.{d}f}%".replace("-", MINUS)


def _gstar(I):
    par = I["par"]
    lo, hi = par["v3_g_bounds"]
    f = lambda g: _dcf(I["rev0"], g, I["m"], I["w"], I["gT"], I["n"]) - I["ev0"]  # noqa: E731
    if f(lo) > 0:
        return lo
    if f(hi) < 0:
        return hi
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def _v2_coef(t):
    spec = str(_row("research/cc14/sell/valuation/lenses.csv", t)["v2_spec"])
    c = load_csv("research/cc14/sell/valuation/peer_regression_coef.csv")
    c = c[c["spec"].astype(str).str.startswith("主规格") & c["spec"].astype(str).str.contains(spec, regex=False) & (c["term"] == "ln1p_ntm_growth")]
    return float(c.iloc[0]["coef"])


def trigger_row(row, col):
    """rerun_triggers.csv 一行（卖出名字）。basis 为用户口径的行（governs）：价格（停止价）与平均目标价（只进分析师家族），
    band_trigger 独立重算；basis 为规格综合（参考）的行：现值、翻转价（须出现在 cross_when 里）、翻转前后的项与综合，
    规格结论的变化记在 spec_sell_effect，sell_effect 留空、rerun_required 恒为否（只作参考）。"""
    t, kind, cw = row["ticker"], row["kind"], str(row["cross_when"])
    basis = str(row.get("basis", SPEC_BASIS))
    key = (t, kind, cw, basis)
    if key not in _TRG and basis == BAND_LENS:
        _TRG[key] = band_trigger(t, kind, cw)
    if key in _TRG:
        v = _TRG[key]
    else:
        if kind == "全部":
            raise NotImplementedError(col)
        I = _inputs(t)
        par = I["par"]
        S = I["p0"]
        f0, _ = _lens_fn(t)
        L0, c0 = f0(S)
        v = {"ticker": t, "kind": kind, "verdict_now": ub_name(t)["verdict"], "verdict_spec": c0, "in_sell_list": t in sell_set(),
             "basis": SPEC_BASIS, "governs": False}
        lab = {"目标价": "V4", "一致预期增速（V3）": "V3", "一致预期 NTM 增速（V2）": "V2", "200 日均线（V5）": "V5"}.get(kind)
        tok, ov = None, None
        if kind == "价格":
            r = spec_scan(t)
            if c0 == "偏贵":
                v.update(value_now=S, threshold=r["stop_px"], lens=r["stop_lens"], verdict_after=r["stop_verdict"])
                tok = _num2(r["stop_px"])
            else:                                  # 不是偏贵：变为偏贵的最低价 = 扫描到的最高非偏贵价的下一分
                up = round(r["stop_px"] + 0.01, 2)
                found = finite(up)
                v.update(value_now=S, threshold=up, verdict_after="偏贵" if found else "")
                tok = _num2(up) if found else "2 倍现价以内不会变为偏贵"
        elif kind == "目标价":
            cheap = par["v4_cheap"]
            v["value_now"] = I["pt"]
            cands = {"贵": [(S, S * (1 + 1e-12)), (S / cheap, S / cheap * (1 + 1e-9))],
                     "中性": [(S, S * (1 - 1e-9)), (S / cheap, S / cheap * (1 + 1e-9))]}.get(L0[3], [(S / cheap, S / cheap * (1 - 1e-9)), (S, S * (1 - 1e-9))])
            hit = [(x, pr) for x, pr in cands if _num2(x) in cw]
            if len(hit) != 1:
                raise ValueError(f"{t} 目标价门槛 {cw} 与独立重算的 {[_num2(x) for x, _ in cands]} 不符")
            v["threshold"], tok, ov = hit[0][0], _num2(hit[0][0]), {"pt": hit[0][1]}
        elif kind == "一致预期增速（V3）":
            v["value_now"] = I["gc"]
            gs = _gstar(I)
            if gs >= par["v3_g_abs"]:
                v.update(threshold=float("nan"), lens_after=L0[2], verdict_after=c0)
                tok = _pct(gs, 1)
            else:
                thr = gs / par["v3_g_mult"]
                v["threshold"], tok = thr, _pct(thr, 2)
                ov = {"gc": thr * (1 + 1e-6) if L0[2] == "贵" else thr * (1 - 1e-6)}
        elif kind == "一致预期 NTM 增速（V2）":
            g0 = float(_row("data/cc14/valuation/snapshot.csv", t)["ntm_rev_growth"])
            b = _v2_coef(t)
            v["value_now"] = g0
            hit = []
            for thr_r in (par["v2_hi"], par["v2_lo"]):
                g_thr = math.exp(math.log1p(g0) + (I["res0"] - thr_r) / (1 + b)) - 1
                if _pct(g_thr, 1) in cw:
                    eps = {("贵", par["v2_hi"]): -1e-9, ("中性", par["v2_hi"]): 1e-9, ("中性", par["v2_lo"]): -1e-9, ("便宜", par["v2_lo"]): 1e-9}
                    if (L0[1], thr_r) in eps:
                        hit.append((g_thr, {"dres": thr_r - I["res0"] + eps[(L0[1], thr_r)]}))
            if len(hit) != 1:
                raise ValueError(f"{t} V2 门槛 {cw} 与独立重算不符")
            v["threshold"], tok, ov = hit[0][0], _pct(hit[0][0], 1), hit[0][1]
        elif kind == "200 日均线（V5）":
            v["value_now"] = I["sma"]
            thr = I["pxa"] / par["v5_mult"]
            v["threshold"], tok = thr, _num2(thr)
            ov = {"sma": thr * (1 + 1e-9) if L0[4] == "成立" else thr * (1 - 1e-9)}
        else:
            raise NotImplementedError(kind)
        if lab is not None:
            k = LABS.index(lab)
            v.update(lens=lab, lens_now=L0[k])
            if ov is not None:
                f1, _ = _lens_fn(t, ov)
                L1, c1 = f1(S)
                v.update(lens_after=L1[k], verdict_after=c1)
        eff = (v["verdict_after"] == "偏贵") != (c0 == "偏贵")
        v["spec_sell_effect"] = eff
        v["verdict_changes"] = v["verdict_after"] != c0
        v["rerun_required"] = False            # 规格综合只作参考，不要求重跑
        v["cross_when"] = cw if (tok is not None and tok in cw) else f"<独立重算的门槛 {tok} 不在 {cw!r} 中>"
        _TRG[key] = v
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


def band_trigger(t, kind, cw):
    """用户口径（governs）的翻转点，卖出名字：价格 = 停止价；平均目标价：中点随目标价单调不减，目标价趋于无穷仍偏贵则没有翻转点
    （cross_when 写“任何值（合理中点最高 …）”），否则二分求使结论不再偏贵的最低平均目标价。"""
    if t not in sell_set() or kind not in ("价格", "目标价"):
        raise NotImplementedError(kind)
    u = ub_name(t)
    S = u["price_val"]
    v = {"ticker": t, "kind": kind, "verdict_now": "偏贵", "in_sell_list": True, "lens": BAND_LENS, "rerun_required": False,
         "basis": BAND_LENS, "governs": True, "lens_now": "偏贵"}
    if kind == "价格":
        r = vstop_scan(t)
        tok = _num2(r["stop_px"])
        v.update(value_now=S, threshold=r["stop_px"], verdict_after=r["stop_verdict"], lens_after=r["stop_verdict"])
    else:
        pm, _, _ = _pt_pair(t)
        v["value_now"] = pm
        hi = band_mid(t, {"pt": 1e12})
        if rc_band(S / hi - 1) == "偏贵":
            tok = _num2(hi)
            v.update(threshold=float("nan"), lens_after="偏贵", verdict_after="偏贵")
        else:
            a, b = 0.0, 1e7
            for _ in range(200):
                m = (a + b) / 2
                if rc_band(S / band_mid(t, {"pt": m}) - 1) == "偏贵":
                    a = m
                else:
                    b = m
            after = rc_band(S / band_mid(t, {"pt": b * (1 + 1e-9)}) - 1)
            tok = _num2(b)
            v.update(threshold=b, lens_after=after, verdict_after=after)
    v["sell_effect"] = v["verdict_after"] != "偏贵"
    v["verdict_changes"] = v["verdict_after"] != "偏贵"
    v["cross_when"] = cw if tok in cw else f"<独立重算的门槛 {tok} 不在 {cw!r} 中>"
    return v


# ============================================================== plan 的估值复核输出（recheck_names.csv、recheck_rules.csv）
RCN_F = "research/cc14/sell/plan/recheck_names.csv"
RCR_F = "research/cc14/sell/plan/recheck_rules.csv"
_RCN = {}


def _monthly(d):
    from datetime import date as _d, timedelta as _td
    x = _d.fromisoformat(d)
    if x.weekday() == 4:
        return 15 <= x.day <= 21
    if x.weekday() == 3 and 14 <= x.day <= 20:
        f = (x + _td(days=1)).isoformat()
        ss = sessions()
        return ss[0] <= f <= ss[-1] and f not in set(ss)
    return False


def rcn_row(row, col):
    t = row["ticker"]
    if t not in _RCN:
        from datetime import date as _d
        man = load_json(PLAN_MAN)
        asof = str(man["params"]["asof"])[:10]
        lo, hi = man["params"]["window"]
        r = _row(RC_F, t)
        ch = pd.read_parquet(ROOT / f"data/cc14/chains/{asof}/{t}.parquet")
        ch = ch[ch["option_type"].astype(str).str.upper().str.startswith("C")]
        exps = sorted({str(x)[:10] for x in ch["expiry"]})
        dte = lambda e, d0: (_d.fromisoformat(e) - _d.fromisoformat(d0)).days  # noqa: E731
        win = [e for e in exps if lo <= dte(e, asof) <= hi]
        oi = sum(float(o) for e, k, o in zip(ch["expiry"].astype(str).str[:10], ch["strike"], ch["open_interest"])
                 if e in win and float(k) >= float(r["price"]) - 1e-9 and finite(o))
        evc = load_csv(EVC_F)
        btypes = set(man["params"]["block_event_types"])
        bl = sorted(str(d)[:10] for d, tk, ty in zip(evc["date"], evc["ticker"], evc["type"]) if tk == t and ty in btypes and str(d)[:10] > asof)
        fo = next((x for x in sessions() if bl and x > bl[0]), None)
        st = vstop_scan(t) if t in sell_set() else None
        _RCN[t] = {"ticker": t, "verdict_rc": rc_row(r, "verdict"), "fair_low": rc_row(r, "fair_low"), "fair_mid": rc_row(r, "fair_mid"),
                   "fair_high": rc_row(r, "fair_high"), "over_pct": rc_row(r, "over_pct"), "sold": t in sell_set(),
                   "stop_px": st["stop_px"] if st else float("nan"), "block_through": bl[0] if bl else "无", "first_open": fo or "无",
                   "n_expiries": len(exps), "n_monthly": sum(_monthly(e) for e in exps), "n_weekly": sum(not _monthly(e) for e in exps),
                   "n_window": len(win), "oi_window": oi,
                   "window_expiries": "、".join(f"{e}（DTE {dte(e, asof)}，{'标准月度' if _monthly(e) else '周度'}）" for e in win) or "无",
                   "window_after_block": "、".join(f"{e}（DTE {dte(e, fo)}，{'标准月度' if _monthly(e) else '周度'}）" for e in exps if fo and lo <= dte(e, fo) <= hi)}
    v = _RCN[t]
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


def rcr_row(row, col):
    """规则改动改变的名字：单项改法按 variants_verdicts.csv 的 base 与该列比较；两项同时改按 factorial.csv；用户口径的中点按 composite.csv 的 over_mid
    与 user_band_mix.csv 的 fam3，判定都按 RC_BAND 从高估幅度重算（两个文件自带的 09-28 口径标签不用）。"""
    if col not in ("n_changed", "changes", "n_changed_other", "changes_other", "changes_focus", "n_orig_band_over", "n_fam3_band_over",
                   "fam3_over_list", "fam3_over_not_sold_spec"):
        raise NotImplementedError(col)
    if col in ("n_orig_band_over", "n_fam3_band_over", "fam3_over_list", "fam3_over_not_sold_spec"):
        lab = lambda o: "高估" if o >= RC_BAND else ("低估" if o <= -RC_BAND else "合理")  # noqa: E731
        cmp_ = load_csv("research/cc14/sell/valuation/composite.csv")
        mix = {r["ticker"]: float(r["fam3"]) for _, r in load_csv("research/cc14/sell/recheck/method/user_band_mix.csv").iterrows()}
        f3 = [r["ticker"] for _, r in cmp_.iterrows() if lab(mix[r["ticker"]]) == "高估"]
        return {"n_orig_band_over": sum(lab(float(r["over_mid"])) == "高估" for _, r in cmp_.iterrows()), "n_fam3_band_over": len(f3),
                "fam3_over_list": "、".join(f3),
                "fam3_over_not_sold_spec": "、".join(t for t in f3 if cmp_[cmp_["ticker"] == t].iloc[0]["verdict"] != "偏贵")}[col]
    names = [r["ticker"] for _, r in load_csv("research/cc14/sell/valuation/composite.csv").iterrows()]
    key = row["key"]
    if key == "band_fam3":
        lab = lambda o: "高估" if o >= RC_BAND else ("低估" if o <= -RC_BAND else "合理")  # noqa: E731
        a = {r["ticker"]: lab(float(r["over_mid"])) for _, r in load_csv("research/cc14/sell/valuation/composite.csv").iterrows()}
        b = {r["ticker"]: lab(float(r["fam3"])) for _, r in load_csv("research/cc14/sell/recheck/method/user_band_mix.csv").iterrows()}
    elif "+" in key:
        v1, v2 = key.split("+")
        fa = load_csv("research/cc14/sell/recheck/method/factorial.csv")
        pick = lambda x1, x2: {r["ticker"]: r["verdict"] for _, r in fa.iterrows()  # noqa: E731
                               if r["V1"] == x1 and r["V2"] == x2 and r["V3"] == "clip" and r["V4"] == "mean" and str(r["V5"]) == "1.40"}
        a, b = pick("both", "base"), pick(v1[3:], v2[3:])
    else:
        vv = load_csv("research/cc14/sell/recheck/method/variants_verdicts.csv")
        a = {r["ticker"]: r["base"] for _, r in vv.iterrows()}
        b = {r["ticker"]: r[key] for _, r in vv.iterrows()}
    ch = [(t, a[t], b[t]) for t in names if a[t] != b[t]]
    focus = {r["ticker"] for _, r in load_csv(RC_F).iterrows()}
    txt = lambda xs: "、".join(f"{t}（{x}→{y}）" for t, x, y in xs) or "无"  # noqa: E731
    v = {"n_changed": len(ch), "changes": txt(ch), "n_changed_other": sum(1 for t, _, _ in ch if t not in focus),
         "changes_other": txt([z for z in ch if z[0] not in focus]), "changes_focus": txt([z for z in ch if z[0] in focus])}
    return v[col]


# ============================================================== plan 的条件方案（recheck_conditional.csv）：复核仍判合理的名字，认定偏贵时卖什么
RCC_F = "research/cc14/sell/plan/recheck_conditional.csv"
RCC_COND = "条件方案（未采用）"
RCC_DEFER = f"推迟开仓参考（按 {ASOF_S} 推算）"
DEFER = "推迟开仓"
_RCC = {}


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _stop_below(mid):
    """复核口径：P ÷ 中点 − 1 < band 的最高一分（逐分向下找）。"""
    p = math.floor(mid * (1 + RC_BAND) * 100 + 1) / 100
    while p / mid - 1 >= RC_BAND - 1e-12:
        p = round(p - 0.01, 2)
    return p


def _rcc_name(t):
    """名字级：可开仓日、只改一处的读法与停止价、张数下限与上限、已知与估计的下一次财报。"""
    if t in _RCC:
        return _RCC[t]
    from datetime import date as _d, timedelta as _td
    man = load_json(PLAN_MAN)
    asof = str(man["params"]["asof"])[:10]
    r = _row(RC_F, t)
    evc = load_csv(EVC_F)
    btypes = set(man["params"]["block_event_types"])
    bl = sorted(str(d)[:10] for d, tk, ty in zip(evc["date"], evc["ticker"], evc["type"]) if tk == t and ty in btypes and str(d)[:10] > asof)
    fo = next(x for x in sessions() if x > (bl[0] if bl else asof))
    sh = float(_row(POS_F, t)["shares_13f"])
    lo, hi = man["params"]["cover_band"]
    g = load_csv("research/cc14/sell/recheck/recheck_grid.csv")
    g = g[g["ticker"] == t]
    m = g[g["is_main"].astype(str) == "True"].iloc[0]
    one = []
    for _, x in g.iterrows():
        dcf = str(x["mktdcf_path"]) != "不用"
        n = int(x["famset"] != m["famset"]) + (int(x["mktdcf_path"] != m["mktdcf_path"]) + int(x["mktdcf_cf"] != m["mktdcf_cf"]) if dcf else 0)
        if n == 1:
            mid = float(x["fair_mid"])
            one.append((mid, rc_band(float(r["price"]) / mid - 1)))
    ov_real = [_stop_below(mid) for mid, b in one if b == "偏贵"]
    ov = ov_real or [float("nan")]
    ne = _row(NXE_F, t)
    ed = str(ne["next_date"])[:10] if not missing(ne["next_date"]) else None
    est = None
    if ed:
        ref = _d.fromisoformat(ed) - _td(days=364)
        ead = load_csv(f"data/cc14/refresh/{ASOF_D}/earnings_dates.csv")
        ds = sorted(_d.fromisoformat(str(d)[:10]) for d, tk, st in zip(ead["date"], ead["ticker"], ead["status"]) if tk == t and st == "reported")
        i = min(range(len(ds)), key=lambda j: abs((ds[j] - ref).days))
        est = (ds[i + 1] + _td(days=364)).isoformat() if i + 1 < len(ds) else None
    S = float(r["price"])
    _RCC[t] = {"first_open": fo, "block_through": bl[0] if bl else "无", "price": S, "anchor": rc_row(r, "fair_high"),
               "n20_total": math.ceil(lo * sh / 100 - 1e-9), "n30_total": math.floor(hi * sh / 100 + 1e-9), "shares": sh,
               "n_readings": len(one), "n_readings_over": len(ov_real), "stop_lo": min(ov), "stop_hi": max(ov),
               "stop_lo_vs_S": min(ov) / S - 1, "stop_hi_vs_S": max(ov) / S - 1,
               "stop_main": _stop_below(rc_row(r, "fair_mid")), "next_earnings": ed, "next_earnings_after": est}
    return _RCC[t]


def _rcc_alloc(t):
    """给定 CSV 中选出的腿，按规则 6 独立分配张数（相对公允从高到低分余数；每腿 ≤ ⌊25%·OI⌋，多腿时 ≤ 总张数的 60%；超出转给有余量的腿）。"""
    key = ("alloc", t)
    if key in _RCC:
        return _RCC[key]
    man = load_json(PLAN_MAN)
    cf, ms = float(man["params"]["cap_frac"]), float(man["params"]["max_leg_share"])
    cc = load_csv(RCC_F)
    lg = cc[(cc["ticker"] == t) & cc["status"].isin([RCC_COND, RCC_DEFER])]
    surf = load_csv(f"research/cc14/sell/options/surface_{t}.csv").set_index("contract")
    legs = [(c, float(surf.loc[c, "oi"]), float(surf.loc[c, "rich_vp_mid"])) for c in lg["contract"]]
    nm = _rcc_name(t)
    out = {}
    for lvl, n in (("contracts_20", nm["n20_total"]), ("contracts_30", nm["n30_total"])):
        L = len(legs)
        order = sorted(range(L), key=lambda i: -legs[i][2])
        a = [n // L] * L
        for j in range(n - sum(a)):
            a[order[j % L]] += 1
        lim = [min(math.floor(cf * legs[i][1]), math.floor(ms * n) if L > 1 else n) for i in range(L)]
        ex = 0
        for i in range(L):
            if a[i] > lim[i]:
                ex += a[i] - lim[i]
                a[i] = lim[i]
        for i in order:
            add = min(lim[i] - a[i], ex)
            a[i] += add
            ex -= add
        for i in range(L):
            out[(legs[i][0], lvl)] = a[i]
        out[("_gap", lvl)] = ex
    _RCC[key] = out
    return out


def defer_indep():
    """推迟开仓（plan.py 规则 13）的独立重算：卖出名字（sell_set）中，10-02 曲面上 DTE 在窗口内、报价有效的每个到期 e，
    e 之前（含）最早的已排定活动之后第一个交易日都晚于 e 的顺延截止日（DTE 不低于窗口下限、且早于 e 之前的下一次财报的最后一个交易日）。
    返回 {名字: {first_open, block_through, window_expiries, carry_until}}。"""
    if "_defer" in _RCC:
        return _RCC["_defer"]
    from datetime import date as _d
    man = load_json(PLAN_MAN)
    asof = str(man["params"]["asof"])[:10]
    lo, hi = man["params"]["window"]
    btypes = set(man["params"]["block_event_types"])
    evc = load_csv(EVC_F)
    ss = sessions()
    out = {}
    for t in sorted(sell_set()):
        s = load_csv(f"research/cc14/sell/options/surface_{t}.csv")
        exps = sorted({str(e)[:10] for e, q in zip(s["expiry"], s["quote_valid"])
                       if truth(q) and lo <= (_d.fromisoformat(str(e)[:10]) - _d.fromisoformat(asof)).days <= hi})
        ne = _row(NXE_F, t)
        ed = str(ne["next_date"])[:10] if not missing(ne["next_date"]) else None
        per = []
        for e in exps:
            bl = sorted(str(d)[:10] for d, tk, ty in zip(evc["date"], evc["ticker"], evc["type"]) if tk == t and ty in btypes and asof < str(d)[:10] <= e)
            if not bl:
                break
            fo = next(x for x in ss if x > bl[0])
            cand = [x for x in ss if x > asof and (_d.fromisoformat(e) - _d.fromisoformat(x)).days >= lo and (ed is None or not (asof < ed <= e) or x < ed)]
            cu = cand[-1] if cand else None
            if cu is not None and fo <= cu:
                break
            per.append((e, bl[0], fo, cu))
        else:
            if per:
                first = min(per, key=lambda z: z[1])
                out[t] = {"block_through": first[1], "first_open": first[2], "window_expiries": "、".join(z[0] for z in per),
                          "carry_until": max(z[3] for z in per if z[3]) if any(z[3] for z in per) else "无"}
    _RCC["_defer"] = out
    return out


def rcc_row(row, col):
    t = row["ticker"]
    nm = _rcc_name(t)
    if col in ("first_open", "block_through", "price", "anchor", "n20_total", "n30_total", "n_readings", "n_readings_over", "stop_lo", "stop_hi",
               "stop_lo_vs_S", "stop_hi_vs_S", "stop_main", "next_earnings", "next_earnings_after"):
        return nm[col]
    if col in ("contracts_20_name", "contracts_30_name", "gap20_name", "gap30_name", "cover20_name", "cover30_name"):
        al = _rcc_alloc(t)
        lvl = "contracts_20" if "20" in col else "contracts_30"
        tot = sum(v for (c, l), v in al.items() if l == lvl and c != "_gap")
        if col.startswith("contracts"):
            return tot
        if col.startswith("gap"):
            return al[("_gap", lvl)]
        return tot * 100 / nm["shares"]
    if row["status"] not in (RCC_COND, RCC_DEFER):
        raise NotImplementedError(col)
    if col in ("contracts_20", "contracts_30"):
        return _rcc_alloc(t)[(row["contract"], col)]
    from datetime import date as _d
    man = load_json(PLAN_MAN)
    r = float(man["params"]["r"])
    q = load_csv(f"research/cc14/sell/options/surface_{t}.csv").set_index("contract").loc[row["contract"]]
    e, fo = str(q["expiry"])[:10], nm["first_open"]
    T1 = (_d.fromisoformat(e) - _d.fromisoformat(fo)).days / 365.0
    N1 = sum(1 for x in sessions() if fo < x <= e)
    cross = bool((nm["next_earnings"] and fo < nm["next_earnings"] <= e) or (nm["next_earnings_after"] and fo < nm["next_earnings_after"] <= e))
    sE = float(_row("research/cc14/sell/options/earnings_implied.csv", t)["sigma_E_implied"]) if cross else 0.0
    sig = math.sqrt((float(q["iv_ex_trd"]) ** 2 * N1 / 252.0 + sE ** 2) / T1)
    dv = load_csv(f"data/cc14/refresh/{ASOF_D}/dividends.csv")
    pv = sum(float(a) * math.exp(-r * (_d.fromisoformat(str(d)[:10]) - _d.fromisoformat(fo)).days / 365.0)
             for tk, d, a in zip(dv["ticker"], dv["ex_date"], dv["amount"]) if tk == t and fo < str(d)[:10] <= e)
    F1 = (nm["price"] - pv) * math.exp(r * T1)
    K = float(q["strike"])
    sd = sig * math.sqrt(T1)
    d1 = (math.log(F1 / K) + 0.5 * sd * sd) / sd
    mid = math.exp(-r * T1) * (F1 * _ncdf(d1) - K * _ncdf(d1 - sd))
    bid = max(0.0, mid - 0.5 * (float(q["ask"]) - float(q["bid"])))
    v = {"expiry": e, "dte_open": (_d.fromisoformat(e) - _d.fromisoformat(fo)).days, "N_open": N1, "T_open": T1, "sigma_open": sig,
         "F_open": F1, "div_pv_open": pv, "delta_open": _ncdf(d1), "mid_open": mid, "bid_open": bid, "delta_asof": float(q["delta"]),
         "oi": float(q["oi"]), "spread_pct": float(q["spread_pct"]), "strike": K, "cap": math.floor(float(man["params"]["cap_frac"]) * float(q["oi"])),
         "eff_vs_anchor": (K + bid) / nm["anchor"] - 1, "cross_open": cross}
    if col == "tier":
        dl = v["delta_open"]
        for tr in man["params"]["tiers"]:
            if (dl >= tr["lo"] if tr["closed_lo"] else dl > tr["lo"]) and dl <= tr["hi"]:
                return tr["name"]
        return ""
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


# ============================================================== 价格表格点与 IV 下降容忍度的汇总（独立实现：格点、停止格、K < S′ 重算；模型价不重算）
PTB_F = "research/cc14/sell/plan/price_table.csv"


def ext_grid(stop_vs_S):
    par = load_json(PLAN_MAN)["params"]
    step, top = par["price_table_ext"]["step"], par["price_table_ext"]["top"]
    core_ = [round(x, 4) for x in par["shocks"]]
    fl = par["price_table_ext"].get("floor", float("-inf"))           # 表的下端：max(停止价, (1 + floor)·现价)
    lo = max(stop_vs_S, fl) if finite(stop_vs_S) else min(par["shocks"])
    k0 = math.ceil(round(lo / step, 9))
    g = {round(k * step, 4) for k in range(k0, math.floor(top / step + 1e-9) + 1)} | set(core_) | {round(top, 4)}
    if finite(stop_vs_S):
        g = {x for x in g if x > stop_vs_S + 1e-12 or x in core_}
    return sorted(g)


def ptb_row(row, col):
    rec = rec_main().set_index("contract")
    c = row["contract"]
    if row["scenario"] != ADOPT or c not in rec.index:
        raise NotImplementedError(col)
    x = rec.loc[c]
    t, S, K = x["ticker"], float(x["S"]), float(x["strike"])
    st = vstop_scan(t)
    q2v = ub_name(t)["price_val"] / ub_name(t)["price_quote"]        # 报价口径 → 估值口径（TSM 的 ADR；其余为 1）
    is_stop = truth(row["is_stop_col"])
    sh = st["stop_vs_S"] if is_stop else float(row["shock"])
    S2 = (st["stop_px"] / q2v if abs(q2v - 1) > 1e-12 else st["stop_px"]) if is_stop else S * (1 + sh)
    f = verdict_fn(t)
    v = {"S_shock": S2, "shock": sh, "itm": K < S2,
         "stop_triggered": f(S2 * q2v) != "偏贵", "contract": c, "ticker": t, "K": K}
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


def stop_moves_indep(t):
    """停止价是否随每天变的输入移动：用户口径的停止价只随分析师目标价（--pt 当天重算）与申报变，没有每天变的输入，恒为否。"""
    return vstop_scan(t)["stop_lens"] != BAND_LENS


def rec_row(row, col):
    if row["scenario"] == ADOPT and row["status"] == DEFER and col in ("first_open", "block_through", "window_expiries", "carry_until", "ticker"):
        if col == "ticker":
            return row["ticker"] if row["ticker"] in defer_indep() else float("nan")
        return defer_indep()[row["ticker"]][col]
    if row["scenario"] != ADOPT or row["status"] != "推荐" or col not in ("iv_tol_min_vp", "reprice_exempt", "price_exempt", "stop_moves"):
        raise NotImplementedError(col)
    if col == "stop_moves":
        return stop_moves_indep(row["ticker"])
    p = load_csv(PTB_F)
    g = p[(p["contract"] == row["contract"]) & (p["scenario"] == ADOPT)]
    live = [float(r["iv_tol_vp"]) for _, r in g.iterrows() if not ptb_row(r, "stop_triggered") and not ptb_row(r, "itm")]
    mn = min(live) if live else float("nan")
    if col == "iv_tol_min_vp":
        return mn
    buf = load_json(PLAN_MAN)["params"]["iv_tol_buf_vp"]
    pe = bool(finite(mn) and finite(row["iv_tol_min_last_vp"]) and min(mn, float(row["iv_tol_min_last_vp"])) >= buf)
    if col == "price_exempt":
        return pe
    return pe and not stop_moves_indep(row["ticker"])


# ============================================================== 目标价算例（独立实现：中点目标价与中点现价，逐分扫描加与不加 --pt 的当天停止价）
REX_F = "research/cc14/sell/plan/reprice_examples.csv"
_REX = {}


def rex_row(row, col):
    """目标价算例（用户口径）：第一个下单日、现价 = 本期收盘（估值口径），平均目标价按 pt_shift 上下调（中位数不变），
    独立重算分析师家族、合理中点、停止价与可不可以卖，对照不加 --pt。"""
    t, shv = row["ticker"], float(row["pt_shift"])
    key = (t, round(shv, 6))
    if key not in _REX:
        if t not in sell_set():
            raise ValueError(f"{t} 不在卖出名单，不应有目标价算例")
        u = ub_name(t)
        S = u["price_val"]
        pm, pmed, _ = _pt_pair(t)
        asof = str(load_json(PLAN_MAN)["params"]["asof"])[:10]
        d = next(x for x in sessions() if x > asof)
        pt1 = round(pm * (1 + shv), 2)
        m0, m1 = band_mid(t), band_mid(t, {"pt": pt1})
        v0, v1 = rc_band(S / m0 - 1), rc_band(S / m1 - 1)
        _REX[key] = {"ticker": t, "asof": d, "S": S, "spot": S, "pt_plan": pm, "ptmed_plan": pmed, "pt_shift": shv, "pt_new": pt1,
                     "analyst_fam_without": band_fams(t)["analyst"], "fair_mid_without": m0, "stop_without": _stop_below(m0),
                     "verdict_without": v0, "sell_without": v0 == "偏贵",
                     "analyst_fam_with": band_fams(t, {"pt": pt1})["analyst"], "fair_mid_with": m1, "stop_with": _stop_below(m1),
                     "verdict_with": v1, "sell_with": v1 == "偏贵", "deferred": t in defer_indep()}
    v = _REX[key]
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


MGT_F = "research/cc14/sell/plan/management.csv"
SCH_F = "research/cc14/sell/plan/schedule.csv"


# ============================================================== 用户口径表（user_band.csv）：独立实现，不 import user_band.py
UBD_F = "research/cc14/sell/user_band/user_band.csv"
# 方法复核估计到家族的归属（与 research/cc14/sell/recheck/method/fair_value_families.csv 的四个家族同义，独立维护）
UB_FAM = {"F1_v2": "peer", "F6_grp_evs": "peer", "F7_grp_pe": "peer", "F8_ebitda_reg": "peer", "F4_pt_mean": "analyst", "F5_pt_median": "analyst",
          "F2_v3_clip": "dcf", "F3_v3_yf": "dcf", "F9_hist_evs": "hist", "F10_hist_pe": "hist"}
UB_V = {"over": "偏贵", "under": "偏便宜", "fair": "合理"}


def _ub_verdict(o):
    return UB_V["over"] if o >= RC_BAND else (UB_V["under"] if o <= -RC_BAND else UB_V["fair"])


def ub_name(t):
    """一只名字的用户口径读数：复核的两只取 recheck.csv 的四个家族（市场同口径 DCF）；其余取 fair_values.csv 的 in_pool 估计，
    报价口径的估计按 估值口径现价 ÷ 报价口径现价 折到估值口径，家族内取中位数，再取家族中位数。现价取估值口径（fair_values.csv）。"""
    key = ("ub", t)
    if key in _RCC:
        return _RCC[key]
    fv = load_csv("research/cc14/sell/recheck/method/fair_values.csv")
    g = fv[fv["ticker"] == t]
    pv = float(g[g["basis"] == "估值口径"].iloc[0]["price_cmp"])
    pq = float(_row("research/cc14/sell/valuation/composite.csv", t)["price"])
    fam = {}
    for _, x in g.iterrows():
        if not truth(x["in_pool"]) or missing(x["fair"]):
            continue
        if x["estimator"] not in UB_FAM:
            raise KeyError(f"{t}：估计 {x['estimator']} 没有家族归属")
        fam.setdefault(UB_FAM[x["estimator"]], []).append(float(x["fair"]) * pv / float(x["price_cmp"]))
    ff = {k: _med(v) for k, v in fam.items()}
    rc = {r["ticker"] for _, r in load_csv(RC_F).iterrows()}
    if t in ("NBIS", "CRWV"):
        base = f"research/cc14/sell/special/{ASOF_D}"
        summary = _row(base + "/summary.csv", t)
        if str(summary["asof"]) != ASOF_D or abs(float(summary["price"]) - pq) > .001:
            raise ValueError(f"{t}专项不是本期收盘")
        if t == "NBIS":
            cases = load_csv(base + "/nbis_scenarios.csv")
            fair = float(cases[cases.scenario == "base"].iloc[0]["fair"])
        else:
            cases = load_csv(base + "/crwv_main.csv")
            fair = (float(cases.fair.min()) + float(cases.fair.max())) / 2
        ff, src = {"dcf": fair}, f"{t}专项"
    elif t in rc:
        r = _row(RC_F, t)
        ff = {"peer": float(r["fam_peer_fair"]), "analyst": float(r["fam_analyst_fair"]), "dcf": float(r["fam_mktdcf_fair"]), "hist": float(r["fam_hist_fair"])}
        src = "估值复核主口径"
    else:
        src = "方法复核四家族"
    mid = _med(list(ff.values()))
    three = [ff[k] for k in ("peer", "analyst", "hist") if k in ff]
    m3 = _med(three) if three else float("nan")
    over = pv / mid - 1
    v = {"ticker": t, "price_val": pv, "price_quote": pq, "adr_prem": pq / pv - 1, "fair_mid": mid, "over": over, "verdict": _ub_verdict(over),
         "band": RC_BAND, "source": src, "over_quote": pq / mid - 1, "verdict_quote": _ub_verdict(pq / mid - 1),
         "fair_mid_3fam": m3, "over_3fam": pv / m3 - 1 if three else float("nan"), "verdict_3fam": _ub_verdict(pv / m3 - 1) if three else "",
         "n_fam": len(ff), "spec_verdict": _row("research/cc14/sell/valuation/composite.csv", t)["verdict"],
         **{f"fam_{k}_fair": ff.get(k, float("nan")) for k in ("peer", "analyst", "dcf", "hist")}}
    _RCC[key] = v
    return v


def ub_row(row, col):
    v = ub_name(row["ticker"])
    if col not in v:
        raise NotImplementedError(col)
    return v[col]


def mgt_row(row, col):
    m = {"valuation_stop_px": "stop_px", "valuation_stop_vs_S": "stop_vs_S", "valuation_stop_lens": "stop_lens", "valuation_stop_changes": "changes"}
    if col not in m or row["ticker"] not in sell_set():
        raise NotImplementedError(col)
    return vstop_field(row["ticker"], m[col])


def sch_row(row, col):
    m = {"qty": "qty", "cum_qty": "cum", "phase": "stage", "stage_target": "target", "order_rank": "rank", "conditional": "cond",
         "ticker": "ticker", "contract": "contract", "date": "date"}
    if col in m:
        return sched_field({"date": str(row["date"]), "contract": row["contract"], "field": m[col]})
    if col in ("cum_cover_name", "cum_cover_fillable"):
        return sched_field({"ticker": row["ticker"], "date": str(row["date"]), "field": "cover_plan" if col == "cum_cover_name" else "cover_fill"})
    if col == "carry_until":
        return sched_field({"ticker": row["ticker"], "field": "carry_end"})
    raise NotImplementedError(col)


INDEP = {MGT_F: mgt_row, SCH_F: sch_row, STR_F: stress_row, GTS_F: gate_row, ROLL_F: roll_row, TRG_F: trigger_row, PTB_F: ptb_row,
         REC_F: rec_row, REX_F: rex_row, RC_F: rc_row, RCN_F: rcn_row, RCR_F: rcr_row, RCC_F: rcc_row, UBD_F: ub_row}


def _agg(xs, agg):
    if agg is None:
        if len(xs) != 1:
            raise KeyError(f"匹配 {len(xs)} 行")
        return xs[0]
    if agg == "count":
        return len(xs)
    if agg == "list":
        out = []
        for x in xs:
            if not missing(x) and str(x) not in out:
                out.append(str(x))
        return "、".join(out)
    if agg == "nunique":
        return len({str(x) for x in xs if not missing(x)})
    if agg in ("maxstr", "minstr"):
        ss = [str(x) for x in xs if not missing(x)]
        return max(ss) if agg == "maxstr" else min(ss)
    nums = [float(x) for x in xs if finite(x)]
    return {"max": max, "min": min, "sum": sum, "mean": lambda v: sum(v) / len(v)}[agg](nums)


def indep_value(spec):
    """独立重算：返回 (值, 是否用到独立实现)。csv 类的来源文件与列有独立实现时按行重算再聚合；calc 类逐项递归；其余照 value_of。"""
    if spec["kind"] == "csv" and spec["file"] in INDEP:
        sub = select(load_csv(spec["file"]), spec.get("where", {}))
        try:
            xs = [INDEP[spec["file"]](r, spec["col"]) for _, r in sub.iterrows()]
        except NotImplementedError:
            return value_of(spec), False
        if spec.get("agg") == "count":
            return len(xs), False
        return _agg(xs, spec.get("agg")), True
    if spec["kind"] == "calc":
        a, ua = indep_value(spec["a"])
        b, ub = indep_value(spec["b"])
        return value_of({**spec, "a": {"kind": "_const", "v": a}, "b": {"kind": "_const", "v": b}}), ua or ub
    return value_of(spec), False


NUM_RE = re.compile(r"[−\-+]?\d[\d,]*(?:\.\d+)?%?")


def numbers(s):
    out = []
    for t in NUM_RE.findall(s):
        try:
            out.append(float(t.replace(MINUS, "-").replace(",", "").rstrip("%")))
        except ValueError:
            pass
    return out


def num_in(d, pool):
    return any(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) for x in pool for a, b in ((d, x), (d / 100, x), (d, x / 100), (abs(d), abs(x))))


# ============================================================== 登记表与文档
def cells(line):
    parts = re.split(r"(?<!\\)\|", line.strip())[1:-1]
    return [c.strip().replace("\\|", "|") for c in parts]


def read_registry(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    declared = None
    for ln in lines:
        m = re.match(r"条目数：(\d+)", ln)
        if m:
            declared = int(m.group(1))
    hi = next(i for i, ln in enumerate(lines) if ln.startswith("| 编号 |"))
    head = cells(lines[hi])
    rows = []
    for ln in lines[hi + 2:]:
        if not ln.startswith("|"):
            break
        c = cells(ln)
        if len(c) != len(head):
            raise SystemExit(f"登记表列数不符：{ln[:100]}")
        rows.append(dict(zip(head, c)))
    man = None
    m = re.search(r"## 运行清单\s+```json\n(.*?)\n```", "\n".join(lines), flags=re.S)
    if m:
        man = json.loads(m.group(1))
    return head, rows, declared, man


class Document:
    def __init__(self, path):
        self.text = path.read_text(encoding="utf-8")
        self.lines = self.text.split("\n")
        self.heads = []
        for i, ln in enumerate(self.lines):
            m = re.match(r"^(#{1,6}) (.+)$", ln)
            if m:
                self.heads.append((i, len(m.group(1)), m.group(2).strip()))
        self.tables = {}
        for i, ln in enumerate(self.lines):
            m = re.match(r"^\*\*(表 [0-9.]+[a-z]?) (.*)\*\*$", ln)
            if not m:
                continue
            j = i + 1
            while j < len(self.lines) and not self.lines[j].startswith("|"):
                if self.lines[j].startswith("**表") or self.lines[j].startswith("#"):
                    break
                j += 1
            if j >= len(self.lines) or not self.lines[j].startswith("|"):
                continue
            a = j
            while j < len(self.lines) and self.lines[j].startswith("|"):
                j += 1
            tid = m.group(1)
            if tid in self.tables:
                raise SystemExit(f"表号重复：{tid}")
            block = [cells(x) for x in self.lines[a:j]]
            self.tables[tid] = {"span": (a, j), "header": block[0], "rows": block[2:], "caption": m.group(2)}
        self.masked = list(self.lines)
        self.table_line = {}
        for tid, t in self.tables.items():
            a, b = t["span"]
            for k in range(a, b):
                self.masked[k] = ""
                self.table_line[k] = tid
        self.line_title = []
        cur = "文首"
        hi = {i: t for i, _, t in self.heads}
        for i in range(len(self.lines)):
            if i in hi:
                cur = hi[i]
            self.line_title.append(cur)

    def section(self, title):
        for k, (i, lvl, t) in enumerate(self.heads):
            if t == title:
                end = len(self.lines)
                for j, lvl2, _ in self.heads[k + 1:]:
                    if lvl2 <= lvl:
                        end = j
                        break
                return "\n".join(self.masked[i:end])
        raise KeyError(title)

    def first_col(self, tid):
        return [r[0] for r in self.tables[tid]["rows"]] if tid in self.tables else []


def has_anchored(text, anchor, tok, right=""):
    return re.search(re.escape(anchor + tok) + r"(?![0-9]|[.,][0-9])" + re.escape(right), "\n" + text + "\n") is not None


# 允许清单（与生成脚本同义，独立维护）
ALLOWED = [
    r"§\s?\d+(\.\d+)*", r"表 \d+\.\d+[a-z]?", r"^#+ \d+(\.\d+)*", r"^\s*\d+\. ", r"第 \d+ (条|行|项)",
    r"\bV[1-5](?![0-9])", r"\bP\d{2}(?![0-9])", r"\bA[1-6](?![0-9])", r"\bT[1-4](?![0-9])", r"\bG[1-5](?![0-9])", r"\bD11\b", r"IV30", r"13F", r"cc14",
    r"\bv\d+(\.\d+)?\b", r"\bF5\b", r"N\(d2\)", r"\b(8-K|6-K|20-F|40-F|10-K|10-Q)\b",
    r"\d{4}-\d{2}-\d{2}", r"(?<![0-9.,+−-])(0[1-9]|1[0-2])-[0-3]\d(?![0-9%])", r"\d{2}:\d{2}",
    r"S [+−]\d%(?![0-9])",
    r"中点 − 1(?![0-9.,%])", r"sha256",
    r"`[^`]*`",
]


def residual_digits(text, tokens):
    cov = [False] * len(text)

    def mark(a, b):
        for k in range(a, b):
            cov[k] = True
    for pat in ALLOWED:
        for m in re.finditer(pat, text, flags=re.M):
            mark(m.start(), m.end())
    for tok in tokens:
        if not re.search(r"[0-9]", tok):
            continue
        for m in re.finditer(r"(?<![0-9.,])" + re.escape(tok) + r"(?![0-9]|[.,][0-9])", text):
            mark(m.start(), m.end())
    out, cur = [], ""
    for ch, c in zip(text, cov):
        if not c and ((ch.isdigit() and ch.isascii()) or (cur and ch in ".,%")):
            cur += ch
        elif cur:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return [x.rstrip(".,") for x in out if re.search(r"[0-9]", x)]


def path_tokens(span):
    out = []
    for t in re.findall(r"[\w./<>*\-]+", span, flags=re.ASCII):
        t = t.strip("[](),.").split(":")[0]
        if not t:
            continue
        if re.match(r"^(research|src|data|config)/", t) or (t.endswith(PATH_EXT) and "/" in t) or t in ("README.md", "CLAUDE.md", "HANDOFF.md"):
            out.append(t)
    return out


SELF_OUTPUTS = {p.relative_to(ROOT).as_posix() for p in (DOC, REG, OUT)}


def path_exists(t):
    if t in SELF_OUTPUTS:
        return True
    t2 = re.sub(r"<[^>]+>", "*", t)
    if "*" in t2:
        return bool(glob.glob(str(ROOT / t2)))
    return (ROOT / t).exists()


DASH_RE = re.compile(r"—|(?<![0-9A-Za-z])–|–(?![0-9A-Za-z])")


def sha(rel):
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def spec_tickers():
    """规格 §0 的固定研究名单；周度日期由 data.py 派生，不要求改写规格的历史示例日期。"""
    for ln in (ROOT / "research/cc14/sell/SPEC.md").read_text(encoding="utf-8").splitlines():
        if ln.startswith('- 刷新') and re.search(r'到 \d{4}-\d{2}-\d{2} 收盘', ln) and '十四只' in ln:
            toks = re.findall(r"\b[A-Z]{2,5}\b", ln)
            return list(dict.fromkeys(toks))
    raise SystemExit("规格中找不到名单行")


# ============================================================== 主流程
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doc", default=str(DOC))
    ap.add_argument("--registry", default=str(REG))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    doc_path, reg_path, out_path = Path(a.doc), Path(a.registry), Path(a.out)
    D = Document(doc_path)
    head, rows, declared, reg_man = read_registry(reg_path)
    cats = ["来源复核", "独立重算", "位置查找：表格", "位置查找：章节", "未登记数字", "结构", "反引号路径", "覆盖", "名单一致", "上游一致"]
    cnt = {c: [0, 0] for c in cats}
    fails, notes = [], []

    def tick(cat, ok, msg):
        cnt[cat][0] += 1
        if not ok:
            cnt[cat][1] += 1
            fails.append(f"[{cat}] {msg}")

    # 1、2 来源复核与位置查找
    titles = {t for _, _, t in D.heads}
    sec_cache, cell_tokens, sec_tokens = {}, {}, {}
    for r in rows:
        rid, txt, kind = r["编号"], r["文档中的写法"], r["类型"]
        mach = json.loads(r["机读条件"])
        try:
            if kind == "text":
                src, hs = mach["src"], mach.get("line_has", [])
                hit = [ln for ln in load_txt(mach["file"]) if src in ln and all(h in ln for h in hs)]
                if not hit:
                    tick("来源复核", False, f"{rid}：{mach['file']} 中找不到同时含 {src!r} 与 {hs} 的行")
                else:
                    bad = [d for d in numbers(txt) if not num_in(d, numbers(hit[0]))]
                    tick("来源复核", not bad and txt == src, f"{rid}：写法 {txt!r} 与原文不符或数字 {bad} 不在来源行里")
            else:
                exp = fmt(mach["fmt"], value_of(mach))
                tick("来源复核", exp == txt, f"{rid}：现场重算为 {exp!r}，登记为 {txt!r}")
        except Exception as e:  # noqa: BLE001
            tick("来源复核", False, f"{rid}：取值失败（{type(e).__name__}: {e}）")
        if kind != "text":
            try:
                v_ind, used = indep_value(mach)
                if used:
                    got = fmt(mach["fmt"], v_ind)
                    tick("独立重算", got == txt, f"{rid}：独立重算为 {got!r}，文档为 {txt!r}")
            except Exception as e:  # noqa: BLE001
                tick("独立重算", False, f"{rid}：独立重算失败（{type(e).__name__}: {e}）")
        loc = r["出现位置"]
        try:
            anchors = json.loads(r.get("左侧语境", "") or "[]")
            rights = json.loads(r.get("右侧语境", "") or "[]")
        except json.JSONDecodeError:
            anchors, rights = [], []
        is_table = loc.startswith("表 ") and bool(r["列"])
        if len(rights) != len(anchors) or any(x[0] != y[0] for x, y in zip(anchors, rights)) or not anchors:
            tick("位置查找：表格" if is_table else "位置查找：章节", False, f"{rid}：左右语境缺失或不对应")
            continue
        ctx = [(t_, x, y[1]) for (t_, x), y in zip(anchors, rights)]
        if is_table:
            if loc not in D.tables:
                tick("位置查找：表格", False, f"{rid}：文档中没有 {loc}")
                continue
            t = D.tables[loc]
            hdr = t["header"]
            row = next((x for x in t["rows"] if x and x[0] == r["行"]), None)
            if r["列"] not in hdr or row is None:
                tick("位置查找：表格", False, f"{rid}：{loc} 找不到行 {r['行']!r} 或列 {r['列']!r}")
                continue
            j = hdr.index(r["列"])
            for _, anc, rt in ctx:
                tick("位置查找：表格", len(row) > j and has_anchored(row[j], anc, txt, rt),
                     f"{rid}：{loc} 行 {r['行']!r} 列 {r['列']!r} 找不到 {anc + txt + rt!r}")
            cell_tokens.setdefault((loc, r["行"], r["列"]), []).append(txt)
        else:
            for title in loc.split("；"):
                if title not in titles:
                    tick("位置查找：章节", False, f"{rid}：找不到章节 {title!r}")
                    continue
                if title not in sec_cache:
                    sec_cache[title] = D.section(title)
                ancs = [(x, y) for t_, x, y in ctx if t_ == title]
                if not ancs:
                    tick("位置查找：章节", False, f"{rid}：登记表没有章节 {title!r} 的语境")
                for anc, rt in ancs:
                    tick("位置查找：章节", has_anchored(sec_cache[title], anc, txt, rt),
                         f"{rid}：章节 {title!r} 中找不到 {anc + txt + rt!r}")
                sec_tokens.setdefault(title, []).append(txt)
    # 3 未登记数字
    for k in sec_tokens:
        sec_tokens[k] = sorted(set(sec_tokens[k]), key=len, reverse=True)
    for k in cell_tokens:
        cell_tokens[k] = sorted(set(cell_tokens[k]), key=len, reverse=True)
    for i, ln in enumerate(D.lines):
        if i in D.table_line:
            tid = D.table_line[i]
            t = D.tables[tid]
            a0, _ = t["span"]
            if i in (a0, a0 + 1):
                res = residual_digits(ln, [])
                tick("未登记数字", not res, f"第 {i + 1} 行（{tid} 表头）：{res}")
                continue
            row = cells(ln)
            for j, cell in enumerate(row):
                col = t["header"][j] if j < len(t["header"]) else ""
                res = residual_digits(cell, cell_tokens.get((tid, row[0], col), []))
                tick("未登记数字", not res, f"第 {i + 1} 行（{tid} 行 {row[0]!r} 列 {col!r}）：{res}")
        elif re.search(r"[0-9]", ln):
            res = residual_digits(ln, sec_tokens.get(D.line_title[i], []))
            tick("未登记数字", not res, f"第 {i + 1} 行（章节 {D.line_title[i]!r}）：{res}")
    # 4 结构
    tick("结构", "{{" not in D.text and "}}" not in D.text, "文档残留 {{占位符}}")
    dash = [i + 1 for i, ln in enumerate(D.lines) if DASH_RE.search(ln)]
    tick("结构", not dash, f"文档含破折号：第 {dash[:10]} 行")
    tlist = [t for _, _, t in D.heads]
    dup = sorted({t for t in tlist if tlist.count(t) > 1})
    tick("结构", not dup, f"标题重复：{dup[:5]}")
    tick("结构", declared == len(rows), f"登记表声明 {declared} 条，实际 {len(rows)} 条")
    for col in ("机读条件", "左侧语境", "右侧语境"):
        tick("结构", col in head, f"登记表缺少“{col}”列")
    first_h2 = next((i for i, lvl, _ in D.heads if lvl == 2), len(D.lines))
    tick("结构", MARK in "\n".join(D.lines[:first_h2]), f"文首没有标注“{MARK}”")
    h2 = [t for _, lvl, t in D.heads if lvl == 2]
    ok = len(h2) == len(SECTIONS) and all(t.startswith(f"{k}. ") and SECTIONS[k] in t for k, t in enumerate(h2))
    tick("结构", ok, f"二级标题应依次为 §0 到 §7（{SECTIONS}），实际 {h2}")
    for i, ln in enumerate(D.lines):
        if "值不值得" in ln:
            tick("结构", "不再" in ln, f"第 {i + 1} 行出现“值不值得”而不是“不再讨论”的声明")
    # 5 反引号路径
    seen = set()
    for i, ln in enumerate(D.lines):
        for span in re.findall(r"`([^`\n]+)`", ln):
            for t in path_tokens(span):
                if t in seen:
                    continue
                seen.add(t)
                tick("反引号路径", path_exists(t), f"第 {i + 1} 行 `{t}` 不存在")
    # 6 覆盖
    names = spec_tickers()
    tick("覆盖", len(names) == 18, f"规格名单应为 18 只，读到 {len(names)} 只：{names}")
    for tid in ("表 0.3", "表 1.1", "表 2.1", "表 2.2", "表 5.1"):
        col0 = D.first_col(tid)
        tick("覆盖", sorted(col0) == sorted(names), f"{tid} 第一列应恰为规格的 18 只：缺 {sorted(set(names) - set(col0))}，多 {sorted(set(col0) - set(names))}")
    sec23 = D.section(next(t for t in titles if t.startswith("2.3 ")))
    for n in names:
        tick("覆盖", re.search(rf"^- \*\*{n}\*\*　", sec23, flags=re.M) is not None, f"§2.3 没有 {n} 的段落")
    cards = [t.split(" ", 1)[1] for _, lvl, t in D.heads if lvl == 3 and re.match(r"^4\.\d+ [A-Z]+$", t)]
    nosell_title = next((t for _, lvl, t in D.heads if lvl == 3 and t.startswith("4.") and "本期不卖新 call" in t), None)
    nosell = re.findall(r"^- \*\*([A-Z]+)\*\*：", D.section(nosell_title), flags=re.M) if nosell_title else []
    tick("覆盖", sorted(cards + nosell) == sorted(names) and not set(cards) & set(nosell),
         f"§4 卡片 {cards} 与“本期不卖新 call” {nosell} 应不重叠且合起来恰为 18 只")
    # 7 名单一致
    cmp_ = load_csv("research/cc14/sell/valuation/composite.csv")
    pos = load_csv(f"data/cc14/refresh/{ASOF_D}/positions.csv")
    shares = {r["ticker"]: float(r["shares_13f"]) for _, r in pos.iterrows()}
    exp_sell = sorted(sell_set())
    tick("名单一致", sorted(cards) == exp_sell, f"§4 卡片 {sorted(cards)}，按用户 ±{RC_BAND:.0%} 口径偏贵且有持股应为 {exp_sell}")
    dfr = defer_indep()
    exp_legs = sorted(t for t in exp_sell if t not in dfr)
    rsrc = {x["ticker"]: x["verdict_src"] for _, x in load_csv(REC_F).iterrows() if x["status"] == "推荐" and x["scenario"] == ADOPT}
    tick("名单一致", {t for t, v in rsrc.items() if v == "复核后偏贵"} == set(rc_names()) - set(dfr),
         f"recommendations.csv 的复核后偏贵名字 {sorted(t for t, v in rsrc.items() if v == '复核后偏贵')} 应为 {sorted(set(rc_names()) - set(dfr))}")
    rec = load_csv("research/cc14/sell/plan/recommendations.csv")
    radop = rec[(rec["scenario"] == "本项估值（采用）") & (rec["status"] == "推荐")]
    tick("名单一致", sorted(radop["ticker"].unique()) == exp_legs, f"recommendations.csv 推荐名字 {sorted(radop['ticker'].unique())} 与 {exp_legs} 不同")
    rdef = rec[(rec["scenario"] == ADOPT) & (rec["status"] == DEFER)]
    tick("名单一致", sorted(rdef["ticker"]) == sorted(dfr), f"recommendations.csv 推迟开仓名字 {sorted(rdef['ticker'])}，按规则 13 独立重算应为 {sorted(dfr)}")
    rcc = load_csv(RCC_F)
    for t in dfr:
        g = rcc[rcc["ticker"] == t]
        tick("名单一致", len(g) > 0 and set(g["status"]) <= {RCC_DEFER, "该档无腿"} and (g["status"] == RCC_DEFER).any(),
             f"recheck_conditional.csv 中 {t} 的状态 {sorted(set(g['status']))} 应为推迟开仓参考（另可有该档无腿）")
        st_ = vstop_scan(t)["stop_px"]
        tick("名单一致", len(g) > 0 and all(abs(float(x) - st_) < 1e-9 for x in g["stop_main"]),
             f"recheck_conditional.csv 中 {t} 的 stop_main 应为估值停止价 {st_}")
        tick("名单一致", not (sched_field({"field": "pauses"}) and any(x[0] == t for x in sched_field({"field": "pauses"})))
             and t not in set(load_csv(SCH_F)["ticker"]) and t not in set(load_csv(STR_F)["ticker"]) and t not in set(load_csv(PTB_F)["ticker"]),
             f"推迟开仓的 {t} 不应出现在下单顺序、压力与价格表中")
    t01 = D.first_col("表 0.1")
    tick("名单一致", sorted(t01) == sorted(radop["contract"]), f"表 0.1 合约 {t01} 与 recommendations.csv 不同")
    for k, n in enumerate(cards, 1):
        if n in dfr:
            tick("名单一致", f"表 4.{k}a" not in D.tables and f"表 4.{k}b" not in D.tables, f"推迟开仓的 {n}（§4.{k}）不应有推荐合约表与价格表")
            continue
        tid = f"表 4.{k}a"
        got = [x.split(" · ", 1)[-1] for x in D.first_col(tid)]
        want = sorted(radop[radop["ticker"] == n]["contract"])
        tick("名单一致", sorted(got) == want, f"{tid}（{n}）合约 {got} 应为 {want}")
        tidb = f"表 4.{k}b"
        hdr = D.tables.get(tidb, {}).get("header", [])
        shocks = load_json("research/cc14/sell/plan/run_manifest.json")["params"]["shocks"]
        want_h = ["合约"] + [f"S {'+' if s >= 0 else MINUS}{abs(round(s * 100))}%" for s in shocks]
        tick("名单一致", hdr == want_h, f"{tidb} 列名 {hdr} 应为 {want_h}")
    sch = load_csv(SCH_F)
    t02 = D.tables.get("表 0.2", {}).get("rows", [])
    n_qty = sum(1 for r in t02 if "全部合约" not in r[0])
    n_want = sched_field({"field": "n_orders"})
    tick("名单一致", n_qty == n_want, f"表 0.2 有量单 {n_qty} 行，按逐腿规则独立重排应为 {n_want} 行")
    n_pause = sum(1 for r in t02 if "全部合约" in r[0])
    n_pause_want = len(sched_field({"field": "pauses"}))
    tick("名单一致", n_pause == n_pause_want, f"表 0.2 暂停行 {n_pause}，按事件表独立重排的名字 × 暂停日 {n_pause_want}")
    keys_csv = sorted((str(r["date"]), r["contract"]) for _, r in sch.iterrows())
    keys_ind = sorted(sched_build()["legs"].keys())
    tick("名单一致", keys_csv == keys_ind, f"schedule.csv 的（日期, 合约）{len(keys_csv)} 行与独立重排的 {len(keys_ind)} 行不同")
    ptb = load_csv(PTB_F)
    for c, g in ptb[ptb["scenario"] == "本项估值（采用）"].groupby("contract"):
        t_ = str(g["ticker"].iloc[0])
        st_ = vstop_scan(t_)
        want = ext_grid(st_.get("stop_vs_S", float("nan")))
        got = sorted(round(float(x), 4) for x, s_ in zip(g["shock"], g["is_stop_col"]) if not truth(s_))
        tick("名单一致", got == want, f"price_table.csv {c} 的格点 {got} 与按停止价重排的 {want} 不同")
        fl = load_json(PLAN_MAN)["params"]["price_table_ext"].get("floor", float("-inf"))
        inr = finite(st_["stop_px"]) and st_["stop_vs_S"] >= fl - 1e-12     # 停止价在表的范围内才另列停止格
        tick("名单一致", int(sum(truth(x) for x in g["is_stop_col"])) == (1 if inr else 0), f"price_table.csv {c} 的停止价格数不对")
    # 免跑标记与停止价移动：plan 的列用于文档的筛选条件（哪些名字、哪些腿），逐行与独立重算比对
    for _, x in radop.iterrows():
        for col in ("stop_moves", "price_exempt", "reprice_exempt"):
            tick("名单一致", bool(truth(x[col])) == bool(rec_row(x, col)), f"recommendations.csv {x['contract']} 的 {col} 与独立重算不同")
    # 目标价算例的名字 = 有平均目标价的卖出名字（含推迟开仓的），每名两行（平均目标价下调、上调）
    rex = load_csv(REX_F)
    want_rex = sorted(t for t in exp_sell if finite(_pt_pair(t)[0]))
    tick("名单一致", sorted(set(rex["ticker"])) == want_rex and all((rex["ticker"] == t).sum() == 2 for t in want_rex),
         f"reprice_examples.csv 名字 {sorted(set(rex['ticker']))} 应为 {want_rex}（每名两行）")
    # 卖出名字的非申报行：一律不须重跑（用户口径的停止价只随目标价与申报变，--reprice 加 --pt 当天重算；规格综合的行只作参考）
    trg = load_csv(TRG_F)
    bad = trg[trg["ticker"].isin(exp_sell) & (trg["kind"] != "申报") & trg["rerun_required"].map(truth)]
    tick("名单一致", bad.empty, f"rerun_triggers.csv 卖出名字的非申报行有须重跑：{list(zip(bad['ticker'], bad['kind']))}")
    for n in exp_sell:
        sec01 = D.section(next(t for t in titles if t.startswith("0.1 ")))
        r_ = vstop_scan(n)
        if finite(r_["stop_px"]):
            tick("名单一致", f"{n} {fnum(r_['stop_px'], 2)}（" in sec01, f"§0.1 没有 {n} 的逐价停止价 {fnum(r_['stop_px'], 2)}")
    # 8 上游一致
    plan_man = load_json("research/cc14/sell/plan/run_manifest.json")
    for st in STAGES:
        m = load_json(f"research/cc14/sell/{st}/run_manifest.json")
        for sec in ("inputs", "code", "outputs"):
            d = m.get(sec, {})
            if not isinstance(d, dict):
                continue
            for f, h in d.items():
                h = h if isinstance(h, str) else (h.get("sha256") if isinstance(h, dict) else None)
                if not (isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h)):
                    continue
                if not (ROOT / f).is_file():
                    tick("上游一致", False, f"{st} 运行清单的 {sec} {f} 不存在")
                    continue
                cur = sha(f)
                if cur == h:
                    tick("上游一致", True, "")
                    continue
                frc = plan_man.get("fair_range_check", {})
                if (st == "options" and sec == "inputs" and f == "research/cc14/sell/valuation/composite.csv"
                        and frc.get("fair_range_sha_opt") == h and frc.get("fair_hi_match") == "是" and frc.get("fair_range_sha_now") == cur):
                    tick("上游一致", True, "")
                    notes.append("options 阶段用的 composite.csv 早于现行版本；plan 运行清单 fair_range_check 记录两版的合理价上沿一致（fair_hi_match = 是），plan 用现行版本。")
                    continue
                tick("上游一致", False, f"{st} 运行清单的 {sec} {f} sha256 与现场不同")
    if reg_man:
        for f, h in reg_man.get("inputs_sha256", {}).items():
            tick("上游一致", (ROOT / f).is_file() and sha(f) == h, f"登记表运行清单的输入 {f} 与现场不同（文档须重新生成）")
    else:
        tick("上游一致", False, "登记表缺少运行清单")

    n = sum(v[0] for v in cnt.values())
    status = {
        "status": "passed" if not fails and n > 0 else "failed",
        "script": "src/cc14/sell/verify_sell_doc.py",
        "spec": "research/cc14/sell/SPEC.md v0.3 §4",
        "doc": doc_path.relative_to(ROOT).as_posix() if doc_path.is_relative_to(ROOT) else str(doc_path),
        "doc_sha256": hashlib.sha256(doc_path.read_bytes()).hexdigest(),
        "registry": reg_path.relative_to(ROOT).as_posix() if reg_path.is_relative_to(ROOT) else str(reg_path),
        "registry_sha256": hashlib.sha256(reg_path.read_bytes()).hexdigest(),
        "sources_sha256": {f: sha(f) for f in sorted(SOURCES)},
        "n_registry_rows": len(rows),
        "n_tables": len(D.tables),
        "n_checks": n,
        "checks": [{"name": k, "n": v[0], "failed": v[1]} for k, v in cnt.items()],
        "n_failures": len(fails),
        "failures": fails[:300],
        "notes": sorted(set(notes)),
        "caveat": "只证明文档中的数字与登记来源（CSV、JSON、原文）现场重算一致、没有未登记的数字、路径存在、覆盖全部 18 只、名单与上游输出一致；不证明上游数据或结论正确，也不预测未来收益。",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out_path)
    for c in status["checks"]:
        print(f"  {c['name']:<12} {c['n'] - c['failed']}/{c['n']}")
    for f in fails[:40]:
        print("  FAIL", f)
    shown = out_path.relative_to(ROOT).as_posix() if out_path.is_relative_to(ROOT) else out_path
    print(f"[V_status] {status['status']}: verify_sell_doc {n - len(fails)}/{n} checks -> {shown}")
    return 0 if status["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
