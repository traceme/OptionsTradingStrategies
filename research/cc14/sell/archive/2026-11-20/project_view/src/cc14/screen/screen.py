"""cc14 当前筛选（规格 research/cc14/MODEL_SPEC.md v0.3 §0.1、§6、§7、§9、§10、§11 表、§12、§16）。

决策日 ASOF = 2026-09-25（周五收盘）。十四只逐名：
  1. 输入（inputs.csv）：S、r、β、μ0–μ4、σ_P 与备选（含 v0.3 smearing 修订前的 σ_P、分段偏差比、偏差比放大的 σ）、
     跳空尺度、下一次财报、窗口内股息、分层、δ（§13.4 校准）、回测证据等级（§16 第 1 条）；
  2. 候选（candidates_<T>.csv）：25 ≤ DTE ≤ 70、K ≥ S 的全部 call，模型 A、B 各一套 §7 指标、μ*、σ*、g*、
     三项分解、σ_M、p_min、容量三项、最小变动价位、过滤、"更划算"（δ 取 §13.4 校准值，状态取 delta.json 的 status 原文）、稳健、
     两条规则的排序、单名压力（R_own、R_pool、R_stress、每张损失）；
  3. 选约（selection.csv）：用户规则与对照规则，§12 压力限额（D11 默认 25 bp，按 A、B 层市值分配）、§10 覆盖；
  4. §11.7 v0.3 单一行权价规则（split_plan.csv）：总张数 ≤ 所选行权价一日分批上限时只用一个行权价，超过时才拆；
  5. 结论（decisions.csv）：分层（含 < 1 bp 权利金规则）、模型结论与闸门状态分列、§16 决策卡数字、回测证据等级；
  6. 底价表（pmin_tables.csv）、阈值表（threshold_tables.csv）、压力限额（stress_limits.csv）、
     敏感性（sensitivity.csv，含 δ 与 σ 口径变体）、闸门（gates.csv 为 §9.0 宽表，gates_long.csv 为长表 + 筛选状态）、
     回测证据（backtest_evidence.csv）、校准摘要（calibration_used.csv）、与上一版决策的对照（decision_changes.csv）、
     列说明（columns.csv）、运行清单（run_manifest.json）。
组合层压力与模拟见 portfolio.py（读本脚本输出）。

口径说明（与规格的偏离另见 SCREEN.md "偏离与口径"）
- S 用 prices_daily 的 09-25 未复权收盘 close_raw（v0.3 §1）；链文件 underlying_price 只作核对。
- σ_P：按 N − n_ex 最接近的 ξ 网格 h 决定用 21 日（h ≤ 30）或 42 日（h > 30）预测，模型 A 与 B 相同（§4 映射）。
- 模型 B 的 ξ 用 xi_pool 的 xi 列（全样本去均值）、名字等权权重 w。
"""
from __future__ import annotations

import hashlib
from itertools import combinations
import json
import math
import sys
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps  # noqa: E402

ASOF = common.ASOF
OUT = ROOT / "research" / "cc14" / "screen"
VOL = ROOT / "research" / "cc14" / "vol"
JMP = ROOT / "research" / "cc14" / "jumps"
FACTS = ROOT / "research" / "cc14" / "facts"
XI_POOL = common.DATA / "cc14" / "model" / "xi_pool.parquet"

CAL = ROOT / "research" / "cc14" / "backtest" / "calibration"
BT = ROOT / "research" / "cc14" / "backtest"
PREV_DECISIONS = OUT / "decisions_prev_v02.csv"   # 上一版（v0.2 输入）决策的存档，用于逐名对照

D11_BP = core.D11_DEFAULT_BP          # §12 默认建议 25 bp
TIER_A_BP, TIER_B_BP, PREM_MIN_BP = 100.0, 10.0, 1.0
R_OWN_START = pd.Timestamp("2018-01-01")
R_OWN_MIN_DAYS = 756                   # §12：不足 756 个交易日标"历史不足"（R_stress 仍取 max(R_own, R_pool)）
BETA_PEERS = ("NBIS", "CRWV", "TEM")   # β 不足 52 周时的同业（沿用 §5(b) 类比组）
PMIN_MULTS = core.PMIN_GRID
SIGMA_ALTS = ("F1", "F2", "F3", "F4", "F6", "F7")
SIGMA_BIAS_COLS = tuple(f"bias_{m}_{h}_{p}" for m in ("P", "F1") for h in ("h21", "h42") for p in ("P1", "P2", "P3", "ALL")) + \
    tuple(f"n_bias_{h}_{p}" for h in ("h21", "h42") for p in ("P1", "P2", "P3", "ALL")) + \
    ("sigma_P_adjP3_h21", "sigma_P_adjP3_h42", "sigma_P_adjALL_h21", "sigma_P_adjALL_h42",
     "sigma_sens_hi_h21", "sigma_sens_hi_h42", "sigma_sens_lo_h21", "sigma_sens_lo_h42")
SIGMA_BIAS_TEXT = ("underfc_P3_h21", "underfc_P3_h42", "sigma_sens_hi_src_h21", "sigma_sens_hi_src_h42",
                   "sigma_sens_lo_src_h21", "sigma_sens_lo_src_h42")
# 敏感性里的 σ 变体：备选方法、IV30ex，以及 v0.3 修订前 σ_P、"σ 低估"敏感性（单侧 P_adjP3up = σ_P × √max(1, 2025–26 偏差比)；
# 双侧 P_adjP3 = σ_P × √2025–26 偏差比，偏差比 < 1 时会把 σ 调低，只作对照）、候选 σ 上界
SIGMA_VARIANTS_EXTRA = ("P_lognorm", "P_adjP3up", "P_adjP3", "sens_hi")
# 单侧 σ 低估变体的列（由 sigma_current.csv 的 sigma_P 与 bias_P_*_P3 现场计算，不在 sigma_current.csv 里）
SIGMA_ADJ_UP_COLS = ("sigma_P_adjP3up_h21", "sigma_P_adjP3up_h42")



# ================================================================== §13.4 校准与 §16 回测证据
def screen_sigma_method() -> str:
    return json.loads((VOL / "selection.json").read_text(encoding="utf-8"))["current_screening_method"]


def load_delta(path: Path | None = None, meth: str | None = None) -> dict:
    """§9.1 的 δ：决策用的 δ 就是 research/cc14/backtest/calibration/delta.json 的 delta_for_decisions.delta（校准负责人的
    明确指定）。by_sigma 与 by_group 只作交叉核对：delta_for_decisions 的 σ 方法须等于本筛选 σ_P 的方法、σ 键须等于
    by_sigma 里该方法的唯一键，δ 须与 by_sigma[键].delta 以及 by_group[键][primary.group][primary.period].delta 逐位相等，
    primary.mu 须为 "ghat"（§13.4(e) 的 δ 定义在 μ = ĝ 下），better_calibrated_sigma.choice 须等于本筛选 σ_P 的方法；
    delta_for_decisions.sigma、status、better_calibrated_sigma 缺失也报错。δ 的状态一律取 delta.json 的 status 原文。
    任何一处对不上都报错，不静默回退，也不自行挑另一组。
    主口径（primary）由校准阶段预先规定；§9.1 本身没有规定用哪一组。同一 σ 下各组（持仓组、对照组、合并组；全期、
    μ = ĝ）的 δ 另存于 out["groups"]，作敏感性。path、meth 仅供测试注入。"""
    raw = (path or (CAL / "delta.json")).read_bytes()      # 只读一次：δ、状态与 calibration_used.csv 都取自这一份内容
    d = json.loads(raw.decode("utf-8"))
    meth = meth or screen_sigma_method()
    st = d.get("status")
    if not isinstance(st, str) or not st.strip():
        raise ValueError("delta.json 缺少 status 字段（δ 的校准状态须由校准阶段写明）")
    keys = [k for k, v in d["by_sigma"].items() if v["sigma_method"] == meth]
    if len(keys) != 1:
        raise ValueError(f"delta.json 没有与筛选 σ 方法 {meth} 对应的唯一一套 δ（有 {list(d['by_sigma'])}）")
    k = keys[0]
    dfd = d["delta_for_decisions"]
    if dfd["sigma_method"] != meth:
        raise ValueError(f"delta.json 的 delta_for_decisions 用 {dfd['sigma_method']}，筛选用 {meth}")
    if "sigma" not in dfd:
        raise ValueError("delta.json 的 delta_for_decisions 缺少 sigma 键，无法核对它对应 by_sigma 的哪一套 δ")
    if dfd["sigma"] != k:
        raise ValueError(f"delta.json 的 delta_for_decisions.sigma = {dfd['sigma']}，与 by_sigma 中 {meth} 的键 {k} 不符")
    bc = d.get("better_calibrated_sigma")
    if not isinstance(bc, dict) or "choice" not in bc:
        raise ValueError("delta.json 缺少 better_calibrated_sigma.choice（§13.4 σ 口径裁决）")
    if bc["choice"] != meth:
        raise ValueError(f"delta.json 的 better_calibrated_sigma.choice = {bc['choice']}，与筛选 σ_P 方法 {meth} 不符"
                         f"（校准阶段判定另一口径更可靠，筛选不能照旧用 {meth}）")
    if "choice_key" in bc and bc["choice_key"] != k:
        raise ValueError(f"delta.json 的 better_calibrated_sigma.choice_key = {bc['choice_key']}，与 by_sigma 中 {meth} 的键 {k} 不符")
    if d["primary"].get("mu") != "ghat":
        raise ValueError(f"delta.json 的 primary.mu = {d['primary'].get('mu')}，§13.4(e) 的 δ 须在 μ = ĝ 下校准")
    if abs(float(dfd["delta"]) - float(d["by_sigma"][k]["delta"])) > 1e-15:
        raise ValueError(f"delta.json 的 delta_for_decisions.delta = {dfd['delta']} 与 by_sigma[{k}].delta = "
                         f"{d['by_sigma'][k]['delta']} 不符（主口径与决策用 δ 不一致）")
    alt = {kk: v for kk, v in d["by_sigma"].items() if kk != k}
    out = {"key": k, "sigma_method": meth, "status": st, "primary": d["primary"], "definition": d["definition"],
           "raw": d, "sha256": hashlib.sha256(raw).hexdigest()}
    for kk, v in [(k, d["by_sigma"][k])] + list(alt.items()):
        pre = "" if kk == k else f"{v['sigma_method']}_"
        for f_ in ("delta", "delta_lo", "delta_hi", "delta_raw", "delta_raw_lo", "delta_raw_hi", "delta_sw",
                   "delta_raw_sw_lo", "delta_raw_sw_hi", "n_cand", "n_eff", "n_quarters", "n_names"):
            out[pre + f_] = v[f_]
    out["alt_methods"] = [v["sigma_method"] for v in alt.values()]
    pg, pp = d["primary"]["group"], d["primary"]["period"]
    grp = d.get("by_group", {}).get(k, {})
    if pg not in grp or pp not in grp[pg] or abs(float(grp[pg][pp]["delta"]) - float(out["delta"])) > 1e-15:
        raise ValueError(f"delta.json 的 by_group[{k}][{pg}][{pp}] 与 by_sigma[{k}] 的主口径 δ 对不上")
    out["delta"] = float(dfd["delta"])   # 决策 δ 以 delta_for_decisions 为准（上面已核对与 by_sigma、by_group 逐位相等）
    out["groups"] = {g: {f_: v[pp].get(f_) for f_ in ("delta", "delta_lo", "delta_hi", "delta_raw", "delta_raw_lo",
                                                      "delta_raw_hi", "n_cand", "n_eff", "n_names", "n_quarters", "ci_flag")}
                     for g, v in grp.items() if pp in v}
    out["better_calibrated_sigma"] = bc
    return out


DELTA = load_delta()
DELTA_WC = float(DELTA["delta"])       # §9.1 赢家诅咒修正 δ（占 S 的比例）
DELTA_STATUS = DELTA["status"]
DELTA_ALT = {m: float(DELTA[f"{m}_delta"]) for m in DELTA["alt_methods"]}   # 敏感性：其他 σ 口径校准出的 δ
# 敏感性：同一 σ、同一期间下主口径以外各组（持仓组、对照组）的 δ（§9.1 未规定用哪一组，见 open issue）
DELTA_GROUP = {g: float(v["delta"]) for g, v in DELTA["groups"].items() if g != DELTA["primary"]["group"]}
GROUP_LAB = {"holding": "持仓组", "control": "对照组", "pooled": "合并组"}
BT_STRATEGY = f"M-μ1[{DELTA['key']}]"   # §16 证据等级所用回测策略：用户规则、μ1、与筛选相同的 σ（§13.2）
BT_STRATEGY_MU2 = f"M-μ2g15[{DELTA['key']}]"   # 补充：INTC、LITE 的 μ2 机械回放（§13.2）
EVIDENCE_LEVELS = ("有且 CI 不含 0", "有但 CI 跨 0", "样本不足", "无")


def grade_from_metrics(r) -> str:
    """与 src/cc14/backtest/strategies.py 相同的判级（全期 ann_excess 的季度块自助 CI）。"""
    if r is None:
        return "无"
    if isinstance(r.sample_flag, str) and r.sample_flag:
        return "样本不足"
    if isinstance(r.ci_flag, str) and r.ci_flag:
        return f"有但不报 CI（{r.ci_flag}）"
    if np.isfinite(r.ann_excess_lo) and (r.ann_excess_lo > 0 or r.ann_excess_hi < 0):
        return "有且 CI 不含 0（" + ("为正" if r.ann_excess_lo > 0 else "为负") + "）"
    return "有但 CI 跨 0"


def grade_level(grade: str) -> str:
    """§16 第 1 条的四档：有且 CI 不含 0 / 有但 CI 跨 0 / 样本不足 / 无。"有但不报 CI（块数 < 8）"归入样本不足。"""
    if grade.startswith("有且 CI 不含 0"):
        return "有且 CI 不含 0"
    if grade.startswith("有但 CI 跨 0"):
        return "有但 CI 跨 0"
    if grade.startswith("样本不足") or grade.startswith("有但不报 CI"):
        return "样本不足"
    return "无"


@lru_cache(maxsize=None)
def bt_metrics() -> pd.DataFrame:
    return pd.read_csv(BT / "metrics_by_name.csv")


@lru_cache(maxsize=None)
def bt_evidence() -> pd.DataFrame:
    return pd.read_csv(BT / "evidence.csv")


def _bt_row(ticker: str, strategy: str, period: str):
    m = bt_metrics()
    r = m[(m.strategy == strategy) & (m.ticker == ticker) & (m.period == period)]
    return None if r.empty else r.iloc[0]


def backtest_evidence(ticker: str) -> dict:
    """§16 第 1 条：该名字在与筛选规则对应的回测策略（BT_STRATEGY）上的证据等级与数字。
    等级取 evidence.csv（回测阶段的判级）；与 metrics_by_name.csv 的全期行按同一规则重判，不一致时报错。"""
    ev = bt_evidence()
    e = ev[(ev.ticker == ticker) & (ev.strategy == BT_STRATEGY)]
    e_any = ev[ev.ticker == ticker]
    note = ""
    if len(e_any):
        nn = e_any.note.dropna()
        note = str(nn.iloc[0]) if len(nn) else ""
    ra, rx = _bt_row(ticker, BT_STRATEGY, "all"), _bt_row(ticker, BT_STRATEGY, "ex2526")
    grade = str(e.grade.iloc[0]) if len(e) else "无"
    if grade != grade_from_metrics(ra):
        raise ValueError(f"{ticker} {BT_STRATEGY}：evidence.csv 判级 {grade} 与 metrics_by_name 重判 {grade_from_metrics(ra)} 不一致")
    out = {"bt_strategy": BT_STRATEGY, "bt_grade": grade, "bt_level": grade_level(grade),
           "bt_note": note or ("无历史期权数据（§13.1）" if ra is None else ""),
           "bt_flip_ex2526": bool(e.flip_ex2526.iloc[0]) if len(e) else False}
    for pre, r in (("bt_all", ra), ("bt_ex2526", rx)):
        for c in ("ann_excess", "ann_excess_lo", "ann_excess_hi", "n_trades_per_offset", "n_blocks", "coverage",
                  "fund_bp_per_year", "fund_bp_lo", "fund_bp_hi", "mean_x_pct", "mean_x_dn_pct", "drift_part",
                  "assign_rate", "win_rate"):
            out[f"{pre}_{c}"] = float(r[c]) if r is not None and pd.notna(r[c]) else np.nan
        out[f"{pre}_sample_flag"] = r.sample_flag if r is not None and isinstance(r.sample_flag, str) else ""
        out[f"{pre}_ci_flag"] = r.ci_flag if r is not None and isinstance(r.ci_flag, str) else ""
    # 补充：用户判定高估的名字（μ_base = μ2）另报 μ2 机械回放
    r2 = _bt_row(ticker, BT_STRATEGY_MU2, "all") if ticker in core.USER_OVERVALUED else None
    out["bt_mu2_strategy"] = BT_STRATEGY_MU2 if r2 is not None else ""
    out["bt_mu2_grade"] = grade_from_metrics(r2) if r2 is not None else ""
    for c in ("ann_excess", "ann_excess_lo", "ann_excess_hi", "n_trades_per_offset"):
        out[f"bt_mu2_all_{c}"] = float(r2[c]) if r2 is not None and pd.notna(r2[c]) else np.nan
    return out


