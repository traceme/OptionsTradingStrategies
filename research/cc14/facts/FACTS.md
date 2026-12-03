# cc14 执行事实与下单前闸门（十四只）

生成：`src/cc14/facts/build_facts.py`（2026-09-28T23:08:17+00:00）。外部原文由 `src/cc14/facts/fetch_sources.py` 取回，存档在 `data/cc14/raw/web/`，清单 `data/cc14/raw/web/_manifest.json`。
对应规格：`research/cc14/MODEL_SPEC.md` v0.3 §9.0（闸门）、§11.7（下单规程）、§16 第 2 条（已有结论并列）与第 4.5–4.7 条（跨财报、事件日历、历史证据）。
本文件只整理事实与已有证据，不判断该不该卖，不做任何数量调整。

标注：【事实】来自存档原文或数据文件；【转引】原样摘自已有研究；【推论】由事实推出，须人复核。出处写 `文件:行号`（CSV 行号含表头）或 URL + 存档路径。

## 0. 要点

1. 【事实】闸门（`gates.csv` 按 gate × status 计数）：14/14 只至少有一条闸门卡住执行。G1（执行账户实时股数 ≥ 100 × 张数）：fail 1 只（MXL），pending 13 只（除 MXL）；G2（CBRS：合规书面确认基金股份不受 424B4 锁定协议约束）：pending 1 只（CBRS），not_applicable 13 只（除 CBRS）；G3（HBM：股份记在 NYSE 线（美元），且 IB 把卖出的 call 识别为备兑）：pending 1 只（HBM），not_applicable 13 只（除 HBM）；G4（MXL：13F 无持仓，除非用户告知执行账户持有）：fail 1 只（MXL），not_applicable 13 只（除 MXL）；G5（下单所用报价来自 IB 界面，不用未经法务确认的抓取数据）：pending 14 只（全部）。fail 的依据：MXL G1——13F（2026-06-30）无 MaxLinear 持仓；MXL G4——13F（2026-06-30）无 MaxLinear 持仓；用户未告知执行账户持有。按 §9.0，结论一律写"不可执行（闸门未过）"，模型数字照常输出。
2. 【事实】最小变动价位：Cboe 2026-09-28 的 Penny Tick Type 清单里，7 只属于 Penny Interval Program（BE、TEM、WDC、MRVL、MU、INTC、NBIS），3 美元以下 0.01、以上 0.05；其余 7 只（AXTI、FORM、ENTG、MXL、HBM、LITE、CBRS）为 0.05 / 0.10（分界同为 3 美元）。09-25 链报价逐只核对：14/14 一致。
3. 【转引】已有研究（出处见 §3）：默认不卖 call；减仓用 GTD、LOC 或算法卖出；建议不保留备兑 call 替代；INTC 一律用股票订单（限价单 6/6 占优）；跨财报时五只（NVDA GOOGL MU INTC LITE）等权 call − 限价单 −0.05% 到 −0.55%，6/6 为负；INTC 未通过 B-2；期权定价线在全部可检验名字上关闭，不启动纸面交易；09-25 报价下默认口径 0 张通过；按用户规则现在四只都不卖。不在已研究十只之内的 8 只中，MRVL（MRVL 列入 B-2 预注册同业，但 DoltHub IV 历史仅 2026-07-01 起 60 个观测，按预注册记为无数据、不替换） 在已有研究里出现过，其余 7 只（BE、TEM、AXTI、FORM、WDC、ENTG、MXL）no prior research。
4. 【事实】非财报跳空风险（`event_risks.csv`，不含指数、卖空量与上市线；按 status 与 key_date 归类）：待决（status = pending）8 条——TEM：Tempus 收购 Personalis（无确定日期）；AXTI：Tongmei 撤回上交所科创板 IPO，改为申请港交所上市（关键日期 2026-07-08）；WDC：赎回全部 2028 年可转债，赎回日 2026-11-16（关键日期 2026-11-16）；MXL：Silicon Motion 在新加坡国际仲裁中心就终止合并索赔（无确定日期） 与 Silicon Motion 股东集团诉讼：一审驳回（无确定日期）；HBM：Copper World 项目投资决策（关键日期 2026 年底）；CBRS：锁定期内提前解禁：09-30、10-14、10-28 各约 1,940 万股（关键日期 2026-09-30、2026-10-14、2026-10-28） 与 锁定期结束：招股书日期后 180 天，或 Q3 财报后第 2 个交易日，取较早者（关键日期 2026-11-10）。进行中且关键日期在 2026-09-25 之后 2 条——TEM：2026-05 发行 4.6 亿美元 0% 可转债（关键日期 2026-09-30）；INTC：增发的公司锁定期：90 天或 2026-09-26 季度财报公布，取较早者（关键日期 2026-10-22）。另有进行中、无 2026-09-25 之后关键日期的 10 条（AXTI（出口管制）；FORM（出口管制）；ENTG（出口管制）；MRVL（出口管制、融资/稀释）；MU（出口管制）；INTC（政府持股）；LITE（出口管制）；CBRS（客户集中、出口管制）），时点不可预知，见 §4 表。
5. 【事实】IB 执行（`ib_execution.csv` 14 条）：状态不是"支持"或"事实"的 7 条——Adaptive 算法（期权）／Client Portal：矛盾（须在账户里实测）；开盘限价单 LOO（股票）／IBKR Desktop / IBKR Mobile：矛盾或不支持（须实测）；开盘限价单 LOO（股票）／Nasdaq 上市：TEM、AXTI、FORM、WDC、ENTG、MRVL、MXL、MU、INTC、NBIS、LITE、CBRS：规则（IB 页面，仅 Nasdaq）；开盘限价单 LOO（股票）／NYSE 上市：BE、HBM：未核实（IB 页面未写 NYSE）；GTD 时效（股票/期权）／TWS / IBKR Desktop：仅 TWS/Desktop；被指派通知／全部：未核实（须向 IB 确认）；被指派通知／Client Portal：部分（无 TWS 时 FYI 不可配置）。其余 7 条为支持或事实。发现原文与对规程的含义见 §5。

## 1. 闸门 G1–G5（§9.0）

明细在 `gates.csv`，是长表：每只 × 每条闸门一行（14 只 × 5 条 = 70 行），列为 ticker、gate、gate_desc、status、evidence、source、confirm_by、date_checked、blocks_execution、note。状态：pass 已过；fail 未过；pending 待确认；not_applicable 该闸门不适用于该名字。规格 §9.0 的宽表布局（每只一行：名字、G1–G5、证据、确认人、日期）由筛选阶段从本长表透视生成，写在 `research/cc14/screen/gates.csv`；本任务不生成宽表。下表是本长表按状态的透视。

