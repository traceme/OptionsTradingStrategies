"""从模板生成 research/STRATEGY_CC14.md 与数字登记表 research/cc14/doc_numbers.md（规格 MODEL_SPEC v0.3 §16）。

模板：src/cc14/doc/template.md
- {{id}}          行内数字或数据文字，按本文件的登记从来源文件取值、按格式键格式化。
- {{TABLE:name}}  表格，由本文件的表格函数从 CSV 生成；每个含数字或数据的单元格都登记一条。
- {{BLOCK:name}}  整段（决策卡等），由本文件生成模板文字（其中再含 {{id}} 与 {{TABLE:..}}），先展开再替换。

来源只有五类，全部写进登记表的“机读条件”（JSON），供 src/cc14/verify_cc14_doc.py 独立复核：
- csv：文件 + 筛选条件（where）+ 列 + 聚合（agg）+ 格式键（fmt）；
- json：文件 + 键路径（path）+ 格式键；
- text：文件中同时含原文 src 与定位字样 line_has 的一行；文档写法中的数字都须在该行出现；
- calc：两个取值的运算（op：四则、ci0、rdiff = a/b − 1、maxdev1 = max(1 − a, b − 1)、gt、lt、m1 = a − 1）+ 格式键；
- derived：须调用定价引擎或跨文件汇总的派生量（fn：engine、engine_names、rescreen、rescreen_names、rescreen_elig、pmin、order_stat、set_stat、hstress、set_ex、bt_fund、
  margin_names、cmp_names、trades_stat，
  定义见本文件“派生量”一节）；核对脚本独立实现同名函数，并先复现上游 CSV 的对应值（复现不了即报错）再算派生量；
- 没有“设计值”：本文不引入新参数，参数一律引自规格或脚本输出。
生成时还检查模板中占位符以外的阿拉伯数字：不在允许清单（章节号、表号、日期、代码标签、公式常数等）里的一律报错退出。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/doc/build_doc.py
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
ROOT = Path(__file__).resolve().parents[3]
TPL = HERE / "template.md"
OUT_DOC = ROOT / "research" / "STRATEGY_CC14.md"
OUT_REG = ROOT / "research" / "cc14" / "doc_numbers.md"
MINUS = "−"

SCR = "research/cc14/screen"
DEC = f"{SCR}/decisions.csv"
INP = f"{SCR}/inputs.csv"
SEL = f"{SCR}/selection.csv"
STL = f"{SCR}/stress_limits.csv"
SPL = f"{SCR}/split_plan.csv"
PMIN = f"{SCR}/pmin_tables.csv"
BMAX = f"{SCR}/threshold_tables.csv"
SENS = f"{SCR}/sensitivity.csv"
BTE = f"{SCR}/backtest_evidence.csv"
GATES = f"{SCR}/gates.csv"
PSIM = f"{SCR}/portfolio_sim.csv"
PSTR = f"{SCR}/portfolio_stress.csv"
CALU = f"{SCR}/calibration_used.csv"
FGATES = "research/cc14/facts/gates.csv"
PRIOR = "research/cc14/facts/prior_evidence.csv"
ERISK = "research/cc14/facts/event_risks.csv"
IBX = "research/cc14/facts/ib_execution.csv"
ECAL = "data/cc14/event_calendar.csv"
SPEC = "research/cc14/MODEL_SPEC.md"
VSEL = "research/cc14/vol/selection.json"
VSMR = "research/cc14/vol/smearing_revision.csv"
VBIAS = "research/cc14/vol/bias_by_name_period.csv"
JSTAT = "research/cc14/jumps/name_stats.csv"
JPIT = "research/cc14/jumps/scale_pit_eval.csv"
JCUR = "research/cc14/jumps/implied_vs_realized_current.csv"
JHIST = "research/cc14/jumps/implied_vs_realized_hist_summary.csv"
HGRID = "research/cc14/hist/payoff_grid.csv"
HMKT = "research/cc14/hist/payoff_vs_market.csv"
BTP = "research/cc14/backtest/metrics_pooled.csv"
BTW = "research/cc14/backtest/wording_checks.csv"
CSUM = "research/cc14/backtest/calibration/summary.csv"
CPIT = "research/cc14/backtest/calibration/pit_sel.csv"
CDLT = "research/cc14/backtest/calibration/delta.json"
CPHI = "research/cc14/backtest/calibration/phi.json"
CALCJ = "research/cc14/calc/example_INTC.json"
CALCMD = "research/cc14/calc/CALC_EXAMPLES.md"
CLAUDE = "CLAUDE.md"
PRICES_REPORT = "research/cc14/data/DATA_REPORT_prices.md"
TICKF = "research/cc14/facts/tick_classes.csv"


# ============================================================== 格式
SIGN_EXTRA = 4     # 带正负号的格式：非零值按 nd 位舍入为 0 时，最多再加这么多位小数，直到出现非零数字


def _num(v, nd, scale=1.0, sign=False, suffix="", comma=True):
    x = float(v) * scale
    if not math.isfinite(x):
        raise ValueError(f"非有限值 {v!r}")
    if sign and x != 0:
        # 带正负号的格式用来表达方向（例如 CI 端点是否跨 0）：非零值不能因舍入显示成无符号的 0。
        # 逐位加小数直到出现非零数字；加满仍为 0 时保留符号（+0.0000 / −0.0000）。
        nd0 = nd
        while re.fullmatch(r"-?[0,.]+", f"{x:.{nd}f}") and nd < nd0 + SIGN_EXTRA:
            nd += 1
        s = f"{abs(x):,.{nd}f}" if comma else f"{abs(x):.{nd}f}"
        return ("+" if x > 0 else MINUS) + s + suffix
    s = f"{x:,.{nd}f}" if comma else f"{x:.{nd}f}"
    if s.startswith("-"):
        body = s[1:]
        if re.fullmatch(r"[0,.]+", body):      # 舍入后为 0：不带负号
            s = body
        else:
            s = MINUS + body
    elif sign and not re.fullmatch(r"[0,.]+", s):
        s = "+" + s
    return s + suffix


def _make_fmts():
    f = {}
    for nd in range(7):
        f[f"f{nd}"] = (lambda v, nd=nd: _num(v, nd), f"{nd} 位小数（千分位）")
        z = f"（非零值按 {nd} 位舍入为 0 时逐位加小数，最多加 {SIGN_EXTRA} 位，保留符号）"
        f[f"sf{nd}"] = (lambda v, nd=nd: _num(v, nd, sign=True), f"{nd} 位小数，带正负号" + z)
        f[f"p{nd}"] = (lambda v, nd=nd: _num(v, nd, 100, suffix="%"), f"×100，{nd} 位小数，加 %")
        f[f"sp{nd}"] = (lambda v, nd=nd: _num(v, nd, 100, True, "%"), f"×100，{nd} 位小数，带正负号，加 %" + z)
        f[f"q{nd}"] = (lambda v, nd=nd: _num(v, nd, suffix="%"), f"原值已是百分数，{nd} 位小数，加 %")
        f[f"sq{nd}"] = (lambda v, nd=nd: _num(v, nd, sign=True, suffix="%"), f"原值已是百分数，{nd} 位小数，带正负号，加 %" + z)
    f["i"] = (lambda v: _num(round(float(v)), 0), "整数（千分位）")
    f["raw"] = (lambda v: str(v), "原样")
    f["date"] = (lambda v: str(v)[:10], "日期")
    f["yn"] = (lambda v: "是" if str(v) in ("True", "true", "1", "1.0") else "否", "True 写作“是”，其余写作“否”")
    f["k"] = (lambda v: f"K{float(v):g}", "行权价标签 K + 数值")
    f["argv"] = (lambda v: " ".join(str(x) for x in v), "参数列表以空格连接")
    f["conf"] = (lambda v: "已确认" if str(v) in ("True", "true", "1", "1.0") else "估计", "True 写作“已确认”，其余写作“估计”")
    f["hz"] = (lambda v: {"1y": "1 年", "3y": "3 年"}[str(v)], "1y 写作“1 年”，3y 写作“3 年”")
    f["ci0"] = (lambda v: CI0_TEXT[int(v)], "CI 相对 0 的位置（calc 运算 ci0 的结果）：1 写作“CI 不含 0，为正”，−1 写作“CI 不含 0，为负”，0 写作“CI 含 0”")
    f["blocks"] = (_fmt_blocks, "“名字:季度块数;…”写作“名字（n 块）、…”")
    f["cn"] = (cn_text, "上游原文照录，只做三处改写：ASCII 单引号对改为中文引号；规格章节号改为本文章节（§11.7 → §6.1、§11.5 → §6.4、§9.0 → §4.2），“（§13.1）”与“§13.1，”删去；“BE 月化”写作“盈亏平衡权利金（月化）”")
    f["gate"] = (gate_text, "闸门状态词译成中文：pending → 待确认，fail → 未过，pass → 通过，not_applicable → 不适用")
    f["grade"] = (lambda v: GRADE_TEXT[str(v)], "回测证据等级：有且 CI 不含 0（为负）→ 显著为负；有且 CI 不含 0（为正）→ 显著为正；有但 CI 跨 0 → 不显著；样本不足、无照录")
    f["selst"] = (lambda v: SELST_TEXT[str(v)], "选约状态：no_sell → 不卖，below_20pct → 限额下达不到覆盖下限，ok → 卖，reduced → 卖（张数降到预算内）")
    f["tier"] = (lambda v: TIER_TEXT[str(v)], "分层：A、B、C 照录，none 写作“无持仓”")
    f["mukey"] = (lambda v: MUKEY_TEXT[str(v)], "漂移情景键：mu0 到 mu4 写作 μ0 到 μ4")
    f["capb"] = (lambda v: CAPB_TEXT[str(v)], "容量约束项：OI 照录，volume 写作“成交量”，batch 写作“分批可完成量”，压力照录")
    f["evnote"] = (ev_text, "事件日历备注：按 cn 改写后，删去状态词 declared、estimated、scheduled（与“已确认 / 估计”重复），USD/股 → 美元/股，"
                            "英文月份“October 27-28”写作“10 月 27 日到 28 日”，删去中文节日名后附的英文名")
    f["tick"] = (lambda v: TICK_TEXT[str(v)], "最小变动价位类别：penny 写作“penny 类”，nonpenny 写作“非 penny 类”")
    f["fav3"] = (lambda v: FAV3_TEXT[int(v)], "余量三分类（engine 的 out = cls）作“仍更划算”的判定：1 写作“是”，0 写作“否，约为 0（不足一个最小变动价位）”，−1 写作“否”")
    f["mgn"] = (lambda v: MGN_TEXT[int(v)], "余量三分类（engine 的 out = cls）作标签：1 写作“仍为正”，0 写作“约为 0（不足一个最小变动价位）”，−1 写作“为负”")
    return f


FAV3_TEXT = {1: "是", 0: "否，约为 0（不足一个最小变动价位）", -1: "否"}
MGN_TEXT = {1: "仍为正", 0: "约为 0（不足一个最小变动价位）", -1: "为负"}


CN_MAP = [("§11.7", "§6.1"), ("§11.5", "§6.4"), ("§9.0", "§4.2"), ("（§13.1）", ""), ("（§13.1，", "（"), ("BE 月化 ", "盈亏平衡权利金（月化）"), ("BE 月化", "盈亏平衡权利金（月化）")]
GATE_MAP = [("not_applicable", "不适用"), ("pending", "待确认"), ("fail", "未过"), ("pass", "通过")]
GRADE_TEXT = {"有且 CI 不含 0（为负）": "显著为负", "有且 CI 不含 0（为正）": "显著为正", "有但 CI 跨 0": "不显著", "样本不足": "样本不足", "无": "无"}
SELST_TEXT = {"no_sell": "不卖", "below_20pct": "限额下达不到覆盖下限", "ok": "卖", "reduced": "卖（张数降到预算内）"}
TIER_TEXT = {"A": "A", "B": "B", "C": "C", "none": "无持仓"}
MUKEY_TEXT = {f"mu{i}": f"μ{i}" for i in range(5)}
CAPB_TEXT = {"OI": "OI", "volume": "成交量", "batch": "分批可完成量", "压力": "压力"}
TICK_TEXT = {"penny": "penny 类", "nonpenny": "非 penny 类"}


def cn_text(v):
    s = re.sub(r"'([^'\n]*)'", r"“\1”", str(v))
    for a, b in CN_MAP:
        s = s.replace(a, b)
    return s


EV_WORDS = [("declared；", ""), ("estimated；", ""), ("scheduled；", ""), (" USD/股", " 美元/股")]
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                                      "November", "December"], start=1)}


def ev_text(v):
    """事件日历备注：先按 cn 改写，再把状态词、币种与英文月份译成中文，删去中文节日名后附的英文名。"""
    s = cn_text(v)
    for a, b in EV_WORDS:
        s = s.replace(a, b)
    s = re.sub(r"\b(" + "|".join(MONTHS) + r") (\d{1,2})-(\d{1,2})\b", lambda m: f"{MONTHS[m.group(1)]} 月 {m.group(2)} 日到 {m.group(3)} 日", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff]) [A-Z][A-Za-z' ]*$", "", s)
    return s


def gate_text(v):
    s = str(v)
    for a, b in GATE_MAP:
        s = re.sub(rf"\b{a}\b", b, s)
    return s


CI0_TEXT = {1: "CI 不含 0，为正", -1: "CI 不含 0，为负", 0: "CI 含 0"}


def _fmt_blocks(v):
    out = []
    for part in str(v).split(";"):
        name, n = part.split(":")
        out.append(f"{name}（{int(n)} 块）")
    return "、".join(out)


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


_PQ: dict[str, pd.DataFrame] = {}


def load_parquet(rel):
    if rel not in _PQ:
        _PQ[rel] = pd.read_parquet(ROOT / rel)
        USED_FILES.add(rel)
    return _PQ[rel]


def load_txt(rel):
    if rel not in _TXT:
        _TXT[rel] = (ROOT / rel).read_text(encoding="utf-8").splitlines()
        USED_FILES.add(rel)
    return _TXT[rel]


OPS = {"gt": lambda s, v: s > v, "ge": lambda s, v: s >= v, "lt": lambda s, v: s < v, "le": lambda s, v: s <= v}


def mask(df: pd.DataFrame, where: dict) -> pd.Series:
    m = pd.Series(True, index=df.index)
    for k, v in where.items():
        if k not in df.columns:
            raise KeyError(f"列 {k} 不存在")
        col = df[k]
        if isinstance(v, dict):
            for op, x in v.items():
                if op in OPS:
                    m &= OPS[op](pd.to_numeric(col, errors="coerce"), x).fillna(False)
                elif op == "ne":
                    m &= col.astype(str) != str(x)
                elif op == "notna":
                    m &= col.notna() if x else col.isna()
                elif op == "startswith":
                    m &= col.astype(str).str.startswith(x)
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
            return "、".join(dict.fromkeys(s.astype(str)))
        if agg == "nunique":
            return int(s.nunique())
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


def json_value(file, path):
    o = load_json(file)
    for p in path:
        o = o[p]
    return o


def spec_value(spec):
    k = spec["kind"]
    if k == "csv":
        return csv_value(spec["file"], spec.get("where", {}), spec["col"], spec.get("agg"))
    if k == "json":
        return json_value(spec["file"], spec["path"])
    if k == "calc":
        a, b = spec_value(spec["a"]), spec_value(spec["b"])
        ops = {"div": lambda: a / b, "sub": lambda: a - b, "add": lambda: a + b, "mul": lambda: a * b,
               "ci0": lambda: 1 if a > 0 else (-1 if b < 0 else 0),      # ci0：a、b 为 CI 下界、上界
               "rdiff": lambda: a / b - 1, "maxdev1": lambda: max(1 - a, b - 1),   # maxdev1：a、b 为以 1 为目标的 CI 下界、上界
               "gt": lambda: bool(a > b), "lt": lambda: bool(a < b), "m1": lambda: a - 1}     # m1：a − 1（b 不用）
        return ops[spec["op"]]()
    if k == "derived":
        return DERIVED[spec["fn"]](spec)
    raise ValueError(k)


# ============================================================== 派生量
# 须调用定价引擎（src/cc14/model/core.py）或跨几个文件汇总的数。每个函数先复现上游 CSV 已有的对应值（复现不了即报错），
# 再算派生量；src/cc14/verify_cc14_doc.py 独立实现同名函数。
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common as _cm, core as _core, jumps as _jumps  # noqa: E402

def spec_files(spec):
    k = spec["kind"]
    if k == "calc":
        return spec_files(spec["a"]) | spec_files(spec["b"])
    if k == "derived":
        out = set()
        for key in ("jump_var_ratio", "threshold", "budget_scale"):
            if isinstance(spec.get(key), dict):
                out |= spec_files(spec[key])
        for w in spec.get("weights") or []:
            out |= spec_files(w)
        fn = spec["fn"]
        tick = {TICKF} if spec.get("tick_rule") or spec.get("out") in ("margin_usd", "tick_usd", "cls") else set()
        if fn in ("engine", "engine_names"):
            out |= {INP, DEC, f"{SCR}/candidates_<T>.csv", "src/cc14/model/core.py（定价引擎）", "src/cc14/model/jumps.py（跳空分布）"} | tick
        elif fn in ("rescreen", "rescreen_names", "rescreen_elig"):
            out |= {INP, SENS, f"{SCR}/candidates_<T>.csv", "src/cc14/model/core.py（定价引擎与选约排序）", "src/cc14/model/jumps.py（跳空分布）"} | tick
        elif fn == "pmin":
            out |= {INP, PMIN, f"{SCR}/candidates_<T>.csv", "src/cc14/model/core.py（定价引擎）", "src/cc14/model/jumps.py（跳空分布）", TICKF}
        elif fn == "order_stat":
            out |= {DEC, MPICK, f"{SCR}/candidates_<T>.csv"}
        elif fn == "set_stat":
            out |= {PSTR, DEC, f"{SCR}/candidates_<T>.csv"}
            if spec.get("out") != "mu_star_min":
                out |= {INP, TICKF, "src/cc14/model/core.py（定价引擎）", "src/cc14/model/jumps.py（跳空分布）"}
        elif fn == "hstress":
            out |= {PSTR, INP, f"{SCR}/candidates_<T>.csv", "data/cc14/prices_daily.csv"}
        elif fn == "set_ex":
            out |= {PSTR, f"{SCR}/candidates_<T>.csv"}
        elif fn == "bt_fund":
            out |= {PSTR, BTE, STL}
        elif fn == "margin_names":
            out |= {DEC}
        elif fn in ("cmp_names", "trades_stat"):
            out |= {spec["file"]}
        return out
    return {spec["file"]}


def _cand(tk, contract):
    c = load_csv(f"{SCR}/candidates_{tk}.csv")
    sub = c[c.contract.astype(str) == str(contract)]
    if len(sub) != 1:
        raise KeyError(f"candidates_{tk}.csv 中 {contract} 匹配 {len(sub)} 行")
    return sub.iloc[0]


def _hkey(r):
    return "h21" if float(r.h_xi) <= 30 else "h42"


def _engine_pricer(tk, contract, sigma_var=None, jvr=None):
    """模型 A 单合约定价器：先按决策日输入复现 candidates_<T>.csv 的 A_ex_base，再按 sigma_var（inputs.csv 的
    σ 变体，按该合约所用期限 h21/h42 取列）与 jvr（跳空方差比，跳空尺度 × √jvr）改输入。"""
    r = _cand(tk, contract)
    inp = load_csv(INP).set_index("ticker").loc[tk]
    A = pd.Timestamp(ASOF)
    e = pd.Timestamp(r.expiry)
    jd, js, cross, n_ex = _jumps.jump_dist_for(tk, A, e)
    if bool(cross) != (str(r.cross) == "True") or int(n_ex) != int(r.n_ex):
        raise ValueError(f"{tk} {contract}：跨财报判定与 candidates 不一致")
    dv = _cm.dividends_between(tk, A, A + pd.Timedelta(days=400))
    da, dt = (None, None) if dv.empty else (dv.amount.values.astype(float), ((dv.ex_date - A).dt.days / 365.0).values)
    vf = _core.var_factor(N=int(r.N), n_ex=int(r.n_ex))
    S, rr = float(inp.S), float(inp.r)

    def mk(sig, jm):
        return _core.Pricer(S, np.array([float(r.strike)]), float(r["T"]), rr, sig, vf, cross=np.array([bool(cross)]), jumps=jd,
                            jump_scale=None if jd is None else js * jm, div_amt=da, div_tau=dt)
    p = np.array([float(r.bid)])
    mb = float(r.mu_base)
    got = float(np.ravel(mk(float(r.sigma_used), 1.0).expected_excess(p, mb))[0])
    if not math.isclose(got, float(r.A_ex_base), rel_tol=1e-9, abs_tol=1e-9):
        raise ValueError(f"{tk} {contract}：复现 A_ex_base 失败（{got} 对 {r.A_ex_base}）")
    sig = float(r.sigma_used) if sigma_var is None else float(inp[f"{sigma_var}_{_hkey(r)}"])
    jm = 1.0 if jvr is None else math.sqrt(float(jvr))
    if jm != 1.0 and jd is None:
        jm = 1.0          # 不跨财报：没有跳空可放大
    return mk(sig, jm), p, mb, S


def _tick(tk, price):
    """期权在该价位的最小变动价位（`research/cc14/facts/tick_classes.csv`：低于分界价用 tick_below_3，否则 tick_at_or_above_3）。"""
    r = load_csv(TICKF).set_index("ticker").loc[tk]
    return float(r.tick_below_3) if float(price) < float(r.tick_breakpoint) - 1e-9 else float(r.tick_at_or_above_3)


def _tick_checked(tk, contract):
    """所选卖价（bid）上的最小变动价位；先与 candidates_<T>.csv 的 tick 列核对（复现不了即报错）。"""
    c = _cand(tk, contract)
    t = _tick(tk, float(c.bid))
    if not math.isclose(t, float(c.tick), rel_tol=0, abs_tol=1e-12):
        raise ValueError(f"{tk} {contract}：最小变动价位 {t} 与 candidates 的 tick {c.tick} 不一致")
    return t


def _cls(m, t):
    """余量三分类：余量 m = E[X] − δ·S（美元/股）不小于一个最小变动价位 t 为 1（仍更划算），不大于 −t 为 −1，其余为 0（约为 0）。"""
    return 1 if m >= t else (-1 if m <= -t else 0)


def _engine_value(tk, contract, spec):
    jvr = spec_value(spec["jump_var_ratio"]) if isinstance(spec.get("jump_var_ratio"), dict) else None
    pr, p, mb, S = _engine_pricer(tk, contract, spec.get("sigma_var"), jvr)
    if spec["out"] in ("margin_usd", "tick_usd", "cls"):
        m = float(np.ravel(pr.expected_excess(p, mb))[0]) - float(_cand(tk, contract).delta_wc) * S
        t = _tick_checked(tk, contract)
        return {"margin_usd": m, "tick_usd": t, "cls": _cls(m, t)}[spec["out"]]
    if spec["out"] == "ex_pct":
        return float(np.ravel(pr.expected_excess(p, mb))[0]) / S * 100.0
    if spec["out"] == "ex_frac":
        return float(np.ravel(pr.expected_excess(p, mb))[0]) / S
    if spec["out"] == "mu_star":
        return float(np.ravel(pr.mu_star(p))[0])
    raise ValueError(spec["out"])


def d_engine(spec):
    """engine：ticker 的 contracts（一张或几条腿）在改动后的输入下的 E[X|μ_base]（占 S 的 %，out = ex_pct；占 S 的比例，ex_frac）或 μ*（out = mu_star）；
    out = margin_usd：余量 E[X|μ_base] − δ·S（美元/股，δ 取 candidates 的 delta_wc）；tick_usd：卖价 bid 上的最小变动价位；
    cls：余量三分类（≥ 一个最小变动价位为 1，≤ 负一个为 −1，其余为 0）；
    agg = min 时取各腿最小；agg = wmean 时按 weights（与 contracts 一一对应的取值条件，通常是各腿张数）加权平均。
    给出 sigma_vars（σ 变体列表）时，对每个 σ 变体 × 每条腿各算一次，agg 须为 min，取全部结果的最小值。"""
    if spec.get("sigma_vars"):
        if spec.get("agg") != "min":
            raise ValueError("sigma_vars 须配 agg = min")
        return min(_engine_value(spec["ticker"], c, {**spec, "sigma_var": sv}) for sv in spec["sigma_vars"] for c in spec["contracts"])
    vals = [_engine_value(spec["ticker"], c, spec) for c in spec["contracts"]]
    if spec.get("agg") == "min":
        return min(vals)
    if spec.get("agg") == "wmean":
        w = [float(spec_value(x)) for x in spec["weights"]]
        if len(w) != len(vals) or sum(w) <= 0:
            raise ValueError("weights 与 contracts 不对应")
        return sum(a * b for a, b in zip(vals, w)) / sum(w)
    if len(vals) != 1:
        raise ValueError("多张合约须给 agg")
    return vals[0]


def d_engine_names(spec):
    """engine_names：tickers 各自的所选合约（decisions.csv 的 contract；legs 中给出的名字改用这些下单腿，取各腿最小，即整单口径）
    在改动后的输入下 E[X|μ_base] 为负（sign = neg）或为正（pos）的名字。
    tick_rule = true 时按余量三分类（各腿取最小）：neg 为 −1、zero 为 0（约为 0，不足一个最小变动价位）、pos 为 1。"""
    out = []
    legs = spec.get("legs") or {}
    for tk in spec["tickers"]:
        cts = legs.get(tk) or [csv_value(DEC, {"ticker": tk}, "contract")]
        if spec.get("tick_rule"):
            k = min(_engine_value(tk, ct, {**spec, "out": "cls"}) for ct in cts)
            hit = {"neg": k == -1, "zero": k == 0, "pos": k == 1}[spec["sign"]]
        else:
            v = min(_engine_value(tk, ct, {**spec, "out": "ex_pct"}) for ct in cts)
            hit = (v < 0) if spec["sign"] == "neg" else (v > 0)
        if hit:
            out.append(tk)
    return "、".join(out) if out else "无"


_RESCREEN = {}


def _rescreen_raw(tk, sigma_var, jvr, tick=False, bscale=1.0):
    """按筛选脚本的用户规则与压力步骤（screen.py 的 annotate 排序、select 与降张数口径）在改动后的 σ 与跳空尺度下重新选约。
    只改模型 A 的 E[X|μ_base] 与 P(被行权)（排序的并列键）；过滤、容量、压力损失、预算与 δ 都不随 σ 变，直接取 candidates_<T>.csv。
    每个到期日先按决策日输入复现 A_ex_base（复现不了即报错）。σ 为 NaN（没有该口径）时返回 None。
    tick = True：“更划算”另要求余量 E[X] − δ·S 不小于卖价 bid 上的一个最小变动价位（本文的最小变动价位规则）。
    bscale：名字预算乘这个倍数（预算与 D11 成正比；用于选项 (a) 的 D11）。
    返回 dict：status（no_sell、ok、reduced、below_20pct）、pick（合约或 None）、n（张数）、n_eligible、ex_pct（所选合约，占 S 的 %）。"""
    key = (tk, sigma_var, jvr, bool(tick), float(bscale))
    if key in _RESCREEN:
        return _RESCREEN[key]
    c = load_csv(f"{SCR}/candidates_{tk}.csv").reset_index(drop=True)
    inp = load_csv(INP).set_index("ticker").loc[tk]
    A = pd.Timestamp(str(inp["asof"])[:10])
    S, rr = float(inp["S"]), float(inp["r"])
    dv_ = _cm.dividends_between(tk, A, A + pd.Timedelta(days=400))
    da, dt = (None, None) if dv_.empty else (dv_.amount.values.astype(float), ((dv_.ex_date - A).dt.days / 365.0).values)
    ex, pa = np.full(len(c), np.nan), np.full(len(c), np.nan)
    for e, g in c.groupby("expiry", sort=True):
        ii = g.index.values
        jd, js, cross, n_ex = _jumps.jump_dist_for(tk, A, pd.Timestamp(e))
        if not ((g.cross.astype(str) == str(bool(cross))).all() and (g.n_ex.astype(int) == int(n_ex)).all()):
            raise ValueError(f"{tk} {e}：跨财报判定与 candidates 不一致")
        vf = _core.var_factor(N=int(g.N.iloc[0]), n_ex=int(n_ex))
        K, p = g.strike.values.astype(float), g.p.values.astype(float)
        mb, T = float(g.mu_base.iloc[0]), float(g["T"].iloc[0])

        def mk(sig, jm):
            return _core.Pricer(S, K, T, rr, sig, vf, cross=np.full(len(g), bool(cross)), jumps=jd,
                                jump_scale=None if jd is None else js * jm, div_amt=da, div_tau=dt)
        got = np.ravel(mk(float(g.sigma_used.iloc[0]), 1.0).expected_excess(p, mb)[0])
        if not np.allclose(got, g.A_ex_base.values.astype(float), rtol=1e-9, atol=1e-9):
            raise ValueError(f"{tk} {e}：复现 A_ex_base 失败")
        h = _hkey(g.iloc[0])
        sig = float(inp["iv30_ex"]) if sigma_var == "sigma_IV30ex" else float(inp[f"{sigma_var}_{h}"])
        if not math.isfinite(sig):
            _RESCREEN[key] = None
            return None
        jm = 1.0 if (jvr is None or jd is None) else math.sqrt(float(jvr))
        x, q = mk(sig, jm).expected_excess(p, mb)
        ex[ii], pa[ii] = np.ravel(x), np.ravel(q)
    dl = float(c.delta_wc.iloc[0])
    fav = ex / S > dl
    if tick:
        tk_arr = np.array([_tick(tk, b) for b in c.bid.values.astype(float)])
        if not np.allclose(tk_arr, c.tick.values.astype(float), rtol=0, atol=1e-12):
            raise ValueError(f"{tk}：最小变动价位与 candidates 的 tick 列不一致")
        fav = fav & (ex - dl * S >= tk_arr)
    elig = c.pass_all.astype(str).eq("True").values & fav
    yld, dte, K = c.ann_bid_yield.values.astype(float), c.dte.values.astype(float), c.strike.values.astype(float)
    order = _core.rank_user_rule(elig, yld, pa, dte, K)
    L, budget = c.stress_loss_per_contract.values.astype(float), float(c.budget_usd.iloc[0]) * float(bscale)
    n20 = int(inp["n20"])
    nt = n20 if n20 > 0 else 1
    res = _core.select_with_stress(order, L, budget, nt, nt)
    out = {"status": "no_sell", "pick": None, "n": 0, "n_eligible": int(elig.sum()), "ex_pct": float("nan")}
    if res["status"] == "ok":
        i, n, st = int(res["pick"]), nt, "ok"
    else:
        bso = np.ones(len(c), bool)
        for col in ("pass_bid", "pass_spread", "pass_oi"):
            bso &= c[col].astype(str).eq("True").values
        cap = c["cap"].values.astype(float)
        pool = fav & bso & (cap >= 1)
        o2 = _core.rank_user_rule(pool, yld, pa, dte, K)
        if o2.size == 0:
            _RESCREEN[key] = out
            return out
        with np.errstate(divide="ignore", invalid="ignore"):
            nb = np.where(L > 0, np.floor(budget / L + 1e-9), np.inf)
        ni = np.maximum(np.minimum(np.minimum(nb, cap), nt), 0).astype(np.int64)
        tie = o2[ni[o2] == ni[o2].max()]
        i = int(tie[np.argmin(L[tie])])
        n = int(ni[i])
        st = "reduced" if n >= nt else "below_20pct"
    out.update(status=st, pick=str(c.contract.iloc[i]), n=int(n), ex_pct=float(ex[i] / S * 100.0))
    _RESCREEN[key] = out
    return out


def _rescreen_checked(tk, sigma_var, jvr, tick=False, bscale=1.0):
    """先用同一函数在 σ 变体、不放大跳空、不加最小变动价位规则、预算不变时复现 sensitivity.csv 中该名字该变体的 select_status、
    select_contract、n_eligible，复现不了即报错；再给出叠加跳空方差比、最小变动价位规则与预算倍数后的结果。"""
    row = _sens_row(sigma_var, tk)
    if row is None:
        raise KeyError(f"sensitivity.csv 没有 {sigma_var} × {tk}")
    b = _rescreen_raw(tk, sigma_var, None)
    want = str(row.select_contract) if isinstance(row.select_contract, str) else None
    if b is None or (b["status"], b["pick"], b["n_eligible"]) != (str(row.select_status), want, int(row.n_eligible)):
        raise ValueError(f"{tk} {sigma_var}：复现重新筛选失败（{b} 对 {row.select_status} {want} {row.n_eligible}）")
    return _rescreen_raw(tk, sigma_var, jvr, tick, bscale)


def _rs_args(spec):
    jvr = spec_value(spec["jump_var_ratio"]) if isinstance(spec.get("jump_var_ratio"), dict) else None
    bs = float(spec_value(spec["budget_scale"])) if isinstance(spec.get("budget_scale"), dict) else 1.0
    return jvr, bool(spec.get("tick_rule")), bs


def d_rescreen(spec):
    """rescreen：ticker 在 sigma_var 与 jump_var_ratio 下按用户规则与压力步骤重新选约的 out（status、contract、n、n_eligible、ex_pct）。
    tick_rule = true 加最小变动价位规则；budget_scale（取值条件）把名字预算乘这个倍数。"""
    jvr, tick, bs = _rs_args(spec)
    r = _rescreen_checked(spec["ticker"], spec["sigma_var"], jvr, tick, bs)
    return {"status": r["status"], "contract": r["pick"], "n": r["n"], "n_eligible": r["n_eligible"], "ex_pct": r["ex_pct"]}[spec["out"]]


def d_rescreen_names(spec):
    """rescreen_names：tickers 中重新选约后有合约（status ≠ no_sell，sign = sell）或没有（sign = none）的名字。"""
    jvr, tick, bs = _rs_args(spec)
    out = []
    for tk in spec["tickers"]:
        r = _rescreen_checked(tk, spec["sigma_var"], jvr, tick, bs)
        if (r["status"] != "no_sell") == (spec["sign"] == "sell"):
            out.append(tk)
    return "、".join(out) if out else "无"


def d_rescreen_elig(spec):
    """rescreen_elig：tickers 重新筛选后“更划算且通过全部过滤”的合约数之和。"""
    jvr, tick, bs = _rs_args(spec)
    return int(sum(_rescreen_checked(tk, spec["sigma_var"], jvr, tick, bs)["n_eligible"] for tk in spec["tickers"]))


def d_pmin(spec):
    """pmin：底价表的一格在 σ 换成 sigma_var（按合约所用期限取 h21/h42）后的值。先在决策日 σ（candidates 的 sigma_used）下
    复现 pmin_tables.csv 该格的 p_min 与 p_min_tick_up（复现不了即报错）。
    out = p_min：σ 变体下的 p_min；floor_up：两者（决策日 σ 与 σ 变体）较大者按最小变动价位向上取整。"""
    tk, ct, rule, m = spec["ticker"], spec["contract"], spec["rule"], float(spec["S_mult"])
    row = load_csv(PMIN)
    row = row[(row.ticker == tk) & (row.rule == rule) & (row.contract == ct) & ((row.S_mult - m).abs() < 1e-9)]
    if len(row) != 1:
        raise KeyError(f"pmin_tables.csv：{tk} {ct} {rule} {m} 匹配 {len(row)} 行")
    row = row.iloc[0]
    r = _cand(tk, ct)
    inp = load_csv(INP).set_index("ticker").loc[tk]
    A = pd.Timestamp(ASOF)
    jd, js, cross, n_ex = _jumps.jump_dist_for(tk, A, pd.Timestamp(r.expiry))
    if bool(cross) != (str(r.cross) == "True") or int(n_ex) != int(r.n_ex):
        raise ValueError(f"{tk} {ct}：跨财报判定与 candidates 不一致")
    dv_ = _cm.dividends_between(tk, A, A + pd.Timedelta(days=400))
    da, dt = (None, None) if dv_.empty else (dv_.amount.values.astype(float), ((dv_.ex_date - A).dt.days / 365.0).values)
    vf = _core.var_factor(N=int(r.N), n_ex=int(r.n_ex))
    if not (math.isclose(float(row.S_entry), float(inp.S), rel_tol=1e-12) and math.isclose(float(row.sigma), float(r.sigma_used), rel_tol=1e-12)
            and math.isclose(float(row.mu_base), float(r.mu_base), rel_tol=1e-12)):
        raise ValueError(f"{tk} {ct}：pmin_tables 的 S、σ、μ_base 与 candidates 不一致")

    def pm(sig):
        pr = _core.Pricer(float(row.S_entry) * m, np.array([float(r.strike)]), float(r["T"]), float(inp.r), sig, vf, cross=np.array([bool(cross)]),
                          jumps=jd, jump_scale=None if jd is None else js, div_amt=da, div_tau=dt)
        return float(np.ravel(pr.p_min(float(r.mu_base)))[0])
    p0 = pm(float(r.sigma_used))
    if not math.isclose(p0, float(row.p_min), rel_tol=1e-9, abs_tol=1e-9):
        raise ValueError(f"{tk} {ct} {m}：复现 p_min 失败（{p0} 对 {row.p_min}）")
    if float(np.ravel(_core.round_sell_up(p0, row.tick_class))[0]) != float(row.p_min_tick_up):
        raise ValueError(f"{tk} {ct} {m}：复现 p_min_tick_up 失败")
    p1 = pm(float(inp[f"{spec['sigma_var']}_{_hkey(r)}"]))
    if spec["out"] == "p_min":
        return p1
    if spec["out"] == "floor_up":
        return float(np.ravel(_core.round_sell_up(max(p0, p1), row.tick_class))[0])
    raise ValueError(spec["out"])


def d_order_stat(spec):
    """order_stat：整单各腿（legs：{名字: [合约]}）在 candidates_<T>.csv 上的统计（agg = min 或 max）。
    out = iv_over_sigma：市场 IV ÷ 所用 σ（implied_volatility / sigma_used）；p_assign：模型 A 的 P(被行权)（A_p_assign）。
    决策合约先与上游核对：IV/σ 对 moneyness_picks.csv（用户规则行），P(被行权) 对 decisions.csv 的 p_assign_A。"""
    vals = []
    for tk, cts in spec["legs"].items():
        d0 = str(csv_value(DEC, {"ticker": tk}, "contract"))
        for ct in cts:
            c = _cand(tk, ct)
            if spec["out"] == "iv_over_sigma":
                v = float(c.implied_volatility) / float(c.sigma_used)
                if ct == d0 and not math.isclose(v, float(csv_value(MPICK, {"ticker": tk, "contract": ct, "rules": {"contains": "user"}}, "iv_over_sigma")), rel_tol=1e-9):
                    raise ValueError(f"{tk} {ct}：IV/σ 与 moneyness_picks.csv 不一致")
            elif spec["out"] == "p_assign":
                v = float(c.A_p_assign)
                if ct == d0 and not math.isclose(v, float(csv_value(DEC, {"ticker": tk}, "p_assign_A")), rel_tol=1e-9):
                    raise ValueError(f"{tk} {ct}：P(被行权) 与 decisions.csv 不一致")
            else:
                raise ValueError(spec["out"])
            vals.append(v)
    return {"min": min, "max": max}[spec["agg"]](vals)


def d_set_stat(spec):
    """set_stat：portfolio_stress.csv 中某合约集合（逐名行）的统计。out = mu_star_min：各合约模型 A μ*（candidates 的 A_mu_star）的最小值，
    决策合约先与 decisions.csv 的 mu_star_A 核对；n_fav：按 sigma_var 与 jump_var_ratio 改动输入后，名字的全部合约余量三分类都为 1
    （整单仍更划算，含最小变动价位规则）的名字数；fav_names：这些名字（没有写“无”）。"""
    rows = _pf_rows(spec["set"])
    if spec["out"] == "mu_star_min":
        vals = []
        for _, x in rows.iterrows():
            v = float(_cand(x.ticker, x.contract).A_mu_star)
            if str(x.contract) == str(csv_value(DEC, {"ticker": x.ticker}, "contract")) and not math.isclose(v, float(csv_value(DEC, {"ticker": x.ticker}, "mu_star_A")), rel_tol=1e-9):
                raise ValueError(f"{x.ticker} {x.contract}：μ* 与 decisions.csv 不一致")
            vals.append(v)
        return min(vals)
    names = []
    for tk, g in rows.groupby("ticker", sort=False):
        k = min(_engine_value(tk, str(ct), {**spec, "out": "cls"}) for ct in g.contract)
        if k == 1:
            names.append(tk)
    if spec["out"] == "n_fav":
        return len(names)
    if spec["out"] == "fav_names":
        return "、".join(names) if names else "无"
    raise ValueError(spec["out"])


def _pf_rows(set_):
    ps = load_csv(PSTR)
    return ps[(ps.set == set_) & (ps.scope == "name")]


def _total13f(set_):
    ps = load_csv(PSTR)
    r = ps[(ps.set == set_) & (ps.scope == "portfolio")].iloc[0]
    return float(r.D11_usd) / float(r.D11_bp) * 1e4, r


def d_hstress(spec):
    """hstress：组合压力，期限匹配口径。窗口仍取 portfolio_stress.csv 的篮子最坏窗口；每张合约的涨幅改为该窗口内
    长度等于合约自身交易时段数 N 的子窗口中最大的对数涨幅（N ≥ 窗口长度时即整个窗口）；窗口内没有完整历史、上游已用 R_stress
    的名字照用 R_stress。先用上游所用涨幅复现 loss_usd、用整窗涨幅复现 name_gain_log。
    out：loss_usd、loss_bp、pct_set_d11（占该集合 D11 的 %）。"""
    rows = _pf_rows(spec["set"])
    total, pr = _total13f(spec["set"])
    px = load_csv("data/cc14/prices_daily.csv")
    inp = load_csv(INP).set_index("ticker")
    tot = 0.0
    for _, x in rows.iterrows():
        c = _cand(x.ticker, x.contract)
        S, rr = float(inp.loc[x.ticker, "S"]), float(inp.loc[x.ticker, "r"])

        def loss(g):
            return (max(S * math.exp(g) - float(c.strike), 0.0) - float(c.bid) * math.exp(rr * float(c["T"])) + FEE) * 100.0 * float(x.n_contracts)
        if not math.isclose(loss(float(x.gain_used)), float(x.loss_usd), rel_tol=1e-9, abs_tol=1e-6):
            raise ValueError(f"hstress：{x.ticker} {x.contract} 复现 loss_usd 失败")
        if str(x.gain_source) != "窗口实际涨幅":        # 窗口内没有完整历史：上游已用 R_stress（本身是 N 日口径），照用
            tot += loss(float(x.gain_used))
            continue
        s = px[(px.ticker == x.ticker) & (px.date.astype(str).str[:10] >= str(x.window_start)[:10]) &
               (px.date.astype(str).str[:10] <= str(x.window_end)[:10])].sort_values("date").close.astype(float).values
        if not math.isclose(math.log(s[-1] / s[0]), float(x.name_gain_log), rel_tol=1e-9):
            raise ValueError(f"hstress：{x.ticker} 复现窗口涨幅失败")
        n = min(int(c.N), len(s) - 1)
        g = max(math.log(s[i + n] / s[i]) for i in range(len(s) - n))
        tot += loss(g)
    if spec["out"] == "loss_usd":
        return tot
    if spec["out"] == "loss_bp":
        return tot / total * 1e4
    if spec["out"] == "pct_set_d11":
        return tot / total * 1e4 / float(pr.set_D11_bp) * 100.0
    raise ValueError(spec["out"])


def d_set_ex(spec):
    """set_ex：portfolio_stress.csv 中某合约集合（逐名行的合约 × 张数）的年化 E[X]，占 13F 总市值的 bp：
    Σ 100 × 张数 × A_ex_<mu> × 365/DTE ÷ 13F 总市值 × 10⁴（mu = base 或 mu4）。"""
    total, _ = _total13f(spec["set"])
    tot = 0.0
    for _, x in _pf_rows(spec["set"]).iterrows():
        c = _cand(x.ticker, x.contract)
        tot += 100.0 * float(x.n_contracts) * float(c[f"A_ex_{spec['mu']}"]) * 365.0 / float(c.dte)
    return tot / total * 1e4


def d_bt_fund(spec):
    """bt_fund：合约集合中各名字的 M-μ1[sel] 回测基金层面 bp/年之和（回测参照：M-μ1[sel] 没有压力步骤，成交多在平值附近）。backtest_evidence.csv 的
    bt_all_fund_bp_per_year 按覆盖下限（stress_limits.csv 的 n20 张）计，按该集合各名字的张数 ÷ n20 缩放；没有回测值的名字不计入；
    need_ci = true 时没有 CI（bt_all_fund_bp_lo 为空，样本不足、只列出）的名字也不计入。"""
    be = load_csv(BTE).set_index("ticker")
    st = load_csv(STL).set_index("ticker")
    rows = _pf_rows(spec["set"])
    tot = 0.0
    for tk, g in rows.groupby("ticker"):
        v = be.loc[tk, "bt_all_fund_bp_per_year"]
        if spec.get("need_ci") and not isnum(be.loc[tk, "bt_all_fund_bp_lo"]):
            continue          # need_ci：没有 CI 的名字（样本不足，只列出）不计入
        if isnum(v):
            tot += float(v) * float(g.n_contracts.sum()) / float(st.loc[tk, "n20"])
    return tot


def d_trades_stat(spec):
    """trades_stat：回测逐笔成交（data/cc14/backtest/trades.parquet）按 where 筛选后，列 col 的统计量：
    stat = median、mean、max、count（各相位合计行数），n_offsets（相位数），per_offset（每相位平均笔数 = count ÷ n_offsets），
    n_unique（不同的 (ticker, t, expiry, strike) 笔数），或 share_ge（不小于 x 的比例）。"""
    df = load_parquet(spec["file"])
    sub = df[mask(df, spec.get("where", {}))]
    if len(sub) == 0:
        raise KeyError("trades_stat：0 行")
    col = pd.to_numeric(sub[spec["col"]], errors="coerce")
    st = spec["stat"]
    if st == "count":
        return int(len(sub))
    if st == "n_offsets":
        return int(sub["offset"].nunique())
    if st == "per_offset":
        return float(len(sub)) / float(sub["offset"].nunique())
    if st == "n_unique":
        return int(len(sub.drop_duplicates(["ticker", "t", "expiry", "strike"])))
    if st == "share_ge":
        return float((col >= float(spec["x"])).mean())
    return float(getattr(col, st)())


def d_margin_names(spec):
    """margin_names：tickers 中 σ*/σ_P − 1（decisions.csv）低于 threshold（below = true）或不低于它的名字。"""
    th = float(spec_value(spec["threshold"]))
    out = []
    for tk in spec["tickers"]:
        m = float(csv_value(DEC, {"ticker": tk}, "sigma_star")) / float(csv_value(DEC, {"ticker": tk}, "sigma_P")) - 1
        if (m < th) == bool(spec["below"]):
            out.append(tk)
    return "、".join(out) if out else "无"


def d_cmp_names(spec):
    """cmp_names：tickers 中 file 的列 a 大于（op = gt）或小于（lt）列 b 的名字。"""
    out = []
    for tk in spec["tickers"]:
        a = float(csv_value(spec["file"], {"ticker": tk}, spec["a"]))
        b = float(csv_value(spec["file"], {"ticker": tk}, spec["b"]))
        if (a > b) if spec["op"] == "gt" else (a < b):
            out.append(tk)
    return "、".join(out) if out else "无"


DERIVED = {"cmp_names": d_cmp_names, "engine": d_engine, "engine_names": d_engine_names, "rescreen": d_rescreen, "rescreen_names": d_rescreen_names, "hstress": d_hstress, "set_ex": d_set_ex, "bt_fund": d_bt_fund,
           "margin_names": d_margin_names, "trades_stat": d_trades_stat, "rescreen_elig": d_rescreen_elig, "pmin": d_pmin, "order_stat": d_order_stat, "set_stat": d_set_stat}
FEE = _core.FEE
ENGINE_FILES = ["src/cc14/model/core.py", "src/cc14/model/jumps.py", "src/cc14/model/common.py", "data/cc14/dividends.csv"]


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
        else:
            try:
                self.raw = spec_value(spec)
            except (KeyError, ValueError, IndexError, TypeError) as e:
                raise SystemExit(f"[{spec['kind']}] 取值失败：{spec}：{e}")
            if fmt not in FMTS:
                raise SystemExit(f"未知格式键 {fmt}")
            try:
                self.doc = FMTS[fmt][0](self.raw)
            except (ValueError, TypeError) as e:
                raise SystemExit(f"格式化失败：{spec} {fmt}：{e}")
            self.line = None
        self.loc: list[str] = []      # 章节标题（行内）或表号（表格）
        self.row = self.col = ""
        self.anchors: list[list[str]] = []   # 每次出现的左侧语境：[章节标题, 语境]（行内）或 [表号, 语境]（单元格内）
        self.rights: list[list[str]] = []    # 每次出现的右侧语境，与 anchors 一一对应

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
        if s["kind"] == "derived":
            return f"派生量 {s['fn']}（见机读条件与本文件“派生量”一节）"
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


def C(id_, file, where, col, fmt, agg=None):
    return _reg(id_, Entry({"kind": "csv", "file": file, "where": where, "col": col, "agg": agg}, fmt))


def J(id_, file, path, fmt):
    return _reg(id_, Entry({"kind": "json", "file": file, "path": list(path)}, fmt))


def T(id_, file, src, doc=None, line_has=None):
    return _reg(id_, Entry({"kind": "text", "file": file, "src": src, "line_has": line_has or []}, doc=doc))


def K(id_, op, a, b, fmt):
    return _reg(id_, Entry({"kind": "calc", "op": op, "a": a, "b": b}, fmt))


def D(id_, spec, fmt):
    """已编号的派生量（derived）或嵌套运算（calc）。"""
    return _reg(id_, Entry(spec, fmt))


def ED(spec, fmt):
    """未编号的派生量或嵌套运算（表格单元格或块内使用）。"""
    return Entry(spec, fmt)


def dv(fn, **kw):
    return {"kind": "derived", "fn": fn, **kw}


def ck(op, a, b=None):
    d = {"kind": "calc", "op": op, "a": a}
    d["b"] = b if b is not None else a
    return d


def cs(file, where, col, agg=None):
    return {"kind": "csv", "file": file, "where": where, "col": col, "agg": agg}


def E(file, where, col, fmt, agg=None):
    """未编号的 csv 取值（表格单元格或块内使用，编号由调用方或表格给出）。"""
    return Entry({"kind": "csv", "file": file, "where": where, "col": col, "agg": agg}, fmt)


def EJ(file, path, fmt):
    return Entry({"kind": "json", "file": file, "path": list(path)}, fmt)


def ET(file, src, doc=None, line_has=None):
    return Entry({"kind": "text", "file": file, "src": src, "line_has": line_has or []}, doc=doc)


def val(file, where, col, agg=None):
    """只在生成逻辑中使用的取值（决定写哪句话、排序等），不进入文档。"""
    return csv_value(file, where, col, agg)


class Cat:
    """复合单元格：按模板把几条取值拼成一格；每条单独登记（列名后加 #序号）。"""

    def __init__(self, tmpl, *entries):
        self.tmpl, self.entries = tmpl, entries


