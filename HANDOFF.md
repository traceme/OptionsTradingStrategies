# 交接：当前状态

**本文件只保留一份当前状态。** 更新时直接改写对应段落，不要在文件开头追加新的"最新"段。已确认的用户决定和禁止事项见 `CLAUDE.md`，不在这里重复。

最近更新：2026-11-28。最近一次全量核查 `research/logs/run_all_verify_20260928_123513/summary.json`，16 步全部通过（含切换前基线核对）；本轮快速核查见 `research/logs/run_all_verify_20261128_*/summary.json`，以最后一次记录为准。`--quick` 跳过旧阶段 verify_tests；已接入本周六只双方法、最终卡、周更完整性与历史隔离核查。当前周更另跑 `src/cc14/sell/tests/`，以及本期新增的来源、财报、回归主规格、历史归档与最终卡回归测试。估值复核整组回归用 `src/cc14/sell/recheck/tests/run_weekly_tests.py`；其中历史 `test_method.py` 已被封存签名，周更版本继承其通用测试，不对该目录直接 discover。

## 1. 当前状态
- **原始总回报研究结论（历史研究，不是当前周更执行目标）**：默认不卖 call。减仓用股票订单：触及即卖挂 GTD，有条件减仓挂 LOC，权重类和风险类减仓由风控发起、算法卖出。"期权贵"这条线在所有可检验的名字上都已关闭：B-1 五只全负；B-2 的 INTC 预注册检验满足 0/4 条（RF §9、§10）。
- **汇报讲稿 `research/BRIEFING.md`**（2026-09-29 汇报）已完成：150 行，10 分钟与 25 分钟两条路线，12 条追问。经过两轮各两位独立审阅和一轮修改后复核；每个数字都登记在 `research/strategy/briefing_numbers.md`，由 `verify_doc_numbers.py` 自动对账。
- **策略文档 v5.1**（2026-09-28）是草案，基金经理、风控、合规都还没有签字。v5.1 相对 v5 的改动见附录 E（IV 主表切换、FOMC 与 NVDA 日期、§0.8 的分母与"原方案"说法）。v5 在 v4 基础上按 Codex 对照做了修订：
  - 条件①改为"判断会继续上涨时必须用 LOC"；
  - 补充订单"在途"的定义；
  - 删失与 KM 口径进入主表述；
  - §12 的"期权贵不贵"按 RV20 和 RV63 分口径表述；
  - 新增消融矩阵、治理条款和估值说明模板。
  - 修订清单见附录 E 的 v5 行。
- **优化计划 `research/codex_review/PLAN.md`**：OPT-01 至 OPT-11 已完成。OPT-12 完成了脚本路径可移植和来源存档（`data/sources/2026-09-28/`），其余各项要等触发条件（见 §3）。
- **输入已冻结**：现行清单由 `research/manifests/CURRENT` 指定，为 `inputs_2026-09-28_snapshot-first.json`（13,727 个文件）。`inputs_2026-09-28.json` 是切换前的基线记录，核查会证明两者只差 IV 主表的两个文件。数据脚本已加防覆盖；DoltHub 采集树的 `_COMPLETE.json` 是事后补写的。
- **IV 主表已切换为"真实快照优先"**（2026-09-28，用户决定）：2026-09-25 的 12 行改用 Cboe 快照。在对照副本里重跑全部下游证明，回测、预注册检验、执行研究的输出逐字节不变。为此修了 `capacity_snapshot.py` 的百分位门槛，并让 `build_signals.py` 排除快照行。记录见 `research/manifests/switch_impact_2026-09-28/README.md`。
- **git**：本地仓库，2026-09-28 建立。tag `v5-baseline` 是切换前的状态。原始采集树 `data/options/iv_history/raw/` 不进仓库，它的字节由冻结清单逐文件记录。
- **冻结历史输入的已知遗留，都不影响原研究结论**：
  - 冻结时 NVDA 下次财报 11-17 不是已确认日期（本期 cc14-sell 已按新公司公告确认，未改历史冻结文件）。截至 09-28 NVIDIA 还没公布（上季在电话会前约 4 周公告），但冻结输入 `data/earnings_dates.csv` 把它标成 confirmed=True。文档已改为估算；这个标记只影响 `capacity_snapshot.py` 写出的文字标签，不进任何计算。改 CSV 属于改写冻结输入，留到 NVIDIA 公告后按正式日期一起改。过去三年推算为 11-17 或 11-18，都早于 11-20 到期，§12 的结论不变。
  - `data/market_caps.csv` 的 `shares_outstanding` 列实际只是主类股，GOOGL、CBRS 约差 2 倍。`src/03_market_caps.py` 已改列名并新增 `implied_shares`，但这个 CSV 属于冻结输入，没有重新生成。下游没有读取这一列（`research/phaseA/E_market_caps_check.csv`）。

