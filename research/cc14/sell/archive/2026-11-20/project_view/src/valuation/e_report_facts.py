"""E 报告事实修正（OPT-08）与估值模板样例（OPT-11）所用数字的唯一出处。

只读：本项目 data/ 与 Codex 存档（与本项目同级的 OptionsTradingStrategies-codex 目录，只读）。
不抓取网络，不改任何输入。
写：research/phaseA/E_fact_checks.csv（item, value, unit, source, locator, note）。

一手资料的数字从 Codex 存档原文里用正则现场解析（不手抄），并记录文件行号；
页面副本自带的 "Lnnn:" 标号另记为 page_label。
"""
from pathlib import Path
import hashlib
import json
import re
import sys
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CX = Path(__file__).resolve().parents[3] / 'OptionsTradingStrategies-codex'  # 同级目录下的 Codex 研究（只读）
RAW = CX / 'work' / 'raw'
FOLLOW = RAW / '2026-09-27-intc-followup'
OUT = ROOT / 'research' / 'phaseA' / 'E_fact_checks.csv'

rows = []


def add(item, value, unit, source, locator='', note=''):
    rows.append(dict(item=item, value=value, unit=unit, source=str(source).replace(str(CX) + '/', 'CX/')
                     .replace(str(ROOT) + '/', ''), locator=locator, note=note))


def find(path, pattern, nth=0):
    """返回 (文件行号, 行文本)；pattern 为正则，取第 nth 个命中。"""
    lines = [re.sub(r'[\u00a0\u2009\u202f]', ' ', ln) for ln in path.read_text(encoding='utf-8').splitlines()]
    hits = [(i, ln) for i, ln in enumerate(lines, 1) if re.search(pattern, ln)]
    if len(hits) <= nth:
        raise SystemExit(f'未找到 {pattern!r} 于 {path}')
    return hits[nth]


def nums(text):
    """行内全部数字（去千分位），忽略页标号 Lnnn。"""
    text = re.sub(r'^L\d+:\s*', '', text)
    return [float(x.replace(',', '')) for x in re.findall(r'(?<![\w.])\d[\d,]*\.?\d*', text)]


def loc(path, i, text):
    m = re.match(r'^(L\d+):', text)
    return f'文件第 {i} 行' + (f'（页内标号 {m.group(1)}）' if m else '')


# ---------- A. INTC 价格与涨幅（data/aux/prices_unadj.csv 未复权收盘；INTC 2024 年起无分红） ----------
pu = pd.read_csv(ROOT / 'data' / 'aux' / 'prices_unadj.csv', parse_dates=['date'])
intc = pu[pu.ticker == 'INTC'].set_index('date')['close_raw']
c0924, c0925 = intc['2026-09-24'], intc['2026-09-25']
c0202 = intc['2026-02-02']
y26 = intc['2026-01-01':'2026-09-25']
lo_d, lo = y26.idxmin(), y26.min()
feb_sep = intc['2026-02-01':'2026-09-25']
src_pu = ROOT / 'data' / 'aux' / 'prices_unadj.csv'
add('INTC 收盘 2026-09-24', round(c0924, 2), 'USD', src_pu, 'ticker=INTC, close_raw')
add('INTC 收盘 2026-09-25', round(c0925, 2), 'USD', src_pu, 'ticker=INTC, close_raw')
add('INTC 收盘 2026-02-02', round(c0202, 2), 'USD', src_pu, 'ticker=INTC, close_raw', '2 月首个交易日')
add('INTC 2026 年内最低收盘', round(lo, 2), 'USD', src_pu, f'日期 {lo_d.date()}')
add('INTC 涨幅 2026-02-02→09-25', round(c0925 / c0202 - 1, 4), 'ratio', src_pu)
add(f'INTC 涨幅 {lo_d.date()} 低点→09-25', round(c0925 / lo - 1, 4), 'ratio', src_pu)
add('INTC 2026-02-01 至 09-25 最高收盘', round(feb_sep.max(), 2), 'USD', src_pu, f'日期 {feb_sep.idxmax().date()}')
fs_lo_d, fs_lo = feb_sep.idxmin(), feb_sep.min()
add('INTC 2026-02-01 至 09-25 最低收盘', round(fs_lo, 2), 'USD', src_pu, f'日期 {fs_lo_d.date()}', 'E 报告原文区间"2026-02 至 09"内的低点')
add(f'INTC 涨幅 {fs_lo_d.date()} 低点→09-25', round(c0925 / fs_lo - 1, 4), 'ratio', src_pu)
pc = pd.read_csv(ROOT / 'data' / 'prices_close.csv', index_col='date')
assert abs(pc.loc['2026-09-25', 'INTC'] - c0925) < 0.01, '复权与未复权 9/25 收盘不一致'

