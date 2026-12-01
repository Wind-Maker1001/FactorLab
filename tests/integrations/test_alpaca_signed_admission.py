"""Signed V2 admission through the production Alpaca execution adapter."""
from contextlib import ExitStack, closing
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path

import pandas as pd
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.strategy_assets import StrategyAssets, StrategyAssetIneligible
from factorlab.integrations.alpaca.strategy_execution import AlpacaDecisionExecution
from factorlab.strategies.v69_runtime import V69AlpacaStrategy
from test_alpaca_signed_execution import NOW, setup_engine
from examples.alpaca_long_short.strategy import LongShortPortfolio
from factorlab.integrations.alpaca.market_data.inputs import InstrumentQuote, normalize_bars
from factorlab.integrations.alpaca.strategy_data import StrategyData
from factorlab.integrations.alpaca.strategy_deployment import AlpacaDeployment
from factorlab.integrations.alpaca.strategy_runtime import AlpacaInstance
from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentController, DeploymentStore
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import build_package, install_package
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
from test_alpaca_scheduling import calendar


def test_bounded_instance_preparation_preserves_existing_registration(tmp_path, monkeypatch):
    import json
    from tools import p11_01_prepare_instance as preparation

    original = dict(binding=dict(account_id='paper', instance_id='existing'),
                    funding=dict(capital='100', initial_cash='100'))
    configuration = tmp_path / 'original.json'
    configuration.write_text(json.dumps(dict(instances=[original],
        releases=str(tmp_path / 'releases'), trusted_python=True,
        capital_policy=dict(currency='USD', budget='100000', fee_rate='0'))))
    monkeypatch.setattr(preparation, 'command_result', lambda store, account, command:
        dict(status='COMPLETE', data=dict(applied=D(100 if command.endswith('100') else 80))))
    result = preparation.prepare(tmp_path, configuration, Path(__file__).parents[2], 'a' * 40)
    prepared = json.loads(Path(result['configuration']).read_text())
    assert prepared['instances'][0] == original
    assert prepared['instances'][1]['funding'] == dict(capital='20', initial_cash='20')
    assert prepared['capital_policy']['budget'] == '100000'
    with closing(DeploymentStore(tmp_path / 'deployments.sqlite3')) as deployments:
        with closing(deployments.for_instance(result['instance_id'])) as view:
            assert view.pending()['new'] == result['package_id']


def test_real_signed_package_instance_tick_and_restart_do_not_duplicate_short(tmp_path, monkeypatch):
    now = NOW + timedelta(minutes=1)
    monkeypatch.setattr('test_alpaca_signed_execution.NOW', now)
    parameters = dict(account_id='paper', targets={'SPY': '-.5'}, capital='1000')
    declaration = LongShortPortfolio(**parameters).describe()
    data = asdict(declaration)
    requirements = {key: data[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '1000'
    source = Path(__file__).parents[2] / 'examples' / 'alpaca_long_short'
    archive = tmp_path / 'signed.zip'
    manifest = build_package(source, dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
        strategy_id=declaration.strategy_id, strategy_version='1', market=declaration.market,
        account_id='paper', symbols=declaration.symbols, execution_mode='target_weights',
        requirements=requirements, code_commit='a' * 40, entrypoint='strategy:LongShortPortfolio',
        files={'strategy.py': ''}, configuration=parameters, dependencies=[],
        evidence={'offline': True}, migration='wait_flat'), archive)
    release, _ = install_package(archive, tmp_path / 'releases')
    binding = dict(market=declaration.market, account_id='paper', strategy_id=declaration.strategy_id,
                   instance_id='alpha', allocation_id='alpha-usd')
    broker, initial_store, _ = setup_engine(tmp_path)
    initial_store.db.execute('UPDATE capital_instances SET logical_strategy=? WHERE account=? AND strategy=?',
                             (declaration.strategy_id, 'paper', 'alpha'))
    initial_store.db.commit()
    initial_store.close()
    broker.recover = broker.read_account
    cal = calendar()

    def history(instrument, *args, **kwargs):
        rows = [dict(t=stamp.isoformat(), o=10, h=10, l=10, c=10, v=100)
                for stamp in pd.date_range('2026-11-24T14:30:00Z', periods=31, freq='min')]
        return normalize_bars(rows, instrument, calendar=cal, timeframe=kwargs['timeframe'],
                              received_at=now, feed='iex')

    def refresh(instruments, **kwargs):
        return {i.instrument_id: InstrumentQuote(i, D(10), D(10), pd.Timestamp(now),
            pd.Timestamp(now), 'alpaca', 'iex', pd.Timestamp('2026-11-24'),
            tuple(pd.Timestamp(t) for t in kwargs['decision_window']), ()) for i in instruments}

    service = SimpleNamespace(calendar=cal, history=history, refresh_quotes=refresh)
    for iteration in range(2):
        with ExitStack() as stack:
            store = stack.enter_context(closing(PortfolioStore(tmp_path / 'portfolio.sqlite3')))
            executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: now)
            _, assets, _, _, _ = admission(broker, store, executor)
            runner = SimpleNamespace(store=store, executor=executor, adapter=broker,
                report=lambda identity: executor.report(identity, official_equity=D(10000)),
                run_once=lambda identity, quotes, rules: executor.run_once(identity,
                    equity=D(10000), quotes=quotes(), rules=rules, now=now))
            deployments = stack.enter_context(closing(DeploymentStore(tmp_path / 'deployments.sqlite3')))
            deployments.register_instance(binding)
            view = stack.enter_context(closing(deployments.for_instance('alpha')))
            if iteration == 0:
                promotion = dict(schema='FACTORLAB_CHAMPION_PROMOTION_V2', binding=binding,
                    selection_id='offline', decision='PROMOTE', qualified=True, strictly_better=True,
                    expected_active=None, package_id=manifest['package_id'], evidence=manifest['evidence'])
                view.request(manifest, promotion)
            strategy = LoadedStrategy.from_strategy_package(release, trusted=True)
            instance = AlpacaInstance(tmp_path, binding, manifest['package_id'], strategy.spec,
                None, runner, StrategyData(assets, clock=lambda: now), clock=lambda: now)
            deployment = AlpacaDeployment(instance, view, boot_id='signed-' + str(iteration))
            assert DeploymentController(view, deployment, load_strategy=lambda _: strategy).step()['active'] == manifest['package_id']
            allocation = dict(currency='USD', capital=D(1000))
            execution = AlpacaDecisionExecution(executor, assets, strategy.spec, binding,
                                               allocation, clock=lambda: now)
            instance.runtime = InstanceDecisionRuntime(strategy, view, execution, allocation=allocation)
            for _ in range(3):
                instance.tick(service, now, broker.read_account())
            assert instance.state['state'] == 'RUNNING'
            assert store.holdings('paper', 'alpha') == {'SPY': D(-50)}
            assert len(broker.posts) == 1
            assert view.checkpoint() == {'events': 1}
            assert len(list((tmp_path / 'events').glob('*.json'))) == 1


