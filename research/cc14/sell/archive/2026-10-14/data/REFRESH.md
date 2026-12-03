# cc14-sell 数据刷新：2026-10-14 收盘

规格：`research/cc14/sell/SPEC.md` §1。生成：`src/cc14/sell/refresh.py build`（2026-10-15T08:14:26+00:00 UTC）。本文全部数字由脚本从下列文件读出。
研究用，不下单；报价为 2026-10-14 收盘快照。

## 0. 摘要

- 价格：30 只（目标 18 只、同业池其余 11 只、SPY）到 2026-10-14，共 71,419 行；末日不是 2026-10-14 的代码：无。
- 期权链现价：18 只链文件的 underlying_price 与 2026-10-14 close_raw 相差不超过 0.005 美元的有 18/18 只。
- 与 `data/cc14/refresh/2026-10-09/prices_daily.csv` 的重叠（到 2026-10-09，71,329 行）：逐格修订 19 格，涉及 19 只；adj_close 整段等比重算的：ADI、AMAT、AVGO、ENTG、GOOGL、HBM、INTC、KLAC、LRCX、MCHP、MRVL、MU、NVDA、NXPI、QCOM、SPY、TSM、TXN、WDC；只在旧文件有的行 0，只在新文件有的行 0。
- 财报：窗口内18 只都没有公布财报；下一次财报日已由公司公告确认的：BE、AXTI、FORM、WDC、ENTG、MXL、INTC、LITE、TSM、GOOGL；其余 8 只仍为估计（截至 2026-10-14 未见公司公告）。
- 单日 |收益| ≥ 8% 的：BE 2026-10-14 -9.15%；AXTI 2026-10-12 -9.47%；MRVL 2026-10-14 -8.73%；MXL 2026-10-14 -11.08%；NBIS 2026-10-14 -10.08%；LITE 2026-10-12 -9.78%；LITE 2026-10-14 -9.28%；CBRS 2026-10-12 -10.69%；CRWV 2026-10-14 -15.46%。
- 已排定的公司活动（2026-10-14 之后到 2027-01-15，不含财报）：ENTG 2026-11-09 公司主办的投资者日（见 4.8）。

## 1. 文件

| 文件 | 内容 |
|---|---|
| `data/cc14/refresh/2026-10-14/prices_daily.csv` | 日价格，格式同 `data/cc14/prices_daily.csv` |
| `data/cc14/refresh/2026-10-14/dtb3_daily.csv` | ^IRX 贴现率，格式同 `data/aux/dtb3_daily.csv` |
| `data/cc14/refresh/2026-10-14/trading_calendar.csv`、`data/cc14/refresh/2026-10-14/ticker_meta.csv` | 上一期文件复制（日历已覆盖到 2027-12-31） |
| `data/cc14/refresh/2026-10-14/earnings_dates.csv` | 财报日，18 只在 2026-10-09 之后的行按 2026-10-14 时点重定 |
| `data/cc14/refresh/2026-10-14/dividends.csv` | 股息，窗口内除息的按 yfinance 核对 |
| `data/cc14/refresh/2026-10-14/event_calendar.csv` | 18 只的财报、除息、CBRS 解禁、已排定的公司活动（投资者日、投资者会议）与市场日程 |
| `data/cc14/refresh/2026-10-14/positions.csv` | 13F 股数不变，S_asof = 2026-10-14 close_raw |
| `research/cc14/sell/data/changes_since_1009.csv` | 逐名变化 |
| `research/cc14/sell/data/events_since_1009.csv` | 事件与来源摘录 |
| `research/cc14/sell/data/next_earnings.csv` | 下一次财报日与确认状态 |
| `research/cc14/sell/data/chain_qc.csv` | 期权链质检 |
| `research/cc14/sell/data/company_releases.csv`、`research/cc14/sell/data/company_release_sources.csv` | 公司新闻稿（2026-08-15 起，标出窗口内的）与各来源覆盖的时间段 |
| `research/cc14/sell/data/scheduled_company_events.csv` | 已排定的公司活动扫描（2026-06-16 起发布的公司新闻稿与 IR 活动日程，含已过与无日期的） |
| `research/cc14/sell/data/sec_filings_window.csv` | 18 只 10-09 起的 SEC 申报与受理时间（EDGAR 头文件，美东）及窗口归属 |
| `research/cc14/sell/data/cbrs_lockup_schedule.csv` | CBRS 招股书分批解禁表逐行解析 |
| `research/cc14/sell/data/iv30_compare.csv` | 10-09 与 10-14 的 ATM IV30（同一函数 vol.chain_iv30） |
| `research/cc14/sell/data/price_overlap_summary.csv`、`research/cc14/sell/data/price_overlap_diffs.csv` | 与 10-09 价格文件的重叠比较 |
| `data/cc14/refresh/2026-10-14/raw/` | 原始存档：yf、yf_events、sec、web（各自带清单） |
| `research/cc14/sell/data/run_manifest.json` | 运行清单（输入与代码 sha256、参数、时间） |

## 2. 核对

### 2.1 期权链现价与收盘价

| 名字 | 链 underlying_price | 2026-10-14 close_raw | 差（美元） | 核对 | Cboe 最后成交时间 | 报价时间（最晚） |
|---|---|---|---|---|---|---|
| BE | 239.34 | 239.339996 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 02:46:01 |
| TEM | 68.32 | 68.32 | +0.0000 | 一致 | 2026-10-14T15:59:58 | 2026-10-15 03:42:19 |
| AXTI | 61.59 | 61.59 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 02:17:24 |
| FORM | 119.71 | 119.709999 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-14 23:27:04 |
| WDC | 364.1 | 364.100006 | -0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:31:49 |
| ENTG | 153.08 | 153.080002 | -0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:50:34 |
| MRVL | 245.28 | 245.279999 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 01:33:43 |
| MXL | 78.82 | 78.82 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 01:11:21 |
| MU | 914.13 | 914.130005 | -0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 04:00:00 |
| HBM | 24.24 | 24.24 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 01:35:57 |
| INTC | 98.12 | 98.120003 | -0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:59:40 |
| NBIS | 186.01 | 186.009995 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:39:39 |
| LITE | 896.33 | 896.330017 | -0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 02:54:47 |
| CBRS | 141.48 | 141.479996 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:36:24 |
| TSM | 430.0 | 430.0 | +0.0000 | 一致 | 2026-10-14T16:00:00 | 2026-10-15 03:53:34 |
| NVDA | 221.3 | 221.300003 | -0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:48:44 |
| GOOGL | 347.64 | 347.640015 | -0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:59:15 |
| CRWV | 65.78 | 65.779999 | +0.0000 | 一致 | 2026-10-14T15:59:59 | 2026-10-15 03:50:19 |

### 2.2 与 10-09 价格文件的重叠

逐格修订（不含 adj_close 整段等比重算）：

