"""从模板生成 research/CC14_SELL_PLAN.md 与数字登记表 research/cc14/sell/doc_numbers.md（规格 research/cc14/sell/SPEC.md v0.2 §4）。

读者是基金经理。回答用户 2026-10-03 的要求：18 只刷新到 2026-10-02 收盘，判定哪些估值偏贵，对偏贵的名字给出怎么卖备兑 call 最好
（行权价、到期、张数、挂单价、时点与持仓管理）；不再讨论值不值得卖。

模板：src/cc14/sell/doc/template.md
- {{id}}          行内数字或数据文字，按本文件的登记从来源取值、按格式键格式化。
- {{TABLE:name}}  表格，由本文件的表格函数从 CSV 生成；每个含数字或数据的单元格都登记一条。
- {{BLOCK:name}}  由数据决定写法的整句、整段或整节（其中再含 {{id}} 与 {{TABLE:name}}），先展开再替换。

来源有四类，全部写进登记表的“机读条件”（JSON），供 src/cc14/sell/verify_sell_doc.py 独立复核：
- csv：文件 + 筛选条件（where）+ 列 + 聚合（agg）+ 格式键（fmt）；
- json：文件 + 键路径（path）+ 格式键；
- text：文件中同时含原文 src 与定位字样 line_has 的一行；文档写法中的数字都须在该行出现；
- calc：两个取值的运算（op 见 OPS2）+ 格式键；可嵌套。
数据来源是 cc14-sell 各阶段的输出（research/cc14/sell/{data,fund,options,valuation,plan}/）、刷新目录 data/cc14/refresh/<ASOF>/、
规格、CLAUDE.md 与 research/STRATEGY_CC14.md 的原文。估值停止价（五项逐价重算）、逐腿下单顺序、单名压力、执行前闸门 G1–G5、V5 每日停止价、
重跑门槛、目标价变化算例与扩展价格表都取自 plan 输出（management.csv、schedule.csv、stress.csv、gates.csv、v5_rolling_stop.csv、
rerun_triggers.csv、reprice_examples.csv、price_table.csv）；本脚本不重算任何一项，核对脚本另行独立重算。
本脚本只取值、格式化与按数据选写法（选写法用到的比较只决定措辞，不进入文档）。
生成时还检查模板、BLOCK 与表格静态文字中占位符以外的阿拉伯数字：不在允许清单（章节号、表号、标签、日期、反引号内容等）里的一律报错退出；
文档不得含破折号（— 与不在两个字母数字之间的 –）。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/doc/build_doc.py
  可选 --out-doc PATH --out-reg PATH（测试用，写到别处）。
只读全部输入，只写上述两个文件。任何来源取不到值（行数不为 1、原文找不到、值为空）即报错退出，不静默补值。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import string
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import data as SD  # noqa: E402
ASOF_D, ASOF_S = str(SD.ASOF.date()), SD.d()   # 本期收盘日（cc14.sell.data.WEEKS 的最后一个）：YYYY-MM-DD 与 MM-DD
TPL = HERE / "template.md"
OUT_DOC = ROOT / "research" / "CC14_SELL_PLAN.md"
OUT_REG = ROOT / "research" / "cc14" / "sell" / "doc_numbers.md"
MINUS = "−"

S = "research/cc14/sell"
REC = f"{S}/plan/recommendations.csv"
MGT = f"{S}/plan/management.csv"
PRC = f"{S}/plan/principles.csv"
SCH = f"{S}/plan/schedule.csv"
PTB = f"{S}/plan/price_table.csv"
PLM = f"{S}/plan/run_manifest.json"
PLMD = f"{S}/plan/PLAN.md"
CMP = f"{S}/valuation/composite.csv"
LNS = f"{S}/valuation/lenses.csv"
RDC = f"{S}/valuation/reverse_dcf.csv"
V3O = f"{S}/valuation/v3_vs_other_session.csv"
VAM = f"{S}/valuation/run_manifest.json"
VAMD = f"{S}/valuation/VALUATION.md"
SNAP = "data/cc14/valuation/snapshot.csv"
TRG = f"{S}/plan/rerun_triggers.csv"
ROLL = f"{S}/plan/v5_rolling_stop.csv"
REX = f"{S}/plan/reprice_examples.csv"
STR = f"{S}/plan/stress.csv"
GTS = f"{S}/plan/gates.csv"
P_, A_ = SD.dk(SD.PREV_ASOF), SD.dk(SD.ASOF)          # 列名后缀：上一期、本期（如 1002、1009）
PS, AS = SD.d(SD.PREV_ASOF), SD.d(SD.ASOF)
CHG = f"{S}/data/changes_since_{P_}.csv"
EVT = f"{S}/data/events_since_{P_}.csv"
C_S1, C_S0, C_IVX1, C_IVX0 = f"S_{A_}", f"S_{P_}", f"iv30_ex_{A_}", f"iv30_ex_{P_}"
C_NE1, C_NE0, C_ST1, C_TM1 = f"next_earn_{A_}", f"next_earn_{P_}", f"status_{A_}", f"timing_{A_}"
C_VAL1, C_EXD1 = f"value_{A_}_usd", f"next_exdiv_{A_}"
WEEKLY = SD.PREV_REFRESH is not None                 # 周度刷新（10-02 之后各期）

QC = f"{S}/data/chain_qc.csv"
NXE = f"{S}/data/next_earnings.csv"
SCE = f"{S}/data/scheduled_company_events.csv"
CBL = f"{S}/data/cbrs_lockup_schedule.csv"
DAM = f"{S}/data/run_manifest.json"
REF = f"{S}/data/REFRESH.md"
VOL = f"{S}/options/vol_forecast.csv"
OPM = f"{S}/options/run_manifest.json"
FUM = f"{S}/fund/run_manifest.json"
SPEC = f"{S}/SPEC.md"
CLAUDE = "CLAUDE.md"
RCK = f"{S}/recheck/recheck.csv"
RCMD = f"{S}/recheck/RECHECK.md"
RCN = f"{S}/plan/recheck_names.csv"
RCR = f"{S}/plan/recheck_rules.csv"
RCC = f"{S}/plan/recheck_conditional.csv"
UBD = f"{S}/user_band/user_band.csv"
RV4 = f"{S}/recheck/recheck_v4_flips.csv"
TRV = f"{S}/plan/tier_review.csv"
FVF = f"{S}/recheck/method/fair_value_families.csv"
V1R = f"{S}/recheck/method/v1_readings.csv"
V2I = f"{S}/recheck/method/v2_info.csv"
GRC = f"{S}/recheck/method/group_compare.csv"
RC_SRC = "复核后偏贵"
RC_FAM_LAB = {"fam_peer_fair": "同业相对家族", "fam_analyst_fair": "分析师目标价家族", "fam_mktdcf_fair": "市场同口径 DCF 家族",
              "fam_hist_fair": "本股历史倍数家族"}

ADOPT = "本项估值（采用）"
USERS = "用户 09-28 结论（对照，未采用）"
EIGHTEEN = ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL", "MU", "HBM", "INTC", "NBIS", "LITE", "CBRS",
            "TSM", "NVDA", "GOOGL", "CRWV"]
SHOCKS = [("m4", "S −4%"), ("m2", "S −2%"), ("0", "S +0%"), ("p2", "S +2%"), ("p4", "S +4%")]


# ============================================================== 格式
SIGN_EXTRA = 4


def _num(v, nd, scale=1.0, sign=False, suffix="", comma=True):
    x = float(v) * scale
    if not math.isfinite(x):
        raise ValueError(f"非有限值 {v!r}")
    if sign and x != 0:
        nd0 = nd
        while re.fullmatch(r"-?[0,.]+", f"{x:.{nd}f}") and nd < nd0 + SIGN_EXTRA:
            nd += 1
        s = f"{abs(x):,.{nd}f}" if comma else f"{abs(x):.{nd}f}"
        return ("+" if x > 0 else MINUS) + s + suffix
    s = f"{x:,.{nd}f}" if comma else f"{x:.{nd}f}"
    if s.startswith("-"):
        body = s[1:]
        s = body if re.fullmatch(r"[0,.]+", body) else MINUS + body
    return s + suffix


def _truth(x):
    return str(x) in ("True", "true", "1", "1.0")


def _join(v):
    if isinstance(v, (list, tuple)):
        return "、".join(str(x) for x in v)
    return str(v).replace(" ", "、")


EST_TEXT = {"estimated": "估计", "scheduled": "已确认", "declared": "已宣告"}
EVT_TYPE_TEXT = {"investor_day": "公司主办的投资者日", "investor_conference": "管理层出席投资者会议"}


def _make_fmts():
    f = {}
    for nd in range(5):
        f[f"f{nd}"] = (lambda v, nd=nd: _num(v, nd), f"{nd} 位小数（千分位）")
        f[f"sf{nd}"] = (lambda v, nd=nd: _num(v, nd, sign=True), f"{nd} 位小数，带正负号（非零值舍入为 0 时逐位加小数，最多加 {SIGN_EXTRA} 位）")
        f[f"p{nd}"] = (lambda v, nd=nd: _num(v, nd, 100, suffix="%"), f"×100，{nd} 位小数，加 %")
        f[f"sp{nd}"] = (lambda v, nd=nd: _num(v, nd, 100, True, "%"), f"×100，{nd} 位小数，带正负号，加 %")
    f["mf1"] = (lambda v: _num(v, 1, 1e-6), "÷1,000,000，1 位小数（千分位）")
    f["i"] = (lambda v: _num(round(float(v)), 0), "整数（千分位）")
    f["raw"] = (lambda v: str(v), "原样")
    f["date"] = (lambda v: str(v)[:10], "日期")
    f["yn"] = (lambda v: "是" if _truth(v) else "否", "True 写作“是”，其余写作“否”")
    f["cross"] = (lambda v: "跨" if _truth(v) else "不跨", "True 写作“跨”，其余写作“不跨”")
    f["mo"] = (lambda v: "标准月度" if _truth(v) else "周度", "True 写作“标准月度”，其余写作“周度”")
    f["est"] = (lambda v: EST_TEXT[str(v)], "estimated 写作“估计”，scheduled 写作“已确认”，declared 写作“已宣告”")
    f["evt"] = (lambda v: EVT_TYPE_TEXT[str(v)], "investor_day 写作“公司主办的投资者日”，investor_conference 写作“管理层出席投资者会议”")
    f["join"] = (_join, "列表（或以空格分隔的文字）以顿号连接")
    f["n"] = (lambda v: str(len(v)), "列表长度")
    return f


FMTS = _make_fmts()

# ============================================================== 取值
_CSV: dict[str, pd.DataFrame] = {}
_JSON: dict[str, object] = {}
_TXT: dict[str, list[str]] = {}
USED_FILES: set[str] = set()


def load_csv(rel):
    if rel not in _CSV:
        _CSV[rel] = pd.read_csv(ROOT / rel, low_memory=False)
        USED_FILES.add(rel)
    return _CSV[rel]


def load_json(rel):
    if rel not in _JSON:
        _JSON[rel] = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        USED_FILES.add(rel)
    return _JSON[rel]


def load_txt(rel):
    if rel not in _TXT:
        _TXT[rel] = (ROOT / rel).read_text(encoding="utf-8").splitlines()
        USED_FILES.add(rel)
    return _TXT[rel]


CMP_OPS = {"gt": lambda s, v: s > v, "ge": lambda s, v: s >= v, "lt": lambda s, v: s < v, "le": lambda s, v: s <= v}


def mask(df: pd.DataFrame, where: dict) -> pd.Series:
    m = pd.Series(True, index=df.index)
    for k, v in where.items():
        if k not in df.columns:
            raise KeyError(f"列 {k} 不存在")
        col = df[k]
        if isinstance(v, dict):
            for op, x in v.items():
                if op in CMP_OPS:
                    m &= CMP_OPS[op](pd.to_numeric(col, errors="coerce"), x).fillna(False)
                elif op == "ne":
                    m &= col.astype(str) != str(x)
                elif op == "notna":
                    m &= col.notna() if x else col.isna()
                elif op == "contains":
                    m &= col.astype(str).str.contains(x, regex=False)
                else:
                    raise ValueError(f"未知运算 {op}")
        elif isinstance(v, list):
            m &= col.astype(str).isin([str(x) for x in v])
        elif isinstance(v, bool):
            m &= col.astype(str) == str(v)
        elif isinstance(v, (int, float)):
            m &= (pd.to_numeric(col, errors="coerce") - v).abs() < 1e-9
        else:
            m &= col.astype(str) == str(v)
    return m


def csv_value(file, where, col, agg=None):
    df = load_csv(file)
    sub = df[mask(df, where)]
    if agg is None:
        if len(sub) != 1:
            raise KeyError(f"{file} {where} {col}：匹配 {len(sub)} 行（应为 1 行）")
        v = sub.iloc[0][col]
    elif agg == "count":
        return int(len(sub))
    else:
        if len(sub) == 0:
            raise KeyError(f"{file} {where}：0 行")
        s = sub[col]
        if agg == "list":
            return "、".join(dict.fromkeys(s.dropna().astype(str)))
        if agg == "nunique":
            return int(s.nunique())
        if agg in ("maxstr", "minstr"):
            xs = s.dropna().astype(str)
            return max(xs) if agg == "maxstr" else min(xs)
        v = getattr(pd.to_numeric(s, errors="coerce"), agg)()
    if v is None or (isinstance(v, float) and not math.isfinite(v)) or (not isinstance(v, str) and pd.isna(v)):
        raise ValueError(f"{file} {where} {col}：值为空")
    if isinstance(v, np.generic):
        v = v.item()
    return v


def json_value(file, path):
    o = load_json(file)
    for p in path:
        o = o[p]
    return o


OPS2 = {"div": lambda a, b: a / b, "sub": lambda a, b: a - b, "add": lambda a, b: a + b, "mul": lambda a, b: a * b,
        "absdiv": lambda a, b: abs(a) / b, "max": lambda a, b: max(a, b), "min": lambda a, b: min(a, b),
        "avg": lambda a, b: (a + b) / 2, "divm1": lambda a, b: a / b - 1, "mulexp": lambda a, b: a * math.exp(b),
        "div1p": lambda a, b: a / (1 + b), "div1m": lambda a, b: a / (1 - b)}


def spec_value(spec):
    k = spec["kind"]
    if k == "csv":
        return csv_value(spec["file"], spec.get("where", {}), spec["col"], spec.get("agg"))
    if k == "json":
        return json_value(spec["file"], spec["path"])
    if k == "calc":
        return OPS2[spec["op"]](float(spec_value(spec["a"])), float(spec_value(spec["b"])))
    raise ValueError(k)


def spec_files(spec):
    if spec["kind"] == "calc":
        return spec_files(spec["a"]) | spec_files(spec["b"])
    return {spec["file"]}


# ============================================================== 估值停止价与逐腿下单顺序（读 plan 输出）
# 两者都由 src/cc14/sell/plan.py 计算：五项逐价停止价写在 management.csv（valuation_stop_px、valuation_stop_vs_S、valuation_stop_lens、
# valuation_stop_changes），逐腿下单顺序写在 schedule.csv（qty、cum_qty、phase、stage_target、cum_cover_name、cum_cover_fillable、conditional、
# carry_until）。本文只取值；核对脚本另行独立重算两者（逐分扫描的五项停止价、按 §5 第 3 条重排的下单顺序）。
VS_COL = {"stop_px": "valuation_stop_px", "stop_vs_S": "valuation_stop_vs_S", "changes": "valuation_stop_changes", "lens": "valuation_stop_lens"}
SC_COL = {"qty": "qty", "cum": "cum_qty", "stage": "phase", "target": "stage_target", "rank": "order_rank", "date": "date",
          "contract": "contract", "ticker": "ticker"}


def VS(t, field):
    return cs(MGT, {"ticker": t}, VS_COL[field])


def has_stop(t):
    return has(MGT, {"ticker": t}, "valuation_stop_px")


def sched_days():
    return sorted(load_csv(SCH)["date"].astype(str).unique())


def SC(date=None, contract=None, ticker=None, field=None):
    """schedule.csv 的取值：逐腿各列按（日期, 合约）；名字覆盖按（日期, 名字, 序 1）；顺延截止日与期末累计取最后一日。"""
    if field in SC_COL:
        return cs(SCH, {"date": date, "contract": contract}, SC_COL[field])
    if field in ("cover_plan", "cover_fill"):
        return cs(SCH, {"date": date, "ticker": ticker, "order_rank": 1}, "cum_cover_name" if field == "cover_plan" else "cum_cover_fillable")
    if field == "carry_end":
        return cs(SCH, {"date": sched_days()[-1], "ticker": ticker, "order_rank": 1}, "carry_until")
    if field == "end_cum":
        return cs(SCH, {"date": sched_days()[-1], "contract": contract}, "cum_qty")
    raise ValueError(field)


def sched_rows(t, d):
    """该名字该日的 schedule.csv 行，按序（只决定写哪几行与行序）。"""
    rs = rows(SCH, {"ticker": t, "date": d}, ["contract", "order_rank", "phase", "qty", "conditional", "note"])
    return sorted(rs, key=lambda r: int(r["order_rank"]))


# ============================================================== 登记
NUM_RE = re.compile(r"[−\-+]?\d[\d,]*(?:\.\d+)?%?")


def _numbers(s):
    out = []
    for t in NUM_RE.findall(s):
        try:
            out.append(float(t.replace(MINUS, "-").replace(",", "").rstrip("%")))
        except ValueError:
            pass
    return out


def _num_in(d, pool):
    return any(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) for x in pool for a, b in ((d, x), (d / 100, x), (d, x / 100), (abs(d), abs(x))))


class Entry:
    def __init__(self, spec: dict, fmt: str | None = None, doc: str | None = None):
        self.spec, self.fmt = spec, fmt
        if spec["kind"] == "text":
            lines = load_txt(spec["file"])
            hits = [i for i, ln in enumerate(lines) if spec["src"] in ln and all(h in ln for h in spec.get("line_has", []))]
            if not hits:
                raise SystemExit(f"[text] {spec['file']}：找不到同时含 {spec['src']!r} 与 {spec.get('line_has')} 的行")
            self.line = hits[0] + 1
            self.raw = spec["src"]
            self.doc = doc if doc is not None else spec["src"]
            bad = [d for d in _numbers(self.doc) if not _num_in(d, _numbers(lines[hits[0]]))]
            if bad:
                raise SystemExit(f"[text] 写法 {self.doc!r} 中的 {bad} 不在 {spec['file']} 第 {self.line} 行")
        else:
            try:
                self.raw = spec_value(spec)
            except (KeyError, ValueError, IndexError, TypeError) as e:
                raise SystemExit(f"[{spec['kind']}] 取值失败：{spec}：{e}")
            if fmt not in FMTS:
                raise SystemExit(f"未知格式键 {fmt}")
            try:
                self.doc = FMTS[fmt][0](self.raw)
            except (ValueError, TypeError, KeyError) as e:
                raise SystemExit(f"格式化失败：{spec} {fmt}：{e}")
            self.line = None
        if "\n" in self.doc or "|" in self.doc and False:
            raise SystemExit(f"写法含换行：{spec}")
        self.loc: list[str] = []
        self.row = self.col = ""
        self.anchors: list[list[str]] = []
        self.rights: list[list[str]] = []

    def machine(self):
        d = dict(self.spec)
        if self.fmt:
            d["fmt"] = self.fmt
        return json.dumps(d, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o))

    def src_file(self):
        return "；".join(sorted(spec_files(self.spec)))

    def where_desc(self):
        s = self.spec
        if s["kind"] == "csv":
            w = "；".join(f"{k} = {v}" for k, v in s.get("where", {}).items()) or "全部行"
            return f"{w}；列 {s['col']}" + (f"；聚合 {s['agg']}" if s.get("agg") else "")
        if s["kind"] == "json":
            return "键路径 " + " → ".join(str(p) for p in s["path"])
        if s["kind"] == "text":
            return f"第 {self.line} 行原文 “{s['src']}”" + (f"，同行含 {'、'.join(s['line_has'])}" if s.get("line_has") else "")
        return f"{s['op']}（见机读条件）"

    def raw_desc(self):
        r = self.raw
        if isinstance(r, float):
            return f"{r:.10g}"
        if isinstance(r, list):
            return " ".join(map(str, r))
        return str(r)


REG: dict[str, Entry] = {}


def _reg(id_, e: Entry):
    if id_ in REG:
        raise SystemExit(f"重复编号 {id_}")
    REG[id_] = e
    return e


def cs(file, where, col, agg=None):
    return {"kind": "csv", "file": file, "where": where, "col": col, "agg": agg}


def js(file, path):
    return {"kind": "json", "file": file, "path": list(path)}


def ck(op, a, b):
    return {"kind": "calc", "op": op, "a": a, "b": b}


def _ph(id_, spec, fmt=None, doc=None):
    """行内占位符：登记（同编号须同定义）并返回 {{id}}。"""
    if id_ in REG:
        e = REG[id_]
        if e.spec != spec or e.fmt != fmt or (doc is not None and e.doc != doc):
            raise SystemExit(f"编号 {id_} 重复且定义不同")
    else:
        _reg(id_, Entry(spec, fmt, doc))
    return "{{" + id_ + "}}"


def pc(id_, file, where, col, fmt, agg=None):
    return _ph(id_, cs(file, where, col, agg), fmt)


def pj(id_, file, path, fmt):
    return _ph(id_, js(file, path), fmt)


def pt(id_, file, src, line_has=None, doc=None):
    return _ph(id_, {"kind": "text", "file": file, "src": src, "line_has": line_has or []}, None, doc)


def pk(id_, spec, fmt):
    return _ph(id_, spec, fmt)


def E(file, where, col, fmt, agg=None):
    """未编号的 csv 取值（表格单元格使用，编号由表格给出）。"""
    return Entry(cs(file, where, col, agg), fmt)


def EK(spec, fmt):
    return Entry(spec, fmt)


def val(file, where, col, agg=None):
    """只在生成逻辑中使用的取值（决定写哪句话、哪几行），不进入文档。"""
    return csv_value(file, where, col, agg)


def has(file, where, col):
    """唯一一行的该列是否非空（只决定写法）。"""
    df = load_csv(file)
    sub = df[mask(df, where)]
    if len(sub) != 1:
        raise SystemExit(f"{file} {where}：匹配 {len(sub)} 行（应为 1 行）")
    v = sub.iloc[0][col]
    return not (v is None or (not isinstance(v, str) and pd.isna(v)))


def rows(file, where, cols):
    """生成逻辑用：满足条件的行（只决定写哪几行，取值仍按每行的唯一条件登记）。"""
    df = load_csv(file)
    return df[mask(df, where)][cols].to_dict("records")


# ============================================================== 表格
class Cat:
    """复合单元格：按模板把几条取值拼成一格；每条单独登记（列名后加 #序号）。"""

    def __init__(self, tmpl, *entries):
        self.tmpl, self.entries = tmpl, entries


ANCHOR_LEN = 24
RIGHT_LEN = 6


def anchor_of(prefix):
    """左侧语境：写法左边紧挨着的最多 ANCHOR_LEN 个字符；不足时前加换行符，表示从行首或格首起。"""
    return prefix[-ANCHOR_LEN:] if len(prefix) >= ANCHOR_LEN else "\n" + prefix


def right_of(suffix):
    """右侧语境：写法右边紧挨着的最多 RIGHT_LEN 个字符；行尾或格尾在其内时截到那里并以换行符结尾。"""
    cut = suffix.split("\n", 1)[0]
    return cut[:RIGHT_LEN] if len(cut) >= RIGHT_LEN else cut + "\n"


class Table:
    def __init__(self, tid, caption, headers):
        self.tid, self.caption, self.headers, self.rows, self.static = tid, caption, headers, [], []

    def add(self, cells):
        if len(cells) != len(self.headers):
            raise SystemExit(f"{self.tid} 列数不符：{len(cells)} 对 {len(self.headers)}")
        c0 = cells[0]
        label = (c0.doc if isinstance(c0, Entry) else c0.tmpl.format(*[e.doc for e in c0.entries]) if isinstance(c0, Cat) else str(c0))
        if "|" in label:
            raise SystemExit(f"行名含 |：{label}")
        if any(r[0] == label for r in self.rows):
            raise SystemExit(f"{self.tid} 行名重复：{label}")
        out = []
        for j, c in enumerate(cells):
            col = self.headers[j]
            if isinstance(c, Entry):
                c = Cat("{}", c)
            if isinstance(c, Cat):
                pieces, lit_acc = [], ""
                for lit, fld, _, _ in string.Formatter().parse(c.tmpl):
                    lit_acc += lit
                    if fld is not None:
                        pieces.append(lit_acc)
                        lit_acc = ""
                pieces.append(lit_acc)
                if len(pieces) != len(c.entries) + 1:
                    raise SystemExit(f"复合单元格模板与取值数不符：{c.tmpl}")
                full = c.tmpl.format(*[e.doc for e in c.entries])
                acc = ""
                for i, e in enumerate(c.entries):
                    _reg(f"{self.tid}[{label}|{col}#{i}]", e)
                    e.loc, e.row, e.col = [self.tid], label, col
                    acc += pieces[i]
                    e.anchors.append([self.tid, anchor_of(acc)])
                    acc += e.doc
                    e.rights.append([self.tid, right_of(full[len(acc):])])
                out.append(full)
                self.static.append(c.tmpl.replace("{}", " "))
            elif c is None:
                out.append("无")
            else:
                out.append(str(c))
                self.static.append(str(c))
        self.rows.append(out)

    def static_texts(self):
        return [self.caption] + list(self.headers) + self.static

    def md(self):
        esc = lambda s: str(s).replace("|", "\\|")
        lines = [f"**{self.tid} {self.caption}**", "", "| " + " | ".join(esc(h) for h in self.headers) + " |",
                 "|" + "---|" * len(self.headers)]
        lines += ["| " + " | ".join(esc(x) for x in r) + " |" for r in self.rows]
        return "\n".join(lines)


TABLES: dict = {}
BLOCKS: dict = {}


def table(name, fn):
    TABLES[name] = fn
    return "{{TABLE:" + name + "}}"


# ============================================================== 名单（只决定写法与行序）
def adopted(where=None):
    w = {"scenario": ADOPT}
    w.update(where or {})
    return w


def sell_names():
    """偏贵且有持股、本期卖备兑 call 的名字，按 10-02 持仓市值从大到小（只决定顺序）。"""
    names = list(dict.fromkeys(r["ticker"] for r in rows(REC, adopted({"status": "推荐"}), ["ticker"])))
    return sorted(names, key=lambda t: -float(val(CHG, {"ticker": t}, C_VAL1)))


def legs(t, scenario=ADOPT):
    """该名字的推荐合约，按下单顺序。"""
    rs = rows(REC, {"scenario": scenario, "ticker": t, "status": "推荐"}, ["contract", "order_rank"])
    return [r["contract"] for r in sorted(rs, key=lambda r: r["order_rank"])]


DEFER = "推迟开仓"                       # plan.py 规则 13：recommendations.csv 的状态
RCC_DEFER = f"推迟开仓参考（按 {ASOF_S} 推算）"  # recheck_conditional.csv 中推迟开仓名字的参考腿


def defer_names():
    """卖出名字中推迟开仓的（本期没有 10-02 窗口的腿），按 10-02 持仓市值从大到小（只决定顺序）。"""
    names = [r["ticker"] for r in rows(REC, adopted({"status": DEFER}), ["ticker"])]
    return sorted(names, key=lambda t: -float(val(CHG, {"ticker": t}, C_VAL1)))


def card_names():
    """§4 有卡片的名字：有推荐合约的在前，推迟开仓的在后。"""
    return sell_names() + defer_names()


def is_rc(t):
    """复核后偏贵、本期按复核结论卖（或推迟开仓）的名字（只决定写法）。"""
    return bool(rows(REC, adopted({"ticker": t, "status": ["推荐", DEFER], "verdict_src": RC_SRC}), ["ticker"]))


def rc_names():
    """复核后偏贵、本期有推荐合约的名字。"""
    return [t for t in sell_names() if is_rc(t)]


def rc_sold():
    """复核后偏贵的全部卖出名字（含推迟开仓）。"""
    return [t for t in card_names() if is_rc(t)]


def rc_tickers():
    """估值复核覆盖的名字（recheck.csv 的行序）。"""
    return [r["ticker"] for r in rows(RCK, {}, ["ticker"])]


def band_ph():
    return pj("plm.rcband", PLM, ["recheck", "band"], "p0")


def band_val():
    """用户口径的数值（plan 运行清单 recheck.band）：只用于筛选条件与选写法。"""
    return float(load_json(PLM)["recheck"]["band"])


def W(t, contract, scenario=ADOPT):
    return {"scenario": scenario, "ticker": t, "contract": contract}


def lst(id_, items):
    """把若干占位符以顿号连接；空列表写“无”。"""
    return "、".join(items) if items else "无"


# ============================================================== 文首
def blk_head():
    return (f"规格 `research/cc14/sell/SPEC.md` {pt('spec.ver', SPEC, 'v0.4', ['研究规格'])}。"
            "本文由 `src/cc14/sell/doc/build_doc.py` 从 `research/cc14/sell/` 各阶段的输出生成，每个数字的来源登记在 "
            "`research/cc14/sell/doc_numbers.md`，由 `src/cc14/sell/verify_sell_doc.py` 独立核对。"
            f"数据截至 {pj('asof', VAM, ['asof'], 'date')} 收盘。")


# ============================================================== §0
# ============================================================== §1
def md_quote(file: str, pattern: str, group: int = 0) -> str:
    """来源 md 里按正则取一句原文（文字随每期数据变，不手写）。"""
    m = re.search(pattern, Path(ROOT / file).read_text(encoding="utf-8"))
    if not m:
        raise SystemExit(f"{file}：找不到 {pattern}")
    return m.group(group)


def ref_quote(pattern: str, group: int = 0) -> str:
    """REFRESH.md 里按正则取一句原文（周度刷新时文字随数据变，不手写）。"""
    m = re.search(pattern, Path(ROOT / REF).read_text(encoding="utf-8"))
    if not m:
        raise SystemExit(f"{REF}：找不到 {pattern}")
    return m.group(group)


def stale_chains() -> list[str]:
    """本期没有有效报价、仅保留上市合约目录的名字。"""
    out = []
    for t in EIGHTEEN:
        q = pd.read_parquet(ROOT / "data" / "cc14" / "chains" / ASOF_D / f"{t}.parquet")
        if "quote_current" in q and not q.quote_current.any():
            out.append(t)
    return out


def blk_refresh():
    out = []
    out.append("- " + pt("ref.px", REF, ref_quote(r"价格：\d+ 只（目标 18 只、同业池其余 11 只、SPY）到 \d{4}-\d{2}-\d{2}，共 [\d,]+ 行"))
               + f"，写在 `data/cc14/refresh/{ASOF_D}/prices_daily.csv`；上一期与 cc14 的原文件都不动。")
    st = stale_chains()
    out.append(f"- 期权链：已为全部名字请求 {ASOF_S} 报价（`data/cc14/chains/{ASOF_D}/<T>.parquet`，原始 JSON 在 `raw/`）。质检状态为 ok 的 "
               f"{pc('qc.ok', QC, {'status': 'ok'}, 'ticker', 'i', 'count')} / {pc('qc.n', QC, {}, 'ticker', 'i', 'count')} 只；"
               + pt("ref.qc", REF, ref_quote(r"18 只链文件的 underlying_price 与 \S+ close_raw 相差不超过 0\.005 美元的有 \d+/\d+ 只")) + "。"
               + (f"{'、'.join(st)} 缺 {ASOF_S} 有效报价：公开源没有更新，标准链只保留上市合约目录，行情字段已清空，禁止选约。"
                  "处理规则见 `src/cc14/sell/prepare_unquoted_chains.py`，质检见 `research/cc14/sell/data/chain_qc.csv`；取得新报价后再重跑曲面、底价与推荐。" if st else ""))
    if not WEEKLY:
        out.append("- 财报日：" + pt("ref.earn", REF, ref_quote(r"财报：(.*?未见公司公告）)", 1))
                   + "。MU 的下一次财报日由 "
                   + f"{pc('chg.e0925.MU', CHG, {'ticker': 'MU'}, C_NE0, 'date')} 改为 {pc('chg.e1002.MU', CHG, {'ticker': 'MU'}, C_NE1, 'date')}（{pc('chg.s1002.MU', CHG, {'ticker': 'MU'}, C_ST1, 'est')}）。")
    else:
        chg = [r["ticker"] for r in rows(CHG, {}, ["ticker", "earn_date_changed", "earn_status_changed"])
               if str(r["earn_date_changed"]) == "True" or str(r["earn_status_changed"]) == "True"]
        segs = [f"{pc(f'chg.e0.{t}', CHG, {'ticker': t}, C_NE0, 'date')} → {pc(f'chg.e1.{t}', CHG, {'ticker': t}, C_NE1, 'date')}"
                f"（{pc(f'chg.s1.{t}', CHG, {'ticker': t}, C_ST1, 'est')}）" for t in chg]
        out.append("- 财报日：" + pt("ref.earn", REF, ref_quote(r"财报：(.*?未见公司公告）)", 1))
                   + "。本期公告或改动的：" + "；".join(f"{t} {x}" for t, x in zip(chg, segs)) + "。" if chg else "。")
    out.append(f"- 持仓：13F 股数不变，S 取 {ASOF_S} 收盘（`data/cc14/refresh/{ASOF_D}/positions.csv`）。")
    out.append("- 基本面与一致预期：SEC EDGAR companyfacts 与申报原文、yfinance（`research/cc14/sell/fund/FUND.md`）；"
               + pj("fum.yf", FUM, ["yf_http_note"], "raw") + "。")
    return "\n".join(out)


def t_chg():
    tb = Table("表 1.1", f"逐名变化 {PS} → {ASOF_S}（收盘价未复权；IV30 剔除财报为扣除财报事件方差后的常数期限隐含波动率；σ_P 为 F5 方法在 {ASOF_S} 的预测，取 `sigma_P_h42`）",
               ["代码", f"{PS} 收盘", f"{ASOF_S} 收盘", "涨跌", "最大单日涨（日期）", "最大单日跌（日期）", f"IV30 剔除财报 {PS} → {ASOF_S}",
                "σ_P", "下一次财报（状态，时段）", "下一次除息", "13F 股数", f"{ASOF_S} 市值（百万美元）"])
    for t in EIGHTEEN:
        w = {"ticker": t}
        ex = (Cat("{} {}（{}）", E(CHG, w, C_EXD1, "date"), E(CHG, w, "next_exdiv_amount", "f3"), E(CHG, w, "next_exdiv_status", "est"))
              if has(CHG, w, C_EXD1) else "无")
        tb.add([E(CHG, w, "ticker", "raw"), E(CHG, w, C_S0, "f2"), E(CHG, w, C_S1, "f2"), E(CHG, w, "ret_close_raw", "sp1"),
                Cat("{}（{}）", E(CHG, w, "max_up", "sp1"), E(CHG, w, "max_up_date", "raw")),
                Cat("{}（{}）", E(CHG, w, "max_down", "sp1"), E(CHG, w, "max_down_date", "raw")),
                (Cat("{} → {}（{}）", E(CHG, w, C_IVX0, "p1"), E(CHG, w, C_IVX1, "p1"), E(CHG, w, "d_iv30_ex_pts", "sf1"))
                 if has(CHG, w, C_IVX0) and has(CHG, w, C_IVX1) else
                 Cat("{} → 缺本期报价", E(CHG, w, C_IVX0, "p1")) if has(CHG, w, C_IVX0) else
                 Cat("上期缺报价 → {}", E(CHG, w, C_IVX1, "p1")) if has(CHG, w, C_IVX1) else "两期均缺有效报价"),
                E(VOL, w, "sigma_P_h42", "p1"),
                Cat("{}（{}，{}）", E(CHG, w, C_NE1, "date"), E(CHG, w, C_ST1, "est"), E(CHG, w, C_TM1, "raw")),
                ex, E(CHG, w, "shares_13f", "i"), E(CHG, w, C_VAL1, "mf1")])
    return tb