def test_paper_lifecycle_advances_only_after_confirmed_owned_positions():
    from examples.alpaca_long_short.strategy import PaperLifecycle
    strategy = PaperLifecycle('paper', '20')
    state = {}
    def decide(quantity, cash):
        nonlocal state
        event = dict(allocation=dict(positions={'F': D(quantity)}, cash=D(cash)),
                     account=dict(cash=D('100000')))
        output = strategy.decide(event, state).validate(strategy.describe())
        state = output.state
        return output.targets['F']
    assert decide('0', '20') == D('-.7')
    assert decide('0', '20') == D('-.7')
    assert decide('-1', '33') == D(0)
    assert decide('-1', '33') == D(0)
    assert decide('0', '20') == D('1.5')
    assert decide('0', '20') == D('1.5')
    assert decide('2', '-6') == D(0)
    assert state['leveraged_sleeve_cash'] == '-6'
    assert state['official_cash'] == '100000'
    assert decide('0', '20') == D(0)
    assert state['phase'] == 'DONE'
    assert decide('0', '20') == D(0)


def test_lifecycle_worker_restart_uses_persisted_json_checkpoint(tmp_path):
    import json
    source = Path(__file__).resolve().parents[2] / 'examples/alpaca_long_short/strategy.py'
    checkpoint_path = tmp_path / 'checkpoint.json'
    from factorlab.strategies.protocol import V2
    event = dict(protocol=V2, event_id='bar:4', event_time=NOW, data_type='closed_bar',
                 binding=dict(market='ALPACA_US_EQUITY', account_id='paper',
                              strategy_id='alpaca-paper-lifecycle', instance_id='lifecycle',
                              allocation_id='lifecycle-usd'),
                 symbols={'F': dict(watermark='bar:4', observations={}, history={})},
                 allocation=dict(positions={'F': D(2)}, cash=D('-4.37')),
                 account=dict(cash=D('95586.94')))
    with closing(LoadedStrategy(source, trusted=True, class_name='PaperLifecycle',
                               version='1', parameters={'account_id': 'paper', 'capital': '20'})) as worker:
        decision = worker.decide(event, {'events': 3, 'phase': 'LONG'})
        checkpoint_path.write_text(json.dumps(decision.state))
        assert decision.targets == {'F': D(0)}
    with closing(LoadedStrategy(source, trusted=True, class_name='PaperLifecycle',
                               version='1', parameters={'account_id': 'paper', 'capital': '20'})) as restarted:
        checkpoint = json.loads(checkpoint_path.read_text())
        assert D(checkpoint['leveraged_sleeve_cash']) == D('-4.37')
        assert D(checkpoint['official_cash']) == D('95586.94')
        waiting = restarted.decide(event, checkpoint)
        assert waiting.state['phase'] == 'FLAT'
        event['allocation']['positions']['F'] = D(0)
        done = restarted.decide(event, waiting.state)
        assert done.state['phase'] == 'DONE'
        assert done.targets == {'F': D(0)}