- **新方案：高估四只的备兑 call**（2026-09-28，用户坚持执行）：`research/STRATEGY_CC_OVERVALUED.md` v0.3 草案，由 `src/cc_overvalued/options/build_strategy_doc.py` 从模板生成（改模板，不要手改文档）。第一步采用用户给的估值结论（高估 INTC、NBIS、LITE、CBRS）；第二步逐合约算盈亏平衡预期收益 μ*，"更划算"且通过报价、价差、容量过滤时选年化 bid 收益最高的合约。
  - 09-25 报价下的结果：研究默认口径（σ_P、情景 (2)、跳空平移）四只都没有合约通过；改用平值 IV（IVc）时 INTC 11-20 K140、NBIS 11-20 K300、CBRS 11-20 K260 薄利通过；改用行权价自身 IV（IVk、IVkd）后一张都不通过。结果取决于用户待定的 D1（波动率口径）、D3（g）、D10（门槛情景）、D8（跳空平移），见文档 §0.5。
  - 历史检验（`research/cc_overvalued/gate/GATE_TEST.md`）：INTC、LITE 上"只在高估时卖"没有改善结果；代理门控与 12 个月动量高度重合。
  - 执行事实（`research/cc_overvalued/FACTS.md`）：容量只允许 11-20 月度到期；INTC 覆盖 20% 需 2,721 张；CBRS 锁定协议禁止就锁定股卖期权，须合规确认股份来源（D7）。
  - 数字对账 `src/cc_overvalued/verify_cc_doc.py` 已接入 `run_all_verify.sh`。SEC 联系邮箱在 `config/sec_contact.local`（不进仓库）。

- **十四只备兑 call 研究（cc14）**（2026-09-28 晚至 09-29，用户请求：BE TEM AXTI FORM WDC ENTG MRVL MXL MU HBM INTC NBIS LITE CBRS，只做备兑 call、不用领口，建模型、解释参数、给详细方案）：方案 `research/STRATEGY_CC14.md`，由 `src/cc14/doc/build_doc.py` 从 `src/cc14/doc/template.md` 生成（改模板，不要手改）；数字登记 `research/cc14/doc_numbers.md`，由 `src/cc14/verify_cc14_doc.py` 对账，已接入 `run_all_verify.sh`。实现契约 `research/cc14/MODEL_SPEC.md` v0.3（v0.1 经理论、统计、实务三方评审，原文在 `research/cc14/review/`）。计算器 `src/cc14/calc.py`（模式 1 读本研究输入，模式 2 手工输入任意股票）。
  - 本期（09-25 收盘报价）：闸门未过，没有一只可执行；模型结论为 A、B 层"限额下达不到 20% 覆盖"5 只（INTC MU LITE MRVL WDC）、"不卖"4 只（NBIS CBRS HBM TEM）；C 层四只（BE AXTI FORM ENTG）规模不足；MXL 在 13F 无持仓。默认压力限额 25 bp 下覆盖只有 1–2.4%，要 20% 覆盖须 613 bp。σ 按 2025–26 偏差比单侧放大后，按一个最小变动价位的余量规则只剩 INTC 一张。
  - 证据：扣除事后漂移后模型 E[X] 无显著偏差（σ_P、J 尺度与实现一致）；可实现口径下被判"更划算"的合约在持仓组全期显著跑输持有，主要来自 2025–26；模型不能判断"这一期卖不卖"，只对同一时点挑行权价有弱帮助；远虚值（选约多在 26–53% 价外）没有可靠的系统性错价证据，样本偏薄。
  - 数据与修正：8 只新名字的 Cboe 链在周一盘前抓取，`fetch_chains.py` 原先把盘前现价存成 underlying_price，已改为存 09-25 收盘并从原始 JSON 重建；分析一律用 close_raw。F5 的对数偏差修正改为 Duan smearing（看过核查意见后的事后修订，前后都已报告，选择不变）。DoltHub 新抓 FORM WDC MXL ENTG 到 `data/cc14/raw/dolthub/`。yfinance 1.2.0 以浏览器指纹请求（curl_cffi impersonate），与项目既有用法相同，须在数据源法务确认时一并说明。

