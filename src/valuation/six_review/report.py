"""从专项CSV生成报告，不手填估值数字。"""
from pathlib import Path
import csv
import json
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/valuation/six_review_2026-11-14'


def load(name):
    with (OUT/name).open() as f:return list(csv.DictReader(f))


def num(x):return '—' if x in ('',None) else f'{float(x):.2f}'

def pct(x):return '—' if x in ('',None) else f'{float(x):+.1%}'


def main():
    summary=load('summary.csv');cases=load('operating_cases.csv')
    compare={r['ticker']:r for r in load('codex_comparison.csv')}
    old={r['ticker']:r for r in load('old_weekly_values.csv')}
    facts=json.loads((OUT/'facts.json').read_text())
    a=json.loads((OUT/'assumptions.json').read_text())
    registry=[];prose=[]
    def row(section,cells):
        registry.append(dict(section=str(section),key=cells[0],cells=json.dumps(cells,ensure_ascii=False)))
        return '| '+' | '.join(cells)+' |'
    lines=['# 六只股票重新估值：最终条件判断','',
           '价格统一为2026-11-13常规收盘，研究于2026-11-14。本文取代原行动卡对这六只“均偏贵”的确定式表述；不删改原始报告和图片。',
           '**没有脱离假设的唯一客观股价。** 本次的客观性在于统一事实、可复算资本索偿、公开经营路径及反证，不是挑选一个最接近现价的模型。',
           '', '**最终研究判断：INTC、BE、TEM偏贵倾向较明确；MRVL、LITE存在实质方法分歧；TSM临界且不能稳健确认高估。** 后三只不应仅依据原卡的单点估值自动列为卖出对象。这不是将它们改判为确定便宜。',
           '现金流法的严格数值分类仍全部落在偏贵一侧，但这与“所有公司已被客观证实高估”不是一回事。没有充分依据给两个方法设权重，因此不再制造新的平均中点。',
           '', '## 1. 最终主表', '',
           '以下两列都是条件基准值：独立经营现金流法，以及同一经营路径的中期经营利润倍数法。区间只表示方法分歧，不是买卖区间或概率区间；不能把下限当保底、上限当目标。单位：美元/股，TSM为每存托单位。', '',
           '| 股票 | 美股收盘 | 估值比较价 | 现金流基准 | 盈利倍数基准 | 方法跨度 | 最终研究判断 |',
           '|---|---:|---:|---:|---:|---|---|']
    for r in summary:
        lines.append(row(1,[r['ticker'],num(r['quote_price']),num(r['comparison_price']),num(r['fair_mid']),num(r['multiple_fair']),f"{num(r['method_low'])}–{num(r['method_high'])}",r['confidence']]))
    lines += ['', '### 1.1 保留用户阈值，不偷换规则', '',
              '下表严格按比较价相对各方法基准值上下各一成分类。“主值”只是现金流法基准的字段名，不表示唯一正确价值；研究置信度另列，不把它混入分类函数。', '',
              '| 股票 | 现金流法偏离 | 现金流法分类 | 盈利倍数法分类 | 现金流基准乘一加一成 | 盈利基准乘一加一成 |',
              '|---|---:|---|---|---:|---:|']
    for r in summary:
        lines.append(row('1.1',[r['ticker'],f"{float(r['over']):+.4%}",r['verdict'],r['multiple_verdict'],num(r['stop_dcf']),num(r['stop_multiple'])]))
    lines += ['', '两列阈值只是方法诊断，不是已替换交易系统的停止价。旧行动卡与选约表保留，本专项没有把未获认可的新中点写入现行交易表。']
    lines += ['', 'TSM比较价是台股折算为每存托单位美元，不含存托凭证溢价；美股报价另列。所有区间是条件情景区间，不是统计置信区间，也不是保底价格。',
              '', '## 2. 三套方法为何不同', '',
              '| 股票 | 原四家族中点 | Codex主值 | 本次主值 | 原分类 | Codex数值分类 | 本次分类 |',
              '|---|---:|---:|---:|---|---|---|']
    for r in summary:
        t=r['ticker'];o=old[t];c=compare[t]
        lines.append(row(2,[t,num(o['fair_mid']),num(c['codex_mid']),num(r['fair_mid']),o['verdict'],c['numeric_class'],r['verdict']]))
    lines += ['', '- 原模型将不同经济含义的历史倍数、同业、简化现金流和目标价取中位数。删除一个家族即可改变部分名字的分类，不能把汇总后的精确小数当成确定价值；逐项敏感性在 `old_family_sensitivity.csv`。',
              '- Codex有现金流底稿，不是凭图片定价；但INTC主值取选定恢复情景平均，MRVL/LITE主值以并购完成为条件，TEM包含目标公司预测与交割股数代理。不同公司的区间口径也不统一。',
              '- Codex将上下各一成只作为数值分箱，再加研究判断筛选。其BE数值上仍偏贵，只是没有确认；不能把“卡片没卖”直接解释成“估值不贵”。本次不移植这一额外筛选规则。',
              '- 本次采用经营利润、现金税、资本投入、营运资金与终值再投资；所有股权薪酬须体现在经济利润率中。可转债按模型价值求资本索偿，不以今日价先确定是否转股。',
              '', '## 3. 经营情景与反证', '',
              '| 股票·情景 | 现金流价值 | 倍数法价值 | 折现率 | 稳态经济利润率 | 终值占经营价值 |',
              '|---|---:|---:|---:|---:|---:|']
    for r in cases:
        label={'bear':'联合悲观','base':'基准','bull':'联合乐观'}[r['scenario']]
        lines.append(row(3,[r['ticker']+'·'+label,num(r['fair']),num(r['multiple_fair']),pct(r['discount']),pct(r['margin_terminal']),pct(r['terminal_share'])]))
    lines += ['', '倍数法以同一条经营路径的中期营业利润资本化，并加上此前现金流；它检验终值闭合方式，不是完全独立的经营预测。两法接近也不能证明预测正确。',
              '', '## 4. 逐家公司判断', '']
    for r in summary:
        t=r['ticker']
        note=facts['companies'][t]['capital']['note']
        lines += [f'### {t}', '', a['company_notes'][t], '', r['interpretation'], '', '**资本口径：** '+note, '']
        prose.append(dict(section='4',text=note))
    lines += ['## 5. 并购和资本事项', '',
              '宣布交易不等于完成交易。本次不凭空给交割概率，不用现价反推未来交割均价；独立经营与交易完成条件分别列示，不能把并购成功价值冒充无条件现值。', '']
    for r in load('transaction_cases.csv'):
        text=f"- {r['label']}：{r['detail']}"
        lines.append(text);prose.append(dict(section='5',text=text))
    lines += ['', '## 6. 参数与复算', '',
              '所有经营增长、长期利润、投入强度及退出倍数均为研究假设，不是公司承诺。首年收入取同日预期，折现率基准与风险来源、情景扰动、资本缓冲逐项保存在 `assumptions.json`；事实与原文在 `facts.json` 和两份证据JSON。', '',
              '| 股票 | 首年收入（十亿美元） | 后续年度增长路径 | 首年经济利润率 | 终值利润率 | 再投资方法 | 中期营业利润倍数 |',
              '|---|---:|---|---:|---:|---|---:|']
    for r in summary:
        t=r['ticker'];b=a['companies'][t]['base'];f=facts['companies'][t]
        growth=' / '.join(f'{g:.1%}' for g in b['growth_after_first'])
        lines.append(row(6,[t,f"{f['revenue_ntm_bn']:.2f}",growth,f"{b['margin_first']:.1%}",f"{b['margin_terminal']:.1%}",'显式资本投入/折旧/营运资金',f"{b['exit_ebit_multiple']:.1f}"]))
    lines += ['', '- 逐期现金流：`cashflows.csv`；资本索偿残差及敏感性：`verification_checks.csv`、`sensitivity.csv`。',
              '- 一致预期市盈率只作诊断，不拿未扣股权薪酬的调整后每股利润直接当股东现金：`forward_diagnostics.csv`。',
              '- 取数及模型脚本：`src/valuation/six_review/`；生成顺序以同目录运行说明为准。',
              '- 本次只重估，不下单。估值偏贵不是合约自动通过：仍须用户认可行权价、核对执行账户实时覆盖股数及重新核实时价。原卡历史研究张数不能当成实时持仓。', '']
    lines += ['## 7. 单因素敏感性', '',
              '只改一个参数，不与高增长/高利润同时叠加。表中为现金流价值；没有把更接近现价的敏感情景换成基准。', '',
              '| 股票 | 折现率降低两百分点 | 折现率提高两百分点 | 投入率降低两百分点 | 投入率提高两百分点 | 股数增加半成 |',
              '|---|---:|---:|---:|---:|---:|']
    sens={(r['ticker'],r['test']):r for r in load('sensitivity.csv')}
    for r in summary:
        t=r['ticker'];keys=['discount_down_2pp','discount_up_2pp','capex_down_2pp','capex_up_2pp','shares_plus_5pct']
        lines.append(row(7,[t]+[num(sens[t,k]['fair']) for k in keys]))
    lines += ['', 'TSM租赁负债漏项修复仅是完整资本桥要求，不是为了将分类推过阈值。其微小越线小于合理参数扰动，不支持确定式偏贵标签。', '',
              '### 7.1 未闭环资本和盈利失败压力', '',
              'INTC税收应收款按假设时点回收，不能遗漏，也不能视为全部现款；少数股东账面值不是伙伴经济权利公允值。TEM既有税盾仅做机械上界，不把税效金额直接当税损本金。', '',
              '| 条件压力 | 现金流价值 | 盈利倍数价值 |', '|---|---:|---:|']
    stress=[('INTC','tax_receivables_zero','INTC·税收应收款不回收'),('INTC','tax_receivables_par','INTC·税收应收款全额即现款'),
            ('INTC','nci_plus_10bn','INTC·少数股东索偿增加百亿美元'),('INTC','nci_minus_10bn','INTC·少数股东索偿减少百亿美元'),
            ('TEM','no_loss_tax_offset','TEM·新增亏损不抵税'),('TEM','existing_federal_tax_shield_mechanical_upper','TEM·既有联邦税盾机械上界'),
            ('TEM','profitability_failure','TEM·始终不能实现正经济利润')]
    for t,k,label in stress:
        r=sens[t,k];lines.append(row('7.1',[label,num(r['fair']),num(r['multiple_fair'])]))
    lines += ['', '税损基准未计既有税盾，却假设预测期新增亏损可结转抵扣；法律限额/辖区尚未逐项校准，因此必须连同上述压力阅读。盈利失败压力下的零股权模型值不等于预测必然破产，也不是统计概率。', '',
              '## 8. 哪些假设才能支持当前价格', '',
              '以下是反向诊断，不是用现价校准基准。其他输入不动，分别求出支持现价的折现率或中期经营利润倍数；求解区间内无解记为空。', '',
              '| 股票 | 基准折现率 | 支持现价的折现率 | 基准营业利润倍数 | 支持现价的倍数 | 退出年度 |',
              '|---|---:|---:|---:|---:|---:|']
    for r in load('reverse_checks.csv'):
        lines.append(row(8,[r['ticker'],pct(r['base_discount']),pct(r['price_justifying_discount']),num(r['base_exit_multiple']),num(r['price_justifying_exit_multiple']),r['exit_year']]))
    lines += ['', '## 9. 能证明什么，不能证明什么', '',
              '- 现金流公式、来源指纹与转录可以核验；长期增长、要求回报率和退出倍数不能靠程序证明为真。通过核查不等于估值正确。',
              '- 折现率采用同日无风险利率加缩减后的历史股价风险暴露，是偏保守的近似全权益经营要求回报，不是精确资本结构加权成本。杠杆较高公司的现金流法可能因此偏低，必须连同敏感性阅读。',
              '- 中期倍数为研究假设，不是已观测的可比交易报价；仍扣此前现金消耗并考虑资本索偿。它与现金流法共享经营预测，不能称两份独立证据。',
              '- 初稿按业务提出分部检查；实际只用分部披露验证合并经济利润约束，没有可信费用分摊时不另造分部加总目标价。',
              '- 终值资本回报与显式期投入率之间存在稳态转换；它可能让终值现金流跳升。终值占比及原始现金流已公开，不假称实际扩产能无成本切换。',
              '- 少数股东权益、交割前现金变化、奖励归属与债券补偿未完全闭环；资本缓冲只是压力代理，不能称精确股册。',
              '- 本专项不是完整独立尽调，也没有验证全部供应商预期的并表口径。可复算不代表没有模型偏误。', '',
              '## 10. 资料和计算路径', '',
              '- 原始事实：`evidence_intc_be_tem.json`、`evidence_lite_mrvl_tsm.json`；原文定位、下载来源与文件指纹均在其中。',
              '- 逐公司核对说明：`NOTES_INTC_BE_TEM.md`、`NOTES_LITE_MRVL_TSM.md`；参考卡追溯：`codex_evidence.json`。',
              '- 自由现金流 = 经济营业利润 − 现金税 −（资本投入 − 折旧 + 新增营运资金）。股权价值由经营价值加非经营资产后，扣普通股以外资本索偿求解。',
              '- 终值以稳态税后营业利润扣除增长所需再投资；转债只取债权与转股索偿中较高者，不重复扣两次，封顶看涨仅作可核内在抵销。',
              '- 复算说明：`RUNBOOK.md`。独立核查结果：`V_status_six_review.json`。', '']
    for filename,rows in [('report_tables.csv',registry),('report_prose.csv',prose)]:
        with (OUT/filename).open('w') as handle:
            writer=csv.DictWriter(handle,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    (OUT/'REPORT.md').write_text('\n'.join(lines))
    print('wrote', (OUT/'REPORT.md').relative_to(ROOT))


if __name__=='__main__':main()
