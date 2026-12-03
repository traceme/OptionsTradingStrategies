# data_providers — 多渠道免费行情/期权数据层

为 covered-call 研究项目（NVDA GOOGL TSM MU INTC CRWV NBIS LITE CBRS，基准 SOXX/SMH/QQQ）提供的
多渠道数据获取层。调研范围：`/Users/mac/projects/InvestmentAround` 下 opensource-projects/、
master-investor-skills/、stock-data-base/、TradingSystem/、DDJ-investing/、ddj-value-research/、
w4-preserved-20260805/ 等全部项目。本文档 = 渠道对照表 + 推荐组合 + smoke test 结果 + 诚实的能力边界说明。

**没有任何一个渠道的代码是整仓库复制的**：凡是来自 AGPL-3.0 项目（OpenBB、FinceptTerminal）的模块，
只借用了"该用哪个 HTTP 端点"这个事实（端点 URL 不受版权保护），代码本身重新独立实现，避免把 AGPL
条款引入本项目；来自 Apache-2.0 项目（TradingAgents）的 `alpha_vantage_provider.py` 做了改写式复用，
已在文件头保留原作者版权声明。每个文件头部都写明了来源路径和许可证。

## 结论先说：历史 IV 能不能免费拿到？

> **2026-09-27 更新**：下面这段“不能”是第一轮（券商/行情 API）的结论。第二轮在公开数据集里找到了**真实的**历史 IV：DoltHub `post-no-preference/options` 给出 NVDA/GOOGL/MU/INTC/LITE 2019-02→今的逐日 30 天 IV（直接值，非推算），详见文末「开放数据集渠道」与「DoltHub 细节补充」。
> **合并结论（2026-09-27 晚，`build_iv_master.py`）**：所有渠道已合并为 `data/options/iv_history/iv30_daily_master.csv`。真实 30 天 IV 只覆盖 NVDA/GOOGL/MU/INTC/LITE 2019-02→今（DoltHub）、QQQ 2018→2025-12（GitHub 历史链）、TSM 2019-05→2020-12；GOOGL/QQQ 另有 CBOE 指数 2011/2009 起，SMH/SOXX 2025-09 起；TSM 2020-12 后、SOXX/SMH 2025-09 前、CRWV/NBIS/CBRS 全部只有 proxy。覆盖矩阵、交叉验证、Phase B 用法与仍缺失部分见 `research/phaseA/F_iv_history_sources.md`。
> **核查（2026-09-27 晚，`verify_iv_master.py` → `research/phaseA/F_verify_report.json`，23/23 通过）**：单位、日期、优先级、10 个原始文件抽查（差 0）、最新值 vs CBOE 快照（非 proxy 全部 <5 pt）、覆盖矩阵均通过；修了 4 处：25Δ 列的供应商哨兵值（−1.0 / 9.995，5 格）置空；Wayback/Yahoo 锚点改类别 `chain_anchor` 不再计入"真实 IV"；`iv30_adj` 的定标参考源改为重叠最多的真实源（只改 QQQ：VXN 因子 0.886→0.912）；**合规（严重）**：`alphaquery_provider.py` 实际无 ToS 门控且伪装浏览器 XHR（Mozilla UA + Referer + X-Requested-With），已改为真实门控 + 描述性 UA；CBOE 三个 provider 的浏览器 UA 伪装实测非必需，已改描述性 UA。已抓的 AlphaQuery 756 行保留（`--exclude alphaquery` 可剔除），不再自动化抓取。详见 F 报告 §8。

**单标的基本不能——唯一例外是 CBOE 免费公开的波动率指数（见下一条及专节）。** 调研的所有免费或"免费注册"渠道（yfinance、CBOE 期权链、Tradier、FMP、Finnhub、Alpha Vantage、
Stooq）都只暴露**当前**期权链快照，没有一个提供历史期权链或历史 IV 时间序列的公开端点：

- Alpha Vantage 确实文档化了一个看起来完美的 `HISTORICAL_OPTIONS` 接口（按历史日期取全链 + IV + 希腊值，
  可回溯 15 年+），但截至 2026-09-27 核实，官方文档明确写着"这是付费功能，需订阅 Premium 套餐"——免费版
  拿不到。
- CBOE 自己的历史期权/历史 IV 产品是付费的 CBOE DataShop。
- **例外（2026-09-27 核实，`cboe_indices_provider.py`）**：CBOE 把其波动率**指数**的全历史 CSV 免费公开在
  `cdn.cboe.com/api/global/us_indices/daily_prices/<INDEX>_History.csv`。对本项目 12 只标的中的 4 只可直接得到 2018 至今的
  30 天 IV 日频序列：GOOGL←VXGOG（2011-01-07 起，**代理**：指数用的是 GOOG 而非 GOOGL 期权）、QQQ←VXN（2009-09-14 起，
  **代理**：基于 NDX 期权）、SMH←VXSMH（**精确**，但公开 CSV 只从 2025-09-16 起）、SOXX←VXSMH（代理）。其余 8 只
  （NVDA TSM MU INTC CRWV NBIS LITE CBRS）CBOE 没有对应指数（VXNVDA 等全部 403，2,464 条目录里也没有）。详见「CBOE 波动率指数」一节。
- 本次调研找到的**唯一一个理论上能免费拿到真实历史单标的 IV 序列**的渠道是 **Interactive Brokers
  TWS/IB Gateway**（`ibkr_provider.py`）：`reqHistoricalData(whatToShow="OPTION_IMPLIED_VOLATILITY")`
  对标的股票（不是具体合约）请求，返回 IB 自己计算的逐日 ATM 附近 IV 序列，免费账户（模拟盘即可）就能用。
  **但本环境无法验证**——它需要本地跑一个 TWS/IB Gateway 桌面程序并手动登录，agent 无法代为启动，
  `smoke_test.py` 中这一项标记为 SKIP。如果用户本机有 IBKR 账户，这是目前唯一值得认真一试的免费历史 IV 来源。

- **无真实数据区段的兜底（`iv_proxy.py`，2026-09-27）**：用 VXN + 个股 beta/特有波动 + HAR-RV 预测 + 财报跳变项重建 2018 至今 12 只标的的日频 30d IV 代理（`data/options/iv_history/proxy_iv_daily.csv`，method=`proxy`）。用 CBOE 真实单股 VIX 指数（VXGOG/VXAPL/VXAZN/VXIBM/VXGS）做样本外检验，2018→2026 逐日误差 RMSE 3.3–5.4 个波动率点、水平相关 0.86–0.93、21 日变化相关 0.83–0.88；对比"拿今天 IV 当常数"（8–20 点）或"直接用 RV21"（9.6–12.7 点）好得多，但仍是代理，见「IV 代理重建」一节。

**实际结论**：对本项目而言，除 GOOGL/QQQ/SMH/SOXX 可用 CBOE 波动率指数（`data/options/iv_history/cboe_indices_iv_daily.csv`）外，其余标的的历史 IV **只能自建**——每个交易日 D 收盘后跑一次
`snapshot_option_chains.py`，当日链快照与 ATM 30d/60d IV 写到 `data/forward/<D>/cboe/`，靠时间积累出历史序列
（2026-09-28 OPT-04 起；读取历史用 `load_atm_history()`，见下文辅助脚本一条）。没有任何免费渠道能一次性把过去
5-10 年的历史 IV"倒灌"进来。在历史序列积累起来之前，可以用已有的 `data/prices_close.csv`
算已实现波动率（历史波动率）作为 IV 水平的粗略替代——但历史波动率不等于隐含波动率，也没有 skew/期限结构信息。

## 渠道对照表

| 渠道 | 免费额度/门槛 | 日线 | 期权链（当前快照） | 历史 IV | 财报日期 | 一致预期 |
|---|---|---|---|---|---|---|
| **yfinance** (`yf_provider.py`) | 无需 key，非官方接口，可能不告知就变化/限流 | ✅ 复权全历史 | ✅ 全部到期日，Yahoo 自算 IV；无真实希腊值（delta 用 Black-Scholes 反推补齐） | ❌ | ✅ `get_earnings_dates`：历史+未来场次，含 EPS 预期/实际/惊喜% | ✅ `get_consensus_estimates`：当期 EPS/营收 一致预期（avg/low/high/analyst数），**仅当前快照，非历史序列** |
| **CBOE** (`cboe_provider.py`) | 无需 key（描述性 UA 即可，2026-09-27 核实；浏览器 UA 伪装已移除），15 分钟延迟 | ❌ | ✅ **本次调研里质量最好的免费期权链**：一次 HTTP 调用拿全部到期日，且 CBOE 自己算好了 delta/gamma/vega/theta/rho + IV，外加标的的 `iv30`（30 天 IV 指数） | ❌（历史需付费 CBOE DataShop） | ❌ | ❌ |
| **CBOE 波动率指数** (`cboe_indices_provider.py`) | 无需 key、无需注册；静态 CSV（`cdn.cboe.com` 307→`cdn-api.cboe.com`，curl 需 `-L`）；条款：个人非商业使用、不得再分发 | ❌ | ❌ | ✅ **仅限有 CBOE 指数的标的**：GOOGL←VXGOG（代理，2011-01-07 起）、QQQ←VXN（代理，2009-09-14 起）、SMH←VXSMH（精确，2025-09-16 起）、SOXX←VXSMH（代理）；另有 VIX/VIX9D/VIX3M/VIX6M/VIX1Y 等。注意 VIX 式指数≈含 skew 溢价的 30 天 IV，2026-09-25 实测比 ATM IV 高 2–4 个波动率点 | ❌ | ❌ |
| **Tradier** (`tradier_provider.py`) | 需免费 sandbox key（developer.tradier.com 注册，无需入金），~120 req/min | ✅（需 key） | ✅ 需 key；ORATS 算的希腊值 + bid/ask/mid IV，质量与 CBOE 相当，**未在本环境验证**（无 key） | ❌ | ❌ | ❌ |
| **FMP** (`fmp_provider.py`) | 需免费 key，2024 年后免费层被大幅削减，很多端点转付费 | ✅ 免费层可用（`/stable/historical-price-eod/full`） | ❌ 付费层 | ❌ | 部分：`/stable/earnings` 历史上对免费 key 开放过，现状请自行核实 | ❌ 付费层（`/stable/analyst-estimates`） |
| **SEC EDGAR** (`sec_edgar_provider.py`) | 无需 key（需自报 User-Agent，否则 403/429） | ❌ | ❌ | ❌ | ✅ **最权威**：8-K 里 `items` 含 "2.02" 的 `filingDate` 即财报发布日代理，无 EPS 数字 | ❌ |
| **IBKR TWS** (`ibkr_provider.py`) | 免费（模拟盘即可），需本地跑 TWS/IB Gateway | ✅（需连接） | 未实现（需逐合约订阅，本 stub 未做） | ✅ **唯一候选**，见上，未在本环境验证 | ❌ | ❌ |
| **Stooq** (`stooq_provider.py`) | 无需 key | ⚠️ **当前实测已失效**：stooq.com 现在有 JS 工作量证明反爬挑战（Anubis 类），纯 `requests` 拿到的是 challenge 页面而非 CSV，2026-09-27 实测确认 | ❌ | ❌ | ❌ | ❌ |
| **Finnhub** (`finnhub_provider.py`) | 需免费 key，历史上 60 req/min，部分端点已转付费 | 待验证（`/stock/candle`，未在本环境验证） | ❌ 付费 add-on | ❌ | 待验证（`/calendar/earnings`） | ❌（`/stock/eps-estimate` 等已转付费） |
| **Alpha Vantage** (`alpha_vantage_provider.py`) | 需免费 key，**仅 25 请求/天**（已被官方大幅削减） | ✅（`TIME_SERIES_DAILY_ADJUSTED`） | ❌ `HISTORICAL_OPTIONS` 确认付费专属 | ❌ 同上 | ✅ `EARNINGS` + `EARNINGS_CALENDAR` | ❌ 免费层无远期一致预期时间序列 |
| **AlphaQuery** (`alphaquery_provider.py`) | 无需 key，匿名 JSON 图表接口；**但服务条款明文禁止任何自动化访问**，且匿名深度仅约 3 个月 | ❌ | ❌ | ⚠️ 技术上可（30/60/90…180 日 iv-mean / iv-call / iv-put / HV），**默认禁用**（ToS 门控），见下节 | ❌ | ❌ |
| **OptionCharts.io** (`optioncharts_provider.py`) | 无需 key 的 htmx 片段接口 | ❌ | 未实现 | ❌ **历史 IV 付费墙**：匿名返回的 IV 30d/60d/Rank 列全部为空 + "Upgrade to unlock" | ❌ | ❌ |
| **DoltHub `post-no-preference/options`** (`dolthub_provider.py`) | 无需 key/注册；只读 SQL API，每次 ≤1,000 行、~55 s 超时，只能按 (date, symbol) 点查；**CC BY-SA 4.0**（署名 + 派生数据同许可） | ❌（姊妹库 `stocks` 有 OHLCV，未封装验证） | ❌（只有 EOD 历史链） | ✅ **本轮唯一的真实直接值**：NVDA GOOGL MU INTC LITE 2019-02-08→今 30d IV + 30d HV（2019 周频、2020–23 每周 3 点、2024 起逐日）；TSM 仅 2019-05→2020-12；EOD 链（~4 个到期日/日，供应商 IV+Greeks）→ 25Δ、部分 iv60。无 QQQ/SOXX/SMH/CRWV/NBIS/CBRS | ✅ 姊妹库 `earnings.earnings_calendar`（12 只全覆盖，`get_earnings_dates`） | ✅ `earnings.eps_estimate` 一致预期 EPS **历史快照序列**（`get_consensus_estimates`） |
| **GitHub `waterscep/sks-options-dataset-hist`** (`github_dataset_provider.py` / `sks_options_provider.py`，二者同源) | 无需 key；Git-LFS parquet 匿名下载；仓库 MIT，上游未记录（疑为付费数据重发）→ 个人研究可用、勿商用再分发 | ✅ 数据集自带 QQQ 日线 | ✅ **历史**全链（`get_option_chain_asof`） | ✅ **QQQ 2018-01-02→2025-12-15 逐日完整 EOD 链**（含供应商 IV/Greeks）→ iv30/iv60/25Δ/hv30；仓库另有 SPY/IWM | ❌ | ❌ |
| **HuggingFace `gauss314/options-IV-SP500`** (`hf_gauss314_provider.py`) | 无需 key；523 MB CSV；Apache-2.0 | ❌ | ❌ | ⚠️ NVDA GOOGL TSM MU INTC LITE QQQ SMH SOXX 2019-10-14→2023-07-28 逐日 **ATM_IV（全到期日汇总，非 30 天口径）**：vs DoltHub corr 0.86–0.92、逐日变化相关仅 0.4–0.6、财报抬升被摊薄；只作水位/补洞 | ❌ | ❌ |
| **Wayback Machine 存档**（Yahoo 期权页 / Cboe 延迟报价 JSON）(`wayback_provider.py`, `wayback_yahoo_*.py`, `wayback_cboe_build.py`) | 无需 key；archive.org 非商业研究条款；≤1 req/s | ❌ | ✅ 历史链**锚点**（Cboe 2 个、Yahoo 199 页） | ⚠️ 9 只共 71 个稀疏 iv30 锚点（2017–2025，多为单到期日外推）；2023–24 存档被 Common Crawl 截断 1 MiB 丢失链 JSON | ❌ | ❌ |
| **免费层期权 API：marketdata.app / EODHD / Polygon-Massive / Databento** (`marketdata_provider.py` `eodhd_provider.py` `massive_provider.py` `databento_provider.py`, `fetch_free_tier_iv_history.py`) | **均需用户自行注册**（未注册）：marketdata Free Forever 100 credits/天、1 年历史链；Massive Basic 5 次/分、2 年 EOD；Databento 注册赠 $125；EODHD 期权 $29.99/月。均个人非商业、禁再分发 | ✅（需 key） | ✅ 历史链（价格，无 IV） | ⚠️ **没有一家免费层直接给历史 IV**；用历史 bid/ask 以 Black-Scholes 反推（`base.bs_implied_vol`），AAPL 免 token 实测 vs 官方 IV 均差 0.003；项目标的 0 行 | ❌ | ❌ |
| **IV 代理重建** (`iv_proxy.py`，本地计算) | 无外部依赖；校准用 CBOE 指数 + DoltHub | — | — | ⚠️ 12 只 2018→今逐日 iv30 **proxy**（VXN×beta + 特有波动 + HAR-RV + 财报跳变）：vs 真实序列 RMSE 3–8 pt、相关 0.86–0.93；**新股（CRWV/NBIS/CBRS）与 AlphaQuery 差 7–19 pt，基本不可用**；无 skew | — | — |
| **合并主表** (`build_iv_master.py`) | 本地脚本，读全部 `*_iv_daily.csv` | — | — | ✅ `data/options/iv_history/iv30_daily_master.csv`（24,406 行，按"直接值 > 图表接口 > 链计算 > 指数代理 > hf > proxy"逐字段取值，含 `source_used`、`iv30_adj` 水平校正）+ `iv30_daily_all_sources.csv` 长表；交叉验证与覆盖矩阵见 `research/phaseA/F_iv_history_sources.md` | — | — |

