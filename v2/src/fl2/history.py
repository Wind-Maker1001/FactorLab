"""Source-local facts. All instants are integer UTC milliseconds; ranges are half open."""
from collections import defaultdict
from itertools import chain
import json
from math import isfinite
from pathlib import Path

from .market import Close, History


def fact(asset, time, field, value, available_at=None, revision=0, **evidence):
    return dict(asset=asset, time=time, field=field, value=value, available_at=available_at,
                revision=revision, **evidence)


def merge(*batches):
    """Union overlapping reads of one fixed edition, including changed old partitions."""
    meta = batches[0]['meta']
    if any(b['meta'] != meta for b in batches):
        raise ValueError('different editions')
    records = {json.dumps(r, sort_keys=True, allow_nan=False): r
               for r in chain.from_iterable(b['facts'] for b in batches)}
    return dict(meta=meta, facts=[records[k] for k in sorted(records)])


def save(output, data):
    directory = Path(output)
    directory.mkdir(parents=True)
    stage = directory / 'pending'
    stage.write_text(json.dumps(data, allow_nan=False), encoding='utf8')
    stage.rename(directory / 'result.json')


def load(directory):
    return json.loads((Path(directory) / 'result.json').read_text(encoding='utf8'))


def _select(rows, cutoff):
    if len(rows) > 1:
        rows = sorted(rows, key=lambda r: json.dumps(r, sort_keys=True))
    visible = []
    known = False
    for r in rows:
        at = r.get('available_at')
        if at is not None and type(at) is not int:
            return [], 'invalid available_at'
        if cutoff is not None:
            if at is None:
                continue
            known = True
            if at > cutoff:
                continue
        for key in ('disclosed_at', 'known_until'):
            if key in r and type(r[key]) is not int:
                return [], 'invalid ' + key
        if cutoff is not None and not r.get('disclosed_at', cutoff) <= cutoff < r.get('known_until', cutoff + 1):
            continue
        if type(r.get('revision')) is not int:
            return [], 'invalid revision'
        visible.append(r)
    if not visible:
        return [], 'not_arrived' if known else 'unknown_availability'
    revision = max(r['revision'] for r in visible)
    latest = [r for r in visible if r['revision'] == revision]
    missing = 0
    for r in latest:
        if (r['field'] == 'alias' or 'until' in r) and type(r.get('until')) is not int:
            return latest, 'invalid until'
        value = r.get('value')
        if value is None:
            missing += 1
            continue
        if type(value) is bool and r['field'] != 'is_st':
            return latest, 'invalid value'
        if r['field'] in ('open', 'high', 'low', 'close', 'adj_close', 'volume', 'amount',
                          'quote_volume', 'split', 'funding_rate', 'mark_price', 'payment', 'ex_dividend'):
            try:
                number = float(value)
            except (ValueError, TypeError, OverflowError):
                return latest, 'invalid number'
            if not isfinite(number) or (r['field'] in ('close', 'split') and number <= 0):
                return latest, 'invalid number'
    if missing:
        return latest, 'missing' if missing == len(latest) else 'conflict'
    if len(latest) > 1 and json.dumps(latest[0], sort_keys=True) != json.dumps(latest[-1], sort_keys=True):
        return latest, 'conflict'
    return latest, None


def _facts(snapshot):
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('facts'), list):
        raise ValueError('invalid facts')
    for row in snapshot['facts']:
        if not isinstance(row, dict) or not isinstance(row.get('asset'), str) or not row['asset']:
            raise ValueError('invalid fact key')
        yield row


def resolve(snapshot, venue, code, time, cutoff=None):
    if type(time) is not int or (cutoff is not None and type(cutoff) is not int):
        raise ValueError('invalid time')
    groups = defaultdict(list)
    for r in _facts(snapshot):
        if r.get('field') == 'alias' and r.get('venue') == venue and type(r.get('time')) is int and r['time'] <= time:
            groups[r['asset'], r['time']].append(r)
    matches = set()
    for group in groups.values():
        latest, error = _select(group, cutoff)
        if not any(r.get('value') == code and (type(r.get('until')) is not int or time < r['until']) for r in latest):
            continue
        if error:
            raise ValueError(error)
        matches.add(latest[0]['asset'])
    if len(matches) != 1:
        raise ValueError('ambiguous' if matches else 'uncovered')
    return matches.pop()


