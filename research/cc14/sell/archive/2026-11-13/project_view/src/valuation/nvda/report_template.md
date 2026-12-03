# NVIDIA（NVDA）估值分析

> **数据截止**：股价为 2026-09-25（周五）收盘价 {{price}}；财务数据截至 Q2 FY27（季末 2026-07-26，10-Q 于 2026-08-26 提交）；一致预期取自 2026-09-28 可见页面（S&P Global 页面更新日为 2026-09-21）；无风险利率为美国财政部 2026-09-25 公布的 10 年期国债收益率 {{ust10}}。编写日为 2026-09-28。
>
> **财年**：NVIDIA 财年在 1 月底结束。FY2027 = 2026-01-26 至 2027-01-31（53 周，Q4 为 14 周）；FY2028 大致对应 2027 自然年。
>
> **标注**：
> - 【事实】可在所列来源逐字核对。
> - 【推算】由事实按写明的公式计算。
> - 【假设】/【判断】分析者的判断，附依据。
>
> 文中数字全部由 `src/valuation/nvda/` 下的脚本生成，文字引文由 `check_web_facts.py` 逐字比对原文（第 8 节）。
>
> **结论**：综合估值中值 {{fair_mid}}（相对现价 {{fair_mid_up}}），合理区间 {{fair_low}}–{{fair_high}}。现价落在区间下沿（区间内 {{pos_in_range}} 的位置），判断为"合理，略偏低估"，**估值打分 {{score}}/10**。这个结论依赖 FY2027–FY2029 一致预期兑现，而 FY2029 只有 {{nq29_n}} 位分析师覆盖（第 3、5 节）。

---

## 1. 公司业务与竞争格局

### 1.1 核心业务构成与最新营收占比

【事实】自 FY27 Q1 起，NVIDIA 按"市场平台"披露两块业务：
- **数据中心**：细分为超大规模云（Hyperscale）与 AI 云、工业与企业（ACIE）；
- **边缘计算**：包括原来的游戏、专业可视化、汽车、OEM 等。

{{T:seg_platform}}

来源：Q2 FY27 CFO 解读（8-K 附件 99.2，2026-08-26）。Q2 公司把一家客户从 ACIE 重分类到 Hyperscale，并重述了上期数据。

{{T:seg_report}}

- 【事实】**数据中心占比继续上升。** FY2026 全年占收入 {{fy26_dc_share}}（旧口径；游戏占 {{fy26_gaming_share}}），Q2 FY27 升至 {{q2_dc_share}}。Q2 FY27 各块占总收入：Hyperscale {{q2_hyper_share_tot}}；ACIE {{q2_acie_share_tot}}（同比 {{q2_acie_yoy}}）；边缘计算 {{q2_edge_share}}。主权 AI 收入"grew 35% sequentially and more than tripled year-over-year in Q2"（电话会）。
- 【事实】**计算与网络的拆分。** Q1 FY27 是最后一次按旧子市场披露：计算 {{q1_compute_yi}} 亿美元，网络 {{q1_network_yi}} 亿美元，网络占数据中心 {{q1_network_share_dc}}。
- 【事实】**客户高度集中**（10-Q）：
  - Q2 FY27 一家直接客户占总收入 {{F:sec_cust_q2|pct}}；FY27 上半年三家直接客户分别占 {{F:sec_cust_h1|pct}}。
  - 2026-07-26 的应收账款中，五家直接客户分别占 {{F:sec_ar_conc|pct}}。
  - 10-Q 原文还提到一家 AI 公司通过云服务商间接采购："one AI research and deployment company contributed a meaningful amount of our revenue"。
- 【事实】**地域**（按直接客户总部所在地，不等于最终使用地），Q2 FY27：
  - 美国 {{geo_us_yi}} 亿美元（{{geo_us_share}}）；
  - 台湾 {{geo_tw_yi}} 亿美元（{{geo_tw_share}}）；
  - 中国含香港 {{geo_cn_yi}} 亿美元（{{geo_cn_share}}）。
  - Q3 指引明确不含中国数据中心计算收入："not assuming any Data Center compute revenue from China"。
- 【事实】**管理层口径**（Q2 FY27 电话会，2026-08-26）：
  - FY2028 收入增长约 {{F:call_fy28_70pct|pct}}，并说明"This is a supply-constrained outlook"；
  - Vera Rubin 在 Q3 约占数据中心收入的 {{F:call_rubin_20pct_q3|pct}}；
  - 每 GW 装机对应的 NVIDIA 收入机会，Hopper、Blackwell、Vera Rubin 依次约为 {{F:call_per_gw|yi}} 亿美元；
  - GTC 2026（2026-03-16）口径："Huang said he now sees at least $1 trillion in revenue from 2025 through 2027"（Blackwell 加 Rubin）。

### 1.2 主要护城河（基于可核对的事实）

1. **定价权与盈利能力。**【事实】Q2 FY27 GAAP 毛利率 {{gm_q227}}，营业利润率 {{opm_q227}}；TTM 自由现金流（公司口径）{{fcf_ttm_company_yi}} 亿美元。同期 AI 半导体同业的 TTM 营业利润率中位数为 {{peer_med_opm}}（第 4 节）。
2. **卖整机柜，不只卖芯片。**
   - 【事实】单 GW 收入机会逐代上升（{{F:call_per_gw|yi}} 亿美元），产品覆盖 GPU、Vera CPU、NVLink、InfiniBand/以太网和 Groq LPU。
   - 【事实】管理层预计 FY2028 CPU 收入"more than double"。
3. **锁定上游产能。**
   - 【事实】供应与产能承诺从上季的 {{supply_prev_yi}} 亿美元增至 {{supply_now_yi}} 亿美元，主要用于采购存储；全部承诺合计 {{F:sec_total_commit|yi}} 亿美元（CFO 解读）。
   - 【事实】TSMC（2026-07-16）："our packaging capacity is so tight that now it's limiting my customers' growth"。
   - 【事实】Morgan Stanley 估计 NVIDIA 获得的 CoWoS 产能份额：2026 年 {{cowos_26}}，2027 年 {{cowos_27}}。
   - 在产能受限时，锁定上游产能本身就是进入壁垒。
4. **软件与生态。**
   - 【事实】SemiAnalysis（2026-02-16）的推理基准结论："AMD's performance is currently not competitive with Nvidia's"。
   - 管理层称其平台运行全部主流闭源和开源模型；这是公司自述，没有第三方逐项核验。
5. **市场份额。**【事实】Bloomberg Intelligence（2026-01-12，收入口径）："Nvidia will command 70-75% of the AI accelerator market through 2030"。

