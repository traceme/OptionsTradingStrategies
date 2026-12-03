"""生成 CRWV 重估报告和补充卡；正文数字来自结果表。"""
import csv
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'research/valuation/crwv_alt_2026-11-13'
OLD=ROOT/'research/valuation/neocloud_2026-11-12'
LABEL={'bear':'保守经营／融资压力','base':'基准经营','bull':'积极经营'}


def read(name):
 with (BASE/name).open() as f:return list(csv.DictReader(f))
def n(x,d=2):return f'{float(x):,.{d}f}'
def pct(x):return f'{float(x)*100:.1f}%'


def tables():
 rows=[]
 def add(sec,key,cells):rows.append(dict(section=str(sec),key=key,cells=json.dumps([str(x) for x in cells],ensure_ascii=False)))
 s=read('summary.csv')[0];f=json.loads((BASE/'facts.json').read_text());a=json.loads((BASE/'assumptions.json').read_text())
 add(1,'CRWV',['CRWV',n(s['close']),n(s['low'])+'–'+n(s['high']),n(s['midpoint']),f"{float(s['over']):+.1%}",s['verdict']])
 with (OLD/'valuation.csv').open() as h:old=next(r for r in csv.DictReader(h) if r['ticker']=='CRWV' and r['scenario']=='base')
 add(2,'旧主值（停止采用）',['旧主值（停止采用）',n(old['fair']),'长期净生产资本现金流模型'])
 add(3,'公司披露',['公司披露',n(f['rpo']),n(float(s['rpo_next24'])),n(f['renewal_2027_annual']),n(f['renewal_combined_annual'])])
 for r in read('scenarios.csv'):
  key=LABEL[r['scenario']]
  add(4,key,[key,n(r['revenue']),pct(r['adj_ebit_margin']),n(r['sbc']),n(r['ebit']),n(r['ebitda']),n(r['ppe_additions']),n(r['interest']),n(r['net_debt_floor_exit']),n(r['fair'])])
 for r in read('main_valuation.csv'):
  key=n(r['ebit_multiple'],0)+'倍'
  add(5,key,[key,n(r['ebit']),n(r['exit_ev']),n(r['net_debt_floor_exit']),n(r['shares_m']),n(r['exit_price']),n(r['fair'])])
 for r in read('ebitda_check.csv'):
  key=n(r['multiple'],1)+'倍'
  add(6,key,[key,n(r['historical_multiple'],0),pct(r['retained_fraction']),n(r['exit_ev']),n(r['fair'])])
 for r in read('nav.csv'):
  add(7,r['case'],[r['case'],pct(r['ppe_recovery']),pct(r['ar_recovery']),n(r['tangible_equity']),n(r['per_share'])])
 for r in read('renewal.csv'):
  add(8,LABEL[r['scenario']],[LABEL[r['scenario']],pct(r['realization']),r['service_years'],n(r['pv']),n(r['per_basic_economic_share'])])
 for r in read('financing_stress.csv'):
  add(9,r['case'],[r['case'],n(r['new_equity']),n(r['net_debt_floor_exit']),n(r['shares_m']),n(r['fair'])])
 for i,r in enumerate(read('sensitivity.csv')):
  key='组合 '+str(i+1)
  add(10,key,[key,pct(r['adj_ebit_margin']),n(r['multiple'],0),n(r['fair']),r['verdict']])
 add(11,'当前价格的经营要求',['当前价格的经营要求',pct(s['q4_guided_adj_margin']),pct(s['implied_adj_ebit_margin']),n(s['premium_boundary']),n(s['low_boundary'])])
 q=read('q4_bridge.csv')[0];b=next(r for r in read('scenarios.csv') if r['scenario']=='base')
 add(12,'季度桥接',['季度桥接',n(q['deployed_capex']),n(q['ppe_additions']),n(q['interest']),n(q['funding_gap'])])
 add(12,'次年融资',['次年融资',n(b['deployment_capex']),n(b['ppe_additions']),n(b['interest']),n(b['funding_2027'])])
 for label,value,unit,kind in [
  ('全年收入指引中点',n(a['q4']['revenue_full_year']),'十亿美元','公司当年指引'),
  ('全年调整后营业利润指引中点',n(a['q4']['adj_operating_income_full_year'],3),'十亿美元','公司当年指引'),
  ('季度利息指引中点',n(a['q4']['interest']),'十亿美元','公司当季指引'),
  ('基准股权要求回报率',pct(a['scenarios']['base']['equity_discount_rate']),'每年','研究假设'),
  ('基准新增借款利率',pct(a['scenarios']['base']['new_debt_rate']),'每年','研究假设'),
  ('基准股权薪酬比例',pct(a['scenarios']['base']['sbc_margin']),'占收入','研究假设，现金等价成本'),
  ('基准客户预付款净增',n(a['scenarios']['base']['net_prepayments']),'十亿美元','研究假设，非毛收款'),
  ('基准营运资金净占用增加',n(a['scenarios']['base']['nwc_increase']),'十亿美元','研究假设，含经营应付净变化'),
  ('季度客户预付款净增',n(a['q4']['net_customer_prepayments']),'十亿美元','研究假设，非毛收款'),
  ('新增股权资金压力',n(a['equity_raise_stress']['proceeds']),'十亿美元','研究假设'),
  ('新增股权发行折价',pct(a['equity_raise_stress']['discount_to_current_quote']),'相对现价','仅用于增发压力'),
  ('所得税率',pct(a['tax_rate']),'正税前利润','研究假设，不加亏损税盾')]:
  add(14,label,[label,value,unit,kind])
 return rows

