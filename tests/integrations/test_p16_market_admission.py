from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

from factorlab.errors import DataQualityError
from factorlab.integrations.binance.client import Response
from factorlab.integrations.binance_futures_trading.demo_market_collection import CollectionRequests
from factorlab.integrations.binance_futures_trading.demo_market_feed import FeedPaused
from factorlab.integrations.binance_futures_trading.market_admission import PublicHistoryAdmission, history_weight
from factorlab.integrations.binance_futures_trading.observability import ObservedClient, RequestCounts
from factorlab.integrations.binance_futures_trading.protocol import OfflineTransport


def info(limit=2400):
    return {'rateLimits': [dict(rateLimitType='REQUEST_WEIGHT', interval='MINUTE',
                                intervalNum=1, limit=limit)]}


@pytest.mark.parametrize('limit,weight', [(1, 1), (99, 1), (100, 2), (499, 2),
                                         (500, 5), (1000, 5), (1001, 10), (1500, 10)])
def test_exact_official_kline_weight_brackets(limit, weight):
    assert history_weight('/fapi/v1/klines', dict(limit=limit)) == weight


def test_atomic_reservations_and_explicit_exchange_windows():
    budget = PublicHistoryAdmission(clock=lambda: 1)
    budget.configure(info(5))
    assert budget.reserve('/fapi/v1/klines', dict(limit=499)) == 0
    assert budget.reserve('/fapi/v1/klines', dict(limit=499)) == 0
    assert budget.reserve('/fapi/v1/klines', dict(limit=499)) == 59
    assert budget.reserve('/fapi/v1/klines', dict(limit=1)) == 0
    assert budget.reserve('/fapi/v1/klines', dict(limit=1), now=60) == 0


def test_multiple_windows_preserve_exchange_interval_header_units():
    budget = PublicHistoryAdmission(clock=lambda: 1)
    budget.configure({'rateLimits': [
        dict(rateLimitType='REQUEST_WEIGHT', interval='SECOND', intervalNum=10, limit=5),
        dict(rateLimitType='REQUEST_WEIGHT', interval='MINUTE', intervalNum=60, limit=10)]})
    budget.observe('/fapi/v3/account', {'X-MBX-USED-WEIGHT-60M': '10'})
    assert budget.reserve('/fapi/v1/klines', dict(limit=1)) == 3599
    assert budget.reserve('/fapi/v1/klines', dict(limit=1), now=3600) == 0


def test_funding_has_separate_shared_rolling_five_minute_budget():
    budget = PublicHistoryAdmission(clock=lambda: 1)
    budget.configure(info())
    for _ in range(500):
        assert budget.reserve('/fapi/v1/fundingRate', {}) == 0
    assert budget.reserve('/fapi/v1/fundingRate', {}) == 300
    assert budget.reserve('/fapi/v1/premiumIndex', {'symbol': 'BTCUSDT'}) == 0
    assert budget.reserve('/fapi/v1/fundingRate', {}, now=301) == 0


def test_exchange_headers_and_outstanding_read_reservations_share_capacity():
    budget = PublicHistoryAdmission(clock=lambda: 1)
    budget.configure(info(10))
    budget.wait('/fapi/v1/klines', dict(limit=499))
    budget.observe('/fapi/v3/account', {'X-MBX-USED-WEIGHT-1M': '8'})
    assert budget.reserve('/fapi/v1/klines', dict(limit=1)) == 59
    budget.observe('/fapi/v1/ticker/bookTicker', {'X-MBX-USED-WEIGHT-1M': '9999'})
    assert budget.windows[60] == (0, 10)
    budget.release('/fapi/v1/klines')
    assert not budget.pending


def test_background_quota_wait_does_not_hold_owner_admission_lock_and_shutdown_wakes_it():
    requests = RequestCounts()
    requests.market_admission = PublicHistoryAdmission(clock=lambda: 1)
    requests.market_admission.configure(info(1))
    requests.market_admission.reserve('/fapi/v1/klines', dict(limit=1))
    collection = CollectionRequests(requests)
    blocked = Event()
    condition = requests.market_admission.condition
    original_wait = condition.wait
    def waiting(timeout):
        blocked.set()
        return original_wait(timeout)
    condition.wait = waiting
    client = ObservedClient(transport=OfflineTransport(), request_counts=collection)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(client.request, 'GET', '/fapi/v1/klines',
                                 dict(symbol='BTCUSDT', limit=1), signed=False)
        try:
            assert blocked.wait(2)
            assert requests.admission_lock.acquire(blocking=False)
            requests.admission_lock.release()
            # The owner's normal request path has no blocking history hook.
            requests.admit_public_history('GET', '/fapi/v3/account', {})
        finally:
            requests.market_admission.close()
        with pytest.raises(FeedPaused, match='STOPPED'):
            future.result(timeout=2)


def test_failed_http_keeps_consumed_quota_but_clears_inflight_reservation():
    class Transport(OfflineTransport):
        def __call__(self, request, timeout):
            raise TimeoutError
    requests = RequestCounts()
    requests.market_admission = PublicHistoryAdmission(clock=lambda: 1)
    requests.market_admission.configure(info(2))
    client = ObservedClient(transport=Transport(), request_counts=CollectionRequests(requests))
    with pytest.raises(DataQualityError, match='account read failed'):
        client.request('GET', '/fapi/v1/klines', dict(symbol='BTCUSDT', limit=499), signed=False)
    assert not requests.market_admission.pending
    assert requests.market_admission.reserve('/fapi/v1/klines', dict(limit=1)) == 59


def test_real_observed_clients_share_limits_without_credentials_or_extra_per_symbol_fetches():
    calls = []
    class Transport(OfflineTransport):
        def __call__(self, request, timeout):
            calls.append(request.path)
            payload = info(10) if request.path == '/fapi/v1/exchangeInfo' else []
            return Response(200, {'X-MBX-USED-WEIGHT-1M': '1'}, json.dumps(payload).encode())
    requests = RequestCounts()
    clients = [ObservedClient(transport=Transport(), request_counts=CollectionRequests(requests))
               for _ in range(2)]
    for client in clients:
        requests.market_admission.ensure_configured(client)
        client.request('GET', '/fapi/v1/klines', dict(symbol='BTCUSDT', limit=499), signed=False)
    assert calls == ['/fapi/v1/exchangeInfo', '/fapi/v1/klines', '/fapi/v1/klines']
    assert clients[0].request_counts.market_admission is clients[1].request_counts.market_admission
    assert not requests.market_admission.pending
