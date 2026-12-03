# Phase A / F：历史隐含波动率（IV）来源——合并、交叉验证与 Phase B 可用性结论

> **修订（2026-09-27 晚）**：按合规规则，AlphaQuery 的 756 行（12 只 × 63 天，抓取时违反该站 Terms of Use 禁自动化条款）已从主表 `iv30_daily_master.csv` 中排除（`build_iv_master.py --exclude alphaquery`）。原始文件保留在 `raw/alphaquery/` 仅作口径校验记录，不再滚动抓取。排除后 CRWV/NBIS/CBRS 没有任何真实 IV，SOXX/SMH 只有 VXSMH 指数代理（2025-09 起）与 hf 非恒定期限值。〔已修订 2026-09-28：主表切换为"真实快照优先"后，2026-09-25 一天改用 Cboe 快照（`cboe_snapshot`，chain_computed，rank 3）。这 5 只因此各有 1 天真实值；同日 TSM、QQQ 的 iv30 也改为快照值，12 只的 iv60 由 proxy 改为快照值，7 只补上 25Δ。DoltHub 五只的 iv30 不变。〕下表为排除后的 2018+ 覆盖（由 `F_coverage_matrix.csv` 重新汇总），§0 与 §2 中的旧数字以此表为准。

| 标的 | 2018+ 天数 | 真实 30d IV 天数 | 非代理天数 | 仅 proxy 天数 | 真实 IV 起止 | 主来源（按年） |
|---|---|---|---|---|---|---|
| NVDA | 2195 | 1236 | 1642 | 553 | 2019-02-08 → 2026-09-25 | proxy/dolthub |
| GOOGL | 2195 | 1234 | 2193 | 2 | 2019-02-08 → 2026-09-25 | cboe_indices/dolthub |
| TSM | 2195 | 173 | 964 | 1231 | 2019-05-10 → 2020-12-02；2026-09-25（Cboe 快照） | proxy/dolthub/hf_gauss314 |
| MU | 2195 | 1231 | 1641 | 554 | 2019-02-08 → 2026-09-25 | proxy/dolthub |
| INTC | 2195 | 1236 | 1644 | 551 | 2019-02-08 → 2026-09-25 | proxy/dolthub |
| LITE | 2195 | 1220 | 1625 | 570 | 2019-05-24 → 2026-09-25 | proxy/dolthub |
| CRWV | 316 | 1 | 1 | 315 | 2026-09-25（Cboe 快照，1 天） | proxy |
| NBIS | 424 | 1 | 1 | 423 | 2026-09-25（Cboe 快照，1 天） | proxy |
| CBRS | 33 | 1 | 1 | 32 | 2026-09-25（Cboe 快照，1 天） | proxy |
| SOXX | 2195 | 1 | 1197 | 998 | 2026-09-25（Cboe 快照，1 天） | proxy/hf_gauss314/cboe_indices |
| SMH | 2195 | 1 | 1197 | 998 | 2026-09-25（Cboe 快照，1 天） | proxy/hf_gauss314/cboe_indices |
| QQQ | 2195 | 1997 | 2195 | 0 | 2018-01-02 → 2025-12-15；2026-09-25（Cboe 快照） | github_sks/cboe_indices |


日期 2026-09-27。脚本 `src/data_providers/build_iv_master.py`（一次运行约 10 s，全部产物可重现）。主表 `data/options/iv_history/iv30_daily_master.csv`，长表 `data/options/iv_history/iv30_daily_all_sources.csv`，明细 `research/phaseA/F_*.csv`、`F_master_summary.json`。所有数字来自脚本输出。**2026-09-27 晚由 `src/data_providers/verify_iv_master.py` 独立核查并修订（§8），本文数字为修订后重跑结果。**用户约束：无 TWS、无付费数据；只用公开可访问、免注册的渠道。

---

## 0. 一句话结论

**免费公开互联网上能拿到的"真实 30 天 IV"历史，只覆盖本项目 12 只标的中的 6 只、且都从 2019 年起**：NVDA/GOOGL/MU/INTC/LITE 2019-02-08 → 2026-09-25（DoltHub 开放数据库，2024 年中起逐日，之前每周 1–3 点），QQQ 2018-01-02 → 2025-12-15（GitHub 上的完整历史期权链）。GOOGL/QQQ 另有 CBOE 官方 VIX 式指数逐日全历史（2011/2009 起），SMH/SOXX 只有 2025-09-16 起的一年。**TSM 2020-12 之后、SOXX/SMH 2025-09 之前、以及 CRWV/NBIS/CBRS 的全部历史，公开互联网上不存在**——这几段只能用本地重建的 proxy（误差 3–8 个波动率点）或从今天起自建。2018-01 → 2019-02 这一年，除 GOOGL(VXGOG)/QQQ(期权链) 外所有单股都没有真实 IV。

| 标的 | 2018 起交易日 | 真实 30d IV 天数（占比） | 非 proxy 天数（占比） | 真实 IV 起点 | 主要来源 |
|---|---|---|---|---|---|
| NVDA | 2195 | 1236 (56%) | 1642 (75%) | 2019-02-08 | dolt 1217 / proxy 553 / hf 402 / dolthub_chain 19 / wayback_yahoo 4 |
| GOOGL | 2195 | 1234 (56%) | 2193 (100%) | 2019-02-08 | VXGOG 2711 / dolt 1214 / dolthub_chain 20 / wayback_yahoo 5 / proxy 2 |
| TSM | 2195 | 173 (8%) | 964 (44%) | 2019-05-10（止 2020-12-02；另 2026-09-25 Cboe 快照 1 天） | proxy 1231 / hf 782 / dolt 172 / wayback_yahoo 10 / cboe_snapshot 1 |
| MU | 2195 | 1231 (56%) | 1641 (75%) | 2019-02-08 | dolt 1212 / proxy 554 / hf 407 / dolthub_chain 19 / wayback_yahoo 3 |
| INTC | 2195 | 1236 (56%) | 1644 (75%) | 2019-02-08 | dolt 1216 / proxy 551 / hf 405 / dolthub_chain 20 / wayback_yahoo 3 |
| CRWV | 316（2025-06-25 起） | 1 (0%) | 1 (0%) | 2026-09-25（仅 Cboe 快照 1 天） | proxy 315 / cboe_snapshot 1 |
| NBIS | 424（2025-01-17 起） | 1 (0%) | 1 (0%) | 2026-09-25（仅 Cboe 快照 1 天） | proxy 423 / cboe_snapshot 1 |
| LITE | 2195 | 1220 (56%) | 1625 (74%) | 2019-05-24 | dolt 1203 / proxy 570 / hf 403 / dolthub_chain 17 / wayback_yahoo 2 |
| CBRS | 33（2026-08-11 起） | 1 (3%) | 1 (3%) | 2026-09-25（仅 Cboe 快照 1 天） | proxy 32 / cboe_snapshot 1 |
| SOXX | 2195 | 1 (0%) | 1197 (55%) | 2026-09-25（仅 Cboe 快照 1 天） | proxy 998 / hf 935 / VXSMH 258 / wayback_yahoo 3 / cboe_snapshot 1 |
| SMH | 2195 | 1 (0%) | 1197 (55%) | 2026-09-25（仅 Cboe 快照 1 天） | proxy 998 / hf 937 / VXSMH 258 / wayback_yahoo 1 / cboe_snapshot 1 |
| QQQ | 2195 | 1997 (91%) | 2195 (100%) | 2018-01-02（链止 2025-12-15；另 2026-09-25 Cboe 快照 1 天） | VXN 2288 / sks 1996 / cboe_snapshot 1 |