HEAD={1:['公司','收盘价','主估值区间','区间中点','现价相对中点','条件判断'],2:['项目','每股美元','状态'],
3:['来源','未履约合同总额','后续两年预计确认收入','次年续租年化收入机会','含再下一年累计续租年化机会'],
4:['经营情景','收入','调整后营业利润率','股权薪酬成本','扣薪酬后营业利润','扣薪酬后折旧前利润','新增固定资产','利息','年末净债务底值','折回今日股价'],
5:['营业利润倍数','扣薪酬后营业利润','年末企业价值','年末净债务底值','经济股数（百万）','年末股价','折回今日股价'],
6:['折旧前利润倍数','历史参照倍数','保留比例','年末企业价值','折回今日股价'],
7:['资产情景','设备价值／账面','应收回收率','调整后有形权益','每股残值'],
8:['续租情景','收入实现比例','服务年限','批次现金流现值','每经济股对应价值＊'],
9:['融资压力','新增股权资金','年末净债务底值','经济股数（百万）','折回今日股价'],
10:['组合','调整后营业利润率','营业利润倍数','折回今日股价','条件判断'],
11:['反推','当季指引隐含调整后营业利润率','现价要求次年调整后营业利润率','机械偏贵边界','机械偏便宜边界'],
12:['期间','投产资本开支','新增固定资产','现金利息近似','净融资负担增加']}

