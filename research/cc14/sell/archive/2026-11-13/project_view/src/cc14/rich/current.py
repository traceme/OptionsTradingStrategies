"""cc14-rich §5：当期应用（2026-09-25 收盘，示例，已过期）与盈亏平衡 IV 表。

规格：research/cc14/rich/SPEC.md v0.3 §5（下文 §号均指该文件）；评审 PR1、PR3、PR4、PR5、PR6、R8。
只读复用：cc14 common、vol、core（经 signals）、backtest/panel、study/hist_payoff；cc14-rich signals、model、rule。
本脚本只写 research/cc14/rich/current/。

一、链与现价（R8）
  S = 2026-09-25 close_raw。有 DoltHub 2026-09-25 链（两棵冻结树）且平价质检通过（|S_parity/S − 1| ≤ 2%，§2）的名字，
  信号与预测用该链；质检未通过或没有 DoltHub 链的，用 common.CHAIN_PATHS 链。两者的平值 IV30（G1，vol.chain_iv30 同法）
  及差值写入 chain_compare.csv。持仓量、成交量只在 CHAIN_PATHS 链上有，按（到期, 行权价）并入。
  主链为 DoltHub 时，CHAIN_PATHS 链上有而 DoltHub 链上没有的（到期, 行权价）按 CHAIN_PATHS 链列入（日层、到期层、合约层信号、
  预测与价格路径都由该链计算），quote_source 标"Cboe 补充（DoltHub 缺此合约）"，理由代码加 X_CBOE_FILL；
  chain_compare.csv 写出覆盖计数（n_cboe、n_primary、n_cboe_fill、n_cboe_covered、整期缺失的到期）与链上 IV 对 mid 反解 IV 的
  偏差计数（ivgap_*，score_quotes.py 的 R_IV_MID 同一口径）。

二、列出范围与分段（§5，R8、PR2）
  每只：call、DTE 25–70（日历日）、0 ≤ K/S − 1 ≤ 40%。
  - bid < 0.05、ask ≤ bid、价差 > 50%、无 IV、vega_S < 0.0001（不是 §2 候选）→"只列不判"。
  - DTE 25–52：A3 打分（本股模型或"借用同业模型"）并下三选一判断。
  - DTE 53–70："超出期权回测期限"，不打分、不判断，只报 T4、σ_K、G3、价差与价格路径检验。
  - 无持仓（positions.csv 股数为 0，MXL）：研究列出，判断栏标"不适用备兑"。

三、预测（§4 A3、PR3、PR4）
  模型：打分年 = t 所在年的拟合（data/cc14/rich/models/fit_<model>.json）。名字在该年"有本股期权历史"
  （data/cc14/rich/own_history.csv）且本股模型特征齐全 → 本股模型；否则合并模型，标"借用同业模型"。
  预测 T1_bid（波动率点）= ŷ − (m − b)·e^{r·T_e}/(S·vega_S)（与 model.py 相同，T1_mid 已扣 f）。

四、三选一（§5，PR1）
  (a) 本股模型：预测 T1_bid > 0，且在本股截至 t（不含 t）的样本外预测历史中位于前 30%（历史 ≥ 26 个，"严格小于当前值的
      比例 ≥ 70%"，与 rule.py 相同）。历史：|K/S − 1 − x| ≤ 2.5% 时取 A6 选约表同一 x 的预测（a6_selection.parquet，
      本股模型），否则取面板中同名、DTE 25–52、同虚值档的本股模型样本外预测（predictions.parquet）。
      借用同业模型：预测 T1_bid > 0，且价格路径检验（同财报层）的 CI 下限 > 0。
  (b) T3 格（rule.t3_lookup 规则：名字格季度块 ≥ 8 用名字格，否则合并组格；期限档 × 虚值档 × 跨/不跨）不是"LMT 显著"。
  (c) 按 20% 覆盖所需张数（positions.csv contracts_20pct）≤ 该合约持仓量的 25%。
  (a)(b)(c) 都满足 → 卖 call；满足 (a) 不满足 (b) → 挂限价单；其余 → 不操作（= 照交易系统在 K 挂限价单）。
  理由代码见 REASONS。

五、价格路径检验（§5，PR3）
  把今天的报价放到历史 h 日价格窗口上（h = (t, e] 内交易日数）：路径 S̃_j = S·close_{i+j}/close_i（close = 拆股调整、
  不含股息），交易日时间取今天到 e 的实际日历；Δ_j = BS delta(S̃_j, K, τ_j, σ_K, r)；每步收益
  Δ_j·(S̃_j·A_{j+1} − S̃_j·e^{rΔt})·e^{r(T_e − t_{j+1})}，A = adj_close 日比（含除息）；
  卖方损益 = p·e^{rT_e} − f − (S̃_h − K)^+ + ΣΔ…，p = bid（可执行）与 mid。决策财报层：G7'跨'/'不跨'用点估计层；
  G7'不确定'按跨（decision_stratum，估计区间内含财报最多的层），点估计层另列作对照。起点、财报分层（none / earn2 / earn1）、
  季度块自助、同业池（POOL29 名字等权，同一批季度抽样）沿用 hist_payoff；本名同层季度块 < 8 时用同业池；
  上市不足 252 个交易日的名字（CBRS）只用同业池，G8、G9、跳空尺度 s（及 G7 事件波动比）置空，标"上市不足 1 年"。

六、盈亏平衡 IV（§5，PR6）
  σ_K 变为 σ 时，报价按 BS 价差平移：mid(σ) = m + C(σ) − C(σ_K)，bid(σ) = b + C(σ) − C(σ_K)（美元半价差不变）；
  随之改变 vega_S、半价差折算、G4 与 G4 分位；日层信号、G6、财报等不变。
  σ* = [1%, 500%] 内使预测 T1_bid ≥ 0 的最小 σ（先网格后二分）；σ*₃₀ 同法，目标 = max(前 30% 门槛, 0)（只对本股模型）。
  无解时细分原因（ss_flag）：打分年模型 ŷ 在特征盒上的上界（feature_box、yhat_box：分位 [0, 1]、0/1 变量、DTE 25–52、
  K/S − 1 0–40%、训练截断界、事件波动比的面板观测范围）≤ 目标 → "无解：模型 ŷ 上界不高于目标"（任何报价都不能满足 (a)）；
  否则 G4 通道饱和或其全幅度小于缺口 → "模型对 σ_K 不敏感，不可用"。另报饱和点 sat_sigma、饱和后预测范围、通道幅度 yhat_span。
  价格路径另给两条：均值 = 0 与 CI 下限 = 0 的 σ（Illinois 法，同一批自助抽样），决策基准窗口（原始本名窗口 = 按 2018 年以来本股
  实现波动；或 σ̂ 标准化同业池）与 σ̂ 标准化本名窗口各一组。
  T3 用语按 §6：名字层面的格标"探索"；"CC 显著"只在 t3_matrix 的 cc_wording_ok 为真时照写（t3_wording）。

输出（research/cc14/rich/current/）
  breakeven_iv_<T>.csv、pricepath_<T>.csv（每只）、decisions.csv、chain_compare.csv、day_signals.csv、expiry_signals.csv
  （score_quotes.py 读取的快照状态）、quotes_example.csv（score_quotes.py 示例输入）、CURRENT.md、run_manifest_current.json

运行（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/current.py
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import zlib
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtr

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps, vol  # noqa: E402
from cc14.backtest import panel as bp  # noqa: E402
from cc14.study import hist_payoff as hp  # noqa: E402
from cc14.rich import signals as sg  # noqa: E402
from cc14.rich import model as md  # noqa: E402
from cc14.rich import rule as rl  # noqa: E402
from cc14.rich import panel as rp  # noqa: E402

# ------------------------------------------------------------------ 常量
T0 = common.ASOF
SPEC_VER = "v0.3"
OUT = ROOT / "research" / "cc14" / "rich" / "current"
T14 = list(common.TICKERS14)
LIST_DTE = (25, 70)
SCORE_DTE = (25, 52)
OTM_RANGE = (0.0, 0.40)
CAP_SHARE = 0.25
COVER_COLS = {20: "contracts_20pct", 30: "contracts_30pct"}
SIGMA_LO, SIGMA_HI = 0.01, 5.0
SIGMA_GRID = np.exp(np.linspace(math.log(SIGMA_LO), math.log(SIGMA_HI), 161))
BISECT_ITERS = 50
ROOT_ITERS = 30
ROOT_TOL = 1e-4
PATH_SEED = 20260929
PATH_POOL = list(common.POOL)
SCALED_OWN = "本名·σ̂ 标准化"
FEE = common.FEE
TOP_SHARE = rl.TOP_SHARE
HIST_MIN = rl.HIST_MIN
DOLT_TREES = [bp.TREE_CANON, bp.TREE_CC14]
PARITY_MAX = bp.PARITY_MAX_DEV
T3_MATRIX = md.OUT / "t3_matrix.csv"
A6_SEL = rl.SEL
PRED = md.PRED
OWN_HIST = rp.OWN
POSITIONS = common.CC / "positions.csv"

SCOPE_SCORE = "打分"
SCOPE_LONG = "超出期权回测期限"
SCOPE_LIST = "只列不判"
DEC_SELL = "卖 call"
DEC_LMT = "挂限价单"
DEC_NONE = "不操作"
DEC_NA = "不适用备兑"
ACTION = {DEC_SELL: "按 bid 卖出备兑 call", DEC_LMT: "在 K 挂限价单（模型认为 call 偏贵，但所在 T3 格限价单占优）",
          DEC_NONE: "不操作 = 照交易系统在 K 挂限价单", DEC_NA: "无持仓，不适用备兑",
          SCOPE_LONG: "不下判断", SCOPE_LIST: "不下判断"}
MODEL_LABEL = {"own": "本股模型", "pooled": "借用同业模型", "": "无预测"}
SHORT_LISTING = "上市不足 1 年"

REASONS = {
    "A_NOPRED": "a 不满足：特征不全，无预测",
    "A_PRED": "a 不满足：预测 T1_bid ≤ 0",
    "A_HIST": "a 不满足：本股前 30% 的历史不足 26 个",
    "A_TOP30": "a 不满足：未进入本股前 30%",
    "A_PATH": "a 不满足：价格路径 CI 下限 ≤ 0",
    "A_PATH_NA": "a 不满足：价格路径无 CI（季度块 < 8）",
    "B_LMT": "b 不满足：所在 T3 格 LMT 显著",
    "B_NA": "b 无法判断：没有 T3 格",
    "C_CAP": "c 不满足：按 20% 覆盖所需张数 > 持仓量的 25%",
    "C_OI_NA": "c 不满足：没有持仓量数据",
    "X_EARN": "跨财报（含'不确定'）",
    "X_INTC": "INTC（T 研究：INTC 上限价单占优）",
    "X_BORROW_T3": "T3 借用合并组格",
    "X_BORROW_MODEL": "借用同业模型",
    "X_SHORT": SHORT_LISTING,
    "X_CBOE_FILL": "DoltHub 主链缺此合约，报价与信号取自 CHAIN_PATHS（Cboe）链",
    "L_BID": "bid < 0.05",
    "L_ASK": "ask ≤ bid 或缺失",
    "L_SPREAD": "价差 > 50%",
    "L_IV_VEGA": "无有效 IV 或 vega_S < 0.0001",
    "S_LONG": "DTE 53–70，超出期权回测期限，不打分",
    "N_NOPOS": "无持仓（13F 0 股）",
}


def label_expired(t=T0) -> str:
    return f"示例，已过期（{pd.Timestamp(t).date()} 收盘报价）"


def valid_until(t=T0) -> str:
    s = common.sessions()
    nxt = s[s.searchsorted(pd.Timestamp(t), side="right")]
    return f"到下一个交易日收盘（{nxt.date()} 16:00 美东）"


# ------------------------------------------------------------------ 通用
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p) -> str:
    p = Path(p).resolve()
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


READ: dict[str, str] = {}


def note_read(p: Path):
    p = Path(p)
    if p.exists() and rel(p) not in READ:
        READ[rel(p)] = sha256(p)


# ================================================================== 链
def dolthub_path(ticker: str, t=T0) -> Path | None:
    for tree in DOLT_TREES:
        p = tree / ticker / f"{pd.Timestamp(t).date()}.csv"
        if p.exists() and not bp.is_empty_csv(p):
            return p
    return None


def normalize_chain(c: pd.DataFrame) -> pd.DataFrame:
    c = c.copy()
    c["expiry"] = pd.to_datetime(c["expiry"])
    c["option_type"] = c["option_type"].astype(str).str.upper().str[0]
    for k in ("strike", "bid", "ask", "implied_volatility", "open_interest", "volume"):
        if k in c:
            c[k] = pd.to_numeric(c[k], errors="coerce")
    return c


def parity_dev(chain: pd.DataFrame, ticker: str, t, S: float, r: float) -> tuple[float, int]:
    Sp, n = bp.parity_spot(chain, ticker, pd.Timestamp(t), S, r)
    return (Sp / S - 1.0 if np.isfinite(Sp) else float("nan")), int(n)


def choose_chain(ticker: str, t, S: float, r: float) -> dict:
    """主链：DoltHub t 日链存在且平价质检通过 → DoltHub；否则 common.CHAIN_PATHS 链。"""
    cp_path = common.CHAIN_PATHS[ticker]
    note_read(cp_path)
    cp = normalize_chain(pd.read_parquet(cp_path))
    dev_cp, n_cp = parity_dev(cp, ticker, t, S, r)
    dp = dolthub_path(ticker, t)
    out = {"ticker": ticker, "cp_path": rel(cp_path), "cp": cp, "cp_parity_dev": dev_cp, "cp_parity_n": n_cp,
           "dolt_path": rel(dp) if dp else "", "dolt": None, "dolt_parity_dev": np.nan, "dolt_parity_n": 0}
    if dp is not None:
        note_read(dp)
        d = normalize_chain(bp.read_chain(dp))
        dev, n = parity_dev(d, ticker, t, S, r)
        out.update(dolt=d, dolt_parity_dev=dev, dolt_parity_n=n)
        if not (np.isfinite(dev) and abs(dev) > PARITY_MAX):
            out.update(primary="DoltHub", chain=d, reason="DoltHub 链存在且平价质检通过")
            return out
        out.update(primary="Cboe 快照", chain=cp,
                   reason=f"DoltHub 链平价偏离 {dev:+.2%} > {PARITY_MAX:.0%}（§2 质检不通过），改用 CHAIN_PATHS 链")
        return out
    out.update(primary="Cboe 快照", chain=cp, reason="没有 DoltHub 链")
    return out


def iv30_of(chain: pd.DataFrame, ticker: str, t, S: float, r: float) -> dict:
    """平值 IV30（含与剔除财报），signals.term_structure + vol.iv30_ex_event（与 vol.chain_iv30 同法）。"""
    term = sg.term_structure(chain, ticker, t, S, r)
    if term.empty:
        return {"iv30_raw": np.nan, "iv30_ex": np.nan}
    return vol.iv30_ex_event(term, common.event_windows(ticker), pd.Timestamp(t))


def listing(chain: pd.DataFrame, cp: pd.DataFrame, t, S: float) -> pd.DataFrame:
    """全部 call：DTE 25–70、0 ≤ K/S − 1 ≤ 40%；持仓量、成交量按（到期, 行权价）从 CHAIN_PATHS 链并入。"""
    t = pd.Timestamp(t)
    c = chain[chain.option_type.eq("C")].copy()
    c["dte"] = (c.expiry - t).dt.days
    c["moneyness"] = c.strike / S - 1.0
    c = c[(c.dte >= LIST_DTE[0]) & (c.dte <= LIST_DTE[1]) & (c.moneyness >= OTM_RANGE[0] - 1e-9) &
          (c.moneyness <= OTM_RANGE[1] + 1e-9)]
    c = c.sort_values(["expiry", "strike"]).drop_duplicates(["expiry", "strike"]).reset_index(drop=True)
    keep = ["expiry", "strike", "bid", "ask", "implied_volatility", "dte", "moneyness"]
    c = c[[k for k in keep if k in c]]
    oc = cp[cp.option_type.eq("C")][["expiry", "strike"] + [k for k in ("open_interest", "volume") if k in cp]]
    oc = oc.drop_duplicates(["expiry", "strike"])
    c = c.merge(oc, on=["expiry", "strike"], how="left")
    for k in ("open_interest", "volume"):
        if k not in c:
            c[k] = np.nan
    return c


def list_reason(r) -> str:
    """非候选的原因（与 signals.candidates 的过滤顺序相同）。"""
    if not (np.isfinite(r.bid) and r.bid >= sg.MIN_BID):
        return "L_BID"
    if not (np.isfinite(r.ask) and r.ask > r.bid):
        return "L_ASK"
    m = 0.5 * (r.bid + r.ask)
    if (r.ask - r.bid) / m > sg.MAX_SPREAD + 1e-12:
        return "L_SPREAD"
    return "L_IV_VEGA"


# ================================================================== 参照与模型
@lru_cache(maxsize=None)
def load_refs() -> dict:
    for p in (rp.CHAINDAY, rp.ALLDAYS, OWN_HIST, A6_SEL, PRED, rp.PANEL, T3_MATRIX, POSITIONS):
        note_read(p)
    for m in md.MODELS:
        note_read(md.OUT_DATA / f"fit_{m}.json")
    cd = pd.read_parquet(rp.CHAINDAY)
    ad = pd.read_parquet(rp.ALLDAYS, columns=["ticker", "t", "expiry", "G4", "G6", "G7_evratio"])
    own = pd.read_csv(OWN_HIST)
    a6 = pd.read_parquet(A6_SEL)
    pr = pd.read_parquet(PRED, columns=["ticker", "t", "expiry", "strike", "yhat_bid_own", "own_ok"])
    pn = pd.read_parquet(rp.PANEL, columns=["ticker", "t", "expiry", "strike", "dte", "otm_bin"])
    pr = pr.merge(pn, on=["ticker", "t", "expiry", "strike"], how="left")
    t3m = pd.read_csv(T3_MATRIX)
    lk = rl.t3_lookup(t3m)
    evr_max = float(np.nanmax(np.r_[ad.G7_evratio.to_numpy(float),
                                    pd.read_parquet(rp.PANEL, columns=["G7_evratio"]).G7_evratio.to_numpy(float)]))
    return {"chainday": cd, "alldays": ad, "own": own, "a6": a6, "pred": pr, "t3": lk, "fits": md.load_fits(),
            "pos": pd.read_csv(POSITIONS).set_index("ticker"), "evr_max": evr_max,
            "t3m": t3m.set_index(["level", "dte_bin", "otm_bin", "earn"]).sort_index()}


def fit_for(fits: dict, model: str, t) -> tuple[int, dict]:
    ys = sorted(Y for Y in fits[model] if Y <= pd.Timestamp(t).year)
    Y = ys[-1]
    return Y, fits[model][Y]


def own_history(own: pd.DataFrame, ticker: str, year: int) -> bool:
    ys = own[(own.ticker == ticker) & (own.year <= year)]
    if ys.empty:
        return False
    return bool(ys.sort_values("year").own_history.iloc[-1])


class G4Ref:
    """G4 名字内分位的参照（与 signals.pit_percentile 相同：(t − 730 天, t)、≥ 120 日、跨度 ≥ 365 天）。"""

    def __init__(self, alldays: pd.DataFrame, ticker: str, t):
        t = pd.Timestamp(t)
        ra = alldays[(alldays.ticker == ticker) & (alldays.t < t)]
        rd = pd.DatetimeIndex(ra.t).values.astype("datetime64[D]")
        rv = ra.G4.to_numpy(float)
        ok = np.isfinite(rv)
        rd, rv = rd[ok], rv[ok]
        q = np.datetime64(t.date(), "D")
        sel = (rd > q - np.timedelta64(sg.REF_WINDOW_DAYS, "D")) & (rd < q)
        rd, rv = rd[sel], rv[sel]
        self.n_days = int(len(np.unique(rd)))
        self.span = int((rd.max() - rd.min()).astype(int)) if len(rd) else 0
        self.ok = self.n_days >= sg.REF_MIN_OBS and self.span >= sg.REF_MIN_SPAN_DAYS
        self.ref = np.sort(rv)

    def pct(self, x) -> np.ndarray:
        x = np.atleast_1d(np.asarray(x, float))
        out = np.full(x.shape, np.nan)
        if not self.ok or not len(self.ref):
            return out
        f = np.isfinite(x)
        a = np.searchsorted(self.ref, x[f], side="left")
        b = np.searchsorted(self.ref, x[f], side="right")
        out[f] = (a + 0.5 * (b - a)) / len(self.ref)
        return out


def model_frame(rows: pd.DataFrame, day: dict, t) -> pd.DataFrame:
    """把日层信号并入合约行，生成 model.py 需要的列（H4_cross、evr_raw、monthly、dte、T_e0、hs_vol）。"""
    df = rows.copy()
    for k in ("G1", "G1_pct", "G3", "G3_pct", "G3_inc", "G7_evratio", "sigma_P21", "jump_s"):
        df[k] = day.get(k, np.nan)
    df["H4_cross"] = df["G7_cross_eff_asof"].astype(float)
    df["evr_raw"] = df["G7_evratio"].astype(float)
    df["monthly"] = df["monthly"].astype(float)
    df["dte"] = df["dte"].astype(float)
    df["e_session"] = [bp.last_session_le(e) for e in df.expiry]
    df["T_e0"] = (pd.to_datetime(df.e_session) - pd.Timestamp(t)).dt.days / 365.0
    df["hs_vol"] = (df["mid"] - df["bid"]) * np.exp(df["r"] * df["T_e0"]) / (df["S"] * df["vega_S"])
    return df


def choose_model(df: pd.DataFrame, own_ok: bool) -> np.ndarray:
    """逐行：本股模型（有本股期权历史且特征齐全）> 合并模型（借用同业模型）> 无。"""
    c_own = md.complete_mask(df, "own").to_numpy() & own_ok
    c_pool = md.complete_mask(df, "pooled").to_numpy()
    return np.where(c_own, "own", np.where(c_pool, "pooled", ""))


def predict_rows(df: pd.DataFrame, which: np.ndarray, fits: dict, t) -> tuple[np.ndarray, np.ndarray, dict]:
    yhat = np.full(len(df), np.nan)
    years = {}
    for m in ("own", "pooled"):
        ii = np.flatnonzero(which == m)
        if len(ii):
            Y, fit = fit_for(fits, m, t)
            years[m] = Y
            yhat[ii] = md.predict(df.iloc[ii], fit)
    return yhat, yhat - df.hs_vol.to_numpy(float), years


# ------------------------------------------------------------------ 前 30% 门槛
def top30_threshold(hist) -> dict:
    """历史 h（不含当期）：n ≥ 26 时，frac_below(v) = mean(h < v) ≥ 70% ⇔ v > h_(k)，k = ⌈0.7·n⌉（第 k 小）。"""
    h = np.sort(np.asarray([x for x in hist if np.isfinite(x)], float))
    n = len(h)
    if n < HIST_MIN:
        return {"n": n, "thr": np.nan, "ok": False}
    k = int(math.ceil(round((1 - TOP_SHARE) * n, 9)))
    return {"n": n, "thr": float(h[k - 1]), "ok": True}


def frac_below(hist, v: float) -> float:
    h = np.asarray([x for x in hist if np.isfinite(x)], float)
    return float((h < v).mean()) if len(h) and np.isfinite(v) else float("nan")


def top30_history(refs: dict, ticker: str, t, moneyness: float) -> tuple[np.ndarray, str]:
    t = pd.Timestamp(t)
    xs = np.asarray(rl.XS)
    j = int(np.argmin(np.abs(xs - moneyness)))
    if abs(xs[j] - moneyness) <= rl.X_TOL + 1e-12:
        a6 = refs["a6"]
        h = a6[(a6.model == "own") & (a6.ticker == ticker) & (a6.x == xs[j]) & (a6.t < t)].pred.to_numpy(float)
        return h, f"A6 x = {xs[j]:.0%}"
    ob = sg.otm_bin([moneyness])[0]
    p = refs["pred"]
    h = p[(p.ticker == ticker) & (p.t < t) & p.own_ok.astype(bool) & (p.dte >= SCORE_DTE[0]) & (p.dte <= SCORE_DTE[1]) &
          (p.otm_bin == ob)].yhat_bid_own.to_numpy(float)
    return h, f"同虚值档 {ob}、DTE 25–52 的样本外预测"


# ------------------------------------------------------------------ 报价随 σ 变化（盈亏平衡 IV）
def quote_at(row, sig) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """σ_K → σ：mid、bid 按 BS 价差平移（美元价差不变），vega_S 按 σ 重算。返回 (mid, bid, vega_S)。"""
    sig = np.atleast_1d(np.asarray(sig, float))
    Sx = row.S - row.div_pv
    c = sg.bs_call(Sx, row.strike, row["T"], row.r, sig)
    c0 = sg.bs_call(Sx, row.strike, row["T"], row.r, row.sigma_K)
    mid = row.mid + (c - c0)
    bid = row.bid + (c - c0)
    vs = sg.bs_vega(Sx, row.strike, row["T"], row.r, sig) * 0.01 / row.S
    return mid, bid, vs


def yhat_hs_at(row, sig, fit: dict, g4ref: G4Ref | None) -> tuple[np.ndarray, np.ndarray]:
    """σ 处的 (ŷ, 半价差折算 hs)（波动率点）：只改 G4、G4 分位、vega_S、半价差折算，其余特征固定。"""
    sig = np.atleast_1d(np.asarray(sig, float))
    mid, bid, vs = quote_at(row, sig)
    df = pd.DataFrame([row] * len(sig)).reset_index(drop=True)
    df["mid"], df["bid"], df["vega_S"] = mid, bid, vs
    df["G4"] = (mid * math.exp(row.r * row["T"]) - row.C_modelA_r) / (vs * row.S)
    if g4ref is not None:
        df["G4_pct"] = g4ref.pct(df.G4.to_numpy())
    df["hs_vol"] = (mid - bid) * math.exp(row.r * row.T_e0) / (row.S * vs)
    return md.predict(df, fit), df.hs_vol.to_numpy(float)


def pred_bid_at(row, sig, fit: dict, g4ref: G4Ref | None) -> np.ndarray:
    """σ 处的预测 T1_bid = ŷ − hs（波动率点）。"""
    yhat, hs = yhat_hs_at(row, sig, fit, g4ref)
    return yhat - hs


def breakeven_sigma(fn, target: float, grid=SIGMA_GRID, iters: int = BISECT_ITERS) -> dict:
    """[grid 首, grid 末] 内使 fn(σ) ≥ target 的最小 σ：网格找第一个满足点，再在前一格点之间二分。
    返回 sigma、flag（有解 / 下界已满足 / 无解）、网格上的最大值与其 σ。"""
    v = np.asarray(fn(grid), float) - target
    fin = np.isfinite(v)
    out = {"sigma": np.nan, "flag": "无预测", "fmax": np.nan, "sigma_at_max": np.nan}
    if not fin.any():
        return out
    im = int(np.nanargmax(np.where(fin, v, -np.inf)))
    out["fmax"] = float(v[im] + target)
    out["sigma_at_max"] = float(grid[im])
    hit = np.flatnonzero(fin & (v >= 0))
    if not len(hit):
        out["flag"] = "无解"
        return out
    j = int(hit[0])
    if j == 0:
        out.update(sigma=float(grid[0]), flag="下界已满足")
        return out
    lo, hi = float(grid[j - 1]), float(grid[j])
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        fm = float(np.asarray(fn(np.array([mid])), float)[0]) - target
        if np.isfinite(fm) and fm >= 0:
            hi = mid
        else:
            lo = mid
    out.update(sigma=hi, flag="有解")
    return out


SS_INSENSITIVE = "模型对 σ_K 不敏感，不可用"
SS_BOX = "无解：模型 ŷ 上界不高于目标"
SAT_FEATURE = {"own": "G4_pct", "pooled": "G4"}
SOLVED = ("有解", "下界已满足")
NOSOL = ("无解", SS_INSENSITIVE, SS_BOX)


def ss_flag(flag: str, sat_sigma: float, yhat_span: float = np.nan, gap: float = np.nan,
            box_max: float = np.nan, target: float = 0.0) -> str:
    """σ* 标记（breakeven_sigma 无解时细分原因，按先后）：
    1. 模型 ŷ 在特征盒上的上界 box_max ≤ 目标（σ* 为 0，σ*₃₀ 为 max(门槛, 0)）→ SS_BOX：预测 T1_bid = ŷ − 半价差折算 ≤ ŷ，
       任何特征取值（含任何 σ_K）都达不到目标，与 G4 是否饱和无关；
    2. G4 特征在网格内饱和，或 G4 通道在整个网格上能移动 ŷ 的幅度 yhat_span 小于缺口 gap → SS_INSENSITIVE；
    3. 其余沿用 breakeven_sigma 的标记。"""
    if flag != "无解":
        return flag
    if np.isfinite(box_max) and box_max <= target:
        return SS_BOX
    small = bool(np.isfinite(yhat_span) and np.isfinite(gap) and yhat_span < gap)
    return SS_INSENSITIVE if (np.isfinite(sat_sigma) or small) else flag


# ------------------------------------------------------------------ 模型在特征盒上的上界
BOX_SRC = {"pct": "分位 [0, 1]", "bin": "0/1", "dte": "打分期限", "otm": "虚值范围", "clip": "训练截断",
           "obs": "面板观测范围"}


def feature_box(fit: dict, evr_max: float) -> dict:
    """每个特征的取值范围 {特征: (lo, hi, 来源)}：分位 [0, 1]；0/1 变量 [0, 1]；DTE 为打分期限 SCORE_DTE；
    K/S − 1 为 OTM_RANGE；合并模型的原值特征为训练截断界（prep.clip）；本股模型未截断的 H4_evr = H4_cross × 事件波动比
    为 [0, evr_max]（evr_max = 面板与快照日观测到的最大事件波动比，与填补值取大）。"""
    prep = fit["prep"]
    out = {}
    for f in fit["features"]:
        if f in prep["clip"]:
            lo, hi = prep["clip"][f]
            out[f] = (float(lo), float(hi), BOX_SRC["clip"])
        elif f.endswith("_pct"):
            out[f] = (0.0, 1.0, BOX_SRC["pct"])
        elif f in ("H4_cross", "monthly"):
            out[f] = (0.0, 1.0, BOX_SRC["bin"])
        elif f == "dte":
            out[f] = (float(SCORE_DTE[0]), float(SCORE_DTE[1]), BOX_SRC["dte"])
        elif f == "moneyness":
            out[f] = (float(OTM_RANGE[0]), float(OTM_RANGE[1]), BOX_SRC["otm"])
        elif f == "H4_evr":
            out[f] = (0.0, float(max(evr_max, prep["evr_fill"])), BOX_SRC["obs"])
        else:
            raise KeyError(f"特征 {f} 没有定义取值范围")
    return out


def yhat_box(fit: dict, box: dict) -> dict:
    """线性模型 ŷ = a + Σ c_f (x_f − μ_f)/s_f 在特征盒上的上界与下界（逐特征取端点）。
    返回 max、min、每个特征能贡献的最大值 contrib_max、G4 通道（G4 或 G4 分位）的全幅度 g4_range、
    其余特征取最有利端点时 G4 需达到多少才使 ŷ = 0（g4_need，不截断；系数 ≤ 0 为 NaN）。"""
    prep = fit["prep"]
    a = float(fit["intercept"])
    cmax, cmin = {}, {}
    for f, c in zip(fit["features"], fit["coef"]):
        lo, hi, _ = box[f]
        v = [c * (lo - prep["mean"][f]) / prep["std"][f], c * (hi - prep["mean"][f]) / prep["std"][f]]
        cmax[f], cmin[f] = max(v), min(v)
    top = a + sum(cmax.values())
    g4 = "G4_pct" if "G4_pct" in cmax else "G4"
    c4 = float(dict(zip(fit["features"], fit["coef"]))[g4])
    rest = top - cmax[g4]
    need = prep["mean"][g4] + prep["std"][g4] * (-rest) / c4 if c4 > 0 else np.nan
    return {"max": float(top), "min": float(a + sum(cmin.values())), "contrib_max": cmax, "g4_feature": g4,
            "g4_coef_std": c4, "g4_range": float(cmax[g4] - cmin[g4]), "g4_need": float(need),
            "g4_box_hi": float(box[g4][1]), "intercept": a}


def model_bounds(refs: dict, t) -> dict:
    """打分年（t 所在年）两个模型的特征盒上界：{model: {Y, max, …}}。"""
    out = {}
    for m in ("own", "pooled"):
        Y, fit = fit_for(refs["fits"], m, t)
        b = yhat_box(fit, feature_box(fit, refs.get("evr_max", np.nan)))
        b["Y"] = Y
        out[m] = b
    return out


def box_phrase(bounds: dict) -> str:
    """由特征盒上界生成：(a) 在打分年是否可能成立；σ_K 经 G4 能移动 ŷ 多少。"""
    parts, reach = [], []
    for m in ("own", "pooled"):
        b = bounds[m]
        reach.append(b["max"] > 0)
        unit = " 个波动率点" if b["g4_feature"] == "G4" else ""
        need = (f"；其余特征取最有利端点时，要使 ŷ = 0，{b['g4_feature']} 须达到 {fnum(b['g4_need'])}{unit}"
                f"（特征盒上界 {fnum(b['g4_box_hi'])}{unit}）" if np.isfinite(b["g4_need"]) else
                f"；{b['g4_feature']} 系数不为正，提高 σ_K 不会使 ŷ 上升")
        parts.append(f"{MODEL_LABEL[m]}（{b['Y']} 年拟合）截距 {fnum(b['intercept'])}、ŷ 上界 {fnum(b['max'], 3)} 个波动率点；"
                     f"{b['g4_feature']} 的标准化系数 {b['g4_coef_std']:+.4f}，它在整个取值范围内最多使 ŷ 移动 "
                     f"{fnum(b['g4_range'], 3)} 个波动率点{need}")
    head = ("特征盒上界（每个特征取其范围内对 ŷ 最有利的端点：分位 [0, 1]、0/1 变量、DTE "
            f"{SCORE_DTE[0]}–{SCORE_DTE[1]} 天、K/S − 1 {OTM_RANGE[0]:.0%}–{OTM_RANGE[1]:.0%}、合并模型原值特征的训练截断界、"
            "事件波动比的面板观测范围）：" + "；".join(parts) + "。")
    if not any(reach):
        tail = ("两个模型的 ŷ 上界都 ≤ 0，而预测 T1_bid = ŷ − 半价差折算 ≤ ŷ，所以在该打分年任何报价都不能满足 (a)："
                f"current.py 与 score_quotes.py 对任何输入只会给出“{DEC_NONE}”（无持仓为“{DEC_NA}”，另有拒绝评分与不下判断的行），"
                "“卖 call”与“挂限价单”不可达。σ* 无解的原因是这个上界，不是 G4 截断或分位封顶。")
    elif all(reach):
        tail = "两个模型的 ŷ 上界都 > 0，(a) 在特征取值足够有利时可以成立。"
    else:
        ok = [MODEL_LABEL[m] for m, r in zip(("own", "pooled"), reach) if r]
        no = [MODEL_LABEL[m] for m, r in zip(("own", "pooled"), reach) if not r]
        tail = (f"{'、'.join(no)}的 ŷ 上界 ≤ 0，用它打分的报价都不能满足 (a)；{'、'.join(ok)}的上界 > 0，"
                "(a) 在特征取值足够有利时可以成立。")
    return head + tail


def g4_feature_at(row, sig, model: str, fit: dict, g4ref: G4Ref | None) -> tuple[np.ndarray, float]:
    """σ 处 σ_K 进入模型的唯一特征（本股模型 G4 分位；合并模型 G4）及其上界（分位 1；训练截断上界 clip_hi）。"""
    mid, _, vs = quote_at(row, sig)
    g4 = (mid * math.exp(row.r * row["T"]) - row.C_modelA_r) / (vs * row.S)
    if model == "own":
        return (g4ref.pct(g4) if g4ref is not None else np.full(len(g4), np.nan)), 1.0
    lo, hi = fit["prep"]["clip"].get("G4", [-np.inf, np.inf])
    return np.minimum(np.maximum(g4, lo), hi), float(hi)


def sigma_channel(row, fit: dict, g4ref: G4Ref | None, model: str, grid=SIGMA_GRID,
                  iters: int = BISECT_ITERS) -> dict:
    """σ_K 通道的饱和点：σ_K 只经 G4（或其分位）与半价差折算进入预测。sat_sigma = 网格上 G4 特征到达上界、且此后一直停在
    上界的最小 σ（在前一格点之间二分细化）；到达后 ŷ 不再随 σ 变化，预测 T1_bid 只经半价差折算变动。
    返回 sat_sigma（未饱和为 NaN）、sat_feature、sat_bound、pred_at_sat、pred_beyond_lo/hi（σ ≥ sat_sigma 的网格预测范围）、
    yhat_span（网格上 ŷ 的最大 − 最小，即 G4 通道能移动的全部幅度）。"""
    feat, bound = g4_feature_at(row, grid, model, fit, g4ref)
    at = np.isfinite(feat) & (feat >= bound - 1e-12)
    yh, hs = yhat_hs_at(row, grid, fit, g4ref)
    p = yh - hs
    out = {"sat_sigma": np.nan, "sat_feature": SAT_FEATURE[model], "sat_bound": bound, "pred_at_sat": np.nan,
           "pred_beyond_lo": np.nan, "pred_beyond_hi": np.nan,
           "yhat_span": float(np.nanmax(yh) - np.nanmin(yh)) if np.isfinite(yh).any() else np.nan}
    if not at[-1]:
        return out
    notat = np.flatnonzero(~at)
    j = int(notat[-1]) + 1 if len(notat) else 0
    sat = float(grid[j])
    if j > 0:
        lo, hi = float(grid[j - 1]), float(grid[j])
        for _ in range(iters):
            m = 0.5 * (lo + hi)
            fm, _b = g4_feature_at(row, np.array([m]), model, fit, g4ref)
            if np.isfinite(fm[0]) and fm[0] >= bound - 1e-12:
                hi = m
            else:
                lo = m
        sat = hi
    pb = p[j:]
    out.update(sat_sigma=sat, pred_at_sat=float(pred_bid_at(row, np.array([sat]), fit, g4ref)[0]),
               pred_beyond_lo=float(np.nanmin(pb)), pred_beyond_hi=float(np.nanmax(pb)))
    return out


# ================================================================== 价格路径检验
def stratum_now(ticker: str, t, e) -> dict:
    """hist_payoff.current_event 的同一规则，t 可变：d、d+1 都在 (t, e] 内 → earn2，二者之一 → earn1，都不在 → none。"""
    t, e = pd.Timestamp(t), pd.Timestamp(e)
    w = common.event_windows(ticker)
    n_ex = n_full = 0
    ev_d = None
    for r in w.itertuples():
        in_d, in_d1 = t < r.d <= e, t < r.d1 <= e
        k = int(in_d) + int(in_d1)
        if k:
            n_ex += k
            n_full += int(in_d and in_d1)
            ev_d = ev_d or r.d
    return {"n_ex": n_ex, "n_full": n_full, "stratum": hp.stratum_of(n_ex, n_full), "event_d": ev_d}


EXPOSURE = {"none": 0, "earn1": 1, "earn2": 2}
STRATUM_RULE_POINT = "点估计"
STRATUM_RULE_CROSS = "不确定按跨（估计区间内最多含财报的层）"


def cross_strata(ticker: str, t, e) -> set:
    """G7'不确定'时按'跨'处理的财报层：把估计日 d1 依次放到估计区间 [d1_lo, d1_hi] ∩ (t, e] 内的每个交易日
    （d = d1 的前一交易日），按 hist_payoff.stratum_of 得到的层的集合（d > t → earn2；d ≤ t → earn1）。"""
    t, e = pd.Timestamp(t), pd.Timestamp(e)
    w = sg.earnings_table(ticker)
    out: set = set()
    if w is None or w.empty:
        return out
    s = common.sessions()
    for r in w[w.estimated.astype(bool)].itertuples():
        days = s[(s > t) & (s <= e) & (s >= r.d1_lo) & (s <= r.d1_hi)]
        for d1 in days:
            i = int(s.searchsorted(d1))
            d = s[i - 1] if i > 0 else d1
            in_d = bool(t < d <= e)
            out.add(hp.stratum_of(1 + int(in_d), int(in_d)))
    return out


def decision_stratum(ticker: str, t, e, earn_state: str | None) -> dict:
    """价格路径检验决策用的财报层。G7 为'跨'或'不跨'：点估计层（stratum_now）。G7 为'不确定'：§3 G7 规则
    '不确定按跨处理'，与 T3 查格、H4_cross、X_EARN 一致——取点估计层与 cross_strata 中含财报最多的一层。"""
    sn = stratum_now(ticker, t, e)
    point = sn["stratum"]
    if earn_state != sg.EARN_UNCERTAIN:
        return {"point": point, "decision": point, "rule": STRATUM_RULE_POINT}
    cand = {point} | cross_strata(ticker, t, e)
    dec = max(cand, key=lambda x: EXPOSURE[x])
    return {"point": point, "decision": dec, "rule": STRATUM_RULE_CROSS}


def hedged_pnl(R: np.ndarray, TR: np.ndarray, times: np.ndarray, tau: np.ndarray, k, sig, r: float,
               prem_S, fee_S: float) -> np.ndarray:
    """历史窗口上的对冲卖方损益（占 S）。R: (n, L+1) 相对起点的收盘；TR: (n, L) adj_close 日比（含除息）；
    times: (L+1,) 距 t 的年；tau: (L,) 第 j 个收盘距到期的年；k、sig、prem_S: (M,)。返回 (n, M)。"""
    R = np.asarray(R, float)
    TR = np.asarray(TR, float)
    k = np.atleast_1d(np.asarray(k, float))
    sig = np.broadcast_to(np.atleast_1d(np.asarray(sig, float)), k.shape)
    prem_S = np.broadcast_to(np.atleast_1d(np.asarray(prem_S, float)), k.shape)
    L = R.shape[1] - 1
    Te = float(times[L])
    carry = np.exp(r * np.diff(times))
    disc = np.exp(r * (Te - times[1:]))
    base = R[:, :L] * (TR - carry[None, :]) * disc[None, :]            # (n, L)：每单位 delta 的收益
    tau = np.maximum(np.asarray(tau, float), 1e-8)
    sd = sig[:, None, None] * np.sqrt(tau)[None, None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(R[None, :, :L] / k[:, None, None]) + (r + 0.5 * sig[:, None, None] ** 2) * tau[None, None, :]) / sd
    delta = ndtr(d1)                                                  # (M, n, L)
    H = np.einsum("mnl,nl->nm", delta, base)
    payoff = np.maximum(R[:, L][:, None] - k[None, :], 0.0)
    return prem_S[None, :] * math.exp(r * Te) - fee_S - payoff + H


class PathEngine:
    """历史窗口（hist_payoff 的起点规则）与对冲损益、季度块自助、同业池。"""

    def __init__(self, asof=T0, names=PATH_POOL):
        s = common.sessions()
        self.sess = s[s <= pd.Timestamp(asof)]
        self.names = list(names)
        note_read(common.CC / "prices_daily.csv")
        cl = common.load_prices("close", self.names).reindex(self.sess)
        ad = common.load_prices("adj_close", self.names).reindex(self.sess)
        self.close = {tk: cl[tk].to_numpy(float) for tk in self.names if tk in cl}
        self.adj = {tk: ad[tk].to_numpy(float) for tk in self.names if tk in ad}
        self._frames: dict = {}

    def listing_rows(self, ticker: str) -> int:
        return int(np.isfinite(self.close.get(ticker, np.array([]))).sum())

    def frame(self, ticker: str, h: int) -> dict | None:
        key = (ticker, h)
        if key in self._frames:
            return self._frames[key]
        if ticker not in self.close or h < 1:
            self._frames[key] = None
            return None
        s, a, sess = self.close[ticker], self.adj[ticker], self.sess
        n = len(sess)
        fv = common.first_valid(ticker)
        i0 = max(int(sess.searchsorted(fv)) + hp.ENTRY_LAG, int(sess.searchsorted(hp.SAMPLE_START)))
        i = np.arange(i0, n - h)
        if not len(i):
            self._frames[key] = None
            return None
        bad = ~(np.isfinite(s) & np.isfinite(a) & (s > 0) & (a > 0))
        cb = np.r_[0, np.cumsum(bad)]
        ok = (cb[i + h + 1] - cb[i]) == 0
        if ticker == "WDC":
            ok &= ~((sess[i] < hp.WDC_SPIN) & (sess[i + h] >= hp.WDC_SPIN))
        i = i[ok]
        if not len(i):
            self._frames[key] = None
            return None
        evd = common.event_windows(ticker)
        cnt = np.cumsum(sess.isin(pd.DatetimeIndex(sorted(set(evd.d) | set(evd.d1))))).astype(int)
        cnt_d = np.cumsum(sess.isin(pd.DatetimeIndex(sorted(set(evd.d))))).astype(int)
        nex = hp.window_nex(cnt, i, h)
        nfull = hp.window_nfull(cnt_d, i, h)
        st = np.where(nex == 0, "none", np.where(nfull > 0, "earn2", "earn1"))
        idx = i[:, None] + np.arange(h + 1)[None, :]
        R = s[idx] / s[i][:, None]
        TR = a[idx[:, 1:]] / a[idx[:, :-1]]
        X = np.diff(np.log(R), axis=1)                                   # 日对数价格收益
        sig0 = vol.sigma_series(ticker, vol.xi_sigma_h(h)).reindex(sess, method="ffill").to_numpy(float)[i]
        f = {"i": i, "dates": sess[i], "q": hp.quarter_code(sess[i]), "stratum": st, "R": R, "TR": TR, "X": X,
             "Qd": np.log(TR) - X, "sig0": sig0}
        self._frames[key] = f
        return f

    def paths(self, ticker: str, h: int, target_sigma: float | None) -> dict | None:
        """target_sigma = None：原始窗口。否则按 σ̂ 标准化（同业池用）：每个窗口的日对数价格收益乘以
        target_sigma / σ̂_{起点}（σ̂ 为 cc14 选定方法 F5，预测期按 vol.xi_sigma_h(h)），股息收益不变；σ̂ 缺失的窗口剔除。"""
        f = self.frame(ticker, h)
        if f is None or target_sigma is None:
            return f
        key = (ticker, h, round(float(target_sigma), 12))
        if key in self._frames:
            return self._frames[key]
        sc = target_sigma / f["sig0"]
        ok = np.isfinite(sc) & (sc > 0)
        if not ok.any():
            self._frames[key] = None
            return None
        Xs = f["X"][ok] * sc[ok][:, None]
        R = np.exp(np.concatenate([np.zeros((int(ok.sum()), 1)), np.cumsum(Xs, axis=1)], axis=1))
        g = {"i": f["i"][ok], "dates": f["dates"][ok], "q": f["q"][ok], "stratum": f["stratum"][ok], "R": R,
             "TR": np.exp(Xs + f["Qd"][ok]), "scale": sc[ok]}
        self._frames[key] = g
        return g

    @staticmethod
    def rng(*key) -> np.random.Generator:
        return np.random.default_rng([PATH_SEED, zlib.crc32("|".join(map(str, key)).encode())])

    def stats(self, names: list[str], h: int, times, tau, k, sig, prem_S, fee_S: float, r: float,
              stratum: str | None, key: tuple, ci: bool = True, target_sigma: float | None = None) -> dict:
        """names 只有一个 → 单名季度块均值；多个 → 名字等权合并（同一批季度抽样）。stratum = None 为全部层。
        target_sigma 不为 None 时窗口按 σ̂ 标准化（见 paths）。返回 mean (M,)、lo、hi、boot (B, M)、n、blocks、n_names。"""
        parts, n, rvs = [], 0, []
        for tk in names:
            f = self.paths(tk, h, target_sigma)
            if f is None:
                continue
            m = np.ones(len(f["i"]), bool) if stratum is None else (f["stratum"] == stratum)
            if not m.any():
                continue
            X = hedged_pnl(f["R"][m], f["TR"][m], times, tau, k, sig, r, prem_S, fee_S)
            parts.append((f["q"][m], X))
            n += int(m.sum())
            lr = np.log(f["R"][m])
            rvs.append(np.sqrt(np.mean(np.diff(lr, axis=1) ** 2, axis=1) * 252.0))
        M = len(np.atleast_1d(k))
        empty = {"mean": np.full(M, np.nan), "lo": np.full(M, np.nan), "hi": np.full(M, np.nan), "boot": None,
                 "n": 0, "blocks": 0, "n_names": 0}
        if not parts:
            return empty
        rg = self.rng(*key, stratum or "all")
        if len(names) == 1:
            q, X = parts[0]
            point, boot, Q = hp.block_means(q, X, rg)
            nn = 1
        else:
            res = hp.pooled_means(parts, rg)
            if res is None:
                return empty
            point, boot, Q, nn = res
        lo = np.full(M, np.nan)
        hi = np.full(M, np.nan)
        if ci and Q >= hp.MIN_BLOCKS:
            for j in range(M):
                lo[j], hi[j] = hp.ci_of(boot[:, j])
        return {"mean": np.asarray(point, float), "lo": lo, "hi": hi, "boot": boot, "n": n, "blocks": int(Q),
                "n_names": int(nn), "rv_median": float(np.median(np.concatenate(rvs))) if rvs else np.nan}


def path_inputs(t, expiry) -> dict:
    """今天到到期的交易日历：times（距 t 的年）、tau（第 j 个收盘距到期的年）、h。"""
    t, e = pd.Timestamp(t), pd.Timestamp(expiry)
    es = bp.last_session_le(e)
    s = common.sessions()
    days = s[(s >= t) & (s <= es)]
    if len(days) == 0 or days[0] != t:
        days = pd.DatetimeIndex([t]).append(s[(s > t) & (s <= es)])
    times = (days - t).days.values / 365.0
    tau = (e - days[:-1]).days.values / 365.0
    return {"days": days, "times": times, "tau": tau, "h": int(len(days) - 1), "e_session": es}


def solve_path_sigma(fn, M: int, lo: float = SIGMA_LO, hi: float = SIGMA_HI, iters: int = ROOT_ITERS,
                     tol: float = ROOT_TOL) -> tuple[np.ndarray, np.ndarray]:
    """逐行权价求 fn(σ) = 0（Illinois 法，向量化）。fn: (M,) σ → (M,) 值。
    返回 (σ, flag)：flag ∈ 有解 / 下界已满足 / 无解 / 无样本。"""
    a = np.full(M, lo)
    b = np.full(M, hi)
    fa = np.asarray(fn(a), float)
    fb = np.asarray(fn(b), float)
    flag = np.full(M, "有解", dtype=object)
    root = np.full(M, np.nan)
    nan = ~(np.isfinite(fa) & np.isfinite(fb))
    flag[nan] = "无样本"
    low = ~nan & (fa >= 0)
    flag[low] = "下界已满足"
    root[low] = lo
    none = ~nan & ~low & (fb < 0)
    flag[none] = "无解"
    act = ~nan & ~low & ~none
    side = np.zeros(M, int)
    c_prev = np.full(M, np.nan)
    for _ in range(iters):
        if not act.any():
            break
        c = np.where(act, (a * fb - b * fa) / np.where(act, fb - fa, 1.0), a)
        c = np.clip(c, np.minimum(a, b), np.maximum(a, b))
        fc = np.asarray(fn(np.where(act, c, a)), float)
        fc = np.where(act, fc, 0.0)
        pos = act & (fc >= 0)
        neg = act & (fc < 0)
        # 根在 [a, c]
        b = np.where(pos, c, b)
        fb = np.where(pos, fc, fb)
        fa = np.where(pos & (side == 1), fa / 2, fa)
        # 根在 [c, b]
        a = np.where(neg, c, a)
        fa = np.where(neg, fc, fa)
        fb = np.where(neg & (side == -1), fb / 2, fb)
        side = np.where(pos, 1, np.where(neg, -1, side))
        done = act & ((np.abs(b - a) < tol) | (np.abs(c - c_prev) < tol) | (np.abs(fc) < 1e-10))
        c_prev = np.where(act, c, c_prev)
        root = np.where(done, np.where(pos, c, np.where(neg, c, root)), root)
        act &= ~done
    root = np.where(act, 0.5 * (a + b), root)
    return root, flag


def path_check(engine: PathEngine, ticker: str, t, expiry, g: pd.DataFrame, r: float, short_listing: bool,
               roots: bool = True, earn_state: str | None = None) -> list[dict]:
    """同一到期的一组合约 g（需 strike、bid、mid、sigma_K、S、div_pv、T、vega_S）：本名（及需要时同业池）按决策财报层
    （decision_stratum：G7'不确定'按跨）、点估计层（与决策层不同时）与全部层的对冲卖方损益；决策用基准 = 本名决策层季度块 ≥ 8
    且不是上市不足 1 年 → 本名，否则同业池。earn_state = 该到期的 G7 三态（None 按点估计）。返回每张一个 dict。"""
    t, e = pd.Timestamp(t), pd.Timestamp(expiry)
    P = path_inputs(t, e)
    h, times, tau = P["h"], P["times"], P["tau"]
    S = float(g.S.iloc[0])
    k = g.strike.to_numpy(float) / S
    sig0 = g.sigma_K.to_numpy(float)
    bidS = g.bid.to_numpy(float) / S
    midS = g.mid.to_numpy(float) / S
    feeS = FEE / S
    vS = g.vega_S.to_numpy(float)
    ds = decision_stratum(ticker, t, e, earn_state)
    cur, point = ds["decision"], ds["point"]
    strata = [("同层", cur)] + ([("点估计层", point)] if point != cur else []) + [("全部", None)]
    key = (ticker, str(e.date()))
    res = {}
    own_names = [] if short_listing else [ticker]
    tgt = vol.sigma_hat(ticker, t, vol.xi_sigma_h(h))
    tgt = float(tgt) if np.isfinite(tgt) and tgt > 0 else None
    tsig = {"本名": None, "同业池": tgt, SCALED_OWN: tgt}
    for basis, names in (("本名", own_names), (SCALED_OWN, own_names if tgt is not None else []), ("同业池", PATH_POOL)):
        if basis == "同业池":
            ob = res.get(("本名", "同层"))
            if not short_listing and ob is not None and ob[0]["blocks"] >= hp.MIN_BLOCKS:
                break
        if not names:
            continue
        for sl, stv in strata:
            sb = engine.stats(names, h, times, tau, k, sig0, bidS, feeS, r, stv, key + (basis, "bid"),
                              target_sigma=tsig[basis])
            sm = engine.stats(names, h, times, tau, k, sig0, midS, feeS, r, stv, key + (basis, "mid"),
                              target_sigma=tsig[basis])
            res[(basis, sl)] = (sb, sm)
    own_same = res.get(("本名", "同层"))
    use = "本名" if (own_same is not None and own_same[0]["blocks"] >= hp.MIN_BLOCKS and not short_listing) else "同业池"
    if (use, "同层") not in res:
        use = "本名" if ("本名", "同层") in res else use
    M = len(k)
    Sx = S - g.div_pv.to_numpy(float)
    Kk = g.strike.to_numpy(float)
    Tt = g["T"].to_numpy(float)
    c0 = sg.bs_call(Sx, Kk, Tt, r, sig0)

    def prem_at(sv):
        return bidS + (sg.bs_call(Sx, Kk, Tt, r, sv) - c0) / S

    def path_roots(basis: str) -> tuple:
        """basis 窗口（同一决策财报层）上历史对冲损益均值 = 0 与 CI 下限 = 0 的 σ_K。"""
        rm, rl_ = np.full(M, np.nan), np.full(M, np.nan)
        fm, fl = np.full(M, "未计算", dtype=object), np.full(M, "未计算", dtype=object)
        if not roots or (basis, "同层") not in res or res[(basis, "同层")][0]["n"] == 0:
            return rm, fm, rl_, fl
        names = PATH_POOL if basis == "同业池" else own_names

        def f_mean(sv):
            return engine.stats(names, h, times, tau, k, sv, prem_at(sv), feeS, r, cur, key + (basis, "bid"), ci=False,
                                target_sigma=tsig[basis])["mean"]

        def f_lo(sv):
            return engine.stats(names, h, times, tau, k, sv, prem_at(sv), feeS, r, cur, key + (basis, "bid"),
                                target_sigma=tsig[basis])["lo"]

        rm, fm = solve_path_sigma(f_mean, M)
        if res[(basis, "同层")][0]["blocks"] >= hp.MIN_BLOCKS:
            rl_, fl = solve_path_sigma(f_lo, M)
        else:
            fl[:] = "无 CI"
        return rm, fm, rl_, fl

    root_mean, flag_mean, root_lo, flag_lo = path_roots(use)
    sroot_mean, sflag_mean, sroot_lo, sflag_lo = path_roots(SCALED_OWN)
    rows = []
    for j in range(M):
        base = {"ticker": ticker, "expiry": e, "strike": float(g.strike.iloc[j]), "h": h, "earn_state": earn_state,
                "stratum_now": cur, "stratum_label": hp.STRATUM_SHORT[cur], "stratum_point": point,
                "stratum_point_label": hp.STRATUM_SHORT[point], "stratum_rule": ds["rule"],
                "decision_basis": use, "short_listing": short_listing,
                "pool_target_sigma": tgt if tgt is not None else np.nan}
        for (basis, sl), (sb, sm) in res.items():
            rec = dict(base)
            rec["rv_windows_median"] = sb.get("rv_median", np.nan)
            rec.update({"basis": basis, "pool_scaled": bool(basis in ("同业池", SCALED_OWN) and tgt is not None),
                        "strata": sl, "stratum": {"同层": cur, "点估计层": point}.get(sl, "all"),
                        "n_windows": sb["n"], "n_blocks": sb["blocks"], "n_names": sb["n_names"],
                        "pnl_bid_S": sb["mean"][j], "pnl_bid_S_lo": sb["lo"][j], "pnl_bid_S_hi": sb["hi"][j],
                        "pnl_mid_S": sm["mean"][j], "pnl_mid_S_lo": sm["lo"][j], "pnl_mid_S_hi": sm["hi"][j],
                        "pnl_bid_vol": sb["mean"][j] / vS[j], "pnl_bid_vol_lo": sb["lo"][j] / vS[j],
                        "pnl_bid_vol_hi": sb["hi"][j] / vS[j], "pnl_mid_vol": sm["mean"][j] / vS[j],
                        "flag": hp.cell_flag(sb["n"], sb["blocks"]),
                        "is_decision_row": bool(basis == use and sl == "同层")})
            if rec["is_decision_row"]:
                rec.update({"sigma_path_mean0": root_mean[j], "sigma_path_mean0_flag": flag_mean[j],
                            "sigma_path_ci0": root_lo[j], "sigma_path_ci0_flag": flag_lo[j]})
            if basis == SCALED_OWN and sl == "同层":
                rec.update({"sigma_path_mean0": sroot_mean[j], "sigma_path_mean0_flag": sflag_mean[j],
                            "sigma_path_ci0": sroot_lo[j], "sigma_path_ci0_flag": sflag_lo[j]})
            rows.append(rec)
    return rows


# ================================================================== 三选一（纯函数）
def decide(*, applicable: bool, scope: str, list_code: str = "", model: str = "", pred_bid: float = np.nan,
           top30: dict | None = None, path_ci_lo: float = np.nan, path_has_ci: bool = False,
           t3_flag: str = "", t3_borrowed: bool = False, cross: bool = False, ticker: str = "",
           cap_ratio20: float = np.nan, short_listing: bool = False) -> tuple[str, list[str]]:
    """§5 三选一。返回 (判断, 理由代码列表)。无持仓 → "不适用备兑"（优先）；不下判断的行返回 scope 本身
    （只列不判 / 超出期权回测期限）。"""
    codes: list[str] = []
    if not applicable:
        extra = [list_code] if scope == SCOPE_LIST and list_code else (["S_LONG"] if scope == SCOPE_LONG else [])
        return DEC_NA, ["N_NOPOS"] + extra
    if scope == SCOPE_LIST:
        return SCOPE_LIST, [list_code] if list_code else []
    if scope == SCOPE_LONG:
        return SCOPE_LONG, ["S_LONG"]
    # (a)
    if model == "":
        a_ok = False
        codes.append("A_NOPRED")
    else:
        a_ok = bool(np.isfinite(pred_bid) and pred_bid > 0)
        if not a_ok:
            codes.append("A_PRED")
        if model == "own":
            tp = top30 or {}
            if not tp.get("ok", False):
                a_ok = False
                codes.append("A_HIST")
            elif not (np.isfinite(pred_bid) and tp.get("frac_below", np.nan) >= 1 - TOP_SHARE - 1e-12):
                a_ok = False
                codes.append("A_TOP30")
        else:
            codes.append("X_BORROW_MODEL")
            if not path_has_ci or not np.isfinite(path_ci_lo):
                a_ok = False
                codes.append("A_PATH_NA")
            elif not path_ci_lo > 0:
                a_ok = False
                codes.append("A_PATH")
    # (b)
    if t3_flag == "":
        b_ok = False
        codes.append("B_NA")
    else:
        b_ok = t3_flag != "LMT 显著"
        if not b_ok:
            codes.append("B_LMT")
    # (c)
    if cap_ratio20 is None or np.isnan(cap_ratio20):
        c_ok = False
        codes.append("C_OI_NA")
    else:
        c_ok = cap_ratio20 <= CAP_SHARE + 1e-12
        if not c_ok:
            codes.append("C_CAP")
    if cross:
        codes.append("X_EARN")
    if ticker == "INTC":
        codes.append("X_INTC")
    if t3_borrowed:
        codes.append("X_BORROW_T3")
    if short_listing:
        codes.append("X_SHORT")
    if a_ok and b_ok and c_ok:
        return DEC_SELL, codes
    if a_ok and not b_ok:
        return DEC_LMT, codes
    return DEC_NONE, codes


def reason_text(codes) -> str:
    return "；".join(REASONS.get(c, c) for c in codes)


# ================================================================== 单名编排
T3_EMPTY = {"t3_flag": "", "t3_source": "", "t3_mean": np.nan, "t3_ci_lo": np.nan, "t3_ci_hi": np.nan, "t3_n_blocks": 0,
            "t3_level": "", "t3_kind": "", "t3_cc_wording_ok": False, "t3_wording": "无 T3 格"}


def t3_wording(flag: str, kind: str, cc_ok: bool) -> str:
    """§6 用语：名字层面的格一律标“探索”；“CC 显著”（卖 call 比挂单更划算）只在 cc_wording_ok（CI 不含 0、三段中至少两段
    同号、持仓组同号）时照写，否则写“CI 下限 > 0（未满足 §6 措辞条件）”。没有格 → “无 T3 格”。"""
    if not isinstance(flag, str) or flag == "":
        return "无 T3 格"
    txt = flag
    if flag == "CC 显著" and not bool(cc_ok):
        txt = "CI 下限 > 0（未满足 §6 措辞条件）"
    return ("探索：" + txt) if kind == "名字" else txt


def t3_cell(lk: pd.DataFrame, ticker: str, dte: float, moneyness: float, cross: bool,
            t3m: pd.DataFrame | None = None) -> dict:
    """rule.t3_lookup 查格；t3m（t3_matrix，索引 level × dte_bin × otm_bin × earn）给出该格的层级（名字 / 组）与
    §6 措辞条件 cc_wording_ok。"""
    db = sg.dte_bin([dte])[0]
    ob = sg.otm_bin([moneyness])[0]
    earn = "跨" if cross else "不跨"
    m = lk[(lk.ticker == ticker) & (lk.dte_bin == db) & (lk.otm_bin == ob) & (lk.earn == earn)]
    base = {"t3_dte_bin": db, "t3_otm_bin": ob, "t3_earn": earn}
    if m.empty:
        return {**base, **T3_EMPTY}
    r = m.iloc[0]
    level = "合并" if r.source == "合并（借用）" else str(r.source)
    kind, cc_ok = ("组" if level == "合并" else "名字"), False
    if t3m is not None and (level, db, ob, earn) in t3m.index:
        x = t3m.loc[(level, db, ob, earn)]
        x = x.iloc[0] if isinstance(x, pd.DataFrame) else x
        kind, cc_ok = str(x.kind), bool(x.cc_wording_ok)
    return {**base, "t3_flag": r.flag, "t3_source": r.source, "t3_mean": r.T3_mean, "t3_ci_lo": r.ci_lo,
            "t3_ci_hi": r.ci_hi, "t3_n_blocks": int(r.n_blocks), "t3_level": level, "t3_kind": kind,
            "t3_cc_wording_ok": cc_ok, "t3_wording": t3_wording(r.flag, kind, cc_ok)}


def capacity(pos: pd.DataFrame, ticker: str, oi: float) -> dict:
    out = {}
    for cv, col in COVER_COLS.items():
        need = float(pos.loc[ticker, col]) if ticker in pos.index else np.nan
        ratio = need / oi if (np.isfinite(oi) and oi > 0) else (np.inf if (np.isfinite(oi) and need > 0) else np.nan)
        out[f"need_{cv}"] = need
        out[f"ratio_{cv}"] = ratio
        out[f"cap_{cv}"] = ("持仓量未知" if not np.isfinite(ratio) and not np.isinf(ratio)
                            else ("容量不足" if ratio > CAP_SHARE + 1e-12 else "够"))
    return out


def day_context(ticker: str, t, chain: pd.DataFrame, S: float, r: float, refs: dict, dte_range=LIST_DTE,
                short_listing: bool | None = None) -> tuple[dict, pd.DataFrame]:
    """signals.score_snapshot + 上市不足 1 年的置空规则（G8、G9、s、G7 事件波动比）。"""
    day, cand = sg.score_snapshot(ticker, t, chain, S=S, r=r, dte_range=dte_range, ref_chainday=refs["chainday"],
                                  ref_alldays=refs["alldays"])
    if short_listing is None:
        short_listing = int(day.get("listing_rows", 0)) < sg.LISTING_MIN_ROWS
    day["short_listing"] = bool(short_listing)
    if short_listing:
        for k in ("G8_ret5", "G8_ret21", "G8_dd252", "G9", "jump_s", "G7_evratio"):
            day[k] = np.nan
    return day, cand


def score_contracts(ticker: str, t, cand: pd.DataFrame, day: dict, refs: dict, engine: PathEngine,
                    oi: pd.Series | None = None, volume: pd.Series | None = None, sigma_star: bool = True,
                    path_roots: bool = True) -> tuple[pd.DataFrame, list[dict]]:
    """候选行（signals.candidates + contract_signals 的列）→ 预测、门槛、T3、容量、价格路径、判断、σ*。
    oi、volume 与 cand 同索引。返回（合约表, 价格路径行）。current.py 与 score_quotes.py 共用。"""
    t = pd.Timestamp(t)
    df = cand.copy()
    df["S"] = float(day["S"])
    df["r"] = float(day["r"])
    df = model_frame(df, day, t)
    df["open_interest"] = oi.values if oi is not None else np.nan
    df["volume"] = volume.values if volume is not None else np.nan
    in_score = ((df.dte >= SCORE_DTE[0]) & (df.dte <= SCORE_DTE[1])).to_numpy()
    own_ok = own_history(refs["own"], ticker, t.year)
    which = choose_model(df, own_ok)
    which = np.where(in_score, which, "")
    yhat, pbid, years = predict_rows(df, which, refs["fits"], t)
    df["model"] = which
    df["model_label"] = [MODEL_LABEL[m] if s else "—" for m, s in zip(which, in_score)]
    df["model_year"] = [years.get(m, np.nan) if m else np.nan for m in which]
    df["own_history"] = own_ok
    df["yhat_mid_vol"] = yhat
    df["pred_T1_bid_vol"] = pbid
    short = bool(day.get("short_listing", False))
    pos = refs["pos"]
    applicable = bool(ticker in pos.index and float(pos.loc[ticker, "shares_13f"]) > 0)
    g4ref = G4Ref(refs["alldays"], ticker, t) if (which == "own").any() else None
    bounds = model_bounds(refs, t)
    # 价格路径（每个到期一组）
    prow: list[dict] = []
    pmap, smap = {}, {}
    pt_map = {}
    for e, g in df.groupby("expiry", sort=True):
        st_col = "G7_state_asof" if "G7_state_asof" in g else ("G7_state" if "G7_state" in g else None)
        est = str(g[st_col].iloc[0]) if st_col else None
        rows = path_check(engine, ticker, t, e, g, float(day["r"]), short, roots=path_roots, earn_state=est)
        prow += rows
        for rr in rows:
            if rr["is_decision_row"]:
                pmap[(pd.Timestamp(e), rr["strike"])] = rr
        for rr in rows:
            kk = (pd.Timestamp(e), rr["strike"])
            if kk in pmap and rr["basis"] == pmap[kk]["basis"] and rr["strata"] in ("同层", "点估计层"):
                # 点估计层：与决策层不同时取'点估计层'行，否则就是决策行
                if rr["strata"] == "点估计层" or kk not in pt_map:
                    pt_map[kk] = rr
            if rr["basis"] == SCALED_OWN and rr["strata"] == "同层":
                smap[(pd.Timestamp(e), rr["strike"])] = rr
    recs = []
    for i, row in df.reset_index(drop=True).iterrows():
        rec = {}
        cross = bool(row.G7_cross_eff_asof)
        scope = SCOPE_SCORE if in_score[i] else SCOPE_LONG
        # 门槛
        tp = {"n": 0, "thr": np.nan, "ok": False, "frac_below": np.nan, "source": ""}
        if row.model == "own":
            hist, src = top30_history(refs, ticker, t, float(row.moneyness))
            tp = top30_threshold(hist)
            tp["frac_below"] = frac_below(hist, row.pred_T1_bid_vol)
            tp["source"] = src
        rec.update({"top30_n": tp["n"], "top30_thr": tp["thr"], "top30_frac_below": tp["frac_below"],
                    "top30_source": tp["source"]})
        c3 = t3_cell(refs["t3"], ticker, row.dte, row.moneyness, cross, refs.get("t3m")) if in_score[i] else \
            {"t3_dte_bin": "", "t3_otm_bin": sg.otm_bin([row.moneyness])[0], "t3_earn": "跨" if cross else "不跨",
             **T3_EMPTY}
        rec.update(c3)
        cap = capacity(pos, ticker, float(row.open_interest) if np.isfinite(row.open_interest) else np.nan)
        rec.update(cap)
        pr = pmap.get((pd.Timestamp(row.expiry), float(row.strike)), {})
        ps = smap.get((pd.Timestamp(row.expiry), float(row.strike)), {})
        rec.update({"sigma_path_scaled_mean0": ps.get("sigma_path_mean0", np.nan),
                    "sigma_path_scaled_mean0_flag": ps.get("sigma_path_mean0_flag", "无本名窗口"),
                    "sigma_path_scaled_ci0": ps.get("sigma_path_ci0", np.nan),
                    "sigma_path_scaled_ci0_flag": ps.get("sigma_path_ci0_flag", "无本名窗口")})
        rec.update({"path_scaled_pnl_bid_S": ps.get("pnl_bid_S", np.nan), "path_scaled_ci_lo": ps.get("pnl_bid_S_lo", np.nan),
                    "path_scaled_blocks": ps.get("n_blocks", 0), "path_target_sigma": ps.get("pool_target_sigma",
                                                                                         pr.get("pool_target_sigma", np.nan))})
        pp = pt_map.get((pd.Timestamp(row.expiry), float(row.strike)), {})
        rec.update({"path_stratum_rule": pr.get("stratum_rule", ""),
                    "path_stratum_point": pp.get("stratum_point_label", pr.get("stratum_point_label", "")),
                    "path_pnl_bid_S_point": pp.get("pnl_bid_S", np.nan), "path_ci_lo_point": pp.get("pnl_bid_S_lo", np.nan)})
        rec.update({"path_basis": pr.get("decision_basis", ""), "path_stratum": pr.get("stratum_label", ""),
                    "path_n": pr.get("n_windows", 0), "path_blocks": pr.get("n_blocks", 0),
                    "path_n_names": pr.get("n_names", 0), "path_rv_median": pr.get("rv_windows_median", np.nan),
                    "path_pool_scaled": pr.get("pool_scaled", False),
                    "path_pnl_bid_S": pr.get("pnl_bid_S", np.nan), "path_ci_lo": pr.get("pnl_bid_S_lo", np.nan),
                    "path_ci_hi": pr.get("pnl_bid_S_hi", np.nan), "path_pnl_bid_vol": pr.get("pnl_bid_vol", np.nan),
                    "sigma_path_mean0": pr.get("sigma_path_mean0", np.nan),
                    "sigma_path_mean0_flag": pr.get("sigma_path_mean0_flag", ""),
                    "sigma_path_ci0": pr.get("sigma_path_ci0", np.nan),
                    "sigma_path_ci0_flag": pr.get("sigma_path_ci0_flag", "")})
        has_ci = bool(np.isfinite(rec["path_ci_lo"]))
        dec, codes = decide(applicable=applicable, scope=scope, model=row.model, pred_bid=row.pred_T1_bid_vol,
                            top30=tp, path_ci_lo=rec["path_ci_lo"], path_has_ci=has_ci, t3_flag=c3["t3_flag"],
                            t3_borrowed=c3["t3_source"] == "合并（借用）", cross=cross, ticker=ticker,
                            cap_ratio20=cap["ratio_20"], short_listing=short)
        rec.update({"scope": scope, "decision": dec, "action": ACTION.get(dec, ""), "reason_codes": "|".join(codes),
                    "reason_text": reason_text(codes)})
        # σ*
        rec.update({"sigma_star": np.nan, "sigma_star_flag": "", "pred_bid_max": np.nan, "sigma_at_max": np.nan,
                    "sigma_star30": np.nan, "sigma_star30_flag": "", "sat_sigma": np.nan, "sat_feature": "",
                    "sat_bound": np.nan, "pred_at_sat": np.nan, "pred_beyond_lo": np.nan, "pred_beyond_hi": np.nan,
                    "yhat_span": np.nan,
                    "yhat_box_max": bounds[row.model]["max"] if row.model in bounds else np.nan})
        if sigma_star and row.model in ("own", "pooled"):
            Y, fit = fit_for(refs["fits"], row.model, t)
            ref = g4ref if row.model == "own" else None
            fn = (lambda s, _row=row, _fit=fit, _ref=ref: pred_bid_at(_row, s, _fit, _ref))
            b0 = breakeven_sigma(fn, 0.0)
            ch = sigma_channel(row, fit, ref, row.model)
            rec.update(ch)
            gap = -float(row.pred_T1_bid_vol)
            rec.update({"sigma_star": b0["sigma"],
                        "sigma_star_flag": ss_flag(b0["flag"], ch["sat_sigma"], ch["yhat_span"], gap,
                                                   rec["yhat_box_max"], 0.0),
                        "pred_bid_max": b0["fmax"], "sigma_at_max": b0["sigma_at_max"]})
            if row.model == "own":
                if tp["ok"]:
                    b3 = breakeven_sigma(fn, max(float(tp["thr"]), 0.0))
                    rec.update({"sigma_star30": b3["sigma"],
                                "sigma_star30_flag": ss_flag(b3["flag"], ch["sat_sigma"], ch["yhat_span"],
                                                             max(float(tp["thr"]), 0.0) + gap, rec["yhat_box_max"],
                                                             max(float(tp["thr"]), 0.0))})
                else:
                    rec["sigma_star30_flag"] = "历史不足"
            else:
                rec["sigma_star30_flag"] = "借用同业模型：门槛改为价格路径 CI 下限 > 0"
        recs.append(rec)
    out = pd.concat([df.reset_index(drop=True), pd.DataFrame(recs)], axis=1)
    return out, prow


# ================================================================== 主流程
BE_COLS = ["ticker", "label", "valid_until", "chain_source", "quote_source", "expiry", "e_session", "dte", "N_sessions", "monthly",
           "strike", "moneyness", "otm_bin", "dte_bin", "S", "bid", "ask", "mid", "spread", "sigma_K", "sigma_src",
           "T4", "t3_dte_bin", "t3_otm_bin", "t3_earn", "t3_flag", "t3_source", "t3_level", "t3_kind", "t3_cc_wording_ok",
           "t3_wording", "t3_mean", "t3_ci_lo", "t3_ci_hi",
           "sigma_P_G4", "sigma_P21", "G3", "G1", "earn_next_d", "earn_state", "earn_estimated", "open_interest",
           "volume", "need_20", "ratio_20", "cap_20", "need_30", "ratio_30", "cap_30", "scope", "model_label",
           "model_year", "pred_T1_bid_vol", "sigma_star", "sigma_star_flag", "pred_bid_max", "sigma_at_max",
           "top30_source", "top30_n", "top30_thr", "top30_frac_below", "sigma_star30", "sigma_star30_flag",
           "sat_feature", "sat_bound", "sat_sigma", "pred_at_sat", "pred_beyond_lo", "pred_beyond_hi", "yhat_span",
           "path_basis", "path_pool_scaled", "path_stratum", "path_stratum_rule", "path_stratum_point",
           "path_pnl_bid_S_point", "path_ci_lo_point", "path_n", "path_blocks", "path_rv_median", "path_pnl_bid_S", "path_ci_lo", "path_ci_hi",
           "path_pnl_bid_vol", "path_target_sigma", "path_scaled_pnl_bid_S", "path_scaled_ci_lo", "path_scaled_blocks",
           "sigma_path_mean0", "sigma_path_mean0_flag", "sigma_path_ci0", "sigma_path_ci0_flag",
           "sigma_path_scaled_mean0", "sigma_path_scaled_mean0_flag", "sigma_path_scaled_ci0", "sigma_path_scaled_ci0_flag",
           "yhat_box_max", "G4", "G4_pct", "G6", "G6_pct", "decision", "action", "reason_codes", "reason_text", "list_code"]
DEC_COLS = ["ticker", "label", "quote_source", "expiry", "dte", "strike", "moneyness", "bid", "ask", "sigma_K", "scope",
            "model_label",
            "pred_T1_bid_vol", "sigma_star_flag", "top30_n", "top30_frac_below", "earn_state", "path_basis", "path_stratum",
            "path_stratum_point", "path_ci_lo", "path_ci_lo_point", "path_scaled_ci_lo", "sigma_path_mean0",
            "sigma_path_scaled_mean0", "yhat_box_max", "t3_flag", "t3_source", "t3_kind", "t3_cc_wording_ok", "t3_wording",
            "t3_earn", "T4", "t3_mean", "open_interest", "ratio_20", "decision", "action", "reason_codes", "reason_text"]
DAY_COLS = ["ticker", "t", "S", "r", "chain_source", "chain_path", "G1", "G1_pct", "G1_ex", "G3", "G3_pct", "G3_inc",
            "G5", "G7_evratio", "sigma_P21", "jump_s", "G8_ret5", "G8_ret21", "G8_dd252", "G9", "G10", "listing_rows",
            "short_listing", "earn_next_d", "earn_next_estimated", "earn_days_to", "own_history", "qc", "parity_dev"]


SRC_DOLT = "DoltHub"
SRC_CBOE = "Cboe 快照"
SRC_FILL = "Cboe 补充（DoltHub 缺此合约）"
IV_MID_TOL = 0.05          # 抄录 IV 与 mid 反解 IV 之差的上限（5 个波动率点；score_quotes.py 与链对照共用）
IV_RANGE = (0.01, 4.00)    # 抄录 IV 的合理范围（1%–400%）


def keys_of(df: pd.DataFrame) -> set:
    """（到期, 行权价）集合。"""
    if df is None or not len(df):
        return set()
    return set(zip(pd.to_datetime(df.expiry), df.strike.astype(float)))


def in_keys(df: pd.DataFrame, keys: set) -> np.ndarray:
    return np.array([(pd.Timestamp(e), float(k)) in keys for e, k in zip(df.expiry, df.strike)], bool)


def iv_mid_gap(chain: pd.DataFrame | None, ticker: str, t, S: float, r: float) -> dict:
    """链上候选（DTE 25–70）中，链上 IV 与 mid 反解 IV 之差超过 IV_MID_TOL 的张数（score_quotes.py 的 R_IV_MID 同一口径）。"""
    if chain is None:
        return {"n": 0, "n_gap": 0, "max_gap": np.nan}
    c, _ = sg.candidates(chain, t, S, r, ticker=ticker, dte_range=LIST_DTE)
    if c.empty:
        return {"n": 0, "n_gap": 0, "max_gap": np.nan}
    d = (c.iv_chain - c.iv_mid).abs()
    return {"n": int(np.isfinite(d).sum()), "n_gap": int((d > IV_MID_TOL + 1e-12).sum()),
            "max_gap": float(d.max()) if np.isfinite(d).any() else np.nan}


def score_block(ticker: str, t, chain: pd.DataFrame, cp: pd.DataFrame, S: float, r: float, refs: dict,
                engine: PathEngine, only: set | None = None) -> dict:
    """一张链上的列出、候选打分与只列不判（信号全部由这张链计算）。only 给定时只保留这些（到期, 行权价）。"""
    lst = listing(chain, cp, t, S)
    day, cand = day_context(ticker, t, chain, S, r, refs)
    if only is not None:
        lst = lst[in_keys(lst, only)].reset_index(drop=True)
        if len(cand):
            cand = cand[in_keys(cand, only)].reset_index(drop=True)
    key = lst.set_index(["expiry", "strike"])
    if len(cand):
        idx = pd.MultiIndex.from_arrays([pd.to_datetime(cand.expiry), cand.strike.astype(float)])
        oi = pd.Series(key.open_interest.reindex(idx).values, index=cand.index)
        vo = pd.Series(key.volume.reindex(idx).values, index=cand.index)
        sc, prow = score_contracts(ticker, t, cand, day, refs, engine, oi, vo)
    else:
        sc, prow = pd.DataFrame(), []
    lo = lst[~in_keys(lst, keys_of(sc))].copy() if len(lst) else lst.copy()
    if len(lo):
        lo["list_code"] = [list_reason(x) for x in lo.itertuples()]
        lo["scope"] = SCOPE_LIST
        appl = bool(ticker in refs["pos"].index and float(refs["pos"].loc[ticker, "shares_13f"]) > 0)
        dd = [decide(applicable=appl, scope=SCOPE_LIST, list_code=c) for c in lo.list_code]
        lo["decision"] = [d for d, _ in dd]
        lo["action"] = [ACTION[d] for d, _ in dd]
        lo["reason_codes"] = ["|".join(c) for _, c in dd]
        lo["reason_text"] = [reason_text(c) for _, c in dd]
        lo["sigma_K"] = lo.implied_volatility
        lo["mid"] = 0.5 * (lo.bid + lo.ask)
        lo["spread"] = (lo.ask - lo.bid) / lo["mid"]
        lo["otm_bin"] = sg.otm_bin(lo.moneyness.values)
        lo["model_label"] = "—"
        pos = refs["pos"]
        caps = [capacity(pos, ticker, float(o) if np.isfinite(o) else np.nan) for o in lo.open_interest]
        lo = pd.concat([lo.reset_index(drop=True), pd.DataFrame(caps)], axis=1)
    return {"day": day, "cand": cand, "sc": sc, "lo": lo, "prow": prow, "listing": lst}


def mark_fill(df: pd.DataFrame) -> pd.DataFrame:
    """Cboe 补充行：理由代码加 X_CBOE_FILL（只作标注，不改判断）。"""
    if not len(df):
        return df
    df = df.copy()
    df["reason_codes"] = [("|".join([c for c in str(x).split("|") if c and c != "nan"] + ["X_CBOE_FILL"]))
                          for x in df.reason_codes]
    df["reason_text"] = [reason_text(str(x).split("|")) for x in df.reason_codes]
    return df


def expiry_rows(ticker: str, cand: pd.DataFrame, chain: pd.DataFrame, S: float, r: float, t, source: str,
                skip: set = frozenset()) -> list[dict]:
    """到期层信号（iv110、平值 IV、G6、G6 分位）：先取候选行，再补链上其余到期；skip 中的到期不写。"""
    rows = []
    if len(cand):
        for e, g in cand.groupby("expiry"):
            if pd.Timestamp(e) in skip:
                continue
            rows.append({"ticker": ticker, "expiry": pd.Timestamp(e), "iv110": g.iv110.iloc[0],
                         "atm_iv_e": g.atm_iv_e.iloc[0], "G6": g.G6.iloc[0],
                         "G6_pct": g.G6_pct.iloc[0] if "G6_pct" in g else np.nan, "chain_source": source})
    have = {x["expiry"] for x in rows} | set(skip)
    skew = sg.expiry_skew(chain, sg.term_structure(chain, ticker, t, S, r), S, r)
    for e, v in skew.items():
        if pd.Timestamp(e) not in have:
            rows.append({"ticker": ticker, "expiry": pd.Timestamp(e), "iv110": v[0], "atm_iv_e": v[1], "G6": v[2],
                         "G6_pct": np.nan, "chain_source": source})
    return rows


def run_name(ticker: str, t, refs: dict, engine: PathEngine) -> dict:
    """一只名字：主链打分；主链为 DoltHub 时，CHAIN_PATHS（Cboe）链上有、DoltHub 链上没有的（到期, 行权价）按 Cboe 链
    列入（信号由 Cboe 链计算），quote_source 标“Cboe 补充”，理由代码加 X_CBOE_FILL。"""
    t = pd.Timestamp(t)
    S = float(sg.price_table(ticker).close_raw.loc[:t].iloc[-1])
    r = common.rate(t)
    ch = choose_chain(ticker, t, S, r)
    blk = score_block(ticker, t, ch["chain"], ch["cp"], S, r, refs, engine)
    day, cand = blk["day"], blk["cand"]
    day.update({"chain_source": ch["primary"], "chain_path": ch["dolt_path"] if ch["primary"] == SRC_DOLT else ch["cp_path"],
                "own_history": own_history(refs["own"], ticker, t.year)})
    lst_cp = listing(ch["cp"], ch["cp"], t, S)
    lst_dt = listing(ch["dolt"], ch["cp"], t, S) if ch["dolt"] is not None else None
    parts = [(blk, ch["primary"])]
    fill_keys: set = set()
    blk_fill = None
    if ch["primary"] == SRC_DOLT:
        fill_keys = keys_of(lst_cp) - keys_of(blk["listing"])
        if fill_keys:
            blk_fill = score_block(ticker, t, ch["cp"], ch["cp"], S, r, refs, engine, only=fill_keys)
            parts.append((blk_fill, SRC_FILL))
    pieces, prow = [], []
    for b, src in parts:
        for x in (b["sc"], b["lo"]):
            if len(x):
                x = mark_fill(x) if src == SRC_FILL else x.copy()
                x["quote_source"] = src
                pieces.append(x)
        prow += [{**p, "quote_source": src} for p in b["prow"]]
    tab = pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame()
    if len(tab):
        tab["ticker"] = ticker
        tab["label"] = label_expired(t)
        tab["valid_until"] = valid_until(t)
        tab["chain_source"] = ch["primary"]
        tab["S"] = S
        tab["e_session"] = [bp.last_session_le(e) for e in tab.expiry]
        tab["N_sessions"] = [common.sessions_between(t, e) for e in tab.expiry]
        tab["monthly"] = [sg.is_monthly(e) for e in tab.expiry]
        tab["dte_bin"] = sg.dte_bin(tab.dte.to_numpy(float))
        tab["otm_bin"] = sg.otm_bin(tab.moneyness.to_numpy(float))
        tab["earn_state"] = tab.get("G7_state", pd.Series([np.nan] * len(tab)))
        # 只列不判的行也给财报三态
        miss = tab.earn_state.isna()
        if miss.any():
            et = sg.earnings_table(ticker)
            tab.loc[miss, "earn_state"] = [sg.earnings_state(ticker, t, e, et)["state"] for e in tab.loc[miss, "expiry"]]
        ed = sg.earnings_distance(ticker, t)
        tab["earn_next_d"] = ed["earn_next_d"]
        tab["earn_estimated"] = ed["earn_next_estimated"]
        if "T4" not in tab or tab["T4"].isna().any():
            tab["T4"] = tab["bid"] / S * 365.0 / tab["dte"]
        for c in BE_COLS:
            if c not in tab:
                tab[c] = np.nan
        tab = tab.sort_values(["expiry", "strike"]).reset_index(drop=True)
    prow_df = pd.DataFrame(prow)
    if len(prow_df):
        prow_df.insert(1, "label", label_expired(t))
    exp_rows = expiry_rows(ticker, cand, ch["chain"], S, r, t, ch["primary"])
    if blk_fill is not None:
        have = {x["expiry"] for x in exp_rows}
        exp_rows += expiry_rows(ticker, blk_fill["cand"], ch["cp"], S, r, t, SRC_FILL, skip=have)
    # 链对照与覆盖
    iv_cp = iv30_of(ch["cp"], ticker, t, S, r)
    iv_dt = iv30_of(ch["dolt"], ticker, t, S, r) if ch["dolt"] is not None else {"iv30_raw": np.nan, "iv30_ex": np.nan}
    gap_cp = iv_mid_gap(ch["cp"], ticker, t, S, r)
    gap_dt = iv_mid_gap(ch["dolt"], ticker, t, S, r)
    k_cp, k_tab = keys_of(lst_cp), keys_of(tab)
    k_dt = keys_of(lst_dt) if lst_dt is not None else set()
    exp_cp = sorted({e for e, _ in k_cp})
    exp_fill = sorted({e for e, _ in fill_keys} - {e for e, _ in keys_of(blk["listing"])})
    cmp_ = {"ticker": ticker, "S": S, "primary": ch["primary"], "reason": ch["reason"], "dolthub_path": ch["dolt_path"],
            "dolthub_parity_dev": ch["dolt_parity_dev"], "dolthub_parity_n": ch["dolt_parity_n"],
            "cboe_path": ch["cp_path"], "cboe_parity_dev": ch["cp_parity_dev"], "cboe_parity_n": ch["cp_parity_n"],
            "iv30_dolthub": iv_dt["iv30_raw"], "iv30_cboe": iv_cp["iv30_raw"],
            "iv30_diff_dolthub_minus_cboe": iv_dt["iv30_raw"] - iv_cp["iv30_raw"],
            "iv30ex_dolthub": iv_dt["iv30_ex"], "iv30ex_cboe": iv_cp["iv30_ex"],
            "iv30ex_diff_dolthub_minus_cboe": iv_dt["iv30_ex"] - iv_cp["iv30_ex"],
            "G1_used": day["G1"],
            "n_cboe": len(k_cp), "n_dolthub": len(k_dt) if lst_dt is not None else np.nan,
            "n_primary": len(keys_of(blk["listing"])), "n_cboe_fill": len(fill_keys),
            "n_dolthub_only": len(k_dt - k_cp) if lst_dt is not None else np.nan,
            "n_table": len(tab), "n_cboe_covered": len(k_cp & k_tab), "n_cboe_missing": len(k_cp - k_tab),
            "n_expiry_cboe": len(exp_cp), "n_expiry_primary": len({e for e, _ in keys_of(blk["listing"])}),
            "fill_expiries": ";".join(str(pd.Timestamp(e).date()) for e in exp_fill),
            "n_fill_expiry_rows": int(sum(e in set(exp_fill) for e, _ in fill_keys)),
            "ivgap_n_cboe": gap_cp["n"], "ivgap_gt_cboe": gap_cp["n_gap"], "ivgap_max_cboe": gap_cp["max_gap"],
            "ivgap_n_dolthub": gap_dt["n"] if ch["dolt"] is not None else np.nan,
            "ivgap_gt_dolthub": gap_dt["n_gap"] if ch["dolt"] is not None else np.nan,
            "ivgap_max_dolthub": gap_dt["max_gap"]}
    return {"ticker": ticker, "day": day, "table": tab, "path": prow_df, "compare": cmp_,
            "expiry_signals": pd.DataFrame(exp_rows)}


# ================================================================== 报告（文字由数据生成）
def fpct(x, d=1) -> str:
    return "—" if not np.isfinite(x) else f"{x:.{d}%}"


def fnum(x, d=2) -> str:
    return "—" if not np.isfinite(x) else f"{x:.{d}f}"


def count_phrase(n: int, total: int, what: str) -> str:
    return f"{what} {n}/{total} 张"


def top_reason(codes: pd.Series, exclude=("X_",)) -> tuple[str, int]:
    c = pd.Series([x for s in codes.dropna() for x in str(s).split("|") if x and not x.startswith(exclude)])
    if c.empty:
        return "", 0
    vc = c.value_counts()
    return str(vc.index[0]), int(vc.iloc[0])


def t3_words(g: pd.DataFrame) -> pd.Series:
    """每行的 T3 用语（§6）：有 t3_wording 列就用它，否则由 t3_flag、t3_kind、t3_cc_wording_ok 现场生成。"""
    if "t3_wording" in g and g.t3_wording.notna().all():
        return g.t3_wording.astype(str)
    kind = g.t3_kind if "t3_kind" in g else pd.Series([""] * len(g), index=g.index)
    ok = g.t3_cc_wording_ok if "t3_cc_wording_ok" in g else pd.Series([False] * len(g), index=g.index)
    return pd.Series([t3_wording(f, k, o) for f, k, o in zip(g.t3_flag.fillna(""), kind.fillna(""),
                                                               ok.fillna(False).astype(bool))], index=g.index)


def t4_t3_phrase(g: pd.DataFrame) -> str:
    """T4 必须与 T3 同句（§1）；T3 用语按 §6（名字层面标“探索”，CC 显著须满足措辞条件）。"""
    if g.empty:
        return ""
    t4 = float(g.T4.median())
    fl = t3_words(g).value_counts()
    parts = "、".join(f"{k} {v} 张" for k, v in fl.items())
    return f"T4 中位数 {fpct(t4)}，同时看所在 T3 格：{parts}"


PATH_ROOT_LABEL = {"本名": f"按 {hp.SAMPLE_START.year} 年以来本股实现波动的盈亏平衡 σ（原始本名窗口）",
                   "同业池": "按同业池窗口（已按本股当前 σ̂ 标准化）的盈亏平衡 σ",
                   SCALED_OWN: "按当前 σ̂ 标准化本名窗口的盈亏平衡 σ"}


def root_summary(s: pd.DataFrame, col: str) -> str:
    """一列价格路径 σ（均值 = 0 与 CI 下限 = 0 两条）的有解数、中位数，以及当前 σ_K 不低于它的张数。"""
    parts = []
    for suf, what in (("mean0", "均值 = 0"), ("ci0", "CI 下限 = 0")):
        c = f"{col}_{suf}"
        if c not in s:
            continue
        ok = s[f"{c}_flag"].isin(SOLVED)
        v = s.loc[ok, c].astype(float)
        above = int((s.loc[ok, "sigma_K"].astype(float) >= v).sum())
        parts.append(f"{what}：有解 {int(ok.sum())}/{len(s)} 张，中位数 {fpct(float(v.median()) if ok.any() else np.nan)}，"
                     f"当前 σ_K 不低于它的 {above}/{int(ok.sum())} 张")
    return "；".join(parts)


def model_free_phrase(s: pd.DataFrame) -> str:
    """价格路径求出的两条 σ：决策基准窗口（本名原始窗口 / 同业池标准化窗口）与 σ̂ 标准化本名窗口，分开报。"""
    if s.empty:
        return ""
    out = []
    for basis in ("本名", "同业池"):
        g = s[s.path_basis.astype(str) == basis]
        if len(g):
            col = "sigma_path"
            out.append(f"{PATH_ROOT_LABEL[basis]}（{len(g)} 张，sigma_path_mean0 / sigma_path_ci0）：{root_summary(g, col)}")
    if "sigma_path_scaled_mean0" in s:
        g = s[s.sigma_path_scaled_mean0_flag.astype(str) != "无本名窗口"]
        if len(g):
            out.append(f"{PATH_ROOT_LABEL[SCALED_OWN]}（{len(g)} 张，sigma_path_scaled_mean0 / sigma_path_scaled_ci0）："
                       f"{root_summary(g, 'sigma_path_scaled')}")
    return "。".join(out)


def channel_phrase(s: pd.DataFrame, label: str) -> str:
    """一个模型的 σ_K 通道：G4 特征在哪个 σ 到达上界、此后预测停在多少（由数据生成）。"""
    g = s[s.model_label == label]
    if g.empty:
        return ""
    sat = g[np.isfinite(g.sat_sigma.astype(float))]
    feat = str(g.sat_feature.dropna().iloc[0]) if g.sat_feature.notna().any() else ""
    bound = float(g.sat_bound.dropna().iloc[0]) if g.sat_bound.notna().any() else np.nan
    what = ("G4 分位到达 1（G4 高于本股两年参照的最大值）" if feat == "G4_pct"
            else f"G4 到达训练截断上界 {fnum(bound)} 个波动率点")
    head = f"{label}（{len(g)} 张）：G4 通道在 σ ∈ [{SIGMA_LO:.0%}, {SIGMA_HI:.0%}] 上使 ŷ 变动的幅度中位数 {fnum(float(g.yhat_span.median()), 3)}、" \
           f"最大 {fnum(float(g.yhat_span.max()), 3)} 个波动率点，σ_K 处预测 T1_bid 中位数 {fnum(float(g.pred_T1_bid_vol.median()))}"
    uns = g[~np.isfinite(g.sat_sigma.astype(float))]
    uns_txt = ""
    if len(uns):
        small = int((uns.yhat_span < -uns.pred_T1_bid_vol).sum())
        uns_txt = (f"另 {len(uns)} 张在网格内 {feat} 未到达上界，其中 G4 通道的幅度小于 σ_K 处预测距 0 的"
                   f"缺口的 {small} 张")
    if sat.empty:
        return head + "；" + (uns_txt or f"网格内 {feat} 未到达上界") + "。"
    return (head + f"；{len(sat)} 张在 σ = {fpct(float(sat.sat_sigma.min()))}–{fpct(float(sat.sat_sigma.max()))}"
            f"（中位数 {fpct(float(sat.sat_sigma.median()))}）处，{what}，此后 ŷ 不再随 σ_K 变化，预测 T1_bid 只经半价差折算变动，"
            f"停在 {fnum(float(sat.pred_beyond_lo.min()))} 到 {fnum(float(sat.pred_beyond_hi.max()))} 个波动率点"
            f"（饱和点处中位数 {fnum(float(sat.pred_at_sat.median()))}）" + (f"；{uns_txt}" if uns_txt else "") + "。")


def nosol_detail(nos: pd.DataFrame) -> list[str]:
    """σ* 无解的行：G4 在网格内饱和的与未饱和的分开写（饱和：饱和点与此后的预测范围；未饱和：G4 通道幅度与缺口）。"""
    out = []
    sat = nos[np.isfinite(nos.sat_sigma.astype(float))]
    uns = nos[~np.isfinite(nos.sat_sigma.astype(float))]
    if len(sat):
        out.append(f"其中 {len(sat)} 张 G4 特征在 σ 中位数 {fpct(float(sat.sat_sigma.median()))} 处到达上界，"
                   f"此后预测停在 {fnum(float(sat.pred_beyond_lo.min()))} 到 {fnum(float(sat.pred_beyond_hi.max()))} 个波动率点")
    if len(uns):
        span = uns.yhat_span.astype(float)
        gap = -uns.pred_T1_bid_vol.astype(float)
        sp, gp = float(span.median()), float(gap.median())
        cmp = "<" if sp < gp else "≥"
        out.append(f"{len(uns)} 张 G4 未到达上界，G4 通道幅度 {fnum(sp, 3)} {cmp} 缺口 {fnum(gp)} 个波动率点（中位数；"
                   f"幅度小于缺口的 {int((span < gap).sum())}/{len(uns)} 张）")
    return out


def sigma_star_phrase(g: pd.DataFrame) -> str:
    s = g[g.model_label.isin(["本股模型", "借用同业模型"])]
    if s.empty:
        return "没有可打分的合约，σ* 不计算。"
    fl = s.sigma_star_flag
    nf = int(fl.isin(SOLVED).sum())
    nb = int((fl == SS_BOX).sum())
    ni = int((fl == SS_INSENSITIVE).sum())
    nn = int((fl == "无解").sum())
    mx = float(s.pred_bid_max.max())
    parts = [f"σ*：{len(s)} 张中有解 {nf} 张、“{SS_BOX}” {nb} 张、“{SS_INSENSITIVE}” {ni} 张、其余无解 {nn} 张；预测 T1_bid 在 "
             f"[{SIGMA_LO:.0%}, {SIGMA_HI:.0%}] 上的最大值 {fnum(mx)} 个波动率点"]
    if nf:
        parts.append(f"有解的中位数 {fpct(float(s.loc[fl.isin(SOLVED), 'sigma_star'].median()))}")
    if nb and "yhat_box_max" in s:
        bm = s.loc[fl == SS_BOX, "yhat_box_max"].astype(float)
        rng = (fnum(float(bm.min()), 3) if np.isclose(bm.min(), bm.max()) else
               f"{fnum(float(bm.min()), 3)} 到 {fnum(float(bm.max()), 3)}")
        parts.append(f"标“{SS_BOX}”的 {nb} 张所用模型的 ŷ 上界 {rng} 个波动率点（§0），任何 σ_K 都不能使预测 T1_bid > 0")
    nos = s[fl.isin(NOSOL)]
    if len(nos):
        parts += nosol_detail(nos)
    return "；".join(parts) + "。"


def path_phrase(g: pd.DataFrame) -> str:
    if g.empty or not g.path_basis.astype(bool).any():
        return "价格路径检验无结果。"
    basis = "、".join(sorted(set(g.path_basis.dropna().astype(str)) - {""}))
    pos = int((g.path_ci_lo > 0).sum())
    has = int(np.isfinite(g.path_ci_lo).sum())
    rv = float(g.path_rv_median.median())
    sk = float(g.sigma_K.median())
    ts = float(g.path_target_sigma.median())
    sc = g.path_scaled_ci_lo
    sc_txt = (f"敏感性：本名窗口按当前 σ̂ 标准化后，有 CI 的 {int(np.isfinite(sc).sum())} 张中 CI 下限 > 0 的 {int((sc > 0).sum())} 张。"
              if np.isfinite(sc).any() else "")
    scaled = "（同业池窗口已按本股 σ̂ 标准化）" if g.path_pool_scaled.fillna(False).astype(bool).any() else ""
    chg = g[g.path_stratum.astype(str) != g.path_stratum_point.astype(str)] if "path_stratum_point" in g else g.iloc[:0]
    chg_txt = ""
    if len(chg):
        lo_pt = chg.path_ci_lo_point
        chg_txt = (f"其中 {len(chg)} 张 G7 为“不确定”，按跨取“{'、'.join(sorted(set(chg.path_stratum.astype(str))))}”层"
                   f"（点估计层为“{'、'.join(sorted(set(chg.path_stratum_point.astype(str))))}”，该层 CI 下限 > 0 的 "
                   f"{int((lo_pt > 0).sum())}/{int(np.isfinite(lo_pt).sum())} 张，只作对照）；")
    mf = model_free_phrase(g)
    txt = (f"价格路径检验（基准：{basis}{scaled}；决策财报层，G7“不确定”按跨）：{chg_txt}有 CI 的 {has}/{len(g)} 张，其中 CI 下限 > 0 的 {pos} 张；"
           f"历史窗口实现波动中位数 {fpct(rv)}，当前 σ̂（F5）{fpct(ts)}，当前 σ_K 中位数 {fpct(sk)}。{sc_txt}"
           + (f"{mf}。" if mf else ""))
    return txt


def rv_vs_sigma(dec: pd.DataFrame) -> dict:
    """逐名：原始本名窗口的实现波动中位数与当前 σ̂（F5）；返回名字数与窗口波动低于 σ̂ 的名字。"""
    g = dec[(dec.path_basis.astype(str) == "本名") & dec.scope.isin([SCOPE_SCORE, SCOPE_LONG])]
    per = g.groupby("ticker").agg(rv=("path_rv_median", "median"), sh=("path_target_sigma", "median"))
    per = per[np.isfinite(per.rv) & np.isfinite(per.sh)]
    low = per[per.rv < per.sh]
    return {"n": len(per), "low": list(low.index), "per": per}


def quote_line(path: Path, section: str, item: str) -> str:
    """从已有研究文档中取一条结论原文（section 标题前缀下、以 item 开头的第一行），去掉加粗标记。"""
    note_read(path)
    on = False
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.startswith("## "):
            on = ln.startswith(section)
            continue
        if on and ln.startswith(item):
            return ln[len(item):].strip().replace("**", "")
    return ""


RF_PATH = ROOT / "research" / "RESEARCH_FINDINGS.md"
TRIM_PATH = ROOT / "research" / "strategy" / "T_trim_execution.md"


def prior_evidence_line(dec: pd.DataFrame) -> str:
    """§0 要求把新结果与已有证据并列：价格路径的原始窗口 / 标准化窗口结果，旁边放 RESEARCH_FINDINGS §2 第 10 条与
    T_trim_execution.md §0 第 1 条的原文。"""
    pp = dec[dec.scope.isin([SCOPE_SCORE, SCOPE_LONG])]
    own = pp[pp.path_basis.astype(str) == "本名"]
    a, b = int((own.path_ci_lo > 0).sum()), int(np.isfinite(own.path_ci_lo).sum())
    c, d = int((pp.path_scaled_ci_lo > 0).sum()), int(np.isfinite(pp.path_scaled_ci_lo).sum())
    rv = rv_vs_sigma(dec)
    per = rv["per"]
    rv_txt = "、".join(f"{tk} {fpct(float(r.rv))} 对 {fpct(float(r.sh))}" for tk, r in per.iterrows())
    rf = quote_line(RF_PATH, "## 2", "10. ")
    tr = quote_line(TRIM_PATH, "## 0", "1. ")
    share_a = a / b if b else np.nan
    share_c = c / d if d else np.nan
    move = ("降到" if share_c < share_a else ("升到" if share_c > share_a else "保持在")) if np.isfinite(share_a) and np.isfinite(share_c) else "对照"
    txt = (f"- 与已有证据并列（§0）：以原始本名窗口为基准的 {b} 张有 CI 的合约中 CI 下限 > 0 的 {a} 张（{fpct(share_a, 0)}）；"
           f"同一批本名窗口按当前 σ̂ 标准化后，有 CI 的 {d} 张中 {c} 张（{fpct(share_c, 0)}），比例由 {fpct(share_a, 0)} {move} {fpct(share_c, 0)}。"
           f"原始本名窗口实现波动中位数对当前 σ̂：{rv_txt}（低于 σ̂ 的 {len(rv['low'])}/{rv['n']} 只）。")
    if rv["low"]:
        txt += ("在窗口波动低于当前 σ̂ 的名字上，原始窗口的 CI 下限 > 0 可以只由窗口期波动较低造成，本身不说明今天的 IV "
                "高于今天的波动预期；标准化口径把窗口波动调到当前 σ̂。")
    if rf:
        txt += f"已有证据：`research/RESEARCH_FINDINGS.md` §2 第 10 条：“{rf}”"
    if tr:
        txt += f"；`research/strategy/T_trim_execution.md` §0 第 1 条：“{tr}”"
    return txt + "。"


def name_summary(tk: str, day: dict, tab: pd.DataFrame, pos: pd.DataFrame, cmp: dict | None = None) -> list[str]:
    lines = [f"### {tk}", ""]
    if tab.empty:
        lines += [f"- 链上没有 DTE {LIST_DTE[0]}–{LIST_DTE[1]} 天、0–40% 虚值的 call。", ""]
        return lines
    sc = tab[tab.scope == SCOPE_SCORE]
    lg = tab[tab.scope == SCOPE_LONG]
    ls = tab[tab.scope == SCOPE_LIST]
    en = day.get("earn_next_d")
    est = day.get("earn_next_estimated")
    en_txt = f"{pd.Timestamp(en).date()}（{'估计日' if est is True else '已确认或已公布'}）" if pd.notna(en) else "无"
    qd = tab[tab.scope != SCOPE_LIST]
    n_cross = int(qd.earn_state.isin([sg.EARN_CROSS, sg.EARN_UNCERTAIN]).sum())
    cross_txt = (f"所有 {len(qd)} 张有报价的合约都跨下次财报" if len(qd) and n_cross == len(qd)
                 else f"有报价的 {len(qd)} 张中跨财报（含'不确定'）{n_cross} 张")
    g1p = day.get("G1_pct", np.nan)
    lines.append(f"- 链：{day['chain_source']}；S = {fnum(day['S'])}；平值 IV30 {fpct(day['G1'])}"
                 f"（本股分位 {fpct(g1p, 0) if np.isfinite(g1p) else '无（参照不足）'}）；G3 = {fnum(day['G3'])}；"
                 f"下次财报 {en_txt}，{cross_txt}。")
    fl = tab[tab.quote_source.astype(str) == SRC_FILL] if "quote_source" in tab else tab.iloc[:0]
    if len(fl):
        fe = str((cmp or {}).get("fill_expiries", "") or "")
        fe_txt = f"，其中到期 {fe.replace(';', '、')} DoltHub 链整期缺失" if fe and fe != "nan" else ""
        lines.append(f"- DoltHub 链缺、Cboe 链有的 {len(fl)} 张按 Cboe 链列入（quote_source 标“{SRC_FILL}”，报价与信号由 Cboe 链计算"
                     f"{fe_txt}）：可判 {int((fl.scope == SCOPE_SCORE).sum())} 张、53–70 天 {int((fl.scope == SCOPE_LONG).sum())} 张、"
                     f"只列不判 {int((fl.scope == SCOPE_LIST).sum())} 张；下面各条的张数都含这些合约。")
    if day.get("short_listing"):
        lines.append(f"- {SHORT_LISTING}：G8、G9、跳空尺度 s 与 G7 事件波动比置空，价格路径只用同业池。")
    n_pos = pos.loc[tk, "shares_13f"] if tk in pos.index else 0
    if not n_pos:
        lines.append(f"- 无持仓（13F 0 股）：{DEC_NA}，只作研究列出。")
    else:
        lines.append(f"- 按 20% / 30% 覆盖需 {int(pos.loc[tk, 'contracts_20pct'])} / {int(pos.loc[tk, 'contracts_30pct'])} 张。")
    if len(sc):
        model = "、".join(sorted(set(sc.model_label) - {"—"})) or "无预测"
        vc = sc.decision.value_counts()
        dec = "、".join(f"{k} {int(vc.get(k, 0))}" for k in (DEC_SELL, DEC_LMT, DEC_NONE, DEC_NA) if vc.get(k, 0))
        rc, rn = top_reason(sc.reason_codes)
        cap_ok = int((sc.cap_20 == "够").sum())
        lines.append(f"- DTE 25–52（{len(sc)} 张，{model}）：{dec}；最常见的理由是“{REASONS.get(rc, rc)}”（{rn} 张）；"
                     f"持仓量满足 20% 覆盖 ≤ 25% 的 {cap_ok}/{len(sc)} 张。{t4_t3_phrase(sc)}。")
        lines.append(f"- {sigma_star_phrase(sc)}")
        lines.append(f"- {path_phrase(sc)}")
    if len(lg):
        lines.append(f"- DTE 53–70（{len(lg)} 张）：{SCOPE_LONG}，不打分、不判断；T4 中位数 {fpct(float(lg.T4.median()))}，"
                     f"同时这些合约没有 T3 格（历史候选最长 {sg.DTE_MAX} 天）。{path_phrase(lg)}")
    if len(ls):
        vc = ls.list_code.value_counts()
        lines.append(f"- 只列不判 {len(ls)} 张：" + "、".join(f"{REASONS.get(k, k)} {v}" for k, v in vc.items()) + "。")
    lines.append("")
    return lines


def fit_history(fits: dict, model: str) -> list[tuple[int, float]]:
    """各打分年拟合的截距（按年）。"""
    return [(int(Y), float(f["intercept"])) for Y, f in sorted(fits[model].items())]


def what_if_counts(sc: pd.DataFrame) -> dict:
    """假如 (a) 成立，今天可判（有持仓）的合约按 (b)(c) 会落到哪一类；另报 (a) 其余部分今天满足的张数。"""
    g = sc[sc.decision != DEC_NA]
    flag = g.t3_flag.fillna("").astype(str)
    b_ok = (flag != "") & (flag != "LMT 显著")
    c_ok = pd.to_numeric(g.ratio_20, errors="coerce") <= CAP_SHARE + 1e-12
    own = g[g.model_label == MODEL_LABEL["own"]]
    pooled = g[g.model_label == MODEL_LABEL["pooled"]]
    lo = pd.to_numeric(pooled.path_ci_lo, errors="coerce")
    return {"n": len(g), "sell": int((b_ok & c_ok).sum()), "lmt": int((~b_ok).sum()), "none": int((b_ok & ~c_ok).sum()),
            "n_own": len(own), "own_hist": int((pd.to_numeric(own.top30_n, errors="coerce") >= HIST_MIN).sum()),
            "n_pooled": len(pooled), "pooled_path": int((lo > 0).sum()), "pooled_path_n": int(np.isfinite(lo).sum())}


ZERO_TOL_VOL = 0.1   # 截距门槛的绝对值低于它时，措辞为“约为零”（波动率点；只影响措辞，不影响判断）


def intercept_threshold(b: dict) -> float:
    """系数不变时使 ŷ 上界 > 0 所需的截距下限：−(max − intercept)。"""
    return -(float(b["max"]) - float(b["intercept"]))


def threshold_phrase(m: str, b: dict, fits: dict | None = None) -> str:
    """一个模型的截距门槛与训练样本平均损益须到哪里（由数据定措辞：门槛为负、约为零、为正三种）。"""
    feat = float(b["max"]) - float(b["intercept"])
    thr = -feat
    head = f"{MODEL_LABEL[m]}的特征合计最多加 {fnum(feat, 3)}，截距须高于 {fnum(thr, 3)}"
    ybar = np.nan
    if fits is not None and m in fits and fits[m]:
        Y = b.get("Y") if b.get("Y") in fits[m] else max(fits[m])
        ybar = float(fits[m][Y].get("ybar_train_w", np.nan))
    now = f"从现在的 {fnum(ybar)} " if np.isfinite(ybar) else ""
    if float(b["intercept"]) > thr:
        return head + "；截距已高于门槛，这个模型的 ŷ 上界已经 > 0"
    if thr < -ZERO_TOL_VOL:
        return (head + f"；训练样本的平均损益只须{now}收窄到约 {fnum(thr)}，仍可为负，不必转为正")
    if thr <= ZERO_TOL_VOL:
        return (head + f"；训练样本的平均损益须{now}升到约 0，即大体转为正")
    return (head + f"；训练样本的平均损益须{now}转为正，并高于约 {fnum(thr)}")


def verdict_lines(bounds: dict, sc: pd.DataFrame, fits: dict | None = None) -> list[str]:
    """§0 开头的结论（由数据生成）：打分年两个模型能否让 (a) 成立；今天可判合约的判断分布；要让结论不同须变什么。
    bounds = model_bounds(...)；sc = 可判（DTE 25–52）行，需含 decision、model_label、yhat_mid_vol、pred_T1_bid_vol、
    t3_flag、ratio_20、top30_n、path_ci_lo。"""
    Ys = sorted({int(b["Y"]) for b in bounds.values()})
    ytxt = "、".join(str(y) for y in Ys)
    reach = {m: bool(b["max"] > 0) for m, b in bounds.items()}
    vc = sc.decision.value_counts()
    n = len(sc)
    cnt = {k: int(vc.get(k, 0)) for k in (DEC_SELL, DEC_LMT, DEC_NONE, DEC_NA)}
    dist = "、".join(f"{k} {v} 张" for k, v in cnt.items() if v) or "无"
    ub = "、".join(f"{MODEL_LABEL[m]} {fnum(b['max'], 3)}" for m, b in bounds.items())
    if not any(reach.values()):
        if cnt[DEC_SELL] or cnt[DEC_LMT]:
            raise RuntimeError("模型 ŷ 上界都 ≤ 0，却出现了“卖 call”或“挂限价单”：判断与上界矛盾")
        n_na = f"（其中无持仓、记“{DEC_NA}”的 {cnt[DEC_NA]} 张）" if cnt[DEC_NA] else ""
        out = [f"- **结论：用 {ytxt} 年的拟合，任何报价都满足不了条件 (a)，所以每一张可判合约的判断都是“{DEC_NONE}”"
               f"（= 照交易系统在 K 挂限价单）。** 今天十四只 DTE {SCORE_DTE[0]}–{SCORE_DTE[1]} 天的可判合约 {n} 张，"
               f"判断全部是“{DEC_NONE}”{n_na}，“{DEC_SELL}”与“{DEC_LMT}”都是 0 张。DTE 53–70 天与只列不判的合约本页不下判断；"
               f"没有“{DEC_SELL}”的判断，就是照交易系统在 K 挂限价单。"]
        span = "、".join(f"{MODEL_LABEL[m]} {fnum(b['g4_range'], 3)}" for m, b in bounds.items())
        out.append(f"- 为什么：(a) 要求预测 T1_bid > 0，而预测 T1_bid = ŷ − 半价差折算 ≤ ŷ。{ytxt} 年拟合下，ŷ 在全部特征可能"
                   f"取值上的最高值（特征盒上界，见下文“(a) 能否成立”一条）：{ub} 个波动率点，都低于 0。今天报价的 IV（σ_K）只经 G4 进入 ŷ，"
                   f"G4 在其全部取值范围内能使 ŷ 移动的最大幅度：{span} 个波动率点。所以不论报价的 IV 多高，用这两个模型都不会出现"
                   f"“{DEC_SELL}”或“{DEC_LMT}”；这是模型的结论，不是今天报价的偶然结果。")
        # 要变什么
        steps = []
        need = "，".join(f"{MODEL_LABEL[m]}的截距须至少提高 {fnum(-b['max'], 3)} 个波动率点（现为 {fnum(b['intercept'])}）"
                         for m, b in bounds.items())
        hist_txt = ""
        if fits is not None:
            parts = []
            for m in bounds:
                h = fit_history(fits, m)
                pos = [str(Y) for Y, a in h if a > 0]
                parts.append(f"{MODEL_LABEL[m]}各年截距 " + "、".join(f"{Y} 年 {fnum(a)}" for Y, a in h)
                             + (f"（为正的年份：{'、'.join(pos)}）" if pos else "（没有为正的年份）"))
                ybar = fits[m][max(fits[m])].get("ybar_train_w", np.nan)
                if np.isfinite(ybar):
                    a_last = float(fits[m][max(fits[m])]["intercept"])
                    parts[-1] += (f"，{max(fits[m])} 年截距 {fnum(a_last)} 与训练样本 y 的名字等权均值 {fnum(ybar)} "
                                  f"相差 {fnum(abs(a_last - ybar))}")
            hist_txt = "。" + "；".join(parts)
        nxt = md.first_session(max(Ys) + 1).date()
        steps.append(f"① 模型的 ŷ 上界要升到 0 以上：系数不变时，{need}。截距基本就是训练样本里“按 mid 卖出、逐日 δ 对冲到期”"
                     f"的损益（T1_mid，以波动率点计）的平均{hist_txt}。模型每年第一个交易日用截至上年末已到期的合约重估（§4 A3），"
                     f"下一次在 {nxt}。系数不变时，截距的门槛 = −（全部特征取最有利端点合计能加的量），逐个模型："
                     + "；".join(threshold_phrase(m, b, fits) for m, b in bounds.items()) + "。")
        s = sc[sc.model_label.isin([MODEL_LABEL["own"], MODEL_LABEL["pooled"]])]
        hs = (pd.to_numeric(s.yhat_mid_vol, errors="coerce") - pd.to_numeric(s.pred_T1_bid_vol, errors="coerce")).dropna()
        if len(hs):
            steps.append(f"② ŷ 超过 0 还不够：预测 T1_bid 要再扣半价差折算，今天 {len(hs)} 张有预测的合约中位数 {fnum(float(hs.median()))}、"
                         f"最小 {fnum(float(hs.min()))} 个波动率点，ŷ 须高于所在合约的这一数值。")
        w = what_if_counts(sc)
        rest = []
        if w["n_own"]:
            rest.append(f"本股模型须进入本股前 30%（今天 {w['n_own']} 张本股模型合约中历史够 {HIST_MIN} 个的 {w['own_hist']} 张）")
        if w["n_pooled"]:
            rest.append(f"借用同业模型须价格路径 CI 下限 > 0（今天 {w['n_pooled']} 张借用同业模型合约中有 CI 的 {w['pooled_path_n']} 张，"
                        f"满足的 {w['pooled_path']} 张）")
        steps.append(f"③ 然后才轮到 (a) 的其余部分与 (b)(c)：{'；'.join(rest) or '今天没有有预测的合约'}。今天有持仓的可判合约 {w['n']} 张中，T3 格不是“LMT 显著”且按 20% 覆盖容量够的 {w['sell']} 张，"
                     f"(a) 成立时才会是“{DEC_SELL}”；所在 T3 格 LMT 显著或没有格的 {w['lmt']} 张会是“{DEC_LMT}”；"
                     f"其余 {w['none']} 张因容量不够仍是“{DEC_NONE}”。")
        out.append("- 要让结论不同，先要变的是模型，不是报价：" + " ".join(steps))
        feat = "；".join(f"{MODEL_LABEL[m]}截距 {fnum(b['intercept'])}，全部特征取最有利端点合计加 "
                         f"{fnum(b['max'] - b['intercept'], 3)}" for m, b in bounds.items())
        out.append(f"- 规格 {SPEC_VER} 的已知局限：训练样本中 G3、G4、G1_ex、G7 事件比用实际公布日，偏向“找到信号”。它让特征显得比实际"
                   f"更有用，特征系数的绝对值偏大，特征盒上界随之偏高（{feat}）。去掉这一偏差，预期上界更低，所以它不会把上面的结论反过来。")
        return out
    ok = [MODEL_LABEL[m] for m, r in reach.items() if r]
    no = [MODEL_LABEL[m] for m, r in reach.items() if not r]
    txt = (f"- **结论：用 {ytxt} 年的拟合，(a) 在特征取值足够有利时可以成立（{'、'.join(ok)}的 ŷ 上界 > 0）"
           + (f"；{'、'.join(no)}的 ŷ 上界 ≤ 0，用它打分的合约都满足不了 (a)" if no else "")
           + f"。** 今天十四只 DTE {SCORE_DTE[0]}–{SCORE_DTE[1]} 天的可判合约 {n} 张：{dist}。ŷ 上界：{ub} 个波动率点。")
    return [txt]


def fill_count(c) -> int:
    v = pd.to_numeric(pd.Series([c.get("n_cboe_fill", 0) if isinstance(c, dict) else getattr(c, "n_cboe_fill", 0)]),
                      errors="coerce").fillna(0)
    return int(v.iloc[0])


def chain_phrase(cmp_: pd.DataFrame, t=T0) -> str:
    """§0 链一条：主链分布；DoltHub 主链缺的合约按 Cboe 链补入的张数与整期缺失的到期；Cboe 链合约在表内的覆盖。"""
    nd = cmp_[cmp_.primary == SRC_DOLT]
    txt = (f"- 链：{len(nd)} 只用 DoltHub {pd.Timestamp(t).date()} 链，{len(cmp_) - len(nd)} 只用 CHAIN_PATHS 链"
           "（原因见 §3）。")
    if len(nd):
        nf = pd.to_numeric(nd.n_cboe_fill, errors="coerce").fillna(0).astype(int)
        if int(nf.sum()):
            per = "、".join(f"{tk} {n}" for tk, n in zip(nd.ticker, nf) if n)
            txt += (f"DoltHub 链的合约比 CHAIN_PATHS（Cboe）链少：用 DoltHub 的 {len(nd)} 只中，Cboe 链上有而 DoltHub 链上没有的"
                    f" {int(nf.sum())} 张（{per}）按 Cboe 链列入盈亏平衡 IV 表，报价与信号由 Cboe 链计算，quote_source 标"
                    f"“{SRC_FILL}”，理由代码加 X_CBOE_FILL。")
            fe = nd[nd.fill_expiries.fillna("").astype(str) != ""]
            if len(fe):
                grp: dict[str, list[str]] = {}
                for r in fe.itertuples():
                    grp.setdefault(str(r.fill_expiries).replace(";", "、"), []).append(r.ticker)
                txt += "其中 DoltHub 链整期缺失的到期：" + "；".join(f"{'、'.join(v)} 的 {k}" for k, v in grp.items()) + "。"
        else:
            txt += "用 DoltHub 的名字，Cboe 链上的合约 DoltHub 链全部都有。"
    tot, cov = int(cmp_.n_cboe.sum()), int(cmp_.n_cboe_covered.sum())
    txt += (f"十四只合计，Cboe 链上 DTE {LIST_DTE[0]}–{LIST_DTE[1]} 天、K/S − 1 在 0–40% 的 call {tot} 张，盈亏平衡 IV 表覆盖 {cov} 张"
            + ("，全部覆盖。" if cov == tot else f"，缺 {tot - cov} 张。"))
    return txt


def ivgap_phrase(cmp_: pd.DataFrame) -> str:
    """链上 IV 与 mid 反解 IV 之差 > IV_MID_TOL 的张数（score_quotes.py 的 R_IV_MID 同一口径），按链分开写。"""
    out = []
    for src, lab in (("cboe", "Cboe 链"), ("dolthub", "DoltHub 链")):
        n = pd.to_numeric(cmp_[f"ivgap_n_{src}"], errors="coerce")
        g = pd.to_numeric(cmp_[f"ivgap_gt_{src}"], errors="coerce")
        if not np.isfinite(n).any():
            continue
        bad = [f"{tk} {int(x)}/{int(m)}" for tk, x, m in zip(cmp_.ticker, g, n) if np.isfinite(x) and x > 0]
        out.append(f"{lab} {int(np.nansum(g))}/{int(np.nansum(n))} 张" + (f"（{'、'.join(bad)}）" if bad else ""))
    return (f"链上 IV 与由 mid 反解的 IV 相差 > {IV_MID_TOL * 100:.0f} 个波动率点（score_quotes.py 拒绝 R_IV_MID 的同一口径）的候选："
            + "；".join(out) + "。")


def write_report(res: list[dict], cmp_: pd.DataFrame, dec: pd.DataFrame, refs: dict, manifest: dict, path: Path,
                 t=T0):
    pos = refs["pos"]
    lab = label_expired(t)
    L = [f"# cc14-rich 当期应用：{lab}", "",
         f"**{lab}。有效期：{valid_until(t)}。此后请用 `src/cc14/rich/score_quotes.py` 对 IB 上抄下的报价重新评分。**", "",
         f"脚本 `src/cc14/rich/current.py`（规格 `research/cc14/rich/SPEC.md` {SPEC_VER} §5）；运行 {manifest['run_utc']}。"
         "全部数字由脚本从数据现场生成。", ""]
    # §0 判断口径
    sc = dec[dec.scope == SCOPE_SCORE]
    vc = sc.decision.value_counts()
    tot = "、".join(f"{k} {int(vc.get(k, 0))} 张" for k in (DEC_SELL, DEC_LMT, DEC_NONE, DEC_NA))
    bounds = model_bounds(refs, t)
    L += ["## 0. 要点", ""] + verdict_lines(bounds, sc, refs.get("fits")) + [
          f"- 三选一：卖 call 须同时满足 (a) 预测 T1_bid > 0 且位于本股前 30%（借用同业模型：预测 T1_bid > 0 且价格路径 CI 下限 > 0）、"
          f"(b) 所在 T3 格不是“LMT 显著”、(c) 按 20% 覆盖所需张数 ≤ 该合约持仓量的 25%；满足 (a) 不满足 (b) → 挂限价单；其余 → "
          "不操作（= 照交易系统在 K 挂限价单）。",
          f"- 十四只 DTE 25–52 的可判合约共 {len(sc)} 张：{tot}。"]
    L.append(f"- (a) 能否成立：{box_phrase(bounds)}")
    allm = dec[dec.model_label.isin(["本股模型", "借用同业模型"])]
    fl = allm.sigma_star_flag
    L.append(f"- 盈亏平衡 IV σ*：可打分的 {len(allm)} 张中有解 {int(fl.isin(SOLVED).sum())} 张，标“{SS_BOX}”"
             f"{int((fl == SS_BOX).sum())} 张，标“{SS_INSENSITIVE}”{int((fl == SS_INSENSITIVE).sum())} 张，其余无解 "
             f"{int((fl == '无解').sum())} 张；预测 T1_bid 在 σ_K ∈ [{SIGMA_LO:.0%}, {SIGMA_HI:.0%}] 上的最大值为 "
             f"{fnum(float(allm.pred_bid_max.max()))} 个波动率点。σ_K 只经 G4（及其分位）和半价差折算进入预测。")
    cps = [cp for cp in (channel_phrase(allm, x) for x in ("本股模型", "借用同业模型")) if cp]
    if cps:
        L.append("  - 次要事实（G4 通道在网格内是否饱和；不决定 σ* 有无解）：" + " ".join(cps))
    pp = dec[dec.scope.isin([SCOPE_SCORE, SCOPE_LONG])]
    L.append(f"- 价格路径检验（不依赖模型）：有报价的 {len(pp)} 张中，决策基准窗口 CI 下限 > 0 的 "
             f"{int((pp.path_ci_lo > 0).sum())}/{int(np.isfinite(pp.path_ci_lo).sum())} 张；本名窗口按当前 σ̂ 标准化后 "
             f"{int((pp.path_scaled_ci_lo > 0).sum())}/{int(np.isfinite(pp.path_scaled_ci_lo).sum())} 张。{model_free_phrase(pp)}。")
    L.append(prior_evidence_line(dec))
    L.append(f"- 价格路径的本名窗口按规格不做波动标准化，反映 {hp.SAMPLE_START.year} 年以来本股的实现波动；逐名另给窗口实现波动中位数、当前 σ̂ "
             "与“按当前 σ̂ 标准化本名窗口”的敏感性（§2）。同业池窗口按 σ̂ 标准化（§6）。")
    L.append("- T4 不单独解读：本页凡写 T4 处都同时写所在 T3 格（§1）；53–70 天合约没有 T3 格，只作列示。")
    L.append("- 模型的样本外证据（排序、A6 触发率与截距闸门）见 `research/cc14/rich/model/MODEL.md` §0。")
    L.append(chain_phrase(cmp_, t))
    L.append("")
    # §1 总表
    L += ["## 1. 逐名一览", "",
          "| 名字 | 链 | 模型（25–52 天） | 可判 | 卖 call | 挂限价单 | 不操作 | 53–70 天 | 只列不判 | 下次财报 | 价格路径 CI 下限 > 0 |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res:
        tb = r["table"]
        if tb.empty:
            L.append(f"| {r['ticker']} | {r['day']['chain_source']} | — | 0 | 0 | 0 | 0 | 0 | 0 | — | — |")
            continue
        s = tb[tb.scope == SCOPE_SCORE]
        v = s.decision.value_counts()
        en = r["day"].get("earn_next_d")
        est = r["day"].get("earn_next_estimated")
        ens = f"{pd.Timestamp(en).date()}{'（估计）' if est is True else ''}" if pd.notna(en) else "—"
        q = tb[tb.scope != SCOPE_LIST]
        model = "、".join(sorted(set(s.model_label) - {"—"})) or "—"
        nfill = fill_count(r["compare"])
        chn = r["day"]["chain_source"] + (f" + Cboe 补充 {nfill} 张" if nfill else "")
        L.append(f"| {r['ticker']} | {chn} | {model} | {len(s)} | {int(v.get(DEC_SELL, 0))} | "
                 f"{int(v.get(DEC_LMT, 0))} | {int(v.get(DEC_NONE, 0)) + int(v.get(DEC_NA, 0))} | "
                 f"{int((tb.scope == SCOPE_LONG).sum())} | {int((tb.scope == SCOPE_LIST).sum())} | {ens} | "
                 f"{int((q.path_ci_lo > 0).sum())}/{int(np.isfinite(q.path_ci_lo).sum())} |")
    L += ["", "“不操作”列含 MXL 的“不适用备兑”。", ""]
    # §2 逐名
    L += ["## 2. 逐名说明", ""]
    for r in res:
        L += name_summary(r["ticker"], r["day"], r["table"], pos, r["compare"])
    # §3 链对照
    L += ["## 3. 链对照（R8）", "",
          "| 名字 | 主链 | 原因 | DoltHub 平价偏离 | Cboe 平价偏离 | IV30 DoltHub | IV30 Cboe | 差 |",
          "|---|---|---|---|---|---|---|---|"]
    for c in cmp_.itertuples():
        L.append(f"| {c.ticker} | {c.primary} | {c.reason} | {fpct(c.dolthub_parity_dev, 2)} | {fpct(c.cboe_parity_dev, 2)} | "
                 f"{fpct(c.iv30_dolthub)} | {fpct(c.iv30_cboe)} | {fpct(c.iv30_diff_dolthub_minus_cboe, 2)} |")
    L += ["", f"覆盖（DTE {LIST_DTE[0]}–{LIST_DTE[1]} 天、K/S − 1 在 0–40% 的 call；按（到期, 行权价）计）：", "",
          "| 名字 | 主链 | Cboe 链 | DoltHub 链 | 主链列出 | Cboe 补充 | 其中整期缺失的到期 | 表内合计 | 表内覆盖 Cboe 链 |",
          "|---|---|---|---|---|---|---|---|---|"]
    for c in cmp_.itertuples():
        nd = pd.to_numeric(pd.Series([c.n_dolthub]), errors="coerce").iloc[0]
        fe = str(c.fill_expiries) if isinstance(c.fill_expiries, str) and c.fill_expiries else "无"
        L.append(f"| {c.ticker} | {c.primary} | {int(c.n_cboe)} | {int(nd) if np.isfinite(nd) else '无链'} | {int(c.n_primary)} | "
                 f"{int(c.n_cboe_fill)} | {fe.replace(';', '、')} | {int(c.n_table)} | {int(c.n_cboe_covered)}/{int(c.n_cboe)} |")
    L += ["", ivgap_phrase(cmp_), ""]
    # §4 用法与文件
    L += ["## 4. 文件与用法", "",
          "- `breakeven_iv_<名字>.csv`：盈亏平衡 IV 表，每行一张合约（§5 全部列）：σ*（sigma_star）、σ*₃₀（sigma_star30）、"
          "价格路径两条 σ（决策基准窗口 sigma_path_mean0、sigma_path_ci0；σ̂ 标准化本名窗口 sigma_path_scaled_mean0、"
          "sigma_path_scaled_ci0）、模型 ŷ 的特征盒上界 yhat_box_max、T3 用语 t3_wording、报价来源 quote_source、σ_P、下次财报三态、T3 格、持仓量、成交量、月度/周度、"
          "20%/30% 覆盖所需张数与持仓量之比、有效期（valid_until）。",
          "- `pricepath_<名字>.csv`：价格路径检验明细（本名/同业池 × 同层/全部层）。",
          "- `decisions.csv`：十四只全部合约的三选一与理由代码；`chain_compare.csv`：链对照。",
          "- `day_signals.csv`、`expiry_signals.csv`：快照日层与到期层信号，供 `score_quotes.py` 读取。",
          "- `quotes_example.csv` → `quotes_example_scored.csv`：手工评分脚本的示例输入与输出。",
          "- 用法：在 IB 上抄下 ticker、expiry、strike、bid、ask、IV、OI、抄录时间、标的价，存成 CSV，运行 "
          "`python3 -W ignore src/cc14/rich/score_quotes.py 文件.csv`。整个文件为零字节或只有表头时拒绝（F_EMPTY、F_NOROWS）；"
          "逐行在抄录时间不在美东交易时段、标的价与最近收盘偏离 > 2%、bid = 0、持仓量为负（R_OI_NEG）、IV 不在 "
          f"{IV_RANGE[0]:.0%}–{IV_RANGE[1]:.0%}（R_IV_RANGE）、IV 与由 mid 反解的 IV 相差 > {IV_MID_TOL * 100:.0f} 个波动率点"
          "（R_IV_MID）时拒绝评分。它不是定时任务，不接入任何数据源。", ""]
    L += ["## 5. 理由代码", "", "| 代码 | 含义 |", "|---|---|"] + [f"| {k} | {v} |" for k, v in REASONS.items()] + [""]
    L += ["## 6. 与规格的偏离", ""] + [f"- {d}" for d in DEVIATIONS] + [""]
    path.write_text("\n".join(L), encoding="utf-8")


DEVIATIONS = [
    "DoltHub 2026-09-25 链平价质检不通过（|S_parity/S − 1| > 2%，§2 的戳剔除规则）的名字不用该链，改用 common.CHAIN_PATHS 链；"
    "两者的平值 IV30 仍在 chain_compare.csv 中对照。",
    "预测 T1_bid = ŷ − (m − b)·e^{r·T_e}/(S·vega_S)，不再减 f/S（与 model.py 相同：T1_mid 已扣 f，再减会重复扣费）。",
    "“本股前 30%”的历史：|K/S − 1 − x| ≤ 2.5%（x ∈ {5,10,15,20}%）时用 A6 选约表同一 x 的本股模型样本外预测；"
    "其余虚值度（0–2.5%、22.5–40%）用面板中同名、DTE 25–52、同虚值档的本股模型样本外预测（规格未规定 A6 档以外的参照）。",
    "有本股期权历史但本股模型特征不全的行，改用合并模型（借用同业模型）并按其 (a) 条件判断。",
    "σ* 的定义：σ_K 变为 σ 时，mid 与 bid 按 BS 价格差平移（美元价差不变），G4、G4 分位、vega_S 与半价差折算随之重算，"
    "其余特征（日层信号、G6、财报）固定；取 [1%, 500%] 内使预测 T1_bid ≥ 目标的最小 σ。",
    "价格路径检验：历史窗口的 delta 用不含股息调整的 BS（历史窗口内的股息日未知），除息收益由 adj_close 日比计入；"
    "现金按今天的 r 计息；premium 用今天的报价（bid 与 mid），σ 用今天的 σ_K；另给“均值 = 0”与“CI 下限 = 0”的 σ（同一批季度抽样）。",
    "价格路径的财报分层用 hist_payoff 的 none / earn2 / earn1。G7 为“跨”或“不跨”时按当前财报点估计定层；G7 为“不确定”时按 §3 G7"
    "“不确定按跨处理”：把估计日 d1 放到估计区间 ∩ (t, e] 内的每个交易日（d = 前一交易日），取点估计层与这些层中含财报最多的一层"
    "（earn2 > earn1 > none），与 T3 查格、H4_cross、X_EARN 一致；决策（含 (a) 的 CI 下限与两条路径 σ）用该层，点估计层另列"
    "（path_stratum_point、path_ci_lo_point、pricepath 的“点估计层”行），只作对照。",
    "σ* 无解时，sigma_star_flag 先看打分年模型 ŷ 在特征盒上的上界（yhat_box_max）：≤ 目标 → “无解：模型 ŷ 上界不高于目标”"
    "（与 G4 是否饱和无关）；否则 G4 特征在网格内饱和、或 G4 通道幅度 yhat_span 小于缺口 → “模型对 σ_K 不敏感，不可用”。"
    "特征盒：分位 [0, 1]、0/1 变量、DTE 25–52、K/S − 1 0–40%、合并模型原值特征的训练截断界；本股模型的 H4_evr 未截断，"
    "取 [0, 面板与快照日观测到的最大事件波动比]（规格未给该特征的范围）。",
    "价格路径的两条 σ 分两组报：决策基准窗口（原始本名窗口 = 按 2018 年以来本股实现波动；上市不足 1 年或季度块 < 8 时为 σ̂ 标准化"
    "同业池）的 sigma_path_mean0 / sigma_path_ci0，与 σ̂ 标准化本名窗口的 sigma_path_scaled_mean0 / sigma_path_scaled_ci0；"
    "两者都不进三选一。",
    "T3 格用语（报告与 score_quotes.py 屏幕输出）按 §6：名字层面的格一律前缀“探索：”；“CC 显著”只在 t3_matrix 的 cc_wording_ok "
    "为真时照写，否则写“CI 下限 > 0（未满足 §6 措辞条件）”；(b) 的判断仍只看格是否“LMT 显著”。",
    "score_quotes.py：抄录时间必须带完整日期（YYYY-MM-DD、YYYY/MM/DD、YYYYMMDD 或 MM/DD/YYYY），只有钟点的行按"
    "“字段无法解析、不在交易时段”拒绝；“最近收盘”取抄录时刻之前已经发生的最后一个收盘（当日收盘只在抄录时刻不早于"
    "当日收盘时刻 16:00 / 半日市 13:00 时才算），本地 prices_daily.csv 没有这一天的收盘时拒绝（R_STALE），不拿更早的收盘比较。"
    "示例输入的抄录时间因此写 16:00（2026-09-25 收盘报价）。",
    "同业池窗口按 σ̂ 标准化：每个窗口的日对数价格收益乘以 σ̂_本股(t) / σ̂_同业(起点)（F5，预测期按 vol.xi_sigma_h(h)），"
    "对应 hist_payoff 同业池用 z 网格（以 σ̂ 为单位的行权价）消除名字间波动差别的做法；不标准化时，今天的 σ_K 放在低波动同业的"
    "路径上会系统性地显得偏贵。本名窗口按规格不标准化，另报“本名·σ̂ 标准化”作敏感性（不进判断）。",
    "“上市不足 1 年”按 listing_rows < 252 由数据判定（当前只有 CBRS）；置空 G8、G9、跳空尺度 s 与 G7 事件波动比，"
    "G4 仍用 cc14 模型 A（其跳空分布由 jumps.py 决定）。",
    "持仓量、成交量只在 CHAIN_PATHS 链上有；DoltHub 主链的合约按（到期, 行权价）并入，没有对应行的记“持仓量未知”，(c) 不满足。",
    "“只列不判”沿用 §2 候选过滤（bid < 0.05、ask ≤ bid、价差 > 50%、无 IV、vega_S < 0.0001），比规格的“bid = 0”略宽。",
    "53–70 天合约没有 T3 格：T4 与“无 T3 格”同句列示，不作解读。",
    "主链为 DoltHub 的名字，CHAIN_PATHS（Cboe）链上有而 DoltHub 链上没有的（到期, 行权价）也列入盈亏平衡 IV 表与 decisions.csv："
    "这些合约的日层信号（G1、G3 等）、到期层 G6、合约层信号、预测与价格路径全部由 Cboe 链计算（规格 §5 只说信号与预测用 DoltHub 链，"
    "没有规定 DoltHub 链缺的合约怎么办；不列入会漏掉整期到期）；quote_source 标“Cboe 补充（DoltHub 缺此合约）”，理由代码加 "
    "X_CBOE_FILL，不改判断。expiry_signals.csv 同样补入 DoltHub 整期缺失的到期（chain_source 标“Cboe 补充”），"
    "score_quotes.py 对这些到期的 G6 取自 Cboe 链，日层信号仍取主链快照。",
]


def main():
    t0 = datetime.now(timezone.utc)
    OUT.mkdir(parents=True, exist_ok=True)
    refs = load_refs()
    engine = PathEngine()
    res = []
    for tk in T14:
        r = run_name(tk, T0, refs, engine)
        res.append(r)
        n = len(r["table"])
        print(f"{tk}: {n} 行", flush=True)
    outputs = []
    dec_parts, cmp_rows, day_rows, exp_parts = [], [], [], []
    for r in res:
        tk, tb = r["ticker"], r["table"]
        if len(tb):
            p = OUT / f"breakeven_iv_{tk}.csv"
            tb[BE_COLS].to_csv(p, index=False)
            outputs.append(p)
            dec_parts.append(tb[DEC_COLS])
        p = OUT / f"pricepath_{tk}.csv"
        r["path"].to_csv(p, index=False)
        outputs.append(p)
        cmp_rows.append(r["compare"])
        day_rows.append({k: r["day"].get(k, np.nan) for k in DAY_COLS})
        exp_parts.append(r["expiry_signals"])
    dec = pd.concat(dec_parts, ignore_index=True)
    dec_full = pd.concat([r["table"] for r in res if len(r["table"])], ignore_index=True)
    dec.to_csv(OUT / "decisions.csv", index=False)
    cmp_ = pd.DataFrame(cmp_rows)
    cmp_.insert(1, "label", label_expired())
    cmp_.to_csv(OUT / "chain_compare.csv", index=False)
    dsig = pd.DataFrame(day_rows)
    dsig.insert(1, "label", label_expired())
    dsig.to_csv(OUT / "day_signals.csv", index=False)
    esig = pd.concat(exp_parts, ignore_index=True)
    esig.insert(1, "label", label_expired())
    esig.to_csv(OUT / "expiry_signals.csv", index=False)
    ex = example_quotes(dec_full)
    ex.to_csv(OUT / "quotes_example.csv", index=False)
    outputs += [OUT / x for x in ("decisions.csv", "chain_compare.csv", "day_signals.csv", "expiry_signals.csv",
                                  "quotes_example.csv")]
    manifest = {
        "script": rel(Path(__file__)), "spec": f"research/cc14/rich/SPEC.md {SPEC_VER} §5",
        "run_utc": t0.isoformat(timespec="seconds"), "asof": str(T0.date()), "label": label_expired(),
        "valid_until": valid_until(),
        "parameters": {"list_dte": LIST_DTE, "score_dte": SCORE_DTE, "otm_range": OTM_RANGE, "cap_share": CAP_SHARE,
                       "cover_cols": COVER_COLS, "sigma_bounds": [SIGMA_LO, SIGMA_HI], "sigma_grid_n": len(SIGMA_GRID),
                       "bisect_iters": BISECT_ITERS, "root_iters": ROOT_ITERS, "root_tol": ROOT_TOL,
                       "path_seed": PATH_SEED, "path_pool": PATH_POOL, "path_boot": hp.N_BOOT,
                       "min_blocks": hp.MIN_BLOCKS, "entry_lag": hp.ENTRY_LAG, "sample_start": str(hp.SAMPLE_START.date()),
                       "top_share": TOP_SHARE, "hist_min": HIST_MIN, "a6_xs": rl.XS, "a6_x_tol": rl.X_TOL,
                       "parity_max": PARITY_MAX, "fee": FEE, "evr_max_box": refs["evr_max"],
                       "iv_mid_tol": IV_MID_TOL, "iv_range": IV_RANGE},
        "deviations": DEVIATIONS,
        "counts": {"rows": int(len(dec)), "by_scope": {k: int(v) for k, v in dec.scope.value_counts().items()},
                   "by_decision": {k: int(v) for k, v in dec.decision.value_counts().items()},
                   "by_quote_source": {k: int(v) for k, v in dec.quote_source.value_counts().items()},
                   "cboe_listed": int(cmp_.n_cboe.sum()), "cboe_covered": int(cmp_.n_cboe_covered.sum()),
                   "cboe_fill": int(cmp_.n_cboe_fill.sum())},
    }
    rep = OUT / "CURRENT.md"
    write_report(res, cmp_, dec_full, refs, manifest, rep)
    outputs.append(rep)
    for p in (common.CC / "earnings_dates.csv", common.CC / "dividends.csv", common.CC / "trading_calendar.csv",
              common.DATA / "aux" / "dtb3_daily.csv", common.CC / "ticker_meta.csv"):
        note_read(p)
    code = [Path(__file__).resolve()] + [Path(m.__file__).resolve() for m in (sg, md, rl, rp, common, vol, core, jumps,
                                                                              bp, hp)]
    manifest["inputs_sha256"] = dict(sorted(READ.items()))
    manifest["code_sha256"] = {rel(p): sha256(p) for p in code}
    manifest["outputs"] = {rel(p): sha256(p) for p in outputs}
    (OUT / "run_manifest_current.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str),
                                                   encoding="utf-8")
    print(dec.groupby(["ticker", "scope", "decision"]).size().to_string())


def example_quotes(tab: pd.DataFrame) -> pd.DataFrame:
    """score_quotes.py 的示例输入：由 2026-09-25 表现场抽取（每只最多 2 张可判合约 + 1 张 53–70 天；只取主链报价，
    score_quotes.py 的日层信号取主链快照，Cboe 补充行不在示例中），另加六行应被拒绝的样例（收盘后抄录、标的价偏离 > 2%、
    bid = 0、持仓量为负、IV 与 mid 反解的 IV 相差 > 5 个波动率点、IV 不在 1%–400%），全部来自同一批报价。"""
    rows = []
    t_ok = f"{T0.date()} 16:00"
    if "quote_source" in tab:
        tab = tab[tab.quote_source.astype(str) != SRC_FILL]
    for tk, g in tab.groupby("ticker", sort=False):
        s = g[g.scope == SCOPE_SCORE].sort_values(["dte", "moneyness"])
        pick = list(s.index[:1]) + list(s.index[len(s) // 2: len(s) // 2 + 1]) if len(s) else []
        lg = g[g.scope == SCOPE_LONG]
        pick += list(lg.index[:1])
        for i in dict.fromkeys(pick):
            r = g.loc[i]
            rows.append({"ticker": tk, "expiry": pd.Timestamp(r.expiry).date().isoformat(), "strike": r.strike,
                         "bid": r.bid, "ask": r.ask, "iv": r.sigma_K, "oi": r.open_interest, "time": t_ok,
                         "underlying": r.S, "note": "示例：取自 2026-09-25 快照"})
    base = pd.DataFrame(rows)
    if len(base):
        a = base.iloc[0].copy()
        a["time"], a["note"] = f"{T0.date()} 17:05", "示例：应拒绝（收盘后抄录）"
        b = base.iloc[0].copy()
        b["underlying"], b["note"] = round(float(b.underlying) * 0.97, 2), "示例：应拒绝（标的价比最近收盘低 3%）"
        c = base.iloc[0].copy()
        c["bid"], c["note"] = 0.0, "示例：应拒绝（bid = 0）"
        d = base.iloc[0].copy()
        d["oi"], d["note"] = -abs(float(d.oi)) if np.isfinite(d.oi) and d.oi else -1.0, "示例：应拒绝（持仓量为负）"
        e = base.iloc[0].copy()
        e["iv"], e["note"] = round(float(e.iv) + 0.10, 4), "示例：应拒绝（IV 比 mid 反解的 IV 高 10 个波动率点）"
        f = base.iloc[0].copy()
        f["iv"], f["note"] = 4.5, "示例：应拒绝（IV 450%，超出 1%–400%）"
        base = pd.concat([base, pd.DataFrame([a, b, c, d, e, f])], ignore_index=True)
    return base


if __name__ == "__main__":
    main()