# ---------- B. INTC 股本（10-Q、8-K 原文） ----------
q = FOLLOW / 'intc-q2-10q.txt'
i, t = find(q, r'As of July 17, 2026, the registrant had outstanding')
cover_m = nums(t)[-1]
add('INTC 10-Q 封面流通股（2026-07-17）', cover_m, '百万股', q, loc(q, i, t))
off = FOLLOW / 'intc-offering-close.txt'
i1, t1 = find(off, r'210,526,315 shares of common stock at a public offering price')
i2, t2 = find(off, r'additional 31,578,947 shares')
base, green = 210_526_315, 31_578_947
add('INTC 2026-08 发行 + 超额配售', base + green, '股', off, f'文件第 {i1}、{i2} 行', '8-K 2026-08-12 确认超额配售全额行使')
bridge = int(cover_m * 1e6) + base + green
mc = pd.read_csv(ROOT / 'data' / 'market_caps.csv').set_index('ticker')
shares_col = 'shares_primary_class' if 'shares_primary_class' in mc.columns else 'shares_outstanding'
add('INTC 时点基本股数（封面 + 8 月发行）', bridge, '股', f'{q.name} + {off.name}',
    '', f'market_caps.csv 股数列 {int(mc.loc["INTC", shares_col]):,}；差 {bridge - int(mc.loc["INTC", shares_col]):,}')
i, t = find(q, r'Escrowed Shares not yet released as of June 27, 2026')
m = re.search(r'Of the (\d+) million Escrowed Shares.*?, (\d+) million are considered not contingently issuable.*?remaining (\d+) million', t)
add('INTC 托管股合计 / 非条件 / 条件（2026-06-27）', f'{m.group(1)} / {m.group(2)} / {m.group(3)}', '百万股', q, loc(q, i, t),
    '非条件部分已计入基本 EPS 分母；条件部分随 DOC 拨款释放')
i, t = find(q, r'Weighted average shares of common stock outstanding—basic')
add('INTC Q2 基本加权股数', nums(t)[0], '百万股', q, loc(q, i, t), '= 流通股均值 + 7,100 万非条件托管股；不是时点股数')
i, t = find(q, r'issued and outstanding \(')
add('INTC 资产负债表流通股（2026-06-27）', nums(t)[0], '百万股', q, loc(q, i, t), '不含尚未释放的托管股')
i, t = find(q, r'warrants to the DOC to purchase up to')
w = re.search(r'up to (\d+) million shares .*?at \$([\d.]+) per share', t)
add('INTC 政府权证（股数 / 行权价）', f'{w.group(1)} / {w.group(2)}', '百万股 / USD', q, loc(q, i, t),
    '仅在 Intel 对代工业务直接或间接持股 <51% 时可行使；不计入基本与稀释 EPS')
add('INTC 政府权证占时点基本股数', round(float(w.group(1)) * 1e6 / bridge, 4), 'ratio', q, loc(q, i, t))
i, t = find(q, r'fair value of the Escrowed Shares derivative liability was \$')
add('INTC 托管衍生负债（2026-06-27）', re.search(r'derivative liability was \$([\d.]+) billion', t).group(1), '十亿美元', q, loc(q, i, t),
    '若托管股按股计入，不再从负债端重复扣')
fy = FOLLOW / 'intc-fy2025.txt'
i, t = find(fy, r'sale of \$5\.0 billion of Intel common stock to NVIDIA was completed')
add('INTC 对 NVDA 发行 50 亿美元普通股已完成', 'yes', '', fy, loc(fy, i, t), '已在流通股内，不另加')