def blk_events():
    if WEEKLY:
        return blk_events_week()
    out = []
    # MU 财报
    w = {"ticker": "MU", "type": "earnings_reported"}
    j = {"ticker": "MU", "type": "earnings_jump_J_2d"}
    r1 = {"ticker": "MU", "type": "earnings_reaction_1d"}
    se = {"ticker": "MU", "type": "earnings_implied_sigma_E_0925"}
    dv = {"ticker": "MU", "type": "dividend_declared"}
    out.append(f"- **MU 财报（{pc('ev.mu.d', EVT, w, 'date', 'raw')}）。** {pc('ev.mu.s', EVT, w, 'summary_zh', 'raw')}。"
               f"两日跳空 J = {pc('ev.mu.j', EVT, j, 'value', 'sf4')}，公布后首日收益 {pc('ev.mu.r1', EVT, r1, 'value', 'sp2')}；"
               f"09-25 链隐含的事件 σ_E = {pc('ev.mu.se', EVT, se, 'value', 'f4')}，|J| ÷ σ_E = {pk('ev.mu.ratio', ck('absdiv', cs(EVT, j, 'value'), cs(EVT, se, 'value')), 'f2')}。"
               f"{pc('ev.mu.dv', EVT, dv, 'summary_zh', 'raw')}，每股 {pc('ev.mu.dva', EVT, dv, 'value', 'f2')} 美元。"
               f"{ASOF_S} 时 MU 的本项综合为{pc('cmp.verdict.MU', CMP, {'ticker': 'MU'}, 'verdict', 'raw')}，本期不卖新 call。")
    # CBRS 解禁
    seg = []
    for r in rows(CBL, {"occurred_by_asof": False}, ["row"]):
        wr = {"row": int(r["row"])}
        if has(CBL, wr, "date"):
            seg.append(f"{pc(f'cbl.d.{int(r['row'])}', CBL, wr, 'date', 'raw')} 至多约 {pc(f'cbl.s.{int(r['row'])}', CBL, wr, 'shares_m', 'f1')} 百万股（{pc(f'cbl.b.{int(r['row'])}', CBL, wr, 'basis', 'raw')}）")
        else:
            est = {'ticker': 'CBRS', 'type': 'lockup_release_upcoming', 'value': {'notna': False}}
            date_note = (f"推算日 {pc('cbl.est', EVT, est, 'date', 'raw')}" if rows(EVT, est, ['date'])
                         else "缺少未来已确认解禁日；不得继续使用已过的推算日")
            seg.append(f"剩余锁定股状态待核对（{pc(f'cbl.b.{int(r['row'])}', CBL, wr, 'basis', 'raw')}；{date_note}）")
    w930 = {"ticker": "CBRS", "date": "2026-09-30", "type": "lockup_release_occurred"}
    ins = {"ticker": "CBRS", "type": "insider_filings"}
    cum = {"ticker": "CBRS", "type": "price_move_cum"}
    out.append(f"- **CBRS 分批解禁。** 窗口内已发生：{pc('ev.cbrs.930d', EVT, w930, 'date', 'raw')}，{pc('ev.cbrs.930', EVT, w930, 'summary_zh', 'raw')}。"
               f"未到的：" + "；".join(seg) + "。"
               f"{pc('ev.cbrs.ins', EVT, ins, 'summary_zh', 'raw')}。09-25 以来 {pc('ev.cbrs.cum', EVT, cum, 'value', 'sp2')}："
               f"{pc('ev.cbrs.cums', EVT, cum, 'summary_zh', 'raw')}。")
    # 大幅涨跌
    mv = rows(EVT, {"type": ["price_move_1d", "price_move_cum"], "value": {"notna": True}}, ["ticker", "date", "type"])
    out.append("- **大幅涨跌与原因**（刷新阶段的列出规则与原文存档见 `research/cc14/sell/data/REFRESH.md` §4.4；CBRS 见上条）：")
    for r in mv:
        if r["ticker"] == "CBRS":
            continue
        w = {"ticker": r["ticker"], "date": r["date"], "type": r["type"], "value": {"notna": True}}
        kid = f"ev.mv.{r['ticker']}.{r['date']}"
        out.append(f"  - {pc(kid + '.t', EVT, w, 'ticker', 'raw')} {pc(kid + '.d', EVT, w, 'date', 'raw')} {pc(kid + '.v', EVT, w, 'value', 'sp2')}："
                   f"{pc(kid + '.s', EVT, w, 'summary_zh', 'raw')}。")
    # 已排定活动
    se_rows = list({(r['ticker'], r['event_date'], r['type']): r
                    for r in rows(SCE, {"status": "在期内"}, ["ticker", "event_date", "type"])}.values())
    if se_rows:
        segs = []
        for r in se_rows:
            w = {"ticker": r["ticker"], "event_date": r["event_date"], "type": r["type"]}
            kid = f"sce.{r['ticker']}.{r['event_date']}.{r['type']}"
            # 同一事件可有多份来源；筛选列各自已固定，只聚合这些同值字段。
            segs.append(f"{pc(kid + '.t', SCE, w, 'ticker', 'raw', 'minstr')} {pc(kid + '.d', SCE, w, 'event_date', 'raw', 'minstr')} {pc(kid + '.y', SCE, w, 'type', 'evt', 'minstr')}")
        out.append("- **已排定的公司活动（不含财报）。** " + "；".join(segs) + "。投资者日与解禁当天及之前不开新仓（§3 P16）。")
    return "\n".join(out)


def blk_events_week():
    """周度刷新的事件段：窗口内的财报日公告、CBRS 未到的分批解禁与内部人申报、大幅涨跌与原因、已排定的公司活动。"""
    out = []
    ann = rows(EVT, {"type": "earnings_date_announced"}, ["ticker", "date"])
    if ann:
        segs = []
        for r in ann:
            w = {"ticker": r["ticker"], "type": "earnings_date_announced"}
            kid = f"ev.ann.{r['ticker']}"
            segs.append(f"{pc(kid + '.t', EVT, w, 'ticker', 'raw')}（{pc(kid + '.d', EVT, w, 'date', 'raw')} 发布）{pc(kid + '.s', EVT, w, 'summary_zh', 'raw')}")
        out.append("- **窗口内公告的财报日。** " + "；".join(segs) + "。")
    seg = []
    for r in rows(CBL, {"occurred_by_asof": False}, ["row"]):
        wr = {"row": int(r["row"])}
        if has(CBL, wr, "date"):
            seg.append(f"{pc(f'cbl.d.{int(r['row'])}', CBL, wr, 'date', 'raw')} 至多约 {pc(f'cbl.s.{int(r['row'])}', CBL, wr, 'shares_m', 'f1')} 百万股（{pc(f'cbl.b.{int(r['row'])}', CBL, wr, 'basis', 'raw')}）")
        else:
            est = {'ticker': 'CBRS', 'type': 'lockup_release_upcoming', 'value': {'notna': False}}
            date_note = (f"推算日 {pc('cbl.est', EVT, est, 'date', 'raw')}" if rows(EVT, est, ['date'])
                         else "缺少未来已确认解禁日；不得继续使用已过的推算日")
            seg.append(f"剩余锁定股状态待核对（{pc(f'cbl.b.{int(r['row'])}', CBL, wr, 'basis', 'raw')}；{date_note}）")
    ins = {"ticker": "CBRS", "type": "insider_filings"}
    out.append("- **CBRS 分批解禁。** " + ("未到的：" + "；".join(seg) if seg else "原日程在本期之前已届满；条款届满不代表相关股东已实际卖出")
               + f"。{pc('ev.cbrs.ins', EVT, ins, 'summary_zh', 'raw')}。")
    mv = rows(EVT, {"type": ["price_move_1d", "price_move_cum"], "value": {"notna": True}}, ["ticker", "date", "type"])
    if mv:
        out.append("- **大幅涨跌与原因**（刷新阶段的列出规则与原文存档见 `research/cc14/sell/data/REFRESH.md` §4.4）：")
    for r in mv:
        w = {"ticker": r["ticker"], "date": r["date"], "type": r["type"], "value": {"notna": True}}
        kid = f"ev.mv.{r['ticker']}.{r['date']}"
        out.append(f"  - {pc(kid + '.t', EVT, w, 'ticker', 'raw')} {pc(kid + '.d', EVT, w, 'date', 'raw')} {pc(kid + '.v', EVT, w, 'value', 'sp2')}："
                   f"{pc(kid + '.s', EVT, w, 'summary_zh', 'raw')}。")
    se_rows = list({(r['ticker'], r['event_date'], r['type']): r
                    for r in rows(SCE, {"status": "在期内"}, ["ticker", "event_date", "type"])}.values())
    if se_rows:
        segs = []
        for r in se_rows:
            w = {"ticker": r["ticker"], "event_date": r["event_date"], "type": r["type"]}
            kid = f"sce.{r['ticker']}.{r['event_date']}.{r['type']}"
            # 同一事件可有多份来源；筛选列各自已固定，只聚合这些同值字段。
            segs.append(f"{pc(kid + '.t', SCE, w, 'ticker', 'raw', 'minstr')} {pc(kid + '.d', SCE, w, 'event_date', 'raw', 'minstr')} {pc(kid + '.y', SCE, w, 'type', 'evt', 'minstr')}")
        out.append("- **已排定的公司活动（不含财报）。** " + "；".join(segs) + "。投资者日与解禁当天及之前不开新仓（§3 P16）。")
    return "\n".join(out)


# ============================================================== §2
def beta_clause():
    """V3 的 β 估计与截断（规格只写 β，不写估计方法与截断；截断改变 12 只名字的 WACC）。"""
    lo, hi = (json_value(VAM, ["parameters", "beta_clip", j]) for j in (0, 1))
    s = (f"β 与 cc14 同法：本股 {pj('vam.bw', VAM, ['parameters', 'beta_weeks'], 'i')} 周周度对数收益对 SPY 回归的斜率，"
         f"样本不足 {pj('vam.bmin', VAM, ['parameters', 'beta_min_weeks'], 'i')} 周的改用 {pj('vam.bpeer', VAM, ['parameters', 'beta_peers'], 'join')} 的中位数")
    wp = {"beta_weeks": {"lt": json_value(VAM, ["parameters", "beta_min_weeks"])}}
    if rows(RDC, wp, ["ticker"]):
        s += f"（{pc('rdc.bpeer.l', RDC, wp, 'ticker', 'raw', 'list')}）"
    s += (f"，再截到 [{pj('vam.blo', VAM, ['parameters', 'beta_clip', 0], 'f1')}, {pj('vam.bhi', VAM, ['parameters', 'beta_clip', 1], 'f1')}]"
          f"；ERP {pj('vam.erp', VAM, ['parameters', 'v3_erp'], 'p0')}。")
    for key, op, b, lab in (("hi", "gt", hi, "高于上限"), ("lo", "lt", lo, "低于下限")):
        w = {"beta_raw": {op: b}}
        if rows(RDC, w, ["ticker"]):
            same = float(val(RDC, w, "wacc", "max")) - float(val(RDC, w, "wacc", "min")) < 1e-12
            wtxt = (f"都是 {pc(f'rdc.bc{key}.w', RDC, w, 'wacc', 'p2', 'max')}" if same else
                    f"{pc(f'rdc.bc{key}.wl', RDC, w, 'wacc', 'p2', 'min')} 到 {pc(f'rdc.bc{key}.wh', RDC, w, 'wacc', 'p2', 'max')}")
            s += (f"β 原始值{lab}而被截断的 {pc(f'rdc.bc{key}.n', RDC, w, 'ticker', 'i', 'count')} 只（{pc(f'rdc.bc{key}.l', RDC, w, 'ticker', 'raw', 'list')}），"
                  f"其 WACC {wtxt}（表 2.2 WACC 列括号内为 β 原始值 → 截断后的值）。")
        else:
            s += f"β 原始值{lab}的：无。"
    return s


def blk_method():
    out = [
        "- " + pt("sp.v1", SPEC, "**V1 本股历史**：EV/Sales（TTM）与 P/E（TTM，盈利为正时）相对本股过去 5 年（时点一致，按 SEC 申报日）的分位。分位 ≥ 80% 且高于 5 年中位数 50% 以上 → 贵。"),
        "- " + pt("sp.v2", SPEC, "**V2 同业相对**：在 29 只（18 只 + cc14 同业池中其余 11 只）中，对 ln(EV/NTM 营收) 回归 NTM 营收增速与营业利润率（或毛利率）。残差 ≥ +0.30（约贵 35%）→ 贵；≤ −0.30 → 便宜。")
        + f"本期利润率取调整 R² 较高的 {pj('vam.v2', VAM, ['v2_primary'], 'raw')}。",
        "- **V3 反向 DCF**：" + pt("sp.v3a", SPEC, "10 年期，终值增长 3%，WACC = r + β·5%（下限 9%）") + "；"
        + f"r = {pj('vam.r', VAM, ['rate', 'r'], 'p2')}（{pj('vam.rd', VAM, ['rate', 'date'], 'date')}，{pj('vam.rs', VAM, ['rate', 'source'], 'raw')}）。"
        + beta_clause()
        + pt("sp.v3b", SPEC, "g* ≥ 25%，或 g* ≥ 1.5 × 一致预期增速 → 贵。")
        + f"稳态 FCF 利润率取本股峰值与同业 {pj('vam.pp', VAM, ['parameters', 'v3_peer_pct'], 'f0')} 分位的较小者；本股峰值不为正时改用同业分位（偏离规格字面，见 `research/cc14/sell/valuation/VALUATION.md` §1；按字面记“无”的结论见 §2.3 边界）。",
        "- " + pt("sp.v4", SPEC, "**V4 一致预期目标价**：现价 > 平均目标价 → 贵（弱）；现价 < 0.85 × 目标价 → 便宜。"),
        "- " + pt("sp.v5", SPEC, "**V5 拉伸（不是估值，作辅助）**：现价 ≥ 200 日均线 × 1.4 且 252 日涨幅 ≥ 100%。"),
        "- **综合**：" + pt("sp.c1", SPEC, "V1–V4 中 ≥ 3 项为\"贵\"，或 2 项为\"贵\"且 V5 成立 → **偏贵**") + "；"
        + pt("sp.c2", SPEC, "≥ 2 项为\"便宜\"且没有\"贵\" → 偏便宜") + "；其余合理；可判定的项不足两项记“数据不足”。"
        + "合理价区间取 V2 同业回归隐含价与 V3 一致预期 DCF 价两点之间，高估幅度 = 现价 ÷ 区间中点 − 1。",
    ]
    return "\n".join(out) + "\n" + method_limits()


def wacc_cell(t):
    w = {"ticker": t}
    if abs(float(val(RDC, w, "beta_raw")) - float(val(RDC, w, "beta_used"))) > 1e-12:
        return Cat("{}（β {} → {}）", E(LNS, w, "v3_wacc", "p1"), E(RDC, w, "beta_raw", "f2"), E(RDC, w, "beta_used", "f2"))
    return Cat("{}（β {}）", E(LNS, w, "v3_wacc", "p1"), E(RDC, w, "beta_used", "f2"))


def t_lens():
    tb = Table("表 2.2", "各视角的关键数字（分位为本股五年周度样本中的百分位；增速为年复合）",
               ["代码", "V1 EV/Sales", "V1 P/E", "V2 残差", "V3 g*", "一致预期增速", "本股历史增速", "WACC（β）", "现价相对目标价",
                "V5 现价 ÷ 均线", "V5 区间涨幅"])
    for t in EIGHTEEN:
        w = {"ticker": t}
        if has(LNS, w, "v1_evs_pct"):
            evs = Cat("{} 倍，{} 分位，相对中位数 {}", E(LNS, w, "v1_evs_cur", "f1"), E(LNS, w, "v1_evs_pct", "f1"), E(LNS, w, "v1_evs_vs_median", "sp0"))
        else:
            evs = Cat("无（样本 {} 周，不足 {} 周）", E(LNS, w, "v1_evs_n", "i"), E(LNS, w, "v1_min_points", "i"))
        if has(LNS, w, "v1_pe_pct"):
            pe = Cat("{} 倍，{} 分位", E(LNS, w, "v1_pe_cur", "f1"), E(LNS, w, "v1_pe_pct", "f1"))
        elif has(LNS, w, "v1_pe_note"):
            pe = Cat("无（{}）", E(LNS, w, "v1_pe_note", "raw"))
        else:
            pe = Cat("无（样本 {} 周）", E(LNS, w, "v1_pe_n", "i"))
        v5a = E(LNS, w, "v5_px_over_sma", "f2") if has(LNS, w, "v5_px_over_sma") else None
        v5b = E(LNS, w, "v5_ret252", "sp0") if has(LNS, w, "v5_ret252") else None
        tb.add([E(LNS, w, "ticker", "raw"), evs, pe, E(LNS, w, "v2_resid", "sf3"), E(LNS, w, "v3_g_star", "p1"), E(LNS, w, "v3_g_cons", "p1"),
                E(LNS, w, "v3_g_hist", "p1"), wacc_cell(t), E(LNS, w, "v4_vs_pt", "sp1"), v5a, v5b])
    return tb


def SMA():
    return pj("vam.sma", VAM, ["parameters", "v5_sma"], "i")


def RETN():
    return pj("vam.retn", VAM, ["parameters", "v5_ret_sessions"], "i")


VARIANT_TEXT = {"verdict_no_v4": "V4 的“贵（弱）”不计入", "verdict_v3_nonpos_na": "V3 按规格字面（本股 FCF 利润率峰值不为正时记“无”）",
                "verdict_v1_either": "V1 改为 EV/Sales 与 P/E 任一项满足即“贵”", "verdict_v2_alt": "V2 改用营业利润率",
                "verdict_v3_wacc_m2": "V3 的 WACC 降 2 个百分点", "verdict_quote_basis": "TSM 改用 ADS 报价口径"}


def blk_names():
    out = []
    for t in EIGHTEEN:
        w = {"ticker": t}
        k = f"nm.{t}"
        s = (f"- **{t}**　综合 **{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}**（贵 {pc(k + '.ne', CMP, w, 'n_exp', 'i')}、"
             f"便宜 {pc(k + '.nc', CMP, w, 'n_cheap', 'i')}、可判定 {pc(k + '.na', CMP, w, 'n_avail', 'i')}）。")
        # V1
        v1 = val(LNS, w, "v1_verdict")
        if v1 == "无":
            s += f"V1 无（样本 {pc(k + '.v1n', LNS, w, 'v1_evs_n', 'i')} 周）；"
        else:
            s += (f"V1 {pc(k + '.v1', LNS, w, 'v1_verdict', 'raw')}（EV/Sales {pc(k + '.evs', LNS, w, 'v1_evs_cur', 'f1')} 倍，"
                  f"{pc(k + '.evsp', LNS, w, 'v1_evs_pct', 'f1')} 分位，相对中位数 {pc(k + '.evsm', LNS, w, 'v1_evs_vs_median', 'sp0')}")
            if has(LNS, w, "v1_pe_pct"):
                s += f"；P/E {pc(k + '.pe', LNS, w, 'v1_pe_cur', 'f1')} 倍，{pc(k + '.pep', LNS, w, 'v1_pe_pct', 'f1')} 分位"
            elif has(LNS, w, "v1_pe_note"):
                s += f"；P/E 不参与：{pc(k + '.pen', LNS, w, 'v1_pe_note', 'raw')}"
            s += "）；"
        s += f"V2 {pc(k + '.v2', LNS, w, 'v2_verdict', 'raw')}（残差 {pc(k + '.v2r', LNS, w, 'v2_resid', 'sf3')}，同业隐含价 {pc(k + '.v2p', LNS, w, 'v2_implied_price', 'f2')}）；"
        s += (f"V3 {pc(k + '.v3', LNS, w, 'v3_verdict', 'raw')}（g* {pc(k + '.gs', LNS, w, 'v3_g_star', 'p1')}，一致预期 {pc(k + '.gc', LNS, w, 'v3_g_cons', 'p1')}，"
              f"本股历史 {pc(k + '.gh', LNS, w, 'v3_g_hist', 'p1')}；稳态 FCF 利润率 {pc(k + '.fm', RDC, w, 'fcf_margin_ss', 'p1')}，取{pc(k + '.fms', RDC, w, 'fcf_margin_source', 'raw')}）；")
        s += f"V4 {pc(k + '.v4', LNS, w, 'v4_verdict', 'raw')}（现价相对 {pc(k + '.v4n', LNS, w, 'v4_n_analysts', 'i')} 位分析师的平均目标价 {pc(k + '.v4p', LNS, w, 'v4_pt_mean', 'f2')} 为 {pc(k + '.v4r', LNS, w, 'v4_vs_pt', 'sp1')}）；"
        if has(LNS, w, "v5_px_over_sma"):
            s += (f"V5 {pc(k + '.v5', LNS, w, 'v5_flag', 'raw')}（现价 ÷ {SMA()} 日均线 {pc(k + '.v5a', LNS, w, 'v5_px_over_sma', 'f3')}，"
                  f"{RETN()} 日涨幅 {pc(k + '.v5b', LNS, w, 'v5_ret252', 'sp0')}）。")
        else:
            s += f"V5 {pc(k + '.v5', LNS, w, 'v5_flag', 'raw')}（上市不足 {SMA()} 个交易日，样本 {pc(k + '.v5n', LNS, w, 'v5_n_sessions', 'i')} 个）。"
        if abs(float(val(CMP, w, "quote_over_val")) - 1) < 1e-9:
            s += (f"合理价区间 {pc(k + '.lo', CMP, w, 'fair_low', 'f2')}–{pc(k + '.hi', CMP, w, 'fair_high', 'f2')}"
                  f"（V2 同业隐含 {pc(k + '.pv2', CMP, w, 'price_v2', 'f2')}，V3 一致预期 DCF {pc(k + '.pv3', CMP, w, 'price_v3_cons', 'f2')}），"
                  f"现价 {pc(k + '.px', CMP, w, 'price', 'f2')}，相对中点 {pc(k + '.om', CMP, w, 'over_mid', 'sp0')}。")
        else:
            s += (f"估值口径（{pc(k + '.fb', CMP, w, 'fair_basis_val', 'raw')}）现价 {pc(k + '.pval', CMP, w, 'price_val', 'f2')}，"
                  f"合理价区间 {pc(k + '.lov', CMP, w, 'fair_low_val', 'f2')}–{pc(k + '.hiv', CMP, w, 'fair_high_val', 'f2')}"
                  f"（V2 同业隐含 {pc(k + '.pv2', CMP, w, 'price_v2', 'f2')}，V3 一致预期 DCF {pc(k + '.pv3', CMP, w, 'price_v3_cons', 'f2')}）；"
                  f"按 {ASOF_S} 的报价与估值口径之比 {pc(k + '.qv', CMP, w, 'quote_over_val', 'f3')} 换成报价口径为 {pc(k + '.lo', CMP, w, 'fair_low', 'f2')}–"
                  f"{pc(k + '.hi', CMP, w, 'fair_high', 'f2')}（假设该比值不变），报价口径现价 {pc(k + '.px', CMP, w, 'price', 'f2')}，"
                  f"相对中点 {pc(k + '.om', CMP, w, 'over_mid', 'sp0')}。")
        if _truth(val(CMP, w, "borderline")):
            s += "边界："
            parts = []
            if has(CMP, w, "near_threshold"):
                parts.append(f"临界条件 {pc(k + '.nt', CMP, w, 'near_threshold', 'raw')}")
            if has(CMP, w, "variant_changes_verdict"):
                for vc in str(val(CMP, w, "variant_changes_verdict")).split('、'):
                    label=VARIANT_TEXT[vc]
                    if vc=='verdict_v3_wacc_m2':
                        label=pt('variant.label.'+vc,'research/cc14/sell/valuation/VALUATION.md',label)
                    parts.append(f"改法“{label}”下综合为{pc(k + '.var.' + vc, CMP, w, vc, 'raw')}")
            s += "；".join(parts) + "。"
        if t in rc_tickers():
            s += (f"估值复核：{pc(f'rck.{t}.v', RCK, w, 'verdict', 'raw')}（现价 ÷ 复核合理价中点 − 1 = {pc(f'sum.rc.{t}.o', RCK, w, 'over_pct', 'sp1')}，§2.7）"
                  + (f"，本期按{RC_SRC}卖" if t in rc_names() else (f"，按{RC_SRC}列入卖出名单、推迟开仓" if t in rc_sold() else "")) + "。")
        out.append(s)
    return "\n".join(out)


def t_other():
    tb = Table("表 2.4", "与另一会话估值报告对照（research/valuation/，只读；该会话价格日为 09-25）",
               ["代码", "另一会话结论", "另一会话合理价（区间）", "另一会话现价相对中值", "另一会话 WACC", "本项综合", "本项合理价区间",
                "本项现价相对中点", "本项 WACC"])
    for t in EIGHTEEN:
        w = {"ticker": t}
        if val(CMP, w, "other_session_label") == "无":
            continue
        tb.add([E(CMP, w, "ticker", "raw"), E(CMP, w, "other_session_label", "raw"),
                Cat("{}（{}–{}）", E(CMP, w, "other_session_mid", "f2"), E(CMP, w, "other_session_low", "f2"), E(CMP, w, "other_session_high", "f2")),
                E(CMP, w, "other_session_over_mid", "sp0"), E(CMP, w, "other_session_wacc", "p2"), E(CMP, w, "verdict", "raw"),
                Cat("{}–{}", E(CMP, w, "fair_low", "f2"), E(CMP, w, "fair_high", "f2")), E(CMP, w, "over_mid", "sp0"), E(RDC, w, "wacc", "p2")])
    return tb


def blk_other():
    out = []
    for t in EIGHTEEN:
        w = {"ticker": t}
        if val(CMP, w, "other_session_label") == "无":
            continue
        k = f"os.{t}"
        base = {"ticker": t, "counterfactual": "基准"}
        s = (f"- {t}：另一会话来源 {pc(k + '.src', CMP, w, 'other_session_source', 'raw')}。本项 V3 一致预期 DCF 价 {pc(k + '.base', V3O, base, 'price_at_cons', 'f2')}，"
             f"另一会话 DCF 概率加权 {pc(k + '.oth', V3O, base, 'other_dcf_pw', 'f2')}。每次只把本项的一个假设换掉：")
        segs = []
        for r in rows(V3O, {"ticker": t, "counterfactual": {"ne": "基准"}}, ["counterfactual"]):
            wc = {"ticker": t, "counterfactual": r["counterfactual"]}
            kc = f"{k}.{r['counterfactual']}"
            if has(V3O, wc, "price_at_cons"):
                segs.append(f"{pc(kc + '.c', V3O, wc, 'counterfactual', 'raw')}（{pc(kc + '.s', V3O, wc, 'setting', 'raw')}）→ "
                            f"{pc(kc + '.p', V3O, wc, 'price_at_cons', 'f2')}（{pc(kc + '.d', V3O, wc, 'delta_pct', 'sp0')}，离另一会话的值{pc(kc + '.to', V3O, wc, 'toward_other', 'raw')}）")
            else:
                segs.append(f"{pc(kc + '.c', V3O, wc, 'counterfactual', 'raw')}：{pc(kc + '.n', V3O, wc, 'note', 'raw')}")
        s += "；".join(segs) + "。" + _other_attrib(t, k, base)
        out.append(s)
    return "\n".join(out)


def _other_attrib(t, k, base):
    """按 v3_vs_other_session.csv 的数据选写法。归因只看“换成另一会话的假设”的各项（改法名含“另一会话”；半衰期与本股 TTM 利润率
    是敏感性，不是另一会话的假设）：哪一项单独替换就越过另一会话的 DCF 值；都不越过时，哪一项缩小差距最多。
    再引 VALUATION.md 对折现率的读法与两者其余的方法差别。比较只决定措辞，写进文档的数都登记。"""
    b = float(val(V3O, base, "price_at_cons"))
    o = float(val(V3O, base, "other_dcf_pw"))
    pb, po = cs(V3O, base, "price_at_cons"), cs(V3O, base, "other_dcf_pw")
    g0 = pk(k + ".g0", ck("sub", pb, po) if b >= o else ck("sub", po, pb), "f2")
    sw = [r for r in rows(V3O, {"ticker": t, "counterfactual": {"contains": "另一会话"}}, ["counterfactual", "price_at_cons"])
          if not pd.isna(r["price_at_cons"])]
    cross = [r for r in sw if (float(r["price_at_cons"]) - o) * (b - o) < 0]
    out = []
    if cross:
        mid = float(val(CMP, {"ticker": t}, "other_session_mid"))
        pm = cs(CMP, {"ticker": t}, "other_session_mid")
        for r in cross:
            wc = {"ticker": t, "counterfactual": r["counterfactual"]}
            kc = f"{k}.{r['counterfactual']}"
            p = float(r["price_at_cons"])
            pp = cs(V3O, wc, "price_at_cons")
            mv = pk(kc + ".mv", ck("sub", pp, pb) if p >= b else ck("sub", pb, pp), "f2")
            gm = pk(kc + ".gm", ck("sub", pp, pm) if p >= mid else ck("sub", pm, pp), "f2")
            out.append(f"换成另一会话假设的各项中，单独换掉“{pc(kc + '.c', V3O, wc, 'counterfactual', 'raw')}”这一项，本项一致预期 DCF 价就由 "
                       f"{pc(k + '.base', V3O, base, 'price_at_cons', 'f2')} 移动 {mv} 到 {pc(kc + '.p', V3O, wc, 'price_at_cons', 'f2')}，"
                       f"越过另一会话的 {pc(k + '.oth', V3O, base, 'other_dcf_pw', 'f2')}（两者原相差 {g0}，这一项的移动大于原差距）；"
                       f"该价与另一会话综合中值 {pc(k + '.mid', CMP, {'ticker': t}, 'other_session_mid', 'f2')} 相差 {gm}。")
    elif sw:
        out.append(f"换成另一会话假设的各项，单独换掉任何一项，本项一致预期 DCF 价都没有越过另一会话的 {pc(k + '.oth', V3O, base, 'other_dcf_pw', 'f2')}（两者原相差 {g0}）")
        r = min(sw, key=lambda r: abs(float(r["price_at_cons"]) - o))
        wc = {"ticker": t, "counterfactual": r["counterfactual"]}
        kc = f"{k}.{r['counterfactual']}"
        p = float(r["price_at_cons"])
        pp = cs(V3O, wc, "price_at_cons")
        gb = pk(kc + ".gb", ck("sub", pp, po) if p >= o else ck("sub", po, pp), "f2")
        if abs(p - o) < abs(b - o):
            out.append(f"；缩小差距最多的是“{pc(kc + '.c', V3O, wc, 'counterfactual', 'raw')}”（相差由 {g0} 降到 {gb}）。")
        else:
            out.append("，也没有一项缩小差距。")
    bfmt = f"{b:,.2f}"
    rate = next((ln for ln in load_txt(VAMD) if ln.startswith("- 折现率：") and bfmt in ln), None)
    if rate is not None:
        out.append(f"`{VAMD}` 对折现率的读法：" + pt(k + ".rate", VAMD, rate.rsplit("：", 1)[1].rstrip("。"), ["折现率", bfmt]) + "。")
    st = next((ln for ln in load_txt(VAMD) if ln.startswith("- DCF 的结构不同：") and bfmt in ln), None)
    sy = next((ln for ln in load_txt(VAMD) if ln.startswith("- 合成方法：")), None)
    if st is not None and sy is not None:
        out.append("两者其余的方法差别：DCF 的结构（" + pt(k + ".struct", VAMD, st.split("：", 1)[1].split("。", 1)[0], ["DCF 的结构不同", bfmt])
                   + "）与合成方法（" + pt(k + ".synth", VAMD, sy.split("：", 1)[1].rstrip("。"), ["合成方法"]) + "）。")
    return "".join(out)


# ============================================================== §3
# ============================================================== §4
def blk_cards():
    out = []
    for i, t in enumerate(card_names(), 1):
        out.append(card(i, t) if t in sell_names() else defer_card(i, t))
        out.append("")
    return "\n".join(out).rstrip("\n")


def blk_nosell():
    out = []
    n = len(card_names()) + 1
    out.append(f"### 4.{n} 本期不卖新 call 的名字")
    out.append("")
    for t in EIGHTEEN:
        if t in card_names():
            continue
        w = adopted({"ticker": t})
        k = f"ns.{t}"
        out.append(f"- **{t}**：{pc(k + '.st', REC, w, 'status', 'raw')}。{pc(k + '.r', REC, w, 'reason', 'raw')}；用户 09-28：{pc(k + '.u', CMP, {'ticker': t}, 'user_0928', 'raw')}；"
                   f"另一会话：{pc(k + '.o', CMP, {'ticker': t}, 'other_session_label', 'raw')}。")
    return "\n".join(out)


def blk_user_rec():
    n = len(card_names()) + 2
    ut = list(dict.fromkeys(r["ticker"] for r in rows(REC, {"scenario": USERS}, ["ticker"])))
    out = [f"### 4.{n} 对照：按用户 09-28 结论（未采用）", ""]
    if not ut:
        out.append("用户 09-28 判为高估的名字都在本项偏贵名单内，没有对照合约。")
        return "\n".join(out)
    out.append("用户 09-28 判为高估、而本项综合不是偏贵的名字，按同一规则得到的合约如下；只作对照，不在 §0.2 的下单顺序里。"
               "规则 P01 把 K + p 锚在合理价区间上沿；用户口径没有给出合理价数值，锚取其上界（见下表“锚”列与 `research/cc14/sell/plan/PLAN.md` §6）。")
    out.append("")
    out.append(table("t_user_rec", t_user_rec))
    out.append("")
    if "CBRS" in ut:
        out.append(f"- CBRS 另受解禁约束：{pc('mgt.cbrs.er', MGT, {'ticker': 'CBRS'}, 'event_rule', 'raw')}。")
    return "\n".join(out)