### 1.3 主要竞争威胁（基于事实）

1. **定制 ASIC 放量**，这是对份额最直接的威胁。
   - 【事实】Broadcom FQ3 FY26 AI 半导体收入 {{F:avgo_ai_q3|yi}} 亿美元（"grew 221% year-over-year"）。公司称已锁定供给，FY27 AI 收入约 {{F:avgo_ai_fy27|yi}} 亿美元；单 GW 内容量 {{F:avgo_per_gw|yi}} 亿美元；共有"six XPU customers"，其中 Anthropic 2027 年新增"another 5 GW of TPU v8i in 2027"。
   - 【事实】AWS 自研芯片业务年化收入超过 {{F:aws_chips_runrate|yi}} 亿美元。
   - 【事实】OpenAI 称其 Jalapeño 芯片的单位功耗 AI 工作量是 GB200/GB300 的"1.5 to 1.9 times"（公司自述）。
   - 【事实】按出货量计算：
     - TrendForce 预计 2026 年 AI 服务器中 GPU 占 {{tf_gpu}}、ASIC 占 {{tf_asic}}；
     - DIGITIMES Research 预计 ASIC 出货量 2027 年首次超过 GPU（"15.3 million units"）；
     - Counterpoint 预计 ASIC"will cross the 15-million mark in 2028, surpassing data center GPU shipments"。
2. **AMD 进入整机柜竞争。**
   - 【事实】AMD Q2 2026 数据中心收入 {{F:amd_dc_q2|yi}} 亿美元（"up 107% year-over-year"）。Helios 机柜"initial shipments on track to begin later this quarter and ramp through the fourth quarter and into 2027"。
   - 【事实】AMD 已签协议："Deploy 6 Gigawatts"（OpenAI，首个 1GW 从 2026 年下半年开始）；"Deploy 6 Gigawatts"（Meta，获"a performance-based warrant for up to 160 million shares"）；"Deploy Up to 2 Gigawatts"（Anthropic，"first gigawatt beginning in the first half of 2027"）。
   - 【事实】AMD 目标是 2027 年 AI 收入达到"tens of billions"。
3. **中国市场基本丢失，本土替代品在成长。**
   - 【事实】10-Q 原文："we were effectively foreclosed from competing in China's data center computing/compute market"。FY27 上半年计提 H200 相关存货与采购义务 {{F:sec_h200_charge|yi}} 亿美元。
   - 【事实】H200 获美方许可后，2026 年 5 月"not a single delivery has been made"（Reuters）；8 月字节跳动和腾讯"each taken delivery of roughly 10,000"（FT 经 Tom's Hardware）。黄仁勋称 NVIDIA 在中国的份额已"effectively fallen to zero"。
   - 【事实】华为预计 2026 年 AI 芯片收入 {{F:huawei_ai_rev_2026|yi}} 亿美元（FT 经 Tom's Hardware，2026-05-01）。
   - 【事实】中国反垄断机构 2025-09-15 初步认定 NVIDIA 违反 Mellanox 收购承诺，调查仍在进行。
4. **存储成本上涨，毛利率下调。**
   - 【事实】管理层称面临"extreme pricing conditions in memory"。
   - 【事实】毛利率指引："We expect margins to bottom in Q4 in the 71% to 72% range before settling at 72% to 73% in fiscal year 2028"。5 月时的指引还是"we are still expecting to be in the mid-70s"。
5. **客户集中，且需求依赖 NVIDIA 自身的资产负债表。**
   - 【事实】管理层预计，靠 NVIDIA 资产负债表支持的 AI 实验室需求约占明年业务的四分之一："roughly a quarter of our business next year"。公司也承认这些实验室"growing faster than what their balance sheets and credit profiles can support"。
   - 【事实】已向前沿 AI 实验室投资近 {{F:call_labs_50b|yi}} 亿美元（电话会）。其中 OpenAI {{F:openai_30b|yi}} 亿美元（2026-03，CNBC）；2025 年 9 月意向书中的最高额度，黄仁勋称"not in the cards"。另有：
     - 推动与六家机构组建的算力融资平台（"to mobilize over $500 billion of third-party capital"，尚无最终协议）；
     - 为 SB Energy/OpenAI 的 PORTS-Pike 园区提供担保，上限 {{F:sec_sb_energy_cap|yi}} 亿美元；另有 AI 云土地、电力和厂房担保 {{F:sec_lps_guarantee|yi}} 亿美元；
     - 与 AI 云签订的算力回购承诺 {{F:sec_ai_cloud_commit|yi}} 亿美元（通常 6 年期）。
   - 【事实】DSO 从 {{dso_prev}} 天升到 {{dso_now}} 天，原因是向部分投资级客户提供了更长的付款期。
   - 【事实】外部批评：
     - Morgan Stanley 信用研究估计"$200 billion of all-in credit exposure by the end of calendar 2028"；
     - Bernstein 称此类交易"will clearly fuel 'circular' concerns"；
     - Michael Burry 批评"circular spending to biblical proportions"。
   - 【事实】公司回应："some will call this circular financing. We see it differently."以及"We're not making loans."
6. **路线图执行与监管。**
   - 【事实】SemiAnalysis 称"Kyber NVL144 rack architecture has been delayed to 2028"，NVIDIA 回应"Our roadmap is intact"（CNBC，2026-07-06）。
   - 【事实】美国司法部就 Groq 交易向 NVIDIA 发出"formal demand for information"（TechTarget 引 NYT，2026-09）。欧盟委员会在"an antitrust investigation into Nvidia"中向业内问询（Capitol Forum，2026-02）。法国竞争局称"We are nearing the end of the investigation"（Reuters，2026-07）。

---

## 2. 最新财务与运营数据

**数据来源**：
- 季度与年度 GAAP 数据取自 SEC XBRL companyfacts（NVIDIA 10-Q/10-K）。Q4 与单季现金流由年初至今累计值相减得到。XBRL 中 FY2016–FY2023 部分季度的资本开支缺失，用 10-K/10-Q 原文现金流量表补齐；两者都有时逐期核对，差异为 0。
- 非 GAAP EPS、公司口径 FCF 和股权投资收益取自各季财报新闻稿（8-K 附件 99.1）。

**截止日**：Q2 FY27（2026-07-26），10-Q 于 2026-08-26 提交。

### 2.1 最近 8 个季度

{{T:fin_quarterly}}

ᵃ 旧口径，不含 SBC。自 FY27 Q1 起，公司非 GAAP 口径不再剔除 SBC，并按新口径重述了 Q1 FY26、Q2 FY26、Q4 FY26。Q3 FY25、Q4 FY25、Q3 FY26 的新口径值尚未公布。

