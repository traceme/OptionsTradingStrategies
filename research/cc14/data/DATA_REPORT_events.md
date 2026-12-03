# cc14 事件数据报告（财报日、股息、事件日历、指数成分）
由 `src/cc14/data/build_events.py` 生成（2026-09-28T11:27:20+00:00 UTC）。本文所有数字来自该脚本的输出文件；原始存档在 `data/cc14/raw/events/`，清单见同目录 `_manifest_*.json` 与 `sec/_manifest.json`。规格：`research/cc14/MODEL_SPEC.md` v0.2 §5、§11.6、§12、§16 第 4.6 条。
## 1. 输出文件
| 文件 | 行数 | 说明 |
|---|---|---|
| data/cc14/earnings_dates.csv | 926 | 29 只（十四只 + 同业池），2018-01-01 起，含下一次 |
| data/cc14/dividends.csv | 544 | 29 只 2018 起的除息记录 + 十四只派息者的下一次（已宣告或估计） |
| data/cc14/dividend_policy.csv | 14 | 十四只 |
| data/cc14/event_calendar.csv | 41 | 2026-09-25..2027-01-31 |
| data/cc14/index_membership.csv | 56 | 十四只 × 4 个指数 |

## 2. 财报日
### 2.1 来源与合并规则
- 冻结文件 `data/earnings_dates.csv`、`data/earnings_dates_peers.csv` 覆盖 21 只（含 MRVL），2018 年起的历史行原样保留，source 不改。
- 冻结文件未覆盖的 8 只（BE TEM AXTI FORM WDC ENTG MXL HBM）：美国申报人用 SEC 8-K 第 2.02 项申报日，时段由 EDGAR 接收时刻（换算美东）判定；HBM 以 6-K 附件中业绩新闻稿的电头日期（Toronto, Ontario, <日期>）为公布日，时段由电话会日期定（次日上午开会 → AMC，同日 → BMO），yfinance 只作对照（旧版以 yfinance 日期为准、以 0–3 天内的 6-K 佐证，漏掉了 yfinance 早一天的情形；已修订 2026-09-28，更正明细见 2.5 的“日期分歧”与“时段分歧”）。
- 补缺：另一来源有、而现有行 40 天内没有的季度补入；1–5 天的日期分歧只列出、不改冻结值；6–40 天的额外 2.02 公告（多为业绩预告）不作财报日。
- §5 用两日窗 J = ln(C_{d+1}/C_{d−1})，d 取公布日（非交易日取其后首个交易日）。以 8-K 申报日为 d 时，无论前一晚还是当天盘前公布，反应日都落在 {d, d+1} 内，所以时段标签只作参考。

### 2.2 覆盖统计（已公布，2018-01-01 起）
| ticker | n_reported_2018+ | first | last | first_valid | years_not_4 | gaps_gt120d |
|---|---|---|---|---|---|---|
| BE | 33 | 2018-08-09 | 2026-07-28 | 2018-07-25 |  | 1 |
| TEM | 9 | 2024-08-06 | 2026-07-30 | 2024-06-14 |  | 0 |
| AXTI | 35 | 2018-02-21 | 2026-07-30 | 2016-01-04 |  | 0 |
| FORM | 35 | 2018-02-07 | 2026-07-29 | 2016-01-04 |  | 0 |
| WDC | 35 | 2018-01-25 | 2026-08-05 | 2016-01-04 |  | 0 |
| ENTG | 35 | 2018-02-06 | 2026-08-04 | 2016-01-04 |  | 0 |
| MRVL | 35 | 2018-03-08 | 2026-08-27 | 2016-01-04 |  | 0 |
| MXL | 35 | 2018-02-13 | 2026-07-23 | 2016-01-04 |  | 0 |
| MU | 34 | 2018-03-22 | 2026-06-24 | 2016-01-04 | 2020:3；2021:5 | 0 |
| HBM | 35 | 2018-02-21 | 2026-07-29 | 2016-01-04 |  | 0 |
| INTC | 35 | 2018-01-25 | 2026-07-23 | 2016-01-04 |  | 0 |
| NBIS | 8 | 2024-10-31 | 2026-08-12 | 2024-10-21 |  | 0 |
| LITE | 35 | 2018-02-06 | 2026-08-11 | 2016-01-04 |  | 0 |
| CBRS | 2 | 2026-06-23 | 2026-08-12 | 2026-05-14 |  | 0 |
| NVDA | 35 | 2018-02-08 | 2026-08-26 | 2016-01-04 |  | 0 |
| GOOGL | 35 | 2018-02-01 | 2026-07-22 | 2016-01-04 |  | 0 |
| TSM | 35 | 2018-01-18 | 2026-07-16 | 2016-01-04 |  | 0 |
| CRWV | 6 | 2025-05-14 | 2026-08-11 | 2025-03-28 |  | 0 |
| AMD | 35 | 2018-01-30 | 2026-08-04 | 2016-01-04 |  | 0 |
| QCOM | 35 | 2018-01-31 | 2026-07-29 | 2016-01-04 |  | 0 |
| TXN | 35 | 2018-01-23 | 2026-07-22 | 2016-01-04 |  | 0 |
| AVGO | 35 | 2018-03-15 | 2026-09-02 | 2016-01-04 |  | 0 |
| AMAT | 35 | 2018-02-14 | 2026-08-13 | 2016-01-04 |  | 0 |
| LRCX | 35 | 2018-01-24 | 2026-07-29 | 2016-01-04 |  | 0 |
| KLAC | 35 | 2018-01-25 | 2026-07-28 | 2016-01-04 |  | 0 |
| ADI | 35 | 2018-02-28 | 2026-08-19 | 2016-01-04 |  | 0 |
| MCHP | 35 | 2018-02-06 | 2026-08-06 | 2016-01-04 |  | 0 |
| ON | 35 | 2018-02-02 | 2026-08-03 | 2016-01-04 |  | 0 |
| NXPI | 35 | 2018-02-07 | 2026-07-28 | 2016-01-04 |  | 0 |

