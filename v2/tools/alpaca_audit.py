"""Read-only audit of a fixed, known whole-share Alpaca order snapshot."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext

from fl2.quotes import number


class _Mismatch(ValueError):
    pass


def _id(value):
    if not isinstance(value, str) or not value.strip():
        raise _Mismatch('missing identity')
    return value


def _decimal(row, key):
    value = row.get(key)
    if type(value) not in (str, int, Decimal):
        raise _Mismatch(f'missing or invalid {key}')
    try:
        return number(value, key)
    except ValueError as exc:
        raise _Mismatch(str(exc)) from exc


def _shares(row, key):
    qty = _decimal(row, key)
    if qty < 0 or qty != qty.to_integral_value():
        raise _Mismatch('expected whole shares')
    return qty


def _pages(read, limit, max_pages, normalize):
    seen, tokens = {}, set()
    token = None
    for _ in range(max_pages):
        page = read(token=token, limit=limit)
        if not isinstance(page, (list, tuple)) or len(page) > limit:
            raise _Mismatch('invalid activity page')
        count = len(seen)
        for row in page:
            if not isinstance(row, dict):
                raise _Mismatch('invalid activity')
            key = _id(row.get('id'))
            fact = normalize(row)
            if seen.setdefault(key, fact) != fact:
                raise _Mismatch(f'conflicting activity {key}')
        if page and count == len(seen):
            raise _Mismatch('activity page did not advance')
        if len(page) < limit:
            return seen
        token = page[-1]['id']
        if token in tokens:
            raise _Mismatch('repeated page token')
        tokens.add(token)
    raise _Mismatch('page limit reached')


def _fill(row):
    if row.get('activity_type') != 'FILL' or row.get('side') not in ('buy','sell'):
        raise _Mismatch('invalid fill type or side')
    qty, price = _shares(row,'qty'), _decimal(row,'price')
    if not qty or price <= 0 or row.get('transaction_time') is None:
        raise _Mismatch('invalid fill economics')
    return (_id(row.get('order_id')), _id(row.get('symbol')), row['side'],
            qty, price, row['transaction_time'])


def _fee(row):
    if row.get('activity_type') != 'FEE':
        raise _Mismatch('expected independent fee activity')
    return (row.get('order_id'), row.get('fill_id'), row.get('currency'),
            row.get('status'), _decimal(row,'net_amount'))


def _fees(oid, fills, read, coverage, limit, max_pages):
    if read is None:
        return dict(matched=False, reason='missing fee source')
    receipts = _pages(read, limit, max_pages, _fee)
    linked, unresolved = {}, []
    for key, (order, fill, currency, status, amount) in receipts.items():
        if order and order != oid:
            if fill and fill in fills:
                raise _Mismatch('conflicting fee ownership')
            continue
        if (not order and fill not in fills) or (fill is not None and fill not in fills):
            unresolved.append(key)
            continue
        if currency != 'USD' or status != 'executed' or amount > 0:
            unresolved.append(key)
            continue
        linked[key] = -amount
    covered = (isinstance(coverage, dict) and coverage.get('order_id') == oid
               and coverage.get('complete') is True and isinstance(coverage.get('fee_ids'), list)
               and set(coverage['fee_ids']) == linked.keys() and len(coverage['fee_ids']) == len(linked))
    matched = covered and not unresolved
    total = str(sum(linked.values(), Decimal(0)))
    return dict(matched=matched, linked_usd=total, total_usd=total if matched else None,
                coverage_confirmed=covered, unresolved=unresolved)


def _day(value):
    if type(value) is date:
        return value
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise _Mismatch('missing or invalid settlement date evidence') from exc


def _settlement(oid, fills, trading_day, settlement_date, settled):
    if not fills:
        return dict(matched=False, reason='not applicable: no fills', fills={})
    details = {}
    for key, fact in fills.items():
        expected = actual = None
        if trading_day and settlement_date:
            day = _day(trading_day(fact[-1]))
            value = settlement_date(day)
            if value is not None:
                expected = _day(value)
                if expected < day:
                    raise _Mismatch('settlement precedes trade')
        receipt = settled.get(key)
        if receipt is not None:
            if receipt.get('order_id') != oid or receipt.get('fill_id') != key:
                raise _Mismatch('settlement identity mismatch')
            if receipt.get('status') == 'settled':
                actual = _day(receipt.get('settlement_date'))
        details[key] = dict(expected=str(expected) if expected else None,
                            actual=str(actual) if actual else None,
                            matched=actual is not None and actual == expected)
    return dict(matched=all(r['matched'] for r in details.values()), fills=details)


def audit(known, snapshot, history, *, fee_history=None, fee_coverage=None,
          trading_day=None, settlement_date=None, settled=None, average_places=4,
          limit=100, max_pages=1000):
    """Read two fixed activity streams via read(token=None, limit=100), restarting from None.

    known and snapshot share id, client_order_id, symbol, side and qty. Compare
    filled_avg_price at average_places decimal dollars, ROUND_HALF_UP. Fee coverage
    is an independent complete order-specific manifest of executed debit IDs,
    including an explicit empty list for zero fees. settled maps fill IDs to actual
    settlement receipts. Calendar dates never prove settlement or unlock cash.
    Transport exceptions propagate. No result authorizes trading.
    """
    if (type(average_places) is not int or not 0 <= average_places <= 12 or type(limit) is not int
            or not 1 <= limit <= 100 or type(max_pages) is not int or max_pages < 1):
        raise ValueError('invalid precision or page bounds')
    result = {}
    with localcontext() as ctx:
        ctx.prec = 64
        try:
            for key in ('id','client_order_id','symbol','side'):
                if _id(known.get(key)) != snapshot.get(key):
                    raise _Mismatch(f'order {key} mismatch')
            oid = known['id']
            original = _shares(known,'qty')
            if known['side'] not in ('buy','sell') or not original or original != _shares(snapshot,'qty'):
                raise _Mismatch('order terms mismatch')
        except _Mismatch as exc:
            return {key:dict(matched=False,reason=str(exc)) for key in ('execution','fees','settlement')}
        try:
            rows = _pages(history,limit,max_pages,_fill)
            fills = {k:v for k,v in rows.items() if v[0] == oid}
            if any(v[1:3] != (known['symbol'],known['side']) for v in fills.values()):
                raise _Mismatch('fill symbol or side mismatch')
        except _Mismatch as exc:
            fills = {}
            result['execution'] = dict(matched=False,reason=str(exc))
            result['settlement'] = dict(matched=False,reason='unverified fill identities')
        try:
            result['fees'] = _fees(oid,fills,fee_history,fee_coverage,limit,max_pages)
        except _Mismatch as exc:
            result['fees'] = dict(matched=False,reason=str(exc))
        if 'execution' in result:
            return result
        qty = sum((v[3] for v in fills.values()),Decimal(0))
        amount = sum((v[3]*v[4] for v in fills.values()),Decimal(0))
        execution = dict(matched=False, shares=int(qty), amount_usd=str(amount), average_places=average_places)
        result['execution'] = execution
        try:
            if qty != _shares(snapshot,'filled_qty') or qty > original:
                raise _Mismatch('filled_qty mismatch')
            status = snapshot.get('status')
            if ((status == 'filled') != (qty == original) or (status == 'partially_filled' and not qty)
                    or (status == 'new' and qty) or status not in ('new','partially_filled','filled','canceled','expired')):
                raise _Mismatch('order status mismatch')
            if qty:
                average = (amount/qty).quantize(Decimal(1).scaleb(-average_places), rounding=ROUND_HALF_UP)
                if average != _decimal(snapshot,'filled_avg_price'):
                    raise _Mismatch('filled_avg_price mismatch')
            elif snapshot.get('filled_avg_price') is not None and _decimal(snapshot,'filled_avg_price') != 0:
                raise _Mismatch('unexpected average without fills')
            execution['matched'] = True
        except _Mismatch as exc:
            execution['reason'] = str(exc)
        try:
            result['settlement'] = _settlement(oid,fills,trading_day,settlement_date,settled or {})
            if qty != _shares(snapshot,'filled_qty'):
                result['settlement'].update(matched=False,reason='incomplete fill coverage')
        except _Mismatch as exc:
            result['settlement'] = dict(matched=False,reason=str(exc))
    return result
