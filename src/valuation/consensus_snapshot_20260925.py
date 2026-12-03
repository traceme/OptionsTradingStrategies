"""E 报告 §6"当前快照（2026-09-25，不能回测）"的数字出处（OPT-11）。

只读 Codex 存档的供应商页面副本，不抓网络：
  CX/work/raw/consensus-{tsm-googl,mu-intc,crwv-nbis,hbm-cbrs}.txt、forecast-pages.txt（NVDA、LITE、MU）
  —— stockanalysis.com /forecast 页面；页面自述预测数据来自 S&P Global Market Intelligence，
     "Last updated" 为供应商更新日，"Last checked" 为页面核对日。
  CX/work/raw/finance-snapshot-20260927.txt —— 搜索引擎财经卡片（只用来展示供应商字段错误）。
以及本项目 data/prices_close.csv（9/25 收盘）、data/market_caps.csv（yfinance 市值，全部股类）。

写：research/phaseA/E_snapshot_2026-09-25.csv、research/phaseA/E_snapshot_vendor_fields.csv。

口径：
- P/E_FY = 9/25 收盘 ÷ 供应商该财年 EPS（非 GAAP 调整口径，页面注明）。EPS ≤ 0 不算。
- NTM EPS（本项目日历化）= w·FY1 + (1−w)·FY2，w = (FY1 截止日 − 2026-09-25) / 365；FY1 已结束（MU）时不算。
  供应商财年截止日按页面 "Period Ending" 取（INTC 页面写 Dec 31，实际 52/53 周财年末 2026-12-26，差 5 天，忽略）。
- TSM EPS 为新台币/普通股，价格为美元/ADR（1 ADR = 5 股）：只用供应商自己给的 FY1 Forward PE，
  FY2 与 NTM 倍数按 EPS 比例换算（隐含汇率不变），不做独立汇率换算。
- P/S = yfinance 市值（全部股类，见 src/check_market_caps.py）÷ 供应商该财年收入；TSM 收入为新台币，不算。
- NTM P/E 只在 FY1、FY2 EPS 都为正时计算。
"""
from pathlib import Path
import hashlib
import re
import sys
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CX = Path(__file__).resolve().parents[3] / 'OptionsTradingStrategies-codex'  # 同级目录下的 Codex 研究（只读）
RAW = CX / 'work' / 'raw'
ASOF = pd.Timestamp('2026-09-25')
FILES = ['consensus-tsm-googl.txt', 'consensus-mu-intc.txt', 'consensus-crwv-nbis.txt', 'consensus-hbm-cbrs.txt',
         'forecast-pages.txt']
MANIFEST_SHA = {  # CX/work/migration/transfer_manifest.json 记录的 sha256（forecast-pages 不在清单内）
    'consensus-crwv-nbis.txt': '99e4f366c0d5061ac7448d631b64421c204ff508b993b612cec7d47ddcf5d88a',
    'consensus-hbm-cbrs.txt': '4b5a9ae80c51f9468f2f9f19ebefb4971254b7666b80c1d01c2d50444c26b668',
    'consensus-mu-intc.txt': '7f1ff904e29ae47c1e3b8c56395962bc769132f877ac29ca0c6fcbcf413a8c37',
    'consensus-tsm-googl.txt': 'f37417bed23d8d3c972d1a7cc3adaf5fe3f1fc9848bbe10bb39ff1717f904cdf',
    'finance-snapshot-20260927.txt': '542a32ac8e283db8a3ef691f36c4e51e877f6fe9b1a481248e05cf1669209809',
}
UNIT = {'T': 1e12, 'B': 1e9, 'M': 1e6, 'K': 1e3, '': 1.0}


def money(s):
    s = s.strip().replace(',', '').replace('$', '')
    m = re.fullmatch(r'(-?\d+(?:\.\d+)?)([TBMK]?)', s)
    return float(m.group(1)) * UNIT[m.group(2)] if m else None