### 2.2 年度与 TTM

{{T:fin_annual}}

### 2.3 读表要点

- 【推算】**GAAP 净利润里有投资收益。** TTM GAAP 净利润 {{ttm_ni_yi}} 亿美元中，包含股权投资税前净收益 {{ttm_eq_gain_yi}} 亿美元，按 16% 税率近似折算后约占 {{eq_gain_share_ttm}}。因此 GAAP P/E 会低估经营性 P/E，第 4 节同时给出非 GAAP P/E。ROE 剔除这部分收益后为 {{roe_ttm_ex}}，不剔除为 {{roe_ttm}}。
- 【推算】**Q2 现金流被营运资本占用。** Q2 FY27 经营现金流低于净利润：应收账款比上季末增加 {{ar_incr_q2_yi}} 亿美元，存货增加 {{inv_incr_q2_yi}} 亿美元（公司称为 Q3 起的 Vera Rubin 备货），DSO 为 {{dso_now}} 天。
- 【事实】**资产负债表**（2026-07-26）：
  - 现金与有价债券 {{q2_cash_debtsec_yi}} 亿美元；
  - 上市股权投资 {{F:sec_mkt_eq|yi}} 亿美元，非上市股权投资 {{F:sec_nonmkt|yi}} 亿美元；
  - 债务账面值 {{q2_debt_yi}} 亿美元（2026 年 6 月发行 {{F:sec_notes_25b|yi}} 亿美元优先票据），公允价值 {{debt_fv_yi}} 亿美元；
  - 股东权益 {{q2_equity_yi}} 亿美元。
- 【事实】**资本回报。** Q2 回购 {{buyback_q2_yi}} 亿美元，派息 {{div_q2_yi}} 亿美元（季度股息每股 {{div_q}} 美元）。管理层称年初至今回报了 FCF 的 {{F:call_capital_return|pct}}。
- 【推算】**增长质量。**
  - FY2023–FY2026 收入年化增长 {{rev_cagr_3y}}，GAAP 净利润年化增长 {{ni_cagr_3y}}。
  - GAAP 营业利润率从 Q3 FY25 的 {{opm_q325}} 升至 Q2 FY27 的 {{opm_q227}}；FY2017–FY2022 这一比率在 {{opm_hist_lo}}–{{opm_hist_hi}} 之间。
  - ROE 过去 8 个季度都在 100% 以上。
  - 【判断】这样的回报水平很难长期保持，这是 DCF 假设利润率回落的主要依据。

---

## 3. 分析师一致预期

**数据来源**：
- S&P Global Market Intelligence：经 Yahoo Finance/yfinance 与 stockanalysis.com 获取，两处数值一致；页面更新日 2026-09-21，取回日 2026-09-28。
- Zacks：经 zacks.com 与 Nasdaq.com 接口，取回日 2026-09-28。
- MarketBeat、TipRanks：取回日 2026-09-28。

### 3.1 年度收入与 EPS

{{T:cons_annual}}

ᵇ 口径不一致。FY2027 预期已按新口径（含 SBC）计算，但同比基数 FY2026 EPS {{fy26_eps_old}} 是旧口径（不含 SBC）。【推算】新口径的 FY2026 EPS 约为 {{fy26_eps_new_approx}}：Q1、Q2、Q4 用公司重述值；Q3 FY26 公司未重述，用旧口径扣除税后 SBC 近似为 {{q3fy26_new_approx}}。以此为基数，FY2027 增速约 {{fy27_g_consistent}}，比页面显示的 {{fy27_g_page}} 高约 {{fy27_g_gap}} 个百分点，即页面增速被低估。数据源没有说明每位分析师用的是哪种口径。

- 【事实】**更远年份**（Zacks，经 Nasdaq.com）：
  - FY2029 EPS 均值 {{fy29_eps_nq}}，{{nq29_n}} 位分析师，区间 {{nq29_lo}}–{{nq29_hi}}；
  - FY2030 EPS {{fy30_eps_nq}}，仅 {{nq30_n}} 位分析师。
  - S&P Global 的 FY2029 预期需付费，未取得。
- 【推算】**FY2029 相对 FY2028 的 EPS 增长**：以 S&P 的 FY28 为基数为 {{fy29_eps_growth_vs_sp}}，以 Zacks 的 FY28 为基数为 {{fy29_eps_growth_vs_zk}}。BofA 给出的 FY29 EPS 为 {{bofa_fy29}}（CNBC 转引）。
- 【推算】**FY2028 收入**：管理层指引增长约 {{F:call_fy28_70pct|pct}}，按 FY27 一致预期算约 {{fy28_guide_yi}} 亿美元，高于 S&P 一致预期 {{fy28_rev_cons_yi}} 亿美元，说明部分分析师还没有更新。财报前，LSEG 一致预期的 FY2028 增速是 {{F:lseg_fy28_44|pct}}。
- 【事实】**FY2028 分歧很大**：S&P 口径区间为 {{fy28_rev_low_yi}}–{{fy28_rev_high_yi}} 亿美元。

### 3.2 季度预期与公司指引

{{T:cons_quarterly}}

### 3.3 分析师目标价

{{T:cons_pt}}

- 【推算】**S&P Global 口径**：
  - 均值 {{pt_mean}}（相对现价 {{pt_mean_up}}）；
  - 中位数 {{pt_median}}（{{pt_median_up}}）；
  - 最高 {{pt_high}}，最低 {{pt_low}}（{{pt_low_up}}）。
- 【推算】**Yahoo 列出的各机构最新目标价**：
  - Q2 财报（2026-08-26）之后给出目标价的 {{pt_post_n}} 家机构：中位数 {{pt_post_median}}，四分位 {{pt_post_q25}}–{{pt_post_q75}}；
  - 其中 {{pt_raised_n}} 次为上调，上调幅度中位数 {{pt_raise_median}}；
  - 近 6 个月有目标价的 {{pt_recent_firms}} 家机构，四分位为 {{pt_q25_recent}}–{{pt_q75_recent}}。

### 3.4 评级分布

{{T:cons_ratings}}

【事实】Zacks 平均经纪商评级（ABR）为 {{zacks_abr}}（1 = 强烈买入）。Yahoo 页面同样是 {{yahoo_rec_total}} 家，但"强烈买入/买入"和"卖出/强烈卖出"的标签与 S&P 口径对调，本文以 S&P 口径为准。

### 3.5 一致预期的修正趋势

{{T:cons_trend}}

