# impact_B：IV 主表"真实快照优先"切换对 B-1 / B-2 链的影响（2026-09-28）

MAIN = /Users/mac/projects/InvestmentAround/OptionsTradingStrategies（只读；本任务未在 MAIN 写任何文件、未在 MAIN 运行任何脚本）
PY = /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore
SP = /private/tmp/claude-501/-Users-mac-projects-InvestmentAround-OptionsTradingStrategies/72047cfe-9e33-4343-b234-8904f00d5522/scratchpad

## 1. MAIN 状态
- 开始（11:35）：`git rev-parse HEAD` = e728d5571d0809b6708df48dbd3aad9fa5c392b9；`git status --porcelain` 为空。
- 结束（约 12:00）：HEAD 不变；其他代理改了 RESEARCH_FINDINGS.md、STRATEGY_OPTION_SELLING.md、src/strategy/verify_doc_numbers.py、
  src/freeze_inputs.py、src/verify_inputs.py、src/data_providers/README.md、research/strategy/V_doc_numbers.csv（核查输出）、
  V_status_verify_doc_numbers.json、data/sources/2026-09-28/V_status_verify_sources.json；新增 research/BRIEFING.md、
  research/strategy/briefing_numbers.md。data/ 与 research/phaseA|phaseB|phaseB2 下的 CSV 相对 HEAD 无变化（`git diff --stat -- data research/phaseA research/phaseB research/phaseB2` 只列出一个 json）。
  B 链不读 research/strategy/，所以这些改动不影响本比对。

## 2. 副本
    cp -c -R MAIN $SP/impact_B_ctrl      # rc 0, 1.7 s（目标原先不存在）
    cp -c -R MAIN $SP/impact_B_switch    # rc 0, 1.5 s
副本里没有符号链接；所有待跑脚本都用 Path(__file__).resolve().parents[n] 定位，PYTHONPATH 为空，不会写回 MAIN。

## 3. 切换（只在 switch 副本）
    cd $SP/impact_B_switch && touch ../impact_B_switch_T0
    $PY src/data_providers/build_iv_master.py --exclude alphaquery --force      # rc 0, 2.19 s，日志 $SP/impact_B_switch_build.log
写出的 11 个文件中 6 个与 MAIN 不同：iv30_daily_master.csv、iv30_daily_all_sources.csv、F_coverage_matrix.csv、F_iv_rv_ratio.csv、
F_level_adj_factors.csv、F_master_summary.json（phaseA 部分不属本链，未展开）。

主表逐格比对（$SP/impact_B_diffmaster.py，键 date+ticker，rtol 1e-12）：24,376 行，两边键集合相同，**只有 2026-09-25 的 12 行变化**，与 README 一致：
| ticker | iv30 前→后 | iv60 前→后 | source_category 前→后 |
|---|---|---|---|
| CBRS | 0.7508→0.708944 | 0.88644→0.773391 | proxy_model→chain_computed |
| CRWV | 0.71962→0.686888 | 0.85758→0.771126 | proxy_model→chain_computed |
| NBIS | 0.79246→0.754025 | 0.89878→0.844950 | proxy_model→chain_computed |
| TSM | 0.3494→0.319143 | 0.36049→0.331305 | proxy_model→chain_computed |
| QQQ | 0.2087→0.183175 | 0.1847→0.197800 | index_proxy→chain_computed |
| SMH | 0.3722→0.332647 | 0.39568→0.360156 | index_proxy→chain_computed |
| SOXX | 0.3722→0.386196 | 0.4733→0.406398 | index_proxy→chain_computed |
| GOOGL | 不变 | 0.34265→0.343931 | 不变（direct_db） |
| INTC | 不变 | 0.66556→0.709413 | 不变 |
| LITE | 不变 | 0.81871→0.750672 | 不变 |
| MU | 不变 | 0.66483→0.593860 | 不变 |
| NVDA | 不变 | 0.40672→0.358489 | 不变 |
其他变化列（都只在这 12 行）：iv_call_25d / iv_put_25d（7 只 NaN→快照值）、source_used、method、source_rank（7/5→3）、
n_sources_available、n_real_sources（+1）、iv60_source（proxy→cboe_snapshot，12 只）、level_adj_factor（QQQ 0.912→1.0，TSM 0.9493→1.0）、
level_adj_ref、iv30_adj（7 只；QQQ 0.19033→0.18318，TSM 0.33169→0.31914）。INTC 的 iv30 / iv30_adj 不变。