- **十四只"期权何时最贵"研究（cc14-rich）**（2026-09-29，用户改目标：在交易系统认可的 K 被 call 走视为减仓，不再与持股不动比较，只研究期权何时最贵、何时卖 call 最划算）：文档 `research/STRATEGY_CC14_RICH.md`，由 `src/cc14/rich/doc/build_doc.py` 从模板生成；数字登记 `research/cc14/rich/doc_numbers.md`，由 `src/cc14/rich/verify_rich_doc.py` 对账，已接入 `run_all_verify.sh`。规格 `research/cc14/rich/SPEC.md` v0.3（两方评审原文在 `research/cc14/rich/review/`）。代码 `src/cc14/rich/`（panel、signals、study、model、rule、current、score_quotes.py）。
  - 结论：按 bid 卖出平均低于对冲成本（合并 21 只 −4.98 个波动率点）；只有虚值 25–40%、7–20 天按 mid 且名字等权时满足"贵"，不稳，也不在用户期限内；预先规定的 5 个信号全部不成立，样本外打分不能排序；卖 call 对在 K 挂限价单在组层面没有可靠差别；按 2026 年的拟合，任何报价都给出"不操作"（= 在 K 挂限价单），直到 2027-01-04 重估。
  - 每日用法：`src/cc14/rich/score_quotes.py` 读基金经理从 IB 抄下的报价 CSV，输出三选一与理由代码，不抓取任何数据。
  - 已知局限：G3、G4、G1_ex、G7 事件比用实际公布日（偏向"找到信号"，主假设仍全部不成立）；DoltHub 最长约 52 天，53–70 天不判断；BE TEM AXTI HBM NBIS CBRS 没有期权历史，用借用同业模型与价格路径检验。

