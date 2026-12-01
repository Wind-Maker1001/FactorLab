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


def package(tmp_path, *, actions=False, echo_bar=False):
    declaration = spec('target_weights',
        data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=True,
                  warmup_bars=1440, warmup_batch_bars=24))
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
