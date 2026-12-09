from dataclasses import replace, FrozenInstanceError
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
import pickle
from types import SimpleNamespace
from urllib.parse import urlsplit, parse_qs

import pytest

from test_binance_demo_execution import DemoFixture, intent
from factorlab.integrations.binance.client import Response
from factorlab.integrations.binance_futures_trading.fake import NOW, MS
from factorlab.integrations.binance_futures_trading.network import (
    DemoExecutionPlan, DemoNetworkAuthorization, DemoNetworkTransport,
)
from factorlab.integrations.binance_futures_trading.execution import (
    DemoFuturesAdapter, DemoExecutionGateway, DemoExecutionAuthorization, observe_demo_rules,
)
from factorlab.integrations.binance_futures_trading.protocol import (
    Credentials, Environment as E, FuturesClient, ReadOnlyNetworkTransport, SignedRequest, SafetyBlocked,
)
from factorlab.integrations.binance_futures_trading.stream import UserDataEvents
from factorlab.trading.storage import PaperStore
from factorlab.trading.control import TradingController, RiskLimits
from factorlab.trading.paper import Instrument, Quote
from factorlab.trading import Side, OrderStatus as S


class NetworkFixture(DemoFixture):
    inject_responses_on_get = False

    def __call__(self, request, timeout):
        if request.path == '/fapi/v2/account':
            self.calls.append((request.method, request.path, parse_qs(request.query)))
            return Response(200, {}, b'{}')
        if request.path in ('/fapi/v1/premiumIndex', '/fapi/v1/apiTradingStatus'):
            self.calls.append((request.method, request.path, parse_qs(request.query)))
            value = ({'symbol': 'NVDAUSDT', 'markPrice': '100', 'time': MS}
                     if request.path.endswith('premiumIndex') else
                     {'indicators': {'NVDAUSDT': [{'indicator': 'UFR', 'isLocked': False}]}})
            return Response(200, {}, json.dumps(value).encode())
        result = super().__call__(request, timeout)
        if request.path.endswith('exchangeInfo'):
            value = json.loads(result.body)
            value['symbols'][0]['contractType'] = 'TRADIFI_PERPETUAL'
            value['symbols'][0]['filters'].extend([
                {'filterType': 'PERCENT_PRICE', 'multiplierDown': '0.97', 'multiplierUp': '1.03'},
                {'filterType': 'MAX_NUM_ORDERS', 'limit': 200},
                {'filterType': 'POSITION_RISK_CONTROL', 'positionControlSide': 'NONE'}])
            return Response(200, {}, json.dumps(value).encode())
        if request.path == '/fapi/v3/account':
            value = json.loads(result.body)
            value['canTrade'] = True
            return Response(200, {}, json.dumps(value).encode())
        return result


def plan(account_id, **changes):
    values = dict(account_id=account_id, order_types=frozenset({'MARKET', 'LIMIT'}),
        max_quantity=D('2'), max_notional=D('250'), max_orders=3, max_open_orders=2,
        max_seconds=60, max_loss=D('5'), max_margin=D('500'),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5), client_id_prefix='d03-',
        cleanup='CANCEL_KNOWN_THEN_STOP', recovery='GET_RECONCILE_NO_RESUBMIT')
    values.update(changes)
    return DemoExecutionPlan(**values)


def test_parallel_owner_closes_use_separate_owner_and_account_capacity(wired):
    from factorlab.integrations.binance_futures_trading.demo_allocations import DemoAllocations

    adapter, gateway, controller = make_demo(wired)
    reauthorize(adapter, max_orders=10, max_open_orders=3)
    owners = DemoAllocations(controller)
    try:
        for owner in ('a', 'b'):
            opening = intent('d03-open-' + owner, quantity='1')
            owners.claim(opening, instance_id=owner, allocation_id=owner)
            controller.submit(opening)
            controller.replay(UserDataEvents(adapter).parse(wired[0].trade_update(opening.client_order_id, '1')))
        gateway.recover(controller)
        for owner in ('b', 'a'):
            closing = replace(intent('d03-close-' + owner, Side.SELL, quantity='1'), reduce_only=True)
            owners.claim(closing, instance_id=owner, allocation_id=owner)
            controller.submit(closing)
        assert adapter.order('d03-close-a').status is S.SUBMITTED
        assert adapter.order('d03-close-b').status is S.SUBMITTED
    finally:
        controller.store.close()
        adapter.store.close()