class Table:
    def __init__(self, tid, caption, headers):
        self.tid, self.caption, self.headers, self.rows, self.static = tid, caption, headers, [], []

    def add(self, cells):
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
                for lit, fld, _, _ in string.Formatter().parse(c.tmpl):     # 字面段（已还原 {{ }}），按字段切开
                    lit_acc += lit
                    if fld is not None:
                        pieces.append(lit_acc)
                        lit_acc = ""
                pieces.append(lit_acc)
                if len(pieces) != len(c.entries) + 1:
                    raise SystemExit(f"复合单元格模板与取值数不符：{c.tmpl}")
                acc = ""
                full = c.tmpl.format(*[e.doc for e in c.entries])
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
        lines = [f"**{self.tid} {self.caption}**", "", "| " + " | ".join(esc(h) for h in self.headers) + " |", "|" + "---|" * len(self.headers)]
        lines += ["| " + " | ".join(esc(x) for x in r) + " |" for r in self.rows]
        return "\n".join(lines)


ANCHOR_LEN = 24
RIGHT_LEN = 6


def anchor_of(prefix):
    """左侧语境：数字左边紧挨着的最多 ANCHOR_LEN 个字符（行或单元格内，已替换后的文字）；不足时前加换行符，表示从行首或格首起。
    长度取 24，是为了把“年化”“合计”这类在单位与主语之间的限定词也包进来（例如“合计年化期望增益 E[X|μ_base] 为 ”）。
    核对脚本要求“语境 + 写法 + 右侧语境”在登记位置逐字出现：两个数字在同一句里互换标签或次序、删掉限定词，核对即失败。"""
    return prefix[-ANCHOR_LEN:] if len(prefix) >= ANCHOR_LEN else "\n" + prefix


def right_of(suffix):
    """右侧语境：数字右边紧挨着的最多 RIGHT_LEN 个字符（单位与限定：%、bp、美元、美元/股、张、倍、天、个等都落在这里）；
    行尾或格尾在 RIGHT_LEN 之内时截到那里并以换行符结尾，表示到行尾或格尾为止。"""
    cut = suffix.split("\n", 1)[0]
    return cut[:RIGHT_LEN] if len(cut) >= RIGHT_LEN else cut + "\n"


def isnum(x):
    try:
        return x is not None and math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


# ============================================================== 名字与分层（全部从 CSV 读出，不写死）
def dec_rows():
    d = load_csv(DEC)
    return d[d.row_type == "name"].copy()


def names_by_tier(tiers):
    d = dec_rows()
    d = d[d.tier.astype(str).isin(tiers)].sort_values("bp_13f", ascending=False)
    return list(d.ticker)


AB = names_by_tier(["A", "B"])
CN = names_by_tier(["C"])
NONE = names_by_tier(["none"])
ALL14 = list(dec_rows().ticker)
FINAL = {"tier": ["A", "B"], "contract_kind": "终选"}      # A、B 层终选合约（模型结论为“卖”或“限额下达不到覆盖下限”的名字）
SCREEN_MD = "research/cc14/screen/SCREEN.md"
ASOF = str(load_csv(INP)["asof"].iloc[0])
ANY_AB = {"ticker": AB}


def ab_tier_label(t):
    return {"A": "A 层", "B": "B 层", "C": "C 层", "none": "无持仓"}[str(val(DEC, {"ticker": t}, "tier"))]


def split_legs(tk):
    """须拆分的名字（split_plan.csv 中 rule = user 且 split_status = ok_same_n）的下单腿，按腿序；不拆分返回空表。"""
    sp = load_csv(SPL)
    sp = sp[(sp.ticker == tk) & (sp.rule == "user")]
    if len(sp) and str(sp.split_status.iloc[0]) == "ok_same_n":
        return sp.sort_values("leg")
    return sp.iloc[0:0]


def card_no(tk):
    return AB.index(tk) + 2


def leg_rule(tk, contract):
    """底价表、阈值表中某条腿所用的规则：所选合约用 user（或参考规则），其余拆分腿用 user_split。"""
    return _bmax_rule(tk) if contract == str(val(DEC, {"ticker": tk}, "contract")) else "user_split"


# ============================================================== 内容：行内数字（按章节）
def spec_text():
    """规格与用户决定中的常数（text 类：原文所在行必须含写法中的每个数字）。"""
    S = SPEC
    T("sp.total13f", S, "13F 总市值 1,630,355,272 美元", "1,630,355,272")
    T("sp.tierA", S, "A 层（≥ 100 bp）", "100")
    T("sp.tierB", S, "B 层（10–100 bp）", "10")
    T("sp.tierCprem", S, "年化毛权利金（按 bid）< 1 bp", "1", ["C 层"])
    T("sp.fee", S, "期权费用 0.01 美元/股", "0.01")
    T("sp.cr1a", S, "c_R1 = 0.005 + 0.0001·S", "0.005", ["CVaR5"])
    T("sp.cr1b", S, "c_R1 = 0.005 + 0.0001·S", "0.01%", ["CVaR5"])
    T("sp.k8", S, "k = 8", "8", ["s² = (n·s_own² + k·s_pool²)/(n + k)"])
    T("sp.shape12", S, "本股事件 ≥ 12 次", "12")
    T("sp.se60", S, "年化波动 60% 的股票", "60%")
    T("sp.se10", S, "10 年日数据", "10", ["年化波动 60% 的股票"])
    T("sp.se19", S, "标准误约 19 个百分点", "19")
    T("sp.erp", S, "μ1 = r + β·5%", "5%")
    T("sp.betaw", S, "β 用 104 周周收益对 SPY 回归", "104")
    T("sp.betalo", S, "截到 [0.8, 2.0]", "0.8", ["β 用 104 周"])
    T("sp.betahi", S, "截到 [0.8, 2.0]", "2.0", ["β 用 104 周"])
    T("sp.beta52", S, "不足 52 周时用同业中位数", "52")
    T("sp.g15", S, "g = 15%，H = 1 年", "15%")
    T("sp.h1", S, "g = 15%，H = 1 年", "1", ["估值回归"])
    T("sp.h2m", S, "H = 2/12 年", "2 个月", ["μ3(T)"])
    T("sp.mu4d", S, "过去 252 个交易日的年化对数收益", "252")
    T("sp.dtelo", S, "25 ≤ (e − t).days ≤ 70", "25")
    T("sp.dtehi", S, "25 ≤ (e − t).days ≤ 70", "70")
    T("sp.pmin_lo", S, "S × {0.94, 0.96, …, 1.06}", "0.94")
    T("sp.pmin_hi", S, "S × {0.94, 0.96, …, 1.06}", "1.06")
    T("sp.cap_oi", S, "min(20%·OI, 3 × 当日成交量, 5 个交易日分批可完成量)", "20%")
    T("sp.cap_vol", S, "min(20%·OI, 3 × 当日成交量, 5 个交易日分批可完成量)", "3")
    T("sp.cap_days", S, "min(20%·OI, 3 × 当日成交量, 5 个交易日分批可完成量)", "5")
    T("sp.ewma", S, "λ = 0.94", "0.94", ["EWMA"])
    T("sp.f7gain", S, "低 ≥ 5%；DM 单侧 p < 0.05", "5%")
    T("sp.f7p", S, "低 ≥ 5%；DM 单侧 p < 0.05", "0.05")
    T("sp.h21", S, "h ∈ {21, 42} 个交易日的已实现方差", "21")
    T("sp.h42", S, "h ∈ {21, 42} 个交易日的已实现方差", "42")
    T("sp.boot", S, "季度块自助 2000 次", "2,000", ["Diebold–Mariano"])
    T("sp.minbid", S, "bid ≥ 0.05；价差 ≤ 15%；OI > 0", "0.05", ["过滤"])
    T("sp.spread", S, "bid ≥ 0.05；价差 ≤ 15%；OI > 0", "15%", ["过滤"])
    T("sp.cov30", S, "默认 20%。同时满足以下四条时可到 30%", "30%")
    T("sp.cov20", S, "默认 20%。同时满足以下四条时可到 30%", "20%")
    T("sp.bmaxlo", S, "S/S_entry ∈ {0.80, 0.85, …, 1.40}", "0.80")
    T("sp.bmaxhi", S, "S/S_entry ∈ {0.80, 0.85, …, 1.40}", "1.40")
    T("sp.hyst2", S, "h = max(2 个最小变动价位, 0.25 × 入场价差)", "2")
    T("sp.hyst25", S, "h = max(2 个最小变动价位, 0.25 × 入场价差)", "0.25")
    T("sp.gap1", S, "买回后同一名字至少隔 1 个交易日", "1")
    T("sp.exp97", S, "若 S ≥ 0.97K", "0.97")
    T("sp.exphalf", S, "限价 = max(0, S − K) + 0.5 × 价差 + 1 个最小变动价位", "0.5")
    T("sp.exptick", S, "限价 = max(0, S − K) + 0.5 × 价差 + 1 个最小变动价位", "1", ["到期前一交易日收盘后"])
    T("sp.r1open", S, "限价 = 前一日收盘 × 1.05", "1.05")
    T("sp.t1000", S, "美东 10:00–15:45 有效", "10:00")
    T("sp.t1545", S, "美东 10:00–15:45 有效", "15:45")
    T("sp.step30", S, "之后每 30 分钟降一档", "30")
    T("sp.step4", S, "(mid − p_floor)/4", "4")
    T("sp.tick3", S, "penny 类低于 3 美元为 0.01，高于为 0.05；非 penny 类分别为 0.05 和 0.10", "3")
    T("sp.tickp1", S, "penny 类低于 3 美元为 0.01，高于为 0.05；非 penny 类分别为 0.05 和 0.10", "0.01")
    T("sp.tickp2", S, "penny 类低于 3 美元为 0.01，高于为 0.05；非 penny 类分别为 0.05 和 0.10", "0.05")
    T("sp.tickn2", S, "penny 类低于 3 美元为 0.01，高于为 0.05；非 penny 类分别为 0.05 和 0.10", "0.10")
    T("sp.band6", S, "实时 S 超出底价表 ±6% 时，当天不下单", "6%")
    T("sp.batch10", S, "每日张数 ≤ max(10, 前一日成交量 × 50%)", "10")
    T("sp.batch50", S, "每日张数 ≤ max(10, 前一日成交量 × 50%)", "50%")
    T("sp.split3", S, "同一名字最多 3 个行权价", "3")
    T("sp.split60", S, "单一行权价不超过总张数的 60%", "60%")
    T("sp.cov30max", S, "单名覆盖 ≤ 30%", "30%")
    T("sp.rown2018", S, "R_own = 本股 2018 年起最大 N 日对数涨幅", "2018")
    T("sp.q995", S, "ln(S_T/S) 的 99.5% 分位", "99.5%")
    T("sp.hist756", S, "本股历史不足 756 个交易日", "756")
    T("sp.win42", S, "取 2018 年起篮子涨幅最大的 42 个交易日窗口", "42")
    T("sp.d11", S, "默认建议 25 bp 的 13F 总市值（4,075,888 美元）", "25")
    T("sp.d11usd", S, "默认建议 25 bp 的 13F 总市值（4,075,888 美元）", "4,075,888")
    T("sp.z196", S, "|z| > 1.96 且笔数 ≥ 20", "1.96")
    T("sp.z20", S, "|z| > 1.96 且笔数 ≥ 20", "20")
    T("sp.sim1", S, "输出 1 年、3 年的 P(ΣX > 0)", "1")
    T("sp.sim3", S, "输出 1 年、3 年的 P(ΣX > 0)", "3")
    T("sp.btdte_lo", S, "DTE 窗口：25–52 天", "25")
    T("sp.btdte_hi", S, "DTE 窗口：25–52 天", "52")
    T("sp.cvar5", S, "CVaR5 = 最差 5% 情形的平均 X", "5%")
    T("sp.q95", S, "以 q95 表示 S_T 的 95% 分位", "95%")
    T("sp.cov60", S, "覆盖率 < 60% 或交易 < 30 笔标", "60%")
    T("sp.tr30", S, "覆盖率 < 60% 或交易 < 30 笔标", "30")
    T("sp.hgrid_lo", S, "h ∈ {10,15,20,25,30,35,40,45,50}", "10")
    T("sp.hgrid_hi", S, "h ∈ {10,15,20,25,30,35,40,45,50}", "50")
    T("sp.hsplit30", S, "h ≤ 30 时用 21 日预测，h > 30 时用 42 日预测", "30")
    T("sp.xi63", S, "上市或复牌满 63 个交易日后才进入", "63")
    T("sp.sigE15", S, "σ_E > 1.5·s 时标记", "1.5")
    T("sp.f7pct_lo", S, "只应用于当前 ln IV30² 落在拟合样本第 1–99 百分位内的名字", "1")
    T("sp.f7pct_hi", S, "只应用于当前 ln IV30² 落在拟合样本第 1–99 百分位内的名字", "99")
    T("sp.tie", S, "按 0.01 个百分点判并列", "0.01")
    T("sp.step1", S, "每档 = max(1 个最小变动价位", "1")
    T("vs.thr110", "research/cc14/vol/VOL_STUDY.md", "修订后 2025–26 段偏差比仍 > 1.10", "1.10")
    T("cl.max30", CLAUDE, "最大 30%", "30%", ["仓位与市值正相关"])
    T("sp.roll12", S, "该名字滚动 12 个月 Σ已实现 < −其预算", "12")
    T("sp.roll12pf", S, "滚动 12 个月 Σ已实现 < −D11 × 13F 总市值", "12")
    T("sp.bt5370a", S, "实盘可选 53–70 天的合约", "53")
    T("sp.bt5370b", S, "实盘可选 53–70 天的合约", "70")
    T("sp.bt56", S, "当前只有 56 天", "56", ["实盘可选 53–70 天的合约"])
    # 用户决定（CLAUDE.md 决定登记表）
    T("cl.cov20", CLAUDE, "每只覆盖 20–30%；期限 1–2 个月", "20%")
    T("cl.cov30", CLAUDE, "每只覆盖 20–30%；期限 1–2 个月", "30%")
    T("cl.tenor", CLAUDE, "每只覆盖 20–30%；期限 1–2 个月", "1–2 个月")
    T("scr.t56", SCREEN_MD, "表中为 T = 56 天的值", "56")


def sec0():
    C("asof", INP, {"ticker": ALL14[0]}, "asof", "date")
    C("names14", DEC, {"row_type": "name"}, "ticker", "raw", "list")
    C("n14", DEC, {"row_type": "name"}, "ticker", "i", "count")
    C("g.block", GATES, {"blocks_execution": True}, "ticker", "i", "count")
    C("g.g5p", GATES, {"G5": "pending"}, "ticker", "i", "count")
    C("g.g1p", GATES, {"G1": "pending"}, "ticker", "i", "count")
    C("g.g1f", GATES, {"G1": "fail"}, "ticker", "i", "count")
    C("g.g1f.list", GATES, {"G1": "fail"}, "ticker", "raw", "list")
    C("n.ab", DEC, {"tier": ["A", "B"]}, "ticker", "i", "count")
    C("n.sell", DEC, {"tier": ["A", "B"], "model_conclusion": "卖"}, "ticker", "i", "count")
    C("n.lim", DEC, {"tier": ["A", "B"], "model_conclusion": {"startswith": "限额下达不到"}}, "ticker", "i", "count")
    C("n.lim.list", DEC, {"tier": ["A", "B"], "model_conclusion": {"startswith": "限额下达不到"}}, "ticker", "raw", "list")
    C("n.nos", DEC, {"tier": ["A", "B"], "model_conclusion": {"startswith": "不卖"}}, "ticker", "i", "count")
    C("n.nos.list", DEC, {"tier": ["A", "B"], "model_conclusion": {"startswith": "不卖"}}, "ticker", "raw", "list")
    C("n.c", DEC, {"tier": "C"}, "ticker", "i", "count")
    C("n.c.list", DEC, {"tier": "C"}, "ticker", "raw", "list")
    C("n.none.list", DEC, {"tier": "none"}, "ticker", "raw", "list")
    lim = {"tier": ["A", "B"], "model_conclusion": {"startswith": "限额下达不到"}}
    C("lim.cov.min", DEC, lim, "coverage_pct", "q1", "min")
    C("lim.cov.max", DEC, lim, "coverage_pct", "q1", "max")
    C("d11.need.max", DEC, {"tier": ["A", "B"]}, "d11_min_20_bp", "f1", "max")
    C("d11.need.name", DEC, {"tier": ["A", "B"]}, "ticker", "raw", "argmax:d11_min_20_bp")
    # 合计按实际下单口径：须拆分的名字（总张数超过所选行权价一日上限）按拆分后的下单腿计（decisions.csv 的 split_* 列；
    # 不拆分的名字 split_* 与单一行权价相同）。单一行权价口径（拆分前）只在表 7.2 与决策卡中作对照。
    C("tot.base", DEC, FINAL, "split_ex_A_base_bp_ann", "f2", "sum")
    C("tot.mu4", DEC, FINAL, "split_ex_A_mu4_bp_ann", "f2", "sum")
    fs = {"set": "final_split", "scope": "portfolio"}
    C("tot.stress.bp", PSTR, fs, "standalone_stress_bp", "f2")
    C("tot.stress.usd", PSTR, fs, "standalone_stress_usd", "f0")
    C("tot.nnames", PSTR, fs, "n_names", "i")
    C("tot.split.names", SPL, {"rule": "user", "split_status": "ok_same_n"}, "ticker", "raw", "list")
    pf = {"set": "final_split", "scope": "portfolio"}
    C("pf.loss.bp", PSTR, pf, "loss_bp", "f2")
    C("pf.lim.bp", PSTR, {"set": "final_limited", "scope": "portfolio"}, "loss_bp", "f2")
    C("pf.loss.usd", PSTR, pf, "loss_usd", "f0")
    C("pf.pct", PSTR, pf, "loss_pct_D11", "q0")
    C("pf.win.start", PSTR, pf, "window_start", "date")
    C("pf.win.end", PSTR, pf, "window_end", "date")
    C("pf.basket", PSTR, pf, "basket_gain_log", "f3")
    C("pf.standalone.usd", PSTR, pf, "standalone_stress_usd", "f0")
    # 0.2 已有结论（prior_evidence 原文）
    pe = lambda loc, t="INTC": {"ticker": t, "locator": loc}
    C("pe.default", PRIOR, pe("research/STRATEGY_OPTION_SELLING.md:26"), "conclusion", "cn")
    C("pe.b2", PRIOR, pe("research/BRIEFING.md:52"), "conclusion", "cn")
    C("pe.b2full", PRIOR, pe("research/STRATEGY_OPTION_SELLING.md:67"), "conclusion", "cn")
    C("pe.intcstock", PRIOR, pe("research/STRATEGY_OPTION_SELLING.md:480"), "conclusion", "cn")
    C("pe.cross", PRIOR, pe("research/STRATEGY_OPTION_SELLING.md:488"), "conclusion", "cn")
    C("pe.ccov", PRIOR, pe("research/cc_overvalued/options/SCREEN.md:9"), "conclusion", "cn")
    C("pe.gate", PRIOR, pe("research/cc_overvalued/gate/GATE_TEST.md:14"), "conclusion", "cn")
    # 回测：A、B 层逐名证据
    C("bt.pos.n", BTE, {"tier": ["A", "B"], "bt_level": "有且 CI 不含 0", "bt_all_ann_excess": {"gt": 0}}, "ticker", "i", "count")
    C("bt.neg.list", BTE, {"tier": ["A", "B"], "bt_grade": "有且 CI 不含 0（为负）"}, "ticker", "raw", "list")
    for t in ["INTC", "MU", "LITE"]:
        w = {"ticker": t}
        C(f"bt.{t}.all", BTE, w, "bt_all_ann_excess", "sp1")
        C(f"bt.{t}.lo", BTE, w, "bt_all_ann_excess_lo", "sp1")
        C(f"bt.{t}.hi", BTE, w, "bt_all_ann_excess_hi", "sp1")
        C(f"bt.{t}.ex", BTE, w, "bt_ex2526_ann_excess", "sp1")
        C(f"bt.{t}.exlo", BTE, w, "bt_ex2526_ann_excess_lo", "sp1")
        C(f"bt.{t}.exhi", BTE, w, "bt_ex2526_ann_excess_hi", "sp1")
    for t in ["INTC"]:
        w = {"ticker": t}
        C(f"bt.{t}.mu2", BTE, w, "bt_mu2_all_ann_excess", "sp1")
        C(f"bt.{t}.mu2lo", BTE, w, "bt_mu2_all_ann_excess_lo", "sp1")
        C(f"bt.{t}.mu2hi", BTE, w, "bt_mu2_all_ann_excess_hi", "sp1")
        C(f"bt.{t}.mu2grade", BTE, w, "bt_mu2_grade", "grade")
    # 跨财报：跨式直接检验（合并、全期）
    js = {"level": "组", "group": "合并", "period": "all", "method": "straddle"}
    C("js.n", JHIST, js, "n_events_with_implied", "i")
    C("js.ratio", JHIST, js, "payoff_to_mid", "f2")
    C("js.ratio.lo", JHIST, js, "payoff_to_mid_ci_lo", "f2")
    C("js.ratio.hi", JHIST, js, "payoff_to_mid_ci_hi", "f2")
    C("js.bid", JHIST, js, "seller_bid_mean_pct", "sp2")
    C("js.bid.lo", JHIST, js, "seller_bid_ci_lo", "sp2")
    C("js.bid.hi", JHIST, js, "seller_bid_ci_hi", "sp2")
    jp = {"period": "P23", "subset": "全部"}
    C("jp.p23", JPIT, jp, "var_ratio_k8", "f2")
    C("jp.p23.lo", JPIT, jp, "var_ratio_k8_ci_lo", "f2")
    C("jp.p23.hi", JPIT, jp, "var_ratio_k8_ci_hi", "f2")
    # cc_overvalued 四只：本期更划算且 bid/价差/OI 通过、容量 ≥ 1（F5 与 F1）
    for t in ["INTC", "NBIS", "LITE", "CBRS"]:
        C(f"ccov.{t}.f5", SENS, {"ticker": t, "variant": "base"}, "n_limited_pool", "i")
        C(f"ccov.{t}.f1", SENS, {"ticker": t, "variant": "sigma_F1"}, "n_limited_pool", "i")
    # 0.3 发现一
    cal = {"sigma": "sel", "level": "group", "period": "all", "subset": "all"}
    for who in ["pooled", "holding"]:
        for mu in ["mu1", "ghat"]:
            w = {**cal, "who": who, "mu": mu}
            for col, f in [("bias", "sp2"), ("bias_lo", "sp2"), ("bias_hi", "sp2"), ("within_slope", "f2"), ("within_slope_lo", "f2"),
                           ("within_slope_hi", "f2"), ("top_minus_mean", "sp2"), ("top_minus_mean_lo", "sp2"), ("top_minus_mean_hi", "sp2"),
                           ("between_slope", "f2"), ("between_slope_lo", "f2"), ("between_slope_hi", "f2"), ("n_cand", "i"), ("n_eff", "i"),
                           ("n_quarters", "i"), ("n_names", "i")]:
                C(f"cal.{who}.{mu}.{col}", CSUM, w, col, f)
    for sub in ["nocross", "cross"]:
        w = {"sigma": "sel", "sequence": "offset0", "level": "group", "who": "holding", "subset": sub}
        for col, f in [("p_tail2", "p1"), ("p_tail2_lo", "p1"), ("p_tail2_hi", "p1"), ("sd_z", "f3"), ("sd_z_lo", "f3"), ("sd_z_hi", "f3"),
                       ("mean_z", "sf3"), ("mean_z_lo", "sf3"), ("mean_z_hi", "sf3"), ("n_trades", "i")]:
            C(f"pit.{sub}.{col}", CPIT, w, col, f)
    C("delta", CALU, {"item": "delta", "chosen": True}, "value", "p2")
    C("delta.raw", CALU, {"item": "delta", "chosen": True}, "raw", "sp2")
    C("delta.lo", CALU, {"item": "delta", "chosen": True}, "lo", "sp2")
    C("delta.hi", CALU, {"item": "delta", "chosen": True}, "hi", "sp2")
    C("delta.hold", CALU, {"item": "delta_group", "group": "holding"}, "value", "p2")
    C("delta.hold.lo", CALU, {"item": "delta_group", "group": "holding"}, "lo", "sp2")
    C("delta.hold.hi", CALU, {"item": "delta_group", "group": "holding"}, "hi", "sp2")
    C("delta.F1", CALU, {"item": "delta", "sigma": "F1"}, "value", "p2")
    # 发现二
    for grp in ["holding", "pooled"]:
        for per in ["all", "ex2526"]:
            w = {"item": "signal_mu1_pos", "sigma": "F5", "group": grp, "period": per}
            for col, f in [("value", "sp2"), ("raw", "sp2"), ("lo", "sp2"), ("hi", "sp2"), ("n_cand", "i"), ("gap", "sp2"), ("gap_lo", "sp2"),
                           ("gap_hi", "sp2"), ("drift_part", "sp2"), ("drift_part_lo", "sp2"), ("drift_part_hi", "sp2")]:
                C(f"sig.{grp}.{per}.{col}", CALU, w, col, f)
    for per in ["all", "P3", "ex2526"]:
        w = {"strategy": "M-μ1[sel]", "group": "持仓组", "period": per}
        C(f"bth.{per}.ann", BTP, w, "ann_excess", "sp2")
        C(f"bth.{per}.x", BTP, w, "mean_x_pct", "sp2")
        C(f"bth.{per}.xdn", BTP, w, "mean_x_dn_pct", "sp2")
        C(f"bth.{per}.drift", BTP, w, "drift_part", "sp2")
    C("bth.all.lo", BTP, {"strategy": "M-μ1[sel]", "group": "持仓组", "period": "all"}, "ann_excess_lo", "sp2")
    C("bth.all.hi", BTP, {"strategy": "M-μ1[sel]", "group": "持仓组", "period": "all"}, "ann_excess_hi", "sp2")
    C("bth.names", BTP, {"strategy": "M-μ1[sel]", "group": "持仓组", "period": "all"}, "names", "raw")
    ww = {"strategy": "M-μ1[sel]", "period": "all"}
    C("wd.drift.all", BTW, ww, "may_write_drift_sentence_label", "raw")
    C("wd.comp.all", BTW, ww, "may_write_insufficient_compensation_label", "raw")
    C("wd.drift.ex", BTW, {"strategy": "M-μ1[sel]", "period": "ex2526"}, "may_write_drift_sentence_label", "raw")
    # 0.4 利害
    C("intc.bp", INP, {"ticker": "INTC"}, "bp_13f", "f1")
    C("sum.bp", INP, {}, "bp_13f", "f1", "sum")
    K("intc.share", "div", cs(INP, {"ticker": "INTC"}, "bp_13f"), cs(INP, {}, "bp_13f", "sum"), "p0")
    K("a.share", "div", cs(INP, {"tier": "A"}, "bp_13f", "sum"), cs(INP, {}, "bp_13f", "sum"), "p0")
    C("a.list", INP, {"tier": "A"}, "ticker", "raw", "list")
    C("intc.base", DEC, {"ticker": "INTC"}, "split_ex_A_base_bp_ann", "f2")
    K("intc.base.share", "div", cs(DEC, {"ticker": "INTC"}, "split_ex_A_base_bp_ann"), cs(DEC, FINAL, "split_ex_A_base_bp_ann", "sum"), "p0")
    C("c.bp.min", INP, {"tier": "C"}, "bp_13f", "f1", "min")
    C("c.bp.max", INP, {"tier": "C"}, "bp_13f", "f1", "max")
    C("c.prem.max", INP, {"tier": "C"}, "prem20_ann_bp", "f2", "max")
    C("c.prem.name", INP, {"tier": "C"}, "ticker", "raw", "argmax:prem20_ann_bp")
    C("c.best.bp", DEC, {"tier": "C"}, "ex_A_base_bp_ann", "f3", "max")
    C("c.best.name", DEC, {"tier": "C"}, "ticker", "raw", "argmax:ex_A_base_bp_ann")
    # 0.5 待决
    C("sens.hold.mrvl", SENS, {"ticker": "MRVL", "variant": "delta_holding"}, "max_ex_pct_base_bso", "q2")
    C("sens.hold.changed", SENS, {"variant": "delta_holding", "ticker": AB, "status_changed_vs_base": True}, "ticker", "raw", "list")
    C("sens.f5.pool", SENS, {"variant": "base", "ticker": AB}, "n_limited_pool", "i", "sum")
    C("sens.f1.pool", SENS, {"variant": "sigma_F1", "ticker": AB}, "n_limited_pool", "i", "sum")
    C("sens.f1.nosell", SENS, {"variant": "sigma_F1", "ticker": AB, "status_changed_vs_base": True}, "ticker", "raw", "list")
    for s in ["sel", "F1"]:
        C(f"bth.{s}.all", BTP, {"strategy": f"M-μ1[{s}]", "group": "持仓组", "period": "all"}, "ann_excess", "sp2")
    C("val.over", INP, {"user_valuation": "高估"}, "ticker", "raw", "list")
    C("val.fair", INP, {"user_valuation": "合理"}, "ticker", "raw", "list")
    C("val.n", INP, {"user_valuation": ["高估", "合理"]}, "ticker", "i", "count")
    C("val.none.n", INP, {"user_valuation": "无"}, "ticker", "i", "count")
    C("val.over.nos", DEC, {"user_valuation": "高估", "model_conclusion": {"startswith": "不卖"}}, "ticker", "raw", "list")
    C("val.over.lim", DEC, {"user_valuation": "高估", "model_conclusion": {"startswith": "限额下达不到"}}, "ticker", "raw", "list")
    C("pf.a.d11", PSTR, {"set": "option_a_all20", "scope": "portfolio"}, "set_D11_bp", "f1")
    C("pf.a.loss.bp", PSTR, {"set": "option_a_all20", "scope": "portfolio"}, "loss_bp", "f2")
    C("pf.a.pct", PSTR, {"set": "option_a_all20", "scope": "portfolio"}, "loss_pct_set_D11", "q0")
    sim = lambda s, h, d: {"set": s, "horizon": h, "drift": d, "scope": "portfolio"}
    C("sim.a.1y.mu4.p", PSIM, sim("option_a_all20", "1y", "mu4"), "p_gt0", "p1")
    C("sim.a.1y.base.p", PSIM, sim("option_a_all20", "1y", "mu_base"), "p_gt0", "p1")
    C("sim.f.1y.base.p", PSIM, sim("final_limited", "1y", "mu_base"), "p_gt0", "p1")
    C("sim.f.1y.mu4.p", PSIM, sim("final_limited", "1y", "mu4"), "p_gt0", "p1")


