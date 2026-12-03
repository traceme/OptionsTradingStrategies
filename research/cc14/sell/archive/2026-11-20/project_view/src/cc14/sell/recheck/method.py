"""cc14-sell 复核：ENTG、FORM 估值判定的方法检讨（SPEC §2 的综合规则逐项检讨，规则变体统一用于 18 只）。

问题：research/cc14/sell/valuation/ 把 ENTG、FORM 判为“合理”，两者都靠近阈值；用户认为两者也偏贵。
本脚本不改原判定，只回答：规则的每一个可辩护的读法或改法下，ENTG、FORM（以及其余 16 只，同一改法）判成什么。

内容
  (1) V1：SPEC 字面对 EV/Sales 与 P/E 的合成方式；“两项都满足”“任一项满足”“只看 EV/Sales”“两项平均”各给什么。
  (2) V2：29 只回归的信息量（调整 R²、自助法判定稳定性、与“只和平均水平比”的差）；只用增速、EV/EBITDA、
      同行业组（yfinance industry，含新抓的半导体设备与材料同业）的版本。
  (3) V3：β 截到 2.0 的作用；未截断、yfinance β、Blume 调整 β 下的 g* 与一致预期 DCF 价。
  (4) V4 平均与中位目标价；V5 的 1.40 阈值（FORM 1.374）。
  (5) 用户 09-28 的口径：现价相对基准合理价 ±15%，用每一种可得的合理价估计。
  变体表：单项改法与全因子组合，18 只全部给出综合结论。

输入（只读）
  research/cc14/sell/valuation/{lenses,composite,reverse_dcf,peer_regression}.csv   原判定的数值
  data/cc14/valuation/snapshot.csv、fundamentals_long.csv                          10-02 时点基本面（经 valuation.py 加载）
  data/cc14/valuation/raw/yf/<UTC>/                                                 29 只的 yfinance 存档（industry、beta、目标价）
  data/cc14/valuation/recheck/raw/method/yf/<UTC>/                                  本脚本新抓的同业（--fetch）
产出（research/cc14/sell/recheck/method/）
  REPORT.md、variants_verdicts.csv、variants_catalog.csv、factorial.csv、factorial_summary.csv、v1_readings.csv、
  v2_info.csv、v2_bootstrap.csv、v2_variants.csv、v2_ebitda_regression.csv、v2_ebitda_sweep.csv、group_peers.csv、
  v3_beta.csv、v4_v5.csv、fair_values.csv、user_band.csv、user_band_mix.csv、fair_value_families.csv、
  lens_base_rates.csv、run_manifest.json

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/method.py [--fetch]
  --fetch：抓取同业 yfinance 数据到新的存档目录（已有完整存档时不再抓）。不带参数：只用已有存档。
研究用途，不下单。
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import valuation as V  # noqa: E402
from cc14.sell import fundamentals as F  # noqa: E402

ASOF = V.ASOF
ASOF_D, ASOF_S = V.ASOF_D, V.ASOF_S
TARGETS = list(V.TARGETS)
POOL = list(V.POOL)
FOCUS = ["ENTG", "FORM"]
VALDIR = ROOT / "research" / "cc14" / "sell" / "valuation"
OUT = ROOT / "research" / "cc14" / "sell" / "recheck" / "method"
RAW = ROOT / "data" / "cc14" / "valuation" / "recheck" / "raw" / "method"
RAW_YF = RAW / "yf"
POOL_YF = ROOT / "data" / "cc14" / "valuation" / "raw" / "yf"

# 同业候选：美国上市、业务为半导体设备或材料的公司（事先列出；纳入与否由下面的客观条件决定，不看估值）
EXTRA_CANDIDATES = ["TER", "ONTO", "NVMI", "CAMT", "MKSI", "AEIS", "UCTT", "ICHR", "ACMR", "COHU", "PLAB", "KLIC",
                    "VECO", "AEHR", "ACLS", "AMKR", "ASML", "AMBA"]
YF_ITEMS = ["info", "revenue_estimate", "earnings_estimate", "analyst_price_targets", "history"]
GROUP_RULE = {"industry_field": "industry", "currency": "USD", "min_mktcap": 1e9, "min_group_n": 5}

P = {
    "band": 0.15,                 # 用户 09-28：现价相对基准合理价 ±15%
    "boot_reps": 2000, "boot_seed": 20261002,
    "blume_w": (0.67, 0.33),      # Blume 调整：0.67 × 原始 β + 0.33
    "v5_alt": [1.35, 1.30],
    "v2_thr": 0.30,
    "ebitda_min_margin": 0.10,    # 旧稳健性版本（AXTI、BE 仍在样本内），保留作对照
    "ebitda_margin_main": 0.15,   # EV/EBITDA 版的样本：EBITDA 利润率 ≥ 15%（去掉 EBITDA 接近 0、倍数被分母放大的名字）
    "ebitda_margin_sweep": [0.10, 0.12, 0.15, 0.20],
}
EXP, NEU, CHP, NA = V.EXP, V.NEU, V.CHP, V.NA
OVER, FAIR, UNDER = "高估", "合理", "低估"


# ================================================================== 小工具
def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def fin(x) -> bool:
    try:
        return bool(np.isfinite(float(x)))
    except (TypeError, ValueError):
        return False


def band(over: float) -> str:
    """用户口径：over = 现价 ÷ 合理价 − 1；≥ +15% 高估，≤ −15% 低估。"""
    if not fin(over):
        return NA
    if over >= P["band"]:
        return OVER
    if over <= -P["band"]:
        return UNDER
    return FAIR


# ================================================================== 抓取（--fetch）
def yf_dir(base: Path, complete_only: bool = True) -> Path | None:
    if not base.exists():
        return None
    for d in sorted([p for p in base.iterdir() if p.is_dir()], reverse=True):
        m = d / "_manifest.json"
        if m.exists():
            man = json.loads(m.read_text(encoding="utf-8"))
            if (man.get("asof", str(ASOF.date())) == str(ASOF.date()) and F.SD.stamp_ok(d.name)
                    and (man.get("complete") or not complete_only)):
                return d
    return None


def fetch_extras(tickers=EXTRA_CANDIDATES) -> Path:
    import yfinance as yf
    done = yf_dir(RAW_YF, True)
    if done is not None:
        print(f"[yf] 已有完整存档 {rel(done)}，不再抓")
        return done
    d = yf_dir(RAW_YF, False)
    if d is not None:
        man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    else:
        d = RAW_YF / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        d.mkdir(parents=True, exist_ok=False)
        man = {"schema": "cc14-sell-recheck-method-yf/1", "source": "Yahoo Finance 非官方接口，经 yfinance 库",
               "yfinance_version": yf.__version__, "http_client_note": V.YF_NOTE,
               "purpose": "ENTG、FORM 的同行业组（半导体设备与材料）同业；候选名单事先列出，纳入条件见 GROUP_RULE",
               "candidates": list(tickers), "group_rule": GROUP_RULE, "started_at_utc": now_utc(), "files": {},
               "complete": False, "asof": str(ASOF.date())}
    for t in tickers:
        tk = yf.Ticker(t)
        for it in YF_ITEMS:
            key = f"{t}_{it}"
            if F.yf_item_ok(d, man, key):
                continue
            if key in man["files"]:
                man.setdefault("previous_attempts", {}).setdefault(key, []).append(man["files"][key])
            err = ""
            for attempt in range(3):
                try:
                    if it == "info":
                        b, ext = json.dumps(tk.info, default=str, ensure_ascii=False, indent=1).encode(), "json"
                    elif it == "analyst_price_targets":
                        b, ext = json.dumps(tk.analyst_price_targets, default=str, indent=1).encode(), "json"
                    elif it == "history":
                        h = tk.history(start=str((ASOF - pd.Timedelta(days=11)).date()), end=str((ASOF + pd.Timedelta(days=1)).date()), auto_adjust=False, actions=True)
                        h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
                        b, ext = h.to_csv(float_format="%.6f").encode(), "csv"
                    else:
                        df = getattr(tk, it)
                        b = (df.to_csv() if isinstance(df, pd.DataFrame) else json.dumps(df, default=str)).encode()
                        ext = "csv"
                    break
                except Exception as e:  # noqa: BLE001
                    err = f"{type(e).__name__}: {e}"
                    time.sleep(2 + 3 * attempt)
            else:
                b, ext = json.dumps({"error": err}).encode(), "err.json"
            fp = d / f"{key}.{ext}"
            if fp.exists():
                fp = d / f"{key}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.{ext}"
            fp.write_bytes(b)
            man["files"][key] = {"file": fp.name, "fetched_at_utc": now_utc(), "bytes": len(b), "sha256": sha256_bytes(b)}
            (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(0.3)
        print(f"[yf] {t} 完成")
    man["complete"] = all(F.yf_item_ok(d, man, f"{t}_{it}") for t in tickers for it in YF_ITEMS)
    man["finished_at_utc"] = now_utc()
    (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


# ================================================================== 载入
def load_inputs() -> dict:
    L = pd.read_csv(VALDIR / "lenses.csv").set_index("ticker")
    C = pd.read_csv(VALDIR / "composite.csv").set_index("ticker")
    D = pd.read_csv(VALDIR / "reverse_dcf.csv").set_index("ticker")
    R = pd.read_csv(VALDIR / "peer_regression.csv").set_index("ticker")
    s = V.load_snapshot()
    long = V.load_long()
    pool_yf = yf_dir(POOL_YF, True)
    extra_yf = yf_dir(RAW_YF, True)
    return {"L": L, "C": C, "D": D, "R": R, "s": s, "long": long, "pool_yf": pool_yf, "extra_yf": extra_yf}


def pool_info(d: Path, t: str) -> dict:
    o = F.yf_load(d, t, "info")
    return o if isinstance(o, dict) else {}


# ================================================================== 基准复现
def base_lenses(L: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=TARGETS)
    out["V1"] = L.loc[TARGETS, "v1_verdict"]
    out["V2"] = L.loc[TARGETS, "v2_verdict"]
    out["V3"] = L.loc[TARGETS, "v3_verdict"]
    out["V4"] = L.loc[TARGETS, "v4_verdict"]
    out["V5"] = L.loc[TARGETS, "v5_flag"]
    return out.fillna(NA)


def comp(row: pd.Series, rule: str = "spec") -> str:
    v = [row["V1"], row["V2"], row["V3"], row["V4"]]
    if rule == "spec":
        return V.composite(v, row["V5"])[0]
    if rule == "two_exp":         # 改规则：≥ 2 项“贵”即偏贵（不要求 V5）
        avail = [x for x in v if x != NA]
        ne, nc = sum(x == EXP for x in avail), sum(x == CHP for x in avail)
        if len(avail) < 2:
            return "数据不足"
        if ne >= 2:
            return "偏贵"
        if nc >= 2 and ne == 0:
            return "偏便宜"
        return "合理"
    raise ValueError(rule)


# ================================================================== (1) V1 的读法
def v1_metric_verdict(pct, vs) -> str:
    if not (fin(pct) and fin(vs)):
        return NA
    return EXP if (pct >= V.P["v1_pct_hi"] and vs >= V.P["v1_over_median"]) else NEU


def v1_readings(L: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for t in TARGETS:
        l = L.loc[t]
        es, pe = l["v1_evs_verdict"], l["v1_pe_verdict"]
        es = NA if pd.isna(es) else es
        pe = NA if pd.isna(pe) else pe
        both = V.v1_combine([es, pe])
        either = V.v1_combine([es, pe], either=True)
        evs_only = es
        # 两项平均：分位取平均、相对中位数取几何平均（两项都可判定时）；只一项可判定时同该项
        if es != NA and pe != NA:
            pm = (l["v1_evs_pct"] + l["v1_pe_pct"]) / 2
            vm = math.sqrt((1 + l["v1_evs_vs_median"]) * (1 + l["v1_pe_vs_median"])) - 1
            avg = v1_metric_verdict(pm, vm)
        else:
            pm, vm = np.nan, np.nan
            avg = es if es != NA else pe
        pe_first = pe if pe != NA else es       # 盈利为正时以 P/E 为准，否则 EV/Sales
        rows.append({"ticker": t, "evs_pct": l["v1_evs_pct"], "evs_vs_median": l["v1_evs_vs_median"], "evs_verdict": es,
                     "pe_pct": l["v1_pe_pct"], "pe_vs_median": l["v1_pe_vs_median"], "pe_verdict": pe,
                     "pe_note": l["v1_pe_note"] if pd.notna(l["v1_pe_note"]) else "",
                     "avg_pct": pm, "avg_vs_median_geo": vm,
                     "v1_both": both, "v1_either": either, "v1_evs_only": evs_only, "v1_avg": avg, "v1_pe_first": pe_first,
                     "orig_v1": l["v1_verdict"], "check_both_equals_orig": both == l["v1_verdict"]})
    return pd.DataFrame(rows)


# ================================================================== (2) V2 的信息量与改法
def primary_margin(regression: pd.DataFrame) -> str:
    margins = set(regression['primary_spec'].dropna())
    if len(margins) != 1 or not margins <= {'gross_margin_ttm', 'op_margin_ttm'}:
        raise ValueError(f'无法唯一识别当期 V2 主规格：{margins}')
    return margins.pop()


def v2_frame(s: pd.DataFrame) -> pd.DataFrame:
    d = s.loc[POOL].copy()
    d["y"] = np.log(d["ev_ifc_local"] / d["rev_ntm"])
    d["x_g"] = np.log1p(d["ntm_rev_growth"])
    return d


def ebitda_ttm(s: pd.DataFrame, long: pd.DataFrame) -> pd.DataFrame:
    """TTM EBITDA = 营业利润 + 折旧摊销（snapshot）。snapshot 的 D&A 只含折旧、而同一 TTM 期间另有无形资产摊销标签时，
    改为 折旧 + 摊销（本期只有 ENTG：其 DepreciationDepletionAndAmortization 标签的数值等于折旧）。"""
    rows = []
    for t in POOL:
        r = s.loc[t]
        op, da, eb = r["ttm_op_income"], r["ttm_da"], r["ttm_ebitda"]
        dep = F.ttm_asof(long, t, "depreciation", ASOF)
        am = F.ttm_asof(long, t, "amortization_intangibles", ASOF)
        note, fixed = "", eb
        same_end = (dep["end"] is not None and am["end"] is not None and pd.Timestamp(dep["end"]) == pd.Timestamp(r["ttm_end"])
                    and pd.Timestamp(am["end"]) == pd.Timestamp(r["ttm_end"]))
        if fin(da) and fin(dep["val"]) and same_end and fin(am["val"]) and am["val"] > 0 and abs(da - dep["val"]) <= 0.01 * abs(da):
            fixed = op + dep["val"] + am["val"]
            note = (f"snapshot D&A {da / 1e6:,.1f} 百万 = 折旧；同期无形资产摊销 {am['val'] / 1e6:,.1f} 百万未计入，"
                    f"EBITDA 由 {eb / 1e6:,.1f} 改为 {fixed / 1e6:,.1f} 百万")
        elif not fin(eb):
            note = "snapshot 无 TTM D&A，EBITDA 记无"
        rows.append({"ticker": t, "ttm_op_income": op, "ttm_da_snapshot": da, "ttm_dep": dep["val"], "ttm_amort": am["val"],
                     "ttm_ebitda_snapshot": eb, "ttm_ebitda_used": fixed, "ebitda_note": note,
                     "ev_ifc_local": r["ev_ifc_local"],
                     "ev_ebitda": r["ev_ifc_local"] / fixed if fin(fixed) and fixed > 0 else np.nan})
    return pd.DataFrame(rows).set_index("ticker")


def fit_resid(d: pd.DataFrame, ycol: str, xcols: list[str]) -> dict:
    ok = d[[ycol] + xcols].replace([np.inf, -np.inf], np.nan).dropna().index
    if xcols:
        res = V.ols(d.loc[ok, xcols].values, d.loc[ok, ycol].values, xcols)
        fit = pd.Series(res["fit"], index=ok)
        return {"idx": ok, "resid": pd.Series(res["resid"], index=ok), "fit": fit, "res": res,
                "adj_r2": res["adj_r2"], "r2": res["r2"], "n": res["n"], "coef": dict(zip(res["names"], res["b"])),
                "p": dict(zip(res["names"], res["p"])), "resid_sd": res["resid_sd"], "loo": pd.Series(res["loo"], index=ok),
                "cook": pd.Series(res["cook"], index=ok)}
    y = d.loc[ok, ycol]
    e = y - y.mean()
    n = len(y)
    return {"idx": ok, "resid": e, "fit": pd.Series(y.mean(), index=ok), "res": None, "adj_r2": 0.0, "r2": 0.0, "n": n,
            "coef": {"const": float(y.mean())}, "p": {}, "resid_sd": float(e.std(ddof=1)), "loo": e * n / (n - 1),
            "cook": pd.Series(np.nan, index=ok)}


def f_test_p(r2: float, n: int, k: int) -> float:
    from scipy import stats
    if k <= 0 or not fin(r2):
        return np.nan
    F_ = (r2 / k) / ((1 - r2) / (n - k - 1))
    return float(stats.f.sf(F_, k, n - k - 1))


def ebitda_sweep(de: pd.DataFrame, fe_all: dict) -> pd.DataFrame:
    """ln(EV/TTM EBITDA) 对 ln(1+NTM 增速)：按 EBITDA 利润率门槛逐级收紧样本，看调整 R²、斜率与 ENTG、FORM 残差怎么变；
    最后一行是不做回归、只和 EBITDA > 0 全体的 EV/EBITDA 中位数比（ln 比）。"""
    ok = de[de["y_e"].notna()]
    rows = []
    cook = fe_all["cook"].sort_values(ascending=False)
    for thr in [None] + list(P["ebitda_margin_sweep"]):
        d = ok if thr is None else ok[ok["ebitda_margin"] >= thr]
        f = fit_resid(d, "y_e", ["x_g"])
        row = {"sample": "EBITDA > 0" if thr is None else f"EBITDA 利润率 ≥ {thr:.0%}", "margin_min": thr, "n": f["n"],
               "adj_r2": f["adj_r2"], "slope_x_g": f["coef"]["x_g"], "p_x_g": f["p"]["x_g"], "resid_sd": f["resid_sd"],
               "dropped_vs_ebitda_pos": " ".join(sorted(set(ok.index) - set(d.index))),
               "top3_cook_in_sample": " ".join(f"{t}:{c:.3f}" for t, c in f["cook"].sort_values(ascending=False).head(3).items())}
        for t in FOCUS:
            row[f"{t}_resid"] = f["resid"].get(t, np.nan)
            row[f"{t}_loo"] = f["loo"].get(t, np.nan)
            row[f"{t}_verdict"] = v2_verdict(f["resid"].get(t, np.nan))
        rows.append(row)
    med = float(ok["y_e"].median())
    row = {"sample": "EBITDA > 0，只比中位数", "margin_min": None, "n": len(ok), "adj_r2": np.nan, "slope_x_g": np.nan,
           "p_x_g": np.nan, "resid_sd": float((ok["y_e"] - med).std(ddof=1)), "dropped_vs_ebitda_pos": "",
           "top3_cook_in_sample": "", "median_ev_ebitda": math.exp(med)}
    for t in FOCUS:
        row[f"{t}_resid"] = float(ok.loc[t, "y_e"] - med) if t in ok.index else np.nan
        row[f"{t}_loo"] = np.nan
        row[f"{t}_verdict"] = v2_verdict(row[f"{t}_resid"])
    rows.append(row)
    out = pd.DataFrame(rows)
    out.attrs["cook_all"] = cook
    return out


def v2_bootstrap(d: pd.DataFrame, xcols: list[str], reps: int, seed: int) -> pd.DataFrame:
    """对 29 只有放回抽样、重拟合，计算每个目标在新系数下的残差；统计判定为贵/中性/便宜的比例。"""
    rng = np.random.default_rng(seed)
    ok = d[["y"] + xcols].dropna().index
    X = d.loc[ok, xcols].values
    y = d.loc[ok, "y"].values
    n = len(ok)
    Xc_all = np.column_stack([np.ones(n), X])
    res = {t: [] for t in TARGETS if t in ok}
    tpos = {t: list(ok).index(t) for t in res}
    for _ in range(reps):
        ix = rng.integers(0, n, n)
        Xc = Xc_all[ix]
        if np.linalg.matrix_rank(Xc) < Xc.shape[1]:
            continue
        b = np.linalg.lstsq(Xc, y[ix], rcond=None)[0]
        e = y - Xc_all @ b
        for t, i in tpos.items():
            res[t].append(e[i])
    rows = []
    for t, v in res.items():
        v = np.array(v)
        rows.append({"ticker": t, "reps": len(v), "resid_p05": np.percentile(v, 5), "resid_p50": np.percentile(v, 50),
                     "resid_p95": np.percentile(v, 95), "share_exp": float(np.mean(v >= P["v2_thr"])),
                     "share_cheap": float(np.mean(v <= -P["v2_thr"])),
                     "share_neutral": float(np.mean((v > -P["v2_thr"]) & (v < P["v2_thr"])))})
    return pd.DataFrame(rows).set_index("ticker")


def v2_verdict(x) -> str:
    return V.verdict_v2(float(x)) if fin(x) else NA


# ---------------------------------------------------------------- 同行业组（yfinance industry）
def extra_rows(extra_dir: Path | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """新抓的候选同业：按 GROUP_RULE 判定是否纳入；纳入的给出 EV/NTM 营收、NTM 增速、毛利率、NTM P/E。"""
    rows, screen = [], []
    if extra_dir is None:
        return pd.DataFrame(), pd.DataFrame()
    for t in EXTRA_CANDIDATES:
        info = F.yf_load(extra_dir, t, "info")
        if not isinstance(info, dict) or not info:
            screen.append({"ticker": t, "industry": "", "currency": "", "mktcap": np.nan, "included": False,
                           "reason": "info 抓取失败"})
            continue
        ind, cur = info.get("industry", ""), info.get("financialCurrency", "")
        h = F.yf_load(extra_dir, t, "history")
        close_asof = np.nan
        if isinstance(h, pd.DataFrame) and len(h):
            h.index = pd.to_datetime(h.index)
            if ASOF in h.index:
                close_asof = float(h.loc[ASOF, "Close"])
        px, shares = close_asof, info.get("sharesOutstanding")
        debt, cash = info.get("totalDebt"), info.get("totalCash")
        mc = px * shares if fin(px) and fin(shares) and shares > 0 else np.nan
        ev = mc + debt - cash if all(fin(v) for v in (mc, debt, cash)) else np.nan
        reason = []
        if not fin(px):
            reason.append("缺本期收盘价")
        if ind != "Semiconductor Equipment & Materials":
            reason.append(f"industry = {ind}")
        if cur != GROUP_RULE["currency"]:
            reason.append(f"财报币种 {cur}")
        if not (fin(mc) and mc >= GROUP_RULE["min_mktcap"]):
            reason.append("市值 < 10 亿美元")
        fy0_end = pd.Timestamp(datetime.fromtimestamp(info["nextFiscalYearEnd"], tz=timezone.utc).date()) \
            if info.get("nextFiscalYearEnd") else None
        rv = F.ntm_blend(F.yf_load(extra_dir, t, "revenue_estimate"), fy0_end, ASOF)
        ep = F.ntm_blend(F.yf_load(extra_dir, t, "earnings_estimate"), fy0_end, ASOF)
        rev = info.get("totalRevenue")
        if not fin(rv["ntm"]) or not fin(ev):
            reason.append("无 NTM 营收预期或 EV")
        inc = not reason
        screen.append({"ticker": t, "industry": ind, "currency": cur, "mktcap": mc, "included": inc,
                       "reason": "；".join(reason) if reason else "纳入"})
        rows.append({"ticker": t, "source": "yfinance（本期收盘×披露股数＋债务－现金；非抓取时市值/EV）", "industry": ind, "included": inc, "price": px,
                     "close_asof": close_asof, "shares": shares, "debt": debt, "cash": cash,
                     "ev": ev, "ttm_revenue": rev, "rev_ntm": rv["ntm"], "w_fy0": rv["w"],
                     "ntm_rev_growth": rv["ntm"] / rev - 1 if fin(rev) and rev > 0 and fin(rv["ntm"]) else np.nan,
                     "gross_margin_ttm": info.get("grossMargins", np.nan), "eps_ntm": ep["ntm"],
                     "ev_ntm_sales": ev / rv["ntm"] if fin(ev) and fin(rv["ntm"]) and rv["ntm"] > 0 else np.nan,
                     "pe_ntm": px / ep["ntm"] if fin(px) and fin(ep["ntm"]) and ep["ntm"] > 0 else np.nan,
                     "pt_mean": info.get("targetMeanPrice", np.nan), "pt_median": info.get("targetMedianPrice", np.nan)})
    return pd.DataFrame(rows), pd.DataFrame(screen)


def yf_method_check(pool_dir: Path, s: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    """同一 yfinance 算法用在已在池中的名字上，与 snapshot（SEC 口径）比较，检查混用两种来源的偏差。"""
    rows = []
    for t in tickers:
        info = pool_info(pool_dir, t)
        fy0_end = pd.Timestamp(datetime.fromtimestamp(info["nextFiscalYearEnd"], tz=timezone.utc).date()) \
            if info.get("nextFiscalYearEnd") else None
        rv = F.ntm_blend(F.yf_load(pool_dir, t, "revenue_estimate"), fy0_end, ASOF)
        ep = F.ntm_blend(F.yf_load(pool_dir, t, "earnings_estimate"), fy0_end, ASOF)
        ev = info.get("enterpriseValue", np.nan)
        evs_yf = ev / rv["ntm"] if fin(ev) and fin(rv["ntm"]) else np.nan
        pe_yf = info.get("currentPrice", np.nan) / ep["ntm"] if fin(ep["ntm"]) and ep["ntm"] > 0 else np.nan
        r = s.loc[t]
        rows.append({"ticker": t, "ev_ntm_sales_yf_method": evs_yf, "ev_ntm_sales_snapshot": r["ev_ifc_local"] / r["rev_ntm"],
                     "diff_evs": evs_yf / (r["ev_ifc_local"] / r["rev_ntm"]) - 1,
                     "gm_yf": info.get("grossMargins", np.nan), "gm_snapshot": r["gross_margin_ttm"],
                     "pe_ntm_yf_method": pe_yf, "pe_ntm_snapshot": r["pe_ntm_local"],
                     "diff_pe": pe_yf / r["pe_ntm_local"] - 1 if fin(r["pe_ntm_local"]) else np.nan})
    return pd.DataFrame(rows)


def group_table(s: pd.DataFrame, pool_dir: Path, ext: pd.DataFrame) -> pd.DataFrame:
    """29 只（snapshot 口径）+ 纳入的新同业（yfinance 口径），各带 yfinance industry。"""
    rows = []
    for t in POOL:
        r = s.loc[t]
        info = pool_info(pool_dir, t)
        rows.append({"ticker": t, "source": "snapshot（SEC + yfinance 一致预期）", "in_pool29": True, "target18": t in TARGETS,
                     "industry": info.get("industry", ""), "ev_ntm_sales": r["ev_ifc_local"] / r["rev_ntm"],
                     "ntm_rev_growth": r["ntm_rev_growth"], "gross_margin_ttm": r["gross_margin_ttm"],
                     "pe_ntm": r["pe_ntm_local"]})
    if len(ext):
        for r in ext[ext["included"]].itertuples(index=False):
            rows.append({"ticker": r.ticker, "source": r.source, "in_pool29": False, "target18": False, "industry": r.industry,
                         "ev_ntm_sales": r.ev_ntm_sales, "ntm_rev_growth": r.ntm_rev_growth,
                         "gross_margin_ttm": r.gross_margin_ttm, "pe_ntm": r.pe_ntm})
    G = pd.DataFrame(rows).set_index("ticker")
    G["group_n"] = G.groupby("industry")["ev_ntm_sales"].transform("count")
    return G


def group_compare(G: pd.DataFrame) -> pd.DataFrame:
    """每个目标相对同 industry 其他成员（不含自己）的 EV/NTM 营收中位数与 NTM P/E 中位数；同组其他成员 ≥ 5 才判定。
    另做组内回归（ln EV/NTM 营收 对 ln(1+增速) 与毛利率），组内 ≥ 10 只时才做。"""
    rows = []
    for t in TARGETS:
        ind = G.loc[t, "industry"]
        others = G[(G["industry"] == ind) & (G.index != t)]
        n_o = int(others["ev_ntm_sales"].notna().sum())
        row = {"ticker": t, "industry": ind, "n_others": n_o, "peers": " ".join(others.index)}
        if n_o >= GROUP_RULE["min_group_n"]:
            med = float(others["ev_ntm_sales"].median())
            row.update(grp_evs_median=med, grp_ln_rel_evs=math.log(G.loc[t, "ev_ntm_sales"] / med))
            pe_o = others["pe_ntm"].dropna()
            if fin(G.loc[t, "pe_ntm"]) and len(pe_o) >= GROUP_RULE["min_group_n"]:
                row.update(grp_pe_median=float(pe_o.median()), grp_ln_rel_pe=math.log(G.loc[t, "pe_ntm"] / float(pe_o.median())),
                           grp_pe_n=int(len(pe_o)))
            grp = G[G["industry"] == ind].copy()
            grp["y"] = np.log(grp["ev_ntm_sales"])
            grp["x_g"] = np.log1p(grp["ntm_rev_growth"])
            grp = grp[["y", "x_g", "gross_margin_ttm"]].dropna()
            if len(grp) >= 10 and t in grp.index:
                fr = fit_resid(grp, "y", ["x_g", "gross_margin_ttm"])
                row.update(grp_reg_n=fr["n"], grp_reg_adj_r2=fr["adj_r2"], grp_reg_resid=float(fr["resid"][t]),
                           grp_reg_loo=float(fr["loo"][t]),
                           grp_reg_coef_g=fr["coef"]["x_g"], grp_reg_coef_gm=fr["coef"]["gross_margin_ttm"])
        rows.append(row)
    out = pd.DataFrame(rows).set_index("ticker")
    for c in ["grp_evs_median", "grp_ln_rel_evs", "grp_pe_median", "grp_ln_rel_pe", "grp_pe_n", "grp_reg_n", "grp_reg_adj_r2",
              "grp_reg_resid", "grp_reg_loo", "grp_reg_coef_g", "grp_reg_coef_gm"]:
        if c not in out:
            out[c] = np.nan
    out["v2_group_median"] = out["grp_ln_rel_evs"].map(v2_verdict)
    out["v2_group_reg"] = out["grp_reg_resid"].map(v2_verdict)
    out["v2_group_reg_loo"] = out["grp_reg_loo"].map(v2_verdict)
    return out


# ================================================================== (3) V3 的 β
def v3_beta_variants(s: pd.DataFrame, D: pd.DataFrame, pool_dir: Path) -> pd.DataFrame:
    rows = []
    n = int(D["years"].iloc[0])
    for t in TARGETS:
        d = D.loc[t].copy()
        d["ticker"] = t
        r = s.loc[t]
        info = pool_info(pool_dir, t)
        b_raw, b_clip = float(d["beta_raw"]), float(d["beta_used"])
        b_yf = info.get("beta")
        b_yf = float(b_yf) if fin(b_yf) else np.nan
        bl = P["blume_w"][0] * b_raw + P["blume_w"][1]
        variants = {"clip": (b_clip, "原（104 周对 SPY，截到 [0.8, 2.0]）"),
                    "raw": (b_raw, "未截断"),
                    "yf": (b_yf if fin(b_yf) else b_clip, "yfinance beta（5 年月度）" if fin(b_yf) else "yfinance 无 beta，沿用原值"),
                    "blume": (min(max(bl, V.P["beta_clip"][0]), V.P["beta_clip"][1]), "Blume 调整 0.67×原始+0.33，截到 [0.8, 2.0]")}
        ev, rev0, m, gT = float(r["ev_ifc_local"]), float(d["rev0_ttm"]), float(d["fcf_margin_ss"]), float(d["g_terminal"])
        row = {"ticker": t, "r_10y": d["r_10y"], "erp": d["erp"], "fcf_margin_ss": m, "g_cons": d["g_cons"],
               "beta_raw": b_raw, "beta_clip": b_clip, "beta_yf": b_yf}
        for k, (b, note) in variants.items():
            w = max(V.P["v3_wacc_floor"], float(d["r_10y"]) + b * float(d["erp"]))
            gs, how = V.solve_gstar(ev, rev0, m, w, gT, n)
            vv, why = V.verdict_v3(gs, float(d["g_cons"]), how)
            px = V.v3_price_cons(r, d, wacc=w)
            row.update({f"beta_{k}_used": b, f"wacc_{k}": w, f"gstar_{k}": gs, f"v3_{k}": vv, f"v3_rule_{k}": why,
                        f"dcf_px_{k}": px, f"beta_{k}_note": note})
        row["check_clip_equals_orig"] = (row["v3_clip"] == d["verdict"]) and abs(row["gstar_clip"] - float(d["g_star"])) < 1e-6
        # g* 只差多少 WACC 就会落到两条阈值之下：求使 V3 变“中性”的 WACC 上限（二分）
        row["wacc_flip_to_neutral"] = wacc_for_neutral(ev, rev0, m, gT, n, float(d["g_cons"]))
        rows.append(row)
    return pd.DataFrame(rows).set_index("ticker")


def wacc_for_neutral(ev, rev0, m, gT, n, g_c) -> float:
    """V3 为“贵”的 g* 下限 = min(25%, 1.5 × 一致预期增速（> 0 时））。求 g*(WACC) 恰等于该下限的 WACC；
    WACC 低于此值时 V3 为“中性”。无解返回 NaN。"""
    thr = V.P["v3_g_abs"]
    if fin(g_c) and g_c > 0:
        thr = min(thr, V.P["v3_g_mult"] * g_c)
    if not (m > 0):
        return np.nan
    f = lambda w: V.solve_gstar(ev, rev0, m, w, gT, n)[0] - thr  # noqa: E731
    lo, hi = gT + 0.005, 0.40
    try:
        flo, fhi = f(lo), f(hi)
    except Exception:  # noqa: BLE001
        return np.nan
    if not (fin(flo) and fin(fhi)) or flo > 0 or fhi < 0:
        return np.nan
    for _ in range(60):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


# ================================================================== (4) V4、V5
def v4_v5(s: pd.DataFrame, L: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for t in TARGETS:
        r, l = s.loc[t], L.loc[t]
        px = float(r["price"])
        mean, med = r["pt_mean"], r["pt_median"]
        ratio, ret = l["v5_px_over_sma"], l["v5_ret252"]
        row = {"ticker": t, "price": px, "pt_mean": mean, "pt_median": med, "pt_low": r["pt_low"], "pt_high": r["pt_high"],
               "pt_n": r["pt_n_analysts"], "px_over_mean": px / mean if fin(mean) else np.nan,
               "px_over_median": px / med if fin(med) else np.nan,
               "mean_over_median": mean / med if fin(mean) and fin(med) else np.nan,
               "v4_mean": V.verdict_v4(px, float(mean)) if fin(mean) else NA,
               "v4_median": V.verdict_v4(px, float(med)) if fin(med) else NA,
               "v5_ratio": ratio, "v5_ret252": ret, "v5_base": l["v5_flag"] if pd.notna(l["v5_flag"]) else NA}
        row["v4_no_exp"] = NEU if row["v4_mean"] == EXP else row["v4_mean"]
        for a in P["v5_alt"]:
            row[f"v5_{a:.2f}"] = (NA if not (fin(ratio) and fin(ret)) else
                                  ("成立" if ratio >= a and ret >= V.P["v5_ret"] else "不成立"))
        row["v5_off"] = NA if row["v5_base"] == NA else "不成立"
        row["check_v4_mean_equals_orig"] = row["v4_mean"] == l["v4_verdict"]
        rows.append(row)
    return pd.DataFrame(rows).set_index("ticker")


# ================================================================== (5) 用户 ±15% 口径的合理价
def fair_values(s, L, C, D, R, v3b, grp, eb, v2e) -> pd.DataFrame:
    """每只每种合理价估计（估值口径与报价口径分开比较；高估幅度 = 现价 ÷ 合理价 − 1）。"""
    rows = []
    for t in TARGETS:
        r, l, c, d = s.loc[t], L.loc[t], C.loc[t], D.loc[t]
        pv, pq = float(c["price_val"]), float(c["price"])

        def add(k, label, F_, basis, note=""):
            if not fin(F_) or F_ <= 0:
                rows.append({"ticker": t, "estimator": k, "label": label, "fair": np.nan, "basis": basis, "price_cmp": np.nan,
                             "over": np.nan, "band": NA, "note": note or "不适用或数据不足"})
                return
            p = pv if basis == "估值口径" else pq
            rows.append({"ticker": t, "estimator": k, "label": label, "fair": F_, "basis": basis, "price_cmp": p,
                         "over": p / F_ - 1, "band": band(p / F_ - 1), "note": note})

        add("F0_orig_mid", "原合理价区间中点（V2 隐含与 V3 一致预期 DCF 两点的中点）", c["fair_mid_val"], "估值口径")
        add("F1_v2", "V2 同业回归隐含价（29 只）", R.loc[t, "implied_price"], "估值口径")
        add("F2_v3_clip", "V3 一致预期 DCF 价（原 WACC，β 截到 2.0）", d["price_at_cons"], "估值口径")
        add("F3_v3_yf", "V3 一致预期 DCF 价（WACC 用 yfinance β）", v3b.loc[t, "dcf_px_yf"], "估值口径",
            v3b.loc[t, "beta_yf_note"])
        add("F4_pt_mean", "一致预期平均目标价", r["pt_mean"], "报价口径")
        add("F5_pt_median", "一致预期目标价中位数", r["pt_median"], "报价口径")
        # 同行业组 EV/NTM 营收中位数 × 本股 NTM 营收
        g = grp.loc[t]
        if fin(g["grp_evs_median"]):
            ev_imp = float(g["grp_evs_median"]) * float(r["rev_ntm"])
            add("F6_grp_evs", "同行业组 EV/NTM 营收中位数隐含价", V.implied_price_from_ev(ev_imp, r), "估值口径",
                f"{g['industry']}，其他成员 {int(g['n_others'])} 只")
        else:
            add("F6_grp_evs", "同行业组 EV/NTM 营收中位数隐含价", np.nan, "估值口径",
                f"{g['industry']} 组内其他成员 {int(g['n_others'])} 只 < 5")
        if fin(g["grp_pe_median"]) and fin(r["pe_ntm_local"]):
            add("F7_grp_pe", "同行业组 NTM P/E 中位数隐含价", pv * float(g["grp_pe_median"]) / float(r["pe_ntm_local"]), "估值口径",
                f"{g['industry']}")
        else:
            add("F7_grp_pe", "同行业组 NTM P/E 中位数隐含价", np.nan, "估值口径", "组太小或 NTM EPS ≤ 0")
        # EV/EBITDA 回归隐含价：样本为 EBITDA 利润率 ≥ 15% 的名字；EBITDA 接近 0 的名字倍数不可比，不给此估计
        lab8 = f"EV/EBITDA 回归隐含价（EBITDA 利润率 ≥ {P['ebitda_margin_main']:.0%} 的同业池名字）"
        if t in v2e.index and fin(v2e.loc[t, "fit_m15"]) and fin(eb.loc[t, "ttm_ebitda_used"]):
            ev_imp = math.exp(float(v2e.loc[t, "fit_m15"])) * float(eb.loc[t, "ttm_ebitda_used"])
            add("F8_ebitda_reg", lab8, V.implied_price_from_ev(ev_imp, r), "估值口径")
        else:
            em = v2e.loc[t, "ebitda_margin"] if t in v2e.index else np.nan
            add("F8_ebitda_reg", lab8, np.nan, "估值口径",
                f"EBITDA 利润率 {em:.1%} < {P['ebitda_margin_main']:.0%}，倍数不可比" if fin(em) and em > 0 else "TTM EBITDA ≤ 0 或缺")
        # 对照（不计入汇总）：上一版的 EBITDA > 0 全部名字回归，拟合由 EBITDA 接近 0 的三只驱动
        if t in v2e.index and fin(v2e.loc[t, "fit"]) and fin(eb.loc[t, "ttm_ebitda_used"]):
            ev_imp = math.exp(float(v2e.loc[t, "fit"])) * float(eb.loc[t, "ttm_ebitda_used"])
            add("F8x_ebitda_reg_all", "对照：EV/EBITDA 回归隐含价（EBITDA > 0 全部，上一版 F8，不计入汇总）",
                V.implied_price_from_ev(ev_imp, r), "估值口径", "杠杆点驱动，不计入")
        else:
            add("F8x_ebitda_reg_all", "对照：EV/EBITDA 回归隐含价（EBITDA > 0 全部，上一版 F8，不计入汇总）", np.nan, "估值口径",
                "TTM EBITDA ≤ 0 或缺")
        # 本股 5 年中位数倍数（均值回归）
        if fin(l["v1_evs_median"]) and fin(l["v1_evs_cur"]):
            rev_usd = float(r["ev_local"]) / float(l["v1_evs_cur"])
            add("F9_hist_evs", "本股 5 年中位数 EV/Sales × TTM 营收", V.implied_price_from_ev(float(l["v1_evs_median"]) * rev_usd, r),
                "估值口径")
        else:
            add("F9_hist_evs", "本股 5 年中位数 EV/Sales × TTM 营收", np.nan, "估值口径", "历史不足两年")
        if fin(l["v1_pe_median"]) and fin(l["v1_pe_cur"]):
            add("F10_hist_pe", "本股 5 年中位数 P/E × TTM EPS", pv * float(l["v1_pe_median"]) / float(l["v1_pe_cur"]), "估值口径")
        else:
            add("F10_hist_pe", "本股 5 年中位数 P/E × TTM EPS", np.nan, "估值口径", "P/E 不可判定")
    out = pd.DataFrame(rows)
    out["in_pool"] = out["estimator"].isin(POOLED)
    return out


POOLED = ["F1_v2", "F2_v3_clip", "F3_v3_yf", "F4_pt_mean", "F5_pt_median", "F6_grp_evs", "F7_grp_pe", "F8_ebitda_reg",
          "F9_hist_evs", "F10_hist_pe"]   # 汇总用的 10 种（F0 是 F1、F2 的组合；F8x 是对照）
FAMILY = {"F1_v2": "同业相对", "F6_grp_evs": "同业相对", "F7_grp_pe": "同业相对", "F8_ebitda_reg": "同业相对",
          "F4_pt_mean": "分析师目标价", "F5_pt_median": "分析师目标价",
          "F2_v3_clip": "绝对 DCF", "F3_v3_yf": "绝对 DCF",
          "F9_hist_evs": "本股历史倍数", "F10_hist_pe": "本股历史倍数"}
FAMILIES = ["同业相对", "分析师目标价", "绝对 DCF", "本股历史倍数"]


def family_summary(FV: pd.DataFrame) -> pd.DataFrame:
    """每只每个家族：可得估计的高估幅度中位数及其 ±15% 判定。"""
    f = FV[FV["estimator"].isin(FAMILY)].copy()
    f["family"] = f["estimator"].map(FAMILY)
    rows = []
    for t in TARGETS:
        row = {"ticker": t}
        for fam in FAMILIES:
            x = f[(f["ticker"] == t) & (f["family"] == fam) & f["over"].notna()]["over"]
            m = float(np.median(x)) if len(x) else np.nan
            row[f"{fam}_n"] = len(x)
            row[f"{fam}_over_median"] = m
            row[f"{fam}_band"] = band(m)
        rows.append(row)
    return pd.DataFrame(rows).set_index("ticker")


def user_band_summary(FV: pd.DataFrame) -> pd.DataFrame:
    """每只：可得估计数、判高估/合理/低估的个数、各估计高估幅度的中位数及其 ±15% 判定（只用 POOLED 的 10 种）。"""
    rows = []
    for t in TARGETS:
        f = FV[(FV["ticker"] == t) & FV["estimator"].isin(POOLED) & FV["over"].notna()]
        med = float(np.median(f["over"])) if len(f) else np.nan
        rows.append({"ticker": t, "n_est": len(f), "n_over": int((f["band"] == OVER).sum()),
                     "n_fair": int((f["band"] == FAIR).sum()), "n_under": int((f["band"] == UNDER).sum()),
                     "over_median": med, "band_median": band(med),
                     "over_min": f["over"].min() if len(f) else np.nan, "over_max": f["over"].max() if len(f) else np.nan,
                     "band_orig_mid": FV[(FV["ticker"] == t) & (FV["estimator"] == "F0_orig_mid")]["band"].iloc[0],
                     "user_0928": V.USER_0928.get(t, "无")})
    return pd.DataFrame(rows).set_index("ticker")


MIXES = [
    ("all10", "10 种合并取中位数"),
    ("one_dcf", "DCF 只留一种（去掉 F3）"),
    ("no_dcf", "不含 DCF 家族（去掉 F2、F3）"),
    ("fam4", "4 个家族中位数的中位数"),
    ("fam3", "3 个家族中位数的中位数（不含 DCF）"),
    ("loo_min", "10 种各去掉一种，中位数的最小值"),
    ("loo_max", "10 种各去掉一种，中位数的最大值"),
]


def mix_sensitivity(FV: pd.DataFrame, FAM: pd.DataFrame) -> pd.DataFrame:
    """用户 ±15% 口径的汇总结果对“用哪些估计”是否敏感：同一套组合方式用于 18 只。
    稳健 = 所有组合方式（含逐个去掉一种估计）给出同一判定。"""
    rows = []
    for t in TARGETS:
        f = FV[(FV["ticker"] == t) & FV["estimator"].isin(POOLED) & FV["over"].notna()].set_index("estimator")["over"]
        r = {"ticker": t, "n_est": len(f)}
        med = lambda x: float(np.median(x)) if len(x) else np.nan  # noqa: E731
        r["all10"] = med(f)
        r["one_dcf"] = med(f.drop("F3_v3_yf", errors="ignore"))
        r["no_dcf"] = med(f.drop(["F2_v3_clip", "F3_v3_yf"], errors="ignore"))
        fm = FAM.loc[t, [f"{fam}_over_median" for fam in FAMILIES]].astype(float)
        r["fam4"] = med(fm.dropna())
        r["fam3"] = med(fm.drop("绝对 DCF_over_median").dropna())
        loo = pd.Series({k: med(f.drop(k)) for k in f.index}) if len(f) > 1 else pd.Series(dtype=float)
        r["loo_min"], r["loo_max"] = (float(loo.min()), float(loo.max())) if len(loo) else (np.nan, np.nan)
        r["loo_min_drop"] = loo.idxmin() if len(loo) else ""
        r["loo_max_drop"] = loo.idxmax() if len(loo) else ""
        bands = {k: band(r[k]) for k, _ in MIXES}
        for k in bands:
            r[f"{k}_band"] = bands[k]
        got = [b for b in bands.values() if b != NA]
        r["range_min"] = float(np.nanmin([r[k] for k, _ in MIXES])) if got else np.nan
        r["range_max"] = float(np.nanmax([r[k] for k, _ in MIXES])) if got else np.nan
        r["bands_seen"] = "与".join(b for b in [OVER, FAIR, UNDER] if b in got)
        r["robust"] = len(set(got)) == 1
        r["robust_band"] = got[0] if r["robust"] else "取决于估计组合"
        r["flip_mixes"] = "、".join(lab for k, lab in MIXES if bands[k] != bands["all10"])
        rows.append(r)
    return pd.DataFrame(rows).set_index("ticker")


# ================================================================== 变体表
def build_variants(base: pd.DataFrame, V1R: pd.DataFrame, V2V: pd.DataFrame, v3b: pd.DataFrame, V45: pd.DataFrame):
    """单项改法：每次只改一个视角（其余为原判定），重算综合。返回 (catalog, verdicts 宽表)。"""
    V1R = V1R.set_index("ticker")
    cat = [
        # key, family, lens, label, defensible, why, mapping(series of lens verdicts) or composite rule
        ("base", "原规则", None, "原判定（V1 两项都满足、V2 当期选定利润率回归、V3 β 截到 2.0、V4 平均目标价、V5 1.40）", "是", "SPEC v0.2 的实现", None),
        ("v1_either", "V1", "V1", "V1 任一项满足即贵", "是", "SPEC 字面没有规定两项如何合成；任一项满足同样符合字面", V1R["v1_either"]),
        ("v1_evs_only", "V1", "V1", "V1 只看 EV/Sales", "是（弱）", "P/E 写作“盈利为正时”的补充，可理解为 EV/Sales 为主", V1R["v1_evs_only"]),
        ("v1_avg", "V1", "V1", "V1 两项平均（分位取平均、相对中位数取几何平均）", "是", "两项同权，既不放大也不缩小判贵的门槛", V1R["v1_avg"]),
        ("v1_pe_first", "V1", "V1", "V1 盈利为正时只看 P/E", "是（弱）", "盈利公司以 P/E 为准，亏损公司用 EV/Sales", V1R["v1_pe_first"]),
        ("v2_op", "V2", "V2", "V2 利润率改用营业利润率", "是", "SPEC 允许营业利润率或毛利率", V2V["v2_op"]),
        ("v2_growth_only", "V2", "V2", "V2 只用增速（去掉利润率）", "是", "检验利润率变量的贡献；当期系数与显著性见诊断表", V2V["v2_growth_only"]),
        ("v2_mean_only", "V2", "V2", "V2 只与 29 只平均水平比（不做回归）", "说明用", "展示 V2 实际接近什么；不是规格的读法", V2V["v2_mean_only"]),
        ("v2_loo", "V2", "V2", "V2 用留一残差", "是", "高杠杆名字的样本内残差偏向 0", V2V["v2_loo"]),
        ("v2_ebitda", "V2", "V2", "V2 改为 ln(EV/TTM EBITDA) 对 ln(1+NTM 增速)（EBITDA > 0 全部）", "否（杠杆点驱动）",
         "调整 R² 来自 NBIS、AXTI、BE 三只 EBITDA 接近 0 的名字（倍数被分母放大），见 v2_ebitda_sweep.csv", V2V["v2_ebitda"]),
        ("v2_ebitda_m10", "V2", "V2", "V2 EV/EBITDA 版只用 EBITDA 利润率 ≥ 10% 的名字", "否（杠杆点驱动）",
         "AXTI、BE 仍在样本内，拟合同样由它们驱动", V2V["v2_ebitda_m10"]),
        ("v2_ebitda_m15", "V2", "V2", "V2 EV/EBITDA 版只用 EBITDA 利润率 ≥ 15% 的名字", "是",
         "去掉 EBITDA 接近 0 的名字后倍数才可比；门槛是看到数据后定的，12% 给出相同结果", V2V["v2_ebitda_m15"]),
        ("v2_ebitda_median", "V2", "V2", "V2 改为 EV/EBITDA 相对 EBITDA > 0 全体的中位数（不回归）", "是",
         "中位数不受极端倍数影响，不需要定门槛", V2V["v2_ebitda_median"]),
        ("v2_group_median", "V2", "V2", "V2 改为相对同 industry 其他成员的 EV/NTM 营收中位数（组内其他成员 ≥ 5）", "是",
         "同业更聚焦；不足 5 只的组沿用原 V2", V2V["v2_group_median"]),
        ("v2_group_reg", "V2", "V2", "V2 改为同 industry 组内回归（组内 ≥ 10 只）", "是", "同业更聚焦且调整增速；不足 10 只沿用原 V2", V2V["v2_group_reg"]),
        ("v2_group_reg_loo", "V2", "V2", "V2 同组回归用留一残差", "是", "组内回归含本股，留一更保守", V2V["v2_group_reg_loo"]),
        ("v2_drop", "V2", "V2", "V2 不计入（解释力太弱）", "是（弱）", "检验完全不计入 V2 的敏感性；解释力按本期数据判断", pd.Series(NA, index=TARGETS)),
        ("v3_raw", "V3", "V3", "V3 β 不截断", "是", "截断只是保守处理；截断降低 WACC", v3b["v3_raw"]),
        ("v3_yf", "V3", "V3", "V3 β 用 yfinance（5 年月度）", "是", "常用的公开 β，频率与窗口不同", v3b["v3_yf"]),
        ("v3_blume", "V3", "V3", "V3 β 用 Blume 调整", "是", "β 向 1 回归的常用调整", v3b["v3_blume"]),
        ("v4_median", "V4", "V4", "V4 用目标价中位数", "是", "平均数受个别过时目标价影响", V45["v4_median"]),
        ("v4_no_exp", "V4", "V4", "V4 的“贵（弱）”不计入", "是", "SPEC 自注为弱", V45["v4_no_exp"]),
        ("v5_135", "V5", "V5", "V5 阈值 1.35", "否（事后调参）", "阈值本身没有依据可以改到 1.35；只作敏感性", V45["v5_1.35"]),
        ("v5_130", "V5", "V5", "V5 阈值 1.30", "否（事后调参）", "同上", V45["v5_1.30"]),
        ("v5_off", "V5", "V5", "V5 不计入", "是（弱）", "V5 不是估值", V45["v5_off"]),
        ("rule_two_exp", "综合", None, "综合改为“≥ 2 项贵即偏贵”（不要 V5）", "否（改规则）", "改变了规格的计票门槛，只作说明", "two_exp"),
    ]
    catalog, verd = [], {}
    for key, fam, lens, label, dfn, why, m in cat:
        lv = base.copy()
        rule = "spec"
        if isinstance(m, pd.Series):
            mm = m.reindex(TARGETS)
            if key.startswith("v2_group") or key.startswith("v2_ebitda"):
                mm = mm.where(mm != NA, base["V2"])     # 组太小、EBITDA ≤ 0 或不在样本内的沿用原 V2
            lv[lens] = mm.fillna(NA)
        elif isinstance(m, str):
            rule = m
        verd[key] = lv.apply(lambda r: comp(r, rule), axis=1)
        verd[key + "__lens"] = lv[lens] if lens else pd.Series("", index=TARGETS)
        catalog.append({"key": key, "family": fam, "lens": lens or "", "label": label, "defensible": dfn, "why": why})
    W = pd.DataFrame(verd)
    return pd.DataFrame(catalog), W


def factorial(base, V1R, V2V, v3b, V45) -> pd.DataFrame:
    """可辩护改法的全因子组合（不含“否”与“说明用”的项）：V1 × V2 × V3 × V4 × V5。"""
    V1R = V1R.set_index("ticker")
    opts = {
        "V1": {"both": V1R["v1_both"], "either": V1R["v1_either"], "avg": V1R["v1_avg"]},
        "V2": {"base": base["V2"], "op": V2V["v2_op"], "growth_only": V2V["v2_growth_only"],
               "ebitda_m15": V2V["v2_ebitda_m15"].where(V2V["v2_ebitda_m15"] != NA, base["V2"]),
               "group_median": V2V["v2_group_median"].where(V2V["v2_group_median"] != NA, base["V2"]),
               "group_reg": V2V["v2_group_reg"].where(V2V["v2_group_reg"] != NA, base["V2"])},
        "V3": {"clip": base["V3"], "raw": v3b["v3_raw"], "yf": v3b["v3_yf"], "blume": v3b["v3_blume"]},
        "V4": {"mean": base["V4"], "median": V45["v4_median"], "no_exp": V45["v4_no_exp"]},
        "V5": {"1.40": base["V5"], "off": V45["v5_off"]},
    }
    rows = []
    for combo in itertools.product(*[list(v.keys()) for v in opts.values()]):
        lv = pd.DataFrame({k: opts[k][c].reindex(TARGETS) for k, c in zip(opts.keys(), combo)}).fillna(NA)
        vv = lv.apply(lambda r: comp(r, "spec"), axis=1)
        v2e = lv.apply(lambda r: comp(r, "two_exp"), axis=1)
        for t in TARGETS:
            rows.append({"V1": combo[0], "V2": combo[1], "V3": combo[2], "V4": combo[3], "V5": combo[4], "ticker": t,
                         "lenses": "/".join(lv.loc[t, ["V1", "V2", "V3", "V4", "V5"]]), "verdict": vv[t],
                         "verdict_rule_two_exp": v2e[t]})
    return pd.DataFrame(rows)


# ================================================================== 主流程
def build() -> dict:
    I = load_inputs()
    L, C, D, R, s, long = I["L"], I["C"], I["D"], I["R"], I["s"], I["long"]
    pool_dir, extra_dir = I["pool_yf"], I["extra_yf"]
    out = {"inputs": I}

    base = base_lenses(L)
    base["verdict_recomputed"] = base.apply(lambda r: comp(r, "spec"), axis=1)
    base["verdict_orig"] = C.loc[TARGETS, "verdict"]
    assert (base["verdict_recomputed"] == base["verdict_orig"]).all(), "基准综合判定复现失败"
    out["base"] = base

    # (1) V1
    V1R = v1_readings(L)
    assert V1R["check_both_equals_orig"].all()
    out["V1R"] = V1R

    # (2) V2
    d = v2_frame(s)
    margin = primary_margin(R)
    # base_gm 是历史输出键；本期基准必须追随 valuation 按调整R²选出的主规格。
    # 另存固定毛利率变体，primary_margin 列明确实际口径，不能把营业利润率冒充毛利率。
    specs = {"base_gm": ["x_g", margin], "gross_margin": ["x_g", "gross_margin_ttm"],
             "op": ["x_g", "op_margin_ttm"], "growth_only": ["x_g"], "mean_only": []}
    fits = {k: fit_resid(d, "y", x) for k, x in specs.items()}
    base_resid = R["resid"]
    assert np.allclose(fits["base_gm"]["resid"].reindex(base_resid.index).values, base_resid.values, atol=1e-9)
    eb = ebitda_ttm(s, long)
    de = d.join(eb[["ev_ebitda"]])
    de["y_e"] = np.log(de["ev_ebitda"])
    fe = fit_resid(de, "y_e", ["x_g"])
    fe_gm = fit_resid(de, "y_e", ["x_g", "gross_margin_ttm"])
    v2e = pd.DataFrame({"y": de["y_e"], "x_g": de["x_g"], "ev_ebitda": de["ev_ebitda"],
                        "fit": fe["fit"], "resid": fe["resid"], "loo": fe["loo"], "cook": fe["cook"],
                        "resid_with_gm": fe_gm["resid"]}).join(eb[["ttm_ebitda_used", "ttm_ebitda_snapshot", "ebitda_note"]])
    v2e["verdict"] = v2e["resid"].map(v2_verdict)
    v2e["ebitda_margin"] = eb["ttm_ebitda_used"] / s.loc[POOL, "ttm_revenue"]
    de10 = de[v2e["ebitda_margin"].reindex(de.index) >= P["ebitda_min_margin"]]
    fe10 = fit_resid(de10, "y_e", ["x_g"])
    v2e["resid_m10"] = fe10["resid"]
    v2e["verdict_m10"] = v2e["resid_m10"].map(v2_verdict)
    de["ebitda_margin"] = v2e["ebitda_margin"].reindex(de.index)
    de15 = de[de["ebitda_margin"] >= P["ebitda_margin_main"]]
    fe15 = fit_resid(de15, "y_e", ["x_g"])
    v2e["in_m15"] = v2e.index.isin(fe15["idx"])
    v2e["fit_m15"] = fe15["fit"]
    v2e["resid_m15"] = fe15["resid"]
    v2e["loo_m15"] = fe15["loo"]
    v2e["verdict_m15"] = v2e["resid_m15"].map(v2_verdict)
    med_e = float(de["y_e"].dropna().median())
    v2e["ln_rel_median"] = de["y_e"] - med_e
    v2e["verdict_median"] = v2e["ln_rel_median"].map(v2_verdict)
    sweep = ebitda_sweep(de, fe)
    boot = {k: v2_bootstrap(d, x, P["boot_reps"], P["boot_seed"]) for k, x in
            {"base_gm": specs["base_gm"], "growth_only": specs["growth_only"]}.items()}
    ext, screen = extra_rows(extra_dir)
    G = group_table(s, pool_dir, ext)
    grp = group_compare(G)
    semi_pool = [t for t in POOL if pool_info(pool_dir, t).get("industry") == "Semiconductor Equipment & Materials"]
    ycheck = yf_method_check(pool_dir, s, semi_pool)
    V2V = pd.DataFrame(index=TARGETS)
    V2V["v2_base"] = base["V2"]
    V2V["resid_base"] = fits["base_gm"]["resid"].reindex(TARGETS)
    V2V["v2_op"] = fits["op"]["resid"].reindex(TARGETS).map(v2_verdict)
    V2V["resid_op"] = fits["op"]["resid"].reindex(TARGETS)
    V2V["v2_growth_only"] = fits["growth_only"]["resid"].reindex(TARGETS).map(v2_verdict)
    V2V["resid_growth_only"] = fits["growth_only"]["resid"].reindex(TARGETS)
    V2V["v2_mean_only"] = fits["mean_only"]["resid"].reindex(TARGETS).map(v2_verdict)
    V2V["resid_mean_only"] = fits["mean_only"]["resid"].reindex(TARGETS)
    V2V["v2_loo"] = fits["base_gm"]["loo"].reindex(TARGETS).map(v2_verdict)
    V2V["resid_loo"] = fits["base_gm"]["loo"].reindex(TARGETS)
    V2V["v2_ebitda"] = v2e["verdict"].reindex(TARGETS).fillna(NA)
    V2V["resid_ebitda"] = v2e["resid"].reindex(TARGETS)
    V2V["v2_ebitda_m10"] = v2e["verdict_m10"].reindex(TARGETS).fillna(NA)
    V2V["resid_ebitda_m10"] = v2e["resid_m10"].reindex(TARGETS)
    V2V["v2_ebitda_m15"] = v2e["verdict_m15"].reindex(TARGETS).fillna(NA)
    V2V["resid_ebitda_m15"] = v2e["resid_m15"].reindex(TARGETS)
    V2V["v2_ebitda_median"] = v2e["verdict_median"].reindex(TARGETS).fillna(NA)
    V2V["ln_rel_ebitda_median"] = v2e["ln_rel_median"].reindex(TARGETS)
    V2V["v2_group_reg_loo"] = grp["v2_group_reg_loo"].reindex(TARGETS)
    V2V["grp_reg_loo"] = grp["grp_reg_loo"].reindex(TARGETS)
    V2V["v2_group_median"] = grp["v2_group_median"].reindex(TARGETS)
    V2V["grp_ln_rel_evs"] = grp["grp_ln_rel_evs"].reindex(TARGETS)
    V2V["v2_group_reg"] = grp["v2_group_reg"].reindex(TARGETS)
    V2V["grp_reg_resid"] = grp["grp_reg_resid"].reindex(TARGETS)
    for k, b in boot.items():
        V2V[f"boot_{k}_share_exp"] = b["share_exp"].reindex(TARGETS)
        V2V[f"boot_{k}_share_neutral"] = b["share_neutral"].reindex(TARGETS)
        V2V[f"boot_{k}_share_cheap"] = b["share_cheap"].reindex(TARGETS)
        V2V[f"boot_{k}_p05"] = b["resid_p05"].reindex(TARGETS)
        V2V[f"boot_{k}_p95"] = b["resid_p95"].reindex(TARGETS)
    info_rows = []
    for k, f in list(fits.items()) + [("ebitda_growth", fe), ("ebitda_growth_gm", fe_gm), ("ebitda_growth_m10", fe10),
                                       ("ebitda_growth_m15", fe15)]:
        nx = 0 if f["res"] is None else len(f["res"]["names"]) - 1
        info_rows.append({"spec": k, "primary_margin": margin, "n": f["n"], "k_x": nx, "r2": f["r2"], "adj_r2": f["adj_r2"],
                          "f_test_p": f_test_p(f["r2"], f["n"], nx), "resid_sd": f["resid_sd"],
                          **{f"coef_{a}": b for a, b in f["coef"].items()}, **{f"p_{a}": b for a, b in f["p"].items()},
                          "thr_over_sd": P["v2_thr"] / f["resid_sd"]})
    out.update(V2V=V2V, v2_info=pd.DataFrame(info_rows), boot=boot, eb=eb, v2e=v2e, sweep=sweep, med_ev_ebitda=math.exp(med_e), G=G, grp=grp, ext=ext, screen=screen,
               ycheck=ycheck, fits=fits)

    # (3) V3
    v3b = v3_beta_variants(s, D, pool_dir)
    assert v3b["check_clip_equals_orig"].all()
    out["v3b"] = v3b

    # (4) V4、V5
    V45 = v4_v5(s, L)
    assert V45["check_v4_mean_equals_orig"].all()
    out["V45"] = V45

    # 透镜的“贵”率
    out["base_rates"] = pd.DataFrame([{"lens": k, "n_avail": int((base[k] != NA).sum()),
                                       "n_exp": int((base[k] == EXP).sum()), "n_cheap": int((base[k] == CHP).sum()),
                                       "share_exp": float((base[k] == EXP).sum() / max((base[k] != NA).sum(), 1))}
                                      for k in ["V1", "V2", "V3", "V4"]] +
                                     [{"lens": "V5", "n_avail": int((base["V5"] != NA).sum()),
                                       "n_exp": int((base["V5"] == "成立").sum()), "n_cheap": 0,
                                       "share_exp": float((base["V5"] == "成立").sum() / max((base["V5"] != NA).sum(), 1))}])

    # 变体
    cat, W = build_variants(base, V1R, V2V, v3b, V45)
    out["catalog"], out["W"] = cat, W
    FA = factorial(base, V1R, V2V, v3b, V45)
    out["FA"] = FA
    summ = FA.groupby("ticker")["verdict"].value_counts().unstack(fill_value=0).reindex(TARGETS).fillna(0).astype(int)
    for c in ["偏贵", "合理", "偏便宜", "数据不足"]:
        if c not in summ:
            summ[c] = 0
    summ["n_combos"] = summ[["偏贵", "合理", "偏便宜", "数据不足"]].sum(axis=1)
    summ["share_exp"] = summ["偏贵"] / summ["n_combos"]
    summ["base"] = base["verdict_orig"]
    summ["share_exp_rule_two_exp"] = FA.groupby("ticker")["verdict_rule_two_exp"].apply(lambda x: (x == "偏贵").mean()).reindex(TARGETS)
    out["FAS"] = summ

    # (5) 用户 ±15%
    FV = fair_values(s, L, C, D, R, v3b, grp, eb, v2e)
    out["FV"] = FV
    out["UB"] = user_band_summary(FV)
    out["FAM"] = family_summary(FV)
    out["MIX"] = mix_sensitivity(FV, out["FAM"])
    lv = []
    for t in FOCUS:
        f = FA[FA["ticker"] == t]
        for fac in ["V1", "V2", "V3", "V4", "V5"]:
            for lev, g in f.groupby(fac):
                lv.append({"ticker": t, "factor": fac, "level": lev, "n": len(g), "n_exp": int((g["verdict"] == "偏贵").sum()),
                           "share_exp": float((g["verdict"] == "偏贵").mean())})
    out["FLV"] = pd.DataFrame(lv)
    return out


# ================================================================== 报告
def pct(x, nd=0, sign=True) -> str:
    if not fin(x):
        return "无"
    return f"{x * 100:+.{nd}f}%" if sign else f"{x * 100:.{nd}f}%"


def num(x, nd=2) -> str:
    return f"{x:,.{nd}f}" if fin(x) else "无"


def md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df.itertuples(index=False):
        lines.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(lines)


def user_band_sentence(o: dict, t: str) -> str:
    """§0 与 §5 共用：用户 ±15% 口径下某只的家族读数与汇总方式敏感性（文字全部由数据生成）。"""
    FAM, MIX, UB = o["FAM"], o["MIX"], o["UB"]
    m, u = MIX.loc[t], UB.loc[t]
    fam = "、".join(f"{f} {pct(FAM.loc[t, f'{f}_over_median'])}（{FAM.loc[t, f'{f}_band']}）" for f in FAMILIES)
    n_dcf = int((FAM["绝对 DCF_band"] == OVER).sum())
    txt = (f"按用户 ±15% 口径：{u['n_est']} 种合理价估计中判高估 {u['n_over']} 种、合理 {u['n_fair']} 种、低估 {u['n_under']} 种；"
           f"按家族，{fam}（绝对 DCF 家族在 18 只中判高估 {n_dcf} 只，不区分名字）。"
           f"{len(MIXES)} 种汇总方式的中位数在 {pct(m['range_min'])} 至 {pct(m['range_max'])} 之间：10 种合并 {pct(m['all10'])}（{m['all10_band']}），"
           f"DCF 只留一种 {pct(m['one_dcf'])}（{m['one_dcf_band']}），不含 DCF {pct(m['no_dcf'])}（{m['no_dcf_band']}），"
           f"4 个家族中位数的中位数 {pct(m['fam4'])}（{m['fam4_band']}），不含 DCF 的 3 个家族中位数的中位数 {pct(m['fam3'])}（{m['fam3_band']}），"
           f"逐个去掉一种估计 {pct(m['loo_min'])} 至 {pct(m['loo_max'])}。")
    if m["robust"]:
        txt += f"每种汇总方式都判“{m['robust_band']}”，这个结论不依赖估计组合。"
    else:
        gap = min(abs(m["all10"] - P["band"]), abs(m["all10"] + P["band"])) * 100
        txt += (f"10 种合并的结果离 ±15% 门槛只有 {gap:.1f} 个百分点；判定在{m['bands_seen']}之间摇摆，取决于用哪些估计，"
                f"不能报为单一的“{m['all10_band']}”（与 10 种合并结果不同的汇总方式：{m['flip_mixes']}）。")
    return txt


def render(o: dict) -> str:
    base, V1R, V2V, v3b, V45, FV, UB = o["base"], o["V1R"].set_index("ticker"), o["V2V"], o["v3b"], o["V45"], o["FV"], o["UB"]
    L, s, C = o["inputs"]["L"], o["inputs"]["s"], o["inputs"]["C"]
    cat, W, FAS, FA = o["catalog"], o["W"], o["FAS"], o["FA"]
    info = o["v2_info"].set_index("spec")
    A = []
    a = A.append
    a(f"# ENTG、FORM 估值判定的方法检讨（{ASOF_D} 收盘）")
    a("")
    a("由 `src/cc14/sell/recheck/method.py` 生成，数字全部来自脚本与 CSV。检讨对象是 `research/cc14/sell/valuation/` 的综合规则"
      "（`research/cc14/sell/SPEC.md` v0.2 §2）。每一种改法同时用于 18 只，不只改 ENTG、FORM。研究用途，不下单。")
    a("")

    # ---------------- 结论
    fs = FAS
    nE = {t: int(fs.loc[t, "偏贵"]) for t in FOCUS}
    nC = int(fs.loc["ENTG", "n_combos"])
    single_flip = {t: [k for k in W.columns if not k.endswith("__lens") and k != "base" and W.loc[t, k] != W.loc[t, "base"]]
                   for t in TARGETS}
    a("## 0. 结论")
    a("")
    for t in FOCUS:
        defs = cat.set_index("key")
        flips = single_flip[t]
        fd = [k for k in flips if defs.loc[k, "defensible"].startswith("是")]
        fn = [k for k in flips if not defs.loc[k, "defensible"].startswith("是")]
        ub = UB.loc[t]
        a(f"- **{t}**：原判定“{base.loc[t, 'verdict_orig']}”（V1 {base.loc[t, 'V1']}、V2 {base.loc[t, 'V2']}、V3 {base.loc[t, 'V3']}、"
          f"V4 {base.loc[t, 'V4']}、V5 {base.loc[t, 'V5']}）。"
          f"单项改法中，可辩护且会改变结论的：{('、'.join(f'{defs.loc[k, 'label']}（→{W.loc[t, k]}）' for k in fd)) or '无'}；"
          f"不属可辩护、但会改变结论的：{('、'.join(f'{defs.loc[k, 'label']}（→{W.loc[t, k]}）' for k in fn)) or '无'}。"
          f"可辩护改法的全因子组合 {nC} 种中，判“偏贵”的 {nE[t]} 种（{nE[t] / nC:.0%}）。"
          + user_band_sentence(o, t))
    MIX = o["MIX"]
    rb = {b: [t for t in TARGETS if MIX.loc[t, "robust"] and MIX.loc[t, "robust_band"] == b] for b in [OVER, FAIR, UNDER]}
    nr = [t for t in TARGETS if not MIX.loc[t, "robust"]]
    a(f"- 用户 ±15% 口径对 18 只的同一处理（§5）：在 {len(MIXES)} 种汇总方式下判定都相同的，高估 {'、'.join(rb[OVER]) or '无'}；"
      f"合理 {'、'.join(rb[FAIR]) or '无'}；低估 {'、'.join(rb[UNDER]) or '无'}。判定取决于用哪些估计的：{'、'.join(nr) or '无'}。")
    a("")
    # 同一改法对其余 16 只的连带影响
    others = [t for t in TARGETS if t not in FOCUS]
    for t in FOCUS:
        f = FA[FA["ticker"] == t]
        lens_cols = f["lenses"].str.split("/", expand=True)
        lens_cols.columns = ["V1", "V2", "V3", "V4", "V5"]
        const = {c: lens_cols[c].iloc[0] for c in lens_cols if lens_cols[c].nunique() == 1}
        varying = [c for c in ["V1", "V2", "V3", "V4"] if c not in const]
        sh = FAS.loc[t, "share_exp"]
        txt = f"- {t} 复核：在全部 {nC} 种可辩护组合中，"
        txt += ("、".join(f"{c} 恒为“{v}”" for c, v in const.items()) + "；") if const else ""
        if sh == 0:
            txt += "没有一种组合判偏贵，原判定“合理”对规则读法是稳健的。"
        else:
            n_e = sum(1 for c in ["V1", "V2", "V3", "V4"] if const.get(c) == EXP)
            need = 3 - n_e
            if const.get("V5") == "不成立":
                txt += f"V5 不成立，所以 {t} 判偏贵当且仅当 {'、'.join(varying)} 中至少 {need} 项为“贵”。"
            else:
                txt += f"判偏贵的占 {sh:.0%}。"
            lv = o["FLV"][o["FLV"]["ticker"] == t]
            hi = lv[lv["share_exp"] >= 2 / 3]
            lo = lv[lv["share_exp"] <= 1 / 3]
            txt += (f"判偏贵占比 ≥ 2/3 的取值：{'、'.join(f'{r.factor}={r.level}（{r.share_exp:.0%}）' for r in hi.itertuples()) or '无'}；"
                    f"≤ 1/3 的取值：{'、'.join(f'{r.factor}={r.level}（{r.share_exp:.0%}）' for r in lo.itertuples()) or '无'}。"
                    "结论取决于规格未写定的读法，原判定“合理”不是稳健结论。")
        a(txt)
    a("")
    a("同一改法对其余 16 只的影响（只列可辩护、且使 ENTG 或 FORM 结论改变的改法）：")
    a("")
    keys_focus = sorted({k for t in FOCUS for k in single_flip[t] if cat.set_index("key").loc[k, "defensible"].startswith("是")},
                        key=lambda k: list(cat["key"]).index(k))
    for k in keys_focus:
        ch = [f"{t}（{W.loc[t, 'base']}→{W.loc[t, k]}）" for t in others if W.loc[t, k] != W.loc[t, "base"]]
        a(f"- {cat.set_index('key').loc[k, 'label']}：其余 16 只中改变的 {len(ch)} 只" + (f"：{'、'.join(ch)}" if ch else "") + "。")
    a("")

    # ---------------- 1. V1
    a("## 1. V1：两项都满足，还是任一项满足")
    a("")
    a("SPEC §2 原文：“EV/Sales（TTM）与 P/E（TTM，盈利为正时）相对本股过去 5 年（时点一致，按 SEC 申报日）的分位。"
      "分位 ≥ 80% 且高于 5 年中位数 50% 以上 → 贵。”")
    a("")
    a("- 句中的“且”连接的是同一指标的两个条件（分位 ≥ 80%，相对中位数 ≥ +50%），不是连接两个指标。两个指标之间只有“与”，"
      "规格没有说两项如何合成为一个 V1 判定。按字面，“两项都满足”和“任一项满足”都不违背原文；原实现取前者为主规则，"
      "把后者列为稳健性（VALUATION.md §0）。")
    a("- “盈利为正时”说明 P/E 是可缺的一项：亏损公司只按 EV/Sales 判。按“两项都满足”，盈利为正反而让判贵更难"
      "（多一道门槛）；按“任一项满足”，盈利为正让判贵更容易（多一次机会）。两种读法各自有一个方向的不对称；"
      "“两项平均”没有这个问题。")
    a("")
    t1 = []
    for t in TARGETS:
        r = V1R.loc[t]
        t1.append([t, f"{num(r['evs_pct'], 0)} / {pct(r['evs_vs_median'])}", r["evs_verdict"],
                   f"{num(r['pe_pct'], 1)} / {pct(r['pe_vs_median'], 1)}" if r["pe_verdict"] != NA else f"无（{r['pe_note']}）",
                   r["pe_verdict"], r["v1_both"], r["v1_either"], r["v1_evs_only"], r["v1_avg"], r["v1_pe_first"]])
    a(md_table(pd.DataFrame(t1, columns=["代码", "EV/Sales 分位 / 相对中位数", "EV/Sales", "P/E 分位 / 相对中位数", "P/E",
                                         "两项都满足（原）", "任一项", "只看 EV/Sales", "两项平均", "盈利时只看 P/E"])))
    a("")
    for t in FOCUS:
        r = V1R.loc[t]
        a(f"- {t}：EV/Sales 处在 {num(r['evs_pct'], 1)} 分位、相对中位数 {pct(r['evs_vs_median'], 1)}；"
          f"P/E 处在 {num(r['pe_pct'], 1)} 分位、相对中位数 {pct(r['pe_vs_median'], 1)}。两项平均：分位 {num(r['avg_pct'], 1)}，"
          f"相对中位数（几何平均） {pct(r['avg_vs_median_geo'], 1)}，判“{r['v1_avg']}”。")
    fl = [t for t in TARGETS if V1R.loc[t, "v1_either"] != V1R.loc[t, "v1_both"]]
    fa = [t for t in TARGETS if V1R.loc[t, "v1_avg"] != V1R.loc[t, "v1_both"]]
    a(f"- 改成“任一项满足”，V1 改变的名字：{'、'.join(fl) or '无'}；改成“两项平均”：{'、'.join(fa) or '无'}。")
    a(f"- FORM 的 TTM P/E {num(L.loc['FORM', 'v1_pe_cur'], 1)} 倍、NTM P/E {num(s.loc['FORM', 'pe_ntm_local'], 1)} 倍：TTM 盈利仍在快速上升期，"
      f"TTM P/E 的分位受低基数影响，这是 P/E 一项刚好低于 80 分位的背景。ENTG 的 TTM 净利润只有营业利润的 "
      f"{num(L.loc['ENTG', 'v1_ni_over_op'], 2)} 倍（利息负担），P/E 高于 EV/Sales 的读数。")
    a("")

    # ---------------- 2. V2
    ib, ig, im, ie = info.loc["base_gm"], info.loc["growth_only"], info.loc["mean_only"], info.loc["ebitda_growth"]
    a("## 2. V2：29 只回归有多少信息")
    a("")
    margin = ib['primary_margin']
    margin_label = '毛利率' if margin == 'gross_margin_ttm' else '营业利润率'
    a(f"- 主规格（ln EV/NTM 营收 对 ln(1+NTM 增速) 与{margin_label}）：n = {int(ib['n'])}，R² = {num(ib['r2'], 3)}，调整 R² = {num(ib['adj_r2'], 3)}，"
      f"整体 F 检验 p = {num(ib['f_test_p'], 3)}；{margin_label}系数 {num(ib['coef_'+margin], 3)}（p = {num(ib['p_'+margin], 3)}），"
      f"增速系数 {num(ib['coef_x_g'], 3)}（p = {num(ib['p_x_g'], 3)}）。残差标准差 {num(ib['resid_sd'], 3)}，阈值 0.30 只是 "
      f"{num(ib['thr_over_sd'], 2)} 个标准差。")
    a(f"- 只与 29 只平均水平比（不回归）的残差标准差 {num(im['resid_sd'], 3)}。回归把离散度只降了 "
      f"{pct(1 - ib['resid_sd'] / im['resid_sd'], 1, sign=False)}：V2 的判定基本等于“EV/NTM 营收相对 29 只平均水平”。")
    a(f"- 当期主规格使用{margin_label}；其系数与显著性以上表为准，不沿用过去毛利率系数为负的描述。"
      f"去掉利润率、只用增速：调整 R² = {num(ig['adj_r2'], 3)}。输出键 base_gm 为历史兼容名称，实际主规格登记在 primary_margin 列。")
    sw = o["sweep"].set_index("sample")
    v2e = o["v2e"]
    s0 = sw.iloc[0]
    s15 = sw.loc[f"EBITDA 利润率 ≥ {P['ebitda_margin_main']:.0%}"]
    low = [t for t in s15["dropped_vs_ebitda_pos"].split()]
    swm = sw[sw["margin_min"].notna()]
    a(f"- EV/EBITDA 版（ln EV/TTM EBITDA 对 ln(1+NTM 增速)）。EBITDA > 0 的 {int(s0['n'])} 只：调整 R² = {num(s0['adj_r2'], 3)}，"
      f"斜率 {num(s0['slope_x_g'], 3)}（p = {num(s0['p_x_g'], 3)}）。这个较高的 R² 是机械的：{'、'.join(low)} 的 EBITDA 利润率只有 "
      + "、".join(f"{pct(v2e.loc[t, 'ebitda_margin'], 1, sign=False)}" for t in low)
      + "，EV/EBITDA 被接近 0 的分母放大到 " + "、".join(f"{num(v2e.loc[t, 'ev_ebitda'], 0)}" for t in low)
      + f" 倍，而它们的增速又高，几个点就拉出了正斜率。按 EBITDA 利润率收紧样本（v2_ebitda_sweep.csv）："
      + "；".join(f"≥ {r.margin_min:.0%}（{int(r.n)} 只，去掉 {r.dropped_vs_ebitda_pos.replace(' ', '、')}）调整 R² {num(r.adj_r2, 3)}、"
                 f"斜率 {num(r.slope_x_g, 2)}（p = {num(r.p_x_g, 2)}）" for r in swm.itertuples())
      + f"。利润率 ≥ {P['ebitda_margin_main']:.0%} 正好去掉这 {len(low)} 只，此时增速对 EV/EBITDA 没有解释力，"
      f"EV/EBITDA 版与主规格（调整 R² {num(ib['adj_r2'], 3)}）一样，实际是在和同业平均水平比，并不携带更多信息。")
    for t in FOCUS:
        rs = "、".join(f"{'全部样本' if not fin(r.margin_min) else f'利润率 ≥ {r.margin_min:.0%}'} {num(getattr(r, f'{t}_resid'), 3)}（{getattr(r, f'{t}_verdict')}）"
                      for r in sw[sw.index != "EBITDA > 0，只比中位数"].itertuples())
        mr = sw.loc["EBITDA > 0，只比中位数"]
        a(f"  - {t}（EBITDA 利润率 {pct(v2e.loc[t, 'ebitda_margin'], 1, sign=False)}，EV/EBITDA {num(v2e.loc[t, 'ev_ebitda'], 1)} 倍）：残差为{rs}；"
          f"与 EBITDA > 0 全体中位数 {num(mr['median_ev_ebitda'], 1)} 倍的 ln 比 {num(mr[f'{t}_resid'], 3)}（{mr[f'{t}_verdict']}）。")
    vs = {t: set(sw[f"{t}_verdict"]) - {NA} for t in FOCUS}
    a("  - " + "；".join(
        (f"{t} 在 EV/EBITDA 视角下的“贵”稳健（每个可判定的样本都判贵）" if vs[t] == {EXP} else
         f"{t} 在 EV/EBITDA 视角下的“贵”不稳健（只有含杠杆点的样本判贵，其余为{'/'.join(sorted(vs[t] - {EXP}))}）" if EXP in vs[t] else
         f"{t} 在 EV/EBITDA 视角下不判贵") for t in FOCUS) + "。")
    enote = o["eb"]["ebitda_note"]
    for t, nt in enote[enote != ""].items():
        a(f"  - {t}：{nt}。")
    a(f"- 自助法（29 只有放回抽样 {P['boot_reps']} 次、重拟合）：见下表“自助法判贵/中性/便宜比例”。")
    a("")
    t2 = []
    for t in TARGETS:
        r = V2V.loc[t]
        t2.append([t, f"{num(r['resid_base'], 2)}（{r['v2_base']}）",
                   f"{num(r['boot_base_gm_p05'], 2)} 至 {num(r['boot_base_gm_p95'], 2)}",
                   f"{r['boot_base_gm_share_exp']:.0%}/{r['boot_base_gm_share_neutral']:.0%}/{r['boot_base_gm_share_cheap']:.0%}",
                   f"{num(r['resid_op'], 2)}（{r['v2_op']}）", f"{num(r['resid_growth_only'], 2)}（{r['v2_growth_only']}）",
                   f"{num(r['resid_mean_only'], 2)}（{r['v2_mean_only']}）", f"{num(r['resid_loo'], 2)}（{r['v2_loo']}）",
                   f"{num(r['resid_ebitda'], 2)}（{r['v2_ebitda']}）",
                   f"{num(r['resid_ebitda_m10'], 2)}（{r['v2_ebitda_m10']}）",
                   f"{num(r['resid_ebitda_m15'], 2)}（{r['v2_ebitda_m15']}）",
                   f"{num(r['ln_rel_ebitda_median'], 2)}（{r['v2_ebitda_median']}）",
                   f"{num(r['grp_ln_rel_evs'], 2)}（{r['v2_group_median']}）", f"{num(r['grp_reg_resid'], 2)}（{r['v2_group_reg']}）",
                   f"{num(r['grp_reg_loo'], 2)}（{r['v2_group_reg_loo']}）"])
    a(md_table(pd.DataFrame(t2, columns=["代码", "原残差（判定）", "自助法 90% 区间", "自助法判贵/中性/便宜比例", "营业利润率版", "只用增速",
                                         "只比平均", "留一", "EV/EBITDA 全部（杠杆点驱动）", "EV/EBITDA（利润率 ≥ 10%）",
                                         "EV/EBITDA（利润率 ≥ 15%）", "EV/EBITDA 中位数 ln 比", "同组中位数 ln 比", "同组回归",
                                         "同组回归（留一）"])))
    a("")
    a("EV/EBITDA 各版本中，不在样本内的名字（EBITDA ≤ 0 或利润率低于门槛）在单项改法与全因子组合里沿用原 V2。")
    a("")
    grp, G, ext, scr, yc = o["grp"], o["G"], o["ext"], o["screen"], o["ycheck"]
    semi = grp.loc["ENTG", "industry"]
    mem = G[G["industry"] == semi]
    a(f"同行业组：yfinance industry 字段。ENTG、FORM 都属 “{semi}”。29 只中同组的：{'、'.join(t for t in mem.index if mem.loc[t, 'in_pool29'])}；"
      f"新抓候选 {len(EXTRA_CANDIDATES)} 只（{'、'.join(EXTRA_CANDIDATES)}），按 industry 相同、财报币种美元、市值 ≥ 10 亿美元纳入 "
      f"{int(scr['included'].sum()) if len(scr) else 0} 只：{'、'.join(scr[scr['included']]['ticker']) if len(scr) else '无'}。"
      f"未纳入的原因见 group_extra_candidates.csv。组内回归 n = {num(grp.loc['ENTG', 'grp_reg_n'], 0)}，调整 R² = {num(grp.loc['ENTG', 'grp_reg_adj_r2'], 3)}，"
      f"增速系数 {num(grp.loc['ENTG', 'grp_reg_coef_g'], 3)}，毛利率系数 {num(grp.loc['ENTG', 'grp_reg_coef_gm'], 3)}。")
    a("")
    if len(yc):
        a("来源混用的核对（同一 yfinance 算法用于池内同组名字，与 snapshot 比较）："
          + "；".join(f"{r.ticker} EV/NTM 营收 {pct(r.diff_evs, 1)}、NTM P/E {pct(r.diff_pe, 1)}" for r in yc.itertuples()) + "。")
        a("")
    gm = mem.sort_values("ev_ntm_sales", ascending=False)
    t3 = [[t, "是" if gm.loc[t, "in_pool29"] else "否", num(gm.loc[t, "ev_ntm_sales"], 1), pct(gm.loc[t, "ntm_rev_growth"]),
           pct(gm.loc[t, "gross_margin_ttm"], 1, sign=False), num(gm.loc[t, "pe_ntm"], 1)] for t in gm.index]
    a(md_table(pd.DataFrame(t3, columns=["代码", "在 29 只中", "EV/NTM 营收", "NTM 营收增速", "毛利率", "NTM P/E"])))
    a("")
    for t in FOCUS:
        g = grp.loc[t]
        a(f"- {t}：EV/NTM 营收 {num(G.loc[t, 'ev_ntm_sales'], 2)}，同组其他 {int(g['n_others'])} 只中位数 {num(g['grp_evs_median'], 2)}，"
          f"ln 比 {num(g['grp_ln_rel_evs'], 2)}（{g['v2_group_median']}）；NTM P/E {num(G.loc[t, 'pe_ntm'], 1)}，同组中位数 "
          f"{num(g['grp_pe_median'], 1)}，ln 比 {num(g['grp_ln_rel_pe'], 2)}；组内回归残差 {num(g['grp_reg_resid'], 2)}（{g['v2_group_reg']}），"
          f"留一 {num(g['grp_reg_loo'], 2)}；EV/EBITDA（利润率 ≥ {P['ebitda_margin_main']:.0%}）残差 {num(V2V.loc[t, 'resid_ebitda_m15'], 3)}"
          f"（{V2V.loc[t, 'v2_ebitda_m15']}），EV/EBITDA 中位数 ln 比 {num(V2V.loc[t, 'ln_rel_ebitda_median'], 3)}（{V2V.loc[t, 'v2_ebitda_median']}）。")
    a("")

    # ---------------- 3. V3
    a("## 3. V3：β 截到 2.0")
    a("")
    a("WACC = r + β × 5%（下限 9%），r = 10 年期美债。截到 2.0 只会降低 β 高于 2 的名字的 WACC，使 g* 变低、更不容易判贵；"
      "所以对 ENTG、FORM，截断的方向是偏向“合理”的，不截断只会更贵。真正决定 V3 的是 WACC 的水平：")
    a("")
    t4 = []
    for t in TARGETS:
        r = v3b.loc[t]
        t4.append([t, f"{num(r['beta_raw'], 2)} / {num(r['beta_clip'], 2)} / {num(r['beta_yf'], 2)} / {num(r['beta_blume_used'], 2)}",
                   f"{pct(r['wacc_clip'], 1, sign=False)} / {pct(r['wacc_raw'], 1, sign=False)} / {pct(r['wacc_yf'], 1, sign=False)} / {pct(r['wacc_blume'], 1, sign=False)}",
                   f"{pct(r['gstar_clip'], 1, sign=False)} / {pct(r['gstar_raw'], 1, sign=False)} / {pct(r['gstar_yf'], 1, sign=False)} / {pct(r['gstar_blume'], 1, sign=False)}",
                   pct(r["g_cons"], 1, sign=False), f"{r['v3_clip']} / {r['v3_raw']} / {r['v3_yf']} / {r['v3_blume']}",
                   pct(r["wacc_flip_to_neutral"], 1, sign=False),
                   f"{num(r['dcf_px_clip'])} / {num(r['dcf_px_yf'])}"])
    a(md_table(pd.DataFrame(t4, columns=["代码", "β 原始/截断/yf/Blume", "WACC 截断/原始/yf/Blume", "g* 截断/原始/yf/Blume", "一致预期增速",
                                         "V3 截断/原始/yf/Blume", "V3 转中性所需 WACC 低于", "一致预期 DCF 价 截断/yf"])))
    a("")
    br = o["base_rates"].set_index("lens")
    a(f"V3 在 18 只中判“贵”的 {int(br.loc['V3', 'n_exp'])} 只（可判定 {int(br.loc['V3', 'n_avail'])} 只）：在 15% 左右的 WACC 下，"
      "凡是一致预期增速明显高于终值增长的名字几乎都会判贵，V3 区分度低。")
    for t in FOCUS:
        r = v3b.loc[t]
        a(f"- {t}：WACC 需低于 {pct(r['wacc_flip_to_neutral'], 1, sign=False)}，V3 才会变“中性”；yfinance β {num(r['beta_yf'], 2)} 时 WACC "
          f"{pct(r['wacc_yf'], 1, sign=False)}，g* {pct(r['gstar_yf'], 1, sign=False)}，V3“{r['v3_yf']}”（规则：{r['v3_rule_yf']}）。")
    a("")

    # ---------------- 4. V4、V5
    a("## 4. V4 与 V5 的阈值")
    a("")
    t5 = []
    for t in TARGETS:
        r = V45.loc[t]
        t5.append([t, num(r["price"]), f"{num(r['pt_mean'])} / {num(r['pt_median'])}", f"{num(r['pt_low'])} 至 {num(r['pt_high'])}",
                   num(r["pt_n"], 0), f"{num(r['px_over_mean'], 3)} / {num(r['px_over_median'], 3)}", f"{r['v4_mean']} / {r['v4_median']}",
                   num(r["v5_ratio"], 3), pct(r["v5_ret252"]), f"{r['v5_base']} / {r['v5_1.35']} / {r['v5_1.30']}"])
    a(md_table(pd.DataFrame(t5, columns=["代码", "现价", "目标价 平均/中位", "目标价范围", "分析师数", "现价÷目标价 平均/中位", "V4 平均/中位",
                                         "现价÷200 日线", "252 日涨幅", "V5 1.40/1.35/1.30"])))
    a("")
    for t in FOCUS:
        r = V45.loc[t]
        a(f"- {t}：平均目标价 {num(r['pt_mean'])}、中位数 {num(r['pt_median'])}，最低 {num(r['pt_low'])}；现价相对平均 {num(r['px_over_mean'], 3)}、"
          f"相对中位 {num(r['px_over_median'], 3)}，V4 由平均判“{r['v4_mean']}”，由中位判“{r['v4_median']}”。V5：现价 ÷ 200 日均线 {num(r['v5_ratio'], 3)}，"
          f"252 日涨幅 {pct(r['v5_ret252'])}，1.40 阈值下“{r['v5_base']}”，1.35 下“{r['v5_1.35']}”。")
    fl4 = [t for t in TARGETS if V45.loc[t, "v4_median"] != V45.loc[t, "v4_mean"]]
    fl5 = [t for t in TARGETS if V45.loc[t, "v5_1.35"] != V45.loc[t, "v5_base"]]
    a(f"- 改用中位目标价，V4 改变的名字：{'、'.join(fl4) or '无'}。V5 阈值降到 1.35，V5 改变的名字：{'、'.join(fl5) or '无'}。"
      "1.40 是事先写定的阈值，没有依据事后改成 1.35；FORM 的 1.374 只说明它处在边界上。")
    a("")

    # ---------------- 5. 用户口径
    a("## 5. 用户 09-28 的口径：现价相对基准合理价 ±15%")
    a("")
    a("高估幅度 = 现价 ÷ 合理价 − 1；≥ +15% 高估，≤ −15% 低估。目标价与现价按报价口径比较，其余按估值口径（只有 TSM 两者不同）。"
      "F0 是 F1、F2 的中点，汇总时不重复计入；F8x 是上一版的 F8（EBITDA > 0 全部名字的 EV/EBITDA 回归，由杠杆点驱动，见 §2），"
      f"只作对照，不计入汇总。现在的 F8 只用 EBITDA 利润率 ≥ {P['ebitda_margin_main']:.0%} 的样本，利润率低于门槛的名字没有 F8。")
    a("")
    for t in FOCUS:
        f = FV[FV["ticker"] == t]
        a(f"**{t}**")
        a("")
        a(md_table(pd.DataFrame([[r.estimator, r.label, num(r.fair), num(r.price_cmp), pct(r.over), r.band, r.note]
                                  for r in f.itertuples()], columns=["估计", "方法", "合理价", "现价", "高估幅度", "±15% 判定", "说明"])))
        a("")
    t6 = []
    for t in TARGETS:
        u = UB.loc[t]
        t6.append([t, int(u["n_est"]), f"{int(u['n_over'])}/{int(u['n_fair'])}/{int(u['n_under'])}", pct(u["over_median"]), u["band_median"],
                   f"{pct(u['over_min'])} 至 {pct(u['over_max'])}", u["band_orig_mid"], base.loc[t, "verdict_orig"], u["user_0928"]])
    a("18 只同样处理（10 种合并取中位数）：")
    a("")
    a(md_table(pd.DataFrame(t6, columns=["代码", "估计数", "高估/合理/低估", "高估幅度中位数（10 种合并）", "中位数判定", "范围", "原区间中点判定",
                                         "原综合", "用户 09-28"])))
    a("")
    FAM = o["FAM"]
    a("按估计方法的家族分组（家族内取中位数）。同业相对：F1、F6、F7、F8；分析师目标价：F4、F5；绝对 DCF：F2、F3；本股历史倍数：F9、F10。")
    a("")
    t8 = [[t] + [f"{pct(FAM.loc[t, f'{fam}_over_median'])}（{FAM.loc[t, f'{fam}_band']}）" for fam in FAMILIES] for t in TARGETS]
    cnt = ["18 只中判高估的个数"] + [f"{int((FAM[f'{fam}_band'] == OVER).sum())} / 可判定 {int((FAM[f'{fam}_band'] != NA).sum())}"
                                    for fam in FAMILIES]
    a(md_table(pd.DataFrame(t8 + [cnt], columns=["代码"] + FAMILIES)))
    a("")
    a(f"- 绝对 DCF 家族在 18 只中判高估 {int((FAM['绝对 DCF_band'] == OVER).sum())} 只，本股历史倍数家族判高估 "
      f"{int((FAM['本股历史倍数_band'] == OVER).sum())} 只（可判定 {int((FAM['本股历史倍数_band'] != NA).sum())} 只），"
      f"分析师目标价家族判高估 {int((FAM['分析师目标价_band'] == OVER).sum())} 只：前两类几乎把所有名字判高估，后一类几乎从不判高估"
      f"（目标价普遍高于现价），三类单独用来区分 18 只的作用都有限。同业相对家族判高估 {int((FAM['同业相对_band'] == OVER).sum())} 只，分布最分散。")
    a("")
    MIX = o["MIX"]
    a(f"汇总结果对“用哪些估计”是否敏感：10 种合并时，绝对 DCF 家族占 2 种，而它在 18 只中判高估 {int((FAM['绝对 DCF_band'] == OVER).sum())} 只；"
      "家族之间权重怎么分、去不去掉一种估计，都可能让靠近 ±15% 的名字换档。下表把同一组汇总方式用于 18 只（user_band_mix.csv）：")
    a("")
    t10 = []
    for t in TARGETS:
        m = MIX.loc[t]
        t10.append([t] + [f"{pct(m[k])}（{m[f'{k}_band']}）" for k, _ in MIXES] + [m["robust_band"]])
    a(md_table(pd.DataFrame(t10, columns=["代码"] + [lab for _, lab in MIXES] + ["判定"])))
    a("")
    for t in FOCUS:
        a(f"- {t}：" + user_band_sentence(o, t))
    n_over_mid = int((UB["band_orig_mid"] == OVER).sum())
    over10 = [t for t in TARGETS if UB.loc[t, "band_median"] == OVER]
    rob = [t for t in over10 if MIX.loc[t, "robust"]]
    frag = [t for t in over10 if not MIX.loc[t, "robust"]]
    a(f"- 原合理价区间中点套 ±15%，18 只中判高估的 {n_over_mid} 只。原区间中点由 V3 一致预期 DCF 价拉低（15% 左右的 WACC），"
      "对多数名字都给出高估，区分度低。")
    a(f"- 10 种合并取中位数，判高估的 {len(over10)} 只：{'、'.join(over10) or '无'}。其中每种汇总方式都判高估的 {len(rob)} 只："
      f"{'、'.join(rob) or '无'}；换一种汇总方式就不再判高估的 {len(frag)} 只：{'、'.join(frag) or '无'}。")
    a("")

    # ---------------- 6. 变体表
    a("## 6. 变体表（18 只）")
    a("")
    a("### 6.1 单项改法")
    a("")
    a("每次只改一项，其余为原判定；“可辩护”一栏说明该改法是否属于规格文字允许的读法或常用做法。")
    a("")
    keys = list(cat["key"])
    hdr = ["改法", "可辩护"] + TARGETS
    rows = []
    for k in keys:
        c = cat.set_index("key").loc[k]
        rows.append([c["label"], c["defensible"]] + [("**" + W.loc[t, k] + "**") if (k != "base" and W.loc[t, k] != W.loc[t, "base"])
                                                     else W.loc[t, k] for t in TARGETS])
    a(md_table(pd.DataFrame(rows, columns=hdr)))
    a("")
    a("粗体为相对原判定改变的格。")
    a("")
    a("### 6.2 可辩护改法的全因子组合")
    a("")
    combos = FA[["V1", "V2", "V3", "V4", "V5"]].drop_duplicates()
    a(f"V1（两项都满足、任一项、两项平均）× V2（原、营业利润率、只用增速、EV/EBITDA（利润率 ≥ 15%）、同组中位数、同组回归）× V3（β 截断、原始、yfinance、Blume）"
      f"× V4（平均、中位、贵不计）× V5（1.40、不计），共 {len(combos)} 种。每只判各结论的组合数：")
    a("")
    t7 = [[t, base.loc[t, "verdict_orig"], int(FAS.loc[t, "偏贵"]), int(FAS.loc[t, "合理"]), int(FAS.loc[t, "偏便宜"]),
           int(FAS.loc[t, "数据不足"]), f"{FAS.loc[t, 'share_exp']:.0%}", f"{FAS.loc[t, 'share_exp_rule_two_exp']:.0%}"] for t in TARGETS]
    a(md_table(pd.DataFrame(t7, columns=["代码", "原判定", "偏贵", "合理", "偏便宜", "数据不足", "偏贵占比",
                                         "参考：综合改为“≥ 2 项贵”时偏贵占比"])))
    a("")
    n0 = int((FAS["share_exp"] > 0).sum())
    n1 = int((FAS["share_exp_rule_two_exp"] > 0).sum())
    nw = [t for t in TARGETS if FAS.loc[t, "share_exp"] == 0 and FAS.loc[t, "share_exp_rule_two_exp"] > 0]
    a(f"最后一列改变了规格的计票门槛（不属可辩护的读法），只作说明：门槛降到 2 项后，偏贵占比大于 0 的名字由 {n0} 只增加到 {n1} 只"
      f"（新增 {'、'.join(nw) or '无'}），改规则的影响不只落在 ENTG、FORM 上。")
    a("")
    FLV = o["FLV"]
    a("按单个因素的取值看判“偏贵”的比例（其余因素遍历）：")
    a("")
    t9 = []
    for (fac, lev), g in FLV.groupby(["factor", "level"], sort=False):
        t9.append([fac, lev] + [f"{g[g['ticker'] == t]['share_exp'].iloc[0]:.0%}（{int(g[g['ticker'] == t]['n_exp'].iloc[0])}/{int(g[g['ticker'] == t]['n'].iloc[0])}）"
                                for t in FOCUS])
    a(md_table(pd.DataFrame(t9, columns=["因素", "取值"] + FOCUS)))
    a("")
    for t in FOCUS:
        f = FA[FA["ticker"] == t]
        ex = f[f["verdict"] == "偏贵"]
        if len(ex):
            need = {c: ex[c].value_counts().to_dict() for c in ["V1", "V2", "V3", "V4", "V5"]}
            a(f"- {t} 判“偏贵”的 {len(ex)} 种组合，各项取值的分布：" +
              "；".join(f"{c} " + "、".join(f"{k} {v}" for k, v in need[c].items()) for c in need) + "。")
        else:
            a(f"- {t}：没有一种组合判“偏贵”。")
    a("")

    # ---------------- 7. 局限
    a("## 7. 局限")
    a("")
    ex = o["ext"]
    dmax = float((ex["price"] / ex["close_asof"] - 1).abs().max()) if len(ex) else np.nan
    a(f"- 同组同业新抓的名字用 yfinance 的 EV 与一致预期，池内名字用 snapshot（SEC 口径）；核对见 §2。新抓名字的现价与 {ASOF_S} 收盘的最大相对差 {dmax:.1e}"
      f"（抓取在 {ASOF_S} 收盘后、下一交易日之前），EV 为抓取时 yfinance 的值。")
    a("- yfinance 的 industry 分类有噪声：同组里有封测（AMKR）、子系统（ICHR、UCTT）与芯片设计（AMBA）；同组中位数与组内回归对 ENTG 给出相反方向的读数，说明组成对结果有影响。")
    a("- 同组回归与同组中位数只对 industry 组内其他成员 ≥ 5（回归 ≥ 10）的名字生效；其余名字在这些改法下沿用原 V2。")
    sw = o["sweep"].set_index("sample")
    k15, k12, km = f"EBITDA 利润率 ≥ {P['ebitda_margin_main']:.0%}", "EBITDA 利润率 ≥ 12%", "EBITDA > 0，只比中位数"
    same12 = all(sw.loc[k12, f"{t}_verdict"] == sw.loc[k15, f"{t}_verdict"] for t in FOCUS)
    samem = all(sw.loc[km, f"{t}_verdict"] == sw.loc[k15, f"{t}_verdict"] for t in FOCUS)
    a(f"- EV/EBITDA 版的利润率门槛 {P['ebitda_margin_main']:.0%} 是看到 NBIS、AXTI、BE 的倍数之后定的。门槛 12% 对 ENTG、FORM 的判定"
      f"{'与 15% 相同' if same12 else '与 15% 不同'}；不需要门槛的中位数比较{'也相同' if samem else '与 15% 不同'}（§2）。")
    a("- 用户 ±15% 口径的汇总方式（10 种合并、去掉一种 DCF、不含 DCF、家族中位数）都没有事先写定；§5 的做法是全部列出，"
      "只有在每种方式下判定都相同时才报为确定的结论。")
    a("- 一致预期与目标价来自 yfinance，未经核对每位分析师的更新日期；平均数可能含过时目标价，这也是改用中位数的理由。")
    a(f"- yfinance 访问方式：{V.YF_NOTE}。")
    a("- 本文件只检讨规则，不改 `research/cc14/sell/valuation/` 的判定；是否采用某种改法须由用户决定，并对 18 只一并生效。")
    a("")
    return "\n".join(A) + "\n"


def write_outputs(o: dict, started: str) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = {}

    def w(df: pd.DataFrame, name: str, index=True):
        p = OUT / name
        df.to_csv(p, index=index, float_format="%.10g")
        paths[name] = p

    W = o["W"].copy()
    W.index.name = "ticker"
    w(W, "variants_verdicts.csv")
    w(o["catalog"], "variants_catalog.csv", index=False)
    w(o["FA"], "factorial.csv", index=False)
    fs = o["FAS"].copy()
    fs.index.name = "ticker"
    w(fs, "factorial_summary.csv")
    w(o["V1R"], "v1_readings.csv", index=False)
    w(o["v2_info"], "v2_info.csv", index=False)
    b = pd.concat({k: v for k, v in o["boot"].items()}, names=["spec", "ticker"])
    w(b, "v2_bootstrap.csv")
    v = o["V2V"].copy()
    v.index.name = "ticker"
    w(v, "v2_variants.csv")
    e = o["v2e"].copy()
    e.index.name = "ticker"
    w(e, "v2_ebitda_regression.csv")
    gp = o["G"].copy()
    gp.index.name = "ticker"
    w(gp, "group_peers.csv")
    gc = o["grp"].copy()
    gc.index.name = "ticker"
    w(gc, "group_compare.csv")
    if len(o["ext"]):
        w(o["ext"].merge(o["screen"][["ticker", "currency", "mktcap", "reason"]], on="ticker", how="outer"),
          "group_extra_candidates.csv", index=False)
    if len(o["ycheck"]):
        w(o["ycheck"], "group_source_check.csv", index=False)
    v3 = o["v3b"].copy()
    v3.index.name = "ticker"
    w(v3, "v3_beta.csv")
    v45 = o["V45"].copy()
    v45.index.name = "ticker"
    w(v45, "v4_v5.csv")
    w(o["FV"], "fair_values.csv", index=False)
    ub = o["UB"].copy()
    ub.index.name = "ticker"
    w(ub, "user_band.csv")
    w(o["base_rates"], "lens_base_rates.csv", index=False)
    fam = o["FAM"].copy()
    fam.index.name = "ticker"
    w(fam, "fair_value_families.csv")
    mx = o["MIX"].copy()
    mx.index.name = "ticker"
    w(mx, "user_band_mix.csv")
    w(o["sweep"], "v2_ebitda_sweep.csv", index=False)
    w(o["FLV"], "factorial_by_level.csv", index=False)
    rep = OUT / "REPORT.md"
    rep.write_text(render(o), encoding="utf-8")
    paths["REPORT.md"] = rep
    I = o["inputs"]
    ins = [VALDIR / f for f in ["lenses.csv", "composite.csv", "reverse_dcf.csv", "peer_regression.csv"]] + \
          [V.VAL / "snapshot.csv", V.VAL / "fundamentals_long.csv"]
    man = {"schema": "cc14-sell-recheck-method/1", "script": rel(Path(__file__)), "asof": str(ASOF.date()),
           "started_at_utc": started, "finished_at_utc": now_utc(), "python": sys.version.split()[0],
           "pandas": pd.__version__, "numpy": np.__version__, "params": {**P, "group_rule": GROUP_RULE,
                                                                        "extra_candidates": EXTRA_CANDIDATES},
           "code_sha256": {rel(p): sha256(p) for p in [Path(__file__), Path(__file__).parent / "tests" / "test_method.py",
                                                       Path(V.__file__), Path(F.__file__)]},
           "inputs_sha256": {rel(p): sha256(p) for p in ins},
           "yf_archive_pool": rel(I["pool_yf"]) if I["pool_yf"] else None,
           "yf_archive_extra": rel(I["extra_yf"]) if I["extra_yf"] else None,
           "yf_extra_manifest_sha256": sha256(I["extra_yf"] / "_manifest.json") if I["extra_yf"] else None,
           "outputs_sha256": {rel(p): sha256(p) for p in paths.values()}}
    mp = OUT / "run_manifest.json"
    mp.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return paths


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    a = ap.parse_args(argv)
    started = now_utc()
    if a.fetch:
        fetch_extras()
    o = build()
    paths = write_outputs(o, started)
    for k in paths:
        print(f"[out] {rel(paths[k])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