def t_user_rec():
    n = len(card_names()) + 2
    tb = Table(f"表 4.{n}", "按用户 09-28 结论的对照合约（价格为美元/股）",
               ["合约", "档", "锚（来源）", "张数 下限 / 上限", "挂单起点 → 最低（底价）", "P(被行权) 风险中性 / 现实", "底价位置"])
    for t in list(dict.fromkeys(r["ticker"] for r in rows(REC, {"scenario": USERS}, ["ticker"]))):
        for c in legs(t, USERS):
            w = W(t, c, USERS)
            tb.add([E(REC, w, "contract", "raw"), E(REC, w, "tier", "raw"), Cat("{}（{}）", E(REC, w, "anchor", "f2"), E(REC, w, "anchor_src", "raw")),
                    Cat("{} / {}", E(REC, w, "contracts_20", "i"), E(REC, w, "contracts_30", "i")),
                    Cat("{} → {}（{}）", E(REC, w, "limit_start", "f2"), E(REC, w, "limit_lowest", "f2"), E(REC, w, "floor", "f2")),
                    Cat("{} / {}", E(REC, w, "p_assign_rn", "p1"), E(REC, w, "p_assign_real", "p1")), E(REC, w, "fill_status", "raw")])
    return tb


# ============================================================== §5
REPRICE_FLAGS = "`--pt T=<平均目标价>`、`--ntm T=<NTM 营收增速>`、`--gcons T=<一致预期增速>`"
NONPRICE = (f"平均目标价有变时（不论是否过 §5.2 的门槛；门槛按 {ASOF_S} 收盘价算，下单日的现价不同，翻转点随之移动），"
            "下单前用 `src/cc14/sell/plan.py --reprice … --asof 当日` 加 `--pt T=<平均目标价>`（目标价中位数用 `--ptmed`）按实时现价重算你的口径下的"
            "合理中点与当天的停止价，不必重跑；一致预期与均线只进入规格综合（参考），不决定停卖")
NONPRICE_SHORT = "目标价有变时（不论是否过门槛），用 `--reprice` 加 `--pt`（`--ptmed`）按当日输入重算合理中点与当天停止价，不必重跑（§5 第 0 条 (b)）"


def sell_rerun_rows():
    """卖出名字的表 5.2 中“须重跑”为是的非申报行（只决定写法）。"""
    return [r for t in sell_names() for r in rows(TRG, {"ticker": t, "kind": {"ne": "申报"}, "rerun_required": True}, ["ticker", "kind"])]


def exdiv_cell(t):
    w = {"ticker": t}
    if not has(CHG, w, C_EXD1):
        return "无"
    return Cat("{} {}（{}）", E(CHG, w, C_EXD1, "date"), E(CHG, w, "next_exdiv_amount", "f3"), E(CHG, w, "next_exdiv_status", "est"))


# ============================================================== §6
# ============================================================== §7
def blk_files():
    out = [
        "- 规格：`research/cc14/sell/SPEC.md`（v0.4；上一期版本在周更存档；v0.1、v0.2 存档 `research/cc14/sell/SPEC_v0.1.md`、`research/cc14/sell/SPEC_v0.2.md`）。",
        (f"- 上一期（{PS}）的主要结果：`research/cc14/sell/archive/{SD.PREV_ASOF.date()}/`（本期各阶段原地改写，逐周对比读这里；其余见 git 历史）。" if WEEKLY else ""),
        f"- 数据刷新：`src/cc14/sell/refresh.py`、`src/cc14/sell/data.py` → `data/cc14/refresh/{ASOF_D}/`、`research/cc14/sell/data/`（报告 `research/cc14/sell/data/REFRESH.md`；运行 {pj('dam.t', DAM, ['run_at_utc'], 'raw')}）。",
        f"- 基本面：`src/cc14/sell/fundamentals.py` → `research/cc14/sell/fund/`（报告 `research/cc14/sell/fund/FUND.md`；运行 {pj('fum.t', FUM, ['started_at_utc'], 'raw')}）。",
        f"- 期权曲面与候选：`src/cc14/sell/options.py` → `research/cc14/sell/options/`（报告 `research/cc14/sell/options/OPTIONS.md`；运行 {pj('opm.t', OPM, ['run_at_utc'], 'raw')}）。",
        f"- 估值：`src/cc14/sell/valuation.py` → `research/cc14/sell/valuation/`（报告 `research/cc14/sell/valuation/VALUATION.md`；运行 {pj('vam.t', VAM, ['started_at_utc'], 'raw')}）。",
        f"- 选约与挂单：`src/cc14/sell/plan.py` → `research/cc14/sell/plan/`（报告 `research/cc14/sell/plan/PLAN.md`，表 `research/cc14/sell/plan/recommendations.csv`、`research/cc14/sell/plan/schedule.csv`、`research/cc14/sell/plan/price_table.csv`、`research/cc14/sell/plan/management.csv`、`research/cc14/sell/plan/principles.csv`、`research/cc14/sell/plan/rerun_triggers.csv`、`research/cc14/sell/plan/v5_rolling_stop.csv`、`research/cc14/sell/plan/reprice_examples.csv`、`research/cc14/sell/plan/stress.csv`、`research/cc14/sell/plan/gates.csv`；运行 {pj('plm.t', PLM, ['run_at_utc'], 'raw')}）。"
        f"实时重算：`src/cc14/sell/plan.py --reprice T=现价 --asof 当日`（目标价有变时加 `--pt T=平均目标价`、`--ptmed T=目标价中位数`；"
        "`--sma`、`--ntm`、`--gcons` 只改规格综合的参考结果），按下单日与当日输入重算你的口径下的合理中点与停止价，现价高于停止价时给出各腿的起点、档距、降价序列、底价与 IV 下降容忍度；不抓数据、不写文件。",
        "- 估值复核：`src/cc14/sell/recheck/synthesis.py`（另有 `src/cc14/sell/recheck/data.py`、`src/cc14/sell/recheck/multiples.py`、`src/cc14/sell/recheck/intrinsic.py`、"
        "`src/cc14/sell/recheck/method.py`）→ `research/cc14/sell/recheck/`（报告 `research/cc14/sell/recheck/RECHECK.md`，表 `research/cc14/sell/recheck/recheck.csv`，"
        "稳健性网格 `research/cc14/sell/recheck/recheck_grid.csv`，V4 读法下的规则改动 `research/cc14/sell/recheck/recheck_v4_flips.csv`）。"
        "plan 读入复核表，写出 `research/cc14/sell/plan/recheck_names.csv`（复核名字的结论、到期与事件）、`research/cc14/sell/plan/recheck_rules.csv`（规则改动的影响）、"
        f"`research/cc14/sell/plan/recheck_conditional.csv`（推迟开仓名字的参考腿与复核仍判合理的名字认定偏贵时的条件方案，按 {ASOF_S} 推算）、"
        "`research/cc14/sell/plan/tier_review.csv`（各卖出名字三档的候选数与缺档原因）。",
        "- 用户口径下十八只的判定（§2.8）：`src/cc14/sell/user_band.py` → `research/cc14/sell/user_band/user_band.csv`（读复核与方法复核的家族合理价、估值的现价）。",
    ] + _derived_notes() + [
        "- 本文：模板 `src/cc14/sell/doc/template.md`，生成 `src/cc14/sell/doc/build_doc.py`，登记 `research/cc14/sell/doc_numbers.md`，核对 `src/cc14/sell/verify_sell_doc.py` → `research/cc14/V_status_verify_sell_doc.json`，测试 `src/cc14/sell/doc/tests/test_build_doc.py`。",
        "- 复算顺序（项目根目录，`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore`；周度刷新先在 `src/cc14/sell/data.py` 的 WEEKS 末尾加上本期收盘日、"
        "用 `src/cc14/data/fetch_chains.py --asof 本期` 抓链）：refresh（fetch-prices、fetch-events、build）、fundamentals、valuation（--fetch-rate）、options、"
        "估值复核（data、multiples、intrinsic 各 fetch 与 build，method --fetch，synthesis）、user_band、plan、`src/cc14/sell/cards.py`，"
        "然后 `src/cc14/sell/doc/build_doc.py` 与 `src/cc14/sell/verify_sell_doc.py`。各阶段的命令、参数与输入输出 sha256 记在各自的 `run_manifest.json`；核对脚本同时检查本文用到的阶段输出与运行清单记录的 sha256 一致。",
    ]
    return "\n".join(out)


def tie_where():
    return {"verdict": "合理", "n_exp": {"ge": 1}, "n_cheap": {"ge": 1}}


def is_tie(t):
    return val(CMP, {"ticker": t}, "verdict") == "合理" and float(val(CMP, {"ticker": t}, "n_exp")) >= 1 and float(val(CMP, {"ticker": t}, "n_cheap")) >= 1


def verdict_cell(t):
    """综合；票数相抵（贵与便宜各至少一票）而记“合理”的，注明未定。"""
    w = {"ticker": t}
    return Cat("{}（票数相抵，未定）", E(CMP, w, "verdict", "raw")) if is_tie(t) else E(CMP, w, "verdict", "raw")


def stop_seg(t, k, name=True):
    """估值停止价一段：价格（相对现价；改变的项）。"""
    lead = f"{t} " if name else ""
    if not has_stop(t):
        return f"{lead}一半现价以上没有使综合不再偏贵的价格"
    return (f"{lead}{pk(k + '.vsp', VS(t, 'stop_px'), 'f2')}（{pk(k + '.vspr', VS(t, 'stop_vs_S'), 'sp1')}；"
            f"{pk(k + '.vsc', VS(t, 'changes'), 'raw')}）")


def blk_sum():
    out = []
    cnt = {}
    for v, key in (("偏贵", "exp"), ("合理", "fair"), ("偏便宜", "cheap"), ("数据不足", "na")):
        cnt[key] = val(CMP, {"verdict": v}, "ticker", "count")
    parts = []
    ties = rows(CMP, tie_where(), ["ticker"])
    for v, key in (("偏贵", "exp"), ("合理", "fair"), ("偏便宜", "cheap"), ("数据不足", "na")):
        if cnt[key] == 0:
            continue
        p = f"{v} {pc('n.' + key, CMP, {'verdict': v}, 'ticker', 'i', 'count')} 只（{pc('l.' + key, CMP, {'verdict': v}, 'ticker', 'raw', 'list')}）"
        if key == "fair" and ties:
            p += (f"，其中贵与便宜各至少一票、票数相抵的 {pc('n.tie', CMP, tie_where(), 'ticker', 'i', 'count')} 只"
                  f"（{pc('l.tie', CMP, tie_where(), 'ticker', 'raw', 'list')}）记“合理（票数相抵，未定）”")
        parts.append(p)
    bparts = []
    for v, key in (("偏贵", "over"), ("合理", "fair"), ("偏便宜", "under")):
        if val(UBD, {"verdict": v}, "ticker", "count"):
            bparts.append(f"{v} {pc('ubn.' + key, UBD, {'verdict': v}, 'ticker', 'i', 'count')} 只（{pc('ubl.' + key, UBD, {'verdict': v}, 'ticker', 'raw', 'list')}）")
    out.append(f"- **估值（你的 ±{band_ph()} 口径，决定是否偏贵与停卖，用户 2026-10-04 决定；§2.8）。** 现价相对合理中点（同业相对、分析师目标价、DCF、"
               f"本股历史倍数四类估值的中位数；ENTG、FORM 为估值复核主口径；NBIS、CRWV 改用专项主值）的偏离：" + "；".join(bparts) + "。")
    if rows(QC, {"status": "missing_current_quote"}, ["ticker"]):
        out.append(f"- **报价缺口。** {pc('quote.missing', QC, {'status': 'missing_current_quote'}, 'ticker', 'raw', 'list')} 未取得本期有效期权报价；旧买卖价已清空，不给出合约、权利金或隐含波动率，待新报价后重新选约。估值仍按最新财报与收盘价更新。")
    out.append(f"- **规格五项综合（§2，参考，不决定卖与停卖）。** {pc('n.all', CMP, {}, 'ticker', 'i', 'count')} 只中，" + "；".join(parts)
               + "。综合是 V1–V4 的计票（V5 辅助），现价相对合理价中点的偏离不参与判定（§2.1）。")
    sells = sell_names()
    nos = rows(REC, adopted({"status": "本期不卖新 call", "verdict": "偏贵"}), ["ticker"])
    wa = adopted({"status": "推荐"})
    one_exp = val(REC, wa, "expiry", "nunique") == 1
    ws = adopted({"status": ["推荐", DEFER]})
    dn = defer_names()
    s = ((f"- **卖出名单（§4）。** 偏贵且有 13F 持股的 {pc('n.sold', REC, ws, 'ticker', 'i', 'nunique')} 只：{pc('l.sold', REC, ws, 'ticker', 'raw', 'list')}。"
          f"其中本期下单的 {pc('n.sell', REC, wa, 'ticker', 'i', 'nunique')} 只：" if dn else
          f"- **本期卖备兑 call 的名字（§4）。** {pc('n.sell', REC, wa, 'ticker', 'i', 'nunique')} 只：")
         + f"{pc('l.sell', REC, wa, 'ticker', 'raw', 'list')}，共 {pc('n.legs', REC, wa, 'contract', 'i', 'count')} 张合约，"
         + (f"到期都是 {pc('l.expiry', REC, wa, 'expiry', 'raw', 'list')}（DTE {pc('l.dte', REC, wa, 'dte', 'f0', 'max')}）" if one_exp
            else f"到期 {pc('l.expiry', REC, wa, 'expiry', 'raw', 'list')}")
         + (f"；{lst('', dn)} 推迟开仓（下一条与 §2.7），本期没有 {ASOF_S} 窗口的腿。" if dn else "。"))
    if nos:
        s += f"偏贵但 13F 无持股、没有可覆盖股票的：{pc('l.noshare', REC, adopted({'status': '本期不卖新 call', 'verdict': '偏贵'}), 'ticker', 'raw', 'list')}。"
    if rc_sold():
        s += f"其中 {lst('', rc_sold())} 是{RC_SRC}（§2.7），按复核的合理价卖。"
    bo = rows(REC, adopted({"status": ["推荐", DEFER], "verdict_src": "用户口径偏贵"}), ["ticker"])
    if bo:
        s += (f"{pc('l.bandonly', REC, adopted({'status': ['推荐', DEFER], 'verdict_src': '用户口径偏贵'}), 'ticker', 'raw', 'list')} "
              "的规格五项综合与估值复核都不是偏贵，按你的口径卖，K 的锚取本项估值合理价区间上沿（§2.8）。")
    s += f"其余名字本期不卖新 call（§4.{len(card_names()) + 1}）。"
    out.append(s)
    if rc_tickers():
        out.append(rc_sum_sentence())
    out.append(f"- **行权价须经交易系统认可。** 用户 2026-09-29 登记：{pt('cl.k', CLAUDE, KAPPROVE, ['2026-09-29'])}。"
               f"本文的 {pc('n.legs', REC, wa, 'contract', 'i', 'count')} 个行权价由 delta 档、OI 与合理价上沿选出，尚未经交易系统核对；"
               "下单前逐个核对，不在认可价位的按 §5 第 1 条换到同档内最近的认可价位（§0.4 第 2 条）。")
    s = "- **财报。** "
    for flag, lab in ((True, "所选到期跨下一次财报的"), (False, "不跨的")):
        w = adopted({"status": "推荐", "cross_earnings": flag})
        tk = list(dict.fromkeys(r["ticker"] for r in rows(REC, w, ["ticker"])))
        s += f"{lab}：" + (pc(f"l.cross.{flag}", REC, w, "ticker", "raw", "list") + "（"
                          + "、".join(f"{pc('earn.' + t, NXE, {'ticker': t}, 'next_date', 'date')} {pc('earnst.' + t, NXE, {'ticker': t}, 'status', 'est')}" for t in tk)
                          + "）" if tk else "无")
        s += "；" if flag else "。"
    wb = adopted({"status": "推荐", "fill_status": {"ne": FLOOR_LE_BID}})
    wn = adopted({"status": "推荐", "fill_status": FLOOR_LE_BID})
    s += "底价含模型 A 的财报跳空，但只在底价高于 bid 时决定挂单最低价"
    if rows(REC, wb, ["contract"]):
        s += f"（{pc('n.fab', REC, wb, 'contract', 'i', 'count')} 张：{pc('l.fab', REC, wb, 'ticker', 'raw', 'list')}）"
    if rows(REC, wn, ["contract"]):
        s += f"；其余 {pc('n.fbb', REC, wn, 'contract', 'i', 'count')} 张的底价低于 {ASOF_S} bid，最低价就是 bid，成交价由市场报价决定（§3 P05 用法）"
    s += "。被跳空穿过 K 即在 K + p 减仓。"
    out.append(s)
    nf = rows(REC, adopted({"status": "推荐", "fill_status": {"contains": "高于 ask"}}), ["ticker", "contract"])
    if nf:
        tk = list(dict.fromkeys(r["ticker"] for r in nf))
        s = f"- **按 {ASOF_S} 收盘报价不会成交的。** "
        segs = []
        for t in tk:
            w = adopted({"status": "推荐", "ticker": t, "fill_status": {"contains": "高于 ask"}})
            segs.append(f"{t} 的 {pc('nf.n.' + t, REC, w, 'contract', 'i', 'count')} 张合约底价高于 ask（相对公允 "
                        f"{pc('nf.lo.' + t, REC, w, 'rich_vp_mid', 'sf1', 'min')} 到 {pc('nf.hi.' + t, REC, w, 'rich_vp_mid', 'sf1', 'max')} 个波动率点，"
                        "即 (mid − 模型 A 公允价) ÷ vega 的线性折算，量的是 mid 与公允价的距离，不是成交所需的 IV 上升幅度；各合约底价与 ask 见 §4 卡片）")
        s += "；".join(segs) + "。按“不低于公允价卖”的规则照挂底价、不降价，IV 上升到 ask 不低于底价时才会成交（§3 P10）；表 0.2 中这些腿的张数只是计划，可成交覆盖记为零。"
        out.append(s)
    gaps = []
    for t in sells:
        for c in legs(t):
            if int(spec_value(SC(contract=c, field="end_cum"))) < int(val(REC, W(t, c), "contracts_30")):
                gaps.append(f"{pk('dsc.end.' + c, SC(ticker=t, contract=c, field='end_cum'), 'i')} / {pc('rec.c30.' + c, REC, W(t, c), 'contracts_30', 'i')} 张（{pc('rec.ct.' + c, REC, W(t, c), 'contract', 'raw')}）")
    s = (f"- **下单顺序（表 0.2）。** {pc('sch.first', SCH, {}, 'date', 'raw', 'minstr')} 到 {pc('sch.last', SCH, {}, 'date', 'raw', 'maxstr')} 的 "
         f"{pj('plm.ndays', PLM, ['params', 'n_days'], 'i')} 个交易日内逐腿推进：每腿先补到下限张数，到了下限的次一交易日起再补到上限张数，不等同名其他腿。"
         "DAY 单当日未成交或部分成交的张数顺延到下一交易日，当日张数 = min(该腿本阶段剩余张数, 当日上限)；第二阶段的张数按实际成交算（§5 第 3 条）。")
    if gaps:
        s += "按计划到最后一日仍未到上限的：" + "；".join(gaps) + "，之后按同一上限顺延（各名的顺延截止日见 §5 第 3 条）。"
    pause = rows(SCH, {"phase": "暂停"}, ["ticker", "note"])
    if pause:
        tk = list(dict.fromkeys(r["ticker"] for r in pause))
        s += "暂停开仓的：" + "；".join(f"{t}（{pc('sch.pause.' + t, SCH, {'phase': '暂停', 'ticker': t}, 'note', 'raw', 'list')}）" for t in tk) + "。"
    out.append(s)
    bl = rows(CMP, {"borderline": True, "verdict": "偏贵"}, ["ticker"])
    if bl:
        s = "- **估值边界。** 偏贵名单中，临界条件翻转或换一种口径就会改变综合结论的："
        s += "、".join(pc(f"cmp.ticker.{r['ticker']}", CMP, {"ticker": r["ticker"]}, "ticker", "raw") for r in bl)
        s += "（§2.3）。它们照常按本计划卖；价格变化由下一条的停止价覆盖；" + NONPRICE_SHORT + "；财报与申报按 §5 第 0 条处理。"
        out.append(s)
    v5n = [t for t in sells if str(val(MGT, {"ticker": t}, "valuation_stop_lens")) == "V5"]
    adr = [t for t in card_names() if has(MGT, {"ticker": t}, "band_flip_px_quote") and str(val(MGT, {"ticker": t}, "band_px_basis")).find("ADR") >= 0]
    out.append(f"- **估值停止价（你的 ±{band_ph()} 口径：合理中点上浮 {band_ph()} 以下的最高一分，§2.8；每笔下单前的最后成交价不高于停止价即停止卖新的，"
               "已卖出的 call 不买回）。** "
               + "；".join(stop_seg(t, f"cd.{t}") for t in card_names()) + "。"
               + "".join(f"{t} 的停止价是本地股折算价（不含 ADR 溢价）：按 {ASOF_S} 的比例约合 ADR 报价低于 "
                         f"{pc(f'mgt.fq.{t}', MGT, {'ticker': t}, 'band_flip_px_quote', 'f2')} 即停止。" for t in adr)
               + (f"{lst('', rc_sold())} 的停止价按复核口径（复核合理价中点上浮 {band_ph()}，§2.7），规格五项在 {ASOF_S} 收盘价下已不是偏贵；"
                  "这个停止价不随均线变，平均目标价有变时用 `--reprice` 加 `--pt` 重算。" if rc_sold() else "")
               + (f"其中停止价由 V5 决定的 {lst('', v5n)}：V5 的翻转价 = {SMA()} 日均线 × 倍数，均线每个交易日随新收盘变，当天的停止价按五项重算"
                  "（均线 × 倍数升过另一项的翻转价时改由那一项决定）；按 `src/cc14/sell/plan.py --reprice … --asof 当日` 取当天的值，"
                  "现价不变时未来五个交易日的投影见表 5.3。" if v5n else "")
               + "价格以外的输入：" + NONPRICE + "（§5 第 0 条 (b)，算例见 §5.2）；须重跑的只有 §5.2 所列的申报"
               + ("与表 5.2“须重跑”为是的行" if sell_rerun_rows() else "") + "。")
    out.append("- **底价按实时现价取。** 实时现价落在价格表（§4 各名 b、c 表，c 表从停止价到 S +"
               + pj("plm.exttop", PLM, ["params", "price_table_ext", "top"], "p0") + "）两格之间时，底价取两格中较高的一个，"
               f"或用 `src/cc14/sell/plan.py --reprice … --asof 当日` 按实时现价算；不沿用 {ASOF_S} 的底价。挂单最低价 = max(实时 bid, 该底价)。"
               f"价格表按 {ASOF_S} 的剩余期限算，之后各日的公允价随时间下降，表中底价偏高，不会低于当日的公允价加费用（模型 A 口径）。"
               + iv_tol_sentence())
    out.append(sizing_sentence())
    return "\n".join(out)



def rc_sum_sentence():
    """§0.1 的估值复核一条（§2.7）：两只的复核结论与稳健性、复核后偏贵名字的流动性限制、复核仍判合理名字的条件方案。"""
    segs = []
    for t in rc_tickers():
        w = {"ticker": t}
        k = f"sum.rc.{t}"
        s = (f"{t} {pc(f'rck.{t}.v', RCK, w, 'verdict', 'raw')}（{pc(f'rck.{t}.st', RCK, w, 'grid_stability', 'raw')}；现价 ÷ 复核合理价中点 − 1 = "
             f"{pc(k + '.o', RCK, w, 'over_pct', 'sp1')}；稳健性网格 {pc(k + '.ua', RCK, w, 'band_n_aggregations', 'i')} 格中 "
             f"{pc(k + '.uo', RCK, w, 'band_n_overvalued', 'i')} 格判高估；原判定{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}的性质："
             f"{pc(k + '.c', RCK, w, 'earlier_verdict_cause', 'raw')}）")
        segs.append(s)
    s = (f"- **估值复核（§2.7）。** 复核你认为也偏贵的两只（合理价取四个家族合理价的中位数，现价高出 {band_ph()} 以上判偏贵）："
         + "；".join(segs) + "。复核建议的规则改动未采用，须你决定（§0.4）；它们改变哪些名字还取决于 V4 怎么读，其他名字的结论不变。")
    for t in rc_names():
        s += (f"\n- **{t}（{RC_SRC}）的流动性只够一小单。** 按{RC_SRC}加入卖出名单，K 的锚与停止价按复核合理价；但 {form_liquidity(t, f'rcn.{t}')}。"
              "是否下这一单请你决定（§0.4）。")
    for t in defer_names():
        s += "\n" + defer_sum(t)
    for t in rc_tickers():
        if t in card_names():
            continue
        w = {"ticker": t}
        s += (f"\n- **{t} 在线附近，条件方案见 §2.7。** 离 {band_ph()} 线只有 {pc(f'rck.{t}.dpp', RCK, w, 'dist_to_band_pp', 'f1')} 个百分点，复核按主口径记合理、本期不卖；")
        if t in cond_names():
            s += (f"相对主口径只改一处时有 {pc(f'rcc.{t}.nro', RCC, CW(t), 'n_readings_over', 'i')} 种可辩护读法判偏贵（§2.7）。"
                  f"若你认定偏贵（条件方案，未采用）：{cond_brief(t, f'rcc.{t}')}；停止价随你采用的读法在 "
                  f"{pc(f'rcc.{t}.slo', RCC, CW(t), 'stop_lo', 'f2')} 至 {pc(f'rcc.{t}.shi', RCC, CW(t), 'stop_hi', 'f2')} 之间；"
                  f"财报与投资者日之后按 P16 先重跑再卖。")
        else:
            s += "没有持股或没有可开仓日，无条件方案。"
    return s


def defer_brief(t, k):
    """推迟开仓的一句话（§0.1、§4 卡片共用）：活动、10-02 窗口的到期与顺延截止日、可开仓日与参考腿（recommendations.csv、recheck_conditional.csv）。"""
    wr = adopted({"ticker": t, "status": DEFER})
    w = CW(t)
    lg = "、".join(f"{pc(f'{k}.dct.{tr}', RCC, CW(t, tr), 'contract', 'raw')}（{tr}；Δ {pc(f'{k}.ddl.{tr}', RCC, CW(t, tr), 'delta_open', 'f2')}，"
                   f"推算 bid / mid {pc(f'{k}.dbd.{tr}', RCC, CW(t, tr), 'bid_open', 'f2')} / {pc(f'{k}.dmd.{tr}', RCC, CW(t, tr), 'mid_open', 'f2')}；"
                   f"{pc(f'{k}.d20.{tr}', RCC, CW(t, tr), 'contracts_20', 'i')} / {pc(f'{k}.d30.{tr}', RCC, CW(t, tr), 'contracts_30', 'i')} 张）"
                   for tr in defer_legs(t))
    return (f"{pc(f'{k}.dbe', REC, wr, 'block_event', 'raw')}当天及之前不开新仓；{ASOF_S} 窗口内的到期 {pc(f'{k}.dwe', REC, wr, 'window_expiries', 'raw')} "
            f"最晚只能下单到 {pc(f'{k}.dcu', REC, wr, 'carry_until', 'raw')}（顺延截止日），早于活动后第一个交易日 {pc(f'{k}.dfo', REC, wr, 'first_open', 'raw')}，"
            f"所以本期不下单，不在表 0.1、表 0.2 中。{pc(f'{k}.dfo', REC, wr, 'first_open', 'raw')} 起开仓；按 {ASOF_S} 曲面推算的参考腿为 {lg}，"
            f"合计 {pc(f'{k}.dc20', RCC, w, 'contracts_20_name', 'i')} / {pc(f'{k}.dc30', RCC, w, 'contracts_30_name', 'i')} 张"
            f"（覆盖 {pc(f'{k}.dv20', RCC, w, 'cover20_name', 'p1')} / {pc(f'{k}.dv30', RCC, w, 'cover30_name', 'p1')}，表 2.8）")


def defer_sum(t):
    """§0.1 的推迟开仓一条。"""
    w = {"ticker": t}
    k = f"cd.{t}"
    head = (f"- **{t}（{RC_SRC}，用户 ±{band_ph()} 口径）推迟开仓。** 复核主口径下现价高出合理价中点 {pc(f'rck.{t}.op', RCK, w, 'over_pct', 'p1')}"
            f"（{pc(f'rck.{t}.st', RCK, w, 'grid_stability', 'raw')}，网格 {pc(f'sum.rc.{t}.ua', RCK, w, 'band_n_aggregations', 'i')} 格中 "
            f"{pc(f'sum.rc.{t}.uo', RCK, w, 'band_n_overvalued', 'i')} 格判高估），列入卖出名单，K 的锚与停止价按复核，停止价 {stop_seg(t, k, name=False)}。"
            if is_rc(t) else f"- **{t} 推迟开仓。** ")
    return (head + defer_brief(t, k) + "。财报与活动之后，按 P16 先重跑数据、期权、估值、复核与本计划，以重跑结果为准；重跑前不下单"
            f"（§2.7、§4.{card_names().index(t) + 1}）。")


def iv_tol_sentence():
    """IV 下降容忍度与免跑 --reprice 的腿（只决定写法；数字逐条登记）。免跑 = 定价条件（price_exempt）且停止价不随 V4、V5 移动。"""
    wa = adopted({"status": "推荐"})
    buf = pj("plm.ivbuf", PLM, ["params", "iv_tol_buf_vp"], "f0")
    ex = [r["contract"] for r in rows(REC, adopted({"status": "推荐", "reprice_exempt": True}), ["contract"])]
    pe = [r["contract"] for r in rows(REC, adopted({"status": "推荐", "price_exempt": True, "reprice_exempt": False}), ["contract"])]
    mv = rows(REC, adopted({"status": "推荐", "stop_moves": True}), ["ticker"])
    # 没有顺延截止日（下一个交易日就是财报日，如 10-14 那一期的 TSM）时第二个容忍度为空，写"无"
    tol = lambda c, tag: (f"{pc(f'tol.{tag}.' + c, REC, adopted({'status': '推荐', 'contract': c}), 'contract', 'raw')}"  # noqa: E731
                          f"（{pc(f'tol.{tag}0.' + c, REC, adopted({'status': '推荐', 'contract': c}), 'iv_tol_min_vp', 'sf1')} / "
                          + (f"{pc(f'tol.{tag}1.' + c, REC, adopted({'status': '推荐', 'contract': c}), 'iv_tol_min_last_vp', 'sf1')}）"
                             if has(REC, adopted({'status': '推荐', 'contract': c}), 'iv_tol_min_last_vp') else "无）"))
    s = (f"每格另给 IV 下降容忍度（估计 bid 与底价之差折成波动率点，σ_K 与 {ASOF_S} 半价差不变）：合约 IV 比 σ_K 低超过它，底价就高于 bid，按底价挂、不降价。"
         f"本期各腿在扩展价格表全部可挂格子上的最小容忍度 {pc('tol.lo', REC, wa, 'iv_tol_min_vp', 'sf1', 'min')} 到 {pc('tol.hi', REC, wa, 'iv_tol_min_vp', 'sf1', 'max')} 个波动率点。"
         f"一条腿免跑 `--reprice` 要同时满足两条：{ASOF_S} 与最晚下单日（顺延截止日，剩余期限更短；σ_K 不变时跨财报的腿财报溢价被摊薄，估计偏严）的容忍度都不低于 {buf} 个波动率点；"
         f"所属名字的停止价不随 V4（平均目标价）或 V5（{SMA()} 日均线）移动。")
    if mv:
        s += (f"停止价随 V4 或 V5 移动的 {pc('tol.mv', REC, adopted({'status': '推荐', 'stop_moves': True}), 'ticker', 'raw', 'list')} "
              "每个下单日都要用 `--reprice` 取当天停止价，其腿不论定价多稳都不免跑")
        if pe:
            s += "（定价条件已满足、只因停止价移动而不免跑的：" + "、".join(tol(c, "pe") for c in pe) + "）"
        s += "。"
    if ex:
        s += ("免跑的腿可直接按实时报价挂（起点 = 实时 mid，最低 = max(实时 bid, 上述底价)），目标价或一致预期有变的日子仍按 §5 第 0 条 (b) 运行 `--reprice`："
              + "、".join(tol(c, "ex") for c in ex) + "；其余腿每次挂单前运行 `--reprice`（各腿的两个最小值见表 0.1）。")
    else:
        s += "本期没有免跑的腿，各腿每次挂单前都运行 `--reprice`（各腿的两个最小值见表 0.1）。"
    return s


def sizing_sentence():
    """§0.1 的规模与闸门两句（§5.4、§5.5）。"""
    segs = []
    for t in sell_names():
        wl, wh = {"ticker": t, "contract": "名字合计", "level": "下限"}, {"ticker": t, "contract": "名字合计", "level": "上限"}
        segs.append(f"{t} {pc('st.sl.' + t, STR, wl, 'share_of_budget', 'f1')} / {pc('st.sh.' + t, STR, wh, 'share_of_budget', 'f1')} 倍")
    s = ("- **规模与压力（规模信息，不是不卖的理由，§5.4）。** 按 cc14 的压力口径（`research/STRATEGY_CC14.md` §2.9、§4.6），下限 / 上限张数的单名压力损失是默认名字预算"
         f"（D11 = {d11_ph()} bp；D11 待你决定）的：" + "；".join(segs) + "。"
         + (f"推迟开仓的 {lst('', defer_names())} 本期没有腿，不计压力。" if defer_names() else ""))
    if far_monotone():
        single = [t for t in sell_names() if t not in multi_leg_names()]
        s += "同一名字内行权价越远，每张压力损失越低" + (f"（{lst('', single)} 只有一腿）" if single else "") + "（§5.4）。"
    out = [s]
    common_ = gates_common()
    if common_:
        gw = {"in_sell_list": True, "gate": common_}
        s = (f"- **执行前闸门（§0.4 第 3 条、§5.5）。** 每个卖出名字下单前都须确认 {pc('gt.cm', GTS, gw, 'gate', 'raw', 'list')}"
             f"（{pc('gt.cms', GTS, gw, 'status_zh', 'raw', 'list')}）：" + "；".join(f"{g} {gate_desc_ph(g)}" for g in common_) + "。")
        s += STRAT_GATE_RULE_SENT()
        out.append(s)
    return "\n".join(out)


