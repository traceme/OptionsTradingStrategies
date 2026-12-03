# cc14-sell 数据刷新：2026-11-27 收盘

规格：`research/cc14/sell/SPEC.md` §1。生成：`src/cc14/sell/refresh.py build`（2026-11-28T00:19:00+00:00 UTC）。本文全部数字由脚本从下列文件读出。
研究用，不下单；股票价格基准为 2026-11-27 常规交易收盘。期权来源、采集时间及是否提供逐档报时见链质量表与最终行动卡，不以标的收盘时间冒充期权报价时间。

本期使用雅虎财经周末期权快照，缺逐档买卖报价时刻；原来源访问失败已保留。与上期源不同，波动率和价差变动不能全部归因于市场，开盘后须实时复核。

## 0. 摘要

- 价格：30 只（目标 18 只、同业池其余 11 只、SPY）到 2026-11-27，共 72,349 行；末日不是 2026-11-27 的代码：无。
- 期权链现价：18 只链文件的 underlying_price 与 2026-11-27 close_raw 相差不超过 0.005 美元的有 18/18 只。
- 与 `data/cc14/refresh/2026-11-20/prices_daily.csv` 的重叠（到 2026-11-20，72,229 行）：逐格修订 22 格，涉及 22 只；adj_close 整段等比重算的：ADI、AMAT、AVGO、ENTG、GOOGL、HBM、INTC、KLAC、LRCX、MCHP、MRVL、MU、NVDA、NXPI、QCOM、SPY、TSM、TXN、WDC；只在旧文件有的行 0，只在新文件有的行 0。
- 财报：窗口内18 只都没有公布财报；下一次财报日已由公司公告确认的：MRVL、MU；其余 16 只仍为估计（截至 2026-11-27 未见公司公告）。
- 单日 |收益| ≥ 8% 的：BE 2026-11-23 +18.09%；AXTI 2026-11-23 +24.37%；AXTI 2026-11-24 -16.94%；AXTI 2026-11-27 +13.73%；FORM 2026-11-23 +11.71%；FORM 2026-11-24 -10.14%；WDC 2026-11-23 +13.84%；ENTG 2026-11-23 +14.08%；ENTG 2026-11-24 -10.02%；MRVL 2026-11-23 +18.37%；MRVL 2026-11-24 -9.10%；MXL 2026-11-23 +21.38%；MXL 2026-11-24 -16.74%；MU 2026-11-23 +19.04%；MU 2026-11-24 -11.01%；HBM 2026-11-23 +10.44%；INTC 2026-11-23 +16.34%；INTC 2026-11-24 -8.15%；NBIS 2026-11-23 +20.28%；NBIS 2026-11-24 -10.73%；LITE 2026-11-23 +18.20%；LITE 2026-11-24 -10.52%；CBRS 2026-11-23 +19.16%；CBRS 2026-11-24 -9.88%；TSM 2026-11-23 +14.08%；NVDA 2026-11-23 +31.48%；CRWV 2026-11-23 +22.32%；CRWV 2026-11-24 -11.85%。
- 已排定的公司活动（2026-11-27 之后到 2027-01-15，不含财报）：MXL 2026-11-30 管理层出席投资者会议；CRWV 2026-12-01 管理层出席投资者会议；CRWV 2026-12-01 管理层出席投资者会议；INTC 2026-12-01 管理层出席投资者会议；MU 2026-12-01 管理层出席投资者会议；MU 2026-12-01 管理层出席投资者会议；NVDA 2026-12-01 管理层出席投资者会议；NVDA 2026-12-01 管理层出席投资者会议；INTC 2026-12-08 管理层出席投资者会议；MXL 2026-12-08 管理层出席投资者会议；INTC 2026-12-09 管理层出席投资者会议；MXL 2026-12-10 管理层出席投资者会议；MXL 2026-12-16 管理层出席投资者会议；MXL 2027-01-12 管理层出席投资者会议（见 4.8）。

## 1. 文件

| 文件 | 内容 |
|---|---|
| `data/cc14/refresh/2026-11-27/prices_daily.csv` | 日价格，格式同 `data/cc14/prices_daily.csv` |
| `data/cc14/refresh/2026-11-27/dtb3_daily.csv` | ^IRX 贴现率，格式同 `data/aux/dtb3_daily.csv` |
| `data/cc14/refresh/2026-11-27/trading_calendar.csv`、`data/cc14/refresh/2026-11-27/ticker_meta.csv` | 上一期文件复制（日历已覆盖到 2027-12-31） |
| `data/cc14/refresh/2026-11-27/earnings_dates.csv` | 财报日，18 只在 2026-11-20 之后的行按 2026-11-27 时点重定 |
| `data/cc14/refresh/2026-11-27/dividends.csv` | 股息，窗口内除息的按 yfinance 核对 |
| `data/cc14/refresh/2026-11-27/event_calendar.csv` | 18 只的财报、除息、CBRS 解禁、已排定的公司活动（投资者日、投资者会议）与市场日程 |
| `data/cc14/refresh/2026-11-27/positions.csv` | 13F 股数不变，S_asof = 2026-11-27 close_raw |
| `research/cc14/sell/data/changes_since_1120.csv` | 逐名变化 |
| `research/cc14/sell/data/events_since_1120.csv` | 事件与来源摘录 |
| `research/cc14/sell/data/next_earnings.csv` | 下一次财报日与确认状态 |
| `research/cc14/sell/data/chain_qc.csv` | 期权链质检 |
| `research/cc14/sell/data/company_releases.csv`、`research/cc14/sell/data/company_release_sources.csv` | 公司新闻稿（2026-08-15 起，标出窗口内的）与各来源覆盖的时间段 |
| `research/cc14/sell/data/scheduled_company_events.csv` | 已排定的公司活动扫描（2026-07-30 起发布的公司新闻稿与 IR 活动日程，含已过与无日期的） |
| `research/cc14/sell/data/sec_filings_window.csv` | 18 只 11-20 起的 SEC 申报与受理时间（EDGAR 头文件，美东）及窗口归属 |
| `research/cc14/sell/data/cbrs_lockup_schedule.csv` | CBRS 招股书分批解禁表逐行解析 |
| `research/cc14/sell/data/iv30_compare.csv` | 11-20 与 11-27 的 ATM IV30（同一函数 vol.chain_iv30） |
| `research/cc14/sell/data/price_overlap_summary.csv`、`research/cc14/sell/data/price_overlap_diffs.csv` | 与 11-20 价格文件的重叠比较 |
| `data/cc14/refresh/2026-11-27/raw/` | 原始存档：yf、yf_events、sec、web（各自带清单） |
| `research/cc14/sell/data/run_manifest.json` | 运行清单（输入与代码 sha256、参数、时间） |

## 2. 核对

### 2.1 期权链现价与收盘价

