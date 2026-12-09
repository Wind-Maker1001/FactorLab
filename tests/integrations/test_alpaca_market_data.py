from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest

from factorlab.integrations.alpaca.market_data.client import (
    Credentials, MarketDataClient, MarketDataError, Response)
from factorlab.integrations.alpaca.market_data.cache import MarketCache, Series


NOW = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)


def test_symbols_first_pagination_and_provenance():
    calls = []
    def request(url, headers, timeout):
        params = parse_qs(urlparse(url).query)
        calls.append(params)
        if len(calls) == 1:
            return Response(200, {}, {'bars': {'AAPL': [{'t': '2026-11-20T05:00:00Z', 'c': 1}]},
                                     'next_page_token': 'page2'})
        return Response(200, {}, {'bars': {'QQQ': [{'t': '2026-11-20T05:00:00Z', 'c': 2}]},
                                 'next_page_token': None})
    client = MarketDataClient(Credentials('key', 'secret'), feed='iex', request=request, now=lambda: NOW)
    rows = client.bars(['AAPL', 'QQQ'], '2026-11-20', '2026-11-23', asof='2026-11-24')
    assert [r['symbol'] for r in rows] == ['AAPL', 'QQQ']
    assert calls[1]['page_token'] == ['page2']
    assert calls[0]['feed'] == ['iex']
    assert all(r['received_at'] == NOW.isoformat() for r in rows)
    assert 'secret' not in repr(client.credentials)
    assert 'key' not in str(client.evidence)


@pytest.mark.parametrize('status', [200, 403, 'network'])
def test_request_evidence_is_bounded_on_success_and_failure(status):
    def request(*_):
        if status == 'network':
            raise TimeoutError('fixture')
        return Response(status, {}, {})
    client = MarketDataClient(Credentials('a', 'b'), feed='iex', request=request,
                              attempts=1, evidence_limit=3)
    for index in range(20):
        try:
            client.latest('quotes', [str(index)])
        except MarketDataError:
            pass
    assert len(client.evidence) == 3
    assert client.evidence_total == 20
    assert client.evidence_dropped == 17
    assert client.evidence[0]['params']['symbols'] == '17'
    client.evidence.clear()
    try:
        client.latest('quotes', ['last'])
    except MarketDataError:
        pass
    assert len(client.evidence) == 1
    assert client.evidence_total == 21


def test_complete_request_evidence_capture_preserves_all_pages():
    count = 0
    def request(*_):
        nonlocal count
        count += 1
        return Response(200, {}, {'bars': {}, 'next_page_token': str(count) if count < 300 else None})
    client = MarketDataClient(Credentials('a', 'b'), feed='iex', request=request, evidence_limit=None)
    client.bars(['AAPL'], '2026-11-20', '2026-11-23', asof='2026-11-24')
    assert len(client.evidence) == 300
    assert client.evidence_total == 300 and client.evidence_dropped == 0
    assert 'page_token' not in client.evidence[0]['params']
    assert client.evidence[-1]['params']['page_token'] == '299'


def test_permission_does_not_retry_or_switch_feed():
    calls = []
    def request(url, headers, timeout):
        calls.append(url)
        return Response(403, {}, {})
    client = MarketDataClient(Credentials('a', 'b'), feed='sip', request=request)
    with pytest.raises(MarketDataError) as error:
        client.latest('quotes', ['AAPL'])
    assert error.value.status == 403
    assert len(calls) == 1 and 'feed=sip' in calls[0]
    with pytest.raises(ValueError):
        client.get('/v2/orders', paper=True)


def test_retry_rate_limit_and_repeated_token():
    replies = iter([Response(429, {'Retry-After': '1'}, {}),
                    Response(200, {}, {'bars': {}, 'next_page_token': 'same'}),
                    Response(200, {}, {'bars': {}, 'next_page_token': 'same'})])
    sleeps = []
    client = MarketDataClient(Credentials('a', 'b'), feed='iex',
                              request=lambda *_: next(replies), sleep=sleeps.append)
    with pytest.raises(MarketDataError, match='pagination'):
        client.bars(['AAPL'], '2026-11-20', '2026-11-23', asof='2026-11-24')
    assert sleeps == [1]


