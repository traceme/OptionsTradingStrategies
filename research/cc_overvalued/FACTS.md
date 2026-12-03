# 四只高估名字（INTC、NBIS、LITE、CBRS）备兑 call 执行事实

生成：`src/cc_overvalued/options/build_facts.py`（2026-09-28T07:39:34+00:00）。外部原文由 `src/cc_overvalued/options/fetch_facts_sources.py` 取回。
本文件只整理事实与已有证据，供策略文档引用。它不判断该不该卖，也不选合约。

## 0. 口径与标注

- 标注：【事实】来自数据文件、公司申报或交易所页面；【转引】原样摘自已有研究；【计算】本脚本从事实算出；【推论】由事实推出，需要人复核；【假设】口径选择。
- 价格日：2026-09-25 收盘（`data/prices_close.csv`）。期权链：Cboe 延迟报价，2026-09-27 抓取，对应 09-25 收盘（`data/options/chains/<T>_2026-09-27.parquet`，冻结输入，只读）。
- 天数：到期天数从 2026-09-28（下单日口径，同容量研究）算日历日；ATM IV 的期限口径同 `iv_analytics`（从 2026-09-27 算）。
- 【假设】候选到期窗口按任务的统一定义：到期日距 2026-09-25 为 25–70 个日历日（含两端），与 `select_calls.py` 的 DTE_MIN、DTE_MAX 一致。表中“距 09-28”的天数只用于下单日口径。
- 出处写法：`文件:行号`。CSV 行号含表头（表头为第 1 行）。外部原文写 URL 与取回时间（UTC），原文存档在 `data/cc_overvalued/raw/`。
- 持股是 13F 季末（06-30）数字。执行时一律取执行账户实时持仓（STRATEGY §6.1“执行口径”）。13F 申报主体是否就是执行账户，仍待用户确认（CLAUDE.md §2 第 1 条）。

## 1. 持股与覆盖

【事实】13F 申报总市值（06-30）= 1,630,355,272 美元（`data/himension_13f_2026Q2_full.csv` value 列 168 行合计）。
【计算】股数 = floor(13F 股数 × 覆盖比例)；张数 = floor(股数 ÷ 100)；名义金额 = 张数 × 100 × 09-25 收盘。零头股不卖 call。

| 名字 | 13F 股数 | 占 13F 申报总市值（06-30） | 09-25 收盘 | 覆盖 20%：股数 / 张数 / 名义金额（美元）/ 占 13F 总市值 | 覆盖 30%：同左 | 出处 |
|---|---|---|---|---|---|---|
| INTC | 1,360,958 | 11.66% | 123.00 | 272,191 / 2,721 / 33,468,300 / 2.053% | 408,287 / 4,082 / 50,208,600 / 3.080% | data/portfolio_weights.csv:3；data/prices_close.csv:2951（列 INTC） |
| NBIS | 170,681 | 2.89% | 237.33 | 34,136 / 341 / 8,092,953 / 0.496% | 51,204 / 512 / 12,151,296 / 0.745% | data/portfolio_weights.csv:6；data/prices_close.csv:2951（列 NBIS） |
| LITE | 17,398 | 0.92% | 941.65 | 3,479 / 34 / 3,201,610 / 0.196% | 5,219 / 52 / 4,896,580 / 0.300% | data/portfolio_weights.csv:8；data/prices_close.csv:2951（列 LITE） |
| CBRS | 21,196 | 0.29% | 206.75 | 4,239 / 42 / 868,350 / 0.053% | 6,358 / 63 / 1,302,525 / 0.080% | data/portfolio_weights.csv:10；data/prices_close.csv:2951（列 CBRS） |
| 四只合计 | 1,570,233 | 15.75% |  | 314,045 / 3,138 / 45,631,213 / 2.799% | 471,068 / 4,709 / 68,559,001 / 4.205% | 【计算】 |

- 【事实】“占 13F 申报总市值”列是 `portfolio_weights.csv` 的 pct_of_fund，与 value ÷ 合计一致：INTC 11.6558%、NBIS 2.8912%、LITE 0.9157%、CBRS 0.2873%。
- 【计算】核对：张数与容量研究 T1 的“需要合约 20% / 30%”一致：INTC 2,721 / 4,082（research/strategy/K_capacity_state.md:33）；NBIS 341 / 512（research/strategy/K_capacity_state.md:36）；LITE 34 / 52（research/strategy/K_capacity_state.md:38）；CBRS 42 / 63（research/strategy/K_capacity_state.md:40）。
- 【假设】名义金额的分子用 09-25 价格，分母用 06-30 的 13F 总市值，两个日期不同，只作量级。
- 明细：`research/cc_overvalued/facts_holdings.csv`。

## 2. 期权市场（09-25 收盘链）

【事实】四只都有上市期权。有周五周度到期的：INTC、NBIS、LITE、CBRS。INTC 另有周一、周三到期。各链行数与快照现价如下。

| 名字 | 链行数 | 快照现价 | quote_time | 链文件 sha256 前 16 位 | 到期日总数 | 距 09-25 70 天内：标准月度 | 距 09-25 70 天内：周五周度 | 距 09-25 70 天内：非周五 | 候选窗口（距 09-25 25–70 天） |
|---|---|---|---|---|---|---|---|---|---|
| INTC | 2,818 | 122.95 | 2026-09-27 00:51:14 | 27b1e579d051b12a | 24 | 10-16、11-20 | 10-02、10-09、10-23、10-30、11-06 | 09-28、09-30、10-05、10-07、10-19 | 10-23（周度）、10-30（周度）、11-06（周度）、11-20（月度） |
| NBIS | 2,076 | 238.38 | 2026-09-27 00:13:37 | be638409724a9db2 | 20 | 10-16、11-20 | 10-02、10-09、10-23、10-30、11-06 | 无 | 10-23（周度）、10-30（周度）、11-06（周度）、11-20（月度） |
| LITE | 5,060 | 942.37 | 2026-09-27 00:42:19 | 57bc5b2c2784f5d7 | 19 | 10-16、11-20 | 10-02、10-09、10-23、10-30、11-06 | 无 | 10-23（周度）、10-30（周度）、11-06（周度）、11-20（月度） |
| CBRS | 1,586 | 206.50 | 2026-09-27 01:14:06 | e2183c0e42e9afa1 | 15 | 10-16、11-20 | 10-02、10-09、10-23、10-30、11-06 | 无 | 10-23（周度）、10-30（周度）、11-06（周度）、11-20（月度） |

来源：`data/options/chains/<T>_2026-09-27.parquet`，本节表格都由该文件按 ticker、expiry 汇总。

### 2.1 各到期日的总未平仓量与成交量（到 2026-12-18）

【事实】单位：张。格式“OI / 当日成交量”，call 与 put 合计。当日成交量只有 09-25 一天。容量研究记录该日股票量与 63 日中位之比：INTC 0.97、NBIS 0.63、LITE 0.91、CBRS 1.06（research/strategy/K_capacity_state.md，第 155、158、160、162 行）。

| 到期（距 09-28） | 类型 | INTC | NBIS | LITE | CBRS |
|---|---|---|---|---|---|
| 2026-09-28（周一，0 天） | 其他（周一） | 43,546 / 104,601 | 未上市 | 未上市 | 未上市 |
| 2026-09-30（周三，2 天） | 其他（周三） | 36,414 / 48,973 | 未上市 | 未上市 | 未上市 |
| 2026-10-02（周五，4 天） | 周度（周五） | 231,988 / 91,605 | 66,560 / 45,243 | 14,698 / 20,457 | 21,819 / 18,711 |
| 2026-10-05（周一，7 天） | 其他（周一） | 7,260 / 4,857 | 未上市 | 未上市 | 未上市 |
| 2026-10-07（周三，9 天） | 其他（周三） | 1,546 / 2,210 | 未上市 | 未上市 | 未上市 |
| 2026-10-09（周五，11 天） | 周度（周五） | 105,002 / 30,429 | 27,172 / 9,129 | 7,693 / 1,664 | 3,705 / 571 |
| 2026-10-16（周五，18 天） | 标准月度 | 677,964 / 63,307 | 142,221 / 22,556 | 33,692 / 4,598 | 76,714 / 3,953 |
| 2026-10-19（周一，21 天） | 其他（周一） | 0 / 2 | 未上市 | 未上市 | 未上市 |
| 2026-10-23（周五，25 天） | 周度（周五） | 57,030 / 13,521 | 12,871 / 2,450 | 3,011 / 586 | 2,469 / 308 |
| 2026-10-30（周五，32 天） | 周度（周五） | 71,455 / 15,692 | 13,700 / 4,176 | 3,070 / 275 | 1,664 / 307 |
| 2026-11-06（周五，39 天） | 周度（周五） | 573 / 2,979 | 509 / 1,304 | 58 / 172 | 138 / 78 |
| 2026-11-20（周五，53 天） | 标准月度 | 632,293 / 36,232 | 83,449 / 5,011 | 15,364 / 1,410 | 21,493 / 999 |
| 2026-12-18（周五，81 天） | 标准月度 | 919,720 / 34,414 | 104,114 / 2,074 | 24,668 / 809 | 未上市 |

### 2.2 ATM IV（按到期日）

【计算】与 `src/data_providers/iv_analytics.py` 同口径：取离快照现价最近的行权价，call 与 put 的 Cboe IV（>0）取均值。30、60 天常数期限值转引 `data/options/iv_summary_2026-09-27.csv`。

| 名字 | 10-16 | 10-23 | 10-30 | 11-06 | 11-20 | 12-18 | 30 天（转引） | 60 天（转引） | 30/60 天出处 |
|---|---|---|---|---|---|---|---|---|---|
| INTC | 63.9% | 72.4% | 73.9% | 73.2% | 71.6% | 69.3% | 73.3% | 70.9% | data/options/iv_summary_2026-09-27.csv:5 |
| NBIS | 70.5% | 74.5% | 75.9% | 79.4% | 84.4% | 84.7% | 75.4% | 84.5% | data/options/iv_summary_2026-09-27.csv:8 |
| LITE | 67.4% | 68.0% | 68.7% | 73.2% | 75.5% | 74.0% | 68.4% | 75.1% | data/options/iv_summary_2026-09-27.csv:6 |
| CBRS | 75.5% | 69.9% | 71.5% | 72.2% | 78.3% | 未上市 | 70.9% | 77.3% | data/options/iv_summary_2026-09-27.csv:2 |

