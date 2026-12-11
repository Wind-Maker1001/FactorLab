from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from test_binance_demo_execution import setup
from factorlab.integrations.binance_futures_trading.demo_instance_execution import DemoInstanceExecutionAdapter
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.trading import Market
from factorlab.trading.storage import decode
import json


def test_cancel_accepted_unsubmitted_child_retires_original_public_order(tmp_path):
    from contextlib import closing
    from test_binance_demo_execution import intent, NOW
    from factorlab.trading.portfolio_execution import PortfolioStore, PortfolioExecutor
    from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter
    from factorlab.trading import OrderStatus
    from factorlab.trading.storage import dumps
    adapter, gateway, controller, fake = setup()
    session = SimpleNamespace(adapter=adapter, gateway=gateway, controller=controller, client=adapter.client,
        _protocol_ids=lambda: set(), _require_absent=lambda *args, **kwargs: None,
        symbol_context=lambda symbol: SimpleNamespace(rules=gateway.rules))
    try:
        with closing(PortfolioStore(tmp_path / 'capital.sqlite3')) as store:
            executor = PortfolioExecutor(DemoPortfolioAdapter(session, capability=lambda *args:
                pytest.fail('unsubmitted cancellation must not authorize writes')), store,
                quote_currency='USDT', clock=lambda: NOW)
            executor.capital_policy.configure(account_id=adapter.account_id, currency='USDT',
                budget=D(27), fee_rate=D(0))
            executor.allocate(account_id=adapter.account_id, strategy_id='one', allocation_id='seven',
                capital=D(7), initial_cash=D(7), official_equity=D(1000))
            executor.capital_policy.bind(account_id=adapter.account_id, strategy_id='one',
                instance_id='one', allocation_id='seven')
            execution = DemoInstanceExecutionAdapter(session, executor=executor)
            binding = dict(market=Market.BINANCE_USDM.value, account_id=adapter.account_id,
                instance_id='one', allocation_id='seven', strategy_id='grid')
            controller.store.record_metadata('demo:instance:one', dict(binding=binding,
                symbols=['NVDAUSDT'], allocation=dict(budget_usdt=D(7))))
            child = intent('original-unsubmitted', limit='100', quantity='.05')
            execution.owners.claim(child, instance_id='one', allocation_id='seven')
            base = dict(binding=binding, package_id='package', input_identity='input')
            for key, intents, cancellations in [('original', [child], []),
                    ('cancel', [], [dict(symbol='NVDAUSDT', client_order_id=child.client_order_id)])]:
                receipt = dict(base, event_id=key, event={}, decision=dict(kind='orders'))
                accepted = dict(receipt=receipt, allocation=dict(budget_usdt=D(7)),
                    intents=intents, cancellations=cancellations)
                controller.store.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)', (key, dumps(accepted)))
            execution.advance('cancel', equity=D(1000), quotes={}, rules={}, now=NOW)
            original_plan = store.db.execute('SELECT plan FROM portfolio_orders WHERE id=?',
                (child.client_order_id,)).fetchone()[0]
            assert store.orders(original_plan)[0]['record'].snapshot.status is OrderStatus.CANCELED
            assert executor.capital_policy.snapshot(adapter.account_id, 'one').reserved == 0
            assert not any(method != 'GET' for method, *_ in fake.calls)
    finally:
        controller.store.close()
        adapter.store.close()


