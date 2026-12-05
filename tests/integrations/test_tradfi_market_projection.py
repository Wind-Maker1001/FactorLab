from datetime import datetime, timedelta, timezone
import json
from threading import Condition, Event
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance.market import discover, identity
from factorlab.integrations.binance_futures_trading.demo_market_collection import (
    BookReceipt, DemoSymbolCollections,
)
from factorlab.integrations.binance_futures_trading.demo_market_feed import FeedPaused
from factorlab.integrations.binance_futures_trading.tradfi_cloud import projected_market


NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)


def instrument(symbol='TSLAUSDT', status='TRADING', asset='EQUITY'):
    return dict(symbol=symbol, contractType='TRADIFI_PERPETUAL', status=status,
                underlyingType=asset, quoteAsset='USDT', marginAsset='USDT',
                onboardDate=1, filters=[dict(filterType='PRICE_FILTER', tickSize='0.01')])


def test_discovery_preserves_non_equity_and_suspended_contracts_when_requested():
    rows = [instrument(), instrument('XAUUSDT', asset='COMMODITY'),
            instrument('BMNRUSDT', status='PENDING_TRADING')]
    assert [r['symbol'] for r in discover(dict(symbols=rows))] == ['TSLAUSDT']
    assert discover(dict(symbols=rows), trading_only=False, asset_class=None) == rows
    assert identity(rows[1])['asset_class'] == 'COMMODITY'


def collection(monkeypatch):
    import factorlab.integrations.binance_futures_trading.demo_market_collection as module
    monkeypatch.setattr(module, 'monotonic', lambda: 10)
    value = DemoSymbolCollections.__new__(DemoSymbolCollections)
    value.observation_symbols = set()
    value.instrument_rows = {}
    value.metadata_observed_at = None
    value.metadata_due = 0
    value.book_demand_at = {}
    value.retiring = []
    value.shared_books = set()
    value.collections = {}
    value.telemetry = {}
    return value


def test_metadata_refresh_replaces_rules_and_removes_missing_symbols(monkeypatch):
    value = collection(monkeypatch)
    resumed = instrument()
    resumed['filters'][0]['tickSize'] = '0.05'
    rows = iter([{'TSLAUSDT': instrument()},
                 {'TSLAUSDT': instrument(status='TRADING_HALT')}, {}, {'TSLAUSDT': resumed}])
    acquisitions, demands = [], []
    def acquire(key, read, symbols):
        acquisitions.append(symbols)
        return next(rows), NOW.isoformat(), 10
    value._collect = acquire
    value.require = lambda symbols: demands.append(set(symbols))
    value.observe(['TSLAUSDT', 'TSLAUSDT'])
    assert demands[-1] == {'TSLAUSDT'}
    assert len(acquisitions) == 1
    value.observe(['TSLAUSDT'])
    assert len(acquisitions) == 1
    value.metadata_due = 0
    value.observe(['TSLAUSDT'])
    assert demands[-1] == set()
    assert value.projection()['unavailable'] == {'TSLAUSDT': 'TRADING_HALT'}
    value.metadata_due = 0
    value.observe(['TSLAUSDT'])
    assert value.projection()['unavailable'] == {'TSLAUSDT': 'SYMBOL_UNAVAILABLE'}
    value.metadata_due = 0
    value.observe(['TSLAUSDT'])
    assert demands[-1] == {'TSLAUSDT'}
    assert value.projection()['instruments']['TSLAUSDT']['filters'][0]['tickSize'] == '0.05'


def test_new_symbol_refreshes_metadata_before_existing_deadline(monkeypatch):
    value = collection(monkeypatch)
    acquisitions = []
    def acquire(key, read, symbols):
        acquisitions.append(symbols)
        return {symbol: instrument(symbol) for symbol in symbols}, NOW.isoformat(), 10
    value._collect = acquire
    value.require = lambda _: None
    value.observe(['TSLAUSDT'])
    value.observe(['TSLAUSDT', 'XAUUSDT'])
    assert acquisitions == [('TSLAUSDT',), ('TSLAUSDT', 'XAUUSDT')]
    assert set(value.instrument_rows) == {'TSLAUSDT', 'XAUUSDT'}


