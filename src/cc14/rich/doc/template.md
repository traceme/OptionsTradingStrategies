<!-- 模板：由 src/cc14/rich/doc/build_doc.py 填充，生成 research/STRATEGY_CC14_RICH.md。占位符以外不得写阿拉伯数字（允许清单见生成脚本）。 -->
<!-- 用语约束（SPEC §1、§6）：T4 只与 T3 同句出现；不写“增厚收益”“额外收益”；“贵”只用于 A1 格，其他地方加引号、写“最贵”，或写“偏高”“相对最高”；“卖 call 比挂单更划算”只作为 §6 条件的名称引用。 -->
# 十四只备兑 call：期权什么时候最贵，卖 call 什么时候最划算

**研究结论，不是交易指令，不下单。** 数据截至 {{asof}}。规格 `research/cc14/rich/SPEC.md` v0.3。本文由 `src/cc14/rich/doc/build_doc.py` 从研究输出生成；每个数字的来源登记在 `research/cc14/rich/doc_numbers.md`，由 `src/cc14/rich/verify_rich_doc.py` 独立核对。未经基金经理、风控、合规签字不得用于实盘。

## 0. 结论

你的问题换了：不再和“持股不动”比。K 由你的交易系统决定，在 K 被 call 走就是减仓。所以每次真正的选择是三选一：**卖 call**、**在 K 挂限价单**、**不操作**。“不操作”就是照交易系统在 K 挂限价单，不是持股不动。

### 0.0 一页答案

1. **什么时候最贵。** {{BLOCK:box_rich}}。
2. **财报时点（探索，不校正；档名是开仓日距财报的交易日数）。** {{BLOCK:box_earn}}。
3. **能否事先择时。** {{BLOCK:box_timing}}。
4. **卖 call 对在 K 挂限价单。** {{BLOCK:box_t3}}。
5. **现在怎么做。** {{BLOCK:box_now}}。
6. **例外与分歧。** {{BLOCK:box_path}}
7. **做不了的部分。** {{BLOCK:box_cap}}53–70 天（当前标准月度合约大多是 {{sp.long}} 天）没有期权历史，不下判断。

以下 §0.1 给出各条的区间与检验；单位换算见 §1.2。

### 0.1 答案的依据

1. **A1：{{BLOCK:avg_head}}。** {{BLOCK:avg_answer}}。度量是对冲后的卖方损益，以波动率点计（§1.2）。合并 {{nm.pool.n}} 只：按 mid 卖出 {{a1.pool.mid}} [{{a1.pool.mid.lo}}, {{a1.pool.mid.hi}}]（{{a1.pool.mid.w}}），按 bid 卖出 {{a1.pool.bid}} [{{a1.pool.bid.lo}}, {{a1.pool.bid.hi}}]（{{a1.pool.bid.w}}）。持仓组 {{nm.hold.n}} 只：mid {{a1.hold.mid}} [{{a1.hold.mid.lo}}, {{a1.hold.mid.hi}}]，bid {{a1.hold.bid}} [{{a1.hold.bid.lo}}, {{a1.hold.bid.hi}}]。mid 与 bid 之差（合并 {{a1.pool.hs}}、持仓组 {{a1.hold.hs}} 个波动率点）就是卖方在半价差上付出的。
2. **A1：{{BLOCK:a1_head}}。** 满足的都是虚值 [25,40%]、7–20 天（合并 {{hot.pool.mid}} [{{hot.pool.mid.lo}}, {{hot.pool.mid.hi}}]，持仓组 {{hot.hold.mid}} [{{hot.hold.mid.lo}}, {{hot.hold.mid.hi}}]，按 mid）；按 bid、按合约加权、换 v0.2 公式时判定不稳，也不在你的期限内，逐项见 §3.1。
3. **{{BLOCK:h_head}}。** H1–H5（§2.2、表 3.3）在合并组 mid 口径下，Holm 校正后 p 最小的是 {{h.hmin.id}}（{{h.hmin}}，复核后 {{h4.hb}}），都不低于 {{sp.holm}}。
   - 截面排序（表 3.4，不校正）：{{a2x.n}} 行中季度秩相关的 CI 不含 0 的有 {{a2x.nx}} 行，{{BLOCK:a2x_list}}；幅度都很小，在 {{a2x.min}} 到 {{a2x.max}} 之间。
   - 样本外打分（A3，表 3.5）：本股模型季度格内秩相关 {{a3.own.rho}} [{{a3.own.rho.lo}}, {{a3.own.rho.hi}}]。排序检验族 {{a3h.n}} 个检验中未校正 CI 在 0 之上的 {{a3h.pos}} 个，Holm 校正后 {{a3h.holm}} 个，本股模型合并组这一行为{{a3h.own}}。去掉用实际财报日的特征后是 {{a3.own.nola}} [{{a3.own.nola.lo}}, {{a3.own.nola.hi}}]，{{a3.own.nola.w}}，所以这点排序能力分不开前视（§1.3）。借用同业模型在没有本股历史的名字上（它实际要用的场合）{{a3.nohist.rho}} [{{a3.nohist.rho.lo}}, {{a3.nohist.rho.hi}}]，{{a3.nohist.rho.w}}。样本外 R² 本股模型 {{a3.own.r2}}、借用同业模型 {{a3.pooled.r2}}。
   - 择时规则（A6，表 3.6、表 3.7）：x = {{sp.xs}} 的 {{a6.n}} 条序列触发率在 {{a6.trmin}} 到 {{a6.trmax}} 之间，全部标“样本不足”；规则组只在 {{a6.years}} 年开过仓，因为模型截距只在这两年为正（本股模型 {{gate.own.int21}}、{{gate.own.int22}}）。这个条件是按年份开关的水平闸门，不是年内相对高低的信号。
