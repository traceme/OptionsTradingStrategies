# cc14 定价与决策引擎 `core.py` · API 参考

规格：`research/cc14/MODEL_SPEC.md` v0.3（下文 §号均指该文件）。数据加载与共用口径在 `common.py`，本模块**不读写任何文件**。

导入方式（与其他 cc14 脚本相同）：

```python
ROOT = Path(__file__).resolve().parents[n]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import core, common
```

v0.3 安全修订（阶段 1 核查后）：
- `Pricer`/`make_pricer`：给了 `jumps` 而 `cross=None` → `ValueError`，调用方必须显式给 `cross`。
- `roll_decision`：缺模型 B 的输入 → `ValueError`，除非显式 `allow_model_a_only=True`（§11.3）。
- §11.7 拆分规则：总张数 ≤ 所选行权价一日分批上限时**只用一个行权价**（此时拆分判为不合规），超过时才拆（`strike_split_ok`、新增 `batch_limit`、`split_required`）。`strike_split_ok` 与 `split_required` 在总张数 > 10 而所选行权价的前一日成交量缺失时报 `ValueError`（与 `cross=None` 同理，不静默放行），调用方须传 `prev_volume=`（或 `limit=`）。
- CVaR5 含 c_R1，c_R1 = 0.005 + 0.0001·S（§7，见 §4 `.cvar`）。

阶段 2 核查后的输入校验（缺失或非法输入一律 `ValueError`，不静默当成确定的答案）：
- `cross`：`Pricer` 与 `bmax_table` 共用同一校验。给了 `jumps` 时 `cross` 只接受 bool 或 0/1（含 0.0/1.0），长度 1 或等于合约数（`bmax_table` 为列数）；`None`、含 `None` 或 NaN、其他值都报错。以前 `bmax_table` 用 `np.asarray(cross, bool)`，`cross=None` 静默变成"不跨财报"，NaN 变成"跨财报"。
- 张数：`split_required` 的总张数与 `strike_split_ok` 的每条腿张数都须为有限、≥ 0 的整数值（12 与 12.0 都可以）；`None`、NaN、负数、10.5 这样的非整数、字符串都报错。以前 `split_required` 用 `int()` 把 10.5 截成 10 判"不须拆"，`strike_split_ok` 把 NaN 和负数的腿静默丢掉。
- `strike_split_ok(limit=)`：显式给的 `limit` 须为有限、≥ 10 的整数（§11.7 上限的下限是 10 张）；NaN 不再回退到 `prev_volume`。`limit` 与有效的 `prev_volume` 同时给出时两者须一致（`limit == batch_limit(prev_volume)`），否则报错。
- `roll_decision`：反向不对称也报错，`allow_model_a_only` 不放行：`E_new_B` 非 None 且 ≠ 0 而 `E_new_A` 为 None。给出的数值须有限（NaN 报错；缺失用 None 表示）。

## 0. 单位与记号
| 量 | 单位 |
|---|---|
| S、K、p、bid、ask、f、c_R1、D、C、E[X]、p_min、B_max | 美元/股（每张 = 100 股） |
| T、τ、t_ex | 日历年 = 天数/365（`year_frac(t, e)`） |
| σ、μ、r | 年化；μ、r 为连续复利，μ 是**算术**总预期收益 |
| V | ln S_T 的扩散方差（无量纲）= σ²·v |
| v（`vfac`） | 方差系数：trading 口径 (N − n_ex)/252，calendar 口径 T |
| 概率 | [0, 1] |
| 年化 bid 收益率 `ann_bid_yield` | 小数（1.05 = 105%/年） |
| `ex_pct_*`、`ex_ann_*` | 百分数（占 S 的 %，按 365/DTE 年化的 %） |

模型统一写成 S_T = F·e^Y，E[e^Y] = 1：
- 模型 A：Y = −½V + √V·Z + (J − c_J)·1{跨财报}；
- 模型 B：Y = √V·ξ − ln M + (J − c_J)·1{跨财报}，M = E_ξ[e^{√V·ξ}]；
- F = F^ex = S·e^{μT} − Σ_{0<t_ex≤T} D·e^{μ(T−t_ex)}（F ≤ 0 时赔付为 0）。