### 2.3 价差水平（近月 10-16、次月 11-20，以及窗口内周度）

【计算】价差 = (ask − bid) ÷ 中间价。目标虚值 x 按 09-25 收盘取最近的挂牌行权价（与容量研究同口径）。“0–20% 中位”是 K/S 在 [1.00, 1.20] 且 bid > 0 的全部 call 的中位。

| 名字 | 到期 | x≈0% | x≈5% | x≈10% | x≈15% | x≈20% | 0–20% 中位价差 | 0–20% call OI | 0–20% call 量 |
|---|---|---|---|---|---|---|---|---|---|
| INTC | 10-16 标准月度（近月） | 3%（K123） | 4%（K129） | 3%（K135） | 4%（K141） | 14%（K148） | 3.4% | 99,317 | 28,215 |
| INTC | 10-23 周度（周五） | 2%（K123） | 3%（K129） | 3%（K135） | 3%（K141） | 5%（K148） | 3.0% | 8,494 | 2,900 |
| INTC | 10-30 周度（周五） | 2%（K123） | 2%（K129） | 2%（K135） | 3%（K141） | 5%（K148） | 2.6% | 29,663 | 8,037 |
| INTC | 11-06 周度（周五） | 7%（K123） | 8%（K129） | 3%（K135） | 9%（K141） | 15%（K148） | 4.3% | 149 | 602 |
| INTC | 11-20 标准月度（次月） | 1%（K125） | 1%（K130） | 2%（K135） | 2%（K140） | 2%（K150） | 1.8% | 104,632 | 10,309 |
| INTC | 12-18 标准月度 | 2%（K125） | 2%（K130） | 2%（K135） | 2%（K140） | 2%（K150） | 1.8% | 43,996 | 4,142 |
| NBIS | 10-16 标准月度（近月） | 15%（K237.5） | 2%（K250） | 10%（K260） | 4%（K275） | 9%（K285） | 5.0% | 19,096 | 8,776 |
| NBIS | 10-23 周度（周五） | 5%（K235） | 11%（K250） | 5%（K260） | 7%（K275） | 33%（K285） | 11.2% | 1,503 | 370 |
| NBIS | 10-30 周度（周五） | 6%（K235） | 11%（K250） | 24%（K260） | 16%（K275） | 12%（K285） | 16.4% | 1,385 | 365 |
| NBIS | 11-06 周度（周五） | 10%（K235） | 20%（K250） | 5%（K260） | 30%（K275） | 36%（K285） | 20.0% | 111 | 125 |
| NBIS | 11-20 标准月度（次月） | 5%（K240） | 4%（K250） | 4%（K260） | 6%（K270） | 16%（K280） | 4.5% | 6,429 | 1,328 |
| NBIS | 12-18 标准月度 | 6%（K240） | 4%（K250） | 3%（K260） | 11%（K270） | 5%（K280） | 5.3% | 9,151 | 286 |
| LITE | 10-16 标准月度（近月） | 3%（K940） | 5%（K990） | 3%（K1040） | 2%（K1080） | 4%（K1130） | 4.0% | 4,784 | 890 |
| LITE | 10-23 周度（周五） | 13%（K940） | 17%（K990） | 21%（K1035） | 31%（K1085） | 46%（K1130） | 19.5% | 337 | 62 |
| LITE | 10-30 周度（周五） | 9%（K940） | 15%（K990） | 20%（K1035） | 26%（K1085） | 26%（K1130） | 18.8% | 577 | 50 |
| LITE | 11-06 周度（周五） | 10%（K940） | 13%（K990） | 16%（K1035） | 21%（K1085） | 26%（K1130） | 16.1% | 17 | 10 |
| LITE | 11-20 标准月度（次月） | 5%（K940） | 8%（K990） | 7%（K1040） | 8%（K1080） | 11%（K1120） | 7.8% | 961 | 99 |
| LITE | 12-18 标准月度 | 8%（K940） | 10%（K990） | 10%（K1040） | 11%（K1080） | 12%（K1120） | 9.7% | 1,429 | 109 |
| CBRS | 10-16 标准月度（近月） | 25%（K207.5） | 31%（K217.5） | 33%（K227.5） | 24%（K240） | 15%（K250） | 24.0% | 4,154 | 924 |
| CBRS | 10-23 周度（周五） | 35%（K207.5） | 46%（K217.5） | 45%（K227.5） | 41%（K240） | 38%（K250） | 38.6% | 405 | 50 |
| CBRS | 10-30 周度（周五） | 31%（K207.5） | 35%（K217.5） | 36%（K227.5） | 24%（K240） | 59%（K250） | 33.0% | 359 | 127 |
| CBRS | 11-06 周度（周五） | 36%（K207.5） | 32%（K217.5） | 45%（K227.5） | 56%（K240） | 72%（K250） | 37.5% | 4 | 20 |
| CBRS | 11-20 标准月度（次月） | 22%（K210） | 16%（K220） | 17%（K230） | 13%（K240） | 8%（K250） | 16.3% | 1,419 | 153 |

- 【转引】现行草案的价差闸门是 (ask − bid) ÷ 中间价 ≤ 10%（research/STRATEGY_OPTION_SELLING.md:506）。
- 明细（含 bid、ask、OI、量、IV、delta）：`facts_option_spreads.csv`；每个到期的汇总：`facts_option_expiries.csv`。

### 2.4 覆盖张数相对未平仓量

【计算】覆盖张数 ÷ 该到期 0–20% 虚值 call 的合计 OI。只是量级；闸门按签字行权价单独计算。

| 名字 | 张数 20% / 30% | 10-23：OI；20% / 30% | 10-30：同左 | 11-06：同左 | 11-20：同左 |
|---|---|---|---|---|---|
| INTC | 2,721 / 4,082 | 8,494；32.0% / 48.1% | 29,663；9.2% / 13.8% | 149；1826.2% / 2739.6% | 104,632；2.6% / 3.9% |
| NBIS | 341 / 512 | 1,503；22.7% / 34.1% | 1,385；24.6% / 37.0% | 111；307.2% / 461.3% | 6,429；5.3% / 8.0% |
| LITE | 34 / 52 | 337；10.1% / 15.4% | 577；5.9% / 9.0% | 17；200.0% / 305.9% | 961；3.5% / 5.4% |
| CBRS | 42 / 63 | 405；10.4% / 15.6% | 359；11.7% / 17.5% | 4；1050.0% / 1575.0% | 1,419；3.0% / 4.4% |

## 3. 日历

### 3.1 下一次财报（四只均为估算）

| 名字 | 估算日与时段 | 反应日 | CSV 标注 | 去年同季 + 364 天 | 此前同季公布日 | 出处 |
|---|---|---|---|---|---|---|
| INTC | 2026-10-22（周四）AMC | 2026-10-23 | yfinance(estimate, unconfirmed) | 2025-10-23 + 364 = 2026-10-22 | 2023-10-26、2024-10-31、2025-10-23 | data/earnings_dates.csv:111 |
| NBIS | 2026-11-10（周二）BMO | 2026-11-10 | yfinance(estimate, unconfirmed) | 2025-11-11 + 364 = 2026-11-10 | 2025-11-11 | data/earnings_dates.csv:215 |
| LITE | 2026-11-05（周四）AMC | 2026-11-06 | yfinance(estimate, unconfirmed) | 2025-11-04 + 364 = 2026-11-03 | 2023-11-08、2024-11-07、2025-11-04 | data/earnings_dates.csv:157 |
| CBRS | 2026-11-10（周二）AMC | 2026-11-11 | yfinance(estimate, unconfirmed) | 无（上市后 2 次） | 无 | data/earnings_dates.csv:4 |

- 【转引】LITE 备选日期：“11-05（估算，另有 11-03）”（research/STRATEGY_OPTION_SELLING.md:897）。
- 【转引】CBRS 备选日期：“11-10（估算，另有 12-02）”（research/STRATEGY_OPTION_SELLING.md:899）。
- 【转引】CBRS 财报日在 D 报告中标为“11-10 估算（疑与解禁日混淆）”（research/RESEARCH_FINDINGS.md:291）。
- 【转引】STRATEGY 要求 10 月第一周按公司公告复核估算日（research/STRATEGY_OPTION_SELLING.md:938）。本任务没有检索公司 IR 页面，截至 09-28 未核到任何一家公告。

【计算】到期窗口是否含下一次财报反应日（按估算日；AMC 的反应日为次一交易日）。括号内是反应日到到期日的日历天数，负数表示财报在到期后。STRATEGY §6.4 条件②把“估计日期落在到期日前后 7 天内”也算跨财报。

| 名字 | 10-16 | 10-23 | 10-30 | 11-06 | 11-20 | 12-18 |
|---|---|---|---|---|---|---|
| INTC | 不含（-7） | 含（+0） | 含（+7） | 含（+14） | 含（+28） | 含（+56） |
| NBIS | 不含（-25） | 不含（-18） | 不含（-11） | 不含（-4） | 含（+10） | 含（+38） |
| LITE | 不含（-21） | 不含（-14） | 不含（-7） | 含（+0） | 含（+14） | 含（+42） |
| CBRS | 不含（-26） | 不含（-19） | 不含（-12） | 不含（-5） | 含（+9） | 含（+37） |

### 3.2 其他事件（2026-09-28 至 2026-12-31）