| 名字 | 链 underlying_price | 2026-11-27 close_raw | 差（美元） | 核对 | Cboe 最后成交时间 | 报价时间（最晚） |
|---|---|---|---|---|---|---|
| BE | 163.02 | 163.020004 | -0.0000 | 一致 |  |  |
| TEM | 55.91 | 55.91 | +0.0000 | 一致 |  |  |
| AXTI | 36.37 | 36.369999 | +0.0000 | 一致 |  |  |
| FORM | 74.39 | 74.389999 | +0.0000 | 一致 |  |  |
| WDC | 292.11 | 292.109985 | +0.0000 | 一致 |  |  |
| ENTG | 135.99 | 135.990005 | -0.0000 | 一致 |  |  |
| MRVL | 140.54 | 140.539993 | +0.0000 | 一致 |  |  |
| MXL | 44.83 | 44.830002 | -0.0000 | 一致 |  |  |
| MU | 646.95 | 646.950012 | -0.0000 | 一致 |  |  |
| HBM | 18.61 | 18.610001 | -0.0000 | 一致 |  |  |
| INTC | 57.4 | 57.400002 | -0.0000 | 一致 |  |  |
| NBIS | 89.46 | 89.459999 | +0.0000 | 一致 |  |  |
| LITE | 514.63 | 514.630005 | -0.0000 | 一致 |  |  |
| CBRS | 94.24 | 94.239998 | +0.0000 | 一致 |  |  |
| TSM | 353.34 | 353.339996 | +0.0000 | 一致 |  |  |
| NVDA | 150.49 | 150.490005 | -0.0000 | 一致 |  |  |
| GOOGL | 274.96 | 274.959991 | +0.0000 | 一致 |  |  |
| CRWV | 44.15 | 44.150002 | -0.0000 | 一致 |  |  |

### 2.2 与 11-20 价格文件的重叠

逐格修订（不含 adj_close 整段等比重算）：

| 代码 | 字段 | 格数 | 最早 | 最晚 | 最大相对差 |
|---|---|---|---|---|---|
| AMAT | volume | 1 | 2026-11-20 | 2026-11-20 | 6.39e-03 |
| AMD | volume | 1 | 2026-11-20 | 2026-11-20 | 4.16e-03 |
| AVGO | volume | 1 | 2026-11-20 | 2026-11-20 | 9.23e-03 |
| AXTI | volume | 1 | 2026-11-20 | 2026-11-20 | 5.79e-03 |
| BE | volume | 1 | 2026-11-20 | 2026-11-20 | 4.76e-03 |
| CBRS | volume | 1 | 2026-11-20 | 2026-11-20 | 5.42e-03 |
| CRWV | volume | 1 | 2026-11-20 | 2026-11-20 | 7.42e-03 |
| GOOGL | volume | 1 | 2026-11-20 | 2026-11-20 | 1.79e-02 |
| INTC | volume | 1 | 2026-11-20 | 2026-11-20 | 4.71e-03 |
| KLAC | volume | 1 | 2026-11-20 | 2026-11-20 | 4.73e-03 |
| LITE | volume | 1 | 2026-11-20 | 2026-11-20 | 5.20e-03 |
| LRCX | volume | 1 | 2026-11-20 | 2026-11-20 | 5.86e-03 |
| MRVL | volume | 1 | 2026-11-20 | 2026-11-20 | 4.49e-03 |
| MU | volume | 1 | 2026-11-20 | 2026-11-20 | 5.57e-03 |
| NBIS | volume | 1 | 2026-11-20 | 2026-11-20 | 5.52e-03 |
| NVDA | volume | 1 | 2026-11-20 | 2026-11-20 | 1.12e-02 |
| QCOM | volume | 1 | 2026-11-20 | 2026-11-20 | 2.69e-03 |
| SPY | volume | 1 | 2026-11-20 | 2026-11-20 | 2.41e-03 |
| TEM | volume | 1 | 2026-11-20 | 2026-11-20 | 3.44e-03 |
| TSM | volume | 1 | 2026-11-20 | 2026-11-20 | 2.73e-03 |
| TXN | volume | 1 | 2026-11-20 | 2026-11-20 | 8.98e-04 |
| WDC | volume | 1 | 2026-11-20 | 2026-11-20 | 3.09e-03 |

adj_close 整段等比重算（Yahoo 在新除息后重算复权，比例 = 新/旧）：ADI 1184 格（比例 − 1 = +1.0e-07）；AMAT 1272 格（比例 − 1 = +1.1e-07）；AVGO 1133 格（比例 − 1 = +1.0e-07）；ENTG 1253 格（比例 − 1 = -1.0e-07）；GOOGL 949 格（比例 − 1 = +1.0e-07）；HBM 128 格（比例 − 1 = -1.2e-07）；INTC 833 格（比例 − 1 = -1.0e-07）；KLAC 1135 格（比例 − 1 = -1.0e-07）；LRCX 1171 格（比例 − 1 = -1.1e-07）；MCHP 2738 格（比例 − 1 = -8.2e-03）；MRVL 1235 格（比例 − 1 = -1.0e-07）；MU 1062 格（比例 − 1 = -1.0e-07）；NVDA 626 格（比例 − 1 = -1.1e-07）；NXPI 1086 格（比例 − 1 = -1.0e-07）；QCOM 1260 格（比例 − 1 = -1.0e-07）；SPY 1270 格（比例 − 1 = +1.0e-07）；TSM 1257 格（比例 − 1 = -1.0e-07）；TXN 1236 格（比例 − 1 = +1.0e-07）；WDC 797 格（比例 − 1 = +1.0e-07）。这些差在 1e-6 量级以下，不影响收益计算。

### 2.3 日历与利率

- 窗口内交易日：2026-11-23、2026-11-24、2026-11-25、2026-11-27；价格与日历不一致的代码：无。
- ^IRX：2741 行，末日 2026-11-27，贴现率 4.153%；与 `data/aux/dtb3_daily.csv`（cc14 原文件，到 09-25）重叠 2195 行，差 > 1e-6 的 0 行（最大差 4.96e-09）。

## 3. 逐名变化（11-20 → 11-27）

IV30 为平值隐含波动按总方差插值到 30 天（`vol.chain_iv30`，与 `research/cc14/vol/sigma_current.csv` 同一函数）；剔除财报 IV30 去掉下一次财报的事件方差。11-20 一列由同一函数在上一期的文件与链上重算，与 `research/cc14/sell/archive/2026-11-20/data/iv30_compare.csv` 一致的 18/18 只（上一期发布表，存档于上一期的 archive 目录）。