def t_rec():
    tb = Table("表 0.1", f"推荐合约总表（本项估值；张数为覆盖区间的下限与上限；价格为美元/股；起点与 bid 为 {ASOF_S} 收盘，下单时换成 IB 实时报价，见 §5 第 2 条）",
               ["合约", "到期", "行权价", "档", "Δ", "张数 下限 / 上限", f"起点 / {ASOF_S} bid（仅参考） / 底价", "降价步长 × 次数（挂单与降价时刻）",
                "年化 bid / mid", "P(被行权) 风险中性 / 现实 μ₁ / 现实 μ = r", "K + p（p 取 max(bid, 底价)；相对现价）",
                "K + p 相对合理价上沿", "跨财报", f"IV 下降容忍 {ASOF_S} / 最晚下单日（波动率点；日期）"])
    for t in sell_names():
        for c in legs(t):
            w = W(t, c)
            tb.add([E(REC, w, "contract", "raw"), E(REC, w, "expiry", "date"), E(REC, w, "strike", "f0"), E(REC, w, "tier", "raw"),
                    E(REC, w, "delta", "f2"),
                    Cat("{} / {}", E(REC, w, "contracts_20", "i"), E(REC, w, "contracts_30", "i")),
                    Cat("{} / {} / {}", E(REC, w, "limit_start", "f2"), E(REC, w, "bid", "f2"), E(REC, w, "floor", "f2")),
                    step_cell(t, c),
                    Cat("{} / {}", E(REC, w, "ann_bid", "p1"), E(REC, w, "ann_mid", "p1")),
                    Cat("{} / {} / {}", E(REC, w, "p_assign_rn", "p1"), E(REC, w, "p_assign_real", "p1"), surf_e(t, c, "p_assign_real_mu_r", "p1")),
                    Cat("{}（{}）", E(REC, w, "eff_K_plus_p", "f2"), E(REC, w, "eff_vs_S", "sp1")),
                    Cat("{}（上沿 {}" + hi_label(t) + "）", E(REC, w, "eff_vs_fair_hi", "sp1"), E(REC, w, "fair_hi", "f2")),
                    E(REC, w, "cross_earnings", "cross"),
                    (Cat("{} / {}（{}）" + ("，免跑 --reprice" if _truth(val(REC, w, "reprice_exempt")) else ""),
                         E(REC, w, "iv_tol_min_vp", "sf1"), E(REC, w, "iv_tol_min_last_vp", "sf1"), E(REC, w, "iv_tol_last_date", "raw"))
                     if has(REC, w, "iv_tol_min_last_vp") else
                     Cat("{} / 无（无顺延截止日）" + ("，免跑 --reprice" if _truth(val(REC, w, "reprice_exempt")) else ""),
                         E(REC, w, "iv_tol_min_vp", "sf1")))])
    return tb


KAPPROVE = "在交易系统认可的价格 K 被 call 走视为减仓（K 由用户的交易系统决定）"
FLOOR_LE_BID = "底价不高于 bid"


def hi_label(t):
    """合理价上沿来自哪一个视角（只决定措辞）。复核后偏贵的名字：复核合理价区间上沿是哪一个家族。"""
    w = {"ticker": t}
    if is_rc(t):
        hi = float(val(RCK, w, "fair_high"))
        lab = next((v for c, v in RC_FAM_LAB.items() if abs(float(val(RCK, w, c)) - hi) < 1e-9), "")
        return f"，即复核的{lab}合理价" if lab else "，即复核合理价区间上沿"
    hi = float(val(CMP, w, "fair_high"))
    if abs(hi - float(val(CMP, w, "price_v2"))) < 1e-9:
        return "，即 V2 同业隐含价"
    if abs(hi - float(val(CMP, w, "price_v3_cons"))) < 1e-9:
        return "，即 V3 一致预期 DCF 价"
    return ""


def surf_file(t):
    return f"{S}/options/surface_{t}.csv"


def surf_e(t, c, col, fmt):
    w = W(t, c)
    return E(surf_file(t), {"expiry": str(val(REC, w, "expiry"))[:10], "strike": float(val(REC, w, "strike"))}, col, fmt)


def step_cell(t, c):
    w = W(t, c)
    if int(val(REC, w, "n_steps")) == 0:
        return Cat("不降价（{} 挂底价）", E(REC, w, "step_times", "raw"))
    return Cat("{} × {}（{}）", E(REC, w, "step", "f2"), E(REC, w, "n_steps", "i"), E(REC, w, "step_times", "raw"))


def t_sched():
    tb = Table("表 0.2", "下单顺序（逐腿规则，§5 第 3 条；只列有张数的单与暂停日；计划张数假设当日全部成交，实际按成交顺延；取自 schedule.csv）",
               ["日期 · 合约", "名字", "序", "阶段（本阶段目标张数）", "计划张数", "计划累计（假设全部成交）", "名字计划覆盖（假设全部成交）",
                f"名字覆盖（只计按 {ASOF_S} 报价可成交的腿）", "备注"])
    for d in sched_days():
        for t in sell_names():
            rs = sched_rows(t, d)
            if any(r["phase"] == "暂停" for r in rs):
                w = {"date": d, "ticker": t, "phase": "暂停"}
                tb.add([Cat("{} · {} 全部合约", E(SCH, w, "date", "raw", "maxstr"), E(SCH, w, "ticker", "raw", "list")),
                        E(SCH, w, "ticker", "raw", "list"), "", "暂停", "无", "", "", "", E(SCH, w, "note", "raw", "list")])
                continue
            for r in rs:
                if int(r["qty"]) <= 0:
                    continue
                c = r["contract"]
                note = (f"有条件：按 {ASOF_S} 收盘报价不会成交（底价高于 ask），挂底价、不降价；未成交则次一交易日仍按本阶段顺延"
                        if _truth(r["conditional"]) else "")
                if "事件后条件" in str(r.get("note", "")):   # schedule.csv：已排定公司活动之后的下单日（P16）
                    note = (note + "；" if note else "") + "公司活动之后：该活动的申报含业绩指引或长期目标的，重跑就绪前不卖，见 P16"
                tb.add([Cat("{} · {}", EK(SC(date=d, contract=c, field="date"), "raw"), EK(SC(date=d, contract=c, field="contract"), "raw")),
                        EK(SC(date=d, contract=c, field="ticker"), "raw"), EK(SC(date=d, contract=c, field="rank"), "i"),
                        Cat("{}（{} 张）", EK(SC(date=d, contract=c, field="stage"), "raw"), EK(SC(date=d, contract=c, field="target"), "i")),
                        EK(SC(date=d, contract=c, field="qty"), "i"), EK(SC(date=d, contract=c, field="cum"), "i"),
                        EK(SC(ticker=t, date=d, field="cover_plan"), "p1"), EK(SC(ticker=t, date=d, field="cover_fill"), "p1"), note])
    return tb


def t_all():
    tb = Table("表 0.3", "全部名字一览（本项综合按规格 §2；用户 09-28 结论只覆盖最早的十只；另一会话指 research/valuation/ 的报告）",
               ["代码", "本项综合", "贵 / 便宜 / 可判定", "现价 ÷ 合理价中点 − 1", "合理价上沿 ÷ 下沿", "用户 09-28", "另一会话", "本期"])
    for t in EIGHTEEN:
        w = {"ticker": t}
        st = val(REC, adopted({"ticker": t}), "status", "list")
        if st == "推荐":
            act = Cat(("卖备兑 call（" + RC_SRC + "）：" if is_rc(t) else "卖备兑 call：") + "、".join("{} × {}/{}" for _ in legs(t)),
                      *[e for c in legs(t) for e in (E(REC, W(t, c), "contract", "raw"), E(REC, W(t, c), "contracts_20", "i"), E(REC, W(t, c), "contracts_30", "i"))])
        elif st == DEFER:
            lgs = defer_legs(t)
            act = Cat("推迟开仓（" + (RC_SRC + "；" if is_rc(t) else "") + "{} 起；参考 " + "、".join("{} × {}/{}" for _ in lgs) + "，表 2.8）",
                      E(REC, adopted({"ticker": t}), "first_open", "raw"),
                      *[e for tr in lgs for e in (E(RCC, CW(t, tr), "contract", "raw"), E(RCC, CW(t, tr), "contracts_20", "i"), E(RCC, CW(t, tr), "contracts_30", "i"))])
        else:
            act = Cat("{}", E(REC, adopted({"ticker": t}), "status", "raw"))
        vc = verdict_cell(t)
        if t in rc_tickers():
            vc = Cat(vc.tmpl + "（复核：{}）" if isinstance(vc, Cat) else "{}（复核：{}）", *(vc.entries if isinstance(vc, Cat) else (vc,)),
                     E(RCK, w, "verdict", "raw"))
        tb.add([E(CMP, w, "ticker", "raw"), vc,
                Cat("{} / {} / {}", E(CMP, w, "n_exp", "i"), E(CMP, w, "n_cheap", "i"), E(CMP, w, "n_avail", "i")),
                E(CMP, w, "over_mid", "sp0"), width_cell(t), E(CMP, w, "user_0928", "raw"), E(CMP, w, "other_session_label", "raw"), act])
    return tb


WIDE = 2.0   # 只决定措辞：上沿 ÷ 下沿超过此值时在表中注“区间宽”


def width_cell(t):
    w = {"ticker": t}
    e = EK(ck("div", cs(CMP, w, "fair_high"), cs(CMP, w, "fair_low")), "f2")
    return Cat("{} 倍（区间宽）", e) if float(e.raw) > WIDE else Cat("{} 倍", e)


def blk_decide():
    out = []
    ut = list(dict.fromkeys(r["ticker"] for r in rows(REC, {"scenario": USERS}, ["ticker"])))
    wu = {"scenario": USERS, "status": "推荐"}
    s = (f"1. **规格 v0.2 取代登记表 09-28 行的第一步，请确认。** 登记表 2026-09-28 行写明第一步“{pt('cl.0928', CLAUDE, '先采用用户提供的估值结论', ['2026-09-28'])}”；"
         f"规格 v0.2（用户 2026-10-03）要求本项目对 {pc('n.all', CMP, {}, 'ticker', 'i', 'count')} 只全部判定偏贵与否，并与用户结论逐只对照，本文按规格执行。"
         f"用户 09-28 评过的十只中与本项综合不一致的 {pc('n.mis', CMP, {'verdict_vs_user': '不一致'}, 'ticker', 'i', 'count')} 只"
         f"（{pc('l.mis', CMP, {'verdict_vs_user': '不一致'}, 'ticker', 'raw', 'list')}，原因见 §2.4），只有用户判为高估的会改变卖出名单")
    if ut:
        nf_all = val(REC, wu, "contract", "count") == val(REC, dict(wu, fill_status={"contains": "高于 ask"}), "contract", "count")
        s += f"：{pc('l.users', REC, {'scenario': USERS}, 'ticker', 'raw', 'list')}。按同一规则得到的 {pc('n.users', REC, wu, 'contract', 'i', 'count')} 张对照合约（§4.{len(card_names()) + 2}）"
        if nf_all:
            s += f"底价全部高于 {ASOF_S} 收盘 ask，按 {ASOF_S} 报价都不会成交"
        else:
            s += f"中底价高于 {ASOF_S} 收盘 ask 的 {pc('n.users.nf', REC, dict(wu, fill_status={'contains': '高于 ask'}), 'contract', 'i', 'count')} 张"
        if "CBRS" in ut:
            s += "；CBRS 另受分批解禁的不开新仓规则约束（§1.3）"
        s += f"。所以按 {ASOF_S} 报价，两种名单的选择不改变任何会成交的单。若不确认，默认按规格 v0.2。"
    else:
        s += "。用户判为高估的名字都在本项偏贵名单内，两种名单的卖出名单相同。"
    out.append(s)
    out.append(f"2. **各名字交易系统认可的减仓价位。** 登记表 2026-09-29 行：{pt('cl.k', CLAUDE, KAPPROVE, ['2026-09-29'])}。"
               f"请提供 {pc('l.sell', REC, adopted({'status': '推荐'}), 'ticker', 'raw', 'list')} 各自认可的 K（或价位区间）。"
               "收到前，表 0.1 的行权价都记为“未经交易系统核对”；下单前按 §5 第 1 条核对或替换。"
               + (f"推迟开仓的 {lst('', defer_names())} 在开仓日按重跑后的合约核对（表 2.8 的参考腿只是推算）。" if defer_names() else ""))
    out.append(decide_gates())
    if "CBRS" in ut:
        s = "4. **CBRS 股份能否交割。** 只在改按用户 09-28 结论时相关：分批解禁未完（§1.3），须合规确认本基金 CBRS 股份不受锁定、到期可交割"
        wg = {"ticker": "CBRS", "gate": "G2"}
        if gate_status("CBRS", "G2") in ("pending", "fail"):
            s += (f"。这是闸门 G2（{pc('gtu.CBRS.G2.d', GTS, wg, 'gate_desc', 'raw')}），状态为{pc('gtu.CBRS.G2.s', GTS, wg, 'status_zh', 'raw')}，"
                  f"确认人为{pc('gtu.CBRS.G2.c', GTS, wg, 'confirm_by', 'raw')}（§5.5）")
        out.append(s + "。")
    for t in rc_names():
        out.append(decide_rc_sell(t, len(out) + 1))
    for t in cond_names():
        out.append(decide_rc_cond(t, len(out) + 1))
    if rows(RCR, {}, ["key"]):
        out.append(decide_rules(len(out) + 1))
    return "\n".join(out)


def decide_rc_sell(t, n):
    """§0.4：复核后偏贵、但流动性只够一小单的名字是否下单。"""
    w0 = W(t, legs(t)[0])
    return (f"{n}. **{t} 这一单是否下。** 复核判 {t} 偏贵（§2.7），本文已列入卖出名单；但 {form_liquidity(t, f'rcn.{t}')}。"
            f"这一单只占覆盖目标的一小部分，价差宽、成交稀，挂单可能整日不成交。请决定：(a) 照挂这 {pc(f'sum.rc.{t}.c20', REC, w0, 'contracts_20', 'i')} 张；"
            f"(b) 本期不卖 {t}，到期或流动性改善后再看。若不确认，默认 (a)，按本文执行。")


def decide_rc_cond(t, n):
    """§0.4：复核仍判合理、处在线附近的名字是否按偏贵处理。"""
    w = {"ticker": t}
    return (f"{n}. **{t} 是否按偏贵处理。** 复核主口径下 {t} {pc(f'rck.{t}.v', RCK, w, 'verdict', 'raw')}（{pc(f'sum.rc.{t}.o', RCK, w, 'over_pct', 'sp1')}，"
            f"离 {band_ph()} 线 {pc(f'rck.{t}.dpp', RCK, w, 'dist_to_band_pp', 'f1')} 个百分点），相对主口径只改一处时有 "
            f"{pc(f'rcc.{t}.nro', RCC, CW(t), 'n_readings_over', 'i')} 种可辩护读法判偏贵（§2.7）。若你认定偏贵，请告诉我采用哪一种读法："
            f"停止价随读法在 {pc(f'rcc.{t}.slo', RCC, CW(t), 'stop_lo', 'f2')} 至 {pc(f'rcc.{t}.shi', RCC, CW(t), 'stop_hi', 'f2')} 之间；"
            f"按表 2.8 的条件方案在 {pc(f'rcc.{t}.fo', RCC, CW(t), 'first_open', 'raw')} 之后重跑再执行。若不确认，默认按复核主口径，不卖。")


def decide_rules(n):
    """§0.4：估值复核建议的规则改动（采用后对全部名字一并生效）与 FORM 的去留。"""
    n18 = pc("n.all", CMP, {}, "ticker", "i", "count")
    s = (f"{n}. **估值复核建议的规则改动（§2.7），请决定是否采用。** 采用后对 {n18} 只一并生效。" + rc_rules_text("rcr"))
    if rc_sold():
        dn = [t for t in rc_sold() if t in defer_names()]
        s += (f"本文已按复核的家族合理价把 {lst('', rc_sold())} 列为{RC_SRC}卖出" + (f"（{lst('', dn)} 推迟开仓）" if dn else "")
              + f"，规则改动未采用，其他名字的结论不变；不认可复核结论时，{lst('', rc_sold())} 退出卖出名单"
              + ("（表 0.1、表 0.2 去掉其各行" + ("，推迟开仓的不再开仓）" if dn else "）") if rc_names() else "（推迟开仓的不再开仓）")
              + "。若不确认，默认按本文。")
    return s


def decide_gates():
    """§0.4 第 3 条：卖出名字的执行前闸门 G1–G5（按闸门与状态分组，逐名写所需股数；推迟开仓的名字所需股数按开仓日重跑后的张数）。"""
    sells = card_names()
    segs = []
    for g in GATES:
        if g in gates_na_all():
            continue
        sts = list(dict.fromkeys(gate_status(t, g) for t in sells))
        part = []
        for st in sts:
            w = {"in_sell_list": True, "gate": g, "status": st}
            part.append(f"{pc(f'gt.{g}.{st}.l', GTS, w, 'ticker', 'raw', 'list')} {pc(f'gt.{g}.{st}.s', GTS, w, 'status_zh', 'raw', 'list')}")
        s = f"{g} {gate_desc_ph(g)}：" + "；".join(part)
        if g == "G1":
            s += ("。执行账户实时股数须不少于（下限 / 上限张数 × 每张股数）："
                  + "、".join(f"{t} {pc(f'cd.{t}.G1.lo', GTS, {'ticker': t, 'gate': g}, 'need_shares_lo', 'i')} / "
                              f"{pc(f'cd.{t}.G1.hi', GTS, {'ticker': t, 'gate': g}, 'need_shares_hi', 'i')}"
                              for t in [r["ticker"] for r in rows(GTS, {"in_sell_list": True, "gate": g}, ["ticker"])]
                              if has(GTS, {"ticker": t, "gate": g}, "need_shares_lo"))
                  + " 股" + (f"（{lst('', defer_names())} 推迟开仓，按开仓日重跑后的张数）" if defer_names() else "")
                  + "；13F 申报主体是否就是执行账户仍待确认（`CLAUDE.md` 待确认事项第 1 条），张数按执行账户的实时持仓重算")
        segs.append(s)
    na = gates_na_all()
    tail = (f"{pc('gt.na', GTS, {'in_sell_list': True, 'gate': na}, 'gate', 'raw', 'list')} 对卖出名字都不适用。" if na else "")
    return ("3. **执行前闸门 G1–G5（§5.5，逐名见 §4 各卡片）。** " + "。".join(segs) + "。" + tail
            + "请指定确认人并在下单前逐名确认；未确认的名字不下单。")


PRG = f"{S}/valuation/peer_regression.csv"
PRC2 = f"{S}/valuation/peer_regression_coef.csv"
RDS = f"{S}/valuation/reverse_dcf_sensitivity.csv"


def _coef(term):
    spec = f"主规格：{json_value(VAM, ['v2_primary'])}"
    return {"spec": spec, "term": term}


def method_limits():
    """§2.1 方法的局限：V2 解释力、V3 单向与 β 截断、一致预期 DCF 的衰减路径、计票与逐价停止价。"""
    out = []
    mg = json_value(VAM, ["v2_primary"])
    wc, wg, wm = _coef("const"), _coef("ln1p_ntm_growth"), _coef(mg)
    neg = float(val(PRC2, wm, "coef")) < 0
    s = (f"- **V2 的解释力（方法局限）**：主规格 n = {pc('v2.n', PRC2, wc, 'n', 'i')}，R² {pc('v2.r2', PRC2, wc, 'r2', 'f3')}，"
         f"调整 R² {pc('v2.ar2', PRC2, wc, 'adj_r2', 'f3')}，残差标准差 {pc('v2.sd', PRC2, wc, 'resid_sd', 'f3')}"
         f"（判定阈值为 ±{pj('vam.v2hi', VAM, ['parameters', 'v2_hi'], 'f2')}）；增速项的系数 {pc('v2.bg', PRC2, wg, 'coef', 'sf3')}"
         f"（p = {pc('v2.pg', PRC2, wg, 'p_ols', 'f2')}），{pj('vam.v2', VAM, ['v2_primary'], 'raw')} 的系数 {pc('v2.bm', PRC2, wm, 'coef', 'sf3')}"
         f"（p = {pc('v2.pm', PRC2, wm, 'p_ols', 'f2')}）")
    s += "，符号为负，即利润率越高预测倍数越低，且不显著。" if neg else "。"
    s += ("`research/cc14/sell/valuation/VALUATION.md` 的读法：" + pt("va.v2read", VAMD, "V2 的残差近似于各股 ln(EV/NTM 营收) 相对 29 只平均水平的偏离", ["调整 R²"])
          + "。所以合理价区间的一端（V2 同业隐含价）近似于“按同业平均倍数”的价；表 2.5 另给只用截距（同业平均倍数）的隐含价。")
    out.append(s)
    w3 = {"v3_verdict": "贵"}
    wcl = {"beta_raw": {"gt": json_value(VAM, ["parameters", "beta_clip", 1])}}
    out.append("- **V3 只投贵或中性票（方法局限）**：" + pt("va.v3one", VAMD, "规格没有给“便宜”阈值，V3 只判“贵/中性”", ["V3 反向 DCF"])
               + f"。{pc('n.all', CMP, {}, 'ticker', 'i', 'count')} 只中 V3 为贵的 {pc('v3.nexp', LNS, w3, 'ticker', 'i', 'count')} 只；"
               f"β 被截到上限的 {pc('rdc.bchi.n', RDC, wcl, 'ticker', 'i', 'count')} 只 WACC 相同（上条）。V3 的票因此只会把结论推向偏贵。")
    hl = json_value(VAM, ["parameters", "v3_fade_half_life"])
    s = ("- **V3 一致预期 DCF 价的增长路径**：" + pt("va.fade", VAMD, "到 FY1 期末按一致预期增速，之后年增速从 FY1/FY0 − 1 向终值增长衰减，超额部分每 1 年减半",
                                                     ["一致预期 DCF 价"])
         + f"（半衰期 {pj('vam.hl', VAM, ['parameters', 'v3_fade_half_life'], 'f0')} 年是本项设定，规格未规定）。所以“一致预期增速高于 g*”不等于“一致预期 DCF 价高于现价”")
    ex = [r["ticker"] for r in rows(LNS, {}, ["ticker", "v3_g_cons", "v3_g_star"])
          if pd.notna(r["v3_g_cons"]) and float(r["v3_g_cons"]) > float(r["v3_g_star"])
          and float(val(CMP, {"ticker": r["ticker"]}, "price_v3_cons")) < float(val(CMP, {"ticker": r["ticker"]}, "price"))]
    if ex:
        t = max(ex, key=lambda x: float(val(LNS, {"ticker": x}, "v3_g_cons")) - float(val(LNS, {"ticker": x}, "v3_g_star")))
        w = {"ticker": t}
        s += (f"：一致预期增速高于 g* 而一致预期 DCF 价仍低于现价的有 {lst('', ex)}；两者增速相差最大的是 {t}"
              f"（g* {pc(f'nm.{t}.gs', LNS, w, 'v3_g_star', 'p1')}，一致预期 {pc(f'nm.{t}.gc', LNS, w, 'v3_g_cons', 'p1')}，"
              f"DCF 价 {pc(f'nm.{t}.pv3', CMP, w, 'price_v3_cons', 'f2')}，现价 {pc(f'nm.{t}.px', CMP, w, 'price', 'f2')}）")
    s += "。偏贵名字在其他半衰期下的区间见表 2.5。"
    out.append(s)
    out.append("- **综合是计票**：现价 ÷ 合理价中点 − 1 与区间宽度不参与判定；贵与便宜各至少一票而记“合理”的，表中写“合理（票数相抵，未定）”，"
               "表示两项相互抵消，不是正面认定价格合理。")
    out.append("- **本节的综合只作参考**：是否偏贵、卖出名单与停卖一律按你的口径（用户 2026-10-04 决定，§2.8）；五项与综合照算，"
               "列在各表供对照，规格综合与你的口径不同的名字在 §0.1 与 §4 写明。")
    out.append(f"- **估值停止价**（§0.1、§4、表 5.1）：你的 ±{band_ph()} 口径，停止价 = 合理中点上浮 {band_ph()} 以下的最高一分；合理中点（四类估值的中位数）"
               "不随现价变，只随分析师目标价（`--pt`、`--ptmed` 当天重算）与申报（重跑）变。由 `src/cc14/sell/plan.py` 计算（`research/cc14/sell/plan/management.csv`），"
               "`src/cc14/sell/verify_sell_doc.py` 独立重算。规格五项的逐价停止价（在美分网格上从现价往下，每个价格重算 V1 至 V5，取综合不再是偏贵的最高价）"
               "只作参考，记在 management.csv 的 spec_stop_px 列与表 5.2 的规格综合行。")
    return "\n".join(out)


def t_val():
    tb = Table("表 2.1", "估值判定（合理价区间与现价为报价口径，美元/股）",
               ["代码", "V1 本股历史", "V2 同业", "V3 反向 DCF", "V4 目标价", "V5 拉伸", "贵 / 便宜 / 可判定", "综合", "合理价区间",
                "上沿 ÷ 下沿", "现价", "现价 ÷ 中点 − 1", "边界"])
    for t in EIGHTEEN:
        w = {"ticker": t}
        tb.add([E(CMP, w, "ticker", "raw"), E(CMP, w, "V1", "raw"), E(CMP, w, "V2", "raw"), E(CMP, w, "V3", "raw"), E(CMP, w, "V4", "raw"),
                E(CMP, w, "V5", "raw"), Cat("{} / {} / {}", E(CMP, w, "n_exp", "i"), E(CMP, w, "n_cheap", "i"), E(CMP, w, "n_avail", "i")),
                verdict_cell(t), Cat("{}–{}", E(CMP, w, "fair_low", "f2"), E(CMP, w, "fair_high", "f2")), width_cell(t),
                E(CMP, w, "price", "f2"), E(CMP, w, "over_mid", "sp0"), E(CMP, w, "borderline", "yn")])
    return tb


def user_now_cell(t):
    """10-02 价下用户结论（按 ±band 规则）仍成立所需的 F。"""
    w = {"ticker": t}
    u = val(CMP, w, "user_0928")
    px, band = cs(CMP, w, "price"), js(VAM, ["user_band"])
    hi = EK(ck("div1p", px, band), "f2")
    lo = EK(ck("div1m", px, band), "f2")
    if u == "高估":
        return Cat("F ≤ {}", hi)
    if u == "低估":
        return Cat("F ≥ {}", lo)
    return Cat("{} < F < {}", hi, lo)


def t_user():
    tb = Table("表 2.3", "与用户 2026-09-28 结论对照（F 为用户的基准合理价，范围按用户的规则由其判定反推；口径见下文）",
               ["代码", "用户 09-28", "09-25 收盘", f"{ASOF_S} 收盘", "期间涨跌", "用户判定隐含的 F（09-25 价）", f"{ASOF_S} 价下用户结论仍成立需",
                "本项合理价区间", "本项综合", "一致", "本项 V1–V5"])
    for t in EIGHTEEN:
        w = {"ticker": t}
        if val(CMP, w, "user_0928") == "无":
            continue
        tb.add([E(CMP, w, "ticker", "raw"), E(CMP, w, "user_0928", "raw"), E(CMP, w, "user_px_0925", "f2"), E(CMP, w, "price", "f2"),
                E(CMP, w, "px_chg_since_0925", "sp1"), E(CMP, w, "user_implied_F", "raw"), user_now_cell(t),
                Cat("{}–{}", E(CMP, w, "fair_low", "f2"), E(CMP, w, "fair_high", "f2")), verdict_cell(t),
                E(CMP, w, "verdict_vs_user", "raw"),
                Cat("{}、{}、{}、{}、{}", *[E(CMP, w, c, "raw") for c in ("V1", "V2", "V3", "V4", "V5")])])
    return tb


def lens_cause(t, k):
    """一只名字 V1–V4 的票与驱动它的输入（只写数据）。"""
    w = {"ticker": t}
    segs = []
    if val(LNS, w, "v1_verdict") == "无":
        segs.append(f"V1 无（样本 {pc(k + '.v1n', LNS, w, 'v1_evs_n', 'i')} 周，不足 {pc(k + '.v1min', LNS, w, 'v1_min_points', 'i')} 周）")
    else:
        segs.append(f"V1 {pc(k + '.v1', LNS, w, 'v1_verdict', 'raw')}（EV/Sales 分位 {pc(k + '.evsp', LNS, w, 'v1_evs_pct', 'f1')}，"
                    f"相对中位数 {pc(k + '.evsm', LNS, w, 'v1_evs_vs_median', 'sp0')}）")
    segs.append(f"V2 {pc(k + '.v2', LNS, w, 'v2_verdict', 'raw')}（残差 {pc(k + '.v2r', LNS, w, 'v2_resid', 'sf3')}；EV/NTM 营收 "
                f"{pc(k + '.evn', PRG, w, 'ev_ntm_sales_ifc', 'f1')} 倍，NTM 一致预期营收增速 {pc(k + '.gn', PRG, w, 'ntm_rev_growth', 'p1')}）")
    segs.append(f"V3 {pc(k + '.v3', LNS, w, 'v3_verdict', 'raw')}（g* {pc(k + '.gs', LNS, w, 'v3_g_star', 'p1')}，阈值 "
                f"{pj('vam.gabs', VAM, ['parameters', 'v3_g_abs'], 'p0')} 或 {pj('vam.gmul', VAM, ['parameters', 'v3_g_mult'], 'f1')} × 一致预期增速 "
                f"{pc(k + '.gc', LNS, w, 'v3_g_cons', 'p1')}；V3 不投便宜票）")
    segs.append(f"V4 {pc(k + '.v4', LNS, w, 'v4_verdict', 'raw')}（现价相对平均目标价 {pc(k + '.v4r', LNS, w, 'v4_vs_pt', 'sp1')}）")
    return "；".join(segs)


def price_move_clause(t, k):
    """按用户自己的 ±band 规则，09-25 到 10-02 的价格变化本身是否会改变用户的结论（只写数据推出的区间）。"""
    w = {"ticker": t}
    u = val(CMP, w, "user_0928")
    band = js(VAM, ["user_band"])
    p0, p1 = cs(CMP, w, "user_px_0925"), cs(CMP, w, "price")
    if u == "高估":
        a0, a1 = ck("div1p", p0, band), ck("div1p", p1, band)
        if spec_value(a1) < spec_value(a0):
            return (f"按用户自己的规则，F 在 {pk(k + '.f1', a1, 'f2')} 与 {pk(k + '.f0', a0, 'f2')} 之间时，09-25 价下为高估、{ASOF_S} 价下为合理："
                    "这一段分歧只来自期间的价格变化。")
        return f"按用户自己的规则，09-25 到 {ASOF_S} 的价格变化不会把高估变成合理（{ASOF_S} 价下所需的 F 上界不低于 09-25 价下的）。"
    if u == "低估":
        b0, b1 = ck("div1m", p0, band), ck("div1m", p1, band)
        if spec_value(b1) > spec_value(b0):
            return (f"按用户自己的规则，F 在 {pk(k + '.f0', b0, 'f2')} 与 {pk(k + '.f1', b1, 'f2')} 之间时，09-25 价下为低估、{ASOF_S} 价下为合理："
                    "这一段分歧只来自期间的价格变化。")
        return f"按用户自己的规则，09-25 到 {ASOF_S} 的价格变化不会把低估变成合理。"
    return ""


def blk_user():
    out = []
    out.append("- 口径不同：用户的结论按" + pt("cl.band", CLAUDE, "现价相对基准合理价 ±15%", ["2026-09-28"])
               + "，只看一个合理价；本项按规格 §2 的计票（V1–V4 各投一票，V5 辅助），合理价区间取 V2 与 V3 两点。两者一致的 "
               + f"{pc('n.match', CMP, {'verdict_vs_user': '一致'}, 'ticker', 'i', 'count')} 只（{pc('l.match', CMP, {'verdict_vs_user': '一致'}, 'ticker', 'raw', 'list')}），"
               + f"不一致的 {pc('n.mis', CMP, {'verdict_vs_user': '不一致'}, 'ticker', 'i', 'count')} 只。下面每只先写本项各票及其输入，再写价格变化本身的作用。")
    for r in rows(CMP, {"verdict_vs_user": "不一致"}, ["ticker"]):
        t = r["ticker"]
        w = {"ticker": t}
        k = f"us.{t}"
        tie = "（票数相抵，未定）" if is_tie(t) else ""
        s = (f"- {t}：用户为{pc(k + '.u', CMP, w, 'user_0928', 'raw')}，本项为{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}{tie}。"
             f"本项各票：{lens_cause(t, k)}。")
        s += (f"合理价区间 {pc(k + '.lo', CMP, w, 'fair_low', 'f2')}–{pc(k + '.hi', CMP, w, 'fair_high', 'f2')}（V2 同业隐含 "
              f"{pc(k + '.pv2', CMP, w, 'price_v2', 'f2')}，V3 一致预期 DCF {pc(k + '.pv3', CMP, w, 'price_v3_cons', 'f2')}）；"
              f"用户判定隐含 {pc(k + '.F', CMP, w, 'user_implied_F', 'raw')}；09-25 到 {ASOF_S} 股价 {pc(k + '.chg', CMP, w, 'px_chg_since_0925', 'sp1')}。")
        s += price_move_clause(t, k)
        out.append(s)
    return "\n".join(out)


def t_sens():
    tb = Table("表 2.5", "偏贵名字合理价区间的敏感性（报价口径，美元/股；中点偏离 = 现价 ÷ 区间中点 − 1）",
               ["代码", "主区间（中点偏离）", "V2 同业隐含", "只用截距的同业隐含", "V3 一致预期 DCF（半衰期 短 / 主 / 长）",
                "短半衰期的区间（中点偏离）", "长半衰期的区间（中点偏离）"])
    for t in sens_names():
        w = {"ticker": t}
        p2, px = cs(CMP, w, "price_v2"), cs(CMP, w, "price")
        cells = [E(CMP, w, "ticker", "raw"), Cat("{}–{}（{}）", E(CMP, w, "fair_low", "f2"), E(CMP, w, "fair_high", "f2"), E(CMP, w, "over_mid", "sp1")),
                 E(CMP, w, "price_v2", "f2"), EK(io_price(t), "f2"),
                 Cat("{} / {} / {}", *[EK(hl_price(t, h), "f2") for h in hls()])]
        for h in (hls()[0], hls()[-1]):
            d = hl_price(t, h)
            cells.append(Cat("{}–{}（{}）", EK(ck("min", p2, d), "f2"), EK(ck("max", p2, d), "f2"), EK(ck("divm1", px, ck("avg", p2, d)), "sp1")))
        tb.add(cells)
    return tb


def sens_names():
    return [t for t in EIGHTEEN if val(CMP, {"ticker": t}, "verdict") == "偏贵"]


def hl_price(t, h):
    return cs(RDS, {"ticker": t, "kind": "price_at_cons", "wacc_offset": 0.0, "g_terminal": json_value(VAM, ["parameters", "v3_gT"]),
                    "margin_mult": 1.0, "half_life": h}, "price_at_cons")


def io_price(t):
    """只用截距（29 只 ln(EV/NTM 营收) 的平均）的隐含价：(NTM 营收 × e^平均 − 非股权部分) ÷ 转股口径股数。"""
    w = {"ticker": t}
    ev = ck("mulexp", cs(PRG, w, "rev_ntm"), cs(PRG, {}, "y_ln_ev_ntm_sales", "mean"))
    nd = ck("sub", cs(SNAP, w, "ev_ifc"), cs(SNAP, w, "mktcap_ifc"))
    return ck("div", ck("sub", ev, nd), cs(SNAP, w, "shares_ifc"))


