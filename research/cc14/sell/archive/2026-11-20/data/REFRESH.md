# cc14-sell 数据刷新：2026-11-20 收盘

规格：`research/cc14/sell/SPEC.md` §1。生成：`src/cc14/sell/refresh.py build`（2026-11-21T11:29:17+00:00 UTC）。本文全部数字由脚本从下列文件读出。
研究用，不下单；股票价格基准为 2026-11-20 常规交易收盘。期权来源、采集时间及是否提供逐档报时见链质量表与最终行动卡，不以标的收盘时间冒充期权报价时间。

本期使用雅虎财经周末期权快照，缺逐档买卖报价时刻；原来源访问失败已保留。与上期源不同，波动率和价差变动不能全部归因于市场，开盘后须实时复核。

## 0. 摘要

- 价格：30 只（目标 18 只、同业池其余 11 只、SPY）到 2026-11-20，共 72,229 行；末日不是 2026-11-20 的代码：无。
- 期权链现价：18 只链文件的 underlying_price 与 2026-11-20 close_raw 相差不超过 0.005 美元的有 18/18 只。
- 与 `data/cc14/refresh/2026-11-13/prices_daily.csv` 的重叠（到 2026-11-13，72,079 行）：逐格修订 67 格，涉及 30 只；adj_close 整段等比重算的：ADI、AMAT、AVGO、ENTG、GOOGL、HBM、INTC、KLAC、LRCX、MCHP、MRVL、MU、NVDA、NXPI、QCOM、SPY、TSM、TXN、WDC；只在旧文件有的行 0，只在新文件有的行 0。
- 财报：窗口内18 只都没有公布财报；下一次财报日已由公司公告确认的：MRVL、MU；其余 16 只仍为估计（截至 2026-11-20 未见公司公告）。
- 单日 |收益| ≥ 8% 的：BE 2026-11-20 -15.30%；TEM 2026-11-16 -9.55%；TEM 2026-11-20 -9.34%；AXTI 2026-11-16 -8.08%；AXTI 2026-11-20 -12.26%；FORM 2026-11-20 -10.83%；WDC 2026-11-20 -12.02%；ENTG 2026-11-20 -9.85%；MRVL 2026-11-20 -11.69%；MXL 2026-11-20 -13.88%；MU 2026-11-20 -13.89%；HBM 2026-11-16 -8.56%；HBM 2026-11-18 -8.56%；NBIS 2026-11-19 -9.39%；NBIS 2026-11-20 -16.11%；LITE 2026-11-16 -8.48%；LITE 2026-11-20 -13.94%；CBRS 2026-11-18 -9.63%；TSM 2026-11-20 -9.48%；NVDA 2026-11-20 -14.01%；CRWV 2026-11-20 -12.02%。
- 已排定的公司活动（2026-11-20 之后到 2027-01-15，不含财报）：HBM 2026-11-23 管理层出席投资者会议；MXL 2026-11-30 管理层出席投资者会议；MU 2026-12-01 管理层出席投资者会议；MU 2026-12-01 管理层出席投资者会议；NVDA 2026-12-01 管理层出席投资者会议；NVDA 2026-12-01 管理层出席投资者会议；MXL 2026-12-08 管理层出席投资者会议；MXL 2026-12-10 管理层出席投资者会议；MXL 2026-12-16 管理层出席投资者会议；MXL 2027-01-12 管理层出席投资者会议（见 4.8）。

## 1. 文件

| 文件 | 内容 |
|---|---|
| `data/cc14/refresh/2026-11-20/prices_daily.csv` | 日价格，格式同 `data/cc14/prices_daily.csv` |
| `data/cc14/refresh/2026-11-20/dtb3_daily.csv` | ^IRX 贴现率，格式同 `data/aux/dtb3_daily.csv` |
| `data/cc14/refresh/2026-11-20/trading_calendar.csv`、`data/cc14/refresh/2026-11-20/ticker_meta.csv` | 上一期文件复制（日历已覆盖到 2027-12-31） |
| `data/cc14/refresh/2026-11-20/earnings_dates.csv` | 财报日，18 只在 2026-11-13 之后的行按 2026-11-20 时点重定 |
| `data/cc14/refresh/2026-11-20/dividends.csv` | 股息，窗口内除息的按 yfinance 核对 |
| `data/cc14/refresh/2026-11-20/event_calendar.csv` | 18 只的财报、除息、CBRS 解禁、已排定的公司活动（投资者日、投资者会议）与市场日程 |
| `data/cc14/refresh/2026-11-20/positions.csv` | 13F 股数不变，S_asof = 2026-11-20 close_raw |
| `research/cc14/sell/data/changes_since_1113.csv` | 逐名变化 |
| `research/cc14/sell/data/events_since_1113.csv` | 事件与来源摘录 |
| `research/cc14/sell/data/next_earnings.csv` | 下一次财报日与确认状态 |
| `research/cc14/sell/data/chain_qc.csv` | 期权链质检 |
| `research/cc14/sell/data/company_releases.csv`、`research/cc14/sell/data/company_release_sources.csv` | 公司新闻稿（2026-08-15 起，标出窗口内的）与各来源覆盖的时间段 |
| `research/cc14/sell/data/scheduled_company_events.csv` | 已排定的公司活动扫描（2026-07-23 起发布的公司新闻稿与 IR 活动日程，含已过与无日期的） |
| `research/cc14/sell/data/sec_filings_window.csv` | 18 只 11-13 起的 SEC 申报与受理时间（EDGAR 头文件，美东）及窗口归属 |
| `research/cc14/sell/data/cbrs_lockup_schedule.csv` | CBRS 招股书分批解禁表逐行解析 |
| `research/cc14/sell/data/iv30_compare.csv` | 11-13 与 11-20 的 ATM IV30（同一函数 vol.chain_iv30） |
| `research/cc14/sell/data/price_overlap_summary.csv`、`research/cc14/sell/data/price_overlap_diffs.csv` | 与 11-13 价格文件的重叠比较 |
| `data/cc14/refresh/2026-11-20/raw/` | 原始存档：yf、yf_events、sec、web（各自带清单） |
| `research/cc14/sell/data/run_manifest.json` | 运行清单（输入与代码 sha256、参数、时间） |

## 2. 核对

### 2.1 期权链现价与收盘价

| 名字 | 链 underlying_price | 2026-11-20 close_raw | 差（美元） | 核对 | Cboe 最后成交时间 | 报价时间（最晚） |
|---|---|---|---|---|---|---|
| BE | 142.39 | 142.389999 | +0.0000 | 一致 |  |  |
| TEM | 54.04 | 54.040001 | -0.0000 | 一致 |  |  |
| AXTI | 30.57 | 30.57 | +0.0000 | 一致 |  |  |
| FORM | 73.02 | 73.019997 | +0.0000 | 一致 |  |  |
| WDC | 261.11 | 261.109985 | +0.0000 | 一致 |  |  |
| ENTG | 124.53 | 124.529999 | +0.0000 | 一致 |  |  |
| MRVL | 122.28 | 122.279999 | +0.0000 | 一致 |  |  |
| MXL | 41.45 | 41.450001 | -0.0000 | 一致 |  |  |
| MU | 594.51 | 594.51001 | -0.0000 | 一致 |  |  |
| HBM | 16.19 | 16.190001 | -0.0000 | 一致 |  |  |
| INTC | 51.28 | 51.279999 | +0.0000 | 一致 |  |  |
| NBIS | 81.31 | 81.309998 | +0.0000 | 一致 |  |  |
| LITE | 460.54 | 460.540009 | -0.0000 | 一致 |  |  |
| CBRS | 82.67 | 82.669998 | +0.0000 | 一致 |  |  |
| TSM | 318.71 | 318.709991 | +0.0000 | 一致 |  |  |
| NVDA | 125.53 | 125.529999 | +0.0000 | 一致 |  |  |
| GOOGL | 265.29 | 265.290009 | -0.0000 | 一致 |  |  |
| CRWV | 39.51 | 39.509998 | +0.0000 | 一致 |  |  |

### 2.2 与 11-13 价格文件的重叠

逐格修订（不含 adj_close 整段等比重算）：

