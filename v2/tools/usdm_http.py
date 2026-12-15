"""Public USD-M hourly request adapter. Transport and UTC-ms clock are injected."""
from urllib.parse import urlencode

from usdm_collect import H

ENDPOINT = 'https://fapi.binance.com/fapi/v1/klines'


class PageError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(f'USD-M klines HTTP {status}')


def hourly_fetch(*, transport, clock):
    """Build collect's fetch. transport(method, url) returns (status, full body bytes).

    One call per request. A failed request stops collection; invoke collect again
    after the caller's rate-limit or connection handling.
    """
    def fetch(asset, start, end):
        if start % H or end % H or not 0 < end-start <= 1500*H:
            raise ValueError('expected 1..1500 complete hourly slots')
        query = urlencode(dict(symbol=asset, interval='1h', startTime=start,
                               endTime=end-1, limit=(end-start)//H))
        status, body = transport('GET', ENDPOINT+'?'+query)
        if status != 200:
            raise PageError(status)
        received_at = clock()
        return body.decode('utf-8'), received_at
    return fetch
