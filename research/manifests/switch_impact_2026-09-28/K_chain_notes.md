# impact_K：IV 主表切换为"真实快照优先"对数据层 F_* 与策略容量链（K）的影响

记录时间 2026-09-28 11:35–11:55（CST）。$SP = /private/tmp/claude-501/-Users-mac-projects-InvestmentAround-OptionsTradingStrategies/72047cfe-9e33-4343-b234-8904f00d5522/scratchpad。
PY = /Library/Frameworks/Python.framework/Versions/3.12/bin/python3。MAIN 只读，没有在 MAIN 写文件或运行分析脚本。
全部日志在 $SP/impact_K_logs/（每步 <tag>_<name>.log；runs.jsonl 是 rc 与耗时的机器可读记录）。

## 0. MAIN 状态
- `git -C MAIN rev-parse HEAD` = e728d5571d0809b6708df48dbd3aad9fa5c392b9；开始时 `status --porcelain` 为空。
- 开始时对 MAIN 的 data/options/iv_history/*.csv 与 research/{phaseA,phaseB,phaseB2,strategy}/ 下的 csv/json/md/txt 做了 sha256（$SP/impact_K_logs/main_sha_start.txt，238 个文件）。结束时复核：只有 research/strategy/V_doc_numbers.csv 与 V_status_verify_doc_numbers.json 变了，由另一个代理在 11:41 重跑 verify_doc_numbers 造成。
- 副本在 11:35:40 建好。之后另一个代理改了 MAIN：src/verify_inputs.py、src/freeze_inputs.py（11:36）、src/strategy/verify_doc_numbers.py（11:39）、STRATEGY、RF（11:40，NVDA 财报改为估算）、src/data_providers/README.md（11:41），并新增 research/BRIEFING.md。这些都不在本链路的数据路径上；副本里保留的是这些文件修改前的版本。

## 1. 副本
```
cp -c -R MAIN $SP/impact_K_ctrl      # rc 0, 1.5 s
cp -c -R MAIN $SP/impact_K_switch    # rc 0, 1.5 s
```
两份副本的 iv30_daily_master.csv 与 MAIN 逐字节一致（cmp）。时间戳：`touch <copy>/.impact_K_stamp`（11:38:46）。
额外副本（只用于测试修复，同样需要清理）：$SP/impact_K_ctrl_nosnap_out（--no-snapshot 重建的输出目录）、$SP/impact_K_switchfix、$SP/impact_K_ctrlfix。

## 2. 命令、退出码、耗时（秒）
| 副本 | 步骤 | rc | 秒 | 命令（cwd = 副本根目录） |
|---|---|---|---|---|
| switch | build_iv_master | 0 | 1.79 | `PY -W ignore src/data_providers/build_iv_master.py --exclude alphaquery --force` |
| ctrl | build_iv_master_nosnap_outdir | 0 | 2.17 | `PY -W ignore src/data_providers/build_iv_master.py --exclude alphaquery --no-snapshot --out-dir $SP/impact_K_ctrl_nosnap_out`（写在 ctrl 目录树之外，只用于检验 F_* 能否复现） |
| ctrl | compare_iv_master | 0 | 0.46 | `PY -W ignore src/data_providers/compare_iv_master.py --old MAIN/data/options/iv_history/iv30_daily_master.csv --new $SP/impact_K_ctrl/data/options/iv_history/iv30_daily_master.csv --expect-date 2026-09-25 --out $SP/impact_K_logs/ctrl_compare_diff.csv` |
| ctrl | verify_iv_master | 0 | 2.05 | `PY -W ignore src/data_providers/verify_iv_master.py` |
| ctrl | capacity_snapshot | 0 | 0.51 | `PY -W ignore src/strategy/capacity_snapshot.py` |
| ctrl | snapshot_windows | 0 | 0.37 | `PY -W ignore src/strategy/snapshot_windows.py` |
| ctrl | verify_strategy_evidence | 0 | 10.85 | `PY -W ignore src/strategy/verify_strategy_evidence.py` |
| ctrl | verify_v5_doc_edits | 0 | 0.44 | `PY -W ignore src/strategy/verify_v5_doc_edits.py` |
| ctrl | verify_doc_numbers | 1 | 1.81 | `PY -W ignore src/strategy/verify_doc_numbers.py`（只有 paths-STRATEGY 失败，原因是副本所在位置，见 §5） |
| ctrl | verify_inputs | 0 | 3.88 | `PY -W ignore src/verify_inputs.py` |
| switch | compare_iv_master | 0 | 0.43 | 同上，`--new` 改为 switch 的主表，`--out $SP/impact_K_logs/switch_compare_diff.csv` |
| switch | verify_iv_master | 1 | 2.10 | 22/23，只有 6.coverage.report_table0_matches_master 失败 |
| switch | capacity_snapshot | 0 | 0.48 | |
| switch | snapshot_windows | 0 | 0.37 | |
| switch | verify_strategy_evidence | 0 | 10.35 | 42/42 |
| switch | verify_v5_doc_edits | 0 | 0.37 | |
| switch | verify_doc_numbers | 1 | 1.52 | S12.1 76/80 失败，另有 paths-STRATEGY（位置原因） |
| switch | verify_inputs | 1 | 3.54 | 2 项内容漂移：iv30_daily_master.csv、iv30_daily_all_sources.csv（预期） |
| switch | verify_iv_master_after_md_edit | 0 | 2.28 | 改完 F_iv_history_sources.md 的表格后为 23/23 |
| switchfix / ctrlfix | capacity_snapshot_v2 → snapshot_windows_v2 → verify_strategy_evidence_v2 → verify_doc_numbers_v2 | 0/0/0/1 | 0.5/0.4/10.2/1.7 | 测试百分位门槛修复（§6）；verify_doc_numbers 只剩 paths-STRATEGY 一项失败 |
| switchfix | capacity_snapshot_v2_simsig / origcode_simsig / v2_restored | 0/0/0 | 0.5 | 模拟 B 链重建后 signals_daily 多出 TSM 2026-09-25 行 |

搜索消费方用的 grep：`grep -rn --include='*.py' --include='*.sh' -E "iv30_daily_master|iv30_daily_all_sources|F_[A-Za-z]|iv_history|K_state_snapshot|K_capacity|snapshot_windows_2026|signals_daily" src`。
B 链以外，读主表、长表、F_* 或 K 输出的只有：build_iv_master、compare_iv_master、verify_iv_master、capacity_snapshot、snapshot_windows、verify_strategy_evidence、verify_doc_numbers（S12.1 锚点读 K_state_snapshot 与 snapshot_windows）、verify_v5_doc_edits（读 K_state_snapshot 与 snapshot_windows）、freeze_inputs/verify_inputs（清单）。最后三个也在两个副本里运行了。
research/phaseA/F_iv_history_sources.md 与 F_coverage_2018plus_post_exclusion.csv 在 src/ 里没有生成脚本。

## 3. 主表差异（switch 对 MAIN）
compare_iv_master 与 cmpcsv.py 的结果一致：24,376 行对 24,376 行，只有 2026-09-25 的 12 行变了，共 125 格。switch_compare_diff.csv 与 MAIN 的 research/phaseA/F_cboe_snapshot_preference_diff.csv 逐字节一致。
- iv30（7 行）：CBRS 0.7508→0.708944、CRWV 0.71962→0.686888、NBIS 0.79246→0.754025、TSM 0.3494→0.319143、QQQ 0.2087→0.183175、SMH 0.3722→0.332647、SOXX 0.3722→0.386196。这 7 行的 source_used/method/source_category/source_rank 从 proxy(7) 或 cboe_indices(5) 改为 cboe_snapshot/chain_computed(3)。
- iv60（12 行）：iv60_source 全部 proxy→cboe_snapshot，例如 NVDA 0.40672→0.358489、INTC 0.66556→0.709413、NBIS 0.89878→0.844950。
- README 没写的差异：
  - 25Δ call/put 在这 7 行原为空，现填入快照值（例如 TSM 0.336/0.3223）；
  - 12 行的 n_sources_available 和 n_real_sources 各加 1；
  - level_adj_factor：QQQ 0.912→1.0，TSM 0.9493→1.0；
  - iv30_adj 7 格随之变化（QQQ 0.1903344→0.183175，TSM 0.33168542→0.319143）；
  - level_adj_ref 5 格从 none 改为 cboe_snapshot。
- 长表：新增 12 行 cboe_snapshot（52,541→52,553）。另有 37,904 行的 priority 序号整体后移（wayback_yahoo 5→6、cboe_indices 6→7、hf 7→8、proxy 8→9），这是 SOURCES 列表多了一项造成的，用 --no-snapshot 重建也会出现，与切换无关，相对顺序不变。只有 verify_iv_master 读长表，它按 SOURCES 重新计算优先级，不读这一列。

## 4. 写入文件与比对（find <copy> -newer .impact_K_stamp -type f）
| 文件 | ctrl 对 MAIN | switch 对 ctrl |
|---|---|---|
| data/options/iv_history/iv30_daily_master.csv | 未重跑，一致 | 12 行（§3） |
| data/options/iv_history/iv30_daily_all_sources.csv | 未重跑，一致 | 新增 12 行；priority 重编号（代码原因） |
| research/phaseA/F_coverage_matrix.csv | 未重跑；--no-snapshot 重建逐字节一致 | 7 行（2026 年的 TSM/CRWV/NBIS/CBRS/QQQ/SMH/SOXX）：n_days_real30 0→1；TSM/CRWV/NBIS/CBRS 的 n_days_nonproxy 0→1、n_days_proxy_only 各减 1（184→183，CBRS 33→32）；primary_share 1.0→0.995（CBRS 0.97）；sources 追加 cboe_snapshot:1；n_25d 0→1。primary_source 不变 |
| F_level_adj_factors.csv | 同上，一致 | 新增 12 行 cboe_snapshot（因子 1.0）；CBRS/CRWV/NBIS proxy 与 SMH/SOXX cboe_indices、proxy 的 n_overlap 0→1；因子值都没变 |
| F_iv_rv_ratio.csv | 同上，一致 | 新增 12 行 cboe_snapshot，n=1，IV/RV63 0.567–0.973；原 48 行不变 |
| F_master_summary.json | 同上；--no-snapshot 只差元数据 | 7 只的 n_real30 +1、real30_to→2026-09-25；master_by_source proxy 6231→6227、cboe_indices 5518→5515、cboe_snapshot 7；另有代码造成的元数据差异：as_of 2026-09-27→09-25，新增 snapshot/snapshot_rows/source_file_overrides/prices 四个键，其中路径是绝对路径 |
| F_crossval_pairs.csv、F_latest_vs_snapshot.csv、F_earnings_lift.csv、F_earnings_events.csv、F_iv_rv_outliers.csv | 一致 | 逐字节一致（机制见 §7） |
| F_verify_report.json | 逐字节一致 | 改表前 22/23；检查 5 的非代理来源从 14 个变为 26 个（新增 12 个 cboe_snapshot，都与自身比较，差 0）；随机抽查 GOOGL 2020-01-07→2020-01-02（cboe_indices 抽样池少了 3 行，同一个 rng 下标落到另一行），两个版本都通过 |
| V_status_verify_iv_master.json | 只差 generated_at | passed→failed（改表后 passed） |
| research/strategy/K_capacity_by_strike.csv、K_capacity_bucket.csv、K_capacity_summary.csv、K_snapshot_activity.csv | 逐字节一致 | 逐字节一致 |
| K_state_snapshot.csv | 逐字节一致 | 只有 iv30_pct 一列 7 格变化：TSM `无历史（真实IV止于 2020-12-02）`→`66（2020-12-02，近252个真实观测）`；NBIS、CRWV、CBRS、SMH、SOXX `无历史`→`100（主表近252个真实观测）`；QQQ `无历史（真实IV止于 2025-12-15）`→`43（主表近252个真实观测）` |
| snapshot_windows_2026-09-25.csv | 逐字节一致 | 逐字节一致 |
| V_verify_log.txt | 逐字节一致 | 只有第 78 行（K5 真实 IV 最后日期）不同：12 只都是 2026-09-25；原来是 7 只，其中 TSM 2020-12-02、QQQ 2025-12-15 |
| V_status_verify_strategy_evidence.json、V_v5_doc_edits.json | 只差 generated_at | 只差 generated_at |
| V_doc_numbers.csv、V_status_verify_doc_numbers.json | 不同，有两个原因：(1) MAIN 在 11:39 改了 verify_doc_numbers.py（新增 RF4.2.4、扩写 RF2-7）；(2) paths-STRATEGY 在副本里失败 | 新增 S12.1 失败：TSM、NBIS、CRWV、CBRS 第 8 列，文档写"无历史"，CSV 为 66/100/100/100 |

结论：ctrl 重跑能逐字节复现 MAIN 的全部证据 CSV，不一致的只有 generated_at 时间戳和位置原因。build_iv_master --no-snapshot 能逐字节复现主表和 8 个 F_*.csv。

## 5. 与切换无关的失败
verify_doc_numbers 的 paths-STRATEGY 在四个副本里都失败：STRATEGY 第 1254 行的 `work/raw/2026-09-27-strategy/ibkr-exercise.txt` 按 ../OptionsTradingStrategies-codex 解析。这个目录在 MAIN 旁边存在，在 scratchpad 副本旁边不存在。

## 6. 百分位修复（测试在 impact_K_switchfix / impact_K_ctrlfix 里做）
补丁：$SP/impact_K_logs/capacity_snapshot_pct_fix.diff（由 patch_capacity_pct_v2.py 生成）。只有 ASOF 之前一年内有 ≥60 个真实观测时才给出百分位，这个门槛与 build_signals 的 PCT_MIN_OBS=60 相同，signals 分支和主表回退分支都受它约束。不满足时写"无历史（真实IV止于 <ASOF 之前最后一个真实观测日>）"。
- switchfix（切换后的主表加这个补丁）：K_state_snapshot、K_capacity_summary、snapshot_windows 与 ctrl 逐字节一致；verify_strategy_evidence 42/42；verify_doc_numbers 的 S12.1 为 80/80。
- ctrlfix（v4 主表加这个补丁）：与 ctrl 逐字节一致，补丁不改变 v4 的输出。
- 模拟 B 链重建：在 signals_daily 里加一行 TSM 2026-09-25，iv30_pct_252obs = 38.95，按 build_signals 的规则计算，历史是 2019-05 至 2020-12 的 172 个 DoltHub 观测。原代码输出 `39（2026-09-25，近252个真实观测）`，补丁版仍输出 `无历史（真实IV止于 2020-12-02）`。

## 7. 机制（行号指 MAIN 的当前代码）
- build_iv_master.py L92：cboe_snapshot 属 chain_computed，rank 3，排在 dolthub(1) 之后、wayback_yahoo(4)、cboe_indices(5)、hf(6)、proxy(7) 之前。L213 逐字段按优先级取第一个非空值。所以 9/25 的 iv30 只替换代理值，DoltHub 五只的 iv30 不变；iv60 在 9/25 只有 proxy，因此 12 只全部替换；7 只原本没有 25Δ，现在补上。L227 的 n_real 按 REAL_CATEGORIES 计数。
- F_latest_vs_snapshot 不变：L333 显式排除 SNAPSHOT_SRC。
- F_crossval_pairs 不变：L299 的 min_n=10、L310 的过滤，快照与其他来源只重叠 1 天。
- F_earnings_* 不变：L382 只取 confirmed 且 ≤2026-09-25 的财报；L398 要求同一来源在财报前后都有观测，快照只有 1 天，凑不出事件。
- F_iv_rv_outliers 不变：新增的 12 个比值在 0.567–0.973，不在 >3 或 <0.3 的范围内（L372）。
- F_level_adj_factors：快照成为 SMH/SOXX/新股的"真实源"。重叠 1 天小于 min_overlap=20（L260），因子仍为 1.0，只有 n_overlap 0→1。
- 2026-09-25 是最后一个价格日。K 链把它当作 ASOF 直接使用，不需要前瞻窗口，所以没有被丢弃。前瞻类指标（vrp_expost 等）在 B 链，由另一个代理负责。
- K 容量类输出不变：capacity_snapshot.py L117–214 只读链快照、iv_summary、价格和 13F，不读主表。
- K_state_snapshot.iv30_pct 变化的原因：主表只在 L218–220 用于 real_last，在 L273–281 用于百分位。
  - 切换后 7 只的 real_last 都是 2026-09-25，全部进入"有历史"分支。
  - TSM 在 signals_daily 的最后一行是 2020-12-02，iv30_pct_252obs = 66.08，代码直接采用了这一行。
  - NBIS、CRWV、CBRS、SMH、SOXX 不在 signals 里，走主表回退：rr 只有 1 个观测，`(rr.iv30 <= last).mean()` 恒为 100。
  - QQQ 回退用的 252 个观测 = 251 个 github_sks（至 2025-12-15）加上 9/25 当天，得到 43。
- snapshot_windows 只读 K_state 的 atm_iv30、rv63、next_earnings、earnings_source、earnings_status（L73–156），不读 iv30_pct，所以不变。
- verify_strategy_evidence L394–405 只对 DoltHub 五只做百分位断言，所以通过；L395 的打印行变化。
- verify_iv_master L324–345 解析 §0 表的 n_days、n_real、n_nonproxy 三列，L366–367 用主表重新计算。因此 TSM、CRWV、NBIS、CBRS 的 n_nonproxy 也要加 1。manifests README 只写了"n_real 各加 1"，不完整。
- MAIN 切换本身只重写主表、长表和 F_*，不会重写 K_*；run_all_verify 也不重跑 capacity_snapshot。K 的变化要等下次重跑 capacity_snapshot 才会出现，在此之前是潜在的不一致。

## 8. F_iv_history_sources.md（手写文件，在 switch 副本里已改）
diff：$SP/impact_K_logs/F_iv_history_sources_table_edit.diff（原文件备份在 F_iv_history_sources.orig.md，改写脚本是 edit_f_md.py）。§0 表的 7 行必须改，页首"排除后 2018+ 覆盖"表的 7 行同步改。改完 verify_iv_master 为 23/23。