def blk_sens():
    out = []
    names = sens_names()
    if not names:
        return "本期没有偏贵的名字。"
    g = json_value(VAM, ["parameters", "v3_grid_half_life"])
    out.append("- 半衰期 短 / 主 / 长 分别为 " + " / ".join(pj(f"vam.hlg{j}", VAM, ["parameters", "v3_grid_half_life", j], "f1") for j in range(len(g)))
               + " 年（估值运行清单的 `v3_grid_half_life`；主设定为 " + pj("vam.hl", VAM, ["parameters", "v3_fade_half_life"], "f0") + " 年），其余假设不变。"
               "只用截距的同业隐含价 = (NTM 营收 × e 的同业 ln(EV/NTM 营收) 平均值次方 − EV 中的非股权部分) ÷ 转股口径股数。")
    hi_v2 = [t for t in names if hi_label(t) == "，即 V2 同业隐含价"]
    if hi_v2:
        out.append(f"- 合理价上沿就是 V2 同业隐含价的：{lst('', hi_v2)}。表 0.1、§4 的“K + p 相对合理价上沿”因此是相对 V2 同业隐含价；"
                   "V2 的解释力见 §2.1（调整 R² 与系数）。只用截距的隐含价是“按同业平均倍数”的对照。")
    flip = []
    for t in names:
        w = {"ticker": t}
        base = float(val(CMP, w, "over_mid"))
        for j in (0, len(hls()) - 1):
            h = hls()[j]
            d = hl_price(t, h)
            g = spec_value(ck("divm1", cs(CMP, w, "price"), ck("avg", cs(CMP, w, "price_v2"), d)))
            if (g > 0) != (base > 0):
                flip.append((t, j))
    if flip:
        out.append("- 中点偏离随衰减假设变号的：" + "；".join(f"{t}（半衰期 {pj(f'vam.hlg{j}', VAM, ['parameters', 'v3_grid_half_life', j], 'f1')} 年）" for t, j in flip)
                   + "。其高估幅度取决于衰减假设；综合判定本身是计票，不随区间变（§2.1）。")
    return "\n".join(out)


def hls():
    return [float(x) for x in json_value(VAM, ["parameters", "v3_grid_half_life"])]


# ============================================================== §2.7 估值复核（research/cc14/sell/recheck/；plan 的 recheck_names、recheck_rules、recheck_conditional、tier_review）
RC_OVER = ("fam_peer_over", "fam_analyst_over", "fam_mktdcf_over", "fam_hist_over")
TIERS_ZH = ("近档", "中档", "远档")
COND = "条件方案（未采用）"
V4_LEVELS = ("mean", "median", "le183", "none")
V4_WORD = {"mean": "平均目标价", "median": "目标价中位数", "none": "不计 V4"}


def rc_fam_over(t, op):
    """四个计入家族的高估幅度的最小或最大值（calc 嵌套）。"""
    w = {"ticker": t}
    a, b, c, d = (cs(RCK, w, x) for x in RC_OVER)
    return ck(op, ck(op, a, b), ck(op, c, d))


def cond_names():
    """有条件方案的复核名字（复核结论不是偏贵、有持股、本期不卖；recheck_conditional.csv 中 basis 为条件方案的行序）。"""
    return list(dict.fromkeys(r["ticker"] for r in rows(RCC, {"basis": "条件方案", "status": COND}, ["ticker"])))


def defer_legs(t):
    """推迟开仓名字的参考腿所在的档（recheck_conditional.csv）。"""
    return [r["tier"] for r in rows(RCC, {"ticker": t, "status": RCC_DEFER}, ["tier"])]


def CW(t, tier=None):
    """recheck_conditional.csv 的筛选：名字级的列各行相同，取近档一行。"""
    return {"ticker": t, "tier": tier or TIERS_ZH[0]}


def cond_legs(t):
    return [r["tier"] for r in rows(RCC, {"ticker": t, "status": COND}, ["tier"])]


def v4_word(code):
    return pt("v4.183", RCMD, "183 天内目标价", ["V4 读法"]) if code == "le183" else V4_WORD[code]


def v4_text(kp):
    """V1、V2 改法改变哪些名字随 V4 的读法而变（recheck_v4_flips.csv；相对同一 V4 读法下的原规则）。"""
    allv = list(dict.fromkeys(r["variant"] for r in rows(RV4, {}, ["variant"])))
    base = list(dict.fromkeys(r["variant"] for r in rows(RV4, {"V1": "both", "V2": "base"}, ["variant"])))
    groups = {}
    for v in [x for x in allv if x not in base]:
        pat = tuple(tuple((r["ticker"], r["base_same_v4"], r["verdict"])
                          for r in rows(RV4, {"v4_level": lv, "variant": v, "changed_vs_same_v4": True}, ["ticker", "base_same_v4", "verdict"]))
                    for lv in V4_LEVELS)
        groups.setdefault(pat, []).append(v)
    segs = []
    for pat, vs in groups.items():
        labs = "、".join(f"“{pc(f'{kp}.v4v.{allv.index(v)}', RV4, {'variant': v}, 'variant', 'raw', 'list')}”" for v in vs)
        by = {}
        for lv, ch in zip(V4_LEVELS, pat):
            by.setdefault(ch, []).append(lv)
        parts = []
        for ch, lvs in by.items():
            lt = "、".join(v4_word(x) for x in lvs)
            when = "V4 无论怎么读都" if len(lvs) == len(V4_LEVELS) else f"V4 读作{lt}{' ' if lt[-1].isascii() else ''}时"
            parts.append(when + ("改变 " + "、".join(f"{t}（{a}→{b}）" for t, a, b in ch) if ch else "不改变任何名字"))
        segs.append(labs + "：" + "；".join(parts))
    return ("这些改法改变哪些名字取决于 V4 怎么读（`research/cc14/sell/recheck/recheck_v4_flips.csv`，与同一 V4 读法下的原规则比较）："
            + "。".join(segs) + "。")


def t_rck():
    tb = Table("表 2.6", "估值复核的结论（research/cc14/sell/recheck/recheck.csv；合理价为四个家族合理价的中位数，区间为家族最低至最高，美元/股）",
               ["代码", "现价", "复核结论（稳健性）", "复核合理价区间（中点）", "现价 ÷ 中点 − 1", "稳健性网格：判高估格数 / 格数（范围）",
                f"{ASOF_S} 原判定（五项）", "原判定的性质", "本期"])
    for t in rc_tickers():
        w = {"ticker": t}
        if t in sell_names():
            act = Cat(f"卖（{RC_SRC}）：" + "、".join("{} × {}/{}" for _ in legs(t)),
                      *[e for c in legs(t) for e in (E(REC, W(t, c), "contract", "raw"), E(REC, W(t, c), "contracts_20", "i"), E(REC, W(t, c), "contracts_30", "i"))])
        elif t in defer_names():
            act = Cat("{}（{} 起；参考腿见表 2.8）", E(REC, adopted({"ticker": t}), "status", "raw"), E(REC, adopted({"ticker": t}), "first_open", "raw"))
        elif t in cond_names():
            act = Cat("{}；认定偏贵时见表 2.8", E(REC, adopted({"ticker": t}), "status", "raw"))
        else:
            act = Cat("{}", E(REC, adopted({"ticker": t}), "status", "raw"))
        tb.add([E(RCK, w, "ticker", "raw"), E(RCK, w, "price", "f2"), Cat("{}（{}）", E(RCK, w, "verdict", "raw"), E(RCK, w, "grid_stability", "raw")),
                Cat("{}–{}（{}）", E(RCK, w, "fair_low", "f2"), E(RCK, w, "fair_high", "f2"), E(RCK, w, "fair_mid", "f2")),
                E(RCK, w, "over_pct", "sp1"),
                Cat("{} / {}（{} 至 {}）", E(RCK, w, "band_n_overvalued", "i"), E(RCK, w, "band_n_aggregations", "i"),
                    E(RCK, w, "band_over_min", "sp0"), E(RCK, w, "band_over_max", "sp0")),
                Cat("{}（{}）", E(CMP, w, "verdict", "raw"), E(RCK, w, "spec_orig_lenses", "raw")), E(RCK, w, "earlier_verdict_cause", "raw"), act])
    return tb


def t_rck_fam():
    tb = Table("表 2.7", "复核的家族合理价（格内为合理价，括号内为现价相对合理价的高低；前四个家族计入中位数，CAPM 绝对 DCF 只进稳健性网格）",
               ["代码", "同业相对", "分析师目标价", "市场同口径 DCF（家族内范围：熊至牛）", "本股历史倍数", "CAPM 绝对 DCF（只进网格）"])
    for t in rc_tickers():
        w = {"ticker": t}
        tb.add([E(RCK, w, "ticker", "raw"),
                Cat("{}（{}）", E(RCK, w, "fam_peer_fair", "f2"), E(RCK, w, "fam_peer_over", "sp0")),
                Cat("{}（{}）", E(RCK, w, "fam_analyst_fair", "f2"), E(RCK, w, "fam_analyst_over", "sp0")),
                Cat("{}（{}；{} 至 {}）", E(RCK, w, "fam_mktdcf_fair", "f2"), E(RCK, w, "fam_mktdcf_over", "sp0"), E(RCK, w, "fam_mktdcf_min", "f2"), E(RCK, w, "fam_mktdcf_max", "f2")),
                Cat("{}（{}）", E(RCK, w, "fam_hist_fair", "f2"), E(RCK, w, "fam_hist_over", "sp0")),
                Cat("{}（{}）", E(RCK, w, "capm_dcf_method_fair", "f2"), E(RCK, w, "capm_dcf_method_over", "sp0"))])
    return tb


def rcc_names():
    """recheck_conditional.csv 中有推算腿的名字：推迟开仓的在前，条件方案在后（只决定行序）。"""
    return [t for t in defer_names() if t in [r["ticker"] for r in rows(RCC, {}, ["ticker"])]] + cond_names()


def t_rcc():
    tb = Table("表 2.8", "复核名字从可开仓日起的推算腿：推迟开仓名字的参考腿与复核仍判合理名字的条件方案（research/cc14/sell/plan/recheck_conditional.csv；"
               f"按 {ASOF_S} 曲面与收盘价推算，剩余期限从可开仓日起算）",
               ["名字与档", "用途", "合约", f"Δ（可开仓日推算 / {ASOF_S}）", "IV（推算，剔除财报）", "OI", "价差占 mid（推算）", "mid / bid（推算，美元）",
                "K + bid 相对锚", "张数（下限 / 上限）", "备注"])
    for t in rcc_names():
        for tier in [r["tier"] for r in rows(RCC, {"ticker": t}, ["tier"])]:
            w = CW(t, tier)
            lab = Cat("{} {}", E(RCC, w, "ticker", "raw"), E(RCC, w, "tier", "raw"))
            use = E(RCC, w, "basis", "raw")
            if str(val(RCC, w, "status")) not in (COND, RCC_DEFER):
                tb.add([lab, use, Cat("无（{}）", E(RCC, w, "reason", "raw")), "", "", "", "", "", "", "", ""])
                continue
            note = Cat("{}", E(RCC, w, "pick_notes", "raw")) if has(RCC, w, "pick_notes") else ""
            tb.add([lab, use, E(RCC, w, "contract", "raw"), Cat("{} / {}", E(RCC, w, "delta_open", "f2"), E(RCC, w, "delta_asof", "f2")),
                    E(RCC, w, "sigma_open", "p1"), E(RCC, w, "oi", "i"), E(RCC, w, "spread_pct_open", "p0"),
                    Cat("{} / {}", E(RCC, w, "mid_open", "f2"), E(RCC, w, "bid_open", "f2")), E(RCC, w, "eff_vs_anchor", "sp1"),
                    Cat("{} / {}", E(RCC, w, "contracts_20", "i"), E(RCC, w, "contracts_30", "i")), note])
    return tb


def rc_rules_text(kp):
    """建议的规则改动（改变的名字相同的合在一起）、可辩护未建议的、V4 读法的影响、用户口径的中点（取自 recheck_rules.csv 与 recheck_v4_flips.csv）。"""
    keys = [r["key"] for r in rows(RCR, {}, ["key"])]
    rec_keys = [x for x in keys if str(val(RCR, {"key": x}, "status")) == "建议" and x != "band_fam3"]
    other = [x for x in keys if str(val(RCR, {"key": x}, "status")) != "建议"]
    groups = {}
    for x in rec_keys:
        groups.setdefault(str(val(RCR, {"key": x}, "changes")), []).append(x)
    segs = []
    for _, ks in groups.items():
        x0 = ks[0]
        labs = "；".join(f"“{pc(f'{kp}.{x}.lab', RCR, {'key': x}, 'label', 'raw')}”" for x in ks)
        if int(val(RCR, {"key": x0}, "n_changed")) == 0:
            segs.append(labs + ("：采用其中任一种" if len(ks) > 1 else "：采用") + "，在 V4 按平均目标价（原规则）时都不改变任何名字")
            continue
        segs.append(labs + ("：采用其中任一种" if len(ks) > 1 else "：采用") + "，在 V4 按平均目标价（原规则）时都只改变 "
                    f"{pc(f'{kp}.{x0}.n', RCR, {'key': x0}, 'n_changed', 'i')} 只，{pc(f'{kp}.{x0}.ch', RCR, {'key': x0}, 'changes', 'raw')}")
    s = "建议的：" + "。".join(segs) + "。"
    if other:
        s += "可辩护但未建议的：" + "；".join(f"“{pc(f'{kp}.{x}.lab', RCR, {'key': x}, 'label', 'raw')}”改变 {pc(f'{kp}.{x}.n', RCR, {'key': x}, 'n_changed', 'i')} 只，"
                                      f"{pc(f'{kp}.{x}.ch', RCR, {'key': x}, 'changes', 'raw')}" for x in other) + "。"
    s += v4_text(kp)
    w = {"key": "band_fam3"}
    s += (f"另一项建议是用户口径的中点：“{pc(f'{kp}.band.lab', RCR, w, 'label', 'raw')}”，用户口径的标签改变 {pc(f'{kp}.band.n', RCR, w, 'n_changed', 'i')} 只，"
          f"{pc(f'{kp}.band.ch', RCR, w, 'changes', 'raw')}（原中点下判高估 {pc('rcr.nob', RCR, w, 'n_orig_band_over', 'i')} 只，改后 "
          f"{pc('rcr.nfb', RCR, w, 'n_fam3_band_over', 'i')} 只：{pc('rcr.fol', RCR, w, 'fam3_over_list', 'raw')}；其中本项综合不是偏贵的只有 "
          f"{pc('rcr.fon', RCR, w, 'fam3_over_not_sold_spec', 'raw')}）。")
    return s


def rc_rule_seg(key, k):
    w = {"key": key}
    return (f"{pc(k + '.lab', RCR, w, 'label', 'raw')}（{pc(k + '.st', RCR, w, 'status', 'raw')}）：改变 {pc(k + '.n', RCR, w, 'n_changed', 'i')} 只，"
            f"{pc(k + '.ch', RCR, w, 'changes', 'raw')}")


def form_liquidity(t, k):
    """复核后偏贵名字的流动性限制（§0.1、§0.4、§2.7 共用；recommendations、recheck_names、stress）。"""
    w0 = W(t, legs(t)[0])
    wn = {"ticker": t}
    wl = {"ticker": t, "contract": "名字合计", "level": "下限"}
    nl = pc(f"cd.{t}.nl", REC, {"scenario": ADOPT, "ticker": t, "status": "推荐"}, "contract", "i", "count")
    lg = "、".join(f"{pc(f'rec.ct.{c}', REC, W(t, c), 'contract', 'raw')}（{pc(f'{k}.tier.{c}', REC, W(t, c), 'tier', 'raw')}；"
                   f"OI {pc(f'{k}.oi.{c}', REC, W(t, c), 'oi', 'i')}，{ASOF_S} 成交量 {pc(f'{k}.vol.{c}', REC, W(t, c), 'volume', 'i')}，"
                   f"价差为 mid 的 {pc(f'{k}.sp.{c}', REC, W(t, c), 'spread_pct', 'p0')}）" for c in legs(t))
    return (f"{ASOF_S} 链上窗口内只有 {pc(f'rcn.{t}.we', RCN, wn, 'window_expiries', 'raw')}一个到期，三档中只有 {nl} 档有可用行权价：{lg}；"
            f"按 ⌊{pj('plm.cap', PLM, ['params', 'cap_frac'], 'p0')}·OI⌋ 只能卖 {pc(f'sum.rc.{t}.c20', REC, w0, 'contracts_20', 'i')} / "
            f"{pc(f'sum.rc.{t}.c30', REC, w0, 'contracts_30', 'i')} 张，覆盖 {pc('rck.cov.' + t, STR, wl, 'cover', 'p1')}"
            f"（覆盖区间 {pj('plm.cvlo', PLM, ['params', 'cover_band', 0], 'p0')} 至 {pj('plm.cvhi', PLM, ['params', 'cover_band', 1], 'p0')} 要 "
            f"{pc(f'{k}.n20', REC, w0, 'n20_total', 'i')} / {pc(f'{k}.n30', REC, w0, 'n30_total', 'i')} 张，缺口 "
            f"{pc(f'cd.{t}.g20', REC, w0, 'gap20_name', 'i')} / {pc(f'cd.{t}.g30', REC, w0, 'gap30_name', 'i')} 张）")


def cond_brief(t, k):
    """条件方案的一句话（§0.1、§0.4 用）。"""
    w = CW(t)
    lg = "、".join(f"{pc(f'{k}.ct.{tr}', RCC, CW(t, tr), 'contract', 'raw')}（{tr}）" for tr in cond_legs(t))
    return (f"{pc(f'rcn.{t}.be', RCN, {'ticker': t}, 'block_event', 'raw')}当天及之前不开新仓，本期五个交易日都不会下单；最早 "
            f"{pc(f'{k}.fo', RCC, w, 'first_open', 'raw')} 起，{ASOF_S} 链上第一个可卖的到期是 {pc(f'{k}.ex', RCC, CW(t, cond_legs(t)[0]), 'expiry', 'raw')}"
            f"（DTE {pc(f'{k}.dte', RCC, CW(t, cond_legs(t)[0]), 'dte_open', 'i')}），按 {ASOF_S} 曲面推算为 {lg}，共 "
            f"{pc(f'{k}.c20', RCC, w, 'contracts_20_name', 'i')} / {pc(f'{k}.c30', RCC, w, 'contracts_30_name', 'i')} 张"
            f"（覆盖 {pc(f'{k}.cv20', RCC, w, 'cover20_name', 'p1')} / {pc(f'{k}.cv30', RCC, w, 'cover30_name', 'p1')}，表 2.8）")


RC_FAM_OVER = (("fam_peer_over", "同业相对", ".po"), ("fam_analyst_over", "分析师目标价", ".ao"),
               ("fam_mktdcf_over", "市场同口径 DCF", ".mo"), ("fam_hist_over", "本股历史倍数", ".ho"))


def fam_groups(t, k):
    """四个计入家族按用户口径分成判高估与在线以内两组（分组只决定写法，数字逐条登记）。"""
    w = {"ticker": t}
    B = band_val()
    seg = lambda c, lab, suf: f"{lab}（{pc(k + suf, RCK, w, c, 'sp0')}）"  # noqa: E731
    hi = [seg(c, lab, suf) for c, lab, suf in RC_FAM_OVER if float(val(RCK, w, c)) >= B]
    lo = [seg(c, lab, suf) for c, lab, suf in RC_FAM_OVER if float(val(RCK, w, c)) < B]
    return hi, lo


def rcc_tail(t):
    """推算腿的合计、推算口径与停止价（§2.7，表 2.8 之后；推迟开仓与条件方案共用前半）。"""
    wn = {"ticker": t}
    w = CW(t)
    lg = [r["tier"] for r in rows(RCC, {"ticker": t, "status": [COND, RCC_DEFER]}, ["tier"])]
    l0 = CW(t, lg[0]) if lg else w
    s = (f"{t}：合计 {pc(f'rcc.{t}.c20', RCC, w, 'contracts_20_name', 'i')} / {pc(f'rcc.{t}.c30', RCC, w, 'contracts_30_name', 'i')} 张"
         f"（覆盖 {pc(f'rcc.{t}.cv20', RCC, w, 'cover20_name', 'p1')} / {pc(f'rcc.{t}.cv30', RCC, w, 'cover30_name', 'p1')}，缺口 "
         f"{pc(f'rcc.{t}.g20', RCC, w, 'gap20_name', 'i')} / {pc(f'rcc.{t}.g30', RCC, w, 'gap30_name', 'i')} 张）；锚 = 复核合理价区间上沿 "
         f"{pc(f'rcc.{t}.anc', RCC, w, 'anchor', 'f2')}。推算口径：收盘价 {pc(f'rcc.{t}.S', RCC, w, 'price', 'f2')} 不变；IV 取 {ASOF_S} 曲面上该合约剔除财报后的扩散 IV，"
         f"按可开仓日到到期的 {pc(f'rcc.{t}.N', RCC, l0, 'N_open', 'i')} 个交易日折成总方差；远期扣除期间的已知除息（现值 {pc(f'rcc.{t}.dv', RCC, l0, 'div_pv_open', 'f2')}）；"
         f"bid = 推算 mid 减 {ASOF_S} 的半个价差。这些只是按 {ASOF_S} 数据的推算。")
    if t in defer_names():
        s += (f"停止价 {pc(f'rcc.{t}.sm', RCC, w, 'stop_main', 'f2')}（{pc(f'rcc.{t}.smb', RCC, w, 'stop_main_basis', 'raw')}），"
              "开仓日按当天现价与重跑后的复核结论再算。")
    else:
        s += (f"**停止价取决于你采用哪一种读法：** 相对主口径只改一处、判偏贵的 {pc(f'rcc.{t}.nro', RCC, w, 'n_readings_over', 'i')} 种读法下为 "
              f"{pc(f'rcc.{t}.slo', RCC, w, 'stop_lo', 'f2')}（{pc(f'rcc.{t}.slr', RCC, w, 'stop_lo_reading', 'raw')}，相对 {ASOF_S} 收盘 {pc(f'rcc.{t}.slv', RCC, w, 'stop_lo_vs_S', 'sp1')}）至 "
              f"{pc(f'rcc.{t}.shi', RCC, w, 'stop_hi', 'f2')}（{pc(f'rcc.{t}.shr', RCC, w, 'stop_hi_reading', 'raw')}，{pc(f'rcc.{t}.shv', RCC, w, 'stop_hi_vs_S', 'sp1')}）；"
              f"主口径下偏贵的门槛是 {pc(f'rcc.{t}.sm', RCC, w, 'stop_main', 'f2')}，高于 {ASOF_S} 收盘，即按主口径不卖。")
    s += (f"执行前提：{pc('earn.' + t, NXE, wn, 'next_date', 'date')} 财报届时已公布；财报与投资者日之后，按 P16 先重跑数据、期权、估值、复核与本计划，"
          "以重跑结果为准；届时新挂的到期另看。")
    return s


def blk_recheck():
    out = []
    n18 = pc("n.all", CMP, {}, "ticker", "i", "count")
    band = band_ph()
    B = band_val()
    t0 = rc_tickers()[0]
    w0 = {"ticker": t0}
    out.append("复核由另一组脚本完成（`src/cc14/sell/recheck/synthesis.py`，报告 `research/cc14/sell/recheck/RECHECK.md`），包括数据审计、倍数与聚焦同业、内在价值、"
               "规则检讨四份。合理价取四个家族（同业相对、分析师目标价、市场同口径 DCF、本股历史倍数）各自合理价的中位数，区间取家族之间的最低至最高；"
               f"现价 ÷ 中点 − 1 不低于 {band} 判偏贵（用户口径的高估）。市场同口径 DCF 的折现率取市场预期回报 {pc('rc.mer', RCK, w0, 'market_exp_ret', 'p2')}"
               f"（问的是只要求与{pt('rc.sp', RCMD, '标普 500', ['市场预期回报', '相同'])} 相同的回报时值多少），增长路径取“{pc('rc.path', RCK, w0, 'mktdcf_path', 'raw')}”，"
               f"现金流按{pc('rc.cfb', RCK, w0, 'mktdcf_cf_basis', 'raw')}。CAPM 绝对 DCF 按用户口径在 {n18} 只中判高估 "
               f"{pc('fvf.dcf', FVF, {'绝对 DCF_over_median': {'ge': B}}, 'ticker', 'i', 'count')} 只；复核不再以“区分不了名字”为由排除任何家族，CAPM 版放进稳健性网格"
               "（加入、替换 DCF 家族各一种组合）。稳健性网格对两只相同："
               f"{pc('rc.gfs', RCK, w0, 'grid_famsets_n', 'i')} 种家族组合 × 市场同口径 DCF 的 {pc('rc.gmd', RCK, w0, 'grid_mktdcf_n', 'i')} 种口径（增长路径 × 现金流），"
               f"共 {pc('rc.gn', RCK, w0, 'band_n_aggregations', 'i')} 格；与主口径同判定的格子 {pt('rc.rob', RCMD, '≥ 80%', ['稳健的标准'])} 记为稳健。")
    out.append("")
    out.append(table("t_rck", t_rck))
    out.append("")
    out.append(table("t_rck_fam", t_rck_fam))
    out.append("")
    for t in rc_tickers():
        w = {"ticker": t}
        k = f"rck.{t}"
        v = str(val(RCK, w, "verdict"))
        stable = str(val(RCK, w, "grid_stability")) == "稳健"
        head = (f"- **{t}：复核{pc(k + '.v', RCK, w, 'verdict', 'raw')}（{pc(k + '.st', RCK, w, 'grid_stability', 'raw')}；原判定{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}，"
                f"性质为{pc(k + '.cause', RCK, w, 'earlier_verdict_cause', 'raw')}）。** ")
        grid = (f"网格 {pc(k + '.ua', RCK, w, 'band_n_aggregations', 'i')} 格中 {pc(k + '.uo', RCK, w, 'band_n_overvalued', 'i')} 格判高估"
                f"（{pc(k + '.umin', RCK, w, 'band_over_min', 'sp0')} 至 {pc(k + '.umax', RCK, w, 'band_over_max', 'sp0')}），与主口径同判定的占 "
                f"{pc(k + '.gs', RCK, w, 'grid_share_same_as_main', 'p0')}")
        if v == "偏贵" and stable:
            s = (head + f"中点 {pc(k + '.mid', RCK, w, 'fair_mid', 'f2')}，现价高出 {pc(k + '.op', RCK, w, 'over_pct', 'p1')}；" + grid + "，方向不依赖用哪些家族与口径，幅度不确定。"
                 + ((f"四个家族中只有分析师目标价不判高估（{pc(k + '.ao', RCK, w, 'fam_analyst_over', 'sp0')}；该家族在 {n18} 只中按用户口径判高估 "
                     f"{pc('fvf.an', FVF, {'分析师目标价_over_median': {'ge': B}}, 'ticker', 'i', 'count')} 只）")
                    if [x for x in RC_FAM_OVER if float(val(RCK, w, x[0])) < B] == [RC_FAM_OVER[1]]
                    else (f"四个家族中不判高估的：{'、'.join(fam_groups(t, k)[1])}" if fam_groups(t, k)[1] else "四个家族都判高估")) + "。"
                 f"数据审计对账 {pc(k + '.an', RCK, w, 'audit_n_items', 'i')} 项，代回五项后改变的判定 {pc(k + '.al', RCK, w, 'audit_lens_changed', 'i')} 项，原判定不是数据错误。")
            if str(val(RCK, w, "earlier_verdict_cause")) == "规则选择":
                s += ("原判定落在合理一侧，靠规格没有写定的两处读法：V1 把 EV/Sales 与 P/E 按“两项都满足”合成（"
                      f"EV/Sales {pc(k + '.evs', V1R, w, 'evs_pct', 'f1')} 分位、P/E {pc(k + '.pe', V1R, w, 'pe_pct', 'f1')} 分位，两项平均 {pc(k + '.avg', V1R, w, 'avg_pct', 'f1')} 分位）；"
                      f"V2 用 {pc('v2i.n', V2I, {'spec': 'base_gm'}, 'n', 'i')} 只回归，调整 R² {pc('v2i.r2', V2I, {'spec': 'base_gm'}, 'adj_r2', 'f3')}，"
                      f"毛利率系数 {pc('v2i.gm', V2I, {'spec': 'base_gm'}, 'coef_gross_margin_ttm', 'sf2')}（p = {pc('v2i.gmp', V2I, {'spec': 'base_gm'}, 'p_gross_margin_ttm', 'f2')}），"
                      f"同行业组内回归（{pc(k + '.gn', GRC, w, 'grp_reg_n', 'i')} 只）调整 R² {pc(k + '.gr2', GRC, w, 'grp_reg_adj_r2', 'f3')}。")
            s += (f"规则检讨的 {pc(k + '.fn', RCK, w, 'method_factorial_n', 'i')} 种可辩护组合中 {pc(k + '.fe', RCK, w, 'method_factorial_n_exp', 'i')} 种判偏贵。"
                  f"本股历史倍数：EV/Sales 十年 {pc(k + '.h10', RCK, w, 'mult_evs_pct10y', 'f0')} 分位，TTM 调整后 EPS 相对此前最高 {pc(k + '.eps', RCK, w, 'mult_eps_ttm_vs_prior_peak', 'sp0')}"
                  + ("，高倍数建立在创纪录的盈利上，不是低谷盈利抬高倍数。" if float(val(RCK, w, "mult_eps_ttm_vs_prior_peak")) > 0 else "，盈利仍低于此前最高。"))
            out.append(s)
            continue
        hi, lo = fam_groups(t, k)
        side = "高于" if float(val(RCK, w, "over_pct")) >= B else "低于"
        s = (head + f"主口径中点 {pc(k + '.mid', RCK, w, 'fair_mid', 'f2')}，现价高出 {pc(k + '.op', RCK, w, 'over_pct', 'p1')}，{side} {band} 线 "
             f"{pc(k + '.dpp', RCK, w, 'dist_to_band_pp', 'f1')} 个百分点；" + grid + "。")
        if hi and lo:
            s += (f"四个家族分成两组：判高估的是{'与'.join(hi) if len(hi) == 2 else '、'.join(hi)}，在 {band} 以内的是{'与'.join(lo) if len(lo) == 2 else '、'.join(lo)}"
                  "，中位数落在两组之间，所以离线很近。")
        s += (f"本股历史倍数 EV/Sales 十年 {pc(k + '.h10', RCK, w, 'mult_evs_pct10y', 'f0')} 分位。"
              f"规则检讨的 {pc(k + '.fn', RCK, w, 'method_factorial_n', 'i')} 种可辩护组合中判偏贵 {pc(k + '.fe', RCK, w, 'method_factorial_n_exp', 'i')} 种；"
              f"数据审计对账 {pc(k + '.an', RCK, w, 'audit_n_items', 'i')} 项，改变的判定 {pc(k + '.al', RCK, w, 'audit_lens_changed', 'i')} 项。")
        prev = float(load_json(VAM)["user_band"])
        o = float(val(RCK, w, "over_pct"))
        v_prev = "偏贵" if o >= prev else ("偏便宜" if o <= -prev else "合理")
        if v_prev != v:                       # 口径改动前后结论不同：一句历史说明（数字取自估值运行清单与 recheck.csv）
            s += (f"按此前的 ±{pj('vam.ub', VAM, ['user_band'], 'p0')} 口径，{t} 为{v_prev}（{pc(f'sum.rc.{t}.o', RCK, w, 'over_pct', 'sp1')}，"
                  f"{'低于' if o < prev else '高于'} {pj('vam.ub', VAM, ['user_band'], 'p0')}）；用户 2026-10-04 把口径改为 ±{band}，{t} 现为{pc(k + '.v', RCK, w, 'verdict', 'raw')}。")
        out.append(s)
        cp = (f"网格外还有一条：业务最接近、NTM 营收增速相同的 {pc(k + '.cp', RCK, w, 'closest_peer', 'raw')}，按其 NTM P/E 定价现价高出 "
              f"{pc(k + '.cpe', RCK, w, 'closest_pe_ntm_prem', 'sp0')}，倍数复核的总标签为“{pc(k + '.mvf', RCK, w, 'mult_verdict_full', 'raw')}”；"
              "复核把它记为支持偏贵的独立证据，但只有一家、上市不足一年，没有放进同业家族。" if has(RCK, w, "closest_peer") else "")
        choice = ("主口径的四项选择（四个家族全保留、折现率取市场回报、增长路径最接近解出市场回报的假设、现金流含熊市情景）是看过试算数字之后定的，"
                  "没有预先登记；这一版的口径修订都使它更贵，不是朝原结论挑口径。")
        if v == "偏贵":
            out.append(f"- **哪些读法使 {t} 不再偏贵（`research/cc14/sell/recheck/recheck_grid.csv`）。** 相对主口径只改一处时判合理的："
                       f"{pc(k + '.rfa', RCK, w, 'readings_fair', 'raw')}；判偏贵的：{pc(k + '.rov', RCK, w, 'readings_overvalued', 'raw')}。"
                       + cp + "复核采用主口径并记偏贵。" + choice + "所以它是边缘的偏贵，不宜当作明确偏贵；停止价按主口径（§0.1）。")
        else:
            nro = (f" {pc(f'rcc.{t}.nro', RCC, CW(t), 'n_readings_over', 'i')} 种" if t in cond_names() else "")
            out.append(f"- **哪些读法使 {t} 偏贵（`research/cc14/sell/recheck/recheck_grid.csv`）。** 相对主口径只改一处时判偏贵的{nro}："
                       f"{pc(k + '.rov', RCK, w, 'readings_overvalued', 'raw')}；判合理的：{pc(k + '.rfa', RCK, w, 'readings_fair', 'raw')}。"
                       + cp + "复核采用主口径并记合理。" + choice + "所以它是边缘的合理，不宜当作明确不贵。")
    # 与原判定、与你的判断对照
    rk = rc_tickers()
    seg = "、".join(f"{t} {pc('cmp.om.' + t, CMP, {'ticker': t}, 'over_mid', 'sp0')}" for t in rk)
    hi_n = pc("rcr.nob", RCR, {"key": "band_fam3"}, "n_orig_band_over", "i")
    yours = []
    for t in rk:
        w = {"ticker": t}
        if str(val(RCK, w, "verdict")) == "偏贵":
            yours.append(f"{t} 成立（网格中{pc(f'rck.{t}.st', RCK, w, 'grid_stability', 'raw')}）")
        else:
            yours.append(f"{t} 在主口径下不成立（{pc(f'sum.rc.{t}.o', RCK, w, 'over_pct', 'sp1')}），在上一条列出的读法下成立，属于边缘")
    out.append(f"- **与原判定、与你的判断对照。** {ASOF_S} 原判定两只都是合理（表 2.1）。原判定表里其实已有“高估”：现价相对原合理价区间中点 {seg}（表 0.3），"
               f"那个中点是 V2 同业隐含价与 V3 一致预期 DCF 价的中点，按用户口径在 {n18} 只中判高估 {hi_n} 只，区分度低，可能是“两只也偏贵”这一印象的来源。"
               "你的判断：" + "；".join(yours) + "。")
    # 复核后偏贵、有推荐合约的名字怎么卖
    for t in rc_names():
        wn = {"ticker": t}
        k = f"rcn.{t}"
        out.append(f"- **{t} 怎么卖（§4、表 0.1、表 0.2）。** 按{RC_SRC}加入卖出名单，规则与其他卖出名字相同，只把合理价换成复核的："
                   f"K 的锚取复核合理价区间上沿 {pc(k + '.hi', RCK, wn, 'fair_high', 'f2')}{hi_label(t)}；"
                   f"停止价 {stop_seg(t, f'cd.{t}', name=False)}，按复核口径（中点上浮 {band}），家族合理价不随现价变。"
                   f"链上：{ASOF_S} 链上到期 {pc(k + '.ne', RCN, wn, 'n_expiries', 'i')} 个，标准月度 {pc(k + '.nm', RCN, wn, 'n_monthly', 'i')} 个、周度 {pc(k + '.nw', RCN, wn, 'n_weekly', 'i')} 个；"
                   f"窗口内 {pc(k + '.wc', RCN, wn, 'window_cross', 'raw')}财报（{pc('earn.' + t, NXE, wn, 'next_date', 'date')}，{pc('earnst.' + t, NXE, wn, 'status', 'est')}），"
                   f"窗口内 K ≥ S 的 call OI 合计 {pc(k + '.oi', RCN, wn, 'oi_window', 'i')}。流动性的限制：{form_liquidity(t, k)}。"
                   f"{tier_gap_sentence(t, k)}已排定活动：{pc(k + '.ev', RCN, wn, 'events', 'raw')}"
                   + (f"；{pc('mgt.er.' + t, MGT, wn, 'event_rule', 'raw')}" if has(MGT, wn, "event_rule") else "") + "。"
                   "是否下这一单请你决定（§0.4）。")
    # 推迟开仓的复核名字：参考腿
    rcc_out = []
    for t in [x for x in defer_names() if x in rk]:
        wn = {"ticker": t}
        k = f"rcn.{t}"
        wr = adopted({"ticker": t, "status": DEFER})
        lg = [r["tier"] for r in rows(RCC, {"ticker": t, "status": RCC_DEFER}, ["tier"])]
        cross = any(_truth(val(RCC, CW(t, tr), "cross_open")) for tr in lg)
        out.append(f"- **{t} 怎么卖（推迟开仓，§4.{card_names().index(t) + 1}、表 2.8）。** 按{RC_SRC}加入卖出名单，规则与其他卖出名字相同，只把合理价换成复核的："
                   f"K 的锚取复核合理价区间上沿 {pc(k + '.hi', RCK, wn, 'fair_high', 'f2')}{hi_label(t)}；停止价 {stop_seg(t, f'cd.{t}', name=False)}，"
                   f"按复核口径（中点上浮 {band}）。已排定 {pc(k + '.be', RCN, wn, 'block_event', 'raw')}；按 P16 当天及之前不开新仓。"
                   f"{ASOF_S} 窗口内只有 {pc(k + '.we', RCN, wn, 'window_expiries', 'raw')}，{pc(k + '.wc', RCN, wn, 'window_cross', 'raw')}财报"
                   f"（{pc('earn.' + t, NXE, wn, 'next_date', 'date')}，{pc('earnst.' + t, NXE, wn, 'status', 'est')}，{pc(k + '.tm', RCN, wn, 'earnings_timing', 'raw')}）；"
                   f"其顺延截止日 {pc(f'cd.{t}.dcu', REC, wr, 'carry_until', 'raw')} 早于活动后第一个交易日 {pc(f'cd.{t}.dfo', REC, wr, 'first_open', 'raw')}，"
                   f"所以 {ASOF_S} 窗口没有可下单的交易日，本期不挂单，不进表 0.1、表 0.2、压力与价格表。"
                   f"{pc(f'cd.{t}.dfo', REC, wr, 'first_open', 'raw')} 起，{ASOF_S} 链上窗口内的到期是 {pc(k + '.wa', RCN, wn, 'window_after_block', 'raw')}；"
                   + ("所选参考腿跨财报。" if cross else
                      f"所选参考腿不跨已知财报（{pc('earn.' + t, NXE, wn, 'next_date', 'date')} 在活动日之前；其后一次 {pc(f'rcc.{t}.nea', RCC, CW(t), 'next_earnings_after', 'raw')}，"
                      f"{pc(f'rcc.{t}.neb', RCC, CW(t), 'next_earnings_after_basis', 'raw')}，在到期之后）。")
                   + "按同一选约规则、复核合理价区间上沿作锚，推算的参考腿见表 2.8。")
        rcc_out.append(t)
    # 复核仍判合理的名字：认定偏贵时的条件方案
    for t in cond_names():
        wn = {"ticker": t}
        k = f"rcn.{t}"
        w = CW(t)
        out.append(f"- **{t} 的条件方案（未采用；只在你认定 {t} 偏贵时用）。** 已排定 {pc(k + '.be', RCN, wn, 'block_event', 'raw')}；按规则 P16，当天及之前不开新仓。"
                   f"{ASOF_S} 窗口内只有 {pc(k + '.we', RCN, wn, 'window_expiries', 'raw')}（{pc(k + '.wc', RCN, wn, 'window_cross', 'raw')}财报："
                   f"{pc('earn.' + t, NXE, wn, 'next_date', 'date')}，{pc('earnst.' + t, NXE, wn, 'status', 'est')}，{pc(k + '.tm', RCN, wn, 'earnings_timing', 'raw')}），"
                   f"活动日早于这个到期，所以本期五个交易日全部暂停。活动后第一个交易日 {pc(f'rcc.{t}.fo', RCC, w, 'first_open', 'raw')} 起，{ASOF_S} 链上窗口内的到期是 "
                   f"{pc(k + '.wa', RCN, wn, 'window_after_block', 'raw')}；它不跨已知财报（{pc('earn.' + t, NXE, wn, 'next_date', 'date')} 在活动日之前；"
                   f"其后一次 {pc(f'rcc.{t}.nea', RCC, w, 'next_earnings_after', 'raw')}，{pc(f'rcc.{t}.neb', RCC, w, 'next_earnings_after_basis', 'raw')}，在到期之后）。"
                   "按同一选约规则、复核合理价区间上沿作锚，得到表 2.8。")
        rcc_out.append(t)
    if rcc_out:
        out.append("")
        out.append(table("t_rcc", t_rcc))
        out.append("")
        for t in rcc_out:
            out.append("- " + rcc_tail(t))
    # 规则改动
    out.append("- **复核建议的规则改动（须你决定，§0.4）。** 采用后对全部名字一并生效；本文没有据此改动任何名字的结论，"
               + (f"{lst('', rc_sold())} 是按复核的家族合理价加入的。" if rc_sold() else "")
               + rc_rules_text("rcr"))
    # 不确定性
    segs = []
    for t in rc_tickers():
        segs.append(f"{t} 四个家族从 {pk('rc.famlo.' + t, rc_fam_over(t, 'min'), 'sp0')} 到 {pk('rc.famhi.' + t, rc_fam_over(t, 'max'), 'sp0')}")
    tail = []
    for t in rc_tickers():
        w = {"ticker": t}
        if str(val(RCK, w, "verdict")) == "偏贵" and str(val(RCK, w, "grid_stability")) == "稳健":
            tail.append(f"{t} 偏贵的方向确定、幅度不确定")
        else:
            tail.append(f"{t} 的结论取决于市场同口径 DCF 的增长路径与现金流、以及计入哪些家族")
    out.append("- **不确定性。** " + "；".join(segs) + "。" + "；".join(tail) + "。"
               "一致预期与目标价来自 yfinance（非官方接口）；复核的规则建议未经你确认。")
    return "\n".join(out)


