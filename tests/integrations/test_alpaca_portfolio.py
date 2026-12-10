from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.portfolio import AlpacaPortfolioRunner
from factorlab.trading.contracts import AccountSnapshot, AssetBalance, Market, OrderStatus as S, Position
from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules, PortfolioStore

NOW = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)


class Missing(LookupError):
    pass


class Adapter:
    def __init__(self):
        self.orders = {}
        self.store = SimpleNamespace(order=self.orders.get, get=lambda key: None)
        self.details = {}
        self.activities = {}
        self.cash = D(100)
        self.positions = {}
        self.posts = []
        self.publish_activities = True
        self.die_after_post = False

    def recover(self):
        return self.read_account()

    def read_account(self):
        return AccountSnapshot(Market.BINANCE_EQUITY, 'paper', (AssetBalance('USD', self.cash),),
            tuple(Position(s, q, D(10), D(10), 'USD') for s, q in self.positions.items()), (), NOW, True)

    def read_account_details(self):
        return SimpleNamespace(account_id='paper', equity=D(100), cash=self.cash, buying_power=D(200))

    def submit_order(self, intent, *, reservation_price):
        assert intent.client_order_id not in self.orders
        self.orders[intent.client_order_id] = intent
        self.posts.append(intent)
        quantity, price = intent.quantity, intent.limit_price
        self.cash -= quantity * price
        self.positions[intent.instrument_id] = quantity
        self.details[intent.client_order_id] = dict(client_order_id=intent.client_order_id,
            exchange_order_id='official-' + intent.client_order_id, status=S.FILLED,
            filled_quantity=quantity, filled_avg_price=price.quantize(D('.01')),
            cumulative_filled_notional=quantity * price.quantize(D('.01')), observed_at=NOW)
        self.activities[intent.client_order_id] = [dict(id='activity-' + intent.client_order_id,
            order_id='official-' + intent.client_order_id, qty=str(quantity), price=str(price),
            symbol=intent.instrument_id, side='buy', transaction_time=NOW.isoformat())]
        if self.die_after_post:
            raise SystemExit('E01 consumed response; E03 has not committed it')
        # A different consumer has already consumed all fills. Its incremental
        # OrderEvent would now have fill_price=None; the bridge must not use it.
        return None

    def read_order_details(self, identity):
        if identity not in self.details:
            raise Missing(identity)
        return self.details[identity]

    def read_order_executions(self, identity):
        return self.activities[identity] if self.publish_activities else []


def inputs():
    return dict(quotes={'AAPL': ExecutionQuote('AAPL', D('10.1234'), D('10.1234'),
        NOW, NOW, 'test-session', 'official-test-fixture')},
        rules={'AAPL': InstrumentRules(D('.001'), D(1))})


def create(runner):
    return runner.executor.create(account_id='paper', strategy_id='ALP-E03 TEST', strategy_version='1',
        trading_session='test-session', weights={'AAPL': D('.5')}, owned_symbols={'AAPL'}, now=NOW)


def test_bridge_restores_cash_exact_fill_after_e01_consumed_response(tmp_path):
    path = tmp_path / 'portfolio.sqlite'
    adapter = Adapter()
    store = PortfolioStore(path)
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    adapter.die_after_post = True
    with pytest.raises(SystemExit):
        runner.run_once(identity, **inputs())
    store.close()
    adapter.die_after_post = False
    recovered = PortfolioStore(path)
    runner = AlpacaPortfolioRunner(adapter, recovered, order_not_found=Missing, clock=lambda: NOW)
    assert runner.run_once(identity, **inputs()).phase == 'COMPLETE'
    assert len(adapter.posts) == 1
    order = recovered.orders(identity)[0]
    assert order['filled_notional'] == adapter.posts[0].quantity * D('10.1234')
    report = runner.report(identity)
    assert report.traded_notional == order['filled_notional']
    assert report.initial_capital == 100
    assert report.official_cash == adapter.cash
    assert report.tracking_error > 0
    assert recovered.plan(identity)['report']['traded_notional'] == report.traded_notional
    recovered.close()


def test_exact_notional_survives_nonterminating_average_and_requery(tmp_path):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    adapter.die_after_post = True
    with pytest.raises(SystemExit):
        runner.run_once(identity, **inputs())
    client_id = adapter.posts[0].client_order_id
    adapter.details[client_id].update(status=S.PARTIALLY_FILLED, filled_quantity=D(3))
    activity = adapter.activities[client_id][0]
    adapter.activities[client_id] = [dict(activity, id='fill-a', qty='1', price='10'),
        dict(activity, id='fill-b', qty='2', price='11')]
    adapter.positions['AAPL'] = D(3)
    adapter.cash = D(68)
    with store.transaction():
        plan = store.plan(identity)
        order = store.orders(identity)[0]
        runner.executor._accept(plan, order, runner.bridge.query_order(client_id))
    assert store.orders(identity)[0]['filled_notional'] == D(32)
    assert runner.bridge.query_order(client_id).fill_price is None
    report = runner.report(identity)
    assert report.traded_notional == D(32)
    assert report.positions[0].owned_cost_basis == D(32)
    store.close()


