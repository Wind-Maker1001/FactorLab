"""Build funding_attribution inputs from confirmed USD-M fills and Pool decisions."""
from collections import defaultdict
from decimal import Decimal, localcontext

from fl2.amounts import split
from usdm_audit import _audit, _local, compare


class _Index:
    def __init__(self, events):
        self.events = events
        self.by_oid = defaultdict(list)
        self.by_fid = defaultdict(list)
        for i, event in enumerate(events):
            kind = event['kind']
            if kind == 'decision':
                for oid in event['orders']:
                    self.by_oid[oid].append(i)
            elif kind in ('accept', 'fill'):
                self.by_oid[event.get('oid')].append(i)
                if kind == 'fill':
                    self.by_fid[event.get('fid')].append(i)

    def select(self, known, seen):
        # Union by position: preserve duplicate receipts and cross-owner evidence.
        positions = set(self.by_oid.get(known['clientOrderId'], ()))
        for key, fact in seen.items():
            if isinstance(fact, tuple):
                positions.update(self.by_fid.get(f"{known['symbol']}:{key}", ()))
        for i in sorted(positions):
            yield self.events[i]



def prepare(account, symbol, events, orders, *, start_ms, end_ms, lot_size, fee_asset,
            local_time_unit, trade_time_unit, complete_from_flat=False, limit=100, max_pages=1000):
    """One fixed account/symbol cut. orders yields (known, snapshot, history) for C55.

    Caller establishes complete coverage from flat through end_ms, including all
    same-symbol executions. Local journal order determines partial-fill ownership,
    never relative order against income. Opening excludes fills at start_ms.
    """
    audits = {}
    def fail(reason):
        return dict(ready=False, reason=reason, orders=audits)
    if (not account or not symbol or type(start_ms) is not int or type(end_ms) is not int
            or not 0 <= start_ms <= end_ms or complete_from_flat is not True):
        return fail('unverified inventory scope')
    def check_account(row):
        if isinstance(row, dict) and row.get('account', account) != account:
            raise ValueError('execution account mismatch')

    events = tuple(events)
    for event in events:
        check_account(event)
        if event['kind'] == 'decision':
            for order in event['orders'].values():
                check_account(order)
    remote, observed = set(), set()
    def tracked(symbol, **kwargs):
        rows = history(symbol, **kwargs)
        if isinstance(rows, (list, tuple)):
            for row in rows:
                check_account(row)
                if isinstance(row, dict) and type(row.get('orderId')) is int:
                    observed.add(row['orderId'])
        return rows
    # No order lookahead: single-order and first-failure paths need no index.
    index = None
    options = dict(lot_size=lot_size, fee_asset=fee_asset, local_time_unit=local_time_unit,
                   trade_time_unit=trade_time_unit)
    for known, snapshot, history in orders:
        check_account(known)
        check_account(snapshot)
        oid = known['clientOrderId']
        if known['symbol'] != symbol or oid in audits or known['orderId'] in remote:
            return fail('conflicting order scope')
        remote.add(known['orderId'])
        if not audits:
            audits[oid] = compare(known, snapshot, tracked, events, limit=limit,
                                  max_pages=max_pages, **options)
        else:
            venue, seen = _audit(known, snapshot, tracked, limit, max_pages)
            selected = ()
            if seen is not None:
                if index is None:
                    index = _Index(events)
                selected = index.select(known, seen)
            audits[oid] = _local(known, selected, venue, seen, **options)
        if not audits[oid]['matched']:
            return fail('unreconciled order')
    if not audits:
        return fail('no verified orders')
    if observed - remote:
        return fail('unverified venue order')
    inventory = defaultdict(int)
    changes = defaultdict(int)
    remaining, opening, fills = {}, defaultdict(int), []
    seen = set()
    scale = 1000 if local_time_unit == 's' else 1
    for e in events:
        if e['kind'] == 'decision':
            for oid, order in e['orders'].items():
                if oid not in audits:
                    continue
                weights = order.get('owners')
                if (not isinstance(weights, dict) or not weights or
                        any(not isinstance(k,str) or not k.strip() or type(q) is not int or q <= 0
                            for k,q in weights.items()) or sum(weights.values()) != abs(order['qty'])):
                    return fail('missing or inconsistent decision owners')
                remaining[oid] = weights.copy()
        elif e['kind'] == 'fill' and e.get('symbol') == symbol:
            oid, fid, qty = e.get('oid'), e.get('fid'), e['qty']
            stamp = e['executed_at'] * scale
            if oid not in remaining or fid in seen or stamp > end_ms or abs(qty) > sum(remaining[oid].values()):
                return fail('unverified fill or inconsistent remaining quantity')
            seen.add(fid)
            for owner, lots in split(qty, remaining[oid]).items():
                remaining[oid][owner] -= abs(lots)
                inventory[owner] += lots
                if inventory[owner] < 0:
                    return fail('close exceeds instance inventory')
                changes[stamp, owner] += lots
                if stamp >= start_ms:
                    fills.append(dict(account=account,symbol=symbol,id=f'{fid}:{owner}',
                                      owner=owner,time=stamp,qty=lots))
    if not seen:
        return fail('no verified fills')
    # Receipt order assigns lots; only the net change per execution millisecond
    # is ordered against other timestamps. Check the pre-window history too.
    executed = defaultdict(int)
    for (stamp, owner), lots in sorted(changes.items()):
        executed[owner] += lots
        if executed[owner] < 0:
            return fail('negative instance inventory by execution time')
        if stamp < start_ms:
            opening[owner] = executed[owner]
    unit = Decimal(lot_size)
    def native(q):
        with localcontext() as ctx:
            ctx.prec = len(unit.as_tuple().digits) + len(str(abs(q)))
            return str(unit*q)
    for f in fills:
        f['qty'] = native(f['qty'])
    return dict(ready=True, orders=audits, opening={k:native(q) for k,q in opening.items()}, fills=fills)