- **按估值卖备兑 call 的执行方案（cc14-sell），每周更新**（2026-10-03 起；用户 2026-10-10 要求每周按最新数据更新、呈现与上一期相同，见登记表）：文档 `research/CC14_SELL_PLAN.md`（模板生成，`src/cc14/sell/doc/build_doc.py`），周更基础行动卡 `research/cc14/sell/cards/cards_<本期>-final.png`（`src/cc14/sell/weekly_card.py`；如有估值修订，以以下本期修订图为准；`cards.py` 的无后缀图片只是通用诊断），数字登记 `research/cc14/sell/doc_numbers.md`，`src/cc14/sell/verify_sell_doc.py` 独立对账（已接入 `run_all_verify.sh`）。规格 `research/cc14/sell/SPEC.md` v0.4；本期总览与上次发布期变化见 `research/cc14/sell/WEEKLY_UPDATE.md`。
  - **周度流程**：本期收盘日加到 `src/cc14/sell/data.py` 的 `WEEKS` 末尾（各阶段的日期、目录、列名后缀都由它派生）；上一期主要结果先存到 `research/cc14/sell/archive/<上一期>/`；美东开盘前用 `src/cc14/data/fetch_chains.py --asof <本期>` 抓 18 只链（Cboe 的个别文件周末可能不更新，见下）；然后 `bash src/cc14/sell/run_week.sh fetch`、`bash src/cc14/sell/run_week.sh build`（含专项采用值、行动卡、文档、周更摘要与核对；优先使用已有存档，基本面阶段缺附件仍会取回，不是严格离线）。本期抓取补全入口为 `src/cc14/sell/fetch_current.py`；若公开源仍是旧链，保留原始响应，运行 `prepare_unquoted_chains.py` 清空行情并禁止选约，不得拿旧权利金冒充新报价。各抓取按期另存（SEC 快照 `data/cc14/valuation/raw/sec/snap/<本期>/`、yfinance 清单带 asof、^TNX 须覆盖本期），不复用上一期缓存。
  - **历史期 2026-10-09**（2026-10-10 生成）：按 ±10% 口径偏贵 9 只（MRVL BE LITE MXL INTC FORM AXTI ENTG TSM），合理 3 只（TEM GOOGL WDC），偏便宜 6 只。卖出名单 8 只（MXL 13F 无持股，卡片按用户告知的 2 万股另算）；ENTG 推迟开仓（11-09 投资者日，11-10 起）。TSM 本期首次偏贵：本地股口径 +10.5%，停止价只低 0.5%（约合 ADR 451.14）。规格五项综合（参考）偏贵只有 BE MRVL MXL LITE；AXTI INTC TSM 为“用户口径偏贵”（plan.py 的 verdict_src），K 的锚取本项估值合理价上沿。推荐到期多为 2026-12-18（FORM 为 11-20）；BE MRVL TSM 与 LITE 一腿的底价高于 10-09 ask。
  - FORM、HBM、TEM 的 10-09 链已于 10-11 按收盘报价重抓并重算（临时报价存 `data/cc14/chains/2026-10-09/stale_1008/placeholder/`）。估值不变；FORM 选约由 11/20 C180×3、C160×4 改为 C170×4、C190×1（覆盖 13.1%），仍为谨慎卖。
  - **上次发布期 2026-10-14**（2026-10-15 周四盘前生成，用户要求按最新收盘更新行动卡；10-09 那一期存 `research/cc14/sell/archive/2026-10-09/`）：普跌（LITE −19%、MXL −18%、BE −15%）。按 ±10% 口径偏贵 7 只（MRVL BE INTC MXL LITE FORM TSM）；AXTI（+6.1%）、ENTG（+8.8%）转为合理，不再卖；TSM 本地股口径 +11.2%，停止价只低 1.1%，且 TSM 10-15 台北 14:00 已公布财报，下单前须按财报后数据重跑。行动卡：INTC MXL LITE 可以卖（LITE 1080 档底价 55.10 高于卖一 52.10），FORM 谨慎卖（11/20 C165 仅 1 张，未平仓 7 张），MRVL BE TSM 先等待。修正：refresh.py 宽松解析在有通讯社电头时取电头后第一个公布句（10-14 的 FORM 转载页侧栏有别家的 "on Aug. 26"，曾误成 2027-08-26；10-09 那一期重算 12/12 不变）；无顺延截止日（下一交易日即财报日）时 build_doc 写“无”、verify_sell_doc 同口径。首次构建须用 `run_week.sh build-fetch-method` 取同业扩展池，否则半导体设备组只剩 5 家、synthesis 报错。
  - **上期 2026-11-13**（2026-11-14 生成）：全部公司价格、最新财报、预期、同业及期权研究已更新；上一发布期存档在 `research/cc14/sell/archive/2026-10-14/`。发布时偏贵名单为 BE、MRVL、INTC、TEM、LITE、TSM；当时报价下只有 INTC 达到报价条件，其余等待权利金达到模型底价。**随后六只估值专项已修订“全部确定偏贵”的解读，见下文；不得把本张未改写的历史卡片标签当作专项复核后的确定结论。**MXL、FORM 退出偏贵名单。行动卡为 `research/cc14/sell/cards/cards_2026-11-13.png`，逐档写全到期日；研究张数不是执行账户确认张数。
  - **上期边界与修正**：NBIS、CRWV 显式采用 `research/cc14/sell/special/2026-11-13/` 的专项主值，分别偏便宜、合理，不与旧通用家族平均；TSM 仍剔除存托凭证溢价。FORM、HBM 无有效本期期权报价，行情字段全部清空，禁止输出可执行合约。财报滚动至最新实际财年／财季，AMAT 最新业绩表补充同业数据，CRWV 自定义债务标签及 ENTG 折旧摊销已对账。MRVL 财报已获公告确认；CBRS 末批锁定期按招股书条款已届满，不代表实际卖出。保留估值数据审计的备选口径差异，详见周更摘要。
  - **上期 2026-11-20**（2026-11-21 初版，2026-11-22 估值展示修订）：修订图 `research/cc14/sell/cards/cards_2026-11-20-r2.png` 与原 final 图均保留。上期原 `ACTION_CARD.md`、全部数据、代码和再复核报告已独立存档到 `research/cc14/sell/archive/2026-11-20/`。上期 INTC 有条件候选、TEM 等权利金、BE 退出共同偏贵；修订图只改估值解释，没有重抓期权。历史详情与原核查在归档内回放，不读取本期活动输入。
  - **本期 2026-11-27**（2026-11-28 生成）：最终图片 `research/cc14/sell/cards/cards_2026-11-27-final.png`，同名 HTML；说明与逐项数字在 `research/cc14/sell/ACTION_CARD.md` 和 `cards/weekly_2026-11-27/README.md`。全部公司重新刷新行情、财务、预期、估值与期权。INTC、BE 两法均偏贵但权利金未达底线，先等待；TEM 两法偏贵但收购表决及交割资本桥未闭合，本期硬阻断新卖，不沿用上周合约。MRVL、LITE 方法分歧；TSM 按本地股合理至偏低。其余公司保留条件性偏低、方法分歧和模型待补的分层说明；HBM、CBRS 不展示通用中点为可靠目标价，WDC 明示缺历史家族。
  - **本期来源与事件边界**：半日市采用实际常规收盘；美东周五盘后取得雅虎快照，只用常规收盘股价，不用盘后成交。Cboe 全部访问拒绝且未绕过；没有逐档买卖报时，采集时间不冒充报价时刻，本期与上期均为雅虎来源。NVDA 新申报确认管理层复职，旧季度业绩附件按不可变 accession 引用原缓存，不冒充本周新季报；治理风险并未因此清零。GOOGL 新加元债现金与债务同增，不单边抬高净价值。CRWV 内部人士交易正文缺失，股数资本桥不完整；沿用最近披露基数不等于本期股数已核实不变。部分公开检索失败如实保留，不把缺失当零结果。
  - **本期六只事实审阅与封存**：`research/valuation/six_weekly_2026-11-27/`；更新累计资本事项、预期与风险输入，长期经营假设不因股价变化调整。MRVL 新授奖励进入桥接；TSM 限制股收回的精确股册缺口单列。TEM 的未提款融资承诺不是现款或已提款债务，预计交割不触发自动恢复开仓。两法不平均、不作为独立证据投票。最终卡重建 `bash src/cc14/sell/run_week.sh finalize`，只验证已封存专项并生成交付；封存后完整上游复算必须在项目副本，入口拒绝原地 `fetch`／`build`。
  - **下跌后估值再复核（2026-11-22）**：`research/valuation/reassessment_2026-11-22/REPORT.md`。独立来源确认最新收盘仍为本期，重新检查全部公司的 SEC 申报与财务事实，未发现相对本期缓存的新增项。没有另编新目标价，重点重算现行门槛并审查模型适配：INTC／TEM 仍偏贵；TSM 合理至偏低；BE／MRVL／LITE 有方法分歧。其余采用中点的“偏低”不等于稳健低估，尤其 HBM 缺矿业专属模型、CBRS 的旧通用现金流模型过早套成熟利润率；GOOGL／FORM／ENTG／MXL 去掉目标价家族后回到合理。新报告将机械分类与研究判断分栏，旧卡和冻结输入保留不改。数字锚点和独立核查已接入总核查，原始来源与输入副本在新日期目录。
  - **历史隔离**：历史完整数据、代码和图片封存在 `research/cc14/sell/archive/2026-11-13/` 与 `archive/2026-11-20/`。总核查通过 `archive_week.py verify --asof <历史期>` 在临时项目视图回放，后者同时覆盖基础周更、下跌后再复核及修订图；不要直接用活动输入运行旧专项核查。通用诊断图仍保留，当前展示以本期 final 图与 `ACTION_CARD.md` 为准。
  - **本期核查**：`src/cc14/sell/current_week_verify.py` 检查名单、价格、最新财报期间、专项现金流与融资桥、缺报价禁用、推荐约束及输入／代码指纹；已接入周度入口与总核查。独立参考价格扫描已修正上限耗尽时伪造翻转点的问题，并补上行翻转与无解回归；用户停卖主规则未改。
  - 持续口径：卖出名单与停止价一律按用户 ±10% 口径（落实 10-04 登记的决定；plan.py 的 sell_list 读 user_band.csv，规格综合只作参考，rerun_triggers.csv 的 basis/governs 分开两种口径）；TSM 价格表按 ADR 与本地股的比例换算；cc14 闸门表之外的卖出名字按 G1、G5 待确认补（plan.gate_fill）；周度刷新的事件段与财报日公告的宽松解析（refresh.py 的 WEEKLY、CAUSES_WEEK）。
  - 规模信息：按覆盖 20–30%，单名压力损失是默认名字预算（D11 = 25 bp，待用户决定）的数十到一百多倍。执行前须确认闸门 G1（实时持股）与 G5（IB 报价）；各行权价须经交易系统认可。
  - 实时工具：`src/cc14/sell/plan.py --reprice T=现价 --asof 日期 [--pt --ptmed]`，按实时现价与当日目标价重算你的口径下的停止价、起点与底价，不抓任何数据（`--sma --ntm --gcons` 只改规格综合的参考结果）。

