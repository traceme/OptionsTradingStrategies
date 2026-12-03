# cc14 数据报告：价格、交易日历、代码元数据、持仓

生成：`src/cc14/data/build_positions.py`（汇总 `fetch_prices.py`、`build_calendar.py` 的检查）。运行清单 `research/cc14/data/prices_manifest.json`。本文所有数字来自这三个脚本的输出。规格：`research/cc14/MODEL_SPEC.md` v0.2 §0.1、§1、§15。

## 1. 结论摘要
- 价格：30 只（14 只 + 同业 15 只 + SPY），71029 行，2016-01-01..2026-09-25。原始存档 `data/cc14/raw/yf/20260928T103812Z`，抓取开始于 2026-09-28T10:38:12+00:00（UTC），yfinance 1.2.0。
- 09-25 未复权收盘与期权链 underlying_price：14 只中 0 只相差超过 0.5%。S_asof 一律取 close_raw。8 只 Cboe 链的 underlying_price 原先存的是 09-28 盘前现价，fetch_chains.py 已改为存 09-25 收盘并从原始 JSON 重建（§9）。
- 交易日历：4383 个日历日，交易日 3016，13:00 早收 24。2026、2027 年假日与早收和 NYSE 存档页面逐日一致。价格日期落在非交易日 0 条；2018-01-02..2026-09-25 的 2195 个交易日中 SPY 缺 0 天（2016-01-04 起共缺 0 天）。
- WDC：yfinance 把 2025-02-24 的 SanDisk 分拆按标准分拆法记为 1.323 的"拆股"。close 口径该日收益 -5.61%，是分拆后 WDC 自身的收益，不失真（持有人 WDC + SNDK/3 的总值收益 -5.08%，差额来自 SNDK 当日涨跌）；close_raw 该日 -28.66%，是分拆的机械下跌。详见 §4。
- 持仓分层（按 09-25 链价 × 13F 股数）：A 层 MU INTC NBIS LITE；B 层 TEM WDC MRVL HBM CBRS；C 层 BE AXTI FORM ENTG；无持仓 MXL。

## 2. 口径与文件
| 文件 | 内容 |
|---|---|
| `data/cc14/prices_daily.csv` | date,ticker,open,high,low,close,close_raw,adj_close,volume。close = Yahoo Close（拆股调整、不含股息）；close_raw = close × 该日之后全部拆股比例之积（当日实际成交口径）；adj_close = Yahoo Adj Close（拆股 + 股息）；open/high/low 与 close 同口径；volume 为 Yahoo 拆股调整后成交量 |
| `data/cc14/ticker_meta.csv` | ticker,first_valid_date,exchange,currency,note。first_valid 的理由写在 note 开头 |
| `data/cc14/trading_calendar.csv` | 2016-01-01..2027-12-31 每日一行，is_session、early_close（13:00 ET）、note（假日名或早收原因） |
| `data/cc14/positions.csv` | 13F 股数、09-25 链价、市值、bp、20%/30% 覆盖张数、初步分层 |
| `data/cc14/raw/yf/<抓取时间>/` | 每只代码一份原始 CSV（Yahoo 原列）与 meta.json（交易所、币种、抓取时间），`_manifest.json` 记 sha256 |

抓取区间的终点取抓取日后两天，用来捕捉 09-25 之后、抓取之前可能发生的拆股；输出只保留到 2026-09-25。SNDK 只为核对 WDC 分拆而抓取，不写入 prices_daily。

