"""用户口径（2026-10-04）下 18 只的估值判定：现价相对合理价中点 ≥ +10% 偏贵，≤ −10% 偏便宜，其余合理。

用户决定（CLAUDE.md 登记表 2026-10-04）：口径由 ±15% 改为 ±10%；ENTG 按此偏贵；TSM 的 ADR 溢价不计入估值。

合理价中点
  ENTG、FORM：估值复核主口径（research/cc14/sell/recheck/recheck.csv 的 fair_mid：同业相对、分析师目标价、
              市场同口径 DCF、本股历史倍数四个家族合理价的中位数）。
  NBIS、CRWV：本期专项采用值（资本与融资现金流基准、营业利润倍数与融资桥主区间中点），不与通用家族平均。
  其余 14 只：方法复核的估计表（research/cc14/sell/recheck/method/fair_values.csv，只用 in_pool）按 method.FAMILY
              分到同一四个家族，家族内取合理价中位数，再取家族中位数。DCF 家族是 CAPM 口径（F2 β 截到 2.0、F3 yfinance β），
              市场同口径 DCF 只做了 ENTG、FORM 两只。
  报价口径的估计（TSM 的分析师目标价按 ADR 报价）按 估值口径现价 ÷ 报价口径现价 折到估值口径；
  判定用估值口径现价（TSM 为本地股折算价，不含 ADR 溢价）。
另给（对照，不参与判定）：不含 DCF 家族的三家族中位数；报价口径的偏离（TSM 含 ADR 溢价）；
偏贵名字按本口径的停卖价（现价 ÷ 中点 − 1 低于 10% 的最高一分，与 plan.py rc_stop_at 同式；用户 2026-10-04 决定所有卖出名字都用它）。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/user_band.py
输出：research/cc14/sell/user_band/user_band.csv、run_manifest.json。研究用途，不下单。
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell.recheck import method as M  # noqa: E402
from cc14.sell.recheck import synthesis as Y  # noqa: E402

S = ROOT / "research" / "cc14" / "sell"
OUT = S / "user_band"
BAND = 0.10                       # 用户 2026-10-04
VERDICT = {"over": "偏贵", "fair": "合理", "under": "偏便宜"}
FAM_EN = {"同业相对": "peer", "分析师目标价": "analyst", "绝对 DCF": "dcf", "本股历史倍数": "hist"}
INPUTS = {"fair_values": S / "recheck" / "method" / "fair_values.csv", "recheck": S / "recheck" / "recheck.csv",
          "composite": S / "valuation" / "composite.csv",
          "special": S / "special" / str(M.ASOF.date()) / "summary.csv"}


def verdict(over: float) -> str:
    return VERDICT["over"] if over >= BAND else (VERDICT["under"] if over <= -BAND else VERDICT["fair"])


def band_stop(mid: float) -> float:
    """现价 ÷ 中点 − 1 低于 BAND 的最高一分。"""
    return math.ceil(round(mid * (1 + BAND) * 100, 6)) / 100 - 0.01


def family_fairs(fv: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    f = fv[fv.in_pool.astype(bool)].dropna(subset=["fair"]).copy()
    pv = fv[fv.basis == "估值口径"].groupby("ticker").price_cmp.first()
    f["fair_val"] = f.fair * f.ticker.map(pv) / f.price_cmp          # 报价口径估计折到估值口径（只有 TSM 的两个目标价估计不同）
    f["family"] = f.estimator.map(M.FAMILY)
    if f.family.isna().any():
        raise ValueError(f"未归入家族的估计：{sorted(f[f.family.isna()].estimator.unique())}")
    return f.groupby(["ticker", "family"]).fair_val.median().unstack(), pv


def build() -> pd.DataFrame:
    if abs(Y.BAND - BAND) > 1e-12:
        raise ValueError(f"synthesis.BAND = {Y.BAND} 与本脚本 {BAND} 不一致")
    fv = pd.read_csv(INPUTS["fair_values"])
    rc = pd.read_csv(INPUTS["recheck"]).set_index("ticker")
    cmp_ = pd.read_csv(INPUTS["composite"]).set_index("ticker")
    special = pd.read_csv(INPUTS["special"]).set_index("ticker")
    if set(special.index) != {"NBIS", "CRWV"} or set(special["asof"]) != {str(M.ASOF.date())}:
        raise ValueError("缺本期 NBIS/CRWV 专项，不得静默恢复通用四家族")
    fam, pv = family_fairs(fv)
    rows = []
    for t in cmp_.index:
        p_val, p_quote = float(pv[t]), float(cmp_.loc[t, "price"])
        ff = {FAM_EN[k]: (float(fam.loc[t, k]) if k in fam.columns and pd.notna(fam.loc[t, k]) else np.nan) for k in M.FAMILIES}
        if t in special.index:
            r = special.loc[t]
            if abs(float(r.price) - p_quote) > .001:
                raise ValueError(f"{t}：专项价格与本期收盘不同")
            mid, src, dcf_basis = float(r.fair_mid), str(r.source), str(r.method)
            # dcf 槽保存专项主值以兼容逐价停卖计算；source/method 明示并非四家族平均。
            ff = {k: np.nan for k in ff}
            ff["dcf"] = mid
        elif t in rc.index:
            r = rc.loc[t]
            ff["dcf"] = float(r.fam_mktdcf_fair)
            mid, src, dcf_basis = float(r.fair_mid), "估值复核主口径", "市场同口径 DCF"
            ff.update(peer=float(r.fam_peer_fair), analyst=float(r.fam_analyst_fair), hist=float(r.fam_hist_fair))
            if abs(float(np.median([ff[k] for k in ("peer", "analyst", "dcf", "hist")])) - mid) > 1e-6 * mid:
                raise ValueError(f"{t}：recheck.csv 的 fair_mid 不是四个家族的中位数")
        else:
            vals = [v for v in ff.values() if np.isfinite(v)]
            mid, src, dcf_basis = float(np.median(vals)), "方法复核四家族", "CAPM DCF"
        three = [ff[k] for k in ("peer", "analyst", "hist") if np.isfinite(ff[k])]
        over = p_val / mid - 1
        v = verdict(over)
        rows.append({"ticker": t, "price_val": p_val, "price_quote": p_quote, "adr_prem": p_quote / p_val - 1,
                     **{f"fam_{k}_fair": ff[k] for k in ("peer", "analyst", "dcf", "hist")},
                     "n_fam": int(sum(np.isfinite(x) for x in ff.values())), "fair_mid": mid, "over": over, "verdict": v,
                     "band": BAND, "source": src, "dcf_basis": dcf_basis, "special": t in special.index,
                     "source_report": str(special.loc[t, "source_report"]) if t in special.index else "",
                     "fair_low_special": float(special.loc[t, "fair_low"]) if t in special.index else np.nan,
                     "fair_high_special": float(special.loc[t, "fair_high"]) if t in special.index else np.nan,
                     "over_quote": p_quote / mid - 1, "verdict_quote": verdict(p_quote / mid - 1),
                     "fair_mid_3fam": float(np.median(three)) if three else np.nan,
                     "over_3fam": p_val / float(np.median(three)) - 1 if three else np.nan,
                     "verdict_3fam": verdict(p_val / float(np.median(three)) - 1) if three else "",
                     "band_stop_px": band_stop(mid) if v == VERDICT["over"] else np.nan,   # 2026-10-04：所有偏贵名字的停卖价都按本口径
                     "spec_verdict": cmp_.loc[t, "verdict"], "user_0928": cmp_.loc[t, "user_0928"]})
    D = pd.DataFrame(rows).sort_values("over", ascending=False).reset_index(drop=True)
    return D


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    D = build()
    D.to_csv(OUT / "user_band.csv", index=False)
    man = {"script": "src/cc14/sell/user_band.py", "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "band": BAND, "decision": "CLAUDE.md 登记表 2026-10-04：±10%；ENTG 偏贵；TSM 不计 ADR 溢价",
           "inputs": {k: {"path": str(p.relative_to(ROOT)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for k, p in INPUTS.items()},
           "outputs": ["research/cc14/sell/user_band/user_band.csv"]}
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in D.itertuples():
        print(f"{r.ticker:5} {r.verdict:3} {r.over:+.1%}  中点 {r.fair_mid:,.2f}  {r.source}" + (f"  停止价 {r.band_stop_px:.2f}" if pd.notna(r.band_stop_px) else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
