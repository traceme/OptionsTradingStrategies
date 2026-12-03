# cc_overvalued：备兑 call 第一步（估值判定）的共用基础设施

用户决定（2026-09-28）：坚持做备兑 call，分两步——先判十只（TSM NVDA GOOGL MU INTC CRWV NBIS LITE HBM CBRS）高估/合理/低估，只对高估的做；再算期权。本目录只做第一步的计算框架，不做个股判断。个股判断由分析师改 `configs/<T>.json` 并写 `research/cc_overvalued/valuation/<T>.md`。

估值基准日 2026-09-25 收盘（`data/prices_close.csv`）。一致预期取 2026-09-28 美股开盘前 yfinance 能取到的最新值。

## 1. 文件

| 路径 | 作用 | 读 / 写 |
|---|---|---|
| `fetch_fundamentals.py` | yfinance 原始数据抓取 | 写 `data/cc_overvalued/raw/yf/<T>/`、`_manifest.json` |
| `val_lib.py` | 协议实现（纯计算） | 只读 raw、`data/prices_close.csv`、`data/earnings_dates.csv`、configs |
| `configs/<T>.json` | 个股配置：主指标、同业、股本、EV 桥、情景、否决项口径 | 分析师改 |
| `run_valuation.py` | 命令行入口 | 写 `research/cc_overvalued/valuation/<T>.json`、`research/cc_overvalued/valuation_summary.csv` |
| `tests/test_val_lib.py` | 单元测试（合成数据） | — |

不读写 `src/valuation/`、`research/valuation/`，不改任何已有文件。

## 2. 用法（项目根目录）

```bash
PY="/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore"
$PY src/cc_overvalued/fetch_fundamentals.py                 # 抓缺失的代码（已成功的跳过）
$PY src/cc_overvalued/fetch_fundamentals.py --tickers SMCI  # 给某只加同业：先抓，再写进配置 lens_b.peers
$PY src/cc_overvalued/fetch_fundamentals.py --refresh --tickers NVDA   # 重抓（只覆盖该代码目录）
$PY src/cc_overvalued/run_valuation.py --ticker NVDA --dry-run         # 只打印
$PY src/cc_overvalued/run_valuation.py --ticker NVDA                   # 写 JSON
$PY src/cc_overvalued/run_valuation.py --all                           # 十只 + 汇总 CSV
$PY src/cc_overvalued/run_valuation.py --summary                       # 只重做汇总
$PY src/cc_overvalued/tests/test_val_lib.py                            # 测试（本机无 pytest，用 unittest）
```

改配置后重跑 `--ticker T` 即可；JSON 里记录配置的 sha256、脚本 sha256、所有 raw 文件与取回时间。
配置里出现、但 raw 里没有的同业，`fetch_fundamentals.py` 不带参数运行时会自动补抓（它读 configs 的 `lens_b.peers` 与 `peers_reference`）。

## 3. 协议的实现口径（统一规则；个股差异只在配置）

常量在 `val_lib.PROTOCOL`，配置不能改。

### A 自身历史
- 主指标按 E 报告 §2；yfinance 没有点时点 NTM 历史，一律退到 **TTM**：
  - `pe`：价格（拆股调整、未做分红调整的收盘价，raw `history.csv` 的 Close）÷ TTM 调整后 EPS。TTM EPS = Yahoo 财报历史 `Reported EPS`（调整后口径、已按拆股调整）最近 4 季之和，从反应交易日（盘后公告为下一交易日）起生效。
  - `ev_sales` / `ev_ebit` / `ev_ebitda`：EV ÷ TTM 营收 / 经营利润（Operating Income，不含非经营损益）/ 经营利润 + 折旧摊销。EV = 收盘价 × 报表股数（拆股口径）÷ `adr_ratio` + 总债务 + 少数股东权益 + 优先股 − 现金及短投，报表项按财报反应日生效；TTM 来自年报（每年一点）和连续 4 季的季报。yfinance 报表只有约 4–5 个年度、5–7 个季度，所以 EV 类历史约 4 年。
- 窗口 `window_days`（交易日），分位 = (窗口内小于当前值的个数 + 0.5 × 相等个数) ÷ n × 100，窗口取估值日之前的 `window_days` 个交易日。
- 有效观测 < 3 × 252 个交易日 → N/A；窗口内有效观测 < 120 → N/A；估值日主指标无效（分母 ≤ `min_denominator`）→ N/A。
- 投票：分位 ≥ 80 above，≤ 20 below；隐含合理价 = 倍数取窗口 20/50/80 分位时的价格（与投票一致：分位 ≥ 80 ⇔ 现价 ≥ 上沿）。