- 【推算】FY2028 EPS 预期 90 天内上修 {{fy28_eps_rev_90d}}，FY2027 上修 {{fy27_eps_rev_90d}}；近 30 天 FY2028 上调 {{fy28_up30}} 家、下调 {{fy28_dn30}} 家。上修集中在 8-26 财报之后，直接原因是管理层给出约 {{F:call_fy28_70pct|pct}} 的 FY2028 增长指引。
- 【事实】Zacks"Most Recent Consensus"的 FY28 EPS 为 {{zacks_recent_fy28}}，高于其均值 {{zacks_mean_fy28}}，说明均值仍在追赶。评级结构过去 12 个月基本不变（3.4 节）：修正的是盈利预期，不是评级。

---

## 4. 相对估值与历史分位数

**基础数据**：
- 价格：2026-09-25 收盘 {{price}}。
- 市值：{{mcap_wanyi}} 万亿美元，按 7/26 流通股 {{shares_out_yi}} 亿股计算。
- EV：{{ev_wanyi}} 万亿美元（加债务、减现金与有价债券，不扣除股权投资）。

### 4.1 当前主要估值倍数

{{T:mult_now}}

**PEG 的局限**：用 FY2028 单年 EPS 增速（{{fy28_eps_growth}}）算出的 PEG 为 {{peg1}}。它只说明市场没有为这一年的增长付费，不代表估值便宜到这种程度。用 FY2026→FY2029 年化增速计算更稳健，但 FY2029 覆盖的分析师很少。

### 4.2 历史分位数（过去 10 年，日频）

**口径**：point-in-time，每个交易日只使用当天已公开的 10-Q/10-K。市值 = 收盘价 × 最近一期封面流通股数（已做拆股调整）；TTM 取最近 4 个已公布财季。样本为 2016-09-26 至 2026-09-25，共 {{n_days_10y}} 个交易日。

{{T:mult_hist}}

**当前 TTM P/E 为 {{h10_pe_ttm_gaap_cur}} 倍，而 4.1 表为 {{pe_ttm_gaap}} 倍**：前者用"市值 ÷ TTM 净利润"，与历史序列同口径；后者用"价格 ÷ 稀释 EPS"。

- 【推算】**按利润算，在 10 年低端。** 当前 TTM P/E 与 EV/EBITDA 分别位于 10 年分布的 {{h10_pe_ttm_rank}} 与 {{h10_ev_ebitda_ttm_rank}} 分位，在 5 年分布中均约为 {{h5_pe_ttm_rank}} 分位。
- 【推算】**按收入和账面算，在中间。** EV/Sales 与 P/B 位于 10 年分布的 {{h10_ev_sales_ttm_rank}} 与 {{h10_p_b_rank}} 分位。原因是 GAAP 营业利润率已从 FY2017–FY2022 的 {{opm_hist_lo}}–{{opm_hist_hi}} 升到 {{opm_q227}}：收入倍数不低，利润倍数低。
- 【判断】高增长期的 TTM 倍数会系统性偏高，因为分母滞后；2023–2024 年正是如此。所以这组分位数高估了历史上的常态倍数。
- **远期 P/E 和 PEG 的 10 年分位数：数据不可得。**
  - 原因：需要每日的点时点一致预期历史（Bloomberg BEst、FactSet 或 I/B/E/S 快照），免费来源只有当前值；用今天的预期回填历史会产生前视偏差。
  - 可用的第三方参照：
    - 【事实】Zacks（2026-09-18）："{{zacks_fwd_now}}X forward 12-month earnings multiple, reflecting a high discount relative to the {{zacks_fwd_5y}}X five-year median"。
    - 【事实】Bloomberg（经 Quartz，2026-09-22）：NVDA 处于"lowest valuation in more than a decade"。
  - 两条都说明远期 P/E 处于 5–10 年低位，但给不出 25/50/75 分位数。

### 4.3 与可比公司对比（2026-09-25）

**口径**（统一自算）：
- TTM 取最近 4 个季度；EV 剔除租赁。
- NTM EPS 按财年剩余天数混合 FY1/FY2；PEG = NTM P/E ÷ FY2 EPS 增速。
- TSM 财务数据按 2026-09-25 汇率由新台币换算。
- 数据来自 yfinance 财报与 S&P Global 一致预期。

{{T:peers}}

注：GOOGL 的 FY2026 EPS 一致预期包含 2026 年上半年的大额股权投资收益（见本项目 `research/phaseA/E_valuation_methods.md` §6.2），因此 FY2 EPS 增速为负，其 P/E 与 PEG 不可比。

- 【推算】NVDA 的 NTM P/E 为 {{pe_ntm}} 倍，相对 AI 半导体中位数（{{peer_med_pe_ntm}} 倍）为 {{nvda_vs_peer_pe_ntm}}，相对 AVGO 为 {{nvda_vs_avgo_pe_ntm}}，相对 TSM 为 {{nvda_vs_tsm_pe_ntm}}。同时，NVDA 的 TTM 营业利润率 {{nvda_opm}} 约为同业中位数 {{peer_med_opm}} 的两倍，FY2 EPS 增速也高于多数同业。
- 【判断】**同业中位数参考价值有限**，因为它被 ARM、AMD、MRVL 这类低利润、高预期增速的公司抬高。规模与利润结构最接近的是 AVGO 和 TSM。
- 【判断】**MU 的 NTM P/E 只有 {{mu_pe_ntm}} 倍**，说明市场一贯给"周期高点的盈利"低倍数。NVDA 的折价部分也反映了同样的担忧。

### 4.4 与标普 500 及半导体 ETF 对比

{{T:vs_index}}

- 【推算】按远期 P/E，NVDA 相对 S&P 500 为 {{vs_spx_fwd}}，相对信息技术板块为 {{vs_it_fwd}}（负值为折价）。
- 【判断】按 TTM 口径，NVDA 相对 SOXX 和 SMH 大幅折价。但这两只 ETF 的 P/E 被低盈利持仓推高，口径也不同，只能作方向参考。
- 【事实】FactSet 预计 S&P 500 CY2026 EPS 增长 {{spx_eps_cy26}}、CY2027 增长 {{spx_eps_cy27}}；NVDA FY2028（约等于 CY2027）EPS 一致预期增长 {{fy28_eps_growth}}。

### 4.5 相对估值的客观判断

- **按利润算的倍数**（TTM/远期 P/E、EV/EBITDA）：处于自身 5–10 年低位，低于 S&P 500、信息技术板块和 AVGO/TSM，而 NVDA 的增长与利润率都更高。
- **按收入和账面算的倍数**（EV/Sales、P/B）：处于历史中位附近，不算便宜。
- 【判断】市场没有为高增长付溢价，而是在为"当前利润率和增速能维持多久"打折，这是周期股在盈利高点时的典型定价方式。所以相对估值显示便宜，但它回答不了两个问题：利润率会不会回落，整个 AI 半导体板块是否整体高估。这两点由第 5 节的 DCF 处理。

