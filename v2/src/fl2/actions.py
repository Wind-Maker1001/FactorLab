"""Explicit record-close simulation, not a venue default. Dates use the caller's clock."""
from decimal import Decimal as D
from fractions import Fraction
import json

from .amounts import ledger_context, money
from .quotes import number, lots


def known(row):
    return max(row[k] for k in ('announced_at', 'available_at', 'disclosed_at'))


def select(rows, cutoff):
    """Select by source revision; payment is cumulative actual cash per record share."""
    visible = {}
    for r in rows:
        if any(type(r.get(k)) is not int for k in ('announced_at','available_at','disclosed_at')):
            raise ValueError('missing action availability')
        if known(r) > cutoff:
            continue
        if (not all(isinstance(r.get(k), str) and r[k].strip() for k in ('id','source','asset','currency'))
                or r.get('rule') != 'sim_record_close' or r.get('basis') != 'pre_split_share'
                or type(r.get('cancelled')) is not bool or type(r.get('revision')) is not int
                or r['revision'] < 0 or type(r.get('effective')) is not int):
            raise ValueError('invalid action identity, revision or market rule')
        if r['type'] == 'cash':
            if (type(r.get('record')) is not int or type(r.get('planned')) is not int
                    or not r['record'] < r['effective'] <= r['planned'] or number(r['amount'],'amount') < 0):
                raise ValueError('invalid dividend terms')
            if 'paid_at' in r or 'paid' in r:
                if (type(r.get('paid_at')) is not int or not r['effective'] <= r['paid_at'] <= known(r)
                        or number(r.get('paid'),'paid') < 0):
                    raise ValueError('invalid actual settlement')
        elif r['type'] == 'split':
            if any(type(r.get(k)) is not int or r[k] <= 0 for k in ('new','old')):
                raise ValueError('invalid share ratio')
        else:
            raise ValueError('unsupported action')
        visible.setdefault(r['id'], []).append(r)
    result = {}
    for key, versions in visible.items():
        if len({tuple(r.get(k) for k in ('asset','source','type','currency','record','effective')) for r in versions}) != 1:
            raise ValueError('changed entitlement identity')
        latest = max(versions, key=lambda r: r['revision'])
        if any(r != latest and r['revision'] == latest['revision'] for r in versions):
            raise ValueError('conflicting action revision')
        result[key] = latest
    return result


def ratio(row):
    return Fraction(1) if row['cancelled'] else Fraction(row['new'], row['old'])


def _convert(owners, change):
    if any((q*change).denominator != 1 for q in owners.values()):
        raise ValueError('fractional entitlement')
    result = {k: int(q*change) for k,q in owners.items()}
    lots(sum(result.values()))
    return result


def _record(journal, symbol, close, splits):
    # The journal contains the conversions known then, not necessarily those effective then.
    from .ledger import Pool
    past = Pool('stock', 0)
    seen = False
    for raw, in journal.db.execute('SELECT body FROM events ORDER BY seq'):
        event = json.loads(raw)
        if event['kind'] in ('action', 'mark') and event['time'] > close:
            break
        if event['kind'] == 'mark':
            if event['symbol'] == symbol and event['time'] == close:
                seen = True
        past.apply(event)
    if not seen:
        raise ValueError('missing record close')
    change = Fraction(1)
    for key, terms in splits.items():
        if terms['asset'] == symbol and terms['effective'] <= close:
            posted = past.actions.get(key)
            change *= ratio(terms)
            if posted and posted['active']:
                change /= ratio(posted['terms'])
    return _convert(past.positions.get(symbol, {}), change)


def _settle(event, prior, owners, basis_at, vouchers):
    state = event['state']
    r = state['terms']
    amount = D(0) if r['cancelled'] else D(str(r['amount']))
    previous = prior.get('settled')
    receipts = prior.get('receipts', {}).copy()
    if previous is None:
        # A legacy checkpoint records the original paid unit and the owners it was applied to.
        unit = D(prior.get('paid', '0'))
        previous = {k: str(money(unit*q)) for k,q in prior.get('owners', {}).items()}
        if 'paid_at' in prior.get('terms', {}):
            receipts[str(prior['terms']['paid_at'])] = str(unit)
    latest = max(map(int, receipts), default=None)
    settled = previous
    for voucher in vouchers:
        at = voucher['paid_at']
        unit = D(str(voucher['paid']))
        if D(receipts.setdefault(str(at), str(unit))) != unit:
            raise ValueError('conflicting cumulative payment')
        if latest is not None and at <= latest:
            continue
        if at < basis_at:
            raise ValueError('ambiguous historical payment share basis')
        settled = {k: str(money(unit*q)) for k,q in owners.items()}
        latest = at
    state.update(owners=owners, settled=settled, receipts=receipts,
                 due={k: str(money(amount*q)-D(settled.get(k,'0'))) for k,q in owners.items()})
    event['cash'] = {k: str(D(v)-D(previous.get(k,'0'))) for k,v in settled.items()}


