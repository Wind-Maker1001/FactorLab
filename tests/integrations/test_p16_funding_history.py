from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost

import pytest

from factorlab.integrations.binance_futures_trading.demo_market_collection import DemoSymbolCollections, FundingAcquisition
from factorlab.integrations.binance_futures_trading.demo_market_feed import FeedPaused


@pytest.mark.parametrize('minute', [0, 37])
def test_reference_funding_warmup_requests_full_time_window_not_live_history_limit(minute):
    now = datetime(2026, 12, 1, 0, minute, tzinfo=timezone.utc)
    with sqlite3.connect(':memory:') as db:
        from factorlab.integrations.binance_futures_trading.demo_strategy_context import DemoStrategyContext
        from datetime import timedelta
        from decimal import Decimal
        from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
        context = DemoStrategyContext(SimpleNamespace(db=db, transaction=lambda: db))
        context.observe('BTCUSDT', 'funding_settlement', event_id='predecessor', observed_at=now,
            effective_at=now - timedelta(hours=5000), source=SOURCE,
            payload={'funding_rate': Decimal('.001')})
        db.execute('CREATE TABLE demo_history_warmup(instance_id,package_id,cursor_at,end_at)')
        def acquired(symbol, *, after, before=None, kinds=frozenset(), limit=1000):
            return FundingAcquisition(after, before, frozenset(kinds), [], round(now.timestamp() * 1000))
        sources = SimpleNamespace(funding=Mock(side_effect=acquired))
        spec = SimpleNamespace(symbols=['ETHUSDT'], schedule={'interval_seconds': 3600},
            data={'data_types': ['closed_bar'], 'warmup_bars': 1440,
                  'references': {'BTCUSDT': {'funding_settlement': {'history_limit': 1}}}})
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(market_sources=sources,
            instances={'one': (SimpleNamespace(package_id='package', strategy=SimpleNamespace(spec=spec)), None)},
            execution=SimpleNamespace(store=SimpleNamespace(db=db)))
        host.session = SimpleNamespace(_now=lambda: now)
        host.context = context
        host.warmup = SimpleNamespace(funding_ready=set(), funding_starts={}, funding_ends={}, funding_coverage_kinds={})
        host.collect_funding()
        sources.funding.assert_called_once_with('BTCUSDT',
            after=int(now.replace(minute=0).timestamp() * 1000) - 1440 * 3600000,
            kinds={'funding_settlement'}, limit=1000)
        assert host.warmup.funding_ready == {'BTCUSDT'}
        initial_start = host.warmup.funding_starts['BTCUSDT']
        spec.data['warmup_bars'] = 2880
        sources.funding.reset_mock()
        sources.funding.side_effect = None
        sources.funding.return_value = None
        host.collect_funding()
        expanded_start = initial_start - 1440 * 3600000
        sources.funding.assert_called_once_with('BTCUSDT', after=expanded_start,
            kinds={'funding_settlement'}, limit=1000)
        assert 'BTCUSDT' not in host.warmup.funding_ready
        assert host.warmup.funding_starts['BTCUSDT'] == initial_start
        sources.funding.return_value = FundingAcquisition(initial_start, None,
            frozenset({'funding_settlement'}), [], round(now.timestamp() * 1000))
        host.collect_funding()
        assert host.warmup.funding_starts['BTCUSDT'] == initial_start
        assert 'BTCUSDT' not in host.warmup.funding_ready
        sources.funding.side_effect = acquired
        host.collect_funding()
        assert host.warmup.funding_ready == {'BTCUSDT'}
        assert host.warmup.funding_starts['BTCUSDT'] == expanded_start
        from datetime import timedelta
        pending_cursor = now.replace(minute=0) - timedelta(hours=4000)
        db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?)',
                   ('one', 'package', pending_cursor.isoformat(), now.isoformat()))
        sources.funding.reset_mock()
        host.collect_funding()
        sources.funding.assert_called_once_with('BTCUSDT',
            after=round(pending_cursor.timestamp() * 1000), kinds={'funding_settlement'}, limit=1000)
        assert host.warmup.funding_starts['BTCUSDT'] == round(pending_cursor.timestamp() * 1000)
        host.warmup.funding_coverage_kinds['BTCUSDT'] = frozenset({'funding_forecast'})
        sources.funding.reset_mock()
        sources.funding.side_effect = None
        sources.funding.return_value = FundingAcquisition(initial_start, None,
            frozenset({'funding_forecast'}), [], round(now.timestamp() * 1000))
        host.collect_funding()
        sources.funding.assert_called_once_with('BTCUSDT',
            after=round(pending_cursor.timestamp() * 1000), kinds={'funding_settlement'}, limit=1000)
        assert 'BTCUSDT' not in host.warmup.funding_ready
        sources.funding.side_effect = acquired
        host.collect_funding()
        assert host.warmup.funding_ready == {'BTCUSDT'}
        assert host.warmup.funding_coverage_kinds['BTCUSDT'] == frozenset({'funding_settlement'})
        from datetime import timedelta
        next_boundary = now.replace(minute=0) + timedelta(hours=1)
        host.session._now = lambda: next_boundary
        sources.funding.side_effect = None
        sources.funding.return_value = FundingAcquisition(initial_start, None,
            frozenset({'funding_settlement'}), [], round(next_boundary.timestamp() * 1000) - 1)
        host.collect_funding()
        assert 'BTCUSDT' not in host.warmup.funding_ready
        sources.funding.return_value = FundingAcquisition(
            round(now.timestamp() * 1000), None, frozenset({'funding_settlement'}), [],
            round(next_boundary.timestamp() * 1000))
        host.collect_funding()
        assert host.warmup.funding_ready == {'BTCUSDT'}


