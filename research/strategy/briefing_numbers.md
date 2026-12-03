# 讲稿数字登记（`research/BRIEFING.md`）

日期 2026-09-28（第二轮审阅后修订，第二轮复核后修补，随讲稿修订）。讲稿里出现的每一个阿拉伯数字与圈码，都落在下表某一行的"讲稿中的文字"里。本表由 `src/strategy/verify_doc_numbers.py` 自动对账（`--briefing` 默认 `research/BRIEFING.md`，`--briefing-numbers` 默认本文件），结果在 `research/strategy/V_doc_numbers.csv` 的 `briefing-numbers` 行：

1. 每行"讲稿中的文字"须在"段落"列所列的每个段落里逐字出现。
2. "锚点"列为锚点 id 的行，所列段落须由一条在该段落上查找的讲稿锚点（`B-<段落>`）核对：这段文字是该锚点某条期望文字的片段，且该锚点通过。锚点的期望文字由 CSV 现场读取、按讲稿写法舍入（与同名正本锚点同一算法，"说明"列写明复用哪一条）；QUOTE 项另核对正本原文，CLAIM 项的方向或计数由数据现场判定。
3. 讲稿中每个数字字符都至少被一行覆盖；"结构"行（日期、时长、章节引用、名称、列表序号、定义）不是统计量，只核对存在与覆盖，章节引用另由 `xref-BRIEFING` 核对。

段落代号：标题（含文首讲者备注）、路线、开场、一至六、展开（证据展开总标题）、A–E（证据展开各段）、问1–问12（追问按出现顺序）、纪律。开场没有数字。

