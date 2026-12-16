"""Local immutable editions. Ranges are half-open, in event milliseconds."""
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .history import fact, _select
from .partitions import OI, OI_UNITS, check_interest, _table, _verified_bytes, read

HOUR = 3600000
BARS = ('open', 'high', 'low', 'close', 'volume', 'quote_volume')
RATES = ('funding_rate', 'mark_price', 'rate_type')
STOCK = ('open', 'high', 'low', 'close', 'volume', 'amount', 'adj_close', 'status', 'is_st')
STREAMS = {'usdm': {'bars_1h': BARS, 'funding': RATES, 'open_interest': OI}, 'csmar': {'daily': STOCK}}


def _encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()


def _put(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)


def _manifest(root, source, version):
    if not re.fullmatch('[0-9a-f]{64}', version):
        raise ValueError('invalid edition')
    raw = (root / 'editions' / (version + '.json')).read_bytes()
    data = json.loads(raw)
    if sha256(raw).hexdigest() != version or data['source'] != source:
        raise ValueError('wrong edition or source')
    return data


def _rows(root, part):
    digest = part['sha256']
    table = _table(root / 'objects' / (digest + '.parquet'), digest, ['fact'])
    return [json.loads(raw) for raw in table['fact'].to_pylist()]


def published(root, source, version, assets, months, *, _reuse=None):
    root = Path(root)
    data = _manifest(root, source, version)
    if not set(assets) <= set(data['assets']):
        raise ValueError('unknown security')
    facts = []
    for asset in sorted(set(assets)):
        for stream in data.get('snapshot_streams', STREAMS.get(source)):
            for month in sorted(set(months)):
                key = f'{asset}/{stream}/{month}'
                if key in data['parts']:
                    part = data['parts'][key]
                    if _reuse is not None and key == _reuse[0]:
                        cache = _reuse[1]
                        digest = part['sha256']
                        path = root/'objects'/(digest+'.parquet')
                        if path in cache:
                            _verified_bytes(path, digest)
                        else:
                            cache.clear()
                            rows = _rows(root, part)
                            nested = any(isinstance(v, (dict, list)) for row in rows for v in row.values())
                            cache[path] = rows, nested
                        rows, nested = cache[path]
                        facts.extend(deepcopy(rows) if nested else map(dict.copy, rows))
                    else:
                        facts.extend(_rows(root, part))
    return dict(meta=dict(data['meta'], source=source, version=version), facts=facts)


def page(asset, stream, start, end, records, *, complete, received_at, calendar=None):
    """Normalize a recorded USD-M response; incomplete pages resume after the last business key."""
    fields = STREAMS['usdm'][stream]
    bars = stream == 'bars_1h'
    stamp = {'bars_1h':'open_time', 'funding':'funding_time', 'open_interest':'observation_time'}[stream]
    times = [r[stamp] for r in records]
    if (type(complete) is not bool or type(start) is not int or type(end) is not int or start >= end
            or (bars and (start % HOUR or end % HOUR)) or not (complete or times)
            or any(type(t) is not int or not start <= t < end for t in times) or times != sorted(times)):
        raise ValueError('invalid page')
    stop = end if complete else times[-1] + (HOUR if bars else 1)
    if not complete and stop >= end:
        raise ValueError('incomplete page exhausted request')
    rows = []
    for t, item in zip(times, records):
        if item.get('symbol', asset) != asset or (bars and (t % HOUR or item['close_time'] != t + HOUR - 1)):
            raise ValueError('wrong contract or hourly bar')
        event = item['close_time'] if bars else t
        evidence = {k: item[k] for k in ('available_at', 'disclosed_at', 'revision') if k in item}
        rows.extend(fact(asset, event, f, item[f], **evidence) for f in fields)
    batch = dict(asset=asset, stream=stream, start=start, end=stop, facts=rows, received_at=received_at,
                next_request=None if complete else dict(asset=asset, stream=stream, start=stop, end=end))
    if calendar is not None:
        if stream == 'open_interest':
            if not isinstance(calendar,list) or any(type(t) is not int or not start <= t < end for t in calendar) or calendar != sorted(set(calendar)):
                raise ValueError('invalid OI sampling calendar')
            calendar = [t for t in calendar if t < stop]
        batch['calendar'] = calendar
    return batch