辅助（非数据渠道）：
- `base.py`：统一接口约定 + `bs_delta()`（Black-Scholes delta 补齐）+ OSI 期权代码解析。
- `iv_analytics.py`：从任意渠道的期权链快照算出 ATM 30d/60d IV（方差插值）、25-delta skew、
  60d-30d 期限结构斜率、10%/15% OTM call 的溢价率——把"当前快照"转成研究要用的 IV 指标。
- `snapshot_option_chains.py`：每日抓取脚本（CBOE 主、yfinance 兜底），这是本项目"自建历史 IV"的唯一机制。
  〔2026-09-28 OPT-04 起〕每个交易日 D 写一个目录 `data/forward/<D>/cboe/`：`chains/<TICKER>.parquet`、`iv_summary.csv`、
  `atm_iv.csv`（当日 ATM 30d/60d IV），不再原地追加任何文件。D 默认取最近一个已收盘的美股交易日（节假日不识别，须传 `--date`）。
  目标已存在时以退出码 3 拒绝，`--force` 才覆盖。自建历史用 `load_atm_history()` 读取：冻结的
  `data/options/iv_history/atm_iv_daily.csv`（2026-09-27 那一次运行）加上每日的 `atm_iv.csv` 拼接。
  2026-09-27 那次运行写的 `data/options/chains/*_2026-09-27.parquet`、`data/options/iv_summary_2026-09-27.csv` 与
  `atm_iv_daily.csv` 已冻结为 v4 输入，脚本不再写。每日命令顺序与并入主表的方法见 `research/manifests/README.md`「每日」一节。
- `fetch_ibkr_iv_history.py`：可运行脚本，若用户本机装了 TWS/IB Gateway 并登录了账户（模拟盘免费），
  跑 `python3 src/data_providers/fetch_ibkr_iv_history.py --port 7497` 即可批量回填
  `data/options/iv_history/ibkr_<TICKER>.csv`（IB 自算的历史 IV，可回溯到 2018）。本环境没有本地
  TWS，未验证；不装 TWS 就不会被这个脚本影响。

## 推荐组合方案

- **日线**：yfinance 主（已在 `src/01_download_prices.py` 使用）；FMP（需免费 key）或 Tradier（需免费 key）
  可作二级备份；**不要**用 Stooq（当前已被反爬挡住）。
- **期权链快照（含希腊值）**：**CBOE 优先**（无需 key，一次调用拿全链+真实希腊值），yfinance 兜底
  （无需 key 但要逐到期日调用、且无真实希腊值）。如果需要更高质量/更高频（分钟级）的希腊值，注册一个
  Tradier 免费 sandbox key。
- **历史 IV / IV 期限结构 / 25Δ skew**：直接用合并主表 `data/options/iv_history/iv30_daily_master.csv`（`build_iv_master.py`，
  取 `iv30_adj` 并按 `source_category` 分档使用，见 `research/phaseA/F_iv_history_sources.md` §5）。真实 30 天 IV：DoltHub
  （NVDA GOOGL MU INTC LITE 2019-02→今，含 25Δ；TSM 至 2020-12）、GitHub 历史链（QQQ 2018→2025-12，含 iv60/25Δ）；
  水位代理：CBOE 指数（GOOGL/QQQ 2011/2009 起，SMH/SOXX 2025-09 起）、hf_gauss314（2019-10→2023-07）；其余只有 `iv_proxy.py`。
  增量：`snapshot_option_chains.py` 每日快照 + DoltHub 每日更新（~06:34 UTC），均写到 `data/forward/<D>/`（见 `research/manifests/README.md`「每日」）。2018 全年单股、TSM 2020-12 后、
  SOXX/SMH 2025-09 前、CRWV/NBIS/CBRS 历史——免费渠道没有，见 F 报告 §6。若本机有 IBKR 账户，`ibkr_provider.py` 值得一试，但需自行验证。
- **历史财报日期**：yfinance（`get_earnings_dates`，最方便，含 EPS 预期/实际）为主，
  SEC EDGAR 8-K item 2.02（`sec_edgar_provider.py`）作为**最权威的独立核验**（尤其是新上市、
  yfinance 数据稀疏的 CRWV/NBIS/CBRS）。
- **一致预期（远期 EPS/营收）**：yfinance 的 `get_consensus_estimates`
  是本次调研里**唯一**免费拿到"当前"一致预期分布（avg/low/high/analyst 数）的渠道；但它只是
  快照，**没有任何免费渠道提供一致预期的历史时间序列**（想看"预期是如何被下调/上调的"这类
  estimate-revision 分析，免费渠道做不到，FMP/Finnhub/Alpha Vantage 的对应端点都已转付费）。

## Smoke test 结果（实际运行，2026-09-27，ticker=NVDA）

```
python3 src/data_providers/smoke_test.py
```

| 状态 | 数量 | 说明 |
|---|---|---|
| PASS | 8 | yfinance ×4（daily/chain/earnings/consensus）、CBOE ×2（chain/iv30）、SEC EDGAR ×1、Stooq ×1（但见下） |
| SKIP（未实现，符合预期） | 3 | yfinance/CBOE 的 `get_iv_history`、CBOE 的 `get_daily_prices` —— 按设计应该 `NotImplementedError` |
| SKIP（无 key，无法验证） | 4 | Tradier、FMP、Alpha Vantage、Finnhub —— 均需要免费注册的 API key，本环境未配置，未做假验证 |
| SKIP（需本地环境） | 1 | IBKR —— 需要本机运行 TWS/IB Gateway，agent 无法启动，未验证 |
| FAIL | 0 | |

需要指出：**Stooq 的 PASS 是"技术上没抛异常"，不是"真的拿到数据"**——实测返回 0 行，
因为 stooq.com 现在有 JS 工作量证明反爬挑战（`curl` 拿到的是要求执行 SHA-256 proof-of-work 的
challenge 页面，不是 CSV）。已在 `smoke_test.py`/`stooq_provider.py` 里如实标注为"已知失效"，
不建议依赖 Stooq 作为日线备份，改用 FMP 或 Tradier。

同日额外验证：`snapshot_option_chains.py` 对全部 12 个标的（9 只持仓 + SOXX/SMH/QQQ）跑通，
CBOE 全部成功（无一个 fallback 到 yfinance），产出：
- `data/options/chains/*.parquet`：12 个文件，NVDA 一份 3780 行（23 个到期日）。
- `data/options/iv_summary_2026-09-27.csv`：12 行，含 30d/60d ATM IV、term slope、25Δ skew 等。
- `data/options/iv_history/atm_iv_daily.csv`：历史序列的第 1 天（12 行）。

〔2026-09-28 注〕以上三类文件已冻结，脚本不再写；此后每日输出在 `data/forward/<D>/cboe/`（见上文辅助脚本一条）。

交叉验证：NVDA 的 CBOE `iv30`（官方指数）= 30.033%，`iv_analytics.summarize_ticker` 用逐合约 IV
插值算出的 `atm_iv_30d` = 30.36%——两者独立计算，数值接近，互相印证了方法没有大错。

## 被否决的候选（评估过但没有采用，及原因）