def calibration_rows() -> pd.DataFrame:
    """§13.4 校准的决策相关数字（calibration_used.csv）：δ（两套 σ）、σ 口径裁决、可实现口径下"更划算"信号的实现、φ。
    全部直接取自 research/cc14/backtest/calibration/ 的 JSON 与 CSV。"""
    rows = []
    k = DELTA["key"]
    d = DELTA["raw"]          # 与决策 δ 同一份 delta.json 内容（运行中文件若被改写，main 末尾按 sha256 报错）
    for kk, v in d["by_sigma"].items():
        rows.append({"item": "delta", "sigma": v["sigma_method"], "chosen": kk == k, "mu": "ghat", "group": "pooled",
                     "period": "all", "value": v["delta"], "raw": v["delta_raw"], "lo": v["delta_raw_lo"],
                     "hi": v["delta_raw_hi"], "value_lo": v["delta_lo"], "value_hi": v["delta_hi"],
                     "raw_sw": v["delta_raw_sw"], "raw_sw_lo": v["delta_raw_sw_lo"], "raw_sw_hi": v["delta_raw_sw_hi"],
                     "n_cand": v["n_cand"], "n_eff": v["n_eff"], "n_quarters": v["n_quarters"],
                     "note": "δ = max(0, 预测均值 − 实现均值)，μ = ĝ、预测 E[X|ĝ]/S > 0 的候选（§13.4(e)）"})
    pp = d["primary"]["period"]
    for g, v in d.get("by_group", {}).get(k, {}).items():
        if pp not in v:
            continue
        x = v[pp]
        rows.append({"item": "delta_group", "sigma": DELTA["sigma_method"], "chosen": g == d["primary"]["group"], "mu": "ghat",
                     "group": g, "period": pp, "value": x["delta"], "raw": x["delta_raw"], "lo": x["delta_raw_lo"],
                     "hi": x["delta_raw_hi"], "value_lo": x["delta_lo"], "value_hi": x["delta_hi"],
                     "n_cand": x["n_cand"], "n_eff": x["n_eff"], "n_quarters": x["n_quarters"], "n_names": x["n_names"],
                     "ci_flag": x.get("ci_flag") or "",
                     "note": f"同一 σ（{DELTA['sigma_method']}）、{pp}、μ = ĝ 下按组计算的 δ；主口径 = {d['primary']['group']}"
                             f"（{d['primary']['rule']}）；§9.1 未规定用哪一组"})
    bc = DELTA["better_calibrated_sigma"]
    rows.append({"item": "better_calibrated_sigma", "sigma": bc["choice"], "chosen": bc["choice"] == DELTA["sigma_method"],
                 "note": f"{bc.get('reason', '')}（规则：{bc.get('rule', '')}）"})
    rows.append({"item": "delta_status", "sigma": DELTA["sigma_method"], "chosen": True, "note": DELTA["status"]})
    sq = pd.read_csv(CAL / "signal_quality.csv")
    lab = {"sel": DELTA["sigma_method"]}
    for (sg, grp, per), g in sq[(sq.mu == "mu1") & (sq.signal == "pos") & sq.group.isin(["holding", "pooled"])
                                & sq.period.isin(["all", "ex2526"])].groupby(["sigma", "group", "period"]):
        r = g.iloc[0]
        rows.append({"item": "signal_mu1_pos", "sigma": lab.get(sg, sg), "chosen": sg == k, "mu": "mu1", "group": grp,
                     "period": per, "value": r.mean_real, "lo": r.mean_real_lo, "hi": r.mean_real_hi,
                     "raw": r.mean_pred, "gap": r.gap, "gap_lo": r.gap_lo, "gap_hi": r.gap_hi,
                     "drift_part": r.drift_part, "drift_part_lo": r.drift_part_lo, "drift_part_hi": r.drift_part_hi,
                     "n_cand": r.n_cand, "n_eff": r.n_eff, "n_quarters": r.n_quarters,
                     "ci_flag": r.ci_flag if isinstance(r.ci_flag, str) else "",
                     "note": "可实现口径：E[X|μ1]/S > 0 的候选的实现 X/S 均值（value）与预测均值（raw）；gap = 预测 − 实现，drift_part = 漂移成分"})
    ph = json.loads((CAL / "phi.json").read_text(encoding="utf-8"))
    for kk, v in ph["by_sigma"].items():
        rows.append({"item": "phi", "sigma": v["sigma_method"], "chosen": kk == k, "mu": "mu1", "group": v["group"],
                     "period": "all", "value": v["phi"], "raw": v["phi_raw"], "lo": v["phi_raw_lo"], "hi": v["phi_raw_hi"],
                     "z_phi": v["z_phi"], "A": v["A_per_offset"], "sumP": v["sumP_per_offset"],
                     "note": f"§12 离散因子；{v['strategy']} 序列的被行权次数检验 z（φ 修正后）"})
    return pd.DataFrame(rows)


# ================================================================== 小工具
def input_paths() -> list:
    """screen.py 读的全部输入文件与代码（运行清单 inputs 的范围）。"""
    ins = [common.CC / f for f in ("prices_daily.csv", "trading_calendar.csv", "ticker_meta.csv", "earnings_dates.csv",
                                   "dividends.csv", "positions.csv", "event_calendar.csv")]
    ins += [common.DATA / "aux" / "dtb3_daily.csv", XI_POOL, VOL / "sigma_current.csv", VOL / "selection.json",
            JMP / "implied_vs_realized_current.csv", FACTS / "gates.csv", FACTS / "tick_classes.csv",
            CAL / "delta.json", CAL / "phi.json", CAL / "signal_quality.csv", CAL / "run_manifest_calibration.json",
            BT / "evidence.csv", BT / "metrics_by_name.csv", common.DATA / "himension_13f_2026Q2_full.csv"]
    if PREV_DECISIONS.exists():
        ins.append(PREV_DECISIONS)
    ins += [Path(p) for p in common.CHAIN_PATHS.values()]
    ins += [ROOT / "src" / "cc14" / "model" / f for f in ("core.py", "common.py", "jumps.py")] + [Path(__file__)]
    return ins


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def cid(expiry, strike) -> str:
    """合约标识：到期日 + 行权价。"""
    return f"{pd.Timestamp(expiry).date()} K{strike:g}"


def sigma_adj_up(sigma_p, bias_p3):
    """"σ 低估"敏感性（单侧）：σ_P × √max(1, 2025–26 偏差比)。偏差比 < 1（2025–26 预测偏高）时不调低 σ；缺失时为 NaN。"""
    b = np.asarray(bias_p3, dtype=float)
    return np.asarray(sigma_p, dtype=float) * np.sqrt(np.where(np.isfinite(b), np.maximum(1.0, b), np.nan))


@lru_cache(maxsize=None)
def sigma_table() -> pd.DataFrame:
    st = pd.read_csv(VOL / "sigma_current.csv").set_index("ticker")
    for h in ("h21", "h42"):
        st[f"sigma_P_adjP3up_{h}"] = sigma_adj_up(st[f"sigma_P_{h}"].values, st[f"bias_P_{h}_P3"].values)
    return st


@lru_cache(maxsize=None)
def tick_classes() -> pd.Series:
    t = pd.read_csv(FACTS / "tick_classes.csv").set_index("ticker")
    return t.in_penny_program.map(lambda x: "penny" if bool(x) else "nonpenny")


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
    return s[s.index <= ASOF]


@lru_cache(maxsize=None)
def r_own(ticker: str, N: int) -> float:
    """本股 2018 年起最大 N 日对数涨幅（含财报日，拆股调整收盘）。"""
    s = close_series(ticker)
    return core.max_n_day_log_gain(s[s.index >= R_OWN_START].values, int(N))


def sigma_for(ticker: str, n_eff, method: str = "P"):
    """σ（年化）：按 nearest_h(N − n_ex) ≤ 30 用 21 日预测，否则 42 日。method = P（选定）、F1…F7、IV30ex。"""
    st = sigma_table().loc[ticker]
    h = core.nearest_h(np.asarray(n_eff))
    if method == "IV30ex":
        return np.full(np.shape(h), float(st.iv30_ex)), h
    col = "sigma_P" if method == "P" else f"sigma_{method}"
    s21, s42 = float(st[f"{col}_h21"]), float(st[f"{col}_h42"])
    return np.where(h <= 30, s21, s42), h


