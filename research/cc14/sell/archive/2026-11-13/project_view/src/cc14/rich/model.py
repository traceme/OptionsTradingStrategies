"""cc14-rich A3：样本外打分（规格 research/cc14/rich/SPEC.md v0.3 §4 A3；评审 R1、R2、PR3、PR4）。

两个模型，都是按名字等权、vega 加权的岭回归，每个打分年 Y ∈ {2021, …, 2026} 在 Y 年第一个交易日重估：
  own     本股模型：H1–H5 的名字内时点一致分位（G3、G4、G2 = G1 分位、G6）+ H4（跨财报 × 事件波动比）
          + DTE、K/S − 1、月度/周度。只给"有本股期权历史"（panel.own_history）且特征齐全的行打分。
  pooled  合并模型（借用同业模型）：与尺度无关的原值 G3、G4、G6、H4 + DTE、K/S − 1、月度/周度，
          全部 21 只（不含只列出的 MRVL）训练，给所有特征齐全的行打分。

目标 y = T1_mid /(vega_S·S_t)（波动率点），按训练集 1%/99% 分位缩尾；权重 = vega_S × 名字等权因子
（训练集内每个名字的权重之和相同）。训练行：t < Y 年初、到期 e ≤ Y 年前最后一个交易日、已实现。
λ：训练集内逐年留一交叉验证（留出年的持有窗口与拟合行重叠者从拟合中剔除），网格 10^{−3…3} 共 13 点，
训练年数 < 2 时 λ = 1。预测 T1_bid（波动率点）= ŷ − (m − b)·e^{r·T_e}/(S_t·vega_S)。

评估（已实现的打分行）：季度格内 Spearman（格 = 虚值档 × 期限档）的时间序列均值与季度块自助 CI；
OOS R² = 1 − Σw(y − ŷ)²/Σw(y − ȳ_train)²；格内预测五分组（打分年 × 格）的 T1_vol（mid、bid）与 T3。
范围：合并、持仓组、对照组（进检验族），另报 §2（R7）的“持仓组去掉 INTC”“仅 FORM ENTG”（探索，in_family = False）。
Spearman 行另给 B_HIGH 次自助的 p_le0_hiB，供 rule.py 的 Holm 判定（B = 2000 的 p 在 Holm 阈值附近分辨率不够）。

输出
  data/cc14/rich/models/coef_<model>.csv、fit_<model>.json、predictions.parquet
  research/cc14/rich/model/a3_train.csv、a3_spearman.csv、a3_spearman_quarterly.csv、a3_r2.csv、
  a3_quintiles.csv、a3_quintile_diff.csv、run_manifest_model.json
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common  # noqa: E402
from cc14.backtest import panel as bp  # noqa: E402
from cc14.rich import panel as rp  # noqa: E402

PANEL = rp.PANEL
CHAINDAY = rp.CHAINDAY
OUT_DATA = common.DATA / "cc14" / "rich" / "models"
OUT = ROOT / "research" / "cc14" / "rich" / "model"
PRED = OUT_DATA / "predictions.parquet"

YEARS = list(range(2021, 2027))
LAMBDAS = [float(10.0 ** k) for k in np.arange(-3, 3.01, 0.5)]   # 10^{−3…3}，13 点
LAMBDA_FEW_YEARS = 1.0
MIN_CV_YEARS = 2
WINSOR = (0.01, 0.99)
FEAT_CLIP = (0.01, 0.99)          # 合并模型原值特征在训练集 1%/99% 分位截断（G4 有极端值）
B = 2000
SEED = 20260929
B_HIGH = 100_000                  # Holm 判定：全族原始 p 以 B_HIGH 次自助重算（B = 2000 分辨率 1/2000，Holm 阈值附近不够）
SEED_HIGH = SEED + 500            # 与主种子不重叠（与 study.py 的 SEED_HIGH 同法）
MIN_BLOCKS = 8
MIN_CELL_N = 10                   # 季度格内 Spearman 的最少张数
N_Q = 5
FEE = common.FEE

HOLD = [t for t in rp.HOLD]
CTRL = [t for t in rp.CTRL]
POOL21 = HOLD + CTRL              # 合并统计不含只列出的 MRVL（与面板一致）
MAIN_SCOPES = {"合并": POOL21, "持仓组": HOLD, "对照组": CTRL}
# §2（R7）：持仓组约 94% 的候选来自 MU INTC WDC LITE，另报两个版本；只作探索，不进检验族（与 study.py SCOPES 同定义）
SUB_SCOPES = {"持仓组去掉 INTC": [t for t in HOLD if t != "INTC"], "仅 FORM ENTG": ["FORM", "ENTG"]}
R7_SCOPES = ["仅 FORM ENTG"]      # 成员中有名字全期不同（名字, 到期）< MIN_NE_NAME 时只列数字，不下结论
MIN_NE_NAME = rp.MIN_NAME_EXPIRY  # 60
THIN_CELL_EXP = 10                # T3 稳健性：格内不同到期 < 10 的名字记“薄名字”（与 study.MIN_NE_CELL 相同，测试核对）
Z_MC = 2.0                        # Holm p 的蒙特卡罗区间：原始 p 的精确二项区间，置信度 1 − 2Φ(−Z_MC)（与 study.Z_MC 相同）
SCOPES = {**MAIN_SCOPES, **SUB_SCOPES}

PCT_REQ = ["G3_pct", "G4_pct", "G1_pct", "G6_pct"]
RAW_REQ = ["G3", "G4", "G6"]
MODELS = {
    "own": {"label": "本股模型", "features": ["G3_pct", "G4_pct", "G1_pct", "H4_cross", "H4_evr", "G6_pct",
                                          "dte", "moneyness", "monthly"],
            "require": PCT_REQ, "clip": [], "train_names": POOL21},
    "pooled": {"label": "合并模型（借用同业模型）", "features": ["G3", "G4", "G6", "H4_cross", "H4_evr",
                                                      "dte", "moneyness", "monthly"],
               "require": RAW_REQ, "clip": ["G3", "G4", "G6", "H4_evr"], "train_names": POOL21},
}
# 前视敏感性（审阅 R-LA）：H1 的 G3 经 G1_ex、H2 的 G4 经 cross_J/n_ex、H4 的事件波动比 G7_evratio 用实际公布日。
# 去掉这些特征重估（训练行条件不变，只减特征），与原模型在同一批行上比较。
LOOKAHEAD_FEATURES = {"G3_pct": "H1 G3（G1_ex 用实际公布日剔除事件方差）", "G4_pct": "H2 G4（cross_J、n_ex 用实际公布日）",
                      "H4_evr": "H4 事件波动比 G7_evratio（实际公布日）",
                      "G3": "G3 原值（G1_ex，实际公布日）", "G4": "G4 原值（cross_J、n_ex，实际公布日）"}
SENS_MODELS = {
    f"{m}_nola": {"label": f"{s['label']} · 去掉前视特征", "base": m,
                  "features": [c for c in s["features"] if c not in LOOKAHEAD_FEATURES],
                  "require": s["require"], "clip": [c for c in s["clip"] if c not in LOOKAHEAD_FEATURES],
                  "train_names": s["train_names"]}
    for m, s in MODELS.items()}
ALL_MODELS = {**MODELS, **SENS_MODELS}
FEATURE_LABEL = {"G3_pct": "H1 G3 分位（IV/σ_P）", "G4_pct": "H2 G4 分位（模型溢价）", "G1_pct": "H3 G2 = G1 分位（IV 水平）",
                 "H4_cross": "H4 跨财报（时点一致，含不确定）", "H4_evr": "H4 跨财报 × 事件波动比",
                 "G6_pct": "H5 G6 分位（call 偏度）", "G3": "G3 原值", "G4": "G4 原值（波动率点）", "G6": "G6 原值",
                 "dte": "DTE", "moneyness": "K/S − 1", "monthly": "月度合约"}


# ================================================================== 通用
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p) -> str:
    p = Path(p).resolve()
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def year_start(Y: int) -> pd.Timestamp:
    return pd.Timestamp(f"{Y}-01-01")


def last_session_before(Y: int) -> pd.Timestamp:
    """Y 年前最后一个交易日。"""
    return bp.last_session_le(year_start(Y) - pd.Timedelta(days=1))


def first_session(Y: int) -> pd.Timestamp:
    s = common.sessions()
    return s[s.searchsorted(year_start(Y))]


def quarter_label(t) -> pd.Series:
    t = pd.to_datetime(pd.Series(t))
    return t.dt.year.astype(str) + "Q" + t.dt.quarter.astype(str)


def load_panel(path: Path = PANEL) -> pd.DataFrame:
    df = pd.read_parquet(path)
    return prepare(df)


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """派生列：y、H4、单元格、季度、T_e0（决策时可知的计息年期）、半价差折算。"""
    df = df.copy()
    df["y"] = df["T1_mid_vol"]
    df["y_bid"] = df["T1_bid_vol"]
    df["H4_cross"] = df["G7_cross_eff_asof"].astype(float)
    df["evr_raw"] = df["G7_evratio"].astype(float)
    df["monthly"] = df["monthly"].astype(float)
    df["dte"] = df["dte"].astype(float)
    df["cell"] = df["otm_bin"].astype(str) + "|" + df["dte_bin"].astype(str)
    df["quarter"] = quarter_label(df["t"]).values
    df["T_e0"] = (pd.to_datetime(df["e_session"]) - pd.to_datetime(df["t"])).dt.days / 365.0
    df["hs_vol"] = (df["mid"] - df["bid"]) * np.exp(df["r"] * df["T_e0"]) / (df["S"] * df["vega_S"])
    df["dte_years"] = df["dte"] / 365.0
    return df


# ================================================================== 训练集与设计矩阵
def train_mask(df: pd.DataFrame, Y: int, model: str) -> pd.Series:
    """训练行：t < Y 年初、到期 e 与 e_session 都 ≤ Y 年前最后一个交易日、已实现、特征与目标齐全、属训练名字。"""
    spec = ALL_MODELS[model]
    last = last_session_before(Y)
    m = (df.t < year_start(Y)) & (pd.to_datetime(df.expiry) <= last) & (pd.to_datetime(df.e_session) <= last)
    m &= df.realised.astype(bool) & df.y.notna() & df.ticker.isin(spec["train_names"])
    m &= complete_mask(df, model)
    return m


def excluded_unexpired_mask(df: pd.DataFrame, Y: int, model: str) -> pd.Series:
    """t < Y 年初、特征齐全、属训练名字，但到期晚于 Y 年前最后一个交易日而不进训练的行（R2 的"未到期"排除）。"""
    spec = ALL_MODELS[model]
    last = last_session_before(Y)
    m = (df.t < year_start(Y)) & ((pd.to_datetime(df.expiry) > last) | (pd.to_datetime(df.e_session) > last))
    return m & df.ticker.isin(spec["train_names"]) & complete_mask(df, model)


def complete_mask(df: pd.DataFrame, model: str) -> pd.Series:
    spec = ALL_MODELS[model]
    m = pd.Series(True, index=df.index)
    for c in spec["require"] + ["dte", "moneyness", "monthly", "H4_cross", "vega_S"]:
        m &= df[c].notna()
    return m


def name_weights(df: pd.DataFrame) -> np.ndarray:
    """权重 = vega_S × 名字等权因子：每个名字在 df 内的权重之和为 1。"""
    tot = df.groupby("ticker").vega_S.transform("sum")
    return (df.vega_S / tot).to_numpy(float)


def fit_prep(train: pd.DataFrame, model: str) -> dict:
    """只用训练集：事件波动比的缺值填补值、原值截断界、y 缩尾界、标准化均值与标准差。"""
    spec = ALL_MODELS[model]
    cross = train.H4_cross > 0.5
    evr_fill = float(np.nanmedian(train.loc[cross, "evr_raw"])) if cross.any() else 1.0
    if not np.isfinite(evr_fill):
        evr_fill = 1.0
    prep = {"model": model, "evr_fill": evr_fill, "clip": {}, "mean": {}, "std": {},
            "y_lo": float(train.y.quantile(WINSOR[0])), "y_hi": float(train.y.quantile(WINSOR[1]))}
    X = raw_features(train, prep, clip=False)
    for c in spec["clip"]:
        prep["clip"][c] = [float(X[c].quantile(FEAT_CLIP[0])), float(X[c].quantile(FEAT_CLIP[1]))]
    X = raw_features(train, prep, clip=True)
    for c in spec["features"]:
        mu, sd = float(X[c].mean()), float(X[c].std(ddof=0))
        prep["mean"][c] = mu
        prep["std"][c] = sd if sd > 1e-12 else 1.0
    return prep


def raw_features(df: pd.DataFrame, prep: dict, clip: bool = True) -> pd.DataFrame:
    spec = ALL_MODELS[prep["model"]]
    X = pd.DataFrame(index=df.index)
    evr = df.evr_raw.where(df.evr_raw.notna(), prep["evr_fill"])
    for c in spec["features"]:
        if c == "H4_evr":
            X[c] = df.H4_cross * evr
        else:
            X[c] = df[c].astype(float)
    if clip:
        for c, (lo, hi) in prep["clip"].items():
            X[c] = X[c].clip(lo, hi)
    return X


def design(df: pd.DataFrame, prep: dict) -> np.ndarray:
    spec = ALL_MODELS[prep["model"]]
    X = raw_features(df, prep, clip=True)
    return np.column_stack([(X[c].to_numpy(float) - prep["mean"][c]) / prep["std"][c] for c in spec["features"]])


def ridge(X: np.ndarray, y: np.ndarray, w: np.ndarray, lam: float) -> tuple[float, np.ndarray]:
    """min Σ w̃(y − a − Xb)² + λ‖b‖²，w̃ = w/Σw；截距不罚。"""
    wn = w / w.sum()
    xm = wn @ X
    ym = float(wn @ y)
    Xc = X - xm
    yc = y - ym
    A = Xc.T @ (Xc * wn[:, None]) + lam * np.eye(X.shape[1])
    b = np.linalg.solve(A, Xc.T @ (wn * yc))
    return ym - float(xm @ b), b


def fit_on(train: pd.DataFrame, model: str, lam: float, w: np.ndarray | None = None) -> dict:
    prep = fit_prep(train, model)
    X = design(train, prep)
    y = train.y.clip(prep["y_lo"], prep["y_hi"]).to_numpy(float)
    w = name_weights(train) if w is None else w
    a, b = ridge(X, y, w, lam)
    ybar = float((w * y).sum() / w.sum())
    return {"prep": prep, "intercept": a, "coef": b.tolist(), "lambda": lam, "ybar_train_w": ybar}


def predict(df: pd.DataFrame, fit: dict) -> np.ndarray:
    X = design(df, fit["prep"])
    return fit["intercept"] + X @ np.asarray(fit["coef"])


def cv_lambda(train: pd.DataFrame, model: str) -> tuple[float, dict, int]:
    """逐年留一；留出年的 [min t, max e_session] 与拟合行 (t, e_session] 重叠者不进拟合。"""
    years = sorted(train.t.dt.year.unique())
    if len(years) < MIN_CV_YEARS:
        return LAMBDA_FEW_YEARS, {}, len(years)
    w_all = pd.Series(name_weights(train), index=train.index)
    sse = {lam: 0.0 for lam in LAMBDAS}
    for y0 in years:
        ho = train[train.t.dt.year == y0]
        lo, hi = ho.t.min(), pd.to_datetime(ho.e_session).max()
        fitrows = train[(train.t.dt.year != y0)]
        overlap = (pd.to_datetime(fitrows.e_session) >= lo) & (fitrows.t <= hi)
        fitrows = fitrows[~overlap]
        if len(fitrows) < 50 or fitrows.ticker.nunique() < 1:
            continue
        prep = fit_prep(fitrows, model)
        Xf = design(fitrows, prep)
        yf = fitrows.y.clip(prep["y_lo"], prep["y_hi"]).to_numpy(float)
        wf = w_all.loc[fitrows.index].to_numpy(float)
        Xh = design(ho, prep)
        yh = ho.y.clip(prep["y_lo"], prep["y_hi"]).to_numpy(float)
        wh = w_all.loc[ho.index].to_numpy(float)
        for lam in LAMBDAS:
            a, b = ridge(Xf, yf, wf, lam)
            sse[lam] += float((wh * (yh - a - Xh @ b) ** 2).sum())
    best = min(LAMBDAS, key=lambda l: (sse[l], -l))
    return best, {f"{k:g}": v for k, v in sse.items()}, len(years)


def fit_year(df: pd.DataFrame, Y: int, model: str) -> dict:
    m = train_mask(df, Y, model)
    train = df[m]
    lam, curve, nyears = cv_lambda(train, model)
    fit = fit_on(train, model, lam)
    fit.update({"Y": Y, "refit_date": str(first_session(Y).date()), "last_train_expiry": str(last_session_before(Y).date()),
                "n_train": int(m.sum()), "n_train_names": int(train.ticker.nunique()), "n_train_years": nyears,
                "train_years": sorted(int(x) for x in train.t.dt.year.unique()),
                "n_excluded_unexpired": int(excluded_unexpired_mask(df, Y, model).sum()),
                "cv_sse": curve, "features": ALL_MODELS[model]["features"],
                "max_train_expiry": str(pd.to_datetime(train.expiry).max().date()) if len(train) else "",
                "max_train_t": str(train.t.max().date()) if len(train) else ""})
    return fit


def fit_all(df: pd.DataFrame, model: str, years=YEARS) -> dict[int, dict]:
    return {Y: fit_year(df, Y, model) for Y in years}


def score(df: pd.DataFrame, fits: dict[str, dict[int, dict]]) -> pd.DataFrame:
    """每行用 t 所在年的拟合打分；2019–2020 的行不打分。"""
    out = df[["ticker", "stamp", "t", "expiry", "strike"]].copy()
    for model, fy in fits.items():
        yhat = np.full(len(df), np.nan)
        ok = complete_mask(df, model).to_numpy()
        for Y, fit in fy.items():
            m = ((df.t.dt.year == Y).to_numpy()) & ok
            if m.any():
                yhat[m] = predict(df[m], fit)
        out[f"yhat_{model}"] = yhat
        out[f"yhat_bid_{model}"] = yhat - df.hs_vol.to_numpy(float)
        yr = df.t.dt.year
        lo = yr.map({Y: f["prep"]["y_lo"] for Y, f in fy.items()})
        hi = yr.map({Y: f["prep"]["y_hi"] for Y, f in fy.items()})
        out[f"yw_{model}"] = df.y.clip(lo, hi)
        out[f"ybar_{model}"] = yr.map({Y: f["ybar_train_w"] for Y, f in fy.items()})
    out["own_ok"] = out.yhat_own.notna() & df.own_history.astype(bool)
    out["pooled_ok"] = out.yhat_pooled.notna()
    return out


# ================================================================== 自助法（日历季度整块）
class QBoot:
    """季度整块自助：同一批抽样对全部名字、全部组一起使用。"""

    def __init__(self, quarters, B: int = B, seed: int = SEED):
        self.q = sorted(set(quarters))
        self.qi = {q: i for i, q in enumerate(self.q)}
        rng = np.random.default_rng(seed)
        Q = len(self.q)
        idx = rng.integers(0, Q, size=(B, Q)) if Q else np.zeros((B, 0), int)
        self.C = np.zeros((B, Q))
        for q in range(Q):                      # 与逐行 bincount 相同，按列计数（B_HIGH 时快得多）
            self.C[:, q] = (idx == q).sum(1)
        self.n_blocks = Q

    def sums(self, df: pd.DataFrame, num: str, den: str, names: list[str]):
        """返回 (点估计 num[N], den[N], 自助 num[B,N], den[B,N])。"""
        Q, N = len(self.q), len(names)
        NUM = np.zeros((Q, N))
        DEN = np.zeros((Q, N))
        if len(df):
            g = df.groupby(["quarter", "ticker"]).agg(n=(num, "sum"), d=(den, "sum")).reset_index()
            ni = {t: i for i, t in enumerate(names)}
            g = g[g.ticker.isin(ni) & g.quarter.isin(self.qi)]
            qi = g.quarter.map(self.qi).to_numpy(int)
            ti = g.ticker.map(ni).to_numpy(int)
            np.add.at(NUM, (qi, ti), g.n.to_numpy(float))
            np.add.at(DEN, (qi, ti), g.d.to_numpy(float))
        return NUM.sum(0), DEN.sum(0), self.C @ NUM, self.C @ DEN


def _ratio(num, den):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)


def _nanmean(a, axis=-1):
    with np.errstate(invalid="ignore"):
        cnt = np.sum(np.isfinite(a), axis=axis)
        s = np.nansum(a, axis=axis)
        return np.where(cnt > 0, s / np.maximum(cnt, 1), np.nan)


def summarize(point: float, reps: np.ndarray, n_blocks: int) -> dict:
    reps = reps[np.isfinite(reps)]
    ok = n_blocks >= MIN_BLOCKS and len(reps) > 0
    return {"est": float(point) if np.isfinite(point) else np.nan,
            "ci_lo": float(np.percentile(reps, 2.5)) if ok else np.nan,
            "ci_hi": float(np.percentile(reps, 97.5)) if ok else np.nan,
            "p_le0": float(np.mean(reps <= 0)) if ok else np.nan, "n_blocks": int(n_blocks)}


def ew_ratio(boot: QBoot, df: pd.DataFrame, num: str, den: str, names: list[str]) -> dict:
    """名字等权比值：每名 Σnum/Σden，再对有值的名字取算术平均。"""
    pn, pd_, bn, bd = boot.sums(df, num, den, names)
    point = _nanmean(_ratio(pn, pd_))
    reps = _nanmean(_ratio(bn, bd), axis=1)
    return summarize(point, reps, n_blocks_of(df, boot))


def ew_ratio_diff(boot: QBoot, a: pd.DataFrame, b: pd.DataFrame, num: str, den: str, names: list[str]) -> dict:
    """配对名字差：每名 (a 的比值 − b 的比值)，对两边都有值的名字取平均。"""
    pa, qa, ba, ca = boot.sums(a, num, den, names)
    pb, qb, bb, cb = boot.sums(b, num, den, names)
    point = _nanmean(_ratio(pa, qa) - _ratio(pb, qb))
    reps = _nanmean(_ratio(ba, ca) - _ratio(bb, cb), axis=1)
    return summarize(point, reps, pair_blocks(a, b))


def n_blocks_of(df: pd.DataFrame, boot: QBoot | None = None) -> int:
    return int(df.quarter.nunique()) if len(df) else 0


def pair_blocks(a: pd.DataFrame, b: pd.DataFrame) -> int:
    """两组之差的有效季度块数 = 两组各自季度数的较小者。

    差的不确定性主要来自季度少的一组；用并集会让只落在少数季度的一组借到另一组的季度数，
    绕过“少于 MIN_BLOCKS 个季度块不报 CI”的规则（SPEC §4 推断）。"""
    return min(n_blocks_of(a), n_blocks_of(b))


def boot_mean_series(vals: np.ndarray, B_: int = B, seed: int = SEED) -> dict:
    """季度序列均值的自助 CI（每季度一个块）。"""
    v = np.asarray(vals, float)
    v = v[np.isfinite(v)]
    n = len(v)
    if n == 0:
        return {"est": np.nan, "ci_lo": np.nan, "ci_hi": np.nan, "p_le0": np.nan, "n_blocks": 0}
    rng = np.random.default_rng(seed)
    reps = v[rng.integers(0, n, size=(B_, n))].mean(1)
    return summarize(v.mean(), reps, n)


# ================================================================== 评估
def spearman_quarterly(ev: pd.DataFrame, pred: str, target: str) -> pd.DataFrame:
    """每个（季度, 格）内 Spearman，季度值 = 各格等权平均。"""
    rows = []
    for (q, c), g in ev.groupby(["quarter", "cell"]):
        if len(g) < MIN_CELL_N or g[pred].nunique() < 2 or g[target].nunique() < 2:
            continue
        rho = spearmanr(g[pred], g[target]).statistic
        rows.append({"quarter": q, "cell": c, "n": len(g), "rho": float(rho)})
    cells = pd.DataFrame(rows, columns=["quarter", "cell", "n", "rho"])
    if cells.empty:
        return pd.DataFrame(columns=["quarter", "rho", "n_cells", "n_rows"])
    return cells.groupby("quarter").agg(rho=("rho", "mean"), n_cells=("rho", "size"), n_rows=("n", "sum")).reset_index()


def bid_baselines(ev: pd.DataFrame, s_bid: pd.DataFrame, model: str) -> dict:
    """bid 目标的秩相关有机械成分：ŷ_bid = ŷ − hs、y_bid = y − hs 共用 −hs。报两条基准（同样本、同方法）：
    只用 −hs 作预测（hs 基准）；ŷ（mid 预测）对 y_bid。另报 Spearman(ŷ − hs, y_bid) − hs 基准的逐季度差的均值与 CI。"""
    base = spearman_quarterly(ev, "neg_hs", "y_bid")
    ym = spearman_quarterly(ev, f"yhat_{model}", "y_bid")
    bb, bm = boot_mean_series(base.rho.to_numpy()), boot_mean_series(ym.rho.to_numpy())
    j = s_bid[["quarter", "rho"]].merge(base[["quarter", "rho"]], on="quarter", suffixes=("", "_b"))
    bd = boot_mean_series((j.rho - j.rho_b).to_numpy())
    return {"rho_hs_base": bb["est"], "hs_base_ci_lo": bb["ci_lo"], "hs_base_ci_hi": bb["ci_hi"],
            "rho_minus_hs_base": bd["est"], "minus_base_ci_lo": bd["ci_lo"], "minus_base_ci_hi": bd["ci_hi"],
            "minus_base_p_le0": bd["p_le0"],
            "rho_yhat_mid_vs_ybid": bm["est"], "yhat_mid_ci_lo": bm["ci_lo"], "yhat_mid_ci_hi": bm["ci_hi"]}


def oos_r2(ev: pd.DataFrame, model: str) -> dict:
    """OOS R²（缩尾后的 y，权重 = vega_S × 名字等权因子，因子在评估集内计算）。"""
    if ev.empty:
        return {"r2": np.nan, "n": 0}
    w = name_weights(ev)
    y = ev[f"yw_{model}"].to_numpy(float)
    yh = ev[f"yhat_{model}"].to_numpy(float)
    yb = ev[f"ybar_{model}"].to_numpy(float)
    num = float((w * (y - yh) ** 2).sum())
    den = float((w * (y - yb) ** 2).sum())
    yr = ev.y.to_numpy(float)
    num_r = float((w * (yr - yh) ** 2).sum())
    den_r = float((w * (yr - yb) ** 2).sum())
    return {"r2": 1 - num / den if den > 0 else np.nan, "r2_raw_y": 1 - num_r / den_r if den_r > 0 else np.nan,
            "n": int(len(ev))}


def quintiles(ev: pd.DataFrame, pred: str) -> pd.Series:
    """格内五分组：在（打分年 × 格）内按预测排序分 1–5。"""
    def f(s):
        if len(s) < N_Q:
            return pd.Series(np.nan, index=s.index)
        return np.floor((s.rank(method="first") - 1) * N_Q / len(s)) + 1
    return ev.groupby([ev.t.dt.year, "cell"])[pred].transform(f)


def add_eval_cols(ev: pd.DataFrame) -> pd.DataFrame:
    ev = ev.copy()
    ev["num_mid"] = ev.T1_mid / ev.S
    ev["num_bid"] = ev.T1_bid / ev.S
    ev["one"] = 1.0
    return ev


def eval_rows(df: pd.DataFrame, sc: pd.DataFrame, model: str, subset: str) -> pd.DataFrame:
    x = pd.concat([df, sc.drop(columns=["ticker", "stamp", "t", "expiry", "strike"])], axis=1)
    m = x.realised.astype(bool) & x[f"yhat_{model}"].notna() & x.t.dt.year.isin(YEARS) & x.ticker.isin(POOL21)
    if model == "own":
        m &= x.own_ok
    if subset == "无本股历史":
        m &= ~x.own_ok
    return add_eval_cols(x[m])


def evaluate(df: pd.DataFrame, sc: pd.DataFrame) -> dict[str, pd.DataFrame]:
    sp_rows, spq_rows, r2_rows, qrows, drows = [], [], [], [], []
    for model in MODELS:
        subsets = ["全部"] + (["无本股历史"] if model == "pooled" else [])
        for subset in subsets:
            ev_all = eval_rows(df, sc, model, subset)
            for scope, names in SCOPES.items():
                ev = ev_all[ev_all.ticker.isin(names)]
                ev = ev.assign(neg_hs=-ev.hs_vol)
                for tgt, pred, lab in [("y", f"yhat_{model}", "mid"), ("y_bid", f"yhat_bid_{model}", "bid")]:
                    s = spearman_quarterly(ev, pred, tgt)
                    bs = boot_mean_series(s.rho.to_numpy())
                    bh = boot_mean_series(s.rho.to_numpy(), B_HIGH, SEED_HIGH)
                    rec = {"model": model, "subset": subset, "scope": scope, "target": lab,
                           "in_family": bool(lab == "mid" and scope in MAIN_SCOPES),
                           "rho_mean": bs["est"], "ci_lo": bs["ci_lo"], "ci_hi": bs["ci_hi"],
                           "p_le0": bs["p_le0"], "p_le0_hiB": bh["p_le0"], "n_quarters": bs["n_blocks"],
                           "share_quarters_pos": float((s.rho > 0).mean()) if len(s) else np.nan,
                           "n_rows": int(len(ev)),
                           "n_names": int(ev.ticker.nunique()),
                           "n_name_expiry": int(ev.drop_duplicates(["ticker", "expiry"]).shape[0])}
                    if lab == "bid":
                        rec.update(bid_baselines(ev, s, model))
                    sp_rows.append(rec)
                    for r in s.itertuples():
                        spq_rows.append({"model": model, "subset": subset, "scope": scope, "target": lab,
                                         "quarter": r.quarter, "rho": r.rho, "n_cells": r.n_cells, "n_rows": r.n_rows})
                for Y in YEARS + ["全部"]:
                    e = ev if Y == "全部" else ev[ev.t.dt.year == Y]
                    r = oos_r2(e, model)
                    r2_rows.append({"model": model, "subset": subset, "scope": scope, "year": Y, **r})
                if ev.empty:
                    continue
                ev = ev.assign(qn=quintiles(ev, f"yhat_{model}").to_numpy())
                boot = QBoot(ev.quarter)
                names = sorted(ev.ticker.unique())
                for k in range(1, N_Q + 1):
                    g = ev[ev.qn == k]
                    rm = ew_ratio(boot, g, "num_mid", "vega_S", names)
                    rb = ew_ratio(boot, g, "num_bid", "vega_S", names)
                    t3 = ew_ratio(boot, g, "T3", "one", names)
                    t3a = ew_ratio(boot, g, "T3", "dte_years", names)
                    qrows.append({"model": model, "subset": subset, "scope": scope, "quintile": k, "n_rows": int(len(g)),
                                  "n_name_expiry": int(g.drop_duplicates(["ticker", "expiry"]).shape[0]),
                                  "T1_vol_mid": rm["est"], "T1_vol_mid_lo": rm["ci_lo"], "T1_vol_mid_hi": rm["ci_hi"],
                                  "T1_vol_bid": rb["est"], "T1_vol_bid_lo": rb["ci_lo"], "T1_vol_bid_hi": rb["ci_hi"],
                                  "T3_mean": t3["est"], "T3_mean_lo": t3["ci_lo"], "T3_mean_hi": t3["ci_hi"],
                                  "T3_ann": t3a["est"], "T3_ann_lo": t3a["ci_lo"], "T3_ann_hi": t3a["ci_hi"],
                                  "yhat_bid_mean": float(g[f"yhat_bid_{model}"].mean()),
                                  "share_pred_bid_pos": float((g[f"yhat_bid_{model}"] > 0).mean())})
                q5, q1 = ev[ev.qn == N_Q], ev[ev.qn == 1]
                for stat, num, den in [("T1_vol_mid", "num_mid", "vega_S"), ("T1_vol_bid", "num_bid", "vega_S"),
                                       ("T3_mean", "T3", "one"), ("T3_ann", "T3", "dte_years")]:
                    d = ew_ratio_diff(boot, q5, q1, num, den, names)
                    drows.append({"model": model, "subset": subset, "scope": scope, "stat": stat,
                                  "in_family": bool(scope in MAIN_SCOPES), "Q5_minus_Q1": d["est"],
                                  "ci_lo": d["ci_lo"], "ci_hi": d["ci_hi"], "p_le0": d["p_le0"], "n_blocks": d["n_blocks"],
                                  "n_names": len(names)})
    return {"a3_spearman": pd.DataFrame(sp_rows), "a3_spearman_quarterly": pd.DataFrame(spq_rows),
            "a3_r2": pd.DataFrame(r2_rows), "a3_quintiles": pd.DataFrame(qrows), "a3_quintile_diff": pd.DataFrame(drows)}


def core_metrics(ev: pd.DataFrame, pred: str, model: str) -> dict:
    """敏感性比较用的核心量：季度格内 Spearman（mid）、OOS R²（缩尾 y）、Q5 − Q1 的 T1_vol（bid）与年化 T3。"""
    s = spearman_quarterly(ev, pred, "y")
    bs = boot_mean_series(s.rho.to_numpy())
    e2 = ev.assign(**{f"yhat_{model}": ev[pred]})
    r = oos_r2(e2, model)
    out = {"n_rows": int(len(ev)), "n_names": int(ev.ticker.nunique()), "rho_mid": bs["est"], "rho_ci_lo": bs["ci_lo"],
           "rho_ci_hi": bs["ci_hi"], "n_quarters": bs["n_blocks"], "r2": r["r2"]}
    e2 = e2.assign(qn=quintiles(e2, pred).to_numpy())
    boot = QBoot(e2.quarter)
    names = sorted(e2.ticker.unique())
    for stat, num, den in [("T1_vol_bid", "num_bid", "vega_S"), ("T3_ann", "T3", "dte_years")]:
        d = ew_ratio_diff(boot, e2[e2.qn == N_Q], e2[e2.qn == 1], num, den, names)
        out.update({f"q5q1_{stat}": d["est"], f"q5q1_{stat}_lo": d["ci_lo"], f"q5q1_{stat}_hi": d["ci_hi"]})
    return out


def lookahead_sensitivity(df: pd.DataFrame, sc: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """前视敏感性（合并范围）：(a) 原预测、全部评估行；(b) 原预测、时点一致跨财报判定 = 实际日判定的行；
    (c) 去掉用实际公布日的特征后按同样规则逐年重估，在 (a) 的同一批行上打分。"""
    rows, fits = [], {}
    for model in MODELS:
        ev = eval_rows(df, sc, model, "全部")
        same = (ev.G7_state_asof.astype(str) == ev.G7_state.astype(str))
        nola = f"{model}_nola"
        fy = fit_all(df, nola)
        fits[nola] = fy
        yh = np.full(len(ev), np.nan)
        for Y, fit in fy.items():
            m = (ev.t.dt.year == Y).to_numpy()
            if m.any():
                yh[m] = predict(ev[m], fit)
        ev = ev.assign(yhat_nola=yh)
        dropped = [c for c in MODELS[model]["features"] if c in LOOKAHEAD_FEATURES]
        for variant, e, pred in [("原模型 · 全部评估行", ev, f"yhat_{model}"),
                                 ("原模型 · 时点一致判定 = 实际日判定的行", ev[same], f"yhat_{model}"),
                                 ("去掉前视特征重估 · 全部评估行", ev, "yhat_nola")]:
            rows.append({"model": model, "variant": variant, "dropped_features": " ".join(dropped),
                         "share_rows_kept": float(len(e) / len(ev)) if len(ev) else np.nan, **core_metrics(e, pred, model)})
    return pd.DataFrame(rows), fits


def gate_table(df: pd.DataFrame, sc: pd.DataFrame, fits: dict[str, dict[int, dict]]) -> pd.DataFrame:
    """按打分年：截距、训练集加权平均 y、λ、最大 |标准化系数|；评估行上的 ŷ 均值与标准差、半价差（波动率点）中位数、
    预测 T1_bid > 0 的占比。用来判断"预测 T1_bid > 0"由截距水平还是由年内相对差别决定。"""
    rows = []
    x = pd.concat([df[["realised", "hs_vol", "own_history"]], sc], axis=1)
    for model, fy in fits.items():
        ok = x.own_ok if model == "own" else x.pooled_ok
        for Y, f in fy.items():
            e = x[ok & (x.t.dt.year == Y) & x.ticker.isin(POOL21)]
            yh = e[f"yhat_{model}"]
            rows.append({"model": model, "Y": Y, "intercept": f["intercept"], "ybar_train_w": f["ybar_train_w"],
                         "lambda": f["lambda"], "max_abs_coef_std": float(np.max(np.abs(f["coef"]))),
                         "n_scored": int(len(e)), "yhat_mean": float(yh.mean()) if len(e) else np.nan,
                         "yhat_sd": float(yh.std(ddof=0)) if len(e) else np.nan,
                         "hs_vol_median": float(e.hs_vol.median()) if len(e) else np.nan,
                         "share_pred_bid_pos": float((e[f"yhat_bid_{model}"] > 0).mean()) if len(e) else np.nan})
    return pd.DataFrame(rows)


# ================================================================== 保存与读取拟合
def coef_table(fits: dict[int, dict], model: str) -> pd.DataFrame:
    rows = []
    for Y, f in fits.items():
        p = f["prep"]
        for c, b in zip(f["features"], f["coef"]):
            lo, hi = p["clip"].get(c, [np.nan, np.nan])
            rows.append({"model": model, "Y": Y, "feature": c, "label": FEATURE_LABEL.get(c, c), "mean": p["mean"][c],
                         "std": p["std"][c], "clip_lo": lo, "clip_hi": hi, "coef_std": b, "coef_raw": b / p["std"][c],
                         "intercept": f["intercept"], "lambda": f["lambda"], "n_train": f["n_train"]})
    return pd.DataFrame(rows)


def save_fits(fits: dict[str, dict[int, dict]], out_data: Path = OUT_DATA):
    out_data.mkdir(parents=True, exist_ok=True)
    for model, fy in fits.items():
        coef_table(fy, model).to_csv(out_data / f"coef_{model}.csv", index=False)
        (out_data / f"fit_{model}.json").write_text(json.dumps({str(Y): f for Y, f in fy.items()}, ensure_ascii=False,
                                                                indent=1, default=float), encoding="utf-8")


def load_fits(out_data: Path = OUT_DATA) -> dict[str, dict[int, dict]]:
    """供当期打分（§5）复用：{model: {Y: fit}}。"""
    res = {}
    for model in MODELS:
        d = json.loads((out_data / f"fit_{model}.json").read_text(encoding="utf-8"))
        res[model] = {int(Y): f for Y, f in d.items()}
    return res


def train_table(fits: dict[str, dict[int, dict]]) -> pd.DataFrame:
    rows = []
    for model, fy in fits.items():
        for Y, f in fy.items():
            rows.append({"model": model, "Y": Y, "refit_date": f["refit_date"], "last_train_expiry": f["last_train_expiry"],
                         "n_train": f["n_train"], "n_excluded_unexpired": f["n_excluded_unexpired"],
                         "n_train_names": f["n_train_names"], "n_train_years": f["n_train_years"],
                         "train_years": " ".join(map(str, f["train_years"])), "lambda": f["lambda"],
                         "lambda_rule": "逐年留一 CV" if f["n_train_years"] >= MIN_CV_YEARS else "训练年数 < 2，固定 λ = 1",
                         "max_train_t": f["max_train_t"], "max_train_expiry": f["max_train_expiry"],
                         "y_lo": f["prep"]["y_lo"], "y_hi": f["prep"]["y_hi"], "evr_fill": f["prep"]["evr_fill"],
                         "ybar_train_w": f["ybar_train_w"]})
    return pd.DataFrame(rows)


# 与规格 v0.3 §4（及其引用的 §1、§3、§6）的全部差异。同一清单写入 MODEL.md §6、run_manifest_model.json 与
# run_manifest_rule.json 的 deviations（两个清单都列全部条目，便于单独核对任一脚本）。
DEVIATIONS_A3 = [
    "A3：预测 T1_bid = ŷ − (m − b)·e^{r·T_e}/(S_t·vega_S)。T1_mid 与 T1_bid 都已扣 f（§1），两者之差只有半价差（按 r 计到 e_session）；"
    "规格 §4 式中再减 f/S_t 会重复扣费，故不减。",
    "A3：H4 的特征取两列：跨财报（G7_cross_eff_asof，时点一致三态中'跨'与'不确定'记 1）与 跨财报 × G7_evratio（原值，§3 规定 G7 不做分位）。"
    "跨财报而 G7_evratio 缺失的行用训练集跨财报行的中位数填补。合并模型同样加入跨财报指示列（规格只列事件波动比；不加则不跨财报的行也带着下一次财报的比值）。",
    "A3：本股模型要求 H1、H2、H3、H5 的四个名字内分位齐全、且（名字, 年）有本股期权历史才打分（缺任一即不打分、不回填，§3）；"
    "不满足的名字只有合并模型的预测（逐名见 MODEL.md §5）。",
    "A3：合并模型的原值特征 G3、G4、G6、H4 在训练集 1%/99% 分位截断后再标准化（G4 有数百个波动率点的极端值）；截断界随每年拟合保存。",
    "A3：岭回归目标 = Σw̃(y − a − Xb)² + λ‖b‖²，w̃ 为归一化到和为 1 的权重，截距不罚；这样 λ 网格 10^{−3…3} 与样本量无关。",
    "A3：逐年留一交叉验证时，拟合行中 (t, e_session] 与留出年 [最早 t, 最晚 e_session] 重叠的行剔除（避免跨年边界的目标重叠）；"
    "λ 取合计加权 SSE 最小者，并列时取较大 λ。",
    "A3：训练行另要求 e_session ≤ Y 年前最后一个交易日（与到期日条件同时成立）；训练与评估只用周首决策日的 panel 行。",
    "A3：OOS R² 的权重在评估集内按名字等权归一；主值用训练缩尾界缩尾后的 y（R2(2)），另报未缩尾 y 的值。",
    "A3：季度格内 Spearman：格 = 虚值档 × 期限档，格内至少 10 张且两边都有变化才计入；季度值为各格等权平均，CI 为季度序列均值的自助（每季度一块）。",
    "A3：格内五分组在（打分年 × 格）内分组；Q5 − Q1 按名字配对（两组都有值的名字），名字等权。",
    "A3：规格只要求 ŷ 与 y（mid 目标）的秩相关；本页另报 bid 目标（ŷ − 半价差 对 y − 半价差）的秩相关。bid 行的预测与实现值共用 −半价差 项，"
    "原假设下秩相关不以 0 为中心，因此不计入排序检验族；A3 秩相关族只计 mid 行（原假设为 0），族内另作 Holm 校正。"
    "bid 行另报“只用 −半价差 作预测”的基准与差值：无信息的 ŷ 会稀释 −半价差 的秩相关，差值在 0 之上才说明 ŷ 在半价差之外有信息，"
    "在 0 之下不说明预测有害；差值只作单侧旁证，不计入排序检验族（审阅 R-bid）。",
    "A3：排序证据的附加条件（规格没有）：规格以 mid 目标秩相关的 CI 为主要评估；本页另要求去掉用实际公布日的特征"
    "（本股模型 G3_pct、G4_pct、H4_evr，合并模型 G3、G4、H4_evr）后按同样的训练窗口与 λ 规则逐年重估，其秩相关 CI 与原模型同侧不含 0，"
    "才把“秩相关为正（或为负）”作为排序证据；原模型不含 0 而重估含 0 时写“排序证据不能与前视分开”；原模型含 0 而重估不含 0 时，"
    "重估是事后改设定的变体，只作探索。",
    "A3：前视敏感性（审阅 R-LA；规格 v0.3 已知局限）：G3（经 G1_ex）、G4（经 cross_J、n_ex）、G7_evratio 用实际公布日，违反 §3“只用 t 以前的数据”。"
    "主模型不改，另报只在跨财报判定一致的行上评估、以及去掉这些特征重估两种敏感性。",
    "A3：v0.3 §1 规定 v0.2 的汇总公式 ΣT1/Σ(vega_S·S_t) 作为敏感性报告；A3 五分组与 A6 的 T1_vol 只用 v0.3 口径 Σ(T1/S_t)/Σvega_S，"
    "未另报 v0.2 口径（A3 目标 y 是逐张 T1/(vega_S·S_t)，不涉及汇总口径；T3 不用 T1_vol）。",
]
DEVIATIONS_A6_T3 = [
    "A6：选约的并列规则：DTE 与 35 天距离相同取较短到期；K 与目标距离相同取较低 K。x = 15%、20% 的容差按规格 ±2.5%（cc14 U-k 在 x ≥ 15% 用 ±5%）。",
    "A6：起点：两组都从规则首次可评估的周首戳开始（该名字、该 x 已有 ≥ 26 个样本外预测且当期有预测），相位 k 从起点后第 k 个戳开始。"
    "“前 30%”按“历史中严格小于当前预测的比例 ≥ 70%”判定，历史不含当期。未实现（到期晚于数据截止日）的交易占用序列但不进统计。",
    "A6：“同期”比较是规格之外的附加：同一起点不保证两组覆盖同一时段，规则组只在触发时开仓，所在年份由数据决定；"
    "因此另报无条件组只留规则可触发季度（该名字、该 x 在该季度至少有一个周首戳满足规则）的比较。",
    "A6：触发率（规格未定义分母）= 每个相位规则组已实现开仓笔数 ÷ 同相位无条件组已实现开仓笔数，五个相位取平均；"
    "“规则组开仓 < 30 笔”按相位平均笔数判定。“同期”行的触发率分母仍是不限季度的无条件组（与全期行相同），同样套用“< 10% 标样本不足”；"
    "限制到可触发季度后的无条件组只用于差值。",
    "A6：主版本只用本股模型（own_ok 行）；合并模型版本作对照，也用同样的“前 30%”条件（§5 对无本股历史名字的价格路径 CI 条件不在本脚本内）。",
    "A6：差值按名字配对（两组都有已实现交易的名字），名字等权；五个相位各自计算后取平均，自助法五个相位共用同一批季度抽样。",
    "T3：决策矩阵的“跨”= 时点一致三态中的“跨”或“不确定”（G7_cross_eff_asof）；T 研究用 earnings_in_window（盘后公布记为跨）。"
    "另设持仓组、对照组与 EW5 行（EW5 只为与 T 研究对照）。",
    "T3：决策矩阵用 panel（周首戳）的全部已实现候选，每格均值名字等权（每名先取合约均值）；名字格与组格都用季度块自助，季度块 < 8 不报 CI、记“无 CI”。",
    "T3：规格“没有名字格用合并组”按“名字格季度块 < 8（无 CI）或无样本即借用合并组格”执行（t3_lookup.csv）。",
    "T3：§6 的“三段中至少两段同号”按各段名字等权均值的符号计数（不另做分段 CI）；“持仓组同号”按持仓组同格（期限档 × 虚值档 × 财报）"
    "均值 > 0 判定，持仓组自身的格该条件就是自身均值为正。",
    "T3：与 T 研究 §4 对照时，T 研究 30 天映射到 21–35 天档，60 天映射到 36–52 天档（本研究候选 DTE ≤ 52，60 天合约不在样本内），"
    "x = 8%、10%、15% 分别映射到 [5,10%)、[10,15%)、[15,25%)；两边合约并不相同，对照只看符号与判定。",
]
DEVIATIONS_R7 = [
    f"§2（R7）：A3、A6、T3 另报“持仓组去掉 INTC”与“仅 FORM ENTG”两个版本（成员与 study.py 相同），只作探索，不进任何检验族；"
    f"“仅 FORM ENTG”的成员中有名字全期不同（名字, 到期）< {MIN_NE_NAME}（按已实现候选计）时整组标“只列数字”，不下结论，"
    "T3 中该组各格的 §6 措辞条件一律记为不满足。A3 本股模型要求本股期权历史，FORM、ENTG 没有本股模型预测，"
    "本股模型的持仓组实际只含有预测的名字（名字数见 §2 表），“仅 FORM ENTG”在本股模型下无行。",
    f"T3 稳健性（规格没有，审阅要求）：组层面凡满足 §6、CI 不含 0 或 Holm 未判为不满足的格，另报去掉 INTC、去掉 FORM ENTG、"
    f"去掉“薄名字”三个版本（t3_robust.csv）。薄名字 = 格内有候选、且全期不同（名字, 到期）< {MIN_NE_NAME} 或格内不同到期 < {THIN_CELL_EXP} "
    "的名字；名字等权下它们各占 1/名字数 的权重。去掉薄名字后 CI 的方向结论（在 0 之上、在 0 之下、含 0）与原格不同，"
    "或去掉后季度块不足、无名字，记“结论依赖薄名字”。Holm 未判为不满足的格，其变体的 B_HIGH 次原始 p 替换进组层面一族重做 Holm。",
]
DEVIATIONS_INFERENCE = [
    "推断：两组之差（A3 的 Q5 − Q1、A6 的规则组 − 无条件组）的季度块数取两组各自季度数的较小者，少于 8 块不报 CI；"
    "自助抽样仍在两组季度的并集上整块进行。规格只写“季度块 < 8 不报 CI”，未规定两组之差如何计块数；用并集会让只落在少数季度的一组借到另一组的季度数。",
    "推断：检验族（§4“每族写出检验数与校正方法”）：T3 组层面（合并、持仓组、对照组）、T3 名字层面、A3 秩相关（只计合并、持仓组、"
    "对照组的 mid 行）、A3 Q5 − Q1（同三组）、A6（同三组）各为一族，只计有有限 CI 的检验；"
    "“LMT 显著”“CC 显著”与 §6 用语按规格用未校正的 95% CI（B = 2000）判定；T3 两族与 A3 秩相关族另报 Holm 校正"
    f"（双侧 p = 2·min(p, 1 − p)，p 为自助样本 ≤ 0 的比例）。B = 2000 时 p 的分辨率 1/2000，一族有 m 个检验时 Holm 最严的阈值是 0.05/m"
    f"（双侧），m 大时远小于 1/2000，分辨不了，所以 Holm 一律用 B_HIGH = {B_HIGH:,} 次（种子 {SEED_HIGH}）重算的全族原始 p；原始 p 取精确二项区间"
    f"（约 ±{Z_MC:g} 个蒙特卡罗标准误），全族同时取下限、上限各做一次 Holm 得到 Holm p 的区间：整体 < 0.05 记“满足”（表中写“通过”），整体 ≥ 0.05 "
    "记“不满足”（表中写“不通过”），跨过 0.05 记“近阈值”，近阈值的检验单独列出，不计入“仍在 0 之上 / 之下”的个数。原始 p = 0 以 2/B_HIGH 代入点值。",
    "推断：规格要求报告不同（名字, 到期）数：A3 秩相关表、§4.1 基金经理摘要表与 t3_matrix.csv 给出；§4 的合并组、持仓组矩阵格内只显示张数；"
    "A6 表显示相位平均笔数（非重叠序列中每笔是一个不同的（名字, 到期））。",
]
ALL_DEVIATIONS = DEVIATIONS_A3 + DEVIATIONS_A6_T3 + DEVIATIONS_R7 + DEVIATIONS_INFERENCE
DEVIATIONS = ALL_DEVIATIONS


def main():
    t0 = datetime.now(timezone.utc)
    OUT.mkdir(parents=True, exist_ok=True)
    OUT_DATA.mkdir(parents=True, exist_ok=True)
    df = load_panel()
    fits = {m: fit_all(df, m) for m in MODELS}
    save_fits(fits)
    sc = score(df, fits)
    sc.to_parquet(PRED, index=False)
    tt = train_table(fits)
    tt.to_csv(OUT / "a3_train.csv", index=False)
    res = evaluate(df, sc)
    res["a3_gate_by_year"] = gate_table(df, sc, fits)
    la, la_fits = lookahead_sensitivity(df, sc)
    save_fits(la_fits)
    res["a3_lookahead"] = la
    for k, v in res.items():
        v.to_csv(OUT / f"{k}.csv", index=False)
    allm = list(MODELS) + list(la_fits)
    outputs = [PRED] + [OUT_DATA / f"coef_{m}.csv" for m in allm] + [OUT_DATA / f"fit_{m}.json" for m in allm] + \
              [OUT / "a3_train.csv"] + [OUT / f"{k}.csv" for k in res]
    manifest = {
        "script": rel(Path(__file__)), "spec": "research/cc14/rich/SPEC.md v0.3 §4 A3",
        "run_utc": t0.isoformat(timespec="seconds"),
        "inputs_sha256": {rel(p): sha256(p) for p in [PANEL, common.CC / "trading_calendar.csv"]},
        "code_sha256": {rel(p): sha256(p) for p in [Path(__file__).resolve(), Path(rp.__file__).resolve(),
                                                    Path(bp.__file__).resolve(), Path(common.__file__).resolve()]},
        "parameters": {"years": YEARS, "lambdas": LAMBDAS, "lambda_few_years": LAMBDA_FEW_YEARS,
                       "min_cv_years": MIN_CV_YEARS, "winsor": WINSOR, "feat_clip": FEAT_CLIP, "bootstrap_B": B,
                       "seed": SEED, "min_blocks": MIN_BLOCKS, "b_high": B_HIGH, "seed_high": SEED_HIGH, "min_ne_name": MIN_NE_NAME,
                       "min_cell_n": MIN_CELL_N, "n_quintiles": N_Q, "fee": FEE,
                       "models": {m: {"features": s["features"], "require": s["require"], "clip": s["clip"],
                                      "train_names": s["train_names"]} for m, s in ALL_MODELS.items()},
                       "lookahead_features": LOOKAHEAD_FEATURES,
                       "scopes": SCOPES},
        "deviations": DEVIATIONS,
        "counts": {"panel_rows": int(len(df)), "scored_own": int(sc.yhat_own.notna().sum()),
                   "scored_own_ok": int(sc.own_ok.sum()), "scored_pooled": int(sc.pooled_ok.sum())},
        "outputs": {rel(p): sha256(p) for p in outputs},
    }
    (OUT / "run_manifest_model.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str),
                                                 encoding="utf-8")
    print(tt[["model", "Y", "n_train", "n_excluded_unexpired", "n_train_years", "lambda"]].to_string(index=False))
    print(res["a3_spearman"].query("subset == '全部'").to_string(index=False))


if __name__ == "__main__":
    main()