## 3. 代码元数据（ticker_meta.csv）
| 代码 | first_valid | 交易所 | 币种 | 说明 |
|---|---|---|---|---|
| BE | 2018-07-25 | NYSE (NYSE) | USD | first_valid=yfinance 首条价格（上市首日） |
| TEM | 2024-06-14 | NASDAQ (NasdaqGS) | USD | first_valid=IPO 首个交易日（yfinance 首条价格；Yahoo firstTradeDate=2024-06-14） |
| AXTI | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| FORM | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| WDC | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市）；2025-02-24 SanDisk 分拆（每 3 股 WDC 派 1 股 SNDK）：yfinance 记为 1.323 的拆股，分拆前 close/open/high/low/adj_close 全部除以 1.323；close_raw 恢复实际成交价（2025-02-21 为 68.71）。该日收益：close -5.61%、close_raw -28.66%（机械下跌）；比例隐含 SNDK 参考价 50.33，与 SNDK 前一日附权交易收盘 50.37 相符，即 Yahoo 按标准分拆法调整，close 在该日是分拆后 WDC 自身的收益，不失真；持有人（WDC + SNDK/3）当日总值收益 -5.08%，差 -0.53% 来自 SNDK 当日从 50.37 跌到 48.60，这部分不在 WDC 序列里；扩散样本剔除该日（common.EXTRA_EXCLUDED） |
| ENTG | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| MRVL | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| MXL | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| MU | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| HBM | 2016-01-04 | NYSE (NYSE) | USD | first_valid=抓取起点（此前已上市）；Hudbay Minerals 纽交所美元线（Yahoo HBM，币种 USD）；多伦多 HBM.TO 为加元线，不用 |
| INTC | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| NBIS | 2024-10-21 | NASDAQ (NasdaqGS) | USD | first_valid=2024-10-21 纳斯达克复牌（Nebius Group，原 Yandex N.V.）；本次 yfinance 返回的历史从 2024-10-21 开始，不含 Yandex 旧价；仍固定 first_valid，以防 Yahoo 日后补回旧价 |
| LITE | 2016-01-04 | NASDAQ (NasdaqGS) | USD | first_valid=抓取起点（此前已上市） |
| CBRS | 2026-05-14 | NASDAQ (NasdaqGS) | USD | first_valid=IPO 首个交易日（yfinance 首条价格；Yahoo firstTradeDate=2026-05-14）；Cerebras Systems |
| CRWV | 2025-03-28 | NASDAQ (NasdaqGS) | USD | first_valid=IPO 首个交易日（yfinance 首条价格；Yahoo firstTradeDate=2025-03-28） |
| SPY | 2016-01-04 | NYSEArca (NYSEArca) | USD | first_valid=抓取起点（此前已上市） |

其余同业（NVDA GOOGL TSM AMD QCOM TXN AVGO AMAT LRCX KLAC ADI MCHP ON NXPI）见 CSV，均为 first_valid = 抓取起点或上市首日，美元、美国交易所。

## 4. 拆股事件与 WDC 分拆
2018-01-01..2026-09-25 的拆股事件（yfinance）共 8 次：

| 代码 | 日期 | 比例 | 拆股日 close 对数收益 | close_raw 对数收益 | 残差 |
|---|---|---|---|---|---|
| AVGO | 2024-07-15 | 10 | +0.0079 | -2.2947 | +0.0e+00 |
| GOOGL | 2022-07-18 | 20 | -0.0249 | -3.0206 | -4.4e-16 |
| KLAC | 2026-06-12 | 10 | +0.0540 | -2.2486 | +8.9e-16 |
| LRCX | 2024-10-03 | 10 | -0.0037 | -2.3063 | +0.0e+00 |
| MCHP | 2021-10-13 | 2 | -0.0035 | -0.6966 | -1.1e-16 |
| NVDA | 2021-07-20 | 4 | -0.0090 | -1.3953 | -2.2e-16 |
| NVDA | 2024-06-10 | 10 | +0.0074 | -2.2952 | +0.0e+00 |
| WDC | 2025-02-24（SanDisk 分拆，被 Yahoo 记作拆股） | 1.323 | -0.0578 | -0.3377 | +2.8e-16 |

残差 = close_raw 收益 − close 收益 + ln(比例)，应为 0，用来确认 close_raw 的还原。2016–2017 另有 0 次。2026-09-25 之后、抓取之前的拆股 0 次。