# ================================================================== 1. 输入
def beta_for(ticker: str) -> dict:
    b = common.weekly_beta(ticker)
    out = {"beta_raw_own": b["beta_raw"], "beta_weeks": b["n_weeks"]}
    if b["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(b["beta_raw"]):
        out.update(beta_raw=b["beta_raw"], beta_source="本股 104 周周收益对 SPY")
    else:
        pb = {p: common.weekly_beta(p) for p in BETA_PEERS if p != ticker}
        vals = [v["beta_raw"] for v in pb.values() if v["n_weeks"] >= common.BETA_MIN_WEEKS and np.isfinite(v["beta_raw"])]
        out.update(beta_raw=float(np.median(vals)),
                   beta_source=f"本股仅 {b['n_weeks']} 周 < 52，用同业中位数（{'/'.join(pb)}："
                               + "、".join(f"{k} {v['beta_raw']:.3f}" for k, v in pb.items()) + "）")
    out["beta_clipped"] = float(np.clip(out["beta_raw"], *core.BETA_CLIP))
    return out


def kappa_open(ticker: str) -> float:
    """R1-open 的 κ = ln E[e^ε]，ε = ln(O_t/C_{t−1})（2018 起，拆股调整口径）。"""
    o = common.load_prices("open", [ticker])[ticker]
    c = common.load_prices("close", [ticker])[ticker]
    eps = np.log(o / c.shift(1))
    eps = eps[(eps.index >= R_OWN_START) & (eps.index <= ASOF)].dropna()
    return float(np.log(np.mean(np.exp(eps)))) if len(eps) else 0.0


def past_return(ticker: str, n: int) -> tuple[float, float]:
    s = close_series(ticker)
    if len(s) < n + 1:
        return float("nan"), float("nan")
    g = float(s.iloc[-1] / s.iloc[-1 - n] - 1)
    return g, float(math.log1p(g) * 252 / n)


def build_inputs() -> pd.DataFrame:
    pos = common.load_positions()
    sig = sigma_table()
    ivr = pd.read_csv(JMP / "implied_vs_realized_current.csv").set_index("ticker")
    sel = json.loads((VOL / "selection.json").read_text(encoding="utf-8"))
    r = common.rate(ASOF)
    dtb = common._dtb3()
    r_date = dtb[dtb.index <= ASOF].index[-1]
    rows = []
    for t in common.TICKERS14:
        S = float(close_series(t, "close_raw").loc[ASOF])
        S_chain = float(common.load_chain(t).underlying_price.iloc[0])
        shares = int(pos.loc[t, "shares_13f"])
        mv = shares * S
        bp = mv / common.FUND_13F_TOTAL * 1e4
        tier0 = "none" if shares == 0 else ("A" if bp >= TIER_A_BP else ("B" if bp >= TIER_B_BP else "C"))
        b = beta_for(t)
        adj = common.load_prices("adj_close", [t])[t].dropna()
        mu4, m4 = core.mu4_from_prices(adj[adj.index <= ASOF].values)
        m1 = float(core.mu1(r, b["beta_raw"]))
        jp = jumps.jump_params(t, ASOF)
        ne = jumps.next_event(t, ASOF)
        dv = common.dividends_between(t, ASOF, ASOF + pd.Timedelta(days=core.DTE_MAX))
        st = sig.loc[t]
        r21, a21 = past_return(t, 21)
        r42, a42 = past_return(t, 42)
        r252, a252 = past_return(t, 252)
        n_hist = int((close_series(t).index >= max(R_OWN_START, common.first_valid(t))).sum())
        rows.append({
            "ticker": t, "asof": ASOF.date(), "S": S, "S_source": "prices_daily close_raw（09-25 未复权收盘）",
            "S_chain": S_chain, "S_chain_dev": S_chain / S - 1, "S_warn_gt_0p5pct": abs(S_chain / S - 1) > 0.005,
            "S_parity_dev": float(st.S_parity_dev),
            "r": r, "r_source": f"^IRX {r_date.date()} 贴现率 {float(dtb.loc[r_date]):.3f}% → 连续复利",
            "beta_raw": b["beta_raw"], "beta_clipped": b["beta_clipped"], "beta_weeks_own": b["beta_weeks"],
            "beta_source": b["beta_source"],
            "mu0": r, "mu1": m1,
            "mu2_rule": ("μ1 − 期内平均回归（g 15%，H 1 年）" if t in core.USER_OVERVALUED
                         else ("= μ1（用户判定合理）" if t in core.USER_FAIR else "无（无用户估值）")),
            "mu2_T56": float(core.mu_scenarios(t, r, b["beta_raw"], 56 / 365)["mu2"]),
            "mu3_T56": float(core.mu_scenarios(t, r, b["beta_raw"], 56 / 365)["mu3"]),
            "mu4": mu4, "mu4_status": m4["status"], "mu4_ann_log": m4.get("ann_log_return", np.nan),
            "mu4_sigma_rms": m4.get("sigma_rms", np.nan),
            "mu_base_key": "mu2" if t in core.USER_OVERVALUED else "mu1",
            "user_valuation": ("高估" if t in core.USER_OVERVALUED else ("合理" if t in core.USER_FAIR else "无")),
            "ret_21d": r21, "ret_42d": r42, "ret_252d": r252,
            "ret_21d_ann_log": a21, "ret_42d_ann_log": a42, "ret_252d_ann_log": a252,
            "sigma_method": sel["current_screening_method"], "sigma_P_h21": float(st.sigma_P_h21),
            "sigma_P_h42": float(st.sigma_P_h42),
            **{f"sigma_{m}_h21": float(st[f"sigma_{m}_h21"]) for m in ("F1",) + SIGMA_ALTS},
            **{f"sigma_{m}_h42": float(st[f"sigma_{m}_h42"]) for m in ("F1",) + SIGMA_ALTS},
            "f7_in_range": bool(st.f7_in_range_h21), "iv30_ex": float(st.iv30_ex), "iv30_raw": float(st.iv30_raw),
            "sigma_flags": st.flags if isinstance(st.flags, str) else "",
            "jump_n_own": jp.n, "jump_s_own": jp.s_own, "jump_s_pool": jp.s_pool, "jump_s_pool_rule": jp.s_pool_rule,
            "jump_scale_s": jp.s, "jump_c_J": jp.c_J(), "jump_flag": jp.flag, "jump_own_available": jp.own is not None,
            "jump_sigma_E_implied": float(ivr.loc[t, "sigma_E"]) if t in ivr.index else np.nan,
            "jump_flag_implied_gt_1p5s": bool(ivr.loc[t, "flag_gt_1p5s"]) if t in ivr.index else False,
            "next_earn_announce": ne["announce"].date() if ne else None, "next_earn_d": ne["d"].date() if ne else None,
            "next_earn_d1": ne["d1"].date() if ne else None, "next_earn_timing": ne["timing"] if ne else None,
            "next_earn_confirmed": ne["confirmed"] if ne else None, "next_earn_status": ne["status"] if ne else None,
            "divs_in_70d": "；".join(f"{d.ex_date.date()} {d.amount:g} {d.currency}（{d.status}）" for d in dv.itertuples()) or "无",
            "kappa_open": kappa_open(t),
            "shares_13f": shares, "mv_usd": mv, "bp_13f": bp, "tier_by_bp": tier0,
            "n20": int(core.contracts_for(shares, 0.20)), "n30": int(core.contracts_for(shares, 0.30)),
            "hist_days_since_2018": n_hist, "hist_short": n_hist < R_OWN_MIN_DAYS,
            "tick_class": tick_classes().loc[t],
            # v0.3 smearing 修订：修订前 σ_P（exp(½s²) 口径）、分段偏差比 mean(y)/mean(f)（> 1 即预测偏低）、偏差比放大的 σ
            **{f"sigma_P_lognorm_{h}": float(st[f"sigma_P_lognorm_{h}"]) for h in ("h21", "h42")},
            **{c: float(st[c]) for c in SIGMA_BIAS_COLS},
            **{c: float(st[c]) for c in SIGMA_ADJ_UP_COLS},
            **{c: st[c] for c in SIGMA_BIAS_TEXT},
            "delta_wc": DELTA_WC, "delta_status": DELTA_STATUS, "delta_sigma": DELTA["sigma_method"],
            "delta_raw": DELTA["delta_raw"], "delta_raw_lo": DELTA["delta_raw_lo"], "delta_raw_hi": DELTA["delta_raw_hi"],
            "delta_lo": DELTA["delta_lo"], "delta_hi": DELTA["delta_hi"],
            **{f"delta_{m}": v for m, v in DELTA_ALT.items()},
            **{f"delta_group_{g}": v for g, v in DELTA_GROUP.items()},
            **backtest_evidence(t),
        })
    return pd.DataFrame(rows)


# ================================================================== 2. 候选与定价
def load_candidates(ticker: str, S: float) -> pd.DataFrame:
    c = common.load_chain(ticker)
    c = c[c.option_type.astype(str).str.lower().str.startswith("c")].copy()
    c["dte"] = (c.expiry - ASOF).dt.days
    c = c[(c.dte >= core.DTE_MIN) & (c.dte <= core.DTE_MAX) & (c.strike >= S - 1e-9)]
    c = c.sort_values(["expiry", "strike"]).drop_duplicates(["expiry", "strike"]).reset_index(drop=True)
    return c


def div_schedule(ticker: str):
    d = common.dividends_between(ticker, ASOF, ASOF + pd.Timedelta(days=400))
    if d.empty:
        return None, None
    return d.amount.values.astype(float), ((d.ex_date - ASOF).dt.days / 365.0).values


def price_name(ticker: str, inp: pd.Series, variant: str = "base", with_B: bool = True) -> pd.DataFrame:
    """对一个名字的全部候选计算 §7 指标。variant：base、p_mid、p_bid_minus_tick、sigma_<F?|IV30ex>、jumps_own。"""
    S, r = float(inp.S), float(inp.r)
    cand = load_candidates(ticker, S)
    if cand.empty:
        return cand
    tc = inp.tick_class
    div_amt, div_tau = div_schedule(ticker)
    sig_method = variant.split("_", 1)[1] if variant.startswith("sigma_") else "P"
    jvar = "own" if variant == "jumps_own" else "shrunk"
    parts = []
    for e, g in cand.groupby("expiry", sort=True):
        g = g.copy()
        T = core.year_frac(ASOF, e)
        N = common.sessions_between(ASOF, e)
        jd, js, cross, n_ex = jumps.jump_dist_for(ticker, ASOF, e, variant=jvar)
        ci = jumps.cross_info(ticker, ASOF, e)
        n_eff = N - n_ex
        sigma, h = sigma_for(ticker, n_eff, sig_method)
        sigma, h = float(sigma), int(h)
        sigB, _ = sigma_for(ticker, n_eff, "P")
        K = g.strike.values.astype(float)
        bid, ask = g.bid.values.astype(float), g.ask.values.astype(float)
        mid = 0.5 * (bid + ask)
        if variant == "p_mid":
            p = mid
        elif variant == "p_bid_minus_tick":
            p = np.maximum(bid - core.tick_size(bid, tc), 0.0)
        else:
            p = bid
        vf = core.var_factor(N=N, n_ex=n_ex)
        kw = dict(cross=np.full(len(g), cross), jumps=jd, jump_scale=js, div_amt=div_amt, div_tau=div_tau)
        prA = core.Pricer(S, K, T, r, sigma, vf, **kw)
        mus = core.mu_scenarios(ticker, r, float(inp.beta_raw), T, float(inp.mu4))
        mus_d = {k: mus[k] for k in ("mu0", "mu1", "mu2", "mu3", "mu4")}
        mA = core.contract_metrics(prA, p, ask, mus_d, mus["mu_base"], g.dte.values,
                                   with_sigma_star=(variant == "base"))
        g["T"], g["N"], g["n_ex"], g["cross"], g["n_events"] = T, N, n_ex, cross, ci["n_events"]
        g["event_unconfirmed"] = ci["any_unconfirmed"]
        g["h_xi"], g["sigma_used"], g["sigma_method"], g["jump_variant"], g["jump_scale"] = h, sigma, sig_method, jvar, js
        g["mu_base"] = float(mus["mu_base"])
        for k in ("mu0", "mu1", "mu2", "mu3", "mu4"):
            g[k] = float(mus[k])
        g["price_variant"] = {"p_mid": "mid", "p_bid_minus_tick": "bid−1tick"}.get(variant, "bid")
        g["p"] = p
        g["mid"] = mid
        g = g.reset_index(drop=True)
        A = mA.add_prefix("A_")
        # 跳空贡献：同一 V（仍剔除财报日）下不加 J 的 E[X]
        if cross:
            pr0 = core.Pricer(S, K, T, r, sigma, vf, div_amt=div_amt, div_tau=div_tau)
            A["A_ex_base_nojump"] = pr0.expected_excess(p, mus["mu_base"])[0]
        else:
            A["A_ex_base_nojump"] = A["A_ex_base"]
        A["A_J_contrib"] = A["A_ex_base"] - A["A_ex_base_nojump"]
        A["A_ex_base_open"] = prA.expected_excess(p, mus["mu_base"], variant="open", kappa=float(inp.kappa_open))[0]
        A["A_q95"] = prA.quantile(mus["mu_base"], 0.95)
        A["A_g_star_1y"] = core.g_star(mus["mu1"], A["A_mu_star"].values, T, core.H_BASE)
        A["A_g_star_2m"] = core.g_star(mus["mu1"], A["A_mu_star"].values, T, core.H_BELIEF)
        A["A_p_min_delta"] = prA.p_min_delta(mus["mu_base"])
        if variant == "base":
            mults, tab = prA.p_min_grid(mus["mu_base"], PMIN_MULTS)
            for j, m in enumerate(mults):
                A[f"A_pmin_S{int(round(m * 100)):03d}"] = tab[:, j]
        blocks = [g, A]
        if with_B:
            prB = core.Pricer(S, K, T, r, float(sigB), vf, xi=xi_sample(h), **kw)
            mB = core.contract_metrics(prB, p, ask, mus_d, mus["mu_base"], g.dte.values)
            B = mB.drop(columns=["ann_bid_yield", "spread"]).add_prefix("B_")
            B["B_g_star_1y"] = core.g_star(mus["mu1"], B["B_mu_star"].values, T, core.H_BASE)
            B["B_g_star_2m"] = core.g_star(mus["mu1"], B["B_mu_star"].values, T, core.H_BELIEF)
            B["B_R_pool"] = prB.log_return_quantile(core.STRESS_Q, mu=0.0)
            blocks.append(B)
        parts.append(pd.concat(blocks, axis=1))
    out = pd.concat(parts, ignore_index=True)
    out.insert(0, "contract", [cid(e, k) for e, k in zip(out.expiry, out.strike)])
    return out


SHORT_HIST_OWN = f"（历史不足 {R_OWN_MIN_DAYS} 日，已取 max(R_own, R_pool)）"
SHORT_HIST_POOL = f"（历史不足 {R_OWN_MIN_DAYS} 日，用池化压力）"


def stress_source_text(r_own_, r_pool_, hist_short: bool) -> np.ndarray:
    """R_stress 的取值来源。R_own ≥ R_pool 时来源为 R_own，否则 R_pool。历史不足 756 日时加标注：
    R_pool 起作用 → "用池化压力"；R_own 起作用 → "已取 max(R_own, R_pool)"（此时并未用池化压力，不能写"用池化压力"）。"""
    own = np.asarray(r_own_, dtype=float) >= np.asarray(r_pool_, dtype=float)
    src = np.where(own, "R_own", "R_pool").astype(object)
    if hist_short:
        src = np.where(own, "R_own" + SHORT_HIST_OWN, "R_pool" + SHORT_HIST_POOL).astype(object)
    return src


def annotate(df: pd.DataFrame, inp: pd.Series, budget_usd: float, r_pool=None, delta=None,
             delta_status=None) -> pd.DataFrame:
    """过滤、更划算、稳健、容量、最小变动价位、压力，以及两条规则的排序。r_pool：{contract: R_pool}（变体沿用基准）。
    delta：§9.1 的 δ（占 S 的比例），缺省为校准值 DELTA_WC；敏感性变体可另给。"""
    dlt = DELTA_WC if delta is None else float(delta)
    S = float(inp.S)
    n20, n30 = int(inp.n20), int(inp.n30)
    n_cap = n20 if n20 > 0 else 1                      # MXL：每 100 股口径
    f = core.filters(df.bid.values, df.ask.values, df.open_interest.values, df.volume.values, n_cap)
    for k in ("spread", "pass_bid", "pass_spread", "pass_oi", "pass_capacity", "pass_all",
              "cap_oi", "cap_vol", "cap_batch", "cap", "binding"):
        df[k] = f[k]
    df["n_capacity_test"] = n_cap
    df["pass_capacity_30"] = n30 <= df["cap"].values
    df["ann_bid_yield"] = df.bid / S * 365.0 / df.dte
    df["tick_class"] = inp.tick_class
    df["tick"] = core.tick_size(df.bid.values, inp.tick_class)
    df["delta_wc"], df["delta_status"] = dlt, (DELTA_STATUS if delta_status is None else delta_status)
    df["favorable_A"] = df.A_ex_base.values / S > dlt
    if "B_ex_base" in df:
        df["favorable_B"] = df.B_ex_base.values / S > dlt
    df["robust"] = df.favorable_A & df.get("favorable_B", False)
    df["eligible"] = df.pass_all & df.favorable_A
    # 压力（§12）
    Ro = np.array([r_own(inp.ticker, int(N)) for N in df.N])
    df["R_own"] = Ro
    rp = df.B_R_pool.values if (r_pool is None and "B_R_pool" in df) else df.contract.map(r_pool).values
    df["R_pool"] = rp
    # §12：R_stress = max(R_own, R_pool)。历史不足 756 日的名字照样取 max——"用池化压力"的用意是防 R_own 偏小，
    # 本股已观察到的更大涨幅不能丢（否则压力偏松）；只加标注，标注按实际起作用的一侧写。
    df["hist_short"] = bool(inp.hist_short)
    df["R_stress"] = [core.r_stress(a, b) for a, b in zip(df.R_own, df.R_pool)]
    df["R_stress_source"] = stress_source_text(df.R_own.values, df.R_pool.values, bool(inp.hist_short))
    df["stress_loss_per_contract"] = core.stress_loss(S, df.strike.values, df.p.values, df["T"].values,
                                                      float(inp.r), df.R_stress.values, 1)
    df["stress_loss_n20_usd"] = df.stress_loss_per_contract * n20
    df["stress_loss_n20_bp"] = core.usd_to_bp(df.stress_loss_n20_usd)
    df["budget_usd"] = budget_usd
    df["stress_pass_n20"] = df.stress_loss_n20_usd <= budget_usd + 1e-9
    # 排序
    uo = core.rank_user_rule(df.eligible.values, df.ann_bid_yield.values, df.A_p_assign.values, df.dte.values,
                             df.strike.values)
    co = core.rank_control_rule(df.eligible.values, df.A_ex_ann_base.values, df.dte.values, df.strike.values)
    df["user_rank"] = np.nan
    df.loc[uo, "user_rank"] = np.arange(1, uo.size + 1)
    df["control_rank"] = np.nan
    df.loc[co, "control_rank"] = np.arange(1, co.size + 1)
    df.attrs["user_order"], df.attrs["control_order"] = uo, co
    return df


def reference_pick(df: pd.DataFrame):
    """没有更划算合约时的参考合约：过滤通过者中年化 bid 收益率最高（按用户规则排序，但不要求更划算）。"""
    o = core.rank_user_rule(df.pass_all.values, df.ann_bid_yield.values, df.A_p_assign.values, df.dte.values,
                            df.strike.values)
    return int(o[0]) if o.size else None


# ================================================================== 3. 选约
def rule_order(df: pd.DataFrame, ok, rule: str) -> np.ndarray:
    if rule == "user":
        return core.rank_user_rule(ok, df.ann_bid_yield.values, df.A_p_assign.values, df.dte.values, df.strike.values)
    return core.rank_control_rule(ok, df.A_ex_ann_base.values, df.dte.values, df.strike.values)


def limited_counts(df: pd.DataFrame, budget_usd: float, n_t: int) -> np.ndarray:
    """降张数时每张合约可卖的最大张数 n_i = min(n_t, 容量_i, floor(预算 / 每张压力损失_i))；损失 ≤ 0 时不受预算约束。"""
    L = df.stress_loss_per_contract.values.astype(float)
    cap = df["cap"].values.astype(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        nb = np.where(L > 0, np.floor(budget_usd / L + 1e-9), np.inf)
    return np.maximum(np.minimum(np.minimum(nb, cap), n_t), 0).astype(np.int64)


def bso_mask(df: pd.DataFrame) -> np.ndarray:
    """bid、价差、OI 通过且容量 ≥ 1（降张数候选池去掉"更划算"一项，与 δ 无关）。"""
    return (df.pass_bid & df.pass_spread & df.pass_oi & (df["cap"] >= 1)).values


def max_ex_pct_bso(df: pd.DataFrame) -> float:
    """bid、价差、OI 通过且容量 ≥ 1 的合约中最大 E[X|μ_base]/S（%）：δ 超过它时降张数候选池为空。"""
    m = bso_mask(df)
    return float(df.loc[m, "A_ex_pct_base"].max()) if m.any() else np.nan


def limited_pool(df: pd.DataFrame) -> np.ndarray:
    """降张数候选池：更划算、bid/价差/OI 通过、容量 ≥ 1。敏感性"要求模型 B"时更划算 = 稳健。"""
    fav = df.robust if df.attrs.get("require_B") else df.favorable_A
    return (fav & df.pass_bid & df.pass_spread & df.pass_oi & (df["cap"] >= 1)).values


def select_limited(df: pd.DataFrame, budget_usd: float, n_t: int, rule: str):
    """§9.2"都不通过时，取压力最小的那张，张数降到预算内的最大值"的执行口径。

    张数降下来后，容量（§9.1 过滤的一项，"张数 ≤ 容量"）要按降后的张数重新检验：候选池 = 更划算（模型 A）且
    bid、价差、OI 三项通过、容量 ≥ 1 张的合约（不预先要求在 20% 覆盖张数下通过容量；容量 0 的合约任何张数都不过滤）；
    每张 n_i 见 limited_counts；取 n_i 最大者（压力与容量共同允许的最大张数）；并列时按规格取每张压力损失最小者，
    再并列按规则排序取前者。返回 (下标或 None, n_i 数组, 候选池排序)。"""
    order = rule_order(df, limited_pool(df), rule)
    if order.size == 0:
        return None, None, order
    n_i = limited_counts(df, budget_usd, n_t)
    best = int(n_i[order].max())
    tie = order[n_i[order] == best]
    L = df.stress_loss_per_contract.values
    i = int(tie[np.argmin(L[tie])])                  # argmin 取排序中靠前者
    return i, n_i, order


def select(df: pd.DataFrame, inp: pd.Series, budget_usd: float, rule: str) -> dict:
    order = df.attrs["user_order"] if rule == "user" else df.attrs["control_order"]
    n20, n30 = int(inp.n20), int(inp.n30)
    n_t = n20 if n20 > 0 else 1
    L = df.stress_loss_per_contract.values
    res = core.select_with_stress(order, L, budget_usd, n_t, n_t)
    out = {"rule": rule, "n_eligible": int(order.size), "status": res["status"], "pick": res["pick"],
           "n": res["n"], "coverage": np.nan, "tested": [df.contract.iloc[i] for i in res["n_tested"]],
           "loss_usd": res["loss_usd"], "loss_20_usd": res["loss_20_usd"], "cov_cond": {},
           "limit_binding": "", "literal_pick": None, "literal_n": np.nan,
           "n_limited_pool": int(limited_pool(df).sum())}
    if res["status"] != "ok":
        # 字面口径（core.select_with_stress：只在 20% 张数下通过容量的合约里取压力最小者）留作对照
        if res["pick"] is not None:
            out["literal_pick"], out["literal_n"] = res["pick"], int(res["n"])
        i, n_i, pool = select_limited(df, budget_usd, n_t, rule)
        if i is None:
            out.update(status="no_sell", pick=None, n=0, loss_usd=0.0, loss_20_usd=np.nan)
            return out
        n = int(n_i[i])
        nb = np.inf if (L[i] <= 0 or not np.isfinite(budget_usd)) else math.floor(budget_usd / L[i] + 1e-9)
        cap = int(df["cap"].iloc[i])
        binding = "+".join(k for k, v in (("压力", nb), ("容量", cap)) if v == n) or "—"
        out.update(pick=i, n=n, loss_usd=float(L[i] * n), loss_20_usd=float(L[i] * n_t), limit_binding=binding,
                   status="reduced" if n >= n_t else "below_20pct")
        out["coverage"] = out["n"] * 100 / inp.shares_13f if inp.shares_13f > 0 else np.nan
        return out
    i = res["pick"]
    if res["status"] == "ok" and n20 > 0:
        cov, cond = core.coverage_decision(bool(df.robust.iloc[i]), float(inp.mu4), float(df.A_mu_star.iloc[i]),
                                           bool(df.stress_loss_per_contract.iloc[i] * n30 <= budget_usd + 1e-9),
                                           bool(df.pass_capacity_30.iloc[i]))
        out["cov_cond"] = cond
        if cov == 0.30:
            out.update(n=n30, loss_usd=float(df.stress_loss_per_contract.iloc[i] * n30))
    out["coverage"] = out["n"] * 100 / inp.shares_13f if inp.shares_13f > 0 else np.nan
    return out


def d11_min_20(df: pd.DataFrame, inp: pd.Series, rule: str = "user"):
    """§9.2 选项 (a) 的最小所需 D11：在全部 eligible 合约（更划算且在 20% 张数下过滤、容量都通过）中，
    使 core.select_with_stress 在 20% 张数下返回 ok 的最小 D11 = d11_required(min_i 每张压力损失_i × n20)。
    D11 提高到该值时，按规则排序第一张压力通过的合约就是压力最小者（并列取排序靠前者）。
    返回 (d11_bp, 下标) 或 (nan, None)（非 A、B 层，或没有 eligible 合约）。"""
    order = df.attrs["user_order"] if rule == "user" else df.attrs["control_order"]
    n20 = int(inp.n20)
    if inp.tier not in ("A", "B") or order.size == 0 or n20 <= 0:
        return float("nan"), None
    L = df.stress_loss_per_contract.values[order] * n20
    j = int(order[int(np.argmin(L))])              # argmin 取排序中靠前者
    need = max(float(L.min()), 0.0)
    return float(core.d11_required(need, inp.mv_usd, inp.mv_ab_total)), j


# ================================================================== 3b. §11.7 行权价拆分
SPLIT_MAX_STRIKES = 3
SPLIT_MAX_FRAC = 0.60


def split_pool(df: pd.DataFrame) -> np.ndarray:
    """可作拆分腿的合约：更划算（模型 A）且 bid、价差、OI 通过、容量 ≥ 1（容量按该腿自己的张数重检）。"""
    return limited_pool(df)


def _fill(idx, L, u, N, budget):
    """按给定顺序往各腿填张数：n_j = min(u_j, 剩余, floor(预算余量 / L_j))。返回 (张数表, 总压力)。"""
    out, used, rem = [], 0.0, int(N)
    for i in idx:
        if rem <= 0:
            break
        nb = rem if L[i] <= 0 else int(math.floor((budget - used) / L[i] + 1e-9)) if np.isfinite(budget) else rem
        n = int(max(min(u[i], rem, nb), 0))
        if n > 0:
            out.append((int(i), n))
            used += L[i] * n
            rem -= n
    return out, used


def split_min_stress(df: pd.DataFrame, pool: np.ndarray, N: int, budget: float):
    """N 张在 ≤ 3 个不同行权价、每腿 ≤ floor(60% N)、每腿 ≤ 自己的容量下，总压力最小的分配（穷举 1–3 腿组合，
    组合内按每张压力升序填满）。压力超预算或凑不满 N 返回 None。并列时取含 §9.2 所选合约者、再取年化 bid 权利金高者。"""
    m = int(math.floor(SPLIT_MAX_FRAC * N + 1e-9))
    if m < 1:
        return None
    idx = np.flatnonzero(pool)
    L = df.stress_loss_per_contract.values.astype(float)
    u = np.minimum(df["cap"].values.astype(float), m)
    K = df.strike.values.astype(float)
    prem = (df.bid.values * 100 * 365.0 / df.dte.values).astype(float)
    # 腿须是不同行权价（同一行权价的不同到期日不能同时作腿），在组合层检查
    best = None
    order = idx[np.lexsort((-prem[idx], L[idx]))]           # 每张压力升序
    for k in range(1, SPLIT_MAX_STRIKES + 1):
        if len(order) < k or m * k < N:
            continue
        for combo in combinations(order, k):
            if len(set(K[list(combo)])) < k:
                continue
            if u[list(combo)].sum() < N:
                continue
            legs, used = _fill(combo, L, u, N, np.inf)
            if sum(n for _, n in legs) != N or used > budget + 1e-9:
                continue
            p_ = sum(prem[i] * n for i, n in legs)
            key = (round(used, 6), -p_)
            if best is None or key < best[0]:
                best = (key, legs, used)
    return None if best is None else (best[1], best[2])


def split_plan(df: pd.DataFrame, inp: pd.Series, budget: float, s: dict, rule: str = "user") -> dict:
    """§11.7（v0.3）：总张数 ≤ 所选行权价一日的分批上限 max(10, 50% × 前一日成交量) 时只用一个行权价（所选合约）；
    超过时才拆：同一名字最多 3 个行权价，单一行权价 ≤ 总张数 60%，每个行权价都须通过 §9。

    张数目标 N = §9.2 选出的张数 s["n"]；上限 lim = core.batch_limit(所选合约的成交量)。
      0. N ≤ lim：single_strike，所选合约 × N（§9.2 已检验压力与容量）；
      1. N > lim、status = ok：按规则排序（所选合约在前）依次取不同行权价的腿，每腿 ≤ min(容量, floor(60% N))，总压力 ≤ 预算；
      2. 1 不成，或 status 为降张数：取总压力最小的分配（split_min_stress；与 §9.2"取压力最小"一致）；
      3. N 张拆不开时 N 逐张下调；降到 ≤ lim 时回到单一行权价（所选合约），标 reduced_n。
    合规性一律由 core.strike_split_ok(张数, limit=lim) 判定。"""
    out = {"split_status": "not_applicable", "split_n_target": int(s["n"]), "split_n_total": 0, "legs": [],
           "split_method": "", "split_note": "", "split_limit": np.nan, "split_required": False,
           "split_pick_volume": np.nan}
    if s["pick"] is None or int(s["n"]) <= 0:
        out["split_note"] = "没有所选合约"
        return out
    N0, pick = int(s["n"]), int(s["pick"])
    vol = float(df.volume.iloc[pick]) if pd.notna(df.volume.iloc[pick]) else float("nan")
    out["split_pick_volume"] = vol
    if N0 > 10 and not np.isfinite(vol):
        out.update(split_status="undetermined",
                   split_note=f"总张数 {N0} > 10 而所选合约成交量缺失，无法判定一日分批上限（core.split_required 报错）")
        return out
    lim = int(core.batch_limit(vol if np.isfinite(vol) else None))
    req = bool(core.split_required(N0, vol if np.isfinite(vol) else None))
    out.update(split_limit=lim, split_required=req)
    if not req:
        out.update(split_status="single_strike", split_n_total=N0, legs=[(pick, N0)],
                   split_method=f"总张数 {N0} ≤ 所选行权价一日分批上限 {lim} 张，只用一个行权价（§11.7 v0.3）")
        return out
    pool = split_pool(df)
    L = df.stress_loss_per_contract.values.astype(float)
    m0 = int(math.floor(SPLIT_MAX_FRAC * N0 + 1e-9))
    ok_ = lambda legs: core.strike_split_ok([n for _, n in legs], limit=lim)   # noqa: E731
    if s["status"] == "ok":
        o = rule_order(df, pool, rule)
        o = np.concatenate([[pick], o[o != pick]]).astype(int)
        u = np.minimum(df["cap"].values.astype(float), m0)
        seen, legs_idx, legs = set(), [], []
        for i in o:                                   # 不同行权价，最多 3 条腿
            k = float(df.strike.iloc[i])
            if k in seen:
                continue
            seen.add(k)
            legs_idx.append(int(i))
            legs, used = _fill(legs_idx, L, u, N0, budget)
            if sum(n for _, n in legs) == N0 or len(legs_idx) == SPLIT_MAX_STRIKES:
                break
        if m0 >= 1 and sum(n for _, n in legs) == N0 and ok_(legs):
            out.update(split_status="ok_same_n", split_n_total=N0, legs=legs,
                       split_method=f"总张数 {N0} > 一日上限 {lim} 张须拆分：按规则排序（所选合约在前）依次填腿")
            return out
    for N in range(N0, 0, -1):
        if N <= lim:
            out.update(split_status="reduced_n", split_n_total=N, legs=[(pick, N)],
                       split_method="拆不开，张数降到所选行权价一日上限内，只用一个行权价",
                       split_note=(f"§9.2 张数 {N0} > 一日上限 {lim} 张，按 §11.7 拆到 ≤ 3 个行权价（单一 ≤ 60%）凑不满；"
                                   f"降到 {N} 张用单一行权价"))
            return out
        r = split_min_stress(df, pool, N, budget)
        if r is not None and ok_(r[0]):
            legs, _ = r
            out.update(split_status="ok_same_n" if N == N0 else "reduced_n", split_n_total=N, legs=legs,
                       split_method=f"总张数 > 一日上限 {lim} 张须拆分：总压力最小的分配（穷举 1–3 腿）")
            if N < N0:
                out["split_note"] = f"§9.2 张数 {N0} 按 §11.7 拆开后，压力预算与各腿容量只容得下 {N} 张"
            return out
    out.update(split_status="infeasible", split_note=f"§9.2 张数 {N0}：没有满足 §11.7 的分配")
    return out


# ================================================================== 4. 表
def pmin_table(pr_row: pd.Series, inp: pd.Series, rule: str) -> pd.DataFrame:
    pr, mu = pricer_for(pr_row, inp)
    mults, tab = pr.p_min_grid(mu, PMIN_MULTS)
    rows = []
    for j, m in enumerate(mults):
        prs = pr.with_spot(float(inp.S) * m)
        pm = float(tab[0, j])
        rows.append({"ticker": inp.ticker, "rule": rule, "contract": pr_row.contract, "expiry": pr_row.expiry.date(),
                     "strike": pr_row.strike, "S_entry": float(inp.S), "S_mult": m, "S_prime": float(inp.S) * m,
                     "p_min": pm, "p_min_tick_up": float(core.round_sell_up(pm, inp.tick_class)),
                     "delta_M": float(prs.p_min_delta(mu)[0]), "mu_base": mu, "sigma": float(pr_row.sigma_used),
                     "jump_scale": float(pr_row.jump_scale), "cross": bool(pr_row.cross),
                     "bid_asof": float(pr_row.bid), "ask_asof": float(pr_row.ask), "tick_class": inp.tick_class,
                     "note": "p_min = (C(μ_base;S') + f + c_R1·P)·e^{−rT}；σ_P、J、μ_base 固定用决策日值；下单按实时 S 查表并向上取整"})
    return pd.DataFrame(rows)


def pricer_for(row: pd.Series, inp: pd.Series):
    e = pd.Timestamp(row.expiry)
    jd, js, cross, n_ex = jumps.jump_dist_for(inp.ticker, ASOF, e)
    div_amt, div_tau = div_schedule(inp.ticker)
    pr = core.Pricer(float(inp.S), float(row.strike), float(row["T"]), float(inp.r), float(row.sigma_used),
                     core.var_factor(N=int(row.N), n_ex=int(row.n_ex)), cross=cross, jumps=jd, jump_scale=js,
                     div_amt=div_amt, div_tau=div_tau)
    return pr, float(row.mu_base)


def threshold_table(row: pd.Series, inp: pd.Series, rule: str) -> pd.DataFrame:
    """§11.2 阈值表：行 S/S_entry 0.80…1.40，列 = 剩余交易日（每周一档），格内 B_max（模型 A，入场冻结参数）。"""
    e = pd.Timestamp(row.expiry)
    s = common.sessions()
    ie = int(s.searchsorted(e, side="right") - 1)
    cols = core.weekly_remaining(int(row.N))
    dates = [s[ie - k] for k in cols]
    ev = jumps.events_between(inp.ticker, ASOF, e)
    tau, vfac, cross, nex = [], [], [], []
    for k, d in zip(cols, dates):
        ne = sum(int(d < x <= e) for x in list(ev.d) + list(ev.d1))
        cr = any(d < x <= e for x in ev.d1)
        tau.append((e - d).days / 365.0)
        vfac.append((k - ne) / 252.0)
        cross.append(cr)
        nex.append(ne)
    jd, js, _, _ = jumps.jump_dist_for(inp.ticker, ASOF, e)
    div_amt, div_tau = div_schedule(inp.ticker)
    h = float(core.hysteresis(row.ask - row.bid, core.tick_size(row.bid, inp.tick_class)))
    rows_, tab = core.bmax_table(float(inp.S), float(row.strike), float(row.mu_base), float(inp.r),
                                 float(row.sigma_used), tau, vfac, cross, T_entry=float(row["T"]),
                                 jumps=jd if jd is not None else None, jump_scale=js,
                                 div_amt=div_amt, div_tau_entry=div_tau, h=h, tick_class=inp.tick_class)
    out = []
    for i, m in enumerate(rows_):
        for j, k in enumerate(cols):
            out.append({"ticker": inp.ticker, "rule": rule, "contract": row.contract, "expiry": e.date(),
                        "strike": row.strike, "S_entry": float(inp.S), "S_ratio": m, "S_level": float(inp.S) * m,
                        "remaining_sessions": k, "column_date": dates[j].date(), "tau_days": round(tau[j] * 365),
                        "n_ex_remaining": nex[j], "cross_remaining": cross[j], "B_max": tab[i, j],
                        "h_hysteresis": h, "mu_base": float(row.mu_base), "sigma": float(row.sigma_used),
                        "tick_class": inp.tick_class,
                        "note": "ask ≤ B_max 就买回，限价 min(ask, B_max) 的 DAY 单；空格（NaN）= B_max ≤ 0，不买回"})
    return pd.DataFrame(out)


def window_events(ticker: str, e) -> str:
    cal = pd.read_csv(common.CC / "event_calendar.csv", parse_dates=["date"])
    m = cal[(cal.ticker.isin([ticker, "ALL"])) & (cal.date > ASOF) & (cal.date <= pd.Timestamp(e))]
    return "；".join(f"{r.date.date()} {r.ticker}:{r.type}{'' if r.confirmed else '（估计）'}" for r in m.itertuples())


def split_leg_rows(df: pd.DataFrame, inp: pd.Series, budget: float, s: dict, sp: dict) -> list:
    """split_plan.csv：每条腿一行（没有腿时写一行状态）。"""
    base = {"ticker": inp.ticker, "tier": inp.tier, "rule": "user", "select_status": s["status"],
            "select_contract": df.contract.iloc[s["pick"]] if s["pick"] is not None else None,
            "split_status": sp["split_status"], "split_n_target": sp["split_n_target"], "split_n_total": sp["split_n_total"],
            "split_method": sp["split_method"], "split_note": sp["split_note"], "n_strikes": len(sp["legs"]),
            "split_rule_ok": core.strike_split_ok([n for _, n in sp["legs"]], limit=sp["split_limit"]) if sp["legs"] else False,
            "split_limit": sp["split_limit"], "split_required": sp["split_required"],
            "split_pick_volume": sp["split_pick_volume"],
            "max_frac": SPLIT_MAX_FRAC, "max_strikes": SPLIT_MAX_STRIKES, "budget_usd": budget}
    if not sp["legs"]:
        return [base]
    tot_L = float(sum(df.stress_loss_per_contract.iloc[i] * n for i, n in sp["legs"]))
    rows = []
    for k, (i, n) in enumerate(sp["legs"], 1):
        c = df.iloc[i]
        rows.append({**base, "leg": k, "contract": c.contract, "expiry": c.expiry.date(), "strike": c.strike,
                     "dte": c.dte, "cross": bool(c.cross), "n_contracts": n, "share_of_total": n / sp["split_n_total"],
                     "is_select_contract": i == s["pick"], "user_rank": c.user_rank,
                     "favorable_A": bool(c.favorable_A), "robust": bool(c.robust), "pass_bid": bool(c.pass_bid),
                     "pass_spread": bool(c.pass_spread), "pass_oi": bool(c.pass_oi), "cap": int(c["cap"]),
                     "pass_capacity_own_n": n <= int(c["cap"]), "bid": c.bid, "ask": c.ask, "volume": c.volume,
                     "ann_bid_yield": c.ann_bid_yield, "stress_loss_per_contract": c.stress_loss_per_contract,
                     "stress_loss_usd": c.stress_loss_per_contract * n, "split_stress_total_usd": tot_L,
                     "stress_total_pass_budget": tot_L <= budget + 1e-9,
                     "ex_A_base_usd_total": c.A_ex_base * 100 * n,
                     "ex_A_base_bp_ann": float(core.usd_to_bp(c.A_ex_base * 100 * n)) * 365.0 / c.dte,
                     "ex_A_mu4_usd_total": c.A_ex_mu4 * 100 * n, "mu_star_A": c.A_mu_star,
                     "mu_star_B": float(c.B_mu_star) if "B_mu_star" in c.index else np.nan,
                     "p_min": c.A_p_min, "p_min_tick_up": float(core.round_sell_up(c.A_p_min, inp.tick_class)),
                     "one_shot_price": core.one_shot_price(c.bid, c.ask, c.A_p_min, inp.tick_class),
                     "order_ladder": "；".join(f"{a} {b:.2f}" for a, b in core.order_ladder(c.bid, c.ask, c.A_p_min, inp.tick_class)),
                     "batch_plan": "、".join(str(x) for x in core.batch_plan(n, c.volume))})
    return rows


def option_a_all(slim: pd.DataFrame, inputs: pd.DataFrame, cands: dict) -> pd.DataFrame:
    """选项 (a) 的组合口径：D11 是组合参数，取 A、B 层各名字 d11_min_20 的最大值（使每只有 eligible 合约的名字都能按
    20% 覆盖卖出的最小 D11），在该 D11 下对每只重跑 §9.2（select_with_stress，20% 张数），记所选合约。"""
    ab = slim[slim.tier.isin(["A", "B"]) & slim.d11_min_20_bp.notna()]
    d_all = float(ab.d11_min_20_bp.max()) if len(ab) else np.nan
    slim["opt_a_all_D11_bp"] = d_all
    con, n_, st_, loss = [], [], [], []
    inp_i = inputs.set_index("ticker")
    for r in slim.itertuples():
        inp = inp_i.loc[r.ticker].copy()
        inp["ticker"] = r.ticker
        if r.tier not in ("A", "B") or not np.isfinite(r.d11_min_20_bp):
            con.append(None), n_.append(0), st_.append(None), loss.append(np.nan)
            continue
        df = cands[r.ticker]
        b = float(core.name_budget(d_all, inp.mv_usd, inp.mv_ab_total))
        res = core.select_with_stress(df.attrs["user_order"], df.stress_loss_per_contract.values, b,
                                      int(inp.n20), int(inp.n20))
        con.append(df.contract.iloc[res["pick"]]), n_.append(int(res["n"])), st_.append(res["status"])
        loss.append(res["loss_usd"])
    slim["opt_a_all_contract"], slim["opt_a_all_n"], slim["opt_a_all_status"], slim["opt_a_all_loss_usd"] = con, n_, st_, loss
    return slim


# ================================================================== 闸门、对照
GATES = ("G1", "G2", "G3", "G4", "G5")
# 报价快照在本脚本里的用途（与代码逐项对应：candidates() 的 p、annotate() 的过滤/更划算/排序/压力、pmin_table()、
# threshold_table() 的回差 h、decisions 的一次挂单价与改价阶梯）。G5 的筛选说明与 SCREEN.md 的"研究性质"都用这几句。
QUOTE_USE = {
    "snapshot": ("本筛选的全部结果都由决策日公开延迟期权链快照的报价驱动（该数据源未经法务确认）：bid、价差、OI、成交量的过滤与容量，"
                 "p = bid 下的 E[X] 与\"更划算\"判定，选约排序用的年化 bid 收益率，以及经 p 进入每张压力损失的限额与张数；"
                 "decisions.csv 的一次挂单价与改价阶梯也按快照的 bid、ask 算，只作示例"),
    "order_time": ("下单时，底价表 p_min 只由入场冻结的模型参数（σ_P、J、μ_base、r，另加 f、c_R1）按 IB 实时 S 查表，"
                   "不含快照报价（pmin_tables.csv 的 bid_asof、ask_asof 只作记录）；阈值表 B_max 用同一套冻结参数，"
                   "其中回差 h = max(2 个最小变动价位, 0.25 × 入场价差) 在 threshold_tables.csv 里按快照价差计算"
                   "（§11.2 未写入场价差的来源，【推论】按 G5 应取入场下单时 IB 报价的价差重算）；"
                   "卖价、改价与买回对照的 bid、ask 一律取 IB"),
    "consequence": ("【推论】所以快照未经法务确认，影响的是\"本筛选选出的合约与张数\"能否直接照用：下单前须用 IB 报价核对所选合约的"
                    "过滤与\"更划算\"仍成立；它也使 §11.8 的每日重算不能做。G5 本身只约束下单报价的来源，只能在下单时逐单确认"),
}


def gates_long(gates: pd.DataFrame, inputs: pd.DataFrame, dec: pd.DataFrame) -> pd.DataFrame:
    """facts 的闸门长表 + 筛选推得的状态（screen_status、screen_note）。G1 用 13F 股数对照筛选口径张数（仅研究口径）。"""
    g = gates.copy()
    inp_i = inputs.set_index("ticker")
    notes, sstat = [], []
    for x in g.itertuples():
        ii = inp_i.loc[x.ticker]
        dd = dec[dec.ticker == x.ticker].iloc[0]
        if x.gate == "G1":
            n = int(dd.n_contracts) if np.isfinite(dd.n_contracts) else 0
            need = 100 * n
            ok13 = ii.shares_13f >= need and ii.shares_13f > 0
            notes.append(f"筛选口径张数 {n}（{'终选' if dd.contract_kind == '终选' else '参考/20%'}）需 {need:,} 股；13F {ii.shares_13f:,} 股"
                         f"{'满足（仅研究口径）' if ok13 else '不满足'}；执行账户实时股数未知")
            sstat.append(x.status if ok13 else "fail")
        elif x.gate == "G5":
            notes.append("G5 = 下单所用报价取自 IB 界面。" + "。".join(QUOTE_USE[k] for k in ("snapshot", "order_time", "consequence")))
            sstat.append(x.status)
        else:
            notes.append("")
            sstat.append(x.status)
    g["screen_status"] = sstat
    g["screen_note"] = notes
    g["screen_date"] = ASOF.date()
    return g


def gates_wide(g: pd.DataFrame) -> pd.DataFrame:
    """§9.0 宽表：每只一行，列 = 名字、G1–G5（facts 状态）、证据、确认人、日期；另附筛选状态与是否阻断执行。
    证据、确认人只拼接适用的闸门（not_applicable 的不列），按 G1…G5 顺序，以"G?：…"开头。"""
    rows = []
    for tk, x in g.groupby("ticker", sort=False):
        x = x.set_index("gate")
        app = [k for k in GATES if k in x.index and x.loc[k, "status"] != "not_applicable"]
        blk = [k for k in app if bool(x.loc[k, "blocks_execution"]) and x.loc[k, "status"] != "pass"]
        rows.append({"ticker": tk, **{k: x.loc[k, "status"] if k in x.index else "" for k in GATES},
                     **{f"{k}_screen": x.loc[k, "screen_status"] if k in x.index else "" for k in GATES},
                     "blocks_execution": bool(blk), "blocking_gates": "、".join(blk),
                     "evidence": "；".join(f"{k}：{x.loc[k, 'evidence']}" for k in app),
                     "confirm_by": "；".join(f"{k}：{x.loc[k, 'confirm_by']}" for k in app
                                             if isinstance(x.loc[k, "confirm_by"], str)),
                     "date": "、".join(sorted({str(x.loc[k, "date_checked"]) for k in app})),
                     "screen_note": "；".join(f"{k}：{x.loc[k, 'screen_note']}" for k in app
                                              if isinstance(x.loc[k, "screen_note"], str) and x.loc[k, "screen_note"]),
                     "screen_date": str(x.screen_date.iloc[0])})
    return pd.DataFrame(rows)


CHANGE_FIELDS = (("tier", "层"), ("model_conclusion", "模型结论"), ("user_status", "选约状态"),
                 ("contract_kind", "合约类别"), ("contract", "合约"), ("n_contracts", "张数"),
                 ("split_status", "§11.7 拆分"), ("split_legs", "拆分各腿"), ("n_eligible", "更划算且过滤通过"),
                 ("n_robust_eligible", "其中稳健"), ("control_contract", "对照规则合约"),
                 ("d11_min_20_contract", "选项 (a) 合约"), ("gate_status", "闸门"))


def decision_changes(prev: pd.DataFrame, cur: pd.DataFrame) -> pd.DataFrame:
    """逐名、逐字段对照上一版与本版 decisions.csv（只列有变化的字段；数值按 6 位有效数字比较）。
    另列 E[X|μ_base] 年化 bp、μ*、σ_P 的前后值（这些随输入连续变化，不单独算"决策变化"）。"""
    p = prev[prev.row_type == "name"].set_index("ticker")
    c = cur[cur.row_type == "name"].set_index("ticker")
    rows = []

    def norm(v):
        if v is None or (isinstance(v, float) and not np.isfinite(v)):
            return ""
        if isinstance(v, (float, np.floating)):
            return f"{float(v):.6g}"
        if isinstance(v, (bool, np.bool_)):
            return str(bool(v))
        return str(v)

    for t in c.index:
        for f_, lab in CHANGE_FIELDS:
            a = norm(p.loc[t, f_]) if (t in p.index and f_ in p.columns) else "（上一版无此列）"
            b = norm(c.loc[t, f_]) if f_ in c.columns else ""
            if a != b:
                rows.append({"ticker": t, "tier": c.loc[t, "tier"], "field": f_, "label": lab, "prev": a, "cur": b,
                             "kind": "decision"})
        for f_, lab in (("ex_A_base_bp_ann", "年化 E[X|μ_base] bp"), ("mu_star_A", "μ*（A）"), ("sigma_P", "σ_P"),
                        ("p_assign_A", "P(被行权)"), ("stress_loss_usd", "压力损失 美元"),
                        ("jump_scale_s", "跳空尺度 s"), ("S", "S")):
            a = float(p.loc[t, f_]) if (t in p.index and f_ in p.columns and pd.notna(p.loc[t, f_])) else np.nan
            b = float(c.loc[t, f_]) if (f_ in c.columns and pd.notna(c.loc[t, f_])) else np.nan
            if not (np.isnan(a) and np.isnan(b)) and not (np.isfinite(a) and np.isfinite(b) and abs(a - b) <= 1e-9 * max(1, abs(a))):
                rows.append({"ticker": t, "tier": c.loc[t, "tier"], "field": f_, "label": lab,
                             "prev": norm(a), "cur": norm(b), "kind": "number",
                             "delta": b - a if np.isfinite(a) and np.isfinite(b) else np.nan})
    return pd.DataFrame(rows, columns=["ticker", "tier", "field", "label", "prev", "cur", "kind", "delta"])


# ================================================================== 主流程
def variant_delta(variant: str):
    """变体所用 δ 与标注。"""
    for g, v in DELTA_GROUP.items():
        if variant == f"delta_{g}":
            return v, f"敏感性：δ 取同一 σ（{DELTA['sigma_method']}）下{GROUP_LAB.get(g, g)}的校准值"
    if variant == "delta_zero":
        return 0.0, "敏感性：δ = 0"
    if variant == "delta_hi":
        return float(DELTA["delta_hi"]), f"敏感性：δ 取 {DELTA['sigma_method']} 校准 CI 上界"
    for m, v in DELTA_ALT.items():
        if variant in (f"delta_{m}", f"sigma_{m}_delta"):
            return v, f"敏感性：δ 取 {m} 的校准值"
    return DELTA_WC, DELTA_STATUS


def variant_list(inp) -> list:
    """每只名字的敏感性变体（顺序即 sensitivity.csv 的顺序）。"""
    st = sigma_table().loc[inp.ticker]
    # δ = 0 只在基准 δ ≠ 0 时单列（否则与基准相同）；各组 δ 同理只列与基准不同者
    v = ["p_mid", "p_bid_minus_tick"] + (["delta_zero"] if DELTA_WC != 0 else []) + ["delta_hi"]
    v += [f"delta_{g}" for g, x in DELTA_GROUP.items() if x != DELTA_WC]
    v += [f"delta_{m}" for m in DELTA_ALT]
    v += [f"sigma_{m}" for m in ("F1", "F2", "F3", "F4", "F6")]
    if bool(inp.f7_in_range):
        v.append("sigma_F7")
    v.append("sigma_IV30ex")
    v += [f"sigma_{m}_delta" for m in DELTA_ALT]
    v += [f"sigma_{m}" for m in SIGMA_VARIANTS_EXTRA
          if np.isfinite(float(st[f"sigma_{m}_h21"])) and np.isfinite(float(st[f"sigma_{m}_h42"]))]
    if bool(inp.jump_own_available):
        v.append("jumps_own")
    v.append("require_B")
    return v


def run_variant(tk, inp, budget, variant, base_df):
    """敏感性：重跑该名字的候选（仅模型 A；require_B 与 δ 变体用基准数据），返回名字层摘要。
    δ 变体：delta_zero（δ = 0，基准 δ ≠ 0 时才列）、delta_<组>（δ 取同一 σ 下该组的校准值）、delta_<方法>（δ 取该 σ 方法的校准值，σ_P 不变）、delta_hi（δ 取所用 σ 的 CI 上界）；
    sigma_<方法>_delta（σ 与 δ 都换成该方法：口径一致的对照）。模型 B（稳健）一律用 σ_P 的模型 B、按变体的 δ 判定。"""
    dlt, dst = variant_delta(variant)
    if variant.startswith("delta_"):
        df = base_df.copy()
        df.attrs = {}
        rp = dict(zip(base_df.contract, base_df.R_pool))
        df = annotate(df, inp, budget, r_pool=rp, delta=dlt, delta_status=dst)
    elif variant == "require_B":
        df = base_df.copy()
        df.attrs = dict(base_df.attrs)
        ok = df.pass_all.values & df.robust.values
        df["eligible"] = ok
        df.attrs["require_B"] = True
        df.attrs["user_order"] = core.rank_user_rule(ok, df.ann_bid_yield.values, df.A_p_assign.values,
                                                     df.dte.values, df.strike.values)
    else:
        pv = variant[:-len("_delta")] if variant.endswith("_delta") else variant
        df = price_name(tk, inp, pv, with_B=False)
        rp = dict(zip(base_df.contract, base_df.R_pool))
        df["B_ex_base"] = df.contract.map(dict(zip(base_df.contract, base_df.B_ex_base)))
        df = annotate(df, inp, budget, r_pool=rp, delta=dlt, delta_status=dst)
    sel = select(df, inp, budget, "user")
    top = df.attrs["user_order"]
    i = int(top[0]) if top.size else None
    r = {"ticker": tk, "variant": variant, "delta_wc": dlt,
         "n_candidates": len(df), "n_pass_filters": int(df.pass_all.sum()),
         "n_favorable_A": int(df.favorable_A.sum()), "n_eligible": int(df.eligible.sum()),
         "n_robust_eligible": int((df.eligible & df.robust).sum()),
         "top_contract": df.contract.iloc[i] if i is not None else None,
         "top_price": float(df.p.iloc[i]) if i is not None else np.nan,
         "top_ann_bid_yield": float(df.ann_bid_yield.iloc[i]) if i is not None else np.nan,
         "top_ex_base_usd": float(df.A_ex_base.iloc[i]) if i is not None else np.nan,
         "top_ex_pct_base": float(df.A_ex_pct_base.iloc[i]) if i is not None else np.nan,
         "top_ex_ann_base": float(df.A_ex_ann_base.iloc[i]) if i is not None else np.nan,
         "top_mu_star": float(df.A_mu_star.iloc[i]) if i is not None else np.nan,
         "top_sigma": float(df.sigma_used.iloc[i]) if i is not None else np.nan,
         "sigma_h21": (float(sigma_for(tk, 21, variant.split("_", 1)[1][:-len("_delta")] if variant.endswith("_delta")
                                       else variant.split("_", 1)[1])[0])
                       if variant.startswith("sigma_") else float(sigma_table().loc[tk, "sigma_P_h21"])),
         "select_status": sel["status"], "select_contract": df.contract.iloc[sel["pick"]] if sel["pick"] is not None else None,
         "select_n": sel["n"], "n_limited_pool": sel["n_limited_pool"],
         "max_ex_pct_base_all": float(df.A_ex_pct_base.max()) if len(df) else np.nan,
         "max_ex_pct_base_pass_filters": float(df.loc[df.pass_all, "A_ex_pct_base"].max()) if df.pass_all.any() else np.nan,
         "max_ex_pct_base_bso": max_ex_pct_bso(df)}
    # 基准参考合约在该变体下的数值（便于逐合约对比）
    return r, df


def main():
    t0 = datetime.now(timezone.utc)
    h0 = {rel(p): sha256(p) for p in input_paths()}
    if h0[rel(CAL / "delta.json")] != DELTA["sha256"]:
        raise RuntimeError("delta.json 在导入本模块之后被改写（决策 δ 用的是旧内容），请重跑 screen.py")
    OUT.mkdir(parents=True, exist_ok=True)
    inputs = build_inputs()

    # ---- 候选定价（不依赖预算）
    cands = {}
    for _, inp in inputs.iterrows():
        cands[inp.ticker] = price_name(inp.ticker, inp, "base", with_B=True)
        print(f"{inp.ticker}: {len(cands[inp.ticker])} 个候选", flush=True)

    # ---- 分层（含 < 1 bp 权利金规则）：先用无限预算得到用户规则首选
    prem = {}
    for _, inp in inputs.iterrows():
        df = annotate(cands[inp.ticker], inp, np.inf)
        uo = df.attrs["user_order"]
        if uo.size:
            i, src = int(uo[0]), "用户规则首选（更划算且过滤通过）"
        else:
            i, src = reference_pick(df), "参考：过滤通过者中年化 bid 收益率最高（无更划算合约）"
        if i is None:
            prem[inp.ticker] = (np.nan, None, "无过滤通过的合约")
            continue
        b, dte = float(df.bid.iloc[i]), float(df.dte.iloc[i])
        usd = b * 100 * max(int(inp.n20), 0) * 365.0 / dte
        prem[inp.ticker] = (float(core.usd_to_bp(usd)), df.contract.iloc[i], src)
    inputs["prem20_ann_bp"] = inputs.ticker.map(lambda t: prem[t][0])
    inputs["prem20_contract"] = inputs.ticker.map(lambda t: prem[t][1])
    inputs["prem20_source"] = inputs.ticker.map(lambda t: prem[t][2])

    def final_tier(r):
        if r.tier_by_bp in ("A", "B") and np.isfinite(r.prem20_ann_bp) and r.prem20_ann_bp < PREM_MIN_BP:
            return "C", f"持仓 {r.bp_13f:.1f} bp 属 {r.tier_by_bp} 层，但 20% 覆盖年化毛权利金 {r.prem20_ann_bp:.2f} bp < 1 bp → C"
        if r.tier_by_bp == "none":
            return "none", "13F 无持仓（不可执行，只给每 100 股口径）"
        return r.tier_by_bp, f"持仓 {r.bp_13f:.1f} bp"
    ft = inputs.apply(final_tier, axis=1)
    inputs["tier"] = [x[0] for x in ft]
    inputs["tier_reason"] = [x[1] for x in ft]
    mv_ab = float(inputs.loc[inputs.tier.isin(["A", "B"]), "mv_usd"].sum())
    inputs["mv_ab_total"] = mv_ab
    inputs["budget_usd"] = [float(core.name_budget(D11_BP, r.mv_usd, mv_ab)) if r.tier in ("A", "B") else np.inf
                            for r in inputs.itertuples()]
    inputs["budget_bp"] = [float(core.usd_to_bp(b)) if np.isfinite(b) else np.nan for b in inputs.budget_usd]
    inputs["D11_bp"] = D11_BP
    inputs.to_csv(OUT / "inputs.csv", index=False)

    # ---- 注释、选约、表
    sel_rows, dec_rows, pmin_parts, thr_parts, stress_rows, split_rows = [], [], [], [], [], []
    gates = pd.read_csv(FACTS / "gates.csv")
    sens_rows = []
    for _, inp in inputs.iterrows():
        tk = inp.ticker
        budget = float(inp.budget_usd)
        df = annotate(cands[tk], inp, budget)
        cands[tk] = df
        sels = {rule: select(df, inp, budget, rule) for rule in ("user", "control")}
        d11m = {rule: d11_min_20(df, inp, rule) for rule in sels}
        for rule, s in sels.items():
            i = s["pick"]
            row = df.iloc[i] if i is not None else None
            jm = d11m[rule][1]
            reach20 = row is not None and bool(row.pass_capacity)
            sel_rows.append({
                "ticker": tk, "tier": inp.tier, "rule": rule, "status": s["status"], "n_eligible": s["n_eligible"],
                "contract": row.contract if row is not None else None,
                "expiry": row.expiry.date() if row is not None else None, "strike": row.strike if row is not None else np.nan,
                "dte": row.dte if row is not None else np.nan, "N": row.N if row is not None else np.nan,
                "n_ex": row.n_ex if row is not None else np.nan, "cross": row.cross if row is not None else None,
                "bid": row.bid if row is not None else np.nan, "ask": row.ask if row is not None else np.nan,
                "n_contracts": s["n"], "coverage_pct": s["coverage"] * 100 if np.isfinite(s["coverage"]) else np.nan,
                "cov30_conditions": json.dumps(s["cov_cond"], ensure_ascii=False) if s["cov_cond"] else "",
                "stress_tested_order": " → ".join(s["tested"]),
                "limit_binding": s["limit_binding"], "n_limited_pool": s["n_limited_pool"],
                "pass_capacity_n20": bool(row.pass_capacity) if row is not None else None,
                "cap": row["cap"] if row is not None else np.nan,
                "literal_contract": df.contract.iloc[s["literal_pick"]] if s["literal_pick"] is not None else None,
                "literal_n": s["literal_n"],
                "literal_coverage_pct": (s["literal_n"] * 100 * 100 / inp.shares_13f
                                         if s["literal_pick"] is not None and inp.shares_13f > 0 else np.nan),
                "stress_loss_usd": s["loss_usd"], "stress_loss_bp": float(core.usd_to_bp(s["loss_usd"])),
                "stress_loss_pct_budget": s["loss_usd"] / budget * 100 if np.isfinite(budget) and budget > 0 else np.nan,
                "stress_loss_20_usd": s["loss_20_usd"],
                "d11_required_20_bp": (float(core.d11_required(s["loss_20_usd"], inp.mv_usd, inp.mv_ab_total))
                                       if inp.tier in ("A", "B") and np.isfinite(s["loss_20_usd"]) and reach20 else np.nan),
                "d11_required_20_note": ("" if row is None or inp.tier not in ("A", "B") else
                                         ("所选合约在 20% 张数下容量通过，D11 提高到此值即可按 20% 卖出" if reach20 else
                                          f"所选合约容量 {int(row['cap'])} < 20% 张数 {int(inp.n20)}，提高 D11 也做不到 20%，不给数")),
                "d11_min_20_bp": d11m[rule][0],
                "d11_min_20_contract": df.contract.iloc[jm] if jm is not None else None,
                "budget_usd": budget, "ex_base_usd_per_share": row.A_ex_base if row is not None else np.nan,
                "ex_ann_base_pct": row.A_ex_ann_base if row is not None else np.nan,
                "B_ex_base_usd_per_share": row.B_ex_base if row is not None else np.nan,
                "robust": bool(row.robust) if row is not None else None,
                "mu_star_A": row.A_mu_star if row is not None else np.nan,
                "sigma_used": row.sigma_used if row is not None else np.nan,
                "jump_scale": row.jump_scale if row is not None else np.nan,
                "mu_base": row.mu_base if row is not None else np.nan, "mu4": inp.mu4, "r": inp.r, "S": inp.S,
                "h_xi": row.h_xi if row is not None else np.nan, "R_stress": row.R_stress if row is not None else np.nan,
                "delta_wc": DELTA_WC, "delta_status": DELTA_STATUS})
        # 参考合约（用户规则首选；无更划算时为过滤通过的最高年化 bid 收益率合约）
        uo = df.attrs["user_order"]
        top = int(uo[0]) if uo.size else None
        ref = reference_pick(df)
        us = sels["user"]
        pick = us["pick"]
        sp = split_plan(df, inp, budget, us, "user")
        split_rows.extend(split_leg_rows(df, inp, budget, us, sp))
        # 表：用户规则终选、对照规则终选、无选择时的参考合约
        done = set()
        # user_top：压力限额改变了所取合约时，另给用户规则首选（选项 (a) 提高 D11 后会卖的合约）的表
        for rule, i in (("user", pick), ("control", sels["control"]["pick"]),
                        ("user_top", top if (top is not None and top != pick) else None),
                        ("reference_max_yield", ref if pick is None else None)):
            if i is None or (df.contract.iloc[i], rule) in done:
                continue
            done.add((df.contract.iloc[i], rule))
            pmin_parts.append(pmin_table(df.iloc[i], inp, rule))
            thr_parts.append(threshold_table(df.iloc[i], inp, rule))
        # §11.7 拆分腿（所选合约之外的腿另出底价表与阈值表，rule = user_split）
        for i, _n in sp["legs"]:
            if i != pick and (df.contract.iloc[i], "user_split") not in done:
                done.add((df.contract.iloc[i], "user_split"))
                pmin_parts.append(pmin_table(df.iloc[i], inp, "user_split"))
                thr_parts.append(threshold_table(df.iloc[i], inp, "user_split"))
        # 结论
        if inp.tier == "none":
            model_concl = "不可执行（13F 无持仓，只给每 100 股口径）"
        elif inp.tier == "C":
            model_concl = "规模不足，不建议执行"
        else:
            model_concl = {"no_sell": "不卖（没有更划算的合约）", "ok": "卖", "reduced": "卖（压力限额内降张数，仍 ≥ 20% 覆盖）",
                           "below_20pct": ("限额下达不到 20% 覆盖（交用户决定）" if "压力" in us["limit_binding"]
                                           else "容量下达不到 20% 覆盖（交用户决定）")}[us["status"]]
        g = gates[gates.ticker == tk]
        open_g = g[(g.status != "not_applicable") & (g.status != "pass")]
        gate_str = "；".join(f"{x.gate} {x.status}" for x in open_g.itertuples()) or "全部通过"
        blocked = bool(g.blocks_execution.fillna(False).astype(bool).any())
        if model_concl.startswith(("卖", "限额", "容量")):
            combined = (f"不可执行（闸门 {'、'.join(open_g.gate)} 未过：{'、'.join(open_g.status.unique())}）；模型结论：{model_concl}"
                        if blocked else model_concl)
        else:
            combined = model_concl
        crow = df.iloc[pick] if pick is not None else (df.iloc[ref] if ref is not None else None)
        crow_kind = ("终选" if inp.tier in ("A", "B") else "模型首选（C 层或无持仓，仅参考）") if pick is not None else \
            ("参考（未通过'更划算'或过滤）" if ref is not None else "无")
        n_dec = us["n"] if pick is not None else int(inp.n20 if inp.n20 > 0 else 1)
        dec = {"row_type": "name", "ticker": tk, "tier": inp.tier, "tier_reason": inp.tier_reason, "bp_13f": inp.bp_13f,
               "shares_13f": inp.shares_13f, "S": inp.S, "user_valuation": inp.user_valuation,
               "gate_status": gate_str, "gate_blocks_execution": blocked, "model_conclusion": model_concl,
               "conclusion": combined, "user_status": us["status"], "n_eligible": us["n_eligible"],
               "n_candidates": len(df), "n_pass_filters": int(df.pass_all.sum()),
               "n_favorable_A": int(df.favorable_A.sum()), "n_favorable_B": int(df.favorable_B.sum()),
               "n_robust_eligible": int((df.eligible & df.robust).sum()),
               "max_ex_pct_base_pass_filters": float(df.loc[df.pass_all, "A_ex_pct_base"].max()) if df.pass_all.any() else np.nan,
               "contract_kind": crow_kind, "contract": crow.contract if crow is not None else None,
               "control_contract": df.contract.iloc[sels["control"]["pick"]] if sels["control"]["pick"] is not None else None,
               "n_contracts": n_dec, "coverage_pct": n_dec * 100 * 100 / inp.shares_13f if inp.shares_13f > 0 else np.nan,
               "limit_binding": us["limit_binding"],
               "literal_contract": df.contract.iloc[us["literal_pick"]] if us["literal_pick"] is not None else None,
               "literal_n": us["literal_n"],
               "literal_coverage_pct": (us["literal_n"] * 100 * 100 / inp.shares_13f
                                        if us["literal_pick"] is not None and inp.shares_13f > 0 else np.nan),
               "budget_usd": inp.budget_usd, "budget_bp": inp.budget_bp,
               "d11_required_20_bp_top": (float(core.d11_required(df.stress_loss_per_contract.iloc[top] * inp.n20,
                                                                  inp.mv_usd, inp.mv_ab_total))
                                          if top is not None and inp.tier in ("A", "B") else np.nan),
               "backtest_evidence": inp.bt_level, **{k: inp[k] for k in inp.index if k.startswith("bt_")},
               "delta_wc": DELTA_WC, "delta_status": DELTA_STATUS, "delta_sigma": DELTA["sigma_method"],
               "delta_raw_lo": DELTA["delta_raw_lo"], "delta_raw_hi": DELTA["delta_raw_hi"]}
        # 选项 (a) 的最小所需 D11（eligible 合约中 20% 覆盖压力最小者）
        dm, jm = d11m["user"]
        dec["d11_min_20_bp"] = dm
        if jm is not None:
            mr = df.iloc[jm]
            dec.update({"d11_min_20_contract": mr.contract, "d11_min_20_user_rank": int(mr.user_rank),
                        "d11_min_20_cap": int(mr["cap"]), "d11_min_20_ann_bid_yield": mr.ann_bid_yield,
                        "d11_min_20_stress_loss_n20_usd": mr.stress_loss_n20_usd,
                        "d11_min_20_ex_A_base_bp_ann": float(core.usd_to_bp(mr.A_ex_base * 100 * inp.n20)) * 365.0 / mr.dte,
                        "d11_min_20_ex_A_mu4_bp_ann": float(core.usd_to_bp(mr.A_ex_mu4 * 100 * inp.n20)) * 365.0 / mr.dte,
                        "d11_min_20_mu_star_A": mr.A_mu_star, "d11_min_20_cross": bool(mr.cross),
                        "d11_min_20_robust": bool(mr.robust)})
        # §11.7 行权价拆分
        dec.update({"split_status": sp["split_status"], "split_n_target": sp["split_n_target"],
                    "split_n_total": sp["split_n_total"], "split_method": sp["split_method"],
                    "split_note": sp["split_note"], "split_n_strikes": len(sp["legs"]),
                    "split_rule_ok": (core.strike_split_ok([n for _, n in sp["legs"]], limit=sp["split_limit"])
                                      if sp["legs"] else False),
                    "split_limit": sp["split_limit"], "split_required": sp["split_required"],
                    "split_pick_volume": sp["split_pick_volume"],
                    "split_legs": "；".join(f"{df.contract.iloc[i]}×{n}" for i, n in sp["legs"]),
                    "split_stress_loss_usd": float(sum(df.stress_loss_per_contract.iloc[i] * n for i, n in sp["legs"])),
                    "split_ex_A_base_usd_total": float(sum(df.A_ex_base.iloc[i] * 100 * n for i, n in sp["legs"])),
                    "split_ex_A_base_bp_ann": float(sum(core.usd_to_bp(df.A_ex_base.iloc[i] * 100 * n) * 365.0 / df.dte.iloc[i]
                                                        for i, n in sp["legs"])),
                    "split_ex_A_mu4_bp_ann": float(sum(core.usd_to_bp(df.A_ex_mu4.iloc[i] * 100 * n) * 365.0 / df.dte.iloc[i]
                                                       for i, n in sp["legs"]))})
        dec["split_coverage_pct"] = (sp["split_n_total"] * 100 * 100 / inp.shares_13f if inp.shares_13f > 0 else np.nan)
        # 用户规则首选（压力检验前）在 20% 覆盖下的数字：对应选项 (a)
        if top is not None:
            tr = df.iloc[top]
            n_t = int(inp.n20)
            dec.update({"user_top_contract": tr.contract, "user_top_n20": n_t, "user_top_bid": tr.bid,
                        "user_top_ann_bid_yield": tr.ann_bid_yield, "user_top_ex_A_base_pct": tr.A_ex_pct_base,
                        "user_top_ex_A_base_bp_ann": float(core.usd_to_bp(tr.A_ex_base * 100 * n_t)) * 365.0 / tr.dte,
                        "user_top_ex_A_mu4_bp_ann": float(core.usd_to_bp(tr.A_ex_mu4 * 100 * n_t)) * 365.0 / tr.dte,
                        "user_top_mu_star_A": tr.A_mu_star, "user_top_p_assign_A": tr.A_p_assign,
                        "user_top_stress_loss_n20_usd": tr.stress_loss_n20_usd,
                        "user_top_stress_loss_n20_bp": tr.stress_loss_n20_bp,
                        "user_top_stress_pct_budget": (tr.stress_loss_n20_usd / inp.budget_usd * 100
                                                       if np.isfinite(inp.budget_usd) else np.nan)})
        for k in ("mu0", "mu1", "mu4", "ret_21d", "ret_42d", "ret_252d", "ret_21d_ann_log", "ret_42d_ann_log",
                  "ret_252d_ann_log", "iv30_ex", "jump_scale_s", "jump_n_own", "jump_flag", "next_earn_d",
                  "next_earn_confirmed", "divs_in_70d"):
            dec[k] = inp[k]
        if crow is not None:
            n = n_dec
            T = float(crow["T"])
            ann = 365.0 / float(crow.dte)
            dec.update({
                "expiry": crow.expiry.date(), "strike": crow.strike, "dte": crow.dte, "N": crow.N, "n_ex": crow.n_ex,
                "cross_earnings": bool(crow.cross), "event_unconfirmed": bool(crow.event_unconfirmed),
                "bid": crow.bid, "ask": crow.ask, "mid": crow.mid, "spread": crow.spread, "oi": crow.open_interest,
                "volume": crow.volume, "chain_iv": crow.implied_volatility, "chain_delta": crow.delta,
                "ann_bid_yield": crow.ann_bid_yield, "tick_class": inp.tick_class, "tick": crow.tick,
                "cap_oi": crow.cap_oi, "cap_vol": crow.cap_vol, "cap_batch": crow.cap_batch, "cap": crow.cap,
                "cap_binding": crow.binding,
                "mu_base_key": inp.mu_base_key, "mu_base": crow.mu_base, "mu2": crow.mu2, "mu3": crow.mu3,
                "sigma_P": crow.sigma_used, "sigma_M": crow.A_sigma_M, "sigma_star": crow.A_sigma_star,
                "mu_star_A": crow.A_mu_star, "mu_star_B": crow.B_mu_star,
                "g_star_1y_A": crow.A_g_star_1y, "g_star_2m_A": crow.A_g_star_2m,
                "g_star_1y_B": crow.B_g_star_1y, "g_star_2m_B": crow.B_g_star_2m,
                "p_assign_A": crow.A_p_assign, "p_assign_B": crow.B_p_assign, "p_loss_A": crow.A_p_loss,
                "p_loss_B": crow.B_p_loss, "cvar5_A_usd": crow.A_cvar5, "cvar5_B_usd": crow.B_cvar5,
                "p_min": crow.A_p_min, "p_min_tick_up": float(core.round_sell_up(crow.A_p_min, inp.tick_class)),
                "delta_M": crow.A_p_min_delta,
                "friction": crow.A_friction, "vol_premium": crow.A_vol_premium, "drift_cost": crow.A_drift_cost,
                "decomp_residual": crow.A_decomp_residual, "J_contrib_usd": crow.A_J_contrib,
                "ex_base_open_A": crow.A_ex_base_open, "robust": bool(crow.robust),
                "stress_R_own": crow.R_own, "stress_R_pool": crow.R_pool, "stress_R_stress": crow.R_stress,
                "stress_R_source": crow.R_stress_source,
                "stress_loss_usd": crow.stress_loss_per_contract * n,
                "stress_loss_bp": float(core.usd_to_bp(crow.stress_loss_per_contract * n)),
                "stress_loss_pct_budget": (crow.stress_loss_per_contract * n / inp.budget_usd * 100
                                           if np.isfinite(inp.budget_usd) else np.nan),
                "one_shot_price": core.one_shot_price(crow.bid, crow.ask, crow.A_p_min, inp.tick_class),
                "order_ladder": "；".join(f"{a} {b:.2f}" for a, b in core.order_ladder(crow.bid, crow.ask, crow.A_p_min, inp.tick_class)),
                "batch_plan": "、".join(str(x) for x in core.batch_plan(n, crow.volume)),
                "events_in_window": window_events(tk, crow.expiry)})
            for mdl in ("A", "B"):
                for k in ("mu0", "mu1", "mu2", "mu3", "mu4", "base"):
                    ex = float(crow[f"{mdl}_ex_{k}"])
                    dec[f"ex_{mdl}_{k}_usd_sh"] = ex
                    dec[f"ex_{mdl}_{k}_pct"] = float(crow[f"{mdl}_ex_pct_{k}"])
                    dec[f"ex_{mdl}_{k}_ann_pct"] = float(crow[f"{mdl}_ex_ann_{k}"])
                    dec[f"ex_{mdl}_{k}_usd_total"] = ex * 100 * n
                    dec[f"ex_{mdl}_{k}_bp"] = float(core.usd_to_bp(ex * 100 * n))
                    dec[f"ex_{mdl}_{k}_bp_ann"] = float(core.usd_to_bp(ex * 100 * n)) * ann
        dec_rows.append(dec)
        # 压力限额表
        stress_rows.append({
            "ticker": tk, "tier": inp.tier, "mv_usd": inp.mv_usd, "bp_13f": inp.bp_13f, "D11_bp": D11_BP,
            "mv_ab_total": inp.mv_ab_total, "budget_usd": inp.budget_usd, "budget_bp": inp.budget_bp,
            "hist_days_since_2018": inp.hist_days_since_2018, "hist_short": inp.hist_short,
            "user_status": us["status"], "user_contract": df.contract.iloc[pick] if pick is not None else None,
            "user_top_contract": df.contract.iloc[top] if top is not None else None,
            "n_contracts": us["n"], "n20": inp.n20, "n30": inp.n30,
            "R_own_top": df.R_own.iloc[top] if top is not None else np.nan,
            "R_pool_top": df.R_pool.iloc[top] if top is not None else np.nan,
            "R_stress_top": df.R_stress.iloc[top] if top is not None else np.nan,
            "loss_per_contract_top": df.stress_loss_per_contract.iloc[top] if top is not None else np.nan,
            "loss_n20_top_usd": df.stress_loss_n20_usd.iloc[top] if top is not None else np.nan,
            "loss_n20_top_bp": df.stress_loss_n20_bp.iloc[top] if top is not None else np.nan,
            "loss_n20_top_pct_budget": (df.stress_loss_n20_usd.iloc[top] / inp.budget_usd * 100
                                        if top is not None and np.isfinite(inp.budget_usd) else np.nan),
            "d11_required_20_top_bp": dec["d11_required_20_bp_top"],
            "pick_loss_usd": us["loss_usd"], "pick_loss_bp": float(core.usd_to_bp(us["loss_usd"])),
            "pick_loss_20_usd": us["loss_20_usd"],
            "d11_min_20_bp": d11m["user"][0],
            "d11_min_20_contract": df.contract.iloc[d11m["user"][1]] if d11m["user"][1] is not None else None,
            "d11_min_20_loss_n20_usd": (df.stress_loss_n20_usd.iloc[d11m["user"][1]]
                                        if d11m["user"][1] is not None else np.nan),
            # 所选合约在 20% 张数下容量不通过时，提高 D11 也做不到 20%：不给数
            "d11_required_20_pick_bp": (float(core.d11_required(us["loss_20_usd"], inp.mv_usd, inp.mv_ab_total))
                                        if pick is not None and inp.tier in ("A", "B") and bool(df.pass_capacity.iloc[pick])
                                        else np.nan),
            "pick_reachable_20": (bool(df.pass_capacity.iloc[pick]) if pick is not None else None),
            "split_status": sp["split_status"], "split_n_total": sp["split_n_total"],
            "split_legs": "；".join(f"{df.contract.iloc[i]}×{n}" for i, n in sp["legs"]),
            "split_stress_loss_usd": float(sum(df.stress_loss_per_contract.iloc[i] * n for i, n in sp["legs"])),
            "below_20pct_flag": us["status"] == "below_20pct", "limit_binding": us["limit_binding"],
            "n_limited_pool": us["n_limited_pool"],
            "pick_cap": df["cap"].iloc[pick] if pick is not None else np.nan,
            "pick_pass_capacity_n20": bool(df.pass_capacity.iloc[pick]) if pick is not None else None,
            "pick_cross_earnings": bool(df.cross.iloc[pick]) if pick is not None else None,
            "pick_event_unconfirmed": bool(df.event_unconfirmed.iloc[pick]) if pick is not None else None,
            "literal_contract": df.contract.iloc[us["literal_pick"]] if us["literal_pick"] is not None else None,
            "literal_n": us["literal_n"],
            "literal_coverage_pct": (us["literal_n"] * 100 * 100 / inp.shares_13f
                                     if us["literal_pick"] is not None and inp.shares_13f > 0 else np.nan),
            "stress_tested_order": " → ".join(us["tested"]),
            "ref_contract": df.contract.iloc[ref] if ref is not None else None,
            "ref_loss_n20_usd": df.stress_loss_n20_usd.iloc[ref] if ref is not None else np.nan,
            "ref_loss_n20_pct_budget": (df.stress_loss_n20_usd.iloc[ref] / inp.budget_usd * 100
                                        if ref is not None and np.isfinite(inp.budget_usd) else np.nan),
            "d11_required_20_ref_bp": (float(core.d11_required(df.stress_loss_n20_usd.iloc[ref], inp.mv_usd, inp.mv_ab_total))
                                       if ref is not None and inp.tier in ("A", "B") else np.nan)})
        # 敏感性
        variants = variant_list(inp)
        sb = {"ticker": tk, "variant": "base", "delta_wc": DELTA_WC, "n_candidates": len(df),
              "n_pass_filters": int(df.pass_all.sum()),
              "n_favorable_A": int(df.favorable_A.sum()), "n_eligible": int(df.eligible.sum()),
              "n_robust_eligible": int((df.eligible & df.robust).sum()),
              "top_contract": df.contract.iloc[top] if top is not None else None,
              "top_price": df.p.iloc[top] if top is not None else np.nan,
              "top_ann_bid_yield": df.ann_bid_yield.iloc[top] if top is not None else np.nan,
              "top_ex_base_usd": df.A_ex_base.iloc[top] if top is not None else np.nan,
              "top_ex_pct_base": df.A_ex_pct_base.iloc[top] if top is not None else np.nan,
              "top_ex_ann_base": df.A_ex_ann_base.iloc[top] if top is not None else np.nan,
              "top_mu_star": df.A_mu_star.iloc[top] if top is not None else np.nan,
              "top_sigma": df.sigma_used.iloc[top] if top is not None else np.nan,
              "sigma_h21": float(inp.sigma_P_h21),
              "select_status": us["status"], "select_contract": df.contract.iloc[pick] if pick is not None else None,
              "select_n": us["n"], "n_limited_pool": us["n_limited_pool"], "max_ex_pct_base_all": float(df.A_ex_pct_base.max()),
              "max_ex_pct_base_pass_filters": dec["max_ex_pct_base_pass_filters"], "max_ex_pct_base_bso": max_ex_pct_bso(df)}
        sens_rows.append(sb)
        refc = df.contract.iloc[ref] if ref is not None else None
        for v in variants:
            r, dv = run_variant(tk, inp, budget, v, df)
            if refc is not None and refc in set(dv.contract):
                j = int(np.flatnonzero(dv.contract.values == refc)[0])
                r.update(ref_contract=refc, ref_ex_pct_base=float(dv.A_ex_pct_base.iloc[j]),
                         ref_mu_star=float(dv.A_mu_star.iloc[j]))
            r["status_changed_vs_base"] = r["select_status"] != us["status"]
            r["contract_changed_vs_base"] = (r["select_contract"] or "") != (sb["select_contract"] or "")
            sens_rows.append(r)
        if refc is not None:
            sens_rows[-len(variants) - 1].update(ref_contract=refc, ref_ex_pct_base=float(df.A_ex_pct_base.iloc[ref]),
                                                 ref_mu_star=float(df.A_mu_star.iloc[ref]))
        print(f"{tk}: {model_concl}；{gate_str}", flush=True)

    # ---- 写出
    for tk, df in cands.items():
        d = df.copy()
        d["expiry"] = d.expiry.dt.date
        d.to_csv(OUT / f"candidates_{tk}.csv", index=False)
    sel = pd.DataFrame(sel_rows)
    sel.to_csv(OUT / "selection.csv", index=False)
    dec = pd.DataFrame(dec_rows)
    ab = dec[dec.tier.isin(["A", "B"]) & dec.contract_kind.eq("终选")]
    tot = {"row_type": "total_AB_final", "ticker": "合计（A、B 层终选，全体执行）",
           "ex_A_base_bp_ann": float(ab.get("ex_A_base_bp_ann", pd.Series(dtype=float)).sum()),
           "ex_A_mu4_bp_ann": float(ab.get("ex_A_mu4_bp_ann", pd.Series(dtype=float)).sum()),
           "stress_loss_bp": float(ab.get("stress_loss_bp", pd.Series(dtype=float)).sum()),
           "stress_loss_usd": float(ab.get("stress_loss_usd", pd.Series(dtype=float)).sum()),
           "n_names": int(len(ab))}
    dec = pd.concat([dec, pd.DataFrame([tot])], ignore_index=True)
    dec.to_csv(OUT / "decisions.csv", index=False)
    pd.concat(pmin_parts, ignore_index=True).to_csv(OUT / "pmin_tables.csv", index=False)
    pd.concat(thr_parts, ignore_index=True).to_csv(OUT / "threshold_tables.csv", index=False)
    slim = pd.DataFrame(stress_rows)
    slim = option_a_all(slim, inputs, cands)
    slim.to_csv(OUT / "stress_limits.csv", index=False)
    pd.DataFrame(split_rows).to_csv(OUT / "split_plan.csv", index=False)
    pd.DataFrame(sens_rows).to_csv(OUT / "sensitivity.csv", index=False)
    # 闸门：长表（facts 的 gates + 筛选推得的状态）→ gates_long.csv；§9.0 宽表 → gates.csv
    g = gates_long(gates, inputs, dec)
    g.to_csv(OUT / "gates_long.csv", index=False)
    gates_wide(g).to_csv(OUT / "gates.csv", index=False)
    # 回测证据、校准摘要
    bt_cols = ["ticker", "tier", "bp_13f"] + [c for c in inputs.columns if c.startswith("bt_")]
    inputs[bt_cols].to_csv(OUT / "backtest_evidence.csv", index=False)
    calibration_rows().to_csv(OUT / "calibration_used.csv", index=False)
    # 与上一版决策的逐名对照
    if PREV_DECISIONS.exists():
        decision_changes(pd.read_csv(PREV_DECISIONS), dec).to_csv(OUT / "decision_changes.csv", index=False)
    write_columns()
    # 运行清单：输入在开始时取 sha256，结束时再核对一次；运行中有输入被改写（例如校准或回测同时在重跑）就报错，不写清单
    h1 = {rel(p): sha256(p) for p in input_paths()}
    changed = sorted(k for k in set(h0) | set(h1) if h0.get(k) != h1.get(k))
    if changed:
        raise RuntimeError("本次运行中这些输入被改写，输出混用了新旧内容，请在上游完成后重跑 screen.py：" + "、".join(changed))
    cal_man = json.loads((CAL / "run_manifest_calibration.json").read_text(encoding="utf-8"))
    man = {"script": rel(Path(__file__)), "asof": str(ASOF.date()),
           "started_utc": t0.isoformat(), "finished_utc": datetime.now(timezone.utc).isoformat(),
           "calibration_run_utc": cal_man.get("run_utc"),
           "parameters": {"D11_bp": D11_BP, "delta_wc": DELTA_WC, "delta_status": DELTA_STATUS,
                          "better_calibrated_sigma": DELTA["better_calibrated_sigma"]["choice"],
                          "delta_sigma": DELTA["sigma_method"], "delta_primary": DELTA["primary"],
                          "delta_raw_ci": [DELTA["delta_raw_lo"], DELTA["delta_raw_hi"]],
                          "delta_alt": DELTA_ALT, "delta_group": DELTA_GROUP, "bt_strategy": BT_STRATEGY, "bt_strategy_mu2": BT_STRATEGY_MU2,
                          "sigma_variants_extra": list(SIGMA_VARIANTS_EXTRA),
                          "tier_A_bp": TIER_A_BP, "tier_B_bp": TIER_B_BP, "prem_min_bp": PREM_MIN_BP,
                          "dte_window": [core.DTE_MIN, core.DTE_MAX], "min_bid": core.MIN_BID,
                          "max_spread": core.MAX_SPREAD, "stress_q": core.STRESS_Q, "r_own_start": str(R_OWN_START.date()),
                          "r_own_min_days": R_OWN_MIN_DAYS, "beta_peers": list(BETA_PEERS),
                          "sigma_method": sigma_table().sigma_P_method_h21.iloc[0], "xi_column": "xi（全样本去均值）",
                          "xi_weights": "w（名字等权）", "pmin_mults": list(map(float, PMIN_MULTS)),
                          "bmax_rows": list(map(float, core.BMAX_ROWS)),
                          "limited_selection": "更划算且 bid/价差/OI 通过、容量 ≥ 1；n_i = min(20% 张数, 容量, floor(预算/每张压力损失))；取 n_i 最大，并列取每张压力最小，再按规则排序",
                          "short_history_stress": "R_stress = max(R_own, R_pool)，历史 < 756 日只加标注：R_pool 起作用标\"用池化压力\"，R_own 起作用标\"已取 max(R_own, R_pool)\"",
                          "sigma_underforecast": {"one_sided": "sigma_P_adjP3up = σ_P × √max(1, 2025–26 偏差比)（主口径）",
                                                  "two_sided": "sigma_P_adjP3 = σ_P × √2025–26 偏差比（对照，偏差比 < 1 时调低 σ）"},
                          "strike_split": {"rule": "v0.3：总张数 ≤ batch_limit(所选合约成交量) 只用一个行权价，超过才拆",
                                           "max_strikes": SPLIT_MAX_STRIKES, "max_frac": SPLIT_MAX_FRAC,
                                           "method": "须拆时 status=ok 按规则排序依次填腿；否则（或不成）取总压力最小的 1–3 腿分配；拆不开时张数逐张下调，降到上限内回到单一行权价"},
                          "d11_min_20": "eligible 合约中 min(每张压力损失 × n20) 所需 D11；组合口径取 A、B 层最大值"},
           "inputs": h0,
           "outputs": sorted(p.name for p in OUT.glob("*.csv") if p != PREV_DECISIONS)}
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print("完成", flush=True)


COLUMNS = [
    # (文件, 列, 含义, 单位)
    ("candidates_<T>.csv", "contract/expiry/strike/dte", "合约（到期日 + 行权价）、日历日 DTE = (e − t).days", "—/日期/美元/日"),
    ("candidates_<T>.csv", "bid/ask/mid/p", "链报价；p = 本变体的卖价（基准 = bid）", "美元/股"),
    ("candidates_<T>.csv", "T/N/n_ex/cross/n_events", "日历年期；(t,e] 交易时段数；剔除的财报日数；是否跨财报（§5）；跨的次数", "年/日/日/—/次"),
    ("candidates_<T>.csv", "h_xi/sigma_used/sigma_method", "模型 B 所用 ξ 网格 h；σ_P（h ≤ 30 用 21 日预测，否则 42 日）；方法", "日/年化/—"),
    ("candidates_<T>.csv", "mu0…mu4/mu_base", "§6 漂移情景（μ2、μ3 随 T 变；无用户估值的名字为空）；决策基准", "年化连续复利"),
    ("candidates_<T>.csv", "A_ex_<μ>/B_ex_<μ>", "E[X|μ]，模型 A / B（p = bid，到期收盘 R1）", "美元/股"),
    ("candidates_<T>.csv", "A_ex_pct_<μ>/A_ex_ann_<μ>", "E[X] 占 S 的 %、按 365/DTE 年化的 %", "%"),
    ("candidates_<T>.csv", "A_ex_base_open", "次日开盘 R1 口径的 E[X|μ_base]（κ 取本股 2018 起隔夜跳空 ln E[e^ε]）", "美元/股"),
    ("candidates_<T>.csv", "A_mu_star/B_mu_star", "盈亏平衡漂移 μ*（E[X]=0）", "年化"),
    ("candidates_<T>.csv", "A_g_star_1y/_2m", "要求的高估幅度 g*（H = 1 年 / 2 个月）；≤ 0 表示不需要高估", "小数"),
    ("candidates_<T>.csv", "A_sigma_star", "给定 μ_base 使 E[X]=0 的扩散波动 σ*（模型 A）", "年化"),
    ("candidates_<T>.csv", "A_p_assign/A_p_loss/A_cvar5", "P(被行权|μ_base)、P(X<0|μ_base)、最差 5% 平均 X", "概率/概率/美元/股"),
    ("candidates_<T>.csv", "A_friction/A_vol_premium/A_drift_cost/A_decomp_residual", "精确三项分解（E[X] = 摩擦 + 波动溢价 − 漂移成本）与残差", "美元/股"),
    ("candidates_<T>.csv", "A_sigma_M", "模型波动 σ_M(K)：e^{−rT}C(r) 的 Black 隐含波动", "年化"),
    ("candidates_<T>.csv", "A_p_min/A_p_min_delta", "底价 p_min（E[X]=0 的卖价）与 Δ_M = ∂p_min/∂S", "美元/股/—"),
    ("candidates_<T>.csv", "A_pmin_S094…A_pmin_S106", "底价表：S' = S × 0.94…1.06 时的 p_min（σ_P、J、μ_base 固定）", "美元/股"),
    ("candidates_<T>.csv", "A_J_contrib", "跳空贡献 = E[X] − 同一 V 下不加 J 的 E[X]", "美元/股"),
    ("candidates_<T>.csv", "A_q95", "S_T 的 95% 分位（μ_base）", "美元"),
    ("candidates_<T>.csv", "B_R_pool", "§12 R_pool：模型 B、μ=0 下 ln(S_T/S) 的 99.5% 分位（含 J）", "对数"),
    ("candidates_<T>.csv", "spread/pass_*/cap_*/binding", "§9.1 过滤与 §7 容量三项（按 20% 覆盖张数检验；MXL 按 1 张）", "—/张"),
    ("candidates_<T>.csv", "favorable_A/favorable_B/robust/eligible", "更划算（A：E[X|μ_base]/S > δ，δ 取 §13.4 校准值，见 delta_wc/delta_status）；B 同；稳健 = A 且 B；eligible = 过滤通过且更划算", "bool"),
    ("candidates_<T>.csv", "delta_wc/delta_status", "§9.1 赢家诅咒修正 δ（占 S 的比例）与状态（基准取 research/cc14/backtest/calibration/delta.json 的 delta_for_decisions.delta 与 status 原文；敏感性变体另写来源）", "小数/—"),
    ("candidates_<T>.csv", "user_rank/control_rank", "用户规则、对照规则在 eligible 中的排序（§9.2）", "名次"),
    ("candidates_<T>.csv", "R_own/R_pool/R_stress/R_stress_source/hist_short", "§12 压力涨幅：本股 2018 起最大 N 日对数涨幅；池化 99.5% 分位；R_stress = max(R_own, R_pool)（历史 < 756 日也取 max，只加标注）；取值来源（历史 < 756 日时：R_pool 起作用写\"历史不足 756 日，用池化压力\"，R_own 起作用写\"历史不足 756 日，已取 max(R_own, R_pool)\"）；历史是否不足", "对数"),
    ("candidates_<T>.csv", "stress_loss_per_contract/_n20_usd/_n20_bp/stress_pass_n20", "单名压力损失（每张、20% 覆盖张数）与是否 ≤ 名字预算", "美元/bp"),
    ("selection.csv", "status", "no_sell / ok / reduced / below_20pct。ok 由 core.select_with_stress 判定；否则按 select_limited：候选池 = 更划算且 bid、价差、OI 通过（容量按降后张数重检），n_i = min(20% 张数, 容量, floor(预算/每张压力损失))，取 n_i 最大者，并列取每张压力损失最小者、再按规则排序；容量 0 的合约不进池", "—"),
    ("selection.csv", "limit_binding/n_limited_pool/pass_capacity_n20/cap", "降张数时起约束的是压力预算、容量还是两者；候选池大小；所取合约在 20% 张数下是否通过容量；容量", "—/张"),
    ("selection.csv", "literal_contract/literal_n/literal_coverage_pct", "字面口径对照：只在 20% 张数下通过容量的更划算合约中取压力最小者，降到预算内最大张数（core.select_with_stress）", "—/张/%"),
    ("selection.csv", "stress_tested_order", "按规则排序依次检验压力的合约", "—"),
    ("selection.csv", "d11_required_20_bp/d11_required_20_note", "使该名字预算覆盖所选合约 20% 覆盖压力损失所需的 D11；所选合约在 20% 张数下容量不通过时为空（提高 D11 也做不到 20%）", "bp"),
    ("selection.csv", "d11_min_20_bp/d11_min_20_contract", "选项 (a) 的最小所需 D11：eligible 合约（更划算且 20% 张数下过滤、容量通过）中 20% 覆盖压力损失最小者所需的 D11；D11 取此值时 core.select_with_stress 在 20% 张数下返回 ok，所选即该合约", "bp/—"),
    ("decisions.csv", "d11_min_20_*", "选项 (a)：最小所需 D11 及其合约（用户规则名次、容量、年化 bid 收益率、20% 覆盖压力损失、年化 E[X] bp、μ*、是否跨财报、稳健）", "见列名"),
    ("decisions.csv", "split_*", "§11.7（v0.3）：总张数 ≤ 所选行权价一日分批上限 split_limit = max(10, 50% × 成交量) 时只用一个行权价（single_strike）；超过时才拆到 ≤ 3 个行权价、单一 ≤ 60%（ok_same_n / reduced_n），每条腿更划算且 bid/价差/OI 通过、容量按自己张数检验、压力合计 ≤ 预算；undetermined = 张数 > 10 而成交量缺失；not_applicable = 没有所选合约", "见列名"),
    ("decisions.csv", "backtest_evidence/bt_*", "§16 第 1 条回测证据等级（有且 CI 不含 0 / 有但 CI 跨 0 / 样本不足 / 无），取与筛选规则对应的回测策略 bt_strategy（M-μ1、与 σ_P 同方法）全期年化超额的季度块 CI；bt_grade 为回测阶段原判级（含正负号），bt_all_*/bt_ex2526_* 为全期与剔除 2025–26 的数字，bt_mu2_* 为 INTC、LITE 的 μ2 机械回放", "见列名"),
    ("inputs.csv", "sigma_P_lognorm_*/bias_*/n_bias_*/sigma_P_adj*/sigma_sens_*/underfc_*", "v0.3 smearing 修订前的 σ_P；σ_P（P）与 F1 的分段偏差比 mean(y)/mean(f)（> 1 即预测偏低，P1/P2/P3/ALL，P3 = 2025–26）与行数；σ_P × √偏差比（sigma_P_adjP3_*，双侧）；候选 σ 上下界及来源；2025–26 段低估标记（均取自 research/cc14/vol/sigma_current.csv）", "年化/比/行"),
    ("inputs.csv", "sigma_P_adjP3up_h21/sigma_P_adjP3up_h42", "\"σ 低估\"敏感性（单侧）：σ_P × √max(1, 2025–26 偏差比)，由 sigma_current.csv 的 sigma_P_* 与 bias_P_*_P3 现场计算；偏差比 < 1 时等于 σ_P，缺失时为空", "年化"),
    ("gates.csv", "ticker/G1…G5/evidence/confirm_by/date", "§9.0 宽表：每只一行，G1–G5 为 facts 状态（pending/fail/pass/not_applicable），G?_screen 为筛选推得的状态；证据、确认人按适用闸门拼接；blocks_execution = 有未通过的阻断性闸门", "—"),
    ("gates_long.csv", "gate/status/screen_status/screen_note", "facts 闸门长表（每只 × 每条闸门一行）+ 筛选推得的状态与说明", "—"),
    ("backtest_evidence.csv", "bt_*", "逐名回测证据（同 decisions.csv 的 bt_*）", "见列名"),
    ("inputs.csv", "delta_group_<组>", "同一 σ（与 σ_P 同方法）、同一期间、μ = ĝ 下该组（holding = 持仓组，control = 对照组）校准的 δ；只作敏感性（sensitivity.csv 的 delta_<组>）", "小数"),
    ("calibration_used.csv", "item/sigma/chosen/value/lo/hi/…", "§13.4 校准中与本筛选决策相关的数字：delta（两套 σ）、delta_group（同一 σ 下持仓组、对照组、合并组的 δ，chosen = 主口径）、better_calibrated_sigma、signal_mu1_pos（可实现口径下'更划算'候选的实现）、phi", "见列名"),
    ("decision_changes.csv", "ticker/field/prev/cur/kind", "与上一版（decisions_prev_v02.csv）逐名逐字段对照：kind = decision 为决策字段，number 为连续数字", "—"),
    ("split_plan.csv", "leg/contract/n_contracts/share_of_total/…", "§11.7 拆分的逐腿明细：张数、占比、各项过滤、每张与合计压力、E[X]、底价、单次挂价、改价阶梯、分批", "见列名"),
    ("split_plan.csv", "mu_star_A/mu_star_B", "该腿的盈亏平衡漂移 μ*（E[X]=0）：模型 A 与模型 B（取自 candidates_<T>.csv 的 A_mu_star、B_mu_star）", "年化"),
    ("stress_limits.csv", "d11_min_20_*", "同 selection.csv 的 d11_min_20：选项 (a) 的最小所需 D11 与合约", "bp/—"),
    ("stress_limits.csv", "d11_required_20_pick_bp/pick_reachable_20", "所选（限额内）合约按 20% 覆盖所需 D11；所选合约在 20% 张数下容量不通过时为空（不可达）", "bp/bool"),
    ("stress_limits.csv", "opt_a_all_*", "组合口径的选项 (a)：D11 = A、B 层各名字 d11_min_20 的最大值时，各名字按 §9.2 在 20% 张数下所选合约、张数、状态与压力损失", "bp/—/张/美元"),
    ("decisions.csv", "model_conclusion/gate_status/conclusion", "模型结论、闸门状态（pending/fail）与合并结论分列", "—"),
    ("decisions.csv", "contract_kind", "终选 = 用户规则终选；参考 = 无终选时过滤通过的最高年化 bid 收益率合约（数字只作参考）", "—"),
    ("decisions.csv", "ex_<A|B>_<μ>_{usd_sh,pct,ann_pct,usd_total,bp,bp_ann}", "E[X]：每股、占 S%、年化%、按张数合计美元、占 13F bp、年化 bp", "见列名"),
    ("decisions.csv", "d11_required_20_bp_top", "用户规则首选合约在 20% 覆盖下所需 D11（仅作第二参考；选项 (a) 的最小值见 d11_min_20_bp）", "bp"),
    ("pmin_tables.csv", "S_mult/S_prime/p_min/p_min_tick_up/delta_M", "底价表 S' = S × 0.94…1.06", "—/美元/美元/美元/—"),
    ("threshold_tables.csv", "S_ratio/remaining_sessions/B_max", "阈值表：行 S/S_entry，列 剩余交易日，格 B_max（向下取整；NaN = 不买回）", "—/日/美元"),
    ("sensitivity.csv", "variant", "base、p_mid、p_bid_minus_tick、delta_zero（δ = 0；基准 δ ≠ 0 时才列）、delta_hi（δ 取校准 CI 上界）、delta_holding / delta_control（δ 取同一 σ 下持仓组 / 对照组的校准值；与基准相同时不列）、delta_F1（δ 取 F1 校准值）、sigma_F1…F7、sigma_IV30ex、sigma_F1_delta（σ 与 δ 都用 F1）、sigma_P_lognorm（v0.3 修订前 σ_P）、sigma_P_adjP3up（\"σ 低估\"敏感性，单侧：σ_P × √max(1, 2025–26 偏差比)）、sigma_P_adjP3（双侧对照：σ_P × √2025–26 偏差比，偏差比 < 1 时调低 σ）、sigma_sens_hi（候选 σ 上界）、jumps_own、require_B", "—"),
    ("sensitivity.csv", "delta_wc/sigma_h21/status_changed_vs_base/contract_changed_vs_base", "该变体的 δ、h21 σ；选约状态、所选合约是否与基准不同", "—"),
    ("sensitivity.csv", "max_ex_pct_base_bso", "bid、价差、OI 通过且容量 ≥ 1 的合约中最大 E[X|μ_base]/S（与 δ 无关；δ 不低于它时降张数候选池为空）", "%"),
    ("sensitivity.csv", "n_eligible/n_limited_pool/select_status/select_contract/select_n", "更划算且过滤通过（容量按 20% 张数）；更划算且 bid、价差、OI 通过、容量 ≥ 1（降张数候选池）；选约结果", "张/—"),
    ("sensitivity.csv", "top_*", "该变体下用户规则首选（更划算且过滤通过）的数字", "见 candidates"),
    ("sensitivity.csv", "ref_*", "基准参考合约（过滤通过者中年化 bid 收益率最高的合约，不看模型）在该变体下的 E[X]%、μ*", "%/年化"),
    ("decisions.csv", "user_top_*", "用户规则首选（压力检验前）按 20% 覆盖张数的数字，对应 §9.2 选项 (a)", "见列名"),
    ("stress_limits.csv", "*_top/*_pick/*_ref", "top = 用户规则首选；pick = 压力限额后所取合约；ref = 过滤通过者中年化 bid 收益率最高", "美元/bp"),
    ("portfolio_stress.csv", "set/scope", "合约集合（final_limited / final_split（§11.7 下单腿：单一行权价或拆分）/ option_a_all20 / user_top_20 / max_yield_20）与层级（name / portfolio / window）", "—"),
    ("portfolio_stress.csv", "set_D11_bp/loss_pct_set_D11", "该集合对应的 D11（option_a_all20 为组合口径选项 (a) 的 D11，其余为默认 25 bp）与窗口损失占该 D11 的 %", "bp/%"),
    ("portfolio_sim.csv", "p_gt0/median/q05/worst/mean", "ΣX 的 P(>0)、中位数、5% 分位、最差、均值（美元与 13F bp）", "概率/美元/bp"),
]


def write_columns():
    pd.DataFrame(COLUMNS, columns=["file", "column", "meaning", "unit"]).to_csv(OUT / "columns.csv", index=False)


if __name__ == "__main__":
    main()