| 名字 | S 11-20 | S 11-27 | 收益 | IV30 11-20 | IV30 11-27 | 变化（点） | 剔除财报 IV30 | 下一次财报：11-20 记录 → 11-27 | 下一次除息 |
|---|---|---|---|---|---|---|---|---|---|
| BE | 142.39 | 163.02 | +14.49% | 118.36% | 100.81% | -17.55 | 118.36% → 100.81% | 2027-01-21（estimated）→ 2027-01-21（estimated，AMC） | 无 |
| TEM | 54.04 | 55.91 | +3.46% | 96.56% | 82.18% | -14.38 | 96.56% → 82.18% | 2027-02-01（estimated）→ 2027-02-01（estimated，AMC） | 无 |
| AXTI | 30.57 | 36.37 | +18.97% | 135.54% | 119.05% | -16.49 | 135.54% → 119.05% | 2027-01-28（estimated）→ 2027-01-28（estimated，AMC） | 无 |
| FORM | 73.02 | 74.39 | +1.88% | 97.63% | 95.88% | -1.75 | 97.63% → 95.88% | 2027-01-27（estimated）→ 2027-01-27（estimated，AMC） | 无 |
| WDC | 261.11 | 292.11 | +11.87% | 100.43% | 84.48% | -15.94 | 100.43% → 84.48% | 2027-01-29（estimated）→ 2027-01-29（estimated，AMC） | 2026-12-03（estimated） |
| ENTG | 124.53 | 135.99 | +9.20% | 91.78% | 83.54% | -8.24 | 91.78% → 83.54% | 2027-01-28（estimated）→ 2027-01-28（estimated，BMO） | 无 |
| MRVL | 122.28 | 140.54 | +14.93% | 109.07% | 97.41% | -11.66 | 107.58% → 89.11% | 2026-12-01（scheduled）→ 2026-12-01（scheduled，UNK） | 无 |
| MXL | 41.45 | 44.83 | +8.15% | 121.62% | 111.34% | -10.28 | 121.62% → 111.34% | 2027-01-29（estimated）→ 2027-01-29（estimated，AMC） | 无 |
| MU | 594.51 | 646.95 | +8.82% | 96.82% | 87.55% | -9.27 | 96.82% → 87.55% | 2026-12-17（scheduled）→ 2026-12-17（scheduled，UNK） | 无 |
| HBM | 16.19 | 18.61 | +14.95% | 71.13% | 68.74% | -2.40 | 71.13% → 68.74% | 2027-02-11（estimated）→ 2027-02-11（estimated，BMO） | 2026-12-10（estimated） |
| INTC | 51.28 | 57.40 | +11.93% | 92.35% | 85.63% | -6.72 | 92.35% → 85.63% | 2027-01-29（estimated）→ 2027-01-29（estimated，AMC） | 无 |
| NBIS | 81.31 | 89.46 | +10.02% | 140.91% | 118.82% | -22.08 | 140.91% → 118.82% | 2027-02-11（estimated）→ 2027-02-11（estimated，BMO） | 无 |
| LITE | 460.54 | 514.63 | +11.74% | 108.37% | 97.98% | -10.39 | 108.37% → 97.98% | 2027-02-02（estimated）→ 2027-02-02（estimated，AMC） | 无 |
| CBRS | 82.67 | 94.24 | +14.00% | 121.46% | 94.55% | -26.92 | 121.46% → 94.55% | 2027-02-11（estimated）→ 2027-02-11（estimated，AMC） | 无 |
| TSM | 318.71 | 353.34 | +10.87% | 65.79% | 54.19% | -11.60 | 65.79% → 54.19% | 2027-01-14（estimated）→ 2027-01-14（estimated，BMO） | 2026-12-10（declared） |
| NVDA | 125.53 | 150.49 | +19.88% | 78.58% | 65.19% | -13.39 | 78.58% → 65.19% | 2027-02-16（estimated）→ 2027-02-16（estimated，UNK） | 2026-12-02（estimated） |
| GOOGL | 265.29 | 274.96 | +3.65% | 45.66% | 38.31% | -7.35 | 45.66% → 38.31% | 2027-01-27（estimated）→ 2027-01-27（estimated，AMC） | 2026-12-07（estimated） |
| CRWV | 39.51 | 44.15 | +11.74% | 127.25% | 114.83% | -12.41 | 127.25% → 114.83% | 2027-02-09（estimated）→ 2027-02-09（estimated，AMC） | 无 |

同期 SPY 收益 +5.58%。Cboe 自带的 iv30 字段另列在 `iv30_compare.csv`，只作对照。

逐名事件（详见第 4 节）：

- BE：2026-11-20 公司新闻稿；2026-11-23 单日大幅涨跌；2026-11-25 公司新闻稿。
- TEM：2026-11-25 8-K；2026-11-25 sec_425；2026-11-25 公司新闻稿；2026-11-27 收盘后受理的 SEC 申报。
- AXTI：2026-11-20..2026-11-27 累计大幅涨跌；2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌；2026-11-27 单日大幅涨跌。
- FORM：2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌；2026-11-25 公司新闻稿。
- WDC：2026-11-20 8-K；2026-11-23 单日大幅涨跌；2026-11-27 收盘后受理的 SEC 申报。
- ENTG：2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌。
- MRVL：2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌。
- MXL：2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌。
- MU：2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌。
- HBM：2026-11-23 单日大幅涨跌。
- INTC：2026-11-23 公司新闻稿；2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌。
- NBIS：2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌。
- LITE：2026-11-23 8-K；2026-11-23 公司新闻稿；2026-11-23 单日大幅涨跌；2026-11-24 sec_425；2026-11-24 单日大幅涨跌。
- CBRS：2026-11-20 16:00 ET..2026-11-27 13:00 ET 内部人 144 与 Form 4；2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌；2026-11-27 收盘后受理的 SEC 申报。
- TSM：2026-11-23 单日大幅涨跌；2026-11-25 6-K。
- NVDA：2026-11-20..2026-11-27 累计大幅涨跌；2026-11-23 8-K；2026-11-23 公司新闻稿；2026-11-23 单日大幅涨跌。
- GOOGL：2026-11-24 8-K。
- CRWV：2026-11-23 公司新闻稿；2026-11-23 单日大幅涨跌；2026-11-24 单日大幅涨跌。

## 4. 事件

### 4.1 窗口内公布的财报

窗口内（11-20 收盘后到 11-27 收盘）18 只都没有公布财报。

### 4.2 下一次财报日（11-27 时点）

确认只认公司公告（通讯社新闻稿原文或公司 IR 页面的存档）；没有公司公告的保留上一期的记录并注明核对过的来源。yfinance 日历只作对照（11-28 取）。

| 名字 | 日期 | 时段 | 已确认 | 状态 | 上一期（11-20） 记录 | 另一估计 | yfinance 对照 |
|---|---|---|---|---|---|---|---|
| BE | 2027-01-21 | AMC | 否 | estimated | 2027-01-21（estimated） |  | 2027-02-05 |
| TEM | 2027-02-01 | AMC | 否 | estimated | 2027-02-01（estimated） |  | 2027-02-23 |
| AXTI | 2027-01-28 | AMC | 否 | estimated | 2027-01-28（estimated） |  | 2027-02-19 |
| FORM | 2027-01-27 | AMC | 否 | estimated | 2027-01-27（estimated） |  | 2027-02-04 |
| WDC | 2027-01-29 | AMC | 否 | estimated | 2027-01-29（estimated） |  | 2027-01-29 |
| ENTG | 2027-01-28 | BMO | 否 | estimated | 2027-01-28（estimated） |  | 2027-02-04 |
| MRVL | 2026-12-01 | UNK | 是 | scheduled | 2026-12-01（scheduled） |  | 2026-12-02 |
| MXL | 2027-01-29 | AMC | 否 | estimated | 2027-01-29（estimated） |  | 2027-01-29 |
| MU | 2026-12-17 | UNK | 是 | scheduled | 2026-12-17（scheduled） |  | 2026-12-18 |
| HBM | 2027-02-11 | BMO | 否 | estimated | 2027-02-11（estimated） |  | 2027-02-19 |
| INTC | 2027-01-29 | AMC | 否 | estimated | 2027-01-29（estimated） |  | 2027-01-29 |
| NBIS | 2027-02-11 | BMO | 否 | estimated | 2027-02-11（estimated） |  | 2027-02-11 |
| LITE | 2027-02-02 | AMC | 否 | estimated | 2027-02-02（estimated） |  | 2027-02-02 |
| CBRS | 2027-02-11 | AMC | 否 | estimated | 2027-02-11（estimated） |  | 2026-11-13 |
| TSM | 2027-01-14 | BMO | 否 | estimated | 2027-01-14（estimated） |  | 2027-01-14 |
| NVDA | 2027-02-16 | UNK | 否 | estimated | 2027-02-16（estimated） |  | 2026-11-18 |
| GOOGL | 2027-01-27 | AMC | 否 | estimated | 2027-01-27（estimated） |  | 2027-02-04 |
| CRWV | 2027-02-09 | AMC | 否 | estimated | 2027-02-09（estimated） |  | 2026-11-11 |