## 4. 下游链（两个副本各一次，$SP/impact_B_runner.sh；两副本并行运行，耗时含相互争用）
每个副本先 `touch <副本>/.impact_B_T1`，然后按顺序运行；日志 $SP/impact_B_logs_{ctrl,switch}/，结果 $SP/impact_B_results_{ctrl,switch}.tsv
| 脚本 | ctrl rc | ctrl 秒 | switch rc | switch 秒 |
|---|---|---|---|---|
| src/phaseB/build_premium_panel.py | 0 | 52.5 | 0 | 52.5 |
| src/phaseB/build_signals.py | 0 | 4.0 | 0 | 4.0 |
| src/phaseB/backtest_conditional.py | 0 | 18.6 | 0 | 18.7 |
| src/phaseB/verify_phaseB1.py | 0 (18/18) | 1.2 | 0 (18/18) | 1.3 |
| src/phaseB2/build_peers_panels.py | 0 | 50.4 | 0 | 50.3 |
| src/phaseB2/run_intc_specs.py | 0 | 3.1 | 0 | 3.1 |
| src/phaseB2/stats_intc.py | 0 | 645.4 | 0 | 631.0 |
| src/phaseB2/generalize_peers.py | 0 | 10.6 | 0 | 11.6 |
| src/phaseB2/intc_status_now.py | 0 | 1.1 | 0 | 1.0 |
| src/phaseB2/verify_seqsim.py | 0 | 7.1 | 0 | 6.9 |
| src/phaseB2/verify_tests.py | 0 (104/104) | 181.6 | 0 (104/104) | 183.9 |
注意：verify_tests.py 的 part E 在两个副本里都向 yfinance 发出了只读请求（yf_close('AMD'/'AVGO')，无缓存）；verify_seqsim 用已有缓存 data/aux/cache/verify_yf_INTC.csv，未联网。
seqsim 的链缓存签名匹配，未重写 data/aux/cache。

## 5. 比对（$SP/impact_B_bytecmp.sh → $SP/impact_B_bytecmp.tsv；逐格 $SP/impact_B_cmp.py）
`find . -newer .impact_B_T1 -type f ! -path '*/__pycache__/*'`：两个副本各 94 个文件、集合相同：research/phaseB 40、research/phaseB2 52、
data/options 2（premium_panel_dolthub.csv、premium_panel_peers.csv）。

### (a) ctrl vs MAIN：可复现
- 89 个字节一致。
- 5 个只差时间戳：V_status_verify_phaseB1.json / V_status_verify_seqsim.json / V_status_verify_tests.json（仅 generated_at）；
  D_grid_daily_d_arith.csv.gz、D_grid_daily_dlogW.csv.gz（gzip 头 MTIME 字节 4–7 不同；解压后 sha256 三方相同：9e6d2e07…、5ab26312…）。
- 没有随机种子或实质数值差异。

### (b) switch vs ctrl：净效应
- 85 个字节一致（含全部 B1_*、P_*、premium_panel_dolthub.csv、S_expost_by_trigger、S_har_*、S_trigger_episodes、S_signal_corr_median、
  V_verify_phaseB1.csv，以及 research/phaseB2 全部 A_/C_/D_/E_/F_/DE_ 结果与 DEVIATIONS.md）。