# ---------- C. CRWV 资产负债表（2026-06-30，季报新闻稿） ----------
f1 = RAW / 'fundamentals_1.txt'
crwv = {}
for key, pat in [('recourse_cur', r'Recourse debt, current'), ('nonrecourse_cur', r'Non-recourse debt, current'),
                 ('recourse_nc', r'Recourse debt, non-current'), ('nonrecourse_nc', r'Non-recourse debt, non-current'),
                 ('oplease_cur', r'Operating lease liabilities, current'), ('oplease_nc', r'Operating lease liabilities, non-current'),
                 ('finlease_cur', r'Finance lease liabilities, current'), ('finlease_nc', r'Finance lease liabilities, non-current'),
                 ('cash', r'^L\d+: Cash and cash equivalents  \|'), ('mkt_sec', r'^L\d+: Marketable securities'),
                 ('restricted_cur', r'Restricted cash and cash equivalents, current'),
                 ('restricted_nc', r'Restricted cash and cash equivalents, non-current')]:
    i, t = find(f1, pat)
    v = nums(t)[0]  # 第一列 = 2026-06-30
    crwv[key] = v
    crwv[key + '_loc'] = loc(f1, i, t)
debt = crwv['recourse_cur'] + crwv['nonrecourse_cur'] + crwv['recourse_nc'] + crwv['nonrecourse_nc']
opl = crwv['oplease_cur'] + crwv['oplease_nc']
fnl = crwv['finlease_cur'] + crwv['finlease_nc']
cash = crwv['cash'] + crwv['mkt_sec']
rcash = crwv['restricted_cur'] + crwv['restricted_nc']
mcap = float(mc.loc['CRWV', 'market_cap_usd']) / 1e6
span = f"{crwv['recourse_cur_loc']} 至 {crwv['finlease_nc_loc']}"
add('CRWV 债务（有追索 + 无追索，流动 + 非流动）', debt, '百万美元', f1, span,
    f"{crwv['recourse_cur']:.0f}+{crwv['nonrecourse_cur']:.0f}+{crwv['recourse_nc']:.0f}+{crwv['nonrecourse_nc']:.0f}")
add('CRWV 经营租赁负债', opl, '百万美元', f1, span, f"{crwv['oplease_cur']:.0f}+{crwv['oplease_nc']:.0f}")
add('CRWV 融资租赁负债', fnl, '百万美元', f1, span, f"{crwv['finlease_cur']:.0f}+{crwv['finlease_nc']:.0f}")
add('CRWV 债务 + 全部租赁', debt + opl + fnl, '百万美元', f1, span, '原 E 报告"约 516 亿（含融资租赁）"即此合计')
add('CRWV 现金及等价物 + 有价证券（不含受限现金）', cash, '百万美元', f1, f"{crwv['cash_loc']}；{crwv['mkt_sec_loc']}")
add('CRWV 受限现金（流动 + 非流动）', rcash, '百万美元', f1, f"{crwv['restricted_cur_loc']}；{crwv['restricted_nc_loc']}", '敏感性用')
add('CRWV 市值（yfinance，9/25 收盘 87.59）', round(mcap, 1), '百万美元', ROOT / 'data' / 'market_caps.csv', 'market_cap_usd',
    '隐含 551.5M 股，与 Q2 加权 551M 一致')
for lab, lev in [('含全部租赁', debt + opl + fnl), ('只算债务', debt), ('债务 + 融资租赁', debt + fnl)]:
    ev = mcap + lev - cash
    add(f'CRWV 股价弹性 市值/EV（{lab}）', round(mcap / ev, 3), 'ratio', f1, '', f'EV = {ev:,.0f} 百万美元（市值 + 负债 − 现金及有价证券）')
    add(f'CRWV EV/市值（{lab}）', round(ev / mcap, 3), 'ratio', f1, '', '= 1 / 弹性')
    ev2 = ev - rcash
    add(f'CRWV 股价弹性 市值/EV（{lab}，另扣受限现金）', round(mcap / ev2, 3), 'ratio', f1, '', '敏感性')