def body(ln):
    return re.sub(r'^L\d+:\s?', '', ln).strip()


def blocks(path):
    """按 '... Stock Forecast ... (https://stockanalysis.com/stocks/xxx/forecast/)' 切页。"""
    lines = path.read_text(encoding='utf-8').splitlines()
    starts = [(i, re.search(r'\(([A-Z]+)\) Stock Forecast', ln).group(1)) for i, ln in enumerate(lines)
              if re.search(r'\(([A-Z]+)\) Stock Forecast.*stockanalysis\.com/stocks/\w+/forecast', ln)]
    for k, (i, tk) in enumerate(starts):
        j = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        yield tk, i + 1, lines[i:j]


def card(lines, label):
    for k, ln in enumerate(lines):
        if body(ln) == label:
            for nxt in lines[k + 1:k + 6]:
                b = body(nxt)
                if b:
                    return money(b)
    return None


def row(lines, label):
    for ln in lines:
        b = body(ln)
        if b.startswith(label + '  |'):
            return [c.strip() for c in b.split('|')[1:]]
    return None


def parse(tk, start, lines, fname):
    d = dict(ticker=tk, file=f'CX/work/raw/{fname}', page_start_line=start)
    for k, ln in enumerate(lines):
        if 'Real-Time Price' in ln:
            for nxt in lines[k + 1:k + 6]:
                v = money(body(nxt))
                if v is not None and body(nxt):
                    d['vendor_price'] = v
                    break
            break
    m = next((re.search(r'At close: (\w+ \d+, \d{4})', ln) for ln in lines if 'At close:' in ln), None)
    d['vendor_close_date'] = pd.Timestamp(m.group(1)).date().isoformat() if m else None
    m = next((re.search(r'According to (\d+) analysts.*average price target of \$([\d,]+(?:\.\d+)?)', ln) for ln in lines
              if 'According to' in ln), None)
    if m:
        d['pt_analysts'], d['pt_mean'] = int(m.group(1)), money(m.group(2))
    for lab, key in [('Revenue This Year', 'rev_fy1'), ('Revenue Next Year', 'rev_fy2'),
                     ('EPS This Year', 'eps_fy1'), ('EPS Next Year', 'eps_fy2')]:
        d[key] = card(lines, lab)
    fy, pe_end, rev = row(lines, 'Fiscal Year'), row(lines, 'Period Ending'), row(lines, 'Revenue')
    fpe, nan = row(lines, 'Forward PE'), row(lines, 'No. Analysts')
    k1 = max(i for i, v in enumerate(rev) if money(v) is not None)  # 最后一个有数的列 = FY1
    d['fy1'], d['fy1_end'] = fy[k1], pd.Timestamp(pe_end[k1]).date().isoformat()
    d['fy2'] = fy[k1 + 1] if k1 + 1 < len(fy) else None
    d['fy2_end'] = pd.Timestamp(pe_end[k1 + 1]).date().isoformat() if k1 + 1 < len(pe_end) else None
    assert abs(money(rev[k1]) - d['rev_fy1']) / d['rev_fy1'] < 0.01, f'{tk} 卡片与表格 FY1 收入不一致'
    d['vendor_fwd_pe_fy1'] = money(fpe[k1]) if fpe else None
    d['analysts_fy1'] = int(nan[k1]) if nan and nan[k1].isdigit() else None
    note = [body(ln) for ln in lines if 'based on non-GAAP' in ln]
    d['eps_basis'] = note[0] if note else ''
    d['currency'] = 'TWD' if 'currency is TWD' in d['eps_basis'] else 'USD'
    m = next((re.search(r'Last updated: (\w+ \d+, \d{4})', ln) for ln in lines if 'Last updated' in ln), None)
    d['vendor_last_updated'] = pd.Timestamp(m.group(1)).date().isoformat() if m else None
    for k, ln in enumerate(lines):
        if body(ln).startswith('Last checked'):
            nxt = next(body(x) for x in lines[k + 1:k + 4] if body(x))
            d['vendor_last_checked'] = pd.Timestamp(nxt).date().isoformat()
    return d


