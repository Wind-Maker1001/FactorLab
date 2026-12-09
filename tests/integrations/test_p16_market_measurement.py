import importlib.util
import io
import json
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest


def load_tool(monkeypatch):
    from factorlab.integrations.binance_futures_trading import demo_market_feed
    return demo_market_feed


def mock_public_http(module, monkeypatch, get):
    def urlopen(url, *, timeout):
        assert timeout == 15
        parsed = urlsplit(url)
        params = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        for key in ('startTime', 'endTime', 'limit'):
            if key in params:
                params[key] = int(params[key])
        response = io.BytesIO(json.dumps(get(parsed.path, **params)).encode())
        response.headers = {'Content-Type': 'application/json'}
        return response
    monkeypatch.setattr(module.urllib.request, 'urlopen', urlopen)




def test_reader_rejects_writes_and_stops_at_budget(tmp_path, monkeypatch):
    module = load_tool(monkeypatch)
    mock_public_http(module, monkeypatch, lambda *args, **kwargs: {'serverTime': 0})
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE responses(endpoint,parameters,received_at,seconds,payload,headers)')
        reader = module.CaptureReader(db, max_requests=1)
        with pytest.raises(ValueError, match='unsigned public'):
            reader.request('POST', '/fapi/v1/order')
        reader.request('GET', '/fapi/v1/time')
        with pytest.raises(RuntimeError, match='budget exhausted'):
            reader.request('GET', '/fapi/v1/time')


def test_closed_bar_reader_preserves_quote_volume_and_page_bounds():
    from datetime import datetime, timezone
    from decimal import Decimal
    from factorlab.integrations.binance_futures_trading.demo_market_feed import read_closed_bars
    class Reader:
        def request(self, method, path, params, *, signed):
            assert method == 'GET' and not signed
            assert params['startTime'] == 0 and params['endTime'] == 3599999
            assert params['limit'] == 1
            return [[0, '10', '12', '9', '11', '3', 3599999, '31.25']]
    bars, _, _ = read_closed_bars(Reader(), symbol='SYNTHUSDT', interval='1h',
        start=0, page_boundary=3600000, server=3600000,
        receipt_clock=lambda: datetime(2024, 1, 1, tzinfo=timezone.utc))
    assert len(bars) == 1
    assert bars[0].quote_volume == Decimal('31.25')