| 代码 | 字段 | 格数 | 最早 | 最晚 | 最大相对差 |
|---|---|---|---|---|---|
| AMD | volume | 1 | 2026-10-09 | 2026-10-09 | 2.84e-03 |
| AVGO | volume | 1 | 2026-10-09 | 2026-10-09 | 1.08e-03 |
| AXTI | volume | 1 | 2026-10-09 | 2026-10-09 | 3.76e-03 |
| BE | volume | 1 | 2026-10-09 | 2026-10-09 | 2.16e-03 |
| CBRS | volume | 1 | 2026-10-09 | 2026-10-09 | 6.69e-03 |
| CRWV | volume | 1 | 2026-10-09 | 2026-10-09 | 3.65e-03 |
| GOOGL | volume | 1 | 2026-10-09 | 2026-10-09 | 1.26e-03 |
| INTC | volume | 1 | 2026-10-09 | 2026-10-09 | 3.89e-03 |
| LITE | volume | 1 | 2026-10-09 | 2026-10-09 | 2.19e-03 |
| LRCX | volume | 1 | 2026-10-09 | 2026-10-09 | 1.39e-02 |
| MRVL | volume | 1 | 2026-10-09 | 2026-10-09 | 2.36e-03 |
| MU | volume | 1 | 2026-10-09 | 2026-10-09 | 3.33e-03 |
| NBIS | volume | 1 | 2026-10-09 | 2026-10-09 | 2.67e-03 |
| NVDA | volume | 1 | 2026-10-09 | 2026-10-09 | 2.08e-03 |
| QCOM | volume | 1 | 2026-10-09 | 2026-10-09 | 1.34e-03 |
| SPY | volume | 1 | 2026-10-09 | 2026-10-09 | 1.24e-03 |
| TEM | volume | 1 | 2026-10-09 | 2026-10-09 | 3.76e-03 |
| TSM | volume | 1 | 2026-10-09 | 2026-10-09 | 1.83e-03 |
| WDC | volume | 1 | 2026-10-09 | 2026-10-09 | 1.71e-03 |

adj_close 整段等比重算（Yahoo 在新除息后重算复权，比例 = 新/旧）：ADI 1154 格（比例 − 1 = -1.0e-07）；AMAT 1217 格（比例 − 1 = +1.1e-07）；AVGO 1151 格（比例 − 1 = +1.0e-07）；ENTG 1219 格（比例 − 1 = +1.1e-07）；GOOGL 889 格（比例 − 1 = -1.0e-07）；HBM 83 格（比例 − 1 = +2.4e-07）；INTC 763 格（比例 − 1 = +1.1e-07）；KLAC 1120 格（比例 − 1 = +1.0e-07）；LRCX 1231 格（比例 − 1 = +1.0e-07）；MCHP 1384 格（比例 − 1 = -1.0e-07）；MRVL 1250 格（比例 − 1 = -1.1e-07）；MU 2708 格（比例 − 1 = -1.6e-04）；NVDA 638 格（比例 − 1 = -1.0e-07）；NXPI 1107 格（比例 − 1 = -1.0e-07）；QCOM 1232 格（比例 − 1 = +1.0e-07）；SPY 1280 格（比例 − 1 = -1.0e-07）；TSM 1135 格（比例 − 1 = +1.0e-07）；TXN 1131 格（比例 − 1 = -1.0e-07）；WDC 700 格（比例 − 1 = +1.0e-07）。这些差在 1e-6 量级以下，不影响收益计算。

### 2.3 日历与利率

- 窗口内交易日：2026-10-12、2026-10-13、2026-10-14；价格与日历不一致的代码：无。
- ^IRX：2710 行，末日 2026-10-14，贴现率 4.085%；与 `data/aux/dtb3_daily.csv`（cc14 原文件，到 09-25）重叠 2195 行，差 > 1e-6 的 0 行（最大差 4.96e-09）。

## 3. 逐名变化（10-09 → 10-14）

IV30 为平值隐含波动按总方差插值到 30 天（`vol.chain_iv30`，与 `research/cc14/vol/sigma_current.csv` 同一函数）；剔除财报 IV30 去掉下一次财报的事件方差。10-09 一列由同一函数在上一期的文件与链上重算，与 `research/cc14/sell/archive/2026-10-09/data/iv30_compare.csv` 一致的 18/18 只（上一期发布表，存档于上一期的 archive 目录）。

| 名字 | S 10-09 | S 10-14 | 收益 | IV30 10-09 | IV30 10-14 | 变化（点） | 剔除财报 IV30 | 下一次财报：10-09 记录 → 10-14 | 下一次除息 |
|---|---|---|---|---|---|---|---|---|---|
| BE | 280.50 | 239.34 | -14.67% | 78.87% | 86.95% | +8.08 | 70.51% → 79.49% | 2026-10-27（estimated）→ 2026-10-22（scheduled，AMC） | 无 |
| TEM | 70.93 | 68.32 | -3.68% | 79.93% | 83.55% | +3.62 | 77.10% → 81.40% | 2026-11-03（estimated）→ 2026-11-03（estimated，AMC） | 无 |
| AXTI | 68.46 | 61.59 | -10.04% | 113.26% | 120.91% | +7.66 | 90.39% → 98.55% | 2026-10-29（scheduled）→ 2026-10-29（scheduled，AMC） | 无 |
| FORM | 139.67 | 119.71 | -14.29% | 80.62% | 83.61% | +2.98 | 67.08% → 67.17% | 2026-10-28（scheduled）→ 2026-10-28（scheduled，AMC） | 无 |
| WDC | 397.28 | 364.10 | -8.35% | 62.71% | 67.97% | +5.26 | 57.48% → 61.86% | 2026-10-22（scheduled）→ 2026-10-22（scheduled，AMC） | 2026-12-03（estimated） |
| ENTG | 165.79 | 153.08 | -7.67% | 64.21% | 68.63% | +4.41 | 60.08% → 52.19% | 2026-10-29（scheduled）→ 2026-10-29（scheduled，BMO） | 2026-10-28（estimated） |
| MRVL | 275.28 | 245.28 | -10.90% | 57.46% | 62.47% | +5.01 | 57.46% → 62.47% | 2026-12-01（estimated）→ 2026-12-01（estimated，AMC） | 无 |
| MXL | 96.16 | 78.82 | -18.03% | 108.70% | 113.20% | +4.49 | 88.26% → 92.62% | 2026-10-22（scheduled）→ 2026-10-22（scheduled，AMC） | 无 |
| MU | 1,029.00 | 914.13 | -11.16% | 45.43% | 50.57% | +5.14 | 45.43% → 50.57% | 2026-12-23（estimated）→ 2026-12-23（estimated，AMC） | 无 |
| HBM | 26.12 | 24.24 | -7.20% | 55.34% | 56.29% | +0.96 | 55.34% → 49.70% | 2026-11-11（estimated）→ 2026-11-11（estimated，BMO） | 2026-12-10（estimated） |
| INTC | 104.70 | 98.12 | -6.28% | 64.28% | 66.20% | +1.92 | 54.28% → 58.09% | 2026-10-29（scheduled）→ 2026-10-29（scheduled，AMC） | 无 |
| NBIS | 221.07 | 186.01 | -15.86% | 71.94% | 87.99% | +16.04 | 68.72% → 81.51% | 2026-11-10（estimated）→ 2026-11-10（estimated，BMO） | 无 |
| LITE | 1,103.35 | 896.33 | -18.76% | 75.95% | 78.78% | +2.83 | 65.42% → 70.77% | 2026-11-05（scheduled）→ 2026-11-05（scheduled，AMC） | 无 |
| CBRS | 164.17 | 141.48 | -13.82% | 68.05% | 83.42% | +15.37 | 68.05% → 76.93% | 2026-11-11（estimated）→ 2026-11-11（estimated，AMC） | 无 |
| TSM | 453.31 | 430.00 | -5.14% | 32.13% | 33.94% | +1.81 | 30.03% → 30.82% | 2026-10-15（scheduled）→ 2026-10-15（scheduled，BMO） | 2026-12-10（declared） |
| NVDA | 229.28 | 221.30 | -3.48% | 29.81% | 33.53% | +3.72 | 29.81% → 33.53% | 2026-11-17（estimated）→ 2026-11-17（estimated，AMC） | 2026-12-02（estimated） |
| GOOGL | 351.66 | 347.64 | -1.14% | 35.94% | 37.80% | +1.86 | 28.65% → 30.24% | 2026-10-28（scheduled）→ 2026-10-28（scheduled，AMC） | 2026-12-07（estimated） |
| CRWV | 82.08 | 65.78 | -19.86% | 69.10% | 93.87% | +24.77 | 66.00% → 87.84% | 2026-11-11（estimated）→ 2026-11-11（estimated，AMC） | 无 |

