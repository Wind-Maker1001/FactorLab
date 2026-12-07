from datetime import timedelta

import pandas as pd
import pytest

from factorlab.cross_market.calendar import TradingPhase
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
from factorlab.integrations.alpaca.scheduling import aggregate_minutes, schedule_window


def calendar(**kwargs):
    return AlpacaSessionCalendar([
        {'date': day, 'open': '09:30', 'close': close} for day, close in [
            ('2026-03-06', '16:00'), ('2026-03-09', '16:00'),
            ('2026-10-30', '16:00'), ('2026-11-02', '16:00'),
            ('2026-11-25', '16:00'), ('2026-11-27', '13:00'),
            ('2026-12-04', '16:00'), ('2026-12-07', '16:00'),
            ('2026-12-08', '16:00')]],
        coverage_start='2026-03-01', coverage_end='2026-12-10', **kwargs)


def ny(value):
    return pd.Timestamp(value).tz_localize('America/New_York')


def policy(*phases):
    return {'version': 'EXH_V1', 'decision_phases': list(phases)}


@pytest.mark.parametrize('stamp,phase,date', [
    ('2026-12-06 20:00', 'OVERNIGHT', '2026-12-07'),
    ('2026-12-06 23:59', 'OVERNIGHT', '2026-12-07'),
    ('2026-12-07 00:00', 'OVERNIGHT', '2026-12-07'),
    ('2026-12-07 04:00', 'PRE_MARKET', '2026-12-07'),
    ('2026-12-07 09:30', 'REGULAR', '2026-12-07'),
    ('2026-12-07 16:00', 'POST_MARKET', '2026-12-07'),
    ('2026-12-07 20:00', 'OVERNIGHT', '2026-12-08'),
    ('2026-12-04 20:00', 'CLOSED', None),
    ('2026-11-25 20:00', 'CLOSED', None),
    ('2026-11-26 20:00', 'OVERNIGHT', '2026-11-27'),
    ('2026-11-27 13:00', 'POST_MARKET', '2026-11-27'),
    ('2026-12-10 20:00', 'UNKNOWN', None),
])
def test_venue_phase_and_trade_date(stamp, phase, date):
    window = calendar().phase_at(ny(stamp))
    assert window.phase == phase
    assert window.trading_date == (pd.Timestamp(date) if date else None)
    assert window.start <= ny(stamp) < window.end


def test_settlement_label_comes_from_broker_calendar_not_civil_midnight():
    cal = AlpacaSessionCalendar([
        dict(date='2026-12-04', open='09:30', close='16:00', settlement_date='2026-12-07'),
        dict(date='2026-12-07', open='09:30', close='16:00', settlement_date='2026-12-08')],
        coverage_start='2026-12-04', coverage_end='2026-12-07')
    night = cal.phase_at(ny('2026-12-06 20:01'))
    assert cal.settlement_date(night.trading_date) == pd.Timestamp('2026-12-08')
    assert cal.settlement_date('2026-12-04') == pd.Timestamp('2026-12-07')
    assert calendar().settlement_date('2026-12-07') is None


def test_exchange_maintenance_does_not_close_alpaca_ats():
    cal = calendar()
    stamp = ny('2026-12-06 20:30')
    assert cal.phase_at(stamp).phase == TradingPhase.OVERNIGHT
    assert cal.phase_at(stamp, venue='ats').phase == TradingPhase.OVERNIGHT
    nms = cal.phase_at(stamp, venue='nms')
    assert nms.phase == TradingPhase.MAINTENANCE
    assert nms.end == ny('2026-12-06 21:00')
    assert cal.phase_at(nms.end, venue='nms').phase == TradingPhase.OVERNIGHT
    assert cal.regular_session(stamp) is None


@pytest.mark.parametrize('stamp,offset', [
    ('2026-03-05 20:00', -5), ('2026-03-08 20:00', -4),
    ('2026-10-29 20:00', -4), ('2026-11-01 20:00', -5),
])
def test_night_boundaries_follow_dst_without_fixed_utc_offset(stamp, offset):
    window = calendar().phase_at(ny(stamp))
    assert window.start.utcoffset() == timedelta(hours=offset)
    assert window.end - window.start == pd.Timedelta(hours=8)


