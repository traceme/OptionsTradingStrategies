"""组装本专项事实及预先明示的经营情景，不读Codex或旧合理价来校准参数。"""
from pathlib import Path
from copy import deepcopy
import json
import hashlib
import re
import sys
import pandas as pd
from lxml import etree
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'src'))
from valuation.six_review.model import blend_path
OUT=ROOT/'research/valuation/six_review_2026-11-14'
NAMES=['INTC','BE','MRVL','TEM','LITE','TSM']


def main():
    p1=OUT/'evidence_intc_be_tem.json';p2=OUT/'evidence_lite_mrvl_tsm.json'
    e1=json.loads(p1.read_text());e2=json.loads(p2.read_text())
    s=pd.read_csv(ROOT/'data/cc14/valuation/snapshot.csv').set_index('ticker')
    risk=pd.read_csv(ROOT/'research/cc14/sell/recheck/method/v3_beta.csv').set_index('ticker')
    v1=lambda k:float(e1['evidence'][k]['value'])
    v2=lambda k:float(e2['facts'][k]['value'])
    sources={}
    for evidence in (e1,e2):
        for x in evidence['sources'].values():
            p=ROOT/x['path']
            if hashlib.sha256(p.read_bytes()).hexdigest()!=x['sha256']:raise ValueError(f'来源漂移: {p}')
            sources[x['path']]=x['sha256']
    # 补充三个明确数值，不执行原始资料目录中的任何代码。
    supplemental=[]
    def xml_fact(source,tag,end,dim=None):
        p=ROOT/source;tr=etree.parse(str(p));ns={'x':'http://www.xbrl.org/2003/instance'}
        ctx={x.get('id'):x for x in tr.findall('.//x:context',ns)};vals=[]
        for el in tr.getroot():
            if etree.QName(el).localname!=tag:continue
            c=ctx.get(el.get('contextRef'))
            if c is None:continue
            inst=c.find('.//x:instant',ns)
            if inst is None or inst.text!=end:continue
            dims=c.findall('.//{http://xbrl.org/2006/xbrldi}explicitMember')
            if dim is None and dims:continue
            if dim is not None and not any(x.text==dim for x in dims):continue
            vals.append(float(el.text))
        if not vals or max(vals)!=min(vals):raise ValueError((source,tag,vals))
        supplemental.append(dict(source=source,tag=tag,end=end,dimension=dim,value=vals[0]))
        return vals[0]
    intc_equity=xml_fact(e1['sources']['INTC_xbrl']['path'],'EquityInvestments','2026-09-26')/1e9
    be_rsu=xml_fact(e1['sources']['BE_xbrl']['path'],'ShareBasedCompensationArrangementByShareBasedPaymentAwardEquityInstrumentsOtherThanOptionsNonvestedNumber','2026-09-30','us-gaap:RestrictedStockUnitsRSUMember')/1e9
    be_options=xml_fact(e1['sources']['BE_xbrl']['path'],'ShareBasedCompensationArrangementByShareBasedPaymentAwardOptionsOutstandingNumber','2026-09-30')/1e9
    be_strike=xml_fact(e1['sources']['BE_xbrl']['path'],'ShareBasedCompensationArrangementByShareBasedPaymentAwardOptionsOutstandingWeightedAverageExercisePrice','2026-09-30')
    contract=ROOT/e2['sources']['deal_contract']['path']
    text=' '.join(BeautifulSoup(contract.read_text(),'html.parser').get_text(' ',strip=True).split())
    for n,k in [('1,045,171','87.0029'),('4,180,683','87.7706')]:
        if not re.search(re.escape(n)+r'.{0,200}\$'+re.escape(k),text):raise ValueError('MRVL旧权证条款未匹配')
    # 已确认可退款税收应收款不是普通亏损税盾：回收时间为研究假设。
    def disclosure(source,tag):
        tr=etree.parse(str(ROOT/source))
        return ' '.join(' '.join(BeautifulSoup(x.text or '', 'html.parser').get_text(' ',strip=True).split()) for x in tr.getroot() if etree.QName(x).localname==tag)
    intc_tax=disclosure(e1['sources']['INTC_xbrl']['path'],'IncomeTaxDisclosureTextBlock')
    if '$7.4 billion' not in intc_tax or '$2.5 billion' not in intc_tax:raise ValueError('INTC税收应收款未匹配')
    rate=float(risk.loc['INTC','wacc_blume'])
    tax_receivable_pv=7.4/(1+rate)+2.5/(1+rate)**2
    supplemental.append(dict(source=e1['sources']['INTC_xbrl']['path'],term='refundable_tax_receivables',current_bn=7.4,long_bn=2.5,assumed_receipt_years=[1,2],discount=rate,pv_bn=tax_receivable_pv))
    tem_tax_source=next((ROOT/'data/cc14/valuation/raw/sec/filings').glob('TEM_*tem-20251231_htm.xml'))
    tem_tax=disclosure(str(tem_tax_source.relative_to(ROOT)),'IncomeTaxDisclosureTextBlock')
    if not re.search(r'332\.8 million \(tax effected\)',tem_tax):raise ValueError('TEM税效损失结转未匹配')
    sources[str(tem_tax_source.relative_to(ROOT))]=hashlib.sha256(tem_tax_source.read_bytes()).hexdigest()
    supplemental.append(dict(source=str(tem_tax_source.relative_to(ROOT)),term='TEM_federal_tax_effected_NOL',tax_effected_bn=.3328,mechanical_tax_rate=.21,mechanical_loss_bn=.3328/.21,warning='仅税盾机械上界压力，不是经税务核准的可用额'))
    facts={'asof':'2026-11-13','units':'USD billion; shares billion; TSM per ADS equivalent',
           'companies':{},'sources':sources,'supplemental':supplemental,
           'personalis_forecasts':e1['personalis_management_forecasts'],'personalis_merger':e1['personalis_merger']}
    for t in NAMES:
        r=s.loc[t]
        facts['companies'][t]={'quote_price':float(r.price),'comparison_price':float(r.price_local_usd_per_unit) if t=='TSM' else float(r.price),
            'revenue_ttm_bn':float(r.ttm_revenue)/1e9,'revenue_ntm_bn':float(r.rev_ntm)/1e9,
            'fy1_revenue_bn':float(r.rev_fy1)/1e9,'forward_eps_vendor':float(r.eps_fy1),'capital':{}}
    C=facts['companies']
    C['INTC']['capital']={'shares_bn':v1('INTC_cover_shares')/1e9+.132,
        'fixed_claims_bn':(v1('INTC_current_debt')+v1('INTC_long_debt')+v1('INTC_nci'))/1000,
        'nonoperating_assets_bn':(v1('INTC_cash')+v1('INTC_short_investments'))/1000+.8*intc_equity-3.+tax_receivable_pv,
        'convertibles':[],'warrants':[],
        'note':'全部托管股作为已释放稀释，不再扣同一13.7bn衍生负债；政府控制权权证仅在代工失去控制情景；NCI用账面代理，不代表Arizona伙伴经济索偿已闭环。已确认税收应收款按流动一年、非流动两年回收并按基准要求回报折现，时点是研究假设。权益投资八折、3bn经营现金储备为假设；不另加已合并Mobileye。Classiq待完成，基准不加入交易资产或支出。'}
    C['BE']['capital']={'shares_bn':v1('BE_cover_shares')/1e9+be_rsu,
        'fixed_claims_bn':(.002950+(v1('BE_financing_obligation_current')+v1('BE_financing_obligation_long')+v1('BE_finance_leases')+v1('BE_nci'))/1000),
        'nonoperating_assets_bn':v1('BE_cash')/1000-.25,
        'convertibles':[{'principal_bn':2.5,'strike':194.97},{'principal_bn':.022771,'strike':20.84}],
        'warrants':[{'shares_bn':be_options,'strike':be_strike}],
        'note':'已归属/已发行客户股份包含实际普通股；Oracle客户对价不加作非经营资产。经营租赁保留在经营利润中，不另扣租赁本金。PSU/新增激励与make-whole另外给股数压力。'}
    C['MRVL']['capital']={'shares_bn':(v2('mrvl_common')+v2('mrvl_preferred')*v2('mrvl_preferred_ratio')+v2('mrvl_rsus')+v2('mrvl_psus_target')+v2('mrvl_options'))/1e9,
        'fixed_claims_bn':(v2('mrvl_debt_face')+v2('mrvl_contingent_liability'))/1000+.1,
        'nonoperating_assets_bn':v2('mrvl_cash')/1000-.5,'convertibles':[],
        'warrants':[{'shares_bn':v2('mrvl_large_warrant')/1e9,'strike':v2('mrvl_large_warrant_strike')},
                    {'shares_bn':.001045171,'strike':87.0029},{'shares_bn':.004180683,'strike':87.7706}],
        'note':'优先股按协议转换；RSU/PSU按目标，未核行权价的少量员工期权按零价上界计。Celestial用0.7495bn公允价值索偿，不重复加最高现金/股份；0.1bn其他资本索偿缓冲与0.5bn运营现金为假设。大额权证按全部归属的价值相关索偿计，为保守边界。'}
    C['LITE']['capital']={'shares_bn':(v2('lite_common')+v2('lite_preferred')+v2('lite_rsus')+v2('lite_psus_target')+v2('lite_options'))/1e9,
        'fixed_claims_bn':(v2('lite_current_debt')+v2('lite_long_debt')-v2('lite_note_book')+v2('lite_unpaid_capex'))/1000,
        'nonoperating_assets_bn':(v2('lite_cash')+v2('lite_short_investments'))/1000-.25,
        'convertibles':[{'principal_bn':.0042,'strike':99.29},{'principal_bn':.0211,'strike':131.03},
                        {'principal_bn':.0272,'strike':69.54},{'principal_bn':1.265,'strike':187.77,'call_cap':268.24}],
        'warrants':[],
        'note':'转债本金和转股只算一次；仅已核2032封顶看涨作内在价值抵销，无时间价值。小额旧债不假设未核保护；未付capex作为现有索偿，与未来新投入分开。少量员工期权按零价上界，0.25bn运营现金为假设。'}
    C['TEM']['capital']={'shares_bn':v1('TEM_cover_shares')/1e9+.007868429,
        'fixed_claims_bn':.2388+.022501,
        'nonoperating_assets_bn':v1('TEM_cash')/1000+.75*v1('TEM_marketable_current')/1000+.75*v1('TEM_marketable_long')/1000-.1,
        'convertibles':[{'principal_bn':.75,'strike':84.19,'call_cap':111.195},{'principal_bn':.46,'strike':69.26,'call_cap':98.94}],
        'warrants':[],
        'note':'独立经营保留Personalis所持股票的七五折值；交易完成分支必须移除。Google票据按重置本金0.2388bn及利息缓冲，不再另加Google潜在股票；0.1bn运营现金为假设。未来SBC在经济利润中，不再假设逐年额外无偿稀释。'}
    fx=e2['derived']['TSM']['fx_spot_twd_per_usd']
    tsm_source=e2['sources']['tsm_q']['path']
    tsm_text=' '.join(BeautifulSoup((ROOT/tsm_source).read_text(),'html.parser').get_text(' ',strip=True).split())
    if not re.search(r'Current portion.{0,100}\$ 3,753,455',tsm_text) or '$ 38,162,573' not in tsm_text:
        raise ValueError('TSM租赁本金未匹配')
    tsm_leases_bn=38162.573/1000/fx
    supplemental.append(dict(source=tsm_source,term='total lease carrying amount',value_twd_m=38162.573,value_usd_bn=tsm_leases_bn))
    C['TSM']['capital']={'shares_bn':float(s.loc['TSM','shares_used'])/1e9,
        'fixed_claims_bn':e2['derived']['TSM']['debt_current_plus_noncurrent_excl_leases_twdm']/1000/fx+float(s.loc['TSM','nci'])/1e9+tsm_leases_bn,
        'nonoperating_assets_bn':(v2('tsm_cash')+v2('tsm_liquid_fvoci_current')+v2('tsm_liquid_amortized_current'))/1000/fx-8.,
        'convertibles':[],'warrants':[],
        'note':'补齐流动有息债；不把所有账上现金当可分配超额现金，留8bn经营储备。租赁按融资口径：扣现有流动及非流动租赁本金；经济资本投入/折旧参数含未来使用权新增投入/折旧，不再额外扣租金或本金偿付。参数不是逐项租约预测，另做资本投入压力；未单独加入战略权益投资，已合并利润不重复加。尚未支付且买方有权收到的普通股股息不是额外企业债务。'}
    # 下列经营参数是研究设计，不是从价格拟合；主折现率统一按已存市场数据的Blume缩减beta，保留风险敏感性。
    specs={
      'INTC':dict(growth=[.08,.07,.06,.05,.05,.04,.035,.03,.03],margin_first=.12,margin_terminal=.21,tax=.21,capex_first=.22,capex_terminal=.18,da_first=.18,da_terminal=.16,nwc=.12,multiple=16.,exit_year=4),
      'BE':dict(growth=[.30,.27,.24,.20,.16,.12,.09,.06,.04],margin_first=.19,margin_terminal=.24,tax=.23,capex_first=.09,capex_terminal=.04,da_first=.02,da_terminal=.03,nwc=.20,multiple=22.,exit_year=4),
      'MRVL':dict(growth=[.35,.28,.22,.17,.13,.10,.07,.05,.04],margin_first=.30,margin_terminal=.32,tax=.16,capex_first=.065,capex_terminal=.045,da_first=.035,da_terminal=.03,nwc=.15,multiple=24.,exit_year=3),
      'TEM':dict(growth=[.23,.22,.20,.18,.15,.12,.10,.08,.06],margin_first=-.06,margin_terminal=.22,tax=.23,capex_first=.05,capex_terminal=.04,da_first=.025,da_terminal=.025,nwc=.15,multiple=26.,exit_year=5),
      'LITE':dict(growth=[.38,.30,.23,.18,.14,.10,.07,.05,.04],margin_first=.38,margin_terminal=.34,tax=.18,capex_first=.16,capex_terminal=.075,da_first=.035,da_terminal=.055,nwc=.15,multiple=24.,exit_year=3),
      'TSM':dict(growth=[.25,.20,.16,.13,.10,.08,.06,.05,.04],margin_first=.56,margin_terminal=.50,tax=.17,capex_first=.33,capex_terminal=.27,da_first=.15,da_terminal=.22,nwc=.08,multiple=18.,exit_year=3),
    }
    assumptions={'basis':'滚动未来年度；独立经营反事实为主值，交易成功另列；主值不读任何现价或他人估值。',
       'discount_rule':'同一时点rf + 5%×Blume缩减后beta（截0.8–2）；近似全权益经营贴现率，未把它冒充精确资本结构加权WACC。风险率不是唯一真值，另展示上下2个百分点。',
       'risk_source':'research/cc14/sell/recheck/method/v3_beta.csv','companies':{},
       'common_limits':['首年滚动NTM收入是二手预期而非已实现收入；TEM预期是否含Personalis不透明，交易分支另作去重压力。',
       '季度资产负债表至估值日缺完整日频桥，经营现金储备及资本索偿压力覆盖部分误差，不声称精确现款。',
       '名义折现率偏保守；低折现率/高增长反证保留，不按现价挑选某个情景。',
       '增长期用显式新增现金投入，终值改为g/ROIC；该转接是稳态假设，不应把末年跳变误认为公司已承诺投入下降。',
       '既有税损未在基准入账，预测新增亏损先结转再抵税，但司法辖区/限额未逐项校准；另列新税损不抵扣及TEM既有联邦税盾机械上界。'],
       'company_notes':{
        'INTC':'主模型在合并收入和利润层面预测恢复：产品与代工已抵销，不再次扣代工亏损。首年利润率低于近期调整盈利峰值；长期恢复仍是假设。与参考卡最大的不同，是不把选定的强转型和修复情景平均成主值。',
        'BE':'首年保留经常股权薪酬并正常化税率，显式扣扩产资本支出和营运资金。客户预收款不是永久免费资本；Oracle客户对价不加作额外金融资产。产能、交付速度与后续增速是主要不确定性。',
        'MRVL':'先研究不含尚未完成LITE交易、但含已完成收购的经营价值。经济利润保留股权薪酬，剔除汽车业务处置和重估收益；保留优先股、或有对价及价值相关认股权。',
        'TEM':'公认会计准则亏损与扣回股权薪酬后的调整经营利润均不支持首年正经济利润。诊断与数据的已报收入/毛利分开核对，再以合并费用和投入约束现金流；亏损期不用市盈率。',
        'LITE':'过去巨额债转股会计损失不代表当前经营盈利，但其已发生稀释不能删掉。只剔除可核实的加速确认股权薪酬，保留经常激励和扩产现金需求；独立价值与完成换股价值分列。',
        'TSM':'用本地股折算口径和完整有息债务，跨周期利润率与资本开支相互约束，不把高峰利润永久化，也不将存托凭证溢价算作公司高估。'} }
    for t,p in specs.items():
        w=float(risk.loc[t,'wacc_blume'])
        base={'discount':w,'terminal_growth':.03,'terminal_roic':.20 if t=='INTC' else .25,
              'growth_after_first':p['growth'],'margin_first':p['margin_first'],'margin_terminal':p['margin_terminal'],
              'margin_reach_year':8 if t=='TEM' else 5,'tax_rate':p['tax'],'reinvestment_mode':'explicit',
              'capex_first':p['capex_first'],'capex_terminal':p['capex_terminal'],
              'da_first':p['da_first'],'da_terminal':p['da_terminal'],'nwc_fraction':p['nwc'],'capital_reach_year':7,
              'multiple_exit_year':p['exit_year'],'exit_ebit_multiple':p['multiple']}
        bear=deepcopy(base);bull=deepcopy(base)
        for sign,a in [(-1,bear),(1,bull)]:
            a['first_revenue_scale']=1+sign*.10
            a['discount']=w-sign*.02
            a['growth_after_first']=[max(.02,g+sign*.06) if i<5 else g for i,g in enumerate(p['growth'])]
            a['margin_first']=p['margin_first']+sign*.04
            a['margin_terminal']=p['margin_terminal']+sign*.05
            a['capex_first']=p['capex_first']-sign*.02
            a['capex_terminal']=p['capex_terminal']-sign*.01
            a['nwc_fraction']=p['nwc']-sign*.03
            a['exit_ebit_multiple']=p['multiple']+sign*4
            a['terminal_roic']=base['terminal_roic']+sign*.05
        assumptions['companies'][t]={'bear':bear,'base':base,'bull':bull}
    assumptions['transactions']={'mrvl_lite':{'exchange_ratio':v2('deal_ratio'),'synergy_annual_bn':[0.,.5,1.],
          'integration_cost_bn':1.,'first_synergy_year':3,'full_synergy_year':5,'note':'不估交割概率；协同税后从交割后分期兑现，完全股册/债券make-whole仍未闭环。'},
       'tem_personalis':{'vwap_scenarios':[48.42,65.,85.],'cash_fraction_scenarios':[0.,.5],
          'target_cash_bn':e1['personalis_merger']['target_cash_and_short_investments_2026_09_30_m']/1000,
          'target_burn_and_costs_bn':.10,'terminal_growth':.03,
          'note':'不用今日价代替交割VWAP；普通股示例与含奖励预期上界各算，不声称法律登记上限。目标预测不是实际业绩，目标自身预测的FCF需扣回已加回SBC。'}}
    for p in [p1,p2,ROOT/'data/cc14/valuation/snapshot.csv',ROOT/'research/cc14/sell/recheck/method/v3_beta.csv']:
        sources[str(p.relative_to(ROOT))]=hashlib.sha256(p.read_bytes()).hexdigest()
    for name,obj in [('facts.json',facts),('assumptions.json',assumptions)]:
        (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
    print('六只事实与情景已生成；未读取市场现价选择模型参数。')
    for t in NAMES:print(t,'discount',assumptions['companies'][t]['base']['discount'],'capital',C[t]['capital'])


if __name__=='__main__':main()