同期 SPY 收益 -1.15%。Cboe 自带的 iv30 字段另列在 `iv30_compare.csv`，只作对照。

逐名事件（详见第 4 节）：

- BE：2026-10-12 公司新闻稿；2026-10-12 公告财报日；2026-10-14 单日大幅涨跌。
- TEM：2026-10-13 公司新闻稿。
- AXTI：2026-10-12 单日大幅涨跌。
- FORM：2026-10-13 8-K；2026-10-14 收盘后受理的 SEC 申报。
- WDC：窗口内没有登记的事件。
- ENTG：2026-10-14 8-K；2026-10-14 公司新闻稿。
- MRVL：2026-10-12 公司新闻稿；2026-10-13 公司新闻稿；2026-10-14 单日大幅涨跌。
- MXL：2026-10-09..2026-10-14 累计大幅涨跌；2026-10-13 公司新闻稿；2026-10-14 单日大幅涨跌。
- MU：2026-10-14 收盘后受理的 SEC 申报。
- HBM：窗口内没有登记的事件。
- INTC：2026-10-12 公司新闻稿。
- NBIS：2026-10-09..2026-10-14 累计大幅涨跌；2026-10-14 单日大幅涨跌。
- LITE：2026-10-09..2026-10-14 累计大幅涨跌；2026-10-12 公司新闻稿；2026-10-12 单日大幅涨跌；2026-10-14 单日大幅涨跌。
- CBRS：2026-10-09 16:00 ET..2026-10-14 16:00 ET 内部人 144 与 Form 4；2026-10-12 单日大幅涨跌；2026-10-14 解禁（已发生）；2026-10-28 解禁（未到）；2026-11-10 解禁（未到）。
- TSM：窗口内没有登记的事件。
- NVDA：2026-10-12 公司新闻稿；2026-10-14 公司新闻稿。
- GOOGL：2026-10-12 公司新闻稿。
- CRWV：2026-10-09..2026-10-14 累计大幅涨跌；2026-10-14 单日大幅涨跌；2026-10-14 收盘后受理的 SEC 申报。

## 4. 事件

### 4.1 窗口内公布的财报

窗口内（10-09 收盘后到 10-14 收盘）18 只都没有公布财报。

### 4.2 下一次财报日（10-14 时点）

确认只认公司公告（通讯社新闻稿原文或公司 IR 页面的存档）；没有公司公告的保留上一期的记录并注明核对过的来源。yfinance 日历只作对照（10-15 取）。

| 名字 | 日期 | 时段 | 已确认 | 状态 | 上一期（10-09） 记录 | 另一估计 | yfinance 对照 |
|---|---|---|---|---|---|---|---|
| BE | 2026-10-22 | AMC | 是 | scheduled | 2026-10-27（estimated） |  | 2026-10-23 |
| TEM | 2026-11-03 | AMC | 否 | estimated | 2026-11-03（estimated） | 2026-10-26 | 2026-11-04 |
| AXTI | 2026-10-29 | AMC | 是 | scheduled | 2026-10-29（scheduled） |  | 2026-10-30 |
| FORM | 2026-10-28 | AMC | 是 | scheduled | 2026-10-28（scheduled） |  | 2026-10-29 |
| WDC | 2026-10-22 | AMC | 是 | scheduled | 2026-10-22（scheduled） |  | 2026-10-23 |
| ENTG | 2026-10-29 | BMO | 是 | scheduled | 2026-10-29（scheduled） |  | 2026-10-29 |
| MRVL | 2026-12-01 | AMC | 否 | estimated | 2026-12-01（estimated） |  | 2026-12-02 |
| MXL | 2026-10-22 | AMC | 是 | scheduled | 2026-10-22（scheduled） |  | 2026-10-23 |
| MU | 2026-12-23 | AMC | 否 | estimated | 2026-12-23（estimated） | 2026-12-16 | 2026-12-24 |
| HBM | 2026-11-11 | BMO | 否 | estimated | 2026-11-11（estimated） | 2026-10-28 | 2026-10-29 |
| INTC | 2026-10-29 | AMC | 是 | scheduled | 2026-10-29（scheduled） |  | 2026-10-30 |
| NBIS | 2026-11-10 | BMO | 否 | estimated | 2026-11-10（estimated） | 2026-11-16 | 2026-11-10 |
| LITE | 2026-11-05 | AMC | 是 | scheduled | 2026-11-05（scheduled） |  | 2026-11-06 |
| CBRS | 2026-11-11 | AMC | 否 | estimated | 2026-11-11（estimated） |  | 2026-11-11 |
| TSM | 2026-10-15 | BMO | 是 | scheduled | 2026-10-15（scheduled） |  | 2026-10-15 |
| NVDA | 2026-11-17 | AMC | 否 | estimated | 2026-11-17（estimated） | 2026-11-18 | 2026-11-18 |
| GOOGL | 2026-10-28 | AMC | 是 | scheduled | 2026-10-28（scheduled） |  | 2026-10-29 |
| CRWV | 2026-11-11 | AMC | 否 | estimated | 2026-11-11（estimated） | 2026-11-09 | 2026-11-12 |

