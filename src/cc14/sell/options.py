"""cc14-sell §3.1：本期链上的期权曲面与候选指标（SPEC v0.2：18 只全做；只读复用 cc14 的模型）。

规格：research/cc14/sell/SPEC.md §3.1（下文 §号均指该文件）。不联网、不下单；只写 research/cc14/sell/options/。

输入（全部只读）
  data/cc14/chains/<ASOF>/<T>.parquet           Cboe 延迟报价（underlying_price = ASOF 收盘；ASOF = cc14.sell.data.ASOF）
  data/cc14/refresh/<ASOF>/                      刷新后的价格、日历、财报日、股息、持仓、^IRX
  research/cc14/facts/tick_classes.csv           最小变动价位类别（十四只）
  data/cc14/raw/web/cboe/cone_options_rpt_penny_tick_type_20260928.csv
                                                 同一份 Cboe Penny 清单（tick_classes.csv 的 list_file），补 ADDED4 的类别
  上一期的 σ_P（只作对照与复现核对）：上一期为 09-25 时是 research/cc14/vol/sigma_current.csv（十四只）；
                                                 周度刷新时是 research/cc14/sell/archive/<上一期>/options/vol_forecast.csv（十八只）
  上一期输入及发布清单                            严格复现用上一期 prices/calendar/meta/earnings 与当时重估日，先核对清单哈希；
                                                 本期输入回算上一期单列为 current-vintage backcast，不冒充历史复现
  research/cc14/sell/data/iv30_compare.csv       上一期的隐含财报波动（只作对照）
cc14 函数经 cc14.sell.data.use_refresh() 在运行时临时指向刷新目录（不改 cc14 文件）。

口径
- S = ASOF 未复权收盘（close_raw）；r = ASOF 的 ^IRX 换算的连续复利。
- 候选：call，K ≥ S，DTE（日历日）7–110，每个（到期，行权价）一行，报价无效的也保留并标注。
- σ_P：cc14 F5（对数 HAR，名字固定效应，Duan smearing），用刷新后的价格在 ASOF 之前最近的月末重估、ASOF 取值；
  每张合约按 core.nearest_h(N − n_ex) ≤ 30 取 21 日预测，否则 42 日（同 cc14 screen.sigma_for）。
  对照：F1（旧口径 ½(RV20 + RV63)）、F4（EWMA λ = 0.94），以及"ASOF 特征 + 08-31 系数"的 F5。
- 跳空 J：cc14 jumps（共同形状 × 名字尺度，k = 8），事件只用 d1 ≤ ASOF。
- 合约 IV σ_K：mid 反解 Black-76，远期 F 取该到期的平价远期（vol.atm_term；无成对报价时退回收盘价远期）。
  delta = N(d1)，风险中性 P(被行权) = N(d2)，都用 σ_K 与 F。
- 模型 A 公允价：core.Pricer(S, K, T, r, σ_P, (N − n_ex)/252, 跳空, 股息)，μ = r，fair = C(r)·e^{−rT}；
  "相对公允贵多少" = (mid − fair) / vega（波动率点），vega 为 σ_K 处的 Black vega（每 1 个波动率点，美元/股）；
  σ_K 无解时改用模型波动 σ_M 处的 vega 并标注。
- 底价（§3.2"不低于公允价卖"，有约束力）：p_floor_spec = (C(r) + f)·e^{−rT} = fair + f·e^{−rT}，即 X = p·e^{rT} − f −
  (S_T − K)^+ 期望为 0 的卖价（费用 f 记在到期，与 cc14 core 的 X 同一时点）；p_floor_spec_tick 按最小变动价位向上取整。
  已登记"在 K 被行权算减仓、不买回"，所以不含 R1 买回成本。对照列 p_floor_A = cc14 core.Pricer.p_min(r)
  = (C(r) + f + c_R1·P)·e^{−rT}，多出 c_R1·P(被行权 | r)·e^{−rT}（c_R1 = 0.005 + 0.0001·S），只作与 cc14 的对照。
- 现实口径 P(被行权)：同一定价器，μ = μ1 = r + clip(β, 0.8, 2.0)·5%（cc14 的 CAPM 漂移；β 为 104 周周收益对 SPY，
  不足 52 周用 NBIS/CRWV/TEM 中位数）；另给 μ = r 的同口径值。
- 年化权利金：bid/S × 365/DTE、mid/S × 365/DTE。被行权的有效卖出价 K + p（p = bid 与 mid）。
- 跨财报：t < d1 ≤ e（cc14 §5 约定）；隐含财报波动 σ_E 由 ATM 期限结构剔除（vol.iv30_ex_event 的同一规则）。
- 容量：positions.csv 的 20%、30% 覆盖张数 ÷ OI；≤ 25% 记为满足。13F 持股为 0（或 30% 覆盖不足 1 张）的名字
  coverable = False：没有可覆盖的股票，cap_ratio 记为 NaN，cap_ok 一律为 False（只卖由现有股票覆盖的 call）。
- 合理价区间上沿：本模块不判定估值；默认读估值阶段的 research/cc14/sell/valuation/composite.csv（fair_low/fair_high，
  报价口径，TSM 已换成 ADS），填 K + p 相对上沿的幅度；文件不存在或给 --fair-range none 时为空；CSV 里没有的名字为空。
  该文件的 sha256 记入 run_manifest 的 inputs，测试据此判断本输出是否落后于估值结果。

输出（research/cc14/sell/options/）
  surface_<T>.csv、term_skew.csv、earnings_implied.csv、vol_forecast.csv、liquidity.csv、OPTIONS.md、run_manifest.json

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/options.py [--fair-range CSV|none]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtr

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps, vol  # noqa: E402
from cc14.sell import data as SD  # noqa: E402

ASOF = SD.ASOF
OUT = ROOT / "research" / "cc14" / "sell" / "options"
FACTS = ROOT / "research" / "cc14" / "facts"
SIGMA_0925 = ROOT / "research" / "cc14" / "vol" / "sigma_current.csv"
WEEKLY = SD.PREV_REFRESH is not None
# 上一期的 σ_P 基准：上一期为 09-25 时是 cc14 冻结值（十四只）；周度刷新时是上一期发布的 vol_forecast.csv（存档，十八只）
SIGMA_PREV = (ROOT / "research" / "cc14" / "sell" / "archive" / str(SD.PREV_ASOF.date()) / "options" / "vol_forecast.csv") if WEEKLY else SIGMA_0925
P = SD.dk(SD.PREV_ASOF)          # 列名后缀（上一期），如 1002
IV30_COMPARE = ROOT / "research" / "cc14" / "sell" / "data" / "iv30_compare.csv"
SPEC = ROOT / "research" / "cc14" / "sell" / "SPEC.md"
FAIR_RANGE_DEFAULT = ROOT / "research" / "cc14" / "sell" / "valuation" / "composite.csv"   # 估值阶段输出（只读）
TICKERS = list(SD.TICKERS18)   # SPEC v0.2：十四只 + TSM NVDA GOOGL CRWV

DTE_LO, DTE_HI = 7, 110
def _month_end_fits() -> tuple[pd.Timestamp, pd.Timestamp]:
    """F5 重估日：ASOF 之前（含）最近一个月末交易日，及其前一个月末（10-02、10-09 两期都是 08-31 与 09-30）。"""
    s = SD.sessions()
    me = s.to_series().groupby(s.to_period("M")).max()       # 每月最后一个交易日（日历覆盖全年）
    me = me[me <= ASOF]
    return pd.Timestamp(me.iloc[-2]), pd.Timestamp(me.iloc[-1])


FIT_DATES = _month_end_fits()   # 08-31 = cc14 冻结时的最后一次重估；09-30 = 本期时点的最近月末
PREV_ASOF = SD.PREV_ASOF
CAP_MAX_FRAC = 0.25            # §3.2：所需张数 ≤ OI 的 25%
SPREAD_TIGHT = core.MAX_SPREAD  # 0.15，cc14 §7 的价差过滤
MIN_BID = core.MIN_BID          # 0.05
TARGET_DELTAS = (0.30, 0.20, 0.10)
DELTA_BAND = 0.05               # 档位 ±0.05
SKEW_MONEYNESS = (1.05, 1.10, 1.20)
WIN_LO, WIN_HI = 25, 70         # §3.2 "期限内（约 25–70 天）"
BETA_PEERS = ("NBIS", "CRWV", "TEM")
SQRT_2_PI = math.sqrt(2.0 / math.pi)
STATUS_ZH = {"reported": "已公布", "scheduled": "公司已公布日期", "estimated": "估计日期"}


# ================================================================== 工具
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p) -> str:
    p = Path(p)
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def third_friday(year: int, month: int) -> pd.Timestamp:
    d = pd.Timestamp(year=year, month=month, day=1)
    off = (4 - d.weekday()) % 7
    return d + pd.Timedelta(days=off + 14)


def is_monthly(expiry, sessions: pd.DatetimeIndex) -> bool:
    """标准月度到期：当月第三个星期五；该日休市时为其前一个交易日（如耶稣受难日）。"""
    e = pd.Timestamp(expiry).normalize()
    tf = third_friday(e.year, e.month)
    if tf in sessions:
        return bool(e == tf)
    prev = sessions[sessions < tf]
    return bool(len(prev) and e == prev[-1])


def black_d12(F, K, T, sigma):
    F, K, T, sigma = (np.asarray(a, float) for a in (F, K, T, sigma))
    sd = sigma * np.sqrt(T)
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(F / K) + 0.5 * sd * sd) / sd
    return d1, d1 - sd


def black_vega_pt(F, K, T, r, sigma):
    """Black-76 vega，每 1 个波动率点（0.01），美元/股。"""
    d1, _ = black_d12(F, K, T, sigma)
    phi = np.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi)
    return np.exp(-np.asarray(r, float) * np.asarray(T, float)) * np.asarray(F, float) * phi * np.sqrt(T) / 100.0


def interp_at(x: np.ndarray, y: np.ndarray, x0: float) -> float:
    """在 x 的范围内线性插值（x 不必有序）；超出范围返回 nan。"""
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 2:
        return float("nan")
    o = np.argsort(x)
    x, y = x[o], y[o]
    if x0 < x[0] or x0 > x[-1]:
        return float("nan")
    return float(np.interp(x0, x, y))


def penny_list_path() -> Path:
    """tick_classes.csv 所用的那份 Cboe Penny 清单（list_file 列，须唯一）。"""
    t = pd.read_csv(FACTS / "tick_classes.csv")
    f = t.list_file.dropna().unique()
    if len(f) != 1:
        raise ValueError(f"tick_classes.csv 的 list_file 不唯一：{f}")
    return ROOT / f[0]


def tick_classes(tickers=None) -> tuple[pd.Series, dict]:
    """(类别 penny/nonpenny, 每名来源)。十四只取 research/cc14/facts/tick_classes.csv；
    不在其中的名字（ADDED4）按同一份 Cboe Penny 清单的 OSI Root 判定（在清单 → penny，否则 nonpenny，同 cc14 facts 规则）。"""
    tickers = list(tickers or TICKERS)
    t = pd.read_csv(FACTS / "tick_classes.csv").set_index("ticker")
    out = t.in_penny_program.map(lambda x: "penny" if str(x).lower() in ("true", "1") else "nonpenny").to_dict()
    src = {k: rel(FACTS / "tick_classes.csv") for k in out}
    miss = [k for k in tickers if k not in out]
    if miss:
        lp = penny_list_path()
        roots = set(pd.read_csv(lp)["OSI Root"].astype(str).str.strip())
        for k in miss:
            out[k] = "penny" if k in roots else "nonpenny"
            src[k] = f"{rel(lp)}（OSI Root {k} {'在' if k in roots else '不在'}清单）"
    return pd.Series(out).reindex(tickers), {k: src[k] for k in tickers}


def beta_for(ticker: str, t=ASOF) -> dict:
    """同 cc14 screen.beta_for，但 t 显式取 ASOF（screen 的缺省 t 在导入时定为 09-25）。"""
    b = common.weekly_beta(ticker, t)
    if b["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(b["beta_raw"]):
        return {"beta_raw": b["beta_raw"], "beta_weeks": b["n_weeks"], "beta_source": "本股 104 周周收益对 SPY"}
    vals = {}
    for p in BETA_PEERS:
        if p == ticker:
            continue
        v = common.weekly_beta(p, t)
        if v["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(v["beta_raw"]):
            vals[p] = v["beta_raw"]
    return {"beta_raw": float(np.median(list(vals.values()))), "beta_weeks": b["n_weeks"],
            "beta_source": f"本股仅 {b['n_weeks']} 周 < {common.BETA_MIN_WEEKS}，用同业中位数（"
                           + "、".join(f"{k} {v:.3f}" for k, v in vals.items()) + "）"}


def load_fair_range(path) -> pd.DataFrame | None:
    if path is None:
        return None
    f = pd.read_csv(path).rename(columns={"fair_low": "fair_lo", "fair_high": "fair_hi"})
    need = {"ticker", "fair_lo", "fair_hi"}
    if not need <= set(f.columns):
        raise ValueError(f"{path} 缺少列 {need - set(f.columns)}")
    return f.set_index("ticker")[["fair_lo", "fair_hi"]]


# ================================================================== 1. σ_P（F5 在 ASOF）
def prior_vol_input_files() -> list[Path]:
    """上一期 F5 所用的完整输入版本；IV 历史不参与 F5，不能用本期刷新价格冒充复现。"""
    folder = SD.PREV_REFRESH if WEEKLY else ROOT / "data" / "cc14"
    return [SIGMA_PREV.with_name("run_manifest.json")] + [folder / n for n in
            ("prices_daily.csv", "trading_calendar.csv", "ticker_meta.csv", "earnings_dates.csv")]


def prior_vol_forecasts() -> tuple[pd.DataFrame, dict]:
    """只读上一期输入和重估日，独立重算 F5；先核对发布清单的哈希，拒绝输入版本漂移。"""
    manifest_path, *inputs = prior_vol_input_files()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if pd.Timestamp(manifest["params"]["asof"]) != PREV_ASOF:
        raise ValueError("上一期波动率清单的 asof 不匹配")
    hashes = {rel(f): sha256(f) for f in inputs}
    for name, digest in hashes.items():
        if manifest["inputs"].get(name) != digest:
            raise ValueError(f"上一期 F5 输入与发布清单不符：{name}")
    published_key = "research/cc14/sell/options/vol_forecast.csv" if WEEKLY else rel(SIGMA_PREV)
    if manifest["outputs"].get(published_key) != sha256(SIGMA_PREV):
        raise ValueError("上一期波动率发布表与发布清单不符")
    fit_dates = pd.DatetimeIndex(manifest["params"]["fit_dates"] if WEEKLY else
                                 [manifest["params"]["f5_f7_fit_date_for_asof"]])
    if fit_dates.empty or fit_dates.max() > PREV_ASOF:
        raise ValueError("上一期 F5 重估日为空或晚于上一期时点")
    with SD.use_prev():
        # use_prev 在原始 09-25 分支只换链；嵌套于 use_refresh 时也必须明确恢复原始价格目录。
        for m in SD._common_modules():
            m.CC, m.ASOF = inputs[0].parent, PREV_ASOF
        SD._clear_cc14_caches()
        panel = {t: vol.load_name(t) for t in common.POOL}
        fc, _ = vol.build_forecasts(panel, {}, {}, fit_dates=fit_dates)
    return fc, {"asof": str(PREV_ASOF.date()), "input_dir": rel(inputs[0].parent),
                "manifest": rel(manifest_path), "inputs": hashes,
                "fit_dates": [str(d.date()) for d in fit_dates]}


def vol_forecasts() -> tuple[pd.DataFrame, dict]:
    """在 use_refresh() 内调用。返回 (每名一行的 σ 表, 诊断)。
    本期预测用本期输入；上一期复现用上一期输入与当时重估日，严格对比发布值。
    本期版本回算上一期（current-vintage backcast）单列，不作为历史复现误差；
    价格供应商修订历史 OHLC/复权价时，两种回算并不相等。"""
    fc_prev, prior_diag = prior_vol_forecasts()
    panel, iv, evd = vol.load_inputs(common.POOL)
    # 保留上一期的重估日，跨月或漏周时也能按当时系数日做本期版本回算。
    fits = pd.DatetimeIndex(FIT_DATES).union(pd.DatetimeIndex(prior_diag["fit_dates"]))
    fc, prm = vol.build_forecasts(panel, iv, evd, fit_dates=fits)
    fc_old, _ = vol.build_forecasts(panel, iv, evd, fit_dates=pd.DatetimeIndex(FIT_DATES[:1]))
    st = pd.read_csv(SIGMA_PREV).set_index("ticker")
    col = (lambda h: f"sigma_P_h{h}")
    col1 = (lambda h: f"sigma_F1_h{h}")
    rows = []
    for t in TICKERS:
        row = {"ticker": t, "asof": ASOF.date(), "sigma_method": vol.selected_method()}
        for h in (21, 42):
            a = fc[(fc.ticker == t) & (fc.h == h)].set_index("date")
            o = fc_old[(fc_old.ticker == t) & (fc_old.h == h)].set_index("date")
            now, backcast = a.loc[ASOF], a.loc[PREV_ASOF]
            prev = fc_prev[(fc_prev.ticker == t) & (fc_prev.h == h)].set_index("date").loc[PREV_ASOF]
            row[f"sigma_P_h{h}"] = math.sqrt(now.F5)
            row[f"sigma_F1_h{h}"] = math.sqrt(now.F1)
            row[f"sigma_F4_ewma_h{h}"] = math.sqrt(now.F4)
            row[f"sigma_F5_fit0831_h{h}"] = math.sqrt(o.loc[ASOF].F5)
            row[f"fit_date_h{h}"] = pd.Timestamp(now.fit_date).date()
            row[f"f5_fe_prior_h{h}"] = now.f5_fe_prior
            row[f"f5_fe_w_h{h}"] = float(now.f5_fe_w)
            # 发布值与上一期版本严格复现；本期版本回算的差异独立披露，不能当成复现误差。
            frz = float(st.loc[t, col(h)]) if t in st.index else np.nan
            row[f"sigma_P_{P}_published_h{h}"] = frz
            row[f"sigma_P_{P}_recomputed_h{h}"] = math.sqrt(prev.F5)
            row[f"repro_diff_{P}_h{h}"] = math.sqrt(prev.F5) - frz
            row[f"sigma_P_{P}_current_vintage_backcast_h{h}"] = math.sqrt(backcast.F5)
            row[f"backcast_diff_{P}_h{h}"] = math.sqrt(backcast.F5) - frz
            row[f"sigma_F1_{P}_published_h{h}"] = float(st.loc[t, col1(h)]) if t in st.index else np.nan
            base = frz if np.isfinite(frz) else math.sqrt(prev.F5)
            row[f"d_sigma_P_h{h}_pts"] = 100 * (row[f"sigma_P_h{h}"] - base)
        row["d_sigma_P_src"] = (("上一期发布值" if WEEKLY else "cc14 冻结值") if t in st.index
                                else f"上一期输入重算的 {SD.d(PREV_ASOF)} 值（无发布值）")
        row["n_diffusion_obs"] = int(fc[(fc.ticker == t) & (fc.h == 21) & (fc.date == ASOF)].n_diff.iloc[0])
        rows.append(row)
    p = prm[(prm.method == "F5") & (prm.ticker == "")]
    diag = {"prior_vintage_reproduction": prior_diag,
            "current_vintage_backcast": {"asof": str(PREV_ASOF.date()), "input_dir": rel(SD.REFRESH),
                                         "fit_dates": [str(d.date()) for d in fits]},
            "f5_params": {f"{pd.Timestamp(m).date()}_h{h}": dict(zip(g.param, g.value))
                          for (m, h), g in p.groupby(["fit_date", "h"])}}
    return pd.DataFrame(rows), diag


def sigma_for(vf_row: pd.Series, n_eff) -> tuple[float, int]:
    """(σ_P, 所用预测期 21 或 42)：core.nearest_h(N − n_ex) ≤ 30 → 21 日，否则 42 日（同 cc14 screen.sigma_for）。"""
    h = core.nearest_h(int(n_eff))
    return (float(vf_row.sigma_P_h21), 21) if h <= 30 else (float(vf_row.sigma_P_h42), 42)


# ================================================================== 2. 期限结构与财报
def term_for(ticker: str, chain: pd.DataFrame, S: float, r: float) -> pd.DataFrame:
    dv = common.load_dividends()
    dv = dv[dv.ticker == ticker][["ex_date", "amount"]]
    term = vol.atm_term(chain, ASOF, r, S, dv)
    # 缺报价的空期限结构仍保留数值类型，供 no_term 分支返回缺失值而不是报错。
    if term.empty:
        term = term.astype({k: float for k in term.columns if k not in ("expiry", "F_src")})
        term["expiry"] = pd.to_datetime(term.expiry)
    return term


def event_implied(term: pd.DataFrame, ticker: str) -> dict:
    """隐含财报波动：cc14 规则（vol.iv30_ex_event）为主；另给两种估计（pre_post、post_regression）作对照。"""
    ew = common.event_windows(ticker)
    res = vol.iv30_ex_event(term, ew, ASOF)
    out = {"iv30_raw": res["iv30_raw"], "iv30_ex": res["iv30_ex"], "sigma_E": res["sigma_E"],
           "iv_case": res["iv_case"], "iv_note": res["iv_note"]}
    fut = ew[ew.d1 > ASOF].sort_values("d")
    out.update(sigma_E_prepost=np.nan, sigma_E_postreg=np.nan, pre_expiry=pd.NaT, post_expiry=pd.NaT,
               w_post=np.nan, event_var_share=np.nan)
    if fut.empty:
        return out
    d, d1 = fut.d.iloc[0], fut.d1.iloc[0]
    d2 = fut.d.iloc[1] if len(fut) > 1 else d + pd.Timedelta(days=91)
    pre = term[(term.expiry < d) & (term.dte >= vol.IV_PRE_MIN_DTE)]
    post = term[(term.expiry >= d1) & (term.expiry < d2)]
    if len(pre) and len(post):
        sd2 = pre.w.iloc[-1] / pre["T"].iloc[-1]
        se2 = post.w.iloc[0] - sd2 * post["T"].iloc[0]
        out["sigma_E_prepost"] = math.sqrt(se2) if se2 > 0 else 0.0
        out["pre_expiry"], out["post_expiry"] = pre.expiry.iloc[-1], post.expiry.iloc[0]
        out["w_post"] = float(post.w.iloc[0])
        out["event_var_share"] = max(se2, 0.0) / float(post.w.iloc[0])
    if len(post) >= 2:
        p = post.iloc[:4]
        X = np.column_stack([np.ones(len(p)), p["T"].values])
        b, *_ = np.linalg.lstsq(X, p.w.values, rcond=None)
        out["sigma_E_postreg"] = math.sqrt(b[0]) if b[0] > 0 and b[1] > 0 else (0.0 if b[1] > 0 else np.nan)
        out["n_post_reg"] = int(len(p))
    return out


def earnings_row(ticker: str, ei: dict, prev_iv: pd.DataFrame) -> dict:
    ne = jumps.next_event(ticker, ASOF)
    jp = jumps.jump_params(ticker, ASOF)
    h = jumps.history(ASOF, [ticker]).sort_values("d")
    J = h.J.values
    aJ = np.abs(J)
    sE = ei["sigma_E"]
    row = {"ticker": ticker, "asof": ASOF.date(),
           "next_announce": ne["announce"].date() if ne else None, "next_d": ne["d"].date() if ne else None,
           "next_d1": ne["d1"].date() if ne else None, "timing": ne["timing"] if ne else None,
           "confirmed": ne["confirmed"] if ne else None, "status": ne["status"] if ne else None,
           "cal_days_to_d": (ne["d"] - ASOF).days if ne else np.nan,
           "iv_case": ei["iv_case"], "iv_note": ei["iv_note"],
           "pre_expiry": pd.Timestamp(ei["pre_expiry"]).date() if pd.notna(ei["pre_expiry"]) else None,
           "post_expiry": pd.Timestamp(ei["post_expiry"]).date() if pd.notna(ei["post_expiry"]) else None,
           "sigma_E_implied": sE, "sigma_E_prepost": ei["sigma_E_prepost"], "sigma_E_postreg": ei["sigma_E_postreg"],
           "implied_abs_move": sE * SQRT_2_PI if np.isfinite(sE) else np.nan,
           "event_var_share_post": ei["event_var_share"],
           "hist_n": int(len(J)), "hist_sd": float(np.std(J, ddof=1)) if len(J) > 1 else np.nan,
           "hist_mean": float(np.mean(J)) if len(J) else np.nan,
           "hist_mean_abs": float(np.mean(aJ)) if len(J) else np.nan,
           "hist_median_abs": float(np.median(aJ)) if len(J) else np.nan,
           "hist_max_abs": float(np.max(aJ)) if len(J) else np.nan,
           "hist_mean_abs_last8": float(np.mean(aJ[-8:])) if len(J) else np.nan,
           "hist_n_last8": int(min(8, len(J))),
           "jump_s_shrunk": jp.s, "jump_s_own": jp.s_own, "jump_s_pool": jp.s_pool, "jump_flag": jp.flag,
           "ratio_sigmaE_to_s": sE / jp.s if np.isfinite(sE) else np.nan,
           "ratio_implied_abs_to_hist_mean_abs": (sE * SQRT_2_PI / float(np.mean(aJ))) if (np.isfinite(sE) and len(J)) else np.nan,
           "last_event_d": h.d.iloc[-1].date() if len(h) else None, "last_event_J": float(J[-1]) if len(J) else np.nan,
           "hist_J_last8": ";".join(f"{x:+.4f}" for x in J[-8:]),
           }
    if ticker in prev_iv.index:
        row[f"sigma_E_implied_{P}"] = float(prev_iv.loc[ticker, f"sigma_E_{P}"])
        row[f"event_d_{P}"] = prev_iv.loc[ticker, f"event_d_{P}"]
    return row


# ================================================================== 3. 曲面
def cap_ratio(n: int, oi) -> np.ndarray:
    """覆盖所需张数 ÷ OI。n = 0（无可覆盖股票）时容量不适用，返回 NaN；OI = 0 且 n > 0 时为 inf。"""
    oi = np.asarray(oi, dtype=float)
    if n <= 0:
        return np.full(oi.shape, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(oi > 0, n / np.where(oi > 0, oi, 1.0), np.inf)


def surface(ticker: str, ctx: dict) -> pd.DataFrame:
    S, r, chain, term, vf_row = ctx["S"], ctx["r"], ctx["chain"], ctx["term"], ctx["vf"]
    quote_current = "quote_asof" not in chain.columns
    quote_asof = str(ASOF.date()) if quote_current else str(chain.quote_asof.iloc[0])
    sessions = common.sessions()
    c = chain[chain.option_type.astype(str).str.upper().str.startswith("C")].copy()
    c["dte"] = (c.expiry - ASOF).dt.days
    c = c[(c.dte >= DTE_LO) & (c.dte <= DTE_HI) & (c.strike >= S - 1e-9)]
    c = c.sort_values(["expiry", "strike"]).drop_duplicates(["expiry", "strike"]).reset_index(drop=True)
    tc = ctx["tick_class"]
    pos = ctx["pos"]
    n20, n30 = int(pos.contracts_20pct), int(pos.contracts_30pct)
    shares = int(pos.shares_13f)
    coverable = bool(shares > 0 and n30 > 0)   # 只卖由现有股票覆盖的 call：无持仓则容量不适用
    divs = common.dividends_between(ticker, ASOF, ASOF + pd.Timedelta(days=400))
    div_amt = divs.amount.values.astype(float) if len(divs) else None
    div_tau = ((divs.ex_date - ASOF).dt.days / 365.0).values if len(divs) else None
    tix = term.set_index("expiry")
    sE = ctx["ei"]["sigma_E"]
    mu1 = float(core.mu1(r, ctx["beta"]["beta_raw"]))
    parts = []
    for e, g in c.groupby("expiry", sort=True):
        g = g.copy()
        T = core.year_frac(ASOF, e)
        N = common.sessions_between(ASOF, e)
        jd, js, cross, n_ex = jumps.jump_dist_for(ticker, ASOF, e)
        ci = jumps.cross_info(ticker, ASOF, e)
        sig, h = sigma_for(vf_row, N - n_ex)
        K = g.strike.values.astype(float)
        bid, ask = g.bid.values.astype(float), g.ask.values.astype(float)
        valid = np.isfinite(bid) & np.isfinite(ask) & (bid >= 0) & (ask > 0) & (ask >= bid)
        mid = np.where(valid, 0.5 * (bid + ask), np.nan)
        if e in tix.index:
            F, F_src, atm = float(tix.loc[e, "F"]), str(tix.loc[e, "F_src"]), float(tix.loc[e, "atm_iv"])
        else:
            pv = float(np.sum(div_amt * np.exp(-r * div_tau) * (div_tau <= T))) if div_amt is not None else 0.0
            F, F_src, atm = (S - pv) * math.exp(r * T), "spot(本到期无 ATM)", float("nan")
        two_sided = valid & (bid > 0)
        ivK = core.black_implied_vol(np.where(two_sided, mid, np.nan), F, K, T, r)   # bid = 0 的单边报价不反解（同 vol.atm_term）
        ivB = core.black_implied_vol(np.where(two_sided, bid, np.nan), F, K, T, r)
        vf = core.var_factor(N=N, n_ex=n_ex)
        kw = dict(cross=np.full(len(g), bool(cross)), jumps=jd, jump_scale=js, div_amt=div_amt, div_tau=div_tau)
        pr = core.Pricer(S, K, T, r, sig, vf, **kw)
        m_r, m_1 = pr.moments(r), pr.moments(mu1)
        sig_e = float(vf_row.sigma_F4_ewma_h21) if h == 21 else float(vf_row.sigma_F4_ewma_h42)
        fair_e = pr.with_sigma(sig_e).moments(r)["C"] * math.exp(-r * T)      # 敏感性：σ 换成 EWMA（F4）
        fair = m_r["C"] * math.exp(-r * T)
        pfloor = pr.p_min(r)                                   # cc14 口径：含 c_R1·P（对照）
        pfloor_spec = (m_r["C"] + pr.fee) * math.exp(-r * T)    # §3.2：公允价 + 费用（不含 R1 买回）
        sigM = pr.model_vol()
        has_iv = np.isfinite(ivK)
        d1, d2 = black_d12(F, K, T, np.where(has_iv, ivK, sigM))   # 无 σ_K 时 delta 用模型波动 σ_M，并在 delta_src 标注
        vega_mkt = black_vega_pt(F, K, T, r, ivK)
        vega_mod = black_vega_pt(F, K, T, r, sigM)
        use_mkt = np.isfinite(vega_mkt) & (vega_mkt > 0)
        vega = np.where(use_mkt, vega_mkt, vega_mod)
        # 剔除财报事件方差后的扩散等价 IV（交易日口径，可与 σ_P 直接比较）
        n_ev = int(ci["n_events"])
        w_tot = ivK ** 2 * T
        w_ex = w_tot - (n_ev * sE ** 2 if (n_ev and np.isfinite(sE)) else 0.0)
        n_eff = N - n_ex
        iv_ex_trd = np.where(w_ex > 0, np.sqrt(np.maximum(w_ex, 0) * 252.0 / max(n_eff, 1)), np.nan)
        out = pd.DataFrame({
            "ticker": ticker, "asof": ASOF.date(), "S": S, "expiry": pd.Timestamp(e).date(),
            "dte": g.dte.values.astype(int), "N_sessions": N, "is_monthly": is_monthly(e, sessions),
            "strike": K, "is_integer_strike": np.isclose(K, np.round(K)), "moneyness": K / S - 1,
            "bid": bid, "ask": ask, "mid": mid, "last": g["last"].values.astype(float),
            "spread_pct": np.where(valid & (mid > 0), (ask - bid) / np.where(mid > 0, mid, np.nan), np.nan),
            "quote_current": quote_current, "quote_asof": quote_asof,
            # quote_asof 是研究对应交易日，不是逐档报价报时。备用源的缺报时必须随曲面传递。
            "quote_source": g.source.astype(str).values,
            "snapshot_time": g.snapshot_time.astype(str).values if "snapshot_time" in g else g.quote_time.astype(str).values,
            "option_bbo_timestamp_available": g.option_bbo_timestamp_available.values if "option_bbo_timestamp_available" in g else True,
            "quote_valid": valid & quote_current, "bid_ge_min": (bid >= MIN_BID - 1e-12) & quote_current,
            "oi": g.open_interest.values.astype(float), "volume": g.volume.values.astype(float),
            "F": F, "F_src": F_src, "atm_iv": atm,
            "iv_K": ivK, "iv_K_bid": ivB, "iv_chain": g.implied_volatility.values.astype(float),
            "delta": ndtr(d1), "delta_src": np.where(has_iv, "sigma_K", "sigma_M"), "delta_chain": g.delta.values.astype(float),
            "p_assign_rn": np.where(has_iv, ndtr(d2), np.nan),
            "sigma_P": sig, "sigma_P_h": h,
            "iv_over_sigmaP": ivK / sig, "iv_ex_trd": iv_ex_trd, "iv_ex_trd_over_sigmaP": iv_ex_trd / sig,
            "skew_vs_atm": ivK / atm if np.isfinite(atm) else np.nan,
            "sigma_M": sigM, "iv_minus_sigmaM_pts": 100 * (ivK - sigM),
            "p_assign_real": m_1["P"], "p_assign_real_mu_r": m_r["P"], "mu1": mu1,
            "ann_prem_bid": bid / S * 365.0 / g.dte.values, "ann_prem_mid": mid / S * 365.0 / g.dte.values,
            "eff_sell_bid": K + bid, "eff_sell_mid": K + mid,
            "eff_bid_vs_S": (K + bid) / S - 1, "eff_mid_vs_S": (K + mid) / S - 1,
            "cross_earnings": bool(cross), "n_events": n_ev, "n_ex": n_ex,
            "event_d": (ci["events"].d.iloc[0].date() if len(ci["events"]) else None),
            "event_unconfirmed": bool(ci["any_unconfirmed"]),
            "sigma_E_implied": (sE if (cross and np.isfinite(sE)) else (0.0 if not cross else np.nan)),
            "jump_scale": (js if cross else np.nan),
            "shares_13f": shares, "coverable": coverable, "n20": n20, "n30": n30,
            "cap_ratio_20": cap_ratio(n20, g.open_interest.values),
            "cap_ratio_30": cap_ratio(n30, g.open_interest.values),
            "tick_class": tc, "tick_at_bid": core.tick_size(np.nan_to_num(bid), tc),
            "fair_A": fair, "rich_vp_mid": (mid - fair) / vega, "rich_vp_bid": (bid - fair) / vega,
            "fair_A_ewma": fair_e, "rich_vp_mid_ewma": (mid - fair_e) / vega, "sigma_ewma": sig_e,
            "vega_pt": vega, "vega_src": np.where(use_mkt, "sigma_K", "sigma_M"),
            "p_floor_spec": pfloor_spec, "p_floor_spec_tick": core.round_sell_up(pfloor_spec, tc),
            "mid_minus_floor_spec": mid - pfloor_spec,
            "p_floor_A": pfloor, "p_floor_A_tick": core.round_sell_up(pfloor, tc),
            "mid_minus_floor": mid - pfloor, "floor_cR1_term": pfloor - pfloor_spec,
        })
        out["cap_ok_20"] = coverable & (out.cap_ratio_20 <= CAP_MAX_FRAC)   # NaN 比较为 False
        out["cap_ok_30"] = coverable & (out.cap_ratio_30 <= CAP_MAX_FRAC)
        out["spread_ok"] = out.spread_pct <= SPREAD_TIGHT
        parts.append(out)
    s = pd.concat(parts, ignore_index=True)
    fr = ctx.get("fair_range")
    if fr is not None and ticker in fr.index:
        s["fair_hi"] = float(fr.loc[ticker, "fair_hi"])
        s["eff_bid_vs_fair_hi"] = s.eff_sell_bid / s.fair_hi - 1
        s["eff_mid_vs_fair_hi"] = s.eff_sell_mid / s.fair_hi - 1
    else:
        s["fair_hi"] = np.nan
        s["eff_bid_vs_fair_hi"] = np.nan
        s["eff_mid_vs_fair_hi"] = np.nan
    s.insert(0, "contract", [f"{ticker} {e} C{k:g}" for e, k in zip(s.expiry, s.strike)])
    return s


# ================================================================== 4. 期限结构与偏度表
def term_skew_rows(ticker: str, term: pd.DataFrame, surf: pd.DataFrame, ctx: dict) -> pd.DataFrame:
    sessions = common.sessions()
    sE = ctx["ei"]["sigma_E"]
    rows = []
    prev = None
    for _, t in term.iterrows():
        e = t.expiry
        if t.dte < DTE_LO or t.dte > DTE_HI:
            prev = t
            continue
        N = common.sessions_between(ASOF, e)
        ci = jumps.cross_info(ticker, ASOF, e)
        n_eff = N - ci["n_ex"]
        sig, h = sigma_for(ctx["vf"], n_eff)
        w_ex = t.w - (ci["n_events"] * sE ** 2 if (ci["n_events"] and np.isfinite(sE)) else 0.0)
        g = surf[(surf.expiry == e.date()) & np.isfinite(surf.iv_K) & np.isfinite(surf.delta)]
        lk = np.log(g.strike.values / t.F) if len(g) else np.array([])
        row = {"ticker": ticker, "expiry": e.date(), "dte": int(t.dte), "N_sessions": N,
               "is_monthly": is_monthly(e, sessions), "cross_earnings": bool(ci["cross"]), "n_events": ci["n_events"],
               "F": t.F, "F_src": t.F_src, "atm_iv": t.atm_iv, "w": t.w,
               "fwd_vol_from_prev": (math.sqrt((t.w - prev.w) / (t["T"] - prev["T"]))
                                     if prev is not None and t.w > prev.w else np.nan),
               "prev_expiry": prev.expiry.date() if prev is not None else None,
               "atm_iv_ex_cal": math.sqrt(w_ex / t["T"]) if w_ex > 0 else np.nan,
               "atm_iv_ex_trd": math.sqrt(w_ex * 252.0 / max(n_eff, 1)) if w_ex > 0 else np.nan,
               "sigma_P": sig, "sigma_P_h": h}
        row["atm_over_sigmaP"] = t.atm_iv / sig
        row["atm_ex_trd_over_sigmaP"] = row["atm_iv_ex_trd"] / sig
        for d in TARGET_DELTAS:
            v = interp_at(g.delta.values, g.iv_K.values, d) if len(g) else np.nan
            row[f"iv_d{int(d * 100)}"] = v
            row[f"skew_d{int(d * 100)}"] = v / t.atm_iv if np.isfinite(v) else np.nan
            rv = interp_at(g.delta.values, g.rich_vp_mid.values, d) if len(g) else np.nan
            row[f"rich_vp_mid_d{int(d * 100)}"] = rv
        for m in SKEW_MONEYNESS:
            v = interp_at(lk, g.iv_K.values, math.log(m)) if len(g) else np.nan
            row[f"iv_m{int(round(m * 100))}"] = v
            row[f"skew_m{int(round(m * 100))}"] = v / t.atm_iv if np.isfinite(v) else np.nan
        # 虚值 call 的斜率 dσ/d ln(K/F)（K/F ∈ [1, 1.3]，有效 IV ≥ 3 个）
        q = (lk >= 0) & (lk <= math.log(1.3))
        if q.sum() >= 3:
            b = np.polyfit(lk[q], g.iv_K.values[q], 1)
            row["slope_dIV_dlnK"] = float(b[0])
        else:
            row["slope_dIV_dlnK"] = np.nan
        row["n_calls_iv"] = int(len(g))
        rows.append(row)
        prev = t
    return pd.DataFrame(rows)


# ================================================================== 5. 流动性
def liquidity_rows(surf: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for e, g in surf.groupby("expiry", sort=True):
        tight = g.quote_valid & g.bid_ge_min & g.spread_ok
        band = g.delta.between(0.05, 0.40)
        top = g.loc[g.oi.idxmax()] if g.oi.notna().any() and g.oi.max() > 0 else None
        rows.append({
            "ticker": g.ticker.iloc[0], "expiry": e, "dte": int(g.dte.iloc[0]), "is_monthly": bool(g.is_monthly.iloc[0]),
            "cross_earnings": bool(g.cross_earnings.iloc[0]),
            "n_strikes": int(len(g)), "n_oi_pos": int((g.oi > 0).sum()), "oi_total": float(g.oi.sum()),
            "volume_total": float(g.volume.sum()),
            "n_tight": int(tight.sum()), "n_band": int(band.sum()),
            "n_band_tight": int((tight & band).sum()),
            "n_band_tight_cap30": int((tight & band & g.cap_ok_30).sum()),
            "n_band_tight_cap20": int((tight & band & g.cap_ok_20).sum()),
            "median_spread_band": float(g.loc[band, "spread_pct"].median()) if band.any() else np.nan,
            "maxoi_strike": float(top.strike) if top is not None else np.nan,
            "maxoi_oi": float(top.oi) if top is not None else np.nan,
            "maxoi_delta": float(top.delta) if top is not None else np.nan,
            "maxoi_spread": float(top.spread_pct) if top is not None else np.nan,
            "band_K_lo": float(g.loc[band, "strike"].min()) if band.any() else np.nan,
            "band_K_hi": float(g.loc[band, "strike"].max()) if band.any() else np.nan,
        })
    return pd.DataFrame(rows)


# ================================================================== 6. 报告
def pct(x, d=1, sign=False) -> str:
    if x is None or not np.isfinite(x):
        return "无"
    return f"{100 * x:+.{d}f}%" if sign else f"{100 * x:.{d}f}%"


def num(x, d=2, sign=False) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "无"
    return f"{x:+,.{d}f}" if sign else f"{x:,.{d}f}"


def cmp_word(a, b, tol=0.0) -> str:
    """a 相对 b：高于 / 低于 / 等于（按数值）。"""
    if not (np.isfinite(a) and np.isfinite(b)):
        return "无法比较"
    return "高于" if a > b + tol else ("低于" if a < b - tol else "等于")


def bucket_stats(s: pd.DataFrame, lo=WIN_LO, hi=WIN_HI) -> pd.DataFrame:
    """25–70 天、报价有效、bid ≥ 0.05 的候选，按 delta 档（0.30/0.20/0.10 ± 0.05）汇总。"""
    q = s[s.dte.between(lo, hi) & s.quote_valid & s.bid_ge_min & np.isfinite(s.delta)]
    rows = []
    for d in TARGET_DELTAS:
        g = q[(q.delta - d).abs() <= DELTA_BAND]
        rows.append({"target": d, "n": int(len(g)),
                     "rich_med": float(g.rich_vp_mid.median()) if len(g) else np.nan,
                     "rich_bid_med": float(g.rich_vp_bid.median()) if len(g) else np.nan,
                     "rich_ewma_med": float(g.rich_vp_mid_ewma.median()) if len(g) else np.nan,
                     "ivsp_med": float(g.iv_ex_trd_over_sigmaP.median()) if len(g) else np.nan,
                     "skew_med": float(g.skew_vs_atm.median()) if len(g) else np.nan,
                     "spread_med": float(g.spread_pct.median()) if len(g) else np.nan,
                     "ann_bid_med": float(g.ann_prem_bid.median()) if len(g) else np.nan,
                     "eff_fh_med": float(g.eff_bid_vs_fair_hi.median()) if len(g) else np.nan,
                     "pr_med": float(g.p_assign_real.median()) if len(g) else np.nan,
                     "prn_med": float(g.p_assign_rn.median()) if len(g) else np.nan})
    return pd.DataFrame(rows)


def build_md(vf: pd.DataFrame, ei: pd.DataFrame, ts: pd.DataFrame, liq: pd.DataFrame, surfs: dict, meta: dict) -> str:
    L = []
    a = L.append
    a(f"# cc14-sell §3.1：期权曲面与候选指标（{ASOF.date()} 收盘）")
    a("")
    a(f"研究，不下单；报价为 {ASOF.date()} 收盘后的 Cboe 延迟报价，下单前用 IB 实时报价重核。本文件由 "
      f"`{rel(Path(__file__))}` 从数据生成，数字与 `research/cc14/sell/options/` 下的 CSV 一致。")
    a("")
    missing = [t for t, s in surfs.items() if not s.quote_current.all()]
    if missing:
        a(f"**{'、'.join(missing)} 缺本期报价：旧行情已清空，仅保留上市合约目录和独立模型测算，不反解本期隐含波动率、不进入选约。**")
        a("")
    a("## 口径")
    a(f"- 现价 S：{SD.d()} 未复权收盘；无风险利率 r = {pct(meta['r'], 3)}（^IRX {meta['r_date']} 贴现率 {meta['r_disc']:.3f}% 换算的连续复利）。")
    a(f"- σ_P：cc14 {meta['sigma_method']}（对数 HAR，名字固定效应），用刷新价格在 {FIT_DATES[1].date()} 重估，{SD.d()} 取值；"
      "每张合约按 N − n_ex ≤ 30 用 21 日预测，否则 42 日。对照 F1、F4（EWMA）与 08-31 系数。")
    nf = int(np.isfinite(vf[f"sigma_P_{P}_published_h21"]).sum())
    added = [t for t in vf.ticker if not np.isfinite(vf.set_index("ticker").loc[t, f"sigma_P_{P}_published_h21"])]
    ref = "上一期发布值" if WEEKLY else "cc14 冻结值"
    a(f"- 严格复现核对：用上一期输入版本及当时重估日在 {SD.d(PREV_ASOF)} 重算的 σ_P 与{ref}"
      f"（{nf} 只有发布值）的最大绝对差 {meta['repro_max']:.2e}。"
      + (f"{'、'.join(added)} 没有{ref}，下文的 {SD.d(PREV_ASOF)} 值与变化按上一期输入重算的值计（标 *）。" if added else ""))
    a(f"- 本期版本回算（current-vintage backcast）：用 {SD.d()} 输入版本回算 {SD.d(PREV_ASOF)}，"
      f"与{ref}的最大绝对差 {meta['backcast_max']:.2e}；历史 OHLC/复权价及事件资料可能修订，"
      "这不是历史复现误差。两类回算在 vol_forecast.csv 分列，周度变化仍以发布值为基准。")
    tf = rel(FACTS / "tick_classes.csv")
    oth = [t for t in vf.ticker if meta["tick_src"][t] != tf]
    grp = {}
    for t in oth:
        k = (meta["tick_src"][t].split("（")[0], vf.set_index("ticker").loc[t, "tick_class"])
        grp.setdefault(k, []).append(t)
    a(f"- 最小变动价位类别：{len(vf) - len(oth)} 只取 `{tf}`"
      + "".join(f"；{'、'.join(ts_)} 不在该表，按同一份 Cboe Penny 清单 `{f}` 的 OSI Root 判定，类别 {c}"
                for (f, c), ts_ in grp.items()) + "。")
    a(f"- 跳空：cc14 共同形状 × 名字尺度（k = 8），历史事件只用 d1 ≤ {SD.d()}。")
    a("- 合约 IV σ_K：mid 反解 Black-76（远期取平价远期）；delta = N(d1)，风险中性 P(被行权) = N(d2)。")
    a("- 现实口径 P(被行权)：模型 A（σ_P、跳空、股息），μ = μ1 = r + clip(β, 0.8, 2.0)·5%。")
    a("- 模型 A 公允价：同一定价器取 μ = r；相对公允 = (mid − 公允价)/vega，单位为波动率点（正值表示 mid 高于公允价）。")
    a("- IV/σ_P 两种：σ_K/σ_P（日历口径原值，跨财报时含事件方差）；剔除事件方差并换成交易日口径后的 σ_K,ex/σ_P（下表记作 \"扩散 IV/σ_P\"）。")
    allr = pd.concat(surfs.values(), ignore_index=True)
    nd = int((~np.isclose(allr.p_floor_spec_tick, allr.p_floor_A_tick)).sum())
    a(f"- 底价（有约束力）：p_floor_spec = 模型 A 公允价 + 费用 f·e^{{−rT}}（f = {core.FEE} 美元/股），"
      "p_floor_spec_tick 为按最小变动价位向上取整后的挂单下限（§3.2\"不低于公允价卖\"）；"
      "已登记在 K 被行权算减仓、不买回，所以不含买回成本。对照列 p_floor_A 为 cc14 的 p_min，另含 c_R1·P(被行权)·e^{−rT}"
      f"（c_R1 = 0.005 + 0.0001·S），差额最大 {num(float(allr.floor_cR1_term.max()), 3)} 美元/股；"
      f"两者取整后不同的合约 {nd} 张（共 {len(allr)} 张）。")
    fr = meta.get("fair_range")
    if fr is None:
        a("- 合理价区间上沿：本次运行没有读入估值区间，surface 的 fair_hi 与 eff_*_vs_fair_hi 为空；"
          "估值阶段写出 composite.csv 后重跑即可填上。")
    else:
        miss = [t for t in vf.ticker if t not in fr.index or not np.isfinite(fr.loc[t, "fair_hi"])]
        a(f"- 合理价区间上沿：取 `{meta['fair_range_path']}`（sha256 {meta['fair_range_sha'][:12]}…，报价口径），"
          f"覆盖 {len(vf) - len(miss)} 只" + (f"；{'、'.join(miss)} 不在该文件或上沿为空，相关列为空" if miss else "")
          + "。K + p 相对上沿 = (K + p)/fair_high − 1，正值表示被行权的有效卖出价高于区间上沿。")
    nocov = [t for t in vf.ticker if not bool(surfs[t].coverable.iloc[0])]
    a(f"- 容量：20%、30% 覆盖所需张数 ÷ OI，≤ {pct(CAP_MAX_FRAC, 0)} 记为满足；13F 无持仓的名字（coverable = False"
      + (f"：{'、'.join(nocov)}" if nocov else "：无") + "）没有可覆盖的股票，cap_ratio 为空、cap_ok 一律为 False，按登记的规则不能卖备兑 call。")
    a(f"- 价差 % = (ask − bid)/mid，≤ {pct(SPREAD_TIGHT, 0)} 记为窄价差。")
    a("")
    a("## 总表")
    a("")
    a("| 名字 | S | S 相对合理价上沿 | σ_P h21（{SD.d(PREV_ASOF)} → {SD.d()}） | F1 / EWMA h21 | σ_P / EWMA | IV30 原值 / 剔除财报 | IV30ex / σ_P | IV30ex / EWMA | 下一次财报 | 隐含 σ_E / 历史尺度 s | 0.20Δ 相对公允（25–70 天中位数，波动率点；σ 换 EWMA） |")
    a("|---|---:|---:|---|---|---:|---|---:|---:|---|---|---|")
    for _, v in vf.iterrows():
        t = v.ticker
        e = ei.set_index("ticker").loc[t]
        b = bucket_stats(surfs[t])
        r20 = b.loc[b.target == 0.20].iloc[0]
        frz = np.isfinite(v[f"sigma_P_{P}_published_h21"])
        p0 = pct(v[f"sigma_P_{P}_published_h21"]) if frz else pct(v[f"sigma_P_{P}_recomputed_h21"]) + "*"
        fh = float(surfs[t].fair_hi.iloc[0])
        a(f"| {t} | {num(v.S)} | {pct(v.S / fh - 1, 1, True) if np.isfinite(fh) else '无'} | {p0} → {pct(v.sigma_P_h21)} | {pct(v.sigma_F1_h21)} / {pct(v.sigma_F4_ewma_h21)} | "
          f"{num(v.sigma_P_h21 / v.sigma_F4_ewma_h21)} | {pct(v.iv30_raw)} / {pct(v.iv30_ex)} | {num(v.iv30_ex / v.sigma_P_h21)} | "
          f"{num(v.iv30_ex / v.sigma_F4_ewma_h21)} | "
          f"{e.next_announce}（{'已确认' if e.confirmed else '估计'}） | {pct(e.sigma_E_implied)} / {pct(e.jump_s_shrunk)} | "
          f"{num(r20.rich_med, 1, True)}；{num(r20.rich_ewma_med, 1, True)} |")
    a("")
    a("## 逐名")
    for _, v in vf.iterrows():
        t = v.ticker
        s = surfs[t]
        e = ei.set_index("ticker").loc[t]
        tt = ts[ts.ticker == t]
        lq = liq[liq.ticker == t]
        a("")
        a(f"### {t}")
        a("")
        pos = meta["positions"].loc[t]
        cov = bool(s.coverable.iloc[0])
        if cov:
            a(f"- 持仓（13F 股数）{int(pos.shares_13f):,} 股；20% 覆盖 {int(pos.contracts_20pct)} 张，30% 覆盖 {int(pos.contracts_30pct)} 张；"
              f"最小变动价位类别 {s.tick_class.iloc[0]}；候选 {len(s)} 张（{s.expiry.nunique()} 个到期，K ≥ S，DTE {DTE_LO}–{DTE_HI}）。")
        else:
            a(f"- 持仓：13F 显示本名持股 {int(pos.shares_13f):,} 股，30% 覆盖 {int(pos.contracts_30pct)} 张，没有可覆盖的股票，"
              f"按登记的规则（只卖由现有股票覆盖的 call）不能卖备兑 call；容量列（cap_ratio_20/30 为空，cap_ok_20/30 为 False）不适用。"
              f"以下曲面指标（{len(s)} 张，{s.expiry.nunique()} 个到期）只作期权定价参考；最小变动价位类别 {s.tick_class.iloc[0]}。")
        fr = meta.get("fair_range")
        if fr is not None and t in fr.index and np.isfinite(fr.loc[t, "fair_hi"]):
            fl, fh = float(fr.loc[t, "fair_lo"]), float(fr.loc[t, "fair_hi"])
            q = s[s.dte.between(WIN_LO, WIN_HI) & s.quote_valid & s.bid_ge_min]
            above = q[q.eff_sell_bid >= fh]
            a(f"- 合理价区间（估值阶段，报价口径）{num(fl)}–{num(fh)}；S {cmp_word(v.S, fh)}上沿，相对上沿 {pct(v.S / fh - 1, 1, True)}；"
              f"{WIN_LO}–{WIN_HI} 天、报价有效、bid ≥ {MIN_BID} 的 {len(q)} 张中，K + bid ≥ 上沿的 {len(above)} 张"
              + (f"（行权价 {num(above.strike.min())}–{num(above.strike.max())}）" if len(above) else "") + "。")
        else:
            a("- 合理价区间：估值阶段没有给出本名的上沿。")
        # 期限结构
        fe = (f"F5 的名字固定效应为本股自有" if v.f5_fe_prior_h21 == "own" else
              f"F5 的名字固定效应不足 126 个训练行，按先验（{v.f5_fe_prior_h21}）收缩，本股权重 {num(v.f5_fe_w_h21)}")
        a(f"- σ 口径：{fe}；同日 F1 {pct(v.sigma_F1_h21)}、EWMA {pct(v.sigma_F4_ewma_h21)}、F5 用 08-31 系数 {pct(v.sigma_F5_fit0831_h21)}（均为 h21）；"
          + (f"{SD.d(PREV_ASOF)} 发布值 {pct(v[f'sigma_P_{P}_published_h21'])}" if np.isfinite(v[f"sigma_P_{P}_published_h21"])
             else f"无 {SD.d(PREV_ASOF)} 发布值，用上一期输入重算的值 {pct(v[f'sigma_P_{P}_recomputed_h21'])}")
          + f"，变化 {num(v.d_sigma_P_h21_pts, 1, True)} 个波动率点；σ_P 为 EWMA 的 {num(v.sigma_P_h21 / v.sigma_F4_ewma_h21)} 倍。")
        a(f"- 期限结构：σ_P（h21）{pct(v.sigma_P_h21)}，h42 {pct(v.sigma_P_h42)}；"
          f"IV30 剔除财报 {pct(v.iv30_ex)}，为 σ_P 的 {num(v.iv30_ex / v.sigma_P_h21)} 倍（{cmp_word(v.iv30_ex, v.sigma_P_h21)} σ_P）。")
        if len(tt):
            mon = tt[tt.is_monthly]
            a("")
            a("| 到期 | DTE | 月度 | 跨财报 | ATM IV | 扩散 IV（剔除财报，交易日） | 扩散 IV/σ_P | 远期波动（上一到期起） | IV 0.30Δ | 0.20Δ | 0.10Δ | 0.20Δ/ATM | 0.10Δ/ATM | 0.20Δ 相对公允 |")
            a("|---|---:|:-:|:-:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
            for _, r in tt.iterrows():
                a(f"| {r.expiry} | {r.dte} | {'是' if r.is_monthly else ''} | {'是' if r.cross_earnings else ''} | {pct(r.atm_iv)} | {pct(r.atm_iv_ex_trd)} | "
                  f"{num(r.atm_ex_trd_over_sigmaP)} | {pct(r.fwd_vol_from_prev)} | {pct(r.iv_d30)} | {pct(r.iv_d20)} | {pct(r.iv_d10)} | "
                  f"{num(r.skew_d20)} | {num(r.skew_d10)} | {num(r.rich_vp_mid_d20, 1, True)} |")
            a("")
            if len(mon):
                f0, f1 = mon.iloc[0], mon.iloc[-1]
                a(f"- 月度到期的 ATM IV 从 {f0.expiry}（{f0.dte} 天）{pct(f0.atm_iv)} 到 {f1.expiry}（{f1.dte} 天）{pct(f1.atm_iv)}；"
                  f"剔除财报后的扩散 IV 从 {pct(f0.atm_iv_ex_trd)} 到 {pct(f1.atm_iv_ex_trd)}。")
            sk = tt[np.isfinite(tt.skew_d10)]
            if len(sk):
                a(f"- 偏度：0.10Δ 的 IV 与 ATM 之比在 {len(sk)} 个到期上为 {num(sk.skew_d10.min())}–{num(sk.skew_d10.max())}，"
                  f"中位数 {num(sk.skew_d10.median())}；0.20Δ 之比中位数 {num(tt.skew_d20.median())}；"
                  f"虚值 call 斜率 dσ/d ln K 中位数 {num(tt.slope_dIV_dlnK.median())}（{(tt.slope_dIV_dlnK > 0).sum()} 个到期为正、{(tt.slope_dIV_dlnK < 0).sum()} 个为负）。")
        # 财报
        a(f"- 财报：下一次 {e.next_announce}（{e.timing}，{STATUS_ZH.get(e.status, e.status)}），距 {SD.d()} {int(e.cal_days_to_d)} 天；"
          f"期限结构隐含 σ_E {pct(e.sigma_E_implied)}（{e.iv_case}；pre_post {pct(e.sigma_E_prepost)}，post 回归 {pct(e.sigma_E_postreg)}），"
          f"折合期望绝对跳空 {pct(e.implied_abs_move)}；历史两日跳空 {e.hist_n} 次，sd {pct(e.hist_sd)}、平均绝对值 {pct(e.hist_mean_abs)}、"
          f"最近 {e.hist_n_last8} 次平均绝对值 {pct(e.hist_mean_abs_last8)}；跳空模型尺度 s {pct(e.jump_s_shrunk)}。"
          f"隐含 σ_E / s = {num(e.ratio_sigmaE_to_s)}，隐含期望绝对跳空 / 历史平均绝对值 = {num(e.ratio_implied_abs_to_hist_mean_abs)}。"
          + (f"{SD.d(PREV_ASOF)} 时点隐含 σ_E {pct(e[f'sigma_E_implied_{P}'])}。" if np.isfinite(e.get(f"sigma_E_implied_{P}", np.nan)) else "")
          + (f"首个跨财报到期的总方差中事件方差占 {pct(e.event_var_share_post)}。" if np.isfinite(e.event_var_share_post) else ""))
        if not bool(e.confirmed):
            a("- 财报日为估计值：各到期的跨财报标记、n_ex 与隐含 σ_E 都按这个日期计算，公司公布实际日期后须重算。")
        if isinstance(e.iv_note, str) and e.iv_note:
            a(f"- 期限结构剔除说明：{e.iv_note}")
        # 曲面相对贵
        b = bucket_stats(s)
        a("")
        a(f"按 delta 档汇总（{WIN_LO}–{WIN_HI} 天、报价有效、bid ≥ {MIN_BID}；中位数）：")
        a("")
        a("| 档 | 张数 | 相对公允 mid（波动率点） | 相对公允 bid | 相对公允 mid（σ 换 EWMA） | 扩散 IV/σ_P | σ_K/ATM | 价差 % | 年化 bid 权利金 | 现实 P(被行权) | 风险中性 P(被行权) | K + bid 相对合理价上沿 |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for _, r in b.iterrows():
            a(f"| {r.target:.2f}±{DELTA_BAND:.2f} | {int(r.n)} | {num(r.rich_med, 1, True)} | {num(r.rich_bid_med, 1, True)} | {num(r.rich_ewma_med, 1, True)} | {num(r.ivsp_med)} | "
              f"{num(r.skew_med)} | {pct(r.spread_med)} | {pct(r.ann_bid_med)} | {pct(r.pr_med)} | {pct(r.prn_med)} | {pct(r.eff_fh_med, 1, True)} |")
        # 流动性
        a("")
        a("流动性（每个到期：K ≥ S 的行权价数、有 OI 的个数、0.05–0.40Δ 内窄价差且 30% 覆盖 ≤ OI 的 25% 的个数、OI 最大的行权价）"
          + ("：" if cov else "；本名无持仓，容量一列记为不适用："))
        a("")
        a("| 到期 | DTE | 月度 | 行权价数 | OI>0 | 总 OI | 0.05–0.40Δ 个数 | 其中窄价差 | 再满足 30% 容量 | 该档价差中位数 | OI 最大的 K（OI，Δ，价差） |")
        a("|---|---:|:-:|---:|---:|---:|---:|---:|---:|---:|---|")
        for _, r in lq.iterrows():
            a(f"| {r.expiry} | {r.dte} | {'是' if r.is_monthly else ''} | {r.n_strikes} | {r.n_oi_pos} | {int(r.oi_total):,} | {r.n_band} | "
              f"{r.n_band_tight} | {r.n_band_tight_cap30 if cov else '不适用'} | {pct(r.median_spread_band)} | "
              f"{num(r.maxoi_strike, 1)}（{int(r.maxoi_oi) if np.isfinite(r.maxoi_oi) else 0:,}，{num(r.maxoi_delta)}，{pct(r.maxoi_spread)}） |")
        w = s[s.dte.between(WIN_LO, WIN_HI) & s.quote_valid & s.bid_ge_min & s.spread_ok & s.cap_ok_30 & s.delta.between(0.05, 0.40)]
        a("")
        if not cov:
            a("本名无持仓，不列满足 30% 容量的合约。")
        elif len(w):
            top = w.sort_values("oi", ascending=False).head(6)
            a(f"{WIN_LO}–{WIN_HI} 天内同时满足窄价差、30% 容量、0.05–0.40Δ 的合约 {len(w)} 张（{w.expiry.nunique()} 个到期）；按 OI 前 {len(top)} 张：")
            a("")
            a("| 合约 | DTE | Δ | bid / ask | 价差 % | OI | σ_K/σ_P | 相对公允 mid | 底价（取整） | 年化 bid | K + bid 相对 S | K + bid 相对合理价上沿 | 现实 P | 跨财报 |")
            a("|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|:-:|")
            for _, r in top.iterrows():
                a(f"| {r.contract} | {r.dte} | {num(r.delta)} | {num(r.bid)} / {num(r.ask)} | {pct(r.spread_pct)} | {int(r.oi):,} | {num(r.iv_over_sigmaP)} | "
                  f"{num(r.rich_vp_mid, 1, True)} | {num(r.p_floor_spec_tick)} | {pct(r.ann_prem_bid)} | {pct(r.eff_bid_vs_S, 1, True)} | {pct(r.eff_bid_vs_fair_hi, 1, True)} | "
                  f"{pct(r.p_assign_real)} | {'是' if r.cross_earnings else ''} |")
        else:
            a(f"{WIN_LO}–{WIN_HI} 天内没有同时满足窄价差、30% 容量、0.05–0.40Δ 的合约。")
    a("")
    a("## 文件")
    a("")
    a("| 文件 | 内容 |")
    a("|---|---|")
    a("| `surface_<T>.csv` | 每只一份：K ≥ S、DTE 7–110 的全部 call，§3.1 全部指标（列说明见下） |")
    a("| `term_skew.csv` | 每个到期的 ATM IV、剔除财报后的扩散 IV、远期波动、0.30/0.20/0.10Δ 与 K/F = 1.05/1.10/1.20 的 IV 及其与 ATM 之比、虚值斜率 |")
    a("| `earnings_implied.csv` | 期限结构隐含 σ_E（cc14 规则与两种对照）与历史两日跳空 |")
    a(f"| `vol_forecast.csv` | σ_P（F5，{SD.d()}）、F1、F4（EWMA）、旧系数对照、{SD.d(PREV_ASOF)} 发布值；"
      "recomputed/repro_diff 为上一期输入的严格复现，current_vintage_backcast/backcast_diff 为本期版本回算及与发布值之差 |")
    a("| `liquidity.csv` | 每个到期的流动性汇总 |")
    a("| `run_manifest.json` | 输入与代码 sha256、参数、运行时间、输出 sha256 |")
    a("")
    a("surface 主要列：bid/ask/mid、spread_pct、oi、volume、is_monthly；iv_K（mid 反解）、iv_K_bid、delta、p_assign_rn（N(d2)）、"
      "p_assign_real（模型 A，μ1）、p_assign_real_mu_r；sigma_P、iv_over_sigmaP、iv_ex_trd_over_sigmaP、skew_vs_atm；"
      "ann_prem_bid、ann_prem_mid；eff_sell_bid/mid（K + p）及相对 S、相对合理价上沿（fair_hi、eff_*_vs_fair_hi）；"
      "cross_earnings、event_d、sigma_E_implied；shares_13f、coverable（13F 持股 > 0 且 30% 覆盖 ≥ 1 张）、n20、n30、cap_ratio_20/30（无持仓为空）、cap_ok_20/30（无持仓一律 False）；tick_class、tick_at_bid；"
      "fair_A、rich_vp_mid、rich_vp_bid（波动率点）、fair_A_ewma 与 rich_vp_mid_ewma（σ 换 EWMA 的敏感性）；p_floor_spec（公允价 + 费用，§3.2 的底价，有约束力）、"
      "p_floor_spec_tick（按最小变动价位向上取整，挂单下限）、mid_minus_floor_spec；对照 p_floor_A、p_floor_A_tick、mid_minus_floor"
      "（cc14 p_min，另含 c_R1·P）与两者之差 floor_cR1_term。")
    a("")
    a("复算：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/options.py`；"
      "测试：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_options.py`。")
    return "\n".join(L) + "\n"


# ================================================================== 主程序
def input_files(fair_range_path=None) -> list[Path]:
    fs = [SD.CHAIN_PATHS[t] for t in TICKERS]
    if fair_range_path is not None:
        fs.append(Path(fair_range_path))
    fs += [SD.REFRESH / n for n in ("prices_daily.csv", "trading_calendar.csv", "ticker_meta.csv", "earnings_dates.csv",
                                    "dividends.csv", "positions.csv", "dtb3_daily.csv")]
    fs += [FACTS / "tick_classes.csv", penny_list_path(), SIGMA_PREV, IV30_COMPARE, ROOT / "research" / "cc14" / "vol" / "selection.json", SPEC]
    fs += prior_vol_input_files()
    for t in common.POOL:
        f = vol.iv_sources().get(t)
        if f is not None:
            fs.append(Path(f))
    return fs


def code_files() -> list[Path]:
    m = ROOT / "src" / "cc14" / "model"
    return [Path(__file__).resolve(), ROOT / "src" / "cc14" / "sell" / "data.py",
            m / "common.py", m / "core.py", m / "vol.py", m / "jumps.py"]


def resolve_fair_range(arg) -> Path | None:
    """'auto'（默认）：估值阶段的 composite.csv 存在就用；'none'：不用；其他：给定路径。"""
    if arg is None or str(arg).lower() == "none":
        return None
    if str(arg).lower() == "auto":
        return FAIR_RANGE_DEFAULT if FAIR_RANGE_DEFAULT.exists() else None
    p = Path(arg)
    return p if p.is_absolute() else ROOT / p


def run(fair_range_path=None) -> dict:
    t_start = datetime.now(timezone.utc)
    OUT.mkdir(parents=True, exist_ok=True)
    fair_range = load_fair_range(fair_range_path)
    tcs, tc_src = tick_classes()
    prev_iv = pd.read_csv(IV30_COMPARE).set_index("ticker")
    surfs, ts_all, ei_rows, liq_all, notes = {}, [], [], [], {}
    with SD.use_refresh():
        assert common.ASOF == ASOF and common.CC == SD.REFRESH
        vf, diag = vol_forecasts()
        r = SD.rate(ASOF)
        dtb = SD._dtb3_refresh()
        r_date = dtb[dtb.index <= ASOF].index[-1]
        pos_all = SD.load_positions()
        vf = vf.set_index("ticker")
        extra = {}
        for t in TICKERS:
            S = SD.close_raw(t, ASOF)
            chain = SD.load_chain(t, ASOF)
            S_chain = float(chain.underlying_price.median())
            term = term_for(t, chain, S, r)
            ei = event_implied(term, t)
            beta = beta_for(t)
            ctx = {"S": S, "r": r, "chain": chain, "term": term, "vf": vf.loc[t], "ei": ei, "beta": beta,
                   "tick_class": tcs.loc[t], "pos": pos_all.loc[t], "fair_range": fair_range}
            s = surface(t, ctx)
            surfs[t] = s
            ts_all.append(term_skew_rows(t, term, s, ctx))
            ei_rows.append(earnings_row(t, ei, prev_iv))
            liq_all.append(liquidity_rows(s))
            extra[t] = {"S": S, "S_chain": S_chain, "S_chain_dev": S_chain / S - 1, "iv30_raw": ei["iv30_raw"],
                        "iv30_ex": ei["iv30_ex"], "beta_raw": beta["beta_raw"], "beta_source": beta["beta_source"],
                        "mu1": float(core.mu1(r, beta["beta_raw"])), "r": r,
                        "n_fwd_fallback": int((term.F_src != "parity").sum()),
                        "tick_class": tcs.loc[t], "tick_class_src": tc_src[t]}
            notes[t] = {"n_rows": int(len(s)), "n_expiries": int(s.expiry.nunique()),
                        "n_iv_nan": int((~np.isfinite(s.iv_K)).sum()), "n_invalid_quote": int((~s.quote_valid).sum())}
    vf = vf.join(pd.DataFrame.from_dict(extra, orient="index")).reset_index()
    cols = ["ticker", "asof", "S", "S_chain", "S_chain_dev", "r", "sigma_method",
            "sigma_P_h21", "sigma_P_h42", "sigma_F1_h21", "sigma_F1_h42", "sigma_F4_ewma_h21", "sigma_F4_ewma_h42",
            "sigma_F5_fit0831_h21", "sigma_F5_fit0831_h42", "fit_date_h21", "fit_date_h42",
            f"sigma_P_{P}_published_h21", f"sigma_P_{P}_published_h42", f"sigma_P_{P}_recomputed_h21", f"sigma_P_{P}_recomputed_h42",
            f"repro_diff_{P}_h21", f"repro_diff_{P}_h42",
            f"sigma_P_{P}_current_vintage_backcast_h21", f"sigma_P_{P}_current_vintage_backcast_h42",
            f"backcast_diff_{P}_h21", f"backcast_diff_{P}_h42", "d_sigma_P_h21_pts", "d_sigma_P_h42_pts", "d_sigma_P_src",
            f"sigma_F1_{P}_published_h21", f"sigma_F1_{P}_published_h42",
            "f5_fe_prior_h21", "f5_fe_w_h21", "f5_fe_prior_h42", "f5_fe_w_h42", "n_diffusion_obs",
            "iv30_raw", "iv30_ex", "beta_raw", "beta_source", "mu1", "n_fwd_fallback", "tick_class", "tick_class_src"]
    vf = vf[cols]
    vf["iv30_ex_over_sigmaP_h21"] = vf.iv30_ex / vf.sigma_P_h21
    ts = pd.concat(ts_all, ignore_index=True)
    ei = pd.DataFrame(ei_rows)
    liq = pd.concat(liq_all, ignore_index=True)

    outs = {}
    for t, s in surfs.items():
        p = OUT / f"surface_{t}.csv"
        s.to_csv(p, index=False)
        outs[p.name] = p
    for name, df in (("term_skew.csv", ts), ("earnings_implied.csv", ei), ("vol_forecast.csv", vf), ("liquidity.csv", liq)):
        p = OUT / name
        df.to_csv(p, index=False)
        outs[name] = p
    meta = {"r": float(r), "r_date": r_date.date(), "r_disc": float(dtb.loc[r_date]), "sigma_method": vol.selected_method(),
            "repro_max": float(np.nanmax(np.abs(vf[[f"repro_diff_{P}_h21", f"repro_diff_{P}_h42"]].values))),
            "backcast_max": float(np.nanmax(np.abs(vf[[f"backcast_diff_{P}_h21", f"backcast_diff_{P}_h42"]].values))),
            "positions": pos_all, "tick_src": tc_src, "fair_range": fair_range,
            "fair_range_path": rel(fair_range_path) if fair_range_path else None,
            "fair_range_sha": sha256(Path(fair_range_path)) if fair_range_path else None}
    md = build_md(vf, ei, ts, liq, surfs, meta)
    p = OUT / "OPTIONS.md"
    p.write_text(md, encoding="utf-8")
    outs["OPTIONS.md"] = p
    man = {
        "schema": "cc14-sell-options-manifest/1",
        "spec": {"path": rel(SPEC), "sha256": sha256(SPEC), "section": "§3.1"},
        "run_at_utc": t_start.isoformat(timespec="seconds"),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "command": " ".join(["python3 -W ignore", rel(Path(__file__))] + ([f"--fair-range {rel(fair_range_path)}"] if fair_range_path else ["--fair-range none"])),
        "params": {"asof": str(ASOF.date()), "dte_range": [DTE_LO, DTE_HI], "fit_dates": [str(d.date()) for d in FIT_DATES],
                   "sigma_method": vol.selected_method(), "h_rule": "core.nearest_h(N − n_ex) ≤ 30 → h21，否则 h42",
                   "jump_k": jumps.K_SHRINK, "mu_fair": "r", "mu_real": "mu1 = r + clip(beta,0.8,2.0)*0.05",
                   "cap_max_frac": CAP_MAX_FRAC, "spread_tight": SPREAD_TIGHT, "min_bid": MIN_BID,
                   "target_deltas": list(TARGET_DELTAS), "delta_band": DELTA_BAND, "window": [WIN_LO, WIN_HI],
                   "fee": core.FEE, "r": float(r), "r_date": str(r_date.date()),
                   "fair_range": rel(fair_range_path) if fair_range_path else None,
                   "fair_range_sha256": meta["fair_range_sha"],
                   "floor_binding": "p_floor_spec_tick = round_sell_up((C(r) + f)·e^{−rT})；p_floor_A（cc14 p_min，含 c_R1·P）只作对照"},
        "runtime_pointer": f"cc14.sell.data.use_refresh()：common.CC/ASOF/CHAIN_PATHS/_dtb3 临时指向 {rel(SD.REFRESH)} 与 {rel(SD.CHAIN_DIR)}，退出恢复；不改 cc14 文件",
        "inputs": {rel(f): sha256(f) for f in input_files(fair_range_path)},
        "code": {rel(f): sha256(f) for f in code_files()},
        "outputs": {rel(p): sha256(p) for p in outs.values()},
        "tickers": TICKERS,
        "per_name": notes,
        "diagnostics": {f"repro_max_abs_diff_{P}": meta["repro_max"],
                        f"current_vintage_backcast_max_abs_diff_{P}": meta["backcast_max"], **diag},
        "network": "无（只读本地文件）",
    }
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return {"vf": vf, "ei": ei, "ts": ts, "liq": liq, "surfs": surfs, "manifest": man}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fair-range", default="auto",
                    help="auto（默认，读 research/cc14/sell/valuation/composite.csv）、none，或 CSV 路径（ticker, fair_lo/fair_hi 或 fair_low/fair_high）")
    a = ap.parse_args(argv)
    res = run(resolve_fair_range(a.fair_range))
    vf = res["vf"]
    print(vf[["ticker", "S", "sigma_P_h21", "sigma_P_h42", "iv30_ex", "iv30_ex_over_sigmaP_h21", f"repro_diff_{P}_h21"]].to_string(index=False))
    print(f"written: {rel(OUT)}  rows: " + ", ".join(f"{t} {len(s)}" for t, s in res["surfs"].items()))


if __name__ == "__main__":
    main()