| 日期 | 对象 | 事件 | 状态 | 出处 |
|---|---|---|---|---|
| 2026-09-30 | CBRS | 提前解禁约 1,940 万股（6:00 a.m. ET） | 招股书 | 424B4 第 190、193、203 页；research/STRATEGY_OPTION_SELLING.md:915 |
| 2026-10-14 | CBRS | 提前解禁约 1,940 万股（6:00 a.m. ET） | 招股书 | 424B4 第 190、193、203 页；research/STRATEGY_OPTION_SELLING.md:917 |
| 2026-10-16 | ALL | 标准月度期权到期（第三个周五） | 规则 | research/STRATEGY_OPTION_SELLING.md:1250；data/options/chains/<T>_2026-09-27.parquet |
| 2026-10-28 | ALL | FOMC 会议 October 27-28（第二天为声明日） | 美联储公布 | data/sources/2026-09-28/federalreserve_fomccalendars.htm |
| 2026-10-28 | CBRS | 提前解禁约 1,940 万股（6:00 a.m. ET） | 招股书 | 424B4 第 190、193、203 页；research/STRATEGY_OPTION_SELLING.md:922 |
| 2026-11-01 | ALL | 美国夏令时结束（新加坡时间 = 美东 + 13 小时，至 2027-03-13） | 规则 | research/STRATEGY_OPTION_SELLING.md:924 |
| 2026-11-10 | CBRS | 剩余锁定股解禁（锁定期结束；Q3 财报后第 2 个交易日 6:00 a.m. ET 若更早则提前） | 招股书（日期为推算） | 424B4 第 190、201 页；S-1/A 附件 1.1 Exhibit A；research/STRATEGY_OPTION_SELLING.md:926 |
| 2026-11-20 | ALL | 标准月度期权到期（第三个周五） | 规则 | research/STRATEGY_OPTION_SELLING.md:1250；data/options/chains/<T>_2026-09-27.parquet |
| 2026-11-26 | ALL | 美股休市：Thanksgiving Day | 交易所公布 | https://www.nyse.com/markets/hours-calendars（取回 2026-09-28T07:15:36+00:00，本地 data/cc_overvalued/raw/web/nyse_hours-cale… |
| 2026-11-27 | ALL | 美股半日交易：股票 13:00 ET 收盘，合格期权 13:15 ET | 交易所公布 | https://www.nyse.com/markets/hours-calendars（取回 2026-09-28T07:15:36+00:00） |
| 2026-12-09 | ALL | FOMC 会议 December 8-9（第二天为声明日） | 美联储公布 | data/sources/2026-09-28/federalreserve_fomccalendars.htm |
| 2026-12-18 | ALL | 标准月度期权到期（第三个周五） | 规则 | research/STRATEGY_OPTION_SELLING.md:1250；data/options/chains/<T>_2026-09-27.parquet |
| 2026-12-24 | ALL | 美股半日交易：股票 13:00 ET 收盘，合格期权 13:15 ET | 交易所公布 | https://www.nyse.com/markets/hours-calendars（取回 2026-09-28T07:15:36+00:00） |
| 2026-12-25 | ALL | 美股休市：Christmas Day | 交易所公布 | https://www.nyse.com/markets/hours-calendars（取回 2026-09-28T07:15:36+00:00，本地 data/cc_overvalued/raw/web/nyse_hours-cale… |

- 【事实】除息：四只都没有派息安排，期权窗口内没有除息日。原文（SEC EDGAR）：
  - INTC，8-K 附件 99.1（2024-08-01 Q2 2024 业绩稿）要点：“Suspending dividend starting in the fourth quarter of 2024.”（https://www.sec.gov/Archives/edgar/data/50863/000005086324000122/q224_earningsrelease.htm，取回 2026-09-28T07:09:00+00:00）
  - INTC，8-K 附件 99.1 Q3 2024 Dividend 段：“declared a quarterly dividend of $0.125 per share on the company’s common stock, which will be payable Sept. 1, 2024, to shareholders of record as of Aug. 7, 2024.”（https://www.sec.gov/Archives/edgar/data/50863/000005086324000122/q224_earningsrelease.htm，取回 2026-09-28T07:09:00+00:00）
  - INTC，10-K FY2025 流动性讨论：“The increase in cash provided by financing activities in 2025 compared to 2024 was primarily due to higher accelerated funds received from the U.S. government that we attributed for accounting purposes to comm…rom private sales of our common stock to Nvidia and Softbank Group, the absence of dividend payments, and proceeds from the sale of Mobileye shares, in each case in 2025 as compared to 2024.”（https://www.sec.gov/Archives/edgar/data/50863/000005086326000011/intc-20251227.htm，取回 2026-09-28T07:10:06+00:00）
  - INTC，10-K FY2025 现金流量表（2025 / 2024 / 2023，百万美元）：“Payment of dividends to stockholders — ( 1,599 ) ( 3,088 )”（https://www.sec.gov/Archives/edgar/data/50863/000005086326000011/intc-20251227.htm，取回 2026-09-28T07:10:06+00:00）
  - LITE，10-K FY2026（2026-08-17 提交）第 5 项：“We do not expect to pay cash dividends on our common stock in the foreseeable future.”（https://www.sec.gov/Archives/edgar/data/1633978/000162828026057358/lite-20260627.htm，取回 2026-09-28T07:10:18+00:00）
  - NBIS，20-F FY2025（2026-04-30 提交）第 8 项 Dividends：“We do not have any present plan to pay cash dividends on our shares in the near term.”（https://www.sec.gov/Archives/edgar/data/1513845/000110465926052948/nbis-20251231x20f.htm，取回 2026-09-28T07:10:19+00:00）
  - NBIS，20-F FY2025 股份支付附注：“The Group did not declare any dividends with respect to 2023, 2024 or 2025.”（https://www.sec.gov/Archives/edgar/data/1513845/000110465926052948/nbis-20251231x20f.htm，取回 2026-09-28T07:10:19+00:00）
  - CBRS，424B4 招股书第 82 页：“DIVIDEND POLICY We have never declared or paid any cash dividends on our capital stock.”（https://www.sec.gov/Archives/edgar/data/2021728/000162828026035214/cerebras-424b4.htm，取回 2026-09-28T07:07:41+00:00）
  - CBRS，10-Q 2026Q2 风险因素：“We have never declared or paid any cash dividends on shares of our capital stock.”（https://www.sec.gov/Archives/edgar/data/2021728/000162828026056357/cbrs-20260630.htm，取回 2026-09-28T07:10:38+00:00）
  - INTC，XBRL companyfacts：“us-gaap:PaymentsOfDividendsCommonStock（美元）：2024-12-29→2025-03-29 = 0（10-Q 2025-04-25）；2024-12-29→2025-06-28 = 0（10-Q 2025-07-24）；2024-12-29→2025-09-27 = 0（10-Q 2025-11-06）；2024-12-29→2025-12-27 = 0（10-K 2026-01-23）；2026 年起的期间条目数 = 0”（https://data.sec.gov/api/xbrl/companyfacts/CIK0000050863.json，取回 2026-09-28T07:09:12+00:00）
  - 本地数据：`data/aux/dividends.csv` 只有 INTC 的历史除息，没有 NBIS、LITE、CBRS。
- 【计算】核对：2026 年两次 FOMC 与 STRATEGY §12.4 一致（research/STRATEGY_OPTION_SELLING.md:921；research/STRATEGY_OPTION_SELLING.md:933）。
- 【事实】半日交易日合格期权 13:15 ET 收盘（NYSE 页面脚注）。STRATEGY 附录 F 的期权单撤单时点 12:55 是设计值（research/STRATEGY_OPTION_SELLING.md:1143）。
- 【事实】INTC 核实结果：8-K 写的是“Suspending dividend starting in the fourth quarter of 2024”。最后一次除息日 2024-08-07，每股 0.125 美元（data/aux/dividends.csv:28；8-K 原文：declared a quarterly dividend of $0.125 per share on the company’s common stock, which will be payable Sept. 1, 2024, to shareholders of record as of Aug. 7, 2024.）。
- 【推论】任务文字“自 2024 年底暂停”方向对；准确说法是 2024 年第四季度起不再派息，最后一次派息在 2024 年 9 月。
- 2027 年的休市、半日交易、FOMC 与标准到期见 `facts_calendar.csv`。假日来源：https://www.nyse.com/markets/hours-calendars（取回 2026-09-28T07:15:36+00:00，本地 data/cc_overvalued/raw/web/nyse_hours-calendars.html）。

## 4. 已有研究中与四只相关的结论（只转引）

【转引】数字原样摘自已有文件，口径写在“口径”列。没有新算。Phase A 表从 CSV 逐格读取。

### 4.1 覆盖范围

| 研究 | INTC | NBIS | LITE | CBRS |
|---|---|---|---|---|
| Phase A 价格统计（2015 起） | 有 | 有（2024-10 上市，单一路径） | 有 | 无可用样本（2026-05 上市） |
| B-1 真实 bid 回测（DoltHub） | 有 | 无 | 有 | 无 |
| B-2 预注册检验 | 有（0/4） | 无 | 无 | 无 |
| 执行研究（CC 对 GTD） | 有 | 无 | 有 | 无 |
| 容量研究（09-25 快照） | 有 | 有 | 有 | 有 |
| E 估值报告 | 分位法无统计意义 | 分位法无统计意义 | 可做（有效样本约 15 个月） | 分位法无统计意义 |

出处：research/RESEARCH_FINDINGS.md:332；research/STRATEGY_OPTION_SELLING.md:162；research/phaseA/E_valuation_methods.md:12；LITE“有效样本约 15 个月”见 research/phaseA/E_valuation_methods.md:143；执行研究覆盖 INTC、LITE 见 research/strategy/T_trim_execution.md:43、research/strategy/T_trim_execution.md:45。

### 4.2 Phase A 盈亏平衡（x=10%）

【转引】口径：Phase A 无条件卖 call，x=10%，BE 为月化盈亏平衡权利金（占股价）；R0 等回落买回，R1 到期立即买回；cc = complete-case，删失 = 计入未满一年起点并按 2026-09-25 盯市。BE/BS 判据：≤1.0 可达，1.0–1.5 待检验，>1.5 不可达。

