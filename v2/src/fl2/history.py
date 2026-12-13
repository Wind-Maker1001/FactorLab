"""Source-local facts. All instants are integer UTC milliseconds; ranges are half open."""
from collections import defaultdict
from itertools import chain
import json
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
    if cutoff is not None:
        known = [r for r in rows if r['available_at'] is not None]
        rows = [r for r in known if r['available_at'] <= cutoff and
                r.get('disclosed_at', cutoff) <= cutoff < r.get('known_until', cutoff + 1)]
        if not rows:
            return None, 'not_arrived' if known else 'unknown_availability'
    revision = max(r['revision'] for r in rows)
    latest = [r for r in rows if r['revision'] == revision]
    row = latest[0]
    if any(other != row for other in latest[1:]):
        return None, 'conflict'
    return row, None


def resolve(snapshot, venue, code, time, cutoff=None):
    groups = defaultdict(list)
    for r in snapshot['facts']:
        if (r['field'] == 'alias' and r['venue'] == venue and r['value'] == code
                and r['time'] <= time < r['until']):
            groups[r['asset'], r['time']].append(r)
    matches = []
    reason = 'uncovered'
    for group in groups.values():
        row, error = _select(group, cutoff)
        if error == 'conflict':
            raise ValueError(error)
        if row:
            matches.append(row['asset'])
        else:
            reason = error
    if len(matches) != 1:
        raise ValueError('ambiguous' if matches else reason)
    return matches[0]


def query(snapshot, *, source, version, asset, start, end, fields, cutoff=None):
    meta = snapshot['meta']
    if (source, version) != (meta['source'], meta['version']):
        raise ValueError('wrong edition')
    if not all(isinstance(s, str) and s for s in (asset, source, version)) or not (
            isinstance(fields, list) and fields and all(isinstance(f, str) and f for f in fields)
            and type(start) is type(end) is int and start < end
            and (cutoff is None or type(cutoff) is int)):
        raise ValueError('invalid slice')
    wanted = set(fields)
    groups = defaultdict(list)
    for row in snapshot['facts']:
        t, f = row['time'], row['field']
        if row['asset'] != asset or f not in wanted or not start <= t < end:
            continue
        if cutoff is not None and ((t > cutoff and f != 'terms') or
                                   (f in ('funding_rate', 'mark_price', 'rate_type') and t == cutoff)):
            continue
        groups[t, f].append(row)
    rows, issues = [], []
    selected = {}
    for (t, f), group in sorted(groups.items()):
        row, reason = _select(group, cutoff)
        if reason:
            issues.append([t, f, reason])
        elif row['value'] is None or (f == 'status' and row['value'] not in (0, 1)):
            issues.append([t, f, 'missing'])
        else:
            rows.append(row)
            selected[t, f] = row['value']
    for f in sorted(wanted - {key[1] for key in groups}):
        issues.append([None, f, 'uncovered' if f in meta['fields'] else 'not_applicable'])
    for (t, f), value in selected.items():
        if f == 'session':
            if value == 'closed':
                issues.append([t, 'close', 'closed'])
            elif 'close' in wanted and (t, 'close') not in groups:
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
    if any(f == 'session' and (t is None or t >= times[0]) for t, f, _ in result['issues']):
        raise ValueError('uncertain calendar')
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
