from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace
import sqlite3

import pytest

from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.events import validate_event
from factorlab.strategies.package import build_package, install_package
from factorlab.strategies.protocol import V2
from factorlab.trading.storage import dumps
from factorlab.trading.strategy import ClosedBar
from test_strategy_protocol_v2 import spec
from test_strategy_management_v2 import activate, event, Execution


@pytest.mark.parametrize('nullable,warmup,required', [
    ('quote_volume', 24, ['quote_volume']),
    (['quote_volume', 'quote_volume'], 24, ['quote_volume']),
    (['close'], 24, ['quote_volume']),
    ([{}], 24, ['quote_volume']),
    (['quote_volume'], 0, ['quote_volume']),
    (['quote_volume'], 24, [])])
def test_historical_nullable_declaration_rejects_invalid_contract(nullable, warmup, required):
    with pytest.raises(ValueError, match='historical nullable'):
        spec('target_weights', data=dict(data_types=['closed_bar'], history_limit=1,
            historical_observations=True, warmup_bars=warmup,
            required_bar_fields=required, historical_nullable_bar_fields=nullable))


def package(tmp_path, *, actions=False, echo_bar=False, warmup_bars=1440):
    declaration = spec('target_weights',
        data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=True,
                  warmup_bars=warmup_bars, warmup_batch_bars=min(24, warmup_bars)))
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'strategy.py').write_text(
        'from decimal import Decimal\n'
        'from factorlab.strategies.protocol import StrategySpecV2, DecisionV2\n'
        'class Portfolio:\n'
        '    def describe(self):\n        return StrategySpecV2(**' + repr(asdict(declaration)) + ')\n'
        '    def decide(self, event, state):\n' +
        ('        bar = event["symbols"]["AAPL"]["observations"]["closed_bar"]["payload"]\n'
         '        assert isinstance(bar["quote_volume"], Decimal)\n'
         '        assert bar["quote_volume"] != bar["close"] * bar["volume"]\n'
         '        assert bar["received_at"].tzinfo is not None\n' if echo_bar else '') +
        '        return DecisionV2("target_weights", targets=' + ('{"AAPL": Decimal(1)}' if actions else '{}') + ', '
        'state=' + ('{key: str(value) for key, value in event["symbols"]["AAPL"]["observations"]["closed_bar"]["payload"].items()}'
                    if echo_bar else '{"count": state.get("count", 0)+1}') + ')\n', encoding='utf-8')
    data = asdict(declaration)
    requirements = {key: data[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital'] = dict(requirements['capital'], requested=str(requirements['capital']['requested']))
    manifest = dict(schema_version=2, interface=V2, strategy_id=declaration.strategy_id,
        strategy_version=declaration.version, market=declaration.market, account_id=declaration.account_id,
        symbols=declaration.symbols, execution_mode=declaration.decision_kind, requirements=requirements,
        code_commit='a' * 40, entrypoint='strategy:Portfolio', files={'strategy.py': ''},
        configuration={}, dependencies=[], evidence={'record': 'warmup'}, migration='wait_flat')
    manifest = build_package(root, manifest, tmp_path / 'package.zip')
    release, _ = install_package(tmp_path / 'package.zip', tmp_path / 'releases')
    return manifest, release


@pytest.mark.parametrize('actions', [False, True])
def test_historical_worker_decision_never_reaches_execution(tmp_path, actions):
    manifest, release = package(tmp_path, actions=actions)
    with closing(DeploymentStore(tmp_path / 'deployment.sqlite3')) as store:
        view, strategy, _, _ = activate(store, manifest, release, 'one')
        with closing(view):
            execution = Execution()
            runtime = InstanceDecisionRuntime(strategy, view, execution, allocation={'currency': 'USD'})
            observation = dict(event('one'), historical=True)
            if actions:
                with pytest.raises(ValueError, match='historical observation cannot propose execution'):
                    runtime.decide(observation)
                assert view.checkpoint() == {}
            else:
                acknowledge = view.acknowledge
                def crash(_):
                    raise OSError('crash before historical acknowledgement')
                view.acknowledge = crash
                with pytest.raises(OSError, match='historical acknowledgement'):
                    runtime.decide(observation)
                view.acknowledge = acknowledge
                runtime.recover()
                receipt = runtime.decide(observation)
                assert receipt['decision']['state'] == {'count': 1}
                assert runtime.decide(observation) == receipt
                assert view.checkpoint() == {'count': 1}
            assert execution.calls == 0


def test_historical_recovery_preserves_outstanding_live_execution(tmp_path):
    from factorlab.integrations.binance_futures_trading.demo_market_feed import FeedPaused

    manifest, release = package(tmp_path)
    with closing(DeploymentStore(tmp_path / 'deployment.sqlite3')) as store:
        view, strategy, _, _ = activate(store, manifest, release, 'one')
        with closing(view):
            execution = Execution()
            runtime = InstanceDecisionRuntime(strategy, view, execution, allocation={'currency': 'USD'})

            def stale(_):
                raise FeedPaused('STALE_OR_FUTURE_QUOTE')

            execution.execute = stale
            with pytest.raises(FeedPaused, match='STALE_OR_FUTURE_QUOTE'):
                runtime.decide(event('one'))
            pending = view.outstanding(runtime.package_id)
            assert len(pending) == 1
            historical = dict(event('one'), event_id='historical', historical=True)
            with pytest.raises(ValueError, match='outstanding live decisions'):
                runtime.decide(historical)
            assert view.checkpoint() == {'count': 1}
            assert view.outstanding(runtime.package_id) == pending
            with pytest.raises(FeedPaused, match='STALE_OR_FUTURE_QUOTE'):
                runtime.recover()
            execution.execute = lambda receipt: None
            runtime.recover()
            execution.execute = stale
            receipt = runtime.decide(historical)
            assert receipt['decision']['state'] == {'count': 2}
            runtime = InstanceDecisionRuntime(strategy, view, execution, allocation={'currency': 'USD'})
            assert runtime.decide(historical) == receipt
            assert view.checkpoint() == {'count': 2}
            assert view.outstanding(runtime.package_id) == []


@pytest.mark.parametrize('running,authorized', [(True, True), (False, True), (True, False)])
def test_account_recovery_pause_only_advances_authorized_history(running, authorized):
    from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
    from factorlab.integrations.binance_futures_trading.demo_market_feed import FeedPaused
    from factorlab.integrations.binance_futures_trading.demo_strategy_release import ReleaseConsumer

    calls = []
    host = SimpleNamespace(runtime=SimpleNamespace(continuous_authorization=lambda: None, _get=lambda key: None),
        control=SimpleNamespace(desired=lambda: 'RUNNING' if running else 'STOPPED'),
        collect_funding=lambda: calls.append('funding'),
        collect_bars=lambda **kwargs: calls.append(('bars', kwargs)))
    host.step_history = lambda: DemoInstanceHost.step_history(host)
    failure = FeedPaused('STALE_OR_FUTURE_QUOTE')

    def recover():
        raise failure

    consumer = SimpleNamespace(_before_poll=recover, instance_host=host,
        base=SimpleNamespace(authority=lambda: authorized))
    with pytest.raises(FeedPaused) as rejected:
        ReleaseConsumer.before_poll(consumer)
    assert rejected.value is failure
    assert calls == (['funding', ('bars', {'historical': True})] if running and authorized else [])


@pytest.mark.parametrize('reference', [False, True])
def test_warmup_waits_for_completed_funding_acquisition(reference):
    now = datetime(2026, 12, 1, 12, 0, 5, tzinfo=timezone.utc)
    data = dict(data_types=['closed_bar'] if reference else ['closed_bar', 'funding_settlement'],
                warmup_bars=1440, warmup_batch_bars=24)
    if reference:
        data['references'] = {'BTCUSDT': {'funding_settlement': {'history_limit': 1}}}
    runtime = SimpleNamespace(package_id='version', strategy=SimpleNamespace(spec=SimpleNamespace(
        symbols=['ETHUSDT'], data=data, schedule={'interval_seconds': 3600})))
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
        host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(
            store=SimpleNamespace(db=db, transaction=lambda: db))),
            session=SimpleNamespace(_now=lambda: now), instance_status={})
        warmup = DemoHistoryWarmup(host)
        warmup.step('one', runtime)
        assert host.instance_status['one']['reason'] == 'WARMUP_FUNDING_PENDING'
        assert db.execute('SELECT count(*) FROM demo_history_warmup').fetchone()[0] == 0
        warmup.funding_ready.add('BTCUSDT' if reference else 'ETHUSDT')
        warmup.step('one', runtime)
        assert host.instance_status['one']['reason'] == 'WARMUP_HISTORY_GAP'
        assert db.execute('SELECT count(*) FROM demo_history_warmup').fetchone()[0] == 1