公司公告原文：
- FORM（GLOBE NEWSWIRE，电头 2026-10-07，发布 2026-10-07 16:01 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/articles/FORM_finance-yahoo-com-markets-stocks-articles-formfactor-announce-third-quarter-2026-200100508-html.html`）："will report financial results for its 2026 fiscal third quarter on Wednesday, October 28th, 2026, at 1:25 p.m. Pacific Time. The public is invited to listen to a live webcast of FormFactor's conference call on the Investors section of the company's web sit"；yfinance 日历为 2026-10-29，比公告晚 1 天。
- BE（BUSINESS WIRE，电头 2026-10-12，发布 2026-10-12 06:00 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/release_BE_investor-bloomenergy-com-press-releases-press-release-details-2026-Bloom-Energy-to-Announce-Third-Quarter-2026-Financial.html`）："will release its third quarter 2026 financial results on October 22, 2026, after market close. Bloom Energy’s management will host a conference call at 2:00 p.m. Pacific Time (PT) / 5:00 p.m. Eastern Time (ET) on the same day to disc"；yfinance 日历为 2026-10-23，比公告晚 1 天。
- AXTI（BUSINESS WIRE，电头 2026-10-01，发布 2026-10-01 16:05 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/release_AXTI_investors-axt-com-Investors-news-news-details-2026-AXT-Inc-Schedules-Third-Quarter-2026-Earnings-Release-for-October-29.html`）："will announce its financial results for the third quarter 2026 in a press release immediately following the close of market on October 29, 2026. The company will also host a conference call to discuss these results on October 29, 2026 at 1:30 p.m. PT. The conference call can be accessed at (833) 461"；yfinance 日历为 2026-10-30，比公告晚 1 天。
- ENTG（BUSINESS WIRE，电头 2026-10-01，发布 2026-10-01 16:30 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/release_ENTG_investor-entegris-com-news-news-details-2026-Entegris-to-Report-Results-for-Third-Quarter-of-2026-on-Thursday-October-29.html`）："will release its financial results for the third quarter of 2026, before the opening of the market on Thursday, October 29, 2026. A teleconference with management is scheduled for the same day at 8:00am ET. Participants should dial +1 833-316-1983 or +1 785-838-9310 and reference Confere"；yfinance 日历为 2026-10-29，与公告相同。
- MXL（BUSINESS WIRE，电头 2026-10-01，发布 2026-10-01 16:35 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-626-maxlinear-inc-announces-conference-call-to-review-third-quarter-2026-financial-r.html`）："will release its financial results for the third quarter 2026 after the close of market on Thursday, Oct. 22, 2026. The company will host a corresponding conference call at 1:30 p.m. Pacific Time, 4:30 p.m. Eastern Time. Conference Call Details Date: Oct. 22, 2026 Time: 1:3"；yfinance 日历为 2026-10-23，比公告晚 1 天。
- INTC（BUSINESS WIRE，电头 2026-10-06，发布 2026-10-06 16:01 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/release_INTC_www-intc-com-news-events-press-releases-detail-1782-intel-to-report-third-quarter-2026-financial-results.html`）："will report third-quarter financial results on Thursday, October 29, 2026, promptly after close of market. Intel will then hold an earnings conference call at 2 p.m. PDT that day to discuss the results. A live public webcast of the e"；yfinance 日历为 2026-10-30，比公告晚 1 天。
- LITE（BUSINESS WIRE，电头 2026-10-05，发布 2026-10-05 08:00 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/release_LITE_investor-lumentum-com-financial-news-releases-news-details-2026-Lumentum-Announces-Reporting-Date-for-Fiscal-First-Quart.html`）："will release its fiscal first quarter 2027 financial results on Thursday, November 5 th , 2026, after the market closes. Lumentum will hold an audio webcast the same day at 2:00 p.m. PT/5:00 p.m. ET. A live audio webcast of the call and replay will be av"；yfinance 日历为 2026-11-06，比公告晚 1 天。
- GOOGL（公司 IR 正文，电头 2026-10-06，发布 2026-10-06 13:00 ET，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/release_GOOGL_abc-xyz-investor-news-news-details-2026-Alphabet-Announces-Date-of-Third-Quarter-2026-Financial-Results-Conference-Call.html`）："will hold its quarterly conference call to discuss third quarter 2026 financial results on Wednesday, October 28, at 1:30pm Pacific Time (4:30pm Eastern Time). The live webcast of the earnings conference call can be accessed here . A replay of the webcast will be availabl"；yfinance 日历为 2026-10-29，比公告晚 1 天。
- WDC：公司公告（BUSINESS WIRE 新闻稿，电头 2026-10-08，发布 2026-10-08 09:00 ET；Yahoo Finance 转载原文存档 data/cc14/refresh/2026-10-09/raw/web/articles/WDC_finance-yahoo-com-markets-stocks-articles-wd-announce-first-quarter-fiscal-130000813-html.html）："Western Digital Corporation (Nasdaq: WDC) plans to announce its first quarter fiscal year 2027 financial results after the market closes on Thursday, October 22, 2026"；yfinance 对照 2026-10-23
- TSM：公司 IR 财务日历（https://investor.tsmc.com/english/financial-calendar，2026-10-15T07:44:53+00:00 取，存档 data/cc14/refresh/2026-10-14/raw/web/ir/ir_TSM_financial_calendar.html）："October 15, 2026 (Thu) 2026-10-15 14:00:00 2026-10-15 15:30:00 TSMC 3Q'26 Results - Earnings Conference and Conference Call Asia/Taipei"；3Q'26 法说会台北时间 2026-10-15 14:00 = 美东 2026-10-15 02:00，早于美股开盘；上一期（10-09） 记录：2026-10-15（scheduled）；yfinance 对照 2026-10-15

估计日有两种估计且不同的（`next_earnings.csv` 的 alt_date、alt_method；"两者之间的到期日"指在两个日期下是否跨财报结论不同的 10-14 链到期日，列在 expiries_between）：

- TEM 下一次财报日估计 2026-11-03，方法为cc14 估计法 A（去年同季的公布日 + 364 天）；另一估计 2026-10-26，方法为cc14 估计法 B（最近一次公布日 + 去年同季两次公布的间隔）；相差 -8 天，时段 AMC。10-14 链里落在两者之间的到期日：2026-10-30；这些到期的合约是否跨财报取决于公司公告的日期，公告前两种情形都要算。
- MU 下一次财报日估计 2026-12-23，方法为季末推算（本财年末 + 13 周 + 去年同季季末到公布的天数）；另一估计 2026-12-16，方法为cc14 估计法 A（去年同季的公布日 + 364 天；未计入 53 周财年）；相差 -7 天，时段 AMC。10-14 链里落在两者之间的到期日：2026-12-18；这些到期的合约是否跨财报取决于公司公告的日期，公告前两种情形都要算。推算明细：cc14-sell 估计：FY2027 Q1 季末 2026-12-03（FY2026 财年末 2026-09-03 + 13 周）+ 去年同季季末到公布 20 天（FY2026 Q1 季末 2025-11-27 = FY2025 财年末 2025-08-28 + 13 周，公布 2025-12-17）= 2026-12-23；FY2026 共 53 周（2025-08-28 到 2026-09-03）。季末日期来源：MU 8-K EX-99.1（data/cc14/refresh/2026-10-02/raw/sec/filings/MU_000072312526000018_a2026q4ex991-pressrelease.htm）资产负债表表头"CONSOLIDATED BALANCE SHEETS (In millions) (Unaudited) As of September 3, 2026 May 28, 2026 August 28, 2025"。另一口径：去年同季 2025-12-17 + 364 天 = 2026-12-16（cc14 原估计法，未计入 53 周财年）｜截至 2026-10-14 未见公司公告（核对：data/cc14/refresh/2026-10-14/raw/web/ir/ir_MU_events_upcoming.json、data/cc14/refresh/2026-10-14/raw/web/ir/ir_MU_news.json；Yahoo/Nasdaq 新闻索引 raw/web/feeds/）；yfinance 对照（10-15 取）2026-12-24
- HBM 下一次财报日估计 2026-11-11，方法为cc14 估计法 A（去年同季的公布日 + 364 天）；另一估计 2026-10-28，方法为cc14 估计法 B（最近一次公布日 + 去年同季两次公布的间隔）；相差 -14 天，时段 BMO。两者之间没有 10-14 链里的到期日。
- NBIS 下一次财报日估计 2026-11-10，方法为cc14 估计法 A（去年同季的公布日 + 364 天）；另一估计 2026-11-16，方法为cc14 估计法 B（最近一次公布日 + 去年同季两次公布的间隔）；相差 +6 天，时段 BMO。10-14 链里落在两者之间的到期日：2026-11-13；这些到期的合约是否跨财报取决于公司公告的日期，公告前两种情形都要算。
- NVDA 下一次财报日估计 2026-11-17，方法为cc14 同业行原记录（未经存档的公司公告确认，原文见 source 列）；另一估计 2026-11-18，方法为cc14 估计法 A（去年同季的公布日 + 364 天；本任务按 cc14 函数现场计算：去年同季 2025-11-19 + 364 天）；相差 +1 天，时段 AMC。两者之间没有 10-14 链里的到期日。
- CRWV 下一次财报日估计 2026-11-11，方法为cc14 同业行原记录（未经存档的公司公告确认，原文见 source 列）；另一估计 2026-11-09，方法为cc14 估计法 A（去年同季的公布日 + 364 天；本任务按 cc14 函数现场计算：去年同季 2025-11-10 + 364 天）；相差 -2 天，时段 AMC。两者之间没有 10-14 链里的到期日。

