"""verify_rich_doc：cc14-rich 策略文档的数字对账（规格 research/cc14/rich/SPEC.md v0.3 §6）。

对象：research/STRATEGY_CC14_RICH.md；登记表 research/cc14/rich/doc_numbers.md（两者由 src/cc14/rich/doc/build_doc.py 从模板生成）。
本脚本不 import 生成脚本，只按登记表的“机读条件”独立复核：

1. 来源复核：每一条登记从来源现场重算。
   csv：按筛选条件（等值、列表、比较运算、包含）取行，按聚合取值，按格式键重写，须与登记的“文档中的写法”逐字相同；
   json：按键路径取值后同样重写；calc：两个取值做运算后重写（可嵌套；ci0、a1、coalesce 等与生成脚本同名，本文件独立实现）；
   box：从拟合文件与脚本常数（SCORE_DTE、OTM_RANGE）重算线性模型在特征盒上的 ŷ 上界后重写；
   oos：重估判据（最近若干个周首戳、DTE 25–52 的真实候选中条件 (a) 模型部分通过的张数），从样本外预测、面板、A6 选约文件与
   评分代码、规则代码原文里的常数（SCORE_DTE；TOP_SHARE、HIST_MIN、XS、X_TOL）独立重算，不 import 评分代码；
   json 可带聚合 relspread：键路径指向的字典各值取 (最大 − 最小) / 最小；
   text：来源文件中须有一行同时含原文与定位字样，写法中的每个数字都须在该行出现（百分数按 ×100、÷100 也算）。
2. 位置查找：表格条目到“表号 + 行名 + 列名”的单元格里查找；行内条目到登记的每个章节里查找（章节取到下一个同级或更高级标题为止，
   章节内的表格先置空）。查找的是“左侧语境 + 写法 + 右侧语境”逐字相连，写法后面不能紧接其他数字。
3. 未登记数字：文档每一行去掉该位置登记过的写法与允许清单（章节号、表号、标签、日期、档位标签、反引号内容等）后，不得再有阿拉伯数字。
4. 结构：没有残留的 {{占位符}}；没有破折号（— 与不在两个字母数字之间的 –）；标题不重复；登记表条目数与表头声明一致。
5. 反引号里的路径都存在（相对项目根；含 <T>、* 的按通配查找）。
6. 用语（规格 §1、§6 照字面执行）：含“T4”的行必须同时含“T3”；不得出现“增厚收益”“额外收益”；“贵”只能出现在 A1 的行或 A1 表格中，
   其他地方须加引号（“贵”）或写作“最贵”；“卖 call 比挂单更划算”只能作为引号内的条件名称出现；§4 的标题须标“示例，已过期”；
   提到措辞条件的行不得用裸“§6”（本文 §6 是局限与未决事项），须写“规格 §6”或引 §2.3。

输出：research/cc14/V_status_verify_rich_doc.json（status、各类检查计数、失败明细、输入 sha256）。
退出码：0 全部通过；1 有失败。只读：除上述状态文件外不写任何文件。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/verify_rich_doc.py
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
DOC = ROOT / "research" / "STRATEGY_CC14_RICH.md"
REG = ROOT / "research" / "cc14" / "rich" / "doc_numbers.md"
OUT = ROOT / "research" / "cc14" / "V_status_verify_rich_doc.json"
MINUS = "−"
PATH_EXT = (".md", ".csv", ".py", ".json", ".parquet", ".sh", ".txt")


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
    "ci0": {1: "CI 在 0 之上", -1: "CI 在 0 之下", 0: "CI 含 0"},
    "a1m": {1: "贵", 0: "不确定（随自助抽样变化）", -1: "未满足"},
    "a1b": {1: "bid 口径为正", 0: "不确定（随自助抽样变化）", -1: "未满足"},
}
HOLM = {"满足": "通过", "不满足": "不通过", "近阈值": "近阈值"}
DTEREL = {"7–20": "否（短于 DTE 25）", "21–35": "部分", "36–52": "是"}
TIER = {"A": "A", "B": "B", "C": "C", "none": "无持仓"}


def fmt(key, v):
    m = re.fullmatch(r"ap(\d)", key)
    if m:                                       # 绝对值百分数（写法本身表明方向）
        return fnum(abs(float(v)), int(m.group(1)), 100, False, "%")
    m = re.fullmatch(r"(s?)([fp])(\d)", key)
    if m:
        sign, kind, nd = m.group(1) == "s", m.group(2), int(m.group(3))
        return fnum(v, nd, 100 if kind == "p" else 1, sign, "%" if kind == "p" else "")
    if key == "i":
        return fnum(round(float(v)), 0)
    if key == "raw":
        return str(v)
    if key == "date":
        return str(v)[:10]
    if key == "yn":
        return "是" if truth(v) else "否"
    if key == "n":
        return str(len(v))
    if key == "join":
        return "、".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v).replace(" ", "、")
    if key == "g4":
        x = float(v)
        if not math.isfinite(x):
            raise ValueError("非有限值")
        return f"{x:.4g}"
    if key == "y":
        return str(int(round(float(v))))
    if key == "p1s":
        x = float(v)
        if not math.isfinite(x):
            raise ValueError("非有限值")
        return "< 0.0005" if x == 0 else f"{x:.4f}"
    if key in WORDS:
        return WORDS[key][int(v)]
    if key == "holm":
        return HOLM[str(v)]
    if key == "dterel":
        return DTEREL[str(v)]
    if key == "tier":
        return TIER[str(v)]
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
    for col, cond in where.items():
        s = df[col]
        num = pd.to_numeric(s, errors="coerce")
        txt = s.astype(str)
        for i in range(len(df)):
            if not keep[i]:
                continue
            if isinstance(cond, dict):
                for op, x in cond.items():
                    v = num.iloc[i]
                    if op in ("gt", "ge", "lt", "le"):
                        ok = (not pd.isna(v)) and {"gt": v > x, "ge": v >= x, "lt": v < x, "le": v <= x}[op]
                    elif op == "ne":
                        ok = txt.iloc[i] != str(x)
                    elif op == "notna":
                        ok = (not pd.isna(s.iloc[i])) == bool(x)
                    elif op == "contains":
                        ok = str(x) in txt.iloc[i]
                    elif op == "mod5":
                        ok = ((not pd.isna(v)) and abs(math.fmod(float(v), 5.0)) < 1e-9) == bool(x)
                    else:
                        raise ValueError(op)
                    if not ok:
                        keep[i] = False
                        break
            elif isinstance(cond, list):
                keep[i] = txt.iloc[i] in [str(c) for c in cond]
            elif isinstance(cond, bool):
                keep[i] = txt.iloc[i] == str(cond)
            elif isinstance(cond, (int, float)):
                keep[i] = (not pd.isna(num.iloc[i])) and abs(num.iloc[i] - cond) < 1e-9
            else:
                keep[i] = txt.iloc[i] == str(cond)
    return df[keep]


def median(xs):
    ys = sorted(xs)
    n = len(ys)
    return ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2


def finite(x):
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def box_upper(spec):
    """ŷ = 截距 + Σ 系数 ×（x − 均值）/ 标准差，逐特征在取值范围两端取较大者后相加。"""
    rng = {}
    for ln in load_txt(spec["consts"]):
        for name in ("SCORE_DTE", "OTM_RANGE"):
            if ln.startswith(name + " = ("):
                a, b = ln.split("(", 1)[1].split(")", 1)[0].split(",")
                rng[name] = (float(a), float(b))
    fit = load_json(spec["file"])[str(spec["Y"])]
    prep = fit["prep"]
    total = float(fit["intercept"])
    for i, f in enumerate(fit["features"]):
        c = fit["coef"][i]
        if f in prep["clip"]:
            lo, hi = float(prep["clip"][f][0]), float(prep["clip"][f][1])
        elif f[-4:] == "_pct" or f in ("H4_cross", "monthly"):
            lo, hi = 0.0, 1.0
        elif f == "dte":
            lo, hi = rng["SCORE_DTE"]
        elif f == "moneyness":
            lo, hi = rng["OTM_RANGE"]
        else:
            raise KeyError(f"特征 {f} 没有取值范围")
        total += max(c * (x - prep["mean"][f]) / prep["std"][f] for x in (lo, hi))
    return total


def _const(file, name):
    """脚本原文中 `NAME = 值` 一行的值（数、元组或列表，只接受数字字面量）。"""
    for ln in load_txt(file):
        if ln.startswith(name + " = "):
            body = ln.split("=", 1)[1].split("#", 1)[0].strip()
            nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", body)]
            if body[0] in "([":
                return nums
            if len(nums) != 1:
                raise KeyError(f"{file} 中 {name} 不是单个数")
            return nums[0]
    raise KeyError(f"{file} 中找不到 {name}")


_OOS = {}


def oos_value(spec):
    """重估判据：最近 weeks 个 ISO 周（面板 week 列）、DTE 在 SCORE_DTE 内的候选；有本股历史（own_ok）用本股模型，否则有预测时用借用同业模型；
    本股模型通过 = 预测 T1_bid > 0 且此前的样本外预测不少于 HIST_MIN 个、严格低于它的比例不低于 1 − TOP_SHARE（参照：K/S − 1 与最近的 x
    相距不超过 X_TOL 时取 A6 本股模型同 x 的预测，否则取同名、同虚值档、DTE 在 SCORE_DTE 内、有本股历史的样本外预测，都只取 t 之前）；
    借用同业模型通过 = 预测 T1_bid > 0。shift（测试用）只加在被评候选的预测上。"""
    lo, hi = _const(spec["code"], "SCORE_DTE")
    top, hmin = _const(spec["rule"], "TOP_SHARE"), _const(spec["rule"], "HIST_MIN")
    xs, tol = _const(spec["rule"], "XS"), _const(spec["rule"], "X_TOL")
    key = (spec["pred"], spec["panel"], spec["a6"])
    if key not in _OOS:
        keys = ["ticker", "t", "expiry", "strike"]
        pr = pd.read_parquet(ROOT / spec["pred"], columns=keys + ["stamp", "yhat_bid_own", "yhat_bid_pooled", "own_ok", "pooled_ok"])
        pn = pd.read_parquet(ROOT / spec["panel"], columns=keys + ["dte", "otm_bin", "moneyness", "week"])
        both = pr.merge(pn, on=keys, how="inner")
        if len(both) != len(pr):
            raise KeyError("样本外预测与面板对不齐")
        a6 = pd.read_parquet(ROOT / spec["a6"], columns=["model", "ticker", "x", "t", "pred"])
        _OOS[key] = (both, a6[a6.model == "own"])
        for f in (spec["pred"], spec["panel"], spec["a6"]):
            SOURCES.add(f)
    both, a6 = _OOS[key]
    weeks = sorted(set(both.week.dropna().tolist()))[-int(spec["weeks"]):]
    win = both[both.week.isin(weeks) & (both.dte >= lo) & (both.dte <= hi)]
    if spec["stat"] in ("first", "last"):
        d = pd.to_datetime(win.stamp)
        return str((d.min() if spec["stat"] == "first" else d.max()).date())
    hp_all = both[both.own_ok.astype(bool) & (both.dte >= lo) & (both.dte <= hi)]
    hist_pool = {tk: g for tk, g in hp_all.groupby("ticker")}
    a6_by = {tk: g for tk, g in a6.groupby("ticker")}
    empty = hp_all.iloc[:0]
    n = pos = ok = 0
    for r in win.itertuples(index=False):
        if bool(r.own_ok):
            m, v = "own", r.yhat_bid_own
        elif bool(r.pooled_ok):
            m, v = "pooled", r.yhat_bid_pooled
        else:
            continue
        if spec["model"] not in ("all", m):
            continue
        n += 1
        v = float(v) + float(spec.get("shift", 0.0))
        if not (math.isfinite(v) and v > 0):
            continue
        pos += 1
        if m == "pooled":
            ok += 1
            continue
        dist = [abs(x - float(r.moneyness)) for x in xs]
        j = dist.index(min(dist))
        if dist[j] <= tol + 1e-12:
            g = a6_by.get(r.ticker, a6.iloc[:0])
            h = g[(g.x == xs[j]) & (g.t < r.t)].pred
        else:
            g = hist_pool.get(r.ticker, empty)
            h = g[(g.t < r.t) & (g.otm_bin == r.otm_bin)].yhat_bid_own
        h = [float(x) for x in h if math.isfinite(float(x))]
        if len(h) >= hmin and sum(x < v for x in h) / len(h) >= 1 - top - 1e-12:
            ok += 1
    return {"n": n, "pos": pos, "pass": ok}[spec["stat"]]


def value_of(spec):
    k = spec["kind"]
    if k == "box":
        return box_upper(spec)
    if k == "oos":
        return oos_value(spec)
    if k == "csv":
        sub = select(load_csv(spec["file"]), spec.get("where", {}))
        agg, col = spec.get("agg"), spec["col"]
        if agg == "count":
            return len(sub)
        if agg is None:
            if len(sub) != 1:
                raise KeyError(f"匹配 {len(sub)} 行")
            v = sub.iloc[0][col]
        else:
            if len(sub) == 0:
                raise KeyError("0 行")
            if agg == "list":
                seen = []
                for x in sub[col].astype(str):
                    if x not in seen:
                        seen.append(x)
                return "、".join(seen)
            if agg == "nunique":
                return int(sub[col].nunique())
            if agg == "maxstr":
                return sorted(str(x) for x in sub[col] if not pd.isna(x))[-1]
            if agg.startswith("argmax:") or agg.startswith("argmin:"):
                key = pd.to_numeric(sub[agg[7:]], errors="coerce").tolist()
                vals = [x for x in key if not pd.isna(x)]
                target = max(vals) if agg.startswith("argmax:") else min(vals)
                v = sub[col].iloc[key.index(target)]
            else:
                xs = [float(x) for x in pd.to_numeric(sub[col], errors="coerce") if not pd.isna(x)]
                if not xs:
                    raise ValueError("全为空")
                v = {"min": min, "max": max, "sum": sum, "mean": lambda a: sum(a) / len(a), "median": median}[agg](xs)
        if hasattr(v, "item"):
            v = v.item()
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("值为空")
        return v
    if k == "json":
        o = load_json(spec["file"])
        for p in spec["path"]:
            o = o[p]
        if spec.get("agg") == "relspread":
            xs = sorted(float(x) for x in o.values())
            return (xs[-1] - xs[0]) / xs[0]
        if spec.get("agg") is not None:
            raise ValueError(f"未知 json 聚合 {spec['agg']}")
        return o
    if k == "calc":
        op = spec["op"]
        if op == "coalesce":
            try:
                a = value_of(spec["a"])
            except (KeyError, ValueError):
                a = None
            return a if finite(a) else value_of(spec["b"])
        a, b = value_of(spec["a"]), value_of(spec["b"])
        if op == "ci0":
            return 1 if a > 0 else (-1 if b < 0 else 0)
        if op == "a1":
            return 1 if truth(a) else (0 if truth(b) else -1)
        return {"div": lambda: a / b, "sub": lambda: a - b, "add": lambda: a + b, "mul": lambda: a * b,
                "gt": lambda: a > b, "lt": lambda: a < b, "max": lambda: max(a, b), "min": lambda: min(a, b)}[op]()
    raise ValueError(k)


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
    return head, rows, declared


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
            m = re.match(r"^\*\*(表 [0-9.]+?) (.*)\*\*$", ln)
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
            self.tables[tid] = {"span": (a, j), "header": block[0], "rows": block[2:], "caption": m.group(2), "caption_line": i}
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


def has_anchored(text, anchor, tok, right=""):
    return re.search(re.escape(anchor + tok) + r"(?![0-9]|[.,][0-9])" + re.escape(right), "\n" + text + "\n") is not None


# 允许清单（与生成脚本同义，独立维护）
ALLOWED = [
    r"§\s?\d+(\.\d+)*", r"表 \d+\.\d+", r"^#+ \d+(\.\d+)*", r"^\s*\d+\. ", r"第 \d+ (条|行|项)",
    r"\bH[1-5](?![0-9])", r"\bG\d{1,2}(?![0-9])", r"\bA[1-6](?![0-9])", r"\bT[1-4](?![0-9])", r"\bP[1-3](?![0-9])",
    r"\bQ[1-5](?![0-9])", r"\bR[1-8](?![0-9])", r"\bPR[1-6](?![0-9])", r"IV30", r"RV\d+", r"\bF5\b", r"cc14", r"B-1", r"13F",
    r"\bv\d+(\.\d+)?\b", r"EW5", r"t\+1", r"\bR0\b", r"\bR1\b", r"σ\*₃₀", r"R²", r"e\+126", r"Versions/3\.12/bin/python3",
    r"\d{4}-\d{2}-\d{2}", r"\d{4}–\d{2}(?![0-9])", r"(?<![0-9.,])20[12]\d(?![0-9.,%])", r"\d{2}:\d{2}",
    r"\[\d+,\d+%[)\]]", r"(?<![0-9.])(7–20|21–35|36–52|25–52|53–70|7–52)(?![0-9])",
    r"√252", r"365/DTE", r"K/S(_t)? − 1\b", r"(?<![0-9.,])[=<>≤≥] 0(?![.,0-9])",
    r"(不含|含|大于|小于|高于|低于|为|在|接近|升到约) 0(?![.,0-9])", r"0 之(上|下)", r"95% ?CI", r"\(1 − ", r"×100",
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
    for t in re.findall(r"[\w./<>*\-]+", span):
        t = t.strip("[](),，.").split(":")[0]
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


QUOTE_RE = re.compile(r"“[^”]*”|\"[^\"]*\"")
DASH_RE = re.compile(r"—|(?<![0-9A-Za-z])–|–(?![0-9A-Za-z])")


def wording_checks(D):
    """规格 §1、§6 的用语约束，返回 [(是否通过, 说明)]。"""
    res = []
    for i, ln in enumerate(D.lines):
        if "T4" in ln:
            res.append(("T3" in ln, f"第 {i + 1} 行写了 T4 而没有同时写 T3"))
        for bad in ("增厚收益", "额外收益"):
            if bad in ln:
                res.append((False, f"第 {i + 1} 行出现“{bad}”"))
        bare = QUOTE_RE.sub(" ", ln).replace("最贵", " ")
        if "贵" in bare:
            tid = D.table_line.get(i)
            in_a1_table = tid is not None and D.tables[tid]["caption"].startswith("A1")
            res.append(("A1" in ln or in_a1_table, f"第 {i + 1} 行在 A1 以外不加引号地用了“贵”"))
        if "卖 call 比挂单更划算" in QUOTE_RE.sub(" ", ln):
            res.append((False, f"第 {i + 1} 行不加引号地用了“卖 call 比挂单更划算”"))
        if "措辞" in ln and "§6" in ln.replace("规格 §6", " "):
            res.append((False, f"第 {i + 1} 行用“§6”指措辞条件（本文 §6 是局限与未决事项；应写“规格 §6”或引 §2.3）"))
    sec4 = [t for _, lvl, t in D.heads if lvl == 2 and t.startswith("4.")]
    res.append((bool(sec4) and all("示例，已过期" in t for t in sec4), "§4 的标题没有标“示例，已过期”"))
    return res


# ============================================================== 主流程
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doc", default=str(DOC))
    ap.add_argument("--registry", default=str(REG))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    doc_path, reg_path, out_path = Path(a.doc), Path(a.registry), Path(a.out)
    D = Document(doc_path)
    head, rows, declared = read_registry(reg_path)
    cats = ["来源复核", "位置查找：表格", "位置查找：章节", "未登记数字", "结构", "反引号路径", "用语"]
    cnt = {c: [0, 0] for c in cats}
    fails = []

    def tick(cat, ok, msg):
        cnt[cat][0] += 1
        if not ok:
            cnt[cat][1] += 1
            fails.append(f"[{cat}] {msg}")

    titles = {t for _, _, t in D.heads}
    sec_cache, cell_tokens, sec_tokens = {}, {}, {}
    for r in rows:
        rid, txt, kind = r["编号"], r["文档中的写法"], r["类型"]
        mach = json.loads(r["机读条件"])
        try:
            if kind == "text":
                src, has = mach["src"], mach.get("line_has", [])
                hit = [ln for ln in load_txt(mach["file"]) if src in ln and all(h in ln for h in has)]
                if not hit:
                    tick("来源复核", False, f"{rid}：{mach['file']} 中找不到同时含 {src!r} 与 {has} 的行")
                else:
                    bad = [d for d in numbers(txt) if not num_in(d, numbers(hit[0]))]
                    tick("来源复核", not bad, f"{rid}：写法 {txt!r} 中的 {bad} 不在来源行里")
            else:
                exp = fmt(mach["fmt"], value_of(mach))
                tick("来源复核", exp == txt, f"{rid}：现场重算为 {exp!r}，登记为 {txt!r}")
        except Exception as e:  # noqa: BLE001
            tick("来源复核", False, f"{rid}：取值失败（{type(e).__name__}: {e}）")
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
    # 5 反引号路径
    seen = set()
    for i, ln in enumerate(D.lines):
        for span in re.findall(r"`([^`\n]+)`", ln):
            for t in path_tokens(span):
                if t in seen:
                    continue
                seen.add(t)
                tick("反引号路径", path_exists(t), f"第 {i + 1} 行 `{t}` 不存在")
    # 6 用语
    for ok, msg in wording_checks(D):
        tick("用语", ok, msg)

    n = sum(v[0] for v in cnt.values())
    status = {
        "status": "passed" if not fails and n > 0 else "failed",
        "script": "src/cc14/rich/verify_rich_doc.py",
        "spec": "research/cc14/rich/SPEC.md v0.3 §6",
        "doc": doc_path.relative_to(ROOT).as_posix() if doc_path.is_relative_to(ROOT) else str(doc_path),
        "doc_sha256": hashlib.sha256(doc_path.read_bytes()).hexdigest(),
        "registry": reg_path.relative_to(ROOT).as_posix() if reg_path.is_relative_to(ROOT) else str(reg_path),
        "registry_sha256": hashlib.sha256(reg_path.read_bytes()).hexdigest(),
        "sources_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in sorted(SOURCES)},
        "n_registry_rows": len(rows),
        "n_tables": len(D.tables),
        "n_checks": n,
        "checks": [{"name": k, "n": v[0], "failed": v[1]} for k, v in cnt.items()],
        "n_failures": len(fails),
        "failures": fails[:300],
        "caveat": "只证明文档中的数字与登记来源（CSV、JSON、原文）现场重算一致、没有未登记的数字、路径存在、用语符合规格；不证明上游数据或结论正确，也不预测未来收益。",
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
    print(f"[V_status] {status['status']}: verify_rich_doc {n - len(fails)}/{n} checks -> {shown}")
    return 0 if status["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