TEXT={
1:('修订结论：原主估值撤回，改用盈利倍数与融资桥', '''用户要求重新用其他估值方法。本报告停止将上一版 CRWV 的长期现金流单点作为主合理价；不是因为它远离现价就判错，而是其长期再投资与设备资本效率缺少足够事实约束。

**本次主方法：次年营业利润倍数 → 扣次年净债务 → 股权价值折回今日。** 折旧前利润、资产净值及续租批次分别校验，绝不把相关方法机械平均。

行情采用 **2026-11-12 收盘**，估值计算日期为 **2026-11-13**。财务金额单位为十亿美元、股价为美元。以下区间是给定经营与融资假设下的倍数区间，不是统计置信区间、股价底线或承诺收益。'''),
2:('为什么撤回旧主值：算术通过不等于模型适用', '''旧模型把净生产资本与未来收入绑定，再用固定耗损规则推长期投资。对于债务很高的企业，经营价值的较小变化会放大成股东价值的巨大变化；这样的单点不应成为卡片中心的“合理价”。

本次读到更具体的公司原文：首轮长期合同结束时，相关资产层债务偿清，设备仍可续租；老设备的账面折旧也不等于其收入能力消失。旧模型没有据设备批次对这些关系校准。不能简单说旧模型完全没有增长或续租收入，而应说其**资本需求路径没有得到充分验证**。

此外，公司披露的资本开支定义是新增固定资产（含融资租赁）减在建工程变化，不是现金购买设备金额。旧情景对未来现金投资的假定不能被这项指引直接证明。

旧报告和图片保留为历史记录；本报告替代其中 CRWV 的主判断，不重估或重新验证 NBIS。'''),
3:('新取得的公司证据：合同和已偿债设备', '''来源：公司最新季报、公司电话会原文及业绩演示材料。未履约合同总额不是现金，更不是股权价值。

续租数据是公司按当前定价描述的年化机会，不代表全部已经锁定，不代表整年均有收入，也不代表每年可以永久复制。后续批次的金额是累计机会减去先到期批次，不能把两者相加重复计入。

这些证据支持“旧设备还有后续经济价值”，但不能证明无限寿命或零维护成本。'''),
4:('盈利与资金情景：哪些是假设', '''次年收入、利润率、股权薪酬比例、在建工程变化及新增借款利率均为研究假设，不是公司正式次年收入指引。基准收入受到当前退出收入水平与合同转化节奏约束，但不能据此称为确定值。

调整后营业利润再扣股权薪酬作为经济报酬成本；不在未来股数中第二次扣同一项报酬。现存期权／认股权证按保守全额股数计。营业利润已含折旧，折旧前利润不等于自由现金流。

保守情景为零表示该经营及融资路径下普通股剩余价值不足，未计重组／停建选择权，不是股价归零预测。'''),
5:('主估值：营业利润倍数', '''历史倍数来源是公开代理材料中 Moelis 针对 CoreWeave 的分析，估值观察时点属于上一年度夏季。**不是当前同业实时倍数，也不把历史投行价格拿来当新结论。** 本次把公开区间用于退出估值情景，并先扣股权薪酬、再折现，因此比直接使用调整后指标更保守。

基准模型按次年年末估经营价值，扣的是包含新增投资融资后的净债务底值，而非今天的旧净债务。未来新增利息迭代计入。可转债按债务底值与转换权益较高者处理，封顶反稀释安排同步抵减，避免重复扣债与加股。

主区间中点仅作用户既定估值口径的工作锚，不表示中点比区间其他位置更可能。'''),
6:('交叉检查：折旧前利润倍数', '''公开历史折旧前利润倍数另作显式研究折扣；折扣不是由当前同业数据回归得到。该方法主要检查主估值是否明显脱离经营规模。

它对设备更新和再投资的处理不如营业利润直接，所以只作辅助。这与主方法属于同一个倍数法家族，不能当作两张独立赞成票。'''),
7:('资产法：有形资产保护有限', '''从账面股东权益扣商誉及无形资产，再改变设备与应收回收率；原有债务已在账面权益中扣除，不能再扣一次。受限现金与相应债务在账面权益中成对反映，不凭空加回现金。

这些是有形残值情景，不是持续经营估值。零不构成清算底价；非零也不保证可以兑现。客户合同、软件平台、未来续租和增长价值不通过资产账面数完整体现，因此不与主估值平均。'''),
8:('续租批次：量化经济价值，但严禁重复加价', '''对公司披露的两批到期设备，按年中开始出租、有限服务期、收入实现折扣、现金运营成本、维修投入及税构造现金流；服务期结束后不设永续或残值。税务折旧盾没有另外加价，偏保守。

＊每股对应价值只是用当前经济股数分摊批次企业现金流价值，不是整家公司股价，也不是已经属于股东的额外现金。**不再加到主估值上**：整体营业利润预测可能已经含有这些续租贡献。

完整现有合同簿缺少逐合同建设成本、回款、余期资产和履约投资明细，无法从合同总额独立算出可信的整家公司股价。本报告没有用“订单乘利润率”冒充另一套完整估值。'''),
9:('融资压力：增长不能当作免费', '''基准以新借款填补资金缺口，不表示融资已经到位。新增利息按年内平均提款估计；项目债本金偿还与新提款影响总融资安排，净债务桥反映投资后的净负担，并未逐笔模拟债务滚动或契约限制。

股权融资压力假设在次年开始按当前股价折价发行：同时增加资金、减少借款与利息、增加股份，不会只算融资收入而忘记稀释。金额与折价仅是研究压力假设，不是管理层计划。

供应商融资和融资租赁形成的资产也计入经济投资负担；未提款授信与客户毛预付款不会额外增加估值。'''),
10:('敏感性：盈利兑现比单个价格更重要', '''固定基准收入与其余条件，只改变调整后营业利润率及估值倍数。两者仍足以改变评级，故不能把主区间当成高置信度区间。融资条件恶化也可能同时压低倍数，本表没有给组合出现的概率。'''),
11:('对备兑策略的修订', '''按本次主估值中点和用户既定的估值阈值，当前 CRWV 归为**合理**，撤回上一版仅凭旧单点把它列为“偏贵候选”的用法。现价需要次年利润率继续改善，不能理解成没有风险。

表内边界是基准中点的机械分类线，不是行权价、止损价或股价底线。主区间本身也较宽；不能刚碰到边界就忽视假设不确定性。

仅依据“高估才卖”的规则，本次不把 CRWV 加入卖出名单；若交易系统另有明确的减仓价，属于另一项执行决策。没有新期权链，本报告不推荐合约、权利金或张数。'''),
12:('投资与融资桥复核', '''季度投产指标按同口径全年指引减年初至今指标，再加在建工程变化形成新增资产；它仍不是现金流量表的设备购买数。现金支付、融资租赁或供应商债务最终都消耗股东可分配价值，不能因为不是现金支付就忽略。

表中净融资负担包含运营净现金流、利息、税、投资和净预付款。它是净索偿变化，不是所需总授信：偿还到期本金、再提款、现金缓冲和合同条款仍须另做流动性管理。''')}


