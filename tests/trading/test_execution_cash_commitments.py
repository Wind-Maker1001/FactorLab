from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from factorlab.trading.contracts import (
    AccountSnapshot, AssetBalance, Market, OrderEvent, OrderIntent, OrderSnapshot,
    OrderStatus as S, OrderType, Side,
)
from factorlab.trading.portfolio_execution import (
    DirectOrderCapitalRejected, ExecutionQuote, OrderAbsent, PortfolioExecutor, PortfolioStore,
)

NOW = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)


class Broker:
    def __init__(self):
        self.cash = D(100)
        self.reserved = D(0)
        self.open_orders = ()
        self.events = {}

    def read_account(self):
        return AccountSnapshot(Market.BINANCE_EQUITY, 'paper',
            (AssetBalance('USD', self.cash, self.reserved),), (), self.open_orders, NOW, True)

    def query_order(self, identity):
        if identity not in self.events:
            raise OrderAbsent(identity)
        return self.events[identity]


@pytest.fixture
def setup(tmp_path):
    broker = Broker()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    yield broker, store, executor
    store.close()


def intent(identity, quantity='2', price='10', side=Side.BUY):
    return OrderIntent(Market.BINANCE_EQUITY, identity.upper(), side,
        OrderType.MARKET if price is None else OrderType.LIMIT,
        D(quantity), None if price is None else D(price), identity)


def reserve(executor, order, price=D(10)):
    return executor.create(account_id='paper', strategy_id=order.client_order_id,
        strategy_version='1', trading_session='2026-11-24', weights={},
        owned_symbols=[order.instrument_id], now=NOW, direct_orders=[(order, price)])


@pytest.fixture
def alpaca_setup(setup):
    broker, store, executor = setup
    broker.official_available = D(100)
    broker.official_order_ids = ()
    read_account = broker.read_account

    def snapshot():
        return replace(read_account(), market=Market.ALPACA_US_EQUITY,
            official_available=broker.official_available,
            official_order_ids=broker.official_order_ids)

    broker.read_account = snapshot
    return broker, store, executor


def alpaca_intent(identity, quantity='2', price='10'):
    return replace(intent(identity, quantity, price), market=Market.ALPACA_US_EQUITY)


def recover(executor, identity):
    with executor.store.transaction():
        plan = executor.store.plan(identity)
        executor._recover(plan, executor.adapter.query_order)
        executor.store.save_plan(plan)


def available(executor, broker, quotes=None):
    return executor._available_cash(broker.read_account(), quotes or {},
        dict(account='paper', strategy='reader', session='2026-11-24'), NOW, None)


@pytest.mark.parametrize('sell_pending', [False, True])
def test_external_freeze_is_additive_to_unsubmitted_local_buy(setup, sell_pending):
    broker, store, executor = setup
    reserve(executor, intent('local'))
    broker.reserved = D(35)
    if sell_pending:
        broker.open_orders = (OrderSnapshot(intent('foreign-sell', '9', side=Side.SELL), S.SUBMITTED),)
    assert executor._cash_commitments(broker.read_account()) == (D(55), D(1))
    assert available(executor, broker) == (D(45), '')
    assert not store.portfolio_order('local')['attempted']


@pytest.mark.parametrize('official,expected', [('50', '80'), ('10', '70')])
def test_broker_overlap_uses_freeze_floor_and_adds_only_absent_local_orders(setup, official, expected):
    broker, _, executor = setup
    registered = intent('registered')
    reserve(executor, registered)
    reserve(executor, intent('outbox', '3'))
    broker.open_orders = (OrderSnapshot(registered, S.SUBMITTED),
                          OrderSnapshot(intent('foreign', '2'), S.SUBMITTED))
    broker.reserved = D(official)
    assert executor._cash_commitments(broker.read_account()) == (D(expected), D(1))
    assert available(executor, broker) == (D(100) - D(expected), '')