"真实 30d IV" = 直接数据库值、图表接口值、或由含供应商 IV/希腊值的历史期权链插值到 30 天；"非 proxy" 再加上 VIX 式指数代理、hf_gauss314 的全到期日 ATM IV，以及 Wayback/Yahoo 锚点（`chain_anchor`，主表 31 行、24 行为单到期日外推——核查后不再计入"真实"，§8）。

---

## 1. 主表怎么用

`iv30_daily_master.csv`（24,406 行，12 只标的；GOOGL/QQQ 因 CBOE 指数追溯到 2011/2009）。每 (date, ticker) 一行：

| 列 | 含义 |
|---|---|
| `iv30` `iv60` `iv_call_25d` `iv_put_25d` `hv30` | 逐字段按来源优先级取第一个非空值（小数，0.35 = 35%）。`iv60`/25Δ/`hv30` 各有 `*_source` 列说明来自哪一源 |
| `source_used` `method` `source_category` `source_rank` | `iv30` 的来源、该源的方法标签、类别、优先级档 |
| `n_sources_available` / `n_real_sources` | 该日有非空 iv30 的来源数 / 其中真实 30d 口径来源数 |
| `iv30_adj` `level_adj_factor` `level_adj_ref` | `iv30` × 常数水平因子。因子 = 与该源重叠天数最多的真实源 / 该源 的中位比值（重叠 ≥20 日，并列按优先级；`F_level_adj_factors.csv`）。把 VXGOG(×0.934, vs dolthub 1,212 日)/VXN(×0.912, vs github_sks 1,996 日；核查前按"优先级最高的真实源"误用 63 日的 alphaquery 得 0.886)/VXSMH(SMH ×0.918, SOXX ×1.037, 仅 63 日 alphaquery 可用；〔已修订 2026-09-28：排除 AlphaQuery 后没有重叠 ≥20 日的真实源，现行因子为 1.0，见 `F_level_adj_factors.csv`〕)、hf(QQQ ×0.952)、proxy 拉到 ATM-30d 水平；真实源因子=1 |

来源优先级（任务规定：直接数据库 > 图表接口 > 期权链计算 > 指数代理 > proxy）及本次实现：

| 档 | 来源 `source_used` | 类别 | 覆盖 | 说明 |
|---|---|---|---|---|
| 1 | `dolthub` | direct_db | NVDA GOOGL MU INTC LITE 2019-02→今；TSM 2019-05→2020-12 | iv30/hv30 直接值；iv60/25Δ 由同库 EOD 链（供应商 IV+Greeks）插值 |
| 2 | `alphaquery` | chart_api | 12 只，2026-06-29→09-25（63 日） | 30/60/90 天 iv-mean 直接值。**ToS 禁自动化**（核查定为严重合规问题，数据保留但已门控，§8）|
| 3 | `wayback_cboe` `github_sks` `dolthub_chain` `cboe_snapshot` | chain_computed | NVDA/MU 各 1 点；QQQ 2018-01→2025-12；dolthub 6 只（只在直接值缺失的 89 天顶上）；cboe_snapshot：12 只 2026-09-25（`iv_summary_2026-09-27.csv`，Cboe 延迟报价快照；iv30 只替换 TSM/CRWV/NBIS/CBRS/QQQ/SMH/SOXX 的代理值，iv60 替换 12 只的 proxy，25Δ 补 7 只） | 真实历史链 + 供应商 IV/Greeks → 30 天方差插值 + 25Δ |
| 4 | `wayback_yahoo` | chain_anchor（不计入"真实"） | 9 只 71 个稀疏点（主表用到 31 个） | Yahoo 模型 IV，24/31 为单到期日外推（`method=yahoo_single_expiry_atm`），仅锚点 |
| 5 | `cboe_indices` | index_proxy | GOOGL(VXGOG) QQQ(VXN) SMH/SOXX(VXSMH) | VIX 式含 skew 溢价，高于 ATM 5–13% |
| 6 | `hf_gauss314` | atm_nonconst_tenor | NVDA GOOGL TSM MU INTC LITE SOXX SMH QQQ 2019-10-14→2023-07-28 | **全到期日汇总的 ATM IV，不是 30 天口径** |
| 7 | `proxy` | proxy_model | 12 只 2018→今（新股自上市+窗口） | `iv_proxy.py`：VXN×beta + 特有波动 + HAR-RV + 财报跳变 |

**对任务层级的一处有据偏离**：hf_gauss314（第 6 档）排在 CBOE 指数（第 5 档）之后，而不是作为"期权链计算"排在指数之前。理由是实测：hf 与 dolthub 直接值相关 0.86–0.92、**逐日变化相关只有 0.39–0.58**、财报前后 pre/post 中位仅 1.04–1.08（真实 1.20–1.30，见 §4.4）；而 VXGOG/VXN 与直接值相关 0.984/0.986、变化相关 0.91/0.95、财报抬升完整保留。这只影响 GOOGL（404 天改用 VXGOG）和 QQQ（2 天）。对没有指数的 7 只，hf 仍是 proxy 之上唯一的真实期权数据。

**被排除的重复文件**（同目录下仍在，勿重复并入）：`dolthub_iv_daily_v2.csv`（与主文件 6,330 行逐行相同）、`dolthub_chain_iv_daily_v2.csv`（早期快照）、`cboe_volindex_iv_daily.csv`（与 `cboe_indices_iv_daily.csv` 的 GOOGL/QQQ 差 <1e-15）、`sks_options_iv_daily.csv`（与 `github_historic_options_dataset_iv_daily.csv` 是同一 GitHub 数据集的两次独立处理，iv30 最大差 0.004，保留带 hv30 的后者）、`marketdata_iv_daily.csv`/`eodhd_iv_daily.csv`（仅 AAPL 演示行）、`atm_iv_daily.csv`（自建快照，列结构不同，只用于 §4.2 对照）。另有 2 行 CBOE 指数落在股市休市日（2021-04-02、2021-12-24）按 `prices_close.csv` 交易日历剔除。

