"""从模板生成 research/STRATEGY_CC14_RICH.md 与数字登记表 research/cc14/rich/doc_numbers.md（规格 research/cc14/rich/SPEC.md v0.3）。

读者是基金经理。回答用户 2026-09-29 的问题：不再与持股不动比较；在交易系统认可的 K 被 call 走就是减仓；
十四只的 call 什么时候最贵、卖 call 什么时候最划算；三选一（卖 call / 在 K 挂限价单 / 不操作 = 在 K 挂限价单）。

模板：src/cc14/rich/doc/template.md
- {{id}}          行内数字或数据文字，按本文件的登记从来源取值、按格式键格式化。
- {{TABLE:name}}  表格，由本文件的表格函数从 CSV 生成；每个含数字或数据的单元格都登记一条。
- {{BLOCK:name}}  由数据决定写法的整句或整段（其中再含 {{id}}），先展开再替换。写法由本文件的“用语函数”按数据选定；
                  数据越过了写法的前提时直接报错退出，不静默改写（改写须先改模板与用语函数）。

来源只有六类，全部写进登记表的“机读条件”（JSON），供 src/cc14/rich/verify_rich_doc.py 独立复核：
- csv：文件 + 筛选条件（where）+ 列 + 聚合（agg）+ 格式键（fmt）；
- json：文件 + 键路径（path）+ 格式键；
- text：文件中同时含原文 src 与定位字样 line_has 的一行；文档写法中的数字都须在该行出现；
- calc：两个取值的运算（op 见 OPS2）+ 格式键；可嵌套；
- box：线性模型在特征盒上的 ŷ 上界：拟合文件（JSON）+ 打分年 Y + 取值范围常数所在的脚本（SCORE_DTE、OTM_RANGE）+ 格式键；
- oos：重估判据，最近若干个周首戳、DTE 25–52 的真实候选中条件 (a) 模型部分通过的张数（src/cc14/rich/doc/refit_share.py，
  门槛函数直接调用评分代码 src/cc14/rich/current.py）：样本外预测、面板、A6 选约文件 + 周数 + 模型 + 统计量 + 格式键。
json 类可带聚合 relspread：键路径指向一个字典时取 (最大值 − 最小值) / 最小值（λ 网格上交叉验证误差的相对差）。
生成时还检查模板与表格静态文字中占位符以外的阿拉伯数字：不在允许清单（章节号、表号、标签、日期、档位标签、反引号内容等）里的一律报错退出。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/doc/build_doc.py
  可选 --out-doc PATH --out-reg PATH（测试用，写到别处）。
只读全部输入，只写上述两个文件。任何来源取不到值（行数不为 1、原文找不到、值为空）即报错退出，不静默补值。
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
TPL = HERE / "template.md"
OUT_DOC = ROOT / "research" / "STRATEGY_CC14_RICH.md"
OUT_REG = ROOT / "research" / "cc14" / "rich" / "doc_numbers.md"
MINUS = "−"

ST = "research/cc14/rich/study"
MO = "research/cc14/rich/model"
CU = "research/cc14/rich/current"
PA = "research/cc14/rich/panel"
A1F = f"{ST}/a1_family.csv"
A1C = f"{ST}/a1_cells.csv"
A2H = f"{ST}/a2_hypotheses.csv"
A2S = f"{ST}/a2_spearman.csv"
A2L = f"{ST}/a2_lookahead.csv"
A4P = f"{ST}/a4_paired.csv"
A4B = f"{ST}/a4_bins.csv"
A1T = f"{ST}/a1_tercile.csv"
MOMD = f"{MO}/MODEL.md"
QIN = f"{CU}/quotes_example.csv"
A5T = f"{ST}/a5_tenor.csv"
A5N = f"{ST}/a5_names.csv"
A3S = f"{MO}/a3_spearman.csv"
A3L = f"{MO}/a3_lookahead.csv"
A3R = f"{MO}/a3_r2.csv"
A3G = f"{MO}/a3_gate_by_year.csv"
A6S = f"{MO}/a6_summary.csv"
T3M = f"{MO}/t3_matrix.csv"
T3R = f"{MO}/t3_robust.csv"
T3V = f"{MO}/t3_vs_T_trim.csv"
DEC = f"{CU}/decisions.csv"
QX = f"{CU}/quotes_example_scored.csv"
MANC = f"{CU}/run_manifest_current.json"
MANS = f"{ST}/run_manifest_study.json"
MANM = f"{MO}/run_manifest_model.json"
MANP = f"{PA}/run_manifest_panel.json"
MANR = f"{MO}/run_manifest_rule.json"
SCR = "research/cc14/screen/decisions.csv"
SPEC = "research/cc14/rich/SPEC.md"
RF = "research/RESEARCH_FINDINGS.md"
TT = "research/strategy/T_trim_execution.md"
SQ = "src/cc14/rich/score_quotes.py"
CURMD = f"{CU}/CURRENT.md"
PANMD = f"{PA}/PANEL.md"
CLAUDE = "CLAUDE.md"
PX = "data/cc14/prices_daily.csv"
CURPY = "src/cc14/rich/current.py"
FIT = {"own": "data/cc14/rich/models/fit_own.json", "pooled": "data/cc14/rich/models/fit_pooled.json"}
RSF = "src/cc14/rich/doc/refit_share.py"
FIT_NOLA = {"own": "data/cc14/rich/models/fit_own_nola.json", "pooled": "data/cc14/rich/models/fit_pooled_nola.json"}

FOURTEEN = ["BE", "TEM", "AXTI", "FORM", "WDC", "ENTG", "MRVL", "MXL", "MU", "HBM", "INTC", "NBIS", "LITE", "CBRS"]
OTM_BINS = ["[0,5%)", "[5,10%)", "[10,15%)", "[15,25%)", "[25,40%]"]
DTE_BINS = ["7–20", "21–35", "36–52"]
SCORE_SCOPE = "打分"


def be_file(tk):
    return f"{CU}/breakeven_iv_{tk}.csv"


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


CI0_TEXT = {1: "CI 在 0 之上", -1: "CI 在 0 之下", 0: "CI 含 0"}
A1M_TEXT = {1: "贵", 0: "不确定（随自助抽样变化）", -1: "未满足"}
A1B_TEXT = {1: "bid 口径为正", 0: "不确定（随自助抽样变化）", -1: "未满足"}
HOLM_TEXT = {"满足": "通过", "不满足": "不通过", "近阈值": "近阈值"}
DTEREL_TEXT = {"7–20": "否（短于 DTE 25）", "21–35": "部分", "36–52": "是"}
TIER_TEXT = {"A": "A", "B": "B", "C": "C", "none": "无持仓"}


def _yn(v):
    return "是" if str(v) in ("True", "true", "1", "1.0") else "否"


def _p1s(v):
    x = float(v)
    if not math.isfinite(x):
        raise ValueError("非有限值")
    return "< 0.0005" if x == 0 else f"{x:.4f}"


def _g4(v):
    x = float(v)
    if not math.isfinite(x):
        raise ValueError("非有限值")
    return f"{x:.4g}"


def _join(v):
    if isinstance(v, (list, tuple)):
        return "、".join(str(x) for x in v)
    return str(v).replace(" ", "、")


def _make_fmts():
    f = {}
    for nd in range(5):
        f[f"f{nd}"] = (lambda v, nd=nd: _num(v, nd), f"{nd} 位小数（千分位）")
        f[f"sf{nd}"] = (lambda v, nd=nd: _num(v, nd, sign=True), f"{nd} 位小数，带正负号（非零值舍入为 0 时逐位加小数，最多加 {SIGN_EXTRA} 位）")
        f[f"p{nd}"] = (lambda v, nd=nd: _num(v, nd, 100, suffix="%"), f"×100，{nd} 位小数，加 %")
        f[f"sp{nd}"] = (lambda v, nd=nd: _num(v, nd, 100, True, "%"), f"×100，{nd} 位小数，带正负号，加 %")
        f[f"ap{nd}"] = (lambda v, nd=nd: _num(abs(float(v)), nd, 100, suffix="%"), f"取绝对值，×100，{nd} 位小数，加 %（写法本身表明方向，如“亏”）")
    f["i"] = (lambda v: _num(round(float(v)), 0), "整数（千分位）")
    f["raw"] = (lambda v: str(v), "原样")
    f["date"] = (lambda v: str(v)[:10], "日期")
    f["yn"] = (_yn, "True 写作“是”，其余写作“否”")
    f["n"] = (lambda v: str(len(v)), "列表长度")
    f["join"] = (_join, "列表（或以空格分隔的文字）以顿号连接")
    f["g4"] = (_g4, "4 位有效数字")
    f["y"] = (lambda v: str(int(round(float(v)))), "年份（整数，不加千分位）")
    f["p1s"] = (_p1s, "单侧自助 p：0 写作“< 0.0005”（2000 次自助的分辨率），其余 4 位小数")
    f["ci0"] = (lambda v: CI0_TEXT[int(v)], "CI 相对 0 的位置（calc 运算 ci0）：1 写作“CI 在 0 之上”，−1 写作“CI 在 0 之下”，0 写作“CI 含 0”")
    f["a1m"] = (lambda v: A1M_TEXT[int(v)], "A1 mid 判定（calc 运算 a1）：1 写作“贵”，0 写作“不确定（随自助抽样变化）”，−1 写作“未满足”")
    f["a1b"] = (lambda v: A1B_TEXT[int(v)], "A1 bid 判定（calc 运算 a1）：1 写作“bid 口径为正”，0 写作“不确定（随自助抽样变化）”，−1 写作“未满足”")
    f["holm"] = (lambda v: HOLM_TEXT[str(v)], "Holm 状态：满足 → 通过，不满足 → 不通过，近阈值照录")
    f["dterel"] = (lambda v: DTEREL_TEXT[str(v)], "期限档与 DTE 25–52 的关系：7–20 → 否（短于 DTE 25），21–35 → 部分，36–52 → 是")
    f["tier"] = (lambda v: TIER_TEXT[str(v)], "cc14 分层：A、B、C 照录，none 写作“无持仓”")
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


CMP = {"gt": lambda s, v: s > v, "ge": lambda s, v: s >= v, "lt": lambda s, v: s < v, "le": lambda s, v: s <= v}


def mask(df: pd.DataFrame, where: dict) -> pd.Series:
    m = pd.Series(True, index=df.index)
    for k, v in where.items():
        if k not in df.columns:
            raise KeyError(f"列 {k} 不存在")
        col = df[k]
        if isinstance(v, dict):
            for op, x in v.items():
                if op in CMP:
                    m &= CMP[op](pd.to_numeric(col, errors="coerce"), x).fillna(False)
                elif op == "ne":
                    m &= col.astype(str) != str(x)
                elif op == "notna":
                    m &= col.notna() if x else col.isna()
                elif op == "contains":
                    m &= col.astype(str).str.contains(x, regex=False)
                elif op == "mod5":                 # 数值是否为 5 的整数倍（行权价尾数为零或五）
                    num = pd.to_numeric(col, errors="coerce")
                    m &= (num.notna() & ((num % 5).abs() < 1e-9)) == bool(x)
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
            return "、".join(dict.fromkeys(s.astype(str)))
        if agg == "nunique":
            return int(s.nunique())
        if agg == "maxstr":                # 按文字取最大（ISO 日期）
            return max(s.dropna().astype(str))
        if agg.startswith("argmax:") or agg.startswith("argmin:"):
            key = pd.to_numeric(sub[agg[7:]], errors="coerce")
            idx = key.idxmax() if agg.startswith("argmax:") else key.idxmin()
            v = sub.loc[idx, col]
        else:
            v = getattr(pd.to_numeric(s, errors="coerce"), agg)()
    if isinstance(v, (float, np.floating)) and not math.isfinite(float(v)):
        raise ValueError(f"{file} {where} {col}：值为空")
    if isinstance(v, np.generic):
        v = v.item()
    return v


def json_value(file, path, agg=None):
    o = load_json(file)
    for p in path:
        o = o[p]
    if agg is None:
        return o
    if agg == "relspread":                 # 字典各值的 (最大 − 最小) / 最小
        xs = [float(x) for x in o.values()]
        return (max(xs) - min(xs)) / min(xs)
    raise ValueError(f"未知 json 聚合 {agg}")


def _isfin(x):
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _truth(x):
    return str(x) in ("True", "true", "1", "1.0")


OPS2 = {
    "div": lambda a, b: a / b, "sub": lambda a, b: a - b, "add": lambda a, b: a + b, "mul": lambda a, b: a * b,
    "ci0": lambda a, b: 1 if a > 0 else (-1 if b < 0 else 0),          # a、b 为 CI 下界、上界
    "a1": lambda a, b: 1 if _truth(a) else (0 if _truth(b) else -1),   # a = is_pass，b = is_uncertain
    "gt": lambda a, b: bool(a > b), "lt": lambda a, b: bool(a < b),
    "max": lambda a, b: max(a, b), "min": lambda a, b: min(a, b),
}


def _box_consts(file):
    """从脚本原文读打分期限 SCORE_DTE 与虚值范围 OTM_RANGE（两个数的元组）。"""
    out = {}
    for ln in load_txt(file):
        m = re.match(r"^(SCORE_DTE|OTM_RANGE) = \(([\d.]+), ([\d.]+)\)", ln)
        if m:
            out[m.group(1)] = (float(m.group(2)), float(m.group(3)))
    if set(out) != {"SCORE_DTE", "OTM_RANGE"}:
        raise KeyError(f"{file} 中找不到 SCORE_DTE 或 OTM_RANGE")
    return out


def box_max(fit, consts):
    """ŷ = a + Σ c_f (x_f − μ_f)/s_f 在特征盒上的上界（逐特征取有利端点）。特征盒：训练截断界；分位 [0, 1]；
    0/1 变量 [0, 1]；DTE 为 SCORE_DTE；K/S − 1 为 OTM_RANGE；其他特征（如 H4_evr）没有定义，报错。"""
    prep = fit["prep"]
    top = float(fit["intercept"])
    for f, c in zip(fit["features"], fit["coef"]):
        if f in prep["clip"]:
            lo, hi = map(float, prep["clip"][f])
        elif f.endswith("_pct") or f in ("H4_cross", "monthly"):
            lo, hi = 0.0, 1.0
        elif f == "dte":
            lo, hi = consts["SCORE_DTE"]
        elif f == "moneyness":
            lo, hi = consts["OTM_RANGE"]
        else:
            raise KeyError(f"特征 {f} 没有定义取值范围")
        top += max(c * (lo - prep["mean"][f]) / prep["std"][f], c * (hi - prep["mean"][f]) / prep["std"][f])
    return top


def spec_value(spec):
    k = spec["kind"]
    if k == "box":
        return box_max(load_json(spec["file"])[str(spec["Y"])], _box_consts(spec["consts"]))
    if k == "oos":
        import refit_share as RS           # 本目录；门槛函数来自评分代码 src/cc14/rich/current.py
        if [spec["pred"], spec["panel"], spec["a6"], spec["code"], spec["rule"]] != [RS.PRED_F, RS.PANEL_F, RS.A6_F, RS.CODE_F, RS.RULE_F]:
            raise ValueError("oos 登记的文件与 refit_share.py 不一致")
        USED_FILES.update(spec_files(spec))
        return RS.stat(spec)
    if k == "csv":
        return csv_value(spec["file"], spec.get("where", {}), spec["col"], spec.get("agg"))
    if k == "json":
        return json_value(spec["file"], spec["path"], spec.get("agg"))
    if k == "calc":
        if spec["op"] == "coalesce":       # a 有限时取 a，否则取 b（b 为空时报错）
            try:
                a = spec_value(spec["a"])
            except (KeyError, ValueError):
                a = None
            return a if _isfin(a) else spec_value(spec["b"])
        return OPS2[spec["op"]](spec_value(spec["a"]), spec_value(spec["b"]))
    raise ValueError(k)


def spec_files(spec):
    if spec["kind"] == "calc":
        return spec_files(spec["a"]) | spec_files(spec["b"])
    if spec["kind"] == "box":
        return {spec["file"], spec["consts"]}
    if spec["kind"] == "oos":
        return {spec["pred"], spec["panel"], spec["a6"], spec["code"], spec["rule"]}
    return {spec["file"]}


# ============================================================== 登记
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
            nums_doc = _numbers(self.doc)
            nums_src = _numbers(lines[hits[0]])
            bad = [d for d in nums_doc if not _num_in(d, nums_src)]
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
            return "键路径 " + " → ".join(str(p) for p in s["path"]) + ("；聚合 relspread（(最大 − 最小) / 最小）" if s.get("agg") else "")
        if s["kind"] == "oos":
            return (f"最近 {s['weeks']} 个周首戳（面板 week 列）、DTE 取评分代码的 SCORE_DTE；模型 {s['model']}；统计 {s['stat']}"
                    "（n 张数，pos 预测 T1_bid > 0，pass 条件 (a) 模型部分通过，first/last 窗口首末周首戳）")
        if s["kind"] == "text":
            return f"第 {self.line} 行原文 “{s['src']}”" + (f"，同行含 {'、'.join(s['line_has'])}" if s.get("line_has") else "")
        if s["kind"] == "box":
            return f"打分年 {s['Y']} 的拟合；特征盒常数取自 {s['consts']}（见机读条件）"
        return f"{s['op']}（见机读条件）"

    def raw_desc(self):
        r = self.raw
        if isinstance(r, float):
            return f"{r:.10g}"
        if isinstance(r, list):
            return " ".join(map(str, r))
        return str(r)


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


def oos(model, stat, weeks):
    """重估判据的登记（src/cc14/rich/doc/refit_share.py）。"""
    return {"kind": "oos", "pred": "data/cc14/rich/models/predictions.parquet", "panel": "data/cc14/rich/panel.parquet",
            "a6": "data/cc14/rich/models/a6_selection.parquet", "code": CURPY, "rule": "src/cc14/rich/rule.py",
            "weeks": weeks, "model": model, "stat": stat}


def ck(op, a, b):
    return {"kind": "calc", "op": op, "a": a, "b": b}


def C(id_, file, where, col, fmt, agg=None):
    return _reg(id_, Entry(cs(file, where, col, agg), fmt))


def J(id_, file, path, fmt):
    return _reg(id_, Entry(js(file, path), fmt))


def T(id_, file, src, doc=None, line_has=None):
    return _reg(id_, Entry({"kind": "text", "file": file, "src": src, "line_has": line_has or []}, doc=doc))


def K(id_, spec, fmt):
    return _reg(id_, Entry(spec, fmt))


def E(file, where, col, fmt, agg=None):
    """未编号的 csv 取值（表格单元格使用，编号由表格给出）。"""
    return Entry(cs(file, where, col, agg), fmt)


def EK(spec, fmt):
    return Entry(spec, fmt)


def ET(file, src, doc=None, line_has=None):
    return Entry({"kind": "text", "file": file, "src": src, "line_has": line_has or []}, doc=doc)


def val(file, where, col, agg=None):
    """只在生成逻辑中使用的取值（决定写哪句话），不进入文档。"""
    return csv_value(file, where, col, agg)


def has_value(file, where, col):
    """唯一一行的该列是否为有限值（只决定写法，不进入文档）。"""
    df = load_csv(file)
    sub = df[mask(df, where)]
    if len(sub) != 1:
        raise SystemExit(f"{file} {where}：匹配 {len(sub)} 行（应为 1 行）")
    return _isfin(sub.iloc[0][col])


def CI(prefix, file, where, cols, fmt):
    """登记一组（点估计、下界、上界）：prefix、prefix.lo、prefix.hi；另登记 prefix.w = CI 相对 0 的位置。"""
    est, lo, hi = cols
    C(prefix, file, where, est, fmt)
    C(prefix + ".lo", file, where, lo, fmt)
    C(prefix + ".hi", file, where, hi, fmt)
    K(prefix + ".w", ck("ci0", cs(file, where, lo), cs(file, where, hi)), "ci0")


class Cat:
    """复合单元格：按模板把几条取值拼成一格；每条单独登记（列名后加 #序号）。"""

    def __init__(self, tmpl, *entries):
        self.tmpl, self.entries = tmpl, entries