4. **A4、A5：财报与期限。** 预先规定的财报配对（X 财报前开仓并跨财报，Y 财报后开仓）X − Y 年化 T1_bid {{a4.t1b}} [{{a4.t1b.lo}}, {{a4.t1b.hi}}]、年化 T3 {{a4.t3}} [{{a4.t3.lo}}, {{a4.t3.hi}}]，{{a4.nev}} 次财报，判定“{{a4.t1b.v}}”“{{a4.t3.v}}”。分档（探索）见 §0.0 第 2 条与表 3.9。期限（探索，只限 7–52 天）：年化 T1_bid 在 36–52 天为 {{a5.36–52.bid}}、21–35 天为 {{a5.21–35.bid}}、7–20 天为 {{a5.7–20.bid}}，三档中 CI 在 0 之下的有 {{a5.b.nneg}} 档：期限越长，卖方每年亏得越少，但都在亏。
5. **T3：{{BLOCK:t3_head}}。** 组层面 {{t3.n}} 格（三组 × 期限档 × 虚值档 × 跨或不跨财报）中，“CC 显著”（CI 在 0 之上）{{t3.cc}} 格、“LMT 显著”（CI 在 0 之下）{{t3.lmt}} 格，其余 {{t3.none}} 格没有可靠差别。Holm 校正后只剩 {{t3.holm}} 格：{{t3h.level}} 7–20 天、虚值 {{t3h.otm}}、{{t3h.earn}}财报，{{t3h}} [{{t3h.lo}}, {{t3h.hi}}]；它依赖薄名字 {{t3h.thin}}，去掉后 {{t3h.fe}} [{{t3h.fe.lo}}, {{t3h.fe.hi}}]，{{t3h.fe.w}}，也不在你的期限内。组层面 36–52 天档满足措辞条件（§2.3）的 {{t3.ok6.in}} 格，Holm 后都不成立（表 3.11）；{{BLOCK:t3_names_short}}。{{BLOCK:dir_read}}（表 3.12、表 1.1）。与 T 研究逐格对照，判定相同 {{t3v.same}} / {{t3v.n}} 格。
6. **现在（{{asof}} 收盘报价，示例，已过期）：{{BLOCK:now_head}}。** DTE 25–52 的可判合约 {{cur.n}} 张：卖 call {{cur.sell}}、挂限价单 {{cur.lmt}}、不操作 {{cur.none}}。原因在模型，不在报价：条件 (a) 要求预测 T1_bid > 0，而 2026 年拟合下 ŷ 在全部特征可能取值上的上界是本股模型 {{cur.box.own}}、借用同业模型 {{cur.box.pool}} 个波动率点。{{BLOCK:box}}。报价的 IV 只经 G4 进入 ŷ，最多让 ŷ 移动 {{cur.span.own}}（本股模型）或 {{cur.span.pool}}（借用同业模型）个波动率点；今天预测 T1_bid 最高的是 {{cur.predmax}}。
   - 价格路径检验（不依赖模型，把今天的报价放到本股历史价格窗口上做同样的对冲）：原始窗口 CI 下限 > 0 的 {{cur.path.pos}} / {{cur.path.n}} 张，把窗口波动调到当前波动预期后 {{cur.spath.pos}} / {{cur.spath.n}} 张。原始窗口的实现波动在 {{cur.lowvol}} 只名字上低于当前预期，所以总体上原始窗口的“正”主要来自历史波动较低；{{BLOCK:path_split}}。{{BLOCK:path_rule}}。
   - 容量：{{BLOCK:oi_read}}。
