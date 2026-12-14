"""Explicit record-close simulation, not a venue default. Dates use the caller's clock."""
from decimal import Decimal as D
from fractions import Fraction
import json

from .amounts import money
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


def _record(journal, symbol, close):
    # Reconstruct only when a previously unrecognised right first becomes visible.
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
    return past.positions.get(symbol, {}).copy()


def prepare(journal, ticks, now, rows):
    pool = journal.account
    existing = pool.actions
    if rows or any(tick.get('dividend') for tick in ticks.values()):
        selected = select([*(v['terms'] for v in existing.values()), *rows], now)
    else:
        selected = {k:v['terms'] for k,v in existing.items() if not v['active'] and v['terms']['effective'] <= now}
    reports = []
    converted = set()
    for key, r in selected.items():
        symbol = r['asset']
        if pool.asset != 'stock' or r['currency'] != 'USD':
            raise ValueError('unsupported simulation market or currency')
        prior = existing.get(key, {})
        active = now >= r['effective']
        if prior and prior['terms'] == r and prior['active'] == active:
            continue
        state = dict(terms=r, active=active)
        event = dict(kind='action', symbol=symbol, time=now, state=state)
        if r['type'] == 'cash':
            if symbol in pool.legacy_dividends:
                raise ValueError('cannot combine anonymous and identified dividends')
            if active:
                owners = prior.get('owners')
                if owners is None:
                    owners = _record(journal, symbol, r['record'])
                amount = D(0) if r['cancelled'] else D(str(r['amount']))
                paid = D(str(r.get('paid', prior.get('paid', '0'))))
                state.update(owners=owners, paid=str(paid), due={k: str(money(amount*q)-money(paid*q))
                                                               for k,q in owners.items()})
                event['cash'] = {k: str(money(paid*q)-money(D(prior.get('paid','0'))*q)) for k,q in owners.items()}
        elif active:
            old = ratio(prior['terms']) if prior.get('active') else Fraction(1)
            change = ratio(r)/old
            if change != 1:
                if (symbol not in ticks or symbol in converted or any(o['symbol']==symbol for o in pool.pending.values())):
                    raise ValueError('split requires fresh raw mark, no other conversion or outstanding orders')
                if r['effective'] <= pool.time and any(json.loads(raw)['symbol'] == symbol for raw, in journal.db.execute(
                        "SELECT body FROM events WHERE json_extract(body,'$.kind')='fill' AND json_extract(body,'$.executed_at')>=?",
                        (r['effective'],))):
                    raise ValueError('late conversion across subsequent fills')
                converted.add(symbol)
                owners = pool.positions.get(symbol,{})
                if any((q*change).denominator != 1 for q in owners.values()):
                    raise ValueError('fractional entitlement')
                event['shares'] = {k: int(q*change) for k,q in owners.items()}
                lots(sum(event['shares'].values()))
        reports.append(event)
    for symbol, tick in ticks.items():
        if tick.get('dividend') and any(r['type']=='cash' and r['asset']==symbol for r in selected.values()):
            raise ValueError('ambiguous legacy dividend')
    return reports