def cat_ci(file, where, cols, fmt, tmpl="{} [{}, {}]"):
    return Cat(tmpl, *[E(file, where, c, fmt) for c in cols])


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
                _reg(f"{self.tid}[{label}|{col}]", c)
                c.loc, c.row, c.col = [self.tid], label, col
                c.anchors.append([self.tid, anchor_of("")])
                c.rights.append([self.tid, right_of("")])
                out.append(c.doc)
            elif isinstance(c, Cat):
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


# ============================================================== 用语函数（由数据选定写法；越过前提即报错）
def ci_pos(lo, hi):
    """CI 相对 0 的位置：1 在 0 之上，−1 在 0 之下，0 含 0。"""
    return 1 if lo > 0 else (-1 if hi < 0 else 0)


POS_WORD = {1: "平均高于对冲成本", 0: "平均与对冲成本没有可靠差别", -1: "平均低于对冲成本"}


def avg_answer(mid_lo, mid_hi, bid_lo, bid_hi):
    """§0 第 1 条的定性句：按 mid 与 bid 的 CI 位置各选一个写法。"""
    m, b = ci_pos(mid_lo, mid_hi), ci_pos(bid_lo, bid_hi)
    return f"按 mid 卖出，{POS_WORD[m]}；按能成交的 bid 卖出，{POS_WORD[b]}"


def avg_headline(mid_lo, mid_hi, bid_lo, bid_hi):
    """§0 第 1 条标题（A1 合并组全部格）。"""
    m, b = ci_pos(mid_lo, mid_hi), ci_pos(bid_lo, bid_hi)
    if m == 1:
        return "平均来说，这些 call 按 mid 已经“贵”"
    if b == -1:
        return "平均来说，这些 call 不“贵”"
    return "平均来说，这些 call 与对冲成本没有可靠差别"


def a1_headline(n_pass_pool, n_pass_hold):
    """§0 第 2 条标题：A1 满足“贵”判定的格数。"""
    if n_pass_pool == 0 and n_pass_hold == 0:
        return "{{sp.15}} 格中没有一格满足“贵”的判定"
    if n_pass_pool <= 1 and n_pass_hold <= 1:
        return "{{sp.15}} 格中最多只有一格满足“贵”的判定，而且这个结论很脆弱"
    return "多格满足“贵”的判定，见表 3.1 与表 3.2"


def h_headline(n_hold, n_total):
    """§0 第 3 条标题：预先规定的假设成立几个。"""
    if n_hold == 0:
        return "预先规定的 {{h.n}} 个信号假设（两端五分之一之差的检验）全部不成立"
    return "预先规定的 {{h.n}} 个信号假设中有成立的，见表 3.3"


def t3_headline(n_holm_pos, n_holm_pos_in_range, n_holm_neg):
    """§0 第 5 条标题：T3 在 Holm 校正后的结论。"""
    if n_holm_pos == 0 and n_holm_neg == 0:
        return "组层面，卖 call 与在 K 挂限价单在多重检验后没有一格有可靠差别"
    if n_holm_pos_in_range == 0 and n_holm_neg == 0:
        return "在你的期限（DTE 25–52）内，组层面卖 call 与在 K 挂限价单在多重检验后没有可靠差别"
    return "组层面有格在多重检验后仍显示卖 call 与挂限价单有差别，见表 3.11"


def now_answer(n_sell, n_lmt, n_judged):
    """§0 第 6 条标题。"""
    if n_sell == 0 and n_lmt == 0:
        return "可判合约全部是“不操作”，也就是照交易系统在 K 挂限价单"
    return "有合约的判断是“卖 call”或“挂限价单”，见表 4.1"


def box_answer(box_own, box_pool):
    """ŷ 上界都 ≤ 0 时，任何报价都满足不了条件 (a)。"""
    if box_own <= 0 and box_pool <= 0:
        return "两个模型的 ŷ 上界都低于 0，而预测 T1_bid = ŷ − 半价差折算，不会高于 ŷ，所以在 2026 年的拟合下，不论报价的 IV 多高，条件 (a) 都不会成立"
    return "至少一个模型的 ŷ 上界高于 0，条件 (a) 取决于具体报价"


def near_tenor(hold_mid_pos, hold_bid_pos, pool_mid_pos):
    """§0.1 第 2 条末句：同一虚值档 [25,40%] 在 21–35 天（部分在用户期限内）的 A1 结果。参数为该格持仓组 mid、持仓组 bid、合并组 mid 的 CI 位置。"""
    any_pos = 1 in (hold_mid_pos, hold_bid_pos, pool_mid_pos)
    lead = ("但同一虚值档在 21–35 天（部分在你的期限内）有未校正为正的结果：" if any_pos
            else "同一虚值档在 21–35 天（部分在你的期限内）也没有可靠为正的结果：")
    body = (f"持仓组 mid {_ph('near.hold.mid')} [{_ph('near.hold.mid.lo')}, {_ph('near.hold.mid.hi')}]"
            f"（未校正 {_ph('near.hold.mid.w')}，单侧 p {_ph('near.hold.mid.p1')}；Holm 校正后 p {_ph('near.hold.mid.ph')}，"
            f"判定“{_ph('near.hold.mid.v')}”），"
            f"bid {_ph('near.hold.bid')} [{_ph('near.hold.bid.lo')}, {_ph('near.hold.bid.hi')}]（{_ph('near.hold.bid.w')}）；"
            f"合并组 mid {_ph('near.pool.mid')} [{_ph('near.pool.mid.lo')}, {_ph('near.pool.mid.hi')}]（{_ph('near.pool.mid.w')}）")
    if hold_mid_pos == 1 and hold_bid_pos != 1 and pool_mid_pos != 1:
        tail = "。只有持仓组按 mid、不作多重检验校正时为正；按能成交的 bid 或看合并组，都没有可靠差别"
    elif any_pos:
        tail = "。按 bid 或合并组也有未校正为正的，见表 3.1 与表 3.2"
    else:
        tail = ""
    return lead + body + tail


def _ph(key):
    """占位符文字 {{key}}（用语函数返回的写法里再含登记过的取值）。"""
    return "{{" + key + "}}"


def v2_cmp(v3, v2, k3, k2):
    """一格判定在 v0.3（主口径）与 v0.2 公式下是否相同；v3、v2 为 1/0/−1，k3、k2 为对应判定文字的登记编号。"""
    if v3 == v2:
        return f"与主口径相同（“{_ph(k2)}”）"
    return f"主口径为“{_ph(k3)}”，v0.2 公式下为“{_ph(k2)}”"


def bid_formula(pb):
    """§0.1 第 2 条第一点的尾句：合并组 bid 判定是否随加权公式变化。pb = (v0.3 判定, v0.2 判定)。"""
    if pb[0] == pb[1]:
        return "按 v0.2 公式判定相同"
    return f"按 v0.2 公式则为“{_ph('hot.pool.v2.bid.v')}”，所以合并组按 bid 的判定取决于加权公式"


def v2_bullet(pm, pb, hm):
    """§0.1 第 2 条的 v0.2 敏感性：pm、pb、hm 分别为合并组 mid、合并组 bid、持仓组 mid 的 (v0.3 判定, v0.2 判定)。"""
    body = ("敏感性（v0.2 公式，按美元 vega 加权；规格要求报告）："
            f"合并组 mid {_ph('hot.pool.v2.mid')} [{_ph('hot.pool.v2.mid.lo')}, {_ph('hot.pool.v2.mid.hi')}]，"
            + v2_cmp(pm[0], pm[1], "hot.pool.mid.v", "hot.pool.v2.mid.v") + "；"
            f"合并组 bid {_ph('hot.pool.v2.bid')} [{_ph('hot.pool.v2.bid.lo')}, {_ph('hot.pool.v2.bid.hi')}]"
            f"（复核后 Holm p {_ph('hot.pool.v2.bid.hb')}），"
            + v2_cmp(pb[0], pb[1], "hot.pool.bid.v", "hot.pool.v2.bid.v") + "；"
            f"持仓组 mid {_ph('hot.hold.v2.mid')} [{_ph('hot.hold.v2.mid.lo')}, {_ph('hot.hold.v2.mid.hi')}]"
            f"（Holm p {_ph('hot.hold.v2.mid.hb')}），"
            + v2_cmp(hm[0], hm[1], "hot.hold.mid.v", "hot.hold.v2.mid.v") + "。")
    changed = any(a != b for a, b in (pm, pb, hm))
    return body + ("判定随加权公式而变，这一格不能当作稳定的结论" if changed else "三处判定都不随加权公式变化")


LA_LABEL = {"own": "本股模型", "pooled": "借用同业模型"}


def la_example(moves):
    """§1.3：去掉前视特征重估后两个模型秩相关点估计的变化方向。moves = {"own": 符号, "pooled": 符号}（去掉后 − 原来，+1/−1/0）。
    去掉特征同时去掉前视、正当信息与噪声，所以变化方向不能说明前视本身的方向；写法只描述变化，不下方向结论。"""
    word = {1: "上升", -1: "下降", 0: "不变"}
    parts = [f"{LA_LABEL[k]}的秩相关由 {_ph(f'a3.{k}.rho')} {word[moves[k]]}为 {_ph(f'a3.{k}.nola')}" for k in ("own", "pooled")]
    mixed = len({moves["own"], moves["pooled"]} - {0}) == 2
    lead = ("去掉这些特征重估，去掉的不只是前视，还有正当信息与噪声。本研究里" + "，".join(parts)
            + "（事后改设定的变体，只作探索，`research/cc14/rich/model/MODEL.md`）")
    mid = "：两个方向都有。" if mixed else "。"
    return (lead + mid + "这只说明这些特征对各模型排序的净作用，不能说明前视本身的方向；"
            "要回答方向，须用时点一致的财报日期重算 G1_ex、G4 与 G7 事件波动比（§6 第 1 条）")


def box_nola(own, pooled):
    """§1.3：去掉前视特征重估后，打分年 ŷ 上界是否仍都不高于 0。"""
    if own <= 0 and pooled <= 0:
        return "仍都低于 0，所以“任何报价都满足不了条件 (a)”不因前视而改变"
    return "至少一个高于 0：去掉前视特征后条件 (a) 可能成立，§0.1 第 6 条须重看"


# ---------- §0.0 一页答案与各处新增的写法（均由数据选定；参数越过前提时换写法）
R2_NEAR0 = 0.01      # |样本外 R²| 低于此值写作“与只用训练期平均差不多”


V2_LAB = (("pool", "mid", "合并组 mid"), ("pool", "bid", "合并组 bid"), ("hold", "mid", "持仓组 mid"))


def v2_changes(vv):
    """换 v0.2 公式后各判定怎样变。vv：{(组, 口径): (v0.3 判定, v0.2 判定)}，键取 V2_LAB。写明哪一项由什么变为什么、哪几项不变。"""
    ch, same = [], []
    for g, ms, lab in V2_LAB:
        a, b = vv[(g, ms)]
        if a != b:
            ch.append(f"{lab} 由“{_ph(f'hot.{g}.{ms}.v')}”变为“{_ph(f'hot.{g}.v2.{ms}.v')}”")
        else:
            same.append(f"{lab}（“{_ph(f'hot.{g}.v2.{ms}.v')}”）")
    if not ch:
        return "换 v0.2 公式（按美元 vega 加权）判定不变"
    return "换 v0.2 公式（按美元 vega 加权）后，" + "、".join(ch) + ("，" + "、".join(same) + "不变" if same else "")


def hot_short(bid_v, cw_pass, rn_pass, vv):
    """唯一满足 A1“贵”判定的格为什么不稳。bid_v：合并组 bid 判定（1/0/−1）；cw_pass、rn_pass：合约加权、只用不同到期够多的名字时
    是否仍满足；vv：v0.2 公式敏感性（见 v2_changes）。"""
    weak = []
    if bid_v != 1:
        weak.append("按 bid 为“" + _ph("hot.pool.bid.v") + "”")
    fails = [w for w, ok in (("按合约加权", cw_pass), ("只用不同到期够多的名字", rn_pass)) if not ok]
    if fails:
        weak.append("、".join(fails) + "都不满足")
    v2 = v2_changes(vv)
    changed = any(a != b for a, b in vv.values())
    if not weak and not changed:
        return "按 mid、按 bid、换加权口径都成立，但不在你的期限内"
    return "只在按 mid、名字等权时成立。" + "；".join(weak + [v2]) + "。也不在你的期限内"


def box_rich(bid_pos, hot):
    """§0.0 第 1 条。bid_pos：A1 合并组全部格 bid 的 CI 位置；hot：hot_short 的写法。"""
    if bid_pos == -1:
        head = ("平均不“贵”：按能成交的 bid 卖出，合并 {{nm.pool.n}} 只平均 {{a1.pool.bid}} 个波动率点（{{a1.pool.bid.w}}），"
                "低于对冲成本；以 36–52 天近平值为例，每个波动率点约等于股价的 {{v.pt}}，按 bid 卖出每次约亏股价的 {{v.t1s}}（对冲后）")
    elif bid_pos == 0:
        head = ("按能成交的 bid 卖出，合并 {{nm.pool.n}} 只平均 {{a1.pool.bid}} 个波动率点（{{a1.pool.bid.w}}），"
                "与对冲成本没有可靠差别；每个波动率点约等于股价的 {{v.pt}}（36–52 天近平值）")
    else:
        head = ("按能成交的 bid 卖出，合并 {{nm.pool.n}} 只平均 {{a1.pool.bid}} 个波动率点（{{a1.pool.bid.w}}），"
                "高于对冲成本；每个波动率点约等于股价的 {{v.pt}}（36–52 天近平值）")
    return head + "。唯一满足 A1“贵”判定的是虚值 [25,40%]、7–20 天：" + hot + "（§3.1）"


A4_KEYS = ["pre05", "pre615", "pre16", "post15"]
A4_BIN = {"pre05": "财报前 0–5", "pre615": "财报前 6–15", "pre16": "财报前 16+", "post15": "财报后 1–5"}


def _qb(keys):
    return "".join("“" + _ph(f"a4b.{k}.bin") + "”" for k in keys)