---

## 5. 绝对估值

### 5.1 高增长 DCF（FCFF，三阶段）

**结构**：
- 估值日 2026-09-25。
- 显式预测期为 FY27 下半年加 FY28–FY36 共 9 个完整财年，之后为永续期；终值在 FY36 末计算。
- 现金流按期中折现。
- FCFF = EBIT×(1−税率) + 折旧摊销 − 资本开支 − Δ经营营运资本 − Δ其他长期经营资产。
- 公司非 GAAP 口径自 FY27 起已含 SBC，模型把 SBC 当作现金成本，不加回。

**折现率（WACC {{wacc}}）**

| 参数 | 数值 | 依据 | 性质 |
|---|---|---|---|
| 无风险利率 | {{rf}} | 美国财政部 10 年期国债，2026-09-25 | 事实 |
| 股权风险溢价（ERP） | {{erp}} | Damodaran 隐含 ERP，2026-09-01（当日国债 {{erp_tbond}}）。之后国债上升 {{rf_gap}}，若市场预期回报不变，ERP 应相应下降，股权成本约高估 {{ke_gap}}（见敏感性表） | 事实（来源值）+ 假设（组合方式） |
| β | {{beta}} | Damodaran 美国半导体行业现金修正无杠杆 β {{semis_beta_unlev}}（2026 年 1 月），按 NVDA 债务/市值 {{de_ratio}} 重新加杠杆。自算回归 β（对 SPY）只作对照：5 年月度 {{b5m}}（Blume 调整 {{b5m_blume}}，R² {{b5m_r2}}）；2 年周度 {{b2w}}（{{b2w_blume}}，R² {{b2w_r2}}）。回归 R² 低，噪声大 | 假设 |
| 股权成本 | {{ke}} | 无风险利率 + β × ERP。对照：Damodaran 2026 年 1 月半导体行业股权成本 {{semis_coe}}（当时国债 {{F:damodaran_rf_jan26|pct2}}） | 推算 |
| 税前债务成本 | {{kd}} | 10 年期国债 + {{kd_spread_bp}}；NVDA 2026 年 6 月发行的 2036 年票据实际利率为 {{F:sec_note_2036|pct2}} | 假设 |
| 债务权重 | {{debt_weight}} | 债务公允价值 {{debt_fv_yi}} 亿美元 ÷（市值 + 债务） | 推算 |

**经营假设（基础情景）**

| 项目 | 取值 | 依据 | 性质 |
|---|---|---|---|
| FY2027 收入 | {{fy27_rev_cons_yi}} 亿美元 | S&P Global 一致预期（{{fy27_rev_n}} 位）；与上半年实际 {{rev_h1_yi}} 亿、Q3 指引 {{q3_guide_yi}} 亿、Q4 一致预期 {{q4_rev_cons_yi}} 亿之和吻合 | 事实（一致预期） |
| FY2028 收入 | {{fy28_rev_cons_yi}} 亿美元（+{{fy28_rev_growth}}） | S&P Global 一致预期（{{fy28_rev_n}} 位）；管理层指引约 +{{F:call_fy28_70pct|pct}}，即约 {{fy28_guide_yi}} 亿 | 事实（一致预期） |
| FY2029 收入增速 | {{fy29_g}} | 用基础情景 FY29 的利润率反解，使 FY29 EPS 等于 Zacks 一致预期 {{fy29_eps_target}}（{{nq29_n}} 位分析师，覆盖少） | 假设（锚定一致预期） |
| FY2030–FY2036 增速 | 见右 | {{growth_path}}。这段没有一致预期，依据是：大公司持续高增长的基础概率很低；NVIDIA 在 FY2020（{{g_fy20}}）和 FY2023（{{g_fy23}}）都出现过高增长后的消化期；ASIC 份额在上升（1.3 节）。增速逐年收敛到永续增速 | 假设 |
| 毛利率 | {{gm_path}}（FY27 下半年至 FY36） | FY27 下半年由 Q3（{{q3_gm_cons}}）与 Q4（{{q4_gm_cons}}）一致预期按收入加权；FY28 取管理层指引"72% to 73%"的中点；之后每年降约 1pt，反映竞争与客户议价 | 事实 + 假设 |
| 经营费用率（含 SBC） | {{opex_path}} | FY27 下半年：Q3 指引 {{opex_q3_guide_yi}} 亿（占 Q3 指引收入 {{opex_q3_ratio}}）；Q4 按 Q2→Q3 相同环比增长推到 {{opex_q4_yi}} 亿。FY28 按一致预期 EPS 校准。增长放缓后费用率回升 | 假设 |
| EBIT 率 | {{ebit_path}} | 由上两行推出。FY28 模型 EPS {{base_eps_fy28}}，一致预期为 {{fy28_eps_cons}} | 推算 |
| 税率 | {{tax_path}} | 公司 FY27 指引 {{tax_guide}}；后期上调，反映全球最低税 | 事实 + 假设 |
| 资本开支 / 收入 | {{capex_pct}} | FY26 为 {{capex_rev_fy26}}，FY27 上半年为 {{capex_rev_h1}}；另加数据中心租赁相关支出 | 假设 |
| 折旧摊销 / 收入 | {{da_first}} → {{da_last}} | FY26 为 {{da_rev_fy26}}；稳态时向资本开支收敛 | 假设 |
| 经营营运资本 / 收入 | {{nwc_pct}} | FY26 年末实际值（应收 + 存货 + 预付 − 应付 − 应计） | 事实校准 |
| 其他长期经营资产 / 收入 | {{other_pct}} | FY26 年末"其他资产"（含长期预付供应款） | 事实校准 |
| 永续增长 g | {{g_base}} | 10 年期盈亏平衡通胀率 {{t10yie}}（2026-09-25）加少量实际增长；远低于无风险利率 | 假设 |
| 永续期新增资本回报率（RONIC） | {{ronic_base}} | 高于 WACC，但远低于当前 ROE（{{roe_ttm}}），假设竞争使超额回报收窄；对应永续期再投资率 {{reinv_rate_term}} | 假设 |

**基础情景预测（单位：亿美元）**

{{T:dcf_base}}

**估值结果（基础情景）**

- 【推算】**经营 EV：{{dcf_ev}} 亿美元。**
  - 显式期现值 {{dcf_pv_explicit}} 亿美元。
  - 终值 {{dcf_tv}} 亿美元，折现后 {{dcf_pv_tv}} 亿美元，占 EV 的 {{dcf_tv_share}}；终值相当于 FY36 NOPAT 的 {{dcf_tv_mult}} 倍。