def test_metadata_refresh_starts_before_expiry_without_extending_old_evidence(monkeypatch):
    import factorlab.integrations.binance_futures_trading.demo_market_collection as module

    value = collection(monkeypatch)
    clock = [10.]
    monkeypatch.setattr(module, 'monotonic', lambda: clock[0])
    value.require = lambda _: None
    calls = []
    results = iter([({'TSLAUSDT': instrument()}, NOW.isoformat(), 10.), None, None,
                    ({'TSLAUSDT': instrument(status='TRADING_HALT')},
                     (NOW + timedelta(seconds=301)).isoformat(), 311.)])

    def acquire(*args):
        calls.append(clock[0])
        return next(results)

    value._collect = acquire
    value.observe(['TSLAUSDT'])
    clock[0] = 249.
    value.observe(['TSLAUSDT'])
    assert calls == [10.]
    clock[0] = 250.
    value.observe(['TSLAUSDT'])
    assert calls == [10., 250.]
    assert value.metadata_due == 310.
    assert 'TSLAUSDT' in value.projection()['instruments']
    clock[0] = 310.
    value.observe(['TSLAUSDT'])
    assert value.metadata_due == 310.
    assert value.projection()['unavailable'] == {'TSLAUSDT': 'STALE_METADATA'}
    clock[0] = 311.
    value.observe(['TSLAUSDT'])
    assert value.metadata_due == 611.
    assert value.projection()['unavailable'] == {'TSLAUSDT': 'TRADING_HALT'}


def test_delayed_metadata_result_keeps_acquisition_deadline(monkeypatch):
    value = collection(monkeypatch)
    value._collect = lambda *args: ({'TSLAUSDT': instrument()}, NOW.isoformat(), -300)
    value.require = lambda _: None
    value.observe(['TSLAUSDT'])
    assert value.metadata_due == 0
    assert value.projection()['unavailable'] == {'TSLAUSDT': 'STALE_METADATA'}


def test_projection_does_not_acknowledge_owner_continuity_failure(monkeypatch):
    value = collection(monkeypatch)
    value.observation_symbols = {'TSLAUSDT'}
    value.instrument_rows = {'TSLAUSDT': instrument()}
    value.metadata_observed_at = NOW.isoformat()
    value.metadata_due = 60
    failure = FeedPaused('R13_QUOTE_GAP')
    book = SimpleNamespace(_condition=Condition(), _failure=failure,
        _receipt=BookReceipt(dict(symbol='TSLAUSDT', time=int(NOW.timestamp() * 1000)), 10, 1),
        _stop=Event())
    value.collections['TSLAUSDT'] = book
    result = value.projection()
    assert result['quotes'] == {}
    assert book._failure is failure
    book._failure = None
    assert value.projection()['quotes']['TSLAUSDT']['time'] == int(NOW.timestamp() * 1000)


def test_observation_only_books_drain_telemetry_without_acknowledging_failure(monkeypatch):
    from factorlab.integrations.binance_futures_trading.demo_market_collection import CollectionRequests
    from factorlab.integrations.binance_futures_trading.observability import RequestCounts

    value = collection(monkeypatch)
    value.observation_symbols = {'TSLAUSDT'}
    value.instrument_rows = {'TSLAUSDT': instrument()}
    value.metadata_due = 310
    value.require = lambda _: None
    owner = RequestCounts()
    telemetry = CollectionRequests(owner)
    value.telemetry['TSLAUSDT'] = telemetry
    failure = FeedPaused('R13_QUOTE_GAP')
    value.collections['TSLAUSDT'] = SimpleNamespace(_failure=failure)
    for sequence in range(1501):
        telemetry.before_request('feed', 'GET', '/fapi/v1/ticker/bookTicker')
        telemetry.record('feed', 'GET', '/fapi/v1/ticker/bookTicker', .1, None, {})
        telemetry.acquired(BookReceipt(dict(symbol='TSLAUSDT', time=sequence), 10, sequence), None)
        value.observe(['TSLAUSDT'])
    assert owner['GET'] == 1501
    assert owner.snapshot()['endpoints'][0]['count'] == 1501
    assert not telemetry.pending and not telemetry.books
    assert value.collections['TSLAUSDT']._failure is failure