| 代码 | 字段 | 格数 | 最早 | 最晚 | 最大相对差 |
|---|---|---|---|---|---|
| ADI | open | 1 | 2026-11-13 | 2026-11-13 | 1.86e-03 |
| ADI | volume | 1 | 2026-11-13 | 2026-11-13 | 4.46e-04 |
| AMAT | high | 1 | 2026-11-13 | 2026-11-13 | 3.93e-04 |
| AMAT | open | 1 | 2026-11-13 | 2026-11-13 | 9.96e-04 |
| AMAT | volume | 1 | 2026-11-13 | 2026-11-13 | 2.74e-03 |
| AMD | high | 1 | 2026-11-13 | 2026-11-13 | 2.63e-05 |
| AMD | open | 1 | 2026-11-13 | 2026-11-13 | 2.12e-04 |
| AMD | volume | 1 | 2026-11-13 | 2026-11-13 | 9.65e-03 |
| AVGO | volume | 1 | 2026-11-13 | 2026-11-13 | 4.40e-03 |
| AXTI | high | 1 | 2026-11-13 | 2026-11-13 | 1.13e-04 |
| AXTI | open | 1 | 2026-11-13 | 2026-11-13 | 5.76e-04 |
| AXTI | volume | 1 | 2026-11-13 | 2026-11-13 | 1.04e-02 |
| BE | volume | 1 | 2026-11-13 | 2026-11-13 | 9.88e-03 |
| CBRS | open | 1 | 2026-11-13 | 2026-11-13 | 2.77e-03 |
| CBRS | volume | 1 | 2026-11-13 | 2026-11-13 | 1.65e-02 |
| CRWV | low | 1 | 2026-11-13 | 2026-11-13 | 2.03e-04 |
| CRWV | open | 1 | 2026-11-13 | 2026-11-13 | 8.03e-04 |
| CRWV | volume | 1 | 2026-11-13 | 2026-11-13 | 6.86e-03 |
| ENTG | high | 1 | 2026-11-13 | 2026-11-13 | 3.25e-05 |
| ENTG | low | 1 | 2026-11-13 | 2026-11-13 | 3.54e-05 |
| ENTG | open | 1 | 2026-11-13 | 2026-11-13 | 1.33e-04 |
| ENTG | volume | 1 | 2026-11-13 | 2026-11-13 | 7.24e-05 |
| FORM | volume | 1 | 2026-11-13 | 2026-11-13 | 2.07e-04 |
| GOOGL | high | 1 | 2026-11-13 | 2026-11-13 | 2.98e-07 |
| GOOGL | volume | 1 | 2026-11-13 | 2026-11-13 | 4.84e-03 |
| HBM | volume | 1 | 2026-11-13 | 2026-11-13 | 7.97e-02 |
| INTC | high | 1 | 2026-11-13 | 2026-11-13 | 3.59e-05 |
| INTC | open | 1 | 2026-11-13 | 2026-11-13 | 8.24e-05 |
| INTC | volume | 1 | 2026-11-13 | 2026-11-13 | 1.07e-02 |
| KLAC | high | 1 | 2026-11-13 | 2026-11-13 | 2.56e-04 |
| KLAC | open | 1 | 2026-11-13 | 2026-11-13 | 4.63e-03 |
| KLAC | volume | 1 | 2026-11-13 | 2026-11-13 | 6.82e-03 |
| LITE | high | 1 | 2026-11-13 | 2026-11-13 | 1.96e-07 |
| LITE | volume | 1 | 2026-11-13 | 2026-11-13 | 6.53e-03 |
| LRCX | open | 1 | 2026-11-13 | 2026-11-13 | 1.85e-03 |
| LRCX | volume | 1 | 2026-11-13 | 2026-11-13 | 3.43e-03 |
| MCHP | high | 1 | 2026-11-13 | 2026-11-13 | 8.03e-05 |
| MCHP | open | 1 | 2026-11-13 | 2026-11-13 | 1.29e-03 |
| MCHP | volume | 1 | 2026-11-13 | 2026-11-13 | 3.01e-04 |
| MRVL | open | 1 | 2026-11-13 | 2026-11-13 | 1.85e-03 |
| MRVL | volume | 1 | 2026-11-13 | 2026-11-13 | 1.15e-02 |
| MU | open | 1 | 2026-11-13 | 2026-11-13 | 3.84e-05 |
| MU | volume | 1 | 2026-11-13 | 2026-11-13 | 8.85e-03 |
| MXL | low | 1 | 2026-11-13 | 2026-11-13 | 1.35e-05 |
| MXL | volume | 1 | 2026-11-13 | 2026-11-13 | 3.25e-03 |
| NBIS | open | 1 | 2026-11-13 | 2026-11-13 | 2.43e-04 |
| NBIS | volume | 1 | 2026-11-13 | 2026-11-13 | 1.24e-02 |
| NVDA | open | 1 | 2026-11-13 | 2026-11-13 | 1.18e-04 |
| NVDA | volume | 1 | 2026-11-13 | 2026-11-13 | 9.12e-03 |
| NXPI | high | 1 | 2026-11-13 | 2026-11-13 | 4.68e-04 |
| NXPI | open | 1 | 2026-11-13 | 2026-11-13 | 1.50e-03 |
| NXPI | volume | 1 | 2026-11-13 | 2026-11-13 | 2.67e-03 |
| ON | high | 1 | 2026-11-13 | 2026-11-13 | 6.76e-05 |
| ON | low | 1 | 2026-11-13 | 2026-11-13 | 1.45e-04 |
| ON | volume | 1 | 2026-11-13 | 2026-11-13 | 1.24e-03 |
| QCOM | open | 1 | 2026-11-13 | 2026-11-13 | 2.83e-05 |
| QCOM | volume | 1 | 2026-11-13 | 2026-11-13 | 1.39e-03 |
| SPY | low | 1 | 2026-11-13 | 2026-11-13 | 1.34e-05 |
| SPY | volume | 1 | 2026-11-13 | 2026-11-13 | 3.99e-02 |
| TEM | high | 1 | 2026-11-13 | 2026-11-13 | 1.45e-03 |
| TEM | volume | 1 | 2026-11-13 | 2026-11-13 | 4.14e-03 |
| TSM | high | 1 | 2026-11-13 | 2026-11-13 | 1.23e-05 |
| TSM | volume | 1 | 2026-11-13 | 2026-11-13 | 6.40e-03 |
| TXN | low | 1 | 2026-11-13 | 2026-11-13 | 3.39e-05 |
| TXN | open | 1 | 2026-11-13 | 2026-11-13 | 8.99e-04 |
| TXN | volume | 1 | 2026-11-13 | 2026-11-13 | 1.10e-03 |
| WDC | volume | 1 | 2026-11-13 | 2026-11-13 | 4.97e-03 |

adj_close 整段等比重算（Yahoo 在新除息后重算复权，比例 = 新/旧）：ADI 1164 格（比例 − 1 = +1.0e-07）；AMAT 2733 格（比例 − 1 = -1.5e-03）；AVGO 1086 格（比例 − 1 = +1.0e-07）；ENTG 1242 格（比例 − 1 = -1.0e-07）；GOOGL 787 格（比例 − 1 = -1.0e-07）；HBM 138 格（比例 − 1 = -2.4e-07）；INTC 836 格（比例 − 1 = +1.0e-07）；KLAC 2733 格（比例 − 1 = -1.5e-03）；LRCX 1170 格（比例 − 1 = +1.0e-07）；MCHP 1462 格（比例 − 1 = +1.0e-07）；MRVL 1201 格（比例 − 1 = -1.0e-07）；MU 1089 格（比例 − 1 = +1.0e-07）；NVDA 659 格（比例 − 1 = +1.1e-07）；NXPI 1114 格（比例 − 1 = -1.0e-07）；QCOM 1256 格（比例 − 1 = +1.0e-07）；SPY 1285 格（比例 − 1 = -1.0e-07）；TSM 1218 格（比例 − 1 = +1.1e-07）；TXN 1243 格（比例 − 1 = +1.0e-07）；WDC 728 格（比例 − 1 = +1.0e-07）。这些差在 1e-6 量级以下，不影响收益计算。

### 2.3 日历与利率