def test_historical_reference_filters_effective_time_before_live_limit():
    from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
    from factorlab.integrations.binance_futures_trading.demo_strategy_context import DemoStrategyContext
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    now = start + timedelta(days=60)
    with sqlite3.connect(':memory:') as db:
        context = DemoStrategyContext(SimpleNamespace(db=db, transaction=lambda: db))
        for index in range(60):
            context.observe('B', 'funding_settlement', event_id=str(index), observed_at=now,
                effective_at=start + timedelta(days=index), source=SOURCE,
                payload={'funding_rate': D('.001'), 'mark_price': D(10), 'event_id': str(index)})
        host = SimpleNamespace(context=context)
        bar = ClosedBar('A', start, start + timedelta(days=1), D(10), D(10), D(10),
                        D(10), D(1), 86400, SOURCE)
        declarations = {'B': {'funding_settlement': {'history_limit': 1, 'source': SOURCE}}}
        historical = DemoInstanceHost._references(host, declarations, bar, at=now, historical=True)
        current = DemoInstanceHost._references(host, declarations, bar, at=now)
        old = historical['B']['observations']['funding_settlement']
        latest = current['B']['observations']['funding_settlement']
        assert old['effective_at'] == start + timedelta(days=1)
        assert latest['effective_at'] == start + timedelta(days=59)
        assert old['observed_at'] == latest['observed_at'] == now