# ============================================================== §2.8 用户口径下的十八只（research/cc14/sell/user_band/user_band.csv，src/cc14/sell/user_band.py）
def t_uband():
    tb = Table("表 2.9", "用户口径下十八只的估值判定（research/cc14/sell/user_band/user_band.csv；偏离 = 估值口径现价 ÷ 合理价中点 − 1；"
               "不含 DCF 三家族偏离只作对照，不参与判定）",
               ["代码", "现价（估值口径）", "合理价中点", "偏离", "判定", "来源", "规格综合", "不含 DCF 三家族偏离"])
    for t in [r["ticker"] for r in rows(UBD, {}, ["ticker"])]:
        w = {"ticker": t}
        tb.add([E(UBD, w, "ticker", "raw"), E(UBD, w, "price_val", "f2"), E(UBD, w, "fair_mid", "f2"), E(UBD, w, "over", "sp1"),
                E(UBD, w, "verdict", "raw"), E(UBD, w, "source", "raw"), E(UBD, w, "spec_verdict", "raw"), E(UBD, w, "over_3fam", "sp1") if has(UBD, w, "over_3fam") else "专项不适用"])
    return tb


def blk_uband():
    band = band_ph()
    rc_src = "估值复核主口径"
    out = [f"用户 2026-10-04 定的口径：现价 ÷ 合理价中点 − 1 不低于 {pj('ub.b', UBD.replace('user_band.csv', 'run_manifest.json'), ['band'], 'p0')} 为偏贵、"
           f"不高于负的同一幅度为偏便宜，其余合理（`CLAUDE.md` 登记表；与 §2.7 的 {band} 相同）。表 2.9 按这一口径列出十八只（由 `src/cc14/sell/user_band.py` 生成）。"
           f"合理价中点：{pc('ub.rcl', UBD, {'source': rc_src}, 'ticker', 'raw', 'list')} 取估值复核的主口径（四个家族的中位数，§2.7）；"
           f"{pc('ub.n16', UBD, {'source': '方法复核四家族'}, 'ticker', 'i', 'count')} 只取方法复核的估计（`research/cc14/sell/recheck/method/fair_values.csv`）"
           "按同一四个家族分组，家族内取中位数后再取中位数，其中 DCF 家族是 CAPM 口径（市场同口径 DCF 只对复核的两只计算过）。"
           "NBIS采用资本存量与融资压力专项现金流折现的基准情景；CRWV采用营业利润倍数与未来融资桥主区间中点，均为有条件估值，不与通用四家族平均。"
           "现价取估值口径；本表决定是否偏贵和停卖。‘规格综合’仅是按规格 §2 的计票对照，不覆盖用户口径。", "",
           f"专项的本期事实、假设、情景和来源核对见 `research/cc14/sell/special/{ASOF_D}/REPORT.md`。价格取本期收盘；财报信息截至本轮抓取完成，可能含收盘后公开信息，不能解释为收盘前即可交易的信息集。", ""]
    out.append(table("t_uband", t_uband))
    out.append("")
    segs = []
    for v in ("偏贵", "合理", "偏便宜"):
        if rows(UBD, {"verdict": v}, ["ticker"]):
            segs.append(f"{v} {pc(f'ub.n.{v}', UBD, {'verdict': v}, 'ticker', 'i', 'count')} 只（{pc(f'ub.l.{v}', UBD, {'verdict': v}, 'ticker', 'raw', 'list')}）")
    s = "- 按这一口径：" + "；".join(segs) + "。"
    ub_over = [r["ticker"] for r in rows(UBD, {"verdict": "偏贵"}, ["ticker"])]
    held = [t for t in ub_over if float(val(CHG, {"ticker": t}, "shares_13f")) > 0]
    if sorted(held) == sorted(card_names()):
        s += "其中有 13F 持股的与本期卖出名单（§0.1，含推迟开仓）相同" + ("；" + "、".join(t for t in ub_over if t not in held) + " 没有 13F 持股" if len(held) < len(ub_over) else "") + "。"
    else:
        only_u = [t for t in held if t not in card_names()]
        only_s = [t for t in card_names() if t not in held]
        s += ("与本期卖出名单（§0.1）不同：" + (f"本表偏贵、有持股而不在卖出名单的 {'、'.join(only_u)}；" if only_u else "")
              + (f"在卖出名单而本表不是偏贵的 {'、'.join(only_s)}" if only_s else "") + "。")
    out.append(s)
    for t in [r["ticker"] for r in rows(UBD, {}, ["ticker"]) if abs(float(val(UBD, {"ticker": r["ticker"]}, "adr_prem"))) > 1e-9]:
        w = {"ticker": t}
        k = f"ub.{t}"
        out.append(f"- {t} 的 ADR 溢价不计入（用户 2026-10-04 决定：{pt('cl.adr', CLAUDE, 'ADR 相对本地股的溢价（约 20%）不计入估值', ['2026-10-04'])}）："
                   f"按本地股折算的估值口径现价 {pc(k + '.pv', UBD, w, 'price_val', 'f2')} 相对合理价中点 {pc(k + '.fm', UBD, w, 'fair_mid', 'f2')} 为 "
                   f"{pc(k + '.o', UBD, w, 'over', 'sp1')}，{pc(k + '.v', UBD, w, 'verdict', 'raw')}；若按 ADR 报价 {pc(k + '.pq', UBD, w, 'price_quote', 'f2')} 计，"
                   f"为 {pc(k + '.oq', UBD, w, 'over_quote', 'sp1')}（{pc(k + '.vq', UBD, w, 'verdict_quote', 'raw')}），ADR 相对本地股溢价 {pc(k + '.ap', UBD, w, 'adr_prem', 'p1')}。")
    return "\n".join(out)


# ============================================================== §3
P05_DROP = ("未被收取的部分", "由底价中的跳空部分收取")


def _sentences(pid, col):
    """把 principles.csv 某格按“。”切句，每句作为原文条目登记（text 类，定位字样为原则编号）。"""
    txt = str(val(PRC, {"id": pid}, col))
    return [x for x in txt.split("。") if x.strip()]


def _quote(pid, sent, n):
    return pt(f"pr.{pid}.q{n}", PRC, sent, [pid + ","])


def p05_how():
    out = []
    for n, sent in enumerate(_sentences("P05", "how_used")):
        if "未被收取的部分" in sent:
            pen = re.search(r"CC−LMT 低 [0-9.]+% 到 [0-9.]+%", sent)
            ci = re.search(r"\d+ 格中跨与不跨的 CI 重叠 \d+ 格", sent)
            s = "T 研究的跨财报差"
            if pen:
                s += f"（{pt('pr.P05.pen', PRC, pen.group(0), ['P05,'])}）"
            s += "来自按 bid 卖、不设底价的备兑 call"
            if ci:
                s += f"；{pt('pr.P05.ci', PRC, ci.group(0), ['P05,'])}，这一差不能归因于跳空"
            out.append(s)
        elif "由底价中的跳空部分收取" in sent:
            wb = adopted({"status": "推荐", "fill_status": {"ne": FLOOR_LE_BID}})
            wn = adopted({"status": "推荐", "fill_status": FLOOR_LE_BID})
            s = "两项研究都不能把跨与不跨区分开；有不跨财报的到期时，按容量与相对公允比较。底价中的跳空部分只在底价高于 bid 时决定挂单最低价"
            if rows(REC, wb, ["contract"]):
                s += f"（本期 {pc('n.fab', REC, wb, 'contract', 'i', 'count')} 张：{pc('l.fab', REC, wb, 'ticker', 'raw', 'list')}）"
            if rows(REC, wn, ["contract"]):
                s += (f"；其余 {pc('n.fbb', REC, wn, 'contract', 'i', 'count')} 张的最低价是 {ASOF_S} bid，跨财报的溢价是市场报价里含的部分，"
                      "本计划不另外收取")
            out.append(s)
        else:
            out.append(_quote("P05", sent, n))
    return "。".join(out)


def p07_evidence():
    segs = []
    for t in sell_names():
        wl = adopted({"status": "推荐", "ticker": t})
        segs.append(f"{t} K + p 相对现价 {pc(f'p07.{t}.el', REC, wl, 'eff_vs_S', 'sp1', 'min')} 到 {pc(f'p07.{t}.eh', REC, wl, 'eff_vs_S', 'sp1', 'max')}，"
                    f"现实口径 P(被行权) {pc(f'p07.{t}.pl', REC, wl, 'p_assign_real', 'p1', 'min')} 到 {pc(f'p07.{t}.ph', REC, wl, 'p_assign_real', 'p1', 'max')}，"
                    f"上限张数占 OI 最多 {pc(f'p07.{t}.cap', REC, wl, 'cap_used_30', 'p1', 'max')}")
    return ("判断规则，已有研究没有直接检验分梯子（原引用的 `research/strategy/T_trim_exec.csv` 数字比较的是同一 K 上的 call 与限价单）。"
            "本期各名字各腿的分布：" + "；".join(segs)
            + f"；单档上限为 OI 的 {pj('plm.cap', PLM, ['params', 'cap_frac'], 'p0')}，单一行权价不超过总张数的 {pj('plm.mls', PLM, ['params', 'max_leg_share'], 'p0')}")


def p10_deviation():
    segs = []
    for t in sell_names():
        for c in legs(t):
            w = W(t, c)
            if int(val(REC, w, "n_steps")) == 0:
                continue
            n = pk(f"p10.tk.{c}", ck("div", ck("sub", cs(REC, w, "limit_start"), cs(REC, w, "limit_lowest")), cs(REC, w, "tick")), "i")
            segs.append(f"{pc(f'rec.ct.{c}', REC, w, 'contract', 'raw')} {pc(f'p10.ns.{c}', REC, w, 'n_steps', 'i')} 档 / {n} 档")
    wn = adopted({"status": "推荐", "fill_status": FLOOR_LE_BID})
    if not rows(REC, wn, ['contract']):
        return ('规格 §3.2 写“' + pt('sp.step', SPEC, '从 mid 起，按最小变动价位逐步降价，不低于底价', ['DAY 限价'])
                + '”；本计划沿用 cc14 的步长（上面的规则），偏离规格字面。'
                '本期没有底价不高于买一的推荐腿，不存在可据此计算的降价档数范围或放弃价差时间；不得为成交降破底价。')
    mins = pk("p10.mins", ck("mul", cs(REC, wn, "n_steps", "max"), js(PLM, ["params", "step_minutes"])), "i")
    return ("规格 §3.2 写“" + pt("sp.step", SPEC, "从 mid 起，按最小变动价位逐步降价，不低于底价", ["DAY 限价"]) + "”；本计划沿用 cc14 的步长（上面的规则），偏离规格字面。"
            f"底价低于 bid 的腿按此步长 {pc('p10.nmin', REC, wn, 'n_steps', 'i', 'min')} 到 {pc('p10.nmax', REC, wn, 'n_steps', 'i', 'max')} 档就到 bid；"
            f"每 {pj('plm.step', PLM, ['params', 'step_minutes'], 'i')} 分钟一档时，现行步长的档数 / 按规格逐个最小变动价位降到 bid 所需的档数："
            + "；".join(segs) + f"。按现行步长，mid 与 bid 之间的价差最迟在开始挂单后 {mins} 分钟放弃；P09 的依据说明按 bid 成交比按 mid 少收，"
            "按规格逐个最小变动价位降价则在挂单时段内未必降到 bid。")


def blk_principles():
    out = []
    df = load_csv(PRC)
    for pid in df["id"]:
        w = {"id": pid}
        k = f"pr.{pid}"
        end = lambda col: "" if str(val(PRC, w, col)).endswith("。") else "。"
        if pid == "P05" and "，由含跳空的底价收取跳空的代价" in str(val(PRC, w, "rule")):
            pre = str(val(PRC, w, "rule")).split("，由含跳空的底价收取跳空的代价")[0]
            rule = pt(k + ".rpre", PRC, pre, [pid + ","]) + "（底价中的跳空部分只在底价高于 bid 时起作用，见用法）"
        else:
            rule = pc(k + '.r', PRC, w, 'rule', 'raw')
        if pid == "P12":
            rule += "（前提：K 是交易系统认可的减仓价位，§0.4 第 2 条）"
        out.append(f"**{pc(k + '.id', PRC, w, 'id', 'raw')} {pc(k + '.n', PRC, w, 'principle', 'raw')}。** 规则：{rule}。")
        out.append("")
        if pid == "P07":
            out.append(f"- 依据：{p07_evidence()}。")
        else:
            out.append(f"- 依据（{pc(k + '.src', PRC, w, 'evidence_source', 'raw')}）：{pc(k + '.ev', PRC, w, 'evidence_number', 'raw')}{end('evidence_number')}")
        out.append(f"- 本期链上：{pc(k + '.tc', PRC, w, 'today_chain', 'raw')}{end('today_chain')}")
        if pid == "P05":
            out.append(f"- 用法：{p05_how()}。")
        elif pid == "P09" and "mid 到底价之间" in str(val(PRC, w, "how_used")):
            wn = adopted({"status": "推荐", "fill_status": FLOOR_LE_BID})
            out.append("- 用法：从 mid 起挂、逐档降价，把价差成本限制在 mid 到 max(bid, 底价) 之间；"
                       f"本期 {pc('n.fbb', REC, wn, 'contract', 'i', 'count')} 张的底价低于 {ASOF_S} bid，最低价就是 bid（表 0.1）。")
        elif pid == "P10":
            out.append(f"- 用法：{pc(k + '.hu', PRC, w, 'how_used', 'raw')}{end('how_used')}{p10_deviation()}")
        elif pid == "P12":
            out.append(f"- 用法：{pc(k + '.hu', PRC, w, 'how_used', 'raw')}{end('how_used')}只有在交易系统认可的 K 被行权才算登记的减仓；"
                       "K 未经核对时，被行权不一定符合登记口径。")
        else:
            out.append(f"- 用法：{pc(k + '.hu', PRC, w, 'how_used', 'raw')}{end('how_used')}")
        out.append("")
    return "\n".join(out).rstrip("\n")


# ============================================================== §4
def card(i, t):
    w = {"ticker": t}
    k = f"cd.{t}"
    out = [f"### 4.{i} {t}", ""]
    if is_rc(t):
        s = rc_card_val(t, k)
    else:
        s = val_card(t, k)
    s += roll_card(t, k)
    if _truth(val(CMP, w, "borderline")) and not is_rc(t):
        s += "属估值边界（§2.3）：价格变化看停止价，价格以外的输入见下文“重跑门槛”。"
    out += [s, ""]
    return card_rest(i, t, k, out)


def band_card(t, k):
    """卡片里的用户口径一句（决定是否偏贵与停卖；user_band.csv）。ADR 名字另给本地股折算价与停止价的 ADR 等价。"""
    w = {"ticker": t}
    adr = abs(float(val(UBD, w, "adr_prem"))) > 1e-9
    fams = "、".join(f"{lab} {pc(f'{k}.ub.{c}', UBD, w, f'fam_{c}_fair', 'f2')}" for c, lab in
                     (("peer", "同业相对"), ("analyst", "分析师目标价"), ("dcf", str(val(UBD, w, "dcf_basis"))), ("hist", "本股历史倍数"))
                     if has(UBD, w, f"fam_{c}_fair"))
    s = (f"**估值。** 你的 ±{band_ph()} 口径（决定是否偏贵与停卖，§2.8）："
         + (f"本地股折算价 {pc(k + '.ub.pv', UBD, w, 'price_val', 'f2')}（ADR 报价 {pc(k + '.ub.pq', UBD, w, 'price_quote', 'f2')}，溢价不计入）" if adr
            else f"现价 {pc(k + '.ub.pv', UBD, w, 'price_val', 'f2')}")
         + f"，相对合理中点 {pc(k + '.ub.mid', UBD, w, 'fair_mid', 'f2')}（{fams}；{pc(k + '.ub.src', UBD, w, 'source', 'raw')}）"
         f"{pc(k + '.ub.ov', UBD, w, 'over', 'sp1')}，{pc(k + '.ub.v', UBD, w, 'verdict', 'raw')}。")
    if adr:
        s += f"停止价是本地股折算价，按 {ASOF_S} 的比例约合 ADR 报价低于 {pc(f'mgt.fq.{t}', MGT, w, 'band_flip_px_quote', 'f2')} 即停止（c 表的停止行）。"
    return s


def val_card(t, k):
    w = {"ticker": t}
    return (band_card(t, k) + f"规格五项（参考）：{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}（V1–V5：{pc(k + '.v1', CMP, w, 'V1', 'raw')}、{pc(k + '.v2', CMP, w, 'V2', 'raw')}、"
         f"{pc(k + '.v3', CMP, w, 'V3', 'raw')}、{pc(k + '.v4', CMP, w, 'V4', 'raw')}、{pc(k + '.v5', CMP, w, 'V5', 'raw')}）。"
         f"合理价区间 {pc(k + '.lo', CMP, w, 'fair_low', 'f2')}–{pc(k + '.hi', CMP, w, 'fair_high', 'f2')}（上沿{hi_label(t).lstrip('，') or '为两端中的较高者'}，"
         f"V2 的解释力见 §2.1；不同衰减半衰期下的区间见表 2.5），现价 {pc(k + '.px', CMP, w, 'price', 'f2')}，"
         f"相对中点 {pc(k + '.om', CMP, w, 'over_mid', 'sp0')}、相对上沿 {pc(k + '.oh', CMP, w, 'price_vs_fair_high', 'sp1')}。"
         f"估值停止价 {stop_seg(t, k, name=False)}。")


def rc_card_val(t, k, anchor_tab="表 0.1"):
    """复核后偏贵的名字：估值一段按复核（recheck.csv），并列出规格五项与原判定。"""
    w = {"ticker": t}
    return (f"**估值。** {RC_SRC}（§2.7）：复核结论{pc(k + '.rcv', RCK, w, 'verdict', 'raw')}，复核合理价区间 {pc(k + '.rlo', RCK, w, 'fair_low', 'f2')}–"
            f"{pc(k + '.rhi', RCK, w, 'fair_high', 'f2')}（四个家族合理价的最低至最高；上沿{hi_label(t).lstrip('，')}），中点 {pc(k + '.rmid', RCK, w, 'fair_mid', 'f2')}"
            f"（四个家族的中位数），现价 {pc(k + '.px', CMP, w, 'price', 'f2')}，相对中点 {pc(k + '.rom', RCK, w, 'over_pct', 'sp1')}、相对上沿 "
            f"{pk(k + '.roh', ck('divm1', cs(CMP, w, 'price'), cs(RCK, w, 'fair_high')), 'sp1')}。"
            f"规格五项 V1–V5：{pc(k + '.v1', CMP, w, 'V1', 'raw')}、{pc(k + '.v2', CMP, w, 'V2', 'raw')}、{pc(k + '.v3', CMP, w, 'V3', 'raw')}、"
            f"{pc(k + '.v4', CMP, w, 'V4', 'raw')}、{pc(k + '.v5', CMP, w, 'V5', 'raw')}，综合{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}"
            f"（复核认为原判定是{pc(k + '.cause', RCK, w, 'earlier_verdict_cause', 'raw')}，§2.7）。K 的锚取复核合理价区间上沿（{anchor_tab}）。"
            f"估值停止价 {stop_seg(t, k, name=False)}：按复核口径，现价 ÷ 复核合理价中点 − 1 降到 {band_ph()} 以下即停止；"
            f"规格五项在 {ASOF_S} 收盘价下综合已不是偏贵，五项逐价停止价不适用。家族合理价不随现价变；平均目标价有变时用 `--reprice` 加 `--pt` 重算"
            "（只改分析师目标价家族，§5.2）。")


def defer_card(i, t):
    """推迟开仓名字的卡片（plan.py 规则 13）：估值与停止价、推迟原因与参考腿、持仓与覆盖、闸门、重跑门槛、持仓管理、主要风险。
    本期没有 10-02 窗口的腿，所以没有 a、b、c 表与下单顺序。"""
    w = {"ticker": t}
    k = f"cd.{t}"
    wr = adopted({"ticker": t, "status": DEFER})
    out = [f"### 4.{i} {t}", ""]
    out += [(rc_card_val(t, k, "表 2.8") if is_rc(t) else val_card(t, k)), ""]
    out += [f"**推迟开仓（§2.7、表 2.8）。** {defer_brief(t, k)}。财报与活动之后，按 §5 第 0 条先重跑数据、期权、估值、复核与本计划，"
            "以重跑结果为准（P16）；重跑前不下单。参考腿的价格只是推算，开仓日按 IB 实时报价与重跑后的挂单价格表执行。", ""]
    out += [(f"**持仓与覆盖。** 13F 股数 {pc(k + '.sh', CHG, w, 'shares_13f', 'i')}，{ASOF_S} 市值 {pc(k + '.val', CHG, w, C_VAL1, 'mf1')} 百万美元。"
             f"下限 {pc(k + '.n20', REC, wr, 'n20_total', 'i')} 张（覆盖 {pc(k + '.c20', REC, wr, 'cover20_actual', 'p1')}），"
             f"上限 {pc(k + '.n30', REC, wr, 'n30_total', 'i')} 张（覆盖 {pc(k + '.c30', REC, wr, 'cover30_actual', 'p1')}）；"
             f"参考腿的容量缺口 下限 {pc(k + '.dg20', RCC, CW(t), 'gap20_name', 'i')} 张、上限 {pc(k + '.dg30', RCC, CW(t), 'gap30_name', 'i')} 张。"
             "行权价在开仓日按重跑后的合约核对（§0.4 第 2 条）。"), ""]
    out += [gate_card(t, k), "", rerun_card(t, k), ""]
    s = ("**持仓管理触发点。** 估值停止：实时最后成交价不高于停止价（上文）或重跑估值不再是偏贵，停止卖新的。"
         f"{pc(k + '.err', MGT, w, 'earnings_rule', 'raw')}。")
    if has(CHG, w, C_EXD1):
        s += (f"下一次除息：{pc(k + '.exd', CHG, w, C_EXD1, 'date')} 每股 {pc(k + '.exa', CHG, w, 'next_exdiv_amount', 'f3')} 美元"
              f"（{pc(k + '.exs', CHG, w, 'next_exdiv_status', 'est')}）"
              + ("，在可开仓日之前。" if str(val(CHG, w, C_EXD1))[:10] < str(val(REC, wr, "first_open"))[:10] else "。"))
    s += f"已排定活动：{pc(k + '.ev', MGT, w, 'scheduled_events', 'raw')}。"
    out += [s, ""]
    rk = []
    if is_rc(t):
        rk.append(f"估值依据：按估值复核的结论卖（{RC_SRC}）；规格五项在 {ASOF_S} 收盘价下综合为{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}，"
                  f"复核的四个家族之间从 {pk('rc.famlo.' + t, rc_fam_over(t, 'min'), 'sp0')} 到 {pk('rc.famhi.' + t, rc_fam_over(t, 'max'), 'sp0')}，"
                  f"网格中{pc(f'rck.{t}.st', RCK, w, 'grid_stability', 'raw')}（§2.7）；复核建议的规则改动须你决定（§0.4）。")
    rk.append(f"推算：参考腿按 {ASOF_S} 的曲面与收盘价推算，开仓日的现价、IV、价差与财报后的估值都会不同，以重跑结果为准。")
    rk.append(f"事件：财报 {pc('earn.' + t, NXE, w, 'next_date', 'date')}（{pc('earnst.' + t, NXE, w, 'status', 'est')}）与 "
              f"{pc(f'{k}.dbe', REC, wr, 'block_event', 'raw')}都在开仓之前；投资者日发布的业绩指引或长期目标会改变一致预期与估值，可能使本名不再偏贵。")
    out += ["**主要风险。**", ""] + [f"- {x}" for x in rk]
    return "\n".join(out)


def tier_gap_sentence(t, k):
    """没有腿的档及原因（tier_review.csv）。"""
    gs = rows(TRV, {"ticker": t, "contract": {"notna": False}}, ["tier"])
    if not gs:
        return ""
    return ("没有腿的档：" + "；".join(f"{pc(f'{k}.tg.{r['tier']}', TRV, {'ticker': t, 'tier': r['tier']}, 'tier', 'raw')}"
                                     f"（{pc(f'{k}.tgr.{r['tier']}', TRV, {'ticker': t, 'tier': r['tier']}, 'reason', 'raw')}）" for r in gs) + "。")


