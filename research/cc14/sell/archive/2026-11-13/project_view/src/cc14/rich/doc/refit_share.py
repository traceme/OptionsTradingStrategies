"""重估判据：最近 WEEKS 个周首戳、DTE 25–52 的候选中，条件 (a) 的模型部分通过的张数（策略文档 §0.1 第 7 条）。

为什么不用“ŷ 上界 > 0”：每年第一个交易日截距、系数与 λ 全部重估；λ 在几乎平的交叉验证曲线上选定，λ 变小时系数变大，
特征盒上的 ŷ 上界可以转正而训练样本的加权平均（截距）没有上升；上界为正也不等于有真实候选通过。所以判据看真实候选。

条件 (a) 的模型部分按评分代码 src/cc14/rich/current.py 执行（门槛函数 top30_history、top30_threshold、frac_below 直接调用）：
- 模型：有本股期权历史（own_ok）的候选用本股模型，其余有预测的用借用同业模型（与 current.choose_model 同序）；
- 本股模型：预测 T1_bid > 0，且历史样本外预测不少于 HIST_MIN 个、位于本股前 TOP_SHARE；
- 借用同业模型：预测 T1_bid > 0（规则另要求价格路径 CI 下限 > 0，历史候选没有这一项，不在本脚本内）。
候选：样本外预测文件 data/cc14/rich/models/predictions.parquet 与面板 data/cc14/rich/panel.parquet 按
(ticker, t, expiry, strike) 对齐；取面板 week 列（ISO 年×100 + 周）最近 WEEKS 个不同值，DTE 在 current.SCORE_DTE 内。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/doc/refit_share.py
      用现有样本外预测（每行用 t 所在年的拟合，即 2026 年的行用 2026 年拟合）。
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/doc/refit_share.py --fit-year 2027
      重估之后：用 Y 年的拟合（data/cc14/rich/models/fit_<model>.json 中的 Y）对最近 WEEKS 周的候选重新打分。
      只取不在 Y 年训练集中的候选（model.train_mask：训练集只收重估前已到期、已实现的合约），被剔除的张数照印；
      否则重估前已到期的近期候选既在训练集里又被打分，判据会部分变成样本内。
只读，不写任何文件。策略文档的登记（build_doc.py 的 oos 类）调用本文件的 stat()，核对脚本独立重算。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from cc14.rich import current as cur  # noqa: E402

WEEKS = 13
PRED_F = "data/cc14/rich/models/predictions.parquet"
PANEL_F = "data/cc14/rich/panel.parquet"
A6_F = "data/cc14/rich/models/a6_selection.parquet"
CODE_F = "src/cc14/rich/current.py"
RULE_F = "src/cc14/rich/rule.py"
KEYS = ["ticker", "t", "expiry", "strike"]
STATS = ("n", "pos", "pass", "first", "last")

_CACHE: dict = {}


def _base():
    """评分代码的参照（与 current.load_refs 的 pred、a6 相同）与对齐后的全部预测行。"""
    if "base" not in _CACHE:
        pr = pd.read_parquet(ROOT / PRED_F, columns=KEYS + ["stamp", "yhat_bid_own", "yhat_bid_pooled", "own_ok", "pooled_ok"])
        pn = pd.read_parquet(ROOT / PANEL_F, columns=KEYS + ["dte", "otm_bin", "moneyness", "week"])
        pr = pr.merge(pn, on=KEYS, how="left", validate="one_to_one")
        if pr.dte.isna().any():
            raise SystemExit(f"{PRED_F} 有 {int(pr.dte.isna().sum())} 行在 {PANEL_F} 中找不到")
        refs = {"pred": pr, "a6": pd.read_parquet(ROOT / A6_F)}
        _CACHE["base"] = (pr, refs)
    return _CACHE["base"]


def recent(pr: pd.DataFrame, weeks: int = WEEKS) -> pd.DataFrame:
    wk = sorted(pr.week.dropna().unique())[-weeks:]
    lo, hi = cur.SCORE_DTE
    return pr[pr.week.isin(wk) & (pr.dte >= lo) & (pr.dte <= hi)].copy()


def _prepared(rows: pd.DataFrame) -> pd.DataFrame:
    """rows 对应的面板行（经 model.prepare 派生），顺序与 rows 无关。"""
    return cur.md.prepare(pd.read_parquet(ROOT / PANEL_F)).merge(rows[KEYS], on=KEYS, how="inner", validate="one_to_one")


def in_training(rows: pd.DataFrame, Y: int) -> pd.DataFrame:
    """rows 中属于 Y 年任一模型训练集（model.train_mask）的行的键；这些行不能再当样本外候选打分。"""
    md = cur.md
    df = _prepared(rows)
    m = md.train_mask(df, Y, "own") | md.train_mask(df, Y, "pooled")
    return df.loc[m, KEYS]


def drop_training(rows: pd.DataFrame, Y: int) -> tuple[pd.DataFrame, int]:
    """去掉属于 Y 年训练集的候选，返回 (剩下的行, 去掉的张数)。"""
    tr = in_training(rows, Y)
    k = rows.merge(tr.assign(_tr=True), on=KEYS, how="left", validate="one_to_one")["_tr"].fillna(False).astype(bool).to_numpy()
    return rows[~k].copy(), int(k.sum())


def refit_rows(rows: pd.DataFrame, Y: int) -> pd.DataFrame:
    """用 Y 年的拟合对 rows 重新打分（重估之后用）：特征取自面板，与 model.score 相同的写法，只是拟合年固定为 Y。
    rows 须已去掉 Y 年训练集中的行（drop_training）；否则报错，免得把样本内的行当样本外。"""
    md = cur.md
    df = _prepared(rows)
    n_tr = int((md.train_mask(df, Y, "own") | md.train_mask(df, Y, "pooled")).sum())
    if n_tr:
        raise ValueError(f"rows 中有 {n_tr} 张属于 {Y} 年训练集，先用 drop_training 去掉")
    fits = md.load_fits()
    out = df[KEYS].copy()
    for m in ("own", "pooled"):
        if Y not in fits[m]:
            raise SystemExit(f"fit_{m}.json 中没有 {Y} 年的拟合")
        ok = md.complete_mask(df, m).to_numpy()
        yhat = np.full(len(df), np.nan)
        if ok.any():
            yhat[ok] = md.predict(df[ok], fits[m][Y])
        out[f"yhat_bid_{m}"] = yhat - df.hs_vol.to_numpy(float)
    out["own_ok"] = np.isfinite(out.yhat_bid_own.to_numpy(float)) & df.own_history.astype(bool).to_numpy()
    out["pooled_ok"] = np.isfinite(out.yhat_bid_pooled.to_numpy(float))
    keep = rows.drop(columns=["yhat_bid_own", "yhat_bid_pooled", "own_ok", "pooled_ok"])
    return keep.merge(out, on=KEYS, how="left", validate="one_to_one")


def evaluate(rows: pd.DataFrame, refs: dict, shift: float = 0.0) -> pd.DataFrame:
    """逐行：所用模型、预测 T1_bid（shift 只加在被评的候选上，供测试）、是否 > 0、条件 (a) 模型部分是否通过。"""
    own = rows.own_ok.astype(bool).to_numpy()
    pool = rows.pooled_ok.astype(bool).to_numpy() & ~own
    model = np.where(own, "own", np.where(pool, "pooled", ""))
    pred = np.where(own, rows.yhat_bid_own.to_numpy(float), rows.yhat_bid_pooled.to_numpy(float)) + shift
    pred = np.where(model == "", np.nan, pred)
    pos = np.isfinite(pred) & (pred > 0)
    ok = pos.copy()
    for i in np.flatnonzero(pos & own):
        r = rows.iloc[i]
        hist, _ = cur.top30_history(refs, r.ticker, r.t, float(r.moneyness))
        tp = cur.top30_threshold(hist)
        fb = cur.frac_below(hist, pred[i])
        ok[i] = bool(tp["ok"] and np.isfinite(fb) and fb >= 1 - cur.TOP_SHARE - 1e-12)
    out = rows[KEYS + ["stamp", "week", "dte", "otm_bin"]].copy()
    out["model"], out["pred"], out["pos"], out["pass"] = model, pred, pos, ok
    return out


def stat(spec: dict):
    """登记用：spec = {weeks, model（own / pooled / all = 有预测的全部）, stat（n / pos / pass / first / last）, shift（可选，测试用）}。
    first/last 是窗口内全部候选（含没有预测的）的首末周首戳。"""
    ck = ("ev", int(spec["weeks"]), float(spec.get("shift", 0.0)))
    if ck not in _CACHE:
        pr, refs = _base()
        _CACHE[ck] = evaluate(recent(pr, ck[1]), refs, ck[2])
    ev = _CACHE[ck]
    if spec["stat"] in ("first", "last"):
        s = pd.to_datetime(ev.stamp)
        return str((s.min() if spec["stat"] == "first" else s.max()).date())
    sub = ev[ev.model != ""] if spec["model"] == "all" else ev[ev.model == spec["model"]]
    if spec["stat"] == "n":
        return int(len(sub))
    return int(sub[spec["stat"]].sum())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fit-year", type=int, default=None)
    ap.add_argument("--weeks", type=int, default=WEEKS)
    a = ap.parse_args(argv)
    pr, refs = _base()
    rows = recent(pr, a.weeks)
    if a.fit_year is not None:
        rows, n_drop = drop_training(rows, a.fit_year)
        print(f"去掉属于 {a.fit_year} 年训练集的候选 {n_drop} 张（重估前已到期），只对剩下的 {len(rows)} 张做样本外打分")
        if rows.empty:
            raise SystemExit("窗口内没有不在训练集中的候选；等重估后有新的周首戳再运行")
        rows = refit_rows(rows, a.fit_year)
    ev = evaluate(rows, refs)
    s = pd.to_datetime(ev.stamp)
    print(f"最近 {a.weeks} 个周首戳（{s.min().date()} 到 {s.max().date()}），DTE {cur.SCORE_DTE[0]}–{cur.SCORE_DTE[1]} 的候选 {len(ev)} 张；"
          f"拟合年：{'每行 t 所在年（现有样本外预测）' if a.fit_year is None else a.fit_year}")
    for m, lab in (("own", "本股模型（预测 T1_bid > 0 且位于本股前 " + f"{cur.TOP_SHARE:.0%}）"), ("pooled", "借用同业模型（预测 T1_bid > 0）")):
        g = ev[ev.model == m]
        share = f"{g['pass'].mean():.1%}" if len(g) else "无"
        print(f"  {lab}：通过 {int(g['pass'].sum())} / {len(g)}（{share}），预测 T1_bid > 0 的 {int(g.pos.sum())} 张")
    by = ev[ev.model != ""].groupby("ticker").agg(n=("pass", "size"), pos=("pos", "sum"), passed=("pass", "sum"))
    print(by.to_string())


if __name__ == "__main__":
    main()