- 【推算】**每股价值：{{dcf_ps}}，相对现价 {{dcf_up}}。**
  - 经营 EV 加上非经营净资产 {{non_op_yi}} 亿美元，得到股权价值 {{dcf_equity}} 亿美元。
  - 非经营净资产 = 现金与有价债券 + 上市股权投资（按 7/26 公允价）+ 非上市股权投资（按账面）− 债务公允价值。
  - 股权价值除以稀释股数 {{dil_shares}} 百万股，得到每股价值。
  - 这个价值相当于 FY28 一致预期 EPS 的 {{dcf_ps_over_fy28}} 倍、NTM EPS 的 {{dcf_ps_over_ntm}} 倍。
- **未计入的项目**：
  - 担保（最大敞口 {{F:sec_guarantee_total|yi}} 亿美元）和 AI 云算力承诺：属或有负债，只在悲观情景中计入。
  - 尚未完成的 Hugging Face 收购（约 {{F:sec_hf_price|yi}} 亿美元现金）：视为等价交换。

**敏感性分析（每股价值，美元）**

WACC × 永续增长：

{{T:sens_wacc_g}}

WACC × FY36 EBIT 率（毛利率路径不变，调整经营费用率）：

{{T:sens_wacc_m}}

FY2028 收入 × WACC（FY29 起的增速路径不变；首尾两行为 S&P 一致预期的最低值与最高值）：

{{T:sens_rev_wacc}}

FY29–FY31 增速整体平移 × WACC：

{{T:sens_g_wacc}}

- 【推算】**折现率**：永续增长 3% 时，WACC 从 11% 降到 10%，价值变动 {{wacc_dn1}}；升到 12%，变动 {{wacc_up1}}。
- 【推算】**FY2028 收入**：若落在一致预期最低值 {{fy28_rev_low_yi}} 亿美元，在 11% 的 WACC 下每股约 {{sens_fy28_low_11}}。
- 结论：价值对折现率和近两年收入的敏感度，都高于对永续增长的敏感度。

### 5.2 可比公司法（及 SOTP 不适用的说明）

- **SOTP 不适用。** 数据中心占收入 {{q2_dc_share}}，而且计算、网络和 CPU 按整机柜打包销售，拆开估值没有独立的可比对象。能单独列出的只有非经营资产（现金、有价债券、股权投资），合计净额 {{non_op_yi}} 亿美元（约每股 {{non_op_ps}}），DCF 已经计入。
- **可比公司法**：以 NTM EPS {{ntm_eps}} 美元乘以参照倍数：

{{T:rel_val}}

- 【推算】计入区间的四个参照给出 {{rel_low}}–{{rel_high}}，均值 {{rel_mid}}。
- 标普半导体指数的远期 P/E（{{semis_fwd}} 倍）里 NVDA 自身权重很大，存在循环，只作下限参考。
- NVDA 自身 5 年远期 P/E 中位数（{{zacks_fwd_5y}} 倍）对应的价格说明历史倍数在今天不可复制，不作估值依据。
- 【判断】这种方法默认 NVDA 的盈利质量与 AVGO、TSM 或大盘相当。如果市场对周期高点的盈利打折（4.5 节），它会高估价值，所以综合时权重低于 DCF。

### 5.3 反向 DCF：现价隐含了什么

以现价倒推经营 EV {{mkt_ev_op}} 亿美元。除被反解的一项外，其余假设取基础情景：

| 反解项 | 现价隐含值 | 基础情景 | 解读 |
|---|---|---|---|
| FY29–FY36 统一收入增速 | 每年 {{rev_g}}（FY36 收入约 {{rev_fy36}} 亿美元） | 前高后低，FY28–FY36 年化 {{dcf_cagr}}（FY36 收入 {{dcf_fy36_rev}} 亿美元） | 若增长均匀分布，FY36 收入需比基础情景高 {{rev_fy36_vs_base}}，用来弥补前几年较低的增速 |
| FY36 EBIT 率 | {{rev_margin}} | {{ebit_fy36}} | 市场隐含的利润率回落幅度与基础情景相当 |
| 折现率（IRR） | {{rev_wacc}} | {{wacc}} | 按基础现金流买入，预期回报约等于资本成本 |
| FY28 之后的单阶段永续增长 | {{rev_perp}} | — | 以 FY28 的 FCFF 为起点、WACC {{wacc}}，需要永续增长 {{rev_perp}} |

【判断】**现价基本就是基础情景**：FY2027–FY2029 一致预期兑现，之后增速在几年内降到 {{g_base}}，EBIT 率回落到 {{ebit_fy36}} 左右。这个隐含假设并不激进，但前提是 FY2029 的高增长确实发生。如果 FY2029 只增长 {{alt_g29}}（没有一致预期支撑时的替代假设），基础情景价值降到 {{ps_base_fy29_20}}。

---

## 6. 情景分析

{{T:scen}}

- **悲观情景**：
  - FY2028 未达到管理层约 {{F:call_fy28_70pct|pct}} 的指引，只增长 {{bear_fy28_g}}（{{bear_fy28_yi}} 亿美元）。原因可能是 AI 实验室融资收紧或客户推迟采购，而约四分之一的业务依赖 NVIDIA 资产负债表支持。
  - 随后是半导体式的消化期：FY2029 {{bear_g29}}，FY2030 {{bear_g30}}。NVIDIA 在 FY2020（{{g_fy20}}）和 FY2023（{{g_fy23}}）都出现过。
  - ASIC 与 AMD 份额上升，叠加存储成本压力，FY36 毛利率降到 {{bear_gm36}}，EBIT 率降到 {{bear_ebit36}}。
  - 担保最大敞口的 {{bear_claim_pct}}（{{bear_claim_yi}} 亿美元）转为损失。
  - 模型 FY29 EPS 为 {{eps29_bear}}。
- **基础情景**：FY2027–FY2029 按一致预期（FY29 EPS {{eps29_base}}），之后增速收敛，EBIT 率回落到 {{ebit_fy36}}。
- **乐观情景**：
  - FY2028 收入 {{bull_fy28_yi}} 亿美元（+{{bull_fy28_g}}）。依据：管理层称约 {{F:call_fy28_70pct|pct}} 的指引受供给约束，客户预测显示需求翻倍；S&P 一致预期最高值为 {{fy28_rev_high_yi}} 亿美元。
  - FY2029 增长 {{bull_g29}}，FY2030 增长 {{bull_g30}}；FY36 EBIT 率 {{bull_ebit36}}。
  - 模型 FY29 EPS 为 {{eps29_bull}}。
