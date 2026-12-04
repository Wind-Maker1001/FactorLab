from contextlib import closing, contextmanager, ExitStack
from datetime import timedelta
from decimal import Decimal as D
import json
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_instance_execution import DemoInstanceExecutionAdapter
from factorlab.integrations.binance_futures_trading.demo_instance_owner import DemoInstanceOwner
from factorlab.integrations.binance_futures_trading.tradfi_tasks import PortfolioTask, TaskMailbox
from factorlab.trading.contracts import Market
from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules, PortfolioExecutor, PortfolioStore
from factorlab.trading.storage import PaperStore, decode
from tests.trading.test_futures_signed_portfolio import engine


@contextmanager
def instance(tmp_path):
    exchange, capital, executor = engine(tmp_path)
    protocol = PaperStore(tmp_path / 'protocol.sqlite')
    session = SimpleNamespace(
        controller=SimpleNamespace(store=protocol, broker=SimpleNamespace(state=SimpleNamespace(orders={}))),
        adapter=SimpleNamespace(account_id='demo'),
        symbol_context=lambda symbol: SimpleNamespace(rules=SimpleNamespace(
            filters={'LOT_SIZE': {'stepSize': '.001'}})),
        _fresh_book=lambda **kwargs: dict(askPrice=exchange.mark, bidPrice=exchange.mark,
                                        time_utc=exchange.now),
        _now=lambda: exchange.now,
        limit_price=lambda *args: exchange.mark)
    execution = DemoInstanceExecutionAdapter(session, executor=executor)
    binding = dict(market=Market.BINANCE_USDM.value, account_id='demo', strategy_id='alpha',
                   instance_id='alpha', allocation_id='alpha-usdt')
    spec = SimpleNamespace(account_id='demo', market=Market.BINANCE_USDM.value, strategy_id='alpha',
        symbols=['TSLAUSDT', 'NVDAUSDT'], capital=dict(currency='USDT', requested=D(100)),
        data=dict(data_types=['closed_bar']), schedule=dict(kind='interval', interval_seconds=60),
        execution=dict(shorting=True, order_types=['LIMIT'], time_in_force=['GTC']))
    execution.qualify(spec, binding, {})
    owner = DemoInstanceOwner(session, execution)
    try:
        yield exchange, capital, protocol, owner, binding
    finally:
        protocol.close()
        capital.close()


def advance(owner, exchange):
    quotes = {symbol: ExecutionQuote(symbol, exchange.mark, exchange.mark, exchange.now,
                                    exchange.now, 'offline', 'offline')
              for symbol in ('TSLAUSDT', 'NVDAUSDT')}
    rules = {symbol: InstrumentRules(D('.001'), D(1), time_in_force='GTC') for symbol in quotes}
    return owner.advance(equity=exchange.read_account().official_equity,
                         quotes=quotes, rules=rules, now=exchange.now)


@pytest.mark.parametrize('weights,expected', [
    ({'TSLAUSDT': D('.5')}, {'TSLAUSDT': D(1)}),
    ({'TSLAUSDT': D('.5'), 'NVDAUSDT': D('-.5')},
     {'TSLAUSDT': D(1), 'NVDAUSDT': D(-1)}),
])
def test_signed_tradfi_mailbox_preserves_task_budget_and_terminal_identity(tmp_path, weights, expected):
    with instance(tmp_path) as (exchange, capital, protocol, owner, _):
        mailbox = TaskMailbox(tmp_path / 'mailbox.sqlite')
        task = PortfolioTask('tradfi-task', 'alpha-usdt', 'session', exchange.now.isoformat(),
            (exchange.now + timedelta(minutes=1)).isoformat(), D(20), weights)
        try:
            assert mailbox.submit(task) == 'QUEUED'
            payload = mailbox.outstanding()[0]['task']
            status, detail = owner.accept_task(payload)
            mailbox.receipt(task.task_id, recorded_at=exchange.now, status=status, detail=detail)
            assert owner.accept_task(payload) == (status, detail)
            raw, = protocol.db.execute('SELECT payload FROM demo_instance_outbox').fetchone()
            accepted = decode(json.loads(raw))
            assert accepted['quantity_deltas'] == expected
            assert accepted['decision_equity'] == D(100)
            for _ in range(2):
                advance(owner, exchange)
            assert capital.holdings('demo', 'alpha') == {
                symbol: expected.get(symbol, D(0)) for symbol in ('TSLAUSDT', 'NVDAUSDT')}
            assert len(exchange.posts) == len(expected)
            for order in exchange.posts:
                plan_id, = capital.db.execute('SELECT plan FROM portfolio_orders WHERE id=?',
                    (order.client_order_id,)).fetchone()
                request = capital.plan(plan_id)['request']
                assert request['account'] == 'demo'
                assert request['strategy'] == 'alpha'
                assert capital.allocation('demo', 'alpha')['allocation_id'] == 'alpha-usdt'
            status, detail = owner.accept_task(payload)
            assert status == 'COMPLETED'
            mailbox.receipt(task.task_id, recorded_at=exchange.now, status=status, detail=detail)
            assert mailbox.submit(task) == 'COMPLETED'
            assert mailbox.outstanding() == []
            assert owner.accept_task(payload) == (status, detail)
            assert len(exchange.posts) == len(expected)
        finally:
            mailbox.close()