def test_historical_forecast_uses_exchange_knowledge_time_not_settlement_time():
    from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
    from factorlab.integrations.binance_futures_trading.demo_strategy_context import DemoStrategyContext
    from factorlab.strategies.events import ReferenceUnavailable
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    now = start + timedelta(days=60)
    with sqlite3.connect(':memory:') as db:
        context = DemoStrategyContext(SimpleNamespace(db=db, transaction=lambda: db))
        host = SimpleNamespace(context=context)
        bar = ClosedBar('A', start, start + timedelta(hours=1), D(10), D(10), D(10),
                        D(10), D(1), 3600, SOURCE)
        declarations = {'B': {'funding_forecast': {'history_limit': 1, 'source': SOURCE}}}
        for label, known in [('current', now), ('historical', start)]:
            context.observe('B', 'funding_forecast', event_id=label, observed_at=now,
                effective_at=known + timedelta(hours=8), source=SOURCE,
                payload={'funding_rate': D('.001'), 'mark_price': D(10),
                         'exchange_observed_at': known})
            if label == 'current':
                with pytest.raises(ReferenceUnavailable, match='INCOMPLETE_REFERENCE'):
                    DemoInstanceHost._references(host, declarations, bar, at=now, historical=True)
        selected = DemoInstanceHost._references(host, declarations, bar, at=now, historical=True)
        forecast = selected['B']['observations']['funding_forecast']
        assert forecast['effective_at'] == start + timedelta(hours=8)
        assert forecast['observed_at'] == now
        assert forecast['payload']['exchange_observed_at'] == start