def a4_timing(mid_pos, bid_pos, order, hold, ties):
    """§0.0 第 2 条与 §3.4（探索）：按开仓时距财报的交易日数分档。mid_pos、bid_pos：合并组各档 CI 位置；
    order：合并组各档按 mid 点估计从高到低；hold：持仓组各档 (mid 点估计符号, mid CI 位置)；
    ties：点估计落在最高一档 mid CI 内的其他档（按 order 次序）。有这样的档时不单挑一档说“相对最高”。"""
    hi, lo = order[0], order[-1]
    est = lambda k: f"{_qb([k])}（{_ph(f'a4b.{k}.pool.mid')}）"
    ci = f"[{_ph(f'a4b.{hi}.pool.mid.lo')}, {_ph(f'a4b.{hi}.pool.mid.hi')}]"
    if not ties:
        s = (f"按 mid 点估计，相对最高的是{_qb([hi])}开仓（{_ph(f'a4b.{hi}.pool.mid')}），"
             f"最低的是{_qb([lo])}开仓（{_ph(f'a4b.{lo}.pool.mid')}）")
    elif list(ties) == list(order[1:]):
        s = ("按 mid 点估计从高到低依次是" + "、".join(est(k) for k in order) + f"开仓，后几档都落在最高一档的 CI {ci} 内，"
             "分不出哪一档相对最高")
    else:
        top = [hi] + list(ties)
        s = ("按 mid 点估计，" + "、".join(est(k) for k in top) + f"开仓最高，后者落在最高一档的 CI {ci} 内，分不出哪一档相对最高；"
             f"最低的是{_qb([lo])}开仓（{_ph(f'a4b.{lo}.pool.mid')}）")
    groups = []
    for p, w in ((1, "的 CI 在 0 之上"), (0, "的 CI 含 0"), (-1, "的 CI 在 0 之下")):
        ks = [k for k in order if mid_pos[k] == p]
        if ks:
            groups.append(f"{_qb(ks)}{w}")
    s += "；" + "，".join(groups)
    bpos = [k for k in order if bid_pos[k] == 1]
    s += "。按能成交的 bid，" + ("没有一档可靠为正" if not bpos else f"{_qb(bpos)}可靠为正")
    hp = [k for k in order if hold[k][0] > 0]
    if hp:
        sure = [k for k in hp if hold[k][1] == 1]
        s += f"；持仓组{_qb(hp)}按 mid 点估计为正，" + ("CI 都含 0" if not sure else f"其中{_qb(sure)}的 CI 在 0 之上")
    return s


def box_timing(n_hold, nx, n, r2s):
    """§0.0 第 3 条。n_hold：成立的假设数；nx/n：截面秩相关 CI 不含 0 的行数/总行数；r2s：两个模型的样本外 R²。"""
    if n_hold:
        return "预先规定的信号假设中有成立的，见 §0.1 第 3 条"
    cross = ("截面排序有弱而一致的相关（季度秩相关在 {{a2x.min}} 到 {{a2x.max}} 之间）" if 2 * nx > n
             else "截面排序也没有一致的相关（季度秩相关在 {{a2x.min}} 到 {{a2x.max}} 之间）")
    if max(abs(r) for r in r2s) < R2_NEAR0:
        tail = "样本外打分没有把它变成可用的预测：R² 为 {{a3.own.r2}}（本股模型）与 {{a3.pooled.r2}}（借用同业模型），与只用训练期平均差不多"
    else:
        tail = "样本外打分的 R² 为 {{a3.own.r2}}（本股模型）与 {{a3.pooled.r2}}（借用同业模型），见 §0.1 第 3 条"
    return "不能。预先规定的 {{h.n}} 个信号假设全部不成立；" + cross + "，但" + tail


def t3_pattern(signs):
    """T3 点估计符号按虚值档的形态。signs：{虚值档: 符号}，键为 OTM_BINS。"""
    pos = [o for o in OTM_BINS if signs[o] > 0]
    neg = [o for o in OTM_BINS if signs[o] < 0]
    if pos and neg and max(OTM_BINS.index(o) for o in pos) < min(OTM_BINS.index(o) for o in neg):
        return f"K 贴近现价（{'、'.join(pos)}）时点估计偏向卖 call，K 离现价更远（{'、'.join(neg)}）时偏向限价单"
    return f"点估计偏向卖 call 的虚值档：{'、'.join(pos) or '无'}；偏向限价单的：{'、'.join(neg) or '无'}"


def dir_read(t3_low, t3_high):
    """近平值 T3 是否随股价方向变：t3_low、t3_high 为股价收益最低、最高三分之一路径上的近平值 T3（表 1.1）。"""
    if t3_low < 0 < t3_high:
        return ("近平值 [0,5%) 的 T3 在股价收益最低的三分之一路径上为 {{ter.pool.atm.t3.lo}}、最高的三分之一上为 {{ter.pool.atm.t3.hi}}："
                "卖 call 的优势随股价方向变化，是方向暴露，不是可靠优势")
    return ("近平值 [0,5%) 的 T3 在股价收益最低、最高的三分之一路径上分别为 {{ter.pool.atm.t3.lo}}、{{ter.pool.atm.t3.hi}}，"
            "不随股价方向反号")


def box_t3(overall_pos, pattern, dir_ok):
    """§0.0 第 4 条。overall_pos：36–52 天合并组 T3 的 CI 位置；pattern：t3_pattern 的写法；dir_ok：近平值 T3 是否随方向反号。"""
    s = "在 36–52 天（整档在你的期限内），平均 T3 {{t3t}} [{{t3t.lo}}, {{t3t.hi}}]，{{t3t.w}}"
    s += "，没有可靠差别" if overall_pos == 0 else ""
    s += "；" + pattern + "（探索，未校正）"
    s += "，这部分差随股价方向变化，不是可靠优势（§0.1 第 5 条）" if dir_ok else ""
    return (s + "。同一档限价单成交 {{fill.lmt}}，call 被行权 {{fill.cc}}：限价单成交的情形里约 {{fill.gap}} 的 call 没有被行权，"
            "也就没有在 K 减掉仓")


def box_now(box_own, box_pool):
    """§0.0 第 5 条。"""
    if box_own <= 0 and box_pool <= 0:
        return ("{{cur.next}} 重估之前，规则对任何报价都只会给出“不操作”，也就是在 K 挂限价单："
                "两个模型的 ŷ 上界（{{cur.box.own}}、{{cur.box.pool}}）都低于 0（§0.1 第 6 条）")
    return "规则可能对个别报价给出“卖 call”或“挂限价单”，须逐张评分（§5）"


def path_split(split):
    """§0.1 第 6 条：按当前 σ̂ 标准化后仍有多数合约价格路径 CI 下限 > 0 的名字。split：名字列表（按 FOURTEEN 次序）。"""
    if not split:
        return "没有名字在标准化后仍有多数合约为正"
    parts = [f"{tk}（{_ph(f'path.{tk}.spos')}/{_ph(f'path.{tk}.sn')}；报价 IV 平均 {_ph(f'path.{tk}.iv')}，"
             f"标准化窗口的盈亏平衡波动平均 {_ph(f'path.{tk}.be')}）" for tk in split]
    return "但 " + "、".join(parts) + "在标准化后仍有多数合约 CI 下限 > 0，两种证据在这里不一致"


def path_rule(split_models, r2s):
    """§0.1 第 6 条：两种证据不一致时规则怎么处理。split_models：[(名字, 模型标签)]。"""
    if not split_models:
        return ""
    own = [tk for tk, m in split_models if m == "本股模型"]
    pool = [tk for tk, m in split_models if m == "借用同业模型"]
    rs = []
    if own:
        rs.append(f"{'、'.join(own)} 用本股模型，条件 (a) 只看模型预测，价格路径检验不在规则里")
    if pool:
        rs.append(f"{'、'.join(pool)} 用借用同业模型，条件 (a) 要求模型预测与价格路径同时为正，模型这一半不满足")
    why = ("模型的样本外 R² 约为 0，它的预测接近训练期平均 T1，而这个平均为负" if max(abs(r) for r in r2s) < R2_NEAR0
           else "模型经过样本外检验")
    return ("规则的处理：" + "；".join(rs) + "。" + why + "；价格路径检验复用历史窗口，没有做过样本外检验。"
            "所以按规则执行；要据价格路径放行，须你书面决定（§0.3 第 6 条）")


def path_decide(split):
    """§0.3 第 6 条（只在两种证据有分歧时写）。"""
    if not split:
        return ""
    return ("6. **是否据价格路径放行。** " + "、".join(split) + " 的价格路径检验为正而模型不放行（§0.1 第 6 条）。"
            "研究建议：不放行，因为价格路径检验没有做过样本外检验，而模型的样本外预测接近历史平均、为负。"
            "放行须你书面决定，并写明用哪一版窗口（原始或按当前 σ̂ 标准化）与什么门槛。")


def path_guide(split):
    """§5：T4 高、价格路径为正而判断仍是“不操作”时怎么读。"""
    tail = f"（目前的例子：{'、'.join(split)}）" if split else ""
    return ("T4 高、所在 T3 格为正、价格路径 CI 下限 > 0，而判断仍是“不操作”时，按规则执行" + tail
            + "；如要据价格路径放行，须你书面决定（§0.3）")


def box_path(split):
    """§0.0 第 6 条。"""
    if not split:
        return "价格路径检验与模型没有分歧。"
    return ("价格路径检验（不依赖模型）在 " + "、".join(split) + " 上与模型不一致；规则按模型执行，"
            "要按价格路径放行须你书面决定（§0.3 第 6 条）。")


def box_cap(n_ok, n, a_names):
    """§0.0 第 7 条。a_names：A 层名字（按 13F 权重降序）。"""
    if n_ok == n:
        return "按 {{sp.cap20}} 覆盖，可判合约的容量都够。"
    per = "、".join(f"{tk} {_ph(f'cap.{tk}.ok')}/{_ph(f'cap.{tk}.n')}" for tk in a_names)
    return ("即使模型放行，按 {{sp.cap20}} 覆盖，{{cur.n}} 张可判合约中只有 {{cur.cap}} 张容量够（条件 (c)）；"
            f"A 层 {per}（持仓量取自 {{{{asof}}}} 的快照，见 §0.1 第 6 条）。")


def oi_read(n_na, intc_minratio, cap):
    """§0.1 第 6 条与 §4：持仓量是否缺值、INTC 容量不够的原因。"""
    head = ("按 {{asof}} 快照链的持仓量与 13F 股数计算。可判合约的持仓量字段空值 {{oi.na}} 张" +
            ("，持仓量为 0 的是链上报出的数值，不是缺失" if n_na == 0 else "，空值按“持仓量未知”处理，条件 (c) 不满足"))
    if intc_minratio > cap:
        intc = ("。INTC 可判合约中持仓量为 0 的 {{oi.intc.zero}} 张，其中 {{oi.intc.zero.odd}} 张的行权价尾数不是零或五；"
                "尾数为零或五的行权价持仓量中位数 {{oi.intc.med5}} 张；持仓量最大的合约按 {{sp.cap20}} 覆盖也要占其持仓量的 "
                "{{oi.intc.minratio}}。所以 INTC 容量不够不是缺值造成的，而是按 13F 股数算的张数远大于单个合约的持仓量；"
                "用执行账户的实际股数重算前，这只是示例")
    else:
        intc = "。INTC 有合约容量够（{{oi.intc.minratio}}）"
    return head + intc


def a2x_list(rows):
    """§0.1 第 3 条：季度截面秩相关 CI 不含 0 的行。rows：[(signal, id, label, CI 位置)]，只含 CI 不含 0 的行。"""
    def name(sig, id_, lab):
        if id_.startswith("H"):
            return id_
        m = re.match(r"G\d+", lab)
        g = m.group(0) if m else lab
        return g + ("（含事件版本）" if sig.endswith("_inc_pct") else "")
    cn = {2: "两", 3: "三", 4: "四", 5: "五"}

    def grp(items):
        out, seen = [], {}
        for s, i, l in items:
            seen.setdefault(name(s, i, l), []).append(1)
        for k, v in seen.items():
            out.append(k if len(v) == 1 else f"{k} 的{cn.get(len(v), '多')}个版本")
        return "、".join(out)
    pos = [(s, i, l) for s, i, l, p in rows if p == 1]
    neg = [(s, i, l) for s, i, l, p in rows if p == -1]
    parts = []
    if pos:
        parts.append(f"为正的是 {grp(pos)}")
    if neg:
        parts.append(f"为负的是 {grp(neg)}")
    return "，".join(parts) if parts else "没有"


def tercile_read(lo, mid, hi):
    """§1.2：按开仓到到期的股价收益三等分，合并组全部虚值档 T1_vol mid。"""
    nums = "股价收益最低的三分之一路径上 {{ter.pool.all.lo}}、中间 {{ter.pool.all.mid}}、最高的三分之一上 {{ter.pool.all.hi}}"
    if lo < 0 and hi < 0 and mid > 0:
        return ("按 mid，" + nums + "：大涨大跌两端都亏，走势平稳时赚。所以 T1 衡量的是卖出实现方差，"
                "平均值取决于样本期实际波动相对 IV 的大小，不是“只在大涨时亏”")
    return "按 mid，" + nums + "（表 1.1）"


def tool_use(box_own, box_pool):
    """§0.3 第 4 条与 §5 开头：手工评分脚本现在有没有用。"""
    if box_own <= 0 and box_pool <= 0:
        return ("{{cur.next}} 重估前不需要运行 `src/cc14/rich/score_quotes.py`：它对任何报价都只会给出“不操作”。"
                "它现在的用处只是查看单张合约的价格路径与 T3 格。重估需要 {{px.last}} 以后的期权链与日价格，数据源须先经法务确认；"
                "请指定由谁、何时按 `README.md` 的复算方法在项目副本里运行 `src/cc14/rich/model.py` 重估。"
                "重估后不要只看两个 ŷ 上界是否大于 0（上界可以只因 λ 变小、系数变大而转正，也不说明有真实合约通过），"
                "而要运行 `src/cc14/rich/doc/refit_share.py --fit-year <重估年份>`，看最近 {{oos.weeks}} 个周首戳的真实候选中"
                "有多少通过条件 (a)（脚本先去掉已进该年训练集的候选，只对样本外的打分；§0.1 第 7 条）")
    return "重估后的模型可能对个别报价给出“卖 call”，减仓前请逐张评分（§5）"


def refit_now(n_pass_own, n_pass_pool, n_pos):
    """§0.1 第 7 条：现有（2026 年）拟合下重估判据的取值。"""
    s = ("按 2026 年拟合（{{oos.first}} 到 {{oos.last}} 的样本外预测），通过的是本股模型 {{oos.own.pass}} / {{oos.own.n}} 张、"
         "借用同业模型 {{oos.pool.pass}} / {{oos.pool.n}} 张")
    if n_pass_own == 0 and n_pass_pool == 0:
        return s + ("；预测 T1_bid > 0 的也是 {{oos.pos}} 张" if n_pos == 0 else "；预测 T1_bid > 0 的有 {{oos.pos}} 张，但都没进本股前 {{sp.top30}}") + "。"
    return s + "：已有真实候选通过条件 (a) 的模型部分，§0.1 第 6 条“条件 (a) 不会成立”的读法须重看。"


def t3_names(n_cc, n_lmt, n_cc_near, dir_ok, hcells=(), n_near=0, short_names=""):
    """表 3.11 下：持仓组名字层面 T3 格（36–52 天档整档在 DTE 25–52 内；21–35 天档部分在内）。
    先报未校正的计数（CI 不含 0 的格数，按方向）；再报名字层面一族的 Holm 结果（t3_matrix 的 holm_status）。
    n_cc、n_lmt：36–52 天档未校正 CC 显著、LMT 显著格数；n_cc_near：其中 CC 显著且虚值在 [0,5%)、[5,10%) 的格数；
    dir_ok：近平值 T3 是否随股价方向反号；hcells：Holm 通过的格 [(编号, 期限档, 方向 ±1)]，36–52 在前；
    n_near：近阈值格数；short_names：通过的格中属于历史短名字（规则清单“仅 FORM ENTG”）的名字（顿号连接，空 = 没有）。"""
    s = ("名字层面（探索）：持仓组 {{nm.hold.n}} 只（{{nm.hold}}）在 36–52 天档（整档在 DTE 25–52 内）的 {{t3n.in.n}} 格"
         "（名字 × 虚值档 × 跨或不跨财报）中，未校正时 CI 在 0 之上（CC 显著）{{t3n.in.cc}} 格、CI 在 0 之下（LMT 显著）{{t3n.in.lmt}} 格，"
         "无 CI 或无样本 {{t3n.in.na}} 格；部分在期限内的 21–35 天档分别为 {{t3n.part.cc}} 格、{{t3n.part.lmt}} 格。以上是未校正的计数。")

    def one(i):
        return (f"{_ph(f't3nh{i}.level')} 虚值 {_ph(f't3nh{i}.otm')}、{_ph(f't3nh{i}.earn')}财报"
                f" {_ph(f't3nh{i}')} [{_ph(f't3nh{i}.lo')}, {_ph(f't3nh{i}.hi')}]")

    parts = []
    for db, key in (("36–52", "in"), ("21–35", "part")):
        cs_ = [i for i, d, _ in hcells if d == db]
        parts.append(f"{db} 天档 {_ph(f't3nh.{key}.n')} 格" + (f"（{'；'.join(one(i) for i in cs_)}）" if cs_ else ""))
    s += "名字层面各格另成一族做 Holm 校正（§2.3），持仓组通过的：" + "，".join(parts)
    dirs = {d for _, _, d in hcells}
    if dirs == {1}:
        s += "，方向都是 CC（卖 call 更好），没有 LMT"
    elif dirs == {-1}:
        s += "，方向都是 LMT（挂限价单更好），没有 CC"
    elif dirs:
        s += "；其中 CC {{t3nh.cc}} 格、LMT {{t3nh.lmt}} 格"
    if n_near:
        s += "；另有近阈值 {{t3nh.near}} 格"
    if short_names:
        s += ("。通过的格中 {{t3nh.short}} 格来自历史短的 {{t3nh.short.names}}（§6 第 2 条），格内只有 "
              "{{t3nh.short.ne.min}}–{{t3nh.short.ne.max}} 个不同到期")
    if n_cc == 0 and n_lmt == 0 and not hcells:
        return s + "。"
    s += "。名字层面只作探索，逐名样本小，不能据此逐名放行卖 call 或逐名改挂限价单"
    if n_cc and n_cc_near and dir_ok:
        s += ("；36–52 天档未校正 CC 显著的 {{t3n.in.cc}} 格中 {{t3n.in.cc.near}} 格在虚值 [0,5%)、[5,10%)，K 贴近现价时 T3 含股价方向暴露"
              "（表 1.1 近平值的 T3 随股价方向反号，§0.1 第 5 条）")
    return s + "。"


