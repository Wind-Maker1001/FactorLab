from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_market_feed import read_closed_bars
from factorlab.integrations.binance_futures_trading.demo_market_collection import DemoSymbolCollections
from factorlab.integrations.binance_futures_trading.market import closed_kline
from factorlab.trading.storage import decode, dumps
import json


def at(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


class Reader:
    def __init__(self, count):
        self.server = count * 3600000
        self.calls = []

    def demo_time(self, **_):
        return SimpleNamespace(lower_ms=self.server)

    def request(self, method, path, params, **_):
        self.calls.append(dict(params))
        return [[opened, '10', '12', '9', '11', '3', opened + 3599999, '31.25']
                for opened in range(params['startTime'], params['endTime'] + 1, 3600000)]


def test_true_quote_volume_and_receipt_survive_serialization():
    reader = Reader(1)
    received = at(reader.server + 2000)
    bars, _, receipt = read_closed_bars(reader, symbol='BTCUSDT', interval='1h',
        start=0, page_boundary=reader.server, server=reader.server,
        receipt_clock=lambda: received)
    bar = bars[0]
    payload = decode(json.loads(dumps(asdict(bar))))
    assert payload['quote_volume'] == D('31.25') != bar.close * bar.volume
    assert payload['volume'] == D(3)
    assert payload['acquisition_channel'] == 'REST:/fapi/v1/klines'
    assert replace(bar, acquisition_channel='WEBSOCKET:btcusdt@kline_1h').same_market_data(bar)
    assert payload['exchange_closed_at'] == at(3599999)
    assert payload['closed_at'] == at(3600000)
    assert payload['available_at'] == payload['received_at'] == receipt == received
    assert replace(bar, available_at=received + timedelta(seconds=1),
                   received_at=received + timedelta(seconds=1)) == bar


def test_exchange_valid_close_preserves_skewed_host_receipt():
    reader = Reader(1)
    received = at(3597000)
    available = at(3602000)
    bars, _, receipt = read_closed_bars(reader, symbol='BTCUSDT', interval='1h',
        start=0, page_boundary=3600000, server=3602000,
        receipt_clock=lambda: received, availability_clock=lambda: available)
    bar = bars[0]
    assert bar.closed_at == at(3600000)
    assert bar.available_at == available
    assert bar.received_at == receipt == received
    with pytest.raises(ValueError, match='invalid bar availability'):
        replace(bar, available_at=at(3599999))


def test_1440_hour_warmup_and_incremental_window():
    reader = Reader(1440)
    bars = DemoSymbolCollections._read_bars(reader, 'BTCUSDT', '1h', None, 1440)
    assert len(bars) == 1440
    assert [call['limit'] for call in reader.calls] == [499, 499, 442]
    assert bars[0].opened_at == at(0)
    assert bars[-1].closed_at == at(reader.server)
    reader.server += 3600000
    incremental = DemoSymbolCollections._read_bars(reader, 'BTCUSDT', '1h',
        int(bars[-1].closed_at.timestamp() * 1000), 1440)
    assert len(incremental) == 1
    assert reader.calls[-1]['limit'] == 1
    assert incremental[0].opened_at == bars[-1].closed_at


def test_closed_websocket_bar_keeps_real_quote_volume_and_symbol():
    payload = dict(e='kline', s='BTCUSDT', E=3600100,
        k=dict(s='BTCUSDT', x=True, i='1h', t=0, T=3599999,
               o='10', h='12', l='9', c='11', v='3', q='31.25'))
    bar = closed_kline(payload, at(3600200), interval_seconds=3600, symbol='BTCUSDT')
    assert bar.symbol == 'BTCUSDT'
    assert bar.acquisition_channel == 'WEBSOCKET:btcusdt@kline_1h'
    assert bar.quote_volume == D('31.25')
    assert bar.available_at == at(3600100)
    assert bar.received_at == at(3600200)
    payload['k']['x'] = False
    assert closed_kline(payload, at(3600200), interval_seconds=3600, symbol='BTCUSDT') is None


def test_legacy_missing_quote_volume_is_unknown():
    reader = Reader(1)
    request = reader.request
    reader.request = lambda *args, **kwargs: [row[:7] for row in request(*args, **kwargs)]
    bars, _, _ = read_closed_bars(reader, symbol='BTCUSDT', interval='1h',
        start=0, page_boundary=reader.server, server=reader.server,
        receipt_clock=lambda: at(reader.server))
    assert bars[0].quote_volume is None


@pytest.mark.parametrize('amount', ['NaN', '-1', 'Infinity'])
def test_invalid_quote_volume_rejected(amount):
    reader = Reader(1)
    request = reader.request
    def invalid(*args, **kwargs):
        rows = request(*args, **kwargs)
        rows[0][7] = amount
        return rows
    reader.request = invalid
    with pytest.raises(ValueError, match='INVALID_OHLCV'):
        read_closed_bars(reader, symbol='BTCUSDT', interval='1h', start=0,
            page_boundary=reader.server, server=reader.server,
            receipt_clock=lambda: at(reader.server))


def test_exchange_cooldown_is_shared_by_market_readers():
    from factorlab.integrations.binance.client import Response
    from factorlab.integrations.binance_futures_trading.protocol import (
        FuturesClient, OfflineTransport, Environment, ExchangeError)
    class Limited(OfflineTransport):
        def __init__(self):
            self.calls = 0
        def __call__(self, request, timeout):
            self.calls += 1
            return Response(429, {'Retry-After': '60'}, b'{"code":-1003}')
    transport = Limited()
    owner = FuturesClient(transport=transport, environment=Environment.DEMO, clock=lambda: 1000)
    reader = FuturesClient(transport=transport, environment=Environment.DEMO, clock=lambda: 1000)
    reader.share_demo_clock(owner)
    for client in (reader, owner):
        with pytest.raises(ExchangeError) as error:
            client.request('GET', '/fapi/v1/premiumIndex', {'symbol': 'BTCUSDT'}, signed=False)
        assert error.value.category == 'RATE_LIMIT'
        assert error.value.retry_after == 60
    assert transport.calls == 1
