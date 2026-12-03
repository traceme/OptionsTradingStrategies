"""从模板生成 research/STRATEGY_CC_OVERVALUED.md 与 research/cc_overvalued/doc_numbers.md。

模板：src/cc_overvalued/options/strategy_doc/template.md
- {{id}}        行内数字，按下方登记表从来源文件取值并按写明的舍入格式化。
- {{TABLE:id}}  表格，由本脚本的表格函数从 CSV 生成；每个单元格都登记为一条数字。
来源只有三类：CSV 的某行某列（csv）；已有文件中的原文（text，按"同一行必须包含的字样"定位）；
本文的设计值（design，写入附录 A 的参数表）。
脚本还会检查模板里占位符之外的阿拉伯数字，逐个列出供人工确认（日期、合约代码、章节号等）。
登记表另有一列"机读条件"（JSON：csv 类为筛选条件、聚合与格式键；text 类为定位字样），
供 src/cc_overvalued/verify_cc_doc.py 独立复核：从 CSV 现场取值、按格式键重算文字，再到文档对应章节逐字查找。

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc_overvalued/options/build_strategy_doc.py
不改任何输入文件；只写上述两个文件。任何来源取不到值（行数不为 1、原文找不到）即报错退出。
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
TPL = HERE / "strategy_doc" / "template.md"
OUT_DOC = ROOT / "research" / "STRATEGY_CC_OVERVALUED.md"
OUT_REG = ROOT / "research" / "cc_overvalued" / "doc_numbers.md"
OPT = "research/cc_overvalued/options"
GATE = "research/cc_overvalued/gate"
FCT = "research/cc_overvalued"
MINUS = "−"

# ------------------------------------------------------------------ 格式
def _sgn(s: str, v: float, sign: bool) -> str:
    s = s.replace("-", MINUS)
    if sign and v > 0 and not s.startswith("+"):
        s = "+" + s
    return s


FMTS = {
    # 名称: (函数, 说明)
    "p0": (lambda v: _sgn(f"{v * 100:.0f}%", v, False), "×100，取整，加 %"),
    "p1": (lambda v: _sgn(f"{v * 100:.1f}%", v, False), "×100，1 位小数，加 %"),
    "p2": (lambda v: _sgn(f"{v * 100:.2f}%", v, False), "×100，2 位小数，加 %"),
    "sp0": (lambda v: _sgn(f"{v * 100:.0f}%", v, True), "×100，取整，带正负号，加 %"),
    "sp1": (lambda v: _sgn(f"{v * 100:.1f}%", v, True), "×100，1 位小数，带正负号，加 %"),
    "sp2": (lambda v: _sgn(f"{v * 100:.2f}%", v, True), "×100，2 位小数，带正负号，加 %"),
    "q1": (lambda v: _sgn(f"{v:.1f}%", v, False), "原值已是百分数，1 位小数，加 %"),
    "q2": (lambda v: _sgn(f"{v:.2f}%", v, False), "原值已是百分数，2 位小数，加 %"),
    "sq2": (lambda v: _sgn(f"{v:.2f}%", v, True), "原值已是百分数，2 位小数，带正负号，加 %"),
    "x1": (lambda v: _sgn(f"{v * 100:.1f}", v, False), "×100，1 位小数（个点）"),
    "sx1": (lambda v: _sgn(f"{v * 100:.1f}", v, True), "×100，1 位小数，带正负号（个点）"),
    "x2": (lambda v: _sgn(f"{v * 100:.2f}", v, False), "×100，2 位小数（个百分点）"),
    "ax1": (lambda v: f"{abs(v) * 100:.1f}", "取绝对值，×100，1 位小数（个点）"),
    "f2": (lambda v: _sgn(f"{v:.2f}", v, False), "2 位小数"),
    "f1": (lambda v: _sgn(f"{v:.1f}", v, False), "1 位小数"),
    "f0": (lambda v: _sgn(f"{v:,.0f}", v, False), "取整，千分位"),
    "af0": (lambda v: f"{abs(v):,.0f}", "取绝对值，取整，千分位"),
    "i": (lambda v: f"{int(round(v)):,}", "整数，千分位"),
    "raw": (lambda v: str(v), "原样"),
    "date": (lambda v: str(v)[:10], "日期"),
    "md": (lambda v: str(v)[5:10], "月-日"),
    "yn": (lambda v: "是" if str(v) == "True" else "否", "True 写作“是”，其余写作“否”"),
}

_csv_cache: dict[str, pd.DataFrame] = {}
_txt_cache: dict[str, list[str]] = {}


def load_csv(f):
    if f not in _csv_cache:
        _csv_cache[f] = pd.read_csv(ROOT / f)
    return _csv_cache[f]


def load_txt(f):
    if f not in _txt_cache:
        _txt_cache[f] = (ROOT / f).read_text(encoding="utf-8").splitlines()
    return _txt_cache[f]


class Entry:
    def __init__(self, kind, doc=None, file=None, where=None, col=None, fmt=None, agg=None,
                 line_has=None, src=None, note="", where_note=None):
        self.kind, self.file, self.where, self.col, self.fmt, self.agg = kind, file, where or {}, col, fmt, agg
        self.line_has, self.src, self.note, self.where_note = line_has or [], src, note, where_note
        self.raw, self.line = None, None
        self.doc = doc
        self.resolve()

    def _mask(self, df):
        m = pd.Series(True, index=df.index)
        for k, v in self.where.items():
            if isinstance(v, (list, tuple, set)):
                m &= df[k].isin(list(v))
            elif isinstance(v, float):
                m &= (df[k] - v).abs() < 1e-9
            else:
                m &= df[k].astype(str) == str(v) if not isinstance(v, (int, bool)) else df[k] == v
        return m

    def resolve(self):
        if self.kind == "csv":
            df = load_csv(self.file)
            sub = df[self._mask(df)]
            if self.agg is None:
                if len(sub) != 1:
                    raise SystemExit(f"[csv] {self.file} {self.where} {self.col}: 匹配 {len(sub)} 行")
                v = sub.iloc[0][self.col]
            else:
                if len(sub) == 0:
                    raise SystemExit(f"[csv] {self.file} {self.where}: 无行")
                v = getattr(sub[self.col], self.agg)()
            self.raw = v
            fn = FMTS[self.fmt][0]
            self.doc = fn(v)
        elif self.kind == "text":
            lines = load_txt(self.file)
            hits = [i for i, ln in enumerate(lines) if all(h in ln for h in self.line_has) and (self.src in ln)]
            if len(hits) == 0:
                raise SystemExit(f"[text] {self.file}：找不到同时含 {self.line_has} 与 {self.src!r} 的行")
            self.line = hits[0] + 1
            self.raw = self.src
            if self.doc is None:
                self.doc = self.src
        elif self.kind == "design":
            self.raw = self.doc
        else:
            raise ValueError(self.kind)

    def where_desc(self):
        if self.kind == "csv":
            if self.where_note:
                return self.where_note + (f"；取 {self.agg}" if self.agg else "")
            w = "；".join(f"{k} = {v}" for k, v in self.where.items()) or "全部行"
            return w + (f"；取 {self.agg}" if self.agg else "")
        if self.kind == "text":
            return f"第 {self.line} 行，同行含：{'、'.join(self.line_has) if self.line_has else '无'}"
        return "无"

    def src_desc(self):
        if self.kind == "design":
            return "本文设计值（附录 A）"
        return f"`{self.file}`"

    def col_desc(self):
        if self.kind == "csv":
            return self.col
        if self.kind == "text":
            return f"原文 `{self.raw}`"
        return "无"

    def machine(self):
        def _py(o):
            if hasattr(o, "item"):
                return o.item()
            raise TypeError(type(o))
        if self.kind == "csv":
            d = {"where": self.where, "agg": self.agg, "fmt": self.fmt}
        elif self.kind == "text":
            d = {"src": self.src, "line_has": self.line_has}
        else:
            d = {}
        return json.dumps(d, ensure_ascii=False, default=_py)

    def fmt_desc(self):
        if self.kind == "csv":
            return FMTS[self.fmt][1]
        if self.kind == "text":
            return "照录原文" if self.doc == self.raw else "从原文取出数字；区间写作“至”，负号写作 −"
        return self.note or "设计值"


REG: dict[str, Entry] = {}


def C(id_, file, where, col, fmt, agg=None, note="", where_note=None):
    REG[id_] = Entry("csv", file=file, where=where, col=col, fmt=fmt, agg=agg, note=note, where_note=where_note)


def T(id_, file, src, doc=None, line_has=None):
    REG[id_] = Entry("text", file=file, src=src, doc=doc, line_has=line_has)


def D(id_, doc, note):
    REG[id_] = Entry("design", doc=doc, note=note)


TK = ["INTC", "NBIS", "LITE", "CBRS"]
SC = "src/cc_overvalued/options/select_calls.py"
STRAT = "research/STRATEGY_OPTION_SELLING.md"
SCREEN = f"{OPT}/SCREEN.md"
GT = f"{GATE}/GATE_TEST.md"

# ------------------------------------------------------------------ 定义与用户决定（原文）
T("thr15", SCREEN, "15% 以上", "15%", ["现价高于基准合理价"])
T("cov20", "CLAUDE.md", "20–30%", "20%", ["每只覆盖"])
T("cov30", "CLAUDE.md", "20–30%", "30%", ["每只覆盖"])
T("tenor", "CLAUDE.md", "期限 1–2 个月", "1 至 2", ["每只覆盖"])
T("dte_lo", SC, "DTE_MIN, DTE_MAX = 25, 70", "25")
T("dte_hi", SC, "DTE_MIN, DTE_MAX = 25, 70", "70")
T("minbid", SC, "MIN_BID = 0.05", "0.05")
T("spread15", SC, "MAX_SPREAD = 0.15", "15%")
T("capoi", SC, "CAP_OI = Fraction(1, 5)", "20%")
T("fee", SC, "FEE_PER_SHARE = 0.01", "0.01")
T("fee_ib", SC, "IB 0.65 美元/张", "0.65", ["FEE_PER_SHARE"])
T("erp", SC, "ERP = 0.05", "5%")
T("beta_lo", SC, "BETA_CLIP = (0.8, 2.0)", "0.8")
T("beta_hi", SC, "BETA_CLIP = (0.8, 2.0)", "2.0")
T("beta_weeks", SC, "BETA_WEEKS = 104", "104")
T("beta_min_weeks", SC, "BETA_MIN_WEEKS = 52", "52")
T("jump_min", SC, "MIN_JUMPS = 4", "4")
T("jump_start", SC, 'JUMP_START = pd.Timestamp("2018-01-01")', "2018")
T("mom_days", SC, "MOM_DAYS = 252", "252")
T("tie", SC, "TIE_DECIMALS = 4", "0.01", ["按 0.01 个百分点判并列"])
T("h12", SCREEN, "H = 12 个月", "12", ["(2) 估值回归（基准）"])
T("h2", SC, "H_BELIEF = 2.0 / 12.0", "2")
T("h6", SCREEN, "INTC 在 H = 6 个月时", "6")
T("h6_edge", SCREEN, "只比门槛高 0.02 个点", "0.02")
T("t56", SCREEN, "56 天内的平均速度", "56")
T("weekly_n", SCREEN, "共 469 张候选", "469")
T("cbrs_days", SCREEN, "CBRS 上市仅 92 个交易日", "92")
T("sig.gap.lo", SCREEN, "| +8.2 |", "8.2", ["| INTC | 72.1% | 63.9% |"])
T("sig.gap.hi", SCREEN, "| +17.7 |", "17.7", ["| LITE | 86.3% | 68.7% |"])
T("vc.gap", SCREEN, "σ_P − IV ≥ 5 个点", "5", ["| INTC | σ_P − IV ≥ 5 个点 |"])
# 原文档 v5.1
T("v5.dte", STRAT, "45–75 个日历日", "45 至 75", ["到期距签发日"])
T("v5.spread", STRAT, "中间价 ≤ 10%", "10%", ["1. 所选合约 bid > 0"])
T("v5.cum", STRAT, "的 15%", "15%", ["3. 单一合约累计卖出 ≤ 前一日未平仓量"])
T("v5.days", STRAT, "3 个交易日内卖完", "3", ["2. 单日可卖张数"])
T("v5.daycap_v", STRAT, "成交量 × 20%", "20%", ["2. 单日可卖张数"])
T("v5.daycap_oi", STRAT, "未平仓量 × 10%", "10%", ["2. 单日可卖张数"])
T("v5.med5", STRAT, "有 5 日数据后", "5", ["2. 单日可卖张数"])
T("v5.bigpos", STRAT, "≥ 200 张", "200", ["3. 期权持仓未接近交易所限额"])
T("e.wait", STRAT, "财报后 7–10 个交易日", "7 至 10", ["等待期来自估值研究"])
T("v5.step", STRAT, "每 2 分钟下调", "2", ["3. 每 2 分钟下调"])
T("v5.steps", STRAT, "最多 3 步到 bid", "3", ["3. 每 2 分钟下调"])
T("v5.child", STRAT, "子单 ≤ 单日上限的 25%", "25%")
T("v5.open15", STRAT, "避开开盘后 15 分钟", "15")
T("v5.close5", STRAT, "收盘前 5 分钟", "5", ["避开开盘后 15 分钟"])
T("v5.cancel", STRAT, "15:55 ET 前撤销当日未成交部分", "15:55", ["1. 单腿 SELL TO OPEN"])
T("v5.cancel_half", STRAT, "半日交易日 12:55", "12:55", ["1. 单腿 SELL TO OPEN"])
T("v5.exp1500", STRAT, "到期日 15:00 ET", "15:00", ["1. 到期日 15:00 ET"])
T("v5.pm2", STRAT, "±2% 以内", "2%", ["1. 到期日 15:00 ET"])
T("v5.occ", STRAT, "价内 ≥ 0.01 美元", "0.01", ["7. OCC 对到期价内"])
T("v5.sgt12", STRAT, "ET + 12 小时（夏令时）", "12", ["所有时点为美东时间"])
T("v5.sgt13", STRAT, "+ 13 小时（2026-11-01 至 2027-03-13）", "13", ["所有时点为美东时间"])
T("v5.delay", STRAT, "约 15 分钟延迟", "15", ["研究所用 Cboe 免费快照"])
T("cbrs.lock.sh", STRAT, "约 1,940 万股", "1,940", ["CBRS 第一批提前解禁"])
T("cbrs.lock.pct", STRAT, "约 8.2% 总股本", "8.2%", ["CBRS 第一批提前解禁"])
T("w.INTC", FCT + "/FACTS.md", "| 11.66% |", "11.66%", ["| INTC | 1,360,958 |"])

SS = "src/cc_overvalued/options/strategy_support.py"
RF = "research/RESEARCH_FINDINGS.md"
FACTS = FCT + "/FACTS.md"
B2MD = "research/phaseA/B2_reentry_variants.md"
T("last252", SS, "s.index[-1 - 252]", "252")
T("stress_days", SS, "STRESS_DAYS = 40", "40")
T("sim6", SS, "CYCLES = (6, 12)", "6")
T("sim12", SS, "CYCLES = (6, 12)", "12")
T("b2.04", "CLAUDE.md", "结果 0/4", "0/4", ["INTC 做更严格的检验"])
T("v5.30d", STRAT, "用约 30 天或周度到期的 call", "30")
T("max30", "CLAUDE.md", "最大 30%", "30%", ["仓位与市值正相关"])
T("gx10", GT, "x=10%、30 天", "10%", ["2019 至 2024 年门控开启日"])
T("gd30", GT, "x=10%、30 天", "30", ["2019 至 2024 年门控开启日"])
T("vc.d30", SCREEN, "取 30 天目标", "30")
T("vc.x10", SCREEN, "x = 10%", "10%", ["取 30 天目标"])
T("weekly_pass", SCREEN, "通过容量过滤的 0 张", "0")
T("n14", SCREEN, "14 张合约", "14", ["通过流动性与容量过滤的"])
T("h6_edge2", SCREEN, "0.02", "0.02", ["INTC 在 H = 6 个月时"])
T("dte3", SCREEN, "DTE 少 3 天", "3")
T("r.x10", B2MD, "x=10%, T=21 为基准", "10%")
T("b1.x10", FACTS, "x=10%", "10%", ["DoltHub 真实 bid，相对持有的每期总超额"])
T("b1.end252", FACTS, "终点为到期后 252 个交易日", "252")
T("b1.d30", FACTS, "约 30 天", "30", ["| INTC | 约 30 天 |"])
T("b1.d60", FACTS, "约 60 天", "60", ["| INTC | 约 60 天 |"])
T("v5.zero", STRAT, "| 未覆盖的空头 call | 0 | 硬限额 |", "0")
T("ivrv.d30", RF, "30 天 IV 减未来 21 日已实现波动", "30")
T("ivrv.d21", RF, "30 天 IV 减未来 21 日已实现波动", "21")
D("margin0", "0", "安全边际 μ* − μ(2) 的默认下限（研究口径为 0）")

# 设计值
D("L20", "20%", "ST-2 的累计超额率阈值 L")
D("k3", "3", "ST-3 的连续被行权次数 k")
D("alpha", "10%", "ST-5 校准检验的单侧显著性")
D("build_days", "5", "建仓期上限（交易日）")
D("hold_days", "2", "持有检验连续不通过的天数")
D("gate_days", "2", "门控状态确认所需的连续交易日")
D("reval_day", "7", "财报后重新估值的交易日（公告日为第 0 天）")
D("reval_within", "2", "价格触发后用户确认合理价的期限（交易日）")
D("moc1", "1%", "到期日按 MOC 买回的价内幅度门槛")
D("cyc6", "6", "首次正式评估所需的每只完成周期数")
D("m12", "12", "首次正式评估：首笔开仓满 12 个月")
D("r2days", "21", "R0 若采用，限时等待的交易日上限（对应 Phase A 的 R2）")
D("margin_ex", "2", "安全边际的示例值（个百分点）")
D("cost5", "5", "ask ≤ 0.05 美元时每张买回成本上限（美元）")

# ------------------------------------------------------------------ 输入与合约
INP = f"{OPT}/inputs.csv"
CON = f"{OPT}/strat_contracts.csv"
PK = f"{OPT}/strat_picks.csv"
for t in TK:
    C(f"S.{t}", INP, {"ticker": t}, "S_close_0925", "f2")
    C(f"n20.{t}", INP, {"ticker": t}, "n_contracts_20", "i")
    C(f"mu2.{t}", INP, {"ticker": t}, "mu_s2_reversion_H12", "p1")
    C(f"nc.{t}", f"{OPT}/screen_sensitivity.csv", {"ticker": t, "variant": "base"}, "n_candidates", "i")
    C(f"nf.{t}", f"{OPT}/screen_sensitivity.csv", {"ticker": t, "variant": "base"}, "n_pass_filters", "i")
    C(f"bias.{t}", CON, {"ticker": t, "contract": {"INTC": "11-20 K140", "NBIS": "11-20 K380", "LITE": "11-20 K1200", "CBRS": "11-20 K250"}[t]}, "iv_bias_adj", "x1")
C("sh.CBRS", INP, {"ticker": "CBRS"}, "shares_13f", "i")
C("tbill", INP, {"ticker": "INTC"}, "tbill_discount_pct", "q2")
C("r", INP, {"ticker": "INTC"}, "r_cont", "p2")
C("jn.INTC", INP, {"ticker": "INTC"}, "jump_n_used", "i")
C("jm.INTC", INP, {"ticker": "INTC"}, "jump_mean", "sp1")
C("jm.NBIS", INP, {"ticker": "NBIS"}, "jump_mean", "sp1")


def cw(t, k):
    return {"ticker": t, "contract": f"11-20 K{k}"}


C("ex.IVd.NBIS.K380", CON, cw("NBIS", 380), "excess_pct_s2_IVd", "q2")
C("ex.IVc.NBIS.K290", CON, cw("NBIS", 290), "excess_pct_s2_IVc", "q2")
C("ex.IVc.INTC.K140", CON, cw("INTC", 140), "excess_pct_s2_IVc", "q2")
C("mu.IVc.INTC.K140", CON, cw("INTC", 140), "mu_star_IVc", "p1")
C("bep.IVc.INTC.K140", CON, cw("INTC", 140), "breakeven_exp_price_IVc", "f2")
C("ber.IVc.INTC.K140", CON, cw("INTC", 140), "breakeven_exp_return_IVc", "p1")
C("mu.IVd.NBIS.K380", CON, cw("NBIS", 380), "mu_star_IVd", "p1")
C("bep.IVd.NBIS.K380", CON, cw("NBIS", 380), "breakeven_exp_price_IVd", "f2")
C("ber.IVd.NBIS.K380", CON, cw("NBIS", 380), "breakeven_exp_return_IVd", "p1")
C("mu.IVd.NBIS.K350", CON, cw("NBIS", 350), "mu_star_IVd", "p1")
C("margin.IVc.NBIS.K290", CON, cw("NBIS", 290), "margin_s2_IVc", "x2")
C("usd.IVc.INTC.K140", CON, cw("INTC", 140), "excess_usd_20_s2_IVc", "f0")
C("ivchain.INTC.K125", f"{OPT}/candidates_INTC.csv", {"expiry": "2026-11-20", "strike": 125.0}, "iv_chain", "p1")
C("sstar.INTC.K125", CON, cw("INTC", 125), "sigma_star_s2", "p1")
C("ivc.INTC", CON, cw("INTC", 125), "sigma_IVc", "p1")
C("iva.INTC", CON, cw("INTC", 125), "sigma_IVa", "p1")
C("vol.NBIS.K380", f"{OPT}/candidates_NBIS.csv", {"expiry": "2026-11-20", "strike": 380.0}, "volume_0925", "i")
C("cap.NBIS.K380", f"{OPT}/candidates_NBIS.csv", {"expiry": "2026-11-20", "strike": 380.0}, "v5_daily_cap", "i")
C("oi30.INTC.K140", f"{OPT}/candidates_INTC.csv", {"expiry": "2026-11-20", "strike": 140.0}, "n30_over_oi", "p1")
DIST = f"{OPT}/strat_cycle_dist.csv"
C("dist.INTC.K140.IVc.mean", DIST, {**cw("INTC", 140), "sigma_method": "IVc", "scenario": "s2"}, "mean_pct_analytic", "q2")
C("dist.INTC.K140.IVc.sd", DIST, {**cw("INTC", 140), "sigma_method": "IVc", "scenario": "s2"}, "sd_pct", "q1")
C("dist.INTC.K140.IVc.n", DIST, {**cw("INTC", 140), "sigma_method": "IVc", "scenario": "s2"}, "cycles_for_t2", "f0")
STR = f"{OPT}/strat_stress.csv"
C("st.INTC.K140.max.ret", STR, {**cw("INTC", 140), "window": "last252", "quantile": "max"}, "simple_return_40d", "sp0")
C("st.INTC.max.start", STR, {**cw("INTC", 140), "window": "last252", "quantile": "max"}, "max_start", "date")
C("st.INTC.K140.max.usd", STR, {**cw("INTC", 140), "window": "last252", "quantile": "max"}, "excess_usd_20pct", "af0")
C("st.INTC.K140.max.bp", STR, {**cw("INTC", 140), "window": "last252", "quantile": "max"}, "excess_bp_of_13f_total", "af0")
C("st.NBIS.K290.max.ret", STR, {**cw("NBIS", 290), "window": "last252", "quantile": "max"}, "simple_return_40d", "sp0")
C("st.LITE.K1200.max.ret", STR, {**cw("LITE", 1200), "window": "last252", "quantile": "max"}, "simple_return_40d", "sp0")
C("cbrs.win", STR, {**cw("CBRS", 250), "window": "since2018", "quantile": "max"}, "n_windows", "i")
SEL = f"{OPT}/selection.csv"
for t in TK:
    C(f"bel.{t}", SEL, {"ticker": t, "criterion": "belief_s3", "pick": "user_rule"}, "excess_pct_s2", "q2")
STOP = f"{OPT}/strat_stop_sim.csv"
STOP_SET = ["INTC|11-20 K140", "NBIS|11-20 K290", "CBRS|11-20 K250", "NBIS|11-20 K380", "INTC|11-20 K125", "LITE|11-20 K1200",
            "NBIS|11-20 K300", "CBRS|11-20 K260"]
_wn = ("(ticker, contract) ∈ {INTC 11-20 K140、NBIS 11-20 K290、CBRS 11-20 K250、NBIS 11-20 K380、INTC 11-20 K125、"
       "LITE 11-20 K1200、NBIS 11-20 K300、CBRS 11-20 K260}；world 以“原假设”开头；cycles = 6")
C("stop.lo", STOP, {"key": STOP_SET, "null_world": True, "cycles": 6}, "p_hit_L20", "p0", agg="min", where_note=_wn)
C("stop.hi", STOP, {"key": STOP_SET, "null_world": True, "cycles": 6}, "p_hit_L20", "p0", agg="max", where_note=_wn)
MON = f"{OPT}/strat_monitor_power.csv"
C("nret", MON, {"sigma_method": "IVc", "ticker": "INTC", "cycles": 1}, "n_returns", "i")
C("vol12", MON, {"sigma_method": "IVc", "ticker": "INTC", "cycles": 12}, "rel_se_realized_vol", "p1")
C("gg50", f"{OPT}/strat_g_grid.csv", {"ticker": "INTC", "g": 0.5, "sigma_method": "P"}, "g", "p0")
VC = f"{OPT}/screen_vol_forecast_check.csv"
for t in ["INTC", "LITE"]:
    C(f"vc.{t}.bp", VC, {"ticker": t, "sample": "σ_P − IV ≥ 5 个点"}, "bias_sigma_p", "x1")
    C(f"vc.{t}.bi", VC, {"ticker": t, "sample": "σ_P − IV ≥ 5 个点"}, "bias_iv", "ax1")
FE = f"{FCT}/facts_option_expiries.csv"
C("atm.INTC.1016", FE, {"ticker": "INTC", "expiry": "2026-10-16"}, "atm_iv", "p1")
C("atm.INTC.lo", FE, {"ticker": "INTC", "expiry": ["2026-10-23", "2026-10-30", "2026-11-06", "2026-11-20"]}, "atm_iv", "p1", agg="min")
C("atm.INTC.hi", FE, {"ticker": "INTC", "expiry": ["2026-10-23", "2026-10-30", "2026-11-06", "2026-11-20"]}, "atm_iv", "p1", agg="max")

# ------------------------------------------------------------------ 门控检验
C("g.now.INTC.v", f"{GATE}/gate_now.csv", {"ticker": "INTC", "multiple": "ps"}, "value", "f2")
C("g.now.INTC.m", f"{GATE}/gate_now.csv", {"ticker": "INTC", "multiple": "ps"}, "median_756", "f2")
C("g.now.INTC.g", f"{GATE}/gate_now.csv", {"ticker": "INTC", "multiple": "ps"}, "g", "p0")
C("g.now.LITE.v", f"{GATE}/gate_now.csv", {"ticker": "LITE", "multiple": "ps"}, "value", "f2")
C("g.now.LITE.m", f"{GATE}/gate_now.csv", {"ticker": "LITE", "multiple": "ps"}, "median_756", "f2")
C("g.now.LITE.g", f"{GATE}/gate_now.csv", {"ticker": "LITE", "multiple": "ps"}, "g", "p0")
for t in ["INTC", "LITE"]:
    C(f"g.on.{t}", f"{GATE}/gate_trigger_rates.csv", {"ticker": t, "gate": "gate_ps", "period": "期权面板期间"}, "share_on", "p0")
T("g.on2526.INTC", GT, "62%（INTC）", "62%", ["开启日有"])
T("g.on2526.LITE", GT, "54%（LITE）", "54%", ["开启日有"])
RP = f"{GATE}/bt_replay.csv"
for t in ["INTC", "LITE"]:
    C(f"g.replay.{t}.rule", RP, {"ticker": t, "subset": "规则：门控+更划算，选年化收益率最高"}, "E_exc_exp", "p2")
    C(f"g.replay.{t}.n", RP, {"ticker": t, "subset": "规则：门控+更划算，选年化收益率最高"}, "n_nonovl_exp", "i")
    C(f"g.replay.{t}.ctl", RP, {"ticker": t, "subset": "对照2：无门控，每日选年化收益率最高"}, "E_exc_exp", "p2")
    C(f"g.replay.{t}.nctl", RP, {"ticker": t, "subset": "对照2：无门控，每日选年化收益率最高"}, "n_nonovl_exp", "i")
    PS = f"{GATE}/bt_period_split.csv"
    base = {"ticker": t, "x": 0.1, "target_dte": 30}
    C(f"g.p1.{t}.on", PS, {**base, "period": "2019-2024", "gate_ps": 1, "earn": "全部"}, "E_exc_exp", "sp2")
    C(f"g.p1.{t}.off", PS, {**base, "period": "2019-2024", "gate_ps": 0, "earn": "全部"}, "E_exc_exp", "sp2")
    C(f"g.p2.{t}.on", PS, {**base, "period": "2025-2026", "gate_ps": 1, "earn": "全部"}, "E_exc_exp", "sp2")
    C(f"g.p2.{t}.earn", PS, {**base, "period": "2025-2026", "gate_ps": 1, "earn": "跨财报"}, "E_exc_exp", "sp2")
    MS = f"{GATE}/bt_mustar.csv"
    mb = {"ticker": t, "x": 0.1, "target_dte": 30, "subset": "门控开启"}
    C(f"g.cal.{t}.em", MS, mb, "mean_Eexc_mu2_model", "sp2")
    C(f"g.cal.{t}.er", MS, mb, "mean_exc_exp_realized", "sp2")
    C(f"g.cal.{t}.pm", MS, mb, "mean_Passign_mu2_model", "p0")
    C(f"g.cal.{t}.pr", MS, mb, "P_assign_realized", "p0")
    C(f"g.cal.{t}.p4", MS, mb, "mean_Passign_mu4_model", "p0")
    C(f"g.gmed.{t}", MS, mb, "g_median", "p0")
    C(f"g.mu2med.{t}", MS, mb, "mu2_median", "p1")
C("g.gmed.INTC60", f"{GATE}/bt_mustar.csv", {"ticker": "INTC", "x": 0.1, "target_dte": 60, "subset": "门控开启"}, "g_median", "p0")
T("g.cells", GT, "20 个格子（2 只 × 2 个期限 × 5 个价外幅度）", "20", ["【事实】20 个格子"])
T("g.cells.small", GT, "15 个格子的非重叠起点不足 30", "15", ["【事实】20 个格子"])
T("g.cells.small30", GT, "非重叠起点不足 30", "30", ["【事实】20 个格子"])
T("g.win756", GT, "过去 756 个交易日", "756", ["【假设】合理价"])
T("g.x115", GT, "1.15 × 合理价", "1.15", ["【假设】合理价"])

# ------------------------------------------------------------------ 既有研究
B1 = "research/phaseB/PHASE_B1_SUMMARY.md"
T("b1.INTC30.R0", B1, "**−5.19%**", "−5.19%", ["| INTC | 950 (1185) |"])
T("b1.INTC30.R1", B1, "**−0.87%**", "−0.87%", ["| INTC | 950 (1185) |"])
T("b1.INTC30.R1c", B1, "| −4.62% |", "−4.62%", ["| INTC | 950 (1185) |"])
T("b1.INTC60.R0", B1, "**−8.45%**", "−8.45%", ["| INTC | 692 (867) |"])
T("b1.INTC60.R1", B1, "**−2.35%**", "−2.35%", ["| INTC | 692 (867) |"])
T("b1.INTC60.R1c", B1, "| −10.28% |", "−10.28%", ["| INTC | 692 (867) |"])
T("b1.LITE30.R0", B1, "**−93.47%**", "−93.47%", ["| LITE | 876 (1088) |"])
T("b1.LITE30.R1", B1, "**−18.33%**", "−18.33%", ["| LITE | 876 (1088) |"])
T("b1.LITE30.R1c", B1, "| −20.08% |", "−20.08%", ["| LITE | 876 (1088) |"])
T("b1.LITE60.R0", B1, "**−95.99%**", "−95.99%", ["| LITE | 582 (728) |"])
T("b1.LITE60.R1", B1, "**−34.09%**", "−34.09%", ["| LITE | 582 (728) |"])
T("b1.LITE60.R1c", B1, "| −42.26% |", "−42.26%", ["| LITE | 582 (728) |"])
RF = "research/RESEARCH_FINDINGS.md"
T("b2.c1", RF, "−34.27% V0", "−34.27%", ["| C1 |"])
T("b2.spa", RF, "SPA p 0.453", "0.453", ["| C3 |"])
TR = "research/strategy/T_trim_execution.md"
T("tr.lo", TR, "-0.59% ~ -1.56%", "−0.59%", ["6. **INTC 一律 LMT**"])
T("tr.hi", TR, "-0.59% ~ -1.56%", "−1.56%", ["6. **INTC 一律 LMT**"])
T("tr.n6", TR, "6 个组合 CC−LMT 全为负", "6", ["6. **INTC 一律 LMT**"])
PA = "research/phaseA/B_breach_reentry_censor.csv"
C("pa.NBIS.p", PA, {"ticker": "NBIS", "x": 0.1, "T": 21}, "P_assigned", "p1")
C("pa.NBIS.be", PA, {"ticker": "NBIS", "x": 0.1, "T": 21}, "be_R1_cc", "p1")
C("pa.NBIS.bs", PA, {"ticker": "NBIS", "x": 0.1, "T": 21}, "bs_rv_premium_monthly", "p1")
C("pa.x", PA, {"ticker": "NBIS", "x": 0.1, "T": 21}, "x", "p0")
C("pa.T", PA, {"ticker": "NBIS", "x": 0.1, "T": 21}, "T", "i")
T("ivrv.lo", RF, "+0.0/+0.4/−1.8/−3.6/+0.3", "−3.6", ["30 天 IV 减未来 21 日已实现波动的均值"])
T("ivrv.hi", RF, "+0.0/+0.4/−1.8/−3.6/+0.3", "+0.4", ["30 天 IV 减未来 21 日已实现波动的均值"])
T("ivrv.INTC", RF, "+0.0/+0.4/−1.8/−3.6/+0.3", "−3.6", ["30 天 IV 减未来 21 日已实现波动的均值"])
T("ivrv.LITE", RF, "+0.0/+0.4/−1.8/−3.6/+0.3", "+0.3", ["30 天 IV 减未来 21 日已实现波动的均值"])
RR = "research/phaseA/B2_reentry_variants_summary.csv"
for t in ["INTC", "LITE"]:
    for rule in ["R0", "R1", "R2", "R3", "R4"]:
        C(f"r.{t}.{rule}", RR, {"ticker": t, "x": 0.1, "T": 21, "rule": rule}, "BE_monthly", "p2")
T("r.T21", "research/phaseA/B2_reentry_variants.md", "x=10%, T=21 为基准", "21")
T("r.w21", "research/phaseA/B2_reentry_variants.md", "限时 21 日", "21", ["| R2 限时 21 日 ≤K | 21 日内首次"])
T("r.w42", "research/phaseA/B2_reentry_variants.md", "限时 42 日", "42", ["| R3 限时 42 日 ≤K | 42 日内首次"])
T("r.w63", "research/phaseA/B2_reentry_variants.md", "限时 63 日", "63", ["| R4 限时 63 日 ≤K | 63 日内首次"])


# ------------------------------------------------------------------ v0.2 新增（审阅意见）
EXTRA = f"{OPT}/strat_doc_extras.csv"
SW = f"{OPT}/strat_sigE_windows.csv"
SCH = f"{OPT}/strat_exec_schedule.csv"
JS = f"{OPT}/strat_joint_stress.csv"
CP = f"{OPT}/strat_calib_power.csv"
SA, SB = "sgt 11-01 前（美东夏令时）", "sgt 11-01 起（美东标准时）"
CI = f"{OPT}/candidates_INTC.csv"
CN = f"{OPT}/candidates_NBIS.csv"


def XC(id_, key, fmt):
    C(id_, EXTRA, {"key": key}, "value", fmt)


# 设计值
D("gate_drop", "10%", "没有 F 时：收盘价比判定日收盘价低多少即暂停新开仓")
D("gate_stale", "25", "没有 F 时：用户判定超过多少个交易日未更新即暂停新开仓")
D("min_econ", "5,000", "按可成交张数计算的批次期望超额下限（美元）")
D("child_min", "1", "子单张数的下限（张）")
D("hold_time", "15:55", "持有检验的取价时点（ET）")
D("bb_days", "3", "买回时价差连续超过闸门的天数，之后按 ask 买回")
D("r1_time", "15:45", "R1：到期日取“现价”的时点（ET）")
D("moc_buf", "1.1", "R1 的 MOC：可用资金对预计买入金额的倍数")
D("tv010", "0.10", "提前指派关注：价内合约时间价值低于多少美元")
D("lim_dev", "5%", "IB 预防性限额：限价偏离 NBBO 中间价的上限")
D("ivcal_days", "20", "IV 来源校准：前推头多少个交易日同时计算 Cboe 收盘 IV")
D("ivcal_thr", "0.5", "IV 来源差异的修正阈值（波动率点）")
# 原文
T("exec_ticks", SS, "EXEC_TICKS = 2", "2")
T("exec_half", SS, "EXEC_HALF_SPREAD = 0.5", "0.5")
T("tick_thr", SS, "v[v >= 3]", "3")
T("pre_min_dte", SC, "IV_PRE_MIN_DTE = 7", "7")
T("v5.364", STRAT, "+ 364 天", "364", ["财报日期同时记录五个来源"])
T("v5.div3", STRAT, "(起始价 \u2212 bid) / 3", "3", ["3. 每 2 分钟下调"])
T("v5.tick1", STRAT, "max(1 个最小报价单位", "1", ["3. 每 2 分钟下调"])
T("v5.floor5", STRAT, "在 bid 停留 5 分钟", "5", ["3. 每 2 分钟下调"])
T("v5.wait30", STRAT, "≥ 30 分钟用新报价重来", "30", ["3. 每 2 分钟下调"])
T("v5.ivdiff.lo", STRAT, "差 0.26–1.68 个波动率点", "0.26")
T("v5.ivdiff.hi", STRAT, "差 0.26–1.68 个波动率点", "1.68")
T("v5.mom12", STRAT, "在 1–2 个月内没有预测力", "1 至 2")
T("v5.val13", STRAT, "估值对 1–3 个月收益无预测力", "1 至 3")
T("v5.prem.INTC", FACTS, "INTC \u22123.8、LITE \u22121.2 个点", "\u22123.8", ["财报窗口外事后溢价"])
T("v5.prem.LITE", FACTS, "INTC \u22123.8、LITE \u22121.2 个点", "\u22121.2", ["财报窗口外事后溢价"])
for _tk, _v in [("INTC", "\u22126.9"), ("NBIS", "\u22123.9"), ("LITE", "\u22120.6"), ("CBRS", "\u22124.3")]:
    T(f"skew.{_tk}", FACTS, f"25Δ put\u2212call {_v}", _v, [f"| {_tk} | 期权贵不贵 |"])
# 输入与合约
C("Sch.NBIS", INP, {"ticker": "NBIS"}, "S_chain_underlying", "f2")
C("bw.NBIS", INP, {"ticker": "NBIS"}, "beta_n_weeks", "i")
C("bw.CBRS", INP, {"ticker": "CBRS"}, "beta_n_weeks", "i")
C("bro.CBRS", INP, {"ticker": "CBRS"}, "beta_raw_own", "f2")
C("bru.CBRS", INP, {"ticker": "CBRS"}, "beta_raw_used", "f2")
C("atm.NBIS.1016", FE, {"ticker": "NBIS", "expiry": "2026-10-16"}, "atm_iv", "p1")
C("atm.NBIS.1106", FE, {"ticker": "NBIS", "expiry": "2026-11-06"}, "atm_iv", "p1")
C("async.NBIS.K290", CON, cw("NBIS", 290), "async_impact", "f2")
C("bs.NBIS.K380", CON, cw("NBIS", 380), "build_share_of_target", "p1")
C("cb.NBIS.K380", CON, cw("NBIS", 380), "cover_build_pct", "p1")
C("nb.NBIS.K380", CON, cw("NBIS", 380), "n_build_5d", "i")
C("exb.IVd.NBIS.K380", CON, cw("NBIS", 380), "excess_usd_build_s2_IVd", "f0")
C("dS.IVc.INTC.K140", CON, cw("INTC", 140), "dpmin_dS_IVc", "f2")
C("shi.IVc.INTC.K140", CON, cw("INTC", 140), "S_hi_offset_IVc", "f2")
C("mv2.INTC.K140", CON, cw("INTC", 140), "move_2min_usd", "f2")
C("mvp.IVc.INTC.K140", CON, cw("INTC", 140), "margin_volpts_IVc", "f1")
C("vega.INTC.K140", CON, cw("INTC", 140), "vega_usd_20", "f0")
C("mocsh.INTC.K140", CON, cw("INTC", 140), "moc_shares_20", "i")
C("mocusd.INTC.K140", CON, cw("INTC", 140), "moc_usd_20", "f0")
C("cap.INTC.K140", CI, {"expiry": "2026-11-20", "strike": 140.0}, "v5_daily_cap", "i")
C("vol.INTC.K140", CI, {"expiry": "2026-11-20", "strike": 140.0}, "volume_0925", "i")
C("vol.INTC.K135", CI, {"expiry": "2026-11-20", "strike": 135.0}, "volume_0925", "i")
for _m, _tk, _k in [("IVc", "INTC", 140), ("IVc", "NBIS", 290), ("IVc", "CBRS", 250), ("IVd", "NBIS", 380)]:
    C(f"em.{_m}.{_tk}.K{_k}", CON, cw(_tk, _k), f"exec_margin_{_m}", "f2")
    C(f"en.{_tk}.K{_k}", CON, cw(_tk, _k), "exec_need", "f2")
C("ivc.NBIS", CON, cw("NBIS", 380), "sigma_IVc", "p1")
C("ivc.CBRS", CON, cw("CBRS", 250), "sigma_IVc", "p1")
for _tk, _k in [("NBIS", 380), ("INTC", 140)]:
    C(f"sk.{_tk}.K{_k}", CON, cw(_tk, _k), "sigma_IVk", "p1")
    C(f"ss.{_tk}.K{_k}", CON, cw(_tk, _k), "sigma_star_s2", "p1")
C("mk.NBIS.K380", CON, cw("NBIS", 380), "mu_star_IVk", "p1")
C("mk.max", CON, {}, "mu_star_IVk", "p1", agg="max")
C("n_belief", CON, {"tag_task": "只靠信念"}, "tag_task", "i", agg="count")
C("dist.NBIS.K380.IVd.mean", DIST, {**cw("NBIS", 380), "sigma_method": "IVd", "scenario": "s2"}, "mean_pct_analytic", "q2")
C("dist.NBIS.K380.IVd.sd", DIST, {**cw("NBIS", 380), "sigma_method": "IVd", "scenario": "s2"}, "sd_pct", "q1")
C("dist.NBIS.K380.IVd.n", DIST, {**cw("NBIS", 380), "sigma_method": "IVd", "scenario": "s2"}, "cycles_for_t2", "f0")
# 选中
C("np.IVk", PK, {"sigma_method": "IVk"}, "n_pass", "i", agg="sum")
C("np.IVkd", PK, {"sigma_method": "IVkd"}, "n_pass", "i", agg="sum")
C("ux.IVc.NBIS", PK, {"ticker": "NBIS", "sigma_method": "IVc"}, "user_rule_exec", "raw")
C("ux.IVc.CBRS", PK, {"ticker": "CBRS", "sigma_method": "IVc"}, "user_rule_exec", "raw")
C("mx.IVc.INTC", PK, {"ticker": "INTC", "sigma_method": "IVc"}, "maxex_excess_pct_s2", "q2")
C("rj.n1.INTC", PK, {"ticker": "INTC", "sigma_method": "P_rawjump"}, "n_pass_s1", "i")
C("rj.pick.INTC", PK, {"ticker": "INTC", "sigma_method": "P_rawjump"}, "user_rule", "raw")
# σ_E 窗口、执行时点
for _tk in TK:
    C(f"sw.{_tk}.from", SW, {"ticker": _tk}, "undefined_from", "md")
    C(f"sw.{_tk}.to", SW, {"ticker": _tk}, "undefined_to", "md")
C("moc_cut", SCH, {"et": "15:50"}, "et", "raw")
for _et in ["09:30", "09:45", "15:00", "15:50", "15:55", "16:00"]:
    _h = _et.replace(":", "")
    C(f"sgt.{_h}.a", SCH, {"et": _et}, SA, "raw")
    C(f"sgt.{_h}.b", SCH, {"et": _et}, SB, "raw")
# 压力
C("u50", STR, {**cw("INTC", 140), "window": "uniform", "quantile": "+50%"}, "simple_return_40d", "sp0")
C("u100", STR, {**cw("INTC", 140), "window": "uniform", "quantile": "+100%"}, "simple_return_40d", "sp0")
C("st.INTC.K140.u50.bp", STR, {**cw("INTC", 140), "window": "uniform", "quantile": "+50%"}, "excess_bp_of_13f_total", "af0")
C("js.rep.100.usd", JS, {"set": "四只代表合约", "scenario": "+100%"}, "excess_usd_20pct", "af0")
C("js.rep.100.bp", JS, {"set": "四只代表合约", "scenario": "+100%"}, "excess_bp_13f_20pct", "af0")
# 停止条件与功效
for _tk, _k in [("NBIS", 380), ("INTC", 140)]:
    C(f"ph.{_tk}.K{_k}.null", STOP, {**cw(_tk, _k), "cycles": 6, "null_world": True}, "p_hit_L20", "p0")
    C(f"ph.{_tk}.K{_k}.mom", STOP, {**cw(_tk, _k), "cycles": 6, "world": "动量情景(4)"}, "p_hit_L20", "p0")
XC("lr.NBIS.K380", "st2_lr.NBIS.K380", "f1")
XC("lr.INTC.K140", "st2_lr.INTC.K140", "f1")
XC("stopL", "stop_L_pct_position", "p0")
C("pw.IVa.12.corr", CP, {"sigma_method": "IVa", "group": "四只合计", "cycles": 12}, "power_s4_corr", "p0")
C("pw.IVa.12.ind", CP, {"sigma_method": "IVa", "group": "四只合计", "cycles": 12}, "power_s4", "p0")
C("pw.IVd.6", CP, {"sigma_method": "IVd", "group": "NBIS", "cycles": 6}, "power_s4", "p0")
C("rm.lo", MON, {"cycles": 1, "sigma_method": ["IVc", "IVd"]}, "rel_margin", "p1", agg="min")
C("rm.hi", MON, {"cycles": 1, "sigma_method": ["IVc", "IVd"]}, "rel_margin", "p1", agg="max")
C("rr.lo", MON, {"cycles": 1}, "rel_err_rmse_1cycle", "p0", agg="min")
C("rr.hi", MON, {"cycles": 1}, "rel_err_rmse_1cycle", "p0", agg="max")
C("se1", MON, {"sigma_method": "IVc", "ticker": "INTC", "cycles": 1}, "rel_se_realized_vol", "p1")
# 派生数字（strategy_support.py 的键值表）
XC("avg_H12", "avg_ratio_H12", "p0")
XC("avg_H2", "avg_ratio_H2", "p0")
XC("mu2avg.INTC", "mu2_avg.INTC", "p1")
XC("mu2avg.NBIS", "mu2_avg.NBIS", "p1")
XC("mu2avg_diff", "mu2_avg_minus_mu2", "x1")
XC("margin_avg", "margin_avg.IVc.NBIS.K290", "x2")
XC("m2r.INTC", "mu2_minus_r.INTC", "x2")
XC("m2r.NBIS", "mu2_minus_r.NBIS", "x2")
XC("dte_0928", "dte_1120_from_0928", "i")
XC("tick.INTC", "tick_hi.INTC", "f2")
XC("tick.LITE", "tick_hi.LITE", "f2")
for _tk in ["INTC", "LITE"]:
    _w = {"ticker": _tk, "sample": "σ_P − IV ≥ 5 个点"}
    C(f"vc.{_tk}.ri", VC, _w, "rmse_iv", "x1")
    C(f"vc.{_tk}.rp", VC, _w, "rmse_sigma_p", "x1")
    C(f"vc.{_tk}.sh", VC, _w, "share_iv_closer", "p0")
    C(f"vc.{_tk}.ba", VC, {"ticker": _tk, "sample": "全部"}, "bias_iv", "sx1")
    XC(f"vc.se.{_tk}", f"vc.se_eff.{_tk}", "x1")
    XC(f"vc.nn.{_tk}", f"vc.n_nonovl.{_tk}", "i")

# ------------------------------------------------------------------ v0.3 新增（第三份审阅意见）
VD = f"{OPT}/strat_vol_discrim.csv"
C("pmm.lo", CON, {}, "pmin_minus_mid_IVk", "f2", agg="min")
C("pmm.hi", CON, {}, "pmin_minus_mid_IVk", "f2", agg="max")
C("pmm.IN.lo", CON, {"ticker": ["INTC", "NBIS"]}, "pmin_minus_mid_IVk", "f2", agg="min")
C("pmm.IN.hi", CON, {"ticker": ["INTC", "NBIS"]}, "pmin_minus_mid_IVk", "f2", agg="max")
C("pmm.IN.n", CON, {"ticker": ["INTC", "NBIS"]}, "pmin_minus_mid_IVk", "i", agg="count")
C("pga.n", CON, {"pmin_gt_ask_IVkd": True}, "pmin_gt_ask_IVkd", "i", agg="count")
C("gs.lo", CON, {}, "g_star_IVkd", "p1", agg="min")
C("gs.hi", CON, {}, "g_star_IVkd", "p1", agg="max")
C("np.IVdkd", PK, {"sigma_method": "IVd+IVkd"}, "n_pass", "i", agg="sum")
C("ivk.NBIS.K380", CON, cw("NBIS", 380), "iv_chain", "p1")
C("sd.NBIS.K380", CON, cw("NBIS", 380), "sigma_IVd", "p1")
C("pm.IVc.INTC.K140", CON, cw("INTC", 140), "p_min_s2_IVc", "f2")
C("sl.INTC.K140", CON, cw("INTC", 140), "exec_start_limit", "f2")
C("shis.IVc.INTC.K140", CON, cw("INTC", 140), "S_hi_offset_start_IVc", "f2")
C("bid.INTC.K140", CON, cw("INTC", 140), "bid", "f2")
C("js.INTC", INP, {"ticker": "INTC"}, "jump_shift_to_unit_mean", "ax1")
C("js.NBIS", INP, {"ticker": "NBIS"}, "jump_shift_to_unit_mean", "ax1")
C("vd.half.lo", VD, {}, "half_gap_rel_IVa", "p1", agg="min")
C("vd.half.hi", VD, {}, "half_gap_rel_IVa", "p1", agg="max")
C("vd.z6.hi", VD, {}, "z_6c", "f1", agg="max")
C("vd.z12.hi", VD, {}, "z_12c", "f1", agg="max")
C("vd.n.lo", VD, {}, "cycles_for_2se", "f0", agg="min")
C("vd.n.hi", VD, {}, "cycles_for_2se", "f0", agg="max")


# ------------------------------------------------------------------ 表格
class Cat:
    """复合单元格：按模板把几条数字拼成一格；每条数字单独登记（编号加 #序号）。"""

    def __init__(self, tmpl, *entries):
        self.tmpl, self.entries = tmpl, entries


