"""NBIS 资本结构（截至 2026-09-25 的已知状态），供倍数与 DCF 共用。

来源（均为 SEC 6-K 原文，见 inputs/sec）：
  股数：2026-06-30 流通 271,855,218 股（A 238,400,165 + B 33,455,053，不含库存股）——Q2 新闻稿
        NVIDIA 预融资认股权证 21,065,936 股（行权价 $0.0001，已计入基本 EPS 股数）——Q2 中期报表 Note 14
        2026-08 以约 15.8 百万股 A 类股置换 2029/2031 年可转债各 $400M 原始本金——2026-08-24 6-K
        2026-06-30 之后的 ATM 增发：数据不可得（Q3 报告尚未发布），未计入
  可转债：原始本金、转换价、到期累计本金比例——Q2 中期报表 Note 12 与各期定价公告（6-K）
  有担保借款 $775M（2026-07，SOFR+250，2030-10 到期）——2026-07-17 6-K
  递延收入（客户预付款）2026-06-30：流动 979.4 + 非流动 4,995.8——Q2 新闻稿资产负债表
"""
from __future__ import annotations

from dataclasses import dataclass

SHARES_0630 = 271_855_218
NVDA_WARRANT = 21_065_936
EXCHANGE_SHARES_AUG = 15_800_000        # "approximately 15.8 million"
UNVESTED_EIGEN = 2_743_655              # 未归属、不计入 EPS 股数；估值上按已发行计（保守）
CASH_0630 = 8_042.1                     # 百万美元，不含受限现金 1,056.0
RESTRICTED_CASH_0630 = 1_056.0
DEFERRED_REV_0630 = 979.4 + 4_995.8
DEBT_CARRYING_0630 = 46.7 + 8_499.0     # 流动 + 非流动
EQUITY_INV_0630 = 1_606.7 + 13.8        # 非上市股权投资 + 权益法投资（ClickHouse、Toloka 等，账面值）


@dataclass
class Note:
    name: str
    original_m: float        # 原始本金（百万美元）
    accrete_to: float        # 到期累计本金 / 原始本金
    conv_price: float        # 初始转换价（按原始本金计）
    carrying_0630_m: float   # 2026-06-30 账面值（新发行的取面值近似）
    coupon: float
    maturity: str

    @property
    def shares(self) -> float:
        return self.original_m * 1e6 / self.conv_price


# 2029/2031（2025-06 发行，各 $500M，转换率 19.4363 股/千元）：2026-08 各置换 $400M 后剩 $100M
_CR_JUN25 = 1000 / 19.4363
NOTES = [
    Note("2.00% 2029（剩余）", 100.0, 1.20, _CR_JUN25, 504.1 * 100 / 500, 0.02, "2029-06"),
    Note("3.00% 2031（剩余）", 100.0, 1.25, _CR_JUN25, 498.4 * 100 / 500, 0.03, "2031-06"),
    Note("1.00% 2030-09", 1_581.25, 1.15, 1000 / 7.2072, 1_588.2, 0.01, "2030-09"),
    Note("2.75% 2032-09", 1_581.25, 1.15, 1000 / 7.2072, 1_575.0, 0.0275, "2032-09"),
    Note("1.25% 2031-03", 2_587.5, 1.20, 1000 / 5.4579, 2_588.6, 0.0125, "2031-03"),
    Note("2.625% 2033-03", 1_750.0, 1.20, 1000 / 5.546, 1_744.7, 0.02625, "2033-03"),
    Note("0.50% 2030-08", 3_450.0, 1.10, 1000 / 3.1902, 3_450.0, 0.005, "2030-08"),
    Note("4.50% 2034-08", 2_300.0, 1.25, 1000 / 3.0802, 2_300.0, 0.045, "2034-08"),
]
SECURED_DEBT_M = 775.0
OTHER_DEBT_0630_M = DEBT_CARRYING_0630 - 8_499.0     # 可转债以外的债务（流动部分等）
NEW_FIN_NET_M = 3_450 + 2_300 + 775 - 0.013 * 5_750  # 6/30 之后新增融资的现金（发行费按约 1.3% 近似）


def basic_shares() -> float:
    """经济意义上的基本股数：6/30 流通 + NVIDIA 预融资认股权证 + 8 月置换股 + 未归属 Eigen 股。"""
    return SHARES_0630 + NVDA_WARRANT + EXCHANGE_SHARES_AUG + UNVESTED_EIGEN


def diluted(price: float) -> dict:
    """在给定股价下，价内可转债按"已转换"处理（加股、减债），价外按到期累计本金折算的账面值计债务。"""
    add_shares, conv_debt, itm = 0.0, 0.0, []
    for n in NOTES:
        if price > n.conv_price:
            add_shares += n.shares
            itm.append(n.name)
        else:
            conv_debt += n.carrying_0630_m
    return {"shares": basic_shares() + add_shares, "convertible_debt_m": conv_debt,
            "other_debt_m": OTHER_DEBT_0630_M + SECURED_DEBT_M, "itm_notes": itm, "added_shares": add_shares}
