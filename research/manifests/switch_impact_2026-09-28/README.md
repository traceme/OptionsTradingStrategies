# IV 主表切换为"真实快照优先"：下游影响评估（2026-09-28）

**结论：切换不改变任何回测、预注册检验或执行研究的结果，v5 引用的数字全部不变。** 切换暴露了两处潜在错误。它们不影响现有输出，但以后在切换后的数据上重跑时会写出误导性的百分位。两处都已从根上修复。

## 问题
用户决定把 IV 主表切换为"真实快照优先"。切换只改 2026-09-25 的 12 行。但下游脚本按 `source_category ∈ {direct_db, chain_computed}` 筛选"真实 IV"。快照行的类别是 chain_computed，所以这些行会从"被排除"变成"被纳入"。要回答的是：哪些下游结果会变，变了的是否被正本引用。

## 方法
- 每条下游链建两个 APFS 克隆副本（`cp -c -R`）：ctrl 不切换，switch 执行切换。两个副本按依赖顺序重跑同一组脚本。
- 比较两组差异。ctrl 对 MAIN 检验重跑能否复现；switch 对 ctrl 得到切换的净效应。
- 每条链再由一个独立代理做对抗式复核：自己写比较代码，对全部文件算 sha256，并独立重建一次。

| 链 | 重跑的脚本 | 结果 |
|---|---|---|
| B-1、B-2 | build_premium_panel → build_signals → backtest_conditional → build_peers_panels → run_intc_specs → stats_intc → generalize_peers → intc_status_now，以及 verify_phaseB1、verify_seqsim、verify_tests | 94 个输出中，只有 build_signals 的输出变化：TSM 多出 2026-09-25 一行。溢价面板、B1 回测、B-2 全部逐字节不变 |
| 数据层与策略容量 | build_iv_master（只在 switch 运行）→ compare_iv_master → verify_iv_master → capacity_snapshot → snapshot_windows → verify_strategy_evidence | 容量类输出与 snapshot_windows 逐字节不变。K_state_snapshot 的 iv30_pct 有 7 格变成误导值 |

两条链的重跑都能复现 MAIN：ctrl 对 MAIN 只差时间戳，以及 gzip 头的 MTIME。

## 两处修复
1. **`src/strategy/capacity_snapshot.py`：百分位要求 ASOF 之前一年内至少 60 个真实观测，与 build_signals 的 PCT_MIN_OBS 相同。这是真正需要的修复。**
   - 原因：不修复时，NBIS、CRWV、CBRS、SMH、SOXX 只有 1 个观测，百分位恒为 100。TSM 会取到 2020 年的值 66，QQQ 会把 2025 年的链数据与今天拼在一起。STRATEGY §12.1 的锚点会失败。
   - 这与 B 链是否重跑无关，因为 capacity_snapshot 同时读主表和 signals_daily。
   - 验证：修复后，K_state_snapshot 在切换前、切换后的主表上都与 v5 逐字节一致。
2. **`src/phaseB/build_signals.py`：信号面板排除 cboe_snapshot 行。这是划定范围，不是改信号定义。**
   - 原因：不排除时会多出 TSM 2026-09-25 一行。这一行没有 DoltHub 链，也没有前瞻结果，却会用 2019–20 的 172 个观测给它排百分位，得到 38.95。RF §2 第 11 条的锚点会从 172 变成 173，这是错的。
   - 为什么不改百分位的窗口：`add_percentiles` 按观测数开窗（`iv30_pct_252obs`），窗口会跨过 2020-12 到 2026-09 的空档。复核人指出这才是缺陷所在。但这个定义是 B-2 预注册检验的信号口径，而且 2024-07 之前 DoltHub 每周只有 1–3 个点，改成日历窗口会改变全部历史信号。所以保留定义，只把没有链的快照行挡在 B-1 面板之外。B-1 是历史回测；以后的每日监测走 `data/forward/<D>/`，不读这个面板。
   - 验证：加上这一行过滤后，15 个输出与 ctrl 逐字节一致。

## 随切换改写或同步的文件
- **数据**：`iv30_daily_master.csv`、`iv30_daily_all_sources.csv`。与验证过的 switch 副本逐字节一致。
- **报告**：`research/phaseA/F_coverage_matrix.csv`、`F_iv_rv_ratio.csv`、`F_level_adj_factors.csv`、`F_master_summary.json`。其中 F_master_summary.json 的路径改为项目内相对路径。
- **手写报告**：`F_iv_history_sources.md` 的 §0 表与页首表按主表同步。同时顺带改正了几处切换前就已过时的数字：行数、iv60 proxy 行数、VXSMH 因子。
- **研究记录**：RESEARCH_FINDINGS §8.3 覆盖表下加了修订注，原表保留。

## 未改变、也不需要改变的
- STRATEGY §12 的 IV30、RV、IV/RV 等各列：它们一直取自 Cboe 快照，不取主表。
- "TSM 没有历史 IV""新股没有历史 IV"的说法仍然成立，因为只多了一天快照。

## 附注
- `verify_tests.py` 的 E 部分会发出只读的 yfinance 请求（AMD、AVGO 收盘价）。这是现有行为，与切换无关。
- 副本里 verify_doc_numbers 的 paths-STRATEGY 失败，原因是副本旁边没有 `../OptionsTradingStrategies-codex`，属于环境问题。
- 本目录下的原始记录：`B_chain_notes.md`、`K_chain_notes.md` 记录全部命令、退出码和耗时；`*_result.json` 是结构化结论；`B_chain_adversarial_check.json`、`K_chain_adversarial_check.json` 是两份复核结果。其中提到的副本路径是临时目录，已清理。