7. **什么会改变结论。**
   - 年度重估后，近期的真实候选中有合约通过条件 (a)。每年第一个交易日，截距、系数与 λ 全部重估。截距约等于训练样本 T1_mid（缩尾后，波动率点）的加权平均，权重按 vega、每个名字合计相同：2026 年本股模型截距 {{gate.own.int26}}、加权平均 {{gate.own.ybar26}}，借用同业模型 {{gate.pool.int26}}、{{gate.pool.ybar26}}。λ 在 {{sp.lam}} 点网格上用逐年留一交叉验证选定，而交叉验证误差在整个网格上几乎不变（2026 年最高与最低只差：本股模型 {{cv.own.spread}}、借用同业模型 {{cv.pool.spread}}；选中的 λ 分别为 {{gate.own.lam26}}、{{gate.pool.lam26}}），所以 λ 每年可能落在网格上很不同的位置；λ 越小，系数越大。因此特征盒上的 ŷ 上界（§0.1 第 6 条）可以只因系数变大而转正，训练样本的平均并没有上升；上界为正也只说明某个特征组合下 ŷ > 0，不说明有真实合约通过。重估后的判据是：用评分代码（`src/cc14/rich/current.py` 的条件 (a)；计算脚本 `src/cc14/rich/doc/refit_share.py`）对最近 {{oos.weeks}} 个周首戳、DTE 25–52、且不在该年训练集中的候选做样本外预测（训练集只收重估前已到期的合约；窗口里重估前已到期的候选会进训练集，`--fit-year` 会把它们去掉并印出张数），看有多少张预测 T1_bid > 0 且位于本股前 {{sp.top30}}（用借用同业模型的候选只看预测 T1_bid > 0，规则另要求价格路径检验）。{{BLOCK:refit_now}}下一次年度重估在 {{cur.next}}，重估后重读本文。
   - 某个 36–52 天档的组层面 T3 格在 Holm 校正后 CI 仍在 0 之上，去掉薄名字后不变。
   - 用时点一致的财报日期重算 H1、H2、H4 后成立。前视通常会让它们更容易成立，现在带着前视仍不成立，所以可能性不大；这个方向是先验判断，没有经过重算检验（§1.3）。
   - 没有期权历史的名字（{{nm.nohist}}）积累出自己的期权历史。

### 0.2 已有证据并列

{{TABLE:t_prior}}

本研究改用对冲后的度量，结论与已有证据方向一致：期权平均不“贵”，事前信号不能择时，卖 call 与在 K 挂限价单在到期时点大多没有可靠差别。

### 0.3 需要你决定的事

1. **默认执行方式。** 研究建议：没有“卖 call”判断时，一律照交易系统在 K 挂限价单（三选一中的“不操作”）。理由按重要性：
   - ① 你要的是在 K 减仓。36–52 天里限价单成交 {{fill.lmt}}、call 被行权 {{fill.cc}}；限价单本会成交的情形里，卖 call 约有 {{fill.gap}} 没有减掉仓。
   - ② 按能成交的 bid 卖出，平均低于对冲成本（§0.1 第 1 条）。
   - ③ {{BLOCK:reason3}}。
2. **是否放行 36–52 天档里满足措辞条件（§2.3）的 {{t3.ok6.in}} 格。** 它们是：{{t3in0.level}}、虚值 {{t3in0.otm}}、{{t3in0.earn}}财报，{{t3in0}} [{{t3in0.lo}}, {{t3in0.hi}}]；{{t3in1.level}}、虚值 {{t3in1.otm}}、{{t3in1.earn}}财报，{{t3in1}} [{{t3in1.lo}}, {{t3in1.hi}}]。Holm 校正后分别“{{t3in0.holm}}”“{{t3in1.holm}}”；条件 (a) 在 2026 年拟合下也不会成立。放行等于放弃条件 (a)，须你书面决定。研究建议：不放行。
3. **超出期权历史的合约。** 当前期限（{{sp.tenor}}）的标准月度合约大多是 {{sp.long}} 天，而历史候选只有 {{sp.dte52}}，所以 53–70 天的合约不打分、不下判断。选项：(a) 卖 call 时把期限限定在 25–52 天；(b) 接受这些合约“不下判断”，照交易系统挂限价单。
4. **重估由谁、何时做。** {{BLOCK:tool_use}}。
5. **执行口径。** 覆盖张数与容量按 13F 股数算；执行时须用执行账户的实时持仓。13F 申报主体是否就是执行账户，仍待确认（`CLAUDE.md` 待确认事项第 1 条）。
{{BLOCK:path_decide}}

## 1. 问题与度量

### 1.1 三选一

卖 call 须同时满足：(a) 预测 T1_bid > 0，且位于本股前 {{sp.top30}}（没有本股期权历史的名字：借用同业模型的预测 T1_bid > 0，且价格路径检验的 CI 下限 > 0）；(b) 所在 T3 格不是“LMT 显著”；(c) 按 {{sp.cap20}} 覆盖所需张数不超过该合约持仓量的 {{sp.cap}}。满足 (a) 而不满足 (b) 的，输出“挂限价单”并写理由代码；其余一律“不操作”，也就是照交易系统在 K 挂限价单。