## 1. 常量
`FEE=0.01`、`CR1_FIXED=0.005`、`CR1_HALF_SPREAD=0.0001`、`ERP=0.05`、`BETA_CLIP=(0.8, 2.0)`、`G_BASE=0.15`、`H_BASE=1.0`、`H_BELIEF=2/12`、`MU4_DAYS=252`、`USER_OVERVALUED`、`USER_FAIR`、`FUND_13F_TOTAL`、`DTE_MIN/DTE_MAX=25/70`、`MIN_BID=0.05`、`MAX_SPREAD=0.15`、`TIE_DECIMALS=4`、`CVAR_ALPHA=0.05`、`STRESS_Q=0.995`、`D11_DEFAULT_BP=25`、`XI_H_GRID=(10,…,50)`、`PMIN_GRID=(0.94,…,1.06)`、`BMAX_ROWS=(0.80,…,1.40)`、`TICKS={"penny": (0.01, 0.05), "nonpenny": (0.05, 0.10)}`、`PENNY_BREAK=3.00`。
与 `common.py` 重复的常量由测试核对一致。

## 2. 基础换算
| 函数 | 参数 | 返回 |
|---|---|---|
| `year_frac(t, e)` | 两个日期 | (e − t).days/365 |
| `c_r1(S)` | S（美元） | c_R1 = 0.005 + 0.0001·S（美元/股）：固定 0.005 加半个股票价差（按 0.01%·S 计），§1、§7 |
| `var_factor(T=None, N=None, n_ex=0, time_basis="trading")` | trading：N 交易时段数、n_ex 剔除的财报日数；calendar：T | v（数组） |
| `nearest_h(n_eff, grid=XI_H_GRID)` | N − n_ex | 模型 B 所用 ξ 的 h |
| `make_pricer(S, K, T, r, sigma, *, N=None, n_ex=0, time_basis="trading", **kw)` | 同 `Pricer`，按口径算 v | `Pricer`；calendar 口径禁止股息 |

财报约定（§5，由调用方判断）：t < d+1 ≤ e → `cross=True`、n_ex = |{d, d+1} ∩ (t, e]|；d ≤ e < d+1 → `cross=False`、n_ex = 1；否则 `cross=False`、n_ex = 0。

## 3. 跳空与 ξ 样本
**`JumpDist(nodes, weights)`**（冻结数据类）
- `JumpDist.from_sample(values, weights=None)`：经验节点（权重缺省等权）。可以是原始 J，也可以是标准化形状 U（§5 "共同形状 × 名字尺度"时配合 `jump_scale=s`）。
- `JumpDist.normal(sd, n=41)`：N(0, sd²) 的 Gauss–Hermite 节点。
- `.c_J(scale=1.0)`：ln Σ w·e^{s·U}（scale 可为数组）。`.normalized(scale)`：s·U − c_J。`.convolve(other)`：两次独立跳空之和。`.mean_sd(scale)`。

**`XiSample`**
- `XiSample.from_values(xi, weights=None, names=None)`：names 给定且无权重时名字等权、名字内观测等权（§4 基准）；都不给时观测等权。一个 `XiSample` 对应一个 h，调用方按 `nearest_h` 分组。
- `.prep(V)`：返回 (√V, 尾部权重累积, 尾部 e^{√Vξ}/M 累积, ln M)，按 V 缓存。`.moments()`：均值、方差、样本数。

## 4. `Pricer`（一批合约，向量化）
```python
pr = core.Pricer(S, K, T, r, sigma, vfac, *, cross=None, jumps=None, jump_scale=None,
                 div_amt=None, div_tau=None, xi=None, fee=0.01, cr1=None)
```
- 所有参数可为标量或长度 n 的数组。
- `cross`：是否跨财报（逐合约 bool 或 0/1）。**给了 `jumps` 就必须显式给 `cross`，`cross=None` 或含 None/NaN 时抛 `ValueError`**，不会静默按"不跨财报"或"跨财报"定价；不跨的合约传 `cross=False`。不给 `jumps` 时 `cross` 可省略（无跳空）。`with_spot`、`with_sigma`、`subset` 保留原 `cross`。
- `jump_scale`：逐合约尺度 s（J = s·U）。
- `div_amt`、`div_tau`：
  - 形状 (k,) 为全体共用的股息日程，(n, k) 为逐合约；NaN 表示空位。
  - `div_tau` 为除息日距 t 的日历年。
  - 只计入 0 < t_ex ≤ T 的股息。