- 3 个只差时间戳：D_grid_daily_dlogW.csv.gz（gzip MTIME）、V_status_verify_seqsim.json、V_status_verify_tests.json。
- 9 个实质变化，全部来自 build_signals.py，全部只涉及 TSM：
  1. signals_daily.csv：6,329→6,330 行；新增 (2026-09-25, TSM)：source_used=cboe_snapshot，iv30 0.319143，iv_call_25d 0.336，iv_put_25d 0.3223，
     skew_25d +0.0137，iv60/term_slope NaN，iv30_pct_252obs 38.95、iv30_pct_126obs 16.67（与 2019–20 的观测比较），rv63 0.3996，iv_over_rv63 0.799，
     vrp_exante 0.0350，rv_fwd21/vrp_expost NaN，earnings_in_30d True（下次财报 2026-10-15），trig_skew_pos True，其余触发 False。共同行 0 格变化。
  2. S_coverage.csv（TSM 行 7 格）：n 172→173，end 2020-12-02→2026-09-25，n_2024_26_per_yr NaN→1，iv60_cov 0.4477→0.4451，
     iv60_bracketed_cov 0.1628→0.1618，expost_cov 1→0.9942，spot_cov 1→0.9942。
  3. S_signal_stats.csv（TSM 行 16 格）：n 172→173，iv30_p50 0.3447→0.3445，skew_p50 −0.02855→−0.0281，vrpx_p50 0.02443→0.02449，
     e30_rate 0.3198→0.3237，e60_rate 0.6337→0.6358 等。
  4. S_trigger_freq.csv（TSM 行 11 格）：n 172→173，trig_skew_pos_n 40→41，earnings_in_30d_n 55→56，各触发比例分母 +1。
  5. S_trigger_regime.csv：新增一行 (TSM, 2025-今)，n=1，earnings_in_30d_n=1，其余 0。
  6. S_earnings_domination.csv（TSM 6 行 38 格）：如 ivpct252 lift 3.075→2.998，skew_pos n_trig 40→41、lift 1.276→1.337。
  7. S_signal_corr_by_ticker.csv（TSM 9 行 72 格，最大变化约 0.02）。
  8. S_signal_corr_pooled.csv（72 格，最大绝对差 0.00025，两位小数无变化）。
  9. S_signals.md：第 3 行面板行数 6,329→6,330；§0 第 6 点"TSM 只有 172 个观测"→"173 个观测（2019-05→2020-12…）"（与括号内区间自相矛盾）；
     §1–§5 表的 TSM 行（172→173、end、若干比例）；第 300 行硬编码"172 个观测"（build_signals.py:679）未变 → 同一文件前后说法不一。

## 6. 正本引用
在 MAIN 当前版本中查找（RF、STRATEGY、HANDOFF、verify_doc_numbers.py；另查了新草稿 research/BRIEFING.md）：
- 唯一被引用的变化是 S_signal_stats.csv 的 TSM n：verify_doc_numbers.py 锚点 RF2-11（a_rf2_11：`n = int(csv(SST).set_index("ticker").at["TSM", "n"])`）
  在 RF §2 第 11 条里找"2019–20 的 {n} 天"。
- 实测：在两个副本里分别运行 verify_doc_numbers.py（副本自带的基线版本，以及 MAIN 当前版本的快照 $SP/impact_B_docsnap/，--strategy/--findings 指向快照文档，
  --out-dir $SP/impact_B_vdn_{ctrl,switch}/{own,mainsnap}）：ctrl 与 switch 唯一的差别是 RF2-11 由 passed 变为 failed（"找不到：2019–20 的 173 天"）。
  另有 paths-STRATEGY 在两个副本里都失败（L1254 `work/raw/...` 指向同级 Codex 目录，副本位置没有），与切换无关。
- 其他锚点（S0.6-1、S2.3-1、RF2-10 读 signals_daily 的 vrp_expost，只取五只主名）不变。RF §9.6 的"57–83%""2.3–9.8 倍""基准 34%"只用五只主名，不变。
- research/BRIEFING.md 第 66、144 行引用"2019–20 的 172 天"（briefing_numbers.md 第 91 项挂在 RF2-11 上）。