---

## 2. 覆盖矩阵（ticker × 年，2018 起；格子 = 天数 + 主来源）

| | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|
| NVDA | 251 proxy | 252 proxy | 253 dolt | 252 dolt | 251 dolt | 250 dolt | 252 dolt | 250 dolt | 184 dolt |
| GOOGL | 251 VXGOG | 252 VXGOG | 253 dolt | 252 dolt | 251 dolt | 250 dolt | 252 dolt | 250 dolt | 184 dolt |
| TSM | 251 proxy | 252 proxy | 253 dolt | 252 hf | 251 hf | 250 hf | 252 proxy | 250 proxy | 184 proxy |
| MU | 251 proxy | 252 proxy | 253 dolt | 252 dolt | 251 dolt | 250 dolt | 252 dolt | 250 dolt | 184 dolt |
| INTC | 251 proxy | 252 proxy | 253 dolt | 252 dolt | 251 dolt | 250 dolt | 252 dolt | 250 dolt | 184 dolt |
| CRWV | — | — | — | — | — | — | — | 132 proxy | 184 proxy |
| NBIS | — | — | — | — | — | — | — | 240 proxy | 184 proxy |
| LITE | 251 proxy | 252 proxy | 253 dolt | 252 dolt | 251 dolt | 250 dolt | 252 dolt | 250 dolt | 184 dolt |
| CBRS | — | — | — | — | — | — | — | — | 33 proxy |
| SOXX | 251 proxy | 252 proxy | 253 hf | 252 hf | 251 hf | 250 hf | 252 proxy | 250 proxy | 184 VXSMH |
| SMH | 251 proxy | 252 proxy | 253 hf | 252 hf | 251 hf | 250 hf | 252 proxy | 250 proxy | 184 VXSMH |
| QQQ | 251 sks | 252 sks | 253 sks | 252 sks | 251 sks | 250 sks | 252 sks | 250 sks | 184 VXN |

"主来源"= 该年占比最高者。**注意 dolthub 在 2019–2023 是稀疏采样**（NVDA 逐年真实点数 47 / 152 / 146 / 144 / 137，2024 年 172，2025 年起逐日 243）；它是主来源但 2020–2023 只占约 55–60%，其余交易日由 hf（2019-10→2023-07）与 proxy（2023-08→2024-06 约 125 天）填。真实 30d IV 天数 / proxy-only 天数逐年见 `F_coverage_matrix.csv`（列 `n_days_real30`、`n_days_proxy_only`），要点：

- NVDA/MU/INTC/LITE 的 proxy-only 段：2018 全年（251）、2019 大部分（167–183）、2023-08→12（~50）、2024-01→06（76）。
- TSM proxy-only：2018、2019 大部分、2023-08 → 2026-09-24 共 791 天（dolthub 2020-12 移出 ADR 之后再无真实来源；AlphaQuery 已排除；2026-09-25 为 Cboe 快照）。
- SOXX/SMH proxy-only：2018、2019 大部分、2023-08 → 2025-09-15（VXSMH 公开 CSV 起点）。
- QQQ 无 proxy 天；GOOGL 仅 2 天。

---

## 3. 各渠道结论（调研 6 条线合并）