@pytest.mark.parametrize('grid_quantity,peer_quantity,blocked', [('0.01', '0.1', None),
    ('0.08', '0.1', 'plan margin limit'), ('0.01', '0.3', 'account margin limit')])
def test_shared_legacy_plan_and_account_margin_scopes_are_independent(wired, grid_quantity, peer_quantity, blocked):
    from factorlab.trading.contracts import Position

    adapter, gateway, controller = make_demo(wired)
    reauthorize(adapter, max_margin=D(7))
    controller.limits = replace(controller.limits, account_budget=D(27))
    controller.store.record_metadata('demo:static-shared-account:v1',
        dict(grid=['NVDAUSDT'], portfolio=['QQQUSDT'], grid_budget=D(7), portfolio_budget=D(20)))
    gateway.state.positions['QQQUSDT'] = Position('QQQUSDT', D(peer_quantity), D(100), D(100), 'USDT')
    gateway.state.instruments['QQQUSDT'] = Instrument('QQQUSDT', 'USDT')
    gateway.state.quotes['QQQUSDT'] = Quote('QQQUSDT', D(100), NOW)
    try:
        # Exercise the final capability admission without an unrelated controller
        # exposure rejection hiding the account-margin boundary.
        opening = intent('d03-grid', quantity=grid_quantity)
        controller._admitted_intent = opening
        if blocked:
            with pytest.raises(SafetyBlocked, match=blocked):
                gateway._network_admission(opening)
        else:
            gateway._network_admission(opening)
    finally:
        controller._admitted_intent = None
        controller.store.close()
        adapter.store.close()


@pytest.fixture
def wired(monkeypatch):
    fake, requests = NetworkFixture(), []
    class Result:
        def __init__(self, response):
            self.status, self.headers, self.body = response.status, response.headers, response.body
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self, size):
            return self.body
    def open_stub(request, timeout):
        parsed = urlsplit(request.full_url)
        assert parsed.scheme == 'https' and parsed.netloc == 'demo-fapi.binance.com'
        requests.append(request)
        signed = SignedRequest(request.get_method(), parsed.path, parsed.query,
                               dict(request.header_items()), E.DEMO)
        return Result(fake(signed, timeout))
    def opener(*handlers):
        assert len(handlers) == 1
        assert handlers[0].redirect_request(None, None, 302, '', {}, 'https://fapi.binance.com') is None
        return SimpleNamespace(open=open_stub)
    monkeypatch.setattr('factorlab.integrations.binance_futures_trading.network.build_opener', opener)
    monkeypatch.setattr('factorlab.integrations.binance_futures_trading.protocol.build_opener',
                        lambda *args: pytest.fail('real connector forbidden in offline suite'))
    return fake, requests


