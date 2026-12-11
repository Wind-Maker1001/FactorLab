"""Durable state-only historical batches over the account's shared bar store."""
from datetime import timedelta
import json
from time import monotonic

from factorlab.strategies.protocol import V2
from factorlab.trading.storage import decode, dumps
from factorlab.trading.realtime import identity


class DemoHistoryWarmup:
    def __init__(self, host):
        self.host = host
        self.store = host.owner.execution.store
        self.funding_ready = set()
        self.funding_starts = {}
        self.funding_ends = {}
        self.funding_coverage_kinds = {}
        self.store.db.execute('CREATE TABLE IF NOT EXISTS demo_history_warmup ('
            'instance_id TEXT NOT NULL, package_id TEXT NOT NULL, '
            'start_at TEXT NOT NULL, end_at TEXT NOT NULL, cursor_at TEXT NOT NULL, '
            'PRIMARY KEY(instance_id,package_id))')
        self.store.db.execute('CREATE TABLE IF NOT EXISTS demo_history_warmup_batches ('
            'instance_id TEXT NOT NULL, package_id TEXT NOT NULL, event_id TEXT NOT NULL, '
            'payload TEXT NOT NULL, max_rowid INTEGER NOT NULL, '
            'stream_index INTEGER NOT NULL, after_rowid INTEGER NOT NULL, '
            'PRIMARY KEY(instance_id,package_id))')

    def preserve_compatible_progress(self, instance_id, previous, replacement):
        """Copy a qualified package's cursor and pending batch without rewriting old receipts."""
        with self.store.transaction():
            if self.store.db.execute('SELECT 1 FROM demo_history_warmup '
                    'WHERE instance_id=? AND package_id=?', (instance_id, replacement)).fetchone() is not None:
                return
            self.store.db.execute('INSERT INTO demo_history_warmup '
                'SELECT instance_id,?,start_at,end_at,cursor_at FROM demo_history_warmup '
                'WHERE instance_id=? AND package_id=?', (replacement, instance_id, previous))
            self.store.db.execute('INSERT INTO demo_history_warmup_batches '
                'SELECT instance_id,?,event_id,payload,max_rowid,stream_index,after_rowid '
                'FROM demo_history_warmup_batches WHERE instance_id=? AND package_id=?',
                (replacement, instance_id, previous))

    def resume_existing(self, instance_id, package_id, event_id, input_identity):
        """Commit one existing supplemental input and its producer cursor, without acquisition."""
        from datetime import datetime
        from factorlab.strategies.identity import content_identity
        from .protocol import SafetyBlocked

        runtime, _ = self.host.owner.instances[instance_id]
        if runtime.package_id != package_id:
            raise SafetyBlocked('requested warmup package is not active')
        if any(receipt['event_id'] != event_id or not receipt['event'].get('historical')
                for receipt in runtime.store.outstanding(package_id)):
            raise SafetyBlocked('other outstanding decisions require separate recovery')
        key = instance_id, package_id
        frozen = self.store.db.execute('SELECT payload FROM demo_instance_inputs '
            'WHERE instance_id=? AND package_id=? AND event_id=?', (*key, event_id)).fetchone()
        batch = self.store.db.execute('SELECT payload,stream_index,after_rowid '
            'FROM demo_history_warmup_batches WHERE instance_id=? AND package_id=?', key).fetchone()
        progress = self.store.db.execute('SELECT cursor_at,end_at FROM demo_history_warmup '
            'WHERE instance_id=? AND package_id=?', key).fetchone()
        if frozen is None or batch is None or progress is None:
            raise SafetyBlocked('existing frozen input and warmup batch required')
        chunk, event = decode(json.loads(frozen[0])), decode(json.loads(batch[0]))
        if (not chunk.get('historical') or chunk['event_id'] != event_id
                or content_identity(chunk) != input_identity
                or not event_id.startswith(event['event_id'] + ':supplemental:')):
            raise SafetyBlocked('existing supplemental input identity mismatch')
        streams = [(symbol, kind) for symbol in runtime.strategy.spec.symbols
            for kind in sorted(set(runtime.strategy.spec.data['data_types']) - {'closed_bar'})]
        if batch[1] >= len(streams):
            raise SafetyBlocked('supplemental stream is already complete')
        symbol, kind = streams[batch[1]]
        acknowledged = event['event_id'] + ':supplemental:' + identity((symbol, kind, batch[2]))
        if acknowledged == event_id:
            if runtime.store.decision(package_id, event_id, input_identity) is None:
                raise SafetyBlocked('warmup cursor has no corresponding decision')
            return self.host.deliver(instance_id, chunk)
        cursor, end = map(datetime.fromisoformat, progress)
        batch_end = min(end, cursor + timedelta(seconds=runtime.strategy.spec.schedule['interval_seconds'])
            * runtime.strategy.spec.data.get('warmup_batch_bars', 24))
        return self._supplemental(instance_id, runtime, event, cursor, batch_end,
            float('inf'), existing=(event_id, input_identity))

    def _supplemental(self, instance_id, runtime, event, cursor, batch_end, deadline, *, existing=None):
        spec = runtime.strategy.spec
        kinds = sorted(set(spec.data['data_types']) - {'closed_bar'})
        if not kinds:
            return True
        key = instance_id, runtime.package_id
        row = self.store.db.execute('SELECT max_rowid,stream_index,after_rowid '
            'FROM demo_history_warmup_batches WHERE instance_id=? AND package_id=?', key).fetchone()
        if row is None:
            maximum = self.store.db.execute(
                'SELECT coalesce(max(rowid),0) FROM demo_strategy_observations').fetchone()[0]
            with self.store.transaction():
                self.store.db.execute('INSERT INTO demo_history_warmup_batches VALUES(?,?,?,?,?,?,?)',
                    (*key, event['event_id'], dumps(event), maximum, 0, 0))
            row = maximum, 0, 0
        maximum, stream_index, after = row
        streams = [(symbol, kind) for symbol in spec.symbols for kind in kinds]
        limit = max(spec.data['history_limit'], spec.data.get('warmup_batch_bars', 24))
        while stream_index < len(streams):
            if monotonic() >= deadline:
                return False
            symbol, kind = streams[stream_index]
            rows = self.store.db.execute('SELECT rowid,payload FROM demo_strategy_observations '
                'WHERE symbol=? AND kind=? AND rowid>? AND rowid<=? AND observed_at<=? ORDER BY rowid',
                (symbol, kind, after, maximum, event['event_time'].isoformat()))
            entries = []
            for position, raw in rows:
                observation = decode(json.loads(raw))
                if cursor < observation['effective_at'] <= batch_end:
                    entries.append(observation)
                    after = position
                    if len(entries) == limit:
                        break
            if entries:
                chunk_id = event['event_id'] + ':supplemental:' + identity((symbol, kind, after))
                frozen = self.store.db.execute('SELECT payload FROM demo_instance_inputs '
                    'WHERE instance_id=? AND package_id=? AND event_id=?', (*key, chunk_id)).fetchone()
                if existing is not None:
                    from factorlab.strategies.identity import content_identity
                    from .protocol import SafetyBlocked
                    if (chunk_id != existing[0] or frozen is None
                            or content_identity(decode(json.loads(frozen[0]))) != existing[1]):
                        raise SafetyBlocked('next supplemental input differs from requested frozen input')
                chunk = decode(json.loads(frozen[0])) if frozen is not None else dict(event,
                    event_id=chunk_id, data_type=kind,
                    symbols={symbol: dict(watermark=chunk_id, history={kind: entries},
                                          observations={kind: entries[-1]})})
                receipt = self.host.deliver(instance_id, chunk)
                if receipt is None:
                    return False
                with self.store.transaction():
                    self.store.db.execute('UPDATE demo_history_warmup_batches SET after_rowid=? '
                        'WHERE instance_id=? AND package_id=?', (after, *key))
                self.host.instance_status[instance_id] = dict(state='WARMING_UP',
                    history_through=cursor.isoformat())
                if existing is not None:
                    return receipt
                continue
            if existing is not None:
                from .protocol import SafetyBlocked
                raise SafetyBlocked('requested input is not next in the persisted supplemental stream')
            stream_index += 1
            after = 0
            with self.store.transaction():
                self.store.db.execute('UPDATE demo_history_warmup_batches '
                    'SET stream_index=?,after_rowid=0 WHERE instance_id=? AND package_id=?',
                    (stream_index, *key))
        return True

    def ready(self, instance_id, runtime):
        if not runtime.strategy.spec.data.get('warmup_bars', 0):
            return True
        row = self.store.db.execute('SELECT cursor_at,end_at FROM demo_history_warmup '
            'WHERE instance_id=? AND package_id=?', (instance_id, runtime.package_id)).fetchone()
        if row is None or row[0] != row[1]:
            return False
        from datetime import datetime
        seconds = runtime.strategy.spec.schedule['interval_seconds']
        now = self.host.session._now()
        boundary = now - timedelta(seconds=now.timestamp() % seconds)
        return datetime.fromisoformat(row[1]) >= boundary - timedelta(seconds=seconds)

    def acknowledge_live(self, instance_id, runtime, closed_at):
        if not runtime.strategy.spec.data.get('warmup_bars', 0):
            return
        with self.store.transaction():
            self.store.db.execute('UPDATE demo_history_warmup SET cursor_at=?,end_at=? '
                'WHERE instance_id=? AND package_id=? AND cursor_at=end_at AND end_at<?',
                (closed_at.isoformat(), closed_at.isoformat(), instance_id, runtime.package_id,
                 closed_at.isoformat()))

    def step(self, instance_id, runtime):
        from .demo_market_feed import SOURCE
        host, spec = self.host, runtime.strategy.spec
        count = spec.data.get('warmup_bars', 0)
        if not count or self.ready(instance_id, runtime):
            return
        funding_kinds = {'funding_settlement', 'funding_forecast'}
        required_funding = set(spec.symbols) if funding_kinds.intersection(spec.data['data_types']) else set()
        required_funding.update(symbol for symbol, streams in spec.data.get('references', {}).items()
                                if funding_kinds.intersection(streams))
        if not required_funding.issubset(self.funding_ready):
            host.instance_status[instance_id] = dict(state='WAITING_DATA', reason='WARMUP_FUNDING_PENDING')
            return
        seconds = spec.schedule['interval_seconds']
        width = timedelta(seconds=seconds)
        now = host.session._now()
        key = instance_id, runtime.package_id
        row = self.store.db.execute('SELECT start_at,end_at,cursor_at FROM demo_history_warmup '
            'WHERE instance_id=? AND package_id=?', key).fetchone()
        if row is None:
            end = now - timedelta(seconds=now.timestamp() % seconds)
            start = end - count * width
            with self.store.transaction():
                self.store.db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?,?)',
                    (*key, start.isoformat(), end.isoformat(), start.isoformat()))
            cursor = start
        else:
            from datetime import datetime
            start, end, cursor = map(datetime.fromisoformat, row)
            boundary = now - timedelta(seconds=now.timestamp() % seconds)
            if cursor == end and end < boundary - width:
                end = boundary - width
                with self.store.transaction():
                    self.store.db.execute('UPDATE demo_history_warmup SET end_at=?,cursor_at=? '
                        'WHERE instance_id=? AND package_id=?', (end.isoformat(), cursor.isoformat(), *key))
        batch_end = min(end, cursor + spec.data.get('warmup_batch_bars', 24) * width)
        event_id = 'warmup:' + identity((runtime.package_id, cursor, batch_end))
        frozen = self.store.db.execute('SELECT payload FROM demo_history_warmup_batches '
            'WHERE instance_id=? AND package_id=?', key).fetchone()
        if frozen is None:
            frozen = self.store.db.execute('SELECT payload FROM demo_instance_inputs '
                'WHERE instance_id=? AND package_id=? AND event_id=?', (*key, event_id)).fetchone()
        if frozen is not None:
            event = decode(json.loads(frozen[0]))
        else:
            symbols = {}
            for symbol in spec.symbols:
                rows = self.store.db.execute('SELECT payload FROM demo_instance_bars '
                    'WHERE symbol=? AND interval_seconds=? AND closed_at>? AND closed_at<=? '
                    'ORDER BY closed_at',
                    (symbol, seconds, cursor.isoformat(), batch_end.isoformat())).fetchall()
                bars = [decode(json.loads(raw)) for raw, in rows]
                if (len(bars) != (batch_end - cursor) // width
                        or any(bar['opened_at'] != cursor + i * width for i, bar in enumerate(bars))):
                    host.instance_status[instance_id] = dict(state='WAITING_DATA', reason='WARMUP_HISTORY_GAP')
                    return
                fields = sorted(spec.data.get('required_bar_fields', ()))
                nullable = spec.data.get('historical_nullable_bar_fields', ())
                if any(bar.get(field) is None and (field not in nullable
                       or not host.historical_bar_field_unavailable(bar, fields, field))
                       for bar in bars for field in fields):
                    host.instance_status[instance_id] = dict(state='WAITING_DATA', reason='WARMUP_BAR_FIELDS_PENDING')
                    return
                observations = [dict(observed_at=bar.get('available_at') or bar['closed_at'],
                    effective_at=bar['closed_at'], source=SOURCE, payload=bar) for bar in bars]
                history = {'closed_bar': observations}
                symbols[symbol] = dict(watermark=batch_end.isoformat(), history=history,
                    observations={kind: values[-1] for kind, values in history.items()})
            event = dict(protocol=V2, binding=runtime.store.binding(), event_id=event_id,
                event_time=now, data_type='closed_bar', historical=True, symbols=symbols,
                account=host.session.status(), allocation=host._allocation(runtime.store.binding(), spec))
            if spec.data.get('references'):
                from factorlab.trading.strategy import ClosedBar
                from factorlab.strategies.events import StrategyInputUnavailable
                try:
                    event['references'] = host._references(
                        spec.data['references'], ClosedBar(**bars[-1]), at=now, historical=True)
                except StrategyInputUnavailable as error:
                    host.instance_status[instance_id] = dict(state='WAITING_DATA', reason=str(error))
                    return
        deadline = monotonic() + 5
        if not self._supplemental(instance_id, runtime, event, cursor, batch_end, deadline):
            return
        if monotonic() >= deadline:
            return
        if host.deliver(instance_id, event) is None:
            return
        with self.store.transaction():
            self.store.db.execute('UPDATE demo_history_warmup SET cursor_at=? '
                'WHERE instance_id=? AND package_id=?', (batch_end.isoformat(), *key))
            self.store.db.execute('DELETE FROM demo_history_warmup_batches '
                'WHERE instance_id=? AND package_id=?', key)
        host.instance_status[instance_id] = dict(state='WARMING_UP' if batch_end < end else 'RUNNING',
            history_through=batch_end.isoformat())
