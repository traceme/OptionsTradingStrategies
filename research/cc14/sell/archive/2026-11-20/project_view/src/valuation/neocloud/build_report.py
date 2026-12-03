"""从结果 CSV 生成中文报告与数字登记，不手填模型输出。"""
from __future__ import annotations
import csv
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/neocloud_2026-11-12'
LABEL={'bear':'悲观压力','base':'基准','bull':'乐观压力'}


def read(name):
    with (BASE/name).open() as f: return list(csv.DictReader(f))


def num(x,n=2): return f'{float(x):,.{n}f}'
def pct(x): return f'{float(x)*100:+.1f}%'


def tables():
    v=read('valuation.csv'); sens=read('sensitivity.csv'); rev=read('reverse.csv'); facts=json.loads((BASE/'facts.json').read_text());ass=json.loads((BASE/'assumptions.json').read_text())
    out=[]
    def add(section,key,cells): out.append(dict(section=section,key=key,cells=json.dumps([str(x) for x in cells],ensure_ascii=False)))
    for r in v:
        t=r['ticker']
        if r['scenario']=='base':
            add('1',t,[t,num(r['close']),num(r['fair']),pct(r['over']),r['verdict']+'（基准条件下）'])
            add('5',t,[t,num(r['revenue_2027']),num(r['revenue_2030']),num(r['revenue_2035']),num(float(r['margin_terminal'])*100,1)+'%',num(float(r['wacc'])*100,1)+'%',num(r['net_capital_ratio']),num(float(r['dep_terminal'])*100,1)+'%'])
            add('7',t,[t,num(r['ev']),num(r['pv_explicit']),num(r['pv_terminal']),num(float(r['tv_share'])*100,1)+'%',num(r['cash']),num(r['investments']),num(r['stub_bridge']),num(r['debt_floor']),num(r['shares_m'])])
            add('9',t,[t,num(r['funding_gap']),r['funding_peak_year'],num(r['equity_raise_stress_fair']),num(r['stop_new_calls'])])
        add('6',t+' '+LABEL[r['scenario']],[t+' '+LABEL[r['scenario']],num(r['fair']),num(r['ev']),num(r['cumulative_fcff_through_2028']),num(float(r['terminal_fcf_margin'])*100,1)+'%'])
    for t,f in facts.items():
        add('3',t,[t,num(f['revenue_q3'],3),num(f['revenue_ytd'],3),num(f['cash'],3),num(f['debt_book'],3),num(f['ppe'],3),num(f['cfo_ytd'],3),num(-f['capex_cash_ytd'],3),num(f['dr'],3),num(f['ar'],3)])
    n=facts['NBIS'];c=facts['CRWV']
    add('4','NBIS',[ 'NBIS',num(n['revenue_2027_guidance_low'],1)+'–'+num(n['revenue_2027_guidance_high'],1),num(n['capex_2027_guidance_low'],1)+'–'+num(n['capex_2027_guidance_high'],1),'以上为次年指引'])
    add('4','CRWV',['CRWV',num(c['revenue_2026_guidance_low'],1)+'–'+num(c['revenue_2026_guidance_high'],1),num(c['capex_2026_guidance_low'],1)+'–'+num(c['capex_2026_guidance_high'],1),'以上为当年指引；次年模型值是研究假设'])
    for i,r in enumerate(sens):
        key=r['ticker']+' '+str(i)
        if r['kind']=='grid': add('8',key,[key,num(float(r['wacc'])*100,1)+'%',num(r['net_capital_ratio']),num(r['fair']),r['verdict']])
        else:
            names={'no_capex_holiday':'不允许投资低于折旧','zero_terminal_growth':'长期增长归零','remove_warrants':'权证已全部含于普通股','book_debt':'取消未发生的本金累增','remove_capped_calls':'不计封顶反稀释收益','capex_q4_high':'本季投资取压力高端'}
            add('10',key,[key,names[r['kind']],num(r['fair']),r['verdict']])
    for r in rev:
        add('11',r['ticker'],[r['ticker'],num(r['market_implied_ev']),num(r['market_ev_to_2027_revenue']),num(r['implied_revenue_2030']),num(r['scale'],3),num(r['implied_net_capital_ratio'],3),pct(r['capital_ratio_change'])])
    for r in read('projections.csv'):
        if r['scenario']=='base' and int(r['year'])<=2033:
            key=r['ticker']+' '+r['year']
            add('12',key,[key]+[num(r[k]) for k in ['revenue','ebitda','dep','capex','delta_nwc','delta_dr','fcff']])
    return out


