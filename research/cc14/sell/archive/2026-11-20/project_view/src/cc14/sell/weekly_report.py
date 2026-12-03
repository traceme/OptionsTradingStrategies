"""从本期与已存档上一期 CSV 生成简洁周更对照，不手填估值数字。"""
from pathlib import Path
import sys
import numpy as np
import pandas as pd
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from cc14.sell.data import ASOF, PREV_ASOF
S = ROOT / 'research/cc14/sell'


def main():
    cur = pd.read_csv(S / 'user_band/user_band.csv').set_index('ticker')
    old = pd.read_csv(S / 'archive' / str(PREV_ASOF.date()) / 'user_band/user_band.csv').set_index('ticker')
    cards = pd.read_csv(S / 'cards/cards_data.csv').set_index('ticker')
    f = pd.read_csv(ROOT / 'data/cc14/valuation/snapshot.csv').set_index('ticker')
    qc = pd.read_csv(S / 'data/chain_qc.csv').set_index('ticker')
    final_path = S / f'cards/weekly_{ASOF.date()}/summary.csv'
    final = pd.read_csv(final_path).set_index('ticker') if final_path.exists() else None
    rows = []
    for t, r in cur.iterrows():
        p = old.loc[t]
        action = final.loc[t, 'status'] if final is not None else (cards.loc[t, 'status'] if t in cards.index else '不卖新备兑')
        if qc.loc[t, 'status'] == 'missing_current_quote':
            action += '；期权报价缺失'
        rows.append(dict(ticker=t, asof=str(ASOF.date()), prev_asof=str(PREV_ASOF.date()),
            price_quote=r.price_quote, price_val=r.price_val, fair_mid=r.fair_mid, over=r.over,
            verdict=r.verdict, action=action, ttm_end=f.loc[t, 'ttm_end'],
            prev_fair_mid=p.fair_mid, prev_over=p.over, prev_verdict=p.verdict,
            price_change=r.price_quote/p.price_quote-1,
            over_change_price=r.price_val/p.fair_mid-p.price_val/p.fair_mid,
            over_change_valuation=r.price_val/r.fair_mid-r.price_val/p.fair_mid,
            source=r.source, method_changed=str(r.source) != str(p.source)))
    df = pd.DataFrame(rows)
    if not np.allclose(df.over-df.prev_over, df.over_change_price+df.over_change_valuation):
        raise ValueError('偏离变化分解不闭合')
    df.to_csv(S / 'weekly_summary.csv', index=False)
    lines = ['# 本周备兑行动摘要', '', f'价格基准：{ASOF.date()} 常规交易收盘；对比上次发布期：{PREV_ASOF.date()}。财报和公告以本轮取得的最新披露为准，不能将收盘后信息视作收盘前已知。',
             '', '**最终执行研究口径见 [本周行动卡说明](ACTION_CARD.md)。** 下表的单一中点仅用于通用估值变化分解；六只专项分别采用现金流和中期营业利润倍数两法，不把通用中点替代双方法筛选。“本周行动”取最终卡片，可能与通用诊断判定不同。',
             '', '## 1. 全部公司通用诊断与最终行动', '',
             '| 公司 | 美股收盘 | 估值用价 | 合理中点 | 偏离 | 判定 | 本周行动 | 最新财季末 |',
             '|---|---:|---:|---:|---:|---|---|---|']
    for r in df.itertuples():
        lines.append(f'| {r.ticker} | {r.price_quote:.2f} | {r.price_val:.2f} | {r.fair_mid:.2f} | {r.over:+.1%} | {r.verdict} | {r.action} | {r.ttm_end} |')
    lines += ['', '## 2. 与上次发布期的变化', '',
              '“价格影响”保持上期合理中点不变，只更新估值用价；“估值影响”再更新财报、预期、同业和模型主值。二者相加等于高估幅度变化，单位为百分点；这不是对单一新闻的因果归因。', '',
              '| 公司 | 上期合理中点 | 本期合理中点 | 上期判定 | 本期判定 | 价格影响 | 估值影响 |',
              '|---|---:|---:|---|---|---:|---:|']
    for r in df.itertuples():
        lines.append(f'| {r.ticker} | {r.prev_fair_mid:.2f} | {r.fair_mid:.2f} | {r.prev_verdict} | {r.verdict} | {r.over_change_price*100:+.1f} | {r.over_change_valuation*100:+.1f} |')
    lines += ['', '## 3. 口径与执行限制', '',
              '- 偏贵是选约入口，不等于可以立即成交。标为“先等待”的名字，候选底价高于当前市场卖价；等待报价改善，不为收权利金而突破底价。',
              '- NBIS 继续采用资本存量与融资压力专项基准值；CRWV 继续采用营业利润倍数与未来融资桥主区间中点。没有重新切回通用模型；两者均为条件估值。',
              '- TSM 的估值用价为台股折算价，不含美股存托凭证溢价；合约、权利金和执行价格仍用美股报价。',
              '- 本期 Cboe 接口访问失败，改用雅虎财经周末公开快照；FORM、HBM 也已重新取得。来源未提供逐档买卖报价时间，采集时间不冒充报价时间；所有候选须在开盘后复核。与上期源不同，波动率或价差变化不能全归因于市场。',
              '- NVDA 已接入本周新业绩稿而非停留在旧季度；临时管理层、独立委员会调查及未审计报表增加不确定性，低估分类不是无风险判断。',
              '- 财报日期未获公司确认的仍标“估”。外部来源的访问失败保留在采集记录，不声称资料全部取得。',
              '- FORM 通用预期数据的财年末与公司披露差一个日历日；深度复核主值采用公司实际财年末。ENTG 债务面值与账面值、FORM 非经营资产扣除属于备选口径，不是财报漏记；差异详见数据审计。',
              '- 实盘股数必须核对执行账户；历史机构申报只作研究股数，MXL 采用用户另告知的持仓。行权价须经交易系统认可；下单前重算报价、容量与底价。本研究未下单。',
              '', '## 4. 文件', '',
              f'- 最终行动卡：`research/cc14/sell/cards/cards_{ASOF.date()}-final.png`；逐项文字与底稿：`research/cc14/sell/ACTION_CARD.md`。',
              '- 通用选约与管理规则：`research/CC14_SELL_PLAN.md`；六只最终行动以双方法修订卡为准。',
              f'- 专项采用值：`research/cc14/sell/special/{ASOF.date()}/REPORT.md`',
              '- 财务审计：`research/cc14/sell/recheck/data_audit/comparison.csv`',
              '- 数字底稿：`research/cc14/sell/weekly_summary.csv`；表格由根数字核查入口逐格对账。',
              '- 最终交付重建：`bash src/cc14/sell/run_week.sh finalize`；完整上游复算在项目副本进行，不能改写已封存专项的输入。总核查：`bash src/run_all_verify.sh --quick`。']
    (S / 'WEEKLY_UPDATE.md').write_text('\n'.join(lines)+'\n')
    print(df[['ticker','verdict','action']].to_string(index=False))


if __name__ == '__main__':
    main()
