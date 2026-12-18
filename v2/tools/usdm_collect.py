"""Restartable offline hourly USD-M acquisition over published editions."""
from hashlib import sha256
import json
from pathlib import Path
import re

from fl2 import updates

H = updates.HOUR
STREAM = 'bars_1h'


def _ranges(state, key, lo, hi):
    if lo >= hi:
        return [], [], None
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
    missing = []
    for part, gaps in state['gaps'].items():
        if part.startswith(key+'/'):
            for close in gaps:
                opening = close+1-H
                if lo <= opening < hi:
                    missing.append([opening,opening+H])
    return ranges, missing, last


def _plan(state, key, lo, hi, overlap):
    ranges, missing, last = _ranges(state,key,lo,hi)
    ranges.extend(missing)
    if overlap and last is not None:
        ranges.append([last,last+H])
    return updates._union(ranges)


class SupplyCatalog:
    """Explicit local USD-M version stores. Registration lives only in this view."""

    def __init__(self):
        self.roots = {}

    def register(self, root_id, path, *, version):
        if not isinstance(root_id,str) or not root_id.strip() or root_id in self.roots:
            raise ValueError('expected distinct nonempty root ID')
        if not isinstance(version,str) or not re.fullmatch('[0-9a-f]{64}',version):
            raise ValueError('expected pinned version')
        self.roots[root_id] = Path(path).resolve(), version

    def audit_receipts(self, root_id, *, asset, day, cutoff, reports=None):
        """Use the same logical registration ID across collection and relocation."""
        from vision_backfill import audit_receipts
        root,version = self.roots[root_id]
        if reports is None:
            from market_round import retained_rounds
            reports = retained_rounds(root)
        return audit_receipts(root,version,root_id=root_id,asset=asset,day=day,
                              cutoff=cutoff,reports=reports)

    def query(self, *, asset=None, stream=None):
        """Read manifests only. An offline root is not an empty inventory."""
        assets, unavailable = [], []
        for root_id,(root,version) in self.roots.items():
            try:
                state = updates._manifest(root,'usdm',version)
            except (FileNotFoundError,PermissionError) as exc:
                unavailable.append(dict(root_id=root_id,version=version,reason=type(exc).__name__))
                continue
            for key,coverage in sorted(state['coverage'].items()):
                symbol,kind = key.split('/')
                if (asset is not None and symbol != asset) or (stream is not None and kind != stream):
                    continue
                assets.append(dict(root_id=root_id,source='usdm',version=version,asset=symbol,
                                   stream=kind,coverage=coverage,evidence='MANIFEST_CLAIM',
                                   accessibility='NOT_CHECKED'))
        return dict(assets=assets,unavailable=unavailable)

    def _select(self, record):
        root,version = self.roots[record['root_id']]
        if version != record['version'] or record['source'] != 'usdm':
            raise ValueError('different catalog edition')
        state = updates._manifest(root,'usdm',version)
        key = record['asset']+'/'+record['stream']
        if key not in state['coverage']:
            raise ValueError('unknown catalog asset')
        return root,state,key

    def check_access(self, record):
        """Read selected fact partitions, not raw receipts or other streams."""
        root,state,key = self._select(record)
        status = 'NO_PAYLOAD_LOCATOR'
        for name,part in state['parts'].items():
            if not name.startswith(key+'/'):
                continue
            try:
                updates._rows(root,part)
            except FileNotFoundError:
                return 'MISSING'
            except PermissionError:
                return 'PERMISSION_DENIED'
            status = 'READABLE'
        return status

    def supply(self, record, *, start, end):
        """Return the selected local root and its pinned hourly plan for replay_supply."""
        if record['stream'] != STREAM:
            raise ValueError('expected hourly bars')
        root,state,_ = self._select(record)
        return root,_supply(state,version=record['version'],asset=record['asset'],start=start,end=end)


def plan_supply(root, *, version, asset, start, end):
    """Read a pinned USD-M edition for an explicit half-open window of whole UTC hours.

    Actions distinguish outstanding requests from retries of missing observations.
    Coverage is not evidence of historical availability or finality.
    """
    return _supply(updates._manifest(Path(root),'usdm',version),version=version,asset=asset,start=start,end=end)


def _supply(state, *, version, asset, start, end):
    if (not re.fullmatch('[A-Z0-9._-]+',asset) or type(start) is not int or type(end) is not int
            or start >= end or start % H or end % H):
        raise ValueError('expected asset and whole UTC hours')
    unrequested, missing, _ = _ranges(state,asset+'/'+STREAM,start,end)
    actions = [dict(start=a,end=b,reason=reason)
               for reason,spans in [('unrequested',unrequested),('requested_missing',updates._union(missing))]
               for a,b in spans]
    plan = dict(source='usdm',stream=STREAM,version=version,asset=asset,start=start,end=end,
                actions=sorted(actions,key=lambda action:action['start']))
    return dict(plan,plan_id=sha256(updates._encode(plan)).hexdigest())