### B 同业（成长调整）
- 倍数 `metric`：`pe_fwd`（价 ÷ EPS）、`ev_sales_fwd`、`ps_fwd`；期间 `period`：`ntm`（w·FY1 + (1−w)·FY2，w = FY1 剩余天数 ÷ 365，FY1 已结束则 w = 0）、`fy1`、`fy2`。
- 增速 `growth_source` ∈ {eps, revenue}，`growth` ∈ {`fy2_over_fy1`（默认，最接近 NTM+12 增速）, `cagr_fy0_fy2`}。
- 方法 `method`：`regression` = ln(倍数) 对 ln(1+g) 的 OLS，斜率 ≤ 0 时置 0（同业不给增长溢价）；残差 sd 按 n−2。可用同业 < 5 时自动退到 `peg`：PEG = 倍数 ÷ (100g)，公允倍数 = 同业 PEG 中位数 × 100·g_目标，离散度 = ln(PEG) 的 sd；PEG 需目标与同业增速 > 0、可用同业 ≥ 3，否则 N/A。
- 投票：溢价 = ln(实际倍数 ÷ 公允倍数)，阈值 = max(残差 sd, ln1.2)；超过 +阈值 above，低于 −阈值 below。区间 = 公允倍数 × e^(±阈值) 换算的价格（与投票一致）。
- 目标股的 EV 用配置的股本与 EV 桥；同业一律用 yfinance 隐含股数（marketCap ÷ regularMarketPrice）× 估值日（或之前最近）收盘价 + 自动 EV 桥（总债务 + 少数股东权益 + 优先股账面 − 现金及短投，最新一期资产负债表）。

### C 内在（DCF）
- WACC：rf = `^TNX` 估值日收盘 ÷ 100（取不到用 4.2%）；ERP 5%；beta = `data/prices_close.csv` 复权收盘的 104 周周五收益对 SPY 的 OLS 斜率，限制在 [0.8, 2.0]；自身不足 52 周（CBRS）时用同业（配置 `lens_b.peers`）beta 中位数。ke = rf + β·5%。kd = TTM 利息 ÷ 最新总债务，限制在 [rf, rf+6%]，缺数据用 rf+2%，可用配置 `cost_of_debt` 覆盖；TTM 税前利润 ≤ 0 时税盾记 0。权重：E = 现价 × 经济股数，D = EV 桥里 kind 为 debt / lease 且 include 的项。
- 模型：FCFF = 营收 × FCF 率。FY1、FY2 营收取一致预期（`fy3_growth` 可加第三年），其后增速线性衰减到永续 3%（默认第 10 年到达，情景可设 `decay_to_perp_by_year`）。FCF 率从起点（默认 TTM FCF ÷ TTM 营收）在 `margin_ramp_years` 年内线性走到情景目标。FY1 只计剩余部分（已结束则为 0），期中折现；终值 = FY10 营收 × 1.03 × FY10 FCF 率 ÷ (WACC − 3%)。每股 = (EV − 净调整项) ÷ 经济股数。
- 情景 `bear/base/bull` 字段：`growth_scale`（乘在一致预期增速上）、`growth_override`（从 FY2 起的显式增速列表）、`decay_to_perp_by_year`、`fcf_margin_target`、`margin_ramp_years`、`fy1_scale`。
- 反向 DCF：`reverse_driver = revenue`：FY1 用一致预期，FY2–FY10 用同一个年增速 g，FCF 率按基准情景，求使每股价值 = 现价的 g；`fcf`：TTM FCF 按 g 增长 10 年后永续 3%，求 g。与一致预期 FY0→FY2 营收年复合、配置 `industry_max_growth` 对比。
- 投票：现价 > 牛 above，< 熊 below；区间 [熊, 牛]，中值 = 基准。
- **注意**：按字面"第 10 年衰减到永续"，FY2 增速很高的名字 FY10 营收会是 FY2 的十几倍以上；每只的倍数写在 C 视角的 notes 与 `details.base_fy10_over_fy2`。分析师应决定 `decay_to_perp_by_year` 并写理由。