def t3_names_short(n_h, n_short):
    """§0.1 第 5 条末句：名字层面 Holm 结果的指引（标题只管组层面）。"""
    if not n_h:
        return "名字层面（探索）持仓组在 21–35 与 36–52 天档没有一格通过 Holm 校正（表 3.11 下）"
    return ("名字层面（探索）持仓组在 21–35 与 36–52 天档有 {{t3nh.n}} 格通过 Holm 校正"
            + ("，其中 {{t3nh.short}} 格来自历史短的 {{t3nh.short.names}}" if n_short else "") + "，都只作探索（表 3.11 下）")


def default_reason3(dir_ok):
    """§0.3 第 1 条理由 ③。"""
    return ("T3 在组层面多重检验后没有可靠差别（名字层面只作探索，§3.6）" + ("；近平值的正点估计含股价方向暴露（§0.1 第 5 条）" if dir_ok else "（§0.1 第 5 条）"))


MODEL_LAB = {"own": "本股模型", "pooled": "合并模型（借用同业模型）"}


def a3_holm_prefix(mdl, subset, scope):
    """MODEL.md 的 A3 秩相关表中 mid 行的行首（模型 | 子集 | 范围 | 目标 |）。"""
    return f"| {MODEL_LAB[mdl]} | {subset} | {scope} | mid | "


def a3_holm_cell(mdl, subset, scope):
    """从 MODEL.md 的 A3 秩相关表读该行“Holm”一格的原文（第 6 格）；找不到或为空即报错。"""
    pre = a3_holm_prefix(mdl, subset, scope)
    hits = [ln for ln in load_txt(MOMD) if ln.startswith(pre)]
    if len(hits) != 1:
        raise SystemExit(f"{MOMD}：以 {pre!r} 开头的行 {len(hits)} 行（应为 1 行）")
    cell = [c.strip() for c in hits[0].strip().strip("|").split("|")][5]
    if not cell:
        raise SystemExit(f"{MOMD}：{pre!r} 的 Holm 格为空")
    return cell


# ============================================================== 规格常数（text：原文引自规格或脚本）
def spec_consts():
    T("sp.cover", SPEC, "覆盖 20–30%", "20–30%", ["仍生效"])
    T("sp.tenor", SPEC, "期限 1–2 个月", "1–2 个月", ["仍生效"])
    T("sp.fee", SPEC, "f = 0.01 美元/股", "0.01 美元", ["记决策日 t"])
    T("sp.top30", SPEC, "位于本股前 30%", "30%", ["判断三选一"])
    T("sp.cap", SPEC, "持仓量的 25%", "25%", ["判断三选一"])
    T("sp.cap20", SPEC, "按 20% 覆盖所需张数", "20%", ["判断三选一"])
    T("sp.xs", SPEC, "x ∈ {5%, 10%, 15%, 20%}", "5%、10%、15%、20%")
    T("sp.hist26", SPEC, "至少 26 个", "26", ["规则组只在"])
    T("sp.trig10", SPEC, "触发率 < 10%", "10%", ["报告触发率"])
    T("sp.trig30", SPEC, "规则组开仓 < 30 笔", "30", ["报告触发率"])
    T("sp.boot", SPEC, "按日历季度整块自助 2000 次", "2000", ["推断"])
    T("sp.blk8", SPEC, "季度块 < 8 不报 CI", "8", ["推断"])
    T("sp.holm", SPEC, "Holm 校正后 < 0.05", "0.05", ["（R5）：单侧自助 p"])
    T("sp.ne30", SPEC, "≥ 30 个不同（名字, 到期）", "30", ["（R5）：单侧自助 p"])
    T("sp.ne60", SPEC, "< 60 时只列数字", "60", ["持仓组约 94%"])
    T("sp.dte52", SPEC, "7 ≤ DTE ≤ 52", "7 ≤ DTE ≤ 52", ["候选"])
    T("sp.otm40", SPEC, "0 ≤ K/S_t − 1 ≤ 40%", "40%", ["候选"])
    T("sp.bid005", SPEC, "bid ≥ 0.05", "bid ≥ 0.05", ["候选"])
    T("sp.spr50", SPEC, "(a − b)/m ≤ 50%", "50%", ["候选"])
    T("sp.pct120", SPEC, "至少 120 个观测", "120", ["名字内分位"])
    T("sp.pct730", SPEC, "(t − 730 天, t)", "730", ["名字内分位"])
    T("sp.pct365", SPEC, "跨度 ≥ 365 天", "365", ["名字内分位"])
    T("sp.own52", SPEC, "至少 52 个不同周有候选", "52", ["有本股期权历史"])
    T("sp.lam", SPEC, "10^{−3…3}（13 点）", "13", ["每个 Y"])
    T("sp.x2", SPEC, "X = 在 E 前 16–25 个交易日开仓", "16–25", ["配对比较"])
    T("sp.y2", SPEC, "Y = 在 E 后第 1–5 个交易日开仓", "1–5", ["配对比较"])
    T("sp.pair_dte", SPEC, "DTE 25–52、跨 E", "25–52", ["配对比较"])
    T("sp.a6dte", SPEC, "DTE 25–52 中最接近 35 天", "35", ["对 x ∈"])
    T("sp.a6tol", SPEC, "|K/S_t − 1 − x| ≤ 2.5%", "2.5%", ["对 x ∈"])
    T("sp.long", SPEC, "DTE 53–70（当前 1–2 个月的标准月度合约大多是 56 天）", "56", ["期限（R8、PR2）"])
    T("sp.mu20", SPEC, "股价涨了 20 倍的名字（如 MU）", "20", ["v0.3 修订"])
    T("sp.5360", SPEC, "53–60 天没有期权历史", "53–60", ["A5 期限"])
    J("st.rn10", MANS, ["parameters", "min_ne_cell_sens"], "i")
    T("sp.15", SPEC, "15 格一族", "15", ["用语"])
    T("sp.spot2", SPEC, "标的价与最近收盘偏离 > 2%", "2%", ["手工评分脚本"])


# ============================================================== 文首与 §0
def sec_head():
    J("asof", MANC, ["asof"], "date")
    J("valid", MANC, ["valid_until"], "raw")


def a1_row(scope, measure, otm, dte):
    return {"scope": scope, "measure": measure, "otm_bin": otm, "dte_bin": dte}


ALLC = {"period": "all", "monthly": "all", "otm_bin": "全部", "dte_bin": "全部"}