## 7. 机制
- B-1 面板（build_premium_panel.py:50 TICKERS 含 TSM；:88–93 只取 direct_db/chain_computed 行的 iv30/hv30；:258–259 按 (date,ticker) 左连接到链行）：
  TSM 的 DoltHub 链文件止于 2020-12-02（176 个文件），2026-09-25 没有 TSM 链行可接；DoltHub 五只的 iv30/hv30 未变 → 面板字节一致。
- 信号面板（build_signals.py:57 TICKERS 含 TSM；:94–95 按 source_category ∈ {direct_db, chain_computed} 取行作日期骨架）：TSM 2026-09-25 由 proxy_model 变为
  chain_computed，因此新增一行；百分位按"前 252/126 个观测"计数（:116–126，prior = x[max(0, i - win):i]），跨越 2020-12→2026-09 的空档，与 2019–20 的值比较。
  iv60 取自 dolthub_chain_iv_daily_v2.csv 的 iv60_kept（:102–110），不读主表 iv60，所以五只的 iv60 变化不进入信号。
- 回测（backtest_conditional.py:74–77 起点 = 面板中有效报价行；:165–168 信号左连接到这些行）：TSM 新信号行没有面板行可连接；
  另外 2026-09-25 是最后一个价格日（data/prices_close.csv、data/aux/prices_unadj.csv 均止于此），任何名字都没有前瞻结果。B1_* 全部不变。
- verify_phaseB1.py:84–88 只用 INTC 的主表 iv30（未变）。
- B-2：seqsim.py:259 与 verify_seqsim.py:137–139 只读 INTC 的 iv30/iv30_adj（未变）；INTC 的 signals_daily 行未变；同业面板读原始 DoltHub
  （build_peers_panels.py:40、generalize_peers.py:41），不读主表 → B-2 全部结果不变。

## 8. 需要的修改（只在切换后重跑 build_signals.py 时才需要）
1. src/strategy/verify_doc_numbers.py 锚点 RF2-11：把 TSM 天数的口径从"S_signal_stats TSM n"改为"signals_daily 中 TSM 在 2021-01-01 之前的行数"，
   RF §2 第 11 条的"2019–20 的 172 天"保持不变（172 是真实的 2019–20 天数；改成 173 会是错的）。
2. src/phaseB/build_signals.py:532 的 S_signals.md 模板：把"TSM 只有 {n} 个观测（2019-05→2020-12…）"改为分开计数，重跑后与 :679 的硬编码"172"一致。
3. 可选：先在 build_signals.py:95 排除 source_used == 'cboe_snapshot' 的行，这样切换对 B 链完全没有影响（原因：孤立快照日的百分位与 2019–20 比较，没有意义）。

## 9. 已验证的根因方案（第 3 个副本）
    cp -c -R $SP/impact_B_switch $SP/impact_B_switch_opt3
    # build_signals.py:95 追加条件 & (m['source_used'] != 'cboe_snapshot')
    $PY src/phaseB/build_signals.py        # rc 0，日志 $SP/impact_B_opt3_build_signals.log
结果：写出的 15 个文件（signals_daily.csv、全部 S_*.csv、S_signals.md）与 ctrl **逐字节一致**。build_signals 下游的结果在 switch 与 ctrl 之间本来就一致，
所以加这一行后，切换对整个 B-1/B-2 链没有影响，RF2-11 与 BRIEFING 都不用改。
代价：以后如果 data/options/iv_history 的主表并入每日 cboe_snapshot 行，这些行也不会进 B-1 信号面板；目前每日快照写在 data/forward/D/iv_master/，
build_signals 不读那里。

## 10. 另外写入副本的文件（在第 5 节的 find 之后）
- 两个副本的 src/strategy/_vdn_mainsnap.py（MAIN 当前 verify_doc_numbers.py 的拷贝，用来对副本数据核对 MAIN 文档）；输出在 $SP/impact_B_vdn_*。
- 两个副本的 research/phaseA 未改动（phaseA 的 F_* 只在 switch 副本里由 build_iv_master 改写，见第 3 节）。