上一季的财报日公告提前几天（公司 IR 新闻稿列表里标题为财报日公告、其后 120 天内有已公布财报的最近一条；`next_earnings.csv` 的 prev_announce_*、prev_lead_days、implied_announce_date）。按同样的提前天数推下一次公告日，用来判断"截至 10-14 未见公告"是否合乎该公司自己的惯例：

| 名字 | 上一季公告日 | 上一季公布日 | 提前（天） | 下一次财报日 | 按此推算的公告日 | 10-14 前应已公告 |
|---|---|---|---|---|---|---|
| BE | 2026-07-06 | 2026-07-28 | 22 | 2026-10-22 | 2026-09-30 | 已确认 |
| AXTI | 2026-07-02 | 2026-07-30 | 28 | 2026-10-29 | 2026-10-01 | 已确认 |
| ENTG | 2026-07-14 | 2026-08-04 | 21 | 2026-10-29 | 2026-10-08 | 已确认 |
| MXL | 2026-07-01 | 2026-07-23 | 22 | 2026-10-22 | 2026-09-30 | 已确认 |
| MU | 2026-08-26 | 2026-09-30 | 35 | 2026-12-23 | 2026-11-18 | 否 |
| HBM | 2026-07-08 | 2026-07-29 | 21 | 2026-11-11 | 2026-10-21 | 否 |
| INTC | 2026-06-30 | 2026-07-23 | 23 | 2026-10-29 | 2026-10-06 | 已确认 |
| NBIS | 2026-07-29 | 2026-08-12 | 14 | 2026-11-10 | 2026-10-27 | 否 |
| LITE | 2026-07-13 | 2026-08-11 | 29 | 2026-11-05 | 2026-10-07 | 已确认 |
| NVDA | 2026-07-29 | 2026-08-26 | 28 | 2026-11-17 | 2026-10-20 | 否 |
| GOOGL | 2026-07-08 | 2026-07-22 | 14 | 2026-10-28 | 2026-10-14 | 已确认 |
| CRWV | 2026-07-27 | 2026-08-11 | 15 | 2026-11-11 | 2026-10-27 | 否 |

"上一季"指 `earnings_dates.csv` 中 10-14 及之前最近一次已公布的财报；只接受对应这一次公布的公告，对应更早季度的不采用（记为未找到）。

IR 新闻稿列表不含上一季财报日公告的：TEM（最近一次公布 2026-07-30；未找到：IR 列表中没有对应最近一次公布的财报日公告）；FORM（最近一次公布 2026-07-29；未找到：IR 列表中没有对应最近一次公布的财报日公告）；WDC（最近一次公布 2026-08-05；未找到：IR 列表中没有对应最近一次公布的财报日公告）；MRVL（最近一次公布 2026-08-27；未找到：IR 列表中没有对应最近一次公布的财报日公告）；CBRS（最近一次公布 2026-08-12；未找到：IR 列表中没有对应最近一次公布的财报日公告）；TSM（最近一次公布 2026-07-16；未找到：IR 列表中没有对应最近一次公布的财报日公告）（列表条数有限，或公司不单独发公告；TSM 用 IR 财务日历）。"是，但未见公告"的：无。

### 4.3 CBRS 解禁与内部人申报

招股书（424B4，`data/cc14/raw/web/sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm`，sha256 78f717d0ed48…）的"Earliest Date Available for Sale in the Public Market"表共 11 行，逐行解析如下（IPO 价 185.00 美元；股数为"至多约"，实际可售与实际卖出都可能更少）：

| 行 | 日期（6:00 a.m. ET） | 至多（百万股） | 累计（百万股） | 日期依据 | 条件 | 10-14 时点 |
|---|---|---|---|---|---|---|
| 1 | 2026-05-14 | 2.5 | 2.5 | 首个交易日（价格文件 CBRS 第一行） |  | 已发生 |
| 2 | 2026-05-15 | 2.5 | 5 | 第二个交易日 | 条件：首日收盘 311.07 > 133% × IPO 价 185.00 = 246.05，满足 | 已发生 |
| 3 | 2026-06-25 | 27.7 | 32.7 | 该季财报公布日 2026-06-23（earnings_dates.csv）之后第 2 个交易日 | 第二交易日条件满足，取 27.7 百万股 | 已发生 |
| 4 | 2026-08-14 | 36.4 | 69.1 | 该季财报公布日 2026-08-12（earnings_dates.csv）之后第 2 个交易日 |  | 已发生 |
| 5 | 2026-08-19 | 14.6 | 83.7 | 招股书写明日期 |  | 已发生 |
| 6 | 2026-09-02 | 14.6 | 98.3 | 招股书写明日期 |  | 已发生 |
| 7 | 2026-09-16 | 14.6 | 112.9 | 招股书写明日期 |  | 已发生 |
| 8 | 2026-09-30 | 19.4 | 132.3 | 招股书写明日期 |  | 已发生 |
| 9 | 2026-10-14 | 19.4 | 151.7 | 招股书写明日期 |  | 已发生 |
| 10 | 2026-10-28 | 19.4 | 171.1 | 招股书写明日期 |  | 未到 |
| 11 | 见下方事件行 | 剩余全部 |  | Q3 财报公布后第 2 个交易日与招股书日期后 180 天取较早者（日期用 cc14 推算，见事件行） |  | 未到 |

10-09 之后的各行（含原文）：
- 2026-10-14（已发生）：招股书分批解禁表第 9/11 行，至多约 19.4 百万股（招股书写明日期）；此前各行合计至多约 132.3 百万股；cc14 记录：提前解禁约 1,940 万股（6:00 a.m. ET）（招股书）；合规未确认本基金股份是否受锁定（§9.0 G2）。招股书原文："6:00 a.m. Eastern Time on October 14, 2026. An aggregate of up to approximately 19.4 million shares held by Directors and Officers, Non-Executive Employees, and Non-Employee Holders."（`data/cc14/raw/web/sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm`）
- 2026-10-28（未到）：招股书分批解禁表第 10/11 行，至多约 19.4 百万股（招股书写明日期）；此前各行合计至多约 151.7 百万股；cc14 记录：提前解禁约 1,940 万股（6:00 a.m. ET）（招股书）；合规未确认本基金股份是否受锁定（§9.0 G2）。招股书原文："6:00 a.m. Eastern Time on October 28, 2026. An aggregate of up to approximately 19.4 million shares held by Directors and Officers, Non-Executive Employees, and Non-Employee Holders."（`data/cc14/raw/web/sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm`）
- 2026-11-10（未到）：招股书分批解禁表第 11/11 行，剩余全部锁定股（Q3 财报公布后第 2 个交易日与招股书日期后 180 天取较早者（日期用 cc14 推算，见事件行））；此前各行合计至多约 171.1 百万股；cc14 推算日 2026-11-10（确认=False）。招股书原文："The earlier of (i) 6:00 a.m. Eastern Time on the second trading day following our release of earnings for the quarter ending September 30, 2026 or (ii) 180 days after the date of this prospectus (the “Lock-up Period”). All remaining shares held by our stockholders not previously eligible for sale, subject to applicable limitations under Rule 144, including for “affiliates” and compliance with other applicable law, as"（`data/cc14/raw/web/sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm`）
- 2026-10-09 16:00 ET..2026-10-14 16:00 ET：窗口内（按 EDGAR 受理时间）Form 144 0 份（拟售合计 0 股、市值 0 美元），Form 4 0 份；10-14 收盘后受理的另列 0 份。Form 144 明细：。窗口按 EDGAR 头文件的受理时间（美东）划分，10-09 收盘后受理的申报 filingDate 仍为 10-09，所以不按 filingDate 划分。来源：SEC 申报列表（`data/cc14/refresh/2026-10-14/raw/sec/submissions/CBRS_CIK0002021728.json`）、各份头文件（`data/cc14/refresh/2026-10-14/raw/sec/filings/CBRS_*_index-headers.html`）与 144 原始 XML（`data/cc14/refresh/2026-10-14/raw/sec/filings/CBRS_*_primary_doc.xml`）。
- 窗口内 Form 4：无。
- 2026-10-14 收盘后受理、不计入窗口：无。
- 10-14 收盘 141.48，10-09 以来 -13.82%。涨跌原因见 4.4。