def main():
 data=tables()
 with (BASE/'report_tables.csv').open('w') as o:
  w=csv.DictWriter(o,fieldnames=['section','key','cells']);w.writeheader();w.writerows(data)
 parts=['# CRWV 重新估值：盈利倍数、资产与续租批次\n\n**本报告替代上一版 CRWV 主估值；历史数字保留但不再采用。**']
 for sec,(title,body) in TEXT.items():
  parts.append(f'## {sec}. {title}\n\n{body}')
  h=HEAD[sec]
  table='| '+' | '.join(h)+' |\n| '+' | '.join(['---']*len(h))+' |\n'
  table+='\n'.join('| '+' | '.join(json.loads(r['cells']))+' |' for r in data if r['section']==str(sec))
  parts.append(table)
 sources=json.loads((BASE/'sources.json').read_text())
 parts.append('## 13. 来源、复算与未解决的限制\n\n- 当前公司财报、电话会、演示材料，以及历史倍数原文均已存档。source/evidence 的散列核对证明引用未漂移，不证明假设正确。\n- 一项财经新闻抓取被拒绝，未作为计算输入；新闻中的目标价也没有作为模型拟合目标。\n- 模型使用历史专业倍数，而非新鲜同业可比公司回归；未取得逐合同履约成本，不能把续租局部估值等同于完整合同簿估值。\n- 没有逐笔债券期限期权定价，没有对客户违约、再融资中断和交易税费给出完整概率。新方法更透明地展示这些约束，不保证更接近未来成交价。\n- 代码在 `src/valuation/crwv_alt/`，离线顺序：inputs.py → model.py → report.py → verify.py。使用项目指定解释器并加隔离参数。事实、假设和结果分别保存在同目录 facts.json、assumptions.json 和各结果 CSV 中。')
 for key in ['call_2026q3','slides_2026q3','proxy_2025']:
  parts.append(f"- [{key}]({sources[key]['url']})")
 parts.append('- [最新季报](https://www.sec.gov/Archives/edgar/data/1769628/000176962826000465/crwv-20260930.htm)')
 parts.append('## 14. 关键参数与来源性质\n\n估值经营期间为次年全年，退出时点为次年年末；股权价值按实际天数折回行情日。下列不是统一置信度的数字：公司指引与研究假设严格分列。其他情景详见 assumptions.json。\n\n| 参数 | 数值 | 单位 | 性质 |\n| --- | --- | --- | --- |\n'+'\n'.join('| '+' | '.join(json.loads(r['cells']))+' |' for r in data if r['section']=='14'))
 (BASE/'REPORT.md').write_text('\n\n'.join(parts)+'\n')
 card()
 print(BASE/'REPORT.md')


def card():
 s=read('summary.csv')[0]
 (BASE/'card_data.json').write_text(json.dumps(s,ensure_ascii=False,indent=2)+'\n')
 im=Image.new('RGB',(1500,1030),'#fcfcfb');d=ImageDraw.Draw(im)
 font='/System/Library/Fonts/STHeiti Medium.ttc'
 def tx(x,y,t,size=30,color='#0b0b0b'):
  ft=ImageFont.truetype(font,size);box=d.textbbox((x,y),t,font=ft)
  if box[2]>1450:raise ValueError('文字溢出')
  d.text((x,y),t,font=ft,fill=color)
 tx(60,45,'CRWV · 估值修订卡',50)
 tx(60,120,'行情：2026-11-12 收盘  |  研究：2026-11-13  |  仅重估本公司',27,'#52514e')
 d.line((60,185,1440,185),fill='#2a78d6',width=4)
 tx(60,225,'最新收盘价',28,'#52514e');tx(550,225,'主估值区间',28,'#52514e');tx(1130,225,'中点',28,'#52514e')
 tx(60,275,'$'+n(s['close']),61);tx(550,275,'$'+n(s['low'])+'–'+n(s['high']),61);tx(1130,275,'$'+n(s['midpoint']),61)
 tx(60,380,'基准条件下：'+s['verdict']+'    现价相对中点：'+f"{float(s['over']):+.1%}",34)
 tx(60,445,'撤回旧卡以长期现金流单点认定“偏贵”的用法。',32)
 d.line((60,510,1440,510),fill='#e1e0d9',width=2)
 lines=[
  '主方法：前瞻营业利润倍数，扣未来净债务，再折回今日。',
  '已经扣除设备折旧和股权薪酬；新增投资与借款利息没有漏掉。',
  '续租批次单独校验，但不与整体盈利估值重复相加。',
  '资产净值只作风险检查，不是持续经营合理价或保证底价。',
  '行动：按“高估才卖”的规则，本次不加入备兑卖出名单。',
  '区间仍取决于盈利、融资与倍数假设，不是统计置信区间。',
  '本卡不提供新合约报价、行权价或张数；其他公司未重估。']
 for i,line in enumerate(lines):tx(60,550+i*57,line,29,'#52514e' if i!=4 else '#0b0b0b')
 im.save(BASE/'valuation_card.png')

if __name__=='__main__':main()