# ============================================================== §0 新增（σ 与跳空敏感性、门槛开关、有效期、选项表、术语）
SIGADJ = "sigma_P_adjP3up"     # "σ 低估"敏感性主口径（筛选脚本的单侧口径）：σ_P × √max(1, 2025–26 偏差比)
SIGADJ2 = "sigma_P_adjP3"      # 双侧对照：σ_P × √2025–26 偏差比（偏差比 < 1 时调低 σ）
SIG_CANDS = ["sigma_F1", "sigma_F2", "sigma_F3", "sigma_F4", "sigma_F6", "sigma_F7", "sigma_P_lognorm", "sigma_P_adjP3up", "sigma_P_adjP3", "sigma_sens_hi"]
VFE = "research/cc14/vol/forecast_eval_by_name.csv"
JVR = {"kind": "csv", "file": "research/cc14/jumps/scale_pit_eval.csv", "where": {"period": "P23", "subset": "全部"}, "col": "var_ratio_k8", "agg": None}
CALMD = "research/cc14/backtest/calibration/CALIBRATION.md"
BTMD = "research/cc14/backtest/BACKTEST.md"
# 已有研究：表 0.1 每只取一条最能代表本名状态的原文（prior_evidence.csv 的 locator）；没有本名结论的取组合层第一条
PRIOR_PICK = {"INTC": "research/STRATEGY_OPTION_SELLING.md:344", "MU": "research/STRATEGY_OPTION_SELLING.md:482",
              "LITE": "research/STRATEGY_OPTION_SELLING.md:671", "NBIS": "research/STRATEGY_OPTION_SELLING.md:347",
              "CBRS": "research/STRATEGY_OPTION_SELLING.md:351", "HBM": "research/STRATEGY_OPTION_SELLING.md:352"}
PRIOR_GROUP = "research/STRATEGY_OPTION_SELLING.md:26"


def fin_names():
    """A、B 层终选合约的名字（按持仓 bp 降序）。"""
    d = dec_rows().set_index("ticker")
    return [t for t in AB if str(d.loc[t, "contract_kind"]).startswith("终选")]


def fin_contracts(tk):
    legs = split_legs(tk)
    return list(legs.contract.astype(str)) if len(legs) else [str(val(DEC, {"ticker": tk}, "contract"))]


def eng(tk, contracts, out, sigma_var=None, jump=False, agg=None):
    return dv("engine", ticker=tk, contracts=list(contracts), sigma_var=sigma_var, jump_var_ratio=JVR if jump else None, out=out, agg=agg)


def sec0b():
    FIN = fin_names()
    over = list(load_csv(INP)[load_csv(INP).user_valuation == "高估"].ticker)
    # 门槛开或关
    C("val.out.n", INP, {"user_valuation": {"ne": "高估"}}, "ticker", "i", "count")
    C("val.over.n", INP, {"user_valuation": "高估"}, "ticker", "i", "count")
    C("val.fair.n", INP, {"user_valuation": "合理"}, "ticker", "i", "count")
    gon = {**FINAL, "user_valuation": "高估"}
    C("gon.base", DEC, gon, "split_ex_A_base_bp_ann", "sf2", "sum")
    C("gon.mu4", DEC, gon, "split_ex_A_mu4_bp_ann", "sf2", "sum")
    C("gon.stress", PSTR, {"set": "final_split", "scope": "name", "ticker": over}, "standalone_stress_bp", "f2", "sum")
    T("cl.pm15", CLAUDE, "现价相对基准合理价 ±15%", "现价相对基准合理价 ±15%")
    # 模拟
    w = {"set": "final_limited", "horizon": "1y", "drift": "mu_base", "scope": "portfolio"}
    C("sim.f.1y.base.mean", PSIM, w, "mean_bp", "sf2")
    C("sim.f.1y.base.median", PSIM, w, "median_bp", "sf2")
    C("sim.f.1y.base.q05", PSIM, w, "q05_bp", "sf2")
    # 期限匹配的组合压力
    D("hs.loss.bp", dv("hstress", set="final_split", out="loss_bp"), "f2")
    D("hs.loss.usd", dv("hstress", set="final_split", out="loss_usd"), "f0")
    D("hs.pct", dv("hstress", set="final_split", out="pct_set_d11"), "q0")
    win = int(REG["sp.win42"].doc)
    short = {**FINAL, "N": {"lt": win}}
    C("pf.short.list", DEC, short, "ticker", "raw", "list")
    C("pf.short.nmin", DEC, short, "N", "i", "min")
    C("pf.short.nmax", DEC, short, "N", "i", "max")
    nmin = csv_value(DEC, short, "N", "min")
    C("pf.min.list", DEC, {**short, "N": float(nmin)}, "ticker", "raw", "list")
    global PF_SHORT_TXT
    PF_SHORT_TXT = ("{{pf.short.list}} 所选合约的期限是 {{pf.short.nmin}} 到 {{pf.short.nmax}} 个交易日，都短于窗口，其中 {{pf.min.list}} 只有 {{pf.short.nmin}} 个"
                    if csv_value(DEC, short, "N", "max") != nmin else "{{pf.short.list}} 所选合约的期限都只有 {{pf.short.nmin}} 个交易日，短于窗口")
    # 已有研究（新增行）
    pe = lambda loc, t: {"ticker": t, "locator": loc}
    C("pe.intc.restart", PRIOR, pe("research/RESEARCH_FINDINGS.md:554", "INTC"), "conclusion", "cn")
    C("pe.lite.ban", PRIOR, pe("research/STRATEGY_OPTION_SELLING.md:671", "LITE"), "conclusion", "cn")
    C("pe.mu.2526", PRIOR, pe("research/STRATEGY_OPTION_SELLING.md:482", "MU"), "conclusion", "cn")
    C("pe.mu.loc", PRIOR, pe("research/STRATEGY_OPTION_SELLING.md:443", "MU"), "conclusion", "cn")
    C("pe.gate.detail", PRIOR, pe("research/cc_overvalued/gate/GATE_TEST.md:11", "INTC"), "conclusion", "cn")
    C("pe.mu.be", PRIOR, pe("research/RESEARCH_FINDINGS.md:164", "MU"), "conclusion", "cn")
    C("pe.lite.be", PRIOR, pe("research/RESEARCH_FINDINGS.md:168", "LITE"), "conclusion", "cn")
    for t in ["LITE", "MU"]:
        C(f"bt.{t}.grade", BTE, {"ticker": t}, "bt_grade", "grade")
    # 发现一：PIT 精度与不利结果
    pw = {"sigma": "sel", "sequence": "offset0", "level": "group", "who": "holding", "subset": "nocross"}
    K("pit.lo.m1", "m1", cs(CPIT, pw, "sd_z_lo"), cs(CPIT, pw, "sd_z_lo"), "sp1")
    K("pit.hi.m1", "m1", cs(CPIT, pw, "sd_z_hi"), cs(CPIT, pw, "sd_z_hi"), "sp1")
    K("pit.prec", "maxdev1", cs(CPIT, pw, "sd_z_lo"), cs(CPIT, pw, "sd_z_hi"), "p1")
    K("pit.up", "m1", cs(CPIT, pw, "sd_z_hi"), cs(CPIT, pw, "sd_z_hi"), "p1")       # σ 偏低一侧的精度：sd Φ⁻¹(u) 的 CI 上端 − 1
    if not csv_value(CPIT, pw, "sd_z_hi") > 1:
        raise SystemExit("发现一：sd Φ⁻¹(u) 的 CI 上端已不大于 1，须改写 σ 偏低一侧的精度")
    pa = {"sigma": "sel", "sequence": "offset0", "level": "group", "who": "pooled", "subset": "all"}
    for col, f in [("p_tail2", "p1"), ("p_tail2_lo", "p1"), ("p_tail2_hi", "p1"), ("sd_z", "f3")]:
        C(f"pit.pooled.{col}", CPIT, pa, col, f)
    if not (csv_value(CPIT, pa, "p_tail2_lo") > 0.20 or csv_value(CPIT, pa, "p_tail2_hi") < 0.20):
        raise SystemExit("发现一：合并组全部窗口两尾之和的 CI 已含 20%，须改写“落在 CI 之外”")
    src = "两尾之和差 -2.7%（CI [-4.3%, -1.2%]）→ F5 更宽"
    T("cal.f5w.d", CALMD, src, "−2.7%")
    T("cal.f5w.lo", CALMD, src, "−4.3%")
    T("cal.f5w.hi", CALMD, src, "−1.2%")
    nc = {"sigma": "sel", "mu": "ghat", "level": "group", "who": "pooled", "period": "all", "subset": "nocross"}
    for col in ["bias", "bias_lo", "bias_hi"]:
        C(f"cal.pooled.nocross.{col}", CSUM, nc, col, "sp2")
    if not (csv_value(CSUM, nc, "bias_hi") < 0 or csv_value(CSUM, nc, "bias_lo") > 0):
        raise SystemExit("发现一：合并组不跨财报的 E[X|ĝ] 偏差已不显著，须改写")
    # 发现三
    for who in ["pooled", "holding"]:
        w3 = {"sigma": "sel", "level": "group", "period": "all", "subset": "all", "who": who, "mu": "mu1"}
        for col in ["within_spearman", "within_spearman_lo", "within_spearman_hi"]:
            C(f"cal.{who}.mu1.{col}", CSUM, w3, col, "f3")
    T("cal.nostamp", CALMD, "40.1% 的戳（≥ 5 个候选）没有任何候选被行权", "40.1%")
    T("cal.nostamp5", CALMD, "40.1% 的戳（≥ 5 个候选）没有任何候选被行权", "5")
    C("bth.maxE.all", BTP, {"strategy": "M-maxE[sel]", "group": "持仓组", "period": "all"}, "ann_excess", "sp2")
    # §0.5 第 0、1、3 项
    D("drift.r21.over", dv("cmp_names", file=DEC, tickers=FIN, a="ret_21d_ann_log", b="mu_star_A", op="gt"), "raw")
    D("drift.r252.over", dv("cmp_names", file=DEC, tickers=FIN, a="ret_252d_ann_log", b="mu_star_A", op="gt"), "raw")
    fs = {"set": "final_split", "scope": "portfolio"}
    K("bp.f", "div", cs(PSTR, fs, "D11_bp"), cs(PSTR, fs, "loss_bp"), "p0")
    C("sens.f5.elig", SENS, {"variant": "base", "ticker": AB}, "n_eligible", "i", "sum")
    C("sens.f1.elig", SENS, {"variant": "sigma_F1", "ticker": AB}, "n_eligible", "i", "sum")
    J("delta.share", CDLT, ["by_sigma", "sel", "share_of_candidates"], "p1")
    # A 层三只：策略层全期年化与 CI（§0.2、发现二）
    aw = {"strategy": "M-μ1[sel]", "group": "A层", "period": "all"}
    C("bta.all.ann", BTP, aw, "ann_excess", "sp2")
    C("bta.all.lo", BTP, aw, "ann_excess_lo", "sp2")
    C("bta.all.hi", BTP, aw, "ann_excess_hi", "sp2")
    K("bta.all.ci0", "ci0", cs(BTP, aw, "ann_excess_lo"), cs(BTP, aw, "ann_excess_hi"), "ci0")
    C("bth.all.names.n", BTP, {"strategy": "M-μ1[sel]", "group": "持仓组", "period": "all"}, "n_names", "i")
    # 回测参照不计入的名字：有回测值但没有 CI（样本不足、只列出）
    C("bt.noci", BTE, {"ticker": AB, "bt_all_fund_bp_per_year": {"notna": True}, "bt_all_fund_bp_lo": {"notna": False}}, "ticker", "raw", "list")
    # 期限窗口：本期所选合约中 DTE 最短的
    C("dte.min", DEC, FINAL, "dte", "i", "min")
    C("dte.min.list", DEC, {**FINAL, "dte": float(csv_value(DEC, FINAL, "dte", "min"))}, "ticker", "raw", "list")
    C("dte.max", DEC, FINAL, "dte", "i", "max")
    # R0 与 R1：你的双轨决定与已有研究的对比（prior_evidence.csv 原文）
    T("cl.r0", CLAUDE, "被行权后的回补按 R0（等回落到 K）和 R1（到期立即买回）双轨研究", "被行权后的回补按 R0（等回落到 K）和 R1（到期立即买回）双轨研究")
    r0loc = {"INTC": "research/RESEARCH_FINDINGS.md:458", "MU": "research/RESEARCH_FINDINGS.md:457", "LITE": "research/RESEARCH_FINDINGS.md:459"}
    for t, loc in r0loc.items():
        C(f"r0.{t}", PRIOR, {"ticker": t, "locator": loc}, "conclusion", "cn")
        m = re.search(r"R0 每期 ([−-][0-9.]+)%.*R1 ([−-][0-9.]+)%", str(val(PRIOR, {"ticker": t, "locator": loc}, "conclusion")))
        if not m or not float(m.group(1).replace("−", "-")) < float(m.group(2).replace("−", "-")):
            raise SystemExit(f"R0 对比：{t} 的原文不是“R0 比 R1 差”，须改写 §0.5 第 7 项")
    C("r0.b1", PRIOR, {"ticker": "INTC", "locator": "research/RESEARCH_FINDINGS.md:498"}, "conclusion", "cn")
    C("r0.b2", PRIOR, {"ticker": "INTC", "locator": "research/phaseB2/PHASE_B2_SUMMARY.md:9"}, "conclusion", "cn")
    # 偏差比三段都 > 1 的名字（表 3.2 注）
    C("bias3.list", INP, {"bias_P_h21_P1": {"gt": 1}, "bias_P_h21_P2": {"gt": 1}, "bias_P_h21_P3": {"gt": 1}}, "ticker", "raw", "list")
    # 检查：set_ex 在 final_split 上复现 decisions.csv 的合计
    if abs(d_set_ex({"set": "final_split", "mu": "base"}) - csv_value(DEC, FINAL, "split_ex_A_base_bp_ann", "sum")) > 1e-9:
        raise SystemExit("set_ex 复现 final_split 年化 E[X] 失败")


def leg_label(tk, i, leg):
    """拆分下单腿的合约名（登记一次，多处引用）。"""
    id_ = f"leg.{tk}.{i}"
    if id_ not in REG:
        C(id_, SPL, {"ticker": tk, "rule": "user", "leg": float(leg)}, "contract", "raw")
    return "{{" + id_ + "}}"


def leg_weights(tk):
    return [cs(SPL, {"ticker": tk, "rule": "user", "leg": float(l)}, "n_contracts") for l in split_legs(tk).leg]


def legs_map(names):
    """拆分名字的下单腿（整单口径）；不拆分的名字不列，派生量用 decisions.csv 的所选合约。"""
    return {t: fin_contracts(t) for t in names if len(split_legs(t))}


def _zero_note(key, tk, ct, sigma_var, jump):
    """最小变动价位规则：余量 E[X] − δ·S 约为 0（绝对值不足卖价上一个最小变动价位）时，在百分数后写出美元/股余量、最小变动价位与标签；否则不写。"""
    spec_c = eng(tk, [ct], "cls", sigma_var, jump)
    if spec_value(spec_c) != 0:
        return ""
    if key + ".m" not in REG:
        D(key + ".m", eng(tk, [ct], "margin_usd", sigma_var, jump), "sf5")
        D(key + ".t", eng(tk, [ct], "tick_usd", sigma_var, jump), "f2")
        D(key + ".z", spec_c, "mgn")
    return f"（余量 {{{{{key}.m}}}} 美元/股，最小变动价位 {{{{{key}.t}}}} 美元：{{{{{key}.z}}}}，不算仍更划算）"


def ex_order(key, tk, sigma_var, jump):
    """某名字在改动输入下的 E[X|μ_base]（占 S）写法。不拆分：所选合约一张；拆分：整单（按张数加权）与各腿（整单口径）。
    余量约为 0 的合约（或腿）在百分数后另写美元/股余量与最小变动价位（_zero_note）。"""
    legs = split_legs(tk)
    if not len(legs):
        ct = str(val(DEC, {"ticker": tk}, "contract"))
        if key not in REG:
            D(key, eng(tk, [ct], "ex_pct", sigma_var, jump), "sq3")
        return "{{" + key + "}}" + _zero_note(key + ".z0", tk, ct, sigma_var, jump)
    cts = list(legs.contract.astype(str))
    if key not in REG:
        D(key, dv("engine", ticker=tk, contracts=cts, sigma_var=sigma_var, jump_var_ratio=JVR if jump else None, out="ex_pct",
                  agg="wmean", weights=leg_weights(tk)), "sq3")
        for i, ct in enumerate(cts):
            D(f"{key}.l{i}", eng(tk, [ct], "ex_pct", sigma_var, jump), "sq3")
    parts = [f"{leg_label(tk, i, leg)} {{{{{key}.l{i}}}}}" + _zero_note(f"{key}.l{i}.z0", tk, cts[i], sigma_var, jump) for i, leg in enumerate(legs.leg)]
    return "整单（按张数加权）{{" + key + "}}（各腿：" + "、".join(parts) + "）"


def _sens_row(variant, tk):
    sn = load_csv(SENS)
    r = sn[(sn.variant == variant) & (sn.ticker == tk)]
    return r.iloc[0] if len(r) else None


def two_sided_diff():
    """A、B 层中双侧对照（σ_P × √偏差比）与单侧主口径的重新筛选结果不同的名字（两者都按筛选脚本，未计最小变动价位规则）。"""
    out = []
    for t in AB:
        a, b = _sens_row(SIGADJ, t), _sens_row(SIGADJ2, t)
        if a is None or b is None:
            continue
        if str(a.select_status) != str(b.select_status) or str(a.select_contract) != str(b.select_contract):
            out.append(t)
    return out


def rs_tick(tk):
    """主口径（σ 单侧放大）加最小变动价位规则后的重新筛选（生成逻辑用；文档中的写法另行登记为 rescreen 派生量）。"""
    return _rescreen_checked(tk, SIGADJ, None, True)


def rs_spec(tk, out, **kw):
    return dv("rescreen", ticker=tk, sigma_var=SIGADJ, jump_var_ratio=kw.get("jvr"), out=out, tick_rule=True,
              **({"budget_scale": kw["bscale"]} if kw.get("bscale") else {}))


def blk_sigma_sens():
    """§0.1 第 2 项：σ 按 2025–26 偏差比放大（单侧主口径，双侧对照并列）、再叠加跳空方差比后的结论（数字全部登记）。
    “更划算”一律计入最小变动价位规则：余量 E[X] − δ·S 不足卖价上一个最小变动价位的合约不算更划算。"""
    FIN = fin_names()
    JN = joint_names()
    ab = {"ticker": AB}
    C("s3.elig.base", SENS, {"variant": "base", **ab}, "n_eligible", "i", "sum")
    C("s3.elig.adj", SENS, {"variant": SIGADJ, **ab}, "n_eligible", "i", "sum")
    D("s3.elig.adjt", dv("rescreen_elig", tickers=JN, sigma_var=SIGADJ, jump_var_ratio=None, tick_rule=True), "i")
    C("s3.elig.adj2", SENS, {"variant": SIGADJ2, **ab}, "n_eligible", "i", "sum")
    C("s3.elig.hi", SENS, {"variant": "sigma_sens_hi", **ab}, "n_eligible", "i", "sum")
    C("s3.elig.F3", SENS, {"variant": "sigma_F3", **ab}, "n_eligible", "i", "sum")
    miss = [t for t in AB if t not in JN]
    if miss:
        C("s3.miss", INP, {"ticker": AB, f"{SIGADJ}_h21": {"notna": False}}, "ticker", "raw", "list")
        if str(REG["s3.miss"].raw) != "、".join(miss):
            raise SystemExit("没有单侧放大变体的名字与 inputs.csv 不一致")
    parts = []
    base_sell = [t for t in JN if str(_sens_row("base", t).select_status) != "no_sell"]
    for t in JN:
        if str(_sens_row("base", t).select_status) == "no_sell" and rs_tick(t)["status"] != "no_sell":
            raise SystemExit(f"单侧放大后 {t} 由不卖改为可卖（单侧口径只会调高 σ），须改写说明")
    to_no = [t for t in base_sell if rs_tick(t)["status"] == "no_sell"]
    if to_no:
        D("s3.nosell", dv("rescreen_names", tickers=base_sell, sigma_var=SIGADJ, jump_var_ratio=None, tick_rule=True, sign="none"), "raw")
        parts.append("{{s3.nosell}} 改为不卖")
    for t in base_sell:
        r = rs_tick(t)
        if r["status"] != "no_sell" and r["pick"] != str(_sens_row("base", t).select_contract):
            D(f"s3.cc.{t}", rs_spec(t, "contract"), "raw")
            parts.append(f"{t} 改选 {{{{s3.cc.{t}}}}}")
    txt = ("**这一结论只在 σ_P 与财报跳空没有被低估时成立，而近两年两者都被低估（发现一）。** 若 2025–26 的 σ 低估延续"
           "（主口径：σ_P × √max(1, 2025–26 偏差比)，按各合约所用期限取 h21 或 h42；偏差比 < 1 的名字不调低，这是筛选脚本的单侧口径），"
           "在全部候选中重新筛选（计入最小变动价位规则：余量 E[X] − δ·S 不足卖价上一个最小变动价位的合约不算更划算，本文下同）后："
           + ("；".join(parts) if parts else "各名字结论不变") +
           "；A、B 层“更划算且通过全部过滤”的合约由 {{s3.elig.base}} 个降到 {{s3.elig.adj}} 个（筛选脚本口径，未计最小变动价位规则；计入后 {{s3.elig.adjt}} 个；"
           "双侧对照 σ_P × √2025–26 偏差比为 {{s3.elig.adj2}} 个；"
           "σ 取候选 σ 上界（定义见 §2.5，不是全部候选中的最高者）时为 {{s3.elig.hi}} 个，取 F3 时为 {{s3.elig.F3}} 个）。")
    for t in two_sided_diff():
        w2 = {"variant": SIGADJ2, "ticker": t}
        b = _sens_row(SIGADJ2, t)
        ri = load_csv(INP).set_index("ticker").loc[t]
        if not (float(ri.bias_P_h21_P3) < 1 and float(ri.bias_P_h42_P3) < 1):
            raise SystemExit(f"{t}：双侧与单侧结论不同，但偏差比不都小于 1，须改写说明")
        C(f"s3.two.{t}.st", SENS, w2, "select_status", "selst")
        C(f"s3.two.{t}.b21", INP, {"ticker": t}, "bias_P_h21_P3", "f2")
        C(f"s3.two.{t}.b42", INP, {"ticker": t}, "bias_P_h42_P3", "f2")
        ct = ""
        if isinstance(b.select_contract, str):
            C(f"s3.two.{t}.ct", SENS, w2, "select_contract", "raw")
            ct = f"（{{{{s3.two.{t}.ct}}}}）"
        txt += (f"双侧对照与主口径结论不同的：{t} 在双侧下为“{{{{s3.two.{t}.st}}}}”{ct}；它的 2025–26 偏差比 h21 / h42 为 {{{{s3.two.{t}.b21}}}} / "
                f"{{{{s3.two.{t}.b42}}}}，都小于 1，双侧口径是把 σ 调低，不属于 σ 被低估的情形，所以不作依据。")
    lm = legs_map(FIN)
    for pre, jv in [("s3", None), ("s3j", JVR)]:
        for sign in ["neg", "zero", "pos"]:
            D(f"{pre}.{sign}", dv("engine_names", tickers=FIN, sigma_var=SIGADJ, jump_var_ratio=jv, sign=sign, legs=lm, tick_rule=True), "raw")
    per = "、".join(f"{t} " + ex_order(f"s3.v.{t}", t, SIGADJ, False) for t in FIN)
    perj = "、".join(f"{t} " + ex_order(f"s3j.v.{t}", t, SIGADJ, True) for t in FIN)
    sp_ = "；拆分下单的名字按整单：各腿中最差的一条定类" if lm else ""
    txt += ("本期 {{tot.nnames}} 只所选合约在主口径下的 E[X|μ_base]（占 S）变为：" + per +
            "；按余量 E[X] − δ·S 分三类（门槛 δ = {{delta}}" + sp_ + "），为负的：{{s3.neg}}；约为 0（不足一个最小变动价位）的：{{s3.zero}}；仍为正的：{{s3.pos}}。"
            "再叠加 2023 年以来的跳空方差比 {{jp.p23}}（跳空尺度乘它的平方根）：" + perj +
            "；为负的：{{s3j.neg}}；约为 0 的：{{s3j.zero}}；仍为正的：{{s3j.pos}}。"
            "这里只检验所选合约；在全部候选中按两项放大重新筛选的结果见 §0.5 第 3 项。"
            "所选合约的 σ* 与放大后的 σ 并列在各决策卡的“数字”一栏。")
    return txt


def blk_s3sum():
    """§0.5 第 1 项研究建议的理由之一：σ 放大后所选合约的三分类（与 §0.1 第 2 项同一组登记）。"""
    return "σ 按近两年偏差比放大后，所选合约余量为负的：{{s3.neg}}，约为 0 的：{{s3.zero}}，仍为正的：{{s3.pos}}（§0.1 第 2 项）"


def alt_contract(tk):
    """主口径（单侧放大 σ，计入最小变动价位规则）重新筛选后改选的合约：登记放大后的 E[X|μ_base] 与余量、再叠加跳空方差比后的值、K/S − 1，
    并与回测面板最大虚值比较。返回 (合约占位, 说明文字, 叠加跳空后的余量三分类)。"""
    ct = str(REG[f"s3.cc.{tk}"].raw)
    P = f"alt.{tk}."
    if P + "ex" not in REG:
        D(P + "ex", eng(tk, [ct], "ex_pct", SIGADJ, False), "sq3")
        D(P + "m", eng(tk, [ct], "margin_usd", SIGADJ, False), "sf3")
        D(P + "exj", eng(tk, [ct], "ex_pct", SIGADJ, True), "sq3")
        K(P + "mny", "rdiff", cs(f"{SCR}/candidates_{tk}.csv", {"contract": ct}, "strike"), cs(INP, {"ticker": tk}, "S"), "p1")
    if spec_value(eng(tk, [ct], "cls", SIGADJ, False)) != 1:
        raise SystemExit(f"{tk}：改选合约 {ct} 在放大 σ 下余量不足一个最小变动价位，须改写说明")
    clsj = spec_value(eng(tk, [ct], "cls", SIGADJ, True))
    mny = float(csv_value(f"{SCR}/candidates_{tk}.csv", {"contract": ct}, "strike")) / float(csv_value(INP, {"ticker": tk}, "S")) - 1
    beyond = mny > float(csv_value(MNY, mw(4), "mny_max"))
    cross = str(_cand(tk, ct).cross) == "True"
    txt = f"放大后 E[X|μ_base]（占 S）= {{{{{P}ex}}}}，余量 {{{{{P}m}}}} 美元/股（门槛 δ = {{{{delta}}}}，不少于一个最小变动价位）；"
    txt += (f"再把跳空方差乘 {{{{jp.p23}}}} 倍为 {{{{{P}exj}}}}" + _zero_note(P + "exj.z0", tk, ct, SIGADJ, True) + "；" if cross
            else "合约不跨财报，跳空方差的放大不影响它；")
    txt += f"K/S − 1 = {{{{{P}mny}}}}，" + ("超出回测面板的最大虚值 {{mny.panel.max}}，回测里没有同等虚值的候选" if beyond
                                            else "在回测面板的虚值范围内（最大 {{mny.panel.max}}）")
    return "{{s3.cc." + tk + "}}", txt, (clsj if cross else 1)


def blk_sig_rule():
    """§0.5 第 3 项：按“只卖在单侧放大后的 σ 下仍更划算的合约”（计入最小变动价位规则）这条要求，逐名给出本期结论（与表 0.1 一致）。"""
    FIN = fin_names()
    pos = [t for t in str(REG["s3.pos"].raw).split("、") if t in FIN]
    zero = [t for t in str(REG["s3.zero"].raw).split("、") if t in FIN]
    parts = ["所选合约仍可卖的（整单余量不少于一个最小变动价位）：{{s3.pos}}"]
    if pos:
        parts[0] += "（放大后 E[X|μ_base]，占 S：" + "、".join(f"{t} " + ex_order(f"s3.v.{t}", t, SIGADJ, False) for t in pos) + "）"
    after = []
    lm = legs_map(FIN)
    for t in pos:
        after.append((t, spec_value(dv("engine", ticker=t, contracts=lm.get(t) or fin_contracts(t), sigma_var=SIGADJ, jump_var_ratio=JVR, out="cls", agg="min"))))
    for t in FIN:
        if t in pos:
            continue
        C(f"sr.{t}.ct", DEC, {"ticker": t}, "contract", "raw")
        how = ("余量约为 0：" + ex_order(f"s3.v.{t}", t, SIGADJ, False)) if t in zero else "余量为负"
        lead = f"{t} 原选的 {{{{sr.{t}.ct}}}} 放大后{how}，不能卖"
        r = rs_tick(t) if _sens_row(SIGADJ, t) is not None else None
        if r is None:
            raise SystemExit(f"{t}：所选名字没有单侧放大变体，须改写说明")
        D(f"sr.{t}.st", rs_spec(t, "status"), "selst")
        if r["status"] == "no_sell":
            parts.append(lead + f"；放大后在全部候选中重新筛选，结论为“{{{{sr.{t}.st}}}}”（没有余量不少于一个最小变动价位的更划算合约）")
        else:
            if r["pick"] == str(val(DEC, {"ticker": t}, "contract")):
                raise SystemExit(f"{t}：原选合约不满足要求，重新筛选却仍选它，须检查")
            ph, atxt, cj = alt_contract(t)
            after.append((f"{t} 的替代合约", cj))
            parts.append(lead + f"；放大后重新筛选改选 {ph}（仍是“{{{{sr.{t}.st}}}}”。{atxt}），按这条要求 {t} 可以换成这张合约，下单前须用 IB 报价重算并由你确认")
    for t in two_sided_diff():
        parts.append(f"{t} 只在双侧对照下出现可卖的合约（§0.1 第 2 项），那是把 σ 调低的结果，不满足这条要求，仍不卖")
    txt = "；".join(parts) + "。"
    if after:
        who = "、".join(a for a, _ in after)
        if all(c < 1 for _, c in after):
            txt += (f"上面满足这条要求的（{who}），再叠加 2023 年以来的跳空方差比 {{{{jp.p23}}}} 后都不再更划算（余量为负或约为 0；"
                    "拆分下单的名字按各腿中最差的一条，§0.1 第 2 项）。")
        else:
            txt += (f"上面满足这条要求的（{who}）中，再叠加 2023 年以来的跳空方差比 {{{{jp.p23}}}} 后仍更划算的："
                    + "、".join(a for a, c in after if c == 1) + "。")
    txt += "这条要求只管 σ。" + blk_joint_rescreen()
    return txt


