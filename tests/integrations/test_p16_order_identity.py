from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from factorlab.integrations.binance_futures_trading.adapter import FuturesAdapter
from factorlab.integrations.binance_futures_trading.network import DemoNetworkTransport
from factorlab.integrations.binance_futures_trading.protocol import Environment, SignedRequest, SafetyBlocked


@pytest.mark.parametrize('identity,valid', [
    ('orderId=123', True), ('origClientOrderId=original', True),
    ('orderId=123&origClientOrderId=original', False), ('orderId=0', False),
    ('orderId=-1', False), ('orderId=abc', False), ('orderId=1&orderId=2', False), ('', False)])
def test_demo_query_transport_requires_one_original_identity(monkeypatch, identity, valid):
    http = Mock(return_value='response')
    monkeypatch.setattr('factorlab.integrations.binance_futures_trading.network._request_http', http)
    request = SignedRequest('GET', '/fapi/v1/order', 'symbol=BTCUSDT&' + identity,
                            {}, Environment.DEMO)
    if valid:
        assert DemoNetworkTransport()(request, 1) == 'response'
        http.assert_called_once()
    else:
        with pytest.raises(SafetyBlocked, match='one original order identity'):
            DemoNetworkTransport()(request, 1)
        http.assert_not_called()


@pytest.mark.parametrize('exchange_id', [None, '123456789012345678'])
def test_order_query_uses_original_exchange_id_when_known(exchange_id):
    order = SimpleNamespace(exchange_order_id=exchange_id,
                            intent=SimpleNamespace(instrument_id='BTCUSDT'))
    client = SimpleNamespace(request=Mock(return_value={'clientOrderId': 'original'}))
    session = SimpleNamespace(_validate_network_identity=Mock(), order=lambda key: order,
        client=client, _rest_order=Mock(return_value='confirmed'))
    assert FuturesAdapter.query_order(session, 'original') == 'confirmed'
    identity = {'origClientOrderId': 'original'} if exchange_id is None else {'orderId': exchange_id}
    client.request.assert_called_once_with('GET', '/fapi/v1/order', dict(symbol='BTCUSDT', **identity))
    session._rest_order.assert_called_once_with({'clientOrderId': 'original'}, 'original')