| 渠道 / provider | 拿到什么 | 许可证 / 条款要点 | 质量 | 主要死胡同 |
|---|---|---|---|---|
| **DoltHub `post-no-preference/options`**（`dolthub_provider.py`；只读 SQL API，免 key） | `volatility_history`：NVDA GOOGL MU INTC LITE 2019-02-08→2026-09-25 的 30 天 IV + 30 日 HV 直接值（6,330 行去重后）；TSM 仅 2019-05→2020-12-02；`option_chain` EOD 链（~4 个到期日/日，供应商 IV+Greeks）→ 25Δ call/put（99.7% 行）、iv60（15% 行）。姊妹库 `earnings` 覆盖 12 只财报日期与一致预期 EPS 历史快照 | **CC BY-SA 4.0**（库内 LICENSE.md）：署名 "post-no-preference/options on DoltHub"，派生数据集须同许可；上游供应商不明 | iv_current 与 CBOE 官方 iv30 一致（NVDA 0.2999 vs 0.3003）；hv30 用 `prices_close.csv` 复算到 4 位一致；链推算 iv30 vs 直接值 corr 0.996、MAD 0.8 pt。日期戳含周六/假日已归并。2019 周频、2020–23 每周 3 点、2024 起逐日；96 行 iv 空 | 无 QQQ/SOXX/SMH/CRWV/NBIS/CBRS；ADR 2020-12 整体移出；API 每次 ≤1,000 行、~55 s 超时，只能按 (date, symbol) 点查（~6,500 次请求 ≈ 2 h）；官方 `dolthub/options` 是止于 2024-11 的旧镜像；本机无 dolt CLI |
| **CBOE 波动率指数 CSV**（`cboe_indices_provider.py`；`cdn.cboe.com/api/global/us_indices/daily_prices/<IDX>_History.csv`，免 key） | GOOGL←VXGOG 2011-01-07→今 3,948 行（代理：GOOG C 类期权）；QQQ←VXN 2009-09-14→今 4,287 行（NDX 期权）；SMH←VXSMH 2025-09-16→今 259 行（精确）；SOXX←VXSMH（借用）；另 SPY←VIX 与 33 个市场级指数 | cboe.com/terms：个人非商业使用，**不得再分发、不得据此做金融产品/指数** | VIX 式（全执行价 OTM 方差互换式加权）含 skew 溢价：VXGOG/dolthub 中位比 1.071，VXN/QQQ 链 1.096，VXSMH/SMH ATM 1.089；相关 0.984–0.986，变化相关 0.91–0.95；无缺口无空值 | 其余 8 只无任何 CBOE 指数（VXNVDA 等 40 个猜测符号全部 403，2,464 条目录确认）；VXSMH 方法论称 2022 起但公开 CSV 只从 2025-09-16；其余 CBOE 免费文件（market statistics、cone、DataShop 样本）无单股 IV 历史 |
| **GitHub `waterscep/sks-options-dataset-hist`**（`github_dataset_provider.py` / `sks_options_provider.py`；LFS parquet 匿名下载） | **QQQ 2018-01-02→2025-12-15 完整逐日 EOD 期权链**（每日 2.9k–12k 合约、17+ 到期日，bid/ask/mark/last/vol/OI/IV/Greeks）→ iv30/iv60/25Δ/hv30 全有（1,996 天） | 仓库 MIT，但原仓库 `philippdubach/historic-options-dataset` 已消失、未记录数据来源（列结构 = Alpha Vantage 付费 HISTORICAL_OPTIONS）→ 个人研究可用，**勿商用再分发** | vs VXN corr 0.986；供应商 IV 有 0.0149/9.995 哨兵值已过滤；无离群日 | 仓库只有 QQQ/SPY/IWM；同一数据被两条线各下载一次（`raw/github_sks_options/` 518 MB 与 `raw/github_historic_options_dataset/` 513 MB，可删其一） |
| **HuggingFace `gauss314/options-IV-SP500`**（`hf_gauss314_provider.py`；523 MB CSV 匿名下载） | NVDA GOOGL GOOG TSM MU INTC LITE QQQ SMH SOXX 2019-10-14→2023-07-28 各 ~935 行：ATM_IV（全到期日汇总）、sOTM/OTM/ITM IV、hv_20..200 | Apache-2.0；上游报价商未记录 | **不是固定 30 天口径**：vs dolthub corr 0.86–0.92、MAD 3.3–4.6 pt、逐日变化相关 0.39–0.58、财报 pre/post 仅 1.04–1.08；中位比 0.975–1.024（水平无偏） | 无 CRWV/NBIS/CBRS；无 hv30（只有 20/40/60）；2023-07 后停止 |
| **AlphaQuery 图表 JSON**（`alphaquery_provider.py`；`/data/option-statistic-chart`，免 key） | 12 只全部，2026-06-29→09-25 各 63 日：iv-mean 30/60/90、iv-call/put 30、HV30（756 行） | **Terms of Use (d) 明文禁止任何 scraper/bot/自动化访问**；个人非商业、禁再分发；匿名深度 ≈3 个月。两条调研线处理不一：一条只做了 1 次验证调用，另一条对 12 只各发 6 请求（本次并入的即这 756 行）。provider 默认 `PermissionError`，须显式 `acknowledge_terms=True`——**核查发现原代码并无此门控、且用浏览器 UA + Referer + X-Requested-With 伪装成页面 XHR；2026-09-27 已改为真实门控 + 描述性 UA**（§8）| 与 dolthub 直接值 corr 0.9985–0.9999、MAD 0.16–0.29 pt；与今日 CBOE 链 ATM 11/12 只差 ≤0.65 pt | 深度填不了 2018→；再自动化抓取与 ToS 冲突——**建议 Phase B 不再滚动抓取**，改用 `snapshot_option_chains.py` 自建 |
| **Wayback Machine：Yahoo 期权页 / Cboe 延迟报价 JSON 存档**（`wayback_provider.py`、`wayback_yahoo_*.py`、`wayback_cboe_build.py`） | Yahoo：9 只 71 个可用 iv30 锚点（2017–2025，集中 2019–2022；NVDA 21、MU 12、GOOGL 10、TSM 10、INTC 9、LITE 5、SOXX 3、SMH 1）；Cboe：NVDA 2023-03-24、MU 2026-06-05 两个全链锚点（真实 Greeks） | archive.org ToS（非商业研究）；内容版权归 Yahoo/Cboe | Cboe 锚点插值 iv30 与 Cboe 自算差 0.05–0.2 pt（验证了方法）；Yahoo 点 vs dolthub NVDA corr 0.964、MAD 2.6 pt，误差 ±10%；24/31 并入行是单到期日外推 | 2023–24 密集存档全部来自 Common Crawl、正文截断 1 MiB 丢失链 JSON；2016–17 与 2023-03 版式不含链；CRWV/NBIS/CBRS 只有 7 天/LEAPS 页无可用 iv30；marketchameleon/alphaquery/optionistics/barchart/optioncharts 存档无数值 |
| **免费层期权 API**（`marketdata_provider.py` `eodhd_provider.py` `massive_provider.py` `databento_provider.py`，`fetch_free_tier_iv_history.py`） | 项目标的 **0 行**（全部需注册，未注册）。用免 token 的 AAPL 验证了"历史期权价格 → BS 反推 IV"管线：vs 官方 IV 均差 0.0031，vs EODHD 供应商 IV 差 ≤0.0032 | marketdata.app Free Forever 1 年历史（个人非商业）；Polygon/Massive Basic 2 年 EOD（5 次/分）；Databento 无免费层（注册赠 $125）；EODHD 期权为 $29.99/月 add-on。均禁再分发 | 14 家里没有一家免费层直接给历史 IV；最多给 1–2 年历史价格 | ThetaData/ORATS/Unusual Whales/IVolatility/Finage 无免费层；Tradier sandbox 无历史链；Twelve Data 无期权；OptionsData.io 域名消亡；Nasdaq Data Link 被 Incapsula 拦；Intrinio sandbox 无法核实 |
| **公开财经网站图表接口**（`optioncharts_provider.py` 等） | 除 AlphaQuery 外 0 | optioncharts ToS 禁下载、历史 IV 付费墙；marketchameleon 拒绝页明示禁爬；barchart `/proxies/` 与 tradingview `/options/` 被 robots 禁 | — | optionistics Cloudflare 挑战；ivolatility 免费页已下线；nasdaq.com 链 JSON 无 IV；stockanalysis 无 IV；tradingview scanner IV 字段全 null |
| **IV 代理重建**（`iv_proxy.py`；本地计算） | 12 只 2018→今逐日 iv30/iv60/hv30 proxy（新股自上市 + 21/40 日窗口） | 本地计算无第三方许可；校准依赖 CBOE 指数与 dolthub，再分发受其条款约束 | 样本外 vs CBOE 真实单股指数 RMSE 3.3–5.4 pt、相关 0.86–0.93；vs dolthub（本次）corr 0.875–0.935、MAD 2.7–5.9 pt；**新股极差**（vs AlphaQuery：NBIS MAD 18.5 pt、CBRS 11.9、CRWV 7.2） | 无 skew；iv60 只是方向；单日校准噪声 ±10–20% |
| **开放数据集其他**（Kaggle / data.world / 商业站样本） | 0 | Kaggle `kylegraupe/*`（CC0，NVDA/QQQ 2020Q1–2022Q4 逐日全链）**需登录下载**，按规则未做；HF `1a1a11a/optionsData` gated；HF `siddharthmb/stocks-options` 9.1 GB = DoltHub 全量转储（未下） | — | data.world 搜索需 token；商业站样本均单日 |