def card_rest(i, t, k, out):
    w = {"ticker": t}
    L = legs(t)
    c0 = L[0]
    w0 = W(t, c0)
    out += [(f"**持仓与覆盖。** 13F 股数 {pc(k + '.sh', CHG, w, 'shares_13f', 'i')}，{ASOF_S} 市值 {pc(k + '.val', CHG, w, C_VAL1, 'mf1')} 百万美元。"
             f"下限 {pc(k + '.n20', REC, w0, 'n20_total', 'i')} 张（覆盖 {pc(k + '.c20', REC, w0, 'cover20_actual', 'p1')}），"
             f"上限 {pc(k + '.n30', REC, w0, 'n30_total', 'i')} 张（覆盖 {pc(k + '.c30', REC, w0, 'cover30_actual', 'p1')}），分到 {pc(k + '.nl', REC, {'scenario': ADOPT, 'ticker': t, 'status': '推荐'}, 'contract', 'i', 'count')} 个行权价；"
             f"容量缺口 下限 {pc(k + '.g20', REC, w0, 'gap20_name', 'i')} 张、上限 {pc(k + '.g30', REC, w0, 'gap30_name', 'i')} 张。"
             + tier_gap_sentence(t, k) +
             "行权价未经交易系统核对（§0.4 第 2 条），下单前按 §5 第 1 条核对。"), ""]
    cross = _truth(val(REC, w0, "cross_earnings"))
    s = (f"**到期与财报。** 到期 {pc(k + '.exp', REC, w0, 'expiry', 'date')}（DTE {pc(k + '.dte', REC, w0, 'dte', 'f0')}，{pc(k + '.mo', REC, w0, 'is_monthly', 'mo')}，"
         f"到期选择：{pc(k + '.ch', REC, w0, 'expiry_choice', 'raw')}）。下一次财报 {pc('earn.' + t, NXE, w, 'next_date', 'date')}（{pc('earnst.' + t, NXE, w, 'status', 'est')}，"
         f"{pc(k + '.tm', NXE, w, 'timing', 'raw')}），所选到期{pc(k + '.cr', REC, w0, 'cross_earnings', 'cross')}财报")
    if cross:
        s += (f"；{ASOF_S} 链隐含的财报 σ_E {pc(k + '.se', REC, w0, 'sigma_E_implied', 'p1')}，为历史尺度的 {pc(k + '.ser', REC, w0, 'ratio_sigmaE_to_s', 'f2')} 倍；"
              f"各腿底价中的跳空部分 {pc(k + '.fj.lo', REC, {'scenario': ADOPT, 'ticker': t, 'status': '推荐'}, 'floor_jump_usd', 'f2', 'min')} 到 "
              f"{pc(k + '.fj.hi', REC, {'scenario': ADOPT, 'ticker': t, 'status': '推荐'}, 'floor_jump_usd', 'f2', 'max')} 美元/股")
        if not rows(REC, adopted({"ticker": t, "status": "推荐", "fill_status": {"ne": FLOOR_LE_BID}}), ["contract"]):
            s += f"（各腿底价都低于 {ASOF_S} bid，挂单最低价是 bid，跳空部分不决定成交价）"
        s += "。"
    else:
        s += "，底价中没有跳空部分。"
    out += [s, ""]
    out += [table(f"t_card_{t}", lambda t=t, i=i: t_card(i, t)), ""]
    out += [table(f"t_px_{t}", lambda t=t, i=i: t_px(i, t)), ""]
    out += [table(f"t_pxe_{t}", lambda t=t, i=i: t_pxe(i, t)), ""]
    out += [f"实时现价落在两格之间时：起点取实时 mid（向上取到最小变动价位）；底价取夹住实时现价的两格底价中较高的一个，不沿用 {ASOF_S} 的底价；"
            "挂单最低价 = max(实时 bid, 底价)。实时现价高于 c 表上端，用 `src/cc14/sell/plan.py --reprice … --asof 当日` 重算，当日来不及就不新卖；"
            "不高于当天的估值停止价则停止（§5 第 1 条）。", ""]
    # 下单顺序（逐腿规则，schedule.csv）
    segs = []
    for d in sched_days():
        for r in sched_rows(t, d):
            if r["phase"] == "暂停" or int(r["qty"]) <= 0:
                continue
            c = r["contract"]
            kk = f"dsc.{d}.{c}"
            segs.append(f"{pk(kk + '.d', SC(date=d, contract=c, field='date'), 'raw')} {pk(kk + '.c', SC(date=d, contract=c, field='contract'), 'raw')} "
                        f"{pk(kk + '.q', SC(date=d, contract=c, field='qty'), 'i')} 张（{pk(kk + '.st', SC(date=d, contract=c, field='stage'), 'raw')}）")
    s = "**下单顺序（计划，假设当日全部成交）。** " + "；".join(segs) + "。"
    if rows(SCH, {"ticker": t, "phase": "暂停"}, ["date"]):
        s += f"暂停日：{pc(k + '.pd', SCH, {'ticker': t, 'phase': '暂停'}, 'date', 'raw', 'list')}（{pc('sch.pause.' + t, SCH, {'phase': '暂停', 'ticker': t}, 'note', 'raw', 'list')}）。"
    s += (f"未成交的张数顺延，按同一上限最晚到 {pk('dsc.carry.' + t, SC(ticker=t, field='carry_end'), 'raw')}（§5 第 3 条）。"
          "同一天内按“序”（相对公允从高到低）下单。")
    out += [s, "", gate_card(t, k), "", rerun_card(t, k), ""]
    mw = {"ticker": t}
    s = (f"**持仓管理触发点。** 循环门槛（ask 不高于即可买回再卖下一期，最后可循环日 {pc(k + '.rl', MGT, mw, 'recycle_last_date', 'raw')}）："
         f"{pc(k + '.rt', MGT, mw, 'recycle_thr', 'raw')}；买回再卖的价差与费用：{pc(k + '.rc', MGT, mw, 'recycle_cost', 'raw')}。")
    nok = rows(REC, {"scenario": ADOPT, "ticker": t, "status": "推荐", "recycle_ok": False}, ["contract"])
    if nok:
        s += f"循环成本不低于门槛、本期不循环的腿：{pc(k + '.rno', REC, {'scenario': ADOPT, 'ticker': t, 'status': '推荐', 'recycle_ok': False}, 'contract', 'raw', 'list')}。"
    s += f"估值停止：实时最后成交价不高于停止价（上文）或重跑估值不再是偏贵，停止卖新的。"
    if has(CHG, mw, C_EXD1):
        s += (f"下一次除息：{pc(k + '.exd', CHG, mw, C_EXD1, 'date')} 每股 {pc(k + '.exa', CHG, mw, 'next_exdiv_amount', 'f3')} 美元"
              f"（{pc(k + '.exs', CHG, mw, 'next_exdiv_status', 'est')}）")
    else:
        s += "下一次除息：无"
    if has(MGT, mw, "exdiv_rule"):
        s += f"（{pc(k + '.exr', MGT, mw, 'exdiv_rule', 'raw')}）"
    s += f"。已排定活动：{pc(k + '.ev', MGT, mw, 'scheduled_events', 'raw')}。"
    out += [s, ""]
    rk = []
    nf = rows(REC, {"scenario": ADOPT, "ticker": t, "status": "推荐", "fill_status": {"contains": "高于 ask"}}, ["contract"])
    if nf:
        wn = {"scenario": ADOPT, "ticker": t, "status": "推荐", "fill_status": {"contains": "高于 ask"}}
        rk.append(f"不成交：{pc(k + '.nfn', REC, wn, 'contract', 'i', 'count')} 张合约的底价高于 {ASOF_S} 收盘 ask（底价与 ask 见表 4.{i}a）；"
                  f"相对公允 {pc(k + '.nfl', REC, wn, 'rich_vp_mid', 'sf1', 'min')} 到 {pc(k + '.nfh', REC, wn, 'rich_vp_mid', 'sf1', 'max')} 个波动率点"
                  "（按 vega 线性折算的 mid 与公允价之差，不是成交所需的 IV 上升幅度）。IV 上升到 ask 不低于底价时才会成交，本期可能整期没有覆盖。")
    wl = {"scenario": ADOPT, "ticker": t, "status": "推荐"}
    rk.append(f"被行权：现实口径 P(被行权) 最高 {pc(k + '.pmax', REC, wl, 'p_assign_real', 'p1', 'max')}，被行权即在 K + p 减仓（各腿 K + p 相对现价 "
              f"{pc(k + '.effl', REC, wl, 'eff_vs_S', 'sp1', 'min')} 到 {pc(k + '.effh', REC, wl, 'eff_vs_S', 'sp1', 'max')}），之后的涨幅不再持有。")
    if cross:
        rk.append(f"财报跳空：所选到期跨财报，财报日状态为{pc('earnst.' + t, NXE, w, 'status', 'est')}；公司确认的日期变化时按 §5 第 0 条处理。")
    rk.append(f"容量：上限张数最多占该合约 OI 的 {pc(k + '.cap', REC, wl, 'cap_used_30', 'p1', 'max')}；每日上限按前一交易日成交量重算。")
    if is_rc(t):
        rk.append(f"估值依据：按估值复核的结论卖（{RC_SRC}）；规格五项在 {ASOF_S} 收盘价下综合为{pc(f'cmp.verdict.{t}', CMP, w, 'verdict', 'raw')}，"
                  f"复核的四个家族之间从 {pk('rc.famlo.' + t, rc_fam_over(t, 'min'), 'sp0')} 到 {pk('rc.famhi.' + t, rc_fam_over(t, 'max'), 'sp0')}，"
                  "偏贵的方向较确定、幅度不确定（§2.7）；复核建议的规则改动须你决定（§0.4）。")
    if rows(REC, {"scenario": ADOPT, "ticker": t, "status": "推荐", "pick_notes": {"notna": True}}, ["contract"]):
        rk.append(f"选约备注：{pc(k + '.pn', REC, {'scenario': ADOPT, 'ticker': t, 'status': '推荐', 'pick_notes': {'notna': True}}, 'pick_notes', 'raw', 'list')}。")
    out += ["**主要风险。**", ""] + [f"- {x}" for x in rk]
    return "\n".join(out)


def t_card(i, t):
    tb = Table(f"表 4.{i}a", f"{t} 推荐合约（{ASOF_S} 收盘报价；价格为美元/股；相对公允 = (mid − 模型 A 公允价) ÷ vega，以波动率点计；P(被行权) 口径见表 0.1 下注）",
               ["序 · 合约", "档", "Δ", "虚值", "bid / ask（价差）", "OI / 成交量", "张数 下限 / 上限（占 OI）", f"起点 / {ASOF_S} bid（仅参考） / 底价",
                "降价步长 × 次数（挂单与降价时刻）", "年化 bid / mid / 按最低价", "P(被行权) 风险中性 / 现实 μ₁ / 现实 μ = r", "σ_K / σ_P（σ_K ÷ ATM）",
                "相对公允", "K + p（相对现价；相对上沿）"])
    for c in legs(t):
        w = W(t, c)
        tb.add([Cat("{} · {}", E(REC, w, "order_rank", "i"), E(REC, w, "contract", "raw")), E(REC, w, "tier", "raw"), E(REC, w, "delta", "f2"),
                E(REC, w, "moneyness", "p1"),
                Cat("{} / {}（{}）", E(REC, w, "bid", "f2"), E(REC, w, "ask", "f2"), E(REC, w, "spread_pct", "p1")),
                Cat("{} / {}", E(REC, w, "oi", "i"), E(REC, w, "volume", "i")),
                Cat("{} / {}（{}）", E(REC, w, "contracts_20", "i"), E(REC, w, "contracts_30", "i"), E(REC, w, "cap_used_30", "p1")),
                Cat("{} / {} / {}", E(REC, w, "limit_start", "f2"), E(REC, w, "bid", "f2"), E(REC, w, "floor", "f2")),
                step_cell(t, c),
                Cat("{} / {} / {}", E(REC, w, "ann_bid", "p1"), E(REC, w, "ann_mid", "p1"), E(REC, w, "ann_lowest", "p1")),
                Cat("{} / {} / {}", E(REC, w, "p_assign_rn", "p1"), E(REC, w, "p_assign_real", "p1"), surf_e(t, c, "p_assign_real_mu_r", "p1")),
                Cat("{} / {}（{}）", E(REC, w, "iv_K", "p1"), E(REC, w, "sigma_P", "p1"), E(REC, w, "skew_vs_atm", "f2")),
                E(REC, w, "rich_vp_mid", "sf1"),
                Cat("{}（{}；{}）", E(REC, w, "eff_K_plus_p", "f2"), E(REC, w, "eff_vs_S", "sp1"), E(REC, w, "eff_vs_fair_hi", "sp1"))])
    return tb


def t_px(i, t):
    tb = Table(f"表 4.{i}b", f"{t} 挂单价格表（现价按列名移动；σ_K 不变重算 mid，模型 A 重算底价；格内为 起点 / 底价，美元/股）",
               ["合约"] + [lab for _, lab in SHOCKS])
    ref = legs(t)[0]
    stop = float(val(MGT, {"ticker": t}, "valuation_stop_px")) if has_stop(t) else float("nan")
    tb.add(["冲击后现价"] + [EK(cs(PTB, {"contract": ref, "scenario": ADOPT, "shock": sh}, "S_shock"), "f2")
                             for sh in (-0.04, -0.02, 0.0, 0.02, 0.04)])
    for c in legs(t):
        cells = [E(REC, W(t, c), "contract", "raw")]
        for (suf, _), sh in zip(SHOCKS, (-0.04, -0.02, 0.0, 0.02, 0.04)):
            wp = {"contract": c, "scenario": ADOPT, "shock": sh}
            s_sh = float(val(PTB, wp, "S_shock"))
            if (math.isfinite(stop) and s_sh <= stop) or not has(PTB, wp, "limit_start"):
                cells.append("停止（不高于估值停止价）" if (math.isfinite(stop) and s_sh <= stop) else Cat("{}", E(PTB, wp, "fill_status", "raw")))
            elif "高于" in str(val(PTB, wp, "fill_status")):
                cells.append(Cat("{} / {}（{}）", E(PTB, wp, "limit_start", "f2"), E(PTB, wp, "floor_tick", "f2"), E(PTB, wp, "fill_status", "raw")))
            else:
                cells.append(Cat("{} / {}", E(PTB, wp, "limit_start", "f2"), E(PTB, wp, "floor_tick", "f2")))
        tb.add(cells)
    return tb


def t_pxe(i, t):
    """扩展挂单价格表：从估值停止价起按 10-02 收盘价的 2% 一档到上端（含核心各格），行 = 现价，列 = 腿；格内 起点 / 底价 / IV 下降容忍度。"""
    L = legs(t)
    tiers = [str(val(REC, W(t, c), "tier")) for c in L]
    if len(set(tiers)) != len(tiers):
        raise SystemExit(f"{t}：各腿的档不唯一，c 表列名无法区分")
    tb = Table(f"表 4.{i}c", f"{t} 扩展挂单价格表（行为现价，相对 {ASOF_S} 收盘；列为各档的合约，见第一行；格内为 起点 / 底价 / IV 下降容忍度（波动率点），"
               "价格为美元/股；“停止”行不高于估值停止价，括号内是按规则算出的起点 / 底价；取自 price_table.csv）", [f"现价（相对 {ASOF_S}）"] + tiers)
    tb.add(["合约"] + [E(REC, W(t, c), "contract", "raw") for c in L])
    pt_ = load_csv(PTB)
    g0 = pt_[(pt_["contract"] == L[0]) & (pt_["scenario"] == ADOPT)].sort_values("shock")
    for _, y in g0.iterrows():
        stop_row = _truth(y["is_stop_col"])
        key = {"grid": "停止价"} if stop_row else {"shock": float(y["shock"])}
        w0 = {"contract": L[0], "scenario": ADOPT, **key}
        lab = Cat(("停止价 " if stop_row else "") + "{}（{}）", E(PTB, w0, "S_shock", "f2"), E(PTB, w0, "shock", "sp1"))
        cells = [lab]
        for c in L:
            wp = {"contract": c, "scenario": ADOPT, **key}
            if _truth(val(PTB, wp, "stop_triggered")):
                cells.append(Cat("停止（{} / {}）", E(PTB, wp, "start_calc", "f2"), E(PTB, wp, "floor_calc", "f2")))
            elif _truth(val(PTB, wp, "itm")):
                cells.append("K 低于现价，不卖")
            elif str(val(PTB, wp, "fill_status")).startswith("底价高于"):
                cells.append(Cat("{} / {} / {}（底价高于估计 ask）", E(PTB, wp, "limit_start", "f2"), E(PTB, wp, "floor_tick", "f2"), E(PTB, wp, "iv_tol_vp", "sf1")))
            else:
                cells.append(Cat("{} / {} / {}", E(PTB, wp, "limit_start", "f2"), E(PTB, wp, "floor_tick", "f2"), E(PTB, wp, "iv_tol_vp", "sf1")))
        tb.add(cells)
    return tb


# ============================================================== §5
PY = "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore"


def blk_proc():
    r = lambda pid: pc(f"pr.{pid}.r", PRC, {"id": pid}, "rule", "raw")
    sells = sell_names()
    t0, t1 = (pj(f"plm.win{j}", PLM, ["params", "window_et", j], "raw") for j in (0, 1))
    carry = "；".join(f"{t} {pk('dsc.carry.' + t, SC(ticker=t, field='carry_end'), 'raw')}" for t in sells)
    dist = "、".join(f"{t} {pk(f'cd.{t}.vspr', VS(t, 'stop_vs_S'), 'sp1')}" for t in sells if has_stop(t))
    out = [
        "0. **每日开盘前例行（研究台负责，美东 09:45 前完成）。** "
        "(a) 核对各名字：财报日是否已由公司确认或已公布；有没有新的已排定活动（投资者日、解禁）、新的 8-K 或 6-K；一致预期营收或平均目标价有没有变。"
        "(b) 都没有变：价格变化由估值停止价与挂单价格表覆盖，不必重跑。平均目标价或一致预期（NTM 营收增速、V3 的一致预期增速）有变的，"
        "不论是否过 §5.2 的门槛都不必重跑：下单前用 `src/cc14/sell/plan.py --reprice … --asof 当日` 加 " + REPRICE_FLAGS
        + f" 按实时现价与当日输入重算当天的五项、综合与停止价，再按第 1 条执行。§5.2 的门槛按 {ASOF_S} 收盘价算，下单日的现价不同，翻转点随之移动，"
        f"门槛只说明 {ASOF_S} 时离翻转还有多远，不能用“未过门槛”免去这一步（算例见 §5.2）。"
        + ("须按 (c) 重跑的只有表 5.2 末段列出的申报。" if not sell_rerun_rows() else "须按 (c) 重跑的是表 5.2“须重跑”为是的行与末段列出的申报。")
        + "(c) 须重跑的：在项目根目录依次运行 "
        "`src/cc14/sell/refresh.py all` → `src/cc14/sell/fundamentals.py` → `src/cc14/sell/options.py` → `src/cc14/sell/valuation.py --fetch-rate` → "
        "`src/cc14/sell/plan.py` → `src/cc14/sell/doc/build_doc.py` → `src/cc14/sell/verify_sell_doc.py`"
        f"（`{PY}`），核对通过后按新文档下单。"
        f"(d) 这些脚本的时点目前固定为 {ASOF_D}（`src/cc14/sell/data.py` 的 ASOF），按日重跑还要加日期参数，且每日运行前数据源须经法务确认（`CLAUDE.md` §5）。"
        "按日重跑就绪之前，或 09:45 前没有完成重跑的：受影响的名字当日不新卖，已挂未成交的单撤销；其他名字照常执行。"
        "(e) 财报日由估计变为公司确认、确认日仍在所选到期之前且不在当日：跨财报标记不变，照常按价格表执行；确认日在所选到期之后，或财报已公布：按 (d) 处理（表 5.1“财报日变化时”列）。",
        "1. **每笔下单前。** "
        f"(a) 用 IB 实时最后成交价对照该名字当天的估值停止价（§0.1、表 5.1），不高于停止价就不卖新的；停止价距 {ASOF_S} 收盘："
        + dist + "，所以每笔单提交前都要重看，不能只看开盘价或前一日收盘价。"
        + (f"停止价随 V4 或 V5 移动的 {pc('rule1.mv', REC, adopted({'status': '推荐', 'stop_moves': True}), 'ticker', 'raw', 'list')}（§0.1），"
           "每个下单日都用 `src/cc14/sell/plan.py --reprice T=现价 --asof 当日` 取当天的停止价（V5 随均线每天变，表 5.3；V4 随平均目标价变，目标价有变时加 `--pt`）；"
           if rows(REC, adopted({"status": "推荐", "stop_moves": True}), ["ticker"]) else "")
        + "其他名字在目标价或一致预期有变的日子同样运行（第 0 条 (b)）。现价不高于当天停止价时它只打印停止、不给挂单。"
        "(b) 实时现价须在挂单价格表（§4 各名 c 表，从停止价到 S +" + pj("plm.exttop", PLM, ["params", "price_table_ext", "top"], "p0")
        + "）的范围内；高于上端用 `--reprice` 重算，当日来不及就不新卖。"
        "(c) 行权价须是交易系统认可的减仓价位（§0.4 第 2 条）；不是的，换到同一 delta 档（P02）内最近的认可整数行权价，按 P08 重核容量、按价格表的方法重算起点与底价；"
        "同档内没有认可价位的，该腿本期不卖。",
        f"2. **挂单价（P10）。** DAY 限价，挂单时段 {t0}–{t1}（美东）。起点 = 实时 mid（向上取到最小变动价位）；底价 = 价格表中夹住实时现价的两格底价中较高的一个，"
        f"或 `--reprice` 按实时现价算出的底价，不沿用 {ASOF_S} 的底价；挂单最低价 = max(实时 bid, 底价)；降价步长与时刻见表 0.1（`--reprice` 给出实时现价下的值）。"
        f"底价高于实时 ask 时挂底价、不降价。表 0.1 的 {ASOF_S} bid 只作参考。"
        + ("本期没有免跑的腿（§0.1），各腿每次挂单前都运行 `--reprice`，命令为 " if not rows(REC, adopted({"status": "推荐", "reprice_exempt": True}), ["contract"])
           else "不免跑的腿（§0.1）每次挂单前运行 `--reprice`，命令为 ")
        + f"`{PY} src/cc14/sell/plan.py --reprice " + ",".join(f"{t}=<现价>" for t in sells) + " --asof <下单日>`"
        "（只列当天要下单的名字；V5 决定停止价的名字可加 `--sma T=<券商显示的 200 日均线>`；目标价或一致预期有变的名字加 " + REPRICE_FLAGS + "）：它打印当天的停止价与决定项，"
        "现价高于停止价时给出各腿的起点、档距、降价序列、底价、最低价与 IV 下降容忍度；不抓数据、不写文件。"
        "降价步长沿用 cc14 的规则，偏离规格字面的“按最小变动价位逐步降价”（§3 P10 用法）。",
        f"3. **张数、分批与未成交（P08、P11）。** {r('P08')}。"
        f"{pc('sch.first', SCH, {}, 'date', 'raw', 'minstr')} 起的 {pj('plm.ndays', PLM, ['params', 'n_days'], 'i')} 个交易日内逐腿推进："
        "每腿先补到下限张数，到了下限的次一交易日起补到上限张数，不等同名其他腿。"
        "DAY 单收盘未成交或部分成交的张数顺延到下一交易日；每腿当日张数 = min(本阶段剩余张数, 当日上限)，本阶段剩余张数按实际成交算，当日上限按前一交易日成交量重算。"
        f"窗口结束仍未到上限的腿按同一上限继续，直到顺延截止日：{carry}"
        f"（所选到期前 DTE 不低于 {pj('plm.winlo', PLM, ['params', 'window', 0], 'i')} 天的最后一个交易日，且在下一次财报日之前）；"
        f"截止日后本期不再新卖，未到的张数记为缺口。名字之间按 {ASOF_S} 持仓市值从大到小，同一天内按“序”（表 0.2）。",
        f"4. **被行权（P12）。** {r('P12')}（前提：K 是交易系统认可的减仓价位）。到期后下一交易日开盘前查看持仓与活动报表。",
        f"5. **权利金循环（P13）。** {r('P13')}。成交后记下实际成交价，替换循环门槛里的入场价。",
        "6. **估值停止（P14）。** 新卖出前用实时最后成交价对照当天的估值停止价（第 1 条）；目标价或一致预期有变时当天的停止价按第 0 条 (b) 用 `--reprice` 加当日输入重算，申报按第 0 条 (c) 重跑。已卖出的 call 不因此买回。",
        f"7. **除息（P15）。** {r('P15')}。",
        f"8. **财报、解禁与公司活动（P16）。** {r('P16')}。财报公布后到所持 call 到期之前，不在同一名字加卖。",
    ]
    return "\n".join(out)


def stop_cell(t):
    if not has_stop(t):
        return "一半现价以上没有"
    return Cat("{}（{}；{}）", EK(VS(t, "stop_px"), "f2"), EK(VS(t, "stop_vs_S"), "sp1"), EK(VS(t, "changes"), "raw"))


def t_mgmt():
    tb = Table("表 5.1", "持仓管理触发点（全部名字；估值停止价为 V1–V5 逐价重算，复核后偏贵的名字按复核口径；其余见 management.csv）",
               ["名字", "本期", "循环门槛（ask ≤）", "最后可循环日", "估值停止价（相对现价；改变的项）", "下一次除息", "下一次财报（状态）", "所选到期",
                "财报日变化时", "已排定活动"])
    sells = sell_names()
    for t in EIGHTEEN:
        w = {"ticker": t}
        if t in defer_names():
            tb.add([E(MGT, w, "ticker", "raw"), E(MGT, w, "action", "raw"), "不适用（推迟开仓）", "不适用", stop_cell(t),
                    exdiv_cell(t), Cat("{}（{}）", E(MGT, w, "next_earnings", "date"), E(MGT, w, "earnings_status", "raw")),
                    "推迟开仓，见表 2.8", Cat("{}", E(MGT, w, "earnings_rule", "raw")), E(MGT, w, "scheduled_events", "raw")])
            continue
        if t in sells:
            c0 = legs(t)[0]
            w0 = W(t, c0)
            cross = _truth(val(REC, w0, "cross_earnings"))
            exp = Cat("{}（{}财报）", E(REC, w0, "expiry", "date"), E(REC, w0, "cross_earnings", "cross"))
            if cross:
                chg = Cat("确认日仍早于 {}：照常；晚于则不再跨财报，按 §5 第 0 条重跑后再卖", E(REC, w0, "expiry", "date"))
            else:
                chg = Cat("确认日早于 {} 则改为跨财报，按 §5 第 0 条重跑后再卖", E(REC, w0, "expiry", "date"))
            tb.add([E(MGT, w, "ticker", "raw"), E(MGT, w, "action", "raw"), E(MGT, w, "recycle_thr", "raw"), E(MGT, w, "recycle_last_date", "raw"),
                    stop_cell(t), exdiv_cell(t), Cat("{}（{}）", E(MGT, w, "next_earnings", "date"), E(MGT, w, "earnings_status", "raw")),
                    exp, chg, E(MGT, w, "scheduled_events", "raw")])
        else:
            tb.add([E(MGT, w, "ticker", "raw"), E(MGT, w, "action", "raw"), "不适用", "不适用", Cat("{}", E(MGT, w, "valuation_stop_rule", "raw")),
                    exdiv_cell(t), Cat("{}（{}）", E(MGT, w, "next_earnings", "date"), E(MGT, w, "earnings_status", "raw")),
                    "不适用", Cat("{}", E(MGT, w, "earnings_rule", "raw")), E(MGT, w, "scheduled_events", "raw")])
    return tb


# ============================================================== §5.2–§5.4（plan 输出 rerun_triggers、v5_rolling_stop、stress、gates）
PRICE_KINDS = ("价格", "目标价", "200 日均线（V5）")


def t_trg():
    tb = Table("表 5.2", f"卖出名字的翻转点（逐项只移动一个输入，其余保持 {ASOF_S} 的值；取自 rerun_triggers.csv。"
               "口径列为用户口径的行决定是否偏贵与停卖，为规格综合（参考）的行只作参考）",
               ["名字 · 口径 · 输入 · 翻转条件", "现值", "项（现在 → 翻转后）", "翻转后结论", "须重跑", "处理"])

    def eo(w, col, fmt):
        return E(TRG, w, col, fmt) if has(TRG, w, col) else "无"
    for t in sell_names():
        for r in rows(TRG, {"ticker": t, "kind": {"ne": "申报"}}, ["kind", "cross_when", "basis"]):
            w = {"ticker": t, "kind": r["kind"], "cross_when": r["cross_when"], "basis": r["basis"]}
            v = E(TRG, w, "value_now", "f2" if r["kind"] in PRICE_KINDS else "p1") if has(TRG, w, "value_now") else "无"
            if not has(TRG, w, "lens"):
                lens = "无"
            elif r["kind"] == "价格":
                lens = Cat("{}（{}）", E(TRG, w, "lens", "raw"), E(TRG, w, "note", "raw"))
            else:
                lens = Cat("{}：{} → {}", E(TRG, w, "lens", "raw"), E(TRG, w, "lens_now", "raw"), E(TRG, w, "lens_after", "raw"))
            tb.add([Cat("{} · {} · {} · {}", E(TRG, w, "ticker", "raw"), E(TRG, w, "basis", "raw"), E(TRG, w, "kind", "raw"), E(TRG, w, "cross_when", "raw")),
                    v, lens, eo(w, "verdict_after", "raw"), E(TRG, w, "rerun_required", "yn"), E(TRG, w, "action", "raw")])
    return tb


def blk_rerun():
    sells = sell_names()
    t0 = sells[0]
    out = [f"逐项把一个价格以外的输入移到翻转点、其余保持 {ASOF_S} 的值（含 {ASOF_S} 收盘价），重算你的口径的合理中点与结论，规格五项与综合另列作参考。价格本身的翻转点就是估值停止价。"
           f"下单日的现价与 {ASOF_S} 不同，翻转点随之移动，所以门槛只说明 {ASOF_S} 时离翻转还有多远：卖出名字的平均目标价、一致预期与均线有变时，"
           "不论是否过门槛，都用 `--reprice` 加当日输入按实时现价重算当天的停止价（§5 第 0 条 (b)），不必重跑；“须重跑”为是的行与末段的申报才先重跑再卖。"
           "全部名字的门槛在 `research/cc14/sell/plan/rerun_triggers.csv`；均线与一致预期只进入规格综合（参考），不决定停卖。", "",
           table("t_trg", t_trg), ""]
    segs = []
    for r in rows(TRG, {"ticker": t0, "kind": "申报"}, ["input"]):
        w = {"ticker": t0, "kind": "申报", "input": r["input"]}
        segs.append(f"{pc('trg.f.' + r['input'], TRG, w, 'input', 'raw')}：{'须重跑' if _truth(val(TRG, w, 'rerun_required')) else '不必重跑'}"
                    f"（{pc('trg.fn.' + r['input'], TRG, w, 'note', 'raw')}）")
    out.append("**申报。** " + "；".join(segs) + "。卖出名字都按 8-K；外国申报人的 6-K 门槛见同一文件。"
               "财报日由公司确认或改变、或财报已公布，按 §5 第 0 条 (e) 处理。")
    ex = sorted(set(r["ticker"] for r in rows(REX, {}, ["ticker"])), key=lambda t: EIGHTEEN.index(t))
    if ex:
        out += ["", f"**目标价变化的算例（`research/cc14/sell/plan/reprice_examples.csv`）。** 每个卖出名字（含推迟开仓的）在第一个下单日、现价 = {ASOF_S} 收盘，"
                f"把平均目标价下调与上调 {pc('rex.shift', REX, {'ticker': ex[0], 'pt_shift': {'gt': 0}}, 'pt_shift', 'p0')}（目标价中位数不变），用 `--pt` 重算你的口径下的合理中点与停止价，对照不加 `--pt`："
                + "；".join(rex_seg(t, "rex." + t) for t in ex) + "。目标价变了而不加 `--pt`，停止价仍按旧目标价算。"]
    return "\n".join(out)


def rex_seg(t, k):
    """reprice_examples.csv 一个名字的写法（两行：平均目标价下调、上调 20%；数字逐条登记）。"""
    out = []
    for j, sh in enumerate(sorted(float(r["pt_shift"]) for r in rows(REX, {"ticker": t}, ["pt_shift"]))):
        w = {"ticker": t, "pt_shift": sh}
        kk = f"{k}.{j}"
        s1 = _truth(val(REX, w, "sell_with"))
        out.append(f"{'下调' if sh < 0 else '上调'}到 {pc(kk + '.p1', REX, w, 'pt_new', 'f2')}，合理中点 {pc(kk + '.m1', REX, w, 'fair_mid_with', 'f2')}、"
                   f"停止价 {pc(kk + '.s1', REX, w, 'stop_with', 'f2')}，{'照卖' if s1 else '停止卖新的'}")
    w0 = {"ticker": t, "pt_shift": min(float(r["pt_shift"]) for r in rows(REX, {"ticker": t}, ["pt_shift"]))}
    return (f"{pc(k + '.t', REX, w0, 'ticker', 'raw')} {pc(k + '.d', REX, w0, 'asof', 'raw')} 平均目标价 {pc(k + '.p0', REX, w0, 'pt_plan', 'f2')}"
            f"（不加 `--pt` 时合理中点 {pc(k + '.m0', REX, w0, 'fair_mid_without', 'f2')}、停止价 {pc(k + '.s0', REX, w0, 'stop_without', 'f2')}）："
            + "，".join(out))


def t_roll():
    tb = Table("表 5.3", f"停止价由 V5 决定的名字：当天的停止价（现价与复权价保持 {ASOF_S} 不变，每天把新收盘计入均线与一年前价；取自 `research/cc14/sell/plan/v5_rolling_stop.csv`）",
               ["名字 · 日期", "均线（复权）", "均线 × 倍数（报价）", "一年涨幅条件对应价", "当天停止价（决定项）", f"{ASOF_S} 收盘价下"])
    for r in rows(ROLL, {}, ["ticker", "date", "verdict_at_px"]):
        w = {"ticker": r["ticker"], "date": r["date"]}
        tail = "，可卖" if r["verdict_at_px"] == "偏贵" else "，不高于当天停止价，停止"
        tb.add([Cat("{} · {}", E(ROLL, w, "ticker", "raw"), E(ROLL, w, "date", "raw")), E(ROLL, w, "sma200_adj", "f2"),
                E(ROLL, w, "stop_rule_1p4_sma", "f2"), E(ROLL, w, "ret_cond_px", "f2"),
                Cat("{}（{}）", E(ROLL, w, "stop_px", "f2"), E(ROLL, w, "stop_lens", "raw")),
                Cat("{} 综合{}" + tail, E(ROLL, w, "assumed_px", "f2"), E(ROLL, w, "verdict_at_px", "raw"))])
    return tb


def blk_roll():
    if not rows(ROLL, {}, ["ticker"]):
        return "本期没有停止价由 V5 决定的名字。"
    P_ = ["parameters"]
    sw = rows(ROLL, {"stop_lens": {"ne": "V5"}}, ["ticker", "date"])
    out = [f"{pc('roll.l', ROLL, {}, 'ticker', 'raw', 'list')} 的停止价由 V5 决定。V5 的条件是复权价不低于 {pj('vam.v5sma', VAM, P_ + ['v5_sma'], 'i')} 日均线的 "
           f"{pj('vam.v5m', VAM, P_ + ['v5_mult'], 'f1')} 倍，且相对 {pj('vam.v5rs', VAM, P_ + ['v5_ret_sessions'], 'i')} 个交易日前的涨幅不低于 "
           f"{pj('vam.v5r', VAM, P_ + ['v5_ret'], 'p0')}。均线每个交易日随新收盘变，V5 的翻转价 = 均线 × 倍数（复权价折成报价）每天不同；当天的停止价按五项重算，取综合不再偏贵的最高价，"
           "均线 × 倍数升过另一项的翻转价时改由那一项决定。下单日用 "
           "`src/cc14/sell/plan.py --reprice T=现价 --asof 当日` 取当天的值（实际收盘到前一交易日，缺的按最后收盘投影；可用 `--sma` 输入券商显示的均线），"
           "现价不高于当天的停止价时它只打印停止。下表是现价不变时的投影。", "", table("t_roll", t_roll), ""]
    if sw:
        f_ = {}
        for r in sw:
            f_.setdefault(r["ticker"], r["date"])
        out.append("均线 × 倍数升到另一项的翻转价以上的日子，停止价改由那一项决定：" + "；".join(
            f"{pc('roll.sw.' + t, ROLL, {'ticker': t, 'date': d}, 'ticker', 'raw')} {pc('roll.swd.' + t, ROLL, {'ticker': t, 'date': d}, 'date', 'raw')} 起由 "
            f"{pc('roll.swl.' + t, ROLL, {'ticker': t, 'date': d}, 'stop_lens', 'raw')} 决定" for t, d in f_.items()) + "。")
    gone = rows(ROLL, {"verdict_at_px": {"ne": "偏贵"}}, ["ticker", "date"])
    if gone:
        first = {}
        for r in gone:
            first.setdefault(r["ticker"], r["date"])
        out.append("现价不变时当天已不高于停止价、停止卖新的：" + "；".join(
            f"{pc('roll.g.' + t, ROLL, {'ticker': t, 'date': d}, 'ticker', 'raw')} 自 {pc('roll.gd.' + t, ROLL, {'ticker': t, 'date': d}, 'date', 'raw')} 起"
            f"（当天须高于 {pc('roll.gp.' + t, ROLL, {'ticker': t, 'date': d}, 'stop_px', 'f2')} 才可卖）" for t, d in first.items()) + "。")
    return "\n".join(out)


STRAT = "research/STRATEGY_CC14.md"
GATES = ("G1", "G2", "G3", "G4", "G5")
STRAT_D11 = "D11 由你决定，规格建议 25 bp（4,075,888 美元）"
STRAT_GATE = "任何一条不满足，结论写“不可执行”，模型数字照常输出"


def d11_ph():
    return pj("plm.d11", PLM, ["params", "stress", "d11_bp"], "f0")


def far_legs(t):
    """该名字行权价最高（最远）与最低（最近）的两腿（只决定写哪两腿）。"""
    L = sorted(legs(t), key=lambda c: float(val(REC, W(t, c), "strike")))
    return L[-1], L[0]


def multi_leg_names():
    """有两腿及以上的卖出名字（只决定写法；单腿名字无从比较远近）。"""
    return [t for t in sell_names() if len(legs(t)) >= 2]


def far_monotone():
    """每个有两腿及以上的卖出名字：上限张数行的每张压力损失随行权价升高而严格下降（只决定措辞）。"""
    if not multi_leg_names():
        return False
    for t in multi_leg_names():
        L = sorted(legs(t), key=lambda c: float(val(REC, W(t, c), "strike")))
        xs = [float(val(STR, {"contract": c, "level": "上限"}, "loss_per_contract")) for c in L]
        if any(b >= a for a, b in zip(xs, xs[1:])):
            return False
    return True