@pytest.mark.parametrize('decision_seconds', [0, 3, 6])
def test_supplemental_warmup_is_complete_bounded_and_replays_frozen_chunks(monkeypatch, decision_seconds):
    clock = [0]
    monkeypatch.setattr(
        'factorlab.integrations.binance_futures_trading.demo_history_warmup.monotonic',
        lambda: clock[0])
    from factorlab.integrations.binance_futures_trading.demo_strategy_context import DemoStrategyContext
    from factorlab.trading.storage import decode
    import json
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    now = start + timedelta(hours=2, seconds=5)
    declaration = spec('target_weights', symbols=['A'],
        data=dict(data_types=['closed_bar', 'funding_forecast', 'funding_settlement'],
                  history_limit=1, historical_observations=True, warmup_bars=2, warmup_batch_bars=2),
        schedule=dict(kind='interval', interval_seconds=3600))
    binding = dict(market=declaration.market, account_id=declaration.account_id, instance_id='one',
                   allocation_id='allocation', strategy_id=declaration.strategy_id)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
        crash = [False]
        @contextmanager
        def transaction():
            if crash[0]:
                crash[0] = False
                raise OSError('crash after decision before batch progress')
            with db:
                yield
        store = SimpleNamespace(db=db, transaction=transaction)
        context = DemoStrategyContext(store)
        expected = {}
        for kind, count in [('funding_forecast', 7), ('funding_settlement', 5)]:
            expected[kind] = [str(index) for index in range(count)]
            for index in range(count):
                context.observe('A', kind, event_id=str(index),
                    observed_at=start + timedelta(minutes=30) if kind == 'funding_forecast' else now,
                    effective_at=start + timedelta(minutes=30), source=SOURCE, payload={'id': str(index)})
            for index in range(30):
                context.observe('A', kind, event_id='outside' + str(index), observed_at=now,
                    effective_at=start, source=SOURCE, payload={'id': 'outside'})
        for index in range(2):
            opened = start + timedelta(hours=index)
            bar = ClosedBar('A', opened, opened + timedelta(hours=1), D(10), D(10), D(10),
                            D(10), D(1), 3600, SOURCE)
            db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
                       ('A', 3600, bar.closed_at.isoformat(), dumps(asdict(bar))))
        db.commit()
        committed, received, attempts = {}, {kind: [] for kind in expected}, []
        def deliver(_, value):
            validate_event(value, declaration)
            attempts.append(value)
            clock[0] += decision_seconds
            event_id = value['event_id']
            if event_id in committed:
                assert value == committed[event_id]
                return {}
            with db:
                db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',
                           ('one', 'p', event_id, dumps(value)))
            committed[event_id] = value
            for kind, entries in value['symbols']['A']['history'].items():
                assert len(entries) <= 2
                if kind in received:
                    received[kind].extend(entry['payload']['id'] for entry in entries)
            if len(committed) == 1:
                crash[0] = True
            return {}
        runtime = SimpleNamespace(package_id='p', strategy=SimpleNamespace(spec=declaration),
                                  store=SimpleNamespace(binding=lambda: binding))
        host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(store=store)),
            context=context, session=SimpleNamespace(_now=lambda: now, status=lambda: {}),
            instance_status={}, _allocation=lambda *_: {}, deliver=deliver)
        warmup = DemoHistoryWarmup(host)
        warmup.funding_ready.add('A')
        with pytest.raises(OSError, match='before batch progress'):
            warmup.step('one', runtime)
        assert db.execute('SELECT cursor_at FROM demo_history_warmup').fetchone()[0] == start.isoformat()
        frozen = decode(json.loads(db.execute('SELECT payload FROM demo_instance_inputs').fetchone()[0]))
        for rowid, raw in db.execute("SELECT rowid,payload FROM demo_strategy_observations WHERE kind='funding_forecast'").fetchall():
            changed = decode(json.loads(raw))
            changed['payload']['enriched'] = True
            db.execute('UPDATE demo_strategy_observations SET payload=? WHERE rowid=?', (dumps(changed), rowid))
        context.observe('A', 'funding_forecast', event_id='late', observed_at=now,
            effective_at=start + timedelta(minutes=30), source=SOURCE, payload={'id': 'late'})
        warmup = DemoHistoryWarmup(host)
        warmup.funding_ready.add('A')
        progress = db.execute('SELECT stream_index,after_rowid FROM demo_history_warmup_batches').fetchone()
        rejected = []
        host.deliver = lambda _, value: rejected.append(value)
        warmup.step('one', runtime)
        assert len(rejected) == 1
        assert db.execute('SELECT stream_index,after_rowid FROM demo_history_warmup_batches').fetchone() == progress
        host.deliver = deliver
        for _ in range(12):
            if warmup.ready('one', runtime):
                break
            before = len(attempts)
            warmup.step('one', runtime)
            if decision_seconds:
                assert len(attempts) - before <= (5 + decision_seconds - 1) // decision_seconds
        assert warmup.ready('one', runtime)
        assert attempts[0] == attempts[1] == frozen
        assert received == expected
        assert len(committed) == 8
        assert list(committed.values())[-1]['data_type'] == 'closed_bar'
        assert db.execute('SELECT count(*) FROM demo_history_warmup_batches').fetchone()[0] == 0


