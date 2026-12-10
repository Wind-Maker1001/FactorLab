from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import pytest

from factorlab.integrations.alpaca.cloud_runtime import (
    ObservationHTTP, RuntimeStore, Supervisor, atomic_json, health, weekly_window,
)
from factorlab.integrations.alpaca.http import AlpacaConfig
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar


def test_health_entrypoint_does_not_load_market_numerics(tmp_path):
    atomic_json(tmp_path / 'health.json', dict(
        heartbeat=datetime.now(timezone.utc).isoformat(), healthy=True, trade_stream='CONNECTED'))
    source = str(Path(__file__).resolve().parents[2] / 'src')
    subprocess.run([sys.executable, '-I', '-c',
        'import sys; sys.path.insert(0, sys.argv[1]); '
        'from factorlab.integrations.alpaca.cloud_runtime import health; '
        'from pathlib import Path; health(Path(sys.argv[2])); '
        'assert not set(("numpy", "pandas", "pyarrow", "scipy")) & sys.modules.keys()',
        source, str(tmp_path)], check=True)


def test_sqlite_refusal_preserves_code_and_frames_without_sql_payload(monkeypatch, capsys):
    import sqlite3
    from factorlab.integrations.alpaca import cloud_runtime

    def fail(_):
        db = sqlite3.connect(':memory:')
        try:
            db.execute('select private_account_value from missing_private_table')
        finally:
            db.close()

    monkeypatch.setattr(cloud_runtime, 'private_root', fail)
    assert cloud_runtime.main(['run']) == 78
    result = json.loads(capsys.readouterr().out)
    assert result['sqlite_errorcode'] == sqlite3.SQLITE_ERROR
    assert result['sqlite_errorname'] == 'SQLITE_ERROR'
    assert result['frames'][-1]['function'] == 'fail'
    assert 'missing_private_table' not in json.dumps(result)
    assert 'private_account_value' not in json.dumps(result)


@pytest.mark.parametrize('code,exit_code', [(5, 75), (517, 75), (11, 78)])
def test_sqlite_exit_policy_uses_primary_error_code(monkeypatch, capsys, code, exit_code):
    import sqlite3
    from factorlab.integrations.alpaca import cloud_runtime

    error = sqlite3.OperationalError('private SQL')
    error.sqlite_errorcode = code
    error.sqlite_errorname = 'SQLITE_TEST'
    error.add_note('Alpaca rollback failed: OperationalError')

    def fail(_):
        raise error

    monkeypatch.setattr(cloud_runtime, 'private_root', fail)
    assert cloud_runtime.main(['run']) == exit_code
    result = json.loads(capsys.readouterr().out)
    assert result['sqlite_errorcode'] == code
    assert result['cleanup'] == ['Alpaca rollback failed: OperationalError']
    assert 'private SQL' not in json.dumps(result)


def test_market_worker_failure_reaches_supervisor_before_poll_interval(tmp_path):
    import sqlite3

    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    error = sqlite3.OperationalError('locked')
    runtime.market.failure = error
    try:
        with pytest.raises(sqlite3.OperationalError) as caught:
            runtime.poll()
        assert caught.value is error
    finally:
        runtime.adapter.store.close()
        runtime.store.db.close()


def test_shutdown_preserves_primary_sqlite_failure_and_closes_all_resources(tmp_path, monkeypatch):
    import sqlite3

    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    primary = sqlite3.OperationalError('primary lock')
    closed = []

    def poll():
        raise primary

    def publish():
        raise sqlite3.DatabaseError('cleanup private payload')

    monkeypatch.setattr(runtime, 'poll', poll)
    monkeypatch.setattr(runtime, 'publish', publish)
    monkeypatch.setattr(runtime.market.thread, 'start', lambda: None)
    monkeypatch.setattr(runtime.market.thread, 'join', lambda **_: closed.append('worker'))
    with pytest.raises(sqlite3.OperationalError) as caught:
        runtime.run()
    assert caught.value is primary
    assert closed == ['worker']
    assert primary.__notes__ == ['Alpaca shutdown failed: DatabaseError']
    for db in (runtime.adapter.store.db, runtime.store.db):
        with pytest.raises(sqlite3.ProgrammingError, match='closed'):
            db.execute('SELECT 1')