| 候选 | 位置 | 否决原因 |
|---|---|---|
| **OpenBB Platform** | `opensource-projects/OpenBB` | AGPL-3.0；`openbb_cboe`/`openbb_yfinance`/`openbb_tradier`/`openbb_fmp` 里确实有能跑的 options_chains 实现，但（a）AGPL 逐字复制到本项目有license 风险，（b）深度耦合 OpenBB 自己的 `Fetcher`/`QueryParams`/pydantic `Data` 框架，脱离整个 `openbb_core` 无法独立运行。只借用了端点 URL（事实，非版权内容），代码重新独立实现。 |
| **FinceptTerminal** | `opensource-projects/FinceptTerminal/fincept-qt/scripts/` | 同为 AGPL-3.0。`cboe_data.py`/`nasdaq_data.py`/`finnhub_data.py` 等是干净的单文件同步实现，比 OpenBB 更容易读，但同样的 license 顾虑；其 Polygon.io/EODHD/Twelve Data/Tiingo 脚本经评估后**不实现**——这四家都需要免费 key 且额度有限，相对 yfinance/CBOE/Tradier 组合没有增量能力（都拿不到期权/IV），只是又一个日线备份，边际价值不够。`Analytics/options/iv_surface.py`/`iv_smile.py`/`gex_calculator.py` 的"从快照算 IV 指标"思路被独立借鉴到了 `iv_analytics.py`。 |
| **TradingAgents** | `opensource-projects/TradingAgents` | Apache-2.0（宽松），`dataflows/alpha_vantage_*.py` 被改写复用进 `alpha_vantage_provider.py`（保留版权声明），剥离了原项目的 LLM-agent 框架耦合（`.errors` 模块等）。 |
| **daily_stock_analysis** | `opensource-projects/daily_stock_analysis/data_provider/` | MIT，但整个 `BaseFetcher`/`DataFetcherManager` 体系是围绕 A 股（efinance/akshare/tushare/pytdx/baostock）设计的故障切换框架，`yfinance_fetcher.py`/`finnhub_fetcher.py`/`alphavantage_fetcher.py` 深度耦合股票代码归一化（`normalize_stock_code`）、熔断器、A股/港股专用逻辑，剥离成本高于重写；且不提供任何期权/IV 能力。 |
| **PanWatch** | `opensource-projects/PanWatch` | MIT，`providers/quote(kline)/yfinance.py` 存在但整个项目是 A 股监控看盘工具（腾讯行情源、涨跌停池等），yfinance 部分只是行情面板的一角，无期权能力，抽取价值低。 |
| **stock-data-base**（UZI-Skill、youzi-*、hhxg、a-stock-data、youxian-trader） | `stock-data-base/` | 全部是 A 股/港股研究工具（龙虎榜、题材、efinance/akshare/tushare），与美股期权数据需求无重叠。 |
| **master-investor-skills** providers | `master-investor-skills/stock-analysis/providers/{oneil,cn}.py` | oneil 是选股方法论 screener，cn 是 A 股，都不涉及美股期权/IV。 |
| **ddj-value-research / DDJ-investing** 的 `sec_evidence.py`/`sec_collection.py`/`sec_transport.py`/`security_master.py` | 用户自有项目（无 LICENSE 文件，无第三方授权问题） | 代码质量很好（严格的 URL 白名单 + 限速 + UA 合规），但深度耦合一套内部"证据链"pipeline（`FetchRequest`/`FetchResult` 之外还有 evidence 存证、CIK 映射缓存等）。只借鉴了"如何安全地调 `data.sec.gov`"这个模式，`sec_edgar_provider.py` 是按本项目最小需求（财报日期代理）重新写的精简版，没有整体复用。 |
| **ai-hedge-fund / dexter / Equibles / OpenStock / TradingSystem/ai-trading-agent** | `opensource-projects/` | grep 命中的多是无关引用（数据 schema、协议定义、或仅提及 ticker 字符串），没有可用的美股期权/IV 抓取模块。`ai-hedge-fund/v2/data/protocol.py` 只是数据接口定义，不含实际抓取代码。 |
| **marketdata.app** | 本地仓库无代码，官方文档 2026-09-27 复核 | 免费层 100 次/天，含当前 24h 延迟期权链（有 IV/greeks），乍看有吸引力；但官方文档明确写明**任何带 `date`/`from`/`to` 的历史查询，`iv`/`delta`/`gamma`/`theta`/`vega` 字段一律返回 `null`**——连它的付费历史查询都解决不了本项目最需要的"历史 IV"问题，相对已有的 CBOE/yfinance/Tradier 当前快照组合没有增量价值。**2026-09-27 第二轮复核后改判**：它是唯一免费提供 *1 年历史期权链价格*（bid/ask/mid/underlyingPrice）的渠道，IV 可以自己反推——已实现为 `marketdata_provider.py`，见下文「免费层期权数据 API 核实」一节。 |

## 公开财经网站图表数据接口（免登录部分）——调研结果（2026-09-27）

目标：核实 alphaquery / optioncharts.io / optionistics / ivolatility / marketchameleon / barchart / nasdaq.com /
stockanalysis / tradingview 是否有**免登录公开 JSON 接口**提供 30 天 IV 历史。方法：先读 robots.txt 与条款，再从页面
内联 JS 找图表数据接口，用一只标的（NVDA）验证。**结论：没有一个站点能免费、合规地提供 2018 至今的 IV 日频历史。**

| 站点 | robots.txt | 条款要点 | 找到的接口 | 匿名实测 | 判定 |
|---|---|---|---|---|---|
| **alphaquery.com** | 仅禁 /landing /login /terms /privacy 等；/stock/ 与 /data/ 不禁 | Terms of Use (d)：**禁止任何 scraper/robot/bot/crawler/"computer code"或自动化工具访问、获取、复制站点任何部分**；内容仅限个人/内部使用、不可再分发；同一运营方（Market Computing）付费卖同样数据（VolVue） | `GET /data/option-statistic-chart?ticker=NVDA&perType=30-Day&identifier=iv-mean` → `[{x, value}]`（页面内联 `$.getJSON` 发现）；perType 10/20/30/60/90/120/150/180-Day，identifier iv-mean/iv-call/iv-put/iv-mean-skew/historical-volatility/parkinson-historical-volatility/put-call-* | 200，63 行 **2026-06-29→2026-09-25（≈3 个月）**，无空值；2026-09-25 iv-mean=0.30312 vs 本项目 CBOE 链推算 0.30363（差 0.0005），CBOE 官方 iv30 0.30033——数据真实。页面有"Your free access has expired, please subscribe"弹窗（匿名计量） | **不建议使用**：ToS 禁自动化 + 深度仅 3 个月，填不了 2018→今。provider 已写但默认 `PermissionError`，只做了这 1 次验证调用，**未跑 12 只批量**——但另一条调研线随后仍批量抓了 12 只（756 行），且当时代码并无门控、用浏览器 UA+Referer 伪装；2026-09-27 核查标为严重合规问题并修正，见文首「核查」段 |
| **optioncharts.io** | 禁 `/async/*.csv`（其 CSV 下载）；htmx HTML 片段不禁 | ToS 2.2(d) 禁复制/下载/再分发站点内容，2.2(c) 禁用于构建竞品；无明文"禁 bot" | `/async/option_history_iv?ticker=NVDA`（IV 历史图）；`/async/option_history_table?columns=…implied_volatility_30d,iv_rank,implied_volatility_60d…&period=max&ticker=NVDA` | IV 图片段只有 "Upgrade to unlock this feature"，0 个数据点；表格 561 行（2024-06-28→2026-09-25）**IV 30d/60d/Rank 列全部为空**，页面明示 "Upgrade to unlock historical IV"。收盘价/期权总量/PCR/OI 匿名有值，但不是 IV | **不可用（付费墙）** |
| **optionistics.com** | 允许大部分路径 | 未能读取（同被挑战页拦截） | `/quotes/stock-quotes/NVDA`、`/f/volatility_history?symbol=NVDA` | 全部 **403 + Cloudflare JS challenge**（`__cf_chl_tk`），纯 requests 拿不到页面 | **不可用**（不绕挑战） |
| **ivolatility.com** | 宽松 | 付费产品（IVolLive / Data Cloud），有 1 周免费试用需注册 | 旧免费页 `options.j?ticker=NVDA` 现在 **301 到 /ivollive-options/ 产品落地页**；`app.ivolatility.com` 需登录 | 无任何免登录图表数据接口 | **不可用**（免费页已下线，试用需注册） |
| **marketchameleon.com** | 连 robots.txt 都被拦 | 拒绝页明示："Using web automation or a non-standard web browser such as a crawler — This is prohibited under MarketChameleon's Terms of Use" | — | Akamai 边缘直接 **Access Denied** | **不可用**（ToS 明禁自动化） |
| **barchart.com** | **`Disallow: /proxies/`**——正是其数据 API 路径 | 数据 API 需页面 XSRF cookie；ToS 未读（页面拿不到） | `/stocks/quotes/NVDA/volatility-charts` | 返回 **HTTP 202 空 body**（bot 挑战）；数据 API 被 robots 禁止，未调用 | **不可用** |
| **nasdaq.com** | Crawl-delay 30 | — | `api.nasdaq.com/api/quote/NVDA/option-chain?assetclass=stocks`（公开 JSON，200） | 只有当前链 bid/ask/last/vol/OI，**无 IV 字段、无历史** | **不可用于 IV 历史**（当前链已有 CBOE 更好） |
| **stockanalysis.com** | 宽松 | — | `/stocks/nvda/statistics/` | 页面无任何 IV 数据（只有 beta） | **不可用** |
| **tradingview.com** | **`Disallow: /options/volatility/` 与 `/options/chain/`** | ClaudeBot 等 AI UA 另有限制 | `scanner.tradingview.com/america/scan`（公开 POST JSON） | 请求 `iv / implied_volatility / iv_percentile / iv_rank` 列全部返回 `null`（字段不存在）；仅有 HV 类 `Volatility.D/M`；期权页被 robots 禁 | **不可用** |

产出文件：
- `alphaquery_provider.py`：完整实现 `get_iv_history`（多指标合并、3 秒节流、原始 JSON 落盘、`standardize_raw_dir()` 离线标准化），
  **默认禁用**——必须由用户自己写 `Provider(acknowledge_terms=True)` 或 CLI 加 `--i-accept-alphaquery-terms`，代码不会替用户接受条款。
  离线标准化：`python3 -m src.data_providers.alphaquery_provider --standardize`。
  （2026-09-27 核查注：合并前的实际文件曾缺少这一门控并用浏览器 UA/Referer 伪装请求，已按上述描述重写；请求头现为描述性 UA。）
- `optioncharts_provider.py`：文档化 stub，`get_iv_history` 抛 `NotImplementedError`（付费墙），docstring 记录了全部 `/async/` 端点与证据文件。
- `data/options/iv_history/raw/alphaquery/NVDA_30-Day_iv-mean_2026-09-27.json`（唯一一次验证调用的原始响应 + 响应头）；
  `data/options/iv_history/raw/optioncharts/*.html`（付费墙证据）；
  `data/options/iv_history/alphaquery_iv_daily.csv`（标准列 date,ticker,iv30,iv60,iv_call_25d,iv_put_25d,hv30,source,method；现为 12 只 × 63 行 = 756 行（另一条线批量抓取所得），method=direct；
  AlphaQuery 的 iv-call/iv-put 是 ATM 口径而非 25Δ，故 25Δ 列留空）。

顺带发现（不属于本渠道，已转交 CBOE 渠道）：`https://cdn.cboe.com/api/global/us_indices/daily_prices/{INDEX}_History.csv`
免费提供 CBOE 波动率指数全历史——`VXGOG`（Google 的 30 天 IV 指数，2011-01-07 起）可直接作 GOOGL 的 iv30，`VXN`（纳指 100，2009 起）可作 QQQ 代理，
并已见到 `VXSMH`；其余 10 只标的没有对应指数。

## CBOE 波动率指数免费历史（`cboe_indices_provider.py`）——调研结果（2026-09-27）

**渠道形态**：`https://cdn.cboe.com/api/global/us_indices/daily_prices/<INDEX>_History.csv`（HTTP 307 →
`https://cdn-api.cboe.com/...`，`requests` 自动跟随，`curl` 要加 `-L`）。无 key、无注册、无 CAPTCHA、无限流（本次 ~50 个文件，
0.5 s 间隔全部 200）。列 `DATE,OPEN,HIGH,LOW,CLOSE`（少数单值指数是 `DATE,<SYMBOL>`），日期 `MM/DD/YYYY`，最后一行 = 上一交易日
（2026-09-27 周日抓到 2026-09-25 周五）。全目录 `.../definitions/all_indices.json`（2,464 条，其中波动率相关 133 条）；方法论 PDF
`cdn-api.cboe.com/api/global/us_indices/governance/Volatility_Index_Methodology_Selected_Broad_Based_Index_Equity_and_ETF_Volatility_Indices.pdf`
（v9.0，2026-03-30 修订）。

**条款**：`cboe.com/terms`——"view, print and download one copy of the Materials for your personal non-commercial use ... may not
otherwise copy, reproduce ... or distribute"；`cboe.com/global-disclaimers/`——指数值 "may not be ... reproduced, or distributed in any
form ... without the prior written permission of Cboe"。→ 自用研究可以，**不要把下载的 CSV 或派生数据集再发布**。robots.txt：
`www.cboe.com` 只禁 `/book/` 与 `/*market_statistics/volume_reports/`；两个 cdn 主机对 `/robots.txt` 返回 S3 AccessDenied（无爬取规则）。

**指数 ↔ 标的映射（方法论 PDF §2.1 原文核实）**：

