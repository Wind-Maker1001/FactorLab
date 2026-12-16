"""Reconcile an explicit settlement range; coverage is not a finality watermark."""
import json
from pathlib import Path
import re
from urllib.parse import urlencode

from fl2 import updates
from usdm_http import PageError


def collect_funding(root, *, asset, start, end, cutoff, transport, clock, limit=1000, overlap_ms=None, _progress=None):
    """Reconcile [start,min(end,cutoff)). None revisits the full range.

    Positive overlap_ms (UTC ms) requests uncovered spans and each covered tail.
    Older late settlements require explicit full reconciliation; no finality is implied."""
    if (not re.fullmatch('[A-Z0-9._-]+', asset) or start >= end or
            any(type(v) is not int for v in (start,end,cutoff,limit)) or not 2 <= limit <= 1000):
        raise ValueError('expected symbol, UTC-ms bounds and page size 2..1000')
    root = Path(root)
    pointer = root/'current.json'
    version = json.loads(pointer.read_bytes())['receipt']['version'] if pointer.exists() else None
    stop = min(end,cutoff)
    if overlap_ms is not None and (type(overlap_ms) is not int or overlap_ms < 1):
        raise ValueError('positive overlap_ms in milliseconds required')
    cursor = start
    ranges = []
    if overlap_ms is not None and version is not None:
        coverage = updates._manifest(root,'usdm',version)['coverage']
        for lo,hi in coverage.get(asset+'/funding',[]):
            lo,hi = max(start,lo),min(stop,hi)
            if lo >= hi:
                continue
            if cursor < lo:
                ranges.append([cursor,lo])
            # Even a full page advances coverage past its last timestamp before
            # the next request. Revisit at least that millisecond after restart.
            ranges.append([max(lo,hi-overlap_ms),hi])
            cursor = hi
    if cursor < stop:
        ranges.append([cursor,stop])
    pages = 0
    for cursor,stop in updates._union(ranges):
        while cursor < stop:
            params = urlencode(dict(symbol=asset,startTime=cursor,endTime=stop-1,limit=limit))
            if _progress is not None:
                _progress['version'] = version
            status, body = transport('GET','https://fapi.binance.com/fapi/v1/fundingRate?'+params)
            if status != 200:
                raise PageError(status)
            received = clock()
            page = updates.recorded_page(asset,'funding',cursor,stop,body.decode('utf8'),
                                         complete=None,received_at=received)
            count = len(page['facts'])//len(updates.RATES)
            # A full response may split settlements sharing the same millisecond.
            following = page['end'] - int(count == limit)
            if count > limit or following <= cursor:
                raise ValueError('funding page exceeds limit or cannot advance without splitting a timestamp')
            version = updates.update(root,'usdm',version,[page])['version']
            pages += 1
            cursor = following
    return dict(asset=asset,version=version,pages=pages)
