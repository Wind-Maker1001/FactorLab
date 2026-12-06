"""Explicit host phase demand and midnight normalization."""
import threading
from types import SimpleNamespace

import pandas as pd

from factorlab.integrations.alpaca.cloud_runtime import MarketWorker
from factorlab.integrations.alpaca.http import AlpacaConfig
from factorlab.integrations.alpaca.strategy_instances import StrategyInstances
from factorlab.integrations.alpaca.market_data.inputs import Instrument, normalize_bars, execution_quote
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar


def instance(name, feed, *, extended=True):
    return SimpleNamespace(binding={'instance_id': name}, runtime=object(), state={},
        spec=SimpleNamespace(symbols=(name,), execution={'extended_hours': extended},
        schedule={'phase_policy': {'decision_phases': ['OVERNIGHT', 'REGULAR']}},
        data={'phase_feeds': {'OVERNIGHT': feed, 'REGULAR': feed},
              'phase_history_feeds': {'OVERNIGHT': 'boats', 'REGULAR': feed}}))


def test_demand_keeps_legacy_and_isolates_conflicting_extended_feed():
    host = StrategyInstances.__new__(StrategyInstances)
    host.native = {}
    legacy, extended = instance('SPY', 'iex', extended=False), instance('QQQ', 'boats')
    host.instances = {'SPY': legacy, 'QQQ': extended}
    calendar = SimpleNamespace(phase_at=lambda at: SimpleNamespace(phase='REGULAR'))
    assert host.market_demand(calendar, None, default_feed='iex') == (('SPY',), 'iex', 'iex')
    assert host._feed_conflicts == {'QQQ'}
    calendar.phase_at = lambda at: SimpleNamespace(phase='OVERNIGHT')
    assert host.market_demand(calendar, None, default_feed='iex') == (('QQQ',), 'boats', 'boats')
    host.instances = {'SPY': legacy}
    assert host.market_demand(calendar, None, default_feed='iex')[0] == ()


def test_worker_demand_reuses_owner_and_explicit_history(tmp_path):
    worker = MarketWorker(AlpacaConfig('fake', 'fake'), tmp_path, ['SPY'], threading.Event())
    thread = worker.thread
    worker.replace_demand(['QQQ'], feed='overnight', history_feed='boats')
    assert worker.thread is thread
    assert (worker.symbols, worker.feed, worker.history_feed) == (('QQQ',), 'overnight', 'boats')
    worker.replace_demand([], feed='iex')
    assert worker.symbols == ()


def test_night_minutes_keep_trade_date_phase_and_indicative_quotes_reject():
    calendar = AlpacaSessionCalendar([{'date': '2026-12-07', 'open': '09:30', 'close': '16:00'}],
        coverage_start='2026-12-06', coverage_end='2026-12-08')
    instrument = Instrument('asset', 'SPY', pd.Timestamp('2026-12-06T00:00Z'))
    rows = [dict(t='2026-12-07T01:01Z', o=100, h=101, l=99, c=100, v=5)]
    frame = normalize_bars(rows, instrument, calendar=calendar, timeframe='1Min',
        received_at='2026-12-07T01:20Z', feed='boats', allowed_phases=['OVERNIGHT'])
    assert frame.iloc[0].session == pd.Timestamp('2026-12-07')
    assert frame.iloc[0].phase == 'OVERNIGHT'
    quote = execution_quote(dict(t='2026-12-07T01:01:01Z', bp=100, ap=101), instrument,
        calendar=calendar, received_at='2026-12-07T01:01:02Z', now='2026-12-07T01:01:03Z',
        feed='overnight', required_feed='overnight', allowed_phases=['OVERNIGHT'],
        decision_window=('2026-12-07T01:00Z', '2026-12-07T02:00Z'))
    assert quote.validity_reasons == ('indicative_quote',)