- `xi`：给 `XiSample` 即为模型 B，否则为模型 A。
- `cr1=None` 时按 `c_r1(S)`。换现价（`with_spot`）时随 S' 重算。显式给值则固定。

| 方法 | 参数 | 返回 |
|---|---|---|
| `.model` | — | "A" 或 "B" |
| `.forward(mu, ii=None)` | μ（标量或逐合约） | F^ex |
| `.moments(mu, ii=None)` | μ | dict：`C`=E[(S_T−K)^+]、`P`=P(S_T>K)、`EST`=E[S_T·1{S_T>K}]、`F`、`t1`、`dens`（仅 A） |
| `.expected_excess(p, mu, variant="close", kappa=0.0, ii=None)` | p 卖价；variant ∈ close（到期收盘 R1）/ open（次日开盘 R1，S_open = S_T·e^ε，κ = ln E[e^ε]） | (E[X], P(被行权)) |
| `.mu_star(p, xtol=1e-12)` | p | μ*；p·e^{rT} ≤ f → −inf；括号到 \|μT\|≈600 不变号 → ±inf；T ≤ 0 → nan |
| `.sigma_star(p, mu, xtol=1e-12)` | p、μ（仅模型 A） | σ*；下端 1e-6 已不划算 → 0；σ=16 仍划算 → inf |
| `.y_quantile(q)` / `.quantile(mu, q=0.95)` | 分位 | ln(S_T/F) 的分位 / S_T 的分位（q95） |
| `.log_return_quantile(q, mu=0.0)` | 分位、μ | ln(S_T/S) 的分位（§12 R_pool：模型 B、μ=0、q=0.995、含 J） |
| `.prob_loss(p, mu)` | | P(X < 0)（到期收盘口径） |
| `.cvar(p, mu, alpha=0.05)` | | CVaR5 = 最差 α 情形的平均 X（美元/股）= p·e^{rT} − f − E[((S_T−K)^+ + c_R1·1{S_T>K})·1{S_T>q95}]/α，**含 c_R1**（v0.3 §7，与 X 的定义一致），c_R1 = 0.005 + 0.0001·S（缺省按 `c_r1(S)`）。离散分布在 q95 处有原子时加修正项 (α − P(S_T>q))·g(q)，连续时为 0 |
| `.decompose(bid, ask, mu_base)` | p = bid | dict：`friction`、`vol_premium`、`drift_cost`（带符号）、`ex`、`residual`（三项和 − ex，~1e-16）、`C_r`、`C_base`、`P_base`、`sigma_M` |
| `.model_vol()` | | σ_M(K) = Black 隐含波动（远期 F^ex(r)、年期 T）of e^{−rT}C(r) |
| `.hold_value(mu)` | | H = C(μ)·e^{−rT}（§11.3，T 为剩余期） |
| `.p_min(mu)` | | 底价 (C + f + c_R1·P)·e^{−rT} |
| `.p_min_delta(mu)` | | Δ_M = ∂p_min/∂S（解析；模型 B 取几乎处处导数） |
| `.p_min_grid(mu, mults=PMIN_GRID)` | | (mults, 表 (n, 7))：S' = S × 0.94…1.06 |
| `.with_spot(S_new)`、`.with_sigma(sigma_new)`、`.subset(idx)` | | 新 `Pricer` |