来源分布：
| 来源 | status | 行数 |
|---|---|---|
| SEC 6-K 新闻稿（cc14 取） | reported | 36 |
| SEC 8-K 2.02 | reported | 214 |
| cc14 估计 | estimated | 13 |
| yfinance（cc14 取） | reported | 3 |
| 冻结文件 | estimated | 14 |
| 冻结文件 | reported | 644 |
| 冻结文件 | scheduled | 2 |

### 2.3 间隔 > 120 天的缺口
正常季度间隔约 91 天；> 120 天说明中间可能缺一季（或公司改变财季）。

| ticker | from | to | days |
|---|---|---|---|
| BE | 2019-11-07 | 2020-03-16 | 130 |

### 2.4 下一次财报
十四只一律自行判定；同业池沿用冻结文件的下一行，但 confirmed 按是否有存档公司公告重判。未公告的日期用两种估计之一：A = 去年同季的下一次公布 + 364 天；B = 最近一次公布 + 去年同季两次公布的间隔。选法事先定为“全池回测平均绝对误差较小者”，回测对 2020 年起每次公布只用此前的日期做估计：

| 范围 | 方法 | 次数 | 平均绝对误差(天) | 中位绝对误差(天) | 误差=0 比例 | |误差|≤3 比例 | |误差|>7 比例 |
|---|---|---|---|---|---|---|---|
| 十四只 | A | 303 | 3.26 | 1.0 | 0.403 | 0.647 | 0.092 |
| 十四只 | B | 303 | 3.69 | 1.0 | 0.36 | 0.637 | 0.145 |
| 全池 29 只 | A | 682 | 2.48 | 0.0 | 0.534 | 0.705 | 0.05 |
| 全池 29 只 | B | 682 | 2.82 | 1.0 | 0.471 | 0.674 | 0.076 |

采用方法 **A**。est_A、est_B 为两种估计（已顺延到交易日）；yf_next = yfinance 的日期（只作对照）；frozen_next = 冻结文件的下一行。

| ticker | next_date | timing | status | confirmed | est_A | est_B | yf_next | frozen_next |
|---|---|---|---|---|---|---|---|---|
| BE | 2026-10-27 | AMC | estimated | False | 2026-10-27 | 2026-10-26 | 2026-10-27 | None |
| TEM | 2026-11-03 | AMC | estimated | False | 2026-11-03 | 2026-10-26 | 2026-11-03 | None |
| AXTI | 2026-10-29 | AMC | estimated | False | 2026-10-29 | 2026-10-29 | 2026-10-29 | None |
| FORM | 2026-10-28 | AMC | estimated | False | 2026-10-28 | 2026-10-28 | 2026-10-28 | None |
| WDC | 2026-10-29 | AMC | estimated | False | 2026-10-29 | 2026-11-05 | 2026-11-05 | None |
| ENTG | 2026-10-29 | BMO | estimated | False | 2026-10-29 | 2026-11-04 | 2026-11-04 | None |
| MRVL | 2026-12-01 | AMC | estimated | False | 2026-12-01 | 2026-12-01 | 2026-12-01 | 2026-12-01 |
| MXL | 2026-10-22 | AMC | estimated | False | 2026-10-22 | 2026-10-23 | 2026-10-22 | None |
| MU | 2026-09-30 | AMC | scheduled | True | 2026-09-22 | 2026-09-22 | 2026-09-30 | 2026-09-30 |
| HBM | 2026-11-11 | BMO | estimated | False | 2026-11-11 | 2026-10-28 | 2026-10-29 | None |
| INTC | 2026-10-22 | AMC | estimated | False | 2026-10-22 | 2026-10-22 | 2026-10-22 | 2026-10-22 |
| NBIS | 2026-11-10 | BMO | estimated | False | 2026-11-10 | 2026-11-16 | 2026-11-10 | 2026-11-10 |
| LITE | 2026-11-03 | AMC | estimated | False | 2026-11-03 | 2026-11-03 | 2026-11-05 | 2026-11-05 |
| CBRS | 2026-11-11 | AMC | estimated | False | 2026-11-11 | 2026-11-11 | 2026-11-10 | 2026-11-10 |
| NVDA | 2026-11-17 | AMC | estimated | False | 2026-11-18 | 2026-11-18 | 2026-11-17 | 2026-11-17 |
| GOOGL | 2026-10-28 | AMC | estimated | False | 2026-10-28 | 2026-10-28 | 2026-10-28 | 2026-10-28 |
| TSM | 2026-10-15 | BMO | scheduled | True | 2026-10-15 | 2026-10-15 | 2026-10-15 | 2026-10-15 |
| CRWV | 2026-11-11 | AMC | estimated | False | 2026-11-09 | 2026-11-09 | 2026-11-11 | 2026-11-11 |
| AMD | 2026-11-03 | AMC | estimated | False | 2026-11-03 | 2026-11-03 | 2026-11-03 | 2026-11-03 |
| QCOM | 2026-11-04 | AMC | estimated | False | 2026-11-04 | 2026-11-04 | 2026-11-04 | 2026-11-04 |
| TXN | 2026-10-27 | AMC | estimated | False | 2026-10-20 | 2026-10-21 | 2026-10-27 | 2026-10-27 |
| AVGO | 2026-12-09 | AMC | estimated | False | 2026-12-10 | 2026-12-09 | 2026-12-09 | 2026-12-09 |
| AMAT | 2026-11-12 | AMC | estimated | False | 2026-11-12 | 2026-11-12 | 2026-11-12 | 2026-11-12 |
| LRCX | 2026-10-21 | AMC | estimated | False | 2026-10-21 | 2026-10-21 | 2026-10-21 | 2026-10-21 |
| KLAC | 2026-10-28 | AMC | estimated | False | 2026-10-28 | 2026-10-26 | 2026-10-28 | 2026-10-28 |
| ADI | 2026-11-24 | BMO | estimated | False | 2026-11-24 | 2026-11-24 | 2026-11-24 | 2026-11-24 |
| MCHP | 2026-11-05 | AMC | estimated | False | 2026-11-05 | 2026-11-05 | 2026-11-05 | 2026-11-05 |
| ON | 2026-11-02 | BMO | estimated | False | 2026-11-02 | 2026-11-02 | 2026-11-02 | 2026-11-02 |
| NXPI | 2026-10-26 | AMC | estimated | False | 2026-10-26 | 2026-11-03 | 2026-10-26 | 2026-10-26 |