WDC 分拆处理（2025-02-24，每 3 股 WDC 派 1 股 SanDisk）：
- yfinance 把它记成 1.323 的拆股，分拆前的 open/high/low/close/adj_close 全部除以 1.323，成交量乘以同一比例。
- close_raw 除回这个比例，还原当时的实际成交价：2025-02-21 为 68.71，2025-02-24 为 49.02，该日 close_raw 收益 -28.66%，是分拆的机械下跌。分拆前挂牌的 WDC 期权已由 OCC 调整为交割 WDC + SNDK，回测不应拿分拆前的 close_raw 与分拆后的价格直接比较（§13.1 已要求剔除跨 2025-02-24 的交易）。
- 比例 1.323 隐含的 SNDK 参考价 = (1 − 1/比例) × 分拆前 WDC 收盘 × 3 = 50.33，与 SNDK 在 2025-02-21 的附权交易（when-issued）收盘 50.37 相符。也就是说 Yahoo 用的是标准分拆调整：分拆前价格按“扣除 1/3 股 SNDK 价值”等比缩小。
- 因此 close/adj_close 在 2025-02-24 的收益 -5.61% 是分拆后 WDC 自身的收益，没有被分拆扭曲。持有人实际拿到的是 WDC + 1/3 股 SNDK，当日总值收益 -5.08%（SNDK 收盘 48.60）；两者差 -0.53%，来自 SNDK 当日的涨跌，不在 WDC 序列里。
- 该日已列入 common.EXTRA_EXCLUDED，不进入扩散样本。用 adj_close 计算跨越该日的"持有 WDC"总回报时，隐含假设是把 SNDK 按参考价卖掉再投回 WDC。

## 5. 与冻结价格文件对照（data/prices_close.csv、data/prices_close_peers.csv）
冻结文件的口径按比值稳定性判断：23 个重叠代码中，adj_close 比值最稳的 18 个，close 最稳的 5 个（无股息的代码 close 与 adj_close 相同，取哪个都一样）。冻结文件即 yfinance 的总回报调整收盘。比值 = 本数据 ÷ 冻结数据；股息调整的基准日不同会让比值整体偏离 1，但不应随日期漂移。

| 文件 | 代码 | 口径 | 重叠日 | 区间 | 比值中位数 | 最大相对偏离 | 出现日 | >0.5% 天数 | >2% 天数 |
|---|---|---|---|---|---|---|---|---|---|
| prices_close.csv | CBRS | close | 93 | 2026-05-14..2026-09-25 | 1.0000 | 0.00% | 2026-06-24 | 0 | 0 |
| prices_close.csv | CRWV | close | 376 | 2025-03-28..2026-09-25 | 1.0000 | 0.00% | 2025-04-16 | 0 | 0 |
| prices_close.csv | GOOGL | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2021-12-01 | 0 | 0 |
| prices_close.csv | HBM | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-10-20 | 0 | 0 |
| prices_close.csv | INTC | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2017-01-27 | 0 | 0 |
| prices_close.csv | LITE | close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-01-21 | 0 | 0 |
| prices_close.csv | MU | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2021-10-14 | 0 | 0 |
| prices_close.csv | NBIS | close | 484 | 2024-10-21..2026-09-25 | 1.0000 | 0.00% | 2024-10-22 | 0 | 0 |
| prices_close.csv | NVDA | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-06-07 | 0 | 0 |
| prices_close.csv | SPY | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2020-04-17 | 0 | 0 |
| prices_close.csv | TSM | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2017-12-26 | 0 | 0 |
| prices_close_peers.csv | ADI | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2017-04-20 | 0 | 0 |
| prices_close_peers.csv | AMAT | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2017-02-10 | 0 | 0 |
| prices_close_peers.csv | AMD | close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-06-02 | 0 | 0 |
| prices_close_peers.csv | AVGO | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2017-02-03 | 0 | 0 |
| prices_close_peers.csv | KLAC | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2017-04-19 | 0 | 0 |
| prices_close_peers.csv | LRCX | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-09-26 | 0 | 0 |
| prices_close_peers.csv | MCHP | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2017-11-24 | 0 | 0 |
| prices_close_peers.csv | MRVL | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-02-02 | 0 | 0 |
| prices_close_peers.csv | NXPI | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2019-01-23 | 0 | 0 |
| prices_close_peers.csv | ON | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-02-23 | 0 | 0 |
| prices_close_peers.csv | QCOM | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2019-09-11 | 0 | 0 |
| prices_close_peers.csv | TXN | adj_close | 2698 | 2016-01-04..2026-09-25 | 1.0000 | 0.00% | 2016-04-29 | 0 | 0 |

