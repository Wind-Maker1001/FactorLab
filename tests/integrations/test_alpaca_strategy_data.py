from types import SimpleNamespace
from decimal import Decimal

import pandas as pd
import pytest

from factorlab.integrations.alpaca.corporate_actions import PreparationIncomplete
from factorlab.integrations.alpaca.market_data.inputs import Instrument, normalize_bars
from factorlab.integrations.alpaca.scheduling import schedule_window
from factorlab.integrations.alpaca.strategy_data import StrategyData
from test_alpaca_scheduling import at, calendar


def setup(data_types):
    now = at(24, 9, 31)
    instrument = Instrument('official-spy', 'SPY', now)
    assets = SimpleNamespace(instruments=lambda symbols: (instrument,))
    spec = SimpleNamespace(symbols=['SPY'], data=dict(data_types=data_types, history_limit=1))
    binding = dict(market='ALPACA_US_EQUITY', account_id='paper', instance_id='alpha',
                   allocation_id='sleeve', strategy_id='example')
    cal = calendar()
    window = schedule_window(cal, dict(kind='calendar', calendar_id='alpaca',
        timezone='America/New_York', event='session_open'), now)
    return StrategyData(assets, clock=lambda: now), instrument, spec, binding, cal, window, now


def test_quote_only_event_does_not_acquire_bars_and_uses_execution_time():
    data, instrument, spec, binding, cal, window, now = setup(['quote'])
    calls = []
    quote = SimpleNamespace(valid=True, received_at=pd.Timestamp(now), event_at=pd.Timestamp(now),
                            source='ALPACA:iex', feed='iex', bid=10, ask=11)
    def refresh(instruments, **kwargs):
        calls.append(kwargs)
        return {instrument.instrument_id: quote}
    service = SimpleNamespace(calendar=cal, refresh_quotes=refresh)
    event = data.event(service, spec, binding, {'cash': 100}, window)
    assert calls[0]['decision_at'] == now
    assert calls[0]['decision_window'] == (at(24, 9, 30), at(24, 16, 0))
    assert event['data_type'] == 'quote'
    assert set(event['symbols']['SPY']['observations']) == {'quote'}
    assert event['symbols']['SPY']['history'] == {'quote': []}
    assert event['symbols']['SPY']['observations']['quote']['payload']['feed'] == 'iex'


@pytest.mark.parametrize('last_day', [20, 23])
def test_daily_history_requires_exact_prior_official_session(last_day):
    data, instrument, spec, binding, cal, window, now = setup(['closed_bar'])
    frame = normalize_bars([dict(t=at(last_day, 0, 0).isoformat(), o=10, h=11, l=9, c=10, v=5)],
        instrument, calendar=cal, timeframe='1Day', received_at=now, feed='iex')
    service = SimpleNamespace(calendar=cal, history=lambda *args, **kwargs: frame)
    if last_day == 20:
        with pytest.raises(PreparationIncomplete, match='INCOMPLETE_HISTORY:SPY'):
            data.event(service, spec, binding, {'cash': 100}, window)
    else:
        event = data.event(service, spec, binding, {'cash': 100}, window)
        history = event['symbols']['SPY']['history']['closed_bar']
        assert len(history) == 1
        assert history[0]['effective_at'] == at(23, 16, 0)
        assert history[0]['payload']['instrument_id'] == 'official-spy'


@pytest.mark.parametrize('adjusted_state', ['complete', 'incomplete', 'future'])
def test_read_only_adjusted_reference_uses_production_history_chain(tmp_path, adjusted_state):
    from factorlab.integrations.alpaca.market_data.cache import MarketCache
    from factorlab.integrations.alpaca.market_data.service import MarketDataService

    data, instrument, spec, binding, cal, window, now = setup(['closed_bar'])
    reference = Instrument('official-reference', 'REF', now)
    resolved = []
    data.assets.reference_instrument = lambda symbol: resolved.append(symbol) or reference
    request = dict(source='ALPACA:sip', price_basis='yahoo_ratio',
                   interval_seconds=86400, history_limit=1)
    spec.data['references'] = {'REF': {'closed_bar': request}}
    calls = []

    def bars(symbols, start, end, **kwargs):
        calls.append((symbols, kwargs))
        adjusted = kwargs['adjustment'] == 'all'
        return [dict(symbol=symbols[0], t=at(23, 0, 0).isoformat(),
                     o=5 if adjusted else 10, h=6 if adjusted else 12,
                     l=4 if adjusted else 8, c=5 if adjusted else 10,
                     v=17 if adjusted else 100,
                     complete=not (adjusted and adjusted_state == 'incomplete'),
                     received_at=(now + pd.Timedelta(seconds=1)
                                  if adjusted and adjusted_state == 'future' else now))]

    history_client = SimpleNamespace(feed='sip', now=lambda: now, bars=bars)
    service = MarketDataService(SimpleNamespace(feed='iex', now=lambda: now),
        MarketCache(tmp_path / 'history'), cal, history_client=history_client)
    if adjusted_state != 'complete':
        with pytest.raises(PreparationIncomplete, match='INCOMPLETE_HISTORY:REF'):
            data.event(service, spec, binding, {'cash': 100}, window)
        return
    event = data.event(service, spec, binding, {'cash': 100}, window)
    observation = event['references']['REF']['observations']['closed_bar']
    payload = observation['payload']
    assert resolved == ['REF']
    assert set(event['symbols']) == {'SPY'}
    assert observation['source'] == 'ALPACA:sip'
    assert observation['observed_at'] == now
    assert observation['effective_at'] == window.signal_cutoff
    assert payload['price_basis'] == payload['adjustment_basis'] == 'yahoo_ratio'
    assert payload['adjusted_source'] == 'ALPACA:sip'
    assert payload['adjusted_feed'] == 'sip'
    assert payload['close'] == 10
    assert payload['adjusted_close'] == 5
    assert payload['adjusted_open'] == 5
    assert payload['adjusted_volume'] == 200
    assert Decimal(str(payload['adjust_ratio'])) == Decimal('0.5')
    assert [(symbols, kwargs['adjustment']) for symbols, kwargs in calls] == [
        (['SPY'], 'raw'), (['REF'], 'raw'), (['REF'], 'all')]


