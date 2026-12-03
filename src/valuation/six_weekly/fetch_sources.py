"""Cache-first serial supplement; require --asof and never rewrite a sealed week."""
import argparse
from datetime import date
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT/'src'))
from cc_overvalued.options import sec_client as SC
from valuation.six_weekly.disclosures import recent_rows


def require_unsealed(asof):
    asof = date.fromisoformat(asof).isoformat()
    if (ROOT/f'research/valuation/six_weekly_{asof}/manifest.json').exists():
        raise SystemExit('Sealed weekly output exists; refusing source writes.')
    return asof


def main(asof):
    asof = require_unsealed(asof)
    # The capital bridge remains cumulative from the original 11-13 facts.
    old = ROOT/'data/cc14/valuation/raw/sec/snap/2026-11-13'
    new = old.parent/asof
    SC.RAW = ROOT/f'data/valuation/six_weekly_{asof}'
    SC.MANIFEST = SC.RAW/'manifest.json'
    SC.MIN_INTERVAL = max(SC.MIN_INTERVAL, 2.0)  # This process <= 0.5 requests/sec.
    client = SC.SecClient()
    prior_sources = {}
    for path in sorted((ROOT/'data/valuation').glob('six_weekly_*/sources.json'), reverse=True):
        if path.parent.name.removeprefix('six_weekly_') >= asof:
            continue
        for row in json.loads(path.read_text()):
            if (ROOT/row['path']).is_file():
                prior_sources.setdefault(row['accession'], ROOT/row['path'])
    sources = []
    for ticker in ('INTC','BE','TEM','MRVL','LITE','TSM'):
        before = json.loads((old/f'{ticker}_submissions.json').read_text())
        after = json.loads((new/f'{ticker}_submissions.json').read_text())
        known = {r['accessionNumber'] for r in recent_rows(before,asof)}
        for row in recent_rows(after,asof):
            accession = row['accessionNumber']
            if accession in known or row['form'] not in ('4','4/A'):
                continue
            name = Path(row['primaryDocument']).name
            cached = ROOT/f'data/cc14/refresh/{asof}/raw/sec/filings/{ticker}_{accession.replace("-", "")}_{name}'
            url = f'https://www.sec.gov/Archives/edgar/data/{int(after["cik"])}/{accession.replace("-", "")}/{name}'
            if cached.exists():
                path = cached
            elif accession in prior_sources:
                path = prior_sources[accession]
            else:
                directory = SC.RAW/f'{ticker}_{accession}'
                directory.mkdir(parents=True,exist_ok=True)
                path = directory/name
                client.fetch(url,str(path.relative_to(SC.RAW)))
            sources.append(dict(ticker=ticker,accession=accession,form=row['form'],filed=row['filingDate'],path=str(path.relative_to(ROOT)),url=url))
            print(ticker,accession,str(path.relative_to(ROOT)),flush=True)
    client.save_manifest()
    (SC.RAW/'sources.json').write_text(json.dumps(sources,ensure_ascii=False,indent=2)+'\n')
    print(f'Completed {len(sources)} Form 4 sources; SEC channel released.',flush=True)


def fetch_personalis(asof):
    asof = require_unsealed(asof)
    SC.RAW=ROOT/f'data/valuation/six_weekly_{asof}/PSNL'
    SC.MANIFEST=SC.RAW/'manifest.json'
    SC.MIN_INTERVAL = max(SC.MIN_INTERVAL, 2.0)  # Independent of the main fetch process.
    client=SC.SecClient()
    data=json.loads(client.fetch('https://data.sec.gov/submissions/CIK0001527753.json','submissions.json'))
    new=[r for r in recent_rows(data,asof) if r['filingDate']>'2026-11-13']
    print(json.dumps(new,ensure_ascii=False,indent=2),flush=True)
    for row in new:
        if row['form'] in ('4','4/A','144'):
            continue
        accession=row['accessionNumber']
        name=Path(row['primaryDocument']).name
        directory=SC.RAW/accession
        directory.mkdir(parents=True,exist_ok=True)
        client.fetch(f'https://www.sec.gov/Archives/edgar/data/1527753/{accession.replace("-", "")}/{name}',str((directory/name).relative_to(SC.RAW)))
    client.save_manifest()
    print('PSNL supplement completed; SEC channel released.',flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asof', required=True, type=date.fromisoformat)
    parser.add_argument('--personalis', action='store_true')
    args = parser.parse_args()
    (fetch_personalis if args.personalis else main)(args.asof.isoformat())