公司公告原文：
- MRVL（BUSINESS WIRE，电头 2026-11-06，发布 2026-11-06 09:05 ET，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MRVL_investor-marvell-com-news-events-press-releases-detail-1041-marvell-technology-inc-announces-conference-call-to-review-t.html`）："will conduct a conference call following the release of its third quarter of fiscal year 2027 financial results on Tuesday, December 1, 2026, at 1:30 p.m. Pacific Time. Conference Call Interested parties may join the live conference call without operator assistance at Call me™ (link will be active a"；yfinance 日历为 2026-12-02，比公告晚 1 天。
- MU（GLOBE NEWSWIRE，电头 2026-11-19，发布 2026-11-19 16:01 ET，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MU_investors-micron-com-news-press-release-2026-Micron-Technology-to-Report-Fiscal-First-Quarter-Results-on-December-17-202.html`）："will hold its fiscal first quarter earnings conference call on Thursday, Dec. 17, 2026, at 2:30 p.m. Mountain time. The call will be webcast live at http://investors.micron.com/ . Webcast replays of presentations can be accessed from Micron’s Inv"；yfinance 日历为 2026-12-18，比公告晚 1 天。

上一季的财报日公告提前几天（公司 IR 新闻稿列表里标题为财报日公告、其后 120 天内有已公布财报的最近一条；`next_earnings.csv` 的 prev_announce_*、prev_lead_days、implied_announce_date）。按同样的提前天数推下一次公告日，用来判断"截至 11-27 未见公告"是否合乎该公司自己的惯例：

| 名字 | 上一季公告日 | 上一季公布日 | 提前（天） | 下一次财报日 | 按此推算的公告日 | 11-27 前应已公告 |
|---|---|---|---|---|---|---|
| BE | 2026-10-12 | 2026-10-22 | 10 | 2027-01-21 | 2027-01-11 | 否 |
| AXTI | 2026-10-01 | 2026-10-29 | 28 | 2027-01-28 | 2026-12-31 | 否 |
| ENTG | 2026-10-01 | 2026-10-29 | 28 | 2027-01-28 | 2026-12-31 | 否 |
| MXL | 2026-10-01 | 2026-10-22 | 21 | 2027-01-29 | 2027-01-08 | 否 |
| MU | 2026-08-26 | 2026-09-30 | 35 | 2026-12-17 | 2026-11-12 | 已确认 |
| HBM | 2026-10-15 | 2026-11-12 | 28 | 2027-02-11 | 2027-01-14 | 否 |
| INTC | 2026-10-06 | 2026-10-29 | 23 | 2027-01-29 | 2027-01-06 | 否 |
| NBIS | 2026-10-30 | 2026-11-12 | 13 | 2027-02-11 | 2027-01-29 | 否 |
| LITE | 2026-10-05 | 2026-11-02 | 28 | 2027-02-02 | 2027-01-05 | 否 |
| NVDA | 2026-10-28 | 2026-11-17 | 20 | 2027-02-16 | 2027-01-27 | 否 |
| GOOGL | 2026-10-06 | 2026-10-28 | 22 | 2027-01-27 | 2027-01-05 | 否 |
| CRWV | 2026-10-27 | 2026-11-10 | 14 | 2027-02-09 | 2027-01-26 | 否 |

"上一季"指 `earnings_dates.csv` 中 11-27 及之前最近一次已公布的财报；只接受对应这一次公布的公告，对应更早季度的不采用（记为未找到）。

IR 新闻稿列表不含上一季财报日公告的：TEM（最近一次公布 2026-11-02；未找到：IR 列表中没有对应最近一次公布的财报日公告）；FORM（最近一次公布 2026-10-28；未找到：IR 列表中没有对应最近一次公布的财报日公告）；WDC（最近一次公布 2026-10-22；未找到：IR 列表中没有对应最近一次公布的财报日公告）；MRVL（最近一次公布 2026-08-27；未找到：IR 列表中没有对应最近一次公布的财报日公告）；CBRS（最近一次公布 2026-11-12；未找到：IR 列表中没有对应最近一次公布的财报日公告）；TSM（最近一次公布 2026-10-15；未找到：IR 列表中没有对应最近一次公布的财报日公告）（列表条数有限，或公司不单独发公告；TSM 用 IR 财务日历）。"是，但未见公告"的：无。

### 4.3 CBRS 解禁与内部人申报

招股书（424B4，`data/cc14/raw/web/sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm`，sha256 78f717d0ed48…）的"Earliest Date Available for Sale in the Public Market"表共 11 行，逐行解析如下（IPO 价 185.00 美元；股数为"至多约"，实际可售与实际卖出都可能更少）：

| 行 | 日期（6:00 a.m. ET） | 至多（百万股） | 累计（百万股） | 日期依据 | 条件 | 11-27 时点 |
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
| 10 | 2026-10-28 | 19.4 | 171.1 | 招股书写明日期 |  | 已发生 |
| 11 | 2026-11-09 | 剩余全部 |  | 封面 Prospectus dated May 13, 2026 后 180 天为 2026-11-09；Q3 实际公布 2026-11-12 后第 2 个交易日为 2026-11-16；按条款取较早的 2026-11-09（不代表实际卖出） |  | 已发生 |

11-20 之后的各行（含原文）：
- 2026-11-20 16:00 ET..2026-11-27 13:00 ET：窗口内（按 EDGAR 受理时间）Form 144 0 份（拟售合计 0 股、市值 0 美元），Form 4 4 份；11-27 收盘后受理的另列 1 份。Form 144 明细：。窗口按 EDGAR 头文件的受理时间（美东）划分，11-20 收盘后受理的申报 filingDate 仍为 11-20，所以不按 filingDate 划分。来源：SEC 申报列表（`data/cc14/refresh/2026-11-27/raw/sec/submissions/CBRS_CIK0002021728.json`）、各份头文件（`data/cc14/refresh/2026-11-27/raw/sec/filings/CBRS_*_index-headers.html`）与 144 原始 XML（`data/cc14/refresh/2026-11-27/raw/sec/filings/CBRS_*_primary_doc.xml`）。
- 窗口内 Form 4：0001628280-26-075342（受理 2026-11-20 18:58 ET）；0001628280-26-075343（受理 2026-11-20 18:58 ET）；0001628280-26-075344（受理 2026-11-20 18:59 ET）；0001628280-26-075345（受理 2026-11-20 18:59 ET）。
- 2026-11-27 收盘后受理、不计入窗口：144 0001628280-26-076068（受理 2026-11-27 13:32 ET）。
- 11-27 收盘 94.24，11-20 以来 +14.00%。涨跌原因见 4.4。

### 4.4 大幅涨跌与原因

列出窗口内单日 |收益| ≥ 8% 的、以及累计 |收益| ≥ 15% 的。原因只写来源原文支持的事实，查不到的写"未找到"。新闻来源是公开页面，存档在 `raw/web/articles/`。

- **BE 2026-11-23** +18.09%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-11-23** +24.37%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-11-24** -16.94%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-11-27** +13.73%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-11-20..2026-11-27** +18.97%：窗口内绝对值最大的单日涨跌在 2026-11-23（+24.37%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **FORM 2026-11-23** +11.71%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **FORM 2026-11-24** -10.14%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **WDC 2026-11-23** +13.84%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **ENTG 2026-11-23** +14.08%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **ENTG 2026-11-24** -10.02%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MRVL 2026-11-23** +18.37%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MRVL 2026-11-24** -9.10%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MXL 2026-11-23** +21.38%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MXL 2026-11-24** -16.74%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MU 2026-11-23** +19.04%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MU 2026-11-24** -11.01%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **HBM 2026-11-23** +10.44%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **INTC 2026-11-23** +16.34%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **INTC 2026-11-24** -8.15%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NBIS 2026-11-23** +20.28%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NBIS 2026-11-24** -10.73%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-11-23** +18.20%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-11-24** -10.52%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CBRS 2026-11-23** +19.16%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CBRS 2026-11-24** -9.88%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **TSM 2026-11-23** +14.08%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NVDA 2026-11-23** +31.48%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NVDA 2026-11-20..2026-11-27** +19.88%：窗口内绝对值最大的单日涨跌在 2026-11-23（+31.48%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CRWV 2026-11-23** +22.32%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CRWV 2026-11-24** -11.85%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。