def make_demo(wired, protocol=':memory:', paper=':memory:', authorized=True):
    import hashlib
    credentials = Credentials('demo-key', 'demo-secret', E.DEMO)
    account = 'DEMO:FactorLab-Demo:' + hashlib.sha256(b'demo-key').hexdigest()
    authorization = DemoNetworkAuthorization(plan(account)) if authorized else None
    transport = DemoNetworkTransport(authorization=authorization)
    client = FuturesClient(credentials, environment=E.DEMO, transport=transport, clock=lambda: NOW.timestamp())
    adapter = DemoFuturesAdapter(client, PaperStore(protocol), clock=lambda: NOW)
    observation = observe_demo_rules(adapter, source_version='OFFLINE_HTTP_STUB')
    if not authorized:
        return adapter, None, None
    gateway = DemoExecutionGateway(adapter, observation, (Instrument('NVDAUSDT', 'USDT'),), {'USDT': D('1000')})
    controller = TradingController(gateway, PaperStore(paper), clock=lambda: NOW,
                                  limits=RiskLimits(D('500'), D('500'), D('800'), 10))
    gateway.bind_controller(controller)
    controller.quote(Quote('NVDAUSDT', D('100'), NOW))
    gateway.recover(controller)
    return adapter, gateway, controller


@pytest.mark.parametrize('side', [Side.BUY, Side.SELL])
@pytest.mark.parametrize('limit', [None, '100.01'])
def test_http_request_contract(wired, side, limit):
    a, g, c = make_demo(wired)
    assert c.submit(intent('d03-one', side=side, limit=limit)).status == S.SUBMITTED
    assert c.cancel('d03-one').status == S.CANCELED
    writes = [r for r in wired[1] if r.get_method() != 'GET']
    assert [r.get_method() for r in writes] == ['POST', 'DELETE']
    params = parse_qs(urlsplit(writes[0].full_url).query)
    assert params['newClientOrderId'] == ['d03-one'] and params['quantity'] == ['2']
    assert params['side'] == [side.value] and 'signature' in params
    assert a.order('d03-one').status == S.CANCELED


def test_default_and_invalid_capabilities(wired, monkeypatch):
    a, _, _ = make_demo(wired, authorized=False)
    for method in ('POST', 'DELETE'):
        with pytest.raises(SafetyBlocked):
            a.client.request(method, '/fapi/v1/order')
    for invalid in (True, {}, DemoExecutionAuthorization()):
        with pytest.raises(SafetyBlocked):
            DemoNetworkTransport(authorization=invalid)
    for name in ('BINANCE_TRADE', 'BINANCE_LIVE', 'DEMO_NETWORK_WRITE'):
        monkeypatch.setenv(name, 'true')
    for env in E:
        client = FuturesClient(Credentials('k', 's', env), environment=env,
            transport=ReadOnlyNetworkTransport(environment=env, permit_account_read=True))
        for method in ('POST', 'DELETE', 'PUT'):
            with pytest.raises(SafetyBlocked):
                client.request(method, '/fapi/v1/order')
    assert all(r.get_method() == 'GET' for r in wired[1])


def reauthorize(adapter, **changes):
    transport = adapter.client.transport
    updated = replace(transport.authorization.plan, **changes)
    adapter.client.transport = replace(transport, authorization=DemoNetworkAuthorization(updated))


def test_wrong_environment_host_account_and_no_direct_dispatch(wired):
    a, g, c = make_demo(wired)
    transport = a.client.transport
    with pytest.raises(FrozenInstanceError):
        transport.environment = E.PRODUCTION
    with pytest.raises(FrozenInstanceError):
        transport.host = 'https://fapi.binance.com'
    with pytest.raises(SafetyBlocked):
        FuturesClient(Credentials('k', 's', E.PRODUCTION), environment=E.DEMO, transport=transport)
    with pytest.raises(SafetyBlocked):
        a.client.request('POST', '/fapi/v1/order', {})
    with pytest.raises(SafetyBlocked):
        a.submit_order(intent('d03-direct'))
    reauthorize(a, account_id='DEMO:FactorLab-Demo:other')
    with pytest.raises(SafetyBlocked, match='account mismatch'):
        c.submit(intent('d03-one'))
    assert all(r.get_method() == 'GET' for r in wired[1])


@pytest.mark.parametrize('change', [dict(max_quantity=D('0')), dict(max_loss=D('NaN')),
    dict(max_seconds=0), dict(max_orders=True), dict(order_types=frozenset()),
    dict(environment=E.PRODUCTION), dict(symbol='invalid/symbol'), dict(cleanup=''), dict(recovery='')])