@pytest.mark.parametrize('official_cash', [None, D('95586.940000000000000000001')])
def test_lifecycle_long_checkpoint_preserves_exact_cash_across_json_restart(official_cash):
    import json
    from examples.alpaca_long_short.strategy import PaperLifecycle
    strategy = PaperLifecycle('paper', '20')
    cash = D('-4.370000000000000000001')
    event = dict(allocation=dict(positions={'F': D(2)}, cash=cash),
                 account=dict(cash=official_cash))
    decision = strategy.decide(event, dict(events=3, phase='LONG')).validate(strategy.describe())
    checkpoint = json.loads(json.dumps(decision.state, allow_nan=False))
    assert checkpoint['phase'] == 'FLAT'
    assert checkpoint['events'] == 4
    assert D(checkpoint['leveraged_sleeve_cash']) == cash
    assert (checkpoint['official_cash'] is None if official_cash is None
            else D(checkpoint['official_cash']) == official_cash)
    assert decision.targets == {'F': D(0)}
    restarted = PaperLifecycle('paper', '20')
    waiting = restarted.decide(event, checkpoint).validate(restarted.describe())
    assert waiting.state['phase'] == 'FLAT'
    assert waiting.targets == {'F': D(0)}
    event['allocation']['positions']['F'] = D(0)
    done = restarted.decide(event, waiting.state).validate(restarted.describe())
    assert done.state['phase'] == 'DONE'
    assert done.targets == {'F': D(0)}
    assert done.state['leveraged_sleeve_cash'] == checkpoint['leveraged_sleeve_cash']


def admission(broker, store, executor, *, shorting=True, fractional=False, details=None, asset=None):
    broker.read_account_details = lambda: SimpleNamespace(**dict(
        dict(account_id='paper', status='ACTIVE', equity=D(10000), multiplier=D(2),
             shorting_enabled=True, trading_blocked=False, account_blocked=False,
             trade_suspended_by_user=False), **(details or {})))
    broker.read_asset = lambda symbol: dict(
        dict(id='official-' + symbol, symbol=symbol, **{'class': 'us_equity'},
             status='active', tradable=True, fractionable=True, marginable=True,
             shortable=True, easy_to_borrow=True, maintenance_margin_requirement='30'),
        **(asset or {}))
    original = V69AlpacaStrategy('paper').describe()
    spec = replace(original, strategy_id='alpha', execution=dict(original.execution,
        shorting=shorting, fractional_quantities=fractional))
    binding = dict(market=spec.market, account_id='paper', strategy_id=spec.strategy_id,
                   instance_id='alpha', allocation_id='alpha-usd')
    allocation = dict(currency='USD', capital=D(1000))
    assets = StrategyAssets(broker, store, clock=lambda: NOW, capital_policy=store.capital_policy)
    adapter = AlpacaDecisionExecution(executor, assets, spec, binding, allocation, clock=lambda: NOW)
    return adapter, assets, spec, binding, allocation


@pytest.mark.parametrize('margin', [False, True])
def test_signed_v2_adapter_admission_requires_explicit_margin_policy(tmp_path, margin):
    broker, store, executor = setup_engine(tmp_path, margin=margin)
    try:
        adapter, assets, spec, binding, allocation = admission(broker, store, executor)
        if margin:
            adapter.qualify(spec, binding, allocation)
            assert set(assets.assets) == set(spec.symbols)
            rules = assets.rules(spec.symbols, fractional_quantities=False)
            assert all(rule.quantity_step == D(1) and rule.shortable and rule.marginable
                       and rule.easy_to_borrow for rule in rules.values())
        else:
            with pytest.raises(StrategyAssetIneligible, match='cash-only'):
                adapter.qualify(spec, binding, allocation)
        assert not broker.posts
    finally:
        store.close()


def test_legacy_cash_v2_adapter_remains_admissible_without_margin_policy(tmp_path):
    broker, store, executor = setup_engine(tmp_path, margin=False)
    try:
        adapter, _, spec, binding, allocation = admission(broker, store, executor, shorting=False)
        adapter.qualify(spec, binding, allocation)
        assert store.capital_policy.equity_margin_policy('paper', 'alpha') is None
        assert not broker.posts
    finally:
        store.close()


@pytest.mark.parametrize('changes,reason', [
    ({'details': {'shorting_enabled': False}}, 'account'),
    ({'details': {'multiplier': D(1)}}, 'account'),
    ({'details': {'trading_blocked': True}}, 'account'),
    ({'fractional': True}, 'whole-share'),
    ({'asset': {'marginable': False}}, 'available for shorting'),
    ({'asset': {'shortable': False}}, 'available for shorting'),
    ({'asset': {'easy_to_borrow': False}}, 'available for shorting'),
])
def test_explicit_margin_still_requires_broker_short_capabilities(tmp_path, changes, reason):
    broker, store, executor = setup_engine(tmp_path)
    try:
        adapter, _, spec, binding, allocation = admission(broker, store, executor, **changes)
        with pytest.raises(StrategyAssetIneligible, match=reason):
            adapter.qualify(spec, binding, allocation)
        assert not broker.posts
    finally:
        store.close()
