"""Read-only, one-way USD-M order audit. No account or order mutation."""
from decimal import Decimal, DecimalException, Inexact, localcontext

from fl2.quotes import number


class _Mismatch(ValueError):
    pass


def _integer(row, key):
    value = row.get(key)
    if type(value) is not int or value < 0:
        raise _Mismatch(f'invalid {key}')
    return value


def _amount(row, key):
    value = row.get(key)
    if type(value) not in (str, int, Decimal):
        raise _Mismatch(f'missing or invalid {key}')
    try:
        amount = number(value, key)
    except ValueError as error:
        raise _Mismatch(str(error)) from error
    if amount < 0:
        raise _Mismatch(f'negative {key}')
    return amount


def _order(known, snapshot, *, short_write=False):
    if not isinstance(known, dict) or not isinstance(snapshot, dict):
        raise _Mismatch('missing order identity or snapshot')
    for key in ('symbol', 'clientOrderId', 'side'):
        value = known.get(key)
        if not isinstance(value, str) or not value or snapshot.get(key) != value:
            raise _Mismatch(f'order {key} mismatch')
    if _integer(known, 'orderId') != _integer(snapshot, 'orderId'):
        raise _Mismatch('orderId mismatch')
    if (known['side'] not in ('BUY', 'SELL') or known.get('positionSide', 'BOTH') != 'BOTH'
            or snapshot.get('positionSide') != 'BOTH'):
        raise _Mismatch('expected one-way order')
    original = _amount(known, 'origQty')
    if not original or original != _amount(snapshot, 'origQty'):
        raise _Mismatch('origQty mismatch')
    filled = _amount(snapshot, 'executedQty')
    quote = None if short_write and 'cumQuote' not in snapshot else _amount(snapshot, 'cumQuote')
    status = snapshot.get('status')
    if (filled > original or quote is not None and bool(filled) != bool(quote)
            or status not in ('NEW', 'PARTIALLY_FILLED', 'FILLED', 'CANCELED', 'EXPIRED', 'EXPIRED_IN_MATCH')
            or (status == 'NEW' and filled) or (status == 'FILLED') != (filled == original)
            or (status == 'PARTIALLY_FILLED' and not filled)):
        raise _Mismatch('inconsistent order status or cumulative execution')
    return filled, quote


def _trades(known, history, limit, max_pages, result):
    symbol = known['symbol']
    seen = {}
    lower = 0
    qty = quote = fee = Decimal(0)
    for page in range(1, max_pages + 1):
        rows = history(symbol, from_id=lower, limit=limit)
        result['pages'] = page
        if not isinstance(rows, (list, tuple)) or len(rows) > limit:
            raise _Mismatch('invalid trade page')
        last = -1
        for row in rows:
            if not isinstance(row, dict) or row.get('symbol') != symbol:
                raise _Mismatch('trade symbol mismatch')
            key = _integer(row, 'id')
            if key < last:
                raise _Mismatch('unordered trade page')
            last = key
            order_id = _integer(row, 'orderId')
            if key < lower and key not in seen:
                raise _Mismatch('unseen trade below page cursor')
            if order_id != known['orderId']:
                if seen.setdefault(key, order_id) != order_id:
                    raise _Mismatch(f'conflicting trade {symbol}:{key}')
                continue
            if row.get('side') != known['side'] or row.get('positionSide') != 'BOTH':
                raise _Mismatch('trade direction mismatch')
            if row.get('commissionAsset') != 'USDT':
                raise _Mismatch('missing or non-USDT commissionAsset')
            q, price, value, commission = (_amount(row, k) for k in ('qty','price','quoteQty','commission'))
            if not q or not price or value != q * price:
                raise _Mismatch('trade quantity or notional mismatch')
            fact = (order_id, _integer(row, 'time'), q, price, value, commission)
            if key in seen:
                if seen[key] != fact:
                    raise _Mismatch(f'conflicting trade {symbol}:{key}')
                continue
            seen[key] = fact
            qty += q
            quote += value
            fee += commission
            result['trades'] += 1
        if rows and last < lower:
            raise _Mismatch('trade page did not advance')
        if len(rows) < limit:
            return qty, quote, fee, seen
        lower = last + 1
    raise _Mismatch('trade page limit reached')


def audit(known, snapshot, history, *, limit=100, max_pages=1000):
    """Compare a known order to a fixed snapshot and injected USD-M user-trade pages.

    known: symbol, clientOrderId, orderId, side and positive origQty in venue units.
    history(symbol, from_id=..., limit=...) returns ascending symbol pages with
    inclusive lower bound and optional identical overlap. Each audit starts at 0.
    matched describes only this snapshot, never order finality or permission to send.
    Transport exceptions propagate; an incomplete comparison never quotes a fee.
    """
    return _audit(known, snapshot, history, limit, max_pages)[0]


def _audit(known, snapshot, history, limit, max_pages):
    if type(limit) is not int or not 1 <= limit <= 1000 or type(max_pages) is not int or max_pages < 1:
        raise ValueError('invalid pagination bounds')
    result = dict(matched=False, pages=0, trades=0, commission_usdt=None)
    try:
        with localcontext() as ctx:
            ctx.prec = 64
            ctx.traps[Inexact] = True
            expected, notional = _order(known, snapshot)
            qty, quote, fee, seen = _trades(known, history, limit, max_pages, result)
            if qty != expected:
                raise _Mismatch('executedQty mismatch')
            if quote != notional:
                raise _Mismatch('cumQuote mismatch')
    except DecimalException:
        return dict(result, reason='trade arithmetic exceeds exact decimal range'), None
    except _Mismatch as error:
        return dict(result, reason=str(error)), None
    return dict(result, matched=True, executed_qty=str(qty), quote_qty=str(quote), commission_usdt=str(fee)), seen