@pytest.mark.parametrize('mode', ['fill', 'timeout', 'reject'])
def test_tradfi_restart_recovers_accepted_target_without_reissuing_orders(tmp_path, mode):
    with instance(tmp_path) as (exchange, capital, protocol, owner, _):
        task = PortfolioTask('restart', 'alpha-usdt', 'session', exchange.now.isoformat(),
            (exchange.now + timedelta(minutes=1)).isoformat(), D(20), {'TSLAUSDT': D('.5')}).payload()
        original = owner.accept_task(task)
        protocol.close()
        capital.close()
        exchange.mode = mode
        session = owner.session
        session.instance_owner = None
        with (closing(PaperStore(tmp_path / 'protocol.sqlite')) as recovered_protocol,
              closing(PortfolioStore(tmp_path / 'futures.sqlite')) as recovered_capital):
            session.controller.store = recovered_protocol
            executor = PortfolioExecutor(exchange, recovered_capital, quote_currency='USDT',
                                         clock=lambda: exchange.now)
            recovered = DemoInstanceOwner(session, DemoInstanceExecutionAdapter(session, executor=executor))
            assert recovered.accept_task(task) == original
            for _ in range(3):
                advance(recovered, exchange)
            assert len(exchange.posts) == 1
            holdings = recovered_capital.holdings('demo', 'alpha')
            assert holdings.get('TSLAUSDT', D(0)) == (D(0) if mode == 'reject' else D(1))
            assert recovered.execution.pending_commitments('demo') == {}
            status, detail = recovered.accept_task(task)
            assert status == 'COMPLETED'
            assert detail['journal'] == original[1]['journal']
            advance(recovered, exchange)
            assert len(exchange.posts) == 1


def test_direct_tradfi_strategy_keeps_nav_weighting_without_mailbox(tmp_path):
    with instance(tmp_path) as (exchange, capital, protocol, owner, binding):
        receipt = dict(binding=binding, package_id='standard-strategy', input_identity='bar-input',
            event_id='closed-bar', event={}, decision=dict(kind='target_weights',
                targets={'TSLAUSDT': D('.5'), 'NVDAUSDT': D('-.5')},
                orders=[], cancellations=[], state={}))
        owner.execution.execute(receipt)
        for _ in range(2):
            advance(owner, exchange)
        assert capital.holdings('demo', 'alpha') == {'TSLAUSDT': D(5), 'NVDAUSDT': D(-5)}
        assert protocol.db.execute('SELECT completed FROM demo_instance_outbox').fetchone()[0] == 1


def test_same_tradfi_symbol_routes_independent_instance_intervals(tmp_path):
    from dataclasses import replace
    from unittest.mock import Mock
    from test_binance_demo_execution import setup, NOW
    from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
    from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
    from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime
    from factorlab.trading.strategy import ClosedBar

    adapter, gateway, controller, _ = setup()
    try:
        with ExitStack() as stack:
            stack.enter_context(closing(PortfolioStore(tmp_path / 'portfolio.sqlite3')))
            runtime = stack.enter_context(closing(DemoRuntime(tmp_path)))
            session = SimpleNamespace(adapter=adapter, gateway=gateway, controller=controller,
                _now=lambda: NOW, instance_owner=None, status=lambda: {})
            host = DemoInstanceHost(session, runtime, SimpleNamespace(instances=lambda: []),
                tmp_path / 'releases', tmp_path, stack, SimpleNamespace(desired=lambda: 'RUNNING'))
            host.deliver = Mock(side_effect=lambda instance_id, event: event)
            bindings = {}
            for name, seconds in [('fast', 60), ('slow', 300)]:
                binding = dict(account_id=adapter.account_id, instance_id=name, allocation_id=name + '-usdt')
                bindings[name] = binding
                host.owner.execution.executor.allocate(account_id=adapter.account_id, strategy_id=name,
                    allocation_id=binding['allocation_id'], capital=D(7), initial_cash=D(7),
                    official_equity=D(1000))
                spec = SimpleNamespace(symbols=['TSLAUSDT'], decision_kind='target_weights',
                    data=dict(data_types=['closed_bar'], history_limit=1),
                    schedule=dict(kind='interval', interval_seconds=seconds))
                view = SimpleNamespace(binding=lambda binding=binding: binding,
                    db=host.owner.execution.store.db)
                host.owner.instances[name] = (SimpleNamespace(package_id=name + '-package',
                    strategy=SimpleNamespace(spec=spec, binding={}), store=view), None)
            bar = ClosedBar('TSLAUSDT', NOW - timedelta(minutes=1), NOW,
                D(100), D(100), D(100), D(100), D(1), 60, SOURCE)
            fast = host.closed_bar(bar)
            slow = host.closed_bar(replace(bar, opened_at=NOW - timedelta(minutes=5), interval_seconds=300))
            assert set(fast) == {'fast'}
            assert set(slow) == {'slow'}
            assert fast['fast']['binding'] == bindings['fast']
            assert slow['slow']['binding'] == bindings['slow']
            assert fast['fast']['event_id'] != slow['slow']['event_id']
            assert fast['fast']['allocation']['allocation_id'] == 'fast-usdt'
            assert slow['slow']['allocation']['allocation_id'] == 'slow-usdt'
    finally:
        controller.store.close()
        adapter.store.close()