def test_partial_fill_and_cancel_release_cash_once_across_repeated_reopens(setup, tmp_path):
    broker, store, executor = setup
    order = intent('partial', '4')
    plan = reserve(executor, order)
    reserve(executor, intent('outbox'))
    broker.cash = D(90)
    broker.reserved = D(30)
    broker.open_orders = (OrderSnapshot(order, S.PARTIALLY_FILLED, D(1)),)
    broker.events['partial'] = OrderEvent('partial', 'venue-partial', S.PARTIALLY_FILLED,
        D(1), D(10), NOW, 'official fill', 'partial-fill')
    recover(executor, plan)
    assert executor._cash_commitments(broker.read_account()) == (D(50), D(1))
    assert available(executor, broker) == (D(40), '')
    broker.events['partial'] = replace(broker.events['partial'], status=S.CANCELED,
                                     event_id='partial-cancel')
    broker.open_orders = ()
    broker.reserved = D(0)
    recover(executor, plan)
    assert available(executor, broker) == (D(70), '')
    for _ in range(2):
        with_reopened = PortfolioStore(tmp_path / 'portfolio.sqlite')
        try:
            restored = PortfolioExecutor(broker, with_reopened, clock=lambda: NOW)
            recover(restored, plan)
            assert restored._cash_commitments(broker.read_account()) == (D(20), D(1))
            assert available(restored, broker) == (D(70), '')
            assert with_reopened.holdings('paper', 'partial')['PARTIAL'] == D(1)
        finally:
            with_reopened.close()


@pytest.mark.parametrize('fee', ['0', '.1'])
@pytest.mark.parametrize('excess', [False, True])
def test_direct_admission_matches_available_cash_including_fee(setup, fee, excess):
    broker, _, executor = setup
    if D(fee):
        executor.capital_policy.configure(account_id='paper', currency='USD',
                                          budget=D(100), fee_rate=D(fee))
        for owner, capital in (('outbox', D(25)), ('candidate', D(75))):
            executor.allocate(account_id='paper', strategy_id=owner, allocation_id=owner + '-capital',
                              capital=capital, initial_cash=capital, official_equity=D(100))
            executor.capital_policy.bind(account_id='paper', strategy_id=owner,
                instance_id=owner, allocation_id=owner + '-capital')
    reserve(executor, intent('outbox'))
    broker.reserved = D(34)
    expected = D(40) if D(fee) else D(46)
    assert available(executor, broker) == (expected, '')
    order = intent('candidate', str(expected + (D('.01') if excess else D(0))), '1')
    if excess:
        with pytest.raises(DirectOrderCapitalRejected, match='available account cash'):
            reserve(executor, order, D(1))
        assert available(executor, broker) == (expected, '')
    else:
        reserve(executor, order, D(1))
        assert available(executor, broker) == (D(0), '')


@pytest.mark.parametrize('quote_kind', ['missing', 'stale', 'valid'])
def test_foreign_market_buy_requires_valid_quote_for_cash_availability(setup, quote_kind):
    broker, _, executor = setup
    broker.open_orders = (OrderSnapshot(intent('foreign', '3', None), S.SUBMITTED),)
    timestamp = NOW - timedelta(hours=1) if quote_kind == 'stale' else NOW
    quotes = {} if quote_kind == 'missing' else {'FOREIGN': ExecutionQuote(
        'FOREIGN', D(11), D(12), timestamp, timestamp, '2026-11-24', 'test')}
    expected = (D(64), '') if quote_kind == 'valid' else (D(0), 'UNPRICED_FOREIGN_BUY_RESERVATION')
    assert available(executor, broker, quotes) == expected
    with pytest.raises(ValueError, match='unpriced foreign order risk'):
        reserve(executor, intent('candidate', '1'))


