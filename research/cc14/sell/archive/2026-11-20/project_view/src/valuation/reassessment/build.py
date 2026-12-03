"""下跌后估值复核：新来源核对、现行门槛独立重算、方法适配审计；不拟造新目标价。"""
from pathlib import Path
from decimal import Decimal
import hashlib
import json
import shutil
import sys
import numpy as np
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
DATE='2026-11-22';ASOF='2026-11-20'
OUT=ROOT/f'research/valuation/reassessment_{DATE}'
DATA=ROOT/f'data/valuation/reassessment_{DATE}'
S=ROOT/'research/cc14/sell'
ORDER='TSM NVDA GOOGL MU INTC CRWV NBIS LITE CBRS HBM BE TEM AXTI FORM WDC ENTG MRVL MXL'.split()
SIX=set('INTC BE TEM MRVL LITE TSM'.split())
# 定性判断是研究审阅，不是另一个数值分类器；与机械的上下各一成标签分栏。
ASSESS={
'TSM':('合理至偏低','现金流法合理，盈利倍数法偏低；估值比较剔除存托凭证溢价。'),
'NVDA':('偏低证据相对较强','多个家族及现金流读数支持偏低，但低折现率/高增长不是事实保证；临时管理层、独立委员会调查及未审计新业绩使盈利质量和风险溢价仍待核。'),
'GOOGL':('合理附近，方法分歧','同业接近合理，现金流法偏贵，历史和目标价抬高综合值；不能将综合折价当成已证实的安全边际。'),
'MU':('偏低证据相对较强','多个家族及现金流读数支持偏低，但当前高利润未完成完整周期归一化；采用中点不是保守的周期中枢价值。'),
'INTC':('仍偏贵','专项现金流与中期营业利润倍数两种基准同向偏贵；两法共享经营预测，并非独立证据投票。'),
'CRWV':('专项基准下条件性偏低','采用营业利润倍数与融资桥，依赖经营利润、资本开支和未来净债务；历史交易倍数不是本周实时可比，区间不是保底价格。'),
'NBIS':('专项基准下条件性偏低','资本存量与融资现金流专项依赖资本效率、融资可得性及稀释；基准不是概率加权保证，不能恢复通用模型的高估值。'),
'LITE':('方法分歧，尚不能确认便宜','现金流法仍偏贵，盈利倍数法偏低；独立经营与并购完成条件分开。'),
'CBRS':('不确认低估，旧通用模型适配不足','旧中点恰好落在分析师家族；同业不支持同等折价，现金流模型从首年套用成熟同业利润率，未显式建模亏损收敛和增长投资。'),
'HBM':('不确认低估，需矿业专属估值','通用同业池没有足量铜矿同业，跨行业回归不等于矿业可比；现金流与部分历史读数支持偏贵，需要铜价、矿山寿命、扩建资本开支和净资产模型。'),
'BE':('合理与偏贵之间的方法分歧','盈利倍数法合理，但现金流法仍明显偏贵；退出共同偏贵名单并不意味着确认低估。'),
'TEM':('仍偏贵','专项两种基准均偏贵；合作承诺不能一次计为当期收入，待完成收购不与独立经营基准混合。'),
'AXTI':('前瞻条件下偏低，仍有分歧','前瞻营收及同业家族支持偏低，但历史营收倍数和盈利回归不支持；依赖高增长兑现及成熟自由现金流率。'),
'FORM':('方法依赖，不确认稳健低估','采用市场同口径现金流后偏低，风险调整现金流支持偏贵；去掉目标价或市场现金流家族后接近合理。'),
'WDC':('合理至条件性偏低','同业参考偏低，但现金流读数在合理区间；分拆后历史较短，营业外收益使市盈率不能直接当作经营盈利倍数。'),
'ENTG':('方法依赖，不确认稳健低估','同业与风险调整现金流支持偏贵；市场同口径现金流和目标价支持偏低。移除单个高值家族后接近合理。'),
'MRVL':('方法分歧，尚不能确认便宜','现金流法偏贵，盈利倍数法偏低；不能把高低两数平均成确定合理。'),
'MXL':('复苏假设依赖，不确认稳健低估','前瞻同业和目标价支持偏低；历史倍数偏贵，两种风险折现下的现金流方向不同，依赖现金流率恢复。')}

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def band(price,fair):
    p,f=Decimal(str(price)),Decimal(str(fair))
    if f<=0:raise ValueError('合理值必须为正')
    return '偏贵' if p>=f*Decimal('1.1') else '偏低' if p<=f*Decimal('.9') else '合理'