def test_price_band_rejection_completes_decision_and_releases_capital(tmp_path):
    from contextlib import closing
    from dataclasses import replace
    from test_binance_demo_execution import intent, NOW
    from factorlab.trading import OrderStatus
    from factorlab.trading.storage import dumps
    from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore, ExecutionQuote
    from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter
    adapter, gateway, controller, fake = setup()
    gateway.rules = replace(gateway.rules, filters=dict(gateway.rules.filters,
        PERCENT_PRICE=dict(multiplierDown='0.95', multiplierUp='1.05')))
    offered = []
    def submit(child, **kwargs):
        offered.append(child.client_order_id)
        gateway.check_price_band(child.instrument_id, child.limit_price, D(90))
        pytest.fail('outside-band order cannot submit')
    session = SimpleNamespace(adapter=adapter, gateway=gateway, controller=controller, client=adapter.client,
        _protocol_ids=lambda: set(), _require_absent=lambda *args, **kwargs: None,
        _now=lambda: NOW, submit_instance_intent=submit,
        _fresh_book=lambda **kwargs: dict(bidPrice=D(99), askPrice=D(100), time_utc=NOW))
    try:
        with closing(PortfolioStore(tmp_path / 'rejected-capital.sqlite3')) as store:
            bridge = DemoPortfolioAdapter(session, capability=lambda *args: (object(), object()))
            executor = PortfolioExecutor(bridge, store, quote_currency='USDT', clock=lambda: NOW)
            executor.capital_policy.configure(account_id=adapter.account_id, currency='USDT',
                budget=D(14), fee_rate=D(0), mode='SHARED_SAME_DIRECTION')
            executor.allocate(account_id=adapter.account_id, strategy_id='one', allocation_id='seven',
                capital=D(7), initial_cash=D(7), official_equity=D(1000))
            executor.capital_policy.bind(account_id=adapter.account_id, strategy_id='one',
                instance_id='one', allocation_id='seven')
            execution = DemoInstanceExecutionAdapter(session, executor=executor)
            binding = dict(market=Market.BINANCE_USDM.value, account_id=adapter.account_id,
                instance_id='one', allocation_id='seven', strategy_id='grid')
            controller.store.record_metadata('demo:instance:one', dict(binding=binding,
                symbols=['NVDAUSDT'], allocation=dict(budget_usdt=D(7))))
            child = intent('outside-band', limit='100', quantity='.05')
            execution.owners.claim(child, instance_id='one', allocation_id='seven')
            accepted = dict(receipt=dict(binding=binding, package_id='package', input_identity='input',
                event_id='signal', event={}, decision=dict(kind='orders')), allocation=dict(budget_usdt=D(7)),
                intents=[child], cancellations=[])
            controller.store.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)',
                ('decision', dumps(accepted)))
            quote = ExecutionQuote('NVDAUSDT', D(99), D(100), NOW, NOW, 'signal', 'OFFICIAL_DEMO')
            from factorlab.trading.portfolio_execution import InstrumentRules
            rules = InstrumentRules(D('.001'), D(5), price_tick=D('.01'))
            for _ in range(2):
                execution.advance('decision', equity=D(1000), quotes={'NVDAUSDT': quote},
                                  rules={'NVDAUSDT': rules}, now=NOW)
            assert controller.store.db.execute('SELECT completed FROM demo_instance_outbox').fetchone()[0] == 1
            plan_id = store.db.execute('SELECT plan FROM portfolio_orders').fetchone()[0]
            order, = store.orders(plan_id)
            assert order['record'].snapshot.status is OrderStatus.REJECTED
            assert order['record'].snapshot.cumulative_filled_quantity == 0
            assert executor.capital_policy.snapshot(adapter.account_id, 'one').reserved == 0
            assert store.cash(adapter.account_id, 'one', reserve=False) == D(7)
            assert offered == ['outside-band']
            assert not any(method != 'GET' for method, *_ in fake.calls)
            executor.allocate(account_id=adapter.account_id, strategy_id='two', allocation_id='other-seven',
                capital=D(7), initial_cash=D(7), official_equity=D(1000))
            executor.capital_policy.bind(account_id=adapter.account_id, strategy_id='two',
                instance_id='two', allocation_id='other-seven')
            other_binding = dict(binding, instance_id='two', allocation_id='other-seven')
            controller.store.record_metadata('demo:instance:two', dict(binding=other_binding,
                symbols=['NVDAUSDT'], allocation=dict(budget_usdt=D(7))))
            healthy = replace(child, client_order_id='healthy-original')
            execution.owners.claim(healthy, instance_id='two', allocation_id='other-seven')
            other = dict(accepted, receipt=dict(accepted['receipt'], binding=other_binding), intents=[healthy])
            controller.store.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)',
                ('healthy-decision', dumps(other)))
            session.submit_instance_intent = lambda child, **kwargs: controller.submit(child)
            from factorlab.integrations.binance_futures_trading.demo_instance_owner import DemoInstanceOwner
            owner = DemoInstanceOwner(session, execution)
            result = owner.advance(equity=D(1000), quotes={'NVDAUSDT': quote},
                                   rules={'NVDAUSDT': rules}, now=NOW)
            assert 'healthy-decision' in result
            assert [params['newClientOrderId'][0] for method, _, params in fake.calls
                    if method == 'POST'] == ['healthy-original']
    finally:
        controller.store.close()
        adapter.store.close()