def test_reference_bootstrap_acquires_predecessor_before_warmup_cursor():
    from datetime import timedelta
    from factorlab.integrations.binance_futures_trading.demo_strategy_context import DemoStrategyContext
    from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    start = now - timedelta(hours=2)
    start_ms = round(start.timestamp() * 1000)
    with sqlite3.connect(':memory:') as db:
        context = DemoStrategyContext(SimpleNamespace(db=db, transaction=lambda: db))
        db.execute('CREATE TABLE demo_history_warmup(instance_id,package_id,cursor_at,end_at)')
        declaration = SimpleNamespace(symbols=['A'], schedule={'interval_seconds': 3600},
            data={'data_types': ['closed_bar'], 'warmup_bars': 2,
                  'references': {'B': {'funding_settlement': {'history_limit': 1}}}})
        sources = SimpleNamespace(funding=Mock(return_value=FundingAcquisition(
            start_ms, None, frozenset({'funding_settlement'}), [], round(now.timestamp() * 1000))))
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(market_sources=sources,
            instances={'one': (SimpleNamespace(package_id='p', strategy=SimpleNamespace(spec=declaration)), None)},
            execution=SimpleNamespace(store=SimpleNamespace(db=db)))
        host.session = SimpleNamespace(_now=lambda: now)
        host.context = context
        host.warmup = SimpleNamespace(funding_ready=set(), funding_starts={}, funding_ends={}, funding_coverage_kinds={})
        host.collect_funding()
        assert host.warmup.funding_ready == set()
        sources.funding.reset_mock()
        predecessor = dict(kind='funding_settlement', event_id='earlier', observed_at=now,
            effective_at=start-timedelta(hours=3), source=SOURCE, payload={'funding_rate': '.001'})
        sources.funding.return_value = FundingAcquisition(None, start_ms,
            frozenset({'funding_settlement'}), [predecessor], start_ms)
        host.collect_funding()
        sources.funding.assert_called_once_with('B', after=None, before=start_ms,
            kinds={'funding_settlement'}, limit=1)
        assert host.warmup.funding_ready == {'B'}
        assert context.history('B', 'funding_settlement', at=now, history_limit=1,
            effective_through=start)[0][1]['effective_at'] == start-timedelta(hours=3)