class Table:
    def __init__(self, tid, headers):
        self.tid, self.headers, self.rows = tid, headers, []

    def add(self, cells, label):
        out = []
        for j, c in enumerate(cells):
            if isinstance(c, Entry):
                key = f"{self.tid}[{label}|{self.headers[j]}]"
                REG[key] = c
                out.append(c.doc)
            elif isinstance(c, Cat):
                for i, e in enumerate(c.entries):
                    REG[f"{self.tid}[{label}|{self.headers[j]}#{i}]"] = e
                out.append(c.tmpl.format(*[e.doc for e in c.entries]))
            else:
                out.append(str(c))
        self.rows.append(out)

    def md(self):
        lines = ["| " + " | ".join(self.headers) + " |", "|" + "---|" * len(self.headers)]
        lines += ["| " + " | ".join(r) + " |" for r in self.rows]
        return "\n".join(lines)


def E(file, where, col, fmt, agg=None):
    return Entry("csv", file=file, where=where, col=col, fmt=fmt, agg=agg)


TABLES = {}


def t01():
    t = Table("表0.1", ["标的", "候选", "通过过滤", "σ_P（研究基准）", "IVa", "IVb", "IVc", "IVd（单独）", "IVk", "IVkd",
                        "IVd 且 IVkd（本文推荐）"])
    for tk in TK:
        row = [tk, E(f"{OPT}/screen_sensitivity.csv", {"ticker": tk, "variant": "base"}, "n_candidates", "i"),
               E(f"{OPT}/screen_sensitivity.csv", {"ticker": tk, "variant": "base"}, "n_pass_filters", "i")]
        for m in ["P", "IVa", "IVb", "IVc", "IVd", "IVk", "IVkd", "IVd+IVkd"]:
            row.append(E(PK, {"ticker": tk, "sigma_method": m}, "n_pass", "i"))
        t.add(row, tk)
    return t


