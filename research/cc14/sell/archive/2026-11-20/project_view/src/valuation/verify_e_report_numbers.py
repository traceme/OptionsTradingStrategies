"""核对 research/phaseA/E_valuation_methods.md（OPT-08 修订与 §6 快照）里的数字与脚本输出一致。

期望值现场从 CSV 读取、按正文的舍入格式化，再在正文（"## 修订记录"之前）里查找该字符串；不写死结果。
依赖：先运行 src/valuation/e_report_facts.py、src/valuation/consensus_snapshot_20260925.py、src/check_market_caps.py。
另外检查：正文与修订记录都不出现旧权重口径的专名；§6.2 表逐格与 E_snapshot_2026-09-25.csv 一致；
research/strategy/valuation_note_template.md 的股本陷阱与样例数字；check_market_caps 的四个警告。
失败时退出码 1。
"""
from pathlib import Path
import re
import sys
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
PH = ROOT / 'research' / 'phaseA'
doc = (PH / 'E_valuation_methods.md').read_text(encoding='utf-8')
body = doc.split('## 修订记录')[0]
facts = pd.read_csv(PH / 'E_fact_checks.csv').set_index('item')['value']
snap = pd.read_csv(PH / 'E_snapshot_2026-09-25.csv').set_index('ticker')
vend = pd.read_csv(PH / 'E_snapshot_vendor_fields.csv').set_index('ticker')
caps = pd.read_csv(PH / 'E_market_caps_check.csv').set_index('ticker')

fails, n = [], 0


def f(item):
    return float(facts[item])


def need(label, s, where=body):
    global n
    n += 1
    if s not in where:
        fails.append(f'{label}: 正文找不到 "{s}"')


yi = lambda x: f'{x / 1e2:,.0f} 亿'           # 百万美元 → 亿
pct = lambda x, d=1: f'{x * 100:.{d}f}%'