### 4.4 大幅涨跌与原因

列出窗口内单日 |收益| ≥ 8% 的、以及累计 |收益| ≥ 15% 的。原因只写来源原文支持的事实，查不到的写"未找到"。新闻来源是公开页面，存档在 `raw/web/articles/`。

- **BE 2026-10-14** -9.15%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-10-12** -9.47%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MRVL 2026-10-14** -8.73%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MXL 2026-10-14** -11.08%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MXL 2026-10-09..2026-10-14** -18.03%：窗口内绝对值最大的单日涨跌在 2026-10-14（-11.08%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NBIS 2026-10-14** -10.08%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NBIS 2026-10-09..2026-10-14** -15.86%：窗口内绝对值最大的单日涨跌在 2026-10-14（-10.08%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-10-12** -9.78%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-10-14** -9.28%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-10-09..2026-10-14** -18.76%：窗口内绝对值最大的单日涨跌在 2026-10-12（-9.78%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CBRS 2026-10-12** -10.69%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CRWV 2026-10-14** -15.46%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CRWV 2026-10-09..2026-10-14** -19.86%：窗口内绝对值最大的单日涨跌在 2026-10-14（-15.46%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。

### 4.5 窗口内的其他 SEC 申报（8-K、6-K、S-4/A 等）

窗口为 2026-10-09 16:00 ET 之后到 2026-10-14 16:00 ET，按 EDGAR 头文件的受理时间。

- FORM 2026-10-13 8-K 事项 3.02,7.01,9.01（0001039399-26-000037）："EX-99.1 2 ex-991.htm EX-99.1 Document FormFactor and Teradyne Announce Strategic Collaboration to Accelerate Next-Generation Semiconductor Testing Companies to combine leadership in probe, interface,"（`data/cc14/refresh/2026-10-14/raw/sec/filings/FORM_000103939926000037_ex-991.htm`）
- ENTG 2026-10-14 8-K 事项 8.01（0001101302-26-000154）："and is incorporated herein by reference. Item 9.01. Financial Statements and Exhibits. (d) Exhibits EXHIBIT INDEX Exhibit No. Description 99.1 News Release, dated October 14, 2026. 104 Cover Page Interactive Data File (embedded within the I"（`data/cc14/refresh/2026-10-14/raw/sec/filings/ENTG_000110130226000154_entg-20261014.htm`）

18 只的 Form 144 与 Form 4 份数（窗口内；另列 10-14 收盘后受理的）：

| 名字 | 144（窗口内） | Form 4（窗口内） | 144（收盘后） | Form 4（收盘后） |
|---|---|---|---|---|
| FORM | 0 | 0 | 1 | 1 |
| MRVL | 0 | 1 | 0 | 0 |
| MU | 0 | 0 | 1 | 0 |
| NBIS | 0 | 1 | 0 | 0 |
| NVDA | 0 | 1 | 0 | 0 |
| CRWV | 3 | 0 | 0 | 2 |

2026-10-14 收盘后受理、不计入窗口的申报：
- FORM 144（0001950047-26-010219）受理 2026-10-14 16:20 ET，晚于 2026-10-14 收盘，不计入窗口（`data/cc14/refresh/2026-10-14/raw/sec/filings/FORM_000195004726010219_index-headers.html`）
- FORM 4（0001628280-26-065922）受理 2026-10-14 20:06 ET，晚于 2026-10-14 收盘，不计入窗口（`data/cc14/refresh/2026-10-14/raw/sec/filings/FORM_000162828026065922_index-headers.html`）
- MU 144（0001950047-26-010220）受理 2026-10-14 16:26 ET，晚于 2026-10-14 收盘，不计入窗口（`data/cc14/refresh/2026-10-14/raw/sec/filings/MU_000195004726010220_index-headers.html`）
- CRWV 4（0001769628-26-000448）受理 2026-10-14 19:31 ET，晚于 2026-10-14 收盘，不计入窗口（`data/cc14/refresh/2026-10-14/raw/sec/filings/CRWV_000176962826000448_index-headers.html`）
- CRWV 4（0001769628-26-000449）受理 2026-10-14 19:34 ET，晚于 2026-10-14 收盘，不计入窗口（`data/cc14/refresh/2026-10-14/raw/sec/filings/CRWV_000176962826000449_index-headers.html`）

### 4.6 股息记录的变化

- MU：declared→paid，原除息日 2026-10-14，新除息日 2026-10-14，金额 0.15。

### 4.7 窗口内的公司新闻稿

来源：公司 IR 的新闻稿列表（`raw/web/ir/ir_<代码>_news.*`，NBIS 为 newsroom 页，只有日期），以及 Yahoo、Nasdaq 新闻索引里以电头开头、电头后紧接本公司名称或代码的条目；两者按标题合并。窗口同 4.5（2026-10-09 16:00 ET 之后到 2026-10-14 16:00 ET；只有日期的按 10-10 到 10-14）。全表（含窗口外与第三方电头条目）在 `company_releases.csv`。

- BE（IR 列表覆盖窗口起点）：2026-10-12 06:00 ET "Bloom Energy to Announce Third Quarter 2026 Financial Results on October 22, 2026"（财报日公告）。
- TEM（没有 IR 列表；新闻索引覆盖窗口起点）：2026-10-13 06:00 ET "Ambry Genetics Announces GenomeNext™, a Whole Genome Sequencing Test Solution to Improve Diagnosis for Rare Diseases"。
- AXTI（IR 列表覆盖窗口起点）：无。
- FORM（没有 IR 列表；新闻索引覆盖窗口起点）：无。
- WDC（没有 IR 列表；新闻索引最早一条 2026-10-12 19:15 ET，此前的窗口段可能有遗漏）：无。
- ENTG（IR 列表覆盖窗口起点）：2026-10-14 07:00 ET "Entegris Declares Quarterly Cash Dividend"。
- MRVL（IR 列表覆盖窗口起点）：2026-10-12 09:05 ET "ADDING and REPLACING Marvell Unveils Second-generation Structera X, Industry-first Six-channel CXL 3.2 Memory Expanders for AI Inference"；2026-10-13 09:00 ET "Marvell, Microsoft and Oracle Establish OCP Working Group to Standardize Data Center Hardware Security"；2026-10-13 09:05 ET "Marvell Bolsters Connectivity Portfolio with New 3.2T Protocol-aware Retimer and Second-generation 1.6T AEC DSP"。
- MXL（IR 列表覆盖窗口起点）：2026-10-13 02:35 ET "MaxLinear Accelerates AI-Powered Broadband with Topaz™ and Intelligent Network Innovations at Network X 2026"。
- MU（IR 列表覆盖窗口起点）：无。
- HBM（IR 列表覆盖窗口起点）：无。
- INTC（IR 列表覆盖窗口起点）：2026-10-12 15:32 ET "Intel Accelerates Open Infrastructure for the Agentic AI Era"。
- NBIS（IR 列表覆盖窗口起点）：无。
- LITE（IR 列表覆盖窗口起点）：2026-10-12 06:00 ET "Lumentum, Astera Labs, and Corning to Demonstrate 1060 nm VCSEL-Based PCIe over Optics for AI Rack-Scale Connectivity at the 2026 OCP Global Summit"。
- CBRS（没有 IR 列表；新闻索引覆盖窗口起点）：无。
- TSM（IR 列表覆盖窗口起点）：无。
- NVDA（IR 列表覆盖窗口起点）：2026-10-12 11:00 ET "NVIDIA and Cisco Introduce New Pluggable Optics Form Factor to Scale AI Factories"；2026-10-14 02:01 ET "NVIDIA Commits $250 Million to Advance UK Agentic Safety and Security Research Over the Next Five Years"；2026-10-14 12:10 ET "NVIDIA and Semiconductor Leaders Advance AI Across Chip Design and Manufacturing for AI-Defined Fabs"。
- GOOGL（IR 列表覆盖窗口起点）：2026-10-12 12:00 ET "Google Fitbit Edge: Our all-new smartest fitness tracker ever"。
- CRWV（IR 列表覆盖窗口起点）：无。
- 第三方电头条目（不计入）：无。