### 4.5 窗口内的其他 SEC 申报（8-K、6-K、S-4/A 等）

窗口为 2026-11-20 16:00 ET 之后到 2026-11-27 13:00 ET，按 EDGAR 头文件的受理时间。

- TEM 2026-11-25 425 事项 无（0001193125-26-478570）："425 1 d51820d425.htm 425 425 UNITED STATES SECURITIES AND EXCHANGE COMMISSION Washington, D.C. 20549 FORM 8-K CURRENT REPORT Pursuant to Section 13 or 15(d) of the Securities Exchange Act of 1934 Date"（`data/cc14/refresh/2026-11-27/raw/sec/filings/TEM_000119312526478570_d51820d425.htm`）
- TEM 2026-11-25 8-K 事项 1.01,2.03,8.01（0001193125-26-478564）："Item 1.01 Entry into a Material Definitive Agreement. Ares Credit Agreement On November 25, 2026 (the “ Effective Date ”), Tempus entered into a Credit Agreement (the “Credit Agreement” ) by and among Tempus, the lenders party thereto, Ares Capital Corporation, as administrative agent and collateral agent (in such capacities, the “Administrative Agent” and the “Collateral Agent,” respectively), Ares Capital Management LLC, as lead arranger and bookrunner, and ACF Finco I LP, as revolving agent (the “Revolving Agent” )."（`data/cc14/refresh/2026-11-27/raw/sec/filings/TEM_000119312526478564_d51820d8k.htm`）
- WDC 2026-11-20 8-K 事项 5.07（0001628280-26-075289）："Item 5.07 Submission of Matters to a Vote of Security Holders. Western Digital Corporation (the “Company”) held its annual meeting of stockholders (the “Annual Meeting”) on November 20, 2026."（`data/cc14/refresh/2026-11-27/raw/sec/filings/WDC_000162828026075289_wdc-20261120.htm`）
- LITE 2026-11-24 425 事项 无（0001193125-26-476165）："425 1 d157120d425.htm 425 425 Filed by Lumentum Holdings Inc. Pursuant to Rule 425 Under the Securities Act of 1933 and deemed filed pursuant to Rule 14a-12 under the Securities Exchange Act of 1934 S"（`data/cc14/refresh/2026-11-27/raw/sec/filings/LITE_000119312526476165_d157120d425.htm`）
- LITE 2026-11-23 8-K 事项 5.07（0001628280-26-075535）："lite-20261118 0001633978 false 0001633978 2026-11-23 2026-11-23 UNITED STATES SECURITIES AND EXCHANGE COMMISSION Washington, D.C. 20549 Form 8-K CURRENT REPORT Pursuant to Section 13 or 15(d) of the S"（`data/cc14/refresh/2026-11-27/raw/sec/filings/LITE_000162828026075535_lite-20261118.htm`）
- TSM 2026-11-25 6-K 事项 无（0001046179-26-000807）："6-K 1 tsm-dividendadjustmentx202.htm 6-K Document 1934 Act Registration No. 1-14700 UNITED STATES SECURITIES AND EXCHANGE COMMISSION Washington, D.C. 20549 _____________________________ FORM 6-K _____"（`data/cc14/refresh/2026-11-27/raw/sec/filings/TSM_000104617926000807_tsm-dividendadjustmentx202.htm`）
- TSM 2026-11-25 6-K 事项 无（0001046179-26-000805）："6-K 1 tsm-monthend6kx20261125.htm 6-K Document 1934 Act Registration No. 1-14700 UNITED STATES SECURITIES AND EXCHANGE COMMISSION Washington, D.C. 20549 _____________________________ FORM 6-K ________"（`data/cc14/refresh/2026-11-27/raw/sec/filings/TSM_000104617926000805_tsm-monthend6kx20261125.htm`）
- NVDA 2026-11-23 8-K 事项 5.02,9.01（0001045810-26-000090）："to this Current Report on Form 8-K. Item 9.01. Financial Statements and Exhibits. (d) Exhibits Exhibit Description 99.1 Press Release, dated November 23, 2026 104 The cover page of this Current Report on Form 8-K, formatted in inline XBRL ("（`data/cc14/refresh/2026-11-27/raw/sec/filings/NVDA_000104581026000090_nvda-20261122.htm`）
- GOOGL 2026-11-24 8-K 事项 8.01,9.01（0001193125-26-475973）："8-K Depositary Shares, each representing a 1/20th interest in a share of 6.25% of Series A Mandatory Convertible Preferred Stock, par value $0.001 per Depositary Shares, each representing a 1/20th int"（`data/cc14/refresh/2026-11-27/raw/sec/filings/GOOGL_000119312526475973_d91615d8k.htm`）

18 只的 Form 144 与 Form 4 份数（窗口内；另列 11-27 收盘后受理的）：

| 名字 | 144（窗口内） | Form 4（窗口内） | 144（收盘后） | Form 4（收盘后） |
|---|---|---|---|---|
| TEM | 1 | 2 | 0 | 1 |
| WDC | 1 | 13 | 1 | 0 |
| MRVL | 0 | 1 | 0 | 0 |
| NBIS | 0 | 1 | 0 | 0 |
| LITE | 4 | 9 | 0 | 0 |
| CBRS | 0 | 4 | 1 | 0 |
| NVDA | 0 | 1 | 0 | 0 |
| GOOGL | 0 | 1 | 0 | 0 |
| CRWV | 7 | 8 | 0 | 0 |

2026-11-27 收盘后受理、不计入窗口的申报：
- TEM 4（0002024169-26-000027）受理 2026-11-27 16:15 ET，晚于 2026-11-27 收盘，不计入窗口（`data/cc14/refresh/2026-11-27/raw/sec/filings/TEM_000202416926000027_index-headers.html`）
- WDC 144（0001950047-26-011556）受理 2026-11-27 13:02 ET，晚于 2026-11-27 收盘，不计入窗口（`data/cc14/refresh/2026-11-27/raw/sec/filings/WDC_000195004726011556_index-headers.html`）
- CBRS 144（0001628280-26-076068）受理 2026-11-27 13:32 ET，晚于 2026-11-27 收盘，不计入窗口（`data/cc14/refresh/2026-11-27/raw/sec/filings/CBRS_000162828026076068_index-headers.html`）

### 4.6 股息记录的变化

- MCHP：新增 paid，原除息日 无，新除息日 2026-11-23，金额 0.455。

### 4.7 窗口内的公司新闻稿

来源：公司 IR 的新闻稿列表（`raw/web/ir/ir_<代码>_news.*`，NBIS 为 newsroom 页，只有日期），以及 Yahoo、Nasdaq 新闻索引里以电头开头、电头后紧接本公司名称或代码的条目；两者按标题合并。窗口同 4.5（2026-11-20 16:00 ET 之后到 2026-11-27 13:00 ET；只有日期的按 11-21 到 11-27）。全表（含窗口外与第三方电头条目）在 `company_releases.csv`。