| 指数 | 方法论中的成分期权 | 对应本项目标的 | 精确/代理 | 公开 CSV 起点 | 行数 | 2026-09-25 收盘 |
|---|---|---|---|---|---|---|
| VXGOG | **GOOG**（Class C）PM 结算周度期权，30 Day Bracket Method | GOOGL | **代理**（同一发行人 A 类股；CBOE 实时 iv30：GOOG 31.245 vs GOOGL 31.362，差 0.1 点） | 2011-01-07 | 3,948 | 33.62 |
| VXN | NDX（AM）+ NDXP（PM）期权，仅取 Nasdaq PHLX 报价 | QQQ | **代理**（QQQ 跟踪 NDX） | 2009-09-14 | 4,287 | 20.87 |
| VXSMH | **SMH** PM 结算第三周五月度期权，剔除 <7 DTE | SMH | **精确** | 2025-09-16 | 259 | 37.22 |
| VXSMH | 同上 | SOXX | **代理**（无 SOXX 指数；同为半导体 ETF，SOXX 实时 iv30 37.6 vs SMH 32.845，SOXX 系统性更高） | 2025-09-16 | 259 | 37.22 |
| （无） | — | NVDA TSM MU INTC CRWV NBIS LITE CBRS | **不存在**：VXNVDA/VXTSM/VXMU/VXINTC/VXAMZN/VXTSLA/VXMSFT/VXQQQ/VXSOX/VXSOXX/VXAAPL/VXMETA/VXNFLX/VXAMD 均 403，目录中亦无 | — | — | — |

其他可用的（已下载到 raw/ 备用）：VIX（1990 起）、VIX9D（2011）、VIX3M（2009）、VIX6M（2008）、VIX1Y（2007）、VIX1D（2022）、VVIX、SKEW、
VIXEQ（S&P 500 成分股 IV 加权几何平均，2014 起——可作"单股 IV 大盘水位"参考）、VIXMO、RVX、VXD、VXAPL/VXAZN/VXGS/VXIBM、
VXTLT/GVZ/OVX/VXEEM/VXEFA/VXEWZ/VXFXI/VXGDX/VXSLV/VXHYG/VXLQD/VXIEF/VXUNG/BITVX。

**"停更"问题的核实结果**：VXAPL/VXAZN/VXGOG/VXGS/VXIBM **没有停更**——CSV 从 2011-01-07 到 2026-09-25 逐年 248–252 行、无缺口、无空值，
方法论 v9.0 仍列为现行指数。真正有停更/重启历史的是 VXHYG/VXSLV（2021-08-31 / 2022-02-14 停，2025-06-16 重启并回补）、VXFXI/VXGDX
（2022-02-14 停，2025-11-03 重启并回补）——回补段是按现行方法回算的，用时注意。VXSMH：方法论写 first value date 2022-01-03、launch
2025-11-03，但公开 CSV 只从 2025-09-16 起，2022–2025-09 的回算段**不在免费文件里**。

**数值口径（重要）**：VIX 式指数是全执行价 OTM put+call 的方差互换式加权、插值到 30 个日历日，**不是 ATM IV**；因为包含偏斜的两翼，
它系统性高于 ATM。2026-09-25 实测（指数 vs 本项目链推算 ATM 30d vs CBOE 实时 `iv30`）：GOOGL 33.62 / 32.96 / 31.36；
QQQ 20.87 / 18.32 / 18.05；SMH 37.22 / 33.26 / 32.85；SOXX（借 VXSMH）37.22 / 38.62 / 37.60。→ 作**水位、百分位、变化**用很好；
作 covered-call 定价输入时要么减 2–4 个点校准，要么直接用当日链快照。

**顺带核查的其他 CBOE 免费数据（都不含单股 IV 历史）**：`market_statistics/daily/<date>_daily_options` JSON = 各产品 put/call
比率与成交量；`Historical Options Data` 页 = 历史**成交量**下载表单，不是期权价格/IV；
`cdn-api.cboe.com/api/us/options/market-statistics/symbol-data/cone/cone-options-symbol-data.csv` = 仅当日（148k 行）逐合约成交量
+ 收盘 NBBO（多为 0），无 IV、无历史；`delayed_quotes/charts/historical/<SYM>.json` = 标的日线 OHLCV（NVDA 2004 起）与指数日线，无 IV；
DataShop `Option EOD Summary` 免费样本 = 单日（2023-08-25）带 IV/Greeks 的全市场 EOD 文件（zip 2.9 MB，格式参考），历史要付费。

**产出**：
- `cboe_indices_provider.py`（本次两条并行调研线各写了一版，**保留的是接口更贴近标准列的那版**，本渠道只做了增量修订：
  按方法论 PDF 把 GOOGL 标为 GOOG 代理、加入 SOXX←VXSMH 代理、补充停更/起点核实）：`get_iv_history(ticker)` 直接返回标准 9 列，
  `get_index_history(symbol)` 取任意 CBOE 指数原始 OHLC，`build_standard_csv()` 写标准文件。运行
  `python3 -W ignore src/data_providers/cboe_indices_provider.py`（默认 `--extra` 会一并缓存 VIX3M/VIX9D/VIXEQ/VXAPL/VXAZN/VXIBM/VXGS；
  `--offline` 只用缓存重建；`--refresh` 强制重下）。
- `data/options/iv_history/raw/cboe_indices/`：52 个 `<INDEX>_History.csv` 原始文件（含另一调研线写入的 `*CW/*DI/*IO` 单股备兑策略指数、
  `BXN/BXNT/COR1M` 等）+ `all_indices.json`（全目录）+ `Volatility_Index_Methodology.pdf` + `manifest_cboe_indices.json`
  （逐文件行数/起止日期/布局）。
- `data/options/iv_history/cboe_indices_iv_daily.csv`：13,246 行（GOOGL 3,948 / QQQ 4,287 / SMH 259 / SOXX 259 / SPY 4,493），标准列
  `date,ticker,iv30,iv60,iv_call_25d,iv_put_25d,hv30,source,method`；`iv30` = 指数收盘/100；`iv60/25Δ/hv30` 全空（指数只有一个值）；
  `source` = `cboe_indices:<INDEX>`（由此可知精确/代理：`VXSMH`→SMH 精确、→SOXX 代理；`VXGOG`→GOOGL 代理；`VXN`→QQQ 代理；`VIX`→SPY 代理）；
  `method` 按映射精确度分别标注：GOOGL `direct_vix_methodology(GOOG_classC_options)`、SMH `direct_vix_methodology`、SOXX `proxy_vix_methodology(SMH_index_VXSMH)`、QQQ `index_vix_methodology(NDX_options)`、SPY `index_vix_methodology(SPX_options)`（都提醒使用者这是 VIX 式指数值而非 ATM IV；`iv30` 保留 4 位小数）。GOOGL 2018-01-01 以来 2,191 行。

**给 covered-call 研究的额外线索**：目录里有 CBOE 官方**单股备兑指数**——`NVDACW/GOOGLCW/MUCW/AAPLCW/AMZNCW/METACW/MSFTCW/TSLACW/PLTRCW`
（Call Writing：每周 OTM call、目标年化 20% 权利金、delta 对冲）及对应 `*DI`（Defined Income）/`*IO`（Income Only）——同一 URL 形态可下载，
正好覆盖 NVDA/GOOGL/MU 三只持仓，可直接当策略基准。

## IV 代理重建（`iv_proxy.py`）——无真实历史 IV 区段的兜底（2026-09-27）

**为什么要有它**：12 只标的里只有 GOOGL/QQQ/SMH(/SOXX 借 SMH) 有 CBOE 免费的真实 30d IV 历史；NVDA/TSM/MU/INTC/LITE/CRWV/NBIS/CBRS 2018 至今没有任何免费真实序列。
Phase B 回测需要逐日 IV 给 call 定价，于是用本地已有数据重建一条**代理**序列，并用有真实 IV 的标的量化代理误差。

**输入**（全部本地/公开、无 key）：`data/prices_ohlcv.parquet`（复权 OHLC）、`data/earnings_dates.csv`、`raw/cboe_indices/{VIX,VXN,VIX3M}_History.csv`、
今日链快照 `data/options/iv_summary_2026-09-27.csv` + `data/options/chains/*.parquet`（校准锚）、以及可选的 `data/options/iv_history/*_iv_daily.csv`
真实序列（存在即用于拟合校准系数）。验证用 `raw/yfinance_validation/`（AAPL/AMZN/IBM/GS/GOOGL/QQQ/SPY 日线 + 财报日，yfinance 抓取）。

**产出**：
- `data/options/iv_history/proxy_iv_daily.csv`：20,528 行，标准 9 列，method=`proxy`。NVDA GOOGL TSM MU INTC LITE SOXX SMH QQQ 各 2,195 行（2018-01-02→2026-09-25）；
  NBIS 424 行（2025-01-17 起）、CRWV 316 行（2025-06-25 起）、CBRS 33 行（2026-08-11 起）——新股要等 beta/特有波动窗口（≥40/21 日）够长。`iv_call_25d/iv_put_25d` 全空（无法代理 skew）；`hv30` = 含财报日的 RV21。
- `proxy_iv_components.csv`：所有中间量（rv21/rv63/har/beta/idio/vxn/earn_in_30/ev/base_ex_earn/k_used…）；`proxy_calibration.csv`：每只标的的校准方式与系数；
  `proxy_validation_metrics.csv`：下面验证表的全部数字。

**模型**（对标的 i、日 t，只用 t 及之前的信息；年化、小数）：
1. 扩散项（剔除财报反应日收益后计算）：`rv21/rv63`；`har` = HAR-RV（Corsi 2009）对未来 21 个交易日均方差的对数线性预测，回归量为 3 日平滑的 Parkinson+隔夜跳空日方差、5 日/22 日均方收益，
   系数跨标的**池化**（const,ld,lw,lm = −0.90, 0.37, −0.03, 0.36；全样本内拟合，只影响 RV 预测形状，不影响水平）；`beta` = 对 QQQ 的 252 日滚动 beta；`idio` = 63 日残差波动；`vxn` = VXN/100。
2. 四个候选（各只有一个自由参数 k_i）：`har`=k·har；`beta`=k·√((β·VXN)²+idio²)；`relvol`=k·VXN·rv63_i/rv63_QQQ；**`blend`=k·√(har·beta_base)**（几何平均）。
3. 财报叠加：`iv30² = base² + 1[未来 30 个日历日内有财报反应日]·E[r_e²]·365/30`，E[r_e²] = 该标的历史财报反应日对数收益平方的扩展均值（≥4 次，否则全样本均值并打 `ev_insample_flag`；
   CBRS 只有 2 次）。这一步复现"财报前 IV 抬升→财报后崩塌"的形状，但每只股票是**常数**预期跳幅，无法知道市场把某一季定价得特别贵。
4. `iv60`：ex-earnings 底座按 SPX 期限结构（VIX3M/VIX 方差插值到 60d）斜率的一半作用在市场方差份额上，加 60 日窗口的财报项。**未验证**（没有 60d 单股指数），今日快照上比真实 60d ATM 高 −6%~+16%，
   只当方向参考；要水平请用 `iv30_proxy × 当日 atm_iv_60d/atm_iv_30d`。