def _record(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError('duplicate response field')
    return row


def _kline(row):
    if (not isinstance(row, list) or len(row) != 12
            or any(type(row[i]) is not int for i in (0, 6, 8)) or row[8] < 0
            or any(not isinstance(row[i], str) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', row[i])
                   for i in (1, 2, 3, 4, 5, 7, 9, 10, 11))):
        raise ValueError('invalid USD-M kline')
    opening, high, low, close = map(Decimal, row[1:5])
    if not 0 < low <= min(opening, close) <= max(opening, close) <= high:
        raise ValueError('invalid USD-M OHLC')
    return dict(open_time=row[0], close_time=row[6], open=row[1], high=row[2], low=row[3],
                close=row[4], volume=row[5], quote_volume=row[7])


def _funding(row):
    required = {'symbol', 'fundingTime', 'fundingRate'}
    if (not isinstance(row, dict) or not required <= row.keys()
            or row.keys() - required - {'markPrice','rateType'}
            or type(row['fundingTime']) is not int or not isinstance(row['symbol'], str)
            or row.get('rateType') not in (None, 'Regular', 'Special')):
        raise ValueError('invalid USD-M funding record')
    rate, mark = row['fundingRate'], row.get('markPrice')
    if mark == '':
        mark = None
    if (not isinstance(rate, str) or not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?', rate)
            or mark is not None and (not isinstance(mark, str)
                or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', mark) or Decimal(mark) <= 0)):
        raise ValueError('invalid funding rate or mark')
    return dict(symbol=row['symbol'], funding_time=row['fundingTime'], funding_rate=rate,
                mark_price=mark, rate_type=row.get('rateType'))


def _decode_market(stream, response):
    if not isinstance(response, str):
        raise ValueError('expected JSON response text')
    records = json.loads(response, object_pairs_hook=_record)
    if stream == 'bars_1h' and isinstance(records, list) and records and isinstance(records[0], list):
        return [_kline(row) for row in records], True
    if (stream == 'funding' and isinstance(records, list) and records
            and isinstance(records[0], dict) and 'fundingTime' in records[0]):
        return [_funding(row) for row in records], True
    times = {'bars_1h':{'open_time','close_time'}, 'funding':{'funding_time'},
             'open_interest':{'observation_time'}}[stream]
    allowed = times | set(STREAMS['usdm'][stream]) | {'symbol', 'available_at', 'disclosed_at', 'revision'}
    if not isinstance(records, list) or any(not isinstance(r, dict) or r.keys() - allowed or
            any(isinstance(v, (list, dict)) for v in r.values()) for r in records):
        raise ValueError('expected market fields only')
    return records, False


def recorded_page(asset, stream, start, end, response, *, complete, received_at, calendar=None):
    """Bind the exact UTF-8 text of a recorded JSON market array, never an HTTP envelope."""
    records, native = _decode_market(stream, response)
    check_close = stream == 'bars_1h' and (native or complete is None)
    if stream == 'funding' and complete is None:
        if records and not native:
            raise ValueError('expected public fundingRate response')
        complete = not records or records[-1]['funding_time'] + 1 == end
    if stream == 'funding' and native and records[-1]['funding_time'] > received_at:
        raise ValueError('future settlement')
    if stream == 'bars_1h' and complete is None:
        # A short page does not prove exhaustion of an hourly range.
        complete = not records or records[-1]['open_time'] + HOUR == end
    batch = page(asset, stream, start, end, records, complete=complete, received_at=received_at, calendar=calendar)
    if check_close and records and (type(received_at) is not int or records[-1]['close_time'] >= received_at):
        raise ValueError('bar not closed at receipt')
    return dict(batch, response=response)


def _binding(batch, response):
    cursor = batch['next_request']
    if isinstance(response, bytes):
        from .vision_metrics import FORMAT, metrics_page
        day = datetime.fromtimestamp(batch['start']//1000, timezone.utc).date().isoformat()
        replay = metrics_page(batch['asset'], day, response, acquired_at=batch['received_at'])
        if (batch['stream'] != replay['stream'] or batch['start'] != replay['start']
                or batch['end'] != replay['end'] or cursor is not None
                or ('facts' in batch and batch.get('calendar') != replay['calendar'])):
            raise ValueError('metrics range or calendar mismatch')
        return dict(format=FORMAT, raw_sha256=sha256(response).hexdigest(),
                    facts_sha256=sha256(_encode(replay['facts'])).hexdigest())
    replay = recorded_page(batch['asset'], batch['stream'], batch['start'],
                           cursor['end'] if cursor else batch['end'], response,
                           complete=cursor is None, received_at=batch['received_at'])
    if replay['end'] != batch['end'] or replay['next_request'] != cursor:
        raise ValueError('response range mismatch')
    return dict(raw_sha256=sha256(response.encode()).hexdigest(),
                facts_sha256=sha256(_encode(replay['facts'])).hexdigest())


def _snapshot_binding(response, batches):
    return dict(raw_sha256=sha256(response.encode()).hexdigest(),
                facts_sha256=sha256(_encode([b['facts'] for b in batches])).hexdigest())


def verify_responses(root, source, version, *, replay=None):
    """Check bound pages through the parent chain; legacy pages remain explicitly unbound."""
    root = Path(root)
    editions = []
    while True:
        manifest = _manifest(root, source, version)
        pages = []
        if 'snapshot_streams' in manifest:
            if replay is None:
                raise ValueError('snapshot replay function required')
            binding = manifest['snapshot_binding']
            content = (root / 'objects' / (binding['raw_sha256'] + '.response')).read_bytes()
            if sha256(content).hexdigest() != binding['raw_sha256']:
                raise ValueError('response digest mismatch')
            batches = replay(root, manifest['parent'], content.decode(), manifest['receipts'][0]['received_at'])
            if _snapshot_binding(content.decode(), batches) != binding:
                raise ValueError('snapshot facts mismatch')
        for receipt in manifest['receipts']:
            binding = receipt.get('binding')
            if binding:
                content = (root / 'objects' / (binding['raw_sha256'] + '.response')).read_bytes()
                if sha256(content).hexdigest() != binding['raw_sha256']:
                    raise ValueError('response digest mismatch')
                if _binding(receipt, content if 'format' in binding else content.decode()) != binding:
                    raise ValueError('response facts mismatch')
            if 'snapshot_streams' in manifest:
                pages.append(dict(receipt, binding=manifest['snapshot_binding'], verified=True))
            else:
                pages.append(dict(receipt, verified=bool(binding)))
        editions.append(dict(version=version, pages=pages))
        version = manifest['parent']
        if version is None:
            return editions


def local(root, source, version, asset, month, received_at):
    """Convert a fixed legacy month to update batches without assigning availability."""
    snap = read(root, source, version, [asset], [month])
    zone = timezone(timedelta(hours=8)) if source == 'csmar' else timezone.utc
    first = datetime.fromisoformat(month + '-01').replace(tzinfo=zone)
    last = (first + timedelta(days=32)).replace(day=1)
    return [dict(asset=asset, stream=stream, start=int(first.timestamp()) * 1000,
                 end=int(last.timestamp()) * 1000, received_at=received_at, meta=snap['meta'],
                 facts=[r for r in snap['facts'] if r['field'] in fields])
            for stream, fields in STREAMS[source].items()
            if stream == 'daily' or any(r['field'] in fields for r in snap['facts'])]


def _calendar(batch):
    evidence = batch['calendar']
    if (batch['stream'] != 'bars_1h' or not isinstance(evidence, dict)
            or evidence.get('asset') != batch['asset'] or not isinstance(evidence.get('source'), str)
            or not evidence['source'].strip() or type(evidence.get('revision')) is not int
            or evidence['revision'] <= 0 or type(evidence.get('available_at')) is not int
            or ('disclosed_at' in evidence and type(evidence['disclosed_at']) is not int)
            or any(type(evidence.get(k)) is not int or evidence[k] % HOUR for k in ('start', 'end'))
            or evidence['start'] >= evidence['end']):
        raise ValueError('invalid hourly calendar evidence')
    return dict(calendar_source=evidence['source'], calendar_start=evidence['start'],
                calendar_end=evidence['end'], **{k: evidence[k] for k in
                ('available_at', 'revision', 'disclosed_at') if k in evidence})


def _union(ranges):
    result = []
    for start, end in sorted(ranges):
        if result and start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result


def _write(root, old, incoming, counts):
    import pyarrow as pa
    import pyarrow.parquet as pq
    existing = _rows(root, old) if old else []
    records = {_encode(r) for r in existing}
    revisions = defaultdict(set)
    rates = {}
    for r in existing + sorted(incoming, key=lambda r: r['revision']):
        t, f = r['time'], r['field']
        if f == 'rate_type' and ((r['value'] is not None and not r['value']) or rates.setdefault(t, r['value']) != r['value']):
            raise ValueError('ambiguous settlement type')
        revisions[t, f].add(r['revision'])
    prior = defaultdict(set)
    for r in existing:
        prior[r['time'], r['field']].add(r['revision'])
    for r in sorted(incoming, key=lambda r: r['revision']):
        raw = _encode(r)
        seen = prior[r['time'], r['field']]
        if raw in records:
            counts['duplicate'] += 1
        else:
            counts['corrected' if seen else 'added'] += 1
            records.add(raw)
            seen.add(r['revision'])
    if old and len(records) == len(existing):
        return old
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table({'fact': pa.array(sorted(records), type=pa.binary())}), sink)
    content = sink.getvalue().to_pybytes()
    digest = sha256(content).hexdigest()
    _put(root / 'objects' / (digest + '.parquet'), content)
    sessions = {t for t, field in revisions if field == 'session'}
    closes = {t for t, field in revisions if field == 'close'}
    return dict(sha256=digest, gaps=sorted(sessions - closes),
                last=max((t for t, field in revisions if field != 'session'), default=None))


def update_snapshot(root, source, parent, *, stream, units, response, acquired_at, replay):
    """Publish one local UTF-8 response spanning multiple assets and UTC partitions."""
    if source in STREAMS or not re.fullmatch('[a-z][a-z0-9_]*', source) or not re.fullmatch('[a-z][a-z0-9_]*', stream):
        raise ValueError('expected separate snapshot source and stream')
    batches = replay(Path(root), parent, response, acquired_at)
    return update(root, source, parent, batches, snapshot=(stream, units, response))


def update(root, source, parent, batches, *, snapshot=None):
    """Publish batches against an explicit parent (None for an empty store). Counts are field facts."""
    if not root or not batches or (snapshot is None and source not in STREAMS):
        raise ValueError('expected root, source and batches')
    with _writer(root) as root:
        return _publish(root, source, parent, batches, snapshot)


@contextmanager
def _writer(root):
    root = Path(root)
    for directory in ('editions', 'objects'):
        (root / directory).mkdir(parents=True, exist_ok=True)
    with (root / 'writer.lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield root


def _store_responses(root, batches, pages, snapshot):
    objects = {root / 'objects' / (page['binding']['raw_sha256'] + '.response'): batch['response']
               for batch, page in zip(batches, pages) if 'response' in batch}
    if snapshot:
        objects[root / 'objects' / (sha256(snapshot[2].encode()).hexdigest() + '.response')] = snapshot[2]
    for path, response in objects.items():
        content = response if isinstance(response,bytes) else response.encode()
        if not path.exists():
            _put(path, content)
        elif path.read_bytes() != content:
            raise ValueError('response digest mismatch')


def _publish(root, source, parent, batches, snapshot=None):
    pointer = root / 'current.json'
    current = json.loads(pointer.read_bytes()) if pointer.exists() else None
    request_pages = [dict(b,response={'binary_sha256':sha256(b['response']).hexdigest()})
                     if isinstance(b.get('response'),bytes) else b for b in batches]
    request = sha256(_encode([source, parent, request_pages] + ([snapshot] if snapshot else []))).hexdigest()
    if current and current['request'] == request:
        _store_responses(root, batches, current['receipt']['pages'], snapshot)
        return current['receipt']
    if parent != (current and current['receipt']['version']):
        raise ValueError('stale parent')
    streams = {snapshot[0]: list(snapshot[1])} if snapshot else STREAMS[source]
    fields = [f for stream, group in streams.items() if stream != 'open_interest' for f in group]
    if source == 'usdm':
        fields.append('session')
    data = _manifest(root, source, parent) if parent else dict(source=source, assets=[], parts={},
        coverage={}, gaps={}, receipts=[], meta=dict(fields=fields, zone='Asia/Shanghai' if source == 'csmar' else 'UTC'))
    if snapshot:
        if data.setdefault('snapshot_streams', streams) != streams or data['meta'].setdefault('units', snapshot[1]) != snapshot[1]:
            raise ValueError('changed snapshot schema')
        binding = _snapshot_binding(snapshot[2], batches)
        new_snapshot = data.get('snapshot_binding') != binding
        data['snapshot_binding'] = binding
    expected = defaultdict(set)
    pending = defaultdict(list)
    assets = set(data['assets'])
    before = _encode(data['coverage'])
    for batch in batches:
        asset, stream = batch['asset'], batch['stream']
        start, end = batch['start'], batch['end']
        if not re.fullmatch(r'[A-Z0-9._-]+', asset) or type(start) is not int or type(end) is not int or start >= end:
            raise ValueError('invalid asset or range')
        if type(batch['received_at']) is not int:
            raise ValueError('invalid receipt time')
        if source == 'csmar' and ('meta' not in batch or '.' not in asset):
            raise ValueError('expected qualified local CSMAR snapshot')
        if 'meta' in batch:
            meta = batch['meta']
            if meta['source'] != source:
                raise ValueError('wrong source')
            for name, value in meta.items():
                if name == 'contracts':
                    contracts = data['meta'].setdefault(name, {})
                    if asset in value and contracts.setdefault(asset, value[asset]) != value[asset]:
                        raise ValueError('changed contract')
                elif name not in ('source', 'version', 'fields') and data['meta'].setdefault(name, value) != value:
                    raise ValueError('changed source semantics')
        assets.add(asset)
        prefix = f'{asset}/{stream}'
        allowed = streams[stream]
        bars = stream == 'bars_1h'
        if bars and (start % HOUR or end % HOUR):
            raise ValueError('unaligned hour range')
        cursor = batch.get('next_request')
        if cursor is not None and (not isinstance(cursor, dict) or cursor.get('asset') != asset
                or cursor.get('stream') != stream or type(cursor.get('start')) is not int
                or cursor['start'] != end or type(cursor.get('end')) is not int or cursor['end'] <= end
                or (bars and cursor['end'] % HOUR)):
            raise ValueError('invalid continuation')
        interest = stream == 'open_interest'
        if interest:
            data['meta'].setdefault('units', {}).update(OI_UNITS)
            for field in OI:
                if field not in data['meta']['fields']:
                    data['meta']['fields'].append(field)
        calendar = _calendar(batch) if not interest and 'calendar' in batch else None
        coverage = data['coverage']
        coverage[prefix] = _union(coverage.get(prefix, []) + [[start, end]])
        zone = timezone(timedelta(hours=8)) if source == 'csmar' else timezone.utc
        def key(t):
            return prefix + '/' + datetime.fromtimestamp(t // 1000, zone).strftime('%Y-%m')
        if interest and 'calendar' in batch:
            slots = batch['calendar']
            if not isinstance(slots, list) or any(type(t) is not int or not start <= t < end for t in slots) or slots != sorted(set(slots)):
                raise ValueError('expected increasing sample times within OI page')
            for t in slots:
                expected[key(t)].add(t)
        if bars:
            for opening in range(start, end, HOUR):
                t = opening + HOUR - 1
                part = key(t)
                evidence = calendar if calendar and calendar['calendar_start'] <= opening < calendar['calendar_end'] else {}
                pending[part].append(fact(asset, t, 'session', 'open', partition=part, **evidence))
        events = defaultdict(set)
        for row in batch['facts']:
            t, field = row['time'], row['field']
            if (row['asset'] != asset or field not in allowed or type(t) is not int or not start <= t < end
                    or (bars and (t + 1) % HOUR) or _select([row], None)[1] not in (None, 'missing')):
                raise ValueError('invalid market fact')
            if interest:
                check_interest(row['value'], t, row.get('available_at'))
            events[t, row['revision']].add(field)
            pending[key(t)].append(dict(row, partition=key(t)))
        if interest and any(fields != set(OI) for fields in events.values()):
            raise ValueError('incomplete OI observation')
        if stream == 'funding' and any(fields != set(RATES) for fields in events.values()):
            raise ValueError('incomplete settlement')
    pages = [{k: b[k] for k in ('asset', 'stream', 'start', 'end', 'received_at', 'next_request') if k in b} for b in batches]
    new_bindings = set()
    known = set(data.get('response_ids', []))
    for batch, receipt_page in zip(batches, pages):
        if 'response' not in batch:
            continue
        if source != 'usdm':
            raise ValueError('recorded responses require usdm')
        response = batch['response']
        binding = _binding(batch, response)
        if sha256(_encode(batch['facts'])).hexdigest() != binding['facts_sha256']:
            raise ValueError('response facts mismatch')
        receipt_page['binding'] = binding
        identity = sha256(_encode({k:v for k,v in receipt_page.items() if k != 'received_at'})).hexdigest()
        if identity not in known:
            new_bindings.add(identity)
            known.add(identity)
    if new_bindings:
        data['response_ids'] = sorted(known)
    data['assets'] = sorted(assets)
    counts = dict(added=0, corrected=0, duplicate=0)
    changed = []
    reads = 0
    for key, incoming in sorted(pending.items()):
        old = data['parts'].get(key)
        reads += int(old is not None)
        part = _write(root, old, incoming, counts)
        if part != old:
            changed.append(key)
            data['parts'][key] = part
            if '/bars_1h/' in key:
                data['gaps'][key] = part['gaps']
    calendar_changed = False
    for part in expected.keys() | {k for k in changed if k in data.get('oi_calendar', {})}:
        schedules = data.setdefault('oi_calendar', {})
        slots = sorted(expected[part].union(schedules.get(part, [])))
        calendar_changed |= slots != schedules.get(part)
        schedules[part] = slots
        facts = _rows(root, data['parts'][part]) if part in data['parts'] else []
        reads += int(part in data['parts'])
        data['gaps'][part] = sorted(set(slots).difference(r['time'] for r in facts if r['field'] == 'open_interest'))
    _store_responses(root, batches, pages, snapshot)
    version = parent
    if changed or calendar_changed or new_bindings or (snapshot and new_snapshot) or before != _encode(data['coverage']):
        for name, inherited in data['parts'].items():
            if name not in pending:
                path = root / 'objects' / (inherited['sha256'] + '.parquet')
                if not path.is_file():
                    raise FileNotFoundError(path)
        data['parent'] = parent
        data['receipts'] = pages
        raw = _encode(data)
        version = sha256(raw).hexdigest()
        _put(root / 'editions' / (version + '.json'), raw)
    receipt = dict(source=source, version=version, coverage=data['coverage'], gaps=data['gaps'],
                   changed=changed, counts=counts, reads=reads, writes=len(changed), pages=pages)
    _put(pointer, _encode(dict(request=request, receipt=receipt)))
    return receipt