## 6. 交易日历
- 规则见 `build_calendar.py` 文件头；临时休市 2018-12-05、2025-01-09。NYSE 存档页面 sha256 `b7c8c2fa1923…`。
- 2026：页面假日 10 天，规则 10 天，一致；页面早收 2026-11-27, 2026-12-24，规则 2026-11-27, 2026-12-24。
- 2027：页面假日 10 天，规则 10 天，一致；页面早收 2027-11-26，规则 2027-11-26。
- 每年交易日数：2016 252, 2017 251, 2018 251, 2019 252, 2020 253, 2021 252, 2022 251, 2023 250, 2024 252, 2025 250, 2026 251, 2027 251。
- 价格日期落在非交易日：0 条。
- SPY 缺失交易日（2016-01-04..2026-09-25）：0。这一项同时核对了 2016–2026 的全部历史假日与临时休市（规则日历与 SPY 实际交易日逐日相同）。
- 早收日 SPY 成交量 ÷ 前 20 日中位数：中位数 0.58，最大 2.17（2021-11-26），共 21 天；只作旁证。

## 7. 缺口与异常（first_valid 之后）
- 缺口（first_valid 到最后价格日之间缺失的交易日）：0 只有缺口。
- 零成交量日：0 条。
- 连续 ≥ 3 个交易日收盘相同：21 段，AXTI 2016-04-07..2016-04-11（3 天）；AXTI 2016-11-23..2016-11-28（3 天）；AXTI 2017-03-27..2017-03-29（3 天）；AXTI 2017-05-17..2017-05-19（3 天）；AXTI 2018-07-30..2018-08-01（3 天）；AXTI 2018-08-27..2018-08-29（3 天）；AXTI 2018-09-17..2018-09-19（3 天）；AXTI 2023-09-15..2023-09-20（4 天）；ENTG 2017-02-23..2017-02-27（3 天）；FORM 2016-11-22..2016-11-25（3 天）；FORM 2017-05-08..2017-05-10（3 天）；FORM 2017-05-30..2017-06-01（3 天）；HBM 2017-07-05..2017-07-07（3 天）；HBM 2018-05-31..2018-06-04（3 天）；HBM 2018-07-02..2018-07-05（3 天）；HBM 2018-09-07..2018-09-11（3 天）；HBM 2019-02-07..2019-02-11（3 天）；HBM 2020-05-20..2020-05-22（3 天）；MRVL 2016-08-04..2016-08-08（3 天）；MRVL 2017-11-09..2017-11-13（3 天）；TSM 2018-04-25..2018-04-27（3 天）
- OHLC 不自洽（high < max(open,close) 或 low > min(open,close)，容差 0.01%）：0 条。
- 非正价格或缺收盘：0 只。
- |对数收益| > 0.40 的日子（close 口径，信息性，多为财报或上市初期）：共 10 条，其中 14 只 9 条：AXTI 2024-02-23 +0.53；AXTI 2024-04-04 -0.43；BE 2019-08-13 -0.55；BE 2024-11-15 +0.46；LITE 2018-11-12 -0.40；MXL 2024-07-25 -0.46；MXL 2026-04-24 +0.57；NBIS 2025-01-27 -0.47；NBIS 2025-09-09 +0.40