| 名字 | 13F 股数 | 20% 覆盖张数（13F） | G1 | G2 | G3 | G4 | G5 | 卡住执行的闸门 |
|---|---|---|---|---|---|---|---|---|
| BE | 2,800 | 5 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| TEM | 26,781 | 53 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| AXTI | 7,364 | 14 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| FORM | 3,805 | 7 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| WDC | 8,303 | 16 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| ENTG | 5,548 | 11 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| MRVL | 44,521 | 89 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| MXL | 0 | 0 | fail | not_applicable | not_applicable | fail | pending | G1、G4、G5 |
| MU | 42,749 | 85 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| HBM | 131,167 | 262 | pending | not_applicable | pending | not_applicable | pending | G1、G3、G5 |
| INTC | 1,360,958 | 2,721 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| NBIS | 170,681 | 341 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| LITE | 17,398 | 34 | pending | not_applicable | not_applicable | not_applicable | pending | G1、G5 |
| CBRS | 21,196 | 42 | pending | pending | not_applicable | not_applicable | pending | G1、G2、G5 |

- 【事实】MXL G4（fail）：13F（2026-06-30）无 MaxLinear 持仓；用户未告知执行账户持有。确认人：用户。只给每 100 股口径作参考
- 【事实】HBM G3（pending）：Hudbay 在 TSX 与 NYSE 两地上市，代码均为 HBM（6-K 附件 99.1，2026-06-24："Toronto, Ontario, June 24, 2026 - Hudbay Minerals Inc. ("Hudbay" or the "Company") (TSX, NYSE: HBM)…"）；13F 按 CUSIP 443628102 申报，不区分上市线；IB 是否把卖出的美国 HBM call 识别为由该持仓覆盖，本任务无法核实。确认人：交易台向 IB 确认（持仓所在交易所/币种；备兑识别与保证金）。若股份在 TSX 线（加元），美国期权不能视为备兑，须按裸卖处理，不可执行
- 【事实】CBRS G2（pending）：锁定协议禁止锁定人卖出期权（"sell any option or contract to purchase"），例外 (vii)：本次发行中或发行后公开市场买入的股份不受限（research/cc_overvalued/facts_cbrs_lockup_check.csv：一致；是否适用于本基金待合规确认）；13F 只显示 06-30 持有 21,196 股，03-31 季末尚未上市，用 13F 前后对比分不出股份来源（research/cc_overvalued/FACTS.md:549、:550）；IPO 配售或二级市场买入的股份不受锁定、上市前股份锁定期内不能卖 call，须合规按来源确认（research/cc_overvalued/FACTS.md:551）；锁定期结束：招股书日期 2026-05-13 + 180 天 = 2026-11-09（含第 180 天），2026-11-10 起可卖；Q3 财报后第 2 个交易日若更早则提前（基本一致，需合规确认）。确认人：合规（书面）。确认前不可执行；锁定期结束（推算 11-09 为最后一天、11-10 起，或 Q3 财报后第 2 个交易日较早者）后本闸门只剩 Rule 144 等一般核查，日期仍须合规确认
- G5：pending 14 只（全部）。【事实】规格 G5 要求下单所用报价来自 IB 界面（`research/cc14/MODEL_SPEC.md:196`）。下单时直接取自 IB 实时报价的是：标的现价 S、所卖合约的 bid/ask/mid（改价起点与下限）、所买回合约的 ask。p_floor 与 B_max 不来自任何报价快照：底价 p_floor = p_min(S) 由模型参数 σ_P、J、μ_base（入场决策日的值）与 r、f、c_R1 算出，预先按 S' = S × 0.94…1.06 列表（`:149`），下单时按 IB 实时 S 查表并向上取整到最小变动价位（`:151`）；买回上限 B_max = C(μ_base | S, τ)·e^(−rτ) − f − h 用入场冻结的 σ_P、J、μ_base、r（`:218`、`:221`），执行人只拿 IB 上的标的现价和合约 ask 去对表（`:222`）；实时 S 超出底价表 ±6% 当天不下单（`:236`）。09-25 收盘的期权链快照（部分为 Cboe 公开延迟数据）只用于研究阶段的筛选与选约（bid ≥ 0.05、价差、OI、容量过滤与 E[X] 计算，`:57`、`:200`），不进入 p_floor、B_max，也不作下单报价。【推论】§11.2 回差 h 中的"入场价差"规格未写来源，按 G5 应取入场下单时 IB 报价的价差。确认人：交易台（每张订单记录所用报价来源）。只能在下单时逐单确认，故研究阶段一律 pending；数据源法务确认不是本闸门的条件，只决定能否做 §11.8 的每日重算（research/cc14/MODEL_SPEC.md:239）。
- 【事实】数据源法务确认（不是闸门，对应 MODEL_SPEC §11.8）：Cboe 网站条款为个人非商业使用（`research/STRATEGY_OPTION_SELLING.md:850`）、DoltHub 许可有效性无法核实（`:851`）、yfinance 限个人使用（`:852`），均待法务确认。确认前按 §11.8 一律用入场时的阈值表管理持仓，不做每日重算，也不设每日自动抓取；它不阻止按阈值表与 IB 实时报价下单。
- 【推论】G1：有 13F 持仓的 13 只全部为 pending，因为 13F 是管理人层面的季末申报，不是执行账户的实时持仓，而且 13F 主体是否即执行账户仍待用户确认（CLAUDE.md §2 第 1 条）；MXL 为 fail（13F 无持仓；即使执行账户另有持仓也须先确认股数）。

## 2. 最小变动价位（§11.7）

来源：Cboe Options（C1）Penny Tick Type 报告 https://cdn.cboe.com/resources/us/options/market-statistics/penny-tick-type/cone/cone_options_rpt_penny_tick_type_20260928.csv（存档 `data/cc14/raw/web/cboe/cone_options_rpt_penny_tick_type_20260928.csv`）；规则原文 Cboe C1 Rule 5.4(a)（https://cdn.cboe.com/resources/regulation/rule_book/C1_Exchange_Rule_Book.pdf，存档 `data/cc14/raw/web/cboe/C1_Exchange_Rule_Book.pdf`）。