def test_plan_rejects_missing_or_invalid_limits(change):
    with pytest.raises(ValueError):
        plan('DEMO:FactorLab-Demo:test', **change)


@pytest.mark.parametrize('condition', ['mode', 'margin', 'brackets', 'canTrade', 'locked', 'kill',
    'quantity', 'notional', 'count', 'open', 'loss', 'occupied', 'expired', 'symbol', 'prefix'])
def test_admission_rejects(wired, condition):
    a, g, c = make_demo(wired)
    transport = a.client.transport
    order = intent('d03-one')
    if condition == 'mode':
        a.facts = replace(a.facts, hedge_mode=None)
    elif condition == 'margin':
        a.facts = replace(a.facts, assets=({'asset': 'USDT', 'walletBalance': '1000'},))
    elif condition == 'brackets':
        g.rules = replace(g.rules, brackets=())
    elif condition == 'canTrade':
        a.facts = replace(a.facts, can_trade=None)
    elif condition == 'locked':
        from factorlab.integrations.binance_futures_trading.quantitative import observe_quantitative
        a.facts = replace(a.facts, quantitative=observe_quantitative(
            {'indicators': {'ACCOUNT': [{'indicator': 'TMV', 'isLocked': True}]}}))
    elif condition == 'kill':
        c.set_kill_switch()
    elif condition == 'quantity':
        order = intent('d03-one', quantity='3')
    elif condition == 'notional':
        reauthorize(a, max_notional=D('10'))
    elif condition in ('count', 'open'):
        reauthorize(a, max_orders=1, max_open_orders=1)
        c.submit(intent('d03-first'))
    elif condition == 'loss':
        g._initial_equity = D('1010')
    elif condition == 'occupied':
        reauthorize(a, max_margin=D('10'))
    elif condition == 'expired':
        transport.authorization.revoke()
    elif condition == 'symbol':
        order = replace(order, instrument_id='BTCUSDT')
    else:
        order = intent('wrong-prefix')
    before = len([r for r in wired[1] if r.get_method() != 'GET'])
    with pytest.raises((SafetyBlocked, ValueError)):
        c.submit(order)
    assert len([r for r in wired[1] if r.get_method() != 'GET']) == before


def test_confirmed_fee_triggers_loss_limit_before_rest(wired):
    a, g, c = make_demo(wired)
    reauthorize(a, max_loss=D('.05'))
    c.submit(intent('d03-one', quantity='.99'))
    message = wired[0].trade_update('d03-one', '.99')
    c.replay(UserDataEvents(a).parse(message))
    assert a.facts.usdt()['walletBalance'] == D(1000)
    assert c.account().assets[0].total == D('999.901')
    with pytest.raises(SafetyBlocked, match='virtual loss limit'):
        c.submit(intent('d03-two', quantity='.1'))
    assert len([r for r in wired[1] if r.get_method() == 'POST']) == 1


def test_unknown_submit_cancel_and_duplicate_recovery(wired):
    a, g, c = make_demo(wired)
    fake, requests = wired
    fake.timeout_next = True
    assert c.submit(intent('d03-one')) is None
    assert a.order('d03-one').reconcile_required
    with pytest.raises(ValueError):
        c.submit(intent('d03-one'))
    g.recover(c)
    message = fake.trade_update('d03-one', '0.5')
    c.replay(UserDataEvents(a).parse(message))
    c.replay(UserDataEvents(a).parse(message))
    fake.response_next = Response(503, {}, b'{"code":-1007}')
    assert c.cancel('d03-one') is None
    g.recover(c)
    assert a.order('d03-one').cumulative_filled_quantity == D('0.5')
    assert len([r for r in requests if r.get_method() == 'POST']) == 1
    assert len([r for r in requests if r.get_method() == 'DELETE']) == 1