### 1.2 度量

- **T1 对冲后卖方损益。** t 日以价格 p 卖出一份 call，此后每个交易日收盘按 BS delta 持股对冲，现金按无风险利率计息，到期付 (S_e − K)^+，扣期权费用 {{sp.fee}}/股；不计买卖股票对冲的成本。对冲消去一阶方向暴露（二阶的实现波动仍在），剩下的是“卖出价”与“实际波动下的成本”之差，这正是“贵不贵”。T1 是定价的尺子，不是你的损益：你不做 delta 对冲，你的决策量是 T3。B-1 按相对持有的总回报评判，被股价漂移主导，就是因为没有对冲。
- **T1 是卖出实现方差。** {{BLOCK:tercile}}（表 1.1，按开仓到到期的股价收益把合约三等分）。
- **为什么按 vega 归一。** 同一张 call 的美元损益随股价水平、虚值程度和期限而变，不能跨名字、跨行权价比较。把损益除以“每个波动率点、每元股价”的 vega，单位就成了波动率点：正值表示卖出价高于实际波动下的成本。汇总时先在名字内求和再相除（格内之和的比值），再对名字等权。v0.3 的修改：v0.2 按美元 vega 加权，股价涨了 {{sp.mu20}} 倍的名字（如 MU）会把权重几乎全部放在最近两年；v0.2 的公式只作敏感性。
- **单位换算。** 以 36–52 天近平值 call（合并）为例：每个波动率点约等于股价的 {{v.pt}}；按 bid 卖出平均 {{v.bid}} 个波动率点，约合每次亏股价的 {{v.t1s}}（对冲后）；同期 bid 权利金约为股价的 {{v.prem}}。
- **mid 与 bid。** “哪里最贵”看 T1_mid（纯定价，与价差无关）；“值不值得卖”看 T1_bid（按能成交的价格）。
- **T2 IV 对实现波动。** 只作直观读法，不进入任何判断。
- **T3 卖 call 对在 K 挂限价单。** 这是你真实的替代方案：你本来就要在 K 减仓，问题不是“卖不卖”，而是“用 call 还是用限价单在 K 卖”。卖 call：t 日按 bid 卖出，到期收盘不低于 K 就按 K 卖出股票。限价单：从 t+1 到到期挂 GTC 限价 K，第一个最高价不低于 K 的交易日成交，成交价取 K 与开盘价中较高的。T3 = 两者到期财富之差 ÷ S_t，为正表示卖 call 更好。T3 含股价方向暴露，与 T 研究同口径。
- **T4 权利金收益率** b/S_t × 365/DTE。T4 不是收益：卖 call 的代价在 T3 里（触及 K 后回落时，限价单已经成交，而 call 没有被行权）。本文凡写 T4，都与 T3 同时出现。

{{TABLE:t_ter}}

### 1.3 前视（已知局限）及其方向

G3、G4、G1_ex 与 G7 事件波动比用的是实际财报公布日，这是 t 日拿不到的信息。受影响的候选：H1 {{la.h1}}、H2 {{la.h2}}、H4 {{la.h4}}。方向：前视让信号多含事后信息，通常会让“找到信号”更容易（规格 v0.3 的判断，是先验，本研究没有检验）。因此：

- 这三个假设在带前视的信号下仍全部不成立。在通常的方向下，“不成立”是保守的。
- 本股模型的正秩相关去掉这些特征后 CI 含 0，不能当作排序证据。
- {{BLOCK:la_example}}。
- 当期的 ŷ 上界（§0.1 第 6 条）：原模型在 2026 年是本股模型 {{cur.box.own}}、借用同业模型 {{cur.box.pool}}。去掉这些特征、按同样规则重估后，2026 年的上界是本股模型 {{box.own.nola}}、借用同业模型 {{box.pool.nola}}，{{BLOCK:box_nola}}。

## 2. 数据与方法

### 2.1 样本

- 名字：持仓组 {{nm.hold}}；只列出 {{nm.list}}；对照组 {{nm.ctrl}}（共 {{nm.ctrl.n}} 只）。合并统计 {{nm.pool.n}} 只，不含只列出的 MRVL。{{nm.nohist}} 没有期权历史链，不在研究样本中，当期只能借用同业模型。
- 链：DoltHub 历史链文件 {{pn.files}} 个，平价质检合格 {{pn.qual}} 个；主分析用每个 ISO 周的首个链文件日，共 {{pn.dec}} 个决策日。
- 候选：call，{{sp.dte52}}，虚值不超过 {{sp.otm40}}，{{sp.bid005}}，价差不超过 mid 的 {{sp.spr50}}。已实现候选（合并）{{pn.rows}} 张、{{a1.pool.ne}} 个不同（名字, 到期）、{{pn.q}} 个季度；A4 用全部合格链文件日，共 {{pn.alld}} 张。
- 持仓组的候选 {{pn.top4}} 来自 MU、INTC、WDC、LITE；FORM、ENTG 的不同（名字, 到期）少于 {{sp.ne60}} 时只列数字，不下结论。