def health_payload():
    return dict(heartbeat_at=NOW.timestamp(), status='RUNNING', market_data=dict(
        source='BINANCE_USDM_DEMO_REST', metadata_observed_at=NOW.isoformat(),
        instruments={'TSLAUSDT': instrument()}, unavailable={},
        quotes={'TSLAUSDT': dict(symbol='TSLAUSDT', bidPrice='400', askPrice='401',
                                time=int(NOW.timestamp() * 1000))}))


@pytest.mark.parametrize('failure', ['heartbeat', 'metadata', 'quote', 'future', 'halt', 'missing', 'stopped'])
def test_projected_market_rejects_unavailable_inputs(tmp_path, failure):
    payload = health_payload()
    market = payload['market_data']
    if failure == 'heartbeat':
        payload['heartbeat_at'] -= 91
    elif failure == 'metadata':
        market['metadata_observed_at'] = (NOW - timedelta(seconds=301)).isoformat()
    elif failure == 'quote':
        market['quotes']['TSLAUSDT']['time'] -= 6000
    elif failure == 'future':
        market['quotes']['TSLAUSDT']['time'] += 1000
    elif failure == 'halt':
        market['instruments']['TSLAUSDT']['status'] = 'TRADING_HALT'
    elif failure == 'missing':
        market['instruments'].clear()
    else:
        payload['status'] = 'STOPPED'
    path = tmp_path / 'health.json'
    path.write_text(json.dumps(payload))
    with pytest.raises(FeedPaused):
        projected_market(path, ['TSLAUSDT'], NOW)


def test_projected_market_copies_shared_book_for_independent_consumers(tmp_path):
    path = tmp_path / 'health.json'
    path.write_text(json.dumps(health_payload()))
    first = projected_market(path, ['TSLAUSDT', 'TSLAUSDT'], NOW)
    first['TSLAUSDT']['bidPrice'] = '1'
    second = projected_market(path, ['TSLAUSDT'], NOW)
    assert second['TSLAUSDT']['bidPrice'] == '400'


def test_shared_reader_demand_is_deduplicated_and_expired_without_join(monkeypatch):
    from factorlab.integrations.binance_futures_trading.observability import RequestCounts
    import factorlab.integrations.binance_futures_trading.demo_market_collection as module
    starts, stops = [], []
    elapsed = [10]
    monkeypatch.setattr(module, 'monotonic', lambda: elapsed[0])
    class Book:
        def __init__(self, reader, **kwargs):
            self.symbol = kwargs['symbol']
            self._thread = SimpleNamespace(is_alive=lambda: False)
        def start(self):
            starts.append(self.symbol)
        def request_stop(self):
            stops.append(self.symbol)
        def close(self):
            pass
    class Reader:
        timeout = 1
        monotonic = staticmethod(lambda: elapsed[0])
        demo_time = staticmethod(lambda **_: None)
        def __init__(self, telemetry):
            pass
        def share_demo_clock(self, owner):
            pass
    monkeypatch.setattr(module, 'DemoBookCollection', Book)
    value = DemoSymbolCollections(object(), RequestCounts(), Reader, poll_seconds=2)
    try:
        value.require({'TSLAUSDT'})
        value.require({'TSLAUSDT'})
        value.require({'TSLAUSDT', 'XAUUSDT'})
        assert starts == ['TSLAUSDT', 'XAUUSDT']
        elapsed[0] = 71
        value.observe([])
        assert stops == ['TSLAUSDT', 'XAUUSDT']
        assert value.collections == {}
        assert value.retiring == []
        value.require({'TSLAUSDT'})
        assert starts == ['TSLAUSDT', 'XAUUSDT', 'TSLAUSDT']
    finally:
        value.close()


def test_borrowed_primary_book_is_not_retired_or_closed(monkeypatch):
    from unittest.mock import Mock
    from factorlab.integrations.binance_futures_trading.observability import RequestCounts
    value = DemoSymbolCollections(object(), RequestCounts(), Mock(), poll_seconds=2)
    book = SimpleNamespace(symbol='TSLAUSDT', request_stop=Mock(), close=Mock())
    telemetry = Mock()
    try:
        value.share_book(book, telemetry)
        value.share_book(book, telemetry)
        value.require({'TSLAUSDT'})
        value.book_demand_at['TSLAUSDT'] = -100
        value.observe([])
        assert value.collections['TSLAUSDT'] is book
        assert value.retiring == []
    finally:
        value.close()
    book.request_stop.assert_not_called()
    book.close.assert_not_called()


