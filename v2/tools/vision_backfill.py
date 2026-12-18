"""Single-pass reconciliation of completed UTC Vision metrics days."""
from datetime import date, timedelta
import json
from pathlib import Path
import re

from fl2 import updates
from fl2.vision_metrics import DAY, FORMAT, metrics_page
from usdm_http import PageError


def _pending(root, version, asset, days):
    pending = set(days)
    if version is None:
        return pending
    current = updates._manifest(root,'usdm',version)
    prefix = asset+'/open_interest/'
    gaps = {t//DAY for part,slots in current['gaps'].items() if part.startswith(prefix) for t in slots}
    wanted = pending - gaps
    edition = current
    while wanted:
        for receipt in edition['receipts']:
            if (receipt['asset']==asset and receipt['stream']=='open_interest'
                    and receipt.get('binding',{}).get('format')==FORMAT):
                day = receipt['start']//DAY
                if day in wanted:
                    pending.remove(day)
                    wanted.remove(day)
        if not wanted or edition['parent'] is None:
            break
        edition = updates._manifest(root,'usdm',edition['parent'])
    return pending


def audit_receipts(root, version, *, asset, day, cutoff, reports=(), root_id=None):
    """Local receipt evidence only. A 404 is a scheduler observation, not an archived page."""
    if type(cutoff) is not int:
        raise ValueError('UTC-ms cutoff required')
    start = (date.fromisoformat(day)-date(1970,1,1)).days*DAY
    chain = [] if version is None else updates.verify_responses(Path(root),'usdm',version)
    versions = {None, *(edition['version'] for edition in chain)}
    pages = []
    for edition in reversed(chain):
        for page in edition['pages']:
            if (page['verified'] and page['binding'].get('format')==FORMAT
                    and page['asset']==asset and page['stream']=='open_interest'
                    and page['start']==start and page['received_at']<=cutoff):
                pages.append(dict(version=edition['version'],received_at=page['received_at'],
                                  raw_sha256=page['binding']['raw_sha256']))
    missing = set()
    for report in reports:
        for outcome in report['outcomes']:
            if not root_id or outcome.get('root_id')!=root_id:
                continue
            task = outcome['task']
            if (task['stream']!='open_interest' or task['asset']!=asset
                    or outcome['version'] not in versions):
                continue
            for item in outcome.get('days',()):
                if (item['day']==day and item['status']=='missing_archive'
                        and item['received_at']<=cutoff):
                    missing.add(item['received_at'])
    if pages:
        first = min(p['received_at'] for p in pages)
        status = 'backfilled' if missing and min(missing)<first else 'received'
    else:
        status = 'missing_archive' if missing else 'no_evidence'
    return dict(asset=asset,day=day,version=version,cutoff=cutoff,status=status,
                pages=pages,missing_archive_at=sorted(missing))


def backfill(root, *, asset, start, end, cutoff, transport, clock, overlap=False, _progress=None):
    """ISO dates [start,end), UTC-ms cutoff. transport('GET', url) -> (status, bytes)."""
    if type(overlap) is not bool:
        raise ValueError('expected boolean overlap')
    if not re.fullmatch('[A-Z0-9_]+USDT',asset) or type(cutoff) is not int:
        raise ValueError('USDT instrument and UTC-ms cutoff required')
    epoch = date(1970,1,1)
    lo,hi = [(date.fromisoformat(d)-epoch).days for d in (start,end)]
    if lo>=hi:
        raise ValueError('nonempty UTC day range required')
    root = Path(root)
    pointer = root/'current.json'
    version = json.loads(pointer.read_bytes())['receipt']['version'] if pointer.exists() else None
    days = range(lo,min(hi,cutoff//DAY))
    pending = _pending(root,version,asset,days)
    # A refresh requests new evidence, not precedence over previously observed values.
    if overlap and days:
        pending.add(days[-1])
    results = []
    for n in sorted(pending):
        day = (epoch+timedelta(days=n)).isoformat()
        url = f'https://data.binance.vision/data/futures/um/daily/metrics/{asset}/{asset}-metrics-{day}.zip'
        if _progress is not None:
            _progress.update(version=version,days=results)
        status,body = transport('GET',url)
        received = clock()
        if status==404:
            results.append(dict(day=day,status='missing_archive',received_at=received))
            continue
        if status!=200:
            raise PageError(status)
        batch = metrics_page(asset,day,body,acquired_at=received)
        receipt = updates.update(root,'usdm',version,[batch])
        version = receipt['version']
        part = asset+'/open_interest/'+day[:7]
        missing = sum(t//DAY==n for t in receipt['gaps'][part])
        results.append(dict(day=day,status='partial' if missing else 'complete',missing=missing,
                            received_at=received,version=version,raw_sha256=receipt['pages'][0]['binding']['raw_sha256']))
    return dict(asset=asset,version=version,requests=len(results),days=results)