### 2.2 分档与信号

- 分档：虚值 [0,5%)、[5,10%)、[10,15%)、[15,25%)、[25,40%]；期限 7–20、21–35、36–52 天；时期 P1（起点到 2022 年）、P2（2023–24）、P3（2025–26）。
- 名字内分位：参照集是该名字过去 {{sp.pct730}} 天的全部合格链文件日，至少 {{sp.pct120}} 个观测且跨度不少于 {{sp.pct365}} 天，否则记空，不回填。
- 预先规定的假设 H1–H5 见表 3.3 第二列；其余信号为探索（表 3.4）。

### 2.3 检验

- CI：按日历季度整块自助 {{sp.boot}} 次；季度块少于 {{sp.blk8}} 个不报 CI。
- A1“贵”：合并组、持仓组各一族 {{sp.15}} 格，Holm 校正后单侧 p < {{sp.holm}}，且三段中至少两段为正；bid 口径按同一规则，写“bid 口径为正”。自助 p 靠近阈值时以 {{bhigh}} 次自助重算（表中“复核后”）。
- A2：H1–H5 一族，同样 Holm；另要求 Q1、Q5 各有不少于 {{sp.ne30}} 个不同（名字, 到期）的时期全部同号，且对照组同号。
- A4 配对：X 在财报前第 {{sp.x2}} 个交易日开仓、DTE {{sp.pair_dte}}、跨财报；Y 在财报后第 {{sp.y2}} 个交易日开仓、不跨；两边虚值档相同，以财报为单位配对。
- T3：“LMT 显著”= CI 上限 < 0，“CC 显著”= CI 下限 > 0（未校正）。**措辞条件（规格 §6）**：要写“卖 call 比挂单更划算”，须 CI 在 0 之上、三段中至少两段为正、持仓组同格为正；本文说“满足措辞条件”即指这三条。组层面各格为一族、名字层面各格另为一族，族内各做 Holm（名字层面只作探索）。

### 2.4 样本外设计（A3、A6）

- 打分年 {{a3.years.min}} 到 {{a3.years.max}}，每年第一个交易日重估，训练行只取此前已到期的合约；岭回归的 λ 在 {{sp.lam}} 点网格上用逐年留一交叉验证选定。
- 两个模型都是一个岭回归，用全部名字合并训练，截距对所有名字相同。“本股模型”的特征取名字内分位，只用于有本股期权历史的名字（至少 {{sp.own52}} 个不同周有候选等条件）；名称里的“本股”指它要求本股有期权历史、特征按本股历史取分位，不是每只股票单独拟合。“借用同业模型”只用与尺度无关的原值特征，用于没有本股历史的名字。所以截距门槛（§0.1 第 7 条）说的是全部训练名字的平均水平，不是某一只股票的历史。
- A6：每个周首戳按 x = {{sp.xs}} 各选一张（期限最接近 {{sp.a6dte}} 天，K 与目标的距离不超过 {{sp.a6tol}}）。规则组只在预测 T1_bid > 0 且位于本股此前至少 {{sp.hist26}} 个预测的前 {{sp.top30}} 时卖，无条件组每次都卖，两组用同一选约。触发率低于 {{sp.trig10}} 或规则组开仓少于 {{sp.trig30}} 笔的标“样本不足”。

### 2.5 与规格的偏离

- 规格 v0.3 的修订：{{sp.v03}}；已知局限见 §1.3。
- 各阶段的实现偏离逐条写在运行清单里：面板 {{dev.panel}} 条（`research/cc14/rich/panel/run_manifest_panel.json`），研究 {{dev.study}} 条（`research/cc14/rich/study/run_manifest_study.json`），模型 {{dev.model}} 条（`research/cc14/rich/model/run_manifest_model.json`），当期 {{dev.cur}} 条（`research/cc14/rich/current/run_manifest_current.json`）。影响读法的几条：预测 T1_bid 不再重复扣期权费用；T3 与 A4 的“跨财报”含时点一致三态中的“不确定”；A1 敏感性的名字门槛取格内不少于 {{st.rn10}} 个不同到期；价格路径检验的同业池窗口按当前波动预期标准化。

## 3. 结果

### 3.1 A1 无条件：贵不贵，哪里最贵

{{TABLE:t_a1_pool}}

{{TABLE:t_a1_hold}}

读法：mid 列回答“哪里最贵”，bid 列回答“值不值得卖”。“复核后”的 Holm p 在触发复核时是 {{bhigh}} 次自助的重算值，其余是 {{nboot}} 次的值。规格要求把 v0.2 公式（按美元 vega 加权）作为敏感性报告：A1 在该公式下满足同一判定的格，合并组 mid {{a1f.pool.v2pass}} 格、bid {{a1f.pool.v2bidpass}} 格，持仓组 mid {{a1f.hold.v2pass}} 格、bid {{a1f.hold.v2bidpass}} 格；满足的格都在 [25,40%]×7–20。

