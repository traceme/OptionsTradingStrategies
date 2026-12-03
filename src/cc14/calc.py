"""cc14 期权计算器（"期权计算模型"，规格 research/cc14/MODEL_SPEC.md v0.3）。

给一张备兑 call，算出规格 §7 的全部指标并逐项解释，回答"卖这张 call 是否优于持股不动"。

两种模式
  模式 1（cc14 输入）：--ticker T --expiry YYYY-MM-DD --strike K [--asof 2026-09-25] [--bid B --ask A]
      [--mu X] [--sigma-method NAME] [--coverage 0.2|0.3] [--shares N] [--d11 BP]
      S、r、β、μ0–μ4、σ_P、跳空、股息、ξ 样本、最小变动价位、持仓都从 cc14 数据读取，
      口径与 src/cc14/screen/screen.py 相同（测试逐项核对：同一合约的数值与 candidates_<T>.csv 相等）。
  模式 2（手动，任意股票，仅模型 A）：--S --K --dte --bid --ask --sigma --mu --r [--N] [--beta]
      [--jump-sd X --earnings-in-window [--n-ex n] [--earn-days m]] [--dividend D --ex-days n]
      [--tick-class penny|nonpenny] [--oi --volume] [--shares N --coverage c] [--stress-R R] [--delta δ]
  --json PATH：把完整结果（含运行清单：输入 sha256、参数、时间）写成 JSON。
  --examples：生成 research/cc14/calc/CALC_EXAMPLES.md、example_*.json 与 run_manifest.json。

输出为中文 Markdown。每个参数一行：记号 | 含义 | 取值 | 来源/怎样得到 | 对结论的影响方向；
"影响方向"一栏是在模型 A、μ_base 下对该参数做小幅扰动后 E[X] 的实际变化（数值由本脚本现场计算）。

口径（与规格的取舍另见 research/cc14/calc/CALC_EXAMPLES.md 末尾）
- 本计算器只评估**一张**合约；"每只每期选哪一张"（§9.2 排序、压力降张数、拆分）是筛选的职责，
  模式 1 另列筛选对该名字的选约结果作参照。
- 模式 1 的分层与 A、B 层市值合计取自筛选输出 research/cc14/screen/inputs.csv（分层含"< 1 bp 权利金"规则，
  需要对十四只全部定价，不在单合约计算器里重做）；该文件不存在时按持仓 bp 分层。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps  # noqa: E402

RES = ROOT / "research" / "cc14"
VOL, JMP, FACTS, SCREEN, CAL = RES / "vol", RES / "jumps", RES / "facts", RES / "screen", RES / "backtest" / "calibration"
OUT = RES / "calc"
XI_POOL = common.CC / "model" / "xi_pool.parquet"
DELTA_JSON = CAL / "delta.json"
SPEC = "research/cc14/MODEL_SPEC.md v0.3"

R_OWN_START = pd.Timestamp("2018-01-01")   # §12 R_own：2018 年起
R_OWN_MIN_DAYS = 756                        # §12：不足 756 个交易日标"历史不足，用池化压力"
BETA_PEERS = ("NBIS", "CRWV", "TEM")        # β 不足 52 周时的同业（与筛选同法）
TIER_A_BP, TIER_B_BP, PREM_MIN_BP = 100.0, 10.0, 1.0
COVERAGES = (0.2, 0.3)
MU_LABEL = {"mu0": "μ0 = r（无超额收益观点）", "mu1": "μ1 = r + β·5%（CAPM）",
            "mu2": "μ2（估值回归，g 15%，H 1 年）", "mu3": "μ3（估值回归，g 15%，H 2 个月）",
            "mu4": "μ4（过去 252 日动量，算术化）", "user": "μ_user（你输入的漂移观点）"}


def check_shares(shares):
    """--shares：有限、非负、整数；inf/nan 先挡住（int() 会抛 OverflowError/ValueError）。"""
    if shares is not None and not (np.isfinite(float(shares)) and float(shares) >= 0 and float(shares).is_integer()):
        raise CalcError(f"--shares 须为非负整数，收到 {shares}")


class CalcError(ValueError):
    """参数错误（CLI 以退出码 2 结束）。"""


MU_ABS_MAX = 5.0    # --mu 是年化小数；|μ| > 5（500%/年）按输入错误处理（两种模式同一上限）


def parse_date(x, flag: str) -> pd.Timestamp:
    """--asof、--expiry：只接受 YYYY-MM-DD。pd.Timestamp 会把 "2026"、"10/23/2026" 之类解析成别的日期，
    解析失败时抛的是 ValueError 而不是 CalcError（CLI 会以退出码 1 崩溃），所以统一在这里严格解析。"""
    try:
        return pd.Timestamp(datetime.strptime(str(x), "%Y-%m-%d"))
    except (ValueError, TypeError):
        raise CalcError(f"{flag} {x} 不是 YYYY-MM-DD 日期")


def check_mu(mu, flag: str = "--mu"):
    if mu is not None and not (np.isfinite(float(mu)) and abs(float(mu)) <= MU_ABS_MAX):
        raise CalcError(f"{flag} 须为有限数且 |μ| ≤ {MU_ABS_MAX:g}（年化小数，0.05 = 5%），收到 {mu}")


# ================================================================== 小工具
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def f1(x) -> float:
    """标量化（长度 1 的数组 → float）。"""
    return float(np.asarray(x, float).ravel()[0])


def fin(x) -> bool:
    try:
        return bool(np.isfinite(float(x)))
    except (TypeError, ValueError):
        return False


def usd(x, d=4) -> str:
    return "—" if not fin(x) else f"{float(x):,.{d}f}"


def pct(x, d=2, scale=100.0) -> str:
    """小数 → 百分数文字。"""
    if x is None:
        return "—"
    x = float(x)
    if math.isinf(x):
        return "+∞" if x > 0 else "−∞"
    return "—" if not np.isfinite(x) else f"{x * scale:.{d}f}%"


def num(x, d=4) -> str:
    if x is None:
        return "—"
    x = float(x)
    if math.isinf(x):
        return "+∞" if x > 0 else "−∞"
    return "—" if not np.isfinite(x) else f"{x:.{d}f}"


def g_applicable(mu_star, mu_ref):
    """§6.4 的 g*（要求的高估幅度）只在 μ* < μ1 时有意义：μ* ≥ μ1 时不高估也划算，g* ≤ 0 的数值没有解释。
    μ* 缺失（nan）→ None；μ* = −∞（任何漂移下都不划算）→ True（g* = +∞）。"""
    try:
        ms, mr = float(mu_star), float(mu_ref)
    except (TypeError, ValueError):
        return None
    if math.isnan(ms) or math.isnan(mr):
        return None
    return bool(ms < mr)


def g_cell(g, ok, ref_label="μ1", none_text="—") -> str:
    if ok is None:
        return none_text
    return pct(g) if ok else f"不适用：μ* ≥ {ref_label}，不需要高估也划算"


def sgn_word(dx) -> str:
    if not fin(dx) or abs(float(dx)) < 5e-7:
        return "几乎不变"
    return "有利于卖出" if dx > 0 else "不利于卖出"


def jsonable(o):
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (np.ndarray,)):
        return [jsonable(v) for v in o.tolist()]
    if isinstance(o, (pd.Timestamp,)):
        return str(o.date())
    if isinstance(o, (np.bool_, bool)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        x = float(o)
        if math.isnan(x):
            return None
        if math.isinf(x):
            return "inf" if x > 0 else "-inf"
        return x
    return o


# ================================================================== 数据加载（只读，缓存）
@lru_cache(maxsize=None)
def sigma_table() -> pd.DataFrame:
    return pd.read_csv(VOL / "sigma_current.csv").set_index("ticker")


@lru_cache(maxsize=None)
def vol_selection() -> dict:
    return json.loads((VOL / "selection.json").read_text(encoding="utf-8"))


def sigma_methods() -> list:
    """可选 σ 口径：P（§8 选定）、F1–F7、IV30ex，以及 sigma_current.csv 里成对（h21、h42）给出的其他变体。"""
    tb = sigma_table()
    num_cols = set(tb.select_dtypes("number").columns)
    out = ["P"] + [f"F{i}" for i in range(1, 8)] + ["IV30ex"]
    for c in tb.columns:
        if c.startswith("sigma_") and c.endswith("_h21") and c in num_cols:
            m = c[len("sigma_"):-len("_h21")]
            if m not in out and f"sigma_{m}_h42" in num_cols and m not in ("P_pure",):
                out.append(m)
    return out


@lru_cache(maxsize=None)
def tick_classes() -> pd.DataFrame:
    return pd.read_csv(FACTS / "tick_classes.csv").set_index("ticker")


def tick_class_of(t: str) -> str:
    return "penny" if bool(tick_classes().loc[t, "in_penny_program"]) else "nonpenny"


@lru_cache(maxsize=None)
def xi_pool() -> pd.DataFrame:
    return pd.read_parquet(XI_POOL, columns=["ticker", "t", "h", "xi", "w"])


@lru_cache(maxsize=None)
def xi_sample(h: int) -> core.XiSample:
    p = xi_pool()
    p = p[p.h == int(h)]
    return core.XiSample(p.xi.values, p.w.values)


@lru_cache(maxsize=None)
def close_series(ticker: str, field: str = "close") -> pd.Series:
    s = common.load_prices(field, [ticker])[ticker].dropna()
    return s[s.index <= common.ASOF]


@lru_cache(maxsize=None)
def r_own(ticker: str, N: int) -> float:
    """§12 R_own：本股 2018 年起最大 N 日对数涨幅（含财报日，拆股调整收盘）。"""
    s = close_series(ticker)
    return float(core.max_n_day_log_gain(s[s.index >= R_OWN_START].values, int(N)))


@lru_cache(maxsize=None)
def beta_info(ticker: str) -> dict:
    b = common.weekly_beta(ticker)
    out = {"beta_raw_own": b["beta_raw"], "beta_weeks": b["n_weeks"]}
    if b["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(b["beta_raw"]):
        out.update(beta_raw=b["beta_raw"], beta_source=f"本股 {b['n_weeks']} 周（W-FRI）对数收益对 SPY 的 OLS 斜率")
    else:
        pb = {p: common.weekly_beta(p) for p in BETA_PEERS if p != ticker}
        vals = [v["beta_raw"] for v in pb.values() if v["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(v["beta_raw"])]
        out.update(beta_raw=float(np.median(vals)),
                   beta_source=f"本股仅 {b['n_weeks']} 周 < 52，用同业中位数（" +
                   "、".join(f"{k} {v['beta_raw']:.3f}" for k, v in pb.items()) + "）")
    out["beta_clipped"] = float(np.clip(out["beta_raw"], *core.BETA_CLIP))
    return out


@lru_cache(maxsize=None)
def kappa_open(ticker: str) -> float:
    """R1-open 的 κ = ln E[e^ε]，ε = ln(O_t/C_{t−1})（2018 起，拆股调整口径；与筛选同法）。"""
    o = common.load_prices("open", [ticker])[ticker]
    c = common.load_prices("close", [ticker])[ticker]
    eps = np.log(o / c.shift(1))
    eps = eps[(eps.index >= R_OWN_START) & (eps.index <= common.ASOF)].dropna()
    return float(np.log(np.mean(np.exp(eps)))) if len(eps) else 0.0


def past_return(ticker: str, n: int) -> tuple[float, float]:
    s = close_series(ticker)
    if len(s) < n + 1:
        return float("nan"), float("nan")
    g = float(s.iloc[-1] / s.iloc[-1 - n] - 1)
    return g, float(math.log1p(g) * 252 / n)


def div_schedule(ticker: str):
    d = common.dividends_between(ticker, common.ASOF, common.ASOF + pd.Timedelta(days=400))
    if d.empty:
        return None, None, d
    return d.amount.values.astype(float), ((d.ex_date - common.ASOF).dt.days / 365.0).values, d


def delta_ci_text(v: dict, delta: float) -> str:
    """δ 的原始估计与下限 0 之后的值各配各自的 95% CI：原始值 raw（CI [raw_lo, raw_hi]）→ 下限 0 后 δ（CI [lo, hi]）。
    delta.json 的 delta_lo / delta_hi 是下限 0 之后的区间，delta_raw_lo / delta_raw_hi 是原始区间。"""
    g = lambda k: float(v.get(k, float("nan")))
    return (f"原始值 {g('raw'):.5f}（95% CI [{g('raw_lo'):.5f}, {g('raw_hi'):.5f}]），"
            f"下限 0 后 δ = {delta:.5f}（95% CI [{g('lo'):.5f}, {g('hi'):.5f}]）")


def delta_info() -> dict:
    """§9.1 的 δ：research/cc14/backtest/calibration/delta.json 的 delta_for_decisions.delta；文件不存在时 δ = 0、"未校准"。"""
    if not DELTA_JSON.exists():
        return {"delta": 0.0, "status": "未校准", "sigma_method": None, "by_method": {},
                "source": f"{rel(DELTA_JSON)} 不存在 → δ = 0（§9.1：§13 校准完成前 δ = 0）"}
    d = json.loads(DELTA_JSON.read_text(encoding="utf-8"))
    dfd = d["delta_for_decisions"]
    by = {v["sigma_method"]: {"delta": float(v["delta"]), "lo": float(v.get("delta_lo", np.nan)),
                              "hi": float(v.get("delta_hi", np.nan)), "raw": float(v.get("delta_raw", np.nan)),
                              "raw_lo": float(v.get("delta_raw_lo", np.nan)), "raw_hi": float(v.get("delta_raw_hi", np.nan))}
          for v in d.get("by_sigma", {}).values()}
    m = dfd["sigma_method"]
    return {"delta": float(dfd["delta"]), "status": "已校准", "sigma_method": m, "by_method": by,
            "source_status": d.get("status", ""),
            "source": (f"{rel(DELTA_JSON)} 的 delta_for_decisions（σ 口径 {m}；§13.4(e)：μ = ĝ 校准下预测 E[X] > 0 组的"
                       f"平均高估量；" + delta_ci_text(by.get(m, {}), float(dfd["delta"])) + "）")}


def delta_for_method(dl: dict, m: str) -> dict:
    """§9.1 的 δ 是"所用 σ 口径"的门槛（v0.3 §13.2、§13.4 按 σ 口径分别校准）。
    m = "P"（§8 选定）或与 delta_for_decisions 同口径 → 决策 δ；delta.json by_sigma 有该口径 → 用它；
    否则沿用决策 δ 并标注"该口径未校准"。"""
    if m == "P" or m == dl.get("sigma_method"):
        return {"delta": dl["delta"], "status": dl["status"], "source": dl["source"], "own": dl["status"] != "未校准",
                "decision": True}
    if m in dl.get("by_method", {}):
        v = dl["by_method"][m]
        return {"delta": float(v["delta"]), "status": "本口径已校准", "own": True, "decision": False,
                "source": f"{rel(DELTA_JSON)} 的 by_sigma（σ 口径 {m}；§13.4(e)；" + delta_ci_text(v, float(v["delta"])) + "）"}
    st_ = "未校准" if dl["status"] == "未校准" else "未校准，沿用决策 δ"
    return {"delta": dl["delta"], "status": st_, "own": False, "decision": False,
            "source": f"{rel(DELTA_JSON)} 无 σ 口径 {m} 的校准 → 沿用决策 δ（{dl.get('sigma_method') or '—'} 口径）；" + dl["source"]}


def sigma_source(st: pd.Series, m: str, hkey: str) -> str:
    """σ 变体 sens_hi / sens_lo 是候选 σ（σ_P、σ_P×√P3 偏差比、F1、F6、剔除财报 IV30，见 VOL_STUDY.md）中的
    最高、最低值，不是全部口径的最高、最低；取值来自某个具体口径（sigma_current.csv 的 sigma_<m>_src_<h> 列），
    它的 δ 就是那个口径的 δ。其余口径返回自身。"""
    c = f"sigma_{m}_src_{hkey}"
    if c in st.index and isinstance(st[c], str) and st[c]:
        return str(st[c])
    return m


def delta_for_sigma(dl: dict, st: pd.Series, m: str, hkey: str) -> dict:
    """delta_for_method，先把 sens_hi / sens_lo 换成其来源口径；返回值另带 method_src 与 label（σ 敏感性表的"δ 来源"一栏）。"""
    src = sigma_source(st, m, hkey)
    d = dict(delta_for_method(dl, src))
    d["method_src"] = src
    if d.get("decision") and d["own"]:
        lab = f"已校准（决策 δ，{dl.get('sigma_method') or '—'} 口径）"
    elif d["own"]:
        lab = "已校准（本口径）"
    elif dl["status"] == "未校准":
        lab = "未校准（δ.json 不存在，δ = 0）"
    else:
        lab = "未校准，沿用决策 δ"
    if src != m:
        lab += f"；{m} 取自 {src}"
        d["status"] = d["status"] + f"（{m} 取自 {src}）"
    d["label"] = lab
    return d


@lru_cache(maxsize=None)
def screen_inputs():
    p = SCREEN / "inputs.csv"
    return pd.read_csv(p).set_index("ticker") if p.exists() else None


@lru_cache(maxsize=None)
def gates_table():
    p = FACTS / "gates.csv"
    return pd.read_csv(p) if p.exists() else None


@lru_cache(maxsize=None)
def screen_decisions():
    p = SCREEN / "decisions.csv"
    return pd.read_csv(p) if p.exists() else None


def input_files(ticker: str | None = None) -> list:
    fs = [common.CC / "prices_daily.csv", common.CC / "trading_calendar.csv", common.CC / "ticker_meta.csv",
          common.CC / "earnings_dates.csv", common.CC / "dividends.csv", common.CC / "positions.csv",
          common.CC / "event_calendar.csv", common.DATA / "aux" / "dtb3_daily.csv",
          VOL / "sigma_current.csv", VOL / "selection.json", XI_POOL, DELTA_JSON,
          FACTS / "gates.csv", FACTS / "tick_classes.csv", SCREEN / "inputs.csv", SCREEN / "decisions.csv", SCREEN / "split_plan.csv",
          JMP / "jump_nodes_current.csv", JMP / "next_event.csv",
          ROOT / "src" / "cc14" / "model" / "core.py", ROOT / "src" / "cc14" / "model" / "common.py",
          ROOT / "src" / "cc14" / "model" / "jumps.py", Path(__file__).resolve()]
    if ticker is not None:
        fs.insert(0, common.CHAIN_PATHS[ticker])
    return fs


@lru_cache(maxsize=None)
def _sha_cached(path: str, mtime: float, size: int) -> str:
    return sha256(Path(path))


def manifest(argv, files) -> dict:
    ins = {}
    for p in files:
        p = Path(p)
        if p.exists():
            st = p.stat()
            ins[rel(p)] = _sha_cached(str(p), st.st_mtime, st.st_size)
        else:
            ins[rel(p)] = None
    return {"script": rel(Path(__file__)), "spec": SPEC, "argv": list(argv),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "python": sys.version.split()[0], "numpy": np.__version__, "pandas": pd.__version__,
            "inputs_sha256": ins}


# ================================================================== 共用：模型 A 定价器、扰动
def pricer_A(sp: dict, **over):
    """sp：S K T r sigma N n_ex cross jd js div_amt div_tau（模型 A 单合约）。over 覆盖其中若干项。"""
    s = {**sp, **over}
    vf = core.var_factor(N=s["N"], n_ex=s["n_ex"])
    kw = dict(cross=np.array([bool(s["cross"])]), jumps=s["jd"], jump_scale=s["js"],
              div_amt=s["div_amt"], div_tau=s["div_tau"])
    return core.Pricer(s["S"], np.array([float(s["K"])]), s["T"], s["r"], s["sigma"], vf, **kw)


def ex_A(sp: dict, p: float, mu: float, **over) -> float:
    return f1(pricer_A(sp, **over).expected_excess(np.array([p]), mu)[0])


def sensitivities(sp: dict, p: float, mu_base: float, P_assign: float, extra: dict | None = None) -> dict:
    """对 E[X | μ_base]（模型 A，美元/股）的小幅扰动：返回 {键: (扰动说明, ΔE[X])}。"""
    base = ex_A(sp, p, mu_base)
    out = {}
    out["S"] = ("S × 1.01（卖价不变）", ex_A(sp, p, mu_base, S=sp["S"] * 1.01) - base)
    out["K"] = ("K + 1%（卖价不变）", ex_A(sp, p, mu_base, K=sp["K"] * 1.01) - base)
    out["b"] = ("卖价 +0.01 美元", ex_A(sp, p + 0.01, mu_base) - base)
    out["sigma"] = ("σ +1 个百分点", ex_A(sp, p, mu_base, sigma=sp["sigma"] + 0.01) - base)
    out["mu"] = ("μ_base +1 个百分点", ex_A(sp, p, mu_base + 0.01) - base)
    out["r"] = ("r +25 bp（μ 不变）", ex_A(sp, p, mu_base, r=sp["r"] + 0.0025) - base)
    out["N"] = ("N +1 个交易日", ex_A(sp, p, mu_base, N=sp["N"] + 1) - base)
    if sp["cross"] and sp["jd"] is not None:
        out["J"] = ("跳空尺度 s × 1.1", ex_A(sp, p, mu_base, js=sp["js"] * 1.1) - base)
        out["cross"] = ("不计财报跳空（J = 0，n_ex 不变）",
                        ex_A(sp, p, mu_base, jd=None, cross=False) - base)
    if sp["div_amt"] is not None and np.any((np.asarray(sp["div_tau"]) > 0) & (np.asarray(sp["div_tau"]) <= sp["T"])):
        out["D"] = ("窗口内股息 +0.01 美元/次", ex_A(sp, p, mu_base, div_amt=np.asarray(sp["div_amt"]) + 0.01) - base)
    out["f"] = ("f +0.01 美元", -0.01)
    out["cR1"] = ("c_R1 +0.01 美元", -0.01 * P_assign)
    if extra:
        out.update(extra)
    return out


def eff(sens: dict, key: str, prefix: str = "") -> str:
    if key not in sens:
        return prefix or "—"
    lab, d = sens[key]
    return (prefix + "；" if prefix else "") + f"{lab} → E[X] {d:+.4f} 美元/股（{sgn_word(d)}）"


def threshold_columns_calendar(ticker: str, e: pd.Timestamp, N: int):
    """§11.2 阈值表的列（模式 1，按 NYSE 日历）：剩余交易日每周一档；返回 cols, dates, tau, vfac, cross, nex。"""
    s = common.sessions()
    ie = int(s.searchsorted(e, side="right") - 1)
    cols = core.weekly_remaining(int(N))
    dates = [s[ie - k] for k in cols]
    ev = jumps.events_between(ticker, common.ASOF, e)
    tau, vfac, cross, nex = [], [], [], []
    for k, d in zip(cols, dates):
        ne = sum(int(d < x <= e) for x in list(ev.d) + list(ev.d1))
        cr = any(d < x <= e for x in ev.d1)
        tau.append((e - d).days / 365.0)
        vfac.append((k - ne) / 252.0)
        cross.append(cr)
        nex.append(ne)
    return cols, [str(d.date()) for d in dates], tau, vfac, cross, nex


def pmin_rows(pr, mu, S, tick_class):
    mults, tab = pr.p_min_grid(mu, core.PMIN_GRID)
    rows = []
    for j, m in enumerate(mults):
        pm = float(tab[0, j])
        rows.append({"S_mult": float(m), "S_prime": S * float(m), "p_min": pm,
                     "p_min_tick_up": float(core.round_sell_up(pm, tick_class)),
                     "delta_M": f1(pr.with_spot(S * float(m)).p_min_delta(mu))})
    return rows


def decomp_text(d: dict, m: float, r: float, mu_base: float, T: float, sigma: float, iv_mkt, sigma_M) -> list:
    """三项分解的直观解释（数字全部来自 d）。"""
    fr, vp, dc, ex = d["friction"], d["vol_premium"], d["drift_cost"], d["ex"]
    lines = [f"E[X] = 摩擦 {fr:+.4f} + 波动溢价 {vp:+.4f} − 漂移成本 {dc:+.4f} = {ex:+.4f} 美元/股"
             f"（三项之和与直接计算之差 {d['residual']:.1e}）。"]
    lines.append(f"摩擦 {fr:+.4f}：按 bid 而不是 mid 成交少收的半个价差（计息到到期）、期权费用 f、以及被行权后买回股票的成本"
                 f" c_R1 × P(被行权)。它只会让卖方吃亏，唯一的办法是成交价更靠近 mid。")
    iv_txt = f"市场隐含波动 {pct(iv_mkt)}" if fin(iv_mkt) and float(iv_mkt) > 0 else "链上无可用隐含波动"
    lines.append(f"波动溢价 {vp:+.4f}：市场 mid 计息到到期，减去模型在\"没有超额收益观点\"（μ = r）下预计要赔出的金额 C(r)。"
                 f"{'为正：按模型的波动与跳空预测，这张 call 卖贵了，卖方收到的是保险费。' if vp > 0 else '为负：按模型的波动与跳空预测，市场给的价格连公允赔付都不够，卖方在补贴买方。'}"
                 f"对照：模型波动 σ_M(K) = {pct(sigma_M)}（把 C(r) 反推成 Black 隐含波动），{iv_txt}，扩散 σ_P = {pct(sigma)}。")
    lines.append(f"漂移成本 {dc:+.4f}：股价预期涨得比无风险利率快（μ_base − r = {pct(mu_base - r)}/年，期限 {T * 365:.0f} 天），"
                 f"上涨时 call 要把超过 K 的部分赔出去，所以期望赔付从 C(r) 变成 C(μ_base)。"
                 f"{'μ_base < r 时它为负，即\"预期下跌\"的观点反而帮卖方。' if mu_base < r else '看涨越多，这一项越大。'}")
    verdict = ("波动溢价足以覆盖摩擦与漂移成本" if ex > 0 else "波动溢价不足以覆盖摩擦与漂移成本")
    lines.append(f"一句话：{verdict}，所以 E[X] {'> 0' if ex > 0 else '≤ 0'}。")
    return lines


# ================================================================== 模式 1
def compute_mode1(ticker: str, expiry, strike: float, *, asof=None, bid=None, ask=None, mu_user=None,
                  sigma_method: str = "P", coverage: float = 0.2, shares=None, d11: float = core.D11_DEFAULT_BP,
                  argv=None) -> dict:
    ASOF = common.ASOF
    ticker = str(ticker).upper()
    if ticker not in common.TICKERS14:
        raise CalcError(f"--ticker {ticker} 不在 cc14 十四只之内（{' '.join(common.TICKERS14)}）；其他股票请用模式 2（--S ...）")
    st = sigma_table().loc[ticker]
    sig_asof = pd.Timestamp(st["asof"])
    if asof is not None:
        a_ts = parse_date(asof, "--asof")
        if a_ts != sig_asof:
            raise CalcError(f"--asof {a_ts.date()}：cc14 的 σ_P、期权链只有 {sig_asof.date()} 一天的数据，"
                            f"模式 1 只支持 --asof {sig_asof.date()}；其他日期请用模式 2")
    if sig_asof != ASOF:
        raise CalcError(f"sigma_current.csv 的 asof {sig_asof.date()} 与 common.ASOF {ASOF.date()} 不一致")
    e = parse_date(expiry, "--expiry")
    if e <= ASOF:
        raise CalcError(f"--expiry {e.date()} 不晚于决策日 {ASOF.date()}")
    if sigma_method not in sigma_methods():
        raise CalcError(f"--sigma-method {sigma_method} 不可用；可选：{', '.join(sigma_methods())}")
    if coverage not in COVERAGES:
        raise CalcError(f"--coverage 只能是 0.2 或 0.3（用户决定：每只覆盖 20–30%，§10 只取这两档），收到 {coverage}")
    if (bid is None) != (ask is None):
        raise CalcError("--bid 与 --ask 必须同时给出（二者都用于 E[X]、价差过滤与三项分解）")
    if bid is not None:
        if not (np.isfinite(bid) and np.isfinite(ask)) or bid < 0 or ask <= 0 or ask < bid:
            raise CalcError(f"报价不合法：须 0 ≤ bid ≤ ask 且 ask > 0（收到 bid {bid}、ask {ask}）")
    check_shares(shares)
    if not (np.isfinite(d11) and d11 > 0):
        raise CalcError(f"--d11 须为正数（bp），收到 {d11}")
    check_mu(mu_user)

    # ---- 合约
    S = float(close_series(ticker, "close_raw").loc[ASOF])
    chain = common.load_chain(ticker)
    c = chain[chain.option_type.astype(str).str.lower().str.startswith("c")].copy()
    c["dte"] = (c.expiry - ASOF).dt.days
    c = c.sort_values(["expiry", "strike"]).drop_duplicates(["expiry", "strike"]).reset_index(drop=True)
    ce = c[c.expiry == e]
    if ce.empty:
        ex_list = sorted({str(x.date()) for x in c.expiry if 0 < (x - ASOF).days <= 120})
        raise CalcError(f"{ticker} 链上没有 {e.date()} 到期的 call；120 天内可选到期日：{', '.join(ex_list)}")
    hit = ce[np.isclose(ce.strike.values.astype(float), float(strike), rtol=0, atol=1e-6)]
    if hit.empty:
        ks = ce.strike.values.astype(float)
        near = ks[np.argsort(np.abs(ks - float(strike)))[:6]]
        raise CalcError(f"{ticker} {e.date()} 链上没有行权价 {strike:g}；最接近的：{', '.join(f'{k:g}' for k in sorted(near))}")
    row = hit.iloc[0]
    K = float(row.strike)
    dte = int(row.dte)
    q_bid, q_ask = float(row.bid), float(row.ask)
    b_ = q_bid if bid is None else float(bid)
    a_ = q_ask if ask is None else float(ask)
    quote_src = (f"{rel(common.CHAIN_PATHS[ticker])}（{row.source}，{row.quote_time}）" if bid is None
                 else f"用户输入（--bid/--ask；链上 {q_bid:g}/{q_ask:g}）")
    notes = []
    if not (core.DTE_MIN <= dte <= core.DTE_MAX):
        notes.append(f"DTE {dte} 天不在 §7 候选范围 25–70 天（用户决定期限 1–2 个月），筛选不会考虑这张合约；数字照算供参考。")
    if K < S:
        notes.append(f"K {K:g} < S {S:g}：价内 call，§12 禁止卖出；数字照算供参考。")

    # ---- 输入
    r = common.rate(ASOF)
    dtb = common._dtb3()
    r_date = dtb[dtb.index <= ASOF].index[-1]
    bi = beta_info(ticker)
    adj = common.load_prices("adj_close", [ticker])[ticker].dropna()
    mu4, m4 = core.mu4_from_prices(adj[adj.index <= ASOF].values)
    T = core.year_frac(ASOF, e)
    N = common.sessions_between(ASOF, e)
    jd, js, cross, n_ex = jumps.jump_dist_for(ticker, ASOF, e)
    ci = jumps.cross_info(ticker, ASOF, e)
    jp = jumps.jump_params(ticker, ASOF)
    ne = jumps.next_event(ticker, ASOF)
    n_eff = N - n_ex
    h = int(core.nearest_h(np.asarray(n_eff)))
    hkey = "h21" if h <= 30 else "h42"
    col = "sigma_P" if sigma_method == "P" else f"sigma_{sigma_method}"
    sigma = float(st.iv30_ex) if sigma_method == "IV30ex" else float(st[f"{col}_{hkey}"])
    # §8：模型 B 与 §12 R_pool 一律用最佳纯价格方法 → sigma_P_pure_{h}（σ_P 改用 F7 时两者才不同）
    sigB_col = f"sigma_P_pure_{hkey}"
    if sigB_col not in st.index:
        raise CalcError(f"{rel(VOL / 'sigma_current.csv')} 缺少 {sigB_col} 列（模型 B 的纯价格 σ，§8）")
    sigB = float(st[sigB_col])
    if not (np.isfinite(sigB) and sigB > 0):
        raise CalcError(f"{ticker} 的 {sigB_col} 没有值（{sigB}）")
    if not (np.isfinite(sigma) and sigma > 0):
        raise CalcError(f"{ticker} 的 σ 口径 {sigma_method} 在 {hkey} 上没有值（{sigma}）")
    div_amt, div_tau, dv = div_schedule(ticker)
    dv_in = dv[(dv.ex_date > ASOF) & (dv.ex_date <= e)] if len(dv) else dv
    tc = tick_class_of(ticker)
    kap = kappa_open(ticker)
    pos = common.load_positions()
    shares_13f = int(pos.loc[ticker, "shares_13f"])
    sh = shares_13f if shares is None else int(shares)
    # §10：张数按实际用的股数 sh（缺省 13F）；30% 须先过 §10 四条，n_cov 在压力预算算出后才定（见下）
    n20, n30 = int(core.contracts_for(sh, 0.20)), int(core.contracts_for(sh, 0.30))
    n_cap = n20 if n20 > 0 else 1
    dl = delta_info()
    dm = delta_for_sigma(dl, st, sigma_method, hkey)
    delta = dm["delta"]          # 模型 A 的门槛：所用 σ 口径的 δ
    delta_B = dl["delta"]        # 模型 B 一律用 σ_P → 决策 δ

    mus = core.mu_scenarios(ticker, r, bi["beta_raw"], T, mu4)
    mus_d = {k: float(mus[k]) for k in ("mu0", "mu1", "mu2", "mu3", "mu4")}
    if mu_user is not None:
        mus_d["user"] = float(mu_user)
    mu_base = float(mus["mu_base"])
    base_key = mus["base_key"]

    # ---- 模型 A、B
    p = np.array([b_])
    Ka = np.array([K])
    vf = core.var_factor(N=N, n_ex=n_ex)
    kw = dict(cross=np.array([cross]), jumps=jd, jump_scale=js, div_amt=div_amt, div_tau=div_tau)
    prA = core.Pricer(S, Ka, T, r, sigma, vf, **kw)
    mA = core.contract_metrics(prA, p, np.array([a_]), mus_d, mu_base, np.array([dte]), with_sigma_star=True)
    prB = core.Pricer(S, Ka, T, r, sigB, vf, xi=xi_sample(h), **kw)
    mB = core.contract_metrics(prB, p, np.array([a_]), mus_d, mu_base, np.array([dte]))
    flat = {"contract": f"{e.date()} K{K:g}", "ticker": ticker, "expiry": str(e.date()), "strike": K,
            "bid": b_, "ask": a_, "volume": float(row.volume), "open_interest": float(row.open_interest),
            "implied_volatility": float(row.implied_volatility), "delta": float(row.delta),
            "dte": dte, "T": T, "N": N, "n_ex": n_ex, "cross": bool(cross), "n_events": ci["n_events"],
            "event_unconfirmed": ci["any_unconfirmed"], "h_xi": h, "sigma_used": sigma, "sigma_method": sigma_method,
            "jump_scale": js, "mu_base": mu_base, **{k: mus_d[k] for k in ("mu0", "mu1", "mu2", "mu3", "mu4")},
            "p": b_, "mid": 0.5 * (b_ + a_)}
    for k, v in mA.iloc[0].items():
        flat[f"A_{k}"] = float(v)
    if cross:
        pr0 = core.Pricer(S, Ka, T, r, sigma, vf, div_amt=div_amt, div_tau=div_tau)
        flat["A_ex_base_nojump"] = f1(pr0.expected_excess(p, mu_base)[0])
    else:
        flat["A_ex_base_nojump"] = flat["A_ex_base"]
    flat["A_J_contrib"] = flat["A_ex_base"] - flat["A_ex_base_nojump"]
    flat["A_ex_base_open"] = f1(prA.expected_excess(p, mu_base, variant="open", kappa=kap)[0])
    flat["A_q95"] = f1(prA.quantile(mu_base, 0.95))
    flat["A_g_star_1y"] = f1(core.g_star(mus_d["mu1"], flat["A_mu_star"], T, core.H_BASE))
    flat["A_g_star_2m"] = f1(core.g_star(mus_d["mu1"], flat["A_mu_star"], T, core.H_BELIEF))
    flat["A_p_min_delta"] = f1(prA.p_min_delta(mu_base))
    mults, tab = prA.p_min_grid(mu_base, core.PMIN_GRID)
    for j, m in enumerate(mults):
        flat[f"A_pmin_S{int(round(m * 100)):03d}"] = float(tab[0, j])
    for k, v in mB.iloc[0].items():
        if k not in ("ann_bid_yield", "spread"):
            flat[f"B_{k}"] = float(v)
    flat["B_g_star_1y"] = f1(core.g_star(mus_d["mu1"], flat["B_mu_star"], T, core.H_BASE))
    flat["B_g_star_2m"] = f1(core.g_star(mus_d["mu1"], flat["B_mu_star"], T, core.H_BELIEF))
    flat["B_R_pool"] = f1(prB.log_return_quantile(core.STRESS_Q, mu=0.0))
    flat["B_q95"] = f1(prB.quantile(mu_base, 0.95))
    dA = prA.decompose(p, np.array([a_]), mu_base)
    dA = {k: (f1(v) if v is not None else None) for k, v in dA.items()}

    # ---- 过滤、判定、压力（§9.1、§12）
    fl = core.filters(np.array([b_]), np.array([a_]), np.array([float(row.open_interest)]),
                      np.array([float(row.volume)]), n_cap)
    for k in ("spread", "pass_bid", "pass_spread", "pass_oi", "pass_capacity", "pass_all",
              "cap_oi", "cap_vol", "cap_batch", "cap", "binding"):
        v = np.asarray(fl[k]).ravel()[0]
        flat[k] = v.item() if hasattr(v, "item") else v
    flat["n_capacity_test"] = n_cap
    flat["pass_capacity_30"] = bool(n30 <= flat["cap"])
    flat["ann_bid_yield"] = b_ / S * 365.0 / dte
    flat["tick_class"] = tc
    flat["tick"] = float(core.tick_size(b_, tc))
    flat["delta_wc"] = delta
    flat["delta_wc_B"] = delta_B
    flat["favorable_A"] = bool(flat["A_ex_base"] / S > delta)
    flat["favorable_B"] = bool(flat["B_ex_base"] / S > delta_B)
    flat["robust"] = flat["favorable_A"] and flat["favorable_B"]
    flat["eligible"] = bool(flat["pass_all"]) and flat["favorable_A"]
    n_hist = int((close_series(ticker).index >= max(R_OWN_START, common.first_valid(ticker))).sum())
    hist_short = n_hist < R_OWN_MIN_DAYS
    flat["R_own"] = r_own(ticker, N)
    flat["R_pool"] = flat["B_R_pool"]
    flat["hist_short"] = hist_short
    flat["R_stress"] = float(core.r_stress(flat["R_own"], flat["R_pool"]))
    flat["stress_loss_per_contract"] = f1(core.stress_loss(S, K, b_, T, r, flat["R_stress"], 1))
    L = flat["stress_loss_per_contract"]

    # 分层与预算（§0.1、§12）
    si = screen_inputs()
    mv13 = shares_13f * S
    mv = sh * S
    bp = mv / common.FUND_13F_TOTAL * 1e4
    tier_by_bp = "none" if sh == 0 else ("A" if bp >= TIER_A_BP else ("B" if bp >= TIER_B_BP else "C"))
    if si is not None and ticker in si.index and "tier" in si.columns and shares is None:
        tier = str(si.loc[ticker, "tier"])
        tier_src = f"{rel(SCREEN / 'inputs.csv')} 的 tier（{si.loc[ticker, 'tier_reason']}）"
        mv_ab = float(si.loc[ticker, "mv_ab_total"])
    else:
        tier = tier_by_bp
        prem_bp = float(core.usd_to_bp(b_ * 100 * int(core.contracts_for(sh, 0.2)) * 365.0 / dte))
        if tier in ("A", "B") and prem_bp < PREM_MIN_BP:
            tier = "C"
        tier_src = (f"按持仓 bp 分层（{bp:.1f} bp；A ≥ 100、B ≥ 10）"
                    + ("，并用本合约检验 < 1 bp 权利金规则" if tier_by_bp in ("A", "B") else "")
                    + ("；用 --shares 的股数" if shares is not None else "；screen/inputs.csv 不存在"))
        if si is not None and "mv_ab_total" in si.columns:
            mv_ab = float(si["mv_ab_total"].iloc[0])
            t_scr = str(si.loc[ticker, "tier"]) if ticker in si.index else "none"
            mv_ab = mv_ab - (mv13 if t_scr in ("A", "B") else 0.0) + (mv if tier in ("A", "B") else 0.0)
        else:
            mv_ab = float("nan")
    if tier in ("A", "B") and fin(mv_ab) and mv_ab > 0:
        budget = float(core.name_budget(d11, mv, mv_ab))
    else:
        budget = float("inf")
    # ---- 覆盖 30% 条件（§10）→ 实际张数：--coverage 0.3 而四条不全满足时按 20% 计（不静默放大张数）
    cov30 = core.coverage_decision(flat["robust"], mu4, flat["A_mu_star"], L * n30 <= budget + 1e-9,
                                   flat["pass_capacity_30"])
    coverage_used = 0.30 if (coverage == 0.3 and cov30[0] == 0.30) else 0.20
    n_cov = n30 if coverage_used == 0.30 else n20
    flat["n_capacity_test"] = n_cov if n_cov > 0 else 1   # 30% 生效时 cap ≥ n30（§10 第四条），过滤结论不变
    flat["stress_loss_n20_usd"] = L * n20
    flat["stress_loss_n20_bp"] = float(core.usd_to_bp(L * n20))
    flat["budget_usd"] = budget
    flat["stress_pass_n20"] = bool(L * n20 <= budget + 1e-9)
    loss_n = L * n_cov
    stress = {"R_own": flat["R_own"], "R_pool": flat["R_pool"], "R_stress": flat["R_stress"],
              "R_source": "R_own" if flat["R_own"] >= flat["R_pool"] else "R_pool", "hist_short": hist_short,
              "n_hist_days": n_hist, "loss_per_contract": L, "n_contracts": n_cov, "loss_usd": loss_n,
              "loss_bp": float(core.usd_to_bp(loss_n)), "budget_usd": budget,
              "budget_bp": float(core.usd_to_bp(budget)) if np.isfinite(budget) else float("nan"),
              "share_of_budget": loss_n / budget if np.isfinite(budget) and budget > 0 else float("nan"),
              "d11_bp": d11, "mv_usd": mv, "mv_ab_total": mv_ab, "tier": tier, "tier_source": tier_src,
              "stress_price": S * math.exp(flat["R_stress"])}
    if np.isfinite(budget) and L > 0:
        n_max = int(min(n_cov, math.floor(budget / L + 1e-9), flat["cap"]))
        stress["n_max_in_budget"] = max(n_max, 0)
        stress["d11_required_n"] = float(core.d11_required(loss_n, mv, mv_ab))
        stress["d11_required_20"] = float(core.d11_required(L * int(core.contracts_for(sh, 0.2)), mv, mv_ab))
    else:
        stress["n_max_in_budget"] = int(min(n_cov, flat["cap"]))
        stress["d11_required_n"] = stress["d11_required_20"] = float("nan")

    # ---- 闸门（§9.0）
    g = gates_table()
    gates, blocked, open_g = [], False, []
    if g is not None:
        gg = g[g.ticker == ticker]
        for x in gg.itertuples():
            gates.append({"gate": x.gate, "desc": x.gate_desc, "status": x.status,
                          "blocks_execution": bool(x.blocks_execution) if pd.notna(x.blocks_execution) else False,
                          "confirm_by": x.confirm_by if isinstance(x.confirm_by, str) else ""})
        blocked = any(x["blocks_execution"] for x in gates)
        open_g = [x for x in gates if x["status"] not in ("not_applicable", "pass")]

    # ---- 结论（单合约，§10、§9.1、§9.2、§12、§9.0）
    verdict = single_verdict(S=S, K=K, tier=tier, flat=flat, delta=delta, delta_status=dm["status"], n_cov=n_cov,
                             n20=n20, delta_B=delta_B, delta_B_status=dl["status"], stress=stress, blocked=blocked, open_g=open_g,
                             coverage=coverage, cov30=cov30, mu_user=mu_user, has_B=True,
                             no_position=("执行账户无持仓：--shares 0" if shares is not None else "13F 无持仓"))

    # ---- 阈值表（§11.2）
    cols, dates, tau, vfac_c, cross_c, nex_c = threshold_columns_calendar(ticker, e, N)
    hh = float(core.hysteresis(a_ - b_, core.tick_size(b_, tc)))
    rows_, btab = core.bmax_table(S, K, mu_base, r, sigma, tau, vfac_c, cross_c, T_entry=T, jumps=jd, jump_scale=js,
                                  div_amt=div_amt, div_tau_entry=div_tau, h=hh, tick_class=tc)
    bmax = {"rows": [float(x) for x in rows_], "cols_remaining_sessions": cols, "col_dates": dates,
            "col_tau_days": [round(x * 365) for x in tau], "col_n_ex": nex_c, "col_cross": cross_c,
            "h_hysteresis": hh, "table": btab.tolist()}

    # ---- 底价表（§7）
    pmin = pmin_rows(prA, mu_base, S, tc)

    # ---- σ 备选（模型 A，E[X|μ_base]）
    sp = dict(S=S, K=K, T=T, r=r, sigma=sigma, N=N, n_ex=n_ex, cross=cross, jd=jd, js=js, div_amt=div_amt, div_tau=div_tau)
    alts = []
    for m in sigma_methods():
        cc = "sigma_P" if m == "P" else f"sigma_{m}"
        sv = float(st.iv30_ex) if m == "IV30ex" else float(st.get(f"{cc}_{hkey}", np.nan))
        if not (np.isfinite(sv) and sv > 0):
            continue
        exv = ex_A(sp, b_, mu_base, sigma=sv)
        dmm = delta_for_sigma(dl, st, m, hkey)
        d_m = dmm["delta"]
        alts.append({"method": m, "sigma": sv, "ex_base_A": exv, "ex_pct_A": exv / S * 100, "delta": d_m,
                     "delta_status": dmm["status"], "delta_calibrated": bool(dmm["own"]), "delta_label": dmm["label"],
                     "delta_method": dmm["method_src"], "favorable_A": bool(exv / S > d_m), "used": m == sigma_method})

    # ---- 扰动
    extra = {}
    if base_key == "mu1" or base_key == "mu2":
        mus_b = core.mu_scenarios(ticker, r, bi["beta_raw"] + 0.1, T, mu4)
        extra["beta"] = (f"β +0.1（截断后 μ_base 变 {pct(float(mus_b['mu_base']) - mu_base)}）",
                         ex_A(sp, b_, float(mus_b["mu_base"])) - flat["A_ex_base"])
    sens = sensitivities(sp, b_, mu_base, flat["A_p_assign"], extra)
    # r 的扰动：§6 的 μ0、μ1、μ2（从而 μ_base）都随 r 一比一移动，主数字按 μ 联动；μ 固定的数字作次要参照
    dr = 0.0025
    mus_r = core.mu_scenarios(ticker, r + dr, bi["beta_raw"], T, mu4)
    mb_r = float(mus_r["mu_base"])
    sens["r_mu_fixed"] = ("μ 固定时 r +25 bp（次要）", sens["r"][1])
    sens["r"] = (f"r +25 bp（μ_base 随之 {(mb_r - mu_base) * 1e4:+.0f} bp）", ex_A(sp, b_, mb_r, r=r + dr) - ex_A(sp, b_, mu_base))

    # ---- 场景表
    scen = []
    for k in list(mus_d.keys()):
        scen.append({"key": k, "label": MU_LABEL[k], "mu": mus_d[k],
                     "A_ex": flat[f"A_ex_{k}"], "A_ex_pct": flat[f"A_ex_pct_{k}"], "A_ex_ann": flat[f"A_ex_ann_{k}"],
                     "B_ex": flat[f"B_ex_{k}"], "B_ex_pct": flat[f"B_ex_pct_{k}"], "B_ex_ann": flat[f"B_ex_ann_{k}"],
                     "is_base": k == base_key})

    # ---- 参数表
    r21, a21 = past_return(ticker, 21)
    r42, a42 = past_return(ticker, 42)
    r252, a252 = past_return(ticker, 252)
    xs = xi_sample(h).moments()
    mean_sd = jp.shape.mean_sd(js) if jd is not None else (float("nan"), float("nan"))
    ne_txt = (f"下一次财报 {ne['announce'].date()}（{ne['timing']}，{'已确认' if ne['confirmed'] else '未确认，照样计入'}），"
              f"两日窗 d = {ne['d'].date()}、d+1 = {ne['d1'].date()}") if ne else "无已知的下一次财报"
    dv_txt = "；".join(f"{x.ex_date.date()} 除息 {x.amount:g} {x.currency}（{x.status}）" for x in dv_in.itertuples()) or "无"
    params = [
        P("t", "决策日（收盘）", str(ASOF.date()), "common.ASOF；期权链与 σ_P 都是这一天的", "—"),
        P("S", "标的现价（未复权收盘）", usd(S, 4), f"{rel(common.CC / 'prices_daily.csv')} 的 close_raw（§1 v0.3）；链文件 underlying_price {float(row.underlying_price):g} 只作核对",
          eff(sens, "S", "S 越高，call 越接近价内，要赔的越多")),
        P("K", "行权价", f"{K:g}", "命令行 --strike，须在链上存在", eff(sens, "K", "K 越高越价外：赔付少，但同一卖价下权利金也少")),
        P("e / DTE", "到期日 / 日历天数", f"{e.date()} / {dte} 天", "命令行 --expiry", "期限越长，权利金越多，但波动与漂移成本也越大"),
        P("T", "日历年期 (e − t)/365，用于贴现与漂移", num(T, 6), "core.year_frac", "—"),
        P("N", "(t, e] 内交易时段数", str(N), f"{rel(common.CC / 'trading_calendar.csv')}（NYSE 日历）", eff(sens, "N")),
        P("n_ex", "被剔除的财报日个数（由 J 承担）", str(n_ex), "§5：{d, d+1} ∩ (t, e]", "—"),
        P("b / a / m", "bid / ask / mid", f"{usd(b_, 2)} / {usd(a_, 2)} / {usd(0.5 * (b_ + a_), 3)}", quote_src,
          eff(sens, "b", "卖价按 bid 计（§7）；ask 只影响价差过滤与摩擦项的拆分，不影响 E[X]")),
        P("IV_mkt", "链上隐含波动（只作对照）", pct(row.implied_volatility), "期权链 implied_volatility 列", "不进入模型；与 σ_M、σ_P 对照判断期权贵贱"),
        *quote_rows(b=b_, S=S, dte=dte, chain_delta=float(row.delta), oi=float(row.open_interest), volume=float(row.volume),
                    src_chain=rel(common.CHAIN_PATHS[ticker])),
        P("f", "期权费用（美元/股）", usd(core.FEE, 3), "约定 §1", eff(sens, "f")),
        P("c_R1", "被行权后买回股票的成本（美元/股）", usd(core.c_r1(S), 4), "0.005 + 0.0001·S（§1、§7）", eff(sens, "cR1")),
        P("r", "无风险利率（连续复利）", pct(r, 3), f"^IRX {r_date.date()} 贴现率 {float(dtb.loc[r_date]):.3f}% → 连续复利（data/aux/dtb3_daily.csv）",
          eff(sens, "r", "μ0 = r、μ1 = r + clip(β)·5%、μ2 随 μ1 平移：r 升高时权利金多计利息，同时预期漂移（μ_base）同幅上升")
          + "；" + eff(sens, "r_mu_fixed")),
        P("β", "周 β（截到 [0.8, 2.0] 后进入 μ1）", f"{bi['beta_raw']:.3f}（截断后 {bi['beta_clipped']:.2f}）", bi["beta_source"] + "（最近 104 周）",
          eff(sens, "beta", "β 越大，μ1 越高，卖 call 越吃亏") if "beta" in sens else "—"),
    ]
    for k in ("mu0", "mu1", "mu2", "mu3", "mu4"):
        v = mus_d[k]
        src = {"mu0": "= r", "mu1": "r + clip(β)·5%（§6）",
               "mu2": ("μ1 − ln(1.15)(1 − 2^{−T})/T（用户判定高估，§6）" if ticker in core.USER_OVERVALUED else
                       ("= μ1（用户判定合理）" if ticker in core.USER_FAIR else "无用户估值 → 不设")),
               "mu3": ("同 μ2，H = 2 个月" if ticker in core.USER_OVERVALUED else
                       ("= μ1（用户判定合理）" if ticker in core.USER_FAIR else "无用户估值 → 不设")),
               "mu4": (f"过去 252 日年化对数收益 {pct(m4.get('ann_log_return', np.nan))} + ½σ̂²（σ̂ {pct(m4.get('sigma_rms', np.nan))}），复权收盘"
                       if m4["status"] == "ok" else "不足 252 日 → 样本不足")}[k]
        params.append(P(k.replace("mu", "μ"), MU_LABEL[k], pct(v), src,
                        ("决策基准（" + ("高估四只用 μ2" if base_key == "mu2" else "用 μ1") + "）；" if k == base_key else "")
                        + "μ 越高 E[X] 越低（见 μ_base 行）"))
    if mu_user is not None:
        params.append(P("μ_user", "你输入的年化总预期收益", pct(mu_user), "命令行 --mu", "只作附加情景，不改变 μ_base"))
    params += [
        P("μ_base", "决策所用漂移", f"{pct(mu_base)}（{base_key.replace('mu', 'μ')}）", "§6.3：INTC NBIS LITE CBRS 用 μ2，其余用 μ1", eff(sens, "mu")),
        P("σ", f"模型 A 扩散波动（{sigma_method}，{'21' if hkey == 'h21' else '42'} 日预测）", pct(sigma),
          f"{rel(VOL / 'sigma_current.csv')} 的 {col}_{hkey}（N − n_ex = {n_eff} → ξ 网格 h = {h}，h ≤ 30 用 21 日，否则 42 日；§8 选定方法 {vol_selection()['sigma_p_method']}）",
          eff(sens, "sigma", "σ 越高，call 期望赔付越大")),
        P("σ_B", "模型 B 与 R_pool 所用 σ（一律用最佳纯价格方法）", pct(sigB),
          f"{rel(VOL / 'sigma_current.csv')} 的 {sigB_col}（§4、§8；最佳纯价格方法 {vol_selection().get('xi_sigma_method', '—')}）",
          "只影响模型 B（稳健判断）与压力涨幅 R_pool"),
        P("V", "扩散方差 σ²(N − n_ex)/252", num(sigma ** 2 * vf, 6), "§3", "—"),
        P("J", "财报跳空（共同形状 × 名字尺度）",
          (f"跨财报：尺度 s = {js:.4f}，节点 {len(jd.nodes)} 个，归一后 sd {mean_sd[1]:.4f}，c_J = {float(jd.c_J(js)):.5f}" if jd is not None
           else "本合约不跨财报（J 不计入）"),
          f"src/cc14/model/jumps.py（与 {rel(JMP / 'jump_nodes_current.csv')} 同源）；本股事件 {jp.n} 次，s_own {num(jp.s_own)}、s_pool {num(jp.s_pool)}（{jp.s_pool_rule}），k = 8 收缩"
          + (f"；{jp.flag}" if jp.flag else "") + f"；{ne_txt}",
          eff(sens, "J", "") + ("；" + eff(sens, "cross") if "cross" in sens else "") if jd is not None else "不跨财报时无影响"),
        P("ξ", "模型 B 的标准化经验收益样本", f"h = {h}，{xs['n']:,} 个观测，加权均值 {num(xs['mean'], 3)}、方差 {num(xs['var'], 3)}",
          f"{rel(XI_POOL)}（名字等权权重 w）", "ξ 尾部越厚，模型 B 的赔付越大"),
        P("D, t_ex", "(t, e] 内的股息", dv_txt, f"{rel(common.CC / 'dividends.csv')}（estimated 为估计值）",
          eff(sens, "D", "股息降低远期，赔付减少；但价内时有提前行权风险（§11.6）") if "D" in sens else "窗口内无股息"),
        P("κ", "次日开盘回补的开盘跳空修正 ln E[e^ε]", num(kap, 6), "2018 起 ln(O_t/C_{t−1})", "只影响 R1-open 口径的 E[X]"),
        P("tick", "最小变动价位类别", f"{tc}（bid 处 {flat['tick']:g}）", f"{rel(FACTS / 'tick_classes.csv')}（Cboe penny 清单）", "决定底价、限价的取整"),
        P("n_sh", "持股数", f"{sh:,}", ("13F（2026-06-30）" if shares is None else "命令行 --shares") + f"，{rel(common.CC / 'positions.csv')}", "决定张数与压力损失的规模"),
        P("覆盖 / 张数", "覆盖比例与张数 floor(n_sh × 覆盖 / 100)",
          f"{coverage_used:.0%} / {n_cov} 张" + (f"（要求 30% 即 {n30} 张，§10 条件不满足，按 20% 计）" if coverage_used != coverage else ""),
          "命令行 --coverage（§10：30% 须四条同时满足，否则 20%）", "张数越多，E[X] 与压力损失同比放大"),
        P("δ", f"赢家诅咒修正（§9.1 更划算门槛，占 S；模型 A 用 σ 口径 {sigma_method} 的 δ）", f"{delta:.5f}（{dm['status']}）", dm["source"],
          "δ 越大越难判定\"更划算\""),
        P("δ_B", "模型 B 的更划算门槛（模型 B 一律用 σ_P，故用决策 δ）", f"{delta_B:.5f}（{dl['status']}）", dl["source"],
          "只影响\"稳健\"（模型 B）判断"),
        P("D11 / 预算", "组合压力限额与分配到本名的预算",
          (f"{d11:g} bp → {usd(budget, 0)} 美元" if np.isfinite(budget) else f"{d11:g} bp → 本名 {tier} 层，不分配预算"),
          "§12：预算 = D11 × 13F 总市值 × 本名市值 ÷ A、B 层市值合计" + (f"（{usd(mv_ab, 0)} 美元，{tier_src}）" if fin(mv_ab) else ""),
          "预算越大，越容易通过压力检验"),
        P("R_stress", "压力涨幅 max(R_own, R_pool)", f"{flat['R_stress']:.4f}（R_own {num(flat['R_own'])}、R_pool {num(flat['R_pool'])}）",
          f"R_own：本股 2018 年起最大 {N} 日对数涨幅；R_pool：模型 B 在 μ = 0 下 ln(S_T/S) 的 99.5% 分位（§12）"
          + ("；本股历史不足 756 日，用池化压力" if hist_short else ""), "越大，压力损失越大"),
        P("过去涨幅", "过去 21 / 42 / 252 日实际涨幅（年化对数）",
          f"{pct(r21)}（{pct(a21)}）/ {pct(r42)}（{pct(a42)}）/ {pct(r252)}（{pct(a252)}）", "拆股调整收盘", "与 μ* 对照"),
    ]

    # ---- 核对
    checks = []
    jn = JMP / "jump_nodes_current.csv"
    if jd is not None and jn.exists():
        jj = pd.read_csv(jn)
        jj = jj[(jj.ticker == ticker) & (jj.variant == "shrunk")]
        if len(jj):
            checks.append({"check": "跳空尺度与 jump_nodes_current.csv 一致", "calc": js, "file": float(jj.scale.iloc[0]),
                           "ok": bool(abs(js - float(jj.scale.iloc[0])) <= 1e-6 * max(1.0, abs(js)))})
    nf = JMP / "next_event.csv"
    if ne and nf.exists():
        nn = pd.read_csv(nf).set_index("ticker")
        if ticker in nn.index:
            checks.append({"check": "下一次财报 d+1 与 next_event.csv 一致", "calc": str(ne["d1"].date()),
                           "file": str(nn.loc[ticker, "d1"]), "ok": str(ne["d1"].date()) == str(nn.loc[ticker, "d1"])})
    if si is not None and ticker in si.index:
        for k_, v_ in (("S", S), ("r", r), ("beta_raw", bi["beta_raw"]), ("mu4", mu4), ("kappa_open", kap)):
            fv = float(si.loc[ticker, k_])
            checks.append({"check": f"{k_} 与 screen/inputs.csv 一致", "calc": v_, "file": fv,
                           "ok": bool((not np.isfinite(fv) and not np.isfinite(v_)) or abs(v_ - fv) <= 1e-9 * max(1.0, abs(fv)))})
    dev = float(row.underlying_price) / S - 1
    if abs(dev) > 0.005:
        notes.append(f"链文件 underlying_price 与 close_raw 相差 {pct(dev)}（> 0.5%），报价与 S 可能不同时。")
    if ci["any_unconfirmed"]:
        notes.append("窗口内的财报日期未经公司确认（§5：照样计入）。")
    ee = [x for x in dv_in.itertuples()]
    for x in ee:
        if core.early_exercise_expected(S, K, b_, float(x.amount), True):
            notes.append(f"按当前价，{x.ex_date.date()} 除息前可能被提前行权（§11.6）。")

    # 筛选对该名字的选约（参照）
    scr = None
    dd = screen_decisions()
    if dd is not None and ticker in set(dd.ticker):
        z = dd[dd.ticker == ticker].iloc[0]
        scr = {"contract": z.contract if isinstance(z.contract, str) else None, "kind": z.contract_kind,
               "model_conclusion": z.model_conclusion, "conclusion": z.conclusion,
               "n_contracts": float(z.n_contracts), "tier": z.tier,
               "same_contract": isinstance(z.contract, str) and z.contract == flat["contract"],
               "backtest_evidence": z.backtest_evidence if isinstance(z.backtest_evidence, str) else None}

    # 订单参考（§11.7）
    order = {"p_floor": flat["A_p_min"], "p_floor_tick_up": float(core.round_sell_up(flat["A_p_min"], tc)),
             "one_shot": core.one_shot_price(b_, a_, flat["A_p_min"], tc),
             "ladder": core.order_ladder(b_, a_, flat["A_p_min"], tc),
             **order_plan(verdict, float(row.volume), ticker=ticker, contract=flat["contract"]),
             "fill_prices": core.fill_prices(b_, a_, tc),
             "expiry_buyback": core.expiry_buyback(S, K, b_, a_, tc)}

    res = {
        "mode": 1, "title": f"{ticker} {e.date()} K{K:g} call（决策日 {ASOF.date()}）",
        "ticker": ticker, "contract": flat["contract"], "S": S, "K": K, "dte": dte, "T": T, "r": r,
        "bid": b_, "ask": a_, "mu_base": mu_base, "base_key": base_key, "delta": delta, "delta_status": dm["status"],
        "delta_B": delta_B, "tier": tier, "coverage": coverage, "coverage_used": coverage_used, "shares": sh, "n_contracts": n_cov, "tick_class": tc,
        "sigma": sigma, "sigma_method": sigma_method, "cross": bool(cross), "user_valuation":
            ("高估" if ticker in core.USER_OVERVALUED else ("合理" if ticker in core.USER_FAIR else "无")),
        "params": params, "scenarios": scen, "flat": flat,
        "breakeven": {"A_mu_star": flat["A_mu_star"], "B_mu_star": flat["B_mu_star"], "A_sigma_star": flat["A_sigma_star"],
                      "A_g_star_1y": flat["A_g_star_1y"], "A_g_star_2m": flat["A_g_star_2m"],
                      "B_g_star_1y": flat["B_g_star_1y"], "B_g_star_2m": flat["B_g_star_2m"], "mu1": mus_d["mu1"],
                      "g_ref_label": "μ1", "A_g_applicable": g_applicable(flat["A_mu_star"], mus_d["mu1"]),
                      "B_g_applicable": g_applicable(flat["B_mu_star"], mus_d["mu1"]),
                      "mu4": mu4, "past": {"21": (r21, a21), "42": (r42, a42), "252": (r252, a252)}},
        "decomp": {**dA, "text": decomp_text(dA, 0.5 * (b_ + a_), r, mu_base, T, sigma, row.implied_volatility, dA["sigma_M"])},
        "risk": {"A_p_assign": flat["A_p_assign"], "B_p_assign": flat["B_p_assign"], "A_p_loss": flat["A_p_loss"],
                 "B_p_loss": flat["B_p_loss"], "A_cvar5": flat["A_cvar5"], "B_cvar5": flat["B_cvar5"],
                 "A_q95": flat["A_q95"], "B_q95": flat["B_q95"], "A_J_contrib": flat["A_J_contrib"],
                 "A_ex_base_open": flat["A_ex_base_open"], "A_ex_base": flat["A_ex_base"]},
        "filters": {k: flat[k] for k in ("spread", "pass_bid", "pass_spread", "pass_oi", "pass_capacity", "pass_all",
                                         "cap_oi", "cap_vol", "cap_batch", "cap", "binding", "pass_capacity_30")},
        "pmin": pmin, "p_min_delta": flat["A_p_min_delta"], "bmax": bmax, "stress": stress, "gates": gates,
        "gate_blocked": blocked, "cov30": {"coverage": cov30[0], "conditions": cov30[1]}, "verdict": verdict,
        "sigma_alts": alts, "sensitivities": {k: {"bump": v[0], "d_ex": v[1]} for k, v in sens.items()},
        "order": order, "screen": scr, "checks": checks, "notes": notes, "delta_info": dl,
    }
    res["manifest"] = manifest(argv or [], input_files(ticker))
    return res


TRADEABLE = ("卖", "限额", "容量")    # 模型判断以此开头才给分批 / 拆分计划（限额、容量两类交用户决定，给出供参照）


def screen_split(ticker: str, contract: str):
    """筛选 split_plan.csv 里以本合约为所选合约（用户规则）的拆分方案；没有则 None。"""
    f = SCREEN / "split_plan.csv"
    if not f.exists():
        return None
    d = pd.read_csv(f)
    d = d[(d.ticker == ticker) & (d.rule == "user") & (d.select_contract == contract) & d.contract.notna()]
    if d.empty:
        return None
    z = d.iloc[0]
    legs = [{"contract": x.contract, "n_contracts": int(x.n_contracts), "share_of_total": float(x.share_of_total),
             "batch_plan": str(x.batch_plan) if pd.notna(x.batch_plan) else ""}
            for x in d.sort_values("leg").itertuples()]
    return {"n_target": int(z.split_n_target), "n_total": int(z.split_n_total), "status": str(z.split_status),
            "method": str(z.split_method) if pd.notna(z.split_method) else "", "rule_ok": bool(z.split_rule_ok),
            "legs": legs}


def order_plan(verdict: dict, volume, *, ticker=None, contract=None, manual=False, volume_given=True) -> dict:
    """§11.7（v0.3）分批与行权价拆分。只在模型判断以"卖 / 限额 / 容量"开头且张数 ≥ 1 时给计划。
    总张数 ≤ 本行权价一日上限 max(10, 50% × 前一日成交量)：一个行权价、一日下完；超过：必须拆到 2–3 个行权价
    （单一行权价 ≤ 60%），不给单一行权价的多日计划。"""
    n = int(verdict["n_allowed"])
    vol = float(volume) if (volume is not None and np.isfinite(float(volume))) else None
    out = {"batch_n": 0, "batch_plan": [], "batch_limit": None, "split_required": None, "split_legs": [],
           "split_source": None, "plan_text": ""}
    if n < 1 or not verdict["model"].startswith(TRADEABLE):
        out["plan_text"] = f"不给分批计划（模型判断：{verdict['model']}）"
        return out
    out["batch_n"] = n
    try:
        req = bool(core.split_required(n, vol))
    except ValueError:
        out["plan_text"] = (f"总张数 {n} > 10 而" + ("未给 --volume" if manual and not volume_given else "本行权价成交量缺失")
                            + "，无法判定一日分批上限与是否须拆分（§11.7）")
        return out
    lim = int(core.batch_limit(vol))
    out.update(batch_limit=lim, split_required=req)
    if not req:
        out["batch_plan"] = core.batch_plan(n, vol)
        out["plan_text"] = (f"{n} 张 ≤ 本行权价一日上限 {lim} 张（max(10, 50% × 前一日成交量)），只用这一个行权价、一日下完"
                            + ("（未给 --volume，按下限 10 张判定）" if vol is None else ""))
        return out
    txt = f"总张数 {n} > 本行权价一日上限 {lim} 张，§11.7 要求拆到 2–3 个行权价（单一行权价 ≤ 60%，每个都须通过 §9），不按本行权价多日分批"
    sp = screen_split(ticker, contract) if (ticker and contract) else None
    if sp is not None and sp["n_target"] == n and sp["n_total"] == n:
        out["split_legs"] = sp["legs"]
        out["split_source"] = f"{rel(SCREEN / 'split_plan.csv')}（{sp['status']}；{sp['method']}）"
        txt += ("；筛选的拆分：" + "，".join(f"{x['contract']} {x['n_contracts']} 张（{x['share_of_total']:.0%}，分批 {x['batch_plan']}）"
                                           for x in sp["legs"])
                + f"（{sp['method']}；{'合规' if sp['rule_ok'] else '不合规'}）")
    elif sp is not None:
        out["split_source"] = f"{rel(SCREEN / 'split_plan.csv')}"
        txt += f"；筛选的拆分方案按 {sp['n_total']} 张（目标 {sp['n_target']} 张），与本次 {n} 张不同，未套用"
    elif manual:
        txt += "；手动模式没有其他行权价的报价，须另选 1–2 个行权价分别用本计算器检验"
    else:
        txt += "；筛选没有以本合约为所选合约的拆分方案，须另选行权价（各自用本计算器检验）"
    out["plan_text"] = txt
    return out


def P(sym, meaning, value, source, effect) -> dict:
    return {"sym": sym, "meaning": meaning, "value": value, "source": source, "effect": effect}


def cnt_txt(x) -> str:
    return f"{float(x):,.0f}" if x is not None and fin(x) else "缺失"


def quote_rows(*, b, S, dte, chain_delta, oi, volume, src_chain) -> list:
    """§7"其他"：年化 bid 收益率、delta、OI、volume 的参数行（两种模式共用）。"""
    y = b / S * 365.0 / dte
    return [
        P("y_b", "年化 bid 收益率 b/S·365/DTE", pct(y), f"由 b、S、DTE 算出（§7 其他）：{usd(b, 2)} / {usd(S, 2)} × 365 / {dte}",
          "不进入 E[X]，也不决定\"更划算\"；§9.2 用户规则在更划算的合约里按它取最高者（0.01 个百分点内并列取 P(被行权) 低者）"),
        P("Δ_chain", "链上 delta（报价方模型值）", num(chain_delta, 4) if chain_delta is not None and fin(chain_delta) else "未提供",
          src_chain + " 的 delta 列" if chain_delta is not None else "手动模式无链上 delta（不影响计算）",
          "不进入模型，只作对照：可与本模型的 P(被行权) 和底价表的 Δ_M 对照"),
        P("OI / vol", "未平仓量 / 前一交易日成交量（张）", f"{cnt_txt(oi)} / {cnt_txt(volume)}",
          ((src_chain + " 的 open_interest、volume 列") if src_chain.endswith((".parquet", ".csv")) else src_chain)
          if oi is not None else "未给 --oi --volume",
          "只进入过滤与容量（OI > 0；容量 = min(OI/5, 3×成交量, 5 日分批)），不改变每股 E[X]"),
    ]


def single_verdict(*, S, K, tier, flat, delta, delta_status, n_cov, n20, stress, blocked, open_g, coverage, cov30,
                   mu_user, has_B, no_position="13F 无持仓", delta_B=None, delta_B_status=None) -> dict:
    """单合约结论，顺序：过滤（§9.1）→ 更划算（§9.1）→ 压力与容量定张数（§12、§9.2 降张数口径同筛选）→
    分层（§0.1）→ 闸门（§9.0）。容量不足不直接判"不卖"：与筛选相同，按容量与预算把张数降下来，再看是否 ≥ 20% 覆盖。"""
    exA, exB = flat["A_ex_base"], flat.get("B_ex_base", float("nan"))
    lines = []
    fav_A = bool(exA / S > delta)
    dB = delta if delta_B is None else delta_B
    fav_B = bool(exB / S > dB) if has_B and fin(exB) else None
    lines.append(f"更划算（模型 A）：E[X|μ_base]/S = {pct(exA / S, 3)} {'>' if fav_A else '≤'} δ = {pct(delta, 3)}（{delta_status}）→ {'是' if fav_A else '否'}。")
    if has_B:
        lines.append(f"稳健（模型 B）：E[X|μ_base]/S = {pct(exB / S, 3)} {'>' if fav_B else '≤'} δ_B = {pct(dB, 3)}"
                     f"（{delta_B_status or delta_status}）→ {'是' if fav_B else '否'}。")
    hard = [lab for k, lab in (("pass_bid", "bid < 0.05"), ("pass_spread", "价差 > 15%"), ("pass_oi", "OI = 0"))
            if flat.get(k) is not None and not bool(flat[k])]
    cap = flat.get("cap")
    if cap is not None and int(cap) < 1 and flat.get("pass_oi"):
        hard.append("容量 0 张")
    if flat.get("pass_oi") is None:
        lines.append("过滤：未提供 OI、成交量，只检验了 bid 与价差" + (f"（未过：{'、'.join(hard)}）" if hard else "（通过）") + "，容量未检验。")
    else:
        cap_txt = (f"容量 {int(cap)} 张（约束项 {flat.get('binding')}）" + (" ≥ " if flat.get("pass_capacity") else " < ")
                   + f"{flat.get('n_capacity_test', n_cov)} 张")
        lines.append("过滤（§9.1）：" + ("bid、价差、OI 通过；" if not hard else f"未过：{'、'.join(hard)}；") + cap_txt + "。")
    if mu_user is not None and "A_ex_user" in flat:
        ux = flat["A_ex_user"]
        lines.append(f"按你的漂移观点 μ_user = {pct(mu_user)}：E[X]/S = {pct(ux / S, 3)} → {'更划算' if ux / S > delta else '不更划算'}"
                     f"（μ_user {'<' if mu_user < flat['A_mu_star'] else '≥'} μ* = {pct(flat['A_mu_star'])}）。")
    L, budget = stress.get("loss_per_contract", float("nan")), stress.get("budget_usd", float("inf"))
    n_alw, binding = n_cov, ""
    if n_cov < 1:
        n_alw = 0
        model = "不可做（张数 < 1，§10）"
        lines.append(f"张数：floor(股数 × {'30' if (coverage == 0.3 and cov30[0] == 0.30) else '20'}% / 100) = {n_cov}"
                     " 张 < 1，§10 规定不可做；以上每股数字只作参考。")
    elif K < S:
        model = "不卖（价内 call，§12 不卖价内）"
    elif hard:
        model = "不卖（未过过滤）"
    elif not fav_A:
        model = "不卖（这张合约不更划算）"
    else:
        nb = math.floor(budget / L + 1e-9) if (fin(L) and L > 0 and np.isfinite(budget)) else math.inf
        nc = int(cap) if cap is not None else math.inf
        n_alw = int(max(min(n_cov, nb, nc), 0))
        binding = "+".join(k for k, v in (("压力", nb), ("容量", nc)) if v == n_alw and n_alw < n_cov)
        if n_alw >= n_cov:
            model = "卖" + ("" if np.isfinite(budget) or tier == "manual" else "（本名不分配压力预算，未做限额检验）")
        elif n_alw >= n20 and n20 > 0:
            model = f"卖（{binding}限制下降到 {n_alw} 张，仍 ≥ 20% 覆盖）"
        else:
            model = ("限额下达不到 20% 覆盖（交用户决定）" if "压力" in binding else "容量下达不到 20% 覆盖（交用户决定）")
            if fin(L) and np.isfinite(budget):
                lines.append(f"张数：{n_cov} 张的压力损失 {usd(L * n_cov, 0)} 美元，预算 {usd(budget, 0)} 美元；"
                             f"压力与容量共同允许 {n_alw} 张（约束：{binding or '—'}）。")
            if "压力" in binding and (cap is None or int(cap) >= n20):
                lines.append(f"三个选项（§9.2）：(a) 把 D11 提高到 {num(stress.get('d11_required_20'), 1)} bp，可按 20% 覆盖卖；"
                             f"(b) 降低覆盖到 {n_alw} 张（需用户改变 20–30% 的决定）；(c) 不做。")
            elif cap is not None and int(cap) < n20:
                lines.append(f"容量 {int(cap)} 张 < 20% 覆盖的 {n20} 张：" + ("" if tier == "manual" else "提高 D11 也做不到 20%；")
                             + f"选项为 (b) 降低覆盖到 {n_alw} 张（需用户改变 20–30% 的决定）或 (c) 不做。")
    if tier == "C":
        final = "规模不足，不建议执行（C 层）；模型判断：" + model
    elif tier == "none":
        final = f"不可执行（{no_position}，只给每 100 股口径）；模型判断：" + model
    elif blocked and model.startswith(("卖", "限额", "容量")):
        final = f"不可执行（闸门 {'、'.join(x['gate'] for x in open_g)} 未过）；模型结论：{model}"
    else:
        final = model
    if coverage == 0.3 and cov30[1]:
        c = cov30[1]
        lines.append("30% 覆盖条件（§10）：" + ("全部满足。" if cov30[0] == 0.30 else "不满足（" + "、".join(
            k for k, v in (("稳健（模型 A、B 都更划算）", c["model_B_pass"]), ("有 μ4 且 μ* > μ4", c["mu_star_gt_mu4"]),
                           ("30% 下压力 ≤ 预算", c["stress_ok_30"]), ("30% 容量", c["capacity_ok_30"])) if not v)
            + f" 未满足），规格只允许 20%，张数按 20% 覆盖计为 {n_cov} 张。"))
    return {"model": model, "final": final, "favorable_A": fav_A, "favorable_B": fav_B, "lines": lines,
            "n_allowed": n_alw, "binding": binding}


# ================================================================== 模式 2
def compute_mode2(*, S, K, dte, bid, ask, sigma, mu, r, N=None, beta=None, jump_sd=None, earnings_in_window=False,
                  n_ex=None, earn_days=None, dividend=None, ex_days=None, tick_class="nonpenny", oi=None, volume=None,
                  shares=None, coverage=0.2, stress_R=None, delta=None, argv=None) -> dict:
    req = {"--S": S, "--K": K, "--dte": dte, "--bid": bid, "--ask": ask, "--sigma": sigma, "--mu": mu, "--r": r}
    miss = [k for k, v in req.items() if v is None]
    if miss:
        raise CalcError(f"模式 2 缺少必填参数：{' '.join(miss)}")
    for k, v in req.items():
        if not np.isfinite(float(v)):
            raise CalcError(f"{k} 须为有限数")
    if S <= 0 or K <= 0:
        raise CalcError("--S、--K 须为正")
    if int(dte) != dte or dte < 1:
        raise CalcError(f"--dte 须为正整数（日历天数），收到 {dte}")
    dte = int(dte)
    if bid < 0 or ask <= 0 or ask < bid:
        raise CalcError(f"报价不合法：须 0 ≤ bid ≤ ask 且 ask > 0（收到 bid {bid}、ask {ask}）")
    if sigma <= 0 or sigma > 5:
        raise CalcError(f"--sigma 须在 (0, 5] 内（年化小数，0.6 = 60%），收到 {sigma}")
    check_mu(mu)
    if abs(r) > 1:
        raise CalcError(f"--r 是年化小数（0.04 = 4%），须 |r| ≤ 1，收到 {r}")
    N_src = "命令行 --N"
    if N is None:
        N = int(round(dte * 252 / 365))
        N_src = "未给 --N：按 round(DTE × 252/365) 估计"
    if not np.isfinite(float(N)) or int(N) != N or N < 1 or N > dte:
        raise CalcError(f"--N 须为 1..DTE 之间的整数（交易日数），收到 {N}")
    N = int(N)
    if (jump_sd is None) != (not earnings_in_window):
        raise CalcError("--jump-sd 与 --earnings-in-window 必须同时给出（跨财报时要给跳空的标准差；不跨财报时两者都不给）")
    if jump_sd is not None and not (0 < jump_sd < 2):
        raise CalcError(f"--jump-sd 须在 (0, 2) 内（对数收益标准差，0.08 = 8%），收到 {jump_sd}")
    if n_ex is None:
        n_ex = 2 if earnings_in_window else 0
    elif not earnings_in_window and n_ex != 0:
        raise CalcError("--n-ex 只在 --earnings-in-window 时使用")
    if not np.isfinite(float(n_ex)) or int(n_ex) != n_ex or not 0 <= n_ex <= 2 or n_ex >= N:
        raise CalcError(f"--n-ex 须为 0–2 的整数且小于 N，收到 {n_ex}")
    n_ex = int(n_ex)
    if earn_days is not None and (not earnings_in_window or not (0 <= earn_days < dte)):
        raise CalcError("--earn-days（距财报公布日的日历天数）只在 --earnings-in-window 时使用，且须在 [0, DTE) 内")
    if (dividend is None) != (ex_days is None):
        raise CalcError("--dividend 与 --ex-days 必须同时给出")
    if dividend is not None and (dividend <= 0 or not (0 < ex_days <= dte)):
        raise CalcError("--dividend 须为正，--ex-days 须在 (0, DTE] 内")
    try:
        tc = core._tc(tick_class)
    except ValueError:
        raise CalcError(f"--tick-class 只能是 penny 或 nonpenny，收到 {tick_class}")
    if (oi is None) != (volume is None):
        raise CalcError("--oi 与 --volume 必须同时给出（容量要用两者）")
    for k, v in (("--oi", oi), ("--volume", volume)):
        # 缺失不能当 0（core.split_required 同理）：NaN、负数、非整数一律拒绝
        if v is not None and not (np.isfinite(float(v)) and float(v) >= 0 and float(v).is_integer()):
            raise CalcError(f"{k} 须为非负整数（张），收到 {v}")
    if delta is not None and not (np.isfinite(float(delta)) and 0 <= float(delta) < 1):
        raise CalcError(f"--delta 须为 [0, 1) 内的有限数（占 S 的比例；§13.4(e) 下限 0），收到 {delta}")
    if coverage not in COVERAGES:
        raise CalcError(f"--coverage 只能是 0.2 或 0.3，收到 {coverage}")
    check_shares(shares)
    if stress_R is not None and not (0 < stress_R < 5):
        raise CalcError("--stress-R 是压力情景下 N 日对数涨幅（如 0.5），须在 (0, 5) 内")
    if beta is not None and not np.isfinite(beta):
        raise CalcError("--beta 须为有限数")

    T = dte / 365.0
    cross = bool(earnings_in_window)
    jd = core.JumpDist.normal(1.0) if cross else None
    js = float(jump_sd) if cross else 1.0
    div_amt = np.array([float(dividend)]) if dividend is not None else None
    div_tau = np.array([ex_days / 365.0]) if dividend is not None else None
    dl = delta_info()
    d_src = dl["source"] + "（cc14 池校准，用于其他股票只是近似）"
    if delta is not None:
        dl = {**dl, "delta": float(delta), "status": "用户输入"}
        d_src = "命令行 --delta"
    dlt = dl["delta"]
    sp = dict(S=float(S), K=float(K), T=T, r=float(r), sigma=float(sigma), N=N, n_ex=n_ex, cross=cross, jd=jd, js=js,
              div_amt=div_amt, div_tau=div_tau)
    pr = pricer_A(sp)
    mus_d = {"mu0": float(r)}
    if beta is not None:
        mus_d["mu1"] = float(core.mu1(r, beta))
    mus_d["user"] = float(mu)
    mA = core.contract_metrics(pr, np.array([bid]), np.array([ask]), mus_d, float(mu), np.array([dte]), with_sigma_star=True)
    flat = {f"A_{k}": float(v) for k, v in mA.iloc[0].items()}
    flat.update(S=float(S), strike=float(K), bid=float(bid), ask=float(ask), dte=dte, T=T, N=N, n_ex=n_ex, cross=cross,
                sigma_used=float(sigma), mu_base=float(mu), p=float(bid), mid=0.5 * (bid + ask))
    if cross:
        pr0 = pricer_A(sp, jd=None, cross=False)
        flat["A_ex_base_nojump"] = f1(pr0.expected_excess(np.array([bid]), float(mu))[0])
    else:
        flat["A_ex_base_nojump"] = flat["A_ex_base"]
    flat["A_J_contrib"] = flat["A_ex_base"] - flat["A_ex_base_nojump"]
    flat["A_q95"] = f1(pr.quantile(float(mu), 0.95))
    # §6.4：g* 以 μ1 为"不高估"基准；未给 --beta 时没有 μ1，g* 不计算（不能拿 μ 自己当基准）
    mu_ref = mus_d.get("mu1", float("nan"))
    flat["A_g_star_1y"] = f1(core.g_star(mu_ref, flat["A_mu_star"], T, core.H_BASE))
    flat["A_g_star_2m"] = f1(core.g_star(mu_ref, flat["A_mu_star"], T, core.H_BELIEF))
    flat["A_p_min_delta"] = f1(pr.p_min_delta(float(mu)))
    mults, tab = pr.p_min_grid(float(mu), core.PMIN_GRID)
    for j, m in enumerate(mults):
        flat[f"A_pmin_S{int(round(m * 100)):03d}"] = float(tab[0, j])
    dA = {k: (f1(v) if v is not None else None) for k, v in pr.decompose(np.array([bid]), np.array([ask]), float(mu)).items()}

    sh = int(shares) if shares is not None else 0
    # §10：30% 要求模型 B 与 μ4，手动模式无法检验 → 一律按 20% 计张数（--coverage 0.3 只产生说明）
    n_cov = int(core.contracts_for(sh, 0.2)) if shares is not None else 1
    n_cap = n_cov if n_cov > 0 else 1
    if oi is not None:
        fl = core.filters(np.array([bid]), np.array([ask]), np.array([float(oi)]), np.array([float(volume)]), n_cap)
        for k in ("spread", "pass_bid", "pass_spread", "pass_oi", "pass_capacity", "pass_all",
                  "cap_oi", "cap_vol", "cap_batch", "cap", "binding"):
            v = np.asarray(fl[k]).ravel()[0]
            flat[k] = v.item() if hasattr(v, "item") else v
    else:
        sr = f1(core.spread_ratio(bid, ask))
        flat.update(spread=sr, pass_bid=bool(bid >= core.MIN_BID - 1e-12),
                    pass_spread=bool(np.isfinite(sr) and sr <= core.MAX_SPREAD + 1e-12), pass_oi=None, pass_capacity=None,
                    pass_all=None, cap=None)
    flat["n_capacity_test"] = n_cap
    flat["ann_bid_yield"] = bid / S * 365.0 / dte
    flat["tick_class"] = tc
    flat["tick"] = float(core.tick_size(bid, tc))
    flat["delta_wc"] = dlt
    flat["favorable_A"] = bool(flat["A_ex_base"] / S > dlt)

    stress = {"loss_per_contract": float("nan"), "budget_usd": float("inf"), "n_contracts": n_cov}
    if stress_R is not None:
        L = f1(core.stress_loss(S, K, bid, T, r, stress_R, 1))
        stress.update(R_stress=float(stress_R), loss_per_contract=L, loss_usd=L * n_cov,
                      loss_bp_13f=float(core.usd_to_bp(L * n_cov)), stress_price=S * math.exp(stress_R),
                      n_max_in_budget=n_cov, d11_required_20=float("nan"))
    verdict = single_verdict(S=S, K=K, tier="manual", flat=flat, delta=dlt, delta_status=dl["status"], n_cov=n_cov,
                             n20=int(core.contracts_for(sh, 0.2)) if shares is not None else 1, stress=stress,
                             blocked=False, open_g=[], coverage=coverage, cov30=(0.2, {}), mu_user=None, has_B=False)
    if coverage == 0.3:
        verdict["lines"].append(f"30% 覆盖条件（§10）要求模型 B 通过与 μ4，手动模式无法检验，规格下只能按 20%，张数按 20% 计为 {n_cov} 张。")

    # 阈值表（近似日历：剩余 k 个交易日对应 k/N × DTE 个日历日）
    bmax, bnote = None, ""
    cols = core.weekly_remaining(N)
    if cross and earn_days is None:
        bnote = "跨财报但未给 --earn-days（距财报公布日的日历天数），无法确定各列是否仍跨财报，阈值表不输出。"
    else:
        sd = None
        if cross:
            sd = max(1, int(round(earn_days * N / dte))) if earn_days > 0 else 1   # 公布日 d 所在的交易日序号（1..N）
        tau, vfac_c, cross_c, nex_c = [], [], [], []
        for k in cols:
            pos0 = N - k                              # 列日期对应的已过交易日数
            if cross:
                ds = [x for x in (sd, sd + 1) if pos0 < x <= N]
                ne_ = len(ds)
                cr = pos0 < sd + 1 <= N
            else:
                ne_, cr = 0, False
            tau.append(dte * k / N / 365.0)
            vfac_c.append((k - ne_) / 252.0)
            cross_c.append(cr)
            nex_c.append(ne_)
        hh = float(core.hysteresis(ask - bid, core.tick_size(bid, tc)))
        rows_, btab = core.bmax_table(float(S), float(K), float(mu), float(r), float(sigma), tau, vfac_c, cross_c,
                                      T_entry=T, jumps=jd, jump_scale=js, div_amt=div_amt, div_tau_entry=div_tau,
                                      h=hh, tick_class=tc)
        bmax = {"rows": [float(x) for x in rows_], "cols_remaining_sessions": cols, "col_dates": None,
                "col_tau_days": [round(x * 365) for x in tau], "col_n_ex": nex_c, "col_cross": cross_c,
                "h_hysteresis": hh, "table": btab.tolist()}
        bnote = "手动模式没有交易日历：剩余 k 个交易日按 k/N × DTE 折成日历日" + ("；财报日按 --earn-days × N/DTE 折成交易日序号" if cross else "") + "。"
    pmin = pmin_rows(pr, float(mu), float(S), tc)
    extra = {}
    if beta is not None:
        extra["beta"] = ("β +0.1（只影响 μ1 情景，不影响 μ_base）", 0.0)
    sens = sensitivities(sp, float(bid), float(mu), flat["A_p_assign"], extra)
    scen = [{"key": k, "label": MU_LABEL.get(k, k), "mu": v, "A_ex": flat[f"A_ex_{k}"], "A_ex_pct": flat[f"A_ex_pct_{k}"],
             "A_ex_ann": flat[f"A_ex_ann_{k}"], "is_base": k == "user"} for k, v in mus_d.items()]
    mean_sd = jd.mean_sd(js) if jd is not None else (float("nan"), float("nan"))
    params = [
        P("S", "标的现价", usd(S, 4), "命令行 --S", eff(sens, "S", "S 越高，call 越接近价内")),
        P("K", "行权价", f"{K:g}", "命令行 --K", eff(sens, "K", "K 越高越价外")),
        P("DTE / T", "日历天数 / 年期", f"{dte} 天 / {T:.6f}", "命令行 --dte；T = DTE/365", "期限越长，权利金与风险都越大"),
        P("N", "到期前交易日数", str(N), N_src, eff(sens, "N")),
        P("n_ex", "被剔除的财报日个数", str(n_ex), "跨财报时缺省 2（d 与 d+1 都在窗口内），可用 --n-ex 改", "—"),
        P("b / a / m", "bid / ask / mid", f"{usd(bid, 2)} / {usd(ask, 2)} / {usd(0.5 * (bid + ask), 3)}", "命令行 --bid --ask",
          eff(sens, "b", "卖价按 bid 计；ask 只影响价差过滤与摩擦项的拆分")),
        *quote_rows(b=float(bid), S=float(S), dte=dte, chain_delta=None, oi=oi, volume=volume, src_chain="命令行 --oi --volume"),
        P("f", "期权费用（美元/股）", usd(core.FEE, 3), "约定 §1", eff(sens, "f")),
        P("c_R1", "被行权后买回股票的成本", usd(core.c_r1(S), 4), "0.005 + 0.0001·S（§1）", eff(sens, "cR1")),
        P("r", "无风险利率（连续复利）", pct(r, 3), "命令行 --r",
          eff(sens, "r", "μ0 = r；手动模式的 μ 是你的输入，不随 r 变，r 升高只让权利金多计利息")),
        P("μ", "你的年化总预期收益（算术）= μ_base", pct(mu), "命令行 --mu（§6：μ 是观点，不估计）", eff(sens, "mu")),
    ]
    if beta is not None:
        params.append(P("β / μ1", "β 与 CAPM 漂移 r + clip(β)·5%", f"{beta:.3f} / {pct(mus_d['mu1'])}", "命令行 --beta",
                        "只作对照情景；g* 以 μ1 为不高估基准（未给 --beta 时 g* 不计算）"))
    params += [
        P("σ", "扩散波动（年化，剔除财报日）", pct(sigma), "命令行 --sigma", eff(sens, "sigma", "σ 越高，call 期望赔付越大")),
        P("V", "扩散方差 σ²(N − n_ex)/252", num(sigma ** 2 * (N - n_ex) / 252, 6), "§3", "—"),
        P("J", "财报跳空", (f"正态 N(0, {js:.4f}²)（41 个 Gauss–Hermite 节点，归一 c_J = {float(jd.c_J(js)):.5f}，sd {mean_sd[1]:.4f}）"
                          if cross else "不跨财报"), "命令行 --jump-sd --earnings-in-window（模式 1 用经验形状，这里用正态近似）",
          (eff(sens, "J") + "；" + eff(sens, "cross")) if cross else "不跨财报时无影响"),
        P("D, t_ex", "窗口内股息", f"{dividend:g} 美元，{ex_days} 天后除息" if dividend is not None else "无",
          "命令行 --dividend --ex-days", eff(sens, "D", "股息降低远期") if "D" in sens else "—"),
        P("tick", "最小变动价位类别", tc, "命令行 --tick-class（缺省 nonpenny：其价位在两类中都合法）", "决定底价、限价的取整"),
        P("δ", "更划算门槛（占 S）", f"{dlt:.5f}（{dl['status']}）", d_src, "δ 越大越难判定\"更划算\""),
        P("张数", "覆盖张数", f"{n_cov} 张" + (f"（{sh:,} 股 × 20%" + ("；要求的 30% 无法检验 §10 条件" if coverage == 0.3 else "") + "）"
                                       if shares is not None else "（未给 --shares，按 1 张）"),
          "命令行 --shares --coverage", "张数只放大金额，不改变每股结论"),
        P("R_stress", "压力涨幅（N 日对数）", num(stress_R) if stress_R is not None else "未提供", "命令行 --stress-R（§12 口径要逐名历史，手动模式由你给）",
          "越大，压力损失越大"),
    ]
    notes = []
    if not (core.DTE_MIN <= dte <= core.DTE_MAX):
        notes.append(f"DTE {dte} 天不在 §7 候选范围 25–70 天；数字照算供参考。")
    if K < S:
        notes.append("价内 call：§12 不卖价内；数字照算供参考。")
    if dividend is not None and core.early_exercise_expected(S, K, bid, float(dividend), True):
        notes.append(f"按当前价，{ex_days:g} 天后除息前可能被提前行权（§11.6）。")
    notes.append("手动模式只有模型 A（模型 B 需要该股票的历史 ξ 样本）；没有闸门、分层与预算。")
    if bnote:
        notes.append(bnote)
    order = {"p_floor": flat["A_p_min"], "p_floor_tick_up": float(core.round_sell_up(flat["A_p_min"], tc)),
             "one_shot": core.one_shot_price(bid, ask, flat["A_p_min"], tc),
             "ladder": core.order_ladder(bid, ask, flat["A_p_min"], tc),
             **order_plan(verdict, volume, manual=True, volume_given=volume is not None),
             "fill_prices": core.fill_prices(bid, ask, tc), "expiry_buyback": core.expiry_buyback(S, K, bid, ask, tc)}
    res = {
        "mode": 2, "title": f"手动：S {S:g}、K {K:g}、{dte} 天 call", "S": float(S), "K": float(K), "dte": dte, "T": T,
        "r": float(r), "bid": float(bid), "ask": float(ask), "mu_base": float(mu), "base_key": "user", "delta": dlt,
        "delta_status": dl["status"], "coverage": coverage, "coverage_used": 0.2, "shares": sh, "n_contracts": n_cov, "tick_class": tc,
        "sigma": float(sigma), "cross": cross, "params": params, "scenarios": scen, "flat": flat,
        "breakeven": {"A_mu_star": flat["A_mu_star"], "A_sigma_star": flat["A_sigma_star"], "A_g_star_1y": flat["A_g_star_1y"],
                      "A_g_star_2m": flat["A_g_star_2m"], "mu1": mu_ref, "g_ref_label": "μ1",
                      "g_none_text": "未给 --beta：没有 μ1，g* 不计算" if beta is None else "—",
                      "A_g_applicable": g_applicable(flat["A_mu_star"], mu_ref)},
        "decomp": {**dA, "text": decomp_text(dA, 0.5 * (bid + ask), r, mu, T, sigma, None, dA["sigma_M"])},
        "risk": {"A_p_assign": flat["A_p_assign"], "A_p_loss": flat["A_p_loss"], "A_cvar5": flat["A_cvar5"],
                 "A_q95": flat["A_q95"], "A_J_contrib": flat["A_J_contrib"], "A_ex_base": flat["A_ex_base"]},
        "filters": {k: flat.get(k) for k in ("spread", "pass_bid", "pass_spread", "pass_oi", "pass_capacity", "pass_all",
                                             "cap_oi", "cap_vol", "cap_batch", "cap", "binding")},
        "pmin": pmin, "p_min_delta": flat["A_p_min_delta"], "bmax": bmax, "stress": stress, "gates": [],
        "verdict": verdict, "sensitivities": {k: {"bump": v[0], "d_ex": v[1]} for k, v in sens.items()},
        "order": order, "notes": notes, "checks": [], "screen": None, "delta_info": dl,
    }
    res["manifest"] = manifest(argv or [], [DELTA_JSON, Path(__file__).resolve(), ROOT / "src" / "cc14" / "model" / "core.py"])
    return res


# ================================================================== 渲染（中文 Markdown）
SIGMA_SHOW = ("P", "F1", "F2", "F3", "F4", "F6", "F7", "IV30ex", "P_lognorm", "P_adjP3", "sens_hi")   # 与筛选 sensitivity.csv 的 σ 变体相同


def md_table(header, rows) -> str:
    esc = lambda x: str(x).replace("|", "\\|").replace("\n", " ")
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(esc(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


def sens_note(shown: list) -> str:
    """只解释表中出现的 sens_hi / sens_lo 行。"""
    ws = {"sens_hi": "最高", "sens_lo": "最低"}
    rows = [a for a in shown if a["method"] in ws]
    if not rows:
        return ""
    names = "、".join(a["method"] for a in rows)
    w = "、".join(ws[a["method"]] for a in rows)
    src = "、".join(f"{a['method']} 取自 {a.get('delta_method') or a['method']}" for a in rows)
    # 与本表比较：只在确实不是本表极值时才写"不是本表各行的最高/最低"（按表中各行的 σ 现场判断）
    sig = [float(a["sigma"]) for a in shown if a.get("sigma") is not None]
    ext = {"sens_hi": max(sig) if sig else None, "sens_lo": min(sig) if sig else None}
    not_ext = [a for a in rows if ext[a["method"]] is not None and a.get("sigma") is not None and
               (a["sigma"] < ext[a["method"]] if a["method"] == "sens_hi" else a["sigma"] > ext[a["method"]])]
    cmp_ = ("；" + "、".join(f"{a['method']} 不是本表各行的{ws[a['method']]}" for a in not_ext)) if not_ext else ""
    return (f"{names} 按定义是候选 σ（σ_P、σ_P×√P3 偏差比、F1、F6、剔除财报 IV30）中的{w}值{cmp_}；"
            f"δ 取其来源口径的值（{src}）。")


def render(res: dict, heading_level: int = 2) -> str:
    H = "#" * heading_level
    L = [f"{H} {res['title']}", ""]
    v = res["verdict"]
    L += [f"**结论：{v['final']}**", ""] + [f"- {x}" for x in v["lines"]]
    for n in res.get("notes", []):
        L.append(f"- 注意：{n}")
    if res.get("screen"):
        s = res["screen"]
        L.append(f"- 筛选对本名的选约（参照，§9.2 在全部候选中排序）：{s['contract'] or '无'}（{s['kind']}）→ {s['model_conclusion']}"
                 + ("；即本合约。" if s["same_contract"] else "；与本合约不同。"))
    L.append("")
    L += [f"{H}# 参数", "", md_table(["记号", "含义", "取值", "来源/怎样得到", "对结论的影响方向"],
                                     [[p["sym"], p["meaning"], p["value"], p["source"], p["effect"]] for p in res["params"]]), ""]
    L.append("影响方向一栏：在模型 A、μ_base 下把该参数小幅扰动后 E[X]（美元/股）的实际变化，正数有利于卖出。")
    L.append("")
    # 情景
    L += [f"{H}# E[X]：卖出相对持股不动的每股期望超额（p = bid，§2、§7）", ""]
    hasB = res["mode"] == 1
    hdr = ["情景", "μ（年化）", "A：美元/股", "A：占 S", "A：年化"] + (["B：美元/股", "B：占 S", "B：年化"] if hasB else [])
    rows = []
    for s in res["scenarios"]:
        rr = [s["label"] + ("（基准）" if s["is_base"] else ""), pct(s["mu"]), usd(s["A_ex"]), pct(s["A_ex_pct"], 3, 1), pct(s["A_ex_ann"], 2, 1)]
        if hasB:
            rr += [usd(s["B_ex"]), pct(s["B_ex_pct"], 3, 1), pct(s["B_ex_ann"], 2, 1)]
        rows.append(rr)
    L += [md_table(hdr, rows), ""]
    L.append(f"模型 A = 扩散 + 财报跳空（闭式，§3）；" + ("模型 B = 以波动预测标准化的经验分布（§4）。" if hasB else "手动模式无模型 B。")
             + f" 金额 × 100 × {res['n_contracts']} 张 = 整笔。")
    L.append("")
    # 盈亏平衡
    b = res["breakeven"]
    L += [f"{H}# 盈亏平衡（§6、§7）", ""]
    rows = [["μ*（使 E[X] = 0 的漂移）", pct(b["A_mu_star"])] + ([pct(b["B_mu_star"])] if hasB else []),
            ["σ*（给定 μ_base，使 E[X] = 0 的扩散波动）", pct(b["A_sigma_star"])] + (["—"] if hasB else []),
            ["g*，H = 1 年（要求的高估幅度）", g_cell(b["A_g_star_1y"], b["A_g_applicable"], b["g_ref_label"], b.get("g_none_text", "—"))]
            + ([g_cell(b["B_g_star_1y"], b["B_g_applicable"], b["g_ref_label"])] if hasB else []),
            ["g*，H = 2 个月", g_cell(b["A_g_star_2m"], b["A_g_applicable"], b["g_ref_label"], b.get("g_none_text", "—"))]
            + ([g_cell(b["B_g_star_2m"], b["B_g_applicable"], b["g_ref_label"])] if hasB else [])]
    L += [md_table(["量", "模型 A"] + (["模型 B"] if hasB else []), rows), ""]
    ref = b["g_ref_label"]
    ok = b["A_g_applicable"]
    if not fin(b["mu1"]):
        g_txt = "未给 --beta，没有 μ1 作\"不高估\"基准，g* 不计算。"
    elif ok:
        g_txt = (f"以 {ref} = {pct(b['mu1'])} 为\"不高估\"的基准，μ* < {ref}，这相当于要求股价高估 "
                 f"{pct(b['A_g_star_1y'])}（1 年回归）或 {pct(b['A_g_star_2m'])}（2 个月回归）。")
    elif ok is False:
        g_txt = f"以 {ref} = {pct(b['mu1'])} 为\"不高估\"的基准，μ* ≥ {ref}，不需要任何高估判断，g* 不适用。"
    else:
        g_txt = "μ* 缺失，g* 无法计算。"
    L.append(f"读法：只要你认为到期前年化收益低于 μ* = {pct(b['A_mu_star'])}（模型 A），卖出就优于持有。" + g_txt)
    if hasB and "past" in b:
        pr_ = b["past"]
        L.append(f"对照：μ4 = {pct(b['mu4'])}；过去 21/42/252 日实际年化对数涨幅 {pct(pr_['21'][1])}、{pct(pr_['42'][1])}、{pct(pr_['252'][1])}。")
    L.append("")
    # 分解
    L += [f"{H}# 精确三项分解（模型 A，μ_base，p = bid，§7）", ""]
    d = res["decomp"]
    L += [md_table(["项", "美元/股"], [["摩擦", usd(d["friction"])], ["波动溢价", usd(d["vol_premium"])],
                                      ["漂移成本（减去）", usd(d["drift_cost"])], ["E[X]", usd(d["ex"])],
                                      ["C(r)：μ = r 下的期望赔付", usd(d["C_r"])], ["C(μ_base)", usd(d["C_base"])],
                                      ["σ_M(K)：模型波动", pct(d["sigma_M"])]]), ""]
    L += [f"- {x}" for x in d["text"]] + [""]
    # 风险
    k = res["risk"]
    L += [f"{H}# 风险（μ_base）", ""]
    rows = [["P(被行权)", pct(k["A_p_assign"])] + ([pct(k["B_p_assign"])] if hasB else []),
            ["P(X < 0)：卖出跑输持有的概率", pct(k["A_p_loss"])] + ([pct(k["B_p_loss"])] if hasB else []),
            ["CVaR5：最差 5% 情形的平均 X（美元/股）", usd(k["A_cvar5"])] + ([usd(k["B_cvar5"])] if hasB else []),
            ["S_T 的 95% 分位", usd(k["A_q95"], 2)] + ([usd(k["B_q95"], 2)] if hasB else []),
            ["财报跳空对 E[X] 的贡献（美元/股）", usd(k["A_J_contrib"])] + (["—"] if hasB else [])]
    if "A_ex_base_open" in k:
        rows.append(["E[X]，被行权后次日开盘买回（R1-open）", usd(k["A_ex_base_open"])] + (["—"] if hasB else []))
    L += [md_table(["量", "模型 A"] + (["模型 B"] if hasB else []), rows), ""]
    # 过滤
    f = res["filters"]
    L += [f"{H}# 过滤与容量（§9.1、§7）", ""]
    rows = [["bid ≥ 0.05", "通过" if f.get("pass_bid") else "未过"],
            ["价差 (a − b)/m ≤ 15%", f"{pct(f.get('spread'))}，{'通过' if f.get('pass_spread') else '未过'}"]]
    if f.get("pass_oi") is not None:
        rows += [["OI > 0", "通过" if f["pass_oi"] else "未过"],
                 ["容量 ≥ 张数", f"容量 {f['cap']} 张（OI/5 {f.get('cap_oi', '—')}、3×成交量 {f.get('cap_vol', '—')}、5 日分批 "
                                f"{f.get('cap_batch', '—')}；约束项 {f.get('binding', '—')}），{'通过' if f['pass_capacity'] else '未过'}"]]
    else:
        rows.append(["OI、容量", "未提供 --oi --volume，未检验"])
    L += [md_table(["过滤", "结果"], rows), ""]
    # 底价表
    L += [f"{H}# 底价表 p_min(S')（§7：σ、J、μ_base 固定用决策日值；下单按实时 S 查表并向上取整）", ""]
    L += [md_table(["S'/S", "S'", "p_min", "向上取整", "Δ_M = ∂p_min/∂S"],
                   [[f"{x['S_mult']:.2f}", usd(x["S_prime"], 2), usd(x["p_min"]), usd(x["p_min_tick_up"], 2), num(x["delta_M"])]
                    for x in res["pmin"]]), ""]
    o = res["order"]
    lad = "；".join(f"{a} {p_:.2f}" for a, p_ in o["ladder"])
    L.append(f"下单参考（§11.7）：底价 p_floor = {usd(o['p_floor'])} → 向上取整 {o['p_floor_tick_up']:.2f}；"
             f"无法盘中值守时一次挂 {o['one_shot']:.2f}；手动改价 {lad}"
             + f"；{o['plan_text']}。")
    L.append("")
    # 阈值表
    bm = res["bmax"]
    if bm is not None:
        L += [f"{H}# 持仓管理阈值表 B_max（§11.2，美元/股；ask ≤ B_max 就买回，空格 = 不买回）", ""]
        hdr = ["S/S_entry"] + [f"剩 {c} 日" + (f"（{d_}）" if bm["col_dates"] else f"（约 {t} 天）")
                               for c, d_, t in zip(bm["cols_remaining_sessions"], bm["col_dates"] or [None] * len(bm["cols_remaining_sessions"]),
                                                   bm["col_tau_days"])]
        rows = []
        for i, m in enumerate(bm["rows"]):
            rows.append([f"{m:.2f}"] + [("" if not fin(x) else f"{x:.2f}") for x in bm["table"][i]])
        L += [md_table(hdr, rows), ""]
        L.append(f"回差 h = {bm['h_hysteresis']:.2f}（max(2 个最小变动价位, 0.25 × 入场价差)）；参数入场冻结（§11.1）。")
        L.append("")
    # 压力
    st = res["stress"]
    L += [f"{H}# 压力（§12）", ""]
    if fin(st.get("loss_per_contract")):
        rows = [["压力涨幅 R_stress（N 日对数）", num(st["R_stress"]) + (f"（{st['R_source']}）" if "R_source" in st else "")],
                ["压力情景股价", usd(st["stress_price"], 2)],
                ["每张压力损失（美元）", usd(st["loss_per_contract"], 0)],
                [f"{st['n_contracts']} 张压力损失", f"{usd(st['loss_usd'], 0)} 美元"
                 + (f"（{num(st['loss_bp'], 2)} bp 的 13F 总市值）" if "loss_bp" in st else "")]]
        if fin(st.get("budget_usd")):
            rows += [[f"本名预算（D11 = {st['d11_bp']:g} bp）", f"{usd(st['budget_usd'], 0)} 美元（{num(st['budget_bp'], 2)} bp）"],
                     ["占预算", pct(st["share_of_budget"], 1)],
                     ["预算内最多张数", str(st["n_max_in_budget"])],
                     ["按本张数卖所需 D11", f"{num(st['d11_required_n'], 1)} bp"]]
        elif "tier" in st:
            rows.append(["本名预算", f"{st['tier']} 层不分配预算（§12 只分配到 A、B 层）"])
        L += [md_table(["量", "值"], rows), ""]
    else:
        L += ["未提供压力涨幅（--stress-R），不计算。", ""]
    # 闸门
    if res["gates"]:
        L += [f"{H}# 执行闸门（§9.0，{rel(FACTS / 'gates.csv')}）", ""]
        L += [md_table(["闸门", "内容", "状态", "阻止执行", "确认人"],
                       [[g["gate"], g["desc"], g["status"], "是" if g["blocks_execution"] else "否", g["confirm_by"]]
                        for g in res["gates"] if g["status"] != "not_applicable"]), ""]
    # σ 备选
    if res.get("sigma_alts"):
        L += [f"{H}# σ 口径敏感性（模型 A，E[X|μ_base]）", ""]
        shown = [a for a in res["sigma_alts"] if a["used"] or a["method"] in SIGMA_SHOW]
        L += [md_table(["口径", "σ", "E[X] 美元/股", "占 S", "δ", "δ 来源", "更划算（E[X]/S > δ）"],
                       [[a["method"] + ("（本次）" if a["used"] else ""), pct(a["sigma"]), usd(a["ex_base_A"]),
                         pct(a["ex_pct_A"], 3, 1), pct(a["delta"], 3), a["delta_label"], "是" if a["favorable_A"] else "否"]
                        for a in shown]), ""]
        n_fb = sum(not a["delta_calibrated"] for a in shown)
        L.append(f"δ 来源：§13 按 σ 口径分别校准 δ（{rel(DELTA_JSON)}）；本表 {len(shown)} 行中 {len(shown) - n_fb} 行用该口径自己的校准值，"
                 f"{n_fb} 行该口径未校准、沿用决策 δ，这些行的\"更划算\"只是参照，不是该口径下校准过的判断。"
                 + sens_note(shown))
        L.append("")
    if res.get("checks"):
        bad = [c for c in res["checks"] if not c["ok"]]
        L.append("数据核对：" + ("全部一致（" + "、".join(c["check"] for c in res["checks"]) + "）。" if not bad else
                              "不一致：" + "；".join(f"{c['check']}（计算 {c['calc']}，文件 {c['file']}）" for c in bad)))
        L.append("")
    return "\n".join(L)


# ================================================================== CLI
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CalcError(message)


def build_parser() -> argparse.ArgumentParser:
    ap = _Parser(prog="calc.py", description="cc14 备兑 call 计算器（规格 MODEL_SPEC v0.3）。模式 1：--ticker；模式 2：--S。")
    g1 = ap.add_argument_group("模式 1（cc14 输入）")
    g1.add_argument("--ticker")
    g1.add_argument("--expiry")
    g1.add_argument("--strike", type=float)
    g1.add_argument("--asof")
    g1.add_argument("--sigma-method", default="P")
    g1.add_argument("--d11", type=float, default=core.D11_DEFAULT_BP)
    g2 = ap.add_argument_group("模式 2（手动）")
    g2.add_argument("--S", type=float)
    g2.add_argument("--K", type=float)
    g2.add_argument("--dte", type=float)
    g2.add_argument("--N", type=float)
    g2.add_argument("--sigma", type=float)
    g2.add_argument("--r", type=float)
    g2.add_argument("--beta", type=float)
    g2.add_argument("--jump-sd", type=float)
    g2.add_argument("--earnings-in-window", action="store_true")
    g2.add_argument("--n-ex", type=float)
    g2.add_argument("--earn-days", type=float)
    g2.add_argument("--dividend", type=float)
    g2.add_argument("--ex-days", type=float)
    g2.add_argument("--tick-class", default="nonpenny")
    g2.add_argument("--oi", type=float)
    g2.add_argument("--volume", type=float)
    g2.add_argument("--stress-R", type=float)
    g2.add_argument("--delta", type=float)
    gc = ap.add_argument_group("共用")
    gc.add_argument("--bid", type=float)
    gc.add_argument("--ask", type=float)
    gc.add_argument("--mu", type=float, help="模式 1：附加的漂移观点；模式 2：μ_base（必填）")
    gc.add_argument("--coverage", type=float, default=0.2)
    gc.add_argument("--shares", type=float)
    gc.add_argument("--json", dest="json_path")
    gc.add_argument("--examples", action="store_true", help="生成 research/cc14/calc/ 的示例与运行清单")
    return ap


MODE1_ONLY = ("ticker", "expiry", "strike", "asof")
MODE2_ONLY = ("S", "K", "dte", "N", "sigma", "r", "beta", "jump_sd", "n_ex", "earn_days", "dividend", "ex_days",
              "oi", "volume", "stress_R", "delta")


def run(argv) -> dict:
    """解析参数并计算；参数错误抛 CalcError。"""
    a = build_parser().parse_args(argv)
    if a.examples:
        raise CalcError("--examples 不与其他参数同用")
    # 所有数值参数先挡 inf/nan（argparse 的 float() 接受 "inf"、"nan"）：后面的 int()、比较对它们都不可靠
    bad = [f"--{k.replace('_', '-')} {v}" for k, v in vars(a).items()
           if isinstance(v, float) and not math.isfinite(v)]
    if bad:
        raise CalcError(f"数值参数须为有限数：{'、'.join(bad)}")
    m1 = any(getattr(a, k) is not None for k in MODE1_ONLY)
    m2 = any(getattr(a, k) is not None for k in MODE2_ONLY) or a.earnings_in_window
    if m1 and m2:
        raise CalcError("模式 1（--ticker …）与模式 2（--S …）的参数不能混用")
    if not m1 and not m2:
        raise CalcError("请给 --ticker --expiry --strike（模式 1），或 --S --K --dte --bid --ask --sigma --mu --r（模式 2）")
    if m1:
        miss = [f"--{k}" for k in ("ticker", "expiry", "strike") if getattr(a, k) is None]
        if miss:
            raise CalcError(f"模式 1 缺少必填参数：{' '.join(miss)}")
        if a.tick_class != "nonpenny":
            raise CalcError("--tick-class 只用于模式 2；模式 1 从 research/cc14/facts/tick_classes.csv 读取")
        return compute_mode1(a.ticker, a.expiry, a.strike, asof=a.asof, bid=a.bid, ask=a.ask, mu_user=a.mu,
                             sigma_method=a.sigma_method, coverage=a.coverage, shares=a.shares, d11=a.d11, argv=argv)
    if a.sigma_method != "P" or a.d11 != core.D11_DEFAULT_BP:
        raise CalcError("--sigma-method、--d11 只用于模式 1")
    return compute_mode2(S=a.S, K=a.K, dte=a.dte, bid=a.bid, ask=a.ask, sigma=a.sigma, mu=a.mu, r=a.r, N=a.N,
                         beta=a.beta, jump_sd=a.jump_sd, earnings_in_window=a.earnings_in_window, n_ex=a.n_ex,
                         earn_days=a.earn_days, dividend=a.dividend, ex_days=a.ex_days, tick_class=a.tick_class,
                         oi=a.oi, volume=a.volume, shares=a.shares, coverage=a.coverage, stress_R=a.stress_R,
                         delta=a.delta, argv=argv)


def write_json(res: dict, path) -> Path:
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    p.parent.mkdir(parents=True, exist_ok=True)
    out = {k: v for k, v in res.items()}
    write_atomic(p, json.dumps(jsonable(out), ensure_ascii=False, indent=1))
    return p


def write_atomic(p: Path, text: str) -> None:
    """先写同目录临时文件再 os.replace：中途失败不留半截文件。"""
    tmp = p.with_name(f".{p.name}.tmp{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()


# ================================================================== 示例（CALC_EXAMPLES.md）
def plain_reading(res: dict) -> list:
    """由结果生成的白话解读（全部数字取自 res；已有研究结论只引用出处，不写数字）。"""
    S = res["S"]
    fl, b, k, v = res["flat"], res["breakeven"], res["risk"], res["verdict"]
    n_cov, n = res["n_contracts"], v["n_allowed"]
    dte = res["dte"]
    exA = fl["A_ex_base"]
    out = []
    s1 = f"按基准漂移 μ_base = {pct(res['mu_base'])}，每卖一股 call，期望比持股不动多 {exA:+.4f} 美元（占股价 {pct(exA / S, 3)}，年化 {pct(fl['A_ex_ann_base'], 2, 1)}）。"
    if res["mode"] == 1:
        s1 += f"模型 B 给 {fl['B_ex_base']:+.4f} 美元/股，{'同向' if (fl['B_ex_base'] > 0) == (exA > 0) else '方向相反'}。"
    if n > 0 and v["model"].startswith(("卖", "限额", "容量")):
        tot = exA * 100 * n
        cov_txt = f"，覆盖 {n * 100 / res['shares']:.1%}" if res.get("shares") else ""
        # 手动模式没有分层与压力预算（张数只受容量约束），不能说"压力允许"
        lim = ("按压力与容量允许的" if res["mode"] == 1 else
               ("按容量允许的" if res["filters"].get("cap") is not None else "按"))
        s1 += (f"{lim} {n} 张{cov_txt}，合计期望 {tot:+,.0f} 美元"
               f"（年化约 {float(core.usd_to_bp(tot)) * 365.0 / dte:+.2f} bp 的 13F 总市值）。")
    out.append(s1)
    yb = fl["ann_bid_yield"]
    out.append(f"权利金本身：年化 bid 收益率 b/S·365/DTE = {pct(yb)}，是 §9.2 用户规则在\"更划算\"合约之间排序的依据；"
               f"它只算收进来的钱，不扣被行权后少赚的上涨，所以{'高于' if yb * 100 > fl['A_ex_ann_base'] else '不高于'}"
               f"期望超额的年化 {pct(fl['A_ex_ann_base'], 2, 1)}。判断卖不卖看后者，选哪张合约才看前者。")
    d = res["decomp"]
    out.append(f"钱从哪来、到哪去：波动溢价 {d['vol_premium']:+.4f}、摩擦 {d['friction']:+.4f}、漂移成本 {d['drift_cost']:+.4f}（美元/股）。"
               + ("市场价格高于模型的公允赔付，卖方拿到了保险费；" if d["vol_premium"] > 0 else "市场价格低于模型的公允赔付，卖方在补贴买方；")
               + ("扣掉摩擦和漂移成本后仍为正。" if exA > 0 else "扣掉摩擦和漂移成本后为负。"))
    mb, ms = res["mu_base"], b["A_mu_star"]
    s3 = f"改变结论需要的观点：μ* = {pct(ms)}，比 μ_base {'高' if ms > mb else '低'} {abs(ms - mb) * 100:.2f} 个百分点。"
    if b.get("A_g_applicable"):
        s3 += (f"μ* 低于不高估基准 {b['g_ref_label']} = {pct(b['mu1'])}：只有认为到期前年化收益低于 {pct(ms)}"
               f"（相当于高估 {pct(b['A_g_star_1y'])}，按 1 年回归）才值得卖。")
    elif b.get("A_g_applicable") is False:
        s3 += (f"μ* 不低于不高估基准 {b['g_ref_label']} = {pct(b['mu1'])}，g* 不适用：不需要认为股价高估，"
               f"只要到期前年化收益低于 μ*，卖出就不吃亏。")
    if res["mode"] == 1 and fin(b.get("mu4")):
        e4 = fl["A_ex_mu4"]
        s3 += (f"但若过去 252 日的势头延续（μ4 = {pct(b['mu4'])}，{'高于' if b['mu4'] > ms else '低于'} μ*），"
               f"E[X|μ4] = {e4:+.4f} 美元/股，卖出{'跑输' if e4 < 0 else '仍跑赢'}持有；过去 21 日的实际年化对数涨幅为 {pct(b['past']['21'][1])}。")
    out.append(s3)
    s4 = f"风险：被行权概率 {pct(k['A_p_assign'])}，跑输持有的概率 {pct(k['A_p_loss'])}，最差 5% 情形平均每股 {k['A_cvar5']:+.2f} 美元。"
    st = res["stress"]
    if fin(st.get("loss_per_contract")):
        L = st["loss_per_contract"]
        s4 += f"压力情景（股价涨到 {usd(st['stress_price'], 2)}）下每张亏 {usd(L, 0)} 美元"
        if fin(st.get("budget_usd")):
            s4 += f"：{n_cov} 张（{res['coverage_used']:.0%} 覆盖）是本名预算 {usd(st['budget_usd'], 0)} 美元的 {pct(L * n_cov / st['budget_usd'], 0)}"
            s4 += f"，{n} 张是 {pct(L * n / st['budget_usd'], 0)}。" if n != n_cov else "。"
        else:
            s4 += f"，{n_cov} 张合计 {usd(L * n_cov, 0)} 美元。"
    out.append(s4)
    ctx = []
    if res.get("cross"):
        ctx.append("本合约跨财报：已有研究（MODEL_SPEC §0）中跨财报的 call 相对股票限价单全部为负，模型里财报跳空对 E[X] 的贡献为 "
                   f"{k['A_J_contrib']:+.4f} 美元/股")
    if res.get("ticker") == "INTC":
        ctx.append("INTC：已有 B-2 预注册检验未通过，STRATEGY_OPTION_SELLING 规定 INTC 减仓一律用股票订单（MODEL_SPEC §0）")
    if res.get("screen") and res["screen"].get("backtest_evidence"):
        ctx.append(f"本名回测证据等级：{res['screen']['backtest_evidence']}（research/cc14/screen/decisions.csv）")
    if ctx:
        out.append("背景：" + "；".join(ctx) + "。")
    out.append(f"对卖 / 不卖的含义：{v['final']}。")
    return out


def screen_unfinished() -> list:
    """筛选先写全部输出、最后写 run_manifest.json。计算器读的筛选文件若比该清单新（或清单不存在），
    说明筛选正在运行或中途退出，此时生成的示例会记下一份随即被改写的输入。返回这些文件的相对路径。"""
    man = SCREEN / "run_manifest.json"
    fs = [SCREEN / "inputs.csv", SCREEN / "decisions.csv", SCREEN / "split_plan.csv"]
    if not man.exists():
        return [rel(man) + "（不存在）"]
    t = man.stat().st_mtime
    return [rel(f) for f in fs if f.exists() and f.stat().st_mtime > t]


def _hashes(files) -> dict:
    return {rel(Path(f)): (sha256(Path(f)) if Path(f).exists() else None) for f in files}


def examples(argv=None) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = datetime.now(timezone.utc)
    busy = screen_unfinished()
    if busy:
        raise CalcError("筛选输出比其运行清单新，筛选可能仍在运行或中途退出：" + "、".join(busy) + "。等筛选结束后再生成示例")
    h0 = _hashes(input_files() + list(common.CHAIN_PATHS.values()))
    dd = screen_decisions()
    if dd is None:
        raise CalcError(f"{rel(SCREEN / 'decisions.csv')} 不存在：先运行筛选")
    a_rows = dd[(dd.row_type == "name") & (dd.tier == "A") & dd.contract.notna()].sort_values("bp_13f", ascending=False)
    runs, parts, pending = [], [], []
    for z in a_rows.itertuples():
        exp_, kk = z.contract.split(" K")
        args = ["--ticker", z.ticker, "--expiry", exp_, "--strike", kk]
        res = run(args)
        jp = OUT / f"example_{z.ticker}.json"
        pending.append((res, jp))       # 全部算完、输入核对无误后才写（任何一步失败都不改动已有示例）
        runs.append({"name": z.ticker, "argv": args, "json": rel(jp), "screen_contract_kind": z.contract_kind,
                     "verdict": res["verdict"]["final"]})
        parts.append((z.ticker, args, res, z.contract_kind))
    # 手动示例：用第一只 A 层示例的数字（S、K、DTE、N、报价、σ、μ_base、r、跳空 sd、n_ex、股息）在模式 2 重算，
    # 显示"经验跳空形状 → 正态近似"与"只有模型 A"的差别。
    ref = parts[0][2]
    fl = ref["flat"]
    margs = ["--S", repr(ref["S"]), "--K", repr(ref["K"]), "--dte", str(ref["dte"]), "--N", str(fl["N"]),
             "--bid", repr(ref["bid"]), "--ask", repr(ref["ask"]), "--sigma", repr(ref["sigma"]),
             "--mu", repr(ref["mu_base"]), "--r", repr(ref["r"]), "--tick-class", ref["tick_class"],
             "--oi", repr(fl["open_interest"]), "--volume", repr(fl["volume"]),
             "--shares", str(ref["shares"]), "--stress-R", repr(ref["stress"]["R_stress"]),
             "--beta", repr(beta_info(ref["ticker"])["beta_raw"])]
    jd, js, cross, n_ex = jumps.jump_dist_for(ref["ticker"], common.ASOF, pd.Timestamp(fl["expiry"]))
    if cross:
        sd = float(jd.mean_sd(js)[1])
        ne = jumps.next_event(ref["ticker"], common.ASOF)
        margs += ["--jump-sd", repr(sd), "--earnings-in-window", "--n-ex", str(n_ex),
                  "--earn-days", str(int((ne["d"] - common.ASOF).days))]
    dv = common.dividends_between(ref["ticker"], common.ASOF, pd.Timestamp(fl["expiry"]))
    if len(dv):
        margs += ["--dividend", repr(float(dv.amount.iloc[0])), "--ex-days", str(int((dv.ex_date.iloc[0] - common.ASOF).days))]
    mres = run(margs)
    pending.append((mres, OUT / "example_manual.json"))
    runs.append({"name": "manual", "argv": margs, "json": rel(OUT / "example_manual.json"), "verdict": mres["verdict"]["final"]})

    # ---- 文档
    L = ["# cc14 期权计算器 · 示例", "",
         f"生成：`python3 -W ignore src/cc14/calc.py --examples`（{t0.isoformat(timespec='seconds')}）。规格：`research/cc14/MODEL_SPEC.md` v0.3。"
         f"本文件的每个数字和解读文字都由 `src/cc14/calc.py` 从 cc14 数据现场计算，完整结果见同目录 `example_*.json`，运行清单见 `run_manifest.json`。",
         "",
         f"**研究性质**：一次性、单日（{common.ASOF.date()} 收盘）报价的模型计算，不下单。下单报价须取自 IB 界面（闸门 G5）。",
         "",
         "## 用法", "",
         "```",
         "# 模式 1：cc14 十四只之一，数据全部从 cc14 输入读取",
         "python3 -W ignore src/cc14/calc.py " + " ".join(parts[0][1]),
         "#   可选：--bid B --ask A（覆盖报价） --mu X（附加漂移观点） --sigma-method F1 --coverage 0.3 --shares N --d11 BP --json out.json",
         "# 模式 2：任意股票，手动输入（只有模型 A）",
         "python3 -W ignore src/cc14/calc.py --S 100 --K 110 --dte 35 --bid 1.2 --ask 1.3 --sigma 0.5 --mu 0.10 --r 0.04",
         "#   可选：--N --beta --jump-sd X --earnings-in-window [--n-ex --earn-days] --dividend D --ex-days n",
         "#         --tick-class penny --oi --volume --shares --coverage --stress-R R --delta δ --json out.json",
         "```", "",
         f"σ 口径可选：{', '.join(sigma_methods())}（P = §8 选定方法 {vol_selection()['sigma_p_method']}）。", ""]
    L += ["## 示例一览", "", md_table(["示例", "合约", "筛选中的身份", "结论"],
                                     [[p[0], p[2]["contract"], p[3], p[2]["verdict"]["final"]] for p in parts]
                                     + [["手动", mres["title"], "—", mres["verdict"]["final"]]]), ""]
    for tk, args, res, kind in parts:
        L += [f"## {tk}：{res['contract']}（筛选：{kind}）", "", "```", "python3 -W ignore src/cc14/calc.py " + " ".join(args), "```", ""]
        L += [render(res, heading_level=3), ""]
        L += ["### 白话解读", ""] + [f"{i}. {x}" for i, x in enumerate(plain_reading(res), 1)] + [""]
    L += [f"## 手动模式示例：把 {ref['ticker']} 的数字手工输入", "", "```", "python3 -W ignore src/cc14/calc.py " + " ".join(margs), "```", ""]
    L += [render(mres, heading_level=3), ""]
    dA = mres["flat"]["A_ex_base"] - fl["A_ex_base"]
    L += ["### 白话解读", ""] + [f"{i}. {x}" for i, x in enumerate(plain_reading(mres), 1)]
    L += [f"{len(plain_reading(mres)) + 1}. 与模式 1 的差别：输入相同，只是财报跳空由经验形状换成同一标准差的正态分布"
          f"{'（本合约跨财报）' if cross else '（本合约不跨财报，两者应一致）'}，模型 A 的 E[X] 相差 {dA:+.6f} 美元/股"
          f"（模式 1 {fl['A_ex_base']:+.4f}，模式 2 {mres['flat']['A_ex_base']:+.4f}）；μ* 相差 "
          f"{(mres['flat']['A_mu_star'] - fl['A_mu_star']) * 100:+.2f} 个百分点。手动模式也没有模型 B、闸门与分层；"
          f"压力只按 --stress-R 算损失，张数只受容量约束。", ""]
    L += ["## 口径与规格取舍", "",
          "- 计算器只评估一张合约；每只每期选哪一张（§9.2 排序、压力降张数、§11.7 拆分）由筛选 `src/cc14/screen/screen.py` 负责，"
          "模式 1 在结论下列出筛选对该名字的选约作参照。",
          "- 模式 1 的分层与 A、B 层市值合计取自 `research/cc14/screen/inputs.csv`（分层的 < 1 bp 权利金规则需要对十四只全部定价）；"
          "给 `--shares` 时按该股数重算持仓 bp 与预算，并用本合约检验 < 1 bp 规则。",
          "- δ 取 `research/cc14/backtest/calibration/delta.json` 的 `delta_for_decisions`；换 σ 口径时按该口径自己的校准 δ 判定，"
          "该口径没有校准时沿用决策 δ。σ 敏感性表逐行写明\"δ 来源\"（已校准，或\"未校准，沿用决策 δ\"）；表中的 sens_hi（以及用 --sigma-method sens_lo 时的 sens_lo）用其来源口径的 δ。",
          "- 模型 B 与压力涨幅 R_pool 的 σ 取 `sigma_current.csv` 的 `sigma_P_pure_<h>`（§8：一律用最佳纯价格方法，σ_P 改用 F7 时两者才不同）。",
          "- g*（要求的高估幅度，§6.4）只在 μ* < μ1 时给出；μ* ≥ μ1 时写\"不适用：μ* ≥ μ1，不需要高估也划算\"。",
          "- `--asof`、`--expiry` 只接受 YYYY-MM-DD；两种模式的 `--mu` 都须 |μ| ≤ 5（年化小数）。参数错误一律以退出码 2 结束。",
          "- \"对结论的影响方向\"是数值扰动（模型 A，μ_base），不是解析偏导；扰动幅度写在该栏里。",
          "- 手动模式：跨财报时跳空为正态（Gauss–Hermite 41 节点），n_ex 缺省 2；未给 `--N` 时 N = round(DTE × 252/365)；"
          "阈值表按 k/N × DTE 折算日历日，跨财报时须给 `--earn-days` 才输出；g* 以 `--beta` 给出的 μ1 为不高估基准，未给 `--beta` 时不计算 g*。",
          "- 普通 CLI 调用只打印；加 `--json` 时运行清单（输入 sha256、参数、时间）写在 JSON 的 `manifest` 字段；`--examples` 另写 `run_manifest.json`。", ""]
    h1 = _hashes(list(h0))
    moved = [f for f in h0 if h0[f] != h1[f]]
    if moved or screen_unfinished():
        raise CalcError("生成示例期间输入被改写：" + "、".join(moved or screen_unfinished())
                        + "。上游可能仍在运行；等它结束后重跑 --examples（本次未写任何 example_*.json、CALC_EXAMPLES.md 与 run_manifest.json）")
    # 先把全部文本序列化（jsonable 出错也在写盘之前），再逐个原子写；运行清单最后写，只登记本次写出的文件
    texts = [(jp, json.dumps(jsonable(dict(r)), ensure_ascii=False, indent=1)) for r, jp in pending]
    texts.append((OUT / "CALC_EXAMPLES.md", "\n".join(L)))
    for fp, tx in texts:
        write_atomic(fp, tx)
    man = manifest(argv or ["--examples"], input_files() + [common.CHAIN_PATHS[p[0]] for p in parts])
    man.update({"started_utc": t0.isoformat(timespec="seconds"), "runs": runs,
                "outputs": {rel(fp): sha256(fp) for fp, _ in texts},
                "parameters": {"asof": str(common.ASOF.date()), "d11_bp": core.D11_DEFAULT_BP, "coverage": 0.2,
                               "sigma_method": "P", "delta": delta_info()["delta"], "delta_status": delta_info()["status"]}})
    write_atomic(OUT / "run_manifest.json", json.dumps(jsonable(man), ensure_ascii=False, indent=1))
    return man


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if "--examples" in argv:
            if len(argv) != 1:
                raise CalcError("--examples 不与其他参数同用")
            man = examples(argv)
            print(f"已写 {rel(OUT / 'CALC_EXAMPLES.md')}、{len(man['runs'])} 个 example_*.json、{rel(OUT / 'run_manifest.json')}")
            return 0
        res = run(argv)
        print(render(res))
        jp = build_parser().parse_args(argv).json_path
        if jp:
            print(f"\n已写 JSON：{write_json(res, jp)}")
        return 0
    except CalcError as e:
        print(f"参数错误：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
