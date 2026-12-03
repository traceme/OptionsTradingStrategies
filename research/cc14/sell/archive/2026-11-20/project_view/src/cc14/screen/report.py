"""生成 research/cc14/screen/SCREEN.md：全部数字与数据相关的文字从本目录 CSV/JSON 现场读取（先运行 screen.py、portfolio.py）。
另写运行清单 run_manifest_report.json（所读 CSV/JSON 的 sha256、上游运行清单的时间、生成时间）。"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import core  # noqa: E402
from cc14.screen import screen  # noqa: E402

OUT = screen.OUT
SPEC = ROOT / "research" / "cc14" / "MODEL_SPEC.md"
PRIOR = screen.FACTS / "prior_evidence.csv"


def f(x, nd=2, pct=False, sign=False):
    if x is None or (isinstance(x, float) and not np.isfinite(x)) or (isinstance(x, str) and not x) or pd.isna(x):
        return "—"
    v = float(x) * (100 if pct else 1)
    s = f"{v:+,.{nd}f}" if sign else f"{v:,.{nd}f}"
    return s + ("%" if pct else "")


def usd(x):
    return "—" if pd.isna(x) else f"{float(x):,.0f}"


def ci(lo, hi, nd=2, pct=True):
    return f"[{f(lo, nd, pct=pct, sign=True)}, {f(hi, nd, pct=pct, sign=True)}]"


def ci_word(lo, hi) -> str:
    """CI 相对 0 的判断。"""
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "不报 CI"
    if hi < 0:
        return "CI 不含 0（为负）"
    if lo > 0:
        return "CI 不含 0（为正）"
    return "CI 含 0"


def names(xs) -> str:
    xs = list(xs)
    return "、".join(xs) if xs else "无"


def table(df: pd.DataFrame) -> str:
    h = "| " + " | ".join(df.columns) + " |\n|" + "---|" * len(df.columns) + "\n"
    return h + "\n".join("| " + " | ".join(str(v) for v in r) + " |" for r in df.itertuples(index=False)) + "\n"


def spec_version() -> str:
    m = re.search(r"v(\d+\.\d+)", SPEC.read_text(encoding="utf-8").splitlines()[0])
    return f"v{m.group(1)}" if m else "（版本未知）"


def gate_summary(g: pd.DataFrame) -> tuple[str, list]:
    """由 gates_long.csv 生成闸门句：每道闸门的描述与各状态的名字数（名字 ≤ 3 只时列出）。返回 (句子, 有阻断性未过闸门的名字)。"""
    parts = []
    for gate, x in g.groupby("gate", sort=True):
        a = x[x.status != "not_applicable"]
        if a.empty:
            continue
        cnt = []
        for st_, y in a.groupby("status", sort=False):
            nm = list(y.ticker)
            cnt.append(f"{st_} {len(nm)} 只" + (f"（{'、'.join(nm)}）" if len(nm) <= 3 else ""))
        diff = a[a.screen_status != a.status]
        extra = ("；筛选另判 " + "、".join(f"{r.ticker} {r.screen_status}" for r in diff.itertuples())) if len(diff) else ""
        parts.append(f"{gate}（{x.gate_desc.iloc[0]}）：{'，'.join(cnt)}{extra}")
    blk = g[(g.status != "not_applicable") & (g.status != "pass") & g.blocks_execution.fillna(False).astype(bool)]
    return "；".join(parts), sorted(set(blk.ticker))


SIG_LAB = {"sigma_F1": "F1", "sigma_F2": "F2", "sigma_F3": "F3", "sigma_F4": "F4", "sigma_F5": "F5", "sigma_F6": "F6",
           "sigma_F7": "F7", "sigma_IV30ex": "IV30ex", "sigma_P_lognorm": "修订前 σ_P",
           "sigma_P_adjP3up": "σ_P×√max(1, P3 偏差比)（单侧）", "sigma_P_adjP3": "σ_P×√P3 偏差比（双侧对照）",
           "sigma_sens_hi": "候选 σ 上界", "sigma_F1_delta": "F1 且 δ 取 F1 值"}
UF_UP, UF_2S = "sigma_P_adjP3up", "sigma_P_adjP3"     # "σ 低估"敏感性：单侧（主口径）、双侧（对照）
OTHER_LAB = {"p_mid": "p=mid", "p_bid_minus_tick": "p=bid−1tick", "jumps_own": "本股跳空", "require_B": "要求模型 B",
             "delta_zero": "δ = 0", "delta_hi": "δ 取 CI 上界", "delta_F1": "δ 取 F1 值",
             "delta_holding": "δ 取持仓组值", "delta_control": "δ 取对照组值"}
GRP = {"holding": "持仓组", "control": "对照组", "pooled": "合并组"}
ST = {"no_sell": "不卖", "ok": "卖", "reduced": "降张", "below_20pct": "<20%"}


def rel_word(a, b):
    """a 相对 b：'低 x%'/'高 x%'。"""
    x = a / b - 1
    return f"{'低' if x < 0 else '高'} {abs(x) * 100:.0f}%"


def sigma_bullet(flips: dict, flips_other: dict, inp: pd.DataFrame, meth: str, vsel: dict) -> str:
    """"更划算"对 σ_P 口径的依赖：全部由 sensitivity.csv 与 inputs.csv 生成。
    flips：{名字: [使降张数候选池降为 0 的 σ 变体]}（只含基准下候选池非空的 A、B 层名字）。"""
    dep = {t: v for t, v in flips.items() if v}
    rob = [t for t, v in flips.items() if not v]
    out = []
    if dep:
        out.append("- **\"更划算\"对 σ_P 口径敏感的名字**（基准下有更划算且 bid、价差、OI 通过、容量 ≥ 1 的合约，"
                   "换用某个 σ 口径后这类合约降为 0、本期不卖）：" +
                   "；".join(f"{t}（{'、'.join(SIG_LAB.get(x, x) for x in v)}）" for t, v in dep.items()) + "。")
    else:
        out.append("- **\"更划算\"对 σ_P 口径**：基准下有更划算合约的名字，在所有 σ 口径下都仍有更划算合约。")
    if rob:
        out.append(f"  对 σ 口径稳健（每个 σ 变体下降张数候选池都不为 0）的名字：{'、'.join(rob)}。")
    oth = {t: v for t, v in flips_other.items() if v}
    if oth:
        out.append("  非 σ 变体下降为 0 的：" + "；".join(f"{t}（{'、'.join(OTHER_LAB.get(x, x) for x in v)}）" for t, v in oth.items()) + "。")
    out.append(f"  σ_P（{meth}）与备选口径逐名对照（h21 / h42，年化；IV30ex = 剔除财报的 30 日隐含波动）：")
    for t in flips:
        r = inp.loc[t]
        out.append(f"  - {t}：σ_P {r.sigma_P_h21:.3f} / {r.sigma_P_h42:.3f}；F1 {r.sigma_F1_h21:.3f} / {r.sigma_F1_h42:.3f}"
                   f"（σ_P h21 {rel_word(r.sigma_P_h21, r.sigma_F1_h21)}）；F6 {r.sigma_F6_h21:.3f} / {r.sigma_F6_h42:.3f}"
                   f"（{rel_word(r.sigma_P_h21, r.sigma_F6_h21)}）；IV30ex {r.iv30_ex:.3f}（{rel_word(r.sigma_P_h21, r.iv30_ex)}）；"
                   f"2025–26 偏差比 {f(r.bias_P_h21_P3, 2)}（全期 {f(r.bias_P_h21_ALL, 2)}）。")
    q = vsel.get("h21_common_qlike", {})
    sb = vsel.get("second_best")
    rule_txt = (f"h = 21 共同样本合并 QLIKE 最低：{meth} {q[meth]:.4f}，次优 {sb} {q[sb]:.4f}"
                if meth in q and sb in q else "见 research/cc14/vol/selection.json")
    out.append(f"  {meth} 是 §8 预先规定的选择规则选出的方法（{rule_txt}）。σ_P 低于备选口径时，市场报价高于模型定价的部分"
               "被模型记为\"波动溢价\"；这是模型判断，不是已实现的证据。")
    return "\n".join(out)


def split_cell(d) -> str:
    st = d.get("split_status")
    if st == "single_strike":
        return f"单一行权价（{int(d.split_n_total)} 张 ≤ 一日上限 {int(d.split_limit)} 张）"
    if st == "ok_same_n":
        return f"须拆（{int(d.split_n_target)} 张 > 一日上限 {int(d.split_limit)} 张）：{int(d.split_n_strikes)} 个行权价 {d.split_legs}"
    if st == "reduced_n":
        return f"拆开后仅 {int(d.split_n_total)} 张：{d.split_legs}"
    if st in ("infeasible", "undetermined"):
        return f"{'拆不开' if st == 'infeasible' else '无法判定'}（{d.split_note}）"
    return "—"


def evidence_cell(d) -> str:
    lv = d.backtest_evidence
    if lv == "无":
        return f"无（{d.bt_note}）" if isinstance(d.bt_note, str) and d.bt_note else "无"
    sign = ""
    m = re.search(r"（(为[正负])）", str(d.bt_grade))
    if m:
        sign = m.group(1) + "，"
    extra = f"；{d.bt_note}" if isinstance(d.bt_note, str) and d.bt_note else ""
    return f"{lv}（{sign}{d.bt_strategy} 全期年化 {f(d.bt_all_ann_excess, 1, pct=True, sign=True)}{extra}）"


PRIOR_KEYS = (("默认不卖", lambda x: x.conclusion.str.startswith("默认不卖 call")),
              ("INTC B-2", lambda x: (x.study == "汇报讲稿") & x.conclusion.str.contains("INTC 预注册检验")),
              ("INTC 股票订单", lambda x: x.conclusion.str.contains("INTC 一律用股票订单")),
              ("跨财报", lambda x: x.conclusion.str.contains("跨财报时五只")),
              ("cc_overvalued", lambda x: (x.study == "cc_overvalued 筛选") & x.conclusion.str.contains("默认口径 0 张通过；")))


def prior_items() -> list:
    """§16 第 2 条要求并列的已有结论：逐条从 research/cc14/facts/prior_evidence.csv 取原文。
    kind：证据等级含"模型"或"快照"的是单日模型结论（model），其余建立在已实现回测、预注册检验或据此写成的策略结论上（evidence）。
    tickers：该结论原文出现在哪些名字的行上。"""
    p = pd.read_csv(PRIOR)
    out = []
    for k, fn in PRIOR_KEYS:
        rr = p[fn(p)]
        if rr.empty:
            raise ValueError(f"prior_evidence.csv 找不到已有结论：{k}")
        r = rr.iloc[0]
        lvl = str(r.evidence_level)
        out.append({"key": k, "text": f"{r.conclusion}（{r.study}，{lvl}）",
                    "kind": "model" if ("模型" in lvl or "快照" in lvl) else "evidence",
                    "tickers": list(dict.fromkeys(rr[rr.conclusion == r.conclusion].ticker))})
    return out


def prior_bullet(items: list, bt_ab: pd.DataFrame, base: pd.DataFrame, bt_strategy: str) -> str:
    """已有结论并列 + 本筛选与它们的关系。每句判断都由数据决定：
    evidence 类：A、B 层有无回测 CI 不含 0 且为正的名字；model 类：同一批名字在本筛选基准下有无更划算且 bid、价差、OI 通过、
    容量 ≥ 1 的合约（sensitivity.csv 的 base 行 n_limited_pool）。"""
    num = {id(it): i + 1 for i, it in enumerate(items)}
    lab = lambda xs: "、".join(f"第 {num[id(x)]} 条" for x in xs)
    txt = ("- 已有研究结论（`research/cc14/facts/prior_evidence.csv`）必须并列："
           + "；".join(f"（{num[id(it)]}）{it['text']}" for it in items) + "。本筛选是单日模型快照。")
    ev = [it for it in items if it["kind"] == "evidence"]
    pos = list(bt_ab[bt_ab.bt_grade.str.contains("为正", na=False)].ticker)
    if ev:
        if not pos:
            txt += (f"§13 回测对与筛选规则对应的策略（{bt_strategy}）没有任何 A、B 层名字给出 CI 不含 0 且为正的证据，"
                    f"所以本筛选没有推翻{lab(ev)}的已实现证据。")
        else:
            txt += (f"§13 回测对与筛选规则对应的策略（{bt_strategy}）在 {names(pos)} 上给出 CI 不含 0 且为正的证据（见 §7），"
                    f"与{lab(ev)}的方向相反；这些结论要不要改，须由规格负责人判断，本文件不下结论。")
    for it in (x for x in items if x["kind"] == "model"):
        tk = [t for t in it["tickers"] if t in base.index]
        if not tk:
            continue
        cnt = {t: int(base.loc[t, "n_limited_pool"]) for t in tk}
        diff = [t for t in tk if cnt[t] > 0]
        txt += (f"第 {num[id(it)]} 条是单日模型结论；本筛选在同一批名字上更划算且 bid、价差、OI 通过、容量 ≥ 1 的合约："
                + "、".join(f"{t} {cnt[t]} 个" for t in tk)
                + (f"，所以在 {names(diff)} 上与它不同（两次筛选口径的对比见下一条）。" if diff else "，与它一致。"))
    return txt


def sigma_f1_bullet(sens: pd.DataFrame, ab: list, items: list, meth: str) -> str:
    """σ_P 由筛选方法换成 F1、其余不变时的合约数对比（sensitivity.csv 的 base 与 sigma_F1 行），
    以及 cc_overvalued 那批名字在两种口径下的计数；是否"只换 σ 就与 cc_overvalued 一致"由数据判定。"""
    b = sens[sens.variant == "base"].set_index("ticker")
    f1 = sens[sens.variant == "sigma_F1"].set_index("ticker")
    if f1.empty:
        return ""
    abx = [t for t in ab if t in b.index and t in f1.index]

    def per(df, col):
        xs = [f"{t} {int(df.loc[t, col])}" for t in abx if int(df.loc[t, col]) > 0]
        return (("、".join(xs) + f"，合计 {int(df.loc[abx, col].sum())} 个") if xs else "0 个")

    txt = (f"- **σ_P 口径对比**（`sensitivity.csv` 的 base 与 sigma_F1 两行，只换 σ_P、其余输入不变；A、B 层）："
           f"模型 A 判为更划算的合约 {meth} 下 {int(b.loc[abx, 'n_favorable_A'].sum())} 个、F1（规格 §8 所称旧口径）下 "
           f"{int(f1.loc[abx, 'n_favorable_A'].sum())} 个；其中 bid、价差、OI 通过且容量 ≥ 1 的，{meth} 下 {per(b, 'n_limited_pool')}，"
           f"F1 下 {per(f1, 'n_limited_pool')}；20% 张数下容量也通过的，{meth} 下 {per(b, 'n_eligible')}，F1 下 {per(f1, 'n_eligible')}。")
    cco = next((it for it in items if it["key"] == "cc_overvalued"), None)
    if cco:
        tk = [t for t in cco["tickers"] if t in b.index and t in f1.index]
        nz = [t for t in tk if int(f1.loc[t, "n_limited_pool"]) > 0]
        txt += (f"cc_overvalued 筛选的 {names(tk)} 在 F1 下更划算且 bid、价差、OI 通过、容量 ≥ 1 的合约："
                + "、".join(f"{t} {int(f1.loc[t, 'n_limited_pool'])} 个" for t in tk) + "。"
                + ("只把 σ_P 换成 F1，这批名字就都与 cc_overvalued 的 0 张通过一致。" if not nz else
                   f"只把 σ_P 换成 F1 后 {names(nz)} 仍不为 0，所以与 cc_overvalued 的差别不能全部归于 σ 口径；"
                   "两次筛选的其余差别本文件没有逐项分解。"))
    return txt


def select_change(t: str, b, r) -> str | None:
    """同一名字两行 sensitivity.csv（b 为参照、r 为变体）的选约变化：状态、合约或张数；不变返回 None。"""
    bc = b.select_contract if isinstance(b.select_contract, str) else ""
    rc = r.select_contract if isinstance(r.select_contract, str) else ""
    if r.select_status != b.select_status:
        return (f"{t} {ST[b.select_status]}→{ST[r.select_status]}"
                + (f"（{rc} × {int(r.select_n)}）" if rc else ""))
    if rc != bc:
        return f"{t} 合约 {bc} × {int(b.select_n)} → {rc} × {int(r.select_n)}"
    if int(r.select_n) != int(b.select_n):
        return f"{t} 张数 {int(b.select_n)} → {int(r.select_n)}"
    return None


def variant_changes(sens: pd.DataFrame, ab: list, v: str, ref: str = "base") -> tuple[list, list]:
    """变体 v 相对参照 ref 的逐名选约变化（A、B 层，按 ab 的顺序）。返回 (变化句列表, 选约不变的名字)。"""
    base = sens[sens.variant == ref].set_index("ticker")
    s = sens[(sens.variant == v) & sens.ticker.isin(ab)].set_index("ticker")
    ch, same = [], []
    for t in ab:
        if t not in s.index or t not in base.index:
            continue
        c = select_change(t, base.loc[t], s.loc[t])
        (ch.append(c) if c else same.append(t))
    return ch, same


def delta_effects(sens: pd.DataFrame, ab: list, variants: list) -> str:
    """δ 变体相对基准的变化（A、B 层）：选约状态或所选合约变化的名字。"""
    parts = []
    for v in variants:
        s = sens[(sens.variant == v) & sens.ticker.isin(ab)]
        if s.empty:
            continue
        dl = float(s.delta_wc.iloc[0])
        ch, _ = variant_changes(sens, ab, v)
        lab = OTHER_LAB.get(v, SIG_LAB.get(v, v))
        parts.append(f"{lab}（δ = {f(dl, 2, pct=True)}）：" + ("；".join(ch) if ch else "A、B 层选约全部不变"))
    return "。".join(parts) + "。"


def pick_word(r) -> str:
    """一行 sensitivity.csv 的选约：不卖，或"状态 合约 × 张数"。"""
    if r.select_status == "no_sell" or not isinstance(r.select_contract, str):
        return ST.get(r.select_status, r.select_status)
    return f"{ST[r.select_status]} {r.select_contract} × {int(r.select_n)}"


def card_sigma_text(t: str, d: pd.Series, inp: pd.DataFrame, reads: dict) -> str:
    """决策卡的 σ_P 句：期限取本合约实际所用的 ξ 网格 h（candidates 的 h_xi；h ≤ 30 用 21 日预测，否则 42 日），
    偏差比、单侧放大值、双侧对照值都取同一期限，避免 σ_P 用 h42 而偏差比用 h21 的错配。"""
    p = OUT / f"candidates_{t}.csv"
    reads[p] = None
    c = pd.read_csv(p, usecols=["contract", "h_xi", "sigma_used"]).set_index("contract").loc[d.contract]
    h = int(c.h_xi)
    hk = "h21" if h <= 30 else "h42"
    sp = float(inp.loc[t, f"sigma_P_{hk}"])
    if not (np.isclose(sp, float(d.sigma_P), rtol=0, atol=1e-12) and np.isclose(sp, float(c.sigma_used), rtol=0, atol=1e-12)):
        raise SystemExit(f"{t}：决策卡 σ_P {d.sigma_P} 与 inputs.csv 的 sigma_P_{hk} {sp} 不一致")
    b, up, two = (float(inp.loc[t, x]) for x in (f"bias_P_{hk}_P3", f"sigma_P_adjP3up_{hk}", f"sigma_P_adjP3_{hk}"))
    head = f"σ_P {f(sp, 3)}（本合约 ξ 网格 h = {h}，用 {hk[1:]} 日预测"
    if not np.isfinite(b):
        return head + f"；{hk[1:]} 日没有 2025–26 偏差比，不做\"σ 低估\"敏感性）"
    return (head + f"；{hk[1:]} 日的 2025–26 偏差比 {f(b, 2)}，单侧 σ_P × √max(1, 偏差比) = {f(up, 3)}"
            + ("，偏差比 < 1 不调低" if b < 1 else "") + f"，双侧对照 σ_P × √偏差比 = {f(two, 3)}）")


def underfc_bullet(sens: pd.DataFrame, inp: pd.DataFrame, ab: list) -> tuple[str, pd.DataFrame | None]:
    """"σ 低估"敏感性：单侧 σ_P × √max(1, 2025–26 偏差比) 为主口径，双侧 σ_P × √偏差比 并列作对照。
    合约数与逐名选约全部取自 sensitivity.csv 的 base、sigma_P_adjP3up、sigma_P_adjP3 三行。返回 (句子, 逐名表)。"""
    v = set(sens.variant)
    if UF_UP not in v:
        return "", None
    idx = lambda var: sens[sens.variant == var].set_index("ticker")   # noqa: E731
    b, u, d = idx("base"), idx(UF_UP), idx(UF_2S)
    has = [t for t in ab if t in u.index]
    no_bias = [t for t in ab if t not in u.index]
    lt1 = [t for t in has if min(float(inp.loc[t, "bias_P_h21_P3"]), float(inp.loc[t, "bias_P_h42_P3"])) < 1]

    def tot(df, col):
        return int(df.loc[[t for t in has if t in df.index], col].sum())

    def trio(col):
        return f"基准 {tot(b, col)} 个 → 单侧 {tot(u, col)} 个（双侧对照 {tot(d, col)} 个）"

    ch, same = variant_changes(sens, has, UF_UP)
    txt = ("- **\"σ 低估\"敏感性（单侧，主口径）**：σ 取 σ_P × √max(1, 2025–26 偏差比)（按合约所用期限取 h21 或 h42；"
           "偏差比 < 1 即 2025–26 预测偏高时不调低，保持 σ_P），其余输入不变。"
           f"A、B 层有 2025–26 偏差比的 {len(has)} 只（{names(has)}）合计：模型 A 判为更划算的合约 {trio('n_favorable_A')}；"
           f"其中 bid、价差、OI 通过且容量 ≥ 1 的 {trio('n_limited_pool')}；20% 张数下容量也通过的 {trio('n_eligible')}。"
           "单侧口径下相对基准选约有变化的：" + ("；".join(ch) if ch else "无") + "；选约不变的：" + names(same) + "。")
    ch2, _ = variant_changes(sens, has, UF_2S, ref=UF_UP)
    txt += (f"双侧对照（σ_P × √偏差比）会在偏差比 < 1 的名字（{names(lt1)}）上把 σ 调低，这不是\"σ 低估\"的情形；"
            "双侧与单侧选约不同的：" + ("；".join(ch2) if ch2 else "无") + "。")
    if no_bias:
        txt += f"没有 2025–26 偏差比、不做该敏感性的：{names(no_bias)}。"
    rows = []
    for t in has:
        rows.append([t, f"{f(inp.loc[t, 'bias_P_h21_P3'], 2)} / {f(inp.loc[t, 'bias_P_h42_P3'], 2)}",
                     "；".join(f"{h[1:]} 日 {f(inp.loc[t, f'sigma_P_{h}'], 3)} → {f(inp.loc[t, f'sigma_P_adjP3up_{h}'], 3)}"
                              f"（双侧 {f(inp.loc[t, f'sigma_P_adjP3_{h}'], 3)}）" for h in ("h21", "h42")),
                     f"{int(b.loc[t, 'n_favorable_A'])} → {int(u.loc[t, 'n_favorable_A'])}（{int(d.loc[t, 'n_favorable_A'])}）",
                     f"{int(b.loc[t, 'n_limited_pool'])} → {int(u.loc[t, 'n_limited_pool'])}（{int(d.loc[t, 'n_limited_pool'])}）",
                     f"{int(b.loc[t, 'n_eligible'])} → {int(u.loc[t, 'n_eligible'])}（{int(d.loc[t, 'n_eligible'])}）",
                     pick_word(b.loc[t]), pick_word(u.loc[t]), pick_word(d.loc[t])])
    tb = pd.DataFrame(rows, columns=["名字", "2025–26 偏差比 h21 / h42", "σ_P → 单侧（双侧）：21 日；42 日", "更划算（A）：基准 → 单侧（双侧）",
                                     "bid/价差/OI 通过且容量 ≥ 1：基准 → 单侧（双侧）", "20% 容量也通过：基准 → 单侧（双侧）",
                                     "选约：基准", "选约：单侧", "选约：双侧对照"])
    return txt, tb


def calib_bullets(cal: pd.DataFrame, meth: str, bt_ab: pd.DataFrame) -> list:
    """校准结论（全部取自 calibration_used.csv；δ 的状态取 delta_status 行，即 delta.json 的 status 原文）。"""
    out = []
    d = cal[(cal.item == "delta") & cal.chosen.astype(bool)].iloc[0]
    st_ = cal[cal.item == "delta_status"]
    if len(st_) != 1 or not isinstance(st_.note.iloc[0], str):
        raise ValueError("calibration_used.csv 缺少 delta_status 行（δ 的校准状态），先重跑 screen.py")
    status = st_.note.iloc[0]
    alt = cal[(cal.item == "delta") & ~cal.chosen.astype(bool)]
    bc = cal[cal.item == "better_calibrated_sigma"].iloc[0]
    txt = (f"- **δ（§9.1 赢家诅咒修正）= {f(d.value, 2, pct=True)} 的 S，状态\"{status}\"**（`delta.json` 的 status）："
           f"{meth} 口径、{GRP.get(d.group, d.group)}"
           f"{'（持仓组 + 对照组）' if d.group == 'pooled' else ''}、全期、μ = ĝ "
           f"下预测 E[X|ĝ]/S > 0 的候选，预测 − 实现 = {f(d.raw, 2, pct=True, sign=True)}（CI {ci(d.lo, d.hi)}，{ci_word(d.lo, d.hi)}；"
           f"{int(d.n_cand)} 个候选、{int(d.n_eff)} 个 (名字, 到期)、{int(d.n_quarters)} 个季度块），截到 ≥ 0 后为 {f(d.value, 2, pct=True)}"
           f"（CI [{f(d.value_lo, 2, pct=True)}, {f(d.value_hi, 2, pct=True)}]）。")
    for r in alt.itertuples():
        txt += (f"{r.sigma} 口径的 δ = {f(r.value, 2, pct=True)}（未截断 {f(r.raw, 2, pct=True, sign=True)}，CI {ci(r.lo, r.hi)}，"
                f"{ci_word(r.lo, r.hi)}）。")
    txt += (f"σ 口径裁决（§13.4、v0.3，`delta.json` 的 better_calibrated_sigma）：选 {bc.sigma}，"
            + ("与本筛选 σ_P 方法一致" if bool(bc.chosen) else f"与本筛选 σ_P 方法 {meth} 不一致") + f"；{bc.note}。")
    out.append(txt)
    gd = cal[cal.item == "delta_group"]
    if len(gd):
        pr = gd[gd.chosen.astype(bool)]
        ph_ = cal[(cal.item == "phi") & cal.chosen.astype(bool)]
        seg = []
        for r in gd.sort_values("chosen", ascending=False).itertuples():
            seg.append(f"{GRP.get(r.group, r.group)}{'（主口径）' if r.chosen else ''} {f(r.value, 2, pct=True)}"
                       f"（未截断 {f(r.raw, 2, pct=True, sign=True)}，CI {ci(r.lo, r.hi)}，{ci_word(r.lo, r.hi)}；"
                       f"{int(r.n_cand)} 个候选、{int(r.n_eff)} 个 (名字, 到期)、{int(r.n_names)} 只名字）")
        out.append(f"- **δ 用哪一组校准**：§9.1 没有规定；主口径{GRP.get(pr.group.iloc[0], pr.group.iloc[0]) if len(pr) else ''}"
                   f"是校准阶段（`delta.json` 的 primary）预先规定的。同一 σ（{meth}）、全期、μ = ĝ 下各组 δ：" + "；".join(seg) + "。"
                   + (f"同一校准阶段给 φ 定的主口径是{GRP.get(ph_.group.iloc[0], ph_.group.iloc[0])}（名字构成最接近实盘），两者不一致，"
                      "已作为待规格负责人确认的事项列出。" if len(ph_) and len(pr) and ph_.group.iloc[0] != pr.group.iloc[0] else ""))

    sg = cal[(cal.item == "signal_mu1_pos") & cal.chosen.astype(bool)].set_index(["group", "period"])
    gl = {"holding": "持仓组", "pooled": "合并组"}
    seg = []
    for grp in ("holding", "pooled"):
        if (grp, "all") not in sg.index:
            continue
        a = sg.loc[(grp, "all")]
        s_ = (f"{gl[grp]}全期 {int(a.n_cand)} 个候选，预测 {f(a.raw, 2, pct=True, sign=True)}、实现 {f(a.value, 2, pct=True, sign=True)}"
              f"（CI {ci(a.lo, a.hi)}，{ci_word(a.lo, a.hi)}），预测 − 实现 {f(a.gap, 2, pct=True, sign=True)}"
              f"（CI {ci(a.gap_lo, a.gap_hi)}），其中漂移成分 {f(a.drift_part, 2, pct=True, sign=True)}（CI {ci(a.drift_part_lo, a.drift_part_hi)}）")
        if (grp, "ex2526") in sg.index:
            x = sg.loc[(grp, "ex2526")]
            s_ += f"；剔除 2025–26 后实现 {f(x.value, 2, pct=True, sign=True)}（CI {ci(x.lo, x.hi)}，{ci_word(x.lo, x.hi)}）"
        seg.append(s_)
    out.append("- **可实现口径（μ = μ1_t）下\"更划算\"信号的实现**（E[X|μ1]/S > 0 的候选，X/S）：" + "；".join(seg) + "。")
    ph = cal[(cal.item == "phi") & cal.chosen.astype(bool)].iloc[0]
    out.append(f"- **φ（§12 离散因子）** = {f(ph.value, 2)}（CI [{f(ph.lo, 2)}, {f(ph.hi, 2)}]）；持仓组 M-μ1 序列每相位实际被行权 "
               f"{f(ph.A, 1)} 张、模型预期 {f(ph.sumP, 1)} 张，z = {f(ph.z_phi, 2, sign=True)}"
               + ("，超过 1.96，按 §12 会触发\"重新校准 σ_P 或 J\"" if abs(ph.z_phi) > 1.96 else "，未超过 1.96") + "。")
    # 裁决
    h = sg.loc[("holding", "all")] if ("holding", "all") in sg.index else None
    hx = sg.loc[("holding", "ex2526")] if ("holding", "ex2526") in sg.index else None
    v = []
    if d.lo <= 0 <= d.hi:
        v.append(f"扣除事后漂移（μ = ĝ）后，模型没有显著高估卖方超额，δ 按预先规定取 {f(d.value, 2, pct=True)}")
    else:
        v.append(f"扣除事后漂移（μ = ĝ）后模型仍显著高估卖方超额，δ = {f(d.value, 2, pct=True)}")
    if h is not None and h.hi < 0:
        s_ = "但 δ 不覆盖漂移：可实现口径下被判为\"更划算\"的合约，在持仓组全期显著跑输持有"
        if hx is not None and hx.lo <= 0 <= hx.hi:
            s_ += "，剔除 2025–26 后不再显著，即显著性来自 2025–26 这一段"
        v.append(s_)
    elif h is not None:
        v.append(f"可实现口径下被判为\"更划算\"的合约在持仓组全期实现 {f(h.value, 2, pct=True, sign=True)}（{ci_word(h.lo, h.hi)}）")
    pos = bt_ab[bt_ab.bt_grade.str.contains("为正", na=False)]
    neg = bt_ab[bt_ab.bt_grade.str.contains("为负", na=False)]
    v.append(f"A、B 层逐名回测（{screen.BT_STRATEGY}）CI 不含 0 且为正的名字：{names(pos.ticker)}；为负的：{names(neg.ticker)}")
    out.append("- **校准结论**：" + "；".join(v) + "。所以本期\"更划算\"是模型在 δ 校准后的判断"
               + ("，回测没有给出支持按它卖出的已实现证据。" if pos.empty else
                  f"；回测只在 {names(pos.ticker)} 上给出为正的已实现证据（见 §7）。"))
    return out


def check_upstream_same(man: dict, manp: dict | None = None) -> None:
    """本报告读的 screen.py、portfolio.py 输出，以及导入 screen 时读到的 delta.json（screen.DELTA：δ、状态、回测策略名），
    须来自同一套上游：两份运行清单记下的每个输入的 sha256 都须等于当前文件，delta.json 与校准运行清单须在 screen.py 的清单里。
    任何一处不符都报错（先按顺序重跑 screen.py、portfolio.py），不生成混用新旧结果的报告。"""
    need = [screen.rel(screen.CAL / "delta.json"), screen.rel(screen.CAL / "run_manifest_calibration.json")]
    miss = [k for k in need if k not in man["inputs"]]
    if miss:
        raise RuntimeError(f"screen.py 运行清单没有记 {'、'.join(miss)}，先重跑 screen.py、portfolio.py")
    bad = []
    for lab, m in (("screen.py", man), ("portfolio.py", manp or {"inputs": {}})):
        for rp, h in m["inputs"].items():
            fp = ROOT / rp
            if not fp.exists() or screen.sha256(fp) != h:
                bad.append(f"{rp}（{lab}）")
    if bad:
        raise RuntimeError("这些文件与上游运行时读到的不是同一份，先按顺序重跑 screen.py、portfolio.py：" + "、".join(bad))
    if screen.DELTA["sha256"] != man["inputs"][need[0]]:
        raise RuntimeError("导入 screen 时读到的 delta.json 与 screen.py 运行时的不同，请重跑")


def main():
    t0 = datetime.now(timezone.utc)
    reads = {}

    def rd(name, **kw):
        p = OUT / name
        reads[p] = None
        return pd.read_csv(p, **kw)

    inp = rd("inputs.csv").set_index("ticker")
    dec = rd("decisions.csv")
    tot = dec[dec.row_type != "name"].iloc[0]
    dec = dec[dec.row_type == "name"].set_index("ticker")
    sel = rd("selection.csv")
    sl = rd("stress_limits.csv").set_index("ticker")
    sens = rd("sensitivity.csv")
    ps = rd("portfolio_stress.csv")
    sim = rd("portfolio_sim.csv")
    spl = rd("split_plan.csv")
    cal = rd("calibration_used.csv")
    btv = rd("backtest_evidence.csv").set_index("ticker")
    gates = rd("gates_long.csv")
    gw = rd("gates.csv")
    chg = rd("decision_changes.csv") if (OUT / "decision_changes.csv").exists() else pd.DataFrame()
    man = json.loads((OUT / "run_manifest.json").read_text(encoding="utf-8"))
    manp = json.loads((OUT / "run_manifest_portfolio.json").read_text(encoding="utf-8"))
    vsel = json.loads((screen.VOL / "selection.json").read_text(encoding="utf-8"))
    cal_json, cal_man = screen.CAL / "delta.json", screen.CAL / "run_manifest_calibration.json"
    for p in (OUT / "run_manifest.json", OUT / "run_manifest_portfolio.json", screen.VOL / "selection.json", PRIOR, SPEC,
              cal_json, cal_man):
        reads[p] = None
    check_upstream_same(man, manp)
    par, parp = man["parameters"], manp["parameters"]
    meth = par["sigma_method"]
    d11 = float(par["D11_bp"])
    basket_h = int(parp["basket_h"])
    n_boot = int(parp["n_boot"])
    r_own_min = int(par["r_own_min_days"])
    prem_min = float(par["prem_min_bp"])
    sp_frac = float(par["strike_split"]["max_frac"])
    sp_k = int(par["strike_split"]["max_strikes"])
    asof = man["asof"]
    L = []
    w = L.append

    ab = inp[inp.tier.isin(["A", "B"])].sort_values("bp_13f", ascending=False)
    cz = inp[~inp.tier.isin(["A", "B"])].sort_values("bp_13f", ascending=False)
    concl = dec.model_conclusion
    n_sell = [t for t in ab.index if concl[t].startswith("卖")]
    n_lim = [t for t in ab.index if concl[t].startswith(("限额", "容量"))]
    n_no = [t for t in ab.index if concl[t].startswith("不卖")]
    base_pool = sens[sens.variant == "base"].set_index("ticker").n_limited_pool
    flips, flips_other = {}, {}
    for t in ab.index:
        if base_pool[t] > 0:
            s_ = sens[(sens.ticker == t) & (sens.variant != "base")]
            z = s_[s_.n_limited_pool == 0]
            flips[t] = list(z[z.variant.str.startswith("sigma_")].variant)
            flips_other[t] = list(z[~z.variant.str.startswith("sigma_")].variant)
    gate_txt, blocked = gate_summary(gates)

    w(f"# cc14 当前筛选（决策日 {asof} 收盘）\n")
    w(f"生成：`src/cc14/screen/screen.py`、`portfolio.py`、`report.py`（运行清单 `run_manifest.json`、`run_manifest_portfolio.json`、"
      f"`run_manifest_report.json`）。规格：`research/cc14/MODEL_SPEC.md` {spec_version()}。本文件的每个数字和与数据有关的文字都由 "
      f"`report.py` 从本目录 CSV/JSON 读取。最终策略文档由 CSV 另行生成，列含义见 `columns.csv`。"
      f"筛选运行 {man['started_utc'][:19]} UTC，组合层运行 {manp['started_utc'][:19]} UTC。\n")
    w("**研究性质**：一次性、单日报价的模型筛选，不下单。" + "。".join(screen.QUOTE_USE[k] for k in ("snapshot", "order_time"))
      + "。" + screen.QUOTE_USE["consequence"] + "。持仓期一律用阈值表。\n")

    # ------------------------------------------------------------------ 0
    w("## 0. 结论先行\n")
    w(f"- A、B 层共 {len(ab)} 只（{'、'.join(ab.index)}）。模型结论：\"卖\" {len(n_sell)} 只（{names(n_sell)}）；"
      f"\"限额下达不到 20% 覆盖\" {len(n_lim)} 只（{names(n_lim)}）；\"不卖（没有更划算的合约）\" {len(n_no)} 只（{names(n_no)}）。")
    nb = len(blocked)
    w(f"- 闸门（由 `gates_long.csv` 生成，§9.0 宽表见 `gates.csv`）：{gate_txt}。"
      + (f"因此**现在没有一只可以执行**（{nb} 只都有未通过的阻断性闸门）" if nb == len(inp) else
         f"有未通过阻断性闸门的名字 {nb} 只（{'、'.join(blocked)}）")
      + "；下文把模型结论与闸门状态分列。")
    for t in n_lim:
        d = dec.loc[t]
        r_ = sl.loc[t]
        opt_a = (f"选项 (a)：D11 从 {f(d11, 0)} bp 提高到 **{f(d.d11_min_20_bp, 1)} bp** 时，§9.2 按 20% 覆盖（{int(inp.loc[t, 'n20'])} 张）"
                 f"卖 {d.d11_min_20_contract}（用户规则第 {int(d.d11_min_20_user_rank)} 名，容量 {int(d.d11_min_20_cap)} 张，"
                 f"年化 bid 收益率 {f(d.d11_min_20_ann_bid_yield, 1, pct=True)}，年化 E[X|μ_base] {f(d.d11_min_20_ex_A_base_bp_ann, 2)} bp、"
                 f"E[X|μ4] {f(d.d11_min_20_ex_A_mu4_bp_ann, 2)} bp），这是 eligible 合约中 20% 覆盖压力损失最小者"
                 if np.isfinite(d.d11_min_20_bp) else "选项 (a)：没有在 20% 张数下容量通过的更划算合约，提高 D11 也做不到 20%")
        ref_top = (f"；参考：用户规则首选 {d.user_top_contract} 按 20% 覆盖压力损失 {usd(d.user_top_stress_loss_n20_usd)} 美元"
                   f"（名字预算的 {f(d.user_top_stress_pct_budget, 0)}%），需 {f(d.d11_required_20_bp_top, 0)} bp"
                   if isinstance(d.user_top_contract, str) and d.user_top_contract != d.d11_min_20_contract else "")
        pick_note = ("" if bool(r_.pick_reachable_20) else
                     f"；该合约容量 {int(d.cap)} 张 < 20% 张数，提高 D11 也不能靠它做到 20%")
        sp_txt = {"single_strike": f"按 §11.7 只用一个行权价（{int(d.split_n_total)} 张 ≤ 所选行权价一日分批上限 {int(d.split_limit)} 张）",
                  "ok_same_n": f"按 §11.7 须拆（{int(d.split_n_target)} 张 > 一日上限 {int(d.split_limit)} 张）：{d.split_legs}",
                  "reduced_n": f"按 §11.7 只容得下 {int(d.split_n_total)} 张：{d.split_legs}",
                  "infeasible": f"**§11.7 拆不开**（{d.split_note}），按规程不能下单",
                  "undetermined": f"**§11.7 无法判定**（{d.split_note}）"}.get(d.split_status, "")
        w(f"- {t}：{opt_a}{ref_top}。"
          f"选项 (b) 的上限：**仅在各名字预算内**最多卖 {d.contract} × {int(d.n_contracts)} 张（覆盖 {f(d.coverage_pct, 2)}%，约束：{d.limit_binding}"
          f"{'；跨财报，财报日为估计' if d.cross_earnings and d.event_unconfirmed else ('；跨财报' if d.cross_earnings else '')}{pick_note}）；"
          f"{sp_txt}"
          + (f"；若只在 20% 张数下通过容量的合约里取（字面口径），只能卖 {d.literal_contract} × {int(d.literal_n)} 张"
             f"（{f(d.literal_coverage_pct, 2)}%）" if isinstance(d.literal_contract, str) and d.literal_contract != d.contract else "")
          + f"；回测证据：{evidence_cell(d)}。")
    pw0 = ps[ps.scope == "portfolio"].set_index("set")
    if "final_limited" in pw0.index:
        fl = pw0.loc["final_limited"]
        txt = (f"- **组合层**：上述\"各名字预算内\"的合约合在一起，在 §12 最坏 {basket_h} 日篮子窗口（{fl.window_start} 至 {fl.window_end}）"
               f"损失 {usd(fl.loss_usd)} 美元 = {f(fl.loss_bp, 2)} bp = **D11 的 {f(fl.loss_pct_D11, 0)}%**"
               f"（各名字单独压力之和 {usd(fl.standalone_stress_usd)} 美元 = {f(fl.standalone_stress_bp, 2)} bp）")
        if "final_split" in pw0.index:
            fs = pw0.loc["final_split"]
            txt += f"；按 §11.7 实际下单腿为 {usd(fs.loss_usd)} 美元 = D11 的 {f(fs.loss_pct_D11, 0)}%"
        txt += "。" + ("组合层超出 D11：只守住了各名字预算，没有守住组合限额。" if fl.loss_pct_D11 > 100 else "组合层在 D11 内。")
        if "option_a_all20" in pw0.index:
            oa = pw0.loc["option_a_all20"]
            txt += (f"组合口径的选项 (a)（D11 取各名字最小所需值的最大者 {f(oa.set_D11_bp, 1)} bp，各名字按 20% 覆盖）"
                    f"同一窗口损失 {usd(oa.loss_usd)} 美元 = {f(oa.loss_bp, 2)} bp，为该 D11 的 {f(oa.loss_pct_set_D11, 0)}%。")
        if "user_top_20" in pw0.index:
            ut = pw0.loc["user_top_20"]
            txt += f"用户规则首选 × 20% 同一窗口损失 {usd(ut.loss_usd)} 美元 = {f(ut.loss_bp, 2)} bp = 默认 D11 的 {f(ut.loss_pct_D11, 0)}%。"
        w(txt)
    if flips:
        w(sigma_bullet(flips, flips_other, inp, meth, vsel))
    uf_txt, uf_tb = underfc_bullet(sens, inp, list(ab.index))
    if uf_txt:
        w(uf_txt)
        w("")
        w(table(uf_tb))
    dgrp = par.get("delta_group", {})
    dvars = ["delta_zero"] + [f"delta_{g}" for g in dgrp] + [f"delta_{m}" for m in par["delta_alt"]] + ["delta_hi"] + \
            [f"sigma_{m}_delta" for m in par["delta_alt"]]
    same = [f"δ = 0"] if float(par["delta_wc"]) == 0 else []
    same += [f"{GRP.get(g, g)}值 {f(v, 2, pct=True)}" for g, v in dgrp.items() if float(v) == float(par["delta_wc"])]
    w("- **δ 的敏感性**（相对基准的选约变化，A、B 层）：" + delta_effects(sens, list(ab.index), dvars)
      + (f" 基准 δ 本身是 {f(par['delta_wc'], 2, pct=True)}，所以 {'、'.join(same)} 与基准相同，不另列。" if same else ""))
    for g, v in dgrp.items():
        sg_ = sens[(sens.variant == f"delta_{g}") & sens.ticker.isin(ab.index)].set_index("ticker")
        if sg_.empty:
            continue
        bs_ = sens[sens.variant == "base"].set_index("ticker")
        fl_ = [t for t in sg_.index if sg_.loc[t, "select_status"] == "no_sell" and bs_.loc[t, "select_status"] != "no_sell"]
        kp_ = [t for t in sg_.index if sg_.loc[t, "select_status"] != "no_sell" and bs_.loc[t, "select_status"] != "no_sell"]
        ch_, same_ = variant_changes(sens, list(ab.index), f"delta_{g}")
        if not ch_:
            continue
        same_sell = [t for t in same_ if bs_.loc[t, "select_status"] != "no_sell"]
        txt_ = (f"  δ 取同一 σ（{meth}）下{GRP.get(g, g)}的校准值 {f(v, 3, pct=True)} 时，A、B 层选约有变化的（全部列出）："
                + "；".join(ch_) + "。")
        if fl_:
            txt_ += ("其中改为不卖的："
                     + "；".join(f"{t} 在 bid、价差、OI 通过且容量 ≥ 1 的合约中最大 E[X|μ_base]/S 只有 {f(bs_.loc[t, 'max_ex_pct_base_bso'], 4)}%"
                                 for t in fl_)
                     + (f"，低于该 δ；{names(kp_)} 仍有合约高于该 δ。" if kp_ else "，低于该 δ。"))
        txt_ += f"基准下可卖、选约不变的：{names(same_sell)}。"
        txt_ += (f"所以 {names([c.split(' ')[0] for c in ch_])} 的选约不只取决于 σ 用哪个口径：σ 仍用 {meth}、只把 δ 的校准组换成"
                 f"{GRP.get(g, g)}，选约就会变" + (f"（{names(fl_)} 变成不卖）" if fl_ else "") + "。")
        w(txt_)
    for b in calib_bullets(cal, meth, btv.loc[list(ab.index)].reset_index()):
        w(b)
    prior = prior_items()
    w(prior_bullet(prior, btv.loc[list(ab.index)].reset_index(), sens[sens.variant == "base"].set_index("ticker"),
                   par["bt_strategy"]))
    sf1 = sigma_f1_bullet(sens, list(ab.index), prior, meth)
    if sf1:
        w(sf1)
    if len(chg):
        dch = chg[chg.kind == "decision"]
        per = dch.groupby("ticker").label.apply(lambda x: "、".join(dict.fromkeys(x)))
        w(f"- **与上一版（`decisions_prev_v02.csv`）相比**：决策字段有变化的名字 {len(per)} 只"
          + ("（" + "；".join(f"{t}：{v}" for t, v in per.items()) + "）" if len(per) else "")
          + "；模型结论有变化的：" + names(dch[dch.field == "model_conclusion"].ticker) + "。明细见 §9 与 `decision_changes.csv`。")
    w("")

    # ------------------------------------------------------------------ 1
    w("## 1. 首页汇总表（A、B 层，按持仓 bp 降序）\n")
    w("E[X] 按\"合约 × 张数\"折成 13F 总市值的 bp，年化按 365/DTE。\"限额下达不到 20% 覆盖\"的行给的是限额内合约与张数；"
      "\"不卖\"的行给的是参考合约（过滤通过者中年化 bid 收益率最高者，不满足\"更划算\"），张数按 20% 覆盖。"
      f"回测证据按 §16 第 1 条分四档，取与筛选规则对应的回测策略 {par['bt_strategy']}（用户规则、μ1、{meth}）全期年化超额的季度块 CI。\n")
    rows = []
    for t in ab.index:
        d = dec.loc[t]
        rows.append([t, f(d.bp_13f, 1), d.tier, d.gate_status, d.model_conclusion,
                     f"{d.contract}（{d.contract_kind}）" if isinstance(d.contract, str) else "—",
                     f"{int(d.n_contracts)} / {f(d.coverage_pct, 1)}%" if isinstance(d.contract, str) else "—",
                     f"{usd(d.ex_A_base_usd_total)} / {f(d.ex_A_base_bp_ann, 2)}",
                     f"{usd(d.ex_A_mu4_usd_total)} / {f(d.ex_A_mu4_bp_ann, 2)}",
                     f(d.p_assign_A, 1, pct=True),
                     (f"{usd(d.stress_loss_usd)} / {f(d.stress_loss_bp, 2)} / {f(d.stress_loss_pct_budget, 0)}%"
                      if isinstance(d.contract, str) else "—"),
                     split_cell(d), evidence_cell(d)])
    w(table(pd.DataFrame(rows, columns=["名字", "持仓 bp", "层", "闸门", "本期模型结论", "合约", "张数 / 覆盖",
                                        "E[X|μ_base] 美元 / 年化 bp", "E[X|μ4] 美元 / 年化 bp", "P(被行权)",
                                        "压力损失 美元 / bp / 占预算", "§11.7 下单", "回测证据"])))
    w(f"合计（A、B 层终选，即各名字预算内合约全体执行；按单一合约）：年化 E[X|μ_base] {f(tot.ex_A_base_bp_ann, 2)} bp，年化 E[X|μ4] {f(tot.ex_A_mu4_bp_ann, 2)} bp，"
      f"单名压力损失合计 {usd(tot.stress_loss_usd)} 美元（{f(tot.stress_loss_bp, 2)} bp）；"
      "放进同一个组合压力窗口的损失见 §0 与 §6。\n")

    # ------------------------------------------------------------------ 2
    w("## 2. C 层与不可执行名字简表\n")
    rows = []
    for t in cz.index:
        d = dec.loc[t]
        rows.append([t, f(d.bp_13f, 2), d.tier, d.tier_reason, d.model_conclusion,
                     f"{d.contract}（{d.contract_kind}）" if isinstance(d.contract, str) else "无过滤通过的合约",
                     f(d.mu_star_A, 1, pct=True), f(d.ex_A_base_bp_ann, 3), f(d.stress_loss_bp, 2), evidence_cell(d)])
    w(table(pd.DataFrame(rows, columns=["名字", "持仓 bp", "层", "分层依据", "结论", "合约", "μ*（A）",
                                        "年化 E[X|μ_base] bp", "压力损失 bp", "回测证据"])))
    none_ = list(inp.index[inp.tier == "none"])
    if none_:
        w(f"{names(none_)} 13F 无持仓，数字按每 100 股（1 张）口径，只作参考。\n")

    # ------------------------------------------------------------------ 3
    w("## 3. 输入（逐名）\n")
    rows = []
    for t in inp.index:
        r = inp.loc[t]
        rows.append([t, f(r.S, 2), f"{f(r.S_chain_dev, 2, pct=True, sign=True)}{' ⚠' if r.S_warn_gt_0p5pct else ''}",
                     f"{f(r.beta_raw, 2)}→{f(r.beta_clipped, 2)}", f(r.mu1, 1, pct=True),
                     f(r.mu2_T56, 1, pct=True), f(r.mu4, 0, pct=True),
                     f"{f(r.sigma_P_h21, 3)}/{f(r.sigma_P_h42, 3)}", f(r.sigma_F1_h21, 3), f(r.iv30_ex, 3),
                     f"{f(r.jump_scale_s, 3)}（n={int(r.jump_n_own)}）{'；' + r.jump_flag if isinstance(r.jump_flag, str) and r.jump_flag else ''}",
                     f"{r.next_earn_d}{'' if r.next_earn_confirmed else '（估计）'}", r.divs_in_70d,
                     f"{f(r.bp_13f, 1)} → {r.tier}"])
    w(table(pd.DataFrame(rows, columns=["名字", "S（未复权收盘）", "链文件现价偏差", "β 原始→截断", "μ1", "μ2（T=56 天）",
                                        "μ4", f"σ_P h21/h42（{meth}）", "σ_F1 h21", "IV30 剔除财报", "跳空尺度 s",
                                        "下一次财报 d", "70 天内股息", "持仓 bp → 层"])))
    ov = list(inp.index[inp.user_valuation == "高估"])
    fair = list(inp.index[inp.user_valuation == "合理"])
    no_mu4 = [f"{t}（{inp.loc[t, 'mu4_status']}）" for t in inp.index if not np.isfinite(inp.loc[t, "mu4"])]
    peer_beta = [f"{t}：{inp.loc[t, 'beta_source']}" for t in inp.index if int(inp.loc[t, "beta_weeks_own"]) < 52]
    n_warn = int(inp.S_warn_gt_0p5pct.astype(bool).sum())
    w(f"r = {f(inp.r.iloc[0] * 100, 3)}%（{inp.r_source.iloc[0]}）。μ0 = r。μ2、μ3 随合约期限变，表中为 T = 56 天的值；"
      f"μ2 只用于用户判定高估的 {' '.join(ov)}（判定合理的 {' '.join(fair)} 取 μ1，其余无）。μ4 = 过去 252 日年化对数收益 + ½σ²；"
      f"没有 μ4 的：{names(no_mu4)}。β 截到 [{core.BETA_CLIP[0]}, {core.BETA_CLIP[1]}]；本股不足 52 周的：{names(peer_beta)}。"
      f"链文件现价与收盘相差 > 0.5%（§1 报警，⚠）的名字 {n_warn} 只；S 一律取 close_raw（v0.3 §1）。\n")
    # 3b σ_P 修订与偏差比
    w("### 3b. σ_P 的 v0.3 修订与偏差比（`research/cc14/vol/sigma_current.csv`）\n")
    w("偏差比 = mean(实现方差)/mean(预测方差)，> 1 即预测偏低（方差口径）；P1 起点–2022、P2 2023–24、P3 2025–26。"
      "\"σ 低估\"敏感性取单侧 σ_P × √max(1, P3 偏差比)（偏差比 < 1 时保持 σ_P）；双侧 σ_P × √P3 偏差比 只作对照"
      "（偏差比 < 1 时会把 σ 调低）。两者都只作敏感性（§5 的对应列），不替代 σ_P。\n")
    rows = []
    for t in inp.index:
        r = inp.loc[t]
        rows.append([t, f"{f(r.sigma_P_lognorm_h21, 3)} → {f(r.sigma_P_h21, 3)}", f"{f(r.sigma_P_lognorm_h42, 3)} → {f(r.sigma_P_h42, 3)}",
                     f(r.bias_P_h21_P1, 2), f(r.bias_P_h21_P2, 2), f(r.bias_P_h21_P3, 2), f(r.bias_P_h21_ALL, 2),
                     f(r.bias_F1_h21_ALL, 2), f(r.bias_P_h42_ALL, 2), int(r.n_bias_h21_ALL) if pd.notna(r.n_bias_h21_ALL) else "—",
                     "是" if str(r.underfc_P3_h21) == "True" else "否", f(r.sigma_P_adjP3up_h21, 3), f(r.sigma_P_adjP3_h21, 3),
                     f"{f(r.sigma_sens_lo_h21, 3)}（{r.sigma_sens_lo_src_h21}）", f"{f(r.sigma_sens_hi_h21, 3)}（{r.sigma_sens_hi_src_h21}）"])
    w(table(pd.DataFrame(rows, columns=["名字", "σ_P h21 修订前→后", "σ_P h42 修订前→后", "偏差比 P1", "P2", "P3（2025–26）",
                                        "全期", "F1 全期", "h42 全期", "行数", "2025–26 低估", "σ_P×√max(1, P3)（单侧）", "σ_P×√P3（双侧对照）",
                                        "候选 σ 下界（来源）", "候选 σ 上界（来源）"])))
    vr = vsel.get("v03_smearing_revision", {})
    if vr:
        w(f"修订后按同一规则重新选择：选定方法 {vr['before_lognorm']['sigma_p_method']} → {vr['after_duan']['sigma_p_method']}"
          f"（{'未变' if not vr['selection_changed'] else '改变'}），F7 切换 {'未变' if not vr['f7_switch_changed'] else '改变'}；"
          f"h = 21 共同样本 QLIKE {meth} {f(vr['before_lognorm']['h21_common_qlike'][meth], 4)} → {f(vr['after_duan']['h21_common_qlike'][meth], 4)}。"
          "这是看到核查意见后做的事后修订（见 `research/cc14/vol/VOL_STUDY.md`）。\n")
    prev_inp_path = OUT / "decisions_prev_v02.csv"
    if prev_inp_path.exists():
        reads[prev_inp_path] = None
    jch = chg[(chg.field == "jump_scale_s")] if len(chg) else pd.DataFrame()
    w(f"跳空参数（§5）为本次重跑的结果；与上一版相比跳空尺度 s 有变化的名字：{names(jch.ticker) if len(jch) else '无'}"
      "（对照见 `decision_changes.csv`）。\n")

    # ------------------------------------------------------------------ 4
    w(f"## 4. 压力限额（D11 = {f(d11, 0)} bp，按 A、B 层持仓市值分配）\n")
    rows = []
    for t in ab.index:
        r = sl.loc[t]
        rows.append([t, usd(r.budget_usd), f(r.budget_bp, 2), "是" if r.hist_short else "否",
                     r.user_top_contract if isinstance(r.user_top_contract, str) else "—",
                     f"{f(r.R_own_top, 3)} / {f(r.R_pool_top, 3)}", usd(r.loss_n20_top_usd), f(r.loss_n20_top_pct_budget, 0),
                     (f"{f(r.d11_min_20_bp, 1)}（{r.d11_min_20_contract}）" if np.isfinite(r.d11_min_20_bp) else "—"),
                     f(r.d11_required_20_top_bp, 0), r.user_status,
                     f"{r.user_contract} × {int(r.n_contracts)}" if isinstance(r.user_contract, str) else "—",
                     split_cell(dec.loc[t]),
                     f"{r.ref_contract}：{f(r.d11_required_20_ref_bp, 0)}" if isinstance(r.ref_contract, str) else "—"])
    w(table(pd.DataFrame(rows, columns=["名字", "预算 美元", "预算 bp", f"历史 < {r_own_min} 日", "用户规则首选",
                                        "R_own / R_pool（对数）", "首选 20% 覆盖压力损失 美元", "占预算 %",
                                        "选项 (a) 最小所需 D11 bp（合约）", "首选所需 D11 bp（参考）",
                                        "选约状态", "各名字预算内合约 × 张数", "§11.7 下单", "参考合约：所需 D11 bp"])))
    oa_d = sl.opt_a_all_D11_bp.dropna()
    if len(oa_d):
        oa_names = sl[sl.opt_a_all_contract.notna()]
        w(f"选项 (a) 最小所需 D11 = eligible 合约（更划算且在 20% 张数下 bid、价差、OI、容量都通过）中 20% 覆盖压力损失最小者所需的 D11；"
          f"D11 提高到该值时 §9.2 的顺序检验恰好在这张合约上通过（用户规则首选所需的 D11 更高，只作参考）。"
          f"D11 是组合参数：要让以上每只都做到 20%，须取其中最大值 {f(oa_d.iloc[0], 1)} bp；在该 D11 下各名字按 §9.2 所选："
          + "、".join(f"{r.Index} {r.opt_a_all_contract} × {int(r.opt_a_all_n)}" for r in oa_names.itertuples())
          + "（组合压力见 §6 的 option_a_all20）。")
    w(f"\nR_stress = max(R_own, R_pool)；历史 < {r_own_min} 日的名字同样取 max，只加标注：R_pool 起作用时标\"历史不足 {r_own_min} 日，用池化压力\"，"
      f"R_own 起作用时标\"历史不足 {r_own_min} 日，已取 max(R_own, R_pool)\"（本股已观察到的更大涨幅不丢）。"
      "限额内合约：候选池 = 更划算且 bid、价差、OI 通过的合约，容量按降后的张数重检，取压力与容量共同允许张数最多者（并列取每张压力损失最小者）。"
      "\"限额下达不到 20% 覆盖\"时须交用户在 (a) 提高 D11、(b) 降低覆盖（须改变 20–30% 的决定）、(c) 不做 三者中决定。\n")

    # ------------------------------------------------------------------ 5
    w("## 5. 敏感性（名字层：更划算且过滤通过的合约数（容量按 20% 张数）/ 降张数候选池合约数 / 选约状态）\n")
    lab = {"base": "基准", "p_mid": "p=mid", "p_bid_minus_tick": "p=bid−1tick", "delta_zero": "δ=0", "delta_hi": "δ=CI 上界",
           "sigma_F1": "F1（旧）", "sigma_F2": "F2", "sigma_F3": "F3", "sigma_F4": "F4", "sigma_F6": "F6", "sigma_F7": "F7",
           "sigma_IV30ex": "IV30ex", "sigma_P_lognorm": "修订前 σ_P", "sigma_P_adjP3up": "σ_P×√max(1, P3)（单侧）",
           "sigma_P_adjP3": "σ_P×√P3（双侧对照）", "sigma_sens_hi": "σ 上界", "jumps_own": "本股跳空", "require_B": "要求模型 B"}
    for g in par.get("delta_group", {}):
        lab[f"delta_{g}"] = f"δ={GRP.get(g, g)}值"
    for m in par["delta_alt"]:
        lab[f"delta_{m}"] = f"δ={m} 值"
        lab[f"sigma_{m}_delta"] = f"{m} 且 δ={m} 值"
    order = ["base", "p_mid", "p_bid_minus_tick", "delta_zero", "delta_hi"] + [f"delta_{g}" for g in par.get("delta_group", {})] + \
            [f"delta_{m}" for m in par["delta_alt"]] + \
            ["jumps_own", "require_B"]
    order_s = ["base", "sigma_F1", "sigma_F2", "sigma_F3", "sigma_F4", "sigma_F6", "sigma_F7", "sigma_IV30ex"] + \
              [f"sigma_{m}_delta" for m in par["delta_alt"]] + ["sigma_P_lognorm", "sigma_P_adjP3up", "sigma_P_adjP3", "sigma_sens_hi"]
    for vs_, title in ((order, "成交价、δ、跳空、模型 B"), (order_s, "σ 口径")):
        vs = [v for v in vs_ if v in set(sens.variant)]
        rows = []
        for t in list(ab.index) + list(cz.index):
            s = sens[sens.ticker == t].set_index("variant")
            rows.append([t] + [f"{int(s.loc[v, 'n_eligible'])}/{int(s.loc[v, 'n_limited_pool'])}/{ST[s.loc[v, 'select_status']]}"
                               if v in s.index else "—" for v in vs])
        w(f"**{title}**\n")
        w(table(pd.DataFrame(rows, columns=["名字"] + [lab.get(v, v) for v in vs])))
    dl = sens[sens.variant == "base"].delta_wc.iloc[0]
    alt_txt = "、".join(f"{m} {f(v, 2, pct=True)}" for m, v in par["delta_alt"].items())
    sv = set(sens.variant)
    dv_txt = (["δ = 0"] if "delta_zero" in sv else []) + [f"δ = {meth} 校准 CI 上界 {f(inp.delta_hi.iloc[0], 2, pct=True)}"]
    dv_txt += [f"δ 取同一 σ 下{GRP.get(g, g)}的校准值 {f(v, 3, pct=True)}" for g, v in par.get("delta_group", {}).items()
               if f"delta_{g}" in sv]
    dv_txt += [f"δ 取其他 σ 口径的校准值（{alt_txt}）"]
    om_txt = (["δ = 0"] if "delta_zero" not in sv else []) + \
             [f"δ 取{GRP.get(g, g)}值（{f(v, 2, pct=True)}）" for g, v in par.get("delta_group", {}).items() if f"delta_{g}" not in sv]
    w(f"基准 δ = {f(dl, 2, pct=True)}（{meth} 校准值，{GRP.get(par['delta_primary']['group'], par['delta_primary']['group'])}）；δ 变体："
      + "、".join(dv_txt) + "。" + (f"{'、'.join(om_txt)} 与基准 δ 相同，不单列。" if om_txt else "") + f"F7 只对当前 ln IV30² 在拟合样本 1–99 百分位内的名字计算；"
      "\"本股跳空\"只对事件数达到 §5(d) 门槛的名字计算；σ_P×√max(1, P3)（单侧，\"σ 低估\"敏感性的主口径）与 σ_P×√P3（双侧对照）只对有 2025–26 偏差比的名字计算；"
      "\"要求模型 B\"= 更划算须同时满足模型 B（稳健）。σ 变体只改模型 A；R_pool 与名字预算沿用基准，模型 B 一律用 σ_P。"
      "逐合约数字见 `sensitivity.csv` 的 ref_* 列（参考合约在各变体下的 E[X]% 与 μ*）。\n")

    # ------------------------------------------------------------------ 6
    w("## 6. 组合层（§12）\n")
    pw = ps[(ps.scope == "portfolio")].set_index("set")
    win = ps[ps.scope == "name_gain"].iloc[0]
    w(f"最坏 {basket_h} 日篮子窗口：{win.window_start} 至 {win.window_end}，篮子对数涨幅 {f(win.basket_gain_log, 3)}。\n")
    lab_set = {"final_limited": "各名字预算内合约（final_limited）", "final_split": "同上，按 §11.7 实际下单腿（final_split）",
               "option_a_all20": "选项 (a) 组合口径 × 20%（option_a_all20）",
               "user_top_20": "用户规则首选 × 20%（压力检验前，参考）",
               "max_yield_20": "最高年化 bid 收益率 × 20%（不看模型）"}
    rows = []
    for s in ("final_limited", "final_split", "option_a_all20", "user_top_20", "max_yield_20"):
        if s in pw.index:
            r = pw.loc[s]
            rows.append([lab_set[s], int(r.n_names), int(r.n_legs), usd(r.loss_usd), f(r.loss_bp, 2), f(r.set_D11_bp, 1),
                         f(r.loss_pct_set_D11, 0), usd(r.loss_nofill_usd), usd(r.standalone_stress_usd)])
    w(table(pd.DataFrame(rows, columns=["合约集合", "名字数", "合约数", "窗口损失 美元", "bp", "对应 D11 bp", "占该 D11 %",
                                        "不补值 美元", "各名字单独压力之和 美元"])))
    fl_items = sel[(sel.rule == "user") & sel.contract.notna() & sel.tier.isin(["A", "B"])]
    short = fl_items[fl_items.N < basket_h].sort_values("N")
    short_txt = ("、".join(f"{r.ticker} 的 {int(r.N)} 个交易日合约" for r in short.itertuples())
                 if len(short) else "")
    w(f"窗口损失 = 各名字按该窗口实际涨幅（没有完整历史的名字用 R_stress）计算的压力损失之和；D11 = {f(d11, 0)} bp = "
      f"{usd(pw.iloc[0].D11_usd)} 美元。"
      + (f"注意：{basket_h} 日窗口涨幅套到期限更短的合约上（{short_txt}）偏严。" if short_txt else "") + "\n")
    rows = []
    sp = sim[(sim.scope == "portfolio") & sim.p_gt0.notna()]
    for r in sp.itertuples():
        rows.append([lab_set[r.set], r.horizon, "μ_base" if r.drift == "mu_base" else "μ4", f(r.p_gt0, 1, pct=True),
                     f(r.median_bp, 2), f(r.q05_bp, 2), f(r.worst_bp, 2), f(r.mean_bp, 2), f(r.xi_fill_frac, 1, pct=True)])
    w(table(pd.DataFrame(rows, columns=["合约集合", "期限", "漂移", "P(ΣX>0)", "中位数 bp", "5% 分位 bp", "最差 bp",
                                        "均值 bp", "ξ 补抽比例"])))
    no_mu4_sim = sorted({x.split(" ")[0] for x in sim.note.dropna() for x in str(x).split("；") if x})
    w(f"模拟：每只按其合约期限连续滚动、每期复制当前合约；各名字同一历史起点日取 ξ（保持截面相关），{parp['block']}块自助 {n_boot} 次；"
      "ξ 按当前 σ_P 重标；跨财报时另抽 J。没有该日 ξ 的名字（短历史）从同 h 的池中补抽（比例见表）。"
      + (f"没有 μ4 的名字（{names(no_mu4_sim)}）在 μ4 行用 μ_base。" if no_mu4_sim else "")
      + "final_split 只做组合压力、不做模拟（同名多腿须共用同一个跳空 J，现有模拟按名字逐合约独立抽 J）。"
      "**μ_base 下的结果继承了模型对 σ_P 与漂移的假设，不是独立证据**；μ4 是过去一年的动量，是\"强势延续\"的压力情景。\n")

    # ------------------------------------------------------------------ 7
    w(f"## 7. 回测证据（§16 第 1 条；§13 回测，策略 {par['bt_strategy']}）\n")
    w(f"{par['bt_strategy']} = 用户选约规则、μ = μ1_t、σ = {meth}、δ = 0，每只一次持有一张、到期、按 bid 成交，"
      "年化超额 = ΣX/S ÷ 回测日历年数（覆盖部分），CI 为季度块自助；等级由回测阶段 `research/cc14/backtest/evidence.csv` 判定，"
      f"本脚本按同一规则从 `metrics_by_name.csv` 重判核对。注意筛选对用户判定高估的 {' '.join(ov)} 用 μ_base = μ2，回测主序列用 μ1；"
      "μ2 机械回放另列（只对有历史期权的高估名字；不是时点一致的信号）。回测未检验容量。\n")
    rows = []
    for t in list(ab.index) + list(cz.index):
        b = btv.loc[t]
        rows.append([t, inp.loc[t, "tier"], b.bt_level, b.bt_grade,
                     f"{f(b.bt_all_ann_excess, 1, pct=True, sign=True)} {ci(b.bt_all_ann_excess_lo, b.bt_all_ann_excess_hi, 1)}",
                     f"{f(b.bt_ex2526_ann_excess, 1, pct=True, sign=True)} {ci(b.bt_ex2526_ann_excess_lo, b.bt_ex2526_ann_excess_hi, 1)}",
                     "是" if bool(b.bt_flip_ex2526) else "否", f(b.bt_all_n_trades_per_offset, 1), f(b.bt_all_coverage, 0, pct=True),
                     f"{f(b.bt_all_fund_bp_per_year, 2, sign=True)} {ci(b.bt_all_fund_bp_lo, b.bt_all_fund_bp_hi, 2, pct=False)}",
                     (f"{b.bt_mu2_grade}：{f(b.bt_mu2_all_ann_excess, 1, pct=True, sign=True)} "
                      f"{ci(b.bt_mu2_all_ann_excess_lo, b.bt_mu2_all_ann_excess_hi, 1)}" if isinstance(b.bt_mu2_strategy, str) and b.bt_mu2_strategy else "—"),
                     b.bt_note if isinstance(b.bt_note, str) else ""])
    w(table(pd.DataFrame(rows, columns=["名字", "层", "等级", "回测原判级", "全期年化超额 [CI]", "剔除 2025–26 [CI]",
                                        "剔除后方向相反", "每相位交易数", "合格戳覆盖率", "基金 bp/年 [CI]",
                                        f"{par['bt_strategy_mu2']}（高估名字）", "说明"])))
    w("")

    # ------------------------------------------------------------------ 8
    w("## 8. 逐名摘要（决策卡数字）\n")
    for t in list(ab.index) + list(cz.index):
        d = dec.loc[t]
        w(f"### {t}（{d.tier} 层，持仓 {f(d.bp_13f, 1)} bp）\n")
        w(f"- 闸门：{d.gate_status}。模型结论：{d.model_conclusion}。合并结论：{d.conclusion}。")
        w(f"- 候选 {int(d.n_candidates)} 张，过滤通过 {int(d.n_pass_filters)}，模型 A 更划算 {int(d.n_favorable_A)}，"
          f"模型 B 更划算 {int(d.n_favorable_B)}，更划算且过滤通过 {int(d.n_eligible)}（其中稳健 {int(d.n_robust_eligible)}）；"
          f"δ = {f(d.delta_wc, 2, pct=True)}（{d.delta_status}）。")
        if not isinstance(d.contract, str):
            w("- 没有过滤通过的合约（bid、价差或容量不满足 §9.1），不出合约数字。")
            w(f"- 回测证据：{evidence_cell(d)}。\n")
            continue
        w(f"- 合约（{d.contract_kind}）：{d.contract}，DTE {int(d.dte)}，N {int(d.N)}，n_ex {int(d.n_ex)}，"
          f"{'跨财报' if d.cross_earnings else '不跨财报'}{'（财报日为估计）' if d.event_unconfirmed and d.cross_earnings else ''}；"
          f"bid/ask {f(d.bid)}/{f(d.ask)}，价差 {f(d.spread, 1, pct=True)}，OI {int(d.oi)}，成交 {int(d.volume)}，"
          f"容量 {int(d.cap)} 张（约束：{d.cap_binding}），最小变动价位 {d.tick_class}。张数 {int(d.n_contracts)}，覆盖 {f(d.coverage_pct, 2)}%。")
        w(f"- 改变结论的条件：只要你认为到 {d.expiry} 前年化收益低于 μ* = {f(d.mu_star_A, 1, pct=True)}（模型 A；模型 B {f(d.mu_star_B, 1, pct=True)}），"
          f"卖出就优于持有；相当于要求高估 g* = {f(d.g_star_1y_A, 1, pct=True)}（1 年回归）或 {f(d.g_star_2m_A, 1, pct=True)}（2 个月回归），g* ≤ 0 表示不需要高估。"
          f"对照：μ0 {f(d.mu0, 1, pct=True)}、μ1 {f(d.mu1, 1, pct=True)}、μ2 {f(d.mu2, 1, pct=True)}、μ3 {f(d.mu3, 1, pct=True)}、μ4 {f(d.mu4, 1, pct=True)}；"
          f"过去 21/42/252 日涨幅 {f(d.ret_21d, 1, pct=True)}/{f(d.ret_42d, 1, pct=True)}/{f(d.ret_252d, 1, pct=True)}"
          f"（年化对数 {f(d.ret_21d_ann_log, 0, pct=True)}/{f(d.ret_42d_ann_log, 0, pct=True)}/{f(d.ret_252d_ann_log, 0, pct=True)}）。")
        pc = lambda x: f(x, 3) + ("%" if pd.notna(x) and np.isfinite(float(x)) else "")   # noqa: E731
        exa = " / ".join(f"{k} {pc(d[f'ex_A_{k}_pct'])}" for k in ("mu0", "mu1", "mu2", "mu3", "mu4"))
        exb = " / ".join(f"{k} {pc(d[f'ex_B_{k}_pct'])}" for k in ("mu0", "mu1", "mu2", "mu3", "mu4"))
        w(f"- E[X]（占 S）：模型 A {exa}；模型 B {exb}。μ_base（{d.mu_base_key}）下 A {f(d.ex_A_base_usd_sh, 3)} 美元/股"
          f"（年化 {f(d.ex_A_base_ann_pct, 2)}%），B {f(d.ex_B_base_usd_sh, 3)} 美元/股；次日开盘回补口径 A {f(d.ex_base_open_A, 3)}。")
        w(f"- 三项分解（模型 A，μ_base，美元/股）：摩擦 {f(d.friction, 3, sign=True)}，波动溢价 {f(d.vol_premium, 3, sign=True)}，"
          f"漂移成本 {f(d.drift_cost, 3, sign=True)}（E[X] = 摩擦 + 波动溢价 − 漂移成本）；跳空贡献 {f(d.J_contrib_usd, 3, sign=True)}。"
          + card_sigma_text(t, d, inp, reads) + "，"
          f"σ_M(K) {f(d.sigma_M, 3)}，链上 IV {f(d.chain_iv, 3)}，σ* {f(d.sigma_star, 3)}。")
        w(f"- 风险：P(被行权) A {f(d.p_assign_A, 1, pct=True)} / B {f(d.p_assign_B, 1, pct=True)}；P(X<0) A {f(d.p_loss_A, 1, pct=True)}；"
          f"CVaR5 A {f(d.cvar5_A_usd, 2)} 美元/股；压力 R_stress {f(d.stress_R_stress, 3)}（{d.stress_R_source}），"
          f"损失 {usd(d.stress_loss_usd)} 美元（{f(d.stress_loss_bp, 2)} bp{('，占预算 ' + f(d.stress_loss_pct_budget, 0) + '%') if np.isfinite(d.stress_loss_pct_budget) else ''}）。")
        w(f"- 下单：底价 p_min {f(d.p_min, 3)}（向上取整 {f(d.p_min_tick_up)}），Δ_M {f(d.delta_M, 3)}；"
          f"单次挂价 {f(d.one_shot_price)}；改价阶梯 {d.order_ladder}；分批 {d.batch_plan}（以上按单一合约）。底价表与阈值表见 `pmin_tables.csv`、`threshold_tables.csv`。")
        if d.split_status != "not_applicable":
            legs = spl[(spl.ticker == t) & spl.contract.notna()]
            if d.split_status == "single_strike":
                w(f"- §11.7：{d.split_method}；所选合约前一日成交量 {usd(d.split_pick_volume)} 张。")
            elif len(legs):
                w(f"- §11.7（≤ {sp_k} 个行权价，单一行权价 ≤ {sp_frac * 100:.0f}%）：{d.split_method}；"
                  + ("张数不变" if d.split_status == "ok_same_n" else f"**{d.split_note}**")
                  + "。" + "；".join(f"腿 {int(x.leg)} {x.contract} × {int(x.n_contracts)}（{x.share_of_total * 100:.0f}%，容量 {int(x.cap)}，"
                                    f"每张压力 {usd(x.stress_loss_per_contract)} 美元，E[X|μ_base] {usd(x.ex_A_base_usd_total)} 美元，"
                                    f"底价 {f(x.p_min_tick_up)}，单次挂价 {f(x.one_shot_price)}，分批 {x.batch_plan}）"
                                    for x in legs.itertuples())
                  + f"；合计压力 {usd(d.split_stress_loss_usd)} 美元"
                  + (f"（预算 {usd(d.budget_usd)}）" if np.isfinite(d.budget_usd) else "")
                  + f"，合计 E[X|μ_base] 年化 {f(d.split_ex_A_base_bp_ann, 2)} bp。拆分腿的底价表、阈值表在两表中 rule = user_split。")
            else:
                w(f"- §11.7：**{d.split_status}**（{d.split_note}）。")
        w(f"- 事件（t, e]：{d.events_in_window if isinstance(d.events_in_window, str) else '无'}。70 天内股息：{d.divs_in_70d}。")
        w(f"- 回测证据：{evidence_cell(d)}。\n")

    # ------------------------------------------------------------------ 9
    w("## 9. 与上一版决策的对照（`decisions_prev_v02.csv` → 本版）\n")
    if len(chg):
        dch = chg[chg.kind == "decision"]
        if len(dch):
            w(table(dch[["ticker", "tier", "label", "prev", "cur"]].fillna("—").rename(
                columns={"ticker": "名字", "tier": "层", "label": "字段", "prev": "上一版", "cur": "本版"})))
        else:
            w("决策字段全部不变。\n")
        num = chg[chg.kind == "number"]
        if len(num):
            piv = num.pivot_table(index="ticker", columns="label", values="delta", aggfunc="first")
            rows = [[t] + [f(piv.loc[t, c], 0 if "美元" in c else 4, sign=True) for c in piv.columns] for t in piv.index]
            w("连续数字的变化（本版 − 上一版；E[X] 为年化 bp，μ*、σ_P、P 为小数）：\n")
            w(table(pd.DataFrame(rows, columns=["名字"] + list(piv.columns))))
        prev = pd.read_csv(OUT / "decisions_prev_v02.csv")
        prev = prev[prev.row_type == "name"].set_index("ticker")
        src = []
        if (chg.field == "sigma_P").any():
            src.append(f"σ_P 改用 Duan smearing（§8 v0.3；有合约的名字中 {(chg.field == 'sigma_P').sum()} 只 σ_P 变化，逐名见 §3b）")
        d_prev = sorted(set(prev.delta_wc.dropna().round(10))) if "delta_wc" in prev else []
        src.append(f"δ 由上一版 {'、'.join(f(x, 2, pct=True) for x in d_prev) or '—'}（{'、'.join(prev.delta_status.dropna().unique())}）"
                   f"改为 {f(par['delta_wc'], 2, pct=True)}（{par['delta_status']}）"
                   + ("，取值未变" if d_prev == [round(float(par['delta_wc']), 10)] else ""))
        n_sp = int((chg.field == "split_status").sum())
        if n_sp:
            src.append(f"§11.7 单一行权价规则（v0.3，{n_sp} 只拆分状态变化）")
        n_S = int((chg.field == "S").sum())
        src.append(f"S {'有 ' + str(n_S) + ' 只变化' if n_S else '全部不变（上一版已用 close_raw）'}")
        n_j = int((chg.field == "jump_scale_s").sum())
        src.append(f"跳空尺度 {'有 ' + str(n_j) + ' 只变化' if n_j else '全部不变'}")
        w("变化来源：" + "；".join(src) + "。逐项影响见 §3b、§5 与本表。\n")
    else:
        w("没有上一版决策存档，不作对照。\n")

    # ------------------------------------------------------------------ 10
    w("## 10. 偏离与口径\n")
    w("- σ_P 的期限：规格未写模型 A 用 21 日还是 42 日预测，本筛选按 §4 的映射（N − n_ex 最近的 ξ 网格 h ≤ 30 用 21 日，否则 42 日），A、B 相同。")
    w(f"- β 不足 52 周的名字（{names([t for t in inp.index if int(inp.loc[t, 'beta_weeks_own']) < 52])}）用类比组的 β 中位数"
      f"（{'、'.join(screen.BETA_PEERS)}，沿用 §5(b) 类比组；规格只写\"同业中位数\"）。")
    short_h = [t for t in inp.index if bool(inp.loc[t, "hist_short"])]
    own_gt = []
    for t in short_h:
        c = pd.read_csv(OUT / f"candidates_{t}.csv", usecols=["R_own", "R_pool"])
        reads[OUT / f"candidates_{t}.csv"] = None
        if (c.R_own > c.R_pool).any():
            own_gt.append(t)
    w(f"- 历史 < {r_own_min} 日的名字（{' '.join(short_h)}）：规格 §12 只写\"标'历史不足，用池化压力'\"。本筛选仍取 R_stress = max(R_own, R_pool)："
      "\"用池化压力\"是为防短历史的 R_own 偏小，本股已实际出现的更大涨幅不能丢，否则压力偏松。标注按实际起作用的一侧写："
      f"R_pool 起作用写\"历史不足 {r_own_min} 日，用池化压力\"；R_own 起作用写\"历史不足 {r_own_min} 日，已取 max(R_own, R_pool)\""
      + (f"（本期有合约 R_own > R_pool 的：{names(own_gt)}）。" if own_gt else "。"))
    w("- §9.2\"都不通过时，取压力最小的那张，张数降到预算内的最大值\"：张数降下来后，容量（§9.1\"张数 ≤ 容量\"）按降后的张数重检。"
      "候选池 = 更划算且 bid、价差、OI 通过的合约（不预先要求在 20% 张数下通过容量），n_i = min(20% 张数, 容量, floor(预算/每张压力损失))，"
      "取 n_i 最大者；并列时按规格取每张压力损失最小者，再并列按规则排序。容量为 0 的合约不进候选池。字面口径（只在 20% 张数下通过容量的合约里取压力最小者）的结果列在 `selection.csv`、"
      "`stress_limits.csv` 的 literal_* 列作对照。")
    w(f"- §11.7 行权价（v0.3）：\"所选行权价一日的分批上限\"取 core.batch_limit(所选合约在决策日的成交量) = max(10, 50% × 成交量)；"
      f"总张数不超过它时只用所选合约一个行权价。须拆时规格没写怎样分：status = ok 时按规则排序（所选合约在前）依次取不同行权价的腿，"
      f"每腿 ≤ min(容量, floor({sp_frac * 100:.0f}% N))，合计压力 ≤ 预算；不成或降张数时取合计压力最小的 1–{sp_k} 腿分配；拆不开时张数逐张下调，"
      "降到一日上限内回到单一行权价（reduced_n）。每条腿都须更划算且 bid、价差、OI 通过，容量按自己的张数检验；合规性由 core.strike_split_ok 判定。")
    pgrp = par["delta_primary"]
    per_lab = {"all": "全期"}.get(pgrp["period"], pgrp["period"])
    w(f"- δ：决策用的 δ 直接取 `delta.json` 的 delta_for_decisions.delta；它须与 σ_P 同方法（{meth}）的 by_sigma 值、主口径"
      f"（{GRP.get(pgrp['group'], pgrp['group'])}、{per_lab}、μ = {({"ghat": "ĝ"}).get(pgrp["mu"], pgrp["mu"])}）的 by_group 值逐位相等，primary.mu 须为 ghat，"
      f"better_calibrated_sigma.choice 须等于 σ_P 方法（{meth}），delta_for_decisions.sigma、status、better_calibrated_sigma 缺失都算对不上，"
      "任何一处对不上脚本即报错（不静默沿用旧 δ，也不自行改取其他组）。δ 的状态一律取 delta.json 的 status 原文。"
      "screen.py 在开始和结束时各核对一次全部输入的 sha256，运行中有输入被改写就报错；report.py 核对两份上游运行清单记的输入仍是当前文件。§9.1 没有规定 δ 用哪一组校准，这个主口径是校准阶段预先规定的（delta.json 的 primary）；"
      "同一 σ 下其他组的 δ 只作敏感性（§0、§5），待规格负责人确认。§13.4(e) 的 δ 只修正 μ = ĝ 下的高估，可实现口径（μ1）下的漂移高估不在 δ 内（见 §0 校准结论）。")
    w(f"- 回测证据等级：§16 只列四档，回测阶段的\"有但不报 CI（块数 < 8）\"归入\"样本不足\"；取 {par['bt_strategy']}（μ1）而不是筛选的 μ_base，"
      "因为 §13.2 规定 M-μ1 是\"用户选约规则\"的回测序列；μ2 回放只作补充。")
    w(f"- < {f(prem_min, 0)} bp 权利金分层：用用户规则首选合约；没有更划算合约时用过滤通过的最高年化 bid 收益率合约；没有过滤通过的合约则不触发。")
    w("- 容量先按 20% 覆盖张数检验（无持仓名字按 1 张），降张数时按降后张数重检；30% 覆盖只在 status = ok 时按 §10 四条检验。")
    w("- 组合压力的\"不分配\"对照做两种：不补值（没有历史的名字记 0）与各名字单独压力之和。组合模拟每期复制当前合约（相同 K/S、bid/S、期限、跨财报状态），周期数 round(H/N)。")
    w("- R1-open 的 κ 取本股 2018 年起隔夜跳空 ln E[e^ε]，与被行权与否独立。")
    w("- 闸门：`gates.csv` 为 §9.0 宽表（每只一行，G1–G5 为 facts 状态、G?_screen 为筛选推得的状态）；长表连同筛选说明在 `gates_long.csv`。")
    w(f"- 参数：{json.dumps(par, ensure_ascii=False)}\n")

    w("## 11. 文件\n")
    w("`inputs.csv`（逐名输入，含偏差比、δ、回测证据）、`candidates_<T>.csv`（逐合约全部指标）、`selection.csv`（用户规则与对照规则）、"
      "`decisions.csv`（决策卡数字，末行为合计）、`decisions_prev_v02.csv`（上一版存档）、`decision_changes.csv`（逐名对照）、"
      "`pmin_tables.csv`、`threshold_tables.csv`、`stress_limits.csv`、`split_plan.csv`（§11.7 下单腿明细）、`portfolio_stress.csv`、"
      "`portfolio_sim.csv`、`sensitivity.csv`、`gates.csv`（§9.0 宽表）、`gates_long.csv`、`backtest_evidence.csv`、"
      "`calibration_used.csv`、`columns.csv`（列说明）。\n")
    (OUT / "SCREEN.md").write_text("\n".join(L), encoding="utf-8")

    # ------------------------------------------------------------------ 运行清单
    man_r = {"script": screen.rel(Path(__file__)), "asof": asof, "spec": f"research/cc14/MODEL_SPEC.md {spec_version()}",
             "started_utc": t0.isoformat(), "finished_utc": datetime.now(timezone.utc).isoformat(),
             "upstream_runs": {"screen.py": {"started_utc": man["started_utc"], "finished_utc": man["finished_utc"]},
                               "portfolio.py": {"started_utc": manp["started_utc"], "finished_utc": manp["finished_utc"]}},
             "inputs": {screen.rel(p): {"sha256": screen.sha256(p), "bytes": p.stat().st_size,
                                        "mtime_utc": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()}
                        for p in sorted(reads, key=str)},
             "code": {screen.rel(p): screen.sha256(p) for p in (Path(__file__), Path(screen.__file__))},
             "outputs": {"SCREEN.md": screen.sha256(OUT / "SCREEN.md")}}
    (OUT / "run_manifest_report.json").write_text(json.dumps(man_r, ensure_ascii=False, indent=1), encoding="utf-8")
    print("SCREEN.md 已生成")


if __name__ == "__main__":
    main()
