"""cc14-sell §3.2–§3.3：估值偏贵的名字怎么卖备兑 call（选约、张数、挂单、时点、持仓管理、重跑门槛、压力与闸门），18 只全覆盖。

规格：research/cc14/sell/SPEC.md v0.2 §3.2、§3.3（下文 §号均指该文件）。不联网、不下单；只写 research/cc14/sell/plan/。

输入（全部只读）
  research/cc14/sell/valuation/composite.csv、lenses.csv、reverse_dcf.csv、v1_history.csv、peer_regression_coef.csv、run_manifest.json
  data/cc14/valuation/snapshot.csv                         估值口径的股数、EV、TTM 倍数（逐价估值用）
  research/cc14/sell/options/surface_<T>.csv               §3.1 候选指标（10-02 链）
  research/cc14/sell/options/earnings_implied.csv、run_manifest.json
  research/cc14/sell/data/next_earnings.csv、cbrs_lockup_schedule.csv、iv30_compare.csv
  data/cc14/refresh/<ASOF>/                            持仓、股息、日历、价格、已排定公司活动、^IRX
  data/cc14/model/xi_pool.parquet                          模型 B 的 ξ 样本（压力 R_pool）
  research/cc14/screen/gates.csv、research/cc14/facts/gates.csv   执行前闸门 G1–G5
  research/cc14/rich/study/a1_cells.csv、a1_tercile.csv、a4_bins.csv、a4_paired.csv、a5_tenor.csv
  research/cc14/rich/model/a3_r2.csv
  research/strategy/T_trim_exec.csv、T_trim_summary.csv
  research/cc14/sell/recheck/recheck.csv、RECHECK.md                       ENTG、FORM 估值复核（复核后偏贵的名字加入卖出名单）
  research/cc14/sell/recheck/method/variants_verdicts.csv、variants_catalog.csv、factorial.csv、user_band_mix.csv（规则改动的影响）
  research/cc14/sell/recheck/recheck_grid.csv              复核的稳健性网格（复核仍不是偏贵的名字：判高估读法下的停止价）
  research/cc14/sell/user_band/user_band.csv               用户 ±10% 口径（user_band.py）：18 只的合理中点、判定与偏贵名字的停卖价
  research/cc14/sell/recheck/method/fair_values.csv        方法复核的估计表（F4 平均目标价、F5 目标价中位数：--pt、--ptmed 替换分析师家族）
  data/cc14/chains/<ASOF>/<T>.parquet                  复核名字的到期列表（月度、周度）
cc14 定价器经 cc14.sell.data.use_refresh() 在运行时临时指向刷新目录（不改 cc14 文件），用于挂单价格表与压力 R_pool。

选约规则（每条的依据见 principles.csv）
  1. 名单：本项估值综合为"偏贵"且 13F 股数 > 0 的名字；另加估值复核（recheck.csv）判为"偏贵"、13F 股数 > 0 而本项综合不是偏贵的名字
     （"复核后偏贵"，verdict_src 记出处）。复核名字的合理价区间、K 的锚与停止价都按复核：锚 = 复核合理价区间上沿（fair_high）；
     规格五项在 10-02 收盘价下已不是偏贵，五项逐价停止价不适用，停止价改按复核口径（现价 ÷ 复核合理价中点 − 1 ≥ RC_BAND 为偏贵，
     RC_BAND 为用户口径，见常量；中点 = 四个家族合理价的中位数，家族合理价不随现价变；--pt 只改分析师目标价家族）。
     其余名字一行"本期不卖新 call"及原因。
     名单须与用户 ±10% 口径一致（check_sell_list）：user_band.csv 判偏贵、13F 股数 > 0 的名字 = 卖出名单（含推迟开仓的名字），不一致即报错，不自动改名单。
  1b. 停卖口径（用户 2026-10-04 决定，CLAUDE.md 登记表）：所有卖出名字（含推迟开仓的）的停止价与每天"还偏贵吗"的判定一律按
     用户 ±10% 口径：现价 ÷ 合理中点 − 1 ≥ 10% 为偏贵；停止价 = 该比值低于 10% 的最高一分（rc_stop_at）。合理中点 = user_band.csv 的
     fair_mid（同业相对、分析师目标价、DCF、本股历史倍数四类估值的中位数；ENTG、FORM 为复核主口径），家族合理价不随现价变，
     只有分析师目标价家族可由 --pt、--ptmed 按当日目标价替换（band_inputs）。本计划逐名用 rc_stop_at 重算并核对 user_band.csv 的 band_stop_px。
     规格五项（V1–V5）的逐价停止价与 INTC、AXTI 的 1.4 × 200 日均线滚动规则只作参考（management.csv 的 spec_* 列、v5_rolling_stop.csv）。
  2. 候选：call，DTE 25–70，整数行权价，K ≥ S，报价有效，bid ≥ 0.05，OI > 0，价差 ≤ mid 的 50%（cc14-rich 的候选过滤），
     K + bid ≥ 合理价区间上沿（K 的锚）。
  3. 档：近档 0.25 < Δ ≤ 0.35、中档 0.15 < Δ ≤ 0.25、远档 0.05 ≤ Δ ≤ 0.15。
  4. 到期：每档按（标准月度优先，DTE 长的优先）依次找第一个有候选的到期（主选）。主选跨财报、而窗口内有不跨财报的
     候选到期时，在不跨财报的到期上按同规则另选（替代）；替代在下限张数上无容量缺口、且按张数加权的相对公允不低于主选时改用替代。
  5. 行权价：在该档该到期内，先保留 ⌊0.25·OI⌋ ≥ ⌈下限张数 ÷ 3⌉ 的（容量），再保留价差 ≤ 15% 的（各自没有时不收窄并标注），
     取 OI 最大者；若 OI 不低于最大者一半的行权价中有"相对公允（波动率点）"高出 OI 最大者半个价差折合的波动率点以上的，改取它。
  6. 张数：覆盖区间 20%–30% 内的下限 ⌈20%·股数 ÷ 100⌉、上限 ⌊30%·股数 ÷ 100⌋（下限 > 上限时该名不卖），
     在各档平均分配（余数按相对公允从高到低），每档 ≤ ⌊0.25·OI⌋，多档时单档 ≤ 总张数的 60%，
     超出部分转给有余量的档，仍分不完的记为容量缺口。
  7. 挂单：DAY 限价，起点 max(mid, 底价) 向上取整；每 30 分钟降一档，档距 = max(1 个价位, (mid − 底价)/4) 向上取整到
     起点所在价位档（penny / 非 penny，3 美元上下）的最小变动价位的整数倍，每个降价后的价格再按其自身价位向上取整；
     最低 max(bid, 底价)。底价 = 模型 A 公允价 + 费用（§3.1 的 p_floor_spec_tick）。
     价格表：现价 ±2%、±4%，另从 max(估值停止价, 0.80 × 现价) 起按现价的 2% 一档到 +15%（σ_K 不变重算 mid，模型 A 重算底价）；
     停止价在表的范围内才列停止格，现价低于表的下端时用 --reprice 按实时现价算。
  8. 下单顺序（逐腿）：每腿先到自己的下限张数，自己累计到下限后的次一交易日起再到上限张数；每腿每日
     ≤ max(10, 前一日成交量 × 50%)；DAY 单未成交的数量顺延到次一交易日；底价高于 ask 的腿是"有条件"的单，可成交覆盖记 0；
     已排定、未计价的公司活动（公司主办的投资者日、解禁）当天及之前不开新仓。
  9. 估值停止价：用户 ±10% 口径（规则 1b），停止价 = 合理中点 × 1.1 以下的最高一分。
     参考（不决定停卖）：在 0.01 美元网格上把 V1–V5 全部按价格 P 重算（EV(P) = EV + (P − S)·股数，股数与 EV 口径同 valuation.py：
     V1 用 snapshot 的 shares_used 与 ev_local，倍数与分位对 v1_history；V2 残差平移 ln(EV(P)/EV)，EV 用转股口径；
     V3 在 EV(P) 上重解 g*；V4 现价对平均目标价；V5 复权价按 P ÷ S 缩放），取低于现价、规格综合不再是偏贵的最高价；
     另给现价不变时规格综合不再判偏贵的日期（只有 V5 的均线与 252 日前价随日期变）。
 10. 重跑门槛（rerun_triggers.csv）：按 10-02 收盘价，用户口径下现价、平均目标价到哪里翻转偏贵与否（governs = 是），
     哪些申报须重跑 user_band.py 及其上游；规格五项的翻转点保留为参考行（governs = 否，不决定卖不卖、不要求重跑）。
     卖出名字的目标价变化不必重跑：下单日用 --reprice 加 --pt（--ptmed）按当日目标价重算合理中点与停止价；只有申报须重跑。
     v5_rolling_stop.csv 只作参考（INTC、AXTI 的 1.4 × 200 日均线规则不再决定停止价）；目标价变化的算例见 reprice_examples.csv。
 11. 压力与闸门（stress.csv、gates.csv）：只作规模信息，不是不卖的理由。
 12. 条件方案（recheck_conditional.csv）：复核结论不是偏贵、有持股的复核名字，若用户认定偏贵，已排定活动之后第一个交易日起卖什么。
     10-02 曲面与收盘价不变，剩余期限从该日起算；IV 取曲面的剔除财报扩散 IV（iv_ex_trd）按交易日数折成总方差（跨估计财报时加 σ_E²），
     重算 delta 与 mid（bid = mid − 10-02 半个价差）；选约同规则 2–6，锚 = 复核合理价区间上沿；停止价按复核稳健性网格中
     只改一处、判高估的读法逐个给出（中点 × (1 + RC_BAND) 以下的最高一分）。不进入卖出名单与下单顺序。
 13. 推迟开仓（defer_open）：卖出名字在 10-02 窗口内的每个到期，都被到期前（含）的已排定、未计价公司活动挡住，且活动后第一个交易日
     晚于该到期的顺延截止日（carry_until）时，本期没有可下单的交易日：不给 10-02 窗口的腿，recommendations.csv 记一行"推迟开仓"
     （可开仓日 = 活动后第一个交易日；财报与活动之后先重跑数据、期权、估值、复核与本计划再卖，P16）。名字留在卖出名单、停止价、
     重跑门槛与闸门里，不进入下单顺序、压力、价格表与可成交覆盖。参考腿按规则 12 的推算从可开仓日起选（锚 = 卖出用的合理价上沿），
     写入 recheck_conditional.csv，状态"推迟开仓参考（按 10-02 推算）"，stop_main 为该名字的估值停止价（management.csv）。

输出（research/cc14/sell/plan/）
  PLAN.md、principles.csv、recommendations.csv、management.csv、schedule.csv、price_table.csv、rerun_triggers.csv、
  v5_rolling_stop.csv、reprice_examples.csv、stress.csv、gates.csv、tier_review.csv（各卖出名字三档的候选与缺档原因）、
  recheck_names.csv（复核名字的结论、到期列表、财报与已排定活动）、recheck_rules.csv（复核建议的规则改动对 18 只的影响）、
  recheck_conditional.csv（复核仍不是偏贵的名字认定偏贵时的条件方案，与推迟开仓名字的参考腿；没有行时只写表头）、run_manifest.json

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/plan.py
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/plan.py --reprice INTC=121.5,LITE=1050 --asof 2026-10-06
    先按用户 ±10% 口径算当天的合理中点与停止价（现价不高于停止价只打印停止）；否则用 10-02 的 σ_K、σ_P、跳空与半价差、
    从下单日起算的剩余期限，重算各推荐腿的起点、档距、降价序列、底价与 IV 下降容忍度并打印；不抓数据、不重跑、不写文件。
    分析师目标价有变时加 --pt BE=288（当日平均目标价，替换 F4）、--ptmed BE=300（当日目标价中位数，替换 F5），重算分析师家族、
    合理中点与停止价。另打印规格五项的参考结果（只作参考，不决定停卖）：--sma INTC=83.1（券商显示的当日 200 日均线）、
    --ntm MRVL=0.75（一致预期 NTM 营收增速，V2）、--gcons INTC=0.18（V3 的一致预期增速）只进入这一参考结果。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import hashlib
import json
import math
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps  # noqa: E402
from cc14.sell import data as SD  # noqa: E402
from cc14.sell import fundamentals as FD  # noqa: E402
from cc14.sell import valuation as V  # noqa: E402

ASOF = SD.ASOF
ASOF_D, ASOF_S = str(ASOF.date()), SD.d()
TICKERS = list(SD.TICKERS18)
SELL = ROOT / "research" / "cc14" / "sell"
OUT = SELL / "plan"
VAL = SELL / "valuation"
OPT = SELL / "options"
DAT = SELL / "data"
RICH = ROOT / "research" / "cc14" / "rich"
TTRIM = ROOT / "research" / "strategy"
SPEC = SELL / "SPEC.md"
SNAP = ROOT / "data" / "cc14" / "valuation" / "snapshot.csv"
XI_POOL = ROOT / "data" / "cc14" / "model" / "xi_pool.parquet"
GATES_SCREEN = ROOT / "research" / "cc14" / "screen" / "gates.csv"
GATES_FACTS = ROOT / "research" / "cc14" / "facts" / "gates.csv"
RCK = SELL / "recheck"
RECHECK = RCK / "recheck.csv"
RECHECK_MD = RCK / "RECHECK.md"
RC_VAR = RCK / "method" / "variants_verdicts.csv"
RC_CAT = RCK / "method" / "variants_catalog.csv"
RC_FACT = RCK / "method" / "factorial.csv"
RC_MIX = RCK / "method" / "user_band_mix.csv"
RC_GRID = RCK / "recheck_grid.csv"
RC_FV = RCK / "method" / "fair_values.csv"
UB_DIR = SELL / "user_band"
USER_BAND_CSV = UB_DIR / "user_band.csv"
USER_BAND_MAN = UB_DIR / "run_manifest.json"
USER_BAND_PY = ROOT / "src" / "cc14" / "sell" / "user_band.py"
CHAIN_DIR = ROOT / "data" / "cc14" / "chains" / ASOF.strftime("%Y-%m-%d")

# ---------------------------------------------------------------- 规则参数（§3.2；改这里即改规则，文档从这里读）
WIN_LO, WIN_HI = 25, 70                 # §3.2 期限窗口
TIERS = (("近档", 0.30, 0.25, 0.35, False), ("中档", 0.20, 0.15, 0.25, False), ("远档", 0.10, 0.05, 0.15, True))
COVER_LO, COVER_HI = 0.20, 0.30        # 用户登记的覆盖区间 20%–30%（CLAUDE.md 2026-09-27）
CAP_FRAC = 0.25                         # 所需张数 ≤ OI 的 25%
SPREAD_MAX_CAND = 0.50                  # cc14-rich 候选过滤：价差 ≤ mid 的 50%
SPREAD_TIGHT = 0.15                     # cc14 §7 窄价差
OI_TIE_FRAC = 0.50                      # 相对贵改选时 OI 不低于最大者的一半
MAX_LEG_SHARE = 0.60                    # STRATEGY_CC14 §6.2：单一行权价 ≤ 总张数的 60%
BATCH_MIN, BATCH_VOL_FRAC = 10, 0.50    # MODEL_SPEC §11.7：每日张数 ≤ max(10, 前一日成交量 × 50%)
RECYCLE_FRAC, RECYCLE_MIN_SESS = 0.20, 10   # §3.2 权利金循环
SHOCKS = (-0.04, -0.02, 0.0, 0.02, 0.04)
EXT_STEP, EXT_TOP = 0.02, 0.15          # 价格表扩展：从 max(估值停止价, (1 + EXT_FLOOR)·现价) 起按现价的 2% 一档到 +15%
EXT_FLOOR = -0.20                       # 价格表下端：现价的 80%（±10% 口径的停止价多在现价下方 40%–50%，表不延伸到那里）
SPEC_OFF_SESS = 63                      # 参考：现价不变时规格综合不再判偏贵的日期，向后找 63 个交易日（约 3 个月）
IV_TOL_BUF = 5.0                        # 免跑 --reprice 的条件：扩展价格表全部可挂格子的 IV 下降容忍度 ≥ 5 个波动率点
LENSES = ("V1", "V2", "V3", "V4", "V5")
R_OWN_START = pd.Timestamp("2018-01-01")   # STRATEGY_CC14 §2.9：本股 2018 年起最大 N 日对数涨幅
R_OWN_MIN_DAYS = 756                        # 历史不足 756 个交易日只加标注
D11_BP = core.D11_DEFAULT_BP                # STRATEGY_CC14 §4.6、§7.1：默认 25 bp
FILING_ITEMS = (                            # 需重跑的申报（8-K 项目号；外国申报人为 6-K）
    ("8-K 第 2.02 项（经营业绩与财务状况）", True, "TTM 与一致预期都会变：V1、V2、V3、V4 全部重算"),
    ("8-K 第 7.01 项（Reg FD 披露）且含业绩指引", True, "一致预期与目标价随指引修订：V2、V3、V4 重算"),
    ("8-K 第 8.01 项（其他事项）且含业绩指引", True, "同上"),
    ("8-K 第 7.01、8.01 项不含业绩指引", False, "估值输入不变；只核对是否新增已排定活动"),
)
FILING_ITEMS_FOREIGN = (
    ("6-K 含季度业绩或业绩指引", True, "TTM、一致预期与目标价都会变：V1、V2、V3、V4 全部重算"),
    ("6-K 其他内容", False, "估值输入不变；只核对是否新增已排定活动"),
)
GATE_ZH = {"pending": "待确认", "fail": "未过", "pass": "已过", "not_applicable": "不适用"}
N_DAYS = 5
STEP_MIN = 30                           # 每 30 分钟降一档（MODEL_SPEC §11.7）
OPEN_T, CLOSE_T = "10:00", "15:45"
BLOCK_EVENT_TYPES = ("investor_day", "lockup_release")   # 未计价的已排定公司事件：当天及之前不开新仓
SHOW_EVENT_TYPES = ("investor_day", "investor_conference", "lockup_release", "merger_vote", "merger_closing_window")
FEE = core.FEE
EVENT_ZH = {"investor_day": "公司主办的投资者日", "investor_conference": "管理层出席投资者会议", "lockup_release": "解禁",
            "merger_vote": "收购表决", "merger_closing_window": "预计交割窗口末日（未确认完成）"}
SCEN_MAIN = "本项估值（采用）"
SCEN_USER = "用户 09-28 结论（对照，未采用）"
# 估值复核（research/cc14/sell/recheck/，synthesis.py）：用户口径 ±RC_BAND，现价 ÷ 复核合理价中点 − 1 ≥ RC_BAND 为偏贵、≤ −RC_BAND 为偏便宜；
# 中点 = 四个家族合理价的中位数（区间 = 家族最低至最高）。run() 核对 recheck.csv 的 verdict、fair_mid、分析师家族与此一致。
RC_BAND = 0.10          # 用户口径（CLAUDE.md 登记表 2026-10-04，取代 09-28 的 V.USER_BAND）
RC_FAMS = (("peer", "fam_peer_fair", "同业相对"), ("analyst", "fam_analyst_fair", "分析师目标价"),
           ("mktdcf", "fam_mktdcf_fair", "市场同口径 DCF"), ("hist", "fam_hist_fair", "本股历史倍数"))
RC_LENS = "复核"
BAND_LENS = f"用户 ±{RC_BAND:.0%} 口径"     # 停止价的决定项（management.csv 的 valuation_stop_lens）
BAND_FAMS = (("peer", "同业相对"), ("analyst", "分析师目标价"), ("dcf", "DCF"), ("hist", "本股历史倍数"))
UB_SRC_RC = "估值复核主口径"            # user_band.csv 的 source：ENTG、FORM
BASIS_BAND, BASIS_SPEC = BAND_LENS, "规格综合（参考）"   # rerun_triggers.csv 的 basis
SPEC_REF = "参考（规格综合，不决定停卖与是否偏贵）"
SRC_MAIN, SRC_RC, SRC_BAND = "本项估值", "复核后偏贵", "用户口径偏贵"   # SRC_BAND：规格综合与复核都不是偏贵、按用户 ±10% 口径偏贵
DEFER_ST = "推迟开仓"                                                   # 规则 13：recommendations.csv 的状态
RCC_COND, RCC_DEFER = "条件方案（未采用）", f"推迟开仓参考（按 {ASOF_S} 推算）"   # recheck_conditional.csv 的状态
RCC_NOLEG = "该档无腿"
# recheck_conditional.csv 的列（没有行时也写表头；cards.py 等读它）
RCC_COLS = ["ticker", "verdict_rc", "over_pct", "price", "shares_13f", "block_event", "block_through", "first_open", "anchor", "anchor_src",
            "n20_total", "n30_total", "contracts_20_name", "contracts_30_name", "gap20_name", "gap30_name", "cover20_name", "cover30_name",
            "n_legs", "next_earnings", "next_earnings_after", "next_earnings_after_basis", "n_readings", "n_readings_over",
            "stop_main", "stop_main_basis", "stop_lo", "stop_lo_reading", "stop_hi", "stop_hi_reading", "stop_hi_vs_S", "stop_lo_vs_S",
            "dropped_legs", "status", "basis", "tier", "tier_target", "tier_lo", "tier_hi", "n_window", "n_cand", "n_cap",
            "contract", "expiry", "is_monthly", "dte_open", "dte_asof", "N_open", "T_open", "strike", "iv_K_asof", "iv_ex_trd", "sigma_open",
            "F_open", "div_pv_open", "delta_asof", "delta_open", "bid_asof", "ask_asof", "spread_pct", "spread_pct_open", "mid_open", "bid_open",
            "oi", "volume", "cap", "rich_vp_mid", "cross_open", "cross_open_src", "eff_vs_anchor", "ann_bid_open", "contracts_20", "contracts_30",
            "pick_notes", "reason"]
# 复核 RECHECK.md §5 的建议（采用后对 18 只一并生效，须用户决定）；其余可辩护的改法只列影响
RC_RULES = (("v1_avg", "建议"), ("v2_group_median", "建议"), ("v2_group_reg", "建议"), ("v1_either", "可辩护，未建议"))
RC_COMBOS = (("avg", "group_median"), ("avg", "group_reg"))
# 用户 09-28 口径（V.USER_BAND，用户 09-28 结论所依据的口径）：现价相对基准合理价 F 的 ±b → 合理区间 [(1 − b)F, (1 + b)F]；
# "高估"即 09-25 价 > (1 + b)F。与主情景"锚 = 合理价区间上沿"同义的锚是区间上沿 (1 + b)F，其上界为 09-25 价（F 未给出，只知 F ≤ 09-25 价 ÷ (1 + b)）。
USER_ANCHOR_SRC = "用户口径合理价区间上沿上界（09-25 价）"


# ================================================================== 工具
def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(p) -> str:
    p = Path(p)
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def pct(x, d=1, sign=False) -> str:
    if x is None or not np.isfinite(x):
        return "无"
    out = f"{100 * x:+.{d}f}%" if sign else f"{100 * x:.{d}f}%"
    return out.replace("-", "−")


def num(x, d=2, sign=False) -> str:
    if x is None or not np.isfinite(x):
        return "无"
    out = f"{x:+,.{d}f}" if sign else f"{x:,.{d}f}"
    return out.replace("-", "−")


def money(x) -> str:
    return num(x, 2)


def dstr(d) -> str:
    return pd.Timestamp(d).strftime("%Y-%m-%d") if d is not None and pd.notna(d) else "无"


def k_str(k: float) -> str:
    return f"{k:g}"


def contract_name(t, e, k) -> str:
    return f"{t} {dstr(e)} C{k_str(k)}"


def parse_user_F(s) -> float:
    m = re.search(r"([0-9][0-9,]*\.?[0-9]*)", str(s))
    return float(m.group(1).replace(",", "")) if m else float("nan")


# ================================================================== 输入
def load_inputs() -> dict:
    comp = pd.read_csv(VAL / "composite.csv").set_index("ticker")
    lens = pd.read_csv(VAL / "lenses.csv").set_index("ticker")
    surf = {t: pd.read_csv(OPT / f"surface_{t}.csv", parse_dates=["expiry"]) for t in TICKERS}
    ei = pd.read_csv(OPT / "earnings_implied.csv").set_index("ticker")
    ne = pd.read_csv(DAT / "next_earnings.csv").set_index("ticker")
    pos = pd.read_csv(SD.REFRESH / "positions.csv").set_index("ticker")
    div = pd.read_csv(SD.REFRESH / "dividends.csv", parse_dates=["ex_date", "pay_date"])
    evc = pd.read_csv(SD.REFRESH / "event_calendar.csv", parse_dates=["date"])
    lock = pd.read_csv(DAT / "cbrs_lockup_schedule.csv")
    iv30 = pd.read_csv(DAT / "iv30_compare.csv").set_index("ticker")
    opt_man = json.loads((OPT / "run_manifest.json").read_text(encoding="utf-8"))
    snap = pd.read_csv(SNAP).set_index("ticker")
    rdcf = pd.read_csv(VAL / "reverse_dcf.csv").set_index("ticker")
    v1h = pd.read_csv(VAL / "v1_history.csv", parse_dates=["date"])
    coef = pd.read_csv(VAL / "peer_regression_coef.csv")
    val_man = json.loads((VAL / "run_manifest.json").read_text(encoding="utf-8"))
    rc = pd.read_csv(RECHECK).set_index("ticker")
    ub = pd.read_csv(USER_BAND_CSV).set_index("ticker")
    fv = pd.read_csv(RC_FV)
    I = {"comp": comp, "lens": lens, "surf": surf, "ei": ei, "ne": ne, "pos": pos, "div": div, "evc": evc,
         "lock": lock, "iv30": iv30, "opt_man": opt_man, "snap": snap, "rdcf": rdcf, "v1h": v1h, "coef": coef,
         "val_man": val_man, "rc": rc, "ub": ub, "fv": fv,
         "execution_gates": SD.reviewed_execution_gates()}
    I["rc_sell"] = rc_sell_names(I)
    check_user_band(I)
    return I


def input_files() -> list[Path]:
    fs = [VAL / "composite.csv", VAL / "lenses.csv", OPT / "earnings_implied.csv", OPT / "run_manifest.json",
          DAT / "next_earnings.csv", DAT / "cbrs_lockup_schedule.csv", DAT / "iv30_compare.csv", SPEC]
    fs += [OPT / f"surface_{t}.csv" for t in TICKERS]
    fs += [SD.REFRESH / n for n in ("positions.csv", "dividends.csv", "event_calendar.csv", "trading_calendar.csv",
                                    "prices_daily.csv", "earnings_dates.csv", "dtb3_daily.csv", "ticker_meta.csv")]
    fs += [RICH / "study" / n for n in ("a1_cells.csv", "a1_tercile.csv", "a4_bins.csv", "a4_paired.csv", "a5_tenor.csv")]
    fs += [RICH / "model" / "a3_r2.csv", TTRIM / "T_trim_exec.csv", TTRIM / "T_trim_summary.csv"]
    fs += [SNAP, VAL / "reverse_dcf.csv", VAL / "v1_history.csv", VAL / "peer_regression_coef.csv", VAL / "run_manifest.json",
           XI_POOL, GATES_SCREEN, GATES_FACTS, OPT / "liquidity.csv", RECHECK, RECHECK_MD, RC_VAR, RC_CAT, RC_FACT, RC_MIX, RC_GRID, USER_BAND_CSV, USER_BAND_MAN, RC_FV]
    fs += [CHAIN_DIR / f"{t}.parquet" for t in pd.read_csv(RECHECK).ticker]
    if SD.TRANSACTION_REVIEW.exists():
        fs.append(SD.TRANSACTION_REVIEW)
    return fs


def code_files() -> list[Path]:
    m = ROOT / "src" / "cc14" / "model"
    sl = ROOT / "src" / "cc14" / "sell"
    return [Path(__file__).resolve(), sl / "data.py", sl / "valuation.py", sl / "fundamentals.py",
            m / "common.py", m / "core.py", m / "jumps.py", USER_BAND_PY]


def sessions_after(d, n) -> list[pd.Timestamp]:
    s = SD.sessions()
    return list(s[s > pd.Timestamp(d)][:n])


def session_minus(e, k) -> pd.Timestamp:
    """到期日 e 之前第 k 个交易日（剩余交易日 = k 的最后一天）。"""
    s = SD.sessions()
    s = s[s <= pd.Timestamp(e)]
    return s[-1 - k] if len(s) > k else pd.NaT


# ================================================================== 估值：名单、锚与停止价
def sell_list(comp: pd.DataFrame, pos: pd.DataFrame, rc_sell: list[str] | None = None,
              ub: pd.DataFrame | None = None) -> tuple[list[str], dict]:
    """卖出名单。给了 ub（user_band.csv）时按用户 ±10% 口径（用户 2026-10-04 决定：是否偏贵一律按该口径）：偏贵且 13F 股数 > 0 → 卖；
    规格综合或复核为偏贵、但 ±10% 口径不是的记 "band"。不给 ub 时为旧规则：规格综合偏贵或复核后偏贵（rc_sell）且有持股 → 卖。"""
    sell, why = [], {}
    rc_sell = rc_sell or []
    for t in TICKERS:
        v = comp.loc[t, "verdict"]
        sh = int(pos.loc[t, "shares_13f"])
        over = (ub.loc[t, "verdict"] == "偏贵") if ub is not None else (v == "偏贵" or t in rc_sell)
        if over and sh > 0:
            sell.append(t)
        elif over:
            why[t] = "no_shares"
        elif ub is not None and (v == "偏贵" or t in rc_sell):
            why[t] = "band"
        else:
            why[t] = "verdict"
    return sell, why


# ================================================================== 估值复核（复核后偏贵的名字）
def rc_band(over: float) -> str:
    """复核的用户口径（synthesis.py 的 band/verdict_of）：≥ +RC_BAND 偏贵，≤ −RC_BAND 偏便宜，其余合理。"""
    return "偏贵" if over >= RC_BAND else ("偏便宜" if over <= -RC_BAND else "合理")


def rc_sell_names(I: dict) -> list[str]:
    """复核判为偏贵、13F 股数 > 0、而本项综合不是偏贵的名字（按 TICKERS 顺序）。复核的结论按家族合理价重算核对。"""
    out = []
    for t in TICKERS:
        if t not in I["rc"].index:
            continue
        r = I["rc"].loc[t]
        fm = float(np.median([float(r[c]) for _, c, _ in RC_FAMS]))
        if abs(fm - float(r.fair_mid)) > 1e-6 * fm or rc_band(float(r.price) / fm - 1) != r.verdict:
            raise ValueError(f"{t}：recheck.csv 的合理价中点或结论与四个家族的中位数不符")
        if abs(float(r.price) - float(I["comp"].loc[t, "price"])) > 1e-9:
            raise ValueError(f"{t}：recheck.csv 的现价与 composite.csv 不同")
        if abs(float(np.median([float(r.pt_mean), float(r.pt_median)])) - float(r.fam_analyst_fair)) > 1e-6:
            raise ValueError(f"{t}：分析师目标价家族不等于目标价均值与中位数的中位数")
        if r.verdict == "偏贵" and I["comp"].loc[t, "verdict"] != "偏贵" and int(I["pos"].loc[t, "shares_13f"]) > 0:
            out.append(t)
    return out


def is_band(VI: dict) -> bool:
    return VI.get("basis") == "band"


def check_user_band(I: dict) -> None:
    """user_band.csv 自洽：fair_mid = 可得家族合理价的中位数；ENTG、FORM 的中点 = recheck.csv 的复核主口径；
    每个偏贵名字的 band_stop_px = rc_stop_at(fair_mid)；卖出名字的估值口径现价 = composite.csv 的现价。"""
    ub = I["ub"]
    if set(ub.index) != set(TICKERS):
        raise ValueError(f"user_band.csv 的名字与 18 只不同：{sorted(set(ub.index) ^ set(TICKERS))}")
    for t in TICKERS:
        u = ub.loc[t]
        fams = [float(u[f"fam_{k}_fair"]) for k, _ in BAND_FAMS if np.isfinite(float(u[f"fam_{k}_fair"]))]
        if abs(float(np.median(fams)) - float(u.fair_mid)) > 1e-9 * float(u.fair_mid):
            raise ValueError(f"{t}：user_band.csv 的 fair_mid 不是家族合理价的中位数")
        if abs(float(u.band) - RC_BAND) > 1e-12:
            raise ValueError(f"{t}：user_band.csv 的 band {u.band} 与本计划 RC_BAND {RC_BAND} 不同")
        if rc_band(float(u.price_val) / float(u.fair_mid) - 1) != u.verdict:
            raise ValueError(f"{t}：user_band.csv 的判定与 ±{RC_BAND:.0%} 口径重算不符")
        if u.source == UB_SRC_RC and abs(float(u.fair_mid) - float(I["rc"].loc[t, "fair_mid"])) > 1e-9 * float(u.fair_mid):
            raise ValueError(f"{t}：user_band.csv 的中点与 recheck.csv 的复核主口径不同")
        if u.verdict == "偏贵":
            if abs(float(u.band_stop_px) - rc_stop_at(float(u.fair_mid))) > 1e-9:
                raise ValueError(f"{t}：user_band.csv 的 band_stop_px {u.band_stop_px} 与 rc_stop_at(fair_mid) {rc_stop_at(float(u.fair_mid))} 不同")
        elif pd.notna(u.band_stop_px):
            raise ValueError(f"{t}：不是偏贵却有 band_stop_px")


def band_sell_names(I: dict) -> list[str]:
    """用户 ±10% 口径下偏贵、13F 股数 > 0 的名字（按 TICKERS 顺序）。"""
    return [t for t in TICKERS if I["ub"].loc[t, "verdict"] == "偏贵" and int(I["pos"].loc[t, "shares_13f"]) > 0]


def check_sell_list(I: dict, sell: list[str]) -> None:
    """卖出名单（含推迟开仓的名字）须等于用户 ±10% 口径下偏贵且有 13F 持股的名字；不一致就报错，不悄悄改名单。"""
    want = band_sell_names(I)
    if list(sell) != want:
        raise ValueError(f"卖出名单 {list(sell)} 与用户 ±{RC_BAND:.0%} 口径偏贵且有 13F 持股的名字 {want} 不同："
                         f"多 {sorted(set(sell) - set(want))}，少 {sorted(set(want) - set(sell))}；须先由用户决定，不自动改名单")


def band_inputs(I: dict, t: str) -> dict:
    """用户 ±10% 口径的逐价输入（user_band.csv）。四类家族合理价不随现价变；分析师家族 = 平均目标价（F4）与目标价中位数（F5）
    折到估值口径（× q2v = 估值口径现价 ÷ 报价口径现价）后的中位数，--pt、--ptmed 替换的就是这两项（band_fams）。
    ENTG、FORM（source = 估值复核主口径）：家族取 recheck.csv（DCF 为市场同口径 DCF），目标价取其 pt_mean、pt_median；
    其余：家族取 user_band.csv，目标价取方法复核 fair_values.csv 的 F4_pt_mean、F5_pt_median（in_pool）。
    核对：分析师家族重算 = user_band.csv 的 fam_analyst_fair，家族中位数 = fair_mid。"""
    u = I["ub"].loc[t]
    rcx = u.source == UB_SRC_RC
    fams = {k: float(u[f"fam_{k}_fair"]) for k, _ in BAND_FAMS}
    special = str(u.get("special", False)).lower() == "true"
    if special:
        pt, ptm, q2v, src = np.nan, np.nan, 1.0, "专项估值不采用分析师目标价家族"
    elif rcx:
        r = I["rc"].loc[t]
        pt, ptm, q2v, src = float(r.pt_mean), float(r.pt_median), 1.0, "recheck.csv 的 pt_mean、pt_median"
    else:
        f = I["fv"]
        f = f[(f.ticker == t) & f.in_pool.astype(bool)].set_index("estimator")
        get = lambda k: float(f.loc[k, "fair"]) if k in f.index and pd.notna(f.loc[k, "fair"]) else float("nan")  # noqa: E731
        pt, ptm = get("F4_pt_mean"), get("F5_pt_median")
        q2v = float(u.price_val) / float(u.price_quote)
        src = "方法复核 fair_values.csv 的 F4_pt_mean、F5_pt_median"
    VI = {"basis": "band", "ticker": t, "rc": bool(rcx), "S": float(u.price_val), "S_quote": float(u.price_quote), "q2v": q2v,
          "fams": fams, "pt": pt, "pt_median": ptm, "pt_src": src, "src": str(u.source), "dcf_basis": str(u.dcf_basis),
          "fair_mid": float(u.fair_mid), "special": special}
    xs = [x * q2v for x in (pt, ptm) if np.isfinite(x)]
    a = float(np.median(xs)) if xs else float("nan")
    if np.isfinite(fams["analyst"]) != np.isfinite(a) or (np.isfinite(a) and abs(a - fams["analyst"]) > 1e-6 * max(1.0, fams["analyst"])):
        raise ValueError(f"{t}：分析师家族重算 {a} 与 user_band.csv 的 {fams['analyst']} 不同")
    if abs(band_mid(VI) - VI["fair_mid"]) > 1e-9 * VI["fair_mid"]:
        raise ValueError(f"{t}：家族中位数与 user_band.csv 的 fair_mid 不同")
    return VI


def band_fams(VI: dict, ov: dict | None = None) -> dict:
    """家族合理价（估值口径）；ov 的 pt、ptmed 替换平均目标价与目标价中位数（报价口径），分析师家族 = 两者折算后的中位数。"""
    f = dict(VI["fams"])
    ov = ov or {}
    if VI.get("special"):
        if "pt" in ov or "ptmed" in ov:
            raise ValueError("专项估值须重跑专项模型，不能用分析师目标价直接改主值")
        return f
    if "pt" in ov or "ptmed" in ov or not np.isfinite(f["analyst"]):
        xs = [float(ov.get("pt", VI["pt"])), float(ov.get("ptmed", VI["pt_median"]))]
        xs = [x * VI["q2v"] for x in xs if np.isfinite(x)]
        f["analyst"] = float(np.median(xs)) if xs else float("nan")
    return f


def band_mid(VI: dict, ov: dict | None = None) -> float:
    """合理中点 = 可得家族合理价的中位数（同 user_band.py）。"""
    return float(np.median([v for v in band_fams(VI, ov).values() if np.isfinite(v)]))


def band_fams_text(VI: dict, ov: dict | None = None) -> str:
    f = band_fams(VI, ov)
    return "、".join(f"{VI['dcf_basis'] if k == 'dcf' else zh} {num(f[k], 2)}" for k, zh in BAND_FAMS if np.isfinite(f[k]))


def fixed_txt(lo: float, hi: float) -> str:
    if lo <= 0 and not np.isfinite(hi):
        return "平均目标价取任何值合理中点都不变"
    if not np.isfinite(hi):
        return f"平均目标价不低于 {num(lo, 2)} 时合理中点不变"
    return f"平均目标价在 {num(lo, 2)} 到 {num(hi, 2)} 之间时合理中点不变"


def band_pt_fixed_range(VI: dict) -> tuple[float, float]:
    """平均目标价（报价）在哪个区间内合理中点保持本计划的值（分析师家族不在四类的中间两位时，目标价小幅变化不移动中点）。
    中点随平均目标价单调不减，所以这是一个区间 [lo, hi]；hi 无上界记 inf。"""
    pt0, mid0 = VI["pt"], VI["fair_mid"]
    same = lambda p: abs(band_mid(VI, {"pt": p}) - mid0) <= 1e-9 * mid0  # noqa: E731
    if not np.isfinite(pt0):
        return float("nan"), float("nan")

    def edge(a, b, want_lo):
        for _ in range(200):
            m = (a + b) / 2
            if same(m) == want_lo:
                b = m
            else:
                a = m
        return b if want_lo else a
    lo = 0.0 if same(0.0) else edge(0.0, pt0, True)
    hi = float("inf") if same(1e9) else edge(pt0, 1e9, False)
    return lo, hi


def vbasis(I: dict, t: str) -> dict:
    """停止价与价格表的逐价判定输入：卖出名字一律用用户 ±10% 口径（band_inputs，用户 2026-10-04 决定）。"""
    return band_inputs(I, t)


def lens_labels(VI: dict) -> tuple:
    return (BAND_LENS,) if is_band(VI) else LENSES


def fair_of(I: dict, t: str) -> dict:
    """卖出与对照用的结论与合理价区间：复核后偏贵的名字取 recheck.csv，其余取 composite.csv。"""
    if t in I.get("rc_sell", []):
        r = I["rc"].loc[t]
        return {"verdict": r.verdict, "fair_low": float(r.fair_low), "fair_mid": float(r.fair_mid), "fair_high": float(r.fair_high),
                "src": SRC_RC, "anchor_src": "复核合理价区间上沿"}
    c = I["comp"].loc[t]
    if t in I.get("band_only", []):          # 规格综合不是偏贵、按 ±10% 口径偏贵：结论取用户口径，K 的锚仍取本项估值合理价上沿
        return {"verdict": "偏贵", "fair_low": float(c.fair_low), "fair_mid": float(c.fair_mid), "fair_high": float(c.fair_high),
                "src": SRC_BAND, "anchor_src": "本项估值合理价上沿"}
    return {"verdict": c.verdict, "fair_low": float(c.fair_low), "fair_mid": float(c.fair_mid), "fair_high": float(c.fair_high),
            "src": SRC_MAIN, "anchor_src": "本项估值合理价上沿"}


def val_inputs(I: dict, t: str) -> dict:
    """逐价估值的输入（口径同 valuation.py）。报价口径与估值口径不同的名字（quote_over_val ≠ 1，即 TSM）不适用。"""
    cm, sn, ln, rd = I["comp"].loc[t], I["snap"].loc[t], I["lens"].loc[t], I["rdcf"].loc[t]
    if abs(float(cm.quote_over_val) - 1) > 1e-12:
        raise ValueError(f"{t}：报价口径与估值口径不同，逐价估值不适用")
    h = I["v1h"]
    h = h[(h.ticker == t) & (h.valid.astype(str) == "True") & (h.date < ASOF)]
    pe0 = float(sn.pe_ttm_local) if pd.notna(sn.pe_ttm_local) else float("nan")
    ret = float(ln.v5_ret252)
    pxa = float(ln.v5_px)
    return {"ticker": t, "S": float(cm.price), "p0": float(sn.price_local), "ev1_0": float(sn.ev_local),
            "sh1": float(sn.shares_used), "evs0": float(sn.ev_sales_ttm_local), "pe0": pe0,
            "hist_es": h.ev_sales.values.astype(float), "hist_pe": h.pe.values.astype(float),
            "pos_share": float(h.pe.notna().mean()) if len(h) else 0.0,
            "ev0": float(rd.ev_ifc_local), "shi": float(rd.shares_ifc), "res0": float(ln.v2_resid),
            "rev0": float(rd.rev0_ttm), "m": float(rd.fcf_margin_ss), "w": float(rd.wacc), "gT": float(rd.g_terminal),
            "n": int(rd.years), "gc": float(rd.g_cons), "pt": float(ln.v4_pt_mean), "sma": float(ln.v5_sma200),
            "pxa": pxa, "p252": pxa / (1 + ret) if np.isfinite(ret) else float("nan")}


def lenses_at(VI: dict, px: float, ov: dict | None = None) -> tuple[list[str], str]:
    """价格 px（报价口径）下的 V1–V5 与综合。ov 可覆盖价格以外的输入：pt（平均目标价）、gc（V3 一致预期增速）、
    sma、p252（V5 的 200 日均线与 252 日前复权价）、dres（V2 残差的平移）。"""
    if is_band(VI):
        v = rc_band(px / band_mid(VI, ov) - 1)
        return [v], v
    o = {**VI, **(ov or {})}
    p0 = o["p0"]
    ev1 = o["ev1_0"] + (px - p0) * o["sh1"]
    v_es = V.v1_metric(o["hist_es"], o["evs0"] * ev1 / o["ev1_0"])["verdict"]
    if np.isfinite(o["pe0"]) and o["pos_share"] >= V.P["v1_pe_min_pos_share"]:
        v_pe = V.v1_metric(o["hist_pe"], o["pe0"] * px / p0)["verdict"]
    else:
        v_pe = V.NA
    v1 = V.v1_combine([v_es, v_pe])
    ev = o["ev0"] + (px - p0) * o["shi"]
    v2 = V.verdict_v2(o["res0"] + o.get("dres", 0.0) + math.log(ev / o["ev0"])) if ev > 0 else V.NA
    gs, how = V.solve_gstar(ev, o["rev0"], o["m"], o["w"], o["gT"], o["n"])
    v3 = V.verdict_v3(gs, o["gc"], how)[0]
    v4 = V.verdict_v4(px, o["pt"])
    if np.isfinite(o["sma"]) and np.isfinite(o["p252"]):
        a = o["pxa"] * px / p0
        v5 = V.verdict_v5(a / o["sma"], a / o["p252"] - 1.0)
    else:
        v5 = V.NA
    return [v1, v2, v3, v4, v5], V.composite([v1, v2, v3, v4], v5)[0]


def composite_verdict(vs: list[str], v5: str) -> str:
    """§2 综合规则（V1–V4 + V5），同 valuation.composite。"""
    return V.composite(list(vs), v5)[0]


def verdict_at_price(VI: dict, P: float, ov: dict | None = None) -> str:
    return lenses_at(VI, P, ov)[1]


def _last_true(pred, lo_c: int, hi_c: int):
    """[lo_c, hi_c]（分）中满足 pred 的最大分值；pred 随价格下降由假变真（单调）。没有返回 None。"""
    if not pred(lo_c / 100):
        return None
    a, b = lo_c, hi_c
    if pred(b / 100):
        return b
    while b - a > 1:
        m = (a + b) // 2
        if pred(m / 100):
            a = m
        else:
            b = m
    return a


def band_stop(VI: dict, ov: dict | None, S: float) -> dict:
    """用户 ±10% 口径的停止价（闭式）：合理中点 × (1 + RC_BAND) 以下的最高一分（rc_stop_at），不受 0.5·S 扫描下限的限制
    （MRVL 的停止价低于 0.5 倍现价）。核对：停止价处不是偏贵、高一分是偏贵。现价不是偏贵时 stop_px 仍给出（现价涨过它才偏贵）。"""
    mid = band_mid(VI, ov)
    v0 = rc_band(S / mid - 1)
    px = rc_stop_at(mid)
    vs, vu = lenses_at(VI, px, ov)[1], lenses_at(VI, round(px + 0.01, 2), ov)[1]
    if vs == "偏贵" or vu != "偏贵":
        raise ValueError(f"{VI['ticker']}：停止价 {px} 处的判定 {vs}、高一分 {vu}，与 ±{RC_BAND:.0%} 口径不符")
    out = {"lens_S": [v0], "verdict_S": v0, "fair_mid": mid, "stop_px": px, "stop_vs_S": px / S - 1, "stop_verdict": vs,
           "lens_stop": [vs], "stop_lens": BAND_LENS, "flips": {BAND_LENS: px},
           "changes": f"{BAND_LENS} {v0}→{vs}" if v0 != vs else ""}
    return out


def valuation_stop(VI: dict, ov: dict | None = None, ref: float | None = None) -> dict:
    """低于现价、综合不再是"偏贵"的最高价（0.01 美元网格，最低到 0.5·S）。各项"贵"与 V5 都随价格单调，综合的"偏贵"也单调，
    所以用二分；另给每项在停止价处已改变的那些项各自首次改变的价格（flips）。找不到记 NaN。
    ref（--reprice 用）：以该实时现价代替 10-02 收盘价作为扫描上端与"现价"。"""
    S = VI["S"] if ref is None else float(ref)
    if is_band(VI):
        return band_stop(VI, ov, S)
    hi_c, lo_c = int(round(S * 100)) - 1, int(math.ceil(0.5 * S * 100))
    L0, c0 = lenses_at(VI, S, ov)
    out = {"lens_S": L0, "verdict_S": c0, "flips": {}}
    c = _last_true(lambda px: lenses_at(VI, px, ov)[1] != "偏贵", lo_c, hi_c) if c0 == "偏贵" else None
    if c is None:
        out.update(stop_px=float("nan"), stop_vs_S=float("nan"), stop_verdict=c0, lens_stop=L0, stop_lens="")
        return out
    px = c / 100
    Ls, cs_ = lenses_at(VI, px, ov)
    labs = lens_labels(VI)
    for k, lab in enumerate(labs):
        if Ls[k] != L0[k]:
            fc = _last_true(lambda q, k=k: lenses_at(VI, q, ov)[0][k] != L0[k], lo_c, hi_c)
            out["flips"][lab] = fc / 100
    binding = [lab for lab, v in out["flips"].items() if abs(v - px) < 1e-9]
    out.update(stop_px=px, stop_vs_S=px / S - 1, stop_verdict=cs_, lens_stop=Ls, stop_lens="、".join(binding),
               changes="、".join(f"{lab} {a}→{b}" for lab, a, b in zip(labs, L0, Ls) if a != b))
    return out


# ================================================================== 覆盖张数
def cover_counts(shares: int) -> dict:
    """覆盖区间 [20%, 30%] 内的张数：下限 ⌈20%·股数 ÷ 100⌉，上限 ⌊30%·股数 ÷ 100⌋；下限 > 上限时区间内没有整数张数。"""
    sh = int(shares)
    n_lo = int(math.ceil(COVER_LO * sh / 100 - 1e-9)) if sh > 0 else 0
    n_hi = int(math.floor(COVER_HI * sh / 100 + 1e-9)) if sh > 0 else 0
    fits = sh > 0 and 1 <= n_lo <= n_hi
    return {"n_lo": n_lo, "n_hi": n_hi, "fits": fits,
            "cov_lo": n_lo * 100 / sh if sh else float("nan"), "cov_hi": n_hi * 100 / sh if sh else float("nan")}


# ================================================================== 选约
def tier_of(delta: np.ndarray) -> np.ndarray:
    out = np.full(len(delta), "", dtype=object)
    for name, _tgt, lo, hi, closed_lo in TIERS:
        m = ((delta >= lo) if closed_lo else (delta > lo)) & (delta <= hi)
        out[m & (out == "")] = name
    return out


def candidates(s: pd.DataFrame, anchor: float) -> pd.DataFrame:
    S = float(s.S.iloc[0])
    c = s[(s.dte >= WIN_LO) & (s.dte <= WIN_HI) & s.quote_valid.astype(bool) & s.bid_ge_min.astype(bool)
          & s.is_integer_strike.astype(bool) & (s.oi > 0) & (s.strike >= S - 1e-9)
          & (s.spread_pct <= SPREAD_MAX_CAND) & np.isfinite(s.delta) & np.isfinite(s.rich_vp_mid)].copy()
    if "quote_current" in c:
        c = c[c.quote_current.astype(bool)]
    c = c[(c.strike + c.bid) >= anchor - 1e-9]
    c["tier"] = tier_of(c.delta.values)
    c = c[c.tier != ""]
    c["halfspread_vp"] = 0.5 * (c.ask - c.bid) / c.vega_pt   # 半个价差折合的波动率点（mid 本身的报价不确定）
    return c


def pick_strike(g: pd.DataFrame, cap_need: int) -> tuple[pd.Series, list[str]]:
    notes = []
    gc = g[np.floor(CAP_FRAC * g.oi) >= cap_need]
    if len(gc) == 0:
        gc = g
        notes.append("容量不足（该档没有 ⌊25%·OI⌋ 够分得张数的行权价）")
    gt = gc[gc.spread_pct <= SPREAD_TIGHT]
    if len(gt) == 0:
        gt = gc
        notes.append(f"价差宽（该档没有价差 ≤ {pct(SPREAD_TIGHT, 0)} 的行权价）")
    gt = gt.sort_values(["oi", "rich_vp_mid"], ascending=[False, False])
    m = gt.iloc[0]
    alt = gt[gt.oi >= OI_TIE_FRAC * m.oi].sort_values("rich_vp_mid", ascending=False)
    b = alt.iloc[0]
    if b.name != m.name and (b.rich_vp_mid - m.rich_vp_mid) > m.halfspread_vp:
        notes.append(f"改取相对贵者：K {k_str(b.strike)} 相对公允 {num(b.rich_vp_mid, 2, True)}，"
                     f"OI 最大的 K {k_str(m.strike)} 为 {num(m.rich_vp_mid, 2, True)}，差额超过后者半个价差折合的 {num(m.halfspread_vp, 2)} 个波动率点")
        return b, notes
    return m, notes


def pick_legs(c: pd.DataFrame, n20: int) -> list[dict]:
    legs = []
    cap_need = math.ceil(n20 / len(TIERS)) if n20 > 0 else 1
    for name, tgt, lo, hi, _ in TIERS:
        g = c[c.tier == name]
        g = g[np.floor(CAP_FRAC * g.oi) >= 1]          # 至少容得下 1 张的行权价才算候选
        if g.empty:
            continue
        ex = (g[["expiry", "is_monthly", "dte"]].drop_duplicates("expiry")
              .sort_values(["is_monthly", "dte"], ascending=[False, False]))
        e0 = ex.expiry.iloc[0]
        row, notes = pick_strike(g[g.expiry == e0], cap_need)
        legs.append({"tier": name, "tier_target": tgt, "tier_lo": lo, "tier_hi": hi, "row": row, "notes": notes,
                     "expiry_rank_note": "标准月度" if bool(row.is_monthly) else "非标准月度"})
    return legs


def allocate(legs: list[dict], n_total: int) -> tuple[list[int], int]:
    L = len(legs)
    if L == 0 or n_total <= 0:
        return [0] * L, n_total
    order = sorted(range(L), key=lambda i: -legs[i]["row"].rich_vp_mid)
    alloc = [n_total // L] * L
    for j in range(n_total - sum(alloc)):
        alloc[order[j % L]] += 1
    caps = [int(math.floor(CAP_FRAC * legs[i]["row"].oi)) for i in range(L)]
    share_cap = int(math.floor(MAX_LEG_SHARE * n_total)) if L > 1 else n_total
    lim = [min(caps[i], share_cap) for i in range(L)]
    excess = 0
    for i in range(L):
        if alloc[i] > lim[i]:
            excess += alloc[i] - lim[i]
            alloc[i] = lim[i]
    for i in order:
        if excess <= 0:
            break
        room = lim[i] - alloc[i]
        add = min(room, excess)
        alloc[i] += add
        excess -= add
    return alloc, excess


def ladder(mid: float, bid: float, ask: float, floor: float, tc: str) -> dict:
    """挂单价格序列（规则 7）。卖价一律向上取整到合法价位。

    起点 = max(mid, 底价) 向上取整；最低 = max(bid, 底价) 向上取整（不高于起点）。
    档距 = max(1 个价位, (mid − 底价)/4) 向上取整到"起点所在价位档"最小变动价位的整数倍：起点是序列中最高的价格，
    其价位（3 美元以上 penny 0.05、非 penny 0.10）是整个序列里最粗的，所以每个降价后的价格 起点 − k·档距 仍在合法价位上
    （3 美元以下的价位 0.01、0.05 能整除 0.05、0.10）；每个价格再按其自身价位向上取整一次，最后一档不低于最低价。"""
    start = float(core.round_sell_up(max(mid, floor), tc))
    lowest = min(float(core.round_sell_up(max(bid, floor), tc)), start)
    tick = float(core.tick_size(start, tc))
    raw = max(tick, (mid - floor) / 4.0) if mid > floor else tick
    c_t = int(round(tick * 100))
    step = math.ceil(round(raw * 100, 6) / c_t - 1e-9) * c_t / 100.0
    prices = [start]
    k = 1
    while prices[-1] > lowest + 1e-9:
        nxt = float(core.round_sell_up(round(start - k * step, 2), tc))
        prices.append(max(nxt, lowest))
        k += 1
    if floor <= bid + 1e-9:
        fill = "底价不高于 bid"
    elif floor <= mid + 1e-9:
        fill = "底价在 bid 与 mid 之间"
    elif floor <= ask + 1e-9:
        fill = "底价在 mid 与 ask 之间"
    else:
        fill = f"底价高于 ask，按 {ASOF_S} 收盘报价不会成交"
    return {"limit_start": start, "limit_lowest": lowest, "step": step, "n_steps": len(prices) - 1, "tick": tick,
            "ladder": prices, "floor": floor, "fill_status": fill}


def order_prices(r: pd.Series) -> dict:
    floor = float(r.p_floor_spec_tick)
    mid = float(r.mid)
    o = ladder(mid, float(r.bid), float(r.ask), floor, r.tick_class)
    o["iv_gap_to_floor_vp"] = float(-r.rich_vp_mid) if floor > mid else 0.0
    return o


def ladder_text(prices: list[float]) -> str:
    return "、".join(f"{x:.2f}" for x in prices)


def step_times(n_steps: int) -> str:
    t0 = pd.Timestamp(f"{SD.sessions()[SD.sessions() > ASOF][0].date()} {OPEN_T}")    # 只取时刻（HH:MM）
    tl = pd.Timestamp(f"{SD.sessions()[SD.sessions() > ASOF][0].date()} {CLOSE_T}")
    ts = [t0 + pd.Timedelta(minutes=STEP_MIN * k) for k in range(n_steps + 1)]
    ts = [t for t in ts if t <= tl]
    return "、".join(t.strftime("%H:%M") for t in ts)


# ================================================================== 价格表（S ±2%、±4%，另从停止价到 +15%）
def build_pricer(t: str, r_: pd.Series, r: float, no_jump: bool = False, xi=None, asof=None):
    """模型 A 定价器（xi 给定时为模型 B）；no_jump=True 为"无财报跳空"的对照（不加跳空，财报日按普通交易日计入扩散）。
    asof（--reprice 用）：从该日起算剩余期限、交易日数、财报与股息；σ_P 与跳空尺度仍是 10-02 的值。"""
    d0 = pd.Timestamp(asof) if asof is not None else ASOF
    e = pd.Timestamp(r_.expiry)
    S = float(r_.S)
    T = core.year_frac(d0, e)
    N = common.sessions_between(d0, e)
    jd, js, cross, n_ex = jumps.jump_dist_for(t, d0, e)
    if no_jump:
        jd, js, cross, n_ex = None, 1.0, False, 0
    vf = core.var_factor(N=N, n_ex=n_ex)
    divs = common.dividends_between(t, d0, d0 + pd.Timedelta(days=400))
    da = divs.amount.values.astype(float) if len(divs) else None
    dt = ((divs.ex_date - d0).dt.days / 365.0).values if len(divs) else None
    pr = core.Pricer(S, float(r_.strike), T, r, float(r_.sigma_P), vf, cross=np.array([bool(cross)]), jumps=jd,
                     jump_scale=js, div_amt=da, div_tau=dt, xi=xi)
    return pr, T


STOP_TXT = "停止（估值不再偏贵）"
NA_LENS_TXT = "不适用（对照情景，无逐价估值）"


def stop_in_range(stop_vs_S: float) -> bool:
    """停止价落在扩展价格表的范围内（不低于 (1 + EXT_FLOOR)·现价）时才列停止格。"""
    return bool(np.isfinite(stop_vs_S) and stop_vs_S >= EXT_FLOOR - 1e-12)


def ext_shocks(stop_vs_S: float) -> list[float]:
    """价格表的冲击：核心 ±2%、±4% 与 0，加上从 max(停止价, (1 + EXT_FLOOR)·现价) 起按现价 2% 一档到 +15% 的格子
    （停止价在范围内时本身另列一格，见 price_table）。没有停止价（对照情景）时从 −4% 起。"""
    lo = max(stop_vs_S, EXT_FLOOR) if np.isfinite(stop_vs_S) else min(SHOCKS)
    k0 = int(math.ceil(round(lo / EXT_STEP, 9)))
    grid = {round(k * EXT_STEP, 4) for k in range(k0, int(math.floor(EXT_TOP / EXT_STEP + 1e-9)) + 1)}
    grid |= {round(x, 4) for x in SHOCKS} | {round(EXT_TOP, 4)}
    if np.isfinite(stop_vs_S):
        grid = {x for x in grid if x > stop_vs_S + 1e-12 or round(x, 4) in {round(y, 4) for y in SHOCKS}}
    return sorted(grid)


def iv_tolerance_vp(F2: float, K: float, T: float, r: float, iv: float, half: float, floor: float) -> float:
    """IV 下降容忍度（波动率点，带符号）：合约 IV 从 σ_K 降到 σ* 时估计 bid（Black-76 mid − 10-02 半价差）正好等于底价，
    容忍度 = (σ_K − σ*) × 100。为正表示 IV 再降这么多底价才高于 bid；为负表示 IV 要先升这么多 bid 才到底价。
    底价 + 半价差不高于贴现内在价值（σ → 0 时 bid 仍不低于底价）时，容忍度记为 σ_K 本身。"""
    target = floor + half
    intr = math.exp(-r * T) * max(F2 - K, 0.0)
    if target <= intr + 1e-12:
        return iv * 100.0
    s_ = float(core.black_implied_vol(target, F2, K, T, r)[0])
    return (iv - s_) * 100.0 if np.isfinite(s_) else float("nan")


def quote_at(pr, r_: pd.Series, r: float, T: float, S2: float) -> dict:
    """现价 S2 下：模型 A 公允价与底价（σ_P、J 为 10-02 值），mid 用 σ_K 不变的 Black-76，bid/ask 按 10-02 的半价差平移；
    另给 IV 下降容忍度 iv_tol_vp（见 iv_tolerance_vp）。"""
    S, K, tc = float(r_.S), float(r_.strike), r_.tick_class
    fair = float(pr.with_spot(S2).moments(r)["C"][0] * math.exp(-r * T))
    floor = float(core.round_sell_up(fair + FEE * math.exp(-r * T), tc))
    F2 = float(r_.F) * S2 / S
    mid = float(core.black_price(F2, K, T, r, float(r_.iv_K)))
    half = 0.5 * (float(r_.ask) - float(r_.bid))
    bid, ask = max(mid - half, 0.0), mid + half
    tol = iv_tolerance_vp(F2, K, T, r, float(r_.iv_K), half, floor)
    return {"fair": fair, "floor": floor, "mid": mid, "bid": bid, "ask": ask, "iv_tol_vp": tol, **ladder(mid, bid, ask, floor, tc)}


def price_table(t: str, r_: pd.Series, r: float, VI: dict | None = None, stop: dict | None = None) -> tuple[list[dict], float]:
    """VI 为卖出名字的逐价判定输入（主情景，用户 ±10% 口径）：每个冲击价按该口径判定，不再是偏贵的格子标"停止"，不给起点与底价
    （另在 start_calc、floor_calc 给出按规则算出的值，供停止价移动时参考）。表从 max(停止价, (1 + EXT_FLOOR)·现价) 起；
    停止价在范围内才另列停止格（stop_in_range）。VI 为 None（用户对照情景）：verdict_at_shock 记"不适用"。"""
    pr, T = build_pricer(t, r_, r)
    S, K = float(r_.S), float(r_.strike)
    fair0 = float(pr.moments(r)["C"][0] * math.exp(-r * T))
    stop_px = float(stop["stop_px"]) if stop else float("nan")
    # 报价口径与估值口径不同（TSM 的 ADR）：停止价与判定都在估值口径，表的现价在报价口径；冲击按比例换算（q2v = 估值口径 ÷ 报价口径）
    q2v = float(VI.get("q2v", 1.0)) if (VI is not None and is_band(VI)) else 1.0
    svs = float(stop["stop_vs_S"]) if stop else float("nan")
    inr = stop_in_range(svs)
    cells = [(sh, "核心" if any(abs(sh - x) < 1e-9 for x in SHOCKS) else "扩展") for sh in ext_shocks(svs)]
    if inr:
        cells.append((svs, "停止价"))
    range_lo = (max(svs, EXT_FLOOR) if np.isfinite(svs) else min(SHOCKS))
    rows = []
    for sh, kind in sorted(cells, key=lambda z: z[0]):
        S2 = (stop_px / q2v if abs(q2v - 1) > 1e-12 else stop_px) if kind == "停止价" else S * (1 + sh)
        q = quote_at(pr, r_, r, T, S2)
        v = verdict_at_price(VI, S2 * q2v) if VI is not None else NA_LENS_TXT
        stp = VI is not None and v != "偏贵"
        itm = K < S2
        if stp:
            fill = STOP_TXT
        elif q["floor"] > q["ask"] + 1e-9:
            fill = "底价高于估计 ask"
        else:
            fill = "可挂"
        rows.append({"ticker": t, "contract": r_.contract, "shock": sh, "grid": kind, "is_stop_col": kind == "停止价",
                     "S_shock": S2, "K": K, "itm": itm, "mid_model": q["mid"], "bid_model": q["bid"], "ask_model": q["ask"],
                     "fair_A": q["fair"], "floor_calc": q["floor"], "start_calc": q["limit_start"], "lowest_calc": q["limit_lowest"],
                     "step_calc": q["step"], "floor_tick": np.nan if stp else q["floor"],
                     "limit_start": np.nan if stp else q["limit_start"], "limit_lowest": np.nan if stp else q["limit_lowest"],
                     "floor_le_bid": bool(q["floor"] <= q["bid"] + 1e-9), "iv_tol_vp": q["iv_tol_vp"],
                     "verdict_at_shock": v, "stop_triggered": bool(stp), "fill_status": fill,
                     "stop_px": stop_px, "stop_in_range": inr, "range_lo": range_lo})
    return rows, fair0


def floor_below_bid_all(rows: list[dict]) -> bool:
    """扩展价格表的全部可挂格子（不是停止格、K ≥ S′）底价都不高于估计 bid（σ_K 与半价差按 10-02 不变）。只是描述，不单独构成免算的条件。"""
    live = [x for x in rows if not x["stop_triggered"] and not x["itm"]]
    return bool(live) and all(x["floor_le_bid"] for x in live)


def iv_tol_min(rows: list[dict]) -> float:
    """扩展价格表全部可挂格子 IV 下降容忍度的最小值（波动率点）；没有可挂格子记 NaN。"""
    live = [x["iv_tol_vp"] for x in rows if not x["stop_triggered"] and not x["itm"]]
    return float(min(live)) if live else float("nan")


def iv_tol_min_late(t: str, r_: pd.Series, r: float, rows: list[dict], d_last) -> float:
    """同一组可挂格子在最晚下单日 d_last（顺延截止日）的 IV 下降容忍度最小值：剩余期限缩短后 Black mid 的时间价值下降比底价快
    （底价含固定的财报跳空），容忍度随之变小，免算的判断取两个日期中较小的一个。"""
    live = [x for x in rows if not x["stop_triggered"] and not x["itm"]]
    if not live or pd.isna(d_last) or pd.Timestamp(d_last) <= ASOF:
        return float("nan")
    pr, T = build_pricer(t, r_, r, asof=pd.Timestamp(d_last))
    return float(min(quote_at(pr, r_, r, T, float(x["S_shock"]))["iv_tol_vp"] for x in live))


def jump_component(t: str, r_: pd.Series, r: float) -> float:
    """底价中的财报跳空部分（美元/股）= 模型 A 公允价 − 无跳空对照的公允价；不跨财报的合约为 0。"""
    if not bool(r_.cross_earnings):
        return 0.0
    out = []
    for nj in (False, True):
        pr, T = build_pricer(t, r_, r, no_jump=nj)
        out.append(float(pr.moments(r)["C"][0] * math.exp(-r * T)))
    return out[0] - out[1]


# ================================================================== 权利金循环成本
def recycle_info(r_: pd.Series, entry: float, s_all: pd.DataFrame) -> dict:
    tc = r_.tick_class
    thr = float(core.round_buy_down(RECYCLE_FRAC * entry, tc))
    last = session_minus(r_.expiry, RECYCLE_MIN_SESS)
    q = s_all[s_all.quote_valid.astype(bool) & (s_all.bid > 0) & (s_all.dte >= 7) & (s_all.dte <= WIN_HI)
              & (s_all.mid >= 0.5 * thr) & (s_all.mid <= 1.5 * thr)]
    hs_buy = float(np.median(0.5 * (q.ask - q.bid))) if len(q) else float(core.tick_size(thr, tc))
    hs_sell = 0.5 * (float(r_.ask) - float(r_.bid))
    cost = hs_buy + hs_sell + 2 * FEE
    return {"recycle_thr": thr, "recycle_last_date": last, "recycle_ok": bool(cost < thr), "recycle_hs_buy": hs_buy, "recycle_hs_sell": hs_sell,
            "recycle_cost": cost, "recycle_cost_vs_S": cost / float(r_.S), "recycle_cost_vs_thr": cost / thr if thr > 0 else np.nan,
            "recycle_n_ref": int(len(q))}


# ================================================================== 逐名推荐
def legs_alloc(c: pd.DataFrame, n20: int, n30: int) -> dict:
    """按选约规则 3–6 选腿并分配张数；30% 覆盖分不到张数的腿去掉后重分。"""
    legs = pick_legs(c, n20)
    dropped = []
    while True:
        a20, gap20 = allocate(legs, n20)
        a30, gap30 = allocate(legs, n30)
        z = [i for i in range(len(legs)) if a30[i] == 0]
        if not z:
            break
        dropped += [f"{legs[i]['tier']} {legs[i]['row'].contract}（⌊25%·OI⌋ = {int(math.floor(CAP_FRAC * legs[i]['row'].oi))}，分不到张数，去掉）" for i in z]
        legs = [lg for i, lg in enumerate(legs) if i not in z]
    return {"legs": legs, "a20": a20, "gap20": gap20, "a30": a30, "gap30": gap30, "dropped": dropped}


def legs_summary(t: str, A: dict, r: float, fair_hi: float) -> dict:
    """一组腿按 20% 覆盖张数加权的相对公允、年化 bid、K + 挂单最低价相对上沿，以及容量与底价中的跳空部分。"""
    legs, w = A["legs"], np.array(A["a20"], float)
    if not legs or w.sum() <= 0:
        return {"n_legs": 0}
    rows = [lg["row"] for lg in legs]
    low = [order_prices(x)["limit_lowest"] for x in rows]
    jc = [jump_component(t, x, r) for x in rows]
    wa = lambda v: float(np.dot(w, np.asarray(v, float)) / w.sum())
    return {"n_legs": len(legs), "expiries": sorted({dstr(x.expiry) for x in rows}), "dte": [int(x.dte) for x in rows],
            "contracts": [x.contract for x in rows], "cross": any(bool(x.cross_earnings) for x in rows),
            "cap_total": int(sum(math.floor(CAP_FRAC * x.oi) for x in rows)), "oi_total": float(sum(x.oi for x in rows)),
            "gap20": int(A["gap20"]), "gap30": int(A["gap30"]),
            "rich_w": wa([x.rich_vp_mid for x in rows]), "ann_bid_w": wa([x.ann_prem_bid for x in rows]),
            "eff_vs_hi": [float(x.strike + lo) / fair_hi - 1 for x, lo in zip(rows, low)],
            "spread": [float(x.spread_pct) for x in rows],
            "fill": [order_prices(x)["fill_status"] for x in rows],
            "jump_vs_S": [j / float(x.S) for j, x in zip(jc, rows)], "jump_usd": jc}


def expiry_review(t: str, s: pd.DataFrame, c: pd.DataFrame) -> dict:
    """窗口内各到期是否跨财报（全部报价有效的到期，及过规则 2 候选过滤后的到期）。"""
    w = s[(s.dte >= WIN_LO) & (s.dte <= WIN_HI) & s.quote_valid.astype(bool)]
    ex_all = w.groupby("expiry").cross_earnings.first().astype(bool)
    ex_c = c.groupby("expiry").agg(cross=("cross_earnings", "first"), n=("strike", "size"), oi=("oi", "sum"), max_oi=("oi", "max"),
                                   monthly=("is_monthly", "first"), dte=("dte", "first"))
    return {"all": {dstr(k): bool(v) for k, v in ex_all.items()},
            "cand": {dstr(k): {"cross": bool(v.cross), "n": int(v.n), "oi": float(v.oi), "max_oi": float(v.max_oi),
                               "monthly": bool(v.monthly), "dte": int(v.dte)} for k, v in ex_c.iterrows()},
            "nocross_all": [dstr(k) for k, v in ex_all.items() if not v],
            "nocross_cand": [dstr(k) for k, v in ex_c.cross.items() if not bool(v)]}


def recommend(t: str, I: dict, anchor: float, anchor_src: str, scenario: str, r: float) -> tuple[list[dict], list[dict], dict]:
    s = I["surf"][t]
    pos = I["pos"].loc[t]
    cc = cover_counts(int(pos.shares_13f))
    n20, n30 = cc["n_lo"], cc["n_hi"]
    fv = fair_of(I, t) if scenario == SCEN_MAIN else fair_of({**I, "rc_sell": []}, t)
    comp = I["comp"].loc[t]
    c = candidates(s, anchor)
    xr = {"ticker": t, "scenario": scenario, "expiries": expiry_review(t, s, c), "cover": cc}
    gate = I.get('execution_gates', {}).get(t)
    if gate and gate.get('block_new_calls'):
        xr.update(choice='交易事件未计价，暂停开仓', execution_gate=gate)
        return [dict(scenario=scenario,ticker=t,status='交易事件未计价，暂停开仓',
                     verdict=fv['verdict'],verdict_src=fv['src'],reason=gate['reason'])], [], xr
    if not cc["fits"]:
        xr["choice"] = "无"
        return [{"scenario": scenario, "ticker": t, "status": "无合格张数", "verdict": fv["verdict"], "verdict_src": fv["src"],
                 "reason": f"13F 股数 {int(pos.shares_13f):,}：⌈20%⌉ = {n20} 张 > ⌊30%⌋ = {n30} 张，20%–30% 区间内没有整数张数"}], [], xr
    A = legs_alloc(c, n20, n30)
    fh = float(fv["fair_high"])
    xr["main"] = legs_summary(t, A, r, fh)
    xr["choice"] = "主选"
    xr["alt"] = None
    if xr["main"].get("cross") and xr["expiries"]["nocross_cand"]:
        B = legs_alloc(c[~c.cross_earnings.astype(bool)], n20, n30)
        xr["alt"] = legs_summary(t, B, r, fh)
        al, mn = xr["alt"], xr["main"]
        ok_cap = al.get("n_legs", 0) > 0 and al["gap20"] == 0
        ok_rich = ok_cap and al["rich_w"] >= mn["rich_w"]
        xr["alt_ok_cap"], xr["alt_ok_rich"] = bool(ok_cap), bool(ok_rich)
        if ok_cap and ok_rich:
            A = B
            xr["choice"] = "替代"
    legs, a20, gap20, a30, gap30, dropped = A["legs"], A["a20"], A["gap20"], A["a30"], A["gap30"], A["dropped"]
    xr["tiers"] = tier_review(t, s, anchor, A, xr["choice"])
    ei = I["ei"].loc[t]
    rows, ptab = [], []
    order = sorted(range(len(legs)), key=lambda i: -legs[i]["row"].rich_vp_mid)
    for rank, i in enumerate(order, start=1):
        lg = legs[i]
        r_ = lg["row"]
        op = order_prices(r_)
        if scenario == SCEN_MAIN:
            VI = vbasis(I, t)
            tab, fair0 = price_table(t, r_, r, VI, valuation_stop(VI))
        else:
            tab, fair0 = price_table(t, r_, r)
        for x in tab:
            x["scenario"] = scenario
        ptab += tab
        rc = recycle_info(r_, op["limit_start"], s)
        cu_ = carry_until(t, I, r_.expiry)
        tol0, tol1 = iv_tol_min(tab), iv_tol_min_late(t, r_, r, tab, cu_)
        p_low = op["limit_lowest"]
        eff = float(r_.strike) + p_low
        daily_cap = max(BATCH_MIN, int(math.floor(BATCH_VOL_FRAC * float(np.nan_to_num(r_.volume)))))
        row = {
            "scenario": scenario, "ticker": t, "status": "推荐", "verdict": fv["verdict"], "verdict_src": fv["src"],
            "verdict_spec": comp.verdict, "order_rank": rank,
            "tier": lg["tier"], "contract": r_.contract, "expiry": dstr(r_.expiry), "dte": int(r_.dte),
            "is_monthly": bool(r_.is_monthly), "strike": float(r_.strike), "S": float(r_.S),
            "moneyness": float(r_.moneyness), "delta": float(r_.delta),
            "bid": float(r_.bid), "ask": float(r_.ask), "mid": float(r_.mid), "spread_pct": float(r_.spread_pct),
            "oi": float(r_.oi), "volume": float(r_.volume),
            "n20_total": n20, "n30_total": n30, "cover20_actual": cc["cov_lo"], "cover30_actual": cc["cov_hi"],
            "contracts_20": a20[i], "contracts_30": a30[i],
            "alloc_share_20": a20[i] / n20 if n20 else np.nan, "alloc_share_30": a30[i] / n30 if n30 else np.nan,
            "gap20_name": gap20, "gap30_name": gap30,
            "cap_used_20": a20[i] / float(r_.oi), "cap_used_30": a30[i] / float(r_.oi),
            "daily_cap": daily_cap, "days_to_fill_30": int(math.ceil(a30[i] / daily_cap)) if a30[i] else 0,
            "tick_class": r_.tick_class, "tick": op["tick"],
            "limit_start": op["limit_start"], "step": op["step"], "limit_lowest": op["limit_lowest"],
            "n_steps": op["n_steps"], "step_times": step_times(op["n_steps"]), "ladder": ladder_text(op["ladder"]),
            "floor_below_bid_ext": floor_below_bid_all(tab), "iv_tol_min_vp": tol0,
            "iv_tol_last_date": dstr(cu_), "iv_tol_min_last_vp": tol1,
            "price_exempt": bool(floor_below_bid_all(tab) and tol0 >= IV_TOL_BUF and (not np.isfinite(tol1) or tol1 >= IV_TOL_BUF)),
            "floor": op["floor"], "fair_A": float(r_.fair_A), "fair_A_recomputed": fair0, "fill_status": op["fill_status"],
            "iv_gap_to_floor_vp": op["iv_gap_to_floor_vp"],
            "ann_bid": float(r_.ann_prem_bid), "ann_mid": float(r_.ann_prem_mid),
            "ann_lowest": p_low / float(r_.S) * 365.0 / float(r_.dte),
            "p_assign_rn": float(r_.p_assign_rn), "p_assign_real": float(r_.p_assign_real),
            "iv_K": float(r_.iv_K), "sigma_P": float(r_.sigma_P), "iv_over_sigmaP": float(r_.iv_over_sigmaP),
            "skew_vs_atm": float(r_.skew_vs_atm), "rich_vp_mid": float(r_.rich_vp_mid), "rich_vp_bid": float(r_.rich_vp_bid),
            "eff_K_plus_p": eff, "eff_vs_S": eff / float(r_.S) - 1,
            "fair_lo": fv["fair_low"], "fair_hi": fv["fair_high"], "fair_mid": fv["fair_mid"],
            "anchor": anchor, "anchor_src": anchor_src,
            "eff_vs_fair_hi": eff / fv["fair_high"] - 1, "eff_vs_fair_mid": eff / fv["fair_mid"] - 1,
            "eff_vs_anchor": eff / anchor - 1,
            "cross_earnings": bool(r_.cross_earnings), "event_d": r_.event_d if isinstance(r_.event_d, str) else None,
            "expiry_choice": xr["choice"], "floor_jump_usd": jump_component(t, r_, r),
            "event_unconfirmed": bool(r_.event_unconfirmed),
            "sigma_E_implied": float(ei.sigma_E_implied), "ratio_sigmaE_to_s": float(ei.ratio_sigmaE_to_s),
            "pick_notes": "；".join(lg["notes"]) if lg["notes"] else "",
            "dropped_legs": "；".join(dropped),
            "reason": "",
        }
        for x in tab:
            if x["grid"] != "核心":
                continue
            key = {-0.04: "m4", -0.02: "m2", 0.0: "0", 0.02: "p2", 0.04: "p4"}[round(x["shock"], 4)]
            row[f"start_{key}"] = x["limit_start"]
            row[f"floor_{key}"] = x["floor_tick"]
            row[f"itm_{key}"] = x["itm"]
            row[f"stop_{key}"] = x["stop_triggered"]
        row.update(rc)
        rows.append(row)
    if not legs:
        missing_quote = "quote_current" in s and not s.quote_current.astype(bool).any()
        rows.append({"scenario": scenario, "ticker": t, "status": "等待最新报价" if missing_quote else "无合格合约",
                     "verdict": fv["verdict"], "verdict_src": fv["src"],
                     "reason": f"缺 {ASOF.date()} 期权报价，旧行情已清空，不推荐合约或权利金" if missing_quote else
                     f"DTE {WIN_LO}–{WIN_HI}、K ≥ S、K + bid ≥ {num(anchor)} 的三档候选为空"})
    return rows, ptab, xr


def tier_review(t: str, s: pd.DataFrame, anchor: float, A: dict, choice: str) -> list[dict]:
    """每档：窗口内（DTE、报价有效、整数行权价、K ≥ S）Δ 落在本档的行权价数、过规则 2 候选过滤后的数、容得下 1 张的数，
    选中的合约与张数；没有腿的档给出原因（全部由链上数字生成）。"""
    S = float(s.S.iloc[0])
    w = s[(s.dte >= WIN_LO) & (s.dte <= WIN_HI) & s.quote_valid.astype(bool) & s.is_integer_strike.astype(bool)
          & (s.strike >= S - 1e-9) & np.isfinite(s.delta)].copy()
    w["tier"] = tier_of(w.delta.values)
    c = candidates(s, anchor)
    used = {lg["tier"]: (lg["row"], A["a20"][i], A["a30"][i]) for i, lg in enumerate(A["legs"])}
    out = []
    for name, _tg, lo, hi, cl in TIERS:
        g = w[w.tier == name]
        gc = c[c.tier == name]
        gk = gc[np.floor(CAP_FRAC * gc.oi) >= 1]
        row = {"ticker": t, "tier": name, "delta_lo": lo, "delta_hi": hi, "n_window": int(len(g)), "n_cand": int(len(gc)), "n_cap": int(len(gk)),
               "expiry_choice": choice, "contract": "", "contracts_20": 0, "contracts_30": 0, "reason": ""}
        if name in used:
            r_, a20, a30 = used[name]
            row.update(contract=r_.contract, contracts_20=int(a20), contracts_30=int(a30))
        elif len(g) == 0:
            top = w.sort_values("strike").groupby("expiry").tail(1)
            row["reason"] = ("窗口内报价有效、K ≥ S 的整数行权价中没有 Δ 落在本档的；各到期最高行权价的 Δ："
                             + "、".join(f"{dstr(x.expiry)} C{k_str(x.strike)} {num(x.delta, 3)}" for _, x in top.iterrows()))
        elif len(gc) == 0:
            why = []
            for _, x in g.sort_values("strike").iterrows():
                f = []
                if not bool(x.bid_ge_min):
                    f.append("bid < 0.05")
                if not x.oi > 0:
                    f.append("OI 为 0")
                if x.spread_pct > SPREAD_MAX_CAND:
                    f.append(f"价差 {pct(x.spread_pct, 0)} > {pct(SPREAD_MAX_CAND, 0)}")
                if x.strike + x.bid < anchor - 1e-9:
                    f.append(f"K + bid {num(x.strike + x.bid)} < 锚 {num(anchor)}")
                why.append(f"{x.contract}（{'、'.join(f) or '其他'}）")
            row["reason"] = "本档的行权价都不过候选过滤：" + "；".join(why)
        elif len(gk) == 0:
            row["reason"] = "本档候选的 ⌊25%·OI⌋ 都小于 1：" + "、".join(f"{x.contract} OI {int(x.oi)}" for _, x in gc.iterrows())
        else:
            row["reason"] = "分不到张数，去掉（见 dropped_legs）"
        out.append(row)
    return out


def no_sell_row(t: str, I: dict, why: str) -> dict:
    comp = I["comp"].loc[t]
    sh = int(I["pos"].loc[t, "shares_13f"])
    head = f"本项估值{comp.verdict}（贵 {int(comp.n_exp)}、便宜 {int(comp.n_cheap)}、可判定 {int(comp.n_avail)}）"
    if why == "no_shares":
        reason = f"{head}，但 13F 股数为 {sh}，没有可覆盖的股票（只卖由现有股票覆盖的 call）"
    elif why == "band":
        reason = f"{head}，但你的 ±{pct(RC_BAND, 0)} 口径不是偏贵（是否偏贵以该口径为准，用户 2026-10-04 决定），不在偏贵名单"
    elif t in I["rc"].index:
        r = I["rc"].loc[t]
        reason = (f"{head}；估值复核为{r.verdict}（现价 ÷ 复核合理价中点 {num(float(r.fair_mid), 2)} − 1 = {pct(float(r.over_pct), 1, True)}，"
                  f"±{pct(RC_BAND, 0)} 口径），不在偏贵名单")
    else:
        reason = f"{head}，不在偏贵名单"
    u = I["ub"].loc[t]
    VI = band_inputs(I, t)
    b = band_px_basis(VI)
    reason += (f"；你的 ±{pct(RC_BAND, 0)} 口径：{b['label']} {num(b['S'], 2)} ÷ 合理中点 {num(float(u.fair_mid), 2)} − 1 = "
               f"{pct(float(u.over), 1, True)}（{u.verdict}；{b['short']}不低于 {num(b['flip'], 2)} 才偏贵"
               + (f"，约合 ADR 报价不低于 {num(b['flip_quote'], 2)}" if b["adr"] else "") + "）")
    return {"scenario": SCEN_MAIN, "ticker": t, "status": "本期不卖新 call", "verdict": comp.verdict, "verdict_src": SRC_MAIN, "reason": reason,
            "S": float(comp.price), "fair_lo": float(comp.fair_low), "fair_hi": float(comp.fair_high),
            "fair_mid": float(comp.fair_mid)}


# ================================================================== 5 日下单顺序
def block_until(t: str, I: dict, days: list[pd.Timestamp], expiry) -> tuple[pd.Timestamp | None, str]:
    ev = I["evc"]
    ev = ev[(ev.ticker == t) & ev.type.isin(BLOCK_EVENT_TYPES) & (ev.date > ASOF) & (ev.date <= pd.Timestamp(expiry))]
    if ev.empty:
        return None, ""
    d = ev.date.min()
    return d, f"{dstr(d)} {EVENT_ZH.get(ev.loc[ev.date == d, 'type'].iloc[0], ev.loc[ev.date == d, 'type'].iloc[0])}"


def carry_until(t: str, I: dict, expiry) -> pd.Timestamp:
    """窗口后的顺延截止日：所选到期前 DTE 不低于窗口下限的最后一个交易日，且早于到期前的下一次财报日。"""
    e = pd.Timestamp(expiry)
    ne = I["ne"].loc[t, "next_date"]
    ed = pd.Timestamp(ne) if pd.notna(ne) else None
    ok = [x for x in SD.sessions() if x > ASOF and (e - x).days >= WIN_LO and (ed is None or not (ASOF < ed <= e) or x < ed)]
    return ok[-1] if ok else pd.NaT


def defer_open(t: str, I: dict) -> dict | None:
    """规则 13（推迟开仓）。10-02 曲面窗口内（DTE、报价有效）的每个到期 e：e 之前（含）有已排定、未计价的公司活动（block_until）时，
    活动后第一个交易日须不晚于 e 的顺延截止日（carry_until），否则 e 在本期没有可下单的交易日。每个窗口到期都如此 → 推迟开仓，
    返回最早一个活动、可开仓日（其后第一个交易日，与 recheck_names、recheck_conditional 同）与各到期的截止日；
    任一到期有可下单日、或窗口内没有到期 → None（照常选约，schedule 只暂停活动当天及之前）。"""
    s = I["surf"][t]
    w = s[(s.dte >= WIN_LO) & (s.dte <= WIN_HI) & s.quote_valid.astype(bool)]
    exps = sorted(pd.to_datetime(w.expiry.unique()))
    if not exps:
        return None
    ss = SD.sessions()
    per = []
    for e in exps:
        bd, note = block_until(t, I, [], e)
        if bd is None:
            return None
        fo = ss[ss > bd][0]
        cu = carry_until(t, I, e)
        if pd.notna(cu) and fo <= cu:
            return None
        per.append({"expiry": pd.Timestamp(e), "block_through": bd, "block_event": note, "first_open": fo, "carry_until": cu})
    first = min(per, key=lambda x: x["block_through"])
    return {"block_through": first["block_through"], "block_event": first["block_event"], "first_open": first["first_open"], "expiries": per}


def defer_text(t: str, I: dict, d: dict) -> str:
    """推迟开仓的原因与开仓前提（recommendations.csv 的 reason、management.csv 的 event_rule 共用）。"""
    ne = I["ne"].loc[t]
    ed = pd.Timestamp(ne.next_date) if pd.notna(ne.next_date) else None
    fo = d["first_open"]
    ex = "、".join(f"{dstr(x['expiry'])}（顺延截止日 {dstr(x['carry_until'])}）" for x in d["expiries"])
    earn = (f"财报（{dstr(ed)}，{'已确认' if bool(ne.confirmed) else '估计'}）与" if ed is not None and ASOF < ed < fo else "")
    ev = d["block_event"].split(" ", 1)[-1]
    return (f"{d['block_event']}当天及之前不开新仓；{ASOF_S} 窗口内的到期 {ex}都在活动后第一个交易日 {dstr(fo)} 之前截止，本期没有可下单的交易日，"
            f"不给 {ASOF_S} 窗口的腿。{dstr(fo)} 起开仓：{earn}{ev}之后，先重跑数据、期权、估值、复核与本计划，以重跑结果为准（P16）；"
            f"参考腿见 recheck_conditional.csv（按 {ASOF_S} 推算）")


def defer_row(t: str, I: dict, d: dict) -> dict:
    """规则 13 的 recommendations.csv 行：名字留在卖出名单、停止价与闸门里，本期不给 10-02 窗口的腿。"""
    fv = fair_of(I, t)
    comp = I["comp"].loc[t]
    cc = cover_counts(int(I["pos"].loc[t, "shares_13f"]))
    cu = [x["carry_until"] for x in d["expiries"] if pd.notna(x["carry_until"])]
    return {"scenario": SCEN_MAIN, "ticker": t, "status": DEFER_ST, "verdict": fv["verdict"], "verdict_src": fv["src"],
            "verdict_spec": comp.verdict, "S": float(comp.price), "n20_total": cc["n_lo"], "n30_total": cc["n_hi"],
            "cover20_actual": cc["cov_lo"], "cover30_actual": cc["cov_hi"],
            "fair_lo": fv["fair_low"], "fair_hi": fv["fair_high"], "fair_mid": fv["fair_mid"], "anchor": fv["fair_high"], "anchor_src": fv["anchor_src"],
            "block_event": d["block_event"], "block_through": dstr(d["block_through"]), "first_open": dstr(d["first_open"]),
            "window_expiries": "、".join(dstr(x["expiry"]) for x in d["expiries"]), "carry_until": dstr(max(cu)) if cu else "无",
            "reason": defer_text(t, I, d)}


def is_conditional(fill_status: str) -> bool:
    return str(fill_status).startswith("底价高于 ask")


def schedule(recs: pd.DataFrame, I: dict) -> pd.DataFrame:
    """逐腿下单顺序（规则 8）。每腿每日张数 = min(当日上限, 本阶段目标 − 已累计)；本阶段 = 未到自己下限时"到下限"（目标 contracts_20），
    自己累计到下限后的次一交易日起"下限到上限"（目标 contracts_30）。计划张数假设当日 DAY 单全部成交；未成交的数量顺延到次一交易日
    （次日张数按实际累计重算）。底价高于 ask 的腿是有条件的单：按 10-02 报价不会成交，可成交覆盖记 0。"""
    days = sessions_after(ASOF, N_DAYS)
    out = []
    names = (recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)]
             .assign(val=lambda d: d.ticker.map(I["pos"].value_asof_usd)).sort_values(["val", "order_rank"], ascending=[False, True]))
    for t, g in names.groupby("ticker", sort=False):
        g = g.sort_values("order_rank")
        sh = int(I["pos"].loc[t, "shares_13f"])
        blk, blk_note = block_until(t, I, days, g.expiry.max())
        cu = carry_until(t, I, g.expiry.max())
        done = {c: 0 for c in g.contract}
        cond = {x.contract: is_conditional(x.fill_status) for _, x in g.iterrows()}

        def cover():
            plan = sum(done.values()) * 100 / sh
            fill = sum(v for c, v in done.items() if not cond[c]) * 100 / sh
            return plan, fill
        for d in days:
            if blk is not None and d <= blk:
                pl, fl = cover()
                for _, x in g.iterrows():
                    out.append({"date": dstr(d), "ticker": t, "contract": x.contract, "order_rank": int(x.order_rank),
                                "phase": "暂停", "stage_target": np.nan, "qty": 0, "cum_qty": done[x.contract],
                                "cum_cover_name": pl, "cum_cover_fillable": fl, "conditional": cond[x.contract],
                                "limit_start": x.limit_start, "limit_lowest": x.limit_lowest, "fill_status": x.fill_status,
                                "carry_until": dstr(cu), "note": f"已排定公司活动 {blk_note}：当天及之前不开新仓"})
                continue
            day_rows = []
            post_event = (f"事件后条件：{blk_note} 的 8-K 第 7.01 或 8.01 项含业绩指引或长期目标的，重跑就绪前本名不新卖；"
                          "不含的，分析师目标价有变时用 --reprice 加 --pt（--ptmed）按新的目标价重算合理中点与停止价后执行（P16）") if blk is not None else ""
            for _, x in g.iterrows():
                c = x.contract
                lo_, hi_ = int(x.contracts_20), int(x.contracts_30)
                first = done[c] < lo_
                tgt = lo_ if first else hi_
                q = int(max(0, min(int(x.daily_cap), tgt - done[c])))
                done[c] += q
                note = (f"有条件：底价高于 ask，挂底价、不降价；按 {ASOF_S} 收盘报价不会成交，未成交部分次日顺延" if (q > 0 and cond[c])
                        else ("DAY 单未成交部分顺延到次一交易日" if q > 0 else ""))
                if post_event and q > 0:
                    note = (note + "；" if note else "") + post_event
                day_rows.append({"date": dstr(d), "ticker": t, "contract": c, "order_rank": int(x.order_rank),
                                 "phase": "到下限" if first else "下限到上限", "stage_target": tgt, "qty": q, "cum_qty": done[c],
                                 "conditional": cond[c], "limit_start": x.limit_start, "limit_lowest": x.limit_lowest,
                                 "fill_status": x.fill_status, "carry_until": dstr(cu), "note": note})
            pl, fl = cover()
            for z in day_rows:
                z["cum_cover_name"], z["cum_cover_fillable"] = pl, fl
            out += day_rows
    cols = ["date", "ticker", "contract", "order_rank", "phase", "stage_target", "qty", "cum_qty", "cum_cover_name",
            "cum_cover_fillable", "conditional", "limit_start", "limit_lowest", "fill_status", "carry_until", "note"]
    return pd.DataFrame(out, columns=cols)


# ================================================================== 原则与依据
def principles(I: dict, recs: pd.DataFrame, sell: list[str], xrev: dict) -> pd.DataFrame:
    a1 = pd.read_csv(RICH / "study" / "a1_cells.csv")
    a1 = a1[(a1.scope == "合并") & (a1.period == "all") & (a1.monthly == "all")].set_index(["otm_bin", "dte_bin"])
    a5 = pd.read_csv(RICH / "study" / "a5_tenor.csv")
    a5 = a5[(a5.period == "all") & (a5.otm_bin == "全部")]
    a4 = pd.read_csv(RICH / "study" / "a4_bins.csv")
    a4 = a4[(a4.cross == "全部") & (a4.scope == "合并")].set_index("bin")
    a4p = pd.read_csv(RICH / "study" / "a4_paired.csv")
    a4p = a4p[(a4p.version == "时点一致版") & (a4p.scope == "合并") & (a4p.period == "all") & (a4p.measure == "T3 年化")].iloc[0]
    ter = pd.read_csv(RICH / "study" / "a1_tercile.csv")
    ter = ter[(ter.scope == "合并") & (ter.otm_bin == "[0,5%)")].set_index("ret_tercile")
    r2 = pd.read_csv(RICH / "model" / "a3_r2.csv")
    r2 = r2[(r2.subset == "全部") & (r2.scope == "合并") & (r2.year.astype(str) == "全部")].set_index("model")
    te = pd.read_csv(TTRIM / "T_trim_exec.csv")
    te = te[(te.ticker == "EW5") & (te.stratum == "all")]
    ts = pd.read_csv(TTRIM / "T_trim_summary.csv")
    ts = ts[(ts.ticker == "EW5") & (ts.horizon == "e") & (ts.comp == "CC-LMT")]
    xs = ts.pivot_table(index=["target_dte", "x"], columns="stratum", values="mean")
    cross_pen = (xs["ein=0"] - xs["ein=1"])

    m = recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)]
    surf = I["surf"]
    P = []

    def add(pid, title, rule, src, number, today, used):
        P.append({"id": pid, "principle": title, "rule": rule, "evidence_source": src, "evidence_number": number,
                  "today_chain": today, "how_used": used})

    # P01 K 的锚
    n_anchor = []
    for t in sell:
        s = surf[t]
        w = s[(s.dte >= WIN_LO) & (s.dte <= WIN_HI) & s.quote_valid.astype(bool) & s.bid_ge_min.astype(bool)]
        n_anchor.append(f"{t} {int(((w.strike + w.bid) >= fair_of(I, t)['fair_high']).sum())}/{len(w)}")
    rcn = [t for t in sell if t in I["rc_sell"]]
    add("P01", "K 的锚", "K ≥ S（不卖价内）且 K + bid ≥ 合理价区间上沿"
        + (f"（复核后偏贵的 {'、'.join(rcn)} 用复核合理价区间上沿）" if rcn else ""),
        "research/cc14/rich/study/a1_tercile.csv（合并，虚值 [0,5%)，按股价收益三等分）",
        f"近平值 T3 在股价收益最低三分之一 {pct(ter.loc[1, 'T3_mean'], 2, True)}，最高三分之一 {pct(ter.loc[3, 'T3_mean'], 2, True)}",
        f"DTE {WIN_LO}–{WIN_HI} 报价有效的候选中满足 K + bid ≥ 上沿的：" + "、".join(n_anchor),
        "近平值的差随股价方向反号，属方向暴露；K 不低于 S、有效卖出价不低于合理价上沿，被行权就是在估值上沿之上减仓")
    # P02 三档
    t3 = [f"{b} {pct(a1.loc[(b, '36–52'), 'T3_mean'], 2, True)} [{pct(a1.loc[(b, '36–52'), 'T3_lo'], 2, True)}, {pct(a1.loc[(b, '36–52'), 'T3_hi'], 2, True)}]"
          for b in ("[0,5%)", "[5,10%)", "[10,15%)", "[15,25%)", "[25,40%]")]
    bands = []
    for nm, _tg, lo, hi, cl in TIERS:
        sp = []
        for t in sell:
            c = candidates(surf[t], fair_of(I, t)["fair_high"])
            g = c[c.tier == nm]
            if len(g):
                sp.append(float(g.spread_pct.median()))
        bands.append(f"{nm} 价差中位数 {pct(np.median(sp), 1) if sp else '无'}")
    add("P02", "delta 三档", "近档 0.25 < Δ ≤ 0.35、中档 0.15 < Δ ≤ 0.25、远档 0.05 ≤ Δ ≤ 0.15；每档取 OI 最大的整数行权价",
        "research/cc14/rich/study/a1_cells.csv（合并，36–52 天，T3_mean 与 CI）",
        "36–52 天各虚值档 T3：" + "；".join(t3),
        "偏贵名字合格候选（三档内）：" + "；".join(bands) + f"；所选合约虚值 {pct(m.moneyness.min(), 1)} 到 {pct(m.moneyness.max(), 1)}",
        p02_use(a1, m))
    # P03 月度
    mo = a5[(a5.scope == "合并") & (a5.dte_bin == "36–52")].set_index("monthly")
    gap_m = float(mo.loc["月度", "mid"] - mo.loc["月度", "bid"]) if "mid" in mo.columns else np.nan
    gap_w = float(mo.loc["周度", "mid"] - mo.loc["周度", "bid"]) if "mid" in mo.columns else np.nan
    liq = pd.read_csv(OPT / "liquidity.csv")
    share, share_v = [], []
    for t in sell:
        q = liq[(liq.ticker == t) & (liq.dte >= WIN_LO) & (liq.dte <= WIN_HI)]
        tot = q.oi_total.sum()
        mm = q[q.is_monthly].oi_total.sum()
        share.append(f"{t} {pct(mm / tot if tot else np.nan, 0)}")
        share_v.append(mm / tot if tot else np.nan)
    add("P03", "标准月度优先", f"DTE {WIN_LO}–{WIN_HI} 内先找标准月度，再找周度",
        "research/cc14/rich/study/a5_tenor.csv（合并，36–52 天，月度与周度）",
        f"年化 T1_bid 月度 {pct(mo.loc['月度', 'ann_bid'], 2, True)}、周度 {pct(mo.loc['周度', 'ann_bid'], 2, True)}；mid 与 bid 之差（波动率点）月度 {num(gap_m, 2)}、周度 {num(gap_w, 2)}",
        f"窗口内各到期 OI 合计中标准月度所占比例：" + "、".join(share),
        f"A5 中月度的 mid 与 bid 之差{'小于' if gap_m < gap_w else '不小于'}周度；本期窗口内标准月度占 OI 的比例在 {min(share_v):.0%} 到 {max(share_v):.0%} 之间，容量与买回时的价差都看它")
    # P04 期限
    tn = a5[(a5.scope == "合并") & (a5.monthly == "all")].set_index("dte_bin")
    add("P04", "期限取窗口内最长的标准月度", "同档内按 DTE 由长到短选到期，不超过 70 天",
        "research/cc14/rich/study/a5_tenor.csv（合并，全部虚值档）",
        "年化 T1_bid：" + "；".join(f"{b} 天 {pct(tn.loc[b, 'ann_bid'], 2, True)} [{pct(tn.loc[b, 'ann_bid_lo'], 2, True)}, {pct(tn.loc[b, 'ann_bid_hi'], 2, True)}]" for b in ("7–20", "21–35", "36–52")),
        "所选合约的 DTE：" + "、".join(f"{t} {int(m[m.ticker == t].dte.max())}" for t in sell if (m.ticker == t).any()),
        ("按年计，三个期限档的年化 T1_bid 随期限" + ("单调上升（亏得越来越少）" if (tn.loc['7–20', 'ann_bid'] < tn.loc['21–35', 'ann_bid'] < tn.loc['36–52', 'ann_bid']) else "不单调")
         + "（A5，探索）；53–70 天没有期权历史，所以止于用户的 1–2 个月"))
    # P05 财报
    xe = []
    for t in sell:
        e = I["ei"].loc[t]
        ex = xrev[t]["expiries"]["all"]
        xe.append(f"{t} 财报 {e.next_d}（{'已确认' if bool(e.confirmed) else '估计'}；隐含 σ_E ÷ 历史尺度 {num(e.ratio_sigmaE_to_s, 2)}）：窗口内到期 "
                  + "、".join(f"{d[5:]} {'跨' if v else '不跨'}" for d, v in ex.items()))
    pen_ci = ts.pivot_table(index=["target_dte", "x"], columns="stratum", values=["ci_lo", "ci_hi"])
    n_ov = int(sum((pen_ci[("ci_hi", "ein=1")] >= pen_ci[("ci_lo", "ein=0")]) & (pen_ci[("ci_hi", "ein=0")] >= pen_ci[("ci_lo", "ein=1")])))
    a4x = pd.read_csv(RICH / "study" / "a4_bins.csv")
    a4x = a4x[(a4x.scope == "合并") & a4x.cross.isin(["按跨处理", "不跨"])].set_index(["bin", "cross"])
    a4_txt, a4_ov = [], []
    for b in ("财报前 6–15", "财报前 16+"):
        y, n = a4x.loc[(b, "按跨处理")], a4x.loc[(b, "不跨")]
        ov = (y.T3_hi >= n.T3_lo) and (n.T3_hi >= y.T3_lo)
        a4_ov.append(ov)
        a4_txt.append(f"{b} 天开仓：跨 {pct(y.T3_mean, 2, True)} [{pct(y.T3_lo, 2, True)}, {pct(y.T3_hi, 2, True)}]，不跨 {pct(n.T3_mean, 2, True)} [{pct(n.T3_lo, 2, True)}, {pct(n.T3_hi, 2, True)}]，CI {'重叠' if ov else '不重叠'}")
    add("P05", "跨不跨财报",
        f"到期按规则 4 取主选；主选跨财报而窗口内有不跨财报的候选到期时，按同规则在不跨财报的到期上另选，"
        f"下限张数无容量缺口且按张数加权的相对公允不低于主选时改用；否则跨财报，由含跳空的底价收取跳空的代价",
        "research/cc14/rich/study/a4_bins.csv、a4_paired.csv（合并，时点一致版）；research/strategy/T_trim_summary.csv（EW5，到期时点 CC−LMT）",
        "开仓时距财报（mid，波动率点）：" + "；".join(f"{b} {num(a4.loc[b, 'mid'], 2, True)} [{num(a4.loc[b, 'mid_lo'], 2, True)}, {num(a4.loc[b, 'mid_hi'], 2, True)}]" for b in ("财报前 0–5", "财报前 6–15", "财报前 16+", "财报后 1–5"))
        + f"；配对 X − Y 年化 T3 {pct(a4p.est, 2, True)} [{pct(a4p.lo, 2, True)}, {pct(a4p.hi, 2, True)}]；按跨与不跨分的 T3：" + "；".join(a4_txt)
        + f"；T 研究跨财报比不跨财报的 CC−LMT 低 {pct(cross_pen.min(), 2)} 到 {pct(cross_pen.max(), 2)}（{len(cross_pen)} 格，跨与不跨的 CI 重叠 {n_ov} 格）",
        "；".join(xe),
        p05_crossing_use(xrev, sell, m, cross_pen, n_ov, len(cross_pen), a4_ov, I))
    # P06 曲面相对贵
    rv = []
    for t in sell:
        q = m[m.ticker == t]
        if len(q):
            rv.append(f"{t} " + "/".join(f"{x.tier} {num(x.rich_vp_mid, 1, True)}" for _, x in q.sort_values('order_rank').iterrows()))
    add("P06", "曲面上的相对贵", "同档内 OI 不低于最大者一半的行权价中，相对公允高出 OI 最大者半个价差折合的波动率点以上时改取它",
        "research/cc14/rich/study/a1_cells.csv（合并，虚值 [25,40%]）",
        f"[25,40%]×7–20 mid {num(a1.loc[('[25,40%]', '7–20'), 'mid'], 2, True)}、bid {num(a1.loc[('[25,40%]', '7–20'), 'bid'], 2, True)}；[25,40%]×36–52 mid {num(a1.loc[('[25,40%]', '36–52'), 'mid'], 2, True)}",
        "所选合约相对公允（mid，波动率点）：" + "；".join(rv),
        f"远虚值在 7–20 天按 mid 为 {num(a1.loc[('[25,40%]', '7–20'), 'mid'], 2, True)}，到 36–52 天为 {num(a1.loc[('[25,40%]', '36–52'), 'mid'], 2, True)}；"
        "在用户的期限内不足以单独加大远档，只作同档内的裁决（且差额须超过报价本身半个价差的不确定）")
    # P07 梯子
    ratio = (te.p_lmt_fill / te.p_cc_assign)
    add("P07", "梯子", f"覆盖分到最多 {len(TIERS)} 个行权价（同一到期），单一行权价 ≤ 总张数的 {pct(MAX_LEG_SHARE, 0)}",
        "research/strategy/T_trim_exec.csv（EW5，全部）；STRATEGY_CC14 §6.2",
        f"限价单成交概率是 call 被行权概率的 {num(ratio.min(), 2)} 到 {num(ratio.max(), 2)} 倍；触及 K 后回落占全部起点 {pct(te.share_b.min(), 1)} 到 {pct(te.share_b.max(), 1)}",
        "每名腿数：" + "、".join(f"{t} {int((m.ticker == t).sum())}" for t in sell),
        "单一 K 的 call 只在到期收盘高于 K 时减仓；分三个 K 让减仓按价位分批，路径不同的结果互相平滑")
    # P08 容量与分批
    caps = []
    for t in sell:
        q = m[m.ticker == t]
        if len(q):
            caps.append(f"{t} 最大占 OI {pct(q.cap_used_30.max(), 1)}（上限张数）、缺口 {int(q.gap30_name.iloc[0])} 张")
    add("P08", "容量与分批", f"每档张数 ≤ OI 的 {pct(CAP_FRAC, 0)}；每档每日 ≤ max({BATCH_MIN}, 前一日成交量 × {pct(BATCH_VOL_FRAC, 0)})",
        "SPEC §3.2；research/cc14/MODEL_SPEC.md §11 第 7 条",
        f"上限 {pct(CAP_FRAC, 0)}、分批 max({BATCH_MIN}, {pct(BATCH_VOL_FRAC, 0)} × 成交量)",
        "；".join(caps), "超过就拆到其他档或记为缺口，不挤进同一行权价")
    # P09 价差成本
    a1all = a1.loc[("全部", "全部")]
    sp_t = []
    for t in sell:
        q = m[m.ticker == t]
        if len(q):
            sp_t.append(f"{t} " + "/".join(f"{x.tier} {pct(x.spread_pct, 1)}" for _, x in q.sort_values('order_rank').iterrows()))
    add("P09", "价差成本", f"候选价差 ≤ mid 的 {pct(SPREAD_MAX_CAND, 0)}；同档优先 ≤ {pct(SPREAD_TIGHT, 0)}",
        "research/cc14/rich/study/a1_cells.csv（合并，全部）",
        f"mid {num(a1all['mid'], 2, True)} 与 bid {num(a1all['bid'], 2, True)} 个波动率点，按 bid 成交比按 mid 少 {num(a1all['mid'] - a1all['bid'], 2)} 个波动率点；[25,40%]×36–52 的 bid 权利金占股价 {pct(a1.loc[('[25,40%]', '36–52'), 'prem_bid_mean'], 2)}，[0,5%)×36–52 为 {pct(a1.loc[('[0,5%)', '36–52'), 'prem_bid_mean'], 2)}",
        "所选合约价差：" + "；".join(sp_t),
        "从 mid 起挂、逐档降价，把价差成本限制在 mid 到底价之间")
    # P10 挂单与底价
    fl = []
    for t in sell:
        s = surf[t]
        w = s[(s.dte >= WIN_LO) & (s.dte <= WIN_HI) & s.quote_valid.astype(bool) & s.bid_ge_min.astype(bool)]
        fl.append(f"{t} mid ≥ 底价 {int((w.mid >= w.p_floor_spec_tick).sum())}/{len(w)}")
    add("P10", "挂单与底价", f"DAY 限价 {OPEN_T}–{CLOSE_T}（美东），从 mid 起每 {STEP_MIN} 分钟降 max(1 个最小变动价位, (mid − 底价)/4)，不低于 max(bid, 底价)",
        "research/cc14/MODEL_SPEC.md §11 第 7 条；research/cc14/sell/options/surface_<T>.csv（p_floor_spec_tick）",
        f"底价 = 模型 A 公允价（σ_P、J、μ = r）+ 费用 {FEE:.2f} 美元/股",
        "；".join(fl), "不低于公允价卖；底价高于 ask 的合约照挂底价、不降价")
    # P11 择时
    add("P11", "不择时、分日进场", f"未来 {N_DAYS} 个交易日先到下限张数（⌈20%⌉）再到上限张数（⌊30%⌋）",
        "research/cc14/rich/model/a3_r2.csv（合并，全部年份）",
        f"样本外 R²：本股模型 {num(r2.loc['own', 'r2'], 4, True)}、借用同业模型 {num(r2.loc['pooled', 'r2'], 4, True)}",
        "所选合约的进场日见 schedule.csv",
        f"两个模型的样本外 R² 绝对值都不超过 {max(abs(r2.loc['own', 'r2']), abs(r2.loc['pooled', 'r2'])):.4f}，事先择时没有可用的预测力，所以按容量与分批上限机械进场，不等某一天")
    # P12 被行权即减仓
    ov = te.groupby("target_dte").cc_overshoot.mean()
    add("P12", "被行权即减仓，不防御性展期", "到期价内就让股票按 K 交割；不买回、不展期",
        "research/strategy/T_trim_exec.csv（EW5，cc_overshoot）；用户 2026-09-29 决定",
        "被行权时到期收盘平均高出 K：" + "；".join(f"{int(k)} 天 {pct(v, 1)}" for k, v in ov.items()),
        "所选合约现实口径 P(被行权)：" + "；".join(f"{t} " + "/".join(pct(x, 0) for x in m[m.ticker == t].sort_values('order_rank').p_assign_real) for t in sell if (m.ticker == t).any()),
        "这部分涨幅是登记的减仓代价，展期只会把减仓推迟")
    # P13 权利金循环
    rcs = []
    for t in sell:
        q = m[m.ticker == t]
        if len(q):
            rcs.append(f"{t} " + "/".join(f"{num(x.recycle_cost, 2)}（门槛 {num(x.recycle_thr, 2)}）" for _, x in q.sort_values('order_rank').iterrows()))
    add("P13", "权利金循环", f"权利金跌到入场价的 {pct(RECYCLE_FRAC, 0)} 以下且剩余 ≥ {RECYCLE_MIN_SESS} 个交易日：可以买回，再卖下一期",
        "SPEC §3.2；今日链上同名合约的半价差",
        f"循环成本 = 买回半价差 + 新卖半价差 + 两次费用；所选各腿循环成本占门槛价 {pct(m.recycle_cost_vs_thr.min(), 0)} 到 {pct(m.recycle_cost_vs_thr.max(), 0)}（中位数 {pct(m.recycle_cost_vs_thr.median(), 0)}），占现价 {pct(m.recycle_cost_vs_S.min(), 2)} 到 {pct(m.recycle_cost_vs_S.max(), 2)}",
        "；".join(rcs) + f"；循环成本不低于门槛价、因而本期不循环的腿：{'、'.join(m[~m.recycle_ok.astype(bool)].contract) or '无'}",
        "循环成本不低于门槛价时，买回所付的交易成本已超过剩下的权利金，该腿不循环、持有到期；不满足剩余交易日条件也持有到期")
    # P14 估值停止（用户 ±10% 口径）
    allsell = list(I["stops"])
    stops = [f"{t} {num(I['stops'][t]['stop_px'], 2)}（{pct(I['stops'][t]['stop_vs_S'], 1, True)}）" for t in allsell]

    def now_txt(t):
        VI = band_inputs(I, t)
        return (f"{t} 合理中点 {num(VI['fair_mid'], 2)}（{band_fams_text(VI)}），现价 ÷ 中点 − 1 = {pct(VI['S'] / VI['fair_mid'] - 1, 1, True)}")
    add("P14", "估值回到合理区间时停止卖新的",
        f"你的 ±{pct(RC_BAND, 0)} 口径（用户 2026-10-04 决定）：现价 ÷ 合理中点 − 1 降到 {pct(RC_BAND, 0)} 以下即停止卖新的，"
        f"停止价 = 合理中点 × {1 + RC_BAND:.1f} 以下的最高一分；合理中点 = 同业相对、分析师目标价、DCF、本股历史倍数四类估值合理价的中位数"
        "（ENTG、FORM 为估值复核主口径），不随现价变；分析师目标价有变时用 `--reprice … --asof 当日 --pt`（中位数 `--ptmed`）当天重算，"
        "季报等申报按 rerun_triggers.csv 重跑 user_band.py 及其上游。规格五项的逐价停止价与 INTC、AXTI 的 1.4 × 200 日均线滚动规则只作参考",
        "research/cc14/sell/user_band/user_band.csv（src/cc14/sell/user_band.py）；research/cc14/sell/recheck/recheck.csv、recheck/method/fair_values.csv"
        "；参考：research/cc14/sell/valuation/lenses.csv、reverse_dcf.csv、v1_history.csv",
        "；".join(now_txt(t) for t in allsell),
        "停止价：" + "；".join(stops) + "。规格综合的参考停止价（不决定停卖）：" + "；".join(spec_stop_brief(I, t) for t in allsell),
        "停止价是价格的门槛：每笔下单前用 IB 实时最后成交价对照停止价，不必重跑；它不随每天的价格数据变（没有均线），"
        "只随分析师目标价（--pt、--ptmed 当天重算）与申报（重跑）变；已卖出的 call 不因此买回")
    # P15 除息
    dv = []
    for t in sell:
        q = m[m.ticker == t]
        if len(q):
            d = common_divs(I, t, q.expiry.max())
            dv.append(f"{t} " + ("、".join(f"{dstr(x.ex_date)} {num(x.amount, 3)}（{x.status}）" for _, x in d.iterrows()) if len(d) else "无"))
    add("P15", "除息前提前行权检查", "除息前一交易日：call 价内且 bid − (S − K) < 股息 → 预计被提前行权，接受（即在 K 减仓）",
        f"research/cc14/MODEL_SPEC.md §11 第 6 条；data/cc14/refresh/{ASOF_D}/dividends.csv",
        div_evidence(I, m), "到期前的除息：" + "；".join(dv), "提前行权等同于在 K 减仓，只需提前备好交割")
    # P16 事件变化
    mu_j = mu_jump()
    add("P16", "财报、解禁日期变化",
        "财报日由估计变为公司确认、确认日仍在所选到期之前且不在当日：跨财报标记不变，照常按价格表执行；"
        "确认日在所选到期之后、原本不跨财报的名字确认在到期之前、或财报已公布：先重跑数据、期权、估值与本计划，"
        "重跑就绪之前该名字当日不新卖（§5.1 第 0 条 (d)）。已排定的投资者日与解禁：当天及之前不开新仓；"
        "之后，相关 8-K 第 7.01 或 8.01 项（外国申报人为 6-K）含业绩指引或长期目标的，须重跑，重跑就绪之前不新卖；"
        "不含的，分析师目标价有变时用 --reprice 加 --pt（--ptmed）按新的目标价重算合理中点与停止价后执行",
        "research/cc14/sell/data/REFRESH.md §4.1、§4.3；cbrs_lockup_schedule.csv",
        f"MU 09-30 财报两日跳空 {pct(mu_j['J'], 2, True)}，09-25 链隐含 σ_E {pct(mu_j['sE'], 2)}；CBRS 未到的解禁：" + lockup_text(I),
        "已持有的 call 不受影响；新卖出按重跑后的结论"
        + "".join(f"；{t} 推迟开仓（规则 13）：{d['block_event']}当天及之前不开新仓，{ASOF_S} 窗口内的到期在其后第一个交易日 {dstr(d['first_open'])} 之前都已过顺延截止日，"
                  f"{dstr(d['first_open'])} 起开仓，开仓前先重跑" for t, d in I.get("defer", {}).items()),
        "底价只含财报跳空，不含投资者日与解禁的冲击，所以这类事件之前不开新仓")
    return pd.DataFrame(P)


def div_evidence(I: dict, m: pd.DataFrame) -> str:
    rows = []
    for _, x in m.iterrows():
        d = common_divs(I, x.ticker, x.expiry)
        for _, y in d.iterrows():
            rows.append((x.contract, float(y.amount), float(y.amount) / float(x.S), float(x.mid)))
    if not rows:
        return f"所选合约 {len(m)} 腿，到期前除息 0 次"
    mx = max(rows, key=lambda z: z[1])
    return (f"到期前有除息的腿 {len(rows)} 张；最大股息 {num(mx[1], 3)} 美元（{mx[0]}，占现价 {pct(mx[2], 3)}，该合约 mid {num(mx[3], 2)}）；"
            "条件 bid − (S − K) < 股息")


def prior_text() -> str:
    a1 = pd.read_csv(RICH / "study" / "a1_cells.csv")
    a1 = a1[(a1.scope == "合并") & (a1.period == "all") & (a1.monthly == "all")].set_index(["otm_bin", "dte_bin"])
    al, t3 = a1.loc[("全部", "全部")], a1.loc[("全部", "36–52")]
    ts = pd.read_csv(TTRIM / "T_trim_summary.csv")
    it = ts[(ts.ticker == "INTC") & (ts.horizon == "e") & (ts.comp == "CC-LMT") & (ts.stratum == "all")]
    return (f"按 bid 卖出对冲后平均 {num(al.bid, 2, True)} 个波动率点 [{num(al.bid_lo, 2, True)}, {num(al.bid_hi, 2, True)}]（cc14-rich A1，合并）；"
            f"36–52 天卖 call 减在 K 挂限价单 T3 {pct(t3.T3_mean, 2, True)} [{pct(t3.T3_lo, 2, True)}, {pct(t3.T3_hi, 2, True)}]；"
            f"INTC 在 T 研究中 CC − LMT 为负的组合 {int((it['mean'] < 0).sum())}/{len(it)}")


def a4_frames():
    a4 = pd.read_csv(RICH / "study" / "a4_bins.csv")
    a4 = a4[(a4.cross == "全部") & (a4.scope == "合并")].set_index("bin")
    a4p = pd.read_csv(RICH / "study" / "a4_paired.csv")
    a4p = a4p[(a4p.version == "时点一致版") & (a4p.scope == "合并") & (a4p.period == "all") & (a4p.measure == "T3 年化")].iloc[0]
    return a4, a4p


def lockup_text(I: dict) -> str:
    """CBRS 未到的解禁：日期取 event_calendar（含推算的最后一批），股数取招股书分批表。"""
    ev = I["evc"][(I["evc"].ticker == "CBRS") & (I["evc"].type == "lockup_release") & (I["evc"].date > ASOF)].sort_values("date")
    lk = I["lock"]
    out = []
    for _, x in ev.iterrows():
        m = lk[lk.date.astype(str) == dstr(x.date)]
        amt = f"至多 {num(float(m.shares_m.iloc[0]), 1)} 百万股" if len(m) and np.isfinite(float(m.shares_m.iloc[0])) else "剩余全部锁定股"
        out.append(f"{dstr(x.date)}（{amt}，{'已确认' if bool(x.confirmed) else '推算'}）")
    return "、".join(out) if out else "无"


def p02_use(a1, m) -> str:
    rows = {b: a1.loc[(b, "36–52")] for b in ("[0,5%)", "[5,10%)", "[10,15%)", "[15,25%)", "[25,40%]")}
    pos = [b for b, r in rows.items() if r.T3_lo > 0]
    neg = [b for b, r in rows.items() if r.T3_hi < 0]
    inc = [b for b, r in rows.items() if r.T3_lo <= 0 <= r.T3_hi]
    lo_m = float(m.moneyness.min())
    txt = f"CI 在 0 之上的档：{'、'.join(pos) or '无'}；在 0 之下的：{'、'.join(neg) or '无'}；含 0 的：{'、'.join(inc) or '无'}。"
    if pos:
        txt += (f"CI 在 0 之上的档按股价三等分反号（P01），属方向暴露；本期所选合约虚值最小 {pct(lo_m, 1)}，"
                + ("不在这些档内" if all(lo_m >= float(b.strip("[)]").split(",")[1].rstrip("%")) / 100 for b in pos) else "部分在这些档内") + "。")
    txt += "所以三档并用、张数平均分；每档取 OI 最大者保证容量与退出成本"
    return txt


def p05_use(a4, a4p) -> str:
    pre = ["财报前 0–5", "财报前 6–15", "财报前 16+"]
    best = max(pre, key=lambda b: a4.loc[b, "mid"])
    post = a4.loc["财报后 1–5"]
    overl = post.mid_hi >= a4.loc[best, "mid_lo"]
    sig = (a4p.lo > 0) or (a4p.hi < 0)
    return (f"mid 点估计最高的是“{best}”（{num(a4.loc[best, 'mid'], 2, True)}），财报后 1–5 为 {num(post.mid, 2, True)}，"
            f"两者 CI {'重叠' if overl else '不重叠'}；配对检验 CI {'不含 0' if sig else '含 0'}。所以不在财报后专门等待；"
            "只有不跨财报的到期在容量与相对公允上都不差于主选时才换过去（P05 规则）；"
            "跨财报的代价是跳空穿过 K，按登记的口径即在 K + p 减仓")


def p05_crossing_use(xrev: dict, sell: list[str], m: pd.DataFrame, cross_pen: pd.Series, n_ov: int, n_cells: int,
                     a4_ov: list[bool], I: dict) -> str:
    """P05 的用法：逐名说明跨财报是否可选、罚分与底价中跳空部分的比较、有选择时的取舍（全部由数据生成）。"""
    forced = [t for t in sell if xrev[t].get("main", {}).get("cross") and not xrev[t]["expiries"]["nocross_all"]]
    none_x = [t for t in sell if xrev[t].get("main", {}).get("n_legs") and not xrev[t]["main"]["cross"]]
    choice = [t for t in sell if xrev[t].get("alt") is not None]
    other = [t for t in sell if t not in forced + none_x + choice]
    out = [f"窗口 DTE {WIN_LO}–{WIN_HI} 内每个到期都跨财报、跨不可避免的：{'、'.join(forced) or '无'}；所选到期不跨财报的：{'、'.join(none_x) or '无'}；"
           f"有不跨财报的到期可选的：{'、'.join(choice) or '无'}" + (f"；其他：{'、'.join(other)}" if other else "")]
    xl = m[m.cross_earnings.astype(bool)]
    jv = (xl.floor_jump_usd / xl.S) if len(xl) else pd.Series(dtype=float)
    pmin, pmax = float(cross_pen.min()), float(cross_pen.max())
    if len(jv):
        jmin, jmax = float(jv.min()), float(jv.max())
        rel_ = ("全部高于罚分上限" if jmin > pmax else "全部低于罚分下限" if jmax < pmin else "与罚分区间重叠")
        per = "；".join(f"{t} {pct(float((g.floor_jump_usd / g.S).min()), 2)} 到 {pct(float((g.floor_jump_usd / g.S).max()), 2)}"
                       for t, g in xl.groupby("ticker", sort=False))
        jtxt = f"本计划跨财报各腿底价中的跳空部分（模型 A 公允价减去无跳空对照）占现价 {pct(jmin, 2)} 到 {pct(jmax, 2)}（{per}），{rel_}"
    else:
        jtxt = "本期没有跨财报的腿"
    out.append(f"T 研究的跨财报罚分（CC−LMT 低 {pct(pmin, 2)} 到 {pct(pmax, 2)}）来自按 bid 卖、底价不含跳空的备兑 call，是跳空穿过 K 未被收取的部分；"
               f"{n_cells} 格中跨与不跨的 CI 重叠 {n_ov} 格。{jtxt}。A4 按跨与不跨分的 T3 在 6–15 天与 16+ 天两档 CI {'均重叠' if all(a4_ov) else '有不重叠'}")
    if n_ov == n_cells and all(a4_ov):
        out.append("两项研究都不能把跨与不跨区分开，跨财报的预期代价由底价中的跳空部分收取，所以跨财报本身不是换到期的理由；有不跨财报的到期时，按容量与相对公允比较")
    else:
        out.append("至少一项研究区分出了跨与不跨，有不跨财报的到期时按规则比较，且跨财报的腿须底价含跳空")
    for t in choice:
        xr = xrev[t]
        mn, al = xr["main"], xr["alt"]
        n20, n30 = xr["cover"]["n_lo"], xr["cover"]["n_hi"]
        cand = xr["expiries"]["cand"]
        nx = "、".join(f"{d}（DTE {cand[d]['dte']}，{'标准月度' if cand[d]['monthly'] else '非标准月度'}，候选 {cand[d]['n']} 个，OI 合计 {int(cand[d]['oi'])}，最大 {int(cand[d]['max_oi'])}）"
                      for d in xr["expiries"]["nocross_cand"])

        def desc(z):
            if not z.get("n_legs"):
                return "三档候选为空"
            return (f"{'、'.join(z['contracts'])}，⌊25%·OI⌋ 合计 {z['cap_total']} 张，下限缺口 {z['gap20']} 张、上限缺口 {z['gap30']} 张；"
                    f"按张数加权年化 bid {pct(z['ann_bid_w'], 1)}、相对公允 {num(z['rich_w'], 2, True)} 个波动率点；"
                    f"K + 挂单最低价相对合理价上沿 {pct(min(z['eff_vs_hi']), 1, True)} 到 {pct(max(z['eff_vs_hi']), 1, True)}；"
                    + (f"底价中的跳空部分占现价 {pct(min(z['jump_vs_S']), 2)} 到 {pct(max(z['jump_vs_S']), 2)}" if max(z["jump_vs_S"]) > 0
                       else "不跨财报，底价中没有跳空部分"))
        if xr["choice"] == "替代":
            why = "替代下限张数无容量缺口，且相对公允不低于主选，改用不跨财报的到期"
        elif not xr.get("alt_ok_cap"):
            why = f"替代在下限 {n20} 张上有 {al.get('gap20', n20)} 张容量缺口，保持主选"
        else:
            why = f"替代的相对公允 {num(al['rich_w'], 2, True)} 低于主选 {num(mn['rich_w'], 2, True)} 个波动率点，保持主选"
        e = I["ei"].loc[t]
        warn = (f"；财报日 {e.next_d} 为估计，公司确认的日期若早于 {xr['expiries']['nocross_cand'][0]}，该到期也跨财报" if not bool(e.confirmed) else "")
        out.append(f"{t}（下限 {n20} 张、上限 {n30} 张）：不跨财报的候选到期 {nx}。替代：{desc(al)}。主选：{desc(mn)}。取舍：{why}{warn}")
    return "。".join(out)


def common_divs(I: dict, t: str, expiry) -> pd.DataFrame:
    d = I["div"]
    return d[(d.ticker == t) & (d.ex_date > ASOF) & (d.ex_date <= pd.Timestamp(expiry))]


REPRICE_EG = ",".join(f"{t}={round(SD.close_raw(t) * 1.02, 1):g}" for t in ("INTC", "LITE"))   # 用法示例：两名现价各加 2%


def mu_jump() -> dict:
    px = SD.load_prices("close_raw", ["MU"])["MU"]
    J = math.log(float(px.loc["2026-10-01"]) / float(px.loc["2026-09-29"]))
    src = DAT / "iv30_compare.csv"           # 09-25 链隐含的 σ_E：10-02 那一期在本期文件里，其后各期在 10-02 存档里
    if "sigma_E_0925" not in pd.read_csv(src, nrows=0).columns:
        src = ROOT / "research" / "cc14" / "sell" / "archive" / "2026-10-02" / "data" / "iv30_compare.csv"
    iv = pd.read_csv(src).set_index("ticker")
    col = [c for c in iv.columns if c.startswith("sigma_E") and "0925" in c]
    sE = float(iv.loc["MU", col[0]]) if col else float("nan")
    return {"J": J, "sE": sE}


# ================================================================== 持仓管理表（18 只）
def upstream_text(VI: dict) -> str:
    """合理中点的上游：申报后须重跑的脚本（按顺序）。"""
    rc = ("ENTG、FORM 的估值复核 src/cc14/sell/recheck/ 的 data.py、multiples.py、intrinsic.py（先 fetch 新申报再 build）与 synthesis.py"
          "（写 recheck.csv 的复核主口径）") if VI["rc"] else ""
    return ("refresh、fundamentals、valuation、方法复核 src/cc14/sell/recheck/method.py（写 recheck/method/fair_values.csv）"
            + (f"、{rc}" if rc else "") + "、src/cc14/sell/user_band.py（写 user_band.csv）、options 与本计划")


BAND_PX_VAL = "估值口径现价（本地股折算，不含 ADR 溢价）"
BAND_PX_QUOTE = "现价（IB 实时）"


def band_px_basis(VI: dict) -> dict:
    """用户 ±10% 口径用哪个现价：user_band.csv 的 price_val（估值口径）。报价口径（price_quote，IB 看到的价）与之不同
    （TSM 的 ADR 溢价）时，门槛另给报价口径的等价值 = 估值口径门槛 ÷ q2v（q2v = 10-02 的 price_val ÷ price_quote），
    防止把 IB 的 ADR 报价直接除合理中点。flip = 估值口径偏贵的最低一分（P ≥ (1 + RC_BAND)·中点）。"""
    adr = abs(VI["S_quote"] - VI["S"]) > 1e-9
    mid = VI["fair_mid"]
    flip = round(rc_stop_at(mid) + 0.01, 2)
    flip_q = quote_px(VI, flip, "≥") if adr else flip
    return {"adr": adr, "label": BAND_PX_VAL if adr else BAND_PX_QUOTE, "short": "估值口径现价" if adr else "现价", "S": VI["S"], "S_quote": VI["S_quote"],
            "flip": flip, "flip_quote": flip_q}


def quote_px(VI: dict, px: float, what: str) -> float:
    """估值口径价 px 的报价口径等价值（按 10-02 的 q2v）：what 为 "≥" 时向上取到分（报价 ≥ 它 ⇒ 估值口径 ≥ px），
    为 "≤" 时向下取到分（报价 ≤ 它 ⇒ 估值口径 ≤ px）。"""
    x = round(px / VI["q2v"] * 100, 6)
    return (math.ceil(x) if what == "≥" else math.floor(x)) / 100


def band_quote_note(VI: dict, px: float, what: str) -> str:
    """估值口径价 px 的报价口径等价值说明（只在有 ADR 溢价时非空）。"""
    b = band_px_basis(VI)
    if not b["adr"]:
        return ""
    q = quote_px(VI, px, what)
    return (f"；IB 显示的是 ADR 报价，不能直接除合理中点：按 {ASOF_S} 的比例（ADR 报价 {num(b['S_quote'], 2)} 对本地股折算 {num(b['S'], 2)}），"
            f"估值口径 {what} {num(px, 2)} 约合 ADR 报价 {what} {num(q, 2)}，ADR 溢价变了要按当天的比例重算")


def band_rule_text(I: dict, t: str, st: dict) -> str:
    """management.csv 的 valuation_stop_rule（用户 ±10% 口径）：停止价、合理中点、什么会改变中点、怎么重算。"""
    VI = band_inputs(I, t)
    b = band_px_basis(VI)
    return (f"{b['short']}不高于 {num(st['stop_px'], 2)} → 停止卖新的（你的 ±{pct(RC_BAND, 0)} 口径：{b['short']} ÷ 合理中点 {num(VI['fair_mid'], 2)} − 1 降到 "
            f"{pct(RC_BAND, 0)} 以下{band_quote_note(VI, st['stop_px'], '≤')}）。合理中点是四类估值合理价的中位数（{band_fams_text(VI)}；{VI['src']}，user_band.csv），不随现价变；"
            f"分析师家族 = 平均目标价 {num(VI['pt'], 2)} 与目标价中位数 {num(VI['pt_median'], 2)} 的中位数，目标价有变时用 "
            f"`--reprice {t}=现价 --asof 当日 --pt {t}=新平均目标价`（中位数有变加 `--ptmed {t}=新值`）重算合理中点与当天停止价，不必重跑；"
            f"季报等申报会改变其余三类，按 rerun_triggers.csv 依次重跑 {upstream_text(VI)}")


def band_cols(I: dict, t: str) -> dict:
    """management.csv 的口径列：px_basis（用户口径用哪个现价）、S_val（该口径的 10-02 价）、flip_px（该口径偏贵的最低一分）、
    flip_px_quote（报价口径等价值，与 S 列同口径）。"""
    b = band_px_basis(band_inputs(I, t))
    return {"px_basis": b["label"], "S_val": b["S"], "flip_px": b["flip"], "flip_px_quote": b["flip_quote"]}


def nosell_rule_text(I: dict, t: str) -> str:
    """不卖名字的 valuation_stop_rule：写明用哪个现价（有 ADR 溢价时给报价口径的等价门槛）、门槛与 10-02 的结论，不能读成今天可卖。"""
    VI = band_inputs(I, t)
    ub = I["ub"].loc[t]
    b = band_px_basis(VI)
    now = f"{ASOF_S} {b['label']} {num(b['S'], 2)}，÷ 合理中点 − 1 = {pct(float(ub.over), 1, True)}，{ub.verdict}"
    cond = (f"{b['short']} ÷ 合理中点 {num(VI['fair_mid'], 2)} − 1 ≥ {pct(RC_BAND, 0)}（你的口径），即{b['short']}不低于 {num(b['flip'], 2)}")
    note = band_quote_note(VI, b["flip"], "≥")
    if ub.verdict != "偏贵":
        return f"本期不卖：{now}。{cond}，且有持股时才偏贵可卖，届时重跑后按本计划的规则选约{note}"
    return f"本期不卖：{now}，但 13F 无持股，不能卖备兑 call（{cond}时算偏贵）{note}"


def spec_rule_text(st: dict | None) -> str:
    """规格综合的停止价规则（参考，不决定停卖）。"""
    if st is None:
        return "参考：规格五项不适用（报价口径与估值口径不同）"
    if st.get("verdict_S") != "偏贵":
        return f"参考：规格综合在 {ASOF_S} 收盘价已是{st.get('verdict_S')}，没有规格停止价；不决定停卖"
    if not np.isfinite(st["stop_px"]):
        return "参考：0.5 倍现价以上规格综合都是偏贵；不决定停卖"
    head = f"参考（不决定停卖）：现价不高于 {num(st['stop_px'], 2)} 时规格综合不再偏贵（五项逐价重算，在该价处 {st['changes']}）"
    if st["stop_lens"] == "V5":
        head += "；由 V5 决定，原规则按 1.4 × 200 日均线每个交易日重算（v5_rolling_stop.csv，参考）"
    return head


def management(I: dict, recs: pd.DataFrame, sell: list[str], why: dict) -> pd.DataFrame:
    rows = []
    m = recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)]
    lk = I["lock"]
    for t in TICKERS:
        comp = I["comp"].loc[t]
        ne = I["ne"].loc[t]
        q = m[m.ticker == t].sort_values("order_rank")
        expiry = q.expiry.max() if len(q) else None
        st = I["stops"].get(t) if t in sell else None
        sp = I["spec_stops"].get(t) if t in sell else None
        ub = I["ub"].loc[t]
        ev = I["evc"][(I["evc"].ticker == t) & (I["evc"].date > ASOF) & I["evc"].type.isin(SHOW_EVENT_TYPES)]
        d = common_divs(I, t, expiry) if expiry else I["div"][(I["div"].ticker == t) & (I["div"].ex_date > ASOF)].head(1)
        fv = fair_of(I, t)
        row = {"ticker": t, "verdict": fv["verdict"], "verdict_src": fv["src"], "action": "卖备兑 call" if t in sell else "本期不卖新 call",
               "legs": "；".join(q.contract) if len(q) else "",
               "recycle_thr": "；".join(f"{x.contract} ≤ {num(x.recycle_thr, 2)}" for _, x in q.iterrows()) if len(q) else "",
               "recycle_last_date": dstr(q.recycle_last_date.iloc[0]) if len(q) else "",
               "recycle_cost": "；".join(f"{x.contract} {num(x.recycle_cost, 3)}（门槛的 {pct(x.recycle_cost_vs_thr, 0)}{'' if x.recycle_ok else '，不循环'}）" for _, x in q.iterrows()) if len(q) else "",
               "valuation_stop_px": st["stop_px"] if st else np.nan,
               "valuation_stop_vs_S": st["stop_vs_S"] if st else np.nan,
               "valuation_stop_lens": st["stop_lens"] if st else "",
               "valuation_stop_changes": st.get("changes", "") if st else "",
               "valuation_stop_rule": band_rule_text(I, t, st) if st else
               nosell_rule_text(I, t),
               "band_fair_mid": float(ub.fair_mid), "band_over": float(ub.over), "verdict_band": ub.verdict, "band_src": ub.source,
               **{f"band_{k}": v for k, v in band_cols(I, t).items()},
               "spec_stop_px": sp["stop_px"] if sp else np.nan, "spec_stop_vs_S": sp["stop_vs_S"] if sp else np.nan,
               "spec_stop_lens": sp.get("stop_lens", "") if sp else "", "spec_stop_changes": sp.get("changes", "") if sp else "",
               "spec_stop_rule": spec_rule_text(sp) if t in sell else "",
               "spec_off_date": I["spec_off"][t]["date"] if t in sell else "",
               "spec_off_note": I["spec_off"][t]["note"] if t in sell else "",
               "fair_hi": fv["fair_high"], "S": float(comp.price),
               "exdiv": "；".join(f"{dstr(x.ex_date)} {num(x.amount, 3)}（{x.status}）" for _, x in d.iterrows()) if len(d) else "无",
               "exdiv_rule": ("除息前一交易日核对：call 价内且 bid − (S − K) < 股息 → 预计被提前行权，接受" if (len(d) and len(q)) else
                              ("到期前无除息" if len(q) else "")),
               "next_earnings": str(ne.next_date), "earnings_status": "已确认" if bool(ne.confirmed) else "估计",
               "crosses_expiry": bool(q.cross_earnings.any()) if len(q) else None,
               "earnings_rule": "",
               "scheduled_events": "；".join(f"{dstr(x.date)} {EVENT_ZH.get(x.type, x.type)}" for _, x in ev.iterrows()) if len(ev) else "无",
               "lockup": "", "event_rule": ""}
        if len(q):
            row["earnings_rule"] = (f"公司确认的日期若晚于 {expiry}（不再跨财报）或早于下单日，重跑后再卖；财报公布后到期前不加卖")
        else:
            row["earnings_rule"] = "财报公布后重跑数据、期权与估值；转为偏贵才按本计划选约"
        lkv = I["evc"][(I["evc"].ticker == t) & (I["evc"].type == "lockup_release") & (I["evc"].date > ASOF)]
        if len(lkv):
            row["lockup"] = "；".join(f"{dstr(x.date)}（{'已确认' if bool(x.confirmed) else '推算'}）" for _, x in lkv.iterrows())
        if t == "CBRS":
            row["event_rule"] = "解禁日是未计价事件：即使转为偏贵，最后一批解禁前不开新仓；另须合规确认本基金 CBRS 股份不受锁定、到期可交割"
        elif t == "MU" and ASOF == pd.Timestamp("2026-10-02"):
            row["event_rule"] = "09-30 财报已公布：新卖出前须以重跑后的估值为准（TTM 已变）；下一次财报估计日 " + str(ne.next_date)
        elif len(ev) and len(q) and ev.type.isin(BLOCK_EVENT_TYPES).any():
            row["event_rule"] = "已排定的公司活动当天及之前不开新仓"
        elif len(ev) and not len(q) and ev.type.isin(BLOCK_EVENT_TYPES).any():
            row["event_rule"] = "若重跑或复核后转为偏贵：已排定的公司活动当天及之前不开新仓（之后窗口内的到期见 recheck_names.csv 或重跑的期权阶段）"
        elif len(ev) and len(q):
            row["event_rule"] = "管理层出席投资者会议不是公司主办的投资者日，不阻断开仓；会上发布业绩指引的（8-K 第 7.01 或 8.01 项），按 rerun_triggers.csv 处理"
        dfr = I.get("defer", {}).get(t)
        if dfr is not None:                            # 规则 13：推迟开仓（停止价照常给出）
            fo = dfr["first_open"]
            ed = pd.Timestamp(ne.next_date) if pd.notna(ne.next_date) else None
            row["action"] = f"{DEFER_ST}（{dstr(fo)} 起）"
            row["earnings_rule"] = ((f"财报在可开仓日 {dstr(fo)} 之前公布：" if ed is not None and ASOF < ed < fo else "开仓前：")
                                    + "重跑数据、期权、估值、复核与本计划后再卖（P16）")
            row["event_rule"] = defer_text(t, I, dfr)
        rows.append(row)
    return pd.DataFrame(rows)


# ================================================================== 重跑门槛（价格以外的输入）
def start_price_up(VI: dict) -> float:
    """现价不是偏贵的名字：现价以上、综合变为偏贵的最低价（0.01 美元网格，最高到 2·S）；找不到记 NaN。"""
    S = VI["S"]
    lo_c, hi_c = int(round(S * 100)) + 1, int(round(2 * S * 100))
    if lenses_at(VI, hi_c / 100)[1] != "偏贵":
        return float("nan")
    a, b = lo_c, hi_c
    if lenses_at(VI, a / 100)[1] == "偏贵":
        return a / 100
    while b - a > 1:
        m = (a + b) // 2
        if lenses_at(VI, m / 100)[1] == "偏贵":
            b = m
        else:
            a = m
    return b / 100


def v2_growth_coef(I: dict, t: str) -> float:
    spec = str(I["lens"].loc[t, "v2_spec"])
    c = I["coef"]
    c = c[c.spec.str.startswith("主规格") & c.spec.str.contains(spec, regex=False) & (c.term == "ln1p_ntm_growth")]
    return float(c.coef.iloc[0])


REPRICE_FLAG = {"目标价": ("--pt", "平均目标价"), "一致预期增速（V3）": ("--gcons", "一致预期增速（TTM 到 FY1）"),
                "一致预期 NTM 增速（V2）": ("--ntm", "一致预期 NTM 营收增速")}


def rerun_triggers(I: dict, sell: list[str]) -> pd.DataFrame:
    """每只名字：什么会翻转"偏贵"与否（按 10-02 收盘价）。basis = 用户 ±10% 口径的行 governs 为是，决定卖不卖与是否须重跑：
    现价（卖出名字为停止价；其余为变为偏贵的最低价）、平均目标价（只进入分析师家族）、申报（须重跑 user_band.py 及其上游）。
    basis = 规格综合（参考）的行是原规格五项的翻转点（V4 目标价、V3、V2 一致预期、V5 均线、规格停止价），governs 为否：
    不决定卖不卖、不要求重跑（rerun_required 为否，sell_effect 留空），原规格综合下的结果在 spec_sell_effect、verdict_after、action。"""
    rows = []
    for t in TICKERS:
        cm = I["comp"].loc[t]
        ub = I["ub"].loc[t]
        base = {"ticker": t, "verdict_now": ub.verdict, "verdict_spec": cm.verdict, "in_sell_list": t in sell}

        def add(kind, inp, val, thr, cross, lens, l_now, l_after, v_after, action="", note="", basis=BASIS_SPEC):
            now = ub.verdict if basis == BASIS_BAND else cm.verdict
            eff = (v_after == "偏贵") != (now == "偏贵") if v_after else None
            rows.append({**base, "basis": basis, "governs": basis == BASIS_BAND, "kind": kind, "input": inp, "value_now": val,
                         "threshold": thr, "cross_when": cross, "lens": lens, "lens_now": l_now, "lens_after": l_after,
                         "verdict_after": v_after, "verdict_changes": (v_after != now) if v_after else None, "sell_effect": eff,
                         "spec_sell_effect": None, "rerun_required": bool(eff) if eff is not None else True, "action": action, "note": note})
        band_trigger_rows(I, t, sell, add, rows)
        n0 = len(rows)
        if abs(float(cm.quote_over_val) - 1) > 1e-12:
            add("全部", "任何估值输入", np.nan, np.nan, "任何变化", "", "", "", "",
                "", "报价口径（ADS）与估值口径（主上市地）不同，不逐项计算门槛")
        else:
            VI = val_inputs(I, t)
            S = VI["S"]
            L0, c0 = lenses_at(VI, S)
            # 价格
            if c0 == "偏贵":
                st = valuation_stop(VI)
                add("价格", "现价（IB 实时）", S, st["stop_px"], f"≤ {num(st['stop_px'], 2)}", st["stop_lens"],
                    "", "", st["stop_verdict"], "原规则下停止卖新的", f"在规格停止价处 {st.get('changes', '')}")
            else:
                up = start_price_up(VI)
                add("价格", "现价（IB 实时）", S, up, f"≥ {num(up, 2)}" if np.isfinite(up) else "2 倍现价以内不会变为偏贵", "",
                    "", "", "偏贵" if np.isfinite(up) else "", "原规则下重跑全部阶段后选约" if np.isfinite(up) else "",
                    "价格以外的输入不变时综合变为偏贵的最低价")
            # V4 平均目标价
            pt = VI["pt"]
            if not (np.isfinite(pt) and pt > 0):
                add("目标价", "平均目标价", pt, np.nan, "无目标价", "V4", L0[3], L0[3], c0, "", "V4 记无")
            else:
                cheap = V.P["v4_cheap"]
                cand = []
                if L0[3] == V.EXP:
                    cand += [(S, f"≥ {num(S, 2)}（现价）", S * (1 + 1e-12)), (S / cheap, f"> {num(S / cheap, 2)}（现价 ÷ {cheap:g}）", S / cheap * (1 + 1e-9))]
                elif L0[3] == V.NEU:
                    cand += [(S, f"< {num(S, 2)}（现价）", S * (1 - 1e-9)), (S / cheap, f"> {num(S / cheap, 2)}（现价 ÷ {cheap:g}）", S / cheap * (1 + 1e-9))]
                else:
                    cand += [(S / cheap, f"≤ {num(S / cheap, 2)}（现价 ÷ {cheap:g}）", S / cheap * (1 - 1e-9)), (S, f"< {num(S, 2)}（现价）", S * (1 - 1e-9))]
                for thr, cross, probe in cand:
                    L1, c1 = lenses_at(VI, S, {"pt": probe})
                    add("目标价", "平均目标价", pt, thr, cross, "V4", L0[3], L1[3], c1,
                        "原规则下须重跑估值与本计划" if (c1 == "偏贵") != (c0 == "偏贵") else "原规则下不必重跑", "")
            # V3 一致预期增速
            gs, how = V.solve_gstar(VI["ev0"], VI["rev0"], VI["m"], VI["w"], VI["gT"], VI["n"])
            gc = VI["gc"]
            if L0[2] == V.NA:
                add("一致预期增速（V3）", "g_cons（TTM 到 FY1 年复合）", gc, np.nan, "V3 无解", "V3", L0[2], L0[2], c0)
            elif gs >= V.P["v3_g_abs"]:
                add("一致预期增速（V3）", "g_cons（TTM 到 FY1 年复合）", gc, np.nan,
                    f"任何值（g* {pct(gs, 1)} ≥ {pct(V.P['v3_g_abs'], 0)}，V3 不随一致预期变）", "V3", L0[2], L0[2], c0, "不必重跑",
                    f"g* = {pct(gs, 2)}")
            else:
                thr = gs / V.P["v3_g_mult"]
                if L0[2] == V.EXP:
                    probe, cross = thr * (1 + 1e-6), f"> {pct(thr, 2)}（g* ÷ {V.P['v3_g_mult']:g}）"
                else:
                    probe, cross = thr * (1 - 1e-6), f"≤ {pct(thr, 2)}（g* ÷ {V.P['v3_g_mult']:g}）"
                L1, c1 = lenses_at(VI, S, {"gc": probe})
                add("一致预期增速（V3）", "g_cons（TTM 到 FY1 年复合）", gc, thr, cross, "V3", L0[2], L1[2], c1,
                    "原规则下须重跑估值与本计划" if (c1 == "偏贵") != (c0 == "偏贵") else "原规则下不必重跑", f"g* = {pct(gs, 2)}")
            # V2 一致预期 NTM 营收增速（NTM 营收 = TTM × (1 + 增速)；回归系数不重估）
            g0 = float(I["snap"].loc[t, "ntm_rev_growth"])
            b = v2_growth_coef(I, t)
            res0 = VI["res0"]
            if np.isfinite(g0) and np.isfinite(res0):
                for thr_r in (V.P["v2_hi"], V.P["v2_lo"]):
                    g_thr = math.exp(math.log1p(g0) + (res0 - thr_r) / (1 + b)) - 1
                    if L0[1] == V.EXP and thr_r == V.P["v2_hi"]:
                        cross, d = f"> {pct(g_thr, 1)}", -(res0 - thr_r) - 1e-9
                    elif L0[1] == V.NEU and thr_r == V.P["v2_hi"]:
                        cross, d = f"≤ {pct(g_thr, 1)}", (thr_r - res0) + 1e-9
                    elif L0[1] == V.NEU and thr_r == V.P["v2_lo"]:
                        cross, d = f"≥ {pct(g_thr, 1)}", (thr_r - res0) - 1e-9
                    elif L0[1] == V.CHP and thr_r == V.P["v2_lo"]:
                        cross, d = f"< {pct(g_thr, 1)}", (thr_r - res0) + 1e-9
                    else:
                        continue
                    L1, c1 = lenses_at(VI, S, {"dres": d})
                    add("一致预期 NTM 增速（V2）", "NTM 营收 ÷ TTM 营收 − 1", g0, g_thr, cross, "V2", L0[1], L1[1], c1,
                        "原规则下须重跑估值与本计划" if (c1 == "偏贵") != (c0 == "偏贵") else "原规则下不必重跑",
                        f"残差 {num(res0, 3)}，增速系数 {num(b, 4)}；EV、利润率与回归系数不变")
            # V5 200 日均线（复权价口径）
            if L0[4] == V.NA:
                add("200 日均线（V5）", "200 日均线（复权价）", VI["sma"], np.nan, "V5 无", "V5", L0[4], L0[4], c0)
            else:
                thr = VI["pxa"] / V.P["v5_mult"]
                ret_ok = VI["pxa"] / VI["p252"] - 1 >= V.P["v5_ret"]
                if L0[4] == "成立":
                    probe, cross = thr * (1 + 1e-9), f"> {num(thr, 2)}（复权现价 ÷ {V.P['v5_mult']:g}）"
                else:
                    probe, cross = thr * (1 - 1e-9), f"≤ {num(thr, 2)}（复权现价 ÷ {V.P['v5_mult']:g}）"
                L1, c1 = lenses_at(VI, S, {"sma": probe})
                note = "" if ret_ok else f"252 日涨幅 {pct(VI['pxa'] / VI['p252'] - 1, 0)} 不到 {pct(V.P['v5_ret'], 0)}，均线单独翻不动 V5"
                add("200 日均线（V5）", "200 日均线（复权价）", VI["sma"], thr, cross, "V5", L0[4], L1[4], c1,
                    "原规则下须重跑估值与本计划" if (c1 == "偏贵") != (c0 == "偏贵") else "原规则下不必重跑",
                    note or "现价不变时；均线每天随新收盘变化，原规则的滚动停止价见 v5_rolling_stop.csv（参考）")
        for x in rows[n0:]:                       # 规格综合的行：只作参考
            x["spec_sell_effect"], x["sell_effect"], x["rerun_required"] = x["sell_effect"], None, False
            x["action"] = SPEC_REF + ("；" + x["action"] if x["action"] else "")
            if x["kind"] in REPRICE_FLAG and t in sell:
                fl = REPRICE_FLAG[x["kind"]][0]
                x["action"] += (f"；同一个 `{fl} {t}=新值` 也进入用户口径的分析师家族（见本名 governs 行）" if fl == "--pt"
                                else f"；`--reprice … {fl} {t}=新值` 只改参考结果")
        # 申报（用户口径：改变合理中点的其余三类家族）
        VI = band_inputs(I, t)
        items = FILING_ITEMS_FOREIGN if t in FD.FOREIGN else FILING_ITEMS
        for it, req, why in items:
            add("申报", it, np.nan, np.nan, "公布", "", "", "", "", ("依次重跑 " + upstream_text(VI)) if req else "不必重跑",
                why + ("；同业相对、DCF、本股历史倍数三类家族随之改变，须重跑 user_band.py 及其上游" if req else ""), basis=BASIS_BAND)
            rows[-1]["rerun_required"] = req
            rows[-1]["sell_effect"] = None
    return pd.DataFrame(rows)


def band_pt_threshold(VI: dict) -> dict:
    """用户口径下平均目标价（--pt，报价）在 10-02 收盘价下翻转"偏贵"与否的门槛（目标价中位数不变）。中点随平均目标价单调不减。
    现价偏贵：找使结论不再偏贵的最低平均目标价（cross ≥）；不是偏贵：找使结论变为偏贵的最高平均目标价（cross ≤）。
    返回 thr（没有翻转点记 NaN）、方向、平均目标价趋于 0 与趋于无穷时的合理中点。"""
    S = VI["S"]
    lo_m, hi_m = band_mid(VI, {"pt": 0.0}), band_mid(VI, {"pt": 1e12})
    over = rc_band(S / band_mid(VI) - 1) == "偏贵"
    is_over = lambda m: rc_band(S / band_mid(VI, {"pt": m}) - 1) == "偏贵"  # noqa: E731
    out = {"thr": float("nan"), "dir": "≥" if over else "≤", "lo_m": lo_m, "hi_m": hi_m, "over": over}
    if over and is_over(1e12) or (not over and not is_over(0.0)):
        return out
    a, b = 0.0, 1e7
    for _ in range(200):
        m = (a + b) / 2
        if is_over(m):
            a = m
        else:
            b = m
    out["thr"] = b if over else a
    return out


def band_trigger_rows(I: dict, t: str, sell: list[str], add, rows: list) -> None:
    """用户 ±10% 口径的翻转点（governs）：现价与平均目标价。其余家族的输入只随申报变（见申报行）。"""
    VI = band_inputs(I, t)
    S, mid = VI["S"], VI["fair_mid"]
    adr = band_px_basis(VI)["adr"]
    pxl = band_px_basis(VI)["label"]
    fam = f"合理中点 {num(mid, 2)}（{band_fams_text(VI)}）"
    if t in sell:
        st = I["stops"][t]
        add("价格", pxl, S, st["stop_px"], f"≤ {num(st['stop_px'], 2)}", BAND_LENS, "偏贵", st["stop_verdict"], st["stop_verdict"],
            "停止卖新的，不必重跑", f"{fam} × {1 + RC_BAND:.1f} 以下的最高一分{band_quote_note(VI, st['stop_px'], '≤')}", basis=BASIS_BAND)
        rows[-1]["rerun_required"] = False
    elif rc_band(S / mid - 1) == "偏贵":
        st = band_stop(VI, None, S)
        add("价格", pxl, S, st["stop_px"], f"≤ {num(st['stop_px'], 2)}", BAND_LENS, "偏贵", st["stop_verdict"], st["stop_verdict"],
            "13F 无持股，不能卖备兑 call", f"{fam}；持股确认后（闸门 G4）须重跑本计划{band_quote_note(VI, st['stop_px'], '≤')}", basis=BASIS_BAND)
        rows[-1]["rerun_required"] = False
    else:
        up = band_px_basis(VI)["flip"]
        add("价格", pxl, S, up, f"≥ {num(up, 2)}", BAND_LENS, rc_band(S / mid - 1), "偏贵", "偏贵",
            "重跑全部阶段后按本计划规则选约", f"{fam} × {1 + RC_BAND:.1f} 起偏贵{band_quote_note(VI, up, '≥')}", basis=BASIS_BAND)
    flag = "--pt"
    if not np.isfinite(VI["pt"]):
        add("目标价", "平均目标价", np.nan, np.nan, "无目标价", BAND_LENS, "", "", "", "", "分析师家族不可得", basis=BASIS_BAND)
        rows[-1]["rerun_required"] = False
        return
    z = band_pt_threshold(VI)
    now = rc_band(S / mid - 1)
    flo, fhi = band_pt_fixed_range(VI)
    note = (f"分析师家族 = 平均目标价与目标价中位数 {num(VI['pt_median'], 2)} 的中位数" + ("（折到本地股口径）" if adr else "")
            + ("；四类取中位数，" + (f"{fixed_txt(flo, fhi)}（分析师家族不论多少都不在中间两位）" if abs(z["hi_m"] - z["lo_m"]) <= 1e-9 * z["hi_m"] else
                                    f"平均目标价变化只能把合理中点移到 {num(z['lo_m'], 2)} 到 {num(z['hi_m'], 2)} 之间，{fixed_txt(flo, fhi)}"))
            + f"；门槛按 {ASOF_S} 收盘价算")
    if t in sell:
        act = f"不必重跑：平均目标价有变时（不论是否过门槛），用 `--reprice … --asof 当日 {flag} {t}=新值` 重算合理中点与当天停止价"
    else:
        act = "重跑全部阶段后按本计划规则选约" if np.isfinite(z["thr"]) else ""
    if not np.isfinite(z["thr"]):
        m_ = z["hi_m"] if z["over"] else z["lo_m"]
        add("目标价", "平均目标价", VI["pt"], np.nan,
            f"任何值（合理中点{'最高' if z['over'] else '最低'} {num(m_, 2)}，现价 ÷ 它 − 1 = {pct(S / m_ - 1, 1, True)}，仍{'偏贵' if z['over'] else '不是偏贵'}）",
            BAND_LENS, now, now, now, act, note, basis=BASIS_BAND)
    else:
        probe = z["thr"] * (1 + 1e-9) if z["over"] else z["thr"] * (1 - 1e-9)
        after = rc_band(S / band_mid(VI, {"pt": probe}) - 1)
        add("目标价", "平均目标价", VI["pt"], z["thr"], f"{z['dir']} {num(z['thr'], 2)}", BAND_LENS, now, after, after, act, note, basis=BASIS_BAND)
    if t in sell:
        rows[-1]["rerun_required"] = False


def stop_moves(I: dict, sell: list[str], roll: pd.DataFrame) -> dict:
    """卖出名字的停止价是否随每天变的输入移动。用户 ±10% 口径的停止价只随分析师目标价（下单日有变时用 --pt 重算）与申报变，
    没有每天变的输入（规格综合的 V5 均线不再决定停止价，roll 只作参考），所以一律为否。"""
    return {t: (not is_band(vbasis(I, t))) for t in sell}


def exempt_flags(recs: pd.DataFrame, I: dict, sell: list[str], roll: pd.DataFrame) -> pd.DataFrame:
    """reprice_exempt（免跑 --reprice）= price_exempt（扩展价格表全格底价不高于估计 bid，且 10-02 与顺延截止日的 IV 下降容忍度
    都 ≥ IV_TOL_BUF）且该名字的停止价不随每天变的输入移动（stop_moves 为否；用户口径下恒为否）。免跑只在价格表范围内成立：
    实时现价低于表的下端（max(停止价, 0.80 × 现价)）或分析师目标价有变时仍用 --reprice。对照情景的腿不在 --reprice 的范围内，
    stop_moves 记空、reprice_exempt 同 price_exempt。"""
    recs = recs.copy()
    mv = stop_moves(I, sell, roll)
    rec = recs.status == "推荐"
    main = rec & (recs.scenario == SCEN_MAIN)
    recs["stop_moves"] = pd.Series(pd.NA, index=recs.index, dtype="object")
    recs.loc[main, "stop_moves"] = recs.loc[main, "ticker"].map(mv).astype(bool)
    recs["reprice_exempt"] = pd.Series(pd.NA, index=recs.index, dtype="object")
    recs.loc[rec, "reprice_exempt"] = [bool(pe) and not (bool(sm) if sm is not pd.NA else False)
                                       for pe, sm in zip(recs.loc[rec, "price_exempt"], recs.loc[rec, "stop_moves"])]
    return recs


PT_SHIFTS = (-0.20, 0.20)        # reprice_examples.csv：平均目标价下调、上调 20%


def reprice_examples(I: dict, sell: list[str]) -> pd.DataFrame:
    """--pt 的算例（用户 ±10% 口径）：每个卖出名字（含推迟开仓的），第一个下单日、现价 = 10-02 收盘，平均目标价下调与上调 20%
    （目标价中位数不变）时的分析师家族、合理中点、停止价与可不可以卖，对照不加 --pt。另记 rerun_triggers.csv 的翻转门槛。"""
    rows = []
    d = sessions_after(ASOF, 1)[0]
    for t in sell:
        VI = band_inputs(I, t)
        S, pt0 = VI["S"], VI["pt"]
        if not np.isfinite(pt0):
            continue
        z = band_pt_threshold(VI)
        flo, fhi = band_pt_fixed_range(VI)
        r0 = day_stop(VI, {}, S)
        for k in PT_SHIFTS:
            pt1 = round(pt0 * (1 + k), 2)
            r1 = day_stop(VI, {"pt": pt1}, S)
            rows.append({"ticker": t, "asof": dstr(d), "S": S, "spot": S, "pt_plan": pt0, "ptmed_plan": VI["pt_median"], "pt_shift": k, "pt_new": pt1,
                         "pt_threshold": z["thr"], "pt_threshold_dir": z["dir"], "pt_mid_fixed_lo": flo, "pt_mid_fixed_hi": fhi,
                         "analyst_fam_without": band_fams(VI)["analyst"], "fair_mid_without": r0["fair_mid"], "stop_without": r0["stop_px"],
                         "verdict_without": r0["verdict"], "sell_without": r0["sell"],
                         "analyst_fam_with": band_fams(VI, {"pt": pt1})["analyst"], "fair_mid_with": r1["fair_mid"], "stop_with": r1["stop_px"],
                         "verdict_with": r1["verdict"], "sell_with": r1["sell"],
                         "deferred": t in I.get("defer", {}),
                         "note": (f"合理中点不变（{fixed_txt(flo, fhi)}）"
                                  if abs(r1["fair_mid"] - r0["fair_mid"]) < 1e-9
                                  else f"合理中点 {num(r0['fair_mid'], 2)} → {num(r1['fair_mid'], 2)}，停止价 {num(r0['stop_px'], 2)} → {num(r1['stop_px'], 2)}")
                         + ("；照卖" if r1["sell"] else "；停止卖新的")})
    return pd.DataFrame(rows, columns=["ticker", "asof", "S", "spot", "pt_plan", "ptmed_plan", "pt_shift", "pt_new", "pt_threshold", "pt_threshold_dir",
                                       "pt_mid_fixed_lo", "pt_mid_fixed_hi",
                                       "analyst_fam_without", "fair_mid_without", "stop_without", "verdict_without", "sell_without",
                                       "analyst_fam_with", "fair_mid_with", "stop_with", "verdict_with", "sell_with", "deferred", "note"])


_ADJ: dict = {}


def v5_window(t: str, d) -> dict:
    """d 日的 V5 价格输入（复权口径）：200 日均线与 252 个交易日前的价。d = 10-02 时用到 10-02 收盘（同估值）；d 晚于 10-02 时
    用 d 之前（不含 d）的实际收盘，d 当天及缺收盘的交易日按最后一个已知收盘填（现价不变的投影）。"""
    d = pd.Timestamp(d)
    if t not in _ADJ:
        _ADJ[t] = SD.load_prices("adj_close", [t])[t].dropna()
    a = _ADJ[t]
    known = a[a.index <= ASOF] if d <= ASOF else a[a.index < d]
    last = known.index[-1]
    n_fill = int(((SD.sessions() > last) & (SD.sessions() <= d)).sum())
    ext = np.concatenate([known.values.astype(float), np.full(n_fill, float(known.iloc[-1]))])
    return {"sma": float(ext[-V.P["v5_sma"]:].mean()), "p252": float(ext[-1 - V.P["v5_ret_sessions"]]),
            "last_close_date": last, "n_projected": n_fill}


def spec_stop(I: dict, t: str) -> dict | None:
    """参考：规格综合（V1–V5 逐价重算）的停止价；报价口径与估值口径不同的名字（TSM）不适用，记 None。"""
    if abs(float(I["comp"].loc[t, "quote_over_val"]) - 1) > 1e-12:
        return None
    return valuation_stop(val_inputs(I, t))


def spec_off_date(I: dict, t: str) -> dict:
    """参考：10-02 收盘价不变时，规格综合从哪个交易日起不再判偏贵（只有 V5 的 200 日均线与 252 日前价随日期变，按 v5_window 投影），
    向后找 SPEC_OFF_SESS 个交易日。10-02 已不是偏贵记 10-02；找不到记空。"""
    if abs(float(I["comp"].loc[t, "quote_over_val"]) - 1) > 1e-12:
        return {"date": "", "verdict": "", "note": "规格五项不适用（报价口径与估值口径不同）"}
    VI = val_inputs(I, t)
    S = VI["S"]
    c0 = lenses_at(VI, S)[1]
    if c0 != "偏贵":
        return {"date": dstr(ASOF), "verdict": c0, "note": f"{ASOF_S} 收盘价下规格综合已是{c0}（参考，不决定停卖）"}
    days = sessions_after(ASOF, SPEC_OFF_SESS)
    for d in days:
        w5 = v5_window(t, d)
        c = lenses_at(VI, S, {"sma": w5["sma"], "p252": w5["p252"]})[1]
        if c != "偏贵":
            return {"date": dstr(d), "verdict": c,
                    "note": f"现价 {num(S, 2)} 不变时，{dstr(d)} 起规格综合为{c}（200 日均线与 252 日前价随日期变；参考，不决定停卖）"}
    return {"date": "", "verdict": "偏贵",
            "note": f"现价 {num(S, 2)} 不变时，到 {dstr(days[-1])}（{SPEC_OFF_SESS} 个交易日）规格综合仍是偏贵（参考，不决定停卖）"}


def spec_stop_brief(I: dict, t: str) -> str:
    sp, so = I["spec_stops"].get(t), I["spec_off"][t]
    if sp is None:
        return f"{t} 不适用"
    if sp.get("verdict_S") != "偏贵":
        return f"{t} 无（{ASOF_S} 收盘价下规格综合已是{sp.get('verdict_S')}）"
    return (f"{t} {num(sp['stop_px'], 2)}（{pct(sp['stop_vs_S'], 1, True)}，由 {sp['stop_lens']} 决定；"
            + (f"现价不变时 {so['date']} 起规格综合不再偏贵" if so["date"] else f"现价不变时 {SPEC_OFF_SESS} 个交易日内仍偏贵") + "）")


ROLL_COLS = ["ticker", "date", "sessions_ahead", "assumed_px", "sma200_adj", "stop_rule_1p4_sma", "ret_cond_px", "verdict_at_px", "stop_px",
             "stop_lens", "stop_vs_S", "governs_stop", "band_stop_px", "note"]


def v5_rolling(I: dict, sell: list[str]) -> pd.DataFrame:
    """V5 决定停止价的名字：未来 5 个交易日现价（复权价）不变时，每天把新收盘计入 200 日均线与 252 日前价，重算五项逐价停止价。
    规则：停止价 = 1.4 × 200 日均线（折成报价）每个交易日重算；同时列出 252 日涨幅条件对应的价格（2 × 252 日前价）与五项重算的停止价。
    用户 2026-10-04 决定后只作参考：名字按规格综合停止价的决定项（I["spec_stops"]）选，governs_stop 恒为否，band_stop_px 为实际停止价。"""
    rows = []
    days = sessions_after(ASOF, N_DAYS)
    for t in sell:
        st = I["spec_stops"].get(t)
        if st is None or st.get("stop_lens") != "V5":
            continue
        band = I["stops"][t]["stop_px"]
        ref = (f"参考：不再决定停止价（用户 2026-10-04 决定停卖一律按 ±{pct(RC_BAND, 0)} 口径，{t} 的停止价是 {num(band, 2)}，"
               "见 management.csv）；此行是原规格综合的 1.4 × 200 日均线滚动规则")
        VI = val_inputs(I, t)
        conv = VI["p0"] / VI["pxa"]
        for k, d in enumerate([ASOF] + days):
            w5 = v5_window(t, d)
            sma, p252 = w5["sma"], w5["p252"]
            ov = {"sma": sma, "p252": p252}
            s5 = day_stop(VI, ov, VI["S"])
            rows.append({"ticker": t, "date": dstr(d), "sessions_ahead": k, "assumed_px": VI["S"], "sma200_adj": sma,
                         "stop_rule_1p4_sma": V.P["v5_mult"] * sma * conv, "ret_cond_px": (1 + V.P["v5_ret"]) * p252 * conv,
                         "verdict_at_px": s5["verdict"], "stop_px": s5["stop_px"], "stop_lens": s5["stop_lens"],
                         "stop_vs_S": s5["stop_px"] / VI["S"] - 1, "governs_stop": False, "band_stop_px": band,
                         "note": ref + ("" if s5["sell"] else f"；现价不变时当天规格综合已是{s5['verdict']}，原规则下会停止，现规则不停")})
    return pd.DataFrame(rows, columns=ROLL_COLS)


# ================================================================== 压力与闸门（规模信息）
_XI = {}


def xi_sample(h: int):
    if h not in _XI:
        p = pd.read_parquet(XI_POOL, columns=["h", "xi", "w"])
        p = p[p.h == int(h)]
        _XI[h] = core.XiSample(p.xi.values, p.w.values)
    return _XI[h]


def r_own(t: str, N: int) -> tuple[float, int]:
    """本股 2018 年起（到 10-02）最大 N 日对数涨幅（拆股调整收盘，含财报日）与样本交易日数。"""
    c = SD.load_prices("close", [t])[t].dropna()
    c = c[(c.index >= R_OWN_START) & (c.index <= ASOF)]
    return core.max_n_day_log_gain(c.values, int(N)), int(len(c))


def stress(I: dict, recs: pd.DataFrame, r: float) -> pd.DataFrame:
    """STRATEGY_CC14 §2.9、§4.6、§7.1 的单名压力：R_stress = max(R_own, R_pool)；每腿损失 = [(S·e^R − K)^+ − p·e^{rT} + f] × 100 × 张数，
    p 取挂单最低价（按本计划成交的最差价）。名字预算 = D11 × 13F 总市值 × 该名字持仓市值 ÷ A、B 层持仓市值合计（层按 positions.csv 的
    tier_prelim，18 只）；另给按 cc14 十四只的 A、B 层合计的对照。只作规模信息。"""
    pos = I["pos"]
    mv_ab = float(pos.loc[pos.tier_prelim.isin(["A", "B"]), "value_asof_usd"].sum())
    p14 = pos.loc[[x for x in common.TICKERS14 if x in pos.index]]
    mv_ab14 = float(p14.loc[p14.tier_prelim.isin(["A", "B"]), "value_asof_usd"].sum())
    m = recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)]
    rows = []
    for t, g in m.groupby("ticker", sort=False):
        s = I["surf"][t].set_index("contract")
        mv = float(pos.loc[t, "value_asof_usd"])
        layer = str(pos.loc[t, "tier_prelim"])
        bud = float(core.name_budget(D11_BP, mv, mv_ab))
        bud14 = float(core.name_budget(D11_BP, mv, mv_ab14))
        tot = {"下限": 0.0, "上限": 0.0}
        for _, x in g.sort_values("order_rank").iterrows():
            r_ = s.loc[x.contract]
            r_ = r_.copy()
            r_["contract"] = x.contract
            N, n_ex = int(r_.N_sessions), int(r_.n_ex)
            h = int(core.nearest_h(N - n_ex))
            prB, T = build_pricer(t, r_, r, xi=xi_sample(h))
            R_pool = float(prB.log_return_quantile(core.STRESS_Q, mu=0.0)[0])
            Ro, nd = r_own(t, N)
            R = core.r_stress(Ro, R_pool)
            src = "R_own" if (np.isfinite(Ro) and Ro >= R_pool) else "R_pool"
            p = float(x.limit_lowest)
            per = float(core.stress_loss(float(x.S), float(x.strike), p, T, r, R, 1))
            for lev, n in (("下限", int(x.contracts_20)), ("上限", int(x.contracts_30))):
                loss = per * n
                tot[lev] += loss
                rows.append({"ticker": t, "level": lev, "contract": x.contract, "order_rank": int(x.order_rank), "n_contracts": n,
                             "S": float(x.S), "K": float(x.strike), "T": T, "N": N, "n_ex": n_ex, "h_xi": h, "sigma_P": float(r_.sigma_P),
                             "p_used": p, "R_own": Ro, "R_pool": R_pool, "R_stress": R, "R_source": src,
                             "hist_days": nd, "hist_short": nd < R_OWN_MIN_DAYS,
                             "S_stress": float(x.S) * math.exp(R), "loss_per_contract": per, "loss_usd": loss,
                             "loss_bp": float(core.usd_to_bp(loss)), "layer": layer, "mv_name": mv, "mv_ab_total": mv_ab,
                             "d11_bp": D11_BP, "name_budget_usd": bud, "share_of_budget": loss / bud,
                             "name_budget_usd_14": bud14, "share_of_budget_14": loss / bud14, "d11_required_bp": np.nan})
        for lev in ("下限", "上限"):
            loss = tot[lev]
            n = int(g.contracts_20.sum() if lev == "下限" else g.contracts_30.sum())
            rows.append({"ticker": t, "level": lev, "contract": "名字合计", "order_rank": 0, "n_contracts": n, "S": float(g.S.iloc[0]),
                         "loss_usd": loss, "loss_bp": float(core.usd_to_bp(loss)), "layer": layer, "mv_name": mv, "mv_ab_total": mv_ab,
                         "d11_bp": D11_BP, "name_budget_usd": bud, "share_of_budget": loss / bud,
                         "name_budget_usd_14": bud14, "share_of_budget_14": loss / bud14,
                         "d11_required_bp": float(core.d11_required(loss, mv, mv_ab)),
                         "cover": n * 100 / float(pos.loc[t, "shares_13f"])})
    return pd.DataFrame(rows)


def gate_fill(gf: pd.DataFrame, t: str, g: str, shares: int) -> tuple[pd.DataFrame, str]:
    """cc14 闸门表之外的卖出名字（TSM 等）：G1、G5 待确认（确认人与 G5 证据同十四只），G1 证据按 13F 股数写；G2–G4 不适用（证据同十四只）。"""
    ref = gf[gf.gate == g].iloc[[0]].copy()
    ref["ticker"] = t
    ref["date_checked"] = str(ASOF.date())
    if g == "G1":
        ref["evidence"] = f"13F（2026-06-30）{t} {shares:,} 股；13F 是管理人层面申报，不是执行账户实时持仓（cc14 闸门表只有十四只，本行按 G1 的规则补）"
        return ref, "pending"
    if g == "G5":
        return ref, "pending"
    return ref.assign(blocks_execution=False), "not_applicable"


def gates(I: dict, sell: list[str], recs: pd.DataFrame) -> pd.DataFrame:
    """执行前闸门 G1–G5（STRATEGY_CC14 §4.2）逐名状态：research/cc14/screen/gates.csv 的状态，research/cc14/facts/gates.csv 的
    内容、证据与确认人。cc14 闸门表只有十四只，另四只记"无记录"。"""
    gw = pd.read_csv(GATES_SCREEN).set_index("ticker")
    gf = pd.read_csv(GATES_FACTS)
    desc = gf.drop_duplicates("gate").set_index("gate").gate_desc
    m = recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)]
    rows = []
    for t in TICKERS:
        for gname in ("G1", "G2", "G3", "G4", "G5"):
            f = gf[(gf.ticker == t) & (gf.gate == gname)]
            st = str(gw.loc[t, gname]) if t in gw.index else "无记录"
            q = m[m.ticker == t]
            if t not in gw.index and t in sell:      # cc14 闸门表只有十四只：卖出名字按同一规则补（G1、G5 对所有名字适用，G2–G4 只针对各自的名字）
                f, st = gate_fill(gf, t, gname, int(I["pos"].loc[t, "shares_13f"]))
            rows.append({"ticker": t, "in_sell_list": t in sell, "gate": gname, "gate_desc": desc.get(gname, ""),
                         "status": st, "status_zh": GATE_ZH.get(st, st),
                         "blocks_execution": bool(f.blocks_execution.iloc[0]) if len(f) else None,
                         "confirm_by": f.confirm_by.iloc[0] if len(f) else "", "evidence": f.evidence.iloc[0] if len(f) else "",
                         "date_checked": f.date_checked.iloc[0] if len(f) else "",
                         "need_shares_lo": int(q.contracts_20.sum()) * 100 if (gname == "G1" and len(q)) else np.nan,
                         "need_shares_hi": int(q.contracts_30.sum()) * 100 if (gname == "G1" and len(q)) else np.nan,
                         "source": f"{rel(GATES_SCREEN)}；{rel(GATES_FACTS)}" if t in gw.index else
                         ("cc14 闸门表只有十四只；按同一规则补（plan.gate_fill）" if t in sell else "cc14 闸门表只有十四只")})
    return pd.DataFrame(rows)


# ================================================================== 估值复核的名字与规则改动（recheck_names.csv、recheck_rules.csv）
def monthly_expiry(e) -> bool:
    """标准月度到期：当月第三个星期五（15–21 日的星期五）；该星期五休市时为其前一天（星期四）。"""
    e = pd.Timestamp(e)
    if e.weekday() == 4:
        return 15 <= e.day <= 21
    if e.weekday() == 3 and 14 <= e.day <= 20:
        f = e + pd.Timedelta(days=1)
        ss = SD.sessions()
        return bool(ss.min() <= f <= ss.max() and f not in set(ss))
    return False


def _exp_txt(es, d0) -> str:
    return "、".join(f"{dstr(e)}（DTE {(pd.Timestamp(e) - pd.Timestamp(d0)).days}，{'标准月度' if monthly_expiry(e) else '周度'}）" for e in es) or "无"


def recheck_names(I: dict, sell: list[str], recs: pd.DataFrame) -> pd.DataFrame:
    """估值复核的名字（recheck.csv）：复核结论与合理价、是否卖出及来源、张数与停止价、财报与除息、已排定活动与不开新仓的截止日，
    以及 10-02 链上的到期列表（月度、周度）、窗口内的到期与 OI、已排定活动之后第一个可开仓日的窗口到期。"""
    rows = []
    m = recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)]
    ss = SD.sessions()
    for t in [x for x in TICKERS if x in I["rc"].index]:
        r, c, ne, pos = I["rc"].loc[t], I["comp"].loc[t], I["ne"].loc[t], I["pos"].loc[t]
        ch = pd.read_parquet(CHAIN_DIR / f"{t}.parquet")
        ch = ch[ch.option_type.astype(str).str.upper().str.startswith("C")]
        exps = sorted(pd.to_datetime(ch.expiry.astype(str)).unique())
        win = [e for e in exps if WIN_LO <= (e - ASOF).days <= WIN_HI]
        ex_ = pd.to_datetime(ch.expiry.astype(str))
        otm = ch.strike.astype(float) >= float(r.price) - 1e-9          # K ≥ S（备兑 call 只卖虚值，同 liquidity.csv 的口径）
        oi_w = float(ch[ex_.isin(win) & otm].open_interest.fillna(0).sum())
        oi_wm = float(ch[ex_.isin([e for e in win if monthly_expiry(e)]) & otm].open_interest.fillna(0).sum())
        ed = pd.Timestamp(ne.next_date) if pd.notna(ne.next_date) else None
        evs = I["evc"][(I["evc"].ticker == t) & (I["evc"].date > ASOF) & I["evc"].type.isin(SHOW_EVENT_TYPES)].sort_values("date")
        blk = I["evc"][(I["evc"].ticker == t) & (I["evc"].date > ASOF) & I["evc"].type.isin(BLOCK_EVENT_TYPES)].sort_values("date")
        bd = blk.date.iloc[0] if len(blk) else None
        fo = ss[ss > bd][0] if bd is not None else None
        win_fo = [e for e in exps if fo is not None and WIN_LO <= (e - fo).days <= WIN_HI]
        dv = I["div"][(I["div"].ticker == t) & (I["div"].ex_date > ASOF)].sort_values("ex_date")
        q = m[m.ticker == t].sort_values("order_rank")
        cc = cover_counts(int(pos.shares_13f))
        st = I["stops"].get(t) if t in sell else None
        rows.append({
            "ticker": t, "verdict_spec": c.verdict, "spec_lenses": f"V1 {c.V1}、V2 {c.V2}、V3 {c.V3}、V4 {c.V4}、V5 {c.V5}",
            "verdict_rc": r.verdict, "price": float(r.price), "fair_low": float(r.fair_low), "fair_mid": float(r.fair_mid), "fair_high": float(r.fair_high),
            "over_pct": float(r.over_pct), "earlier_verdict_cause": r.earlier_verdict_cause,
            "sold": t in sell, "plan_status": str(recs[(recs.ticker == t) & (recs.scenario == SCEN_MAIN)].status.iloc[0]),
            "verdict_src": SRC_RC if t in I["rc_sell"] else (SRC_BAND if t in I.get("band_only", []) else SRC_MAIN), "shares_13f": int(pos.shares_13f),
            "n20": cc["n_lo"], "n30": cc["n_hi"], "n_legs": int(len(q)), "contracts": "、".join(q.contract),
            "contracts_20": int(q.contracts_20.sum()) if len(q) else 0, "contracts_30": int(q.contracts_30.sum()) if len(q) else 0,
            "gap20": int(q.gap20_name.iloc[0]) if len(q) else np.nan, "gap30": int(q.gap30_name.iloc[0]) if len(q) else np.nan,
            "stop_px": st["stop_px"] if st else np.nan, "stop_vs_S": st["stop_vs_S"] if st else np.nan,
            "stop_basis": (f"你的 ±{pct(RC_BAND, 0)} 口径：合理中点（复核主口径）× {1 + RC_BAND:.1f} 以下的最高一分" if st else ""),
            "next_earnings": dstr(ed), "earnings_status": "已确认" if bool(ne.confirmed) else "估计", "earnings_timing": str(ne.timing),
            "next_exdiv": dstr(dv.ex_date.iloc[0]) if len(dv) else "", "next_exdiv_amount": float(dv.amount.iloc[0]) if len(dv) else np.nan,
            "next_exdiv_status": str(dv.status.iloc[0]) if len(dv) else "",
            "events": "；".join(f"{dstr(x.date)} {EVENT_ZH.get(x.type, x.type)}" for _, x in evs.iterrows()) or "无",
            "block_event": (f"{dstr(bd)} {EVENT_ZH.get(blk.type.iloc[0], blk.type.iloc[0])}" if bd is not None else "无"),
            "block_through": dstr(bd), "first_open": dstr(fo),
            "n_expiries": len(exps), "n_monthly": int(sum(monthly_expiry(e) for e in exps)), "n_weekly": int(sum(not monthly_expiry(e) for e in exps)),
            "chain_expiries": "、".join(dstr(e) for e in exps),
            "window_expiries": _exp_txt(win, ASOF), "n_window": len(win),
            "window_cross": "、".join(f"{dstr(e)} {'跨' if (ed is not None and ASOF < ed <= e) else '不跨'}" for e in win) or "无",
            "oi_window": oi_w, "oi_window_monthly_share": oi_wm / oi_w if oi_w else np.nan,
            "window_after_block": _exp_txt(win_fo, fo) if fo is not None else "",
            "block_within_window": bool(bd is not None and any(bd <= e for e in win)),
        })
    return pd.DataFrame(rows)


def _chg_txt(ch: dict) -> str:
    return "、".join(f"{t}（{a}→{b}）" for t, (a, b) in ch.items()) or "无"


def recheck_rules(I: dict) -> pd.DataFrame:
    """复核建议（与可辩护的对照）的规则改动对 18 只的影响：按方法检讨的变体判定（variants_verdicts.csv）、组合（factorial.csv）
    与用户口径 RC_BAND 下的中点（composite.csv 的 over_mid 对 user_band_mix.csv 的 fam3，判定都按 RC_BAND 从高估幅度重算；
    两个文件自带的 band_label_mid、fam3_band 按 09-28 口径，不用）逐只比较；只列影响，不改任何名字的结论。"""
    var = pd.read_csv(RC_VAR).set_index("ticker")
    cat = pd.read_csv(RC_CAT).set_index("key")
    focus = set(I["rc"].index)
    rows = []

    def add(key, kind, label, defensible, status, ch):
        rows.append({"key": key, "kind": kind, "label": label, "defensible": defensible, "status": status, "n_changed": len(ch),
                     "changes": _chg_txt(ch), "changes_focus": _chg_txt({k: v for k, v in ch.items() if k in focus}),
                     "changes_other": _chg_txt({k: v for k, v in ch.items() if k not in focus}),
                     "n_changed_other": sum(1 for k in ch if k not in focus)})
    for key, status in RC_RULES:
        ch = {t: (var.loc[t, "base"], var.loc[t, key]) for t in TICKERS if var.loc[t, key] != var.loc[t, "base"]}
        add(key, "单项改法", cat.loc[key, "label"], cat.loc[key, "defensible"], status, ch)
    f = pd.read_csv(RC_FACT)
    f["V5"] = f["V5"].astype(str)
    sel = lambda v1, v2: f[(f.V1 == v1) & (f.V2 == v2) & (f.V3 == "clip") & (f.V4 == "mean") & (f.V5 == "1.40")].set_index("ticker").verdict  # noqa: E731
    b = sel("both", "base")
    for v1, v2 in RC_COMBOS:
        z = sel(v1, v2)
        ch = {t: (b[t], z[t]) for t in TICKERS if z[t] != b[t]}
        add(f"v1_{v1}+v2_{v2}", "两项同时改", f"{cat.loc['v1_' + v1, 'label']}，同时{cat.loc['v2_' + v2, 'label']}", "是", "建议", ch)
    mix = pd.read_csv(RC_MIX).set_index("ticker")
    lab = {"偏贵": "高估", "偏便宜": "低估", "合理": "合理"}
    ob = {t: lab[rc_band(float(I["comp"].loc[t, "over_mid"]))] for t in TICKERS}
    fb = {t: lab[rc_band(float(mix.loc[t, "fam3"]))] for t in TICKERS}
    ch = {t: (ob[t], fb[t]) for t in TICKERS if ob[t] != fb[t]}
    bt = f"±{pct(RC_BAND, 0)}"
    add("band_fam3", f"用户 {bt} 口径的中点",
        f"用户 {bt} 口径的合理价中点改用不含 DCF 的三个家族中位数（原为合理价区间中点，即 V2 同业隐含价与 V3 一致预期 DCF 价的中点）",
        "是", "建议", ch)
    out = pd.DataFrame(rows)
    out["n_orig_band_over"] = int(sum(ob[t] == "高估" for t in TICKERS))
    out["n_fam3_band_over"] = int(sum(fb[t] == "高估" for t in TICKERS))
    out["fam3_over_list"] = "、".join(t for t in TICKERS if fb[t] == "高估")
    out["fam3_over_not_sold_spec"] = "、".join(t for t in TICKERS if fb[t] == "高估" and I["comp"].loc[t, "verdict"] != "偏贵")
    return out


# ================================================================== 从可开仓日起推算的腿（recheck_conditional.csv）：复核仍不是偏贵的名字的条件方案，推迟开仓名字的参考腿
def _ncdf(x):
    x = np.asarray(x, float)
    return 0.5 * (1.0 + np.vectorize(math.erf)(x / math.sqrt(2.0)))


def rc_stop_at(mid: float) -> float:
    """复核口径的停止价：现价 ÷ 中点 − 1 低于 RC_BAND 的最高一分（P < (1 + RC_BAND)·中点）。"""
    return math.ceil(round(mid * (1 + RC_BAND) * 100, 6)) / 100 - 0.01


def rc_readings(I: dict, t: str) -> pd.DataFrame:
    """recheck_grid.csv 中相对主口径只改一处的格子（家族组合、市场同口径 DCF 的增长路径、现金流三者之一），
    附每格的停止价；判高估的格子须与 recheck.csv 的 readings_overvalued 逐条相同（标签与幅度）。"""
    g = pd.read_csv(RC_GRID)
    g = g[g.ticker == t].copy()
    m = g[g.is_main.astype(bool)].iloc[0]
    out = []
    for _, x in g.iterrows():
        has_dcf = isinstance(x.mktdcf_path, str) and x.mktdcf_path != "不用"
        d_fam = x.famset != m.famset
        d_path = has_dcf and x.mktdcf_path != m.mktdcf_path
        d_cf = has_dcf and x.mktdcf_cf != m.mktdcf_cf
        if int(d_fam) + int(d_path) + int(d_cf) != 1:
            continue
        lab = (x.famset_label if d_fam else
               (f"市场同口径 DCF 的增长路径改为“{x.mktdcf_path}”" if d_path else f"市场同口径 DCF 的现金流改为“{x.mktdcf_cf}”"))
        out.append({"reading": lab, "famset": x.famset, "fair_mid": float(x.fair_mid), "over": float(x.over), "band": x.band,
                    "stop_px": rc_stop_at(float(x.fair_mid))})
    R = pd.DataFrame(out)
    want = [re.sub(r"（[+−\-]?[\d.]+%）$", "", z) for z in str(I["rc"].loc[t, "readings_overvalued"]).split("；") if z]
    got = list(R[R.band == "高估"].reading)
    if sorted(want) != sorted(got):
        raise ValueError(f"{t}：只改一处的判高估读法与 recheck.csv 不符：{want} 对 {got}")
    return R


def est_next_earnings(t: str, ed) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    """已知下一次财报 ed 之后的一次：取去年同季（与 ed − 364 天最近的已公布日期）之后的一次已公布日期，加 364 天（估计）。"""
    if ed is None:
        return None, None
    e = pd.read_csv(SD.REFRESH / "earnings_dates.csv", parse_dates=["date"])
    e = e[(e.ticker == t) & (e.status == "reported")].sort_values("date").reset_index(drop=True)
    if e.empty:
        return None, None
    ref = pd.Timestamp(ed) - pd.Timedelta(days=364)
    i = int((e.date - ref).abs().idxmin())
    if i + 1 >= len(e):
        return None, None
    base = e.date.iloc[i + 1]
    return base, base + pd.Timedelta(days=364)


def project_window(I: dict, t: str, fo: pd.Timestamp, anchor: float, n20: int, n30: int, r: float) -> dict:
    """规则 12、13 共用：从可开仓日 fo 起按 10-02 推算的候选与分配。10-02 的曲面（surface_<T>.csv）与收盘价不变，剩余期限从 fo 起算；
    IV 取曲面的剔除财报扩散 IV（iv_ex_trd，交易日口径）乘以 fo 到到期的交易日数折成总方差（期间跨已知或估计的财报时再加 σ_E²）；
    远期按 fo 到到期之间的已知除息折算；delta = N(d1)，mid 为 Black-76 价，bid = mid − 10-02 的半个价差（美元）。
    候选过滤（bid、价差占 mid 都用推算值）、分档、选约与张数分配同 candidates、legs_alloc，锚 = anchor。
    返回 w（窗口内的行，空表示没有到期）、c（候选）、A（分配），以及已知下一次财报 ed 与估计的其后一次 e_est（e_base 为其依据）。"""
    ss = SD.sessions()
    S = float(I["comp"].loc[t, "price"])
    ne = I["ne"].loc[t]
    ed = pd.Timestamp(ne.next_date) if pd.notna(ne.next_date) else None
    e_base, e_est = est_next_earnings(t, ed)
    out = {"ed": ed, "e_base": e_base, "e_est": e_est, "w": pd.DataFrame(), "c": pd.DataFrame(), "A": None}
    s = I["surf"][t].copy()
    s["dte_asof"] = s.dte
    s["dte"] = (s.expiry - fo).dt.days
    s = s[(s.dte >= WIN_LO) & (s.dte <= WIN_HI)].copy()
    if s.empty:
        return out
    dv = I["div"][(I["div"].ticker == t)]
    proj = []
    for _, x in s.iterrows():
        e = pd.Timestamp(x.expiry)
        T1 = (e - fo).days / 365.0
        N1 = int(((ss > fo) & (ss <= e)).sum())
        known = ed is not None and fo < ed <= e
        est = (not known) and e_est is not None and fo < e_est <= e
        cross = known or est
        sE2 = float(I["ei"].loc[t, "sigma_E_implied"]) ** 2 if cross else 0.0
        w1 = float(x.iv_ex_trd) ** 2 * N1 / 252.0 + sE2
        sig = math.sqrt(w1 / T1) if w1 > 0 else float("nan")
        d_in = dv[(dv.ex_date > fo) & (dv.ex_date <= e)]
        pv = float(sum(a * math.exp(-r * (d - fo).days / 365.0) for a, d in zip(d_in.amount, d_in.ex_date)))
        F1 = (S - pv) * math.exp(r * T1)
        K = float(x.strike)
        sd = sig * math.sqrt(T1)
        d1 = (math.log(F1 / K) + 0.5 * sd * sd) / sd if sd > 0 else float("nan")
        dlt = float(_ncdf(d1)) if np.isfinite(d1) else float("nan")
        mid1 = math.exp(-r * T1) * (F1 * float(_ncdf(d1)) - K * float(_ncdf(d1 - sd))) if np.isfinite(d1) else float("nan")
        half = 0.5 * (float(x.ask) - float(x.bid))
        proj.append({"T_open": T1, "N_open": N1, "sigma_open": sig, "F_open": F1, "div_pv_open": pv, "delta_open": dlt,
                     "mid_open": mid1, "bid_open": max(0.0, mid1 - half), "cross_open": cross,
                     "cross_open_src": "已知" if known else ("估计" if est else "")})
    s = pd.concat([s.reset_index(drop=True), pd.DataFrame(proj)], axis=1)
    s["delta_asof"] = s.delta
    s["delta"] = s.delta_open
    s["spread_pct_open"] = (s.ask - s.bid) / s.mid_open      # 10-02 的美元价差占推算 mid（过滤与 mid、bid 同一日期口径）
    w = s[s.quote_valid.astype(bool) & s.is_integer_strike.astype(bool) & (s.strike >= S - 1e-9) & np.isfinite(s.delta)].copy()
    w["tier"] = tier_of(w.delta.values)
    c = w[(w.bid_open >= core.MIN_BID - 1e-12) & (w.oi > 0) & (w.spread_pct_open <= SPREAD_MAX_CAND) & np.isfinite(w.rich_vp_mid)
          & ((w.strike + w.bid_open) >= anchor - 1e-9) & (w.tier != "")].copy()
    c["halfspread_vp"] = 0.5 * (c.ask - c.bid) / c.vega_pt
    out.update(w=w, c=c, A=legs_alloc(c, n20, n30))
    return out


def recheck_conditional(I: dict, sell: list[str], r: float) -> pd.DataFrame:
    """recheck_conditional.csv：从可开仓日起按 10-02 推算的腿（推算与选约见 project_window），两类名字：
    (1) 条件方案（规则 12，status = RCC_COND）：复核结论不是偏贵、有持股、本期不卖的复核名字，若你认定偏贵，已排定活动之后第一个交易日起卖什么；
        锚 = 复核合理价区间上沿；停止价按 recheck_grid.csv 只改一处、判高估的读法逐个算（中点 × (1 + RC_BAND) 以下的最高一分），
        stop_main 是主口径下的同一门槛（现价涨过它才按主口径偏贵）。
    (2) 推迟开仓参考（规则 13，status = RCC_DEFER）：卖出名字中 10-02 窗口被已排定活动挡住的（I["defer"]）；可开仓日 = 活动后第一个交易日，
        锚 = 卖出用的合理价上沿（复核后偏贵的名字为复核 fair_high）；stop_main = 该名字的估值停止价（management.csv）；
        只改一处的读法与其停止价（n_readings…stop_lo_vs_S）只对条件方案有意义，推迟开仓的行为空。
    各档没有腿的行 status = RCC_NOLEG。没有行时也按 RCC_COLS 写表头（cards.py 等读它）。"""
    rows = []
    ss = SD.sessions()
    evc = I["evc"]
    defer = I.get("defer", {})
    todo = []
    for t in TICKERS:
        if t in defer:
            todo.append((t, "defer"))
        elif t in I["rc"].index:
            rc = I["rc"].loc[t]
            if not (t in sell or rc.verdict == "偏贵" or int(I["pos"].loc[t, "shares_13f"]) <= 0):
                todo.append((t, "cond"))
    for t, kind in todo:
        rc = I["rc"].loc[t] if t in I["rc"].index else None
        sh = int(I["pos"].loc[t, "shares_13f"])
        S = float(I["comp"].loc[t, "price"])
        if kind == "defer":
            d = defer[t]
            bd, blk_note, fo = d["block_through"], d["block_event"], d["first_open"]
            fv = fair_of(I, t)
            anchor, anchor_src = float(fv["fair_high"]), fv["anchor_src"]
            st = I["stops"][t]
            if abs(float(st["stop_px"]) - float(I["ub"].loc[t, "band_stop_px"])) > 1e-9:
                raise ValueError(f"{t}：估值停止价 {st['stop_px']} 与 user_band.csv 的 band_stop_px {I['ub'].loc[t, 'band_stop_px']} 不一致")
            stops = {"n_readings": np.nan, "n_readings_over": np.nan, "stop_main": float(st["stop_px"]),
                     "stop_main_basis": f"估值停止价（management.csv）：你的 ±{pct(RC_BAND, 0)} 口径，合理中点 {num(st['fair_mid'], 2)} × {1 + RC_BAND:.1f} 以下的最高一分",
                     "stop_lo": np.nan, "stop_lo_reading": "", "stop_hi": np.nan, "stop_hi_reading": "", "stop_hi_vs_S": np.nan, "stop_lo_vs_S": np.nan}
            status, basis = RCC_DEFER, "推迟开仓"
        else:
            blk = evc[(evc.ticker == t) & (evc.date > ASOF) & evc.type.isin(BLOCK_EVENT_TYPES)].sort_values("date")
            bd = blk.date.iloc[0] if len(blk) else None
            blk_note = f"{dstr(bd)} {EVENT_ZH.get(blk.type.iloc[0], blk.type.iloc[0])}" if bd is not None else "无"
            fo = ss[ss > (bd if bd is not None else ASOF)][0]
            anchor, anchor_src = float(rc.fair_high), "复核合理价区间上沿（主口径）"
            R = rc_readings(I, t)
            Ro = R[R.band == "高估"].sort_values("stop_px")
            stops = {"n_readings": len(R), "n_readings_over": len(Ro), "stop_main": rc_stop_at(float(rc.fair_mid)),
                     "stop_main_basis": f"主口径：复核合理价中点 × (1 + {pct(RC_BAND, 0)}) 以下的最高一分（现价涨过它才按主口径偏贵）",
                     "stop_lo": float(Ro.stop_px.min()) if len(Ro) else np.nan, "stop_lo_reading": Ro.reading.iloc[0] if len(Ro) else "",
                     "stop_hi": float(Ro.stop_px.max()) if len(Ro) else np.nan, "stop_hi_reading": Ro.reading.iloc[-1] if len(Ro) else "",
                     "stop_hi_vs_S": float(Ro.stop_px.max()) / S - 1 if len(Ro) else np.nan,
                     "stop_lo_vs_S": float(Ro.stop_px.min()) / S - 1 if len(Ro) else np.nan}
            status, basis = RCC_COND, "条件方案"
        cc = cover_counts(sh)
        n20, n30 = cc["n_lo"], cc["n_hi"]
        P = project_window(I, t, fo, anchor, n20, n30, r)
        ed, e_base, e_est = P["ed"], P["e_base"], P["e_est"]
        head = {"ticker": t, "verdict_rc": rc.verdict if rc is not None else "", "over_pct": float(rc.over_pct) if rc is not None else np.nan,
                "price": S, "shares_13f": sh, "block_event": blk_note, "block_through": dstr(bd) if bd is not None else "无", "first_open": dstr(fo),
                "anchor": anchor, "anchor_src": anchor_src, "basis": basis}
        if P["w"].empty:
            quoted = pd.read_csv(OPT / f"surface_{t}.csv")
            missing = 'quote_current' in quoted and not quoted.quote_current.any()
            rows.append({**head, "status": "等待最新报价" if missing else "无到期",
                         "reason": f"缺 {ASOF.date()} 有效报价；不推算条件合约" if missing
                         else f"{ASOF_S} 曲面上没有可开仓日后 DTE {WIN_LO}–{WIN_HI} 的到期"})
            continue
        w, c, A = P["w"], P["c"], P["A"]
        used = {lg["tier"]: (lg, A["a20"][i], A["a30"][i]) for i, lg in enumerate(A["legs"])}
        a20s, a30s = int(sum(A["a20"])), int(sum(A["a30"]))
        base = {
            **head, "n20_total": n20, "n30_total": n30, "contracts_20_name": a20s, "contracts_30_name": a30s,
            "gap20_name": int(A["gap20"]), "gap30_name": int(A["gap30"]),
            "cover20_name": a20s * 100 / sh, "cover30_name": a30s * 100 / sh, "n_legs": len(A["legs"]),
            "next_earnings": dstr(ed), "next_earnings_after": dstr(e_est) if e_est is not None else "",
            "next_earnings_after_basis": (f"估计：去年同季之后一次 {dstr(e_base)} + 364 天" if e_est is not None else ""),
            **stops, "dropped_legs": "；".join(A["dropped"]),
        }
        for name, tg, lo, hi, _cl in TIERS:
            g = w[w.tier == name]
            gc = c[c.tier == name]
            row = dict(base, status=status, tier=name, tier_target=tg, tier_lo=lo, tier_hi=hi,
                       n_window=int(len(g)), n_cand=int(len(gc)), n_cap=int((np.floor(CAP_FRAC * gc.oi) >= 1).sum()))
            if name in used:
                lg, a20, a30 = used[name]
                x = lg["row"]
                row.update(contract=x.contract, expiry=dstr(x.expiry), is_monthly=bool(x.is_monthly), dte_open=int(x.dte),
                           dte_asof=int(x.dte_asof), N_open=int(x.N_open), T_open=float(x.T_open), strike=float(x.strike),
                           iv_K_asof=float(x.iv_K), iv_ex_trd=float(x.iv_ex_trd), sigma_open=float(x.sigma_open), F_open=float(x.F_open),
                           div_pv_open=float(x.div_pv_open), delta_asof=float(x.delta_asof), delta_open=float(x.delta_open),
                           bid_asof=float(x.bid), ask_asof=float(x.ask), spread_pct=float(x.spread_pct), spread_pct_open=float(x.spread_pct_open),
                           mid_open=float(x.mid_open),
                           bid_open=float(x.bid_open), oi=float(x.oi), volume=float(x.volume), cap=int(math.floor(CAP_FRAC * x.oi)),
                           rich_vp_mid=float(x.rich_vp_mid), cross_open=bool(x.cross_open), cross_open_src=x.cross_open_src,
                           eff_vs_anchor=(float(x.strike) + float(x.bid_open)) / anchor - 1,
                           ann_bid_open=float(x.bid_open) / S * 365.0 / int(x.dte),
                           contracts_20=int(a20), contracts_30=int(a30), pick_notes="；".join(lg["notes"]), reason="")
            else:
                row.update(status=RCC_NOLEG, contract="", contracts_20=0, contracts_30=0,
                           reason=("没有 Δ 落在本档的行权价" if len(g) == 0 else
                                   ("本档的行权价都不过候选过滤（bid ≥ 0.05、OI > 0、价差 ≤ 50%、K + bid ≥ 锚）" if len(gc) == 0 else
                                    "分不到张数")))
            rows.append(row)
    bad = sorted({k for x in rows for k in x} - set(RCC_COLS))
    if bad:
        raise ValueError(f"recheck_conditional.csv 有未登记的列：{bad}")
    return pd.DataFrame(rows, columns=RCC_COLS)


# ================================================================== 实时重算（--reprice）
def day_stop(VI: dict, ov: dict, spot: float) -> dict:
    """实时现价 spot 下的当日判定与停止价。用户 ±10% 口径（is_band）：合理中点按 ov 的 pt、ptmed 重算，停止价 = 中点 × 1.1 以下的
    最高一分，现价高于它才可卖。规格综合（参考）：给定当日 V5 输入（ov），综合不再是偏贵的最高价；综合为偏贵时停止价低于现价
    （向下扫描到 0.5·现价），否则不低于现价（向上扫描到 1.5 × max(10-02 收盘, 现价)）。"""
    if is_band(VI):
        st = band_stop(VI, ov, float(spot))
        return {"verdict": st["verdict_S"], "lenses": st["lens_S"], "stop_px": st["stop_px"], "stop_lens": BAND_LENS,
                "sell": st["verdict_S"] == "偏贵", "fair_mid": st["fair_mid"], "at_top": False}
    L, c = lenses_at(VI, spot, ov)
    if c == "偏贵":
        st = valuation_stop(VI, ov, ref=spot)
        return {"verdict": c, "lenses": L, "stop_px": st["stop_px"], "stop_lens": st.get("stop_lens", ""), "sell": True}
    lo_c, hi_c = int(round(spot * 100)), int(math.ceil(1.5 * max(VI["S"], spot) * 100))
    cc = _last_true(lambda q: lenses_at(VI, q, ov)[1] != "偏贵", lo_c, hi_c)
    px = cc / 100 if cc is not None else spot
    La, Lb = lenses_at(VI, px, ov)[0], lenses_at(VI, px + 0.01, ov)[0]
    lens = "、".join(lab for lab, a, b in zip(lens_labels(VI), La, Lb) if a != b)
    return {"verdict": c, "lenses": L, "stop_px": px, "stop_lens": lens, "sell": False, "at_top": cc == hi_c}


def input_overrides(I: dict, t: str, pt: dict | None = None, gc: dict | None = None, ntm: dict | None = None) -> tuple[dict, list[str]]:
    """规格五项（参考）的价格以外输入 → lenses_at 的覆盖项与说明。pt：平均目标价（报价，V4）；gc：V3 的一致预期增速（TTM 到 FY1 年复合）；
    ntm：一致预期 NTM 营收增速（V2；残差按增速系数平移 −(1 + b)·[ln(1 + 新值) − ln(1 + 原值)]，EV、利润率与回归系数不变，同 rerun_triggers）。"""
    ov, src = {}, []
    if pt and t in pt:
        ov["pt"] = float(pt[t])
        src.append(f"平均目标价 {num(ov['pt'], 2)}（--pt；本计划 {num(float(I['lens'].loc[t, 'v4_pt_mean']), 2)}）")
    if gc and t in gc:
        ov["gc"] = float(gc[t])
        src.append(f"V3 一致预期增速 {pct(ov['gc'], 1)}（--gcons；本计划 {pct(float(I['rdcf'].loc[t, 'g_cons']), 1)}）")
    if ntm and t in ntm:
        g0, b = float(I["snap"].loc[t, "ntm_rev_growth"]), v2_growth_coef(I, t)
        ov["dres"] = -(1 + b) * (math.log1p(float(ntm[t])) - math.log1p(g0))
        src.append(f"NTM 营收增速 {pct(float(ntm[t]), 1)}（--ntm；本计划 {pct(g0, 1)}）")
    return ov, src


def band_overrides(VI: dict, t: str, pt: dict | None = None, ptmed: dict | None = None) -> tuple[dict, list[str]]:
    """用户口径的覆盖项：pt 替换平均目标价（F4），ptmed 替换目标价中位数（F5），都按报价口径。"""
    ov, src = {}, []
    if pt and t in pt:
        ov["pt"] = float(pt[t])
        src.append(f"平均目标价 {num(ov['pt'], 2)}（--pt；本计划 {num(VI['pt'], 2)}）")
    if ptmed and t in ptmed:
        ov["ptmed"] = float(ptmed[t])
        src.append(f"目标价中位数 {num(ov['ptmed'], 2)}（--ptmed；本计划 {num(VI['pt_median'], 2)}）")
    return ov, src


def spec_day(I: dict, t: str, d, spot: float, sma: dict | None, pt: dict | None, gc: dict | None, ntm: dict | None) -> dict | None:
    """--reprice 的规格综合参考结果（不决定停卖）：当日 200 日均线与 252 日前价（或 --sma）、--pt、--ntm、--gcons 下的五项、综合与停止价。"""
    if abs(float(I["comp"].loc[t, "quote_over_val"]) - 1) > 1e-12:
        return None
    VI = val_inputs(I, t)
    conv = VI["p0"] / VI["pxa"]
    w5 = v5_window(t, d)
    ov = {"sma": w5["sma"], "p252": w5["p252"]}
    src = (f"实际收盘到 {dstr(w5['last_close_date'])}，其后 {w5['n_projected']} 个交易日（含当日）按该收盘投影"
           if w5["n_projected"] else f"实际收盘到 {dstr(w5['last_close_date'])}")
    if sma and t in sma:
        ov["sma"] = float(sma[t]) / conv
        src = "--sma 输入"
    ov2, isrc = input_overrides(I, t, pt, gc, ntm)
    ov.update(ov2)
    ds = day_stop(VI, ov, float(spot))
    return {**ds, "sma_quote": ov["sma"] * conv, "sma_src": src, "v5_1p4_quote": V.P["v5_mult"] * ov["sma"] * conv, "inputs_src": isrc}


def reprice_rows(spots: dict, asof, sma: dict | None = None, pt: dict | None = None, gc: dict | None = None,
                 ntm: dict | None = None, ptmed: dict | None = None) -> list[dict]:
    """--reprice 的计算部分（测试直接调用）。asof：下单日（10-02 之后的交易日）。停卖按用户 ±10% 口径（day_stop on band_inputs）：
    pt、ptmed 给出时替换分析师家族的平均目标价与目标价中位数，重算合理中点与停止价；现价不高于停止价只给停止，不给挂单；
    否则按 asof 起算的剩余期限、10-02 的 σ_K、σ_P、跳空与半价差重算各腿。另给规格综合的参考结果（spec，不决定停卖）：
    当日 200 日均线与 252 日前价（实际收盘到前一交易日，缺的按最后已知收盘投影；sma 给出时用它，单位是报价）、pt、gc、ntm。
    推迟开仓的名字只给当天停止价，不给腿。"""
    d = pd.Timestamp(asof)
    if d <= ASOF:
        raise ValueError(f"--asof 须晚于 {dstr(ASOF)}（本计划的数据截至该日收盘）")
    if d not in set(SD.sessions()):
        raise ValueError(f"--asof {dstr(d)} 不是交易日")
    I = load_inputs()
    recs = pd.read_csv(OUT / "recommendations.csv")
    m = recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)]
    res = []
    with SD.use_refresh():
        r = SD.rate(ASOF)
        for t, spot in spots.items():
            q = m[m.ticker == t]
            dq = recs[(recs.ticker == t) & (recs.scenario == SCEN_MAIN) & (recs.status == DEFER_ST)]
            if q.empty and dq.empty:
                res.append({"ticker": t, "in_plan": False, "deferred": None})
                continue
            VI = band_inputs(I, t)
            ov, isrc = band_overrides(VI, t, pt, ptmed)
            ds = day_stop(VI, ov, float(spot))
            row = {"ticker": t, "in_plan": len(q) > 0, "deferred": str(dq.first_open.iloc[0]) if len(dq) else None,
                   "basis": "band", "asof": dstr(d), "spot": float(spot), "S": VI["S"],
                   "fair_mid": ds["fair_mid"], "fair_mid_plan": VI["fair_mid"], "fams": band_fams(VI, ov), "fams_txt": band_fams_text(VI, ov),
                   "src": VI["src"], "inputs_src": isrc, **ds, "legs": [],
                   "spec": spec_day(I, t, d, float(spot), sma, pt, gc, ntm)}
            if ds["sell"] and len(q):
                s = I["surf"][t].set_index("contract")
                for _, x in q.sort_values("order_rank").iterrows():
                    r_ = s.loc[x.contract].copy()
                    r_["contract"] = x.contract
                    pr, T = build_pricer(t, r_, r, asof=d)
                    z = quote_at(pr, r_, r, T, float(spot))
                    row["legs"].append({"contract": x.contract, "itm": float(x.strike) < spot, "T": T, **z,
                                        "reprice_exempt": bool(x.reprice_exempt), "iv_tol_min_vp": float(x.iv_tol_min_vp)})
            res.append(row)
    return res


SPEC_REF_TXT = "规格综合（只作参考，不决定停卖）"


def reprice(spots: dict, asof, sma: dict | None = None, pt: dict | None = None, gc: dict | None = None, ntm: dict | None = None,
            ptmed: dict | None = None) -> str:
    """按给定实时现价与下单日打印各名字当日的停止价与各推荐腿的挂单；只读本计划已写出的文件与 §3.1 曲面，不抓数据、不重跑、不写文件。"""
    out = [f"研究，不下单。σ_K、σ_P、跳空尺度与半价差为 {ASOF_S} 的值，剩余期限从下单日起算；下单前仍须以 IB 实时 bid/ask 核对。",
           f"停卖按你的 ±{pct(RC_BAND, 0)} 口径（research/cc14/sell/user_band/user_band.csv）；{SPEC_REF_TXT}的五项、200 日均线与 --sma、--ntm、--gcons 只影响参考行。", ""]
    for z in reprice_rows(spots, asof, sma, pt, gc, ntm, ptmed):
        t = z["ticker"]
        if z.get("basis") != "band":
            out.append(f"{t}：不在本期卖出名单。")
            continue
        head = (f"{t} {z['asof']} 现价 {num(z['spot'], 2)}（{ASOF_S} 收盘 {num(z['S'], 2)}，{pct(z['spot'] / z['S'] - 1, 1, True)}）；"
                f"按你的 ±{pct(RC_BAND, 0)} 口径（{z['src']}）：合理中点 {num(z['fair_mid'], 2)}（{z['fams_txt']}"
                + (f"；本计划 {num(z['fair_mid_plan'], 2)}" if abs(z["fair_mid"] - z["fair_mid_plan"]) > 1e-9 else "") + "），"
                f"现价 ÷ 中点 − 1 = {pct(z['spot'] / z['fair_mid'] - 1, 1, True)}；"
                + ("分析师目标价：" + "，".join(z["inputs_src"]) + "；" if z["inputs_src"] else "分析师目标价取本计划的值（有变时加 --pt、--ptmed）；")
                + f"结论 {z['verdict']}；当日停止价 {num(z['stop_px'], 2)}")
        sp = z["spec"]
        ref = ""
        if sp is not None:
            ref = (f"{SPEC_REF_TXT}：当日 200 日均线 {num(sp['sma_quote'], 2)}（{sp['sma_src']}），1.4 × 均线 {num(sp['v5_1p4_quote'], 2)}；"
                   + ("输入：" + "，".join(sp["inputs_src"]) + "；" if sp["inputs_src"] else "")
                   + f"V1–V5 {'、'.join(sp['lenses'])}，综合 {sp['verdict']}，参考停止价 {num(sp['stop_px'], 2)}"
                   + (f"（决定项 {sp['stop_lens']}）" if sp.get("stop_lens") else "") + "。")
        if z.get("deferred"):
            out.append(f"{t}：推迟开仓（规则 13），{z['deferred']} 起开仓，开仓前先重跑本计划；本期不给挂单。" + head + "。")
            if ref:
                out.append(ref)
            out.append("")
            continue
        if not z["sell"]:
            out.append(head + "，现价不高于停止价：停止卖新的，不给挂单。")
            if ref:
                out.append(ref)
            out.append("")
            continue
        out.append(head + "，现价高于停止价，可以挂单；盘中跌到停止价及以下即撤单、停止。")
        if ref:
            out.append(ref)
        out.append("| 合约 | K < S′ | 模型 mid / bid | 底价 | 起点 | 档距 | 降价序列 | 最低 | 底价位置 | IV 下降容忍（波动率点） | 免跑本工具 |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for x in z["legs"]:
            out.append(f"| {x['contract']} | {'是，不卖' if x['itm'] else '否'} | {num(x['mid'], 2)} / {num(x['bid'], 2)} | {num(x['floor'], 2)} | "
                       f"{num(x['limit_start'], 2)} | {num(x['step'], 2)} | {ladder_text(x['ladder'])} | {num(x['limit_lowest'], 2)} | "
                       f"{x['fill_status'].replace(f'，按 {ASOF_S} 收盘报价不会成交', '')} | {num(x['iv_tol_vp'], 1, True)} | {'是' if x['reprice_exempt'] else '否'} |")
        out.append("")
    out.append(f"最低价 = max(实时 bid, 上表底价)。IB 显示的合约 IV 比 {ASOF_S} 的 σ_K 低超过“IV 下降容忍”时，底价高于实时 bid，按底价挂、不降价。")
    return "\n".join(out)


# ================================================================== 文档
def md_table(df: pd.DataFrame, cols: list[tuple[str, str]]) -> str:
    h = "| " + " | ".join(c[1] for c in cols) + " |\n|" + "|".join("---" for _ in cols) + "|\n"
    for _, r in df.iterrows():
        h += "| " + " | ".join(str(r[c[0]]) for c in cols) + " |\n"
    return h


def build_md(I, recs, mgmt, sched, prin, ptab, sell, why, meta, xrev, X) -> str:
    comp = I["comp"]
    m = recs[(recs.status == "推荐") & (recs.scenario == SCEN_MAIN)].copy()
    days = sessions_after(ASOF, N_DAYS)
    L = []
    L.append(f"# cc14-sell §3.2–§3.3：偏贵名字的备兑 call 怎么卖（{ASOF_D} 收盘，18 只）\n")
    L.append(f"由 `src/cc14/sell/plan.py` 生成，数字全部来自脚本读入的文件（见 `run_manifest.json`）。"
             f"研究，不下单；报价为 {ASOF_D} 收盘，下单前用 IB 实时报价按挂单价格表重核。\n")
    over = [t for t in TICKERS if comp.loc[t, "verdict"] == "偏贵"]
    bover = [t for t in TICKERS if I["ub"].loc[t, "verdict"] == "偏贵"]
    L.append("## 0. 结论\n")
    rcs = [t for t in sell if t in I["rc_sell"]]
    L.append(f"- 你的 ±{pct(RC_BAND, 0)} 口径（决定是否偏贵，用户 2026-10-04 决定）为偏贵的：{'、'.join(bover)}（{len(bover)} 只）。"
             f"规格五项综合为偏贵的（参考）：{'、'.join(over)}（{len(over)} 只）。"
             + (f"估值复核（research/cc14/sell/recheck/recheck.csv）判为偏贵、本项综合不是偏贵的：{'、'.join(I['rc_sell'])}（复核后偏贵，按复核合理价卖）。" if I["rc_sell"] else "")
             + (f"规格综合与复核都不是偏贵、按你的口径偏贵的：{'、'.join(I['band_only'])}（K 的锚取本项估值合理价上沿）。" if I.get("band_only") else "")
             + f"其中有 13F 持股、本期卖备兑 call 的：{'、'.join(sell)}（{len(sell)} 只）。"
             + (f"其中推迟开仓（规则 13，本期没有 {ASOF_S} 窗口的腿）：" + "；".join(
                 f"{t}（{d['block_event']}当天及之前不开新仓，{ASOF_S} 窗口内的到期都在活动后第一个交易日 {dstr(d['first_open'])} 之前截止；"
                 f"{dstr(d['first_open'])} 起开仓，开仓前先重跑；参考腿见 §2b）" for t, d in I["defer"].items()) + "。" if I["defer"] else ""))
    ns = [t for t, w in why.items() if w == "no_shares"]
    if ns:
        L.append(f"- 偏贵但 13F 无持股、不能卖备兑 call 的：{'、'.join(ns)}。")
    rest = [t for t, w in why.items() if w in ("verdict", "band")]
    L.append(f"- 其余 {len(rest)} 只本期不卖新 call：{'、'.join(rest)}。")
    nofill = sorted(set(m[m.fill_status.str.startswith("底价高于 ask")].ticker))
    if nofill:
        L.append(f"- 按“不低于公允价卖”的底价，{'、'.join(nofill)} 的所选合约底价高于 {ASOF_S} 收盘 ask，挂底价预计不成交；"
                 "底价与 mid 之差（按 vega 线性折算的波动率点）见 §2。")
    L.append(f"- 所有推荐合约的到期：{'、'.join(sorted(set(m.expiry)))}；跨财报的名字：{'、'.join(sorted(set(m[m.cross_earnings].ticker))) or '无'}。")
    L.append(f"- 估值停止价（你的 ±{pct(RC_BAND, 0)} 口径，用户 2026-10-04 决定：现价 ÷ 合理中点 − 1 降到 {pct(RC_BAND, 0)} 以下即停止卖新的，"
             f"停止价 = 合理中点 × {1 + RC_BAND:.1f} 以下的最高一分；合理中点见 research/cc14/sell/user_band/user_band.csv）："
             + "；".join(f"{t} {num(I['stops'][t]['stop_px'], 2)}（{pct(I['stops'][t]['stop_vs_S'], 1, True)}；合理中点 {num(I['stops'][t]['fair_mid'], 2)}）" for t in sell)
             + "。卖出名单与这一口径一致：偏贵且有 13F 持股的名字正是上面的卖出名字（含推迟开仓的）。")
    L.append("- 规格综合（V1–V5）的停止价与 INTC、AXTI 的 1.4 × 200 日均线滚动规则只作参考，不决定停卖：" + "；".join(spec_stop_brief(I, t) for t in sell) + "。")
    L.append(f"- 底价一律按实时现价取：价格表中夹住实时现价的两格底价取较高者，或用 `--reprice` 按实时现价算；不沿用 {ASOF_S} 的底价。"
             f"挂单最低价 = max(实时 bid, 该底价)。价格表按 {ASOF_S} 的剩余期限计算，之后各日的公允价随时间下降，表中底价偏高，按它挂不会低于当日的公允价加费用（模型 A 口径）。")
    ex = m[m.reprice_exempt.astype(bool)]
    nex = m[~m.reprice_exempt.astype(bool)]
    mvn = sorted(set(m[m.stop_moves.astype(bool)].ticker))      # 用户口径下为空
    tol = lambda x: f"{x.contract}（{ASOF_S} 最小 {num(x.iv_tol_min_vp, 1, True)}，{str(x.iv_tol_last_date)[5:]} 最小 {num(x.iv_tol_min_last_vp, 1, True)}）"
    L.append(f"- IV 下降容忍度（估计 bid 与底价之差折成波动率点，σ_K 与半价差按 {ASOF_S} 不变；价格表每格给出）：扩展价格表全部可挂格子在 {ASOF_S} "
             f"与最晚下单日（顺延截止日，剩余期限更短）都不低于 {num(IV_TOL_BUF, 0)} 个波动率点的腿，"
             "实时现价在价格表范围内时可从实时 mid 挂起、最低到 max(实时 bid, 上述底价)，不必运行 `--reprice`。"
             f"你的 ±{pct(RC_BAND, 0)} 口径的停止价不随每天的价格数据变（停止价随每天的输入移动的名字：{'、'.join(mvn) or '无'}）；"
             "分析师目标价有变的当天、或实时现价低于价格表下端时，仍用 `--reprice`（加 `--pt`）。免跑的腿："
             + ("；".join(tol(x) for _, x in ex.iterrows()) or "无")
             + ("。其余腿每次挂单前运行 `--reprice`：" if len(ex) else "。各腿每次挂单前都运行 `--reprice`：")
             + ("；".join(tol(x) for _, x in nex.iterrows()) or "无")
             + "。最晚下单日的估计 bid 按 σ_K 不变计算，跨财报的腿财报溢价随剩余期限缩短而被摊薄，估计偏低，所以这一条件偏严。"
             f"IB 显示的合约 IV 比 {ASOF_S} 的 σ_K 低超过容忍度时，底价高于实时 bid，按底价挂、不降价（§5）。")
    st = X["stress"]
    tot = st[st.contract == "名字合计"]
    L.append("- 规模信息（不是不卖的理由）：按 STRATEGY_CC14 的压力口径，下限 / 上限张数的单名压力损失占默认 D11 名字预算的 "
             + "；".join(f"{t} {num(float(g[g.level == '下限'].share_of_budget.iloc[0]), 1)} / {num(float(g[g.level == '上限'].share_of_budget.iloc[0]), 1)} 倍"
                        for t, g in tot.groupby("ticker", sort=False)) + "（§7）。")
    gt = X["gates"]
    blk = gt[gt.in_sell_list & gt.status.isin(["pending", "fail"])]
    L.append("- 执行前闸门（§7）：" + "；".join(f"{t} {'、'.join(g.gate)} {'、'.join(sorted(set(g.status_zh)))}" for t, g in blk.groupby("ticker", sort=False)) + "。\n")
    L.append(f"**表 0.1 推荐合约总表（本项估值；张数为覆盖区间 {pct(COVER_LO, 0)}–{pct(COVER_HI, 0)} 的下限 ⌈{pct(COVER_LO, 0)}·股数 ÷ 100⌉ 与上限 ⌊{pct(COVER_HI, 0)}·股数 ÷ 100⌋ 在各腿的分配，"
             "名字覆盖为全名合计的实际比例；挂单起点、最低价与底价为美元/股）**\n")
    m["k20"] = m.contracts_20.astype(int).astype(str) + " / " + m.contracts_30.astype(int).astype(str)
    m["cov"] = m.apply(lambda x: f"{pct(x.cover20_actual, 1)} / {pct(x.cover30_actual, 1)}", axis=1)
    m["ann"] = m.apply(lambda x: f"{pct(x.ann_bid, 1)} / {pct(x.ann_mid, 1)}", axis=1)
    m["pa"] = m.apply(lambda x: f"{pct(x.p_assign_rn, 1)} / {pct(x.p_assign_real, 1)}", axis=1)
    m["kp"] = m.apply(lambda x: f"{num(x.eff_K_plus_p, 2)}（{pct(x.eff_vs_S, 1, True)}；上沿 {pct(x.eff_vs_fair_hi, 1, True)}）", axis=1)
    m["px"] = m.apply(lambda x: f"{num(x.limit_start, 2)} → {num(x.limit_lowest, 2)}（底价 {num(x.floor, 2)}）", axis=1)
    m["xe"] = m.apply(lambda x: ("跨" + ("（估计日）" if x.event_unconfirmed else "")) if x.cross_earnings else "不跨", axis=1)
    m["dl"] = m.delta.map(lambda v: num(v, 2))
    m["rv"] = m.rich_vp_mid.map(lambda v: num(v, 1, True))
    L.append(md_table(m.sort_values(["ticker", "order_rank"]), [
        ("contract", "合约"), ("tier", "档"), ("dl", "Δ"), ("k20", "张数 下限 / 上限"), ("cov", "名字覆盖 下限 / 上限"), ("px", "挂单起点 → 最低"),
        ("ann", "年化 bid / mid"), ("pa", "P(被行权) 风险中性 / 现实"), ("kp", "K + p（相对 S；相对合理价上沿）"),
        ("xe", "财报"), ("rv", "相对公允（波动率点）"), ("fill_status", "底价位置")]))
    L.append("K + p 的 p 取挂单最低价 max(bid, 底价)。相对公允 = (mid − 模型 A 公允价) ÷ vega，正值表示 mid 高于公允价。\n")
    L.append("**表 0.2 18 只一览**\n")
    rows = []
    for t in TICKERS:
        c = comp.loc[t]
        q = m[m.ticker == t]
        act = "、".join(f"{x.contract} × {int(x.contracts_20)}/{int(x.contracts_30)}" for _, x in q.sort_values("order_rank").iterrows()) if len(q) else \
            recs[(recs.ticker == t) & (recs.scenario == SCEN_MAIN)].reason.iloc[0]
        rows.append({"t": t, "v": c.verdict, "u": c.user_0928, "o": c.other_session_label, "a": act})
    L.append(md_table(pd.DataFrame(rows), [("t", "代码"), ("v", "本项估值"), ("u", "用户 09-28"), ("o", "另一会话"), ("a", "本期（合约 × 张数 下限/上限，或原因）")]))

    # §1 原则
    L.append("\n## 1. 选约原则与依据\n")
    L.append("每条的依据数字由脚本从所列文件读出（`principles.csv` 同内容）。\n")
    for _, p in prin.iterrows():
        L.append(f"**{p.id} {p.principle}。** 规则：{p.rule}。")
        L.append(f"- 依据（{p.evidence_source}）：{p.evidence_number}。")
        L.append(f"- 本期链上：{p.today_chain}。")
        L.append(f"- 用法：{p.how_used}。\n")

    # §2 逐名
    L.append(f"## 2. 逐名方案（你的 ±{pct(RC_BAND, 0)} 口径偏贵且有持股的名字）\n")
    for t in sell:
        q = m[m.ticker == t].sort_values("order_rank")
        c = comp.loc[t]
        pos = I["pos"].loc[t]
        L.append(f"### {t}\n")
        if t in I["rc_sell"]:
            rc = I["rc"].loc[t]
            L.append(f"- 复核后偏贵（research/cc14/sell/recheck/RECHECK.md）：现价 {num(c.price, 2)}；复核合理价区间 {num(rc.fair_low, 2)}–{num(rc.fair_high, 2)}，"
                     f"中点 {num(rc.fair_mid, 2)}（四个家族的中位数），现价 ÷ 中点 − 1 = {pct(rc.over_pct, 1, True)}；"
                     f"规格五项 V1–V5：{c.V1}、{c.V2}、{c.V3}、{c.V4}、{c.V5}，综合{c.verdict}（复核认为原判定的性质：{rc.earlier_verdict_cause}）；"
                     f"K 的锚按复核；停止价按你的 ±{pct(RC_BAND, 0)} 口径（合理中点同复核主口径）。")
        elif t in I.get("band_only", []):
            L.append(f"- 按你的 ±{pct(RC_BAND, 0)} 口径偏贵（规格五项综合为{c.verdict}，只作参考）：现价 {num(c.price, 2)}；规格综合的合理价区间 "
                     f"{num(c.fair_low, 2)}–{num(c.fair_high, 2)}（K 的锚取其上沿），V1–V5：{c.V1}、{c.V2}、{c.V3}、{c.V4}、{c.V5}。")
        else:
            L.append(f"- 现价 {num(c.price, 2)}；规格综合的合理价区间 {num(c.fair_low, 2)}–{num(c.fair_high, 2)}（K 的锚取其上沿），中点 {num(c.fair_mid, 2)}，现价 ÷ 中点 − 1 = {pct(c.over_mid, 1, True)}；"
                     f"V1–V5：{c.V1}、{c.V2}、{c.V3}、{c.V4}、{c.V5}；用户 09-28：{c.user_0928}；另一会话：{c.other_session_label}。")
        VB = band_inputs(I, t)
        L.append(f"- 你的 ±{pct(RC_BAND, 0)} 口径（决定是否偏贵与停卖）：合理中点 {num(VB['fair_mid'], 2)}（{band_fams_text(VB)}；{VB['src']}），"
                 f"现价 ÷ 中点 − 1 = {pct(VB['S'] / VB['fair_mid'] - 1, 1, True)}，停止价 {num(I['stops'][t]['stop_px'], 2)}。")
        cc = cover_counts(int(pos.shares_13f))
        L.append(f"- 13F 股数 {int(pos.shares_13f):,}；下限 ⌈{pct(COVER_LO, 0)}⌉ {cc['n_lo']} 张（覆盖 {pct(cc['cov_lo'], 1)}），"
                 f"上限 ⌊{pct(COVER_HI, 0)}⌋ {cc['n_hi']} 张（覆盖 {pct(cc['cov_hi'], 1)}）。")
        if t in I["defer"]:
            rd = recs[(recs.ticker == t) & (recs.scenario == SCEN_MAIN)].iloc[0]
            mg = mgmt.set_index("ticker").loc[t]
            L.append(f"- 推迟开仓（规则 13）：{rd.reason}。")
            L.append(f"- 估值停止价 {num(mg.valuation_stop_px, 2)}（{pct(mg.valuation_stop_vs_S, 1, True)}；{mg.valuation_stop_rule}）；"
                     f"下一次财报 {mg.next_earnings}（{mg.earnings_status}；{mg.earnings_rule}）；已排定活动：{mg.scheduled_events}。")
            L.append(f"- 价格以外的输入的翻转点：{rerun_brief(X['trig'], t)}。")
            L.append(f"- 闸门：{gate_brief(X['gates'], t)}。\n")
            continue
        xr = xrev.get(t, {})
        if xr.get("expiries"):
            ex = xr["expiries"]["all"]
            e = I["ei"].loc[t]
            line = (f"- 财报与到期：下一次财报 {e.next_d}（{'已确认' if bool(e.confirmed) else '估计'}）；窗口内到期 "
                    + "、".join(f"{d[5:]} {'跨' if v else '不跨'}" for d, v in ex.items()) + "；")
            if xr.get("alt") is not None:
                al, mn = xr["alt"], xr["main"]
                line += (f"主选跨财报，不跨财报的替代 {'、'.join(al.get('contracts', [])) or '无'}（下限缺口 {al.get('gap20', cc['n_lo'])} 张，"
                         f"相对公允 {num(al.get('rich_w', float('nan')), 2, True)}，主选 {num(mn['rich_w'], 2, True)}），"
                         f"{'改用替代' if xr['choice'] == '替代' else '保持主选'}（比较全文见 P05）。")
            elif xr.get("main", {}).get("cross"):
                line += "窗口内没有不跨财报的到期，跨财报不可避免，底价含跳空。"
            else:
                line += "所选到期不跨财报。"
            L.append(line)
        if len(q) == 0:
            L.append("- 三档候选为空，本期不卖。\n")
            continue
        tv = X["tiers"][(X["tiers"].ticker == t) & (X["tiers"].contract == "")]
        if len(tv):
            L.append("- 没有腿的档：" + "；".join(f"{x.tier}（Δ {x.delta_lo:g}–{x.delta_hi:g}）：{x.reason}" for _, x in tv.iterrows()) + "。")
        g20, g30 = int(q.gap20_name.iloc[0]), int(q.gap30_name.iloc[0])
        L.append(f"- 分配：" + "；".join(f"{x.tier} {x.contract} {int(x.contracts_20)} 张（{pct(x.alloc_share_20, 0)}）/ {int(x.contracts_30)} 张（{pct(x.alloc_share_30, 0)}）" for _, x in q.iterrows())
                 + f"；容量缺口 下限 {g20} 张、上限 {g30} 张。")
        for _, x in q.iterrows():
            notes = f"；选约备注：{x.pick_notes}" if x.pick_notes else ""
            L.append(f"- 第 {int(x.order_rank)} 单 {x.contract}（{x.tier}，Δ {num(x.delta, 2)}，虚值 {pct(x.moneyness, 1)}，DTE {int(x.dte)}，"
                     f"{'标准月度' if x.is_monthly else '非标准月度'}）：bid / ask {num(x.bid, 2)} / {num(x.ask, 2)}，价差 {pct(x.spread_pct, 1)}，OI {int(x.oi):,}，成交量 {int(x.volume):,}；"
                     f"σ_K {pct(x.iv_K, 1)}、σ_P {pct(x.sigma_P, 1)}（σ_K/σ_P {num(x.iv_over_sigmaP, 2)}，σ_K/ATM {num(x.skew_vs_atm, 2)}），相对公允 {num(x.rich_vp_mid, 1, True)} 个波动率点；"
                     f"挂单起点 {num(x.limit_start, 2)}，每档降 {num(x.step, 2)}，降价序列 {x.ladder}，最低 {num(x.limit_lowest, 2)}（底价 {num(x.floor, 2)}，{x.fill_status}），改价时点 {x.step_times}；"
                     f"年化 bid {pct(x.ann_bid, 1)}、mid {pct(x.ann_mid, 1)}、按最低价 {pct(x.ann_lowest, 1)}；P(被行权) 风险中性 {pct(x.p_assign_rn, 1)}、现实 {pct(x.p_assign_real, 1)}；"
                     f"K + p = {num(x.eff_K_plus_p, 2)}，相对现价 {pct(x.eff_vs_S, 1, True)}，相对合理价上沿 {pct(x.eff_vs_fair_hi, 1, True)}、中点 {pct(x.eff_vs_fair_mid, 1, True)}；"
                     f"容量 下限占 OI {pct(x.cap_used_20, 1)}、上限占 {pct(x.cap_used_30, 1)}，每日上限 {int(x.daily_cap)} 张，到上限需 {int(x.days_to_fill_30)} 个交易日；"
                     f"{'跨财报（' + str(x.event_d) + ('，估计日' if x.event_unconfirmed else '，已确认') + f'；隐含 σ_E {pct(x.sigma_E_implied, 1)}，为历史尺度的 {num(x.ratio_sigmaE_to_s, 2)} 倍）' if x.cross_earnings else '不跨财报'}"
                     f"{('；底价高于 mid，按 vega 线性折算约 ' + num(x.iv_gap_to_floor_vp, 1) + ' 个波动率点（mid 与模型 A 公允价之差，不是在底价处重解的 IV）') if x.iv_gap_to_floor_vp > 0 else ''}{notes}。")
        sv = float(I["stops"][t]["stop_vs_S"])
        L.append(f"\n**挂单价格表（{t}；行为现价，从 max(估值停止价, {1 + EXT_FLOOR:.2f} × {ASOF_S} 收盘价) 起按 {ASOF_S} 收盘价的 {pct(EXT_STEP, 0)} 一档到 +{pct(EXT_TOP, 0)}，含 ±2%、±4%；"
                 "σ_K 不变重算 mid，模型 A 重算底价；格内为起点 / 底价 / IV 下降容忍度（波动率点），价格为美元/股；"
                 + ("“停止”格按规则不卖新的，括号内是按规则算出的起点 / 底价）**\n" if stop_in_range(sv) else
                    f"停止价 {num(I['stops'][t]['stop_px'], 2)}（{pct(sv, 1, True)}）低于表的下端，表中不列停止格；现价跌到表下端以下时用 `--reprice` 按实时现价算）**\n"))
        L.append(price_table_md(ptab[(ptab.ticker == t) & (ptab.scenario == SCEN_MAIN)], q))
        mg = mgmt.set_index("ticker").loc[t]
        L.append(f"- 持仓管理：权利金循环门槛 {mg.recycle_thr}（最后可循环日 {mg.recycle_last_date}；成本 {mg.recycle_cost}）；"
                 f"估值停止价 {num(mg.valuation_stop_px, 2)}（{pct(mg.valuation_stop_vs_S, 1, True)}；{mg.valuation_stop_rule}）；"
                 f"到期前除息：{mg.exdiv}；下一次财报 {mg.next_earnings}（{mg.earnings_status}）；已排定活动：{mg.scheduled_events}。")
        L.append(f"- 价格以外的输入的翻转点：{rerun_brief(X['trig'], t)}" + (f"；{roll_brief(X['roll'], t)}" if (X["roll"].ticker == t).any() else "") + "。")
        L.append(f"- 压力（规模信息）：{stress_brief(X['stress'], t)}。")
        L.append(f"- 闸门：{gate_brief(X['gates'], t)}。")
        L.append(f"- 主要风险：" + risk_text(t, q, c, I) + "\n")

    # §2b 估值复核
    L += recheck_md(X)
    # §3 不卖
    L.append("## 3. 本期不卖新 call 的名字\n")
    for t in TICKERS:
        if t in sell:
            continue
        r = recs[(recs.ticker == t) & (recs.scenario == SCEN_MAIN)].iloc[0]
        c = comp.loc[t]
        L.append(f"- {t}：本期不卖新 call。{r.reason}；用户 09-28：{c.user_0928}（对照：{c.verdict_vs_user}）；另一会话：{c.other_session_label}。")
    L.append("")

    # §4 5 日
    L.append(f"## 4. 未来 {N_DAYS} 个交易日的覆盖梯子与下单顺序（{dstr(days[0])} 到 {dstr(days[-1])}）\n")
    L.append(f"顺序：名字按 13F 持仓市值从大到小；名字内按相对公允从高到低（表中“序”）。每档每日 ≤ max({BATCH_MIN}, 前一日成交量 × {pct(BATCH_VOL_FRAC, 0)})，"
             f"表中用 {ASOF_S} 成交量估计，实际按前一交易日成交量。逐腿推进：每腿先补到自己的下限张数，自己累计到下限后的次一交易日起再补到上限张数；"
             f"DAY 单未成交的数量顺延到次一交易日（次日张数按实际累计重算）。底价高于 ask 的腿是有条件的单，按 {ASOF_S} 报价不会成交，"
             "“可成交覆盖”不计它们。计划张数假设当日全部成交。\n")
    cu = sched.drop_duplicates("ticker").set_index("ticker").carry_until
    L.append("5 日后仍未到上限的，按同一规则顺延，截止日（所选到期前 DTE 不低于窗口下限、且早于到期前的下一次财报）："
             + "；".join(f"{t} {cu[t]}" for t in cu.index) + "。\n")
    sc = sched[sched.qty > 0].copy()
    pz = sched[sched.phase == "暂停"].drop_duplicates(["date", "ticker"]).assign(contract="全部", order_rank="")
    sc = pd.concat([pz, sc]).assign(_d=lambda d: d.date, _v=lambda d: d.ticker.map(I["pos"].value_asof_usd))
    sc = sc.sort_values(["_d", "_v", "order_rank"], ascending=[True, False, True], key=lambda c: c.astype(str) if c.name == "order_rank" else c)
    L.append(f"表中只列张数大于 0 的单与暂停日；每日每单的完整清单见 schedule.csv。\n")
    sc["cov"] = sc.apply(lambda x: f"{pct(x.cum_cover_name, 1)} / {pct(x.cum_cover_fillable, 1)}", axis=1)
    sc["cond"] = sc.conditional.map(lambda v: "有条件" if v is True or v == 1.0 else "")
    sc["px"] = sc.apply(lambda x: "" if x.phase == "暂停" else f"{num(x.limit_start, 2)} → {num(x.limit_lowest, 2)}", axis=1)
    L.append(md_table(sc, [("date", "日期"), ("ticker", "名字"), ("order_rank", "序"), ("contract", "合约"), ("phase", "阶段"),
                           ("qty", "张数"), ("cum_qty", "累计"), ("cov", "名字累计覆盖 计划 / 可成交"), ("px", "起点 → 最低"), ("cond", "条件"), ("note", "备注")]))
    left = []
    for t in sell:
        q = m[m.ticker == t]
        s = sched[sched.ticker == t]
        tot = int(s.qty.sum())
        need = int(q.contracts_30.sum())
        if tot < need:
            left.append(f"{t} 还差 {need - tot} 张")
    L.append(f"- {N_DAYS} 个交易日后未到上限张数的：{'；'.join(left) if left else '无'}；之后按同一分批上限继续。")
    L.append(f"- 每天开盘前：查 IB 实时现价，不超过价格表上端（+{pct(EXT_TOP, 0)}）且高于该名字当天的估值停止价才下单"
             "（落在两格之间：底价取夹住实时现价的两格中较高者，或按 `--reprice … --asof 当日` 重算；不高于停止价不卖新的；"
             f"停止价按你的 ±{pct(RC_BAND, 0)} 口径，不随每天的价格数据变，分析师目标价有变时用 `--reprice … --pt` 取当天的值；"
             f"实时现价低于价格表下端（max(停止价, {1 + EXT_FLOOR:.2f} × {ASOF_S} 收盘价)）时用 `--reprice` 按实时现价算）；"
             "核对财报日是否已由公司确认、是否有新的已排定活动、是否有须重跑的申报（rerun_triggers.csv）；成交后记下实际成交价，替换循环门槛的入场价。\n")

    # §5 管理
    L.append("## 5. 下单与持仓管理规程\n")
    L.append(f"1. 下单：DAY 限价，美东 {OPEN_T} 挂起点，之后每 {STEP_MIN} 分钟降一档，最低到 max(实时 bid, 实时现价下的底价)，{CLOSE_T} 撤单；"
             f"实时现价下的底价取价格表中夹住实时现价的两格较高者或 `--reprice` 的结果，不沿用 {ASOF_S} 的底价；"
             "档距取起点所在价位档最小变动价位的整数倍，每个价格向上取整到其自身价位（penny 类 3 美元以下 0.01、以上 0.05；非 penny 类 0.05、0.10）。"
             "无法盯盘时只挂一次 max(mid − ¼ 价差, 底价)（MODEL_SPEC §11 第 7 条）。未成交的数量次一交易日顺延。")
    L.append("2. 被行权：到期价内就交割，视为在 K 减仓；不防御性展期，不为避免行权而买回。到期后下一交易日开盘前查看持仓与活动报表。")
    L.append(f"3. 权利金循环：ask 不高于门槛（入场价 × {pct(RECYCLE_FRAC, 0)}，向下取整）且剩余交易日 ≥ {RECYCLE_MIN_SESS}（不晚于各合约的最后可循环日）时，可以 DAY 限价按 ask 买回，"
             "下一交易日起按本计划重新选约卖出；成本见 management.csv 的 recycle_cost。")
    L.append(f"4. 估值停止（你的 ±{pct(RC_BAND, 0)} 口径，用户 2026-10-04 决定）：现价 ÷ 合理中点 − 1 降到 {pct(RC_BAND, 0)} 以下，即现价跌到停止价及以下，"
             "停止卖新的，不必重跑。合理中点是四类估值合理价的中位数，不随现价变；分析师目标价有变时用 `--reprice … --pt`（中位数 `--ptmed`）当天重算，"
             "季报等申报按 §8 依次重跑 user_band.py 及其上游再卖。规格五项（V1–V5）的停止价与 1.4 × 200 日均线规则只作参考。已卖出的 call 不因此买回。")
    L.append("5. 除息：到期前有除息的，除息前一交易日核对 call 是否价内且 bid − (S − K) < 股息；成立则预计被提前行权，接受（即在 K 减仓）。")
    L.append("6. 财报日变化：公司确认的日期若使所选到期不再跨财报（或改为跨），底价中的跳空随之改变，重跑后再卖；财报公布后到所持 call 到期之前，不在同一名字加卖。")
    mu = mu_jump()
    L.append(f"7. 像 MU 09-30 那样财报已公布（MU 两日跳空 {pct(mu['J'], 2, True)}，09-25 链隐含 σ_E {pct(mu['sE'], 2)}）：已持有的 call 不动；"
             "新卖出前依次重跑 refresh、options、valuation 与本计划，按新的估值与跳空尺度选约（理由见 P05：" + p05_use(*a4_frames()) + "）。")
    L.append("8. 像 CBRS 那样有分批解禁（" + lockup_text(I)
             + "）：解禁是未计价的已排定事件，底价不含它的冲击；即使重跑估值转为偏贵，最后一批解禁之前不开新仓，"
             "并须合规确认本基金 CBRS 股份不受锁定、到期可交割。")
    L.append("9. 已排定的公司活动（公司主办的投资者日）：当天及之前不开新仓；之后，该活动的 8-K 第 7.01 或 8.01 项含业绩指引或长期目标的，"
             "重跑就绪前不新卖，不含的，分析师目标价有变时用 --reprice 加 --pt（--ptmed）按新的目标价重算合理中点与停止价后再挂（P16）。")
    L.append(f"10. 实时重算：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/plan.py --reprice {REPRICE_EG} --asof {dstr(SD.sessions()[SD.sessions() > ASOF][0])}`。"
             f"先按你的 ±{pct(RC_BAND, 0)} 口径给当天的合理中点与停止价（`--pt`、`--ptmed` 替换分析师家族的平均目标价与目标价中位数），"
             f"现价不高于停止价只打印停止、不给挂单；否则按从下单日起算的剩余期限与 {ASOF_S} 的 σ_K、σ_P、跳空输入重算各腿的起点、档距、降价序列、底价与 IV 下降容忍度。"
             "另打印规格综合的参考行（当日 200 日均线、`--sma`、`--ntm`、`--gcons` 只进入这一行，不决定停卖）。不抓数据、不重跑、不写文件。\n")
    L.append("**表 5.1 持仓管理触发点（18 只；全表见 management.csv）**\n")
    mg = mgmt.copy()
    mg["stop"] = mg.apply(lambda x: f"{num(x.valuation_stop_px, 2)}（{pct(x.valuation_stop_vs_S, 1, True)}）" if np.isfinite(x.valuation_stop_px)
                          else ("无（以重跑估值为准）" if x.action == "卖备兑 call" else "不适用"), axis=1)
    mg["xe"] = mg.crosses_expiry.map(lambda v: "无" if v is None or (isinstance(v, float) and np.isnan(v)) else ("跨" if v else "不跨"))
    L.append(md_table(mg, [("ticker", "名字"), ("action", "本期"), ("recycle_thr", "循环门槛"), ("recycle_last_date", "最后可循环日"),
                           ("stop", "估值停止价"), ("exdiv", "除息"), ("next_earnings", "下一次财报"), ("earnings_status", "状态"),
                           ("xe", "所选到期跨财报"), ("scheduled_events", "已排定活动")]))

    # §6 用户结论对照
    alt = recs[(recs.scenario == SCEN_USER)]
    u_hi = [t for t in TICKERS if I["comp"].loc[t, "user_0928"] == "高估"]
    L.append(f"\n## 6. 对照：按用户 09-28 结论（高估 {' '.join(u_hi)}）\n")
    L.append("用户 09-28 判为高估、而本项估值不是偏贵的名字，按同一规则得到的合约如下；只作对照，不在 §4 的下单顺序里。"
             f"锚：用户 09-28 口径是现价相对基准合理价 F 的 ±{pct(V.USER_BAND, 0)}，合理区间为 [{1 - V.USER_BAND:.2f}F, {1 + V.USER_BAND:.2f}F]；判为高估即 09-25 价 > {1 + V.USER_BAND:.2f}F。"
             f"规则 2 把 K + p 锚在合理区间上沿，用户口径下上沿 {1 + V.USER_BAND:.2f}F 的上界是 09-25 价，故锚取 09-25 价（recommendations.csv 的 anchor）。\n")
    if len(alt):
        a = alt[alt.status == "推荐"].copy()
        if len(a):
            a["k20"] = a.contracts_20.astype(int).astype(str) + " / " + a.contracts_30.astype(int).astype(str)
            a["px"] = a.apply(lambda x: f"{num(x.limit_start, 2)} → {num(x.limit_lowest, 2)}（底价 {num(x.floor, 2)}）", axis=1)
            a["pa"] = a.apply(lambda x: f"{pct(x.p_assign_rn, 1)} / {pct(x.p_assign_real, 1)}", axis=1)
            a["an"] = a.anchor.map(lambda v: num(v, 2))
            L.append(md_table(a.sort_values(["ticker", "order_rank"]), [("contract", "合约"), ("tier", "档"), ("an", "锚"), ("k20", "张数 下限 / 上限"),
                                                                       ("px", "挂单"), ("pa", "P(被行权)"), ("fill_status", "底价位置")]))
        for _, x in alt[alt.status != "推荐"].iterrows():
            L.append(f"- {x.ticker}：{x.reason}。")
    for t, z in meta.get("user_anchor_sens", {}).items():
        L.append(f"- 锚的敏感性（{t}）：锚改用 F 的上界（09-25 价 ÷ {1 + V.USER_BAND:.2f} = {num(z['anchor_F'], 2)}）时，所选合约为 {z['contracts_F']}"
                 f"（张数 下限 {z['n20_F']}、上限 {z['n30_F']}；到期选择 {z['choice_F']}）；"
                 f"锚取 09-25 价 {num(z['anchor_P'], 2)} 时为 {z['contracts_P']}（{z['n20_P']}、{z['n30_P']}；{z['choice_P']}）。"
                 + ("两者相同。" if z["same"] else "两者不同，差别只来自锚的取法。"))
    L.append("- CBRS 另受 §5 第 8 条约束（解禁与可交割）。\n")

    # §6b 规模与闸门、§7 重跑门槛
    L += sizing_md(X, sell)
    L += rerun_md(X, sell)

    # §8 风险
    L.append("## 9. 风险与局限\n")
    L.append("- 底价用模型 A（σ_P、财报跳空、μ = r）。σ_P 低估时底价偏低；cc14 发现近两年 σ_P 与跳空都被低估（STRATEGY_CC14 §0.1），按本底价成交不保证不低于事后的公允价。")
    L.append("- 已有研究的结论不变（本计划不再讨论值不值得卖）：" + prior_text() + "。")
    L.append("- 价格表的 mid 用 σ_K 不变重算，没有计入现价变动时曲面的移动；挂单前以 IB 实时报价为准。")
    L.append("- 张数按 13F（2026-06-30）股数；执行须用执行账户的实时持仓（CLAUDE.md 待确认事项第 1 条）。")
    L.append(f"- 停止价按你的 ±{pct(RC_BAND, 0)} 口径，合理中点由四类估值的中位数决定；DCF 与本股历史倍数家族离现价很远（见 §2），中点对家族组合敏感，"
             f"复核建议的规则改动见 §2b。重跑门槛只改动一个输入、其余保持 {ASOF_S} 的值，几项输入同时变化时以重跑为准。")
    L.append("- 压力损失只作规模信息：R_own 取本股 2018 年以来的最大同长涨幅，R_pool 用 cc14 的 ξ 样本；名字预算的分母按 18 只的 A、B 层。")
    L.append("- 财报日为估计值的名字，跨财报标记与底价中的跳空都按估计日；公司公布后须重算。")
    L.append(f"- 分批上限用 {ASOF_S} 的成交量估计；各日实际成交量不同，5 日内能到的覆盖会变。\n")

    # §8
    L.append("## 10. 文件与复算\n")
    L.append("- 输出：`research/cc14/sell/plan/`（PLAN.md、principles.csv、recommendations.csv、management.csv、schedule.csv、price_table.csv、"
             "rerun_triggers.csv、v5_rolling_stop.csv（参考）、reprice_examples.csv、stress.csv、gates.csv、tier_review.csv、recheck_names.csv、recheck_rules.csv、"
             "recheck_conditional.csv、run_manifest.json）。停止价的输入：research/cc14/sell/user_band/user_band.csv（src/cc14/sell/user_band.py）。")
    L.append("- 复算：`/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/plan.py`；测试 `src/cc14/sell/tests/test_plan.py`。")
    L.append(f"- 输入的期权曲面由估值文件 sha256 {meta['fair_range_sha_opt'][:12]}… 生成；当前估值文件 sha256 {meta['fair_range_sha_now'][:12]}…；两者合理价上沿逐名一致：{meta['fair_hi_match']}。本计划的锚直接读当前估值文件。\n")
    return "\n".join(L)


def recheck_md(X: dict) -> list[str]:
    """估值复核的名字与规则改动（recheck_names.csv、recheck_rules.csv）。"""
    rn, rr = X["rcn"], X["rcr"]
    if rn.empty:
        return []
    L = ["## 2b. 估值复核的名字（research/cc14/sell/recheck/）\n"]
    for _, x in rn.iterrows():
        L.append(f"- {x.ticker}：复核{x.verdict_rc}（合理价 {num(x.fair_low, 2)}–{num(x.fair_high, 2)}，中点 {num(x.fair_mid, 2)}，现价 ÷ 中点 − 1 = {pct(x.over_pct, 1, True)}）；"
                 f"规格综合{x.verdict_spec}（{x.spec_lenses}；复核认为：{x.earlier_verdict_cause}）；"
                 f"本期{('推迟开仓（' + x.verdict_src + '，规则 13）') if x.plan_status == DEFER_ST else ('卖（' + x.verdict_src + '）' if x.sold else '不卖')}。"
                 f"财报 {x.next_earnings}（{x.earnings_status}，{x.earnings_timing}）；已排定活动：{x.events}；不开新仓截止：{x.block_event}"
                 + (f"（其后第一个交易日 {x.first_open}，届时窗口内的到期：{x.window_after_block}）" if x.first_open != "无" else "")
                 + f"；{ASOF_S} 链上到期 {x.n_expiries} 个（标准月度 {x.n_monthly}、周度 {x.n_weekly}），窗口内 {x.window_expiries}（{x.window_cross}），"
                 f"窗口内 K ≥ S 的 call OI 合计 {int(x.oi_window):,}。")
    cc = X.get("rcc")
    dd = cc[cc.basis == "推迟开仓"] if cc is not None and not cc.empty else pd.DataFrame()
    if not dd.empty:
        L.append(f"\n推迟开仓的参考腿（规则 13；按 {ASOF_S} 推算，开仓前先重跑，recheck_conditional.csv）：\n")
        for t, g in dd.groupby("ticker", sort=False):
            x0 = g.iloc[0]
            lg = g[g.status == RCC_DEFER]
            if lg.empty:
                L.append(f"- {t}：没有合格推迟开仓腿，不给参考合约或权利金；状态：{'、'.join(g.status.astype(str).unique())}。")
                continue
            L.append(f"- {t}：{x0.block_event}当天及之前不开新仓，{x0.first_open} 起开仓；按 {ASOF_S} 曲面（收盘价不变、IV 取剔除财报的扩散 IV、"
                     f"剩余期限从 {x0.first_open} 起算）选约：" + "；".join(
                         f"{x.tier} {x.contract}（Δ {num(x.delta_open, 3)}，推算 bid / mid {num(x.bid_open, 2)} / {num(x.mid_open, 2)}，OI {int(x.oi):,}，"
                         f"推算价差 {pct(x.spread_pct_open, 0)}，{int(x.contracts_20)}/{int(x.contracts_30)} 张）" for _, x in lg.iterrows())
                     + f"；合计 {int(x0.contracts_20_name)}/{int(x0.contracts_30_name)} 张（覆盖 {pct(x0.cover20_name)} / {pct(x0.cover30_name)}），"
                     f"锚 = {x0.anchor_src} {num(x0.anchor, 2)}；停止价 {num(x0.stop_main, 2)}（{x0.stop_main_basis}）。")
    cc = cc[cc.basis == "条件方案"] if cc is not None and not cc.empty else cc
    if cc is not None and not cc.empty:
        L.append("\n条件方案（复核结论不是偏贵、本期不卖的名字；只在你认定偏贵时用，recheck_conditional.csv）：\n")
        for t, g in cc.groupby("ticker", sort=False):
            x0 = g.iloc[0]
            lg = g[g.status == RCC_COND]
            if lg.empty:
                L.append(f"- {t}：没有合格条件方案腿，不给参考合约或权利金；状态：{'、'.join(g.status.astype(str).unique())}。")
                continue
            L.append(f"- {t}：{x0.block_event}当天及之前不开新仓，{x0.first_open} 起可开仓；按 {ASOF_S} 曲面（收盘价不变、IV 取剔除财报的扩散 IV、"
                     f"剩余期限从 {x0.first_open} 起算）选约：" + "；".join(
                         f"{x.tier} {x.contract}（Δ {num(x.delta_open, 3)}，OI {int(x.oi):,}，价差 {pct(x.spread_pct, 0)}，{int(x.contracts_20)}/{int(x.contracts_30)} 张）"
                         for _, x in lg.iterrows())
                     + f"；合计 {int(x0.contracts_20_name)}/{int(x0.contracts_30_name)} 张（覆盖 {pct(x0.cover20_name)} / {pct(x0.cover30_name)}），"
                     f"锚 = 复核合理价区间上沿 {num(x0.anchor, 2)}。停止价按你采用的读法：只改一处、判高估的 {int(x0.n_readings_over)} 种读法下为 "
                     f"{num(x0.stop_lo, 2)}（{x0.stop_lo_reading}）至 {num(x0.stop_hi, 2)}（{x0.stop_hi_reading}）；主口径下为 {num(x0.stop_main, 2)}，高于 {ASOF_S} 收盘。")
    L.append("\n规则改动（复核建议，须用户决定，采用后对 18 只一并生效；本计划没有据此改动任何名字的结论）：\n")
    for _, x in rr.iterrows():
        L.append(f"- {x.label}（{x.kind}；{x.status}）：改变 {x.n_changed} 只：{x.changes}。")
    L.append("")
    return L


def price_table_md(pt: pd.DataFrame, q: pd.DataFrame) -> str:
    """扩展价格表（行 = 现价，列 = 腿）。"""
    legs = list(q.sort_values("order_rank").contract)
    S = float(q.S.iloc[0])
    hdr = [f"现价（相对 {ASOF_S}）"] + legs
    tb = "| " + " | ".join(hdr) + " |\n|" + "|".join("---" for _ in hdr) + "|\n"
    for sh, g in pt.groupby("shock", sort=True):
        y0 = g.iloc[0]
        lab = f"{num(float(y0.S_shock), 2)}（{pct(float(y0.S_shock) / S - 1, 1, True)}）"
        if bool(y0.is_stop_col):
            lab += " 停止价"
        elif y0.grid == "核心":
            lab += " 核心"
        cells = []
        for c in legs:
            y = g[g.contract == c].iloc[0]
            if bool(y.stop_triggered):
                cells.append(f"停止（{num(y.start_calc, 2)} / {num(y.floor_calc, 2)}）")
            else:
                cells.append(f"{num(y.limit_start, 2)} / {num(y.floor_tick, 2)} / {num(y.iv_tol_vp, 1, True)}" + ("（K < S，不卖）" if y.itm else "")
                             + ("（底价高于估计 ask）" if y.fill_status.startswith("底价高于") else ""))
        tb += "| " + " | ".join([lab] + cells) + " |\n"
    return tb


def rerun_brief(trig: pd.DataFrame, t: str) -> str:
    """用户口径（governs）下价格以外输入的翻转点：平均目标价。"""
    g = trig[(trig.ticker == t) & trig.governs.astype(bool) & (trig.kind != "价格") & (trig.kind != "申报")]
    parts = []
    for _, x in g.iterrows():
        if np.isfinite(float(x.threshold)):
            eff = "改变卖不卖，须重跑" if bool(x.rerun_required) else "改变卖不卖；不必重跑，按 --reprice --pt 的当天停止价"
            parts.append(f"{x.input} 现为 {fmt_val(x.kind, x.value_now)}，{x.cross_when} 时你的口径 {x.lens_now}→{x.lens_after}（{eff}）")
        else:
            parts.append(f"{x.input} 现为 {fmt_val(x.kind, x.value_now)}，{x.cross_when}")
    return "；".join(parts) if parts else "无"


def fmt_val(kind: str, v) -> str:
    if v is None or not np.isfinite(float(v)):
        return "无"
    return pct(float(v), 1) if "增速" in kind else num(float(v), 2)


def roll_brief(roll: pd.DataFrame, t: str) -> str:
    g = roll[roll.ticker == t].sort_values("sessions_ahead")
    return ("参考（不决定停止价）：原规格综合的停止价由 V5 决定，按 1.4 × 200 日均线每天重算；现价不变时未来 5 个交易日："
            + "、".join(f"{x.date[5:]} {num(x.stop_px, 2)}" if x.verdict_at_px == "偏贵" else f"{x.date[5:]} {num(x.stop_px, 2)}（规格综合已不是偏贵）"
                       for _, x in g[g.sessions_ahead > 0].iterrows()))


def stress_brief(st: pd.DataFrame, t: str) -> str:
    g = st[(st.ticker == t) & (st.contract == "名字合计")].set_index("level")
    legs = st[(st.ticker == t) & (st.contract != "名字合计") & (st.level == "下限")]
    rs = "、".join(f"{x.contract.split(' C')[-1]} R {num(x.R_stress, 3)}（{x.R_source}）" for _, x in legs.iterrows())
    lo, hi = g.loc["下限"], g.loc["上限"]
    return (f"下限 {int(lo.n_contracts)} 张损失 {num(lo.loss_usd, 0)} 美元（{num(lo.loss_bp, 2)} bp），上限 {int(hi.n_contracts)} 张 {num(hi.loss_usd, 0)} 美元"
            f"（{num(hi.loss_bp, 2)} bp）；默认 D11 {num(D11_BP, 0)} bp 下名字预算 {num(lo.name_budget_usd, 0)} 美元（{lo.layer} 层），"
            f"为预算的 {num(lo.share_of_budget, 1)} / {num(hi.share_of_budget, 1)} 倍；所需 D11 {num(lo.d11_required_bp, 1)} / {num(hi.d11_required_bp, 1)} bp；"
            f"各腿压力涨幅：{rs}")


def gate_brief(gt: pd.DataFrame, t: str) -> str:
    g = gt[gt.ticker == t]
    return "、".join(f"{x.gate} {x.status_zh}" for _, x in g.iterrows()) + (
        f"；G1 须执行账户实时股数不少于 {int(g[g.gate == 'G1'].need_shares_lo.iloc[0]):,}（下限）/ {int(g[g.gate == 'G1'].need_shares_hi.iloc[0]):,}（上限）股"
        if g[g.gate == "G1"].need_shares_lo.notna().any() else "")


def sizing_md(X: dict, sell: list[str]) -> list[str]:
    st, gt = X["stress"], X["gates"]
    L = ["## 7. 规模信息与执行前闸门（不是不卖的理由）\n"]
    L.append(f"压力口径同 STRATEGY_CC14 §2.9：R_stress = max(本股 2018 年起同长最大对数涨幅 R_own，模型 B 在 μ = 0 下 99.5% 分位 R_pool)；"
             f"每腿损失 = [(S·e^R − K)^+ − p·e^(rT) + 费用] × 100 × 张数，p 取挂单最低价。名字预算 = D11 × 13F 总市值 {num(core.FUND_13F_TOTAL, 0)} 美元 × "
             "该名字持仓市值 ÷ A、B 层持仓市值合计（层按 positions.csv，18 只）；C 层名字在 cc14 规则下没有预算，这里按同一公式外推。"
             "另列按 cc14 十四只 A、B 层分母的对照。\n")
    tot = st[st.contract == "名字合计"].copy()
    tot["lv"] = tot.level
    tot["n"] = tot.n_contracts.map(lambda v: f"{int(v):,}")
    tot["cv"] = tot.cover.map(lambda v: pct(v, 1))
    tot["lu"] = tot.loss_usd.map(lambda v: num(v, 0))
    tot["lb"] = tot.loss_bp.map(lambda v: num(v, 2))
    tot["bu"] = tot.apply(lambda x: f"{num(x.name_budget_usd, 0)}（{x.layer} 层）", axis=1)
    tot["sh"] = tot.share_of_budget.map(lambda v: num(v, 1))
    tot["sh14"] = tot.share_of_budget_14.map(lambda v: num(v, 1))
    tot["d11"] = tot.d11_required_bp.map(lambda v: num(v, 1))
    L.append("**表 7.1 单名压力损失（名字合计）**\n")
    L.append(md_table(tot, [("ticker", "名字"), ("lv", "张数档"), ("n", "张数"), ("cv", "覆盖"), ("lu", "压力损失 美元"), ("lb", "占 13F 总市值 bp"),
                            ("bu", f"D11 {num(D11_BP, 0)} bp 名字预算 美元"), ("sh", "损失 ÷ 预算（倍）"), ("sh14", "损失 ÷ 预算（十四只分母，倍）"), ("d11", "所需 D11 bp")]))
    legs = st[(st.contract != "名字合计") & (st.level == "下限")].copy()
    legs["ro"] = legs.R_own.map(lambda v: num(v, 3))
    legs["rp"] = legs.R_pool.map(lambda v: num(v, 3))
    legs["rs"] = legs.apply(lambda x: f"{num(x.R_stress, 3)}（{x.R_source}{'，历史不足' if x.hist_short else ''}）", axis=1)
    legs["ss"] = legs.S_stress.map(lambda v: num(v, 2))
    legs["pc"] = legs.loss_per_contract.map(lambda v: num(v, 0))
    legs["nd"] = legs.N.map(lambda v: str(int(v)))
    L.append("\n**表 7.2 各腿压力涨幅与每张损失**\n")
    L.append(md_table(legs, [("contract", "合约"), ("nd", "交易日"), ("ro", "R_own"), ("rp", "R_pool"), ("rs", "R_stress"), ("ss", "压力现价"), ("pc", "每张损失 美元")]))
    L.append("\n**表 7.3 执行前闸门（research/cc14/screen/gates.csv；G1 所需股数按本计划张数）**\n")
    rows = []
    for t in sell:
        g = gt[gt.ticker == t].set_index("gate")
        need = (f"{int(g.loc['G1', 'need_shares_lo']):,} / {int(g.loc['G1', 'need_shares_hi']):,}" if np.isfinite(g.loc["G1", "need_shares_lo"]) else "无")
        rows.append({"t": t, **{k: g.loc[k, "status_zh"] for k in ("G1", "G2", "G3", "G4", "G5")}, "need": need,
                     "by": g.loc["G1", "confirm_by"]})
    L.append(md_table(pd.DataFrame(rows), [("t", "名字"), ("G1", "G1 实时股数"), ("G2", "G2 CBRS 锁定"), ("G3", "G3 HBM 交易线"),
                                           ("G4", "G4 MXL 持股"), ("G5", "G5 报价来源"), ("need", "G1 所需股数 下限 / 上限"), ("by", "G1 确认人")]))
    L.append("")
    return L


def rerun_md(X: dict, sell: list[str]) -> list[str]:
    tr, roll = X["trig"], X["roll"]
    L = ["## 8. 重跑门槛：哪些输入变化须先重跑\n"]
    L.append(f"是否偏贵与停卖按你的 ±{pct(RC_BAND, 0)} 口径（governs 为是的行）：合理中点是同业相对、分析师目标价、DCF、本股历史倍数四类估值合理价的中位数，"
             "不随现价变。现价跌到停止价及以下即停，不必重跑；分析师平均目标价（或中位数）有变时，不论是否过门槛，用 `--reprice … --asof 当日 --pt`（`--ptmed`）"
             "重算合理中点与当天停止价，不必重跑；季报等申报会改变其余三类家族，须依次重跑 user_band.py 及其上游（见各名的申报行）。"
             f"门槛按 {ASOF_S} 收盘价算，只改一个输入。全表（18 只）见 rerun_triggers.csv；原规格五项的翻转点保留为参考行（governs 为否，不决定卖不卖、不要求重跑）。\n")
    g = tr[tr.ticker.isin(sell) & tr.governs.astype(bool) & (tr.kind != "申报")].copy()
    g["vn"] = g.apply(lambda x: fmt_val(x.kind, x.value_now), axis=1)
    g["ch"] = g.apply(lambda x: f"{x.lens_now}→{x.lens_after}" if isinstance(x.lens_now, str) and x.lens_now and x.lens_now != x.lens_after else "不变", axis=1)
    g["rr"] = g.rerun_required.map(lambda v: "是" if bool(v) else "否")
    L.append(f"**表 8.1 卖出名字在你的 ±{pct(RC_BAND, 0)} 口径下的翻转点**\n")
    L.append(md_table(g, [("ticker", "名字"), ("kind", "输入"), ("vn", "现值"), ("cross_when", "翻转条件"), ("ch", "变化"),
                          ("rr", "须重跑"), ("action", "处理"), ("note", "说明")]))
    ex = X.get("rex")
    if ex is not None and len(ex):
        L.append(f"\n算例（reprice_examples.csv，第一个下单日、现价 = {ASOF_S} 收盘，平均目标价下调与上调 20%）：" + "；".join(
            f"{x.ticker} 平均目标价 {num(x.pt_plan, 2)} → {num(x.pt_new, 2)}：{x.note}" for _, x in ex.iterrows()) + "。")
    f = tr[tr.ticker.isin(sell) & (tr.kind == "申报")]
    L.append("\n申报：" + "；".join(f"{x.input}：{'须重跑' if bool(x.rerun_required) else '不必重跑'}（{x.note}）"
                                   for _, x in f.drop_duplicates("input").iterrows())
             + "。须重跑时的顺序：" + "；".join(f"{t} {f[(f.ticker == t) & f.rerun_required.astype(bool)].action.iloc[0]}"
                                          for t in sell if ((f.ticker == t) & f.rerun_required.astype(bool)).any())
             + "。外国申报人（TSM、NBIS、HBM）对应 6-K。财报日由公司确认或改变、或公布财报，按 §5 第 6、7 条重跑。\n")
    sg = tr[tr.ticker.isin(sell) & ~tr.governs.astype(bool) & ~tr.kind.isin(["申报", "全部"]) & tr.threshold.notna()].copy()
    if len(sg):
        sg["vn"] = sg.apply(lambda x: fmt_val(x.kind, x.value_now), axis=1)
        sg["ch"] = sg.apply(lambda x: f"{x.lens_now}→{x.lens_after}" if isinstance(x.lens_now, str) and x.lens_now else "", axis=1)
        L.append("**表 8.2 参考：原规格五项的翻转点（不决定卖不卖，不要求重跑）**\n")
        L.append(md_table(sg, [("ticker", "名字"), ("kind", "输入"), ("vn", "现值"), ("cross_when", "翻转条件"), ("lens", "项"), ("ch", "变化"),
                               ("verdict_after", "翻转后规格综合")]))
    if len(roll):
        L.append("\n**表 8.3 参考：原规格综合的 1.4 × 200 日均线滚动停止价（不再决定停止价；现价与复权价不变，每天把新收盘计入 200 日均线与 252 日前价）**\n")
        r = roll.copy()
        r["sm"] = r.sma200_adj.map(lambda v: num(v, 2))
        r["s14"] = r.stop_rule_1p4_sma.map(lambda v: num(v, 2))
        r["sp"] = r.apply(lambda x: f"{num(x.stop_px, 2)}（{x.stop_lens}）" + ("" if x.verdict_at_px == "偏贵" else f"；规格综合已是{x.verdict_at_px}"), axis=1)
        r["bs"] = r.band_stop_px.map(lambda v: num(v, 2))
        L.append(md_table(r, [("ticker", "名字"), ("date", "日期"), ("sm", "200 日均线（复权）"), ("s14", "1.4 × 均线"),
                              ("sp", "规格综合的停止价（决定项）"), ("bs", "实际停止价（你的口径）")]))
        gone = r[r.verdict_at_px != "偏贵"].groupby("ticker").date.min()
        L.append("".join(f"{t} 若现价不变，{d} 起规格综合不再是偏贵；原规则会在那天停止卖新的，按你的口径不停（现价仍高于停止价）。" for t, d in gone.items()) + "\n")
    return L


def risk_text(t, q, c, I) -> str:
    parts = []
    if q.cross_earnings.any():
        e = I["ei"].loc[t]
        parts.append(f"到期跨财报（{e.next_d}，{'已确认' if bool(e.confirmed) else '估计'}），跳空穿过 K 时在 K + p 减仓，错过跳空以上的涨幅")
    if q.fill_status.str.startswith("底价高于 ask").any():
        parts.append("底价高于 ask，按规则不降价，本期可能一张也卖不出")
    if (q.gap30_name > 0).any():
        parts.append(f"容量不足，上限张数缺 {int(q.gap30_name.iloc[0])} 张")
    if (q.spread_pct > SPREAD_TIGHT).any():
        parts.append(f"有腿的价差超过 {pct(SPREAD_TIGHT, 0)}，成交价离 mid 远")
    sm = I["evc"][(I["evc"].ticker == t) & (I["evc"].date > ASOF) & I["evc"].type.isin(SHOW_EVENT_TYPES)]
    if len(sm):
        parts.append("已排定公司活动：" + "、".join(f"{dstr(x.date)} {EVENT_ZH.get(x.type, x.type)}" for _, x in sm.iterrows()))
    if c.near_threshold if isinstance(c.near_threshold, bool) else (isinstance(c.near_threshold, str) and len(c.near_threshold) > 0):
        parts.append("估值结论靠近阈值（VALUATION.md 的临界表）")
    if bool(c.borderline):
        parts.append("稳健性改法下综合结论会变（VALUATION.md）")
    if t in I.get("band_only", []):
        parts.append(f"按你的 ±{pct(RC_BAND, 0)} 口径卖；规格五项在 {ASOF_S} 收盘价下综合为{c.verdict}（参考）")
    if t in I["rc_sell"]:
        parts.append(f"按估值复核结论卖（复核后偏贵）；规格五项在 {ASOF_S} 收盘价下综合为" + str(c.verdict) + "，复核建议的规则改动须用户决定（§2b）")
    return "；".join(parts) + "。" if parts else "无额外标注。"


# ================================================================== 主流程
def run() -> dict:
    t0 = datetime.now(timezone.utc)
    OUT.mkdir(parents=True, exist_ok=True)
    I = load_inputs()
    sell, why = sell_list(I["comp"], I["pos"], I["rc_sell"], I["ub"])
    I["band_only"] = [t for t in sell if I["comp"].loc[t, "verdict"] != "偏贵" and t not in I["rc_sell"]]
    check_sell_list(I, sell)                                                       # 名单 = 用户口径偏贵且有持股（含推迟开仓）
    I["stops"] = {t: valuation_stop(vbasis(I, t)) for t in sell}                   # 用户 ±10% 口径（2026-10-04 决定）
    for t, st in I["stops"].items():
        if st["stop_lens"] != BAND_LENS or abs(st["stop_px"] - float(I["ub"].loc[t, "band_stop_px"])) > 1e-9:
            raise ValueError(f"{t}：停止价 {st['stop_px']} 不是 user_band.csv 的 band_stop_px {I['ub'].loc[t, 'band_stop_px']}")
    I["spec_stops"] = {t: spec_stop(I, t) for t in sell}                           # 参考：规格综合
    I["spec_off"] = {t: spec_off_date(I, t) for t in sell}
    I["defer"] = {t: d for t in sell if (d := defer_open(t, I)) is not None}      # 规则 13：推迟开仓
    sell_legs = [t for t in sell if t not in I["defer"] and t not in I.get('execution_gates', {})]                            # 本期给 10-02 窗口腿的卖出名字
    recs, ptabs, xrev, user_sens = [], [], {}, {}
    with SD.use_refresh():
        r = SD.rate(ASOF)
        for t in sell:
            if t in I["defer"]:
                recs.append(defer_row(t, I, I["defer"][t]))
                xrev[t] = {"ticker": t, "scenario": SCEN_MAIN, "choice": DEFER_ST,
                           "defer": {"block_event": I["defer"][t]["block_event"], "first_open": dstr(I["defer"][t]["first_open"]),
                                     "expiries": {dstr(x["expiry"]): dstr(x["carry_until"]) for x in I["defer"][t]["expiries"]}}}
                continue
            fv = fair_of(I, t)
            rr, pt, xr = recommend(t, I, fv["fair_high"], fv["anchor_src"], SCEN_MAIN, r)
            xrev[t] = xr
            recs += rr
            ptabs += pt
        for t in TICKERS:
            if t not in sell:
                recs.append(no_sell_row(t, I, why[t]))
        # 对照：用户 09-28 判为高估而本项不是偏贵（且有持股）的名字
        for t in TICKERS:
            c = I["comp"].loc[t]
            if c.user_0928 == "高估" and t not in sell and int(I["pos"].loc[t, "shares_13f"]) > 0:
                anchor = float(c.user_px_0925) if np.isfinite(float(c.user_px_0925)) else float(c.price)
                rr, pt, xp = recommend(t, I, anchor, USER_ANCHOR_SRC, SCEN_USER, r)
                recs += rr
                ptabs += pt
                F = parse_user_F(c.user_implied_F)
                if np.isfinite(F):
                    rf, _, xf = recommend(t, I, F, f"敏感性：用户口径 F 上界（09-25 价 ÷ {1 + V.USER_BAND:.2f}）", "敏感性", r)
                    def _sum(rs):
                        g = [x for x in rs if x.get("status") == "推荐"]
                        return ("、".join(x["contract"] for x in g) or rs[0].get("status", "无"),
                                "/".join(str(int(x["contracts_20"])) for x in g) or "0",
                                "/".join(str(int(x["contracts_30"])) for x in g) or "0")
                    cP, n20P, n30P = _sum(rr)
                    cF, n20F, n30F = _sum(rf)
                    user_sens[t] = {"anchor_P": anchor, "anchor_F": F, "contracts_P": cP, "n20_P": n20P, "n30_P": n30P,
                                    "choice_P": xp.get("choice"), "contracts_F": cF, "n20_F": n20F, "n30_F": n30F,
                                    "choice_F": xf.get("choice"), "same": (cP, n20P, n30P) == (cF, n20F, n30F)}
        recs = pd.DataFrame(recs)
        strs = stress(I, recs, r)
    ptab = pd.DataFrame(ptabs)
    sched = schedule(recs, I)
    mgmt = management(I, recs, sell, why)
    prin = principles(I, recs, sell_legs, xrev)
    trig = rerun_triggers(I, sell)
    roll = v5_rolling(I, sell)
    recs = exempt_flags(recs, I, sell, roll)
    rex = reprice_examples(I, sell)
    gts = gates(I, sell, recs)
    tiers = pd.DataFrame([z for t in sell_legs for z in xrev[t].get("tiers", [])])
    rcn = recheck_names(I, sell, recs)
    rcr = recheck_rules(I)
    rcc = recheck_conditional(I, sell, r)
    comp_sha = sha256(VAL / "composite.csv")
    opt_sha = I["opt_man"]["params"].get("fair_range_sha256") or ""
    fh = all(np.isclose(float(I["surf"][t].fair_hi.iloc[0]), float(I["comp"].loc[t, "fair_high"])) for t in TICKERS)
    meta = {"fair_range_sha_opt": opt_sha, "fair_range_sha_now": comp_sha, "fair_hi_match": "是" if fh else "否",
            "user_anchor_sens": user_sens}
    X = {"trig": trig, "roll": roll, "stress": strs, "gates": gts, "rex": rex, "tiers": tiers, "rcn": rcn, "rcr": rcr, "rcc": rcc}
    md = build_md(I, recs, mgmt, sched, prin, ptab, sell, why, meta, xrev, X)
    outs = {}
    for name, df in (("recommendations.csv", recs), ("management.csv", mgmt), ("principles.csv", prin),
                     ("schedule.csv", sched), ("price_table.csv", ptab), ("rerun_triggers.csv", trig),
                     ("v5_rolling_stop.csv", roll), ("reprice_examples.csv", rex), ("stress.csv", strs), ("gates.csv", gts),
                     ("tier_review.csv", tiers), ("recheck_names.csv", rcn), ("recheck_rules.csv", rcr),
                     ("recheck_conditional.csv", rcc)):
        p = OUT / name
        df.to_csv(p, index=False)
        outs[name] = p
    p = OUT / "PLAN.md"
    p.write_text(md, encoding="utf-8")
    outs["PLAN.md"] = p
    man = {
        "schema": "cc14-sell-plan-manifest/1",
        "spec": {"path": rel(SPEC), "sha256": sha256(SPEC), "section": "§3.2–§3.3"},
        "run_at_utc": t0.isoformat(timespec="seconds"),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "command": "python3 -W ignore " + rel(Path(__file__)),
        "params": {"asof": str(ASOF.date()), "window": [WIN_LO, WIN_HI],
                   "tiers": [{"name": n, "target": tg, "lo": lo, "hi": hi, "closed_lo": cl} for n, tg, lo, hi, cl in TIERS],
                   "cap_frac": CAP_FRAC, "spread_max_cand": SPREAD_MAX_CAND, "spread_tight": SPREAD_TIGHT,
                   "oi_tie_frac": OI_TIE_FRAC, "max_leg_share": MAX_LEG_SHARE, "batch": [BATCH_MIN, BATCH_VOL_FRAC],
                   "recycle": [RECYCLE_FRAC, RECYCLE_MIN_SESS], "shocks": list(SHOCKS), "n_days": N_DAYS,
                   "price_table_ext": {"step": EXT_STEP, "top": EXT_TOP, "floor": EXT_FLOOR,
                                       "from": f"max(估值停止价, {1 + EXT_FLOOR:.2f} × 现价)；停止价在范围内才列停止格，低于下端用 --reprice"},
                   "iv_tol_buf_vp": IV_TOL_BUF,
                   "floor_rule": f"底价按实时现价：价格表夹住实时现价的两格取较高者或 --reprice；最低价 = max(实时 bid, 该底价)；IV 下降容忍度在 {ASOF_S} 与顺延截止日全格 ≥ iv_tol_buf_vp（price_exempt）且停止价不随每天变的输入移动（stop_moves 为否；用户口径下恒为否）的腿，在价格表范围内免跑 --reprice；现价低于表的下端或分析师目标价有变时用 --reprice（加 --pt、--ptmed）",
                   "order_step_rule": "档距 = max(1 个价位, (mid − 底价)/4) 向上取整到起点所在价位档最小变动价位的整数倍；每个降价后的价格按其自身价位向上取整",
                   "schedule_rule": "逐腿：自己累计到下限后的次一交易日起到上限；DAY 单未成交部分顺延；底价高于 ask 的腿为有条件单，可成交覆盖记 0",
                   "valuation_stop_rule": f"用户 ±{RC_BAND:.0%} 口径（CLAUDE.md 登记表 2026-10-04）：停止价 = user_band.csv 的合理中点 × (1 + {RC_BAND:g}) 以下的最高一分（rc_stop_at，与 band_stop_px 逐名核对）",
                   "spec_stop_rule_reference": "参考：V1–V5 全部逐价重算（口径同 valuation.py），0.01 美元网格二分；INTC、AXTI 的 1.4 × 200 日均线滚动规则（v5_rolling_stop.csv）不再决定停止价",
                   "stress": {"d11_bp": D11_BP, "fund_13f_total": core.FUND_13F_TOTAL, "q": core.STRESS_Q, "r_own_start": str(R_OWN_START.date()),
                              "p_used": "挂单最低价", "layers": "positions.csv tier_prelim（18 只）；对照：cc14 十四只"},
                   "step_minutes": STEP_MIN, "window_et": [OPEN_T, CLOSE_T], "block_event_types": list(BLOCK_EVENT_TYPES),
                   "fee": FEE, "r": SD.rate(ASOF), "cover_band": [COVER_LO, COVER_HI],
                   "contract_rounding": "下限 ⌈20%·股数 ÷ 100⌉，上限 ⌊30%·股数 ÷ 100⌋",
                   "expiry_crossing_rule": "主选跨财报且窗口内有不跨财报的候选到期时，按同规则在不跨财报的到期上另选；下限张数无容量缺口且按张数加权的相对公允不低于主选时改用"},
        "sell_list": sell, "no_sell": why, "sell_src": {t: fair_of(I, t)["src"] for t in sell},
        "sell_with_legs": sell_legs,
        "execution_gates": I.get('execution_gates', {}),
        "deferred_open": {t: {"block_event": d["block_event"], "block_through": dstr(d["block_through"]), "first_open": dstr(d["first_open"]),
                              "window": {dstr(x["expiry"]): {"block_event": x["block_event"], "carry_until": dstr(x["carry_until"])} for x in d["expiries"]}}
                          for t, d in I["defer"].items()},
        "deferred_rule": f"规则 13：卖出名字在 {ASOF_S} 窗口内的每个到期都被到期前（含）的已排定未计价公司活动挡住，且活动后第一个交易日晚于该到期的顺延截止日 → 推迟开仓，不给 {ASOF_S} 窗口的腿；参考腿按规则 12 的推算从可开仓日起选，写入 recheck_conditional.csv（status 推迟开仓参考）",
        "recheck": {"file": rel(RECHECK), "band": RC_BAND, "families": [c for _, c, _ in RC_FAMS], "rc_sell": I["rc_sell"],
                    "rule": "复核判为偏贵、13F 股数 > 0、本项综合不是偏贵的名字加入卖出名单；锚 = 复核 fair_high；停止价与所有卖出名字一样按用户 ±10% 口径（中点 = 复核主口径，--pt、--ptmed 只改分析师家族）",
                    "conditional": f"复核结论不是偏贵、有持股、本期不卖的名字（recheck_conditional.csv，status 条件方案）：已排定活动之后第一个交易日起，按 {ASOF_S} 曲面（收盘价不变；IV = iv_ex_trd 按可开仓日起的交易日数折成总方差，跨估计财报时加 σ_E²；远期扣除期间已知除息）重算 delta 与 mid，bid = mid − {ASOF_S} 半个价差；同一选约规则，锚 = 复核 fair_high；停止价 = recheck_grid.csv 只改一处、判高估的读法的中点 × (1 + band) 以下的最高一分。推迟开仓的名字（status 推迟开仓参考）用同一推算，锚 = 卖出用的合理价上沿，stop_main = 估值停止价",
                    "rules_recommended": [k for k, st in RC_RULES if st == "建议"] + [f"v1_{a}+v2_{b}" for a, b in RC_COMBOS] + ["band_fam3"]},
        "valuation_stops": {t: {k: v for k, v in st.items() if k in ("stop_px", "stop_vs_S", "stop_lens", "changes", "flips", "lens_S", "fair_mid")}
                            for t, st in I["stops"].items()},
        "user_band": {"file": rel(USER_BAND_CSV), "band": RC_BAND, "decision": "CLAUDE.md 登记表 2026-10-04：停卖与是否偏贵一律按 ±10% 口径",
                      "band_sell_names": band_sell_names(I), "sell_list_check": "卖出名单（含推迟开仓）= user_band.csv 偏贵且 13F 股数 > 0 的名字",
                      "fair_mid": {t: float(I["ub"].loc[t, "fair_mid"]) for t in sell},
                      "band_stop_px": {t: float(I["ub"].loc[t, "band_stop_px"]) for t in sell},
                      "pt_override": "--pt 替换平均目标价（F4，ENTG、FORM 为 recheck.csv 的 pt_mean），--ptmed 替换目标价中位数（F5），分析师家族 = 两者中位数"},
        "spec_reference": {"stops": {t: ({k: v for k, v in sp.items() if k in ("stop_px", "stop_vs_S", "stop_lens", "changes", "verdict_S")} if sp else None)
                                     for t, sp in I["spec_stops"].items()},
                           "off_dates": I["spec_off"], "off_scan_sessions": SPEC_OFF_SESS,
                           "note": "规格综合与 1.4 × 200 日均线规则只作参考，不决定停卖与是否偏贵"},
        "user_scenario_anchor": {"rule": USER_ANCHOR_SRC + f"：用户 09-28 口径合理区间 [{1 - V.USER_BAND:.2f}F, {1 + V.USER_BAND:.2f}F]，高估 ⇒ {1 + V.USER_BAND:.2f}F < 09-25 价；锚取上沿 {1 + V.USER_BAND:.2f}F 的上界",
                                 "sensitivity_anchor_F": user_sens},
        "expiry_review": xrev,
        "fair_range_check": meta,
        "runtime_pointer": "cc14.sell.data.use_refresh()：只在重算价格表的定价器时临时指向刷新目录，退出恢复；不改 cc14 文件",
        "inputs": {rel(f): sha256(f) for f in input_files()},
        "code": {rel(f): sha256(f) for f in code_files()},
        "outputs": {rel(p): sha256(p) for p in outs.values()},
        "network": "无（只读本地文件）",
    }
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return {"recs": recs, "mgmt": mgmt, "sched": sched, "prin": prin, "ptab": ptab, "manifest": man, **X}


def parse_spots(arg: str) -> dict:
    out = {}
    for part in arg.split(","):
        k, v = part.split("=")
        out[k.strip().upper()] = float(v)
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--reprice", help="T=SPOT[,T=SPOT...]：按实时现价与你的 ±10% 口径给当日停止价与推荐腿的挂单，不写文件；须同时给 --asof")
    ap.add_argument("--asof", help=f"下单日 YYYY-MM-DD（{ASOF_S} 之后的交易日）：剩余期限从该日起算；规格综合参考行的 200 日均线按该日重算")
    ap.add_argument("--pt", help="T=平均目标价[,...]（可选）：当日的平均分析师目标价（报价），替换用户口径分析师家族的 F4，重算合理中点与停止价")
    ap.add_argument("--ptmed", help="T=目标价中位数[,...]（可选）：当日的分析师目标价中位数（报价），替换分析师家族的 F5")
    ap.add_argument("--sma", help="T=SMA200[,...]（可选，只进入规格综合参考行）：券商显示的当日 200 日均线（报价）")
    ap.add_argument("--ntm", help="T=增速[,...]（可选，只进入规格综合参考行，小数，如 0.75）：当日一致预期 NTM 营收增速（V2）")
    ap.add_argument("--gcons", help="T=增速[,...]（可选，只进入规格综合参考行，小数）：当日 V3 的一致预期增速（TTM 到 FY1 年复合）")
    a = ap.parse_args(argv)
    if a.reprice:
        if not a.asof:
            ap.error("--reprice 须同时给 --asof（下单日：剩余期限从该日起算）")
        try:
            opt = lambda x: parse_spots(x) if x else None  # noqa: E731
            print(reprice(parse_spots(a.reprice), a.asof, opt(a.sma), opt(a.pt), opt(a.gcons), opt(a.ntm), opt(a.ptmed)))
        except ValueError as e:
            ap.error(str(e))
        return
    res = run()
    r = res["recs"]
    cols = ["scenario", "ticker", "status", "contract", "contracts_20", "contracts_30", "limit_start", "step", "limit_lowest", "floor", "fill_status"]
    print(r[[c for c in cols if c in r.columns]].to_string(index=False))
    print(f"written: {rel(OUT)}")


if __name__ == "__main__":
    main()