- BE（IR 列表覆盖窗口起点）：2026-11-20 16:37 ET "Bloom Energy Supports Lincoln Fire & Rescue Ahead of Ohio State-Nebraska Matchup"；2026-11-25 10:12 ET "Bloom Energy Joins Nashville Firefighters to Support Local Students and Families Ahead of Tennessee-Vanderbilt Matchup"。
- TEM（没有 IR 列表；新闻索引覆盖窗口起点）：2026-11-25 08:30 ET "Tempus Announces Five-Year Extension of Strategic Oncology Collaboration with AstraZeneca"。
- AXTI（IR 列表覆盖窗口起点）：无。
- FORM（没有 IR 列表；新闻索引覆盖窗口起点）：2026-11-25 17:00 ET "FormFactor Announces Participation at Upcoming Conferences"。
- WDC（没有 IR 列表；新闻索引最早一条 2026-11-23 13:53 ET，此前的窗口段可能有遗漏）：无。
- ENTG（IR 列表覆盖窗口起点）：无。
- MRVL（IR 列表覆盖窗口起点）：无。
- MXL（IR 列表覆盖窗口起点）：无。
- MU（IR 列表覆盖窗口起点）：无。
- HBM（IR 列表覆盖窗口起点）：无。
- INTC（IR 列表覆盖窗口起点）：2026-11-23 16:30 ET "Intel Corporation to Participate in Upcoming Investor Conferences"。
- NBIS（IR 列表覆盖窗口起点）：无。
- LITE（IR 列表覆盖窗口起点）：2026-11-23 00:00 ET "Lumentum named to TIME’s 2027 America’s Top Manufacturers"。
- CBRS（没有 IR 列表；新闻索引覆盖窗口起点）：无。
- TSM（IR 列表覆盖窗口起点）：无。
- NVDA（IR 列表覆盖窗口起点）：2026-11-23 08:55 ET "NVIDIA Board Reinstates Jensen Huang as President, CEO and Board Director"。
- GOOGL（IR 列表覆盖窗口起点）：无。
- CRWV（IR 列表覆盖窗口起点）：2026-11-23 16:05 ET "CoreWeave to Participate in the 2026 UBS Global Technology and AI Conference"。
- 第三方电头条目（不计入）：无。

### 4.8 已排定的公司活动（投资者日、投资者会议；不含财报）

来源只认公司自己的存档：IR 新闻稿列表（2026-07-30 之后发布的，不受 4.7 的 2026-08-15 起点限制），标题含"Investor / Analyst / Capital Markets / Strategy / Innovation / Technology Day"的记为公司主办的投资者日（investor_day），标题为出席会议、出席投资者活动的记为管理层出席投资者会议（investor_conference）；活动日取标题、RSS 摘要或正文页（`raw/web/ir/release_*.html`，只取电头到"About 本公司"之间）里晚于发布日的日期。另查 IR 活动日程（`ir_<代码>_events*`）里晚于 2026-11-27 的非财报活动。期限：2026-11-27 之后到 2027-01-15。
共扫描到 36 行：在期内 14，已过 21，晚于期限 0，存档无日期 1；全表在 `scheduled_company_events.csv`。在期内的各行已写入 `event_calendar.csv`（type = investor_day 或 investor_conference，confirmed = True），供期权任务按到期日检查是否跨过。

| 名字 | 日期 | 类型 | 公告日 | 2026-11-27 链中早于该日的到期 | 当天或之后第一个到期 |
|---|---|---|---|---|---|
| MXL | 2026-11-30 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| CRWV | 2026-12-01 | 管理层出席投资者会议 | 2026-11-23 | 无 | 2026-12-04 |
| CRWV | 2026-12-01 | 管理层出席投资者会议 |  | 无 | 2026-12-04 |
| INTC | 2026-12-01 | 管理层出席投资者会议 | 2026-11-23 | 无 | 2026-12-04 |
| MU | 2026-12-01 | 管理层出席投资者会议 | 2026-11-12 | 2026-11-30 | 2026-12-02 |
| MU | 2026-12-01 | 管理层出席投资者会议 |  | 2026-11-30 | 2026-12-02 |
| NVDA | 2026-12-01 | 管理层出席投资者会议 | 2026-11-19 | 2026-11-30 | 2026-12-02 |
| NVDA | 2026-12-01 | 管理层出席投资者会议 |  | 2026-11-30 | 2026-12-02 |
| INTC | 2026-12-08 | 管理层出席投资者会议 | 2026-11-23 | 2026-12-04 | 2026-12-11 |
| MXL | 2026-12-08 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| INTC | 2026-12-09 | 管理层出席投资者会议 | 2026-11-23 | 2026-12-04 | 2026-12-11 |
| MXL | 2026-12-10 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| MXL | 2026-12-16 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| MXL | 2027-01-12 | 管理层出席投资者会议 | 2026-11-17 | 2026-12-18 | 2027-01-15 |