def joint_names():
    """两项放大重新筛选的范围：A、B 层中 sensitivity.csv 有单侧放大变体的名字（没有 2025–26 偏差比的名字没有该变体）。"""
    return [t for t in AB if _sens_row(SIGADJ, t) is not None]


def blk_joint_rescreen():
    """σ 单侧放大并叠加跳空方差比后，按用户规则与压力步骤重新筛选的结论（计入最小变动价位规则；上面只检验了所选合约，这里在全部候选中重选）。"""
    JN = joint_names()
    miss = [t for t in AB if t not in JN]
    D("sj.pos", dv("rescreen_names", tickers=JN, sigma_var=SIGADJ, jump_var_ratio=JVR, sign="sell", tick_rule=True), "raw")
    D("sj.none", dv("rescreen_names", tickers=JN, sigma_var=SIGADJ, jump_var_ratio=JVR, sign="none", tick_rule=True), "raw")
    txt = ("若你要求同时经受两项放大（σ 单侧放大，跳空方差再乘 {{jp.p23}} 倍），须在全部候选中按同一用户规则与压力步骤重新筛选，"
           "而不只是检验上面这几张合约（本文复算：先逐名复现筛选脚本单侧放大变体的选约，再叠加跳空，并计入最小变动价位规则）")
    txt += ("；{{s3.miss}} 没有 2025–26 偏差比，不在其内" if miss else "") + "。结果：仍有合约的：{{sj.pos}}；没有更划算的合约、不卖的：{{sj.none}}"
    pos = [t for t in str(REG["sj.pos"].raw).split("、") if t in JN]
    parts = []
    for t in pos:
        w = dict(ticker=t, sigma_var=SIGADJ, jump_var_ratio=JVR, tick_rule=True)
        D(f"sj.{t}.ct", dv("rescreen", out="contract", **w), "raw")
        D(f"sj.{t}.st", dv("rescreen", out="status", **w), "selst")
        D(f"sj.{t}.n", dv("rescreen", out="n", **w), "i")
        D(f"sj.{t}.ex", dv("rescreen", out="ex_pct", **w), "sq3")
        one = (f"{t} 选 {{{{sj.{t}.ct}}}}（“{{{{sj.{t}.st}}}}”，限额内 {{{{sj.{t}.n}}}} 张；两项放大下 E[X|μ_base]（占 S）= {{{{sj.{t}.ex}}}}，"
               "门槛 δ = {{delta}}）")
        legs = split_legs(t)
        if len(legs):
            lc = list(legs.contract.astype(str))
            ct = str(REG[f"sj.{t}.ct"].raw)
            one += ("。它是原拆分单中的一腿；原拆分单在两项放大下有腿不再更划算（§0.1 第 2 项），拆分方案没有在两项放大下重算，"
                    if ct in lc else "。它不在原拆分单中；拆分方案没有在两项放大下重算，")
            one += "按这一要求须重新拆分，下单前用 IB 报价重算并由你确认"
        parts.append(one)
    return txt + ("。" + "；".join(parts) if parts else "") + "。"


def blk_pfcause():
    return ("超出的原因是期限不匹配：" + PF_SHORT_TXT + "，却都按整个窗口的涨幅计损失；"
            "而各名字的预算约束的是它合约期限内的最坏涨幅（§2.9），各预算之和正好是 D11。按合约自身期限取窗口内最坏的同长子窗口（期限匹配），"
            "同时亏损 {{hs.loss.bp}} bp（{{hs.loss.usd}} 美元），是 D11 的 {{hs.pct}}，不超过单名压力之和。现行规则是 {{sp.win42}} 日窗口，"
            "按它本期限额内的合约超过组合限额；规则是否改为期限匹配，须由规格负责人决定（§9 第 14 项）。")


def blk_validity():
    FIN = fin_names()
    ne = load_csv("research/cc14/jumps/next_event.csv").set_index("ticker")
    d = dec_rows().set_index("ticker")
    cross = [t for t in FIN if str(d.loc[t, "cross_earnings"]) == "True"]
    first = min(cross, key=lambda t: str(ne.loc[t, "announce"])) if cross else None
    txt = ("本期数字只在两个条件下有效：各名字的现价仍在决策卡底价表的范围内（决策日现价 ±{{sp.band6}}，逐名见表 0.1）；"
           "到期前的财报尚未公布（逐名见表 0.1）。")
    if first:
        C("valid.first", "research/cc14/jumps/next_event.csv", {"ticker": first}, "ticker", "raw")
        C("valid.first.d", "research/cc14/jumps/next_event.csv", {"ticker": first}, "announce", "date")
        C("valid.first.c", "research/cc14/jumps/next_event.csv", {"ticker": first}, "confirmed", "conf")
        txt += "最早的是 {{valid.first}}：财报 {{valid.first.d}}（{{valid.first.c}}），公布后 {{valid.first}} 卡作废，须重新筛选。"
    txt += ("重新计算的办法：数据源经法务确认、上游数据更新之前，只能由研究员用计算器模式 1 以交易台提供的 IB 实时 bid、ask 重算单张合约"
            "（`src/cc14/calc.py` 的 --bid、--ask；σ_P、跳空与漂移仍用决策日的值，§8）；现价超出范围或财报已公布时，须先更新数据，"
            "再由研究员重跑 `src/cc14/screen/screen.py` 与本文的生成脚本。")
    return txt


def blk_margins():
    FIN = fin_names()
    parts = []
    for t in FIN:
        K(f"mg.{t}", "rdiff", cs(DEC, {"ticker": t}, "sigma_star"), cs(DEC, {"ticker": t}, "sigma_P"), "sp1")
        parts.append(f"{t} {{{{mg.{t}}}}}")
    pw = {"sigma": "sel", "sequence": "offset0", "level": "group", "who": "holding", "subset": "nocross"}
    th = ck("m1", cs(CPIT, pw, "sd_z_hi"))        # σ 偏低一侧：sd Φ⁻¹(u) 的 CI 上端 − 1
    D("mg.below", dv("margin_names", tickers=FIN, threshold=th, below=True), "raw")
    D("mg.above", dv("margin_names", tickers=FIN, threshold=th, below=False), "raw")
    return ("对本期的含义：所选合约的 σ*（使 E[X] = 0 的扩散波动）比 σ_P 高出：" + "、".join(parts) +
            "。σ* 高于 σ_P 对应的是 σ 被低估的方向，要看 sd Φ⁻¹(u) 的 CI 上端：检验只能排除超过 {{pit.up}} 的低估。"
            "其中 {{mg.below}} 高出不到 {{pit.up}}，在检验排除不了的范围内，校准结果不支持这些名字“更划算”的判断；"
            "{{mg.above}} 高出更多，校准能排除这么大的平均低估，但这只是不跨财报窗口、以平值附近为主的样本，不针对远虚值（发现四）。")


def blk_optachg():
    st = load_csv(STL).set_index("ticker")
    parts = []
    for t in fin_names():
        a, b = st.loc[t, "user_contract"], st.loc[t, "opt_a_all_contract"]
        if isinstance(a, str) and isinstance(b, str) and a != b:
            C(f"oa.{t}.from", STL, {"ticker": t}, "user_contract", "raw")
            C(f"oa.{t}.to", STL, {"ticker": t}, "opt_a_all_contract", "raw")
            parts.append(f"{t} 由 {{{{oa.{t}.from}}}} 改为 {{{{oa.{t}.to}}}}")
    return "；".join(parts) if parts else "各名字合约不变"


def blk_glossary():
    T("gl.u35", BTMD, "DTE 最接近 35 天（等距取短）", "35")
    T("gl.u020", BTMD, "U-δ0.10 / 0.20 / 0.30", "0.20")
    T("gl.phase", BTMD, "相位偏移 0–9，结果取相位平均", "0–9")
    L = [
        "- **μ_base**：决策基准漂移。你判定高估的四只用 μ2，其余用 μ1（§2.6）。",
        "- **μ***：使 E[X] = 0 的漂移。你认为到期前年化收益低于它，卖出就优于持有（§2.6）。",
        "- **ĝ**：事后的实际平均漂移（回测各分段的实际年化收益），只作诊断，决策时拿不到。",
        "- **M-μ1[sel]**：用户选约规则的回测版本：每个决策日，在 μ1 下 E[X] > 0 的合约中取年化 bid 收益率最高的一张，持有到期，按 bid 成交（回测里没有时点一致的估值，所以用 μ1）。"
        "它没有压力步骤（不按最坏涨幅限制张数、不因此改选更远的行权价），所以成交多在平值附近：持仓组成交的 K/S − 1 中位数 {{mny.tr.med}}，"
        "落在 {{mny.b4}} 一档的只占 {{mny.tr.ge25}}；本期规则经过压力步骤后选到 {{mny.pick.min}} 到 {{mny.pick.max}} 的远虚值。两者不是同一种合约。",
        "- **M-maxE[sel]**：回测中的对照规则：取年化 E[X] 最高的一张。",
        "- **U-δ0.20**：不看模型的无条件对照：每个决策日卖 delta 最接近 {{gl.u020}} 的 call（期限最接近 {{gl.u35}} 天）。",
        "- **持仓组**：{{bth.names}}（十四只中有历史期权数据的）。**对照组**：{{bt.c.names}}（非持仓的同业）。**A 层三只**：{{bt.a.names}}。",
        "- **戳**：回测中的一个决策日（一次报价快照）及当天全部候选合约。“戳内”指同一决策日内的比较，“戳间”指不同决策日之间。",
        "- **相位**：回测把决策日序列按不同的起始周各跑一遍（偏移 {{gl.phase}}），结果取平均；“每相位交易数”是一条序列上的交易笔数。",
        "- **PIT**：把实现价放进模型分布，看它落在第几个分位 u。模型正确时 u 均匀分布：两尾之和应为 20%，sd Φ⁻¹(u) 应为 1。",
        "- **δ、φ**：见 §2.10。**D11**：组合压力限额（§4.6）。**R_stress**：压力涨幅（§2.9）。",
    ]
    return "\n".join(L)


def _prior_cell(tk):
    pr = load_csv(PRIOR)
    loc = PRIOR_PICK.get(tk)
    if loc and ((pr.ticker == tk) & (pr.locator == loc)).any():
        return E(PRIOR, {"ticker": tk, "locator": loc}, "conclusion", "cn")
    own = pr[(pr.ticker == tk) & (pr.scope == "本名")]
    if len(own) == 1 and str(own.study.iloc[0]) == "no prior research":
        return E(PRIOR, {"ticker": tk, "scope": "本名"}, "conclusion", "cn")
    return Cat("{}（组合层结论）", E(PRIOR, {"ticker": tk, "locator": PRIOR_GROUP}, "conclusion", "cn"))


def t_front():
    t = Table("表 0.1", "本期汇总（A、B 层，按持仓 bp 降序；年化 = 单笔 × 365/DTE，占 13F 总市值的 bp；σ 放大 = 主口径 σ_P × √max(1, 2025–26 偏差比)，按合约所用期限；"
              "余量 = E[X|μ_base] − δ·S（美元/股），不足卖价上一个最小变动价位的记为约为 0，不算仍更划算；σ 放大后重新筛选（主口径）计入这一规则，"
              "与双侧对照（照录筛选脚本）不同时在括号里并列；须拆分的名字按拆分后的下单腿合计，σ 放大后的 E[X] 写整单（按张数加权）与各腿最小，仍更划算按各腿中最差的一条判定；"
              "有效条件见 §0.1 第 7 项）",
              ["名字", "闸门", "模型结论", "合约 × 张数", "年化 E[X] bp：μ_base / μ4", "压力占名字预算", "σ 放大后所选合约 E[X]（占 S）/ 仍更划算",
               "σ 放大后重新筛选", "本研究回测", "已有研究", "现价有效范围 美元", "到期前财报"])
    d = dec_rows().set_index("ticker")
    ne = load_csv("research/cc14/jumps/next_event.csv").set_index("ticker")
    FIN = fin_names()
    for tk in AB:
        w = {"ticker": tk}
        e = lambda col, f: E(DEC, w, col, f)
        rescreen = _rescreen_cell(tk)
        if tk in FIN:
            legs = split_legs(tk)
            if len(legs):
                parts = []
                for leg in legs.leg:
                    lw = {"ticker": tk, "rule": "user", "leg": float(leg)}
                    parts += [E(SPL, lw, "contract", "raw"), E(SPL, lw, "n_contracts", "i")]
                ct = Cat("、".join(["{} × {}"] * len(legs)), *parts)
            else:
                ct = Cat("{} × {}", e("contract", "raw"), e("n_contracts", "i"))
            pct = Entry({"kind": "calc", "op": "div", "a": cs(DEC, w, "split_stress_loss_usd"), "b": cs(DEC, w, "budget_usd")}, "p0")
            ctt = str(d.loc[tk, "contract"])
            cts = fin_contracts(tk)
            agg = "min" if len(cts) > 1 else None
            kcls = eng(tk, cts, "cls", SIGADJ, agg=agg)
            mg = ED(eng(tk, cts, "margin_usd", SIGADJ, agg=agg), "sf5" if spec_value(kcls) == 0 else "sf3")
            if len(legs):
                adj = Cat("整单 {}，各腿最小 {}（余量 {} 美元/股）/ {}",
                          ED(dv("engine", ticker=tk, contracts=cts, sigma_var=SIGADJ, jump_var_ratio=None, out="ex_pct", agg="wmean", weights=leg_weights(tk)), "sq3"),
                          ED(eng(tk, cts, "ex_pct", SIGADJ, agg="min"), "sq3"), mg, ED(kcls, "fav3"))
            else:
                adj = Cat("{}（余量 {} 美元/股）/ {}", ED(eng(tk, [ctt], "ex_pct", SIGADJ), "sq3"), mg, ED(kcls, "fav3"))
            band = Cat("{} 到 {}", E(PMIN, {"ticker": tk, "rule": _bmax_rule(tk), "contract": ctt}, "S_prime", "f2", "min"),
                       E(PMIN, {"ticker": tk, "rule": _bmax_rule(tk), "contract": ctt}, "S_prime", "f2", "max"))
            earn = (Cat("{}（{}）", E("research/cc14/jumps/next_event.csv", w, "announce", "date"), E("research/cc14/jumps/next_event.csv", w, "confirmed", "conf"))
                    if str(d.loc[tk, "cross_earnings"]) == "True" else "无")
            t.add([tk, e("gate_status", "gate"), e("model_conclusion", "raw"), ct,
                   Cat("{} / {}", e("split_ex_A_base_bp_ann", "sf2"), e("split_ex_A_mu4_bp_ann", "sf2")), pct, adj, rescreen,
                   E(BTE, w, "bt_grade", "grade"), _prior_cell(tk), band, earn])
        else:
            t.add([tk, e("gate_status", "gate"), e("model_conclusion", "raw"), "不卖", "不适用", "不适用", "不适用", rescreen,
                   E(BTE, w, "bt_grade", "grade"), _prior_cell(tk), "不适用", "不适用"])
    return t


def _rescreen_cell(tk):
    """σ 放大后重新筛选的结果（主口径，计入最小变动价位规则）；双侧对照（照录筛选脚本）结果不同时并列。"""
    sw2 = {"variant": SIGADJ2, "ticker": tk}
    a = _sens_row(SIGADJ, tk)
    if a is None:
        return "没有 2025–26 偏差比"
    ents, tm = [ED(rs_spec(tk, "status"), "selst")], "{}"
    if rs_tick(tk)["pick"] is not None:
        ents.append(ED(rs_spec(tk, "contract"), "raw"))
        tm += "（{}）"
    if tk in two_sided_diff():
        b = _sens_row(SIGADJ2, tk)
        ents.append(E(SENS, sw2, "select_status", "selst"))
        tm += "；双侧对照：{}"
        if isinstance(b.select_contract, str):
            ents.append(E(SENS, sw2, "select_contract", "raw"))
            tm += "（{}）"
    return Cat(tm, *ents)


def t_drift():
    t = Table("表 0.2", "你对漂移的判断：门槛与参照（年化；μ* 为模型 A；拆分下单的名字取各腿最小，即整单门槛；σ 放大 = 主口径 σ_P × √max(1, 2025–26 偏差比)。"
              "μ*、μ_base、μ4 是算术口径（模型里的 μ）；过去的实际涨幅是年化对数口径，比算术口径低约 ½σ²，不能直接相减）",
              ["名字", "所选合约", "μ*（算术）", "σ 放大后的 μ*（算术）", "μ_base（算术）", "μ4（算术）", "过去 21 日（年化对数）", "过去 42 日（年化对数）", "过去 252 日（年化对数）"])
    for tk in fin_names():
        w = {"ticker": tk}
        cts = fin_contracts(tk)
        legs = split_legs(tk)
        mstar = E(SPL, {"ticker": tk, "rule": "user"}, "mu_star_A", "p1", "min") if len(legs) else E(DEC, w, "mu_star_A", "p1")
        madj = ED(eng(tk, cts, "mu_star", SIGADJ, agg="min" if len(cts) > 1 else None), "p1")
        ct = Cat("{}（拆成各腿）", E(DEC, w, "contract", "raw")) if len(legs) else E(DEC, w, "contract", "raw")
        mu4 = E(DEC, w, "mu4", "p1") if isnum(val(DEC, w, "mu4")) else "样本不足"
        row = [tk, ct, mstar, madj, Cat("{}（{}）", E(DEC, w, "mu_base", "p1"), E(DEC, w, "mu_base_key", "mukey")), mu4]
        for h in [21, 42, 252]:
            row.append(E(DEC, w, f"ret_{h}d_ann_log", "p0") if isnum(val(DEC, w, f"ret_{h}d_ann_log")) else "上市不足")
        t.add(row)
    return t


def t_opts():
    t = Table("表 0.3", "D11 与规模的四个选项（A、B 层终选名字；bp 占 13F 总市值；年化 = 单笔 × 365/DTE；组合压力的“期限匹配”见 §2.9；"
              "一年模拟与回测参照按拆分前的单一行权价；回测参照 = M-μ1[sel] 的逐名基金 bp/年按张数缩放后相加，没有回测值或没有 CI 的名字不计入；"
              "M-μ1[sel] 没有压力步骤，成交多在平值附近，不是本期这些远虚值合约的回测，见表下说明；最小 μ* 取该选项全部合约（拆分腿逐条）的模型 A μ*（σ_P）中最小的；"
              "“仍更划算”按名字的整单（各合约都满足）判定并计入最小变动价位规则，σ 放大 = 主口径，跳空放大 = 跳空方差再乘 2023 年以来的实现方差比，§3.2）",
              ["选项", "合约 × 张数", "覆盖", "年化 E[X|μ_base] bp", "年化 E[X|μ4] bp", "最小 μ*（算术）", "σ 放大后仍更划算的名字",
               "σ 放大并叠加跳空放大后仍更划算的名字", "组合压力 规格窗口 bp（占该 D11）",
               "组合压力 期限匹配 bp（占该 D11）", "一年模拟 均值 / 5% 分位 bp", "回测参照（近平值，非同一种合约）基金 bp/年"])
    pa = {"set": "option_a_all20", "scope": "portfolio"}
    ps = lambda s_: {"set": s_, "horizon": "1y", "drift": "mu_base", "scope": "portfolio"}

    def s3cols(set_):
        nn = cs(PSTR, {"set": set_, "scope": "portfolio"}, "n_names")
        fav = lambda jv: Cat("{}（共 {} 只）", ED(dv("set_stat", set=set_, out="n_fav", sigma_var=SIGADJ, jump_var_ratio=jv), "i"), ED(nn, "i"))
        return [ED(dv("set_stat", set=set_, out="mu_star_min"), "p1"), fav(None), fav(JVR)]
    t.add([Cat("(a) D11 提高到 {} bp", E(PSTR, pa, "set_D11_bp", "f1")), E(PSIM, ps("option_a_all20"), "members", "raw"),
           Cat("覆盖下限 {}", ET(SPEC, "默认 20%。同时满足以下四条时可到 30%", "20%")),
           ED(dv("set_ex", set="option_a_all20", mu="base"), "sf2"), ED(dv("set_ex", set="option_a_all20", mu="mu4"), "sf2"), *s3cols("option_a_all20"),
           Cat("{}（{}）", E(PSTR, pa, "loss_bp", "f2"), E(PSTR, pa, "loss_pct_set_D11", "q0")),
           Cat("{}（{}）", ED(dv("hstress", set="option_a_all20", out="loss_bp"), "f2"), ED(dv("hstress", set="option_a_all20", out="pct_set_d11"), "q0")),
           Cat("{} / {}", E(PSIM, ps("option_a_all20"), "mean_bp", "sf2"), E(PSIM, ps("option_a_all20"), "q05_bp", "sf2")),
           ED(dv("bt_fund", set="option_a_all20", need_ci=True), "sf2")])
    fs = {"set": "final_split", "scope": "portfolio"}
    spw = {"rule": "user", "split_status": "ok_same_n"}
    t.add([Cat("(b) D11 = {} bp，降低覆盖", E(PSTR, fs, "set_D11_bp", "f1")),
           Cat("{}（{} 下单时拆腿，见表 0.1）", E(PSIM, ps("final_limited"), "members", "raw"), E(SPL, spw, "ticker", "raw", "list")),
           Cat("{} 到 {}", E(DEC, FINAL, "split_coverage_pct", "q1", "min"), E(DEC, FINAL, "split_coverage_pct", "q1", "max")),
           ED(dv("set_ex", set="final_split", mu="base"), "sf2"), ED(dv("set_ex", set="final_split", mu="mu4"), "sf2"), *s3cols("final_split"),
           Cat("{}（{}）", E(PSTR, fs, "loss_bp", "f2"), E(PSTR, fs, "loss_pct_set_D11", "q0")),
           Cat("{}（{}）", ED(dv("hstress", set="final_split", out="loss_bp"), "f2"), ED(dv("hstress", set="final_split", out="pct_set_d11"), "q0")),
           Cat("{} / {}", E(PSIM, ps("final_limited"), "mean_bp", "sf2"), E(PSIM, ps("final_limited"), "q05_bp", "sf2")),
           ED(dv("bt_fund", set="final_split", need_ci=True), "sf2")])
    f = ck("div", cs(PSTR, fs, "D11_bp"), cs(PSTR, fs, "loss_bp"))
    mul = lambda a: ck("mul", a, f)
    t.add([Cat("(b′) D11 = {} bp，张数再乘 {}", E(PSTR, fs, "set_D11_bp", "f1"), ED(f, "p0")), "(b) 的各腿张数按比例缩小（取整前）",
           Cat("{} 到 {}", ED(mul(cs(DEC, FINAL, "split_coverage_pct", "min")), "q1"), ED(mul(cs(DEC, FINAL, "split_coverage_pct", "max")), "q1")),
           ED(mul(dv("set_ex", set="final_split", mu="base")), "sf2"), ED(mul(dv("set_ex", set="final_split", mu="mu4")), "sf2"), *s3cols("final_split"),
           Cat("{}（{}）", ED(mul(cs(PSTR, fs, "loss_bp")), "f2"), ED(mul(cs(PSTR, fs, "loss_pct_set_D11")), "q0")),
           Cat("{}（{}）", ED(mul(dv("hstress", set="final_split", out="loss_bp")), "f2"), ED(mul(dv("hstress", set="final_split", out="pct_set_d11")), "q0")),
           Cat("{} / {}", ED(mul(cs(PSIM, ps("final_limited"), "mean_bp")), "sf2"), ED(mul(cs(PSIM, ps("final_limited"), "q05_bp")), "sf2")),
           ED(mul(dv("bt_fund", set="final_split", need_ci=True)), "sf2")])
    t.add(["(c) 不做", "无", "无", "为 0", "为 0", "不适用", "不适用", "不适用", "为 0", "为 0", "为 0", "为 0"])
    return t


def sec2():
    """§2 模型：行内数字。"""
    ex = CALCJ
    for k, col in [("friction", "friction"), ("volprem", "vol_premium"), ("drift", "drift_cost"), ("ex", "ex"), ("Cr", "C_r"),
                   ("Cb", "C_base"), ("sigM", "sigma_M")]:
        J(f"ex.{k}", ex, ["decomp", col], "p2" if k == "sigM" else "sf4")
    J("ex.S", ex, ["S"], "f2")
    J("ex.K", ex, ["K"], "k")
    J("ex.contract", ex, ["contract"], "raw")
    J("ex.dte", ex, ["dte"], "i")
    J("ex.bid", ex, ["bid"], "f2")
    J("ex.ask", ex, ["ask"], "f2")
    J("ex.mub", ex, ["mu_base"], "p2")
    J("ex.r", ex, ["r"], "p2")
    J("ex.sigma", ex, ["sigma"], "p2")
    J("ex.ivmkt", ex, ["flat", "implied_volatility"], "p2")
    J("ex.pass", ex, ["decomp", "P_base"], "p2")
    J("ex.pmin", ex, ["order", "p_floor"], "f4")
    J("ex.pmin.up", ex, ["order", "p_floor_tick_up"], "f2")
    J("ex.pmin.d", ex, ["p_min_delta"], "f4")
    J("ex.h", ex, ["bmax", "h_hysteresis"], "f4")
    J("ex.mustar", ex, ["breakeven", "A_mu_star"], "p2")
    J("ex.mu4", ex, ["breakeven", "mu4"], "p2")
    J("ex.exmu4", ex, ["flat", "A_ex_mu4"], "sf4")
    # 反例：NBIS 参考合约（波动溢价为负）
    w = {"ticker": "NBIS"}
    C("nb.contract", DEC, w, "contract", "raw")
    C("nb.volprem", DEC, w, "vol_premium", "sf3")
    C("nb.friction", DEC, w, "friction", "sf3")
    C("nb.drift", DEC, w, "drift_cost", "sf3")
    C("nb.ex", DEC, w, "ex_A_base_usd_sh", "sf3")
    C("nb.sigP", DEC, w, "sigma_P", "p1")
    C("nb.sigM", DEC, w, "sigma_M", "p1")
    C("nb.iv", DEC, w, "chain_iv", "p1")
    # σ_P 选择
    C("vs.f5", VSMR, {"h": 21, "sample": "common", "weighting": "obs", "method": "F5"}, "qlike_after", "f4")
    C("vs.f6", VSMR, {"h": 21, "sample": "common", "weighting": "obs", "method": "F6"}, "qlike_after", "f4")
    J("vs.gain", VSEL, ["best_vs_second_rel_gain"], "p1")
    J("vs.p", VSEL, ["best_vs_second_dm_p_one"], "f4")
    J("vs.nobs", VSEL, ["h21_n_obs"], "i")
    J("vs.nnames", VSEL, ["h21_n_names"], "i")
    J("vs.nq", VSEL, ["h21_n_quarters"], "i")
    J("vs.f7gain", VSEL, ["f7", "rel_gain"], "sp1")
    J("vs.f7p", VSEL, ["f7", "dm_p_one"], "f2")
    K("vs.f7worse", "rdiff", {"kind": "json", "file": VSEL, "path": ["f7", "qlike_F7"]},
      {"kind": "json", "file": VSEL, "path": ["f7", "qlike_best_pure_on_subset"]}, "p1")
    if REG["vs.f7worse"].raw <= 0:
        raise SystemExit("§2.5：F7 的 QLIKE 已低于 F5，须改写“更差”")
    J("vs.win0", VSEL, ["eval_window", 0], "date")
    J("vs.win1", VSEL, ["eval_window", 1], "date")
    C("vs.bias.before", VSMR, {"h": 21, "sample": "common", "weighting": "obs", "method": "F5"}, "bias_ratio_before", "f3")
    C("vs.bias.after", VSMR, {"h": 21, "sample": "common", "weighting": "obs", "method": "F5"}, "bias_ratio_after", "f3")
    C("vs.bias.p3", VBIAS, {"h": 21, "sample": "common", "period": "P3_2025_2026", "ticker": "POOLED", "method": "F5"}, "bias_ratio", "f3")
    C("vs.p3.over110", INP, {"bias_P_h21_P3": {"gt": 1.10}}, "ticker", "raw", "list")
    # 跳空
    C("jp.all.k0", JPIT, {"period": "all", "subset": "全部"}, "dnll_s_k0_vs_k8", "sf3")
    C("jp.all.pool", JPIT, {"period": "all", "subset": "全部"}, "dnll_s_pool_vs_k8", "sf3")
    C("jp.all.k4", JPIT, {"period": "all", "subset": "全部"}, "dnll_s_k4_vs_k8", "sf3")
    C("jp.all.k16", JPIT, {"period": "all", "subset": "全部"}, "dnll_s_k16_vs_k8", "sf3")
    C("jp.all.n", JPIT, {"period": "all", "subset": "全部"}, "n_events", "i")
    C("jshape.n", "research/cc14/jumps/shape_sample.csv", {}, "ticker", "i", "count")
    C("jshape.names", "research/cc14/jumps/shape_sample.csv", {}, "ticker", "i", "nunique")
    C("js.small", JSTAT, {"period": "all", "group": "十四只", "n": {"lt": 12}}, "ticker", "raw", "list")
    C("jcur.med", JCUR, {}, "ratio_J2d_to_s", "f2", "median")
    C("jcur.min", JCUR, {}, "ratio_J2d_to_s", "f2", "min")
    C("jcur.max", JCUR, {}, "ratio_J2d_to_s", "f2", "max")
    C("jcur.flag", JCUR, {"flag_gt_1p5s": True}, "ticker", "raw", "list")
    # ξ 样本池
    xw = {"h": 20, "scope": "POOLED", "variant": "xi", "weighting": "name_equal"}
    C("xi.n", "research/cc14/vol/xi_summary.csv", xw, "n_obs", "i")
    C("xi.names", "research/cc14/vol/xi_summary.csv", xw, "n_names", "i")
    C("xi.var", "research/cc14/vol/xi_summary.csv", xw, "var", "f3")
    C("xi.q99", "research/cc14/vol/xi_summary.csv", xw, "q99", "f3")
    # δ、φ
    J("phi", CPHI, ["by_sigma", "sel", "phi"], "f2")
    J("phi.lo", CPHI, ["by_sigma", "sel", "phi_raw_lo"], "f2")
    J("phi.hi", CPHI, ["by_sigma", "sel", "phi_raw_hi"], "f2")
    J("phi.A", CPHI, ["by_sigma", "sel", "A_per_offset"], "f1")
    J("phi.P", CPHI, ["by_sigma", "sel", "sumP_per_offset"], "f1")
    J("phi.z", CPHI, ["by_sigma", "sel", "z_phi"], "sf2")
    J("phi.F1", CPHI, ["by_sigma", "F1", "phi"], "f2")
    C("delta.ncand", CALU, {"item": "delta", "chosen": True}, "n_cand", "i")
    C("delta.neff", CALU, {"item": "delta", "chosen": True}, "n_eff", "i")
    C("delta.hi.full", CALU, {"item": "delta", "chosen": True}, "value_hi", "p2")
    C("sens.dhi.nosell", SENS, {"variant": "delta_hi", "ticker": AB, "status_changed_vs_base": True}, "ticker", "raw", "list")


def _rng(file, where, col, fmt, sep=" 到 "):
    return Cat("{}" + sep + "{}", E(file, where, col, fmt, "min"), E(file, where, col, fmt, "max"))


def _rng_t56(where, col):
    """μ2、μ3 随合约期限变：给出 56 天合约的范围并注明期限（期限原文取自 SCREEN.md）。"""
    return Cat("{} 到 {}（{} 天合约；随期限变，逐名见决策卡）", E(INP, where, col, "p1", "min"), E(INP, where, col, "p1", "max"),
               ET(SCREEN_MD, "表中为 T = 56 天的值", "56"))


def _sens(key, fmt="sf4"):
    return Cat("{}：{} 美元/股", EJ(CALCJ, ["sensitivities", key, "bump"], "raw"), EJ(CALCJ, ["sensitivities", key, "d_ex"], fmt))


def _param_idx(sym):
    for i, p in enumerate(load_json(CALCJ)["params"]):
        if p["sym"] == sym:
            return i
    raise SystemExit(f"example_INTC.json 没有参数 {sym}")