def sec0():
    # 第 1 条：平均贵不贵
    for sc, key in (("合并", "pool"), ("持仓组", "hold"), ("对照组", "ctrl")):
        w = dict(ALLC, scope=sc)
        CI(f"a1.{key}.mid", A1C, w, ("mid", "mid_lo", "mid_hi"), "sf2")
        CI(f"a1.{key}.bid", A1C, w, ("bid", "bid_lo", "bid_hi"), "sf2")
        C(f"a1.{key}.ne", A1C, w, "n_ne", "i")
        C(f"a1.{key}.names", A1C, w, "n_names", "i")
        K(f"a1.{key}.hs", ck("sub", cs(A1C, w, "mid"), cs(A1C, w, "bid")), "f2")
    wp = dict(ALLC, scope="合并")
    C("a1.pool.rows", A1C, wp, "n_rows", "i")
    C("a1.pool.q", A1C, wp, "n_blocks", "i")
    C("a1.pool.ret_bid", A1C, wp, "retain_bid", "f2")
    g = lambda c: val(A1C, wp, c)
    txt = avg_answer(g("mid_lo"), g("mid_hi"), g("bid_lo"), g("bid_hi"))
    if ci_pos(g("mid_lo"), g("mid_hi")) == 1 or ci_pos(g("bid_lo"), g("bid_hi")) >= 0:
        raise SystemExit("A1 合并组的平均结论已变（mid 或 bid 的 CI 不再如模板所写），须改写 §0 第 1 条")
    blocks["avg_answer"] = lambda: txt
    head = avg_headline(g("mid_lo"), g("mid_hi"), g("bid_lo"), g("bid_hi"))
    blocks["avg_head"] = lambda: head
    # 波动率点折成股价（36–52 天近平值，合并）
    wv = {"scope": "合并", "period": "all", "monthly": "all", "dte_bin": "36–52", "otm_bin": "[0,5%)"}
    K("v.pt", ck("div", cs(A5T, wv, "T1_bid_S_mean"), cs(A5T, wv, "bid")), "p2")
    C("v.t1s", A5T, wv, "T1_bid_S_mean", "ap2")
    C("v.bid", A5T, wv, "bid", "sf2")
    C("v.prem", A5T, wv, "prem_bid_mean", "p1")
    if val(A5T, wv, "T1_bid_S_mean") >= 0 or val(A5T, wv, "bid") >= 0:
        raise SystemExit("36–52 天近平值的 T1_bid 不再为负，须改写 §0.0 第 1 条与 §1.2 的“亏”")
    bid_pos_all = ci_pos(g("bid_lo"), g("bid_hi"))

    # 第 2 条：最贵的格
    fam = load_csv(A1F)
    npass = {sc: int(((fam.scope == sc) & (fam.measure == "mid") & (fam.is_pass.astype(str) == "True")).sum()) for sc in ("合并", "持仓组")}
    blocks["a1_head"] = lambda: a1_headline(npass["合并"], npass["持仓组"])
    C("a1f.pool.npass", A1F, {"scope": "合并", "measure": "mid", "is_pass": True}, "otm_bin", "i", "count")
    C("a1f.hold.npass", A1F, {"scope": "持仓组", "measure": "mid", "is_pass": True}, "otm_bin", "i", "count")
    C("a1f.pool.bidpass", A1F, {"scope": "合并", "measure": "bid", "is_pass": True}, "otm_bin", "i", "count")
    C("a1f.hold.bidpass", A1F, {"scope": "持仓组", "measure": "bid", "is_pass": True}, "otm_bin", "i", "count")
    passing = fam[(fam.measure == "mid") & (fam.is_pass.astype(str) == "True")]
    cells = sorted({(r.otm_bin, r.dte_bin) for r in passing.itertuples()})
    if cells != [("[25,40%]", "7–20")]:
        raise SystemExit(f"A1 满足“贵”的格已变为 {cells}，须改写 §0 第 2 条与 §3.1")
    for sc, key in (("合并", "pool"), ("持仓组", "hold")):
        for ms in ("mid", "bid"):
            w = a1_row(sc, ms, "[25,40%]", "7–20")
            CI(f"hot.{key}.{ms}", A1F, w, ("est", "lo", "hi"), "sf2")
            K(f"hot.{key}.{ms}.v", ck("a1", cs(A1F, w, "is_pass"), cs(A1F, w, "is_uncertain")), "a1m" if ms == "mid" else "a1b")
        w = a1_row(sc, "mid", "[25,40%]", "7–20")
        C(f"hot.{key}.ne", A1F, w, "n_ne", "i")
        C(f"hot.{key}.names", A1F, w, "n_names", "i")
        CI(f"hot.{key}.cw", A1F, w, ("cw_est", "cw_lo", "cw_hi"), "sf2")
        C(f"hot.{key}.cw.pass", A1F, w, "cw_pass", "yn")
        CI(f"hot.{key}.rn", A1F, w, ("rn_est", "rn_lo", "rn_hi"), "sf2")
        C(f"hot.{key}.rn.n", A1F, w, "rn_n_names", "i")
        C(f"hot.{key}.rn.pass", A1F, w, "rn_pass", "yn")
        CI(f"hot.{key}.t3", A1F, w, ("T3_mean", "T3_lo", "T3_hi"), "sp3")
        C(f"hot.{key}.prem", A1F, w, "prem_bid_mean", "p3")
        for flag in ("cw_pass", "rn_pass"):
            if _truth(val(A1F, w, flag)):
                raise SystemExit(f"{sc} [25,40%]×7–20 的敏感性 {flag} 已通过，须改写 §0 第 2 条的“脆弱”")
    # v0.2 公式（规格 §1 要求作敏感性）
    def a1v(w, p_col, u_col):
        return 1 if _truth(val(A1F, w, p_col)) else (0 if _truth(val(A1F, w, u_col)) else -1)
    vv = {}
    for sc, key in (("合并", "pool"), ("持仓组", "hold")):
        for ms in ("mid", "bid"):
            w = a1_row(sc, ms, "[25,40%]", "7–20")
            CI(f"hot.{key}.v2.{ms}", A1F, w, ("v2_est", "v2_lo", "v2_hi"), "sf2")
            K(f"hot.{key}.v2.{ms}.v", ck("a1", cs(A1F, w, "v2_pass"), cs(A1F, w, "v2_uncertain")), "a1m" if ms == "mid" else "a1b")
            K(f"hot.{key}.v2.{ms}.hb", ck("coalesce", cs(A1F, w, "v2_p_holm_hiB"), cs(A1F, w, "v2_p_holm")), "f4")
            vv[(key, ms)] = (a1v(w, "is_pass", "is_uncertain"), a1v(w, "v2_pass", "v2_uncertain"))
    for sc, key in (("合并", "pool"), ("持仓组", "hold")):
        C(f"a1f.{key}.v2pass", A1F, {"scope": sc, "measure": "mid", "v2_pass": True}, "otm_bin", "i", "count")
        C(f"a1f.{key}.v2bidpass", A1F, {"scope": sc, "measure": "bid", "v2_pass": True}, "otm_bin", "i", "count")
    v2cells = sorted({(r.otm_bin, r.dte_bin) for r in fam[fam.v2_pass.astype(str) == "True"].itertuples()})
    if any(c != ("[25,40%]", "7–20") for c in v2cells):
        raise SystemExit(f"v0.2 公式下满足判定的格含 {v2cells}，须改写 §0 第 2 条与 §3.1")
    blocks["bid_formula"] = lambda: bid_formula(vv[("pool", "bid")])
    blocks["v2_bullet"] = lambda: v2_bullet(vv[("pool", "mid")], vv[("pool", "bid")], vv[("hold", "mid")])
    whp = a1_row("合并", "mid", "[25,40%]", "7–20")
    hot = hot_short(vv[("pool", "bid")][0], _truth(val(A1F, whp, "cw_pass")), _truth(val(A1F, whp, "rn_pass")),
                    {(g, ms): vv[(g, ms)] for g, ms, _ in V2_LAB})
    blocks["box_rich"] = lambda: box_rich(bid_pos_all, hot)
    wpm = a1_row("合并", "mid", "[25,40%]", "7–20")
    C("hot.pool.hb", A1F, wpm, "p_holm_hiB", "f4")
    C("hot.pool.ph", A1F, wpm, "p_holm", "f4")
    wpb = a1_row("合并", "bid", "[25,40%]", "7–20")
    C("hot.pool.bid.hb", A1F, wpb, "p_holm_hiB", "f4")
    C("hot.pool.bid.hblo", A1F, wpb, "p_holm_hiB_lo", "f4")
    C("hot.pool.bid.hbhi", A1F, wpb, "p_holm_hiB_hi", "f4")
    J("bhigh", MANS, ["parameters", "b_high"], "i")
    J("nboot", MANS, ["parameters", "n_boot"], "i")
    C("hot.pool.maxmid", A1F, {"scope": "合并", "measure": "mid", "otm_bin": {"ne": "[25,40%]"}}, "est", "sf2", "max")
    # 同一虚值档在 21–35 天（部分在用户期限内）
    npos = {}
    for sc, key in (("合并", "pool"), ("持仓组", "hold")):
        for ms in ("mid", "bid"):
            w = a1_row(sc, ms, "[25,40%]", "21–35")
            npos[(key, ms)] = ci_pos(val(A1F, w, "lo"), val(A1F, w, "hi"))
            if (key, ms) in (("hold", "mid"), ("hold", "bid"), ("pool", "mid")):
                CI(f"near.{key}.{ms}", A1F, w, ("est", "lo", "hi"), "sf2")
    wn = a1_row("持仓组", "mid", "[25,40%]", "21–35")
    C("near.hold.mid.p1", A1F, wn, "p_one_sided", "f3")
    C("near.hold.mid.ph", A1F, wn, "p_holm", "f3")
    K("near.hold.mid.v", ck("a1", cs(A1F, wn, "is_pass"), cs(A1F, wn, "is_uncertain")), "a1m")
    if has_value(A1F, wn, "p_holm_hiB"):
        raise SystemExit("持仓组 [25,40%]×21–35 mid 有复核后的 Holm p，须改写 §0 第 2 条末句（应引复核值）")
    blocks["near"] = lambda: near_tenor(npos[("hold", "mid")], npos[("hold", "bid")], npos[("pool", "mid")])

    # 第 3 条：信号
    C("h.nfail", A2H, {"measure": "mid", "verdict": "不成立"}, "id", "i", "count")
    C("h.n", A2H, {"measure": "mid"}, "id", "i", "count")
    n_hold = int(val(A2H, {"measure": "mid", "verdict": {"ne": "不成立"}}, "id", "count"))
    blocks["h_head"] = lambda: h_headline(n_hold, int(REG["h.n"].raw))
    if n_hold:
        raise SystemExit("有假设成立，须改写 §0 第 3 条与 §3.2")
    C("h.hmin", A2H, {"measure": "mid"}, "p_holm", "f3", "min")
    C("h.hmin.id", A2H, {"measure": "mid"}, "id", "raw", "argmin:p_holm")
    C("h.hmax", A2H, {"measure": "mid"}, "p_holm", "f3", "max")
    C("h4.hb", A2H, {"measure": "mid", "id": "H4"}, "p_holm_hiB", "f4")
    for sig, key in (("G1_pct", "g2"), ("G10_pct", "g10"), ("G3_pct", "g3")):
        CI(f"sp.{key}", A2S, {"signal": sig, "scope": "合并", "measure": "mid"}, ("rho_mean", "lo", "hi"), "sf3")
    CI("h3.q", A2H, {"measure": "mid", "id": "H3"}, ("est", "lo", "hi"), "sf2")
    for mdl in ("own", "pooled"):
        w = {"model": mdl, "subset": "全部", "scope": "合并", "target": "mid"}
        CI(f"a3.{mdl}.rho", A3S, w, ("rho_mean", "ci_lo", "ci_hi"), "sf3")
        C(f"a3.{mdl}.names", A3S, w, "n_names", "i")
        C(f"a3.{mdl}.r2", A3R, {"model": mdl, "subset": "全部", "scope": "合并", "year": "全部"}, "r2", "sf4")
    wl = {"model": "own", "variant": "去掉前视特征重估 · 全部评估行"}
    CI("a3.own.nola", A3L, wl, ("rho_mid", "rho_ci_lo", "rho_ci_hi"), "sf3")
    if ci_pos(val(A3L, wl, "rho_ci_lo"), val(A3L, wl, "rho_ci_hi")) != 0:
        raise SystemExit("本股模型去掉前视特征后的秩相关 CI 不再含 0，须改写 §0 第 3 条与 §3.3")
    wlp = {"model": "pooled", "variant": "去掉前视特征重估 · 全部评估行"}
    CI("a3.pooled.nola", A3L, wlp, ("rho_mid", "rho_ci_lo", "rho_ci_hi"), "sf3")
    moves = {}
    for mdl, wv_ in (("own", wl), ("pooled", wlp)):
        wo = {"model": mdl, "subset": "全部", "scope": "合并", "target": "mid"}
        d = float(val(A3L, wv_, "rho_mid")) - float(val(A3S, wo, "rho_mean"))
        moves[mdl] = 1 if d > 0 else (-1 if d < 0 else 0)
    blocks["la_example"] = lambda: la_example(moves)
    # A3 排序检验族的 Holm（原文取自 MODEL.md 的“检验族（A3）”一行）
    fam_line = ["**检验族（A3）**"]
    T("a3h.n", MOMD, "有 CI 的检验 8 个", "8", fam_line)
    T("a3h.pos", MOMD, "CI 在 0 之上 4 个、在 0 之下 1 个", "4", fam_line)
    T("a3h.holm", MOMD, "仍在 0 之上 0 个；在 0 之下 0 个", "0", fam_line)
    T("a3h.near", MOMD, "区间跨过 0.05 的近阈值 3 个", "3", fam_line)
    own_cell = a3_holm_cell("own", "全部", "合并")
    T("a3h.own", MOMD, own_cell, own_cell, [a3_holm_prefix("own", "全部", "合并")])
    ph_cell = a3_holm_cell("pooled", "全部", "持仓组")
    T("a3h.pool.hold", MOMD, ph_cell, ph_cell, [a3_holm_prefix("pooled", "全部", "持仓组")])
    # 季度截面秩相关（表 3.4）：CI 不含 0 的行
    wx = {"scope": "合并", "measure": "mid"}
    C("a2x.n", A2S, wx, "signal", "i", "count")
    C("a2x.nx.pos", A2S, dict(wx, lo={"gt": 0}), "signal", "i", "count")
    C("a2x.nx.neg", A2S, dict(wx, hi={"lt": 0}), "signal", "i", "count")
    K("a2x.nx", ck("add", cs(A2S, dict(wx, lo={"gt": 0}), "signal", "count"), cs(A2S, dict(wx, hi={"lt": 0}), "signal", "count")), "i")
    C("a2x.min", A2S, wx, "rho_mean", "sf3", "min")
    C("a2x.max", A2S, wx, "rho_mean", "sf3", "max")
    s2 = load_csv(A2S)
    s2 = s2[(s2.scope == "合并") & (s2.measure == "mid")]
    xrows = [(r.signal, r.id, r.label, ci_pos(r.lo, r.hi)) for r in s2.itertuples() if ci_pos(r.lo, r.hi) != 0]
    blocks["a2x_list"] = lambda: a2x_list(xrows)
    nx_all = len(xrows)
    wn = {"model": "pooled", "subset": "无本股历史", "target": "mid"}
    CI("a3.nohist.rho", A3S, dict(wn, scope="合并"), ("rho_mean", "ci_lo", "ci_hi"), "sf3")
    CI("a3.nohist.ctrl.rho", A3S, dict(wn, scope="对照组"), ("rho_mean", "ci_lo", "ci_hi"), "sf3")
    C("a3.nohist.hold.names", A3S, dict(wn, scope="持仓组"), "n_names", "i")
    C("a3.nohist.hold.rows", A3S, dict(wn, scope="持仓组"), "n_rows", "i")
    if has_value(A3S, dict(wn, scope="持仓组"), "ci_lo"):
        raise SystemExit("借用同业模型 · 无本股历史 · 持仓组 已有 CI，须改写 §3.3 读法")
    wph = {"model": "pooled", "subset": "全部", "scope": "持仓组", "target": "mid"}
    K("a3.pooled.hold.rho.w", ck("ci0", cs(A3S, wph, "ci_lo"), cs(A3S, wph, "ci_hi")), "ci0")
    for mdl, key in (("own", "own"), ("pooled", "pool")):
        K(f"box.{key}.nola", {"kind": "box", "file": FIT_NOLA[mdl], "Y": "2026", "consts": CURPY}, "sf3")
    blocks["box_nola"] = lambda: box_nola(float(REG["box.own.nola"].raw), float(REG["box.pool.nola"].raw))
    a6 = {"model": "own", "period": "全期", "scope": "合并"}
    C("a6.trmin", A6S, a6, "trigger_rate", "p1", "min")
    C("a6.trmax", A6S, a6, "trigger_rate", "p1", "max")
    C("a6.nflag", A6S, dict(a6, flag="样本不足"), "x", "i", "count")
    C("a6.n", A6S, a6, "x", "i", "count")
    C("a6.years", A6S, dict(a6, x=0.05), "rule_years", "join")
    if str(REG["a6.years"].raw) != "2021 2022":
        raise SystemExit("A6 规则组开仓的年份已变，须改写 §0 第 3 条")
    if int(REG["a6.nflag"].raw) != int(REG["a6.n"].raw):
        raise SystemExit("A6 有 x 不再是“样本不足”，须改写 §0 第 3 条与 §3.3")
    C("gate.own.pos.min", A3G, {"model": "own", "Y": {"ge": 2023}}, "share_pred_bid_pos", "p1", "max")
    C("gate.own.int26", A3G, {"model": "own", "Y": 2026}, "intercept", "sf2")
    C("gate.pool.int26", A3G, {"model": "pooled", "Y": 2026}, "intercept", "sf2")
    C("gate.pool.ybar26", A3G, {"model": "pooled", "Y": 2026}, "ybar_train_w", "sf2")
    C("gate.own.ybar26", A3G, {"model": "own", "Y": 2026}, "ybar_train_w", "sf2")
    C("gate.own.int21", A3G, {"model": "own", "Y": 2021}, "intercept", "sf2")
    C("gate.own.lam26", A3G, {"model": "own", "Y": 2026}, "lambda", "g4")
    C("gate.pool.lam26", A3G, {"model": "pooled", "Y": 2026}, "lambda", "g4")
    for mdl, key in (("own", "own"), ("pooled", "pool")):
        _reg(f"cv.{key}.spread", Entry({"kind": "json", "file": FIT[mdl], "path": ["2026", "cv_sse"], "agg": "relspread"}, "p2"))
    # 重估判据（§0.1 第 7 条）：最近若干个周首戳的真实候选中条件 (a) 模型部分通过的张数
    T("oos.weeks", RSF, "WEEKS = 13", "13")
    wk = int(REG["oos.weeks"].doc)
    for mdl, key in (("own", "own"), ("pooled", "pool")):
        K(f"oos.{key}.n", oos(mdl, "n", wk), "i")
        K(f"oos.{key}.pass", oos(mdl, "pass", wk), "i")
    K("oos.pos", oos("all", "pos", wk), "i")
    K("oos.first", oos("all", "first", wk), "date")
    K("oos.last", oos("all", "last", wk), "date")
    if {str(REG["oos.first"].raw)[:4], str(REG["oos.last"].raw)[:4]} != {"2026"}:
        raise SystemExit("重估判据的窗口不再全在 2026 年，须改写 §0.1 第 7 条的“按 2026 年拟合”")
    blocks["refit_now"] = lambda: refit_now(int(REG["oos.own.pass"].raw), int(REG["oos.pool.pass"].raw), int(REG["oos.pos"].raw))
    C("gate.own.int22", A3G, {"model": "own", "Y": 2022}, "intercept", "sf2")

    # 第 4 条：财报与期限
    for ms, key in (("T1_bid 年化", "t1b"), ("T3 年化", "t3")):
        w = {"version": "时点一致版", "scope": "合并", "period": "all", "measure": ms}
        CI(f"a4.{key}", A4P, w, ("est", "lo", "hi"), "sp2")
        C(f"a4.{key}.v", A4P, w, "verdict", "raw")
        C(f"a4.{key}.win", A4P, w, "win_rate", "p1")
    C("a4.nev", A4P, {"version": "时点一致版", "scope": "合并", "period": "all", "measure": "T3 年化"}, "n_events", "i")
    for db in DTE_BINS:
        w = {"scope": "合并", "period": "all", "monthly": "all", "otm_bin": "全部", "dte_bin": db}
        C(f"a5.{db}.bid", A5T, w, "ann_bid", "sp2")
        K(f"a5.{db}.t3w", ck("ci0", cs(A5T, w, "ann_T3_lo"), cs(A5T, w, "ann_T3_hi")), "ci0")
        K(f"a5.{db}.bw", ck("ci0", cs(A5T, w, "ann_bid_lo"), cs(A5T, w, "ann_bid_hi")), "ci0")
    # A4 按开仓时距财报的交易日数分档（探索）
    mid_pos, bid_pos, hold = {}, {}, {}
    for k in A4_KEYS:
        for sc_, key in (("合并", "pool"), ("持仓组", "hold")):
            w = {"bin": A4_BIN[k], "cross": "全部", "scope": sc_}
            if key == "pool":
                C(f"a4b.{k}.bin", A4B, w, "bin", "raw")
            CI(f"a4b.{k}.{key}.mid", A4B, w, ("mid", "mid_lo", "mid_hi"), "sf2")
            CI(f"a4b.{k}.{key}.bid", A4B, w, ("bid", "bid_lo", "bid_hi"), "sf2")
            if _truth(val(A4B, w, "insufficient")):
                raise SystemExit(f"A4 分档 {w} 标“样本不足”，须改写 §0.0 第 2 条")
        wp_ = {"bin": A4_BIN[k], "cross": "全部", "scope": "合并"}
        wh_ = dict(wp_, scope="持仓组")
        mid_pos[k] = ci_pos(val(A4B, wp_, "mid_lo"), val(A4B, wp_, "mid_hi"))
        bid_pos[k] = ci_pos(val(A4B, wp_, "bid_lo"), val(A4B, wp_, "bid_hi"))
        hm = float(val(A4B, wh_, "mid"))
        hold[k] = (1 if hm > 0 else (-1 if hm < 0 else 0), ci_pos(val(A4B, wh_, "mid_lo"), val(A4B, wh_, "mid_hi")))
    pm_ = lambda k, c: float(val(A4B, {"bin": A4_BIN[k], "cross": "全部", "scope": "合并"}, c))
    order = sorted(A4_KEYS, key=lambda k: -pm_(k, "mid"))
    ties = [k for k in order[1:] if pm_(order[0], "mid_lo") <= pm_(k, "mid") <= pm_(order[0], "mid_hi")]
    blocks["box_earn"] = lambda: a4_timing(mid_pos, bid_pos, order, hold, ties)
    a5b = [val(A5T, {"scope": "合并", "period": "all", "monthly": "all", "otm_bin": "全部", "dte_bin": d}, "ann_bid") for d in DTE_BINS]
    if not (a5b[2] > a5b[1] > a5b[0]) or max(a5b) >= 0:
        raise SystemExit("A5 年化 T1_bid 按期限的次序或符号已变，须改写 §0 第 4 条")
    w3 = {"scope": "合并", "period": "all", "monthly": "all", "otm_bin": "全部", "dte_bin": DTE_BINS}
    C("a5.t3.n0", A5T, dict(w3, ann_T3_lo={"lt": 0}, ann_T3_hi={"gt": 0}), "ann_T3", "i", "count")
    C("a5.b.nneg", A5T, dict(w3, ann_bid_hi={"lt": 0}), "ann_bid", "i", "count")
    J("a5.dmax", MANP, ["parameters", "dte"], "raw")

    # 第 5 条：T3
    fam3 = {"family": "组层面"}
    C("t3.n", T3M, fam3, "T3_mean", "i", "count")
    C("t3.cc", T3M, dict(fam3, flag="CC 显著"), "T3_mean", "i", "count")
    C("t3.lmt", T3M, dict(fam3, flag="LMT 显著"), "T3_mean", "i", "count")
    C("t3.none", T3M, dict(fam3, flag="≈"), "T3_mean", "i", "count")
    C("t3.ok6", T3M, dict(fam3, cc_wording_ok=True), "T3_mean", "i", "count")
    C("t3.holm", T3M, dict(fam3, holm_status="满足"), "T3_mean", "i", "count")
    C("t3.ok6.part", T3M, dict(fam3, cc_wording_ok=True, dte_bin="21–35"), "T3_mean", "i", "count")
    C("t3.holm.neg", T3M, dict(fam3, holm_status="满足", holm_dir={"lt": 0}), "T3_mean", "i", "count")
    C("t3.ok6.in", T3M, dict(fam3, cc_wording_ok=True, dte_bin="36–52"), "T3_mean", "i", "count")
    t3m = load_csv(T3M)
    f3 = t3m[t3m.family == "组层面"]
    hp = f3[(f3.holm_status == "满足") & (f3.holm_dir > 0)]
    hn = f3[(f3.holm_status == "满足") & (f3.holm_dir < 0)]
    blocks["t3_head"] = lambda: t3_headline(len(hp), int(hp.dte_bin.isin(["21–35", "36–52"]).sum()), len(hn))
    if len(hp) != 1 or len(hn) or hp.iloc[0].dte_bin != "7–20":
        raise SystemExit("T3 组层面 Holm 通过的格已变，须改写 §0 第 5 条与 §3.7")
    r = hp.iloc[0]
    wh = {"level": r.level, "dte_bin": r.dte_bin, "otm_bin": r.otm_bin, "earn": r.earn}
    C("t3h.level", T3R, wh, "level", "raw")
    C("t3h.otm", T3R, wh, "otm_bin", "raw")
    C("t3h.earn", T3R, wh, "earn", "raw")
    CI("t3h", T3R, wh, ("T3_mean", "ci_lo", "ci_hi"), "sp2")
    CI("t3h.fe", T3R, wh, ("ex_fe_mean", "ex_fe_lo", "ex_fe_hi"), "sp2")
    C("t3h.thin", T3R, wh, "thin_names", "join")
    if val(T3R, wh, "ex_fe_lo") > 0:
        raise SystemExit("Holm 通过的格去掉 FORM ENTG 后仍在 0 之上，须改写 §0 第 5 条")
    part = f3[(f3.cc_wording_ok.astype(str) == "True") & (f3.dte_bin == "21–35")]
    if (part.holm_status == "满足").any():
        raise SystemExit("21–35 天档有满足 §6 的格在 Holm 后成立，须改写 §0 第 5 条")
    ins = f3[(f3.cc_wording_ok.astype(str) == "True") & (f3.dte_bin == "36–52")]
    if len(ins) != 2:
        raise SystemExit("DTE 36–52 满足 §6 的格数已变，须改写 §0 第 5 条")
    for i, rr in enumerate(ins.sort_values(["level"]).itertuples()):
        w = {"family": "组层面", "level": rr.level, "dte_bin": rr.dte_bin, "otm_bin": rr.otm_bin, "earn": rr.earn}
        C(f"t3in{i}.level", T3M, w, "level", "raw")
        C(f"t3in{i}.otm", T3M, w, "otm_bin", "raw")
        C(f"t3in{i}.earn", T3M, w, "earn", "raw")
        CI(f"t3in{i}", T3M, w, ("T3_mean", "ci_lo", "ci_hi"), "sp2")
        C(f"t3in{i}.holm", T3M, w, "holm_status", "holm")
    # 你的期限内（36–52 天整档）：平均 T3、按虚值档的形态、限价单成交与 call 被行权
    wt = {"scope": "合并", "period": "all", "monthly": "all", "dte_bin": "36–52", "otm_bin": "全部"}
    CI("t3t", A5T, wt, ("T3_mean", "T3_lo", "T3_hi"), "sp2")
    C("fill.lmt", A5T, wt, "p_lmt", "p1")
    C("fill.cc", A5T, wt, "p_cc", "p1")
    K("fill.gap", ck("div", ck("sub", cs(A5T, wt, "p_lmt"), cs(A5T, wt, "p_cc")), cs(A5T, wt, "p_lmt")), "p0")
    if not float(val(A5T, wt, "p_lmt")) > float(val(A5T, wt, "p_cc")):
        raise SystemExit("36–52 天限价单成交比例不再高于 call 被行权比例，须改写 §0.0 第 4 条与 §0.3 第 1 条")
    signs = {}
    for o in OTM_BINS:
        wo_ = dict(wt, otm_bin=o)
        est = float(val(A5T, wo_, "T3_mean"))
        signs[o] = 1 if est > 0 else (-1 if est < 0 else 0)
    t3_overall = ci_pos(val(A5T, wt, "T3_lo"), val(A5T, wt, "T3_hi"))
    # 股价收益三等分（表 1.1）
    for o, ok in (("全部", "all"), ("[0,5%)", "atm")):
        for tq, tk_ in ((1, "lo"), (2, "mid"), (3, "hi")):
            w = {"scope": "合并", "ret_tercile": tq, "otm_bin": o}
            C(f"ter.pool.{ok}.{tk_}", A1T, w, "mid", "sf2")
            C(f"ter.pool.{ok}.t3.{tk_}", A1T, w, "T3_mean", "sp2")
    tv = lambda o, tq, c: float(val(A1T, {"scope": "合并", "ret_tercile": tq, "otm_bin": o}, c))
    dir_ok = tv("[0,5%)", 1, "T3_mean") < 0 < tv("[0,5%)", 3, "T3_mean")
    blocks["dir_read"] = lambda: dir_read(tv("[0,5%)", 1, "T3_mean"), tv("[0,5%)", 3, "T3_mean"))
    blocks["box_t3"] = lambda: box_t3(t3_overall, t3_pattern(signs), dir_ok)
    blocks["reason3"] = lambda: default_reason3(dir_ok)
    blocks["tercile"] = lambda: tercile_read(tv("全部", 1, "mid"), tv("全部", 2, "mid"), tv("全部", 3, "mid"))
    # 表 3.11 下：持仓组名字层面的 T3 格（探索，未校正）
    holds = json_value(MANP, ["parameters", "names", "持仓组"])
    wn3 = {"family": "名字层面", "level": list(holds)}
    for db, key in (("36–52", "in"), ("21–35", "part")):
        C(f"t3n.{key}.n", T3M, dict(wn3, dte_bin=db), "T3_mean", "i", "count")
        C(f"t3n.{key}.cc", T3M, dict(wn3, dte_bin=db, flag="CC 显著"), "T3_mean", "i", "count")
        C(f"t3n.{key}.lmt", T3M, dict(wn3, dte_bin=db, flag="LMT 显著"), "T3_mean", "i", "count")
        C(f"t3n.{key}.na", T3M, dict(wn3, dte_bin=db, flag=["无 CI", "无样本"]), "T3_mean", "i", "count")
    C("t3n.in.cc.near", T3M, dict(wn3, dte_bin="36–52", flag="CC 显著", otm_bin=["[0,5%)", "[5,10%)"]), "T3_mean", "i", "count")
    fl = set(load_csv(T3M).flag.dropna().astype(str))
    if not fl <= {"CC 显著", "LMT 显著", "≈", "无 CI", "无样本"}:
        raise SystemExit(f"t3_matrix 的 flag 出现新值 {fl}，须改写表 3.11 下的名字层面句")
    # 名字层面一族的 Holm（t3_matrix 的 holm_status、holm_dir）：持仓组、21–35 与 36–52 天档
    wnh = dict(wn3, dte_bin=["21–35", "36–52"])
    for db, key in (("36–52", "in"), ("21–35", "part")):
        C(f"t3nh.{key}.n", T3M, dict(wn3, dte_bin=db, holm_status="满足"), "T3_mean", "i", "count")
    C("t3nh.n", T3M, dict(wnh, holm_status="满足"), "T3_mean", "i", "count")
    C("t3nh.cc", T3M, dict(wnh, holm_status="满足", holm_dir={"gt": 0}), "T3_mean", "i", "count")
    C("t3nh.lmt", T3M, dict(wnh, holm_status="满足", holm_dir={"lt": 0}), "T3_mean", "i", "count")
    C("t3nh.near", T3M, dict(wnh, holm_status="近阈值"), "T3_mean", "i", "count")
    hn_ = t3m[(t3m.family == "名字层面") & t3m.level.isin(list(holds)) & t3m.dte_bin.isin(["21–35", "36–52"])
              & (t3m.holm_status == "满足")].copy()
    if hn_.holm_dir.isna().any() or (hn_.holm_dir == 0).any():
        raise SystemExit("名字层面 Holm 通过的格缺方向，须改写表 3.11 下的名字层面句")
    hn_["_d"] = hn_.dte_bin.map({"36–52": 0, "21–35": 1})
    hn_["_l"] = hn_.level.map({n: k for k, n in enumerate(holds)})
    hn_["_o"] = hn_.otm_bin.map({o: k for k, o in enumerate(OTM_BINS)})
    hcells = []
    for i, r in enumerate(hn_.sort_values(["_d", "_l", "_o", "earn"]).itertuples()):
        w = {"family": "名字层面", "level": r.level, "dte_bin": r.dte_bin, "otm_bin": r.otm_bin, "earn": r.earn}
        C(f"t3nh{i}.level", T3M, w, "level", "raw")
        C(f"t3nh{i}.otm", T3M, w, "otm_bin", "raw")
        C(f"t3nh{i}.earn", T3M, w, "earn", "raw")
        CI(f"t3nh{i}", T3M, w, ("T3_mean", "ci_lo", "ci_hi"), "sp2")
        hcells.append((i, r.dte_bin, 1 if r.holm_dir > 0 else -1))
    short = json_value(MANR, ["parameters", "scopes", "仅 FORM ENTG"])
    ws = dict(wnh, holm_status="满足", level=list(short))
    n_short = int(val(T3M, ws, "T3_mean", "count"))
    C("t3nh.short", T3M, ws, "T3_mean", "i", "count")
    if n_short:
        C("t3nh.short.names", T3M, ws, "level", "raw", "list")
        C("t3nh.short.ne.min", T3M, ws, "n_name_expiry", "i", "min")
        C("t3nh.short.ne.max", T3M, ws, "n_name_expiry", "i", "max")
    short_names = str(val(T3M, ws, "level", "list")) if n_short else ""
    blocks["t3_names"] = lambda: t3_names(int(REG["t3n.in.cc"].raw), int(REG["t3n.in.lmt"].raw), int(REG["t3n.in.cc.near"].raw), dir_ok,
                                          hcells, int(REG["t3nh.near"].raw), short_names)
    blocks["t3_names_short"] = lambda: t3_names_short(len(hcells), n_short)
    if not n_short:
        raise SystemExit("名字层面 Holm 通过的格已不含历史短的名字，须改写 §6 第 2 条")
    C("t3v.n", T3V, {}, "ticker", "i", "count")
    C("t3v.same", T3V, {"same_verdict": True}, "ticker", "i", "count")
    C("t3v.sign", T3V, {"same_sign": True}, "ticker", "i", "count")

    # 第 6 条：当期
    sc = {"scope": SCORE_SCOPE}
    C("cur.n", DEC, sc, "ticker", "i", "count")
    C("cur.none", DEC, dict(sc, decision="不操作"), "ticker", "i", "count")
    C("cur.sell", DEC, dict(sc, decision="卖 call"), "ticker", "i", "count")
    C("cur.lmt", DEC, dict(sc, decision="挂限价单"), "ticker", "i", "count")
    C("cur.box.own", DEC, dict(sc, model_label="本股模型"), "yhat_box_max", "sf3", "max")
    C("cur.box.pool", DEC, dict(sc, model_label="借用同业模型"), "yhat_box_max", "sf3", "max")
    blocks["now_head"] = lambda: now_answer(int(REG["cur.sell"].raw), int(REG["cur.lmt"].raw), int(REG["cur.n"].raw))
    blocks["box"] = lambda: box_answer(float(REG["cur.box.own"].raw), float(REG["cur.box.pool"].raw))
    if int(REG["cur.sell"].raw) or int(REG["cur.lmt"].raw):
        raise SystemExit("当期有“卖 call”或“挂限价单”的判断，须改写 §0 第 6 条与 §4")
    C("cur.span.own", be_file("MU"), {"scope": SCORE_SCOPE}, "yhat_span", "f3", "max")
    C("cur.span.pool", be_file("BE"), {"scope": SCORE_SCOPE}, "yhat_span", "f3", "max")
    C("cur.predmax", DEC, sc, "pred_T1_bid_vol", "sf2", "max")
    if float(REG["cur.predmax"].raw) >= 0:
        raise SystemExit("当期有预测 T1_bid ≥ 0 的合约，须改写 §0 第 6 条与 §4")
    T("cur.next", CURMD, "下一次在 2027-01-04", "2027-01-04", ["模型每年第一个交易日"])
    C("cur.path.pos", DEC, dict(sc, path_ci_lo={"gt": 0}), "ticker", "i", "count")
    C("cur.path.n", DEC, dict(sc, path_ci_lo={"notna": True}), "ticker", "i", "count")
    C("cur.spath.pos", DEC, dict(sc, path_scaled_ci_lo={"gt": 0}), "ticker", "i", "count")
    C("cur.spath.n", DEC, dict(sc, path_scaled_ci_lo={"notna": True}), "ticker", "i", "count")
    T("cur.lowvol", CURMD, "低于 σ̂ 的 11/12 只", "11/12", ["原始本名窗口实现波动中位数对当前 σ̂"])
    # 价格路径与模型的分歧：按当前 σ̂ 标准化后仍有多数合约 CI 下限 > 0 的名字
    dec = load_csv(DEC)
    sdec = dec[dec.scope == SCORE_SCOPE]
    split, split_models = [], []
    scr_bp = load_csv(SCR)
    scr_bp = scr_bp[scr_bp.row_type == "name"].set_index("ticker").bp_13f
    for tk in sorted(FOURTEEN, key=lambda t: -float(scr_bp.get(t, 0.0))):      # 按 13F 权重降序
        x = sdec[sdec.ticker == tk]
        n_s = int(x.path_scaled_ci_lo.notna().sum())
        n_p = int((pd.to_numeric(x.path_scaled_ci_lo, errors="coerce") > 0).sum())
        if n_s and 2 * n_p > n_s:
            ws = {"ticker": tk, "scope": SCORE_SCOPE}
            C(f"path.{tk}.spos", DEC, dict(ws, path_scaled_ci_lo={"gt": 0}), "ticker", "i", "count")
            C(f"path.{tk}.sn", DEC, dict(ws, path_scaled_ci_lo={"notna": True}), "ticker", "i", "count")
            C(f"path.{tk}.iv", DEC, ws, "sigma_K", "p1", "mean")
            C(f"path.{tk}.be", DEC, ws, "sigma_path_scaled_mean0", "p1", "mean")
            mls = sorted(set(x.model_label.astype(str)))
            if len(mls) != 1:
                raise SystemExit(f"{tk} 的可判合约用了多个模型 {mls}，须改写 §0.1 第 6 条")
            split.append(tk)
            split_models.append((tk, mls[0]))
    r2s = [float(REG["a3.own.r2"].raw), float(REG["a3.pooled.r2"].raw)]
    blocks["path_split"] = lambda: path_split(split)
    blocks["path_rule"] = lambda: path_rule(split_models, r2s)
    blocks["path_decide"] = lambda: path_decide(split)
    blocks["path_guide"] = lambda: path_guide(split)
    blocks["box_path"] = lambda: box_path(split)
    n_hold_h = int(val(A2H, {"measure": "mid", "verdict": {"ne": "不成立"}}, "id", "count"))
    blocks["box_timing"] = lambda: box_timing(n_hold_h, nx_all, len(s2), r2s)
    # 容量（条件 (c)）与持仓量的数据质量
    cap_share = float(REG["sp.cap"].doc.rstrip("%")) / 100
    C("cur.cap", DEC, {"scope": SCORE_SCOPE, "ratio_20": {"le": cap_share}}, "ticker", "i", "count")
    scr = load_csv(SCR)
    a_rows = scr[(scr.row_type == "name") & (scr.tier == "A")].sort_values("bp_13f", ascending=False)
    a_names = [tk for tk in a_rows.ticker if int(val(DEC, {"ticker": tk, "scope": SCORE_SCOPE}, "ticker", "count")) > 0]
    for tk in a_names:
        ws = {"ticker": tk, "scope": SCORE_SCOPE}
        C(f"cap.{tk}.ok", DEC, dict(ws, ratio_20={"le": cap_share}), "ticker", "i", "count")
        C(f"cap.{tk}.n", DEC, ws, "ticker", "i", "count")
    blocks["box_cap"] = lambda: box_cap(int(REG["cur.cap"].raw), int(REG["cur.n"].raw), a_names)
    C("oi.na", DEC, {"scope": SCORE_SCOPE, "open_interest": {"notna": False}}, "ticker", "i", "count")
    wi = {"ticker": "INTC", "scope": SCORE_SCOPE}
    C("oi.intc.zero", DEC, dict(wi, open_interest=0), "ticker", "i", "count")
    C("oi.intc.zero.odd", DEC, dict(wi, open_interest=0, strike={"mod5": False}), "ticker", "i", "count")
    C("oi.intc.med5", DEC, dict(wi, strike={"mod5": True}), "open_interest", "i", "median")
    C("oi.intc.minratio", DEC, wi, "ratio_20", "p1", "min")
    blocks["oi_read"] = lambda: oi_read(int(REG["oi.na"].raw), float(REG["oi.intc.minratio"].raw), cap_share)
    blocks["box_now"] = lambda: box_now(float(REG["cur.box.own"].raw), float(REG["cur.box.pool"].raw))
    blocks["tool_use"] = lambda: tool_use(float(REG["cur.box.own"].raw), float(REG["cur.box.pool"].raw))


