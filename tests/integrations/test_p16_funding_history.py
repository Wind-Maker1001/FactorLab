from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost

import pytest

from factorlab.integrations.binance_futures_trading.demo_market_collection import DemoSymbolCollections
from factorlab.integrations.binance_futures_trading.demo_market_feed import FeedPaused


@pytest.mark.parametrize('minute', [0, 37])
def test_reference_funding_warmup_requests_full_time_window_not_live_history_limit(minute):
    now = datetime(2026, 12, 1, 0, minute, tzinfo=timezone.utc)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_strategy_observations(symbol,kind,payload)')
        sources = SimpleNamespace(funding=Mock(return_value=[]))
        spec = SimpleNamespace(symbols=['ETHUSDT'], schedule={'interval_seconds': 3600},
            data={'data_types': ['closed_bar'], 'warmup_bars': 1440,
                  'references': {'BTCUSDT': {'funding_settlement': {'history_limit': 1}}}})
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(market_sources=sources,
            instances={'one': (SimpleNamespace(strategy=SimpleNamespace(spec=spec)), None)},
            execution=SimpleNamespace(store=SimpleNamespace(db=db)))
        host.session = SimpleNamespace(_now=lambda: now)
        host.context = SimpleNamespace(history=lambda *args, **kwargs: [])
        host.warmup = SimpleNamespace(funding_ready=set())
        host.collect_funding()
        sources.funding.assert_called_once_with('BTCUSDT',
            after=int(now.replace(minute=0).timestamp() * 1000) - 1440 * 3600000,
            kinds={'funding_settlement'}, limit=1000)
        assert host.warmup.funding_ready == {'BTCUSDT'}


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
    assert len(reader.calls) == 2
    assert reader.calls[1]['startTime'] == 1000 * 3600000 + 1
    assert reader.calls[0]['endTime'] == reader.calls[1]['endTime'] == reader.end
    assert len({value['event_id'] for value in values}) == 1440
    assert values[0]['received_at'] <= values[-1]['received_at']
    assert all(value['payload']['income_type'] is None for value in values)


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