### 否决项
- (a) 事件窗：事件 = raw `earnings_dates.csv`（yfinance，含时间）∪ `data/earnings_dates.csv` ∪ 配置 `vetoes.events`（重大公告：`{date, timing: BMO|AMC, what, source}`）。反应交易日（盘后 = 下一交易日）到估值日含两端的交易日数 k，1 ≤ k ≤ 7 触发。同时报下一次已知事件（估值日之后按工作日估算，未剔除假日）。
- (b) 上修：yfinance `eps_trend` 的 current 与 90daysAgo。默认 NTM 纯上修 = 用**当前**权重 w 组合两个时点的 FY1/FY2（剔除时间滚动造成的机械上移），> 10% 触发；NTM 不可算（任一 EPS ≤ 0）时退到 FY2，再退到 FY1；都不可算记 `null`。配置 `revision_basis` 可指定 `fy2`/`fy1`（写 `revision_basis_reason`）；`revision_manual: {value, basis, source}` 可用外部数据（例如营收预期修正）覆盖。
- 否决项为 `null`（未能检查）时**同样阻止判高估**（协议："判高估前必须检查"）。

### 合成与判定
- 中值 = 各投票视角中值的中位数；区间 = 交集，交集为空取并集并降一级置信度。中值可能落在交集外（视角分歧大），JSON 用 `mid_in_range` 标出。
- 高估：现价 > 区间上沿（严格大于）且 ≥ 2 个视角 above 且否决项全部为 false。低估：现价 < 区间下沿且 ≥ 2 个视角 below。其余合理。
- 只有 1 个视角可投票：该视角 within → 合理，above/below → 数据不足（不能判高估或低估）；0 个 → 数据不足。
- 置信度：3 个视角同向 = 高；≥ 2 个同向 = 中；其余 = 低；并集再降一级；只有 1 个视角 = 低。

## 4. 配置字段（`configs/<T>.json`）

| 字段 | 含义 |
|---|---|
| `ticker`, `name`, `config_version`, `valuation_date` | 基本信息；改配置时更新 `config_version` |
| `price_source` | `data/prices_close.csv`（默认，与既有研究一致）；否则用 raw history |
| `adr_ratio` | 每个交易单位对应的报表普通股数（TSM = 5），只用于视角 A 的 EV 历史 |
| `shares.basic` | `"yf_implied"`（marketCap ÷ regularMarketPrice，全部股类）或数字（加 `basic_source`） |
| `shares.items[]` | `{name, shares, include, category, source, note}`；include=true 的加进经济股数 |
| `bridge.auto_from_yf` | 自动 EV 桥项：`total_debt`、`cash_and_st_investments`、`minority_interest`、`preferred_stock_book` |
| `bridge.exclude_auto[]` | 排除的自动项名；`bridge.items[]` 里同名项也会替换自动项 |
| `bridge.items[]` | `{name, value, currency, ev_sign(+1 加进 EV / −1 减), kind(debt/lease/cash/minority/preferred/nonop/other), include, category, source, note}` |
| `lens_a` | `metric`（pe/ev_sales/ev_ebit/ev_ebitda）、`window_days`、`min_denominator`、`history_start`、`notes` |
| `lens_b` | `metric`、`period`、`growth_source`、`growth`、`method`、`peers[]`、`peers_reference[]`（只抓不用）、`notes` |
| `lens_c` | `reverse_driver`、`fcf_margin_start`（"ttm" 或数字）、`margin_ramp_years`、`tax_rate`、`fy3_growth`、`cost_of_debt`(+`cost_of_debt_source`)、`industry_max_growth {value, source}`、`scenarios {bear, base, bull}`、`notes` |
| `vetoes` | `events[]`、`revision_basis`（ntm/fy2/fy1）、`revision_basis_reason`、`revision_manual` |
| `key_assumptions[]`、`adjustment_notes[]`、`sources[]`、`analyst_notes` | 自由文本；`key_assumptions` 与 `sources` 原样并入输出 JSON |

每个数的类别按 `research/strategy/valuation_note_template.md`：〔事实〕〔预期〕〔假设〕〔推论〕，写在 `category` 与 `source`。

## 5. API（`val_lib`）