**`contract_metrics(pr, bid, ask, mus, mu_base, dte, with_sigma_star=True, alpha=0.05)`**：返回 pandas.DataFrame，一行一个合约，按 §7 输出 p = bid 下的全部模型指标。
- 输入：`mus` 为 {名: μ}，可直接用 `mu_scenarios()` 的 mu0–mu4。
- E[X] 列：`ex_<名>`、`ex_pct_<名>`、`ex_ann_<名>`，另有 `ex_base`、`ex_pct_base`、`ex_ann_base`。
- 其他模型指标：`mu_star`、`sigma_star`、`p_assign`、`p_loss`、`cvar5`、`p_min`，以及三项分解 `friction`、`vol_premium`、`drift_cost`、`decomp_residual`。
- 比较用：`sigma_M`、`ann_bid_yield`、`spread`。
- 模型 B 的定价器不输出 σ*、三项分解和 σ_M。

## 5. 已实现 X（§2，逐笔，美元/股）
| 函数 | 公式 |
|---|---|
| `x_expiry(p, S_T, K, T, r, fee, cr1=None)` | p·e^{rT} − f − (S_T−K)^+ − c_R1·1{S_T>K}；cr1 缺省 c_r1(S_T) |
| `x_expiry_open(p, S_T, S_open, K, T, r, fee, cr1=None)` | 被行权时用 S_open 替换 S_T |
| `x_buyback(p, a_tau, T, tau, r, fee)` | p·e^{rT} − f − (a_τ + f)·e^{r(T−τ)} |
| `x_early_exercise(p, S_tau, K, D, T, tau, r, fee, cr1=None)` | p·e^{rT} − f − (S_τ−K)·e^{r(T−τ)} − c_R1 − D |

## 6. 漂移（§6）
| 函数 | 说明 |
|---|---|
| `mu1(r, beta)` | r + clip(β, 0.8, 2.0)·5% |
| `reversion_avg(T, g=0.15, H=1)` | ln(1+g)(1 − 2^{−T/H})/T；T=0 时取瞬时 ln(1+g)·ln2/H |
| `mu2(mu_1, T, g, H)`、`mu3(mu_1, T, g)` | μ1 − reversion_avg（μ3：H = 2/12） |
| `g_star(mu_1, mu_s, T, H=1)` | exp((μ1 − μ*)T/(1 − 2^{−T/H})) − 1；≤ 0 表示不需要高估 |
| `mu4_from_prices(prices, n=252)` | (μ4, 信息)：ln(P_end/P_start)·252/n + ½·252·mean(r²)；不足 n+1 个价格 → (nan, 样本不足) |
| `mu_scenarios(ticker, r, beta, T, mu4=nan, g=0.15)` | dict mu0–mu4、mu_base、base_key。μ2/μ3：高估四只按公式，MU HBM = μ1，其余 nan。基准：高估四只用 μ2，其余用 μ1 |

## 7. 过滤、容量、最小变动价位（§7、§9.1、§11.7）
- `spread_ratio(bid, ask)`：(a−b)/m；报价无效时为 nan。
- `capacity(oi, volume)`：返回 `cap_oi`、`cap_vol`、`cap_batch`、`cap`、`binding`。
  - `cap_oi` = floor(OI/5)；`cap_vol` = 3·成交量；`cap_batch` = 5 × max(10, floor(成交量/2))。
  - `cap` 取三者最小。`binding` 是起约束的一项，并列时用 '+' 连接。
- `filters(bid, ask, oi, volume, n_contracts)`：返回 `pass_bid`、`pass_spread`、`pass_oi`、`pass_capacity`、`pass_all`，外加价差与容量各项。
- `tick_size(price, tick_class)`：tick_class 取 "penny" 或 "nonpenny"（也接受 "non-penny"）。
- `round_sell_up(price, tick_class)`：卖价向上取整，跨 3 美元时改用高档价位。`round_buy_down(...)`：买价向下取整。
- `infer_tick_class(quotes)`：返回 (类别, 证据)。判断不了时给 nonpenny，这种价位在两类中都合法。

