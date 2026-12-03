"""
wayback_yahoo_fetch.py -- select + download Wayback Machine snapshots of Yahoo Finance
option-chain pages, then parse them into per-contract rows.

Source:  Internet Archive Wayback Machine (CDX API http://web.archive.org/cdx/search/cdx,
         raw replay http://web.archive.org/web/<ts>id_/<url>) of
         https://{finance,au.finance,hk.finance,de.finance,uk.finance,...}.yahoo.com/quote/<T>/options?date=<epoch>
Terms:   archive.org Terms of Use (https://archive.org/about/terms.php) -- non-commercial research
         use of archived pages; Yahoo Finance data is Yahoo's/its vendors' and the page IV is
         Yahoo's own model IV. Use for personal research only; polite rate (<=1 req/s, backoff on 429/5xx).
Fetched: 2026-09-27.

Usage (from project root):
  python3 src/data_providers/wayback_yahoo_fetch.py plan   NVDA MU ...   # write selection plan CSV + stats
  python3 src/data_providers/wayback_yahoo_fetch.py fetch  NVDA MU ...   # download planned pages (resumable)
  python3 src/data_providers/wayback_yahoo_fetch.py parse  NVDA MU ...   # parse pages -> raw/wayback_yahoo/chains/<T>_contracts.parquet
"""
from __future__ import annotations
import gzip, json, os, re, sys, time, math, pathlib, urllib.parse
from datetime import datetime, timezone, timedelta
import pandas as pd
import requests

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "data/options/iv_history/raw/wayback_yahoo"
CDX_DIR = RAW / "cdx"; PAGES = RAW / "pages"; PLANS = RAW / "plans"; CHAINS = RAW / "chains"
for d in (PAGES, PLANS, CHAINS): d.mkdir(parents=True, exist_ok=True)

HOST_PREF = ["finance.yahoo.com","uk.finance.yahoo.com","au.finance.yahoo.com","ca.finance.yahoo.com","hk.finance.yahoo.com",
             "sg.finance.yahoo.com","de.finance.yahoo.com","nz.finance.yahoo.com","es.finance.yahoo.com","it.finance.yahoo.com",
             "fr.finance.yahoo.com","in.finance.yahoo.com","br.financas.yahoo.com"]
UA = "OptionsTradingStrategies-research/0.1 (personal research; polite: 1 req/s)"

def load_cdx(ticker: str) -> pd.DataFrame:
    rows = []
    for f in sorted(CDX_DIR.glob(f"*_{ticker}.txt")):
        host = f.name[: -len(f"_{ticker}.txt")]
        for line in f.read_text().splitlines():
            p = line.split()
            if len(p) < 4: continue
            ts, url, status = p[0], p[1], p[2]
            digest = p[3] if len(p) > 3 else ""
            if status != "200": continue
            q = urllib.parse.urlparse(url).query
            qs = urllib.parse.parse_qs(q)
            exp = qs.get("date", [None])[0]
            if "strike=" in q:      # single-strike pages: useless
                continue
            try: exp_i = int(exp) if exp else None
            except ValueError: exp_i = None
            rows.append(dict(ticker=ticker, host=host, ts=ts, url=url, digest=digest, expiry_epoch=exp_i))
    df = pd.DataFrame(rows)
    if df.empty: return df
    df["cap_day"] = pd.to_datetime(df.ts.str[:8], format="%Y%m%d")
    df["expiry"] = pd.to_datetime(df.expiry_epoch, unit="s", errors="coerce")
    df["dte"] = (df.expiry - df.cap_day).dt.days
    df["host_rank"] = df.host.map({h: i for i, h in enumerate(HOST_PREF)}).fillna(99)
    return df

def plan(ticker: str, max_pages_per_day: int = 3) -> pd.DataFrame:
    """Env knobs: WB_MIN_DTE (default 5; dated pages with smaller DTE are skipped -- Yahoo IV for
    <5 DTE weeklies is useless), WB_SKIP_DEFAULT=1 (skip 'default' pages = nearest weekly)."""
    min_dte = int(os.environ.get("WB_MIN_DTE", "5")); skip_default = os.environ.get("WB_SKIP_DEFAULT", "0") == "1"
    df = load_cdx(ticker)
    if df.empty:
        print(f"{ticker}: no CDX rows"); return df
    sel = []
    for day, g in df.groupby("cap_day"):
        g = g.sort_values(["host_rank", "ts"])
        # dedupe identical content
        g = g.drop_duplicates("digest") if g.digest.notna().all() else g
        dated = g[g.expiry.notna() & (g.dte >= min_dte)].drop_duplicates("expiry_epoch")
        picks = []
        if len(dated):
            below = dated[dated.dte <= 30].sort_values("dte").tail(1)
            above = dated[dated.dte > 30].sort_values("dte").head(1)
            around60 = dated[(dated.dte > 42) & (dated.dte <= 100)].assign(d=lambda x: (x.dte - 60).abs()).sort_values("d").head(1)
            for part in (below, above, around60):
                for _, r in part.iterrows():
                    if r.url not in [p.url for p in picks]: picks.append(r)
        if not picks and not skip_default:
            base = g[g.expiry.isna()].head(1)          # default page = nearest expiry
            for _, r in base.iterrows(): picks.append(r)
        for r in picks[:max_pages_per_day]:
            sel.append(r)
    out = pd.DataFrame(sel).reset_index(drop=True)
    out["fname"] = out.apply(lambda r: f"{ticker}/{r.ts}_{r.host}_{'d'+str(int(r.expiry_epoch)) if pd.notna(r.expiry_epoch) else 'default'}.html.gz", axis=1)
    out.to_csv(PLANS / f"{ticker}_plan.csv", index=False)
    days = out.cap_day.nunique()
    print(f"{ticker}: {len(out)} pages over {days} capture days; by year: "
          f"{out.cap_day.dt.year.value_counts().sort_index().to_dict()}; with_expiry={int(out.expiry.notna().sum())}")
    return out