按 mid 满足 A1“贵”判定的只有 [25,40%]×7–20 这一格。它靠不住，理由如下：

- 按能成交的 bid，合并组这一格在主口径（v0.3 公式）下判定为“{{hot.pool.bid.v}}”（复核后 Holm p {{hot.pool.bid.hb}}，区间 {{hot.pool.bid.hblo}} 到 {{hot.pool.bid.hbhi}}），{{BLOCK:bid_formula}}；持仓组为“{{hot.hold.bid.v}}”。bid 口径为正的格：主口径下合并组 {{a1f.pool.bidpass}} 格、持仓组 {{a1f.hold.bidpass}} 格；v0.2 公式下合并组 {{a1f.pool.v2bidpass}} 格、持仓组 {{a1f.hold.v2bidpass}} 格。
- 判定依赖名字等权。改为按合约加权，合并组 {{hot.pool.cw}} [{{hot.pool.cw.lo}}, {{hot.pool.cw.hi}}]（满足判定：{{hot.pool.cw.pass}}）；该格的 {{hot.pool.names}} 只名字中，只有 {{hot.pool.rn.n}} 只有不少于 {{st.rn10}} 个不同到期，只用这些名字时 {{hot.pool.rn}} [{{hot.pool.rn.lo}}, {{hot.pool.rn.hi}}]（满足判定：{{hot.pool.rn.pass}}）。
- {{BLOCK:v2_bullet}}。
- 权利金很薄，替代方案也不差：合并组这一格平均 bid 权利金只有股价的 {{hot.pool.prem}}；同格 T3（卖 call 减在 K 挂限价单）{{hot.pool.t3}} [{{hot.pool.t3.lo}}, {{hot.pool.t3.hi}}]，{{hot.pool.t3.w}}。
- 期限 7–20 天，不在你的期限（{{sp.tenor}}）内。其他虚值档的格，合并组 mid 点估计最高只有 {{hot.pool.maxmid}}。{{BLOCK:near}}。

### 3.2 A2 单信号分组

{{TABLE:t_a2}}

{{TABLE:t_a2x}}

读法：表 3.4 不校正、不下结论。H1–H5 行是规格 A2 要求的与时期无关的稳健性版本，其余行是探索信号。它与表 3.3 的差别是：表 3.3 比较两端的五分之一，表 3.4 看整个截面的排序。截面秩相关的 CI 不含 0 而两端差不显著，说明信号只带很弱的排序信息；样本外打分（表 3.5）也没有把它变成可用的预测，所以不足以择时。

### 3.3 A3 样本外打分与 A6 择时规则

{{TABLE:t_a3}}

{{TABLE:t_gate}}

{{TABLE:t_a6}}

读法（表 3.5）：“Holm”一列是排序检验族（有 CI 的 mid 行）的 Holm 校正，原文取自 `research/cc14/rich/model/MODEL.md`；区间是 Holm p 的蒙特卡罗区间，整体低于阈值才算通过，跨过阈值记“近阈值”。借用同业模型的持仓组行未校正时 {{a3.pooled.hold.rho.w}}，Holm 后为{{a3h.pool.hold}}；持仓组里没有本股历史的只有 {{a3.nohist.hold.names}} 只、{{a3.nohist.hold.rows}} 张，季度块不足，没有 CI。借用同业模型实际要用的场合是没有本股历史的名字，那里合并 {{a3.nohist.rho}} [{{a3.nohist.rho.lo}}, {{a3.nohist.rho.hi}}]，{{a3.nohist.rho.w}}。去掉前视特征重估的两行是事后改设定的变体，只作探索。

读法（表 3.6、表 3.7）：本股模型从 2023 年起 λ 取到或接近网格上限，预测几乎只剩截距；截距为负，所以“预测 T1_bid > 0”在这些年份一张都没有，规则组也就不开仓。A6 的差值没有 CI（季度块不足），只列数字，不下结论。

### 3.4 A4 财报择时

{{TABLE:t_a4}}

读法：预先规定的判定只看合并组（时点一致版），实际日版作敏感性，持仓组与对照组为探索。

{{TABLE:t_a4b}}

读法（探索，不校正）：档名是开仓日距下一次（或上一次）财报的交易日数。{{BLOCK:box_earn}}。这回答“哪个时点相对偏高”，不改变“按 bid 平均不为正”的结论。

### 3.5 A5 期限

{{TABLE:t_a5}}

结论只限 7–52 天：{{sp.5360}} 天没有期权历史。

### 3.6 T3 决策矩阵

{{TABLE:t_t3}}