## 有锚点（183 行，锚点 22 条：B-标题、B-一、B-二、B-三、B-四、B-五、B-六、B-A、B-B、B-C、B-D、B-E、B-问1、B-问2、B-问3、B-问4、B-问5、B-问7、B-问8、B-问9、B-问10、B-问12；问6、问11 没有统计量）
| # | 讲稿中的文字 | 段落 | 锚点 | 说明 |
|---|---|---|---|---|
| 1 | IV 主表 09-25 一日已改用 Cboe 快照值 | 标题 | B-标题 | CLAIM：iv30_daily_master 中 source_used 或 iv60_source 为 cboe_snapshot 的行只在 2026-09-25（"真实快照优先"已切换，见 `research/manifests/README.md`）；"新输入清单已冻结"另由 CLAIM 判定（CURRENT 所指清单及 .sha256 存在）；讲者备注，不念 |
| 2 | 本周，09-28 至 10-02 | 一 | B-一 | QUOTE：STRATEGY §0.2 原文「本周，09-28 至 10-02」 |
| 3 | 用约 60 天的 call 代替 LOC | 一 | B-一 | QUOTE：STRATEGY §0.5「约 60 天备兑 call 代替 LOC」 |
| 4 | 本轮到 12 月中旬 | 一 | B-一 | QUOTE：STRATEGY §0.8 原文 |
| 5 | 每次约 2 个基点（占 13F 申报组合） | 一 | B-一 | 同 S0.8-2（nvda_trim）：NVDA 20% 触及即卖减仓金额 × 相对 GTD 的历史点估计 ÷ 13F 申报组合总值，四舍五入到基点；是草案不允许的触及即卖对照 GTD 的有利上限，不是"不保留要放弃的收益"（讲者备注，不念） |
| 6 | call 胜出的比例 53–74% | 一 | B-一 | 同 S6.3-LOC：T_trim_loc_call_year_ew_summary full_sample_call_win，NVDA、MU、GOOGL 三只 min–max（有条件减仓对照 LOC；与 B-问10 同一算法）；同段"LOC 的均值本来就优于 call"见 B-A 的 full_sample_mean |
| 7 | 最长 63 个交易日 | 一 | B-一 | QUOTE：STRATEGY §6.6 选项 (b)「W ≤ 63 个交易日」；"价格不高于决定日股价"另由 CLAIM（p5_rebuy 按 B = 决定日股价重算，自检一致） |
| 8 | 探索性回测（x = 10% | 一 | B-一 | QUOTE：STRATEGY §6.6 原文 |
| 9 | 到期后 126 个交易日计值 | 一 | B-一 | QUOTE：STRATEGY §6.6「到期后 126 日计值」 |
| 10 | 判断对时少赚约 4–5%，判断错时多赚约 26–31% | 一 | B-一 | CLAIM：p5_rebuy 独立重算 §6.6 选项 (b) 最高回补价（B = 决定日股价、W = 63）；回补 − 只减仓按判断对/错拆分（30/60 天：−3.73%/−4.88%、+26.17%/+31.45%），取整；自检与 R2_steelman_results 一致；每笔，按决定日股价归一 |
| 11 | 须约 87–88% 判断正确 | 一 | B-一 | 所需正确率 = 错 ÷（错 − 对），30/60 天取整（rebuy_need） |
| 12 | 自认半年后能对约 87–88% 以上 | 一 | B-一 | 同上（rebuy_need）：研究不替基金经理选，门槛与"只减仓要胜过回补"所需正确率相同 |
| 13 | 涨到 +10% 就减 | 一 | B-一 | QUOTE：STRATEGY §6.3 判断准确率表「（五只等权，x = 10%，全部发起的减仓」；指历史起点上机械地按 x = 10% 减仓，不是基金经理本人的胜率 |
| 14 | 半年后只有约 38–40% 是对的 | 一 | B-一 | T_trim_skill_split EW5 x=10% e+126 share_right（同 S0.6-7） |
| 15 | 优势主要来自 2025–26 年 | 一 | B-一 | QUOTE：STRATEGY §6.6 原文 |
| 16 | 最大 30% | 一 | B-一 | QUOTE：STRATEGY §0.2 原文（用户描述，须风控确认是否为书面上限） |
| 17 | TSM 占 13F 申报组合 32.50% | 一 | B-一 | portfolio_weights TSM pct_of_fund（同 S0.2） |
| 18 | 估值对 1–3 个月收益没有预测力 | 一 | B-一 | QUOTE：STRATEGY §3.5 原文（E 报告的外部证据） |
| 19 | 到期时打平持有须约 81–83% 正确，历史上机械减仓实际 61–72%。到期后半年须约 89%，实际 38–40% | 一 | B-一 | 同 S0.6-7：T_trim_skill_split EW5 x=10%（用限价单减仓，LMT − HOLD）；"机械减仓"指历史起点上按 x = 10% 一律减仓，不是基金经理本人的胜率；估值下限的参考数字，在第一段表后的讲者备注里（不念） |
| 20 | 卖覆盖 20–30% | 二 | B-二 | QUOTE：STRATEGY §0.7 原方案「每只 20–30%」 |
| 21 | 1–2 个月的备兑 call | 二 | B-二 | QUOTE：STRATEGY §0.7「1–2 个月」 |
| 22 | 但它的预注册检验（标准事先写定）0/4 | 二 | B-二 | CLAIM：b2_verdict 按预注册门槛现场判定满足 0 条；前一句"按'期权贵'卖只有 INTC 有正面迹象"由 CLAIM opt_exp_positive() 判定 |
| 23 | 到期时每笔 −0.41% 到 −3.08% | 三 | B-三 | 同 S0.6-2：T_trim_summary CC-HOLD@e 30 天 x=10% 五只 max/min |
| 24 | 行权价比现价高 10%（x = 10%），约 30 天 | 四 | B-四 | QUOTE：STRATEGY §3.2 B-1 表头「x = 10%，约 30 天」 |
| 25 | 到期时每笔相对持有为 −0.41%（GOOGL）到 −3.08%（LITE），五只等权 −1.81% | 四 | B-四 | 同 S0.6-2（含 EW5） |
| 26 | R1（被行权后立即买回）为 −0.60% 到 −18.33% | 四 | B-四 | 同 S0.6-2：B1_uncond_summary E_tot_R1_bid 五只 max/min；"计到到期后一年"核对 §3.2「计量到到期后 252 个交易日」 |
| 27 | R0（等回落到行权价再买回）为 −4.56% 到 −93.47% | 四 | B-四 | 同 S0.6-2：E_tot_R0_bid |
| 28 | 只计已满一年的样本；部分置信区间跨 0 | 四 | B-四 | CLAIM：B1 五只 R0/R1 的 ci_hi 有正有负（B1 为 complete-case） |
| 29 | 30 天 IV（期权价格隐含的波动率）减随后 21 个交易日的实际波动 | 四 | B-四 | QUOTE：STRATEGY §0.6 事实 1 原文 |
| 30 | 均值为 −3.6 到 +0.4 个波动率点 | 四 | B-四 | 同 S0.6-1：signals_daily vrp_expost 均值 min/max；"定价公允卖方仍亏"的机制见 STRATEGY §2.2 漂移与尾部项 |
| 31 | INTC 预注册检验 0/4 | 四 | B-四 | CLAIM：b2_verdict |
| 32 | 全期累计超额 −34.27%（占起始被覆盖市值） | 四 | B-四 | A_summary H1 cum_excess_pct（2 位） |
| 33 | 为正的概率 35% | 四 | B-四 | A_summary H1 p_boot_pos 取整（C 表为 34.8%） |
| 34 | 要求 90% | 四 | B-四 | QUOTE：STRATEGY §3.2 B-2 表「≥ 90%」 |
| 35 | 对 460 个规格做数据挖掘校正后，p 值 0.453 | 四 | B-四 | D_spa_rc arith block 63 的 N 与 p_spa_c（同 S0.6-4、RF2-12）；"表现最好的那个规格，其领先也可能只是运气"是 SPA 的含义 |
| 36 | 门槛 0.10 | 四 | B-四 | QUOTE：STRATEGY §0.6 事实 4「0.10 的门槛」 |
| 37 | 11 只半导体同业，只有 1 只为正 | 四 | B-四 | 同 S0.6-4：E_peers_summary H1/week_first/bs/own |
| 38 | 3.6–5.2 倍（INTC 2.2 倍） | 四 | B-四 | 同 S0.6-5：B_breach_reentry_censor ratio_R0_over_R1_cc（只用价格的月化盈亏平衡权利金之比） |
| 39 | x = 10%、约 1 个月，六只含 TSM | 四 | B-四 | QUOTE：STRATEGY §3.2 Phase A 表头「（x = 10%，T = 21 个交易日，占股价）」；"六只含 TSM"由 CLAIM 判定（MAIN6 在该表均有值）；口径写在第 3 条下的讲者备注（不念），口播只说"与第一条口径不同，不能互相换算" |
| 40 | 真实报价回测：五只全负 | 四 | B-四 | CLAIM：五只到期时点、R1、R0 全 < 0（无数字，列此行以示判定） |
| 41 | 半年后能对约 87–88% 以上 | 五 | B-五 | 同 B-一 的 rebuy_need |
| 42 | 合计占 13F 申报组合 24.1% | 五 | B-五 | 同 S0.6-1：五只 pct_of_fund 之和 |
| 43 | TSM 2020-12 之后没有真实期权历史 | 五 | B-五 | QUOTE：STRATEGY §3.5 原文 |
| 44 | 前推 ≥ 24 个月 | 五 | B-五 | QUOTE：STRATEGY §7.4 |
| 45 | ≥ 16 笔 | 五 | B-五 | QUOTE：STRATEGY §7.4「已结束交易 ≥ 16 笔」（讲者备注中的其余门槛） |
| 46 | 覆盖 ≥ 6 次财报 | 五 | B-五 | QUOTE：STRATEGY §7.4（讲者备注中的其余门槛） |
| 47 | 42 个交易日涨 ≥ 25% | 五 | B-五 | QUOTE：STRATEGY §7.4「42 个交易日涨幅 ≥ +25%」（讲者备注；口播为"须经历大涨行情且每一次都守住回撤"） |
| 48 | 每一次这样的行情中回撤 ≤ 被覆盖部分的 10% | 五 | B-五 | QUOTE：STRATEGY §7.4「这样的区间中，相对持有的最大回撤都 ≤ slice（被覆盖的那部分持仓）价值的 10%」（原文"每一个"区间，不是"至少一次"） |
| 49 | 为正的概率 ≥ 90% | 五 | B-五 | QUOTE：STRATEGY §7.4「P(累计超额 > 0) ≥ 0.90」 |
| 50 | 首期 ≤ 该股持仓的 10%，且 ≤ 净值的 1% | 五 | B-五 | QUOTE：STRATEGY §7.4「首期实盘规模 ≤ 该股持仓的 10%，且 ≤ 基金净值的 1%」（讲者备注；完整门槛见 §7.4） |
| 51 | 目前没有任何假设在前推 | 五 | B-五 | QUOTE：STRATEGY §7「当前没有任何假设在运行」（无数字） |
| 52 | 拿到 TSM 2021 年后的期权数据 | 五 | B-五 | QUOTE：STRATEGY §5.3「TSM 取得 2021 年后的期权历史数据」 |
| 53 | 10 月第一周 | 六 | B-六 | QUOTE：STRATEGY §0.2 持续执行第 2 条 |
| 54 | 在 30,013 个历史起点上 | A | B-A | 同 S0.6-6：T_trim_detail 五只行数 |
| 55 | 五只等权 −0.32% 到 +0.27% | A | B-A | 同 S0.6-6：EW5 CC-LMT@e 6 组合 min–max |
| 56 | 1.6–1.7 倍 | A | B-A | 同 S0.6-6：p_lmt_fill ÷ p_cc_assign |
| 57 | 合格区：约 60 天、行权价 +8% 或 +10%、不跨财报 | A | B-A | QUOTE：STRATEGY §6.3「合格区：60 天，x = 8% 与 10% 两档，不跨财报」 |
| 58 | LOC 相对 call 的均值为 NVDA +3.26%、MU +11.92%、GOOGL +0.69% | A | B-A | 同 S0.6-6：T_trim_loc_call_year_ew_summary full_sample_mean |
| 59 | NVDA、MU 的置信区间不含 0 | A | B-A | 独立季度块 bootstrap 下限 > 0 的名字（同 S6.3-LOC 的 loc_boot_ci） |
| 60 | call 胜出的比例为 NVDA 53%、MU 59%、GOOGL 74% | A | B-A | 同 S6.3-LOC：full_sample_call_win |
| 61 | 按年等权后方向不变：NVDA +3.50%、MU +9.99%、GOOGL +0.29% | A | B-A | 同 S6.3-yearEW：year_ew_mean |
| 62 | MU 的幅度主要来自 2025–26 | A | B-A | CLAIM：T_trim_loc_call_by_year MU 年均值最大的两年为 2025、2026，且两年之和大于其余年份之和 |
| 63 | GOOGL 只有 4/8 年为正、剔除 2025 年即为 −0.26% | A | B-A | 同 S6.3-yearEW |
| 64 | 到期后 63、126 个交易日，call 相对 GTD 领先 +2.96% 到 +8.00% | A | B-A | 同 S6.3-hold：EW5 CC-LMT x=10% 30/60 天 e+63/e+126 均值 min–max |
| 65 | 置信区间都不含 0 | A | B-A | CLAIM：上述 4 格 ci_lo 全 > 0 |
| 66 | 正确率需约 81–83%，半年后需约 89%。历史样本里实际到期时 61–72%，半年后 38–40% | A | B-A | 同 S0.6-7 |
| 67 | x = 10%，约 30 天，真实 bid；每笔 | B | B-B | QUOTE：STRATEGY §3.2 B-1 表头 |
| 68 | 含 2025-08 之后的起点 | B | B-B | CLAIM：T_trim_detail 五只 30 天 x=10% 的最晚起点晚于 B_breach_reentry_censor last_start_cc（2025-08-25），即"到期时"一列不是 complete-case；其余列来自 B-1，为 complete-case（STRATEGY §3.2 表注） |
| 69 | 31% | B | B-B | 表格 NVDA 行第 2 列（同 S3.2-B1：P_assigned） |
| 70 | 1.88% | B | B-B | 表格 NVDA 行第 3 列（同 S3.2-B1：E_prem_bid） |
| 71 | −1.41% | B | B-B | 表格 NVDA 行第 4 列（同 S3.2-B1：CC-HOLD@e） |
| 72 | −5.26% | B | B-B | 表格 NVDA 行第 5 列（同 S3.2-B1：E_tot_R1_bid） |
| 73 | −23.46% | B | B-B | 表格 NVDA 行第 6 列（同 S3.2-B1：E_tot_R0_bid） |
| 74 | 19% | B | B-B | 表格 GOOGL 行第 2 列（同 S3.2-B1：P_assigned） |
| 75 | 0.50% | B | B-B | 表格 GOOGL 行第 3 列（同 S3.2-B1：E_prem_bid） |
| 76 | −0.41% | B | B-B | 表格 GOOGL 行第 4 列（同 S3.2-B1：CC-HOLD@e） |
| 77 | −0.60% | B | B-B | 表格 GOOGL 行第 5 列（同 S3.2-B1：E_tot_R1_bid） |
| 78 | −4.56% | B | B-B | 表格 GOOGL 行第 6 列（同 S3.2-B1：E_tot_R0_bid） |
| 79 | 33% | B | B-B | 表格 MU 行第 2 列（同 S3.2-B1：P_assigned） |
| 80 | 1.65% | B | B-B | 表格 MU 行第 3 列（同 S3.2-B1：E_prem_bid） |
| 81 | −2.51% | B | B-B | 表格 MU 行第 4 列（同 S3.2-B1：CC-HOLD@e） |
| 82 | −8.22% | B | B-B | 表格 MU 行第 5 列（同 S3.2-B1：E_tot_R1_bid） |
| 83 | −46.25% | B | B-B | 表格 MU 行第 6 列（同 S3.2-B1：E_tot_R0_bid） |
| 84 | 22% | B | B-B | 表格 INTC 行第 2 列（同 S3.2-B1：P_assigned） |
| 85 | 1.25% | B | B-B | 表格 INTC 行第 3 列（同 S3.2-B1：E_prem_bid） |
| 86 | −1.66% | B | B-B | 表格 INTC 行第 4 列（同 S3.2-B1：CC-HOLD@e） |
| 87 | −0.87% | B | B-B | 表格 INTC 行第 5 列（同 S3.2-B1：E_tot_R1_bid） |
| 88 | −5.19% | B | B-B | 表格 INTC 行第 6 列（同 S3.2-B1：E_tot_R0_bid） |
| 89 | 34% | B | B-B | 表格 LITE 行第 2 列（同 S3.2-B1：P_assigned） |
| 90 | 1.81% | B | B-B | 表格 LITE 行第 3 列（同 S3.2-B1：E_prem_bid） |
| 91 | −3.08% | B | B-B | 表格 LITE 行第 4 列（同 S3.2-B1：CC-HOLD@e） |
| 92 | −18.33% | B | B-B | 表格 LITE 行第 5 列（同 S3.2-B1：E_tot_R1_bid） |
| 93 | −93.47% | B | B-B | 表格 LITE 行第 6 列（同 S3.2-B1：E_tot_R0_bid） |
| 94 | 32% | B | B-B | 表格 TSM 行第 2 列（同 S3.2-B1：P_assigned） |
| 95 | 0.66% | B | B-B | 表格 TSM 行第 3 列（同 S3.2-B1：E_prem_bid） |
| 96 | −1.54% | B | B-B | 表格 TSM 行第 4 列（同 S3.2-B1：CC-HOLD@e） |
| 97 | −2.87% | B | B-B | 表格 TSM 行第 5 列（同 S3.2-B1：E_tot_R1_bid） |
| 98 | −18.38% | B | B-B | 表格 TSM 行第 6 列（同 S3.2-B1：E_tot_R0_bid） |
| 99 | TSM（仅 2019–20） | B | B-B | QUOTE：STRATEGY §3.2 B-1 表 TSM 行 |
| 100 | 计入 2025-08 之后开始 | B | B-B | CLAIM：B_breach_reentry_censor x=10%、T=21 六只 last_start_cc 唯一值 2025-08-25 |
| 101 | 按 2026-09-25 盯市。此时 R0 更负的是 INTC −14.71%、MU −61.12%。略好的是 NVDA −18.53%、GOOGL −3.88%、LITE −90.96% | B | B-B | 同 S3.2-B1-cens：B1_censor_km E_tot_R0_bid_cens；更负/略好 = 相对 B1 E_tot_R0_bid；盯市日 = prices_close 最后一日 |
| 102 | R0 的置信区间在 MU、INTC、LITE 跨 0；R1 只有 INTC 跨 0 | B | B-B | B1_uncond_summary uncond x=10% 30 天：ci_lo < 0 < ci_hi 的名字 |
| 103 | 只有盈亏平衡的 2–22%（R0）或 9–59%（R1） | B | B-B | 同 RF2-8：B1_vs_phaseA_BE bid_over_BE_*_own |
| 104 | （30 与 60 天合计） | B | B-B | CLAIM：该 CSV 的 target_dte 恰为 30、60 |
| 105 | IV 百分位 ≥ 80 | C | B-C | QUOTE：STRATEGY 附录 C「主假设（IV 百分位 ≥ 80）」（预注册 iv30_pct_252obs ≥ 80） |
| 106 | 卖行权价 +10%、约 60 天的 call | C | B-C | A_summary H1 x、target_dte |
| 107 | 全期相对持有的超额 > 0 | C | B-C | QUOTE：STRATEGY §3.2 B-2 表 C1 要求 |
| 108 | bootstrap 为正的概率 ≥ 90% | C | B-C | QUOTE：STRATEGY §3.2 C2 要求 |
| 109 | SPA p < 0.10，且过拟合概率 < 0.5 | C | B-C | QUOTE：STRATEGY §3.2 C3 要求 |
| 110 | 同业至少一半为正，且中位 > 0 | C | B-C | QUOTE：STRATEGY §3.2 C4 要求「同业至少一半为正且中位为正」 |
| 111 | −34.27% V0（年化 −3.00 个百分点） | C | B-C | 表格 C1 行结果列（同 S3.2-B2） |
| 112 | 34.8% | C | B-C | 表格 C2 行（p_boot_pos，1 位） |
| 113 | SPA p 0.453；过拟合概率 0.194 | C | B-C | 表格 C3 行（D_spa_rc、D_pbo） |
| 114 | 11 只中 1 只为正，中位 −279% V0 | C | B-C | 表格 C4 行（E_peers_summary） |
| 115 | 在 460 个规格里挑最优 | C | B-C | D_spa_rc N |
| 116 | 期末财富为持有的 0.835 倍 | C | B-C | A_summary H1 W_T（3 位） |
| 117 | 前 21 笔累计领先 +79.5% V0 | C | B-C | 同 S0.6-5：A_daily_H1.excess ÷ V0，第 22 笔开仓前一日 |
| 118 | 第 22 笔以 49 美元行权价卖出，4 月在 82.54 被行权 | C | B-C | A_ledger_H1 最后一行 strike、settle_date 月份、close_exp（同 RF2-12） |
| 119 | 之后没有回到 49 | C | B-C | CLAIM：A_ledger_H1 最后一行 reentry_date 为空、wait_censored = 1（cash_wait_days = 106，见 RF10.6） |
| 120 | 含未回来样本的估计：NVDA 59.3%、GOOGL 63.9%、TSM 62.0%；MU 74.4%、INTC 80.9%、LITE 68.2%。只计已满一年的样本：57.7%、61.8%、60.8%；83.1%、93.1%、74.7% | D | B-D | 同 S2.3-2：B_breach_reentry_censor P_re252_km（Kaplan–Meier，计入至今未回补的样本）与 P_re252_cc（complete-case） |
| 121 | −70%（GOOGL）到 −732%（LITE） | D | B-D | 同 S2.3-2：rel_pnl_mean_if_assigned_no_reentry |
| 122 | 六只只有 2–10%，实测回不来的概率 19–41% | D | B-D | qstar()：q* = (p/P_ass + g)/(g + L)，B_breach_reentry_summary x=10%、T=21；实测 = 1 − P_re252_km |
| 123 | 含未满一年的样本时，R0 打平所需权利金是立即买回的 3.4–4.5 倍（INTC 2.3 倍） | D | B-D | 同 S0.6-5：ratio_R0_over_R1_cens（分子 R0、分母 R1 都含未满一年的样本，讲稿写明"这里 R1 也含未满一年的样本"） |
| 124 | NVDA 每月需要收到股价 23.87% 的权利金才打平，TSM 7.57%，MU 23.09%（只计已满一年的样本）。含未满一年的样本时为 21.13%、7.18%、34.51% | D | B-D | 同 RF2-1：B2 R0 BE_monthly；含未满一年 = censor be_R0_cens_nonoverlap |
| 125 | 参考权利金只有 2.2%、1.1%、2.4% | D | B-D | 同 RF2-1：bs_rv_premium_monthly |
| 126 | 等回落占代价的 72%–81%（含未满一年的样本时 70–78%） | D | B-D | 同 RF2-2：share_from_wait_cc / _cens |
| 127 | NVDA/MU/TSM 的盈亏平衡权利金降到 6.66%/6.31%/2.11% | D | B-D | 同 RF2-2：B2 R1 BE_monthly（只计已满一年的样本，讲稿已注明；与上一条含未满一年的倍数口径不同） |
| 128 | 参考权利金的 3.0/2.6/2.0 倍 | D | B-D | 同 RF2-2：BE_over_BS |
| 129 | 快照日 2026-09-25 | E | B-E | QUOTE：STRATEGY §12「数据截至 2026-09-25 收盘」 |
| 130 | IV/RV20 大于 1 的有 7 只 | E | B-E | 同 S12.1：snapshot_windows iv_over_rv20 > 1 的个数 |
| 131 | TSM 1.15、INTC 1.04、MU 1.21、NBIS 1.13；GOOGL 1.20、CBRS 1.05、HBM 1.07 | E | B-E | 同 S12.1：snapshot_windows iv_over_rv20 > 1，按行序（前 4 只后以分号断句） |
| 132 | 按 RV63 全部小于 1 | E | B-E | CLAIM：K_state_snapshot 十只 iv_over_rv63 最大值 < 1 |
| 133 | IV/RV63 0.57–0.97 | E | B-E | 同 S2.3-3 |
| 134 | 最近 20、63 个交易日的已实现波动 | E | B-E | QUOTE：STRATEGY §12.1 表注「最近 20、63 个日对数收益」 |
| 135 | TSM、INTC、MU 的 30 天 IV 含财报；GOOGL 部分含（约 57%） | E | B-E | 同 S12.1：event_var_weight_in_iv30 |
| 136 | IV 在自身历史中的百分位：NVDA 0、LITE 4、MU 15、GOOGL 35、INTC 63 | E | B-E | 同 S12.1：iv30_pct，按值升序 |
| 137 | 唯一的正面数字 +366 美元 | 问1 | B-问1 | codex_intc_replay_replication：codex_json、codex_trunc、main_variant 的 relative_dollars（同 RF10.6） |
| 138 | 2025-04-12 之后只有 10 个 INTC 期权链文件（我们有 361 个） | 问1 | B-问1 | dolthub_chain_filecount_compare INTC：codex_files_from_2025_04_12、ours_files_from_2025_04_12 |
| 139 | 同一规则的 24 个参数变体全部为负 | 问1 | B-问1 | CLAIM：ours_full 24 行 relative_dollars 全 < 0 |
| 140 | 主变体 −9,741 美元（相对期末持有 −19.12% | 问1 | B-问1 | ours_full main_variant：relative_dollars（千分位）、relative_pct_terminal_buyhold（2 位）；分母是期末持有，与预注册检验的"占起始被覆盖市值"不同 |
| 141 | 按 RV20 看有 7/10 偏贵，按 IV/RV63 0.57–0.97 则全部不贵 | 问2 | B-问2 | 同 S2.3-3 |
| 142 | TSM、INTC、MU 的 30 天 IV 含财报，GOOGL 部分含（约 57%） | 问2 | B-问2 | 同 B-E（限 IV/RV20 > 1 的名字） |
| 143 | 触发日 57–84% 在财报前 30 日内 | 问2 | B-问2 | 同 RF2-10：B1_conditional_grid earn30_share |
| 144 | 财报前卖 30 天 call、反应日买回 | 问2 | B-问2 | QUOTE：STRATEGY §3.3「财报前卖 30 天 call，反应日买回」 |
| 145 | 共 121–129 次事件 | 问2 | B-问2 | R2_steelman_results test E"全部事件"三档（x = 10/15/20%）的 n min–max |
| 146 | 每次相对持有 −0.55% 到 −0.25%（x = 10% 到 20%） | 问2 | B-问2 | R2_steelman_results test E"全部事件" x = 10% 与 20% 的 mean（与 STRATEGY §3.3 一致；复盘探索，不是预注册检验） |
| 147 | 按中间价约 0 | 问2 | B-问2 | CLAIM：R2_steelman_results 三档 mid-to-mid 均值绝对值 < 0.1%（STRATEGY §2.2 为 −0.09% 到 +0.09%） |
| 148 | 最差一次 −18.9%（NVDA） | 问2 | B-问2 | R2_steelman_event_trades pnl 最小值（1 位）与其 ticker |
| 149 | IV/RV ≥ 1.2、IV 百分位 ≥ 80 | 问3 | B-问3 | QUOTE：RF §2 第 8 条「IV 相对已实现波动 ≥1.2、IV 百分位 ≥80」；"没有翻正"另由 CLAIM 判定 |
| 150 | INTC 预注册 0/4 | 问3 | B-问3 | CLAIM：b2_verdict |
| 151 | 0/4 是不是说明一定亏 | 问4 | B-问4 | CLAIM：b2_verdict |
| 152 | 不是，0/4 说明证明不了它跑赢持有 | 问4 | B-问4 | CLAIM：b2_verdict |
| 153 | 全期累计超额 −34.27%（占起始被覆盖市值），为正的概率 34.8% | 问4 | B-问4 | 同 S3.2-B2 |
| 154 | 前推 ≥ 24 个月等 | 问4 | B-问4 | QUOTE：STRATEGY §7.4 |
| 155 | 权利金每月约为被覆盖市值的 0.5–1.9% | 问5 | B-问5 | B1_uncond_summary E_prem_bid 五只 min–max（1 位） |
| 156 | 平均每笔到期时跑输持有 0.41–3.08% | 问5 | B-问5 | 同 S0.6-2（绝对值） |
| 157 | IV 百分位 ≥ 80 时卖 | 问5 | B-问5 | QUOTE：STRATEGY 附录 C「主假设（IV 百分位 ≥ 80）」：被回测的是只按"期权贵"卖的 H1，不含估值条件 |
| 158 | 卖 +10%、约 60 天的 call | 问5 | B-问5 | A_summary H1 x、target_dte |
| 159 | 按当前 13F 股数的 25% 回测 | 问5 | B-问5 | QUOTE：RF §10.6「覆盖 25%」（H1 规格 SH0 = 13F 股数 × 0.25） |
| 160 | 2020-02 至 2026-09 全期累计少赚约 785 万美元，约为 13F 申报总市值（06-30）的 0.5% | 问5 | B-问5 | 起止 = A_daily_H1 首尾日期的年月；A_summary H1 V0 × cum_excess_pct；÷ 13F 申报总市值（06-30）（value_13f_usd ÷ pct_of_fund）；同 S0.8-1 美元口径 |
| 161 | 若假设 INTC 始终占组合 11.66%，年化约 −0.09 个百分点 | 问5 | B-问5 | 同 S0.8-1：A_summary H1 ann_excess_pct × 25% × INTC pct_of_fund（2 位） |
| 162 | NVDA 20% 的触及即卖减仓 | 问5 | B-问5 | QUOTE：STRATEGY §0.8「NVDA 20% 的触及即卖减仓」（草案不允许触及即卖用 call，故为量级上限） |
| 163 | 约 2,937 万美元 | 问5 | B-问5 | 同 S0.8-2 |
| 164 | 相对 GTD 的历史点估计 +1.11–1.31% | 问5 | B-问5 | 同 S0.8-2：T_trim_rule_matrix NVDA 60 天 ein=0 CC-LMT（限价单即 GTD）x=8%/10% 均值 |
| 165 | 约 30–40 万美元 | 问5 | B-问5 | 同 S0.8-2 |
| 166 | 约为 13F 申报组合的 2 个基点 | 问5 | B-问5 | 同 S0.8-2 |
| 167 | 这个门槛只有 2–10%，实测回不来的概率是 19–41% | 问7 | B-问7 | 同 B-D 的 qstar()（PLAN OPT-12）；公式在讲者备注 |
| 168 | 第 22 笔一笔抹掉了前 21 笔累计 +79.5%（占起始被覆盖市值）的领先 | 问7 | B-问7 | 同 S0.6-5 |
| 169 | NVDA 在 2023–2024 为 51.30%，MU 在 2025 至今为 179.80%（MU 含未满一年的样本） | 问8 | B-问8 | 同 RF2-3：B_breach_reentry_regime，R0（等回落买回）的月化盈亏平衡权利金；MU 为 breakeven_monthly_censored |
| 170 | 06-22 至 07-29 SOXX 跌 29% | 问8 | B-问8 | prices_close SOXX 2026 年起最大回撤的峰谷日与跌幅 |
| 171 | 一个月期权利金只有 0.5–1.9% | 问8 | B-问8 | 同 B-问5 权利金 |
| 172 | （2020–23 年 52–57%），2025 年起 94–96% | 问9 | B-问9 | dolthub_chain_coverage_by_year 五只主名 coverage_raw |
| 173 | 到期后 63、126 个交易日 call 相对 GTD 领先 +2.96% 到 +8.00% | 问10 | B-问10 | 同 S6.3-hold |
| 174 | GTD 须穿价 0.5% 才成交 | 问10 | B-问10 | QUOTE：STRATEGY §6.3「限价单须穿价 0.5% 才成交」（触及即卖的限价单即 GTD） |
| 175 | 五只等权 60 天 8% 不跨财报时，call 相对 GTD 变得显著 | 问10 | B-问10 | QUOTE：STRATEGY §6.3「五只等权 60 天 8% 不跨财报变为 call 显著」（触及即卖对照） |
| 176 | call 胜出的比例 53–74% | 问10 | B-问10 | 同 S6.3-LOC：full_sample_call_win 三只 min–max（有条件减仓，对照 LOC） |
| 177 | TSM 占 13F 申报组合 32.50%（占研究的十只 52%） | 问12 | B-问12 | portfolio_weights TSM pct_of_fund 与 weight（十只内归一）；RF §2 第 11 条的"权重 52%"即后者 |
| 178 | 2020-12 之后没有真实期权历史 | 问12 | B-问12 | QUOTE：STRATEGY §3.5 |
| 179 | 2019–20 的 172 天 | 问12 | B-问12 | 同 RF2-11：S_signal_stats TSM n |
| 180 | 在真实报价回测中全负（到期 −1.54%、R1 −2.87%、R0 −18.38%） | 问12 | B-问12 | 同 S3.2-B1 的 TSM 行；CLAIM 三项全 < 0 |
| 181 | 五只与 11 只同业一致 | 问12 | B-问12 | 同 S0.6-4 同业数 |
| 182 | 按满足准入条件的期权合约，减 10% 需 19 个交易日、占未平仓量 27.9%，价差 8.2–10.5% | 问12 | B-问12 | 同 S6.5-cap、S6.5-misc 的 TSM（Cboe 2026-09-27 链现场重算） |
| 183 | TSM 2019–20 年 60 天 call 略优于限价单，但样本 1.6 年，不可外推 | 问12 | B-问12 | QUOTE：STRATEGY §4.2 TSM 行原文 |