@pytest.mark.parametrize('official_available,expected', [('100', '100'), ('75', '75')])
def test_alpaca_excluded_projection_releases_candidate_but_not_official_freeze(
        alpaca_setup, official_available, expected):
    broker, _, executor = alpaca_setup
    candidate = alpaca_intent('candidate', '6')
    reserve(executor, candidate)
    broker.open_orders = (OrderSnapshot(candidate, S.NEW),)
    broker.reserved = D(60)
    broker.official_available = D(official_available)
    account = broker.read_account()
    assert executor._cash_commitments(account) == (D(160) - D(official_available), D(1))
    assert executor._cash_commitments(account, exclude_id='candidate') == (
        D(100) - D(official_available), D(1))
    assert executor._available_cash(account, {},
        dict(account='paper', strategy='candidate', session='2026-11-24'),
        NOW, None, exclude_id='candidate') == (D(expected), '')


@pytest.mark.parametrize('official_available,expected', [('65', '65'), ('90', '50')])
def test_alpaca_official_orders_overlap_freeze_but_projections_and_outbox_are_additive(
        alpaca_setup, official_available, expected):
    broker, _, executor = alpaca_setup
    official = alpaca_intent('official')
    projection = alpaca_intent('projection')
    reserve(executor, official)
    reserve(executor, projection)
    reserve(executor, alpaca_intent('outbox', '1'))
    broker.open_orders = (OrderSnapshot(official, S.SUBMITTED),
                          OrderSnapshot(projection, S.NEW))
    broker.official_order_ids = ('official',)
    broker.reserved = D(40)
    broker.official_available = D(official_available)
    assert executor._cash_commitments(broker.read_account()) == (D(expected), D(1))
    assert available(executor, broker) == (D(100) - D(expected), '')


@pytest.mark.parametrize('excess', [False, True])
def test_alpaca_direct_admission_counts_projection_plus_external_freeze(alpaca_setup, excess):
    broker, _, executor = alpaca_setup
    projection = alpaca_intent('projection')
    reserve(executor, projection)
    broker.open_orders = (OrderSnapshot(projection, S.NEW),)
    broker.reserved = D(20)
    broker.official_available = D(65)
    assert available(executor, broker) == (D(45), '')
    candidate = alpaca_intent('candidate', '45.01' if excess else '45', '1')
    if excess:
        with pytest.raises(DirectOrderCapitalRejected, match='available account cash'):
            reserve(executor, candidate, D(1))
        assert available(executor, broker) == (D(45), '')
    else:
        reserve(executor, candidate, D(1))
        assert executor._cash_commitments(broker.read_account()) == (D(100), D(1))
        assert available(executor, broker) == (D(0), '')


@pytest.mark.parametrize('terminal_status', [S.FILLED, S.CANCELED])
def test_stale_broker_market_order_retains_price_after_local_terminal_state(setup, terminal_status):
    broker, store, executor = setup
    order = intent('stale-market', '3', None)
    reserve(executor, order, D(10))
    saved = store.portfolio_order(order.client_order_id)
    filled = D(3) if terminal_status == S.FILLED else D(1)
    saved['record'] = replace(saved['record'], confirmed_status=terminal_status,
        snapshot=replace(saved['record'].snapshot, status=terminal_status,
                         cumulative_filled_quantity=filled))
    with store.transaction():
        store.save_order(saved)
    broker.open_orders = (OrderSnapshot(order, S.PARTIALLY_FILLED, D(1)),)
    assert executor._cash_commitments(broker.read_account()) == (D(20), D(1))
    assert executor._cash_commitments(broker.read_account(),
        market_prices={order.instrument_id: D(25)}) == (D(20), D(1))
    assert available(executor, broker) == (D(80), '')


@pytest.mark.parametrize('broker_visible', [False, True])
def test_local_market_buy_retains_original_reservation_price(setup, broker_visible):
    broker, _, executor = setup
    order = intent('local-market', '3', None)
    reserve(executor, order, D(10))
    if broker_visible:
        broker.open_orders = (OrderSnapshot(order, S.SUBMITTED),)
    quote = ExecutionQuote(order.instrument_id, D(24), D(25), NOW, NOW, '2026-11-24', 'test')
    assert executor._cash_commitments(broker.read_account(),
        market_prices={order.instrument_id: D(25)}) == (D(30), D(1))
    assert available(executor, broker, {order.instrument_id: quote}) == (D(70), '')
    assert available(executor, broker) == (D(70), '')