# --- INTC 价格 ---
need('INTC 2/2 收盘', f"{f('INTC 收盘 2026-02-02'):.2f}")
need('INTC 9/25 收盘', f"{f('INTC 收盘 2026-09-25'):.2f}")
need('INTC 2/2 起涨幅', f"+{f('INTC 涨幅 2026-02-02→09-25') * 100:.0f}%")
need('INTC 2–9 月低点', f"{f('INTC 2026-02-01 至 09-25 最低收盘'):.2f}")
need('INTC 3/30 起涨幅', f"+{f('INTC 涨幅 2026-03-30 低点→09-25') * 100:.0f}%")
# --- INTC 股本 ---
need('INTC 封面', f"{f('INTC 10-Q 封面流通股（2026-07-17）'):,.0f}M")
need('INTC 8 月发行', f"{int(f('INTC 2026-08 发行 + 超额配售')):,}")
need('INTC 时点股数', f"{int(f('INTC 时点基本股数（封面 + 8 月发行）')):,}")
need('INTC 权证占比', f"约占基本股数 {pct(f('INTC 政府权证占时点基本股数'))}")
need('INTC 托管负债', f"{float(facts['INTC 托管衍生负债（2026-06-27）']) * 10:.0f} 亿托管衍生负债")
# --- CRWV ---
need('CRWV 债务', f"债务 {yi(f('CRWV 债务（有追索 + 无追索，流动 + 非流动）'))}")
need('CRWV 经营租赁', f"经营租赁 {yi(f('CRWV 经营租赁负债'))}")
need('CRWV 融资租赁', f"融资租赁 {yi(f('CRWV 融资租赁负债'))}")
need('CRWV 合计', f"合计 {yi(f('CRWV 债务 + 全部租赁'))}")
need('CRWV 市值', f"市值 {yi(f('CRWV 市值（yfinance，9/25 收盘 87.59）'))}")
need('CRWV 现金', f"现金及有价证券 {f('CRWV 现金及等价物 + 有价证券（不含受限现金）') / 100:.1f} 亿")
need('CRWV 弹性含租赁', f"含全部租赁约 {f('CRWV 股价弹性 市值/EV（含全部租赁）'):.2f}")
need('CRWV 弹性只债务', f"只算债务约 {f('CRWV 股价弹性 市值/EV（只算债务）'):.2f}")
need('CRWV EV/市值 债务', f"{f('CRWV EV/市值（只算债务）'):.2f} 倍")
need('CRWV EV/市值 含租赁', f"{f('CRWV EV/市值（含全部租赁）'):.2f} 倍")
# --- CBRS ---
need('CBRS 总股本', f"{int(f('CBRS 总股本（A+B+N）')):,}")
need('CBRS 潜在股', f"{f('CBRS 6/30 被排除的潜在普通股合计') / 1e4:,.1f} 万股潜在普通股")
need('CBRS 上限', f"约 {f('CBRS 上限：总股本 + 全部潜在股 × 206.75') * 10:.0f} 亿")
need('CBRS 卡片', f"财经卡片 {vend.loc['CBRS', 'card_mktcap'] / 1e8:.0f} 亿")
need('CBRS 卡片隐含股数', f"{int(vend.loc['CBRS', 'card_implied_shares']):,} 股 = Q2 基本加权股数")
assert int(vend.loc['CBRS', 'card_implied_shares']) == int(f('CBRS 2026Q2 基本加权股数'))
# --- GOOGL ---
need('GOOGL H1 其他收益', f"{f('GOOGL 其他收益 2026H1') / 100:,.0f} 亿美元其他收益")
need('GOOGL 占税前', f"占 H1 税前利润 {pct(f('GOOGL 其他收益占 2026H1 税前利润'))}")
pref = str(facts['GOOGL 6.25% 强制可转换优先股（股数 / 清算价 / 账面）']).split(' / ')
need('GOOGL 优先股', f"{int(pref[0]) * 100:,} 万股 × 清算价 {pref[1]} 美元，账面 {float(pref[2].replace(',', '')) / 100:.2f} 亿美元")
need('GOOGL 供应商 P/E', f"FY2026 P/E {snap.loc['GOOGL', 'pe_fy1']:.1f}x")
need('GOOGL 卡片 P/E', f"TTM P/E {vend.loc['GOOGL', 'card_pe']:.1f}x")
# --- MU ---
need('MU FY2027 P/E', f"前推 P/E {snap.loc['MU', 'pe_fy2']:.1f}x = 9/25 收盘 {snap.loc['MU', 'close_2026_09_25']:,.2f}")
need('MU FY2027 EPS', f"EPS {snap.loc['MU', 'eps_fy2']:.2f}，S&P Global 经 stockanalysis，更新日 {snap.loc['MU', 'vendor_last_updated']}")
need('MU FY2026 P/E', f"{snap.loc['MU', 'pe_fy1']:.1f}x 不是前推值")
# --- INTC 目标价、CBRS 16.6x ---
need('INTC 目标价', f"目标价均值 {snap.loc['INTC', 'pt_mean']:.2f}（S&P Global 经 stockanalysis，{int(snap.loc['INTC', 'pt_analysts'])} 位分析师，更新日 {snap.loc['INTC', 'vendor_last_updated']}）")
need('CBRS FY2027 P/S', f"FY2027 收入 = {snap.loc['CBRS', 'ps_fy2']:.1f}x（CBRS 页面更新日 {snap.loc['CBRS', 'vendor_last_updated']}）")
# --- 13F 权重 ---
w = pd.read_csv(ROOT / 'data' / 'portfolio_weights.csv').set_index('ticker')
for t in ['TSM', 'INTC', 'NVDA', 'MU', 'NBIS', 'CRWV', 'LITE', 'GOOGL', 'CBRS', 'HBM']:
    need(f'weight {t}', f"{t} {pct(w.loc[t, 'weight'])}")
for t in ['TSM', 'INTC', 'NVDA']:
    need(f'weight_marked_now {t}', f"{t} {pct(w.loc[t, 'weight_marked_now'])}")