- **NBIS／CRWV 专项估值**（2026-11-13，行情基准为 11-12 收盘）：用户要求解决行动卡上的估值问题。新报告 `research/valuation/neocloud_2026-11-12/REPORT.md`，补充卡同目录 `valuation_card.png` / `.html`，脚本 `src/valuation/neocloud/`。模型显式处理资本存量、经济折旧、设备应付、客户预付款、融资缺口及可转债索偿；事实与研究假设分开存档，不能继续套用旧通用模型的高自由现金流率。
  - 第一版基准条件下 NBIS 偏便宜；**CRWV 的原主估值及偏贵判断已撤回**。旧报告和补充卡只保留为历史记录，CRWV 当前结论改见下述替代方法重估。该专项完成时未抓新期权链、未更新其余公司；本轮周更已显式接入专项并更新其余公司，见上文 cc14-sell。
  - NBIS 最新权证逐笔行权状态、精细融资路径及期限期权价值仍有近似，边界已量化；不能把“可复算”误写成“预测可靠”。本期周度汇总已明示专项新口径；后续出现新的财务或资本事项须审阅事实后重算，不能直接沿用。
  - 离线复算顺序：项目指定解释器加 `-I -W ignore`，依次执行 `build_inputs.py`、`model.py`、`build_report.py`、`card.py`、`verify.py`。不必重抓原始资料。专项验证与文档数字锚点都已接入总核查。

