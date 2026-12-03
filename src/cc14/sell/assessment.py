"""本期数值分类与研究判断分栏；不把采用中点的折价直接当作稳健低估。"""
from decimal import Decimal
import math
import statistics

SIX={'INTC','BE','TEM','MRVL','LITE','TSM'}
DIRECTION='合理或偏低方向，仍有条件'
CAUTION='方法有分歧或模型待补'
RISKS={
    'NVDA':'须核查盈利质量、治理事项和风险溢价，不把高增长外推视为保证。',
    'MU':'须归一化存储周期利润；高景气盈利不是保守周期中枢。',
    'WDC':'须审视周期盈利与资本开支，不把当前利润率永久化。',
    'AXTI':'依赖前瞻盈利兑现；历史亏损与前瞻经营情景不可混同。',
    'NBIS':'专项值依赖资本效率、融资可得性与稀释；不是确定目标价。',
    'CRWV':'专项值依赖经营利润、增长投资与未来净债务；历史倍数不是当前可比报价。',
    'GOOGL':'历史倍数、目标价与现金流法可能分歧，需区分模型中点与稳健安全边际。',
    'FORM':'采用市场同口径现金流家族，不是独立的风险调整绝对估值。',
    'ENTG':'采用市场同口径现金流家族，不是独立的风险调整绝对估值。',
    'MXL':'复苏、利润率和融资假设敏感，不能只凭参考中点折价确认便宜。',
    'HBM':'需铜价、矿山寿命、扩建资本开支及矿业净资产模型；通用中点不足以确认低估。',
    'CBRS':'需显式建模亏损收敛与增长再投资；旧通用模型过早采用成熟利润率。',
}

def band(price,fair):
    p,f=Decimal(str(price)),Decimal(str(fair))
    if not p.is_finite() or not f.is_finite() or p<=0 or f<=0:raise ValueError('估值输入须为正有限数')
    return '偏贵' if p>=f*Decimal('1.1') else '偏低' if p<=f*Decimal('.9') else '合理'


def assess(ticker,price,adopted=None,dcf=None,earnings=None,families=None):
    """全部分类从本期值计算；适配警示是研究解释，不改用户一成门槛。"""
    if ticker in SIX:
        a,b=band(price,dcf),band(price,earnings)
        labels={'偏贵':'两法均偏贵','偏低':'两法均偏低，仍依赖假设','合理':'两法均在合理区间'}
        if a==b:label=labels[a]
        elif set((a,b))=={'合理','偏低'}:label='合理至偏低'
        elif set((a,b))=={'合理','偏贵'}:label='合理与偏贵之间的方法分歧'
        else:label='方法分歧，尚不能确认便宜'
        return dict(assessment=label,research_group=CAUTION if '分歧' in label else DIRECTION,
                    mechanical_class=a+'／'+b,without_analyst_fair=math.nan,
                    reason='两法共享经营预测，仅改变终值闭合；不机械平均、不作为独立证据投票。')
    mechanical=band(price,adopted)
    if ticker in ('NBIS','CRWV'):
        label={'偏低':'专项基准下条件性偏低','合理':'专项基准下合理','偏贵':'专项基准下偏贵，仍依赖融资假设'}[mechanical]
        return dict(assessment=label,research_group=DIRECTION if mechanical!='偏贵' else CAUTION,
                    mechanical_class=mechanical,without_analyst_fair=math.nan,reason=RISKS[ticker])
    families=families or {}
    valid={k:float(v) for k,v in families.items() if math.isfinite(float(v)) and float(v)>0}
    missing={'peer','dcf','hist','analyst'}-set(valid)
    # WDC、CBRS 当前输入没有合格历史家族；明确保留缺口，不能补造该估值。
    if missing and not (missing=={'hist'} and ticker in ('WDC','CBRS')):
        raise ValueError(ticker+'缺估值家族，须审阅而非静默跳过')
    no_target=statistics.median(valid[k] for k in ('peer','dcf','hist') if k in valid)
    readings={k:band(price,v) for k,v in valid.items()}
    core=[readings[k] for k in ('peer','dcf')]
    group=CAUTION
    if ticker in ('HBM','CBRS'):
        label=('不确认低估，需矿业专属估值' if ticker=='HBM' else '不确认低估，通用模型适配不足') if mechanical=='偏低' else '模型适配不足，估值待专项复核'
    elif ticker in ('FORM','ENTG'):
        label={'偏低':'方法依赖，不确认稳健低估','合理':'合理附近，仍依赖估值方法','偏贵':'采用中点偏贵，仍依赖估值方法'}[mechanical]
    elif ticker=='MXL':
        label={'偏低':'复苏假设依赖，不确认稳健低估','合理':'合理附近，依赖复苏假设','偏贵':'采用中点偏贵，依赖复苏假设'}[mechanical]
    elif mechanical=='偏低':
        if '偏贵' not in core and '偏低' in core and band(price,no_target)=='偏低':
            label='偏低证据相对较强' if ticker in ('NVDA','MU') else '前瞻条件下偏低，仍有条件'
            group=DIRECTION
        elif '偏贵' not in core:
            label='合理至条件性偏低';group=DIRECTION
        else:label='方法分歧，不确认稳健低估'
    elif mechanical=='合理':
        label='合理附近，方法分歧' if len(set(readings.values()))>1 else '各家族均在合理区间'
        if len(set(readings.values()))==1:group=DIRECTION
    else:label='多法偏贵，仍有经营条件' if all(x=='偏贵' for x in core) else '采用中点偏贵，方法仍有分歧'
    reason=RISKS[ticker]
    if missing:
        reason+='历史家族不可用；去目标价敏感性仅含同业与现金流，不是完整三家族。'
        if ticker=='WDC':label+='；缺历史家族'
    return dict(assessment=label,research_group=group,mechanical_class=mechanical,
                without_analyst_fair=no_target,reason=reason)