## 8. 持仓与分层（positions.csv）
13F 合计 1,630,355,272 美元，与 common.FUND_13F_TOTAL 一致。发行人名称精确匹配（注意 INTELLIA THERAPEUTICS 含 INTEL 字样，不能用包含匹配）。

| 代码 | 13F 发行人 | 13F 股数 | 09-25 链价 | 市值（美元） | bp | 20% 张数 | 30% 张数 | 初步分层 |
|---|---|---|---|---|---|---|---|---|
| INTC | INTEL CORP | 1,360,958 | 123.00 | 167,397,834 | 1026.8 | 2721 | 4082 | A |
| MU | MICRON TECHNOLOGY INC | 42,749 | 1082.28 | 46,266,389 | 283.8 | 85 | 128 | A |
| NBIS | NEBIUS GROUP N.V. | 170,681 | 237.33 | 40,507,722 | 248.5 | 341 | 512 | A |
| LITE | LUMENTUM HLDGS INC | 17,398 | 941.65 | 16,382,827 | 100.5 | 34 | 52 | A |
| MRVL | MARVELL TECHNOLOGY INC | 44,521 | 261.94 | 11,661,831 | 71.5 | 89 | 133 | B |
| CBRS | CEREBRAS SYSTEMS INC | 21,196 | 206.75 | 4,382,273 | 26.9 | 42 | 63 | B |
| WDC | WESTERN DIGITAL CORP | 8,303 | 456.81 | 3,792,893 | 23.3 | 16 | 24 | B |
| HBM | HUDBAY MINERALS INC | 131,167 | 26.63 | 3,492,977 | 21.4 | 262 | 393 | B |
| TEM | TEMPUS AI INC | 26,781 | 85.01 | 2,276,653 | 14.0 | 53 | 80 | B |
| ENTG | ENTEGRIS INC | 5,548 | 151.89 | 842,686 | 5.2 | 11 | 16 | C |
| BE | BLOOM ENERGY CORP | 2,800 | 288.70 | 808,360 | 5.0 | 5 | 8 | C |
| AXTI | AXT INC | 7,364 | 78.94 | 581,314 | 3.6 | 14 | 22 | C |
| FORM | FORMFACTOR INC | 3,805 | 129.69 | 493,470 | 3.0 | 7 | 11 | C |
| MXL | 无（13F 无持仓） | 0 | 93.84 | 0 | 0.0 | 0 | 0 | none |

分层门槛：A ≥ 100 bp，B 10–100 bp，C < 10 bp（§0.1）。§0.1 中"覆盖 20% 时年化毛权利金 < 1 bp 也归 C 层"需要期权报价，由筛选阶段判定。bp 的分子是 09-25 市值、分母是 06-30 的 13F 总市值，只作量级参考。MXL 在 13F 中无持仓（按 MAXLINEAR 检索 0 行），不可执行。执行时一律以执行账户实时股数为准（闸门 G1）。

与规格 §0.1 的粗算分层对比：完全一致。

