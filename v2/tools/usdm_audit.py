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


def _order(known, snapshot):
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
    quote = _amount(snapshot, 'cumQuote')
    status = snapshot.get('status')
    if (filled > original or bool(filled) != bool(quote)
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
            return qty, quote, fee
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
    if type(limit) is not int or not 1 <= limit <= 1000 or type(max_pages) is not int or max_pages < 1:
        raise ValueError('invalid pagination bounds')
    result = dict(matched=False, pages=0, trades=0, commission_usdt=None)
    try:
        with localcontext() as ctx:
            ctx.prec = 64
            ctx.traps[Inexact] = True
            expected, notional = _order(known, snapshot)
            qty, quote, fee = _trades(known, history, limit, max_pages, result)
            if qty != expected:
                raise _Mismatch('executedQty mismatch')
            if quote != notional:
                raise _Mismatch('cumQuote mismatch')
    except DecimalException:
        return dict(result, reason='trade arithmetic exceeds exact decimal range')
    except _Mismatch as error:
        return dict(result, reason=str(error))
    return dict(result, matched=True, executed_qty=str(qty), quote_qty=str(quote), commission_usdt=str(fee))