def test_new_events_keep_trade_date_across_midnight_and_legacy_identity():
    cal = calendar()
    schedule = dict(kind='calendar', calendar_id='alpaca', timezone='America/New_York',
                    event='trading_day_open', phase_policy=policy('OVERNIGHT'))
    evening = schedule_window(cal, schedule, ny('2026-12-06 20:00'))
    midnight = schedule_window(cal, schedule, ny('2026-12-07 00:01'))
    assert evening.event_id == midnight.event_id
    assert evening.session == '2026-12-07'
    assert evening.signal_cutoff == ny('2026-12-04 16:00')
    assert cal.day_bounds('2026-12-07') == (ny('2026-12-06 20:00'), ny('2026-12-07 20:00'))
    legacy = dict(kind='calendar', calendar_id='alpaca', timezone='America/New_York', event='session_open')
    assert schedule_window(cal, legacy, ny('2026-12-06 20:00')) is None
    assert schedule_window(cal, legacy, ny('2026-12-07 09:30')).event_id == 'session_open:2026-12-07'
    interval = {'kind': 'interval', 'interval_seconds': 60, 'phase_policy': policy('OVERNIGHT')}
    assert schedule_window(cal, interval, ny('2026-12-06 20:00')) is None
    first = schedule_window(cal, interval, ny('2026-12-06 20:01'))
    assert first.signal_cutoff == ny('2026-12-06 20:01')
    assert first.phase == 'OVERNIGHT'
    assert schedule_window(cal, interval, ny('2026-12-07 04:01')) is None


def test_phase_transition_delivers_final_complete_bucket_once_before_new_bucket():
    cal = calendar()
    schedule = dict(kind='interval', interval_seconds=60,
                    phase_policy=policy('OVERNIGHT', 'PRE_MARKET'))
    boundary = schedule_window(cal, schedule, ny('2026-12-07 04:00'))
    delayed = schedule_window(cal, schedule, ny('2026-12-07 04:00:15'))
    assert boundary.event_id == delayed.event_id
    assert boundary.phase == 'OVERNIGHT'
    assert boundary.opened_at == ny('2026-12-07 03:59')
    assert boundary.signal_cutoff == ny('2026-12-07 04:00')
    assert boundary.closed_at == ny('2026-12-07 09:30')
    following = schedule_window(cal, schedule, ny('2026-12-07 04:01'))
    assert following.phase == 'PRE_MARKET'
    assert following.signal_cutoff == ny('2026-12-07 04:01')
    assert following.event_id != boundary.event_id


def test_maintenance_splits_real_minute_aggregation_without_filling_gaps():
    cal = calendar(phase_overrides=[dict(venue='alpaca', start=ny('2026-12-06 20:02'),
        end=ny('2026-12-06 20:04'), phase='MAINTENANCE')])
    stamps = pd.date_range(ny('2026-12-06 20:00'), periods=7, freq='min')
    frame = pd.DataFrame([dict(instrument_id='asset', session='2026-12-06',
        event_at=t, opened_at=t, closed_at=t + pd.Timedelta(minutes=1),
        received_at=t + pd.Timedelta(minutes=1), complete=True,
        feed='boats', adjustment='raw', timeframe='1Min',
        open=1, high=1, low=1, close=1, volume=1,
        raw_open=1, raw_high=1, raw_low=1, raw_close=1, raw_volume=1) for t in stamps])
    bars = aggregate_minutes(frame, calendar=cal, interval_seconds=120,
        now=ny('2026-12-06 20:07'), phase_policy=policy('OVERNIGHT'))
    assert list(bars.opened_at) == [ny('2026-12-06 20:00'), ny('2026-12-06 20:04')]
    assert set(bars.session) == {'2026-12-07'}
    assert set(bars.phase) == {'OVERNIGHT'}
    missing = frame.loc[frame.opened_at != ny('2026-12-06 20:05')]
    bars = aggregate_minutes(missing, calendar=cal, interval_seconds=120,
        now=ny('2026-12-06 20:07'), phase_policy=policy('OVERNIGHT'))
    assert list(bars.opened_at) == [ny('2026-12-06 20:00')]
