"""Explicit host phase demand and midnight normalization."""
import threading
import sqlite3
from datetime import timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from factorlab.integrations.alpaca.cloud_runtime import MarketWorker
from factorlab.integrations.alpaca.http import AlpacaConfig
from factorlab.integrations.alpaca.strategy_instances import StrategyInstances
from factorlab.integrations.alpaca.market_data.inputs import Instrument, normalize_bars, execution_quote
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar


def instance(name, feed, *, extended=True):
    return SimpleNamespace(binding={'instance_id': name}, runtime=object(), state={},
        spec=SimpleNamespace(symbols=(name,), execution={'extended_hours': extended},
        schedule=({'phase_policy': {'decision_phases': ['OVERNIGHT', 'REGULAR']}} if extended else {}),
        data={'phase_feeds': {'OVERNIGHT': feed, 'REGULAR': feed},
              'phase_history_feeds': {'OVERNIGHT': 'boats', 'REGULAR': feed}}))


def test_demand_keeps_legacy_and_isolates_conflicting_extended_feed():
    host = StrategyInstances.__new__(StrategyInstances)
    host.native = {}
    host._retired = set()
    legacy, extended = instance('SPY', 'iex', extended=False), instance('QQQ', 'boats')
    host.instances = {'SPY': legacy, 'QQQ': extended}
    calendar = SimpleNamespace(phase_at=lambda at: SimpleNamespace(phase='REGULAR'))
    assert host.market_demand(calendar, None, default_feed='iex') == (('SPY',), 'iex', 'iex')
    assert host._feed_conflicts == {'QQQ'}
    calendar.phase_at = lambda at: SimpleNamespace(phase='OVERNIGHT')
    assert host.market_demand(calendar, None, default_feed='iex') == (('QQQ',), 'boats', 'boats')
    host.instances = {'SPY': legacy}
    assert host.market_demand(calendar, None, default_feed='iex')[0] == ()


def test_host_reconciles_existing_orders_without_decision_phase_feed():
    host = StrategyInstances.__new__(StrategyInstances)
    host._feed_conflicts = set()
    extended = instance('QQQ', 'boats')
    host.views = {'QQQ': SimpleNamespace(pending=lambda: None, activation_callback=lambda: None)}
    host.controllers = {'QQQ': SimpleNamespace(adapter=SimpleNamespace())}
    calls = []
    extended.recover = lambda *args, **kwargs: calls.append(kwargs)
    service = SimpleNamespace(calendar=SimpleNamespace(
        phase_at=lambda at: SimpleNamespace(phase='PRE_MARKET')))
    assert host._tick_instance('QQQ', extended, service, None, None) is extended
    assert calls == [{'reconcile_only': True}]
    assert extended.state['state'] == 'WAITING_EVENT'
    host._feed_conflicts = {'QQQ'}
    extended.state.update(state='PREPARATION_INCOMPLETE')
    host._tick_instance('QQQ', extended, service, None, None)
    assert len(calls) == 2
    assert extended.state['state'] == 'PREPARATION_INCOMPLETE'


def test_worker_demand_reuses_owner_and_explicit_history(tmp_path):
    worker = MarketWorker(AlpacaConfig('fake', 'fake'), tmp_path, ['SPY'], threading.Event())
    thread = worker.thread
    worker.replace_demand(['QQQ'], feed='overnight', history_feed='boats')
    assert worker.thread is thread
    assert (worker.symbols, worker.feed, worker.history_feed) == (('QQQ',), 'overnight', 'boats')
    worker.replace_demand([], feed='iex')
    assert worker.symbols == ()