def _belief_pick(tk):
    b = load_csv(SEL)
    b = b[(b.ticker == tk) & (b.criterion == "belief_s3") & (b.pick == "user_rule")].iloc[0]
    return f"{pd.Timestamp(b.expiry):%m-%d} K{float(b.strike):g}"


def t02():
    t = Table("表0.2", ["标的", "σ_P", "IVd 且 IVkd（本文推荐）", "IVd（单独）", "IVc", "IVb", "IVa", "信念情景 (3)"])
    for tk in TK:
        row = [tk]
        for m in ["P", "IVd+IVkd", "IVd", "IVc", "IVb", "IVa"]:
            row.append(E(PK, {"ticker": tk, "sigma_method": m}, "user_rule", "raw"))
        row.append(_belief_pick(tk))
        t.add(row, tk)
    return t


KEY_ROWS = [("IVd", "NBIS", 380), ("IVc", "INTC", 140), ("IVc", "NBIS", 290), ("IVc", "CBRS", 250)]
# v0.3：表 0.3 只列会执行的合约（IVc 下 NBIS K290、CBRS K250 执行边际不足，改列 user_rule_exec 的 K300、K260）
KEY_ROWS_EXEC = [("IVd", "NBIS", 380), ("IVc", "INTC", 140), ("IVc", "NBIS", 300), ("IVc", "CBRS", 260)]
KEY_ROWS_ALL = KEY_ROWS + [("IVc", "NBIS", 300), ("IVc", "CBRS", 260)]


