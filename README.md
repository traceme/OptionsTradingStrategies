# 期权卖出研究（AI 算力链持仓 · 备兑 call）

新会话按这个顺序读：`CLAUDE.md`（约定、用户决定、禁止事项）→ `HANDOFF.md`（当前状态、下一步）→ `research/STRATEGY_OPTION_SELLING.md` §0。

## 目录
```
CLAUDE.md  HANDOFF.md  README.md
research/
  STRATEGY_OPTION_SELLING.md   策略文档正本（v5 草案）
  RESEARCH_FINDINGS.md         研究全记录（汇报数字从这里引用）
  phaseA/      只用价格数据的前置事实：A 相关性、B 行权与回补（含删失 B_censoring）、B2 回补变体、B3 13F 组合、C 技术过滤、D 事件、E 估值、F IV 历史来源
  phaseB/      B-1：真实权利金面板 P、信号 S、"期权贵"回测 B1
  phaseB2/     B-2：INTC 预注册检验（PREREGISTRATION 不可改）、顺序模拟、统计校正、同业外推
  strategy/    执行研究 T、容量研究 K、Codex 对照数字、估值说明模板；drafts/ 历史版本；reviews/ 三轮复盘
  codex_review/  Codex 对照的阅读笔记、两份裁定、PLAN.md
  STRATEGY_CC_OVERVALUED.md    新方案：高估四只（INTC NBIS LITE CBRS）的备兑 call（用户 2026-09-28 决定，v0.3 草案）
  cc_overvalued/  新方案的合约筛选、历史门控检验、执行事实、文档数字登记
  STRATEGY_CC14.md             十四只备兑 call 方案（用户 2026-09-28 晚请求；由 src/cc14/doc 生成，不要手改）
  CC14_SELL_PLAN.md            18 只按估值卖备兑 call 的执行方案（2026-10-02 收盘数据；由 src/cc14/sell/doc 生成，不要手改）
                               ENTG/FORM 复核在 cc14/sell/recheck/，八只行动卡图片在 cc14/sell/cards/（src/cc14/sell/cards.py 生成）
  STRATEGY_CC14_RICH.md        十四只"期权何时最贵"研究（用户 2026-09-29 改目标；由 src/cc14/rich/doc 生成，不要手改）
  cc14/        十四只研究：MODEL_SPEC（实现契约 v0.3）、review（规格评审原文）、data、facts、vol、jumps、hist、backtest（含 calibration）、screen、calc
  manifests/   输入冻结清单与说明
  logs/        run_all_verify 各次运行的日志
  archive/     被整体替换前的旧版文档
src/
  01–04_*.py   数据下载（yfinance，联网，已加防覆盖）
  phaseA_*.py  Phase A 分析与核查；freeze_inputs / verify_inputs / io_guard 冻结与防覆盖
  data_providers/  多渠道数据层、IV 主表 build_iv_master、每日快照 snapshot_option_chains
  phaseB/  phaseB2/  strategy/  valuation/  sources/   各阶段脚本
  cc_overvalued/   新方案脚本（options/ 筛选与文档生成，gate/ 历史检验，verify_cc_doc.py 对账）
  cc14/            十四只研究脚本：data/ 抓取与整理，model/ 定价引擎 core.py 与 vol、jumps、xi，study/ 波动、跳空、历史赔付研究，
                   backtest/ 回测与校准，screen/ 当期筛选，facts/ 执行事实，doc/ 文档生成，calc.py 计算器，verify_cc14_doc.py 对账；
                   sell/ 18 只执行方案（refresh、fundamentals、valuation、options、plan、doc/、verify_sell_doc.py）
                   rich/ "期权何时最贵"研究（panel、signals、study、model、rule、current、score_quotes.py、doc/、verify_rich_doc.py）
  run_all_verify.sh  统一核查入口
data/          输入数据（约 2.2 GB，其中 options/iv_history/raw/ 约 2.1 GB）；sources/ 存原文；forward/<D>/ 为每日输出（尚未启用）
```