| 名字 | Penny 类 | Cboe 标注 | < 3 美元 | ≥ 3 美元 | 09-01、09-25 同 | 链上 <3 报价数 | 其中非 0.05 倍数 | ≥3 报价非 0.10 倍数 | 链核对 |
|---|---|---|---|---|---|---|---|---|---|
| BE | 是 | Pennies to 3.00 | 0.01 | 0.05 | 是 | 120 | 74% | 46% | 一致 |
| TEM | 是 | Pennies to 3.00 | 0.01 | 0.05 | 是 | 86 | 64% | 48% | 一致 |
| AXTI | 否 | 不在清单（非 penny 类） | 0.05 | 0.10 | 是 | 127 | 0% | 0% | 一致 |
| FORM | 否 | 不在清单（非 penny 类） | 0.05 | 0.10 | 是 | 23 | 0% | 0% | 一致 |
| WDC | 是 | Pennies to 3.00 | 0.01 | 0.05 | 是 | 316 | 70% | 44% | 一致 |
| ENTG | 否 | 不在清单（非 penny 类） | 0.05 | 0.10 | 是 | 35 | 0% | 0% | 一致 |
| MRVL | 是 | Pennies to 3.00 | 0.01 | 0.05 | 是 | 147 | 78% | 47% | 一致 |
| MXL | 否 | 不在清单（非 penny 类） | 0.05 | 0.10 | 是 | 7 | 0% | 0% | 一致 |
| MU | 是 | Pennies to 3.00 | 0.01 | 0.05 | 是 | 687 | 79% | 45% | 一致 |
| HBM | 否 | 不在清单（非 penny 类） | 0.05 | 0.10 | 是 | 29 | 0% | 0% | 一致 |
| INTC | 是 | Pennies to 3.00 | 0.01 | 0.05 | 是 | 450 | 79% | 47% | 一致 |
| NBIS | 是 | Pennies to 3.00 | 0.01 | 0.05 | 是 | 129 | 67% | 42% | 一致 |
| LITE | 否 | 不在清单（非 penny 类） | 0.05 | 0.10 | 是 | 115 | 0% | 0% | 一致 |
| CBRS | 否 | 不在清单（非 penny 类） | 0.05 | 0.10 | 是 | 142 | 0% | 0% | 一致 |

- 【事实】核对方法：每类报价都应是本类 tick 的整数倍，即 penny 类 3 美元以下全部是 0.01 的倍数、以上全部是 0.05 的倍数，非 penny 类 3 美元以下全部是 0.05 的倍数、以上全部是 0.10 的倍数；此外 penny 类 3 美元以下还应出现不是 0.05（非 penny 类同段 tick）整数倍的报价，以区别于非 penny 类（tick 与分界价由 Rule 5.4(a) 引语解析，见 `tick_classes.csv` 的 rule_source 列）。链文件见 `tick_classes.csv` 的 chain_file 列（HBM 链来自 `data/forward/2026-09-25/cboe/chains/`）。
- 【事实】09-25 未复权收盘（`data/cc14/prices_daily.csv`）：AXTI 78.94、FORM 129.69、ENTG 151.89、MXL 93.84、HBM 26.63、LITE 941.65、CBRS 206.75。
- 【推论】Rule 5.4(d)（存档原文现场解析）新增 penny 类有三条途径，即 (d) 子条款中写明加入时点的 (d)(2)(A)、(d)(3)、(d)(4)；(d)(1) 是 2020 年的初选，(d)(5) 只处理已在程序内的类因公司行动产生的调整系列，都不是这些名字的新增途径。(d)(2)(A) 年度复核：标的价格低于 200 美元且成交量排名进入前 300，1 月首个交易日加入。(d)(3) 新上市期权类：期权上市后第一个完整日历月的成交量排名进入前 300 且标的价格低于 200 美元，交易所可以加入，加入日为符合条件的下一个月首个交易日，留满 1 个完整日历年，之后按年度复核处理。(d)(4) 活跃度激增：过去 6 个完整日历月的成交量排名进入前 75 且标的价格低于 200 美元，交易所可以加入，加入日为符合条件后第二个完整月的首个交易日，留到当年年底，之后按年度复核处理。排名落到前 425 之外的在 4 月首个交易日剔除。三条途径的价格上限都是 200 美元。LITE 2026-03-01 以来最低收盘 558.44 美元，一直不低于上限，按价格三条途径都不符合。CBRS 09-25 收盘 206.75 美元不低于上限，按这一价格三条途径都不符合；但上市（2026-05-14）以来最低收盘 168.52 美元，曾低于上限，原文没写价格按哪一天判定，不能只凭 09-25 的价格排除。CBRS 于 2026-05-14 上市，(d)(3) 看的是其期权上市后第一个完整日历月，该月是哪个月、当月排名与当时股价本任务未核查。AXTI、FORM、ENTG、MXL、HBM 股价低于上限但不在清单。按价格数据，AXTI 2025-06-01 以来最高收盘 140.83 美元、FORM 2025-06-01 以来最高收盘 159.93 美元、ENTG 2025-06-01 以来最高收盘 184.00 美元、MXL 2025-06-01 以来最高收盘 128.03 美元、HBM 2025-06-01 以来最高收盘 31.87 美元，都低于上限（区间从最近一次年度复核（2026 年 1 月加入）的排名窗口起点 2025-06-01 算起（窗口至 2025-11-30），已含 (d)(4) 的 6 个月观察窗），价格不是原因；可能是成交量排名未达标（年度复核要进入前 300，(d)(4) 要进入前 75），也可能已按 (d)(4) 符合条件、但还没到加入日（(d)(4) 在符合条件后第二个完整月的首个交易日才加入，2026 年 8 月及以后才符合条件的名字最早 2026 年 10 月才加入，此时还不在清单）。下单前按最新报告复核。
- 【事实】清单里另有带数字前缀的代码（本研究名字对应的有 1BE、2BE、2TEM、2WDC、2ENTG、1MRVL、2MRVL、1MU、2MU、1INTC、2INTC、1NBIS、2NBIS、1LITE、2LITE、2CBRS），标注为"Pennies all"。前缀的含义本任务未核实；本研究所用合约为标准代码，其报价口径已由链数据核对（上表）。

## 3. 已有研究结论（§16 第 2 条要求并列；逐条出处见 `prior_evidence.csv`）