- 窗口内交易日：2026-11-16、2026-11-17、2026-11-18、2026-11-19、2026-11-20；价格与日历不一致的代码：无。
- ^IRX：2737 行，末日 2026-11-20，贴现率 4.122%；与 `data/aux/dtb3_daily.csv`（cc14 原文件，到 09-25）重叠 2195 行，差 > 1e-6 的 0 行（最大差 4.96e-09）。

## 3. 逐名变化（11-13 → 11-20）

IV30 为平值隐含波动按总方差插值到 30 天（`vol.chain_iv30`，与 `research/cc14/vol/sigma_current.csv` 同一函数）；剔除财报 IV30 去掉下一次财报的事件方差。11-13 一列由同一函数在上一期的文件与链上重算，与 `research/cc14/sell/archive/2026-11-13/data/iv30_compare.csv` 一致的 16/16 只（上一期发布表，存档于上一期的 archive 目录）。

| 名字 | S 11-13 | S 11-20 | 收益 | IV30 11-13 | IV30 11-20 | 变化（点） | 剔除财报 IV30 | 下一次财报：11-13 记录 → 11-20 | 下一次除息 |
|---|---|---|---|---|---|---|---|---|---|
| BE | 191.99 | 142.39 | -25.83% | 92.67% | 118.36% | +25.69 | 92.67% → 118.36% | 2027-01-21（estimated）→ 2027-01-21（estimated，AMC） | 无 |
| TEM | 71.60 | 54.04 | -24.53% | 83.50% | 96.56% | +13.06 | 83.50% → 96.56% | 2027-02-01（estimated）→ 2027-02-01（estimated，AMC） | 无 |
| AXTI | 41.84 | 30.57 | -26.94% | 109.64% | 135.54% | +25.90 | 109.64% → 135.54% | 2027-01-28（estimated）→ 2027-01-28（estimated，AMC） | 无 |
| FORM | 87.53 | 73.02 | -16.58% | 无 | 97.63% | +nan | 无 → 97.63% | 2027-01-27（estimated）→ 2027-01-27（estimated，AMC） | 无 |
| WDC | 295.65 | 261.11 | -11.68% | 75.40% | 100.43% | +25.03 | 75.40% → 100.43% | 2027-01-29（estimated）→ 2027-01-29（estimated，AMC） | 2026-12-03（estimated） |
| ENTG | 147.41 | 124.53 | -15.52% | 73.66% | 91.78% | +18.12 | 73.66% → 91.78% | 2027-01-28（estimated）→ 2027-01-28（estimated，BMO） | 无 |
| MRVL | 156.76 | 122.28 | -22.00% | 82.20% | 109.07% | +26.87 | 76.39% → 107.58% | 2026-12-01（scheduled）→ 2026-12-01（scheduled，UNK） | 无 |
| MXL | 55.78 | 41.45 | -25.69% | 102.31% | 121.62% | +19.32 | 102.31% → 121.62% | 2027-01-29（estimated）→ 2027-01-29（estimated，AMC） | 无 |
| MU | 778.31 | 594.51 | -23.62% | 68.26% | 96.82% | +28.56 | 68.26% → 96.82% | 2026-12-23（estimated）→ 2026-12-17（scheduled，UNK） | 无 |
| HBM | 21.38 | 16.19 | -24.28% | 无 | 71.13% | +nan | 无 → 71.13% | 2027-02-11（estimated）→ 2027-02-11（estimated，BMO） | 2026-12-10（estimated） |
| INTC | 59.66 | 51.28 | -14.05% | 65.39% | 92.35% | +26.97 | 65.39% → 92.35% | 2027-01-29（estimated）→ 2027-01-29（estimated，AMC） | 无 |
| NBIS | 115.88 | 81.31 | -29.83% | 101.04% | 140.91% | +39.87 | 101.04% → 140.91% | 2027-02-11（estimated）→ 2027-02-11（estimated，BMO） | 无 |
| LITE | 596.62 | 460.54 | -22.81% | 83.29% | 108.37% | +25.08 | 83.29% → 108.37% | 2027-02-02（estimated）→ 2027-02-02（estimated，AMC） | 无 |
| CBRS | 108.72 | 82.67 | -23.96% | 93.59% | 121.46% | +27.87 | 93.59% → 121.46% | 2027-02-11（estimated）→ 2027-02-11（estimated，AMC） | 无 |
| TSM | 398.73 | 318.71 | -20.07% | 41.26% | 65.79% | +24.53 | 41.26% → 65.79% | 2027-01-14（estimated）→ 2027-01-14（estimated，BMO） | 2026-12-10（declared） |
| NVDA | 162.85 | 125.53 | -22.92% | 59.47% | 78.58% | +19.11 | 50.64% → 78.58% | 2026-11-17（scheduled）→ 2027-02-16（estimated，UNK） | 2026-12-02（estimated） |
| GOOGL | 295.77 | 265.29 | -10.31% | 32.89% | 45.66% | +12.77 | 32.89% → 45.66% | 2027-01-27（estimated）→ 2027-01-27（estimated，AMC） | 2026-12-07（estimated） |
| CRWV | 53.13 | 39.51 | -25.64% | 96.90% | 127.25% | +30.35 | 96.90% → 127.25% | 2027-02-09（estimated）→ 2027-02-09（estimated，AMC） | 无 |

同期 SPY 收益 -8.56%。Cboe 自带的 iv30 字段另列在 `iv30_compare.csv`，只作对照。

逐名事件（详见第 4 节）：

- BE：2026-11-13 公司新闻稿；2026-11-13..2026-11-20 累计大幅涨跌；2026-11-18 公司新闻稿；2026-11-20 单日大幅涨跌。
- TEM：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-16 单日大幅涨跌；2026-11-18 8-K；2026-11-19 公司新闻稿；2026-11-20 单日大幅涨跌。
- AXTI：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-16 单日大幅涨跌；2026-11-20 单日大幅涨跌。
- FORM：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-20 单日大幅涨跌。
- WDC：2026-11-16 8-K；2026-11-20 单日大幅涨跌；2026-11-20 收盘后受理的 SEC 申报。
- ENTG：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-20 单日大幅涨跌。
- MRVL：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-16 公司新闻稿；2026-11-20 单日大幅涨跌。
- MXL：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-17 公司新闻稿；2026-11-20 单日大幅涨跌。
- MU：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-19 公司新闻稿；2026-11-19 公告财报日；2026-11-20 单日大幅涨跌。
- HBM：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-16 单日大幅涨跌；2026-11-18 单日大幅涨跌。
- INTC：窗口内没有登记的事件。
- NBIS：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-18 公司新闻稿；2026-11-19 单日大幅涨跌；2026-11-20 单日大幅涨跌；2026-11-20 收盘后受理的 SEC 申报。
- LITE：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-16 公司新闻稿；2026-11-16 单日大幅涨跌；2026-11-20 单日大幅涨跌；2026-11-20 收盘后受理的 SEC 申报。
- CBRS：2026-11-13 16:00 ET..2026-11-20 16:00 ET 内部人 144 与 Form 4；2026-11-13..2026-11-20 累计大幅涨跌；2026-11-18 单日大幅涨跌；2026-11-20 收盘后受理的 SEC 申报。
- TSM：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-17 公司新闻稿；2026-11-20 单日大幅涨跌。
- NVDA：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-16 公司新闻稿；2026-11-17 8-K；2026-11-17 公司新闻稿；2026-11-19 公司新闻稿；2026-11-20 单日大幅涨跌。
- GOOGL：2026-11-20 收盘后受理的 SEC 申报。
- CRWV：2026-11-13..2026-11-20 累计大幅涨跌；2026-11-16 公司新闻稿；2026-11-19 公司新闻稿；2026-11-20 单日大幅涨跌；2026-11-20 收盘后受理的 SEC 申报。

## 4. 事件

### 4.1 窗口内公布的财报

窗口内（11-13 收盘后到 11-20 收盘）18 只都没有公布财报。

### 4.2 下一次财报日（11-20 时点）

确认只认公司公告（通讯社新闻稿原文或公司 IR 页面的存档）；没有公司公告的保留上一期的记录并注明核对过的来源。yfinance 日历只作对照（11-21 取）。