**校准 k_i**（决定水平）：
- 有真实历史（≥250 行；GOOGL←VXGOG、SMH/SOXX←VXSMH、QQQ←VXN）：k 在重叠期最小化对数 RMSE，再乘"今日 ATM/指数"比例把 VIX 式水平换成 ATM 单位（GOOGL 0.980、QQQ 0.878、SMH 0.894、SOXX 1.038）。
- 真实历史 20–249 行（TSM←dolthub 170 行，2019-05→2020-12，已过期：不做 ATM 比例换算，直接视为 ATM 单位）：拟合后按权重 0.6 向池化先验收缩。
- **本次最终构建实际使用的真实序列**（脚本自动扫描 `*_iv_daily.csv`，同一标的取最长的一份）：GOOGL/QQQ/SMH/SOXX←`cboe_indices_iv_daily.csv`；NVDA/MU/INTC/LITE←`dolthub_iv_daily.csv`（另一调研线产出，2019-02→2026-09-25，2025 年前约每周 1 点、之后逐日，1,210–1,223 行有效）；TSM←dolthub（短）；CRWV/NBIS/CBRS 无真实序列。代理 vs 这些真实序列的拟合误差（RMSE 波动率点 / MAE / 水平相关 / 21 日变化相关）：NVDA 5.16/3.90/0.89/0.87、MU 5.90/4.41/0.93/0.85、INTC 6.59/4.72/0.92/0.85、LITE 7.67/5.88/0.94/0.75、TSM(2019–20) 4.48/3.40/0.91/0.89、GOOGL 3.51/2.71/0.89/0.86、SMH 3.88/3.03/0.90/0.83、SOXX 4.67/3.67/0.89/0.84、QQQ 2.31/1.73/0.95/0.90。高波动半导体名字的绝对误差更大（IV 中位数 0.45–0.51），**相对误差与大盘股相当（≈12–15%）**。拟合出的 k（ATM 单位）：NVDA 0.975、MU 1.017、INTC 1.007、LITE 1.076、GOOGL 1.007，与无真实数据标的收缩后得到的 k≈1.02–1.03 一致，说明先验+收缩的量级是对的。
- 无真实历史（CRWV NBIS CBRS；若删掉 dolthub 文件则还包括 TSM MU INTC LITE）：先算"单日 k"——让 2026-09-25 的代理等于今日链推算 ATM 30d IV **扣掉其中包含的财报方差**（MU 3 天后财报、TSM 18 天、INTC 25 天；GOOGL 的财报有 57% 落在 30d 插值窗内，
  权重按插值区间精确算；不扣的话 MU 整段历史会被抬高 ~7%），再在对数空间与**池化先验** k=1.105（5 只 CBOE 单股 VIX 标的全样本拟合 k 的中位数，离散度仅 ±5%）× ATM/VIX 式比例（个股 0.98、ETF 0.89）**各 50% 加权**。
  为什么 50%：bootstrap 显示单日校准的 log k 标准差 0.10–0.19（即单日水平误差 ±10–20%），先验单独用在同族标的上和全样本拟合一样好（3.61 vs 3.61 点），但在唯一的异族测试（SMH，k=1.22）上先验单独用最差（5.95）、w=0.5 最好（4.42）。
  MU/INTC/LITE/CRWV/NBIS/CBRS 这种高波动半导体/AI 股更像"异族"，所以取 0.5。

**验证（`--validate`，2018-01-02→2026-09-25，2,191 日；RMSE 单位 = 波动率点，vs CBOE 真实指数）**：

| 标的（真实指数） | blend 全样本拟合 RMSE / 相关(水平) / 相关(21日变化) | 单日校准 bootstrap 中位 / p90 | 收缩 w=0.5 中位 / p90 | 先验单独 | 对照：今日 IV 当常数 / 原始 RV21 |
|---|---|---|---|---|---|
| GOOGL (VXGOG) | 3.39 / 0.89 / 0.87 | 4.12 / 7.59 | 3.61 / 4.81 | 3.45 | 7.88 / 10.02 |
| AAPL (VXAPL) | 3.29 / 0.93 / 0.87 | 3.74 / 5.92 | 3.41 / 4.12 | 3.28 | 11.32 / 9.58 |
| AMZN (VXAZN) | 4.14 / 0.89 / 0.88 | 4.68 / 8.01 | 4.29 / 5.32 | 4.17 | 9.18 / 11.70 |
| IBM (VXIBM) | 5.40 / 0.86 / 0.85 | 5.68 / 10.31 | 5.35 / 6.85 | 5.22 | 20.45 / 12.70 |
| GS (VXGS) | 3.61 / 0.93 / 0.83 | 4.43 / 7.15 | 3.84 / 4.68 | 3.61 | 10.26 / 9.63 |
| SMH (VXSMH, 259 日) | 3.91 / 0.90 / 0.83 | 4.70 / 7.72 | 4.42 / 6.29 | 5.95 | 11.18 / 9.13 |
| QQQ (VXN) | 2.02 / 0.96 / 0.92 | 2.43 / 4.02 | 2.13 / 2.72 | 2.04 | 7.69 / 7.57 |
| SPY (VIX) | 1.84 / 0.97 / 0.93 | 2.14 / 3.52 | 1.93 / 2.38 | 1.86 | 8.65 / 7.29 |

其他候选（5 只单股中位 RMSE，全样本拟合/单日 bootstrap）：beta 4.17/4.94，har 4.80/5.68，relvol 4.86/6.06——`blend` 全面最好，故 `FINAL_MODEL="blend"`。
去掉财报叠加（`full_fit_no_earn`）RMSE 变差约 1 点、21 日变化相关从 0.45–0.70 掉到 0.6 以下（GOOGL 0.87→0.58），说明财报项贡献了大部分短期动态。
GOOGL 代理换成 ATM 单位后 vs VXGOG×0.98：RMSE 3.43、MAE 2.65、偏差 −0.05、相关 0.886。

**今日快照的自检**（代理最后一日 vs 2026-09-27 链推算 ATM 30d）：INTC −8.1%、GOOGL −7.3%、QQQ −6.4%、CRWV +4.8%、NBIS +5.1%、CBRS +5.9%、NVDA +6.7%、MU +7.7%、TSM +9.5%、
LITE +10.5%、SMH +10.4%、SOXX +13.7%。这是设计结果：水平锚在历史拟合/先验上，单日偏差本来就有 ±10–20%（bootstrap 结论）；半导体 ETF 今天的 IV 相对模型偏低（VIX 14.9 的低波动环境）。
如果 Phase B 更看重"今天对得上"，可在 `iv_proxy.py` 把 `W_ONE_POINT` 调到 1.0（代价：历史整体水平误差变大，见 bootstrap p90）。

**已知局限**：(1) 是代理，不是数据：水平靠一天（或 VIX 式指数）钉住，形状靠 RV 与 VXN。(2) 财报抬升是常数预期跳幅；VRP 是常数乘子；产品发布/指引/并购传闻/指数纳入等特有事件的 IV 抬升只会在进入已实现波动后才被"追上"（滞后）。
(3) 完全没有 skew/25Δ 信息。(4) 新股（CRWV/NBIS/CBRS）beta/特有波动窗口短、财报样本 2–7 次，E[r_e²] 基本是猜。(5) iv60 只可作方向。(6) HAR 系数全样本内拟合（轻微前视，只影响 RV 预测形状）。
(7) 未验证 2018 之前；模型选择用的验证集是大盘股（GOOGL/AAPL/AMZN/IBM/GS），高波动半导体名字只在 dolthub 序列上做了拟合误差（见上：绝对 5–8 点，相对 ≈12–15%），CRWV/NBIS/CBRS 完全无法验证。

**给 Phase B 的用法建议**：GOOGL/QQQ/SMH 优先用 `cboe_indices_iv_daily.csv`（×当日 ATM/指数比例 0.98/0.88/0.89 换成 ATM 单位），其余用 `proxy_iv_daily.csv`；
自建 ATM 历史（`load_atm_history()`：冻结的 `atm_iv_daily.csv` + 每日 `data/forward/<D>/cboe/atm_iv.csv`）积累起来后应覆盖代理。把代理误差（RMSE ≈ 3.5–5.5 点）当作 IV 输入的不确定区间做敏感性，而不是把代理当真值。

运行：`python3 -W ignore src/data_providers/iv_proxy.py --validate`（重算验证表）→ `python3 -W ignore src/data_providers/iv_proxy.py`（重建三个输出文件）。依赖只有 pandas/numpy/scipy。

## 免费层期权数据 API 核实（2026-09-27，第二轮）

范围：只核实各服务的**免费层**是否真的含历史期权/历史 IV。方法：读官方定价页与文档（WebFetch），
凡有**无需 key 的公开演示端点**的就实际调用一只标的验证；**没有注册任何账号、没有填任何表单**。
需要 key 的免费层只写好 provider（从环境变量读 key）并标注"需用户自行注册"。

**结论：14 个服务里没有一个的免费层直接提供历史 IV 时间序列。**免费层能给的最多是"历史期权**价格**"
（marketdata.app 1 年、Polygon/Massive 2 年、Databento 赠金可买多年 OPRA 原始行情），IV 需要自己用
Black-Scholes 反推。这条路已经实现并用 AAPL（唯一免 token 的演示标的）验证：
- 用 marketdata.app **当前**链（它当前链是带官方 IV 的）做自检：对同一批报价，我们的 BS 反推 IV 与
  marketdata 自家 IV 平均绝对差 **0.0031**（30 个 ATM 附近合约）。
- 用 marketdata.app **历史**链反推的 AAPL 30d ATM IV，与 EODHD（供应商给的逐合约 IV）在同 5 个历史日
  上的 30d ATM IV 相比，差值 0.0004–0.0032。两家数据源、两种方法互相印证。

| 服务 | 免费层含历史期权 / 历史 IV？ | 历史深度（免费层） | 限流（免费层） | 需要什么 | 本次处理 |
|---|---|---|---|---|---|
| **marketdata.app** | 含 **1 年历史期权链**（bid/ask/mid/last/OI/volume/underlyingPrice）；**历史 IV/希腊值在所有套餐上一律 null**（文档明说，实测 date=2025-06-02 / 2025-09-25 均为 null） | 1 年（Starter $12–30/月：5 年；Trader $30–75/月：不限） | 100 credits/天，09:30 ET 重置；当前链每个合约 1 credit，**历史链每 1000 合约 1 credit**（加 strikeLimit+到期窗过滤后 1 个标的日 = 1 credit） | 邮箱注册（30 天试用后自动落到 Free Forever）；**AAPL/VFINX 免 token 且不计 credit**，实测 NVDA 无 token → 401 | ✅ `marketdata_provider.py`，method=`computed_from_chain`；AAPL 5 个历史日实测通过 |
| **Polygon.io（已改名 Massive）** | Options Basic 免费：合约参考数据（含已到期、`as_of`）+ 日/分钟聚合（o/h/l/c/v）；**不含 Snapshot**——唯一有 IV/希腊值的端点，Starter $29/月起；**任何套餐都没有历史 IV**（快照希腊值只有"当前"） | 2 年（Developer $79：4 年；Advanced $199：2014-06 起全部） | 5 次/分钟，仅 EOD | 邮箱注册，`POLYGON_API_KEY` | ✅ `massive_provider.py`，method=`computed_from_chain_close`（用逐合约日收盘反推，噪声大于 mid）；无 key 未做在线验证，纯函数离线测试通过 |
| **Databento** | 无免费层；注册赠 **$125 credits**（6 个月有效，每团队一次），可买任何历史数据；OPRA.PILLAR 是原始交易所行情（trades/CBBO/ohlcv/statistics/definition），**本身没有 IV/希腊值** | 目录页渲染文本显示 2013-04-01 起（原始 HTML 是 JS 渲染、metadata 端点需 key，**未能核实**）；按 GB 计费，ohlcv-1d 单标的多年估计几美元 | 无固定次数限制，按用量计费 | 邮箱注册，`DATABENTO_API_KEY` | ✅ `databento_provider.py`（`requests` 直连 REST，先 `metadata.get_cost` 预检、超过 `max_cost_usd` 拒绝），method=`computed_from_chain_close`；无 key 未在线验证 |
| **EODHD** | 免费版（20 次/天）**不含期权**；期权是 Marketplace add-on **$29.99/月**，含 2 年历史、供应商算好的逐合约 `volatility`+delta/gamma/theta/vega/rho；官方公开 `demo` token **仅 AAPL 可用**（实测：AAPL 2024-10 有数据、2023-06 为空 → 约 2 年滚动窗；NVDA → 403） | 2 年 | 未公开（demo 未触发限流） | 付费 key `EODHD_API_KEY`（默认 `demo`） | ✅ `eodhd_provider.py`，method=`vendor_contract_iv_interp`；AAPL demo 5 个历史日实测通过。注意：该端点**没有快照日期过滤参数**（`filter[date]`/`date_from` 被静默忽略），provider 用 `tradetime`==日期 + 行 `id` 后缀==日期 两步筛选 |
| ThetaData | **现无免费层**：Options Value $40/月（4 年）、Standard $80（8 年）、Pro $160（12 年） | — | — | 付费 | ❌ 不写 provider |
| Tradier sandbox | 官方 OpenAPI 文档确认 `/markets/options/chains` **只有当前链**（`expiration` 是合约到期日，不是历史日期），无历史期权端点 | — | 按 X-Ratelimit 头 | 免费 sandbox key | ❌（已有 `tradier_provider.py` 处理当前链） |
| Twelve Data | 个人套餐功能矩阵**无期权** | — | Basic 8 次/分、800 次/天 | — | ❌ |
| Finage | **无期权产品**（文档只有股票 quote/trade/aggregates），且无免费层（$599–999/月，3 天试用） | — | — | 付费 | ❌ |
| OptionsData.io | **域名已无法解析**（DNS NXDOMAIN，2026-09-27） | — | — | — | ❌ 已消亡 |
| ORATS | **无免费层、无免费试用**（官网原话：无 complimentary trial，建议下载 ORATS University 的历史样本——但 University 页面上没有找到公开下载链接）；Data API $199/月（Delayed，2 万次）起，历史到 2007，字段含 `iv30d/iv60d/atmIv/slope/contango`；`token=demo` 实测 403 | 2007 起（付费） | 付费 | 付费 | ❌ |
| Nasdaq Data Link | **无法核实**：API 与网页对本机 IP 和 WebFetch 都返回 Incapsula 反爬页 / 超时。已知：ORATS、OptionMetrics 数据集为付费；旧 Quandl 免费 `CBOE/VXN`、`CBOE/VXGOG` 等的原始数据可直接从 cdn.cboe.com 拿（见上一节 `cboe_indices_provider`） | — | 匿名 50 次/天（历史规则） | 免费 key | ❌ |
| Unusual Whales | **无免费层**：API Basic $150/月（4 万次/天，7 天试用）、Advanced $375/月；2 年回溯；有 IV rank 历史下载（Data Shop）与 volatility 端点 | 2 年（付费） | 付费 | 付费 | ❌ |
| IVolatility | **无免费层**：Builder $63/月（2 万次/月）起，7 天试用；所有档含 IV/希腊值/IVX 20+ 年 | 20+ 年（付费） | 付费 | 付费 | ❌ |
| Intrinio sandbox | getting_started / limits / options-chain-EOD 三页文档均**未出现 "sandbox"**；期权 EOD 端点支持 `date` 参数并返回 `implied_volatility`，但属付费产品；WebSearch 配额已耗尽，无法进一步核实 sandbox 是否含期权 | 未知 | 未知 | 未知 | ❌ 未核实 |
| （额外）Alpaca Markets | 免费 key（paper 账户）：期权历史 bars/quotes/trades **自 2024-02 起**（indicative feed 免费）；快照含希腊值/IV 但只有当前 | 2024-02 起 | 200 次/分 | 邮箱注册 | 未写 provider（深度不如 Polygon 2 年） |