- **CRWV 替代方法重估**（2026-11-13，用户认为前版估值不准确并要求换方法）：当前报告 `research/valuation/crwv_alt_2026-11-13/REPORT.md`，修订卡同目录 `valuation_card.png`，代码 `src/valuation/crwv_alt/`。主方法改为扣折旧与股权薪酬后的前瞻营业利润倍数，并扣扩张后的未来净债务、折回行情日；资产净值与有限续租批次只作校验，不能加到整体倍数估值中。公开倍数来自历史交易材料，不冒充当前实时可比倍数。
  - 基准条件下转为合理，不再仅凭旧单点把 CRWV 列为偏贵候选；旧结果保留且标注撤回，NBIS 未重估。盈利、融资和估值倍数不确定性仍然较高，主区间不是置信区间。
  - 离线复算：项目指定解释器加 `-I -W ignore`，依次运行 `inputs.py`、`model.py`、`report.py`、`verify.py`。独立核查使用闭式融资公式及分段线性资本索偿，另检查行情不参与主估值拟合、续租不重复计价、现金／股份双向融资变化。
  - 可选财经新闻来源访问被拒绝，留存失败状态，不用于计算；公司原始资料及历史倍数文件已存档。该专项完成时未更新全局估值或期权；本轮周更已用最新行情日接入修订模型，旧专项报告保留不改。未下单或发布到外部网站。