def t_params():
    t = Table("表 2.2", "模型参数（每个参数一行；当前取值为决策日的值，逐名见表 2.3；敏感性以 INTC 终选合约为例，来自计算器；"
              "筛选层面的计数一律是 A、B 层“更划算且通过全部过滤（容量按覆盖下限张数检验）”的合约数）",
              ["记号", "含义", "怎样得到", "当前取值", "对结论的影响方向", "为什么这样定", "敏感性结果"])
    all14 = {"ticker": ALL14}
    t.add(["S", "标的现价（未复权收盘，与行权价同口径）", "`data/cc14/prices_daily.csv` 的 close_raw；链文件里的现价只作核对",
           Cat("{} 到 {} 美元", E(INP, all14, "S", "f2", "min"), E(INP, all14, "S", "f2", "max")),
           "S 上升而卖价不变，call 更接近价内，E[X] 下降", "期权按未复权价格结算；链文件现价曾与收盘错位，v0.3 起一律取收盘", _sens("S")])
    t.add(["K、e", "行权价、到期日", Cat("期权链；只取 K ≥ S、到期 {} 到 {} 个日历日的 call", ET(SPEC, "25 ≤ (e − t).days ≤ 70", "25"),
                                   ET(SPEC, "25 ≤ (e − t).days ≤ 70", "70")),
           Cat("十四只共 {} 张候选", E(DEC, {"row_type": "name"}, "n_candidates", "i", "sum")),
           "K 越高，赔付越少，但同一卖价下收到的权利金也越少", Cat("你的决定：期限 {}", ET(CLAUDE, "每只覆盖 20–30%；期限 1–2 个月", "1–2 个月")),
           _sens("K")])
    t.add(["p（b、a、m）", "卖价（按 bid）、ask、mid", "决策日链报价；下单时一律取 IB 实时报价（闸门 G5）",
           "逐张见决策卡", "卖价越高 E[X] 越高，一对一", "按 bid 计是保守口径，不假设能在 mid 成交",
           Cat("{}：{} 美元/股；筛选层面 p = mid 时由 {} 个变为 {} 个",
               EJ(CALCJ, ["sensitivities", "b", "bump"], "raw"), EJ(CALCJ, ["sensitivities", "b", "d_ex"], "sf4"),
               E(SENS, {"variant": "base", "ticker": AB}, "n_eligible", "i", "sum"), E(SENS, {"variant": "p_mid", "ticker": AB}, "n_eligible", "i", "sum"))])
    t.add(["T、N、n_ex", "日历年期；到期前交易时段数；被剔除的财报日数", "NYSE 交易日历 `data/cc14/trading_calendar.csv`；财报两日窗 d、d+1 落在 (t, e] 内的天数",
           Cat("A、B 层终选合约 N 为 {} 到 {} 个交易日", E(DEC, FINAL, "N", "i", "min"), E(DEC, FINAL, "N", "i", "max")),
           "期限越长，权利金越多，但扩散方差与漂移成本也越大", "方差按交易日累积，贴现与漂移按日历日；财报日的波动由 J 承担，不重复计入", _sens("N")])
    t.add(["r", "无风险利率（连续复利）", "国库券贴现率 ^IRX 换算为连续复利，`data/aux/dtb3_daily.csv`", E(INP, {"ticker": ALL14[0]}, "r", "p3"),
           "r 升高：权利金多计利息，同时 μ0、μ1 同幅上升，净效应很小", "持股不动的对照要把卖出所得的现金按无风险利率计息", _sens("r")])
    t.add(["f", "期权费用", "约定", Cat("{} 美元/股", ET(SPEC, "期权费用 0.01 美元/股", "0.01")), "费用越高 E[X] 越低，一对一",
           "IB 期权佣金的量级", _sens("f")])
    i_cr1 = _param_idx("c_R1")
    t.add(["c_R1", "被行权后买回股票的成本", Cat("{} 美元/股 + 半个股票价差（按 {}·S 计）", ET(SPEC, "c_R1 = 0.005 + 0.0001·S", "0.005", ["CVaR5"]),
                                             ET(SPEC, "c_R1 = 0.005 + 0.0001·S", "0.01%", ["CVaR5"])),
           Cat("INTC：{} 美元/股", EJ(CALCJ, ["params", i_cr1, "value"], "raw")), "只在被行权时发生，按 P(被行权) 摊入 E[X]",
           "被行权后按 R1 立即买回原股数，恢复持仓（你的双轨决定中的 R1）", _sens("cR1")])
    t.add(["β", "周 β", Cat("{} 周周收益对 SPY 回归，截到 [{}, {}]；不足 {} 周用同业中位数", ET(SPEC, "β 用 104 周周收益对 SPY 回归", "104"),
                           ET(SPEC, "截到 [0.8, 2.0]", "0.8", ["β 用 104 周"]), ET(SPEC, "截到 [0.8, 2.0]", "2.0", ["β 用 104 周"]),
                           ET(SPEC, "不足 52 周时用同业中位数", "52")),
           Cat("原始 {} 到 {}，截断后 {} 到 {}", E(INP, all14, "beta_raw", "f2", "min"), E(INP, all14, "beta_raw", "f2", "max"),
               E(INP, all14, "beta_clipped", "f2", "min"), E(INP, all14, "beta_clipped", "f2", "max")),
           "β 越大，μ1 越高，卖 call 越吃亏", "只用来给出“没有超额收益观点”时的漂移基准；截断防止短样本的极端值", _sens("beta")])
    t.add(["μ0", "漂移情景：无观点下限", "等于 r", E(INP, {"ticker": ALL14[0]}, "mu0", "p2"), "见 μ_base 行", "没有任何超额收益观点时的下限参照", "见 μ_base 行"])
    t.add(["μ1", "漂移情景：CAPM", Cat("r + β·{}", ET(SPEC, "μ1 = r + β·5%", "5%")), _rng(INP, all14, "mu1", "p1"),
           "见 μ_base 行", "“不高估”的基准；无用户估值的名字用它做决策", "见 μ_base 行"])
    t.add(["ERP", "市场风险溢价（μ1 中与 β 相乘的一项）", "规格设定，本研究没有估计", ET(SPEC, "μ1 = r + β·5%", "5%"),
           "ERP 越高，μ1 越高（按 β 倍），E[X] 越低", "只用来给出“不高估”时的参照漂移；漂移本身无法可靠估计（§2.6），μ* 让你绕开它",
           Cat("相当于 μ_base 的扰动：{}：{} 美元/股", EJ(CALCJ, ["sensitivities", "mu", "bump"], "raw"), EJ(CALCJ, ["sensitivities", "mu", "d_ex"], "sf4"))])
    over = {"user_valuation": "高估"}
    t.add(["μ2", "漂移情景：估值回归（高估的一半在一年内消失）", Cat("μ1 − ln(1 + g)·(1 − 2^{{−T/H}})/T，g = {}，半衰期 H = {} 年；只用于你判定高估的四只",
                                             ET(SPEC, "g = 15%，H = 1 年", "15%"), ET(SPEC, "g = 15%，H = 1 年", "1", ["估值回归"])),
           Cat("高估四只 {} 天合约 {} 到 {}；随期限变，逐名见决策卡", ET(SCREEN_MD, "表中为 T = 56 天的值", "56"),
               E(INP, over, "mu2_T56", "p1", "min"), E(INP, over, "mu2_T56", "p1", "max")),
           "高估越多、回归越快，μ2 越低，越有利于卖出", "把你的估值判断折成期内平均漂移；半衰期一年是温和的速度", "见 μ_base 行"])
    t.add(["g", "高估幅度（现价比合理价高出的比例）", Cat("取你的分类门槛（{}）", ET(CLAUDE, "现价相对基准合理价 ±15%", "±15%")),
           Cat("高估四只都取 {}", ET(SPEC, "g = 15%，H = 1 年", "15%")), "g 越大，μ2 越低，越有利于卖出",
           "你只给了分类（高估、合理、低估），没有给幅度；门槛是判定高估的最低幅度，所以它是下限，不是估计。你可以给出实际幅度",
           "g 改变时 μ2 与 μ_base 随之改变，E[X] 的变化见 μ_base 行"])
    t.add(["H", "高估的半衰期", Cat("规格设定：μ2 取 {} 年，μ3 取 {}", ET(SPEC, "g = 15%，H = 1 年", "1", ["估值回归"]), ET(SPEC, "H = 2/12 年", "2 个月", ["μ3(T)"])),
           "同左", "H 越短，期内回归越多，μ2 越低，越有利于卖出",
           "对数高估按 2^{−t/H} 衰减，H 年后消失一半；g* 用两档 H 各报一次，让你看清所需观点有多强", "逐名见决策卡的 g*"])
    t.add(["μ3", "漂移情景：快速回归（高估的一半在两个月内消失）", Cat("同 μ2，半衰期 H = {}", ET(SPEC, "H = 2/12 年", "2 个月", ["μ3(T)"])),
           Cat("高估四只 {} 天合约 {} 到 {}；随期限变，逐名见决策卡", ET(SCREEN_MD, "表中为 T = 56 天的值", "56"),
               E(INP, over, "mu3_T56", "p1", "min"), E(INP, over, "mu3_T56", "p1", "max")),
           "见 μ_base 行", "“高估的一半在两个月内消失”是很强的观点，只作对照", "见 μ_base 行"])
    t.add(["μ4", "漂移情景：动量", Cat("过去 {} 个交易日的年化对数收益 + ½σ̂²", ET(SPEC, "过去 252 个交易日的年化对数收益", "252")),
           Cat("{} 到 {}；{} 样本不足", E(INP, {"mu4_status": "ok"}, "mu4", "p0", "min"), E(INP, {"mu4_status": "ok"}, "mu4", "p0", "max"),
               E(INP, {"mu4_status": "样本不足"}, "ticker", "raw", "list")),
           "过去一年的涨势延续时卖 call 的损失", "压力情景，不是预测", "见 μ_base 行；μ4 下的 E[X] 逐名见决策卡"])
    t.add(["μ_base", "决策基准漂移", "高估四只用 μ2，其余用 μ1", Cat("用 μ2 的：{}", E(INP, {"mu_base_key": "mu2"}, "ticker", "raw", "list")),
           "μ_base 越高 E[X] 越低", "你只对六只给过估值；其余没有观点时用 CAPM", _sens("mu")])
    spw = {"rule": "user", "split_status": "ok_same_n"}
    if (mask(load_csv(SPL), spw)).any():
        mu_cell = Cat("A、B 层终选合约的所选行权价（模型 A）{} 到 {}；拆分下单腿（{}）{} 到 {}，整单门槛取各腿最小；不卖名字的参考合约不计入，逐名见决策卡",
                      E(DEC, FINAL, "mu_star_A", "p1", "min"), E(DEC, FINAL, "mu_star_A", "p1", "max"), E(SPL, spw, "ticker", "raw", "list"),
                      E(SPL, spw, "mu_star_A", "p1", "min"), E(SPL, spw, "mu_star_A", "p1", "max"))
    else:
        mu_cell = Cat("A、B 层终选合约（模型 A）{} 到 {}；不卖名字的参考合约不计入，逐名见决策卡", E(DEC, FINAL, "mu_star_A", "p1", "min"),
                      E(DEC, FINAL, "mu_star_A", "p1", "max"))
    t.add(["μ*", "盈亏平衡漂移：使 E[X] = 0 的 μ", "对 μ 求根（E[X] 随 μ 严格递减）", mu_cell,
           "你认为到期前年化收益低于 μ*，卖出就优于持有", "漂移无法估计，所以把结论写成对漂移观点的门槛", "逐名见决策卡"])
    t.add(["g*", "要求的高估幅度", "由 μ1 − μ* 按估值回归公式反推（§2.6），半衰期取两档", "逐名见决策卡",
           "g* ≤ 0 表示不需要任何高估判断", "把 μ* 翻成估值语言，便于和你的估值结论对照", "逐名见决策卡"])
    t.add(["σ_P", "扩散波动（剔除财报两日）", Cat("F5：对数 HAR 面板回归，日方差 = 隔夜² + Garman–Klass，Duan smearing 修正；ξ 网格长度 ≤ {} 时用 {} 日预测，否则用 {} 日预测",
                                               ET(SPEC, "h ≤ 30 时用 21 日预测，h > 30 时用 42 日预测", "30"), ET(SPEC, "h ≤ 30 时用 21 日预测，h > 30 时用 42 日预测", "21"),
                                               ET(SPEC, "h ≤ 30 时用 21 日预测，h > 30 时用 42 日预测", "42")),
           Cat("h21 {} 到 {}", E(INP, all14, "sigma_P_h21", "p1", "min"), E(INP, all14, "sigma_P_h21", "p1", "max")),
           "σ 越高，call 期望赔付越大，E[X] 越低", "预先规定的选择规则下 QLIKE 最低（§3.1）",
           Cat("{}：{} 美元/股；筛选层面 F5 下 {} 个，换成 F1 为 {} 个，按 2025–26 偏差比单侧放大为 {} 个（双侧对照 {} 个），取候选 σ 上界（§2.5）为 {} 个，取 F3 为 {} 个",
               EJ(CALCJ, ["sensitivities", "sigma", "bump"], "raw"), EJ(CALCJ, ["sensitivities", "sigma", "d_ex"], "sf4"),
               E(SENS, {"variant": "base", "ticker": AB}, "n_eligible", "i", "sum"), E(SENS, {"variant": "sigma_F1", "ticker": AB}, "n_eligible", "i", "sum"),
               E(SENS, {"variant": SIGADJ, "ticker": AB}, "n_eligible", "i", "sum"), E(SENS, {"variant": SIGADJ2, "ticker": AB}, "n_eligible", "i", "sum"),
               E(SENS, {"variant": "sigma_sens_hi", "ticker": AB}, "n_eligible", "i", "sum"), E(SENS, {"variant": "sigma_F3", "ticker": AB}, "n_eligible", "i", "sum"))])
    t.add(["V", "扩散方差", "σ_P²·(N − n_ex)/252", Cat("INTC：{}", EJ(CALCJ, ["params", _param_idx("V"), "value"], "raw")), "同 σ_P", "只把非财报交易日计入扩散", "同 σ_P"])
    t.add(["s", "财报跳空尺度", Cat("s² = (n·s_own² + k·s_pool²)/(n + k)，k = {}", ET(SPEC, "k = 8", "8", ["s² = (n·s_own² + k·s_pool²)/(n + k)"])),
           _rng(INP, all14, "jump_scale_s", "f3"), "s 越大，跨财报合约的赔付越大",
           "本股事件少时向同业收缩；时点一致检验中 k = 8 优于纯本股与纯同业（§3.2）",
           Cat("{}：{} 美元/股；{}：{} 美元/股", EJ(CALCJ, ["sensitivities", "J", "bump"], "raw"), EJ(CALCJ, ["sensitivities", "J", "d_ex"], "sf4"),
               EJ(CALCJ, ["sensitivities", "cross", "bump"], "raw"), EJ(CALCJ, ["sensitivities", "cross", "d_ex"], "sf4"))])
    t.add(["U", "跳空形状（标准化样本）", Cat("本股事件 ≥ {} 次的名字，每个事件按本股均值、sd 标准化后合并", ET(SPEC, "本股事件 ≥ 12 次", "12")),
           Cat("{} 只、{} 次", E("research/cc14/jumps/shape_sample.csv", {}, "ticker", "i", "nunique"),
               E("research/cc14/jumps/shape_sample.csv", {}, "ticker", "i", "count")),
           "形状的厚尾只影响深虚值合约", "名字之间形状相近，差别主要在尺度（§3.2）",
           Cat("换成本股经验分布（可算的 A、B 层 {} 只）：这几只由 {} 个变为 {} 个；选约状态改变 {} 只，所选合约改变 {} 只",
               E(SENS, {"variant": "jumps_own", "ticker": AB}, "ticker", "i", "count"),
               E(SENS, {"variant": "base", "ticker": list(load_csv(SENS)[(load_csv(SENS).variant == "jumps_own") & load_csv(SENS).ticker.isin(AB)].ticker)}, "n_eligible", "i", "sum"),
               E(SENS, {"variant": "jumps_own", "ticker": AB}, "n_eligible", "i", "sum"),
               E(SENS, {"variant": "jumps_own", "ticker": AB, "status_changed_vs_base": True}, "ticker", "i", "count"),
               E(SENS, {"variant": "jumps_own", "ticker": AB, "contract_changed_vs_base": True}, "ticker", "i", "count"))])
    t.add(["c_J", "跳空归一项", "c_J = ln E[e^J]，使 E[e^J] = 1", _rng(INP, all14, "jump_c_J", "f4"), "无方向", "漂移全部由 μ 承担，跳空只带来波动", "无"])
    t.add(["ξ", "模型 B 的标准化收益样本", "十四只加同业池的非财报日收益，去均值、按 σ_P 标准化；名字等权",
           Cat("{} 日窗口 {} 个观测、{} 只", E("research/cc14/vol/xi_summary.csv", {"h": 20, "scope": "POOLED", "variant": "xi", "weighting": "name_equal"}, "h", "i"), E("research/cc14/vol/xi_summary.csv", {"h": 20, "scope": "POOLED", "variant": "xi", "weighting": "name_equal"}, "n_obs", "i"),
               E("research/cc14/vol/xi_summary.csv", {"h": 20, "scope": "POOLED", "variant": "xi", "weighting": "name_equal"}, "n_names", "i")),
           "ξ 尾部越厚，模型 B 的赔付越大", "保留真实收益的厚尾，作稳健性检查与压力分位",
           Cat("要求模型 B 也更划算时，由 {} 个变为 {} 个；A、B 层 {} 只中选约状态改变 {} 只，所选合约改变 {} 只",
               E(SENS, {"variant": "base", "ticker": AB}, "n_eligible", "i", "sum"), E(SENS, {"variant": "require_B", "ticker": AB}, "n_eligible", "i", "sum"),
               E(SENS, {"variant": "require_B", "ticker": AB}, "ticker", "i", "count"),
               E(SENS, {"variant": "require_B", "ticker": AB, "status_changed_vs_base": True}, "ticker", "i", "count"),
               E(SENS, {"variant": "require_B", "ticker": AB, "contract_changed_vs_base": True}, "ticker", "i", "count"))])
    t.add(["δ", "“更划算”的门槛（占 S）", "回测校准：事后漂移 ĝ 下 E[X|ĝ] > 0 的候选，mean(预测 − 实现)，截到 ≥ 0；是平均值，不是最坏值",
           Cat("{}（未截断 {}，CI {} 到 {}）", E(CALU, {"item": "delta", "chosen": True}, "value", "p2"), E(CALU, {"item": "delta", "chosen": True}, "raw", "sp2"),
               E(CALU, {"item": "delta", "chosen": True}, "lo", "sp2"), E(CALU, {"item": "delta", "chosen": True}, "hi", "sp2")),
           "δ 越大越难判为“更划算”", "扣掉 ĝ 之外的平均预测误差（σ_P、J 与抽样）；不覆盖决策时漂移造成的高估（§2.10）",
           Cat("δ 取 CI 上界时由 {} 个变为 {} 个；δ 取持仓组值 {} 时改为不卖的：{}；δ 取 CI 上界时改为不卖的：{}",
               E(SENS, {"variant": "base", "ticker": AB}, "n_eligible", "i", "sum"), E(SENS, {"variant": "delta_hi", "ticker": AB}, "n_eligible", "i", "sum"),
               E(CALU, {"item": "delta_group", "group": "holding"}, "value", "p2"),
               E(SENS, {"variant": "delta_holding", "ticker": AB, "status_changed_vs_base": True}, "ticker", "raw", "list"),
               E(SENS, {"variant": "delta_hi", "ticker": AB, "status_changed_vs_base": True}, "ticker", "raw", "list"))])
    t.add(["φ", "被行权次数的离散因子", "回测中季度被行权次数的方差 ÷ ΣP(1 − P)，不小于 1",
           Cat("{}（CI {} 到 {}）", EJ(CPHI, ["by_sigma", "sel", "phi"], "f2"), EJ(CPHI, ["by_sigma", "sel", "phi_raw_lo"], "f2"), EJ(CPHI, ["by_sigma", "sel", "phi_raw_hi"], "f2")),
           "φ 越大，被行权次数检验越宽松", "同一季度的行权高度相关，按独立计算会过早报警", Cat("F1 口径 φ = {}", EJ(CPHI, ["by_sigma", "F1", "phi"], "f2"))])
    t.add(["R_stress", "压力涨幅（对数）", Cat("max(R_own, R_pool)：本股 {} 年起最大 N 日涨幅；模型 B 在 μ = 0 下的 {} 分位", ET(SPEC, "R_own = 本股 2018 年起最大 N 日对数涨幅", "2018"),
                                          ET(SPEC, "ln(S_T/S) 的 99.5% 分位", "99.5%")),
           Cat("A、B 层终选合约 {} 到 {}；不卖名字的参考合约不计入", E(DEC, FINAL, "stress_R_stress", "f3", "min"),
               E(DEC, FINAL, "stress_R_stress", "f3", "max")),
           "决定每张合约的压力损失，进而决定张数", "漂移是胜负主因，限额按最坏涨幅而不是按期望设", "决定张数（§7）"])
    t.add(["D11", "组合压力限额", "你决定；规格建议默认值", Cat("{} bp = {} 美元", ET(SPEC, "默认建议 25 bp 的 13F 总市值（4,075,888 美元）", "25"),
                                                         ET(SPEC, "默认建议 25 bp 的 13F 总市值（4,075,888 美元）", "4,075,888")),
           "D11 越大，能卖的张数越多，压力损失也越大", "把“最坏情形能亏多少”交给你定", Cat("各名字按覆盖下限所需最多 {} bp", E(DEC, {"tier": ["A", "B"]}, "d11_min_20_bp", "f1", "max"))])
    t.add(["名字预算", "分到每只的压力预算", "D11 × 该名字持仓市值 ÷ A、B 层持仓市值合计",
           Cat("{} 到 {} 美元", E(STL, {"ticker": AB}, "budget_usd", "f0", "min"), E(STL, {"ticker": AB}, "budget_usd", "f0", "max")), "同 D11", "按持仓市值分配，大仓位大预算", "同 D11"])
    t.add(["覆盖", "卖出张数占持股的比例", Cat("默认 {}；四条同时满足可到 {}", ET(SPEC, "默认 20%。同时满足以下四条时可到 30%", "20%"),
                                         ET(SPEC, "默认 20%。同时满足以下四条时可到 30%", "30%")),
           Cat("本期 A、B 层限额内实际 {} 到 {}", E(DEC, {"tier": ["A", "B"], "model_conclusion": {"startswith": "限额下达不到"}}, "coverage_pct", "q1", "min"),
               E(DEC, {"tier": ["A", "B"], "model_conclusion": {"startswith": "限额下达不到"}}, "coverage_pct", "q1", "max")),
           "覆盖只放大金额，不改变每股结论", Cat("你的决定：每只 {}", ET(CLAUDE, "每只覆盖 20–30%；期限 1–2 个月", "20–30%")), "见 D11 行"])
    t.add(["过滤", "可成交性过滤", Cat("bid ≥ {}；价差 ≤ {}；OI > 0；张数 ≤ 容量", ET(SPEC, "bid ≥ 0.05；价差 ≤ 15%；OI > 0", "0.05", ["过滤"]),
                                       ET(SPEC, "bid ≥ 0.05；价差 ≤ 15%；OI > 0", "15%", ["过滤"])),
           Cat("十四只 {} 张候选中通过 {} 张", E(DEC, {"row_type": "name"}, "n_candidates", "i", "sum"), E(DEC, {"row_type": "name"}, "n_pass_filters", "i", "sum")),
           "过滤只决定能不能卖，不改变每股 E[X]", "报价太薄的合约成交价无法保证", "见决策卡"])
    t.add(["容量", "能卖的张数上限", Cat("min({} × OI，{} × 成交量，{} 个交易日分批量)", ET(SPEC, "min(20%·OI, 3 × 当日成交量, 5 个交易日分批可完成量)", "20%"),
                                       ET(SPEC, "min(20%·OI, 3 × 当日成交量, 5 个交易日分批可完成量)", "3"), ET(SPEC, "min(20%·OI, 3 × 当日成交量, 5 个交易日分批可完成量)", "5")),
           "逐张见决策卡", "容量不足时即使提高 D11 也做不到覆盖下限", "避免成为该合约的主要卖方", "见决策卡"])
    t.add(["h（回差）", "持仓期买回的回差", Cat("max({} 个最小变动价位，{} × 入场价差)", ET(SPEC, "h = max(2 个最小变动价位, 0.25 × 入场价差)", "2"),
                                           ET(SPEC, "h = max(2 个最小变动价位, 0.25 × 入场价差)", "0.25")),
           Cat("INTC 终选：{} 美元/股", EJ(CALCJ, ["bmax", "h_hysteresis"], "f4")), "回差越大，买回越少", "防止在阈值附近反复买卖", "无"])
    t.add(["κ", "次日开盘买回的开盘跳空修正", "本股 2018 年起 ln(O_t/C_{t−1}) 的 ln E[e^ε]", _rng(INP, all14, "kappa_open", "f5"),
           "只影响 R1-open 口径的 E[X]", "被行权后若次日开盘才买回，要承担隔夜跳空", "逐名见决策卡"])
    fs = {"set": "final_split", "scope": "portfolio"}
    t.add(["压力分位与历史门槛", "R_pool 的分位；本股历史够不够长", Cat("R_pool 取模型 B 在 μ = 0 下的 {} 分位；本股历史不足 {} 个交易日时加标注", ET(SPEC, "ln(S_T/S) 的 99.5% 分位", "99.5%"),
                                                            ET(SPEC, "本股历史不足 756 个交易日", "756")),
           Cat("历史不足的：{}", E(INP, {"hist_short": True}, "ticker", "raw", "list")), "分位越高，R_pool 越大，张数越少",
           "只取两者中较大的，本股出现过的更大涨幅不丢；历史短时 R_own 不可靠", "本期 A、B 层终选合约的 R_stress 全部来自 R_own（逐名见决策卡）"])
    t.add(["组合压力窗口", "组合压力用的篮子窗口", Cat("2018 年起篮子涨幅最大的 {} 个交易日", ET(SPEC, "取 2018 年起篮子涨幅最大的 42 个交易日窗口", "42")),
           Cat("{} 到 {}", E(PSTR, fs, "window_start", "date"), E(PSTR, fs, "window_end", "date")),
           "窗口长于合约期限时，组合损失会超过各名字预算之和", "规格规定；不随合约期限变（§9 第 14 项）",
           Cat("按规格 {} bp，期限匹配 {} bp（§0.1 第 6 项）", E(PSTR, fs, "loss_bp", "f2"), ED(dv("hstress", set="final_split", out="loss_bp"), "f2"))])
    t.add(["现价有效范围", "底价表覆盖的现价范围，超出即放弃", Cat("决策日现价 ±{}", ET(SPEC, "实时 S 超出底价表 ±6% 时，当天不下单", "6%")),
           "逐名见表 0.1", "只决定当天下不下单", "底价表之外，冻结的参数已不可靠", "无"])
    t.add(["分批与拆分", "每日张数上限与拆分规则", Cat("每日张数 ≤ max({}, 前一日成交量 × {})；超过时拆到至多 {} 个行权价，单一行权价不超过 {}",
                                                ET(SPEC, "每日张数 ≤ max(10, 前一日成交量 × 50%)", "10"), ET(SPEC, "每日张数 ≤ max(10, 前一日成交量 × 50%)", "50%"),
                                                ET(SPEC, "同一名字最多 3 个行权价", "3"), ET(SPEC, "单一行权价不超过总张数的 60%", "60%")),
           Cat("须拆分的：{}", E(SPL, {"rule": "user", "split_status": "ok_same_n"}, "ticker", "raw", "list")),
           "拆分让部分张数落在较低行权价上，整单 μ* 取各腿最小", "避免单日成为某一行权价的主要卖方", "逐腿 μ* 见决策卡"])
    okw = {"rule": "user", "status": "ok", "ticker": AB}
    t.add(["覆盖提高到上限的条件", "从覆盖下限提高到上限须同时满足的四条", "模型 B 也更划算；有 μ4 且 μ* > μ4；按该覆盖的压力 ≤ 预算；容量允许（§4.5）",
           Cat("本期满足的：{}", E(SEL, okw, "ticker", "raw", "list")) if mask(load_csv(SEL), okw).any() else "本期 A、B 层没有“卖”的名字，不适用",
           "只放大金额", "只有在模型对漂移压力情景也不吃亏时才多卖", "无"])
    t.add(["停止规则", "暂停卖出的条件", Cat("组合：滚动 {} 个月已实现 ΣX < −D11 × 13F 总市值；单名：滚动 {} 个月 < −名字预算；模型：|z| > {} 且笔数 ≥ {}",
                                     ET(SPEC, "滚动 12 个月 Σ已实现 < −D11 × 13F 总市值", "12"), ET(SPEC, "该名字滚动 12 个月 Σ已实现 < −其预算", "12"),
                                     ET(SPEC, "|z| > 1.96 且笔数 ≥ 20", "1.96"), ET(SPEC, "|z| > 1.96 且笔数 ≥ 20", "20")),
           "见 §7.2", "触发后暂停，不自动恢复", "把亏损上限落到美元；z 检验防止 σ_P、J 长期偏离", Cat("回测中持仓组 z = {}，已触发（§2.10）", EJ(CPHI, ["by_sigma", "sel", "z_phi"], "sf2"))])
    t.add(["13F 总市值", "bp 的分母", "Himension Capital (Singapore) 的 13F（季末 2026-06-30）申报总市值", Cat("{} 美元", ET(SPEC, "13F 总市值 1,630,355,272 美元", "1,630,355,272")),
           "所有 bp 都按它折算", "研究权重的来源（你的决定）；执行时张数一律按 IB 实时持仓（闸门 G1）", "无"])
    t.add(["分层门槛", "决定每只出多详细的方案", Cat("A 层 ≥ {} bp；B 层 {} 到 {} bp；按覆盖下限年化毛权利金 < {} bp 的归 C 层", ET(SPEC, "A 层（≥ 100 bp）", "100"),
                                             ET(SPEC, "B 层（10–100 bp）", "10"), ET(SPEC, "A 层（≥ 100 bp）", "100"), ET(SPEC, "年化毛权利金（按 bid）< 1 bp", "1", ["C 层"])),
           Cat("C 层：{}", E(INP, {"tier": "C"}, "ticker", "raw", "list")), "C 层结论固定为“规模不足，不建议执行”",
           "研究精力按基金层面的利害分配", Cat("C 层按覆盖下限年化毛权利金最多 {} bp", E(INP, {"tier": "C"}, "prem20_ann_bp", "f2", "max"))])
    return t


def t_names():
    t = Table("表 2.3", "逐名输入（决策日的值；σ 为年化，s 为两日跳空的标准差；层 = 按 13F 持仓的分层，无持仓 = 13F 中没有这只）",
              ["名字", "层", "持仓 bp", "S", "β 原始 → 截断", "μ1", "μ2（见注）", "μ4", "σ_P h21 / h42", "F1 h21", "IV30 剔除财报", "跳空尺度 s（本股事件数）", "下一次财报",
               "2025–26 偏差比 h21 / h42", "决策卡合约所用：期限，偏差比，单侧放大后 σ"])
    order = list(load_csv(INP).sort_values("bp_13f", ascending=False).ticker)
    for tk in order:
        w = {"ticker": tk}
        g = lambda col, f: E(INP, w, col, f)
        r = load_csv(INP).set_index("ticker").loc[tk]
        mu2 = g("mu2_T56", "p1") if isnum(r.mu2_T56) else None
        mu4 = g("mu4", "p0") if isnum(r.mu4) else "样本不足"
        bias = Cat("{} / {}", g("bias_P_h21_P3", "f2"), g("bias_P_h42_P3", "f2")) if isnum(r.bias_P_h21_P3) else "无"
        dr = dec_rows().set_index("ticker").loc[tk]
        if isinstance(dr.contract, str) and isnum(r.bias_P_h21_P3):
            hk = _hkey(_cand(tk, dr.contract))
            used = Cat(hk + "，{}，{}", g(f"bias_P_{hk}_P3", "f2"), g(f"{SIGADJ}_{hk}", "f3"))
        elif isinstance(dr.contract, str):
            used = "没有偏差比"
        else:
            used = "无合约"
        earn = Cat("{}（{}）", g("next_earn_d", "date"), g("next_earn_confirmed", "conf"))
        t.add([tk, g("tier", "tier"), g("bp_13f", "f1"), g("S", "f2"), Cat("{} → {}", g("beta_raw", "f2"), g("beta_clipped", "f2")),
               g("mu1", "p1"), mu2 if mu2 is not None else "不适用", mu4, Cat("{} / {}", g("sigma_P_h21", "f3"), g("sigma_P_h42", "f3")),
               g("sigma_F1_h21", "f3"), g("iv30_ex", "f3"), Cat("{}（{}）", g("jump_scale_s", "f3"), g("jump_n_own", "i")), earn, bias, used])
    return t


def t_mu():
    t = Table("表 2.1", "五个漂移情景（年化，算术总收益）", ["情景", "定义", "用在哪里", "当前取值"])
    all14 = {"ticker": ALL14}
    over = {"user_valuation": "高估"}
    t.add(["μ0", "= r", "没有超额收益观点的下限", E(INP, {"ticker": ALL14[0]}, "mu0", "p2")])
    t.add(["μ1", "r + β·市场风险溢价", "“不高估”基准；无估值名字的决策基准", _rng(INP, all14, "mu1", "p1")])
    t.add(["μ2", Cat("μ1 减去估值回归的期内平均速度（g = {}，半衰期 {} 年：高估的一半在一年内消失）", ET(SPEC, "g = 15%，H = 1 年", "15%"), ET(SPEC, "g = 15%，H = 1 年", "1", ["估值回归"])),
           "你判定高估的四只的决策基准", _rng_t56(over, "mu2_T56")])
    t.add(["μ3", Cat("同 μ2，半衰期 {}（高估的一半在两个月内消失）", ET(SPEC, "H = 2/12 年", "2 个月", ["μ3(T)"])), "强观点对照", _rng_t56(over, "mu3_T56")])
    t.add(["μ4", "过去一年动量（算术化）", "压力情景：涨势延续", _rng(INP, {"mu4_status": "ok"}, "mu4", "p0")])
    return t



def sec3():
    """§3 证据：行内数字。"""
    # 历史赔付
    C("hm.n", HMKT, {}, "ticker", "i", "count")
    C("hm.dn.pos", HMKT, {"edge_basis_dn": {"gt": 0}}, "ticker", "i", "count")
    C("hm.dn.cipos", HMKT, {"edge_basis_dn_ci_lo": {"gt": 0}}, "ticker", "i", "count")
    C("hm.dn.cineg", HMKT, {"edge_basis_dn_ci_hi": {"lt": 0}}, "ticker", "i", "count")
    C("hm.own.n", HMKT, {"basis": "本名"}, "ticker", "i", "count")
    C("hm.own.dnpos", HMKT, {"basis": "本名", "edge_basis_dn": {"gt": 0}}, "ticker", "i", "count")
    C("hm.own.rawpos", HMKT, {"basis": "本名", "edge_basis_raw": {"gt": 0}}, "ticker", "i", "count")
    C("hm.own.flip", HMKT, {"basis": "本名", "edge_basis_dn": {"gt": 0}, "edge_basis_raw": {"le": 0}}, "ticker", "i", "count")
    # 回测
    C("bt.a.fund", BTP, {"strategy": "M-μ1[sel]", "group": "A层", "period": "all"}, "fund_bp_per_year_sum", "sf1")
    C("bt.a.fund.lo", BTP, {"strategy": "M-μ1[sel]", "group": "A层", "period": "all"}, "fund_bp_sum_lo", "sf1")
    C("bt.a.fund.hi", BTP, {"strategy": "M-μ1[sel]", "group": "A层", "period": "all"}, "fund_bp_sum_hi", "sf1")
    C("bt.a.fund.ex", BTP, {"strategy": "M-μ1[sel]", "group": "A层", "period": "ex2526"}, "fund_bp_per_year_sum", "sf1")
    C("bt.a.names", BTP, {"strategy": "M-μ1[sel]", "group": "A层", "period": "all"}, "names", "raw")
    C("bt.c.names", BTP, {"strategy": "M-μ1[sel]", "group": "对照组", "period": "all"}, "names", "raw")
    C("bt.c.all", BTP, {"strategy": "M-μ1[sel]", "group": "对照组", "period": "all"}, "ann_excess", "sp2")
    C("bt.c.ex", BTP, {"strategy": "M-μ1[sel]", "group": "对照组", "period": "ex2526"}, "ann_excess", "sp2")
    # 校准：样本
    C("cal.n.hold", CSUM, {"sigma": "sel", "mu": "mu1", "level": "group", "who": "holding", "period": "all", "subset": "all"}, "n_cand", "i")
    C("cal.n.pool", CSUM, {"sigma": "sel", "mu": "mu1", "level": "group", "who": "pooled", "period": "all", "subset": "all"}, "n_cand", "i")
    C("cal.neff.pool", CSUM, {"sigma": "sel", "mu": "mu1", "level": "group", "who": "pooled", "period": "all", "subset": "all"}, "n_eff", "i")
    C("cal.nq.pool", CSUM, {"sigma": "sel", "mu": "mu1", "level": "group", "who": "pooled", "period": "all", "subset": "all"}, "n_quarters", "i")
    J("cal.rel.sel", CDLT, ["better_calibrated_sigma", "comparisons", _cmp_idx("ghat", "rel"), "sel"], "f6")
    J("cal.rel.f1", CDLT, ["better_calibrated_sigma", "comparisons", _cmp_idx("ghat", "rel"), "F1"], "f6")
    J("cal.rel.verdict", CDLT, ["better_calibrated_sigma", "comparisons", _cmp_idx("ghat", "rel"), "verdict"], "raw")
    J("phi.z.all", CPHI, ["by_sigma", "sel", "z_phi"], "sf2")


# ============================================================== 按虚值程度的校准（远虚值证据，§0.3 发现四、§3.5）
MNY = "research/cc14/backtest/calibration/moneyness.csv"
MFAV = "research/cc14/backtest/calibration/moneyness_favourable.csv"
MPICK = "research/cc14/backtest/calibration/moneyness_picks.csv"
TRADES = "data/cc14/backtest/trades.parquet"
GRP_LABEL = {"pooled": "合并组", "holding": "持仓组"}
PER_LABEL = {"all": "全期", "ex2526": "剔除 2025–26"}


def mw(b, grp="pooled", per="all", mu="ghat", dim="moneyness"):
    return {"dim": dim, "subset": "all", "sigma": "sel", "mu": mu, "group": grp, "period": per, "bucket": str(b)}


def fw(b, grp="holding", per="all"):
    return {"selection": "fav_mu1", "mu": "mu1", "sigma": "sel", "group": grp, "period": per, "bucket": str(b)}


def pick_where():
    return {"ticker": fin_names(), "rules": {"contains": "user"}}


def _ci_contains0(file, where, lo, hi):
    return float(csv_value(file, where, lo)) <= 0 <= float(csv_value(file, where, hi))