| 名字 | 日期 | 时段 | 已确认 | 状态 | 上一期（11-13） 记录 | 另一估计 | yfinance 对照 |
|---|---|---|---|---|---|---|---|
| BE | 2027-01-21 | AMC | 否 | estimated | 2027-01-21（estimated） |  | 2026-10-23 |
| TEM | 2027-02-01 | AMC | 否 | estimated | 2027-02-01（estimated） |  | 2026-11-02 |
| AXTI | 2027-01-28 | AMC | 否 | estimated | 2027-01-28（estimated） |  | 2026-10-30 |
| FORM | 2027-01-27 | AMC | 否 | estimated | 2027-01-27（estimated） |  | 2026-10-29 |
| WDC | 2027-01-29 | AMC | 否 | estimated | 2027-01-29（estimated） |  | 2027-01-29 |
| ENTG | 2027-01-28 | BMO | 否 | estimated | 2027-01-28（estimated） |  | 2026-10-29 |
| MRVL | 2026-12-01 | UNK | 是 | scheduled | 2026-12-01（scheduled） |  | 2026-12-02 |
| MXL | 2027-01-29 | AMC | 否 | estimated | 2027-01-29（estimated） |  | 2027-01-29 |
| MU | 2026-12-17 | UNK | 是 | scheduled | 2026-12-23（estimated） |  | 2026-12-18 |
| HBM | 2027-02-11 | BMO | 否 | estimated | 2027-02-11（estimated） |  | 2026-11-12 |
| INTC | 2027-01-29 | AMC | 否 | estimated | 2027-01-29（estimated） |  | 2027-01-29 |
| NBIS | 2027-02-11 | BMO | 否 | estimated | 2027-02-11（estimated） |  | 2027-02-11 |
| LITE | 2027-02-02 | AMC | 否 | estimated | 2027-02-02（estimated） |  | 2027-02-02 |
| CBRS | 2027-02-11 | AMC | 否 | estimated | 2027-02-11（estimated） |  | 2026-11-13 |
| TSM | 2027-01-14 | BMO | 否 | estimated | 2027-01-14（estimated） |  | 2027-01-14 |
| NVDA | 2027-02-16 | UNK | 否 | estimated | 2026-11-17（scheduled） |  | 2026-11-18 |
| GOOGL | 2027-01-27 | AMC | 否 | estimated | 2027-01-27（estimated） |  | 2026-10-29 |
| CRWV | 2027-02-09 | AMC | 否 | estimated | 2027-02-09（estimated） |  | 2026-11-11 |

公司公告原文：
- MRVL（BUSINESS WIRE，电头 2026-11-06，发布 2026-11-06 09:05 ET，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MRVL_investor-marvell-com-news-events-press-releases-detail-1041-marvell-technology-inc-announces-conference-call-to-review-t.html`）："will conduct a conference call following the release of its third quarter of fiscal year 2027 financial results on Tuesday, December 1, 2026, at 1:30 p.m. Pacific Time. Conference Call Interested parties may join the live conference call without operator assistance at Call me™ (link will be active a"；yfinance 日历为 2026-12-02，比公告晚 1 天。
- MU（GLOBE NEWSWIRE，电头 2026-11-19，发布 2026-11-19 16:01 ET，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MU_investors-micron-com-news-press-release-2026-Micron-Technology-to-Report-Fiscal-First-Quarter-Results-on-December-17-202.html`）："will hold its fiscal first quarter earnings conference call on Thursday, Dec. 17, 2026, at 2:30 p.m. Mountain time. The call will be webcast live at http://investors.micron.com/ . Webcast replays of presentations can be accessed from Micron’s Inv"；yfinance 日历为 2026-12-18，比公告晚 1 天。

上一季的财报日公告提前几天（公司 IR 新闻稿列表里标题为财报日公告、其后 120 天内有已公布财报的最近一条；`next_earnings.csv` 的 prev_announce_*、prev_lead_days、implied_announce_date）。按同样的提前天数推下一次公告日，用来判断"截至 11-20 未见公告"是否合乎该公司自己的惯例：

| 名字 | 上一季公告日 | 上一季公布日 | 提前（天） | 下一次财报日 | 按此推算的公告日 | 11-20 前应已公告 |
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

"上一季"指 `earnings_dates.csv` 中 11-20 及之前最近一次已公布的财报；只接受对应这一次公布的公告，对应更早季度的不采用（记为未找到）。

IR 新闻稿列表不含上一季财报日公告的：TEM（最近一次公布 2026-11-02；未找到：IR 列表中没有对应最近一次公布的财报日公告）；FORM（最近一次公布 2026-10-28；未找到：IR 列表中没有对应最近一次公布的财报日公告）；WDC（最近一次公布 2026-10-22；未找到：IR 列表中没有对应最近一次公布的财报日公告）；MRVL（最近一次公布 2026-08-27；未找到：IR 列表中没有对应最近一次公布的财报日公告）；CBRS（最近一次公布 2026-11-12；未找到：IR 列表中没有对应最近一次公布的财报日公告）；TSM（最近一次公布 2026-10-15；未找到：IR 列表中没有对应最近一次公布的财报日公告）（列表条数有限，或公司不单独发公告；TSM 用 IR 财务日历）。"是，但未见公告"的：无。

### 4.3 CBRS 解禁与内部人申报

招股书（424B4，`data/cc14/raw/web/sec/CBRS_424B4_2026-05-14_cerebras-424b4.htm`，sha256 78f717d0ed48…）的"Earliest Date Available for Sale in the Public Market"表共 11 行，逐行解析如下（IPO 价 185.00 美元；股数为"至多约"，实际可售与实际卖出都可能更少）：

| 行 | 日期（6:00 a.m. ET） | 至多（百万股） | 累计（百万股） | 日期依据 | 条件 | 11-20 时点 |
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

11-13 之后的各行（含原文）：
- 2026-11-13 16:00 ET..2026-11-20 16:00 ET：窗口内（按 EDGAR 受理时间）Form 144 3 份（拟售合计 0 股、市值 0 美元），Form 4 0 份；11-20 收盘后受理的另列 4 份。Form 144 明细：（）0 股、0 美元、拟售约 、受理 2026-11-18 20:15 ET；（）0 股、0 美元、拟售约 、受理 2026-11-18 20:16 ET；（）0 股、0 美元、拟售约 、受理 2026-11-18 20:20 ET。窗口按 EDGAR 头文件的受理时间（美东）划分，11-13 收盘后受理的申报 filingDate 仍为 11-13，所以不按 filingDate 划分。来源：SEC 申报列表（`data/cc14/refresh/2026-11-20/raw/sec/submissions/CBRS_CIK0002021728.json`）、各份头文件（`data/cc14/refresh/2026-11-20/raw/sec/filings/CBRS_*_index-headers.html`）与 144 原始 XML（`data/cc14/refresh/2026-11-20/raw/sec/filings/CBRS_*_primary_doc.xml`）。
- 窗口内 Form 4：无。
- 2026-11-20 收盘后受理、不计入窗口：4 0001628280-26-075345（受理 2026-11-20 18:59 ET）；4 0001628280-26-075344（受理 2026-11-20 18:59 ET）；4 0001628280-26-075343（受理 2026-11-20 18:58 ET）；4 0001628280-26-075342（受理 2026-11-20 18:58 ET）。
- 11-20 收盘 82.67，11-13 以来 -23.96%。涨跌原因见 4.4。

### 4.4 大幅涨跌与原因

列出窗口内单日 |收益| ≥ 8% 的、以及累计 |收益| ≥ 15% 的。原因只写来源原文支持的事实，查不到的写"未找到"。新闻来源是公开页面，存档在 `raw/web/articles/`。