---

## 4. 交叉验证

### 4.1 任意两源重叠区间（`F_crossval_pairs.csv`，88 对；节选）

| 标的 | A vs B | n | corr | 变化 corr | 平均绝对差 (pt) | 中位比 A/B (p05–p95) | 判读 |
|---|---|---|---|---|---|---|---|
| NVDA | dolthub vs alphaquery | 62 | 0.9985 | 0.976 | 0.17 | 0.999 (0.990–1.007) | 两个独立"直接值"口径相同 |
| MU / INTC / LITE / GOOGL | dolthub vs alphaquery | 61–62 | 0.9992–0.9999 | 0.985–0.996 | 0.16–0.29 | 0.997–0.998 | 同上 |
| NVDA | dolthub vs dolthub_chain | 1214 | 0.993 | 0.923 | 0.69 | 0.999 (0.965–1.036) | 库内直接值与链插值互证 |
| GOOGL | dolthub vs VXGOG | 1212 | 0.984 | 0.911 | 2.32 | 0.934 (0.857–0.985) | 指数高 7%，比值有时变 |
| QQQ | github_sks vs VXN | 1996 | 0.986 | 0.947 | 2.19 | 0.912 (0.822–0.975) | 指数高 10% |
| QQQ | alphaquery vs VXN | 63 | 0.994 | 0.963 | 2.70 | 0.886 | 同上，近期差更大 |
| SMH / SOXX | alphaquery vs VXSMH | 63 | 0.998 / 0.996 | 0.95 / 0.84 | 3.92 / 1.84 | 0.918 / 1.037 | SOXX 借 VXSMH 反而偏低 4% |
| NVDA | dolthub vs hf_gauss314 | 526 | 0.869 | 0.567 | 4.55 | 1.024 (0.870–1.261) | 水平无偏但逐日噪声大 |
| MU / INTC / LITE / GOOGL | dolthub vs hf_gauss314 | 522–526 | 0.862–0.924 | 0.39–0.58 | 3.3–4.0 | 0.975–1.005 | 同上 |
| QQQ | github_sks vs hf_gauss314 | 933 | 0.944 | 0.548 | 2.47 | 0.952 | 同上 |
| NVDA | dolthub vs proxy | 1217 | 0.890 | 0.664 | 3.99 | 0.980 (0.824–1.175) | proxy 拟合内 |
| MU / INTC / LITE / GOOGL | dolthub vs proxy | 1203–1216 | 0.875–0.935 | 0.47–0.62 | 2.7–5.9 | 0.963–1.003 | 同上 |
| TSM | dolthub vs proxy | 172 | 0.909 | 0.556 | 3.86 | 0.949 | 短样本 |
| CRWV / NBIS / CBRS | alphaquery vs proxy | 63 / 63 / 33 | 0.84 / 0.72 / 0.84 | 0.56 / 0.06 / 0.57 | 7.2 / **18.5** / 11.9 | 0.975 / 1.005 / 0.878 | **新股 proxy 不可靠** |
| NVDA | dolthub vs wayback_yahoo | 16 | 0.964 | 0.934 | 2.59 | 0.978 | Wayback 锚点大体可信 |
| GOOGL | wayback_yahoo vs VXGOG | 10 | 0.961 | 0.946 | 3.24 | 0.928 | 与 dolthub/VXGOG 比值一致 |

**来源切换带来的噪声（重要）**：在 2019-10-14→2023-07-28 这段 dolthub（每周 3 点）与 hf_gauss314（逐日）交替的窗口里，主表 `iv30` 在来源切换日的平均绝对日变化是同源相邻日的约 2 倍（NVDA 4.71 vs 2.22 pt、MU 3.83 vs 1.91、INTC 3.87 vs 1.87、LITE 4.16 vs 2.32；切换日约 745/950 天）。`iv30_adj` 的常数因子能消掉指数代理的水平偏差（GOOGL 切换日 3.15→2.09 pt、QQQ 2.97→1.60（VXN 因子改为 0.912 后重算；该窗口 QQQ 仅 4 个切换日）、SOXX 6.05→4.15），**但消不掉 hf 的逐日噪声**（NVDA 4.59、MU 3.83 不变）。

### 4.2 各源最新值 vs 今日快照 `iv_summary_2026-09-27.csv` 的 `atm_iv_30d`（`F_latest_vs_snapshot.csv`）

| 标的 | 快照 ATM30 | alphaquery | dolthub | dolthub_chain | cboe_indices | proxy |
|---|---|---|---|---|---|---|
| NVDA | 0.3036 | 0.3031 (−0.05) | 0.2999 (−0.37) | 0.3066 (+0.30) | — | 0.3239 (+2.02) |
| GOOGL | 0.3296 | 0.3086 (−2.11) | 0.3128 (−1.68) | 0.3226 (−0.70) | 0.3362 (+0.66) | 0.3056 (−2.40) |
| TSM | 0.3191 | 0.3225 (+0.33) | 0.3817（2020-12-02，陈旧） | — | — | 0.3494 (+3.03) |
| MU | 0.6051 | 0.6020 (−0.31) | 0.6025 (−0.26) | 0.6176 (+1.26) | — | 0.6517 (+4.66) |
| INTC | 0.7334 | 0.7296 (−0.38) | 0.7279 (−0.55) | 0.7294 (−0.40) | — | 0.6738 (−5.96) |
| CRWV | 0.6869 | 0.6872 (+0.04) | — | — | — | 0.7196 (+3.27) |
| NBIS | 0.7540 | 0.7475 (−0.65) | — | — | — | 0.7925 (+3.84) |
| LITE | 0.6842 | 0.6835 (−0.07) | 0.6816 (−0.26) | 0.6959 (+1.16) | — | 0.7560 (+7.17) |
| CBRS | 0.7089 | 0.7078 (−0.11) | — | — | — | 0.7508 (+4.19) |
| SOXX | 0.3862 | 0.3855 (−0.07) | — | — | 0.3722 (−1.40，借 VXSMH) | 0.4392 (+5.30) |
| SMH | 0.3326 | 0.3286 (−0.40) | — | — | 0.3722 (+3.96) | 0.3671 (+3.45) |
| QQQ | 0.1832 | 0.1822 (−0.10) | — | — | 0.2087 (+2.55) | 0.1714 (−1.18) |

括号为波动率点差。所有来源最新日期均为 2026-09-25（快照报价时间为周六 UTC 凌晨 = 周五收盘）。GOOGL 两个直接来源比快照低 1.7–2.1 pt（链推算低 0.7）：快照的 33 DTE 到期日（10-30）恰含 10-28 财报、插值权重 0.57，直接值口径可能对财报到期日处理不同——Phase B 若用 GOOGL 当日值，以 dolthub/alphaquery 为准。github_sks 最新 2025-12-15 值 0.1807 vs 快照 0.1832，说明 QQQ 链推算口径与当前一致。