| 名字 | T | 起点数 | 被行权概率 | R0 BE（cc，非重叠） | R0 BE（删失，非重叠） | R1 BE（cc） | R1 BE（删失） | BS(RV63) 参考权利金 | 一年内回到 K（cc） | 一年内回到 K（KM） | 可达性（cc） | 可达性（删失） | 出处 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| INTC | 21 | 2174 | 19.04% | 3.07% | 9.43% | 1.37% | 4.11% | 1.90% | 93.14% | 80.90% | 不可达 | 不可达 | research/phaseA/B_breach_reentry_censor.csv:43（x=0.10，T=21） |
| INTC | 42 | 2153 | 29.91% | 0.65% | 7.49% | 1.01% | 4.24% | 1.80% | 96.49% | 84.08% | 可达 | 不可达 | research/phaseA/B_breach_reentry_censor.csv:48（x=0.10，T=42） |
| NBIS | 21 | 403 | 50.62% | 250.56% | 104.02% | 79.05% | 40.41% | 8.67% | 18.52% | 49.58% | 不可达 | 不可达 | research/phaseA/B_breach_reentry_censor.csv:63（x=0.10，T=21） |
| NBIS | 42 | 382 | 61.52% | 216.64% | 87.20% | 88.08% | 43.20% | 6.79% | 0.00% | 30.40% | 不可达 | 不可达 | research/phaseA/B_breach_reentry_censor.csv:68（x=0.10，T=42） |
| LITE | 21 | 2174 | 31.09% | 50.14% | 55.37% | 9.63% | 12.38% | 2.92% | 74.72% | 68.24% | 不可达 | 不可达 | research/phaseA/B_breach_reentry_censor.csv:73（x=0.10，T=21） |
| LITE | 42 | 2153 | 39.90% | 24.93% | 33.66% | 9.78% | 13.72% | 2.61% | 80.06% | 68.94% | 不可达 | 不可达 | research/phaseA/B_breach_reentry_censor.csv:78（x=0.10，T=42） |

- 【转引】CBRS T=21 起点数：12（complete-case 无样本）（research/phaseA/B_breach_reentry_censor.csv:83（x=0.10，T=21））。
- 【转引】CBRS T=21 行权事件：3（research/phaseA/B_breach_reentry_censor.csv:83（x=0.10，T=21））。
- 【转引】CBRS T=42 起点数：0（complete-case 无样本）（research/phaseA/B_breach_reentry_censor.csv:88（x=0.10，T=42））。
- 【转引】CBRS：删失口径下 CBRS 有少量起点，事件太少，不分级（research/RESEARCH_FINDINGS.md:191）。
- 【转引】NBIS：CRWV/NBIS/CBRS 为单一路径（CBRS 无样本），不可外推（research/RESEARCH_FINDINGS.md:180）。

### 4.3 B-1 真实 bid 无条件

口径：x=10%，DoltHub 真实 bid，相对持有的每期总超额（含权利金），终点为到期后 252 个交易日；删失列计入 2025-08 之后未满一年的起点。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 约 30 天 | n（起点） 950 (1185)；P(行权) 22%；E[权 bid] 1.25%；R0 E[tot] −5.19%；R0 95% CI [−21.2%, 2.5%]；R0 删失 −14.71%；R1 E[tot] −0.87%；R1 95% CI [−2.6%, 0.3%]；R1 删失 −4.62% | research/phaseB/PHASE_B1_SUMMARY.md:47 |
| INTC | 约 60 天 | n（起点） 692 (867)；P(行权) 33%；E[权 bid] 2.40%；R0 E[tot] −8.45%；R0 95% CI [−31.4%, 3.5%]；R0 删失 −28.08%；R1 E[tot] −2.35%；R1 95% CI [−7.9%, 0.4%]；R1 删失 −10.28% | research/phaseB/PHASE_B1_SUMMARY.md:59 |
| LITE | 约 30 天 | n（起点） 876 (1088)；P(行权) 34%；E[权 bid] 1.81%；R0 E[tot] −93.47%；R0 95% CI [−240.3%, 4.0%]；R0 删失 −90.96%；R1 E[tot] −18.33%；R1 95% CI [−44.3%, −0.2%]；R1 删失 −20.08% | research/phaseB/PHASE_B1_SUMMARY.md:48 |
| LITE | 约 60 天 | n（起点） 582 (728)；P(行权) 44%；E[权 bid] 3.42%；R0 E[tot] −95.99%；R0 95% CI [−254.4%, 4.6%]；R0 删失 −112.10%；R1 E[tot] −34.09%；R1 95% CI [−78.8%, −2.4%]；R1 删失 −42.26% | research/phaseB/PHASE_B1_SUMMARY.md:60 |

### 4.4 B-1 事前“期权贵”定义

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| INTC | IV30/RV63 ≥ 1.2（R0 / R1） | +2.8% [1.5, 4.4] / −1.3% | x=10%，30 天，bid | research/RESEARCH_FINDINGS.md:468 |
| LITE | IV30/RV63 ≥ 1.2（R0 / R1） | −96.8% / −20.5% | x=10%，30 天，bid | research/RESEARCH_FINDINGS.md:468 |
| INTC | IV 百分位 ≥ 80（R0 / R1） | +2.9% [2.0, 3.7] / −0.4% | x=10%，30 天，bid | research/RESEARCH_FINDINGS.md:469 |
| LITE | IV 百分位 ≥ 80（R0 / R1） | −139.8% / −40.2% | x=10%，30 天，bid | research/RESEARCH_FINDINGS.md:469 |
| INTC | IV 百分位 ≥ 80，60 天（R0） | +5.5% [3.5, 7.3]，含 2025–26 截尾 −2.1% / — | x=10%，60 天，bid | research/RESEARCH_FINDINGS.md:470 |

### 4.5 B-1 逐只判定

口径：用户标准：slice 总回报 ≥ 持有不动。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | R0 / R1 / 说明 | 有条件通过，唯一候选 / 不通过 / R0 + IV 百分位 ≥80/90 + 60 天；约 30% 收益来自回落买回；含 2025-04 后 6.8 倍行情转负 | research/RESEARCH_FINDINGS.md:498 |
| LITE | R0 / R1 / 说明 | 不通过，无可执行触发 / 不通过 / 触发把被行权率从 35% 抬到 51% | research/RESEARCH_FINDINGS.md:499 |

### 4.6 B-1 稳健层

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| INTC | 稳健层通过数 | INTC R0 35/200 | n≥100、≥12 个季度、含 2025–26 截尾均值 ≥0 | research/RESEARCH_FINDINGS.md:478 |
| LITE | 稳健层通过数 | LITE 0/169 | 同上 | research/RESEARCH_FINDINGS.md:478 |

### 4.7 B-1 样本外

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| INTC | ≤2022 选最优、2023 起测 | 只有 INTC R0 通过（+6.92% [3.9, 9.3]，截尾 −1.31%） | 样本外 | research/RESEARCH_FINDINGS.md:479 |
| LITE | ≤2022 选最优、2023 起测 | LITE −391%/−155% | 样本外，R0/R1 | research/RESEARCH_FINDINGS.md:479 |

### 4.8 B-1 财报分层

口径：x=10%，30 天。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 跨财报 / 不跨（R0） | INTC 跨财报起点 R0 +2.4%、不跨 −9.0% | research/RESEARCH_FINDINGS.md:488 |
| LITE | 跨财报 / 不跨（R0） | LITE 跨财报 −140%（不跨 −67%） | research/RESEARCH_FINDINGS.md:488 |

### 4.9 B-1 权利金水平

口径：同日同合约。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC、LITE | 中间价 ÷ BS(RV63) 中位 | INTC 0.81、LITE 1.05 | research/RESEARCH_FINDINGS.md:449 |

### 4.10 B-1 信号层

口径：2019–26，波动率点。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC、LITE | 30 天 IV 减未来 21 日 RV 均值（NVDA/GOOGL/MU/INTC/LITE） | +0.0/+0.4/−1.8/−3.6/+0.3 | research/RESEARCH_FINDINGS.md:482 |

### 4.11 定价项

口径：ATM 30 天 IV 与随后已实现波动。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC、LITE | 财报窗口外事后溢价 | INTC −3.8、LITE −1.2 个点 | research/STRATEGY_OPTION_SELLING.md:151 |

### 4.12 B-2 预注册

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| INTC | 判定 | 不通过（0/4） | 预注册写定后未改；SHA-256 见 PREREGISTRATION.sha256 | research/RESEARCH_FINDINGS.md:515 |
| INTC | C1：全期 slice 超额总回报 > 0（H1，扣成本、计利息股息、末日盯市） | −34.27% V0，年化 −3.00 pp，末日相对财富 W 0.835；22 笔，被行权 7 笔（含提前行权 2 笔） | 通过：否 | research/RESEARCH_FINDINGS.md:519 |
| INTC | C2：交易级块 bootstrap P(累计超额 > 0) ≥ 0.90 | 0.348（块长 1–6 笔：0.332–0.374） | 通过：否 | research/RESEARCH_FINDINGS.md:520 |
| INTC | C3：全网格 SPA p < 0.10 且 PBO < 0.5 | 460 个规格；SPA p 0.453、White RC p 0.660；所有变体最小 p 约 0.11–0.13；PBO 0.194 | 通过：否 | research/RESEARCH_FINDINGS.md:521 |
| INTC | C4：同业至少一半超额 > 0 且中位 > 0 | 11 只可检验（MRVL 无数据）：1/11 为正（NXPI +57.2%），中位 −279.04% V0 | 通过：否 | research/RESEARCH_FINDINGS.md:522 |
| INTC | H1 规格与结果 | IV 百分位 ≥80，+10%，60 天，等回落；笔数 22；被行权 7；累计超额 −34.27 % V0；年化 −3.00 pp；P(>0) 0.348；2025-04-08 后段 −57.67 | 2020-02-05 → 2026-09-25，顺序执行，按 bid，计成本利息股息，末日盯市 | research/RESEARCH_FINDINGS.md:528 |
| INTC | H1-R1（立即买回） | 累计超额 −79.34 % V0；年化 −7.84 pp | 同上 | research/RESEARCH_FINDINGS.md:529 |
| INTC | 最大单笔 | 第 22 笔 2026-03-06 在股价 43.42 时卖出 K=49 的 call（bid 0.83），04-24 在 82.54 被行权 | H1 逐笔 | research/RESEARCH_FINDINGS.md:538 |