HEADERS={
'1':['公司','收盘价','基准每股估值','现价相对基准','条件评级'],
'3':['公司','当季收入','年初至今收入','不受限现金','账面有息债','净固定资产','年初至今经营现金流','年初至今现金设备投入','递延收入','应收账款'],
'4':['公司','收入指引','资本开支指引','期间及性质'],
'5':['公司','次年收入','2030收入','2035收入','成熟经营利润率＊','贴现率','净资本／次年收入','成熟净资本耗损率'],
'6':['公司／情景','每股估值','经营企业价值','截至2028累计自由现金流','终值年现金流率'],
'7':['公司','经营企业价值','显式期现值','终值现值','终值占比','现金及证券','非经营投资净额','期中桥接','债务底值＊','基础经济股数（百万）'],
'8':['公司／试验行','贴现率','净资本／次年收入','每股估值','条件评级'],
'9':['公司','外部融资缺口下限＊','缺口峰值年','折价增发压力估值','机械高估阈值＊'],
'10':['公司／试验行','单项压力或边界','每股估值','条件评级'],
'11':['公司','现价隐含经营企业价值','隐含次年收入倍数','匹配现价所需2030收入＊','后续收入倍率＊','匹配现价所需资本比率＊','资本比率相对基准变化'],
'12':['公司／年度','收入','折旧前经营利润＊','经济折旧','资本开支','净营运占款增加','客户预付款负债增加','企业自由现金流']}