def test_long_recovery_keeps_the_first_unprocessed_bar():
    from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    now = start + timedelta(hours=11, seconds=5)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
        declaration = SimpleNamespace(symbols=['A'], schedule={'interval_seconds': 3600},
            data=dict(warmup_bars=3, warmup_batch_bars=2, data_types=['closed_bar']))
        runtime = SimpleNamespace(package_id='p', strategy=SimpleNamespace(spec=declaration),
            store=SimpleNamespace(binding=lambda: {}))
        delivered = []
        host = SimpleNamespace(owner=SimpleNamespace(instances={'one': (runtime, None)},
            execution=SimpleNamespace(store=SimpleNamespace(db=db, transaction=lambda: db))),
            session=SimpleNamespace(_now=lambda: now, status=lambda: {}), instance_status={},
            _allocation=lambda *_: {}, deliver=lambda _, value: delivered.append(value) or {})
        warmup = DemoHistoryWarmup(host)
        db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?,?)',
            ('one', 'p', (start - timedelta(hours=3)).isoformat(), start.isoformat(), start.isoformat()))
        for index in range(11):
            opened = start + timedelta(hours=index)
            bar = ClosedBar('A', opened, opened + timedelta(hours=1), D(10), D(10), D(10),
                            D(10), D(1), 3600, SOURCE)
            db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
                       ('A', 3600, bar.closed_at.isoformat(), dumps(asdict(bar))))
        db.commit()
        declaration.data['references'] = {'B': {'closed_bar': {'history_limit': 2}}}
        windows = DemoInstanceHost._warmup_bar_windows(host)
        assert windows[('A', 3600)] == [(start, start + timedelta(hours=10))]
        assert windows[('B', 3600)] == [
            (start - timedelta(hours=1), start + timedelta(hours=10))]
        declaration.data.pop('references')
        warmup.step('one', runtime)
        bars = delivered[0]['symbols']['A']['history']['closed_bar']
        assert [value['effective_at'] for value in bars] == [
            start + timedelta(hours=1), start + timedelta(hours=2)]
        db.execute('DELETE FROM demo_instance_bars WHERE closed_at=?',
                   ((start + timedelta(hours=3)).isoformat(),))
        after, count = DemoInstanceHost._bar_request(host, 'A', 3600, bar, 3,
            require_full=True, windows=DemoInstanceHost._warmup_bar_windows(host)[('A', 3600)])
        assert after == round((start + timedelta(hours=2)).timestamp() * 1000)
        assert count == 1
        declaration.data['references'] = {'B': {'closed_bar': {'history_limit': 2}}}
        from factorlab.strategies.events import StrategyInputUnavailable
        def unavailable(*_, **__):
            raise StrategyInputUnavailable('INCOMPLETE_REFERENCE:B:closed_bar')
        host._references = unavailable
        db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
            ('A', 3600, (start + timedelta(hours=3)).isoformat(),
             dumps(asdict(ClosedBar('A', start + timedelta(hours=2), start + timedelta(hours=3),
                 D(10), D(10), D(10), D(10), D(1), 3600, SOURCE)))))
        warmup.step('one', runtime)
        assert host.instance_status['one'] == dict(
            state='WAITING_DATA', reason='INCOMPLETE_REFERENCE:B:closed_bar')
        assert len(delivered) == 1
        assert db.execute('SELECT cursor_at FROM demo_history_warmup').fetchone()[0] == (
            start + timedelta(hours=2)).isoformat()


