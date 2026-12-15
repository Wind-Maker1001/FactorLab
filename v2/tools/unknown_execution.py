"""Read-only bridge from a captured UNKNOWN to fixed-cut native execution audits.

Supply independently authenticated captures, never labels inferred from the
candidate. query and optional refreshed snapshot use inspect_unknown's format.
Each history call returns a venue/environment/account envelope with rows; the
journal export has its own envelope with events and time_unit (and fid_source
for stocks). Unlabelled rows inherit only their own capture's scope. A bare
simulation journal supplies no external account evidence.
"""
from fractions import Fraction
from itertools import groupby

import alpaca_audit as equity
import usdm_audit as futures
from unknown_audit import inspect_unknown, _scope
from fl2.usdm import Futures


class _ScopeError(ValueError):
    pass


def _capture(record, candidate, source):
    if not isinstance(record, dict) or not _scope(record):
        raise _ScopeError(f'unverified {source} scope')
    if _scope(record) != _scope(candidate):
        raise _ScopeError(f'foreign {source} scope')


def _labels(row, candidate, source):
    for key in ('venue', 'environment', 'account'):
        if row.get(key, candidate[key]) != candidate[key]:
            raise _ScopeError(f'foreign {source} {key}')


def _progress(stock, known, query, snapshot, fills, unit):
    old, new = query['row'], snapshot['row']
    key = 'updated_at' if stock else 'updateTime'
    if query is snapshot and key not in old:
        return None
    if stock:
        try:
            qty = equity._shares(old, 'filled_qty')
            equity._status(old, qty, equity._shares(known, 'qty'))
        except equity._Mismatch as exc:
            return str(exc)
    field = 'filled_qty' if stock else 'executedQty'
    changed = old['status'] != new['status'] or Fraction(str(old[field])) != Fraction(str(new[field]))
    if changed and old['status'].lower() in ('filled', 'canceled', 'expired', 'expired_in_match'):
        return 'terminal_conflict'
    try:
        before, after = (equity._stamp(row.get(key), 'rfc3339' if stock else 'ms')
                         for row in (old, new))
    except equity._Mismatch:
        return 'unverified_time'
    if after < before:
        return 'stale snapshot'
    for capture, update in ((query, before), (snapshot, after)):
        row = capture['row']
        start = (equity._stamp(row['submitted_at'], 'rfc3339') if stock
                 else equity._stamp(row['time'], 'ms'))
        if update < start or update > capture['observed_ns']:
            return 'time_conflict'
    # A reported cumulative quantity must already be possible at its native update.
    for row, update in ((old, before), (new, after)):
        upper = update if stock else update + 999_999
        available = sum(Fraction(str(qty)) for stamp, qty in fills.values()
                        if equity._stamp(stamp, unit) <= upper)
        if available < Fraction(str(row[field])):
            return 'time_conflict'
    if stock:
        return equity._progress(known, new, old, known['account']).get('reason')
    if (changed and before == after or before + 999_999 > query['observed_ns']
            or after + 999_999 > snapshot['observed_ns']):
        return 'unverified_time'


def _clock(stock, query, snapshot, fills, unit):
    def creation(row):
        return (equity._stamp(row['submitted_at'], 'rfc3339') if stock
                else equity._stamp(row['time'], 'ms'))

    start = creation(query['row'])
    if creation(snapshot['row']) != start:
        return 'time_conflict'
    latest_start = start + (0 if stock else 999_999)
    end = snapshot['observed_ns']
    width = equity._UNITS.get(unit, 1)
    uncertain = False
    timeline = []
    for stamp, qty in fills.values():
        try:
            first = equity._stamp(stamp, unit)
        except equity._Mismatch:
            uncertain = True
            continue
        last = first + width - 1
        if last < start or first > end:
            return 'time_conflict'
        uncertain |= first < latest_start or last > end
        timeline.append((first, Fraction(str(qty))))
    if snapshot is not query:
        # Receipt bounds the original cut; it does not fix the cut itself.
        try:
            remaining = Fraction(str(query['row'].get('filled_qty' if stock else 'executedQty')))
        except (ValueError, ZeroDivisionError):
            return 'unverified cumulative'
        if remaining < 0 or remaining > sum(q for _, q in timeline) and len(timeline) == len(fills):
            return 'cumulative_conflict'
        if len(timeline) != len(fills):
            return 'unverified_time'
        for first, group in groupby(sorted(timeline), key=lambda item: item[0]):
            if not remaining:
                break
            if first > query['observed_ns']:
                return 'time_conflict'
            uncertain |= first + width - 1 > query['observed_ns']
            quantities = [q for _, q in group]
            remaining -= sum(quantities)
            if remaining < 0:
                if len(quantities) == 1:
                    return 'cumulative_conflict'
                return 'unverified_time'
    if uncertain:
        return 'unverified_time'