def calendar():
    return AlpacaSessionCalendar([
        {'date': '2026-11-20', 'open': '09:30', 'close': '16:00'},
        {'date': '2026-11-23', 'open': '09:30', 'close': '16:00'},
        {'date': '2026-11-24', 'open': '09:30', 'close': '16:00'},
        {'date': '2026-11-25', 'open': '09:30', 'close': '16:00'},
        {'date': '2026-11-27', 'open': '09:30', 'close': '13:00'},
        {'date': '2026-11-30', 'open': '09:30', 'close': '16:00'},
        {'date': '2026-12-01', 'open': '09:30', 'close': '16:00'},
    ], coverage_start='2026-11-16', coverage_end='2026-12-06')


def at(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def test_weekly_cutoff_and_no_daily_trading():
    window = weekly_window(calendar(), at('2026-11-23T15:00:00'))
    assert window['due']
    assert window['signal_cutoff'] == '2026-11-20'
    assert not weekly_window(calendar(), at('2026-11-24T15:00:00'))['due']
    assert weekly_window(calendar(), at('2026-11-30T15:00:00'))['signal_cutoff'] == '2026-11-27'


def test_holiday_and_early_close():
    assert not weekly_window(calendar(), at('2026-11-26T15:00:00'))['market_open']
    assert weekly_window(calendar(), at('2026-11-27T17:59:00'))['market_open']
    assert not weekly_window(calendar(), at('2026-11-27T18:00:00'))['market_open']


def test_observer_has_transport_write_barrier():
    calls = []
    client = ObservationHTTP(AlpacaConfig('key', 'secret'), transport=lambda *args: calls.append(args))
    for method in ('POST', 'DELETE', 'PATCH'):
        with pytest.raises(PermissionError):
            client.request(method, '/v2/orders')
    assert calls == []


def test_persistent_restart_and_daily_report(tmp_path):
    store = RuntimeStore(tmp_path)
    store.put('equity_baseline', {'equity': '100'})
    store.event('RECOVERED', {'reconciled': True})
    store.report(at('2026-11-24T15:00:00'), {'equity': '100', 'target_weights': {}})
    store.db.close()
    resumed = RuntimeStore(tmp_path)
    assert resumed.starts == 2
    assert resumed.get('equity_baseline') == {'equity': '100'}
    assert resumed.db.execute('SELECT count(*) FROM recovery').fetchone()[0] == 1
    assert json.loads((tmp_path / 'reports/2026-11-24.json').read_text())['target_weights'] == {}
    resumed.db.close()


def test_health_staleness_and_stopped(tmp_path):
    payload = {'healthy': True, 'heartbeat': '2026-11-24T15:00:00+00:00', 'trade_stream': 'CONNECTED'}
    atomic_json(tmp_path / 'health.json', payload)
    assert health(tmp_path, at=at('2026-11-24T15:00:30'))['healthy']
    assert not health(tmp_path, at=at('2026-11-24T15:02:00'))['healthy']
    payload['trade_stream'] = 'STOPPED'
    atomic_json(tmp_path / 'health.json', payload)
    assert not health(tmp_path, at=at('2026-11-24T15:00:30'))['healthy']


@pytest.mark.parametrize('market_state', ['STARTING', 'RECOVERING', 'RECONNECTING', 'FAILED', 'CONNECTED', 'IDLE'])
def test_health_requires_recovered_market_stream(tmp_path, market_state):
    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    runtime.health.update(account_recovered=True, trade_stream='CONNECTED',
                          market_rest={'missing_symbols': [], 'fresh_quotes': True},
                          schedule={'market_open': True})
    runtime.market.update(state=market_state)
    assert runtime.publish()['healthy'] == (market_state == 'CONNECTED')
    runtime.market.replace_symbols([])
    assert runtime.publish()['healthy'] == (market_state in {'CONNECTED', 'IDLE'})
    runtime.adapter.store.db.close()
    runtime.store.db.close()


def test_acceptance_uses_same_owner_lock_and_systemd_configuration(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import factorlab.integrations.alpaca.cloud_runtime as module
    import factorlab.integrations.alpaca.portfolio_acceptance as acceptance
    config = AlpacaConfig('key', 'secret')
    calls = []
    monkeypatch.setattr(module, 'private_root', lambda _: tmp_path)
    monkeypatch.setattr(module, 'credential_config', lambda _: config)
    @contextmanager
    def locked(root):
        calls.append(('locked', root))
        yield
        calls.append('unlocked')
    monkeypatch.setattr(module, 'owner_lock', locked)
    def run(**kwargs):
        assert calls == [('locked', tmp_path)]
        assert kwargs == dict(state_dir=tmp_path, phase='recover', runtime_config=config,
                              campaign='ALP-E04 CLOUD TEST')
        calls.append('acceptance')
        return {'complete': True}
    monkeypatch.setattr(acceptance, 'run_acceptance', run)
    assert module.main(['acceptance', '--phase', 'recover']) == 0
    assert calls == [('locked', tmp_path), 'acceptance', 'unlocked']


def test_acceptance_requires_explicit_phase():
    from factorlab.integrations.alpaca.cloud_runtime import main
    with pytest.raises(SystemExit) as error:
        main(['acceptance'])
    assert error.value.code == 2


def test_subscription_change_restarts_stream_and_recovers_new_symbols(tmp_path, monkeypatch):
    import asyncio
    import threading
    import factorlab.integrations.alpaca.cloud_runtime as module

    stop = threading.Event()
    worker = module.MarketWorker(AlpacaConfig('key', 'secret'), tmp_path, ['SPY'], stop, feed='sip')
    recoveries, subscriptions = [], []

    class Client:
        def __init__(self, credentials, *, feed, attempts):
            self.feed = feed
            assert feed == 'sip'

        def bars(self, symbols, *args, **kwargs):
            recoveries.append(tuple(symbols))
            return []

    class Stream:
        def __init__(self, **kwargs):
            assert kwargs['feed'] == 'sip'
            subscriptions.append(kwargs['subscriptions'])

        async def events(self):
            if len(subscriptions) == 1:
                worker.replace_symbols(['SPY', 'IWM', 'SPY'])
                await asyncio.Future()
            else:
                stop.set()
            if False:
                yield

    monkeypatch.setattr(module, 'MarketDataClient', Client)
    monkeypatch.setattr(module, 'AlpacaStream', Stream)
    asyncio.run(worker.consume())
    assert recoveries == [('SPY',), ('IWM', 'SPY')]
    assert subscriptions == [
        {'bars': ('SPY',), 'updatedBars': ('SPY',), 'quotes': ('SPY',)},
        {'bars': ('IWM', 'SPY'), 'updatedBars': ('IWM', 'SPY'), 'quotes': ('IWM', 'SPY')},
    ]


@pytest.mark.parametrize('quote_count', [1, 2000])
def test_market_quotes_update_health_without_persistent_history(tmp_path, monkeypatch, quote_count):
    import asyncio
    import sqlite3
    import threading
    from datetime import timedelta
    from types import SimpleNamespace
    import factorlab.integrations.alpaca.cloud_runtime as module

    stop = threading.Event()
    worker = module.MarketWorker(AlpacaConfig('key', 'secret'), tmp_path, ['SPY'], stop)
    start = at('2026-11-24T15:00:00')
    monkeypatch.setattr(module, 'now', lambda: start)
    recovered = []
    bar = {'symbol': 'SPY', 'received_at': start.isoformat(), 'close': 100}
    latest = start + timedelta(seconds=quote_count)
    monkeypatch.setattr(module, 'monotonic', lambda: 0)
    statements = []
    connect = sqlite3.connect

    def traced_connect(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(module.sqlite3, 'connect', traced_connect)

    class Client:
        def __init__(self, *args, **kwargs):
            self.feed = kwargs['feed']

        def bars(self, symbols, begin, end, **kwargs):
            recovered.append((symbols, begin, end))
            return [bar]

    class Stream:
        def __init__(self, **kwargs):
            assert kwargs['subscriptions'] == {'bars': ('SPY',), 'updatedBars': ('SPY',), 'quotes': ('SPY',)}

        async def events(self):
            yield SimpleNamespace(channel='bars', symbol='SPY', received_at=start,
                                  payload={'T': 'b', 'c': 100})
            for n in range(1, quote_count + 1):
                yield SimpleNamespace(channel='quotes', symbol='SPY',
                                      received_at=start + timedelta(seconds=n),
                                      payload={'T': 'q', 'bp': 99, 'ap': 101})
            assert worker.snapshot()['last_event_at'] == latest.isoformat()
            assert worker.snapshot()['state'] == 'CONNECTED'
            stop.set()
            await asyncio.Future()

    monkeypatch.setattr(module, 'MarketDataClient', Client)
    monkeypatch.setattr(module, 'AlpacaStream', Stream)
    asyncio.run(worker.consume())
    with sqlite3.connect(tmp_path / 'market-stream.sqlite3') as db:
        assert db.execute('SELECT channel, payload FROM events ORDER BY id').fetchall() == [
            ('rest-bars', json.dumps(dict(bar, _feed='iex'))),
            ('bars', json.dumps({'T': 'b', 'c': 100, '_feed': 'iex'})),
        ]
        assert db.execute('SELECT start, end, rows FROM gaps').fetchall() == [
            (recovered[0][1], recovered[0][2], 1),
        ]
        demand = worker.demand_identity('iex', 'iex', ['SPY'])
        assert worker.recovery_start(db, demand, at=latest) == start
    assert len(recovered) == 1
    assert sum(statement == 'COMMIT' for statement in statements) < 10
    assert worker.snapshot()['last_rest_at'] == start.isoformat()
    assert worker.snapshot()['error'] is None

    restart_stop = threading.Event()
    restarted = module.MarketWorker(AlpacaConfig('key', 'secret'), tmp_path, ['SPY'], restart_stop)
    monkeypatch.setattr(module, 'now', lambda: latest)

    class RestartStream:
        def __init__(self, **kwargs):
            pass

        async def events(self):
            restart_stop.set()
            if False:
                yield

    monkeypatch.setattr(module, 'AlpacaStream', RestartStream)
    asyncio.run(restarted.consume())
    assert recovered[1][1:] == (start.isoformat(), latest.isoformat())


def test_idle_trade_receive_checks_stop_without_waiting_for_poll_interval(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import websockets.sync.client

    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    received, polls = [], []
    runtime.poll = lambda: polls.append(True)

    class Socket:
        def recv(self, timeout):
            received.append(timeout)
            if len(received) <= 2:
                return 'handshake'
            runtime.stop.set()
            raise TimeoutError

    @contextmanager
    def connect(*args, **kwargs):
        yield Socket()

    monkeypatch.setattr(websockets.sync.client, 'connect', connect)
    try:
        with runtime.connection('offline://no-network') as socket:
            assert socket.recv(20) == 'handshake'
            assert socket.recv(20) == 'handshake'
            with pytest.raises(InterruptedError, match='service stopping'):
                socket.recv(60)
        assert received == [20, 20, 1]
        assert len(polls) == 1
    finally:
        runtime.adapter.store.db.close()
        runtime.store.db.close()


def test_short_receive_wait_preserves_account_poll_interval(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import websockets.sync.client
    import factorlab.integrations.alpaca.cloud_runtime as module

    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    runtime.last_poll = at('2026-11-24T15:00:00')
    monkeypatch.setattr(module, 'now', lambda: runtime.last_poll)
    recoveries = []
    runtime.adapter.recover = lambda: recoveries.append(True)
    calls = []

    class Socket:
        def recv(self, timeout):
            calls.append(timeout)
            if len(calls) <= 2:
                return 'handshake'
            if len(calls) == 5:
                runtime.stop.set()
            raise TimeoutError

    @contextmanager
    def connect(*args, **kwargs):
        yield Socket()

    monkeypatch.setattr(websockets.sync.client, 'connect', connect)
    try:
        with runtime.connection('offline://no-network') as socket:
            socket.recv(20)
            socket.recv(20)
            with pytest.raises(InterruptedError):
                socket.recv(60)
        assert calls == [20, 20, 1, 1, 1]
        assert recoveries == []
    finally:
        runtime.adapter.store.db.close()
        runtime.store.db.close()


def test_incompatible_schema_refused(tmp_path):
    import sqlite3
    with sqlite3.connect(tmp_path / 'runtime.sqlite3') as db:
        db.execute('PRAGMA user_version=2')
    with pytest.raises(ValueError, match='incompatible'):
        RuntimeStore(tmp_path)


def test_disconnect_restarts_session_without_submitting(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import factorlab.integrations.alpaca.cloud_runtime as module
    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    runtime.market.thread = SimpleNamespace(start=lambda: None, join=lambda **_: None)
    calls = []
    runtime.poll = lambda: calls.append('rest')
    def session(adapter, **kwargs):
        calls.append('session')
        if calls.count('session') == 1:
            raise ConnectionError('connection lost')
        runtime.stop.set()
    monkeypatch.setattr(module, 'trade_updates', session)
    def delay(seconds):
        calls.append(('backoff', seconds))
    runtime.stop.wait = delay
    runtime.run()
    assert calls == ['rest', 'session', ('backoff', 1), 'rest', 'session']
    result = json.loads((tmp_path / 'health.json').read_text())
    assert result['trade_stream'] == 'STOPPED'
    assert not result['execution']['enabled']
    assert not result['healthy']


def test_market_worker_failure_exits_without_waiting_for_service_stop(tmp_path, monkeypatch):
    import threading
    import factorlab.integrations.alpaca.cloud_runtime as module
    stop = threading.Event()
    def invalid_bars(*args, **kwargs):
        raise ValueError('malformed market bars')
    monkeypatch.setattr(module.MarketDataClient, 'bars', invalid_bars)
    worker = module.MarketWorker(AlpacaConfig('key', 'secret'), tmp_path, ('AAPL',), stop)
    worker.thread.start()
    worker.thread.join(timeout=5)
    exited = not worker.thread.is_alive()
    stop.set()
    worker.thread.join(timeout=5)
    assert exited
    assert worker.snapshot()['state'] == 'FAILED'
    assert worker.snapshot()['error'] == 'ValueError'


def test_market_failure_preserves_account_recovery_and_revokes_old_quotes(tmp_path, monkeypatch):
    import factorlab.integrations.alpaca.cloud_runtime as module
    monkeypatch.setattr(module, 'now', lambda: at('2026-11-24T15:00:00'))
    from types import SimpleNamespace
    from factorlab.integrations.alpaca.market_data.client import MarketDataError
    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    runtime.health['market_rest'] = {'missing_symbols': [], 'fresh_quotes': True}
    runtime.adapter.recover = lambda: SimpleNamespace(reconciled=True)
    runtime.adapter.read_account_details = lambda: SimpleNamespace()
    runtime.calendar_day = at('2026-11-24T15:00:00').date()
    runtime.service = SimpleNamespace(calendar=calendar())
    def unavailable(*args):
        raise MarketDataError(503, 'unavailable')
    runtime.client.latest = unavailable
    runtime.poll()
    result = json.loads((tmp_path / 'health.json').read_text())
    assert result['account_recovered']
    assert not result['market_available']
    assert not result['healthy']
    assert result['error'] == 'MarketDataError'
    runtime.adapter.store.db.close()
    runtime.store.db.close()


@pytest.mark.parametrize('blocked', [False, True])
def test_execution_report_includes_corporate_cash_and_preserves_blocked_account_observation(
        tmp_path, monkeypatch, blocked):
    from dataclasses import dataclass
    from decimal import Decimal as D
    from types import SimpleNamespace
    import factorlab.integrations.alpaca.cloud_runtime as module
    observed = at('2026-11-24T15:00:00')
    monkeypatch.setattr(module, 'now', lambda: observed)
    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    runtime.calendar_day = observed.date()
    runtime.service = SimpleNamespace(calendar=calendar())
    runtime.adapter.recover = lambda: SimpleNamespace(reconciled=True)
    runtime.adapter.read_account_details = lambda: SimpleNamespace(equity=D(100), cash=D(100))
    runtime.adapter.http.request = lambda *args, **kwargs: []
    runtime.client.latest = lambda *args: ({'quotes': {
        symbol: {'t': observed.isoformat()} for symbol in runtime.symbols}}, observed)
    runtime.client.clock = lambda: ({'is_open': True}, observed)
    @dataclass
    class Accounting:
        realized_pnl: D = D(2)
        unrealized_pnl: D = D(-1)
        corporate_cash_flow: D = D('.5')
        initial_capital: D = D(100)
    def report(identity):
        assert not blocked
        return Accounting()
    runtime.execution = SimpleNamespace(identity='persisted-task',
        state={'state': 'PREPARATION_INCOMPLETE' if blocked else 'WEEK_COMPLETE'},
        execution={'state': 'BLOCKED_INPUTS' if blocked else 'COMPLETE'},
        tick=lambda *args: None,
        store=SimpleNamespace(plan=lambda identity: {'request': {
            'weights': {'AAPL': D(0)}, 'signal_inputs': {'checkpoint': 'retained'}}}),
        runner=SimpleNamespace(report=report))
    runtime.poll()
    result = json.loads((tmp_path / 'reports/2026-11-24.json').read_text())
    assert result['equity'] == '100'
    assert result['original_v69_task']['identity'] == 'persisted-task'
    assert result['execution_ledger_return'] == (None if blocked else '0.015')
    assert (result['original_v69_task']['accounting'] is None) == blocked
    runtime.adapter.store.db.close()
    runtime.store.db.close()


def test_failed_recovery_revokes_old_health(tmp_path):
    runtime = Supervisor(tmp_path, AlpacaConfig('key', 'secret'))
    runtime.health['account_recovered'] = True
    def fail():
        raise ConnectionError('transport failed')
    runtime.adapter.recover = fail
    runtime.poll()
    result = json.loads((tmp_path / 'health.json').read_text())
    assert not result['account_recovered']
    assert not result['healthy']
    assert result['error'] == 'ConnectionError'
    assert not result['execution']['enabled']
    runtime.adapter.store.db.close()
    runtime.store.db.close()


@pytest.mark.parametrize('observed,start,end', [
    ('2026-03-08T12:00:00+00:00', '2026-03-08T05:00:00+00:00', '2026-03-09T04:00:00+00:00'),
    ('2026-11-01T12:00:00+00:00', '2026-11-01T04:00:00+00:00', '2026-11-02T05:00:00+00:00'),
    ('2026-11-02T02:00:00+00:00', '2026-11-01T04:00:00+00:00', '2026-11-02T05:00:00+00:00'),
])
def test_daily_fills_queries_halfopen_new_york_day(observed, start, end):
    from factorlab.integrations.alpaca.cloud_runtime import daily_fills

    class Store:
        def activities(self, *, start, end):
            assert start == datetime.fromisoformat(expected_start)
            assert end == datetime.fromisoformat(expected_end)
            assert start.tzinfo is timezone.utc
            assert end.tzinfo is timezone.utc
            return ['indexed-day-result']

    expected_start, expected_end = start, end
    assert daily_fills(Store(), datetime.fromisoformat(observed)) == ['indexed-day-result']
