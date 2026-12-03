"""Phase A / B3: 组合层面无条件备兑拖累，按 13F 实际权重，分"全部有样本名字"与"5 只大权重"两组，R0（等回落）与 R1（到期立即买回）并列。
读取 research/phaseA/B_breach_reentry_summary.csv（B 脚本输出，已核查）与 data/portfolio_weights.csv。
加权 BE = Σ w_i·BE_i / Σ w_i；组合月拖累@25%覆盖 = 0.25 × 加权 BE × 21/T（不含权利金）。"""
import pandas as pd
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; OUT=ROOT/'research/phaseA'
s=pd.read_csv(OUT/'B_breach_reentry_summary.csv')
w=pd.read_csv(ROOT/'data/portfolio_weights.csv').set_index('ticker')['weight']
groups={'全部有样本（去 HBM/CBRS）':['NVDA','GOOGL','TSM','MU','INTC','CRWV','NBIS','LITE'],'5 只大权重':['NVDA','GOOGL','TSM','MU','INTC']}
rows=[]
for g,names in groups.items():
    wg=w[names]/w[names].sum()
    for T in [21,42]:
        for x in [0.10,0.12,0.15]:
            d=s[(s['T']==T)&((s['x']-x).abs()<1e-9)&(s['ticker'].isin(names))].set_index('ticker').reindex(names)
            for col,lab in [('breakeven_monthly','R0 等回落'),('breakeven_monthly_immediate','R1 立即买回'),('breakeven_monthly_2018_2024','R0 等回落 2018–2024'),('breakeven_monthly_immediate_2018_2024','R1 立即买回 2018–2024')]:
                v=d[col]; ok=v.notna(); be=(v[ok]*wg[ok]).sum()/wg[ok].sum()
                rows.append(dict(group=g,T=T,x=x,rule=lab,names_used=','.join(v[ok].index),weighted_BE_monthly=be,portfolio_drag_monthly_25pct=0.25*be*21/T))
df=pd.DataFrame(rows); df.to_csv(OUT/'B3_portfolio_13f.csv',index=False,float_format='%.6f')
# per-name contribution table (T=21,x=10%)
d=s[(s['T']==21)&((s['x']-0.10).abs()<1e-9)].set_index('ticker')
names=groups['全部有样本（去 HBM/CBRS）']; wg=w[names]/w[names].sum()
contrib=pd.DataFrame({'weight_renorm':wg,'BE_R0':d.loc[names,'breakeven_monthly'],'BE_R1':d.loc[names,'breakeven_monthly_immediate']})
contrib['contrib_R0']=contrib.weight_renorm*contrib.BE_R0; contrib['contrib_R1']=contrib.weight_renorm*contrib.BE_R1
contrib.to_csv(OUT/'B3_portfolio_13f_contrib.csv',float_format='%.6f')
md=['# Phase A / B3：组合层面无条件备兑拖累（13F 实际权重）','','权重：Himension Capital 13F（2026-06-30），10 只内归一后再在各组内归一。全部为无条件统计（每个交易日都卖），不含权利金。','','## 加权盈亏平衡权利金（月化，占被覆盖名义）与组合月拖累（25% 覆盖）','','| 组 | T | x | 规则 | 加权 BE 月化 | 组合月拖累 |','|---|---|---|---|---|---|']
for r in df.itertuples(): md.append(f"| {r.group} | {r.T} | {r.x:.0%} | {r.rule} | **{r.weighted_BE_monthly:.2%}** | {r.portfolio_drag_monthly_25pct:.2%} |")
md+=['','## 逐名贡献（T=21，x=10%，全部有样本组）','','| 名字 | 归一权重 | BE R0 | 贡献 R0 | BE R1 | 贡献 R1 |','|---|---|---|---|---|---|']
for t,r in contrib.sort_values('weight_renorm',ascending=False).iterrows(): md.append(f"| {t} | {r.weight_renorm:.1%} | {r.BE_R0:.2%} | {r.contrib_R0:.2%} | {r.BE_R1:.2%} | {r.contrib_R1:.2%} |")
md+=['','注：NBIS/CRWV 为单一路径（IPO 后一年），其 BE 无统计意义但按权重进入"全部有样本"组；"5 只大权重"组剔除后更能代表可回测部分。']
(OUT/'B3_portfolio_13f.md').write_text('\n'.join(md)); print(df[df.T==21].round(4).to_string(index=False)); print(); print(contrib.round(4).to_string())