### 2.5 核对记录（日期分歧、额外公告、补缺）
| kind | 条数 |
|---|---|
| yfinance补缺 | 3 |
| 仅SEC | 1 |
| 日期分歧 | 8 |
| 日期分歧（保留冻结值） | 40 |
| 时段分歧 | 1 |
| 股息已宣告（未除息） | 1 |
| 股息补缺 | 1 |
| 补缺 | 1 |
| 额外2.02（未作财报日） | 20 |
| 额外公告（未作财报日） | 19 |

明细（十四只）：

| ticker | kind | date | detail |
|---|---|---|---|
| AXTI | 额外2.02（未作财报日） | 2018-04-11 | 8-K 2.02 0001558370-18-002917，40 天内另有 2.02（保留 2018-04-25） |
| AXTI | 额外2.02（未作财报日） | 2019-01-14 | 8-K 2.02 0001558370-19-000130，40 天内另有 2.02（保留 2019-02-20） |
| AXTI | 额外2.02（未作财报日） | 2019-10-02 | 8-K 2.02 0001558370-19-008784，40 天内另有 2.02（保留 2019-10-30） |
| AXTI | 额外2.02（未作财报日） | 2022-07-06 | 8-K 2.02 0001558370-22-010554，40 天内另有 2.02（保留 2022-07-28） |
| AXTI | 额外2.02（未作财报日） | 2022-10-03 | 8-K 2.02 0001558370-22-014787，40 天内另有 2.02（保留 2022-10-27） |
| AXTI | 额外2.02（未作财报日） | 2023-07-05 | 8-K 2.02 0001558370-23-011686，40 天内另有 2.02（保留 2023-08-03） |
| AXTI | 额外2.02（未作财报日） | 2024-04-08 | 8-K 2.02 0001558370-24-004808，40 天内另有 2.02（保留 2024-05-02） |
| AXTI | 额外2.02（未作财报日） | 2025-07-09 | 8-K 2.02 0001437749-25-022428，40 天内另有 2.02（保留 2025-07-31） |
| AXTI | 额外2.02（未作财报日） | 2026-01-09 | 8-K 2.02 0001213900-26-002690，yfinance 无对应日期、50 天内有 2026-02-19，按预告处理 |
| AXTI | 额外2.02（未作财报日） | 2026-04-20 | 8-K 2.02 0001213900-26-045652，40 天内另有 2.02（保留 2026-04-30） |
| BE | 仅SEC | 2018-08-09 | yfinance 在 ±3 天内无日期 |
| BE | 日期分歧 | 2019-02-06 | SEC 2019-02-06 vs yfinance 2019-02-05，取 SEC |
| BE | 日期分歧 | 2019-05-09 | SEC 2019-05-09 vs yfinance 2019-05-06，取 SEC |
| BE | yfinance补缺 | 2019-08-12 | SEC 8-K 2.02 在 40 天内无对应申报 |
| BE | 日期分歧 | 2019-11-07 | SEC 2019-11-07 vs yfinance 2019-11-08，取 SEC |
| BE | 额外2.02（未作财报日） | 2020-02-12 | 8-K 2.02 0001664703-20-000003，40 天内另有 2.02（保留 2020-03-16） |
| BE | 日期分歧 | 2024-05-09 | SEC 2024-05-09 vs yfinance 2024-05-08，取 SEC |
| ENTG | 额外2.02（未作财报日） | 2019-01-28 | 8-K 2.02 0001193125-19-017783，40 天内另有 2.02（保留 2019-02-05） |
| FORM | yfinance补缺 | 2018-10-31 | SEC 8-K 2.02 在 40 天内无对应申报 |
| FORM | 额外2.02（未作财报日） | 2020-03-18 | 8-K 2.02 0001039399-20-000019，yfinance 无对应日期、50 天内有 2020-02-05，按预告处理 |
| HBM | 时段分歧 | 2018-05-02 | 新闻稿 + 电话会定为 AMC，yfinance 记 UNK，取新闻稿（000106299318001907） |
| HBM | 日期分歧 | 2020-05-14 | 新闻稿 2020-05-14 AMC vs yfinance 2020-05-13 AMC，取新闻稿（000106299320002483） |
| HBM | 日期分歧 | 2020-11-03 | 新闻稿 2020-11-03 AMC vs yfinance 2020-11-02 AMC，取新闻稿（000106299320005376） |
| HBM | 日期分歧 | 2021-02-18 | 新闻稿 2021-02-18 AMC vs yfinance 2021-02-17 AMC，取新闻稿（000106299321001733） |
| HBM | 日期分歧 | 2023-11-08 | 新闻稿 2023-11-08 AMC vs yfinance 2023-11-09 UNK，取新闻稿（000106299323020406） |
| HBM | 股息补缺 | 2025-09-02 | yfinance 缺，按 SEC 原文补（data/cc14/raw/events/sec/filings/HBM_2025-08-14_000106299325014376_exhibit99-2.htm） |
| INTC | 额外公告（未作财报日） | 2021-01-14 | SEC 8-K 2.02 0001193125-21-009142，距最近财报行 7 天 |
| LITE | 额外公告（未作财报日） | 2021-01-19 | SEC 8-K 2.02 0001104659-21-005024，距最近财报行 14 天 |
| LITE | 额外公告（未作财报日） | 2023-04-05 | SEC 8-K 2.02 0001628280-23-010935，距最近财报行 34 天 |
| LITE | 额外公告（未作财报日） | 2023-10-30 | SEC 8-K 2.02 0001193125-23-265658，距最近财报行 9 天 |
| LITE | 额外公告（未作财报日） | 2025-02-03 | SEC 8-K 2.02 0001193125-25-019371，距最近财报行 3 天 |
| MRVL | 额外公告（未作财报日） | 2021-08-03 | SEC 8-K 2.02 0001193125-21-234006，距最近财报行 23 天 |
| MRVL | 额外公告（未作财报日） | 2025-05-06 | SEC 8-K 2.02 0001193125-25-113881，距最近财报行 23 天 |
| MRVL | 股息已宣告（未除息） | 2026-10-09 | 公司已宣告，按 SEC 原文记 declared（data/cc14/raw/events/sec/filings/MRVL_801_2026-09-25_000162828026063592_mrvl-20260925.htm） |
| MXL | 额外2.02（未作财报日） | 2020-04-06 | 8-K 2.02 0001104659-20-043402，40 天内另有 2.02（保留 2020-04-29） |
| MXL | 额外2.02（未作财报日） | 2020-07-07 | 8-K 2.02 0001288469-20-000143，40 天内另有 2.02（保留 2020-07-23） |
| MXL | 额外2.02（未作财报日） | 2020-10-22 | 8-K 2.02 0001288469-20-000218，40 天内另有 2.02（保留 2020-11-05） |
| MXL | 额外2.02（未作财报日） | 2021-10-12 | 8-K 2.02 0001288469-21-000242，40 天内另有 2.02（保留 2021-10-27） |
| NBIS | 补缺 | 2024-10-31 | SEC 6-K 业绩公告（third quarter ended September 30, 2024） |
| TEM | 额外2.02（未作财报日） | 2025-01-13 | 8-K 2.02 0001193125-25-005041，yfinance 无对应日期、50 天内有 2025-02-24，按预告处理 |
| TEM | 额外2.02（未作财报日） | 2026-01-12 | 8-K 2.02 0001193125-26-009650，yfinance 无对应日期、50 天内有 2026-02-24，按预告处理 |
| WDC | yfinance补缺 | 2020-08-05 | SEC 8-K 2.02 在 40 天内无对应申报 |
| WDC | 额外2.02（未作财报日） | 2025-01-16 | 8-K 2.02 0001193125-25-007725，40 天内另有 2.02（保留 2025-01-29） |