def test_recovery_cursor_survives_restart_and_isolated_demand_changes(tmp_path):
    at = pd.Timestamp('2026-12-07T14:00Z').to_pydatetime()
    saved = at - timedelta(hours=9)
    path = tmp_path / 'cursors.sqlite3'
    worker = MarketWorker(AlpacaConfig('fake', 'fake'), tmp_path, ['SPY'], threading.Event())
    original = worker.demand_identity('iex', 'iex', ['SPY'])
    night = worker.demand_identity('overnight', 'boats', ['SPY'])
    other_symbol = worker.demand_identity('iex', 'iex', ['QQQ'])
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE demand_cursors(demand TEXT PRIMARY KEY, through TEXT NOT NULL)')
        worker.record_cursor(db, original, saved)
        worker.record_cursor(db, night, at - timedelta(hours=1))
    restarted = MarketWorker(AlpacaConfig('fake', 'fake'), tmp_path, ['SPY'], threading.Event())
    with sqlite3.connect(path) as db:
        assert restarted.recovery_start(db, original, at=at) == saved
        assert restarted.recovery_start(db, night, at=at) == at - timedelta(hours=1)
        assert restarted.recovery_start(db, other_symbol, at=at) == at - timedelta(minutes=5)
        restarted.record_cursor(db, original, saved - timedelta(hours=1))
        assert restarted.recovery_start(db, original, at=at) == saved
    assert original == worker.demand_identity('iex', 'iex', ['SPY', 'SPY'])


def test_legacy_gap_migration_does_not_leak_into_new_feed(tmp_path, monkeypatch):
    import asyncio
    import factorlab.integrations.alpaca.cloud_runtime as module
    at = pd.Timestamp('2026-12-07T14:00Z').to_pydatetime()
    old = at - timedelta(hours=9)
    with sqlite3.connect(tmp_path / 'market-stream.sqlite3') as db:
        db.execute('CREATE TABLE gaps(start TEXT,end TEXT,rows INTEGER)')
        db.execute('INSERT INTO gaps VALUES (?,?,0)', (old.isoformat(), old.isoformat()))
    starts = []
    class Client:
        def __init__(self, *args, **kwargs):
            pass
        def bars(self, symbols, start, end, **kwargs):
            starts.append(start)
            return []
    stop = threading.Event()
    class Stream:
        def __init__(self, **kwargs):
            pass
        async def events(self):
            stop.set()
            if False:
                yield
    monkeypatch.setattr(module, 'now', lambda: at)
    monkeypatch.setattr(module, 'MarketDataClient', Client)
    monkeypatch.setattr(module, 'AlpacaStream', Stream)
    worker = MarketWorker(AlpacaConfig('fake', 'fake'), tmp_path, ['SPY'], stop)
    asyncio.run(worker.consume())
    assert starts == [old.isoformat()]
    stop.clear()
    worker = MarketWorker(AlpacaConfig('fake', 'fake'), tmp_path, ['SPY'], stop)
    worker.replace_demand(['SPY'], feed='overnight', history_feed='boats')
    asyncio.run(worker.consume())
    assert starts[-1] == (at - timedelta(minutes=5)).isoformat()


def test_night_minutes_keep_trade_date_phase_and_indicative_quotes_reject():
    calendar = AlpacaSessionCalendar([{'date': '2026-12-07', 'open': '09:30', 'close': '16:00'}],
        coverage_start='2026-12-06', coverage_end='2026-12-08')
    instrument = Instrument('asset', 'SPY', pd.Timestamp('2026-12-06T00:00Z'))
    rows = [dict(t='2026-12-07T01:01Z', o=100, h=101, l=99, c=100, v=5)]
    frame = normalize_bars(rows, instrument, calendar=calendar, timeframe='1Min',
        received_at='2026-12-07T01:20Z', feed='boats', allowed_phases=['OVERNIGHT'])
    assert frame.iloc[0].session == pd.Timestamp('2026-12-07')
    assert frame.iloc[0].phase == 'OVERNIGHT'
    quote = execution_quote(dict(t='2026-12-07T01:01:01Z', bp=100, ap=101), instrument,
        calendar=calendar, received_at='2026-12-07T01:01:02Z', now='2026-12-07T01:01:03Z',
        feed='overnight', required_feed='overnight', allowed_phases=['OVERNIGHT'],
        decision_window=('2026-12-07T01:00Z', '2026-12-07T02:00Z'))
    assert quote.validity_reasons == ('indicative_quote',)