def compare(known, snapshot, history, events, *, lot_size=None, fee_asset=None,
            local_time_unit=None, trade_time_unit=None, limit=100, max_pages=1000):
    """Compare one fixed venue snapshot with decoded, ordered Pool journal events.

    Supply a complete same-account event snapshot (decision, accept and fill),
    not a pending-order projection. Local oid must be the clientOrderId; fid must
    be the literal symbol:tradeId. Supply venue quantity per lot, fee currency and
    both timestamp units explicitly. No inferred mapping or state transition.
    """
    venue, seen = _audit(known, snapshot, history, limit, max_pages)
    return _local(known, events, venue, seen, lot_size=lot_size, fee_asset=fee_asset,
                  local_time_unit=local_time_unit, trade_time_unit=trade_time_unit)


def compare_many(items, events):
    """Compare same-account requests in input order, consuming the complete journal once.

    Each item supplies compare's keyword arguments except events. History is still
    requested per item. Transport and journal read exceptions propagate as in compare.
    """
    by_oid, by_fid = {}, {}
    prepared = []
    for i, item in enumerate(items):
        options = dict(item)
        known = options.pop('known')
        venue, seen = _audit(known, options.pop('snapshot'), options.pop('history'),
                             options.pop('limit', 100), options.pop('max_pages', 1000))
        bucket = []
        if seen is not None:
            by_oid.setdefault(known['clientOrderId'], []).append(i)
            # Only this order's tuple facts own a trade; other page entries are order IDs.
            seen = {key: fact for key, fact in seen.items() if isinstance(fact, tuple)}
            for key in seen:
                by_fid.setdefault(f"{known['symbol']}:{key}", []).append(i)
        prepared.append((known, bucket, venue, seen, options))

    if by_oid:
        for event in events:
            kind = event['kind']
            if kind == 'decision':
                for client in event['orders']:
                    for i in by_oid.get(client, ()):
                        prepared[i][1].append(event)
            elif kind in ('accept', 'fill'):
                owner = event.get('oid')
                for i in by_oid.get(owner, ()):
                    prepared[i][1].append(event)
                if kind == 'fill':
                    # Preserve misattributed and duplicate fills even for owners outside the batch.
                    for i in by_fid.get(event.get('fid'), ()):
                        if prepared[i][0]['clientOrderId'] != owner:
                            prepared[i][1].append(event)

    return [_local(known, bucket, venue, seen, **options)
            for known, bucket, venue, seen, options in prepared]


def _local(known, events, venue, seen, *, lot_size=None, fee_asset=None,
           local_time_unit=None, trade_time_unit=None):
    result = dict(matched=False, venue=venue)
    if seen is None:
        return dict(result, reason='venue snapshot not reconciled')
    scales = {'s': 1000, 'ms': 1}
    if fee_asset != 'USDT' or local_time_unit not in scales or trade_time_unit not in scales:
        return dict(result, reason='explicit USDT and timestamp units required')
    try:
        with localcontext() as ctx:
            ctx.prec = 64
            ctx.traps[Inexact] = True
            unit = _amount({'lot_size': lot_size}, 'lot_size')
            if not unit:
                raise _Mismatch('positive lot_size required')
            return _compare(known, events, seen, unit, scales[local_time_unit],
                            scales[trade_time_unit], result)
    except _Mismatch as exc:
        return dict(result, reason=str(exc))
    except DecimalException:
        return dict(result, reason='local arithmetic exceeds exact decimal range')


def _compare(known, events, seen, unit, local_scale, trade_scale, result):
    symbol, client = known['symbol'], known['clientOrderId']
    trades = {f'{symbol}:{key}': fact for key, fact in seen.items() if isinstance(fact, tuple)}
    accepted = planned = False
    local = set()
    differences = {}
    for event in events:
        kind = event['kind']
        if kind == 'decision' and client in event['orders']:
            order = event['orders'][client]
            qty = order.get('qty')
            if (planned or order.get('symbol') != symbol or type(qty) is not int
                    or ('BUY' if qty > 0 else 'SELL') != known['side']
                    or abs(qty)*unit != _amount(known, 'origQty')):
                raise _Mismatch('local order identity or quantity mismatch')
            planned = True
        elif kind == 'accept' and event.get('oid') == client:
            if _integer(event, 'remote') != known['orderId']:
                raise _Mismatch('remote order identity mismatch')
            accepted = True
        elif kind == 'fill':
            fid = event.get('fid')
            if event.get('oid') != client and fid not in trades:
                continue
            if not isinstance(fid, str) or not fid:
                raise _Mismatch('missing local fill identity')
            if fid in local:
                raise _Mismatch(f'duplicate journal fill {fid}')
            local.add(fid)
            if fid not in trades:
                continue
            _, stamp, qty, price, _, commission = trades[fid]
            lots = event.get('qty')
            signed = qty if known['side'] == 'BUY' else -qty
            checks = dict(oid=event.get('oid') == client, symbol=event.get('symbol') == symbol,
                          qty=type(lots) is int and lots*unit == signed,
                          price=_amount(event,'price') == price,
                          fee=_amount(event,'fee') == commission and event.get('fee_asset','USDT') == 'USDT',
                          executed_at=_integer(event,'executed_at')*local_scale == stamp*trade_scale)
            if not all(checks.values()):
                differences[fid] = [key for key, ok in checks.items() if not ok]
    if not planned or not accepted:
        raise _Mismatch('missing local decision or accepted order identity')
    missing = sorted(trades.keys() - local)
    extra = sorted(local - trades.keys())
    return dict(result, matched=not (missing or extra or differences), missing_local=missing,
                extra_local=extra, differences=differences)