同业池明细见 `data/cc14/raw/events/_run_build_events.json` 的 `log`。

## 3. 股息
- 历史：yfinance history(actions)，拆股调整后金额（与 prices_daily 的 close 同口径），币种为交易币种美元。
- 美国自 2024-05-28 起 T+1 结算，除息日 = 登记日；SEC 原文的登记日与 yfinance 除息日在 3 天内即视为同一次，用原文补 pay_date。
- 宣告来源：MU、WDC 随财报新闻稿（8-K EX-99.1），HBM 随业绩新闻稿（6-K），MRVL、ENTG 以 8-K 第 8.01 项单独宣告；本脚本从存档的这些文件里摘录宣告原文（3.2 节），构建日 2026-09-28 及以前申报、除息日在其后的宣告记 declared。
- 下一次除息（十四只中的派息者 MU WDC ENTG MRVL HBM）：MU 2026-10-12 estimated；WDC 2026-12-03 estimated；ENTG 2026-10-28 estimated；MRVL 2026-10-09 declared（支付 2026-10-29）；HBM 2026-12-10 estimated。已宣告 1 只（MRVL），估计 4 只（MU、WDC、ENTG、HBM）。估计法：MU、WDC、HBM 随财报宣告，按“下一次财报日 + 近 4 次财报到除息的滞后中位数”；ENTG、MRVL 按去年同季除息日 + 364 天（仅对尚未宣告者使用）。

### 3.0 覆盖统计（2018 年起，29 只）
| ticker | 已派次数 | 首次 | 最近 | 估计行 |
|---|---|---|---|---|
| BE | 0 |  |  | 0 |
| TEM | 0 |  |  | 0 |
| AXTI | 0 |  |  | 0 |
| FORM | 0 |  |  | 0 |
| WDC | 15 | 2018-03-28 | 2026-12-03 | 1 |
| ENTG | 35 | 2018-01-30 | 2026-10-28 | 1 |
| MRVL | 34 | 2018-03-28 | 2026-10-09 | 0 |
| MXL | 0 |  |  | 0 |
| MU | 20 | 2021-09-30 | 2026-10-12 | 1 |
| HBM | 19 | 2018-03-08 | 2026-12-10 | 1 |
| INTC | 27 | 2018-02-06 | 2024-08-07 | 0 |
| NBIS | 0 |  |  | 0 |
| LITE | 0 |  |  | 0 |
| CBRS | 0 |  |  | 0 |
| NVDA | 35 | 2018-02-22 | 2026-09-10 | 0 |
| GOOGL | 10 | 2024-06-10 | 2026-09-04 | 0 |
| TSM | 31 | 2018-06-25 | 2026-09-16 | 0 |
| CRWV | 0 |  |  | 0 |
| AMD | 0 |  |  | 0 |
| QCOM | 35 | 2018-02-27 | 2026-09-03 | 0 |
| TXN | 35 | 2018-01-30 | 2026-07-31 | 0 |
| AVGO | 35 | 2018-03-21 | 2026-09-21 | 0 |
| AMAT | 35 | 2018-02-20 | 2026-08-20 | 0 |
| LRCX | 35 | 2018-03-06 | 2026-09-23 | 0 |
| KLAC | 35 | 2018-02-14 | 2026-08-17 | 0 |
| ADI | 35 | 2018-03-08 | 2026-09-01 | 0 |
| MCHP | 35 | 2018-02-20 | 2026-08-24 | 0 |
| ON | 0 |  |  | 0 |
| NXPI | 33 | 2018-09-24 | 2026-09-16 | 0 |