def cand(tk):
    return f"{OPT}/candidates_{tk}.csv"


def cwh(tk, k):
    return {"expiry": "2026-11-20", "strike": float(k)}


def t03():
    t = Table("表0.3", ["合约（口径）", "比现价高", "bid", "年化收益", "盈亏平衡价（到期平均价低于它就划算）", "被行权概率 (2) / (4)",
                        "5 日可建张数", "可建覆盖", "权利金（美元，可建张数）", "期望超额（美元，可建张数）", "标签"])
    con = load_csv(CON)
    for m, tk, k in KEY_ROWS_EXEC:
        w = cw(tk, k)
        o = con[(con.ticker == tk) & (con.contract == f"11-20 K{k}")].iloc[0]
        # 标签：该口径下的标签只在平值口径下成立时（IVk 不通过），注明 IVk 下的标签
        tag = (E(CON, w, f"tag_{m}", "raw") if bool(o.pass_s2_IVk)
               else Cat("{}（仅平值口径；IVk 下为{}）", E(CON, w, f"tag_{m}", "raw"), E(CON, w, "tag_IVk", "raw")))
        t.add([f"{tk} 11-20 K{k}（{m}）", E(CON, w, "otm_pct", "q1"), E(CON, w, "bid", "f2"), E(CON, w, "ann_bid_yield", "p1"),
               E(CON, w, f"breakeven_exp_price_{m}", "f2"),
               Cat("{} / {}", E(CON, w, f"p_assign_s2_{m}", "p1"), E(CON, w, f"p_assign_s4_{m}", "p1")),
               E(CON, w, "n_build_5d", "i"), E(CON, w, "cover_build_pct", "p1"), E(CON, w, "premium_usd_build", "f0"),
               E(CON, w, f"excess_usd_build_s2_{m}", "f0"), tag], f"{m} {tk} K{k}")
    return t