need('pct_of_fund TSM', f"TSM {pct(w.loc['TSM', 'pct_of_fund'])}")
need('pct_of_fund INTC', f"INTC {pct(w.loc['INTC', 'pct_of_fund'], 2)}")
need('TSM+INTC', f"TSM + INTC 合计 {pct(f('13F weight：TSM+INTC'))}")
need('小四只', f"CRWV + NBIS + LITE + CBRS 合计 {pct(f('13F weight：CRWV+NBIS+LITE+CBRS'))}")
need('§3 四只', f"上表 4 只合计 {pct(f('13F weight：INTC+CRWV+NBIS+CBRS'))}")
need('§3 三只', f"CBRS / CRWV / NBIS 合计 {pct(f('13F weight：CBRS+CRWV+NBIS'))}")
need('§3 marked', f"列 `weight_marked_now` 为 {pct(f('13F weight_marked_now：INTC+CRWV+NBIS+CBRS'))} 与 {pct(f('13F weight_marked_now：INTC'))}")
# --- market_caps 检查 ---
for t in ['GOOGL', 'CBRS', 'CRWV', 'NBIS']:
    n += 1
    if not caps.loc[t, 'warn']:
        fails.append(f'{t} 应当报警')
n += 1
if caps.warn.sum() != 4:
    fails.append(f'警告数 {caps.warn.sum()} ≠ 4')

# --- §6.2 表逐格 ---
sec = body.split('### 6.2')[1].split('### 6.3')[0]
rows = {r.split('|')[1].strip(): [c.strip() for c in r.split('|')[1:-1]] for r in sec.splitlines()
        if r.startswith('| ') and not r.startswith('| 代码') and not r.startswith('|---')}


def fmt(x, d):
    return '—' if pd.isna(x) else (f'{x:,.{d}f}'.replace('-', '−'))


for t, s in snap.iterrows():
    c = rows.get(t)
    n += 1
    if c is None:
        fails.append(f'§6.2 缺 {t}')
        continue
    upd, eps1, eps2, pe, ps, ptc = c[1], c[3], c[4], c[5], c[6], c[7]
    checks = [(upd == s.vendor_last_updated, '更新日'),
              (eps1.startswith(fmt(s.eps_fy1, 2)), 'FY1 EPS'), (eps2.startswith(fmt(s.eps_fy2, 2)), 'FY2 EPS')]
    if not pd.isna(s.pe_fy2):
        checks.append((fmt(s.pe_fy2, 1) in pe.split(' / ')[1] if ' / ' in pe else False, 'P/E FY2'))
    if not pd.isna(s.pe_fy1) and t != 'GOOGL':
        checks.append((pe.startswith(fmt(s.pe_fy1, 1)), 'P/E FY1'))
    if not pd.isna(s.pe_ntm) and t != 'GOOGL':
        checks.append((pe.endswith(fmt(s.pe_ntm, 1)), 'P/E NTM'))
    if not pd.isna(s.ps_fy1):
        d = 2 if s.ps_fy1 < 5 else 1
        checks.append((ps == f'{fmt(s.ps_fy1, d)} / {fmt(s.ps_fy2, d)}', 'P/S'))
    pt_d = 0 if s.pt_mean >= 1000 else 2
    checks.append((ptc == f'{s.pt_mean:,.{pt_d}f}（{int(s.pt_analysts)}）', '目标价'))
    for ok, lab in checks:
        n += 1
        if not ok:
            fails.append(f'§6.2 {t} {lab} 不一致：表内 "{c}"')