def test_advance_refreshes_official_quote_before_submission(monkeypatch):
    from datetime import timedelta
    from test_binance_demo_execution import NOW
    from factorlab.trading.portfolio_execution import ExecutionQuote
    from factorlab.trading.storage import dumps

    adapter, _, controller, _ = setup()
    fresh_at = NOW + timedelta(seconds=8)
    session = SimpleNamespace(adapter=adapter, controller=controller,
        _fresh_book=lambda *, symbol: dict(bidPrice=D(101), askPrice=D(102), time_utc=fresh_at),
        _now=lambda: fresh_at + timedelta(milliseconds=20))
    quote = ExecutionQuote('NVDAUSDT', D(99), D(100), NOW, NOW, 'original', 'OFFICIAL_DEMO')
    seen = []

    def run_once(plan_id, **kwargs):
        seen.append((plan_id, kwargs['quotes']['NVDAUSDT'], kwargs['refresh_quotes']()['NVDAUSDT']))
        return SimpleNamespace(phase='WAITING')

    from factorlab.trading.portfolio_execution import PortfolioStore
    capital = PortfolioStore(':memory:')
    execution = DemoInstanceExecutionAdapter(session, executor=SimpleNamespace(store=capital, run_once=run_once))
    monkeypatch.setattr(execution, '_prepare_or_reject', lambda *args, **kwargs: 'shared-plan')
    try:
        controller.store.db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)',
            ('decision', dumps(dict(receipt=dict(binding=dict(account_id=adapter.account_id,
                instance_id='one'), event_id='frozen-event', event={},
                decision=dict(kind='orders')), cancellations=[]))))
        execution.advance('decision', equity=D(10), quotes={'NVDAUSDT': quote}, rules={}, now=NOW)
        plan_id, original, refreshed = seen[0]
        assert plan_id == 'shared-plan'
        assert original.bid == D(99)
        assert refreshed.bid == D(101)
        assert refreshed.ask == D(102)
        assert refreshed.event_at == fresh_at
        assert refreshed.received_at == fresh_at + timedelta(milliseconds=20)
        assert refreshed.session == original.session == 'frozen-event'
        assert refreshed.source == quote.source
    finally:
        capital.close()
        controller.store.close()
        adapter.store.close()