def test_bar_only_demand_does_not_start_book_collection(monkeypatch):
    value = collection(monkeypatch)
    value._collect = lambda *args: ({'TSLAUSDT': instrument()}, NOW.isoformat(), 10)
    demands = []
    value.require = lambda symbols: demands.append(set(symbols))
    value.observe(['TSLAUSDT'], book_symbols=[])
    assert demands == [set()]
    assert value.projection()['instruments']['TSLAUSDT']['underlyingType'] == 'EQUITY'


def test_instance_host_merges_shared_symbol_history_by_interval():
    import sqlite3
    from unittest.mock import Mock
    from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE demo_instance_bars ('
               'symbol TEXT, interval_seconds INTEGER, closed_at TEXT, payload TEXT)')
    def runtime(seconds, history, references=None):
        return SimpleNamespace(strategy=SimpleNamespace(binding={}, spec=SimpleNamespace(
            symbols=['TSLAUSDT'], schedule=dict(kind='interval', interval_seconds=seconds),
            data=dict(data_types=['closed_bar'], history_limit=history,
                      references=references or {})))), None
    sources = SimpleNamespace(bars=Mock(return_value=None))
    host = DemoInstanceHost.__new__(DemoInstanceHost)
    host.owner = SimpleNamespace(market_sources=sources,
        execution=SimpleNamespace(store=SimpleNamespace(db=db, transaction=lambda: db)), instances={
            'minute': runtime(60, 2), 'minute-long': runtime(60, 8),
            'hour': runtime(3600, 3), 'day': runtime(86400, 4),
            'reference': runtime(3600, 2, {'TSLAUSDT': {'closed_bar': {'history_limit': 6}}})})
    host.session = SimpleNamespace(_now=lambda: NOW)
    try:
        host.collect_bars()
        calls = {(call.args[0], call.args[1]): call.kwargs for call in sources.bars.call_args_list}
        assert sources.bars.call_count == 3
        assert calls == {
            ('TSLAUSDT', '1m'): dict(after=None, history_limit=8),
            ('TSLAUSDT', '1h'): dict(after=None, history_limit=6),
            ('TSLAUSDT', '1d'): dict(after=None, history_limit=4)}
    finally:
        db.close()


def test_health_projection_observer_never_performs_public_get(tmp_path, monkeypatch):
    import factorlab.integrations.binance_futures_trading.tradfi_cloud as module
    now = datetime.now(timezone.utc)
    payload = health_payload()
    payload['heartbeat_at'] = now.timestamp()
    payload['market_data']['metadata_observed_at'] = now.isoformat()
    payload['market_data']['quotes']['TSLAUSDT']['time'] = int(now.timestamp() * 1000)
    owner = tmp_path / 'owner.json'
    owner.write_text(json.dumps(payload))
    stop = Event()
    monkeypatch.setattr(module.signal, 'signal', lambda *_: None)
    monkeypatch.setattr(module.threading, 'Event', lambda: stop)
    monkeypatch.setattr(stop, 'wait', lambda _: stop.set())
    monkeypatch.setattr(module, 'public_get', lambda *_: pytest.fail('projection mode issued public GET'))
    module.run(SimpleNamespace(state_root=tmp_path, task_db=None, task_config=None,
        symbols=['TSLAUSDT'], execute_health=owner, market_source='execute-health',
        acceptance_task_id=None, poll_seconds=1))
    result = json.loads((tmp_path / 'tradfi-health.json').read_text())
    assert result['quotes']['TSLAUSDT']['fresh']
    assert result['schedule'] is None
    import sqlite3
    with sqlite3.connect(tmp_path / 'observations.sqlite3') as db:
        stored = json.loads(db.execute('SELECT payload FROM samples').fetchone()[0])
    assert 'bidPrice' not in stored['quotes']['TSLAUSDT']
