"""Allowlisted Binance public market-data request policies."""
from urllib.parse import urlencode

from factorlab._http import (
    PublicGetClient, Response, _NoRedirect, _write_json,
    powershell_transport, urllib_transport,
)

HOST = 'https://fapi.binance.com'
ENDPOINTS = frozenset({'ping', 'exchangeInfo', 'klines', 'fundingRate', 'premiumIndex',
                       'markPriceKlines', 'indexPriceKlines'})
PARAMETERS = {
    'ping': set(), 'exchangeInfo': set(), 'premiumIndex': {'symbol'},
    'klines': {'symbol', 'interval', 'startTime', 'endTime', 'limit'},
    'fundingRate': {'symbol', 'startTime', 'endTime', 'limit'},
    'markPriceKlines': {'symbol', 'interval', 'startTime', 'endTime', 'limit'},
    'indexPriceKlines': {'pair', 'interval', 'startTime', 'endTime', 'limit'},
}


class PublicClient(PublicGetClient):
    """No credentials, signing, arbitrary hosts, or non-GET capabilities."""

    host = HOST
    api_path = '/fapi/v1/'
    source = 'BINANCE_USDM'
    kline_limit = 1500
    endpoints = ENDPOINTS

    def _request_url(self, endpoint, params, cache):
        if endpoint not in self.endpoints or not set(params) <= PARAMETERS[endpoint]:
            raise ValueError('only allowlisted public market-data GET requests are supported')
        if cache:
            if endpoint in {'exchangeInfo', 'premiumIndex'}:
                raise ValueError('current snapshots cannot use historical request cache')
            if endpoint in {'klines', 'fundingRate', 'markPriceKlines', 'indexPriceKlines'}:
                end = int(params['endTime']) + 1
                if end > int(self.clock() * 1000):
                    raise ValueError('cannot cache future or unclosed historical requests')
                if endpoint != 'fundingRate':
                    from .market import INTERVALS
                    step = INTERVALS[params['interval']]
                    if end % step:
                        raise ValueError('cached klines must end on a completed UTC interval boundary')
        url = self.host + self.api_path + endpoint
        if params:
            url += '?' + urlencode(sorted(params.items()))
        return url

class SpotPublicClient(PublicClient):
    """Public spot observations, with the same receipts and request budgets."""

    host = 'https://api.binance.com'
    api_path = '/api/v3/'
    source = 'BINANCE_SPOT'
    kline_limit = 1000
    endpoints = frozenset({'ping', 'exchangeInfo', 'klines'})
