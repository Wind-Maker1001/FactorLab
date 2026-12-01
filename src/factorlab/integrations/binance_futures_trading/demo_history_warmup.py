"""Durable state-only historical batches over the account's shared bar store."""
from datetime import timedelta
import json

from factorlab.strategies.protocol import V2
from factorlab.trading.storage import decode
from factorlab.trading.realtime import identity


class DemoHistoryWarmup:
    def __init__(self, host):
        self.host = host
        self.store = host.owner.execution.store
        self.funding_ready = set()
        self.store.db.execute('CREATE TABLE IF NOT EXISTS demo_history_warmup ('
            'instance_id TEXT NOT NULL, package_id TEXT NOT NULL, '
            'start_at TEXT NOT NULL, end_at TEXT NOT NULL, cursor_at TEXT NOT NULL, '
            'PRIMARY KEY(instance_id,package_id))')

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
                cursor = max(cursor, end - count * width)
                with self.store.transaction():
                    self.store.db.execute('UPDATE demo_history_warmup SET end_at=?,cursor_at=? '
                        'WHERE instance_id=? AND package_id=?', (end.isoformat(), cursor.isoformat(), *key))
        batch_end = min(end, cursor + spec.data.get('warmup_batch_bars', 24) * width)
        event_id = 'warmup:' + identity((runtime.package_id, cursor, batch_end))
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
                observations = [dict(observed_at=bar.get('available_at') or bar['closed_at'],
                    effective_at=bar['closed_at'], source=SOURCE, payload=bar) for bar in bars]
                history = {'closed_bar': observations}
                for kind in set(spec.data['data_types']) - {'closed_bar'}:
                    entries = host.context.history(symbol, kind, at=now, history_limit=count + 1)
                    entries = [value for _, value in entries
                               if cursor < value['effective_at'] <= batch_end]
                    if entries:
                        history[kind] = entries
                symbols[symbol] = dict(watermark=batch_end.isoformat(), history=history,
                    observations={kind: values[-1] for kind, values in history.items()})
            event = dict(protocol=V2, binding=runtime.store.binding(), event_id=event_id,
                event_time=now, data_type='closed_bar', historical=True, symbols=symbols,
                account=host.session.status(), allocation=host._allocation(runtime.store.binding(), spec))
            if spec.data.get('references'):
                from factorlab.trading.strategy import ClosedBar
                event['references'] = host._references(spec.data['references'], ClosedBar(**bars[-1]), at=now)
        if host.deliver(instance_id, event) is None:
            return
        with self.store.transaction():
            self.store.db.execute('UPDATE demo_history_warmup SET cursor_at=? '
                'WHERE instance_id=? AND package_id=?', (batch_end.isoformat(), *key))
        host.instance_status[instance_id] = dict(state='WARMING_UP' if batch_end < end else 'RUNNING',
            history_through=batch_end.isoformat())