# ============================================================== 已有证据并列（表 0.1）
def t_prior():
    t = Table("表 0.1", "已有证据（原文摘录）与本研究并列", ["已有证据（原文摘录）", "本研究对应的数字"])
    w = dict(ALLC, scope="合并")
    g3 = {"signal": "G3_pct", "scope": "合并", "measure": "mid"}
    t.add([Cat("RESEARCH_FINDINGS §2 第 10 条：{}",
               ET(RF, "这五只 2019–26 的 30 天 IV 平均是未来 21 日已实现波动的无偏预测（差 +0.4 到 −3.6 个波动率点），事前\"贵\"与事后波动溢价的秩相关约为零",
                  line_has=["期权面没有可收割的系统性溢价"])),
           Cat("A1 合并 mid {} [{}, {}]、bid {} [{}, {}] 个波动率点；H1（IV 对预测）季度截面秩相关 {} [{}, {}]",
               E(A1C, w, "mid", "sf2"), E(A1C, w, "mid_lo", "sf2"), E(A1C, w, "mid_hi", "sf2"),
               E(A1C, w, "bid", "sf2"), E(A1C, w, "bid_lo", "sf2"), E(A1C, w, "bid_hi", "sf2"),
               E(A2S, g3, "rho_mean", "sf3"), E(A2S, g3, "lo", "sf3"), E(A2S, g3, "hi", "sf3"))])
    wh3 = {"measure": "mid", "id": "H3"}
    t.add([Cat("RESEARCH_FINDINGS §2 第 8 条（B-1）：{}。B-1 的判据是相对持有的总回报，被股价漂移主导",
               ET(RF, "用 2019–2025 真实 bid 报价，无条件卖 call 的 slice 相对持有不动每期 R0 −4.6%（GOOGL）到 −93.5%（LITE）",
                  line_has=["Phase B-1 已回答"])),
           Cat("改用对冲后的度量（消去一阶方向暴露）：H3（IV 分位高）Q5 − Q1 mid {} [{}, {}]，{}",
               E(A2H, wh3, "est", "sf2"), E(A2H, wh3, "lo", "sf2"), E(A2H, wh3, "hi", "sf2"), E(A2H, wh3, "verdict", "raw"))])
    fam3 = {"family": "组层面"}
    t.add([Cat("T_trim_execution §0 第 1 条：{}{}",
               ET(TT, "在执行时点（到期日 e）CC 与 LMT 没有可靠差别。", line_has=["EW5 的 CC−LMT 均值"]),
               ET(TT, "EW5 的 CC−LMT 均值 -0.32% ~ +0.27%（6 个 期限×x 组合，95% CI 跨 0 的 6/6；上限最接近 0 的是 30 天 15%：+0.002%）",
                  line_has=["在执行时点"])),
           Cat("T3 组层面 {} 格中 CI 含 0 的 {} 格，Holm 校正后仍有差别的 {} 格；逐格对照 T 研究，判定相同 {} / {} 格",
               E(T3M, fam3, "T3_mean", "i", "count"), E(T3M, dict(fam3, flag="≈"), "T3_mean", "i", "count"),
               E(T3M, dict(fam3, holm_status="满足"), "T3_mean", "i", "count"),
               E(T3V, {"same_verdict": True}, "ticker", "i", "count"), E(T3V, {}, "ticker", "i", "count"))])
    w5 = {"scope": "合并", "period": "all", "monthly": "all", "otm_bin": "全部", "dte_bin": "全部"}
    t.add([Cat("T_trim_execution §0 第 2 条：{}", ET(TT, "LMT 的成交概率是 CC 行权概率的 1.6–1.7 倍", line_has=["差额就是"])),
           Cat("合并组：限价单成交比例 {}，call 被行权比例 {}（到期时点，7–52 天）",
               E(A5T, w5, "p_lmt", "p1"), E(A5T, w5, "p_cc", "p1"))])
    wi = {"ticker": "INTC", "dte_bin": "全部"}
    t.add([Cat("T_trim_execution §0 第 6 条：{}", ET(TT, "INTC 一律 LMT", line_has=["6 个组合 CC−LMT 全为负"])),
           Cat("INTC 年化 T3 {} [{}, {}]，年化 T1_bid {} [{}, {}]（探索）",
               E(A5N, wi, "ann_T3", "sp2"), E(A5N, wi, "ann_T3_lo", "sp2"), E(A5N, wi, "ann_T3_hi", "sp2"),
               E(A5N, wi, "ann_bid", "sp2"), E(A5N, wi, "ann_bid_lo", "sp2"), E(A5N, wi, "ann_bid_hi", "sp2"))])
    return t


