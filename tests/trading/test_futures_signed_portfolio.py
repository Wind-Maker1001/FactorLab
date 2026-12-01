from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.trading.capital import CapitalPolicyMode
from factorlab.trading.contracts import (
    AccountSnapshot, AssetBalance, Market, OrderEvent, OrderSnapshot,
    OrderStatus, OrderType, Position, Side,
)
from factorlab.trading.portfolio_execution import (
    ExecutionQuote, InstrumentRules, OrderAbsent, PortfolioExecutor, PortfolioStore,
)
from factorlab.trading.portfolio_risk import FuturesMarginPolicy, PortfolioRiskLimits

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
ZERO = D(0)


class FuturesExchange:
    """Independent wallet/PnL arithmetic for the shared executor's offline tests."""

    def __init__(self):
        self.now = NOW
        self.wallet = D(1000)
        self.mark = D(10)
        self.positions, self.bases, self.orders, self.events = {}, {}, {}, {}
        self.posts = []
        self.mode = 'fill'
        self.payments = []
        self.available = None
        self.fee_rate = ZERO

    def read_account(self):
        unrealized = sum((q * (self.mark - self.bases[s]) for s, q in self.positions.items()), ZERO)
        gross = sum((abs(q) * self.mark for q in self.positions.values()), ZERO)
        initial, maintenance = gross / 5, gross / 100
        available = self.wallet + unrealized - initial if self.available is None else self.available
        return AccountSnapshot(Market.BINANCE_USDM, 'demo',
            (AssetBalance('USDT', self.wallet, self.wallet - available),),
            tuple(Position(s, q, self.bases[s], self.mark, 'USDT')
                  for s, q in self.positions.items() if q),
            tuple(OrderSnapshot(i, self.events[k].status, self.events[k].cumulative_filled_quantity)
                  for k, i in self.orders.items()
                  if self.events[k].status not in {OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED}),
            self.now, True, official_equity=self.wallet + unrealized,
            official_cash=self.wallet, official_available=available,
            initial_margin=initial, maintenance_margin=maintenance,
            unrealized_pnl=unrealized, official_order_ids=tuple(
                k for k, e in self.events.items() if e.status not in {OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED}),
            initial_requirements={s: D('.2') for s, q in self.positions.items() if q},
            maintenance_requirements={s: D('.01') for s, q in self.positions.items() if q})

    def margin_facts(self):
        return SimpleNamespace(account_id='demo', observed_at=self.now, source_complete=True)

    def funding_events(self):
        return tuple(self.payments)

    def funding_coverage(self):
        return dict(complete=True, covered_from_ms=int(NOW.timestamp() * 1000),
                    covered_through_ms=int(self.now.timestamp() * 1000))

    def query_order(self, key):
        if key not in self.events:
            raise OrderAbsent(key)
        return self.events[key]

    def confirm(self, key, quantity, status):
        intent = self.orders[key]
        previous = self.events.get(key)
        delta = quantity - (previous.cumulative_filled_quantity if previous else ZERO)
        signed = delta if intent.side is Side.BUY else -delta
        symbol = intent.instrument_id
        held = self.positions.get(symbol, ZERO)
        basis = self.bases.get(symbol, self.mark)
        if held * signed < ZERO:
            closing = min(abs(held), abs(signed))
            self.wallet += closing * (self.mark - basis) * (1 if held > ZERO else -1)
        resulting = held + signed
        if held * signed >= ZERO and resulting:
            self.bases[symbol] = (abs(held) * basis + abs(signed) * self.mark) / abs(resulting)
        elif resulting * held <= ZERO:
            self.bases[symbol] = self.mark
        self.positions[symbol] = resulting
        fee = delta * self.mark * self.fee_rate
        self.wallet -= fee
        event = OrderEvent(key, 'exchange-' + key, status, quantity,
            self.mark if delta else None, self.now, 'offline-futures',
            f'{key}:{quantity}:{status.value}',
            cumulative_fee=(previous.cumulative_fee if previous else ZERO) + fee,
            cumulative_filled_notional=(previous.cumulative_filled_notional if previous else ZERO) + delta * self.mark)
        self.events[key] = event
        return event

    def submit_order(self, intent):
        self.posts.append(intent)
        self.orders[intent.client_order_id] = intent
        if self.mode == 'reject':
            return self.confirm(intent.client_order_id, ZERO, OrderStatus.REJECTED)
        partial = self.mode == 'partial'
        result = self.confirm(intent.client_order_id, intent.quantity / 2 if partial else intent.quantity,
                              OrderStatus.PARTIALLY_FILLED if partial else OrderStatus.FILLED)
        if self.mode == 'timeout':
            raise TimeoutError('lost acknowledgement')
        return result

    def cancel_order(self, key):
        return self.confirm(key, self.events[key].cumulative_filled_quantity, OrderStatus.CANCELED)