def query(snapshot, *, source, version, asset, start, end, fields, cutoff=None):
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('meta'), dict):
        raise ValueError('invalid snapshot')
    meta = snapshot['meta']
    if not isinstance(meta.get('fields'), list):
        raise ValueError('invalid fields')
    if (source, version) != (meta['source'], meta['version']):
        raise ValueError('wrong edition')
    if not all(isinstance(s, str) and s for s in (asset, source, version)) or not (
            isinstance(fields, list) and fields and all(isinstance(f, str) and f for f in fields)
            and type(start) is type(end) is int and start < end
            and (cutoff is None or type(cutoff) is int)):
        raise ValueError('invalid slice')
    wanted = set(fields)
    groups = defaultdict(list)
    invalid = set()
    for row in _facts(snapshot):
        if row['asset'] != asset:
            continue
        t, f = row.get('time'), row.get('field')
        if type(t) is int and not start <= t < end:
            continue
        if not isinstance(f, str) or not f:
            if type(t) is not int or cutoff is None or t <= cutoff:
                invalid.add((t if type(t) is int else None, None, 'invalid field'))
            continue
        if f not in wanted:
            continue
        if type(t) is not int:
            invalid.add((None, f, 'invalid time'))
            continue
        if cutoff is not None and ((t > cutoff and f != 'terms') or
                                   (f in ('funding_rate', 'mark_price', 'rate_type') and t == cutoff)):
            continue
        venue = row.get('venue') if f == 'alias' else ''
        if f == 'alias' and (not isinstance(venue, str) or not venue):
            invalid.add((t, f, 'invalid venue'))
            continue
        groups[t, f, venue].append(row)
    rows = []
    issues = [list(i) for i in sorted(invalid, key=lambda i: (i[0] is not None, i[0], i[1] or ''))]
    selected = {}
    for (t, f, _), group in sorted(groups.items()):
        latest, reason = _select(group, cutoff)
        if reason:
            issues.append([t, f, reason])
        elif f == 'status' and latest[0]['value'] not in (0, 1):
            issues.append([t, f, 'missing'])
        else:
            row = latest[0]
            rows.append(row)
            selected[t, f] = row['value']
    for f in sorted(wanted - {key[1] for key in groups}):
        issues.append([None, f, 'uncovered' if f in meta['fields'] else 'not_applicable'])
    for (t, f), value in selected.items():
        if f == 'session':
            if value == 'closed':
                issues.append([t, 'close', 'closed'])
            elif 'close' in wanted and (t, 'close', '') not in groups:
                issues.append([t, 'close', 'missing'])
        if f == 'status' and value == 0:
            issues.append([t, 'status', 'suspended_or_vendor_fill'])
    return dict(meta=meta, asset=asset, start=start, end=end, cutoff=cutoff,
                mode='retrospective' if cutoff is None else 'pit', fields=fields,
                rows=rows, issues=issues)


def window(result, count):
    """Split-only log percent returns ending at the last selected session, never total return."""
    if type(count) is not int or count <= 0:
        raise ValueError('positive count required')
    data = {(r['time'], r['field']): r['value'] for r in result['rows']}
    calendar = sorted(t for (t, f), v in data.items() if f == 'session' and v == 'open')
    if len(calendar) <= count:
        raise ValueError('short history')
    times = calendar[-count-1:]
    observations = {'close', 'status', 'open', 'high', 'low', 'volume', 'amount', 'quote_volume'}
    evidence = {t for t, f in data if f in observations}
    for t, f, reason in result['issues']:
        if t is None or t < times[0] or reason in ('not_arrived', 'unknown_availability'):
            continue
        if f == 'session':
            raise ValueError(f'uncertain calendar at {t}')
        if f in observations and reason not in ('closed', 'missing'):
            evidence.add(t)
    for t in sorted(evidence | {t for t, f in data if f == 'session'}):
        if t < times[0]:
            continue
        session = data.get((t, 'session'))
        if session != 'open' and (session != 'closed' or t in evidence):
            raise ValueError(f'uncertain calendar at {t}')
    closes = []
    for t in times:
        if data.get((t, 'status')) != 1 or (t, 'close') not in data:
            raise ValueError('missing or suspended')
        if t != times[0] and (t, 'split') not in data:
            raise ValueError('unknown split')
        closes.append(Close(t, t, 0, float(data[t, 'close']), float(data.get((t, 'split'), 1))))
    return History(times, closes).window(times[-1], count)


