"""Compare an UNKNOWN with an already captured native response. Never queries a venue.

`issuance` must come from an independent external submission record, `query`
from the authenticated query capture. Their scope is venue/environment/account.
The caller establishes provenance and comparable UTC clocks; local simulations,
caller-added labels and decision deadlines are not submission evidence.
`sent_ns` and `observed_ns` are inclusive UTC bounds in integer nanoseconds.
Only `found` includes a row. `not_found` and `failed` never establish absence.
"""
from decimal import Inexact, localcontext

from fl2.usdm import Futures

import alpaca_audit as equity
import usdm_audit as futures


def _scope(record):
    scope = tuple(record.get(k) for k in ('venue', 'environment', 'account'))
    if all(isinstance(v, str) and v.strip() for v in scope):
        return scope


def _native(asset, oid, order, row, lot_size, *, short_write=False):
    qty = order['qty']
    if type(qty) is not int or not qty:
        raise ValueError('invalid signed lots')
    sign = 'buy' if qty > 0 else 'sell'
    symbol = equity._id(order['symbol'])
    lot = 1 if asset == 'stock' else Futures.unit
    if futures._amount({'lot': lot_size}, 'lot') != lot:
        raise ValueError('submission unit differs from local market')
    if asset == 'stock':
        remote = equity._id(row.get('id'))
        if (row.get('client_order_id') != oid or row.get('symbol') != symbol
                or row.get('side') != sign or equity._shares(row, 'qty') != abs(qty)
                or equity._shares(row, 'filled_qty') > abs(qty) or row.get('type') != 'limit'
                or row.get('time_in_force') != order['tif'].lower() or order['reduce_only'] is not False):
            raise ValueError('equity order mismatch')
        price_key = 'limit_price'
    else:
        remote = futures._integer(row, 'orderId')
        with localcontext() as ctx:
            ctx.prec = len(lot.as_tuple().digits) + len(str(abs(qty)))
            ctx.traps[Inexact] = True
            original = abs(qty) * lot
        futures._order(dict(symbol=symbol, clientOrderId=oid, side=sign.upper(),
                            orderId=remote, origQty=original), row, short_write=short_write)
        if (row.get('type') != 'LIMIT' or row.get('timeInForce') != order['tif']
                or row.get('reduceOnly') is not order['reduce_only']):
            raise ValueError('USD-M order mismatch')
        price_key = 'price'
    price = futures._amount(row, price_key)
    if not price or price != futures._amount(order, 'limit'):
        raise ValueError('limit price mismatch')
    return remote


def inspect_unknown(asset, oid, order, query, *, issuance=None, observation=None):
    """Return a candidate identity, never a settlement or a trading permission.

    issuance: scope, oid, symbol, qty (signed lots), lot_size, limit, tif,
    reduce_only, sent_ns, optional remote. query: scope, oid, symbol, outcome,
    observed_ns, row. Scope fields are top-level in both source records.
    """
    venue = {'stock': 'alpaca', 'perp': 'usdm'}[asset]
    equity._id(oid)
    if order.get('status') != 'UNKNOWN':
        raise ValueError('expected UNKNOWN order')
    issuance = issuance or {}
    outcome = query['outcome']
    if outcome not in ('found', 'not_found', 'failed'):
        raise ValueError('invalid query outcome')
    result = dict(query=outcome, status='unverified_scope', candidate=None)
    scope = _scope(issuance)
    if not scope or not _scope(query):
        return result
    row = query.get('row') or {}
    if (scope != _scope(query) or scope[0] != venue or any(
            obj.get(k, value) != value for obj in (order, row)
            for k, value in zip(('venue', 'environment', 'account'), scope))):
        return dict(result, status='account_conflict')
    if any(r.get('oid') != oid or r.get('symbol') != order['symbol'] for r in (issuance, query)):
        return dict(result, status='identity_conflict')
    if outcome != 'found':
        return dict(result, status=outcome)
    start, end = issuance.get('sent_ns'), query.get('observed_ns')
    if type(start) is not int or type(end) is not int:
        return dict(result, status='unverified_time')
    if start > end:
        return dict(result, status='time_conflict')
    try:
        stamp = (equity._stamp(row.get('submitted_at'), 'rfc3339') if asset == 'stock'
                 else equity._stamp(row.get('time'), 'ms'))
    except equity._Mismatch:
        return dict(result, status='unverified_time')
    # USD-M reports the millisecond bucket; RFC3339 denotes the supplied instant.
    last = stamp + 999_999 if asset == 'perp' else stamp
    if last < start or stamp > end:
        return dict(result, status='time_conflict')
    if stamp < start or last > end:
        return dict(result, status='unverified_time')
    # Legacy regular-session submissions omit this flag. A match is only a candidate.
    if asset == 'stock' and any(source.get('extended_hours', False) is not False
                                for source in (order, issuance, row)):
        return dict(result, status='order_conflict', reason='equity session mismatch')
    if 'lot_size' not in issuance:
        return dict(result, status='unverified_unit')
    try:
        if (any(type(issuance.get(k)) is not type(order[k]) or issuance[k] != order[k]
                for k in ('qty', 'tif', 'reduce_only'))
                or futures._amount(issuance, 'limit') != futures._amount(order, 'limit')):
            raise ValueError('submission terms mismatch')
        remote = _native(asset, oid, order, row, issuance['lot_size'])
    except ValueError as exc:
        return dict(result, status='order_conflict', reason=str(exc))
    for source in (issuance, order, query):
        prior = source.get('remote')
        if prior is not None and (type(prior) is not type(remote) or prior != remote):
            return dict(result, status='remote_conflict')
    candidate = dict(venue=venue, environment=scope[1], account=scope[2],
                     symbol=order['symbol'], oid=oid, remote=remote)
    if observation is not None:
        if asset == 'stock':
            lots = equity._shares(row, 'filled_qty')
        else:
            lots, remainder = divmod(futures._amount(row, 'executedQty'), Futures.unit)
            if remainder:
                return dict(result, status='order_conflict', reason='fractional execution lot')
        if lots > 0:
            observation.update(candidate, created_ns=stamp, lots=int(lots))
    return dict(result, status='candidate_only', candidate=candidate)