### 3.1 股息政策（十四只）
| ticker | pays_dividend | frequency | last_amount | currency | last_ex_date | next_ex_date | next_status | source |
|---|---|---|---|---|---|---|---|---|
| BE | False | none |  |  |  |  |  | 不派息：10-K 原文（data/cc14/raw/events/sec/filings/BE_10-K_2026-02-09_000162828026006516_be-20251231.htm）："We have never declared or paid any cash dividends on our capital stock and do not intend to pay cash dividends in the foreseeable future." |
| TEM | False | none |  |  |  |  |  | 不派息：10-K 原文（data/cc14/raw/events/sec/filings/TEM_10-K_2026-02-24_000119312526066961_tem-20251231.htm）："we do not intend to pay any cash dividends in the foreseeable future." |
| AXTI | False | none |  |  |  |  |  | 不派息：10-K 原文（data/cc14/raw/events/sec/filings/AXTI_10-K_2026-03-17_000143774926008612_axti20251231_10k.htm）："We have never declared or paid any cash dividends on our shares of common stock." |
| FORM | False | none |  |  |  |  |  | 不派息：10-K 原文（data/cc14/raw/events/sec/filings/FORM_10-K_2026-02-20_000103939926000009_form-20251227.htm）："No cash dividends have been declared on shares of our common stock, and the Company currently does not intend to pay dividends in the future." |
| WDC | True | quarterly | 0.15 | USD | 2026-09-08 | 2026-12-03 | estimated | 财报新闻稿（8-K EX-99.1）每季宣告；2025 年恢复派息 |
| ENTG | True | quarterly | 0.1 | USD | 2026-07-29 | 2026-10-28 | estimated | 8-K 第 8.01 项单独宣告（2026-07-15：0.10 美元/股，登记日 07-29，支付 08-19；10-Q 2026Q2 期后事项同） |
| MRVL | True | quarterly | 0.06 | USD | 2026-07-10 | 2026-10-09 | declared | 8-K 第 8.01 项单独宣告（不随财报新闻稿）；每季 0.06 美元/股（10-Q 2026-08-28 权益变动表）；下一次已宣告：除息 2026-10-09、支付 2026-10-29（SEC 原文（data/cc14/raw/events/sec/filings/MRVL_801_2026-09-25_000162828026063592_mrvl-20260925.htm，申报 2026-09-25）） |
| MXL | False | none |  |  |  |  |  | 不派息：10-K 原文（data/cc14/raw/events/sec/filings/MXL_10-K_2026-01-29_000128846926000011_mxl-20251231.htm）："We have never declared or paid any cash dividends on our common stock and do not intend to pay any cash dividends in the foreseeable future." |
| MU | True | quarterly | 0.15 | USD | 2026-07-06 | 2026-10-12 | estimated | 财报新闻稿（8-K EX-99.1）每季宣告 |
| HBM | True | quarterly（2026 年起；此前半年） | 0.01 | CAD | 2026-09-08 | 2026-12-10 | estimated | 6-K 2026-07-29 新闻稿与 07-31 更正：季度 C$0.01/股（2026 年 2 月起由半年改季度）；dividends.csv 金额为 yfinance 美元换算值 |
| INTC | False | suspended | 0.125 | USD | 2024-08-07 |  |  | 暂停派息（2024Q4 起）：data/cc_overvalued/raw/sec/dividends_evidence.txt 摘录 SEC 原文："Suspending dividend starting in the fourth quarter of 2024."；yfinance 最后一次除息 2024-08-07 |
| NBIS | False | none |  |  |  |  |  | 不派息：data/cc_overvalued/raw/sec/dividends_evidence.txt 摘录 SEC 原文："We do not have any present plan to pay cash dividends on our shares in the near term." |
| LITE | False | none |  |  |  |  |  | 不派息：data/cc_overvalued/raw/sec/dividends_evidence.txt 摘录 SEC 原文："We do not expect to pay cash dividends on our common stock in the foreseeable future." |
| CBRS | False | none |  |  |  |  |  | 不派息：data/cc_overvalued/raw/sec/dividends_evidence.txt 摘录 SEC 原文："We have never declared or paid any cash dividends on our capital stock." |