def fmt(v):return f'{v:,.2f}' if pd.notna(v) else '—'
def copy_input(name,path,provenance):
    dest=OUT/'inputs'/name;dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists() and sha(dest)!=sha(path):raise ValueError('拒绝改写已存输入：'+name)
    if not dest.exists():shutil.copy2(path,dest)
    provenance[name]={'source':str(path.relative_to(ROOT)),'sha256':sha(path)}
    return dest

def build():
    if (OUT/'manifest.json').exists():
        status=OUT/'V_status_reassessment.json'
        if status.exists() and json.loads(status.read_text())['status']=='passed':
            raise SystemExit('本次复核已核查通过并封存；请运行 verify.py，不覆盖。')
        # 验证前的草稿先完整保留；输入副本仍要求字节不变，不能借重建掩盖资料漂移。
        draft=OUT/'drafts'/('unverified-'+sha(OUT/'manifest.json')[:12])
        draft.mkdir(parents=True,exist_ok=False)
        for p in OUT.iterdir():
            if p.is_file():shutil.copy2(p,draft/p.name)
    OUT.mkdir(parents=True,exist_ok=True);provenance={}
    files={'user_band.csv':S/'user_band/user_band.csv',
           'dual.csv':ROOT/f'research/valuation/six_weekly_{ASOF}/summary.csv',
           'fair_values.csv':S/'recheck/method/fair_values.csv','recheck.csv':S/'recheck/recheck.csv',
           'snapshot.csv':ROOT/'data/cc14/valuation/snapshot.csv',
           'reverse_dcf.csv':S/'valuation/reverse_dcf.csv',
           'previous_user_band.csv':S/'archive/2026-11-13/user_band/user_band.csv',
           'freshness.json':DATA/'freshness.json','quotes.json':DATA/'raw/stockanalysis/quotes.json',
           'valuation_model.py':ROOT/'src/cc14/sell/valuation.py','user_band_model.py':ROOT/'src/cc14/sell/user_band.py'}
    for name,path in files.items():copy_input(name,path,provenance)
    B=pd.read_csv(OUT/'inputs/user_band.csv').set_index('ticker')
    D=pd.read_csv(OUT/'inputs/dual.csv').set_index('ticker')
    F=pd.read_csv(OUT/'inputs/fair_values.csv');OLD=pd.read_csv(OUT/'inputs/previous_user_band.csv').set_index('ticker')
    freshness=json.loads((OUT/'inputs/freshness.json').read_text())
    assert len(freshness['companies'])==len(ORDER)
    assert all(r.get('facts_unchanged') is True and r.get('new_filings')==[] and not any(k.endswith('_error') for k in r) for r in freshness['companies']), '发现新资料或检查失败，必须审阅后重估，不能沿用'
    quotes=json.loads((OUT/'inputs/quotes.json').read_text());Q={r['ticker']:r for r in quotes}
    assert set(Q)==set(ORDER)
    rows=[];readings=[];families=[]
    for t in ORDER:
        q=Q[t]['payload']['data'];b=B.loc[t]
        assert Q[t]['http_status']==200 and Q[t]['payload']['status']==200
        assert q['ms']=='closed' and q['u']=='Nov 20, 2026, 4:00 PM EST'
        assert round(float(q['p']),2)==round(float(b.price_quote),2),t
        r={'ticker':t,'asof':ASOF,'quote_price':q['p'],'comparison_price':D.loc[t,'comparison_price'] if t in SIX else b.price_val,
           'change_since_1113':q['p']/OLD.loc[t,'price_quote']-1,'assessment':ASSESS[t][0],'reason':ASSESS[t][1]}
        if t in SIX:
            x=D.loc[t];r.update(dcf=x.dcf,earnings=x.earnings,adopted_fair=np.nan)
            r['dcf_class']=band(r['comparison_price'],x.dcf);r['earnings_class']=band(r['comparison_price'],x.earnings)
            r['mechanical_class']=r['dcf_class']+'／'+r['earnings_class']
            for method,value in [('专项现金流法',x.dcf),('专项盈利倍数法',x.earnings)]:
                readings.append(dict(ticker=t,method=method,fair=value,comparison_price=r['comparison_price'],over=r['comparison_price']/value-1,classification=band(r['comparison_price'],value)))
        else:
            r.update(dcf=np.nan,earnings=np.nan,adopted_fair=b.fair_mid,dcf_class='',earnings_class='')
            r['mechanical_class']=band(r['comparison_price'],b.fair_mid)
            r['adopted_over']=r['comparison_price']/b.fair_mid-1
            if t not in ('NBIS','CRWV'):
                for x in F[(F.ticker==t)&F.in_pool.astype(bool)&F.fair.notna()].itertuples():
                    value=x.fair*r['comparison_price']/x.price_cmp
                    readings.append(dict(ticker=t,method=x.label,fair=value,comparison_price=r['comparison_price'],over=r['comparison_price']/value-1,classification=band(r['comparison_price'],value)))
                vals=[b[f'fam_{k}_fair'] for k in ('peer','dcf','hist') if pd.notna(b[f'fam_{k}_fair'])]
                no_target=float(np.median(vals))
                families.append(dict(ticker=t,price=r['comparison_price'],peer=b.fam_peer_fair,dcf=b.fam_dcf_fair,history=b.fam_hist_fair,analyst=b.fam_analyst_fair,without_analyst=no_target,without_analyst_class=band(r['comparison_price'],no_target)))
            else:
                readings.append(dict(ticker=t,method=b.source,fair=b.fair_mid,comparison_price=r['comparison_price'],over=r['adopted_over'],classification=r['mechanical_class']))
        rows.append(r)
    summary=pd.DataFrame(rows);methods=pd.DataFrame(readings);family=pd.DataFrame(families)
    summary.to_csv(OUT/'summary.csv',index=False);methods.to_csv(OUT/'method_readings.csv',index=False);family.to_csv(OUT/'family_sensitivity.csv',index=False)
    lines=[]
    def add(text):lines.append(text)
    add('# 大幅下跌后的十八只估值复核')
    add('## 0. 数据时点')
    add(f'复核日期：{DATE}；最新常规收盘：{ASOF}。金额为美元每股，TSM 估值比较使用本地股折算每存托单位美元。')
    add('## 1. 结论与范围')
    add('**不是全部进入合理或偏低区间。** INTC、TEM 仍在专项两种基准下偏贵；BE、MRVL、LITE 仍有是否偏贵的方法分歧；TSM 为合理至偏低。其余公司的采用中点虽显示偏低，但不少结论依赖模型，不能一律称已确认便宜。')
    add(f'本次重新取得 {len(Q)} 只独立来源报价，均与上次收盘价一致；重新取得各公司 SEC 申报清单与财务事实，新增申报合计 {sum(len(x["new_filings"]) for x in freshness["companies"])} 份，财务事实变化 {sum(not x["facts_unchanged"] for x in freshness["companies"])} 家。今天没有新增交易收盘，不伪造周日行情。')
    add('这是新来源核对、分类重算和模型适配复核，不是声称已为所有公司重新建立一套经审计的自下而上模型。未发现新增 SEC 资料，不代表所有公司新闻或经营风险都无变化；本次未穷尽重扫公司新闻。没有足够新事实时，不为制造新结论随意修改合理值。')
    add('数字分类仍按现价相对基准上下各一成；“研究判断”另评估方法分歧和适配程度，不擅改用户门槛。表中单一中点为上次采用参考值，本次不把它升级为确定的内在价值或买入目标价。')
    add('## 2. 十八只逐项结果')
    add('| 公司 | 收盘价 | 较上次发布期涨跌 | 采用参考值／双方法值 | 数字分类 | 本次研究判断 |')
    add('|---|---:|---:|---|---|---|')
    for r in summary.itertuples():
        fair=f'现金流 {fmt(r.dcf)}；盈利 {fmt(r.earnings)}' if r.ticker in SIX else fmt(r.adopted_fair)
        add(f'| {r.ticker} | {fmt(r.quote_price)} | {r.change_since_1113:+.1%} | {fair} | {r.mechanical_class} | {r.assessment} |')
    add(f'TSM 美股报价 {fmt(D.loc["TSM","quote_price"])}；实际估值比较价 {fmt(D.loc["TSM","comparison_price"])}，不能把存托凭证溢价算入基本面高估。')
    add('## 3. 为什么不再把旧表的偏低标签理解为全面确认')
    for t in ORDER:add(f'- **{t}：** {ASSESS[t][1]}')
    add('## 4. 去掉分析师目标价后的家族敏感性')
    add('下表每个家族先取合理值中位数；“去目标价”只删除目标价家族，不是新估值模型，也不会自动纠正剩余模型的行业错配。不能将相关家族按票数解释为概率。专项六只及 NBIS／CRWV 不参与通用家族平均。')
    add('| 公司 | 同业家族 | 现金流家族 | 历史家族 | 目标价家族 | 去目标价中点 | 去目标价分类 |')
    add('|---|---:|---:|---:|---:|---:|---|')
    for x in family.itertuples():add(f'| {x.ticker} | {fmt(x.peer)} | {fmt(x.dcf)} | {fmt(x.history)} | {fmt(x.analyst)} | {fmt(x.without_analyst)} | {x.without_analyst_class} |')
    add('FORM、ENTG 的上述现金流家族采用市场同口径要求回报，并非按本公司风险调整的绝对现金流估值。两者在旧复核网格已经标为“不稳健”，不能因主值变低就忽略。')
    add('## 5. 直接显示分歧的现金流与同业读数')
    add('本表使用原始合理值重新按现行一成门槛分类，未照抄历史文件的一成半分类标签。以下只是特定模型条件值，不是置信区间或底价。')
    add('| 公司 | 参考方法 | 条件合理值 | 现价相对该值 | 现行分类 |')
    add('|---|---|---:|---:|---|')
    for x in methods.itertuples():
        if x.ticker in SIX or 'DCF' in x.method or 'V2 同业回归' in x.method or x.ticker in ('NBIS','CRWV'):
            add(f'| {x.ticker} | {x.method} | {fmt(x.fair)} | {x.over:+.1%} | {x.classification} |')
    add('## 6. 决策含义与后续优先级')
    add('- 不能把“退出共同偏贵候选”反过来当作“适合买入”，也不能把旧模型中点的折价当成确定上涨空间。此次仅重估判断，不下单、不自动改动已经封存的期权卡与停卖规则。')
    add('- 相对优先审视 NVDA、MU、TSM、WDC 的盈利质量、周期中枢与压力条件；这是研究优先级，不是买入建议，尤其不淡化 NVDA 治理事件。')
    add('- 优先补做 HBM 矿业净资产／铜价模型、CBRS 亏损到现金流的转型与再投资模型。完成前，不以其旧高参考值论证“深度低估”。')
    add('- NBIS、CRWV 保留专项融资与稀释压力；其低估结论必须和融资及经营条件一并阅读。')
    add('## 7. 来源与复核')
    add('- 行情旁证：[Stock Analysis](https://stockanalysis.com/)，逐公司来源 URL、返回状态和采集时间存于新原始记录；只使用已核对的报价，不把历史数组缺失的复合快照称为完整基本面刷新。')
    add('- 最新申报与财务事实：[SEC EDGAR](https://www.sec.gov/edgar/search/)，逐公司 URL 与时间存于新 SEC 清单；私人联系邮箱未写入报告或清单。')
    add('- 现行方法输入已复制到本目录 inputs，保留原路径与哈希；历史周更和冻结输入未改。复算入口为 src/valuation/reassessment/build.py；只读核查为 src/valuation/reassessment/verify.py。')
    (OUT/'REPORT.md').write_text(''.join(line+'\n' if line.startswith('|') else '\n'+line+'\n\n' for line in lines).lstrip())
    registered=[];section=None
    for line in lines:
        if line.startswith('## '):section=line.split()[1].rstrip('.')
        if section is not None:registered.append({'section':section,'text':line})
    pd.DataFrame(registered).to_csv(OUT/'display_lines.csv',index=False)
    raw=[p for p in DATA.rglob('*') if p.is_file()]
    raw += [ROOT/f'data/cc14/valuation/raw/sec/snap/{ASOF}/{t}_{kind}.json' for t in ORDER for kind in ('submissions','companyfacts')]
    codes=[Path(__file__),Path(__file__).with_name('fetch.py'),Path(__file__).with_name('verify.py')]
    outputs=[p for p in OUT.iterdir() if p.is_file() and p.name not in {'manifest.json','verification_checks.csv','V_status_reassessment.json'}]
    manifest={'asof':ASOF,'review_date':DATE,'provenance':provenance,
              'inputs':{str(p.relative_to(ROOT)):sha(p) for p in list((OUT/'inputs').iterdir())+raw},
              'code':{str(p.relative_to(ROOT)):sha(p) for p in codes},
              'outputs':{str(p.relative_to(ROOT)):sha(p) for p in outputs}}
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    print(summary[['ticker','quote_price','mechanical_class','assessment']].to_string(index=False))

if __name__=='__main__':build()