def sec_mny():
    """远虚值证据的行内数字（§0.2、§0.3 发现四、§3.5、术语）。"""
    C("mny.b3", MNY, mw(3), "bucket_label", "raw")
    C("mny.b4", MNY, mw(4), "bucket_label", "raw")
    if str(val(MNY, mw(4), "bucket_label")) != "[25%, ∞)" or str(val(MNY, mw(3), "bucket_label")) != "[15%, 25%)":
        raise SystemExit("moneyness.csv 的桶边界已变：须同步 trades_stat 的 x 与文字")
    C("mny.panel.max", MNY, mw(4), "mny_max", "p1")
    pw_ = pick_where()
    if int(csv_value(MPICK, pw_, "ticker", "count")) != len(fin_names()):
        raise SystemExit("moneyness_picks.csv 与本期终选合约不一致")
    C("mny.pick.min", MPICK, pw_, "moneyness", "p1", "min")
    C("mny.pick.max", MPICK, pw_, "moneyness", "p1", "max")
    # 本期所选合约的 IV/σ_P：按整单口径覆盖每一条下单腿（拆分名字含全部拆分腿），不只是 moneyness_picks.csv 的所选行权价
    orders = {t: fin_contracts(t) for t in fin_names()}
    D("mny.pick.ivr.min", dv("order_stat", legs=orders, out="iv_over_sigma", agg="min"), "f2")
    D("mny.pick.ivr.max", dv("order_stat", legs=orders, out="iv_over_sigma", agg="max"), "f2")
    C("mny.beyond", MPICK, {**pw_, "bt_n_pooled": 0}, "ticker", "raw", "list")
    C("mny.beyond.n", MPICK, {**pw_, "bt_n_pooled": 0}, "ticker", "i", "count")
    C("mny.pick.n", MPICK, pw_, "ticker", "i", "count")
    tw = {"strategy": "M-μ1[sel]", "role": ["A层", "校准样本"], "excluded": False}
    D("mny.tr.med", dv("trades_stat", file=TRADES, where=tw, col="moneyness", stat="median"), "p1")
    D("mny.tr.ge25", dv("trades_stat", file=TRADES, where=tw, col="moneyness", stat="share_ge", x=0.25), "p1")
    D("mny.tr.n", dv("trades_stat", file=TRADES, where=tw, col="moneyness", stat="count"), "i")
    D("mny.tr.noff", dv("trades_stat", file=TRADES, where=tw, col="moneyness", stat="n_offsets"), "i")
    D("mny.tr.nper", dv("trades_stat", file=TRADES, where=tw, col="moneyness", stat="per_offset"), "f0")
    D("mny.tr.nuniq", dv("trades_stat", file=TRADES, where=tw, col="moneyness", stat="n_unique"), "i")
    for grp in ["pooled", "holding"]:
        for b in [3, 4]:
            w = mw(b, grp)
            k = f"mny.{grp}.{b}"
            C(k + ".n", MNY, w, "n_cand", "i")
            C(k + ".na", MNY, w, "n_eff_assigned", "i")
            for col in ["bias", "bias_lo", "bias_hi"]:
                C(f"{k}.{col}", MNY, w, col, "sp2")
            if not _ci_contains0(MNY, w, "bias_lo", "bias_hi"):
                raise SystemExit(f"发现四：{grp} 桶 {b} 的 ĝ 下偏差已显著，须改写“不显著”")
    for b in [3, 4]:
        w = fw(b)
        k = f"fav.h{b}"
        C(k + ".n", MFAV, w, "n_cand", "i")
        C(k + ".pred", MFAV, w, "mean_pred", "sp2")
        for col in ["mean_real", "mean_real_lo", "mean_real_hi", "gap", "gap_lo", "gap_hi", "drift_part", "drift_part_lo", "drift_part_hi"]:
            C(f"{k}.{col}", MFAV, w, col, "sp2")
        K(k + ".gap.ci0", "ci0", cs(MFAV, w, "gap_lo"), cs(MFAV, w, "gap_hi"), "ci0")
        K(k + ".real.ci0", "ci0", cs(MFAV, w, "mean_real_lo"), cs(MFAV, w, "mean_real_hi"), "ci0")
        K(k + ".dr.ci0", "ci0", cs(MFAV, w, "drift_part_lo"), cs(MFAV, w, "drift_part_hi"), "ci0")
    wx = fw(4, per="ex2526")
    for col in ["mean_real", "mean_real_lo", "mean_real_hi"]:
        C(f"fav.h4x.{col}", MFAV, wx, col, "sp2")
    C("fav.h4x.na", MFAV, wx, "n_eff_assigned", "i")
    if str(val(MFAV, wx, "thin")) != "True":
        raise SystemExit("发现四：剔除 2025–26 的远虚值档已不再样本太薄，须改写")
    # 市场 call 偏度对平坦 σ_P：远虚值内按 IV/σ_P 分档（合并组、ĝ）
    C("pe.ivk", PRIOR, {"ticker": "INTC", "locator": "research/STRATEGY_CC_OVERVALUED.md:42"}, "conclusion", "cn")
    for b in [0, 2, "diff"]:
        C(f"ivr.b{b}", MNY, mw(b, dim="ivr"), "bucket_label", "raw")
    for key, w in [("ivr.p2", mw(2, dim="ivr")), ("ivr.pd", mw("diff", dim="ivr")), ("ivr.pdx", mw("diff", per="ex2526", dim="ivr"))]:
        for col in ["bias", "bias_lo", "bias_hi"]:
            C(f"{key}.{col}", MNY, w, col, "sp2")
        K(key + ".ci0", "ci0", cs(MNY, w, "bias_lo"), cs(MNY, w, "bias_hi"), "ci0")
        C(key + ".thin", MNY, w, "thin", "yn")
    C("ivr.p2.n", MNY, mw(2, dim="ivr"), "n_cand", "i")
    # 文字判断的守卫：结论变了就报错，逼迫改写
    if not (_ci_contains0(MNY, mw(2, dim="ivr"), "bias_lo", "bias_hi") and _ci_contains0(MNY, mw("diff", dim="ivr"), "bias_lo", "bias_hi")
            and float(val(MNY, mw("diff", per="ex2526", dim="ivr"), "bias_lo")) > 0):
        raise SystemExit("§3.5：IV/σ_P 分档的显著性已变，须改写“弱证据”的结论")
    for grp in ["pooled", "holding"]:
        for b in [3, 4]:
            w = fw(b, grp)
            if not (float(val(MFAV, w, "mean_real")) < 0 < float(val(MFAV, w, "gap")) and float(val(MFAV, w, "drift_part_lo")) > 0
                    and _ci_contains0(MFAV, w, "non_drift_part_lo", "non_drift_part_hi") and _ci_contains0(MFAV, fw(b, grp, "ex2526"), "gap_lo", "gap_hi")):
                raise SystemExit(f"§3.5：{grp} 桶 {b} 的“更划算”候选结论已变，须改写")
    for b in [3, 4]:
        w = mw(b, "holding", "ex2526")
        k = f"mny.holdx.{b}"
        for col in ["bias", "bias_lo", "bias_hi"]:
            C(f"{k}.{col}", MNY, w, col, "sp2")
        K(k + ".ci0", "ci0", cs(MNY, w, "bias_lo"), cs(MNY, w, "bias_hi"), "ci0")
        C(k + ".thin", MNY, w, "thin", "yn")
        if not float(val(MNY, w, "bias_hi")) < 0:
            raise SystemExit("§3.5：剔除 2025–26 的持仓组远虚值偏差已不再显著为负，须改写")
    C("ivr.p2.na", MNY, mw(2, dim="ivr"), "n_eff_assigned", "i")


def _raw(file, where, col):
    """唯一一行的原值（可以为空），只用于决定写法。"""
    df = load_csv(file)
    sub = df[mask(df, where)]
    if len(sub) != 1:
        raise KeyError(f"{file} {where}：匹配 {len(sub)} 行")
    return sub.iloc[0][col]


def t_mny():
    t = Table("表 3.11", "按虚值程度的校准（F5，全部窗口；K/S − 1 按决策日收盘价分档；偏差 = 预测 E[X]/S − 实现 X/S，> 0 即模型高估卖方超额；"
              "μ = ĝ 为事后诊断，只检验 σ_P 与 J 的定价；样本太薄 = 不报 CI、被行权过的 (名字, 到期) 太少或 CI 半宽不小于权利金，按上游报告的预先规则）",
              ["组、分段、虚值档", "候选数", "被行权过的 (名字, 到期)", "平均 K/S − 1", "平均市场 delta", "IV/σ_P 中位", "权利金 bid/S", "ĝ 下偏差（CI）", "判定", "样本太薄"])
    rows = [(g, "all", b) for g in ["pooled", "holding"] for b in range(5)] + [(g, "ex2526", b) for g in ["pooled", "holding"] for b in [3, 4]]
    for grp, per, b in rows:
        w = mw(b, grp, per)
        ci = lambda col, f: Cat("{}（{} 到 {}）", E(MNY, w, col, f), E(MNY, w, f"{col}_lo", f), E(MNY, w, f"{col}_hi", f)) if isnum(_raw(MNY, w, f"{col}_lo")) \
            else Cat("{}（不报 CI）", E(MNY, w, col, f))
        t.add([Cat(f"{GRP_LABEL[grp]}，{PER_LABEL[per]}，{{}}", E(MNY, w, "bucket_label", "raw")), E(MNY, w, "n_cand", "i"), E(MNY, w, "n_eff_assigned", "i"),
               E(MNY, w, "mny_mean", "p1"), E(MNY, w, "delta_mean", "f2"), E(MNY, w, "iv_over_sigma_median", "f2"), E(MNY, w, "mean_bid_pct", "p2"),
               ci("bias", "sp2"), E(MNY, w, "verdict", "raw"), E(MNY, w, "thin", "yn")])
    return t


def t_mny_fav():
    t = Table("表 3.12", "用决策时可得的 μ1 判为“更划算”（E[X|μ1]/S > δ）的候选，按虚值程度（F5；X 占 S；预测 − 实现 > 0 即判定偏乐观；"
              "漂移部分 = 用 μ1 代替事后漂移 ĝ 造成的差，非漂移部分对应 σ_P 与 J 的定价；边缘 = CI 端点贴近 0，是否显著随抽样种子变化）",
              ["组、分段、虚值档", "候选数（占该档）", "被行权过的 (名字, 到期)", "预测平均", "实现平均（CI）", "预测 − 实现（CI）", "其中漂移（CI）", "其中非漂移（CI）",
               "边缘：实现 / 差", "样本太薄"])
    rows = [(g, "all", b) for g in ["pooled", "holding"] for b in [3, 4, "all"]] + [(g, "ex2526", b) for g in ["pooled", "holding"] for b in [3, 4]]
    for grp, per, b in rows:
        w = fw(b, grp, per)
        ci = lambda col: Cat("{}（{} 到 {}）", E(MFAV, w, col, "sp2"), E(MFAV, w, f"{col}_lo", "sp2"), E(MFAV, w, f"{col}_hi", "sp2")) if isnum(_raw(MFAV, w, f"{col}_lo")) \
            else Cat("{}（不报 CI）", E(MFAV, w, col, "sp2"))
        t.add([Cat(f"{GRP_LABEL[grp]}，{PER_LABEL[per]}，{{}}", E(MFAV, w, "bucket_label", "raw")),
               Cat("{}（{}）", E(MFAV, w, "n_cand", "i"), E(MFAV, w, "share_of_bucket", "p1")), E(MFAV, w, "n_eff_assigned", "i"),
               E(MFAV, w, "mean_pred", "sp2"), ci("mean_real"), ci("gap"), ci("drift_part"), ci("non_drift_part"),
               Cat("{} / {}", E(MFAV, w, "mean_real_mc", "yn"), E(MFAV, w, "gap_mc", "yn")), E(MFAV, w, "thin", "yn")])
    return t


def t_ivr():
    t = Table("表 3.13", "远虚值两档（表 3.11 最后两档）合并后按市场 IV / σ_P 分档：市场比模型贵得越多，模型是否越高估 E[X]（F5，μ = ĝ，全部窗口；"
              "差 = 高档偏差 − 低档偏差，同一批季度块配对抽样；任一端样本太薄则差也记样本太薄）",
              ["组、分段、IV/σ_P 档", "候选数", "被行权过的 (名字, 到期)", "IV/σ_P 中位", "ĝ 下偏差（CI）", "判定", "样本太薄"])
    rows = [(g, per, b) for g in ["pooled", "holding"] for per in ["all", "ex2526"] for b in [0, 1, 2, "diff"]]
    for grp, per, b in rows:
        w = mw(b, grp, per, dim="ivr")
        ci = Cat("{}（{} 到 {}）", E(MNY, w, "bias", "sp2"), E(MNY, w, "bias_lo", "sp2"), E(MNY, w, "bias_hi", "sp2")) if isnum(_raw(MNY, w, "bias_lo")) \
            else Cat("{}（不报 CI）", E(MNY, w, "bias", "sp2"))
        med = E(MNY, w, "iv_over_sigma_median", "f2") if isnum(_raw(MNY, w, "iv_over_sigma_median")) else "不适用"
        t.add([Cat(f"{GRP_LABEL[grp]}，{PER_LABEL[per]}，{{}}", E(MNY, w, "bucket_label", "raw")), E(MNY, w, "n_cand", "i"), E(MNY, w, "n_eff_assigned", "i"),
               med, ci, E(MNY, w, "verdict", "raw"), E(MNY, w, "thin", "yn")])
    return t


def t_picks():
    t = Table("表 3.10", "本期所选合约的虚值程度与回测覆盖（“回测中至少同样虚值”= 回测面板里 K/S − 1 不小于该合约的候选，合并组）",
              ["名字", "合约", "K/S − 1", "市场 delta", "市场 IV / σ_P", "跨财报", "预测 E[X]/S（μ_base）", "回测中至少同样虚值：候选 / (名字, 到期) / 被行权过的"])
    pk = load_csv(MPICK)
    for tk in fin_names():
        w = {"ticker": tk, "rules": {"contains": "user"}}
        t.add([tk, E(MPICK, w, "contract", "raw"), E(MPICK, w, "moneyness", "p1"), E(MPICK, w, "delta", "f2"), E(MPICK, w, "iv_over_sigma", "f2"),
               E(MPICK, w, "cross", "yn"), E(MPICK, w, "ex_pct_base", "sp2"),
               Cat("{} / {} / {}", E(MPICK, w, "bt_n_pooled", "i"), E(MPICK, w, "bt_eff_pooled", "i"), E(MPICK, w, "bt_eff_assigned_pooled", "i"))])
    return t


def _cmp_idx(mu, metric):
    for i, c in enumerate(load_json(CDLT)["better_calibrated_sigma"]["comparisons"]):
        if c["mu"] == mu and c["metric"] == metric:
            return i
    raise SystemExit(f"delta.json 没有比较 {mu} {metric}")


def t_vol():
    t = Table("表 3.1", "σ 预测方法比较（h21，共同样本，观测等权；偏差比 > 1 表示预测偏低）",
              ["方法", "QLIKE（修订后）", "名次", "偏差比（修订前）", "偏差比（修订后）"])
    df = load_csv(VSMR)
    df = df[(df.h == 21) & (df["sample"] == "common") & (df.weighting == "obs")].sort_values("rank_after")
    for m in df.method:
        w = {"h": 21, "sample": "common", "weighting": "obs", "method": m}
        t.add([m, E(VSMR, w, "qlike_after", "f4"), E(VSMR, w, "rank_after", "i"), E(VSMR, w, "bias_ratio_before", "f3"), E(VSMR, w, "bias_ratio_after", "f3")])
    return t


def t_bias():
    t = Table("表 3.2", "σ_P（F5）的偏差比 mean(实现方差)/mean(预测方差)，h21，按起点分段（> 1 即预测偏低）；最后一列是按 2025–26 偏差比放大后的 σ："
              "单侧主口径 σ_P × √max(1, 偏差比)（偏差比 < 1 不调低）/ 双侧对照 σ_P × √偏差比",
              ["名字", "起点至 2022", "2023–24", "2025–26", "全期", "F1 全期", "放大后 σ，h21：单侧 / 双侧"])
    order = list(load_csv(INP).sort_values("bp_13f", ascending=False).ticker)
    r0 = load_csv(INP).set_index("ticker")
    for tk in order:
        w = {"ticker": tk}
        c = lambda col, f="f2": E(INP, w, col, f) if isnum(r0.loc[tk, col]) else "无"
        adj = Cat("{} / {}", E(INP, w, f"{SIGADJ}_h21", "f3"), E(INP, w, f"{SIGADJ2}_h21", "f3")) if isnum(r0.loc[tk, f"{SIGADJ}_h21"]) else "无"
        t.add([tk, c("bias_P_h21_P1"), c("bias_P_h21_P2"), c("bias_P_h21_P3"), c("bias_P_h21_ALL"), c("bias_F1_h21_ALL"), adj])
    return t


def t_jump():
    t = Table("表 3.3", "跳空尺度的时点一致检验（事件前一日预测 s；方差比 ΣJ²/Σs²，= 1 为校准；负对数似然差 > 0 表示候选比 k = 8 差）",
              ["分段", "事件数", "方差比（CI）", "纯本股", "只用同业", "k = 4", "k = 16"])
    labels = {"all": "全期", "P1": "起点至 2022", "P2": "2023–24", "P3": "2025–26", "P23": "2023 起合并"}
    for per in ["all", "P1", "P2", "P3", "P23"]:
        w = {"period": per, "subset": "全部"}
        r = load_csv(JPIT)[lambda d: (d.period == per) & (d.subset == "全部")].iloc[0]
        vr = (Cat("{}（{} 到 {}）", E(JPIT, w, "var_ratio_k8", "f2"), E(JPIT, w, "var_ratio_k8_ci_lo", "f2"), E(JPIT, w, "var_ratio_k8_ci_hi", "f2"))
              if isnum(r.var_ratio_k8_ci_lo) else Cat("{}（季度块不足，不报 CI）", E(JPIT, w, "var_ratio_k8", "f2")))
        t.add([labels[per], E(JPIT, w, "n_events", "i"), vr, E(JPIT, w, "dnll_s_k0_vs_k8", "sf3"), E(JPIT, w, "dnll_s_pool_vs_k8", "sf3"),
               E(JPIT, w, "dnll_s_k4_vs_k8", "sf3"), E(JPIT, w, "dnll_s_k16_vs_k8", "sf3")])
    return t


def t_hist2():
    t = Table("表 3.4", "只用价格的历史赔付（占 S，z = 1 的行权价，不含财报窗口，名字等权；中性 = 各段漂移平移到 μ1 的事后诊断口径；"
              "名字数到漂移部分四列只含全样本季度块数达到下限（见行名）的名字，剔除的名字见“剔除的名字”列，含全部名字的结果见最后一列）",
              ["组、期限、分段", "名字数", "原始赔付", "中性赔付", "漂移部分", "剔除的名字（全样本季度块数不足）", "含全部名字：名字数 / 原始 / 中性"])
    lab = {"HOLD14_8Q": "十四只（块数 ≥ {}）", "CTRL14_8Q": "对照组（块数 ≥ {}）"}
    full = {"HOLD14_8Q": "HOLD14", "CTRL14_8Q": "CTRL14"}
    per = {"P1": "起点至 2022", "P2": "2023–24", "P3": "2025–26", "all": "全期"}
    g = load_csv(HGRID)
    for grp in ["HOLD14_8Q", "CTRL14_8Q"]:
        for h in [21, 42]:
            for p_ in ["P1", "P2", "P3", "all"]:
                base = {"h": h, "strike_type": "z", "strike_param": 1.0, "stratum": "none", "period": p_}
                w, wf = {"ticker": grp, **base}, {"ticker": full[grp], **base}
                sub = g[mask(g, w)]
                ex = sub.excluded_lt8.iloc[0] if len(sub) == 1 else None
                exc = E(HGRID, w, "excluded_lt8", "blocks") if isinstance(ex, str) and ex else "无"
                t.add([Cat(lab[grp] + "，{} 日，" + per[p_], ET(SPEC, "块数 < 8 时不报 CI", "8"), E(HGRID, w, "h", "i")), E(HGRID, w, "n_names", "i"),
                       E(HGRID, w, "raw_mean", "p2"), E(HGRID, w, "dn_mean", "p2"), E(HGRID, w, "drift_part", "p2"), exc,
                       Cat("{} / {} / {}", E(HGRID, wf, "n_names", "i"), E(HGRID, wf, "raw_mean", "p2"), E(HGRID, wf, "dn_mean", "p2"))])
    return t


def t_bt():
    t = Table("表 3.5", "真实 bid 回测：策略层年化超额（覆盖部分，占 S；季度块自助 CI；未检验容量）",
              ["组与策略", "全期（CI）", "起点至 2022", "2023–24", "2025–26", "剔除 2025–26（CI）", "每笔 X̄（全期）", "其中漂移中性 X̄^dn", "其中漂移部分"])
    lab = {"A层": "A 层三只", "持仓组": "持仓组七只", "对照组": "对照组"}
    for grp in ["A层", "持仓组", "对照组"]:
        for st in ["M-μ1[sel]", "U-δ0.20"]:
            w = lambda per: {"strategy": st, "group": grp, "period": per}
            ci = lambda per: Cat("{}（{} 到 {}）", E(BTP, w(per), "ann_excess", "sp2"), E(BTP, w(per), "ann_excess_lo", "sp2"), E(BTP, w(per), "ann_excess_hi", "sp2"))
            ciz = lambda per: Cat("{}（{} 到 {}；{}）", E(BTP, w(per), "ann_excess", "sp2"), E(BTP, w(per), "ann_excess_lo", "sp2"),
                                  E(BTP, w(per), "ann_excess_hi", "sp2"), ci0_entry(BTP, w(per), "ann_excess_lo", "ann_excess_hi"))
            t.add([f"{lab[grp]}，{st}", ci("all"), E(BTP, w("P1"), "ann_excess", "sp2"), E(BTP, w("P2"), "ann_excess", "sp2"),
                   E(BTP, w("P3"), "ann_excess", "sp2"), ciz("ex2526"), E(BTP, w("all"), "mean_x_pct", "sp2"), E(BTP, w("all"), "mean_x_dn_pct", "sp2"),
                   E(BTP, w("all"), "drift_part", "sp2")])
    return t


def ci0_entry(file, where, lo, hi):
    """CI 相对 0 的位置：由 CI 下界、上界现场算出（calc 运算 ci0），写作“CI 不含 0，为正/为负”或“CI 含 0”。"""
    return Entry({"kind": "calc", "op": "ci0", "a": cs(file, where, lo), "b": cs(file, where, hi)}, "ci0")


def _bt_grade_cell(tk):
    return E(BTE, {"ticker": tk}, "bt_grade", "grade")


def t_bt_names():
    t = Table("表 3.6", "逐名回测证据（M-μ1[sel]：用户选约规则、μ1、σ_P，逐名一次一张、持有到期、按 bid 成交；基金 bp/年 = 年化超额 × 覆盖下限 × 持仓 bp）",
              ["名字", "层", "证据等级", "全期年化（CI）", "剔除 2025–26（CI）", "剔除后方向相反", "每相位交易数", "基金 bp/年（CI）", "说明"])
    df = load_csv(BTE).sort_values("bp_13f", ascending=False)
    for tk in df.ticker:
        r = df.set_index("ticker").loc[tk]
        w = {"ticker": tk}
        if not isnum(r.bt_all_ann_excess):
            t.add([tk, E(BTE, w, "tier", "tier"), _bt_grade_cell(tk), "无", "无", "不适用", "无", "无", E(BTE, w, "bt_note", "cn")])
            continue
        def ci(pre, f="sp1", flag=False):
            if isnum(r[f"{pre}_lo"]):
                if flag:
                    return Cat("{}（{} 到 {}；{}）", E(BTE, w, pre, f), E(BTE, w, f"{pre}_lo", f), E(BTE, w, f"{pre}_hi", f),
                               ci0_entry(BTE, w, f"{pre}_lo", f"{pre}_hi"))
                return Cat("{}（{} 到 {}）", E(BTE, w, pre, f), E(BTE, w, f"{pre}_lo", f), E(BTE, w, f"{pre}_hi", f))
            return Cat("{}（不报 CI）", E(BTE, w, pre, f))
        ex = ci("bt_ex2526_ann_excess", flag=True) if isnum(r.bt_ex2526_ann_excess) else "无"
        fund = ((Cat("{}（{} 到 {}）", E(BTE, w, "bt_all_fund_bp_per_year", "sf2"), E(BTE, w, "bt_all_fund_bp_lo", "sf2"), E(BTE, w, "bt_all_fund_bp_hi", "sf2"))
                 if isnum(r.bt_all_fund_bp_lo) else Cat("{}（不报 CI）", E(BTE, w, "bt_all_fund_bp_per_year", "sf2")))
                if isnum(r.bt_all_fund_bp_per_year) else "无")
        note = E(BTE, w, "bt_note", "cn") if isinstance(r.bt_note, str) else (E(BTE, w, "bt_all_sample_flag", "cn") if isinstance(r.bt_all_sample_flag, str) else "无")
        t.add([tk, E(BTE, w, "tier", "tier"), _bt_grade_cell(tk), ci("bt_all_ann_excess"), ex, E(BTE, w, "bt_flip_ex2526", "yn"),
               E(BTE, w, "bt_all_n_trades_per_offset", "f1"), fund, note])
    return t


def t_wording():
    t = Table("表 3.7", "用语核对（规则见 §3 开头；持仓组七只；X̄ 为每笔 X/S 的交易加权均值；“≈0” 表示 |点估计| 太小、不判方向）",
              ["策略与分段", "持仓组 X̄", "X̄^dn", "漂移部分", "对照组 X̄", "可写“期权价格不足以补偿卖方”", "可写“在事后大涨的名字上跑输持有，主要来自漂移部分”"])
    per = {"all": "全期", "ex2526": "剔除 2025–26"}
    for st in ["M-μ1[sel]", "U-δ0.20"]:
        for p_ in ["all", "ex2526"]:
            w = {"strategy": st, "period": p_}
            t.add([f"{st}，{per[p_]}", E(BTW, w, "hold_xbar", "sp2"), E(BTW, w, "hold_xbar_dn", "sp2"), E(BTW, w, "hold_drift_part", "sp2"),
                   E(BTW, w, "ctrl_xbar", "sp2"), E(BTW, w, "may_write_insufficient_compensation_label", "raw"), E(BTW, w, "may_write_drift_sentence_label", "raw")])
    return t


def t_cal():
    t = Table("表 3.8", "E[X] 的校准与排序（σ_P = F5，全期；偏差 = 预测 − 实现，> 0 表示模型高估卖方超额；μ1 可实现，ĝ 为事后诊断）",
              ["组与漂移", "候选数", "偏差（CI）", "戳内斜率（CI）", "戳内最高 − 平均（CI）", "戳间斜率（CI）"])
    lab = {"pooled": "合并组", "holding": "持仓组", "control": "对照组"}
    for who in ["pooled", "holding", "control"]:
        for mu in ["mu1", "ghat"]:
            w = {"sigma": "sel", "mu": mu, "level": "group", "who": who, "period": "all", "subset": "all"}
            c3 = lambda col, f: Cat("{}（{} 到 {}）", E(CSUM, w, col, f), E(CSUM, w, f"{col}_lo", f), E(CSUM, w, f"{col}_hi", f))
            t.add([f"{lab[who]}，{'μ1' if mu == 'mu1' else 'ĝ'}", E(CSUM, w, "n_cand", "i"), c3("bias", "sp2"), c3("within_slope", "f2"),
                   c3("top_minus_mean", "sp2"), c3("between_slope", "f2")])
    return t


def t_pit():
    t = Table("表 3.9", "PIT 检验（μ = ĝ；U-δ0.20 非重叠序列；u 为实现价在模型分布中的分位。均匀时两尾之和应为 20%、sd Φ⁻¹(u) 应为 1、mean Φ⁻¹(u) 应为 0）",
              ["组与窗口", "笔数", "两尾之和 P(u > 0.90) + P(u < 0.10)（CI）", "sd Φ⁻¹(u)（CI）", "mean Φ⁻¹(u)（CI）"])
    lab = {"pooled": "合并组", "holding": "持仓组"}
    sub = {"nocross": "不跨财报（检验 σ_P）", "cross": "跨财报（另含 J）"}
    for who in ["holding", "pooled"]:
        for s_ in ["nocross", "cross"]:
            w = {"sigma": "sel", "sequence": "offset0", "level": "group", "who": who, "subset": s_}
            c3 = lambda col, f: Cat("{}（{} 到 {}）", E(CPIT, w, col, f), E(CPIT, w, f"{col}_lo", f), E(CPIT, w, f"{col}_hi", f))
            t.add([f"{lab[who]}，{sub[s_]}", E(CPIT, w, "n_trades", "i"), c3("p_tail2", "p1"), c3("sd_z", "f3"), c3("mean_z", "sf3")])
    return t



# ============================================================== §5 本期方案
TYPE_LABEL = {"earnings": "财报", "ex_dividend": "除息", "lockup_release": "解禁", "monthly_opex": "月度期权到期", "fomc": "FOMC 声明",
              "dst_end": "美国夏令时结束", "market_holiday": "休市", "early_close": "半日交易",
              "sp500_rebalance_announce": "S&P 500 调整公告", "sp500_rebalance_effective": "S&P 500 调整生效",
              "ndx_reconstitution_announce": "Nasdaq-100 重构公告", "ndx_reconstitution_effective": "Nasdaq-100 重构生效"}
STATUS_LABEL = {"pending": "待决", "ongoing": "进行中", "candidate_by_rule": "按规则可能入选", "not_verified": "未核实"}


def t_summary():
    t = Table("表 5.1", "本期组合汇总（A、B 层，按持仓 bp 降序；E[X] 按“合约 × 张数”折成 13F 总市值的 bp，年化按 365/DTE；须拆分的名字按拆分后的下单腿合计；不卖的行给参考合约，张数按覆盖下限）",
              ["名字", "持仓 bp", "闸门", "本期结论", "合约", "张数 / 覆盖", "E[X|μ_base] 美元 / 年化 bp", "E[X|μ4] 美元 / 年化 bp", "P(被行权)",
               "压力损失 美元 / bp / 占预算", "回测证据"])
    d = dec_rows().set_index("ticker")
    for tk in AB:
        r = d.loc[tk]
        w = {"ticker": tk}
        e = lambda col, f: E(DEC, w, col, f)
        if not isinstance(r.contract, str):
            t.add([tk, e("bp_13f", "f1"), e("gate_status", "gate"), e("model_conclusion", "raw"), "无过滤通过的合约", "无", "无", "无", "无", "无", E(BTE, w, "bt_grade", "grade")])
            continue
        legs = split_legs(tk)
        if len(legs):
            k = card_no(tk)
            lw = lambda leg: {"ticker": tk, "rule": "user", "leg": float(leg)}
            parts = []
            for leg in legs.leg:
                parts += [E(SPL, lw(leg), "contract", "raw"), E(SPL, lw(leg), "n_contracts", "i")]
            ct = Cat("、".join(["{} × {}"] * len(legs)) + f"（{{}}，拆分后的下单腿，见表 5.{k}.3）", *parts, e("contract_kind", "cn"))
            sw = {"ticker": tk, "rule": "user"}
            pw = {"set": "final_split", "scope": "name", "ticker": tk}
            pct = Entry({"kind": "calc", "op": "div", "a": cs(DEC, w, "split_stress_loss_usd"), "b": cs(DEC, w, "budget_usd")}, "p0")
            t.add([tk, e("bp_13f", "f1"), e("gate_status", "gate"), e("model_conclusion", "raw"), ct,
                   Cat("{} / {}", e("split_n_total", "i"), e("split_coverage_pct", "q1")),
                   Cat("{} / {}", e("split_ex_A_base_usd_total", "f0"), e("split_ex_A_base_bp_ann", "sf2")),
                   Cat("{} / {}", E(SPL, sw, "ex_A_mu4_usd_total", "f0", "sum"), e("split_ex_A_mu4_bp_ann", "sf2")),
                   Cat("{}（只算 {} 腿）", e("p_assign_A", "p1"), e("contract", "raw")),
                   Cat("{} / {} / {}", e("split_stress_loss_usd", "f0"), E(PSTR, pw, "standalone_stress_bp", "f2", "sum"), pct),
                   E(BTE, w, "bt_grade", "grade")])
            continue
        mu4 = Cat("{} / {}", e("ex_A_mu4_usd_total", "f0"), e("ex_A_mu4_bp_ann", "sf2")) if isnum(r.ex_A_mu4_bp_ann) else "无 μ4（样本不足）"
        t.add([tk, e("bp_13f", "f1"), e("gate_status", "gate"), e("model_conclusion", "raw"), Cat("{}（{}）", e("contract", "raw"), e("contract_kind", "cn")),
               Cat("{} / {}", e("n_contracts", "i"), e("coverage_pct", "q1")), Cat("{} / {}", e("ex_A_base_usd_total", "f0"), e("ex_A_base_bp_ann", "sf2")),
               mu4, e("p_assign_A", "p1"), Cat("{} / {} / {}", e("stress_loss_usd", "f0"), e("stress_loss_bp", "f2"), e("stress_loss_pct_budget", "q0")),
               E(BTE, w, "bt_grade", "grade")])
    return t


def t_ctier(tid):
    t = Table(tid, "C 层与无持仓名字（每只一行；数字只作参考）",
              ["名字", "持仓 bp", "合约（身份）", "μ*（模型 A）", "年化 E[X|μ_base] bp", "压力损失 bp", "回测证据", "结论"])
    d = dec_rows().set_index("ticker")
    for tk in CN + NONE:
        r = d.loc[tk]
        w = {"ticker": tk}
        e = lambda col, f: E(DEC, w, col, f)
        if isinstance(r.contract, str):
            ct = Cat("{}（{}）", e("contract", "raw"), e("contract_kind", "cn"))
            ms, xb, sl = e("mu_star_A", "p1"), e("ex_A_base_bp_ann", "sf3"), e("stress_loss_bp", "f2")
        else:
            ct, ms, xb, sl = "无过滤通过的合约", "无", "无", "无"
        t.add([tk, e("bp_13f", "f2"), ct, ms, xb, sl, e("backtest_evidence", "cn"), e("model_conclusion", "raw")])
    return t


def _bmax_rule(tk):
    b = load_csv(BMAX)
    for rule in ["user", "reference_max_yield"]:
        if ((b.ticker == tk) & (b.rule == rule)).any():
            return rule
    return None