@pytest.mark.parametrize('fields,kinds,valid', [
    (['quote_volume'], ['closed_bar'], True),
    ([], ['funding_settlement'], True),
    (['quote_volume'], ['funding_settlement'], False),
    (['quote_volume', 'quote_volume'], ['closed_bar'], False),
    (['volume'], ['closed_bar'], False),
    ('quote_volume', ['closed_bar'], False),
    (None, ['closed_bar'], False),
])
def test_required_bar_field_declaration(fields, kinds, valid):
    from factorlab.strategies.protocol import _validate_inputs
    data = dict(data_types=kinds, history_limit=1, historical_observations=True,
                required_bar_fields=fields)
    if valid:
        _validate_inputs(data, ['A'])
    else:
        with pytest.raises(ValueError, match='invalid required bar fields'):
            _validate_inputs(data, ['A'])


@pytest.mark.parametrize('frozen,nullable,confirmed', [
    (False, False, False), (True, False, False),
    (False, True, False), (False, True, True), (False, False, True)])
def test_required_bar_fields_gate_new_inputs_but_preserve_frozen_batch(frozen, nullable, confirmed):
    now = datetime(2026, 12, 1, 12, 0, 5, tzinfo=timezone.utc)
    end = now.replace(second=0)
    start = end - timedelta(hours=1)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
        declaration = SimpleNamespace(symbols=['A'], schedule={'interval_seconds': 3600},
            data=dict(warmup_bars=1, warmup_batch_bars=1, data_types=['closed_bar'],
                      required_bar_fields=['quote_volume']))
        if nullable:
            declaration.data['historical_nullable_bar_fields'] = ['quote_volume']
        runtime = SimpleNamespace(package_id='replacement', strategy=SimpleNamespace(spec=declaration),
            store=SimpleNamespace(binding=lambda: {}))
        delivered = []
        host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(
            store=SimpleNamespace(db=db, transaction=lambda: db))),
            session=SimpleNamespace(_now=lambda: now, status=lambda: {}), instance_status={},
            _allocation=lambda *_: {}, deliver=lambda _, event: delivered.append(event) or {},
            historical_bar_field_unavailable=lambda *_: confirmed)
        warmup = DemoHistoryWarmup(host)
        bar = asdict(ClosedBar('A', start, end, D(10), D(10), D(10), D(10), D(1), 3600, SOURCE))
        bar.pop('quote_volume')
        db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)', ('A', 3600, end.isoformat(), dumps(bar)))
        event = dict(event_id='original-frozen-identity', event_time=now, historical=True,
                     data_type='closed_bar', symbols={'A': {'history': {'closed_bar': [bar]}}})
        if frozen:
            db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?,?)',
                ('one', 'original', start.isoformat(), end.isoformat(), start.isoformat()))
            db.execute('INSERT INTO demo_history_warmup_batches VALUES(?,?,?,?,?,?,?)',
                ('one', 'original', event['event_id'], dumps(event), 73, 0, 0))
            warmup.preserve_compatible_progress('one', 'original', 'replacement')
            warmup.preserve_compatible_progress('one', 'original', 'replacement')
        warmup.step('one', runtime)
        if frozen:
            assert delivered == [event]
            assert warmup.ready('one', runtime)
            warmup.preserve_compatible_progress('one', 'original', 'replacement')
            assert db.execute('SELECT package_id,event_id,max_rowid FROM demo_history_warmup_batches').fetchall() == [
                ('original', event['event_id'], 73)]
            assert db.execute('SELECT cursor_at FROM demo_history_warmup WHERE package_id=?',
                              ('original',)).fetchone() == (start.isoformat(),)
        elif nullable and confirmed:
            assert len(delivered) == 1
            assert delivered[0]['historical'] is True
            observed = delivered[0]['symbols']['A']['history']['closed_bar'][0]
            assert observed['payload'] == bar
            assert observed['payload'].get('quote_volume') is None
            assert warmup.ready('one', runtime)
        else:
            assert delivered == []
            if confirmed:
                assert host.instance_status['one'] == dict(
                    state='BLOCKED', reason='WARMUP_BAR_FIELDS_UNAVAILABLE',
                    symbol='A', fields=['quote_volume'])
                warmup.step('one', runtime)
                assert delivered == []
                assert host.instance_status['one']['reason'] == 'WARMUP_BAR_FIELDS_UNAVAILABLE'
            else:
                assert host.instance_status['one']['reason'] == 'WARMUP_BAR_FIELDS_PENDING'
            assert not warmup.ready('one', runtime)
            if confirmed:
                bar['quote_volume'] = D(10)
                db.execute('UPDATE demo_instance_bars SET payload=?', (dumps(bar),))
                warmup.step('one', runtime)
                assert len(delivered) == 1
                assert warmup.ready('one', runtime)
                assert host.instance_status['one']['state'] != 'BLOCKED'