```python
import sys; sys.path.insert(0, "src/cc_overvalued"); import val_lib as V

V.value_ticker(ticker, cfg=None, raw_root=V.RAW_YF, asof=None) -> dict   # 协议 JSON（未写盘）
V.write_result(res, out_dir=V.OUT_DIR) -> Path
V.summary_row(res) -> dict

# 视角与否决项（参数 ctx = V.Ctx(ticker, cfg=None, raw_root=V.RAW_YF, asof=None)）
V.lens_a(ctx) / V.lens_b(ctx) / V.lens_c(ctx) -> dict      # 协议 lens 字段 + details
V.check_vetoes(ctx) -> list[dict]
V.wacc_for(ctx) -> dict;  V.beta_for(ctx) -> dict;  V.risk_free(raw_root, asof) -> dict

# 纯函数（测试覆盖）
V.synthesize(price, lenses, vetoes) -> dict
V.percentile_rank(values, x) -> float
V.weekly_beta(stock, market, end, weeks=104) -> {beta_raw, n_weeks, start, end}
V.wacc_calc(rf, beta, erp, equity_value, debt_value, kd_pre, tax_rate) -> dict
V.revenue_path(fy1_rev, consensus_growth, scenario, years, g_perp) -> (revenues, growths)
V.margin_path(m0, m_target, ramp_years, years) -> list
V.dcf_fcff(revenues, margins, t_end, fracs, wacc, g_perp) -> {ev, pv_explicit, tv, pv_tv, tv_share, rows}
V.dcf_scenario_value(inp, scenario) -> dict        # inp: fy1_rev, consensus_growth, fcf_margin_start, fy1_end, asof, wacc, g_perp, years, bridge_net, shares, margin_ramp_years
V.reverse_dcf_revenue(price, inp, base_scenario, lo=-0.5, hi=3.0) -> {implied_cagr, ...}
V.reverse_dcf_fcf(price, fcf0, inp, lo=-0.5, hi=3.0) -> {implied_cagr, ...}
V.peer_regression(mults, growths, g_target) -> {a, b, resid_sd, fair_multiple, ...}
V.peer_peg(mults, growths, g_target) -> {median_peg, resid_sd, fair_multiple, ...}
V.lens_b_vote(actual_mult, fair_mult, resid_sd) -> {vote, premium_pct, threshold_pct, ...}
V.event_window_check(events, sessions, asof, n=7) -> dict
V.revision_check(eps_trend_df, w, threshold=0.10, basis="ntm") -> dict
V.ntm_weight(fy1_end, asof); V.calendarize(v_fy1, v_fy2, w)
V.forward_snapshot(raw, asof, raw_root, target_ctx=None) -> dict    # 远期口径：价、市值、EV、FY1/FY2/NTM EPS 与营收
```

## 6. 输出 JSON（`research/cc_overvalued/valuation/<T>.json`）

协议字段：`ticker, price, verdict（高估/合理/低估/数据不足）, confidence, fair_low, fair_mid, fair_high, gap_mid_pct, lenses[{name, metric, current, reference, implied_fair_low, implied_fair_mid, implied_fair_high, vote, data_depth, notes}], vetoes[{name, triggered, data}], analyst_pt_mean, key_assumptions[], sources[{what, url_or_file, retrieved_at}], scripts[]`。

附加字段：`valuation_date, price_date, price_currency, range_method（intersection/union）, mid_in_range, verdict_reason, n_votes, analyst_pt_vs_price, analyst_pt_n, inputs（股本、EV 桥逐项、远期快照）, lenses[].details（分位、同业表与拟合、WACC、情景逐年现金流、反向 DCF）, protocol, config{path, sha256}, generated_at_utc`。

`gap_mid_pct` = 现价 ÷ 中值 − 1。`vote` ∈ {above, within, below, N/A}。

## 7. 已知限制（写估值说明时要披露）

1. **没有点时点一致预期历史**：视角 A 全部是 TTM 口径，不是 E 报告要求的 NTM；E 报告 §2 指出 TTM 在 NVDA/TSM/MU/LITE/NBIS 上方向可能错误（盈利加速期 TTM 倍数偏高、周期顶部偏低）。
2. yfinance 的 `Reported EPS` 是调整后口径，与一致预期同口径，但个别季度可能与公司非 GAAP 口径不同；TSM 的 EPS 是美元/ADR，历史倍数混入了 ADR 溢价与汇率。
3. yfinance 报表深度约 4–5 年、季报 5–7 季；EV 类自身历史约 4 年，刚够 3 年门槛。
4. 同业的 EV 桥是自动的（资产负债表账面值），不含租赁调整、可转债按账面；目标股的 EV 桥以配置为准，两者口径不完全一致。
5. 营收一致预期的币种按"yearAgoRevenue ÷ 最近年报营收"自动判别（TSM 为新台币，EPS 为美元/ADR）；判别失败时按财报币种，并写进 `rev_ccy_note`。
6. 报表股数是否已按拆股重述不确定，用启发式调整（`split_adjust_shares`），调整记录写进视角 A 的 notes。
7. `fetch_fundamentals.py` 用 yfinance 1.2.0 默认会话（curl_cffi 浏览器 TLS 指纹，库的默认行为）；不带默认会话的请求被 Yahoo 直接限流（2026-09-28 实测）。本脚本没有另设 User-Agent。
8. 情景参数全是占位〔假设〕，没有外部校准；终值占 EV 比例写在 C 视角 notes 里，超过 80% 时区间主要由终值假设决定。