def gate_status(t, g):
    return str(val(GTS, {"ticker": t, "gate": g}, "status"))


def gates_common():
    """每个卖出名字状态都是待确认或未过的闸门（只决定写法）。"""
    return [g for g in GATES if all(gate_status(t, g) in ("pending", "fail") for t in card_names())]


def gates_na_all():
    """对每个卖出名字都不适用的闸门。"""
    return [g for g in GATES if all(gate_status(t, g) == "not_applicable" for t in card_names())]


def gate_desc_ph(g):
    return pc(f"gt.{g}.d", GTS, {"in_sell_list": True, "gate": g}, "gate_desc", "raw", "list")


def STRAT_GATE_RULE_SENT():
    return f"`research/STRATEGY_CC14.md` §4.2：{pt('cc.gate', STRAT, STRAT_GATE, ['表 4.1 执行前闸门'])}；本计划按此，闸门未确认的名字不下单，表中数字只作准备。"


def t_str():
    tb = Table("表 5.4", "单名压力损失（名字合计；取自 stress.csv；默认名字预算按 D11 的规格建议值计）",
               ["名字 · 张数档", "张数", "覆盖", "压力损失 美元", "占 13F 总市值 bp", "默认名字预算 美元（层）", "损失 ÷ 默认名字预算（倍）",
                "损失 ÷ 默认名字预算（十四只分母，倍）", "使损失等于名字预算所需的 D11 bp"])
    for t in sell_names():
        for lv in ("下限", "上限"):
            w = {"ticker": t, "contract": "名字合计", "level": lv}
            tb.add([Cat("{} · {}", E(STR, w, "ticker", "raw"), E(STR, w, "level", "raw")), E(STR, w, "n_contracts", "i"), E(STR, w, "cover", "p1"),
                    E(STR, w, "loss_usd", "i"), E(STR, w, "loss_bp", "f2"),
                    Cat("{}（{} 层）", E(STR, w, "name_budget_usd", "i"), E(STR, w, "layer", "raw")),
                    E(STR, w, "share_of_budget", "f1"), E(STR, w, "share_of_budget_14", "f1"), E(STR, w, "d11_required_bp", "f1")])
    return tb


def t_strl():
    tb = Table("表 5.5", "各腿的压力涨幅与每张损失（取自 stress.csv，上限张数行；同一名字内按行权价从远到近）",
               ["合约", "档", "交易日", "R_own", "R_pool", "R_stress（来源）", "压力现价", "每张损失 美元", "上限张数", "该腿损失 美元"])
    for t in sell_names():
        for c in sorted(legs(t), key=lambda c: -float(val(REC, W(t, c), "strike"))):
            w = {"contract": c, "level": "上限"}
            tb.add([E(STR, w, "contract", "raw"), E(REC, W(t, c), "tier", "raw"), E(STR, w, "N", "i"), E(STR, w, "R_own", "f3"), E(STR, w, "R_pool", "f3"),
                    Cat("{}（{}）", E(STR, w, "R_stress", "f3"), E(STR, w, "R_source", "raw")), E(STR, w, "S_stress", "f2"),
                    E(STR, w, "loss_per_contract", "i"), E(STR, w, "n_contracts", "i"), E(STR, w, "loss_usd", "i")])
    return tb


def far_sentence():
    """远档降低压力：每名最远与最近两腿的每张损失、两者之比，以及上限张数全部按最远一腿计时的名字压力（只作规模对照）。"""
    segs = []
    for t in multi_leg_names():
        cf, cn = far_legs(t)
        wf, wn = {"contract": cf, "level": "上限"}, {"contract": cn, "level": "上限"}
        wt = {"ticker": t, "contract": "名字合计", "level": "上限"}
        k = f"far.{t}"
        allfar = ck("div", ck("mul", cs(STR, wf, "loss_per_contract"), cs(STR, wt, "n_contracts")), cs(STR, wt, "name_budget_usd"))
        segs.append(f"{t}：最远一腿 {pc(k + '.cf', STR, wf, 'contract', 'raw')} 每张 {pc(k + '.lf', STR, wf, 'loss_per_contract', 'i')} 美元，"
                    f"最近一腿 {pc(k + '.cn', STR, wn, 'contract', 'raw')} 每张 {pc(k + '.ln', STR, wn, 'loss_per_contract', 'i')} 美元"
                    f"（前者为后者的 {pk(k + '.r', ck('div', cs(STR, wf, 'loss_per_contract'), cs(STR, wn, 'loss_per_contract')), 'p0')}）；"
                    f"上限张数全部按最远一腿计为默认名字预算的 {pk(k + '.all', allfar, 'f1')} 倍，现行分配为 "
                    f"{pc('st.sh.' + t, STR, wt, 'share_of_budget', 'f1')} 倍")
    single = [t for t in sell_names() if t not in multi_leg_names()]
    if far_monotone():
        head = ("- **远档降低压力。** 同一名字内各腿的压力现价相同，每张损失 = [(压力现价 − K)⁺ − p·e^(rT) + 费用] × 每张股数，K 越高赔付越少；"
                "本期有两腿及以上的名字都是行权价越远，每张压力损失越低" + (f"（{lst('', single)} 只有一腿，不比较）" if single else "") + "：")
    else:
        head = "- **各腿的每张压力损失**（不是每个名字都随行权价单调，见表 5.5）："
    return (head + "；".join(segs) + "。把张数从近档移到远档会降低名字压力，覆盖不变；现行分配按 P07 分到各档（单一行权价不超过总张数的 "
            + pj("plm.mls", PLM, ["params", "max_leg_share"], "p0") + "），全放最远一腿不符合这条，上面的倍数只作规模对照。")


def blk_sizing():
    st = ["params", "stress"]
    out = ["只作规模信息，不是不卖的理由。压力口径同 cc14（`research/STRATEGY_CC14.md` §2.9、§4.6）：R_stress = max(本股自 "
           f"{pj('plm.rown', PLM, st + ['r_own_start'], 'date')} 起同长度最大对数涨幅 R_own，模型 B 在零漂移下的 {pj('plm.q', PLM, st + ['q'], 'p1')} 分位 R_pool)；"
           "每腿损失 = [(S·e^R − K)^+ − p·e^(rT) + 费用] × 每张股数 × 张数，p 取挂单最低价。名字预算 = D11 × 13F 总市值 "
           f"{pj('plm.f13', PLM, st + ['fund_13f_total'], 'i')} 美元 × 该名字持仓市值 ÷ A、B 层持仓市值合计（层按 positions.csv，十八只）；"
           "C 层名字在 cc14 规则下没有预算，这里按同一公式外推；另列按 cc14 十四只 A、B 层分母的对照。", "",
           f"- **D11 待你决定。** D11 是组合压力限额，`research/STRATEGY_CC14.md` §4.6 写明：{pt('cc.d11', STRAT, STRAT_D11, ['名字预算'])}；"
           f"同文 §0.5 第 1 项把它列为待你决定的事项。下表按规格建议的默认值 D11 = {d11_ph()} bp 计算，倍数只说明规模，不改变本计划的张数；"
           "表中最后一列是使名字预算恰好等于该压力损失所需的 D11。",
           far_sentence(), "",
           table("t_str", t_str), "", table("t_strl", t_strl)]
    return "\n".join(out)


def t_gates():
    tb = Table("表 5.6", "执行前闸门（卖出名字逐名，只列适用的闸门，不适用的见表下；取自 gates.csv，来源 research/cc14/screen 与 research/cc14/facts 的 gates.csv）",
               ["名字 · 闸门", "内容", "状态", "阻断下单", "确认人", "所需执行账户股数 下限 / 上限"])
    for t in card_names():
        for g in GATES:
            w = {"ticker": t, "gate": g}
            if gate_status(t, g) == "not_applicable":
                continue
            st = E(GTS, w, "status_zh", "raw")
            need = (Cat("{} / {}", E(GTS, w, "need_shares_lo", "i"), E(GTS, w, "need_shares_hi", "i")) if has(GTS, w, "need_shares_lo")
                    else ("推迟开仓，按开仓日重跑后的张数" if (g == "G1" and t in defer_names()) else "不适用"))
            tb.add([Cat("{} · {}", E(GTS, w, "ticker", "raw"), E(GTS, w, "gate", "raw")), E(GTS, w, "gate_desc", "raw"), st,
                    E(GTS, w, "blocks_execution", "yn"), E(GTS, w, "confirm_by", "raw") if has(GTS, w, "confirm_by") else "不适用", need])
    return tb


def user_gate_sentence():
    """按用户 09-28 结论另需的闸门（只在改按用户口径时相关）。"""
    ut = list(dict.fromkeys(r["ticker"] for r in rows(REC, {"scenario": USERS}, ["ticker"])))
    common_ = set(gates_common())
    segs = []
    for t in ut:
        w = {"ticker": t, "status": ["pending", "fail"]}
        if not rows(GTS, w, ["gate"]):
            continue
        s = f"{t} {pc(f'gtu.{t}.l', GTS, w, 'gate', 'raw', 'list')}（{pc(f'gtu.{t}.s', GTS, w, 'status_zh', 'raw', 'list')}）"
        extra = [r["gate"] for r in rows(GTS, w, ["gate"]) if r["gate"] not in common_]
        for g in extra:
            wg = {"ticker": t, "gate": g}
            s += (f"，其中 {g}：{pc(f'gtu.{t}.{g}.d', GTS, wg, 'gate_desc', 'raw')}，确认人 {pc(f'gtu.{t}.{g}.c', GTS, wg, 'confirm_by', 'raw')}"
                  f"（核实日 {pc(f'gtu.{t}.{g}.dt', GTS, wg, 'date_checked', 'raw')}）")
        segs.append(s)
    if not segs:
        return ""
    return "- **改按用户 09-28 结论时（§4." + str(len(card_names()) + 2) + "，未采用）另需的闸门。** " + "；".join(segs) + "。"


def blk_gates():
    sells = sell_names()
    out = ["G1–G5 是 cc14 的执行前闸门，" + STRAT_GATE_RULE_SENT()
           + f"状态取自 cc14 筛选与核实阶段（核实日 {pc('gt.dt', GTS, {'in_sell_list': True}, 'date_checked', 'raw', 'list')}），由 `research/cc14/sell/plan/gates.csv` 逐名汇总；"
           f"13F 股数只用于研究，G1 按执行账户的实时持仓核对，G5 要求每张单的报价取自 IB 界面（本文的 {ASOF_S} 报价只作准备）。", ""]
    out.append(table("t_gates", t_gates))
    out.append("")
    na = gates_na_all()
    if na:
        out.append(f"- 对每个卖出名字都不适用的：{pc('gt.na', GTS, {'in_sell_list': True, 'gate': na}, 'gate', 'raw', 'list')}"
                   f"（{pc('gt.nae', GTS, {'in_sell_list': True, 'gate': na}, 'evidence', 'raw', 'list')}）。")
    u = user_gate_sentence()
    if u:
        out.append(u)
    return "\n".join(out)


def gate_card(t, k):
    """卡片里的执行前闸门一段（G1–G5 逐条；不适用的合在一起）。"""
    segs, na = [], []
    for g in GATES:
        w = {"ticker": t, "gate": g}
        kk = f"{k}.{g}"
        if gate_status(t, g) == "not_applicable":
            na.append(pc(kk + ".ev", GTS, w, "evidence", "raw"))
            continue
        s = f"{g} {pc(kk + '.d', GTS, w, 'gate_desc', 'raw')}：{pc(kk + '.st', GTS, w, 'status_zh', 'raw')}"
        if has(GTS, w, "need_shares_lo"):
            s += (f"，执行账户实时股数须不少于 {pc(kk + '.lo', GTS, w, 'need_shares_lo', 'i')} / {pc(kk + '.hi', GTS, w, 'need_shares_hi', 'i')} 股"
                  f"（下限 / 上限张数 × 每张股数；13F 的 {pc(k + '.sh', CHG, {'ticker': t}, 'shares_13f', 'i')} 股只用于研究）")
        if has(GTS, w, "confirm_by"):
            s += f"，确认人：{pc(kk + '.cb', GTS, w, 'confirm_by', 'raw')}"
        segs.append(s)
    out = "**执行前闸门（§5.5）。** " + "。".join(segs) + "。"
    if na:
        out += "不适用：" + "；".join(na) + "。"
    if rows(GTS, {"ticker": t, "status": ["pending", "fail"], "blocks_execution": True}, ["gate"]):
        out += "待确认的闸门确认前，该名字不下单。"
    return out


def rerun_card(t, k):
    """卡片里的重跑门槛一段（取自 rerun_triggers.csv 与 reprice_examples.csv；价格本身的门槛就是停止价）。
    用户 2026-10-04 决定后，是否偏贵与停卖都按 ±10% 口径（rerun_triggers.csv 的 governs = True 行）；规格综合的各行只作参考（表 5.2）。"""
    w = {"ticker": t, "kind": "目标价", "governs": True}
    s = (f"**重跑门槛（§5.2）。** 你的 ±{band_ph()} 口径下，价格以外只有平均目标价进入（分析师目标价家族）：平均目标价"
         f"{pc(k + '.trg.pt', TRG, w, 'cross_when', 'raw')}时结论为{pc(k + '.trg.ptv', TRG, w, 'verdict_after', 'raw')}（表 5.2）。"
         "目标价有变时用 `--reprice` 加 `--pt`（中位数 `--ptmed`）重算合理中点与当天停止价，不必重跑；"
         "一致预期与均线只影响规格综合（参考），不决定停卖。")
    if rows(REX, {"ticker": t}, ["ticker"]):
        s += "算例：" + rex_seg(t, k + ".rex") + "（§5.2）。"
    s += "§5.2 所列的申报公布时须按 §5 第 0 条重跑" + ("，含估值复核。" if is_rc(t) else "。")
    return s


def roll_card(t, k):
    """停止价由 V5 决定的名字：随 200 日均线每日变的停止价（取自 v5_rolling_stop.csv）。"""
    if not rows(ROLL, {"ticker": t}, ["date"]):
        return ""
    w = {"ticker": t}
    s = (f"停止价由 V5 决定，随 {SMA()} 日均线每日变：现价不变时 {pc(k + '.rd0', ROLL, w, 'date', 'raw', 'minstr')} 到 "
         f"{pc(k + '.rd1', ROLL, w, 'date', 'raw', 'maxstr')} 的投影为 {pc(k + '.rs0', ROLL, w, 'stop_px', 'f2', 'min')} 到 "
         f"{pc(k + '.rs1', ROLL, w, 'stop_px', 'f2', 'max')}（表 5.3）")
    gone = rows(ROLL, {"ticker": t, "verdict_at_px": {"ne": "偏贵"}}, ["date"])
    if gone:
        d = gone[0]["date"]
        s += (f"，其中 {pc('roll.gd.' + t, ROLL, {'ticker': t, 'date': d}, 'date', 'raw')} 起当天停止价已不低于 {ASOF_S} 收盘价"
              f"（当天须高于 {pc('roll.gp.' + t, ROLL, {'ticker': t, 'date': d}, 'stop_px', 'f2')} 才可卖）")
    s += f"；下单日用 `src/cc14/sell/plan.py --reprice {t}=<现价> --asof <下单日>` 取当天的值。"
    return s


# ============================================================== §6
def blk_risks():
    wc = adopted({"status": "推荐", "cross_earnings": True})
    cross = list(dict.fromkeys(r["ticker"] for r in rows(REC, wc, ["ticker"])))
    wb = {"borderline": True, "verdict": "偏贵"}
    bl = list(dict.fromkeys(r["ticker"] for r in rows(CMP, wb, ["ticker"])))
    wcst = _coef("const")
    out = [
        "- " + pt("pl.r1", PLMD, "底价用模型 A（σ_P、财报跳空、μ = r）。σ_P 低估时底价偏低；cc14 发现近两年 σ_P 与跳空都被低估（STRATEGY_CC14 §0.1），按本底价成交不保证不低于事后的公允价。"),
        "- " + pt("pl.r2", PLMD, "已有研究的结论不变（本计划不再讨论值不值得卖）：按 bid 卖出对冲后平均 −4.98 个波动率点 [−7.75, −2.08]（cc14-rich A1，合并）；36–52 天卖 call 减在 K 挂限价单 T3 +0.16% [−0.41%, +0.72%]；INTC 在 T 研究中 CC − LMT 为负的组合 6/6。"),
        "- 财报：所选到期跨财报的 " + (pc("l.cross.True", REC, wc, "ticker", "raw", "list") + "（财报日状态："
                                    + "、".join(f"{t} {pc('earnst.' + t, NXE, {'ticker': t}, 'status', 'est')}" for t in cross) + "）" if cross else "无")
        + f"。跨财报标记与底价中的跳空都按 {ASOF_S} 时点的财报日，日期为估计的在公司公布后须重算。",
        ("- 估值边界（规格综合，参考）：" + pc("l.bl", CMP, wb, "ticker", "raw", "list") + " 的综合结论在临界条件翻转或换一种口径时会变（§2.3）。"
         if bl else "- 估值边界（规格综合，参考）：偏贵名单中没有临界条件翻转就会改变综合结论的名字（§2.3）。")
        + f"你的口径的停止价离现价近的：" + ("、".join(f"{t} {pc(f'risk.sv.{t}', MGT, {'ticker': t}, 'valuation_stop_vs_S', 'sp1')}"
                                             for t in sell_names() if abs(float(val(MGT, {'ticker': t}, 'valuation_stop_vs_S'))) < 0.05) or "无")
        + "（现价跌到停止价即停止卖新的；合理中点按 " + ASOF_S + " 的四类估值固定，只随目标价与申报变）。"
        + (f"另：{'、'.join(stale_chains())} 的期权报价不是 {ASOF_S} 收盘（§1.1），这几只的曲面、底价与推荐须在重抓后重跑。" if stale_chains() else ""),
        f"- 估值方法：V2 回归的调整 R² {pc('v2.ar2', PRC2, wcst, 'adj_r2', 'f3')}，近似于相对同业平均倍数；V3 只投贵或中性票；"
        "合理价区间与高估幅度随一致预期的衰减假设变化（表 2.5）。"
        + pt("va.r1", VAMD, "V3 的稳态利润率从第 1 年起适用，对亏损或资本开支大的名字偏有利于现价（g* 偏低、DCF 价偏高）") + "；"
        + pt("va.r2", VAMD, f"一致预期与目标价只有 {ASOF_S} 后的一个 yfinance 快照，无法按历史时点检验 V4") + "。",
        ("- 估值复核：" + "；".join(f"{t} 按{RC_SRC}" + ("卖" if t in rc_names() else "列入卖出名单（推迟开仓）")
                                   + f"，复核四个家族从 {pk('rc.famlo.' + t, rc_fam_over(t, 'min'), 'sp0')} 到 {pk('rc.famhi.' + t, rc_fam_over(t, 'max'), 'sp0')}，"
                                   + ("偏贵的方向较确定、幅度不确定" if str(val(RCK, {'ticker': t}, 'grid_stability')) == "稳健"
                                      else f"网格中不稳健（{pc(f'rck.{t}.uo', RCK, {'ticker': t}, 'band_n_overvalued', 'i')} / "
                                           f"{pc(f'rck.{t}.ua', RCK, {'ticker': t}, 'band_n_aggregations', 'i')} 格判高估），离线不远")
                                   for t in rc_sold())
         + "；复核建议的规则改动未采用（§0.4）。" if rc_sold() else "- 估值复核：没有复核后偏贵的名字。"),
        "- 现实口径 P(被行权) 用漂移 μ₁ = r + 截断后 β × 股权风险溢价（表 0.1 下注），对判为偏贵的名字也假设正的超额漂移；μ = r 的数一并列出。",
        "- 行权价未经交易系统核对（§0.4 第 2 条）；替换行权价会改变表 0.1 的价格、张数与 K + p。",
        "- 降价步长沿用 cc14 的规则，偏离规格字面（§3 P10）。",
        "- " + pt("pl.r3", PLMD, "价格表的 mid 用 σ_K 不变重算，没有计入现价变动时曲面的移动；挂单前以 IB 实时报价为准。"),
        "- " + pt("pl.r4", PLMD, f"分批上限用 {ASOF_S} 的成交量估计；各日实际成交量不同，5 日内能到的覆盖会变。"),
        "- 数据来源：一致预期、目标价与日价格用 yfinance（" + pj("vam.yf", VAM, ["yf_http_note"], "raw")
        + "）；SEC 请求的 User-Agent 邮箱只从 `config/sec_contact.local` 读取，不写进输出。启用任何每日脚本之前，数据源须先经法务确认（`CLAUDE.md` §5）。",
        "- 张数按 13F（2026-06-30）股数；执行须用执行账户的实时持仓（`CLAUDE.md` 待确认事项第 1 条）。",
        "- 被行权不算应税事件是用户陈述，待税务顾问确认（`CLAUDE.md` 登记表）。",
    ]
    return "\n".join(out)


# ============================================================== 表 0.1 注与 §7
OPMD = f"{S}/options/OPTIONS.md"


def blk_rec_note():
    sells = sell_names()
    wv = {"ticker": sells}
    out = [
        "- “K + p 相对合理价上沿”是 K + p 相对上沿的幅度，为正表示被行权时的有效卖出价在估值上沿之上；上沿是哪一个视角写在括号里（V2 的解释力见 §2.1，敏感性见表 2.5）。",
        "- P(被行权) 的三个口径。" + pt("op.rn", OPMD, "风险中性 P(被行权) = N(d2)", ["合约 IV σ_K"]) + "。现实 μ₁："
        + pt("op.real", OPMD, "模型 A（σ_P、跳空、股息），μ = μ1 = r + clip(β, 0.8, 2.0)·5%", ["现实口径 P(被行权)"])
        + f"，本期所选名字的 μ₁ 为 {pc('vol.mu.lo', VOL, wv, 'mu1', 'p2', 'min')} 到 {pc('vol.mu.hi', VOL, wv, 'mu1', 'p2', 'max')}；现实 μ = r 把漂移换成 r。"
        + "r 是期权阶段的短端利率：" + pt("op.r", OPMD, md_quote(OPMD, r"r = [\d.]+%（\^IRX \d{4}-\d{2}-\d{2} 贴现率 [\d.]+% 换算的连续复利）"), ["无风险利率"])
        + f"；估值 V3 的 r 是长端 ^TNX {pj('vam.r', VAM, ['rate', 'r'], 'p2')}，两者口径不同。",
        f"- 起点是 {ASOF_S} mid 向上取到最小变动价位；{ASOF_S} bid 只作参考，实时下单按 §5 第 2 条；降价步长、次数与时刻取自 `research/cc14/sell/plan/recommendations.csv` 的 step、n_steps、step_times。",
    ]
    if defer_names():
        out.append(f"- 推迟开仓的 {lst('', defer_names())} 不在表 0.1、表 0.2 中：本期 {ASOF_S} 窗口没有可下单的交易日（§0.1、§2.7），参考腿见表 2.8，开仓前先重跑本计划。")
    return "\n".join(out)


def blk_t03_note():
    return ("综合是计票结果；“现价 ÷ 合理价中点 − 1”与“合理价上沿 ÷ 下沿”只作参考，不参与判定。上沿超过下沿两倍的标“区间宽”，"
            "这类区间对价格的约束弱。" + ("“复核”是估值复核的结论（§2.7）；复核为偏贵、本项综合不是偏贵的名字按复核的合理价卖（" + RC_SRC + "）。" if rc_tickers() else "")
            + (f"“推迟开仓”是列入卖出名单、但已排定活动使 {ASOF_S} 窗口内没有可下单交易日的名字，参考腿见表 2.8。" if defer_names() else ""))


def _derived_notes():
    out = []
    no_stop = [t for t in sell_names() if not has(MGT, {"ticker": t}, "valuation_stop_px")]
    out.append("- 逐价估值停止价（§2.1 末条）与逐腿下单顺序（表 0.2、§5 第 3 条）取自 `research/cc14/sell/plan/management.csv` 与 "
               "`research/cc14/sell/plan/schedule.csv`；`src/cc14/sell/verify_sell_doc.py` 按同一规则独立重算两者并与本文核对"
               + (f"。{lst('', no_stop)} 在一半现价以上没有停止价" if no_stop else "") + "。")
    opm = load_json(OPM)
    h_opt = (opm.get("inputs") or {}).get(CMP)
    h_opt = h_opt if isinstance(h_opt, str) else (h_opt or {}).get("sha256") if isinstance(h_opt, dict) else None
    h_now = hashlib.sha256((ROOT / CMP).read_bytes()).hexdigest()
    if h_opt and h_opt != h_now:
        out.append(f"- 期权阶段（运行 {pj('opm.t', OPM, ['run_at_utc'], 'raw')}）读的 `{CMP}` 早于现行版本（估值运行 {pj('vam.t', VAM, ['started_at_utc'], 'raw')}）；"
                   f"plan 运行清单 fair_range_check 记录两版的合理价上沿一致（fair_hi_match = {pj('plm.frm', PLM, ['fair_range_check', 'fair_hi_match'], 'raw')}）。"
                   "恢复运行清单一致的做法：先重跑 `src/cc14/sell/options.py`，再依次重跑 plan、本文生成与核对。")
    return out


# ============================================================== 组装
def build_content():
    TABLES.clear()
    BLOCKS.clear()
    BLOCKS.update({
        "head": blk_head, "sum": blk_sum, "decide": blk_decide, "refresh": blk_refresh, "events": blk_events, "method": blk_method,
        "names": blk_names, "user": blk_user, "other": blk_other, "principles": blk_principles, "cards": blk_cards,
        "nosell": blk_nosell, "user_rec": blk_user_rec, "proc": blk_proc, "risks": blk_risks, "files": blk_files,
        "rec_note": blk_rec_note, "t03_note": blk_t03_note, "sens": blk_sens,
        "rerun": blk_rerun, "roll": blk_roll, "sizing": blk_sizing, "gates": blk_gates, "recheck": blk_recheck, "uband": blk_uband,
    })
    TABLES.update({"t_rec": t_rec, "t_sched": t_sched, "t_all": t_all, "t_chg": t_chg, "t_val": t_val, "t_lens": t_lens,
                   "t_user": t_user, "t_other": t_other, "t_mgmt": t_mgmt, "t_sens": t_sens})
    return TABLES, BLOCKS


# ============================================================== 渲染
ALLOWED = [
    # 结构编号
    r"§\s?\d+(\.\d+)*", r"表 \d+\.\d+[a-z]?", r"^#+ \d+(\.\d+)*", r"^\s*\d+\. ", r"第 \d+ (条|行|项)",
    # 标签
    r"\bV[1-5](?![0-9])", r"\bP\d{2}(?![0-9])", r"\bA[1-6](?![0-9])", r"\bT[1-4](?![0-9])", r"\bG[1-5](?![0-9])", r"\bD11\b", r"IV30", r"13F", r"cc14",
    r"\bv\d+(\.\d+)?\b", r"\bF5\b", r"N\(d2\)", r"\b(8-K|6-K|20-F|40-F|10-K|10-Q)\b",
    # 日期与时刻
    r"\d{4}-\d{2}-\d{2}", r"(?<![0-9.,+−-])(0[1-9]|1[0-2])-[0-3]\d(?![0-9%])", r"\d{2}:\d{2}",
    # 价格表冲击标签（与 plan 运行清单 params.shocks 对应，核对脚本另查）
    r"S [+−]\d%(?![0-9])",
    # 公式与哈希名
    r"中点 − 1(?![0-9.,%])", r"sha256",
    # 反引号内是路径或命令
    r"`[^`]*`",
]


def residual(text):
    s = text
    for pat in ALLOWED:
        s = re.sub(pat, " ", s, flags=re.M)
    return re.search(r"[0-9]", s) is not None


def expand_blocks(text, blks):
    for _ in range(5):
        found = False

        def sub(m):
            nonlocal found
            found = True
            return blks[m.group(1)]()
        text = re.sub(r"\{\{BLOCK:([^}]+)\}\}", sub, text)
        if not found:
            return text
    raise SystemExit("BLOCK 嵌套过深")


def render(tables, blks):
    tpl = "\n".join(ln for ln in TPL.read_text(encoding="utf-8").splitlines() if not ln.startswith("<!--"))
    tpl = tpl.replace("{{ASOF_D}}", ASOF_D).replace("{{ASOF_S}}", ASOF_S).replace("{{PREV_S}}", PS)   # 模板里的日期随本期
    leftovers = []
    for i, ln in enumerate(tpl.splitlines(), 1):
        if residual(re.sub(r"\{\{[^}]+\}\}", " ", ln)):
            leftovers.append((i, ln.strip()[:120]))
    tpl = expand_blocks(tpl, blks)
    for i, ln in enumerate(tpl.splitlines(), 1):
        if residual(re.sub(r"\{\{[^}]+\}\}", " ", ln)):
            leftovers.append((f"展开后 {i}", ln.strip()[:120]))
    tables_md = {}
    for name in re.findall(r"\{\{TABLE:([^}]+)\}\}", tpl):
        if name not in tables:
            raise SystemExit(f"未定义的表格：{name}")
        if name in tables_md:
            raise SystemExit(f"表格重复引用：{name}")
        tb = tables[name]()
        tables_md[name] = tb.md()
        for txt in tb.static_texts():
            if residual(txt):
                leftovers.append((tb.tid, txt[:120]))
    out_lines, cur, titles = [], "文首", []
    for ln in tpl.splitlines():
        is_head = re.match(r"^(#{1,6}) ", ln) is not None
        new, pos, occ = "", 0, []
        for m in re.finditer(r"\{\{([^}]+)\}\}", ln):
            new += ln[pos:m.start()]
            key = m.group(1)
            if key.startswith("TABLE:"):
                new += tables_md[key[6:]]
            else:
                if key not in REG:
                    raise SystemExit(f"未登记的占位符：{key}")
                anc = anchor_of(new)
                new += REG[key].doc
                occ.append((key, anc, len(new)))
            pos = m.end()
        new += ln[pos:]
        if is_head:
            cur = new.lstrip("#").strip()
            if "；" in cur:
                raise SystemExit(f"标题含“；”（登记表用它分隔出现位置）：{cur}")
            if cur in titles:
                raise SystemExit(f"标题重复：{cur}")
            titles.append(cur)
        for key, anc, end in occ:
            if cur not in REG[key].loc:
                REG[key].loc.append(cur)
            REG[key].anchors.append([cur, anc])
            REG[key].rights.append([cur, right_of(new[end:])])
        out_lines.append(new)
    out = "\n".join(out_lines).rstrip("\n") + "\n"
    if "{{" in out or "}}" in out:
        raise SystemExit("仍有未替换的占位符")
    return out, leftovers


def write_registry(path, doc_path):
    rows_ = [(k, e) for k, e in REG.items() if e.loc]
    unused = [k for k, e in REG.items() if not e.loc]
    head = ["编号", "文档中的写法", "出现位置", "行", "列", "类型", "来源文件", "取值说明", "原始值", "格式", "机读条件", "左侧语境", "右侧语境"]
    esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
    kinds = {}
    for _, e in rows_:
        kinds[e.spec["kind"]] = kinds.get(e.spec["kind"], 0) + 1
    manifest = {
        "script": "src/cc14/sell/doc/build_doc.py",
        "template": "src/cc14/sell/doc/template.md",
        "template_sha256": hashlib.sha256(TPL.read_bytes()).hexdigest(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "spec": "research/cc14/sell/SPEC.md v0.2 §4",
        "doc": doc_path.relative_to(ROOT).as_posix() if doc_path.is_relative_to(ROOT) else str(doc_path),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
        "inputs_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in sorted(USED_FILES)},
        "n_entries": len(rows_), "n_unused_definitions": len(unused),
    }
    md = ["# 文档数字登记（`research/CC14_SELL_PLAN.md`）", "",
          "本文件由 `src/cc14/sell/doc/build_doc.py` 与文档同时生成，不要手改。文档里的每个数字（以及名单、判定、合约等数据文字）都来自下表的一行。",
          "csv 类按筛选条件取唯一一行（或按写明的聚合）再按格式键格式化；json 类按键路径取值；text 类在来源文件中按原文与定位字样找到一行，写法中的数字都须在该行出现；calc 类是两个取值的运算。",
          "“出现位置”是章节标题（行内，多个用“；”分隔）或表号（表格，另给行名与列名）。“机读条件”是 JSON，供 `src/cc14/sell/verify_sell_doc.py` 独立复核。",
          f"“左侧语境”是 JSON 列表，每次出现一项：[章节标题或表号, 写法左边紧挨着的最多 {ANCHOR_LEN} 个字符]（以换行符开头表示从行首或格首起）；"
          f"“右侧语境”逐项对应：[章节标题或表号, 写法右边紧挨着的最多 {RIGHT_LEN} 个字符]（以换行符结尾表示到行尾或格尾）。",
          "",
          f"条目数：{len(rows_)}（" + "，".join(f"{k} {v}" for k, v in sorted(kinds.items())) + "）。", "",
          "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for k, e in rows_:
        cells = [k, e.doc, "；".join(e.loc), e.row, e.col, e.spec["kind"], f"`{e.src_file()}`" if e.spec["kind"] in ("csv", "json", "text") else e.src_file(),
                 e.where_desc(), e.raw_desc(), FMTS[e.fmt][1] if e.fmt else "照录原文或原文中的数字", e.machine(),
                 json.dumps(e.anchors, ensure_ascii=False), json.dumps(e.rights, ensure_ascii=False)]
        md.append("| " + " | ".join(esc(c) for c in cells) + " |")
    md += ["", "## 运行清单", "", "```json", json.dumps(manifest, ensure_ascii=False, indent=1), "```", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(md), encoding="utf-8")
    return len(rows_), unused


DASH_RE = re.compile(r"—|(?<![0-9A-Za-z])–|–(?![0-9A-Za-z])")


def reset():
    REG.clear()
    BLOCKS.clear()
    TABLES.clear()
    USED_FILES.clear()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-doc", default=str(OUT_DOC))
    ap.add_argument("--out-reg", default=str(OUT_REG))
    a = ap.parse_args(argv)
    reset()
    tables, blks = build_content()
    out, leftovers = render(tables, blks)
    if leftovers:
        print(f"模板、BLOCK 或表格静态文字中占位符以外的数字 {len(leftovers)} 处（不在允许清单内），不生成：", file=sys.stderr)
        for i, ctx in leftovers[:80]:
            print(f"  L{i}: {ctx}", file=sys.stderr)
        sys.exit(1)
    bad = [ln for ln in out.splitlines() if DASH_RE.search(ln)]
    if bad:
        print("文档含破折号（— 或不在两个字母数字之间的 –）：", file=sys.stderr)
        for b in bad[:20]:
            print("  ", b[:200], file=sys.stderr)
        sys.exit(1)
    doc_path, reg_path = Path(a.out_doc), Path(a.out_reg)
    doc_path.parent.mkdir(parents=True, exist_ok=True)
    doc_path.write_text(out, encoding="utf-8")
    n, unused = write_registry(reg_path, doc_path)
    print(f"写出 {doc_path}（{len(out.splitlines())} 行），登记 {n} 条 → {reg_path}")
    if unused:
        print(f"注意：定义了但未在文档中使用的登记 {len(unused)} 条：{unused[:40]}")


if __name__ == "__main__":
    main()