- **六只估值分歧专项**（2026-11-14，统一行情为 11-13 收盘）：用户对照 Codex 修订行动卡，要求重新评估 INTC、BE、MRVL、TEM、LITE、TSM。最终报告 `research/valuation/six_review_2026-11-14/REPORT.md`，事实、假设、原卡差异、交易条件、敏感性和运行说明均在同目录；代码 `src/valuation/six_review/`。
  - **当时研究结论（本周已滚动更新，见上文）**：INTC、BE、TEM在本研究两种基准下仍偏贵；MRVL、LITE方法分歧明显；TSM贴近阈值且方法分歧，不足以稳健确认高估。数值仍严格按用户上下各一成分类，研究置信度分开，不把“未确认高估”冒充“确定便宜”。
  - 现金流与中期经营利润倍数法共享经营预测，只改变终值闭合，不是独立模型投票；不取任意平均。现金流折现率是偏保守的全权益要求回报代理，不是精确加权资本成本。所有长期经营假设与反证公开，不能把核查通过当成估值正确。
  - 补齐 TSM 流动债及融资租赁、BE融资义务、INTC已确认可退款税收应收款；处理 LITE债转股会计损失、TEM股权薪酬及两宗待完成收购。INTC少数股东经济索偿、税损限制及最终交割股册仍有不确定性，已列压力，不声称闭环。
  - **原行动卡和现行 user_band／选约表保留**。用户随后要求更新图片，2026-11-15 生成估值修订卡 `research/cc14/sell/cards/cards_2026-11-13-r2.png`（同名 HTML）。本卡按两种基准均偏贵保留候选，不任意平均、不替换用户数值分类；观察组不显示旧推荐合约。
  - 修订选约分别检验两种估值锚，两边候选集合相同才合并展示，使用原计划分档、容量及挂单规则重新计算；旧估值曾挡住 INTC 较近的一档，修订图已重新分档而非仅换标签。所有价格仍取本期收盘，开盘复核执行账户持仓、认可行权价及实时报价后才可使用。
  - **上期图片采用经典版（本周沿用样式）**：用户要求样式与内容参考一个月前图片，按 10-14 版恢复彩色状态栏、三列卡片、代表合约、隐含波动／年化权利金／概率及行动框。上期图 `research/cc14/sell/cards/cards_2026-11-13-r4.png`（同名 HTML），按用户追加要求，在经典版中加入两种估值方法短说明；原估值、合约及全部原卡文字不变。添加说明前的 `r3` 及上版 `r2` 均保留。构建与只读核查 `src/cc14/sell/classic_card.py`（核查加 `--verify`），证据在 `research/cc14/sell/cards/classic_2026-11-15/`，已接入总核查。
  - 方法说明版构建与只读核查为 `src/cc14/sell/card_methods.py`（核查加 `--verify`），证据在 `research/cc14/sell/cards/methods_2026-11-15/`。每种方法含标题的字符数也受限，说明现金流构造、终值闭合、资本索偿及模型局限；不把盈利倍数法误写为完全独立验证。已接入总核查及文档数字登记。
  - 修订图只展示“两种基准均偏贵”的诊断边界，不把它冒充获批准的系统停卖价，也不沿用旧单点停止价。脚本 `src/cc14/sell/revision_card.py`、核查 `src/cc14/sell/verify_revision_card.py`，数据与复算说明在 `research/cc14/sell/cards/revision_2026-11-15/`；接入总核查。未下单、未发布网站、未改只读Codex目录。
  - 独立核查 `src/valuation/six_review/verify.py` 不导入主模型，独立重算现金流并以分段线性资本索偿求价；与根文档数字锚点及写入守卫一起接入总核查。复算顺序见专项 `RUNBOOK.md`；不能在新一期 snapshot 更新后原地覆盖本期历史专项。