def t04():
    t = Table("表0.4", ["合约", "情景", "40 日涨幅", "到期超额（美元，20% 覆盖）", "占 13F 申报总市值（基点）"])
    for tk, k, m in [("NBIS", 380, "IVd"), ("INTC", 140, "IVc")]:
        w = {**cw(tk, k), "window": "last252", "quantile": "max"}
        t.add([f"{tk} 11-20 K{k}（{m}）", "过去一年最大", E(STR, w, "simple_return_40d", "sp0"), E(STR, w, "excess_usd_20pct", "f0"),
               E(STR, w, "excess_bp_of_13f_total", "f0")], f"{tk} K{k}")
    for name, s in [("四只代表合约同时（INTC K140、NBIS K380、LITE K1200、CBRS K250）", "四只代表合约"),
                    ("IVc 执行边际后选中的三只同时（INTC K140、NBIS K300、CBRS K260）", "IVc 用户规则（执行边际）")]:
        w = {"set": s, "scenario": "+100%"}
        t.add([name, "统一涨幅", E(JS, w, "scenario", "raw"), E(JS, w, "excess_usd_20pct", "f0"), E(JS, w, "excess_bp_13f_20pct", "f0")], s)
    return t


def t21():
    t = Table("表2.0", ["名字", "现价 S（09-25）", "合理价上限 S / 1.15"])
    for tk in TK:
        t.add([tk, E(f"{OPT}/strat_gate_bounds.csv", {"ticker": tk}, "S", "f2"),
               E(f"{OPT}/strat_gate_bounds.csv", {"ticker": tk}, "fair_upper_bound", "f2")], tk)
    return t


