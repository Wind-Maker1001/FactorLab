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
            _progress['version'] = version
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