# ============================================================== §1、§2
def sec12():
    T("sp.v03", SPEC, "T1_vol 改为与股价水平无关的口径（v0.2 公式作敏感性）", "T1_vol 改为与股价水平无关的口径（v0.2 公式作敏感性）", ["| v0.3 |"])
    for i, (key, sig) in enumerate((("h1", "G3_pct"), ("h2", "G4_pct"), ("h4", "G7_evratio"))):
        C(f"la.{key}", A2L, {"signal": sig}, "share_affected", "p1")
    pn = ["parameters", "names"]
    J("nm.hold", MANP, pn + ["持仓组"], "join")
    J("nm.hold.n", MANP, pn + ["持仓组"], "n")
    J("nm.list", MANP, pn + ["只列出"], "join")
    J("nm.ctrl", MANP, pn + ["对照组"], "join")
    J("nm.ctrl.n", MANP, pn + ["对照组"], "n")
    J("nm.nohist", MANP, pn + ["无历史链"], "join")
    J("nm.pool.n", MANS, ["parameters", "scopes", "合并"], "n")
    J("pn.files", MANP, ["counts", "chain_days"], "i")
    J("pn.qual", MANP, ["counts", "qualifying"], "i")
    J("pn.dec", MANP, ["counts", "decision_days"], "i")
    J("pn.rows", MANS, ["counts", "panel_realised_pooled"], "i")
    J("pn.alld", MANS, ["counts", "alldays_realised_pooled"], "i")
    J("pn.q", MANS, ["counts", "panel_quarters"], "i")
    T("pn.top4", PANMD, "MU、INTC、WDC、LITE 占 97.0%", "97.0%", ["持仓组（不含 MRVL）"])
    J("dev.study", MANS, ["deviations"], "n")
    J("dev.model", MANM, ["deviations"], "n")
    J("dev.cur", MANC, ["deviations"], "n")
    J("dev.panel", MANP, ["deviations"], "n")
    C("a3.years.min", f"{MO}/a3_train.csv", {}, "Y", "y", "min")
    C("a3.years.max", f"{MO}/a3_train.csv", {}, "Y", "y", "max")
    J("a3.nlam", MANM, ["parameters", "lambdas"], "n")


# ============================================================== §3 表格
def _a1_table(tid, scope, cap):
    t = Table(tid, cap, ["格（虚值档 × 期限档）", "mid [CI]", "单侧 p", "Holm p（复核后）", "三段 mid（P1 / P2 / P3）", "判定（mid）",
                         "bid [CI]", "Holm p（bid，复核后）", "判定（bid）", "不同（名字, 到期）"])
    fam = load_csv(A1F)
    for otm in OTM_BINS:
        for dte in DTE_BINS:
            wm, wb = a1_row(scope, "mid", otm, dte), a1_row(scope, "bid", otm, dte)
            for w in (wm, wb):
                r = fam[mask(fam, w)].iloc[0]
                if _truth(r.p_holm_bound) and not _isfin(r.p_holm_hiB):
                    raise SystemExit(f"{w}：Holm p 是上界但没有复核值，表 3.1 的写法不适用")
            hm = EK(ck("coalesce", cs(A1F, wm, "p_holm_hiB"), cs(A1F, wm, "p_holm")), "f4")
            hb = EK(ck("coalesce", cs(A1F, wb, "p_holm_hiB"), cs(A1F, wb, "p_holm")), "f4")
            t.add([f"{otm}×{dte}", cat_ci(A1F, wm, ("est", "lo", "hi"), "sf2"), E(A1F, wm, "p_one_sided", "p1s"), hm,
                   Cat("{} / {} / {}", E(A1F, wm, "P1", "sf2"), E(A1F, wm, "P2", "sf2"), E(A1F, wm, "P3", "sf2")),
                   EK(ck("a1", cs(A1F, wm, "is_pass"), cs(A1F, wm, "is_uncertain")), "a1m"),
                   cat_ci(A1F, wb, ("est", "lo", "hi"), "sf2"), hb,
                   EK(ck("a1", cs(A1F, wb, "is_pass"), cs(A1F, wb, "is_uncertain")), "a1b"),
                   E(A1F, wm, "n_ne", "i")])
    return t


def t_a1_pool():
    return _a1_table("表 3.1", "合并", "A1 合并组各格：对冲后卖方损益 T1_vol（波动率点，全期）")


def t_a1_hold():
    return _a1_table("表 3.2", "持仓组", "A1 持仓组各格：对冲后卖方损益 T1_vol（波动率点，全期）")


def t_a2():
    t = Table("表 3.3", "A2 预先规定的假设 H1–H5（合并组，全期；Q5 − Q1 的 T1_vol，波动率点）",
              ["假设", "信号高 → T1_vol 更高？", "Q5 − Q1 mid [CI]", "单侧 p", "Holm p（复核后）", "三段（P1 / P2 / P3）", "对照组", "持仓组",
               "Q5 − Q1 bid [CI]", "Holm p（bid）", "判定", "未满足的条件"])
    for h in ("H1", "H2", "H3", "H4", "H5"):
        wm, wb = {"measure": "mid", "id": h}, {"measure": "bid", "id": h}
        t.add([h, E(A2H, wm, "label", "raw"), cat_ci(A2H, wm, ("est", "lo", "hi"), "sf2"), E(A2H, wm, "p_one_sided", "p1s"),
               EK(ck("coalesce", cs(A2H, wm, "p_holm_hiB"), cs(A2H, wm, "p_holm")), "f4"),
               Cat("{} / {} / {}", E(A2H, wm, "P1_est", "sf2"), E(A2H, wm, "P2_est", "sf2"), E(A2H, wm, "P3_est", "sf2")),
               E(A2H, wm, "ctrl_est", "sf2"), E(A2H, wm, "hold_est", "sf2"),
               cat_ci(A2H, wb, ("est", "lo", "hi"), "sf2"), E(A2H, wb, "p_holm", "f4"),
               E(A2H, wm, "verdict", "raw"), E(A2H, wm, "why_not", "raw")])
    return t


def t_a2x():
    t = Table("表 3.4", "A2 季度截面秩相关（合并组，mid；H1–H5 行是 H 的稳健性版本，其余是探索信号；都不校正）",
              ["信号", "季度均值 [CI]", "为正的季度占比", "季度数"])
    s = load_csv(A2S)
    rows = s[(s.scope == "合并") & (s.measure == "mid")]
    for r in rows.itertuples():
        w = {"signal": r.signal, "scope": "合并", "measure": "mid"}
        lab = Cat("{}：{}", E(A2S, w, "id", "raw"), E(A2S, w, "label", "raw"))
        t.add([lab, cat_ci(A2S, w, ("rho_mean", "lo", "hi"), "sf3"), E(A2S, w, "share_pos", "p0"), E(A2S, w, "n_quarters", "i")])
    return t


def t_a3():
    t = Table("表 3.5", "A3 样本外打分：预测与实现的季度格内秩相关（mid 目标，排序检验族）与去掉前视特征的敏感性（探索）",
              ["模型 · 范围 · 版本", "秩相关均值 [CI]", "Holm（排序检验族）", "OOS R²", "季度数", "名字", "张数"])

    def holm(mdl, subset, scope):
        cell = a3_holm_cell(mdl, subset, scope)
        return ET(MOMD, cell, cell, [a3_holm_prefix(mdl, subset, scope)])
    for mdl, lab in (("own", "本股模型"), ("pooled", "借用同业模型")):
        for scope in ("合并", "持仓组", "对照组"):
            w = {"model": mdl, "subset": "全部", "scope": scope, "target": "mid"}
            t.add([f"{lab} · {scope} · 原模型", cat_ci(A3S, w, ("rho_mean", "ci_lo", "ci_hi"), "sf3"), holm(mdl, "全部", scope),
                   E(A3R, {"model": mdl, "subset": "全部", "scope": scope, "year": "全部"}, "r2", "sf4"),
                   E(A3S, w, "n_quarters", "i"), E(A3S, w, "n_names", "i"), E(A3S, w, "n_rows", "i")])
        if mdl == "pooled":
            for scope in ("合并", "持仓组", "对照组"):
                w = {"model": mdl, "subset": "无本股历史", "scope": scope, "target": "mid"}
                ci = (cat_ci(A3S, w, ("rho_mean", "ci_lo", "ci_hi"), "sf3") if has_value(A3S, w, "ci_lo")
                      else Cat("{}（季度块不足，无 CI）", E(A3S, w, "rho_mean", "sf3")))
                t.add([f"{lab} · 无本股历史的名字 · {scope} · 原模型", ci, holm(mdl, "无本股历史", scope),
                       E(A3R, {"model": mdl, "subset": "无本股历史", "scope": scope, "year": "全部"}, "r2", "sf4"),
                       E(A3S, w, "n_quarters", "i"), E(A3S, w, "n_names", "i"), E(A3S, w, "n_rows", "i")])
        wl = {"model": mdl, "variant": "去掉前视特征重估 · 全部评估行"}
        t.add([f"{lab} · 合并 · 去掉前视特征重估（探索，事后改设定）", cat_ci(A3L, wl, ("rho_mid", "rho_ci_lo", "rho_ci_hi"), "sf3"),
               "不在检验族", E(A3L, wl, "r2", "sf4"),
               E(A3L, wl, "n_quarters", "i"), E(A3L, wl, "n_names", "i"), E(A3L, wl, "n_rows", "i")])
    return t


def t_a6():
    t = Table("表 3.7", "A6 择时规则（本股模型，合并组）：规则组与无条件组用同一选约；逐名、非重叠，相位平均",
              ["比较 · x", "规则组笔数", "无条件组笔数", "触发率", "标记", "规则组所在年份", "T1_vol bid 之差", "年化 T3 之差"])
    for per in ("全期", "同期（规则可触发季度）"):
        for x in (0.05, 0.10, 0.15, 0.20):
            w = {"model": "own", "period": per, "x": x, "scope": "合并"}
            t.add([Cat(per + " · {}", E(A6S, w, "x", "p0")), E(A6S, w, "n_rule_mean", "f1"), E(A6S, w, "n_uncond_mean", "f1"),
                   E(A6S, w, "trigger_rate", "p1"), E(A6S, w, "flag", "raw"), E(A6S, w, "rule_years", "join"),
                   E(A6S, w, "T1_vol_bid_diff", "sf2"), E(A6S, w, "T3_ann_diff", "sp2")])
    return t


def t_gate():
    t = Table("表 3.6", "A3 模型逐年重估：截距与“预测 T1_bid > 0”的占比（全部打分行）",
              ["模型 · 打分年", "截距（波动率点）", "训练加权均值 y", "λ", "预测 T1_bid > 0 的占比"])
    g = load_csv(A3G)
    for r in g.itertuples():
        w = {"model": r.model, "Y": int(r.Y)}
        lab = {"own": "本股模型", "pooled": "借用同业模型"}[r.model]
        t.add([Cat(lab + " · {}", E(A3G, w, "Y", "y")), E(A3G, w, "intercept", "sf2"), E(A3G, w, "ybar_train_w", "sf2"),
               E(A3G, w, "lambda", "g4"), E(A3G, w, "share_pred_bid_pos", "p1")])
    return t


def t_a4():
    t = Table("表 3.8", "A4 财报配对比较 X − Y（定义见 §2.3；年化，按初始持仓的比例）",
              ["版本 · 组别 · 度量", "X − Y [CI]", "双侧 p", "Holm p", "X 较高的财报占比", "财报数", "判定"])
    p = load_csv(A4P)
    for ver in ("时点一致版", "实际日版"):
        for scope in ("合并", "持仓组", "对照组"):
            if ver == "实际日版" and scope != "合并":
                continue
            for ms in ("T1_bid 年化", "T3 年化"):
                w = {"version": ver, "scope": scope, "period": "all", "measure": ms}
                r = p[mask(p, w)].iloc[0]
                has_holm = _isfin(r.p_holm)
                tag = "" if scope == "合并" else "（探索）"
                t.add([f"{ver} · {scope}{tag} · {ms}", cat_ci(A4P, w, ("est", "lo", "hi"), "sp2"), E(A4P, w, "p_two_sided", "f3"),
                       E(A4P, w, "p_holm", "f3") if has_holm else "不在检验族",
                       E(A4P, w, "win_rate", "p1"), E(A4P, w, "n_events", "i"),
                       E(A4P, w, "verdict", "raw") if has_holm else "探索"])
    return t


def t_a5():
    t = Table("表 3.10", "A5 期限（探索；全期，7–52 天）：年化量按每元股票每年计",
              ["组别 · 期限档", "T1_vol bid", "年化 T1_bid [CI]", "年化 T3 [CI]", "年化 T4（与 T3 并列）", "限价单成交 / call 被行权"])
    for scope in ("合并", "持仓组"):
        for db in DTE_BINS + ["全部"]:
            w = {"scope": scope, "period": "all", "monthly": "all", "otm_bin": "全部", "dte_bin": db}
            t.add([f"{scope} · {db}", E(A5T, w, "bid", "sf2"), cat_ci(A5T, w, ("ann_bid", "ann_bid_lo", "ann_bid_hi"), "sp2"),
                   cat_ci(A5T, w, ("ann_T3", "ann_T3_lo", "ann_T3_hi"), "sp2"),
                   Cat("{}（T3 {}）", E(A5T, w, "ann_T4_with_T3", "sp1"), E(A5T, w, "ann_T3", "sp2")),
                   Cat("{} / {}", E(A5T, w, "p_lmt", "p1"), E(A5T, w, "p_cc", "p1"))])
    return t


def t_t3():
    t = Table("表 3.11", "T3 决策矩阵摘要（组层面中 CI 不含 0 的格；T3 = 卖 call − 在 K 挂限价单，到期时点，按初始持仓的比例）",
              ["组 · 期限档 · 虚值档 · 财报", "T3 [CI]", "判定", "满足措辞条件（§2.3）", "Holm 后", "去掉薄名字后 [CI]", "依赖薄名字", "在 DTE 25–52 内"])
    rb = load_csv(T3R)
    f3 = load_csv(T3M)
    f3 = f3[(f3.family == "组层面") & (f3.flag.isin(["CC 显著", "LMT 显著"]))]
    if len(f3) != len(rb):
        raise SystemExit(f"t3_robust 行数 {len(rb)} 与组层面 CI 不含 0 的格 {len(f3)} 不一致")
    for r in rb.itertuples():
        w = {"level": r.level, "dte_bin": r.dte_bin, "otm_bin": r.otm_bin, "earn": r.earn}
        wm = dict(w, family="组层面")
        t.add([f"{r.level} · {r.dte_bin} · {r.otm_bin} · {r.earn}", cat_ci(T3R, w, ("T3_mean", "ci_lo", "ci_hi"), "sp2"),
               E(T3M, wm, "flag", "raw"), E(T3M, wm, "cc_wording_ok", "yn"), E(T3M, wm, "holm_status", "holm"),
               cat_ci(T3R, w, ("ex_thin_mean", "ex_thin_lo", "ex_thin_hi"), "sp2"), E(T3R, w, "depends_thin", "yn"),
               E(T3R, w, "dte_bin", "dterel")])
    return t