def card(tk, k, tables):
    """A、B 层决策卡：返回模板文字（含 {{id}} 与 {{TABLE:..}}），表格注册到 tables。"""
    d = dec_rows().set_index("ticker").loc[tk]
    w = {"ticker": tk}
    P = f"c.{tk}."

    def c(key, col, f, file=DEC, where=None):
        C(P + key, file, where or w, col, f)
        return "{{" + P + key + "}}"
    tier = ab_tier_label(tk)
    L = []
    L.append(f"### 5.{k} {tk}（{tier}，持仓 {c('bp', 'bp_13f', 'f1')} bp）")
    L.append("")
    # 1 闸门
    L.append(f"#### 5.{k}.1 闸门")
    L.append("")
    fg = load_csv(FGATES)
    blocking = fg[(fg.ticker == tk) & (fg.blocks_execution.astype(str) == "True")]
    L.append(f"- 状态：{c('gates', 'gate_status', 'gate')}。卡住执行的闸门：{c('gblock', 'blocking_gates', 'raw', GATES)}。")
    for g in blocking.gate:
        C(P + f"gc.{g}", FGATES, {"ticker": tk, "gate": g}, "confirm_by", "cn")
        C(P + f"gd.{g}", FGATES, {"ticker": tk, "gate": g}, "gate_desc", "cn")
        L.append(f"- {g}（{{{{{P}gd.{g}}}}}）：确认人 {{{{{P}gc.{g}}}}}。")
    L.append(f"- 合并结论：{c('concl', 'conclusion', 'gate')}。")
    L.append("")
    has = isinstance(d.contract, str)
    # 2 结论与改变结论的条件
    L.append(f"#### 5.{k}.2 结论与改变结论的条件")
    L.append("")
    L.append(f"- 模型结论：{c('mconcl', 'model_conclusion', 'raw')}。")
    if not has:
        L.append(f"- 候选 {c('ncand', 'n_candidates', 'i')} 张，通过过滤（bid、价差、OI、容量）的 {c('npass', 'n_pass_filters', 'i')} 张，所以没有可以评估的合约，本期不卖，也不出底价表与阈值表。")
        L.append("")
    else:
        kind_final = str(d.contract_kind).startswith("终选")
        legs0 = split_legs(tk)
        if len(legs0):
            L.append(f"- 所选行权价 {c('contract', 'contract', 'raw')}（{c('kind', 'contract_kind', 'cn')}）单独看：只要你认为到 {c('expiry', 'expiry', 'date')} 前年化收益低于 "
                     f"μ* = {c('muA', 'mu_star_A', 'p1')}（模型 A；模型 B {c('muB', 'mu_star_B', 'p1')}），卖出这一行权价就优于持有。")
            sw = {"ticker": tk, "rule": "user"}
            C(P + "legmin", SPL, sw, "mu_star_A", "p1", "min")
            C(P + "legminct", SPL, sw, "contract", "raw", "argmin:mu_star_A")
            parts = []
            for i, leg in enumerate(legs0.leg):
                lw = {**sw, "leg": float(leg)}
                C(P + f"leg{i}.ct", SPL, lw, "contract", "raw")
                C(P + f"leg{i}.n", SPL, lw, "n_contracts", "i")
                C(P + f"leg{i}.mu", SPL, lw, "mu_star_A", "p1")
                parts.append(f"{{{{{P}leg{i}.ct}}}} × {{{{{P}leg{i}.n}}}} 张为 {{{{{P}leg{i}.mu}}}}")
            L.append(f"- 实际按表 5.{k}.3 拆成几条腿下单，各腿有自己的 μ*（模型 A；拆分腿没有算模型 B）：{'；'.join(parts)}。"
                     f"整单的门槛是各腿中最小的 μ* = {{{{{P}legmin}}}}（{{{{{P}legminct}}}} 腿）：你认为年化收益高于它时，至少这条腿的模型 E[X] 为负，"
                     f"不能按表 5.{k}.3 整单下单（§5.{k}.9）。")
        else:
            head = "卖出" if kind_final else "参考合约"
            L.append(f"- {head} {c('contract', 'contract', 'raw')}（{c('kind', 'contract_kind', 'cn')}）：只要你认为到 {c('expiry', 'expiry', 'date')} 前年化收益低于 "
                     f"μ* = {c('muA', 'mu_star_A', 'p1')}（模型 A；模型 B {c('muB', 'mu_star_B', 'p1')}），卖出就优于持有" + ("。" if kind_final else "；本期模型结论为不卖，这张合约只作参照。"))
        if float(d.g_star_1y_A) <= 0:
            who = "μ*"
            if len(legs0):
                who = "所选行权价的 μ*" + ("（各腿最小的 μ* 也是）" if float(legs0.mu_star_A.min()) >= float(d.mu1) else "")
            L.append(f"- {who} 不低于“不高估”基准 μ1 = {c('mu1', 'mu1', 'p1')}，不需要任何高估判断（g* 为 {c('g1', 'g_star_1y_A', 'p1')}（半衰期 1 年）、{c('g2', 'g_star_2m_A', 'p1')}（半衰期 2 个月），都 ≤ 0）。")
        else:
            L.append(f"- 以 μ1 = {c('mu1', 'mu1', 'p1')} 为“不高估”基准，这相当于要求股价高估 {c('g1', 'g_star_1y_A', 'p1')}（半衰期 1 年）或 {c('g2', 'g_star_2m_A', 'p1')}（半衰期 2 个月）。")
        tn = f"card_{tk}_mu"
        tables[tn] = lambda tk=tk, k=k: _t_card_mu(tk, k)
        L.append("")
        L.append("{{TABLE:" + tn + "}}")
        L.append("")
        if isnum(d.mu4):
            if float(d.mu4) > float(d.mu_star_A):
                if len(legs0):
                    who = "高于各腿的 μ*" if float(d.mu4) > float(legs0.mu_star_A.max()) else "高于所选行权价的 μ*"
                    L.append(f"- 读法：若过去一年的势头延续（μ4 = {c('mu4', 'mu4', 'p1')}，{who}），卖出跑输持有，所选行权价 E[X|μ4] = {c('exmu4', 'ex_A_mu4_pct', 'sq3')}（占 S）。")
                else:
                    L.append(f"- 读法：若过去一年的势头延续（μ4 = {c('mu4', 'mu4', 'p1')}，高于 μ*），卖出跑输持有，E[X|μ4] = {c('exmu4', 'ex_A_mu4_pct', 'sq3')}（占 S）。")
            else:
                L.append(f"- 读法：μ4 = {c('mu4', 'mu4', 'p1')} 也低于 μ*，即使过去一年的势头延续，模型下卖出仍不跑输持有。")
        else:
            L.append("- 读法：本股上市不足一年，没有 μ4，无法用过去一年的势头做压力对照。")
        L.append("")
    if has:
        # 3 合约与下单
        L.append(f"#### 5.{k}.3 合约与下单")
        L.append("")
        cross = "跨财报" if str(d.cross_earnings) == "True" else "不跨财报"
        L.append(f"- {c('contract3', 'contract', 'raw')}：DTE {c('dte', 'dte', 'i')} 天，N = {c('N', 'N', 'i')}，n_ex = {c('nex', 'n_ex', 'i')}，{cross}；"
                 f"bid / ask {c('bid', 'bid', 'f2')} / {c('ask', 'ask', 'f2')}，价差 {c('spread', 'spread', 'p1')}，OI {c('oi', 'oi', 'i')}，前一日成交 {c('vol', 'volume', 'i')} 张；"
                 f"容量 {c('cap', 'cap', 'i')} 张（约束：{c('capb', 'cap_binding', 'capb')}）；最小变动价位按 {c('tick', 'tick_class', 'tick')}（§6.1）。")
        st = str(val(SEL, {"ticker": tk, "rule": "user"}, "status"))
        if st == "below_20pct":
            L.append(f"- 张数 {c('n', 'n_contracts', 'i')}，覆盖 {c('cov', 'coverage_pct', 'q2')}。覆盖下限要 {c('n20', 'n20', 'i', INP)} 张；默认 D11 下名字预算 "
                     f"{c('budget', 'budget_usd', 'f0')} 美元只允许这么多（约束：{c('lb', 'limit_binding', 'raw')}）。")
            L.append(f"- 交你决定的三个选项：(a) D11 提高到 {c('d11min', 'd11_min_20_bp', 'f1')} bp，按覆盖下限卖 {c('d11c', 'd11_min_20_contract', 'raw')}"
                     f"（用户规则第 {c('d11rank', 'd11_min_20_user_rank', 'i')} 名，容量 {c('d11cap', 'd11_min_20_cap', 'i')} 张，年化 E[X|μ_base] {c('d11ex', 'd11_min_20_ex_A_base_bp_ann', 'sf2')} bp，"
                     f"E[X|μ4] {c('d11ex4', 'd11_min_20_ex_A_mu4_bp_ann', 'sf2')} bp；这是只看本名的口径，组合口径须取各名字最大值 {{{{pf.a.d11}}}} bp，"
                     f"此时本名卖 {c('oaall', 'opt_a_all_contract', 'raw', STL)} × {c('oaalln', 'opt_a_all_n', 'i', STL)} 张，见表 0.3）；(b) 降低覆盖到 {c('cov_b', 'coverage_pct', 'q2')}（须改变“每只 {{{{cl.cov20}}}} 到 {{{{cl.cov30}}}}”的决定）；(c) 不做。")
        elif st == "no_sell":
            L.append(f"- 本期不卖：没有更划算的合约。上面是过滤通过者中年化 bid 收益率最高的参考合约，按覆盖下限 {c('n', 'n_contracts', 'i')} 张计的数字只作参考。")
        else:
            L.append(f"- 张数 {c('n', 'n_contracts', 'i')}，覆盖 {c('cov', 'coverage_pct', 'q2')}。")
        rule = _bmax_rule(tk)
        if st == "no_sell":
            if float(d.ask) < float(d.p_min):
                L.append(f"- 不卖的原因：决策日 bid {c('bid2', 'bid', 'f2')}、ask {c('ask2', 'ask', 'f2')} 都低于底价 {c('pmin2', 'p_min', 'f2')}："
                         "在 bid 到 ask 之间任何价格卖出，模型 E[X] 都为负。")
            elif float(d.bid) < float(d.p_min):
                L.append(f"- 不卖的原因：决策日 bid {c('bid2', 'bid', 'f2')} 低于底价 {c('pmin2', 'p_min', 'f2')}（ask {c('ask2', 'ask', 'f2')} 不低于底价）："
                         "以低于底价的任何价格卖出，模型 E[X] 都为负。")
            L.append("- 下单、底价表、分批：不适用，本期不卖。")
        else:
            tn = f"card_{tk}_pmin"
            tables[tn] = lambda tk=tk, k=k, rule=rule: _t_card_pmin(tk, k, rule)
            L.append("")
            L.append("{{TABLE:" + tn + "}}")
            L.append("")
            lead = f"下单（按单一行权价计，拆分前，只作对照；实际按表 5.{k}.3 的各腿下单，各腿底价见表 5.{k}.2）" if len(split_legs(tk)) else "下单"
            D(P + "flooradj", dv("pmin", ticker=tk, contract=str(d.contract), rule=rule, S_mult=1.0, sigma_var=SIGADJ, out="floor_up"), "f2")
            L.append(f"- {lead}：底价 p_floor = {c('pmin', 'p_min', 'f3')}（按最小变动价位向上取整为 {c('pminup', 'p_min_tick_up', 'f2')}；"
                     f"采纳 §0.5 第 3 项时取底价表“两者较大”一列，决策日现价下为 {{{{{P}flooradj}}}}），Δ_M = {c('dM', 'delta_M', 'f3')}；"
                     f"无法盘中值守时只挂一次 {c('oneshot', 'one_shot_price', 'f2')}；手动改价阶梯 {c('ladder', 'order_ladder', 'raw')}；分批（按单一合约计）{c('batch', 'batch_plan', 'raw')}。"
                     "以上按快照报价算，只作示例；下单时一律用 IB 实时报价重算（§6）。")
            sp = load_csv(SPL)
            sp = sp[(sp.ticker == tk) & (sp.rule == "user")]
            if len(sp) and str(sp.split_status.iloc[0]) == "ok_same_n":
                tn = f"card_{tk}_split"
                tables[tn] = lambda tk=tk, k=k: _t_card_split(tk, k)
                L.append(f"- 须拆分：{c('splitm', 'split_method', 'raw')}。")
                L.append("")
                L.append("{{TABLE:" + tn + "}}")
                L.append("")
            elif len(sp) and str(sp.split_status.iloc[0]) == "single_strike":
                C(P + "splitlim", SPL, {"ticker": tk, "rule": "user", "leg": 1.0}, "split_limit", "i")
                L.append(f"- 总张数不超过所选行权价一日分批上限 {{{{{P}splitlim}}}} 张，只用一个行权价。")
        L.append("")
        # 4 数字
        L.append(f"#### 5.{k}.4 数字")
        L.append("")
        tn = f"card_{tk}_ex"
        exno = 2 if st == "no_sell" else (4 if len(split_legs(tk)) else 3)
        tables[tn] = lambda tk=tk, k=k, no=exno: _t_card_ex(tk, k, no)
        L.append("{{TABLE:" + tn + "}}")
        L.append("")
        L.append(f"- 三项分解（模型 A，μ_base，美元/股）：摩擦 {c('fr', 'friction', 'sf3')}，波动溢价 {c('vp', 'vol_premium', 'sf3')}，漂移成本 {c('dc', 'drift_cost', 'sf3')}；"
                 f"E[X] = 摩擦 + 波动溢价 − 漂移成本 = {c('exb', 'ex_A_base_usd_sh', 'sf3')}。")
        rin = load_csv(INP).set_index("ticker").loc[tk]
        hcol = _hkey(_cand(tk, str(d.contract)))
        L.append(f"- σ_P {c('sigP', 'sigma_P', 'p1')}（{hcol}）；模型波动 σ_M(K) {c('sigM', 'sigma_M', 'p1')}；链上 IV {c('iv', 'chain_iv', 'p1')}；使 E[X] = 0 的 σ* {c('sigS', 'sigma_star', 'p1')}。")
        legs_c = split_legs(tk)
        if isnum(rin[f"bias_P_{hcol}_P3"]):
            b3 = float(rin[f"bias_P_{hcol}_P3"])
            ss = float(d.sigma_star)
            if b3 > 1:
                adj = float(rin[f"{SIGADJ}_{hcol}"])
                cmpw = "与 σ* 几乎相等" if f"{adj:.3f}" == f"{ss:.3f}" else ("高于 σ*" if adj > ss else "低于 σ*")
                exo = ex_order(P + "sadjx", tk, SIGADJ, False)
                jtxt = (f"再把跳空方差乘 {{{{jp.p23}}}} 倍，E[X|μ_base] = {ex_order(P + 'sadjxj', tk, SIGADJ, True)}。" if str(d.cross_earnings) == "True"
                        else "合约不跨财报，跳空方差的放大不影响它。")
                L.append(f"- 按 2025–26 偏差比放大 σ（主口径，§0.1 第 2 项）：{hcol} 的偏差比 {c('b3', f'bias_P_{hcol}_P3', 'f2', INP)}（近两年预测偏低），"
                         f"放大后 σ = {c('sadj', f'{SIGADJ}_{hcol}', 'p1', INP)}（单侧与双侧相同），{cmpw}；此时 E[X|μ_base]（占 S）= {exo}；" + jtxt)
                if (kind_final and _sens_row(SIGADJ, tk) is not None and rs_tick(tk)["status"] != "no_sell"
                        and rs_tick(tk)["pick"] != str(d.contract) and tk not in str(REG["s3.pos"].raw).split("、")):
                    ph, atxt, _ = alt_contract(tk)
                    L.append(f"- 放大 σ 后重新筛选改选 {ph}（§0.5 第 3 项的替代合约）：{atxt}。")
            else:
                D(P + "sadjx2", eng(tk, [str(d.contract)], "ex_pct", SIGADJ2), "sq3")
                L.append(f"- 按 2025–26 偏差比放大 σ（§0.1 第 2 项）：{hcol} 的偏差比 {c('b3', f'bias_P_{hcol}_P3', 'f2', INP)}（近两年预测偏高）。"
                         f"主口径（单侧）不调低，σ 保持 σ_P，结论不变；双侧对照把 σ 调低到 {c('sadj2', f'{SIGADJ2}_{hcol}', 'p1', INP)}，"
                         f"此时 E[X|μ_base] = {{{{{P}sadjx2}}}}（占 S），这是把 σ 调低的结果，不作依据。")
        else:
            L.append("- 没有 2025–26 偏差比（上市时间太短），无法做 σ 放大的对照。")
        # σ 口径：F5 在本名的 QLIKE 名次；全部候选 σ 下是否仍更划算（拆分名字按整单：各腿最小）
        hq = 21 if hcol == "h21" else 42
        qw = {"ticker": tk, "h": hq, "sample": "common", "method": "F5"}
        if mask(load_csv(VFE), qw).any():
            C(P + "qrank", VFE, qw, "rank", "i")
            C(P + "qn", VFE, {"ticker": tk, "h": hq, "sample": "common"}, "method", "i", "count")
            C(P + "qbest", VFE, {"ticker": tk, "h": hq, "sample": "common"}, "method", "raw", "argmin:qlike")
            L.append(f"- σ 口径：F5 在本名的 QLIKE 名次为第 {{{{{P}qrank}}}}（共 {{{{{P}qn}}}} 种，{hcol}，共同样本；本名最好的是 {{{{{P}qbest}}}}）。"
                     "选择规则按合并样本定，不按逐名（§2.5）。")
        if kind_final:
            svs = [v for v in SIG_CANDS if isnum(rin.get(f"{v}_{hcol}", float("nan")))]
            cts = fin_contracts(tk)
            if len(set(_hkey(_cand(tk, ct)) for ct in cts)) != 1:
                raise SystemExit(f"{tk}：各腿所用 σ 期限不同，须改写全部候选 σ 的说明")
            D(P + "sallmin", dv("engine", ticker=tk, contracts=cts, sigma_vars=svs, out="ex_pct", agg="min"), "sq3")
            D(P + "sallok", dv("engine", ticker=tk, contracts=cts, sigma_vars=svs, out="cls", agg="min"), "fav3")
            who = "整单各腿（§6.2 的拆分）" if len(legs_c) else "所选合约"
            txt = (f"- 全部候选 σ（`research/cc14/screen/inputs.csv` 中本名有值的 F1 到 F7、修订前 σ_P、单侧与双侧放大、候选 σ 上界（§2.5））下，{who}的 E[X|μ_base] 最小为 "
                   f"{{{{{P}sallmin}}}}（占 S），在每一种候选 σ 下都仍更划算（计入最小变动价位规则）：{{{{{P}sallok}}}}。")
            if len(legs_c):
                ct0 = str(d.contract)
                D(P + "sallmin0", dv("engine", ticker=tk, contracts=[ct0], sigma_vars=svs, out="ex_pct", agg="min"), "sq3")
                D(P + "sallok0", dv("engine", ticker=tk, contracts=[ct0], sigma_vars=svs, out="cls", agg="min"), "fav3")
                txt += f"只看所选行权价 {{{{{P}contract}}}}：最小为 {{{{{P}sallmin0}}}}，都仍更划算：{{{{{P}sallok0}}}}。整单按各腿最小判定（§0.1 第 2 项）。"
            L.append(txt)
        L.append(f"- 财报跳空对 E[X] 的贡献 {c('Jc', 'J_contrib_usd', 'sf3')} 美元/股。P(被行权) 模型 A {c('pa', 'p_assign_A', 'p1')}、模型 B {c('pb', 'p_assign_B', 'p1')}；"
                 f"P(X < 0) 模型 A {c('pla', 'p_loss_A', 'p1')}、模型 B {c('plb', 'p_loss_B', 'p1')}；CVaR5 模型 A {c('cva', 'cvar5_A_usd', 'sf2')}、模型 B {c('cvb', 'cvar5_B_usd', 'sf2')} 美元/股；"
                 f"被行权后次日开盘买回的口径下 E[X] {c('exopen', 'ex_base_open_A', 'sf3')} 美元/股。")
        legs = split_legs(tk)
        pre = f"压力（按单一行权价 {c('ctsingle', 'contract', 'raw')} × {c('nsingle', 'n_contracts', 'i')} 张，拆分前，只作对照）" if len(legs) else "压力"
        L.append(f"- {pre}：R_stress = {c('rs', 'stress_R_stress', 'f3')}（{c('rsrc', 'stress_R_source', 'raw')}），损失 {c('sl', 'stress_loss_usd', 'f0')} 美元 = {c('slbp', 'stress_loss_bp', 'f2')} bp，占名字预算 {c('slpct', 'stress_loss_pct_budget', 'q0')}。")
        if len(legs):
            K(P + "spct", "div", cs(DEC, w, "split_stress_loss_usd"), cs(DEC, w, "budget_usd"), "p0")
            C(P + "sbp", PSTR, {"set": "final_split", "scope": "name", "ticker": tk}, "standalone_stress_bp", "f2", "sum")
            L.append(f"- 按拆分后的下单腿合计（表 5.{k}.3，实际下单口径）：{c('splitn', 'split_n_total', 'i')} 张，覆盖 {c('scov', 'split_coverage_pct', 'q2')}；"
                     f"年化 E[X|μ_base] {c('sexb', 'split_ex_A_base_bp_ann', 'sf2')} bp，E[X|μ4] {c('sex4', 'split_ex_A_mu4_bp_ann', 'sf2')} bp；"
                     f"压力损失 {c('ssl', 'split_stress_loss_usd', 'f0')} 美元 = {{{{{P}sbp}}}} bp，占名字预算 {{{{{P}spct}}}}。表 5.1 与 §0 的合计按这一口径。")
        L.append("")
    # 5 跨财报
    L.append(f"#### 5.{k}.{5 if has else 3} 是否跨财报")
    L.append("")
    ne = {"ticker": tk}
    if has:
        yn = "跨财报" if str(d.cross_earnings) == "True" else "不跨财报"
        who_c = "所选合约" if str(d.contract_kind).startswith("终选") else "参考合约"
        if len(split_legs(tk)):
            who_c = "所选合约与各拆分腿（同一到期）"
            assert split_legs(tk).expiry.astype(str).nunique() == 1 and str(split_legs(tk).expiry.iloc[0])[:10] == str(d.expiry)[:10]
        L.append(f"- {who_c}{yn}。下一次财报公布日 {c('earn', 'announce', 'date', 'research/cc14/jumps/next_event.csv', ne)}（{c('earnst', 'confirmed', 'conf', 'research/cc14/jumps/next_event.csv', ne)}），"
                 f"两日窗 d = {c('ed', 'd', 'date', 'research/cc14/jumps/next_event.csv', ne)}、d+1 = {c('ed1', 'd1', 'date', 'research/cc14/jumps/next_event.csv', ne)}。")
    else:
        L.append(f"- 下一次财报公布日 {c('earn', 'announce', 'date', 'research/cc14/jumps/next_event.csv', ne)}（{c('earnst', 'confirmed', 'conf', 'research/cc14/jumps/next_event.csv', ne)}）。")
    L.append(f"- 本股跳空尺度 s = {c('s', 'jump_scale_s', 'f3', INP)}（本股事件 {c('sn', 'jump_n_own', 'i', INP)} 次）；当前期权隐含的两日跳空是 s 的 {c('jr', 'ratio_J2d_to_s', 'f2', JCUR)} 倍。")
    C(P + "pecross", PRIOR, {"ticker": tk, "locator": "research/STRATEGY_OPTION_SELLING.md:488"}, "conclusion", "cn")
    C(P + "pecross.scope", PRIOR, {"ticker": tk, "locator": "research/STRATEGY_OPTION_SELLING.md:488"}, "scope", "raw")
    L.append(f"- 已有研究：{{{{{P}pecross}}}}（`research/STRATEGY_OPTION_SELLING.md`，{{{{{P}pecross.scope}}}}）。")
    L.append("")
    # 6 事件日历
    sec = 6 if has else 4
    L.append(f"#### 5.{k}.{sec} 事件日历")
    L.append("")
    ec = load_csv(ECAL)
    if has:
        end = str(d.expiry)[:10]
        L.append(f"(t, e] = ({{{{{P}asof}}}}, {{{{{P}exp6}}}}] 内：")
        C(P + "asof", INP, w, "asof", "date")
        C(P + "exp6", DEC, w, "expiry", "date")
    else:
        end = str((pd.Timestamp(ASOF) + pd.Timedelta(days=int(REG["sp.dtehi"].doc))).date())
        L.append(f"没有合约，按决策日后 {{{{sp.dtehi}}}} 天列出：")
    L.append("")
    sub = ec[(ec.ticker.isin([tk, "ALL"])) & (ec.date > ASOF) & (ec.date <= end)].sort_values(["date", "ticker"])
    for i, (_, r) in enumerate(sub.iterrows()):
        wk = {"date": r.date, "ticker": r.ticker, "type": r.type}
        C(P + f"ev{i}.d", ECAL, wk, "date", "date")
        C(P + f"ev{i}.c", ECAL, wk, "confirmed", "conf")
        who = "全市场" if r.ticker == "ALL" else tk
        tail = ""
        if r.type not in ("earnings", "monthly_opex") and isinstance(r.note, str):
            C(P + f"ev{i}.n", ECAL, wk, "note", "evnote")
            tail = f"：{{{{{P}ev{i}.n}}}}"
        L.append(f"- {{{{{P}ev{i}.d}}}} {who} {TYPE_LABEL.get(r.type, r.type)}（{{{{{P}ev{i}.c}}}}）{tail}")
    er = load_csv(ERISK)
    er = er[(er.ticker == tk) & er.status.isin(list(STATUS_LABEL))]
    for i, (_, r) in enumerate(er.iterrows()):
        wk = {"ticker": tk, "event": r.event}
        C(P + f"er{i}.e", ERISK, wk, "event", "cn")
        kd = ""
        if isinstance(r.key_date, str):
            C(P + f"er{i}.k", ERISK, wk, "key_date", "raw")
            kd = f"，关键日期 {{{{{P}er{i}.k}}}}"
        L.append(f"- 非财报风险（{STATUS_LABEL[r.status]}{kd}）：{{{{{P}er{i}.e}}}}")
    L.append("")
    # 7 历史证据
    sec += 1
    L.append(f"#### 5.{k}.{sec} 历史证据")
    L.append("")
    be = load_csv(BTE).set_index("ticker").loc[tk]
    if isnum(be.bt_all_ann_excess):
        def ci(pre, f="sp1", flag=False):
            if isnum(be[f"{pre}_lo"]):
                z = ""
                if flag:
                    K(P + pre + "_ci0", "ci0", cs(BTE, w, pre + "_lo"), cs(BTE, w, pre + "_hi"), "ci0")
                    z = f"；{{{{{P}{pre}_ci0}}}}"
                return f"{c(pre, pre, f, BTE)}（CI {c(pre + '_lo', pre + '_lo', f, BTE)} 到 {c(pre + '_hi', pre + '_hi', f, BTE)}{z}）"
            return f"{c(pre, pre, f, BTE)}（不报 CI）"
        ex = ci("bt_ex2526_ann_excess", flag=True) + "，辅助分段（§0.2）" if isnum(be.bt_ex2526_ann_excess) else "无"
        L.append(f"- 本研究回测（M-μ1[sel]，真实 bid）：{c('btg', 'bt_grade', 'grade', BTE)}；全期年化 {ci('bt_all_ann_excess')}；剔除 2025–26 {ex}；"
                 f"每相位 {c('btn', 'bt_all_n_trades_per_offset', 'f1', BTE)} 笔。")
        if isinstance(be.bt_mu2_grade, str):
            L.append(f"- μ2 机械回放（M-μ2g15[sel]，不是时点一致的估值信号）：{c('btm2g', 'bt_mu2_grade', 'grade', BTE)}，全期年化 {c('btm2', 'bt_mu2_all_ann_excess', 'sp1', BTE)}"
                     f"（CI {c('btm2lo', 'bt_mu2_all_ann_excess_lo', 'sp1', BTE)} 到 {c('btm2hi', 'bt_mu2_all_ann_excess_hi', 'sp1', BTE)}）。")
    else:
        L.append(f"- 本研究回测：{c('btg', 'bt_grade', 'grade', BTE)}（{c('btnote', 'bt_note', 'cn', BTE)}）。仅模型，无回测证据。")
    pr = load_csv(PRIOR)
    pr = pr[(pr.ticker == tk) & (pr.scope == "本名")]
    L.append("- 已有研究（本名，逐条）：")
    for i, (_, r) in enumerate(pr.iterrows()):
        wk = {"ticker": tk, "scope": "本名", "locator": r.locator, "conclusion": r.conclusion}
        C(P + f"pr{i}.c", PRIOR, wk, "conclusion", "cn")
        C(P + f"pr{i}.s", PRIOR, wk, "study", "raw")
        C(P + f"pr{i}.l", PRIOR, wk, "locator", "raw")
        loc = f"`{{{{{P}pr{i}.l}}}}`" if re.fullmatch(r"[\w./-]+(:\d+)?", str(r.locator)) else f"{{{{{P}pr{i}.l}}}}"
        L.append(f"  - {{{{{P}pr{i}.c}}}}（{{{{{P}pr{i}.s}}}}；{loc}）")
    L.append("")
    if has:
        # 8 阈值表
        sec += 1
        L.append(f"#### 5.{k}.{sec} 持仓管理阈值表")
        L.append("")
    if has and st == "no_sell":
        L.append("不适用：本期不卖，不出阈值表。")
        L.append("")
    elif has:
        legs = split_legs(tk)
        cts = list(legs.contract.astype(str)) if len(legs) else [str(d.contract)]
        bm = load_csv(BMAX)
        hs = []
        for i, ct in enumerate(cts):
            r_ = leg_rule(tk, ct)
            rs_max = int(bm[(bm.ticker == tk) & (bm.rule == r_) & (bm.contract == ct)].remaining_sessions.max())
            hw = {"ticker": tk, "rule": r_, "contract": ct, "S_ratio": 1.0, "remaining_sessions": rs_max}
            C(P + f"h{i}", BMAX, hw, "h_hysteresis", "f4")
            if len(cts) > 1:
                C(P + f"hc{i}", BMAX, hw, "contract", "raw")
                hs.append(f"{{{{{P}hc{i}}}}} 为 {{{{{P}h{i}}}}}")
            else:
                hs.append(f"{{{{{P}h{i}}}}}")
        if len(cts) > 1:
            htxt = f"回差 h（美元/股）：{'；'.join(hs)}（按快照价差算，入场时用 IB 实际价差重算）。拆分后的每条下单腿各用自己的表，同一条腿的各张按同一格处理。"
        else:
            htxt = f"回差 h = {hs[0]} 美元/股（按快照价差算，入场时用 IB 实际价差重算）。"
        L.append("用法：每天只看 IB 上的标的现价与该合约的 ask。现价除以入场价得到行，按剩余交易日取列；ask ≤ 格内的 B_max 就以 min(ask, B_max) 挂 DAY 限价单买回。“不买回”表示 B_max ≤ 0。" + htxt)
        L.append("")
        base_no = 5 if len(legs) else 4
        for i, ct in enumerate(cts):
            tn = f"card_{tk}_bmax{i}"
            tables[tn] = lambda tk=tk, k=k, ct=ct, no=base_no + i: _t_card_bmax(tk, k, leg_rule(tk, ct), ct, no)
            L.append("{{TABLE:" + tn + "}}")
            L.append("")
    # 9 放弃条件
    sec += 1
    L.append(f"#### 5.{k}.{sec} 放弃条件")
    L.append("")
    L.append(f"- 闸门 {{{{{P}gblock}}}} 任一未通过：不下单。")
    if has and st == "no_sell":
        L.append("- 本期模型结论为不卖；下单、底价与持有期的放弃条件不适用。下一次筛选出现通过过滤且更划算的合约之前，不卖。")
    elif has:
        rule = _bmax_rule(tk)
        C(P + "band.lo", PMIN, {"ticker": tk, "rule": rule, "contract": str(d.contract)}, "S_prime", "f2", "min")
        C(P + "band.hi", PMIN, {"ticker": tk, "rule": rule, "contract": str(d.contract)}, "S_prime", "f2", "max")
        L.append(f"- 下单当天 IB 实时现价不在 {{{{{P}band.lo}}}} 到 {{{{{P}band.hi}}}} 美元（底价表 ±{{{{sp.band6}}}}）之内：当天不下单。")
        L.append("- 卖价低于按实时现价查底价表、向上取整后的 p_min：不成交就不卖，不降价。")
        if len(split_legs(tk)):
            L.append(f"- 你认为到 {{{{{P}expiry}}}} 的年化收益高于整单门槛 μ* = {{{{{P}legmin}}}}（各腿最小，{{{{{P}legminct}}}} 腿）：不按表 5.{k}.3 整单下单；"
                     f"μ* 低于你判断的腿不卖，其余腿的张数重新筛选后再定（各腿 μ* 见表 5.{k}.1）。")
        else:
            L.append(f"- 你认为到 {{{{{P}expiry}}}} 的年化收益高于 μ* = {{{{{P}muA}}}}：不卖。")
        if str(d.cross_earnings) == "True":
            L.append(f"- 到期前的财报（{{{{{P}earn}}}}）公布后：本卡作废，须更新数据后重新筛选（§0.1 第 7 项）。")
        if str(d.cross_earnings) == "True" and str(d.next_earn_confirmed) != "True":
            L.append(f"- 公司公布的财报日期与计入的 {{{{{P}ed}}}} 不同：重新筛选后再决定。")
        L.append(f"- 持有期：IB 上合约 ask ≤ 阈值表 B_max 就买回；买回后至少隔 {{{{sp.gap1}}}} 个交易日才能重新筛选。")
    else:
        L.append("- 本期没有过滤通过的合约。下一次筛选出现通过过滤且更划算的合约之前，不卖。")
    C(P + "stopb", STL, w, "budget_usd", "f0")
    L.append(f"- 该名字滚动 {{{{sp.roll12}}}} 个月已实现 ΣX 低于 −{{{{{P}stopb}}}} 美元（名字预算）：暂停该名字（§7）。")
    L.append("")
    return "\n".join(L)


def _t_card_mu(tk, k):
    d = dec_rows().set_index("ticker").loc[tk]
    w = {"ticker": tk}
    t = Table(f"表 5.{k}.1", f"{tk}：盈亏平衡漂移与各情景、过去实际涨幅（年化；μ* 与 μ0 到 μ4 是算术口径，过去涨幅是年化对数口径，比算术口径低约 ½σ²）", ["量", "年化", "说明"])
    legs = split_legs(tk)
    if len(legs):
        sw = {"ticker": tk, "rule": "user"}
        t.add(["μ*（模型 A），所选行权价", E(DEC, w, "mu_star_A", "p1"), Cat("{}；低于它卖出这一行权价优于持有", E(DEC, w, "contract", "raw"))])
        t.add(["μ*（模型 B），所选行权价", E(DEC, w, "mu_star_B", "p1"), "经验分布下的同一门槛；拆分腿没有算模型 B"])
        for leg in legs.leg:
            lw = {**sw, "leg": float(leg)}
            t.add([Cat("μ*（模型 A），{} 腿", E(SPL, lw, "contract", "raw")), E(SPL, lw, "mu_star_A", "p1"),
                   Cat("拆分下单腿，{} 张；低于它卖这条腿优于持有", E(SPL, lw, "n_contracts", "i"))])
        t.add(["μ*（模型 A），整单门槛", E(SPL, sw, "mu_star_A", "p1", "min"),
               Cat(f"各腿最小（{{}} 腿）；低于它按表 5.{k}.3 整单下单优于持有", E(SPL, sw, "contract", "raw", "argmin:mu_star_A"))])
    else:
        t.add(["μ*（模型 A）", E(DEC, w, "mu_star_A", "p1"), "低于它卖出优于持有"])
        t.add(["μ*（模型 B）", E(DEC, w, "mu_star_B", "p1"), "经验分布下的同一门槛"])
    t.add(["μ0", E(DEC, w, "mu0", "p1"), "= r"])
    t.add(["μ1", E(DEC, w, "mu1", "p1"), "CAPM，不高估基准"])
    uv = str(d.user_valuation)
    lab2 = {"高估": "估值回归（本合约期限）", "合理": "你判定合理：μ2 = μ1"}.get(uv, "你没有给出估值")
    lab3 = {"高估": "快速估值回归", "合理": "你判定合理：μ3 = μ1"}.get(uv, "你没有给出估值")
    t.add(["μ2", E(DEC, w, "mu2", "p1") if isnum(d.mu2) else "不适用", lab2])
    t.add(["μ3", E(DEC, w, "mu3", "p1") if isnum(d.mu3) else "不适用", lab3])
    t.add(["μ4", E(DEC, w, "mu4", "p1") if isnum(d.mu4) else "样本不足", "过去一年动量"])
    for h in [21, 42, 252]:
        if isnum(d[f"ret_{h}d"]):
            t.add([f"过去 {h} 日（年化对数）", E(DEC, w, f"ret_{h}d_ann_log", "p0"), Cat("区间涨幅 {}", E(DEC, w, f"ret_{h}d", "sp1"))])
        else:
            t.add([f"过去 {h} 日（年化对数）", "无", "上市不足"])
    return t


def _t_card_pmin(tk, k, rule):
    d = dec_rows().set_index("ticker").loc[tk]
    pm = load_csv(PMIN)
    legs = split_legs(tk)
    if not len(legs):
        t = Table(f"表 5.{k}.2", f"{tk} 底价表 p_min(S′)（σ_P、J、μ_base 固定用决策日值；下单时按 IB 实时现价查表、向上取整；" + PMIN_NOTE + "）",
                  ["S′/S", "S′", "p_min", "向上取整", "Δ_M", "p_min（σ 放大）", "两者较大，向上取整"])
        sub = pm[(pm.ticker == tk) & (pm.rule == rule) & (pm.contract == str(d.contract))]
        for m in sub.S_mult:
            w = {"ticker": tk, "rule": rule, "contract": str(d.contract), "S_mult": float(m)}
            t.add([E(PMIN, w, "S_mult", "f2"), E(PMIN, w, "S_prime", "f2"), E(PMIN, w, "p_min", "f4"), E(PMIN, w, "p_min_tick_up", "f2"), E(PMIN, w, "delta_M", "f4"),
                   *_pmin_adj(tk, str(d.contract), rule, m)])
        return t
    t = Table(f"表 5.{k}.2", f"{tk} 底价表 p_min(S′)，拆分后的每条下单腿各一组（σ_P、J、μ_base 固定用决策日值；下单时按 IB 实时现价查表、向上取整；" + PMIN_NOTE + "）",
              ["合约 · S′/S", "S′", "p_min", "向上取整", "Δ_M", "p_min（σ 放大）", "两者较大，向上取整"])
    for ct in legs.contract.astype(str):
        r_ = leg_rule(tk, ct)
        sub = pm[(pm.ticker == tk) & (pm.rule == r_) & (pm.contract == ct)]
        if len(sub) == 0:
            raise SystemExit(f"pmin_tables.csv 缺 {tk} {ct}（{r_}）")
        for m in sub.S_mult:
            w = {"ticker": tk, "rule": r_, "contract": ct, "S_mult": float(m)}
            t.add([Cat("{} · {}", E(PMIN, w, "contract", "raw"), E(PMIN, w, "S_mult", "f2")), E(PMIN, w, "S_prime", "f2"), E(PMIN, w, "p_min", "f4"),
                   E(PMIN, w, "p_min_tick_up", "f2"), E(PMIN, w, "delta_M", "f4"), *_pmin_adj(tk, ct, r_, m)])
    return t


PMIN_NOTE = ("“σ 放大”一列只把 σ_P 换成主口径 σ_P × √max(1, 2025–26 偏差比)，其余不变；采纳 §0.5 第 3 项时，p_floor 取“两者较大，向上取整”一列（§6.1 第 2 项），"
             "不采纳时取 σ_P 的“向上取整”一列")


def _pmin_adj(tk, ct, rule, m):
    base = dict(ticker=tk, contract=ct, rule=rule, S_mult=float(m), sigma_var=SIGADJ)
    return [ED(dv("pmin", out="p_min", **base), "f4"), ED(dv("pmin", out="floor_up", **base), "f2")]


def _t_card_split(tk, k):
    t = Table(f"表 5.{k}.3", f"{tk} 按 §6.2 拆分的下单腿（底价、挂价按快照算，只作示例）",
              ["腿", "合约", "张数", "占比", "容量", "每张压力损失 美元", "E[X|μ_base] 合计 美元", "底价（向上取整）", "单次挂价", "改价阶梯", "分批"])
    sp = load_csv(SPL)
    sp = sp[(sp.ticker == tk) & (sp.rule == "user")]
    for leg in sp.leg:
        w = {"ticker": tk, "rule": "user", "leg": float(leg)}
        t.add([E(SPL, w, "leg", "i"), E(SPL, w, "contract", "raw"), E(SPL, w, "n_contracts", "i"), E(SPL, w, "share_of_total", "p0"), E(SPL, w, "cap", "i"),
               E(SPL, w, "stress_loss_per_contract", "f0"), E(SPL, w, "ex_A_base_usd_total", "f0"), E(SPL, w, "p_min_tick_up", "f2"),
               E(SPL, w, "one_shot_price", "f2"), E(SPL, w, "order_ladder", "raw"), E(SPL, w, "batch_plan", "raw")])
    return t


def _t_card_ex(tk, k, no):
    d = dec_rows().set_index("ticker").loc[tk]
    w = {"ticker": tk}
    t = Table(f"表 5.{k}.{no}", f"{tk} {d.contract}：每股期望超额 E[X]（占 S；p = bid；到期收盘买回）", ["漂移情景", "模型 A", "模型 B"])
    for mu, lab in [("mu0", "μ0"), ("mu1", "μ1"), ("mu2", "μ2"), ("mu3", "μ3"), ("mu4", "μ4")]:
        if not isnum(d[f"ex_A_{mu}_pct"]):
            t.add([lab, "不适用", "不适用"])
            continue
        t.add([lab, E(DEC, w, f"ex_A_{mu}_pct", "sq3"), E(DEC, w, f"ex_B_{mu}_pct", "sq3")])
    t.add([Cat("μ_base（{}），美元/股", E(DEC, w, "mu_base_key", "mukey")), E(DEC, w, "ex_A_base_usd_sh", "sf3"), E(DEC, w, "ex_B_base_usd_sh", "sf3")])
    t.add(["μ_base，年化（占 S）", E(DEC, w, "ex_A_base_ann_pct", "sq2"), E(DEC, w, "ex_B_base_ann_pct", "sq2")])
    return t