### 4.13 B-2 当前状态

口径：F_intc_status.json 字段 iv30、iv30_pct_252obs、H1_trigger、iv30_needed_next_day_for_pct80。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 信号日 2026-09-25 | IV30 0.7279；252 观测百分位 63.5；H1 触发 False；次日需 IV30 > 0.8166 才到 80 分位 | research/phaseB2/F_intc_status.json |

### 4.14 B-2 组合层

口径：H1，2020-02 至 2026-09。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 按当前 13F 股数 25% 回测 | 全期少赚约 785 万美元，约为 13F 申报总市值（06-30）的 0.5% | research/STRATEGY_OPTION_SELLING.md:86 |

### 4.15 删失口径

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| ALL | 定义 | 删失盯市 BE：终点截到 2026-09-25；到那天仍未回补的，现金按 K 计，与持有的差额按当天收盘盯市 | B_censoring.md §2 | research/phaseA/B_censoring.md:13 |
| ALL | 方向 | 所以不能写“删失口径一律更负”。风险表述按格子取最不利值：BE 取两者较大，回补概率取两者较小。 | B_censoring.md §4 | research/phaseA/B_censoring.md:57 |
| INTC | KM 尾部样本 | 252 日时仍在风险集的事件很少（INTC T21 21 个、T42 17 个） | 局限 | research/phaseA/B_censoring.md:18 |

### 4.16 删失口径（B-1 真实 bid）

口径：x=10%，按 bid。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 30d：P(回K) cc / KM；未回补/行权；R0 cc→删失；R1 cc→删失 | 88.3% [162] / 71.3%；88/265；-5.19% → -14.71%；-0.87% → -4.62% | research/phaseA/B_censoring.md:90 |
| INTC | 60d：P(回K) cc / KM；未回补/行权；R0 cc→删失；R1 cc→删失 | 87.4% [182] / 67.4%；110/287；-8.45% → -28.08%；-2.35% → -10.28% | research/phaseA/B_censoring.md:91 |
| LITE | 30d：P(回K) cc / KM；未回补/行权；R0 cc→删失；R1 cc→删失 | 63.4% [257] / 56.9%；157/372；-93.47% → -90.96%；-18.33% → -20.08% | research/phaseA/B_censoring.md:92 |
| LITE | 60d：P(回K) cc / KM；未回补/行权；R0 cc→删失；R1 cc→删失 | 70.4% [213] / 54.7%；149/321；-95.99% → -112.10%；-34.09% → -42.26% | research/phaseA/B_censoring.md:93 |

### 4.17 执行研究

口径：CC = 备兑 call，LMT = GTD 限价单（期内触及 K 即卖）；到期时点；x ∈ {8,10,15}%，30/60 天。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | INTC 结论 | INTC 一律 LMT：6 个组合 CC−LMT 全为负（-0.59% ~ -1.56%），非重叠多相位 6/6 为负 | research/strategy/T_trim_execution.md:14 |

### 4.18 执行研究（执行概率）

口径：T_trim_execution.md §1。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 30 天 x=10% | n 1185；实际虚值 10.0%；bid 权利金 1.78%；P(LMT) 45.1%；P(CC) 22.4%；回落占比 22.7% | research/strategy/T_trim_execution.md:43 |
| INTC | 60 天 x=10% | n 867；实际虚值 10.0%；bid 权利金 3.19%；P(LMT) 63.3%；P(CC) 33.1%；回落占比 30.2% | research/strategy/T_trim_execution.md:44 |
| LITE | 30 天 x=10% | n 1088；实际虚值 9.9%；bid 权利金 2.65%；P(LMT) 56.9%；P(CC) 34.2%；回落占比 22.7% | research/strategy/T_trim_execution.md:45 |
| LITE | 60 天 x=10% | n 728；实际虚值 9.9%；bid 权利金 4.69%；P(LMT) 68.4%；P(CC) 44.1%；回落占比 24.3% | research/strategy/T_trim_execution.md:46 |

### 4.19 执行研究（CC − LMT，到期时点）

口径：每 1 元初始持仓的差，季度块 bootstrap 95% CI。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 30 天 x=10% 全样本 | -0.65% [-1.35, -0.01] | research/strategy/T_trim_execution.md:70 |
| INTC | 60 天 x=10% 全样本 | -1.56% [-2.69, -0.48] | research/strategy/T_trim_execution.md:71 |
| LITE | 30 天 x=10% 全样本 | +0.08% [-1.12, +1.15] | research/strategy/T_trim_execution.md:72 |
| LITE | 60 天 x=10% 全样本 | +0.64% [-1.31, +2.47] | research/strategy/T_trim_execution.md:73 |

### 4.20 执行研究（分 regime）

口径：到期时点 CC−LMT。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | INTC 60 天 | INTC 60 天三档×五个 regime 共 15 格中 15 格为负 | research/strategy/T_trim_execution.md:190 |

### 4.21 执行研究（合格区）

口径：CC − LMT。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| LITE | 60 天 x=8–10% 不跨财报 | NVDA/MU/LITE（+1.11% ~ +1.51%，CI 下限 -1.35% ~ -0.12%），MU/LITE 的正值集中在 2025–26 | research/strategy/T_trim_execution.md:14 |

### 4.22 策略文档 §4.2

口径：仅当保留 call 替代。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 备兑 call 替代资格 | 否：条件③，限价单在 6/6 个组合里占优；B-2 未通过 | research/STRATEGY_OPTION_SELLING.md:344 |
| NBIS | 备兑 call 替代资格 | 否：条件⑤（无历史证据） | research/STRATEGY_OPTION_SELLING.md:347 |
| LITE | 备兑 call 替代资格 | 否：条件⑤；按合规合约单日上限 1–2 张 | research/STRATEGY_OPTION_SELLING.md:349 |
| CBRS | 备兑 call 替代资格 | 否：条件⑤；当前价差为中间价的 16.6%；解禁期内（§12.4），下单前须合规核对锁定协议 | research/STRATEGY_OPTION_SELLING.md:351 |

### 4.23 容量研究 T1（x=10%）

口径：单日上限 = floor(min(20% × 当日量, 10% × OI))；成交量只有 09-25 一天。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 汇总 | 需要合约 20/25/30%：2,721 / 3,402 / 4,082；30d 周度 10-30 单行权价 OI/量/上限/天数：2,970 / 823 / 164 / 21；60d 月度 11-20 单行权价 OI/量/spread/上限/天数：9,257 / 784 / 2% / 156 / 22；30–60d ±5% 区间 OI/量/上限/天数：90,554 / 13,230 / 2,646 / 2；25% 占区间 OI：3.8%；25% 股数 ÷ 63 日股票量中位：0.34% | research/strategy/K_capacity_state.md:33 |
| NBIS | 汇总 | 需要合约 20/25/30%：341 / 426 / 512；30d 周度 10-30 单行权价 OI/量/上限/天数：157 / 22 / 4 / 107；60d 月度 11-20 单行权价 OI/量/spread/上限/天数：1,262 / 870 / 4% / 126 / 4；30–60d ±5% 区间 OI/量/上限/天数：2,793 / 1,044 / 208 / 3；25% 占区间 OI：15.3%；25% 股数 ÷ 63 日股票量中位：0.24% | research/strategy/K_capacity_state.md:36 |
| LITE | 汇总 | 需要合约 20/25/30%：34 / 43 / 52；30d 周度 10-30 单行权价 OI/量/上限/天数：2 / 0 / 0 / ∞；60d 月度 11-20 单行权价 OI/量/spread/上限/天数：111 / 6 / 7% / 1 / 43；30–60d ±5% 区间 OI/量/上限/天数：800 / 98 / 19 / 3；25% 占区间 OI：5.4%；25% 股数 ÷ 63 日股票量中位：0.10% | research/strategy/K_capacity_state.md:38 |
| CBRS | 汇总 | 需要合约 20/25/30%：42 / 52 / 63；30d 周度 10-30 单行权价 OI/量/上限/天数：0 / 0 / 0 / ∞；60d 月度 11-20 单行权价 OI/量/spread/上限/天数：615 / 120 / 17% / 24 / 3；30–60d ±5% 区间 OI/量/上限/天数：1,180 / 180 / 36 / 2；25% 占区间 OI：4.4%；25% 股数 ÷ 63 日股票量中位：0.10% | research/strategy/K_capacity_state.md:40 |

### 4.24 容量研究 T4

口径：快照当日活跃度代理。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 09-25 股票量 ÷ 63 日中位；全链 call 当日量；全链 call OI | 0.97 / 237,820 / 2,928,782 | research/strategy/K_capacity_state.md:155 |
| NBIS | 09-25 股票量 ÷ 63 日中位；全链 call 当日量；全链 call OI | 0.63 / 57,095 / 640,125 | research/strategy/K_capacity_state.md:158 |
| LITE | 09-25 股票量 ÷ 63 日中位；全链 call 当日量；全链 call OI | 0.91 / 19,921 / 90,083 | research/strategy/K_capacity_state.md:160 |
| CBRS | 09-25 股票量 ÷ 63 日中位；全链 call 当日量；全链 call OI | 1.06 / 24,209 / 92,202 | research/strategy/K_capacity_state.md:162 |

### 4.25 容量研究结论

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| NBIS、LITE、CBRS | 10-30 周度 10% 虚值 OI | TSM 131、MU 121、NBIS 157、CRWV 62、LITE 2、CBRS 0 | OI < 200 | research/strategy/K_capacity_state.md:12 |
| CBRS | 11-20 月度 10% 虚值价差 | 9 只里有 8 只 spread/mid 在 2%–10%（CBRS 为 17%） |  | research/strategy/K_capacity_state.md:12 |
| CBRS | 半价差占现价 | 0.02%（NVDA）到 0.70%（CBRS） | 60 天、10% 价外、按 bid | research/strategy/K_capacity_state.md:15 |