## 8. 选约与压力（§9.2、§12）
| 函数 | 说明 |
|---|---|
| `rank_user_rule(ok, ann_yield, p_assign, dte, strike)` | 通过者下标：年化 bid 收益率按 0.01pp 取整降序 → P(被行权) 升 → DTE 升 → K 降 |
| `rank_control_rule(ok, ann_ex, dte, strike)` | 年化 E[X\|μ_base] 降序 → DTE 升 → K 降 |
| `stress_loss(S, K, p, T, r, R_stress, n_contracts=1)` | [(S·e^R − K)^+ − p·e^{rT} + f] × 100 × 张数（美元，可为负） |
| `usd_to_bp(usd)` | 占 13F 总市值的 bp |
| `name_budget(d11_bp, mv_name, mv_ab_total)` | 名字预算（美元） |
| `d11_required(loss_usd, mv_name, mv_ab_total)` | 使预算覆盖该损失所需的 D11（bp） |
| `select_with_stress(order, loss_per_contract, budget_usd, n_target, n_20pct)` | 见下 |
| `max_n_day_log_gain(close, N)` | R_own（含财报日）；样本不足 → nan |
| `r_stress(R_own, R_pool)` | max(R_own, R_pool)；R_own 为 nan 时取 R_pool |
| `basket_worst_window(prices, weights, h=42)` | 市值加权、每日再平衡篮子的最大 h 日涨幅窗口：start/end（行下标）、basket_gain、name_gain（无完整历史为 nan） |

`select_with_stress` 的返回：
- `status` 取四种值：
  - `no_sell`：没有更划算的合约，本期不卖；
  - `ok`：按排序第一张通过预算的合约，张数不变；
  - `reduced`：没有一张通过，取压力最小的一张并减少张数，减后仍 ≥ 20% 覆盖；
  - `below_20pct`：减后低于 20% 覆盖，即"限额下达不到 20% 覆盖"。不得自动执行，交用户决定。
- 其他键：`pick`、`n`、`n_tested`、`loss_usd`、`loss_20_usd`。`loss_20_usd` 传给 `d11_required`，得到选项 (a) 所需的 D11。

## 9. 覆盖（§10）
- `contracts_for(shares, coverage)`：floor(股数 × 覆盖/100)，整数运算。
- `coverage_decision(pass_B, mu4, mu_star, stress_ok_30, capacity_ok_30)`：返回 (0.30 或 0.20, 条件 dict)。mu4 为 nan 时按不满足处理。