| 名字 | 条目（含组合层） | 本名条目 | 要点 |
|---|---|---|---|
| BE | 8 | 1 | no prior research；组合层结论只能类推 |
| TEM | 8 | 1 | no prior research；组合层结论只能类推 |
| AXTI | 8 | 1 | no prior research；组合层结论只能类推 |
| FORM | 8 | 1 | no prior research；组合层结论只能类推 |
| WDC | 8 | 1 | no prior research；组合层结论只能类推 |
| ENTG | 8 | 1 | no prior research；组合层结论只能类推 |
| MRVL | 10 | 3 | MRVL 列入 B-2 预注册同业，但 DoltHub IV 历史仅 2026-07-01 起 60 个观测，按预注册记为无数据、不替换 |
| MXL | 8 | 1 | no prior research；组合层结论只能类推 |
| MU | 16 | 9 | MU 不通过；IV 百分位触发反而挑中抛物线段；MU 合格区优势全部来自 2025–26，剔除后约 −0.03%；有条件减仓时 LOC 相对 call 均值 MU +11.92%（CI 不含 0）：LOC 更优 |
| HBM | 15 | 8 | HBM 不做期权覆盖（流动性差、与 AI 因子低相关）；HBM 不得用备兑 call 替代（期权流动性差）；HBM IV30 56.3%（yfinance，低质量），IV/RV63 0.96，无历史百分位 |
| INTC | 26 | 19 | B-2 0/4：顺序模拟全期跑输持有 34.27%，SPA p = 0.453，同业 1/11 为正；INTC 一律用股票订单（限价单 6/6 占优）；09-25 报价、默认口径（σ_P）下 INTC 0 张通过；历史数据不支持'高估时卖 call 会更好'；差距来自 2025–26 |
| NBIS | 18 | 11 | 单一路径：T = 21 被行权概率 50.6%，BE 月化 250.56%，不可外推；NBIS 不得用备兑 call 替代（无历史证据）；09-25 报价、默认口径下 NBIS 0 张通过；唯一在 IVd 下通过的 NBIS K380 每天只能卖 1 张，期望超额低于最小经济规模，不开仓 |
| LITE | 19 | 12 | LITE 不通过；触发把被行权率从 35% 抬到 51%；LITE 不得用备兑 call 替代（条件⑤；按合规合约单日上限 1–2 张）；09-25 报价、默认口径下 LITE 0 张通过 |
| CBRS | 19 | 12 | CBRS 不得用备兑 call 替代；价差为中间价 16.6%；解禁期内须合规核对锁定协议；若持有上市前股份且受锁定协议约束，通常禁止卖出期权，合规确认前不下单；CBRS 跳空改用同业池后 0 张通过 |

要点列摘自 `prior_evidence.csv` 该名字的本名结论（按前缀选取，见 `build_facts.py` 的 PRIOR_KEY_ROWS）。

- 【转引】默认不卖 call；减仓用 GTD、LOC 或算法卖出；建议不保留备兑 call 替代（`research/STRATEGY_OPTION_SELLING.md:26`）
- 【转引】INTC 一律用股票订单（限价单 6/6 占优）（`research/STRATEGY_OPTION_SELLING.md:480`）
- 【转引】跨财报时五只（NVDA GOOGL MU INTC LITE）等权 call − 限价单 −0.05% 到 −0.55%，6/6 为负（`research/STRATEGY_OPTION_SELLING.md:488`）
- 【转引】INTC 未通过 B-2；期权定价线在全部可检验名字上关闭，不启动纸面交易（`research/phaseB2/PHASE_B2_SUMMARY.md:9`）
- 【转引】09-25 报价下默认口径 0 张通过；按用户规则现在四只都不卖（`research/cc_overvalued/options/SCREEN.md:9`）
- 【推论】跨财报（§16 第 4.5 条）：已有研究只在 NVDA、GOOGL、MU、INTC、LITE 上检验过跨财报（`research/STRATEGY_OPTION_SELLING.md:488`）；本研究的 14 只中，BE、TEM、AXTI、FORM、WDC、ENTG、MRVL、MXL、HBM、NBIS、CBRS 没有对应证据，只能类推。

## 4. 非财报跳空风险（§16 第 4.6 条；明细 `event_risks.csv`）

每行附公开来源 URL、存档路径、sha256 与核对日期。一行摘自几份原文时，quote 按 " ‖ " 分段，quote_kind、source_url、source_doc、archived_file、archived_sha256、date_checked 按 ";" 与各段一一对齐（`ib_execution.csv` 同此约定）；每段在构建时与测试中都核对为所列存档的原样内容。财报、除息、FOMC、假日、月度到期与指数调整日期见 `data/cc14/event_calendar.csv`（数据代理产出），本表不重复。

