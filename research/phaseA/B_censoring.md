# Phase A 任务 B：删失与生存口径（OPT-06）

脚本 `src/phaseA_B_censoring.py`，只读 v4 明细 `research/phaseA/B_breach_reentry_detail.csv` 与 `data/prices_close.csv`（B-1 部分另读 `research/phaseB/B1_detail.csv`），不改原脚本，不覆盖 v4 引用的 summary CSV。输出 `research/phaseA/B_breach_reentry_censor.csv`（110 行，每个 名字×x×T 一行）、`research/phaseB/B1_censor_km.csv`（60 行）和本文件。独立核对 `src/phaseA_B_censoring_check.py`：不读明细，从价格逐起点重算，KM 用向右重分配算法。样本最后交易日 2026-09-25。

输入指纹（sha256 前 16 位）：`B_breach_reentry_detail.csv` 9b12e5f7d62f2b22，`prices_close.csv` 376641a51708c219，`B1_detail.csv` 1b1613f467e25f6d；冻结清单 `research/manifests/inputs_2026-09-28.json` 的 sha256 e90be723299b37f8（prices_close 在清单内，两份明细是派生输出，不在清单内）。

## 1. 为什么重算
- v4 主口径（complete-case）只用 t+T+252 完整的起点。x=10%、T=21 时每只丢掉 252 个起点（最后一个完整起点 2025-08-25），正好是 2025–26 抛物线段。
- v4 的 P(63d) 与 P(252d) 分母不是同一批事件。x=10–20% 两者都有值的 79 格中，13 格出现 P63 > P252。

## 2. 口径
- **complete-case BE**：同 v4 `breakeven_monthly`，只用终点完整的起点。
- **删失盯市 BE**：同 v4 `breakeven_monthly_censored`，终点截到 2026-09-25；到那天仍未回补的，现金按 K 计，与持有的差额按当天收盘盯市。
- **R1 删失盯市 BE**（新）：到期按 close_e 立即买回，(K/close_e − 1)·close_Ec/S_t，与 R0 删失版同一样本。
- **KM 回补概率**：全部行权事件入样；事件 = 到期后首次收盘 ≤ K；至今未回补的在"到期后可观测交易日数"处删失；P(h) = 1 − S(h)。
- **同队列 P63**：只用到期后可观测 ≥252 日的事件（`re252` 非空），与 P252 同一分母。
- BE 主列为重叠起点均值，PLAN 引用的就是这一列。`_nonoverlap` 列是非重叠相位平均，截断放在平均之后；STRATEGY §3.2 和 RESEARCH_FINDINGS 的"等回落买回"列用的是非重叠版（NVDA 23.87%）。六只主名字上两者最多差 0.03pp；NBIS 最多差 1.83pp。
- **局限**：删失集中在 2025–26，属于信息性删失，KM 假设删失与回补无关，同样有偏。252 日时仍在风险集的事件很少（INTC T21 21 个、T42 17 个），KM 尾部主要由 2018–24 事件决定。起点重叠，有效样本远小于 n。所以三种口径并列，风险表述取最不利值（`be_R0_worst`、`P_re252_worst`）或给区间。

## 3. 结果

### x=10%，T=21

