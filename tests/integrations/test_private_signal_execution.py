"""Public synthetic contracts, not integration with any private strategy package."""
from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.strategy_execution import AlpacaDecisionExecution
from factorlab.strategies.protocol import DecisionV2, StrategySpecV2, decision_payload
from factorlab.trading.capital import CapitalPolicyMode
from factorlab.trading.contracts import Market
from factorlab.trading.control import RiskRejected
from factorlab.trading.equity_financing import EconomicCharges
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
from factorlab.trading.portfolio_risk import EquityMarginPolicy, PortfolioRiskLimits
from test_alpaca_signed_execution import NOW, OfflineMarginBroker, run


INSTANCES = tuple(f'external-signal-{i}' for i in range(1, 5)) + tuple(
    f'existing-strategy-{i}' for i in range(1, 5))


@pytest.fixture
def fleet(tmp_path):
    broker = OfflineMarginBroker()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
    policy = store.capital_policy
    policy.configure(account_id='paper', currency='USD', budget=D(10000), fee_rate=D(0),
                     mode=CapitalPolicyMode.SHARED_SAME_DIRECTION)
    margin = EquityMarginPolicy(D(2000), D(1500), D(1500), D('.5'), D('1.5'),
        D('.25'), D('.3'), allow_short=True, max_buying_power=D(2000))
    for owner in INSTANCES:
        executor.allocate(account_id='paper', strategy_id=owner, allocation_id=owner + '-usd',
                          capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
        policy.bind(account_id='paper', strategy_id=owner, instance_id=owner,
                    allocation_id=owner + '-usd')
    executor.configure_portfolio_risk('paper', PortfolioRiskLimits(
        equity_margin=dict.fromkeys(INSTANCES, margin)))
    try:
        yield broker, store, executor
    finally:
        store.close()


def submit(executor, owner, targets, *, event='open', kind='target_weights'):
    spec = StrategySpecV2(owner, '1', Market.ALPACA_US_EQUITY.value, 'paper',
        ['SPY', 'IWM'], kind,
        dict(data_types=['quote'], history_limit=1, historical_observations=False),
        dict(kind='interval', interval_seconds=60),
        dict(version='1', migration='reset', from_versions=[]),
        dict(currency='USD', requested=D(1000)),
        dict(order_types=['LIMIT'], time_in_force=['DAY'], shorting=True,
             fractional_quantities=False, reduce_only=False))
    binding = dict(market=spec.market, account_id='paper', strategy_id=owner,
                   instance_id=owner, allocation_id=owner + '-usd')
    adapter = AlpacaDecisionExecution(executor, SimpleNamespace(), spec, binding, {},
                                      clock=lambda: NOW)
    receipt = dict(binding=binding, package_id='public-synthetic-contract', event_id=event,
        input_identity='synthetic-constant-price',
        event=dict(binding=binding,
            allocation={'positions': executor.store.holdings('paper', owner)},
            context={'execution_session': '2026-11-24'}),
        decision=decision_payload(DecisionV2(kind, targets)))
    adapter.execute(receipt)
    return adapter.plan_id(receipt)


@pytest.mark.parametrize('direction', [D(1), D(-1)])
def test_eight_independent_same_direction_owners_and_nav(fleet, direction):
    broker, store, executor = fleet
    plans = []
    for index, owner in enumerate(INSTANCES):
        kind = ('target_weights', 'target_quantities', 'quantity_deltas')[index % 3]
        target = direction * (D('.1') if kind == 'target_weights' else D(10))
        identity = submit(executor, owner, {'SPY': target}, kind=kind)
        plans.append(identity)
        run(executor, identity)
        assert run(executor, identity).phase == 'COMPLETE'
        assert store.holdings('paper', owner) == {'SPY': direction * 10}
        assert executor.report(identity, official_equity=D(10000)).economic_nav == D(1000)
        assert store.capital_policy.snapshot('paper', owner).capital == D(1000)
    assert len(set(plans)) == 8
    assert broker.positions['SPY'] == direction * 80
    assert store.holdings('paper')['SPY'] == direction * 80
    assert {claim.instance_id for claim in store.capital_policy.ownership('paper', 'SPY')} == set(INSTANCES)
    assert len(broker.posts) == 8
    for identity in plans:
        run(executor, identity)
    assert len(broker.posts) == 8


@pytest.mark.parametrize('direction', [D(1), D(-1)])
def test_opposite_direction_cannot_net_another_instances_position(fleet, direction):
    broker, store, executor = fleet
    first = submit(executor, INSTANCES[0], {'SPY': direction * D('.1')})
    run(executor, first)
    run(executor, first)
    opposite = submit(executor, INSTANCES[1], {'SPY': -direction * D('.1')})
    with pytest.raises(ValueError, match='shared symbol direction conflict: SPY'):
        run(executor, opposite)
    assert len(broker.posts) == 1
    assert store.holdings('paper', INSTANCES[0])['SPY'] == direction * 10
    assert not any(store.holdings('paper', INSTANCES[1]).values())
    assert broker.positions['SPY'] == direction * 10


def test_cash_policy_shared_symbol_cap_does_not_expand_with_eight_owners(fleet):
    broker, store, executor = fleet
    executor.configure_portfolio_risk('paper', PortfolioRiskLimits())
    for owner in INSTANCES:
        identity = submit(executor, owner, {'SPY': D('.1')})
        run(executor, identity)
        run(executor, identity)
    assert store.capital_policy.symbol_limit('paper', 'SPY') == D(1000)
    identity = submit(executor, INSTANCES[0], {'SPY': D('.4')}, event='aggregate-excess')
    with pytest.raises(RiskRejected, match='SYMBOL_EXPOSURE_LIMIT'):
        run(executor, identity)
    assert len(broker.posts) == 8
    assert broker.positions['SPY'] == D(80)


@pytest.mark.parametrize('risk', ['borrow', 'buying_power', 'maintenance'])
def test_shared_fleet_risk_rejection_has_no_broker_order(fleet, risk):
    broker, store, executor = fleet
    if risk == 'buying_power':
        broker.power = D(1)
    if risk == 'maintenance':
        limits, _ = store.portfolio_risk.config('paper')
        executor.configure_portfolio_risk('paper', replace(limits, equity_margin={
            owner: replace(policy, max_maintenance_margin=D(1))
            for owner, policy in limits.equity_margin.items()}))
    for owner in INSTANCES:
        identity = submit(executor, owner, {'SPY': D('-.1')})
        result = run(executor, identity, borrow=risk != 'borrow')
        expected = dict(borrow='ASSET_NOT_BORROWABLE', buying_power='BUYING_POWER',
                        maintenance='MAINTENANCE_MARGIN')[risk]
        assert any(expected in reason for reason in result.reasons.values())
        assert not any(store.holdings('paper', owner).values())
    assert not broker.posts


def test_eight_partial_fills_cancel_residual_and_restart_without_duplicates(fleet, tmp_path):
    broker, store, executor = fleet
    broker.mode = 'partial'
    plans = []
    for owner in INSTANCES:
        identity = submit(executor, owner, {'SPY': D('-.1')})
        plans.append(identity)
        assert run(executor, identity).phase == 'WAITING'
        executor.cancel(identity, broker.posts[-1].client_order_id)
        run(executor, identity)
        assert store.holdings('paper', owner)['SPY'] == D(-5)
    store.close()
    reopened = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        recovered = PortfolioExecutor(broker, reopened, quote_currency='USD', clock=lambda: NOW)
        for owner, identity in zip(INSTANCES, plans):
            assert submit(recovered, owner, {'SPY': D('-.1')}) == identity
            run(recovered, identity)
            run(recovered, identity)
            assert reopened.holdings('paper', owner)['SPY'] == D(-5)
        assert broker.positions['SPY'] == D(-40)
        assert len(broker.posts) == 8
    finally:
        reopened.close()


def test_eight_lost_acknowledgements_recover_without_duplicate_submissions(fleet, tmp_path):
    broker, store, executor = fleet
    broker.mode = 'timeout'
    plans = []
    for owner in INSTANCES:
        identity = submit(executor, owner, {'SPY': D('-.1')})
        plans.append(identity)
        assert run(executor, identity).phase == 'WAITING'
    store.close()
    reopened = PortfolioStore(tmp_path / 'portfolio.sqlite3')
    try:
        recovered = PortfolioExecutor(broker, reopened, quote_currency='USD', clock=lambda: NOW)
        for owner, identity in zip(INSTANCES, plans):
            assert submit(recovered, owner, {'SPY': D('-.1')}) == identity
            run(recovered, identity)
            assert run(recovered, identity).phase == 'COMPLETE'
            assert reopened.holdings('paper', owner)['SPY'] == D(-10)
        assert broker.positions['SPY'] == D(-80)
        assert len(broker.posts) == 8
    finally:
        reopened.close()


@pytest.mark.parametrize('kind', ['FINANCING_INTEREST', 'BORROW_FEE'])
def test_shared_financing_costs_preserve_owner_attribution_and_deduplicate(fleet, kind):
    broker, store, executor = fleet
    plans = []
    for owner in INSTANCES:
        identity = submit(executor, owner, {'SPY': D('-.1')})
        plans.append(identity)
        run(executor, identity)
        run(executor, identity)
    charges = EconomicCharges(store)
    receipt = dict(account_id='paper', charge_id='synthetic-' + kind,
        obligation_id='synthetic-obligation-' + kind, kind=kind, source='BROKER',
        amount=D(8), currency='USD', instrument_id='SPY', effective_at=NOW,
        attribution_at=NOW, owner_weights=dict.fromkeys(INSTANCES, D(1)),
        evidence={'source': 'offline broker charge', 'ownership': 'equal synthetic short lots'})
    recorded = charges.record(**receipt)
    assert charges.record(**receipt) == recorded
    assert len(charges.events('paper')) == 1
    for owner, identity in zip(INSTANCES, plans):
        assert store.holdings('paper', owner)['SPY'] == D(-10)
        assert executor.report(identity, official_equity=D(9992)).economic_nav == D(999)
    assert len(broker.posts) == 8