def t_a4b():
    t = Table("表 3.9", "A4 按开仓时距财报的交易日数分档（时点一致版，跨与不跨合计；探索，不校正；T1_vol，波动率点）",
              ["档 · 组别", "mid [CI]", "bid [CI]", "财报事件", "不同（名字, 到期）"])
    for k in A4_KEYS:
        for sc_ in ("合并", "持仓组"):
            w = {"bin": A4_BIN[k], "cross": "全部", "scope": sc_}
            t.add([Cat("{} · " + sc_, E(A4B, w, "bin", "raw")), cat_ci(A4B, w, ("mid", "mid_lo", "mid_hi"), "sf2"),
                   cat_ci(A4B, w, ("bid", "bid_lo", "bid_hi"), "sf2"), E(A4B, w, "n_events", "i"), E(A4B, w, "n_ne", "i")])
    return t


def t_t3o():
    t = Table("表 3.12", "T3 按虚值档（合并组，全期，跨与不跨合计；探索，不校正；T3 按初始持仓的比例，不年化）",
              ["期限档 · 虚值档", "T3 [CI]", "CI 位置", "限价单成交 / call 被行权", "bid 权利金占股价"])
    for db in ("21–35", "36–52"):
        for o in OTM_BINS + ["全部"]:
            w = {"scope": "合并", "period": "all", "monthly": "all", "dte_bin": db, "otm_bin": o}
            t.add([f"{db} · {o}", cat_ci(A5T, w, ("T3_mean", "T3_lo", "T3_hi"), "sp2"),
                   EK(ck("ci0", cs(A5T, w, "T3_lo"), cs(A5T, w, "T3_hi")), "ci0"),
                   Cat("{} / {}", E(A5T, w, "p_lmt", "p1"), E(A5T, w, "p_cc", "p1")), E(A5T, w, "prem_bid_mean", "p2")])
    return t


TER_LAB = {1: "股价收益最低的三分之一", 2: "中间三分之一", 3: "最高的三分之一"}


def t_ter():
    t = Table("表 1.1", "T1_vol 与 T3 按开仓到到期的股价收益三等分（全部期限 7–52 天，全期）",
              ["组 · 虚值档 · 路径", "平均股价收益", "T1_vol mid [CI]", "T1_vol bid", "T3 [CI]"])
    for sc_ in ("合并", "持仓组"):
        for o in ("全部", "[0,5%)"):
            for tq in (1, 2, 3):
                w = {"scope": sc_, "ret_tercile": tq, "otm_bin": o}
                t.add([f"{sc_} · {o} · {TER_LAB[tq]}", E(A1T, w, "ret_mean", "sp1"), cat_ci(A1T, w, ("mid", "mid_lo", "mid_hi"), "sf2"),
                       E(A1T, w, "bid", "sf2"), cat_ci(A1T, w, ("T3_mean", "T3_lo", "T3_hi"), "sp2")])
    return t


# ============================================================== §4 当期
def t_now():
    t = Table("表 4.1", "逐名一览（2026-09-25 收盘报价，示例，已过期；DTE 25–52 的可判合约）",
              ["名字", "cc14 分层（13F bp）", "模型", "可判", "卖 call / 挂限价单 / 不操作", "理由含 A_PRED", "最接近盈亏平衡的预测 T1_bid",
               "价格路径 CI 下限 > 0（原始 / 按当前 σ̂ 标准化）", "容量够（条件 (c)）", "53–70 天 / 只列不判"])
    dec = load_csv(DEC)
    for tk in FOURTEEN:
        wn = {"row_type": "name", "ticker": tk}
        tier = Cat("{}（{}）", E(SCR, wn, "tier", "tier"), E(SCR, wn, "bp_13f", "f1"))
        sc = {"ticker": tk, "scope": SCORE_SCOPE}
        n = int(val(DEC, sc, "ticker", "count"))
        tail = Cat("{} / {}", E(DEC, {"ticker": tk, "scope": "超出期权回测期限"}, "ticker", "i", "count"),
                   E(DEC, {"ticker": tk, "scope": "只列不判"}, "ticker", "i", "count"))
        if n == 0:
            nopos = int(val(DEC, {"ticker": tk, "decision": "不适用备兑"}, "ticker", "count"))
            t.add([tk, tier, "无" if not nopos else "无持仓，不适用备兑", E(DEC, sc, "ticker", "i", "count"), "无可判合约", "无", "无", "无", "无", tail])
            continue
        be = be_file(tk)
        closest = Cat("{}（{} K{}）", E(be, {"scope": SCORE_SCOPE}, "pred_bid_max", "sf2", "max"),
                      E(be, {"scope": SCORE_SCOPE}, "expiry", "raw", "argmax:pred_bid_max"),
                      E(be, {"scope": SCORE_SCOPE}, "strike", "g4", "argmax:pred_bid_max"))
        path = Cat("{}/{}；{}/{}", E(DEC, dict(sc, path_ci_lo={"gt": 0}), "ticker", "i", "count"),
                   E(DEC, dict(sc, path_ci_lo={"notna": True}), "ticker", "i", "count"),
                   E(DEC, dict(sc, path_scaled_ci_lo={"gt": 0}), "ticker", "i", "count"),
                   E(DEC, dict(sc, path_scaled_ci_lo={"notna": True}), "ticker", "i", "count"))
        t.add([tk, tier, E(DEC, sc, "model_label", "raw", "list"), E(DEC, sc, "ticker", "i", "count"),
               Cat("{} / {} / {}", E(DEC, dict(sc, decision="卖 call"), "ticker", "i", "count"),
                   E(DEC, dict(sc, decision="挂限价单"), "ticker", "i", "count"),
                   E(DEC, dict(sc, decision="不操作"), "ticker", "i", "count")),
               E(DEC, dict(sc, reason_codes={"contains": "A_PRED"}), "ticker", "i", "count"),
               closest, path, E(DEC, dict(sc, ratio_20={"le": 0.25}), "ticker", "i", "count"), tail])
    return t


def sec4():
    C("cur.all", DEC, {}, "ticker", "i", "count")
    C("cur.long", DEC, {"scope": "超出期权回测期限"}, "ticker", "i", "count")
    C("cur.list", DEC, {"scope": "只列不判"}, "ticker", "i", "count")
    C("cur.own.n", DEC, {"scope": SCORE_SCOPE, "model_label": "本股模型"}, "ticker", "i", "count")
    C("cur.pool.n", DEC, {"scope": SCORE_SCOPE, "model_label": "借用同业模型"}, "ticker", "i", "count")
    C("cur.own.names", DEC, {"scope": SCORE_SCOPE, "model_label": "本股模型"}, "ticker", "raw", "list")
    C("cur.pool.names", DEC, {"scope": SCORE_SCOPE, "model_label": "借用同业模型"}, "ticker", "raw", "list")
    C("cur.intc", DEC, {"scope": SCORE_SCOPE, "reason_codes": {"contains": "X_INTC"}}, "ticker", "i", "count")
    C("cur.intc.n", DEC, {"scope": SCORE_SCOPE, "ticker": "INTC"}, "ticker", "i", "count")
    if int(REG["cur.intc"].raw) != int(REG["cur.intc.n"].raw):
        raise SystemExit("INTC 的可判合约不都带 X_INTC，须改写 §4")
    C("cur.blmt", DEC, {"scope": SCORE_SCOPE, "reason_codes": {"contains": "B_LMT"}}, "ticker", "i", "count")
    J("cur.fill", MANC, ["counts", "cboe_fill"], "i")
    C("cur.short", DEC, {"reason_codes": {"contains": "X_SHORT"}}, "ticker", "raw", "list")


# ============================================================== §5 手工评分
def sec5():
    T("sq.spot", SQ, "R_SPOT   标的价与最近收盘偏离 > 2%", "2%")
    T("sq.time", SQ, "交易日 09:30–16:00，半日市 09:30–13:00", "交易日 09:30–16:00，半日市 09:30–13:00", ["R_TIME"])
    T("sq.ivr", SQ, "R_IV_RANGE 抄录的 IV 不在 1%–400%", "1% 到 400%")
    T("sq.ivm", SQ, "相差 > 5 个波动率点", "5", ["R_IV_MID"])
    T("sq.dte", SQ, "R_DTE DTE 不在 25–70 天", "25–70", ["R_TICKER"])
    T("sq.otm", SQ, "R_OTM K/S − 1 不在 0–40%", "0 到 40%", ["R_TICKER"])
    C("px.last", PX, {}, "date", "date", "maxstr")
    T("sq.stale", SQ, "R_STALE  本地价格文件里没有这个\"最近收盘\"", "R_STALE")
    T("sq.exit", SQ, "不写输出，退出码 2", "2", ["拒绝整个文件"])
    C("qx.n", QX, {}, "row", "i", "count")
    C("qx.scored", QX, {"status": "已评分"}, "row", "i", "count")
    C("qx.refused", QX, {"status": "拒绝评分"}, "row", "i", "count")
    C("qx.codes", QX, {"status": "拒绝评分"}, "reason_codes", "raw", "list")
    C("qx.none", QX, {"decision": "不操作"}, "row", "i", "count")
    C("qx.long", QX, {"decision": "超出期权回测期限"}, "row", "i", "count")
    C("qx.nopos", QX, {"decision": "不适用备兑"}, "row", "i", "count")
    C("qx.nopos.tk", QX, {"decision": "不适用备兑"}, "ticker", "raw", "list")
    wl = {"decision": "超出期权回测期限"}
    if val(QX, wl, "dte", "nunique") != 1 or val(QX, wl, "expiry", "nunique") != 1:
        raise SystemExit("示例中“超出期权回测期限”的行不再是同一个到期，须改写 §5")
    C("qx.long.dte", QX, wl, "dte", "i", "max")
    C("qx.long.exp", QX, wl, "expiry", "raw", "maxstr")
    T("sq.ivfmt", SQ, "可写 0.62、62 或 62%", "0.62、62 或 62%", ["iv（IV"])
    if _box_consts(CURPY)["SCORE_DTE"] != (25.0, 52.0):
        raise SystemExit("current.py 的打分期限不再是 25–52 天，须改写 §5")
    hdr = load_txt(QIN)[0].split(",")
    if hdr[:9] != ["ticker", "expiry", "strike", "bid", "ask", "iv", "oi", "time", "underlying"]:
        raise SystemExit(f"示例报价文件的表头已变：{hdr}，须改写 §5 第 2 步")


# ============================================================== 组装
blocks: dict = {}


def build_content():
    blocks.clear()
    spec_consts()
    sec_head()
    sec0()
    sec12()
    sec4()
    sec5()
    tables = {"t_prior": t_prior, "t_a1_pool": t_a1_pool, "t_a1_hold": t_a1_hold, "t_a2": t_a2, "t_a2x": t_a2x, "t_a3": t_a3,
              "t_a6": t_a6, "t_gate": t_gate, "t_a4": t_a4, "t_a5": t_a5, "t_t3": t_t3, "t_now": t_now,
              "t_a4b": t_a4b, "t_t3o": t_t3o, "t_ter": t_ter}
    return tables, blocks


# ============================================================== 渲染
ALLOWED = [
    # 结构编号
    r"§\s?\d+(\.\d+)*", r"表 \d+\.\d+", r"^#+ \d+(\.\d+)*", r"^\s*\d+\. ", r"第 \d+ (条|行|项)",
    # 标签
    r"\bH[1-5](?![0-9])", r"\bG\d{1,2}(?![0-9])", r"\bA[1-6](?![0-9])", r"\bT[1-4](?![0-9])", r"\bP[1-3](?![0-9])",
    r"\bQ[1-5](?![0-9])", r"\bR[1-8](?![0-9])", r"\bPR[1-6](?![0-9])", r"IV30", r"RV\d+", r"\bF5\b", r"cc14", r"B-1", r"13F",
    r"\bv\d+(\.\d+)?\b", r"EW5", r"t\+1", r"\bR0\b", r"\bR1\b", r"σ\*₃₀", r"R²", r"e\+126", r"Versions/3\.12/bin/python3",
    # 日期
    r"\d{4}-\d{2}-\d{2}", r"\d{4}–\d{2}(?![0-9])", r"(?<![0-9.,])20[12]\d(?![0-9.,%])", r"\d{2}:\d{2}",
    # 档位标签
    r"\[\d+,\d+%[)\]]", r"(?<![0-9.])(7–20|21–35|36–52|25–52|53–70|7–52)(?![0-9])",
    # 公式与比较
    r"√252", r"365/DTE", r"K/S(_t)? − 1\b", r"(?<![0-9.,])[=<>≤≥] 0(?![.,0-9])", r"(不含|含|大于|小于|高于|低于|为|在|接近|升到约) 0(?![.,0-9])",
    r"0 之(上|下)", r"95% ?CI", r"\(1 − ", r"×100",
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
    leftovers = []
    # 模板（展开 BLOCK 之前与之后都查：BLOCK 的写法同样不得含未登记数字）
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
    rows = [(k, e) for k, e in REG.items() if e.loc]
    unused = [k for k, e in REG.items() if not e.loc]
    head = ["编号", "文档中的写法", "出现位置", "行", "列", "类型", "来源文件", "取值说明", "原始值", "格式", "机读条件", "左侧语境", "右侧语境"]
    esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")
    kinds = {}
    for _, e in rows:
        kinds[e.spec["kind"]] = kinds.get(e.spec["kind"], 0) + 1
    manifest = {
        "script": "src/cc14/rich/doc/build_doc.py",
        "template": "src/cc14/rich/doc/template.md",
        "template_sha256": hashlib.sha256(TPL.read_bytes()).hexdigest(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "spec": "research/cc14/rich/SPEC.md v0.3",
        "doc": doc_path.relative_to(ROOT).as_posix() if doc_path.is_relative_to(ROOT) else str(doc_path),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
        "inputs_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in sorted(USED_FILES)},
        "n_entries": len(rows), "n_unused_definitions": len(unused),
    }
    md = ["# 策略文档数字登记（`research/STRATEGY_CC14_RICH.md`）", "",
          "本文件由 `src/cc14/rich/doc/build_doc.py` 与策略文档同时生成，不要手改。文档里的每个数字（以及名单、判定等数据文字）都来自下表的一行。",
          "csv 类按筛选条件取唯一一行（或按写明的聚合）再按格式键格式化；json 类按键路径取值；text 类在来源文件中按原文与定位字样找到一行，写法中的数字都须在该行出现；calc 类是两个取值的运算。",
          "“出现位置”是章节标题（行内，多个用“；”分隔）或表号（表格，另给行名与列名）。“机读条件”是 JSON，供 `src/cc14/rich/verify_rich_doc.py` 独立复核。",
          f"“左侧语境”是 JSON 列表，每次出现一项：[章节标题或表号, 写法左边紧挨着的最多 {ANCHOR_LEN} 个字符]（以换行符开头表示从行首或格首起）；"
          f"“右侧语境”逐项对应：[章节标题或表号, 写法右边紧挨着的最多 {RIGHT_LEN} 个字符]（以换行符结尾表示到行尾或格尾）。",
          "",
          f"条目数：{len(rows)}（" + "，".join(f"{k} {v}" for k, v in sorted(kinds.items())) + "）。", "",
          "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for k, e in rows:
        cells = [k, e.doc, "；".join(e.loc), e.row, e.col, e.spec["kind"], f"`{e.src_file()}`" if e.spec["kind"] != "calc" else e.src_file(),
                 e.where_desc(), e.raw_desc(), FMTS[e.fmt][1] if e.fmt else "照录原文或原文中的数字", e.machine(),
                 json.dumps(e.anchors, ensure_ascii=False), json.dumps(e.rights, ensure_ascii=False)]
        md.append("| " + " | ".join(esc(c) for c in cells) + " |")
    md += ["", "## 运行清单", "", "```json", json.dumps(manifest, ensure_ascii=False, indent=1), "```", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(md), encoding="utf-8")
    return len(rows), unused


DASH_RE = re.compile(r"—|(?<![0-9A-Za-z])–|–(?![0-9A-Za-z])")


def reset():
    REG.clear()
    blocks.clear()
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
        print(f"模板或表格静态文字中占位符以外的数字 {len(leftovers)} 处（不在允许清单内），不生成：", file=sys.stderr)
        for i, ctx in leftovers[:80]:
            print(f"  L{i}: {ctx}", file=sys.stderr)
        sys.exit(1)
    bad = [ln for ln in out.splitlines() if DASH_RE.search(ln)]
    if bad:
        print("文档含破折号（— 或不在两个字母数字之间的 –）：", file=sys.stderr)
        for b in bad[:20]:
            print("  ", b[:160], file=sys.stderr)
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
