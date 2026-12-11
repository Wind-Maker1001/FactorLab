from types import SimpleNamespace as NS

import pandas as pd
import pytest

from factorlab.integrations.alpaca.corporate_actions import PreparationIncomplete
from factorlab.integrations.alpaca.strategy_data import StrategyData, _bar_window, _observation
from test_exh_calendar import calendar, ny, policy


def test_expected_night_window_keeps_trade_date_and_phase_anchors():
    cal = calendar()
    expected = _bar_window(cal, ny('2026-12-07 00:01'), 60, 3,
                           phase_policy=policy('OVERNIGHT'))
    assert list(expected) == [ny('2026-12-06 23:59'), ny('2026-12-07 00:00'), ny('2026-12-07 00:01')]
    assert list(expected.index) == [pd.Timestamp('2026-12-07')] * 3
    transition = _bar_window(cal, ny('2026-12-07 04:01'), 60, 2,
                             phase_policy=policy('OVERNIGHT', 'PRE_MARKET'))
    assert list(transition) == [ny('2026-12-07 04:00'), ny('2026-12-07 04:01')]
    restricted = _bar_window(cal, ny('2026-12-07 04:01'), 60, 2,
                             phase_policy=policy('OVERNIGHT'))
    assert list(restricted) == [ny('2026-12-07 03:59'), ny('2026-12-07 04:00')]


def test_short_final_segments_and_maintenance_never_invent_history():
    cal = calendar(phase_overrides=[dict(venue='alpaca', start=ny('2026-12-06 20:02'),
        end=ny('2026-12-06 20:04'), phase='MAINTENANCE')])
    expected = _bar_window(cal, ny('2026-12-06 20:07'), 120, 2,
                           phase_policy=policy('OVERNIGHT'))
    assert list(expected) == [ny('2026-12-06 20:02'), ny('2026-12-06 20:06')]
    early_close = _bar_window(calendar(), ny('2026-11-27 13:01'), 3600, 2,
                              phase_policy=policy('REGULAR', 'POST_MARKET'))
    assert list(early_close) == [ny('2026-11-27 11:30'), ny('2026-11-27 12:30')]


def frame(now):
    return pd.DataFrame([dict(instrument_id='asset', symbol='SPY', session='2026-12-07',
        event_at=t, opened_at=t, closed_at=t + pd.Timedelta(minutes=1),
        received_at=now, complete=True, phase='OVERNIGHT', source='ALPACA:boats',
        feed='boats', adjustment='raw', timeframe='1Min',
        open=1, high=2, low=1, close=2, volume=1,
        raw_open=1, raw_high=2, raw_low=1, raw_close=2, raw_volume=1)
        for t in pd.date_range(ny('2026-12-06 23:58'), periods=4, freq='min')])


@pytest.mark.parametrize('bad', [None, 'missing', 'future'])
def test_phase_history_is_complete_causal_and_passes_explicit_policy(bad):
    now = ny('2026-12-07 00:02')
    cal = calendar()
    declaration = policy('OVERNIGHT')
    expected = _bar_window(cal, now, 120, 2, phase_policy=declaration)
    rows = frame(now)
    if bad == 'missing':
        rows = rows.iloc[1:]
    if bad == 'future':
        rows.loc[0, 'received_at'] = now + pd.Timedelta(seconds=1)
    calls = []

    def history(*args, **kwargs):
        calls.append((args, kwargs))
        return rows

    service = NS(calendar=cal, history=history)
    data = StrategyData(None, clock=lambda: now)
    instrument = NS(symbol='SPY')
    if bad:
        with pytest.raises(PreparationIncomplete, match='INCOMPLETE_HISTORY:SPY'):
            data._bars(service, instrument, expected, 120, 2, phase_policy=declaration)
    else:
        bars = data._bars(service, instrument, expected, 120, 2, phase_policy=declaration)
        assert [row['closed_at'] for row in bars] == list(expected)
        observation = _observation(bars[-1])
        assert observation['payload']['phase'] == 'OVERNIGHT'
        assert observation['payload']['session'] == '2026-12-07'
        assert observation['effective_at'] == now
        for stamp in (observation['effective_at'], observation['observed_at'],
                      observation['payload']['opened_at'], observation['payload']['closed_at']):
            assert stamp.utcoffset() == pd.Timedelta(0)
    assert calls[0][1] == {'timeframe': '1Min', 'allowed_phases': ['OVERNIGHT']}


def test_event_uses_declared_phase_sources_and_preserves_trade_date():
    now = ny('2026-12-07 00:02')
    cal = calendar()
    instrument = NS(symbol='SPY', instrument_id='asset')
    schedule = dict(kind='interval', interval_seconds=120, phase_policy=policy('OVERNIGHT'))
    spec = NS(symbols=['SPY'], schedule=schedule, data=dict(data_types=['closed_bar', 'quote'],
        history_limit=2, phase_feeds={'OVERNIGHT': 'boats'}, phase_history_feeds={'OVERNIGHT': 'boats'}))
    calls = []
    quote = NS(valid=True, received_at=now, event_at=now, source='ALPACA:boats',
               feed='boats', bid=1, ask=2)

    def quotes(*_, **kwargs):
        calls.append(kwargs)
        return {'asset': quote}

    service = NS(calendar=cal, client=NS(feed='boats'), phase_history_feeds={'OVERNIGHT': 'boats'},
        history=lambda *_, **__: frame(now), refresh_quotes=quotes)
    data = StrategyData(NS(instruments=lambda _: [instrument]), clock=lambda: now)
    window = NS(session='2026-12-07', signal_cutoff=now, interval_seconds=120, event_id='night')
    event = data.event(service, spec, {'market': 'ALPACA_US_EQUITY', 'account_id': 'paper'}, {}, window)
    observed = event['symbols']['SPY']['observations']
    assert observed['closed_bar']['payload']['phase'] == 'OVERNIGHT'
    assert observed['closed_bar']['payload']['session'] == '2026-12-07'
    assert observed['quote']['payload']['phase'] == 'OVERNIGHT'
    assert calls[0]['allowed_phases'] == ['OVERNIGHT']
    assert calls[0]['decision_window'] == (ny('2026-12-06 20:00'), ny('2026-12-07 04:00'))
    service.phase_history_feeds = {'OVERNIGHT': 'iex'}
    from factorlab.strategies.events import StrategyInputUnavailable
    with pytest.raises(StrategyInputUnavailable, match='phase history feed'):
        data.qualify(service, spec)


def test_daily_and_legacy_reference_windows_remain_regular_session_only():
    cal = calendar()
    now = ny('2026-12-07 00:02')
    legacy = _bar_window(cal, now, 60, 1)
    assert list(legacy) == [ny('2026-12-04 16:00')]
    daily = _bar_window(cal, now, None, 1, phase_policy=policy('OVERNIGHT'))
    assert list(daily) == [ny('2026-12-04 16:00')]