def _conversions(journal, ticks, splits, changes):
    pool = journal.account
    result = {}
    starts = {}
    for key in changes:
        r = splits[key]
        symbol = r['asset']
        starts[symbol] = min(starts.get(symbol, r['effective']), r['effective'])
    for symbol, start in starts.items():
        if symbol not in ticks or any(o['symbol']==symbol for o in pool.pending.values()):
            raise ValueError('split requires fresh raw mark and no outstanding orders')
        if start <= pool.time and journal.db.execute(
                "SELECT 1 FROM events WHERE json_extract(body,'$.kind')='fill' "
                "AND json_extract(body,'$.symbol')=? AND json_extract(body,'$.executed_at')>=? LIMIT 1",
                (symbol,start)).fetchone():
            raise ValueError('late conversion across subsequent fills')
        # No intervening fills: undo posted ratios, then check every effective intermediate lot.
        chain = sorted((r['effective'],k) for k,r in splits.items()
                       if r['asset']==symbol and r['effective'] >= start)
        undo = Fraction(1)
        for _, key in chain:
            prior = pool.actions.get(key)
            if prior and prior['active']:
                undo /= ratio(prior['terms'])
        owners = _convert(pool.positions.get(symbol,{}), undo)
        previous = None
        for effective, key in chain:
            factor = ratio(splits[key])
            if factor != 1:
                if previous == effective:
                    raise ValueError('simultaneous conversions')
                previous = effective
                owners = _convert(owners, factor)
        result[symbol] = owners
    return result


@ledger_context()
def prepare(journal, ticks, now, rows):
    pool = journal.account
    existing = pool.actions
    if not rows and not any(tick.get('dividend') for tick in ticks.values()) and not any(
            not v['active'] and v['terms']['effective'] <= now for v in existing.values()):
        return []
    rows = list(rows)
    selected = select([*(v['terms'] for v in existing.values()), *rows], now)
    splits = {k:r for k,r in selected.items() if r['type']=='split' and r['effective'] <= now}
    changes = set()
    basis_times = {}
    for key, r in splits.items():
        prior = existing.get(key, {})
        old = ratio(prior['terms']) if prior.get('active') else Fraction(1)
        if ratio(r) != old:
            changes.add(key)
        basis_times[key] = now if key in changes else prior.get('basis_at', known(r))
    vouchers = {}
    for r in rows:
        if known(r) <= now and r['type'] == 'cash' and 'paid_at' in r:
            vouchers.setdefault(r['id'], []).append(r)
    records = {}
    reports = []
    converted = _conversions(journal, ticks, splits, changes)
    for key, r in selected.items():
        symbol = r['asset']
        if pool.asset != 'stock' or r['currency'] != 'USD':
            raise ValueError('unsupported simulation market or currency')
        prior = existing.get(key, {})
        active = now >= r['effective']
        affected = active and r['type']=='cash' and any(
            splits[k]['asset']==symbol and splits[k]['effective'] <= r['record'] for k in changes)
        if not affected and prior and prior['terms'] == r and prior['active'] == active and key not in vouchers:
            continue
        state = dict(terms=r, active=active)
        event = dict(kind='action', symbol=symbol, time=now, state=state)
        if r['type'] == 'cash':
            if symbol in pool.legacy_dividends:
                raise ValueError('cannot combine anonymous and identified dividends')
            if active:
                record = (symbol, r['record'])
                if affected or 'owners' not in prior:
                    if record not in records:
                        records[record] = _record(journal, *record, splits)
                    owners = records[record]
                else:
                    owners = prior['owners']
                basis_at = max((basis_times[k] for k,t in splits.items()
                                if t['asset']==symbol and t['effective'] <= r['record']), default=r['record'])
                evidence = sorted(vouchers.get(key, ()), key=lambda v: v['paid_at'])
                _settle(event, prior, owners, basis_at, evidence)
                if state == prior:
                    continue
        elif active:
            state['basis_at'] = basis_times[key]
            if key in changes and symbol in converted:
                event['shares'] = converted.pop(symbol)
        reports.append(event)
    for symbol, tick in ticks.items():
        if tick.get('dividend') and any(r['type']=='cash' and r['asset']==symbol for r in selected.values()):
            raise ValueError('ambiguous legacy dividend')
    return reports