{{BLOCK:t3_names}}

{{TABLE:t_t3o}}

读法（表 3.12，探索）：{{BLOCK:dir_read}}（表 1.1）。

读法（表 3.11）：“薄名字”是格内有候选、但全期不同（名字, 到期）少于 {{sp.ne60}} 或格内不同到期少于 {{st.rn10}} 的名字；“依赖薄名字”指去掉它们后 CI 的方向结论改变。完整矩阵见 `research/cc14/rich/model/t3_matrix.csv`，§4 查格用 `research/cc14/rich/model/t3_lookup.csv`。

## 4. 当期（2026-09-25 收盘报价，示例，已过期）

**示例，已过期。** 有效期：{{valid}}。之后请用 `src/cc14/rich/score_quotes.py` 对 IB 上抄下的报价重新评分（§5）。

{{TABLE:t_now}}

“cc14 分层”按 13F 持仓对基金的利害分 A、B、C 层，定义见 `research/STRATEGY_CC14.md` §4.1；本研究不用分层做判断，只列出供参考。

- 十四只共 {{cur.all}} 张合约：可判 {{cur.n}} 张；53–70 天 {{cur.long}} 张，超出期权历史，不打分；只列不判 {{cur.list}} 张（bid 太低或价差太大）。
- 模型：本股模型 {{cur.own.n}} 张（{{cur.own.names}}），借用同业模型 {{cur.pool.n}} 张（{{cur.pool.names}}）。
- 条件 (a) 在 2026 年拟合下不会成立（§0.1 第 6 条），所以 (b)(c) 不改变判断：所在 T3 格“LMT 显著”的 {{cur.blmt}} 张、容量够的 {{cur.cap}} 张，判断同样是“不操作”。INTC 的 {{cur.intc.n}} 张都带理由代码 X_INTC（T 研究：INTC 上限价单占优）。
- 容量：{{BLOCK:oi_read}}。
- {{cur.short}} 上市不足一年，G8、G9 置空，价格路径检验只用同业池。
- “最接近盈亏平衡的预测 T1_bid”：把报价 IV 调到任何水平时，该名字各合约的预测 T1_bid 能达到的最大值，括号里是对应合约。
- DoltHub 链缺、Cboe 链有的合约按 Cboe 链补入 {{cur.fill}} 张，报价与信号由 Cboe 链计算。
- 逐合约的盈亏平衡 IV 表是 `research/cc14/rich/current/breakeven_iv_<T>.csv`，三选一判断与理由代码是 `research/cc14/rich/current/decisions.csv`，理由代码的含义见 `research/cc14/rich/current/CURRENT.md` §5。

## 5. 每日用法（手工评分，须先更新本地价格文件）

**先看这一句：{{BLOCK:tool_use}}。**

1. 先把本地价格文件 `data/cc14/prices_daily.csv` 更新到抄录时刻之前的最后一个收盘，否则每一行都以 {{sq.stale}} 拒绝评分。这个文件现在止于 {{px.last}}，所以下一个交易日收盘之后抄录的报价全部会被拒绝。更新价格要用数据源，须先经法务确认，目前没有确认。
2. 在 IB 上抄下报价，存成 CSV，表头逐字写 `ticker,expiry,strike,bid,ask,iv,oi,time,underlying`（可另加 note 列；示例 `research/cc14/rich/current/quotes_example.csv`）。expiry 写 YYYY-MM-DD；IV 可写小数或百分数（{{sq.ivfmt}}）；time 须带完整日期，不带时区时按美东时间解释。
3. 只有 DTE 25–52 的合约下判断；53–70 天只给参考数字，判断栏写“超出期权回测期限”。
4. 在项目根目录运行 `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/score_quotes.py 报价.csv`。结果另存为输入文件名加 `_scored.csv`，并写同名运行清单。
5. 读屏幕输出：表头写明打分年两个模型的 ŷ 上界，两个上界都不高于 0 时，任何报价的结果都只会是“不操作”；反过来，上界高于 0 不等于有合约会通过（§0.1 第 7 条）。每张合约先看“判断”一行；再看“理由”一行末尾括号里的理由代码（含义见 `research/cc14/rich/current/CURRENT.md` §5）；其余各行（模型预测、价格路径、T4 与 T3 格）只作参考，不改变判断。
6. 看到“不操作”，就照交易系统在 K 挂限价单。{{BLOCK:path_guide}}。

拒绝规则：