class FundingReader:
    def __init__(self):
        self.calls = []
        self.end = 1440 * 3600000

    def demo_time(self, **kwargs):
        return SimpleNamespace(lower_ms=self.end, upper_ms=self.end)

    def request(self, method, path, params, **kwargs):
        self.calls.append(dict(params))
        return [dict(symbol='BTCUSDT', fundingTime=hour * 3600000,
                     fundingRate='.0001', markPrice='100')
                for hour in range(1, 1441)
                if params['startTime'] <= hour * 3600000 <= params['endTime']][:params['limit']]


def test_hourly_funding_warmup_pages_entire_bounded_window():
    reader = FundingReader()
    values = DemoSymbolCollections._read_funding(reader, 'BTCUSDT', 0,
        {'funding_settlement'}, 1000)
    assert len(values) == 1440
    assert len(reader.calls) == 8
    assert all(call['limit'] == 200 for call in reader.calls)
    assert reader.calls[1]['startTime'] == 200 * 3600000 + 1
    assert all(call['endTime'] == reader.end for call in reader.calls)
    assert len({value['event_id'] for value in values}) == 1440
    assert values[0]['received_at'] <= values[-1]['received_at']
    assert all(value['payload']['income_type'] is None for value in values)


def test_completed_funding_job_retains_original_request_identity():
    from concurrent.futures import Future
    reader = FundingReader()
    kinds = frozenset({'funding_settlement'})
    original = DemoSymbolCollections._funding_acquisition(reader, 'BTCUSDT',
        1000 * 3600000, None, kinds, 1000)
    job = Future()
    job.set_result(original)
    sources = DemoSymbolCollections.__new__(DemoSymbolCollections)
    key = ('BTCUSDT', 'funding')
    sources.bar_jobs = {key: job}
    sources.bar_requests = {key: ('BTCUSDT', 1000 * 3600000, None, kinds, 1000)}
    sources.bar_readers = {key: (reader, SimpleNamespace(drain=lambda: None), None)}
    sources.funding_due = {}
    result = sources.funding('BTCUSDT', after=1000 * 3600000, kinds=kinds)
    assert result.after == 1000 * 3600000
    assert result.before is None
    assert result.kinds == kinds
    assert len(list(result)) == 441
    assert len(reader.calls) == 3
    assert all(call['limit'] == 200 for call in reader.calls)
    assert reader.calls[0]['startTime'] == 1000 * 3600000


def test_predecessor_funding_query_uses_end_bound_without_forward_start():
    reader = FundingReader()
    before = 10 * 3600000
    reader.request = Mock(return_value=[dict(symbol='BTCUSDT', fundingTime=9 * 3600000,
        fundingRate='.0001', markPrice='100')])
    result = DemoSymbolCollections._funding_acquisition(reader, 'BTCUSDT', None,
        before, frozenset({'funding_settlement'}), 1)
    reader.request.assert_called_once_with('GET', '/fapi/v1/fundingRate',
        dict(symbol='BTCUSDT', limit=1, endTime=before), signed=False)
    assert result.after is None
    assert result.before == before
    assert result.observations[0]['effective_at'].timestamp() * 1000 == 9 * 3600000


def test_funding_history_rejects_nonadvancing_page():
    reader = FundingReader()
    read = reader.request
    def repeated(*args, **kwargs):
        page = read(*args, **kwargs)
        if len(reader.calls) == 2:
            page[0]['fundingTime'] = 1
        return page
    reader.request = repeated
    with pytest.raises(FeedPaused, match='INVALID_FUNDING_SETTLEMENT'):
        DemoSymbolCollections._read_funding(reader, 'BTCUSDT', 0, {'funding_settlement'}, 1000)