原文：
- MXL 2026-11-30（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 5f95dc157f3e…）："cy (RF), analog, digital and mixed-signal integrated circuits, today announced that it will participate in the upcoming financial conferences: UBS Global Technology and AI Conference in Scottsdale on Nov. 30 th . MaxLinear’s presentation is scheduled for 4:55 p.m. MT"
- CRWV 2026-12-01（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_CRWV_investors-coreweave-com-news-news-details-2026-CoreWeave-to-Participate-in-the-2026-UBS-Global-Technology-and-AI-Confere.html`，sha256 eb9375ef21ce…）："ial Cloud for AI™, today announced that Nitin Agrawal, CFO, will present at the 2026 UBS Global Technology and AI Conference in Scottsdale, AZ. The discussion will begin at 11:35 a.m. Eastern Time on December 1st. A live webcast and replay of the presentations will be ava"
- CRWV 2026-12-01（公司 IR 活动日程，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/ir_CRWV_events_upcoming.json`，sha256 09818243d491…）："{"Title": "2026 UBS Global Technology and AI Conference", "StartDate": "12/01/2026 11:35:00"}"
- INTC 2026-12-01（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_INTC_www-intc-com-news-events-press-releases-detail-1788-intel-corporation-to-participate-in-upcoming-investor.html`，sha256 eccbdbf07aca…）：" PM EST SANTA CLARA, Calif.--(BUSINESS WIRE)-- Intel Corporation today announced that company executives will participate in the following investor events to discuss Intel’s business and strategy: On December 1 at 1:15 p.m. PST, David Zinsner, executive vice president a"
- MU 2026-12-01（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MU_investors-micron-com-news-press-release-2026-Micron-Announces-Participation-in-Investor-Events-default-aspx.html`，sha256 8d3bc8f29ffb…）："ing investor events: TomorrowX Summit in Austin, Texas, on Wednesday, November 18, at 10:50 a.m. Mountain Time. 30th Annual UBS Global Technology and AI Conference in Scottsdale, Arizona, on Tuesday, December 1, at 8:15 a.m. Mountain Time. Live webcasts and subsequent r"
- MU 2026-12-01（公司 IR 活动日程，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/ir_MU_events_upcoming.json`，sha256 0a596c68322a…）："{"Title": "30th Annual UBS Global Technology and AI Conference", "StartDate": "12/01/2026 10:15:00"}"
- NVDA 2026-12-01（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_NVDA_investor-nvidia-com-news-press-release-details-2026-NVIDIA-Announces-Upcoming-Event-for-Financial-Community-5d06fa639-de.html`，sha256 be29f47996ed…）："new window) SANTA CLARA, Calif., Nov. 19, 2026 (GLOBE NEWSWIRE) -- NVIDIA will present at the following event for the financial community: 30th Annual UBS Global Technology and AI Conference Tuesday, Dec. 1, 6:35 a.m. PT Interested parties can listen to the live aud"
- NVDA 2026-12-01（公司 IR 活动日程，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/ir_NVDA_events_upcoming.json`，sha256 5389678373c6…）："{"Title": "UBS Global Technology and AI Conference", "StartDate": "12/01/2026 07:35:00"}"
- INTC 2026-12-08（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_INTC_www-intc-com-news-events-press-releases-detail-1788-intel-corporation-to-participate-in-upcoming-investor.html`，sha256 eccbdbf07aca…）："d strategy: On December 1 at 1:15 p.m. PST, David Zinsner, executive vice president and chief financial officer, will participate in a fireside chat at the UBS Global Technology and AI Conference. On December 8 at 11:00 a.m. PST, John Pitzer, corporate vice president, g"
- MXL 2026-12-08（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 5f95dc157f3e…）：" . MaxLinear’s presentation is scheduled for 4:55 p.m. MT. A webcast of the session will be available at https://investors.maxlinear.com . Wells Fargo 9 th Annual TMT Summit in Rancho Palos Verdes on Dec. 8th. MaxLinear’s presentation is scheduled for 3:00 p.m. PT. A "
- INTC 2026-12-09（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_INTC_www-intc-com-news-events-press-releases-detail-1788-intel-corporation-to-participate-in-upcoming-investor.html`，sha256 eccbdbf07aca…）："nd AI Conference. On December 8 at 11:00 a.m. PST, John Pitzer, corporate vice president, global treasury and investor relations, will participate in a fireside chat at the Wells Fargo TMT Summit. On December 9 at 12:50 p.m. PST, David Zinsner, executive vice president "
- MXL 2026-12-10（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 5f95dc157f3e…）："ar’s presentation is scheduled for 3:00 p.m. PT. A webcast of the session will be available at https://investors.maxlinear.com . Barclays 24 th Annual Global Technology Conference in San Francisco on Dec. 10 th . MaxLinear’s presentation is scheduled for 8:45 a.m. PT"
- MXL 2026-12-16（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 5f95dc157f3e…）："sco on Dec. 10 th . MaxLinear’s presentation is scheduled for 8:45 a.m. PT. A webcast of the session will be available at https://investors.maxlinear.com . Northland Virtual Growth Conference 2026 on Dec. 16 th . Needham 29 th Annual Growth Conference in New York on "
- MXL 2027-01-12（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-27/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 5f95dc157f3e…）："a.m. PT. A webcast of the session will be available at https://investors.maxlinear.com . Northland Virtual Growth Conference 2026 on Dec. 16 th . Needham 29 th Annual Growth Conference in New York on Jan. 12, 2027. Presentation details will be available on the investor rel"

标题像活动公告、但存档里找不到活动日的：
- ENTG 2026-11-09 "Entegris Details Growth Strategy and Long-Term Financial Model at 2026 Capital Markets Day"（`data/cc14/refresh/2026-11-27/raw/web/ir/release_ENTG_investor-entegris-com-news-news-details-2026-Entegris-Details-Growth-Strategy-and-Long-Term-Financial-Model-at-2026-Capi.html`）

各名字的来源覆盖：
- BE：IR 新闻稿列表最早一条 2026-06-15，覆盖扫描起点；IR 活动日程：`ir_BE_events_upcoming.json` 共 0 条，晚于 2026-11-27 的非财报活动 0 条。
- TEM：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- AXTI：IR 新闻稿列表最早一条 2025-12-30，覆盖扫描起点；IR 活动日程：无。
- FORM：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- WDC：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- ENTG：IR 新闻稿列表最早一条 2026-01-20，覆盖扫描起点；IR 活动日程：无。
- MRVL：IR 新闻稿列表最早一条 2026-09-25，晚于扫描起点 2026-07-30，此前公告的活动可能遗漏；IR 活动日程：无。
- MXL：IR 新闻稿列表最早一条 2026-05-19，覆盖扫描起点；IR 活动日程：无。
- MU：IR 新闻稿列表最早一条 2026-07-01，覆盖扫描起点；IR 活动日程：`ir_MU_events_upcoming.json` 共 1 条（最晚 2026-12-01），晚于 2026-11-27 的非财报活动 1 条。
- HBM：IR 新闻稿列表最早一条 2026-05-01，覆盖扫描起点；IR 活动日程：`ir_HBM_events_upcoming.json` 共 0 条，晚于 2026-11-27 的非财报活动 0 条。
- INTC：IR 新闻稿列表最早一条 2026-08-07，晚于扫描起点 2026-07-30，此前公告的活动可能遗漏；IR 活动日程：无。
- NBIS：IR 新闻稿列表最早一条 2026-08-24，晚于扫描起点 2026-07-30，此前公告的活动可能遗漏；IR 活动日程：无。
- LITE：IR 新闻稿列表最早一条 2026-04-06，覆盖扫描起点；IR 活动日程：`ir_LITE_events_upcoming.json` 共 0 条，晚于 2026-11-27 的非财报活动 0 条。
- CBRS：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- TSM：IR 新闻稿列表最早一条 2026-08-10，晚于扫描起点 2026-07-30，此前公告的活动可能遗漏；IR 活动日程：无。
- NVDA：IR 新闻稿列表最早一条 2026-10-21，晚于扫描起点 2026-07-30，此前公告的活动可能遗漏；IR 活动日程：`ir_NVDA_events_upcoming.json` 共 1 条（最晚 2026-12-01），晚于 2026-11-27 的非财报活动 1 条。
- GOOGL：IR 新闻稿列表最早一条 2026-02-12，覆盖扫描起点；IR 活动日程：`ir_GOOGL_events_upcoming.json` 共 0 条，晚于 2026-11-27 的非财报活动 0 条。
- CRWV：IR 新闻稿列表最早一条 2026-06-29，覆盖扫描起点；IR 活动日程：`ir_CRWV_events_upcoming.json` 共 1 条（最晚 2026-12-01），晚于 2026-11-27 的非财报活动 1 条。

对照：Yahoo、Nasdaq 新闻索引（`raw/web/feeds/`）里标题或摘要提到投资者日、分析师日的条目 1 条：ENTG 2026-11-10 "Entegris Sets Long-Term Growth Targets; Announces $500 Mln Share Buyback Program; Lifts Dividend"（feeds/nasdaq_ENTG.xml）。新闻索引只作对照，不作确认来源。

## 5. 持仓（13F 股数，S = 11-27 close_raw）

| 名字 | 13F 股数 | S | 市值（美元） | 占 13F 总额（bp） | 20% 张数 | 30% 张数 | 分层 11-20 → 11-27 |
|---|---|---|---|---|---|---|---|
| BE | 2800 | 163.02 | 456,456 | 2.8 | 5 | 8 | C → C |
| TEM | 26781 | 55.91 | 1,497,326 | 9.2 | 53 | 80 | C → C |
| AXTI | 7364 | 36.37 | 267,829 | 1.6 | 14 | 22 | C → C |
| FORM | 3805 | 74.39 | 283,054 | 1.7 | 7 | 11 | C → C |
| WDC | 8303 | 292.11 | 2,425,389 | 14.9 | 16 | 24 | B → B |
| ENTG | 5548 | 135.99 | 754,473 | 4.6 | 11 | 16 | C → C |
| MRVL | 44521 | 140.54 | 6,256,981 | 38.4 | 89 | 133 | B → B |
| MXL | 0 | 44.83 | 0 | 0.0 | 0 | 0 | none → none |
| MU | 42749 | 646.95 | 27,656,466 | 169.6 | 85 | 128 | A → A |
| HBM | 131167 | 18.61 | 2,441,018 | 15.0 | 262 | 393 | B → B |
| INTC | 1360958 | 57.40 | 78,118,992 | 479.2 | 2721 | 4082 | A → A |
| NBIS | 170681 | 89.46 | 15,269,122 | 93.7 | 341 | 512 | B → B |
| LITE | 17398 | 514.63 | 8,953,533 | 54.9 | 34 | 52 | B → B |
| CBRS | 21196 | 94.24 | 1,997,511 | 12.3 | 42 | 63 | B → B |
| TSM | 1109430 | 353.34 | 392,005,992 | 2,404.4 | 2218 | 3328 | A → A |
| NVDA | 652484 | 150.49 | 98,192,320 | 602.3 | 1304 | 1957 | A → A |
| GOOGL | 22466 | 274.96 | 6,177,251 | 37.9 | 44 | 67 | B → B |
| CRWV | 429274 | 44.15 | 18,952,448 | 116.2 | 858 | 1287 | A → A |

bp 的分子是 11-27 市值、分母是 13F（2026-06-30）申报总额，两者日期不同，只作量级参考（同 cc14 §0.1）。

## 6. 期权链质检（11-27，call，K ≥ S，DTE 7 到 110）

| 名字 | 行数 | 到期数 | 当日到期行 | 候选 | bid>0 | 倒挂 | bid>0 而 IV 为 0 | 价差中位（占 mid） | OI 合计 | 标准月度到期数 | 主区合约数 | 主区价差中位 | 主区 OI 中位 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BE | 880 | 7 | 0 | 263 | 192 | 2 | 0 | 15.29% | 137,343 | 3 | 0 | 无 | 无 |
| TEM | 464 | 7 | 0 | 196 | 118 | 0 | 0 | 41.03% | 90,367 | 3 | 0 | 无 | 无 |
| AXTI | 654 | 7 | 0 | 241 | 136 | 0 | 0 | 51.85% | 52,999 | 3 | 0 | 无 | 无 |
| FORM | 108 | 2 | 0 | 49 | 21 | 0 | 0 | 40.00% | 5,376 | 2 | 0 | 无 | 无 |
| WDC | 1112 | 6 | 0 | 344 | 158 | 1 | 0 | 36.25% | 69,171 | 2 | 0 | 无 | 无 |
| ENTG | 199 | 3 | 0 | 55 | 43 | 0 | 0 | 69.57% | 3,099 | 3 | 0 | 无 | 无 |
| MRVL | 947 | 7 | 0 | 260 | 183 | 1 | 0 | 18.18% | 234,034 | 3 | 0 | 无 | 无 |
| MXL | 195 | 2 | 0 | 65 | 23 | 0 | 0 | 30.51% | 17,925 | 2 | 0 | 无 | 无 |
| MU | 3550 | 11 | 0 | 1089 | 837 | 2 | 0 | 39.13% | 517,742 | 3 | 0 | 无 | 无 |
| HBM | 33 | 2 | 0 | 12 | 6 | 0 | 0 | 33.33% | 2,554 | 2 | 0 | 无 | 无 |
| INTC | 860 | 7 | 0 | 334 | 185 | 3 | 0 | 35.10% | 1,116,770 | 3 | 0 | 无 | 无 |
| NBIS | 905 | 7 | 0 | 319 | 233 | 2 | 0 | 19.05% | 247,282 | 3 | 0 | 无 | 无 |
| LITE | 1838 | 7 | 0 | 698 | 369 | 1 | 0 | 29.63% | 46,429 | 3 | 0 | 无 | 无 |
| CBRS | 483 | 6 | 0 | 172 | 118 | 0 | 0 | 30.83% | 66,114 | 2 | 0 | 无 | 无 |
| TSM | 989 | 7 | 0 | 292 | 221 | 1 | 0 | 27.62% | 392,376 | 3 | 0 | 无 | 无 |
| NVDA | 2133 | 11 | 0 | 612 | 540 | 1 | 150 | 6.03% | 2,881,135 | 3 | 0 | 无 | 无 |
| GOOGL | 1374 | 11 | 0 | 451 | 288 | 0 | 0 | 28.57% | 740,412 | 3 | 0 | 无 | 无 |
| CRWV | 936 | 7 | 0 | 340 | 240 | 0 | 0 | 19.55% | 550,500 | 3 | 0 | 无 | 无 |

"当日到期行"是 2026-11-27 当天到期的合约（链里仍有报价），不进入候选。主区 = DTE 25 到 70、delta 0.10 到 0.35 且 bid > 0 的 call。
BE 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.128 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
TEM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.236 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
AXTI 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.750 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
FORM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 1.882 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
WDC 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.088 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
ENTG 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 1.691 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
MRVL 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.415 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
MXL 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 1.896 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
MU 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.864 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
HBM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 1.612 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
INTC 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.049 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
NBIS 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 4.583 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
LITE 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.915 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
CBRS 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.759 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
TSM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 1.896 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
NVDA 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.190 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
GOOGL 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.582 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
CRWV 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 5.436 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。

## 7. 未取回与局限

- 未取回（只登记，不绕过）：15 个页面。`https://investor.wdc.com/rss/events.xml` HTTP 403；`https://investor.wdc.com/rss/news-releases.xml` HTTP 403；`https://investors.tempus.com/rss/events.xml` HTTP 404；`https://investors.tempus.com/rss/news-releases.xml` HTTP 404；`https://investors.formfactor.com/rss/events.xml` HTTP 403；`https://investors.formfactor.com/rss/news-releases.xml` HTTP 403；`https://investors.cerebras.ai/rss/events.xml` HTTP 403；`https://investors.cerebras.ai/rss/news-releases.xml` HTTP 403；`https://www.nasdaq.com/articles/bloom-energy-stock-has-crashed-nearly-60-it-once-decade-opportunity-145-or-should-you-keep` HTTP 403；`https://www.nasdaq.com/articles/stock-market-today-nov-23-coreweave-surges-22-nvidia-reinstates-jensen-huang-ceo` HTTP 403；`https://www.nasdaq.com/articles/coreweave-stock-could-soar-125-according-one-wall-street-analyst-even-after-price-target` HTTP 403；`https://www.nasdaq.com/articles/alphabet-drops-15-year-buy-sell-or-hold-stock` HTTP 403；`https://www.nasdaq.com/articles/micron-mu-suffers-larger-drop-general-market-key-insights` HTTP 403；`https://www.benzinga.com/markets/prediction-markets/26/11/63685667/micron-trendforce-memory-price-outlook?utm_source=yahooFinance&utm_campaign=partner_feed&utm_medium=referral&.tsrc=rss` HTTP 403；`https://www.barchart.com/story/news/9008512/nebius-group-climbed-22-as-tech-stocks-rebounded-dont-get-caught-rushing-in` HTTP 202
- yfinance：yfinance 库默认会话：yfinance 1.x 用 curl_cffi 以 Chrome 浏览器指纹（impersonate='chrome'）访问 Yahoo 非官方接口，本项目没有另设 User-Agent，与 src/cc14/data/fetch_prices.py 的既有用法相同；是否符合数据源规定待法务确认。
- SEC：User-Agent 邮箱只由 `src/cc_overvalued/options/sec_client.py` 从 `config/sec_contact.local` 读取，存档目录在运行时改指到本任务的 `raw/sec/`，输出里不含邮箱。
- SEC 受理时间：submissions JSON 的 acceptanceDateTime 带 Z 后缀，与 EDGAR 头文件的 ACCEPTANCE-DATETIME（美东）相比，差 +5 小时 73 份，不是一致的 UTC，所以窗口一律按头文件划分。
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