### 3.2 SEC 原文里的股息宣告（核对用）
| ticker | amount_decl | ccy | record | pay | file |
|---|---|---|---|---|---|
| ENTG | 0.1 | USD | 2025-07-30 | 2025-08-20 | data/cc14/raw/events/sec/filings/ENTG_801_2025-07-16_000110130225000068_entg-20250716.htm |
| ENTG | 0.1 | USD | 2025-10-29 | 2025-11-19 | data/cc14/raw/events/sec/filings/ENTG_801_2025-10-15_000110130225000095_entg-20251015.htm |
| ENTG | 0.1 | USD | 2026-01-28 | 2026-02-18 | data/cc14/raw/events/sec/filings/ENTG_801_2026-01-14_000110130226000003_entg-20260114.htm |
| ENTG | 0.1 | USD | 2026-04-29 | 2026-05-20 | data/cc14/raw/events/sec/filings/ENTG_801_2026-04-15_000110130226000095_entg-20260415.htm |
| ENTG | 0.1 | USD | 2026-07-29 | 2026-08-19 | data/cc14/raw/events/sec/filings/ENTG_801_2026-07-15_000110130226000139_entg-20260715.htm |
| HBM | 0.01 | CAD | 2024-09-03 | 2024-09-20 | data/cc14/raw/events/sec/filings/HBM_2024-08-13_000106299324014989_exhibit99-3.htm |
| HBM | 0.01 | CAD | 2025-03-04 | 2025-03-21 | data/cc14/raw/events/sec/filings/HBM_2025-02-20_000106299325002997_exhibit99-3.htm |
| HBM | 0.01 | CAD | 2025-09-02 | 2025-09-19 | data/cc14/raw/events/sec/filings/HBM_2025-08-14_000106299325014376_exhibit99-2.htm |
| HBM | 0.01 | CAD | 2026-03-10 | 2026-03-27 | data/cc14/raw/events/sec/filings/HBM_2026-02-23_000106299326001113_exhibit99-3.htm |
| HBM | 0.01 | CAD | 2026-06-09 | 2026-06-26 | data/cc14/raw/events/sec/filings/HBM_2026-05-01_000106299326002266_exhibit99-2.htm |
| HBM | 0.01 | CAD | 2026-09-08 | 2026-09-25 | data/cc14/raw/events/sec/filings/HBM_2026-07-31_000106299326003944_exhibit99-1.htm |
| MRVL | 0.06 | USD | 2025-07-11 | 2025-07-31 | data/cc14/raw/events/sec/filings/MRVL_801_2025-06-13_000119312525140767_d635388d8k.htm |
| MRVL | 0.06 | USD | 2025-10-10 | 2025-10-30 | data/cc14/raw/events/sec/filings/MRVL_801_2025-09-19_000119312525209108_d936801d8k.htm |
| MRVL | 0.06 | USD | 2026-01-09 | 2026-01-29 | data/cc14/raw/events/sec/filings/MRVL_801_2025-12-12_000162828025056774_mrvl-20251212.htm |
| MRVL | 0.06 | USD | 2026-04-10 | 2026-04-30 | data/cc14/raw/events/sec/filings/MRVL_801_2026-03-19_000162828026019851_mrvl-20260319.htm |
| MRVL | 0.06 | USD | 2026-07-10 | 2026-07-30 | data/cc14/raw/events/sec/filings/MRVL_801_2026-06-25_000162828026045564_mrvl-20260625.htm |
| MRVL | 0.06 | USD | 2026-10-09 | 2026-10-29 | data/cc14/raw/events/sec/filings/MRVL_801_2026-09-25_000162828026063592_mrvl-20260925.htm |
| MU | 0.115 | USD | 2025-12-29 | 2026-01-14 | data/cc14/raw/events/sec/filings/MU_2025-12-17_000072312525000044_a2026q1ex991-pressrelease.htm |
| MU | 0.15 | USD | 2026-03-30 | 2026-04-15 | data/cc14/raw/events/sec/filings/MU_2026-03-18_000072312526000004_a2026q2ex991-pressrelease.htm |
| MU | 0.15 | USD | 2026-07-06 | 2026-07-21 | data/cc14/raw/events/sec/filings/MU_2026-06-24_000072312526000013_a2026q3ex991-pressrelease.htm |
| WDC | 0.125 | USD | 2026-03-05 | 2026-03-18 | data/cc14/raw/events/sec/filings/WDC_2026-01-29_000162828026004131_a4ex991-pressreleaseq226.htm |
| WDC | 0.15 | USD | 2026-06-05 | 2026-06-17 | data/cc14/raw/events/sec/filings/WDC_2026-04-30_000162828026028878_a4ex991-pressreleaseq326.htm |
| WDC | 0.15 | USD | 2026-09-08 | 2026-09-17 | data/cc14/raw/events/sec/filings/WDC_2026-08-05_000162828026053305_a4ex991-pressreleaseq426.htm |

### 3.3 十四只派息者的最近与下一次除息
| ticker | ex_date | pay_date | amount | currency | status |
|---|---|---|---|---|---|
| ENTG | 2026-04-29 | 2026-05-20 | 0.1 | USD | paid |
| ENTG | 2026-07-29 | 2026-08-19 | 0.1 | USD | paid |
| ENTG | 2026-10-28 |  | 0.1 | USD | estimated |
| HBM | 2026-06-09 | 2026-06-26 | 0.007 | USD | paid |
| HBM | 2026-09-08 | 2026-09-25 | 0.007 | USD | paid |
| HBM | 2026-12-10 |  | 0.007 | USD | estimated |
| MRVL | 2026-04-10 | 2026-04-30 | 0.06 | USD | paid |
| MRVL | 2026-07-10 | 2026-07-30 | 0.06 | USD | paid |
| MRVL | 2026-10-09 | 2026-10-29 | 0.06 | USD | declared |
| MU | 2026-03-30 | 2026-04-15 | 0.15 | USD | paid |
| MU | 2026-07-06 | 2026-07-21 | 0.15 | USD | paid |
| MU | 2026-10-12 |  | 0.15 | USD | estimated |
| WDC | 2026-06-05 | 2026-06-17 | 0.15 | USD | paid |
| WDC | 2026-09-08 | 2026-09-17 | 0.15 | USD | paid |
| WDC | 2026-12-03 |  | 0.15 | USD | estimated |