- **概率（{{p_bear}} / {{p_base}} / {{p_bull}}）**【假设】：
  - 支持上行的证据：
    - 近 90 天 FY2028 EPS 上修 {{fy28_eps_rev_90d}}，近 30 天 {{fy28_up30}} 家上调、{{fy28_dn30}} 家下调；
    - 需求超过供给（管理层）；
    - Moody's 预计大型云厂商资本开支 2026 年 {{capex26_moodys}} 亿美元、2027 年约 {{capex27_moodys}} 亿美元，S&P Global Ratings 预计 2027 年超过 {{capex27_spg}} 亿美元。
  - 支持下行的证据：
    - 客户集中，需求依赖融资与担保；
    - ASIC 份额扩张，存储成本上升；
    - FY28 一致预期的下端离均值比上端远（{{fy28_rev_low_yi}} / {{fy28_rev_cons_yi}} / {{fy28_rev_high_yi}} 亿美元）。
  - 两侧证据的强度没有明显高下，所以取对称概率。
  - 这是判断，不是统计结果：每把 10pt 概率从基础情景移到悲观情景，加权价值下降约 {{prob_shift}}。
- 【推算】**概率加权价值为 {{pw}}（相对现价 {{pw_up}}）。**
  - 悲观 {{ps_bear}}（{{up_bear}}）；基础 {{ps_base}}（{{up_base}}）；乐观 {{ps_bull}}（{{up_bull}}）。
  - 下行幅度大于上行幅度，直接反映了股价对 FY2029 以后现金流的高度敏感。

---

## 7. 综合估值结论

### 7.1 合理价值区间

{{T:methods}}

**合理区间 = 三种方法中值的最小值到最大值；综合中值 = 各方法中值按 {{w_dcf}} / {{w_rel}} / {{w_pt}} 加权。**

- **DCF 权重最高**：它是唯一显式处理利润率回落与折现率的方法。
- **相对估值和分析师目标价**都以倍数为基础，彼此相关，合计 {{w_multiple_based}}。
- **分析师目标价**是 12 个月后的价格，已按股权成本 {{ke}} 折回今天。卖方目标价有系统性偏乐观的记录，所以权重最低。

**合理价值区间：{{fair_low}}–{{fair_high}}；综合中值 {{fair_mid}}。**

### 7.2 当前价格的位置

- 【推算】现价 {{price}} 位于区间下沿（区间内 {{pos_in_range}} 的位置）；综合中值比现价高 {{fair_mid_up_abs}}。
- 【判断】**合理，略偏低估。** 三种方法的结论并不一致：
  - DCF（概率加权 {{dcf_mid}}）认为现价已充分反映基础情景；
  - 相对估值（{{rel_mid}}）和折现后的分析师目标价（{{pt_pv_mid}}）认为便宜 {{rel_pt_min_up}} 以上。
  - 分歧在于：市场是否应当按周期股的方式，给当前盈利打折。

### 7.3 主要上行风险

1. **需求高于指引、供给瓶颈缓解。**【事实】管理层称客户预测"point to our growth doubling next year"，约 {{F:call_fy28_70pct|pct}} 的指引受供给约束。TrendForce 预计 CoWoS 产能从 2026 年底约 {{cowos_cap_26}} 万片/月增至 2028 年底约 {{cowos_cap_28}} 万片/月。
2. **一致预期继续上修。**【事实】FY2028 一致预期仍低于管理层指引（S&P {{fy28_rev_cons_yi}} 亿美元，指引约 {{fy28_guide_yi}} 亿美元）；Zacks 最新 FY28 EPS {{zacks_recent_fy28}}，高于其均值 {{zacks_mean_fy28}}。
3. **单 GW 内容量上升与新品类放量。**【事实】单 GW 收入机会逐代上升（{{F:call_per_gw|yi}} 亿美元）；FY2028 CPU 收入预计翻倍以上；Groq LPX 已量产。
4. **估值倍数从周期低位回归。**【事实】远期 P/E 低于 S&P 500 和信息技术板块，不到自身 5 年中位数（{{zacks_fwd_5y}} 倍）的一半。只要对盈利持续性的担忧减轻，同样的盈利就能对应更高的倍数。
5. **资本回报加大。**【事实】公司计划返还 50% 以上的 FCF，年初至今为 {{F:call_capital_return|pct}}，并称将"increase and return excess free cash flow"；回购授权剩余约 {{F:sec_buyback_auth|yi}} 亿美元。

### 7.4 主要下行风险

1. **融资驱动的需求回撤。**
   - 【事实】约四分之一的明年业务依赖 NVIDIA 资产负债表支持的 AI 实验室。
   - 【事实】已向前沿 AI 实验室投资近 {{F:call_labs_50b|yi}} 亿美元；担保上限合计 {{F:sec_guarantee_total|yi}} 亿美元；AI 云算力承诺 {{F:sec_ai_cloud_commit|yi}} 亿美元；DSO 升到 {{dso_now}} 天。
   - 【事实】Morgan Stanley 信用研究估计，到 2028 年底 NVIDIA 的全口径信用敞口约 {{F:ms_credit_200b|yi}} 亿美元。
   - 一旦融资环境收紧，需求与回款会同时受影响。
2. **ASIC 和 AMD 抢份额。**【事实】Broadcom 预计 FY27 AI 收入约 {{F:avgo_ai_fy27|yi}} 亿美元；AMD Helios 本季开始出货，已与 OpenAI、Meta 各签 6GW；DIGITIMES 和 Counterpoint 预计 ASIC 出货量在 2027–2028 年超过 GPU；Morgan Stanley 估计 NVIDIA 获得的 CoWoS 产能份额从 {{cowos_26}} 降到 {{cowos_27}}。
3. **毛利率下行。**【事实】存储价格"extreme"，毛利率指引已从"mid-70s"下调到 FY2028 的"72% to 73%"。【推算】模型中各年毛利率同时下降 1pt，每股价值约少 {{gm_1pt}}。
4. **半导体周期消化期。**【事实】NVIDIA 在 FY2020（{{g_fy20}}）和 FY2023（{{g_fy23}}）都出现过高增长后的停滞；当前 ROE（{{roe_ttm}}）和营业利润率（{{opm_q227}}）处于历史极值。悲观情景（{{ps_bear}}）就是这条路径的量化。
5. **地缘政治与监管。**【事实】
   - 中国数据中心市场实质丢失，华为 2026 年 AI 芯片收入预计 {{F:huawei_ai_rev_2026|yi}} 亿美元；
   - 中国反垄断机构对 Mellanox 收购承诺作出初步违规认定；
   - 美国司法部就 Groq 交易发出正式信息要求，欧盟、法国的竞争调查仍在推进；
   - 出口管制仍在变化，10-Q 列出 GAIN AI Act、RASA 等立法提案。