### AAPL 实测记录（免 token / demo token，2026-09-27）

| date | marketdata iv30（BS 反推 mid） | EODHD iv30（供应商 IV 插值） | marketdata iv60 | EODHD iv60 | hv30 |
|---|---|---|---|---|---|
| 2025-10-01 | 0.2701 | 0.2706 | 0.2585 | 0.2577 | 0.2798 |
| 2025-12-15 | 0.1956 | 0.1943 | 0.2335 | 0.2325 | 0.1585 |
| 2026-03-16 | 0.2639 | 0.2633 | 0.2919 | 0.2906 | 0.2481 |
| 2026-06-15 | 0.2195 | 0.2191 | 0.2517 | 0.2509 | 0.2424 |
| 2026-09-25 | 0.2245 | 0.2277 | 0.2489 | 0.2501 | 0.2165 |

产物：`data/options/iv_history/marketdata_iv_daily.csv`、`data/options/iv_history/eodhd_iv_daily.csv`
（标准列 `date, ticker, iv30, iv60, iv_call_25d, iv_put_25d, hv30, source, method`；**目前只有 AAPL 演示行**，
项目标的需要用户注册后运行），原始 JSON 在 `data/options/iv_history/raw/{marketdata,eodhd}/`。

### 用户注册后怎么跑

```
export MARKETDATA_API_KEY=...        # https://www.marketdata.app  免费层 100 credits/天
python3 src/data_providers/fetch_free_tier_iv_history.py --source marketdata \
    --tickers NVDA GOOGL TSM MU INTC CRWV NBIS LITE CBRS SOXX SMH QQQ \
    --start 2025-09-29 --end 2026-09-26 --budget 95
```
每个标的日消耗 1 credit → 每天最多 ~95 个标的日，12 个标的 × 250 交易日 ≈ 30 天跑完 1 年；脚本自动跳过
CSV 里已有的 (ticker, date)，适合放 cron 每天跑一次。`--source massive`（`POLYGON_API_KEY`，5 次/分，
2 年）与 `--source databento`（`DATABENTO_API_KEY`，先成本预检）同理；`--source eodhd` 需付费 key。

### 条款要点
- marketdata.app：Free Forever 仅限个人非商业使用，数据 24h 延迟，禁止再分发。
- Polygon/Massive：免费层个人非商业使用，禁止再分发；EOD 数据。
- Databento：按用量付费的许可，历史数据可内部存储使用，不可再分发。
- EODHD：个人使用，禁止再分发；`demo` token 仅供评估。

## 依赖

见 `requirements.txt`——除 `ibkr_provider.py`（可选，需要 `ib_insync`）外，全部渠道只用项目已有的
`requests` + `pandas`，无需额外安装。

## 各渠道文件头的许可证/来源声明

每个 `*_provider.py` 文件头部都写明了：这段代码是否改写自某开源项目、该项目的许可证、以及本文件与
原项目代码的关系（"重新独立实现"还是"改写复用"）。逐文件确认见各文件 docstring，此处不重复。

## 开放数据集渠道（DoltHub / HuggingFace / GitHub / Kaggle / 商业站免费样本）——调研结果（2026-09-27）

**结论**：公开互联网上**确实存在**免登录可下载的历史 IV / 历史期权链，能把 NVDA GOOGL MU INTC LITE 的**逐日 30 天 IV 回填到 2019-02**，
QQQ 回填到 2018-01（含 60 天 IV 与 25Δ），GOOGL/QQQ 通过 CBOE 指数回填到 2011/2009。**拿不到**的：2018-01→2019-02 的单股 IV（除 QQQ）、
TSM 2020-12 之后、SOXX/SMH 2025-09 之前、CRWV/NBIS/CBRS 全部（上市太晚，任何公开数据集都没有）。所有数字来自脚本输出。

| 来源 | 许可证 | 覆盖（本项目标的） | 拿到什么 | 标准化文件 / provider |
|---|---|---|---|---|
| **DoltHub `post-no-preference/options`**（SQL API 免 key：`https://www.dolthub.com/api/v1alpha1/post-no-preference/options/master?q=<SQL>`） | **CC BY-SA 4.0**（库内 `dolt_docs` 的 LICENSE.md） | `volatility_history`：NVDA/GOOGL/MU/INTC 2019-02-08→2026-09-25（各 ~1,280 行）、LITE 2019-05-24→（1,267）、TSM 仅 2019-05-10→2020-12-02（175）；QQQ/SOXX/SMH/CRWV/NBIS/CBRS **0 行**（库里没有 ETF 与 2025 后 IPO） | **直接的 30 天 IV（`iv_current`）+ 30 天 HV**。2019 年每周一点（周六戳=周五收盘）、2020–23 约每周 3 点、2024 起逐日。校验：NVDA 2026-09-25 `iv_current` 0.2999 vs CBOE 官方 iv30 0.3003 vs 本项目链推算 0.3036。`option_chain` 表有逐合约 bid/ask/IV/Greeks（无成交量/OI/标的价），早期每天仅 3–4 个到期日、≤48 DTE，60 天 IV 2021 前多不可算 | `dolthub_iv_daily.csv`（**6,330 行**：iv30/hv30 为直接值，已缓存链日期上再合并 iv60/25Δ；周六戳与假日重复行已按交易日历归并，见「DoltHub 细节补充」）、`dolthub_chain_iv_daily.csv`（链推算 iv60/25Δ）；`dolthub_provider.py`（两条线合并版） |
| **HuggingFace `gauss314/options-IV-SP500`**（匿名 `resolve/main/data_IV_USA.csv`，523 MB） | Apache-2.0 | 2019-10-14→2023-07-28 逐日，~3,900 个美股（不止 S&P 500）；本项目 NVDA GOOGL GOOG TSM MU INTC LITE SOXX SMH QQQ 各 ~935 行；无 CRWV/NBIS/CBRS | 每日 `ATM_IV`/`sOTM_IV`/…（百分数）、`hv_20..hv_200`。**`ATM_IV` 是全到期日汇总的 ATM IV，不是固定 30 天**；与 DoltHub 30 天 IV 重叠段相关 0.86–0.92、均值差 −2.0～+0.0 个波动率点、中位数比 0.975–1.028 → 可当 30 天 IV 的近似，但 method 明确标注 | `hf_gauss314_iv_daily.csv`（9,356 行）；`hf_gauss314_provider.py`；原始子集 `raw/hf_gauss314/data_IV_USA_project_tickers.csv` |
| **GitHub `waterscep/sks-options-dataset-hist`**（Git-LFS parquet，`media.githubusercontent.com` 匿名下载） | MIT（仓库）；**上游来源未记录**（引用的 philippdubach/historic-options-dataset 及其 CDN 已 404，见 lambdaclass/options_portfolio_backtester `DATA_NOTICE.md`）→ 自用研究可，勿商用再分发 | QQQ 2011-03→2025-12-15 完整 EOD 链（SPY/IWM 也有，未下载）；下载了 2018–2025 共 8 个年文件 + `underlying_prices.parquet`（~450 MB） | 逐合约 bid/ask/mark/last/volume/OI/IV/Greeks，每天 ~2,900–12,000 张合约、17+ 到期日 → 用 `iv_analytics.summarize_ticker` 算出 **iv30/iv60/25Δ call/put IV**，1,996 个交易日全部可算。校验：vs VXN 相关 0.984，VXN 平均高 2.17 点（VIX 式含偏斜溢价，符合预期）。供应商 IV 有 0.01488/9.99512 哨兵值，已过滤（影响 5/1,996 天） | `sks_options_iv_daily.csv`（1,996 行，method=computed_from_chain）；`sks_options_provider.py`（含 `get_option_chain_asof` 历史链）；`raw/github_sks_options/` |
| **CBOE 指数 CSV**（见上一节） | Cboe 条款：个人非商用 | GOOGL←VXGOG 2011-01→、QQQ←VXN 2009-09→、SMH←VXSMH 2025-09→、SOXX←VXSMH 代理、SPY←VIX | VIX 式 30 天指数值 | `cboe_indices_iv_daily.csv`（18,034 行，SPY←VIX 自 1990 起；`cboe_indices_provider.py` 为两条线合并版） |

**记录但没下载/不能下载的**：
- HuggingFace `siddharthmb/stocks-options`：单个 9.1 GB CSV，列与 DoltHub `option_chain` 完全一致、同样从 2019-02-09 起——就是 DoltHub 表的全量转储（无许可证标签，上游为 CC BY-SA）。DoltHub API 单 (symbol,date) 查询 ~1 s、多日期 IN 查询 16 s、区间查询超时，若要全量链，**下这个文件比打 6,500 次 API 更合理**（未下，太大）。
- Kaggle（列表 API `kaggle.com/api/v1/datasets/list?search=` 免登录可查，**下载 302 跳登录 → 未下载**）：`kylegraupe/nvda-daily-option-chains-q1-2020-to-q4-2022`（CC0，79 MB，NVDA 2020Q1–2022Q4 逐日链）、`kylegraupe/qqq-daily-option-chains-q1-2020-to-q4-2022`（CC0，132 MB）、同作者 AAPL 2016–2023 / SPY 2020–22 / TSLA 2019–22；`shankerabhigyan/s-and-p500-options-spy-implied-volatility-2019-24`（CC0，1.09 GB）；`dudesurfin/spy-options-eod-volatility-surface-2010-2023`（MIT，509 MB）；`harshitsama/aapl-spy-options-volatility-surface`（CC0，508 MB）。用户若愿注册 Kaggle，NVDA 那个能补 2020–2022 的逐日 NVDA 全链（DoltHub 同期只有每周 3 天、3–4 个到期日）。
- HuggingFace `1a1a11a/optionsData`（DiscountOptions 2005–2016 全市场 tar）：**gated（需手动批准）→ 按规则跳过**。HF 搜索 "implied volatility"/"options chain" 0 条有效命中；其余命中（`papylove/alpaca-options-data` 2025-08 起分钟级、`fabhaus/equities_5m_options`、`antony9952/historical_option_data` 印度 BANKNIFTY 等）与需求不符。
- 商业站免费样本（免注册直链，均为**单日**，只作格式参考，无法回填历史）：discountoptiondata.com `Content/SampleData/D_20231122.zip`（2023-11-22 全市场 EOD，NVDA 5,088 行，**无 IV 列**）、historicaloptiondata.com `free-data` 页 Dropbox 直链（2026-03-19 11:15 盘中快照，含 IV/Greeks，NVDA 4,006 行）；两者存于 `raw/commercial_samples/`（仅 zip）。OptionsDX：`/product-category/free/` 404、首页对 curl 406，免费样本需注册 → 未做。
- GitHub `paulman5/spout-optionsbacktest2`：NVDA 2016–2025 Polygon 导出的月度/周度到期合约日聚合 CSV（无许可证、`implied_volatility` 列为空、只含部分到期日）→ 线索，未用。`anahatsingh-ui/options-dataset-hist` = sks 数据集的 MIT 镜像（备用下载源）。
- data.world：搜索 API 需 token（405）→ 死路。