def main():
    px = pd.read_csv(ROOT / 'data' / 'prices_close.csv', index_col='date').loc['2026-09-25']
    mc = pd.read_csv(ROOT / 'data' / 'market_caps.csv').set_index('ticker')
    recs, seen = [], {}
    for f in FILES:
        p = RAW / f
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        if f in MANIFEST_SHA and sha != MANIFEST_SHA[f]:
            raise SystemExit(f'{f} sha256 与 Codex 迁移清单不符')
        mtime = pd.Timestamp(p.stat().st_mtime, unit='s', tz='UTC').tz_convert('Asia/Shanghai')
        for tk, start, lines in blocks(p):
            if not any(body(x).startswith('Fiscal Year  |') for x in lines):
                print(f'{tk}：{f} 第 {start} 行起的页面被截断（无财年表），跳过')
                continue
            d = parse(tk, start, lines, f)
            d['file_sha256'] = sha
            d['file_mtime_cst'] = f'{mtime:%Y-%m-%d %H:%M}'
            if tk in seen:  # 重复页：核对一致后跳过
                prev = seen[tk]
                same = all(prev[k] == d[k] for k in ['eps_fy1', 'eps_fy2', 'rev_fy1', 'pt_mean', 'vendor_last_updated'])
                print(f'{tk} 重复页（{prev["file"]} vs {d["file"]}）一致={same}')
                continue
            seen[tk] = d
            recs.append(d)

    out = []
    for d in recs:
        tk = d['ticker']
        close = float(px[tk])
        d['close_2026_09_25'] = round(close, 2)
        d['vendor_price_matches'] = abs(d.get('vendor_price', close) - close) < 0.01
        d['mktcap_usd_yf'] = float(mc.loc[tk, 'market_cap_usd'])
        fy1_end = pd.Timestamp(d['fy1_end'])
        w = (fy1_end - ASOF).days / 365 if fy1_end > ASOF else None
        d['fy1_ended'] = fy1_end <= ASOF
        d['ntm_w_fy1'] = round(w, 3) if w is not None else None
        e1, e2 = d['eps_fy1'], d['eps_fy2']
        if d['currency'] == 'TWD':
            pe1 = d['vendor_fwd_pe_fy1']
            d['pe_fy1'] = pe1
            d['pe_fy2'] = round(pe1 * e1 / e2, 4) if e2 else None
            ntm = w * e1 + (1 - w) * e2 if (w is not None and e2) else None
            d['eps_ntm'] = round(ntm, 4) if ntm else None
            d['pe_ntm'] = round(pe1 * e1 / ntm, 4) if ntm else None
            d['ps_fy1'] = d['ps_fy2'] = None
            d['pe_method'] = 'FY1 = 供应商 Forward PE；FY2/NTM 按 EPS 比例换算（隐含汇率不变）'
        else:
            d['pe_fy1'] = round(close / e1, 4) if e1 and e1 > 0 else None
            d['pe_fy2'] = round(close / e2, 4) if e2 and e2 > 0 else None
            ntm = w * e1 + (1 - w) * e2 if (w is not None and e1 is not None and e2 is not None) else None
            d['eps_ntm'] = round(ntm, 4) if ntm is not None else None
            d['pe_ntm'] = round(close / ntm, 4) if (ntm and e1 > 0 and e2 > 0) else None  # 跨正负号的混合不算
            d['ps_fy1'] = round(d['mktcap_usd_yf'] / d['rev_fy1'], 4) if d['rev_fy1'] else None
            d['ps_fy2'] = round(d['mktcap_usd_yf'] / d['rev_fy2'], 4) if d['rev_fy2'] else None
            d['pe_method'] = '9/25 收盘 ÷ 供应商 EPS'
        d['pt_mean_vs_close'] = round(d['pt_mean'] / close - 1, 4) if d.get('pt_mean') else None
        out.append(d)
    df = pd.DataFrame(out)
    order = ['NVDA', 'GOOGL', 'TSM', 'MU', 'INTC', 'CRWV', 'NBIS', 'LITE', 'CBRS', 'HBM']
    df = df.set_index('ticker').loc[[t for t in order if t in set(df.ticker)]].reset_index()
    cols = ['ticker', 'close_2026_09_25', 'vendor_close_date', 'vendor_price_matches', 'mktcap_usd_yf', 'currency',
            'fy1', 'fy1_end', 'fy1_ended', 'eps_fy1', 'fy2', 'fy2_end', 'eps_fy2', 'ntm_w_fy1', 'eps_ntm',
            'pe_fy1', 'pe_fy2', 'pe_ntm', 'vendor_fwd_pe_fy1', 'rev_fy1', 'rev_fy2', 'ps_fy1', 'ps_fy2',
            'analysts_fy1', 'pt_mean', 'pt_analysts', 'pt_mean_vs_close', 'vendor_last_updated',
            'vendor_last_checked', 'eps_basis', 'pe_method', 'file', 'page_start_line', 'file_sha256', 'file_mtime_cst']
    dst = ROOT / 'research' / 'phaseA' / 'E_snapshot_2026-09-25.csv'
    df[cols].to_csv(dst, index=False)
    pd.set_option('display.width', 250, 'display.max_columns', 40)
    print(df[['ticker', 'close_2026_09_25', 'fy1', 'fy1_end', 'eps_fy1', 'fy2', 'eps_fy2', 'eps_ntm', 'pe_fy1', 'pe_fy2',
              'pe_ntm', 'ps_fy1', 'ps_fy2', 'pt_mean', 'pt_analysts', 'analysts_fy1', 'vendor_last_updated',
              'vendor_last_checked']].to_string(index=False))
    missing = [t for t in order if t not in set(df.ticker)]
    print('缺页：', missing or '无')

    # ---- 搜索引擎财经卡片字段 vs 本项目核对值 ----
    fs = RAW / 'finance-snapshot-20260927.txt'
    txt = fs.read_text(encoding='utf-8')
    vf = []
    for m in re.finditer(r'\((\w+)\) is a equity.*?The price is (\d+(?:\.\d+)?) USD(.*?)(?:-{10,}|$)', txt, re.S):
        tk, price, rest = m.group(1), float(m.group(2)), m.group(3)
        cap = re.search(r'market cap is ([\d,]+)', rest)
        pe = re.search(r'PE ratio is (-?\d+(?:\.\d+)?)', rest)
        eps = re.search(r'EPS ratio is (-?\d+(?:\.\d+)?)', rest)
        t_ = re.search(r'latest trade time is (.*?UTC)', rest)
        capv = float(cap.group(1).replace(',', '')) if cap else None
        ours = float(mc.loc[tk, 'market_cap_usd'])
        vf.append(dict(ticker=tk, card_price=price, card_mktcap=capv, yf_mktcap=ours,
                       card_vs_yf=round(capv / ours - 1, 6) if capv else None,
                       card_implied_shares=round(capv / price) if capv else None,
                       card_pe=float(pe.group(1)) if pe else None, card_eps=float(eps.group(1)) if eps else None,
                       card_time=t_.group(1) if t_ else None, file='CX/work/raw/finance-snapshot-20260927.txt'))
    vf = pd.DataFrame(vf)
    vf.to_csv(ROOT / 'research' / 'phaseA' / 'E_snapshot_vendor_fields.csv', index=False)
    print(vf[['ticker', 'card_mktcap', 'yf_mktcap', 'card_vs_yf', 'card_implied_shares', 'card_pe', 'card_eps']].to_string(index=False))
    print(f'\n写出 {dst.relative_to(ROOT)} 与 research/phaseA/E_snapshot_vendor_fields.csv')
    return 0


if __name__ == '__main__':
    sys.exit(main())
