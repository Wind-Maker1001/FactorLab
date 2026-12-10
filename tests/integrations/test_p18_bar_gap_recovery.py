from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from factorlab.integrations.binance_futures_trading.demo_bar_acquisition import BarAcquisition
from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
from factorlab.trading.storage import PaperStore, dumps
from factorlab.trading.strategy import ClosedBar


START = datetime(2026, 12, 1, tzinfo=timezone.utc)
WIDTH = timedelta(hours=1)


def bar(symbol, index):
    return ClosedBar(symbol, START + index * WIDTH, START + (index + 1) * WIDTH,
                     *[Decimal(1)] * 5, 3600, SOURCE)


class Source:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def bars(self, symbol, interval, *, after, history_limit):
        self.calls.append((symbol, interval, after, history_limit))
        if symbol == 'A':
            return self.result
        return [bar('B', 0), bar('B', 1)]


def host_for(store, clock, source):
    host = object.__new__(DemoInstanceHost)
    instances = {}
    for symbol in ['A', 'B']:
        spec = SimpleNamespace(symbols=[symbol],
            data=dict(data_types=['closed_bar'], history_limit=1, warmup_bars=2,
                      warmup_batch_bars=2),
            schedule=dict(kind='interval', interval_seconds=3600))
        instances[symbol] = (SimpleNamespace(package_id='package-' + symbol,
            strategy=SimpleNamespace(spec=spec, binding={}),
            store=SimpleNamespace(binding=lambda: {})), None)
    host.owner = SimpleNamespace(execution=SimpleNamespace(store=store),
                                 instances=instances, market_sources=source)
    host.session = SimpleNamespace(_now=lambda: clock[0], status=lambda: {})
    host.control = SimpleNamespace(desired=lambda: 'RUNNING')
    host.runtime = SimpleNamespace(continuous_authorization=lambda: None, _get=lambda key: None)
    host.instance_status = {}
    host._completed_bar_field_scans = {}
    host._allocation = lambda binding, spec: {}
    host.warmup = DemoHistoryWarmup(host)
    host.delivered = []

    def deliver(instance_id, event):
        host.delivered.append((instance_id, event))
        with store.transaction():
            store.db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',
                (instance_id, instances[instance_id][0].package_id, event['event_id'], dumps(event)))
        return {'acknowledged': True}

    host.deliver = deliver
    return host


def initialize(store):
    store.db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
    store.db.execute('CREATE TABLE demo_instance_bar_revisions('
                     'symbol,interval_seconds,closed_at,identity,payload)')
    store.db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
    with store.transaction():
        store.db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',
                         ('old', 'old-package', 'frozen-event', dumps({'original': 'unchanged'})))


def progress(store):
    return store.db.execute('SELECT start_at,end_at,cursor_at FROM demo_history_warmup '
                            "WHERE instance_id='A' AND package_id='package-A'").fetchone()