### 4.3 IV30 / RV63 比值（`F_iv_rv_ratio.csv`、`F_iv_rv_outliers.csv`）

RV63 = `prices_close.csv` 63 日对数收益年化。**52,553 行来源数据中 0 行落在 IV/RV > 3 或 < 0.3 之外**——没有需要标出的异常值。分布：

| 标的 | 来源 | n | p05 | 中位 | p95 |
|---|---|---|---|---|---|
| NVDA | dolthub | 1217 | 0.66 | 0.995 | 1.50 |
| GOOGL | dolthub / VXGOG | 1214 / 2883 | 0.70 / 0.71 | 0.983 / 1.057 | 1.50 / 1.62 |
| TSM | dolthub / hf | 172 / 935 | 0.50 / 0.68 | 0.944 / 0.978 | 1.34 / 1.26 |
| MU | dolthub | 1212 | 0.63 | 0.987 | 1.40 |
| INTC | dolthub | 1216 | 0.61 | 0.904 | 1.35 |
| LITE | dolthub | 1203 | 0.64 | 1.007 | 1.58 |
| QQQ | github_sks / VXN | 1996 / 2887 | 0.61 / 0.71 | 1.047 / 1.162 | 1.58 / 1.76 |
| SMH / SOXX | VXSMH | 259 | 0.74 / 0.61 | 1.271 / 1.130 | 1.72 / 1.65 |
| 12 只 | alphaquery（近 3 月） | 63 | 0.54–0.77 | 0.60–0.97 | 0.72–1.40 |
| 12 只 | proxy | — | 0.63–0.77 | 0.90–1.12 | 1.06–1.59 |

真实来源中位数 0.90–1.05，与"单股 IV 长期略高于/接近已实现波动"的常识一致；VIX 式指数中位 1.06–1.27 是 skew 溢价；AlphaQuery 窗口（2026-06-29→09-25）中位普遍 <1 是因为 63 日窗口仍含 6 月末抛售的高 RV。INTC 中位 0.90 最低，与其"财报日反应 2.9σ 但平日 IV 偏低"的 D 报告发现一致。

### 4.4 财报日前后 IV 抬升（`F_earnings_lift.csv`、`F_earnings_events.csv`；`data/earnings_dates.csv` 中 confirmed 且 ≤2026-09-25）

pre = 公布前 1–7 日最后一个观测，post = 反应日后 1–7 日第一个观测，base = 公布前 25–45 日中位。

| 标的 | 来源 | 事件数 | pre>post 比例 | pre/post 中位 | 挤出中位 (pt) | pre/base 中位 |
|---|---|---|---|---|---|---|
| NVDA | dolthub | 30 | 0.967 | 1.198 | 8.95 | 1.211 |
| GOOGL | dolthub / VXGOG | 30 / 49 | 1.000 / 1.000 | 1.284 / 1.315 | 7.20 / 7.68 | 1.264 / 1.203 |
| TSM | dolthub | 6 | 1.000 | 1.239 | 7.71 | 1.094 |
| MU | dolthub | 30 | 1.000 | 1.239 | 10.26 | 1.130 |
| INTC | dolthub | 29 | 0.966 | 1.300 | 11.33 | 1.210 |
| LITE | dolthub | 29 | 1.000 | 1.261 | 11.20 | 1.105 |
| NVDA…LITE | hf_gauss314 | 15–16 | 0.63–0.87 | 1.035–1.079 | 1.1–3.1 | 0.98–1.04 |
| NVDA…LITE | proxy | 29–35 | 0.94–1.00 | 1.15–1.33 | 6.3–13.7 | 1.11–1.29 |
| CRWV / NBIS / CBRS / 其余 | alphaquery（2026 Q2 财报季 1 次） | 1 | 1.0 | 1.265 / 1.04 / 1.14 | 20.5 / 4.1 / 13.5 | — |

真实来源（dolthub、VXGOG）在 97–100% 的事件上呈现"财报前高、公布后挤出"，中位挤出 7–11 个波动率点、财报前比一个月前高 10–26%——与 D 报告的财报反应量级（INTC/LITE/MU 大、TSM 小）方向一致，说明这些序列确实是市场隐含波动而非平滑后的统计量。**hf_gauss314 的财报特征被稀释到 1.04–1.08**（全到期日平均把前月的财报方差摊薄），这是它排在指数代理之后的第二个理由。proxy 的抬升是模型内置的常数跳变项，不能作为独立证据。

---

## 5. Phase B 能用什么（明确建议）

1. **主输入**：`iv30_daily_master.csv` 的 `iv30_adj`（不是 `iv30`），并始终带着 `source_category` 一起用。分析口径按可信度分三档：
   - **可直接用于定价/回测权利金**（真实 30d ATM 口径，误差 <1 pt）：`source_category ∈ {direct_db, chart_api, chain_computed}` 且 `source_used ≠ wayback_yahoo`。即 NVDA/GOOGL/MU/INTC/LITE 2019-02→今（2024-07 起逐日，之前每周 1–3 点）、QQQ 2018-01→2025-12、TSM 2019-05→2020-12、12 只 2026-09-25（Cboe 快照 1 天；AlphaQuery 的 2026-06-29→09-25 已排除）。
   - **可用于 IV 水位/百分位/IV rank、财报前后形态、regime 划分**（同向、水平已校正、逐日噪声 2–4 pt）：再加 `index_proxy`（GOOGL 2011→、QQQ 2009→、SMH/SOXX 2025-09→）与 `atm_nonconst_tenor`（NVDA MU INTC LITE TSM SOXX SMH 2019-10→2023-07）。
   - **只用于敏感性区间，不用于点估计**：`proxy_model`（RMSE 3–8 pt；CRWV/NBIS/CBRS 上与真实值差 7–19 pt，基本不可用）。