---

## 8. 数据与假设说明

### 8.1 数据来源与日期

| 数据 | 来源 | 数据日期 / 取回时间 |
|---|---|---|
| 财务报表、分部、客户集中度、承诺、担保 | SEC EDGAR：10-Q（Q2 FY27、Q1 FY27）；10-K（FY26）；8-K（各季财报新闻稿与 CFO 解读，以及 2026-06-18 票据发行、2026-08-17 SB Energy、2026-09-02 Hugging Face）；XBRL companyfacts；2015–2023 年 10-K/10-Q 现金流量表片段 | 截至 2026-07-26；取回 2026-09-28 |
| 管理层表述 | NVIDIA IR 发布的 Q2、Q1 FY27 电话会实录（FactSet CallStreet 校订稿）；Goldman Sachs Communacopia 会议实录 | 2026-08-26、2026-05-20、2026-09-10 |
| 股价、历史价格、可比公司财报 | Yahoo Finance（yfinance 1.2.0；Close 只做拆股调整） | 至 2026-09-25 收盘 |
| 一致预期、目标价、评级、修正趋势 | S&P Global（经 Yahoo 与 stockanalysis.com）；Zacks（经 zacks.com 与 Nasdaq.com）；MarketBeat；TipRanks；CNBC/LSEG | 页面日期 2026-09-09 至 09-28 |
| 无风险利率 | 美国财政部每日收益率曲线；FRED DGS10/DFII10/T10YIE | 2026-09-25 |
| ERP、行业 β | Damodaran Online | ERP 为 2026-09-01；行业数据为 2026 年 1 月 |
| S&P 500 与板块估值 | FactSet Earnings Insight；Yardeni Research（LSEG 数据） | 2026-09-25 |
| ETF 估值与持仓 | iShares SOXX；VanEck SMH | SOXX 为 2026-09-25；SMH 的 P/E 为 2026-08-31，持仓为 2026-09-24 |
| 竞争、行业与公司动态 | 各公司 IR 与电话会、SEC 申报；TrendForce、DIGITIMES、Counterpoint、Bloomberg Intelligence、Morgan Stanley（经转引）；CNBC、Reuters、FT、Bloomberg（经转引） | 见 1.3 与 7.4 各条 |

- 原始文件全部保存在 `research/valuation/nvda_2026-09-28/inputs/`；其中 {{n_manifest}} 个由抓取脚本下载的文件，在 `MANIFEST.json` 里记录了来源 URL、取回时间和 sha256。
- 文字性事实 {{n_facts}} 条记录在 `web_facts.json`，每条都附有原文片段，由 `check_web_facts.py` 逐字核对。

### 8.2 数据局限与需要更新的地方

1. **远期倍数历史不可得。** 没有免费的点时点一致预期历史，远期 P/E 和 PEG 的 10 年分位数算不出来，只能引用第三方单点表述（Zacks 5 年中位数 {{zacks_fwd_5y}} 倍）。
2. **远年一致预期样本小。** FY2029 只有 Zacks 的 {{nq29_n}} 位分析师，FY2030 只有 {{nq30_n}} 位；S&P Global 的远年数据需付费。基础情景的 FY29 锚定在这个小样本上。
3. **非 GAAP 口径切换。** FY27 起含 SBC；Q3 FY25、Q4 FY25、Q3 FY26 没有新口径值；一致预期的同比增速是用新口径预期对比旧口径基数。
4. **股权投资估值。**
   - 上市部分按 7/26 公允价计入，此后没有逐项按市价重估。例如 CNBC 报道 Intel 持股 8/14 市值约 {{intel_stake_0814}} 亿美元，季末约 {{intel_stake_0726}} 亿美元。
   - 非上市部分（含对 AI 实验室的投资）按账面值计入，公允价值无法观察。
5. **ETF 与指数倍数口径不一。** SOXX 用最近财年 EPS，SMH 用 LTM 加权调和平均，FactSet 用运营 EPS，都不能与 NVDA 的 GAAP TTM 严格对比。
6. **信息技术板块远期 P/E（{{it_fwd}} 倍）** 是从 FactSet 图表图片转录的，没有文本来源。
7. **情景概率和永续期假设** 都是判断，已给出敏感性。
8. **需要更新的时点**：
   - Q3 FY27 财报：检验 {{q3_guide_yi}} 亿美元收入指引、Q4 毛利率见底程度、FY2028 指引是否上调；
   - AMD Helios 的实际出货节奏；
   - Broadcom 的 FY27 AI 收入指引；
   - AI 实验室的融资进展与担保生效情况。

### 8.3 复算方法

在项目根目录依次运行（Python 3.12）：

```
python3 -W ignore src/valuation/nvda/fetch_inputs.py          # 抓取输入；已存在的文件不覆盖
python3 -W ignore src/valuation/nvda/build_fundamentals.py    # XBRL → 季度基本面
python3 -W ignore src/valuation/nvda/build_multiples_history.py
python3 -W ignore src/valuation/nvda/build_comps.py
python3 -W ignore src/valuation/nvda/build_tables.py
python3 -W ignore src/valuation/nvda/build_segments.py
python3 -W ignore src/valuation/nvda/check_web_facts.py       # 文字事实逐字核对
python3 -W ignore src/valuation/nvda/valuation.py             # DCF、情景、反向 DCF、综合、打分
python3 -W ignore src/valuation/nvda/render_report.py         # 生成本报告
```

---

## 9. 估值打分

**{{score}} / 10**（0 = 严重高估，5 = 合理，10 = 严重低估）

- **打分规则**（事先设定）：综合中值相对现价每高 10% 加 1 分，每低 10% 减 1 分，四舍五入取整。本次综合中值 {{fair_mid}}，相对现价 {{fair_mid_up}}。
- **理由**：
  - DCF 显示，现价基本就是"一致预期兑现到 FY2029、之后利润率回落到约 {{ebit_fy36}}"的定价（概率加权 {{dcf_mid}}）。
  - 相对估值和分析师目标价都指向 {{rel_pt_min_up}} 以上的空间，远期 P/E 低于大盘和自身多年水平。
  - 下行情景（融资依赖、ASIC、存储成本）的尾部风险抵消了其中一部分，综合下来是"合理，略偏低估"。
- **稳健性**：每次只改一个关键假设，分数范围为 {{score_min}}–{{score_max}}：

{{T:robust}}