- **BE 2026-11-20** -15.30%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **BE 2026-11-13..2026-11-20** -25.83%：窗口内绝对值最大的单日涨跌在 2026-11-20（-15.30%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **TEM 2026-11-16** -9.55%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **TEM 2026-11-20** -9.34%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **TEM 2026-11-13..2026-11-20** -24.53%：窗口内绝对值最大的单日涨跌在 2026-11-16（-9.55%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-11-16** -8.08%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-11-20** -12.26%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **AXTI 2026-11-13..2026-11-20** -26.94%：窗口内绝对值最大的单日涨跌在 2026-11-20（-12.26%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **FORM 2026-11-20** -10.83%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **FORM 2026-11-13..2026-11-20** -16.58%：窗口内绝对值最大的单日涨跌在 2026-11-20（-10.83%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **WDC 2026-11-20** -12.02%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **ENTG 2026-11-20** -9.85%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **ENTG 2026-11-13..2026-11-20** -15.52%：窗口内绝对值最大的单日涨跌在 2026-11-20（-9.85%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MRVL 2026-11-20** -11.69%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MRVL 2026-11-13..2026-11-20** -22.00%：窗口内绝对值最大的单日涨跌在 2026-11-20（-11.69%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MXL 2026-11-20** -13.88%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MXL 2026-11-13..2026-11-20** -25.69%：窗口内绝对值最大的单日涨跌在 2026-11-20（-13.88%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MU 2026-11-20** -13.89%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **MU 2026-11-13..2026-11-20** -23.62%：窗口内绝对值最大的单日涨跌在 2026-11-20（-13.89%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **HBM 2026-11-16** -8.56%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **HBM 2026-11-18** -8.56%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **HBM 2026-11-13..2026-11-20** -24.28%：窗口内绝对值最大的单日涨跌在 2026-11-18（-8.56%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NBIS 2026-11-19** -9.39%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NBIS 2026-11-20** -16.11%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NBIS 2026-11-13..2026-11-20** -29.83%：窗口内绝对值最大的单日涨跌在 2026-11-20（-16.11%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-11-16** -8.48%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-11-20** -13.94%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **LITE 2026-11-13..2026-11-20** -22.81%：窗口内绝对值最大的单日涨跌在 2026-11-20（-13.94%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CBRS 2026-11-18** -9.63%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CBRS 2026-11-13..2026-11-20** -23.96%：窗口内绝对值最大的单日涨跌在 2026-11-18（-9.63%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **TSM 2026-11-20** -9.48%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **TSM 2026-11-13..2026-11-20** -20.07%：窗口内绝对值最大的单日涨跌在 2026-11-20（-9.48%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NVDA 2026-11-20** -14.01%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **NVDA 2026-11-13..2026-11-20** -22.92%：窗口内绝对值最大的单日涨跌在 2026-11-20（-14.01%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CRWV 2026-11-20** -12.02%：未找到当日的直接原因（只查了新闻索引与公司新闻稿）。
- **CRWV 2026-11-13..2026-11-20** -25.64%：窗口内绝对值最大的单日涨跌在 2026-11-20（-12.02%）；未找到当日的直接原因（只查了新闻索引与公司新闻稿）。

### 4.5 窗口内的其他 SEC 申报（8-K、6-K、S-4/A 等）

窗口为 2026-11-13 16:00 ET 之后到 2026-11-20 16:00 ET，按 EDGAR 头文件的受理时间。

- TEM 2026-11-18 8-K 事项 1.01,9.01（0001193125-26-466240）："Item 1.01 Entry into a Material Definitive Agreement. On November 16, 2026, Tempus AI, Inc. (the “Company”) and AstraZeneca AB (“AstraZeneca”) entered into a Fifth Amendment (the “Amendment”) to the Master Services Agreement, dated November 17, 2021, between the Company and AstraZeneca (as previously amended, the “MSA”)."（`data/cc14/refresh/2026-11-20/raw/sec/filings/TEM_000119312526466240_d138111d8k.htm`）
- WDC 2026-11-16 8-K 事项 1.01,9.01（0001193125-26-463554）："Item 1.01 Entry into a Material Definitive Agreement. On November 13, 2026, Western Digital Corporation, a Delaware corporation (“Western Digital”), entered into a credit agreement (“Credit Agreement”) among Western Digital, Bank of America, N.A., as administrative agent (the “Agent”), and the lenders party thereto."（`data/cc14/refresh/2026-11-20/raw/sec/filings/WDC_000119312526463554_d162653d8k.htm`）
- NVDA 2026-11-17 8-K 事项 2.02,9.01（0001045810-26-000088）："Item 2.02 Results of Operations and Financial Condition. On November 17, 2026, NVIDIA Corporation, or the Company, issued a press release announcing its results for the quarter ended October 25, 2026."（`data/cc14/refresh/2026-11-20/raw/sec/filings/NVDA_000104581026000088_nvda-20261117.htm`）

18 只的 Form 144 与 Form 4 份数（窗口内；另列 11-20 收盘后受理的）：

| 名字 | 144（窗口内） | Form 4（窗口内） | 144（收盘后） | Form 4（收盘后） |
|---|---|---|---|---|
| BE | 3 | 3 | 0 | 0 |
| TEM | 6 | 5 | 0 | 0 |
| AXTI | 0 | 1 | 0 | 0 |
| WDC | 1 | 1 | 0 | 0 |
| MRVL | 1 | 5 | 0 | 0 |
| HBM | 1 | 0 | 0 | 0 |
| NBIS | 1 | 2 | 0 | 1 |
| LITE | 7 | 4 | 1 | 8 |
| CBRS | 3 | 0 | 0 | 4 |
| TSM | 0 | 2 | 0 | 0 |
| NVDA | 1 | 0 | 0 | 0 |
| GOOGL | 0 | 2 | 0 | 0 |
| CRWV | 0 | 1 | 7 | 0 |

2026-11-20 收盘后受理、不计入窗口的申报：
- WDC 8-K（0001628280-26-075289）受理 2026-11-20 16:21 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/WDC_000162828026075289_index-headers.html`）
- NBIS 4（0001513845-26-000156）受理 2026-11-20 16:42 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/NBIS_000151384526000156_index-headers.html`）
- LITE 144（0001950047-26-011395）受理 2026-11-20 16:35 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000195004726011395_index-headers.html`）
- LITE 4（0001711035-26-000003）受理 2026-11-20 19:10 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000171103526000003_index-headers.html`）
- LITE 4（0001866503-26-000007）受理 2026-11-20 19:11 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000186650326000007_index-headers.html`）
- LITE 4（0001232019-26-000006）受理 2026-11-20 19:13 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000123201926000006_index-headers.html`）
- LITE 4（0001648231-26-000005）受理 2026-11-20 19:14 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000164823126000005_index-headers.html`）
- LITE 4（0001688179-26-000001）受理 2026-11-20 19:15 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000168817926000001_index-headers.html`）
- LITE 4（0001714910-26-000004）受理 2026-11-20 19:16 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000171491026000004_index-headers.html`）
- LITE 4（0001607990-26-000002）受理 2026-11-20 19:17 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000160799026000002_index-headers.html`）
- LITE 4（0001489550-26-000017）受理 2026-11-20 19:20 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/LITE_000148955026000017_index-headers.html`）
- CBRS 4（0001628280-26-075342）受理 2026-11-20 18:58 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CBRS_000162828026075342_index-headers.html`）
- CBRS 4（0001628280-26-075343）受理 2026-11-20 18:58 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CBRS_000162828026075343_index-headers.html`）
- CBRS 4（0001628280-26-075344）受理 2026-11-20 18:59 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CBRS_000162828026075344_index-headers.html`）
- CBRS 4（0001628280-26-075345）受理 2026-11-20 18:59 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CBRS_000162828026075345_index-headers.html`）
- GOOGL 8-A12B（0001193125-26-470391）受理 2026-11-20 16:42 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/GOOGL_000119312526470391_index-headers.html`）
- CRWV 144（0001950047-26-011397）受理 2026-11-20 16:36 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CRWV_000195004726011397_index-headers.html`）
- CRWV 144（0001950047-26-011401）受理 2026-11-20 16:36 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CRWV_000195004726011401_index-headers.html`）
- CRWV 144（0001950047-26-011402）受理 2026-11-20 16:37 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CRWV_000195004726011402_index-headers.html`）
- CRWV 144（0001950047-26-011403）受理 2026-11-20 16:38 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CRWV_000195004726011403_index-headers.html`）
- CRWV 144（0001950047-26-011410）受理 2026-11-20 17:14 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CRWV_000195004726011410_index-headers.html`）
- CRWV 144（0001950047-26-011417）受理 2026-11-20 18:09 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CRWV_000195004726011417_index-headers.html`）
- CRWV 144（0001950047-26-011418）受理 2026-11-20 18:16 ET，晚于 2026-11-20 收盘，不计入窗口（`data/cc14/refresh/2026-11-20/raw/sec/filings/CRWV_000195004726011418_index-headers.html`）

