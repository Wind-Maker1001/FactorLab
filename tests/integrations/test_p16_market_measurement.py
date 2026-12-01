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
    tools = Path(__file__).resolve().parents[2] / 'tools'
    monkeypatch.syspath_prepend(str(tools))
    monkeypatch.setitem(sys.modules, 'resource', SimpleNamespace(
        RUSAGE_SELF=0, getrusage=lambda _: SimpleNamespace(ru_maxrss=123)))
    spec = importlib.util.spec_from_file_location('p16_measurement', tools / 'measure_p16_demo_market.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def test_measurement_persists_real_quote_volume_and_bounds_requests(tmp_path, monkeypatch):
    module = load_tool(monkeypatch)
    symbols = module.SYMBOLS
    boundary = 1440 * 3600000
    def get(path, **params):
        if path.endswith('/time'):
            return {'serverTime': boundary}
        if path.endswith('/exchangeInfo'):
            return dict(rateLimits=[dict(rateLimitType='REQUEST_WEIGHT', interval='MINUTE',
                                         intervalNum=1, limit=6000)],
                        symbols=[dict(symbol=s, status='TRADING', quoteAsset='USDT') for s in symbols])
        if path.endswith('/klines'):
            return [[at, '10', '12', '9', '11', '3', at + 3599999, '31.25']
                    for at in range(params['startTime'], params['endTime'] + 1, 3600000)]
        if path.endswith('/fundingRate'):
            return []
        return dict(markPrice='11', indexPrice='10.9')
    mock_public_http(module, monkeypatch, get)
    result = module.measure(tmp_path / 'capture', symbols)
    assert result['status'] == 'complete'
    assert result['bars'] == 43200
    assert sum(result['requests'].values()) == 152
    with sqlite3.connect(tmp_path / 'capture' / 'market.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM responses').fetchone()[0] == 152
        assert '31.25' in db.execute('SELECT payload FROM bars LIMIT 1').fetchone()[0]
    with pytest.raises(FileExistsError):
        module.measure(tmp_path / 'capture', symbols)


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