TEXT={
'1':('结论：可以估值，但不能把基准数当成精确目标价', '''本次完成两家公司的独立条件估值，不再依赖通用同业自由现金流率。行情基准为 **2026-11-12 收盘**，财务基准为 **2026-09-30**；晚于季末的公司公告已纳入。

**本报告的基准值不是分析师一致预期，不是概率中位数，也不是悲观和乐观的平均。** 统一金额单位为十亿美元，每股价格为美元。

NBIS：基准条件下偏便宜，不能因为它的期权权利金高就归入“高估才卖”的名单。

CRWV：基准条件下偏贵，可作为估值驱动备兑策略的观察候选；但资本效率改善即可改变结论，尚不能把这个单点当作稳健行权价。'''),
'2':('为何不能沿用旧行动卡估值','''旧通用模型给两家公司套用高自由现金流率，没有逐年显式扣除大额扩张投资和设备更新；NBIS 股数还存在跨期口径问题。新模型用自身资产负债表、投入与收入路径、客户预付款及稀释索偿，不与软件或芯片公司机械混合。

这次不是修饰旧结果，也未覆写旧报告。旧行动卡中 NBIS、CRWV 的通用估值不应继续作为最新专项结论使用；其他公司没有在本次重估。'''),
'3':('最新财务起点：高增长不等于股东现金流','''来源为公司业绩公告和 SEC 披露，逐项原文见 evidence.json。表内债务为账面值，股权桥使用的本金底值另见后表。受限现金不计作股东可自由支配资金。

注意：递延收入可能对应已开票但未到账的预付款，必须连同应收账款看；经营现金流中的预收款不是额外利润。'''),
'4':('哪些是公司指引，哪些不是','''NBIS 的次年收入和投资区间有公司指引支撑。CRWV 次年收入、投资以及两家公司更远期收入均为研究假设，不冒充公司正式指引。NBIS 当季一次性资产轻型收入不被重复年化。

CRWV 现金设备购买、供应商融资形成的资产、全年投资指引不是同一口径；本季模型投资单独设区间，不能用全年指引减现金流量表支出来伪造精确的剩余预算。'''),
'5':('基准情景：真正决定估值的假设','''＊经营利润率已经扣除股权薪酬与经营租金，尚未扣除经济折旧，不是自由现金流率。

资本比率是维持下一年度收入所需的**净生产资本**，不是设备原值。耗损率作用于净资本，不可直接等同于 GPU 的会计寿命。当前投资前置，基准模型允许随后消耗超前投产的资本存量、暂时降低投入；这是需要验证的经济假设，不是公司承诺。

贴现率是研究要求回报率，未冒称用最新市场参数精确估计的资本成本。完整逐年收入、利润率、税率、预付款和投资假设见 assumptions.json。'''),
'6':('三种情景：压力边界，不是可信区间','''悲观情景中的零，表示该经营路径下价值不足以覆盖资本索偿；**不是断言股票会归零**，也未给有限责任期权、重组权利或停建选择权单独定价。

乐观值要求高增长、较强的资产效率、较长经济寿命与较低贴现率同时实现，因此不是目标价，不宜与悲观值平均。跨度很大本身就是模型风险的证据，不应隐藏。'''),
'7':('股权桥：不能把融资当作盈利','''＊债务底值含到期本金；NBIS 计入本金累增，CRWV 计入融资租赁及应计未付利息，不扣已在租金费用中的经营租赁。设备应付在营运资本路径中支付，不再重复加进债务。价内可转债会改变索偿，不能直接用表中债务底值机械算最终股价。

可转债采用分段内在价值近似，同步调整股份索偿和债务；CRWV 同时计封顶反稀释收益，未做完整期限期权定价。NBIS 预融资权证按此前未行权状态保守保留；最新是否已部分包含于普通股的边界在单项敏感性中披露，不假装已核实。

股权桥包含季末至行情日的估算现金消耗及利息；这不是实时现金余额。未提款贷款额度和积压合同不作为额外现金加价。'''),
'8':('估值是否稳健：只改变贴现率与资本效率','''其余基准假设完全不变。这个网格不是情景概率分布；不能把其中“偏贵”的行数当作偏贵概率。两家均出现评级翻转，因此结论不具备跨假设稳健性。'''),
'9':('融资压力与备兑行动含义','''＊资金缺口自财务季末起计算，包含既有债利息和最低运营现金，但不含新增融资利息、融资费用和偿还到期本金，故只是下限，不是完整融资计划，也不是全部必须增发的金额。

“折价增发压力”是假设整个缺口立即通过相对公允价折价发行筹集，扣除向新股东转移的价值；不再把已经进入自由现金流的投资重复扣减。它是极端资金来源压力，不是对管理层融资安排的预测。

＊机械高估阈值只是基准估值乘以用户既定的高估界线。**不是行权价，不是最新委托价，不能凭此直接下单。** 本次没有新期权链，故不给具体到期日、行权价、权利金或张数。

备兑研究建议：NBIS 不因本次估值新增到高估卖出名单；CRWV 进入条件观察名单，先确认能接受的减仓价，再以最新可成交报价选约。保留用户原有覆盖比例与期限，不改全局规则。'''),
'10':('单项边界：哪些问题尚未被市场数据解决','''“不允许投资低于折旧”取消消耗超前投资存量的好处；“长期增长归零”同时改变后段收入及终值增长，其他条件不变。

NBIS 权证和债务累增边界主要揭示资本结构近似的影响；CRWV 不计封顶交易的差异取决于股价是否达到转换区间，基准相同并不等于封顶交易没有价值。'''),
'11':('反向估值：现价需要相信什么','''＊两组反推各自独立：收入反推固定次年收入、早期投资和其余基准参数，只缩放更远期收入；资本效率反推固定全部收入路径和其他基准参数，只改变净资本／收入比率。二者不是同时需要满足的条件。

相比争论单一目标价，投资判断应集中在：合同能否转成所需收入、设备更新后的资本效率能否达到要求、资金缺口能否按可承受条件填补。'''),
'12':('逐年现金流：把资本开支下降与预付款释放明示出来','''＊最后一个季度一行仅包含该季度，其他行为全年；折旧前经营利润已经扣除股权薪酬。金额未折现、融资前。

资本开支为零不代表设备永远无需更新，而是模型假设此前投入形成了过剩资本、当年靠存量供给。这个假设不应藏在估值公式中，取消它的影响已在单项压力表报告。预付款正流入与以后履约消耗均已计入；并非把同一笔预付款永久资本化。''')}