| 名字 | R0 BE cc | R0 BE 删失 | R1 BE cc | R1 BE 删失 | 等回落÷立即 cc→删失 | P252 cc [n] | P252 KM | 同队列 P63 | v4 P63 | 至今未回补/行权事件 |
|---|---|---|---|---|---|---|---|---|---|---|
| NVDA | 23.86% | **21.12%** | 6.66% | 5.97% | 3.58→3.54 | 57.7% [667] | **59.3%** | 51.6% | 53.1% | 269/704 |
| GOOGL | 3.37% | **3.24%** | 0.78% | 0.91% | 4.31→3.55 | 61.8% [254] | **63.9%** | 59.1% | 58.1% | 98/320 |
| TSM | 7.57% | **7.18%** | 2.11% | 2.08% | 3.58→3.45 | 60.8% [418] | **62.0%** | 51.7% | 53.6% | 153/485 |
| MU | 23.09% | **34.49%** | 6.32% | 10.24% | 3.66→3.37 | 83.1% [497] | **74.4%** | 65.8% | 58.9% | 150/643 |
| INTC | 3.07% | **9.43%** | 1.37% | 4.11% | 2.24→2.29 | 93.1% [306] | **80.9%** | 76.1% | 65.2% | 92/414 |
| LITE | 50.14% | **55.36%** | 9.63% | 12.38% | 5.21→4.47 | 74.7% [534] | **68.2%** | 65.5% | 59.7% | 193/676 |
| NBIS | 249.73% | **103.95%** | 79.05% | 40.41% | 3.16→2.57 | 18.5% [81] | **49.6%** | 7.4% | 41.9% | 105/204 |
| CRWV | 0.00% | **0.00%** | 2.92% | 4.76% | 0.00→0.00 | 100.0% [10] | **100.0%** | 100.0% | 98.7% | 5/89 |
| SOXX | 5.56% | **5.87%** | 1.21% | 1.62% | 4.60→3.63 | 69.7% [330] | **68.0%** | 62.1% | 61.4% | 117/423 |
| SMH | 6.61% | **6.58%** | 1.37% | 1.58% | 4.81→4.17 | 64.6% [362] | **63.4%** | 60.2% | 59.5% | 138/436 |

### x=10%，T=42

| 名字 | R0 BE cc | R0 BE 删失 | R1 BE cc | R1 BE 删失 | 等回落÷立即 cc→删失 | P252 cc [n] | P252 KM | 同队列 P63 | v4 P63 | 至今未回补/行权事件 |
|---|---|---|---|---|---|---|---|---|---|---|
| NVDA | 21.96% | **19.40%** | 8.08% | 7.23% | 2.72→2.68 | 52.0% [947] | **53.8%** | 41.9% | 43.8% | 436/994 |
| GOOGL | 3.78% | **3.86%** | 1.14% | 1.39% | 3.32→2.78 | 64.1% [555] | **63.3%** | 54.8% | 53.0% | 203/677 |
| TSM | 7.04% | **7.04%** | 2.91% | 2.94% | 2.42→2.39 | 55.5% [692] | **54.8%** | 46.4% | 46.6% | 297/814 |
| MU | 13.43% | **26.91%** | 5.68% | 11.01% | 2.36→2.44 | 80.3% [669] | **67.2%** | 66.1% | 54.4% | 229/865 |
| INTC | 0.66% | **7.49%** | 1.01% | 4.24% | 0.65→1.76 | 96.5% [485] | **84.1%** | 73.8% | 61.5% | 133/644 |
| LITE | 24.91% | **33.64%** | 9.78% | 13.72% | 2.55→2.45 | 80.1% [662] | **68.9%** | 66.2% | 56.3% | 244/859 |
| NBIS | 215.37% | **87.12%** | 88.08% | 43.20% | 2.45→2.02 | 0.0% [95] | **30.4%** | 0.0% | 24.2% | 165/235 |
| CRWV | 0.00% | **0.00%** | 0.08% | 2.88% | 0.00→0.00 | 100.0% [1] | **100.0%** | 100.0% | 100.0% | 3/98 |
| SOXX | 5.37% | **5.79%** | 1.66% | 2.19% | 3.23→2.64 | 60.2% [600] | **58.6%** | 53.5% | 52.2% | 216/736 |
| SMH | 6.59% | **6.69%** | 1.95% | 2.23% | 3.39→3.00 | 54.7% [662] | **53.8%** | 48.8% | 48.1% | 292/789 |

BE 为月化、占股价；"等回落÷立即"是 R0 BE ÷ R1 BE；CRWV 的 R0 BE 两种口径都是 0，比值无意义。

