"""Occupied-capital reduction provenance and signed exposure boundaries."""
from contextlib import closing
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.trading.capital_management import CapitalManagement
from factorlab.trading.contracts import Market, OrderIntent, OrderSnapshot, OrderStatus, OrderType, Side
from factorlab.trading.state import OrderRecord
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import dumps
from test_dynamic_capital import funded, open_executor
from test_portfolio_execution import NOW


def save_reduction(store, inventory, legs, *, owner='A', provenance=True, deltas=None):
    plan = dict(id='reduction', request=dict(account='paper', strategy=owner,
        quantity_deltas=deltas), targets={}, created_at=NOW)
    if provenance:
        plan['reduction_inventory'] = {s: D(q) for s, q in inventory.items()}
    if deltas is not None:
        plan['targets'] = {s: D(q) + deltas.get(s, D(0)) for s, q in inventory.items()}
    store.db.execute('INSERT INTO portfolio_plans VALUES (?,?,?,?,?)',
                     ('reduction', 'paper', owner, 'session', dumps(plan)))
    for index, (symbol, side, quantity, filled, status) in enumerate(legs):
        intent = OrderIntent(Market.BINANCE_EQUITY, symbol, side, OrderType.LIMIT,
                             D(quantity), D(10), str(index))
        snapshot = OrderSnapshot(intent, status, D(filled))
        payload = dict(record=OrderRecord(snapshot, NOW, D(10)), uncertain=status == OrderStatus.UNKNOWN)
        store.db.execute('INSERT INTO portfolio_orders (id,plan,payload) VALUES (?,?,?)',
                         (str(index), 'reduction', dumps(payload)))
    return CapitalManagement(SimpleNamespace(store=store))


@pytest.mark.parametrize('inventory,legs', [
    ({'AAPL': '5'}, [('AAPL', Side.SELL, '5', '2', OrderStatus.PARTIALLY_FILLED)]),
    ({'AAPL': '-5'}, [('AAPL', Side.BUY, '5', '2', OrderStatus.PARTIALLY_FILLED)]),
    ({'AAPL': '5', 'QQQ': '-4'}, [('AAPL', Side.SELL, '5', '5', OrderStatus.FILLED),
                               ('QQQ', Side.BUY, '4', '1', OrderStatus.PARTIALLY_FILLED)]),
])
def test_signed_reduction_provenance_survives_restart_and_intervening_inventory(tmp_path, inventory, legs):
    path = tmp_path / 'occupied.db'
    with closing(PortfolioStore(path)) as store:
        manager = save_reduction(store, inventory, legs)
        # Current holdings deliberately differ from admission, including a sign flip.
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                         ('paper', 'AAPL', 'A', '-99', '-99', '10'))
        manager._require_reduction('paper', 'A', 'reduction')
    with closing(PortfolioStore(path)) as store:
        manager = CapitalManagement(SimpleNamespace(store=store))
        manager._require_reduction('paper', 'A', 'reduction')
        manager._require_reduction('paper', 'A', 'reduction')
        with pytest.raises(ValueError, match='source strategy'):
            manager._require_reduction('paper', 'B', 'reduction')


@pytest.mark.parametrize('inventory,legs', [
    ({'AAPL': '-5'}, [('AAPL', Side.SELL, '1', '1', OrderStatus.FILLED)]),
    ({'AAPL': '5'}, [('AAPL', Side.BUY, '1', '1', OrderStatus.FILLED)]),
    ({'AAPL': '5'}, [('AAPL', Side.SELL, '6', '1', OrderStatus.PARTIALLY_FILLED)]),
    ({'AAPL': '-5'}, [('AAPL', Side.BUY, '3', '1', OrderStatus.PARTIALLY_FILLED),
                     ('AAPL', Side.BUY, '3', '1', OrderStatus.PARTIALLY_FILLED)]),
    ({'AAPL': '5'}, [('QQQ', Side.SELL, '1', '1', OrderStatus.FILLED)]),
])
def test_reduction_rejects_increase_crosszero_and_unowned_symbols(tmp_path, inventory, legs):
    with closing(PortfolioStore(tmp_path / 'occupied.db')) as store:
        manager = save_reduction(store, inventory, legs)
        with pytest.raises(ValueError, match='reduce original|cross zero'):
            manager._require_reduction('paper', 'A', 'reduction')