### 4.8 已排定的公司活动（投资者日、投资者会议；不含财报）

来源只认公司自己的存档：IR 新闻稿列表（2026-06-16 之后发布的，不受 4.7 的 2026-08-15 起点限制），标题含"Investor / Analyst / Capital Markets / Strategy / Innovation / Technology Day"的记为公司主办的投资者日（investor_day），标题为出席会议、出席投资者活动的记为管理层出席投资者会议（investor_conference）；活动日取标题、RSS 摘要或正文页（`raw/web/ir/release_*.html`，只取电头到"About 本公司"之间）里晚于发布日的日期。另查 IR 活动日程（`ir_<代码>_events*`）里晚于 2026-10-14 的非财报活动。期限：2026-10-14 之后到 2027-01-15。
共扫描到 25 行：在期内 1，已过 24，晚于期限 0，存档无日期 0；全表在 `scheduled_company_events.csv`。在期内的各行已写入 `event_calendar.csv`（type = investor_day 或 investor_conference，confirmed = True），供期权任务按到期日检查是否跨过。

| 名字 | 日期 | 类型 | 公告日 | 2026-10-14 链中早于该日的到期 | 当天或之后第一个到期 |
|---|---|---|---|---|---|
| ENTG | 2026-11-09 | 公司主办的投资者日 | 2026-08-26 | 2026-10-16 | 2026-11-20 |

原文：
- ENTG 2026-11-09（公司 IR 新闻稿列表，存档 `data/cc14/refresh/2026-10-14/raw/web/ir/ir_ENTG_news.json`，sha256 2ecbacab085f…）："Entegris to Host Investor Day on November 9, 2026"

各名字的来源覆盖：
- BE：IR 新闻稿列表最早一条 2026-01-20，覆盖扫描起点；IR 活动日程：`ir_BE_events_upcoming.json` 共 0 条，晚于 2026-10-14 的非财报活动 0 条。
- TEM：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- AXTI：IR 新闻稿列表最早一条 2025-12-02，覆盖扫描起点；IR 活动日程：无。
- FORM：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- WDC：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- ENTG：IR 新闻稿列表最早一条 2025-10-16，覆盖扫描起点；IR 活动日程：无。
- MRVL：IR 新闻稿列表最早一条 2026-08-04，晚于扫描起点 2026-06-16，此前公告的活动可能遗漏；IR 活动日程：无。
- MXL：IR 新闻稿列表最早一条 2026-05-05，覆盖扫描起点；IR 活动日程：无。
- MU：IR 新闻稿列表最早一条 2026-06-01，覆盖扫描起点；IR 活动日程：`ir_MU_events_upcoming.json` 共 0 条，晚于 2026-10-14 的非财报活动 0 条。
- HBM：IR 新闻稿列表最早一条 2026-03-02，覆盖扫描起点；IR 活动日程：`ir_HBM_events_upcoming.json` 共 0 条，晚于 2026-10-14 的非财报活动 0 条。
- INTC：IR 新闻稿列表最早一条 2026-06-16，晚于扫描起点 2026-06-16，此前公告的活动可能遗漏；IR 活动日程：无。
- NBIS：IR 新闻稿列表最早一条 2026-05-28，覆盖扫描起点；IR 活动日程：无。
- LITE：IR 新闻稿列表最早一条 2026-03-10，覆盖扫描起点；IR 活动日程：`ir_LITE_events_upcoming.json` 共 1 条（最晚 2026-11-05），晚于 2026-10-14 的非财报活动 0 条。
- CBRS：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- TSM：IR 新闻稿列表最早一条 2026-07-13，晚于扫描起点 2026-06-16，此前公告的活动可能遗漏；IR 活动日程：无。
- NVDA：IR 新闻稿列表最早一条 2026-07-26，晚于扫描起点 2026-06-16，此前公告的活动可能遗漏；IR 活动日程：`ir_NVDA_events_upcoming.json` 共 0 条，晚于 2026-10-14 的非财报活动 0 条。
- GOOGL：IR 新闻稿列表最早一条 2025-12-22，覆盖扫描起点；IR 活动日程：`ir_GOOGL_events_upcoming.json` 共 1 条（最晚 2026-10-28），晚于 2026-10-14 的非财报活动 0 条。
- CRWV：IR 新闻稿列表最早一条 2026-05-22，覆盖扫描起点；IR 活动日程：`ir_CRWV_events_upcoming.json` 共 0 条，晚于 2026-10-14 的非财报活动 0 条。

对照：Yahoo、Nasdaq 新闻索引（`raw/web/feeds/`）里标题或摘要提到投资者日、分析师日的条目 0 条。新闻索引只作对照，不作确认来源。

## 5. 持仓（13F 股数，S = 10-14 close_raw）

| 名字 | 13F 股数 | S | 市值（美元） | 占 13F 总额（bp） | 20% 张数 | 30% 张数 | 分层 10-09 → 10-14 |
|---|---|---|---|---|---|---|---|
| BE | 2800 | 239.34 | 670,152 | 4.1 | 5 | 8 | C → C |
| TEM | 26781 | 68.32 | 1,829,678 | 11.2 | 53 | 80 | B → B |
| AXTI | 7364 | 61.59 | 453,549 | 2.8 | 14 | 22 | C → C |
| FORM | 3805 | 119.71 | 455,497 | 2.8 | 7 | 11 | C → C |
| WDC | 8303 | 364.10 | 3,023,122 | 18.5 | 16 | 24 | B → B |
| ENTG | 5548 | 153.08 | 849,288 | 5.2 | 11 | 16 | C → C |
| MRVL | 44521 | 245.28 | 10,920,111 | 67.0 | 89 | 133 | B → B |
| MXL | 0 | 78.82 | 0 | 0.0 | 0 | 0 | none → none |
| MU | 42749 | 914.13 | 39,078,144 | 239.7 | 85 | 128 | A → A |
| HBM | 131167 | 24.24 | 3,179,488 | 19.5 | 262 | 393 | B → B |
| INTC | 1360958 | 98.12 | 133,537,203 | 819.1 | 2721 | 4082 | A → A |
| NBIS | 170681 | 186.01 | 31,748,372 | 194.7 | 341 | 512 | A → A |
| LITE | 17398 | 896.33 | 15,594,350 | 95.7 | 34 | 52 | A → B |
| CBRS | 21196 | 141.48 | 2,998,810 | 18.4 | 42 | 63 | B → B |
| TSM | 1109430 | 430.00 | 477,054,900 | 2,926.1 | 2218 | 3328 | A → A |
| NVDA | 652484 | 221.30 | 144,394,711 | 885.7 | 1304 | 1957 | A → A |
| GOOGL | 22466 | 347.64 | 7,810,081 | 47.9 | 44 | 67 | B → B |
| CRWV | 429274 | 65.78 | 28,237,643 | 173.2 | 858 | 1287 | A → A |