| 名字 | 类别 | 事件 | 状态 | 关键日期 | 来源（存档于 data/cc14/raw/web/） |
|---|---|---|---|---|---|
| BE | financing_dilution | Oracle 认股权证（3,531,073 股、行权价 113.28 美元）已于 2026-05-01 无现金行使 | completed | 2026-05-01 | BE 10-Q 2026-07-28（sec/BE_10-Q_2026-07-28_be-20260630.htm） |
| BE | index | 现为 S&P 500 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPY 每日持仓（SSGA）（index/holdings-daily-us-en-spy.xlsx） |
| TEM | financing_dilution | 2026-05 发行 4.6 亿美元 0% 可转债（2032 到期）；2026-09-30 之后的季度起满足股价条件即可转换 | ongoing | 2026-09-30 | TEM 8-K 2026-05-13（sec/TEM_8-K_2026-05-13_d117982d8k.htm） |
| TEM | index | Nasdaq 上市、非 Nasdaq-100 成分：12 月年度重构按全市值排名选入（参考日 11 月最后一个交易日），是否入选未计算 | candidate_by_rule | 2026-11-30;2026-12-11;2026-12-21 | Nasdaq-100 方法论（index/Methodology_NDX.pdf） |
| TEM | m&a | Tempus 收购 Personalis（换股，可选现金至多 50%，每股现金 16.25 美元）；S-4 已于 2026-08-31 提交，待 Personalis 股东批准与交割 | pending |  | TEM 8-K 2026-07-20（sec/TEM_8-K_2026-07-20_d128960d8k.htm）；TEM SEC submissions JSON（sec/TEM_submissions.json） |
| AXTI | corporate_action | Tongmei 撤回上交所科创板 IPO，改为申请港交所上市；撤回触发 Tongmei 投资人按原价回售权（约 4,900 万美元） | pending | 2026-07-08 | AXTI 10-Q 2026-08-13（sec/AXTI_10-Q_2026-08-13_axti20260630_10q.htm） |
| AXTI | export_control | 中国对磷化铟（InP）等衬底实施出口许可；Tongmei 三类产品出口均须商务部许可，InP 许可是公司所称最大挑战 | ongoing |  | AXTI 10-Q 2026-08-13（sec/AXTI_10-Q_2026-08-13_axti20260630_10q.htm） |
| AXTI | financing_dilution | 2026-04 公司增发 8,560,311 股（每股 64.25 美元），另有 30 天超额配售权 | completed | 2026-04-22 | AXTI 8-K 2026-04-21（sec/AXTI_8-K_2026-04-21_ea0286957-8k_axt.htm） |
| AXTI | index | 现为 S&P SmallCap 600 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPSM 每日持仓（SSGA）（index/holdings-daily-us-en-spsm.xlsx） |
| AXTI | index | Nasdaq 上市、非 Nasdaq-100 成分：12 月年度重构按全市值排名选入（参考日 11 月最后一个交易日），是否入选未计算 | candidate_by_rule | 2026-11-30;2026-12-11;2026-12-21 | Nasdaq-100 方法论（index/Methodology_NDX.pdf） |
| FORM | export_control | 最新 10-Q 只在前瞻陈述中一般性提及出口管制；本任务未找到名字特有的待决事件 | ongoing |  | FORM 10-Q 2026-08-04（sec/FORM_10-Q_2026-08-04_form-20260627.htm） |
| FORM | index | 现为 S&P SmallCap 600 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPSM 每日持仓（SSGA）（index/holdings-daily-us-en-spsm.xlsx） |
| FORM | index | Nasdaq 上市、非 Nasdaq-100 成分：12 月年度重构按全市值排名选入（参考日 11 月最后一个交易日），是否入选未计算 | candidate_by_rule | 2026-11-30;2026-12-11;2026-12-21 | Nasdaq-100 方法论（index/Methodology_NDX.pdf） |
| WDC | corporate_action | 赎回全部 2028 年可转债，赎回日 2026-11-16（之前持有人可转股） | pending | 2026-11-16 | WDC 8-K 2026-09-14（sec/WDC_8-K_2026-09-14_d23939d8k.htm） |
| WDC | corporate_action | 已不再持有 Sandisk 股份（分拆后保留部分已全部处置） | completed | 2026-07-03 | WDC 10-K 2026-08-14（sec/WDC_10-K_2026-08-14_wdc-20260703.htm） |
| WDC | index | 现为 S&P 500 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPY 每日持仓（SSGA）（index/holdings-daily-us-en-spy.xlsx） |
| WDC | index | 现为 Nasdaq-100 成分（ETF 官方持仓，As of 2026-09-25） | member |  | QQQ 持仓（Invesco）（index/invesco_qqq_holdings.json） |
| ENTG | export_control | 外国政府对原材料的出口管制或许可要求可能扰乱供应链（风险因素） | ongoing |  | ENTG 10-Q 2026-08-04（sec/ENTG_10-Q_2026-08-04_entg-20260627.htm） |
| ENTG | index | 现为 S&P MidCap 400 成分（ETF 官方持仓，As of 24-Sep-2026） | member |  | MDY 每日持仓（SSGA）（index/holdings-daily-us-en-mdy.xlsx） |
| ENTG | index | Nasdaq 上市、非 Nasdaq-100 成分：12 月年度重构按全市值排名选入（参考日 11 月最后一个交易日），是否入选未计算 | candidate_by_rule | 2026-11-30;2026-12-11;2026-12-21 | Nasdaq-100 方法论（index/Methodology_NDX.pdf） |
| MRVL | export_control | 对华出口管制与关税曾经并可能继续限制对中国客户销售（风险因素） | ongoing |  | MRVL 10-Q 2026-08-28（sec/MRVL_10-Q_2026-08-28_mrvl-20260801.htm） |
| MRVL | financing_dilution | 向 Google 发行认股权证：最多 58,970,907 股、行权价 206.58 美元；大部分按 Google 采购额分批归属（至 FY2033） | ongoing | 2026-08-18 | MRVL 8-K 2026-08-19（sec/MRVL_8-K_2026-08-19_d412696d8k.htm） |
| MRVL | index | 现为 S&P 500 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPY 每日持仓（SSGA）（index/holdings-daily-us-en-spy.xlsx） |
| MRVL | index | 现为 Nasdaq-100 成分（ETF 官方持仓，As of 2026-09-25） | member |  | QQQ 持仓（Invesco）（index/invesco_qqq_holdings.json） |
| MXL | index | 现为 S&P SmallCap 600 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPSM 每日持仓（SSGA）（index/holdings-daily-us-en-spsm.xlsx） |
| MXL | index | Nasdaq 上市、非 Nasdaq-100 成分：12 月年度重构按全市值排名选入（参考日 11 月最后一个交易日），是否入选未计算 | candidate_by_rule | 2026-11-30;2026-12-11;2026-12-21 | Nasdaq-100 方法论（index/Methodology_NDX.pdf） |
| MXL | litigation | Silicon Motion 在新加坡国际仲裁中心就终止合并索赔（终止费及额外损害赔偿），仲裁保密 | pending |  | MXL 10-Q 2026-07-23（sec/MXL_10-Q_2026-07-23_mxl-20260630.htm） |
| MXL | litigation | Silicon Motion 股东集团诉讼：一审驳回（with prejudice），原告已上诉至第九巡回法院 | pending |  | MXL 10-Q 2026-07-23（sec/MXL_10-Q_2026-07-23_mxl-20260630.htm） |
| MU | export_control | 中国网信办（CAC）2023 年认定关键信息基础设施运营者不得采购美光产品；进一步行动可能影响收入 | ongoing | 2023-05 | MU 10-Q 2026-06-25（sec/MU_10-Q_2026-06-25_mu-20260528.htm） |
| MU | index | 现为 S&P 500 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPY 每日持仓（SSGA）（index/holdings-daily-us-en-spy.xlsx） |
| MU | index | 现为 Nasdaq-100 成分（ETF 官方持仓，As of 2026-09-25） | member |  | QQQ 持仓（Invesco）（index/invesco_qqq_holdings.json） |
| HBM | corporate_action | Copper World 项目投资决策（sanctioning）预计 2026 年底 | pending | 2026 年底 | HBM 6-K 附件 2026-07-29（sec/HBM_0001062993-26-003907_exhibit99-2.htm） |
| HBM | index | S&P 美国指数资格：SEC 登记的营业地址在 Ontario, Canada（submissions 未填注册地）；资格规则原文（https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-us-indices.pdf）未取回（HTTP 403），未核实 | not_verified |  | HBM SEC submissions JSON（sec/HBM_submissions.json） |
| HBM | listing | TSX 与 NYSE 两地上市（代码均为 HBM）；见闸门 G3 | ongoing |  | HBM 6-K 附件 2026-06-24（sec/HBM_0001062993-26-003325_exhibit99-1.htm） |
| HBM | m&a | 完成收购 Arizona Sonoran（2026-06-24），发行 46,794,082 股 | completed | 2026-06-24 | HBM 6-K 附件 2026-06-30（sec/HBM_0001062993-26-003425_exhibit99-1.htm） |
| HBM | operations | 秘鲁社会动荡曾导致停产 9 天（2025 年三季度） | precedent | 2025-Q3 | HBM 6-K 附件 2026-07-29（sec/HBM_0001062993-26-003907_exhibit99-2.htm） |
| INTC | financing_dilution | 2026-08 增发 210,526,315 股（每股 95 美元），超额配售 31,578,947 股已全部行使 | completed | 2026-08-11 | INTC 8-K 2026-08-12（sec/INTC_8-K_2026-08-12_d117670d8k.htm） |
| INTC | government_stake | 美国政府（商务部）协议：托管股份按 Secure Enclave 拨款分批释放；另有 2.41 亿股、每股 20 美元的认股权证（代工业务持股低于 51% 时可行使） | ongoing | 2025-08-22 | INTC 10-Q 2026-07-24（sec/INTC_10-Q_2026-07-24_intc-20260627.htm） |
| INTC | index | 现为 S&P 500 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPY 每日持仓（SSGA）（index/holdings-daily-us-en-spy.xlsx） |
| INTC | index | 现为 Nasdaq-100 成分（ETF 官方持仓，As of 2026-09-25） | member |  | QQQ 持仓（Invesco）（index/invesco_qqq_holdings.json） |
| INTC | lockup | 增发的公司锁定期：90 天或 2026-09-26 季度财报公布，取较早者；董事与高管锁定 30 天 | ongoing | 2026-10-22 | INTC 424B5 2026-08-12（sec/INTC_424B5_2026-08-12_d98483d424b5.htm） |
| NBIS | financing_dilution | 2026-08 发行 50 亿美元可转债（2030、2034 两期），同时以约 1,580 万股 A 类股换回部分旧可转债；换股持有人可能卖股或调整对冲 | completed | 2026-08-24 | NBIS 6-K 附件 2026-08-20（sec/NBIS_0001104659-26-098924_tm2623617d1_ex99-1.htm） |
| NBIS | index | 现为 Nasdaq-100 成分（ETF 官方持仓，As of 2026-09-25） | member |  | QQQ 持仓（Invesco）（index/invesco_qqq_holdings.json） |
| NBIS | index | S&P 美国指数资格：注册地 Netherlands；资格规则原文（https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-us-indices.pdf）未取回（HTTP 403），未核实 | not_verified |  | NBIS SEC submissions JSON（sec/NBIS_submissions.json） |
| LITE | export_control | 关税与关键零部件出口管制可能抬高成本（风险因素） | ongoing |  | LITE 10-K 2026-08-17（sec/LITE_10-K_2026-08-17_lite-20260627.htm） |
| LITE | financing_dilution | 2026-04 以约 570 万股换回 2026、2029 年可转债（交割约 04-13） | completed | 2026-04-13 | LITE 8-K 2026-04-08（sec/LITE_8-K_2026-04-08_d13152d8k.htm） |
| LITE | financing_dilution | 2026-06 以约 500 万股换回 2028 年可转债；该期剩约 1.722 亿美元未转换 | completed | 2026-06-04 | LITE 8-K 2026-06-01（sec/LITE_8-K_2026-06-01_d112771d8k.htm） |
| LITE | index | 现为 S&P 500 成分（ETF 官方持仓，As of 25-Sep-2026） | member |  | SPY 每日持仓（SSGA）（index/holdings-daily-us-en-spy.xlsx） |
| LITE | index | 现为 Nasdaq-100 成分（ETF 官方持仓，As of 2026-09-25） | member |  | QQQ 持仓（Invesco）（index/invesco_qqq_holdings.json） |
| CBRS | customer_concentration | 收入高度集中：2026 年上半年客户 A 占 49%、客户 B 占 20% | ongoing |  | CBRS 10-Q 2026-08-12（sec/CBRS_10-Q_2026-08-12_cbrs-20260630.htm） |
| CBRS | export_control | 产品受美国出口管制，出境须许可或许可例外 | ongoing |  | CBRS 10-Q 2026-08-12（sec/CBRS_10-Q_2026-08-12_cbrs-20260630.htm） |
| CBRS | index | Nasdaq 上市、非 Nasdaq-100 成分：12 月年度重构按全市值排名选入（参考日 11 月最后一个交易日），是否入选未计算 | candidate_by_rule | 2026-11-30;2026-12-11;2026-12-21 | Nasdaq-100 方法论（index/Methodology_NDX.pdf） |
| CBRS | lockup | 锁定期内提前解禁：09-30、10-14、10-28 各约 1,940 万股（6:00 a.m. ET） | pending | 2026-09-30;2026-10-14;2026-10-28 | CBRS 424B4 2026-05-14（sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm） |
| CBRS | lockup | 锁定期结束：招股书日期后 180 天，或 Q3 财报后第 2 个交易日，取较早者 | pending | 2026-11-10 | CBRS 424B4 2026-05-14（sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm） |

