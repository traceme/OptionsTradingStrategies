"""cc14 §13 回测报告：读 panel.py、strategies.py 的输出，生成 research/cc14/backtest/BACKTEST.md。

报告中的数字全部现场从 CSV / parquet 读取计算，不写死。§13.0.4 的结论用语按 wording_checks.csv 的条件判断后
才写出；§13.0.1 的方向核对按 direction_checks.csv 列出。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc14.model import common, vol  # noqa: E402
import panel as pnl  # noqa: E402
import strategies as stg  # noqa: E402

OUT = pnl.OUT
REPORT = OUT / "BACKTEST.md"

CAVEAT_53_70 = "实盘可选 53–70 天的合约（ENTG、FORM、MXL、HBM 当前只有 56 天）在回测中没有对应，由 §14 评估。"
PHRASE_INSUFFICIENT = "期权价格不足以补偿卖方"
PHRASE_DRIFT = "在事后大涨的名字上跑输持有，主要来自漂移部分"
SELECTION_LOOKAHEAD = "方法选择用了 2020–2026 的数据，与回测期重叠，属轻度选择前视。"
MAIN = ["U-δ0.20", "M-μ1[sel]", "M-μ1[F1]", "M-maxE[sel]", "M-maxE[F1]"]


# ================================================================== 格式
def pct(x, d=2, sign=True) -> str:
    if x is None or not np.isfinite(x):
        return "—"
    return f"{x * 100:+.{d}f}%" if sign else f"{x * 100:.{d}f}%"


def num(x, d=1) -> str:
    if x is None or not np.isfinite(x):
        return "—"
    return f"{x:.{d}f}"


def ci_str(lo, hi, nb=None, d=2) -> str:
    if nb is not None and nb < stg.BLOCKS_MIN:
        return f"—（{int(nb)} 块 < {stg.BLOCKS_MIN}）"
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "—"
    return f"[{lo * 100:+.{d}f}%, {hi * 100:+.{d}f}%]"


def bp_ci(lo, hi, nb=None) -> str:
    if nb is not None and nb < stg.BLOCKS_MIN:
        return "—"
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "—"
    return f"[{lo:+.1f}, {hi:+.1f}]"


def sname(s: str) -> str:
    return s.replace("[sel]", f"[{vol.selected_method()}]")


def mark(flag) -> str:
    return "†" if isinstance(flag, str) and flag else ""


FLIP = "‡"
UMARK = "≈"                       # 全期或剔除后每笔均值 |X̄| < SIGN_EPS：方向记为 ≈0（符号不稳定）
SIGN_RULE = (f"方向按每格的每笔均值 X̄（占 S）判断一次：|X̄| < {stg.SIGN_EPS:.2%} 时记为“{stg.UNSTABLE}”；"
             "年化超额与 X̄ 的分子相同（Σ X/S）、分母为正，两者同号，年化超额沿用同一结论")
DESYNC_DEV = 0.01                 # 失步：|S_parity/S_t − 1| > 1%（含 1%–2% 之间保留的戳）
WIDE_SHARE = 0.5                  # 某日半数及以上名字失步（share >= 0.5）= 全市场失步日
WIDE_MIN_NAMES = 5
N_NULL = 2000


def flip_set(dirc: pd.DataFrame, metric: str = "ann_excess") -> set:
    """§13.0.1：全期与“剔除 2025–26”方向相反的格（指标 metric），键 = (层级, 策略, 对象)。"""
    f = dirc[dirc.opposite.astype(bool) & (dirc.metric == metric)]
    return {(r.level, r.strategy, r.who) for r in f.itertuples()}


def unstable_set(dirc: pd.DataFrame, metric: str = "ann_excess") -> set:
    """全期或剔除 2025–26 的每笔均值 |X̄| < SIGN_EPS、方向记为 ≈0（符号不稳定）的格。"""
    f = dirc[dirc.unstable.astype(bool) & (dirc.metric == metric)]
    return {(r.level, r.strategy, r.who) for r in f.itertuples()}


def desync_by_date(stamps: pd.DataFrame, seed: int = stg.SEED) -> tuple[pd.DataFrame, dict]:
    """逐日平价失步。只用各名字各周的首个非空戳（week_rank == 0，所有名字同一日程；同周后补的戳只在首戳失败时才检查，
    不进分母），有成对报价者。逐日：检查的名字数、失步（|偏离| > DESYNC_DEV）名字数、失步占比。
    零假设：同一年内各名字、各日期独立失步，概率 = 该年失步率；模拟 N_NULL 次，得"半数及以上名字失步的日期数"与
    "失步戳落在这些日期的比例"的分布。"""
    st = stamps[stamps.parity_dev.notna()].copy()
    if "week_rank" in st:
        st = st[st.week_rank == 0]
    st["t"] = pd.to_datetime(st.t)
    st["desync"] = st.parity_dev.abs() > DESYNC_DEV
    st["band"] = st.desync & (st.parity_dev.abs() <= pnl.PARITY_MAX_DEV)
    st["fail"] = st.parity_dev.abs() > pnl.PARITY_MAX_DEV
    d = st.groupby("t").agg(n_names=("ticker", "size"), n_desync=("desync", "sum"), n_band=("band", "sum"),
                            n_fail=("fail", "sum")).reset_index()
    d["share"] = d.n_desync / d.n_names
    d["year"] = d.t.dt.year
    d["wide"] = (d.share >= WIDE_SHARE) & (d.n_names >= WIDE_MIN_NAMES)
    p_y = d.groupby("year").n_desync.sum() / d.groupby("year").n_names.sum()
    d["p_year"] = d.year.map(p_y)
    rng = np.random.default_rng([seed, 13])
    sim = rng.binomial(d.n_names.values[None, :], d.p_year.values[None, :], size=(N_NULL, len(d)))
    wide_sim = (sim >= np.ceil(WIDE_SHARE * d.n_names.values)[None, :]) & (d.n_names.values >= WIDE_MIN_NAMES)[None, :]
    n_wide_sim = wide_sim.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        share_sim = (sim * wide_sim).sum(axis=1) / sim.sum(axis=1)
    tot = int(d.n_desync.sum())
    y26 = d.year.max()
    s = {"n_dates": len(d), "n_stamps": int(d.n_names.sum()), "n_desync": tot, "n_band": int(d.n_band.sum()),
         "n_fail": int(d.n_fail.sum()), "n_dates_any": int((d.n_desync > 0).sum()),
         "n_wide": int(d.wide.sum()), "desync_on_wide": int(d.n_desync[d.wide].sum()),
         "band_on_wide": int(d.n_band[d.wide].sum()), "fail_on_wide": int(d.n_fail[d.wide].sum()),
         "null_wide_mean": float(n_wide_sim.mean()), "null_wide_p99": float(np.percentile(n_wide_sim, 99)),
         "null_share_p99": float(np.nanpercentile(share_sim, 99)),
         "p_wide_ge_obs": float((n_wide_sim >= int(d.wide.sum())).mean()),
         "last_year": int(y26), "wide_last_year": int(d.wide[d.year == y26].sum()),
         "dates_last_year": int((d.year == y26).sum()),
         "desync_last_year": int(d.n_desync[d.year == y26].sum()),
         "desync_last_year_on_wide": int(d.n_desync[(d.year == y26) & d.wide].sum()),
         "by_year": d.groupby("year").agg(dates=("t", "size"), wide=("wide", "sum"), desync=("n_desync", "sum"),
                                          stamps=("n_names", "sum"))}
    # 半数及以上失步日期以外（逐年）：失步戳数、检查的戳数；无半数及以上失步日期的年份即该年全部
    out = d[~d.wide].groupby("year").agg(desync=("n_desync", "sum"), stamps=("n_names", "sum"))
    s["by_year_out"] = out.reindex(s["by_year"].index, fill_value=0)
    s["share_on_wide"] = s["desync_on_wide"] / tot if tot else np.nan
    s["concentrated"] = bool(s["n_wide"] > s["null_wide_p99"])
    return d, s


def periods_covered(first, last) -> list[str]:
    """[first, last] 与三段（§13.0.1）相交的分段键。"""
    a, b = pd.Timestamp(first), pd.Timestamp(last)
    return [k for k, lo, hi in pnl.PERIODS if a <= hi and b >= lo]


def count_phrase(n_ex: int, n_all: int) -> str:
    """剔除 2025–26 后的个数相对全期的措辞。"""
    return "只有" if n_ex < n_all else ("仍为" if n_ex == n_all else "增至")


def u_funnel(stamps: pd.DataFrame) -> pd.DataFrame:
    """无模型策略：质检通过、t ≤ 截止日的决策戳中，经过各步过滤后仍有匹配合约的戳数（panel.py 的 fu_* 列）。"""
    ok = stamps[stamps.qc.isin(["ok", "parity_na"]) & (pd.to_datetime(stamps.t) <= stg.CUTOFF)]
    rows = []
    for u in pnl.U_NAMES:
        cols = [f"fu_{u}_{k}" for k in pnl.FUNNEL_STEPS]
        if not all(c in ok for c in cols):
            continue
        n = [int(ok[c].fillna(False).astype(bool).sum()) for c in cols]
        loss = {"DTE 窗口与 K ≥ S 之后仍无匹配": len(ok) - n[0], f"bid ≥ {pnl.MIN_BID}": n[0] - n[1],
                f"价差 ≤ {pnl.MAX_SPREAD:.0%}": n[1] - n[2]}
        rows.append({"strategy": u, "n_stamps": len(ok), "n_otm": n[0], "n_bid": n[1], "n_spread": n[2],
                     "binding": max(loss, key=loss.get), "binding_loss": max(loss.values())})
    return pd.DataFrame(rows)


def current_long_expiries(tickers, lo=pnl.DTE_MAX + 1, hi=70) -> dict:
    """当前链（common.CHAIN_PATHS）中 lo–hi 天的到期天数，用于核对 §13.1 的 53–70 天注记。"""
    out = {}
    for tk in tickers:
        path = common.CHAIN_PATHS.get(tk)
        if path is None or not Path(path).exists():
            continue
        e = pd.to_datetime(pd.read_parquet(path, columns=["expiry"]).expiry).drop_duplicates()
        d = sorted(int(x) for x in (e - common.ASOF).dt.days.unique() if lo <= x <= hi)
        out[tk] = d
    return out


# ================================================================== 主程序
def main():
    qc = pd.read_csv(OUT / "panel_qc.csv")
    by = pd.read_csv(OUT / "metrics_by_name.csv")
    pl = pd.read_csv(OUT / "metrics_pooled.csv")
    cov = pd.read_csv(OUT / "coverage.csv")
    dirc = pd.read_csv(OUT / "direction_checks.csv")
    wd = pd.read_csv(OUT / "wording_checks.csv")
    ev = pd.read_csv(OUT / "evidence.csv")
    sp = pd.read_csv(OUT / "split_events.csv")
    gh = pd.read_csv(OUT / "ghat.csv")
    par = pd.read_csv(OUT / "parity_dropped.csv")
    sens = pd.read_csv(OUT / "rule_sensitivity.csv")
    sens_pers = [k for k in stg.PERIOD_KEYS if k in set(sens.period)]
    sens_scope = "、".join(pnl.PERIOD_LABEL[k] for k in sens_pers)
    sens_flip = sens[sens.sign_changed.astype(bool)]
    sens_unst = sens[sens.dir_new.eq(stg.UNSTABLE) | sens.dir_old.eq(stg.UNSTABLE)]
    sens_flip_txt = (f"{len(sens_flip)} 格" + ("（" + "；".join(
        f"{stg.GROUP_LABEL[r.group]} {sname(r.strategy)} {pnl.PERIOD_LABEL[r.period]}：X̄ {pct(r.mean_x_pct_old, 3)} → "
        f"{pct(r.mean_x_pct_new, 3)}，年化 {pct(r.ann_excess_old)} → {pct(r.ann_excess_new)}" for r in sens_flip.itertuples())
        + "）" if len(sens_flip) else ""))
    stamps = pd.read_parquet(pnl.STAMPS)
    panel = pd.read_parquet(pnl.PANEL, columns=["ticker", "t", "span_split", "X", "dte"])
    trades = pd.read_parquet(pnl.OUT_DATA / "trades.parquet",
                             columns=["strategy", "ticker", "offset", "excluded", "fallback", "group"])
    man_p = json.loads((OUT / "run_manifest_panel.json").read_text(encoding="utf-8"))
    man_s = json.loads((OUT / "run_manifest_strategies.json").read_text(encoding="utf-8"))
    sel = vol.selected_method()
    flips_all = flip_set(dirc)
    flips_x = flip_set(dirc, "mean_x_pct")
    unst_all = unstable_set(dirc)
    unst_x = unstable_set(dirc, "mean_x_pct")
    wd_all = wd
    wd = wd_all[wd_all.period == "all"].reset_index(drop=True)
    wdx = wd_all[wd_all.period == "ex2526"].reset_index(drop=True)

    def names_list(df) -> str:
        return "、".join(sname(x) for x in df.strategy) if len(df) else "无"

    def set_change(full_df, ex_df) -> str:
        a, b = list(full_df.strategy), list(ex_df.strategy)
        lost, new = [x for x in a if x not in b], [x for x in b if x not in a]
        parts = ([f"失去 {'、'.join(sname(x) for x in lost)}"] if lost else []) + \
                ([f"新增 {'、'.join(sname(x) for x in new)}"] if new else [])
        return ("；与全期相比" + "，".join(parts)) if parts else ""

    def fm(level, s, who) -> str:
        return FLIP if (level, s, who) in flips_all else (UMARK if (level, s, who) in unst_all else "")

    share_flag = by[by.years_per_offset > 0].groupby("period").sample_flag.apply(
        lambda x: x.fillna("").astype(str).str.len().gt(0).mean()).to_dict()
    L = []
    A = L.append
    by = by.set_index(["strategy", "ticker", "period"])
    plx = pl.set_index(["strategy", "group", "period"])

    def P(s, g, per, col):
        try:
            return float(plx.loc[(s, g, per), col])
        except KeyError:
            return np.nan

    def PS(s, g, per, col):
        try:
            v = plx.loc[(s, g, per), col]
            return v if isinstance(v, str) else ""
        except KeyError:
            return ""

    def B(s, tk, per, col):
        try:
            v = by.loc[(s, tk, per), col]
            return v if isinstance(v, str) else float(v)
        except KeyError:
            return np.nan

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    A("# cc14 §13 历史回测（真实 bid，DoltHub）")
    A("")
    A(f"由 `src/cc14/backtest/panel.py`、`strategies.py`、`report.py` 生成（{now} UTC）。规格见 "
      "`research/cc14/MODEL_SPEC.md` v0.3 §13.0–§13.3；§13.4 校准由另一脚本读取本面板完成，不在本文。"
      "本文数字全部来自同目录的 CSV 与 `data/cc14/backtest/*.parquet`，运行清单见 `run_manifest_panel.json`、"
      "`run_manifest_strategies.json`。")
    A("")
    A("所有策略都以 bid 成交、持有到期，**不做 OI 与容量过滤，结果统一标“未检验容量”**。"
      "漂移中性量 X^dn 与 ĝ 是**事后诊断，不可实现**。σ̂ 的选定方法为 "
      f"**{sel}**（`research/cc14/vol/selection.json`）：{SELECTION_LOOKAHEAD}")
    A("")

    # ---------------------------------------------------------------- 要点
    A("## 要点")
    A("")
    for g in ("A层", "持仓组", "对照组"):
        for s in ("M-μ1[sel]", "U-δ0.20"):
            a = P(s, g, "all", "ann_excess")
            if not np.isfinite(a):
                continue
            sf = PS(s, g, "all", "sample_flag")
            fl_ = {FLIP: "；§13.0.1：与剔除 2025–26 方向相反",
                   UMARK: f"；§13.0.1：全期或剔除 2025–26 的方向记为“{stg.UNSTABLE}”"}.get(fm("合并组", s, g), "")
            A(f"- {stg.GROUP_LABEL[g]}，{sname(s)}，全期：策略层年化超额 {pct(a)}（覆盖部分，占 S{('；' + sf) if sf else ''}{fl_}），"
              f"CI {ci_str(P(s, g, 'all', 'ann_excess_lo'), P(s, g, 'all', 'ann_excess_hi'), P(s, g, 'all', 'n_blocks'))}；"
              f"每笔均值 {pct(P(s, g, 'all', 'mean_x_pct'))}，其中漂移中性部分 {pct(P(s, g, 'all', 'mean_x_dn_pct'))}、"
              f"漂移部分 {pct(P(s, g, 'all', 'drift_part'))}；剔除 2025–26 后年化 {pct(P(s, g, 'ex2526', 'ann_excess'))}"
              f"（CI {ci_str(P(s, g, 'ex2526', 'ann_excess_lo'), P(s, g, 'ex2526', 'ann_excess_hi'), P(s, g, 'ex2526', 'n_blocks'))}）。")
    # 基金 bp
    for s in ("M-μ1[sel]", "U-δ0.20"):
        f = P(s, "A层", "all", "fund_bp_per_year_sum")
        if np.isfinite(f):
            A(f"- 折算基金层面（A 层三只，20% 覆盖 × 持仓 bp，相加）：{sname(s)} 全期 {f:+.1f} bp/年"
              f"（CI {bp_ci(P(s, 'A层', 'all', 'fund_bp_sum_lo'), P(s, 'A层', 'all', 'fund_bp_sum_hi'), P(s, 'A层', 'all', 'n_blocks'))}），"
              f"剔除 2025–26 {P(s, 'A层', 'ex2526', 'fund_bp_per_year_sum'):+.1f} bp/年。")
    # 方向
    flips = dirc[(dirc.level == "合并组") & dirc.opposite & (dirc.metric == "ann_excess")]
    if len(flips):
        items = "；".join(f"{stg.GROUP_LABEL[r.who]} {sname(r.strategy)}（全期 {pct(r.full)}，剔除后 {pct(r.ex2526)}）"
                          for r in flips.itertuples())
        A(f"- **§13.0.1 方向相反**：以下合并组的全期年化超额与“剔除 2025–26”方向相反，全期结论不能代表 2025 年以前："
          f"{items}。")
    else:
        A("- §13.0.1：各合并组的全期年化超额与“剔除 2025–26”方向一致。")
    ust = dirc[(dirc.level == "合并组") & dirc.unstable & (dirc.metric == "ann_excess")]
    if len(ust):
        A(f"- 方向判断的数值门槛：{SIGN_RULE}。这样的格不判相反，也不据此写出或否定 §13.0.4 用语。合并组中这样的格"
          "（年化超额全期 → 剔除后；每笔 X̄ 全期 → 剔除后）："
          + "；".join(f"{stg.GROUP_LABEL[r.who]} {sname(r.strategy)}（{pct(r.full)} → {pct(r.ex2526)}；"
                     f"X̄ {pct(r.ref_full, 3)} → {pct(r.ref_ex2526, 3)}）"
                     for r in ust.itertuples()) + "。")
    # 用语
    n_dn_ci0 = int(sum(1 for r in wd.itertuples()
                       if P(r.strategy, "持仓组", "all", "mean_x_dn_pct_lo") <= 0 <= P(r.strategy, "持仓组", "all", "mean_x_dn_pct_hi")))
    ok1, ok2 = wd[wd.may_write_insufficient_compensation], wd[wd.may_write_drift_sentence]
    ok1x = wdx[wdx.may_write_insufficient_compensation]
    ok2x = wdx[wdx.may_write_drift_sentence]
    hflip = wd[wd.hold_xbar_flip_ex2526.astype(bool)]
    hunst = wd[wd.hold_xbar_dir_ex2526.eq(stg.UNSTABLE)]
    wunst = wd[wd.may_write_insufficient_compensation_unstable_all_or_ex2526.astype(bool)
               | wd.may_write_drift_sentence_unstable_all_or_ex2526.astype(bool)]
    A(f"- §13.0.4 用语核对（持仓组 X̄ = 每笔 X/S 的交易加权均值）：全期满足“X̄^dn < 0 且对照组 X̄ < 0”、可以写“{PHRASE_INSUFFICIENT}”的策略 "
      f"{len(ok1)} / {len(wd)} 个；满足“持仓组 X̄ < 0 且漂移部分为主”、可以写“{PHRASE_DRIFT}”的 {len(ok2)} / {len(wd)} 个。"
      f"**剔除 2025–26 后，前者{count_phrase(len(ok1x), len(ok1))} {len(ok1x)} / {len(wdx)} 个（{names_list(ok1x)}{set_change(ok1, ok1x)}），"
      f"后者{count_phrase(len(ok2x), len(ok2))} {len(ok2x)} / {len(wdx)} 个（{names_list(ok2x)}{set_change(ok2, ok2x)}）**（§13.0.1）；"
      + (f"持仓组 X̄ 本身在全期与剔除后方向相反的 {len(hflip)} 个（{names_list(hflip)}）" if len(hflip)
         else "持仓组 X̄ 在全期与剔除后没有确定的方向相反")
      + (f"，记为“{stg.UNSTABLE}”的 {len(hunst)} 个（{names_list(hunst)}）。" if len(hunst) else "。")
      + (f"用语判断在全期或剔除后因点估计 |值| < {stg.SIGN_EPS:.2%} 记为“{stg.UNSTABLE}”的 {len(wunst)} 个（{names_list(wunst)}），"
         "这些格既不写也不据以否定该用语。" if len(wunst) else "")
      + f"逐策略与逐分段见 §6；全期持仓组 X̄^dn 的 CI 含 0 的 {n_dn_ci0} / {len(wd)} 个。")
    tf0 = trades[~trades.excluded.astype(bool)]
    sa0 = sens[sens.period == "all"]
    A(f"- 决策戳按 §13.1“到期日之后的第一个可用戳”取每周第一个通过质检的戳（上一轮周首戳不合格即跳过该周）："
      f"落在同周后补戳上的交易 {tf0.fallback.sum() / stg.N_OFFSETS:.1f} 笔/相位（占 {tf0.fallback.mean():.2%}）；"
      f"合并组全期年化超额的 |变化| 中位数 {sa0.ann_excess_diff.abs().median() * 1e4:.1f} bp、最大 {sa0.ann_excess_diff.abs().max() * 1e4:.1f} bp；"
      f"合并组在 {sens_scope} {len(sens_pers)} 个分段（{len(sens)} 格）中方向（按每笔 X̄ 判断）因规则改变而确定反转的 {sens_flip_txt}，"
      f"新旧规则任一端记为“{stg.UNSTABLE}”的 {len(sens_unst)} 格（§1.2，`rule_sensitivity.csv`）。")
    le = current_long_expiries(["ENTG", "FORM", "MXL", "HBM"])
    A(f"- 覆盖：{CAVEAT_53_70}（规格原文。按 `common.CHAIN_PATHS` 的当前链核对 {pnl.DTE_MAX + 1}–70 天的到期："
      + "，".join(f"{tk} " + ("、".join(f"{d} 天" for d in v) if v else "无") for tk, v in le.items()) + "。）")
    A("")

    # ---------------------------------------------------------------- 1 数据
    A("## 1. 数据与协议（§13.1）")
    A("")
    A("### 1.1 名字与角色")
    A("")
    A("| 名字 | 角色 | 链来源 | 首个决策戳 | 最后决策戳 | 有戳的周 | 决策戳 | 其中取同周后一戳 | 无可用戳的周 | 平价剔除的戳 | 有候选的戳 | 候选合约（面板行） |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in qc.itertuples():
        A(f"| {r.ticker} | {r.role} | `{r.tree}` | {str(r.first_decision)[:10]} | {str(r.last_decision)[:10]} | "
          f"{int(r.n_weeks_with_stamp)} | {int(r.n_decision_stamps)} | {int(r.n_weeks_fallback)} | "
          f"{int(r.n_weeks_no_valid_stamp)} | {int(r.n_parity_fail)} | {int(r.n_stamps_with_cand)} | {int(r.n_panel)} |")
    A("")
    ent = qc.set_index("ticker")
    entg_first = str(ent.loc["ENTG", "first_stamp"])[:10]
    entg_empty = int(ent.loc["ENTG", "n_empty"])
    entg_files = int(ent.loc["ENTG", "n_files"])
    entg_per = periods_covered(ent.loc["ENTG", "first_stamp"], ent.loc["ENTG", "last_stamp"])
    A(f"- **ENTG 只从 {entg_first} 起有数据**：cc14 树的 {entg_files} 个戳文件中 {entg_empty} 个只有表头（没有报价），"
      f"第一个有报价的周首戳即此日期；ENTG 的结果只覆盖 {'、'.join(pnl.PERIOD_LABEL[k] for k in entg_per)} "
      f"{'段' if len(entg_per) == 1 else '这几段'}。")
    mr = ent.loc["MRVL"]
    A(f"- **MRVL 只列出**：链只有 {int(mr.n_files)} 个戳（{str(mr.first_stamp)[:10]} 起），样本过短，不进任何合并统计（§13.1）。")
    ts = ent.loc["TSM"]
    ts_y0, ts_y1 = str(ts.first_stamp)[:4], str(ts.last_stamp)[:4]
    ts_per = periods_covered(ts.first_stamp, ts.last_stamp)
    A(f"- TSM（对照组）的冻结树只有 {str(ts.first_stamp)[:10]} 至 {str(ts.last_stamp)[:10]} 的链，只贡献 "
      f"{ts_y0 if ts_y0 == ts_y1 else ts_y0 + '–' + ts_y1} 年的交易（{'、'.join(pnl.PERIOD_LABEL[k] for k in ts_per)}）。"
      f"NXPI 自 {str(ent.loc['NXPI', 'first_stamp'])[:10]}、ON 自 {str(ent.loc['ON', 'first_stamp'])[:10]} 起。")
    A(f"- {'、'.join(pnl.NO_OPTION_DATA)} 没有历史期权数据（§13.1），决策卡上标“无历史期权数据（仅模型，无回测证据）”。")
    A(f"- {'、'.join(pnl.HOLD_CAL)} 是模型校准样本，不单独出结论（§13.1）；它们的逐名数字只在 §4.2 列出。")
    A("")
    A("### 1.2 决策戳、价格与质检")
    A("")
    n_not_first = int(qc.n_weeks_first_stamp_empty.sum())
    dec = stamps[stamps.decision.astype(bool)]
    sat = dec[pd.to_datetime(dec.stamp).dt.dayofweek == 5]
    sat_y = pd.to_datetime(sat.stamp).dt.year.value_counts().sort_index()
    sat_fri = int((pd.to_datetime(sat.t).dt.dayofweek == 4).sum())
    A("- 戳 → 交易日：≤ 戳日的最后一个交易日（与 `dolthub_provider.to_trading_date` 同法；假日戳重复前一交易日）。"
      + (f"决策戳中的周六戳 {len(sat)} 个（" + "，".join(f"{y} 年 {n} 个" for y, n in sat_y.items())
         + f"），其中 {sat_fri} 个映射到前一个周五、其余 {len(sat) - sat_fri} 个因周五休市映射到更早的交易日。" if len(sat) else "")
      + "同一交易日有多个戳时取戳日 = 交易日者。空文件不算戳。")
    n_wf_fail = int(qc.n_week_first_parity_fail.sum())
    n_fb = int(qc.n_weeks_fallback.sum())
    n_none = int(qc.n_weeks_no_valid_stamp.sum())
    pe = pd.read_parquet(pnl.PANEL, columns=["ticker", "expiry"]).drop_duplicates()
    exp_dow = pd.to_datetime(pe.expiry).dt.dayofweek.value_counts()
    ses = common.sessions()
    ue = pd.DatetimeIndex(pd.to_datetime(pe.expiry).unique())
    nxt = pd.DatetimeIndex([ses[min(ses.searchsorted(e, side="right"), len(ses) - 1)] for e in ue])
    same_wk = int((pd.Series(nxt.isocalendar().week.values * 1 + nxt.isocalendar().year.values * 100)
                   == pd.Series(ue.isocalendar().week.values * 1 + ue.isocalendar().year.values * 100)).sum())
    thu = ue[ue.dayofweek == 3]
    thu_fri_open = int(sum(1 for e in thu if (e + pd.Timedelta(days=1)) in set(ses)))
    A(f"- 决策戳（§13.1“统一用每 ISO 周的首个戳”“下一笔的决策日 = 上一笔到期日之后的第一个可用戳”）：每个名字、每个 ISO 周取"
      "第一个可用戳，可用 = 非空、有收盘价、通过平价质检。当周首个非空戳未通过质检时，按交易日顺序取同周后面第一个通过的戳；"
      f"整周都不通过则该周没有决策戳。因当周首戳为空而取同周后一个非空戳的周 {n_not_first} 个；周首戳平价不合格的周 {n_wf_fail} 个，"
      f"其中 {n_fb} 个改用同周后一个通过质检的戳，{n_none} 个整周没有可用戳。面板中候选合约的 {len(ue)} 个不同到期日里"
      + "、".join(f"{'周五' if k == 4 else '周四' if k == 3 else f'星期{k + 1}'} {int((ue.dayofweek == k).sum())} 个"
                 for k in sorted(set(ue.dayofweek)))
      + f"（周四到期中次日周五开市的 {thu_fri_open} 个），到期日之后同一 ISO 周内还有交易日的 {same_wk} 个"
      + ("，所以“到期日之后的第一个可用戳”就是之后各周决策戳中的第一个。" if same_wk == 0 else
         "；这些到期之后同周剩余交易日上的戳不作决策戳，是与字面规则的差别。"))
    tf = trades[~trades.excluded.astype(bool)]
    n_tr_fb = tf.groupby("strategy").fallback.sum() / stg.N_OFFSETS
    n_tr = tf.groupby("strategy").size() / stg.N_OFFSETS
    hd = sens[(sens.period == "all") & sens.strategy.isin(["M-μ1[sel]", "U-δ0.20"])]
    big = sens.loc[sens.ann_excess_diff.abs().idxmax()] if len(sens) else None
    s_all = sens[sens.period == "all"]
    A(f"  旧版本（上一轮）只用周首戳：周首戳不合格则该周没有决策戳、序列等到下一周。改为上述规则后，落在“同周后一个戳”上的交易"
      f"（相位平均，全部名字、不含剔除的交易）共 {n_tr_fb.sum():.1f} 笔，占全部 {n_tr.sum():.1f} 笔的 {n_tr_fb.sum() / n_tr.sum():.2%}；"
      f"按策略 {n_tr_fb.min():.1f}–{n_tr_fb.max():.1f} 笔。对合并组全期年化超额的影响（`rule_sensitivity.csv`，新规则 − 旧规则）："
      + "；".join(f"{stg.GROUP_LABEL[r.group]} {sname(r.strategy)} {pct(r.ann_excess_new)}（旧 {pct(r.ann_excess_old)}）"
                 for r in hd.itertuples())
      + f"。全期各合并组格的 |差| 中位数 {s_all.ann_excess_diff.abs().median() * 1e4:.1f} bp、最大 {s_all.ann_excess_diff.abs().max() * 1e4:.1f} bp；"
      + (f"含分段的所有格中最大的是 {stg.GROUP_LABEL[big.group]} {sname(big.strategy)} {pnl.PERIOD_LABEL[big.period]}"
         f"（{pct(big.ann_excess_new)}，旧 {pct(big.ann_excess_old)}）；" if big is not None else "")
      + f"合并组在 {sens_scope} {len(sens_pers)} 个分段共 {len(sens)} 格中，方向（按每笔 X̄ 判断，|X̄| < {stg.SIGN_EPS:.2%} 记为“{stg.UNSTABLE}”，年化超额与 X̄ 同号）因规则改变而确定反转的 {sens_flip_txt}；"
      f"新旧规则任一端记为“{stg.UNSTABLE}”、不判反转的 {len(sens_unst)} 格。")
    A(f"- S_t = 该交易日 close_raw；S_e = 到期日（或之前最后一个交易日）close_raw。候选：call，{pnl.DTE_MIN} ≤ DTE ≤ {pnl.DTE_MAX}，"
      f"K ≥ S_t，bid ≥ {pnl.MIN_BID}，价差 ≤ {pnl.MAX_SPREAD:.0%}。到期晚于 2026-09-25 的 {int(qc.n_unexpired.sum())} 个候选不入面板。")
    n_par = len(par)
    n_chk = int(stamps.parity_dev.notna().sum())
    A(f"- 平价远期质检：检查过的戳中 {n_chk} 个有成对报价，|S_parity/S_t − 1| > 2% 的 {n_par} 个整戳剔除（`parity_dropped.csv`，"
      f"含周首戳 {int((par.week_rank == 0).sum())} 个、同周后补的戳 {int((par.week_rank > 0).sum())} 个）；"
      f"没有成对报价、无法质检而保留的 {int((stamps.qc == 'parity_na').sum())} 个。偏离在 2% 以内的保留，这部分误差留在 X 中。")
    dd, ds = desync_by_date(stamps)
    dd.drop(columns=["p_year"]).to_csv(OUT / "parity_desync_by_date.csv", index=False)
    by_yr = ds["by_year"]
    rate = by_yr.desync / by_yr.stamps
    A(f"  失步 = |偏离| > {DESYNC_DEV:.0%}（含 {DESYNC_DEV:.0%}–{pnl.PARITY_MAX_DEV:.0%} 之间保留的戳）。按日期度量（只用各名字各周的首个非空戳，"
      f"所有名字同一日程；`parity_desync_by_date.csv`）：{ds['n_dates']} 个日期、{ds['n_stamps']} 个戳中失步 {ds['n_desync']} 个"
      f"（其中 2% 以内保留的 {ds['n_band']} 个、剔除的 {ds['n_fail']} 个），分布在 {ds['n_dates_any']} 个日期。"
      f"半数及以上名字（且检查的名字 ≥ {WIDE_MIN_NAMES}）同时失步的日期 {ds['n_wide']} 个，这些日期上的失步戳 {ds['desync_on_wide']} 个，"
      f"占全部失步的 {ds['share_on_wide']:.1%}（2% 以内保留的 {ds['band_on_wide']} / {ds['n_band']}，剔除的 {ds['fail_on_wide']} / {ds['n_fail']}）。"
      f"若同一年内各名字独立失步（概率 = 该年失步率），半数及以上失步日期数的期望为 {ds['null_wide_mean']:.2f} 个、99% 分位 {ds['null_wide_p99']:.0f} 个"
      f"（模拟 {N_NULL} 次，达到观测值的频率 "
      + (f"< 1/{N_NULL}" if ds["p_wide_ge_obs"] == 0 else f"{ds['p_wide_ge_obs']:.4f}") + "）。")
    y = ds["last_year"]
    rest_rate = float(rate.drop(y).median()) if len(rate) > 1 else np.nan
    # 只写测得的量：落在半数及以上失步日期上的失步占比；这些日期以外的失步率另按年列出（见下）
    conc = (f"失步按日期集中：{ds['share_on_wide']:.1%} 的失步落在 {ds['n_wide']} 个半数及以上名字同时失步的日期上，"
            f"半数及以上失步日期数高于独立假设的 99% 分位"
            if ds["concentrated"] and ds["share_on_wide"] >= 0.5 else
            ("失步有按日期集中的迹象（半数及以上失步日期数高于独立假设的 99% 分位），但这些日期只占全部失步的少数"
             if ds["concentrated"] else "失步没有按日期集中（半数及以上失步日期数不高于独立假设的 99% 分位）"))
    out_y = ds["by_year_out"]
    A(f"  {conc}。按年：" + "，".join(f"{yy} 失步率 {rate[yy]:.1%}、半数及以上失步日期 {int(by_yr.wide[yy])} / {int(by_yr.dates[yy])}"
                                     for yy in by_yr.index) + "。"
      + "半数及以上失步日期以外的失步率（失步戳 / 检查的戳）："
      + "，".join(f"{yy} {(out_y.desync[yy] / out_y.stamps[yy] if out_y.stamps[yy] else np.nan):.1%}"
                 f"（{int(out_y.desync[yy])} / {int(out_y.stamps[yy])}）" for yy in out_y.index) + "。"
      + f"{y} 年失步率 {rate[y]:.1%}（其余年份中位数 {rest_rate:.1%}），"
      f"{y} 年的 {ds['desync_last_year']} 个失步戳中 {ds['desync_last_year_on_wide']} 个"
      f"（{(ds['desync_last_year_on_wide'] / ds['desync_last_year'] if ds['desync_last_year'] else np.nan):.1%}）落在该年 "
      f"{ds['wide_last_year']} 个半数及以上失步日期上"
      + (f"；{y} 年的高失步率主要来自这些日期。" if ds["desync_last_year"] and
         ds["desync_last_year_on_wide"] / ds["desync_last_year"] >= 0.5 else "。")
      + "因平价剔除只针对超过 2% 的戳，这些日期上 1%–2% 之间保留的戳，其 S_t 与期权报价的时点误差留在 X 中。")
    A("")
    A("### 1.3 拆股与分拆（§13.1）")
    A("")
    A("由 close_raw/close 的比值变化识别（与 `research/cc14/data/DATA_REPORT_prices.md` §4 的表一致）。(t, e] 含该日的合约在面板中保留但不计 X；"
      "策略选中这类合约时记为“剔除的交易”，其占用的日历时间从年数中扣除。")
    A("")
    A("| 名字 | 日期 | 比例 | 跨该日的候选行 | 涉及的决策戳 |")
    A("|---|---|---|---|---|")
    for r in sp.itertuples():
        A(f"| {r.ticker} | {r.date} | {r.factor:.3f} | {int(r.n_rows_span)} | {int(r.n_stamps_span)} |")
    ex_tr = trades[trades.excluded].groupby("strategy").size() / stg.N_OFFSETS
    A("")
    A("策略层被剔除的交易（相位平均，全部名字合计）：" + "，".join(f"{sname(k)} {v:.1f}" for k, v in ex_tr.items()) + "。"
      if len(ex_tr) else "策略层没有被剔除的交易。")
    A("")
    A("### 1.4 时点一致的输入")
    A("")
    A(f"- σ̂：`vol.pit_sigma_frame`，取 date ≤ t 的最近一行；预测期按 N − n_ex 映射（≤ 30 → 21 日，> 30 → 42 日）。"
      f"选定方法 {sel} 与 F1（旧口径）各一套，模型策略两套都跑（v0.3 §13.2）。")
    A("- 跳空：`jumps.jump_dist_for(ticker, t, e)`，历史事件只用 d+1 ≤ t；是否跨财报按实际公布日（§5 回测约定）。")
    A("- r = `common.rate(t)`；β = `common.weekly_beta(ticker, t)`（104 周，截到 [0.8, 2.0]）；μ1_t = r + β·5%；"
      "μ4_t = 过去 252 日年化对数收益 + ½σ²（adj_close ≤ t）。")
    A("- 股息：`dividends.csv` 中 (t, e] 的除息；该文件是拆股调整金额，按 t 日 close_raw/close 还原为实际金额。")
    A("- 已实现 X（§2，R1 到期收盘买回）= b·e^{rT} − f − (S_e − K)^+ − c_R1(S_e)·1{S_e > K}；另存次日开盘买回的 X_open。"
      "提前行权无法从数据观察，一律按持有到期计。")
    A("- ĝ（§13.0.3，事后）：同名同段 adj_close 日对数收益均值 ×252 + ½·年化方差；区间见 `ghat.csv`。"
      "X^dn = b·e^{rT} − f − (S_e^dn − K)^+ − c_R1·1{S_e^dn > K}，S_e^dn = S_e·exp(−(ĝ − μ1_t)·T)。")
    A("")

    # ---------------------------------------------------------------- 2 策略
    A("## 2. 策略（§13.2）与指标（§13.3）")
    A("")
    A("| 策略 | 规则 |")
    A("|---|---|")
    A("| U-δ0.10 / 0.20 / 0.30 | \\|δ − 目标\\| ≤ 0.05（DoltHub delta）；DTE 最接近 35 天（等距取短），再取 δ 最接近者 |")
    A("| U-k5 / 10 / 15 | K/S − 1 在 5% ± 2.5pp、10% ± 2.5pp、15% ± 5pp 内；到期同上，再取最接近目标者 |")
    A(f"| M-μ1[{sel}] / [F1] | 用户规则：E[X \\| μ1_t]/S > 0（δ = 0，未校准）中年化 bid 收益率最高者 |")
    A(f"| M-maxE[{sel}] / [F1] | 对照规则：E[X \\| μ1_t]/S > 0 中年化 E[X \\| μ1_t] 最高者 |")
    A(f"| M-mom[{sel}] / [F1] | 用户规则，μ = μ4_t |")
    A(f"| M-μ2g15[{sel}] / [F1] | 只对 INTC、LITE，用户规则，μ = μ2（g = 15%，H = 1 年） |")
    A("")
    A(f"M-μ2g15：{stg.STRATEGY_NOTE['M-μ2g15']}")
    A("")
    A(f"- 序列：每个名字一条，一次一张；决策戳 t ≤ {stg.CUTOFF.date()}（2026-09-25 前 {pnl.DTE_MAX} 天，保证所有候选都已到期）；"
      "决策戳为每周第一个可用戳（§1.2）；本戳无可选合约（含模型判定不划算）则顺延，空闲期 X = 0；"
      "成交后下一决策日 = 到期日之后的第一个决策戳；"
      f"相位偏移 0–{stg.N_OFFSETS - 1}，结果取相位平均。")
    A("- 策略层年化超额 = Σ X_i/S_i ÷ 日历年数（相位平均的 Σ ÷ 相位平均的年数）；这是覆盖部分的超额。"
      "基金 bp/年 = 年化超额 × 20% × 该名字持仓 bp（`positions.csv`，同业没有）。")
    A(f"- 覆盖率 = 有该策略可选合约全集的周 ÷ 日历周；覆盖率 < {stg.COVERAGE_MIN:.0%} 或交易 < {stg.TRADES_MIN} 笔（相位平均）"
      "标“样本不足”（表中 †；合并组的覆盖率 = 各名字覆盖周数之和 ÷ 日历周数之和，交易数为各名字相加）。"
      f"全期年化超额与“剔除 2025–26”方向相反的格（§13.0.1）在全期数字后标 {FLIP}，逐格列在 §7；"
      f"全期或剔除后的每笔均值 |X̄| < {stg.SIGN_EPS:.2%}、方向记为“{stg.UNSTABLE}”的格标 {UMARK}（不判相反；年化超额与 X̄ 同号，沿用同一结论）。分段格按同一规则判断：单名格中标“样本不足”的比例 "
      + "，".join(f"{pnl.PERIOD_LABEL[k]} {share_flag.get(k, np.nan):.0%}" for k in ("P1", "P2", "P3", "all")) + "。")
    nb_max = pl.groupby("period").n_blocks.max()
    short = [k for k in stg.PERIOD_KEYS if k in nb_max.index and nb_max[k] < stg.BLOCKS_MIN]
    A(f"- CI：日历季度块自助 {stg.N_BOOT} 次，95% 百分位；块数 < {stg.BLOCKS_MIN} 不报 CI（与 §14 同一规则）"
      + ("，所以合并组的 " + "、".join(f"{pnl.PERIOD_LABEL[k]}（{int(nb_max[k])} 个季度）" for k in short) + " 不报 CI"
         if short else "")
      + "；`metrics_*.csv` 中块数不足的格 *_lo / *_hi 列为空，`ci_flag` 列注明。合并组每次抽样对所有名字取同一批季度，"
      "同一 (组, 分段) 的全部策略共用同一批抽样。")
    A("- 合并组主口径为交易 / 时间加权（各名字的 ΣX/S、笔数、年数相加后取比值）；名字等权只作敏感性（`metrics_pooled.csv` 的 `*_name_equal` 列）。")
    A("")

    # ---------------------------------------------------------------- 3 合并组
    A("## 3. 合并组结果")
    A("")
    for g in ("A层", "持仓组", "对照组"):
        A(f"### 3.{['A层', '持仓组', '对照组'].index(g) + 1} {stg.GROUP_LABEL[g]}")
        A("")
        names = pl[(pl.group == g) & (pl.period == "all")].names.iloc[0] if len(pl[pl.group == g]) else ""
        A(f"名字：{names}。每格为策略层年化超额（占 S），括号内为每笔均值 X̄；† 样本不足，{FLIP} 全期与剔除 2025–26 方向相反，"
          f"{UMARK} 方向记为“{stg.UNSTABLE}”。")
        A("")
        A("| 策略 | 起点–2022-12 | 2023–24 | 2025–26 | 全期 | 全期 CI | 剔除 2025–26 | 笔数/相位（全期） |")
        A("|---|---|---|---|---|---|---|---|")
        for st in stg.STRATEGIES:
            s = st["name"]
            if not np.isfinite(P(s, g, "all", "ann_excess")):
                continue
            cells = [f"{pct(P(s, g, per, 'ann_excess'))}{mark(PS(s, g, per, 'sample_flag'))}"
                     f"{fm('合并组', s, g) if per == 'all' else ''}（{pct(P(s, g, per, 'mean_x_pct'))}）"
                     for per in ("P1", "P2", "P3", "all")]
            A(f"| {sname(s)} | " + " | ".join(cells)
              + f" | {ci_str(P(s, g, 'all', 'ann_excess_lo'), P(s, g, 'all', 'ann_excess_hi'), P(s, g, 'all', 'n_blocks'))}"
              + f" | {pct(P(s, g, 'ex2526', 'ann_excess'))}{mark(PS(s, g, 'ex2526', 'sample_flag'))}（{pct(P(s, g, 'ex2526', 'mean_x_pct'))}）"
              + f" | {num(P(s, g, 'all', 'n_trades_per_offset'))} |")
        A("")

    # ---------------------------------------------------------------- 4 逐名
    A("## 4. 逐名结果（全期，未检验容量）")
    A("")
    A("### 4.1 A 层（MU INTC LITE）")
    A("")
    A("| 名字 | 策略 | 年化超额 | CI | 基金 bp/年 | 笔数/相位 | 覆盖率 | 每笔均值 | 中位数 | 胜率 | 被行权率 | 最差一笔 | X̄^dn | 漂移部分 | 剔除 2025–26 |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")

    def name_row(tk, s):
        g = lambda c, per="all": B(s, tk, per, c)  # noqa: E731
        if not np.isfinite(g("years_per_offset")) or g("years_per_offset") <= 0:
            return None
        fb = g("fund_bp_per_year")
        return (f"| {tk} | {sname(s)}{mark(g('sample_flag'))} | {pct(g('ann_excess'))}{fm('名字', s, tk)} | "
                f"{ci_str(g('ann_excess_lo'), g('ann_excess_hi'), g('n_blocks'))} | "
                f"{(f'{fb:+.1f}' if np.isfinite(fb) else '—')} | {num(g('n_trades_per_offset'))} | "
                f"{pct(g('coverage'), 0, False)} | {pct(g('mean_x_pct'))} | {pct(g('median_x_pct'))} | "
                f"{pct(g('win_rate'), 0, False)} | {pct(g('assign_rate'), 0, False)} | {pct(g('worst_x_pct'), 1)} | "
                f"{pct(g('mean_x_dn_pct'))} | {pct(g('drift_part'))} | {pct(g('ann_excess', 'ex2526'))} |")
    for tk in pnl.HOLD_A:
        for st in stg.STRATEGIES:
            if st.get("tickers") and tk not in st["tickers"]:
                continue
            r = name_row(tk, st["name"])
            if r:
                A(r)
    A("")
    A(f"† = 样本不足（覆盖率 < 60% 或交易 < 30 笔）；{FLIP} = 全期与剔除 2025–26 方向相反；{UMARK} = 方向记为“{stg.UNSTABLE}”。"
      "分段数字见 `metrics_by_name.csv`。")
    A("")
    A("A 层分段（§13.0.1：每个指标分三段，另给剔除 2025–26；全期见上表；† 样本不足；CI 在块数 ≥ "
      f"{stg.BLOCKS_MIN} 时给出）：")
    A("")
    A("| 名字 | 策略 | 分段 | 年化超额 | CI | 笔数/相位 | 覆盖率 | 每笔均值 | 中位数 | 胜率 | 被行权率 | 最差一笔 | X̄^dn | 漂移部分 |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for tk in pnl.HOLD_A:
        for s in MAIN + (["M-μ2g15[sel]", "M-μ2g15[F1]"] if tk in pnl.MU2_TICKERS else []):
            for per in ("P1", "P2", "P3", "ex2526"):
                g = lambda c: B(s, tk, per, c)  # noqa: E731
                if not np.isfinite(g("years_per_offset")) or g("years_per_offset") <= 0:
                    A(f"| {tk} | {sname(s)} | {pnl.PERIOD_LABEL[per]} | 无数据 | — | — | — | — | — | — | — | — | — | — |")
                    continue
                A(f"| {tk} | {sname(s)} | {pnl.PERIOD_LABEL[per]} | {pct(g('ann_excess'))}{mark(g('sample_flag'))} | "
                  f"{ci_str(g('ann_excess_lo'), g('ann_excess_hi'), g('n_blocks'))} | {num(g('n_trades_per_offset'))} | "
                  f"{pct(g('coverage'), 0, False)} | {pct(g('mean_x_pct'))} | {pct(g('median_x_pct'))} | "
                  f"{pct(g('win_rate'), 0, False)} | {pct(g('assign_rate'), 0, False)} | {pct(g('worst_x_pct'), 1)} | "
                  f"{pct(g('mean_x_dn_pct'))} | {pct(g('drift_part'))} |")
    A("")
    A("### 4.2 校准样本（FORM WDC MXL ENTG，不单独出结论）")
    A("")
    A(f"年化超额为全期；{FLIP} = 全期与剔除 2025–26 方向相反（§13.0.1）；{UMARK} = 方向记为“{stg.UNSTABLE}”。")
    A("")
    A("| 名字 | 策略 | 年化超额（全期） | 剔除 2025–26 | 笔数/相位 | 覆盖率 | 每笔均值 | X̄^dn | 标记 |")
    A("|---|---|---|---|---|---|---|---|---|")
    for tk in pnl.HOLD_CAL:
        for s in MAIN:
            if not np.isfinite(B(s, tk, "all", "years_per_offset")):
                continue
            A(f"| {tk} | {sname(s)} | {pct(B(s, tk, 'all', 'ann_excess'))}{fm('名字', s, tk)} | "
              f"{pct(B(s, tk, 'ex2526', 'ann_excess'))} | {num(B(s, tk, 'all', 'n_trades_per_offset'))} | "
              f"{pct(B(s, tk, 'all', 'coverage'), 0, False)} | {pct(B(s, tk, 'all', 'mean_x_pct'))} | "
              f"{pct(B(s, tk, 'all', 'mean_x_dn_pct'))} | {B(s, tk, 'all', 'sample_flag') if isinstance(B(s, tk, 'all', 'sample_flag'), str) else ''} |")
    A("")
    A("### 4.3 对照组逐名（全期）")
    A("")
    A(f"每格为全期年化超额；† 样本不足，{FLIP} 全期与剔除 2025–26 方向相反（剔除后的数值见 §7.2），{UMARK} 方向记为“{stg.UNSTABLE}”。")
    A("")
    A("| 名字 | " + " | ".join(sname(s) for s in MAIN) + " |")
    A("|---|" + "---|" * len(MAIN))
    for tk in pnl.CTRL:
        A(f"| {tk} | " + " | ".join(f"{pct(B(s, tk, 'all', 'ann_excess'))}{mark(B(s, tk, 'all', 'sample_flag'))}"
                                    f"{fm('名字', s, tk)}" for s in MAIN) + " |")
    A("")
    A("### 4.4 MRVL（仅列出）")
    A("")
    for s in MAIN:
        n = B(s, "MRVL", "all", "n_trades_per_offset")
        A(f"- {sname(s)}：{num(n)} 笔/相位，年化超额 {pct(B(s, 'MRVL', 'all', 'ann_excess'))}{fm('名字', s, 'MRVL')}，"
          f"覆盖率 {pct(B(s, 'MRVL', 'all', 'coverage'), 0, False)}（样本过短，不解读）。")
    A("")

    # ---------------------------------------------------------------- 5 σ 口径
    A(f"## 5. σ 口径对照（{sel} 与 F1，v0.3 §13.2）")
    A("")
    A("| 组 | 规则 | 全期年化（" + sel + "） | 全期年化（F1） | 剔除 2025–26（" + sel + "） | 剔除 2025–26（F1） | 笔数/相位（" + sel + " / F1） |")
    A("|---|---|---|---|---|---|---|")
    for g in ("A层", "持仓组", "对照组"):
        for rule in ("M-μ1", "M-maxE", "M-mom"):
            a, b = f"{rule}[sel]", f"{rule}[F1]"
            A(f"| {stg.GROUP_LABEL[g]} | {rule} | {pct(P(a, g, 'all', 'ann_excess'))} | {pct(P(b, g, 'all', 'ann_excess'))} | "
              f"{pct(P(a, g, 'ex2526', 'ann_excess'))} | {pct(P(b, g, 'ex2526', 'ann_excess'))} | "
              f"{num(P(a, g, 'all', 'n_trades_per_offset'))} / {num(P(b, g, 'all', 'n_trades_per_offset'))} |")
    A("")
    A("哪个 σ 口径的“更划算”信号更可靠由 §13.4 校准回答；本节只报告两者回放的结果。")
    A("")

    # ---------------------------------------------------------------- 6 漂移分解与用语
    A("## 6. 漂移分解与 §13.0.4 用语核对")
    A("")
    A("X̄ = X̄^dn（波动与跳空部分）+ (X̄ − X̄^dn)（漂移部分），每笔 X/S 的交易加权均值；X^dn 为事后诊断，不可实现。"
      "持仓组 = 十四只中有历史期权的七只。")
    A("")
    A(f"用语规则（§13.0.4）按字面执行，全期与剔除 2025–26 各判一次（§13.0.1）；规则中每个“< 0”都按点估计判断，"
      f"|点估计| < {stg.SIGN_EPS:.2%} 时记为“{stg.UNSTABLE}”，该规则既不成立也不否定：")
    A(f"- 只有持仓组 X̄^dn < 0 且对照组 X̄ < 0 时，才写“{PHRASE_INSUFFICIENT}”。")
    A(f"- 只有持仓组原始 X̄ < 0 时，才写“{PHRASE_DRIFT}”；本文另要求漂移部分为负且绝对值大于 X̄^dn，“主要”二字才成立。")
    A("")
    A("### 6.1 全期与剔除 2025–26")
    A("")
    A(f"{FLIP} = 该 X̄ 在全期与剔除 2025–26 方向相反（`direction_checks.csv`，metric = mean_x_pct），{UMARK} = 方向记为“{stg.UNSTABLE}”。"
      f"“可写”列为“全期 / 剔除 2025–26”，取值 是 / 否 / {stg.UNSTABLE}。")
    A("")
    A("| 策略 | 持仓组 X̄ 全期 | 持仓组 X̄ 剔除 | 持仓组 X̄^dn 全期 | X̄^dn CI（全期） | 持仓组 X̄^dn 剔除 | 漂移部分 全期 | 漂移部分 剔除 "
      "| 对照组 X̄ 全期 | 对照组 X̄ 剔除 | 对照组 X̄^dn 全期 | 可写“" + PHRASE_INSUFFICIENT + "” | 可写“" + PHRASE_DRIFT + "” |")
    A("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    wx = wdx.set_index("strategy")
    def xm(who, s_):
        k = ("合并组", s_, who)
        return FLIP if k in flips_x else (UMARK if k in unst_x else "")

    for r in wd.itertuples():
        x = wx.loc[r.strategy] if r.strategy in wx.index else None
        xv = (lambda c: float(x[c]) if x is not None else np.nan)
        hf = xm("持仓组", r.strategy)
        cf = xm("对照组", r.strategy)
        A(f"| {sname(r.strategy)} | {pct(r.hold_xbar)}{hf} | {pct(xv('hold_xbar'))} | {pct(r.hold_xbar_dn)} | "
          f"{ci_str(r.hold_xbar_dn_lo, r.hold_xbar_dn_hi, r.hold_n_blocks)} | {pct(xv('hold_xbar_dn'))} | "
          f"{pct(r.hold_drift_part)} | {pct(xv('hold_drift_part'))} | {pct(r.ctrl_xbar)}{cf} | {pct(xv('ctrl_xbar'))} | "
          f"{pct(r.ctrl_xbar_dn)} | {r.may_write_insufficient_compensation_label} / "
          f"{x['may_write_insufficient_compensation_label'] if x is not None else '—'} | "
          f"{r.may_write_drift_sentence_label} / {x['may_write_drift_sentence_label'] if x is not None else '—'} |")
    A("")

    U = stg.UNSTABLE

    def verdict(r) -> list[str]:
        parts = []
        lab2 = r.may_write_drift_sentence_label
        detail = f"X̄ {pct(r.hold_xbar)}，漂移部分 {pct(r.hold_drift_part)}，X̄^dn {pct(r.hold_xbar_dn)}"
        if lab2 == "是":
            parts.append(f"{PHRASE_DRIFT}（{detail}）")
        else:
            why = []
            if r.hold_xbar_negative_label == U:
                why.append(f"持仓组 X̄ {pct(r.hold_xbar)} 记为“{U}”")
            elif r.hold_xbar_negative_label == "否":
                why.append(f"持仓组 X̄ {pct(r.hold_xbar)} ≥ 0")
            if r.drift_is_main_part_label == U:
                why.append(f"漂移部分 {pct(r.hold_drift_part)} 记为“{U}”")
            elif r.drift_is_main_part_label == "否":
                why.append(f"漂移部分不是主要来源（漂移 {pct(r.hold_drift_part)}，X̄^dn {pct(r.hold_xbar_dn)}）")
            if lab2 == U:
                parts.append(f"不据此写或否定“{PHRASE_DRIFT}”（" + "；".join(why) + "）")
            elif r.hold_xbar_negative_label == "是":
                parts.append(f"持仓组 X̄ {pct(r.hold_xbar)} < 0，但" + "；".join(why))
            else:
                parts.append(f"不写“{PHRASE_DRIFT}”（" + "；".join(why) + "）")
        dn_ci0 = np.isfinite(r.hold_xbar_dn_lo) and np.isfinite(r.hold_xbar_dn_hi) and r.hold_xbar_dn_lo <= 0 <= r.hold_xbar_dn_hi
        lab = r.may_write_insufficient_compensation_label
        if lab == "是":
            parts.append(f"可以写“{PHRASE_INSUFFICIENT}”" + ("，但持仓组 X̄^dn 的 CI 含 0，只是点估计为负" if dn_ci0 else ""))
        else:
            why = []
            if r.hold_xbar_dn_sign == U:
                why.append(f"持仓组 X̄^dn {pct(r.hold_xbar_dn)} 记为“{U}”")
            elif r.hold_xbar_dn_sign != "负":
                why.append(f"持仓组 X̄^dn {pct(r.hold_xbar_dn)} ≥ 0")
            if not np.isfinite(r.ctrl_xbar):
                why.append("无对照（M-μ2g15 只有 INTC、LITE）")
            elif r.ctrl_xbar_sign == U:
                why.append(f"对照组 X̄ {pct(r.ctrl_xbar)} 记为“{U}”")
            elif r.ctrl_xbar_sign != "负":
                why.append(f"对照组 X̄ {pct(r.ctrl_xbar)} 不小于 0")
            head = f"不据此写或否定“{PHRASE_INSUFFICIENT}”" if lab == U else f"不写“{PHRASE_INSUFFICIENT}”"
            parts.append(head + "（" + "；".join(why) + "）")
        return parts

    for r in wd.itertuples():
        full = "；".join(verdict(r))
        x = wdx[wdx.strategy == r.strategy]
        if len(x):
            xr = next(x.itertuples())
            diff = []
            if bool(r.may_write_drift_sentence_differs_ex2526):
                diff.append("“跑输持有、主要来自漂移”")
            if bool(r.may_write_insufficient_compensation_differs_ex2526):
                diff.append("“不足以补偿”")
            flip = []
            if r.hold_xbar_flip_ex2526:
                flip.append(f"持仓组 X̄ 由全期 {pct(r.hold_xbar)} 变为 {pct(xr.hold_xbar)}")
            if r.ctrl_xbar_flip_ex2526:
                flip.append(f"对照组 X̄ 由全期 {pct(r.ctrl_xbar)} 变为 {pct(xr.ctrl_xbar)}")
            ex = "剔除 2025–26：" + "；".join(verdict(xr))
            uns = [nm for nm, c in (("持仓组 X̄", "hold_xbar"), ("对照组 X̄", "ctrl_xbar"))
                   if getattr(r, f"{c}_dir_ex2526") == U]
            if uns:
                ex += f"（{'、'.join(uns)} 的全期或剔除后 |X̄| < {stg.SIGN_EPS:.2%}，方向记为“{U}”，不判相反）"
            if diff or flip:
                ex += "。**§13.0.1：" + "；".join(
                    ([f"{'、'.join(diff)}的判断与全期相反"] if diff else []) + ([f"{'、'.join(flip)}，方向相反"] if flip else [])) + "**"
            else:
                ex += "（与全期结论相同）"
        else:
            ex = "剔除 2025–26：无数据"
        A(f"- {sname(r.strategy)}：全期，{full}。{ex}。")
    A("")
    ok1, ok2 = wd[wd.may_write_insufficient_compensation], wd[wd.may_write_drift_sentence]
    ok1x, ok2x = wdx[wdx.may_write_insufficient_compensation], wdx[wdx.may_write_drift_sentence]
    A(f"合计：全期可以写“{PHRASE_DRIFT}”的 {len(ok2)} / {len(wd)} 个，剔除 2025–26 后{count_phrase(len(ok2x), len(ok2))} "
      f"{len(ok2x)} / {len(wdx)} 个（{names_list(ok2x)}{set_change(ok2, ok2x)}）；全期可以写“{PHRASE_INSUFFICIENT}”的 {len(ok1)} / {len(wd)} 个，"
      f"剔除后{count_phrase(len(ok1x), len(ok1))} {len(ok1x)} / {len(wdx)} 个（{names_list(ok1x)}{set_change(ok1, ok1x)}）。"
      "全期结论与剔除后不同的，不能据全期数字推断 2025 年以前的情形。")
    A("")

    A("### 6.2 分段分解（§13.0.1）")
    A("")
    A("每格为 X̄（X̄^dn / 漂移部分）。分段按决策日归属；剔除 2025–26 = 决策日 ≤ 2024-12。")
    A("")
    pers = ["P1", "P2", "P3", "all", "ex2526"]
    for g in ("持仓组", "对照组"):
        A(f"{stg.GROUP_LABEL[g]}：")
        A("")
        A("| 策略 | " + " | ".join(pnl.PERIOD_LABEL[k] for k in pers) + " |")
        A("|---|" + "---|" * len(pers))
        for st in stg.STRATEGIES:
            s = st["name"]
            if not any(np.isfinite(P(s, g, k, "mean_x_pct")) for k in pers):
                continue
            A(f"| {sname(s)} | " + " | ".join(
                f"{pct(P(s, g, k, 'mean_x_pct'))}（{pct(P(s, g, k, 'mean_x_dn_pct'))} / {pct(P(s, g, k, 'drift_part'))}）"
                if np.isfinite(P(s, g, k, "mean_x_pct")) else "—" for k in pers) + " |")
        A("")
    cnt = wd_all.groupby("period")[["may_write_drift_sentence", "may_write_insufficient_compensation"]].sum()
    ucnt = wd_all.assign(u2=wd_all.may_write_drift_sentence_label.eq(stg.UNSTABLE),
                         u1=wd_all.may_write_insufficient_compensation_label.eq(stg.UNSTABLE)).groupby("period")[["u2", "u1"]].sum()
    tot = wd_all.groupby("period").size()
    A("逐分段按同一用语规则判断的策略数：" + "；".join(
        f"{pnl.PERIOD_LABEL[k]} 可写“跑输持有、主要来自漂移” {int(cnt.loc[k, 'may_write_drift_sentence'])} / {int(tot[k])}"
        + (f"（{int(ucnt.loc[k, 'u2'])} 个{stg.UNSTABLE}）" if ucnt.loc[k, "u2"] else "")
        + f"、可写“不足以补偿” {int(cnt.loc[k, 'may_write_insufficient_compensation'])} / {int(tot[k])}"
        + (f"（{int(ucnt.loc[k, 'u1'])} 个{stg.UNSTABLE}）" if ucnt.loc[k, "u1"] else "")
        for k in pers if k in cnt.index) + "（`wording_checks.csv` 的 period 列与 *_label 列）。")
    A("")

    # ---------------------------------------------------------------- 7 方向核对
    A("## 7. 全期与“剔除 2025–26”的方向核对（§13.0.1）")
    A("")
    fl = dirc[dirc.opposite & (dirc.metric == "ann_excess")]
    flg = fl[fl.level == "合并组"]
    fln = fl[(fl.level == "名字") & fl.who.isin(pnl.HOLD_A)]
    A(f"年化超额方向相反的格：合并组 {len(flg)} 个，A 层名字 {len(fln)} 个，全部名字 {int((fl.level == '名字').sum())} 个"
      "（明细 `direction_checks.csv`，每笔均值 X̄ 的核对也在其中）。"
      f"每笔均值 X̄ 方向相反的合并组格 {sum(1 for f in flips_x if f[0] == '合并组')} 个，其中持仓组、对照组的 "
      f"{sum(1 for f in flips_x if f[0] == '合并组' and f[2] in ('持仓组', '对照组'))} 个在 §6.1 标 {FLIP}。")
    A("")
    def flip_table(df):
        A("| 层级 | 对象 | 策略 | 全期 | 剔除 2025–26 | 剔除后笔数/相位 |")
        A("|---|---|---|---|---|---|")
        for r in df.itertuples():
            who = stg.GROUP_LABEL.get(r.who, r.who)
            A(f"| {r.level} | {who} | {sname(r.strategy)} | {pct(r.full)} | {pct(r.ex2526)} | {num(r.ex2526_trades_per_offset)} |")
        A("")

    A("### 7.1 合并组与 A 层名字")
    A("")
    if len(flg) or len(fln):
        flip_table(pd.concat([flg, fln]))
    else:
        A("没有方向相反的格。")
        A("")
    # §4.2–§4.4 表中显示的其余名字格（校准样本、对照组、MRVL，MAIN 策略）
    shown = fl[(fl.level == "名字") & fl.who.isin(pnl.HOLD_CAL + pnl.CTRL + pnl.LIST_ONLY) & fl.strategy.isin(MAIN)]
    shown = shown.assign(_o=shown.who.map({t: i for i, t in enumerate(pnl.HOLD_CAL + pnl.CTRL + pnl.LIST_ONLY)}),
                         _s=shown.strategy.map({t: i for i, t in enumerate(MAIN)})).sort_values(["_o", "_s"])
    A("### 7.2 §4.2–§4.4 表中显示的校准样本与对照组名字")
    A("")
    if len(shown):
        A(f"共 {len(shown)} 格（校准样本 {int(shown.who.isin(pnl.HOLD_CAL).sum())}，对照组 {int(shown.who.isin(pnl.CTRL).sum())}），"
          f"均已在表中标 {FLIP}：")
        A("")
        flip_table(shown)
    else:
        A("没有方向相反的格。")
        A("")
    rest = int((fl.level == "名字").sum()) - len(fln) - len(shown)
    A(f"其余 {rest} 个方向相反的名字格属于报告未显示的策略（U-δ0.10/0.30、U-k、M-mom、M-μ2g15 等），见 `direction_checks.csv`。"
      "以上各格的全期结论由 2025–26 段决定；不能据全期数字推断 2025 年以前（或以后）的方向。")
    A("")
    A(f"### 7.3 方向记为“{stg.UNSTABLE}”的格")
    A("")
    ua = dirc[dirc.unstable.astype(bool) & (dirc.metric == "ann_excess")]
    uax = dirc[dirc.metric == "mean_x_pct"].set_index(["level", "strategy", "who"])
    A(f"{SIGN_RULE}；全期或剔除 2025–26 任一端记为“{stg.UNSTABLE}”的格不判相反（`direction_checks.csv` 的 verdict 列，"
      f"两个 metric 行结论相同）。共 {len(ua)} 格：合并组 {int((ua.level == '合并组').sum())} 格，"
      f"A 层名字 {int(((ua.level == '名字') & ua.who.isin(pnl.HOLD_A)).sum())} 格，其余名字 "
      f"{int(((ua.level == '名字') & ~ua.who.isin(pnl.HOLD_A)).sum())} 格。合并组与 A 层名字的格：")
    A("")
    ush = ua[(ua.level == "合并组") | ua.who.isin(pnl.HOLD_A)]
    if len(ush):
        A("| 层级 | 对象 | 策略 | 每笔 X̄ 全期 | 每笔 X̄ 剔除 2025–26 | 年化超额 全期 | 年化超额 剔除 2025–26 |")
        A("|---|---|---|---|---|---|---|")
        for r in ush.itertuples():
            xr = uax.loc[(r.level, r.strategy, r.who)]
            A(f"| {r.level} | {stg.GROUP_LABEL.get(r.who, r.who)} | {sname(r.strategy)} | "
              f"{pct(xr.full, 3)} | {pct(xr.ex2526, 3)} | {pct(r.full, 3)} | {pct(r.ex2526, 3)} |")
    else:
        A("无。")
    A("")

    # ---------------------------------------------------------------- 8 证据等级
    A("## 8. 决策卡的回测证据等级（§16 第 1 条，全期年化超额）")
    A("")
    A("| 名字 | " + " | ".join(sname(s) for s in ev.strategy.dropna().unique() if s) + " | 备注 |")
    A("|---|" + "---|" * (len([s for s in ev.strategy.dropna().unique() if s]) + 1))
    for tk, g in ev.groupby("ticker", sort=False):
        g = g.set_index("strategy")
        cols = [s for s in ev.strategy.dropna().unique() if s]
        note = g.note.dropna().iloc[0] if g.note.notna().any() else ""
        fl8 = g.flip_ex2526.fillna(False).astype(bool) if "flip_ex2526" in g else pd.Series(dtype=bool)
        du = g.dir_ex2526.fillna("") if "dir_ex2526" in g else pd.Series(dtype=object)
        A(f"| {tk} | " + " | ".join(str(g.grade.get(s, "无")) + (FLIP if bool(fl8.get(s, False)) else "")
                                    + (UMARK if du.get(s, "") == stg.UNSTABLE else "") for s in cols)
          + f" | {note} |")
    A("")
    evf = ev[ev.flip_ex2526.fillna(False).astype(bool)] if "flip_ex2526" in ev else ev.iloc[0:0]
    A(f"{FLIP} = 该格的全期年化超额与剔除 2025–26 方向相反（§13.0.1，明细见 §7 与 `evidence.csv` 的 "
      f"ann_full / ann_ex2526 / flip_ex2526 列），共 {len(evf)} 格"
      + ("：" + "；".join(f"{r.ticker} {sname(r.strategy)} {pct(r.ann_full)} → {pct(r.ann_ex2526)}" for r in evf.itertuples())
         if len(evf) else "") + "。这些格的全期证据由 2025–26 段决定。"
      + (f"{UMARK} = 方向记为“{stg.UNSTABLE}”：" + "；".join(
          f"{r.ticker} {sname(r.strategy)} {pct(r.ann_full)} → {pct(r.ann_ex2526)}"
          for r in ev[ev.dir_ex2526.fillna("").eq(stg.UNSTABLE)].itertuples()) + "。"
         if "dir_ex2526" in ev and ev.dir_ex2526.fillna("").eq(stg.UNSTABLE).any() else ""))
    A("")

    # ---------------------------------------------------------------- 9 覆盖
    A("## 9. 覆盖率（全期）")
    A("")
    cv = cov.pivot(index="ticker", columns="strategy", values="all")
    cols = [s["name"] for s in stg.STRATEGIES if s["name"] in cv.columns and "[F1]" not in s["name"]]
    A("| 名字 | " + " | ".join(sname(c) for c in cols) + " |")
    A("|---|" + "---|" * len(cols))
    for tk in pnl.NAMES:
        if tk in cv.index:
            A(f"| {tk} | " + " | ".join(pct(cv.loc[tk, c], 0, False) for c in cols) + " |")
    A("")
    A("模型策略的覆盖率按“有该模型可定价的候选”计（F1 与选定方法相同）；模型判定“不划算”的戳算覆盖但不交易。")
    A("")
    uf = u_funnel(stamps)
    if len(uf):
        A(f"无模型策略的漏斗（全部名字、质检通过且 t ≤ {stg.CUTOFF.date()} 的决策戳；每步之后仍有匹配合约的戳数，"
          "`stamps.parquet` 的 fu_* 列）：")
        A("")
        A(f"| 策略 | 决策戳 | DTE {pnl.DTE_MIN}–{pnl.DTE_MAX} 且 K ≥ S 后有匹配 | bid ≥ {pnl.MIN_BID} 后 | 价差 ≤ {pnl.MAX_SPREAD:.0%} 后 | 损失最多的一步 |")
        A("|---|---|---|---|---|---|")
        for r in uf.itertuples():
            A(f"| {sname(r.strategy)} | {r.n_stamps} | {r.n_otm} | {r.n_bid} | {r.n_spread} | {r.binding}（−{r.binding_loss}） |")
        A("")
        cv_u = cov[cov.strategy.isin(uf.strategy)]["all"].mean()
        cv_m = cov[cov.strategy.str.startswith("M-") & cov.strategy.str.endswith("[sel]")]["all"].mean()
        bind = uf.binding.value_counts()
        top = bind.index[0]
        A(f"各名字平均覆盖率：U-δ / U-k {pct(cv_u, 0, False)}，模型策略（{sel}）{pct(cv_m, 0, False)}。"
          + (f"无模型策略的覆盖率较低，{int(bind.iloc[0])} / {len(uf)} 个策略损失最多的一步是“{top}”"
             f"（{'、'.join(sname(x) for x in uf[uf.binding == top].strategy)}）。"
             if cv_u < cv_m else "无模型策略的覆盖率不低于模型策略。"))
        A("")

    # ---------------------------------------------------------------- 10 口径与偏离
    A("## 10. 口径选择与偏离（规格未写明或与字面不同之处）")
    A("")
    for d in deviations(qc, by):
        A(f"- {d}")
    A("")
    A("## 11. 文件")
    A("")
    for k, v in {**man_p["outputs"], **man_s["outputs"]}.items():
        A(f"- `{k}`（sha256 {v[:12]}…）")
    A("")
    A(f"面板 {man_p['counts']['panel_rows']} 行（已实现 {man_p['counts']['rows_realised']} 行，跨拆股 {man_p['counts']['rows_span_split']} 行），"
      f"链文件 {man_p['chain_files']['n']} 个（清单 `data/cc14/backtest/input_files.csv`，摘要 sha256 "
      f"{man_p['chain_files']['listing_digest_sha256'][:12]}…）；交易 {man_s['counts']['trades']} 笔（含全部相位）。")
    REPORT.write_text("\n".join(L) + "\n", encoding="utf-8")
    man = {"script": pnl.rel(Path(__file__)), "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "inputs_sha256": {pnl.rel(OUT / f): pnl.sha256(OUT / f) for f in
                             ["panel_qc.csv", "metrics_by_name.csv", "metrics_pooled.csv", "coverage.csv",
                              "direction_checks.csv", "wording_checks.csv", "evidence.csv", "split_events.csv",
                              "ghat.csv", "parity_dropped.csv", "rule_sensitivity.csv", "run_manifest_panel.json",
                              "run_manifest_strategies.json"]}
           | {pnl.rel(x): pnl.sha256(x) for x in [pnl.STAMPS, pnl.PANEL, pnl.OUT_DATA / "trades.parquet"]}
           | {pnl.rel(Path(common.CHAIN_PATHS[t])): pnl.sha256(Path(common.CHAIN_PATHS[t]))
              for t in ["ENTG", "FORM", "MXL", "HBM"] if Path(common.CHAIN_PATHS[t]).exists()},
           "outputs": {pnl.rel(REPORT): pnl.sha256(REPORT),
                       pnl.rel(OUT / "parity_desync_by_date.csv"): pnl.sha256(OUT / "parity_desync_by_date.csv")},
           "parameters": {"desync_dev": DESYNC_DEV, "wide_share": WIDE_SHARE, "wide_min_names": WIDE_MIN_NAMES,
                          "n_null": N_NULL, "seed": stg.SEED, "sign_eps": stg.SIGN_EPS}}
    (OUT / "run_manifest_report.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"写出 {pnl.rel(REPORT)}")


def deviations(qc: pd.DataFrame, by: pd.DataFrame) -> list[str]:
    """口径与偏离清单；涉及数据的措辞现场计算。by 以 (strategy, ticker, period) 为索引。"""
    q = qc.set_index("ticker")
    few = []
    for tk in pnl.HOLD_CAL:
        try:
            n = float(by.loc[("M-μ1[sel]", tk, "all"), "n_trades_per_offset"])
        except KeyError:
            continue
        if n < stg.TRADES_MIN:
            few.append(f"{tk} {n:.1f} 笔")
    pl = pd.read_csv(OUT / "metrics_pooled.csv")
    nb_max = pl.groupby("period").n_blocks.max()
    short = [k for k in stg.PERIOD_KEYS if k in nb_max.index and nb_max[k] < stg.BLOCKS_MIN]
    sub = {
        "<ENTG_EMPTY>": (f"ENTG 在 {str(q.loc['ENTG', 'first_stamp'])[:10]} 以前的 {int(q.loc['ENTG', 'n_empty'])} 个戳文件为空。"
                         if "ENTG" in q.index else ""),
        "<TSM_LAST>": str(q.loc["TSM", "last_decision"])[:7] if "TSM" in q.index else "—",
        "<FEW>": ("校准样本中 M-μ1[sel] 全期交易少于 30 笔/相位的有 " + "、".join(few) + "，名字等权会让少数交易主导合并值。"
                  if few else ""),
        "<SHORT>": ("，合并组的 " + "、".join(pnl.PERIOD_LABEL[k] for k in short) + " 因此不报 CI" if short else ""),
    }
    out = []
    for d in DEVIATIONS:
        for k, v in sub.items():
            d = d.replace(k, v)
        out.append(d)
    return out


DEVIATIONS = [
    "决策戳：每周第一个可用戳（非空、有收盘价、通过平价质检），按 §13.1“到期日之后的第一个可用戳”执行；上一轮只用周首戳"
    "（不合格则等下一周），差别见 §1.2 与 `rule_sensitivity.csv`。空文件不是戳。<ENTG_EMPTY>",
    "方向门槛：规格没有规定点估计多接近 0 时不判方向；本文取 |点估计| < 0.05%（占 S，年化超额同一门槛）记为“≈0（符号不稳定）”，"
    "用于 §13.0.1 方向核对与 §13.0.4 用语中的每个“< 0”判断。",
    "平价质检：对 3–60 天到期逐个求近平值（±10%）成对报价的 K + e^{rT}(C − P)，折现并加回股息现值得到 S_parity，取各到期中位数；"
    "没有成对报价的戳保留并标 parity_na（规格没有说无法质检时怎么办）。",
    "拆股 / 分拆：跨该日的交易不计 X，占用时间从年数中扣除，下一笔仍在到期之后（规格只说剔除并计数）。",
    "序列截止：决策戳 t ≤ 2026-09-25 − 52 天，使所有候选都已到期；年数终点 = max(min(截止日, 最后决策戳), 最后一笔到期日)。",
    "U-δ 的 δ 用 DoltHub 给的 delta；U-k 的到期选择与 U-δ 相同（DTE 最接近 35 天，等距取短），规格只对 U-δ 写了 35 天。",
    "M-maxE 的 μ 用 μ1_t（与 M-μ1 同一漂移，只换排序规则）；M-mom、M-μ2g15 也各跑选定 σ 与 F1 两套（v0.3 只对 M-μ1、M-maxE 要求两套）。",
    "X^dn 含 c_R1(S_e^dn)·1{S_e^dn > K}（§13.0.3 的公式省略了该项；为使 X − X^dn 只含漂移，两边口径一致）。",
    "ĝ 的区间 = 该分段内、该名字首个决策戳至最后决策戳 + 52 天（TSM 链只到 <TSM_LAST>，不延伸到没有交易的时段）；"
    "§14 的 ĝ 从 2018-01-01 起算，两处数值因此略有不同。",
    "股息金额按 t 日 close_raw/close 从拆股调整金额还原为实际金额（dividends.csv 是调整后金额，与 S、K 的未复权口径不同）。",
    "合并组主口径为交易 / 时间加权；名字等权只作敏感性。§13.3 只规定了共同季度抽样，没有规定权重。<FEW>",
    "块数 < 8 不报 CI（沿用 §14 的规则）<SHORT>；CSV 中块数不足的格 *_lo / *_hi 置空并写 ci_flag，"
    "证据等级不据此判“CI 不含 0”。",
    "合并组也按“覆盖率 < 60% 或交易 < 30 笔”标样本不足（规格只对单名写了该规则）：覆盖率 = 各名字覆盖周数之和 ÷ 日历周数之和，"
    "交易数为各名字相位平均笔数之和。",
    "覆盖率的分母 = [该名字首个决策戳, 截止日] 内有交易时段的 ISO 周；分子 = 该周决策戳上该策略的候选全集非空。",
    "每笔统计（中位数、胜率、被行权率、最差一笔）把 10 个相位的交易合在一起计算；最差一笔是所有相位中的最差值。",
]


if __name__ == "__main__":
    main()