- 整个文件拒绝（退出码 {{sq.exit}}）：零字节、只有表头、缺少必需列。
- 逐行拒绝评分：抄录时间不在美东交易时段（{{sq.time}}）；标的价与最近收盘偏离超过 {{sq.spot}}；bid 为 0 或留空；持仓量为负；IV 不在 {{sq.ivr}} 之间；IV 与由 mid 反解的 IV 相差超过 {{sq.ivm}} 个波动率点；DTE 不在 {{sq.dte}} 天；K/S − 1 不在 {{sq.otm}} 之间；本地价格文件没有抄录时刻之前的最后一个收盘（快照已过期）。
- 示例 `research/cc14/rich/current/quotes_example_scored.csv`：{{qx.n}} 行中已评分 {{qx.scored}} 行，其中“不操作” {{qx.none}} 行、“超出期权回测期限” {{qx.long}} 行（都是 {{qx.long.exp}} 到期、DTE {{qx.long.dte}}）、“不适用备兑” {{qx.nopos}} 行（{{qx.nopos.tk}}，无持仓）；拒绝 {{qx.refused}} 行（{{qx.codes}}）。

日层信号（IV 水平与分位、财报事件比等）取自 {{asof}} 的快照；脚本不抓取任何数据。

## 6. 局限与未决事项

1. **前视。** G3、G4、G1_ex、G7 事件波动比用实际财报公布日（§1.3）。方向通常偏向“找到信号”，这是先验判断；去掉特征重估分不开前视与正当信息，回答不了方向。要检验，须用面板里已有的时点一致财报字段重算 G1_ex、G4 与 G7 事件波动比。信号都不成立，所以在通常的方向下结论不受影响；本股模型的排序能力则因此无法确认。
2. **持仓组集中。** 持仓组候选的 {{pn.top4}} 来自 MU、INTC、WDC、LITE；FORM、ENTG 历史短，T3 组层面唯一通过 Holm 的格正是靠它们；名字层面持仓组在 21–35 与 36–52 天档通过 Holm 的 {{t3nh.n}} 格中，{{t3nh.short}} 格是 {{t3nh.short.names}}（表 3.11 下）。
3. **没有期权历史的名字。** {{nm.nohist}} 只能借用同业模型。借用同业模型在研究样本里没有本股历史的名字上，秩相关 {{a3.nohist.rho}} [{{a3.nohist.rho.lo}}, {{a3.nohist.rho.hi}}]，{{a3.nohist.rho.w}}；其中对照组 {{a3.nohist.ctrl.rho}} [{{a3.nohist.ctrl.rho.lo}}, {{a3.nohist.ctrl.rho.hi}}]，{{a3.nohist.ctrl.rho.w}}（未校正，表 3.5）。它不能给这些名字排序。
4. **期限。** 53–70 天没有历史，无法评价；你的期限（{{sp.tenor}}）中较长的一端因此不在研究范围内。
5. **T3 的时点。** T3 在到期时点比较，含股价方向暴露；到期之后谁赢，取决于减仓判断本身对不对（T 研究 §0 第 4 条），本研究不回答。
6. **价格路径检验。** 它复用历史价格窗口，没有做过样本外检验；与模型不一致时，规则按模型执行（§0.1 第 6 条）。
7. **容量与持仓量。** 容量只用 {{asof}} 一天的快照持仓量，按 13F 股数计算；持仓量每天在变，放行前须用 IB 上的当日持仓量与执行账户股数重算。
8. **快照与数据。** 当期结果只对 {{asof}} 收盘有效。手工评分依赖本地价格文件与快照信号：价格文件不更新，脚本就拒绝评分；更新要用数据源，须先经法务确认。
9. **执行口径。** 覆盖张数与容量按 13F 股数计算；13F 申报主体是否是执行账户，仍待确认。
10. **签字。** 本文没有经过基金经理、风控、合规签字。

## 7. 文件与复算命令

- 规格：`research/cc14/rich/SPEC.md`；评审：`research/cc14/rich/review/SPEC_REVIEW_v0.1.md`。
- 阶段报告：`research/cc14/rich/panel/PANEL.md`、`research/cc14/rich/study/STUDY.md`、`research/cc14/rich/model/MODEL.md`、`research/cc14/rich/current/CURRENT.md`。
- 阶段代码：`src/cc14/rich/panel.py`、`src/cc14/rich/study.py`、`src/cc14/rich/model.py`、`src/cc14/rich/rule.py`、`src/cc14/rich/current.py`、`src/cc14/rich/score_quotes.py`。
- 本文：模板 `src/cc14/rich/doc/template.md`，生成脚本 `src/cc14/rich/doc/build_doc.py`，数字登记 `research/cc14/rich/doc_numbers.md`，核对脚本 `src/cc14/rich/verify_rich_doc.py`，核对结果 `research/cc14/V_status_verify_rich_doc.json`，测试 `src/cc14/rich/doc/tests/test_build_doc.py`。
- 重新生成与核对（项目根目录）：
  - `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/doc/build_doc.py`
  - `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/verify_rich_doc.py`
  - `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/rich/doc/tests/test_build_doc.py`
- 各阶段主分析脚本不在项目目录原地重跑（会改写本文引用的输出），复算在项目副本里做，方法见 `README.md`。
