"""verify_cc14_doc — cc14 策略文档的数字对账（规格 MODEL_SPEC v0.3 §16 第 6 条）。

对象：research/STRATEGY_CC14.md；登记表 research/cc14/doc_numbers.md（两者由 src/cc14/doc/build_doc.py 从模板生成）。
本脚本不 import 生成脚本，只按登记表的“机读条件”独立复核：

1. 来源复核：每一条登记从来源现场重算。
   csv：按筛选条件（等值、列表、比较运算）取行，按聚合取值，按格式键重写，须与登记的“文档中的写法”逐字相同；
   json：按键路径取值后同样重写；calc：两个取值做运算后重写（可嵌套）；
   derived：须调用定价引擎或跨文件汇总的派生量，本脚本独立实现同名函数（见“派生量”一节），并先复现上游 CSV 的对应值
   （engine 的余量与最小变动价位、rescreen 的最小变动价位规则与预算倍数、pmin 的 σ 放大底价、order_stat、set_stat 同样）；
   text：来源文件中须有一行同时含原文与定位字样，写法中的每个数字都须在该行出现（百分数按 ×100、÷100 也算）。
2. 位置查找：表格条目到“表号 + 行名 + 列名”的单元格里查找；行内条目到登记的每个章节里查找
   （章节取到下一个同级或更高级标题为止，章节内由生成脚本产出的表格先置空）。查找的是“左侧语境 + 写法 + 右侧语境”：
   登记表“左侧语境”列给出每次出现时数字左边紧挨着的文字（以换行符开头表示从行首或格首起），
   “右侧语境”列逐项对应给出右边紧挨着的文字（单位与限定，如 %、bp、美元/股、张；以换行符结尾表示到行尾或格尾），
   三者须逐字相连出现，写法后面不能紧接其他数字。所以同一句或同一格里两个数字互换标签或次序、单位被改、
   左侧的限定词（如“年化”）被删，核对即失败。缺右侧语境的条目直接判失败。
3. 未登记数字：文档每一行去掉该位置登记过的写法与允许清单（章节号、表号、日期格式、代码标签、公式常数、反引号内容等）后，
   不得再有阿拉伯数字。表格单元格只认该单元格登记的写法。
4. 结构：没有残留的 {{占位符}}；没有破折号（— 与不在两个字母数字之间的 –）；标题不重复；登记表条目数与表头声明一致。
5. 反引号里的路径都存在（相对项目根；含 <T>、<D>、* 的按通配查找）。

输出：research/cc14/V_status_verify_cc14_doc.json（status、各类检查计数、失败明细、输入 sha256）。
退出码：0 全部通过；1 有失败。只读：除上述状态文件外不写任何文件。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/verify_cc14_doc.py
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

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "research" / "STRATEGY_CC14.md"
REG = ROOT / "research" / "cc14" / "doc_numbers.md"
OUT = ROOT / "research" / "cc14" / "V_status_verify_cc14_doc.json"
MINUS = "−"
PATH_EXT = (".md", ".csv", ".py", ".json", ".parquet", ".sh", ".txt", ".pdf", ".xlsx")


# ============================================================== 格式（与生成脚本同义，独立实现）
def fnum(v, nd, scale=1.0, sign=False, suffix=""):
    x = float(v) * scale
    if not math.isfinite(x):
        raise ValueError("非有限值")
    if sign and x != 0:
        # 带正负号：非零值不能显示成无符号的 0；最多加 4 位小数，直到出现非零数字，否则保留符号
        k = nd
        for k in range(nd, nd + 5):
            if round(abs(x), k) != 0 and re.search(r"[1-9]", f"{abs(x):.{k}f}"):
                break
        return ("+" if x > 0 else MINUS) + f"{abs(x):,.{k}f}" + suffix
    s = f"{x:,.{nd}f}"
    zero = re.fullmatch(r"-?[0,.]+", s) is not None
    if s.startswith("-"):
        s = s[1:] if zero else MINUS + s[1:]
    elif sign and not zero:
        s = "+" + s
    return s + suffix


def fmt(key, v):
    m = re.fullmatch(r"(s?)([fpq])(\d)", key)
    if m:
        sign, kind, nd = m.group(1) == "s", m.group(2), int(m.group(3))
        if kind == "f":
            return fnum(v, nd, sign=sign)
        if kind == "p":
            return fnum(v, nd, 100, sign, "%")
        return fnum(v, nd, 1, sign, "%")
    truthy = str(v) in ("True", "true", "1", "1.0")
    if key == "i":
        return fnum(round(float(v)), 0)
    if key == "raw":
        return str(v)
    if key == "date":
        return str(v)[:10]
    if key == "yn":
        return "是" if truthy else "否"
    if key == "conf":
        return "已确认" if truthy else "估计"
    if key == "k":
        return f"K{float(v):g}"
    if key == "argv":
        return " ".join(str(x) for x in v)
    if key == "hz":
        return {"1y": "1 年", "3y": "3 年"}[str(v)]
    if key == "ci0":
        return {1: "CI 不含 0，为正", -1: "CI 不含 0，为负", 0: "CI 含 0"}[int(v)]
    if key == "blocks":
        pairs = [x.split(":") for x in str(v).split(";")]
        return "、".join(f"{a}（{int(b)} 块）" for a, b in pairs)
    if key == "cn":
        t = re.sub(r"'([^'\n]*)'", lambda m: "“" + m.group(1) + "”", str(v))
        for a, b in (("§11.7", "§6.1"), ("§11.5", "§6.4"), ("§9.0", "§4.2"), ("（§13.1）", ""), ("（§13.1，", "（"),
                     ("BE 月化 ", "盈亏平衡权利金（月化）"), ("BE 月化", "盈亏平衡权利金（月化）")):
            t = t.replace(a, b)
        return t
    if key == "gate":
        t = str(v)
        for a, b in (("not_applicable", "不适用"), ("pending", "待确认"), ("fail", "未过"), ("pass", "通过")):
            t = re.sub(r"\b" + a + r"\b", b, t)
        return t
    if key == "grade":
        return {"有且 CI 不含 0（为负）": "显著为负", "有且 CI 不含 0（为正）": "显著为正", "有但 CI 跨 0": "不显著", "样本不足": "样本不足", "无": "无"}[str(v)]
    if key == "selst":
        return {"no_sell": "不卖", "below_20pct": "限额下达不到覆盖下限", "ok": "卖", "reduced": "卖（张数降到预算内）"}[str(v)]
    if key == "evnote":
        t = fmt("cn", v)
        for a, b in (("declared；", ""), ("estimated；", ""), ("scheduled；", ""), (" USD/股", " 美元/股")):
            t = t.replace(a, b)
        months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
        t = re.sub(r"\b(" + "|".join(months) + r") (\d{1,2})-(\d{1,2})\b",
                   lambda m: f"{months.index(m.group(1)) + 1} 月 {m.group(2)} 日到 {m.group(3)} 日", t)
        return re.sub(r"(?<=[\u4e00-\u9fff]) [A-Z][A-Za-z' ]*$", "", t)
    if key == "tier":
        return {"A": "A", "B": "B", "C": "C", "none": "无持仓"}[str(v)]
    if key == "mukey":
        m = re.fullmatch(r"mu([0-4])", str(v))
        if not m:
            raise KeyError(f"未知漂移情景键 {v}")
        return "μ" + m.group(1)
    if key == "capb":
        return {"OI": "OI", "volume": "成交量", "batch": "分批可完成量", "压力": "压力"}[str(v)]
    if key == "tick":
        return {"penny": "penny 类", "nonpenny": "非 penny 类"}[str(v)]
    if key == "fav3":
        return {1: "是", 0: "否，约为 0（不足一个最小变动价位）", -1: "否"}[int(v)]
    if key == "mgn":
        return {1: "仍为正", 0: "约为 0（不足一个最小变动价位）", -1: "为负"}[int(v)]
    raise KeyError(f"未知格式键 {key}")


# ============================================================== 来源取值
_CSV: dict[str, pd.DataFrame] = {}
_JSON: dict[str, object] = {}
_TXT: dict[str, list[str]] = {}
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


_PQ: dict[str, pd.DataFrame] = {}


def load_parquet(rel):
    if rel not in _PQ:
        _PQ[rel] = pd.read_parquet(ROOT / rel)
        SOURCES.add(rel)
    return _PQ[rel]


def load_txt(rel):
    if rel not in _TXT:
        _TXT[rel] = (ROOT / rel).read_text(encoding="utf-8").splitlines()
        SOURCES.add(rel)
    return _TXT[rel]


def select(df, where):
    keep = pd.Series(True, index=df.index)
    for col, cond in where.items():
        if col not in df.columns:
            raise KeyError(f"列 {col} 不存在")
        s = df[col]
        if isinstance(cond, dict):
            for op, x in cond.items():
                num = pd.to_numeric(s, errors="coerce")
                if op == "gt":
                    keep &= (num > x).fillna(False)
                elif op == "ge":
                    keep &= (num >= x).fillna(False)
                elif op == "lt":
                    keep &= (num < x).fillna(False)
                elif op == "le":
                    keep &= (num <= x).fillna(False)
                elif op == "ne":
                    keep &= s.astype(str) != str(x)
                elif op == "notna":
                    keep &= s.notna() if x else s.isna()
                elif op == "startswith":
                    keep &= s.astype(str).str.startswith(x)
                elif op == "contains":
                    keep &= s.astype(str).str.contains(x, regex=False)
                else:
                    raise KeyError(f"未知运算 {op}")
        elif isinstance(cond, list):
            keep &= s.astype(str).isin([str(x) for x in cond])
        elif isinstance(cond, bool):
            keep &= s.astype(str) == str(cond)
        elif isinstance(cond, (int, float)):
            keep &= (pd.to_numeric(s, errors="coerce") - cond).abs() < 1e-9
        else:
            keep &= s.astype(str) == str(cond)
    return df[keep]


def value_of(spec):
    kind = spec["kind"]
    if kind == "csv":
        sub = select(load_csv(spec["file"]), spec.get("where", {}))
        agg, col = spec.get("agg"), spec["col"]
        if agg is None:
            if len(sub) != 1:
                raise KeyError(f"筛选得到 {len(sub)} 行（应为 1 行）")
            v = sub.iloc[0][col]
        elif agg == "count":
            return len(sub)
        else:
            if len(sub) == 0:
                raise KeyError("筛选得到 0 行")
            if agg == "list":
                return "、".join(dict.fromkeys(sub[col].astype(str)))
            if agg == "nunique":
                return int(sub[col].nunique())
            if agg.startswith("argmax:") or agg.startswith("argmin:"):
                key = pd.to_numeric(sub[agg[7:]], errors="coerce")
                v = sub.loc[key.idxmax() if agg.startswith("argmax:") else key.idxmin(), col]
            else:
                v = getattr(pd.to_numeric(sub[col], errors="coerce"), agg)()
        if hasattr(v, "item"):
            v = v.item()
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("值为空")
        return v
    if kind == "json":
        o = load_json(spec["file"])
        for p in spec["path"]:
            o = o[p]
        return o
    if kind == "calc":
        a, b = value_of(spec["a"]), value_of(spec["b"])
        op = spec["op"]
        if op == "ci0":        # a、b 为 CI 下界、上界：整体在 0 以上为 1，整体在 0 以下为 −1，否则 0
            return 1 if float(a) > 0 else (-1 if float(b) < 0 else 0)
        if op == "rdiff":
            return a / b - 1
        if op == "maxdev1":    # a、b 为以 1 为目标的 CI 下界、上界
            return max(1 - a, b - 1)
        if op == "m1":
            return a - 1
        if op == "gt":
            return bool(a > b)
        if op == "lt":
            return bool(a < b)
        return {"div": a / b if b else float("nan"), "sub": a - b, "add": a + b, "mul": a * b}[op]
    if kind == "derived":
        return DERIVED_V[spec["fn"]](spec)
    raise KeyError(f"未知类型 {kind}")


# ============================================================== 派生量（与生成脚本同义，独立实现）
SCR = "research/cc14/screen"
_ENGINE = None


def engine_mods():
    """定价引擎只在遇到 engine 类派生量时才载入。"""
    global _ENGINE
    if _ENGINE is None:
        if str(ROOT / "src") not in sys.path:
            sys.path.insert(0, str(ROOT / "src"))
        from cc14.model import common, core, jumps  # noqa: E402
        _ENGINE = (common, core, jumps)
    return _ENGINE


def cand_row(tk, contract):
    df = load_csv(f"{SCR}/candidates_{tk}.csv")
    hit = df[df["contract"].astype(str) == str(contract)]
    if len(hit) != 1:
        raise KeyError(f"candidates_{tk}.csv：{contract} 有 {len(hit)} 行")
    return hit.iloc[0]


def scalar(x):
    import numpy as np
    return float(np.asarray(x, float).reshape(-1)[0])


TICKS_FILE = "research/cc14/facts/tick_classes.csv"


def tick_at(tk, price):
    """卖价上的最小变动价位：低于 tick_breakpoint 用 tick_below_3，否则用 tick_at_or_above_3。"""
    r = select(load_csv(TICKS_FILE), {"ticker": tk}).iloc[0]
    return float(r["tick_below_3"]) if float(price) < float(r["tick_breakpoint"]) - 1e-9 else float(r["tick_at_or_above_3"])


def margin_class(m, t):
    if m >= t:
        return 1
    if m <= -t:
        return -1
    return 0


def v_engine_one(tk, contract, spec, out):
    import numpy as np
    common, core, jumps = engine_mods()
    row = cand_row(tk, contract)
    inp = select(load_csv(f"{SCR}/inputs.csv"), {"ticker": tk}).iloc[0]
    t0, e = pd.Timestamp(str(inp["asof"])[:10]), pd.Timestamp(str(row["expiry"])[:10])
    jd, js, cross, nex = jumps.jump_dist_for(tk, t0, e)
    if bool(cross) != (str(row["cross"]) == "True") or int(nex) != int(row["n_ex"]):
        raise ValueError("跨财报判定与 candidates 不一致")
    dv = common.dividends_between(tk, t0, t0 + pd.Timedelta(days=400))
    amt = None if dv.empty else dv["amount"].to_numpy(float)
    tau = None if dv.empty else ((dv["ex_date"] - t0).dt.days / 365.0).to_numpy()
    vf = core.var_factor(N=int(row["N"]), n_ex=int(row["n_ex"]))
    bid = np.array([float(row["bid"])])

    def price(sigma, jmult):
        return core.Pricer(float(inp["S"]), np.array([float(row["strike"])]), float(row["T"]), float(inp["r"]), sigma, vf,
                           cross=np.array([bool(cross)]), jumps=jd, jump_scale=(js * jmult if jd is not None else None),
                           div_amt=amt, div_tau=tau)
    ref = scalar(price(float(row["sigma_used"]), 1.0).expected_excess(bid, float(row["mu_base"])))
    if abs(ref - float(row["A_ex_base"])) > 1e-9 * max(1.0, abs(ref)):
        raise ValueError(f"{tk} {contract}：复现 A_ex_base 失败")
    h = "h21" if float(row["h_xi"]) <= 30 else "h42"
    sigma = float(row["sigma_used"]) if not spec.get("sigma_var") else float(inp[spec["sigma_var"] + "_" + h])
    jm = math.sqrt(float(value_of(spec["jump_var_ratio"]))) if isinstance(spec.get("jump_var_ratio"), dict) and jd is not None else 1.0
    pr = price(sigma, jm)
    if out == "mu_star":
        return scalar(pr.mu_star(bid))
    usd = scalar(pr.expected_excess(bid, float(row["mu_base"])))
    if out in ("margin_usd", "tick_usd", "cls"):
        t = tick_at(tk, float(row["bid"]))
        if abs(t - float(row["tick"])) > 1e-12:
            raise ValueError(f"{tk} {contract}：最小变动价位与 candidates 的 tick 列不一致")
        m = usd - float(row["delta_wc"]) * float(inp["S"])
        return {"margin_usd": m, "tick_usd": t, "cls": margin_class(m, t)}[out]
    x = usd / float(inp["S"])
    return x * 100.0 if out == "ex_pct" else x


def v_engine(spec):
    if spec.get("sigma_vars"):      # 每个 σ 变体 × 每条腿，取最小
        if spec.get("agg") != "min":
            raise ValueError("sigma_vars 只配 agg = min")
        return min(v_engine_one(spec["ticker"], c, dict(spec, sigma_var=s), spec["out"]) for s in spec["sigma_vars"] for c in spec["contracts"])
    vals = [v_engine_one(spec["ticker"], c, spec, spec["out"]) for c in spec["contracts"]]
    if spec.get("agg") == "min":
        return min(vals)
    if spec.get("agg") == "wmean":      # 按 weights（各腿张数）加权
        w = [float(value_of(x)) for x in spec["weights"]]
        if len(w) != len(vals):
            raise ValueError("weights 与 contracts 个数不同")
        return sum(v * x for v, x in zip(vals, w)) / sum(w)
    if len(vals) != 1:
        raise ValueError("多张合约须给 agg")
    return vals[0]


def v_engine_names(spec):
    keep = []
    legs = spec.get("legs") or {}
    for tk in spec["tickers"]:
        cts = legs.get(tk) or [select(load_csv(f"{SCR}/decisions.csv"), {"ticker": tk}).iloc[0]["contract"]]
        if spec.get("tick_rule"):          # 余量三分类，整单取各腿最差
            k = min(v_engine_one(tk, ct, spec, "cls") for ct in cts)
            if k == {"neg": -1, "zero": 0, "pos": 1}[spec["sign"]]:
                keep.append(tk)
            continue
        x = min(v_engine_one(tk, ct, spec, "ex_pct") for ct in cts)      # 拆分名字按整单：各腿最小
        if (spec["sign"] == "neg" and x < 0) or (spec["sign"] == "pos" and x > 0):
            keep.append(tk)
    return "、".join(keep) or "无"


_RS = {}


def v_rescreen_one(tk, sigma_var, jvr, tick=False, scale=1.0):
    """用户规则与压力步骤下的重新选约（独立实现）：只重算模型 A 的 E[X|μ_base] 与 P(被行权)，
    过滤、容量、每张压力损失、预算与 δ 取 candidates_<T>.csv；先复现 A_ex_base。σ 缺失返回 None。
    tick：“更划算”另要求余量 E[X] − δ·S 不小于 bid 上的最小变动价位；scale：名字预算的倍数。"""
    import numpy as np
    k = (tk, sigma_var, jvr, bool(tick), float(scale))
    if k in _RS:
        return _RS[k]
    common, core, jumps = engine_mods()
    df = load_csv(f"{SCR}/candidates_{tk}.csv").reset_index(drop=True)
    inp = select(load_csv(f"{SCR}/inputs.csv"), {"ticker": tk}).iloc[0]
    t0 = pd.Timestamp(str(inp["asof"])[:10])
    S, r = float(inp["S"]), float(inp["r"])
    dv = common.dividends_between(tk, t0, t0 + pd.Timedelta(days=400))
    amt = None if dv.empty else dv["amount"].to_numpy(float)
    tau = None if dv.empty else ((dv["ex_date"] - t0).dt.days / 365.0).to_numpy()
    ex = np.full(len(df), np.nan)
    pa = np.full(len(df), np.nan)
    for e in sorted(df["expiry"].unique()):
        idx = np.flatnonzero((df["expiry"] == e).to_numpy())
        g = df.iloc[idx]
        jd, js, cross, nex = jumps.jump_dist_for(tk, t0, pd.Timestamp(str(e)[:10]))
        if set(g["cross"].astype(str)) != {str(bool(cross))} or set(g["n_ex"].astype(int)) != {int(nex)}:
            raise ValueError(f"{tk} {e}：跨财报判定与 candidates 不一致")
        vf = core.var_factor(N=int(g["N"].iloc[0]), n_ex=int(nex))
        K, p = g["strike"].to_numpy(float), g["p"].to_numpy(float)
        mb, T = float(g["mu_base"].iloc[0]), float(g["T"].iloc[0])

        def price(sigma, jmult):
            return core.Pricer(S, K, T, r, sigma, vf, cross=np.full(len(g), bool(cross)), jumps=jd,
                               jump_scale=(js * jmult if jd is not None else None), div_amt=amt, div_tau=tau)
        ref = np.asarray(price(float(g["sigma_used"].iloc[0]), 1.0).expected_excess(p, mb)[0], float).reshape(-1)
        if np.max(np.abs(ref - g["A_ex_base"].to_numpy(float)) / np.maximum(1.0, np.abs(ref))) > 1e-9:
            raise ValueError(f"{tk} {e}：复现 A_ex_base 失败")
        h = "h21" if float(g["h_xi"].iloc[0]) <= 30 else "h42"
        sigma = float(inp["iv30_ex"]) if sigma_var == "sigma_IV30ex" else float(inp[sigma_var + "_" + h])
        if not math.isfinite(sigma):
            _RS[k] = None
            return None
        jm = math.sqrt(float(jvr)) if (jvr is not None and jd is not None) else 1.0
        x, q = price(sigma, jm).expected_excess(p, mb)
        ex[idx] = np.asarray(x, float).reshape(-1)
        pa[idx] = np.asarray(q, float).reshape(-1)
    tf = lambda c: (df[c].astype(str) == "True").to_numpy()
    dlt = float(df["delta_wc"].iloc[0])
    fav = ex / S > dlt
    if tick:
        tks = np.array([tick_at(tk, b) for b in df["bid"].to_numpy(float)])
        if np.max(np.abs(tks - df["tick"].to_numpy(float))) > 1e-12:
            raise ValueError(f"{tk}：最小变动价位与 candidates 的 tick 列不一致")
        fav = fav & ((ex - dlt * S) >= tks)
    ok = tf("pass_all") & fav
    y, d, K = df["ann_bid_yield"].to_numpy(float), df["dte"].to_numpy(float), df["strike"].to_numpy(float)
    L, bud = df["stress_loss_per_contract"].to_numpy(float), float(df["budget_usd"].iloc[0]) * float(scale)
    nt = int(inp["n20"]) if int(inp["n20"]) > 0 else 1
    res = core.select_with_stress(core.rank_user_rule(ok, y, pa, d, K), L, bud, nt, nt)
    out = {"status": "no_sell", "contract": None, "n": 0, "n_eligible": int(ok.sum()), "ex_pct": float("nan")}
    if res["status"] == "ok":
        i, n, st = int(res["pick"]), nt, "ok"
    else:
        cap = df["cap"].to_numpy(float)
        pool = fav & tf("pass_bid") & tf("pass_spread") & tf("pass_oi") & (cap >= 1)
        order = core.rank_user_rule(pool, y, pa, d, K)
        if not len(order):
            _RS[k] = out
            return out
        nmax = np.array([max(0, min(nt, cap[j], (math.floor(bud / L[j] + 1e-9) if L[j] > 0 else math.inf))) for j in order])
        best = [j for j, m in zip(order, nmax) if m == nmax.max()]
        i = min(best, key=lambda j: (L[j], list(order).index(j)))
        n = int(nmax.max())
        st = "reduced" if n >= nt else "below_20pct"
    out.update(status=st, contract=str(df["contract"].iloc[i]), n=int(n), ex_pct=float(ex[i] / S * 100.0))
    _RS[k] = out
    return out


def v_rescreen_checked(tk, sigma_var, spec):
    sn = select(load_csv(f"{SCR}/sensitivity.csv"), {"variant": sigma_var, "ticker": tk})
    if len(sn) != 1:
        raise KeyError(f"sensitivity.csv：{sigma_var} × {tk} 有 {len(sn)} 行")
    row = sn.iloc[0]
    b = v_rescreen_one(tk, sigma_var, None)
    want = row["select_contract"] if isinstance(row["select_contract"], str) else None
    if b is None or (b["status"], b["contract"], b["n_eligible"]) != (str(row["select_status"]), want, int(row["n_eligible"])):
        raise ValueError(f"{tk} {sigma_var}：复现 sensitivity.csv 的重新筛选失败")
    jvr = float(value_of(spec["jump_var_ratio"])) if isinstance(spec.get("jump_var_ratio"), dict) else None
    scale = float(value_of(spec["budget_scale"])) if isinstance(spec.get("budget_scale"), dict) else 1.0
    return v_rescreen_one(tk, sigma_var, jvr, bool(spec.get("tick_rule")), scale)


def v_rescreen(spec):
    return v_rescreen_checked(spec["ticker"], spec["sigma_var"], spec)[spec["out"]]


def v_rescreen_names(spec):
    keep = [tk for tk in spec["tickers"]
            if (v_rescreen_checked(tk, spec["sigma_var"], spec)["status"] != "no_sell") == (spec["sign"] == "sell")]
    return "、".join(keep) or "无"


def v_rescreen_elig(spec):
    return sum(int(v_rescreen_checked(tk, spec["sigma_var"], spec)["n_eligible"]) for tk in spec["tickers"])


def sell_round_up(price, tk):
    """卖价向上取整（独立实现）：按整数美分，先用低档价位取整；结果不低于分界价时改用高档价位。"""
    r = select(load_csv(TICKS_FILE), {"ticker": tk}).iloc[0]
    lo, hi, br = round(float(r["tick_below_3"]) * 100), round(float(r["tick_at_or_above_3"]) * 100), float(r["tick_breakpoint"]) * 100
    cents = round(float(price) * 100.0, 6)
    up = math.ceil(cents / lo - 1e-9) * lo
    if up >= br - 1e-9:
        up = math.ceil(cents / hi - 1e-9) * hi
    return round(up / 100.0, 2)


def v_pmin(spec):
    """底价表一格在 σ 变体下的值：先在 candidates 的 sigma_used 下复现 pmin_tables.csv 的 p_min 与 p_min_tick_up。"""
    import numpy as np
    common, core, jumps = engine_mods()
    tk, ct = spec["ticker"], spec["contract"]
    tab = select(load_csv(f"{SCR}/pmin_tables.csv"), {"ticker": tk, "rule": spec["rule"], "contract": ct, "S_mult": float(spec["S_mult"])})
    if len(tab) != 1:
        raise KeyError(f"pmin_tables.csv：{tk} {ct} 有 {len(tab)} 行")
    g = tab.iloc[0]
    row = cand_row(tk, ct)
    inp = select(load_csv(f"{SCR}/inputs.csv"), {"ticker": tk}).iloc[0]
    t0 = pd.Timestamp(str(inp["asof"])[:10])
    jd, js, cross, nex = jumps.jump_dist_for(tk, t0, pd.Timestamp(str(row["expiry"])[:10]))
    if bool(cross) != (str(row["cross"]) == "True") or int(nex) != int(row["n_ex"]):
        raise ValueError("跨财报判定与 candidates 不一致")
    dv = common.dividends_between(tk, t0, t0 + pd.Timedelta(days=400))
    amt = None if dv.empty else dv["amount"].to_numpy(float)
    tau = None if dv.empty else ((dv["ex_date"] - t0).dt.days / 365.0).to_numpy()
    vf = core.var_factor(N=int(row["N"]), n_ex=int(row["n_ex"]))
    S1 = float(g["S_entry"]) * float(spec["S_mult"])
    if abs(float(g["S_entry"]) - float(inp["S"])) > 1e-9 or abs(float(g["sigma"]) - float(row["sigma_used"])) > 1e-12:
        raise ValueError(f"{tk} {ct}：pmin_tables 的入场价或 σ 与上游不一致")

    def floor_at(sigma):
        pr = core.Pricer(S1, np.array([float(row["strike"])]), float(row["T"]), float(inp["r"]), sigma, vf, cross=np.array([bool(cross)]),
                         jumps=jd, jump_scale=(js if jd is not None else None), div_amt=amt, div_tau=tau)
        return scalar(pr.p_min(float(row["mu_base"])))
    base = floor_at(float(row["sigma_used"]))
    if abs(base - float(g["p_min"])) > 1e-9 * max(1.0, abs(base)):
        raise ValueError(f"{tk} {ct}：复现 p_min 失败")
    if abs(sell_round_up(base, tk) - float(g["p_min_tick_up"])) > 1e-9:
        raise ValueError(f"{tk} {ct}：复现 p_min_tick_up 失败")
    h = "h21" if float(row["h_xi"]) <= 30 else "h42"
    alt = floor_at(float(inp[spec["sigma_var"] + "_" + h]))
    if spec["out"] == "p_min":
        return alt
    if spec["out"] == "floor_up":
        return sell_round_up(max(base, alt), tk)
    raise KeyError(spec["out"])


def v_order_stat(spec):
    """整单各腿在 candidates_<T>.csv 上的 IV/σ 或 P(被行权) 的最小、最大；决策合约先与上游核对。"""
    dec = load_csv(f"{SCR}/decisions.csv")
    out = []
    for tk, cts in spec["legs"].items():
        chosen = str(select(dec, {"ticker": tk}).iloc[0]["contract"])
        for ct in cts:
            row = cand_row(tk, ct)
            if spec["out"] == "iv_over_sigma":
                x = float(row["implied_volatility"]) / float(row["sigma_used"])
                if ct == chosen:
                    ref = select(load_csv("research/cc14/backtest/calibration/moneyness_picks.csv"),
                                 {"ticker": tk, "contract": ct, "rules": {"contains": "user"}}).iloc[0]["iv_over_sigma"]
                    if abs(x - float(ref)) > 1e-9 * max(1.0, abs(x)):
                        raise ValueError(f"{tk} {ct}：IV/σ 与 moneyness_picks.csv 不一致")
            elif spec["out"] == "p_assign":
                x = float(row["A_p_assign"])
                if ct == chosen and abs(x - float(select(dec, {"ticker": tk}).iloc[0]["p_assign_A"])) > 1e-9:
                    raise ValueError(f"{tk} {ct}：P(被行权) 与 decisions.csv 不一致")
            else:
                raise KeyError(spec["out"])
            out.append(x)
    return max(out) if spec["agg"] == "max" else min(out)


def v_set_stat(spec):
    """合约集合（portfolio_stress.csv 逐名行）：最小 μ*（candidates 的 A_mu_star），或改动输入后整单余量三分类都为 1 的名字数、名字。"""
    rows, _ = pf_rows(spec["set"])
    dec = load_csv(f"{SCR}/decisions.csv")
    if spec["out"] == "mu_star_min":
        xs = []
        for _, x in rows.iterrows():
            v = float(cand_row(x["ticker"], x["contract"])["A_mu_star"])
            d = select(dec, {"ticker": x["ticker"]}).iloc[0]
            if str(d["contract"]) == str(x["contract"]) and abs(v - float(d["mu_star_A"])) > 1e-9 * max(1.0, abs(v)):
                raise ValueError(f"{x['ticker']}：μ* 与 decisions.csv 不一致")
            xs.append(v)
        return min(xs)
    keep = []
    for tk in dict.fromkeys(rows["ticker"]):
        if all(v_engine_one(tk, ct, spec, "cls") == 1 for ct in rows[rows["ticker"] == tk]["contract"]):
            keep.append(tk)
    if spec["out"] == "n_fav":
        return len(keep)
    if spec["out"] == "fav_names":
        return "、".join(keep) or "无"
    raise KeyError(spec["out"])


def pf_rows(set_):
    ps = load_csv(f"{SCR}/portfolio_stress.csv")
    return ps[(ps["set"] == set_) & (ps["scope"] == "name")], ps[(ps["set"] == set_) & (ps["scope"] == "portfolio")].iloc[0]


def v_hstress(spec):
    rows, port = pf_rows(spec["set"])
    fund = float(port["D11_usd"]) * 1e4 / float(port["D11_bp"])
    inp = load_csv(f"{SCR}/inputs.csv").set_index("ticker")
    px = load_csv("data/cc14/prices_daily.csv")
    total = 0.0
    for _, x in rows.iterrows():
        c = cand_row(x["ticker"], x["contract"])
        S0, r0 = float(inp.loc[x["ticker"], "S"]), float(inp.loc[x["ticker"], "r"])
        fee = 0.01

        def lossf(g):
            return 100.0 * float(x["n_contracts"]) * (max(S0 * math.exp(g) - float(c["strike"]), 0.0) - float(c["bid"]) * math.exp(r0 * float(c["T"])) + fee)
        if abs(lossf(float(x["gain_used"])) - float(x["loss_usd"])) > 1e-6 * max(1.0, abs(float(x["loss_usd"]))):
            raise ValueError(f"{x['ticker']}：复现 loss_usd 失败（费用或公式不一致）")
        if str(x["gain_source"]) != "窗口实际涨幅":
            total += lossf(float(x["gain_used"]))
            continue
        d = px["date"].astype(str).str[:10]
        cl = px[(px["ticker"] == x["ticker"]) & (d >= str(x["window_start"])[:10]) & (d <= str(x["window_end"])[:10])]
        cl = cl.sort_values("date")["close"].astype(float).tolist()
        if abs(math.log(cl[-1] / cl[0]) - float(x["name_gain_log"])) > 1e-9:
            raise ValueError(f"{x['ticker']}：复现窗口涨幅失败")
        n = min(int(c["N"]), len(cl) - 1)
        total += lossf(max(math.log(cl[i + n] / cl[i]) for i in range(0, len(cl) - n)))
    bp = total / fund * 1e4
    return {"loss_usd": total, "loss_bp": bp, "pct_set_d11": bp / float(port["set_D11_bp"]) * 100.0}[spec["out"]]


def v_set_ex(spec):
    rows, port = pf_rows(spec["set"])
    fund = float(port["D11_usd"]) * 1e4 / float(port["D11_bp"])
    usd = sum(100.0 * float(x["n_contracts"]) * float(cand_row(x["ticker"], x["contract"])["A_ex_" + spec["mu"]]) * 365.0
              / float(cand_row(x["ticker"], x["contract"])["dte"]) for _, x in rows.iterrows())
    return usd / fund * 1e4


def v_bt_fund(spec):
    rows, _ = pf_rows(spec["set"])
    be = load_csv(f"{SCR}/backtest_evidence.csv").set_index("ticker")
    sl = load_csv(f"{SCR}/stress_limits.csv").set_index("ticker")
    out = 0.0
    for tk in dict.fromkeys(rows["ticker"]):
        f = be.loc[tk, "bt_all_fund_bp_per_year"]
        if spec.get("need_ci") and pd.isna(be.loc[tk, "bt_all_fund_bp_lo"]):
            continue
        if pd.notna(f):
            out += float(f) * float(rows[rows["ticker"] == tk]["n_contracts"].sum()) / float(sl.loc[tk, "n20"])
    return out


def v_margin_names(spec):
    th = float(value_of(spec["threshold"]))
    dec = load_csv(f"{SCR}/decisions.csv")
    keep = []
    for tk in spec["tickers"]:
        r = select(dec, {"ticker": tk}).iloc[0]
        if ((float(r["sigma_star"]) / float(r["sigma_P"]) - 1) < th) == bool(spec["below"]):
            keep.append(tk)
    return "、".join(keep) or "无"


def v_cmp_names(spec):
    df = load_csv(spec["file"])
    keep = []
    for tk in spec["tickers"]:
        r = select(df, {"ticker": tk}).iloc[0]
        a, b = float(r[spec["a"]]), float(r[spec["b"]])
        if (spec["op"] == "gt" and a > b) or (spec["op"] == "lt" and a < b):
            keep.append(tk)
    return "、".join(keep) or "无"


def v_trades_stat(spec):
    sub = select(load_parquet(spec["file"]), spec.get("where", {}))
    if sub.empty:
        raise KeyError("筛选得到 0 行")
    x = pd.to_numeric(sub[spec["col"]], errors="coerce")
    how = spec["stat"]
    if how == "count":
        return len(sub)
    if how == "n_offsets":
        return int(sub["offset"].nunique())
    if how == "per_offset":
        return len(sub) / sub["offset"].nunique()
    if how == "n_unique":
        return int(sub[["ticker", "t", "expiry", "strike"]].drop_duplicates().shape[0])
    if how == "share_ge":
        return float((x >= float(spec["x"])).sum() / len(x))
    return float({"median": x.median, "mean": x.mean, "max": x.max}[how]())


DERIVED_V = {"engine": v_engine, "engine_names": v_engine_names, "rescreen": v_rescreen, "rescreen_names": v_rescreen_names, "hstress": v_hstress, "set_ex": v_set_ex, "bt_fund": v_bt_fund,
             "margin_names": v_margin_names, "cmp_names": v_cmp_names, "trades_stat": v_trades_stat, "rescreen_elig": v_rescreen_elig,
             "pmin": v_pmin, "order_stat": v_order_stat, "set_stat": v_set_stat}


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
    return any(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) for x in pool for a, b in ((d, x), (d / 100, x), (d, x / 100)))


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
        # 生成的表格：“**表 X …**”标题下的第一张表
        self.tables = {}
        for i, ln in enumerate(self.lines):
            m = re.match(r"^\*\*(表 [0-9.]+?)(?=[ *])", ln)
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
            self.tables[tid] = {"span": (a, j), "header": block[0], "rows": block[2:], "caption_line": i}
        self.masked = list(self.lines)
        self.table_line = {}
        for tid, t in self.tables.items():
            a, b = t["span"]
            for k in range(a, b):
                self.masked[k] = ""
                self.table_line[k] = tid
        # 每行所属的最内层章节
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
        raise KeyError(f"找不到章节：{title}")


def has_anchored(text, anchor, tok, right=""):
    """text 中“左侧语境 + 写法 + 右侧语境”逐字相连出现，且写法后不紧接数字。
    左侧语境以换行符开头表示行首或格首，右侧语境以换行符结尾表示行尾或格尾：text 前后各补一个换行符以匹配首行与末行。"""
    return re.search(re.escape(anchor + tok) + r"(?![0-9]|[.,][0-9])" + re.escape(right), "\n" + text + "\n") is not None


def has_token(text, tok):
    return re.search(r"(?<![0-9.,])" + re.escape(tok) + r"(?![0-9]|[.,][0-9])", text) is not None


def strip_token(text, tok):
    return re.sub(r"(?<![0-9.,])" + re.escape(tok) + r"(?![0-9]|[.,][0-9])", " ", text)


# 允许清单：结构编号、标签、日期格式、公式常数与反引号内容（与生成脚本的清单同义，独立维护）
ALLOWED = [
    r"§\s?\d+(\.\d+)*(\([a-f]\))?", r"表 \d+(\.\d+)*", r"^#+ \d+(\.\d+)*", r"^\s*\d+\. ", r"第 \d+ (条|项|栏|节)", r"第 \d+、\d+ 项",
    r"M-μ1(\[\w+\])?", r"M-μ2g15(\[\w+\])?", r"\b[GFRP][0-9]\b", r"μ[0-9]", r"U-δ0\.\d0", r"U-k\d+", r"13F", r"B-[12]",
    r"S&P 500", r"Nasdaq-100", r"CVaR5", r"q95", r"D11", r"IV30(ex)?", r"RV\d+", r"\bh(21|42)\b", r"cc14", r"c_R1", r"R1-open",
    r"10-Q", r"8-K", r"424B4", r"\bv\d+(\.\d+)?\b", r"\bQ\d\b", r"C1–C4", r"\bk = (4|8|16)\b", r"\bz = 1\b", r"模式 [12]",
    r"Versions/3\.12/bin/python3", r"GARCH\(1,1\)",
    r"\d{4}-\d{2}-\d{2}", r"\d{4}-\d{2}", r"\d{4}–\d{2}\b", r"\d{4} 年", r"至 20\d{2}\b", r"20\d{2} 起", r"\bK\d+(\.\d+)?\b",
    r"½", r"/252", r"√252", r"365/DTE", r"e\^\{[^}]*\}", r"2\^\{[^}]*\}", r"1\{[^}]*\}", r"N\(0, 1\)", r"Φ⁻¹", r"\bd[12]\b",
    r"\bd\+1\b", r"C_\{d[+−]1\}", r"C_\{t−1\}", r"\(1 − P\)", r"\(1 − ", r"\(1 − 2\^\{−T/H\}\)", r"\)\) − 1", r"E\[e\^J\] = 1",
    r"100 × 张数", r"÷ 100\)", r"100 股", r"× 100\b", r"ln\(1 \+ g\)", r"u > 0\.90", r"u < 0\.10", r"μ = 0\b",
    r"应为 (20%|1\b|0\b)", r"(不含|含) 0\b", r"99% 分位", r"95% 分位", r"不小于 1\b", r"\) − 1\b", r"> 1(?![.,0-9])",
    r"max\(0, S − K\)", r"≈0", r"= 1 为校准", r"> 1 (即|表示)", r"（半衰期 1 年）", r"（半衰期 2 个月）", r"过去 (21|42|252) 日",
    r"容量 ≥ 1\b", r"5% 分位", r"(接近|跨|贴近|不小于|为|在|大于|小于|低于|高于|都) 0(?![.,0-9])", r"0 以(上|下)",
    r"(?<![0-9.,])[=<>≤≥] 0(?![.,0-9])", r"`[^`]*`",
    r"√max\(1, ", r"(<|小于) 1(?![.,0-9])", r"K/S − 1\b",
]


def residual_digits(text, tokens):
    """原文上分别标出允许清单与该位置登记写法覆盖的字符（两者互不改写对方的匹配），返回未被覆盖的数字。"""
    cov = [False] * len(text)

    def mark(a, b):
        for k in range(a, b):
            cov[k] = True
    for pat in ALLOWED:
        for m in re.finditer(pat, text):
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


# ============================================================== 路径
def path_tokens(span):
    out = []
    for t in re.findall(r"[\w./<>*\-]+", span):
        t = t.strip("[](),，.").split(":")[0]
        if not t:
            continue
        if re.match(r"^(research|src|data|config)/", t) or (t.endswith(PATH_EXT) and "/" in t):
            out.append(t)
    return out


SELF_OUTPUTS = {p.relative_to(ROOT).as_posix() for p in (DOC, REG, OUT)}


def path_exists(t, out_path):
    if t in SELF_OUTPUTS or (ROOT / t).resolve() == out_path.resolve():
        return True     # 本流水线自己的输出（文档、登记表、状态文件）；测试时写在别处
    t2 = re.sub(r"<[^>]+>", "*", t)
    if "*" in t2:
        return bool(glob.glob(str(ROOT / t2)))
    return (ROOT / t).exists()


def loc_is_table(r):
    return r["出现位置"].startswith("表 ") and bool(r["列"])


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
    cats = ["来源复核", "位置查找：表格", "位置查找：章节", "未登记数字", "结构", "反引号路径"]
    cnt = {c: [0, 0] for c in cats}
    fails = []

    def tick(cat, ok, msg):
        cnt[cat][0] += 1
        if not ok:
            cnt[cat][1] += 1
            fails.append(f"[{cat}] {msg}")

    titles = {t for _, _, t in D.heads}
    sec_cache = {}
    cell_tokens: dict[tuple, list[str]] = {}
    sec_tokens: dict[str, list[str]] = {}
    for r in rows:
        rid, txt, kind = r["编号"], r["文档中的写法"], r["类型"]
        mach = json.loads(r["机读条件"])
        # 1 来源复核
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
        # 2 位置查找（左侧语境 + 写法）
        loc = r["出现位置"]
        try:
            anchors = json.loads(r.get("左侧语境", "") or "[]")
            rights = json.loads(r.get("右侧语境", "") or "[]")
        except json.JSONDecodeError:
            anchors, rights = [], []
        if len(rights) != len(anchors) or any(a[0] != b[0] for a, b in zip(anchors, rights)):
            cat_ = "位置查找：表格" if loc_is_table(r) else "位置查找：章节"
            tick(cat_, False, f"{rid}：右侧语境缺失或与左侧语境不对应（{len(anchors)} 对 {len(rights)}）")
            rights = [[a[0], None] for a in anchors]
        ctx = [(t_, a, b[1]) for (t_, a), b in zip(anchors, rights)]
        if loc.startswith("表 ") and loc in D.tables and r["列"]:
            t = D.tables[loc]
            hdr = t["header"]
            row = next((x for x in t["rows"] if x and x[0] == r["行"]), None)
            if r["列"] not in hdr or row is None:
                tick("位置查找：表格", False, f"{rid}：{loc} 找不到行 {r['行']!r} 或列 {r['列']!r}")
            else:
                j = hdr.index(r["列"])
                ancs = [(a, b) for t_, a, b in ctx if t_ == loc]
                if not ancs:
                    tick("位置查找：表格", False, f"{rid}：登记表没有 {loc} 的左侧语境")
                for anc, rt in ancs:
                    if rt is None:
                        continue
                    tick("位置查找：表格", len(row) > j and has_anchored(row[j], anc, txt, rt),
                         f"{rid}：{loc} 行 {r['行']!r} 列 {r['列']!r} 找不到 {anc + txt + rt!r}")
                cell_tokens.setdefault((loc, r["行"], r["列"]), []).append(txt)
        elif loc.startswith("表 ") and r["列"]:
            tick("位置查找：表格", False, f"{rid}：文档中没有 {loc}")
        else:
            for title in loc.split("；"):
                if title not in titles:
                    tick("位置查找：章节", False, f"{rid}：找不到章节 {title!r}")
                    continue
                if title not in sec_cache:
                    sec_cache[title] = D.section(title)
                ancs = [(a, b) for t_, a, b in ctx if t_ == title]
                if not ancs:
                    tick("位置查找：章节", False, f"{rid}：登记表没有章节 {title!r} 的左侧语境")
                for anc, rt in ancs:
                    if rt is None:
                        continue
                    tick("位置查找：章节", has_anchored(sec_cache[title], anc, txt, rt),
                         f"{rid}：章节 {title!r} 中找不到 {anc + txt + rt!r}（左侧语境 + 写法 + 右侧语境）")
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
            a, _ = t["span"]
            if i in (a, a + 1):
                res = residual_digits(ln, [])
                tick("未登记数字", not res, f"第 {i + 1} 行（{tid} 表头）：{res}")
                continue
            row = cells(ln)
            for j, cell in enumerate(row):
                col = t["header"][j] if j < len(t["header"]) else ""
                res = residual_digits(cell, cell_tokens.get((tid, row[0], col), []))
                tick("未登记数字", not res, f"第 {i + 1} 行（{tid} 行 {row[0]!r} 列 {col!r}）：{res}")
        else:
            if not re.search(r"[0-9]", ln):
                continue
            res = residual_digits(ln, sec_tokens.get(D.line_title[i], []))
            tick("未登记数字", not res, f"第 {i + 1} 行（章节 {D.line_title[i]!r}）：{res}")
    # 4 结构
    tick("结构", "{{" not in D.text and "}}" not in D.text, "文档残留 {{占位符}}")
    dash = [i + 1 for i, ln in enumerate(D.lines) if "—" in ln or re.search(r"(?<![0-9A-Za-z])–|–(?![0-9A-Za-z])", ln)]
    tick("结构", not dash, f"文档含破折号：第 {dash[:10]} 行")
    tlist = [t for _, _, t in D.heads]
    dup = sorted({t for t in tlist if tlist.count(t) > 1})
    tick("结构", not dup, f"标题重复：{dup[:5]}")
    tick("结构", declared == len(rows), f"登记表声明 {declared} 条，实际 {len(rows)} 条")
    tick("结构", "机读条件" in head, "登记表缺少“机读条件”列")
    tick("结构", "左侧语境" in head, "登记表缺少“左侧语境”列")
    tick("结构", "右侧语境" in head, "登记表缺少“右侧语境”列")
    # 5 反引号路径
    seen = set()
    for i, ln in enumerate(D.lines):
        for span in re.findall(r"`([^`\n]+)`", ln):
            for t in path_tokens(span):
                if t in seen:
                    continue
                seen.add(t)
                tick("反引号路径", path_exists(t, out_path), f"第 {i + 1} 行 `{t}` 不存在")

    n = sum(v[0] for v in cnt.values())
    status = {
        "status": "passed" if not fails and n > 0 else "failed",
        "script": "src/cc14/verify_cc14_doc.py",
        "spec": "research/cc14/MODEL_SPEC.md v0.3 §16 第 6 条",
        "doc": doc_path.relative_to(ROOT).as_posix() if doc_path.is_relative_to(ROOT) else str(doc_path),
        "doc_sha256": hashlib.sha256(doc_path.read_bytes()).hexdigest(),
        "registry": reg_path.relative_to(ROOT).as_posix() if reg_path.is_relative_to(ROOT) else str(reg_path),
        "registry_sha256": hashlib.sha256(reg_path.read_bytes()).hexdigest(),
        "sources_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in sorted(SOURCES)},
        "engine_sha256": ({f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in
                           ["src/cc14/model/core.py", "src/cc14/model/jumps.py", "src/cc14/model/common.py", "data/cc14/dividends.csv"]}
                          if _ENGINE is not None else {}),
        "n_registry_rows": len(rows),
        "n_tables": len(D.tables),
        "n_checks": n,
        "checks": [{"name": k, "n": v[0], "failed": v[1]} for k, v in cnt.items()],
        "n_failures": len(fails),
        "failures": fails[:300],
        "caveat": "只证明文档中的数字与登记来源（CSV、JSON 现场值、原文与定价引擎现场重算的派生量）一致、没有未登记的数字、路径存在；不证明上游数据或结论正确，也不预测未来收益。",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out_path)
    for c in status["checks"]:
        print(f"  {c['name']:<14} {c['n'] - c['failed']}/{c['n']}")
    for f in fails[:40]:
        print("  FAIL", f)
    shown = out_path.relative_to(ROOT).as_posix() if out_path.is_relative_to(ROOT) else out_path
    print(f"[V_status] {status['status']}: verify_cc14_doc {n - len(fails)}/{n} checks -> {shown}")
    return 0 if status["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
