"""Installed Workers, durable host inputs and warmup survive a lost progress commit."""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.loader import LoadedStrategy
from factorlab.trading.storage import PaperStore, decode, dumps
from factorlab.trading.strategy import ClosedBar
from test_p16_history_warmup import package
from test_strategy_management_v2 import activate, event, Execution


def test_installed_warmup_reopen_keeps_frozen_decision_and_other_instance_then_goes_live(tmp_path):
    manifest, release = package(tmp_path, warmup_bars=2)
    deployment_path, controller_path = tmp_path / 'deployment.sqlite3', tmp_path / 'controller.sqlite3'
    deployment = DeploymentStore(deployment_path)
    view, strategy, _, _ = activate(deployment, manifest, release, 'one')
    sibling, sibling_strategy, _, _ = activate(deployment, manifest, release, 'two')
    execution, sibling_execution = Execution(), Execution()
    clock = [datetime(2026, 12, 1, 12, 0, 5, tzinfo=timezone.utc)]
    end = clock[0].replace(second=0)
    controller = PaperStore(controller_path)
    controller.db.executescript(
        'CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload);'
        'CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload);'
        'CREATE TABLE demo_instance_outbox(payload,completed);')
    with controller.transaction():
        for symbol in strategy.spec.symbols:
            for index in range(2):
                opened = end - timedelta(minutes=2-index)
                bar = ClosedBar(symbol, opened, opened + timedelta(minutes=1),
                    *[Decimal(1)] * 5, 60, SOURCE)
                payload = asdict(bar)
                # Both old omitted fields and explicit nullable fields reach the Worker.
                if index == 0:
                    payload.pop('quote_volume')
                controller.db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
                    (symbol, 60, bar.closed_at.isoformat(), dumps(payload)))
    failed_progress = [False]
    real_transaction = controller.transaction

    @contextmanager
    def interrupted_transaction():
        if failed_progress[0]:
            failed_progress[0] = False
            raise OSError('lost warmup progress commit')
        with real_transaction():
            yield

    controller.transaction = interrupted_transaction

    def host_for(store, runtime):
        host = object.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(execution=SimpleNamespace(store=store),
            instances={'one': (runtime, None)}, before_decision=lambda *_, **__: True)
        host.session = SimpleNamespace(_now=lambda: clock[0], status=lambda: {'reconciled': True})
        host.instance_status = {}
        host.dispatch_gate = lambda _: None
        host._allocation = lambda *_: {'currency': 'USD', 'amount': Decimal(1000)}
        return host

    runtime = InstanceDecisionRuntime(strategy, view, execution, allocation={'currency': 'USD'})
    host = host_for(controller, runtime)
    original_deliver = host.deliver

    def interrupt_after_decision(instance, value):
        receipt = original_deliver(instance, value)
        failed_progress[0] = True
        return receipt

    host.deliver = interrupt_after_decision
    warmup = DemoHistoryWarmup(host)
    try:
        with pytest.raises(OSError, match='lost warmup progress'):
            warmup.step('one', runtime)
        assert view.checkpoint() == {'count': 1}
        assert execution.calls == 0
        cursor = controller.db.execute('SELECT start_at,end_at,cursor_at FROM demo_history_warmup').fetchone()
        assert cursor[0] == cursor[2] and cursor[2] != cursor[1]
        frozen_raw = controller.db.execute('SELECT payload FROM demo_instance_inputs').fetchone()[0]
        frozen = decode(json.loads(frozen_raw))
        assert frozen['historical'] is True
        assert frozen['symbols']['AAPL']['history']['closed_bar'][0]['payload'].get('quote_volume') is None
        assert frozen['symbols']['AAPL']['history']['closed_bar'][1]['payload']['quote_volume'] is None
        sibling_runtime = InstanceDecisionRuntime(sibling_strategy, sibling, sibling_execution,
            allocation={'currency': 'USD'})
        sibling_runtime.decide(event('two'))
        assert sibling.checkpoint() == {'count': 1}
        assert sibling_execution.calls == 1
        # Later acquisition cannot replace the input already frozen by the host.
        with controller.transaction():
            for rowid, raw in controller.db.execute('SELECT rowid,payload FROM demo_instance_bars').fetchall():
                revised = decode(json.loads(raw))
                revised['quote_volume'] = Decimal(100)
                controller.db.execute('UPDATE demo_instance_bars SET payload=? WHERE rowid=?',
                    (dumps(revised), rowid))
    finally:
        view.close()
        sibling.close()
        deployment.close()
        controller.close()

    deployment = DeploymentStore(deployment_path)
    view, sibling = deployment.for_instance('one'), deployment.for_instance('two')
    controller = PaperStore(controller_path)
    try:
        strategy = LoadedStrategy.from_strategy_package(release, trusted=True)
        runtime = InstanceDecisionRuntime(strategy, view, execution, allocation={'currency': 'USD'})
        runtime.recover()
        host = host_for(controller, runtime)
        warmup = DemoHistoryWarmup(host)
        warmup.step('one', runtime)
        assert warmup.ready('one', runtime)
        assert view.checkpoint() == {'count': 1}
        assert execution.calls == 0
        assert sibling.checkpoint() == {'count': 1}
        assert controller.db.execute('SELECT payload FROM demo_instance_inputs').fetchone()[0] == frozen_raw
        assert controller.db.execute('SELECT start_at,end_at,cursor_at FROM demo_history_warmup').fetchone() == (
            cursor[0], cursor[1], cursor[1])
        clock[0] += timedelta(minutes=1)
        symbols = {}
        for symbol in strategy.spec.symbols:
            bar = ClosedBar(symbol, end, end + timedelta(minutes=1),
                *[Decimal(1)] * 5, 60, SOURCE, quote_volume=Decimal(100))
            observation = dict(observed_at=clock[0], effective_at=bar.closed_at,
                source=SOURCE, payload=asdict(bar))
            symbols[symbol] = dict(watermark=bar.closed_at.isoformat(),
                observations={'closed_bar': observation}, history={'closed_bar': [observation]})
        live = dict(frozen, historical=False, event_id='live-after-restart',
            event_time=clock[0], symbols=symbols)
        receipt = host.deliver('one', live)
        warmup.acknowledge_live('one', runtime, clock[0].replace(second=0))
        assert receipt['decision']['state'] == {'count': 2}
        assert execution.calls == 1
        assert host.deliver('one', live) == receipt
        assert execution.calls == 1
        assert sibling.checkpoint() == {'count': 1}
        assert warmup.ready('one', runtime)
    finally:
        view.close()
        sibling.close()
        deployment.close()
        controller.close()