## 4. 偏差方向不一致
- T=21、x=10%：删失 BE 高于 complete-case 的有 MU、INTC、LITE，低于的有 NVDA、GOOGL、TSM、NBIS；KM 回补概率低于 complete-case 的有 MU、INTC、LITE，高于的有 NVDA、GOOGL、TSM、NBIS。
- T=42、x=10%：删失 BE 高于 complete-case 的有 GOOGL、TSM、MU、INTC、LITE，低于的有 NVDA、NBIS；KM 回补概率低于 complete-case 的有 GOOGL、TSM、MU、INTC、LITE，高于的有 NVDA、NBIS。
- 所以不能写"删失口径一律更负"。风险表述按格子取最不利值：BE 取两者较大，回补概率取两者较小。

## 5. 可达性（BE/BS：≤1.0 可达，1.0–1.5 待检验，>1.5 不可达）
- INTC T=21 x=8%：待检验（1.35）→ 不可达（4.27）
- INTC T=42 x=8%：可达（0.55）→ 不可达（4.06）
- INTC T=42 x=10%：可达（0.36）→ 不可达（4.16）
- INTC T=42 x=12%：可达（0.37）→ 不可达（4.44）
- INTC T=42 x=15%：可达（0.42）→ 不可达（4.84）
- INTC T=42 x=20%：可达（0.54）→ 不可达（6.08）
- 两种口径都可达的只剩：GOOGL T21 x20（被行权概率 1.6%），以及 CRWV 10 格（单一路径，不可外推）。

## 6. 下游文档要用的数

| 用途 | 数 |
|---|---|
| STRATEGY §3.2 Phase A 表"含删失"列（x=10%，T=21，重叠版，与 PLAN 一致） | NVDA 21.12%、GOOGL 3.24%、TSM 7.18%、MU 34.49%、INTC 9.43%、LITE 55.36% |
| 同上，非重叠版（与该表"等回落买回"列同一算法） | NVDA 21.13%、GOOGL 3.24%、TSM 7.18%、MU 34.51%、INTC 9.43%、LITE 55.37% |
| 同上，"到期立即买回"的删失版 | NVDA 5.97%、GOOGL 0.91%、TSM 2.08%、MU 10.24%、INTC 4.11%、LITE 12.38% |
| STRATEGY §2.3 R0 行：KM（complete-case） | NVDA 59.3%（57.7%）、GOOGL 63.9%（61.8%）、TSM 62.0%（60.8%）、MU 74.4%（83.1%）、INTC 80.9%（93.1%）、LITE 68.2%（74.7%） |
| STRATEGY §0.6 事实 5：等回落 ÷ 立即买回 | complete-case 3.6–5.2 倍（INTC 2.2）；删失 3.4–4.5 倍（INTC 2.3）|
| RESEARCH_FINDINGS §2：INTC T42 x10 | BE 0.66% → 7.49%（BS 1.80%），BE/BS 0.36 → 4.16 |
| RESEARCH_FINDINGS §8.2：INTC T21 x10 R0 / R1 BE | complete-case 3.07% / 1.37%；删失 9.43% / 4.11% |
| RESEARCH_FINDINGS §2 第 2 条："等回落"占代价份额（NVDA/MU/LITE/TSM，T21） | complete-case 72–81%；删失 70–78% |
| RESEARCH_FINDINGS §7：INTC 被行权后一年内回落 | complete-case 93.1%–96.5%；KM 80.9%–84.1%（T21–T42） |

## 7. B-1（真实 bid，`research/phaseB/B1_censor_km.csv`）

B-1 明细里已有 wait_days，这里补 KM 与删失计数。含删失的 E[tot] 在 v4 `B1_uncond_summary.csv` 里已经有（`E_tot_cens_*`），此处复现后并列。