def t31():
    t = Table("表3.1", ["标的", "S", "β 原始（周数）", "β 使用", "RV20（剔除财报）", "RV63（剔除财报）", "σ_P", "μ(1)", "μ(2)", "μ(3)", "μ(4)"])
    for tk in TK:
        w = {"ticker": tk}
        if tk == "CBRS":
            beta = Cat("{}（自身 {} 周）→ 同业中位 {}", E(INP, w, "beta_raw_own", "f2"), E(INP, w, "beta_n_weeks", "i"),
                       E(INP, w, "beta_raw_used", "f2"))
        else:
            beta = Cat("{}（{} 周）", E(INP, w, "beta_raw_own", "f2"), E(INP, w, "beta_n_weeks", "i"))
        t.add([tk, E(INP, w, "S_close_0925", "f2"), beta, E(INP, w, "beta_clipped", "f2"),
               E(INP, w, "rv20_ex_earn", "p1"), E(INP, w, "rv63_ex_earn", "p1"), E(INP, w, "sigma_p", "p1"),
               E(INP, w, "mu_s1_no_view", "p1"), E(INP, w, "mu_s2_reversion_H12", "p1"), E(INP, w, "mu_s3_belief_H2", "p1"),
               E(INP, w, "mu_s4_momentum", "p1")], tk)
    return t


def t32():
    t = Table("表3.2", ["标的", "下一次财报（估算）", "时段", "反应日", "跳空来源", "样本数", "标准差", "IV 隐含 σ_E", "ln E[e^J]（平移时从每个跳空中减去）"])
    for tk in TK:
        w = {"ticker": tk}
        src = "IV 隐含正态" if tk == "CBRS" else "自身历史"
        t.add([tk, E(INP, w, "next_earnings", "md"), E(INP, w, "next_timing", "raw"), E(INP, w, "next_reaction_day", "md"),
               src, E(INP, w, "jump_n_used", "i"), E(INP, w, "jump_sd", "p1"), E(INP, w, "iv_implied_event_sd", "p1"),
               E(INP, w, "jump_shift_to_unit_mean", "sp1")], tk)
    return t


REP = {"INTC": 140, "NBIS": 380, "LITE": 1200, "CBRS": 250}


def t34():
    t = Table("表3.4", ["标的", "代表合约", "σ*", "σ_P", "IVa", "IVb", "IVc", "IVd", "IVk", "IVkd", "11-20 ATM IV"])
    for tk in TK:
        w = cw(tk, REP[tk])
        row = [tk, f"11-20 K{REP[tk]}", E(CON, w, "sigma_star_s2", "p1")]
        row += [E(CON, w, f"sigma_{m}", "p1") for m in ["P", "IVa", "IVb", "IVc", "IVd", "IVk", "IVkd"]]
        row.append(E(CON, w, "iv_atm_own_expiry", "p1"))
        t.add(row, tk)
    return t


def t35():
    t = Table("表3.5", ["标的", "样本", "日期数", "σ_P 偏差（个点）", "IV 偏差（个点）", "σ_P RMSE", "IV RMSE", "IV 更接近的比例"])
    for tk in ["INTC", "LITE"]:
        for smp in ["全部", "σ_P − IV ≥ 5 个点"]:
            w = {"ticker": tk, "sample": smp}
            t.add([tk, smp, E(VC, w, "n_dates", "i"), E(VC, w, "bias_sigma_p", "sx1"), E(VC, w, "bias_iv", "sx1"),
                   E(VC, w, "rmse_sigma_p", "x1"), E(VC, w, "rmse_iv", "x1"), E(VC, w, "share_iv_closer", "p0")], f"{tk} {smp}")
    return t


def t36():
    t = Table("表3.6", ["口径", "标的", "用户规则选中", "年化收益", "期望超额", "被行权概率", "期望超额最高", "年化收益（对照）",
                        "期望超额（对照）", "被行权概率（对照）"])
    pk = load_csv(PK)
    for m in ["IVd", "IVc", "IVa"]:
        for tk in TK:
            r = pk[(pk.ticker == tk) & (pk.sigma_method == m)].iloc[0]
            if r.user_rule == "无":
                continue
            w = {"ticker": tk, "sigma_method": m}
            t.add([m, tk, E(PK, w, "user_rule", "raw"), E(PK, w, "user_ann_yield", "p1"), E(PK, w, "user_excess_pct_s2", "q2"),
                   E(PK, w, "user_p_assign_s2", "p1"), E(PK, w, "max_excess", "raw"), E(PK, w, "maxex_ann_yield", "p1"),
                   E(PK, w, "maxex_excess_pct_s2", "q2"), E(PK, w, "maxex_p_assign_s2", "p1")], f"{m} {tk}")
    return t


T37_LETTER = {"INTC": "a", "NBIS": "b", "LITE": "c", "CBRS": "d"}


def t37(tk):
    t = Table(f"表3.7{T37_LETTER[tk]}", ["合约", "虚值", "bid / ask", "年化 bid 收益", "20% 张数占 OI", "单日上限", "σ*", "μ* σ_P", "μ* IVc",
                                        "μ* IVd", "期望超额 IVc", "期望超额 IVd", "被行权概率 IVc (2)", "被行权概率 IVc (4)"])
    con = load_csv(CON)
    for _, o in con[con.ticker == tk].iterrows():
        k = int(o.strike)
        w = cw(tk, k)
        t.add([f"11-20 K{k}", E(CON, w, "otm_pct", "q1"), Cat("{} / {}", E(CON, w, "bid", "f2"), E(CON, w, "ask", "f2")),
               E(CON, w, "ann_bid_yield", "p1"), E(cand(tk), cwh(tk, k), "n20_over_oi", "p1"), E(cand(tk), cwh(tk, k), "v5_daily_cap", "i"),
               E(CON, w, "sigma_star_s2", "p1"), E(CON, w, "mu_star_P", "p1"), E(CON, w, "mu_star_IVc", "p1"),
               E(CON, w, "mu_star_IVd", "p1"), E(CON, w, "excess_pct_s2_IVc", "sq2"), E(CON, w, "excess_pct_s2_IVd", "sq2"),
               E(CON, w, "p_assign_s2_IVc", "p1"), E(CON, w, "p_assign_s4_IVc", "p1")], f"K{k}")
    return t