def fetch(ticker: str, delay: float = 1.1, limit: int | None = None) -> None:
    p = PLANS / f"{ticker}_plan.csv"
    if not p.exists(): plan(ticker)
    pl = pd.read_csv(p)
    s = requests.Session(); s.headers["User-Agent"] = UA
    n_ok = n_skip = n_fail = 0
    for i, r in pl.iterrows():
        if limit is not None and i >= limit: break
        out = PAGES / r.fname; out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists() and out.stat().st_size > 0:
            n_skip += 1; continue
        wb = f"http://web.archive.org/web/{r.ts}id_/{r.url}"
        body = None
        for attempt in range(5):
            try:
                resp = s.get(wb, timeout=120)
                if resp.status_code == 200 and len(resp.content) > 5000:
                    body = resp.content; break
                if resp.status_code in (404, 403):
                    print(f"  {r.fname}: HTTP {resp.status_code}", flush=True); break
                wait = 5 * (attempt + 1) * (6 if resp.status_code == 429 else 1)
                print(f"  {r.fname}: HTTP {resp.status_code}, sleeping {wait}s", flush=True); time.sleep(wait)
            except Exception as e:
                print(f"  {r.fname}: {e}; retry", flush=True); time.sleep(10 * (attempt + 1))
        if body is None:
            n_fail += 1
        else:
            if body[:2] != b"\x1f\x8b": body = gzip.compress(body)
            out.write_bytes(body); n_ok += 1
        if (n_ok + n_fail) % 25 == 0:
            print(f"{ticker}: ok={n_ok} skip={n_skip} fail={n_fail} / {len(pl)}", flush=True)
        time.sleep(delay)
    print(f"{ticker}: DONE ok={n_ok} skip={n_skip} fail={n_fail} / {len(pl)}", flush=True)

# ---------------- parsing ----------------
NUM = r'(-?[0-9][0-9.eE+-]*)'
def _load(path):
    b = pathlib.Path(path).read_bytes()
    if b[:2] == b"\x1f\x8b":
        try: b = gzip.decompress(b)
        except Exception: pass
    return b.decode("utf-8", errors="replace")
def _unescape(h): return h.replace('\\"', '"').replace("\\\\", "\\")
def _obj_start(t, i):
    d = 0
    while i >= 0:
        c = t[i]
        if c == "}": d += 1
        elif c == "{":
            if d == 0: return i
            d -= 1
        i -= 1
    return -1
def _obj_end(t, s):
    d = 0; i = s; ins = False; esc = False
    while i < len(t):
        c = t[i]
        if ins:
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == '"': ins = False
        else:
            if c == '"': ins = True
            elif c == "{": d += 1
            elif c == "}":
                d -= 1
                if d == 0: return i + 1
        i += 1
    return -1
def _num(body, key):
    m = re.search(r'"%s":\{"raw":%s' % (key, NUM), body) or re.search(r'"%s":%s' % (key, NUM), body)
    try: return float(m.group(1)) if m else float("nan")
    except ValueError: return float("nan")

def _contracts_list(txt):
    rows = []; seen = set()
    for m in re.finditer(r'"contractSymbol":"([A-Z.]+\d{6}[CP]\d{8})"', txt):
        sym = m.group(1)
        if sym in seen: continue
        s = _obj_start(txt, m.start())
        if s < 0: continue
        e = _obj_end(txt, s)
        if e < 0: continue
        body = txt[s:e]
        if "impliedVolatility" not in body: continue
        seen.add(sym)
        r = re.match(r"([A-Z.]+)(\d{6})([CP])(\d{8})", sym)
        rows.append(dict(contractSymbol=sym, root=r.group(1), expiry=pd.Timestamp("20" + r.group(2)), option_type=r.group(3),
                         strike=int(r.group(4)) / 1000.0, bid=_num(body, "bid"), ask=_num(body, "ask"), last=_num(body, "lastPrice"),
                         volume=_num(body, "volume"), open_interest=_num(body, "openInterest"),
                         implied_volatility=_num(body, "impliedVolatility"), last_trade_epoch=_num(body, "lastTradeDate")))
    return rows