def test_bar_field_acquisition_attempt_is_durable_and_payload_specific(tmp_path):
    from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
    path = tmp_path / 'bars.sqlite3'
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = start + timedelta(hours=2)
    for restart in (False, True):
        with sqlite3.connect(path) as db:
            if not restart:
                db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
                db.execute('CREATE TABLE attempts(receipt PRIMARY KEY)')
                for index in range(2):
                    closed = start + timedelta(hours=index + 1)
                    db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
                        ('A', 3600, closed.isoformat(), dumps({'close': D(10), 'closed_at': closed})))
            store = SimpleNamespace(db=db, event_payload=lambda receipt:
                db.execute('SELECT receipt FROM attempts WHERE receipt=?', (receipt,)).fetchone())
            host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(store=store)),
                                   _completed_bar_field_scans={})
            request = DemoInstanceHost._bar_field_request(host, 'A', 3600, ['quote_volume'], [(start, end)])
            if not restart:
                assert request[:2] == (round(start.timestamp() * 1000), 2)
                db.executemany('INSERT INTO attempts VALUES(?)', [(receipt,) for receipt in request[2]])
            if restart:
                assert request is None
                assert DemoInstanceHost._bar_field_request(host, 'A', 3600, ['quote_volume'], [(start, end)]) is None
                db.execute('UPDATE demo_instance_bars SET payload=? WHERE closed_at=?',
                    (dumps({'close': D(11)}), end.isoformat()))
                revised = DemoInstanceHost._bar_field_request(host, 'A', 3600, ['quote_volume'], [(start, end)])
                assert revised[:2] == (round((end - timedelta(hours=1)).timestamp()*1000), 1)
                db.execute('UPDATE demo_instance_bars SET payload=?', (dumps({'close': D(11), 'quote_volume': D(100)}),))
                assert DemoInstanceHost._bar_field_request(host, 'A', 3600, ['quote_volume'], [(start, end)]) is None