### 4.26 策略文档 §6.5 按合规行权价的容量

口径：11-20 到期，按 13F 股数。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| LITE | P*=+8% 合规行权价；单日上限；减 10%；减 20%；P*=+10% | 1020、1040；2 张；17 张，9 天；34 张，17 天；K1040，1 张/日 | research/STRATEGY_OPTION_SELLING.md:518 |
| NBIS | P*=+8% 合规行权价；单日上限；减 10%；减 20%；P*=+10% | +8% 时有 K260；—；—；—；无；按条件⑤不用 | research/STRATEGY_OPTION_SELLING.md:521 |

### 4.27 E 报告

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| INTC、NBIS、CBRS | 估值过滤器 | 四只名字的估值过滤器没有统计意义：CBRS、CRWV、NBIS、INTC。 | E_valuation_methods.md §0 第 2 条 | research/phaseA/E_valuation_methods.md:12 |
| CBRS | 进入正式回测的前提 | CBRS 在 2026-11-09 解禁完成且一致预期历史 ≥120 个交易日之前不进正式回测。 | 同上 | research/phaseA/E_valuation_methods.md:12 |
| INTC、NBIS、CBRS | 为何不做分位回测 | 权重不小，但分位法对它们没有统计意义，所以 Phase B 不在它们上面做分位回测 | E_valuation_methods.md | research/phaseA/E_valuation_methods.md:145 |

### 4.28 E 报告（RF §5 摘要）

口径：RF §5 表。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 主指标；窗口；同业；陷阱；可行性 | EV / NTM Sales（自建 EV）；252 日，仅 2026-01 起有效；对 TSM 及同业池，作否决；反转股上估值腿无效；低，只作否决 | research/RESEARCH_FINDINGS.md:317 |
| NBIS | 主指标；窗口；同业；陷阱；可行性 | EV / NTM Sales；252 日，去趋势；CRWV/IREN；有效样本 <20 个不重叠月；低，只作否决 | research/RESEARCH_FINDINGS.md:319 |
| LITE | 主指标；窗口；同业；陷阱；可行性 | P / NTM 非 GAAP EPS；252 日，仅 NTM EPS ≥ 2 美元的日期；COHR/FN/CIEN/CRDO；2023–24 盈利归零段方向反；中 | research/RESEARCH_FINDINGS.md:316 |
| CBRS | 主指标；窗口；同业；陷阱；可行性 | EV / NTM Sales；IPO 锚（M > M_IPO）；8 家截面回归残差；95 个交易日含发行价发现；极低 | research/RESEARCH_FINDINGS.md:320 |

### 4.29 策略文档 §12.1（09-25 快照）

口径：单日快照。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 期权贵不贵 | IV30 73.3%；RV63 75.4%；IV/RV63 0.97；RV20 70.4%；IV/RV20 1.04；IV30 含财报 是；IV 自身百分位 63；25Δ put−call −6.9 | research/STRATEGY_OPTION_SELLING.md:874 |
| NBIS | 期权贵不贵 | IV30 75.4%；RV63 133.0%；IV/RV63 0.57；RV20 66.9%；IV/RV20 1.13；IV30 含财报 否；IV 自身百分位 无历史；25Δ put−call −3.9 | research/STRATEGY_OPTION_SELLING.md:877 |
| LITE | 期权贵不贵 | IV30 68.4%；RV63 96.6%；IV/RV63 0.71；RV20 78.8%；IV/RV20 0.87；IV30 含财报 否；IV 自身百分位 4；25Δ put−call −0.6 | research/STRATEGY_OPTION_SELLING.md:879 |
| CBRS | 期权贵不贵 | IV30 70.9%；RV63 111.4%；IV/RV63 0.64；RV20 67.5%；IV/RV20 1.05；IV30 含财报 否；IV 自身百分位 无历史；25Δ put−call −4.3 | research/STRATEGY_OPTION_SELLING.md:881 |

### 4.30 策略文档 §12.2（09-25 快照）

口径：单日快照。

| 名字 | 指标 | 数值 | 出处 |
|---|---|---|---|
| INTC | 事件与可卖性 | 现价 123.00；下一次财报 10-22（估算）；下一次除息 无（2024-08 起停派）；11-20 最接近 10% 虚值 call bid/现价 7.81%；现在能否用 call（现行草案口径） 否（条件②③） | research/STRATEGY_OPTION_SELLING.md:892 |
| NBIS | 事件与可卖性 | 现价 237.33；下一次财报 11-10（估算）；下一次除息 无；11-20 最接近 10% 虚值 call bid/现价 9.59%；现在能否用 call（现行草案口径） 否（条件②⑤） | research/STRATEGY_OPTION_SELLING.md:895 |
| LITE | 事件与可卖性 | 现价 941.65；下一次财报 11-05（估算，另有 11-03）；下一次除息 无；11-20 最接近 10% 虚值 call bid/现价 7.92%；现在能否用 call（现行草案口径） 否（条件②⑤） | research/STRATEGY_OPTION_SELLING.md:897 |
| CBRS | 事件与可卖性 | 现价 206.75；下一次财报 11-10（估算，另有 12-02）；下一次除息 无；11-20 最接近 10% 虚值 call bid/现价 7.75%；现在能否用 call（现行草案口径） 否（条件②⑤） | research/STRATEGY_OPTION_SELLING.md:899 |

### 4.31 DoltHub 报价面板

| 名字 | 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|---|
| INTC | 覆盖 | 12,310 行；2019-02-08 → 2026-09-25；1,231 个报价日；x ∈ {8%、10%、12%、15%、20%}；目标期限 30、60 天 | 按 x 与目标期限每日挑一张 call；只读 | data/options/premium_panel_dolthub.csv |
| LITE | 覆盖 | 12,170 行；2019-05-24 → 2026-09-25；1,217 个报价日；x ∈ {8%、10%、12%、15%、20%}；目标期限 30、60 天 | 按 x 与目标期限每日挑一张 call；只读 | data/options/premium_panel_dolthub.csv |
| NBIS | 覆盖 | 无（面板不含该代码） |  | data/options/premium_panel_dolthub.csv |
| CBRS | 覆盖 | 无（面板不含该代码） |  | data/options/premium_panel_dolthub.csv |

## 5. IB 与 OCC 相关规则（转引 STRATEGY v5.1 与容量研究）

【转引】原文整行摘出。“状态”列沿用原文的核实标注。现行草案的规则是为“减仓执行”写的；用于本任务前要逐条再确认。

