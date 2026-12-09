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


def test_batch_order_reads_overlap_and_consume_on_owner_thread():
    from threading import Barrier, get_ident

    adapter, gateway, controller, _ = setup()
    owner_thread = get_ident()
    barrier = Barrier(4, timeout=5)
    calls = []
    def request(method, path, parameters):
        assert get_ident() != owner_thread
        calls.append((method, path, parameters))
        barrier.wait()
        return parameters

    session = SimpleNamespace(controller=controller, gateway=gateway,
        adapter=SimpleNamespace(_validate_network_identity=lambda: None),
        client=SimpleNamespace(request=request))
    bridge = DemoPortfolioAdapter(session, capability=lambda *args: pytest.fail('no writes'))
    ids = ['remote-id', 'client-id', 'absent-one', 'absent-two']
    for client_id in ids:
        controller.store.db.execute('INSERT INTO demo_order_owners VALUES (?,?,?,?)',
            (client_id, 'one', 'funded-one', 'BTCUSDT' if client_id == 'client-id' else 'ETHUSDT'))

    def consume(client_id, *, read):
        assert get_ident() == owner_thread
        return read()

    bridge.query_order = consume
    try:
        read = bridge.query_orders(ids)
        assert read('remote-id') == dict(symbol='ETHUSDT', origClientOrderId='remote-id')
        assert read('client-id') == dict(symbol='BTCUSDT', origClientOrderId='client-id')
        assert read('absent-one') == dict(symbol='ETHUSDT', origClientOrderId='absent-one')
        assert read('absent-two') == dict(symbol='ETHUSDT', origClientOrderId='absent-two')
        assert len(calls) == 4
        assert all(method == 'GET' and path == '/fapi/v1/order' for method, path, _ in calls)
    finally:
        controller.store.close()
        adapter.store.close()


@pytest.mark.parametrize('outcome', ['absent', 'exists', 'network'])
def test_batch_absence_consumes_authoritative_result_on_owner(outcome):
    from threading import get_ident
    from factorlab.integrations.binance_futures_trading.demo_session import DemoSession
    from factorlab.integrations.binance_futures_trading.protocol import ExchangeError
    from factorlab.errors import DataQualityError

    adapter, gateway, controller, _ = setup()
    owner_thread = get_ident()

    def request(method, path, parameters):
        assert get_ident() != owner_thread
        assert parameters == dict(symbol='ETHUSDT', origClientOrderId='original-absent')
        if outcome == 'absent':
            raise ExchangeError(-2013, 400, 'ORDER_NOT_FOUND')
        if outcome == 'network':
            raise DataQualityError('read failed')
        return dict(orderId=123)

    session = SimpleNamespace(controller=controller, gateway=gateway, adapter=adapter,
        client=SimpleNamespace(request=request), _protocol_ids=lambda: ())
    session._require_absent = lambda client_id, **options: DemoSession._require_absent(session, client_id, **options)
    bridge = DemoPortfolioAdapter(session, capability=lambda *args: pytest.fail('no writes'))
    controller.store.db.execute('INSERT INTO demo_order_owners VALUES (?,?,?,?)',
        ('original-absent', 'one', 'funded-one', 'ETHUSDT'))
    expected = {'absent': SubmissionNotAttempted, 'exists': SafetyBlocked, 'network': DataQualityError}
    try:
        read = bridge.query_orders(['original-absent'])
        with pytest.raises(expected[outcome]):
            read('original-absent')
        assert not adapter.db.execute('SELECT 1 FROM futures_orders').fetchone()
    finally:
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
        submit_instance_intent=refused, _now=lambda: NOW,
        _protocol_ids=lambda: (), client=adapter.client)
    bridge = DemoPortfolioAdapter(session, capability=lambda *args: (object(), object()))
    try:
        event = bridge.submit_order(child)
        assert event.status is OrderStatus.REJECTED
        assert event.cumulative_filled_quantity == 0
        assert event.exchange_order_id is None
        restarted = DemoPortfolioAdapter(session, capability=lambda *args: pytest.fail('no retry'))
        assert restarted.query_order(child.client_order_id) == event
        calls_before = len(fake.calls)
        assert restarted.query_orders([child.client_order_id])(child.client_order_id) == event
        assert len(fake.calls) == calls_before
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


@pytest.mark.parametrize('batch', [False, True])
@pytest.mark.parametrize('submitted', [False, True])
@pytest.mark.parametrize('kind', ['absent', 'timeout', 'network', 'conflict'])
def test_recovery_errors_translate_only_absence_and_transport(batch, submitted, kind):
    from factorlab.errors import DataQualityError
    from factorlab.integrations.binance_futures_trading.protocol import ExchangeError
    from factorlab.integrations.binance_futures_trading.demo_session import DemoSession
    from factorlab.trading.portfolio_execution import OrderAbsent
    adapter, gateway, controller, _ = setup()
    error = (ExchangeError(-2013, 400, 'ORDER_NOT_FOUND') if kind == 'absent'
             else DataQualityError('read failure'))
    if kind != 'absent':
        error.category = {'timeout': 'TRANSPORT_TIMEOUT', 'network': 'TRANSPORT_ERROR',
                          'conflict': 'IDENTITY_CONFLICT'}[kind]
    def failed(*args, **kwargs):
        raise error
    def query(client_id, *, read=None):
        return failed() if read is None else read()
    session = SimpleNamespace(controller=controller, gateway=gateway,
        adapter=SimpleNamespace(query_order=query, _validate_network_identity=lambda: None),
        client=SimpleNamespace(request=failed), symbol='ETHUSDT',
        _protocol_ids=lambda: ('original',) if submitted else ())
    session._require_absent = lambda key, **options: DemoSession._require_absent(session, key, **options)
    bridge = DemoPortfolioAdapter(session, capability=lambda *args: pytest.fail('no write'))
    controller.store.db.execute('INSERT INTO demo_order_owners VALUES (?,?,?,?)',
        ('original', 'one', 'funded', 'ETHUSDT'))
    expected = {'absent': OrderAbsent if submitted else SubmissionNotAttempted,
                'timeout': TimeoutError, 'network': ConnectionError, 'conflict': DataQualityError}[kind]
    try:
        query = bridge.query_orders(['original']) if batch else bridge.query_order
        with pytest.raises(expected):
            query('original')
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