# ---------- D. CBRS 股本与完全稀释上限 ----------
cq = FOLLOW / 'CBRS-10q.txt'
i, t = find(cq, r'As of August 5, 2026, the registrant had outstanding')
cls = [int(x.replace(',', '')) for x in re.findall(r'([\d,]{6,}) shares of Class', t)]
tot = sum(cls)
add('CBRS 10-Q 封面 A / B / N（2026-08-05）', ' / '.join(f'{x:,}' for x in cls), '股', cq, loc(cq, i, t))
add('CBRS 总股本（A+B+N）', tot, '股', cq, loc(cq, i, t))
i, t = find(cq, r'Total potential common stock excluded')
t2 = cq.read_text(encoding='utf-8').splitlines()[i]  # 数字在下一行（文件第 i+1 行），单位千股
pot = nums(t2)[0] * 1000
add('CBRS 6/30 被排除的潜在普通股合计', pot, '股', cq, f'文件第 {i}–{i+1} 行',
    '含 2,610.8 万或有权证、期权 2,379.7 万、RSU 1,653.2 万、PRSU 900 万、提前行权 57.4 万')
i0, _ = find(cq, r'^Weighted average shares outstanding\s*$')
_cl = cq.read_text(encoding='utf-8').splitlines()
i = next(k for k in range(i0, i0 + 6) if _cl[k].startswith('Basic')) + 1  # 转成 1 起的行号
t = _cl[i - 1]
add('CBRS 2026Q2 基本加权股数', nums(t)[0] * 1000, '股', cq, loc(cq, i, t), '期间加权，不是时点股数；财经卡片市值用的就是它')
px_cbrs = float(mc.loc['CBRS', 'price'])
add('CBRS 基本市值（总股本 × 206.75）', round(tot * px_cbrs / 1e9, 2), '十亿美元', cq, '', 'yfinance market_cap_usd 49.12B 与此一致')
add('CBRS 上限：总股本 + 全部潜在股 × 206.75', round((tot + pot) * px_cbrs / 1e9, 1), '十亿美元', cq, '',
    '把 6/30 全部潜在股加到 8/5 股本上，是高估的上限（部分已在 7 月行权）')
add('CBRS 860 亿所需股价（按总股本 + 全部潜在股）', round(86e9 / (tot + pot), 1), 'USD', cq)
add('CBRS 860 亿所需股数（按 206.75）', round(86e9 / px_cbrs / 1e6, 1), '百万股', cq)

# ---------- E. GOOGL 2026Q2 财报（8-K 附件 99.1） ----------
f0 = RAW / 'fundamentals_0.txt'
i, t = find(f0, r'^L\d+: Other income \(expense\), net  \| \d')
oie = nums(t)
add('GOOGL 其他收益 2026Q2', oie[1], '百万美元', f0, loc(f0, i, t), '列序：Q2-25, Q2-26, H1-25, H1-26')
add('GOOGL 其他收益 2026H1', oie[3], '百万美元', f0, loc(f0, i, t))
i2, t2 = find(f0, r'Other income reflected a net gain')
add('GOOGL 其他收益性质', 'primarily net unrealized gains on equity securities', '', f0, loc(f0, i2, t2))
i, t = find(f0, r'^L\d+: Income from operations')
add('GOOGL 经营利润 2026H1', nums(t)[3], '百万美元', f0, loc(f0, i, t))
i, t = find(f0, r'^L\d+: Income before income taxes')
pti = nums(t)[3]
add('GOOGL 其他收益占 2026H1 税前利润', round(oie[3] / pti, 4), 'ratio', f0, loc(f0, i, t))
i, t = find(f0, r'^L\d+: Diluted net income per common share  \|', nth=1)  # 第 2 处 = 完整利润表（4 列）
add('GOOGL 2026H1 稀释 EPS', nums(t)[3], 'USD', f0, loc(f0, i, t))
i, t = find(f0, r'mandatory convertible preferred stock, 0 and')
pm = re.search(r'0 and (\d+) shares issued and outstanding.*?liquidation preference of \$([\d,]+) per share', t)
carry = nums(t)[-1]
add('GOOGL 6.25% 强制可转换优先股（股数 / 清算价 / 账面）', f'{pm.group(1)} / {pm.group(2)} / {carry:,.0f}',
    '百万股 / USD / 百万美元', f0, loc(f0, i, t), '2026-06 发行；清算价合计约 190 亿美元')
i, t = find(f0, r'In June 2026, we issued a combination of Class A stock and Class C stock and mandatory convertible')
add('GOOGL 2026-06 股权融资净额', re.search(r'\$([\d.]+) billion', t).group(1), '十亿美元', f0, loc(f0, i, t), '另有 400 亿美元 ATM')