## 9. 09-25 收盘核对（close_raw 与期权链 underlying_price）
| 代码 | 链价 underlying_price | close_raw | 相差 | 报警（>0.5%） | Cboe 日志 close 字段 | 链 quote_time |
|---|---|---|---|---|---|---|
| BE | 288.7000 | 288.7000 | +0.000% |  | 288.7000 | 2026-09-28 10:05:00 |
| TEM | 85.0100 | 85.0100 | +0.000% |  | 85.0100 | 2026-09-27 00:57:05 |
| AXTI | 78.9400 | 78.9400 | +0.000% |  | 78.9400 | 2026-09-28 10:03:15 |
| FORM | 129.6900 | 129.6900 | +0.000% |  | 129.6900 | 2026-09-27 10:55:25 |
| WDC | 456.8100 | 456.8100 | -0.000% |  | 456.8100 | 2026-09-28 09:31:28 |
| ENTG | 151.8900 | 151.8900 | -0.000% |  | 151.8900 | 2026-09-28 08:13:49 |
| MRVL | 261.9350 | 261.9400 | +0.002% |  | 261.9350 | 2026-09-28 09:25:38 |
| MXL | 93.8400 | 93.8400 | -0.000% |  | 93.8400 | 2026-09-28 10:01:39 |
| MU | 1085.0200 | 1082.2800 | -0.253% |  | — | — |
| HBM | 26.6300 | 26.6300 | -0.000% |  | — | — |
| INTC | 122.9498 | 123.0000 | +0.041% |  | — | — |
| NBIS | 238.3800 | 237.3300 | -0.440% |  | — | — |
| LITE | 942.3700 | 941.6500 | -0.076% |  | — | — |
| CBRS | 206.5000 | 206.7500 | +0.121% |  | — | — |

`data/cc14/chains/2026-09-25/` 的 8 只来自 Cboe 延迟报价，抓取于 2026-09-28T06:06:05-04:00（美东，周一盘前）。最初的链文件把 Cboe 的 current_price（盘前/盘后最新成交）存成 underlying_price，比 09-25 收盘低 3–5%（BE AXTI MXL WDC MRVL），而期权 bid/ask 是 09-25 收盘报价。2026-09-28 已在 `src/cc14/data/fetch_chains.py` 根上修正：underlying_price 改存 JSON 的 close 字段（last_trade_time 为 09-25 15:59:59），current_price 另存为 underlying_current_price，并用 --rebuild-from-raw 从存档原始 JSON 重建。8/8 只的 close 字段与 close_raw 相差不超过 0.01 美元。

S_asof 一律取 close_raw（§1）；上表的链价只作核对（MU INTC NBIS LITE CBRS HBM 的冻结链文件链价与收盘相差在 0.5% 以内）。

## 10. common.py 加载器核对
- load_prices('close_raw', 14 只)：2698 行 × 14 列；NBIS 在 2024-10-21 之前非空值 0 个，首个有效日 2024-10-21。
- sessions()：3016 个，2016-01-04..2027-12-31；early_closes() 24 个；next_session(2026-09-26) = 2026-09-28；sessions_between(09-25, 11-20) = 40。
- first_valid：BE 2018-07-25, TEM 2024-06-14, AXTI 2016-01-04, FORM 2016-01-04, WDC 2016-01-04, ENTG 2016-01-04, MRVL 2016-01-04, MXL 2016-01-04, MU 2016-01-04, HBM 2016-01-04, INTC 2016-01-04, NBIS 2024-10-21, LITE 2016-01-04, CBRS 2026-05-14。
- load_positions()：14 行，列 issuer_13f, shares_13f, value_13f_usd, S_asof, value_asof_usd, bp_13f_total, contracts_20pct, contracts_30pct, tier_prelim。
- weekly_beta('INTC')（顺带核对 SPY 与价格宽表可用）：{'beta_raw': 1.9541585133696804, 'n_weeks': 104}。

## 11. 待处理与局限
- yfinance 是非官方接口，Yahoo 事后会改历史数据（尤其股息调整）。本数据以存档为准，重抓用 `--refetch` 新建存档目录，不覆盖旧存档。
- yfinance 1.x 默认通过 curl_cffi 以浏览器指纹访问 Yahoo（库的默认行为，本项目此前的 yfinance 用法相同）；本脚本没有另设 User-Agent。是否符合项目的数据源规定，需在法务确认数据源时一并说明（STRATEGY §11.5）。
- 13F 股数是 2026-06-30 的申报值，执行账户实时股数未知（CLAUDE.md 待确认事项 1）。