def test_unknown_without_fill_is_not_reduction_evidence(tmp_path):
    with closing(PortfolioStore(tmp_path / 'occupied.db')) as store:
        manager = save_reduction(store, {'AAPL': '-5'},
            [('AAPL', Side.BUY, '5', '0', OrderStatus.UNKNOWN)])
        with pytest.raises(ValueError, match='no confirmed fills'):
            manager._require_reduction('paper', 'A', 'reduction')


@pytest.mark.parametrize('deltas', [None, {'AAPL': D('-2')}])
def test_legacy_requires_durable_original_inventory(tmp_path, deltas):
    with closing(PortfolioStore(tmp_path / 'occupied.db')) as store:
        manager = save_reduction(store, {'AAPL': '5'},
            [('AAPL', Side.SELL, '2', '2', OrderStatus.FILLED)], provenance=False, deltas=deltas)
        if deltas is None:
            with pytest.raises(ValueError, match='original inventory provenance'):
                manager._require_reduction('paper', 'A', 'reduction')
        else:
            manager._require_reduction('paper', 'A', 'reduction')


def test_unpaid_economic_charge_preserves_cash_but_reserves_withdrawal(tmp_path):
    from factorlab.trading.equity_financing import EconomicCharges

    path = tmp_path / 'charges.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        executor = open_executor(store)
        charges = EconomicCharges(store)
        request = dict(account_id='paper', obligation_id='borrow-day', kind='BORROW_FEE',
            amount=D(3), currency='USD', instrument_id='AAPL', effective_at=NOW,
            owner_weights={'A': D(1)}, attribution_at=NOW,
            evidence={'source': 'daily model', 'ownership': 'historical A attribution'})
        charges.record(**request, charge_id='simulation', source='SIMULATED')
        snapshot = executor.capital.snapshot('paper')
        a, b = snapshot.strategies
        assert a.cash == D(400)
        assert a.equity == D(397)
        assert a.reserved == D(3)
        assert a.withdrawable == D(397)
        assert b.cash == b.equity == b.withdrawable == D(300)
        blocked = executor.capital.change(account_id='paper', event_id='overdraw',
            source='A', destination='B', amount=D(400))
        assert blocked.applied == 0
        with pytest.raises(ValueError, match='settled economic obligations'):
            executor.capital.release(account_id='paper', event_id='retire-liability', strategy_id='A')
        charges.record(**request, charge_id='settlement', source='BROKER')
        executor.adapter.cash -= D(3)
        settled = executor.capital.snapshot('paper').strategies[0]
        assert settled.cash == settled.equity == settled.withdrawable == D(397)
        assert settled.reserved == 0


@pytest.mark.parametrize('with_plan', [False, True])
def test_empty_quantity_plan_counts_simulated_borrow_once_in_capital_performance(tmp_path, with_plan):
    from factorlab.trading.equity_financing import EconomicCharges

    path = tmp_path / 'empty-plan-borrow.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        executor = open_executor(store)
        if with_plan:
            executor.create(account_id='paper', strategy_id='A', strategy_version='1',
                trading_session='session', weights={}, owned_symbols=('AAPL',), now=NOW,
                quantity_deltas={})
        EconomicCharges(store).record(account_id='paper', charge_id='simulation',
            obligation_id='borrow-day', kind='BORROW_FEE', source='SIMULATED', amount=D(3),
            currency='USD', instrument_id='AAPL', effective_at=NOW, attribution_at=NOW,
            owner_weights={'A': D(1)},
            evidence={'source': 'daily model', 'ownership': 'historical A attribution'})
        capital = executor.capital.snapshot('paper').strategies[0]
        returns = executor.capital.performance('paper', 'A')['returns']
        assert (capital.cash, capital.equity, capital.reserved, capital.withdrawable,
                returns.nav[-1].equity, returns.absolute_pnl, returns.twr) == (
            D(400), D(397), D(3), D(397), D(397), D(-3), D('-0.0075'))
    with closing(PortfolioStore(path)) as store:
        executor = open_executor(store)
        assert executor.capital.performance('paper', 'A')['returns'].absolute_pnl == D(-3)
        moved = executor.capital.change(account_id='paper', event_id='transfer',
            source='A', destination='B', amount=D(100))
        assert moved.applied == D(100)
        EconomicCharges(store).record(account_id='paper', charge_id='settlement',
            obligation_id='borrow-day', kind='BORROW_FEE', source='BROKER', amount=D(3),
            currency='USD', instrument_id='AAPL', effective_at=NOW, attribution_at=NOW,
            owner_weights={'A': D(1)},
            evidence={'source': 'daily model', 'ownership': 'historical A attribution'})
        executor.adapter.cash -= D(3)
        settled = executor.capital.snapshot('paper').strategies[0]
        assert (settled.cash, settled.equity, settled.reserved, settled.withdrawable) == (
            D(297), D(297), D(0), D(297))
        assert executor.capital.performance('paper', 'A')['returns'].absolute_pnl == D(-3)


