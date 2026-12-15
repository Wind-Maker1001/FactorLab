"""Read-only audit of a fixed, known whole-share Alpaca order snapshot."""
import re
from datetime import date, datetime, timezone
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
    return _audit(known, snapshot, history, fee_history=fee_history, fee_coverage=fee_coverage,
                  trading_day=trading_day, settlement_date=settlement_date, settled=settled,
                  average_places=average_places, limit=limit, max_pages=max_pages)


def _audit(known, snapshot, history, *, fee_history=None, fee_coverage=None,
           trading_day=None, settlement_date=None, settled=None, average_places=4,
           limit=100, max_pages=1000, verified=None):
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
            _status(snapshot, qty, original)
            if qty:
                average = (amount/qty).quantize(Decimal(1).scaleb(-average_places), rounding=ROUND_HALF_UP)
                if average != _decimal(snapshot,'filled_avg_price'):
                    raise _Mismatch('filled_avg_price mismatch')
            elif snapshot.get('filled_avg_price') is not None and _decimal(snapshot,'filled_avg_price') != 0:
                raise _Mismatch('unexpected average without fills')
            execution['matched'] = True
            if verified is not None:
                verified.update(fills)
        except _Mismatch as exc:
            execution['reason'] = str(exc)
        try:
            result['settlement'] = _settlement(oid,fills,trading_day,settlement_date,settled or {})
            if qty != _shares(snapshot,'filled_qty'):
                result['settlement'].update(matched=False,reason='incomplete fill coverage')
        except _Mismatch as exc:
            result['settlement'] = dict(matched=False,reason=str(exc))
    return result


_UNITS = {'s':10**9, 'ms':10**6, 'us':1000, 'ns':1}


def _stamp(value, unit):
    if unit in _UNITS and type(value) is int:
        return value * _UNITS[unit]
    if unit == 'rfc3339' and isinstance(value, str):
        m = re.fullmatch(r'(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)', value)
        if m:
            try:
                t = datetime.fromisoformat(m[1]+m[3].replace('Z','+00:00'))
            except ValueError as exc:
                raise _Mismatch('invalid timestamp') from exc
            d = t - datetime(1970,1,1,tzinfo=timezone.utc)
            return (d.days*86400+d.seconds)*10**9 + int((m[2] or '').ljust(9,'0'))
    raise _Mismatch('unverified timestamp or precision')


def _status(snapshot, qty, original):
    status = snapshot.get('status')
    if ((status == 'filled') != (qty == original) or (status == 'partially_filled' and not qty)
            or (status == 'new' and qty) or status not in ('new','partially_filled','filled','canceled','expired')):
        raise _Mismatch('order status mismatch')


def _progress(known, snapshot, previous, account):
    if previous is None:
        return dict(matched=False, reason='no prior snapshot')
    try:
        if (previous.get('account',account) != account or any(previous.get(k) != known[k]
                for k in ('id','client_order_id','symbol','side')) or _shares(previous,'qty') != _shares(known,'qty')):
            raise _Mismatch('prior order scope mismatch')
        old, new = (_stamp(s.get('updated_at'),'rfc3339') for s in (previous,snapshot))
        if new < old:
            raise _Mismatch('stale snapshot')
        before, after = (_shares(s,'filled_qty') for s in (previous,snapshot))
        if after < before:
            raise _Mismatch('cumulative fill regression')
        if before == after and before and _decimal(previous,'filled_avg_price') != _decimal(snapshot,'filled_avg_price'):
            raise _Mismatch('unexplained average correction')
        if (new == old or previous.get('status') in ('filled','canceled','expired')) and (
                before != after or previous.get('status') != snapshot.get('status')):
            raise _Mismatch('conflicting same-time or terminal snapshot')
    except _Mismatch as exc:
        return dict(matched=False,reason=str(exc))
    return dict(matched=True)


def compare(known, snapshot, history, events, *, venue_account, local_account, fid_source,
            local_time_unit, activity_time_unit, previous=None, average_places=4, limit=100, max_pages=1000):
    """Compare fixed account exports; previous is an optional prior official order snapshot.

    Account labels bind their respective entire exports. fid_source must explicitly
    attest 'alpaca_activity_id'. Times are integer s/ms/us/ns or rfc3339 (up to ns),
    compared exactly, never bucketed. History checks cumulative continuity only.
    Local refers to journal execution facts, never fee, settlement or trading authority.
    """
    _id(venue_account)
    def scoped(token, limit):
        page = history(token=token, limit=limit)
        if isinstance(page,(list,tuple)) and any(isinstance(r,dict) and r.get('account',venue_account) != venue_account for r in page):
            raise _Mismatch('foreign activity account')
        return page
    if any(s.get('account',venue_account) != venue_account for s in (known,snapshot)):
        raise ValueError('foreign order account')
    fills = {}
    venue = _audit(known,snapshot,scoped,verified=fills,average_places=average_places,limit=limit,max_pages=max_pages)
    result = dict(venue=venue, local=dict(matched=False), history=dict(matched=False,reason='unverified current snapshot'))
    if not venue['execution']['matched']:
        result['local']['reason']='unverified current snapshot'
        return result
    result['history'] = _progress(known,snapshot,previous,venue_account)
    try:
        if local_account != venue_account or fid_source != 'alpaca_activity_id':
            raise _Mismatch('unverified account or activity identity mapping')
        if any(u not in (*_UNITS,'rfc3339') for u in (local_time_unit,activity_time_unit)):
            raise _Mismatch('explicit time units required')
        oid = known['client_order_id']
        sign = 1 if known['side']=='buy' else -1
        planned = accepted = False
        seen, differences = set(), {}
        for e in events:
            if e.get('account',local_account) != local_account:
                raise _Mismatch('foreign journal account')
            if e['kind']=='decision' and oid in e['orders']:
                o = e['orders'][oid]
                if (planned or o.get('account',local_account)!=local_account or o.get('symbol')!=known['symbol']
                        or type(o.get('qty')) is not int or o['qty']!=sign*int(_shares(known,'qty'))):
                    raise _Mismatch('decision order mismatch')
                planned=True
            elif e['kind']=='accept' and e.get('oid')==oid:
                if not planned or e.get('remote')!=known['id']:
                    raise _Mismatch('accepted order mismatch')
                accepted=True
            elif e['kind']=='fill' and (e.get('oid')==oid or e.get('fid') in fills):
                key=_id(e.get('fid'))
                if key in seen:
                    raise _Mismatch('duplicate journal fill '+key)
                seen.add(key)
                if key not in fills:
                    continue
                _,symbol,_,qty,price,stamp=fills[key]
                checks=dict(oid=e.get('oid')==oid,symbol=e.get('symbol')==symbol,
                    qty=type(e.get('qty')) is int and e['qty']==sign*int(qty),price=_decimal(e,'price')==price,
                    executed_at=_stamp(e.get('executed_at'),local_time_unit)==_stamp(stamp,activity_time_unit))
                if not all(checks.values()):
                    differences[key]=[k for k,v in checks.items() if not v]
        if not accepted:
            raise _Mismatch('missing decision or acceptance')
        missing,extra=sorted(fills.keys()-seen),sorted(seen-fills.keys())
        result['local']=dict(matched=not (missing or extra or differences),missing_local=missing,
                             extra_local=extra,differences=differences)
    except _Mismatch as exc:
        result['local']['reason']=str(exc)
    return result