def test_30_symbol_warmup_is_bounded_causal_and_resumable(tmp_path):
    now = datetime(2026, 12, 1, 12, 0, 5, tzinfo=timezone.utc)
    end = now.replace(second=0)
    start = end - timedelta(hours=1440)
    symbols = [f'ASSET{i}USDT' for i in range(30)]
    declaration = spec('target_weights', symbols=symbols,
        data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=True,
                  warmup_bars=1440, warmup_batch_bars=24),
        schedule=dict(kind='interval', interval_seconds=3600))
    db = sqlite3.connect(tmp_path / 'shared.sqlite3')
    db.execute('CREATE TABLE demo_instance_bars (symbol TEXT, interval_seconds INTEGER, closed_at TEXT, payload TEXT, '
               'PRIMARY KEY(symbol,interval_seconds,closed_at))')
    db.execute('CREATE TABLE demo_instance_inputs (instance_id TEXT, package_id TEXT, event_id TEXT, payload TEXT)')
    rows = []
    for symbol in symbols:
        for i in range(1440):
            opened = start + timedelta(hours=i)
            bar = ClosedBar(symbol, opened, opened + timedelta(hours=1), D(10), D(12), D(9),
                D(11), D(3), 3600, SOURCE, quote_volume=D('31.25'), available_at=now,
                received_at=now, exchange_closed_at=opened + timedelta(hours=1, milliseconds=-1))
            rows.append((symbol, 3600, bar.closed_at.isoformat(), dumps(asdict(bar))))
    db.executemany('INSERT INTO demo_instance_bars VALUES(?,?,?,?)', rows)
    db.commit()
    del rows

    @contextmanager
    def transaction():
        with db:
            yield

    binding = dict(market=declaration.market, account_id=declaration.account_id, instance_id='one',
                   allocation_id='allocation', strategy_id=declaration.strategy_id)
    runtime = SimpleNamespace(package_id='version', strategy=SimpleNamespace(spec=declaration),
                              store=SimpleNamespace(binding=lambda: binding))
    received = {symbol: [] for symbol in symbols}
    sizes = []
    def deliver(instance, value):
        validate_event(value, declaration)
        assert value['historical'] is True
        sizes.append(len(dumps(value).encode()))
        for symbol, context in value['symbols'].items():
            observations = context['history']['closed_bar']
            assert len(observations) <= 24
            for observation in observations:
                assert observation['observed_at'] == now <= value['event_time']
                assert observation['payload']['quote_volume'] == D('31.25')
                received[symbol].append(observation['effective_at'])
        return {'decision': {'targets': {}}}
    host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(
        store=SimpleNamespace(db=db, transaction=transaction))), session=SimpleNamespace(_now=lambda: now, status=lambda: {}),
        instance_status={}, _allocation=lambda *_: {}, deliver=deliver)
    try:
        warmup = DemoHistoryWarmup(host)
        assert not warmup.ready('one', runtime)
        for index in range(60):
            if index == 30:
                warmup = DemoHistoryWarmup(host)
            warmup.step('one', runtime)
        assert warmup.ready('one', runtime)
        warmup.step('one', runtime)
        assert len(sizes) == 60
        assert max(sizes) < 4 * 1024 * 1024
        for values in received.values():
            assert len(values) == 1440
            assert values == [start + timedelta(hours=i + 1) for i in range(1440)]
        now += timedelta(hours=3)
        for symbol in symbols:
            for i in range(3):
                opened = end + timedelta(hours=i)
                bar = ClosedBar(symbol, opened, opened + timedelta(hours=1), D(10), D(12), D(9),
                    D(11), D(3), 3600, SOURCE, quote_volume=D('31.25'), available_at=now,
                    received_at=now, exchange_closed_at=opened + timedelta(hours=1, milliseconds=-1))
                db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
                    (symbol, 3600, bar.closed_at.isoformat(), dumps(asdict(bar))))
        db.commit()
        assert not warmup.ready('one', runtime)
        warmup.step('one', runtime)
        assert warmup.ready('one', runtime)
        assert len(sizes) == 61
        assert all(len(values) == 1442 for values in received.values())
        warmup.acknowledge_live('one', runtime, end + timedelta(hours=3))
        assert warmup.ready('one', runtime)
    finally:
        db.close()