def compare_unknown(asset, oid, order, query, history, journal, *, issuance=None,
                    snapshot=None, trade_time_unit, limit=100, max_pages=1000):
    """Use the original UNKNOWN intent even after local receipts arrive.

    `history` follows the corresponding audit's pagination convention. No
    acceptance is synthesized; only the supplied journal can establish it.
    """
    mapping = inspect_unknown(asset, oid, order, query, issuance=issuance)
    result = dict(mapping=mapping, venue=dict(matched=False, reason='no candidate'),
                  local=dict(matched=False, reason='unverified venue execution'))
    candidate = mapping['candidate']
    if candidate is None:
        return result
    if snapshot is None:
        snapshot = query
    else:
        fresh = inspect_unknown(asset, oid, order, snapshot,
                                issuance=dict(issuance, remote=candidate['remote']))
        if fresh['candidate'] != candidate:
            result['venue']['reason'] = fresh['status']
            return result
        if snapshot['observed_ns'] < query['observed_ns']:
            result['venue']['reason'] = 'older snapshot'
            return result
    row = snapshot['row']
    stock = asset == 'stock'
    common = dict(symbol=candidate['symbol'], account=candidate['account'])
    side = 'buy' if issuance['qty'] > 0 else 'sell'
    if stock:
        known = dict(common, id=candidate['remote'], client_order_id=oid,
                     side=side, qty=abs(issuance['qty']))
    else:
        known = dict(common, orderId=candidate['remote'], clientOrderId=oid,
                     side=side.upper(), origQty=query['row']['origQty'])

    fills = {}
    def scoped(*args, **kwargs):
        page = history(*args, **kwargs)
        _capture(page, candidate, 'trade page')
        rows = page['rows']
        for trade in rows:
            _labels(trade, candidate, 'trade')
            if trade.get('order_id' if stock else 'orderId') == candidate['remote']:
                fills[trade.get('id')] = (trade.get('transaction_time' if stock else 'time'),
                                          trade.get('qty'))
        return rows

    problem = None
    try:
        _capture(journal, candidate, 'journal')
        events = tuple(journal['events'])
        for event in events:
            _labels(event, candidate, 'event')
            if event['kind'] == 'decision':
                for planned in event['orders'].values():
                    _labels(planned, candidate, 'decision order')
    except _ScopeError as exc:
        problem = str(exc)
        events = ()
    options = dict(limit=limit, max_pages=max_pages,
                   local_time_unit=None if problem else journal.get('time_unit'))
    try:
        if stock:
            audit = equity.compare(known, row, scoped, events, venue_account=candidate['account'],
                                   local_account=None if problem else journal['account'],
                                   fid_source=None if problem else journal.get('fid_source'),
                                   activity_time_unit=trade_time_unit, **options)
            venue, local = audit['venue']['execution'], audit['local']
        else:
            local = futures.compare(known, row, scoped, events, lot_size=Futures.unit,
                                    fee_asset='USDT', trade_time_unit=trade_time_unit, **options)
            venue = local.pop('venue')
    except _ScopeError as exc:
        result['venue']['reason'] = str(exc)
    else:
        if venue['matched']:
            reason = _clock(stock, query, snapshot, fills, trade_time_unit)
            if not reason:
                reason = _progress(stock, known, query, snapshot, fills, trade_time_unit)
            if reason:
                venue = dict(venue, matched=False, reason=reason)
                local = dict(matched=False, reason='unverified venue execution')
        result.update(venue=venue, local=local)
    if problem:
        result['local'] = dict(matched=False, reason=problem)
    return result