卖空量（FINRA 合并卖空量，结算日 2026-09-15）：

| 名字 | 卖空量 |
|---|---|
| BE | 卖空 18,994,065 股（上期 19,210,585，变动 -1.13%），日均成交 14,246,300 股，回补天数 1.33；约占流通股 6.4%（分母：封面） |
| TEM | 卖空 28,059,350 股（上期 29,464,296，变动 -4.77%），日均成交 5,441,625 股，回补天数 5.16；约占流通股 16.0%（分母：封面 A 类） |
| AXTI | 卖空 8,813,840 股（上期 9,192,428，变动 -4.12%），日均成交 8,064,166 股，回补天数 1.09；约占流通股 13.4%（分母：封面） |
| FORM | 卖空 3,217,345 股（上期 2,953,545，变动 +8.93%），日均成交 1,076,742 股，回补天数 2.99；约占流通股 4.1%（分母：封面） |
| WDC | 卖空 17,280,387 股（上期 19,887,791，变动 -13.11%），日均成交 5,513,875 股，回补天数 3.13；约占流通股 4.8%（分母：封面） |
| ENTG | 卖空 8,019,438 股（上期 7,944,217，变动 +0.95%），日均成交 1,978,055 股，回补天数 4.05；约占流通股 5.2%（分母：封面） |
| MRVL | 卖空 31,342,713 股（上期 38,175,634，变动 -17.90%），日均成交 18,388,631 股，回补天数 1.70；约占流通股 3.6%（分母：封面） |
| MXL | 卖空 4,836,594 股（上期 4,492,623，变动 +7.66%），日均成交 2,373,003 股，回补天数 2.04；约占流通股 5.3%（分母：封面） |
| MU | 卖空 27,633,780 股（上期 29,705,339，变动 -6.97%），日均成交 25,064,802 股，回补天数 1.10；约占流通股 2.4%（分母：封面） |
| HBM | 卖空 7,755,497 股（上期 8,145,412，变动 -4.79%），日均成交 3,507,851 股，回补天数 2.21；外国私人发行人（无季度 10-Q 封面），本任务未取流通股数，不算占比 |
| INTC | 卖空 158,808,750 股（上期 152,248,752，变动 +4.31%），日均成交 90,284,162 股，回补天数 1.76；约占流通股 3.0%（分母：424B5 所列增发后股数（超额配售已全部行使）） |
| NBIS | 卖空 46,779,540 股（上期 45,272,901，变动 +3.33%），日均成交 12,993,403 股，回补天数 3.60；外国私人发行人（无季度 10-Q 封面），本任务未取流通股数，不算占比 |
| LITE | 卖空 6,513,349 股（上期 7,122,028，变动 -8.55%），日均成交 3,999,348 股，回补天数 1.63；约占流通股 7.3%（分母：封面） |
| CBRS | 卖空 12,802,090 股（上期 13,332,403，变动 -3.98%），日均成交 5,892,160 股，回补天数 2.17；约占流通股 11.4%（分母：封面 A 类（B、N 类不在 Nasdaq 交易）） |