2. **不要对 2019-10→2023-07 的 NVDA/MU/INTC/LITE 主表序列做逐日差分类统计**（IV 日变化、IV 动量）——那段是 dolthub 与 hf 隔日交替，切换噪声 ~4 pt 是真实变化的 2 倍。要做这类统计就在 `iv30_daily_all_sources.csv` 里只取 `src=dolthub`（每周 3 点，按周频算）。做水位/百分位则用主表无妨。
3. **IV rank / percentile 的历史窗口**：2019–2023 的 dolthub 是稀疏采样，用 52 周滚动分位时应按"可用观测"而非"交易日数"算；DoltHub `volatility_history` 自带 `iv_year_high/low` 字段可直接对照（`dolthub_provider`）。
4. **GOOGL/QQQ 2011/2009 起的长历史**只是 VIX 式指数 × 常数（0.934/0.912），用于"今天的 IV 在十年里处于什么位置"可以，用于回测具体权利金则会因比值时变（p05–p95 0.86–0.99）引入 ±6% 误差。
5. **25Δ skew / iv60**：只有 dolthub（6 只，2019→；iv60 仅 15% 天）与 QQQ 链（100%）有真实值，另有 2026-09-25 的 Cboe 快照（12 只 iv60、7 只 25Δ）（供应商哨兵值 -1.0/9.995 共 5 行已在合并时置空，§8）；主表 `iv60` 的 17,501 行来自 proxy，`hv30` 有 11,704 行是 proxy 的 RV21（口径与 dolthub 的 30 日不同）——用前按 `iv60_source`/`hv30_source` 过滤。
6. **今日值校验**：Phase B 上线后每日跑 `snapshot_option_chains.py`，其 `atm_iv_30d` 与 dolthub 当日 `iv_current` 应在 ±0.5 pt（GOOGL 财报月除外）；两者都可作为第二天的增量来源（DoltHub 每日 ~06:34 UTC 更新前一交易日）。
7. **AlphaQuery 不再自动化抓取**（ToS）；它的 63 天数据已在主表内，作用是验证 dolthub 口径。
8. **策略基准**：CBOE 官方备兑指数 NVDACW/GOOGLCW/MUCW（Call Writing）、BXN（Nasdaq-100 BuyWrite）已在 `raw/cboe_indices/`，可直接作 Phase B 的策略对标，与 IV 无关但同源免费。

---

## 6. 仍然缺失的部分与唯一可行的补齐途径

| 缺口 | 现状 | 免费 & 合规下唯一可行的途径 | 若愿付费 |
|---|---|---|---|
| **2018-01 → 2019-02 全部单股**（NVDA MU INTC LITE TSM）及 2018→2019-10 的 SOXX/SMH | 只有 proxy | **没有**。公开互联网无此段单股 IV；Kaggle `kylegraupe` 数据集从 2020 起、且需登录 | CBOE DataShop / ORATS（2007 起）/ AlphaQuery VolVue / optioncharts 付费层均有 |
| **TSM 2020-12-03 → 2026-09-24** | hf 至 2023-07（非 30d 口径），之后 proxy | **没有**（DoltHub 剔除了全部 ADR；CBOE 无 VXTSM；Wayback 只有 10 个锚点） | 同上 |
| **SOXX/SMH 2023-08 → 2025-09-15**；SMH/SOXX 2022–2025-09 的 VXSMH 回算段 | proxy | **没有**（VXSMH 回算值不在免费 CSV 里；可向 permissions@cboe.com 申请，属"填表"，本轮未做） | CBOE DataShop |
| **CRWV（2025-03 上市）/ NBIS / CBRS（2026-05 上市）除 2026-09-25 快照 1 天外** | proxy（误差 7–19 pt） | **只能从今天起自建**：`snapshot_option_chains.py` 每日快照（待数据源法务确认后启用，输出到 `data/forward/<D>/cboe/`，见 `research/manifests/README.md`）+ DoltHub `earnings` 库财报日期；CRWV/NBIS 上市不足 2 年，任何付费源也只有 1–1.5 年 | marketdata.app 免费层注册后可回填 1 年历史链（`fetch_free_tier_iv_history.py`，需用户自行注册） |
| **2019–2023 NVDA/GOOGL/MU/INTC/LITE 的逐日密度**（dolthub 每周 1–3 点） | hf 填充（噪声 2×） | 下载 HF `siddharthmb/stocks-options`（9.1 GB，DoltHub 链全量转储）不会增加日期——DoltHub 本身就是这个密度；Kaggle `kylegraupe/nvda-…-2020-2022`（CC0）能补 NVDA 2020–2022 逐日全链，**但需登录下载，按规则留给用户** | — |
| **iv60 / 25Δ skew 历史**（除 QQQ、dolthub 15%） | 无 | DoltHub 每天只存 ~4 个到期日，60 天很少被夹住；无其它免费来源 | CBOE DataShop EOD Summary（含 IV/Greeks 全链） |
| **NVDA/MU/INTC/LITE/TSM 的 CBOE 式单股 VIX 指数** | 不存在 | CBOE 从未发布 | — |

**判断**：如果 Phase B 必须要 2018 至今逐日、全部 12 只、含 skew 的真实 IV，免费渠道做不到，最便宜的付费路线是 marketdata.app（1 年，免费注册）→ optioncharts/AlphaQuery VolVue（多年 IV 历史，几十美元/月）→ CBOE DataShop（逐合约 EOD，按量计费）。在现有免费数据上，能站得住的 Phase B 设计是：**用 2019-02 → 今的 NVDA/GOOGL/MU/INTC/LITE + QQQ 六只做有真实 IV 的主分析，把 2018 与 TSM/SOXX/SMH/新股当作 proxy 敏感性附录，而不是同等对待。**

---

## 7. 文件清单与复现

- 主表 / 长表：`data/options/iv_history/iv30_daily_master.csv`（24,376 行 × 20 列）、`iv30_daily_all_sources.csv`（52,553 行）
- 交叉验证：`research/phaseA/F_coverage_matrix.csv`、`F_crossval_pairs.csv`、`F_latest_vs_snapshot.csv`、`F_iv_rv_ratio.csv`、`F_iv_rv_outliers.csv`（空）、`F_earnings_lift.csv`、`F_earnings_events.csv`、`F_level_adj_factors.csv`、`F_master_summary.json`
- 复现：`python3 -W ignore src/data_providers/build_iv_master.py`（加 `--no-xval` 只重建主表；`--exclude alphaquery` 剔除来源）。任何 `*_iv_daily.csv` 更新（DoltHub 每日增量、自建快照）后重跑即可。
- 核查：`python3 -W ignore src/data_providers/verify_iv_master.py` → `research/phaseA/F_verify_report.json`（23 项检查、10 个原始文件抽查、合规扫描；任一 FAIL 退出码 1）。
- 建议清理（未执行）：`raw/github_sks_options/` 与 `raw/github_historic_options_dataset/` 是同一数据集的两份下载（518 MB + 513 MB）；`cboe_volindex_provider.py` 与 `cboe_indices_provider.py`、`sks_options_provider.py` 与 `github_dataset_provider.py` 各二选一；`dolthub_*_v2.csv` 可删。