## 4. 事件日历（2026-09-25..2027-01-31）
| date | ticker | type | confirmed | note |
|---|---|---|---|---|
| 2026-09-30 | CBRS | lockup_release | True | 提前解禁约 1,940 万股（6:00 a.m. ET）（招股书）；合规未确认本基金股份是否受锁定（§9.0 G2） |
| 2026-09-30 | MU | earnings | True | scheduled；时段 AMC；§5 两日窗 d=2026-09-30、d+1=2026-10-01 |
| 2026-10-09 | MRVL | ex_dividend | True | declared；0.06 USD/股 |
| 2026-10-12 | MU | ex_dividend | False | estimated；0.15 USD/股 |
| 2026-10-14 | CBRS | lockup_release | True | 提前解禁约 1,940 万股（6:00 a.m. ET）（招股书）；合规未确认本基金股份是否受锁定（§9.0 G2） |
| 2026-10-16 | ALL | monthly_opex | True | 规则推得并与链文件核对 |
| 2026-10-22 | INTC | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-10-22、d+1=2026-10-23 |
| 2026-10-22 | MXL | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-10-22、d+1=2026-10-23 |
| 2026-10-27 | BE | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-10-27、d+1=2026-10-28 |
| 2026-10-28 | ALL | fomc | True | 会议 October 27-28，第二天 14:00 ET 声明 |
| 2026-10-28 | CBRS | lockup_release | True | 提前解禁约 1,940 万股（6:00 a.m. ET）（招股书）；合规未确认本基金股份是否受锁定（§9.0 G2） |
| 2026-10-28 | ENTG | ex_dividend | False | estimated；0.1 USD/股 |
| 2026-10-28 | FORM | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-10-28、d+1=2026-10-29 |
| 2026-10-29 | AXTI | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-10-29、d+1=2026-10-30 |
| 2026-10-29 | ENTG | earnings | False | estimated；时段 BMO；§5 两日窗 d=2026-10-29、d+1=2026-10-30 |
| 2026-10-29 | WDC | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-10-29、d+1=2026-10-30 |
| 2026-11-01 | ALL | dst_end | True | 新加坡时间 = 美东 + 13 小时（至 2027-03-14） |
| 2026-11-03 | LITE | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-11-03、d+1=2026-11-04 |
| 2026-11-03 | TEM | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-11-03、d+1=2026-11-04 |
| 2026-11-10 | CBRS | lockup_release | False | 剩余锁定股解禁（锁定期结束；Q3 财报后第 2 个交易日 6:00 a.m. ET 若更早则提前）（招股书（日期为推算））；合规未确认本基金股份是否受锁定（§9.0 G2） |
| 2026-11-10 | NBIS | earnings | False | estimated；时段 BMO；§5 两日窗 d=2026-11-10、d+1=2026-11-11 |
| 2026-11-11 | CBRS | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-11-11、d+1=2026-11-12 |
| 2026-11-11 | HBM | earnings | False | estimated；时段 BMO；§5 两日窗 d=2026-11-11、d+1=2026-11-12 |
| 2026-11-20 | ALL | monthly_opex | True | 规则推得并与链文件核对 |
| 2026-11-26 | ALL | market_holiday | True | 感恩节 Thanksgiving |
| 2026-11-27 | ALL | early_close | True | 股票 13:00 ET 收盘，合格期权 13:15 ET |
| 2026-12-01 | MRVL | earnings | False | estimated；时段 AMC；§5 两日窗 d=2026-12-01、d+1=2026-12-02 |
| 2026-12-03 | WDC | ex_dividend | False | estimated；0.15 USD/股 |
| 2026-12-04 | ALL | sp500_rebalance_announce | False | 估计日期；以 S&P DJI 公告为准 |
| 2026-12-09 | ALL | fomc | True | 会议 December 8-9，第二天 14:00 ET 声明；含经济预测摘要（SEP） |
| 2026-12-10 | HBM | ex_dividend | False | estimated；0.007 USD/股 |
| 2026-12-11 | ALL | ndx_reconstitution_announce | False | 按规则推得；参考日 = 11 月最后一个交易日 |
| 2026-12-18 | ALL | monthly_opex | True | 规则推得并与链文件核对 |
| 2026-12-18 | ALL | ndx_reconstitution_effective | False | 指数基金在 2026-12-18 收盘调仓；2026-12-21 开盘生效；同日也是 NDX 季度再平衡 |
| 2026-12-18 | ALL | sp500_rebalance_effective | False | 2026-12-18 收盘后生效，即 2026-12-21 开盘前；当日收盘集合竞价量大 |
| 2026-12-24 | ALL | early_close | True | 股票 13:00 ET 收盘，合格期权 13:15 ET |
| 2026-12-25 | ALL | market_holiday | True | 圣诞 Christmas |
| 2027-01-01 | ALL | market_holiday | True | 新年 New Year's Day |
| 2027-01-15 | ALL | monthly_opex | True | 规则推得并与链文件核对 |
| 2027-01-18 | ALL | market_holiday | True | 马丁·路德·金纪念日 MLK Day |
| 2027-01-27 | ALL | fomc | True | 会议 January 26-27，第二天 14:00 ET 声明 |

来源逐行见 `data/cc14/event_calendar.csv` 的 source 列。

## 5. 指数成分（十四只）
| ticker | Nasdaq-100 | S&P 500 | S&P MidCap 400 | S&P SmallCap 600 |
|---|---|---|---|---|
| BE | False | True | False | False |
| TEM | False | False | False | False |
| AXTI | False | False | False | True |
| FORM | False | False | False | True |
| WDC | True | True | False | False |
| ENTG | False | False | True | False |
| MRVL | True | True | False | False |
| MXL | False | False | False | True |
| MU | True | True | False | False |
| HBM | False | False | False | False |
| INTC | True | True | False | False |
| NBIS | True | False | False | False |
| LITE | True | True | False | False |
| CBRS | False | False | False | False |

截至日期与核对：

| index | as_of | check_date |
|---|---|---|
| Nasdaq-100 | 2026-09-25 | 2026-09-28 |
| S&P 500 | 2026-09-25 | 2026-09-28 |
| S&P MidCap 400 | 2026-09-24 | 2026-09-28 |
| S&P SmallCap 600 | 2026-09-25 | 2026-09-28 |

与 Wikipedia 成分表不一致的：

| ticker | index | member | cross_check |
|---|---|---|---|
| AXTI | S&P SmallCap 600 | True | Wikipedia 不一致（Wikipedia 无） |

## 6. common.py 加载器自检
| 检查 | 结果 |
|---|---|
| load_earnings 读入 | 926 行，29 只；confirmed 为 bool：True |
| event_windows/excluded_days BE | 窗口 34 个（未来 1）；剔除日 68 天；下一窗 d=2026-10-27 |
| event_windows/excluded_days TEM | 窗口 10 个（未来 1）；剔除日 20 天；下一窗 d=2026-11-03 |
| event_windows/excluded_days AXTI | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-10-29 |
| event_windows/excluded_days FORM | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-10-28 |
| event_windows/excluded_days WDC | 窗口 36 个（未来 1）；剔除日 73 天；下一窗 d=2026-10-29 |
| event_windows/excluded_days ENTG | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-10-29 |
| event_windows/excluded_days MRVL | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-12-01 |
| event_windows/excluded_days MXL | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-10-22 |
| event_windows/excluded_days MU | 窗口 35 个（未来 1）；剔除日 70 天；下一窗 d=2026-09-30 |
| event_windows/excluded_days HBM | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-11-11 |
| event_windows/excluded_days INTC | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-10-22 |
| event_windows/excluded_days NBIS | 窗口 9 个（未来 1）；剔除日 18 天；下一窗 d=2026-11-10 |
| event_windows/excluded_days LITE | 窗口 36 个（未来 1）；剔除日 72 天；下一窗 d=2026-11-03 |
| event_windows/excluded_days CBRS | 窗口 3 个（未来 1）；剔除日 6 天；下一窗 d=2026-11-11 |
| load_dividends 读入 | 544 行；ex_date 类型 datetime64[ns] |
| dividends_between(MU, ASOF, 2026-11-20) | 1 行：2026-10-12 0.15 estimated |
| 异常名字 | 无 |