## 10. 持仓管理（§11）
| 函数 | 说明 |
|---|---|
| `hysteresis(entry_spread, tick)` | h = max(2·tick, 0.25·入场价差) |
| `weekly_remaining(N_total, step=5)` | 列：剩余交易日 [N, N−5, …] |
| `bmax_table(S_entry, K, mu_base, r, sigma, tau, vfac, cross, *, T_entry=None, jumps=None, jump_scale=1, div_amt=None, div_tau_entry=None, fee, h, rows=BMAX_ROWS, tick_class=None)` | 返回 (rows, 表 (13, 列数))。B_max = C(μ_base\|S,τ)e^{−rτ} − f − h（模型 A，参数入场冻结）。`tau`、`vfac`、`cross` 每列一个值，由调用方按交易日历算出。给了 `jumps` 时 `cross` 的校验与 `Pricer` 相同（`None` 或含 None/NaN 报 `ValueError`）；不给 `jumps` 时 `cross` 不起作用，可为 `None`。给 `tick_class` 时向下取整。B_max ≤ 0 的格为 nan，表示不买回 |
| `roll_decision(H_A, ask, E_new_A, h, H_B=None, E_new_B=None, fee=0.01, *, allow_model_a_only=False)` | 换约须 H_A − (a+f) + E_new > h（严格大于），且模型 B 同号（§11.3）。**缺模型 B 输入时抛 `ValueError`**：H_B 为 None；或有新合约（E_new_A 非 None 且 ≠ 0）而 E_new_B 为 None。只有显式 `allow_model_a_only=True` 才放行（H_B 缺失 → 只按 A；E_new_B 缺失 → 用 E_new_A），并写进 note。无新合约时 E_new_B 缺省为 0。反向不对称（E_new_B 非 None 且 ≠ 0 而 E_new_A 为 None）一律 `ValueError`，`allow_model_a_only` 不放行。NaN 输入报 `ValueError`。返回 roll、gain_A、gain_B、Q、note |
| `expiry_buyback(S, K, bid, ask, tick_class, trigger=0.97)` | 返回 (是否提交, 限价)。限价 = max(0, S−K) + ½价差 + 1 tick，再向上取整 |
| `r1_open_limit(prev_close)` | 前一日收盘 × 1.05，按 0.01 向上取整 |
| `early_exercise_expected(S, K, bid, D, ex_before_expiry)` | 价内，且 b − (S−K) < D，且除息日在到期前 |
| `order_ladder(bid, ask, p_floor, tick_class)` | 返回 [(美东时间, 限价)]。10:00 起每 30 分钟降一档，档距 max(tick, (mid − p_floor)/4)，最低到 max(bid, p_floor) |
| `one_shot_price(bid, ask, p_floor, tick_class)` | max(mid − ¼价差, p_floor)，向上取整 |
| `fill_prices(bid, ask, tick_class)` | 成交价三档：bid、mid、bid − tick |
| `batch_limit(prev_volume)` | 某个行权价一日的分批上限 = max(10, floor(前一日成交量 × 50%))（张）；成交量缺失（None/NaN）时取下限 10，只供排分批用（每日张数取小是保守的），不能用来判断要不要拆分 |
| `split_required(n_total, prev_volume)` | 总张数 > `batch_limit(所选行权价的前一日成交量)` 时才需要拆分（v0.3 §11.7）。总张数 ≤ 10 恒为 False；总张数 > 10 而成交量缺失（None/NaN）时**报 ValueError**，不把缺失当 0。总张数须为有限、≥ 0 的整数值，否则 ValueError（不截断） |
| `batch_plan(n_total, prev_volume, days_max=None)` | 逐日张数，每日 ≤ `batch_limit(prev_volume)` |
| `strike_split_ok(counts, prev_volume=None, *, limit=None)` | v0.3 §11.7。`prev_volume` 是**所选（首选）行权价**的前一日成交量，`limit` 直接给该行权价一日分批上限（给了就不看 `prev_volume`）。总张数 ≤ 上限：只有**单一行权价**合规，多个行权价（不必要的拆分）不合规；总张数 > 上限：单一行权价不合规，多个行权价须 ≤ 3 个且单一行权价 ≤ 总张数的 60%。两者都缺失（None/NaN）时只知上限 ≥ 10：总张数 ≤ 10 照上判定；总张数 > 10 时无论一个还是多个行权价都**报 ValueError**（答案取决于未知的上限，不静默放行也不静默拒绝），调用方须传所选行权价的 `prev_volume` 或 `limit`。每条腿张数须为有限、≥ 0 的整数值；显式 `limit` 须为有限、≥ 10 的整数，且与同时给出的有效 `prev_volume` 一致；否则 ValueError。每个行权价是否通过 §9 由调用方检验 |
| `spot_in_band(S_live, S_decision, band=0.06)` | 实时价在底价表 ±6% 内 |

## 11. 其他
- `black_price(F, K, T, r, sigma)`：Black-76 call。
- `black_implied_vol(price, F, K, T, r)`：隐含波动；价格越界时为 nan。

## 12. 数值与性能
- 根求解用向量化 Illinois 割线法，每 4 步强制二分一次，因此对模型 B 的阶梯型 E[X] 也能收敛。μ*、σ* 的括号扩展与 `select_calls` 相同，xtol = 1e-12。
- 模型 A 的跳空矩阵按 200 万元素分块计算。模型 B 按 V 分组预计算尾部累积和，每次定价只需对 ξ 的排序数组做 searchsorted，复杂度 O(n·m·log n_ξ)。
- 计时见 `tests/test_run_manifest.json` 的 `benchmark_10k`，测试条件为 10,010 张合约、400 个跳空节点、5 万个 ξ。

## 13. 测试
```
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/model/tests/run_tests.py
```
- 运行全部单元测试和 10k 计时，写运行清单 `tests/test_run_manifest.json`。清单记录输入 sha256、参数、关键偏差和计时。
- 只跑单元测试：`python3 -W ignore -m unittest discover -s src/cc14/model/tests -v`。