def export(output, request):
    args = json.loads(Path(request).read_text(encoding='utf8'))
    if not isinstance(args, dict) or not isinstance(args.get('snapshot'), str):
        raise ValueError('expected snapshot path and slice')
    result = query(load(args.pop('snapshot')), **args)
    save(output, result)
    return result


def holding_returns(snapshot, *, asset, version, grid, cutoff, output=None):
    """Close-to-close decimal wealth returns, no reinvestment. Explicit open-session grid, UTC ms."""
    from fractions import Fraction
    from .actions import known, ratio, select
    if (type(cutoff) is not int or len(grid) < 2 or any(type(t) is not int for t in grid)
            or sorted(set(grid)) != grid or grid[-1] > cutoff):
        raise ValueError('invalid trading grid or cutoff')
    meta = snapshot['meta']
    if meta.get('currency') != 'USD' or meta.get('actions_complete_through', -1) < grid[-1]:
        raise ValueError('missing action coverage or unsupported currency')
    data = query(snapshot, source=meta['source'], version=version, asset=asset, start=grid[0],
                 end=grid[-1]+1, fields=['session','close'], cutoff=cutoff)
    by_key = {(r['time'],r['field']):r for r in data['rows']}
    periods = set(grid)
    if any(t not in periods and f == 'session' and r['value']=='open' for (t,f),r in by_key.items()):
        raise ValueError('omitted trading period')
    events = select([r for r in snapshot['actions'] if r['asset']==asset], cutoff)
    splits, dividends = defaultdict(list), defaultdict(list)
    for r in events.values():
        if not grid[0] < r['effective'] <= grid[-1]:
            continue
        if r['currency'] != meta['currency']:
            raise ValueError('currency mismatch')
        if r['type'] == 'cash':
            if r['record'] < grid[0]:
                continue
            if r['record'] not in periods:
                raise ValueError('missing record close')
            dividends[r['effective']].append(r)
        else:
            splits[r['effective']].append(r)
    timeline = iter(sorted(set(splits) | set(dividends)))
    next_event = next(timeline, None)
    shares, income = Fraction(1), Fraction(0)
    split_at = income_at = meta['actions_available_at']
    if type(split_at) is not int or split_at > cutoff:
        raise ValueError('unknown action coverage')
    held, previous, result = {}, {}, []
    for i,t in enumerate(grid):
        while next_event is not None and next_event <= t:
            for event in dividends[next_event]:
                income_at = max(income_at, known(event))
                if not event['cancelled']:
                    income += held[event['record']] * Fraction(str(event['amount']))
            for event in splits[next_event]:
                split_at = max(split_at, known(event))
                shares *= ratio(event)
            next_event = next(timeline, None)
        held[t] = shares
        close, session = by_key.get((t,'close')), by_key.get((t,'session'))
        valid = close and session and session['value']=='open'
        price = Fraction(str(close['value'])) if valid else None
        at = max(t, *(max(r['available_at'],r.get('disclosed_at',0)) for r in (close,session))) if valid else None
        for basis, quantity, cash, evidence in [('raw',1,0,t), ('split',shares,0,split_at),
                                                 ('total',shares,income,max(income_at,split_at))]:
            wealth = quantity*price + cash if valid else None
            available = max(at,evidence) if valid else None
            if i:
                prior, prev_at = previous[basis]
                eligible = prior is not None and wealth is not None
                result.append(dict(asset=asset, start=grid[i-1], end=t, basis=basis, version=version,
                                   unit='decimal', available_at=max(prev_at,available) if eligible else None,
                                   eligibility=eligible, exclusion_reason=None if eligible else 'missing or disputed close/session',
                                   **{'return': float(wealth/prior-1) if eligible else None}))
            previous[basis] = wealth, available
    report = dict(source=meta['source'], version=version, asset=asset, cutoff=cutoff, time_unit='UTC ms',
                  currency=meta['currency'], reinvestment='none', tax=0, fees=0, rows=result, issues=data['issues'])
    if output is not None:
        save(output,report)
    return report
