"""只读诊断旧四家族汇总的敏感性；不改原周更输出。"""
from pathlib import Path
import hashlib
import json
from statistics import median
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'research/valuation/six_review_2026-11-14'
NAMES = ['INTC', 'BE', 'MRVL', 'TEM', 'LITE', 'TSM']


def verdict(price, fair):
    over = price / fair - 1
    return '偏贵' if over >= .1 else '偏便宜' if over <= -.1 else '合理'


def main():
    p = ROOT/'research/cc14/sell/user_band/user_band.csv'
    old = pd.read_csv(p).set_index('ticker')
    rows = []
    for ticker in NAMES:
        r = old.loc[ticker]
        families = {f: float(r[f'fam_{f}_fair']) for f in ['peer', 'analyst', 'dcf', 'hist']
                    if pd.notna(r[f'fam_{f}_fair'])}
        for drop in [None] + list(families):
            kept = [v for k, v in families.items() if k != drop]
            fair = median(kept)
            rows.append(dict(ticker=ticker,drop=drop or 'none',price=float(r.price_val),
                             fair=fair,over=r.price_val/fair-1,verdict=verdict(r.price_val,fair),
                             retained='|'.join(k for k in families if k != drop)))
    OUT.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(rows).to_csv(OUT/'old_family_sensitivity.csv', index=False)
    old.loc[NAMES].to_csv(OUT/'old_weekly_values.csv')
    (OUT/'old_inputs.json').write_text(json.dumps({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()},indent=2)+'\n')
    snap = pd.read_csv(ROOT/'data/cc14/valuation/snapshot.csv').set_index('ticker')
    diagnostics = []
    for t in NAMES:
        s, r = snap.loc[t], old.loc[t]
        eps = float(s.eps_fy1)
        diagnostics.append(dict(ticker=t,comparison_price=float(r.price_val),quote_price=float(r.price_quote),
            forward_eps_vendor=eps,implied_forward_pe=float(r.price_val)/eps if eps>0 else None,
            forward_revenue_bn=float(s.rev_fy1)/1e9,ntm_revenue_bn=float(s.rev_ntm)/1e9,
            revenue_growth_fy1=float(s.fy1_rev_growth),note='供应商调整后EPS口径未必等于扣股权薪酬后的经济盈利；仅诊断，不直接定价'))
    pd.DataFrame(diagnostics).to_csv(OUT/'forward_diagnostics.csv',index=False)
    print(pd.DataFrame(rows).to_string(index=False))
    print(pd.DataFrame(diagnostics).to_string(index=False))


if __name__ == '__main__':
    main()
