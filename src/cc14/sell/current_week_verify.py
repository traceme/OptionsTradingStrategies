"""只读核对本周十八只、最新期间、专项主值、陈旧报价隔离及阶段来源哈希。"""
from pathlib import Path
import hashlib
import json
import sys
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from cc14.sell.data import ASOF, PREV_ASOF
import verify_status as VS
S = ROOT / 'research/cc14/sell'
D = str(ASOF.date())
TARGETS = set('BE TEM AXTI FORM WDC ENTG MRVL MXL MU HBM INTC NBIS LITE CBRS TSM NVDA GOOGL CRWV'.split())


def main():
    checks = []
    def check(key, ok, detail=''):
        checks.append(dict(check=key, passed=bool(ok), detail=str(detail)))
    def eq(key, actual, expected, rtol=1e-8, atol=1e-7):
        check(key, np.isclose(actual, expected, rtol=rtol, atol=atol), f'{actual} / {expected}')
    def frame(p):
        return pd.read_csv(p)
    b = frame(S / 'user_band/user_band.csv').set_index('ticker')
    f = frame(ROOT / 'data/cc14/valuation/snapshot.csv').set_index('ticker')
    px = frame(ROOT / f'data/cc14/refresh/{D}/prices_daily.csv')
    px = px[px.date == D].set_index('ticker')
    rec = frame(S / 'plan/recommendations.csv')
    adopted = rec[(rec.scenario == '本项估值（采用）') & (rec.status == '推荐')]
    cards = frame(S / 'cards/cards_data.csv').set_index('ticker')
    html = (S / 'cards/cards.html').read_text()
    week = frame(S / 'weekly_summary.csv').set_index('ticker')
    prev = frame(S / 'archive' / str(PREV_ASOF.date()) / 'user_band/user_band.csv').set_index('ticker')
    check('摘要覆盖本期', set(week.index) == TARGETS and week['asof'].eq(D).all())
    check('十八只完整且唯一', set(b.index) == TARGETS and b.index.is_unique)
    check('财务快照本期', f.loc[list(TARGETS), 'asof'].eq(D).all())
    for t in sorted(TARGETS):
        r = b.loc[t]
        eq(f'{t}.常规收盘', r.price_quote, px.loc[t, 'close_raw'], rtol=1e-6)
        eq(f'{t}.估值偏离', r.over, r.price_val / r.fair_mid - 1)
        expected = '偏贵' if r.over >= .1 else '偏便宜' if r.over <= -.1 else '合理'
        check(f'{t}.门槛', r.verdict == expected)
        check(f'{t}.图中覆盖', t in html)
        for col in ['price_quote', 'price_val', 'fair_mid', 'over']:
            eq(f'{t}.摘要.{col}', week.loc[t, col], r[col])
        check(f'{t}.摘要判定', week.loc[t, 'verdict'] == r.verdict)
        eq(f'{t}.价格影响', week.loc[t, 'over_change_price'], (r.price_val - prev.loc[t, 'price_val']) / prev.loc[t, 'fair_mid'])
        eq(f'{t}.估值影响', week.loc[t, 'over_change_valuation'], r.price_val / r.fair_mid - r.price_val / prev.loc[t, 'fair_mid'])
        eq(f'{t}.估值现价', r.price_val, f.loc[t, 'price_local_usd_per_unit'] if t == 'TSM' else r.price_quote)
        sub = json.loads((ROOT / f'data/cc14/valuation/raw/sec/snap/{D}/{t}_submissions.json').read_text())
        filings = pd.DataFrame(sub['filings']['recent'])
        eligible = filings[(filings.filingDate <= D) & filings.form.isin(['10-K', '10-Q', '20-F', '40-F'])]
        end = eligible.reportDate.max()
        # 外国发行人中期 6-K 比年度定期报告更新；不能停留在年度数据。
        check(f'{t}.不早于最新定期报告', str(f.loc[t, 'ttm_end']) >= end)
        if t in {'NBIS', 'HBM', 'TSM'}:
            check(f'{t}.中期财报期末', f.loc[t, 'ttm_end'] == '2026-09-30' if D == '2026-11-13' else True)
        ch = pd.read_parquet(ROOT / f'data/cc14/chains/{D}/{t}.parquet')
        surf = frame(S / f'options/surface_{t}.csv')
        if 'quote_asof' in ch:
            fields = ['bid', 'ask', 'last', 'implied_volatility', 'delta', 'volume', 'open_interest']
            check(f'{t}.旧报价清空', ch[fields].isna().all().all())
            check(f'{t}.禁止选约', not surf.quote_valid.any() and not rec[rec.ticker == t].contract.notna().any())
            check(f'{t}.缺报价披露', t in html and '已清空旧行情' in html)
        else:
            check(f'{t}.曲面本期', surf.quote_current.all() and surf.quote_asof.eq(D).all())
        if t in cards.index:
            eq(f'{t}.卡片股价', cards.loc[t, 'S'], r.price_quote, rtol=1e-6)
            eq(f'{t}.卡片偏离', cards.loc[t, 'over'], r.over)
    for x in adopted.itertuples():
        check(f'{x.contract}.偏贵才卖', b.loc[x.ticker, 'verdict'] == '偏贵')
        check(f'{x.contract}.窗口与覆盖', 25 <= x.dte <= 70 and x.strike >= x.S and x.contracts_20 >= 0)
        check(f'{x.contract}.底价', x.limit_lowest >= x.floor - 1e-9)
        check(f'{x.contract}.流动性', x.contracts_30 <= .25 * x.oi)
    transaction_path=ROOT/f'research/valuation/six_weekly_{D}/transaction_disclosure_review.json'
    if transaction_path.exists():
        transaction=json.loads(transaction_path.read_text())
        check('交易事件审阅时点',transaction['asof']==D)
        gate=transaction.get('execution_gate',{})
        if gate.get('block_new_calls'):
            check(f'{gate["ticker"]}.未计价交易禁止推荐',
                  rec[(rec.ticker==gate['ticker'])&(rec.status=='推荐')].empty)
    special = S / 'special' / D
    summary = frame(special / 'summary.csv').set_index('ticker')
    n = frame(special / 'nbis_scenarios.csv').set_index('scenario').loc['base']
    flows = frame(special / 'nbis_flows.csv')
    eq('NBIS.逐期现值', n.pv_explicit, (flows.fcff * flows.remaining_fraction / (1 + n.wacc) ** flows.time).sum())
    eq('NBIS.企业价值', n.ev, n.pv_explicit + n.pv_terminal)
    eq('NBIS.资本索偿资产', n.claim_assets, n.ev + n.cash + n.investments + n.stub_bridge)
    c = frame(special / 'crwv_main.csv')
    for x in c.itertuples():
        eq(f'CRWV.{x.ebit_multiple}.企业价值', x.exit_ev, x.ebit * x.ebit_multiple)
        eq(f'CRWV.{x.ebit_multiple}.折现', x.fair, x.exit_price / x.discount_factor)
    for t, mid in [('NBIS', n.fair), ('CRWV', (c.fair.min() + c.fair.max()) / 2)]:
        check(f'{t}.专项口径', b.loc[t, 'source'] == f'{t}专项' and b.loc[t, 'n_fam'] == 1)
        eq(f'{t}.主值独立聚合', b.loc[t, 'fair_mid'], mid)
        eq(f'{t}.专项输出', summary.loc[t, 'fair_mid'], mid)
        eq(f'{t}.专项价格', summary.loc[t, 'price'], b.loc[t, 'price_quote'])
    # 各阶段结构不同；只核验明确记录的文件路径与 sha256，不把列表当哈希。
    manifests = [S / p / 'run_manifest.json' for p in ['data','fund','valuation','options','recheck/data_audit',
        'recheck/multiples','recheck/intrinsic','recheck/method','user_band','plan','cards']]
    manifests.append(special / 'manifest.json')
    hashes = {}
    for p in manifests:
        m = json.loads(p.read_text())
        if 'asof' in m:
            check(f'{p.parent.name}.日期', m['asof'] == D)
        script_hash = m.get('script_sha256', m.get('code_sha256'))
        if isinstance(script_hash, str) and m.get('script'):
            script = ROOT / m['script']
            check(f'{p.parent.name}.主脚本哈希', script.is_file() and hashlib.sha256(script.read_bytes()).hexdigest() == script_hash)
        for group in ['inputs', 'inputs_sha256', 'code', 'code_sha256']:
            data = m.get(group, {})
            if not isinstance(data, dict):
                continue
            for name, value in data.items():
                path = value.get('path', name) if isinstance(value, dict) else name
                h = value.get('sha256') if isinstance(value, dict) else value
                if not isinstance(h, str) or len(h) != 64:
                    continue
                fp = ROOT / path
                if path not in hashes and fp.is_file():
                    hashes[path] = hashlib.sha256(fp.read_bytes()).hexdigest()
                check(f'{p.parent.name}.hash.{path}', hashes.get(path) == h)
    out = ROOT / 'research/cc14/V_current_week_checks.csv'
    pd.DataFrame(checks).to_csv(out, index=False)
    failures = [f"{x['check']}: {x['detail']}" for x in checks if not x['passed']]
    for x in failures:
        print('FAIL', x)
    print(f'本周核查 {len(checks)} 项，失败 {len(failures)} 项')
    return VS.finish(ROOT / 'research/cc14', 'current_week', len(checks), failures,
                     '核验时点、转录、门禁与来源哈希；不证明估值假设或未来收益正确。', outputs=[out])


if __name__ == '__main__':
    sys.exit(main())