def frame(day, value):
    return pd.DataFrame({'date': pd.to_datetime([day]), 'instrument_id': ['asset-a'],
                         'event_at': [day + 'T05:00:00Z'], 'raw_close': [value]})


def test_cache_interval_replacement_and_adjusted_full_refresh(tmp_path):
    cache = MarketCache(tmp_path)
    raw = Series('asset-a', 'AAPL', '1Day', 'iex', 'raw', '2026-11-24')
    first = cache.publish(raw, frame('2026-11-20', 10), start='2026-11-20', end='2026-11-23',
                          calendar_version='test', captured_at=NOW)
    second = cache.publish(raw, frame('2026-11-23', 11), start='2026-11-23', end='2026-11-23',
                           calendar_version='test', captured_at=NOW)
    assert second['predecessor'] == first['generation']
    assert cache.load(raw)[0].raw_close.tolist() == [10, 11]
    assert len(cache.provider(raw).read('2026-11-20', '2026-11-23')) == 2
    adjusted = Series('asset-a', 'AAPL', '1Day', 'iex', 'all', '2026-11-24')
    cache.publish(adjusted, frame('2026-11-20', 5), start='2026-11-20', end='2026-11-23',
                  calendar_version='test', captured_at=NOW)
    with pytest.raises(ValueError, match='full-window'):
        cache.publish(adjusted, frame('2026-11-23', 6), start='2026-11-23', end='2026-11-23',
                      calendar_version='test', captured_at=NOW)
    other = Series('asset-a', 'AAPL', '1Day', 'sip', 'raw', '2026-11-24')
    assert cache.load(other)[1] is None
    (tmp_path / second['generation'] / 'bars.parquet').write_bytes(b'broken')
    with pytest.raises(ValueError, match='integrity'):
        cache.load(raw)


@pytest.mark.parametrize('start,end', [
    ('2026-11-25', '2026-11-30'),
    ('2026-11-01', '2026-12-01'),
])
def test_raw_calendar_revision_refetches_retained_envelope(tmp_path, start, end):
    from factorlab.integrations.alpaca.market_data.inputs import Instrument, normalize_bars
    from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar

    series = Series('asset-a', 'AAPL', '1Day', 'iex', 'raw', '2026-11-30')
    instrument = Instrument('asset-a', 'AAPL', pd.Timestamp(NOW))
    captured = pd.Timestamp('2026-11-10T19:00Z')
    source = [dict(t='2026-11-10T05:00:00Z', o=10, h=11, l=9, c=10, v=100)]

    def normalized(version, close):
        calendar = AlpacaSessionCalendar(
            [dict(date='2026-11-10', open='09:30', close=close)],
            coverage_start='2026-11-01', coverage_end='2026-12-01', version=version)
        return normalize_bars(source, instrument, calendar=calendar, timeframe='1Day',
                              received_at=captured, feed='iex')

    cache = MarketCache(tmp_path)
    first = cache.publish(series, normalized('v1', '16:00'),
                          start='2026-11-02', end='2026-11-30',
                          calendar_version='v1', captured_at=captured)
    assert not cache.load(series)[0].complete.item()
    calls = []

    def fetch(a, b):
        calls.append((a, b))
        return normalized('v2', '13:00')

    actual, metadata = MarketCache(tmp_path).update(
        series, fetch, start=start, end=end, calendar_version='v2', captured_at=NOW)
    assert calls == [(min(pd.Timestamp(start), pd.Timestamp('2026-11-02')),
                      max(pd.Timestamp(end), pd.Timestamp('2026-11-30')))]
    assert actual.closed_at.item() == pd.Timestamp('2026-11-10T18:00Z')
    assert actual.complete.item()
    assert metadata['calendar_version'] == 'v2'
    assert metadata['predecessor'] == first['generation']


@pytest.mark.parametrize('start,end', [
    ('2026-11-25', '2026-11-30'),
    ('2026-11-02', '2026-11-25'),
])
def test_raw_calendar_revision_rejects_partial_publication(tmp_path, start, end):
    cache = MarketCache(tmp_path)
    series = Series('asset-a', 'AAPL', '1Day', 'iex', 'raw', '2026-11-30')
    first = cache.publish(series, frame('2026-11-10', 10),
                          start='2026-11-02', end='2026-11-30',
                          calendar_version='v1', captured_at=NOW)
    with pytest.raises(ValueError, match='calendar revision requires full-window'):
        cache.publish(series, frame('2026-11-25', 11), start=start, end=end,
                      calendar_version='v2', captured_at=NOW)
    rows, metadata = cache.load(series)
    assert metadata == first
    assert rows.raw_close.tolist() == [10]