ORD = ["入场时", "一周后", "两周后", "三周后", "四周后", "五周后", "六周后", "七周后", "八周后", "九周后"]


def _t_card_bmax(tk, k, rule, contract, no):
    b = load_csv(BMAX)
    b = b[(b.ticker == tk) & (b.rule == rule) & (b.contract == contract)]
    if len(b) == 0:
        raise SystemExit(f"threshold_tables.csv 缺 {tk} {contract}（{rule}）")
    cols = sorted(b.remaining_sessions.unique(), reverse=True)
    t = Table(f"表 5.{k}.{no}", f"{tk} {contract} 持仓管理阈值表 B_max（美元/股；按决策日的 σ_P，没有 σ 放大的版本；行 = 现价 ÷ 入场价，列 = 剩余交易日）",
              ["现价 ÷ 入场价"] + ORD[:len(cols)])
    base = {"ticker": tk, "rule": rule, "contract": contract}
    t.add(["剩余交易日（列日期）"] + [Cat("{}（{}）", E(BMAX, {**base, "S_ratio": 1.0, "remaining_sessions": int(cs_)}, "remaining_sessions", "i"),
                                               E(BMAX, {**base, "S_ratio": 1.0, "remaining_sessions": int(cs_)}, "column_date", "date")) for cs_ in cols])
    for sr in sorted(b.S_ratio.unique()):
        row = [E(BMAX, {**base, "S_ratio": float(sr), "remaining_sessions": int(cols[0])}, "S_ratio", "f2")]
        for cs_ in cols:
            ww = {**base, "S_ratio": float(sr), "remaining_sessions": int(cs_)}
            v = b[(b.S_ratio == sr) & (b.remaining_sessions == cs_)].B_max.iloc[0]
            row.append(E(BMAX, ww, "B_max", "f2") if isnum(v) else "不买回")
        t.add(row)
    return t


# ============================================================== §4、§6–§10
def sec_rest():
    BT = "research/cc14/backtest/BACKTEST.md"
    T("bt.entg", BT, "ENTG 只从 2025-04-04 起有数据", "2025-04-04")
    T("bt.mrvl26", BT, "链只有 26 个戳（2026-07-01 起）", "26", ["MRVL 只列出"])
    T("bt.mrvl0701", BT, "链只有 26 个戳（2026-07-01 起）", "2026-07-01", ["MRVL 只列出"])
    C("bt.nohist", BTE, {"bt_note": {"startswith": "无历史期权数据"}}, "ticker", "raw", "list")
    C("hist.short", INP, {"hist_short": True}, "ticker", "raw", "list")
    C("cbrs.sigrows", INP, {"ticker": "CBRS"}, "n_bias_h21_ALL", "i")
    C("cbrs.days", INP, {"ticker": "CBRS"}, "hist_days_since_2018", "i")
    C("cbrs.jn", INP, {"ticker": "CBRS"}, "jump_n_own", "i")
    C("cbrs.bw", INP, {"ticker": "CBRS"}, "beta_weeks_own", "i")
    C("tier.list.A", INP, {"tier": "A"}, "ticker", "raw", "list")
    C("tier.list.B", INP, {"tier": "B"}, "ticker", "raw", "list")
    C("n.tick.penny", "research/cc14/facts/tick_classes.csv", {"in_penny_program": True}, "ticker", "raw", "list")
    C("n.tick.non", "research/cc14/facts/tick_classes.csv", {"in_penny_program": False}, "ticker", "raw", "list")
    T("cmd.m1", CALCMD, "python3 -W ignore src/cc14/calc.py --ticker INTC --expiry 2026-10-23 --strike 170",
      "python3 -W ignore src/cc14/calc.py --ticker INTC --expiry 2026-10-23 --strike 170")
    T("cmd.m2", CALCMD, "python3 -W ignore src/cc14/calc.py --S 100 --K 110 --dte 35 --bid 1.2 --ask 1.3 --sigma 0.5 --mu 0.10 --r 0.04",
      "python3 -W ignore src/cc14/calc.py --S 100 --K 110 --dte 35 --bid 1.2 --ask 1.3 --sigma 0.5 --mu 0.10 --r 0.04")
    J("ex.n", CALCJ, ["n_contracts"], "i")
    J("ex.nallow", CALCJ, ["verdict", "n_allowed"], "i")
    J("ex.stress.n", CALCJ, ["stress", "loss_usd"], "f0")
    J("ex.budget", CALCJ, ["stress", "budget_usd"], "f0")
    J("ex.verdict", CALCJ, ["verdict", "final"], "raw")
    J("ex.cap", CALCJ, ["filters", "cap"], "i")
    J("ex.capb", CALCJ, ["filters", "binding"], "capb")
    J("ex.yield", CALCJ, ["flat", "A_ann_bid_yield"], "p2")
    J("ex.exann", CALCJ, ["flat", "A_ex_ann_base"], "q2")
    C("ib.adaptive.cp", IBX, {"item": "Adaptive 算法（期权）", "platform": "Client Portal"}, "status", "cn")
    C("ib.half", IBX, {"item": "半日交易期权时段"}, "implication", "cn")
    C("ib.assign", IBX, {"item": "被指派通知", "platform": "全部"}, "implication", "cn")
    C("ib.gtd", IBX, {"item": "GTD 时效（股票/期权）"}, "implication", "cn")


def t_ib():
    t = Table("表 6.1", "IB 执行事实（`research/cc14/facts/ib_execution.csv`；你没有 TWS）", ["项目与平台", "状态", "对规程的含义"])
    ib = load_csv(IBX)
    for _, r in ib.iterrows():
        w = {"item": r["item"], "platform": r.platform}
        t.add([Cat("{}：{}", E(IBX, w, "item", "raw"), E(IBX, w, "platform", "raw")), E(IBX, w, "status", "cn"), E(IBX, w, "implication", "cn")])
    return t


def t_gates():
    t = Table("表 4.1", "执行前闸门（任何一条不满足，结论写“不可执行”，模型数字照常输出）", ["闸门", "内容", "待确认的名字", "未过的名字", "确认人"])
    fg = load_csv(FGATES)
    for g in ["G1", "G2", "G3", "G4", "G5"]:
        sub = fg[fg.gate == g]
        first = sub[sub.status.isin(["pending", "fail"])].ticker.iloc[0]
        pend = E(FGATES, {"gate": g, "status": "pending"}, "ticker", "raw", "list") if (sub.status == "pending").any() else "无"
        fail = E(FGATES, {"gate": g, "status": "fail"}, "ticker", "raw", "list") if (sub.status == "fail").any() else "无"
        t.add([g, E(FGATES, {"gate": g, "ticker": first}, "gate_desc", "cn"), pend, fail, E(FGATES, {"gate": g, "ticker": first}, "confirm_by", "cn")])
    return t


def t_budget():
    t = Table("表 7.1", "压力预算与所需 D11（A、B 层；默认 D11 按持仓市值分配）",
              ["名字", "持仓市值 美元", "名字预算 美元 / bp", "历史不足", "用户规则首选（覆盖下限）", "首选压力损失 美元 / 占预算", "选项 (a) 最小所需 D11 bp（合约）", "限额内合约 × 张数"])
    st = load_csv(STL).set_index("ticker")
    for tk in AB:
        r = st.loc[tk]
        w = {"ticker": tk}
        e = lambda col, f: E(STL, w, col, f)
        top = e("user_top_contract", "raw") if isinstance(r.user_top_contract, str) else "无（不卖）"
        loss = Cat("{} / {}", e("loss_n20_top_usd", "f0"), e("loss_n20_top_pct_budget", "q0")) if isnum(r.loss_n20_top_usd) else "无"
        d11 = Cat("{}（{}）", e("d11_min_20_bp", "f1"), e("d11_min_20_contract", "raw")) if isnum(r.d11_min_20_bp) else "无"
        pick = Cat("{} × {}", e("user_contract", "raw"), e("n_contracts", "i")) if isinstance(r.user_contract, str) else "无"
        if len(split_legs(tk)):
            pick = Cat("{} × {}" + f"（下单时拆分，见表 5.{card_no(tk)}.3）", e("user_contract", "raw"), e("n_contracts", "i"))
        t.add([tk, e("mv_usd", "f0"), Cat("{} / {}", e("budget_usd", "f0"), e("budget_bp", "f2")), e("hist_short", "yn"), top, loss, d11, pick])
    return t


SET_LABEL = {"final_limited": "各名字预算内合约（本期限额内，按单一行权价，拆分前）", "final_split": "各名字预算内合约（本期限额内，按拆分后的实际下单腿）", "option_a_all20": "选项 (a)：各名字按覆盖下限",
             "user_top_20": "用户规则首选 × 覆盖下限（压力检验前）", "max_yield_20": "最高年化 bid 收益率 × 覆盖下限（不看模型）"}


def t_pstress():
    t = Table("表 7.2", "组合压力：放进 2018 年起篮子涨幅最大的窗口（规格口径：每只按整个窗口的涨幅；期限匹配口径：每张合约取窗口内长度等于其 N 的最坏子窗口，§2.9）",
              ["合约集合", "名字数", "规格口径 窗口损失 美元", "规格口径 窗口损失 bp", "对应 D11 bp", "规格口径 占该 D11", "各名字单独压力之和 美元",
               "期限匹配 窗口损失 bp", "期限匹配 占该 D11"])
    for s_ in ["final_limited", "final_split", "option_a_all20", "user_top_20", "max_yield_20"]:
        w = {"set": s_, "scope": "portfolio"}
        t.add([SET_LABEL[s_], E(PSTR, w, "n_names", "i"), E(PSTR, w, "loss_usd", "f0"), E(PSTR, w, "loss_bp", "f2"), E(PSTR, w, "set_D11_bp", "f1"),
               E(PSTR, w, "loss_pct_set_D11", "q0"), E(PSTR, w, "standalone_stress_usd", "f0"),
               ED(dv("hstress", set=s_, out="loss_bp"), "f2"), ED(dv("hstress", set=s_, out="pct_set_d11"), "q0")])
    return t


def t_psim():
    t = Table("表 7.3", "组合层模拟（当前合约按其期限连续滚动，季度块自助；13F 总市值 bp）",
              ["合约集合、期限、漂移", "P(ΣX > 0)", "中位数", "5% 分位", "最差", "均值"])
    for s_ in ["final_limited", "option_a_all20", "user_top_20", "max_yield_20"]:
        for h in ["1y", "3y"]:
            for dr in ["mu_base", "mu4"]:
                w = {"set": s_, "horizon": h, "drift": dr, "scope": "portfolio"}
                lab = Cat(SET_LABEL[s_] + "，{}，" + ("μ_base" if dr == "mu_base" else "μ4"), E(PSIM, w, "horizon", "hz"))
                t.add([lab, E(PSIM, w, "p_gt0", "p1"), E(PSIM, w, "median_bp", "sf2"), E(PSIM, w, "q05_bp", "sf2"), E(PSIM, w, "worst_bp", "sf2"), E(PSIM, w, "mean_bp", "sf2")])
    return t


def t_calc():
    t = Table("表 8.1", "计算器示例输出：INTC 终选合约（模式 1，`research/cc14/calc/example_INTC.json`）", ["量", "模型 A", "模型 B"])
    X = CALCJ
    for i, sc in enumerate(load_json(X)["scenarios"]):
        t.add([EJ(X, ["scenarios", i, "label"], "raw"), Cat("{} 美元/股（{}，年化 {}）", EJ(X, ["scenarios", i, "A_ex"], "sf4"), EJ(X, ["scenarios", i, "A_ex_pct"], "sq3"),
                                                           EJ(X, ["scenarios", i, "A_ex_ann"], "sq2")),
               Cat("{} 美元/股", EJ(X, ["scenarios", i, "B_ex"], "sf4"))])
    t.add(["μ*（使 E[X] = 0 的漂移）", EJ(X, ["breakeven", "A_mu_star"], "p2"), EJ(X, ["breakeven", "B_mu_star"], "p2")])
    t.add(["σ*（使 E[X] = 0 的扩散波动）", EJ(X, ["breakeven", "A_sigma_star"], "p2"), "不适用"])
    t.add(["三项分解：摩擦 / 波动溢价 / 漂移成本", Cat("{} / {} / {}", EJ(X, ["decomp", "friction"], "sf4"), EJ(X, ["decomp", "vol_premium"], "sf4"),
                                                  EJ(X, ["decomp", "drift_cost"], "sf4")), "不适用"])
    t.add(["P(被行权)", EJ(X, ["risk", "A_p_assign"], "p2"), EJ(X, ["risk", "B_p_assign"], "p2")])
    t.add(["P(X < 0)", EJ(X, ["risk", "A_p_loss"], "p2"), EJ(X, ["risk", "B_p_loss"], "p2")])
    t.add(["CVaR5（美元/股）", EJ(X, ["risk", "A_cvar5"], "sf4"), EJ(X, ["risk", "B_cvar5"], "sf4")])
    t.add(["S_T 的 95% 分位", EJ(X, ["risk", "A_q95"], "f2"), EJ(X, ["risk", "B_q95"], "f2")])
    t.add(["底价 p_floor（向上取整）", Cat("{}（{}）", EJ(X, ["order", "p_floor"], "f4"), EJ(X, ["order", "p_floor_tick_up"], "f2")), "不适用"])
    t.add(["压力：情景股价 / 每张损失 美元", Cat("{} / {}", EJ(X, ["stress", "stress_price"], "f2"), EJ(X, ["stress", "loss_per_contract"], "f0")), "不适用"])
    t.add(["覆盖下限张数的压力损失 / 名字预算 美元", Cat("{} / {}", EJ(X, ["stress", "loss_usd"], "f0"), EJ(X, ["stress", "budget_usd"], "f0")), "不适用"])
    t.add(["预算内最多张数", EJ(X, ["stress", "n_max_in_budget"], "i"), "不适用"])
    return t


def build_content():
    spec_text()
    sec0()
    sec2()
    sec3()
    sec_rest()
    sec_mny()
    sec0b()
    sec_rev()
    tables = {"t_mny": t_mny, "t_mny_fav": t_mny_fav, "t_ivr": t_ivr, "t_picks": t_picks, "t_front": t_front, "t_drift": t_drift, "t_opts": t_opts, "t_params": t_params, "t_names": t_names, "t_mu": t_mu, "t_vol": t_vol, "t_bias": t_bias, "t_jump": t_jump, "t_hist": t_hist2,
              "t_bt": t_bt, "t_bt_names": t_bt_names, "t_wording": t_wording, "t_cal": t_cal, "t_pit": t_pit, "t_summary": t_summary,
              "t_ib": t_ib, "t_gates": t_gates, "t_budget": t_budget, "t_pstress": t_pstress, "t_psim": t_psim,
              "t_calc": t_calc, "t_d11": t_d11}
    blocks = {}

    def cards():
        out = []
        for k, tk in enumerate(AB, start=2):
            out.append(card(tk, k, tables))
        return "\n".join(out)
    blocks["cards"] = cards

    def ctier():
        k = len(AB) + 2
        tables["t_ctier"] = lambda: t_ctier(f"表 5.{k}")
        return f"### 5.{k} C 层与无持仓名字\n\n{{{{TABLE:t_ctier}}}}\n"
    blocks["ctier"] = ctier
    blocks["ex2526note"] = ex2526note
    blocks["sigma_sens"] = blk_sigma_sens
    blocks["sig_rule"] = blk_sig_rule
    blocks["pfcause"] = blk_pfcause
    blocks["validity"] = blk_validity
    blocks["margins"] = blk_margins
    blocks["optachg"] = blk_optachg
    blocks["glossary"] = blk_glossary
    blocks["s3sum"] = blk_s3sum
    blocks["fundci"] = blk_fundci
    blocks["opta_s3"] = blk_opta_s3
    blocks["allsugg"] = blk_allsugg
    blocks["lim15"] = blk_lim15
    return tables, blocks


def ex2526note():
    """§0.2：剔除 2025–26 是辅助分段；列出 A、B 层中该分段 CI 不含 0 的名字（由 CSV 现场判断）。"""
    be = load_csv(BTE)
    be = be[be.ticker.isin(AB)].sort_values("bp_13f", ascending=False)
    txt = ("剔除 2025–26 的数字是辅助分段（规格要求分段报告，用来看全期结论有多少来自 2025–26），不是主检验期："
           "上面的证据标准只看全期 CI，逐名“证据等级”也按全期。")
    hits = []
    for _, r in be.iterrows():
        lo, hi = r.bt_ex2526_ann_excess_lo, r.bt_ex2526_ann_excess_hi
        if isnum(lo) and isnum(hi) and (float(lo) > 0 or float(hi) < 0):
            tk, w = r.ticker, {"ticker": r.ticker}
            C(f"ex26.{tk}.v", BTE, w, "bt_ex2526_ann_excess", "sp1")
            C(f"ex26.{tk}.lo", BTE, w, "bt_ex2526_ann_excess_lo", "sp1")
            C(f"ex26.{tk}.hi", BTE, w, "bt_ex2526_ann_excess_hi", "sp1")
            K(f"ex26.{tk}.z", "ci0", cs(BTE, w, "bt_ex2526_ann_excess_lo"), cs(BTE, w, "bt_ex2526_ann_excess_hi"), "ci0")
            hits.append(f"{tk} 剔除后年化 {{{{ex26.{tk}.v}}}}（CI {{{{ex26.{tk}.lo}}}} 到 {{{{ex26.{tk}.hi}}}}，{{{{ex26.{tk}.z}}}}）")
    if hits:
        txt += "A、B 层中剔除后 CI 不含 0 的：" + "；".join(hits) + "。这类结果只描述 2025–26 以外的时段，不能单独用来推翻或支持下表所列的已实现结论。"
    else:
        txt += "A、B 层中没有剔除后 CI 不含 0 的名字。"
    return txt


def t_d11():
    t = Table("表 0.4", "各名字按覆盖下限所需的 D11（逐名单独计算；表 0.3 的选项 (a) 取其中最大值）与现状", ["名字", "所需 D11 bp", "对应合约", "默认 D11 下限额内的覆盖"])
    d = dec_rows().set_index("ticker")
    for tk in AB:
        r = d.loc[tk]
        if not isnum(r.d11_min_20_bp):
            continue
        w = {"ticker": tk}
        t.add([tk, E(DEC, w, "d11_min_20_bp", "f1"), E(DEC, w, "d11_min_20_contract", "raw"), E(DEC, w, "coverage_pct", "q2")])
    return t

# ============================================================== 本轮修订：选项 (a) 与研究建议合并、税、计算器口径、σ 放大的底价
SIGCUR = "research/cc14/vol/sigma_current.csv"


def sec_rev():
    """税的前提、σ 放大下重算所用的计算器口径、所选合约 P(被行权) 的范围、A 层回测基金层面 CI 的位置。"""
    FIN = fin_names()
    T("cl.tax", CLAUDE, "被行权不算应税事件（用户陈述，待税务顾问确认）", "被行权不算应税事件（用户陈述，待税务顾问确认）")
    orders = {t: fin_contracts(t) for t in FIN}
    D("pa.min", dv("order_stat", legs=orders, out="p_assign", agg="min"), "p1")
    D("pa.max", dv("order_stat", legs=orders, out="p_assign", agg="max"), "p1")
    aw = {"strategy": "M-μ1[sel]", "group": "A层", "period": "all"}
    K("bt.a.fund.ci0", "ci0", cs(BTP, aw, "fund_bp_sum_lo"), cs(BTP, aw, "fund_bp_sum_hi"), "ci0")
    # 计算器没有单侧放大的口径名：所选名字的 2025–26 偏差比在 h21、h42 都大于 1 时，单侧与双侧放大相同，可用 --sigma-method P_adjP3
    C("calc.adj.names", INP, {"ticker": FIN, "bias_P_h21_P3": {"gt": 1}, "bias_P_h42_P3": {"gt": 1}}, "ticker", "raw", "list")
    if set(str(REG["calc.adj.names"].raw).split("、")) != set(FIN):
        raise SystemExit("有所选名字的 2025–26 偏差比不都大于 1：计算器的 P_adjP3 不等于单侧放大，须改写 §6.1 与 §8")
    sc = load_csv(SIGCUR).set_index("ticker")
    inp = load_csv(INP).set_index("ticker")
    for t in FIN:
        for h in ("h21", "h42"):
            if not math.isclose(float(sc.loc[t, f"sigma_P_adjP3_{h}"]), float(inp.loc[t, f"{SIGADJ}_{h}"]), rel_tol=1e-12):
                raise SystemExit(f"{t} {h}：计算器的 P_adjP3 与筛选的单侧放大 σ 不同，须改写 §6.1 与 §8")
    from cc14 import calc as _calc      # 只核对口径名存在，不运行计算器
    if "P_adjP3" not in _calc.sigma_methods():
        raise SystemExit("计算器已不接受 --sigma-method P_adjP3，须改写 §6.1 与 §8")


def blk_fundci():
    """§0.5 第 1 项：A 层回测策略层与基金层面 CI 的位置，按成功标准（基金总回报）说明。"""
    aw = {"strategy": "M-μ1[sel]", "group": "A层", "period": "all"}
    f0 = spec_value(ck("ci0", cs(BTP, aw, "fund_bp_sum_lo"), cs(BTP, aw, "fund_bp_sum_hi")))
    s0 = spec_value(ck("ci0", cs(BTP, aw, "ann_excess_lo"), cs(BTP, aw, "ann_excess_hi")))
    if f0 == 0 and s0 != 0:
        return "；策略层 CI 不含 0，基金层面 CI 含 0，而你的成功标准是基金总回报（§1），按这一口径该回测不显著，只是方向上的证据"
    if f0 == 0:
        return "；你的成功标准是基金总回报（§1），按这一口径该回测不显著"
    return "；你的成功标准是基金总回报（§1），按这一口径 CI 同样不含 0"


def blk_opta_s3():
    """§0.5 第 1 项：选项 (a) 在第 3 项研究建议（只卖在单侧放大 σ 下仍更划算的合约）下有没有可卖的合约。"""
    sa = "option_a_all20"
    names = list(dict.fromkeys(_pf_rows(sa).ticker))
    for t in names:
        if _sens_row(SIGADJ, t) is None:
            raise SystemExit(f"选项 (a) 的 {t} 没有单侧放大变体，须改写 §0.5 第 1 项")
        if not math.isclose(float(_cand(t, str(_pf_rows(sa)[_pf_rows(sa).ticker == t].contract.iloc[0])).budget_usd), float(val(STL, {"ticker": t}, "budget_usd")), rel_tol=1e-12):
            raise SystemExit(f"{t}：candidates 的名字预算与 stress_limits.csv 不一致（预算倍数的前提不成立）")
    fsp = {"set": "final_split", "scope": "portfolio"}
    if not math.isclose(float(val(PSTR, fsp, "set_D11_bp")), float(REG["sp.d11"].doc), rel_tol=1e-12):
        raise SystemExit("final_split 的 D11 不是规格默认值：选项 (a) 的预算倍数须改写")
    bs = ck("div", cs(PSTR, {"set": sa, "scope": "portfolio"}, "set_D11_bp"), cs(PSTR, fsp, "set_D11_bp"))
    C("oa3.n", PSTR, {"set": sa, "scope": "portfolio"}, "n_names", "i")
    D("oa3.fav", dv("set_stat", set=sa, out="fav_names", sigma_var=SIGADJ, jump_var_ratio=None), "raw")
    D("oa3.sell", dv("rescreen_names", tickers=names, sigma_var=SIGADJ, jump_var_ratio=None, tick_rule=True, budget_scale=bs, sign="sell"), "raw")
    per = []
    for t in names:
        if _rescreen_checked(t, SIGADJ, None, True, spec_value(bs))["status"] == "no_sell":
            continue
        D(f"oa3.{t}.ct", rs_spec(t, "contract", bscale=bs), "raw")
        D(f"oa3.{t}.n", rs_spec(t, "n", bscale=bs), "i")
        D(f"oa3.{t}.st", rs_spec(t, "status", bscale=bs), "selst")
        per.append(f"{t} {{{{oa3.{t}.ct}}}} × {{{{oa3.{t}.n}}}} 张（“{{{{oa3.{t}.st}}}}”）")
    txt = "按第 3 项的研究建议（只卖在单侧放大 σ 下仍更划算的合约，计入最小变动价位规则），选项 (a) 所列 {{oa3.n}} 只的合约中仍更划算的：{{oa3.fav}}"
    if str(REG["oa3.fav"].raw) == "无":
        txt += "，即 (a) 所列合约没有一张可卖"
    txt += "；在 (a) 的 D11 下按这条要求于全部候选中重新筛选，有合约的：{{oa3.sell}}" + ("（" + "；".join(per) + "）" if per else "") + "。"
    return txt


def blk_allsugg():
    """§0.1 第 8 项：§0.5 各项研究建议合在一起（估值门槛、INTC、σ 放大的要求、(b′) 规模）对本期意味着什么。"""
    inp = load_csv(INP)
    over = list(inp[inp.user_valuation == "高估"].ticker)
    dec = dec_rows().set_index("ticker")
    nos_vals = {str(v) for v in dec.model_conclusion if str(v).startswith("不卖")}
    if len(nos_vals) != 1:
        raise SystemExit("“不卖”的模型结论写法不唯一，须改写 §0.1 第 8 项的筛选条件")
    nos_str = nos_vals.pop()
    nos = [t for t in over if str(dec.loc[t, "model_conclusion"]) == nos_str]
    rest = [t for t in over if t != "INTC" and t not in nos]
    parts = ["估值作硬门槛（第 5 项）只留下 {{val.over}}"]
    if "INTC" in over:
        parts.append("INTC 按第 6 项本期不可执行")
    if nos:
        if set(str(REG["val.over.nos"].raw).split("、")) != set(nos):
            raise SystemExit("§0.1 第 8 项：高估且不卖的名字与 val.over.nos 不一致")
        parts.append("{{val.over.nos}} 的模型结论本来就是不卖")
    sell = []
    if rest:
        C("all.rest", DEC, {"user_valuation": "高估", "ticker": {"ne": "INTC"}, "model_conclusion": {"ne": nos_str}}, "ticker", "raw", "list")
        if set(str(REG["all.rest"].raw).split("、")) != set(rest):
            raise SystemExit("§0.1 第 8 项：其余名字与登记不一致")
        for t in rest:
            if _sens_row(SIGADJ, t) is None:
                raise SystemExit(f"§0.1 第 8 项：{t} 没有单侧放大变体，须改写")
        D("all.none", dv("rescreen_names", tickers=rest, sigma_var=SIGADJ, jump_var_ratio=None, tick_rule=True, sign="none"), "raw")
        D("all.sell", dv("rescreen_names", tickers=rest, sigma_var=SIGADJ, jump_var_ratio=None, tick_rule=True, sign="sell"), "raw")
        sell = [t for t in str(REG["all.sell"].raw).split("、") if t in rest]
        parts.append("其余的 {{all.rest}} 按第 3 项在单侧放大 σ 下于全部候选中重新筛选（计入最小变动价位规则），不再有更划算合约的：{{all.none}}；仍有的：{{all.sell}}")
    txt = ("若 §0.5 的研究建议全部采纳（第 5 项估值作硬门槛、第 6 项 INTC 本期不可执行、第 3 项只卖在单侧放大 σ 下仍更划算的合约、第 1 项至多 (b′)）："
           + "；".join(parts) + "。")
    if not sell:
        txt += "所以即使闸门全部通过，本期也没有一只可卖，第 1 项 (b′) 的规模无从适用。"
    else:
        txt += "仍可卖的只有 {{all.sell}}：还须你对它有第 0 项所说的明确漂移判断，规模至多按 (b′)（张数再乘 {{bp.f}}）。"
    return txt


def blk_lim15():
    """§9 第 15 项：σ 与跳空放大的敏感性覆盖了什么、没有覆盖什么（与 §0.1 第 2 项、§0.5 第 3 项一致）。"""
    miss = [t for t in AB if t not in joint_names()]
    return ("**σ 与跳空放大的敏感性只重算了模型 A 的“更划算”与选约。** σ 单侧放大（主口径）：所选合约由本文生成脚本调用定价引擎重算（§0.1 第 2 项）；"
            "全部候选的重新筛选先逐名复现筛选脚本的单侧放大变体（`research/cc14/screen/sensitivity.csv`），再加最小变动价位规则（§0.5 第 3 项）。"
            "σ 单侧放大并把跳空方差乘 {{jp.p23}} 倍：所选合约与全部候选的重新筛选都由本文生成脚本复算（§0.1 第 2 项、§0.5 第 3 项）。"
            "重新筛选只改模型 A 的 E[X] 与 P(被行权)，过滤、容量、每张压力损失与名字预算不随 σ 变；模型 B、拆分方案与持仓管理阈值表 B_max 没有在放大后重算，"
            "底价表另列了 σ 放大的一列（§6.1）" + ("；{{s3.miss}} 没有 2025–26 偏差比，不在重新筛选之内" if miss else "") + "。")


# ============================================================== 渲染
ALLOWED = [
    # 结构：章节、表号、标题编号、列表编号、条目编号
    r"§\s?\d+(\.\d+)*(\([a-f]\))?", r"表 \d+(\.\d+)*", r"^#+ \d+(\.\d+)*", r"^\s*\d+\. ", r"第 \d+ (条|项|栏|节)", r"第 \d+、\d+ 项",
    # 标签：闸门、方法、情景、策略、组名、代码、版本
    r"M-μ1(\[\w+\])?", r"M-μ2g15(\[\w+\])?", r"\b[GFRP][0-9]\b", r"μ[0-9]", r"U-δ0\.\d0", r"U-k\d+", r"13F", r"B-[12]",
    r"S&P 500", r"Nasdaq-100", r"CVaR5", r"q95", r"D11", r"IV30(ex)?", r"RV\d+", r"\bh(21|42)\b", r"cc14", r"c_R1", r"R1-open",
    r"10-Q", r"8-K", r"424B4", r"\bv\d+(\.\d+)?\b", r"\bQ\d\b", r"C1–C4", r"\bk = (4|8|16)\b", r"\bz = 1\b", r"模式 [12]",
    r"Versions/3\.12/bin/python3", r"GARCH\(1,1\)",
    # 日期与年份（数据日期另有登记，这里只放行格式）
    r"\d{4}-\d{2}-\d{2}", r"\d{4}-\d{2}", r"\d{4}–\d{2}\b", r"\d{4} 年", r"至 20\d{2}\b", r"20\d{2} 起", r"\bK\d+(\.\d+)?\b",
    # 公式常数
    r"½", r"/252", r"√252", r"365/DTE", r"e\^\{[^}]*\}", r"2\^\{[^}]*\}", r"1\{[^}]*\}", r"N\(0, 1\)", r"Φ⁻¹", r"\bd[12]\b",
    r"\bd\+1\b", r"C_\{d[+−]1\}", r"C_\{t−1\}", r"\(1 − P\)", r"\(1 − ", r"\(1 − 2\^\{−T/H\}\)", r"\)\) − 1", r"E\[e\^J\] = 1", r"100 × 张数",
    r"÷ 100\)", r"100 股", r"× 100\b", r"ln\(1 \+ g\)", r"u > 0\.90", r"u < 0\.10", r"μ = 0\b", r"应为 (20%|1\b|0\b)", r"(不含|含) 0\b", r"99% 分位", r"95% 分位", r"不小于 1\b", r"\) − 1\b", r"> 1(?![.,0-9])", r"max\(0, S − K\)", r"≈0",
    r"= 1 为校准", r"> 1 (即|表示)", r"（半衰期 1 年）", r"（半衰期 2 个月）", r"过去 (21|42|252) 日", r"容量 ≥ 1\b", r"5% 分位",
    r"(接近|跨|贴近|不小于|为|在|大于|小于|低于|高于|都) 0(?![.,0-9])", r"0 以(上|下)",
    r"(?<![0-9.,])[=<>≤≥] 0(?![.,0-9])",
    r"√max\(1, ", r"(<|小于) 1(?![.,0-9])", r"K/S − 1\b",
    # 反引号内是路径或命令，路径另行核对存在
    r"`[^`]*`",
]


def expand_blocks(text, blocks):
    for _ in range(5):
        found = False

        def sub(m):
            nonlocal found
            found = True
            return blocks[m.group(1)]()
        text = re.sub(r"\{\{BLOCK:([^}]+)\}\}", sub, text)
        if not found:
            return text
    raise SystemExit("BLOCK 嵌套过深")


def render(tables, blocks):
    tpl = "\n".join(ln for ln in TPL.read_text(encoding="utf-8").splitlines() if not ln.startswith("<!--"))
    tpl = expand_blocks(tpl, blocks)
    # 表格先生成（登记单元格）
    tables_md = {}
    leftovers = []
    for name in re.findall(r"\{\{TABLE:([^}]+)\}\}", tpl):
        if name not in tables:
            raise SystemExit(f"未定义的表格：{name}")
        if name in tables_md:
            raise SystemExit(f"表格重复引用：{name}")
        tb = tables[name]()
        tables_md[name] = tb.md()
        for txt in tb.static_texts():
            s_ = txt
            for pat in ALLOWED:
                s_ = re.sub(pat, " ", s_)
            if re.search(r"[0-9]", s_):
                leftovers.append((tb.tid, txt[:120]))
    # 占位符以外的数字
    in_code = False
    for i, ln in enumerate(tpl.splitlines(), 1):
        if ln.startswith("<!--"):
            continue
        s = re.sub(r"\{\{[^}]+\}\}", " ", ln)
        for pat in ALLOWED:
            s = re.sub(pat, " ", s)
        for m in re.finditer(r"[0-9]", s):
            leftovers.append((i, ln.strip()[:120]))
            break
    # 逐行替换，记录每个占位符所在的章节（替换后的标题）
    out_lines = []
    cur = "文首"
    titles = []
    for ln in tpl.splitlines():
        if ln.startswith("<!--"):
            continue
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
        "script": "src/cc14/doc/build_doc.py",
        "template": "src/cc14/doc/template.md",
        "template_sha256": hashlib.sha256(TPL.read_bytes()).hexdigest(),
        "spec": "research/cc14/MODEL_SPEC.md v0.3 §16",
        "doc": doc_path.relative_to(ROOT).as_posix() if doc_path.is_relative_to(ROOT) else str(doc_path),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "asof": ASOF,
        "python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
        "inputs_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in sorted(USED_FILES)},
        "engine_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in ENGINE_FILES},
        "n_entries": len(rows), "n_unused_definitions": len(unused),
    }
    md = ["# 策略文档数字登记（`research/STRATEGY_CC14.md`）", "",
          "本文件由 `src/cc14/doc/build_doc.py` 与策略文档同时生成，不要手改。策略文档里的每个数字（以及名单、合约、状态等数据文字）都来自下表的一行。",
          "csv 类按筛选条件取唯一一行（或按写明的聚合）再按格式键格式化；json 类按键路径取值；text 类在来源文件中按原文与定位字样找到一行，写法中的数字都须在该行出现；calc 类是两个取值的四则运算。",
          "“出现位置”是章节标题（行内，多个用“；”分隔）或表号（表格，另给行名与列名）。“机读条件”是 JSON，供 `src/cc14/verify_cc14_doc.py` 独立复核：从来源现场重算、按格式键重写，再到文档的对应位置逐字查找。",
          f"“左侧语境”是 JSON 列表，每次出现一项：[章节标题或表号, 该写法左边紧挨着的最多 {ANCHOR_LEN} 个字符]（以换行符开头表示从行首或单元格起首）。"
          f"“右侧语境”与之逐项对应：[章节标题或表号, 该写法右边紧挨着的最多 {RIGHT_LEN} 个字符]（以换行符结尾表示到行尾或单元格末尾）。"
          "核对时要求“左侧语境 + 写法 + 右侧语境”在该位置逐字出现，所以同一句或同一格里两个数字互换标签或次序、单位被改（如 bp 改成 %）、限定词被删（如“年化”）都会被发现。",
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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-doc", default=str(OUT_DOC))
    ap.add_argument("--out-reg", default=str(OUT_REG))
    a = ap.parse_args(argv)
    tables, blocks = build_content()
    out, leftovers = render(tables, blocks)
    if leftovers:
        print(f"模板中占位符以外的数字 {len(leftovers)} 行（不在允许清单内），不生成：", file=sys.stderr)
        for i, ctx in leftovers[:80]:
            print(f"  L{i}: {ctx}", file=sys.stderr)
        sys.exit(1)
    bad = [ln for ln in out.splitlines() if "—" in ln or re.search(r"(?<![0-9A-Za-z])–|–(?![0-9A-Za-z])", ln)]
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
        print(f"注意：定义了但未在文档中使用的登记 {len(unused)} 条：{unused[:20]}")


if __name__ == "__main__":
    main()