| 名字 | 期限 | P(回K) cc [n] | P(回K) KM | 至今未回补/行权事件 | E[tot] R0 bid cc → 删失 | E[tot] R1 bid cc → 删失 |
|---|---|---|---|---|---|---|
| GOOGL | 30d | 57.9% [159] | **61.9%** | 74/222 | -4.56% → -3.88% | -0.60% → -0.70% |
| GOOGL | 60d | 52.4% [206] | **57.0%** | 111/292 | -9.75% → -8.66% | -1.67% → -2.08% |
| INTC | 30d | 88.3% [162] | **71.3%** | 88/265 | -5.19% → -14.71% | -0.87% → -4.62% |
| INTC | 60d | 87.4% [182] | **67.4%** | 110/287 | -8.45% → -28.08% | -2.35% → -10.28% |
| LITE | 30d | 63.4% [257] | **56.9%** | 157/372 | -93.47% → -90.96% | -18.33% → -20.08% |
| LITE | 60d | 70.4% [213] | **54.7%** | 149/321 | -95.99% → -112.10% | -34.09% → -42.26% |
| MU | 30d | 73.0% [256] | **61.8%** | 143/395 | -46.25% → -61.12% | -8.22% → -13.33% |
| MU | 60d | 67.4% [236] | **50.2%** | 167/370 | -64.49% → -97.18% | -17.48% → -29.16% |
| NVDA | 30d | 52.5% [345] | **55.4%** | 161/380 | -23.46% → -18.53% | -5.26% → -4.08% |
| NVDA | 60d | 42.9% [352] | **46.5%** | 197/386 | -43.33% → -34.08% | -12.11% → -9.42% |
| TSM | 30d | 26.0% [50] | **26.0%** | 18/50 | -18.38% → -18.38% | -2.87% → -2.87% |
| TSM | 60d | 30.4% [56] | **30.4%** | 12/56 | -26.40% → -26.40% | -7.83% → -7.83% |

## 8. 复现检查

```
== 与 v4 summary CSV 逐格复现（同一明细、同一公式） ==
  [OK] be_R0_cc vs summary.breakeven_monthly: max|Δ|=5.01e-08, NaN 不一致 0
  [OK] be_R0_cens vs summary.breakeven_monthly_censored: max|Δ|=1.44e-08, NaN 不一致 0
  [OK] be_R1_cc vs summary.breakeven_monthly_immediate: max|Δ|=3.54e-08, NaN 不一致 0
  [OK] be_R0_cc_nonoverlap vs summary.no_breakeven_monthly: max|Δ|=4.97e-08, NaN 不一致 0
  [OK] P_re63_cc vs summary.P_re63: max|Δ|=1.11e-16, NaN 不一致 0
  [OK] P_re126_cc vs summary.P_re126: max|Δ|=1.11e-16, NaN 不一致 0
  [OK] P_re252_cc vs summary.P_re252: max|Δ|=1.11e-16, NaN 不一致 0
  [OK] bs_rv_premium_monthly vs summary.bs_rv_premium_monthly_v4: max|Δ|=7.30e-08, NaN 不一致 0
  [info] be_R0_cens_nonoverlap vs no_breakeven_monthly_censored: max|Δ|=3.07e-03（16 格不同：GOOGL T21 x15, GOOGL T21 x20, GOOGL T42 x20, TSM T21 x20, CRWV T21 x8, CRWV T21 x10, CRWV T21 x12, CRWV T21 x15, CRWV T21 x20, CRWV T42 x8, CRWV T42 x10, CRWV T42 x12, CRWV T42 x20, CBRS T21 x8, SOXX T21 x20, SMH T21 x20）
== PLAN OPT-06 复现目标（偏差 >0.5pp 视为不通过） ==
  [OK] be_R0_cens         INTC  T42 x10:   7.49%  (目标 7.49%, Δ -0.00pp)
  [OK] be_R0_cens         INTC  T21 x10:   9.43%  (目标 9.43%, Δ -0.00pp)
  [OK] be_R0_cens         NVDA  T21 x10:  21.12%  (目标 21.12%, Δ +0.00pp)
  [OK] P_re252_km         INTC  T21 x10:  80.90%  (目标 80.90%, Δ -0.00pp)
  [OK] P_re252_km         MU    T21 x10:  74.44%  (目标 74.40%, Δ +0.04pp)
  [OK] P_re252_km         NBIS  T21 x10:  49.58%  (目标 49.60%, Δ -0.02pp)
  [OK] P_re252_km         INTC  T42 x10:  84.08%  (目标 84.10%, Δ -0.02pp)
  [OK] P_re252_km         MU    T42 x10:  67.24%  (目标 67.20%, Δ +0.04pp)
  [OK] P_re252_km         LITE  T42 x10:  68.94%  (目标 68.90%, Δ +0.04pp)
  [OK] P_re252_km         NVDA  T21 x10:  59.32%  (目标 59.30%, Δ +0.02pp)
  [OK] P_re63_samecohort  NBIS  T21 x10:   7.41%  (目标 7.40%, Δ +0.01pp)
  [OK] P_re63_samecohort  INTC  T21 x10:  76.14%  (目标 76.10%, Δ +0.04pp)
  [OK] P_re63_samecohort  INTC  T42 x10:  73.81%  (目标 73.80%, Δ +0.01pp)
  [OK] P_re63_samecohort  GOOGL T21 x15:  67.82%  (目标 67.80%, Δ +0.02pp)
== 删失计数与裁判 A 对照（2025 年起行权、至今未回补） ==
  [OK] INTC  T21 x10: 92（裁判 A 92）
  [OK] INTC  T42 x10: 133（裁判 A 133）
  [OK] MU    T21 x10: 143（裁判 A 143）
  [OK] MU    T42 x10: 213（裁判 A 213）
  [OK] LITE  T42 x10: 235（裁判 A 235）
  [OK] NVDA  T21 x10: 53（裁判 A 53）
  [OK] NBIS  T21 x10: 105（裁判 A 105）
== 同队列单调性 ==
  [OK] 同队列 P63 ≤ P126 ≤ P252：99 格中违反 0
  [OK] KM P63 ≤ P126 ≤ P252：103 格中违反 0
  [info] 原口径（不同队列）x=10–20%：79 格中 P63 > P252 有 13 格（{'NBIS': 8, 'TSM': 3, 'GOOGL': 2}）；裁判 A 记 13/82，82 为有行权事件的格子数（本表 82），分母口径不同、违反数一致
== B-1 与 B1_uncond_summary 复现 ==
  [OK] B-1 P_re252_cc vs P_re252: 60/60 格, max|Δ|=4.96e-07
  [OK] B-1 E_tot_R0_bid_cc vs E_tot_R0_bid: 60/60 格, max|Δ|=4.83e-06
  [OK] B-1 E_tot_R0_bid_cens vs E_tot_cens_R0_bid: 60/60 格, max|Δ|=4.63e-06
  [OK] B-1 E_tot_R1_bid_cc vs E_tot_R1_bid: 60/60 格, max|Δ|=4.74e-07
  [OK] B-1 E_tot_R1_bid_cens vs E_tot_cens_R1_bid: 60/60 格, max|Δ|=4.74e-07
结果：全部通过
```