bp 的分子是 10-14 市值、分母是 13F（2026-06-30）申报总额，两者日期不同，只作量级参考（同 cc14 §0.1）。

## 6. 期权链质检（10-14，call，K ≥ S，DTE 7 到 110）

| 名字 | 行数 | 到期数 | 当日到期行 | 候选 | bid>0 | 倒挂 | bid>0 而 IV 为 0 | 价差中位（占 mid） | OI 合计 | 标准月度到期数 | 主区合约数 | 主区价差中位 | 主区 OI 中位 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BE | 2422 | 21 | 0 | 277 | 268 | 0 | 0 | 30.96% | 182,249 | 3 | 51 | 29.17% | 131 |
| TEM | 1122 | 18 | 0 | 192 | 170 | 0 | 0 | 61.79% | 147,431 | 3 | 39 | 56.41% | 15 |
| AXTI | 1220 | 16 | 0 | 271 | 238 | 0 | 0 | 40.00% | 67,318 | 3 | 56 | 43.92% | 4 |
| FORM | 400 | 6 | 0 | 38 | 36 | 0 | 0 | 38.63% | 2,893 | 2 | 8 | 37.33% | 28 |
| WDC | 3408 | 17 | 0 | 552 | 347 | 0 | 0 | 71.28% | 125,543 | 3 | 60 | 65.34% | 32 |
| ENTG | 698 | 9 | 0 | 36 | 29 | 0 | 0 | 45.00% | 7,033 | 2 | 6 | 68.79% | 129 |
| MRVL | 2462 | 20 | 0 | 260 | 255 | 0 | 0 | 18.92% | 234,062 | 3 | 35 | 9.66% | 156 |
| MXL | 580 | 9 | 0 | 61 | 61 | 0 | 0 | 25.45% | 19,320 | 3 | 19 | 28.57% | 318 |
| MU | 12078 | 27 | 308 | 1277 | 1181 | 0 | 0 | 42.14% | 522,820 | 3 | 103 | 16.92% | 125 |
| HBM | 116 | 6 | 0 | 10 | 7 | 0 | 0 | 66.67% | 16,504 | 2 | 1 | 66.67% | 2,128 |
| INTC | 2464 | 21 | 154 | 355 | 343 | 0 | 0 | 10.37% | 1,124,673 | 3 | 57 | 5.54% | 152 |
| NBIS | 2090 | 20 | 0 | 262 | 251 | 0 | 0 | 27.34% | 300,334 | 3 | 45 | 20.22% | 332 |
| LITE | 5490 | 20 | 0 | 691 | 589 | 0 | 0 | 36.01% | 38,121 | 3 | 116 | 30.87% | 4 |
| CBRS | 1716 | 15 | 0 | 284 | 204 | 0 | 0 | 64.38% | 75,665 | 2 | 39 | 68.66% | 53 |
| TSM | 2498 | 19 | 0 | 258 | 234 | 0 | 0 | 29.71% | 362,917 | 3 | 28 | 16.66% | 90 |
| NVDA | 4342 | 26 | 106 | 421 | 262 | 0 | 0 | 17.70% | 2,258,706 | 3 | 21 | 4.35% | 12,689 |
| GOOGL | 4674 | 23 | 94 | 460 | 414 | 0 | 0 | 65.60% | 763,324 | 3 | 35 | 14.60% | 2,326 |
| CRWV | 1712 | 20 | 0 | 305 | 297 | 0 | 0 | 20.41% | 684,170 | 3 | 62 | 12.95% | 164 |

"当日到期行"是 2026-10-14 当天到期的合约（链里仍有报价），不进入候选。主区 = DTE 25 到 70、delta 0.10 到 0.35 且 bid > 0 的 call。
WDC 的原始 JSON 里另有根代码 {'WDC1': 106}（调整后合约，交割物不是 100 股），抓取时已剔除，链文件只含 WDC。

## 7. 未取回与局限

- 未取回（只登记，不绕过）：14 个页面。`https://investor.wdc.com/rss/events.xml` HTTP 403；`https://investor.wdc.com/rss/news-releases.xml` HTTP 403；`https://investors.tempus.com/rss/events.xml` HTTP 403；`https://investors.tempus.com/rss/news-releases.xml` HTTP 403；`https://investors.formfactor.com/rss/events.xml` HTTP 403；`https://investors.formfactor.com/rss/news-releases.xml` HTTP 403；`https://investors.cerebras.ai/rss/events.xml` HTTP 403；`https://investors.cerebras.ai/rss/news-releases.xml` HTTP 403；`https://www.nasdaq.com/articles/bloom-energy-stock-has-fallen-20-or-more-5-times-september-2025-it-recovered-4-within` HTTP 403；`https://www.nasdaq.com/articles/why-coreweave-stock-tumbled-today` HTTP 403；`https://www.nasdaq.com/articles/jim-cramer-calls-coreweave-real-deal-stock-crashed-15-very-next-day-should-you-buy-dip` HTTP 403；`https://www.nasdaq.com/articles/google-signed-deal-existing-reactors-so-why-did-oklo-and-nuscale-jump-constellation-energy` HTTP 403；`https://www.nasdaq.com/articles/prediction-alphabet-stock-going-soar-after-oct-28` HTTP 403；`https://www.nasdaq.com/articles/taiwan-semiconductor-manufacturing-just-dropped-major-bombshell-investors-must-be-aware` HTTP 403
- yfinance：yfinance 库默认会话：yfinance 1.x 用 curl_cffi 以 Chrome 浏览器指纹（impersonate='chrome'）访问 Yahoo 非官方接口，本项目没有另设 User-Agent，与 src/cc14/data/fetch_prices.py 的既有用法相同；是否符合数据源规定待法务确认。
- SEC：User-Agent 邮箱只由 `src/cc_overvalued/options/sec_client.py` 从 `config/sec_contact.local` 读取，存档目录在运行时改指到本任务的 `raw/sec/`，输出里不含邮箱。
- SEC 受理时间：submissions JSON 的 acceptanceDateTime 带 Z 后缀，与 EDGAR 头文件的 ACCEPTANCE-DATETIME（美东）相比，差 +8 小时 15 份，不是一致的 UTC，所以窗口一律按头文件划分。
- 其他网站：UA 为 "OptionsTradingStrategies research (one-off archival of a public page; no login)"，两次请求间隔 ≥ 3 秒；Yahoo Finance、Nasdaq 的 RSS 只作新闻索引，原因只从存档原文摘录。
- 财报日为"估计"的名字，下单前须再查公司公告；CBRS 锁定期结束日依赖其三季报日，三季报日公布后须重算。
- 期权链为 Cboe 延迟报价的收盘快照，下单前用 IB 实时报价重核。

## 8. 复算

```
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py fetch-prices   # 已有完整存档则不抓
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py fetch-events   # 缓存优先
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/refresh.py build          # 不联网
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/tests/test_refresh.py
```