def test_quantity_delta_receipt_replay_keeps_original_intents():
    from factorlab.trading.portfolio_execution import PortfolioStore
    adapter, gateway, controller, _ = setup()
    capital = PortfolioStore(':memory:')
    session = SimpleNamespace(adapter=adapter, controller=controller,
        symbol_context=lambda symbol:SimpleNamespace(rules=gateway.rules),
        _fresh_book=lambda **kwargs:dict(askPrice=D(100),bidPrice=D(100)),
        limit_price=lambda *args:D(100))
    admissions = []
    executor = SimpleNamespace(store=capital, capital_policy=SimpleNamespace(
        futures_margin_policy=lambda *args: None,
        qualify=lambda *args: admissions.append(args) or
            dict(allocation_id='funded-one', capital=D(7), initial_cash=D(7))))
    execution = DemoInstanceExecutionAdapter(session, executor=executor)
    binding = dict(market=Market.BINANCE_USDM.value, account_id=adapter.account_id,
        instance_id='one', allocation_id='funded-one', strategy_id='grid')
    spec = SimpleNamespace(capital=dict(currency='USDT',requested=D(7)),
        schedule=dict(kind='interval', interval_seconds=60), data=dict(data_types=['closed_bar']),
        symbols=['NVDAUSDT'], execution=dict(order_types=['LIMIT'],time_in_force=['GTC'],shorting=False))
    allocation = dict(instance_id='one',allocation_id='funded-one',budget_usdt=D(7))
    with pytest.raises(SafetyBlocked, match='shared capital admission policy'):
        DemoInstanceExecutionAdapter(session).qualify(spec, binding, allocation)
    for seconds in (61, 120):
        spec.schedule['interval_seconds'] = seconds
        with pytest.raises(SafetyBlocked, match='unsupported Demo closed-bar interval'):
            execution.qualify(spec, binding, allocation)
        assert admissions == []
        assert controller.store.event_payload('demo:instance:one') is None
    spec.schedule['interval_seconds'] = 60
    execution.qualify(spec, binding, allocation)
    assert admissions == [(spec, binding, allocation)]
    original = controller.store.event_payload('demo:instance:one')
    execution.qualify(spec, dict(sorted(binding.items())), allocation)
    assert controller.store.event_payload('demo:instance:one') == original
    changed = SimpleNamespace(capital=spec.capital, symbols=['OTHERUSDT'], execution=spec.execution,
                              schedule=spec.schedule, data=spec.data)
    with pytest.raises(ValueError, match='qualification changed'):
        execution.qualify(changed, binding, allocation)
    receipt = dict(binding=binding,package_id='package',event_id='bar:1',input_identity='input',
        event={},decision=dict(kind='quantity_deltas',targets={'NVDAUSDT':D('.05')},
            orders=[],cancellations=[],state={}))
    try:
        from test_binance_demo_execution import intent
        from factorlab.trading import Side
        short_receipt = dict(receipt, event_id='short-attempt', decision=dict(kind='orders', targets={},
            orders=[intent('offered-short', side=Side.SELL, limit='100', quantity='.05')],
            cancellations=[], state={}))
        with pytest.raises(SafetyBlocked, match='not declared shorting'):
            execution.execute(short_receipt)
        assert controller.store.db.execute('SELECT count(*) FROM demo_instance_outbox').fetchone()[0] == 0
        execution.execute(receipt)
        execution.execute(receipt)
        rows = controller.store.db.execute('SELECT payload FROM demo_instance_outbox').fetchall()
        assert len(rows) == 1
        payload = decode(json.loads(rows[0][0]))
        assert payload['intents'][0].quantity == D('.05')
        assert execution.owners.owner(payload['intents'][0].client_order_id) == ('one','funded-one','NVDAUSDT')
        with pytest.raises(SafetyBlocked, match='conflicting content'):
            execution.execute(dict(receipt,input_identity='different'))
        with pytest.raises(SafetyBlocked, match='previous decision'):
            execution.execute(dict(receipt,event_id='bar:2'))
        assert not adapter.db.execute('SELECT 1 FROM futures_orders').fetchone()
        from datetime import datetime, timezone
        calls = []
        execution.executor = SimpleNamespace(
            store=capital,
            create=lambda **kwargs: calls.append(kwargs) or 'shared-plan')
        capital.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)',
                           (adapter.account_id, 'one', 'funded-one', '7', '7'))
        decision_id = controller.store.db.execute('SELECT id FROM demo_instance_outbox').fetchone()[0]
        now = datetime.now(timezone.utc)
        assert execution.prepare_plan(decision_id, now=now) == 'shared-plan'
        assert execution.prepare_plan(decision_id, now=now) == 'shared-plan'
        assert calls[0] == calls[1]
        assert calls[0]['strategy_id'] == 'one'
        assert calls[0]['direct_orders'] == [(payload['intents'][0], D(100))]
        from dataclasses import replace
        from datetime import timedelta
        from factorlab.trading.portfolio_execution import ExecutionQuote
        initial = ExecutionQuote('NVDAUSDT', D(99), D(100), now, now, 'original-session', 'OFFICIAL_DEMO')
        fresh = replace(initial, event_at=now + timedelta(seconds=6),
                        received_at=now + timedelta(seconds=6))

        def run_once(*args, **kwargs):
            assert kwargs['quotes']['NVDAUSDT'].session == receipt['event_id']
            refreshed = kwargs['refresh_quotes']()['NVDAUSDT']
            assert refreshed.session == receipt['event_id']
            assert refreshed.event_at == fresh.event_at
            assert refreshed.received_at == fresh.received_at
            assert refreshed.bid == fresh.bid and refreshed.ask == fresh.ask
            return SimpleNamespace(phase='WAITING')

        session._fresh_book = lambda **kwargs: dict(bidPrice=fresh.bid, askPrice=fresh.ask,
                                                   time_utc=fresh.event_at)
        session._now = lambda: fresh.received_at
        execution.executor.run_once = run_once
        execution.advance(decision_id, equity=D(5000), quotes={'NVDAUSDT': initial}, rules={}, now=now)
        assert controller.store.db.execute('SELECT completed FROM demo_instance_outbox').fetchone()[0] == 0
        execution.executor.run_once = lambda *args, **kwargs: SimpleNamespace(phase='COMPLETE')
        execution.advance(decision_id, equity=D(5000), quotes={}, rules={}, now=now)
        assert controller.store.db.execute('SELECT completed FROM demo_instance_outbox').fetchone()[0] == 1
        execution.executor.store.allocation = lambda account, instance: None
        with pytest.raises(SafetyBlocked, match='existing shared capital allocation'):
            execution.prepare_plan(decision_id, now=now)
    finally:
        capital.close()
        controller.store.close()
        adapter.store.close()