## 7. 不确定性（逐条）
1. 下一次财报日：除 MU（09-30 盘后，IR 事件 JSON）外，十四只都是估计值（status=estimated，confirmed=False）。估计法是去年同季 + 364 天，常见误差为 ±1 周；若实际日期落在合约到期日前后，n_ex 与 J 的计入会变。下单前须在公司公告后重跑本脚本。
2. 两种估计法相差 > 3 天的（估计不稳，下一次财报可能比表中日期早或晚一周以上）：TEM A=2026-11-03、B=2026-10-26、yfinance=2026-11-03；WDC A=2026-10-29、B=2026-11-05、yfinance=2026-11-05；ENTG A=2026-10-29、B=2026-11-04、yfinance=2026-11-04；HBM A=2026-11-11、B=2026-10-28、yfinance=2026-10-29；NBIS A=2026-11-10、B=2026-11-16、yfinance=2026-11-10。其中 HBM 今年 Q1、Q2 都比去年同季提前约两周，A 法可能偏晚。
3. 估计法的实例检验：MU 已公告 2026-09-30，A 法估计 2026-09-22，相差 8 天，说明单次误差可达一周以上（回测 |误差|>7 天的比例见 2.4）。
4. CBRS 只有 2 次公布记录（2026-06-23、08-12），下一次按 08-12 + 91 天估计；它与锁定期结束（招股书推算 11-10 起可卖）接近，招股书规定“Q3 财报后第 2 个交易日”若更早则提前解禁。
5. NBIS 冻结文件与 yfinance 都从 2025-02-20 开始；2024-10-21 复牌后的 2024Q3 业绩（2024-10-31）按已存档 6-K 原文补入（见 2.5）。复牌前 Yandex 时期的公告不收（早于 first_valid）。
6. 8-K 2.02 的 40 天聚类会把业绩预告当作“额外公告”剔除；若某次预告本身是主要跳空，§5 的 J 样本会漏掉它，扩散样本也不剔除那天。明细见 2.5。
7. 时段（BMO/AMC）来自 EDGAR 接收时刻或 yfinance 时刻，公司实际发稿时间可能与之不同；§5 两日窗对此不敏感。HBM 的时段由新闻稿里的电话会日期推断：次日上午开会 → 前一晚发稿（AMC）；同日开会（2024 年起为 11:00）记 BMO，但新闻稿未写发稿时刻，若实为当日盘中发稿，反应日仍是 d，两日窗照样覆盖。
8. 冻结文件与 SEC 的 1–5 天分歧保留冻结值；若冻结值错一天且方向不利（真实 AMC 在 d，冻结记为 d−1），两日窗会漏掉反应日。分歧明细见 2.5，建议抽查。
9. 股息金额为 yfinance 拆股调整值（与 prices_daily 的 close 同口径）：WDC 2025-02-24 之前的金额被 Yahoo 按 SanDisk 分拆因子 1.323 下调（如 0.50 → 0.377929），其余四只派息者 2018 年来无拆股；未来除息金额不受影响。HBM 以加元宣告（C$0.01），dividends.csv 里是 yfinance 的美元换算（约 0.007），汇率变动影响可忽略。
10. HBM 2026-07-29 新闻稿把登记日与支付日写反，07-31 更正为登记日 09-08、支付日 09-25；本表以更正为准。yfinance 缺 HBM 2025-09-02 那次（C$0.01），已按 6-K 原文补入。
11. MRVL、ENTG 的股息宣告不在财报新闻稿里，而以 8-K 第 8.01 项单独发布（已存档 2025-06 起的 8.01 申报，见 3.2）。下一次除息（十四只中的派息者 MU WDC ENTG MRVL HBM）：MU 2026-10-12 estimated；WDC 2026-12-03 estimated；ENTG 2026-10-28 estimated；MRVL 2026-10-09 declared（支付 2026-10-29）；HBM 2026-12-10 estimated。已宣告 1 只（MRVL），估计 4 只（MU、WDC、ENTG、HBM）。估计法：MU、WDC、HBM 随财报宣告，按“下一次财报日 + 近 4 次财报到除息的滞后中位数”；ENTG、MRVL 按去年同季除息日 + 364 天（仅对尚未宣告者使用）。ENTG 往年在 10 月中旬宣告（2025-10-15），下一次宣告前须重跑 fetch_events.py --only sec,sec2 与本脚本。
12. S&P 500 季度再平衡：S&P DJI 方法论 PDF 对诚实 UA 返回 403，未存档；公布日与生效日按惯例推得，confirmed=False。Nasdaq-100 年度重构日期按已存档方法论的规则推得，也记 confirmed=False（尚无当年公告）。
13. 指数成分用 ETF 持仓（SPY、MDY、SPSM）代表 S&P 指数成分，存在 1–2 个交易日滞后与 ETF 抽样的可能（SPY、MDY 为完全复制）；Nasdaq-100 用 api.nasdaq.com 列表。截至日期见第 5 节。
14. 月度期权到期按规则推得（第三个周五），并与 common.CHAIN_PATHS 的 09-25 期权链到期日核对（在链中的记 confirmed=True）；未与 OCC 到期日历逐一核对。
15. 指数成分：AXTI 在 SPSM（S&P SmallCap 600）持仓中，但 Wikipedia 的 S&P 600 表里没有，可能是近期加入或 Wikipedia 未更新；以 SSGA 持仓为准。HBM 只查了美国指数（均不在），其多伦多上市线所属的 S&P/TSX 指数未查；CBRS、TEM 不在任何所查指数中。
16. 未宣告的下一次除息日是估计：MU、WDC、HBM 用“下一次财报日（本身也是估计，MU 除外）+ 财报到除息滞后中位数”，误差会叠加；HBM 的滞后样本混有 2025 年半年派息期（18–20 天）与 2026 年季度派息期（39–41 天），估计 12 月的除息日可能偏早。MU 10-12 的估计落在 1–2 个月合约期内，按 §11.6 核对提前行权时须以 09-30 财报稿里的宣告为准。