def engine(tmp_path, *, fee_rate=ZERO):
    exchange = FuturesExchange()
    store = PortfolioStore(tmp_path / 'futures.sqlite')
    executor = PortfolioExecutor(exchange, store, quote_currency='USDT', clock=lambda: exchange.now)
    policy = store.capital_policy
    policy.configure(account_id='demo', currency='USDT', budget=D(1000), fee_rate=fee_rate,
                     mode=CapitalPolicyMode.SHARED_SAME_DIRECTION)
    executor.allocate(account_id='demo', strategy_id='alpha', allocation_id='alpha-usdt',
                      capital=D(100), initial_cash=D(100), official_equity=D(1000))
    policy.bind(account_id='demo', strategy_id='alpha', instance_id='alpha', allocation_id='alpha-usdt')
    executor.configure_portfolio_risk('demo', PortfolioRiskLimits(
        futures_margin={'alpha': FuturesMarginPolicy(D(100), D(100), D(50), maintenance_rate=D('.01'), allow_short=True)}))
    return exchange, store, executor


def plan(executor, weights, key='one', owner='alpha', deltas=None):
    return executor.create(account_id='demo', strategy_id=owner, strategy_version='1',
        trading_session='session', rebalance_id=key, weights=weights,
        quantity_deltas=deltas, owned_symbols=('A', 'B'), now=executor.clock())


def advance(executor, key):
    exchange = executor.adapter
    quotes = {s: ExecutionQuote(s, exchange.mark, exchange.mark, exchange.now, exchange.now,
                                'session', 'offline') for s in ('A', 'B')}
    rules = {s: InstrumentRules(D(1), D(1), time_in_force='GTC') for s in quotes}
    return executor.run_once(key, equity=exchange.read_account().official_equity,
                             quotes=quotes, rules=rules, now=exchange.now)


@pytest.mark.parametrize('weights,expected', [
    ({'A': D('.5')}, {'A': D(5), 'B': ZERO}),
    ({'A': D('-.5')}, {'A': D(-5), 'B': ZERO}),
    ({'A': D('.5'), 'B': D('-.5')}, {'A': D(5), 'B': D(-5)}),
])
def test_signed_targets_and_independent_nav(tmp_path, weights, expected):
    exchange, store, executor = engine(tmp_path)
    try:
        key = plan(executor, weights)
        advance(executor, key)
        assert advance(executor, key).phase == 'COMPLETE'
        assert store.holdings('demo', 'alpha') == expected
        assert exchange.wallet == D(1000)
        assert executor.report(key, official_equity=D(1000), derivatives=True).economic_nav == D(100)
        assert all(not intent.reduce_only for intent in exchange.posts)
    finally:
        store.close()


@pytest.mark.parametrize('first,second', [(D('.5'), D('-.5')), (D('-.5'), D('.5'))])
def test_reversal_requires_confirmed_close_and_restart(tmp_path, first, second):
    exchange, store, executor = engine(tmp_path)
    first_key = plan(executor, {'A': first})
    advance(executor, first_key)
    advance(executor, first_key)
    second_key = plan(executor, {'A': second}, 'reverse')
    exchange.mode = 'partial'
    advance(executor, second_key)
    assert len(exchange.posts) == 2
    close = exchange.posts[-1]
    assert close.reduce_only
    advance(executor, second_key)
    assert len(exchange.posts) == 2
    store.close()
    store = PortfolioStore(tmp_path / 'futures.sqlite')
    executor = PortfolioExecutor(exchange, store, quote_currency='USDT', clock=lambda: exchange.now)
    try:
        exchange.mode = 'fill'
        exchange.confirm(close.client_order_id, close.quantity, OrderStatus.FILLED)
        advance(executor, second_key)
        assert len(exchange.posts) == 3
        assert not exchange.posts[-1].reduce_only
        assert advance(executor, second_key).phase == 'COMPLETE'
        assert store.holdings('demo', 'alpha')['A'] == second * 10
        advance(executor, second_key)
        assert len(exchange.posts) == 3
    finally:
        store.close()


