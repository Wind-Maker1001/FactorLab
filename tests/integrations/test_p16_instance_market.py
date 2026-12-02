from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from factorlab.integrations.binance_futures_trading.demo_session import DemoSession
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.integrations.binance_futures_trading.rules import order_parameters
from factorlab.trading import OrderType
from test_binance_demo_execution import intent


def test_instance_market_preserves_owner_admission_and_unpriced_request(monkeypatch):
    order = replace(intent('di-market'), order_type=OrderType.MARKET, limit_price=None)
    owners = Mock()
    monkeypatch.setattr(
        'factorlab.integrations.binance_futures_trading.demo_allocations.DemoAllocations',
        lambda controller: owners)
    monkeypatch.setattr(
        'factorlab.integrations.binance_futures_trading.demo_session.demo_account_configuration',
        lambda facts, symbol: 'configuration')
    authorization = SimpleNamespace(plan=SimpleNamespace(
        symbol=order.instrument_id, account_id='account'))
    guard = Mock()
    session = SimpleNamespace(
        _write_guard=object(), adapter=SimpleNamespace(
            account_id='account', read_facts=lambda: SimpleNamespace(open_orders=[])),
        controller=SimpleNamespace(_atomic=lambda action: action()),
        gateway=SimpleNamespace(state=SimpleNamespace(instruments={}, orders={}),
            read_account=lambda: SimpleNamespace(reconciled=True)),
        client=SimpleNamespace(transport=SimpleNamespace(authorizations={})),
        _instance_guards={}, _protocol_ids=lambda: set(),
        symbol_context=lambda symbol: SimpleNamespace(configuration='configuration'),
        _require_absent=Mock(), _submit_prepared=Mock(return_value='submitted'))
    assert DemoSession.submit_instance_intent(session, order, instance_id='one',
        allocation_id='funded', authorization=authorization, guard=guard) == 'submitted'
    owners.claim.assert_called_once_with(order, instance_id='one', allocation_id='funded')
    owners.admit.assert_called_once_with(order, instance_id='one', allocation_id='funded')
    session._require_absent.assert_called_once_with(order.client_order_id,
        symbol=order.instrument_id)
    session._submit_prepared.assert_called_once_with(order, None)
    assert session.client.transport.authorizations[order.client_order_id] is authorization
    assert session._instance_guards[order.client_order_id] is guard
    parameters = order_parameters(order)
    assert parameters['type'] == 'MARKET'
    assert 'price' not in parameters
    assert 'timeInForce' not in parameters

    session._write_guard = None
    with pytest.raises(SafetyBlocked, match='existing Execute owner'):
        DemoSession.submit_instance_intent(session, order, instance_id='one',
            allocation_id='funded', authorization=authorization, guard=guard)


def test_instance_market_rejects_foreign_capability_before_claim(monkeypatch):
    owners = Mock()
    monkeypatch.setattr(
        'factorlab.integrations.binance_futures_trading.demo_allocations.DemoAllocations',
        lambda controller: owners)
    order = replace(intent('di-foreign'), order_type=OrderType.MARKET, limit_price=None)
    session = SimpleNamespace(_write_guard=object(), adapter=SimpleNamespace(account_id='account'))
    authorization = SimpleNamespace(plan=SimpleNamespace(symbol=order.instrument_id, account_id='foreign'))
    with pytest.raises(SafetyBlocked, match='symbol or account mismatch'):
        DemoSession.submit_instance_intent(session, order, instance_id='one',
            allocation_id='funded', authorization=authorization, guard=Mock())
    owners.claim.assert_not_called()