# ---------- E2. 股本陷阱清单用（OPT-11 模板） ----------
i, t = find(q, r'^Gain \(loss\) on mark-to-market of Escrowed Shares\(')
add('INTC 2026Q2 托管股重估损失', nums(t)[0], '百万美元', q, loc(q, i, t), '非经营项；剔除它理解经营，但托管股的稀释不因此消失')
i, t = find(cq, r'In July 2026, the OpenAI Warrant was partially exercised')
add('CBRS OpenAI 权证 7 月已行权股数', int(re.search(r'purchase ([\d,]+) shares', t.split('In July 2026')[1]).group(1).replace(',', '')),
    '股', cq, loc(cq, i, t), '已含在 8/5 封面 N 类股数内，不重复计')
i, t = find(cq, r'issued to OpenAI a warrant to purchase an aggregate of up to')
add('CBRS OpenAI 权证总额', int(re.search(r'up to ([\d,]+) shares', t).group(1).replace(',', '')), '股', cq, loc(cq, i, t))
i, t = find(cq, r'^Contingently issuable warrants')
t2 = cq.read_text(encoding='utf-8').splitlines()[i]
add('CBRS 6/30 或有权证（未归属）', nums(t2)[0] * 1000, '股', cq, f'文件第 {i}–{i+1} 行', '条件性，单列情景')
lr = FOLLOW / 'LITE-release.txt'
i, t = find(lr, r'assumed conversion of our outstanding convertible notes of about')
m = re.search(r'convertible notes of about ([\d.]+) million shares reduced by ([\d.]+) million shares', t)
add('LITE 可转债假设转股（Q4 FY2026 非 GAAP 稀释调整）', f'{m.group(1)} − {m.group(2)} = {float(m.group(1)) - float(m.group(2)):.1f}',
    '百万股', lr, loc(lr, i, t), '期间加权口径，时点当量待核')
i, t = find(lr, r'one-time, non-cash loss on debt extinguishment of \$')
add('LITE FY2026 Q4 可转债权益化的债务终止损失', re.search(r'extinguishment of \$([\d.]+) billion', t).group(1), '十亿美元', lr, loc(lr, i, t),
    '非现金、非经营；转股带来的股权让渡要保留')
lp = FOLLOW / 'web-latest-primary-details.json'
jt = lp.read_text(encoding='utf-8')
m = re.search(r'completed the issuance and sale of ([\d,]+) shares of the Company\S{1,6}s Series A Convertible Preferred Stock', jt)
add('LITE Series A 可转换优先股（2026-03-02 发行给 NVIDIA）', int(m.group(1).replace(',', '')), '股', lp,
    'JSON 内 8-K 文本 Item 3.02', '1:1 转换为普通股（同一 8-K 的 Certificate of Designation）')

# ---------- F. 权重（13F 与旧市值代理） ----------
pw = pd.read_csv(ROOT / 'data' / 'portfolio_weights.csv').set_index('ticker')
pm_ = pd.read_csv(ROOT / 'data' / 'portfolio_weights_mcap.csv').set_index('ticker')
groups = {'NVDA+GOOGL+TSM+MU': ['NVDA', 'GOOGL', 'TSM', 'MU'], 'CRWV+NBIS+LITE+CBRS': ['CRWV', 'NBIS', 'LITE', 'CBRS'],
          'CBRS+CRWV+NBIS': ['CBRS', 'CRWV', 'NBIS'], 'INTC': ['INTC'], 'TSM': ['TSM'],
          'INTC+CRWV+NBIS+CBRS': ['INTC', 'CRWV', 'NBIS', 'CBRS'], 'TSM+INTC': ['TSM', 'INTC'],
          'LITE+CBRS': ['LITE', 'CBRS'], 'GOOGL': ['GOOGL']}
for g, tk in groups.items():
    for col in ['weight', 'weight_marked_now', 'pct_of_fund']:
        add(f'13F {col}：{g}', round(pw.loc[tk, col].sum(), 6), 'ratio', ROOT / 'data' / 'portfolio_weights.csv', f'列 {col}')
    add(f'旧市值代理 weight：{g}', round(pm_.loc[tk, 'weight'].sum(), 6), 'ratio', ROOT / 'data' / 'portfolio_weights_mcap.csv',
        '列 weight', '只用于核对原文数字的来历')