### 4.6 股息记录的变化

- AMAT：新增 paid，原除息日 无，新除息日 2026-11-19，金额 0.53。
- KLAC：新增 paid，原除息日 无，新除息日 2026-11-16，金额 0.23。

### 4.7 窗口内的公司新闻稿

来源：公司 IR 的新闻稿列表（`raw/web/ir/ir_<代码>_news.*`，NBIS 为 newsroom 页，只有日期），以及 Yahoo、Nasdaq 新闻索引里以电头开头、电头后紧接本公司名称或代码的条目；两者按标题合并。窗口同 4.5（2026-11-13 16:00 ET 之后到 2026-11-20 16:00 ET；只有日期的按 11-14 到 11-20）。全表（含窗口外与第三方电头条目）在 `company_releases.csv`。

- BE（IR 列表覆盖窗口起点）：2026-11-13 18:38 ET "Bloom Energy Supports Louisiana Disaster Relief Ahead of Texas-LSU Matchup"；2026-11-18 18:13 ET "TIME Names Bloom Energy Among America’s Top Manufacturers of 2027"。
- TEM（没有 IR 列表；新闻索引覆盖窗口起点）：2026-11-19 07:30 ET "Tempus to Present 16 Abstracts at the 2026 San Antonio Breast Cancer Symposium"。
- AXTI（IR 列表覆盖窗口起点）：无。
- FORM（没有 IR 列表；新闻索引覆盖窗口起点）：无。
- WDC（没有 IR 列表；新闻索引最早一条 2026-11-17 01:28 ET，此前的窗口段可能有遗漏）：无。
- ENTG（IR 列表覆盖窗口起点）：无。
- MRVL（IR 列表覆盖窗口起点）：2026-11-16 09:00 ET "Marvell and Penguin Solutions Collaborate to Address Data Center AI Memory and Accelerate Inference at Scale"。
- MXL（IR 列表覆盖窗口起点）：2026-11-17 16:35 ET "MaxLinear, Inc. Announces Upcoming Financial Conference Participation"。
- MU（IR 列表覆盖窗口起点）：2026-11-19 16:01 ET "Micron Technology to Report Fiscal First Quarter Results on December 17, 2026"（财报日公告）。
- HBM（IR 列表覆盖窗口起点）：无。
- INTC（IR 列表覆盖窗口起点）：无。
- NBIS（IR 列表覆盖窗口起点）：2026-11-18 "Nebius celebrates startups from model-builders to meal-assembly robots at 2026 Physical AI Awards"。
- LITE（IR 列表覆盖窗口起点）：2026-11-16 00:00 ET "Lumentum named to Forbes America’s Best Companies 2027 and America’s Most Innovative Large Companies 2026"。
- CBRS（没有 IR 列表；新闻索引覆盖窗口起点）：无。
- TSM（IR 列表覆盖窗口起点）：2026-11-17 "TSMC 2026 Supply Chain Management Forum Presents Awards to Outstanding Suppliers"。
- NVDA（IR 列表覆盖窗口起点）：2026-11-16 11:00 ET "NVIDIA Expands Vera CPU Platform to Accelerate Scientific Discovery"；2026-11-16 11:00 ET "NVIDIA Announces Collaboration With IBM and Fermi National Accelerator Laboratory to Launch Quantum-Classical Codesign Platform, Plus Error-Correction Breakthrough to Advance Practical Quantum Computing"；2026-11-16 11:00 ET "NVIDIA Introduces Nemotron for Science to Accelerate Discoveries With Agents"；2026-11-17 05:00 ET "NVIDIA Board of Directors Establishes National Security and Export Control Oversight Committee"；2026-11-17 16:20 ET "NVIDIA Announces Financial Results for Third Quarter Fiscal 2027"；2026-11-17 17:18 ET "NVIDIA Expands Commitments With Supply Chain Partners to Support AI Infrastructure Buildout"；2026-11-19 17:00 ET "NVIDIA Announces Upcoming Event for Financial Community"。
- GOOGL（IR 列表覆盖窗口起点）：无。
- CRWV（IR 列表覆盖窗口起点）：2026-11-16 12:00 ET "CoreWeave Becomes First Cloud Provider to Deliver Multi-Rack NVIDIA Vera Rubin Results in MLPerf® Training v6.1"；2026-11-19 08:00 ET "Humatica Study Finds Two in Three Enterprises Now Depend on AI, But Operating Models Are Still Catching up"。
- 第三方电头条目（不计入）：HBM 2026-11-16 "Skeena Gold & Silver Reports Q3 2026 Financial Results; Announces Management Appointment"；TEM 2026-11-18 "AI in Clinical Trials - Global Strategic Business Report 2026: Secure Share of a US$4.1 Billion Market by 2032 with IQVIA, Microsoft, Tempus AI, and Saama"；TEM 2026-11-20 "NGS Reference Materials Market Insights and Competitive Landscape - Forecast to 2036 | Total Revenue to Reach $904.1 Million as Liquid Biopsy and IVD-Grade Standards Drive 10.7% CAGR"。

### 4.8 已排定的公司活动（投资者日、投资者会议；不含财报）

来源只认公司自己的存档：IR 新闻稿列表（2026-07-23 之后发布的，不受 4.7 的 2026-08-15 起点限制），标题含"Investor / Analyst / Capital Markets / Strategy / Innovation / Technology Day"的记为公司主办的投资者日（investor_day），标题为出席会议、出席投资者活动的记为管理层出席投资者会议（investor_conference）；活动日取标题、RSS 摘要或正文页（`raw/web/ir/release_*.html`，只取电头到"About 本公司"之间）里晚于发布日的日期。另查 IR 活动日程（`ir_<代码>_events*`）里晚于 2026-11-20 的非财报活动。期限：2026-11-20 之后到 2027-01-15。
共扫描到 32 行：在期内 10，已过 21，晚于期限 0，存档无日期 1；全表在 `scheduled_company_events.csv`。在期内的各行已写入 `event_calendar.csv`（type = investor_day 或 investor_conference，confirmed = True），供期权任务按到期日检查是否跨过。

| 名字 | 日期 | 类型 | 公告日 | 2026-11-20 链中早于该日的到期 | 当天或之后第一个到期 |
|---|---|---|---|---|---|
| HBM | 2026-11-23 | 管理层出席投资者会议 |  | 无 | 2026-12-18 |
| MXL | 2026-11-30 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| MU | 2026-12-01 | 管理层出席投资者会议 | 2026-11-12 | 2026-11-23;2026-11-25;2026-11-27;2026-11-30 | 2026-12-02 |
| MU | 2026-12-01 | 管理层出席投资者会议 |  | 2026-11-23;2026-11-25;2026-11-27;2026-11-30 | 2026-12-02 |
| NVDA | 2026-12-01 | 管理层出席投资者会议 | 2026-11-19 | 2026-11-23;2026-11-25;2026-11-27;2026-11-30 | 2026-12-02 |
| NVDA | 2026-12-01 | 管理层出席投资者会议 |  | 2026-11-23;2026-11-25;2026-11-27;2026-11-30 | 2026-12-02 |
| MXL | 2026-12-08 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| MXL | 2026-12-10 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| MXL | 2026-12-16 | 管理层出席投资者会议 | 2026-11-17 | 无 | 2026-12-18 |
| MXL | 2027-01-12 | 管理层出席投资者会议 | 2026-11-17 | 2026-12-18 | 2027-01-15 |

