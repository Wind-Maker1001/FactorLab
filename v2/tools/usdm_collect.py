"""Restartable offline hourly USD-M acquisition over published editions."""
import json
from pathlib import Path
import re

from fl2 import updates

H = updates.HOUR
STREAM = 'bars_1h'


def _plan(state, key, lo, hi, overlap):
    if lo >= hi:
        return []
    cursor = lo
    ranges = []
    last = None
    for a,b in state['coverage'].get(key, []):
        a,b = max(lo,a), min(hi,b)
        if a >= b:
            continue
        if cursor < a:
            ranges.append([cursor,a])
        cursor = b
        last = b-H
    if cursor < hi:
        ranges.append([cursor,hi])
    for part, gaps in state['gaps'].items():
        if part.startswith(key+'/'):
            for close in gaps:
                opening = close+1-H
                if lo <= opening < hi:
                    ranges.append([opening,opening+H])
    if overlap and last is not None:
        ranges.append([last,last+H])
    return updates._union(ranges)


def collect(root, *, asset, start, end, cutoff, onboard, fetch, overlap=False):
    """fetch(asset, start, end) returns (exact recorded JSON text, received_at_ms).

    Requests are half-open UTC ms. Empty arrays terminate the requested window;
    nonempty pages advance by business key, never by response size. Pass overlap
    to reconcile the final covered bucket on an incremental refresh.
    """
    if (not re.fullmatch('[A-Z0-9._-]+',asset) or type(overlap) is not bool or
            any(type(t) is not int for t in (start,end,cutoff,onboard)) or start >= end):
        raise ValueError('expected asset and integer UTC millisecond range')
    lo = -(-max(start,onboard)//H)*H
    hi = min(end,cutoff)//H*H
    root = Path(root)
    pointer = root/'current.json'
    version = None
    state = dict(coverage={},gaps={})
    if pointer.exists():
        version = json.loads(pointer.read_bytes())['receipt']['version']
        state = updates._manifest(root,'usdm',version)
    key = asset+'/'+STREAM
    pages = 0
    for a,b in _plan(state,key,lo,hi,overlap):
        while a < b:
            stop = min(b,a+1500*H)
            response, received = fetch(asset,a,stop)
            records = json.loads(response,object_pairs_hook=updates._record)
            if not isinstance(records,list):
                raise ValueError('expected recorded market array')
            complete = not records or records[-1]['open_time']+H == stop
            batch = updates.recorded_page(asset,STREAM,a,stop,response,complete=complete,received_at=received)
            if any(r['close_time'] >= received for r in records):
                raise ValueError('bar not closed at receipt')
            state = updates.update(root,'usdm',version,[batch])
            version = state['version']
            pages += 1
            a = batch['end']
    return dict(asset=asset,version=version,pages=pages,window=[lo,hi] if lo < hi else None,
                pending=_plan(state,key,lo,hi,False))
