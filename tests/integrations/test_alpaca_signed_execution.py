"""Offline broker double exercising the production V2 decision/outbox/recovery path."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.strategy_execution import AlpacaDecisionExecution
from factorlab.strategies.protocol import DecisionV2, decision_payload
from factorlab.strategies.v69_runtime import V69AlpacaStrategy
from factorlab.trading.contracts import (AccountSnapshot, AssetBalance, Market, OrderEvent,
    OrderSnapshot, OrderStatus as S, Position, Side)
from factorlab.trading.portfolio_execution import (ExecutionQuote, InstrumentRules, OrderAbsent,
    PortfolioExecutor, PortfolioStore)
from factorlab.trading.portfolio_risk import EquityMarginPolicy, PortfolioRiskLimits

NOW = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)


from factorlab.integrations.alpaca.models import maintenance_rate, opening_maintenance_per_share


class OfflineMarginBroker:
    maintenance_rate = staticmethod(maintenance_rate)
    opening_maintenance_per_share = staticmethod(opening_maintenance_per_share)

    def __init__(self):
        self.cash, self.positions, self.orders, self.events = D(10000), {}, {}, {}
        self.posts, self.mode = [], 'fill'
        self.power = D(20000)

    def read_asset(self, symbol):
        return {'maintenance_margin_requirement': '30'}

    def read_account(self):
        return AccountSnapshot(Market.ALPACA_US_EQUITY, 'paper',
            (AssetBalance('USD', self.cash),),
            tuple(Position(s, q, D(10), D(10), 'USD') for s, q in self.positions.items() if q),
            tuple(OrderSnapshot(i, self.events[k].status, self.events[k].cumulative_filled_quantity)
                  for k, i in self.orders.items() if self.events[k].status not in {S.FILLED, S.CANCELED}),
            NOW, True, official_equity=D(10000), official_cash=self.cash,
            official_available=min(self.cash, self.power), initial_margin=D(0),
            cumulative_external_cash_flow=D(0), buying_power=self.power, regt_buying_power=self.power,
            maintenance_margin=D(0), margin_multiplier=D(2), shorting_enabled=True,
            maintenance_requirements={s: D('.5') if q < 0 else D('.3')
                                      for s, q in self.positions.items() if q})

    def query_order(self, identity):
        if identity not in self.events:
            raise OrderAbsent(identity)
        return self.events[identity]

    def confirm(self, identity, quantity, status):
        intent = self.orders[identity]
        previous = self.events.get(identity)
        delta = quantity - (previous.cumulative_filled_quantity if previous else D(0))
        signed = delta if intent.side == Side.BUY else -delta
        self.positions[intent.instrument_id] = self.positions.get(intent.instrument_id, D(0)) + signed
        self.cash -= signed * intent.limit_price
        event = OrderEvent(identity, 'offline-' + identity, status, quantity,
            intent.limit_price if delta else None, NOW, 'offline-test-double',
            f'{identity}:{status.value}:{quantity}')
        self.events[identity] = event
        return event

    def submit_order(self, intent):
        self.posts.append(intent)
        self.orders[intent.client_order_id] = intent
        quantity = intent.quantity / 2 if self.mode == 'partial' else intent.quantity
        event = self.confirm(intent.client_order_id, quantity,
            S.PARTIALLY_FILLED if self.mode == 'partial' else S.FILLED)
        if self.mode == 'timeout':
            raise TimeoutError('offline lost acknowledgement')
        return event

    def cancel_order(self, identity):
        return self.confirm(identity, self.events[identity].cumulative_filled_quantity, S.CANCELED)


def setup_engine(tmp_path, *, margin=True, policy_changes=None):
    broker = OfflineMarginBroker()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
    store.capital_policy.configure(account_id='paper', currency='USD', budget=D(10000), fee_rate=D(0))
    executor.allocate(account_id='paper', strategy_id='alpha', allocation_id='alpha-usd',
                      capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
    store.capital_policy.bind(account_id='paper', strategy_id='alpha', instance_id='alpha',
                             allocation_id='alpha-usd')
    if margin:
        policy = replace(EquityMarginPolicy(D(2000), D(1500), D(1500), D('.5'), D('1.5'),
            D('.25'), D('.3'), allow_short=True, max_buying_power=D(2000)), **(policy_changes or {}))
        executor.configure_portfolio_risk('paper', PortfolioRiskLimits(equity_margin={'alpha': policy}))
    return broker, store, executor


def decision(executor, targets, event='one', kind='target_weights'):
    spec = replace(V69AlpacaStrategy('paper').describe(), strategy_id='signed-test',
        symbols=['SPY', 'IWM'], decision_kind=kind,
        execution=dict(V69AlpacaStrategy('paper').describe().execution,
                       shorting=True, fractional_quantities=False))
    binding = dict(market=spec.market, account_id='paper', strategy_id=spec.strategy_id,
                   instance_id='alpha', allocation_id='alpha-usd')
    adapter = AlpacaDecisionExecution(executor, SimpleNamespace(), spec, binding, {}, clock=lambda: NOW)
    receipt = dict(binding=binding, package_id='offline', event_id=event, input_identity='offline-inputs',
        event=dict(binding=binding, allocation={'positions': executor.store.holdings('paper', 'alpha')},
                   context={'execution_session': '2026-11-24'}),
        decision=decision_payload(DecisionV2(kind, targets)))
    adapter.execute(receipt)
    return adapter.plan_id(receipt)


def run_mixed(executor, identity):
    quotes = {s: ExecutionQuote(s, D(10), D(10), NOW, NOW, '2026-11-24', 'offline-test')
              for s in ('SPY', 'IWM')}
    rules = {s: InstrumentRules(D('.000000001'), D(1), time_in_force='DAY',
        marginable=True, shortable=True, easy_to_borrow=True,
        maintenance_margin_requirement=D(30), short_quantity_step=D(1)) for s in quotes}
    return executor.run_once(identity, equity=D(10000), quotes=quotes, rules=rules, now=NOW)


def mixed_plan(executor, delta, event):
    return executor.create(account_id='paper', strategy_id='alpha', strategy_version='1',
        trading_session='2026-11-24', rebalance_id=event, weights={}, owned_symbols=['SPY'],
        quantity_deltas={'SPY': delta}, allocation_policy='original_order',
        order_sequence=('SPY',), now=NOW)


def test_qualified_mixed_decision_uses_official_asset_rules_and_recovers(tmp_path):
    from factorlab.integrations.alpaca.strategy_assets import StrategyAssetIneligible, StrategyAssets
    from test_alpaca_instance_runtime import Account

    broker, store, executor = setup_engine(tmp_path)
    official = Account()
    broker.read_asset = lambda symbol: dict(official.read_asset(symbol), marginable=True,
        shortable=True, easy_to_borrow=True, maintenance_margin_requirement='30')
    broker.read_account_details = lambda: SimpleNamespace(account_id='paper', status='ACTIVE',
        shorting_enabled=True, multiplier=D(2), trading_blocked=False,
        account_blocked=False, trade_suspended_by_user=False)
    original = V69AlpacaStrategy('paper').describe()
    spec = replace(original, strategy_id='mixed-test', symbols=['SPY', 'IWM'],
        decision_kind='quantity_deltas', capital=dict(original.capital, requested=D(1000)),
        execution=dict(original.execution, shorting=True, fractional_quantities=True))
    binding = dict(market=spec.market, account_id='paper', strategy_id=spec.strategy_id,
        instance_id='alpha', allocation_id='alpha-usd')
    assets = StrategyAssets(broker, store, clock=lambda: NOW,
        capital_policy=executor.capital_policy)
    with pytest.raises(StrategyAssetIneligible, match='shorting requires whole-share quantities'):
        assets.qualify(spec, binding, dict(capital=D(1000)))
    assert broker.posts == []
    spec = replace(spec, execution=dict(spec.execution, fractional_quantities=False))
    assets.qualify(spec, binding, dict(capital=D(1000)))
    adapter = AlpacaDecisionExecution(executor, assets, spec, binding, {},
        clock=lambda: NOW, allocation_policy='original_order')
    receipt = dict(binding=binding, package_id='offline-mixed', event_id='mixed',
        input_identity='offline-inputs', event=dict(binding=binding,
            allocation={'positions': {}}, context={'execution_session': '2026-11-24'}),
        decision=decision_payload(DecisionV2('quantity_deltas',
            {'SPY': D(2), 'IWM': D(-3)}, order_sequence=('SPY', 'IWM'))))
    adapter.execute(receipt)
    identity = adapter.plan_id(receipt)
    quotes = {s: ExecutionQuote(s, D(10), D(10), NOW, NOW, '2026-11-24', 'offline-test')
              for s in spec.symbols}
    rules = assets.rules(spec.symbols, fractional_quantities=False)
    executor.run_once(identity, equity=D(10000), quotes=quotes, rules=rules, now=NOW)
    assert executor.run_once(identity, equity=D(10000), quotes=quotes, rules=rules,
        now=NOW).phase == 'COMPLETE'
    assert store.holdings('paper', 'alpha') == {'SPY': D(2), 'IWM': D(-3)}
    store.close()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
        adapter = AlpacaDecisionExecution(executor, assets, spec, binding, {},
            clock=lambda: NOW, allocation_policy='original_order')
        adapter.execute(receipt)
        assert executor.run_once(identity, equity=D(10000), quotes=quotes, rules=rules,
            now=NOW).phase == 'COMPLETE'
        assert len(broker.posts) == 2
        assert store.holdings('paper', 'alpha') == {'SPY': D(2), 'IWM': D(-3)}
    finally:
        store.close()


def test_mixed_precision_reverse_closes_fractional_long_before_integer_short(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        initial = mixed_plan(executor, D('2.75'), 'initial')
        run_mixed(executor, initial)
        assert run_mixed(executor, initial).phase == 'COMPLETE'
        assert store.holdings('paper', 'alpha')['SPY'] == D('2.75')
        reverse = mixed_plan(executor, D('-5.5'), 'reverse')
        run_mixed(executor, reverse)
        assert store.holdings('paper', 'alpha')['SPY'] == 0
        assert broker.posts[-1].quantity == D('2.75')
        store.close()
        store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
        run_mixed(executor, reverse)
        assert run_mixed(executor, reverse).phase == 'COMPLETE'
        assert broker.posts[-1].quantity == D(2)
        assert store.holdings('paper', 'alpha')['SPY'] == D(-2)
        count = len(broker.posts)
        run_mixed(executor, reverse)
        assert len(broker.posts) == count
    finally:
        store.close()


def test_mixed_short_risk_clipping_uses_integer_units(tmp_path):
    broker, store, executor = setup_engine(tmp_path,
        policy_changes={'max_gross_exposure': D('25')})
    try:
        identity = mixed_plan(executor, D('-10.75'), 'short')
        run_mixed(executor, identity)
        assert broker.posts[-1].quantity == D(2)
        assert store.holdings('paper', 'alpha')['SPY'] == D(-2)
    finally:
        store.close()


def test_mixed_short_cover_and_reverse_preserve_fractional_quantity(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        initial = mixed_plan(executor, D('-3.75'), 'initial')
        run_mixed(executor, initial)
        assert run_mixed(executor, initial).phase == 'COMPLETE'
        assert store.holdings('paper', 'alpha')['SPY'] == D(-3)
        cover = mixed_plan(executor, D('.5'), 'cover')
        run_mixed(executor, cover)
        assert run_mixed(executor, cover).phase == 'COMPLETE'
        assert store.holdings('paper', 'alpha')['SPY'] == D('-2.5')
        reverse = mixed_plan(executor, D('3.75'), 'reverse')
        run_mixed(executor, reverse)
        assert broker.posts[-1].quantity == D('2.5')
        assert store.holdings('paper', 'alpha')['SPY'] == 0
        run_mixed(executor, reverse)
        assert run_mixed(executor, reverse).phase == 'COMPLETE'
        assert broker.posts[-1].quantity == D('1.25')
        assert store.holdings('paper', 'alpha')['SPY'] == D('1.25')
    finally:
        store.close()


@pytest.mark.parametrize('weight,expected', [(D('-.0275'), D(-2)), (D('.0275'), D('2.75'))])
def test_mixed_target_weights_use_directional_quantity_grid(tmp_path, weight, expected):
    broker, store, executor = setup_engine(tmp_path)
    try:
        identity = decision(executor, {'SPY': weight})
        run_mixed(executor, identity)
        assert run_mixed(executor, identity).phase == 'COMPLETE'
        assert store.holdings('paper', 'alpha')['SPY'] == expected
    finally:
        store.close()


def test_mixed_partial_short_keeps_original_target_after_cancel(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        broker.mode = 'partial'
        identity = mixed_plan(executor, D('-3.75'), 'short')
        run_mixed(executor, identity)
        assert broker.posts[-1].quantity == D(3)
        assert store.holdings('paper', 'alpha')['SPY'] == D('-1.5')
        broker.cancel_order(broker.posts[-1].client_order_id)
        run_mixed(executor, identity)
        assert store.plan(identity)['targets']['SPY'] == D(-3)
        assert len(broker.posts) == 1
    finally:
        store.close()


def test_mixed_subshare_short_has_no_order(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        identity = mixed_plan(executor, D('-.75'), 'short')
        assert run_mixed(executor, identity).phase == 'COMPLETE'
        assert not broker.posts
    finally:
        store.close()


def test_mixed_partial_close_cancel_does_not_open_short(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        initial = mixed_plan(executor, D('2.75'), 'initial')
        run_mixed(executor, initial)
        assert run_mixed(executor, initial).phase == 'COMPLETE'
        broker.mode = 'partial'
        identity = mixed_plan(executor, D('-5.5'), 'reverse')
        run_mixed(executor, identity)
        closing = broker.posts[-1]
        broker.cancel_order(closing.client_order_id)
        run_mixed(executor, identity)
        assert store.holdings('paper', 'alpha')['SPY'] == D('1.375')
        assert len(broker.posts) == 2
    finally:
        store.close()


def test_short_buying_power_rejection_stays_in_plan(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        broker.power = D(10)
        identity = decision(executor, {'SPY': D('-.5')})
        result = run(executor, identity)
        assert not broker.posts
        assert any('BUYING_POWER' in reason for reason in result.reasons.values())
    finally:
        store.close()


def test_same_direction_short_owners_keep_separate_inventory_and_nav(tmp_path):
    from factorlab.trading.capital import CapitalPolicyMode
    broker, store, executor = setup_engine(tmp_path)
    try:
        store.capital_policy.configure(account_id='paper', currency='USD', budget=D(10000),
            fee_rate=D(0), mode=CapitalPolicyMode.SHARED_SAME_DIRECTION)
        executor.allocate(account_id='paper', strategy_id='beta', allocation_id='beta-usd',
            capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
        store.capital_policy.bind(account_id='paper', strategy_id='beta', instance_id='beta',
            allocation_id='beta-usd')
        limits, _ = store.portfolio_risk.config('paper')
        executor.configure_portfolio_risk('paper', replace(limits,
            equity_margin=dict(limits.equity_margin, beta=limits.equity_margin['alpha'])))
        for owner in ('alpha', 'beta'):
            identity = executor.create(account_id='paper', strategy_id=owner,
                strategy_version='1', trading_session='2026-11-24', weights={'SPY': D('-.5')},
                owned_symbols=['SPY'], now=NOW)
            run(executor, identity)
            assert run(executor, identity).phase == 'COMPLETE'
            assert store.holdings('paper', owner) == {'SPY': D(-50)}
            assert executor.report(identity, official_equity=D(10000)).economic_nav == D(1000)
        assert broker.positions['SPY'] == D(-100)
        assert store.holdings('paper')['SPY'] == D(-100)
        assert len(broker.posts) == 2
    finally:
        store.close()


def run(executor, identity, *, borrow=True):
    quotes = {s: ExecutionQuote(s, D(10), D(10), NOW, NOW, '2026-11-24', 'offline-test')
              for s in ('SPY', 'IWM')}
    rules = {s: InstrumentRules(D(1), D(1), time_in_force='DAY', marginable=True,
        shortable=borrow, easy_to_borrow=borrow, maintenance_margin_requirement=D(30))
        for s in quotes}
    return executor.run_once(identity, equity=D(10000), quotes=quotes, rules=rules, now=NOW)


@pytest.mark.parametrize('kind,targets,expected', [
    ('target_weights', {'SPY': D('.8')}, {'SPY': D(80)}),
    ('target_weights', {'SPY': D('1.5')}, {'SPY': D(150)}),
    ('target_weights', {'SPY': D('-.5')}, {'SPY': D(-50)}),
    ('target_weights', {'SPY': D('.8'), 'IWM': D('-.5')}, {'SPY': D(80), 'IWM': D(-50)}),
    ('target_quantities', {'SPY': D(-30)}, {'SPY': D(-30)}),
    ('quantity_deltas', {'SPY': D(-20)}, {'SPY': D(-20)}),
])
def test_v2_signed_decision_execution_and_nav(tmp_path, kind, targets, expected):
    broker, store, executor = setup_engine(tmp_path)
    try:
        identity = decision(executor, targets, kind=kind)
        run(executor, identity)
        assert run(executor, identity).phase == 'COMPLETE'
        assert store.holdings('paper', 'alpha') == expected
        report = executor.report(identity, official_equity=D(10000))
        assert report.economic_nav == D(1000)
        count = len(broker.posts)
        run(executor, identity)
        assert len(broker.posts) == count
    finally:
        store.close()


@pytest.mark.parametrize('first,second', [(D('.5'), D('-.5')), (D('-.5'), D('.5'))])
def test_reverse_closes_before_open_and_survives_restart(tmp_path, first, second):
    broker, store, executor = setup_engine(tmp_path)
    initial = decision(executor, {'SPY': first})
    run(executor, initial)
    run(executor, initial)
    reverse = decision(executor, {'SPY': second}, event='reverse')
    run(executor, reverse)
    assert store.holdings('paper', 'alpha')['SPY'] == 0
    assert len(broker.posts) == 2
    store.close()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
        run(executor, reverse)
        assert run(executor, reverse).phase == 'COMPLETE'
        assert store.holdings('paper', 'alpha')['SPY'] == second * 100
        assert len(broker.posts) == 3
    finally:
        store.close()


def test_unborrowable_target_has_no_order(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        identity = decision(executor, {'SPY': D('-.5')})
        result = run(executor, identity, borrow=False)
        assert result.reasons['SPY'] == 'ASSET_NOT_BORROWABLE'
        assert not broker.posts
    finally:
        store.close()


def test_partial_short_then_cancel_never_reissues_residual(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    try:
        broker.mode = 'partial'
        identity = decision(executor, {'SPY': D('-.4')})
        assert run(executor, identity).phase == 'WAITING'
        assert store.holdings('paper', 'alpha')['SPY'] == D(-20)
        executor.cancel(identity, broker.posts[0].client_order_id)
        run(executor, identity)
        assert len(broker.posts) == 1
        assert store.holdings('paper', 'alpha')['SPY'] == D(-20)
    finally:
        store.close()


@pytest.mark.parametrize('targets', [
    {'SPY': D('-1')}, {'SPY': D('1.5')},
    {'SPY': D('1'), 'IWM': D('-1')},
])
def test_broker_equity_basis_funds_thousand_dollar_owner_without_nav_deduction(tmp_path, targets):
    broker, store, executor = setup_engine(tmp_path,
        policy_changes={'initial_margin_basis': 'broker_equity'})
    try:
        identity = decision(executor, targets)
        run(executor, identity)
        assert run(executor, identity).phase == 'COMPLETE'
        report = executor.report(identity, official_equity=D(10000))
        assert report.economic_nav == D(1000)
        short = -sum(min(D(0), p.market_value) for p in report.positions)
        long = sum(max(D(0), p.market_value) for p in report.positions)
        assert store.cash('paper', 'alpha', reserve=False) == D(1000) + short - long
        assert store.restricted_short_proceeds('paper', 'alpha') == short
        snapshot = executor.capital_policy.risk_snapshot(executor, 'paper', official_equity=D(10000))
        assert snapshot.strategies[0].nav == D(1000)
        assert snapshot.strategies[0].occupied == (long + short) / 2
    finally:
        store.close()


def test_nonmarginable_confirmed_holding_keeps_full_initial_equity_requirement(tmp_path):
    broker, store, executor = setup_engine(tmp_path,
        policy_changes={'initial_margin_basis': 'broker_equity'})
    try:
        identity = decision(executor, {'SPY': D('.5')})
        run(executor, identity)
        run(executor, identity)
        read_account = broker.read_account
        broker.read_account = lambda: replace(read_account(), initial_requirements={'SPY': D(1)})
        snapshot = executor.capital_policy.risk_snapshot(executor, 'paper', official_equity=D(10000))
        assert snapshot.strategies[0].occupied == D(500)
        limits, _ = store.portfolio_risk.config('paper')
        risk, _ = store.portfolio_risk.observe(broker.read_account(), 'USD', NOW, store.portfolio_risk.config('paper'))
        assert risk.equity_margin_usage['alpha']['initial'] == D(500)
    finally:
        store.close()


def test_persisted_legacy_order_rate_converts_only_in_opted_in_policy(tmp_path):
    broker, store, executor = setup_engine(tmp_path,
        policy_changes={'initial_margin_basis': 'broker_equity'})
    broker.mode = 'partial'
    identity = decision(executor, {'SPY': D('-1')})
    assert run(executor, identity).phase == 'WAITING'
    order = store.orders(identity)[0]
    assert order['initial_margin_rate'] == D('1.5')
    assert order['initial_margin_basis'] == 'total_collateral'
    del order['initial_margin_basis']
    store.save_order(order)
    assert store.restricted_short_proceeds('paper', 'alpha') == D(500)
    limits, _ = store.portfolio_risk.config('paper')
    policy = limits.equity_margin['alpha']
    assert policy.order_initial_rate(True, order) == D('.5')
    assert replace(policy, initial_margin_basis='legacy_reservation').order_initial_rate(True, order) == D('1.5')
    store.close()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
        executor.cancel(identity, broker.posts[0].client_order_id)
        run(executor, identity)
        assert store.restricted_short_proceeds('paper', 'alpha') == D(500)
        broker.mode = 'fill'
        close = decision(executor, {'SPY': D(0)}, event='cover')
        run(executor, close)
        run(executor, close)
        assert store.restricted_short_proceeds('paper', 'alpha') == 0
        assert store.cash('paper', 'alpha', reserve=False) == D(1000)
    finally:
        store.close()


def test_unknown_ack_recovery_does_not_duplicate_short(tmp_path):
    broker, store, executor = setup_engine(tmp_path)
    broker.mode = 'timeout'
    identity = decision(executor, {'SPY': D('-.4')})
    assert run(executor, identity).phase == 'WAITING'
    store.close()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
        run(executor, identity)
        assert len(broker.posts) == 1
        assert store.holdings('paper', 'alpha')['SPY'] == D(-40)
    finally:
        store.close()