- 【事实】指数成分：本任务按 ETF 官方持仓（SPY、MDY、SPSM、QQQ）独立判定，与 `data/cc14/index_membership.csv` 逐格核对 56/56 一致。
- 【事实】Nasdaq-100 年度重构的参考日是 11 月最后一个交易日，生效日是 12 月第三个周五之后首个交易日开盘，公告在生效日前第六个交易日盘后（Nasdaq-100 方法论，存档 `data/cc14/raw/web/index/Methodology_NDX.pdf`）。非成分的 Nasdaq 上市名字（TEM、AXTI、FORM、ENTG、MXL、CBRS）都在规则上可被考虑，本任务没有计算市值排名。
- 【事实】S&P DJI 方法论未取回（GET https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-us-indices.pdf → HTTP 403，2026-09-28T11:06:11+00:00，未绕过；清单 `data/cc14/raw/web/_manifest.json` 的 failed_fetches）；S&P 指数的调整日期与 HBM、NBIS 的资格未由本任务核实。
- 【事实】CBRS 解禁日期：本表 2026-09-30、2026-10-14、2026-10-28、2026-11-10；`data/cc14/event_calendar.csv` 的 lockup_release 行 2026-09-30、2026-10-14、2026-10-28、2026-11-10；一致。
- 【计算】按 `data/cc14/trading_calendar.csv` 推得 2026 年 Nasdaq-100 年度重构：参考日 2026-11-30，公告 2026-12-11 盘后，生效 2026-12-21 开盘。

## 5. IB 执行事实（§11.7；明细 `ib_execution.csv`）

| 项目 | 平台 | 发现 | 状态 | 对规程的含义 |
|---|---|---|---|---|
| Adaptive 算法（期权） | Client Portal | 两处 IB 页面矛盾：订单类型页的 Adaptive 平台列表只有 TWS、IBKR Desktop、IBKR Mobile，不含 Client Portal；IB 指南'Algorithmic Trading'页（ibkrguides.com/ibkrdesktop 目录下）页首写'Available in : Client Portal'，并列出 Adaptive Algo | 矛盾（须在账户里实测） | 若执行账户的 Client Portal 下单票可选 Adaptive：按 §11.7 把限价设为 p_floor 由 Adaptive 寻价；否则按 §11.7 手动改价（10:00 挂 mid，每 30 分钟降一档）；上线前在账户里实测并截图留痕 |
| Adaptive 算法（期权） | IBKR Desktop | 订单类型页列 IBKR Desktop；Desktop 用户指南的完整下单票'IB Algorithmic Trading'可选 Adaptive | 支持（两处 IB 页面一致） | 有 IBKR Desktop 时可按 §11.7 把限价设为 p_floor 由 Adaptive 寻价 |
| Adaptive 算法（期权） | IBKR Mobile | 订单类型页列 IBKR Mobile；本任务未查找 IBKR Mobile 用户指南原文，未尝试取回（登记表 sources.py 无此来源） | 支持（仅订单类型页一处，未与手机端指南对照） | 手机端可作备用，但无法同时盯多个行权价 |
| DAY 限价单（股票） | 全部四端 | 限价单列出 TWS、IBKR Desktop、IBKR Mobile、Client Portal；Desktop 的 TIF 明列 DAY；Client Portal 下单票写'Modify time-in-force if needed'（未逐项列 TIF） | 支持（Client Portal 的 DAY 选项未见逐项原文） | §11.5、§11.7 的 DAY 限价买回单可在网页端下 |
| 开盘限价单 LOO（股票） | Client Portal | LOO 平台列表：TWS、Client Portal | 支持 | §11.5 被行权后 R1-open 开盘限价买回可在网页端下 |
| 开盘限价单 LOO（股票） | IBKR Desktop / IBKR Mobile | LOO 平台列表不含 Desktop、Mobile；但 Desktop 下单票的 TIF 含 OPG（开盘市价或限价） | 矛盾或不支持（须实测） | R1-open 买回默认用 Client Portal 下 |
| 开盘限价单 LOO（股票） | Nasdaq 上市：TEM、AXTI、FORM、WDC、ENTG、MRVL、MXL、MU、INTC、NBIS、LITE、CBRS | IB 订单类型页的 LOO 说明只写 Nasdaq：LOO 一般须在 09:28 ET 前提交；09:25 公布失衡信息后不得撤改（上市地取自 SEC submissions JSON 的 exchanges 字段，data/cc14/raw/web/sec/<代码>_submissions.json） | 规则（IB 页面，仅 Nasdaq） | 这些名字的 R1-open 买回须在 09:25 ET（新加坡时间夏令时 21:25、冬令时 22:25）前挂好；09:25 后不能撤改 |
| 开盘限价单 LOO（股票） | NYSE 上市：BE、HBM | IB 订单类型页的 LOO 说明只写 Nasdaq 的提交与撤改截止时间，没有写 NYSE 开盘集合竞价的截止时间；本任务未查找 NYSE 开盘竞价规则原文，未尝试取回（登记表 sources.py 无此来源） | 未核实（IB 页面未写 NYSE） | 上面 Nasdaq 的 09:28 / 09:25 截止不能直接套用到这些名字；上线前向 IB 确认 NYSE 开盘单的截止与撤改时点，未确认前按不晚于 09:25 ET 挂好、挂后不撤改执行（推论，偏保守） |
| GTD 时效（股票/期权） | TWS / IBKR Desktop | GTD 只列 TWS、IBKR Desktop；不含 Client Portal、Mobile | 仅 TWS/Desktop | 只有网页端时不能挂 GTD；STRATEGY_OPTION_SELLING 的 GTD 减仓单须用 Desktop 或改为每日 DAY 单 |
| 收盘限价单 LOC（股票） | 全部四端 | LOC 列出四端；Nasdaq（Island）须在 15:58 前送达，15:50 后不得撤改 | 支持 | 供 STRATEGY_OPTION_SELLING 的 LOC 腿参考 |
| 被指派通知 | 全部 | IB 页面未写明指派的通知渠道与时点；学堂课程只描述 OCC → 清算会员 → 券商的通知链 | 未核实（须向 IB 确认） | §11.5：到期后下一交易日开盘前须主动查看持仓与活动报表，不能依赖推送 |
| 被指派通知 | Client Portal | FYI 通知不能在 Client Portal 配置，须登录 TWS；Client Portal 只能设默认提醒邮箱 | 部分（无 TWS 时 FYI 不可配置） | 用户没有 TWS：FYI 类提醒（含除息提前行权提示）无法设置 |
| 到期保护性处置 | 全部 | IB 在到期前模拟交割，保证金不足的账户可能被强平到期头寸或标的 | 事实 | 备兑 call 股票足额时一般不触发；股票被出借或另挂卖单时有风险（STRATEGY 附录 F.2 库存公式） |
| 半日交易期权时段 | 交易所（未查 IB 页面） | Cboe：11-27、12-24 常规时段 09:30–13:00 ET；NYSE：股票 13:00 收盘，合格期权 13:15；本任务未查找 IB 交易时段或假日页面，未尝试取回（登记表 sources.py 无此来源） | 事实（交易所页面） | §11.7 的 10:00–15:45 窗口在半日交易日改为 10:00–12:45（个股期权按 13:00 收盘计，13:15 只适用'合格期权'） |

