from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace
import json

import pytest

from factorlab.integrations.binance_futures_trading.demo_instance_execution import DemoInstanceExecutionAdapter
from factorlab.trading.contracts import Market, OrderIntent, OrderType, Side
from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules
from factorlab.trading.storage import PaperStore, decode
from tests.trading.test_futures_signed_portfolio import engine


@pytest.mark.parametrize('kind,targets,expected', [
    ('target_weights', {'A': D('-.5')}, D(-5)),
    ('target_quantities', {'A': D(-3)}, D(-3)),
    ('quantity_deltas', {'A': D(-4)}, D(-4)),
    ('target_weights', {'A': D(0)}, D(0)),
])
def test_v2_signed_acceptance_freezes_delta_and_replays_plan(tmp_path, kind, targets, expected):
    exchange, capital, executor = engine(tmp_path)
    protocol = PaperStore(tmp_path / 'protocol.sqlite')
    controller = SimpleNamespace(store=protocol, broker=SimpleNamespace(state=SimpleNamespace(orders={})))
    session = SimpleNamespace(controller=controller, adapter=SimpleNamespace(account_id='demo'),
        symbol_context=lambda symbol: SimpleNamespace(rules=SimpleNamespace(
            filters={'LOT_SIZE': {'stepSize': '1'}})),
        _fresh_book=lambda **kwargs: dict(askPrice=exchange.mark, bidPrice=exchange.mark,
                                        time_utc=exchange.now),
        _now=lambda: exchange.now,
        limit_price=lambda *args: D(10))
    execution = DemoInstanceExecutionAdapter(session, executor=executor)
    binding = dict(market=Market.BINANCE_USDM.value, account_id='demo', strategy_id='alpha',
                   instance_id='alpha', allocation_id='alpha-usdt')
    spec = SimpleNamespace(account_id='demo', market=Market.BINANCE_USDM.value, strategy_id='alpha',
        symbols=['A', 'B'], capital=dict(currency='USDT', requested=D(100)),
        data=dict(data_types=['closed_bar']),
        schedule=dict(kind='interval', interval_seconds=60),
        execution=dict(shorting=True, order_types=['LIMIT'], time_in_force=['GTC']))
    receipt = dict(binding=binding, package_id='package', input_identity='input', event_id='first',
        event=dict(data_type='closed_bar', valid_until=exchange.now + timedelta(seconds=60)),
        decision=dict(kind=kind, targets=targets, orders=[], cancellations=[]))
    try:
        execution.qualify(spec, binding, {})
        if expected == 0:
            from tests.trading.test_futures_signed_portfolio import advance, plan
            opened = plan(executor, {'A': D('-.5')})
            advance(executor, opened)
            advance(executor, opened)
            exchange.funding_coverage = lambda: dict(complete=False)
        execution.execute(receipt)
        decision_id, raw = protocol.db.execute('SELECT id,payload FROM demo_instance_outbox').fetchone()
        accepted = decode(json.loads(raw))
        frozen_delta = D(5) if expected == 0 else expected
        assert accepted['quantity_deltas'] == {'A': frozen_delta}
        assert accepted['decision_equity'] == D(100)
        exchange.mark = D(12)
        execution.execute(receipt)
        key = execution.prepare_plan(decision_id, now=exchange.now)
        assert execution.prepare_plan(decision_id, now=exchange.now) == key
        assert capital.plan(key)['request']['quantity_deltas'] == {'A': frozen_delta}
        quotes = {s: ExecutionQuote(s, D(12), D(12), exchange.now, exchange.now,
                                   'ignored', 'offline') for s in ('A', 'B')}
        rules = {s: InstrumentRules(D(1), D(1), time_in_force='GTC') for s in quotes}
        for _ in range(2):
            execution.advance(decision_id, equity=D(1000), quotes=quotes, rules=rules, now=exchange.now)
        assert capital.holdings('demo', 'alpha')['A'] == expected
        assert exchange.posts
        from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter
        from factorlab.trading.portfolio_execution import SubmissionNotAttempted
        session._protocol_ids = lambda: set()
        session._require_absent = lambda client_id, *, symbol: None
        recovered_adapter = DemoPortfolioAdapter(session, capability=None)
        child = exchange.posts[-1]
        with pytest.raises(SubmissionNotAttempted):
            recovered_adapter.query_order(child.client_order_id)
        assert recovered_adapter.owners.owner(child.client_order_id) == ('alpha', 'alpha-usdt', 'A')
        assert protocol.db.execute('SELECT completed FROM demo_instance_outbox').fetchone()[0] == 1
    finally:
        protocol.close()
        capital.close()


def test_market_native_order_keeps_no_limit_and_persists_capital_price(tmp_path):
    exchange, capital, executor = engine(tmp_path)
    protocol = PaperStore(tmp_path / 'protocol.sqlite')
    controller = SimpleNamespace(store=protocol, broker=SimpleNamespace(state=SimpleNamespace(orders={})))
    session = SimpleNamespace(controller=controller, adapter=SimpleNamespace(account_id='demo'),
        _fresh_book=lambda **kwargs: dict(askPrice=exchange.mark, bidPrice=exchange.mark,
                                        time_utc=exchange.now),
        _now=lambda: exchange.now,
        symbol_context=lambda symbol: None)
    execution = DemoInstanceExecutionAdapter(session, executor=executor)
    binding = dict(market=Market.BINANCE_USDM.value, account_id='demo', strategy_id='alpha',
                   instance_id='alpha', allocation_id='alpha-usdt')
    spec = SimpleNamespace(account_id='demo', market=Market.BINANCE_USDM.value, strategy_id='alpha',
        symbols=['A', 'B'], capital=dict(currency='USDT', requested=D(100)),
        data=dict(data_types=['closed_bar']),
        schedule=dict(kind='interval', interval_seconds=60),
        execution=dict(shorting=True, order_types=['MARKET'], time_in_force=[]))
    offered = OrderIntent(Market.BINANCE_USDM, 'A', Side.SELL, OrderType.MARKET, D(5), None, 'native')
    receipt = dict(binding=binding, package_id='package', input_identity='input', event_id='native',
        event={}, decision=dict(kind='orders', targets={}, orders=[offered], cancellations=[]))
    try:
        execution.qualify(spec, binding, {})
        execution.execute(receipt)
        decision_id, raw = protocol.db.execute('SELECT id,payload FROM demo_instance_outbox').fetchone()
        accepted = decode(json.loads(raw))
        intent, = accepted['intents']
        assert intent.limit_price is None
        assert accepted['reservation_prices'][intent.client_order_id] == D(10)
        assert execution.pending_commitments('demo') == {'alpha': D(50)}
        key = execution.prepare_plan(decision_id, now=exchange.now)
        saved, = capital.orders(key)
        assert saved['reservation_price'] == D(10)
        assert saved['record'].snapshot.intent.limit_price is None
        quotes = {'A': ExecutionQuote('A', D(10), D(10), exchange.now, exchange.now,
                                       'native', 'offline')}
        rules = {'A': InstrumentRules(D(1), D(1), time_in_force='GTC')}
        execution.advance(decision_id, equity=D(1000), quotes=quotes, rules=rules, now=exchange.now)
        assert execution.advance(decision_id, equity=D(1000), quotes=quotes,
                                 rules=rules, now=exchange.now).phase == 'COMPLETE'
        assert capital.holdings('demo', 'alpha')['A'] == D(-5)
        assert exchange.posts[0].order_type is OrderType.MARKET
        assert exchange.posts[0].limit_price is None
    finally:
        protocol.close()
        capital.close()