def test_collector_empty_gap_backoff_restart_and_original_warmup_recovery(tmp_path):
    path = tmp_path / 'collector.sqlite3'
    clock = [START + 2 * WIDTH + timedelta(seconds=5)]
    source = Source([])
    with closing(PaperStore(path)) as store:
        initialize(store)
        host = host_for(store, clock, source)
        host.freeze_bar(bar('A', 1))
        original_bar = store.db.execute("SELECT payload FROM demo_instance_bars WHERE symbol='A'").fetchone()
        frozen = store.db.execute('SELECT * FROM demo_instance_inputs').fetchall()
        host.collect_bars(historical=True)
        request = ('A', '1h', round(START.timestamp() * 1000), 1)
        assert source.calls[0] == request
        state = BarAcquisition(store).status('A', 3600)
        assert state == dict(after_ms=request[2], request_limit=1, attempts=1,
            next_attempt_at=(clock[0] + timedelta(seconds=60)).isoformat(), last_outcome='EMPTY')
        assert host.instance_status['A'] == dict(state='BLOCKED',
            reason='WARMUP_HISTORY_ACQUISITION_RETRY', symbol='A', acquisition=state)
        original_progress = progress(store)
        assert original_progress == (START.isoformat(), (START + 2 * WIDTH).isoformat(), START.isoformat())
        assert host.instance_status['B']['state'] == 'RUNNING'
        assert [instance for instance, _ in host.delivered] == ['B']
        frozen_after_b = store.db.execute('SELECT * FROM demo_instance_inputs').fetchall()
        assert frozen_after_b[:1] == frozen
        host.collect_bars(historical=True)
        assert [call for call in source.calls if call[0] == 'A'] == [request]
        assert len([call for call in source.calls if call[0] == 'B']) == 2
        assert progress(store) == original_progress

    with closing(PaperStore(path)) as store:
        host = host_for(store, clock, source)
        assert BarAcquisition(store).status('A', 3600) == state
        host.collect_bars(historical=True)
        assert [call for call in source.calls if call[0] == 'A'] == [request]
        assert progress(store) == original_progress
        clock[0] += timedelta(seconds=60)
        source.result = [bar('A', 0)]
        host.collect_bars(historical=True)
        assert [call for call in source.calls if call[0] == 'A'] == [request, request]
        assert BarAcquisition(store).status('A', 3600) is None
        assert progress(store) == (*original_progress[:2], original_progress[1])
        assert host.warmup.ready('A', host.owner.instances['A'][0])
        assert host.instance_status['A']['state'] == 'RUNNING'
        assert len(host.delivered) == 1
        instance, event = host.delivered[0]
        assert instance == 'A'
        assert event['historical'] is True
        assert [entry['payload']['closed_at'] for entry in
                event['symbols']['A']['history']['closed_bar']] == [START + WIDTH, START + 2 * WIDTH]
        assert store.db.execute('SELECT * FROM demo_instance_inputs').fetchall()[:-1] == frozen_after_b
        assert store.db.execute("SELECT payload FROM demo_instance_bars WHERE symbol='A' AND closed_at=?",
                                ((START + 2 * WIDTH).isoformat(),)).fetchone() == original_bar
        assert store.db.execute('SELECT count(*) FROM demo_instance_bar_revisions').fetchone()[0] == 0


def test_collector_pending_none_does_not_complete_acquisition_or_block_other_symbol(tmp_path):
    clock = [START + 2 * WIDTH + timedelta(seconds=5)]
    source = Source(None)
    with closing(PaperStore(tmp_path / 'pending.sqlite3')) as store:
        initialize(store)
        host = host_for(store, clock, source)
        host.collect_bars(historical=True)
        assert BarAcquisition(store).status('A', 3600) is None
        assert host.instance_status['A'] == dict(state='WAITING_DATA', reason='WARMUP_HISTORY_GAP')
        assert host.instance_status['B']['state'] == 'RUNNING'
        assert progress(store)[2] == START.isoformat()
        host.collect_bars(historical=True)
        assert len([call for call in source.calls if call[0] == 'A']) == 2
        assert BarAcquisition(store).status('A', 3600) is None
        assert [instance for instance, _ in host.delivered] == ['B']


def test_acquisition_exact_request_replacement_and_capped_backoff(tmp_path):
    now = START
    with closing(PaperStore(tmp_path / 'backoff.sqlite3')) as store:
        acquisition = BarAcquisition(store)
        for attempt, delay in enumerate([60, 120, 240, 480, 900, 900], 1):
            acquisition.complete('A', 3600, 123, 2, now, 'EMPTY')
            state = acquisition.status('A', 3600)
            assert state['attempts'] == attempt
            assert state['next_attempt_at'] == (now + timedelta(seconds=delay)).isoformat()
            assert not acquisition.ready('A', 3600, 123, 2, now)
            now += timedelta(seconds=delay)
            assert acquisition.ready('A', 3600, 123, 2, now)
        assert acquisition.ready('A', 3600, 456, 2, now)
        assert acquisition.ready('A', 3600, 123, 3, now)
        acquisition.complete('A', 3600, 456, 3, now, 'EMPTY')
        assert acquisition.status('A', 3600) == dict(after_ms=456, request_limit=3, attempts=1,
            next_attempt_at=(now + timedelta(seconds=60)).isoformat(), last_outcome='EMPTY')
        assert store.db.execute('SELECT count(*) FROM demo_instance_bar_acquisition').fetchone()[0] == 1
