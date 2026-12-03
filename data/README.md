# data/ — Phase A 数据层

生成日期：2026-09-27（最后一个交易日 2026-09-25；09-26/27 为周末）。
全部文件由 `src/01_download_prices.py`、`src/02_earnings_yf.py`、`src/04_build_earnings.py`、`src/03_market_caps.py` 生成，可重跑复现。
数据源：yfinance 1.2.0（Yahoo Finance），`auto_adjust=True`（拆股+分红复权）。

## 文件

### prices_close.csv / prices_high.csv / prices_low.csv
宽表。索引 `date`(YYYY-MM-DD)，列 = 14 个代码：NVDA GOOGL TSM MU INTC CRWV NBIS LITE CBRS HBM SOXX SMH QQQ SPY。值为复权收盘/最高/最低（USD）。未上市日为空。
区间 2015-01-02 → 2026-09-25，2950 个交易日（以 SPY 日历为准，所有代码在其存续期内相对 SPY 无缺失日）。

### prices_ohlcv.parquet
长表。列：`date`(datetime64) `ticker`(str) `open` `high` `low` `close`(float64, 复权) `volume`(int64)。33264 行。

| ticker | 首个有效日 | 行数 | 备注 |
|---|---|---|---|
| NVDA GOOGL TSM MU INTC HBM SOXX SMH QQQ SPY | 2015-01-02 | 2950 | |
| LITE | 2015-07-23 | 2811 | 2015-08 自 JDSU 分拆上市 |
| NBIS | 2024-10-21 | 484 | 见下 |
| CRWV | 2025-03-28 | 376 | IPO |
| CBRS | 2026-05-14 | 93 | IPO；样本 <5 个月，统计意义有限，只能做描述性检查 |

已验证：
- NVDA 2024-06-10 10:1 拆股：复权收盘 06-07 = 120.544, 06-10 = 121.444，日收益 +0.75%，序列连续。
- NBIS：yfinance 起点即 2024-10-21（Nasdaq 恢复交易日，首日收盘 20.00），**不含** 停牌前 YNDX 数据，无需截断；但 NBIS 业务与 Yandex 时期无可比性，任何分析只用 2024-10-21 之后。
- 全部代码无零成交量日、无单日 |收益|>50% 的异常点（详见 research/phaseA/price_data_qc.csv）。

### earnings_dates.csv
列：`ticker` `date`(YYYY-MM-DD，美东日期) `timing`(BMO/AMC/unknown) `source` `confirmed`(bool)。9 只持仓（不含 HBM）。

| ticker | 起点 | 2018 至今条数 | 最近已公布 | 下一次 | 下一次已确认 |
|---|---|---|---|---|---|
| NVDA | 2014-08-07 | 35 | 2026-08-26 | 2026-11-17 AMC | 是（IR 8/26 电话会公告，具体时间未定） |
| GOOGL | 2014-07-17 | 35 | 2026-07-22 | 2026-10-28 AMC | 否（估算） |
| TSM | 2012-10-25 | 35 | 2026-07-16 | 2026-10-15 BMO | 是（IR 财务日历） |
| MU | 2014-06-23 | 34 | 2026-06-24 | 2026-09-30 AMC | 是（IR 公告） |
| INTC | 2014-07-15 | 35 | 2026-07-23 | 2026-10-22 AMC | 否（估算） |
| LITE | 2015-08-12 | 35 | 2026-08-11 | 2026-11-05 AMC | 否（估算） |
| CRWV | 2025-05-14 | 6 | 2026-08-11 | 2026-11-11 AMC | 否；第三方另有 11-16 的估算，存在分歧 |
| NBIS | 2025-02-20 | 7 | 2026-08-12 | 2026-11-10 BMO | 否（估算） |
| CBRS | 2026-06-23 | 2 | 2026-08-12 | 2026-11-10 AMC | 否；investing.com 给 12-02，分歧大 |