原文：
- HBM 2026-11-23（公司 IR 活动日程，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/ir_HBM_events_upcoming.json`，sha256 d5d08877894a…）："{"Title": "NBC CM Annual London CEO Mining Conference 2026", "StartDate": "11/23/2026 09:00:00"}"
- MXL 2026-11-30（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 2a107ecd14dc…）："cy (RF), analog, digital and mixed-signal integrated circuits, today announced that it will participate in the upcoming financial conferences: UBS Global Technology and AI Conference in Scottsdale on Nov. 30 th . MaxLinear’s presentation is scheduled for 4:55 p.m. MT"
- MU 2026-12-01（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MU_investors-micron-com-news-press-release-2026-Micron-Announces-Participation-in-Investor-Events-default-aspx.html`，sha256 45f2d812b64f…）："ing investor events: TomorrowX Summit in Austin, Texas, on Wednesday, November 18, at 10:50 a.m. Mountain Time. 30th Annual UBS Global Technology and AI Conference in Scottsdale, Arizona, on Tuesday, December 1, at 8:15 a.m. Mountain Time. Live webcasts and subsequent r"
- MU 2026-12-01（公司 IR 活动日程，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/ir_MU_events_upcoming.json`，sha256 0a596c68322a…）："{"Title": "30th Annual UBS Global Technology and AI Conference", "StartDate": "12/01/2026 10:15:00"}"
- NVDA 2026-12-01（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_NVDA_investor-nvidia-com-news-press-release-details-2026-NVIDIA-Announces-Upcoming-Event-for-Financial-Community-5d06fa639-de.html`，sha256 7e787968c544…）："new window) SANTA CLARA, Calif., Nov. 19, 2026 (GLOBE NEWSWIRE) -- NVIDIA will present at the following event for the financial community: 30th Annual UBS Global Technology and AI Conference Tuesday, Dec. 1, 6:35 a.m. PT Interested parties can listen to the live aud"
- NVDA 2026-12-01（公司 IR 活动日程，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/ir_NVDA_events_upcoming.json`，sha256 5389678373c6…）："{"Title": "UBS Global Technology and AI Conference", "StartDate": "12/01/2026 07:35:00"}"
- MXL 2026-12-08（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 2a107ecd14dc…）：" . MaxLinear’s presentation is scheduled for 4:55 p.m. MT. A webcast of the session will be available at https://investors.maxlinear.com . Wells Fargo 9 th Annual TMT Summit in Rancho Palos Verdes on Dec. 8th. MaxLinear’s presentation is scheduled for 3:00 p.m. PT. A "
- MXL 2026-12-10（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 2a107ecd14dc…）："ar’s presentation is scheduled for 3:00 p.m. PT. A webcast of the session will be available at https://investors.maxlinear.com . Barclays 24 th Annual Global Technology Conference in San Francisco on Dec. 10 th . MaxLinear’s presentation is scheduled for 8:45 a.m. PT"
- MXL 2026-12-16（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 2a107ecd14dc…）："sco on Dec. 10 th . MaxLinear’s presentation is scheduled for 8:45 a.m. PT. A webcast of the session will be available at https://investors.maxlinear.com . Northland Virtual Growth Conference 2026 on Dec. 16 th . Needham 29 th Annual Growth Conference in New York on "
- MXL 2027-01-12（公司 IR 新闻稿正文，存档 `data/cc14/refresh/2026-11-20/raw/web/ir/release_MXL_investors-maxlinear-com-news-detail-631-maxlinear-inc-announces-upcoming-financial-conference-participation.html`，sha256 2a107ecd14dc…）："a.m. PT. A webcast of the session will be available at https://investors.maxlinear.com . Northland Virtual Growth Conference 2026 on Dec. 16 th . Needham 29 th Annual Growth Conference in New York on Jan. 12, 2027. Presentation details will be available on the investor rel"

标题像活动公告、但存档里找不到活动日的：
- ENTG 2026-11-09 "Entegris Details Growth Strategy and Long-Term Financial Model at 2026 Capital Markets Day"（`data/cc14/refresh/2026-11-20/raw/web/ir/release_ENTG_investor-entegris-com-news-news-details-2026-Entegris-Details-Growth-Strategy-and-Long-Term-Financial-Model-at-2026-Capi.html`）

各名字的来源覆盖：
- BE：IR 新闻稿列表最早一条 2026-04-28，覆盖扫描起点；IR 活动日程：`ir_BE_events_upcoming.json` 共 0 条，晚于 2026-11-20 的非财报活动 0 条。
- TEM：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- AXTI：IR 新闻稿列表最早一条 2025-12-30，覆盖扫描起点；IR 活动日程：无。
- FORM：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- WDC：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- ENTG：IR 新闻稿列表最早一条 2026-01-20，覆盖扫描起点；IR 活动日程：无。
- MRVL：IR 新闻稿列表最早一条 2026-09-25，晚于扫描起点 2026-07-23，此前公告的活动可能遗漏；IR 活动日程：无。
- MXL：IR 新闻稿列表最早一条 2026-05-19，覆盖扫描起点；IR 活动日程：无。
- MU：IR 新闻稿列表最早一条 2026-07-01，覆盖扫描起点；IR 活动日程：`ir_MU_events_upcoming.json` 共 1 条（最晚 2026-12-01），晚于 2026-11-20 的非财报活动 1 条。
- HBM：IR 新闻稿列表最早一条 2026-05-01，覆盖扫描起点；IR 活动日程：`ir_HBM_events_upcoming.json` 共 1 条（最晚 2026-11-23），晚于 2026-11-20 的非财报活动 1 条。
- INTC：IR 新闻稿列表最早一条 2026-07-23，晚于扫描起点 2026-07-23，此前公告的活动可能遗漏；IR 活动日程：无。
- NBIS：IR 新闻稿列表最早一条 2026-08-24，晚于扫描起点 2026-07-23，此前公告的活动可能遗漏；IR 活动日程：无。
- LITE：IR 新闻稿列表最早一条 2026-03-26，覆盖扫描起点；IR 活动日程：`ir_LITE_events_upcoming.json` 共 0 条，晚于 2026-11-20 的非财报活动 0 条。
- CBRS：没有可解析的 IR 新闻稿列表，公司活动可能遗漏；IR 活动日程：无。
- TSM：IR 新闻稿列表最早一条 2026-08-10，晚于扫描起点 2026-07-23，此前公告的活动可能遗漏；IR 活动日程：无。
- NVDA：IR 新闻稿列表最早一条 2026-10-21，晚于扫描起点 2026-07-23，此前公告的活动可能遗漏；IR 活动日程：`ir_NVDA_events_upcoming.json` 共 1 条（最晚 2026-12-01），晚于 2026-11-20 的非财报活动 1 条。
- GOOGL：IR 新闻稿列表最早一条 2026-03-11，覆盖扫描起点；IR 活动日程：`ir_GOOGL_events_upcoming.json` 共 0 条，晚于 2026-11-20 的非财报活动 0 条。
- CRWV：IR 新闻稿列表最早一条 2026-06-24，覆盖扫描起点；IR 活动日程：`ir_CRWV_events_upcoming.json` 共 0 条，晚于 2026-11-20 的非财报活动 0 条。

对照：Yahoo、Nasdaq 新闻索引（`raw/web/feeds/`）里标题或摘要提到投资者日、分析师日的条目 1 条：ENTG 2026-11-10 "Entegris Sets Long-Term Growth Targets; Announces $500 Mln Share Buyback Program; Lifts Dividend"（feeds/nasdaq_ENTG.xml）。新闻索引只作对照，不作确认来源。

## 5. 持仓（13F 股数，S = 11-20 close_raw）

| 名字 | 13F 股数 | S | 市值（美元） | 占 13F 总额（bp） | 20% 张数 | 30% 张数 | 分层 11-13 → 11-20 |
|---|---|---|---|---|---|---|---|
| BE | 2800 | 142.39 | 398,692 | 2.4 | 5 | 8 | C → C |
| TEM | 26781 | 54.04 | 1,447,245 | 8.9 | 53 | 80 | B → C |
| AXTI | 7364 | 30.57 | 225,117 | 1.4 | 14 | 22 | C → C |
| FORM | 3805 | 73.02 | 277,841 | 1.7 | 7 | 11 | C → C |
| WDC | 8303 | 261.11 | 2,167,996 | 13.3 | 16 | 24 | B → B |
| ENTG | 5548 | 124.53 | 690,892 | 4.2 | 11 | 16 | C → C |
| MRVL | 44521 | 122.28 | 5,444,028 | 33.4 | 89 | 133 | B → B |
| MXL | 0 | 41.45 | 0 | 0.0 | 0 | 0 | none → none |
| MU | 42749 | 594.51 | 25,414,708 | 155.9 | 85 | 128 | A → A |
| HBM | 131167 | 16.19 | 2,123,594 | 13.0 | 262 | 393 | B → B |
| INTC | 1360958 | 51.28 | 69,789,925 | 428.1 | 2721 | 4082 | A → A |
| NBIS | 170681 | 81.31 | 13,878,072 | 85.1 | 341 | 512 | A → B |
| LITE | 17398 | 460.54 | 8,012,475 | 49.1 | 34 | 52 | B → B |
| CBRS | 21196 | 82.67 | 1,752,273 | 10.7 | 42 | 63 | B → B |
| TSM | 1109430 | 318.71 | 353,586,425 | 2,168.8 | 2218 | 3328 | A → A |
| NVDA | 652484 | 125.53 | 81,906,316 | 502.4 | 1304 | 1957 | A → A |
| GOOGL | 22466 | 265.29 | 5,960,005 | 36.6 | 44 | 67 | B → B |
| CRWV | 429274 | 39.51 | 16,960,615 | 104.0 | 858 | 1287 | A → A |

bp 的分子是 11-20 市值、分母是 13F（2026-06-30）申报总额，两者日期不同，只作量级参考（同 cc14 §0.1）。

## 6. 期权链质检（11-20，call，K ≥ S，DTE 7 到 110）

| 名字 | 行数 | 到期数 | 当日到期行 | 候选 | bid>0 | 倒挂 | bid>0 而 IV 为 0 | 价差中位（占 mid） | OI 合计 | 标准月度到期数 | 主区合约数 | 主区价差中位 | 主区 OI 中位 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BE | 992 | 8 | 0 | 366 | 280 | 0 | 0 | 30.34% | 237,562 | 3 | 0 | 无 | 无 |
| TEM | 500 | 8 | 0 | 228 | 147 | 0 | 0 | 95.10% | 149,657 | 3 | 0 | 无 | 无 |
| AXTI | 735 | 8 | 0 | 330 | 148 | 0 | 0 | 68.22% | 91,762 | 3 | 0 | 无 | 无 |
| FORM | 108 | 2 | 0 | 49 | 22 | 0 | 0 | 53.94% | 13,784 | 2 | 0 | 无 | 无 |
| WDC | 1215 | 7 | 0 | 451 | 203 | 0 | 0 | 82.41% | 117,756 | 2 | 0 | 无 | 无 |
| ENTG | 197 | 3 | 0 | 64 | 50 | 0 | 0 | 84.00% | 5,827 | 3 | 0 | 无 | 无 |
| MRVL | 1050 | 8 | 0 | 382 | 273 | 0 | 0 | 27.69% | 363,721 | 3 | 0 | 无 | 无 |
| MXL | 185 | 2 | 0 | 68 | 27 | 0 | 0 | 26.67% | 23,604 | 2 | 0 | 无 | 无 |
| MU | 4352 | 12 | 0 | 1534 | 1240 | 3 | 0 | 60.48% | 791,993 | 3 | 0 | 无 | 无 |
| HBM | 33 | 2 | 0 | 14 | 5 | 0 | 0 | 50.00% | 9,405 | 2 | 0 | 无 | 无 |
| INTC | 1021 | 8 | 0 | 442 | 229 | 1 | 0 | 25.21% | 1,623,682 | 3 | 0 | 无 | 无 |
| NBIS | 1048 | 8 | 0 | 426 | 297 | 0 | 0 | 45.16% | 443,900 | 3 | 0 | 无 | 无 |
| LITE | 2106 | 8 | 0 | 950 | 420 | 0 | 0 | 72.54% | 76,872 | 3 | 0 | 无 | 无 |
| CBRS | 574 | 7 | 0 | 242 | 158 | 0 | 0 | 66.67% | 89,201 | 2 | 0 | 无 | 无 |
| TSM | 1078 | 8 | 0 | 410 | 286 | 0 | 0 | 32.99% | 517,918 | 3 | 0 | 无 | 无 |
| NVDA | 2349 | 12 | 0 | 787 | 634 | 2 | 152 | 16.53% | 5,039,816 | 3 | 0 | 无 | 无 |
| GOOGL | 1582 | 12 | 0 | 547 | 348 | 1 | 0 | 85.80% | 1,033,170 | 3 | 0 | 无 | 无 |
| CRWV | 1044 | 8 | 0 | 430 | 268 | 0 | 0 | 37.64% | 868,912 | 3 | 0 | 无 | 无 |

"当日到期行"是 2026-11-20 当天到期的合约（链里仍有报价），不进入候选。主区 = DTE 25 到 70、delta 0.10 到 0.35 且 bid > 0 的 call。
BE 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.582 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
TEM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.313 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
AXTI 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.617 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
FORM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.260 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
WDC 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.298 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
ENTG 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 1.686 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
MRVL 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.925 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
MXL 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.051 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
MU 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 4.205 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
HBM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 1.390 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
INTC 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.803 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
NBIS 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 5.411 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
LITE 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.257 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
CBRS 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 3.387 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
TSM 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.102 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
NVDA 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 19.916 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
GOOGL 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 2.752 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。
CRWV 在 DTE 25 到 70 内有报价的 call 最高行权价只到现价的 7.087 倍，最低 delta nan，主区没有合约（链在现价上方的行权价不全）。

## 7. 未取回与局限

- 未取回（只登记，不绕过）：17 个页面。`https://investor.wdc.com/rss/events.xml` HTTP 403；`https://investor.wdc.com/rss/news-releases.xml` HTTP 403；`https://investors.tempus.com/rss/events.xml` HTTP 404；`https://investors.tempus.com/rss/news-releases.xml` HTTP 404；`https://investors.formfactor.com/rss/events.xml` HTTP 403；`https://investors.formfactor.com/rss/news-releases.xml` HTTP 403；`https://investors.cerebras.ai/rss/events.xml` HTTP 403；`https://investors.cerebras.ai/rss/news-releases.xml` HTTP 403；`https://www.nasdaq.com/articles/stock-market-today-nov-13-cerebras-surges-over-11-record-q3-revenue-and-raised-2026` HTTP 403；`https://www.barchart.com/story/news/8884311/what-it-will-take-for-cerebras-stock-to-stage-a-real-revival-after-q3-earnings-rally` HTTP 202；`https://www.nasdaq.com/articles/stock-market-today-nov-19-coreweave-falls-profit-taking-follows-anthropic-ipo-pricing` HTTP 403；`https://www.nasdaq.com/articles/nvts-gears-report-q3-earnings-buy-sell-or-hold-stock` HTTP 403；`https://www.nasdaq.com/articles/stock-market-today-nov-19-alphabet-shares-fall-anthropic-nasdaq-debut-puts-fresh-value` HTTP 403；`https://www.nasdaq.com/articles/prediction-micron-stock-going-soar-after-its-december-earnings-report` HTTP 403；`https://www.nasdaq.com/articles/nvidia-and-micron-cant-make-ai-chips-without-growth-stock-heres-why-it-could-soar-0` HTTP 403；`https://www.nasdaq.com/articles/why-micron-stock-crashed-today` HTTP 403；`https://www.nasdaq.com/articles/heres-why-nvidia-stock-crashed-friday` HTTP 403
- yfinance：yfinance 库默认会话：yfinance 1.x 用 curl_cffi 以 Chrome 浏览器指纹（impersonate='chrome'）访问 Yahoo 非官方接口，本项目没有另设 User-Agent，与 src/cc14/data/fetch_prices.py 的既有用法相同；是否符合数据源规定待法务确认。
- SEC：User-Agent 邮箱只由 `src/cc_overvalued/options/sec_client.py` 从 `config/sec_contact.local` 读取，存档目录在运行时改指到本任务的 `raw/sec/`，输出里不含邮箱。
- SEC 受理时间：submissions JSON 的 acceptanceDateTime 带 Z 后缀，与 EDGAR 头文件的 ACCEPTANCE-DATETIME（美东）相比，差 +5 小时 93 份，不是一致的 UTC，所以窗口一律按头文件划分。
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