## 2. 待拍板
五件事、负责人和建议都在 STRATEGY §0.2（本周 09-28 至 10-02），这里不复制。新方案的 D1 至 D11 在 `research/STRATEGY_CC_OVERVALUED.md` §0.5，实盘前必须完成的事在 §0.6。十四只"期权何时最贵"研究待用户决定的事项在 `research/STRATEGY_CC14_RICH.md` §0.3。十四只原方案待用户决定的事项（压力限额 D11、δ 校准组、σ 口径、估值是否作硬门槛、R0 是否放弃、INTC 的预注册处理、闸门 G1–G5）在 `research/STRATEGY_CC14.md` §0.5。另外要问用户的问题见 `CLAUDE.md` §2。

## 3. 下一步（按顺序）
1. **数据源法务确认**：Cboe、yfinance、DoltHub（STRATEGY §11.5）。确认之前不设任何每日自动抓取。
2. **每日快照用新命令**：法务确认后，按 STRATEGY §7.3 执行（命令表见 `research/manifests/README.md`）。先运行 `src/verify_inputs.py`，退出码必须为 0；然后运行 `snapshot_option_chains.py` 等，输出写到 `data/forward/<D>/`。设置定时任务须经用户批准。
3. **汇报之后**：按基金经理对 STRATEGY §0.2 两件事的拍板结果改 STRATEGY（升版本，附录 E 记一行），并把拍板结果记进 `CLAUDE.md` 的用户决定登记表。要 PDF 或 PPT 时，数字只取讲稿与 `briefing_numbers.md` 已对账的写法。
4. **TSM 数据**：TSM 占 13F 申报组合 32.50%，但 2020-12 以后没有真实期权历史。免费途径只有两条：
   - 每日快照自建，依赖第 1 步；
   - 用户在本地打开 TWS，运行 `src/data_providers/fetch_ibkr_iv_history.py` 回补（用户目前没有 TWS）。
   - 付费数据须用户同意。由于其余证据的方向一致为负，买数据的边际价值低（STRATEGY §14）。
5. **有条件触发的事项**：
   - 基金经理拍板"不保留 call 替代"之后，用一张状态表替换 F.6、F.7 里重复的叙述，前提是总行数会减少。
   - 有人提出独立复核时，按冻结清单打包复算包。

## 4. 没能回答的问题
- **"股票贵"这条线**：没有点时点的一致预期历史。用户没有 Bloomberg，免费来源深度不够。"只看估值贵"和"双贵 AND"都没有检验过（STRATEGY §3.5 消融矩阵）。
- **TSM**：2021 年以后没有期权历史，无法检验，见 §3 第 4 条。
- **CRWV、NBIS、CBRS**：上市时间太短，没有历史 IV，只能从 2026-09-27 起自建。