处理规则：
- timing 由 yfinance 美东时间戳推断（<12:00 BMO，>=15:00 AMC）；两条落在 12:00 的用 WebSearch 核实：INTC 2024-08-01 = AMC（Intel 新闻稿），NBIS 2025-05-20 = BMO（电话会 8:00am ET）。
- TSM 全部标 BMO（台湾下午 14:00 = 美东凌晨/盘前）。yfinance 时间戳 hour>=20 的 7 条实为次日美东盘前公布，日期 +1：2016-04-14, 2019-07-18, 2020-10-15, 2022-07-14, 2023-10-19, 2025-10-16, 2026-04-16。
- TSM 2013-04 → 2015-04 之间 yfinance 缺 7 个季度（早于 2018，不影响目标区间）。
- NBIS 2024-10-21 之前的 41 条属 Yandex 时期，已剔除。
- `confirmed=True`：已公布（有 reported EPS）或公司 IR 已公告；其余未来日期为 yfinance 估算。
- 未核对 2018 以来每一条历史日期与 8-K 的一致性；yfinance 历史日期通常准确到日，但 timing 推断可能个别出错。分析中若某只股票的"财报日跳空"落在 date 或 date+1 上，应以 BMO→当日、AMC→次日 的规则取隔夜收益。

### market_caps.csv
列：`ticker` `market_cap_usd` `price` `shares_outstanding` `source`(yfinance.info) `as_of`(2026-09-27)。10 只（含 HBM）。快照值，随行情变化。
**股数列口径（2026-09-28 核查，OPT-08）**：`shares_outstanding` 是 yfinance `sharesOutstanding`，对多类股名字只含主类股，与同行 `market_cap_usd`（全部股类合计）不自洽：`market_cap_usd / price` 相对股数列 GOOGL ×2.08、CBRS ×2.12、CRWV ×1.20、NBIS ×1.14（`src/check_market_caps.py` → `research/phaseA/E_market_caps_check.csv`）。市值列是对的（CBRS 隐含 237,564,058 股，10-Q 封面 A+B+N 237,564,041 股）。现有文件未重抓；`src/03_market_caps.py` 下次运行时该列改名 `shares_primary_class` 并新增 `implied_shares = market_cap_usd / price`。估值与股本一律用 `implied_shares` 或一手资料股本桥，不用股数列。下游脚本没有读取股数列。

### portfolio_weights.csv（2026-09-27 起为 13F 权重）
来源：SEC 13F-HR 0001817652-26-000005（Himension Capital (Singapore)，报告期 2026-06-30，2026-08-13 申报），用户 2026-09-27 决定用它作研究权重。列：
- `shares_13f`、`value_13f_usd`：13F 申报股数与市值（2026-06-30）。
- `pct_of_fund`：占 13F 申报组合的比例（TSM 32.50%、INTC 11.66%）。
- `weight`：2026-06-30 在这 10 只内归一（TSM 51.9%、INTC 18.6%、NVDA 12.8%、MU 4.8%、NBIS 4.6%、CRWV 4.2%、LITE 1.5%、GOOGL 0.8%、CBRS 0.5%、HBM 0.3%）。下游脚本读的是这一列。
- `price_0630_implied`、`price_2026-09-25`、`weight_marked_now`：按 9/25 收盘重估后在 10 只内归一（TSM 51.5%、INTC 17.2%、NVDA 15.1%）。
引用权重时必须写明用的是哪一列。执行口径以执行账户实时持仓为准，13F 只作研究权重。

### portfolio_weights_mcap.csv（旧的市值代理权重，只作历史备份）
列：`ticker` `market_cap_usd` `raw_weight`(市值/总市值) `weight`(模拟权重) `capped_at_30pct`。
算法：权重 ∝ 市值；超过 30% 的封顶在 30%，超出部分按市值比例分给未封顶者，迭代到无人超限；合计 = 1。由 `src/03_market_caps.py` 生成（2026-09-28 起写到本文件，不再覆盖 `portfolio_weights.csv`）。
结果：NVDA 30.0%, GOOGL 30.0%, TSM 20.9%, MU 10.9%, INTC 5.8%, LITE 0.76%, NBIS 0.58%, CBRS 0.44%, CRWV 0.43%, HBM 0.11%。2026-09-27 之前的 Phase A 组合层数字用的是这套权重，现已被 13F 取代，不再用于任何结论。

## 其他已知问题
- yfinance `download()` 对 SOXX 在本环境返回 NoneType 错误；已改为 `Ticker.history(start, end)`（必须同时给 start 和 end），数据完整。
- 复权收盘含分红再投资（TSM、INTC、QQQ、SPY、HBM 有分红），与期权行权价所对应的未复权价不同；Phase B 涉及行权价时要用未复权价或按分红调整。