@pytest.mark.parametrize('response', [Response(429, {'Retry-After': '60'}, b'{"code":-1003}'),
                                      Response(500, {}, b'{"code":-1007}')])
def test_http_uncertainty_does_not_retry(wired, response):
    a, g, c = make_demo(wired)
    wired[0].response_next = response
    assert c.submit(intent('d03-one')) is None
    assert a.order('d03-one').reconcile_required
    before = len(wired[1])
    with pytest.raises(ValueError):
        c.submit(intent('d03-one'))
    assert len(wired[1]) == before


def test_capability_cannot_restore(wired, tmp_path):
    import subprocess
    import sys
    a, g, c = make_demo(wired)
    with pytest.raises(TypeError):
        pickle.dumps(a.client.transport.authorization)
    with pytest.raises(TypeError):
        pickle.dumps(a.client.transport)
    result = subprocess.run([sys.executable, '-c', '''
import os
from factorlab.integrations.binance_futures_trading.network import DemoNetworkTransport
os.environ['DEMO_NETWORK_WRITE']='true'
assert not DemoNetworkTransport().permitted()
print('NO_RESTORED_AUTHORIZATION')
'''], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'NO_RESTORED_AUTHORIZATION'


def test_redirect_does_not_follow_or_fallback(wired):
    a, g, c = make_demo(wired)
    wired[0].response_next = Response(302, {'Location': 'https://fapi.binance.com/fapi/v1/order'}, b'{}')
    assert c.submit(intent('d03-one')).status == S.REJECTED
    assert len([r for r in wired[1] if r.get_method() == 'POST']) == 1


def test_recovery_without_network_capability_and_changed_key_rejection(wired, tmp_path):
    protocol, paper = tmp_path / 'protocol.sqlite', tmp_path / 'paper.sqlite'
    a, _, c = make_demo(wired, protocol, paper)
    c.submit(intent('d03-one'))
    wired[0].trade_update('d03-one', '0.5')
    a.store.close()
    c.store.close()

    client = FuturesClient(Credentials('demo-key', 'demo-secret', E.DEMO), environment=E.DEMO,
        transport=DemoNetworkTransport(), clock=lambda: NOW.timestamp())
    restored = DemoFuturesAdapter(client, PaperStore(protocol), clock=lambda: NOW)
    assert restored.order('d03-one').reconcile_required
    before = len(wired[1])
    observation = observe_demo_rules(restored, source_version='OFFLINE_HTTP_STUB')
    gateway = DemoExecutionGateway(restored, observation, (Instrument('NVDAUSDT', 'USDT'),), {'USDT': D('1000')})
    controller = TradingController(gateway, PaperStore(paper), clock=lambda: NOW, limits=c.limits)
    gateway.bind_controller(controller)
    recovered = gateway.recover(controller)
    assert recovered.reconciled
    assert recovered.positions[0].quantity == D('0.5')
    assert recovered.assets[0].total == D('999.95')
    assert recovered.open_orders[0].status == S.PARTIALLY_FILLED
    assert recovered.open_orders[0].cumulative_fee == D('0.05')
    assert gateway.recover(controller) == recovered

    with pytest.raises(SafetyBlocked, match='authorization'):
        controller.submit(intent('d03-two'))
    with pytest.raises(SafetyBlocked, match='authorization'):
        controller.cancel('d03-one')
    client.credentials = Credentials('another-key', 'secret', E.DEMO)
    with pytest.raises(SafetyBlocked):
        restored.query_order('d03-one')
    assert {r.get_method() for r in wired[1][before:]} == {'GET'}


def test_shared_controller_cannot_be_bypassed_and_margin_tracks_fills(wired):
    a, g, c = make_demo(wired)
    with pytest.raises(SafetyBlocked, match='shared controller'):
        g.submit_order(intent('d03-direct'))
    reauthorize(a, max_margin=D('300'))
    c.submit(intent('d03-one'))
    with pytest.raises(SafetyBlocked, match='shared controller'):
        g.cancel_order('d03-one')
    with pytest.raises(SafetyBlocked, match='shared controller'):
        a.cancel_order('d03-one')
    c.replay(UserDataEvents(a).parse(wired[0].trade_update('d03-one', '2')))
    with pytest.raises(SafetyBlocked, match='margin limit'):
        c.submit(intent('d03-two'))
    assert [r.get_method() for r in wired[1] if r.get_method() != 'GET'] == ['POST']
    assert c._admitted_intent is None


@pytest.mark.parametrize('quantity,limit', [('0.001', None), ('0.01', None), ('2', '100.001'), ('2', '104')])
def test_network_path_exchange_filters(wired, quantity, limit):
    a, g, c = make_demo(wired)
    with pytest.raises((SafetyBlocked, ValueError)):
        c.submit(intent('d03-one', quantity=quantity, limit=limit))
    assert all(r.get_method() == 'GET' for r in wired[1])


def test_cancel_http_timeout_query_only_recovery(wired, monkeypatch):
    a, g, c = make_demo(wired)
    c.submit(intent('d03-one'))
    from factorlab.integrations.binance_futures_trading import network
    original = network.build_opener
    def opener(*args):
        wrapped = original(*args)
        def dispatch(request, timeout):
            response = wrapped.open(request, timeout)
            if request.get_method() == 'DELETE':
                raise TimeoutError('offline cancellation reply lost')
            return response
        return SimpleNamespace(open=dispatch)
    monkeypatch.setattr(network, 'build_opener', opener)
    assert c.cancel('d03-one') is None
    assert a.order('d03-one').reconcile_required
    g.recover(c)
    assert a.order('d03-one').status == S.CANCELED
    assert len([r for r in wired[1] if r.get_method() == 'DELETE']) == 1


def test_preflight_retains_only_public_rules_and_conclusions(monkeypatch):
    from factorlab.integrations.binance_futures_trading.preflight import inspect
    client = FuturesClient(Credentials('k', 's', E.DEMO), environment=E.DEMO,
        transport=ReadOnlyNetworkTransport(environment=E.DEMO, permit_account_read=True),
        clock=lambda: NOW.timestamp())
    fixture = NetworkFixture()
    def read(method, path, params=None, *, signed=True):
        assert method == 'GET'
        result = json.loads(fixture(client.build(method, path, params, signed=signed), 10).body)
        if path == '/fapi/v3/account':
            result.pop('canTrade')
            result['private_marker'] = 'NEVER_RETAIN_ACCOUNT_RESPONSE'
        if path == '/fapi/v1/apiTradingStatus':
            return {'indicators': {}}
        return result
    monkeypatch.setattr(client, 'request', read)
    report = inspect(client)
    assert report['network_writes'] == 0 and len(report['endpoints']) == 10
    assert report['execution_admission'] == 'BLOCKED'
    assert 'account_can_trade' in report['unknown']
    assert 'quantitative_trading_unlocked' not in report['conditions']
    assert report['quantitative_risk']['scopes']['ACCOUNT'] == {'status': 'NOT_REPORTED'}
    assert 'NEVER_RETAIN_ACCOUNT_RESPONSE' not in json.dumps(report)


@pytest.mark.parametrize('indicators, blocked', [
    ({}, False), ({'NVDAUSDT': []}, False),
    ({'NVDAUSDT': [{'indicator': 'UFR', 'isLocked': False}]}, False),
    ({'ACCOUNT': [{'indicator': 'TMV', 'isLocked': False}]}, False),
    ({'BTCUSDT': [{'indicator': 'UFR', 'isLocked': True}]}, False),
    ({'NVDAUSDT': [{'indicator': 'NEW', 'isLocked': True}]}, True),
    ({'ACCOUNT': [{'indicator': 'TMV', 'isLocked': True}]}, True),
])
def test_concrete_lock_admission_through_controller(wired, indicators, blocked):
    from factorlab.integrations.binance_futures_trading.quantitative import observe_quantitative
    a, _, c = make_demo(wired)
    a.facts = replace(a.facts, quantitative=observe_quantitative({'indicators': indicators}))
    if blocked:
        with pytest.raises(SafetyBlocked, match='quantitative trading lock'):
            c.submit(intent('d03-event'))
        assert not [r for r in wired[1] if r.get_method() != 'GET']
    else:
        assert c.submit(intent('d03-event')).status == S.SUBMITTED


@pytest.mark.parametrize('response, category', [
    (Response(429, {'Retry-After': '60'}, b'{"code":-1003}'), 'RATE_LIMIT'),
    (Response(401, {}, b'{"code":-2015}'), 'AUTH'),
    (Response(400, {}, b'{"code":-1022}'), 'SIGNATURE'),
    (Response(503, {}, b'{"code":-1000}'), 'EXCHANGE_REJECTED'),
    (TimeoutError('private transport details'), 'DataQualityError'),
    (Response(200, {}, b'{"indicators":null}'), 'MALFORMED_RESPONSE'),
    (Response(200, {}, b'{"indicators":{"ACCOUNT":[{"indicator":"TMV","isLocked":true},{"indicator":"TMV","isLocked":false}]}}'), 'CONFLICTING_FIELDS'),
])
def test_failed_observation_disconnects_without_retry(wired, monkeypatch, response, category):
    from factorlab.errors import DataQualityError
    a, _, _ = make_demo(wired)
    original = a.client.transport.__class__.__call__
    reads = []
    def respond(transport, request, timeout):
        if request.path == '/fapi/v1/apiTradingStatus':
            reads.append(request.path)
            if isinstance(response, Exception):
                raise response
            return response
        return original(transport, request, timeout)
    monkeypatch.setattr(a.client.transport.__class__, '__call__', respond)
    with pytest.raises(DataQualityError, match='account read failed' if isinstance(response, TimeoutError) else category):
        a.read_facts()
    assert len(reads) == 1
    assert not a.reconciled
    assert a.facts is None
    assert a.quantitative_observation.error == category
    assert a.quantitative_observation.report('NVDAUSDT')['status'] == 'UNKNOWN'
    assert not [r for r in wired[1] if r.get_method() != 'GET']


@pytest.mark.parametrize('flag', [True, False, None, 'true'])
def test_demo_refresh_uses_v2_can_trade_when_v3_omits_it(wired, monkeypatch, flag):
    a, _, _ = make_demo(wired)
    original = a.client.request
    calls = []
    def request(method, path, params=None, **kwargs):
        if path == '/fapi/v2/account':
            calls.append(path)
            return {'canTrade': flag}
        payload = original(method, path, params, **kwargs)
        if path == '/fapi/v3/account':
            payload.pop('canTrade')
        return payload
    monkeypatch.setattr(a.client, 'request', request)
    facts = a.read_facts()
    assert facts.can_trade is (flag if type(flag) is bool else None)
    assert calls == ['/fapi/v2/account']


def test_empty_live_shape_observation_refreshes_and_admits(wired, monkeypatch):
    a, _, c = make_demo(wired)
    original = a.client.request
    def request(method, path, params=None, **kwargs):
        if path == '/fapi/v1/apiTradingStatus':
            assert not params
            return {'indicators': {}}
        return original(method, path, params, **kwargs)
    monkeypatch.setattr(a.client, 'request', request)
    facts = a.read_facts()
    assert facts.quantitative.report('NVDAUSDT')['scopes']['ACCOUNT']['status'] == 'NOT_REPORTED'
    assert c.submit(intent('d03-empty')).status == S.SUBMITTED
