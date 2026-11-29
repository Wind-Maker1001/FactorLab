"""Direct V2 short reservations use official maintenance inputs and price floors."""
from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.strategy_execution import AlpacaDecisionExecution
from factorlab.strategies.protocol import DecisionV2, decision_payload
from factorlab.strategies.v69_runtime import V69AlpacaStrategy
from factorlab.trading.contracts import OrderIntent, OrderType, Market, Side
from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules, PortfolioExecutor, PortfolioStore
from test_alpaca_signed_execution import NOW, setup_engine


def engine(tmp_path, ceiling):
    broker, store, executor = setup_engine(tmp_path, policy_changes={'max_maintenance_margin': D(ceiling)})
    broker.read_asset = lambda symbol: {'maintenance_margin_requirement': '30'}
    original = broker.read_account
    broker.read_account = lambda: replace(original(),
        positions=tuple(replace(p, mark_price=D(4)) for p in original().positions),
        maintenance_requirements={s: D('.3') for s in broker.positions})
    return broker, store, executor


def direct(executor, side=Side.SELL, quantity=10, event='one'):
    original = V69AlpacaStrategy('paper').describe()
    spec = replace(original, strategy_id='signed-test', symbols=['SPY'], decision_kind='orders',
        execution=dict(original.execution, shorting=True, fractional_quantities=False))
    binding = dict(market=spec.market, account_id='paper', strategy_id=spec.strategy_id,
                   instance_id='alpha', allocation_id='alpha-usd')
    adapter = AlpacaDecisionExecution(executor, SimpleNamespace(), spec, binding, {}, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'SPY', side, OrderType.LIMIT,
                         D(quantity), D(4), 'direct-' + event, time_in_force='DAY')
    receipt = dict(binding=binding, package_id='offline', event_id=event, input_identity='inputs',
        event=dict(binding=binding, allocation={'positions': executor.store.holdings('paper', 'alpha')},
                   context={'execution_session': '2026-11-24'}),
        decision=decision_payload(DecisionV2('orders', orders=(intent,))))
    adapter.execute(receipt)
    return adapter.plan_id(receipt)


def run(executor, identity):
    return executor.run_once(identity, equity=D(10000),
        quotes={'SPY': ExecutionQuote('SPY', D(4), D(4), NOW, NOW, '2026-11-24', 'test')},
        rules={'SPY': InstrumentRules(D(1), D(1), time_in_force='DAY', marginable=True,
            shortable=True, easy_to_borrow=True, maintenance_margin_requirement=D(30))}, now=NOW)


def test_four_dollar_short_requires_forty_not_twelve(tmp_path):
    broker, store, executor = engine(tmp_path, 20)
    try:
        identity = direct(executor)
        result = run(executor, identity)
        assert not broker.posts
        order = store.orders(identity)[0]
        assert order['maintenance_margin_rate'] * D(10) * D(4) == D(40)
        assert 'PORTFOLIO_INSTANCE_MAINTENANCE_MARGIN_LIMIT' in result.reasons.values()
    finally:
        store.close()


def test_direct_short_at_exact_ceiling_and_restart(tmp_path):
    broker, store, executor = engine(tmp_path, 40)
    identity = direct(executor)
    store.close()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
        run(executor, identity)
        assert run(executor, identity).phase == 'COMPLETE'
        assert len(broker.posts) == 1
        assert store.holdings('paper', 'alpha') == {'SPY': D(-10)}
    finally:
        store.close()


def test_existing_short_increase_includes_held_maintenance_and_allows_cover(tmp_path):
    broker, store, executor = engine(tmp_path, 40)
    try:
        initial = direct(executor)
        run(executor, initial)
        run(executor, initial)
        increase = direct(executor, quantity=1, event='increase')
        result = run(executor, increase)
        assert len(broker.posts) == 1
        assert 'PORTFOLIO_INSTANCE_MAINTENANCE_MARGIN_LIMIT' in result.reasons.values()
        broker.read_asset = lambda symbol: {}
        original = broker.read_account
        broker.read_account = lambda: replace(original(), maintenance_requirements={})
        cover = direct(executor, side=Side.BUY, quantity=5, event='cover')
        run(executor, cover)
        assert run(executor, cover).phase == 'COMPLETE'
        assert store.holdings('paper', 'alpha') == {'SPY': D(-5)}
        assert len(broker.posts) == 2
    finally:
        store.close()


@pytest.mark.parametrize('field,reason', [
    ('buying_power', 'PORTFOLIO_UNKNOWN_BUYING_POWER'),
    ('initial_margin', 'PORTFOLIO_UNKNOWN_INITIAL_MARGIN'),
    ('maintenance_margin', 'PORTFOLIO_UNKNOWN_MAINTENANCE_MARGIN'),
])
def test_missing_official_account_margin_rejects_without_post(tmp_path, field, reason):
    broker, store, executor = engine(tmp_path, 40)
    original = broker.read_account
    broker.read_account = lambda: replace(original(), **{field: None})
    try:
        identity = direct(executor)
        result = run(executor, identity)
        assert not broker.posts
        assert reason in result.reasons.values()
    finally:
        store.close()


def test_missing_official_asset_maintenance_rejects_without_post(tmp_path):
    broker, store, executor = engine(tmp_path, 40)
    broker.read_asset = lambda symbol: {}
    try:
        identity = direct(executor)
        result = run(executor, identity)
        assert not broker.posts
        assert 'PORTFOLIO_RISK_MAINTENANCE_REQUIREMENT' in result.reasons.values()
    finally:
        store.close()