## 9. 列说明（`B_breach_reentry_censor.csv`，比例均为小数）
- 样本：`n_start` 可观测到期的起点；`n_assigned` 行权事件；`n_pnl_cc` / `n_pnl_cens` 两种口径的盈亏样本；`n_pnl_added_by_cens`、`n_added_assigned`、`n_added_assigned_not_reentered` 删失口径新增的起点、其中行权、其中至今未回补。
- BE：`be_R0_cc`、`be_R0_cens`、`be_R1_cc`、`be_R1_cens`（月化），`*_nonoverlap` 非重叠版，`be_R0_worst`/`be_R1_worst` 两口径较大者；`ratio_R0_over_R1_*`、`share_from_wait_*`（=1−R1/R0，R1>R0 时为负）；`bs_rv_premium_monthly`、`be_over_bs_*`、`be_R1_over_bs_*`、`grade_*`。
- 回补：`P_re{63,126,252}_cc`（v4 口径，分母各异）与 `n_re*_cc`；`P_re{63,126,252}_samecohort` 与 `n_cohort252`；`P_re{63,126,252}_km` 与 `n_at_risk_*_km`；`P_re252_worst` = min(cc, KM)。
- 删失计数：`n_not_reentered_to_date` 至今未回补（含窗口已完整者）；`n_not_reentered_start2025` 其中 2025 年起的；`n_censored_before_{63,126,252}` 在 h 日时状态未知（未回补且可观测 < h）。

## 10. 复算
```
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/phaseA_B_censoring.py
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/phaseA_B_censoring_check.py
```