# --- 估值说明模板（research/strategy/valuation_note_template.md） ---
tpl = (ROOT / 'research' / 'strategy' / 'valuation_note_template.md').read_text(encoding='utf-8')
T = lambda lab, s_: need('模板 ' + lab, s_, tpl)
ts3 = str(facts['Codex INTC 终值占经营价值（非停滞情景，g=3%，WACC 8/10/12%）']).replace('%', '').split('–')
tsa = str(facts['Codex INTC 终值占经营价值（非停滞情景，全部敏感性格点）']).replace('%', '').split('–')
T('终值占比 g3', f"终值占经营价值 {float(ts3[0]):.0f}–{float(ts3[1]):.0f}%")
T('终值占比 全格点', f"为 {float(tsa[0]):.0f}–{float(tsa[1]):.0f}%")
lo, hi = str(facts['Codex INTC 每股值区间（全部敏感性格点）']).split('–')
T('每股区间', f"从 {lo} 到 {hi} 美元")
for sc in ['stalled', 'repair', 'strong', 'breakthrough']:
    T(f'{sc} 10%', f"{f(f'Codex INTC {sc} 每股值（WACC 10%, g 3%）'):.2f}")
T('强转型 8/10/12', str(facts['Codex INTC strong 每股值 WACC 8/10/12%（g 3%）']))
rv = [float(x) for x in str(facts['Codex INTC 反向估值：现价 123 所需 2032 FCFF（WACC 8/10/12%）']).split(' / ')]
T('反向 FCFF', ' / '.join(f'{x * 10:.0f}' for x in rv) + ' 亿美元')
T('INTC 时点股数', f"{int(f('INTC 时点基本股数（封面 + 8 月发行）')):,} 股")
T('INTC 托管重估', f"{f('INTC 2026Q2 托管股重估损失') / 100:.2f} 亿美元托管股重估损失")
T('INTC 权证占比', f"约占时点基本股数的 {pct(f('INTC 政府权证占时点基本股数'))}")
T('LITE 优先股', f"{int(f('LITE Series A 可转换优先股（2026-03-02 发行给 NVIDIA）')):,} 股")
lite_cv = float(str(facts['LITE 可转债假设转股（Q4 FY2026 非 GAAP 稀释调整）']).split('= ')[1])
T('LITE 可转债', f"约 {lite_cv * 100:,.0f} 万股当量")
T('LITE 债务终止', f"{float(facts['LITE FY2026 Q4 可转债权益化的债务终止损失']) * 10:.0f} 亿美元可转债权益化")
T('CBRS OpenAI 已行权', f"{int(f('CBRS OpenAI 权证 7 月已行权股数')):,} 股")
T('CBRS OpenAI 总额', f"{int(f('CBRS OpenAI 权证总额')):,} 股")
T('CBRS 或有权证', f"{f('CBRS 6/30 或有权证（未归属）') / 1000:,.0f} 千股")
T('CBRS 潜在股', f"{f('CBRS 6/30 被排除的潜在普通股合计') / 1000:,.0f} 千股")
T('CBRS 上限', f"约 {f('CBRS 上限：总股本 + 全部潜在股 × 206.75') * 10:.0f} 亿美元")
T('GOOGL 其他收益', f"{f('GOOGL 其他收益 2026H1') / 100:,.0f} 亿美元")
T('GOOGL 占税前', pct(f('GOOGL 其他收益占 2026H1 税前利润')))
T('GOOGL 融资', f"{float(facts['GOOGL 2026-06 股权融资净额']) * 10:.0f} 亿美元")
for t_, r_ in [('GOOGL', 2.08), ('CBRS', 2.12), ('CRWV', 1.20), ('NBIS', 1.14)]:
    T(f'{t_} 股数比', f"{t_} ×{caps.loc[t_, 'ratio_implied_to_column']:.2f}")
    n += 1
    if round(caps.loc[t_, 'ratio_implied_to_column'], 2) != r_:
        fails.append(f'{t_} 股数比 {caps.loc[t_, "ratio_implied_to_column"]} ≠ 验收值 {r_}')

# --- 旧口径专名 ---
n += 1
if '市值线性' in doc:
    fails.append('全文仍出现"市值线性"')

print(f'{n} 项检查，{len(fails)} 项失败')
for x in fails:
    print('FAIL', x)
sys.exit(1 if fails else 0)