## 结构（51 行）
| # | 讲稿中的文字 | 段落 | 锚点 | 说明 |
|---|---|---|---|---|
| 184 | 2026-09-29 | 标题 | 结构 | 汇报日：用户 2026-09-28 定为 24 小时后 |
| 185 | 10 分钟讲 + 5 分钟问 | 路线 | 结构 | 时长（OPT-12）；合计由 briefing-spec 检查 |
| 186 | 25 分钟 = 10 分钟的全部内容 | 路线 | 结构 | 时长 |
| 187 | 各 3 分钟 | 路线 | 结构 | 时长 |
| 188 | 10 分钟路线 | 路线 | 结构 | 时长 |
| 189 | 25 分钟路线 | 路线、展开 | 结构 | 时长 |
| 190 | 0.5 分钟 | 路线 | 结构 | 时长（开场、六） |
| 191 | 3 分钟 | 路线 | 结构 | 时长（"各 3 分钟"） |
| 192 | 1 分钟 | 路线 | 结构 | 时长（二、三） |
| 193 | 3.5 分钟 | 路线 | 结构 | 时长（一） |
| 194 | 1.5 分钟 | 路线 | 结构 | 时长（五） |
| 195 | 2 分钟 | 路线 | 结构 | 时长（四） |
| 196 | STRATEGY §0.2 | 一 | 结构 | 章节引用（xref-BRIEFING 检查） |
| 197 | STRATEGY §6.1 | 一 | 结构 | 章节引用（估值下限的原话与范围） |
| 198 | 13F | 一、六、问11、纪律 | 结构 | 申报表名 |
| 199 | STRATEGY §2.5 | 三 | 结构 | 章节引用 |
| 200 | max(S_T − K, 0) | 三 | 结构 | 公式 |
| 201 | 1. **真实报价回测 | 四 | 结构 | 列表序号 |
| 202 | 2. **INTC 预注册检验 | 四 | 结构 | 列表序号 |
| 203 | 3. **R0 等回落 | 四 | 结构 | 列表序号 |
| 204 | R0 | 四、B、D、问8 | 结构 | 规则名（被行权后等回落到行权价再买回） |
| 205 | R1 | B、D | 结构 | 规则名（被行权后到期立即买回） |
| 206 | STRATEGY §7.4 | 五 | 结构 | 章节引用 |
| 207 | 模式 2 | 问3 | 结构 | STRATEGY 的模式编号（问3 写作"草案称模式 2"，先用白话说明） |
| 208 | STRATEGY §0.6 事实 6、7；§6.3 | A | 结构 | 章节引用 |
| 209 | STRATEGY §3.2 | B | 结构 | 章节引用 |
| 210 | RF §10 | C | 结构 | 章节引用 |
| 211 | V0 | C、纪律 | 结构 | 记号：起始被覆盖市值（C 段标题处定义） |
| 212 | H1 | C | 结构 | 假设名 |
| 213 | C1 | C | 结构 | 标准名 |
| 214 | C2 | C | 结构 | 标准名 |
| 215 | C3 | C | 结构 | 标准名 |
| 216 | C4 | C | 结构 | 标准名 |
| 217 | STRATEGY §2.3；RF §2 第 1、2 条 | D | 结构 | 章节引用 |
| 218 | 超过 100% 即一年后股价已涨到卖出时的两倍以上 | D | 结构 | 定义：代价占卖出时股价 S0，亏损 ≈ (S_H − K)/S0 > 1 即 S_H > K + S0 > 2·S0 |
| 219 | STRATEGY §12.1 | E | 结构 | 章节引用 |
| 220 | RV20 | E、问2、纪律 | 结构 | 指标名（最近 20 个交易日已实现波动） |
| 221 | RV63 | E、纪律 | 结构 | 指标名 |
| 222 | RF §10.6；PLAN §0 | 问1 | 结构 | 章节引用 |
| 223 | IV/RV20 > 1 | 问2 | 结构 | 定义：比值分界 |
| 224 | STRATEGY §12.1、§12.3、§3.3；RF §2 第 10 条 | 问2 | 结构 | 章节引用 |
| 225 | STRATEGY §3.5 | 问3 | 结构 | 章节引用 |
| 226 | RF §10.1；STRATEGY §3.5、§7.1、§7.4 | 问4 | 结构 | 章节引用 |
| 227 | STRATEGY §0.8；RF §10.1、§10.6 | 问5 | 结构 | 章节引用 |
| 228 | STRATEGY §10.1、§0.3 | 问6 | 结构 | 章节引用 |
| 229 | STRATEGY §2.3、§0.6 事实 5；RF §10.3；PLAN OPT-12 | 问7 | 结构 | 章节引用 |
| 230 | RF §2 第 3 条；STRATEGY §2.4、§5.3 | 问8 | 结构 | 章节引用 |
| 231 | STRATEGY §3.5、§11.5 | 问9 | 结构 | 章节引用 |
| 232 | STRATEGY §6.3 | 问10 | 结构 | 章节引用 |
| 233 | STRATEGY §6.1、§11.4、§11.6 | 问11 | 结构 | 章节引用 |
| 234 | RF §2 第 11 条、§10.5；STRATEGY §4.2、§14 | 问12 | 结构 | 章节引用 |