def test_economic_liability_horizon_restart_and_partial_transfer(tmp_path):
    from dataclasses import replace
    from datetime import timedelta
    from factorlab.trading.equity_financing import EconomicCharges

    path = tmp_path / 'horizon.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        due = NOW + timedelta(days=1)
        EconomicCharges(store).record(account_id='paper', charge_id='future-fee',
            obligation_id='future', kind='BORROW_FEE', source='SIMULATED', amount=D(3),
            currency='USD', instrument_id='AAPL', effective_at=due, attribution_at=due,
            owner_weights={'A': D(1)},
            evidence={'source': 'daily model', 'ownership': 'historical attribution'})
        before = open_executor(store).capital.snapshot('paper').strategies[0]
        assert before.cash == before.equity == before.withdrawable == D(400)
        assert before.reserved == 0
    with closing(PortfolioStore(path)) as store:
        executor = open_executor(store)
        read_account = executor.adapter.read_account
        executor.adapter.read_account = lambda: replace(read_account(), observed_at=due)
        snapshot = executor.capital.snapshot('paper')
        assert snapshot.official_wallet == snapshot.official_equity == D(1000)
        assert snapshot.strategies[0].equity == D(397)
        moved = executor.capital.change(account_id='paper', event_id='legal-transfer',
            source='A', destination='B', amount=D(397))
        assert moved.applied == D(397)
        a, b = executor.capital.snapshot('paper').strategies
        assert (a.cash, a.equity, a.reserved, a.withdrawable) == (D(3), D(0), D(3), D(0))
        assert b.cash == b.equity == D(697)


def test_admitted_plan_persists_original_inventory(tmp_path):
    path = tmp_path / 'admission.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        executor = open_executor(store)
        identity = executor.create(account_id='paper', strategy_id='A', strategy_version='1',
            trading_session='session', weights={}, owned_symbols=('AAPL',), now=NOW,
            quantity_deltas={'AAPL': D(2)})
        assert store.plan(identity)['reduction_inventory'] == {'AAPL': D(0)}
    with closing(PortfolioStore(path)) as store:
        assert store.plan(identity)['reduction_inventory'] == {'AAPL': D(0)}


@pytest.mark.parametrize('targets', [
    {'SPY': D('.5')}, {'SPY': D('-.5')},
    {'SPY': D('.25'), 'IWM': D('-.25')},
])
@pytest.mark.parametrize('basis', ['legacy_reservation', 'broker_equity'])
def test_signed_occupied_capital_partial_reduction_and_staged_transfer(tmp_path, targets, basis):
    from pathlib import Path
    from runpy import run_path

    fixtures = run_path(str(Path(__file__).parents[1] / 'integrations' / 'test_alpaca_signed_execution.py'))
    setup_engine, decision, run = (fixtures[name] for name in ('setup_engine', 'decision', 'run'))
    from factorlab.trading.portfolio_execution import PortfolioExecutor

    broker, store, executor = setup_engine(tmp_path, policy_changes={'initial_margin_basis': basis})
    try:
        executor.allocate(account_id='paper', strategy_id='beta', allocation_id='beta-usd',
            capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
        store.capital_policy.bind(account_id='paper', strategy_id='beta', instance_id='beta',
            allocation_id='beta-usd')
        executor.capital.pending_commitments = lambda account: {'alpha': None}
        pending = executor.capital.snapshot('paper')
        assert pending.strategies[0].pending_decisions
        assert pending.strategies[0].withdrawable == 0
        unrelated = executor.capital.change(account_id='paper', event_id='beta-progress',
            source='beta', destination=None, amount=D(10))
        assert unrelated.applied == D(10)
        executor.capital.pending_commitments = None
        initial = decision(executor, targets)
        broker.mode = 'timeout'
        run(executor, initial)
        assert any(order['uncertain'] for order in store.orders(initial))
        # Capital observation reconciles the venue-confirmed fill after ACK loss.
        executor.capital.snapshot('paper')
        assert not any(order['uncertain'] for order in store.orders(initial))
        broker.mode = 'fill'
        run(executor, initial)
        assert run(executor, initial).phase == 'COMPLETE'
        original = store.holdings('paper', 'alpha')
        assert any(original.values())
        capital = executor.capital
        occupied = capital.snapshot('paper').strategies[0]
        assert occupied.occupied > 0
        assert occupied.withdrawable < D(1000)
        rejected = capital.change(account_id='paper', event_id='excess', source='alpha',
            destination='beta', amount=D(1000))
        assert rejected.applied == 0
        staged = capital.change(account_id='paper', event_id='staged-exit', source='alpha',
            destination='beta', amount=D(900), mode='STAGED')
        assert staged.status == 'WAITING' and staged.applied > 0
        reduction = decision(executor, {symbol: D(0) for symbol in targets}, event='exit')
        broker.mode = 'partial'
        run(executor, reduction)
        remaining = store.holdings('paper', 'alpha')
        assert any(abs(remaining[s]) < abs(q) for s, q in original.items() if q)
        step = capital.advance(account_id='paper', event_id='staged-exit',
            step_id='partial-exit', reduction_plan=reduction)
        assert step.remaining <= staged.remaining
        assert store.holdings('paper', 'beta') == {}
        store.close()
        store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: NOW)
        assert executor.capital.advance(account_id='paper', event_id='staged-exit',
            step_id='partial-exit', reduction_plan=reduction) == step
        for saved in store.orders(reduction):
            intent = saved['record'].snapshot.intent
            broker.confirm(intent.client_order_id, intent.quantity, OrderStatus.FILLED)
        broker.mode = 'fill'
        run(executor, reduction)
        run(executor, reduction)
        assert not any(store.holdings('paper', 'alpha').values())
        complete = executor.capital.advance(account_id='paper', event_id='staged-exit',
            step_id='final-exit', reduction_plan=reduction)
        assert complete.status == 'COMPLETE' and complete.remaining == 0
        assert store.cash('paper', 'beta') == D(1890)
    finally:
        store.close()