def t37e():
    t = Table("表3.7e", ["合约（口径）", "μ*", "期望超额 (1)", "期望超额 (2)", "期望超额 (3)", "期望超额 (4)", "被行权概率 (1)",
                         "被行权概率 (2)", "被行权概率 (3)", "被行权概率 (4)", "覆盖 20% 张数", "占 OI"])
    for m, tk, k in KEY_ROWS_ALL:
        w = cw(tk, k)
        row = [f"{tk} 11-20 K{k}（{m}）", E(CON, w, f"mu_star_{m}", "p1")]
        row += [E(CON, w, f"excess_pct_s{i}_{m}", "sq2") for i in (1, 2, 3, 4)]
        row += [E(CON, w, f"p_assign_s{i}_{m}", "p1") for i in (1, 2, 3, 4)]
        row += [E(CON, w, "n_contracts_20", "i"), E(cand(tk), cwh(tk, k), "n20_over_oi", "p1")]
        t.add(row, f"{m} {tk} K{k}")
    return t


def t38():
    t = Table("表3.8", ["g", "μ(2)：INTC", "μ(2)：其余三只", "σ_P", "IVa", "IVc", "IVd"])
    gg = load_csv(f"{OPT}/strat_g_grid.csv")
    for g in sorted(gg.g.unique()):
        g = float(g)
        row = [E(f"{OPT}/strat_g_grid.csv", {"ticker": "INTC", "g": g, "sigma_method": "P"}, "g", "p0"),
               E(f"{OPT}/strat_g_grid.csv", {"ticker": "INTC", "g": g, "sigma_method": "P"}, "mu2", "p1"),
               E(f"{OPT}/strat_g_grid.csv", {"ticker": "NBIS", "g": g, "sigma_method": "P"}, "mu2", "p1")]
        for m in ["P", "IVa", "IVc", "IVd"]:
            row.append(Cat(" / ".join(["{}"] * len(TK)),
                           *[E(f"{OPT}/strat_g_grid.csv", {"ticker": tk, "g": g, "sigma_method": m}, "n_pass", "i") for tk in TK]))
        t.add(row, f"g={g}")
    return t


def t39():
    t = Table("表3.9", ["合约", "μ*（平移）", "μ*（不平移）", "μ(1)", "μ(2)", "期望超额 (2)（不平移）", "期望超额 (2)（平移）"])
    for k in [125, 130, 140, 150]:
        w = cw("INTC", k)
        t.add([f"11-20 K{k}", E(CON, w, "mu_star_P", "p1"), E(CON, w, "mu_star_rawjump_P", "p1"), E(CON, w, "mu_s1", "p1"),
               E(CON, w, "mu_s2", "p1"), E(CON, w, "excess_pct_s2_rawjump_P", "sq2"), E(CON, w, "excess_pct_s2_P", "sq2")], f"K{k}")
    return t


def t41():
    H = f"{FCT}/facts_holdings.csv"
    t = Table("表4.1", ["标的", "13F 股数", "占 13F 申报总市值", "覆盖", "张数", "名义金额（美元）", "名义金额占 13F 申报总市值"])
    for tk in TK:
        for cov in [0.2, 0.3]:
            w = {"ticker": tk, "cover_pct": cov}
            t.add([tk, E(H, w, "shares_13f", "i"), E(H, w, "pct_of_13f_total_0630", "p2"), E(H, w, "cover_pct", "p0"),
                   E(H, w, "contracts", "i"), E(H, w, "notional_covered_usd_0925", "f0"), E(H, w, "notional_pct_of_13f_total_0630", "p2")],
                  f"{tk} {cov}")
    return t


def t42a():
    t = Table("表4.2a", ["口径", "合约", "bid", "ask", "p_min", "余量 bid − p_min", "执行边际下限", "余量（波动率点）",
                         "标的不同步 Δ·ΔS", "执行边际是否通过"])
    for m, tk, k in KEY_ROWS_ALL:
        w = cw(tk, k)
        t.add([m, f"{tk} 11-20 K{k}", E(CON, w, "bid", "f2"), E(CON, w, "ask", "f2"), E(CON, w, f"p_min_s2_{m}", "f2"),
               E(CON, w, f"exec_margin_{m}", "f2"), E(CON, w, "exec_need", "f2"), E(CON, w, f"margin_volpts_{m}", "f1"),
               E(CON, w, "async_impact", "f2"), E(CON, w, f"exec_ok_{m}", "yn")], f"{m} {tk} K{k}")
    return t


def t42b():
    t = Table("表4.2b", ["口径", "合约", "09-25 成交量", "OI", "单日上限", "按单日上限建满 20% 所需天数", "5 日可建张数", "占目标",
                         "20% 覆盖的 vega（美元/波动率点）"])
    for m, tk, k in KEY_ROWS_ALL:
        w = cw(tk, k)
        t.add([m, f"{tk} 11-20 K{k}", E(cand(tk), cwh(tk, k), "volume_0925", "i"), E(cand(tk), cwh(tk, k), "open_interest", "i"),
               E(cand(tk), cwh(tk, k), "v5_daily_cap", "i"), E(cand(tk), cwh(tk, k), "v5_days_20", "i"),
               E(CON, w, "n_build_5d", "i"), E(CON, w, "build_share_of_target", "p1"), E(CON, w, "vega_usd_20", "f0")],
              f"{m} {tk} K{k}")
    return t


def t43():
    t = Table("表4.3", ["标的", "估算日", "时段", "反应日", "备选日期", "11-20 到期是否跨越"])
    for tk in TK:
        w = {"ticker": tk}
        alt = load_csv(INP).set_index("ticker").loc[tk, "earnings_alt"]
        alt = "无" if (isinstance(alt, float) and math.isnan(alt)) else alt
        t.add([tk, E(INP, w, "next_earnings", "md"), E(INP, w, "next_timing", "raw"), E(INP, w, "next_reaction_day", "md"),
               alt, E(cand(tk), cwh(tk, REP[tk]), "crosses_earnings", "yn")], tk)
    return t


def t44():
    t = Table("表4.4", ["口径", "合约", "μ*（按 bid）", "μ*（按 ask）", "μ(2)"])
    for m, tk, k in KEY_ROWS_ALL:
        w = cw(tk, k)
        t.add([m, f"{tk} 11-20 K{k}", E(CON, w, f"mu_star_{m}", "p1"), E(CON, w, f"mu_star_ask_{m}", "p1"), E(CON, w, "mu_s2", "p1")],
              f"{m} {tk} K{k}")
    return t


STOP_ROWS = [("NBIS", 380, "IVd 用户规则"), ("INTC", 140, "IVc 用户规则"), ("NBIS", 290, "IVc 用户规则"),
             ("CBRS", 250, "IVc 用户规则"), ("INTC", 125, "IVa 用户规则"), ("LITE", 1200, "IVa 用户规则"),
             ("NBIS", 300, "IVc 执行边际后"), ("CBRS", 260, "IVc 执行边际后")]


def t52():
    t = Table("表5.2", ["合约", "角色", "模拟口径", "单周期期望超额", "6 周期内累计落后 ≥ 20%：模型成立", "累计落后：动量",
                        "6 周期内连续 ≥ 3 次被行权：模型成立", "连续被行权：动量", "补回 20% 所需周期"])
    for tk, k, role in STOP_ROWS:
        c = f"11-20 K{k}"
        wn = {"ticker": tk, "contract": c, "cycles": 6, "null_world": True}
        wm = {"ticker": tk, "contract": c, "cycles": 6, "world": "动量情景(4)"}
        t.add([f"{tk} {c}", role, E(STOP, wn, "sigma_method", "raw"), E(STOP, wn, "mean_cycle_analytic_pct", "sq2"),
               E(STOP, wn, "p_hit_L20", "p0"), E(STOP, wm, "p_hit_L20", "p0"), E(STOP, wn, "p_run_ge3", "p1"),
               E(STOP, wm, "p_run_ge3", "p1"), E(STOP, wn, "recover_cycles_L20", "f0")], f"{tk} K{k}")
    return t


STRESS_ROWS = [("INTC", 140), ("NBIS", 290), ("NBIS", 300), ("NBIS", 380), ("LITE", 1200), ("CBRS", 250), ("CBRS", 260)]


def t53():
    t = Table("表5.3", ["合约", "情景", "40 日涨幅", "到期超额占现价", "美元（20% 覆盖）", "占该只持仓", "占 13F 申报总市值（基点）"])
    for tk, k in STRESS_ROWS:
        c = f"11-20 K{k}"
        scen = [("过去一年最大", "last252", "max"), ("统一 +50%", "uniform", "+50%"), ("统一 +100%", "uniform", "+100%")]
        if tk == "CBRS":
            scen = scen[1:]
        for name, win, q in scen:
            w = {"ticker": tk, "contract": c, "window": win, "quantile": q}
            t.add([f"{tk} {c}", name, E(STR, w, "simple_return_40d", "sp0"), E(STR, w, "excess_pct_of_S", "q1"),
                   E(STR, w, "excess_usd_20pct", "f0"), E(STR, w, "excess_pct_of_name_position", "q1"),
                   E(STR, w, "excess_bp_of_13f_total", "f0")], f"{tk} K{k} {name}")
    return t


def t71():
    t = Table("表7.1", ["合约", "口径", "期望超额", "标准差", "5% 分位", "被行权概率", "所需周期"])
    for tk, k, m in [("NBIS", 380, "IVd"), ("INTC", 140, "IVc"), ("INTC", 150, "IVc"), ("NBIS", 290, "IVc"),
                     ("NBIS", 300, "IVc"), ("CBRS", 250, "IVc"), ("CBRS", 260, "IVc"), ("INTC", 125, "IVa"), ("LITE", 1200, "IVa")]:
        w = {**cw(tk, k), "sigma_method": m, "scenario": "s2"}
        t.add([f"{tk} 11-20 K{k}", m, E(DIST, w, "mean_pct_analytic", "q2"), E(DIST, w, "sd_pct", "q1"), E(DIST, w, "p05_pct", "q1"),
               E(DIST, w, "p_assign_analytic", "p1"), E(DIST, w, "cycles_for_t2", "f0")], f"{tk} K{k} {m}")
    return t


