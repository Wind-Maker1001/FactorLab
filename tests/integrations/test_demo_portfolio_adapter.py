from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from test_binance_demo_execution import setup
from factorlab.integrations.binance_futures_trading.demo_portfolio_adapter import DemoPortfolioAdapter
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.trading.portfolio_execution import PortfolioStore, SubmissionNotAttempted


def test_only_original_owned_symbol_is_used_for_absence_recovery():
    adapter, gateway, controller, _ = setup()
    controller.demo_portfolio_store = PortfolioStore(':memory:')
    looked_up = []
    session = SimpleNamespace(controller=controller, gateway=gateway, adapter=adapter,
        _protocol_ids=lambda: (),
        _require_absent=lambda client_id, **kwargs: looked_up.append((client_id, kwargs)))
    bridge = DemoPortfolioAdapter(session, capability=lambda *args: pytest.fail('no writes'))
    controller.store.db.execute('INSERT INTO demo_order_owners VALUES (?,?,?,?)',
        ('stable-original', 'instance-one', 'allocation-one', 'ETHUSDT'))
    try:
        with pytest.raises(SubmissionNotAttempted):
            bridge.query_order('stable-original')
        assert looked_up == [('stable-original', dict(symbol='ETHUSDT'))]
        with pytest.raises(SafetyBlocked, match='ownership'):
            bridge.query_order('foreign')
        assert not adapter.db.execute('SELECT 1 FROM futures_orders').fetchone()
    finally:
        controller.demo_portfolio_store.close()
        controller.store.close()
        adapter.store.close()


def test_restart_cancellation_restores_original_order_capability():
    adapter, gateway, controller, _ = setup()
    authority, guard = object(), object()
    intent = SimpleNamespace(instrument_id='ETHUSDT')
    cancelled = []
    session = SimpleNamespace(controller=controller, gateway=gateway,
        adapter=SimpleNamespace(order=lambda client_id: SimpleNamespace(intent=intent)),
        client=SimpleNamespace(transport=SimpleNamespace(authorizations={})),
        _instance_guards={}, cancel=lambda client_id: cancelled.append(client_id))
    observed = []
    bridge = DemoPortfolioAdapter(session, capability=lambda offered, owner:
        observed.append((offered, owner)) or (authority, guard))
    bridge._confirmed = lambda client_id: 'confirmed-cancel'
    controller.store.db.execute('INSERT INTO demo_order_owners VALUES (?,?,?,?)',
        ('stable-exit', 'one', 'funded-one', 'ETHUSDT'))
    try:
        assert bridge.cancel_order('stable-exit') == 'confirmed-cancel'
        assert observed == [(intent, ('one', 'funded-one', 'ETHUSDT'))]
        assert session.client.transport.authorizations == {'stable-exit': authority}
        assert session._instance_guards == {'stable-exit': guard}
        assert cancelled == ['stable-exit']
    finally:
        controller.store.close()
        adapter.store.close()


@pytest.mark.parametrize('reason', ['Demo price band', 'QUANTITY_FILTER', 'PRICE_FILTER'])
def test_local_order_rejection_is_terminal_and_recoverable_without_post(reason):
    from test_binance_demo_execution import intent, NOW
    from factorlab.integrations.binance_futures_trading.protocol import OrderAdmissionRejected
    from factorlab.trading import OrderStatus
    adapter, gateway, controller, fake = setup()
    child = intent('local-rejected')
    from factorlab.integrations.binance_futures_trading.demo_allocations import DemoAllocations
    DemoAllocations(controller)
    controller.store.db.execute('INSERT INTO demo_order_owners VALUES (?,?,?,?)',
        (child.client_order_id, 'one', 'funded-one', child.instrument_id))
    def refused(*args, **kwargs):
        if reason == 'Demo price band':
            raise OrderAdmissionRejected(reason, evidence=dict(lower=D(90), upper=D(110)))
        from factorlab.trading import RiskDecision
        from factorlab.trading.control import RiskRejected
        raise RiskRejected(RiskDecision(False, reason))
    session = SimpleNamespace(controller=controller, gateway=gateway, adapter=adapter,
        submit_instance_intent=refused, _now=lambda: NOW)
    bridge = DemoPortfolioAdapter(session, capability=lambda *args: (object(), object()))
    try:
        event = bridge.submit_order(child)
        assert event.status is OrderStatus.REJECTED
        assert event.cumulative_filled_quantity == 0
        assert event.exchange_order_id is None
        restarted = DemoPortfolioAdapter(session, capability=lambda *args: pytest.fail('no retry'))
        assert restarted.query_order(child.client_order_id) == event
        assert not adapter.db.execute('SELECT 1 FROM futures_orders').fetchone()
        assert not any(method != 'GET' for method, *_ in fake.calls)
    finally:
        controller.store.close()
        adapter.store.close()


@pytest.mark.parametrize('kind', ['fatal', 'unknown', 'risk'])
def test_bridge_does_not_downgrade_global_or_uncertain_failure(kind):
    from test_binance_demo_execution import intent
    from factorlab.integrations.binance_futures_trading.protocol import OutcomeUnknown
    adapter, gateway, controller, _ = setup()
    child = intent('not-a-local-rejection')
    from factorlab.integrations.binance_futures_trading.demo_allocations import DemoAllocations
    DemoAllocations(controller)
    controller.store.db.execute('INSERT INTO demo_order_owners VALUES (?,?,?,?)',
        (child.client_order_id, 'one', 'funded-one', child.instrument_id))
    error = SafetyBlocked('account identity') if kind == 'fatal' else OutcomeUnknown('readback required')
    if kind == 'risk':
        from factorlab.trading import RiskDecision
        from factorlab.trading.control import RiskRejected
        error = RiskRejected(RiskDecision(False, 'MAX_LOSS'))
    def failed(*args, **kwargs):
        raise error
    bridge = DemoPortfolioAdapter(SimpleNamespace(controller=controller,
        submit_instance_intent=failed), capability=lambda *args: (object(), object()))
    try:
        with pytest.raises(type(error), match=str(error)):
            bridge.submit_order(child)
        assert controller.store.event_payload('demo:order-rejection:' + child.client_order_id) is None
    finally:
        controller.store.close()
        adapter.store.close()


def test_bridge_preserves_cumulative_execution_notional():
    from datetime import datetime, timezone
    from factorlab.trading import OrderEvent, OrderStatus
    event = OrderEvent('original', 'remote', OrderStatus.FILLED, D(2), None,
                       datetime.now(timezone.utc), 'rest', 'confirmed', D('.02'))
    adapter, gateway, controller, _ = setup()
    session = SimpleNamespace(controller=controller, gateway=gateway, adapter=SimpleNamespace(
        _load=lambda client_id: (SimpleNamespace(snapshot=SimpleNamespace(reconcile_required=False)), D('201.5'))))
    gateway.state.confirmations['original'] = event
    bridge = DemoPortfolioAdapter(session, capability=lambda *args: pytest.fail('no writes'))
    try:
        recovered = bridge._confirmed('original')
        assert recovered.cumulative_filled_notional == D('201.5')
        assert recovered.cumulative_fee == D('.02')
        assert recovered.fill_price is None
    finally:
        controller.store.close()
        adapter.store.close()