def test_corrected_short_transfer_reserves_equity_and_unpaid_charge_once(tmp_path):
    from pathlib import Path
    from runpy import run_path
    from factorlab.trading.equity_financing import EconomicCharges

    fixtures = run_path(str(Path(__file__).parents[1] / 'integrations' / 'test_alpaca_signed_execution.py'))
    broker, store, executor = fixtures['setup_engine'](tmp_path,
        policy_changes={'initial_margin_basis': 'broker_equity'})
    try:
        identity = fixtures['decision'](executor, {'SPY': D('-1')})
        fixtures['run'](executor, identity)
        fixtures['run'](executor, identity)
        EconomicCharges(store).record(account_id='paper', charge_id='fee',
            obligation_id='borrow', kind='BORROW_FEE', source='SIMULATED', amount=D(3),
            currency='USD', instrument_id='SPY', effective_at=NOW, attribution_at=NOW,
            owner_weights={'alpha': D(1)}, evidence={'source': 'borrow model', 'ownership': 'alpha at liability time'})
        snapshot = executor.capital.snapshot('paper').strategies[0]
        assert snapshot.cash == D(2000)
        assert snapshot.equity == D(997)
        assert snapshot.occupied == D(500)
        assert snapshot.reserved == D(3)
        assert snapshot.withdrawable == D(497)
        moved = executor.capital.change(account_id='paper', event_id='free-equity',
            source='alpha', destination=None, amount=D(497))
        assert moved.applied == D(497)
        after = executor.capital.snapshot('paper').strategies[0]
        assert after.equity == after.occupied == D(500)
        assert after.withdrawable == 0
        assert store.restricted_short_proceeds('paper', 'alpha') == D(1000)
    finally:
        store.close()


def test_staged_transfer_restart_does_not_touch_unrelated_owner(tmp_path):
    path = tmp_path / 'capital.db'
    funded(path)
    request = dict(account_id='paper', event_id='staged', source='A', destination=None,
                   amount=D(450), mode='STAGED')
    with closing(PortfolioStore(path)) as store:
        manager = open_executor(store).capital
        first = manager.change(**request)
        assert (first.applied, first.remaining) == (D(400), D(50))
        assert store.cash('paper', 'B') == D(300)
    with closing(PortfolioStore(path)) as store:
        manager = open_executor(store).capital
        assert manager.change(**request) == first
        step = manager.advance(account_id='paper', event_id='staged', step_id='advance')
        assert step.applied == 0 and step.remaining == D(50)
        assert manager.advance(account_id='paper', event_id='staged', step_id='advance') == step
        assert store.cash('paper', 'B') == D(300)