def main():
    ts=tables()
    with (BASE/'report_tables.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=['section','key','cells']);w.writeheader();w.writerows(ts)
    parts=['# NBIS／CRWV 专项估值研究\n\n生成日期：2026-11-13。研究用途，不是下单指令。\n\n> **CRWV 主结论已修订（2026-11-13）**：本报告及原补充卡中的 CRWV 主估值停止采用，原文和数字仅保留为历史记录。当前请读 [CRWV 替代方法重估](../crwv_alt_2026-11-13/REPORT.md) 及其 [修订卡](../crwv_alt_2026-11-13/valuation_card.png)。NBIS 未在此次重估，不能视为获得新的验证。']
    for sec,(title,text) in TEXT.items():
        parts.append(f'## {sec}. {title}\n\n{text}')
        if sec in HEADERS:
            h=HEADERS[sec]
            table='| '+' | '.join(h)+' |\n| '+' | '.join(['---']*len(h))+' |\n'
            table+='\n'.join('| '+' | '.join(json.loads(r['cells']))+' |' for r in ts if r['section']==sec)
            parts.append(table)
    f=json.loads((BASE/'facts.json').read_text())
    # 额外财务风险作为单独 CSV 表进入相同核查链。
    extra=[dict(section='13',key='CRWV',cells=json.dumps(['CRWV',num(f['CRWV']['debt_due_2027']),num(f['CRWV']['prepayments_3m_outlook'])],ensure_ascii=False))]
    # 这两项不与前面增长融资缺口简单相加；客户预付款已经在经营现金流场景中处理。
    parts.append('## 13. 仍需盯住的披露与使用限制\n\n- CRWV 的次年到期本金与近期预付款预期见下表；到期资金还需考虑再融资，不能把未发生的预付款当作现在的自由现金。\n- NBIS 最新认股权证逐笔行权状态、全部可转债的季度底层余额和新贷款提款状态仍未完全拆开；本研究用保守处理及边界估值，而不是填入零。\n- 按年度平均折旧与净资本建模，未模拟逐台 GPU、合同违约、客户集中、折旧税法差异、机房租金台阶或每笔债的偿还路径。公司可能通过停建、转售或改合同改善压力情景，这些选择权没有另加价值。\n- 专项基准值不静默替换全局四类估值中位数。本次提供补充卡，保留旧行动卡与旧模型输出；以后周度汇总若采用专项估值，须明示口径切换。\n\n| 公司 | 次年到期本金 | 近期客户预付款预期 |\n| --- | --- | --- |\n| '+' | '.join(json.loads(extra[0]['cells']))+' |')
    with (BASE/'report_tables.csv').open('a') as out:
        csv.DictWriter(out,fieldnames=['section','key','cells']).writerows(extra)
    parts.append('## 14. 来源与复算\n\n- 原始资料、抓取时间及散列：source_manifest.json；逐项摘录：evidence.json。\n- 事实：facts.csv；假设：assumptions.json；完整过程：projections.csv；情景：valuation.csv；敏感性：sensitivity.csv；反向估值：reverse.csv。\n- 完整方法与近似：METHOD.md。运行顺序：build_inputs.py → model.py → build_report.py → verify.py；脚本均在项目 src/valuation/neocloud 下，使用项目指定解释器并加隔离参数运行。\n- 构建中发现并修正了同名报表行解析：应收余额不能误取现金流变动，非经营投资不能误取当期购买金额。现按列数区分资产负债表和现金流量表，同名同列数存在冲突则报错；随后补入设备应付、经营预付及单列客户负债的滚动路径，避免漏付旧设备款或把客户资金当股东资产；收入、利润率、资本效率、贴现率情景未为匹配股价而改变。')
    manifest=json.loads((BASE/'source_manifest.json').read_text())
    for key in ['nbis_sec_results','nbis_sec_letter','crwv_results','crwv_10q','crwv_2031_terms']:
        parts.append(f"- [{key}]({manifest[key]['url']})")
    (BASE/'REPORT.md').write_text('\n\n'.join(parts)+'\n')
    print(BASE/'REPORT.md')

if __name__=='__main__': main()