---

## 8. 独立核查（2026-09-27，`verify_iv_master.py`）与修订

对 §1–§7 的产物按任务七项逐条核查，结论与改动如下；改动后重跑 `build_iv_master.py`，本文数字已同步。

| # | 核查项 | 结果 | 处置 |
|---|---|---|---|
| 1 | 单位 | 主表/长表 iv30 全在 0.092–1.677（年化小数）；hf raw 百分数、CBOE 指数点数 → /100 的比值恒为 100（n=9,356 / 4,287）。**但 25Δ 列含供应商哨兵值**：dolthub/dolthub_chain 2022-06-17 LITE、MU 的 `iv_call_25d`/`iv_put_25d` = −1.0，github_sks QQQ 2019-02-14 `iv_call_25d` = 9.99512，共 5 个主表格子 | `build_iv_master.load_sources()` 增加 sanitize：任何 IV/HV 字段 ≤0.01 或 >3 置 NaN 并记入 `F_master_summary.json.sanitized_sentinels`。主表 25Δ 非空 8,332→8,329 行，其余字段不变 |
| 2 | 日期 | 0 重复、0 周末、0 未来日期；2015 起全部在 `prices_close.csv` 日历上（休市日只剔了 CBOE 2 行）；dolthub 6,563 个原始戳（周六/假日 +1/+2/+3 天）独立重映射到 6,330 个交易日，与标准化文件逐行相等、同日多戳值全部相同；AlphaQuery 756 个时间戳均为 T00:00:00Z 且在日历上 | 无改动。注意 TSM 有 1 行 2017-05-05（Wayback 单到期日锚点），故 TSM 主表 2,196 行而 2018 起 2,195 |
| 3 | 优先级 | `SOURCES` 顺序与 §1 表一致；24,406 行的 iv30 及 iv60/25Δ/hv30 均取自该日优先级最高的非空来源（0 例外）；真实源因子恒 1，`iv30_adj = iv30 × factor` 精确。**两处定义问题**：(a) `wayback_yahoo` 归在 chain_computed → 31 行单到期日外推的 Yahoo 模型 IV被计入"真实 30d IV"，与 §5 自己的排除口径矛盾；(b) `level_adjust` 的参考源取"优先级最高的真实源"，QQQ 因此用 63 天的 alphaquery 给 2009 年起的 VXN 定标（0.886），而与 github_sks 有 1,996 天重叠（0.912）；hf(QQQ) 因与 alphaquery 无重叠而因子=1 | (a) 新类别 `chain_anchor`，不在 REAL_CATEGORIES；§0 表"真实 30d IV 天数" NVDA 1240→1236、GOOGL 1239→1234、TSM 244→235、MU 1234→1231、INTC 1239→1236、LITE 1222→1220、SOXX 66→63、SMH 64→63。(b) 参考源改为"重叠最多的真实源"：QQQ VXN 因子 0.886→0.912、hf 1.0→0.952、proxy 0.988→1.033（QQQ 主表无 proxy 行）；其它标的因子不变 |
| 4 | 原始文件抽查 | 固定 5 个 + 随机 5 个 (ticker, date)，直接从 raw 重取/重算：NVDA 2019-02-08 dolthub（raw 戳 2019-02-09 iv_current 0.5205）、GOOGL 2015-06-10 VXGOG CLOSE 20.92、QQQ 2020-03-16 从 parquet 全链重算 0.8208、TSM 2022-05-10 hf ATM_IV 39.98、NBIS 2026-08-10 AlphaQuery JSON 1.1114、LITE 2025-07-03 dolthub 链 CSV 重算、QQQ 2018-10-09、LITE 2020-07-06、GOOGL 2019-08-15、MU 2022-01-06 —— **10/10 与主表差 0**（<1e-6） | proxy 是模型输出，无法从 raw 独立重算，抽查不含 |
| 5 | 最新值 vs 今日 CBOE 快照 | 2026-09-25 有值的 26 个 (ticker, 来源) 中非 proxy 最大偏差 SMH/VXSMH +3.96 pt（VIX 式 skew 溢价），全部 <5 pt；proxy 有 3 个超 5 pt：INTC −5.96、LITE +7.17、SOXX +5.30（与 §3 "proxy RMSE 3–8 pt" 一致） | 无改动；重申 proxy 只用于敏感性 |
| 6 | 覆盖矩阵 | `F_coverage_matrix.csv` 103 格、`F_master_summary.json`、§2 矩阵 86 格与主表逐格一致；§0 表的"真实"列按修订 (3a) 更新 | 已更新 |
| 7 | provider 合规 | **严重**：`alphaquery_provider.py` 与 README 描述不符——README 称"默认 PermissionError、须 acknowledge_terms=True"，实际代码无任何门控，且请求头伪装为浏览器（`Mozilla/5.0` UA + `Referer` 指向图表页 + `X-Requested-With: XMLHttpRequest`），而该站 ToS (d) 明禁自动化；一条调研线据此对 12 只各发 6 请求（756 行）。**次要**：`cboe_indices_provider.py` / `cboe_volindex_provider.py` / `cboe_provider.py` 用浏览器 UA 并注明"必需"——实测描述性 UA `OptionsTradingStrategies-research/1.0` 与默认 python-requests UA 均返回 200，伪装并不必要。无硬编码 cookie / cf_clearance / 明文密钥 / 反爬工具。`stooq_provider.py`（价格，不在 IV 管线）仍用浏览器 UA，未动 | AlphaQuery：加真实门控（无 `acknowledge_terms=True` 不发任何请求；CLI `--i-accept-alphaquery-terms`），去掉 Referer/XHR 头，UA 改为描述性；新增离线 `standardize_raw_dir()`（由已缓存 JSON 重建 CSV，与现文件差 <1e-15）；`smoke_test.py` 不再发起 AlphaQuery 请求。CBOE 三个文件 UA 改为描述性、文件头改正。**已抓取的 756 行保留在主表**（删除不会撤销已发生的抓取，且它是 CRWV/NBIS/CBRS/TSM/SOXX/SMH/QQQ 近 63 天唯一真实值与 dolthub 口径的验证），但 `source_used=alphaquery` 全程可辨识，`build_iv_master.py --exclude alphaquery` 一条命令即可剔除；**不再自动化抓取** |

核查后主表：24,406 行 × 20 列（行数不变；iv30 值不变；变化仅 25Δ 5 格置空、`source_category` 31 行改 `chain_anchor`、QQQ 的 2,226 行 VXN `iv30_adj` 按新因子 0.912 重算（QQQ 主表无 hf/proxy 行））。`F_verify_report.json` 23/23 项通过。