## 核对（只读，推荐）
```
bash src/run_all_verify.sh           # 全部，约 3.5 分钟
bash src/run_all_verify.sh --quick   # 跳过 verify_tests，约半分钟
```
- 执行顺序：`verify_inputs`（冻结输入无漂移，失败即停止）→ 7 个阶段核查 → 附加核查 → `verify_doc_numbers`（文档数字与 CSV 对账）→ 写保护比对。
- 退出码：0 表示全部通过，1 表示有核查失败，2 表示冻结输入漂移。
- 汇总写在 `research/logs/run_all_verify_<时间>/summary.json`，各阶段状态写在 `research/*/V_status_*.json`。
- 各 verify 独立重写计算，不 import 被核查的脚本。

## 冻结清单
- 现行清单由 `research/manifests/CURRENT` 指定（`inputs_2026-09-28_snapshot-first.json`）：13,727 个文件，每个文件记录 sha256、字节数和行数。同名 `.sha256` 文件记录清单本身的哈希。
- `inputs_2026-09-28.json` 是 IV 主表切换前（git tag `v5-baseline`）的记录，`run_all_verify` 会证明两者只差主表的两个文件。
- 冻结与每日命令见 `research/manifests/README.md`。冻结新版本：`src/freeze_inputs.py --date <D>`；核对：`src/verify_inputs.py`。

## 复算顺序
各阶段主脚本会原地改写 `research/` 下的 CSV，没有防覆盖保护，所以**复算要在项目副本里做**（`cp -c -R` 整个目录，macOS 上是 APFS 克隆，几乎不占空间、秒级完成；脚本按自身位置定位，不依赖绝对路径）。复算从冻结数据开始：下载步骤会联网，而且会改写复权历史，不属于复算。

| 阶段 | 顺序（`src/` 下；→ 表示依赖） | 核查 |
|---|---|---|
| 数据层（只记录来源，不复算） | `01_download_prices` → `02_earnings_yf` → `03_market_caps` → `04_build_earnings`；`data_providers/build_iv_master` | `data_providers/verify_iv_master` |
| Phase A | `phaseA_A_correlation`；`phaseA_B_breach_reentry` → `phaseA_B2_reentry_variants`、`phaseA_B3_portfolio_13f`、`phaseA_B_censoring`；`phaseA_C_technical_filter`；`phaseA_D_events`；`valuation/e_report_facts`、`valuation/consensus_snapshot_20260925`、`check_market_caps` | `phaseA_verify`、`phaseA_B2_verify`、`phaseA_B_censoring_check`、`valuation/verify_e_report_numbers` |
| B-1 | `phaseB/build_premium_panel` → `phaseB/build_signals` → `phaseB/backtest_conditional`（还读 Phase A 的 B summary） | `phaseB/verify_phaseB1` |
| B-2 | （`phaseB2/fetch_aux`、`fetch_peers_yf`、`fetch_peers_dolthub` 会联网，跳过）`phaseB2/build_peers_panels`；`phaseB2/run_intc_specs`（调用 `seqsim`，读 B-1 的 `signals_daily`）→ `phaseB2/stats_intc` → `phaseB2/generalize_peers` → `phaseB2/intc_status_now` | `phaseB2/verify_seqsim`、`phaseB2/verify_tests` |
| 策略 | `strategy/trim_execution` → `strategy/loc_call_by_year`；`strategy/capacity_snapshot` → `strategy/snapshot_windows`；`strategy/dolthub_coverage`；`strategy/replicate_codex_intc_replay`；`strategy/review_r2_steelman` | `strategy/verify_strategy_evidence`、`strategy/verify_v5_doc_edits`、`sources/build_source_index`（不加 `--fetch` 时只核对原文存档），最后 `strategy/verify_doc_numbers` |

运行方式：在项目根目录执行 `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/<脚本>.py`（`dolthub_provider` 用 `-m src.data_providers.dolthub_provider`）。