- 【推论】用户没有 TWS。若只用 Client Portal：先在执行账户里实测下单票能否选 Adaptive——能，则按 §11.7 把限价设为 p_floor 由 Adaptive 寻价；不能，则按 §11.7 手动改价（10:00 挂 mid，每 30 分钟降一档）。R1-open 的开盘限价买回可以在 Client Portal 下；GTD 不能下。若加装 IBKR Desktop：有 Adaptive 与 GTD，LOO 是否可用两处 IB 页面说法不一，须在账户里实测。
- 【推论】指派通知渠道未核实。执行人须在到期后下一交易日开盘前主动查看 IB 持仓与活动报表（STRATEGY_OPTION_SELLING 附录 F 的核对流程），并向 IB 确认是否有邮件或推送。

## 6. 未核实与待确认

1. G1（执行账户实时股数 ≥ 100 × 张数）：fail 1 只（MXL），pending 13 只（除 MXL）；确认人 交易台（IB 账户实时持仓）；用户确认 13F 主体与执行账户的关系。
2. G2（CBRS：合规书面确认基金股份不受 424B4 锁定协议约束）：pending 1 只（CBRS）；确认人 合规（书面）。
3. G3（HBM：股份记在 NYSE 线（美元），且 IB 把卖出的 call 识别为备兑）：pending 1 只（HBM）；确认人 交易台向 IB 确认（持仓所在交易所/币种；备兑识别与保证金）。
4. G4（MXL：13F 无持仓，除非用户告知执行账户持有）：fail 1 只（MXL）；确认人 用户。
5. G5（下单所用报价来自 IB 界面，不用未经法务确认的抓取数据）：pending 14 只（全部）；确认人 交易台（每张订单记录所用报价来源）。数据源（Cboe、DoltHub、yfinance、FINRA、ETF 持仓等）条款待法务确认，只决定能否做 §11.8 的每日重算与每日自动抓取，不是本闸门的条件。
6. IB：Adaptive 算法（期权）／Client Portal：矛盾（须在账户里实测）；开盘限价单 LOO（股票）／IBKR Desktop / IBKR Mobile：矛盾或不支持（须实测）；开盘限价单 LOO（股票）／Nasdaq 上市：TEM、AXTI、FORM、WDC、ENTG、MRVL、MXL、MU、INTC、NBIS、LITE、CBRS：规则（IB 页面，仅 Nasdaq）；开盘限价单 LOO（股票）／NYSE 上市：BE、HBM：未核实（IB 页面未写 NYSE）；GTD 时效（股票/期权）／TWS / IBKR Desktop：仅 TWS/Desktop；被指派通知／全部：未核实（须向 IB 确认）；被指派通知／Client Portal：部分（无 TWS 时 FYI 不可配置）。
7. 未取回的外部原文 1 份、失败取回 1 次（全部登记在 `data/cc14/raw/web/_manifest.json` 的 failed_fetches，均未绕过）：S&P 美国指数方法论：GET https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-us-indices.pdf → HTTP 403，2026-09-28T11:06:11+00:00，未绕过。
8. 闸门表布局：本任务的 `research/cc14/facts/gates.csv` 是长表（每只 × 每条闸门一行，共 70 行）；规格 §9.0 的宽表（名字、G1–G5、证据、确认人、日期）归筛选阶段由本表透视生成，写在 `research/cc14/screen/gates.csv`。构建时核对：该文件为宽表（14 行）。

## 7. 复算

```
PY="/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore"
$PY src/cc14/facts/fetch_sources.py            # 外部原文；已存档的不重取（--offline 只核对）
$PY src/cc14/facts/build_facts.py              # 本文件与五张 CSV、run_manifest.json
$PY -m unittest discover -s src/cc14/facts/tests -v
```

SEC 请求的 User-Agent 含联系邮箱，邮箱只由 `src/cc_overvalued/options/sec_client.py` 从 `config/sec_contact.local` 读取，不写入任何输出；清单里记为 redacted。
