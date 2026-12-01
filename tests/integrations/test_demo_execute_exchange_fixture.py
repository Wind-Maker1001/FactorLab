"""Order identity contracts for the loopback systemd exchange."""
from urllib.parse import urlencode

import pytest

from tools.ci.demo_execute_systemd import OfflineDemoExchange


@pytest.mark.parametrize('selector', ['orderId', 'origClientOrderId'])
def test_order_query_and_cancel_preserve_exchange_identity(selector):
    exchange = OfflineDemoExchange()
    status, submitted = exchange.handle('POST', '/fapi/v1/order', urlencode(dict(
        symbol='NVDAUSDT', newClientOrderId='original-client', side='BUY', type='LIMIT',
        positionSide='BOTH', price='150', quantity='.04', timeInForce='GTC')))
    assert status == 200
    value = submitted['orderId'] if selector == 'orderId' else submitted['clientOrderId']
    query = dict(symbol='NVDAUSDT', **{selector: value})
    assert exchange.handle('GET', '/fapi/v1/order', urlencode(query)) == (200, submitted)
    assert exchange.handle('GET', '/fapi/v1/order', urlencode(dict(query, symbol='QQQUSDT'))) == (400, {'code': -2013})
    assert exchange.handle('GET', '/fapi/v1/order', urlencode(dict(symbol='NVDAUSDT', **{selector: 'missing'}))) == (400, {'code': -2013})
    status, canceled = exchange.handle('DELETE', '/fapi/v1/order', urlencode(query))
    assert status == 200 and canceled['status'] == 'CANCELED'
    assert canceled['orderId'] == submitted['orderId']
    assert canceled['clientOrderId'] == submitted['clientOrderId']
    assert exchange.handle('GET', '/fapi/v1/order', urlencode(query)) == (200, canceled)
    assert len(exchange.orders) == 1