def _contracts_straddle(txt):
    """straddle=true pages: {"call.contractSymbol":..,"call.impliedVolatility":{..},"put.contractSymbol":..,...,"strike":{..}}"""
    rows = []; seen = set()
    for m in re.finditer(r'"(call|put)\.contractSymbol":"([A-Z.]+\d{6}[CP]\d{8})"', txt):
        side, sym = m.group(1), m.group(2)
        if sym in seen: continue
        s = _obj_start(txt, m.start())
        if s < 0: continue
        e = _obj_end(txt, s)
        if e < 0: continue          # truncated tail object
        body = txt[s:e]
        if f'"{side}.impliedVolatility"' not in body: continue
        seen.add(sym)
        r = re.match(r"([A-Z.]+)(\d{6})([CP])(\d{8})", sym)
        k = lambda key: _num(body, re.escape(side + "." + key))
        rows.append(dict(contractSymbol=sym, root=r.group(1), expiry=pd.Timestamp("20" + r.group(2)), option_type=r.group(3),
                         strike=int(r.group(4)) / 1000.0, bid=k("bid"), ask=k("ask"), last=k("lastPrice"),
                         volume=k("volume"), open_interest=k("openInterest"),
                         implied_volatility=k("impliedVolatility"), last_trade_epoch=k("lastTradeDate")))
    return rows

def parse_page(path, ticker: str):
    """Return (contracts DataFrame, underlying_price, quote_epoch, expirationDates list).
    Handles: 2017-2023 root.App.main JSON (list and straddle layouts) and 2024+ escaped JSON."""
    txt = _unescape(_load(path))
    rows = _contracts_list(txt) + _contracts_straddle(txt)
    df = pd.DataFrame(rows)
    root = ticker.replace(".", "")
    if len(df):
        df = df.drop_duplicates("contractSymbol")
        if (df.root == root).any(): df = df[df.root == root]
    px = float("nan"); ts = None
    sym_tag = '"symbol":"%s"' % ticker
    anchors = list(re.finditer(r'"options":\[\{"expirationDate"', txt)) + list(re.finditer(r'"contracts":\{"straddles"', txt))
    for m in anchors:
        seg = txt[max(0, m.start() - 20000): m.start()]
        q = seg.rfind('"quote":{')
        if q < 0: continue
        qs = q + len('"quote":'); qe = _obj_end(seg, qs)
        body = seg[qs:qe] if qe > 0 else seg[qs:]
        if sym_tag not in body: continue
        px = _num(body, "regularMarketPrice"); t = _num(body, "regularMarketTime"); ts = int(t) if t == t else None
        break
    if px != px:
        m = re.search(r'"OptionContractsStore":\{"isPending":(?:true|false),"meta":\{', txt)
        if m:
            q = txt.find('"quote":{', m.end(), m.end() + 20000)
            if q > 0:
                qs = q + len('"quote":'); qe = _obj_end(txt, qs)
                body = txt[qs:qe] if qe > 0 else txt[qs:qs + 8000]
                if sym_tag in body:
                    px = _num(body, "regularMarketPrice"); t = _num(body, "regularMarketTime"); ts = int(t) if t == t else None
    exps = []
    m = re.search(r'"expirationDates":\[([0-9,]+)\]', txt)
    if m: exps = [int(x) for x in m.group(1).split(",") if x]
    return df, px, ts, exps

def parse_all(ticker: str) -> pd.DataFrame:
    frames = []; n_empty = 0
    files = sorted((PAGES / ticker).glob("*.html.gz"))
    for f in files:
        try:
            df, px, ts, exps = parse_page(f, ticker)
        except Exception as e:
            print(f"  {f.name}: parse error {e}"); continue
        if df.empty or px != px:
            n_empty += 1; continue
        df = df.copy()
        df["underlying_price"] = px
        df["quote_epoch"] = ts
        df["capture_ts"] = f.name.split("_")[0]
        df["host"] = f.name.split("_")[1]
        df["ticker"] = ticker
        frames.append(df)
    if not frames:
        print(f"{ticker}: nothing parsed ({n_empty} empty)"); return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out.to_parquet(CHAINS / f"{ticker}_contracts.parquet", index=False)
    print(f"{ticker}: parsed {len(files)-n_empty}/{len(files)} pages, {len(out)} contract rows, "
          f"{out.capture_ts.str[:8].nunique()} capture days, {out.expiry.nunique()} expiries")
    return out

if __name__ == "__main__":
    cmd, tickers = sys.argv[1], sys.argv[2:]
    for t in tickers:
        if cmd == "plan": plan(t)
        elif cmd == "fetch": fetch(t, limit=int(os.environ.get("WB_LIMIT", "0")) or None)
        elif cmd == "parse": parse_all(t)