def test_regular_phase_policy_routes_without_extended_orders(tmp_path):
    from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient
    from factorlab.integrations.alpaca.market_data.cache import MarketCache
    from factorlab.integrations.alpaca.market_data.service import MarketDataService
    host = StrategyInstances.__new__(StrategyInstances)
    host.root, host._retired, host.native = tmp_path, set(), {}
    regular = instance('SPY', 'iex')
    regular.spec.execution['extended_hours'] = False
    regular.spec.schedule['phase_policy']['decision_phases'] = ['REGULAR']
    host.instances = {'SPY': regular}
    calendar = SimpleNamespace(phase_at=lambda at: SimpleNamespace(phase='REGULAR'))
    client = MarketDataClient(Credentials('fake', 'fake'), feed='iex')
    service = MarketDataService(client, MarketCache(tmp_path / 'cache'), calendar)
    routed = host._instance_service(regular, service, None)
    assert routed.phase_history_clients['REGULAR'].feed == 'iex'
    assert host.market_demand(calendar, None, default_feed='boats') == (('SPY',), 'iex', 'iex')


def test_retired_and_blocked_legacy_do_not_hold_feed_demand():
    host = StrategyInstances.__new__(StrategyInstances)
    host.native = {}
    host._retired = {'SPY'}
    retired, blocked, active = instance('SPY', 'iex', extended=False), instance('IWM', 'iex', extended=False), instance('QQQ', 'boats')
    blocked.runtime = None
    host.instances = {'SPY': retired, 'IWM': blocked, 'QQQ': active}
    calendar = SimpleNamespace(phase_at=lambda at: SimpleNamespace(phase='REGULAR'))
    assert host.market_demand(calendar, None, default_feed='iex') == (('QQQ',), 'boats', 'boats')
    assert host._feed_conflicts == set()


@pytest.mark.parametrize('conflict', [False, True])
def test_corrective_deployment_runs_outside_phase_and_routes_candidate(tmp_path, conflict):
    from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient
    from factorlab.integrations.alpaca.market_data.cache import MarketCache
    from factorlab.integrations.alpaca.market_data.service import MarketDataService
    host = StrategyInstances.__new__(StrategyInstances)
    host.root, host._feed_conflicts = tmp_path, {'QQQ'} if conflict else set()
    old = instance('QQQ', 'boats')
    old.package_id = 'old'
    old.recover = lambda *_, **__: None
    replacement = instance('QQQ', 'iex')
    replacement.package_id = 'new'
    replacement.recover = lambda *_, **__: None
    pending = [True]
    host.views = {'QQQ': SimpleNamespace(pending=lambda: pending[0], activation_callback=lambda: None,
        outstanding=lambda _: [])}
    client = MarketDataClient(Credentials('fake', 'fake'), feed='iex')
    calendar = SimpleNamespace(phase_at=lambda at: SimpleNamespace(phase='PRE_MARKET'))
    service = MarketDataService(client, MarketCache(tmp_path / 'cache'), calendar)
    adapter = SimpleNamespace()
    qualified = []
    def step():
        routed = adapter.market_service_for_spec(replacement.spec)
        qualified.append(routed.phase_history_feeds)
        pending[0] = None
        return {'active': 'new'}
    host.controllers = {'QQQ': SimpleNamespace(adapter=adapter, step=step)}
    host._bind = lambda *args: replacement
    assert host._tick_instance('QQQ', old, service, None, None) is replacement
    assert qualified == [replacement.spec.data['phase_history_feeds']]
    assert adapter.instance is replacement


def test_night_corporate_actions_never_reverse_civil_query(tmp_path, monkeypatch):
    import factorlab.integrations.alpaca.strategy_instances as module
    with sqlite3.connect(tmp_path / 'plans.sqlite') as db:
        db.execute('CREATE TABLE portfolio_plans(account TEXT, session TEXT)')
        db.execute("INSERT INTO portfolio_plans VALUES ('paper','2026-12-07')")
        host = StrategyInstances.__new__(StrategyInstances)
        host.store = SimpleNamespace(db=db)
        host.runner = SimpleNamespace(executor=object())
        calls = []
        host.adapter = SimpleNamespace(http=object(), read_corporate_activities=lambda **kw: [])
        monkeypatch.setattr(module, 'read_announcements', lambda _, **kw: calls.append(kw) or [])
        monkeypatch.setattr(module, 'CorporateReceiptJournal', lambda *_: SimpleNamespace(reconcile_account=lambda *_, **__: {}))
        host.corporate_actions('2026-12-06', 'paper')
        assert calls == [{'since': '2026-12-06', 'until': '2026-12-06'}]