**DoltHub 全量链回填怎么继续**（可选，慢）：`python3 -W ignore -m src.data_providers.dolthub_provider --chains --summarize`（按 (symbol,date) 逐日拉、可断点续传，
~1 s/请求，NVDA+GOOGL+MU+INTC+LITE+TSM 共 ~6,560 天 ≈ 2 小时。**2026-09-27 18:51 已回填完成**：`raw/dolthub/option_chain/` 缓存 NVDA 1,238 / GOOGL 1,236 / INTC 1,238 / MU 1,233 / LITE 1,224 / TSM 176 个日期，`--summarize` 已合并进 `dolthub_iv_daily.csv`；之后只需对新日期续跑）。

**合并使用建议**：iv30 优先级 = DoltHub 直接值（2019-02→今，逐日段 2024→）> sks 链推算（QQQ 2018→2025-12）> CBOE 指数（GOOGL/QQQ 更早历史，
记得它比 ATM 高 2–4 点）> gauss314（2019-10→2023-07 的交叉验证/补洞）。同一天多源不一致属正常（口径不同），不要混在一列里做百分位。

### DoltHub 通道补充：两条调研线合并后的修正与校验（2026-09-27，第二条线）

两条调研线同时写了 `dolthub_provider.py` / `dolthub_iv_daily.csv` / `raw/dolthub/`。合并原则见
`dolthub_provider.NOTES.md`：**以现有 `dolthub_provider.py` 为规范文件，不整体重写**，在其上叠加三处修正（文件头 COORDINATION NOTE 有同样说明）：

| 修正 | 位置 | 内容 / 原因 |
|---|---|---|
| FIX-1 | `_spot_from_parity`、`_close_fallback_ok`、`get_option_chain_asof`、`summarize_chains` | 选 ATM 用的标的价 = **链内 put-call parity 反推的远期**（最近到期日；对每个有双边报价的行权价算 F=K+C_mid−P_mid，取 |C−P| 最小的 3 个行权价的中位数；不够则退到 delta≈0.5 单行权价），**先于** `prices_close.csv`。原因：`prices_close.csv` 是**复权**价，`option_chain.strike` 是**当时实际**行权价——NVDA 2019 年行权价≈$150、复权收盘≈$3.9（2021 年 4:1、2024 年 10:1 拆股后差 40 倍），用复权价选 ATM 会落到深度虚值翼上，2024-06 以前所有链推算指标（ATM IV、25Δ、skew）全错。复权价只在 parity 失败且落在该到期日行权价区间内时才作后备 |
| FIX-2 | `to_trading_date` + `_trading_calendar` | 库里的日期戳 → **≤该戳的最后一个交易日**（日历 = `prices_close.csv` 的日期），不只是"周末→周五"。库里 2019 年全部是周六戳（=周五收盘，`hv_current` 与用 `prices_close.csv` 算到周五的 30 交易日已实现波动率 4 位小数一致），而且**节假日也有戳**（2026-09-07、2026-05-25、2024-01-01、2023-12-25 … 共 40 多个工作日非交易日戳），其 `iv_current`/`hv_current`/`iv_*` 与前一交易日完全相同、链文件逐合约完全相同（NVDA 2020-01-17 vs 01-20 验证），只有 `hv_week_ago`/`hv_month_ago` 因参考窗口按日历日平移而略有不同——即非交易日重抓、行情未变。只修周末会把这些留成假日期 |
| FIX-3 | `Provider.available_dates` | 优先读缓存 `raw/dolthub/volatility_history_<T>.csv`。原来的 `WHERE act_symbol=… ORDER BY date` 不是主键前缀，在 190 万行上全表扫描，服务端 ~55 s 超时（`context deadline exceeded`）——2026-09-27 两次 `--chains` 回填就是这样死掉的 |

**修正后的校验**（`build_dolthub_iv_daily_v2.py` 输出）：把 `option_chain` 用 `iv_analytics.summarize_ticker` 推算的 ATM 30 天 IV 与
`volatility_history.iv_current` 在重叠日对比（仅 30 天被两侧到期日夹住、未外推的样本）：**MAD 0.005 个波动率点、相关 0.997**
（修正前用复权价选 ATM 时是均值偏差 +0.059、相关 0.94）。这同时证明了 `iv_current` 的口径就是 30 天 ATM IV。

**产出文件**：
- `dolthub_iv_daily_v2.csv`（标准列；iv30/hv30 直接值 + 链推算 iv60/25Δ；FIX-1/2 已应用；**合并阶段优先用此版本**）与
  `dolthub_chain_iv_daily_v2.csv`（逐日链诊断：parity spot、到期日数、min/max DTE、iv30/iv60 是否外推、参考到期日、25Δ 行权价等）。
- 链缓存统一为 `raw/dolthub/option_chain/<TICKER>/<库内日期戳>.csv`（另一条线的 `option_chain_*.parquet` 已用 `--import-parquet` 镜像进去，
  不重复请求）。回填断点续传：`python3 -W ignore -m src.data_providers.dolthub_provider --chains --tickers NVDA`（每进程 ≤1 请求/秒），
  然后 `--summarize` 或 `python3 -W ignore src/data_providers/build_dolthub_iv_daily_v2.py`。
- iv60 说明：库每天只存 3–4 个到期日，最长通常 48–56 DTE，60 天大多数日子**没被夹住**；v2 只在被夹住、或最近到期日在 60±10 天内时保留
  （后者其实是该到期日的 ATM IV，`dolthub_chain_iv_daily_v2.csv` 里 `iv60_is_nearest_expiry=True` 标出），其余为空，不外推。
- 姊妹库 `post-no-preference/earnings`：`earnings_calendar` 覆盖全部 12 只（含 CRWV 6 场、NBIS 7 场、CBRS 2 场，2020 起，含未来已排期日期），
  `eps_estimate` 是**历史每日快照的一致预期 EPS**（date × period）——其他免费渠道都没有的 estimate-revision 序列。`Provider.get_earnings_dates` /
  `get_consensus_estimates` 已实现。
- 合规：SQL API 公开、免注册；robots.txt 未禁 `/api/`；每进程 ≤1 请求/秒；许可证 CC BY-SA 4.0，引用写 "post-no-preference/options on DoltHub"，
  再分发衍生数据须同许可。库无 README，**数字的上游来源（哪家券商/供应商的波动率统计面板）未记录**，只能靠上面的交叉校验确认口径。

### DoltHub 细节补充（`dolthub_provider.py` 两条线合并版，2026-09-27）

**访问方式与硬限制**（全部实测）：`GET https://www.dolthub.com/api/v1alpha1/post-no-preference/options/master?q=<SQL>`，免 key、只读；
每次响应最多 **1,000 行**（状态 `RowLimit`），服务端 **~55 s 超时**（`context deadline exceeded`）。只有按主键前缀 `date='…'`（再加 `act_symbol='…'`）
过滤的查询快（0.6–1.3 s）；`act_symbol IN (...)` 单日期 ~5 s、多主键 `UNION ALL` 与全表 `COUNT/MIN/MAX`、非 `date` 前缀过滤一律超时。
分页只能用 `date > 上一页末日 ORDER BY date LIMIT 1000` 键集分页，不要 OFFSET。**18:20 前后服务端明显变慢**（`SELECT 1` 7.5 s、简单 volatility_history 查询 10.8 s），
大概率是两条调研线并发 ~7 路拉取所致 → 已改为单线程、每次调用间隔 ≥0.6 s；`--chains` 请勿并发多开。

**数据语义（本项目独立校验，不是文档宣称）**：
- `iv_current` = **30 天 IV 指数**：NVDA 2026-09-25 为 0.2999，CBOE 官方 iv30（次日）0.3003；GOOGL/INTC/LITE/MU 与次日 CBOE ATM-30d 差 0.3–1.7 个波动率点。
- `hv_current` = **30 个交易日**收盘对数收益的年化波动（√252）：用 `prices_close.csv` 复算，MU 0.5336=0.5336、NVDA 0.3884 vs 0.3878、GOOGL 0.2342 vs 0.2339
  （注意 `iv_analytics.realized_vol_30d` 用的是 21 个交易日窗口，两者口径不同）。
- 链推算 iv30（parity 反推 spot + 方差插值）vs 直接值：**全量 n=6,166，均值差 −0.0002，MAD 0.0078，|差| 95 分位 0.028，相关 0.996**（逐年 MAD 0.005–0.010）→ 两张表互相印证；25Δ skew（put−call）中位数 +0.025。

**日期戳与去重**：2019 年行戳在**周六**、值为周五收盘（用 hv30 复算到 4 位小数确认，例如 2019-06-15 戳 0.3931 = 截至 06-14 的 HV30）；
2020 年后戳在交易日，但**美股假日也有行且原样复制前一交易日**（2026-09-07、2024-01-01、2023-12-25 等，NVDA 一只共 48 行）。
`to_trading_date()` 用 `prices_close.csv` 的交易日历把任何戳映射到 ≤ 戳的最后一个交易日，再按 (ticker, date) 去重：6 只标的原始 6,563 行 → 标准化 6,330 行。
另有 96 行 `iv_current` 为空（保留为 NaN，hv30 仍有值）。

**采样频率（volatility_history 全库 distinct 日期数/年）**：2019: 48（周频）｜2020: 155｜2021: 156｜2022: 152｜2023: 148（周一/三/五）｜2024: 183（年中转逐日）｜2025: 259｜2026 至 09-25: 189（逐日）。
NVDA 标准化后 1,236 行。

**标的池**：每日 ~1,500–1,700 个美股单股 + 少数 ETF（**SPY 在**，QQQ/SOXX/SMH/IWM 不在）；**ADR（TSM、BABA）2020-12-02 后被整体移出**，同日 NYSE 的 JPM/XOM/BA 仍在 → 是 ADR 剔除，不是交易所过滤；
CRWV/NBIS/CBRS 从未进入。

**option_chain 的局限与推算规则**：每 (日, 标的) 只有 **~4 个到期日**（NVDA 2026-09-25：14/28/35/56 DTE；2019 年 3 个、≤49 DTE），行权价约 ±30%，
有 bid/ask/vol(IV)/delta/gamma/theta/vega/rho，**没有标的价、成交量、OI**。spot 用 put-call parity 从链本身反推（`_spot_from_parity`：Δ≈0.5 行权价的 C−P+K）；
**绝对不能用 `prices_close.csv` 当 spot——它是复权价**（NVDA 2019 复权 ~$3.9 vs 当时行权价 ~$150），修复前链推算 iv30 系统性偏高 ~6 个点、相关只有 0.94。
iv60 只在 60 DTE 被两个到期日夹住、或最近到期日落在 60±10 天内时保留——**全量回填后 6,330 行里只有 952 行有 iv60**（15%；按年 2019: 50 / 2020: 110 / 2021: 93 / 2022: 102 / 2023: 90 / 2024: 152 / 2025: 207 / 2026: 148），25Δ call/put IV 有 6,308 行（99.7%）；25Δ 取最接近 30 DTE 的到期日里 |Δ∓0.25| 最小合约的供应商 IV（与 CBOE 快照口径一致）。

**文件**：`raw/dolthub/volatility_history_12tickers.csv`（6 只标的全部原始行 6,563）、`volatility_history_<T>.csv`、`volatility_history_direct_std.csv`（直接值标准化中间件）、
`option_chain_<year>.parquet`（bulk 拉取的原始链行）、`option_chain/<T>/<原始日期>.csv`（逐日缓存，`--import-parquet` 可由 parquet 生成）、`option_chain_progress.json`（bulk 断点）；
标准化 `dolthub_iv_daily.csv`、链推算明细 `dolthub_chain_iv_daily.csv`（含 ref_dte、parity spot、合约数）。
**CLI**：`--vol-history [--local]`（`--local` 用本地 raw 重建、不打 API）→ `--import-parquet` → `--chains`（续传、慢）→ `--summarize`（写链明细并合并进标准文件；`write_standard_csv()` 幂等）。

**附带拿到的（同一维护者的姊妹库 `post-no-preference/earnings`，同 API）**：`get_earnings_dates()` 读 `earnings_calendar`——12 只标的**全覆盖**（含 CRWV 2025-05-14→、NBIS 2024-10-25→、CBRS 2026-06-23→，并含未来排期如 GOOGL 2026-11-04、MU 2026-09-30）；
`get_consensus_estimates()` 读 `eps_estimate`——**一致预期 EPS 的历史快照序列**（date × period，含 consensus/high/low/count/year_ago；NVDA 2026-08 以来 32 个快照行），这是本项目此前“没有免费渠道”的 estimate-revision 数据。
另有 `eps_history`、`sales_estimate`、`rank_score`、`post-no-preference/stocks.ohlcv`、`post-no-preference/rates.us_treasury`，未封装。