def replay_supply(root, plan, *, plan_id, pages):
    """Publish recorded pages only, in reviewed action order, as one edition.

    Each page carries asset, start, end, response and received_at. Short responses
    continue at the next hour; no partial replay is published.
    """
    expected = plan_supply(root,**{k:plan[k] for k in ('version','asset','start','end')})
    if expected['plan_id'] != plan_id or updates._encode(plan) != updates._encode(expected):
        raise ValueError('different supply plan')
    pages = iter(pages)
    batches = []
    for action in expected['actions']:
        cursor = action['start']
        while cursor < action['end']:
            stop = min(action['end'],cursor+1500*H)
            page = next(pages,None)
            if (not page or any(page.get(k,expected[k]) != expected[k] for k in ('source','stream'))
                    or page['asset'] != expected['asset'] or type(page['start']) is not int
                    or type(page['end']) is not int or page['start'] != cursor or page['end'] != stop):
                raise ValueError('page outside supply plan')
            batch = updates.recorded_page(expected['asset'],STREAM,cursor,stop,page['response'],
                                          complete=None,received_at=page['received_at'])
            batches.append(batch)
            cursor = batch['end']
    for _ in pages:
        raise ValueError('extra supply page')
    version = expected['version']
    if batches:
        version = updates.update(Path(root),'usdm',version,batches)['version']
    return dict(plan_id=plan_id,version=version,pages=len(batches))


def collect(root, *, asset, start, end, cutoff, onboard, fetch, overlap=False, _progress=None):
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
            if _progress is not None:
                _progress['version'] = version
            response, received = fetch(asset,a,stop)
            batch = updates.recorded_page(asset, STREAM, a, stop, response,
                                          complete=None, received_at=received)
            state = updates.update(root,'usdm',version,[batch])
            version = state['version']
            pages += 1
            a = batch['end']
    return dict(asset=asset,version=version,pages=pages,window=[lo,hi] if lo < hi else None,
                pending=_plan(state,key,lo,hi,False))


def main():
    """Offline CLI. Registrations are JSON rows with root_id, path and pinned version."""
    import argparse

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument('registrations',type=Path)
    commands = parser.add_subparsers(dest='command',required=True)
    query = commands.add_parser('query')
    query.add_argument('--asset')
    query.add_argument('--stream')
    query.add_argument('--check-access',action='store_true')
    plan = commands.add_parser('plan',help='hourly bars in [start,end), UTC milliseconds')
    plan.add_argument('root_id')
    plan.add_argument('asset')
    plan.add_argument('start',type=int)
    plan.add_argument('end',type=int)
    replay = commands.add_parser('replay',help='apply recorded JSON pages to the reviewed root')
    replay.add_argument('root_id')
    replay.add_argument('review',type=Path)
    replay.add_argument('plan_id')
    replay.add_argument('pages',type=Path)
    receipt = commands.add_parser('receipt',help='read the pinned edition and verify recorded responses')
    receipt.add_argument('root_id')
    audit = commands.add_parser('audit-receipts',help='read retained Vision receipts at a UTC-ms cutoff')
    audit.add_argument('root_id')
    audit.add_argument('asset')
    audit.add_argument('day')
    audit.add_argument('cutoff',type=int)
    args = parser.parse_args()
    catalog = SupplyCatalog()
    for row in json.loads(args.registrations.read_bytes()):
        catalog.register(row['root_id'],args.registrations.parent/row['path'],version=row['version'])
    if args.command == 'query':
        result = catalog.query(asset=args.asset,stream=args.stream)
        if args.check_access:
            for record in result['assets']:
                record['accessibility'] = catalog.check_access(record)
    elif args.command == 'audit-receipts':
        result = catalog.audit_receipts(args.root_id,asset=args.asset,day=args.day,cutoff=args.cutoff)
    elif args.command == 'plan':
        _,version = catalog.roots[args.root_id]
        record = dict(root_id=args.root_id,source='usdm',version=version,asset=args.asset,stream=STREAM)
        root,review = catalog.supply(record,start=args.start,end=args.end)
        result = dict(root_id=args.root_id,path=str(root),plan=review)
    elif args.command == 'replay':
        review = json.loads(args.review.read_bytes())
        root,version = catalog.roots[args.root_id]
        if (review['root_id'] != args.root_id or review['path'] != str(root)
                or review['plan']['version'] != version):
            raise ValueError('different registered root or edition')
        result = replay_supply(root,review['plan'],plan_id=args.plan_id,pages=json.loads(args.pages.read_bytes()))
        result.update(root_id=review['root_id'],path=str(root))
    else:
        root,version = catalog.roots[args.root_id]
        result = updates.verify_responses(root,'usdm',version)[0]
        result['root_id'] = args.root_id
    print(json.dumps(result,sort_keys=True))


if __name__ == '__main__':
    main()