def test_http_rejection_replay_uses_stable_event_time(tmp_path):
    from datetime import timedelta
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    runner.executor.clock = lambda: NOW + timedelta(seconds=6)
    runner.run_once(identity, **inputs())
    client_id = store.orders(identity)[0]['record'].snapshot.intent.client_order_id
    adapter.store.get = lambda key: {'status': 422}
    event = runner.bridge.query_order(client_id)
    with store.transaction():
        runner.executor._accept(store.plan(identity), store.orders(identity)[0], event)
    runner.bridge.clock = lambda: NOW + timedelta(seconds=10)
    assert runner.bridge.query_order(client_id) == event
    runner.executor.cancel(identity, client_id)
    store.close()


def test_lagging_activities_block_without_fabricated_price_or_duplicate(tmp_path):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    adapter.publish_activities = False
    assert runner.run_once(identity, **inputs()).phase == 'WAITING'
    assert runner.run_once(identity, **inputs()).phase == 'WAITING'
    assert len(adapter.posts) == 1
    assert store.orders(identity)[0].get('filled_notional', D(0)) == 0
    adapter.publish_activities = True
    assert runner.run_once(identity, **inputs()).phase == 'COMPLETE'
    assert len(adapter.posts) == 1
    store.close()


def test_committed_marker_before_entering_e01_can_resume_first_post(tmp_path):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    # Kill at the executor's second transaction, after intent preparation but
    # before it can enter the adapter's admission journal.
    original = runner.bridge.query_order
    count = 0

    def die_before_http(client_id):
        nonlocal count
        count += 1
        if count == 2:
            raise SystemExit('between committed marker and E01 entry')
        return original(client_id)

    runner.bridge.query_order = die_before_http
    with pytest.raises(SystemExit):
        runner.run_once(identity, **inputs())
    assert store.orders(identity)[0]['attempted']
    assert not adapter.posts
    runner.bridge.query_order = original
    runner.run_once(identity, **inputs())
    assert len(adapter.posts) == 1
    store.close()


def test_activity_symbol_identity_is_enforced(tmp_path):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    runner.run_once(identity, **inputs())
    client_id = adapter.posts[0].client_order_id
    adapter.activities[client_id][0]['symbol'] = 'QQQ'
    with pytest.raises(ValueError, match='another instrument'):
        runner.bridge.query_order(client_id)
    store.close()


@pytest.mark.parametrize('activity_side', ['sell', 'sell_short'])
def test_short_fill_activity_recovers_as_original_sell_order(activity_side):
    from factorlab.integrations.alpaca.portfolio import AlpacaPortfolioAdapter
    from factorlab.trading.contracts import Side

    intent = SimpleNamespace(instrument_id='AAPL', side=Side.SELL, extended_hours=False)
    snapshot = SimpleNamespace(intent=intent, cumulative_filled_quantity=D(0))
    store = SimpleNamespace(portfolio_order=lambda _: {
        'record': SimpleNamespace(snapshot=snapshot), 'filled_notional': D(0)})
    adapter = Adapter()
    adapter.details['short-order'] = dict(client_order_id='short-order',
        exchange_order_id='official-short', status=S.FILLED,
        filled_quantity=D(2), observed_at=NOW)
    adapter.activities['short-order'] = [dict(id='short-fill', order_id='official-short',
        symbol='AAPL', side=activity_side, qty='2', price='10.1234')]
    bridge = AlpacaPortfolioAdapter(adapter, store, order_not_found=Missing)

    event = bridge.query_order('short-order')
    assert event.status == S.FILLED
    assert event.cumulative_filled_quantity == D(2)
    assert event.fill_price == D('10.1234')
    assert event.cumulative_filled_notional == D('20.2468')
    assert not adapter.posts

    adapter.activities['short-order'][0]['side'] = 'buy'
    with pytest.raises(ValueError, match='another instrument or order'):
        bridge.query_order('short-order')


def test_market_data_binding_keeps_invalid_symbol_isolated():
    from datetime import timedelta
    from factorlab.integrations.alpaca.portfolio import portfolio_quote
    quote = SimpleNamespace(instrument=SimpleNamespace(instrument_id='us:aapl', symbol='AAPL'),
        bid=D(0), ask=D(0), event_at=NOW, received_at=NOW, session=NOW,
        source='alpaca', feed='iex', valid=False, validity_reasons=('invalid_spread',),
        decision_window=(NOW - timedelta(seconds=1), NOW + timedelta(seconds=1)))
    result = portfolio_quote(quote, instrument_id='us:aapl', symbol='AAPL')
    assert result.instrument_id == 'AAPL' and not result.valid
    assert result.reason == 'invalid_spread' and result.source == 'alpaca:iex'
    with pytest.raises(ValueError, match='mapping mismatch'):
        portfolio_quote(quote, instrument_id='us:qqq', symbol='QQQ')


def test_runner_report_recovers_once_after_original_order_lookup(tmp_path):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    runner.run_once(identity, **inputs())
    calls = []
    recover = adapter.recover
    adapter.recover = lambda: (calls.append('recover'), recover())[1]
    try:
        report = runner.report(identity)
        assert calls == ['recover']
        assert report.official_cash == adapter.cash
        assert report.traded_notional == store.orders(identity)[0]['filled_notional']
    finally:
        store.close()


def test_runner_run_once_keeps_fresh_executor_account_recovery(tmp_path):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    calls = []
    recover = adapter.recover
    adapter.recover = lambda: (calls.append('recover'), recover())[1]
    try:
        runner.run_once(identity, quotes={}, rules=inputs()['rules'])
        assert calls == ['recover']
        assert adapter.posts == []
    finally:
        store.close()