**死路**：DoltHub 官方 bounty 原库 `dolthub/options` = 同结构旧镜像，`volatility_history` 止于 2024-11-11；DoltHub GraphQL 关闭 introspection、无公开仓库搜索 REST（`/api/v1alpha1/search|discover` 返回前端 HTML）；
GitHub 搜不到维护者 `post-no-preference` 的抓取代码，**上游数据来源不明**（字段布局是券商“波动率统计”面板样式）。
**许可证**：CC BY-SA 4.0——署名 + 相同方式共享；内部研究无限制，再分发衍生数据集须沿用同许可证并署名 "post-no-preference/options on DoltHub"。

---

## 2026-09-27 补充渠道：开源项目内置数据 + 网页存档（历史 IV）

本节由"开源项目 / Wayback 存档"渠道调研写成，目标是把 2018 至今的**历史 IV** 尽量从公开互联网倒灌回来。
先说结论，再说每个来源的细节、许可证与数据质量。所有数字均为脚本实际输出。

### 结论

| 来源 | 覆盖 | 频率 | 字段 | 结论 |
|---|---|---|---|---|
| **GitHub 数据集**（MIT） `github_dataset_provider.py` | **QQQ** 2018-01-02 → 2025-12-15（1996 个交易日；原始数据 2011 起，只下载了 2018+） | 逐日 | 全链 EOD（bid/ask/mark/last/OI/vol、vendor IV、delta/gamma/theta/vega/rho）→ 算出 iv30、iv60、25Δ call/put IV、hv30 | **可用，质量最好**。唯一拿到的"真·历史期权链"。只覆盖 QQQ（仓库还有 SPY/IWM，未下载）。 |
| **Cboe 波动率指数历史** `cboe_volindex_provider.py` | **QQQ**（VXN，2009-09-14 →）、**GOOGL**（VXGOG，2011-01-07 →），至 2026-09-25 仍每日更新 | 逐日 | 30 天 IV 指数收盘（VIX 方法论） | **可用（代理）**。系统性高于 ATM IV：VXN/QQQ_ATM ≈ 1.10–1.13×（corr 0.984–0.994），VXGOG/GOOGL_ATM ≈ 1.05×（corr 0.995）。除以 ~1.1 即可近似 ATM。其它 10 只标的没有 Cboe 单股指数。 |
| **AlphaQuery 图表 JSON** `alphaquery_provider.py` | **全部 12 只** | 逐日，但匿名只给**最近 ~3 个月**（2026-06-29 → 2026-09-25，每只 63 行） | iv-mean 30/60/90 天、iv-call/iv-put 30 天、HV30 | **可用（短窗口）**。与本项目 2026-09-27 的 CBOE 链 `atm_iv_30d` 逐一对照：11/12 只误差 ≤0.5 vol pt（GOOGL −2.1 pt）。每日跑 `Provider().update_cache()` 可以把窗口滚成长序列。 |
| **Wayback：Yahoo 期权页存档** `wayback_provider.py` | NVDA 21、MU 12、GOOGL 10、TSM 10、INTC 9、LITE 5、SOXX 3、SMH 1 个**可用 iv30 点**（2017-2025，集中在 2019-2022）；另有 199 行含任意到期日的 ATM IV | **稀疏、不规则**（月度级） | Yahoo 逐合约模型 IV → iv30（有插值/单到期日代理两种）、iv60、25Δ、hv30 | **部分可用（只作校验/锚点）**。见下"为什么这么少"。CRWV/NBIS/CBRS 只有 7 天或 LEAPS 到期日的页面，没有可用 iv30；QQQ 未抓（GitHub 数据集已覆盖）。 |
| **Wayback：Cboe 延迟报价 JSON 存档** `wayback_cboe_build.py` | NVDA 2023-03-24、MU 2026-06-05 | 2 个点 | 全链 + 真实希腊值 + Cboe 自算 iv30 | **可用（锚点）**。用来验证方法：我们插值的 iv30 = 0.4766 / 1.0292，Cboe 自己的 iv30 = 0.4747 / 1.0297。 |

**没拿到的**：NVDA/TSM/MU/INTC/CRWV/NBIS/LITE/CBRS/SOXX/SMH 的**逐日**历史 IV 序列（2018 至今）。公开互联网上不存在
免费的完整版本；上面的组合只能给出 (a) QQQ/GOOGL 完整逐日代理，(b) 其它标的的稀疏锚点 + 最近 3 个月逐日。
`snapshot_option_chains.py` 自建历史仍是唯一的"从今天起逐日"方案。〔2026-09-28 注〕原文还列了 `alphaquery_provider.update_cache()` 每日滚动；AlphaQuery 条款禁止自动化访问，已不再自动抓取（见文首「核查」段）。

### 标准化输出文件（`data/options/iv_history/`，列 = `iv_analytics.STANDARD_IV_COLUMNS` + 各源额外列）

| 文件 | 行数 | 备注 |
|---|---|---|
| `github_historic_options_dataset_iv_daily.csv` | 1996 | QQQ，method=`vendor_contract_iv_interp` |
| `cboe_volindex_iv_daily.csv` | 8235 | QQQ(VXN) 4287 + GOOGL(VXGOG) 3948，method=`index_proxy_<IDX>`，iv30 = 指数/100 |
| `alphaquery_iv_daily.csv` | 756 | 12 只 × 63 天，method=`direct`；额外列 iv90、iv30_call_atm、iv30_put_atm |
| `wayback_yahoo_iv_daily.csv` | 199 | 71 行 iv30 非空；额外列 iv30_extrapolated、iv60_extrapolated、atm_iv_ref、ref_expiry、ref_dte、n_expiries、dte_min、dte_max、underlying_price |
| `wayback_cboe_iv_daily.csv` | 2 | 额外列 iv30_cboe_index |

原始文件在 `data/options/iv_history/raw/{github_historic_options_dataset, cboe_vol_indices, alphaquery, wayback_yahoo, wayback_cboe}/`。
`raw/wayback_yahoo/` 下：`cdx/`（CDX 索引缓存，14 个 Yahoo 站点 × 12 标的）、`plans/`（选页计划）、`pages/`（1.4k 个 gzip 页面，~490 MB）、`chains/`（解析出的逐合约 parquet）。

### 来源细节 / 许可证 / 条款

1. **GitHub `waterscep/sks-options-dataset-hist`**（MIT）—— 原仓库 `philippdubach/historic-options-dataset` 已 404，用的是镜像。数据文件是 Git-LFS parquet，
   匿名 `https://media.githubusercontent.com/media/waterscep/sks-options-dataset-hist/main/data/parquet_qqq/options_<YYYY>.parquet` 可直接下（25–86 MB/年）。
   README 没写数据来源；列结构与 Alpha Vantage 付费 `HISTORICAL_OPTIONS` 完全一致，判断是第三方把付费数据以 MIT 重新发布——个人研究可用，**不要商用再分发**。
   发现方式：GitHub 仓库搜索 `implied volatility dataset`（匿名 API，10 次/分钟限流，`search/code` 需要登录没用）。
2. **Cboe 指数 CSV** `https://cdn.cboe.com/api/global/us_indices/daily_prices/{VXN,VXGOG}_History.csv`（307 → cdn-api.cboe.com），无 key。Cboe 网站条款：个人非商业使用、注明 "Cboe Global Markets"。
3. **AlphaQuery** `GET https://www.alphaquery.com/data/option-statistic-chart?ticker=&perType=30-Day&identifier=iv-mean`——就是它的图表页 `$.getJSON` 调的接口，无登录。
   robots.txt（2026-09-27）只禁 /landing/ /login /forgot-password /contact /terms /privacy /demo，`/data/` 未禁。条款 https://www.alphaquery.com/terms（个人非商业、不得再分发）。抓取间隔 1.5 s，每只 6 次请求。
4. **Internet Archive Wayback**：CDX `http://web.archive.org/cdx/search/cdx?url=<host>/quote/<T>/options*`，原样回放 `http://web.archive.org/web/<ts>id_/<url>`。
   条款 https://archive.org/about/terms.php（非商业研究）；页面内容归 Yahoo/Cboe。抓取 ≤1 req/s/进程，429/5xx 指数退避（全程 0 次 429）。

### Wayback/Yahoo 为什么只有 71 个可用点（诚实说明）

- **CDX 里看起来很多**：`finance.yahoo.com` 97 天、`au.` 366 天、`hk.` 165 天、`de.` 79 天、`uk.` 48 天（NVDA），GOOGL uk 343 天、de 285 天，QQQ 386 天……但：
- **2023–2024 的密集存档几乎全部来自 Common Crawl（`x-archive-src: CC-MAIN-…`），Wayback 回放头 `warning: 299 wayback content truncated by "length"`，正文被截到 1 MiB**。
  新版 Yahoo 页面 1.7–2.0 MB，期权链 JSON 在末尾 → 全部丢失（NVDA 2023：71 页只有 1 页含链；2024：112 页只有 5 页）。旧版页面（2017–2022，root.App.main 布局）链 JSON 在页首，<1 MiB 的截断不影响。
- 2023-03 前后的 `finance.yahoo.com` 版本期权表是前端异步加载，HTML 里没有链；2016–2017 页面同样没有。
- 每个存档日通常只有**一个**到期日的页面（`?date=` 只存了一个），且多数是最近的周度到期（DTE 0–7），Yahoo 对 <7 DTE 合约的模型 IV 基本不可信；
  只有 27 行有 ≥2 个到期日能做 30 天方差插值（`yahoo_contract_iv_interp`），其余用 14–60 DTE 单到期日 ATM IV 代理（`yahoo_single_expiry_atm`）。
- Yahoo IV 本身噪音大：求解失败时整页 IV 停在 2 的幂次 ± ε（0.250007、0.125009、0.062509、0.031260…）或 1e-5；`wayback_yahoo_build.py` 逐条规则见文件头
  （IV<3% 丢弃、到期日内 ±10% 价内外中位数 0.4–1.6× 之外丢弃、整到期日 >50% 为 2 的幂次则整个到期日作废、ATM IV 落在 0.25–3× 已实现 hv30 之外整日作废并标 `rejected_implausible`）。
- **校验**：GOOGL 的 10 个 Wayback 点 vs 同日 VXGOG：比值均值 1.07、corr 0.96（AlphaQuery 时期的 VXGOG/ATM 基准是 1.05），说明留下来的点大体可信，误差 ~±10%。

### 试过但不行

- marketchameleon.com `/Overview/NVDA/IV/` 有 20 个快照，但页面数值全是 JS 加载/付费墙，HTML 里没有任何 IV 数字；其它标的 0 快照。
- alphaquery.com 的 `volatility-option-statistics/*/iv-*` 页面在 Wayback 只有零星快照且数据走 AJAX，存档里没有数值；`/data/option-statistic-chart` 本身未被存档。
- optionistics.com、ivolatility.com、barchart.com volatility 页、optioncharts.io：Wayback 无有效快照（0 条或仅 2005/2020 各一条）。
- Yahoo `query1/query2.finance.yahoo.com/v7/finance/options/<T>` JSON 端点：Wayback 基本未存档（NVDA 0，QQQ 1）。
- `cdn.cboe.com/api/global/delayed_quotes/options/<T>.json`：只有 NVDA（2023-03-26）和 MU（2026-06-06）两个存档，QQQ/GOOGL/INTC/TSM/SMH/SOXX 均为 0。
- GitHub 匿名 API：`search/code` 需要登录，`search/repositories` 10 次/分钟且很快 429；ORATS 组织无公开仓库；未找到任何"GitHub Actions 每日抓取并提交 IV"的数据仓库。

### 每日维护建议

- 〔2026-09-28 修订〕每日命令以 `research/manifests/README.md`「每日」一节为准：`snapshot_option_chains.py` 收盘后写 `data/forward/<D>/cboe/`，再由 `build_iv_master.py --forward-snapshots` 并入主表（输出到 `data/forward/<D>/iv_master/`）。启用前须数据源经法务确认（STRATEGY §11.5）；未经用户同意不设定时任务。
  原建议"AlphaQuery `update_cache()` 与快照一起 cron"作废：AlphaQuery 条款禁止自动化访问，`Provider()` 不带 `acknowledge_terms=True` 会直接抛 `PermissionError`。
- `cboe_volindex_provider` 每次调用都重新下载全量 CSV（~200 KB），无需缓存。
- Wayback 管线是一次性的；若日后要重跑：`wayback_yahoo_fetch.py plan|fetch|parse <T>` → `wayback_yahoo_build.py <T>`（计划已缓存，重跑只补缺）。