def test_zero_closes_but_omission_preserves_inventory(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        first = plan(executor, {'A': D('.5'), 'B': D('-.5')})
        advance(executor, first)
        advance(executor, first)
        second = plan(executor, {'A': ZERO}, 'close')
        advance(executor, second)
        assert advance(executor, second).phase == 'COMPLETE'
        assert store.holdings('demo', 'alpha') == {'A': ZERO, 'B': D(-5)}
        assert exchange.posts[-1].reduce_only
    finally:
        store.close()


def test_margin_insufficiency_blocks_both_opening_sides(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        exchange.available = ZERO
        key = plan(executor, {'A': D('-.5')})
        with pytest.raises(ValueError, match='FUTURES_AVAILABLE_MARGIN_LIMIT'):
            advance(executor, key)
        assert not exchange.posts
    finally:
        store.close()


def test_opening_margin_includes_fee_reservation(tmp_path):
    exchange, store, executor = engine(tmp_path, fee_rate=D('.001'))
    try:
        exchange.available = D('50.01')
        key = plan(executor, {'A': D('-.5')})
        with pytest.raises(ValueError, match='FUTURES_AVAILABLE_MARGIN_LIMIT'):
            advance(executor, key)
        assert not exchange.posts
    finally:
        store.close()


def test_short_mark_pnl_realization_and_fees_are_not_sale_proceeds(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        exchange.fee_rate = D('.001')
        key = plan(executor, {}, deltas={'A': D(-5)})
        advance(executor, key)
        advance(executor, key)
        assert exchange.wallet == D('999.95')
        exchange.mark = D(12)
        report = executor.report(key, official_equity=exchange.read_account().official_equity, derivatives=True)
        assert report.economic_nav == D('89.95')
        close = plan(executor, {}, 'close-pnl', deltas={'A': D(5)})
        advance(executor, close)
        advance(executor, close)
        assert exchange.wallet == D('989.89')
        assert exchange.read_account().initial_margin == ZERO
        report = executor.report(close, official_equity=exchange.wallet, derivatives=True)
        assert report.economic_nav == D('89.89')
    finally:
        store.close()


@pytest.mark.parametrize('payment', [D('-2'), D('2')])
def test_actual_funding_is_attributed_once_at_settlement(tmp_path, payment):
    from factorlab.trading.capital_funding import attribute_funding
    from factorlab.trading.contracts import FundingEvent
    exchange, store, executor = engine(tmp_path)
    try:
        key = plan(executor, {}, deltas={'A': D(-5)})
        advance(executor, key)
        advance(executor, key)
        exchange.now += timedelta(seconds=1)
        event = FundingEvent('demo', 'settlement', 'A', 'USDT', 'FUNDING_FEE', payment,
                             exchange.now, 'official-offline-fixture', 'settlement')
        exchange.payments = [event, event]
        exchange.wallet += payment
        before = attribute_funding(store, 'demo', exchange.payments, exchange.funding_coverage(), NOW)
        assert dict(before.amounts)['alpha'] == ZERO
        settled = attribute_funding(store, 'demo', exchange.payments,
                                    exchange.funding_coverage(), exchange.now)
        assert settled.complete
        assert dict(settled.amounts)['alpha'] == payment
        assert len(settled.allocations) == 1
        assert executor._funding_adjustment(exchange.read_account(), 'alpha') == min(ZERO, payment)
        assert exchange.wallet == D(1000) + payment
    finally:
        store.close()


def test_same_direction_owners_and_no_opposite_internal_netting(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        executor.allocate(account_id='demo', strategy_id='beta', allocation_id='beta-usdt',
                          capital=D(100), initial_cash=D(100), official_equity=D(1000))
        store.capital_policy.bind(account_id='demo', strategy_id='beta', instance_id='beta',
                                 allocation_id='beta-usdt')
        limits, _ = store.portfolio_risk.config('demo')
        executor.configure_portfolio_risk('demo', replace(limits,
            futures_margin=dict(limits.futures_margin, beta=limits.futures_margin['alpha'])))
        for owner in ('alpha', 'beta'):
            key = plan(executor, {'A': D('-.5')}, owner=owner)
            advance(executor, key)
            advance(executor, key)
            assert store.holdings('demo', owner)['A'] == D(-5)
            assert executor.report(key, official_equity=exchange.wallet, derivatives=True).economic_nav == D(100)
        assert exchange.positions['A'] == D(-10)
        reverse = plan(executor, {'A': D('.5')}, 'opposite')
        advance(executor, reverse)
        with pytest.raises(ValueError, match='opposite|direction'):
            advance(executor, reverse)
        assert store.holdings('demo', 'beta')['A'] == D(-5)
    finally:
        store.close()


def test_extreme_mark_does_not_prevent_owned_zero_target_exit(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        opened = plan(executor, {'A': D('-.5')})
        advance(executor, opened)
        advance(executor, opened)
        exchange.mark = D(100)
        assert executor.report(opened, official_equity=D(550), derivatives=True).economic_nav == D(-350)
        close = plan(executor, {'A': ZERO}, 'extreme-close')
        advance(executor, close)
        assert advance(executor, close).phase == 'COMPLETE'
        assert store.holdings('demo', 'alpha')['A'] == ZERO
        assert exchange.wallet == D(550)
        assert exchange.read_account().initial_margin == ZERO
    finally:
        store.close()


@pytest.mark.parametrize('limits,reason', [
    ({'max_net_exposure': D(10)}, 'PORTFOLIO_NET_EXPOSURE_LIMIT'),
    ({'max_leverage': D('.01')}, 'PORTFOLIO_LEVERAGE_LIMIT'),
])
def test_account_net_and_leverage_limits_apply_before_dispatch(tmp_path, limits, reason):
    exchange, store, executor = engine(tmp_path)
    try:
        current, _ = store.portfolio_risk.config('demo')
        executor.configure_portfolio_risk('demo', replace(current, **limits))
        key = plan(executor, {'A': D('-.5')})
        result = advance(executor, key)
        assert reason in result.reasons.values()
        assert not exchange.posts
    finally:
        store.close()


def test_unfilled_short_and_partial_fill_keep_budget_reserved(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        exchange.mode = 'partial'
        key = plan(executor, {'A': D('-.5')})
        advance(executor, key)
        snapshot = store.capital_policy.snapshot('demo', 'alpha')
        assert snapshot.reserved == D(25)
        assert exchange.read_account().initial_margin == D(5)
        child = exchange.posts[0]
        exchange.confirm(child.client_order_id, child.quantity, OrderStatus.FILLED)
        advance(executor, key)
        assert store.capital_policy.snapshot('demo', 'alpha').reserved == ZERO
        assert exchange.read_account().initial_margin == D(10)
    finally:
        store.close()


def test_rejected_short_releases_reservation_without_replacement(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        exchange.mode = 'reject'
        key = plan(executor, {'A': D('-.5')})
        advance(executor, key)
        advance(executor, key)
        assert len(exchange.posts) == 1
        assert not any(store.holdings('demo', 'alpha').values())
        assert store.capital_policy.snapshot('demo', 'alpha').reserved == ZERO
        assert exchange.read_account().initial_margin == ZERO
        assert exchange.wallet == D(1000)
    finally:
        store.close()


def test_partial_short_cancellation_releases_only_unfilled_budget(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        exchange.mode = 'partial'
        key = plan(executor, {'A': D('-.5')})
        advance(executor, key)
        child = exchange.posts[0]
        executor.cancel(key, child.client_order_id)
        assert store.holdings('demo', 'alpha')['A'] == D('-2.5')
        assert store.capital_policy.snapshot('demo', 'alpha').reserved == ZERO
        assert exchange.read_account().initial_margin == D(5)
        advance(executor, key)
        assert len(exchange.posts) == 1
        assert exchange.wallet == D(1000)
    finally:
        store.close()


@pytest.mark.parametrize('kind', ['weight', 'delta', 'zero'])
def test_funding_loss_weight_sizing_and_funding_independent_exits(tmp_path, kind):
    from factorlab.trading.contracts import FundingEvent
    exchange, store, executor = engine(tmp_path)
    try:
        opened = plan(executor, {'A': D('.5')})
        advance(executor, opened)
        assert advance(executor, opened).phase == 'COMPLETE'
        exchange.now += timedelta(seconds=1)
        exchange.payments = [FundingEvent('demo', 'settlement', 'A', 'USDT',
            'FUNDING_FEE', D('-10'), exchange.now, 'official-offline-fixture', 'settlement')]
        exchange.wallet -= D(10)
        assert store.cash('demo', 'alpha', reserve=False) == D(50)
        assert executor._funding_adjustment(exchange.read_account(), 'alpha') == D(-10)
        if kind == 'zero':
            exchange.funding_coverage = lambda: dict(complete=False)
            key = plan(executor, {'A': ZERO}, 'zero-after-funding')
            expected = ZERO
        elif kind == 'delta':
            key = plan(executor, {}, 'delta-after-funding', deltas={'A': D(4)})
            expected = D(9)
        else:
            key = plan(executor, {'A': D(1)}, 'weight-after-funding')
            expected = D(9)
        advance(executor, key)
        assert advance(executor, key).phase == 'COMPLETE'
        assert store.holdings('demo', 'alpha')['A'] == expected
        assert len(exchange.posts) == 2
        if kind == 'weight':
            assert store.plan(key)['equity'] == D(90)
            assert exchange.posts[-1].quantity == D(4)
        if kind == 'zero':
            assert exchange.posts[-1].reduce_only
    finally:
        store.close()


def test_incomplete_funding_does_not_block_concurrent_reduce_only(tmp_path):
    from factorlab.trading.contracts import OrderIntent
    exchange, store, executor = engine(tmp_path)
    try:
        initial = plan(executor, {'A': D('.2')}, 'initial')
        advance(executor, initial)
        assert advance(executor, initial).phase == 'COMPLETE'
        assert store.holdings('demo', 'alpha')['A'] == D(2)

        def direct(key, intent):
            return executor.create(account_id='demo', strategy_id='alpha',
                strategy_version='1', trading_session='session', rebalance_id=key,
                weights={}, owned_symbols=('A', 'B'), now=exchange.now,
                direct_orders=((intent, D(10)),), concurrent_direct_orders=True)

        opening = OrderIntent(Market.BINANCE_USDM, 'B', Side.BUY,
            OrderType.LIMIT, D(2), D(10), 'working-B', time_in_force='GTC')
        opening_key = direct('working-B-plan', opening)
        exchange.mode = 'partial'
        advance(executor, opening_key)
        assert exchange.events['working-B'].status is OrderStatus.PARTIALLY_FILLED
        closing = OrderIntent(Market.BINANCE_USDM, 'A', Side.SELL,
            OrderType.LIMIT, D(2), D(10), 'close-A', time_in_force='GTC', reduce_only=True)
        closing_key = direct('close-A-plan', closing)
        exchange.margin_facts = lambda: SimpleNamespace(
            account_id='demo', observed_at=exchange.now, source_complete=False)
        exchange.mode = 'fill'
        posts_before = len(exchange.posts)
        advance(executor, closing_key)
        assert len(exchange.posts) == posts_before + 1
        assert exchange.posts[-1].client_order_id == 'close-A'
    finally:
        store.close()


def test_unknown_acknowledgement_is_queried_without_duplicate_submit(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        exchange.mode = 'timeout'
        key = plan(executor, {'A': D('-.5')})
        advance(executor, key)
        exchange.mode = 'fill'
        assert advance(executor, key).phase == 'COMPLETE'
        assert len(exchange.posts) == 1
        assert store.holdings('demo', 'alpha')['A'] == D(-5)
    finally:
        store.close()