| 主题 | 原文 | 状态 | 出处 |
|---|---|---|---|
| 保证金 | 8. 保证金：股票已全额持有时，IB 现金账户对备兑 call 不需额外保证金（IB 规则为 "Stock paid in full"）；保证金账户初始要求为 max(call 价值, 多头股票初始保证金)。基金实际适用的券商内部保证金可能更高，以 IB 账户显示为准。 | 已核实（IB 页面，经容量研究） | research/STRATEGY_OPTION_SELLING.md:1215 |
| 保证金 | IB 备兑 call 的保证金；**已核实**；保证金账户：初始/RegT = Max(Call Value, Long Stock Initial Margin)；维持 = MAX[ITM amount + Margin(long stock evaluated at min(mark, strike)), min(stock value, max(call value, long stock margin))]。现金/IRA 账户："Stock paid in full or None"（[IB US 期权保… | 已核实 | research/strategy/K_capacity_state.md:210 |
| 期权权限 | IB Level 1 期权权限允许备兑 call；已核实；IB | 已核实 | research/STRATEGY_OPTION_SELLING.md:1252 |
| 持股要求 | call 失去覆盖（股票被出借、被另行卖出、交割失败）；专用 IB 子账户，只开 Level 1 期权权限，无裸卖权限；下单前确认股票未出借、未质押，在证券借出计划中的先召回并完成交收；每日按附录 F.2 库存公式核对；取得 IB 书面确认该账户会拒绝造成 call 失去覆盖的股票卖单，确认前账户权限不算控制 | 设计值；IB 书面确认待取得 | research/STRATEGY_OPTION_SELLING.md:717 |
| 持股要求 | 1. 股票在专用 IB 子账户，call 分配账户与持股账户相同。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1179 |
| 持股要求 | 2. 股票未出借、未质押；在证券借出计划（如 IB 的股票收益增强计划）中的，先召回并完成交收，IB 显示可用后才下单；call 未平仓期间不得再出借。IB 平台对已出借股票卖 call 的处理须向 IB 确认。 | 设计值；IB 处理方式须确认 | research/STRATEGY_OPTION_SELLING.md:1180 |
| 持股要求 | 3. 第二人签字核对库存公式：**IB 可用持股（不含已出借）− Σ(空头 call 张数 × 每张交割股数) − Σ未成交卖单股数 ≥ 本次张数 × 每张交割股数**。每日核对；< 0 时停止新单并报风控。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1181 |
| 持股要求 | 未覆盖的空头 call；0；硬限额 | 设计值（零容忍） | research/STRATEGY_OPTION_SELLING.md:693 |
| 合约 | 美股个股期权为美式行权，1 张 = 100 股；已核实；OIC、IB | 已核实 | research/STRATEGY_OPTION_SELLING.md:1249 |
| 合约 | 标准月度到期为当月第三个周五，遇假日提前到周四；已核实；OIC | 已核实 | research/STRATEGY_OPTION_SELLING.md:1250 |
| 提前指派 | 卖出 call 的被指派风险在除息日前上升；已核实（机制）；"时间价值小于股息时提前行权"是经济推论；OIC | 已核实（机制） | research/STRATEGY_OPTION_SELLING.md:1254 |
| 提前指派 | 除息前一交易日、call 价内且时间价值小于股息；预期被提前行权，不干预 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1228 |
| 提前指派 | 6. 部分指派：已指派部分交付，其余继续锁定。提前指派：当日按同一流程处理。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1238 |
| 提前指派 | - P(盘中触及 K) 比 P(到期行权) 高 1.5–1.9 倍（NVDA：52.4% vs 32.4%），提前指派风险大于到期数字。 | 研究结论（价格统计） | research/RESEARCH_FINDINGS.md:176 |
| 自动行权 | 7. OCC 对到期价内 ≥ 0.01 美元的股票期权自动行权，买方可提交 contrary intentions（价内可以不行权，价外也可以行权），所以到期价位接近 K 时是否被指派以 IB 报表为准：已核实（F.9），下单前交易台仍要复核 IB 页面。 | 已核实（IBKR 页面） | research/STRATEGY_OPTION_SELLING.md:1239 |
| 自动行权 | 到期价内 ≥ $0.01 的股票期权由 OCC 自动行权，买方可以提交 contrary intentions；交割有风险时，IB 可能在最后交易日强平；已核实（下单前交易台仍要复核页面）；IBKR "Delivery, Exercise and Corporate Actions" 页面，2026-09-27 取回；副本在 Codex 目录 `work/raw/2026-09-27-strategy/ibkr-exercise.txt`；OCC 原页被 403 拦截 | 已核实（IBKR 页面，2026-09-27 取回） | research/STRATEGY_OPTION_SELLING.md:1255 |
| 交割 | 3. 下一交易日开盘前，按 IB 的行权、指派与到期报表核对：股数 −（被指派张数 × 每张交割股数）；现金 + K × 交割股数 − 费用（T+1 交收，遇假日顺延，例如 2027-01-15 到期若被指派，因 01-18 马丁·路德·金日交收顺延至 01-19）；空头 call 归零。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1235 |
| 订单类型 | 1. 单腿 SELL TO OPEN 限价单，TIF = DAY；15:55 ET 前撤销当日未成交部分（半日交易日 12:55）。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1208 |
| 订单类型 | 2. 起始价 = OPRA 全国最优买卖价的中间价，按最小报价单位向上取整。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1209 |
| 订单类型 | 3. 每 2 分钟下调 max(1 个最小报价单位, (起始价 − bid) / 3)，最多 3 步到 bid；改价在原单（同一 order ID）上修改，不撤单重下；在 bid 停留 5 分钟仍未成交则撤单，确认撤单后 ≥ 30 分钟用新报价重来（须确认）。 | 设计值（须确认） | research/STRATEGY_OPTION_SELLING.md:1210 |
| 订单类型 | 最低成交价；bid；附录 F.5；设计值（与研究口径一致） | 设计值 | research/STRATEGY_OPTION_SELLING.md:1055 |
| 订单类型 | 6. 不挂无截止日的 GTC 卖单。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:51 |
| 订单类型 | - 路由 SMART；不勾选 Outside RTH（只在常规交易时段成交）。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1188 |
| 订单类型 | - 提交时点：交易所收盘竞价截止前（NYSE 约 15:50、Nasdaq 约 15:55 ET；半日交易日相应提前），截止后能否撤单、改单须向 IB 确认。 | 待交易台向 IB 确认 | research/STRATEGY_OPTION_SELLING.md:1197 |
| 交易时段 | 所有时点为美东时间（ET）。新加坡时间 = ET + 12 小时（夏令时）或 + 13 小时（2026-11-01 至 2027-03-13）。半日交易日（2026-11-27、2026-12-24）13:00 ET 收盘：期权单撤单时点改为 12:55，LOC 截止相应提前；该日计入"3 个交易日"；当日成交量不用于容量计算。每年 1 月按 NYSE 与 OCC 日历列出全年月度到期日，并注明因假日提前的月份（例如 2027 年 6 月到期因六月节补休提前到 06-17 周四）。标注"须确认"的参数由交易台确认… | 规则 | research/STRATEGY_OPTION_SELLING.md:1143 |
| 交易时段 | 5. 避开开盘后 15 分钟与收盘前 5 分钟。 | 设计值 | research/STRATEGY_OPTION_SELLING.md:1212 |
| 行情 | - 研究所用 Cboe 免费快照有约 15 分钟延迟，只用于盘后研究；下单一律以 IB 实时报价为准，须订阅 OPRA 实时期权行情。 | 事实 + 设计值 | research/STRATEGY_OPTION_SELLING.md:712 |
| 公司行为 | - 拆股：按 OCC 规则调整（2:1 拆股时行权价减半、张数加倍；反向拆股时行权价与张数不变、交割股数改变）。调整后的非标合约不加卖、不展期，只持有到期或买回；锁定股数 = 调整后每张交割股数 × 张数。GTD 与 LOC 挂单按调整后比例重下。 | 已核实（OIC） | research/STRATEGY_OPTION_SELLING.md:1242 |
| 公司行为 | - 特别现金股息：OCC 仅在达到一定阈值时调整合约（常见说法为每张 12.50 美元，即每股 0.125 美元，**未核实**）。 | 未核实 | research/STRATEGY_OPTION_SELLING.md:1243 |
| 未核实清单 | LOC 截止时间与撤单规则、特别股息调整阈值、TSM 交割 ADR、IB 是否拒绝造成 call 失去覆盖的股票卖单；未核实，使用前人工确认 | 未核实 | research/STRATEGY_OPTION_SELLING.md:1256 |
| 容量闸门 | 1. 所选合约 bid > 0，且（ask − bid）/ 中间价 ≤ 10%。 | 设计值（未优化） | research/STRATEGY_OPTION_SELLING.md:506 |
| 容量闸门 | 2. 单日可卖张数 = floor(min(Σ前一交易日成交量 × 20%，Σ最新未平仓量 × 10%))。Σ 只对决定单签字的行权价（含拆分）求和。有 5 日数据后，成交量取 5 日中位与前一日的较小者；半日交易日的成交量不计入。按标的跨决定、跨账户合计。计划张数须在 3 个交易日内卖完。 | 设计值（未优化） | research/STRATEGY_OPTION_SELLING.md:507 |
| 容量闸门 | 3. 单一合约累计卖出 ≤ 前一日未平仓量（扣除自己的未平仓张数）的 15%；签字的合约合计 ≤ 合计未平仓量的 15%。 | 设计值（未优化） | research/STRATEGY_OPTION_SELLING.md:508 |
| 合规 | 2. 核对股份来源与锁定：CBRS 在解禁期内，若持有上市前股份且受锁定协议约束，通常禁止卖出期权，合规确认前不下单；Rule 144 限制。 | 待合规确认 | research/STRATEGY_OPTION_SELLING.md:858 |
| 合规 | 解禁；CBRS 在解禁期内；下单前须合规核对锁定协议（§11.6） | 待合规确认 | research/STRATEGY_OPTION_SELLING.md:707 |
| 合规 | 3. 期权持仓未接近交易所限额；单一标的 ≥ 200 张时确认 IB 已做大额持仓申报。 | 待确认 | research/STRATEGY_OPTION_SELLING.md:859 |
| 合规 | 4. 交易所期权持仓限额与多账户合并计算；券商大额期权持仓申报。 | 待合规书面确认 | research/STRATEGY_OPTION_SELLING.md:843 |
| 合规 | 5. 基金文件（募集说明书、投资管理协议）是否授权卖出期权，以及向投资者的披露要求。 | 待合规书面确认 | research/STRATEGY_OPTION_SELLING.md:844 |
| 税务 | 8. 税务：权利金与被行权的美国预扣税处理；新加坡基金税收优惠的条件是否受影响。用户陈述"被行权不是应税事件"，待税务顾问确认。 | 待税务顾问确认 | research/STRATEGY_OPTION_SELLING.md:847 |

补充的外部原文：

- 【事实】NYSE Holidays 表脚注 ***：“*** Each market will close early at 1:00 p.m. (1:15 p.m. for eligible options) on Friday, November 27, 2026, Friday, November 26, 2027, and Friday, November 24, 2028 (the day after Thanksgiving).”（https://www.nyse.com/markets/hours-calendars，取回 2026-09-28T07:15:36+00:00）
- 【事实】NYSE Holidays 表脚注 ****：“**** Each market will close early at 1:00 p.m. (1:15 p.m. for eligible options) on Thursday, December 24, 2026.”（https://www.nyse.com/markets/hours-calendars，取回 2026-09-28T07:15:36+00:00）
- 【事实】NYSE Trading Hours（Tape A）：“Core Trading Session: 9:30 a.m. to 4:00 p.m. ET 9:30 a.m. ET - Core Open Auction 3:50 p.m. to 4:00 p.m. ET - Closing Imbalance Period 4:00 p.m. ET - Closing Auction”（https://www.nyse.com/markets/hours-calendars，取回 2026-09-28T07:15:36+00:00）
- 【事实】FINRA Rule 2360(b)(3)(A)(i)：“(i) Standardized Equity Options Except in highly unusual circumstances, and with the prior written approval of FINRA pursuant to the Rule 9600 Series for good cause show…standardized equity options position in excess of the highest position limit established by an exchange on which the option trades”（https://www.finra.org/rules-guidance/rulebooks/finra-rules/2360，取回 2026-09-28T07:15:40+00:00）
- 【事实】FINRA Rule 2360(b)(3)(A)(iii)（常规期权）：“shall be subject to a position limit of: 1. 25,000 option contracts, combining for purposes of this position limit long positions in put options with short positions in call options, and short positions in put options with long positions in call options; or 2. 50,000 option contracts”（https://www.finra.org/rules-guidance/rulebooks/finra-rules/2360，取回 2026-09-28T07:15:40+00:00）
- 【推论】四只全部持股能覆盖的张数（INTC 13,609、NBIS 1,706、LITE 173、CBRS 211，即 13F 股数 ÷ 100 取整）远低于 FINRA 常规期权的最低一档 25,000 张。FINRA 对标准期权引用交易所限额；交易所对这四只的具体档位本任务未核实。

### 5.1 CBRS 的期权交易限制

- 【事实】锁定协议表格明文禁止锁定人“sell any option or contract to purchase”，即卖出 call（见 §6）。
- 【事实】例外 (vii)：在本次发行中买入、或发行结束后在公开市场买入的股份不受锁定。定向配售股份也不受锁定。
- 【事实】13F 只显示 06-30 持有 21,196 股。CBRS 首个收盘日是 2026-05-14（`data/prices_close.csv`）。
- 【推论】03-31 季末 CBRS 尚未上市，那一季的 13F 不会列出上市前股份，所以用 13F 前后对比也分不出股份来源。
- 【推论】若这些股份是 IPO 配售或二级市场买入，锁定协议不限制卖 call；若是上市前股份，锁定期内（到 11-09 或 Q3 财报后第 2 个交易日，取较早者）不能卖 call。须合规按股份来源确认（STRATEGY §11.6 第 2 条）。
- 【事实】09-25 链显示 CBRS 期权已上市，最远到期 2029-01-19。本任务没有找到交易所对 CBRS 期权的其他限制公告（未系统检索）。

## 6. CBRS 424B4 解禁条款核对

【事实】原文：https://www.sec.gov/Archives/edgar/data/2021728/000162828026035214/cerebras-424b4.htm，取回 2026-09-28T07:07:41+00:00（UTC），sha256 `78f717d0ed48af0c…`。解禁条款所在页（第 14、71、72、82、189–194、201–205 页）存为 `data/cc_overvalued/raw/sec/CBRS_424B4_lockup.txt`。锁定协议表格与 10-Q 摘录存为 `CBRS_lockup_supporting.txt`。

| 核对项 | §12.4 写法 | SEC 原文位置 | 计算 | 结果 |
|---|---|---|---|---|
| 2026-09-30 提前解禁：日期与比例 | 09-30：约 1,940 万股，约 8.2% 总股本（分母 237,564,041）（research/STRATEGY_OPTION_SELLING.md:915） | 424B4 第 190、193、203 页 | 19.4 百万 ÷ 237,564,041 = 8.17% | 一致 |
| 2026-10-14 提前解禁：日期与比例 | 10-14：约 1,940 万股，约 8.2% 总股本（分母 237,564,041）（research/STRATEGY_OPTION_SELLING.md:917） | 424B4 第 190、193、203 页 | 19.4 百万 ÷ 237,564,041 = 8.17% | 一致 |
| 2026-10-28 提前解禁：日期与比例 | 10-28：约 1,940 万股，约 8.2% 总股本（分母 237,564,041）（research/STRATEGY_OPTION_SELLING.md:922） | 424B4 第 190、193、203 页 | 19.4 百万 ÷ 237,564,041 = 8.17% | 一致 |
| 分母：总股本 | 2026-08-05 10-Q 封面 A、B、N 三类合计 237,564,041 股（research/STRATEGY_OPTION_SELLING.md:915） | CBRS 10-Q 2026Q2 封面（2026-08-12 提交） | 112,247,109 + 111,601,424 + 13,715,508 = 237,564,041 | 一致 |
| 锁定期结束（剩余锁定股） | 11-10：CBRS 剩余锁定股解禁（Q3 财报后第 2 个交易日与 11-10 较早者）（research/STRATEGY_OPTION_SELLING.md:926） | 424B4 第 190、201 页；S-1/A 附件 1.1 Exhibit A | 招股书日期 2026-05-13（Prospectus dated May 13, 2026）+ 180 天 = 2026-11-09（周一）；表格写明锁定期含第 180 天，所以第 180 天后的首个交易日为 2026-11-10 | 基本一致，需合规确认 |
| §12.4 未列的已过批次 | 未列（均早于 2026-09-28） | 424B4 第 190 页 |  | 补充 |
| 首日触发条件（Second Trading Day Release Trigger） | 未提 | 424B4 第 189 页 | 133% × 185.00 = 246.05；data/prices_close.csv 首个 CBRS 收盘 2026-05-14 = 311.07 | 已满足（推论：按本地收盘价） |
| 锁定期内提前解禁总量 | 未提 | 424B4 第 71–72 页；10-Q 2026Q2 | 171.1 百万 ÷ 237,564,041 = 72.0% | 补充 |
| 锁定是否限制卖出期权 | §11.6 第 2 条：若持有上市前股份且受锁定协议约束，通常禁止卖出期权，合规确认前不下单（research/STRATEGY_OPTION_SELLING.md:858） | S-1/A 附件 1.1 Exhibit A；424B4 第 192、193、14 页 |  | 一致；是否适用于本基金待合规确认 |

要点：
- 【事实】09-30、10-14、10-28 三批日期与“各约 1,940 万股”与招股书一致。约 8.2% 是按 10-Q 封面总股本 237,564,041 折算，招股书本身写的是“8.9% of the Eligible Securities”，分母不同。
- 【事实】锁定期结束：招股书写“180 days after the date of this prospectus”，招股书日期 2026-05-13；锁定协议表格写“180 days (including such 180th day)”。
- 【推论】第 180 天是 2026-11-09（周一），锁定期含这一天，11-10 起可卖。§12.4 的 11-10 与此一致；E 报告写的 11-09 是锁定期最后一天。承销协议日期按与招股书同日推算，表格来自 S-1/A 草案，均需合规确认。
- 【事实】§12.4 没有列已过去的批次（424B4 第 189–190 页，`data/cc_overvalued/raw/sec/CBRS_424B4_lockup.txt`）：首个交易日（05-14）：约 250 万股；第二个交易日（首日收盘超过发行价 133% 时）：约 250 万股；Q1 财报后第 2 个交易日（触发已满足）：约 2,770 万股；Q2 财报后第 2 个交易日：约 3,640 万股；08-19：约 1,460 万股；09-02：约 1,460 万股；09-16：约 1,460 万股。Q1 那一批在首日触发条件未满足时为约 3,020 万股（含非高管员工）；本地收盘显示触发已满足（见上表）。
- 【计算】已过批次合计约 112.9 百万股，加上 09-30、10-14、10-28 三批约 58.2 百万股，共约 171.1 百万股，与招股书和 10-Q 的“up to approximately 171.1 million shares”一致。

## 7. 与现行策略草案冲突的条款（事实，不裁决）

【事实】用户 2026-09-28 决定对四只卖备兑 call。STRATEGY v5.1 是未签字草案，下列条款与该决定直接冲突。改不改由策略文档作者按用户决定处理。

| 条款 | 原文 | 出处 |
|---|---|---|
| §0.1 默认不卖 call | **默认不卖 call。减仓用股票订单：触及即卖挂 GTD 限价单，"到指定日收盘仍高于 P* 才卖"挂 LOC，权重或风险类减仓由风控发起、算法卖出。在所有已检验的情形里，备兑 call 都不优于对应的股票订单，本文建议不保留"备兑 call 替代"；若基金经理决定保留，只能在七个准入条件全满足时用。任何以"增厚收益"为目的的卖 call 规则，必须先在前推的新数据上通过预注册检验，才能用真钱。** | research/STRATEGY_OPTION_SELLING.md:26 |
| §0.3 第 1 条 | 1. 不以增厚收益为目的卖 call（模式 2 晋级之前）。 | research/STRATEGY_OPTION_SELLING.md:46 |
| §6.2 覆盖比例 | - 本次执行股数 = 决定单中的 N，一律向下取整；按腿分别计。不再使用"每只 20–30%"的固定比例。 | research/STRATEGY_OPTION_SELLING.md:411 |
| §6.4 条件③ | ③ 不是 INTC；INTC 一律用股票订单。⑤ 的名单已不含 INTC，单列是为了记录"限价单 6/6 占优"这条反证 | research/STRATEGY_OPTION_SELLING.md:480 |
| §6.4 条件⑤ | ⑤ 名字；NVDA；MU（合格区优势全部来自 2025–26，剔除后约 −0.03%，决定单须注明）；GOOGL（允许，但权重只有 0.49%） | research/STRATEGY_OPTION_SELLING.md:482 |
| §8 禁止（名字） | 对 TSM、LITE、CRWV、NBIS、CBRS、HBM 用 call；§6.4 条件⑤、§6.5 | research/STRATEGY_OPTION_SELLING.md:671 |
| §8 禁止（期限） | 用约 30 天或周度到期的 call；§6.4 条件④ | research/STRATEGY_OPTION_SELLING.md:670 |
| §8 禁止（买回） | 挂任何以卖出价或 K 为参照的自动买回单（适用于所有实盘交易；模式 2 可以在纸面上包含买回腿）；无期限版贡献 72–81% 代价（删失口径 70–78%）。已决定减仓后的限时回补不增厚收益，相对持有全部为负；只有在基金经理书面开放 §6.6 选项 (b) 时，才可按决定单写定的条件挂回补单 | research/STRATEGY_OPTION_SELLING.md:661 |

## 8. 未核实与待确认

1. 四只下一次财报日都是估算。10 月第一周须按公司公告复核（STRATEGY §0.2）。
2. CBRS 股份来源：决定锁定期内能否卖 call。须合规确认。
3. CBRS 锁定期结束日：按招股书日期推算为锁定期含 11-09、11-10 起可卖；承销协议签署日与最终版锁定协议未公开检索到。
4. 交易所对四只标准期权的持仓限额档位；IB 大额持仓申报门槛（STRATEGY §11.6 第 3 条写 ≥ 200 张确认）。
5. STRATEGY 附录 F.9 列为未核实的项目：LOC 截止时间与撤单规则、特别股息调整阈值、IB 是否拒绝造成 call 失去覆盖的股票卖单。
6. 13F 申报主体是否就是执行账户；13F 权重与用户“最大 30%”描述的冲突（CLAUDE.md §2）。
7. 期权成交量只有 09-25 一天，没有历史中位（容量研究局限）。

## 9. 复算

```
PY="/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore"
$PY src/cc_overvalued/options/fetch_facts_sources.py   # 外部原文；已存档的文件不重取
$PY src/cc_overvalued/options/build_facts.py           # 本文件与 facts_*.csv
```

SEC 请求的 User-Agent 含联系邮箱，邮箱只从 `config/sec_contact.local` 读取，不写入任何输出；清单里记为 redacted。
