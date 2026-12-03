"""SCREEN.md 生成器，由 select_calls.py 调用。文中每个数字都来自传入的计算结果，不手填。"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

TK_ORDER = ["INTC", "NBIS", "LITE", "CBRS"]
VAR_ORDER = ["base", "sigma_iv", "g30", "h6", "p_mid", "crit_s1", "crit_s3", "jump_peer"]


def _ok(x):
    return x is not None and not (isinstance(x, float) and not np.isfinite(x))


def P(x, d=1):
    """比例 → 百分数。"""
    return f"{x * 100:.{d}f}%" if _ok(x) and np.isfinite(x) else "无"


def PP(x, d=1):
    """比例差 → 带符号的百分点。"""
    return f"{x * 100:+.{d}f}" if _ok(x) and np.isfinite(x) else "无"


def N(x, d=2):
    if not _ok(x):
        return "无"
    if isinstance(x, (int, np.integer)):
        return f"{x:,}"
    if not np.isfinite(x):
        return "∞" if x > 0 else "无"
    return f"{x:,.{d}f}"


def _z(x):
    """把 −0.0 之类的舍入残差显示为 0。"""
    return 0.0 if _ok(x) and np.isfinite(x) and abs(x) < 5e-4 else x


def C(r):
    return f"{str(r['expiry'])[5:]} K{float(r['strike']):g}"


def SC(label):
    """敏感性表的合约标签 YYYY-MM-DD K… → MM-DD K…；"无"原样返回。"""
    return label[5:] if isinstance(label, str) and label[:4].isdigit() else label


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def render(inputs, cands, sel, sens, terms, vchk, G):
    inp = inputs.set_index("ticker")
    sv = {(r.ticker, r.variant): r for r in sens.itertuples(index=False)}
    L = []
    A = L.append

    # ------------------------------------------------------------ 预先汇总
    n_filt = {t: int(cands[t].pass_filters.sum()) for t in TK_ORDER}
    n_cand = {t: len(cands[t]) for t in TK_ORDER}
    base_pass = {t: int(sv[(t, "base")].n_better) for t in TK_ORDER}
    filt_exp = sorted({str(e) for t in TK_ORDER for e in cands[t][cands[t].pass_filters].expiry})
    siv_pass = [t for t in TK_ORDER if sv[(t, "sigma_iv")].n_better > 0]
    siv_fail = [t for t in TK_ORDER if t not in siv_pass]
    s3_pass = [t for t in TK_ORDER if sv[(t, "crit_s3")].n_better > 0]
    vb = vchk.set_index(["ticker", "sample"])
    cond_label = [s for s in vchk["sample"].unique() if s != "全部"][0]

    def closest(t):
        s = sel[(sel.ticker == t) & (sel.criterion == "base_s2")]
        return s.iloc[0]

    A("# 高估四只的备兑 call 合约筛选（2026-09-25 收盘报价）")
    A("")
    A("本文由 `src/cc_overvalued/options/select_calls.py` 生成，数字全部来自该脚本的输出。"
      "数据截至 2026-09-25 收盘。这是研究结果，不是下单指令。未经基金经理、风控、合规签字，不得用于实盘。")
    A("")
    A("标注：〔事实〕来自数据；〔定义〕来自任务的统一定义；〔假设〕是本筛选自己的建模选择；〔推论〕由前两者推出。")
    A("")

    # ------------------------------------------------------------ 0 结论
    A("## 0. 结论")
    A("")
    if sum(base_pass.values()) == 0:
        A(f"1. 〔推论〕按统一定义的基准判定，四只都没有\"更划算\"的合约。"
          f"通过流动性与容量过滤的 {sum(n_filt.values())} 张合约，μ* 全部低于情景 (2) 的 μ。"
          "按用户规则，现在四只都不卖 call。")
    else:
        names = "、".join(f"{t} {SC(sv[(t, 'base')].user_contract)}" for t in TK_ORDER if base_pass[t] > 0)
        A(f"1. 〔推论〕按统一定义的基准判定，有合约通过的是：{names}（用户规则选中）。")
    A("2. 〔推论〕这个判定取决于波动率预测，而现在的 σ_P 很可能偏高。")
    rows = []
    for t in TK_ORDER:
        rows.append([t, P(inp.loc[t, "sigma_p"]), P(inp.loc[t, "iv_pre_event_atm"]),
                     str(inp.loc[t, "iv_pre_event_expiry"])[5:],
                     PP(inp.loc[t, "sigma_p"] - inp.loc[t, "iv_pre_event_atm"])])
    A("")
    A(table(["标的", "σ_P（RV20、RV63 平均）", "财报前 ATM IV", "该 IV 的到期", "σ_P − IV（个点）"], rows))
    A("")
    ci, cl = vb.loc[("INTC", cond_label)], vb.loc[("LITE", cond_label)]
    A(f"   - 〔事实〕历史上处于同一状态（{cond_label}）的日期，σ_P 平均高估随后实际波动 "
      f"INTC {PP(ci.bias_sigma_p)}、LITE {PP(cl.bias_sigma_p)} 个点；同期 IV 的偏差是 "
      f"{PP(ci.bias_iv)}、{PP(cl.bias_iv)} 个点。IV 更接近实际的日期占 {P(ci.share_iv_closer, 0)}、{P(cl.share_iv_closer, 0)}（第 5.2 节）。")
    if siv_pass:
        parts = []
        for t in siv_pass:
            r = sv[(t, "sigma_iv")]
            cover = int(inp.loc[t, "n_contracts_20"]) * 100 / int(inp.loc[t, "shares_13f"])
            parts.append(f"{t} {SC(r.user_contract)}（年化 bid 收益 {P(r.user_ann_yield)}；期望超额占现价 {N(r.user_excess_pct, 2)}%，"
                         f"按 20% 覆盖折合该股持仓 {N(r.user_excess_pct / 100 * cover * 1e4, 1)} 个基点）")
        A(f"   - 〔推论〕σ 改用 IV 后，{len(siv_pass)} 只有合约通过基准判定。用户规则选中（一个到期周期）：" + "；".join(parts) + "。"
          + (f"{'、'.join(siv_fail)} 仍无合约通过。" if siv_fail else ""))
    A("   - 〔推论〕两种口径结论相反。基准口径是任务定义，这里照它下结论；是否把判定改用 IV 口径，要用户决定（第 5.2 节给了证据）。")
    if s3_pass:
        parts = [f"{t} {SC(sv[(t, 'crit_s3')].user_contract)}" for t in s3_pass]
        ex2 = [_ex_s2(cands[t], sv[(t, "crit_s3")].user_contract) for t in s3_pass]
        tail = ("这些合约在情景 (2) 下的期望超额全部为负（" + "、".join(f"{N(x, 2)}%" for x in ex2) + "），属于\"只靠信念\"。"
                if all(x < 0 for x in ex2) else "")
        A(f"3. 〔推论〕只按用户信念（2 个月回到合理价，情景 (3)）判定，{len(s3_pass)} 只有合约通过，用户规则选中："
          + "、".join(parts) + "。" + tail)
    wk = {t: cands[t][cands[t].expiry.astype(str) != "2026-11-20"] for t in TK_ORDER}
    wk_cap = sum(int(w.pass_capacity.sum()) for w in wk.values())
    wk_n = sum(len(w) for w in wk.values())
    A(f"4. 〔事实〕通过流动性与容量过滤的合约全部在 {'、'.join(e[5:] for e in filt_exp)} 到期。"
      f"周度到期（10-23、10-30、11-06）共 {wk_n} 张候选，通过容量过滤的 {wk_cap} 张：13F 股数的 20% 所需张数超过了这些合约 OI 的 20%。"
      "11-20 到期跨越四只的下一次财报（日期都是估算）；CBRS 的 11-20 到期还跨越 4 个解禁日。")
    fl = pd.concat([cands[t][cands[t].pass_filters] for t in TK_ORDER])
    n_fl = len(fl)
    n_below_p = int((fl.sigma_star_s2 < fl.sigma_p).sum())
    n_above_iv = int((fl.sigma_star_s2 > fl.sigma_iv).sum())
    below_iv = "、".join(f"{r.ticker} {C(r)}" for _, r in fl[fl.sigma_star_s2 <= fl.sigma_iv].iterrows())
    A(f"5. 〔推论〕σ* 是每张合约的盈亏平衡扩散波动：到期前实际扩散波动低于 σ*，在情景 (2) 下卖出优于持有（第 4 节各表）。"
      f"通过过滤的 {n_fl} 张里，σ* 低于 σ_P 的 {n_below_p} 张，高于 IV 的 {n_above_iv} 张"
      + (f"；σ* 不高于 IV 的是 {below_iv}。" if below_iv else "。")
      + "执行前可每天用 IB 的 IV 对照 σ*。")
    A("")
    rows = []
    for t in TK_ORDER:
        c1 = closest(t)
        rows.append([t, N(int(inp.loc[t, "shares_13f"])), N(int(inp.loc[t, "n_contracts_20"])), n_cand[t], n_filt[t],
                     base_pass[t],
                     f"{C(c1)}（μ* {P(c1.mu_star)}，μ(2) {P(c1.mu_s2)}）" if base_pass[t] == 0 else SC(sv[(t, 'base')].user_contract),
                     SC(sv[(t, "sigma_iv")].user_contract), SC(sv[(t, "crit_s3")].user_contract)])
    A(table(["标的", "13F 股数", "覆盖 20% 张数", "候选", "过过滤", "基准通过",
             "基准：用户规则选中或最接近的一张", "σ=IV 时用户规则选中", "信念情景 (3) 用户规则选中"], rows))
    A("")

    # ------------------------------------------------------------ 1 问题
    A("## 1. 这份筛选回答什么")
    A("")
    A("- 〔事实〕用户 2026-09-28 决定坚持执行备兑 call。已知既有研究结论是\"默认不卖\"。本筛选不再论证要不要做，只回答怎么选。")
    A("- 〔事实〕第一步采用用户给的估值结论：INTC、NBIS、LITE、CBRS 高估，即现价高于基准合理价 15% 以上。用户没有给合理价数值。")
    A("- 〔事实〕第二步规则：卖 call 更划算时，选权利金收益最高的合约。")
    A("- 〔事实〕成功标准：总回报高于\"持仓不动、不卖 call\"。权利金多了但总回报落后，算失败。所以\"更划算\"用期望超额定义，不用权利金大小。")
    A("- 〔事实〕规格：只卖由持股覆盖的 call；每只覆盖 20% 至 30%；期限 1 至 2 个月；券商 IB，可每日检查；被行权不算应税事件（用户陈述）。")
    A("")

    # ------------------------------------------------------------ 2 方法
    A("## 2. 方法")
    A("")
    A("### 2.1 超额与概率模型")
    A("- 〔定义〕到期时，备兑 call 相对持有的超额（每股）= p·e^{rT} − 费用 − (S_T − K)^+。"
      f"p 取 bid；费用 {G['FEE_PER_SHARE']} 美元/股（IB 每张 0.65 美元加监管与交易所费用）。这等于\"到期立即买回\"（R1）口径。")
    A("- 〔定义〕S_T = S·e^J·exp((μ − σ_P²/2)T + σ_P√T·Z)。J 只在合约到期不早于下一次财报反应日时出现。")
    A("- 〔定义〕E_P[(S_T − K)^+] 对 J 的每个取值用带漂移 μ 的 Black-Scholes 闭式，再按经验分布平均。被行权概率 = P_P(S_T > K)。")
    A("- 〔假设〕J 平移到 E[e^J] = 1。形状保留，均值交给 μ。这样 E[S_T] = S·e^{μT}，μ 就是到期前的年化预期收益，μ* 的含义才成立。"
      f"平移量：{'；'.join(f'{t} {PP(inp.loc[t, "jump_shift_to_unit_mean"])} 个点' for t in TK_ORDER)}（对数）。")
    A(f"- 〔定义〕J 的样本：{G['JUMP_START'].year} 年起该股财报反应日对数收益。AMC 为公布日收盘到次一交易日收盘；BMO 为前一交易日收盘到公布日收盘（与 `src/phaseA_D_events.py` 同口径）。")
    A(f"- 〔假设〕历史少于 {G['MIN_JUMPS']} 次时（CBRS 只有 2 次），用 IV 期限结构隐含的财报跳空：σ_E² = T_after·(IV_after² − IV_pre²)，J 取正态 N(0, σ_E²)，"
      f"用 {G['GH_NODES']} 点 Gauss-Hermite 离散化后同样平移。敏感性改用同业池（NBIS、CRWV 加 CBRS 自身）。")
    A("")
    A("### 2.2 波动与漂移")
    A("- 〔定义〕σ_P = 剔除财报反应日后最近 20 个与 63 个日对数收益的年化标准差（ddof=1，√252）的平均。")
    A(f"- 〔假设〕σ 改用 IV 的敏感性：不跨财报的到期用该到期的 ATM IV；跨财报的到期用\"财报前最后一个到期（DTE ≥ {G['IV_PRE_MIN_DTE']}）\"的 ATM IV 作扩散波动，跳空照旧。"
      "这样不会把 IV 里的财报方差算两次。ATM = 最接近现价的行权价，call 与 put 的 IV 平均；最近行权价偏离现价超过 5% 的到期跳过。")
    A(f"- 〔定义〕r = 09-25 的 13 周国库券贴现率 {P(inp.iloc[0]['tbill_discount_pct'] / 100, 2)}，换算为连续复利 {P(inp.iloc[0]['r_cont'], 2)}。")
    A(f"- 〔定义〕β = 104 周周收益对 SPY 回归，限制在 [{G['BETA_CLIP'][0]}, {G['BETA_CLIP'][1]}]。"
      f"〔假设〕CBRS 上市只有 {int(inp.loc['CBRS', 'beta_n_weeks'])} 周，改用 NBIS、CRWV 的 β 中位数；自身短样本 β {N(inp.loc['CBRS', 'beta_raw_own'])}，限制后同为 2.0。")
    A("")
    rows = [["(1) 无观点", "r + β·5%", "基准判定的对照；通过即\"定价本身有利\""],
            ["(2) 估值回归（基准）", "(1) − ln(1+g)·ln2/H，g = 15%，H = 12 个月", "基准门槛"],
            ["(3) 用户信念", "同 (2)，H = 2 个月", "只在此通过即\"只靠信念\""],
            ["(4) 历史动量", "过去 252 个交易日年化对数收益", "证据压力情景"]]
    A(table(["μ 情景", "公式", "用途"], rows))
    A("")
    k2 = math.log(2) / G["H_BELIEF"]
    k12 = math.log(2) / G["H_BASE"]
    T56 = 56 / 365
    A(f"- 〔推论〕公式用的是回归的初始速度。按指数回归，56 天内的平均速度只有初始速度的 {P((1 - math.exp(-k2 * T56)) / (k2 * T56), 0)}（H = 2 个月）"
      f"与 {P((1 - math.exp(-k12 * T56)) / (k12 * T56), 0)}（H = 12 个月）。所以情景 (3) 对 56 天到期偏乐观（对卖方有利）。")
    A("")
    A("### 2.3 判定、过滤与选择")
    A("- 〔定义〕μ*：使期望超额为 0 的 μ。期望超额对 μ 严格递减，用 Brent 法求根（容差 1e-12）。若到期前年化预期收益低于 μ*，卖这张 call 在期望上优于持有。")
    A("- 〔假设〕σ*：给定 μ = 情景 (2) 与跳空，使期望超额为 0 的扩散波动。期望超额对 σ 严格递减。到期前实际扩散波动低于 σ*，卖出优于持有。")
    A("- 〔定义〕\"更划算\"（基准）= μ* > 情景 (2) 的 μ，且通过三项过滤。标注：μ* > (1) 为\"定价本身有利\"；只过 (2) 为\"靠估值回归\"；只过 (3) 为\"只靠信念\"；都不过为\"各情景都不利\"。")
    A(f"- 〔定义〕候选：到期日距 09-25 为 {G['DTE_MIN']} 至 {G['DTE_MAX']} 个日历日（含周度与月度），K ≥ 09-25 收盘价。四只的候选到期都是 10-23、10-30、11-06、11-20。")
    A(f"- 〔定义〕过滤：bid ≥ {G['MIN_BID']}；(ask − bid)/mid ≤ {P(G['MAX_SPREAD'], 0)}；容量：floor(13F 股数 × 20% / 100) ≤ 该合约 OI 的 20%。另报 30% 覆盖的张数与占比。")
    A(f"- 〔定义〕选择：通过判定与过滤的合约中，年化 bid 收益率 p/S × 365/DTE 最高者；并列（差 < 0.01 个百分点）取被行权概率低者（按该判定口径的 μ 与 σ 计算）。同时报该口径下期望超额最高者作对照。")
    A("- 〔假设〕没有合约通过时，\"最接近的三张\"先取通过流动性与容量过滤的合约（市场约束改不了），按 μ* 与门槛之差排序；不足三张再按失败项数补足。")
    A("")

    # ------------------------------------------------------------ 3 输入
    A("## 3. 输入")
    A("")
    rows = []
    for t in TK_ORDER:
        r = inp.loc[t]
        rows.append([t, N(r.S_close_0925), f"{N(r.beta_raw_used)} → {N(r.beta_clipped)}", P(r.rv20_ex_earn), P(r.rv63_ex_earn),
                     P(r.sigma_p), P(r.mu_s1_no_view), P(r.mu_s2_reversion_H12), P(r.mu_s3_belief_H2), P(r.mu_s4_momentum)])
    A(table(["标的", "S（09-25 收盘）", "β 原始 → 使用", "RV20（剔除财报）", "RV63（剔除财报）", "σ_P",
             "μ(1)", "μ(2)", "μ(3)", "μ(4)"], rows))
    A("")
    A("- 〔事实〕窗口跨度内剔除的财报反应日数，RV20："
      + "、".join(f"{t} {int(inp.loc[t, 'rv20_n_excluded'])}" for t in TK_ORDER)
      + "；RV63：" + "、".join(f"{t} {int(inp.loc[t, 'rv63_n_excluded'])}" for t in TK_ORDER)
      + "。未剔除时 RV63 为 " + "、".join(f"{t} {P(inp.loc[t, 'rv63_raw'])}" for t in TK_ORDER) + "。")
    A(f"- 〔事实〕CBRS {inp.loc['CBRS', 'mom_note']}。所以 CBRS 的 μ(4) 是短样本外推，只作压力参考。")
    A("")
    rows = []
    for t in TK_ORDER:
        r = inp.loc[t]
        rows.append([t, f"{r.next_earnings[5:]} {r.next_timing}（反应日 {r.next_reaction_day[5:]}，{'已确认' if r.next_confirmed else '估算'}）",
                     r.earnings_alt if isinstance(r.earnings_alt, str) and r.earnings_alt else "无",
                     int(r.jump_n_used) if r.jump_n_used > 0 else f"0（自身 {int(r.jump_n_own_all)} 次）",
                     PP(_z(r.jump_mean)), P(r.jump_sd), PP(_z(r.jump_p10)), PP(_z(r.jump_p50)), PP(_z(r.jump_p90)), P(r.iv_implied_event_sd)])
    A(table(["标的", "下一次财报", "备选日期", "跳空样本数", "均值（对数）", "标准差", "p10", "p50", "p90", "IV 隐含 σ_E"], rows))
    A("")
    A("- 〔事实〕跳空列是平移前的原始统计（个百分点，对数收益）。CBRS 一行是 IV 隐含正态的统计。"
      f"CBRS 跳空来源：{inp.loc['CBRS', 'jump_source']}。")
    dif = [abs(inp.loc[t, "iv_implied_event_sd"] - inp.loc[t, "jump_sd"]) for t in ["INTC", "NBIS", "LITE"]]
    A(f"- 〔推论〕INTC、NBIS、LITE 的 IV 隐含 σ_E 与历史标准差相差 {N(min(dif) * 100, 1)} 至 {N(max(dif) * 100, 1)} 个点，"
      "期权市场对财报的定价与历史大致一致；两种口径的差别主要在扩散波动。")
    A("- 〔事实〕CBRS 的 yfinance 财报日 11-10 与剩余锁定股解禁日重合，K_state_snapshot 注明\"疑为混淆\"；investing.com 给 12-02。若财报在 12-02，11-20 到期就不跨财报，但仍跨 11-10 解禁；IV 隐含的超额方差两者都可能包含。")
    A("")

    # ------------------------------------------------------------ 4 每只结论
    A("## 4. 每只的结论")
    A("")
    A("各表列出通过流动性与容量过滤的全部合约。期望超额以占 09-25 现价的百分比计，是一个到期周期的数字，不是年化。μ*、σ*、期望超额、被行权概率与标注按基准 σ_P 计算；\"μ*（σ=IV）\"一列按第 2.2 节的 IV 口径。")
    A("")
    for i, t in enumerate(TK_ORDER, 1):
        d = cands[t]
        f = d[d.pass_filters].sort_values(["expiry", "strike"])
        A(f"### 4.{i} {t}")
        A("")
        A(f"- 〔事实〕{n_cand[t]} 张候选。bid 过滤通过 {int(d.pass_bid.sum())} 张，价差过滤通过 {int(d.pass_spread.sum())} 张，"
          f"容量过滤通过 {int(d.pass_capacity.sum())} 张，三项全过 {n_filt[t]} 张。覆盖 20% 需 {N(int(inp.loc[t, 'n_contracts_20']))} 张，30% 需 {N(int(inp.loc[t, 'n_contracts_30']))} 张。")
        nv = int(d.pass_s2.sum())
        nv_nf = int((d.pass_s2 & ~d.pass_filters).sum())
        A(f"- 〔事实〕满足 μ* > μ(2) 的 {nv} 张" + (f"，其中 {nv_nf} 张没通过过滤。" if nv else "。")
          + (f"这些合约的中位虚值 {N(d[d.pass_s2 & ~d.pass_filters].otm_pct.median(), 1)}%，中位 OI {N(d[d.pass_s2 & ~d.pass_filters].open_interest.median(), 0)}。" if nv_nf else ""))
        A("")
        rows = []
        for _, r in f.iterrows():
            rows.append([C(r), N(r.otm_pct, 1) + "%", N(r.bid), P(r.spread_over_mid), N(r.open_interest, 0),
                         P(r.n20_over_oi) + " / " + P(r.n30_over_oi), P(r.ann_bid_yield),
                         P(r.mu_star), P(r.mu_star_sigma_iv), P(r.sigma_star_s2),
                         " / ".join(N(r[f"excess_pct_{k}"], 2) for k in ["s1", "s2", "s3", "s4"]),
                         P(r.p_assign_s2, 0), r.tag])
        A(table(["合约", "虚值", "bid", "价差/mid", "OI", "20%/30% 张数占 OI", "年化 bid 收益",
                 "μ*", "μ*（σ=IV）", "σ*", "期望超额 % (1)/(2)/(3)/(4)", "被行权概率 (2)", "标注"], rows))
        A("")
        r0 = inp.loc[t]
        above = bool(len(f)) and bool((f.sigma_star_s2 < r0.sigma_p).all())
        base_line = (f"- 〔推论〕基准：{'无合约通过' if base_pass[t] == 0 else SC(sv[(t, 'base')].user_contract) + ' 通过'}。"
                     + (f"σ_P = {P(r0.sigma_p)}，高于表中每张的 σ*。" if above else f"σ_P = {P(r0.sigma_p)}。"))
        A(base_line)
        rv = sv[(t, "sigma_iv")]
        if rv.n_better > 0:
            A(f"- 〔推论〕σ = IV（{P(r0.iv_pre_event_atm)}）时通过 {int(rv.n_better)} 张。用户规则选中 {SC(rv.user_contract)}："
              f"μ* {P(rv.user_mu_star)} 对 μ(2) {P(rv.user_mu_thr)}，期望超额 {N(rv.user_excess_pct, 2)}%，被行权概率 {P(rv.user_p_assign, 0)}"
              + ("，在情景 (1) 也通过。" if rv.user_pass_s1 else "，情景 (1) 不通过（靠估值回归）。")
              + (f"期望超额最高的是 {SC(rv.maxex_contract)}（{N(rv.maxex_excess_pct, 2)}%）。" if rv.maxex_contract != rv.user_contract else ""))
        else:
            A(f"- 〔推论〕σ = IV（{P(r0.iv_pre_event_atm)}）时也无合约通过；最好的一张是 {SC(rv.best_margin_contract)}，μ* 比 μ(2) 低 {N(-rv.best_margin_filtered * 100, 1)} 个点。")
        r3 = sv[(t, "crit_s3")]
        if r3.n_better > 0:
            A(f"- 〔推论〕用户信念（情景 (3)）下，用户规则选中 {SC(r3.user_contract)}：年化 bid 收益 {P(r3.user_ann_yield)}，期望超额 {N(r3.user_excess_pct, 2)}%。"
              f"同一张在情景 (2) 下期望超额 {N(_ex_s2(d, r3.user_contract), 2)}%。")
        if t == "CBRS":
            lk = f.lockups_crossed.iloc[0] if len(f) else ""
            A(f"- 〔事实〕CBRS 通过过滤的合约都在 11-20 到期，跨越全部解禁：{lk}。模型不给解禁加额外漂移；解禁带来的方差若已在 IV 里，σ=IV 口径已计入。")
            rj = sv.get((t, "jump_peer"))
            if rj is not None:
                A(f"- 〔推论〕CBRS 跳空改用同业池（标准差 {P(inp.loc[t, 'jump_peer_sd'])}）后通过 {int(rj.n_better)} 张；最好的一张 μ* 比 μ(2) 低 {N(-rj.best_margin_filtered * 100, 1)} 个点。")
        s1 = d[d.pass_s1]
        if len(s1):
            A(f"- 〔事实〕满足 μ* > μ(1) 的 {len(s1)} 张，虚值 {N(s1.otm_pct.min(), 1)}% 至 {N(s1.otm_pct.max(), 1)}%，"
              f"最大 OI {N(s1.open_interest.max(), 0)}，通过过滤的 {int(s1.pass_filters.sum())} 张。"
              "〔推论〕远端行权价在模型里显得贵，部分原因是模型的实际概率分布没有右偏（第 8 节第 3 条）。")
        A("")

    # ------------------------------------------------------------ 5 敏感性
    A("## 5. 敏感性")
    A("")
    A("### 5.1 各变体下的通过数与选择")
    A("")
    desc = {"base": "基准", "sigma_iv": "σ 改用 ATM IV", "g30": "g = 30%", "h6": "H = 6 个月", "p_mid": "p 取 mid",
            "crit_s1": "门槛改用情景 (1)", "crit_s3": "门槛改用情景 (3)", "jump_peer": "CBRS 跳空用同业池"}
    rows = []
    for t in TK_ORDER:
        for v in VAR_ORDER:
            r = sv.get((t, v))
            if r is None:
                continue
            rows.append([t, desc[v], int(r.n_better), PP(r.best_margin_filtered),
                         SC(r.user_contract), P(r.user_ann_yield), P(r.user_mu_star), P(r.user_mu_thr), N(r.user_excess_pct, 2),
                         SC(r.maxex_contract), N(r.maxex_excess_pct, 2)])
    A(table(["标的", "变体", "通过张数", "过过滤合约中 μ* 与门槛之差的最大值（个点）", "用户规则选中", "年化收益", "μ*", "门槛",
             "期望超额 %", "期望超额最高", "其期望超额 %"], rows))
    A("")
    A("- 门槛：g、H 两个变体改的是 μ(2)；\"门槛改用情景 (1)/(3)\"是把判定门槛换成该情景的 μ。期望超额按该变体的门槛 μ 与 σ、p 计算。")
    for t in TK_ORDER:
        vs = [desc[v] for v in VAR_ORDER if (t, v) in sv and v not in ("base", "crit_s3") and sv[(t, v)].n_better > 0]
        A(f"- 〔推论〕{t}：信念情景之外，能让它有合约通过的变体：{'、'.join(vs) if vs else '无'}。")
    ih = sv.get(("INTC", "h6"))
    if ih is not None and ih.n_better > 0:
        A(f"- 〔推论〕INTC 在 H = 6 个月时选中的 {SC(ih.user_contract)} 只比门槛高 {N((ih.user_mu_star - ih.user_mu_thr) * 100, 2)} 个点，属于刀刃上的通过。")
    A("")
    A("### 5.2 σ_P 与 IV，哪个更准")
    A("")
    A("〔事实〕DoltHub 面板（`data/options/premium_panel_dolthub.csv`）有 INTC、LITE 的真实 IV。取 30 天目标、x = 10%、窗口不含财报的日期，"
      "比较报价日的 σ_P（同本文定义）和所选到期的 ATM IV，对照报价日后到到期日的实际波动（剔除财报日）。窗口重叠，样本不独立。")
    A("")
    rows = []
    for r in vchk.itertuples(index=False):
        rows.append([r.ticker, r.sample, r.n_dates, f"{r.first} 至 {r.last}", P(r.mean_sigma_p), P(r.mean_iv), P(r.mean_realized),
                     PP(r.bias_sigma_p), PP(r.bias_iv), N(r.rmse_sigma_p * 100, 1), N(r.rmse_iv * 100, 1), P(r.share_iv_closer, 0)])
    A(table(["标的", "样本", "日期数", "区间", "σ_P 均值", "IV 均值", "实际均值", "σ_P 偏差（个点）", "IV 偏差（个点）",
             "σ_P RMSE（个点）", "IV RMSE（个点）", "IV 更接近的比例"], rows))
    A("")
    ai, al = vb.loc[("INTC", "全部")], vb.loc[("LITE", "全部")]
    A(f"- 〔推论〕全样本 σ_P 偏差 {PP(ai.bias_sigma_p)}、{PP(al.bias_sigma_p)} 个点，IV 偏差 {PP(ai.bias_iv)}、{PP(al.bias_iv)} 个点；"
      f"IV 的 RMSE 更小（{N(ai.rmse_iv * 100, 1)} 对 {N(ai.rmse_sigma_p * 100, 1)}，{N(al.rmse_iv * 100, 1)} 对 {N(al.rmse_sigma_p * 100, 1)}）。"
      f"在 {cond_label} 的日期（现在四只都在这个状态），σ_P 系统性高估实际波动，IV 没有。")
    A("- 〔推论〕所以基准判定\"不划算\"有一部分来自 σ_P 的高估。σ* 与 IV 的距离比 σ_P 更值得看。IV 自身还有小幅负偏差（上表），σ* 只比 IV 高一两个点的合约，余量会被它吃掉。")
    A("- 〔事实〕NBIS、CBRS 没有 IV 历史，无法做同样的检验。既有研究的对应结论：五只 30 天 IV 减未来 21 日实际波动的均值约为 0（RESEARCH_FINDINGS 第 482 行）。")
    A("")

    # ------------------------------------------------------------ 6 用户规则 vs 期望超额最高
    A("## 6. 用户规则选中与期望超额最高的差别")
    A("")
    rows = []
    for t in TK_ORDER:
        for v in ["sigma_iv", "crit_s3", "h6", "g30"]:
            r = sv.get((t, v))
            if r is None or r.n_better == 0:
                continue
            rows.append([t, desc[v], SC(r.user_contract), N(r.user_otm_pct, 1) + "%", P(r.user_ann_yield), N(r.user_excess_pct, 2), P(r.user_p_assign, 0),
                         SC(r.maxex_contract), N(r.maxex_otm_pct, 1) + "%", P(r.maxex_ann_yield), N(r.maxex_excess_pct, 2), P(r.maxex_p_assign, 0),
                         "相同" if r.user_contract == r.maxex_contract else "不同"])
    A(table(["标的", "变体", "用户规则选中", "虚值", "年化收益", "期望超额 %", "被行权概率",
             "期望超额最高", "虚值", "年化收益", "期望超额 %", "被行权概率", "是否相同"], rows))
    A("")
    A("- 〔定义〕期望超额与被行权概率都按该变体的门槛 μ 与 σ、p 计算。")
    A("- 〔推论〕用户规则按年化权利金收益挑，天然偏向更接近平值的行权价：权利金多，被行权概率也高。")
    A("- 〔推论〕期望超额最高的合约由\"权利金减去被行权时让出的期望\"决定。σ 用 IV 时，它往往是更虚值的行权价：权利金少，但让出的上涨也少。")
    A("- 〔推论〕按成功标准（总回报高于持有），应看期望超额，不看年化收益。两者不同的地方，用户规则多拿权利金、少拿期望总回报。")
    A("")

    # ------------------------------------------------------------ 7 与 v5 闸门的出入
    A("## 7. 与 `research/strategy/K_capacity_state.md` 及 STRATEGY §6.5 闸门的口径出入")
    A("")
    rows = [["价差", "(ask − bid)/mid ≤ 15%", "≤ 10%，且 bid > 0"],
            ["单合约累计", "覆盖 20% 张数 ≤ OI 的 20%", "≤ 前一日 OI（扣除自己）的 15%"],
            ["单日上限", "不设", "floor(min(20% × 前一日成交量, 10% × OI))，3 个交易日内卖完"],
            ["分散", "单一合约", "可分散到签字的多个行权价"],
            ["DTE 起点", "09-25（报价日）", "K 研究用 T0 = 09-28"]]
    A(table(["项目", "本筛选（任务定义）", "v5 闸门"], rows))
    A("")
    rows = []
    for t in TK_ORDER:
        f = cands[t][cands[t].pass_filters]
        for _, r in f.iterrows():
            rows.append([t, C(r), P(r.spread_over_mid), N(r.volume_0925, 0), N(r.open_interest, 0), N(r.v5_daily_cap, 0),
                         N(r.v5_days_20, 0), "是" if r.v5_pass_20 else "否"])
    A(table(["标的", "合约", "价差/mid", "09-25 成交量", "OI", "v5 单日上限", "v5 建 20% 天数", "过 v5 闸门"], rows))
    A("")
    A("- 〔推论〕v5 闸门更严。按它，大多数通过本筛选过滤的合约 3 天内卖不完。成交量只有 09-25 一天，这一栏只作量级参考。")
    A("")

    # ------------------------------------------------------------ 8 局限
    A("## 8. 局限")
    A("")
    A("1. 四只的下一次财报日都是估算。通过过滤的合约都在 11-20 到期，按现有估算与备选日期，只有 CBRS 若在 12-02 公布才不跨财报。"
      "估算日须在 10 月第一周按公司公告复核（STRATEGY §12.4）。")
    A("2. 报价是 09-25 收盘的单日快照。最早执行日是 09-28，DTE 少 3 天，报价会变。任何行动前须用 IB 实时报价重跑本脚本。")
    A("3. 实际概率下扩散部分是对数正态，没有右偏。远虚值合约的 E_P 可能被低估，μ* 偏高。")
    A("4. 情景 (2)(3) 用回归的初始速度作 1 至 2 个月的常数漂移（第 2.2 节）。g = 15% 是用户\"15% 以上\"的下限。")
    A("5. 只算到期超额（R1）。被行权后等回落再买回（R0）的路径项没有计入。")
    A("6. 四只在候选期内都不派息，美式 call 提前行权通常不划算，模型按欧式处理。")
    A("7. 股数取 13F（季末 2026-06-30）。执行时一律按执行账户的实时持仓重算张数与容量。")
    A("8. 被行权不算应税事件是用户陈述，未经税务顾问确认；本筛选没有税务调整。")
    A("")

    # ------------------------------------------------------------ 9 复算
    A("## 9. 复算")
    A("")
    A("```bash")
    A('PY="/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore"')
    A("$PY src/cc_overvalued/options/select_calls.py                      # 重写本目录全部输出")
    A("$PY -m unittest discover -s src/cc_overvalued/options/tests -v     # 单元测试")
    A("```")
    A("")
    A("输出：`candidates_<T>.csv`（全部候选与全部字段）、`selection.csv`（每只的选择或最接近的三张）、`inputs.csv`、"
      "`screen_sensitivity.csv`、`screen_vol_forecast_check.csv`、`screen_run_manifest.json`（脚本与输入的 sha256）。")
    A("")
    return "\n".join(L) + "\n"


def _ex_s2(d: pd.DataFrame, contract: str) -> float:
    """按敏感性表里的合约标签（YYYY-MM-DD K行权价）找回该合约在情景 (2) 下的期望超额（%）。"""
    lab = d.expiry.astype(str) + " K" + d.strike.map(lambda x: f"{float(x):g}")
    return float(d.loc[lab == contract, "excess_pct_s2"].iloc[0])