def t72():
    t = Table("表7.2", ["口径", "组合", "周期", "张数", "预期次数：情景 (2)", "预期次数：情景 (4)", "临界次数（独立）", "实际显著性（独立）",
                        "功效（独立）", "独立临界值在相关下的显著性", "临界次数（相关）", "功效（相关）"])
    cp = load_csv(CP)
    for _, r in cp.iterrows():
        w = {"sigma_method": r.sigma_method, "group": r.group, "cycles": int(r.cycles)}
        t.add([r.sigma_method, r.group, E(CP, w, "cycles", "i"), E(CP, w, "n_contracts", "i"), E(CP, w, "exp_null_s2", "f1"),
               E(CP, w, "exp_alt_s4", "f1"), E(CP, w, "critical_count", "i"), E(CP, w, "size_at_crit", "p1"),
               E(CP, w, "power_s4", "p1"), E(CP, w, "size_corr_at_indep_crit", "p1"), E(CP, w, "critical_count_corr", "i"),
               E(CP, w, "power_s4_corr", "p1")], f"{r.sigma_method} {r.group} {r.cycles}")
    return t


def t73():
    t = Table("表7.3", ["合约", "口径", "σ 预测值", "σ*", "σ* 高出 σ 的比例", "1 个周期", "6 个周期", "12 个周期",
                        "按表 3.5 RMSE 估的单周期误差"])
    mon = load_csv(MON)
    for tk, k, m in [("NBIS", 380, "IVd"), ("INTC", 140, "IVc"), ("NBIS", 290, "IVc"), ("CBRS", 250, "IVc")]:
        w = {"sigma_method": m, "ticker": tk, "contract": f"11-20 K{k}"}
        src = mon[(mon.sigma_method == m) & (mon.ticker == tk) & (mon.contract == f"11-20 K{k}") & (mon.cycles == 1)].iloc[0]
        rm = E(MON, {**w, "cycles": 1}, "rel_err_rmse_1cycle", "p1")
        rm = rm if src.rel_err_rmse_src == "自身" else Cat("无数据，按 {} 近似", rm)
        t.add([f"{tk} 11-20 K{k}", m, E(MON, {**w, "cycles": 1}, "sigma_open", "p1"), E(MON, {**w, "cycles": 1}, "sigma_star_s2", "p1"),
               E(MON, {**w, "cycles": 1}, "rel_margin", "p1"), E(MON, {**w, "cycles": 1}, "rel_se_realized_vol", "p1"),
               E(MON, {**w, "cycles": 6}, "rel_se_realized_vol", "p1"), E(MON, {**w, "cycles": 12}, "rel_se_realized_vol", "p1"),
               rm], f"{tk} K{k} {m}")
    return t


def t74():
    t = Table("表7.4", ["标的", "σ_P", "IVa", "相差（个点）", "差距的一半（相对 IVa）", "单周期误差（表 3.5 RMSE）",
                        "6 个周期：标准误", "6 个周期：倍数", "12 个周期：标准误", "12 个周期：倍数", "达到 2 个标准误所需周期"])
    vd = load_csv(VD)
    for tk in TK:
        w = {"ticker": tk}
        rm = E(VD, w, "rel_err_rmse_1cycle", "p1")
        rm = rm if vd.set_index("ticker").loc[tk, "rel_err_rmse_src"] == "自身" else Cat("无数据，按 {} 近似", rm)
        t.add([tk, E(VD, w, "sigma_P", "p1"), E(VD, w, "sigma_IVa", "p1"), E(VD, w, "gap_volpts", "f1"),
               E(VD, w, "half_gap_rel_IVa", "p1"), rm, E(VD, w, "se_6c", "p1"), E(VD, w, "z_6c", "f1"),
               E(VD, w, "se_12c", "p1"), E(VD, w, "z_12c", "f1"), E(VD, w, "cycles_for_2se", "f0")], tk)
    return t


BUILDERS = {"t01_pass": t01, "t02_picks": t02, "t03_key": t03, "t04_stress": t04, "t21_bounds": t21, "t31_inputs": t31,
            "t32_jumps": t32, "t34_sigmas": t34, "t35_volcheck": t35, "t36_rule_vs_max": t36, "t37_INTC": lambda: t37("INTC"),
            "t37_NBIS": lambda: t37("NBIS"), "t37_LITE": lambda: t37("LITE"), "t37_CBRS": lambda: t37("CBRS"), "t37e_scen": t37e,
            "t38_ggrid": t38, "t39_rawjump": t39, "t41_cover": t41, "t42a_pmin": t42a, "t42b_cap": t42b, "t43_earn": t43,
            "t44_ask": t44, "t52_stop": t52, "t53_stress": t53, "t71_power": t71, "t72_calib": t72, "t73_vol": t73,
            "t74_discrim": t74}

# ------------------------------------------------------------------ 渲染与登记
ALLOWED_DIGITS = [
    r"\d+ 月第一周", r"\d{4} 至 \d{4} 年", r"σ²/2", r"σ² / 2", r"σ²T / 2", r"1 / √\(2n\)", r"V0", r"= 0\b",
    r"DTB3", r"IV30", r"D\d+", r"1 − 2\^\{−T/H\}", r"2\^\{−T/H\}", r"25Δ",
    r"\d{4}-\d{2}-\d{2}", r"\b\d{2}-\d{2}\b", r"K\d+", r"§\d+(\.\d+)*", r"表 \d+\.\d+[a-d]?", r"附录 [A-F](\.\d+)?",
    r"\bv\d+(\.\d+)?\b", r"μ\(\d\)", r"情景 \(\d\)", r"\(\d\)", r"RV\d+", r"13F", r"D\d", r"ST-\d", r"R\d", r"Level 1",
    r"第 \d+ (条|行|页)", r"条件[①-⑦]", r"`[^`]*`", r"\bIV[a-d]\b", r"\d{4} 年", r"H\d", r"C\d", r"x = 10%", r"x=10%",
    r"e\^\{[^}]*\}", r"σ²", r"ln2", r"√T", r"N\(0, 1\)", r"d[12]", r"\bS_T\b", r"\bT_后\b", r"^\s*\d+\.", r"#+ \d+(\.\d+)*",
    r"\d+ 只", r"四只", r"第[一二三]", r"2 个标准误", r"365", r"/ 100", r"× 100",
    r"\d+ 月第一周", r"模式 \d", r"B-\d", r"表 \d+\b", r"S / 1\.15", r"/ F − 1", r"第 0 天", r"σ²/2", r"σ² / 2",
    r"E\[e\^J\] = 1", r"为 0\b", r"13 周国库券", r"ln\(1 \+ g\)", r"F\.\d+", r"424B4", r"T\+1", r"< 0", r"100 股",
    r"95% 置信区间", r"≥ 0\b", r"\d{4} 至 \d{4} 年", r"floor\(", r"P/S", r"σ²T / 2", r"− 1\b",
]


def render():
    tpl = TPL.read_text(encoding="utf-8")
    # 表格
    tables_md = {}
    for name, fn in BUILDERS.items():
        tables_md[name] = fn().md()
    # 章节定位
    sec_of = {}
    cur = "文首"
    for ln in tpl.splitlines():
        if ln.startswith("#"):
            cur = ln.lstrip("#").strip()
        for m in re.finditer(r"\{\{([^}]+)\}\}", ln):
            sec_of.setdefault(m.group(1), set()).add(cur)

    def sub(m):
        key = m.group(1)
        if key.startswith("TABLE:"):
            return tables_md[key[6:]]
        if key not in REG:
            raise SystemExit(f"未登记的占位符：{key}")
        return REG[key].doc

    out = re.sub(r"\{\{([^}]+)\}\}", sub, tpl)
    if "{{" in out:
        raise SystemExit("仍有未替换的占位符")
    # 检查模板中占位符以外的数字
    stripped = re.sub(r"\{\{[^}]+\}\}", "", tpl)
    leftovers = []
    for i, ln in enumerate(stripped.splitlines(), 1):
        if ln.startswith(">"):
            continue
        s = ln
        for pat in ALLOWED_DIGITS:
            s = re.sub(pat, "", s)
        for m in re.finditer(r"[0-9]+(?:[.,][0-9]+)*%?", s):
            leftovers.append((i, m.group(0), ln.strip()[:80]))
    return out, sec_of, tables_md, leftovers


def write_registry(sec_of):
    used = set(sec_of)
    rows = []
    for key, e in REG.items():
        if key.startswith("表"):
            tid = key.split("[")[0]
            sec = "表 " + tid[1:]
        else:
            if key not in used:
                continue
            sec = "；".join(sorted(sec_of[key]))
        raw = e.raw
        if isinstance(raw, float):
            raw = f"{raw:.6g}"
        rows.append((key, e.doc, sec, e.src_desc(), e.where_desc(), e.col_desc(), str(raw), e.fmt_desc(), e.kind, e.machine()))
    head = ["编号", "文档中的写法", "出现位置", "来源文件", "筛选条件或原文位置", "列", "原始值", "舍入与格式", "类型", "机读条件"]
    md = ["# 策略文档数字登记（`research/STRATEGY_CC_OVERVALUED.md`）", "",
          "本文件由 `src/cc_overvalued/options/build_strategy_doc.py` 生成，与策略文档同时生成，不要手改。",
          "策略文档里的每个数字都来自下表的一行：csv 类按筛选条件取唯一一行（或按写明的聚合）再按舍入格式化；",
          "text 类在来源文件中按“同一行必须包含的字样”定位原文；design 类是本文的设计值，列在策略文档附录 A。",
          "表格单元格的编号写作 `表号[行|列]`；一格含几个数字时，列名后加 `#序号`。生成时任何一条取不到值都会报错。",
          "“机读条件”一列是 JSON，供 `src/cc_overvalued/verify_cc_doc.py` 从 CSV 现场重算并到文档对应章节逐字查找。", "",
          f"条目数：{len(rows)}（csv {sum(r[-2] == 'csv' for r in rows)}，text {sum(r[-2] == 'text' for r in rows)}，"
          f"design {sum(r[-2] == 'design' for r in rows)}）。", "",
          "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        md.append("| " + " | ".join(str(x).replace("|", "\\|") for x in r) + " |")
    OUT_REG.write_text("\n".join(md) + "\n", encoding="utf-8")
    return len(rows)


def main():
    out, sec_of, tables_md, leftovers = render()
    OUT_DOC.write_text(out, encoding="utf-8")
    n = write_registry(sec_of)
    print(f"写出 {OUT_DOC.relative_to(ROOT)}，登记 {n} 条 → {OUT_REG.relative_to(ROOT)}")
    if leftovers:
        print(f"模板中占位符以外的数字 {len(leftovers)} 处（请人工确认不是数据）：")
        for i, tok, ctx in leftovers:
            print(f"  L{i}: {tok}  | {ctx}")
    if any(ch in out for ch in ["——", "—", "–"]):
        bad = [ln for ln in out.splitlines() if any(ch in ln for ch in ["——", "—", "–"])]
        print("警告：文档含破折号或长横线：")
        for b in bad[:20]:
            print("  ", b[:120])


if __name__ == "__main__":
    main()