def test_raw_unchanged_calendar_keeps_tail_refresh(tmp_path):
    cache = MarketCache(tmp_path)
    series = Series('asset-a', 'AAPL', '1Day', 'iex', 'raw', '2026-11-30')
    cache.publish(series, frame('2026-11-10', 10), start='2026-11-02', end='2026-11-30',
                  calendar_version='v1', captured_at=NOW)
    calls = []

    def fetch(a, b):
        calls.append((a, b))
        return frame('2026-11-30', 11)

    rows, _ = cache.update(series, fetch, start='2026-11-02', end='2026-11-30',
                           calendar_version='v1', captured_at=NOW)
    assert calls == [(pd.Timestamp('2026-11-25'), pd.Timestamp('2026-11-30'))]
    assert rows.raw_close.tolist() == [10, 11]


def test_cache_empty_response_replaces_interval_not_fabricates(tmp_path):
    cache = MarketCache(tmp_path)
    series = Series('asset-a', 'AAPL', '1Day', 'iex', 'raw', '2026-11-24')
    cache.publish(series, frame('2026-11-20', 10), start='2026-11-20', end='2026-11-20',
                  calendar_version='test', captured_at=NOW)
    cache.publish(series, frame('2026-11-20', 10).iloc[:0], start='2026-11-20', end='2026-11-20',
                  calendar_version='test', captured_at=NOW)
    rows, metadata = cache.load(series)
    assert rows.empty and metadata['requests']


@pytest.mark.parametrize('kind', ['bars', 'quotes', 'trades'])
def test_free_overnight_latest_preserves_event_and_receipt(kind):
    calls = []
    event = '2026-12-07T01:00:00Z'
    payload = {kind: {'SPY': {'t': event}}}
    def request(url, headers, timeout):
        calls.append(urlparse(url))
        return Response(200, {}, payload)
    client = MarketDataClient(Credentials('a', 'b'), feed='overnight', request=request, now=lambda: NOW)
    body, received = client.latest(kind, ['SPY'])
    assert body[kind]['SPY']['t'] == event
    assert received == NOW
    assert calls[0].path == '/v2/stocks/' + kind + '/latest'
    assert parse_qs(calls[0].query)['feed'] == ['overnight']


def test_free_overnight_snapshot_and_explicit_delayed_history():
    calls = []
    def request(url, headers, timeout):
        calls.append(urlparse(url))
        if calls[-1].path.endswith('/snapshots'):
            return Response(200, {}, {'SPY': {'latestQuote': {'t': '2026-12-07T01:00:00Z'}}})
        return Response(200, {}, {'bars': {'SPY': [{'t': '2026-12-07T01:00:00Z', 'c': 100}]}, 'next_page_token': None})
    credentials = Credentials('a', 'b')
    live = MarketDataClient(credentials, feed='overnight', request=request, now=lambda: NOW)
    assert live.snapshots(['SPY'])[0]['SPY']['latestQuote']['t'] == '2026-12-07T01:00:00Z'
    with pytest.raises(ValueError, match='explicit boats'):
        live.bars(['SPY'], '2026-12-07T01:00:00Z', '2026-12-07T01:03:00Z', timeframe='1Min', asof='2026-12-07')
    history = MarketDataClient(credentials, feed='boats', request=request, now=lambda: NOW)
    rows = history.bars(['SPY'], '2026-12-07T01:00:00Z', '2026-12-07T01:03:00Z', timeframe='1Min', asof='2026-12-07')
    assert rows[0]['source'] == 'ALPACA:boats'
    assert rows[0]['t'] == '2026-12-07T01:00:00Z'
    assert parse_qs(calls[-1].query)['end'] == ['2026-12-07T01:03:00Z']
    assert parse_qs(calls[-1].query)['feed'] == ['boats']