# ---------- G. Codex INTC 估值卡（样例用：终值占比与区间） ----------
cd = CX / 'work' / 'data' / '2026-09-27-intc-followup'
val = json.loads((cd / 'valuation.json').read_text())
for sc, r in val['results'].items():
    add(f'Codex INTC {sc} 每股值（WACC {r["wacc"]:.0%}, g 3%）', round(r['value_per_share'], 2), 'USD', cd / 'valuation.json',
        f'results.{sc}', f'终值占经营价值 {r["terminal_pv_share"]:.1%}')
sens = json.loads((cd / 'valuation_sensitivity.json').read_text())
nonstall = [s for s in sens if s['scenario'] != 'stalled' and s['terminal_pv_share'] is not None]
ts = [s['terminal_pv_share'] for s in nonstall]
vps = [s['value_per_share'] for s in sens]
ts3 = [s['terminal_pv_share'] for s in nonstall if abs(s['g'] - 0.03) < 1e-9]
add('Codex INTC 终值占经营价值（非停滞情景，g=3%，WACC 8/10/12%）', f'{min(ts3):.1%}–{max(ts3):.1%}', 'ratio',
    cd / 'valuation_sensitivity.json', f'{len(ts3)} 个格点', 'Codex 个案卡 L90 写"约 83%—90%"')
add('Codex INTC 终值占经营价值（非停滞情景，全部敏感性格点）', f'{min(ts):.1%}–{max(ts):.1%}', 'ratio',
    cd / 'valuation_sensitivity.json', f'{len(nonstall)} 个格点',
    '停滞情景经营价值很小（约 51 亿美元），终值占比约 100%，不具可比性，单列')
add('Codex INTC 每股值区间（全部敏感性格点）', f'{min(vps):.2f}–{max(vps):.2f}', 'USD', cd / 'valuation_sensitivity.json',
    f'{len(sens)} 个格点', '不是置信区间')
grid = {(s['scenario'], s['wacc'], s['g']): s['value_per_share'] for s in sens}
for sc in ['repair', 'strong', 'breakthrough']:
    vals = [grid.get((sc, w, 0.03)) for w in (0.08, 0.10, 0.12)]
    if all(v is not None for v in vals):
        add(f'Codex INTC {sc} 每股值 WACC 8/10/12%（g 3%）', ' / '.join(f'{v:.2f}' for v in vals), 'USD',
            cd / 'valuation_sensitivity.json')
rev = json.loads((cd / 'reverse_valuation.json').read_text())
add('Codex INTC 反向估值：现价 123 所需 2032 FCFF（WACC 8/10/12%）',
    ' / '.join(f'{r["required_2032_fcff"]:.1f}' for r in rev), '十亿美元', cd / 'reverse_valuation.json', '',
    f'强转型情景自身 2032 FCFF {rev[0]["strong_2032_fcff"]:.1f}')
bridge_v = val['bridge']
add('Codex INTC 经济股数（基本 + 全部托管股）', round(bridge_v['economic_shares_billion'], 4), '十亿股', cd / 'valuation.json',
    'bridge', f'基本 {bridge_v["basic_shares_billion"]} + 托管 {bridge_v["escrow_billion"]}；权证 {bridge_v["conditional_control_warrants_billion"]} 单列；'
              f'托管负债 {bridge_v["escrow_liability_not_also_subtracted"]} 不重复扣')

# ---------- H. 原文件指纹 ----------
for p in [q, off, fy, f1, cq, f0, lr, lp, cd / 'valuation.json', cd / 'valuation_sensitivity.json', cd / 'reverse_valuation.json',
          CX / 'work' / 'scripts' / 'intc_case_20260927.py', CX / 'outputs' / 'INTC完整个案-估值与备兑补偿审计-2026-09-27.md']:
    add(f'sha256 {p.name}', hashlib.sha256(p.read_bytes()).hexdigest(), 'sha256', p, '',
        f'mtime {pd.Timestamp(p.stat().st_mtime, unit="s", tz="UTC").tz_convert("Asia/Shanghai"):%Y-%m-%d %H:%M} +08:00')

out = pd.DataFrame(rows)
out.to_csv(OUT, index=False)
pd.set_option('display.width', 250, 'display.max_colwidth', 90, 'display.max_rows', 500)
print(out[['item', 'value', 'unit', 'locator']].to_string(index=False))
print(f'\n{len(out)} 行 → {OUT.relative_to(ROOT)}')
sys.exit(0)