@pytest.mark.parametrize('cutoff,expected_day,expected_hour', [
    ('2026-11-30T14:31:00Z', 27, 13),
    ('2026-11-25T14:31:00Z', 24, 16),
    ('2026-11-27T14:31:00Z', 25, 16),
    ('2026-11-28T14:31:00Z', 27, 13),
    ('2026-11-26T14:31:00Z', 25, 16),
])
@pytest.mark.parametrize('availability', ['complete', 'late', 'missing'])
def test_intraday_adjusted_daily_reference_ends_at_last_completed_session(
        tmp_path, cutoff, expected_day, expected_hour, availability):
    from factorlab.integrations.alpaca.market_data.cache import MarketCache
    from factorlab.integrations.alpaca.market_data.service import MarketDataService

    data, _, spec, _, cal, _, _ = setup(['closed_bar'])
    now = pd.Timestamp(cutoff)
    data.clock = lambda: now
    instrument = Instrument('official-ref', 'REF', now)
    data.assets.reference_instrument = lambda symbol: instrument
    spec.data['references'] = {'REF': {'closed_bar': dict(source='ALPACA:sip',
        price_basis='yahoo_ratio', interval_seconds=86400, history_limit=1)}}

    def bars(symbols, start, end, **kwargs):
        if availability == 'missing':
            return []
        rows = [dict(symbol='REF', t=at(expected_day, 0, 0).isoformat(),
            o=10, h=11, l=9, c=10, v=100,
            received_at=now + pd.Timedelta(seconds=1) if availability == 'late' else now)]
        return rows

    client = SimpleNamespace(feed='sip', now=lambda: now, bars=bars)
    service = MarketDataService(client, MarketCache(tmp_path / 'history'), cal, history_client=client)
    prepare = service.prepare_history
    def prepare_with_incomplete_current(*args, **kwargs):
        from dataclasses import replace
        prepared = prepare(*args, **kwargs)
        if availability == 'complete':
            current = prepared.bars.iloc[[-1]].copy()
            current['closed_at'] = now + pd.Timedelta(hours=6)
            current['adjusted_bar_closed_at'] = now + pd.Timedelta(hours=6)
            current['complete'] = False
            current['adjusted_bar_complete'] = False
            current['close'] = 999
            return replace(prepared, bars=pd.concat([prepared.bars, current], ignore_index=True))
        return prepared
    service.prepare_history = prepare_with_incomplete_current
    window = SimpleNamespace(signal_cutoff=now, interval_seconds=60, session=str(now.date()))
    if availability != 'complete':
        with pytest.raises(PreparationIncomplete, match='INCOMPLETE_HISTORY:REF'):
            data._references(service, spec, window)
    else:
        result = data._references(service, spec, window)
        assert result['REF']['observations']['closed_bar']['effective_at'] == at(expected_day, expected_hour, 0)


@pytest.mark.parametrize('source, interval', [('ALPACA:iex', 86400), ('ALPACA:sip', 60)])
def test_adjusted_reference_rejects_wrong_feed_or_intraday(source, interval):
    from factorlab.strategies.events import ReferenceUnavailable

    data, _, spec, _, _, _, _ = setup(['closed_bar'])
    spec.data['references'] = {'REF': {'closed_bar': dict(
        source=source, price_basis='yahoo_ratio', interval_seconds=interval, history_limit=1)}}
    service = SimpleNamespace(client=SimpleNamespace(feed='iex'),
                              history_client=SimpleNamespace(feed='sip'))
    with pytest.raises(ReferenceUnavailable):
        data.qualify(service, spec)
