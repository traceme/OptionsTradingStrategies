"""Offline SEC week-over-week audit. New disclosures never silently imply unchanged capital."""
from datetime import datetime
import hashlib
import json


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_text())


def recent_rows(submissions, asof):
    recent = submissions['filings']['recent']
    rows = []
    for i, accession in enumerate(recent['accessionNumber']):
        row = {k: v[i] for k, v in recent.items() if isinstance(v, list)}
        if row['filingDate'] <= asof:
            rows.append(row)
    return rows


def fact_rows(companyfacts, asof):
    """Compare the complete public fact ledger, not just its latest end date."""
    rows = {}
    for namespace, tags in companyfacts['facts'].items():
        for tag, fact in tags.items():
            for unit, entries in fact.get('units', {}).items():
                for entry in entries:
                    if entry.get('filed', '') > asof:
                        continue
                    row = dict(namespace=namespace, tag=tag, unit=unit, **entry)
                    rows[json.dumps(row, sort_keys=True)] = row
    return rows


def audit_sec(root, sec_dir, old_dir, names, asof, reviews):
    manifest_path = sec_dir / '_manifest.json'
    manifest = load(manifest_path)
    sources = {str(manifest_path.relative_to(root)): digest(manifest_path)}
    audit, filings, changes = [], [], []
    for ticker in names:
        data = {}
        for kind in ('submissions', 'companyfacts'):
            path = sec_dir / f'{ticker}_{kind}.json'
            key = f'snap/{asof}/{path.name}'
            item = manifest['files'].get(key)
            if not item or item.get('http_status') != 200 or item.get('sha256') != digest(path):
                raise ValueError(f'{ticker}: missing/unsuccessful/unsealed SEC {kind}')
            fetched = datetime.fromisoformat(item['retrieved_at_utc'].replace('Z', '+00:00'))
            if fetched.date().isoformat() < asof:
                raise ValueError(f'{ticker}: stale SEC retrieval')
            sources[str(path.relative_to(root))] = digest(path)
            old = old_dir / path.name
            sources[str(old.relative_to(root))] = digest(old)
            data[kind] = (load(old), load(path))
        before = {r['accessionNumber']: r for r in recent_rows(data['submissions'][0], asof)}
        after = recent_rows(data['submissions'][1], asof)
        new = [r for r in after if r['accessionNumber'] not in before]
        old_facts = fact_rows(data['companyfacts'][0], asof)
        new_facts = fact_rows(data['companyfacts'][1], asof)
        added = [dict(change='added_or_revised', **new_facts[k]) for k in sorted(new_facts.keys() - old_facts.keys())]
        removed = [dict(change='removed_or_revised', **old_facts[k]) for k in sorted(old_facts.keys() - new_facts.keys())]
        changes.extend(dict(ticker=ticker, **r) for r in added + removed)
        for row in new:
            accession = row['accessionNumber']
            reviewed = reviews.get('filings', {}).get(accession)
            if not reviewed or reviewed.get('ticker') != ticker:
                raise ValueError(f'Unreviewed new disclosure: {ticker} {accession} {row["form"]} {row["primaryDocument"]}')
            if reviewed.get('decision') not in ('no_capital_change', 'capital_update', 'pending_transaction', 'capital_measurement_limit'):
                raise ValueError(f'No explicit capital decision: {accession}')
            if reviewed['decision'] == 'capital_measurement_limit':
                limit = reviewed.get('capital_measurement_limit', {})
                if limit.get('field') != 'shares_bn' or limit.get('exact_current_share_count_disclosed') is not False or not limit.get('treatment'):
                    raise ValueError(f'Capital measurement limitation is not explicit: {accession}')
            if not reviewed.get('reason') or not reviewed.get('evidence'):
                raise ValueError(f'No review evidence: {accession}')
            for evidence in reviewed['evidence']:
                p = root / evidence['path']
                if digest(p) != evidence['sha256']:
                    raise ValueError(f'Review evidence drift: {p}')
                sources[evidence['path']] = evidence['sha256']
            filings.append(dict(ticker=ticker, **row, review=reviewed))
        if added or removed:
            reviewed = reviews.get('companyfacts', {}).get(ticker)
            if not reviewed or not reviewed.get('reason'):
                raise ValueError(f'Unreviewed companyfacts delta: {ticker}')
            if reviewed.get('added_count') != len(added) or reviewed.get('removed_count') != len(removed):
                raise ValueError(f'Companyfacts review no longer matches: {ticker}')
        annual_quarterly = [r for r in after if r['form'] in ('10-K', '10-Q', '20-F', '6-K')]
        latest = annual_quarterly[0] if annual_quarterly else {}
        audit.append(dict(ticker=ticker, new_filings=len(new), facts_added=len(added), facts_removed=len(removed),
                          latest_reporting_form=latest.get('form'), latest_reporting_date=latest.get('filingDate'),
                          latest_reporting_accession=latest.get('accessionNumber'),
                          submissions_sha256=digest(sec_dir / f'{ticker}_submissions.json'),
                          companyfacts_sha256=digest(sec_dir / f'{ticker}_companyfacts.json'),
                          conclusion='无新增申报且数值事实账本未变；沿用已审阅资本桥' if not new and not added and not removed
                          else '新增申报/事实已逐项审阅；见disclosure_filings及资本桥审计',
                          limitation='SEC最新索引/标准数值事实不覆盖未公开或仅IR披露的变化；不是日频现金/股数证明'))
    expected = {r['accessionNumber'] for r in filings}
    if set(reviews.get('filings', {})) != expected:
        raise ValueError('Review accession set does not match this week SEC delta')
    return audit, filings, changes, sources
